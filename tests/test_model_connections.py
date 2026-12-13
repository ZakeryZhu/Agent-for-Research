"""Offline configuration and actual task-routing checks; never call a provider."""

import copy
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from zotero_research.api import create_app
from zotero_research.runtime import PluginWorkspace, research_config
from zotero_research.settings import DEFAULT, Settings, Vault
from thesis_research.store import ResearchStore


class MemoryVault:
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


def configured(directory):
    directory.mkdir(parents=True, exist_ok=True)
    settings = Settings(directory, "models-test", Vault("models-test", MemoryVault()))
    payload = copy.deepcopy(DEFAULT)
    for conn in payload["connections"]:
        conn["api_key"] = "synthetic-" + conn["id"]
    payload["connections"] += [
        {
            "id": "custom-a",
            "name": "服务 A",
            "provider": "openai_compatible",
            "base_url": "https://a.example.invalid/v1",
            "api_key": "synthetic-a",
        },
        {
            "id": "custom-b",
            "name": "服务 B",
            "provider": "openai_compatible",
            "base_url": "https://b.example.invalid/openai/v1",
            "api_key": "synthetic-b",
        },
    ]
    payload["chat_models"] = [
        {
            "id": "model-a",
            "name": "同名模型 A",
            "connection": "custom-a",
            "model": "shared-model",
        },
        {
            "id": "model-b",
            "name": "同名模型 B",
            "connection": "custom-b",
            "model": "shared-model",
        },
    ]
    for item in payload["chat_models"]:
        item.update(
            context_window=1_000_000,
            max_output_tokens=32_000,
            capabilities_source="manual",
        )
    settings.save(payload)
    return settings


def test_legacy_read_adds_choices_without_rewriting_disk_or_keys(tmp_path):
    vault = Vault("legacy", MemoryVault())
    vault.put("deepseek", "synthetic-shared-key")
    settings = Settings(tmp_path, "legacy", vault)
    text = json.dumps(DEFAULT, ensure_ascii=False, indent=3)
    settings.path.write_text(text, "utf-8")
    public = settings.public()
    assert settings.path.read_text("utf-8") == text
    assert len(vault.backend.writes) == 1
    assert {c["model"] for c in public["chat_models"]} == {
        "deepseek-flash",
        "deepseek-v4-pro",
    }
    assert [
        {
            k: v
            for k, v in c.items()
            if k
            not in {"reasoning_capabilities", "cache_capabilities", "capacity_defaults"}
        }
        for c in public["chat_models"]
    ] == settings.read()["chat_models"]
    assert public["default_model_choice"] in {c["id"] for c in public["chat_models"]}
    for choice in public["chat_models"]:
        roles = settings.snapshot(model_choice=choice["id"], model=choice["model"])
        assert roles["main"]["key"] == "synthetic-shared-key"
        assert "memory" not in roles
        assert roles["main"]["model"] == choice["model"]
    assert len(vault.backend.writes) == 1
    assert "synthetic-shared-key" not in json.dumps(public)


def test_rerank_switch_persists_without_moving_the_model_or_credentials(tmp_path):
    settings = configured(tmp_path)
    original = settings.public()
    assert original["rerank_enabled"] is True

    def runtime(*_):
        return SimpleNamespace(
            settings=settings, worker=SimpleNamespace(close=lambda: None)
        )

    with TestClient(create_app("fixture", runtime)) as client:
        headers = {"Authorization": "Bearer fixture"}
        route = "/v1/rerank-test/settings/rerank"
        invalid = client.put(route, headers=headers, json={"enabled": "false"})
        assert invalid.status_code == 422
        disabled = client.put(route, headers=headers, json={"enabled": False})
        assert disabled.json() == {"enabled": False}
        assert settings.public()["roles"] == original["roles"]
        assert settings.public()["connections"] == original["connections"]
        reopened = Settings(tmp_path, "models-test", settings.vault)
        assert reopened.public()["rerank_enabled"] is False
        assert research_config(tmp_path, reopened.snapshot()).rerank_enabled is False
        settings.save(original)
        assert settings.public()["rerank_enabled"] is False
        assert client.put(route, headers=headers, json={"enabled": True}).json() == {
            "enabled": True
        }


