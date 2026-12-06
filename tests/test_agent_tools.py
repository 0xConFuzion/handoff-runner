"""Unit tests for tool schemas, path confinement, and the executor (Phase 2)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from handoff_runner.agent.chat import ToolCall
from handoff_runner.agent.tools import (
    MAX_LIST_ENTRIES,
    MAX_READ_BYTES,
    MAX_SEARCH_MATCHES,
    ParsedToolCall,
    ToolCallError,
    ToolExecutor,
    ToolValidationError,
    normalize_tool_name,
    validate_arguments,
    validate_tool_call,
)


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    root = tmp_path / "work"
    root.mkdir()
    return root


@pytest.fixture()
def handoff_dir(tmp_path: Path) -> Path:
    root = tmp_path / "handoffs"
    root.mkdir()
    return root


def executor(workdir: Path, handoff_dir: Path | None = None, **kwargs) -> ToolExecutor:
    options = {"sandbox_runs": False}
    options.update(kwargs.pop("options", {}))
    return ToolExecutor(workdir, handoff_dir, options=options, **kwargs)


def test_alias_normalisation() -> None:
    assert normalize_tool_name("Bash") == "run_command"
    assert normalize_tool_name("shell") == "run_command"
    assert normalize_tool_name("cat") == "read_file"
    assert normalize_tool_name("ls") == "list_dir"
    assert normalize_tool_name("grep") == "search_files"
    assert normalize_tool_name("apply_patch") == "edit_file"
    with pytest.raises(ToolValidationError):
        normalize_tool_name("teleport")


def test_validate_arguments_coerces_xml_strings() -> None:
    assert validate_arguments("read_file", {"path": "x", "start_line": "2"}) == {
        "path": "x",
        "start_line": 2,
    }
    assert validate_arguments("run_command", {"command": "true", "timeout": "9"}) == {
        "command": "true",
        "timeout": 9,
    }


@pytest.mark.parametrize(
    "arguments",
    [
        {"path": "x", "mode": "r"},
        {"path": 3},
        {"path": "a\x00b"},
        {"path": "a" * 5000},
        {},
    ],
)
def test_schema_validation_rejects_bad_arguments(arguments: dict) -> None:
    with pytest.raises(ToolValidationError):
        validate_arguments("read_file", arguments)


def test_schema_rejects_oversized_write_content() -> None:
    with pytest.raises(ToolValidationError):
        validate_arguments(
            "write_file", {"path": "x", "content": "a" * 1_000_001}
        )


def test_validate_tool_call_parses_json_string() -> None:
    parsed = validate_tool_call(
        ToolCall(id="c", name="read", arguments='{"path": "x"}')
    )
    assert isinstance(parsed, ParsedToolCall)
    assert parsed.name == "read_file"
    assert parsed.arguments == {"path": "x"}


def test_read_file_range(workdir: Path) -> None:
    (workdir / "notes.txt").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    tool = executor(workdir)
    result = tool.execute("read_file", {"path": "notes.txt", "start_line": 2, "end_line": 3})
    assert result.ok
    assert result.text == "two\nthree"


def test_read_file_truncates_at_cap(workdir: Path) -> None:
    (workdir / "big.txt").write_text("a" * (MAX_READ_BYTES + 100), encoding="utf-8")
    result = executor(workdir).execute("read_file", {"path": "big.txt"})
    assert result.ok
    assert "truncated at" in result.text
    assert result.metadata["truncated"] is True


def test_list_dir_cap(workdir: Path) -> None:
    for index in range(MAX_LIST_ENTRIES + 5):
        (workdir / f"f{index:04d}.txt").write_text("x", encoding="utf-8")
    result = executor(workdir).execute("list_dir", {"path": "."})
    assert result.ok
    assert result.metadata["truncated"] is True
    assert len(result.text.splitlines()) == MAX_LIST_ENTRIES + 1


def test_search_files_cap_and_skips_vcs(workdir: Path) -> None:
    for index in range(MAX_SEARCH_MATCHES + 5):
        (workdir / f"f{index:04d}.txt").write_text("needle\n", encoding="utf-8")
    (workdir / ".git").mkdir()
    (workdir / ".git" / "secret.txt").write_text("needle\n", encoding="utf-8")
    result = executor(workdir).execute("search_files", {"query": "needle"})
    assert result.ok
    assert result.metadata["truncated"] is True
    assert ".git" not in result.text


def test_search_files_glob(workdir: Path) -> None:
    (workdir / "a.py").write_text("needle\n", encoding="utf-8")
    (workdir / "a.txt").write_text("needle\n", encoding="utf-8")
    result = executor(workdir).execute("search_files", {"query": "needle", "glob": "*.py"})
    assert "a.py" in result.text
    assert "a.txt" not in result.text


def test_write_and_edit_are_atomic(workdir: Path) -> None:
    tool = executor(workdir)
    written = tool.execute("write_file", {"path": "src/app.py", "content": "old\n"})
    assert written.ok
    assert (workdir / "src" / "app.py").read_text(encoding="utf-8") == "old\n"
    assert not list((workdir / "src").glob(".app.py.*.tmp"))

    edited = tool.execute(
        "edit_file",
        {"path": "src/app.py", "old_text": "old", "new_text": "new"},
    )
    assert edited.ok
    assert (workdir / "src" / "app.py").read_text(encoding="utf-8") == "new\n"
    assert "diff" in edited.metadata
    assert not list((workdir / "src").glob(".app.py.*.tmp"))


def test_edit_requires_unique_old_text(workdir: Path) -> None:
    (workdir / "a.txt").write_text("x x", encoding="utf-8")
    tool = executor(workdir)
    result = tool.execute("edit_file", {"path": "a.txt", "old_text": "x", "new_text": "y"})
    assert not result.ok
    assert "appears 2 times" in result.text
    missing = tool.execute("edit_file", {"path": "a.txt", "old_text": "zzz", "new_text": "y"})
    assert not missing.ok
    assert "not found" in missing.text


def test_write_content_cap(workdir: Path) -> None:
    result = executor(workdir).execute(
        "write_file", {"path": "x", "content": "a" * 1_000_001}
    )
    assert not result.ok
    assert "too large" in result.text


def test_read_path_confinement(workdir: Path, handoff_dir: Path, tmp_path: Path) -> None:
    tool = executor(workdir, handoff_dir)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    assert not tool.execute("read_file", {"path": "../outside.txt"}).ok
    assert not tool.execute("read_file", {"path": str(outside)}).ok
    assert not tool.execute("read_file", {"path": "a\x00b"}).ok

    link = workdir / "link.txt"
    link.symlink_to(outside)
    assert not tool.execute("read_file", {"path": "link.txt"}).ok

    parent_link = workdir / "linked"
    parent_link.symlink_to(tmp_path, target_is_directory=True)
    assert not tool.execute("read_file", {"path": "linked/outside.txt"}).ok


def test_read_may_touch_handoff_directory(
    workdir: Path, handoff_dir: Path
) -> None:
    (handoff_dir / "task.md").write_text("handoff", encoding="utf-8")
    tool = executor(workdir, handoff_dir)
    result = tool.execute("read_file", {"path": "task.md"})
    assert result.ok
    assert result.text == "handoff"


def test_write_into_handoff_directory_is_rejected(workdir: Path) -> None:
    handoffs = workdir / "handoffs"
    handoffs.mkdir()
    tool = executor(workdir, handoffs)
    result = tool.execute(
        "write_file", {"path": "handoffs/x.md", "content": "x"}
    )
    assert not result.ok
    assert "read-only" in result.text


def test_read_only_denies_writes_but_allows_reads(workdir: Path) -> None:
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    tool = executor(workdir, read_only=True)
    assert tool.execute("read_file", {"path": "a.txt"}).ok
    denied = tool.execute("write_file", {"path": "b.txt", "content": "y"})
    assert not denied.ok
    assert "read-only" in denied.text
    denied_edit = tool.execute(
        "edit_file", {"path": "a.txt", "old_text": "x", "new_text": "y"}
    )
    assert not denied_edit.ok
    assert "read-only" in denied_edit.text


def test_run_command_success_and_output_capture(workdir: Path) -> None:
    calls = []

    def runner(**kwargs):
        calls.append(kwargs)
        kwargs["capture"].extend(["hello", "world"])
        return "success", 0, None

    tool = executor(workdir, process_runner=runner)
    result = tool.execute("run_command", {"command": "echo hi", "timeout": 7})
    assert result.ok
    assert result.text == "hello\nworld"
    assert result.exit_code == 0
    assert calls[0]["timeout"] == 7
    assert calls[0]["read_only"] is False
    assert calls[0]["workdir"] == workdir


def test_run_command_failure(workdir: Path) -> None:
    def runner(**kwargs):
        kwargs["capture"].extend(["boom"])
        return "failed", 2, "Exited with code 2"

    result = executor(workdir, process_runner=runner).execute(
        "run_command", {"command": "false"}
    )
    assert not result.ok
    assert "Exited with code 2" in result.text
    assert "boom" in result.text
    assert result.exit_code == 2


def test_run_command_timeout(workdir: Path) -> None:
    def runner(**kwargs):
        return "failed", 124, f"Timed out after {kwargs['timeout']}s"

    result = executor(workdir, process_runner=runner).execute(
        "run_command", {"command": "sleep 10", "timeout": 3}
    )
    assert not result.ok
    assert "Timed out" in result.text


def test_run_command_timeout_capped_by_deadline(workdir: Path) -> None:
    seen = {}

    def runner(**kwargs):
        seen["timeout"] = kwargs["timeout"]
        return "success", 0, None

    tool = executor(
        workdir,
        process_runner=runner,
        deadline=time.monotonic() + 5,
    )
    tool.execute("run_command", {"command": "true", "timeout": 600})
    assert 0 < seen["timeout"] <= 5


def test_run_command_stop(workdir: Path) -> None:
    import threading

    stop = threading.Event()

    def runner(**kwargs):
        stop.set()
        return "success", 0, None

    tool = executor(workdir, process_runner=runner, stop_event=stop)
    result = tool.execute("run_command", {"command": "true"})
    assert not result.ok
    assert result.cancelled
    assert result.text == "Stopped by user"


def test_run_command_output_cap(workdir: Path) -> None:
    def runner(**kwargs):
        kwargs["capture"].extend("x" * 500 for _ in range(10))
        return "success", 0, None

    tool = executor(workdir, process_runner=runner, output_limit=50)
    result = tool.execute("run_command", {"command": "true"})
    assert result.ok
    assert "truncated at 50 characters" in result.text


def test_run_command_read_only_passes_flag(workdir: Path) -> None:
    seen = {}

    def runner(**kwargs):
        seen["read_only"] = kwargs["read_only"]
        return "success", 0, None

    tool = executor(workdir, process_runner=runner, read_only=True)
    result = tool.execute("run_command", {"command": "cat a.txt"})
    assert result.ok
    assert seen["read_only"] is True


def test_default_process_runner_success_and_failure(workdir: Path) -> None:
    tool = executor(workdir)
    ok = tool.execute("run_command", {"command": "echo hi"})
    assert ok.ok
    assert "hi" in ok.text
    failed = tool.execute("run_command", {"command": "exit 3"})
    assert not failed.ok
    assert failed.exit_code == 3


def test_unknown_tool_is_not_executed(workdir: Path) -> None:
    result = executor(workdir).execute("teleport", {"path": "x"})
    assert not result.ok
    assert "Unknown tool" in result.text
    assert "read_file" in result.text


def test_execute_accepts_dict_and_parsed_call(workdir: Path) -> None:
    tool = executor(workdir)
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    dict_result = tool.execute(
        {"name": "read_file", "arguments": {"path": "a.txt"}}
    )
    assert dict_result.ok
    parsed = tool.validate(ToolCall("c", "read_file", '{"path":"a.txt"}'))
    assert tool.execute(parsed).ok
    assert tool.run_tool("read_file", {"path": "a.txt"}).ok


def test_execute_emits_start_and_result(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
    events = []
    executor = ToolExecutor(
        tmp_path,
        options={"live_output_detail": "normal", "sandbox_runs": False},
        on_tool_event=events.append,
    )
    result = executor.execute(
        ToolCall(id="c1", name="read_file", arguments=json.dumps({"path": "a.txt"}))
    )
    assert result.ok
    assert [e["kind"] for e in events] == ["tool_start", "tool_result"]
    assert events[0]["text"].startswith("→ read_file")
    assert events[1]["text"].startswith("← read · 2 lines")


def test_quiet_hides_read_only_tools(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x\n", encoding="utf-8")
    events = []
    executor = ToolExecutor(
        tmp_path,
        options={"live_output_detail": "quiet", "sandbox_runs": False},
        on_tool_event=events.append,
    )
    executor.execute(
        ToolCall(id="c1", name="read_file", arguments=json.dumps({"path": "a.txt"}))
    )
    assert events == []


def test_write_emits_single_start_and_result(tmp_path: Path) -> None:
    events = []
    executor = ToolExecutor(
        tmp_path,
        options={"live_output_detail": "normal", "sandbox_runs": False},
        on_tool_event=events.append,
    )
    executor.execute(
        ToolCall(
            id="c1",
            name="write_file",
            arguments=json.dumps({"path": "out.txt", "content": "hi"}),
        )
    )
    kinds = [e["kind"] for e in events]
    assert kinds == ["tool_start", "tool_result"]
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "hi"
