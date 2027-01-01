"""Explicit model discovery and endpoint-bound credentials; entirely offline."""

import copy
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from zotero_research.api import create_app
from zotero_research.settings import DEFAULT, EMPTY, MODEL_LIST_LIMIT, Settings, Vault


class Keyring:
    def __init__(self):
        self.values = {}
        self.writes = []

    def get_password(self, service, key):
        return self.values.get((service, key))

    def set_password(self, service, key, value):
        self.writes.append((key, value))
        self.values[service, key] = value

    def delete_password(self, service, key):
        self.writes.append((key, None))
        self.values.pop((service, key), None)


@pytest.fixture
def settings(tmp_path):
    store = Settings(tmp_path, "discovery-test", Vault("discovery-test", Keyring()))
    config = copy.deepcopy(DEFAULT)
    for conn in config["connections"]:
        conn["api_key"] = "test-secret-" + conn["id"]
    config["connections"].append(
        {
            "id": "custom",
            "name": "自定义",
            "provider": "openai_compatible",
            "base_url": "https://custom.example.invalid/v1",
            "api_key": "test-secret-custom",
        }
    )
    store.save(config)
    return store


def draft(settings, cid="custom"):
    return next(
        copy.deepcopy(c) for c in settings.read()["connections"] if c["id"] == cid
    )


def mock_http(monkeypatch, handler):
    original = httpx.Client
    options, requests = [], []

    def respond(request):
        requests.append(request)
        return handler(request)

    def client(**kwargs):
        options.append(kwargs.copy())
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    return requests, options


@pytest.mark.parametrize(
    "kind,sub_type",
    [("chat", "chat"), ("embedding", "embedding"), ("rerank", "reranker")],
)
def test_siliconflow_official_filters_saved_key_and_no_mutation(
    settings, monkeypatch, kind, sub_type
):
    before = settings.path.read_bytes(), list(settings.vault.backend.writes)
    calls, options = mock_http(
        monkeypatch,
        lambda req: httpx.Response(
            200,
            json={
                "data": [
                    {"id": "z-model"},
                    {"id": "a-model", "name": "模型 A"},
                    {"id": "z-model"},
                    {"id": None},
                    "bad",
                    {"name": "no-id"},
                ]
            },
        ),
    )
    result = settings.discover_models(draft(settings, "siliconflow"), kind)
    if kind == "chat":
        for row in result["models"]:
            assert row.pop("reasoning_capabilities")["choices"] == ["default"]
    assert result == {
        "models": [
            {"id": "a-model", "name": "模型 A"},
            {"id": "z-model", "name": "z-model"},
        ],
        "kind": kind,
        "filtered": True,
        "truncated": False,
    }
    assert len(calls) == 1 and calls[0].method == "GET"
    assert calls[0].url.path == "/v1/models" and dict(calls[0].url.params) == {
        "sub_type": sub_type
    }
    assert calls[0].headers["authorization"] == "Bearer test-secret-siliconflow"
    assert calls[0].content == b""
    assert options == [{"timeout": 15, "follow_redirects": False}]
    assert (settings.path.read_bytes(), settings.vault.backend.writes) == before


def test_generic_discovery_new_key_not_saved_and_models_exact(settings, monkeypatch):
    conn = draft(settings)
    conn.update(
        base_url="https://draft.example.invalid/api/v1/",
        api_key="draft-secret",
        session_only=True,
    )
    before = (
        settings.path.read_bytes(),
        list(settings.vault.backend.writes),
        dict(settings.vault.session),
    )
    calls, _ = mock_http(
        monkeypatch,
        lambda req: httpx.Response(
            200,
            json={
                "data": [
                    {"id": "Vendor/Case-Sensitive:2", "name": "Official display"},
                    {"id": "same-model"},
                    {"id": "draft-secret"},
                    {"id": "safe-model", "name": "draft-secret"},
                ]
            },
        ),
    )
    result = settings.discover_models(conn, "embedding")
    assert result["filtered"] is False and result["notice"]
    assert result["models"] == [
        {"id": "Vendor/Case-Sensitive:2", "name": "Official display"},
        {"id": "safe-model", "name": "safe-model"},
        {"id": "same-model", "name": "same-model"},
    ]
    assert str(calls[0].url) == "https://draft.example.invalid/api/v1/models"
    assert calls[0].headers["authorization"] == "Bearer draft-secret"
    assert "draft-secret" not in json.dumps(result)
    assert (
        settings.path.read_bytes(),
        settings.vault.backend.writes,
        settings.vault.session,
    ) == before


