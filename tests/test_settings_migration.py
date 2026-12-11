"""Unit tests for the one-way settings migration.

Before the first-class opencode provider existed, installs ran OpenCode
through the generic CLI engine (``engine=cli`` with the OpenCode command
template). On upgrade, such settings are promoted to ``engine=opencode``
with the plan-then-code workflow enabled, and a ``settings_version`` stamp
ensures the migration runs exactly once.

A later step (v2 -> v3) moves a working directory the operator never
changed to ``HANDOFF_WORKDIR`` when the deployment sets one - the Docker
compose files point it at the bind-mounted project folder.

The policy is a pure function (``config.migrate_settings``) and the store
exposes a small persistence helper (``Store.migrate_settings``). Both
levels are covered here, in temp directories only.
"""
from __future__ import annotations

import pytest

from handoff_runner import config
from handoff_runner.config import OPENCODE_CLI_TEMPLATE, SETTINGS_VERSION, migrate_settings
from handoff_runner.store import Store
from handoff_runner.web.settings_schema import ALLOWED_SETTINGS, BOOLEAN_SETTINGS

CLAUDE_TEMPLATE = "claude -p {content}"
CODEX_TEMPLATE = "codex exec {content}"


def _legacy_opencode(**overrides: str) -> dict[str, str]:
    """A settings table as a pre-upgrade install stored it."""
    values = {
        "handoff_dir": "/tmp/handoffs",
        "workdir": "/tmp/app",
        "engine": "cli",
        "command_template": OPENCODE_CLI_TEMPLATE,
        "opencode_binary": "opencode",
        "opencode_model": "",
        "opencode_agent": "",
        "opencode_plan_agent": "plan",
        "opencode_auto": "1",
        "opencode_attach_file": "0",
        "per_file_timeout": "1800",
        "stop_on_failure": "1",
        "backup_before_run": "1",
        "sandbox_runs": "1",
        "plan_then_code": "0",
    }
    values.update(overrides)
    return values


def _merged(values: dict[str, str], changes: dict[str, str]) -> dict[str, str]:
    merged = dict(values)
    merged.update(changes)
    return merged


class TestMigrationPolicy:
    def test_legacy_opencode_cli_is_promoted(self):
        values = _legacy_opencode()
        changes = migrate_settings(values)
        assert changes == {
            "engine": "opencode",
            "plan_then_code": "1",
            "settings_version": str(SETTINGS_VERSION),
        }
        merged = _merged(values, changes)
        assert merged["engine"] == "opencode"
        assert merged["plan_then_code"] == "1"

    def test_legacy_without_plan_then_code_key_is_still_enabled(self):
        values = _legacy_opencode()
        values.pop("plan_then_code")
        assert migrate_settings(values)["plan_then_code"] == "1"

    @pytest.mark.parametrize(
        "template",
        [f" {OPENCODE_CLI_TEMPLATE}", f"{OPENCODE_CLI_TEMPLATE}\n"],
    )
    def test_template_with_surrounding_whitespace_matches(self, template):
        values = _legacy_opencode(command_template=template)
        assert migrate_settings(values)["engine"] == "opencode"

    @pytest.mark.parametrize(
        "template",
        [
            CLAUDE_TEMPLATE,
            CODEX_TEMPLATE,
            f"{OPENCODE_CLI_TEMPLATE} --extra",
            "OpenCode run --auto {content}",
        ],
    )
    def test_other_cli_templates_are_not_touched(self, template):
        values = _legacy_opencode(command_template=template)
        assert migrate_settings(values) == {}

    def test_custom_cli_template_is_not_touched(self):
        values = _legacy_opencode(command_template="my-tool --do {content}")
        assert migrate_settings(values) == {}

    @pytest.mark.parametrize("engine", ["preview", "local", "api", "opencode"])
    def test_non_cli_engines_are_not_touched(self, engine):
        values = _legacy_opencode(engine=engine)
        assert migrate_settings(values) == {}

    def test_missing_template_is_not_touched(self):
        values = _legacy_opencode()
        values.pop("command_template")
        assert migrate_settings(values) == {}

    def test_empty_settings_are_not_touched(self):
        assert migrate_settings({}) == {}

    def test_already_migrated_is_not_reapplied(self):
        values = _merged(
            _legacy_opencode(),
            {"settings_version": str(SETTINGS_VERSION)},
        )
        # A user who later switched back to the CLI engine keeps their choice.
        values["engine"] = "cli"
        values["plan_then_code"] = "0"
        assert migrate_settings(values) == {}

    @pytest.mark.parametrize("version", ["garbage", "-3", "0.5"])
    def test_corrupt_version_is_treated_as_legacy(self, version):
        values = _legacy_opencode(settings_version=version)
        assert migrate_settings(values)["engine"] == "opencode"

    def test_future_version_is_not_downgraded(self):
        values = _legacy_opencode(settings_version=str(SETTINGS_VERSION + 1))
        assert migrate_settings(values) == {}


