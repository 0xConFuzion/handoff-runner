"""Tests for the OpenCode PTY live-output path in RunManager._execute_process."""
from __future__ import annotations

from pathlib import Path

from handoff_runner.runner import RunManager, _clean_pty_line
from handoff_runner.store import Store


def _manager(tmp_path: Path) -> RunManager:
    manager = RunManager(Store(tmp_path / "app.db"), None)
    manager._run = {"id": 1}
    return manager


def test_opencode_pty_streams_output(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    item = {"id": 1, "filename": "x.md"}
    path = tmp_path / "x.md"
    path.write_text("x", encoding="utf-8")

    status, code, note = manager._execute_process(
        item,
        "printf 'one\\ntwo\\n'",
        tmp_path,
        10,
        path,
        engine="opencode",
        options={"opencode_live_output": "1", "sandbox_runs": False},
    )

    assert status == "success"
    assert code == 0
    texts = [entry["text"] for entry in manager.snapshot()["logs"]]
    assert "one" in texts
    assert "two" in texts


def test_opencode_pipe_path_unchanged_when_switch_off(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    item = {"id": 1, "filename": "x.md"}
    path = tmp_path / "x.md"
    path.write_text("x", encoding="utf-8")

    status, code, note = manager._execute_process(
        item,
        "printf 'one\\ntwo\\n'",
        tmp_path,
        10,
        path,
        engine="opencode",
        options={"opencode_live_output": "0", "sandbox_runs": False},
    )

    assert status == "success"
    assert code == 0
    texts = [entry["text"] for entry in manager.snapshot()["logs"]]
    assert "one" in texts
    assert "two" in texts


def test_clean_pty_line_collapses_carriage_returns() -> None:
    # Lines arrive with the trailing "\n" already consumed by the pump split.
    assert _clean_pty_line("hello\r") == "hello"
    assert _clean_pty_line("progress 40%\rprogress 100%") == "progress 100%"
    assert _clean_pty_line("plain") == "plain"
