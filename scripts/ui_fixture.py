"""Local UI contract fixture. No model, live profile, or real research data is used."""

import json
import sqlite3
import threading
import time
import sys
import uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/src"))
from zotero_research.settings import Settings


class FixtureSettings(Settings):
    """Keep inline model checks inside the loopback test fixture."""

    @staticmethod
    def _test_config(role, cfg):
        if not cfg.get("model"):
            return {"ok": False, "error": "fixture model missing"}
        return {"ok": True, "seconds": 0, "usage": {"fixture": True}}


class FixtureVault:
    """Ephemeral fake credentials: requests never leave this loopback fixture."""

    def __init__(self, keys=None):
        self.backend = object()
        self.session = {}
        self.keys = dict(
            {"ds": "fixture-key-ds", "sf": "fixture-key-sf"} if keys is None else keys
        )

    def get(self, key):
        return self.session.get(key, self.keys.get(key))

    def put(self, key, value, session_only=False):
        (self.session if session_only else self.keys)[key] = value
        return "session" if session_only else "system"

    def clear(self, key):
        self.session.pop(key, None)
        self.keys.pop(key, None)


NS = "chat-ui-test"
MAIN = "history-1"
TITLE = "碎片化叙事与乡村小说：时间、视角与段落组织"
ANSWER = "<p>碎片化叙事把原本连续的事件拆成若干片段，让读者从片段之间的联系重建故事。</p><h2>时间如何被重新组织</h2><p>一段写眼前的村庄，下一段转向多年前的往事。两个时刻由同一座桥联系起来，叙述顺序跟随记忆，读者需要自己补出先后关系。</p><h2>阅读时可以留意什么</h2><p>观察段落之间重复出现的人物、地点或物件。这些细节提示片段为什么放在一起，也帮助区分叙述视角的变化。〔1〕</p>"
SCOPE_NOTE = "检索范围：本轮返回 3 篇候选，其中 1 篇尚无完成的核查记录。"
LIMIT = "本轮只核查了样本文献，其他作品的情况仍待核查。"


def message(
    mid,
    role,
    text,
    stamp,
    tid=None,
    html=None,
    status="completed",
    quote=None,
    model="deepseek-flash",
):
    return dict(
        id=mid,
        role=role,
        text=text,
        html=html,
        timestamp=stamp,
        task_id=tid,
        quote=quote,
        model=model if tid else None,
        status=status,
        state_text="已完成" if status == "completed" else "正在回答",
        sequence=0,
    )


def base_data():
    txt = "碎片化叙事把原本连续的事件拆成若干片段，让读者从片段之间的联系重建故事。\n\n时间如何被重新组织\n\n一段写眼前的村庄，下一段转向多年前的往事。两个时刻由同一座桥联系起来，叙述顺序跟随记忆，读者需要自己补出先后关系。\n\n阅读时可以留意什么\n\n观察段落之间重复出现的人物、地点或物件。这些细节提示片段为什么放在一起，也帮助区分叙述视角的变化。〔1〕"
    return [
        message(
            10,
            "user",
            "碎片化叙事如何改变小说中的时间组织？",
            "2026-11-06T10:12:00+00:00",
        ),
        message(
            11,
            "assistant",
            txt + "\n\n本轮证据边界\n- " + LIMIT + "\n\n" + SCOPE_NOTE,
            "2026-11-06T10:12:45+00:00",
            "t-saved",
            ANSWER
            + "<p>本轮证据边界</p><ul><li>"
            + LIMIT
            + "</li></ul><p>"
            + SCOPE_NOTE
            + "</p>",
        ),
    ]


