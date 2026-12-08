"""Task cancellation shared by embeddings and the research application."""

from contextvars import ContextVar
import threading
from typing import Protocol


class ResearchTurn(Protocol):
    task_id: str
    message_id: int
    quote: dict | None
    cancelled: threading.Event
    partial: str
    online_search_key: str | None
    browser_binding: object | None
    online_routes: object | None

    def on_delta(self, text: str) -> None: ...


class TurnCancelled(RuntimeError):
    pass


active_turn: ContextVar[ResearchTurn | None] = ContextVar(
    "active_research_turn", default=None
)


def current_turn(task_id):
    turn = active_turn.get()
    return turn if turn is not None and turn.task_id == task_id else None


def check_cancelled(task_id):
    turn = current_turn(task_id)
    if turn is not None and turn.cancelled.is_set():
        raise TurnCancelled("cancelled")
