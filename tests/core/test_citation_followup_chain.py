import json
import re
from dataclasses import replace
from types import SimpleNamespace

from thesis_research.citation_presentation import present
from thesis_research.online_history import (
    initialize,
    presentation_papers,
    save,
    task_activity_papers,
    task_reading_label,
)
from thesis_research.service import ResearchService
from thesis_research.store import ResearchStore
from thesis_research.workspace import ChatWorkspace, ChatTurn, markdown, streaming_body
from test_document_citations import A, A2
from test_research import FakeRAG, config
from test_task_intent import turn


def paper(source="〔网1〕", title="Online Study", year=2024):
    return dict(
        source=source,
        title=title,
        authors=["Smith"],
        year=year,
        url="https://example.org/" + str(year),
        venue="Journal",
        pdf_url="",
        abstract_read=True,
        abstract="The original abstract of this online study.",
    )


def snapshot(store, cid, tid, papers):
    initialize(store)
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO task_online_sources VALUES(?,?,?)",
            (tid, cid, json.dumps({"papers": {p["source"]: p for p in papers}})),
        )


def test_offline_source_fallback_stops_at_current_task_and_never_crosses_chat(tmp_path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    old, _ = turn(store, cid, "写综述")
    snapshot(store, cid, old, [paper()])
    new, _ = turn(store, cid, "不要分开，列在一起")
    future, _ = turn(store, cid, "以后才读到的版本")
    snapshot(
        store,
        cid,
        future,
        [paper(title="Future replacement", year=2025), paper("〔网2〕")],
    )
    other = store.create_conversation()
    foreign, _ = turn(store, other, "另一聊天")
    snapshot(store, other, foreign, [paper(title="Foreign source")])
    assert presentation_papers(store, cid, new) == [paper()]
    assert presentation_papers(store, other, new) == []
    with store.connect() as db:
        assert not db.execute(
            "SELECT 1 FROM task_online_sources WHERE task_id=?", (new,)
        ).fetchone()
    # A current snapshot takes precedence, but not a later one.
    snapshot(store, cid, new, [paper(title="Current version")])
    assert presentation_papers(store, cid, new) == [paper(title="Current version")]


def test_existing_reference_list_kept_once_and_all_chunk_receipts_preserved():
    refs = [
        dict(chunk_id=x, title="同一本书", authors=["张三"], year=2020, pages=[n])
        for n, x in enumerate((A, A2), 1)
    ]
    raw = f"研究观点〔{A}〕〔{A2}〕。在线论述〔网1〕。\n\n## 参考文献\n\n张三：《同一本书》，2020。〔{A}〕〔{A2}〕\n\nSmith. Online Study. 2024.〔网1〕\n\n仅在文献表中列出的另一部书。"
    value = present(raw, refs, [paper()], renderer=markdown.render, style="author_year")
    assert value.text.count("## 参考文献") == 1
    body, bibliography = value.text.split("## 参考文献")
    assert body == "研究观点（张三，2020）。在线论述（Smith，2024）。\n\n"
    assert "〔" not in bibliography and "（张三，2020）" not in bibliography
    assert "仅在文献表中列出的另一部书。" in bibliography
    assert value.chunk_numbers == {A: 1, A2: 1}
    assert value.citations[0]["chunk_ids"] == [A, A2]
    assert value.html.count('href="#zra-cite-') == 2


def test_standalone_numbered_bibliography_does_not_get_a_second_list():
    raw = f"1. 张三：《甲书》，2020。〔{A}〕\n\n2. Smith. Online Study. 2024.〔网1〕"
    value = present(
        raw,
        [dict(chunk_id=A, title="甲书", authors=["张三"], year=2020)],
        [paper()],
        renderer=markdown.render,
        style="author_year",
    )
    assert value.text == "1. 张三：《甲书》，2020。\n\n2. Smith. Online Study. 2024."
    assert len(value.citations) == 2 and value.chunk_numbers[A] == 1


def test_numbered_arguments_keep_their_source_links():
    raw = f"1. 第一项论证〔{A}〕。\n\n2. 第二项论证〔{A2}〕。"
    value = present(
        raw,
        [dict(chunk_id=x, title="甲书", authors=["张三"], year=2020) for x in (A, A2)],
        renderer=markdown.render,
        style="author_year",
        append_bibliography=False,
    )
    assert value.html.count('href="#zra-cite-') == 2
    assert "参考文献" not in value.text


def test_plain_bold_and_numbered_reference_headings_preserve_unmapped_entries():
    refs = [dict(chunk_id=A, title="甲书", authors=["张三"], year=2020)]
    for heading in ("参考文献", "**参考文献**", "## 参考文献"):
        raw = f"论点〔{A}〕。\n\n{heading}\n\n张三：《甲书》，2020。〔{A}〕\n\n未知年份的书目保留。"
        value = present(raw, refs, renderer=markdown.render, style="author_year")
        assert (
            value.text.count("参考文献") == 1
            and value.text.count("（张三，2020）") == 1
        )
        assert "未知年份的书目保留。" in value.text
    raw = f"以下为统一文献清单：\n\n1. 张三：《甲书》，2020。〔{A}〕\n2. 作者待核：题名待核。\n3. Smith. Study. 2024."
    value = present(raw, refs, renderer=markdown.render, style="author_year")
    assert "参考文献" not in value.text and "（张三，2020）" not in value.text
    assert "2. 作者待核：题名待核。" in value.text


def test_streamed_internal_markers_and_incomplete_ids_do_not_leak():
    assert streaming_body(f"结论〔{A}〕〔网12〕。") == "结论。"
    assert streaming_body("结论〔doc_01234") == "结论"
    assert streaming_body("结论〔网1") == "结论"
    assert (
        streaming_body("术语〔广义修辞〕；年份2020，页码19–28。")
        == "术语〔广义修辞〕；年份2020，页码19–28。"
    )


def test_seven_turn_service_chain_reload_quote_and_existing_catalogue(
    tmp_path, monkeypatch
):
    """Replay the user's follow-up sequence through commit, audit and display.

    Controlled agent outputs isolate product behavior from model randomness;
    a network trap ensures offline follow-ups never require another search.
    """
    questions = [
        "写修辞学文献综述",
        "重新修改一下措辞，另外把引用了的文献单独列在末尾一份",
        "为什么这些引用了的文献没有列在末尾？？",
        "不要写转引，直接联网找到这些文献，然后列出完整文献来",
        "把被转引的文献全部找出来列出来，直引的也全部列出来",
        "你不要分开啊，不要分联网不联网，全部列出来，标数字",
        "不要拟中文文献英文文献这样的标题，全部列到一起，按数字",
    ]
    cfg = replace(config(tmp_path), context_manager_enabled=False)
    store = ResearchStore(cfg.sqlite_path)
    cid = store.create_conversation()

    class RAG(FakeRAG):
        def get_chunk(self, cid):
            if cid in (A, A2):
                return dict(
                    self.row,
                    chunk_id=cid,
                    document_id=A.split("_chunk_")[0],
                    document_name="甲书.pdf",
                )
            return None

    outputs = [
        f"研究论述〔{A}〕〔{A2}〕。在线论述〔网1〕。",
        f"修订论述〔{A}〕〔{A2}〕。在线论述〔网1〕。\n\n## 参考文献\n张三：《甲书》，2020。〔{A}〕〔{A2}〕\n\nSmith. Online Study. 2024.〔网1〕",
        f"这些文献的信息来自甲书〔{A}〕。",
        "已取得一篇论文的原始摘要〔网1〕。",
        f"# 文献清单\n\n1. 张三：《甲书》，2020。〔{A}〕〔{A2}〕\n\n2. Smith. Online Study. 2024.〔网1〕",
        "1. 张三：《甲书》，2020。\n2. Smith. Online Study. 2024.",
        "1. 张三：《甲书》，2020。\n2. Smith. Online Study. 2024.",
    ]
    online_flags = [True, False, False, True, True, True, True]
    serial = []

    def forbidden(*args, **kwargs):
        raise AssertionError("No external calls are allowed in this regression")

    monkeypatch.setattr("httpx.Client.send", forbidden)

    class Agent:
        _tokenizer = staticmethod(len)

        def run(self, tid, question, leads, **options):
            index = len(serial)
            serial.append(tid)
            for chunk in (A, A2):
                store.record_read(tid, chunk)
            reader = options.get("online_reader")
            if index == 0:
                reader.papers = {
                    p["source"]: p
                    for p in (paper(), paper("〔网2〕", "Unused candidate"))
                }
            if reader is not None:
                save(reader, store, cid, tid)
            return dict(
                status="completed", end_reason="agent_finished", result=outputs[index]
            )

    service = ResearchService(
        cfg, rag=RAG(), store=store, agent_factory=lambda *args: Agent()
    )

    def workspace():
        chat = ChatWorkspace(service)
        chat.runtime = SimpleNamespace(
            registry=SimpleNamespace(
                task_scope=lambda _: dict(
                    sources=[
                        dict(
                            document_id=A.split("_chunk_")[0],
                            metadata=dict(title="甲书", authors=["张三"], year=2020),
                        )
                    ]
                )
            )
        )
        return chat

    for index, (question, online) in enumerate(zip(questions, online_flags)):
        tid, mid, _ = store.prepare_chat_turn(
            cid, question, cfg.agent_model, "followup-" + str(index), None
        )
        current = ChatTurn(
            tid, mid, None, store, online_search_key="synthetic-key" if online else None
        )
        result = service.ask(question, conversation_id=cid, turn=current)
        assert result["status"] == "completed", result
        assert store.get_task(tid)["result"] == outputs[index]
        message = workspace().conversation(cid)["messages"][-1]
        assert not re.search(r"〔网\d+〕|〔〔|doc_[0-9a-f]+_chunk_", message["text"])
        assert (
            "联网检索结果" not in message["text"]
            and "Unused candidate" not in message["text"]
        )
        if index in (1, 4):
            assert (
                message["text"].count("参考文献") + message["text"].count("文献清单")
                == 1
            )
        if index >= 5:
            assert message["text"] == outputs[index]
        if index == 1:
            assert "（Smith，2024）" in message["text"]
            assert len(message["citations"]) == 2
            assert (
                workspace()._quote(
                    cid,
                    dict(
                        conversation_id=cid,
                        source_message_id=mid,
                        text="修订论述（张三，2020）。",
                    ),
                )["source_message_id"]
                == mid
            )
    reloaded = workspace().conversation(cid)["messages"]
    assert len(reloaded) == 14
    assert all(
        "联网检索结果" not in m["text"] for m in reloaded if m["role"] == "assistant"
    )
    detail = workspace().detail(cid, serial[-1])
    assert not any(r.get("candidate") for r in detail["references"])
    # The offline follow-up may genuinely cite old sources, without presenting
    # the whole historical search catalogue as this turn's search activity.
    assert all(
        r["excerpt"] == paper()["abstract"] and r["excerpt_kind"] == "abstract"
        for r in detail["references"]
        if r.get("kind") == "online"
    )
    assert detail["legacy_answer"] == outputs[-1]
    assert [
        m["content"]
        for m in store.conversation_messages(cid)
        if m["role"] == "assistant"
    ] == outputs


def test_online_activity_uses_current_receipts_not_cumulative_cached_flags(tmp_path):
    store = ResearchStore(tmp_path / "activity.sqlite3")
    cid = store.create_conversation()
    old, _ = turn(store, cid, "online research")
    new, _ = turn(store, cid, "current paper only")
    p1 = paper() | {"body_read": True, "snippet": "old search snippet"}
    p2 = paper("〔网2〕", "Other paper") | {
        "body_read": True,
        "snippet": "candidate snippet",
    }
    snapshot(store, cid, old, [p1, p2])
    assert task_activity_papers(store, cid, new) == []
    # Historical metadata remains usable for actual citations.
    assert len(presentation_papers(store, cid, new)) == 2
    payload = {
        "papers": {p["source"]: p for p in (p1, p2)},
        "task_exposed": ["〔网2〕"],
        "task_reads": {"〔网2〕": ["abstract"]},
    }
    with store.connect() as db:
        db.execute(
            "INSERT INTO task_online_sources VALUES(?,?,?)",
            (new, cid, json.dumps(payload)),
        )
    visible = task_activity_papers(store, cid, new)
    assert [p["source"] for p in visible] == ["〔网2〕"]
    assert task_reading_label(visible[0]) == "已读原始摘要"
    assert "正文" not in task_reading_label(visible[0])
    assert task_reading_label(visible[0] | {"task_read_kinds": []}) == "仅检索片段"
    other = store.create_conversation()
    assert task_activity_papers(store, other, new) == []
    assert (
        task_activity_papers(ResearchStore(tmp_path / "no-online.sqlite3"), cid, new)
        == []
    )
