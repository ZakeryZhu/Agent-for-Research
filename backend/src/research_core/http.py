"""Wait synchronously for native async I/O, with cooperative task cancellation.

One persistent loop owns HTTP connection pools. Cancelling a wait cancels the
actual async request, rather than abandoning a synchronous request in a thread.
"""

import asyncio
import concurrent.futures
from contextvars import ContextVar
from collections.abc import Callable
import threading

request_check: ContextVar[Callable[[], None] | None] = ContextVar(
    "research_request_check", default=None
)
_lock = threading.Lock()
_loop = None


def _io_loop():
    global _loop
    with _lock:
        if _loop is None:
            loop = asyncio.new_event_loop()
            threading.Thread(
                target=loop.run_forever, name="research-http", daemon=True
            ).start()
            _loop = loop
        return _loop


def check_request():
    from .cancellation import active_turn, check_cancelled

    turn = active_turn.get()
    if turn is not None:
        check_cancelled(turn.task_id)
    check = request_check.get()
    if check is not None:
        check()


def run_async(awaitable, check=check_request):
    try:
        check()
    except BaseException:
        if asyncio.iscoroutine(awaitable):
            awaitable.close()
        raise
    finished = threading.Event()

    async def run():
        try:
            return await awaitable
        finally:
            finished.set()

    future = asyncio.run_coroutine_threadsafe(run(), _io_loop())
    try:
        while True:
            check()
            try:
                return future.result(timeout=0.05)
            except concurrent.futures.TimeoutError:
                # An operation's own TimeoutError must not become an endless wait.
                if future.done():
                    return future.result()
    except BaseException:
        future.cancel()
        finished.wait(0.5)  # allow socket/context-manager cleanup, bounded on stop
        raise


def iterate_async(iterator):
    try:
        while True:
            try:
                yield run_async(anext(iterator))
            except StopAsyncIteration:
                return
    finally:

        async def close():
            try:
                await asyncio.wait_for(iterator.aclose(), timeout=0.5)
            except (RuntimeError, asyncio.TimeoutError):
                pass

        run_async(close(), check=lambda: None)


def post(url, **kwargs):
    """Cancellable JSON/bytes POST for query embedding and reranking."""
    import httpx

    async def send():
        async with httpx.AsyncClient() as client:
            return await client.post(url, **kwargs)

    return run_async(send())