@pytest.mark.parametrize("change", ["url", "provider", "id", "cleared", "no-key"])
def test_saved_key_never_reused_for_changed_or_missing_endpoint(
    settings, monkeypatch, change
):
    conn = draft(settings)
    if change == "url":
        conn["base_url"] = "https://other.example.invalid/v1"
    elif change == "provider":
        conn["provider"] = "deepseek"
    elif change == "id":
        conn["id"] = "orphan"
        settings.vault.put("orphan", "orphan-secret")
    elif change == "cleared":
        conn["clear_key"] = True
    else:
        settings.vault.clear(conn["id"])
    calls, _ = mock_http(monkeypatch, lambda req: pytest.fail("must not send request"))
    with pytest.raises(ValueError):
        settings.discover_models(conn)
    assert calls == []


def test_read_public_and_discovery_do_not_persist_legacy_migration(
    tmp_path, monkeypatch
):
    store = Settings(tmp_path, "legacy-models", Vault("legacy-models", Keyring()))
    store.path.write_text(json.dumps(DEFAULT, indent=3), "utf-8")
    store.vault.put("deepseek", "legacy-secret")
    before = store.path.read_bytes(), list(store.vault.backend.writes)
    calls, _ = mock_http(
        monkeypatch,
        lambda req: httpx.Response(200, json={"data": [{"id": "deepseek-flash"}]}),
    )
    store.read()
    store.public()
    assert not calls
    result = store.discover_models(draft(store, "deepseek"))
    assert result["models"][0].pop("reasoning_capabilities")["choices"] == [
        "default",
        "none",
        "low",
        "high",
        "max",
    ]
    assert result["models"][0].pop("capacity_defaults")["values"] == {
        "context_window": 1048576,
        "max_output_tokens": 393216,
    }
    assert result["models"] == [{"id": "deepseek-flash", "name": "deepseek-flash"}]
    assert not calls[0].url.query
    assert (store.path.read_bytes(), store.vault.backend.writes) == before


@pytest.mark.parametrize("kind", ["embedding", "rerank"])
def test_deepseek_does_not_claim_chat_models_support_other_roles(
    settings, monkeypatch, kind
):
    calls, _ = mock_http(monkeypatch, lambda req: pytest.fail("unsupported role"))
    result = settings.discover_models(draft(settings, "deepseek"), kind)
    assert result["models"] == [] and result["filtered"] and result["notice"]
    assert not calls


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 429, 500, 503])
def test_http_errors_are_sanitized_and_never_redirect(settings, monkeypatch, status):
    calls, _ = mock_http(
        monkeypatch,
        lambda req: httpx.Response(
            status,
            headers={"location": "https://other.example.invalid/"},
            text="test-secret-custom private server response",
        ),
    )
    with pytest.raises(ValueError) as exc:
        settings.discover_models(draft(settings))
    assert "test-secret" not in str(exc.value) and "private server" not in str(
        exc.value
    )
    assert f"HTTP {status}" in str(exc.value)
    expected = {
        302: "重定向",
        400: "接口类型",
        401: "API Key",
        403: "权限",
        404: "Base URL",
        429: "配额",
        500: "网关",
        503: "网关",
    }
    assert expected[status] in str(exc.value)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "failure", ["timeout", "value-error", "json", "shape", "large", "encoded-large"]
)
def test_transport_and_malformed_response_errors_never_echo_credentials(
    settings, monkeypatch, failure
):
    def response(request):
        secret = "test-secret-custom private server response"
        if failure == "timeout":
            raise httpx.ReadTimeout(secret, request=request)
        if failure == "value-error":
            raise ValueError(secret)
        if failure == "json":
            return httpx.Response(200, text=secret)
        if failure == "shape":
            return httpx.Response(200, json={"error": secret})
        body = ("x" * (2 * 1024 * 1024 + 1)).encode()
        if failure == "encoded-large":
            import gzip

            return httpx.Response(
                200, content=gzip.compress(body), headers={"Content-Encoding": "gzip"}
            )
        return httpx.Response(200, content=body)

    mock_http(monkeypatch, response)
    with pytest.raises(ValueError) as exc:
        settings.discover_models(draft(settings))
    assert "test-secret" not in str(exc.value) and "private server" not in str(
        exc.value
    )


