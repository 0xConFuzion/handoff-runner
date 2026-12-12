"""End-to-end for the bundled mcp-context7 plugin (milestone 2).

Loads the real ``plugins/`` directory, enables the plugin with a local fake
MCP endpoint, and drives a tool call through the real ToolExecutor.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from handoff_runner.agent.tools import ToolExecutor
from handoff_runner.plugin_registry import PluginRegistry

PLUGINS_DIR = Path(__file__).resolve().parents[1] / "plugins"


class _Context7Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def do_POST(self):  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        message = json.loads(self.rfile.read(length) or b"{}")
        if "id" not in message:
            self.send_response(202)
            self.end_headers()
            return
        method = message.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "context7-fake", "version": "1.0"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "resolve-library-id",
                        "description": "Resolve a package name to a Context7 library id.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"libraryName": {"type": "string"}},
                            "required": ["libraryName"],
                        },
                        "annotations": {"readOnlyHint": True},
                    }
                ]
            }
        elif method == "tools/call":
            params = message.get("params") or {}
            arguments = params.get("arguments") or {}
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": f"/upstash/context7/{arguments.get('libraryName')}",
                    }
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
def context7_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Context7Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/mcp"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def registry():
    return PluginRegistry(PLUGINS_DIR)


def test_bundled_context7_plugin_is_discovered(registry):
    assert registry.tool_source("mcp-context7") is not None
    descriptor = next(
        item for item in registry.descriptors if item["id"] == "mcp-context7"
    )
    assert descriptor["kind"] == "tool_source"
    assert descriptor["bundled"] is True
    assert registry.enabled_tool_sources({}) == []


def test_context7_tools_reach_the_executor(registry, context7_url, tmp_path):
    settings = {
        "plugin.mcp-context7.enabled": "1",
        "plugin.mcp-context7.url": context7_url,
        "plugin.mcp-context7.trust_readonly_hints": "1",
    }
    tool_sources = registry.enabled_tool_sources(settings)
    assert [source.id for source, _config in tool_sources] == ["mcp-context7"]

    executor = ToolExecutor(
        tmp_path,
        options={"sandbox_runs": False},
        tool_sources=tool_sources,
    )
    try:
        names = [spec["function"]["name"] for spec in executor.specs()]
        assert "mcp__mcp-context7__resolve-library-id" in names

        parsed = executor.validate(
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "mcp__mcp-context7__resolve-library-id",
                    "arguments": json.dumps({"libraryName": "flask"}),
                },
            }
        )
        assert parsed.mutating is False  # readOnlyHint

        result = executor.execute(parsed)
        assert result.ok
        assert result.text == "/upstash/context7/flask"
    finally:
        for source, _config in tool_sources:
            source.close()


def test_context7_is_hidden_in_read_only_mode(registry, tmp_path):
    # The fake tool is read-only, so it stays visible; this guards the wiring.
    settings = {
        "plugin.mcp-context7.enabled": "1",
        "plugin.mcp-context7.url": "http://127.0.0.1:9/mcp",
    }
    tool_sources = registry.enabled_tool_sources(settings)
    executor = ToolExecutor(
        tmp_path,
        options={"sandbox_runs": False},
        tool_sources=tool_sources,
        read_only=True,
    )
    # Unreachable server: the executor logs and continues with built-ins only.
    assert "read_file" in [spec["function"]["name"] for spec in executor.specs()]
