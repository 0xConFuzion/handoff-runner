"""Execution tests for parent/child run trees.

Children of a steps-mode handoff execute one leaf at a time under their parent.
The parent itself is a container whose status aggregates its children. These
tests use a fake provider so ordering, failure, cancellation, and the single
active-leaf invariant are observable without spawning processes.

Every test builds its own database and app-data directory under pytest's temp
directory; no project data is touched.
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

TWO_TASKS = """\
# Other plan

- [ ] Alpha task
  Details for the alpha task.
- [ ] Beta task
  Details for the beta task.
"""


class RecordingProvider(BaseProvider):
    """Records execution order and the number of running leaves it sees."""

    id = "recording"
    name = "Recording provider"
    version = "1.0.0"
    description = "Records run-tree execution order (test only)."
    config_schema = []

    def __init__(self) -> None:
        self.calls: list[tuple[str, int | None, str | None]] = []
        self.running_leaf_counts: list[int] = []
        self.outcomes: dict[str, str] = {}
        self.on_run = None
        self.manager: RunManager | None = None

    def label(self, options: dict) -> str:
        return "Recording provider"

    def run(
        self,
        ctx,
        *,
        system_prompt: str = "",
        capture=None,
        read_only: bool = False,
    ) -> ProviderResult:
        item = ctx.item
        run = self.manager._run if self.manager is not None else {}
        items = run.get("items", [])
        container_ids = {
            entry["parent_id"]
            for entry in items
            if entry.get("parent_id") is not None
        }
        running_leaves = sum(
            1
            for entry in items
            if entry["status"] == "running" and entry["id"] not in container_ids
        )
        self.running_leaf_counts.append(running_leaves)

        key = item.get("title") or item["filename"]
        self.calls.append(
            (item["filename"], item.get("step_index"), item.get("title"))
        )
        if self.on_run is not None:
            self.on_run(self, item)

        outcome = self.outcomes.get(key, "success")
        exit_code = 0 if outcome == "success" else 1
        note = None if outcome == "success" else f"{key} failed"
        return ProviderResult(outcome, exit_code, note)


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
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    provider = RecordingProvider()
    registry.providers[provider.id] = provider
    manager = RunManager(store, registry)
    provider.manager = manager
    try:
        yield SimpleNamespace(
            store=store,
            handoffs=handoffs,
            manager=manager,
            provider=provider,
            tmp=tmp_path,
        )
    finally:
        _wait_idle(manager)
        registry.providers.pop(provider.id, None)
        manager.shutdown()


def _options(env, *, stop_on_failure: bool = True) -> dict:
    return {
        "engine": env.provider.id,
        "handoff_dir": str(env.handoffs),
        "workdir": str(env.tmp),
        "per_file_timeout": 10,
        "stop_on_failure": stop_on_failure,
        "backup_before_run": False,
        "sandbox_runs": False,
        "tool_approval_mode": "auto_safe",
        "plugin.recording.enabled": "1",
        "plugin_config": {
            "markdown-tasks": {
                "include_completed": "0",
            }
        },
    }


def _queue_file(env, name: str, content: str, *, mode: str = "steps") -> None:
    (env.handoffs / name).write_text(content, encoding="utf-8")
    env.store.sync_queue(env.handoffs)
    if mode:
        env.store.set_queue_mode(name, mode)


def _start(env, filenames, *, stop_on_failure: bool = True):
    snapshot = env.manager.start(
        filenames, _options(env, stop_on_failure=stop_on_failure)
    )
    _wait_idle(env.manager)
    return snapshot


def _items(env, run_id: int) -> tuple[dict, list[dict]]:
    persisted = env.store.get_run(run_id, include_logs=False)
    parent = next(item for item in persisted["items"] if item["parent_id"] is None)
    children = [
        item for item in persisted["items"] if item["parent_id"] is not None
    ]
    return parent, children


def test_children_run_in_order_once_and_parent_succeeds(env):
    _queue_file(env, "plan.md", THREE_TASKS)

    snapshot = _start(env, ["plan.md"])
    run_id = snapshot["run"]["id"]
    parent, children = _items(env, run_id)

    assert env.provider.calls == [
        ("plan.md", 1, "First task"),
        ("plan.md", 2, "Second task"),
        ("plan.md", 3, "Third task"),
    ]
    assert [child["status"] for child in children] == ["success"] * 3
    assert [child["step_index"] for child in children] == [1, 2, 3]
    assert parent["status"] == "success"
    assert parent["note"] == "3 steps completed"
    assert parent["finished_at"] is not None

    persisted = env.store.get_run(run_id, include_logs=False)
    assert persisted["status"] == "success"
    assert persisted["completed_items"] == 1
    assert persisted["completed_steps"] == 3


def test_one_active_leaf_invariant(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    _queue_file(env, "single.md", "# Single\n", mode="single")

    _start(env, ["plan.md", "single.md"])

    assert env.provider.running_leaf_counts
    assert set(env.provider.running_leaf_counts) == {1}
    assert len(env.provider.running_leaf_counts) == 4


def test_child_failure_fails_parent_and_skips_later_siblings(env):
    env.provider.outcomes = {"Second task": "failed"}
    _queue_file(env, "plan.md", THREE_TASKS)

    snapshot = _start(env, ["plan.md"])
    parent, children = _items(env, snapshot["run"]["id"])

    assert [child["status"] for child in children] == [
        "success",
        "failed",
        "skipped",
    ]
    assert children[1]["note"] == "Second task failed"
    assert children[2]["note"] == "Skipped after failure"
    assert parent["status"] == "failed"
    assert parent["note"] == "1 of 3 steps failed"
    assert env.provider.calls == [
        ("plan.md", 1, "First task"),
        ("plan.md", 2, "Second task"),
    ]

    persisted = env.store.get_run(snapshot["run"]["id"], include_logs=False)
    assert persisted["status"] == "failed"
    assert persisted["completed_items"] == 1
    assert persisted["completed_steps"] == 3


def test_stop_on_failure_false_continues_with_next_parent(env):
    env.provider.outcomes = {"Second task": "failed"}
    _queue_file(env, "a.md", THREE_TASKS)
    _queue_file(env, "b.md", TWO_TASKS)

    snapshot = _start(env, ["a.md", "b.md"], stop_on_failure=False)
    persisted = env.store.get_run(snapshot["run"]["id"], include_logs=False)
    parents = [item for item in persisted["items"] if item["parent_id"] is None]
    by_name = {item["filename"]: item for item in parents}

    assert by_name["a.md"]["status"] == "failed"
    assert by_name["b.md"]["status"] == "success"
    assert by_name["b.md"]["note"] == "2 steps completed"
    assert env.provider.calls == [
        ("a.md", 1, "First task"),
        ("a.md", 2, "Second task"),
        ("b.md", 1, "Alpha task"),
        ("b.md", 2, "Beta task"),
    ]

    assert persisted["status"] == "failed"
    assert persisted["completed_items"] == 2
    assert persisted["completed_steps"] == 5


def test_stop_during_second_child_cancels_and_skips_rest(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    _queue_file(env, "later.md", "# Later\n", mode="single")

    def stop_after_second_child(provider, item):
        if item.get("step_index") == 2:
            provider.manager.stop()

    env.provider.manager = env.manager
    env.provider.on_run = stop_after_second_child

    snapshot = _start(env, ["plan.md", "later.md"])
    run_id = snapshot["run"]["id"]
    persisted = env.store.get_run(run_id, include_logs=False)
    parent, children = _items(env, run_id)
    later = next(
        item
        for item in persisted["items"]
        if item["filename"] == "later.md"
    )

    assert [child["status"] for child in children] == [
        "success",
        "cancelled",
        "skipped",
    ]
    assert children[1]["note"] == "Stopped by user"
    assert children[2]["note"] == "Run cancelled"
    assert parent["status"] == "cancelled"
    assert parent["note"] == "Stopped by user"
    assert later["status"] == "skipped"
    assert later["note"] == "Run cancelled"

    assert persisted["status"] == "cancelled"
    assert persisted["completed_items"] == 2
    assert persisted["completed_steps"] == 4


def test_single_file_runs_keep_previous_statuses_and_notes(env):
    env.provider.outcomes = {"a.md": "failed"}
    _queue_file(env, "a.md", "# A\n", mode="single")
    _queue_file(env, "b.md", "# B\n", mode="single")

    snapshot = _start(env, ["a.md", "b.md"], stop_on_failure=False)
    persisted = env.store.get_run(snapshot["run"]["id"], include_logs=False)
    by_name = {item["filename"]: item for item in persisted["items"]}

    assert env.provider.calls == [
        ("a.md", 0, None),
        ("b.md", 0, None),
    ]
    assert by_name["a.md"]["status"] == "failed"
    assert by_name["a.md"]["note"] == "a.md failed"
    assert by_name["b.md"]["status"] == "success"
    assert by_name["b.md"]["note"] is None

    assert persisted["status"] == "failed"
    assert persisted["completed_items"] == 2
    assert persisted["completed_steps"] == 2