class TestStoreMigration:
    def test_store_persists_migration_changes(self, tmp_path):
        store = Store(tmp_path / "app.db")
        store.set_settings(_legacy_opencode())
        changes = store.migrate_settings(config.migrate_settings)
        assert changes == {
            "engine": "opencode",
            "plan_then_code": "1",
            "settings_version": str(SETTINGS_VERSION),
        }
        settings = store.get_settings()
        assert settings["engine"] == "opencode"
        assert settings["plan_then_code"] == "1"
        assert settings["settings_version"] == str(SETTINGS_VERSION)

    def test_store_migration_is_idempotent(self, tmp_path):
        store = Store(tmp_path / "app.db")
        store.set_settings(_legacy_opencode())
        store.migrate_settings(config.migrate_settings)
        before = store.get_settings()
        assert store.migrate_settings(config.migrate_settings) == {}
        assert store.get_settings() == before

    def test_noop_migration_leaves_settings_alone(self, tmp_path):
        store = Store(tmp_path / "app.db")
        values = _legacy_opencode(command_template=CLAUDE_TEMPLATE)
        store.set_settings(values)
        assert store.migrate_settings(config.migrate_settings) == {}
        assert store.get_settings() == values

    def test_upgrade_sequence_matches_app_startup(self, tmp_path, monkeypatch):
        # A legacy database with only the keys the old app ever wrote...
        store = Store(tmp_path / "app.db")
        store.set_settings(
            {
                "engine": "cli",
                "command_template": OPENCODE_CLI_TEMPLATE,
                "plan_then_code": "0",
            }
        )
        # ...opened with the current startup sequence.
        monkeypatch.setattr(config, "detect_clis", lambda: [])
        store.ensure_settings(config.default_settings())
        store.migrate_settings(config.migrate_settings)
        settings = store.get_settings()
        assert settings["engine"] == "opencode"
        assert settings["plan_then_code"] == "1"
        assert settings["settings_version"] == str(SETTINGS_VERSION)
        # Every current default key is present for future code paths.
        assert set(config.default_settings()) <= set(settings)


class TestFreshInstall:
    def test_fresh_install_without_clis_is_not_migrated(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "detect_clis", lambda: [])
        store = Store(tmp_path / "app.db")
        store.ensure_settings(config.default_settings())
        assert store.migrate_settings(config.migrate_settings) == {}
        assert store.get_settings()["engine"] == "cli"

    def test_fresh_install_with_opencode_is_not_migrated(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            config,
            "detect_clis",
            lambda: [
                {
                    "command": "opencode",
                    "label": "OpenCode",
                    "path": "/usr/bin/opencode",
                    "preset": OPENCODE_CLI_TEMPLATE,
                }
            ],
        )
        store = Store(tmp_path / "app.db")
        store.ensure_settings(config.default_settings())
        assert store.migrate_settings(config.migrate_settings) == {}
        assert store.get_settings()["engine"] == "opencode"
        # A fresh install keeps plan-then-code at its default (off).
        assert store.get_settings()["plan_then_code"] == "0"


class TestWorkdirDefault:
    """v2 -> v3: an untouched workdir follows HANDOFF_WORKDIR."""

    def test_env_sets_default_workdir(self, tmp_path, monkeypatch):
        monkeypatch.setenv(config.ENV_WORKDIR, str(tmp_path))
        assert config.default_settings()["workdir"] == str(tmp_path.resolve())

    def test_without_env_the_default_is_the_checkout_root(self, monkeypatch):
        monkeypatch.delenv(config.ENV_WORKDIR, raising=False)
        assert config.default_settings()["workdir"] == str(config.BASE_DIR)

    def test_relative_env_is_resolved_against_the_checkout(self, monkeypatch):
        monkeypatch.setenv(config.ENV_WORKDIR, "project")
        expected = str((config.BASE_DIR / "project").resolve())
        assert config.default_settings()["workdir"] == expected

    def test_unchanged_workdir_follows_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv(config.ENV_WORKDIR, str(tmp_path))
        changes = migrate_settings({"workdir": str(config.BASE_DIR)})
        assert changes["workdir"] == str(tmp_path.resolve())
        assert changes["settings_version"] == str(SETTINGS_VERSION)

    def test_chosen_workdir_is_kept(self, tmp_path, monkeypatch):
        monkeypatch.setenv(config.ENV_WORKDIR, str(tmp_path))
        assert migrate_settings({"workdir": "/srv/project"}) == {}

    def test_missing_target_is_skipped(self, tmp_path, monkeypatch):
        monkeypatch.setenv(config.ENV_WORKDIR, str(tmp_path / "missing"))
        assert migrate_settings({"workdir": str(config.BASE_DIR)}) == {}

    def test_no_env_leaves_the_default_alone(self, monkeypatch):
        monkeypatch.delenv(config.ENV_WORKDIR, raising=False)
        assert migrate_settings({"workdir": str(config.BASE_DIR)}) == {}

    def test_store_upgrade_moves_unchanged_workdir(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "detect_clis", lambda: [])
        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv(config.ENV_WORKDIR, str(project))
        store = Store(tmp_path / "app.db")
        store.set_settings({"workdir": str(config.BASE_DIR)})
        store.ensure_settings(config.default_settings())
        store.migrate_settings(config.migrate_settings)
        assert store.get_settings()["workdir"] == str(project.resolve())


def test_visibility_settings_are_known() -> None:
    assert "live_output_detail" in ALLOWED_SETTINGS
    assert "opencode_live_output" in ALLOWED_SETTINGS
    assert "opencode_live_output" in BOOLEAN_SETTINGS
    assert "live_output_detail" not in BOOLEAN_SETTINGS
