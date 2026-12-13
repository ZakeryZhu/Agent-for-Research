"""Single loopback service; discovery file is private to the OS user profile."""

import json
import os
import secrets
import socket
import sys
from contextlib import asynccontextmanager
from . import VERSION, PROTOCOL, SERVICE_ID
from .paths import home, atomic_json


def acquire_lock(root):
    lock = open(root / "backend.lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            lock.write(b"1")
            lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def remove_own_endpoint(root):
    try:
        endpoint = root / "endpoint.json"
        if json.loads(endpoint.read_text("utf-8")).get("pid") == os.getpid():
            endpoint.unlink()
    except (OSError, ValueError):
        pass


def main():
    if os.name != "nt":
        os.umask(0o077)
    root = home()
    lock = acquire_lock(root)
    if lock is None:
        return
    # pythonw.exe has no standard streams. Libraries (including Uvicorn's
    # formatter) still call isatty()/write(); provide a non-console sink.
    for stream in ("stdout", "stderr"):
        if getattr(sys, stream) is None:
            setattr(sys, stream, open(os.devnull, "w", encoding="utf-8"))
    # Parser/model caches belong to this component, never to the original Agent.
    for key, part in [
        ("HF_HOME", "models"),
        ("TIKTOKEN_CACHE_DIR", "tokenizer-cache"),
        ("GRADIO_TEMP_DIR", "unused-ui-cache"),
    ]:
        os.environ[key] = str(root / part)
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    pairing = root / "pairing.json"
    token = (
        json.loads(pairing.read_text("utf-8"))["token"]
        if pairing.exists()
        else secrets.token_urlsafe(48)
    )
    atomic_json(pairing, {"service": SERVICE_ID, "token": token, "protocol": PROTOCOL})
    from .browser_install import prepare_bundled_host

    prepare_bundled_host()
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", 23951))
    except OSError:
        listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    atomic_json(
        root / "endpoint.json",
        {
            "service": SERVICE_ID,
            "protocol": PROTOCOL,
            "version": VERSION,
            "port": port,
            "pid": os.getpid(),
        },
    )
    import uvicorn
    from .api import create_app

    def shutdown():
        server.should_exit = True

    app = create_app(token, shutdown=shutdown)
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def managed_lifespan(application):
        try:
            async with lifespan(application):
                yield
        finally:
            # Uvicorn re-raises SIGTERM after its lifespan shuts down; on POSIX
            # the default handler exits before the outer Python finally runs.
            remove_own_endpoint(root)

    app.router.lifespan_context = managed_lifespan
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            access_log=False,
            log_level="warning",
            use_colors=False,
        )
    )
    try:
        server.run(sockets=[listener])
    finally:
        listener.close()
        remove_own_endpoint(root)
        lock.close()


if __name__ == "__main__":
    main()
