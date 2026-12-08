"""Cache settings cannot leak across models, endpoints, or resumed tasks."""

import json
from dataclasses import replace

import pytest

from test_model_connections import configured
from thesis_research.cache_policy import resolve_capability, select_policy, wire_body
from thesis_research.reasoning_capabilities import identity
from thesis_research.model_protocol import (
    chat_options,
    connection_test_payload,
    config_options,
    output_options,
)
from thesis_research.task_snapshot import save_snapshot, restore_snapshot
from thesis_research.store import ResearchStore
from zotero_research.runtime import research_config

OPENAI = {"provider": "openai_compatible", "base_url": "https://api.openai.com/v1"}


@pytest.mark.parametrize(
    "conn,choice,expected",
    [
        (OPENAI, {"model": "gpt-6-sol"}, ["30m", "12h"]),
        (OPENAI, {"model": "gpt-6.2-astra"}, ["30m", "12h"]),
        (OPENAI, {"model": "gpt-5.2"}, ["in_memory", "24h"]),
        (OPENAI, {"model": "gpt-5.5"}, ["24h"]),
        (OPENAI, {"model": "gpt-6-sol", "api_protocol": "chat_completions"}, []),
        (OPENAI, {"model": "future-unconfirmed"}, []),
        (
            OPENAI | {"base_url": "https://gateway.invalid/v1"},
            {"model": "gpt-6-sol"},
            [],
        ),
        (
            OPENAI | {"base_url": "https://api.openai.com:9443/v1"},
            {"model": "gpt-6-sol"},
            [],
        ),
        (
            {"provider": "siliconflow", "base_url": "https://api.siliconflow.cn/v1"},
            {"model": "gpt-6-sol"},
            [],
        ),
        (
            {"provider": "deepseek", "base_url": "https://api.deepseek.com"},
            {"model": "deepseek-flash"},
            [],
        ),
    ],
)
def test_only_confirmed_endpoint_model_protocol_get_options(conn, choice, expected):
    cap = resolve_capability(conn, choice)
    assert cap["values"] == expected
    assert select_policy(cap, "default") is None
    with pytest.raises(ValueError):
        select_policy(cap, "72h")


def manual_setup(
    tmp_path, *, protocol="responses", wire="prompt_cache_options", ttl="12h"
):
    settings = configured(tmp_path)
    data = settings.public()
    conn = data["connections"][2]
    choice = data["chat_models"][0]
    choice.update(
        api_protocol=protocol,
        cache_override={"wire": wire, "values": [ttl]},
        cache_retention=ttl,
        cache_for=identity(conn, choice["model"], protocol),
    )
    settings.save(data)
    return settings, choice["id"]


def test_manual_gateway_binding_default_reset_and_old_client_preservation(tmp_path):
    settings, cid = manual_setup(tmp_path)
    data = settings.public()
    before = settings.snapshot(cid)
    assert before["main"]["cache_options"] == {
        "wire": "prompt_cache_options",
        "value": "12h",
    }
    assert before["expansion"]["cache_options"] is None
    assert settings.snapshot("model-b")["main"]["cache_options"] is None
    writes = list(settings.vault.backend.writes)
    for c in data["chat_models"]:
        for k in list(c):
            if k.startswith("cache_"):
                c.pop(k)
    settings.save(data)  # Old clients do not clear the policy.
    assert (
        settings.snapshot(cid)["main"]["cache_options"]
        == before["main"]["cache_options"]
    )
    assert settings.vault.backend.writes == writes
    data = settings.public()
    data["chat_models"][0]["cache_retention"] = "default"
    settings.save(data)
    assert settings.snapshot(cid)["main"]["cache_options"] is None
    assert before["main"]["cache_options"]["value"] == "12h"


@pytest.mark.parametrize("change", ["model", "endpoint", "protocol"])
def test_stale_selection_is_rejected_without_writing_credentials(tmp_path, change):
    settings, cid = manual_setup(tmp_path)
    data = settings.public()
    if change == "model":
        data["chat_models"][0]["model"] = "different-model"
    elif change == "protocol":
        data["chat_models"][0]["api_protocol"] = "chat_completions"
    else:
        data["connections"][2]["base_url"] = "https://different.invalid/v1"
        data["connections"][2]["api_key"] = "synthetic-new"
    before = settings.path.read_bytes()
    writes = list(settings.vault.backend.writes)
    with pytest.raises(ValueError):
        settings.save(data)
    assert (
        settings.path.read_bytes() == before and settings.vault.backend.writes == writes
    )
    for key in ("cache_override", "cache_retention", "cache_for"):
        data["chat_models"][0].pop(key)
    settings.save(data)
    assert settings.snapshot(cid)["main"]["cache_options"] is None


def test_resumed_task_keeps_policy_and_legacy_task_does_not_inherit_new_one(tmp_path):
    settings, cid = manual_setup(tmp_path)
    cfg = research_config(tmp_path, settings.snapshot(cid))
    store = ResearchStore(cfg.sqlite_path)
    tid = store.create_task("Cache check", "AGENT", "test", cfg.agent_model)
    save_snapshot(store, tid, cfg, object())
    latest = replace(cfg, agent_cache_options=None)
    assert (
        restore_snapshot(
            store, store.get_task(tid), latest, object()
        ).agent_cache_options
        == cfg.agent_cache_options
    )
    # A checkpoint created before this feature must retain its original default.
    with store.connect() as db:
        row = db.execute(
            "SELECT config_json FROM task_context_model_snapshots WHERE task_id=?",
            (tid,),
        ).fetchone()
        saved = json.loads(row[0])
        saved.pop("agent_cache_options")
        db.execute(
            "UPDATE task_context_model_snapshots SET config_json=? WHERE task_id=?",
            (json.dumps(saved), tid),
        )
    assert (
        restore_snapshot(store, store.get_task(tid), cfg, object()).agent_cache_options
        is None
    )


def test_manual_schema_is_bounded_and_wire_merges_reasoning_and_output_limit(tmp_path):
    settings, cid = manual_setup(
        tmp_path, protocol="chat_completions", wire="prompt_cache_retention", ttl="2h"
    )
    cfg = research_config(tmp_path, settings.snapshot(cid))
    cfg = replace(
        cfg,
        agent_provider="deepseek",
        agent_reasoning_options={"choice": "enabled", "wire": "thinking"},
    )
    opts = chat_options(cfg.agent_provider, **config_options(cfg))
    assert opts["extra_body"]["prompt_cache_retention"] == "2h"
    assert opts["extra_body"]["thinking"] == {"type": "enabled"}
    from types import SimpleNamespace

    bound = output_options(
        "deepseek", SimpleNamespace(extra_body=opts["extra_body"]), 20000
    )
    assert bound["extra_body"] == opts["extra_body"] | {"max_tokens": 20000}
    for options in (
        {"wire": "anything", "value": "12h"},
        {"wire": "prompt_cache_options", "value": "12h"},
    ):
        with pytest.raises(ValueError):
            wire_body(options, "chat_completions")
    assert config_options(cfg, expansion=True)["cache_options"] is None


def test_connection_test_and_sdk_options_use_same_cache_parameter():
    cfg = OPENAI | {
        "model": "gpt-6-sol",
        "cache_options": {"wire": "prompt_cache_options", "value": "12h"},
    }
    endpoint, payload = connection_test_payload(cfg)
    assert endpoint == "/responses"
    assert payload["prompt_cache_options"] == {"mode": "implicit", "ttl": "12h"}
    assert "prompt_cache_retention" not in payload and payload["store"] is False
