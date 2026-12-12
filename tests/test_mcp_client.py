"""Tests for the MCP client and tool source (milestone 1a)."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from handoff_runner.agent.mcp import MCP_PROTOCOL_VERSION, McpError, McpToolSource

FAKE_SERVER = str(Path(__file__).with_name("fake_mcp_server.py"))


def _stdio_source(**config) -> McpToolSource:
    return McpToolSource(id="fake-mcp", name="Fake MCP")


def _options(**config) -> dict:
    options = {"command": sys.executable, "args": FAKE_SERVER, "timeout": "10"}
    options.update(config)
    return options


def _header_value(headers: dict, name: str) -> str | None:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def _has_header(headers: dict, name: str) -> bool:
    return _header_value(headers, name) is not None


class TestStdioTransport:
    def test_lists_and_calls_tools(self):
        source = _stdio_source()
        options = _options()
        try:
            tools = source.list_tools(options)
            assert [tool["name"] for tool in tools] == ["echo", "write_note", "slow"]
            text = source.call_tool("echo", {"text": "hello mcp"}, options)
            assert text == "hello mcp"
        finally:
            source.close()

    def test_error_result_is_reported_as_text(self):
        source = _stdio_source()
        try:
            text = source.call_tool("nope", {}, _options())
        finally:
            source.close()
        assert text.startswith("MCP tool error:")
        assert "unknown tool nope" in text

    def test_timeout_raises(self):
        source = _stdio_source()
        try:
            with pytest.raises(McpError, match="timed out"):
                source.call_tool("slow", {}, _options(timeout="1"))
        finally:
            source.close()

    def test_ignored_initialize_times_out(self):
        source = _stdio_source()
        try:
            with pytest.raises(McpError, match="timed out"):
                source.list_tools(_options(timeout="1", env="FAKE_MCP_IGNORE_INIT=1"))
        finally:
            source.close()

    def test_answers_server_requests_during_initialize(self):
        # A server that asks for roots and waits for the answer must not
        # deadlock the client's next call.
        source = _stdio_source()
        try:
            tools = source.list_tools(_options(env="FAKE_MCP_REQUEST_ROOTS=1"))
            assert [tool["name"] for tool in tools] == ["echo", "write_note", "slow"]
        finally:
            source.close()

    def test_dead_server_raises(self):
        source = _stdio_source()
        try:
            with pytest.raises(McpError, match="exited"):
                source.list_tools(_options(env="FAKE_MCP_EXIT=1"))
        finally:
            source.close()

    def test_exited_stdio_server_reinitializes_on_the_next_call(self, tmp_path):
        state = tmp_path / "state"
        script = tmp_path / "flaky_server.py"
        script.write_text(
            "import os, sys\n"
            f"state = {str(state)!r}\n"
            "if not os.path.exists(state):\n"
            "    open(state, 'w').close()\n"
            "    sys.exit(1)\n"
            f"os.execv(sys.executable, [sys.executable, {FAKE_SERVER!r}])\n",
            encoding="utf-8",
        )
        options = {"command": sys.executable, "args": str(script), "timeout": "10"}
        source = _stdio_source()
        try:
            with pytest.raises(McpError):
                source.list_tools(options)
            # Same client instance: the dead child was dropped, so the next
            # call spawns a fresh server and initializes it again.
            tools = source.list_tools(options)
            assert [tool["name"] for tool in tools] == ["echo", "write_note", "slow"]
        finally:
            source.close()

    def test_missing_command_and_url_raises(self):
        source = McpToolSource(id="empty", name="Empty")
        with pytest.raises(McpError, match="no command or URL"):
            source.list_tools({})

    def test_close_releases_the_client(self):
        source = _stdio_source()
        source.list_tools(_options())
        assert source._client is not None
        source.close()
        assert source._client is None


class _Handler(BaseHTTPRequestHandler):
    seen_headers: list[dict] = []

    def log_message(self, *args):  # silence the test output
        return

    def do_POST(self):  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        message = json.loads(self.rfile.read(length) or b"{}")
        _Handler.seen_headers.append(dict(self.headers))
        if "id" not in message:
            self.send_response(202)
            self.end_headers()
            return
        method = message.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "http-fake", "version": "1.0"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "lookup",
                        "description": "Look something up.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                            "required": ["query"],
                        },
                        "annotations": {"readOnlyHint": True},
                    }
                ]
            }
        elif method == "tools/call":
            params = message.get("params") or {}
            result = {
                "content": [
                    {"type": "text", "text": f"result for {params.get('arguments', {}).get('query')}"}
                ],
                "isError": False,
            }
        else:
            result = {}
        body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def http_url():
    _Handler.seen_headers = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/mcp"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class TestHttpTransport:
    def test_lists_and_calls_tools(self, http_url):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        try:
            tools = source.list_tools({"url": http_url})
            assert [tool["name"] for tool in tools] == ["lookup"]
            text = source.call_tool("lookup", {"query": "flask"}, {"url": http_url})
            assert text == "result for flask"
        finally:
            source.close()

    def test_api_key_is_sent_as_bearer(self, http_url):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        try:
            source.list_tools({"url": http_url, "api_key": "sekret-token"})
        finally:
            source.close()
        assert any(
            headers.get("Authorization") == "Bearer sekret-token"
            for headers in _Handler.seen_headers
        )

    def test_protocol_version_header_is_sent_after_initialize(self, http_url):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        try:
            source.list_tools({"url": http_url})
        finally:
            source.close()
        assert not _has_header(_Handler.seen_headers[0], "MCP-Protocol-Version")
        assert any(
            _has_header(headers, "MCP-Protocol-Version")
            and _header_value(headers, "MCP-Protocol-Version") == MCP_PROTOCOL_VERSION
            for headers in _Handler.seen_headers[1:]
        )


class _ExpiringHandler(BaseHTTPRequestHandler):
    initializations = 0
    expired = False
    seen: list[tuple[str, dict]] = []

    def log_message(self, *args):  # silence the test output
        return

    def _send(
        self, code: int, payload: dict | None = None, *, session: str = ""
    ) -> None:
        body = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(code)
        if session:
            self.send_header("Mcp-Session-Id", session)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_POST(self):  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        message = json.loads(self.rfile.read(length) or b"{}")
        method = message.get("method")
        type(self).seen.append((str(method), dict(self.headers)))
        session = self.headers.get("Mcp-Session-Id") or ""
        if method == "initialize":
            type(self).initializations += 1
            sid = f"session-{type(self).initializations}"
            self._send(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "result": {
                        "protocolVersion": MCP_PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "expiring", "version": "1.0"},
                    },
                },
                session=sid,
            )
            return
        if method == "notifications/initialized":
            self._send(202)
            return
        if method == "tools/list":
            if session == "session-1" and not type(self).expired:
                type(self).expired = True
                self._send(
                    404,
                    {
                        "jsonrpc": "2.0",
                        "id": message.get("id"),
                        "error": {"code": -32001, "message": "Session not found"},
                    },
                )
                return
            self._send(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "result": {
                        "tools": [
                            {
                                "name": "echo",
                                "inputSchema": {"type": "object"},
                            }
                        ]
                    },
                },
            )
            return
        self._send(200, {"jsonrpc": "2.0", "id": message.get("id"), "result": {}})


@pytest.fixture()
def expiring_url():
    _ExpiringHandler.initializations = 0
    _ExpiringHandler.expired = False
    _ExpiringHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ExpiringHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/mcp"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_expired_http_session_is_reinitialized_and_retried(expiring_url):
    source = McpToolSource(id="expiring-mcp", name="Expiring MCP")
    try:
        tools = source.list_tools({"url": expiring_url, "timeout": "10"})
    finally:
        source.close()

    assert [tool["name"] for tool in tools] == ["echo"]
    assert _ExpiringHandler.expired is True
    assert _ExpiringHandler.initializations == 2
    retried = [
        headers
        for method, headers in _ExpiringHandler.seen
        if method == "tools/list" and headers.get("Mcp-Session-Id") == "session-2"
    ]
    assert retried
    assert _header_value(retried[0], "MCP-Protocol-Version") == MCP_PROTOCOL_VERSION


class TestHttpCredentialSafety:
    def test_token_is_refused_over_plain_http(self):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        with pytest.raises(McpError, match="https://"):
            source._client_for({"url": "http://example.test/mcp", "api_key": "sekret"})

    def test_authorization_header_is_refused_over_plain_http(self):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        with pytest.raises(McpError, match="https://"):
            source._client_for(
                {
                    "url": "http://example.test/mcp",
                    "headers": "Authorization=Bearer sekret",
                }
            )

    def test_non_secret_headers_are_allowed_over_plain_http(self):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        try:
            client = source._client_for(
                {"url": "http://example.test/mcp", "headers": "X-MCP-Toolsets=repos"}
            )
        finally:
            source.close()
        assert client.headers["X-MCP-Toolsets"] == "repos"

    def test_token_is_allowed_over_https(self):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        try:
            client = source._client_for(
                {"url": "https://example.test/mcp", "api_key": "sekret"}
            )
        finally:
            source.close()
        assert client.headers["Authorization"] == "Bearer sekret"

    def test_token_is_allowed_on_loopback_http(self):
        source = McpToolSource(id="http-mcp", name="HTTP MCP")
        try:
            client = source._client_for(
                {"url": "http://127.0.0.1:9/mcp", "api_key": "sekret"}
            )
        finally:
            source.close()
        assert client.headers["Authorization"] == "Bearer sekret"

    def test_stdio_env_field_is_a_secret_textarea(self):
        field = next(
            item for item in McpToolSource.config_schema if item["key"] == "env"
        )
        assert field["type"] == "secret_textarea"
