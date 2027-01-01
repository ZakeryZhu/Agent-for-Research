"""Route interactive requests from a shared Codex server to their originating turn."""

import json
import threading
import uuid

from .client_process import ClientError

PROMPT = "afr/desktopPrompt"
ELICIT = "mcpServer/elicitation/request"
QUESTION = "item/tool/requestUserInput"
LEGACY = {"execCommandApproval", "applyPatchApproval"}
INTERACTIVE = LEGACY | {
    ELICIT,
    QUESTION,
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
}


def as_prompt(message):
    # Use a notification envelope on the local pipe. An RPC received outside
    # the active turn would otherwise generate a default error (a real denial).
    method, params = message.get("method"), message.get("params")
    if method not in INTERACTIVE or not isinstance(params, dict):
        return None
    identifier = message.get("id")
    if type(identifier) not in (str, int) or identifier == "":
        return None
    thread = params.get("threadId") or params.get("conversationId")
    turn = params.get("turnId")
    if not isinstance(thread, str) or not thread:
        return None
    if any(params.get(key, thread) != thread for key in ("threadId", "conversationId")):
        return None
    if turn is None:
        if method not in LEGACY and method != ELICIT:
            return None
    elif not isinstance(turn, str) or not turn:
        return None
    return {
        "method": PROMPT,
        "params": {"threadId": thread, "turnId": turn, "request": message},
    }


def tool_progress(item):
    args = item.get("arguments")
    if isinstance(args, dict) and isinstance(args.get("title"), str):
        title = " ".join(args["title"].split())[:140]
        if title:
            return f"Codex · {title}"
    if item.get("server") in {"cua_repl", "computer_use"}:
        return "Codex 正在操作浏览器或应用…"
    return "Codex 正在调用工具…"


class Settled(Exception):
    """The desktop answered first, or Codex withdrew the question."""


