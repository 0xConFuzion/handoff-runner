"""GitHub MCP tool source.

The remote GitHub MCP endpoint accepts a personal access token as a bearer
token. A stdio server (for example a local github-mcp-server binary) can be
used instead by setting Command.
"""
from __future__ import annotations

from handoff_runner.agent.mcp import McpToolSource

TOOL_SOURCE = McpToolSource(
    id="mcp-github",
    name="GitHub",
    description="Repositories, issues, pull requests, and code search on GitHub.",
    config_schema=[
        {
            "key": "url",
            "label": "MCP endpoint",
            "type": "text",
            "default": "https://api.githubcopilot.com/mcp/",
        },
        {"key": "token", "label": "Personal access token", "type": "secret", "optional": True},
        {
            "key": "command",
            "label": "Command (stdio fallback)",
            "type": "text",
            "optional": True,
        },
        {
            "key": "args",
            "label": "Command arguments",
            "type": "text",
            "optional": True,
        },
        {
            "key": "env",
            "label": "Environment (KEY=VALUE per line)",
            "type": "textarea",
            "optional": True,
        },
        {"key": "timeout", "label": "Timeout (seconds)", "type": "number", "default": "30"},
    ],
)
