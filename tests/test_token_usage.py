"""Spending totals are reported counts, not context estimates or repeated snapshots."""

import json
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient

from thesis_research.store import ResearchStore
from zotero_research.token_usage import conversation_usage
from zotero_research.client_history import bind
from zotero_research import client_workspace
from zotero_research.api import create_app
from test_research_tools import literature as literature
from test_client_workspace import client_runtime as client_runtime, ask, finish


def record(store, task, incoming, outgoing, hits=None, session=None):
    store.record_event(
        task,
        "test",
        "客户端用量" if session else "模型调用",
        {
            "usage": {"input_tokens": incoming, "output_tokens": outgoing},
            "session": session,
            "prompt_cache": {"hit_tokens": hits, "miss_tokens": incoming - hits}
            if hits is not None
            else None,
        },
    )


def test_api_totals_cache_weighting_history_and_unknowns(tmp_path):
    store = ResearchStore(tmp_path / "usage.sqlite3")
    cid = store.create_conversation()
    assert conversation_usage(store, cid)["total_tokens"] is None
    task = store.create_task("q", "AGENT", "test", "model", cid)
    record(store, task, 100, 10, 90)
    record(store, task, 900, 20, 90)
    value = conversation_usage(store, cid)
    assert (
        value["total_tokens"],
        value["cached_tokens"],
        value["uncached_tokens"],
    ) == (1030, 180, 820)
    assert value["cache_hit_rate"] == 0.18
    other = store.create_conversation()
    assert conversation_usage(store, other)["total_tokens"] is None
    # Cache absence is unknown, not a fabricated 0% hit.
    record(store, task, 100, 10)
    value = conversation_usage(store, cid)
    assert value["total_tokens"] == 1140 and value["cache_hit_rate"] == 0.18
    assert value["complete"] and not value["cache_complete"]
    store.record_event(task, "test", "模型调用", {"usage": None})
    assert conversation_usage(store, cid)["total_tokens"] == 1140
    assert not conversation_usage(store, cid)["complete"]
    for invalid in (True, 12, "{broken", [100, 200]):
        store.record_event(task, "test", "模型调用", {"usage": invalid})
        assert conversation_usage(store, cid)["total_tokens"] == 1140
        assert not conversation_usage(store, cid)["complete"]


def test_cumulative_client_usage_replaces_snapshots_and_covers_resumed_history(
    tmp_path,
):
    store = ResearchStore(tmp_path / "usage.sqlite3")
    cid = store.create_conversation()
    first = store.create_task("q", "AGENT", "test", "Codex", cid)
    second = store.create_task("q2", "AGENT", "test", "Codex", cid)
    bind(store, first, "codex", "session")
    bind(store, second, "codex", "session")
    record(store, second, 100, 10, 50, "codex:session")
    record(store, second, 300, 50, 150, "codex:session")
    record(store, second, 300, 50, 150, "codex:session")
    assert conversation_usage(store, cid)["total_tokens"] == 350
    assert conversation_usage(store, cid)["cache_hit_rate"] == 0.5
    third = store.create_task("q3", "AGENT", "test", "Codex", cid)
    bind(store, third, "codex", "other-scope")
    assert conversation_usage(store, cid)["total_tokens"] == 350
    assert not conversation_usage(store, cid)["complete"]
    record(store, third, 400, 20, 300, "codex:other-scope")
    assert conversation_usage(store, cid)["total_tokens"] == 770


def test_client_usage_http_reload_and_stream(client_runtime, monkeypatch, tmp_path):
    rt, _ = client_runtime

    def runner(turn):
        turn.on_session("s")
        turn.on_tokens(
            {
                "session": "codex:s",
                "usage": {"input_tokens": 1000, "output_tokens": 40},
                "cached_tokens": 800,
            }
        )
        return "Synthetic answer"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    tid = ask(rt, cid)
    assert finish(rt, tid)["status"] == "completed"
    with TestClient(create_app("token", runtime_factory=lambda d, n: rt)) as client:
        path = f"/v1/{rt.namespace}/conversations/{cid}"
        assert client.get(path).status_code == 401
        client.headers["Authorization"] = "Bearer token"
        result = client.get(path).json()["token_usage"]
        assert result["total_tokens"] == 1040 and result["cache_hit_rate"] == 0.8
        stream = client.get(path + f"/tasks/{tid}/events").text
        assert '"type": "token_usage"' in stream and '"total_tokens": 1040' in stream
        events = [json.loads(e[6:]) for e in stream.strip().split("\n\n")]
        receipts = [e for e in events if e["type"] == "token_usage"]
        assert receipts and all(
            e.get("task_id") == tid and e.get("conversation_id") == cid
            for e in receipts
        )
        # Exercise the actual plugin stream decoder with server-generated events,
        # not a UI fixture that may accidentally repair a missing protocol field.
        recorded = tmp_path / "usage-stream.json"
        recorded.write_text(
            json.dumps(dict(cid=cid, tid=tid, stream=stream)), encoding="utf8"
        )
        subprocess.run(
            [
                "node",
                str(
                    Path(__file__).parents[1] / "scripts/token_usage_stream_checks.cjs"
                ),
                str(recorded),
            ],
            check=True,
        )
        assert client.get(path.replace(cid, "not-a-chat")).status_code == 404
