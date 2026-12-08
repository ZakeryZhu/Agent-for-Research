import httpx
import pytest

from test_model_connections import configured
from thesis_research.reasoning_capabilities import (
    resolve_capability,
    identity,
    select_reasoning,
    discovered_capability,
    wire_options,
)
from thesis_research.model_protocol import chat_options, connection_test_payload
from zotero_research.runtime import research_config
from thesis_research.task_snapshot import save_snapshot, restore_snapshot
from thesis_research.store import ResearchStore

OPENAI = {"provider": "openai_compatible", "base_url": "https://api.openai.com/v1"}
DS = {"provider": "deepseek", "base_url": "https://api.deepseek.com"}
SF = {"provider": "siliconflow", "base_url": "https://api.siliconflow.cn/v1"}


@pytest.mark.parametrize(
    "conn,model,choices",
    [
        (
            OPENAI,
            "gpt-6-sol",
            ["default", "none", "low", "medium", "high", "xhigh", "max"],
        ),
        (OPENAI, "gpt-6-astra", ["default", "low", "medium", "high", "xhigh", "max"]),
        (OPENAI, "gpt-5", ["default", "minimal", "low", "medium", "high"]),
        (OPENAI, "gpt-5.2-codex", ["default", "low", "medium", "high", "xhigh"]),
        (OPENAI, "gpt-4.1", ["default"]),
        (DS, "deepseek-flash", ["default", "none", "low", "high", "max"]),
        (SF, "Pro/zai-org/GLM-5.2", ["default", "none", "high", "max"]),
        (SF, "Qwen/Qwen3-8B", ["default", "none", "enabled"]),
        (SF, "unannounced-model", ["default"]),
        (OPENAI | {"base_url": "https://gateway.invalid/v1"}, "gpt-6-sol", ["default"]),
        (
            DS | {"base_url": "https://api.deepseek.com:9443"},
            "deepseek-flash",
            ["default"],
        ),
    ],
)
def test_exact_provider_endpoint_model_capabilities(conn, model, choices):
    cap = resolve_capability(conn, {"model": model})
    assert cap["choices"] == choices
    with pytest.raises(ValueError):
        select_reasoning(cap, "unconfirmed")


def test_provider_metadata_wins_and_custom_effort_needs_no_model_name_heuristic():
    conn = OPENAI | {"base_url": "https://private.invalid/v1"}
    row = {
        "id": "completely-new-model",
        "reasoning": {"supported_efforts": ["fast", "balanced", "thorough"]},
    }
    cap = resolve_capability(
        conn, {"model": row["id"]}, discovered_capability(row, conn, "chat_completions")
    )
    assert cap["choices"] == ["default", "fast", "balanced", "thorough"]
    assert wire_options(select_reasoning(cap, "balanced"), "chat_completions") == {
        "reasoning_effort": "balanced"
    }
    row = {
        "id": "deepseek-flash",
        "effort": {"supported_levels": ["low", "high"], "default_level": "low"},
    }
    cap = resolve_capability(
        DS, {"model": row["id"]}, discovered_capability(row, DS, "chat_completions")
    )
    assert cap["choices"] == ["default", "none", "low", "high"]
    assert (
        discovered_capability(
            {"effort": {"supported_levels": ["high", "high"]}}, DS, "chat_completions"
        )
        is None
    )


@pytest.mark.parametrize(
    "conn,model,selected,expected",
    [
        (OPENAI, "gpt-6-sol", "high", {"reasoning_effort": "high"}),
        (
            DS,
            "deepseek-flash",
            "low",
            {
                "reasoning_effort": "low",
                "extra_body": {"thinking": {"type": "enabled"}},
            },
        ),
        (
            DS,
            "deepseek-flash",
            "none",
            {"extra_body": {"thinking": {"type": "disabled"}}},
        ),
        (
            SF,
            "Pro/zai-org/GLM-5.2",
            "max",
            {"reasoning_effort": "max", "extra_body": {"enable_thinking": True}},
        ),
        (
            SF,
            "Qwen/Qwen3-8B",
            "budget:512",
            {"extra_body": {"enable_thinking": True, "thinking_budget": 512}},
        ),
        (SF, "Qwen/Qwen3-8B", "none", {"extra_body": {"enable_thinking": False}}),
    ],
)
def test_selection_drives_sdk_and_connection_test_same_wire(
    conn, model, selected, expected
):
    cap = resolve_capability(conn, {"model": model})
    option = select_reasoning(cap, selected)
    sdk = chat_options(
        conn["provider"], base_url=conn["base_url"], reasoning_options=option
    )
    for key, value in expected.items():
        assert sdk[key] == value
    endpoint, payload = connection_test_payload(
        conn | {"model": model, "reasoning_options": option}
    )
    if "extra_body" in expected:
        for key, value in expected["extra_body"].items():
            assert payload[key] == value
    if "reasoning_effort" in expected:
        assert (
            payload["reasoning"]["effort"]
            if endpoint == "/responses"
            else payload["reasoning_effort"]
        ) == expected["reasoning_effort"]
    default = chat_options(
        conn["provider"],
        base_url=conn["base_url"],
        reasoning_options=select_reasoning(cap, "default"),
    )
    assert "reasoning_effort" not in default and "extra_body" not in default


