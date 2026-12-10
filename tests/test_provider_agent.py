"""Tests for the local provider <-> agent-loop wiring and approval broker."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from handoff_runner import config
from handoff_runner.agent.tools import ParsedToolCall
from handoff_runner.plugin_api import ProviderContext
from handoff_runner.providers.local_api import LocalApiProvider
from handoff_runner.runner import RunManager
from handoff_runner.store import Store

from tests.agent_mock_server import MockOpenAIServer, delta, fragment


def _write_turn(path: str, content: str) -> list[dict]:
    return [
        delta(
            tool_calls=[
                fragment(
                    0,
                    call_id="call_1",
                    name="write_file",
                    arguments=json.dumps({"path": path, "content": content}),
                )
            ],
            finish_reason="tool_calls",
        )
    ]


def _final_turn(text: str) -> list[dict]:
    return [delta(content=text)]


def _read_turn(path: str) -> list[dict]:
    return [
        delta(
            tool_calls=[
                fragment(
                    0,
                    call_id="call_1",
                    name="read_file",
                    arguments=json.dumps({"path": path}),
                )
            ],
            finish_reason="tool_calls",
        )
    ]


def _context(
    server: MockOpenAIServer,
    workdir: Path,
    handoff: Path,
    *,
    read_only: bool = False,
    mode: str = "never",
    deadline: float | None = None,
    approvals: list[str] | None = None,
    events: list[dict] | None = None,
    logs: list[tuple[str, str]] | None = None,
) -> ProviderContext:
    approvals = approvals if approvals is not None else []
    events = events if events is not None else []

    def request_approval(call: ParsedToolCall) -> str:
        approvals.append(call.name)
        return "allow"

    def log(text: str, stream: str = "stdout") -> None:
        if logs is not None:
            logs.append((text, stream))

    return ProviderContext(
        run_id=1,
        item={"id": 1, "filename": handoff.name},
        path=handoff,
        workdir=workdir,
        options={
            "api_base_url": server.base_url,
            "api_model": "test-model",
            "sandbox_runs": False,
            "local_max_steps": 5,
            "tool_approval_mode": mode,
            "per_file_timeout": 30,
        },
        stop_event=threading.Event(),
        llama=None,
        log=log,
        process_runner=lambda *_args, **_kwargs: ("success", 0, None),
        max_steps=5,
        deadline=deadline,
        read_only=read_only,
        request_approval=request_approval,
        emit_tool_event=events.append,
    )


@pytest.fixture()
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    workdir = tmp_path / "work"
    handoff_dir = tmp_path / "handoffs"
    workdir.mkdir()
    handoff_dir.mkdir()
    handoff = handoff_dir / "task.md"
    handoff.write_text("# Create out.txt\n", encoding="utf-8")
    return workdir, handoff


def test_default_settings_include_agent_loop_keys() -> None:
    settings = config.default_settings()
    assert settings["local_max_steps"] == "25"
    assert settings["tool_approval_mode"] == "auto_safe"
    assert settings["live_output_detail"] == "normal"
    assert settings["opencode_live_output"] == "0"
    # Back up before every sub-step so a failed step can be rolled back
    # without replaying the whole handoff.
    assert settings["backup_per_substep"] == "1"


def test_local_api_provider_writes_through_tools(workspace) -> None:
    workdir, handoff = workspace
    with MockOpenAIServer(
        [_write_turn("out.txt", "hello"), _final_turn("Created out.txt.")],
        mode="sse",
    ) as server:
        events: list[dict] = []
        ctx = _context(server, workdir, handoff, events=events)
        result = LocalApiProvider().run(ctx)

    assert result.status == "success"
    assert (workdir / "out.txt").read_text(encoding="utf-8") == "hello"
    assert any(event["kind"] == "tool_start" for event in events)
    assert any(event["kind"] == "tool_result" for event in events)


def test_read_only_pass_denies_writes(workspace) -> None:
    workdir, handoff = workspace
    with MockOpenAIServer(
        [
            _write_turn("out.txt", "hello"),
            _write_turn("out.txt", "hello"),
            _write_turn("out.txt", "hello"),
            _final_turn("I cannot write in read-only mode."),
        ],
        mode="sse",
    ) as server:
        ctx = _context(server, workdir, handoff, read_only=True)
        result = LocalApiProvider().run(ctx)

    assert not (workdir / "out.txt").exists()
    assert result.status == "failed"
    assert "unknown tools" in (result.note or "")


def test_read_only_read_emits_tool_events(workspace) -> None:
    workdir, handoff = workspace
    with MockOpenAIServer(
        [
            _read_turn("task.md"),
            _final_turn("Read the handoff."),
        ],
        mode="sse",
    ) as server:
        events: list[dict] = []
        ctx = _context(server, workdir, handoff, read_only=True, events=events)
        result = LocalApiProvider().run(ctx)

    assert result.status == "success"
    starts = [
        event
        for event in events
        if event["kind"] == "tool_start" and event.get("name") == "read_file"
    ]
    results = [
        event
        for event in events
        if event["kind"] == "tool_result" and event.get("name") == "read_file"
    ]
    assert starts and results


def test_auto_safe_approval_asks_for_run_command_even_when_read_only(workspace) -> None:
    workdir, handoff = workspace
    approvals: list[str] = []
    with MockOpenAIServer(
        [
            [
                delta(
                    tool_calls=[
                        fragment(
                            0,
                            call_id="call_1",
                            name="run_command",
                            arguments=json.dumps({"command": "ls"}),
                        )
                    ],
                    finish_reason="tool_calls",
                )
            ],
            _final_turn("Done."),
        ],
        mode="sse",
    ) as server:
        ctx = _context(
            server,
            workdir,
            handoff,
            read_only=True,
            mode="auto_safe",
            approvals=approvals,
        )
        result = LocalApiProvider().run(ctx)

    assert result.status == "success"
    assert approvals == ["run_command"]


def test_always_mode_asks_for_read_only_tools(workspace) -> None:
    workdir, handoff = workspace
    (workdir / "note.txt").write_text("hello", encoding="utf-8")
    approvals: list[str] = []
    with MockOpenAIServer(
        [
            [
                delta(
                    tool_calls=[
                        fragment(
                            0,
                            call_id="call_1",
                            name="read_file",
                            arguments=json.dumps({"path": "note.txt"}),
                        )
                    ],
                    finish_reason="tool_calls",
                )
            ],
            _final_turn("Read the file."),
        ],
        mode="sse",
    ) as server:
        ctx = _context(
            server,
            workdir,
            handoff,
            mode="always",
            approvals=approvals,
        )
        result = LocalApiProvider().run(ctx)

    assert result.status == "success"
    assert approvals == ["read_file"]


def _approval_manager(tmp_path: Path, mode: str = "auto_safe") -> RunManager:
    manager = RunManager(Store(tmp_path / "app.db"), None)
    manager._effective_approval_mode = mode
    return manager


def _wait_for_pending(manager: RunManager) -> dict:
    for _ in range(200):
        pending = manager.snapshot()["pending_approval"]
        if pending:
            return pending
        time.sleep(0.01)
    raise AssertionError("approval prompt never appeared")


def _write_call() -> ParsedToolCall:
    return ParsedToolCall(
        id="call_1",
        name="write_file",
        arguments={"path": "out.txt", "content": "hello"},
    )


def test_approval_broker_allow(tmp_path: Path) -> None:
    manager = _approval_manager(tmp_path)
    box: list[str] = []
    thread = threading.Thread(
        target=lambda: box.append(
            manager.request_tool_approval({"id": 1}, _write_call())
        )
    )
    thread.start()
    pending = _wait_for_pending(manager)
    assert pending["tool_name"] == "write_file"
    assert manager.decide_approval(pending["id"], "allow") is True
    thread.join(timeout=2)
    assert box == ["allow"]
    assert manager.snapshot()["pending_approval"] is None


def test_decided_approval_is_not_reported_as_pending(tmp_path: Path) -> None:
    """A recorded decision removes the approval from every snapshot.

    ``decide_approval`` records the decision first; the worker clears
    ``_pending_approval`` only on its next tick.  A snapshot taken in that
    window (such as the response of POST /api/run/approval) must report no
    pending approval, or a client that applies the response could resurrect
    the resolved card on top of the next one.
    """
    manager = _approval_manager(tmp_path)
    with manager._approval_lock:
        manager._pending_approval = {
            "id": "approval-1",
            "item_id": 1,
            "tool_name": "write_file",
            "summary": "out.txt",
            "read_only": False,
            "arguments": {"path": "out.txt"},
            "deadline": time.monotonic() + 300.0,
            "decision": "allow",
        }
        manager._approval_event = threading.Event()
        manager._approval_decision = "allow"

    assert manager.snapshot()["pending_approval"] is None
    assert manager._status_payload()["pending_approval"] is None

    with manager._approval_lock:
        manager._pending_approval["decision"] = None
    assert manager.snapshot()["pending_approval"]["id"] == "approval-1"
    assert manager._status_payload()["pending_approval"]["id"] == "approval-1"


def test_approval_broker_deny(tmp_path: Path) -> None:
    manager = _approval_manager(tmp_path)
    box: list[str] = []
    thread = threading.Thread(
        target=lambda: box.append(
            manager.request_tool_approval({"id": 1}, _write_call())
        )
    )
    thread.start()
    pending = _wait_for_pending(manager)
    assert manager.decide_approval(pending["id"], "deny") is True
    thread.join(timeout=2)
    assert box == ["deny"]


def test_allow_all_run_upgrades_the_active_run(tmp_path: Path) -> None:
    manager = _approval_manager(tmp_path)
    box: list[str] = []
    thread = threading.Thread(
        target=lambda: box.append(
            manager.request_tool_approval({"id": 1}, _write_call())
        )
    )
    thread.start()
    pending = _wait_for_pending(manager)
    assert manager.decide_approval(pending["id"], "allow_all_run") is True
    thread.join(timeout=2)
    assert box == ["allow"]
    assert manager._effective_approval_mode == "never"
    # A later mutating call is auto-allowed without a second prompt.
    assert manager.request_tool_approval({"id": 1}, _write_call()) == "allow"


def test_stale_approval_ids_are_rejected(tmp_path: Path) -> None:
    manager = _approval_manager(tmp_path)
    assert manager.decide_approval("approval-999", "allow") is False


def test_approval_deadline_denies(tmp_path: Path) -> None:
    manager = _approval_manager(tmp_path)
    box: list[str] = []
    thread = threading.Thread(
        target=lambda: box.append(
            manager.request_tool_approval(
                {"id": 1}, _write_call(), deadline=time.monotonic() + 0.15
            )
        )
    )
    thread.start()
    thread.join(timeout=2)
    assert box == ["timeout"]
    assert manager.snapshot()["pending_approval"] is None


def test_log_partial_is_broadcast_but_not_persisted(tmp_path: Path) -> None:
    manager = RunManager(Store(tmp_path / "app.db"), None)
    subscription = manager.subscribe()
    manager._log_partial(1, "half a line")
    message = subscription.get(timeout=1)
    assert message["event"] == "log_partial"
    assert message["data"]["text"] == "half a line"
    assert manager.snapshot()["logs"] == []


def test_agent_logs_per_step_and_total_timing(workspace) -> None:
    workdir, handoff = workspace
    logs: list[tuple[str, str]] = []
    with MockOpenAIServer(
        [_write_turn("out.txt", "hello"), _final_turn("Created out.txt.")],
        mode="sse",
    ) as server:
        ctx = _context(server, workdir, handoff, logs=logs)
        result = LocalApiProvider().run(ctx)

    assert result.status == "success"
    lines = [text for text, _stream in logs]
    assert any(line.startswith("⏱ step 1 ·") for line in lines)
    assert any(line.startswith("⏱ step 2 ·") for line in lines)
    assert any(line.startswith("⏱ 2 steps ·") for line in lines)
