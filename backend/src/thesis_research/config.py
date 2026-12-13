from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

TASK_TIME_LIMIT_SECONDS = 1800


@dataclass(frozen=True, slots=True)
class ResearchConfig:
    data_dir: Path
    sqlite_path: Path
    checkpoint_path: Path
    agent_provider: str
    agent_model: str
    agent_api_base: str
    agent_api_key: str | None
    agent_api_protocol: str | None = None
    agent_output_token_parameter: str | None = None
    agent_reasoning_effort: str | None = None
    agent_reasoning_options: dict | None = None
    agent_cache_options: dict | None = None
    # Kept only to read old configurations. Cumulative tokens are accounting,
    # never a task execution limit.
    token_limit: int | None = None
    tool_limit: int = 1000
    time_limit_seconds: int = TASK_TIME_LIMIT_SECONDS
    retrieval_warning_at: int = 100
    retrieval_call_limit: int = 200
    no_progress_limit: int = 20
    failed_round_limit: int = 3
    model_call_limit: int = 100
    tool_batch_limit: int = 10
    tool_text_budget: int = 2400
    input_target_tokens: int = 0
    model_context_tokens: int = 0
    model_max_output_tokens: int = 0
    output_reserve_tokens: int = 20_000
    context_safety_margin: int = 65_536
    compaction_ratio: float = 0.8
    recent_history_ratio: float = 0.16
    summary_total_tokens: int = 60_000
    tokenizer_name: str | None = None
    library_query_limit: int = 6
    library_seconds: int = 120
    final_token_reserve: int = 8_000
    context_manager_enabled: bool = False
    review_skill_enabled: bool = True
    context_manager_model: str = "deepseek-flash"
    context_manager_api_base: str = "https://api.deepseek.com"
    context_manager_api_key: str | None = None
    context_manager_provider: str = "deepseek"
    context_candidate_limit: int = 12
    context_candidate_token_budget: int = 6000
    context_output_token_budget: int = 1200
    recent_context_token_budget: int = 8000
    memory_namespace: str = "default"
    rerank_api_key: str | None = None
    rerank_batch_size: int = 24
    rerank_cache_revision: str = "1"
    rerank_api_base: str = "https://api.siliconflow.cn/v1"
    rerank_model: str = "Qwen/Qwen3-VL-Reranker-8B"
    rerank_enabled: bool = True
    expansion_model: str | None = None
    expansion_api_base: str | None = None
    expansion_api_key: str | None = None
    expansion_provider: str | None = None
    expansion_api_protocol: str | None = None
    expansion_output_token_parameter: str | None = None
    expansion_reasoning_effort: str | None = None
    expansion_reasoning_options: dict | None = None

    def __post_init__(self):
        # Legacy consumers use this as a local allocation hint. It is no longer
        # an independent, fixed input ceiling.
        object.__setattr__(
            self,
            "input_target_tokens",
            max(0, self.model_context_tokens - self.output_reserve_tokens),
        )

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "ResearchConfig":
        load_dotenv(env_file or Path.cwd() / ".env", override=False)
        data_dir = Path(
            os.getenv(
                "ZRA_DEBUG_DATA_DIR",
                str(
                    Path(os.getenv("LOCALAPPDATA", Path.home()))
                    / "ZoteroResearchAgent"
                    / "debug"
                ),
            )
        )
        provider = os.getenv("RESEARCH_AGENT_PROVIDER", "siliconflow").lower()
        if provider not in {"siliconflow", "deepseek", "openai_compatible"}:
            raise ValueError(
                "RESEARCH_AGENT_PROVIDER must be siliconflow, deepseek or openai_compatible"
            )
        if provider == "deepseek":
            model = os.getenv("RESEARCH_AGENT_MODEL", "deepseek-v4-pro")
            base = os.getenv("RESEARCH_AGENT_API_BASE", "https://api.deepseek.com")
            key = os.getenv("DEEPSEEK_API_KEY")
        elif provider == "openai_compatible":
            model = os.getenv("RESEARCH_AGENT_MODEL")
            base = os.getenv("RESEARCH_AGENT_API_BASE")
            key = os.getenv("RESEARCH_AGENT_API_KEY")
            if not model or not base:
                raise ValueError(
                    "Custom chat API requires RESEARCH_AGENT_MODEL and RESEARCH_AGENT_API_BASE"
                )
        else:
            model = os.getenv("RESEARCH_AGENT_MODEL", "deepseek-ai/DeepSeek-V3.2")
            base = os.getenv("RESEARCH_AGENT_API_BASE", "https://api.siliconflow.cn/v1")
            key = os.getenv("SILICONFLOW_API_KEY")
        return cls(
            data_dir=data_dir,
            sqlite_path=Path(
                os.getenv("RESEARCH_SQLITE_PATH", str(data_dir / "research.sqlite3"))
            ),
            checkpoint_path=Path(
                os.getenv(
                    "RESEARCH_CHECKPOINT_PATH", str(data_dir / "langgraph.sqlite3")
                )
            ),
            token_limit=None,
            model_call_limit=min(
                100, int(os.getenv("RESEARCH_MODEL_CALL_LIMIT", "100"))
            ),
            time_limit_seconds=min(
                TASK_TIME_LIMIT_SECONDS,
                int(
                    os.getenv(
                        "RESEARCH_TIME_LIMIT_SECONDS", str(TASK_TIME_LIMIT_SECONDS)
                    )
                ),
            ),
            tool_batch_limit=min(10, int(os.getenv("RESEARCH_TOOL_BATCH_LIMIT", "10"))),
            retrieval_warning_at=min(
                100, int(os.getenv("RESEARCH_RETRIEVAL_WARNING_AT", "100"))
            ),
            retrieval_call_limit=min(
                200, int(os.getenv("RESEARCH_RETRIEVAL_CALL_LIMIT", "200"))
            ),
            no_progress_limit=min(
                20, int(os.getenv("RESEARCH_NO_PROGRESS_LIMIT", "20"))
            ),
            failed_round_limit=min(
                3, int(os.getenv("RESEARCH_FAILED_ROUND_LIMIT", "3"))
            ),
            model_context_tokens=int(os.getenv("RESEARCH_MODEL_CONTEXT_TOKENS", "0")),
            model_max_output_tokens=int(
                os.getenv("RESEARCH_MODEL_MAX_OUTPUT_TOKENS", "0")
            ),
            tokenizer_name=os.getenv("RESEARCH_TOKENIZER_NAME") or None,
            agent_provider=provider,
            agent_model=model,
            agent_api_base=base.rstrip("/"),
            agent_api_key=key,
            agent_api_protocol=os.getenv("RESEARCH_API_PROTOCOL") or None,
            agent_output_token_parameter=os.getenv("RESEARCH_OUTPUT_TOKEN_PARAMETER")
            or None,
            agent_reasoning_effort=os.getenv("RESEARCH_REASONING_EFFORT") or None,
            context_manager_enabled=False,
            context_manager_model=os.getenv("CONTEXT_MANAGER_MODEL", "deepseek-flash"),
            context_manager_api_base=os.getenv(
                "CONTEXT_MANAGER_API_BASE", "https://api.deepseek.com"
            ).rstrip("/"),
            context_manager_api_key=os.getenv("CONTEXT_MANAGER_API_KEY")
            or (
                os.getenv("DEEPSEEK_API_KEY")
                if os.getenv("CONTEXT_MANAGER_PROVIDER", "deepseek") == "deepseek"
                else None
            ),
            context_manager_provider=os.getenv("CONTEXT_MANAGER_PROVIDER", "deepseek"),
            context_candidate_limit=int(os.getenv("CONTEXT_CANDIDATE_LIMIT", "12")),
            context_candidate_token_budget=int(
                os.getenv("CONTEXT_CANDIDATE_TOKEN_BUDGET", "6000")
            ),
            context_output_token_budget=int(
                os.getenv("CONTEXT_OUTPUT_TOKEN_BUDGET", "1200")
            ),
            recent_context_token_budget=int(
                os.getenv("RECENT_CONTEXT_TOKEN_BUDGET", "8000")
            ),
            memory_namespace=os.getenv("RESEARCH_MEMORY_NAMESPACE", "default"),
            rerank_api_key=os.getenv("SILICONFLOW_RERANK_API_KEY")
            or os.getenv("SILICONFLOW_API_KEY"),
            rerank_batch_size=min(
                64, max(1, int(os.getenv("RESEARCH_RERANK_BATCH_SIZE", "24")))
            ),
            rerank_cache_revision=os.getenv("RESEARCH_RERANK_CACHE_REVISION", "1"),
        )
