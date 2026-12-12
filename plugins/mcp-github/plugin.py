"""GitHub MCP tool source.

The remote GitHub MCP endpoint accepts a personal access token as a bearer
token. A stdio server (for example a local github-mcp-server binary) can be
used instead by setting Command.

The restriction fields are defense-in-depth on top of the PAT's own scope:
they decide which toolsets the server even lists, and read-only mode hides
every write tool. Limits can only narrow what the token allows, never widen it.
"""
from __future__ import annotations

from handoff_runner.agent.mcp import McpToolSource, TRUST_CONFIG_FIELDS


def _truthy(value: object) -> bool:
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


class GithubToolSource(McpToolSource):
    def http_headers(self, options: dict) -> dict[str, str]:
        headers = super().http_headers(options)
        toolsets = str(options.get("toolsets") or "").strip()
        if toolsets:
            headers["X-MCP-Toolsets"] = toolsets
        exclude_tools = str(options.get("exclude_tools") or "").strip()
        if exclude_tools:
            headers["X-MCP-Exclude-Tools"] = exclude_tools
        if _truthy(options.get("readonly")):
            headers["X-MCP-Readonly"] = "true"
        return headers


TOOL_SOURCE = GithubToolSource(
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
            "key": "toolsets",
            "label": "Toolsets (comma separated)",
            "type": "text",
            "default": "repos,pull_requests",
        },
        {
            "key": "exclude_tools",
            "label": "Excluded tools (comma separated)",
            "type": "text",
            "optional": True,
        },
        {
            "key": "readonly",
            "label": "Read-only (hide every write tool)",
            "type": "switch",
            "default": "0",
        },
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
            "type": "secret_textarea",
            "optional": True,
        },
        {"key": "timeout", "label": "Timeout (seconds)", "type": "number", "default": "30"},
        *TRUST_CONFIG_FIELDS,
    ],
)
