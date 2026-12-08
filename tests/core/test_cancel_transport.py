"""Real loopback sockets: stop must close a silent upstream, not just its UI."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from thesis_research.chat_model import ChatOpenAI
from thesis_research.streaming import active_turn, TurnCancelled
from thesis_research.cancellable_io import run_async


@pytest.mark.parametrize(
    "mode",
    ["headers", "body", "stream", "responses", "tinyfish", "embedding", "rerank"],
)
def test_stop_closes_silent_socket_promptly(mode):
    entered, closed = threading.Event(), threading.Event()
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            calls.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if mode in {"body", "stream"}:
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "text/event-stream" if mode == "stream" else "application/json",
                )
                self.end_headers()
                if mode == "stream":
                    chunk = {
                        "id": "fixture",
                        "model": "fixture",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": "partial answer"},
                                "finish_reason": None,
                            }
                        ],
                    }
                    self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                    self.wfile.flush()
            entered.set()
            self.connection.settimeout(3)
            try:
                if not self.connection.recv(1):
                    closed.set()
            except ConnectionResetError:
                closed.set()
            except TimeoutError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    turn = SimpleNamespace(task_id="cancel-fixture", cancelled=threading.Event())
    outcomes, chunks = [], []
    base = f"http://127.0.0.1:{server.server_port}"
    model = ChatOpenAI(
        model="fixture",
        api_key="local-test",
        base_url=base + "/v1",
        timeout=60,
        max_retries=0,
        use_responses_api=mode == "responses",
    )

    def work():
        token = active_turn.set(turn)
        try:
            if mode == "embedding":
                from thesis_rag.embedding import SiliconFlowEmbedding

                SiliconFlowEmbedding(
                    api_key="local-test", api_base=base + "/v1"
                ).get_query_embedding("local query")
            elif mode == "rerank":
                from thesis_research.cancellable_io import post

                post(base + "/rerank", json={"query": "local query"}, timeout=60)
            elif mode == "tinyfish":
                from thesis_research.tinyfish import _request_json
                from thesis_research.streaming import check_cancelled

                _request_json(
                    "POST",
                    base + "/fetch",
                    "local-test",
                    lambda: check_cancelled(turn.task_id),
                    operation="test",
                    max_bytes=10000,
                    timeout=60,
                    json={},
                )
            elif mode in {"stream", "responses"}:
                for chunk in model.stream("local fixture"):
                    chunks.append(chunk.content)
            else:
                model.invoke("local fixture")
        except BaseException as exc:
            outcomes.append(exc)
        finally:
            active_turn.reset(token)

    worker = threading.Thread(target=work, daemon=True)
    try:
        worker.start()
        assert entered.wait(8)
        if mode == "stream":
            until = time.monotonic() + 3
            while not chunks and time.monotonic() < until:
                time.sleep(0.01)
            assert chunks == ["partial answer"]
        started = time.monotonic()
        turn.cancelled.set()
        worker.join(1.5)
        assert not worker.is_alive()
        assert time.monotonic() - started < 1.5
        assert len(outcomes) == 1 and isinstance(outcomes[0], TurnCancelled)
        assert closed.wait(1), "The actual HTTP socket must close on cancellation"
        assert len(calls) == 1, "Cancellation must not retry the request"
    finally:
        turn.cancelled.set()
        server.shutdown()
        server.server_close()


def test_async_runner_preserves_real_timeout_and_reuses_loop():
    import asyncio

    async def timeout():
        raise TimeoutError("upstream deadline")

    with pytest.raises(TimeoutError, match="upstream deadline"):
        run_async(timeout())

    async def current():
        return asyncio.get_running_loop()

    assert run_async(current()) is run_async(current())


def test_native_async_adapter_keeps_usage_and_reasoning_after_prior_cancel():
    import httpx

    calls = []

    async def response(request):
        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "local",
                "object": "chat.completion",
                "created": 0,
                "model": "fixture",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "done",
                            "reasoning_content": "private",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 7,
                    "completion_tokens": 3,
                    "total_tokens": 10,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(response))
    model = ChatOpenAI(
        model="fixture",
        api_key="local-test",
        base_url="http://localhost/v1",
        http_async_client=client,
    )
    turn = SimpleNamespace(task_id="ok", cancelled=threading.Event())
    token = active_turn.set(turn)
    try:
        first = model.bind(stream=False).invoke("first")
        second = model.bind(stream=False).invoke("second")
        assert first.content == second.content == "done"
        assert second.usage_metadata["input_tokens"] == 7
        assert second.additional_kwargs["reasoning_content"] == "private"
        assert len(calls) == 2
    finally:
        active_turn.reset(token)
        run_async(client.aclose())