def seed_projection(directory):
    directory.mkdir(parents=True, exist_ok=True)

    def packed(text):
        data = text.encode("utf-8")
        n = len(data)
        if n < 32:
            return bytes([160 + n]) + data
        if n <= 255:
            return bytes([217, n]) + data
        return b"\xda" + n.to_bytes(2, "big") + data

    def public_message(text):
        body = (
            b"\x94"
            + packed("langchain_core.messages.ai")
            + packed("AIMessageChunk")
            + b"\x81"
            + packed("content")
            + packed(text)
            + packed("model_validate")
        )
        return b"\x91\xc8" + len(body).to_bytes(2, "big") + b"\x05" + body

    with sqlite3.connect(directory / "langgraph.sqlite3") as db:
        db.execute(
            "CREATE TABLE writes(thread_id TEXT,checkpoint_ns TEXT,checkpoint_id TEXT,task_id TEXT,channel TEXT,type TEXT,value BLOB)"
        )
        raw = (
            "RESEARCH_COMPLETE: " + base_data()[1]["text"].split("\n\n本轮证据边界")[0]
        )
        authored = "RESEARCH_COMPLETE: 作者的论述。\n\n本轮证据边界\n- " + LIMIT
        for tid, original, final in [
            ("t-saved", raw, raw + "\n\n本轮证据边界\n- " + LIMIT),
            ("t-authored", authored, authored),
        ]:
            db.executemany(
                "INSERT INTO writes VALUES(?,?,?,?,?,?,?)",
                [
                    (tid, "", "node-1", "task-node", name, "msgpack", blob)
                    for name, blob in [
                        ("messages", public_message(original)),
                        ("last_answer", packed(final)),
                    ]
                ],
            )
    with sqlite3.connect(directory / "sources.sqlite3") as db:
        db.execute("CREATE TABLE task_scopes(task_id TEXT PRIMARY KEY,snapshot TEXT)")
        db.execute(
            "INSERT INTO task_scopes VALUES(?,?)",
            (
                "t-saved",
                json.dumps(
                    {
                        "attachments": [
                            {
                                "metadata": {"title": title},
                                "text_ready": ready,
                                "lexical_ready": ready,
                                "vector_ready": ready,
                            }
                            for title, ready in [
                                ("叙事时间研究（测试文献）", True),
                                ("乡村小说的空间结构", False),
                                ("山村叙述的声音", False),
                            ]
                        ]
                    },
                    ensure_ascii=False,
                ),
            ),
        )


