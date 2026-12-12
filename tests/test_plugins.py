"""Unit tests for plugin discovery in ``plugin_registry``.

Covers the four failure surfaces a plugin can hit when the app scans the
plugins directory:
- manifest validation (JSON shape, id pattern, api_version, kind, entry)
- duplicate plugin ids (within the plugins dir and against built-ins)
- entry path traversal (``../``, absolute paths, and escaping symlinks)
- import failures (syntax errors, runtime errors, missing exports)

Every test builds its own plugins directory under pytest's temp directory;
the repository's bundled plugins are never touched.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from handoff_runner.plugin_registry import PLUGIN_ID_RE, PluginRegistry

BUILTIN_IDS = {"preview", "cli", "local", "api"}


# -- fixtures and helpers ----------------------------------------------------
@pytest.fixture
def plugins_dir(tmp_path) -> Path:
    return tmp_path / "plugins"


def _provider_entry(plugin_id: str) -> str:
    return (
        "class P:\n"
        f"    id = {plugin_id!r}\n"
        '    name = "P"\n'
        '    version = "1.0.0"\n'
        '    description = ""\n'
        "    config_schema = []\n"
        "\n"
        "PROVIDER = P()\n"
    )


def _workflow_entry(plugin_id: str) -> str:
    return (
        "class W:\n"
        f"    id = {plugin_id!r}\n"
        '    name = "W"\n'
        '    version = "1.0.0"\n'
        '    description = ""\n'
        '    hooks = ["before_item"]\n'
        "    config_schema = []\n"
        "\n"
        "WORKFLOW = W()\n"
    )


def _service_entry(plugin_id: str) -> str:
    return (
        "class S:\n"
        f"    id = {plugin_id!r}\n"
        '    name = "S"\n'
        '    version = "1.0.0"\n'
        '    description = ""\n'
        "    config_schema = []\n"
        "\n"
        "    def start(self, ctx):\n"
        "        return None\n"
        "\n"
        "    def stop(self):\n"
        "        return None\n"
        "\n"
        "SERVICE = S()\n"
    )


def _importer_entry(plugin_id: str) -> str:
    return (
        "class I:\n"
        f"    id = {plugin_id!r}\n"
        '    name = "I"\n'
        '    version = "1.0.0"\n'
        '    description = ""\n'
        "    config_schema = []\n"
        "\n"
        "    def validate(self, options):\n"
        "        return None\n"
        "\n"
        "    def parse(self, text, *, filename, options):\n"
        "        return []\n"
        "\n"
        "IMPORTER = I()\n"
    )


def _model_source_entry(plugin_id: str) -> str:
    return (
        "from handoff_runner.plugin_api import BaseModelSource\n"
        "\n"
        "class M(BaseModelSource):\n"
        f"    id = {plugin_id!r}\n"
        '    name = "M"\n'
        '    version = "1.0.0"\n'
        '    description = ""\n'
        '    storage_subdir = "models"\n'
        "    config_schema = []\n"
        "\n"
        "    def search(self, query='', sort='downloads', skip=0, limit=30, config=None):\n"
        "        return {'models': [], 'has_more': False}\n"
        "\n"
        "MODEL_SOURCE = M()\n"
    )


def _tool_source_entry(plugin_id: str) -> str:
    return (
        "from handoff_runner.plugin_api import BaseToolSource\n"
        "\n"
        "class T(BaseToolSource):\n"
        f"    id = {plugin_id!r}\n"
        '    name = "T"\n'
        '    version = "1.0.0"\n'
        '    description = ""\n'
        '    config_schema = [{"key": "url", "label": "URL", "type": "text"}]\n'
        "\n"
        "    def list_tools(self, options):\n"
        "        return []\n"
        "\n"
        "    def call_tool(self, name, arguments, options):\n"
        "        return ''\n"
        "\n"
        "TOOL_SOURCE = T()\n"
    )


def _configured_workflow_entry(plugin_id: str) -> str:
    return (
        "class W:\n"
        f"    id = {plugin_id!r}\n"
        '    name = "W"\n'
        '    version = "1.0.0"\n'
        '    description = ""\n'
        '    hooks = ["before_item"]\n'
        '    config_schema = [\n'
        '        {"key": "prefix", "label": "Prefix", "type": "text", "default": "agent/"},\n'
        "    ]\n"
        "\n"
        "WORKFLOW = W()\n"
    )


def _manifest(plugin_id: str, kind: str = "provider", entry: str = "plugin.py", **overrides) -> dict:
    data = {"id": plugin_id, "api_version": 1, "kind": kind, "entry": entry}
    data.update(overrides)
    return data


def _write_plugin(
    base: Path,
    folder: str,
    *,
    manifest: dict | str,
    entry: str | None = None,
    entry_name: str = "plugin.py",
) -> Path:
    path = base / folder
    path.mkdir(parents=True)
    (path / "plugin.json").write_text(
        manifest if isinstance(manifest, str) else json.dumps(manifest),
        encoding="utf-8",
    )
    if entry is not None:
        (path / entry_name).write_text(entry, encoding="utf-8")
    return path


def _errors(reg: PluginRegistry, plugin_id: str | None = None) -> list[dict]:
    items = reg.errors
    if plugin_id is not None:
        items = [item for item in items if item["id"] == plugin_id]
    return items


def _descriptor(reg: PluginRegistry, plugin_id: str) -> dict | None:
    for item in reg.descriptors:
        if item["id"] == plugin_id:
            return item
    return None


# -- manifest validation ------------------------------------------------------
class TestManifestValidation:
    def test_non_plugin_entries_are_ignored(self, plugins_dir):
        plugins_dir.mkdir()
        (plugins_dir / "stray.txt").write_text("not a plugin", encoding="utf-8")
        (plugins_dir / "no-manifest").mkdir()
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert set(reg.providers) == BUILTIN_IDS

    def test_manifest_must_be_a_json_object(self, plugins_dir):
        _write_plugin(plugins_dir, "array", manifest="[1, 2, 3]")
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "array") == [{"id": "array", "error": "plugin.json must contain an object"}]

    def test_malformed_json_is_reported(self, plugins_dir):
        _write_plugin(plugins_dir, "broken-json", manifest="{not json")
        reg = PluginRegistry(plugins_dir)
        errors = _errors(reg, "broken-json")
        assert len(errors) == 1
        assert errors[0]["error"]

    def test_missing_id_is_rejected(self, plugins_dir):
        manifest = {"api_version": 1, "kind": "provider"}
        _write_plugin(plugins_dir, "no-id", manifest=manifest)
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "no-id") == [{"id": "no-id", "error": "invalid plugin id"}]

    @pytest.mark.parametrize(
        "value",
        ["GOOD", "-good", "_good", "good id", "good!", "a" * 65],
    )
    def test_id_must_match_pattern(self, plugins_dir, value):
        _write_plugin(plugins_dir, "bad-id", manifest=_manifest(value))
        reg = PluginRegistry(plugins_dir)
        # The error is reported under the manifest id itself.
        assert _errors(reg, value) == [{"id": value, "error": "invalid plugin id"}]

    @pytest.mark.parametrize("value", ["good", "a0_.-", "a" * 64])
    def test_id_pattern_accepts_valid_ids(self, value):
        assert PLUGIN_ID_RE.match(value)

    @pytest.mark.parametrize("api_version", [0, 2, None])
    def test_api_version_must_match(self, plugins_dir, api_version):
        manifest = _manifest("wrong-api")
        if api_version is None:
            manifest.pop("api_version")
        else:
            manifest["api_version"] = api_version
        _write_plugin(plugins_dir, "wrong-api", manifest=manifest)
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "wrong-api") == [
            {"id": "wrong-api", "error": "unsupported plugin api_version (expected 1)"}
        ]

    def test_kind_must_be_a_known_extension_point(self, plugins_dir):
        _write_plugin(plugins_dir, "bad-kind", manifest=_manifest("bad-kind", kind="engine"))
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "bad-kind") == [
            {
                "id": "bad-kind",
                "error": "kind must be provider, workflow, importer, service, "
                "model_source, or tool_source",
            }
        ]

    def test_id_colliding_with_builtin_is_rejected(self, plugins_dir):
        _write_plugin(
            plugins_dir, "shadow",
            manifest=_manifest("cli"), entry=_provider_entry("cli"),
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "cli") == [
            {"id": "cli", "error": "plugin id collides with a built-in"}
        ]
        assert reg.provider("cli") is not None  # the built-in is untouched

    def test_entry_file_must_exist(self, plugins_dir):
        _write_plugin(
            plugins_dir, "no-entry",
            manifest=_manifest("no-entry", entry="missing.py"),
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "no-entry") == [{"id": "no-entry", "error": "entry file not found"}]

    def test_object_id_must_match_manifest_id(self, plugins_dir):
        _write_plugin(
            plugins_dir, "mismatch",
            manifest=_manifest("mismatch"), entry=_provider_entry("other"),
        )
        reg = PluginRegistry(plugins_dir)
        errors = _errors(reg, "mismatch")
        assert len(errors) == 1
        assert "does not match manifest id" in errors[0]["error"]

    def test_valid_provider_plugin_loads(self, plugins_dir):
        _write_plugin(
            plugins_dir, "good",
            manifest=_manifest("good"), entry=_provider_entry("good"),
        )
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.provider("good") is not None
        descriptor = _descriptor(reg, "good")
        assert descriptor["kind"] == "provider"
        assert descriptor["builtin"] is False
        assert descriptor["enabled"] is True
        assert descriptor["healthy"] is True
        assert descriptor["error"] == ""

    def test_valid_workflow_plugin_loads(self, plugins_dir):
        _write_plugin(
            plugins_dir, "flow",
            manifest=_manifest("flow", kind="workflow"), entry=_workflow_entry("flow"),
        )
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.workflow("flow") is not None
        assert _descriptor(reg, "flow")["kind"] == "workflow"

    def test_valid_importer_plugin_loads(self, plugins_dir):
        _write_plugin(
            plugins_dir, "tasks",
            manifest=_manifest("tasks", kind="importer"), entry=_importer_entry("tasks"),
        )
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.importer("tasks") is not None
        assert _descriptor(reg, "tasks")["kind"] == "importer"

    def test_valid_model_source_plugin_loads(self, plugins_dir):
        _write_plugin(
            plugins_dir, "source",
            manifest=_manifest("source", kind="model_source"),
            entry=_model_source_entry("source"),
        )
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.model_source("source") is not None
        descriptor = _descriptor(reg, "source")
        assert descriptor["kind"] == "model_source"
        assert descriptor["healthy"] is True

    def test_valid_service_plugin_loads(self, plugins_dir):
        _write_plugin(
            plugins_dir, "worker",
            manifest=_manifest("worker", kind="service"), entry=_service_entry("worker"),
        )
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.service("worker") is not None
        assert _descriptor(reg, "worker")["kind"] == "service"

    def test_valid_tool_source_plugin_loads(self, plugins_dir):
        _write_plugin(
            plugins_dir, "mcp-tools",
            manifest=_manifest("mcp-tools", kind="tool_source"),
            entry=_tool_source_entry("mcp-tools"),
        )
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.tool_source("mcp-tools") is not None
        descriptor = _descriptor(reg, "mcp-tools")
        assert descriptor["kind"] == "tool_source"
        assert descriptor["healthy"] is True

    def test_tool_source_entry_must_export_tool_source(self, plugins_dir):
        _write_plugin(
            plugins_dir, "empty-tools",
            manifest=_manifest("empty-tools", kind="tool_source"),
            entry="# nothing exported\n",
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "empty-tools") == [
            {
                "id": "empty-tools",
                "error": "plugin.py must export TOOL_SOURCE for a tool source plugin",
            }
        ]

    def test_enabled_tool_sources_honours_toggle_and_config(self, plugins_dir):
        _write_plugin(
            plugins_dir, "mcp-tools",
            manifest=_manifest("mcp-tools", kind="tool_source"),
            entry=_tool_source_entry("mcp-tools"),
        )
        reg = PluginRegistry(plugins_dir)
        settings = {
            "plugin.mcp-tools.enabled": "1",
            "plugin.mcp-tools.url": "http://127.0.0.1:9999/mcp",
        }
        pairs = reg.enabled_tool_sources(settings)
        assert [source.id for source, _config in pairs] == ["mcp-tools"]
        assert pairs[0][1] == {"url": "http://127.0.0.1:9999/mcp"}
        assert reg.enabled_tool_sources({"plugin.mcp-tools.enabled": "0"}) == []
        # The runner carries a plugin_states map instead of raw enabled keys.
        assert reg.enabled_tool_sources(
            {"plugin_states": {"mcp-tools": True}, "plugin.mcp-tools.url": "u"}
        )
        assert reg.enabled_tool_sources({"plugin_states": {"mcp-tools": False}}) == []

    def test_close_tool_sources_closes_each_source(self, plugins_dir):
        _write_plugin(
            plugins_dir, "mcp-tools",
            manifest=_manifest("mcp-tools", kind="tool_source"),
            entry=_tool_source_entry("mcp-tools"),
        )
        reg = PluginRegistry(plugins_dir)
        closed: list[str] = []
        reg.tool_source("mcp-tools").close = lambda: closed.append("mcp-tools")
        reg.close_tool_sources()
        assert closed == ["mcp-tools"]

    def test_service_entry_must_export_service(self, plugins_dir):
        _write_plugin(
            plugins_dir, "empty-service",
            manifest=_manifest("empty-service", kind="service"),
            entry="# nothing exported\n",
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "empty-service") == [
            {"id": "empty-service", "error": "plugin.py must export SERVICE for a service plugin"}
        ]


# -- duplicate ids --------------------------------------------------------------
class TestDuplicateIds:
    def test_second_plugin_with_same_id_is_rejected(self, plugins_dir):
        for folder in ("aaa", "zzz"):
            _write_plugin(
                plugins_dir, folder,
                manifest=_manifest("dup"), entry=_provider_entry("dup"),
            )
        reg = PluginRegistry(plugins_dir)
        # Folders are scanned in sorted order: aaa loads, zzz fails.
        assert _errors(reg) == [{"id": "dup", "error": "duplicate plugin id"}]
        assert reg.provider("dup") is not None
        descriptors = [d for d in reg.descriptors if d["id"] == "dup"]
        assert len(descriptors) == 2
        assert [d["healthy"] for d in descriptors] == [True, False]

    def test_duplicate_id_across_kinds_is_rejected(self, plugins_dir):
        _write_plugin(
            plugins_dir, "aaa",
            manifest=_manifest("dup"), entry=_provider_entry("dup"),
        )
        _write_plugin(
            plugins_dir, "zzz",
            manifest=_manifest("dup", kind="workflow"), entry=_workflow_entry("dup"),
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg) == [{"id": "dup", "error": "duplicate plugin id"}]
        assert reg.workflow("dup") is None

    def test_duplicate_importer_id_is_rejected(self, plugins_dir):
        _write_plugin(
            plugins_dir, "aaa",
            manifest=_manifest("dup", kind="importer"), entry=_importer_entry("dup"),
        )
        _write_plugin(
            plugins_dir, "zzz",
            manifest=_manifest("dup", kind="importer"), entry=_importer_entry("dup"),
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg) == [{"id": "dup", "error": "duplicate plugin id"}]
        assert reg.importer("dup") is not None


# -- path traversal ---------------------------------------------------------------
class TestPathTraversal:
    def test_entry_with_dotdot_cannot_escape_folder(self, plugins_dir):
        _write_plugin(
            plugins_dir, "sneaky",
            manifest=_manifest("sneaky", entry="../evil.py"),
        )
        (plugins_dir / "evil.py").write_text(_provider_entry("evil"), encoding="utf-8")
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "sneaky") == [
            {"id": "sneaky", "error": "entry path escapes the plugin folder"}
        ]
        assert reg.provider("sneaky") is None

    def test_absolute_entry_cannot_escape_folder(self, plugins_dir, tmp_path):
        outside = tmp_path / "outside.py"
        outside.write_text(_provider_entry("outside"), encoding="utf-8")
        _write_plugin(
            plugins_dir, "absolute",
            manifest=_manifest("absolute", entry=str(outside)),
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "absolute") == [
            {"id": "absolute", "error": "entry path escapes the plugin folder"}
        ]

    def test_symlink_entry_cannot_escape_folder(self, plugins_dir, tmp_path):
        outside = tmp_path / "outside.py"
        outside.write_text(_provider_entry("outside"), encoding="utf-8")
        folder = _write_plugin(
            plugins_dir, "linked",
            manifest=_manifest("linked", entry="link.py"),
        )
        (folder / "link.py").symlink_to(outside)
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "linked") == [
            {"id": "linked", "error": "entry path escapes the plugin folder"}
        ]

    def test_entry_in_subdirectory_is_allowed(self, plugins_dir):
        folder = _write_plugin(
            plugins_dir, "nested",
            manifest=_manifest("nested", entry="inner/plugin.py"),
            entry=None,
        )
        (folder / "inner").mkdir()
        (folder / "inner" / "plugin.py").write_text(_provider_entry("nested"), encoding="utf-8")
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.provider("nested") is not None

    def test_normalized_entry_staying_inside_is_allowed(self, plugins_dir):
        folder = _write_plugin(
            plugins_dir, "roundabout",
            manifest=_manifest("roundabout", entry="inner/../plugin.py"),
            entry=_provider_entry("roundabout"),
        )
        (folder / "inner").mkdir()
        reg = PluginRegistry(plugins_dir)
        assert reg.errors == []
        assert reg.provider("roundabout") is not None


# -- import failures ----------------------------------------------------------------
class TestImportFailures:
    def test_entry_syntax_error_is_reported(self, plugins_dir):
        _write_plugin(
            plugins_dir, "syntax",
            manifest=_manifest("syntax"), entry="def broken(:\n",
        )
        reg = PluginRegistry(plugins_dir)
        errors = _errors(reg, "syntax")
        assert len(errors) == 1
        assert "invalid syntax" in errors[0]["error"]
        assert reg.provider("syntax") is None

    def test_entry_runtime_error_is_reported(self, plugins_dir):
        _write_plugin(
            plugins_dir, "runtime",
            manifest=_manifest("runtime"), entry="raise RuntimeError('boom at import')\n",
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "runtime") == [{"id": "runtime", "error": "boom at import"}]

    def test_entry_must_export_provider_or_workflow(self, plugins_dir):
        _write_plugin(
            plugins_dir, "empty",
            manifest=_manifest("empty"), entry="# nothing exported\n",
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "empty") == [
            {"id": "empty", "error": "plugin.py must export PROVIDER or WORKFLOW"}
        ]

    def test_importer_entry_must_export_importer(self, plugins_dir):
        _write_plugin(
            plugins_dir, "empty-import",
            manifest=_manifest("empty-import", kind="importer"),
            entry="# nothing exported\n",
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "empty-import") == [
            {
                "id": "empty-import",
                "error": "plugin.py must export IMPORTER for an importer plugin",
            }
        ]

    def test_model_source_entry_must_export_model_source(self, plugins_dir):
        _write_plugin(
            plugins_dir, "empty-source",
            manifest=_manifest("empty-source", kind="model_source"),
            entry="# nothing exported\n",
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "empty-source") == [
            {
                "id": "empty-source",
                "error": "plugin.py must export MODEL_SOURCE for a model source plugin",
            }
        ]

    def test_importer_is_not_registered_when_descriptor_build_fails(self, plugins_dir):
        entry = (
            "class I:\n"
            "    id = 'broken-schema'\n"
            '    name = "I"\n'
            '    version = "1.0.0"\n'
            '    description = ""\n'
            "    config_schema = 5\n"
            "\n"
            "    def validate(self, options):\n"
            "        return None\n"
            "\n"
            "    def parse(self, text, *, filename, options):\n"
            "        return []\n"
            "\n"
            "IMPORTER = I()\n"
        )
        _write_plugin(
            plugins_dir, "broken-schema",
            manifest=_manifest("broken-schema", kind="importer"),
            entry=entry,
        )
        reg = PluginRegistry(plugins_dir)
        assert _errors(reg, "broken-schema")
        assert reg.importer("broken-schema") is None

    def test_bad_plugin_does_not_block_good_plugins(self, plugins_dir):
        _write_plugin(
            plugins_dir, "aaa-broken",
            manifest=_manifest("broken"), entry="raise RuntimeError('boom')\n",
        )
        _write_plugin(
            plugins_dir, "zzz-good",
            manifest=_manifest("good"), entry=_provider_entry("good"),
        )
        reg = PluginRegistry(plugins_dir)
        assert [item["id"] for item in reg.errors] == ["broken"]
        assert reg.provider("good") is not None
        assert reg.provider("broken") is None

    def test_failed_plugin_descriptor_is_unhealthy(self, plugins_dir):
        _write_plugin(
            plugins_dir, "broken",
            manifest=_manifest("broken"), entry="raise RuntimeError('boom')\n",
        )
        reg = PluginRegistry(plugins_dir)
        descriptor = _descriptor(reg, "broken")
        assert descriptor["enabled"] is False
        assert descriptor["healthy"] is False
        assert descriptor["error"] == "boom"
        assert descriptor["config_schema"] == []

    def test_reload_recovers_when_bad_plugin_is_removed(self, plugins_dir):
        _write_plugin(
            plugins_dir, "aaa-broken",
            manifest=_manifest("broken"), entry="raise RuntimeError('boom')\n",
        )
        _write_plugin(
            plugins_dir, "zzz-good",
            manifest=_manifest("good"), entry=_provider_entry("good"),
        )
        reg = PluginRegistry(plugins_dir)
        assert len(reg.errors) == 1
        shutil.rmtree(plugins_dir / "aaa-broken")
        reg.reload()
        assert reg.errors == []
        assert reg.provider("good") is not None
        assert set(reg.providers) == BUILTIN_IDS | {"good"}


# -- run-options wiring ------------------------------------------------------------
class TestRunOptions:
    """The runner carries settings as a ``plugin_config``/``plugin_states`` map.

    ``helpers.run_options()`` does not copy the flat ``plugin.<id>.<field>``
    keys, so the registry has to understand the nested map it is given.
    """

    def test_config_for_accepts_the_runner_plugin_config_map(self, plugins_dir):
        _write_plugin(
            plugins_dir, "mcp-tools",
            manifest=_manifest("mcp-tools", kind="tool_source"),
            entry=_tool_source_entry("mcp-tools"),
        )
        reg = PluginRegistry(plugins_dir)
        options = {
            "plugin_states": {"mcp-tools": True},
            "plugin_config": {"mcp-tools": {"url": "http://127.0.0.1:9999/mcp"}},
        }

        pairs = reg.enabled_tool_sources(options)

        assert [source.id for source, _config in pairs] == ["mcp-tools"]
        assert pairs[0][1] == {"url": "http://127.0.0.1:9999/mcp"}

    def test_flat_plugin_settings_still_win_over_the_nested_map(self, plugins_dir):
        _write_plugin(
            plugins_dir, "mcp-tools",
            manifest=_manifest("mcp-tools", kind="tool_source"),
            entry=_tool_source_entry("mcp-tools"),
        )
        reg = PluginRegistry(plugins_dir)
        settings = {
            "plugin.mcp-tools.url": "http://flat.test/mcp",
            "plugin_config": {"mcp-tools": {"url": "http://nested.test/mcp"}},
        }

        assert reg.config_for("mcp-tools", settings)["url"] == "http://flat.test/mcp"

    def test_enabled_workflows_honour_plugin_states(self, plugins_dir):
        _write_plugin(
            plugins_dir, "flow",
            manifest=_manifest("flow", kind="workflow"),
            entry=_workflow_entry("flow"),
        )
        reg = PluginRegistry(plugins_dir)

        assert [flow.id for flow in reg.enabled_workflows({"plugin_states": {"flow": True}})] == [
            "flow"
        ]
        assert reg.enabled_workflows({"plugin_states": {"flow": False}}) == []

    def test_workflow_config_accepts_the_runner_plugin_config_map(self, plugins_dir):
        _write_plugin(
            plugins_dir, "flow",
            manifest=_manifest("flow", kind="workflow"),
            entry=_configured_workflow_entry("flow"),
        )
        reg = PluginRegistry(plugins_dir)
        options = {"plugin_config": {"flow": {"prefix": "bot/"}}}

        assert reg.workflow_config("flow", options) == {"prefix": "bot/"}
