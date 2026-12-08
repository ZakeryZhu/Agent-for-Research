"""Explicit model capacity and auditable, provider-specific input estimates.

No model-name-to-window guesses. Tokenizers are explicitly configured; when
unavailable, UTF-8 bytes provide a conservative initial estimate which observed
request usage can calibrate for this exact provider/model identity.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass


class ModelCapacityError(ValueError):
    pass


@dataclass(frozen=True)
class ModelCapacity:
    window: int
    max_output: int
    output_reserve: int = 20_000
    safety_margin: int = 65_536
    alpha: float = 0.8
    beta: float = 0.16
    summary_limit: int = 60_000

    @classmethod
    def from_config(cls, config):
        capacity = cls(
            config.model_context_tokens,
            config.model_max_output_tokens,
            config.output_reserve_tokens,
            config.context_safety_margin,
            config.compaction_ratio,
            config.recent_history_ratio,
            config.summary_total_tokens,
        )
        capacity.validate()
        return capacity

    def validate(self):
        if any(
            type(value) is not int or value <= 0
            for value in (
                self.window,
                self.max_output,
                self.output_reserve,
                self.summary_limit,
            )
        ):
            raise ModelCapacityError(
                "请在当前聊天模型的高级设置填写可靠的上下文窗口和最大输出 Token。"
            )
        if type(self.safety_margin) is not int or self.safety_margin < 0:
            raise ModelCapacityError("上下文安全余量必须是非负整数。")
        if not 0 < self.alpha < 1 or not 0 < self.beta < 1:
            raise ModelCapacityError("历史压缩比例必须介于 0 和 1 之间。")
        if self.output_reserve > self.max_output:
            raise ModelCapacityError(
                f"当前模型最大输出为 {self.max_output:,} Token，不能支持本次 {self.output_reserve:,} Token 输出预留，请调整模型配置。"
            )
        if self.trigger_tokens <= 0:
            raise ModelCapacityError(
                "当前模型上下文窗口不足以容纳输出预留和安全余量，请调整模型配置。"
            )

    @property
    def input_capacity(self):
        return self.window - self.output_reserve

    @property
    def trigger_tokens(self):
        return math.floor(
            min(
                self.window * self.alpha,
                self.window - self.output_reserve - self.safety_margin,
            )
        )

    @property
    def recent_tokens(self):
        return math.floor((self.window - self.output_reserve) * self.beta)

    def metrics(self):
        return dict(
            W=self.window,
            O=self.output_reserve,
            T=self.trigger_tokens,
            R=self.recent_tokens,
            B=self.safety_margin,
        )


class TokenEstimator:
    def __init__(self, config, *, calibration=None):
        self.provider = config.agent_provider
        self.model = config.agent_model
        from .model_protocol import resolve_protocol

        protocol = resolve_protocol(
            self.provider, config.agent_api_base, config.agent_api_protocol
        )
        identity = [
            self.provider,
            config.agent_api_base.rstrip("/"),
            self.model,
            config.tokenizer_name,
        ]
        # Keep existing Chat Completions calibration; Responses has a different
        # serialized input and must not inherit that estimate.
        if protocol != "chat_completions":
            identity.append(protocol)
        self.identity = hashlib.sha256(
            json.dumps(identity, ensure_ascii=False).encode()
        ).hexdigest()
        self.encoder = None
        if config.tokenizer_name:
            import tiktoken

            try:
                self.encoder = tiktoken.get_encoding(config.tokenizer_name)
            except Exception as exc:
                raise ModelCapacityError(
                    "指定的 Tokenizer 不可用，请检查模型高级设置。"
                ) from exc
        self.basis = (
            f"tokenizer:{config.tokenizer_name}"
            if self.encoder
            else "utf8_bytes_estimate"
        )
        self.factor = 1.0
        self.observations = 0
        self.restore(calibration)

    def accepts(self, calibration):
        if not isinstance(calibration, dict):
            return False
        factor, observations = (
            calibration.get("factor"),
            calibration.get("observations"),
        )
        return (
            calibration.get("identity") == self.identity
            and calibration.get("basis") == self.basis
            and isinstance(factor, (int, float))
            and type(factor) in (int, float)
            and math.isfinite(factor)
            and (1.0 if self.encoder else 0.1) <= factor <= 8
            and type(observations) is int
            and observations > 0
        )

    def restore(self, calibration):
        if not self.accepts(calibration):
            return False
        self.factor = float(calibration["factor"])
        self.observations = calibration["observations"]
        return True

    def raw_count(self, text):
        if not isinstance(text, str):
            text = json.dumps(
                text, ensure_ascii=False, separators=(",", ":"), default=str
            )
        return (
            len(self.encoder.encode(text, disallowed_special=()))
            if self.encoder
            else len(text.encode("utf-8"))
        )

    def count(self, text):
        return math.ceil(self.raw_count(text) * self.factor)

    def _content(self, content):
        if isinstance(content, list):
            return sum(
                4096
                if isinstance(part, dict) and part.get("type") == "image_url"
                else self.count(part)
                for part in content
            )
        return self.count(content)

    def messages(self, messages, model=None):
        schema = getattr(model, "kwargs", {}).get("tools", [])
        return (
            sum(
                self._content(m.content)
                + 16
                + self.count(getattr(m, "tool_calls", []))
                + self.count(
                    getattr(m, "additional_kwargs", {}).get("reasoning_content", "")
                )
                + self.count(getattr(m, "tool_call_id", "") or "")
                + self.count(getattr(m, "name", "") or "")
                for m in messages
            )
            + self.count(schema)
            + 128
        )

    def calibrate(self, estimated_input, actual_input):
        # Use only provider-reported, validated request totals. Keep a 15%
        # estimation margin; subsequent underestimation increases the factor.
        if estimated_input <= 0 or actual_input <= 0:
            return
        target = max(0.1, min(8.0, self.factor * actual_input / estimated_input * 1.15))
        if self.encoder:
            self.factor = max(1.0, self.factor, target)
        elif not self.observations:
            self.factor = target
        else:
            self.factor = max(self.factor, target)
        self.observations += 1

    def truncate(self, text, budget, *, tail=False):
        if budget <= 0:
            return ""
        if self.count(text) <= budget:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            part = text[-mid:] if tail else text[:mid]
            if self.count(part) <= budget:
                lo = mid
            else:
                hi = mid - 1
        return (text[-lo:] if tail else text[:lo]) if lo else ""

    @property
    def diagnostics(self):
        return dict(
            identity=self.identity,
            provider=self.provider,
            model=self.model,
            basis=self.basis,
            estimated=True,
            factor=self.factor,
            observations=self.observations,
        )
