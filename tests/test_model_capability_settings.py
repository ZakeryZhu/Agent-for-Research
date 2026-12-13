"""Model-specific capacity migration and task entry checks; no provider traffic."""

import json
import re
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from zotero_research.settings import discovered_capabilities
from zotero_research.runtime import research_config, PluginWorkspace
from thesis_research.model_capacity import ModelCapacity
from thesis_research.store import ResearchStore
from test_model_connections import configured, EmptyScope


def test_capabilities_follow_selected_connection_and_snapshot_is_immutable(tmp_path):
    settings = configured(tmp_path)
    payload = settings.public()
    other = next(c for c in payload["chat_models"] if c["id"] == "model-b")
    other.update(context_window=200_000, max_output_tokens=24_000)
    settings.save(payload)
    first = settings.snapshot("model-a")
    second = settings.snapshot("model-b")
    assert first["main"]["model"] == second["main"]["model"]
    assert first["main"]["context_window"] == 1_000_000
    assert second["main"]["context_window"] == 200_000
    cfg = research_config(tmp_path, first)
    cap = ModelCapacity.from_config(cfg)
    assert (cap.trigger_tokens, cap.recent_tokens) == (800_000, 156_800)
    payload = settings.public()
    next(c for c in payload["chat_models"] if c["id"] == "model-a")[
        "context_window"
    ] = 500_000
    settings.save(payload)
    assert first["main"]["context_window"] == 1_000_000
    assert settings.snapshot("model-a")["main"]["context_window"] == 500_000


def test_missing_capabilities_do_not_block_history_but_reject_new_task(tmp_path):
    settings = configured(tmp_path)
    payload = settings.public()
    for c in payload["chat_models"]:
        c.update(context_window=None, max_output_tokens=None)
    settings.save(payload)
    assert settings.public()["chat_models"]
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    scope = EmptyScope()
    rt = SimpleNamespace(
        directory=tmp_path,
        settings=settings,
        store=store,
        registry=scope,
        facade=SimpleNamespace(store=store),
    )
    chat = PluginWorkspace(rt)
    request = SimpleNamespace(
        model_choice="model-a",
        model=None,
        model_connection=None,
        question="test",
        request_id="first-test",
    )
    with pytest.raises(HTTPException) as exc:
        chat.start(cid, request)
    assert exc.value.status_code == 422 and "高级设置" in exc.value.detail
    assert (
        not store.list_tasks()
        and not store.conversation_messages(cid)
        and scope.reads == 0
    )


def test_legacy_memory_can_reference_removed_connection_without_runtime_lookup(
    tmp_path, monkeypatch
):
    settings = configured(tmp_path)
    saved = settings.read()
    saved["roles"]["memory"] = {
        "connection": "removed-memory",
        "model": "old-memory",
        "follow_main": False,
    }
    settings.path.write_text(json.dumps(saved), "utf-8")
    original = settings.vault.get
    monkeypatch.setattr(
        settings.vault,
        "get",
        lambda cid: (
            pytest.fail("Legacy memory key lookup")
            if cid == "removed-memory"
            else original(cid)
        ),
    )
    settings.save(settings.public())
    roles = settings.snapshot("model-a")
    assert "memory" not in roles and roles["expansion"] == roles["main"]
    assert settings.read()["roles"]["memory"] == saved["roles"]["memory"]
    with pytest.raises(ValueError, match="已停用"):
        settings.test_role("memory")


def test_discovery_reads_only_explicit_capabilities_and_never_guesses_by_name():
    assert discovered_capabilities({"id": "world-best-1M-pro"}) == {}
    assert discovered_capabilities(
        {"context_window": 1_048_576, "max_output_tokens": 393_216}
    ) == {
        "context_window": 1_048_576,
        "max_output_tokens": 393_216,
        "capabilities_source": "provider",
    }
    assert (
        discovered_capabilities({"context_window": True, "max_output_tokens": "128K"})
        == {}
    )
    assert (
        discovered_capabilities({"context_length": 200_000, "output_limit": 32_000})[
            "max_output_tokens"
        ]
        == 32_000
    )


@pytest.mark.parametrize("value", [True, -1, 3.14, "1M", 100_000_001])
def test_invalid_capacity_fails_before_any_credential_write(tmp_path, value):
    settings = configured(tmp_path)
    payload = settings.public()
    payload["chat_models"][0]["context_window"] = value
    payload["connections"][0]["clear_key"] = True
    before = settings.path.read_bytes(), list(settings.vault.backend.writes)
    with pytest.raises(ValueError):
        settings.save(payload)
    assert (settings.path.read_bytes(), settings.vault.backend.writes) == before


def test_changed_provider_endpoint_does_not_inherit_previous_capabilities(tmp_path):
    settings = configured(tmp_path)
    payload = settings.public()
    c = next(c for c in payload["connections"] if c["id"] == "custom-a")
    c.update(base_url="https://another.example.invalid/v1", api_key="new-synthetic-key")
    settings.save(payload)
    assert "context_window" not in settings.snapshot("model-a")["main"]
    assert settings.snapshot("model-b")["main"]["context_window"] == 1_000_000


def test_ui_removes_memory_picker_and_exposes_capabilities():
    from pathlib import Path

    source = (Path(__file__).parents[1] / "plugin/controller.js").read_text("utf-8")
    assert not re.search(
        r"\[\s*['\"]memory['\"]\s*,\s*['\"]记忆模型['\"]\s*,\s*['\"]chat['\"]\s*\]",
        source,
    )
    assert "添加并测试所选模型" in source and "/settings/test-model/" in source
    assert re.search(r"\binput\.type\s*=\s*['\"]number['\"]", source)
    assert re.search(r"\binput\.dataset\.field\s*=\s*key\b", source)
    assert re.search(r"['\"]context_window['\"]\s*,\s*contextWindow\b", source)
    assert re.search(r"['\"]max_output_tokens['\"]\s*,\s*maxOutput\b", source)
