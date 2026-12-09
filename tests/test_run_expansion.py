"""Tests for expanding steps-mode handoffs into run-tree children at start.

A steps-mode queue row with two or more detected tasks becomes one parent run
item plus child steps. Zero or one task stays a single item. Expansion happens
before the worker starts, so the returned snapshot shows children still queued;
the worker then executes them under their parent.

Every test builds its own database and handoff directory under pytest's temp
directory; no project data is touched.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from handoff_runner import config
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.runner import RunManager, RunnerError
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


@pytest.fixture(scope="module")
def registry() -> PluginRegistry:
    registry = PluginRegistry(ROOT / "plugins")
    assert registry.errors == []
    return registry


def _wait_idle(manager: RunManager, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if manager.snapshot()["state"] == "idle":
            return
        time.sleep(0.01)
    raise AssertionError("run did not finish")


@pytest.fixture()
def env(tmp_path, registry, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    manager = RunManager(store, registry)
    try:
        yield SimpleNamespace(
            store=store,
            handoffs=handoffs,
            manager=manager,
            tmp=tmp_path,
        )
    finally:
        _wait_idle(manager)
        manager.shutdown()


def _options(env, *, include_completed: bool = False) -> dict:
    return {
        "engine": "preview",
        "handoff_dir": str(env.handoffs),
        "workdir": str(env.tmp),
        "command_template": "cat {file}",
        "per_file_timeout": 10,
        "stop_on_failure": True,
        "backup_before_run": False,
        "sandbox_runs": False,
        "tool_approval_mode": "auto_safe",
        "plugin_config": {
            "markdown-tasks": {
                "include_completed": "1" if include_completed else "0",
            }
        },
    }


def _queue_file(env, name: str, content: str, *, mode: str = "steps") -> None:
    (env.handoffs / name).write_text(content, encoding="utf-8")
    env.store.sync_queue(env.handoffs)
    if mode:
        env.store.set_queue_mode(name, mode)


def _start(env, filenames, **option_kwargs):
    snapshot = env.manager.start(filenames, _options(env, **option_kwargs))
    _wait_idle(env.manager)
    return snapshot


def _wait_run_finished(store: Store, run_id: str, timeout: float = 10.0) -> dict:
    """Return the persisted run once its row reaches a terminal status.

    ``_wait_idle`` only guarantees the in-memory manager is idle; the worker
    persists the final status a moment later, so reading the row straight
    away can still see ``running`` on a loaded CI runner.
    """
    terminal = ("success", "failed", "cancelled")
    deadline = time.monotonic() + timeout
    run = store.get_run(run_id)
    while time.monotonic() < deadline:
        run = store.get_run(run_id)
        if run["status"] in terminal:
            return run
        time.sleep(0.01)
    raise AssertionError(
        f"run {run_id} did not finish; status is {run['status']!r}"
    )


def _log_texts(manager: RunManager) -> list[str]:
    return [entry["text"] for entry in manager.snapshot()["logs"]]


def test_three_task_document_creates_parent_and_children(env):
    _queue_file(env, "plan.md", THREE_TASKS)

    snapshot = _start(env, ["plan.md"])
    run = snapshot["run"]

    assert run["total_items"] == 1
    assert run["total_steps"] == 3
    assert len(run["items"]) == 4

    parent, *children = run["items"]
    assert parent["filename"] == "plan.md"
    assert parent["parent_id"] is None
    assert parent["step_index"] == 0
    assert [child["parent_id"] for child in children] == [parent["id"]] * 3
    assert [child["step_index"] for child in children] == [1, 2, 3]
    assert [child["title"] for child in children] == [
        "First task",
        "Second task",
        "Third task",
    ]
    assert all(child["status"] == "queued" for child in children)
    assert all(child["started_at"] is None for child in children)
    assert all(child["exit_code"] is None for child in children)
    assert all(child["source_start"] is not None for child in children)
    assert all(child["source_end"] is not None for child in children)

    persisted = _wait_run_finished(env.store, run["id"])
    assert persisted["total_items"] == 1
    assert persisted["total_steps"] == 3
    assert [(item["step_index"], item["title"]) for item in persisted["items"]] == [
        (0, None),
        (1, "First task"),
        (2, "Second task"),
        (3, "Third task"),
    ]
    # Children ran under the parent and finished successfully.
    assert persisted["items"][0]["status"] == "success"
    assert all(item["status"] == "success" for item in persisted["items"][1:])
    assert all(item["started_at"] is not None for item in persisted["items"][1:])

    assert "Split plan.md into 3 steps." in _log_texts(env.manager)


def test_one_task_document_stays_single(env):
    _queue_file(
        env,
        "one.md",
        "# Plan\n\n- [ ] Only task\n  Just one.\n",
    )

    snapshot = _start(env, ["one.md"])
    run = snapshot["run"]

    assert run["total_items"] == 1
    assert run["total_steps"] == 1
    assert len(run["items"]) == 1
    assert run["items"][0]["parent_id"] is None
    assert run["items"][0]["step_index"] == 0

    persisted = env.store.get_run(run["id"])
    assert persisted["total_items"] == 1
    assert persisted["total_steps"] == 1
    assert len(persisted["items"]) == 1
    assert (
        "one.md: only one task detected; running as a single step."
        in _log_texts(env.manager)
    )


def test_single_mode_document_is_unchanged(env):
    _queue_file(env, "single.md", THREE_TASKS, mode="single")

    snapshot = _start(env, ["single.md"])
    run = snapshot["run"]

    assert run["total_items"] == 1
    assert run["total_steps"] == 1
    assert len(run["items"]) == 1
    assert run["items"][0]["parent_id"] is None
    assert run["items"][0]["step_index"] == 0

    texts = _log_texts(env.manager)
    assert not any(text.startswith("Split single.md") for text in texts)
    assert not any("only one task detected" in text for text in texts)


def test_malformed_steps_file_fails_that_item_and_runs_the_rest(env):
    _queue_file(env, "empty.md", "")
    _queue_file(env, "plan.md", THREE_TASKS)

    snapshot = _start(env, ["empty.md", "plan.md"])
    run = snapshot["run"]

    assert run["total_items"] == 2
    # One failed single item plus three executed steps.
    assert run["total_steps"] == 4

    persisted = _wait_run_finished(env.store, run["id"])
    assert persisted["status"] == "failed"
    bad = next(item for item in persisted["items"] if item["filename"] == "empty.md")
    assert bad["parent_id"] is None
    assert bad["status"] == "failed"
    assert "Could not split into steps" in bad["note"]
    assert not any(item["parent_id"] == bad["id"] for item in persisted["items"])

    good_children = [
        item
        for item in persisted["items"]
        if item["filename"] == "plan.md" and item["parent_id"] is not None
    ]
    assert [item["status"] for item in good_children] == ["success"] * 3

    texts = _log_texts(env.manager)
    assert any("empty.md: Could not split into steps" in text for text in texts)


def test_all_malformed_steps_files_still_abort(env):
    _queue_file(env, "empty.md", "")
    _queue_file(env, "blank.md", "   \n  ")

    with pytest.raises(RunnerError, match="Could not split") as caught:
        env.manager.start(["empty.md", "blank.md"], _options(env))

    assert "The run was not started" in str(caught.value)
    assert env.store.list_runs() == []
    assert env.manager.snapshot()["run"] is None
    assert env.manager.snapshot()["state"] == "idle"


def test_container_run_refuses_when_sandbox_cannot_be_built(env, monkeypatch):
    from handoff_runner import sandbox

    _queue_file(env, "single.md", "# Single\n", mode="single")
    monkeypatch.setattr(sandbox, "in_container", lambda: True)
    monkeypatch.setattr(
        sandbox, "_BWRAP", {"checked": True, "binary": "", "usable": False}
    )
    options = _options(env)
    options["engine"] = "cli"
    options["command_template"] = "true"
    options["sandbox_runs"] = True

    snapshot = env.manager.start(["single.md"], options)
    _wait_idle(env.manager)

    texts = _log_texts(env.manager)
    assert any(
        "Sandbox was requested but could not be built" in text for text in texts
    )
    persisted = _wait_run_finished(env.store, snapshot["run"]["id"])
    assert persisted["status"] == "failed"
    assert persisted["items"][0]["status"] == "failed"
    assert "Sandbox unavailable" in persisted["items"][0]["note"]


def test_container_run_confines_commands_when_bwrap_available(env, monkeypatch):
    from handoff_runner import sandbox

    binary = shutil.which("bwrap")
    if not binary:
        pytest.skip("bubblewrap is not installed")
    _queue_file(env, "single.md", "# Single\n", mode="single")
    monkeypatch.setattr(sandbox, "in_container", lambda: True)
    monkeypatch.setattr(
        sandbox, "_BWRAP", {"checked": True, "binary": binary, "usable": True}
    )
    options = _options(env)
    options["engine"] = "cli"
    options["command_template"] = "printf sandboxed > marker.txt"
    options["sandbox_runs"] = True

    snapshot = env.manager.start(["single.md"], options)
    _wait_idle(env.manager)

    # The container is NOT the boundary: the per-command wrap still applies.
    texts = _log_texts(env.manager)
    assert any("Filesystem sandbox active" in text for text in texts)
    assert not any("container is the filesystem boundary" in text for text in texts)
    persisted = _wait_run_finished(env.store, snapshot["run"]["id"])
    assert persisted["status"] == "success"
    assert persisted["items"][0]["status"] == "success"
    # The command ran inside the wrapped sandbox and wrote its workdir.
    assert (env.tmp / "marker.txt").read_text(encoding="utf-8") == "sandboxed"


def test_completed_tasks_are_skipped_by_default(env):
    _queue_file(
        env,
        "done.md",
        "# Plan\n\n- [ ] Open task\n- [x] Finished task\n",
    )

    snapshot = _start(env, ["done.md"])
    run = snapshot["run"]

    # Only one runnable task remains, so it stays a single step.
    assert run["total_steps"] == 1
    assert len(run["items"]) == 1
    assert (
        "done.md: only one task detected; running as a single step."
        in _log_texts(env.manager)
    )


def test_include_completed_keeps_completed_tasks(env):
    _queue_file(
        env,
        "done.md",
        "# Plan\n\n- [ ] Open task\n- [x] Finished task\n",
    )

    snapshot = _start(env, ["done.md"], include_completed=True)
    run = snapshot["run"]

    assert run["total_items"] == 1
    assert run["total_steps"] == 2
    titles = [item["title"] for item in run["items"][1:]]
    assert titles == ["Open task", "Finished task"]


def test_children_are_ordered_after_their_parent(env):
    _queue_file(env, "a.md", THREE_TASKS)
    _queue_file(env, "b.md", THREE_TASKS, mode="single")

    snapshot = _start(env, ["a.md", "b.md"])
    run = snapshot["run"]

    sequence = [(item["filename"], item["step_index"]) for item in run["items"]]
    assert sequence == [
        ("a.md", 0),
        ("a.md", 1),
        ("a.md", 2),
        ("a.md", 3),
        ("b.md", 0),
    ]
    assert run["total_items"] == 2
    assert run["total_steps"] == 4

    persisted = env.store.get_run(run["id"])
    assert [
        (item["filename"], item["step_index"]) for item in persisted["items"]
    ] == sequence
