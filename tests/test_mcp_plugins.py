"""Bundled MCP tool-source plugins (milestone 3)."""
from __future__ import annotations

from pathlib import Path

import pytest

from handoff_runner.plugin_registry import PluginRegistry

PLUGINS_DIR = Path(__file__).resolve().parents[1] / "plugins"
MCP_PLUGIN_IDS = [
    "mcp-context7",
    "mcp-tavily",
    "mcp-github",
    "mcp-playwright",
    "mcp-taskmanager",
]


@pytest.fixture(scope="module")
def registry() -> PluginRegistry:
    return PluginRegistry(PLUGINS_DIR)


@pytest.mark.parametrize("plugin_id", MCP_PLUGIN_IDS)
def test_every_mcp_plugin_loads_disabled(registry, plugin_id):
    source = registry.tool_source(plugin_id)
    assert source is not None
    descriptor = next(item for item in registry.descriptors if item["id"] == plugin_id)
    assert descriptor["kind"] == "tool_source"
    assert descriptor["bundled"] is True
    assert descriptor["healthy"] is True
    assert descriptor["config_schema"]
    assert registry.is_enabled(plugin_id, {}) is False


@pytest.mark.parametrize("plugin_id", ["mcp-github", "mcp-taskmanager"])
def test_stdio_env_is_a_secret_field(registry, plugin_id):
    descriptor = next(
        item for item in registry.descriptors if item["id"] == plugin_id
    )
    env = next(
        field for field in descriptor["config_schema"] if field["key"] == "env"
    )
    assert env["type"] == "secret_textarea"
    assert f"plugin.{plugin_id}.env" in registry.secret_keys()


def test_playwright_headless_is_a_toggle(registry):
    source = registry.tool_source("mcp-playwright")
    headless = source._options({"headless": "1"})
    assert "--headless" in headless["args"].split()
    headed = source._options({"headless": "0"})
    assert "--headless" not in headed["args"].split()
    firefox = source._options({"headless": "1", "browser": "firefox"})
    tokens = firefox["args"].split()
    assert "--browser" in tokens
    assert tokens[tokens.index("--browser") + 1] == "firefox"


def test_playwright_toggle_wins_over_explicit_args(registry):
    source = registry.tool_source("mcp-playwright")
    merged = source._options({"headless": "0", "args": "@playwright/mcp@latest --headless"})
    # Turning the toggle off removes an explicit --headless too.
    assert merged["args"].split().count("--headless") == 0
    merged = source._options({"headless": "1", "args": "@playwright/mcp@latest"})
    assert merged["args"].split().count("--headless") == 1


def test_github_config_reaches_the_tool_source_from_run_options(registry):
    """The runner's nested plugin_config map must configure the real source."""
    options = {
        "plugin_states": {"mcp-github": True},
        "plugin_config": {
            "mcp-github": {
                "url": "http://127.0.0.1:9/mcp",
                "token": "ghp_from_ui",
                "toolsets": "repos",
                "readonly": "1",
            }
        },
    }

    pairs = registry.enabled_tool_sources(options)

    assert [source.id for source, _config in pairs] == ["mcp-github"]
    source, config = pairs[0]
    assert config["token"] == "ghp_from_ui"
    assert config["toolsets"] == "repos"
    assert config["readonly"] == "1"
    client = source._client_for(config)
    assert client.headers["Authorization"] == "Bearer ghp_from_ui"
    assert client.headers["X-MCP-Toolsets"] == "repos"
    assert client.headers["X-MCP-Readonly"] == "true"


def test_github_token_becomes_a_bearer_header(registry):
    source = registry.tool_source("mcp-github")
    client = source._client_for({"url": "http://127.0.0.1:9/mcp", "token": "ghp_test"})
    assert client.headers == {"Authorization": "Bearer ghp_test"}


def test_github_restrictions_become_headers(registry):
    source = registry.tool_source("mcp-github")
    client = source._client_for(
        {
            "url": "http://127.0.0.1:9/mcp",
            "token": "ghp_test",
            "toolsets": "repos,pull_requests",
            "exclude_tools": "delete_repository",
            "readonly": "1",
        }
    )
    assert client.headers == {
        "Authorization": "Bearer ghp_test",
        "X-MCP-Toolsets": "repos,pull_requests",
        "X-MCP-Exclude-Tools": "delete_repository",
        "X-MCP-Readonly": "true",
    }


def test_github_readonly_is_off_unless_toggled(registry):
    source = registry.tool_source("mcp-github")
    client = source._client_for({"url": "http://127.0.0.1:9/mcp", "token": "ghp_test"})
    assert "X-MCP-Readonly" not in client.headers


def test_github_extra_headers_merge_and_token_wins(registry):
    source = registry.tool_source("mcp-github")
    client = source._client_for(
        {
            "url": "http://127.0.0.1:9/mcp",
            "token": "ghp_test",
            "headers": "X-MCP-Lockdown=true\nAuthorization=Bearer stale",
        }
    )
    assert client.headers["X-MCP-Lockdown"] == "true"
    assert client.headers["Authorization"] == "Bearer ghp_test"



def test_tavily_defaults_to_http(registry):
    source = registry.tool_source("mcp-tavily")
    options = registry.config_for("mcp-tavily", {})
    assert options["url"] == "https://mcp.tavily.com/mcp/"
    client = source._client_for(options)
    assert client.__class__.__name__ == "_HttpClient"


def test_taskmanager_requires_a_command(registry):
    source = registry.tool_source("mcp-taskmanager")
    with pytest.raises(ValueError, match="command"):
        source.validate({})
    source.validate({"command": "taskmanager-mcp"})
