"""Manufacturer defaults must fill omissions without rewriting saved budgets."""

import copy
import json
import pytest
from zotero_research import capacity_catalog as catalog
from zotero_research.settings import Settings, Vault, DEFAULT
from zotero_research.runtime import research_config
from thesis_research.model_capacity import ModelCapacity, ModelCapacityError
from test_model_connections import MemoryVault

CONNECTION = {
    "id": "relay",
    "provider": "openai_compatible",
    "base_url": "https://relay.example.invalid/v1",
}


def configured(tmp_path, model="zai-org/GLM-5.3-Flash", **overrides):
    settings = Settings(tmp_path, "catalog-test", Vault("catalog-test", MemoryVault()))
    payload = copy.deepcopy(DEFAULT)
    payload["connections"].append(
        dict(CONNECTION, name="Test relay", api_key="synthetic-key")
    )
    payload["roles"]["main"] = {"connection": "relay", "model": model}
    payload["chat_models"] = [
        dict(
            id="catalog-model", name=model, connection="relay", model=model, **overrides
        )
    ]
    settings.save(payload)
    return settings


def test_bundled_catalog_is_unambiguous_and_has_official_provenance():
    data = json.loads(catalog.CATALOG_PATH.read_text())
    seen = set()
    for row in data["models"]:
        assert row["source_urls"] and all(
            s.startswith("https://") for s in row["source_urls"]
        )
        assert row["verified_on"] and row["published_context"]
        for field in catalog.FIELDS:
            assert row[field] is None or type(row[field]) is int and row[field] > 0
        for name in [row["model"], *row.get("aliases", [])]:
            assert name not in seen, name
            seen.add(name)
        if row["context_window"] and row["max_output_tokens"]:
            ModelCapacity(row["context_window"], row["max_output_tokens"]).validate()


@pytest.mark.parametrize(
    "base",
    [
        "https://api.z.ai/api/paas/v4",
        "https://relay.example.invalid/v1",
        "https://api.siliconflow.cn/v1",
        "http://127.0.0.1:8080/v1",
        "https://relay.example.invalid:8443/v1",
    ],
)
@pytest.mark.parametrize("model", ["glm-5.3-flash", "zai-org/GLM-5.3-Flash"])
def test_manufacturer_spec_applies_to_explicit_alias_on_any_platform(base, model):
    assert catalog.defaults_for(dict(CONNECTION, base_url=base), model)["values"] == {
        "context_window": 1000000,
        "max_output_tokens": 128000,
    }


@pytest.mark.parametrize(
    "model",
    [
        "glm-5.3-flash-custom",
        "glm-5.3-flash-quantized",
        "vendor/glm-5.3-flash",
        "unknown",
        "",
    ],
)
def test_unknown_or_similar_name_does_not_inherit_capacity(model):
    assert catalog.defaults_for(CONNECTION, model) == {}


def test_saved_override_and_existing_context_budget_unchanged(tmp_path):
    settings = configured(
        tmp_path,
        context_window=900000,
        max_output_tokens=32000,
        capabilities_source="manual",
    )
    before = settings.path.read_bytes()
    role = settings.snapshot("catalog-model")["main"]
    assert (role["context_window"], role["max_output_tokens"]) == (900000, 32000)
    assert role["capabilities_source"] == "manual"
    public = settings.public()["chat_models"][0]
    assert public["capacity_defaults"]["values"]["context_window"] == 1000000
    assert settings.path.read_bytes() == before


def test_empty_capacity_resolves_in_real_request_configuration_without_persisting(
    tmp_path,
):
    settings = configured(tmp_path)
    before = settings.path.read_bytes()
    public = settings.public()
    assert public["chat_models"][0].get("context_window") is None
    roles = settings.snapshot("catalog-model")
    cfg = research_config(tmp_path, roles)
    cap = ModelCapacity.from_config(cfg)
    assert (cap.window, cap.max_output, cap.output_reserve, cap.alpha, cap.beta) == (
        1000000,
        128000,
        20000,
        0.8,
        0.16,
    )
    assert roles["expansion"]["context_window"] == 1000000
    assert settings.path.read_bytes() == before
    settings.save(public)
    saved = json.loads(settings.path.read_text())["chat_models"][0]
    assert (
        saved.get("context_window") is None and saved.get("max_output_tokens") is None
    )
    assert "capacity_defaults" not in saved


def test_partial_override_only_fills_missing_field(tmp_path):
    settings = configured(tmp_path, context_window=800000)
    role = settings.snapshot("catalog-model")["main"]
    assert (role["context_window"], role["max_output_tokens"]) == (800000, 128000)
    assert settings.public()["chat_models"][0].get("max_output_tokens") is None


def test_unknown_and_partial_official_specs_do_not_claim_complete_configuration(
    tmp_path,
):
    settings = configured(tmp_path, "grok-4.7")
    cfg = research_config(tmp_path, settings.snapshot("catalog-model"))
    assert cfg.model_context_tokens == 500000 and not cfg.model_max_output_tokens
    with pytest.raises(ModelCapacityError):
        ModelCapacity.from_config(cfg)


def test_special_output_modes_do_not_silently_enable_long_decode():
    assert (
        catalog.defaults_for(CONNECTION, "gemini-4-neon")["values"]["max_output_tokens"]
        == 65536
    )
    assert (
        catalog.defaults_for(CONNECTION, "qwen4-max")["values"]["max_output_tokens"]
        == 131072
    )
    assert (
        catalog.defaults_for(CONNECTION, "glm-5.4")["values"]["max_output_tokens"]
        == 128000
    )


def test_catalog_does_not_mutate_input():
    choice = {
        "model": "glm-5.3-flash",
        "context_window": 800000,
        "max_output_tokens": None,
    }
    before = copy.deepcopy(choice)
    resolved = catalog.with_defaults(CONNECTION, choice)
    assert choice == before and resolved["max_output_tokens"] == 128000


def test_corrupt_catalog_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / "bad.json"
    path.write_text("broken")
    monkeypatch.setattr(catalog, "CATALOG_PATH", path)
    catalog._entries.cache_clear()
    try:
        assert catalog.defaults_for(CONNECTION, "glm-5.3-flash") == {}
    finally:
        catalog._entries.cache_clear()


@pytest.mark.parametrize(
    "model", ["kimi-k2.6", "moonshotai/Kimi-K2.6", "Pro/moonshotai/Kimi-K2.6"]
)
def test_kimi_k26_official_shared_window_and_existing_request_reserve(tmp_path, model):
    settings = configured(tmp_path, model)
    before = settings.path.read_bytes()
    cfg = research_config(tmp_path, settings.snapshot("catalog-model"))
    cap = ModelCapacity.from_config(cfg)
    assert (cap.window, cap.max_output, cap.output_reserve) == (262144, 262144, 20000)
    assert cap.trigger_tokens + cap.output_reserve <= 262144
    assert settings.path.read_bytes() == before
    defaults = settings.public()["chat_models"][0]["capacity_defaults"]
    assert "减去输入" in defaults["note"]
    assert (
        "https://www.kimi.com/help/kimi-api/api-troubleshooting"
        in defaults["source_urls"]
    )
    payload = settings.public()
    payload["chat_models"][0].update(context_window=200000, max_output_tokens=32000)
    settings.save(payload)
    role = settings.snapshot("catalog-model")["main"]
    assert (role["context_window"], role["max_output_tokens"]) == (200000, 32000)
