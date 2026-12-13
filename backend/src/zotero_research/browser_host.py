"""Chrome/Edge native-messaging entry point. Secrets stay in this local process."""

import json
import struct
import sys
import threading
import time
import logging
from logging.handlers import RotatingFileHandler
import httpx
from .paths import home

MAX_FRAME = 4 * 1024 * 1024


def read_frame(stream):
    size = stream.read(4)
    if not size:
        return None
    if len(size) != 4:
        raise ValueError("incomplete header")
    length = struct.unpack("<I", size)[0]
    if not 0 < length <= MAX_FRAME:
        raise ValueError("invalid frame length")
    data = bytearray()
    while len(data) < length:
        part = stream.read(length - len(data))
        if not part:
            raise ValueError("incomplete frame")
        data.extend(part)
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("invalid message")
    return value


def write_frame(stream, value):
    raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
    if len(raw) > 900_000:
        raise ValueError("native response too large")
    stream.write(struct.pack("<I", len(raw)) + raw)
    stream.flush()


def main():
    out_lock = threading.Lock()
    stop = threading.Event()
    state = {"sid": None, "ui_locale": None}

    def send(data):
        with out_lock:
            write_frame(sys.stdout.buffer, data)

    root = home()
    logger = logging.getLogger("browser_connection")
    try:
        handler = RotatingFileHandler(
            root / "browser-connection.log",
            maxBytes=128_000,
            backupCount=1,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(process)d %(message)s"))
        logger.addHandler(handler)
    except OSError:
        pass
    try:
        endpoint = json.loads((root / "endpoint.json").read_text("utf-8"))
        token = json.loads((root / "pairing.json").read_text("utf-8"))["token"]
        port = endpoint["port"]
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError()
    except Exception:
        send({"error": "请先启动 Zotero 的研究运行组件"})
        return
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        trust_env=False,
        headers={"Authorization": "Bearer " + token},
        # Cold index initialization can briefly stall the local service. Give
        # its heartbeat a longer read budget without replaying tab commands.
        # Fresh loopback connections also avoid an expired server keep-alive
        # being reset as the event loop resumes after that initialization.
        timeout=httpx.Timeout(30, connect=3),
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:

        def call(path, payload):
            started = time.monotonic()
            try:
                response = client.post("/v1/browser/" + path, json=payload)
                response.raise_for_status()
                return response.json()
            except Exception as exc:
                # No URL, tab content, session ID, payload, or credentials in logs.
                logger.warning(
                    "%s %s status=%s elapsed=%.2fs",
                    path.rsplit("/", 1)[-1],
                    type(exc).__name__,
                    getattr(getattr(exc, "response", None), "status_code", None),
                    time.monotonic() - started,
                )
                raise

        def reader():
            try:
                while not stop.is_set():
                    message = read_frame(sys.stdin.buffer)
                    if message is None:
                        break
                    kind = message.get("type")
                    if kind == "hello":
                        if state["sid"]:
                            call(state["sid"] + "/disconnect", {})
                        state["sid"] = call("hello", message)["session_id"]
                        send({"connected": True})
                    elif state["sid"] and kind in {"state", "result"}:
                        call(
                            state["sid"] + ("/state" if kind == "state" else "/result"),
                            message,
                        )
            except Exception:
                try:
                    send({"error": "本机连接中断，请重新连接浏览器"})
                except Exception:
                    pass
            finally:
                stop.set()

        threading.Thread(target=reader, daemon=True).start()
        try:
            while not stop.wait(0.3):
                if state["sid"]:
                    # Only a two-value UI preference crosses this bridge. No
                    # model settings, credentials or research data are included.
                    try:
                        locale = json.loads(
                            (root / "ui-language.json").read_text("utf-8")
                        ).get("locale")
                        if (
                            locale in {"en-US", "zh-CN"}
                            and locale != state["ui_locale"]
                        ):
                            send({"ui_locale": locale})
                            state["ui_locale"] = locale
                    except (OSError, ValueError, AttributeError):
                        pass
                    value = call(state["sid"] + "/poll", {})
                    if value.get("command"):
                        send(value)
        except Exception:
            try:
                send({"error": "研究运行组件已断开，请在 Zotero 中重连"})
            except Exception:
                pass
        finally:
            if state["sid"]:
                try:
                    call(state["sid"] + "/disconnect", {})
                except Exception:
                    pass


if __name__ == "__main__":
    main()
