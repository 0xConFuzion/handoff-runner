"""Tavily MCP tool source (search and extract)."""
from __future__ import annotations

from handoff_runner.agent.mcp import McpToolSource, TRUST_CONFIG_FIELDS

TOOL_SOURCE = McpToolSource(
    id="mcp-tavily",
    name="Tavily",
    description="Web search and page extraction from Tavily.",
    config_schema=[
        {
            "key": "url",
            "label": "MCP endpoint",
            "type": "text",
            "default": "https://mcp.tavily.com/mcp/",
        },
        {"key": "api_key", "label": "API key", "type": "secret", "optional": True},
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
        {"key": "timeout", "label": "Timeout (seconds)", "type": "number", "default": "30"},
        *TRUST_CONFIG_FIELDS,
    ],
)