class Fixture:
    def __init__(self):
        from zotero_research.browser_bridge import BrowserBridge

        self.browser_bridge = BrowserBridge()
        for browser in ("Chrome", "Edge"):
            self.browser_bridge.register({"browser": browser, "tabs": []})
        self.cv = threading.Condition()
        self.lock = threading.RLock()
        self.tasks = {}
        self.requests = []
        self.origin = {}
        self.retried = False
        self.model_failures = set()
        self.model_delays = {}
        authored = "作者的论述。\n\n本轮证据边界\n- " + LIMIT
        self.conversations = {
            MAIN: {"title": TITLE, "messages": base_data()},
            "history-2": {
                "title": "阅读笔记：视角转换",
                "messages": [
                    message(
                        91,
                        "assistant",
                        authored,
                        "2026-11-06T10:02:00+00:00",
                        "t-authored",
                        "<p>作者的论述。</p><p>本轮证据边界</p><ul><li>"
                        + LIMIT
                        + "</li></ul>",
                    )
                ],
            },
        }
        self.settings = {
            "roles": {
                "main": {"connection": "ds", "model": "deepseek-flash"},
                "memory": {"connection": "ds", "model": "deepseek-flash"},
                "expansion": {"connection": "ds", "model": "deepseek-flash"},
                "rerank": {"connection": "sf", "model": "fixture-rerank"},
                "embedding": {"connection": "sf", "model": "fixture-embedding"},
            },
            "connections": [
                {
                    "id": "ds",
                    "name": "DeepSeek",
                    "provider": "deepseek",
                    "base_url": "https://api.deepseek.com",
                    "has_key": True,
                    "key_storage": "credential",
                },
                {
                    "id": "sf",
                    "name": "SiliconFlow",
                    "provider": "siliconflow",
                    "base_url": "https://api.siliconflow.cn/v1",
                    "has_key": True,
                    "key_storage": "credential",
                },
            ],
        }
        directory = (
            Path(__file__).resolve().parents[1]
            / "work"
            / ("fixture-settings-" + uuid.uuid4().hex)
        )
        directory.mkdir(parents=True)
        self.settings_store = FixtureSettings(directory, NS, FixtureVault())
        self.settings_store.tinyfish_vault = FixtureVault({})
        self.settings_store.mineru_vault = FixtureVault({})
        self.queues = {
            "pdf_paused": False,
            "vector_paused": False,
            "vector_inflight": 0,
            "ocr_paused": True,
            "ocr_mode": "local",
            "ocr_authorized": {"local": False, "cloud": False},
            "ocr_reason": None,
        }
        self.tinyfish_failure = False
        self.sync_registry = None
        self.sync_authorization = {"rules": [{"library_id": 1}], "cloud_consent": True}
        self.review_citations = False
        self.review_skill_available = None
        self.settings_store.path.write_text(json.dumps(self.settings), "utf-8")
        self.settings = self.settings_store.public()

    def controls(self):
        return self.queues.copy()

    def pause(self, stage, paused):
        self.queues[stage + "_paused"] = paused

    def fresh_settings(self):
        directory = (
            Path(__file__).resolve().parents[1]
            / "work"
            / ("fixture-fresh-settings-" + uuid.uuid4().hex)
        )
        directory.mkdir(parents=True)
        self.settings_store = FixtureSettings(directory, NS, FixtureVault({}))
        self.settings_store.tinyfish_vault = FixtureVault({})
        self.settings_store.mineru_vault = FixtureVault({})
        self.settings = self.settings_store.public()
        return self.settings

    def sources(self):
        if self.sync_registry is not None:
            return self.sync_registry.status()
        return [
            {
                "source_id": "paper1",
                "library_id": 1,
                "attachment_key": self.origin.get("attachment_key", "P1"),
                "title": "叙事时间研究（测试文献）",
                "active": True,
                "text_ready": True,
                "lexical_ready": True,
                "vector_ready": True,
                "status": "ready",
            },
            {
                "source_id": "paper2",
                "library_id": 1,
                "attachment_key": "P2",
                "title": "乡村小说的空间结构",
                "active": True,
                "text_ready": False,
                "lexical_ready": False,
                "vector_ready": False,
                "status": "indexing",
            },
            {
                "source_id": "paper3",
                "library_id": 1,
                "attachment_key": "P3",
                "title": "山村叙述的声音",
                "active": True,
                "text_ready": False,
                "lexical_ready": False,
                "vector_ready": False,
                "status": "queued" if self.retried else "text_failed",
                "reason": None if self.retried else "测试附件缺少可用的文字页",
            },
        ]

    def index(self):
        return {
            "sources": self.sources(),
            "queues": self.queues,
            "ocr_ready": True,
            "pages": [
                {"source_id": "paper2", "ocr_candidates": 12, "ocr_completed": 5}
            ],
            "directory": "隔离测试目录",
            "profile_bytes": 456789,
        }

    def detail(self, tid):
        task = self.tasks.get(tid)
        model = (
            task["message"]["model"]
            if task
            else next(
                (
                    m["model"]
                    for c in self.conversations.values()
                    for m in c["messages"]
                    if m.get("task_id") == tid
                ),
                "deepseek-flash",
            )
        )
        detail = {
            "model": model,
            "elapsed": 45.4,
            "status": "已完成",
            "input_tokens": 1250,
            "output_tokens": 280,
            "end_reason": "completed",
            "scope": {
                "total": 3,
                "text_pending": 2,
                "vector_pending": 2,
                "failed": int(not self.retried),
            },
            "references": [
                {
                    "short": "叙事时间研究（测试文献）",
                    "pages": [2],
                    "excerpt": "两个段落通过反复出现的桥连接起来。",
                    "chunk_id": "fixture-chunk",
                    "zotero": {
                        "pages": [2],
                        "origins": [
                            self.origin | {"available": True, "version_changed": False}
                        ],
                    },
                }
            ],
            "timeline": [{"at": "2026-11-06T10:12:08+00:00", "text": "已核查原文片段"}],
            "prompt_cache": {},
            "log": "研究工具　按篇检索\n阅读范围　PDF 第 2 页",
            "diagnostics": json.dumps(
                [
                    {
                        "phase": "检索",
                        "action": "三路候选发现",
                        "details": {"rerank_order": ["ref1", "ref2", "ref3"]},
                    }
                ],
                ensure_ascii=False,
            ),
        }
        if self.review_citations and tid == "t-saved":
            saved = self.conversations[MAIN]["messages"][1]
            if saved.get("status") == "budget_exhausted":
                detail.update(
                    status="达到时间上限", end_reason="time_limit", elapsed=1500
                )
            detail["references"] = [
                {
                    "citation_number": 1,
                    "short": "叙事时间研究（测试文献）",
                    "pages": [page],
                    "excerpt": "同一篇文献第 " + str(page) + " 页的实际片段。",
                    "chunk_id": f"doc_0123456789abcdef_chunk_{i:04d}",
                    "zotero": {
                        "pages": [page],
                        "origins": [
                            self.origin | {"available": True, "version_changed": False}
                        ],
                    },
                }
                for i, page in [(1, 2), (2, 3)]
            ] + [
                {
                    "citation_number": 2,
                    "short": "在线修辞研究（测试文献）",
                    "pages": [],
                    "excerpt": "原始摘要：比较不同解释的适用范围。",
                    "url": "https://example.invalid/review-source",
                }
            ]
        return detail

    def set_review_citations(self):
        self.review_citations = True
        first = "doc_0123456789abcdef_chunk_0001"
        second = "doc_0123456789abcdef_chunk_0002"
        from thesis_research.citation_presentation import present
        from thesis_research.workspace import markdown

        shown = present(
            f"## 研究解释的比较\n\n时间组织〔{first}〕；叙述视角（〔{second}〕，第3页）。在线研究〔网1〕。",
            [
                dict(
                    chunk_id=cid,
                    title="叙事时间研究（测试文献）",
                    authors=["测试甲"],
                    year=2026,
                    pages=[page],
                )
                for cid, page in [(first, 2), (second, 3)]
            ],
            [
                dict(
                    source="〔网1〕",
                    title="在线修辞研究（测试文献）",
                    authors=["Test Author"],
                    year=2025,
                    url="https://example.invalid/review-source",
                    abstract_read=True,
                )
            ],
            renderer=markdown.render,
            style="author_year",
        )
        self.conversations[MAIN]["messages"][1] = message(
            11,
            "assistant",
            shown.text,
            "2026-11-06T10:12:45+00:00",
            "t-saved",
            shown.html,
        )

    def set_review_status(self, status):
        from thesis_research.workspace import incomplete_notice

        if status not in {"budget_exhausted", "completed"}:
            raise ValueError("Unsupported synthetic review status")
        m = self.conversations[MAIN]["messages"][1]
        task = {
            "status": status,
            "end_reason": "time_limit"
            if status == "budget_exhausted"
            else "agent_finished",
        }
        m.update(
            **task,
            incomplete_notice=incomplete_notice(task, m["text"]),
            state_text="达到时间上限" if status == "budget_exhausted" else "已完成",
        )
        return {"ok": True, "notice": m["incomplete_notice"]}

    def public_settings(self):
        self.settings = self.settings_store.public()
        if self.review_skill_available is not None:
            self.settings["review_skill"]["available"] = self.review_skill_available
        return self.settings

    def emit(self, tid, kind="delta", browser_returned=False):
        task = self.tasks[tid]
        m = task["message"]
        cid = task["cid"]
        with self.cv:
            if kind == "delta":
                text = (
                    "正在核对原文片段。"
                    + ("逐段比较时间顺序与叙述视角。" * 4)
                    + "增量"
                    + str(len(task["events"]))
                )
                m.update(text=text, html="<p>" + text + "</p>")
                event = {
                    "type": "answer_delta",
                    "text": text,
                    "html": m["html"],
                    "message_id": m["id"],
                }
            else:
                m.update(
                    status="stopped" if kind == "stopped" else "completed",
                    state_text="已停止" if kind == "stopped" else "已完成",
                )
                event = {
                    "type": kind,
                    "message_id": m["id"],
                    "message": dict(m),
                    "browser_returned": browser_returned,
                }
            task["events"].append(event | {"conversation_id": cid, "task_id": tid})
            self.cv.notify_all()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def json(self, data, status=200):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def request(self):
        a = self.server.fixture
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length)) if length else {}
        if path.startswith("/fixture/"):
            if path == "/fixture/updates.json" and hasattr(a, "update_feed"):
                return self.json(a.update_feed)
            if path == "/fixture/update.xpi" and hasattr(a, "update_xpi"):
                raw = a.update_xpi + (
                    b"fixture-corruption"
                    if getattr(a, "update_tampered", False)
                    else b""
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/x-xpinstall")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if path == "/fixture/update-tamper" and hasattr(a, "update_xpi"):
                a.update_tampered = bool(body.get("enabled"))
                return self.json({"ok": True})
            if path == "/fixture/clear-authorization":
                a.sync_authorization = None
                return self.json({"ok": True})
            if path == "/fixture/sync-mode":
                from zotero_research.sources import SourceRegistry

                directory = a.settings_store.path.parent / "sync-sources"
                directory.mkdir(exist_ok=True)
                a.sync_registry = SourceRegistry(directory)
                return self.json({"ok": True})
            if path == "/fixture/sync-state":
                return self.json(
                    {
                        "authorization": a.sync_registry.authorization(),
                        "records": a.sync_registry.rows(),
                        "requests": a.requests,
                    }
                )
            if path == "/fixture/bind":
                a.origin = body
                return self.json({"ok": True})
            if path == "/fixture/fresh-settings":
                return self.json(a.fresh_settings())
            if path == "/fixture/review-citations":
                a.set_review_citations()
                return self.json({"ok": True})
            if path == "/fixture/review-status":
                return self.json(a.set_review_status(body["status"]))
            if path == "/fixture/review-skill-available":
                a.review_skill_available = body.get("available")
                return self.json(a.public_settings())
            if path == "/fixture/tinyfish-failure":
                a.tinyfish_failure = body.get("failed", True)
                return self.json({"ok": True})
            if path == "/fixture/models-failure":
                if body.get("failed", True):
                    a.model_failures.add(body["connection"])
                else:
                    a.model_failures.discard(body["connection"])
                return self.json({"ok": True})
            if path == "/fixture/models-delay":
                a.model_delays[body["connection"]] = min(
                    2, max(0, float(body.get("milliseconds", 0)) / 1000)
                )
                return self.json({"ok": True})
            if path == "/fixture/state":
                return self.json(
                    {
                        "requests": a.requests,
                        "task_roles": {tid: t["roles"] for tid, t in a.tasks.items()},
                    }
                )
            if path in {"/fixture/context-usage", "/fixture/token-usage"}:
                field = path.rsplit("/", 1)[-1].replace("-", "_")
                task = a.tasks[body["tid"]]
                cid = task["cid"]
                value = body["value"]
                with a.cv:
                    a.conversations[cid][field] = value
                    task["events"].append(
                        dict(
                            type=field,
                            conversation_id=cid,
                            task_id=body["tid"],
                            **{field: value},
                        )
                    )
                    a.cv.notify_all()
                return self.json({"ok": True})
            if path == "/fixture/emit":
                a.emit(body["tid"], body["kind"], body.get("browser_returned", False))
                return self.json({"ok": True})
            if path == "/fixture/burst":
                for _ in range(24):
                    a.emit(body["tid"], "delta")
                return self.json({"ok": True})
            if path == "/fixture/long":
                extra = (
                    "<h2>附录：段落观察</h2><p>相邻段落以同一地点连接，阅读时可以把事件还原到时间线上。研究局限是原文的一部分，应当保留。</p>"
                    * 12
                    + "<pre><code>"
                    + "研究记录 / " * 65
                    + "</code></pre><table><thead><tr>"
                    + "".join("<th>观察维度 " + str(i) + "</th>" for i in range(10))
                    + "</tr></thead><tbody><tr>"
                    + ("<td>语段与视角</td>" * 10)
                    + "</tr></tbody></table>"
                )
                a.conversations[MAIN]["messages"][1]["html"] = (
                    ANSWER
                    + extra
                    + "<p>本轮证据边界</p><ul><li>作者的研究局限与引文〔1〕应保留。</li></ul><p>"
                    + SCOPE_NOTE
                    + "</p>"
                )
                return self.json({"ok": True})
            if path == "/fixture/short":
                a.conversations[MAIN]["messages"][:2] = base_data()
                return self.json({"ok": True})
        if self.headers.get("Authorization") != "Bearer ui-test":
            return self.json({}, 401)
        a.requests.append({"method": self.command, "path": path, "body": body})
        if path == "/v1/browser":
            return self.json(a.browser_bridge.public())
        if path == "/v1/browser/preferences" and self.command == "PUT":
            return self.json(a.browser_bridge.set_enabled(body))
        if path == "/v1/health":
            from zotero_research import VERSION

            return self.json(
                {
                    "service": "zotero-research-agent",
                    "protocol": 1,
                    "version": VERSION,
                    "capabilities": [
                        "model_connections_v1",
                        "model_discovery_v1",
                        "custom_skill_v1",
                    ],
                }
            )
        parts = path.removeprefix("/v1/" + NS + "/").split("/")
        if parts == ["lifecycle"] and self.command == "POST":
            if getattr(a, "lifecycle_registry", None) is not None:
                return self.json(
                    a.lifecycle_registry.lifecycle(
                        body.get("client_id"), body.get("state")
                    )
                )
            return self.json({"ok": True, "state": body.get("state")})
        if parts == ["settings"]:
            if self.command == "PUT":
                try:
                    a.settings = a.settings_store.save(body)
                except ValueError as exc:
                    return self.json({"detail": str(exc)}, 422)
            return self.json(a.public_settings())
        if parts == ["settings", "review-skill"]:
            try:
                a.settings_store.save_review_skill(body)
            except ValueError as exc:
                return self.json({"detail": str(exc)}, 422)
            return self.json(a.public_settings()["review_skill"])
        if (
            len(parts) == 4
            and parts[:2] == ["settings", "roles"]
            and parts[3] == "remove"
            and self.command == "POST"
        ):
            try:
                return self.json(
                    a.settings_store.remove_processing_model(parts[2], body, a)
                )
            except ValueError as exc:
                return self.json({"detail": str(exc)}, 422)
        if parts == ["settings", "rerank"] and self.command == "PUT":
            try:
                return self.json(a.settings_store.save_rerank(body))
            except ValueError as exc:
                return self.json({"detail": str(exc)}, 422)
        if parts == ["settings", "models"]:
            conn = body.get("connection", {})
            kind = body.get("kind", "chat")
            time.sleep(a.model_delays.get(conn.get("id"), 0))
            if conn.get("id") in a.model_failures:
                return self.json(
                    {
                        "detail": "模拟模型列表不可用，请检查服务或在高级选项手动填写模型 ID。"
                    },
                    422,
                )
            if kind not in {"chat", "embedding", "rerank"}:
                return self.json({"detail": "模型用途无效"}, 422)
            if not conn.get("base_url") or not (
                conn.get("api_key") or a.settings_store.vault.get(conn.get("id"))
            ):
                return self.json({"detail": "请填写服务地址和 API Key"}, 422)
            rows = (
                [{"id": "fixture-embedding", "name": "Fixture Embedding"}]
                if kind == "embedding"
                else [{"id": "fixture-rerank", "name": "Fixture Reranker"}]
                if kind == "rerank"
                else [
                    {"id": "deepseek-flash", "name": "DeepSeek Flash"},
                    {"id": "deepseek-v4-pro", "name": "DeepSeek Pro"},
                ]
                if conn.get("id") == "ds"
                else [
                    {"id": "shared-chat", "name": "Shared Research"},
                    {"id": "compact-chat", "name": "Compact Research"},
                ]
            )
            if kind == "chat":
                rows = [
                    dict(
                        row,
                        context_window=1_000_000,
                        max_output_tokens=32_000,
                        capabilities_source="provider",
                    )
                    for row in rows
                ]
            result = {
                "models": rows,
                "kind": kind,
                "filtered": conn.get("provider") != "openai_compatible",
                "truncated": False,
            }
            if not result["filtered"]:
                result["notice"] = "服务商未标注模型用途，请确认所选模型支持当前用途。"
            return self.json(result)
        if parts == ["settings", "tinyfish"]:
            result = a.settings_store.save_tinyfish(body)
            a.settings["tinyfish"] = result
            return self.json(result)
        if parts == ["settings", "mineru"]:
            result = a.settings_store.save_mineru(body)
            a.settings["mineru"] = result
            return self.json(result)
        if parts[:2] == ["settings", "test-model"]:
            a.settings_store.snapshot(model_choice=parts[2])
            return self.json({"ok": True, "seconds": 0, "usage": {"fixture": True}})
        if parts == ["settings", "test", "tinyfish"]:
            time.sleep(0.1)
            if not a.settings_store.tinyfish_status()["has_key"]:
                return self.json({"detail": "请先保存 Key"}, 422)
            return self.json(
                {
                    "ok": not a.tinyfish_failure,
                    "services": {
                        "search": {"ok": True},
                        "fetch": {"ok": False, "error": "网络连接超时"}
                        if a.tinyfish_failure
                        else {"ok": True},
                    },
                }
            )
        if parts[:2] == ["settings", "test"]:
            return self.json({"ok": True, "seconds": 0, "usage": {"fixture": True}})
        if parts == ["authorization"]:
            if a.sync_registry is None:
                if self.command == "PUT":
                    a.sync_authorization = body
                return self.json(a.sync_authorization)
            try:
                if self.command == "PUT":
                    a.sync_registry.authorize(
                        body.get("rules"), body.get("cloud_consent")
                    )
                return self.json(a.sync_registry.authorization())
            except ValueError as exc:
                return self.json({"detail": str(exc)}, 422)
        if parts == ["sources", "reconcile"] and a.sync_registry is None:
            return self.json({"sources": a.sources()})
        if parts == ["sources", "reconcile"] and a.sync_registry is not None:
            time.sleep(0.15)  # Keep the real-window pending state observable.
            if body.get("complete_snapshot") is not True:
                return self.json({"detail": "需要完整同步快照"}, 422)
            try:
                return self.json(
                    {"sources": a.sync_registry.reconcile(body["records"])}
                )
            except ValueError as exc:
                return self.json({"detail": str(exc)}, 422)
        if parts == ["index"] or parts == ["sources"]:
            return self.json(a.index())
        if parts == ["index", "control"]:
            a.queues[body["stage"] + "_paused"] = body["paused"]
            return self.json(a.queues)
        if parts == ["index", "ocr-control"]:
            mode = body["mode"]
            if (
                not body["paused"]
                and not a.queues["ocr_authorized"][mode]
                and not body.get("consent")
            ):
                return self.json({"detail": "Manual consent required"}, 422)
            a.queues.update(ocr_mode=mode, ocr_paused=body["paused"])
            if not body["paused"]:
                a.queues["ocr_authorized"][mode] = True
            return self.json(a.queues)
        if parts == ["index", "native-scope"]:
            return self.json([])
        if parts == ["sources", "retry"]:
            a.retried = True
            return self.json({"ok": True})
        if parts == ["conversations"]:
            if self.command == "POST":
                cid = "new-" + str(len(a.conversations))
                a.conversations[cid] = {"title": "新聊天", "messages": []}
                return self.json({"id": cid})
            return self.json(
                {
                    "conversations": [
                        {"id": cid, "title": c["title"]}
                        for cid, c in a.conversations.items()
                        if not c.get("archived")
                    ]
                }
            )
        if parts[0] == "conversations" and len(parts) >= 2:
            cid = parts[1]
            c = a.conversations.get(cid)
            if c is None:
                return self.json({"detail": "会话不存在。"}, 404)
            if len(parts) == 2:
                if self.command == "DELETE":
                    if any(
                        t["cid"] == cid and t["message"]["status"] == "running"
                        for t in a.tasks.values()
                    ):
                        return self.json({"detail": "请先停止该会话的任务。"}, 409)
                    c["archived"] = True
                    return self.json({"ok": True})
                if c.get("archived"):
                    return self.json({"detail": "会话不存在。"}, 404)
                if self.command == "PATCH":
                    c["title"] = body["title"]
                    return self.json({"ok": True})
                return self.json(
                    {
                        "conversation_id": cid,
                        "title": c["title"],
                        "messages": c["messages"],
                        "legacy": [],
                        "context_usage": c.get("context_usage"),
                        "token_usage": c.get("token_usage"),
                    }
                )
            if len(parts) == 3 and parts[2] == "tasks":
                try:
                    resolved = a.settings_store.snapshot(
                        model_choice=body.get("model_choice"),
                        model=body.get("model"),
                        model_connection=body.get("model_connection"),
                        reasoning_choice=body.get("reasoning_choice"),
                    )
                except ValueError as exc:
                    return self.json({"detail": str(exc)}, 422)
                tid = "live-" + str(len(a.tasks) + 1)
                mid = 100 + len(a.tasks) * 2
                c["messages"].append(
                    message(
                        mid,
                        "user",
                        body["question"],
                        "2026-11-06T10:20:00+00:00",
                        tid,
                        quote=body.get("quote"),
                    )
                )
                model = resolved["main"]["model"]
                m = message(
                    mid + 1,
                    "assistant",
                    "",
                    "2026-11-06T10:20:01+00:00",
                    tid,
                    "",
                    "running",
                    model=model,
                )
                c["messages"].append(m)
                roles = {
                    role: {
                        k: v[k]
                        for k in (
                            "id",
                            "name",
                            "provider",
                            "base_url",
                            "model",
                            "model_choice",
                            "context_window",
                            "max_output_tokens",
                            "reasoning_options",
                            "cache_options",
                        )
                        if k in v
                    }
                    for role, v in resolved.items()
                }
                a.tasks[tid] = {
                    "message": m,
                    "cid": cid,
                    "roles": roles,
                    "events": [
                        {
                            "type": "progress",
                            "text": "正在核查来源",
                            "conversation_id": cid,
                            "task_id": tid,
                        }
                    ],
                }
                return self.json(
                    {"task_id": tid, "message_id": mid + 1, "created": True}
                )
            if len(parts) == 4:
                return self.json(a.detail(parts[-1]))
            if parts[-1] == "stop":
                a.emit(parts[-2], "stopped")
                return self.json({"ok": True})
            if parts[-1] == "events":
                task = a.tasks[parts[-2]]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                pos = 0
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    with a.cv:
                        if pos >= len(task["events"]):
                            a.cv.wait(0.2)
                            continue
                        event = task["events"][pos]
                        pos += 1
                    try:
                        data = (
                            "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                        ).encode()
                        cut = len(data) // 2
                        self.wfile.write(data[:cut])
                        self.wfile.flush()
                        time.sleep(0.012)
                        self.wfile.write(data[cut:])
                        self.wfile.flush()
                    except OSError:
                        return
                    if event["type"] in ("stopped", "completed", "error"):
                        return
                return
        return self.json({"detail": "unknown fixture endpoint"}, 404)

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = request


def start():
    service = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    service.daemon_threads = True
    service.fixture = Fixture()
    threading.Thread(target=service.serve_forever, daemon=True).start()
    return service
