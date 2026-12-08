"""Chat adapter retaining vendor reasoning across native tool exchanges.

Reasoning stays in message metadata, never in the user-facing answer. Responses
reasoning/encrypted items continue to use the SDK's native implementation.
"""

import hashlib
from langchain_openai import ChatOpenAI as BaseChatOpenAI


class ChatOpenAI(BaseChatOpenAI):
    def invoke(self, input, config=None, *, stop=None, **kwargs):
        from .streaming import active_turn

        if active_turn.get() is None:
            return super().invoke(input, config, stop=stop, **kwargs)
        from .cancellable_io import run_async

        return run_async(super().ainvoke(input, config, stop=stop, **kwargs))

    def stream(self, input, config=None, *, stop=None, **kwargs):
        from .streaming import active_turn

        if active_turn.get() is None:
            yield from super().stream(input, config, stop=stop, **kwargs)
            return
        from .cancellable_io import iterate_async

        yield from iterate_async(super().astream(input, config, stop=stop, **kwargs))

    def _reasoning_origin(self):
        return hashlib.sha256(
            f"{self.openai_api_base}|{self.model_name}".encode()
        ).hexdigest()

    def _create_chat_result(self, response, generation_info=None):
        result = super()._create_chat_result(response, generation_info)
        raw = response if isinstance(response, dict) else response.model_dump()
        for generation, choice in zip(result.generations, raw.get("choices", [])):
            reasoning = choice.get("message", {}).get("reasoning_content")
            if isinstance(reasoning, str):
                generation.message.additional_kwargs.update(
                    reasoning_content=reasoning,
                    zra_reasoning_origin=self._reasoning_origin(),
                )
        return result

    def _convert_chunk_to_generation_chunk(
        self, chunk, default_chunk_class, base_generation_info
    ):
        result = super()._convert_chunk_to_generation_chunk(
            chunk, default_chunk_class, base_generation_info
        )
        choices = chunk.get("choices") or chunk.get("chunk", {}).get("choices") or []
        if result and choices:
            choice = choices[0]
            reasoning = (choice.get("delta") or {}).get("reasoning_content")
            if isinstance(reasoning, str):
                result.message.additional_kwargs["reasoning_content"] = reasoning
            # Stamp only once: string metadata on repeated deltas is concatenated.
            if choice.get("finish_reason"):
                result.message.additional_kwargs["zra_reasoning_origin"] = (
                    self._reasoning_origin()
                )
        return result

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if "messages" not in payload:
            return payload
        messages = self._convert_input(input_).to_messages()
        for message, wire in zip(messages, payload["messages"]):
            if message.type != "ai":
                continue
            extra = message.additional_kwargs
            if extra.get(
                "zra_reasoning_origin"
            ) == self._reasoning_origin() and isinstance(
                extra.get("reasoning_content"), str
            ):
                wire["reasoning_content"] = extra["reasoning_content"]
            elif (
                wire.get("tool_calls")
                and (payload.get("extra_body") or {}).get("thinking", {}).get("type")
                == "enabled"
            ):
                # Older/cross-model history has no reasoning to replay. Do not
                # invent it or borrow another model's private reasoning state.
                wire["reasoning_content"] = ""
        return payload