def test_same_model_id_uses_selected_connection_and_memory_is_independent(tmp_path):
    settings = configured(tmp_path)
    for choice, connection, url, key in (
        ("model-a", "custom-a", "https://a.example.invalid/v1", "synthetic-a"),
        ("model-b", "custom-b", "https://b.example.invalid/openai/v1", "synthetic-b"),
    ):
        roles = settings.snapshot(model_choice=choice, model="shared-model")
        assert (
            roles["main"]["id"],
            roles["main"]["base_url"],
            roles["main"]["key"],
        ) == (connection, url, key)
        assert (
            roles["main"]["model_choice"] == choice
            and roles["main"]["model"] == "shared-model"
        )
        assert "memory" not in roles
        cfg = research_config(tmp_path, roles)
        assert (
            cfg.agent_provider,
            cfg.agent_api_base,
            cfg.agent_api_key,
            cfg.agent_model,
        ) == ("openai_compatible", url, key, "shared-model")
        assert cfg.context_manager_enabled is False
        assert (
            cfg.model_context_tokens == 1_000_000
            and cfg.model_max_output_tokens == 32_000
        )
    before = settings.snapshot("model-a")
    new = settings.public()
    new["connections"][2]["base_url"] = "https://updated.example.invalid/v1"
    new["connections"][2]["api_key"] = "synthetic-new-endpoint-key"
    settings.save(new)
    assert before["main"]["base_url"] == "https://a.example.invalid/v1"
    assert (
        settings.snapshot("model-a")["main"]["base_url"]
        == "https://updated.example.invalid/v1"
    )


def test_unknown_and_ambiguous_legacy_selections_are_rejected(tmp_path):
    settings = configured(tmp_path)
    with pytest.raises(ValueError):
        settings.snapshot("not-configured")
    with pytest.raises(ValueError):
        settings.snapshot("model-a", "different-model")
    with pytest.raises(ValueError):
        settings.snapshot("model-a", "shared-model", model_connection="custom-b")
    with pytest.raises(ValueError):
        settings.snapshot(model="shared-model")
    assert settings.snapshot(model="deepseek-flash")["main"]["id"] == "deepseek"
    new = settings.public()
    new["roles"]["main"] = {"connection": "custom-a", "model": "shared-model"}
    settings.save(new)
    assert settings.public()["default_model_choice"] == "model-a"
    assert settings.snapshot(model="shared-model")["main"]["id"] == "custom-a"


