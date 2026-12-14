"""Reconcile public Codex text deltas with authoritative item completions."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client_adapters import ClientTurn


class CodexText:
    def __init__(self, turn: "ClientTurn"):
        self.turn = turn
        self.current = None
        self.buffer = ""
        self.visible = ""
        self.partial = ""
        self.answer = ""
        self.completed: set[str] = set()

    def _show(self, text: str):
        if not text or text == self.visible:
            return
        if text.startswith(self.visible):
            self.turn.text(text[len(self.visible) :])
        else:
            self.turn.text(text, replace=True)
        self.visible = text

    def delta(self, values: dict):
        key = values.get("itemId")
        if key in self.completed:
            return
        if key != self.current:
            self.buffer = ""
            self.current = key
        self.buffer += values.get("delta", "")
        # Standalone browser activity markers can arrive split across deltas.
        marker = "::browser-complete{"
        prefix = self.buffer.lstrip()
        if marker.startswith(prefix) or prefix.startswith(marker):
            return
        self._show(self.partial + self.buffer)

    def complete(self, item: dict):
        key = item.get("id")
        if key and key in self.completed:
            return
        if key:
            self.completed.add(key)
        text = item.get("text") or (self.buffer if key == self.current else "")
        if key == self.current:
            self.buffer = ""
            self.current = None
        if not text or text.lstrip().startswith("::browser-complete{"):
            return
        phase = item.get("phase")
        if phase == "commentary":
            if not self.partial:
                self._show(text)
        elif phase == "partial_answer":
            self.partial += text
            self._show(self.partial)
        else:
            # Older clients omit phase. The completed text can also correct
            # previously streamed characters or contain an unstreamed suffix.
            self.answer = self.partial + text
            self._show(self.answer)
