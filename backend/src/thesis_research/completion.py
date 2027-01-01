"""Continue provider-truncated answers without executing incomplete tool requests."""

from langchain_core.messages import AIMessage, HumanMessage

from .streaming import (
    IncompleteToolStream,
    PublicAnswer,
    current_turn,
    recognizable_answer,
    text_blocks,
)
from .tool_arguments import ToolArgumentRunaway


class ContinuationText:
    """Tolerate a repeated protocol marker, even split across streaming chunks."""

    def __init__(self):
        self.pending = ""
        self.text = ""
        self.started = False

    def add(self, text):
        if self.started:
            self.text += text
            return text
        self.pending += text
        probe = self.pending.lstrip()
        marker = next((p for p in PublicAnswer.prefixes if probe.startswith(p)), None)
        if marker is not None:
            delta = probe[len(marker) :].lstrip(" ")
        elif not probe or any(p.startswith(probe) for p in PublicAnswer.prefixes):
            return ""
        else:
            delta = self.pending
        self.started = True
        self.pending = ""
        self.text += delta
        return delta


def continuation_messages(safety, model, base, draft):
    """Append a completed output segment, preserving the original prefix.

    The complete draft remains in the task/chat. No memory or summarizer model
    is called here, and only the continuation suffix changes between requests.
    """
    instruction = HumanMessage(
        content=(
            "程序续写提示：上一条回答被服务商长度限制截断，已输出的正文已保存。"
            "从已写正文的末尾原样接着写，完成原始问题要求；不要重复开头、重写已完成段落、"
            "加续写说明或再次输出 RESEARCH_COMPLETE/RESEARCH_STALLED 前缀。"
            "保持原有标题层级、引文与论证。不要调用工具或输出内部推理。"
            "只有整篇真正写完时才输出最后的 SOURCES:；若末尾正在列来源，只补全该行。"
        )
    )
    # Every continuation passes the same preflight as the initial request.
    # The context manager may compact eligible *completed earlier turns*, but
    # the current unfinished answer is never silently cut to a fixed tail.
    return [*base, AIMessage(content=draft), instruction]


def continue_main_response(safety, model, messages, *, kind, output_limit):
    base = list(messages)
    history = base
    gate = PublicAnswer()
    draft = ""
    retries = 0
    continuation = False
    request_kind = kind

    def retry_decision(reason, instruction):
        nonlocal retries, history, gate
        if retries >= 2 or continuation or gate.published:
            return False
        retries += 1
        safety.store.record_event(
            safety.task_id,
            "模型",
            "重试模型决策",
            {"attempt": retries, "reason": reason},
        )
        history = [*base, HumanMessage(content=instruction)]
        gate = PublicAnswer()
        return True

    while True:
        # Keep schemas AND tool_choice stable: changing auto to none can change
        # the provider's serialized prefix. Tool work during continuation is
        # rejected below, before it can be handed to the tool executor.
        selected = model
        try:
            answer = safety._invoke_once(
                selected,
                history,
                kind=request_kind,
                output_limit=output_limit,
                gate=gate,
                continuation=continuation,
            )
        except ToolArgumentRunaway:
            if not retry_decision(
                "tool_argument_runaway",
                (
                    "程序提示：上一次模型响应的工具参数出现异常长度或连续空白，本批工具没有执行。"
                    "请基于同一问题和已有工具结果重新给出完整决定，不重复已完成的工作。"
                    "读取目的只需说明本次核查点；保留本轮需要的多个调用，并完成每个调用的 JSON。"
                    "证据已足够时，直接输出带回答前缀的正文。"
                ),
            ):
                raise
            continue
        except IncompleteToolStream:
            if not retry_decision(
                "incomplete_tool_stream",
                (
                    "程序提示：上一轮工具指令未通过校验，整批没有执行。"
                    "请基于相同资料和已有工具结果重新决定当前一步，不重复已完成的工作。"
                    "需要调用工具时，保留本轮所需的多个调用，分别提交完整 JSON 参数。"
                    "证据已足够时，直接输出带回答前缀的正文。"
                ),
            ):
                raise
            continue
        except ValueError as exc:
            # A terse title/DOI may not be valid public prose. Never show or replay
            # the rejected text. Only a tool-free follow-up may be regenerated.
            if str(exc) != "missing_public_answer_marker" or retries or gate.tools_seen:
                raise
            plan = getattr(current_turn(safety.task_id), "citation_plan", None)
            if (
                not plan
                or not plan.get("recall")
                or not retry_decision(
                    str(exc),
                    "仅用上一轮列表回答，不再检索。回复的第一个字符起写 RESEARCH_COMPLETE: "
                    "然后换行给出公开答案。无法核实时以 RESEARCH_STALLED: 开头说明缺少的证据。",
                )
            ):
                raise
            continue
        raw = text_blocks(answer.content)
        finish = (getattr(answer, "response_metadata", None) or {}).get("finish_reason")
        tools = bool(
            getattr(answer, "tool_calls", None)
            or getattr(answer, "invalid_tool_calls", None)
            or getattr(answer, "tool_call_chunks", None)
        )
        if continuation and tools:
            raise ValueError("mixed_public_answer_and_tools")
        if finish != "length":
            if continuation:
                if not raw.strip():
                    raise ValueError("model_stream_length")
                answer = answer.model_copy(update={"content": draft + raw})
                safety.answer_draft = draft + raw
            return answer
        body = raw
        if not continuation:
            marker = next(
                (p for p in PublicAnswer.prefixes if raw.lstrip().startswith(p)), None
            )
            body = (
                raw.lstrip()[len(marker) :]
                if marker
                else raw
                if recognizable_answer(raw)
                else ""
            )
        public = not tools and bool(body.strip())
        if not public or not raw.strip():
            # A truncated JSON/tool call or reasoning-only response is not a
            # usable action. Reissue the decision, never append/execute its args.
            if not retry_decision(
                "model_stream_length",
                (
                    "程序提示：上一次模型响应被服务商长度限制截断，没有执行其中的任何工具。"
                    "请基于以上相同资料重新给出完整决定；工具参数只包含本步必要内容，"
                    "大量笔记分批保存。若证据已足够，直接输出带回答前缀的正文。"
                ),
            ):
                raise ValueError("model_stream_length")
            continue
        draft += raw
        safety.answer_draft = draft
        safety.store.record_event(
            safety.task_id, "模型", "继续生成长回答", {"saved_characters": len(draft)}
        )
        history = continuation_messages(safety, model, base, draft)
        # This is already an answer, so preserve the draft and spend any final
        # reserve on finishing it rather than restarting the research decision.
        request_kind = "final"
        continuation = True