def test_budget_bounds_and_nonstandard_protocol_rejected():
    cap = resolve_capability(SF, {"model": "Qwen/Qwen3-8B"})
    for value in ("budget:127", "budget:32769", "budget:1.5", "low"):
        with pytest.raises(ValueError):
            select_reasoning(cap, value)
    assert resolve_capability(
        OPENAI, {"model": "gpt-6-sol", "api_protocol": "chat_completions"}
    )["choices"] == ["default", "none"]


def test_bad_discovery_cache_cannot_break_settings_or_invent_toggle(tmp_path):
    from thesis_research.reasoning_capabilities import validate_capability, choices_for

    settings = configured(tmp_path)
    (settings.directory / "model-reasoning.json").write_text("[]", "utf-8")
    assert settings.public()["chat_models"]
    assert resolve_capability(DS, {"model": "deepseek-flash"}, {"mode": "broken"})[
        "choices"
    ] == ["default", "none", "low", "high", "max"]
    assert choices_for(validate_capability({"mode": "none", "toggle": True})) == [
        "default"
    ]
    with pytest.raises(ValueError):
        validate_capability(
            {"mode": "effort", "levels": ["low"], "wire": "effort", "toggle": True}
        )


def test_manual_capabilities_are_scoped_snapshot_is_immutable_and_legacy_is_preserved(
    tmp_path,
):
    settings = configured(tmp_path)
    payload = settings.public()
    choice = payload["chat_models"][0]
    conn = payload["connections"][2]
    choice.update(
        reasoning_override={
            "mode": "effort",
            "levels": ["low", "high"],
            "wire": "effort",
        },
        reasoning_for=identity(conn, choice["model"]),
    )
    settings.save(payload)
    first = settings.snapshot(model_choice=choice["id"], reasoning_choice="high")
    assert first["main"]["reasoning_options"]["choice"] == "high"
    assert first["expansion"]["reasoning_options"] == first["main"]["reasoning_options"]
    with pytest.raises(ValueError):
        settings.snapshot(model_choice="model-b", reasoning_choice="high")
    cfg = research_config(tmp_path, first)
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("q", "AGENT", "test", cfg.agent_model)
    save_snapshot(store, task, cfg, object())
    second = research_config(
        tmp_path, settings.snapshot(model_choice=choice["id"], reasoning_choice="low")
    )
    resumed = restore_snapshot(store, store.get_task(task), second, object())
    assert resumed.agent_reasoning_options["choice"] == "high"
    assert second.agent_reasoning_options["choice"] == "low"
    payload = settings.public()
    payload["chat_models"][0]["api_protocol"] = "responses"
    before = settings.path.read_bytes()
    with pytest.raises(ValueError):
        settings.save(payload)  # stale manual binding
    assert settings.path.read_bytes() == before
    payload["chat_models"][0].pop("reasoning_override")
    payload["chat_models"][0].pop("reasoning_for")
    settings.save(payload)
    assert settings.public()["chat_models"][0]["reasoning_capabilities"]["choices"] == [
        "default"
    ]


def test_discovery_persists_explicit_capabilities_without_keys(tmp_path, monkeypatch):
    settings = configured(tmp_path)
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "shared-model",
                            "reasoning": {"supported_efforts": ["low", "high"]},
                        }
                    ]
                },
            )
        )
    )
    monkeypatch.setattr(httpx, "Client", lambda **kw: client)
    conn = settings.public()["connections"][2]
    result = settings.discover_models(conn)
    assert result["models"][0]["reasoning_capabilities"]["choices"] == [
        "default",
        "low",
        "high",
    ]
    assert settings.public()["chat_models"][0]["reasoning_capabilities"]["choices"] == [
        "default",
        "low",
        "high",
    ]
    assert settings.public()["chat_models"][1]["reasoning_capabilities"]["choices"] == [
        "default"
    ]
    assert "synthetic" not in (tmp_path / "model-reasoning.json").read_text("utf-8")
