"""Backup granularity for steps-mode runs.

``backup_before_run`` is the master switch. ``backup_per_substep`` chooses
whether a steps-mode handoff is snapshotted once before its first child or
before every child. Single-file runs always snapshot once.

Every test builds its own database, app-data, working, and backup directories
under pytest's temp directory; no project data is touched.
"""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from handoff_runner import config
from handoff_runner.plugin_api import BaseProvider, ProviderResult
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.runner import RunManager
from handoff_runner.store import Store

ROOT = Path(__file__).resolve().parents[1]

THREE_TASKS = """\
# Plan

- [ ] First task
  Details for the first task.
- [ ] Second task
  Details for the second task.
- [ ] Third task
  Details for the third task.
"""

SINGLE = "# Single handoff\n"


class RecordingProvider(BaseProvider):
    """Runs every leaf successfully and records what it was asked to run."""

    id = "backup-recording"
    name = "Backup recording provider"
    version = "1.0.0"
    description = "Records leaf execution for backup tests (test only)."
    config_schema = []

    def __init__(self) -> None:
        self.calls: list[tuple[str, int | None, str | None]] = []

    def label(self, options: dict) -> str:
        return "Backup recording provider"

    def run(
        self,
        ctx,
        *,
        system_prompt: str = "",
        capture=None,
        read_only: bool = False,
    ) -> ProviderResult:
        item = ctx.item
        self.calls.append(
            (item["filename"], item.get("step_index"), item.get("title"))
        )
        return ProviderResult("success", 0)


@pytest.fixture(scope="module")
def registry() -> PluginRegistry:
    registry = PluginRegistry(ROOT / "plugins")
    assert registry.errors == []
    return registry