def test_expansion_follows_task_choice_with_real_sdk_requests_and_fixed_snapshot(
    tmp_path, monkeypatch
):
    from langchain_core.messages import HumanMessage
    from langchain_openai import ChatOpenAI
    from thesis_research.library import LibraryRetrieval

    settings = configured(tmp_path)
    original = settings.path.read_bytes()
    before = settings.snapshot(model_choice="model-a")
    later = settings.snapshot(model_choice="model-b")
    assert (
        before["expansion"] == before["main"]
        and before["expansion"] is not before["main"]
    )
    assert later["expansion"] == later["main"]
    assert before["expansion"]["key"] == "synthetic-a"
    assert "memory" not in before and "memory" not in later
    assert (
        settings.path.read_bytes() == original
    )  # Merely selecting a model does not rewrite legacy settings.

    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append((str(request.url), request.headers["authorization"], body))
        return httpx.Response(
            200,
            json={
                "id": "expansion-test",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": '{"queries":[]}'},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(
        "thesis_research.library.ChatOpenAI",
        lambda **kw: ChatOpenAI(http_client=client, **kw),
    )
    rag = SimpleNamespace(lexical_search=lambda: object())
    for roles in (before, later, before):
        cfg = research_config(tmp_path, roles)
        model = LibraryRetrieval(rag, SimpleNamespace(config=cfg)).model
        model.invoke([HumanMessage(content="Generate search terms")])
    assert [(url, auth, body["model"]) for url, auth, body in calls] == [
        (
            "https://a.example.invalid/v1/chat/completions",
            "Bearer synthetic-a",
            "shared-model",
        ),
        (
            "https://b.example.invalid/openai/v1/chat/completions",
            "Bearer synthetic-b",
            "shared-model",
        ),
        (
            "https://a.example.invalid/v1/chat/completions",
            "Bearer synthetic-a",
            "shared-model",
        ),
    ]
    assert all(
        not {"thinking", "enable_thinking"} & body.keys() for _, _, body in calls
    )
    client.close()


def test_default_change_and_legacy_save_preserve_custom_choices_and_keys(tmp_path):
    settings = configured(tmp_path)
    payload = settings.public()
    del payload["chat_models"]
    payload["roles"]["main"] = {"connection": "custom-b", "model": "new-default"}
    before = list(settings.vault.backend.writes)
    saved = settings.save(payload)
    assert {"model-a", "model-b"} <= {c["id"] for c in saved["chat_models"]}
    default = next(
        c for c in saved["chat_models"] if c["id"] == saved["default_model_choice"]
    )
    assert (default["connection"], default["model"]) == ("custom-b", "new-default")
    assert settings.vault.backend.writes == before
    assert "synthetic-" not in settings.path.read_text("utf-8")


@pytest.mark.parametrize(
    "bad",
    ["unknown-connection", "duplicate-id", "unknown-provider", "embedding-change"],
)
def test_validation_completes_before_any_credential_write(tmp_path, bad):
    settings = configured(tmp_path)
    settings.bind_dimension(settings.identity(settings.read()), 3)
    before = settings.path.read_bytes(), list(settings.vault.backend.writes)
    payload = settings.public()
    payload["connections"][0]["clear_key"] = True
    payload["connections"][1]["api_key"] = "must-not-be-written"
    if bad == "unknown-connection":
        payload["chat_models"][0]["connection"] = "missing"
    elif bad == "duplicate-id":
        payload["chat_models"][1]["id"] = payload["chat_models"][0]["id"]
    elif bad == "unknown-provider":
        payload["connections"][2]["provider"] = "unsupported-native-protocol"
    else:
        payload["roles"]["embedding"]["model"] = "other-embedding"
    with pytest.raises(ValueError):
        settings.save(payload)
    assert (settings.path.read_bytes(), settings.vault.backend.writes) == before
    assert settings.snapshot()["main"]["key"] == "synthetic-deepseek"


@pytest.mark.parametrize(
    "role,endpoint",
    [
        ("main", "/chat/completions"),
        ("expansion", "/chat/completions"),
        ("rerank", "/rerank"),
        ("embedding", "/embeddings"),
    ],
)
def test_custom_role_test_uses_its_endpoint_and_no_vendor_specific_parameters(
    tmp_path, monkeypatch, role, endpoint
):
    settings = configured(tmp_path)
    payload = settings.public()
    payload["roles"]["main" if role == "expansion" else role] = {
        "connection": "custom-a",
        "model": "synthetic-role-model",
    }
    settings.save(payload)
    captured = []

    def post(url, **kwargs):
        captured.append((url, kwargs))
        if role == "embedding":
            result = {
                "data": [
                    {"index": 0, "embedding": [1.0, 0.0]},
                    {"index": 1, "embedding": [0.0, 1.0]},
                ]
            }
        elif role == "rerank":
            result = {
                "results": [
                    {"index": 0, "relevance_score": 0.9},
                    {"index": 1, "relevance_score": 0.1},
                ]
            }
        elif role == "main":
            result = tool_test_response()
        else:
            result = {
                "choices": [
                    {
                        "message": {
                            "content": '{"ok":true}' if role == "memory" else "连接成功"
                        }
                    }
                ]
            }
        return httpx.Response(200, json=result)

    monkeypatch.setattr(httpx, "post", post)
    assert settings.test_role(role)["ok"]
    url, request = captured[0]
    assert url == "https://a.example.invalid/v1" + endpoint
    assert request["headers"]["Authorization"] == "Bearer synthetic-a"
    assert request["json"]["model"] == "synthetic-role-model"
    assert not {"thinking", "enable_thinking"} & request["json"].keys()
    if role in {"main", "memory", "expansion"}:
        assert (
            request["json"]["max_completion_tokens"] == 1024
            and "max_tokens" not in request["json"]
        )
        assert (
            "temperature" not in request["json"]
            and "use_responses_api" not in request["json"]
        )
    if role == "main":
        assert request["json"]["tool_choice"] == "auto"
    else:
        assert "tools" not in request["json"]


def tool_test_response(arguments='{"ok":true}'):
    return {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "fixture-call",
                            "type": "function",
                            "function": {
                                "name": "zra_connection_check",
                                "arguments": arguments,
                            },
                        }
                    ],
                }
            }
        ]
    }


