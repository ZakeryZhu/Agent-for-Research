from dataclasses import replace
from langchain_core.messages import AIMessage
from test_research import config, FakeRAG
from thesis_research.review_skill import load_review_skill, online_requested
from thesis_research.agent import ResearchAgent
from thesis_research.service import ResearchService
from thesis_research.store import ResearchStore


def test_optional_and_removable(monkeypatch, tmp_path):
    assert load_review_skill("请写文献综述")
    assert not load_review_skill("概括这篇论文")
    assert not load_review_skill("不要写综述，只介绍论文")
    assert not load_review_skill("请写综述", False)
    monkeypatch.setattr(
        "thesis_research.review_skill.SKILL_PATH", tmp_path / "removed.md"
    )
    assert load_review_skill("文献综述") == ""
    assert online_requested("多找网上的文献")
    assert not online_requested("不要联网，只用文献库")


def test_skill_append_once_stable_and_off(tmp_path):
    for enabled in (True, False):
        directory = tmp_path / str(enabled)
        directory.mkdir()
        cfg = replace(config(directory), review_skill_enabled=enabled)
        store = ResearchStore(cfg.sqlite_path)
        seen = []

        class Model:
            def bind_tools(self, tools):
                return self

            def invoke(self, messages):
                seen.append(messages)
                if len(seen) == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            dict(name="search", id="s", args={"query": "内因果"})
                        ],
                    )
                return AIMessage(content="RESEARCH_COMPLETE: 综述正文。")

        model = Model()
        service = ResearchService(
            cfg,
            rag=FakeRAG(),
            store=store,
            agent_factory=lambda c, r, s: ResearchAgent(c, r, s, model=model),
        )
        result = service.ask("写文献综述", conversation_id=store.create_conversation())
        assert result["status"] == "completed", result
        assert len(seen) == 2
        for messages in seen:
            assert "本轮启用可选文献综述技能" not in messages[0].content
            assert sum(
                "本轮启用可选文献综述技能" in str(m.content) for m in messages
            ) == int(enabled)
        assert seen[0][0].content == seen[1][0].content
        assert seen[0][1].content == seen[1][1].content


def test_toggle_preserves_credentials_and_task_snapshot(tmp_path):
    import pytest
    from test_model_connections import configured
    from zotero_research.settings import Settings
    from zotero_research.runtime import research_config

    settings = configured(tmp_path)
    before = settings.read()
    writes = list(settings.vault.backend.writes)
    current = settings.snapshot("model-a")
    assert current["main"]["review_skill_enabled"]
    assert settings.save_review_skill({"enabled": False})["enabled"] is False
    reopened = Settings(tmp_path, "test-review", vault=settings.vault)
    assert reopened.public()["review_skill"]["enabled"] is False
    after = settings.read()
    after.pop("review_skill_enabled")
    assert after == before
    assert list(settings.vault.backend.writes) == writes
    assert research_config(tmp_path, current).review_skill_enabled is True
    assert (
        research_config(tmp_path, reopened.snapshot("model-a")).review_skill_enabled
        is False
    )
    with pytest.raises(ValueError):
        settings.save_review_skill({"enabled": "false"})
    assert settings.public()["review_skill"]["enabled"] is False
