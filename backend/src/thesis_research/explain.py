from __future__ import annotations

import json
import re
from pydantic import SecretStr
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from .chat_model import ChatOpenAI

from thesis_rag.service import RAGService

from .config import ResearchConfig
from .model_protocol import chat_options, config_options
from .retrieval import RetrievalAdapter
from .store import ResearchStore


FOLLOWUP_PATTERN = re.compile(
    r"没太懂|没太明白|不太明白|还是不懂|不理解|再讲|换个说法|举个例子|打个比方|还是没懂|能再解释"
)


class ConceptExplainer:
    """One retrieval or source reuse followed by one DeepSeek explanation; no Agent graph."""

    def __init__(
        self,
        config: ResearchConfig,
        rag: RAGService,
        store: ResearchStore,
        *,
        model: Any | None = None,
    ) -> None:
        self.config = config
        self.rag = rag
        self.store = store
        self.retrieval = RetrievalAdapter(rag)
        if model is None:
            if not config.agent_api_key:
                raise RuntimeError(f"{config.agent_provider} 解释模型 API Key 未配置")
            model = ChatOpenAI(
                model=config.agent_model,
                api_key=SecretStr(config.agent_api_key),
                base_url=config.agent_api_base,
                timeout=80,
                max_retries=0,
                max_completion_tokens=1200,
                streaming=True,
                **chat_options(
                    config.agent_provider, temperature=0.25, **config_options(config)
                ),
            )
        self.model = model

    @staticmethod
    def _reuse_sources(
        question: str, history: list[dict[str, Any]], source_ids: list[str]
    ) -> bool:
        if not history or not source_ids:
            return False
        if FOLLOWUP_PATTERN.search(question) or re.search(
            r"^(?:它|这个|该理论|那|其)", question
        ):
            return True
        explicit_topic = re.match(
            r"^(?:讲解|解释一下|介绍一下|什么是|何谓)\s*(.+)", question
        )
        if not explicit_topic:
            return False
        prior_user = next(
            (item["content"] for item in reversed(history) if item["role"] == "user"),
            "",
        )
        topic = explicit_topic.group(1).strip("。？！? ")
        return bool(topic and topic in prior_user)

    def run(
        self,
        task_id: str,
        question: str,
        history: list[dict[str, Any]],
        source_ids: list[str],
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        reused = self._reuse_sources(question, history, source_ids)
        rows = (
            [self.rag.get_chunk(chunk_id) for chunk_id in source_ids[:4]]
            if reused
            else []
        )
        rows = [row for row in rows if row is not None]
        reused = bool(rows)
        if rows:
            self.store.record_event(
                task_id,
                "解释",
                "复用上一轮来源",
                {"chunk_ids": [row["chunk_id"] for row in rows]},
            )
        else:
            search_query = question
            if history and FOLLOWUP_PATTERN.search(question):
                prior_user = next(
                    (
                        item["content"]
                        for item in reversed(history)
                        if item["role"] == "user"
                    ),
                    "",
                )
                search_query = prior_user + " " + question
            rows = self.retrieval.search(search_query, top_k=4)
            self.store.record_event(
                task_id,
                "解释",
                "检索文献",
                {
                    "query": search_query,
                    "chunk_ids": [row["chunk_id"] for row in rows],
                    "method": rows[0].get("retrieval_method") if rows else None,
                },
            )
        for row in rows:
            self.store.record_read(task_id, row["chunk_id"])
        if not rows:
            return {
                "status": "stalled",
                "end_reason": "no_source",
                "result": "当前语料中没有足够原文支持解释这个概念。",
                "retrieval_method": "none",
            }

        prior = (
            context["text"]
            if context is not None
            else "\n".join(
                f"{'用户' if item['role'] == 'user' else '助手'}：{(item.get('context_text') or item['content'])[:700]}"
                for item in history[-6:]
            )
        )
        evidence = [
            {
                "chunk_id": row["chunk_id"],
                "document": row["document_name"],
                "pages": row["pages"],
                "text": row.get("normalized_text", row.get("text", ""))[:1800],
            }
            for row in rows
        ]
        system = (
            "你是博士论文文献讲解助手。只依据提供的文献原文说明学术概念；历史助手回答只用于理解用户已经听过什么，不能充当文献证据。"
            "若用户说没懂或要求再解释，不要重复上次定义和例子；换用不同的生活化类比，逐步说明关键机制，再与易混概念比较。"
            "自拟的生活化例子必须标明为解释性示例，不能冒充作者原话。首次回答简明；追问可充分展开，不受固定 300 字限制。"
            "回答末尾单独写 SOURCES:，列出实际使用的最多 4 个完整 Chunk ID，逗号分隔。不要输出原文全文。"
        )
        from .answer_style import ANSWER_STYLE

        system += ANSWER_STYLE
        user = f"最近对话：\n{prior or '（无）'}\n\n当前问题：{question}\n\n可核查原文：{json.dumps(evidence, ensure_ascii=False)}"
        from .safety import TaskSafety

        answer = TaskSafety(self.config, self.store, task_id).invoke(
            self.model,
            [SystemMessage(content=system), HumanMessage(content=user)],
            kind="explain",
            output_limit=1200,
        )
        from .streaming import text_blocks

        answer_text = text_blocks(answer.content)
        retrieved_ids = [row["chunk_id"] for row in rows]
        cited_ids = [
            chunk_id
            for chunk_id in dict.fromkeys(
                re.findall(r"doc_[0-9a-f]{16}_chunk_\d{4,}", answer_text)
            )
            if chunk_id in retrieved_ids
        ]
        model_cited = bool(cited_ids)
        if not cited_ids:
            # These are the excerpts actually supplied to the model, retained as sources for
            # verification and follow-up even if the model omitted its requested SOURCES line.
            cited_ids = retrieved_ids[:2]
            answer_text = answer_text.rstrip() + "\nSOURCES: " + ", ".join(cited_ids)
        usage = getattr(answer, "usage_metadata", None) or {}
        prompt_tokens = int(usage.get("input_tokens", 0))
        completion_tokens = int(usage.get("output_tokens", 0))
        self.store.record_event(
            task_id,
            "模型",
            "概念讲解完成",
            {
                "model": self.config.agent_model,
                "input_tokens": prompt_tokens,
                "output_tokens": completion_tokens,
                "reused_sources": bool(reused and rows),
                "source_ids": cited_ids,
                "source_attribution": "model_cited"
                if model_cited
                else "retrieved_excerpts",
            },
        )
        return {
            "status": "completed",
            "end_reason": "explanation_finished",
            "result": answer_text,
            "retrieval_method": "reused_sources"
            if reused
            else rows[0].get("retrieval_method", "semantic"),
        }
