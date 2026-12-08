from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from .safety import TaskSafety, SafetyStop
from .config import ResearchConfig
from .context_manager import _content, _parse_json
from .store import ResearchStore


class ResearchMemoryProcessor:
    def __init__(
        self, config: ResearchConfig, store: ResearchStore, model: Any, rag: Any
    ) -> None:
        self.config, self.store, self.model, self.rag = config, store, model, rag

    def update_after_task(
        self, task_id: str, question: str, answer: str, conversation_id: str
    ) -> list[str]:
        task = self.store.get_task(task_id)
        if (
            not task
            or task["task_kind"] != "AGENT"
            or task["status"] != "completed"
            or not self.config.context_manager_enabled
        ):
            return []
        existing = self.store.list_research_memories(self.config.memory_namespace)
        read_ids = self.store.read_ids(task_id)
        events = [
            e for e in self.store.events(task_id) if e["phase"] in {"工具", "模型"}
        ][-12:]
        conversation = [
            m
            for m in self.store.conversation_messages(conversation_id)
            if m["task_id"] == task_id
        ]
        message_ids = [m["message_id"] for m in conversation]
        instruction = (
            "你是研究记忆提取器。只提取有持续研究价值的用户观点、文献发现、理论分歧、反证、假设、待解问题或修正。"
            "普通概念解释或简单检索返回空 updates。不能凭简短答案编造发现。"
            '仅返回 JSON 对象 {"updates":[]}，每项包含 memory_id（更新既有记录时填写，否则 null）、'
            "topic、content、memory_type、status、claim_origin、source_chunk_ids。"
            "claim_origin 只能是 user_view、author_statement、agent_inference；"
            "未经验证的推论或假设 status 必须是 unverified；只引用本轮已读 Chunk。"
            "同一观点优先更新已有 memory_id，不要重复新增。最多 3 项。"
        )
        body = {
            "question": question,
            "answer": answer[:5000],
            "read_chunk_ids": read_ids,
            "read_source_excerpts": [
                {
                    "chunk_id": chunk_id,
                    "text": (self.rag.get_chunk(chunk_id) or {}).get(
                        "normalized_text", ""
                    )[:900],
                }
                for chunk_id in read_ids[:5]
            ],
            "recent_task_events": [
                {"phase": e["phase"], "action": e["action"], "details": e["details"]}
                for e in events
            ],
            "existing_memories": [
                {
                    "memory_id": m["memory_id"],
                    "topic": m["topic"],
                    "content": m["content"][:500],
                    "status": m["status"],
                }
                for m in existing[:30]
            ],
        }
        try:
            response = TaskSafety(self.config, self.store, task_id).invoke(
                self.model,
                [
                    SystemMessage(content=instruction),
                    HumanMessage(content=json.dumps(body, ensure_ascii=False)),
                ],
                kind="memory",
                output_limit=1500,
            )
            payload = _parse_json(_content(response))
            updates = payload.get("updates", [])
            if not isinstance(updates, list) or len(updates) > 3:
                raise ValueError("Invalid research memory updates")
            usage = getattr(response, "usage_metadata", None) or {}
            input_tokens, output_tokens = (
                int(usage.get("input_tokens", 0)),
                int(usage.get("output_tokens", 0)),
            )

            known = {m["memory_id"] for m in existing}
            created_or_updated: list[str] = []
            for update in updates:
                if not isinstance(update, dict):
                    raise ValueError("Research memory update is not an object")
                old_id = update.get("memory_id")
                if old_id is not None and old_id not in known:
                    raise ValueError("Unknown research memory ID")
                source_ids = update.get("source_chunk_ids") or []
                if not isinstance(source_ids, list) or any(
                    x not in read_ids or self.rag.get_chunk(x) is None
                    for x in source_ids
                ):
                    raise ValueError("Research memory cites unread Chunk")
                origin = update.get("claim_origin")
                status = update.get("status")
                if origin not in {
                    "user_view",
                    "author_statement",
                    "agent_inference",
                } or status not in {"unverified", "supported", "contested", "revised"}:
                    raise ValueError("Invalid research claim status or origin")
                if (
                    origin == "agent_inference" or not source_ids
                ) and status == "supported":
                    status = "unverified"
                if origin == "author_statement" and not source_ids:
                    raise ValueError("Author statement requires source Chunk IDs")
                topic, content = (
                    str(update.get("topic") or "").strip(),
                    str(update.get("content") or "").strip(),
                )
                if not topic or not content:
                    raise ValueError("Empty research memory")
                item = {
                    "memory_id": old_id,
                    "namespace": self.config.memory_namespace,
                    "topic": topic[:200],
                    "content": content[:4000],
                    "memory_type": str(update.get("memory_type") or "finding")[:40],
                    "status": status,
                    "claim_origin": origin,
                    "source_chunk_ids": source_ids,
                    "source_conversation_id": conversation_id,
                    "source_task_id": task_id,
                    "source_message_ids": message_ids,
                }
                memory_id, action = self.store.save_research_memory(item)
                created_or_updated.append(memory_id)
                self.store.record_event(
                    task_id, "记忆", "研究记忆" + action, {"memory_id": memory_id}
                )
            self.store.record_event(
                task_id,
                "记忆",
                "研究记忆提取",
                {
                    "model": self.config.context_manager_model,
                    "created_or_updated_ids": created_or_updated,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                },
            )
            return created_or_updated
        except SafetyStop:
            raise
        except Exception as exc:
            self.store.record_event(
                task_id, "记忆", "研究记忆提取失败", {"error_type": type(exc).__name__}
            )
            return []
