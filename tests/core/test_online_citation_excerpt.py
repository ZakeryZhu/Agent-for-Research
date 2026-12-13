"""Historical citation popovers show saved evidence, never reconstructed prose."""

import json

import pytest

from thesis_research.online_history import initialize, presentation_excerpts
from thesis_research.store import ResearchStore
from test_task_intent import turn


SOURCE = "〔网16〕"


def paper(**values):
    return {
        "source": SOURCE,
        "title": "Original publication",
        "url": "https://example.org/paper",
        **values,
    }


def save(store, chat, task, value, **fields):
    initialize(store)
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO task_online_sources VALUES(?,?,?)",
            (task, chat, json.dumps({"papers": {SOURCE: value}, **fields})),
        )


def resolve(store, chat, task):
    return presentation_excerpts(store, chat, task, [SOURCE])[SOURCE]


def test_old_abstract_survives_offline_followup_without_network_or_writes(
    tmp_path, monkeypatch
):
    def forbidden(*args, **kwargs):
        raise AssertionError("Opening a citation must not search or fetch")

    monkeypatch.setattr("httpx.Client.send", forbidden)
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    old, _ = turn(store, chat, "Read source")
    excerpt = "A source paragraph. " * 48 + "\n\nA second paragraph."
    save(
        store,
        chat,
        old,
        paper(abstract=excerpt, abstract_read=True, abstract_truncated=True),
    )
    new, _ = turn(store, chat, "Explain previous citation")
    before = None
    with store.connect() as db:
        before = list(db.iterdump())
    assert resolve(store, chat, new) == {"excerpt": excerpt, "excerpt_kind": "abstract"}
    with store.connect() as db:
        assert list(db.iterdump()) == before


def test_only_delivered_pages_are_displayed_in_document_order(tmp_path):
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    task, _ = turn(store, chat, "Read")
    pages = [
        {"text": text} for text in ["First passage.", "UNREAD TEXT", "Last passage."]
    ]
    save(
        store,
        chat,
        task,
        paper(body_read=True, abstract_read=True, abstract="Abstract"),
        pages={SOURCE: pages},
        delivered=[
            [SOURCE, 2],
            [SOURCE, 0],
            [SOURCE, 0],
            [SOURCE, -1],
            [SOURCE, 8],
            [SOURCE, True],
            [SOURCE, "1"],
            ["〔网1〕", 1],
        ],
    )
    assert resolve(store, chat, task) == {
        "excerpt": "First passage.\n\n[…]\n\nLast passage.",
        "excerpt_kind": "body",
    }


def test_inherited_read_flags_recover_original_body_receipt(tmp_path):
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    old, _ = turn(store, chat, "Read original")
    value = paper(body_read=True, abstract_read=True, abstract="An abstract")
    pages = {SOURCE: [{"text": "Verified body passage."}]}
    save(store, chat, old, value, pages=pages, delivered=[[SOURCE, 0]])
    new, _ = turn(store, chat, "Follow up")
    save(store, chat, new, value, pages=pages, delivered=[], task_reads={})
    assert resolve(store, chat, new) == {
        "excerpt": "Verified body passage.",
        "excerpt_kind": "body",
    }


@pytest.mark.parametrize(
    "changed",
    [
        {"url": "https://example.org/different"},
        {"doi": "10.1234/other"},
        {"body_read": False, "sections": []},
    ],
)
def test_replaced_or_sanitized_source_does_not_reuse_old_body(tmp_path, changed):
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    old, _ = turn(store, chat, "Read old source")
    original = paper(body_read=True, snippet="Search text")
    save(
        store,
        chat,
        old,
        original,
        pages={SOURCE: [{"text": "Do not reuse"}]},
        delivered=[[SOURCE, 0]],
    )
    new, _ = turn(store, chat, "New version")
    save(store, chat, new, original | changed)
    assert resolve(store, chat, new) == {
        "excerpt": "Search text",
        "excerpt_kind": "snippet",
    }


@pytest.mark.parametrize(
    "value,expected",
    [
        (
            paper(abstract="Read abstract", abstract_read=True, snippet="Snippet"),
            ("Read abstract", "abstract"),
        ),
        (
            paper(abstract="Unread abstract", snippet="Search excerpt"),
            ("Search excerpt", "snippet"),
        ),
        (paper(body_read=True, abstract_read=True), ("", "unavailable")),
        (paper(abstract="   ", abstract_read=True, snippet="  "), ("", "unavailable")),
        (
            paper(sections=[{"title": "Unread", "text": "Not delivered"}]),
            ("", "unavailable"),
        ),
    ],
)
def test_absent_excerpt_is_not_filled_with_flags_unread_body_or_model_text(
    tmp_path, value, expected
):
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    task, _ = turn(store, chat, "Model-written answer is not evidence")
    save(
        store,
        chat,
        task,
        value,
        pages={SOURCE: [{"text": "Fetched but not read"}]},
        delivered=[],
    )
    assert resolve(store, chat, task) == {
        "excerpt": expected[0],
        "excerpt_kind": expected[1],
    }


def test_future_and_other_conversation_text_never_fill_missing_excerpt(tmp_path):
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    task, _ = turn(store, chat, "No source yet")
    future, _ = turn(store, chat, "Later read")
    save(store, chat, future, paper(abstract="Future text", abstract_read=True))
    other = store.create_conversation()
    foreign, _ = turn(store, other, "Other conversation")
    save(store, other, foreign, paper(abstract="Foreign text", abstract_read=True))
    assert resolve(store, chat, task)["excerpt_kind"] == "unavailable"
    assert resolve(store, other, task)["excerpt_kind"] == "unavailable"


def test_legacy_chat_snapshot_is_usable_but_task_snapshot_wins(tmp_path):
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    old, _ = turn(store, chat, "Read")
    initialize(store)
    with store.connect() as db:
        db.execute(
            "INSERT INTO conversation_online_sources VALUES(?,?,?)",
            (
                chat,
                old,
                json.dumps(
                    {
                        "papers": {
                            SOURCE: paper(
                                abstract="Legacy abstract", abstract_read=True
                            )
                        }
                    }
                ),
            ),
        )
    task, _ = turn(store, chat, "Follow up")
    assert resolve(store, chat, task)["excerpt"] == "Legacy abstract"
    save(store, chat, old, paper(abstract="Task snapshot abstract", abstract_read=True))
    assert resolve(store, chat, task)["excerpt"] == "Task snapshot abstract"


def test_no_online_storage_has_an_explicit_missing_state(tmp_path):
    store = ResearchStore(tmp_path / "history.db")
    chat = store.create_conversation()
    task, _ = turn(store, chat, "Local document")
    assert resolve(store, chat, task) == {"excerpt": "", "excerpt_kind": "unavailable"}
