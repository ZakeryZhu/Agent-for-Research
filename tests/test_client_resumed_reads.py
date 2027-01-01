"""Native sessions can cite a previously read passage for the first time."""

import pytest

from thesis_research.agent import audit_agent_result
from thesis_research.store import ResearchStore
from zotero_research.client_history import audit_client_result, bind, record

CID = "doc_cf9404482fa53d73_chunk_0006"
PASSAGE = "the original implementation described in Vaswani et al. (2017)"


class Paper:
    available = True
    text = "using " + PASSAGE + " and released online"

    def get_chunk(self, cid):
        if self.available and cid == CID:
            return dict(
                normalized_text=self.text,
                document_name="BERT",
                pages=[3],
                source_path="paper.pdf",
            )


def turns(tmp_path, change=""):
    store = ResearchStore(tmp_path / "research.sqlite3")
    chat = store.create_conversation()
    old = store.create_task("read", "AGENT", "test", "workbuddy", chat)
    bind(store, old, "workbuddy", "native", scope_key="selection")
    paper = Paper()
    record(
        store,
        old,
        dict(chunk_id=CID, offset=6, text=PASSAGE, total_chars=len(paper.text)),
    )
    store.finish_task(
        old,
        "failed" if change == "failed" else "completed",
        "done",
        "Answer without citations",
    )
    if change == "conversation":
        chat = store.create_conversation()
    current = store.create_task("follow up", "AGENT", "test", "workbuddy", chat)
    bind(
        store,
        current,
        "codex" if change == "client" else "workbuddy",
        "new" if change == "session" else "native",
        scope_key="changed" if change == "scope" else "selection",
        resumed_from=None if change == "new" else "native",
    )
    if change == "content":
        paper.text = paper.text.replace("2017", "2019")
    if change == "access":
        paper.available = False
    if change == "rebound":
        bind(
            store,
            current,
            "workbuddy",
            "new",
            scope_key="selection",
            resumed_from="native",
        )
    if change in ("delivery", "digest", "unscoped"):
        with store.connect() as db:
            db.execute(
                {
                    "delivery": "DELETE FROM task_deliveries",
                    "digest": "UPDATE client_evidence SET text_hash='bad'",
                    "unscoped": "DELETE FROM client_session_scopes WHERE task_id=(SELECT task_id FROM research_tasks ORDER BY rowid LIMIT 1)",
                }[change]
            )
    return store, old, current, paper


def test_first_citation_after_resuming_is_not_a_new_read(tmp_path):
    store, old, current, paper = turns(tmp_path)
    raw = f"Basis [{CID}], again [{CID}]"
    assert not audit_agent_result(raw, current, paper, store)[1]
    for _ in range(2):
        answer, refs = audit_client_result(raw, current, paper, store)
        assert answer == raw and len(refs) == 1
        assert refs[0]["pages"] == [3]
        assert refs[0]["verification"] == "historical_citation"
        assert refs[0]["source_task_id"] == old and refs[0]["citing_task_id"] == current
        assert not store.read_ids(current)
        with store.connect() as db:
            assert not db.execute(
                "SELECT 1 FROM task_deliveries WHERE task_id=?", (current,)
            ).fetchone()
        store.finish_task(current, "completed", "done", answer)
        store = ResearchStore(tmp_path / "research.sqlite3")
    paper.available = False
    assert not audit_client_result(raw, current, paper, store)[1]


@pytest.mark.parametrize(
    "change",
    [
        "conversation",
        "session",
        "new",
        "scope",
        "client",
        "access",
        "content",
        "failed",
        "delivery",
        "digest",
        "unscoped",
        "rebound",
        "invented",
    ],
)
def test_unverified_source_stays_flagged(tmp_path, change):
    store, _, current, paper = turns(tmp_path, change)
    cid = CID.replace("0006", "9999") if change == "invented" else CID
    answer, refs = audit_client_result(cid, current, paper, store)
    assert answer == "[未核实 Chunk ID]" and not refs