def test_list_length_is_bounded_and_sorted(settings, monkeypatch):
    rows = [{"id": f"model-{i:04}"} for i in reversed(range(MODEL_LIST_LIMIT + 5))]
    mock_http(monkeypatch, lambda req: httpx.Response(200, json={"data": rows}))
    result = settings.discover_models(draft(settings))
    assert result["truncated"] and len(result["models"]) == MODEL_LIST_LIMIT
    assert result["models"][0]["id"] == "model-0000"


@pytest.mark.parametrize(
    "bad",
    [
        "http://cloud.example.invalid/v1",
        "https://user:secret@example.invalid/v1",
        "https://example.invalid/v1?secret=abc",
        "https://example.invalid/v1#part",
        "https://example.invalid:bad/v1",
        "https://[invalid",
    ],
)
def test_bad_urls_fail_before_network(settings, monkeypatch, bad):
    conn = draft(settings)
    conn.update(base_url=bad, api_key="explicit-secret")
    calls, _ = mock_http(monkeypatch, lambda req: pytest.fail("invalid URL"))
    with pytest.raises(ValueError):
        settings.discover_models(conn)
    assert not calls


def test_loopback_http_allowed_with_explicit_key(settings, monkeypatch):
    conn = draft(settings)
    conn.update(base_url="http://127.0.0.1:11434/v1", api_key="local-placeholder")
    calls, _ = mock_http(
        monkeypatch,
        lambda req: httpx.Response(200, json={"data": [{"id": "local-model"}]}),
    )
    assert settings.discover_models(conn)["models"][0]["id"] == "local-model"
    assert str(calls[0].url) == "http://127.0.0.1:11434/v1/models"


@pytest.mark.parametrize("change", ["url", "provider", "blank-key"])
def test_save_changed_keyed_endpoint_requires_new_or_cleared_key_before_any_write(
    settings, change
):
    payload = settings.public()
    payload["connections"][0]["clear_key"] = True
    target = payload["connections"][2]
    if change == "provider":
        target["provider"] = "deepseek"
    else:
        target["base_url"] = "https://changed.example.invalid/v1"
    if change == "blank-key":
        target["api_key"] = "   "
    before = settings.path.read_bytes(), list(settings.vault.backend.writes)
    with pytest.raises(ValueError):
        settings.save(payload)
    assert (settings.path.read_bytes(), settings.vault.backend.writes) == before


@pytest.mark.parametrize("mode", ["new-key", "clear"])
def test_save_changed_endpoint_accepts_explicit_key_decision(settings, mode):
    payload = settings.public()
    conn = payload["connections"][2]
    conn["base_url"] = "https://changed.example.invalid/v1"
    if mode == "new-key":
        conn["api_key"] = "new-endpoint-secret"
    else:
        conn["clear_key"] = True
    settings.save(payload)
    assert settings.vault.get("custom") == (
        "new-endpoint-secret" if mode == "new-key" else None
    )
    assert "secret" not in settings.path.read_text("utf-8")


