import httpx
import pytest
from zotero_research.runtime import research_config
from thesis_research.model_protocol import connection_test_payload
from test_model_connections import configured


def test_protocol_override_shares_key_and_task_snapshot(tmp_path, monkeypatch):
    settings = configured(tmp_path)
    payload = settings.public()
    payload["connections"][2]["api_protocol"] = "responses"
    payload["connections"][2]["output_token_parameter"] = "max_tokens"
    payload["chat_models"][0]["reasoning_effort"] = "high"
    writes = list(settings.vault.backend.writes)
    settings.save(payload)
    original = settings.snapshot(model_choice="model-a")
    assert original["main"]["api_protocol"] == "responses"
    assert original["main"]["key"] == "synthetic-a"
    assert original["expansion"] == original["main"]
    cfg = research_config(tmp_path, original)
    assert cfg.agent_api_protocol == cfg.expansion_api_protocol == "responses"
    assert cfg.agent_reasoning_effort == cfg.expansion_reasoning_effort == "high"
    payload = settings.public()
    payload["chat_models"][0]["api_protocol"] = "chat_completions"
    payload["chat_models"][0]["reasoning_effort"] = "none"
    payload["chat_models"][0]["output_token_parameter"] = "max_completion_tokens"
    settings.save(payload)
    new = settings.snapshot(model_choice="model-a")["main"]
    assert new["api_protocol"] == "chat_completions"
    assert original["main"]["reasoning_effort"] == "high"
    assert settings.vault.backend.writes == writes
    endpoint, request = connection_test_payload(new)
    assert endpoint == "/chat/completions" and request["reasoning_effort"] == "none"
    assert request["max_completion_tokens"] == 1024 and "max_tokens" not in request
    # Clearing an override resumes the connection default, without key writes.
    payload = settings.public()
    payload["chat_models"][0]["api_protocol"] = None
    settings.save(payload)
    assert (
        settings.snapshot(model_choice="model-a")["main"]["api_protocol"] == "responses"
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"api_protocol": "anthropic"},
        {"reasoning_effort": "bogus"},
        {"output_token_parameter": "token_limit"},
    ],
)
def test_bad_options_do_not_touch_credentials(tmp_path, bad):
    settings = configured(tmp_path)
    before = settings.path.read_bytes(), list(settings.vault.backend.writes)
    payload = settings.public()
    payload["connections"][0]["api_key"] = "must-not-save"
    payload["chat_models"][0].update(bad)
    with pytest.raises(ValueError):
        settings.save(payload)
    assert (settings.path.read_bytes(), settings.vault.backend.writes) == before


def test_saved_official_endpoint_migrates_without_mutating_disk(tmp_path, monkeypatch):
    settings = configured(tmp_path)
    payload = settings.public()
    payload["connections"][2].update(
        base_url="https://api.openai.com/v1", api_key="synthetic-a"
    )
    payload["roles"]["main"] = {"connection": "custom-a", "model": "shared-model"}
    settings.save(payload)
    before = settings.path.read_bytes()
    captured = []

    def post(url, **kw):
        captured.append((url, kw))
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {
                        "type": "function_call",
                        "name": "zra_connection_check",
                        "arguments": '{"ok":true}',
                        "call_id": "call_1",
                    }
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    result = settings.test_role("main")
    assert result["ok"] and result["api_protocol"] == "responses"
    url, kw = captured[0]
    assert url == "https://api.openai.com/v1/responses"
    assert kw["headers"]["Authorization"] == "Bearer synthetic-a"
    assert kw["json"]["max_output_tokens"] == 1024 and kw["json"]["store"] is False
    assert "messages" not in kw["json"] and "reasoning" not in kw["json"]
    assert settings.path.read_bytes() == before


def test_test_error_has_actionable_parameter_and_redacts_key(tmp_path, monkeypatch):
    settings = configured(tmp_path)
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **kw: httpx.Response(
            400,
            json={
                "error": {
                    "message": "Function tools require /responses with reasoning_effort. Key synthetic-deepseek sk-other-secret"
                }
            },
        ),
    )
    result = settings.test_role("main")
    assert (
        not result["ok"]
        and "/responses" in result["error"]
        and "reasoning_effort" in result["error"]
    )
    assert "synthetic-deepseek" not in str(result) and "sk-other-secret" not in str(
        result
    )


def test_responses_truncation_is_not_bad_key(tmp_path, monkeypatch):
    settings = configured(tmp_path)
    payload = settings.public()
    payload["connections"][0]["api_protocol"] = "responses"
    settings.save(payload)
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **kw: httpx.Response(
            200,
            json={
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": [],
            },
        ),
    )
    result = settings.test_role("main")
    assert not result["ok"] and "测试输出预算不足" in result["error"]
