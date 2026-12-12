"""A tiny MCP stdio server used by the test suite.

Speaks newline-delimited JSON-RPC 2.0 on stdin/stdout:
  initialize, notifications/initialized, tools/list, tools/call.

Env knobs:
  FAKE_MCP_IGNORE_INIT=1  never answer initialize (timeout tests)
  FAKE_MCP_REQUEST_ROOTS=1
                        send a roots/list request during initialize and wait
                        for the client's answer before continuing
  FAKE_MCP_EXIT=1        exit immediately (dead-server tests)
"""
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = [
    {
        "name": "echo",
        "description": "Echo the given text.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "write_note",
        "description": "Pretend to write a note.",
        "inputSchema": {
            "type": "object",
            "properties": {"note": {"type": "string"}},
            "required": ["note"],
        },
    },
    {
        "name": "slow",
        "description": "Sleep before answering.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def main() -> int:
    if os.environ.get("FAKE_MCP_EXIT"):
        return 0
    ignore_init = bool(os.environ.get("FAKE_MCP_IGNORE_INIT"))
    request_roots = bool(os.environ.get("FAKE_MCP_REQUEST_ROOTS"))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method is None:
            continue  # a response to something we sent
        if method == "initialize":
            if ignore_init:
                continue
            if request_roots:
                # Ask the client for its roots and block until it answers,
                # like servers that need roots before serving tools.
                _send({"jsonrpc": "2.0", "id": 900, "method": "roots/list"})
                for reply_line in sys.stdin:
                    try:
                        reply = json.loads(reply_line)
                    except ValueError:
                        continue
                    if reply.get("id") == 900 and "method" not in reply:
                        break
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fake-mcp", "version": "1.0"},
                    },
                }
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = message.get("params") or {}
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if name == "echo":
                result = {
                    "content": [{"type": "text", "text": str(arguments.get("text") or "")}],
                    "isError": False,
                }
            elif name == "write_note":
                result = {
                    "content": [{"type": "text", "text": f"wrote: {arguments.get('note')}"}],
                    "isError": False,
                }
            elif name == "slow":
                time.sleep(10)
                result = {"content": [{"type": "text", "text": "finally"}], "isError": False}
            else:
                result = {
                    "content": [{"type": "text", "text": f"unknown tool {name}"}],
                    "isError": True,
                }
            _send({"jsonrpc": "2.0", "id": request_id, "result": result})
        elif request_id is not None:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"unknown method {method}"},
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