@pytest.mark.parametrize(
    "provider,extra",
    [
        ("deepseek", {}),
        ("siliconflow", {}),
        ("openai_compatible", {}),
    ],
)
@pytest.mark.parametrize("role", ["main", "expansion"])
def test_chat_role_test_uses_runtime_protocol_options(
    tmp_path, monkeypatch, provider, extra, role
):
    settings = configured(tmp_path)
    payload = settings.public()
    payload["connections"][2]["provider"] = provider
    payload["connections"][2]["api_key"] = "synthetic-a"
    payload["roles"]["main" if role == "expansion" else role] = {
        "connection": "custom-a",
        "model": "synthetic-chat-model",
    }
    settings.save(payload)
    captured = []

    def post(url, **kwargs):
        captured.append(kwargs["json"])
        result = (
            tool_test_response()
            if role == "main"
            else {
                "choices": [
                    {
                        "message": {
                            "content": '{"ok":true}' if role == "memory" else "连接成功"
                        }
                    }
                ]
            }
        )
        return httpx.Response(200, json=result)

    monkeypatch.setattr(httpx, "post", post)
    result = settings.test_role(role)
    assert result["ok"]
    request = captured[0]
    assert {
        k: request[k] for k in ("thinking", "enable_thinking") if k in request
    } == extra
    field = "max_tokens" if provider == "deepseek" else "max_completion_tokens"
    assert request[field] == 1024
    assert (
        "max_completion_tokens" if provider == "deepseek" else "max_tokens"
    ) not in request
    assert not {"temperature", "use_responses_api"} & request.keys()
    if role == "main":
        assert result["tool_calls_supported"] is True
        function = request["tools"][0]["function"]
        assert function["name"] == "zra_connection_check"
        assert function["parameters"]["required"] == ["ok"]


@pytest.mark.parametrize(
    "reply",
    [
        {"choices": [{"message": {"content": "synthetic-a"}}]},
        tool_test_response('{"ok":false,"secret":"synthetic-a"}'),
        tool_test_response("synthetic-a"),
        {"choices": []},
    ],
)
def test_main_role_requires_valid_tool_result_and_does_not_echo_response_secrets(
    tmp_path, monkeypatch, reply
):
    settings = configured(tmp_path)
    payload = settings.public()
    payload["roles"]["main"] = {"connection": "custom-a", "model": "plain-chat-only"}
    settings.save(payload)
    monkeypatch.setattr(
        httpx, "post", lambda *args, **kwargs: httpx.Response(200, json=reply)
    )
    result = settings.test_role("main")
    assert (
        result["ok"] is False
        and "函数工具调用" in result["error"]
        and "tool_choice" in result["error"]
    )
    assert "synthetic-a" not in json.dumps(result)


