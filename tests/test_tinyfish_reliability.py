"""Transient failures recover within one call; rejected keys are never retried."""

from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from thesis_research import tinyfish
from zotero_research.api import create_app
from zotero_research.settings import Settings, Vault
from test_zotero_adapter import MemoryVault


def transport(monkeypatch, handler):
    monkeypatch.setattr(tinyfish, "getproxies", lambda: {})
    monkeypatch.setattr(tinyfish, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(
        tinyfish,
        "httpx",
        SimpleNamespace(
            Client=lambda **kw: httpx.Client(
                transport=httpx.MockTransport(handler), **kw
            ),
            TimeoutException=httpx.TimeoutException,
            RequestError=httpx.RequestError,
        ),
    )
    monkeypatch.setattr(tinyfish, "_retry_wait", lambda delay, check: check())


@pytest.mark.parametrize("failure", ["tls", "read", 429, 502, 503])
def test_transient_failure_retries_identical_request_then_succeeds(
    monkeypatch, failure
):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            if failure == "tls":
                raise httpx.ConnectError("secret must not leak", request=request)
            if failure == "read":
                raise httpx.ReadTimeout("secret must not leak", request=request)
            return httpx.Response(
                failure, headers={"Retry-After": "0"}, json={"error": "secret"}
            )
        return httpx.Response(200, json={"results": []})

    transport(monkeypatch, handler)
    assert tinyfish.search_papers("secret", "rhetoric", lambda: None) == []
    assert len(calls) == 3
    assert len({str(r.url) for r in calls}) == 1
    assert all(r.headers["X-API-Key"] == "secret" for r in calls)


@pytest.mark.parametrize(
    "status,code", [(401, "auth"), (402, "quota"), (403, "permission"), (422, "http")]
)
def test_permanent_failures_are_specific_and_do_not_retry(monkeypatch, status, code):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"error": "synthetic-secret"})

    transport(monkeypatch, handler)
    with pytest.raises(tinyfish.TinyFishSearchError) as caught:
        tinyfish.search_papers("synthetic-secret", "rhetoric", lambda: None)
    assert len(calls) == 1 and caught.value.code == code
    assert caught.value.status == status and "synthetic-secret" not in str(caught.value)


def test_exhausted_network_retry_is_bounded_and_distinct_from_key_error(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ConnectTimeout("synthetic-secret", request=request)

    transport(monkeypatch, handler)
    with pytest.raises(tinyfish.TinyFishSearchError) as caught:
        tinyfish.search_papers("synthetic-secret", "rhetoric", lambda: None)
    assert (
        len(calls) == 3
        and caught.value.attempts == 3
        and caught.value.code == "timeout"
    )
    assert "synthetic-secret" not in str(caught.value) and "API Key" not in str(
        caught.value
    )


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not JSON"),
        httpx.Response(200, json={"unexpected": []}),
    ],
)
def test_invalid_response_does_not_masquerade_as_connection_error(
    monkeypatch, response
):
    calls = []
    transport(monkeypatch, lambda request: calls.append(request) or response)
    with pytest.raises(tinyfish.TinyFishSearchError) as caught:
        tinyfish.search_papers("synthetic-secret", "rhetoric", lambda: None)
    assert caught.value.code == "response_format" and len(calls) == 1


def test_retry_checks_cancellation_before_another_network_request(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    transport(monkeypatch, handler)

    def check():
        if calls:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        tinyfish.search_papers("secret", "rhetoric", check)
    assert len(calls) == 1


def test_server_retry_after_beyond_window_is_not_ignored(monkeypatch):
    calls = []
    transport(
        monkeypatch,
        lambda request: (
            calls.append(request) or httpx.Response(429, headers={"Retry-After": "60"})
        ),
    )
    with pytest.raises(tinyfish.TinyFishSearchError):
        tinyfish.search_papers("secret", "rhetoric", lambda: None)
    assert len(calls) == 1


def test_retries_share_deadline_instead_of_multiplying_timeouts(monkeypatch):
    now, calls = [0], []

    def handler(request):
        calls.append(request)
        now[0] += 24  # Search total deadline is 23 seconds.
        raise httpx.ConnectTimeout("timeout", request=request)

    transport(monkeypatch, handler)
    monkeypatch.setattr(tinyfish.time, "monotonic", lambda: now[0])
    with pytest.raises(tinyfish.TinyFishSearchError):
        tinyfish.search_papers("secret", "rhetoric", lambda: None)
    assert len(calls) == 1


def test_saved_key_survives_failed_test_and_both_services_are_checked(
    tmp_path, monkeypatch
):
    settings = Settings(tmp_path, "connection-test", Vault("fixture", MemoryVault()))
    settings.tinyfish_vault = Vault("tinyfish-fixture", MemoryVault())
    calls, fail = [], [True]

    def handler(request):
        calls.append(request)
        if fail[0] and request.url.host == "api.fetch.tinyfish.ai":
            raise httpx.ConnectTimeout("synthetic-secret", request=request)
        return httpx.Response(200, json={"results": []})

    transport(monkeypatch, handler)
    runtime = SimpleNamespace(
        settings=settings, worker=SimpleNamespace(close=lambda: None)
    )
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "local"))
    headers = {"Authorization": "Bearer fixture"}
    with TestClient(create_app("fixture", lambda *args: runtime)) as client:
        root = "/v1/connection-test/settings"
        assert client.post(root + "/test/tinyfish").status_code == 401
        assert client.post(root + "/test/tinyfish", headers=headers).status_code == 422
        saved = client.put(
            root + "/tinyfish", headers=headers, json={"api_key": "synthetic-secret"}
        )
        assert saved.json()["has_key"] and calls == []
        result = client.post(root + "/test/tinyfish", headers=headers)
        data = result.json()
        assert not data["ok"] and data["services"]["search"]["ok"]
        assert (
            data["services"]["fetch"]["code"] == "timeout"
            and "synthetic-secret" not in result.text
        )
        assert settings.tinyfish_key() == "synthetic-secret"
        fail[0] = False
        assert client.post(root + "/test/tinyfish", headers=headers).json()["ok"]
        assert {r.url.host for r in calls} == {
            "api.search.tinyfish.ai",
            "api.fetch.tinyfish.ai",
        }
        assert (
            client.put(
                root + "/tinyfish", headers=headers, json={"clear": True}
            ).json()["has_key"]
            is False
        )


