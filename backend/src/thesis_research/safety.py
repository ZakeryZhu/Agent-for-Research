"""Persistent per-task execution accounting. All LLM requests pass through invoke."""

from __future__ import annotations
import json
import time
from collections.abc import Callable
from typing import Any
from openai import APITimeoutError, InternalServerError, RateLimitError
from .config import TASK_TIME_LIMIT_SECONDS
from .streaming import (
    IncompleteToolStream,
    PublicAnswer,
    TurnCancelled,
    check_cancelled,
    current_turn,
    text_blocks,
    validate_tool_stream,
)
from .usage import request_usage, plausible_usage
from .completion import continue_main_response, ContinuationText
from .tool_arguments import ToolArgumentGuard, ToolArgumentRunaway
from .model_retries import (
    CONNECTION_ERRORS,
    CONNECTION_RETRY_DELAYS,
    SERVER_RETRY_DELAYS,
    server_diagnostics,
    HTTP_TRANSPORT_ERRORS,
    connection_diagnostics,
    RATE_LIMIT_RETRY_DELAYS,
    rate_limit_diagnostics,
    retry_after_seconds,
)
from .model_capacity import ModelCapacity, TokenEstimator
from .token_calibration import TokenCalibrations
from .model_protocol import output_options, normalize_completion, resolve_protocol

RETRIEVAL_TOOLS = {
    "search",
    "search_in_document",
    "library_retrieve",
    "read_online_paper",
    "search_online_papers",
    "open_online_source",
    "trace_citations",
    "read_citation_context",
    "assess_citation",
}


class SafetyStop(RuntimeError):
    pass


class FinalizeRequired(SafetyStop):
    pass


class SilentStream(TimeoutError):
    """The transport provided no new model data. Safe to retry before output only."""


class ModelWait:
    def __init__(self, started, notify):
        self.started = self.last_chunk = started
        self.next_notice = started + 15
        self.notify = notify
        self.action = False

    def received(self, action):
        self.last_chunk = time.monotonic()
        self.action |= action

    def check(self, published, final):
        now = time.monotonic()
        if now - self.last_chunk >= 30:
            raise SilentStream("no_model_data")
        if published or self.action:
            return
        if now - self.started >= 90:
            if final:
                raise TimeoutError("final_answer_unavailable")
            raise FinalizeRequired("model_wait")
        if now >= self.next_notice:
            self.next_notice = now + 15
            self.notify(int(now - self.started))


def _prompt_cache_usage(usage, response_metadata=None):
    input_tokens = usage["input_tokens"]
    details = usage.get("input_token_details") or {}
    provider_usage = (response_metadata or {}).get("token_usage") or {}
    if not isinstance(provider_usage, dict):
        provider_usage = {}
    hits = details.get("cache_read")
    if hits is None:
        hits = provider_usage.get("prompt_cache_hit_tokens")
    if hits is None:
        provider_details = provider_usage.get("prompt_tokens_details")
        hits = (
            provider_details.get("cached_tokens")
            if isinstance(provider_details, dict)
            else None
        )
    misses = provider_usage.get("prompt_cache_miss_tokens")
    if type(hits) is not int or not 0 <= hits <= input_tokens:
        return None
    if misses is not None and (
        type(misses) is not int or misses != input_tokens - hits
    ):
        return None
    return {"hit_tokens": hits, "miss_tokens": input_tokens - hits}