class Dialogs:
    def __init__(self, session):
        self.session = session
        self.turn_id = None
        self.lock = threading.Lock()
        self.pending = {}
        self.active = None
        self.early = []
        self.ended = set()
        self.seen = set()
        self.questions = []
        self.resolved = set()
        self.poll = None
        self.sending = False
        self.answer = None

    def collect(self, message):
        # Reader thread. Keep consuming resolutions while the caller waits for
        # the Zotero UI. Match object identity as the server may reuse an ID.
        method, values = message.get("method"), message.get("params")
        if not isinstance(values, dict):
            return method != PROMPT
        thread = values.get("threadId")
        if thread != self.session and not (
            thread is None and method in ("$/cancelRequest", "notifications/cancelled")
        ):
            return method != PROMPT
        tid = values.get("turnId")
        with self.lock:
            if self.turn_id and tid is not None and tid != self.turn_id:
                return method != PROMPT
            if method == PROMPT:
                request = values.get("request")
                if not isinstance(request, dict) or as_prompt(request) != message:
                    return False
                rid = request["id"]
                if rid in self.pending:
                    return False
                self.pending[rid] = message
            elif method in (
                "serverRequest/resolved",
                "$/cancelRequest",
                "notifications/cancelled",
            ):
                rid = values.get("requestId", values.get("id"))
                if type(rid) in (str, int):
                    self.pending.pop(rid, None)
            elif method == "item/completed":
                self._observe_answer(values)
            elif method == "turn/completed":
                completed = (values.get("turn") or {}).get("id")
                if isinstance(completed, str):
                    self.ended.add(completed)
        return True

    def start(self, turn_id, dispatch):
        with self.lock:
            self.turn_id = turn_id
            self.pending = {
                rid: msg
                for rid, msg in self.pending.items()
                if msg["params"]["turnId"] in (None, turn_id)
            }
        for message in self.early:
            dispatch(message)
        self.early.clear()

    def check(self):
        with self.lock:
            if self.active is not None and (
                self.turn_id in self.ended
                or self.pending.get(self.active["params"]["request"]["id"])
                is not self.active
            ):
                raise Settled()

    def question(self, values):
        # Codex can also publish a question as an async agentMessage. It is
        # ordinary user input, never an approval or a JSON-RPC response.
        item = values["item"]
        key, tid = item.get("id"), values.get("turnId")
        questions = item.get("questions")
        if (
            item.get("delivery") != "async"
            or item.get("type") != "agentMessage"
            or values.get("threadId") != self.session
            or not isinstance(key, str)
            or not key
            or not isinstance(tid, str)
            or not tid
            or not isinstance(questions, list)
            or not questions
            or key in self.seen
        ):
            return
        fields = []
        for i, q in enumerate(questions):
            if not isinstance(q, dict) or not isinstance(q.get("title"), str):
                return
            options = q.get("options") or []
            if not isinstance(options, list) or not all(
                isinstance(o, str) for o in options
            ):
                return
            fields.append(
                {
                    "id": str(i),
                    "question": q["title"],
                    "options": [{"label": option} for option in options],
                }
            )
        self.seen.add(key)
        self.questions.append((tid, key, fields))

    def close(self):
        if self.poll:
            self.answer = self.poll(close=True)
            self.poll = None

    def tick(self, turn, process):
        if (
            not self.turn_id
            or self.sending
            or not self.questions
            or not turn.on_question
        ):
            return
        with self.lock:
            if self.turn_id in self.ended or self.pending:
                return
        tid, key, fields = self.questions[0]
        if tid != self.turn_id or key in self.resolved:
            self.close()
            self.questions.pop(0)
            self.answer = None
            return
        if self.answer is None:
            if not self.poll:
                turn.tool_status("请在 Zotero 中回答 Codex 的问题")
                self.poll = turn.on_question(
                    {
                        "title": "客户端需要补充信息",
                        "questions": fields,
                        "options": [
                            {"id": "submit", "label": "提交回答"},
                            {"id": "cancel", "label": "取消"},
                        ],
                    }
                )
            self.answer = self.poll()
        if self.answer is None:
            return
        reply, self.answer, self.poll = self.answer, None, None
        self.questions.pop(0)
        if reply["option"] != "submit":
            turn.on_status("已取消回答。")
            return
        turn.ensure_active()
        answers = [
            {
                "questionItemId": json.dumps(
                    ["request_user_input_async", key, i], separators=(",", ":")
                ),
                "question": q["question"],
                "answer": reply["answers"][q["id"]],
            }
            for i, q in enumerate(fields)
        ]
        payload = json.dumps(answers, ensure_ascii=False).replace("<", "\\u003c")
        text = f"<send_user_message_question_reply>\n{payload}\n</send_user_message_question_reply>"
        self.sending = True
        try:
            process.request(
                "turn/steer",
                {
                    "threadId": self.session,
                    "expectedTurnId": tid,
                    "clientUserMessageId": str(uuid.uuid4()),
                    "input": [{"type": "text", "text": text, "text_elements": []}],
                },
            )
            turn.on_status("已提交给 Codex，正在继续…")
        except ClientError:
            # A late answer must never start another turn or be sent to it.
            turn.ensure_active()
            turn.on_status("本轮未接收回答。请在原聊天继续发送。")
        finally:
            self.sending = False

    def _observe_answer(self, values):
        item = values.get("item") or {}
        if item.get("type") != "userMessage" or values.get("turnId") != self.turn_id:
            return
        for field in item.get("content") or []:
            raw = field.get("text") if isinstance(field, dict) else None
            if not isinstance(raw, str) or not raw.startswith(
                "<send_user_message_question_reply>"
            ):
                continue
            try:
                rows = json.loads(raw.partition(">")[2].rpartition("</")[0])
                for row in rows:
                    tag, key, _ = json.loads(row["questionItemId"])
                    if tag == "request_user_input_async" and isinstance(key, str):
                        self.resolved.add(key)
            except (ValueError, KeyError, TypeError):
                continue

    def handle(self, message, turn, process, respond):
        if not self.turn_id:
            self.early.append(message)
            return
        request = message["params"]["request"]
        rid = request["id"]
        with self.lock:
            if self.pending.get(rid) is not message or self.turn_id in self.ended:
                return
            self.active = message
        try:
            self.close()
            question = request["method"] == QUESTION
            turn.tool_status(
                "请在 Zotero 中回答 Codex 的问题"
                if question
                else "请在 Zotero 中确认 Codex 的请求"
            )
            reply = respond(request)
            turn.ensure_active()
            with self.lock:
                if self.pending.get(rid) is not message or self.turn_id in self.ended:
                    raise Settled()
                # No implicit decision, error or cancellation on a shared pipe.
                if "result" not in reply:
                    raise ClientError("Codex 请求无效，未提交任何决定。")
                process.send({"jsonrpc": "2.0", "id": rid, "result": reply["result"]})
                self.pending.pop(rid)
            turn.on_status("已提交给 Codex，正在继续…")
        except Settled:
            turn.on_status("Codex 已处理或撤回这条请求。")
        finally:
            with self.lock:
                self.active = None