@pytest.mark.parametrize("session_only", [False, True])
def test_disabled_tinyfish_keeps_key_and_can_test_without_reenabling(
    tmp_path, monkeypatch, session_only
):
    settings = Settings(tmp_path, "disabled-test", Vault("fixture", MemoryVault()))
    calls = []
    monkeypatch.setattr(
        tinyfish, "test_connection", lambda key: calls.append(key) or {"ok": True}
    )
    runtime = SimpleNamespace(
        settings=settings, worker=SimpleNamespace(close=lambda: None)
    )
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "local"))
    headers = {"Authorization": "Bearer fixture"}
    with TestClient(create_app("fixture", lambda *args: runtime)) as client:
        url = "/v1/disabled-test/settings/tinyfish"
        response = client.put(
            url,
            headers=headers,
            json={"api_key": "synthetic-secret", "session_only": session_only},
        )
        assert response.json()["enabled"] is True
        for invalid in [None, 0, 1, "false"]:
            assert (
                client.put(
                    url, headers=headers, json={"enabled": invalid, "clear": True}
                ).status_code
                == 422
            )
            assert settings.tinyfish_key() == "synthetic-secret"
        response = client.put(url, headers=headers, json={"enabled": False})
        assert response.json() == {
            "enabled": False,
            "has_key": True,
            "key_length": len("synthetic-secret"),
            "key_storage": "session" if session_only else "system",
        }
        assert settings.tinyfish_key() is None and not calls
        assert "synthetic-secret" not in settings.path.read_text("utf-8")
        # Updating a key is independent of enabling the service.
        client.put(
            url,
            headers=headers,
            json={"api_key": "replacement-secret", "session_only": session_only},
        )
        result = client.post(
            "/v1/disabled-test/settings/test/tinyfish", headers=headers
        )
        assert result.json()["ok"] and calls == ["replacement-secret"]
        assert settings.tinyfish_key() is None
        restored = Settings(tmp_path, "disabled-test", settings.vault)
        assert restored.tinyfish_status()["enabled"] is False
        assert restored.tinyfish_key() is None
        response = client.put(url, headers=headers, json={"enabled": True})
        assert response.json()["has_key"] and response.json()["enabled"]
        assert settings.tinyfish_key() == "replacement-secret"


def test_local_proxy_failure_recovers_direct_and_reuses_successful_route(monkeypatch):
    calls = []

    def client(**kw):
        route = kw["trust_env"]

        def handler(request):
            calls.append(route)
            if route:
                raise httpx.ConnectTimeout("proxy handshake", request=request)
            return httpx.Response(200, json={"results": []})

        return httpx.Client(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(
        tinyfish,
        "httpx",
        SimpleNamespace(
            Client=client,
            TimeoutException=httpx.TimeoutException,
            RequestError=httpx.RequestError,
        ),
    )
    monkeypatch.setattr(
        tinyfish, "getproxies", lambda: {"https": "http://127.0.0.1:12345"}
    )
    monkeypatch.setattr(tinyfish, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(tinyfish, "_ROUTE_CACHE", {})
    monkeypatch.setattr(tinyfish, "_retry_wait", lambda delay, check: check())
    for _ in range(2):
        assert tinyfish.search_papers("secret", "rhetoric", lambda: None) == []
    assert calls == [True, False, False]
    # Editing the system proxy invalidates the remembered route.
    monkeypatch.setattr(
        tinyfish, "getproxies", lambda: {"https": "http://127.0.0.1:54321"}
    )
    assert tinyfish._connection_routes(tinyfish.SEARCH_URL)[0] == [True, False]


@pytest.mark.parametrize(
    "proxy,bypass",
    [("http://proxy.example.org:8080", False), ("http://127.0.0.1:12345", True)],
)
def test_remote_proxy_and_explicit_bypass_never_get_overridden(
    monkeypatch, proxy, bypass
):
    monkeypatch.setattr(tinyfish, "getproxies", lambda: {"https": proxy})
    monkeypatch.setattr(tinyfish, "proxy_bypass", lambda host: bypass)
    assert tinyfish._connection_routes(tinyfish.SEARCH_URL) == ([True], None)
