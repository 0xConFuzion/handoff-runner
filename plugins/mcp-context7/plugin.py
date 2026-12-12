"""Context7 MCP tool source.

Context7 speaks MCP over streamable HTTP (and also ships a stdio package).
The endpoint and key are configurable from Settings → Plugins, so the plugin
never has to be edited when the hosted URL changes.
"""
from __future__ import annotations

from handoff_runner.agent.mcp import McpToolSource, TRUST_CONFIG_FIELDS

TOOL_SOURCE = McpToolSource(
    id="mcp-context7",
    name="Context7",
    description="Library documentation and code examples from Context7.",
    config_schema=[
        {
            "key": "url",
            "label": "MCP endpoint",
            "type": "text",
            "default": "https://mcp.context7.com/mcp",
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
