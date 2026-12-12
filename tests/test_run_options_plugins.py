"""End-to-end wiring from saved settings to the runner's run options.

``helpers.run_options()`` flattens the app settings into the options dict the
runner hands to providers, workflows, and tool sources. Plugin configuration
travels as a nested ``plugin_config`` map and toggles as a ``plugin_states``
map, so both the registry lookup and the enablement check must understand
those shapes.
"""
from __future__ import annotations

import sys

import pytest


@pytest.fixture()
def app_module(tmp_path, monkeypatch):
    from handoff_runner import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as module

    module.store.set_settings(
        {
            "handoff_dir": str(tmp_path / "handoffs"),
            "workdir": str(tmp_path),
            "engine": "preview",
        }
    )
    try:
        yield module
    finally:
        sys.modules.pop("app", None)


def test_run_options_carry_plugin_config_and_states(app_module):
    from handoff_runner.web import helpers

    app_module.store.set_settings(
        {
            "plugin.mcp-github.enabled": "1",
            "plugin.mcp-github.token": "ghp_from_ui",
            "plugin.mcp-github.toolsets": "repos",
            "plugin.mcp-github.readonly": "1",
            "plugin.git-branch-per-run.enabled": "1",
            "plugin.git-branch-per-run.branch_prefix": "bot/",
        }
    )

    options = helpers.run_options()

    assert options["plugin_states"]["mcp-github"] is True
    assert options["plugin_states"]["git-branch-per-run"] is True
    assert options["plugin_config"]["mcp-github"]["token"] == "ghp_from_ui"

    tool_sources = dict(
        (source.id, config)
        for source, config in app_module.registry.enabled_tool_sources(options)
    )
    assert tool_sources["mcp-github"]["token"] == "ghp_from_ui"
    assert tool_sources["mcp-github"]["toolsets"] == "repos"
    assert tool_sources["mcp-github"]["readonly"] == "1"

    assert [flow.id for flow in app_module.registry.enabled_workflows(options)] == [
        "git-branch-per-run"
    ]
    assert (
        app_module.registry.workflow_config("git-branch-per-run", options)["branch_prefix"]
        == "bot/"
    )