class EmptyScope:
    def __init__(self):
        self.scopes = {}
        self.reads = 0

    def snapshot(self, selection):
        self.reads += 1
        return {
            "sources": [],
            "attachments": [],
            "selection": selection,
            "coverage": {"total": 0},
        }

    def save_scope(self, tid, scope):
        self.scopes[tid] = copy.deepcopy(scope)

    def task_scope(self, tid):
        return self.scopes.get(tid)


def test_api_rejects_bad_selection_before_creating_tasks_and_snapshots_real_connection(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "runtime"))
    runtimes, captured = [], []

    def factory(directory, namespace):
        rt = SimpleNamespace(
            directory=directory,
            settings=configured(directory),
            store=ResearchStore(directory / "research.sqlite3"),
            registry=EmptyScope(),
            worker=SimpleNamespace(close=lambda: None),
        )
        rt.facade = SimpleNamespace(store=rt.store)

        def service(roles, scope):
            captured.append(copy.deepcopy(roles))

            def ask(question, model, conversation, turn):
                rt.store.finish_chat_turn(
                    turn.task_id,
                    turn.message_id,
                    "completed",
                    "fixture",
                    "测试答案",
                    "测试答案",
                    [],
                    "",
                )

            return SimpleNamespace(ask=ask, rag=SimpleNamespace())

        rt.service = service
        rt.chat = PluginWorkspace(rt)
        runtimes.append(rt)
        return rt

    app = create_app("fixture-pairing", factory)
    headers = {"Authorization": "Bearer fixture-pairing"}
    with TestClient(app) as client:
        prefix = "/v1/custom-model-test/conversations"
        cid = client.post(prefix, headers=headers).json()["id"]
        url = prefix + "/" + cid + "/tasks"
        body = {
            "question": "离线路由测试",
            "request_id": "invalid-request-001",
            "model_choice": "missing",
            "model": "shared-model",
        }
        assert client.post(url, headers=headers, json=body).status_code == 422
        assert runtimes[0].registry.reads == 0 and not runtimes[0].store.list_tasks()
        body.update(model_choice="model-a", model="wrong")
        assert client.post(url, headers=headers, json=body).status_code == 422
        assert not runtimes[0].store.list_tasks()
        body.update(model="shared-model", model_connection="custom-b")
        assert client.post(url, headers=headers, json=body).status_code == 422
        assert not runtimes[0].store.list_tasks() and runtimes[0].registry.reads == 0
        body["model_connection"] = "custom-a"
        body.update(model="shared-model", request_id="valid-request-001")
        response = client.post(url, headers=headers, json=body)
        assert response.status_code == 200, response.text
        tid = response.json()["task_id"]
        for _ in range(100):
            if runtimes[0].store.get_task(tid)["status"] != "running":
                break
            time.sleep(0.01)
        task = runtimes[0].store.get_task(tid)
        assert task["status"] == "completed" and task["model"] == "shared-model"
        assert captured[0]["main"]["base_url"] == "https://a.example.invalid/v1"
        assert captured[0]["main"]["key"] == "synthetic-a"
        assert "memory" not in captured[0]
        assert captured[0]["expansion"] == captured[0]["main"]
        event = runtimes[0].store.events(tid)[0]["details"]["roles"]["main"]
        assert event == {
            "id": "custom-a",
            "name": "服务 A",
            "provider": "openai_compatible",
            "base_url": "https://a.example.invalid/v1",
            "model": "shared-model",
            "model_choice": "model-a",
            "context_window": 1_000_000,
            "max_output_tokens": 32_000,
            "capabilities_source": "manual",
            "api_protocol": "chat_completions",
            "reasoning_options": {
                "choice": "default",
                "wire": "effort",
                "budget_tokens": None,
            },
            "cache_options": None,
        }
        assert (
            runtimes[0].store.events(tid)[0]["details"]["roles"]["expansion"] == event
        )
        assert "synthetic-" not in json.dumps(runtimes[0].store.events(tid))
        messages = client.get(prefix + "/" + cid, headers=headers).json()["messages"]
        assert messages[-1]["model"] == "shared-model"
