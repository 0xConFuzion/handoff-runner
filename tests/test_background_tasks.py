"""Unit tests for background-task persistence, detection, and supervision."""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from handoff_runner import config
from handoff_runner.runner import RunManager
from handoff_runner.store import Store, now_iso
from handoff_runner.tasks import (
    TaskError,
    find_descendants,
    find_token_processes,
    new_task_token,
)


class NullRegistry:
    def provider(self, engine: str):
        return None

    def enabled_workflows(self, options: dict) -> list:
        return []

    def workflow_config(self, workflow_id: str, options: dict) -> dict:
        return {}


def _manager(tmp_path: Path, monkeypatch) -> tuple[RunManager, Store, dict, Path, Path]:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    workdir = tmp_path / "work"
    workdir.mkdir()
    (handoffs / "single.md").write_text("# single\n", encoding="utf-8")
    manager = RunManager(store, NullRegistry())
    run_id, items = store.create_run(
        "test", str(workdir), ["single.md"], started_at=now_iso()
    )
    item = items[0]
    manager._run = {
        "id": run_id,
        "status": "running",
        "items": [item],
        "completed_items": 0,
        "completed_steps": 0,
    }
    item["status"] = "running"
    return manager, store, item, workdir, handoffs / "single.md"


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_store_task_round_trip_and_cascade(tmp_path: Path) -> None:
    store = Store(tmp_path / "app.db")
    run_id, _items = store.create_run("t", str(tmp_path), ["a.md"])
    task = store.create_task(
        {
            "id": "task-abc",
            "run_id": run_id,
            "item_id": None,
            "title": "demo",
            "command": "echo hi",
            "status": "running",
            "created_at": now_iso(),
        }
    )
    assert task["id"] == "task-abc"
    assert task["detached"] == 0

    store.update_task("task-abc", status="success", exit_code=0)
    assert store.get_task("task-abc")["status"] == "success"
    assert [row["id"] for row in store.list_tasks(run_id)] == ["task-abc"]
    assert store.get_run(run_id, include_logs=False)["tasks"][0]["id"] == "task-abc"

    store.update_task("task-abc", status="running")
    assert store.mark_stale_tasks() == 1
    assert store.get_task("task-abc")["status"] == "interrupted"

    store.delete_run(run_id)
    assert store.get_task("task-abc") is None


def test_task_migration_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "app.db"
    Store(path)
    Store(path)
    store = Store(path)
    run_id, _ = store.create_run("t", str(tmp_path), ["a.md"])
    store.create_task(
        {
            "id": "task-1",
            "run_id": run_id,
            "title": "x",
            "command": "x",
            "status": "running",
            "created_at": now_iso(),
        }
    )
    assert store.get_task("task-1") is not None


def test_token_detection_finds_a_detached_environment_child() -> None:
    token = new_task_token()
    env = {**os.environ, "HANDOFF_TASK_TOKEN": token}
    proc = subprocess.Popen(
        ["/bin/sh", "-c", "sleep 5"],
        env=env,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        found = find_token_processes(token)
        assert any(info.pid == proc.pid for info in found)
        assert find_descendants(proc.pid, token)
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=5)


def test_spawn_status_output_and_wait(tmp_path: Path, monkeypatch) -> None:
    manager, _store, item, workdir, file_path = _manager(tmp_path, monkeypatch)
    try:
        task = manager.spawn_background_task(
            item,
            "echo task-line; sleep 0.2",
            title="demo task",
            options={"sandbox_runs": False},
            workdir=workdir,
            file_path=file_path,
            engine="cli",
        )
        assert task["status"] == "running"
        finished = manager.wait_background_task(task["id"], timeout=5)
        assert finished["status"] == "success"
        output = manager.background_task_output(task["id"])
        assert "task-line" in output["text"]
    finally:
        manager.shutdown()


def test_cancel_stops_a_long_task(tmp_path: Path, monkeypatch) -> None:
    manager, _store, item, workdir, file_path = _manager(tmp_path, monkeypatch)
    try:
        task = manager.spawn_background_task(
            item,
            "sleep 30",
            title="long task",
            options={"sandbox_runs": False},
            workdir=workdir,
            file_path=file_path,
            engine="cli",
        )
        result = manager.stop_background_task(task["id"])
        assert result["status"] == "cancelled"
    finally:
        manager.shutdown()


def test_detached_task_is_not_required(tmp_path: Path, monkeypatch) -> None:
    manager, _store, item, workdir, file_path = _manager(tmp_path, monkeypatch)
    try:
        task = manager.spawn_background_task(
            item,
            "sleep 30",
            title="detached",
            detached=True,
            options={"sandbox_runs": False},
            workdir=workdir,
            file_path=file_path,
            engine="cli",
        )
        run_id = manager._run["id"]
        assert manager.tasks.has_required(run_id, item["id"]) is False
        assert manager.stop_background_task(task["id"])["status"] == "cancelled"
    finally:
        manager.shutdown()


def test_stop_background_task_rejects_foreign_task(
    tmp_path: Path, monkeypatch
) -> None:
    manager, store, _item, _workdir, _file = _manager(tmp_path, monkeypatch)
    try:
        other_run, _ = store.create_run("other", str(tmp_path), ["b.md"])
        store.create_task(
            {
                "id": "task-foreign",
                "run_id": other_run,
                "title": "foreign",
                "command": "sleep 30",
                "status": "running",
                "created_at": now_iso(),
            }
        )
        with pytest.raises(TaskError):
            manager.stop_background_task("task-foreign")
    finally:
        manager.shutdown()


def test_execute_process_waits_for_detached_child(
    tmp_path: Path, monkeypatch
) -> None:
    manager, _store, item, workdir, file_path = _manager(tmp_path, monkeypatch)
    release = workdir / "release"
    command = (
        "setsid sh -c 'while [ ! -f \"$0\" ]; do sleep 0.1; done' "
        f"'{release}' >/dev/null 2>&1 & echo parent-finished"
    )
    result: list[tuple[str, int | None, str | None]] = []

    def run() -> None:
        result.append(
            manager._execute_process(
                item,
                command,
                workdir,
                20,
                file_path,
                engine="cli",
                options={"sandbox_runs": False},
            )
        )

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert _wait_until(
            lambda: any("Agent finished" in entry["text"] for entry in manager._logs),
            timeout=8,
        ), "the runner did not observe the detached child"
        assert thread.is_alive(), "the step finished while its child was active"
        assert item["status"] == "waiting_on_tasks"
        release.write_text("go", encoding="utf-8")
        thread.join(timeout=10)
        assert not thread.is_alive()
        assert result and result[0][0] == "success"
        assert item["status"] == "running"
    finally:
        if thread.is_alive():
            release.write_text("go", encoding="utf-8")
            thread.join(timeout=5)
        manager.shutdown()


def test_execute_process_times_out_waiting_for_child(
    tmp_path: Path, monkeypatch
) -> None:
    manager, _store, item, workdir, file_path = _manager(tmp_path, monkeypatch)
    command = "setsid sh -c 'sleep 30' >/dev/null 2>&1 & echo parent-finished"
    started = time.monotonic()
    try:
        status, _code, note = manager._execute_process(
            item,
            command,
            workdir,
            1,
            file_path,
            engine="cli",
            options={"sandbox_runs": False},
        )
        assert status == "failed"
        assert note and "Timed out" in note
        assert time.monotonic() - started < 15
    finally:
        manager.shutdown()
