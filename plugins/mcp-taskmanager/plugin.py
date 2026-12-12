"""Taskmanager MCP tool source (stdio).

Point it at your Taskmanager MCP server command; the tools it advertises are
namespaced as ``mcp__mcp-taskmanager__<tool>`` in the agent loop.
"""
from __future__ import annotations

from handoff_runner.agent.mcp import McpToolSource, TRUST_CONFIG_FIELDS

TOOL_SOURCE = McpToolSource(
    id="mcp-taskmanager",
    name="Taskmanager",
    description="Plan, split, and track tasks with the Taskmanager MCP server.",
    config_schema=[
        {"key": "command", "label": "Server command", "type": "text"},
        {"key": "args", "label": "Command arguments", "type": "text", "optional": True},
        {
            "key": "env",
            "label": "Environment (KEY=VALUE per line)",
            "type": "secret_textarea",
            "optional": True,
        },
        {"key": "timeout", "label": "Timeout (seconds)", "type": "number", "default": "30"},
        *TRUST_CONFIG_FIELDS,
    ],
)