def test_save_preserves_existing_unrecognized_fields_and_hidden_expansion(settings):
    value = settings.read()
    value["future_top"] = {"enabled": True}
    value["connections"][2]["future_connection"] = {"region": "test"}
    value["roles"]["memory"]["future_role_option"] = {"mode": "special"}
    value["roles"]["future_role"] = {"enabled": True}
    value["roles"]["expansion"] = {
        "connection": "custom",
        "model": "legacy-expander",
        "future_expansion": True,
    }
    value["chat_models"][0]["future_choice"] = {"tag": "keep"}
    settings.path.write_text(json.dumps(value), "utf-8")
    payload = settings.public()
    payload.pop("future_top")
    payload["roles"].pop("future_role")
    payload["roles"]["memory"].pop("future_role_option")
    payload["connections"][2].pop("future_connection")
    payload["chat_models"][0].pop("future_choice")
    settings.save(payload)
    after = settings.read()
    assert after["future_top"] == value["future_top"]
    assert after["roles"]["future_role"] == value["roles"]["future_role"]
    assert after["roles"]["memory"] == value["roles"]["memory"]
    assert after["roles"]["expansion"] == value["roles"]["expansion"]
    assert after["connections"][2] == value["connections"][2]
    assert after["chat_models"][0] == value["chat_models"][0]
    snapshot = settings.snapshot()
    assert (
        snapshot["expansion"] == snapshot["main"]
        and snapshot["expansion"] is not snapshot["main"]
    )


def test_changed_endpoint_session_key_cannot_fall_back_to_old_persistent_key(settings):
    payload = settings.public()
    payload["connections"][2].update(
        base_url="https://changed.example.invalid/v1",
        api_key="new-session-secret",
        session_only=True,
    )
    settings.save(payload)
    assert settings.vault.get("custom") == "new-session-secret"
    # A backend restart discards session credentials; the old endpoint's key
    # must no longer be available through the operating-system credential store.
    restarted = Vault("discovery-test", settings.vault.backend)
    assert restarted.get("custom") is None
    assert restarted.get("deepseek") == "test-secret-deepseek"


def test_authenticated_discovery_api_no_secret_validation_echo(
    settings, monkeypatch, tmp_path
):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "api-home"))
    created = []

    def factory(directory, namespace):
        created.append(namespace)
        return SimpleNamespace(
            settings=settings, worker=SimpleNamespace(close=lambda: None)
        )

    calls, _ = mock_http(
        monkeypatch,
        lambda req: httpx.Response(200, json={"data": [{"id": "api-model"}]}),
    )
    with TestClient(create_app("pairing-token", factory)) as client:
        url = "/v1/discovery-test/settings/models"
        body = {"connection": draft(settings), "kind": "chat"}
        assert client.post(url, json=body).status_code == 401
        assert not created and not calls
        headers = {"authorization": "Bearer pairing-token"}
        assert (
            client.post(
                url,
                json=body,
                headers=headers | {"origin": "https://untrusted.invalid"},
            ).status_code
            == 403
        )
        health = client.get("/v1/health", headers=headers).json()
        assert "model_discovery_v1" in health["capabilities"]
        result = client.post(url, json=body, headers=headers)
        assert (
            result.status_code == 200
            and result.json()["models"][0]["id"] == "api-model"
        )
        assert result.headers["cache-control"] == "no-store"
        for bad in (
            [{"api_key": "do-not-echo-secret"}],
            {"connection": {"api_key": "do-not-echo-secret"}},
            {"connection": draft(settings), "kind": ["do-not-echo-secret"]},
        ):
            failed = client.post(url, json=bad, headers=headers)
            assert failed.status_code == 422 and "do-not-echo-secret" not in failed.text
        failed = client.post(
            url, content='{"api_key":"do-not-echo-secret",', headers=headers
        )
        assert failed.status_code == 422 and "do-not-echo-secret" not in failed.text
        failed = client.post(
            url,
            json={"connection": draft(settings), "unused": "x" * 65536},
            headers=headers,
        )
        assert failed.status_code == 422
        assert len(calls) == 1