class TaskSafety:
    def __init__(self, config, store, task_id):
        self.config, self.store, self.task_id = config, store, task_id
        self.time_limit_seconds = min(
            config.time_limit_seconds, TASK_TIME_LIMIT_SECONDS
        )
        self.answer_draft = ""
        self.context_preflight: Callable[..., Any] | None = None
        self.repairing_citations = False
        self.watch_online = False
        with store.connect() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS task_safety(task_id TEXT PRIMARY KEY, state_json TEXT NOT NULL)"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS task_deliveries(task_id TEXT, chunk_id TEXT, start INTEGER, end INTEGER, full INTEGER, PRIMARY KEY(task_id,chunk_id,start,end))"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS tool_pages(page_id TEXT PRIMARY KEY, task_id TEXT, payload TEXT)"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS task_chunk_states(task_id TEXT,chunk_id TEXT,stage TEXT,PRIMARY KEY(task_id,chunk_id,stage))"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS task_page_receipts(task_id TEXT,cursor TEXT,response TEXT,PRIMARY KEY(task_id,cursor))"
            )
            c.execute("""CREATE TABLE IF NOT EXISTS task_model_responses(
                task_id TEXT, request_number INTEGER, kind TEXT, response_json TEXT NOT NULL,
                PRIMARY KEY(task_id,request_number))""")
            old = store.get_task(task_id) or {}
            # Legacy resumed tasks start with known usage, never with a fresh budget.
            state = dict(
                started=time.time(),
                model_calls=0,
                retrieval_calls=0,
                no_progress=0,
                failed_rounds=0,
                warned=False,
                stop_reason=None,
                unknown_tokens=0,
                time_limit_seconds=self.time_limit_seconds,
            )
            if old.get("tool_calls", 0):
                from datetime import datetime, timezone

                state["started"] = (
                    datetime.fromisoformat(old["created_at"])
                    .replace(tzinfo=timezone.utc)
                    .timestamp()
                )
                events = store.events(task_id)
                state["model_calls"] = sum(
                    e["phase"] == "模型"
                    or (
                        e["phase"] == "记忆"
                        and e["action"] in {"背景生成", "研究记忆提取", "背景生成失败"}
                    )
                    for e in events
                )
                state["retrieval_calls"] = sum(
                    e["phase"] == "工具"
                    and e["action"]
                    in {"search", "search_in_document", "library_retrieve"}
                    for e in events
                )
            c.execute(
                "INSERT OR IGNORE INTO task_safety VALUES(?,?)",
                (task_id, json.dumps(state)),
            )
            saved = json.loads(
                c.execute(
                    "SELECT state_json FROM task_safety WHERE task_id=?", (task_id,)
                ).fetchone()[0]
            )
            changed = False
            if (
                not saved.get("finished")
                and saved.get("time_limit_seconds") != self.time_limit_seconds
            ):
                # An upgrade changes the deadline, not the original start time
                # or accumulated work. Completed tasks keep their historical limit.
                saved["time_limit_seconds"] = self.time_limit_seconds
                changed = True
            for name in ("stop_reason", "finalize_reason"):
                if saved.get(name) in {"token_limit", "token_reserve"}:
                    saved[name] = None
                    changed = True
            if changed:
                # A removed cumulative-token policy must not survive as a stale
                # resume latch. Usage, model/tool counts and elapsed time remain.
                c.execute(
                    "UPDATE task_safety SET state_json=? WHERE task_id=?",
                    (json.dumps(saved), task_id),
                )
        self.estimator = TokenEstimator(
            config, calibration=self.state().get("token_estimator")
        )
        from .input_anchor import InputAnchor

        self.input_anchor = InputAnchor(store, task_id, self.estimator.identity)
        self.calibrations = TokenCalibrations(store)
        shared = self.calibrations.load(self.estimator)
        if shared and (
            not self.estimator.observations or shared["factor"] >= self.estimator.factor
        ):
            self.estimator.restore(shared)
            self.update(token_estimator=self.estimator.diagnostics)
            self.store.record_event(
                task_id, "上下文", "复用模型Token估算校准", self.estimator.diagnostics
            )

    def state(self):
        with self.store.connect() as c:
            s = json.loads(
                c.execute(
                    "SELECT state_json FROM task_safety WHERE task_id=?",
                    (self.task_id,),
                ).fetchone()[0]
            )
        t = self.store.get_task(self.task_id)
        return s | {
            "tokens": t["prompt_tokens"] + t["completion_tokens"] + s["unknown_tokens"],
            "elapsed_seconds": max(0, time.time() - s["started"]),
        }

    def summary(self):
        result = {k: v for k, v in self.state().items() if k != "seen"}
        if result.get("finished"):
            result["elapsed_seconds"] = max(0, result["finished"] - result["started"])
        return result

    def update(self, **values):
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            s = json.loads(
                c.execute(
                    "SELECT state_json FROM task_safety WHERE task_id=?",
                    (self.task_id,),
                ).fetchone()[0]
            )
            s.update(values)
            c.execute(
                "UPDATE task_safety SET state_json=? WHERE task_id=?",
                (json.dumps(s), self.task_id),
            )

    def stop(self, reason):
        self.update(stop_reason=reason)
        self.store.record_event(self.task_id, "安全", "停止", self.summary())
        raise SafetyStop(reason)

    def check(self, *, final=False):
        check_cancelled(self.task_id)
        s = self.state()
        if s["stop_reason"]:
            raise SafetyStop(s["stop_reason"])
        for condition, reason in [
            (
                s["model_calls"] >= min(self.config.model_call_limit, 100),
                "model_call_limit",
            ),
            (s["elapsed_seconds"] >= self.time_limit_seconds, "time_limit"),
            (
                s["retrieval_calls"] >= min(200, self.config.retrieval_call_limit),
                "retrieval_limit",
            ),
            (
                not final
                and s["no_progress"] >= min(20, self.config.no_progress_limit),
                "no_progress",
            ),
            (
                s["failed_rounds"] >= min(3, self.config.failed_round_limit),
                "tool_failures",
            ),
        ]:
            if condition:
                self.stop(reason)

    def closing_reason(self):
        s = self.state()
        if s.get("finalize_reason"):
            return s["finalize_reason"]
        if s["model_calls"] >= min(self.config.model_call_limit, 100) - 1:
            return "model_call_limit"
        if (
            self.time_limit_seconds - s["elapsed_seconds"]
            <= self.final_time_reserve() + self.next_decision_time()
        ):
            return "time_limit"
        if s["no_progress"] >= min(20, self.config.no_progress_limit) - 1:
            with self.store.connect() as conn:
                if conn.execute(
                    "SELECT 1 FROM task_deliveries WHERE task_id=? LIMIT 1",
                    (self.task_id,),
                ).fetchone():
                    return "evidence_review"
        return None

    def estimate(self, messages, model=None):
        fallback = self.estimator.messages(messages, model)
        return self.input_anchor.estimate(messages, model, self.estimator, fallback)

    def final_time_reserve(self):
        state = self.state()
        # A two-second tool decision is not a two-second final answer. Forecast
        # the configured answer space using measured, provider-reported output.
        # Latency is deliberately included, making short tool calls conservative
        # samples instead of a reason to shrink the reserve to thirty seconds.
        output = state.get("generation_output_tokens", 0)
        seconds = state.get("generation_seconds", 0)
        generation = 80.0
        if output > 0 and seconds > 0:
            generation = max(
                generation, self.config.output_reserve_tokens * seconds / output * 1.25
            )
        preparation = state.get("preparation_peak_seconds", 0) + state.get(
            "preflight_peak_seconds", 0
        )
        return min(self.time_limit_seconds / 3, generation + preparation)

    def next_decision_time(self):
        """Allow one realistic model decision before consuming the answer reserve.

        This is an admission estimate, never a per-request time cap. Slow
        reasoning models retain the full remaining research time as their timeout.
        """
        state = self.state()
        observed = max(
            state.get("main_request_peak_seconds", 0), state.get("last_main_seconds", 0)
        )
        preparation = state.get("preparation_peak_seconds", 0) + state.get(
            "preflight_peak_seconds", 0
        )
        return max(80.0, observed * 1.25) + preparation

    def note_preparation(self, seconds, *, preflight=False):
        """Keep measured local work in the same persistent per-task budget."""
        key = "preflight_peak_seconds" if preflight else "preparation_peak_seconds"
        self.update(**{key: max(self.state().get(key, 0), max(0.0, seconds))})

    def check_research_time(self):
        """Stop starting research work while leaving the hard deadline intact."""
        self.check()
        if (
            self.time_limit_seconds - self.state()["elapsed_seconds"]
            <= self.final_time_reserve()
        ):
            self.update(finalize_reason="time_limit")
            raise FinalizeRequired("time_limit")

    def begin_request(self, kind, reserve):
        self.check(final=kind == "final")
        s = self.state()
        closing = self.closing_reason()
        if kind != "final" and closing:
            raise FinalizeRequired(closing)
        answer_seconds = self.final_time_reserve()
        remaining = self.time_limit_seconds - s["elapsed_seconds"]
        if kind != "final":
            remaining -= answer_seconds
        if remaining <= 0:
            if kind == "final":
                self.stop("time_limit")
            self.update(finalize_reason="time_limit")
            raise FinalizeRequired("time_limit")
        counts = {"model_calls": s["model_calls"] + 1}
        if kind == "rerank_api":
            counts["rerank_api_calls"] = s.get("rerank_api_calls", 0) + 1
        self.update(**counts)
        self.store.record_event(
            self.task_id,
            "安全",
            "请求时间预算",
            {
                "kind": kind,
                "remaining_seconds": remaining,
                "final_reserve_seconds": answer_seconds,
                "next_decision_seconds": self.next_decision_time(),
                "output_reserve_tokens": self.config.output_reserve_tokens,
                "observed_output_tokens": s.get("generation_output_tokens", 0),
                "observed_generation_seconds": s.get("generation_seconds", 0),
                "preparation_seconds": s.get("preparation_peak_seconds", 0)
                + s.get("preflight_peak_seconds", 0),
                "reason": "observed_output_rate"
                if s.get("generation_output_tokens")
                else "initial_reserve",
            },
        )
        return remaining

    def finish_request(self, kind, reserve, usage, seconds, **diagnostics):
        checked, status = plausible_usage(
            usage, context_limit=self.config.model_context_tokens, reserve=reserve
        )
        if checked is None and usage is not None:
            diagnostics.update(usage_status=status, reported_usage_rejected=True)
            diagnostics["prompt_cache"] = None
        usage = (
            {k: checked[k] for k in ("input_tokens", "output_tokens")}
            if checked
            else None
        )
        if usage is not None:
            fn = self.store.memory_usage if kind == "memory" else self.store.usage
            fn(
                self.task_id,
                prompt=usage["input_tokens"],
                completion=usage["output_tokens"],
            )
        else:
            self.update(unknown_tokens=self.state()["unknown_tokens"] + reserve)
        if kind in {"main", "final"}:
            self.update(last_main_seconds=seconds)
            if kind == "main" and not diagnostics.get("error_type"):
                self.update(
                    main_request_peak_seconds=max(
                        self.state().get("main_request_peak_seconds", 0), seconds
                    )
                )
            if (
                usage
                and usage["output_tokens"] > 0
                and seconds > 0
                and not diagnostics.get("error_type")
            ):
                state = self.state()
                self.update(
                    generation_output_tokens=state.get("generation_output_tokens", 0)
                    + usage["output_tokens"],
                    generation_seconds=state.get("generation_seconds", 0) + seconds,
                )
        if kind == "compaction":
            state = self.state()
            self.update(
                compaction_calls=state.get("compaction_calls", 0) + 1,
                compaction_input_tokens=state.get("compaction_input_tokens", 0)
                + (usage or {}).get("input_tokens", 0),
                compaction_output_tokens=state.get("compaction_output_tokens", 0)
                + (usage or {}).get("output_tokens", 0),
            )
        self.store.record_event(
            self.task_id,
            "安全",
            "模型调用",
            {
                "kind": kind,
                "seconds": round(seconds, 3),
                "requested_cache_policy": self.config.agent_cache_options
                if kind in {"main", "final", "compaction"}
                else None,
                "usage": usage,
                "reserved_unknown_tokens": reserve if usage is None else 0,
                **diagnostics,
                **self.summary(),
            },
        )

    def invoke(self, model, messages, *, kind="main", output_limit=None):
        if kind in {"main", "final", "citation_repair"}:
            return continue_main_response(
                self, model, messages, kind=kind, output_limit=output_limit
            )
        return self._invoke_once(model, messages, kind=kind, output_limit=output_limit)

    def _invoke_once(
        self, model, messages, *, kind, output_limit=None, gate=None, continuation=False
    ):
        # Do not spend the remaining answer reserve re-preparing a research
        # request which will immediately be rejected by begin_request anyway.
        self.check(final=kind == "final")
        if kind != "final" and (closing := self.closing_reason()):
            raise FinalizeRequired(closing)
        if (
            kind in {"main", "final", "citation_repair"}
            and self.context_preflight is not None
        ):
            preparing = time.monotonic()
            try:
                messages = self.context_preflight(messages, model, kind)
            finally:
                self.note_preparation(time.monotonic() - preparing, preflight=True)
        # Freeze prepared inputs across transport retries: no new context
        # compaction, tool execution, or additional model decision is replayed.
        gate = gate if gate is not None else PublicAnswer()
        for attempt in range(len(CONNECTION_RETRY_DELAYS) + 1):
            try:
                answer = self._request_once(
                    model,
                    messages,
                    kind=kind,
                    output_limit=output_limit,
                    gate=gate,
                    continuation=continuation,
                )
            except RateLimitError as exc:
                diagnostics = rate_limit_diagnostics(exc)
                reason = (
                    "account_quota"
                    if not diagnostics["retryable"]
                    else "public_answer_started"
                    if gate.published or continuation
                    else "retry_limit"
                    if attempt == len(RATE_LIMIT_RETRY_DELAYS)
                    else None
                )
                delay = retry_after_seconds(exc, now=time.time())
                delay = (
                    delay
                    if delay is not None
                    else RATE_LIMIT_RETRY_DELAYS[
                        min(attempt, len(RATE_LIMIT_RETRY_DELAYS) - 1)
                    ]
                )
                available = self.time_limit_seconds - self.state()["elapsed_seconds"]
                if kind != "final":
                    available -= self.final_time_reserve() + self.next_decision_time()
                if reason is None and delay >= available:
                    reason = "task_time_remaining"
                if reason:
                    self.store.record_event(
                        self.task_id,
                        "模型",
                        "限流重试停止",
                        {
                            "kind": kind,
                            "retries": attempt,
                            "reason": reason,
                            **diagnostics,
                        },
                    )
                    raise
                self._check_retry_budget(kind)
                self.store.record_event(
                    self.task_id,
                    "模型",
                    "模型限流等待",
                    {
                        "kind": kind,
                        "attempt": attempt + 1,
                        "max_retries": len(RATE_LIMIT_RETRY_DELAYS),
                        "delay_seconds": round(delay, 3),
                        **diagnostics,
                    },
                )
                gate.reset_unpublished()
                self._wait_before_retry(kind, delay)
                self.store.record_event(
                    self.task_id,
                    "模型",
                    "模型限流重试开始",
                    {
                        "kind": kind,
                        "attempt": attempt + 1,
                        "max_retries": len(RATE_LIMIT_RETRY_DELAYS),
                    },
                )
            except (*CONNECTION_ERRORS, InternalServerError) as exc:
                server = server_diagnostics(exc)
                delays = SERVER_RETRY_DELAYS if server else CONNECTION_RETRY_DELAYS
                max_retries = len(delays)
                retry_after = retry_after_seconds(exc) if server else None
                # Never override a long provider cooldown with a shorter delay.
                if server and (not server["retryable"] or (retry_after or 0) > 30):
                    max_retries = 0
                if getattr(self, "watch_online", False) and kind in {"main", "final"}:
                    if isinstance(exc, (TimeoutError, APITimeoutError)):
                        max_retries = 0 if kind == "final" else 1
                if gate.published or continuation or attempt >= max_retries:
                    reason = (
                        "public_answer_started"
                        if gate.published or continuation
                        else "retry_limit"
                    )
                    self.store.record_event(
                        self.task_id,
                        "模型",
                        "连接重试停止",
                        {
                            "kind": kind,
                            "retries": attempt,
                            "reason": reason,
                            **server,
                            **connection_diagnostics(exc),
                        },
                    )
                    if isinstance(exc, HTTP_TRANSPORT_ERRORS):
                        raise ConnectionError("model_transport_failed") from exc
                    raise
                self._check_retry_budget(kind)
                delay = max(delays[attempt], retry_after or 0)
                self.store.record_event(
                    self.task_id,
                    "模型",
                    "模型连接重试",
                    {
                        "kind": kind,
                        "attempt": attempt + 1,
                        "max_retries": max_retries,
                        "delay_seconds": delay,
                        **server,
                        **connection_diagnostics(exc),
                    },
                )
                # Partial private/tool chunks belong to the failed request and
                # must never contaminate the next complete response.
                gate.reset_unpublished()
                self._wait_before_retry(kind, delay)
                self.store.record_event(
                    self.task_id,
                    "模型",
                    "模型连接重试开始",
                    {
                        "kind": kind,
                        "attempt": attempt + 1,
                        "max_retries": max_retries,
                    },
                )
            else:
                if attempt:
                    self.store.record_event(
                        self.task_id,
                        "模型",
                        "模型连接恢复",
                        {
                            "kind": kind,
                            "retries": attempt,
                        },
                    )
                return answer
        raise RuntimeError("Model retry loop ended without a response or an exception")

    def _check_retry_budget(self, kind):
        self.check(final=kind == "final")
        if kind != "final" and (closing := self.closing_reason()):
            raise FinalizeRequired(closing)

    def _wait_before_retry(self, kind, delay):
        # Short, interruptible waits share the original task deadline. Do not
        # turn cancellation or an exhausted budget into another model request.
        deadline = time.monotonic() + delay
        while True:
            self._check_retry_budget(kind)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.1, remaining))

    def _request_once(
        self, model, messages, *, kind, output_limit=None, gate=None, continuation=False
    ):
        capacity = ModelCapacity.from_config(self.config)
        if output_limit is None:
            output_limit = capacity.output_reserve
        if type(output_limit) is not int or not 0 < output_limit <= min(
            capacity.max_output, capacity.output_reserve
        ):
            raise ValueError("本次输出上限超出所配置的模型能力或输出预留。")
        estimated = self.estimate(messages, model)
        unanchored_estimate = self.estimator.messages(messages, model)
        anchor_diagnostics = self.input_anchor.last_diagnostics
        request_model = model
        if estimated > capacity.input_capacity:
            self.stop("input_budget")
        reserve = estimated + output_limit
        self.store.record_event(
            self.task_id,
            "上下文",
            "请求输入压力",
            dict(
                P=estimated,
                kind=kind,
                **capacity.metrics(),
                tokenizer=self.estimator.diagnostics,
                input_anchor=anchor_diagnostics,
            ),
        )
        remaining = self.begin_request(kind, reserve)
        request_number = self.state()["model_calls"]
        started = time.monotonic()
        deadline = self.state()["started"] + self.time_limit_seconds
        usage = None
        prompt_cache = None
        stream = None
        usage_reports = 0
        usage_status = "missing"
        prefix = "expansion_" if kind == "query_expansion" else "agent_"
        provider = (
            self.config.expansion_provider or self.config.context_manager_provider
            if kind == "query_expansion"
            else self.config.agent_provider
        )
        protocol = resolve_protocol(
            provider,
            getattr(self.config, prefix + "api_base") or "",
            getattr(self.config, prefix + "api_protocol"),
        )
        from .cancellable_io import request_check

        wait = None

        def check_wait():
            check_cancelled(self.task_id)
            if time.time() >= deadline:
                self.stop("time_limit")
            if wait is not None and gate is not None:
                wait.check(gate.published, kind == "final")

        interrupt_token = request_check.set(check_wait)
        try:
            turn = current_turn(self.task_id)
            stream_answer = (
                turn is not None
                and kind in {"main", "final"}
                and hasattr(model, "stream")
                and not getattr(self, "repairing_citations", False)
            )
            if hasattr(model, "bind"):
                # invoke() otherwise inherits streaming=True and LangChain adds
                # cumulative usage snapshots. All non-public requests explicitly
                # request a single response, regardless of provider/model/role.
                # Responses includes usage in its terminal event; stream_usage
                # is a Chat Completions SDK option and is invalid on /responses.
                options = (
                    (
                        {"stream": True}
                        if protocol == "responses"
                        else {"stream_usage": True}
                    )
                    if stream_answer
                    else {"stream": False}
                )
                if output_limit is not None:
                    options.update(
                        output_options(
                            provider,
                            model,
                            output_limit,
                            api_protocol=protocol,
                            output_token_parameter=getattr(
                                self.config, prefix + "output_token_parameter"
                            ),
                        )
                    )
                model = model.bind(timeout=remaining, **options)
            if stream_answer:
                assert turn is not None
                self.store.record_event(
                    self.task_id, "模型", "主模型请求开始", {"kind": kind}
                )
                gate = gate if gate is not None else PublicAnswer()
                if getattr(self, "watch_online", False) and not continuation:
                    wait = ModelWait(
                        time.monotonic(),
                        lambda seconds: self.store.record_event(
                            self.task_id, "模型", "等待模型响应", {"seconds": seconds}
                        ),
                    )
                segment = ContinuationText() if continuation else None
                answer = None
                argument_guard = ToolArgumentGuard()
                stream = iter(model.stream(messages))
                for chunk in stream:
                    raw = getattr(chunk, "usage_metadata", None)
                    reported, status = request_usage(
                        raw, getattr(chunk, "response_metadata", None)
                    )
                    if status != "missing":
                        usage_reports += 1
                        usage, usage_status = plausible_usage(
                            reported,
                            context_limit=self.config.model_context_tokens,
                            reserve=reserve,
                        )
                        if status == "invalid":
                            usage_status = status
                        prompt_cache = (
                            _prompt_cache_usage(
                                usage, getattr(chunk, "response_metadata", None)
                            )
                            if usage
                            else None
                        )
                    check_cancelled(self.task_id)
                    if time.time() >= deadline:
                        self.stop("time_limit")
                    is_tool = bool(
                        getattr(chunk, "tool_call_chunks", None)
                        or getattr(chunk, "tool_calls", None)
                        or getattr(chunk, "invalid_tool_calls", None)
                    )
                    if is_tool and gate.published:
                        raise ValueError("mixed_public_answer_and_tools")
                    argument_guard.add_chunk(chunk)
                    chunk_text = text_blocks(chunk.content)
                    if wait is not None:
                        wait.received(is_tool or bool(chunk_text.strip()))
                    delta = gate.add(
                        segment.add(chunk_text) if segment else chunk_text,
                        tools=is_tool,
                    )
                    if delta:
                        turn.on_delta(delta)
                    # Combine text/tool arguments only, never add token totals.
                    clean = (
                        chunk.model_copy(update={"usage_metadata": None})
                        if hasattr(chunk, "model_copy")
                        else chunk
                    )
                    answer = clean if answer is None else answer + clean
                if answer is None:
                    raise ConnectionError("empty_model_stream")
                answer.usage_metadata = usage
                normalize_completion(answer, require_status=protocol == "responses")
                if segment is not None:
                    answer.content = segment.text
                finish = answer.response_metadata.get("finish_reason")
                if finish == "content_filter":
                    raise ValueError(f"model_stream_{finish}")
                ToolArgumentGuard.check_answer(answer)
                validate_tool_stream(answer, finish)
                if not continuation and not (
                    answer.tool_calls
                    or answer.invalid_tool_calls
                    or answer.tool_call_chunks
                ):
                    recovered = gate.recover_unmarked(text_blocks(answer.content))
                    if recovered:
                        turn.on_delta(recovered)
                        self.store.record_event(
                            self.task_id,
                            "模型",
                            "恢复未标记正文",
                            {"characters": len(recovered), "finish_reason": finish},
                        )
                if (
                    finish != "length"
                    and not answer.tool_calls
                    and (
                        not gate.published.strip()
                        or not text_blocks(answer.content).strip()
                    )
                ):
                    raise ValueError("missing_public_answer_marker")
            else:
                answer = model.invoke(messages)
                if continuation:
                    segment = ContinuationText()
                    segment.add(text_blocks(answer.content))
                    answer = answer.model_copy(update={"content": segment.text})
                raw, status = request_usage(
                    getattr(answer, "usage_metadata", None),
                    getattr(answer, "response_metadata", None),
                )
                usage_reports = int(status != "missing")
                usage, usage_status = plausible_usage(
                    raw, context_limit=self.config.model_context_tokens, reserve=reserve
                )
                if status == "invalid":
                    usage_status = status
                answer.usage_metadata = usage
                if usage is not None:
                    prompt_cache = _prompt_cache_usage(
                        raw, getattr(answer, "response_metadata", None)
                    )
                normalize_completion(answer, require_status=protocol == "responses")
                ToolArgumentGuard.check_answer(answer)
                validate_tool_stream(
                    answer,
                    answer.response_metadata.get("finish_reason"),
                    require_finish=False,
                )
            # A legal completed response is saved before a cancellation/deadline
            # can stop the next action. Never discard a paid, complete result.
            payload = (
                answer.model_dump(mode="json")
                if hasattr(answer, "model_dump")
                else {
                    "content": getattr(answer, "content", ""),
                    "response_metadata": getattr(answer, "response_metadata", {}),
                }
            )
            with self.store.connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO task_model_responses VALUES(?,?,?,?)",
                    (
                        self.task_id,
                        request_number,
                        kind,
                        json.dumps(payload, ensure_ascii=False, default=str),
                    ),
                )
        except Exception as exc:
            diagnostics = (
                exc.diagnostics if isinstance(exc, IncompleteToolStream) else {}
            )
            if isinstance(exc, IncompleteToolStream):
                self.store.record_event(
                    self.task_id,
                    "模型",
                    "模型工具参数异常，本次调用未执行",
                    diagnostics,
                )
            if isinstance(exc, InternalServerError):
                diagnostics = {**diagnostics, **server_diagnostics(exc)}
            if isinstance(exc, CONNECTION_ERRORS):
                diagnostics = {**diagnostics, **connection_diagnostics(exc)}
            if isinstance(exc, RateLimitError):
                diagnostics = {**diagnostics, **rate_limit_diagnostics(exc)}
            self.finish_request(
                kind,
                reserve,
                usage,
                time.monotonic() - started,
                prompt_cache=prompt_cache,
                usage_status=usage_status,
                usage_reports=usage_reports,
                exception_type=type(exc).__name__,
                request_timeout_seconds=remaining,
                error_type=(
                    "cancelled"
                    if isinstance(exc, TurnCancelled)
                    else "tool_argument_runaway"
                    if isinstance(exc, ToolArgumentRunaway)
                    else "incomplete_tool_stream"
                    if isinstance(exc, IncompleteToolStream)
                    else "request_failed"
                ),
                **diagnostics,
            )
            if (
                isinstance(exc, (APITimeoutError, TimeoutError))
                and kind != "final"
                and not (gate is not None and gate.published)
            ):
                # A timeout at the research/answer boundary is a handoff, not
                # task failure. Account for this request once, retain its inputs,
                # and let the caller enter the existing final-answer path.
                # An already published answer cannot be restarted.
                self.check(final=True)
                available = self.time_limit_seconds - self.state()["elapsed_seconds"]
                if available <= self.final_time_reserve() + self.next_decision_time():
                    self.update(finalize_reason="time_limit")
                    self.store.record_event(
                        self.task_id,
                        "安全",
                        "研究请求超时，转入收尾",
                        {
                            "kind": kind,
                            "exception_type": type(exc).__name__,
                            "remaining_task_seconds": available,
                            "request_timeout_seconds": remaining,
                        },
                    )
                    raise FinalizeRequired("time_limit") from exc
            raise
        finally:
            request_check.reset(interrupt_token)
            if stream is not None and hasattr(stream, "close"):
                try:
                    stream.close()
                except Exception:
                    pass  # The original request outcome and accounting remain authoritative.
        self.finish_request(
            kind,
            reserve,
            usage,
            time.monotonic() - started,
            prompt_cache=prompt_cache,
            estimated_input=estimated,
            usage_status=usage_status,
            usage_reports=usage_reports,
            finish_reason=(getattr(answer, "response_metadata", None) or {}).get(
                "finish_reason"
            ),
            explicit_output_limit=output_limit,
            input_error=usage["input_tokens"] - estimated if usage else None,
        )
        if (
            usage is not None
            and usage["input_tokens"] > 0
            and kind in {"main", "final", "compaction", "citation_repair"}
        ):
            self.estimator.calibrate(unanchored_estimate, usage["input_tokens"])
            self.calibrations.observe(self.estimator)
            self.update(token_estimator=self.estimator.diagnostics)
            if kind in {"main", "final", "citation_repair"}:
                self.input_anchor.observe(
                    messages, request_model, usage["input_tokens"]
                )
        assert answer is not None
        return answer

    def before_tool(self, name):
        self.check_research_time()
        s = self.state()
        if s["model_calls"] >= min(self.config.model_call_limit, 100):
            self.stop("model_call_limit")
        if name in RETRIEVAL_TOOLS:
            n = s["retrieval_calls"] + 1
            self.update(retrieval_calls=n)
            if n == min(100, self.config.retrieval_warning_at) and not s["warned"]:
                self.update(warned=True)
                self.store.record_event(
                    self.task_id, "安全", "检索100次提醒", {"retrieval_calls": n}
                )
        self.store.usage(self.task_id, tools=1)

    def end_batch(self, successes):
        if successes:
            self.update(
                failed_rounds=0 if any(successes) else self.state()["failed_rounds"] + 1
            )
        self.check(final=self.closing_reason() == "evidence_review")
