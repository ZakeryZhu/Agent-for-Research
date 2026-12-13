"""Persist non-secret execution identity/capacity without copying credentials."""

import hashlib
import json
from dataclasses import replace


FIELDS = (
    "agent_provider",
    "agent_model",
    "agent_api_base",
    "model_context_tokens",
    "model_max_output_tokens",
    "output_reserve_tokens",
    "context_safety_margin",
    "compaction_ratio",
    "recent_history_ratio",
    "summary_total_tokens",
    "tokenizer_name",
    "agent_api_protocol",
    "agent_output_token_parameter",
    "agent_reasoning_effort",
    "expansion_provider",
    "expansion_model",
    "expansion_api_base",
    "expansion_api_protocol",
    "expansion_output_token_parameter",
    "expansion_reasoning_effort",
    "agent_reasoning_options",
    "expansion_reasoning_options",
    "agent_cache_options",
    "rerank_enabled",
)


def _key_id(config):
    # High-entropy API key fingerprint, never the key or a reversible encoding.
    return hashlib.sha256((config.agent_api_key or "").encode()).hexdigest()


def _scope_id(rag):
    snapshot = getattr(rag, "snapshot", None)
    if snapshot is None:
        return None
    data = {
        key: value
        for key, value in snapshot.items()
        if key not in {"task_id", "coverage"}
    }
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def _init(store):
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS task_context_model_snapshots(
            task_id TEXT PRIMARY KEY, config_json TEXT NOT NULL, credential_id TEXT NOT NULL, scope_id TEXT)""")


def save_snapshot(store, task_id, config, rag):
    _init(store)
    payload = json.dumps(
        {field: getattr(config, field) for field in FIELDS}, ensure_ascii=False
    )
    with store.connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO task_context_model_snapshots VALUES(?,?,?,?)",
            (task_id, payload, _key_id(config), _scope_id(rag)),
        )


def restore_snapshot(store, task, config, rag):
    _init(store)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM task_context_model_snapshots WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()
    if row is None:
        # An old task has no saved capacity identity. Only the currently explicit
        # configuration for that exact model can be used; never infer its window.
        if task["model"] != config.agent_model:
            raise ValueError("旧任务没有保存模型能力快照，请先切回该任务原模型再恢复。")
        save_snapshot(store, task["task_id"], config, rag)
        return config
    saved = json.loads(row["config_json"])
    # Existing checkpoints used Chat Completions before protocol support. An
    # upgrade must not silently switch an unfinished task's wire protocol.
    saved.setdefault("agent_api_protocol", "chat_completions")
    saved.setdefault("expansion_api_protocol", "chat_completions")
    for key in (
        "agent_output_token_parameter",
        "agent_reasoning_effort",
        "expansion_output_token_parameter",
        "expansion_reasoning_effort",
        "agent_reasoning_options",
        "expansion_reasoning_options",
        "agent_cache_options",
    ):
        saved.setdefault(key, None)
    for key in ("provider", "model", "api_base"):
        saved.setdefault("expansion_" + key, saved["agent_" + key])
    if (
        saved["agent_model"] != task["model"]
        or saved["agent_provider"] != config.agent_provider
        or saved["agent_api_base"].rstrip("/") != config.agent_api_base.rstrip("/")
        or row["credential_id"] != _key_id(config)
    ):
        raise ValueError(
            "本次任务的原服务商连接或密钥已变更，不能使用另一连接继续执行。请恢复原连接后重试。"
        )
    if row["scope_id"] != _scope_id(rag):
        raise ValueError("当前文献范围与该任务保存的范围不一致，请恢复原范围后继续。")
    return replace(config, **saved)