def test_first_run_is_neutral_without_disk_mutation_or_credential_lookup(
    tmp_path, monkeypatch
):
    store = Settings(tmp_path, "fresh-neutral", Vault("fresh-neutral", Keyring()))
    monkeypatch.setattr(
        store.vault,
        "get",
        lambda key: pytest.fail("fresh settings must not borrow a key"),
    )
    assert store.read() == EMPTY
    public = store.public()
    assert public["connections"] == public["chat_models"] == []
    assert public["default_model_choice"] is None and public["configured"] is False
    assert public["roles"]["memory"] == {
        "connection": "",
        "model": "",
        "follow_main": True,
    }
    # Installed direct clients (including DeepSeek Harness) are discoverable;
    # that must not preconfigure any API service or select a client by default.
    api_settings = {k: v for k, v in public.items() if k != "external_clients"}
    assert not any(
        name in json.dumps(api_settings).lower() for name in ("deepseek", "siliconflow")
    )
    assert public["external_clients"]["default"] == "api"
    snapshot = store.snapshot()
    for role in set(DEFAULT["roles"]) - {"memory"}:
        assert snapshot[role] == {
            "id": "",
            "name": "未配置",
            "provider": "openai_compatible",
            "base_url": "",
            "model": "",
            "key": None,
        }
    assert not store.path.exists() and not list(tmp_path.iterdir())
    assert store.vault.backend.writes == []


def test_first_arbitrary_connection_needs_no_other_service_and_memory_follows_each_choice(
    tmp_path,
):
    store = Settings(tmp_path, "fresh-config", Vault("fresh-config", Keyring()))
    saved = store.save(
        {
            "connections": [
                {
                    "id": "my-service",
                    "name": "我的服务",
                    "provider": "openai_compatible",
                    "base_url": "https://models.example.invalid/v1",
                    "api_key": "my-service-secret",
                }
            ],
            "roles": {
                "main": {"connection": "my-service", "model": "vendor/default-model"},
                "memory": {"follow_main": True},
            },
            "chat_models": [
                {
                    "id": "alternative",
                    "name": "备用模型",
                    "connection": "my-service",
                    "model": "vendor/alternate",
                }
            ],
        }
    )
    assert saved["configured"] is True
    assert len(saved["connections"]) == 1 and {
        c["model"] for c in saved["chat_models"]
    } == {"vendor/default-model", "vendor/alternate"}
    assert saved["roles"]["memory"] == {
        "connection": "",
        "model": "",
        "follow_main": True,
    }
    for choice in saved["chat_models"]:
        snapshot = store.snapshot(model_choice=choice["id"])
        assert snapshot["main"]["model"] == choice["model"]
        assert "memory" not in snapshot
        assert snapshot["expansion"] == snapshot["main"]
        assert snapshot["expansion"] is not snapshot["main"]
        for role in ("embedding", "rerank"):
            assert (
                snapshot[role]["key"] is None
                and snapshot[role]["base_url"] == ""
                and snapshot[role]["model"] == ""
            )
    assert store.identity(store.read()) == {
        "provider": "openai_compatible",
        "base_url": "",
        "model": "",
    }
    assert "my-service-secret" not in store.path.read_text("utf-8")


def test_legacy_memory_is_preserved_but_not_resolved(settings):
    previous = settings.read()["roles"]["memory"]
    payload = settings.public()
    payload["chat_models"].append(
        {
            "id": "explicit-pro",
            "name": "Pro",
            "connection": "deepseek",
            "model": "deepseek-v4-pro",
        }
    )
    settings.save(payload)
    before = settings.path.read_bytes()
    roles = settings.snapshot(model="deepseek-v4-pro")
    assert roles["main"]["model"] == "deepseek-v4-pro" and "memory" not in roles
    assert settings.path.read_bytes() == before
    payload = settings.public()
    payload["roles"]["memory"] = {"follow_main": True}
    settings.save(payload)
    assert settings.read()["roles"]["memory"] == previous
    assert "memory" not in settings.snapshot(model="deepseek-v4-pro")