def _wait_idle(manager: RunManager, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if manager.snapshot()["state"] == "idle":
            thread = manager._thread
            if thread is not None:
                thread.join(timeout=max(0.05, deadline - time.monotonic()))
            return
        time.sleep(0.01)
    raise AssertionError("run did not finish")


@pytest.fixture()
def env(tmp_path, registry, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    (work / "keep.txt").write_text("keep\n", encoding="utf-8")
    backups = tmp_path / "backups"
    provider = RecordingProvider()
    registry.providers[provider.id] = provider
    manager = RunManager(store, registry)
    try:
        yield SimpleNamespace(
            store=store,
            handoffs=handoffs,
            work=work,
            backups=backups,
            manager=manager,
            provider=provider,
            tmp=tmp_path,
        )
    finally:
        _wait_idle(manager)
        registry.providers.pop(provider.id, None)
        manager.shutdown()


def _options(
    env,
    *,
    backup: bool = True,
    per_substep: bool = False,
) -> dict:
    return {
        "engine": env.provider.id,
        "handoff_dir": str(env.handoffs),
        "workdir": str(env.work),
        "per_file_timeout": 10,
        "stop_on_failure": True,
        "backup_before_run": backup,
        "backup_per_substep": per_substep,
        "backups_dir": str(env.backups),
        "sandbox_runs": False,
        "tool_approval_mode": "auto_safe",
        "plugin.backup-recording.enabled": "1",
        "plugin_config": {
            "markdown-tasks": {
                "include_completed": "0",
            }
        },
    }


def _queue_file(env, name: str, content: str, *, mode: str) -> None:
    (env.handoffs / name).write_text(content, encoding="utf-8")
    env.store.sync_queue(env.handoffs)
    env.store.set_queue_mode(name, mode)


def _start(env, filenames, *, backup: bool = True, per_substep: bool = False):
    snapshot = env.manager.start(
        filenames,
        _options(env, backup=backup, per_substep=per_substep),
    )
    _wait_idle(env.manager)
    return snapshot


def _archive_names(env) -> list[str]:
    return sorted(path.name for path in env.backups.rglob("*.zip"))


def _items(env, run_id: int) -> tuple[dict, list[dict]]:
    persisted = env.store.get_run(run_id, include_logs=False)
    parent = next(item for item in persisted["items"] if item["parent_id"] is None)
    children = [
        item for item in persisted["items"] if item["parent_id"] is not None
    ]
    return parent, children


def test_per_substep_off_snapshots_once_before_the_parent(env):
    _queue_file(env, "plan.md", THREE_TASKS, mode="steps")

    snapshot = _start(env, ["plan.md"], per_substep=False)
    run_id = snapshot["run"]["id"]

    assert _archive_names(env) == ["01-plan.zip"]
    assert len(env.manager.snapshot()["run"]["backups"]) == 1
    # The one-shot backup is labelled with the parent file, not child one.
    assert env.provider.calls == [
        ("plan.md", 1, "First task"),
        ("plan.md", 2, "Second task"),
        ("plan.md", 3, "Third task"),
    ]
    parent, children = _items(env, run_id)
    assert parent["status"] == "success"
    assert [child["status"] for child in children] == ["success"] * 3


def test_per_substep_on_snapshots_before_every_child(env):
    _queue_file(env, "plan.md", THREE_TASKS, mode="steps")

    snapshot = _start(env, ["plan.md"], per_substep=True)
    run_id = snapshot["run"]["id"]

    assert _archive_names(env) == [
        "01-01-plan.zip",
        "01-02-plan.zip",
        "01-03-plan.zip",
    ]
    assert len(env.manager.snapshot()["run"]["backups"]) == 3
    parent, children = _items(env, run_id)
    assert parent["status"] == "success"
    assert [child["status"] for child in children] == ["success"] * 3


@pytest.mark.parametrize("per_substep", [False, True])
def test_master_switch_off_creates_no_backups(env, per_substep):
    _queue_file(env, "plan.md", THREE_TASKS, mode="steps")

    _start(env, ["plan.md"], backup=False, per_substep=per_substep)

    assert _archive_names(env) == []


def test_parent_backup_failure_skips_the_group(env, monkeypatch):
    import handoff_runner.runner as runner_module

    def fail_backup(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(runner_module, "create_backup", fail_backup)
    _queue_file(env, "plan.md", THREE_TASKS, mode="steps")

    snapshot = _start(env, ["plan.md"], per_substep=False)
    parent, children = _items(env, snapshot["run"]["id"])

    assert env.provider.calls == []
    assert [child["status"] for child in children] == ["skipped"] * 3
    assert all(
        child["note"] == "Backup failed; handoff was not run"
        for child in children
    )
    assert parent["status"] == "failed"
    assert parent["note"] == "Backup failed; handoff was not run"
    assert env.manager.snapshot()["run"]["status"] == "failed"


def test_child_backup_failure_skips_the_rest_of_the_group(env, monkeypatch):
    import handoff_runner.runner as runner_module

    def fail_backup(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(runner_module, "create_backup", fail_backup)
    _queue_file(env, "plan.md", THREE_TASKS, mode="steps")

    snapshot = _start(env, ["plan.md"], per_substep=True)
    parent, children = _items(env, snapshot["run"]["id"])

    assert env.provider.calls == []
    assert [child["status"] for child in children] == [
        "failed",
        "skipped",
        "skipped",
    ]
    assert children[0]["note"] == "Backup failed; handoff was not run"
    assert children[1]["note"] == "Skipped after failure"
    assert parent["status"] == "failed"
    assert parent["note"] == "1 of 3 steps failed"
    assert env.manager.snapshot()["run"]["status"] == "failed"


@pytest.mark.parametrize("per_substep", [False, True])
def test_single_file_still_snapshots_once(env, per_substep):
    _queue_file(env, "single.md", SINGLE, mode="single")

    snapshot = _start(env, ["single.md"], per_substep=per_substep)

    assert _archive_names(env) == ["01-single.zip"]
    assert len(env.manager.snapshot()["run"]["backups"]) == 1
    assert env.provider.calls == [("single.md", 0, None)]
