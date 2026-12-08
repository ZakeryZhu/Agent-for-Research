"""Authenticated API admission gate for an idle, forward-only runtime handover."""

from collections.abc import Callable
import re
import threading

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


def version_tuple(value: str) -> tuple[int, ...]:
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value):
        raise ValueError("Expected a stable three-part version")
    return tuple(int(part) for part in value.split("."))


class UpgradeRejected(Exception):
    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status
        super().__init__(code)


class UpgradeGate:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.active = 0
        self.draining = False

    def begin(
        self, current: str, expected: str, target: str, busy: Callable[[], bool]
    ) -> None:
        with self.lock:
            if expected != current:
                raise UpgradeRejected("version_changed")
            if version_tuple(target) <= version_tuple(current):
                raise UpgradeRejected("upgrade_only", 422)
            # The prepare request itself is counted. Streaming responses remain
            # counted until the final body is sent, not merely until headers.
            if self.draining or self.active > 1 or busy():
                raise UpgradeRejected("runtime_busy")
            self.draining = True


class UpgradeMiddleware:
    def __init__(self, app: ASGIApp, gate: UpgradeGate) -> None:
        self.app, self.gate = app, gate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/v1/health":
            await self.app(scope, receive, send)
            return
        with self.gate.lock:
            admitted = not self.gate.draining
            if admitted:
                self.gate.active += 1
        if not admitted:
            await JSONResponse({"detail": "runtime_upgrading"}, status_code=503)(
                scope, receive, send
            )
            return
        try:
            await self.app(scope, receive, send)
        finally:
            with self.gate.lock:
                self.gate.active -= 1
