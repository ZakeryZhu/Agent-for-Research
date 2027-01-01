"""Keep a live client pipe for follow-up messages in the same Zotero chat."""

from contextlib import contextmanager, suppress
import atexit
import json
import threading
import uuid

from .client_process import cancelled_request
from .paths import atomic_json
from .tool_client import ToolClient

_idle = {}
_lock = threading.Lock()


def binding(directory, link):
    if not isinstance(link, str) or uuid.UUID(hex=link).hex != link:
        raise ValueError("invalid_client_link")
    return directory / "client-links" / (link + ".json")


def current_client(client, link):
    """Resolve the active turn at call time, never borrow an old task ID."""
    if not link:
        return client
    f = binding(client.root / "profiles" / client.namespace, link)
    try:
        tid = json.loads(f.read_text(encoding="utf8"))["task"]
        if not tid:
            raise ValueError
        return ToolClient(client.namespace, client.root, tid)
    except (OSError, KeyError, ValueError):
        raise ValueError("client_turn_ended") from None


def retire(process):
    if getattr(process, "afr_close", None) and not process.disconnected.is_set():
        with suppress(Exception):
            process.afr_close()
    try:
        process.close()
    finally:
        if getattr(process, "afr_sandbox", None):
            from .workbuddy_sandbox import stop

            stop(process.afr_sandbox)


def release(directory=None, kind=None, *, conversation=None):
    with _lock:
        keys = [
            k
            for k in _idle
            if (directory is None or k[0] == directory)
            and (kind is None or kind == k[1])
            and (conversation is None or _idle[k][0][0] == conversation)
        ]
        old = [_idle.pop(k)[1] for k in keys]
    for p in old:
        retire(p)


atexit.register(release)


@contextmanager
def pipe(turn, factory, command, *, env=None):
    """Only idle pipes are pooled. Failed or cancelled turns are never replayed."""
    slot = getattr(turn, "live_slot", None)
    if not slot:
        with factory(
            command,
            turn.cwd,
            turn.cancelled,
            **({"env": env} if env is not None else {}),
        ) as process:
            try:
                yield process
            finally:
                if getattr(process, "afr_sandbox", None):
                    from .workbuddy_sandbox import stop

                    stop(process.afr_sandbox)
        return
    directory, kind, identity = slot
    key = directory, kind
    process = None
    # Release the previous client only after its turn has finished. The
    # client's saved conversation remains available on the next switch.
    with _lock:
        saved = _idle.pop(key, None)
        previous = [_idle.pop(k)[1] for k in list(_idle) if k[0] == directory]
    for other in previous:
        retire(other)
    if saved:
        old_identity, candidate = saved
        if (
            identity == old_identity
            and turn.session
            and turn.session == candidate.afr_session
            and not candidate.disconnected.is_set()
            and candidate.process.poll() is None
        ):
            process = candidate
        else:
            retire(candidate)
    reused = process is not None
    link = process.afr_link if reused else turn.mcp["env"]["ZRA_NATIVE_LINK"]
    file = binding(directory, link)
    file.parent.mkdir(exist_ok=True, mode=0o700)
    ok = False
    try:
        atomic_json(file, {"task": turn.current_task})
        if not reused:
            process = factory(
                command,
                turn.cwd,
                turn.cancelled,
                **({"env": env} if env is not None else {}),
            )
            process.afr_link = link
        process.cancelled = turn.cancelled
        process.afr_reused = reused
        turn.live_pipe = process
        if reused:
            turn.on_status("已复用当前会话的客户端进程。")
        yield process
        turn.ensure_active()
        ok = bool(getattr(process, "afr_session", None))
    finally:
        try:
            file.unlink(missing_ok=True)
        except OSError:
            ok = False
        if process is not None:
            if ok:
                process.notification = lambda _: None
                process.server_request = cancelled_request
                process.before_reply = None
                process.on_tick = None
                with _lock:
                    previous = _idle.get(key)
                    _idle[key] = (identity, process)
                if previous:
                    retire(previous[1])
            else:
                retire(process)
