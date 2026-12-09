"""A tiny OpenAI-compatible mock server for the agent integration tests."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class MockOpenAIServer:
    """Serve scripted chat-completion responses over SSE, NDJSON, or JSON.

    Each entry in *responses* is a list of event dictionaries for one request.
    ``reject_tools_once`` makes the first request that contains ``tools`` fail
    with HTTP 400 so the retry-without-tools path can be exercised.
    ``delay`` makes every response wait that many seconds, so tests can rely
    on an earlier scripted event being visible before a later one arrives.
    """

    def __init__(
        self,
        responses: list[list[dict[str, Any]]] | None = None,
        *,
        mode: str = "sse",
        reject_tools_once: bool = False,
        status_code: int | None = None,
        send_done: bool = True,
        delay: float | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.mode = mode
        self.reject_tools_once = reject_tools_once
        self.status_code = status_code
        self.send_done = send_done
        self.delay = delay
        self.requests: list[dict[str, Any]] = []
        self.rejected = False
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def port(self) -> int:
        assert self._server is not None
        return int(self._server.server_address[1])

    def start(self) -> "MockOpenAIServer":
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - http.server API
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    payload = {}
                owner.requests.append(payload)

                if (
                    owner.reject_tools_once
                    and "tools" in payload
                    and not owner.rejected
                ):
                    owner.rejected = True
                    body = b'{"error":"tools are not supported"}'
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if owner.status_code is not None:
                    body = b'{"error":"scripted failure"}'
                    self.send_response(owner.status_code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if owner.delay is not None:
                    time.sleep(owner.delay)

                events = owner.responses.pop(0) if owner.responses else []
                if owner.mode == "json":
                    event = events[0] if events else {}
                    body = json.dumps(event).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                self.send_response(200)
                if owner.mode == "ndjson":
                    self.send_header("Content-Type", "application/x-ndjson")
                else:
                    self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in events:
                    line = json.dumps(event) + "\n"
                    if owner.mode == "sse":
                        line = "data: " + line
                    self.wfile.write(line.encode("utf-8"))
                    self.wfile.flush()
                if owner.mode == "sse" and owner.send_done:
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()

            def log_message(self, *_args: Any) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True, name="mock-openai"
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def __enter__(self) -> "MockOpenAIServer":
        return self.start()

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


def delta(
    *,
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    finish_reason: str | None = None,
    reasoning_content: str | None = None,
) -> dict[str, Any]:
    choice: dict[str, Any] = {"delta": {}}
    if content is not None:
        choice["delta"]["content"] = content
    if tool_calls is not None:
        choice["delta"]["tool_calls"] = tool_calls
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    if reasoning_content is not None:
        choice["delta"]["reasoning_content"] = reasoning_content
    return {"choices": [choice]}


def fragment(
    index: int,
    *,
    call_id: str | None = None,
    name: str | None = None,
    arguments: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {"index": index, "function": {}}
    if call_id is not None:
        item["id"] = call_id
        item["type"] = "function"
    if name is not None:
        item["function"]["name"] = name
    if arguments is not None:
        item["function"]["arguments"] = arguments
    return item