@pytest.mark.parametrize("role", ["embedding", "rerank"])
def test_remove_processing_model_is_scoped_and_persistent(
    settings, tmp_path, monkeypatch, role
):
    from zotero_research.stages import StageRegistry

    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "api-home"))
    queue = StageRegistry(tmp_path)
    queue.pause("vector", False)
    old = settings.read()
    settings.bind_dimension(settings.identity(old), 3)
    binding = settings.binding.read_bytes()
    keys = list(settings.vault.backend.writes)
    expected = old["roles"][role]

    def factory(directory, namespace):
        return SimpleNamespace(
            settings=settings,
            registry=queue,
            worker=SimpleNamespace(close=lambda: None),
        )

    with TestClient(create_app("pairing-token", factory)) as client:
        base = "/v1/discovery-test/settings/roles/"
        path = base + role + "/remove"
        assert client.post(path, json=expected).status_code == 401
        client.headers["authorization"] = "Bearer pairing-token"
        before = settings.path.read_bytes()
        assert client.post(base + "main/remove", json=expected).status_code == 422
        for key in ("model", "connection"):
            assert client.post(path, json=expected | {key: "stale"}).status_code == 422
        assert settings.path.read_bytes() == before
        assert not queue.controls()["vector_paused"]
        response = client.post(path, json=expected)
        assert response.status_code == 200
        assert response.json() == {"connection": "", "model": ""}
    other = "rerank" if role == "embedding" else "embedding"
    assert queue.controls()["vector_paused"] == (role == "embedding")
    assert settings.snapshot()[role]["key"] is None
    assert settings.read()["roles"][other] == old["roles"][other]
    assert settings.read()["chat_models"] == old["chat_models"]
    assert settings.read()["connections"] == old["connections"]
    assert settings.snapshot()[other]["key"] == "test-secret-siliconflow"
    if role == "rerank":
        assert not settings.public()["rerank_enabled"]
    draft = settings.public()
    settings.save(draft)
    assert settings.read()["roles"][role] == response.json()
    assert settings.index_identity() == settings.identity(old)
    if role == "embedding":
        draft["roles"][role] = dict(expected, model="other-space")
        with pytest.raises(ValueError, match="Embedding"):
            settings.save(draft)
    draft["roles"][role] = expected
    settings.save(draft)
    assert settings.snapshot()[role]["key"] == "test-secret-siliconflow"
    assert settings.binding.read_bytes() == binding
    assert settings.vault.backend.writes == keys


def test_remove_write_failure_restores_vector_switch(settings, monkeypatch, tmp_path):
    from zotero_research.stages import StageRegistry

    queue = StageRegistry(tmp_path)
    queue.pause("vector", False)
    before = settings.read()

    def fail(*args):
        raise OSError("fixture storage error")

    monkeypatch.setattr("zotero_research.settings.atomic_json", fail)
    with pytest.raises(OSError, match="fixture storage error"):
        settings.remove_processing_model(
            "embedding", before["roles"]["embedding"], queue
        )
    assert not queue.controls()["vector_paused"]
    assert settings.read() == before


def test_blank_optional_roles_cannot_clear_bound_embedding_index(settings):
    settings.bind_dimension(settings.identity(settings.read()), 3)
    payload = settings.public()
    payload["roles"]["embedding"] = {"connection": "", "model": ""}
    before = settings.path.read_bytes(), list(settings.vault.backend.writes)
    with pytest.raises(ValueError, match="Embedding"):
        settings.save(payload)
    assert (settings.path.read_bytes(), settings.vault.backend.writes) == before


@pytest.mark.parametrize(
    "role,value",
    [
        ("main", {"connection": "", "model": ""}),
        ("embedding", {"connection": "custom", "model": ""}),
        ("rerank", {"connection": "", "model": "a-model"}),
    ],
)
def test_partial_optional_and_required_role_validation_before_any_key_write(
    settings, role, value
):
    payload = settings.public()
    payload["roles"][role] = value
    payload["connections"][0]["api_key"] = "must-not-write"
    before = settings.path.read_bytes(), list(settings.vault.backend.writes)
    with pytest.raises(ValueError):
        settings.save(payload)
    assert (settings.path.read_bytes(), settings.vault.backend.writes) == before
