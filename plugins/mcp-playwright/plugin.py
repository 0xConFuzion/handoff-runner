"""Playwright MCP tool source.

Runs the Playwright MCP server over stdio. The headless toggle (default on)
and the browser choice are turned into server flags in :meth:`_options`, so a
user can flip them from Settings without editing arguments by hand.
"""
from __future__ import annotations

import shlex

from handoff_runner.agent.mcp import McpToolSource, TRUST_CONFIG_FIELDS


def _truthy(value: object) -> bool:
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


class PlaywrightToolSource(McpToolSource):
    def _options(self, options: dict) -> dict:
        merged = super()._options(options)
        try:
            args = shlex.split(str(merged.get("args") or ""))
        except ValueError:
            args = []
        if _truthy(merged.get("headless")) and "--headless" not in args:
            args.append("--headless")
        if not _truthy(merged.get("headless")) and "--headless" in args:
            args.remove("--headless")
        browser = str(merged.get("browser") or "").strip()
        if browser and "--browser" not in args:
            args += ["--browser", browser]
        merged["args"] = " ".join(shlex.quote(arg) for arg in args)
        return merged


TOOL_SOURCE = PlaywrightToolSource(
    id="mcp-playwright",
    name="Playwright",
    description="Drive a browser: navigate, click, type, screenshot, and read pages.",
    config_schema=[
        {"key": "command", "label": "Server command", "type": "text", "default": "npx"},
        {
            "key": "args",
            "label": "Command arguments",
            "type": "text",
            "default": "@playwright/mcp@latest",
        },
        {
            "key": "headless",
            "label": "Headless browser",
            "type": "switch",
            "default": "1",
        },
        {
            "key": "browser",
            "label": "Browser",
            "type": "select",
            "options": [
                {"value": "", "label": "Server default"},
                {"value": "chromium", "label": "Chromium"},
                {"value": "firefox", "label": "Firefox"},
                {"value": "webkit", "label": "WebKit"},
            ],
        },
        {"key": "timeout", "label": "Timeout (seconds)", "type": "number", "default": "60"},
        *TRUST_CONFIG_FIELDS,
    ],
)
