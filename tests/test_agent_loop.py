"""Unit tests for the bounded agent loop (Phase 3)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from handoff_runner.agent.chat import ChatResult, ToolCall
from handoff_runner.agent.loop import AgentLoop, AgentResult, run, trim_context
from handoff_runner.agent.tools import TOOL_SPECS, ToolExecutor


class ScriptedClient:
    def __init__(self, results: list[Any]) -> None:
        self.results = list(results)
        self.calls: list[dict[str, Any]] = []

    def stream(self, messages, **kwargs):
        self.calls.append(
            {
                "messages": [dict(message) for message in messages],
                "kwargs": kwargs,
            }
        )
        if not self.results:
            return text_turn("done")
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        if callable(result):
            result = result(messages, kwargs)
        return result


def tool_turn(
    name: str,
    arguments: dict[str, Any],
    *,
    call_id: str = "call_1",
    finish_reason: str = "tool_calls",
) -> ChatResult:
    raw = json.dumps(arguments)
    call = ToolCall(id=call_id, name=name, arguments=raw)
    return ChatResult(
        content="",
        tool_calls=[call],
        finish_reason=finish_reason,
        assistant_message={
            "role": "assistant",
            "content": "",
            "tool_calls": [call.to_message()],
        },
    )


def text_turn(text: str, *, finish_reason: str = "stop") -> ChatResult:
    return ChatResult(
        content=text,
        finish_reason=finish_reason,
        assistant_message={"role": "assistant", "content": text},
    )


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    root = tmp_path / "work"
    root.mkdir()
    return root


def make_executor(workdir: Path, **kwargs) -> ToolExecutor:
    return ToolExecutor(workdir, options={"sandbox_runs": False}, **kwargs)


def messages() -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": "You are an agent."},
        {"role": "user", "content": "Do the handoff."},
    ]


def test_text_only_success(workdir: Path) -> None:
    client = ScriptedClient([text_turn("All done.")])
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "success"
    assert result.text == "All done."
    assert result.steps == 1
    assert result.tool_calls == 0
    assert client.calls[0]["kwargs"]["tools"] == TOOL_SPECS
    assert client.calls[0]["kwargs"]["tool_choice"] == "auto"


def test_each_model_turn_reports_timing(workdir: Path) -> None:
    first = tool_turn("write_file", {"path": "x.txt", "content": "hello"})
    first.timing = {"wall_ms": 1200.0, "prompt_tokens": 100, "completion_tokens": 20}
    second = text_turn("Created x.txt.")
    second.timing = {"wall_ms": 800.0, "prompt_tokens": 120, "completion_tokens": 10}
    seen: list[tuple[int, dict[str, Any]]] = []

    result = AgentLoop(
        ScriptedClient([first, second]),
        make_executor(workdir),
        on_timing=lambda step, timing: seen.append((step, timing)),
    ).run(messages())

    assert result.status == "success"
    assert [step for step, _timing in seen] == [1, 2]
    assert [timing["wall_ms"] for _step, timing in seen] == [1200.0, 800.0]
    assert result.timings == [first.timing, second.timing]


def test_timing_is_optional_for_clients_that_do_not_report_it(workdir: Path) -> None:
    seen: list[tuple[int, dict[str, Any]]] = []
    result = AgentLoop(
        ScriptedClient([text_turn("done")]),
        make_executor(workdir),
        on_timing=lambda step, timing: seen.append((step, timing)),
    ).run(messages())

    assert seen == []
    assert result.timings == []


def test_tool_then_final(workdir: Path) -> None:
    client = ScriptedClient(
        [
            tool_turn("write_file", {"path": "x.txt", "content": "hello"}),
            text_turn("Created x.txt."),
        ]
    )
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "success"
    assert result.steps == 2
    assert result.tool_calls == 1
    assert (workdir / "x.txt").read_text(encoding="utf-8") == "hello"
    tool_messages = [m for m in result.messages if m.get("role") == "tool"]
    assert tool_messages and "Wrote" in tool_messages[0]["content"]


def test_unknown_tool_then_correction(workdir: Path) -> None:
    client = ScriptedClient(
        [
            tool_turn("teleport", {"path": "x"}),
            text_turn("I will use read_file instead."),
        ]
    )
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "success"
    tool_messages = [m for m in result.messages if m.get("role") == "tool"]
    assert "Unknown tool" in tool_messages[0]["content"]
    assert "read_file" in tool_messages[0]["content"]


def test_three_consecutive_invalid_calls_fail(workdir: Path) -> None:
    client = ScriptedClient(
        [
            tool_turn("teleport", {}),
            tool_turn("teleport", {}),
            tool_turn("teleport", {}),
        ]
    )
    result = AgentLoop(client, make_executor(workdir), max_steps=5).run(messages())
    assert result.status == "failed"
    assert result.note == "model kept calling unknown tools"


def test_step_limit(workdir: Path) -> None:
    client = ScriptedClient(
        [tool_turn("write_file", {"path": "x.txt", "content": "x"})]
    )
    result = AgentLoop(client, make_executor(workdir), max_steps=1).run(messages())
    assert result.status == "failed"
    assert result.note == "tool step limit reached"
    assert (workdir / "x.txt").exists()


def test_zero_max_steps_is_unlimited(workdir: Path) -> None:
    client = ScriptedClient(
        [
            tool_turn("write_file", {"path": "a.txt", "content": "a"}),
            tool_turn("write_file", {"path": "b.txt", "content": "b"}),
            text_turn("Done."),
        ]
    )
    result = AgentLoop(client, make_executor(workdir), max_steps=0).run(messages())
    assert result.status == "success"
    assert result.steps == 3
    assert (workdir / "a.txt").exists()
    assert (workdir / "b.txt").exists()


def test_deadline(workdir: Path) -> None:
    def slow(_messages, _kwargs):
        time.sleep(0.08)
        return tool_turn("write_file", {"path": "x.txt", "content": "x"})

    client = ScriptedClient([slow])
    result = AgentLoop(
        client,
        make_executor(workdir),
        max_steps=5,
        deadline=time.monotonic() + 0.02,
    ).run(messages())
    assert result.status == "failed"
    assert result.note == "timed out"


def test_deadline_already_passed(workdir: Path) -> None:
    client = ScriptedClient([text_turn("never")])
    result = AgentLoop(
        client,
        make_executor(workdir),
        deadline=time.monotonic() - 1,
    ).run(messages())
    assert result.status == "failed"
    assert result.note == "timed out"
    assert not client.calls


def test_stop_event_already_set(workdir: Path) -> None:
    stop = threading.Event()
    stop.set()
    client = ScriptedClient([text_turn("never")])
    result = AgentLoop(client, make_executor(workdir), stop_event=stop).run(messages())
    assert result.status == "cancelled"
    assert result.note == "Stopped by user"


def test_stop_during_model(workdir: Path) -> None:
    from handoff_runner.engines.llamacpp import LlamaCancelled

    client = ScriptedClient([LlamaCancelled("Stopped by user")])
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "cancelled"
    assert result.note == "Stopped by user"


def test_stop_during_tool(workdir: Path) -> None:
    stop = threading.Event()

    def runner(**_kwargs):
        stop.set()
        return "success", 0, None

    executor = make_executor(workdir, process_runner=runner, stop_event=stop)
    client = ScriptedClient([tool_turn("run_command", {"command": "true"})])
    result = AgentLoop(client, executor, stop_event=stop).run(messages())
    assert result.status == "cancelled"
    assert result.note == "Stopped by user"


def test_approval_allow(workdir: Path) -> None:
    approvals = []

    def approve(call):
        approvals.append(call.name)
        return True

    client = ScriptedClient(
        [
            tool_turn("write_file", {"path": "x.txt", "content": "hello"}),
            text_turn("done"),
        ]
    )
    result = AgentLoop(
        client, make_executor(workdir), approval=approve
    ).run(messages())
    assert result.status == "success"
    assert approvals == ["write_file"]
    assert (workdir / "x.txt").exists()


def test_approval_deny_fails_when_no_later_success(workdir: Path) -> None:
    client = ScriptedClient(
        [
            tool_turn("write_file", {"path": "x.txt", "content": "hello"}),
            text_turn("I could not write the file."),
        ]
    )
    result = AgentLoop(
        client, make_executor(workdir), approval=lambda call: False
    ).run(messages())
    assert result.status == "failed"
    assert "tool call denied" in result.note
    assert result.denied == 1
    assert not (workdir / "x.txt").exists()
    assert any(
        message.get("content") == "Denied by user."
        for message in result.messages
        if message.get("role") == "tool"
    )


def test_approval_allow_run_is_sticky(workdir: Path) -> None:
    approvals = []

    def approve(call):
        approvals.append(call.name)
        return "allow_run"

    client = ScriptedClient(
        [
            tool_turn("write_file", {"path": "a.txt", "content": "a"}),
            tool_turn("write_file", {"path": "b.txt", "content": "b"}),
            text_turn("done"),
        ]
    )
    result = AgentLoop(
        client, make_executor(workdir), approval=approve
    ).run(messages())
    assert result.status == "success"
    assert approvals == ["write_file"]
    assert (workdir / "a.txt").exists()
    assert (workdir / "b.txt").exists()


def test_approval_timeout_denies(workdir: Path) -> None:
    def slow(_call):
        time.sleep(0.2)
        return True

    client = ScriptedClient(
        [
            tool_turn("write_file", {"path": "x.txt", "content": "x"}),
            text_turn("done"),
        ]
    )
    started = time.monotonic()
    result = AgentLoop(
        client,
        make_executor(workdir),
        approval=slow,
        approval_timeout=0.05,
    ).run(messages())
    assert time.monotonic() - started < 1.0
    assert result.status == "failed"
    assert "tool call denied" in result.note


def test_approval_not_requested_for_reads(workdir: Path) -> None:
    (workdir / "a.txt").write_text("x", encoding="utf-8")

    def approve(_call):
        raise AssertionError("read tools must not require approval")

    client = ScriptedClient(
        [
            tool_turn("read_file", {"path": "a.txt"}),
            text_turn("done"),
        ]
    )
    result = AgentLoop(
        client, make_executor(workdir), approval=approve
    ).run(messages())
    assert result.status == "success"


def test_context_trimming_keeps_system_handoff_and_latest(workdir: Path) -> None:
    messages = [
        {"role": "system", "content": "S" * 100},
        {"role": "user", "content": "H" * 100},
        {"role": "tool", "tool_call_id": "a", "content": "old " + "x" * 100},
        {"role": "tool", "tool_call_id": "b", "content": "new " + "y" * 100},
    ]
    AgentLoop(object(), make_executor(workdir), context_budget=320).trim_context(messages)
    assert messages[0]["content"] == "S" * 100
    assert messages[1]["content"] == "H" * 100
    assert messages[2]["content"].startswith("[trimmed tool output:")
    assert messages[3]["content"] == "new " + "y" * 100


def test_module_trim_context(workdir: Path) -> None:
    messages = [
        {"role": "system", "content": "S" * 10},
        {"role": "user", "content": "H" * 10},
        {"role": "tool", "content": "a" * 100},
        {"role": "tool", "content": "b" * 100},
    ]
    assert trim_context(messages, 150) is messages
    assert messages[2]["content"].startswith("[trimmed tool output:")


def test_no_progress_detector(workdir: Path) -> None:
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    same = tool_turn("read_file", {"path": "a.txt"})
    client = ScriptedClient([same, same, same])
    result = AgentLoop(
        client, make_executor(workdir), max_steps=5
    ).run(messages())
    assert result.status == "failed"
    assert "no progress" in result.note
    assert result.tool_calls == 2


def test_truncated_tool_call(workdir: Path) -> None:
    client = ScriptedClient(
        [
            tool_turn(
                "write_file",
                {"path": "x", "content": "partial"},
                finish_reason="length",
            )
        ]
    )
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "failed"
    assert "truncated" in result.note


def test_finish_reason_tool_calls_without_calls_fails(workdir: Path) -> None:
    client = ScriptedClient([ChatResult(content="", finish_reason="tool_calls")])
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "failed"
    assert "no tool calls were assembled" in result.note


def test_empty_response_fails(workdir: Path) -> None:
    client = ScriptedClient([text_turn("")])
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "failed"
    assert result.note == "empty response"


def test_textual_tool_call_is_executed(workdir: Path) -> None:
    calls = []

    def runner(**kwargs):
        calls.append(kwargs["command"])
        kwargs["capture"].append("hi")
        return "success", 0, None

    xml = (
        "<tool_call><function=Bash><parameter=command>echo hi</parameter>"
        "</function></tool_call>"
    )
    client = ScriptedClient([text_turn(xml), text_turn("done")])
    result = AgentLoop(
        client,
        make_executor(workdir, process_runner=runner),
    ).run(messages())
    assert result.status == "success"
    assert result.tool_calls == 1
    assert calls == ["echo hi"]


def test_incident_regression_markup_never_succeeds_without_execution(
    workdir: Path,
) -> None:
    """A tool-call-only response must fail, not be recorded as success."""
    malformed = "<tool_call><function=Bash><parameter=command>ls -la"
    client = ScriptedClient([text_turn(malformed)])
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "failed"
    assert "invalid tool call" in result.note
    assert result.tool_calls == 0


def test_prose_mixed_tool_block_is_not_executed_and_fails(workdir: Path) -> None:
    prose = (
        "Here is an example:\n"
        '<tool_call>{"name": "write_file", "arguments": '
        '{"path": "x", "content": "x"}}</tool_call>'
    )
    client = ScriptedClient([text_turn(prose)])
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "failed"
    assert not (workdir / "x").exists()
    assert "tool-call markup was not executed" in result.note


def test_tool_output_is_capped(workdir: Path) -> None:
    def runner(**kwargs):
        kwargs["capture"].extend("x" * 100 for _ in range(10))
        return "success", 0, None

    client = ScriptedClient(
        [
            tool_turn("run_command", {"command": "true"}),
            text_turn("done"),
        ]
    )
    result = AgentLoop(
        client,
        make_executor(workdir, process_runner=runner, output_limit=40),
    ).run(messages())
    assert result.status == "success"
    tool_messages = [m for m in result.messages if m.get("role") == "tool"]
    assert "truncated at 40 characters" in tool_messages[0]["content"]


def test_on_text_is_not_duplicated_when_streamed(workdir: Path) -> None:
    seen = []

    class StreamingClient:
        def stream(self, messages, **kwargs):
            kwargs["on_chunk"]("hello")
            return text_turn("hello")

    result = AgentLoop(
        StreamingClient(), make_executor(workdir), on_text=seen.append
    ).run(messages())
    assert result.status == "success"
    assert seen == ["hello"]


def test_module_run_wrapper(workdir: Path) -> None:
    client = ScriptedClient([text_turn("ok")])
    result = run(client, messages(), make_executor(workdir))
    assert isinstance(result, AgentResult)
    assert result.status == "success"


def test_tools_rejection_is_remembered(workdir: Path) -> None:
    xml = (
        "<tool_call><function=list_dir><parameter=path>.</parameter>"
        "</function></tool_call>"
    )
    first = text_turn(xml)
    first.tools_unsupported = True
    client = ScriptedClient([first, text_turn("done")])
    result = AgentLoop(client, make_executor(workdir)).run(messages())
    assert result.status == "success"
    assert result.tool_calls == 1
    assert "tools" in client.calls[0]["kwargs"]
    assert "tools" not in client.calls[1]["kwargs"]
    assert "tool_choice" not in client.calls[1]["kwargs"]


def test_on_step_fires_once_per_tool_turn(workdir: Path) -> None:
    class Client:
        def __init__(self):
            self.calls = 0

        def stream(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return ChatResult(
                    content="",
                    tool_calls=[ToolCall(id="c1", name="list_dir", arguments='{"path": "."}')],
                    finish_reason="tool_calls",
                )
            return ChatResult(content="done")

    steps = []
    loop = AgentLoop(
        Client(),
        make_executor(workdir),
        max_steps=5,
        on_step=lambda step, total: steps.append((step, total)),
    )
    result = loop.run([{"role": "user", "content": "go"}])
    assert result.status == "success"
    assert steps == [(1, 5)]


def test_denied_call_is_reported(workdir: Path) -> None:
    events: list[dict[str, Any]] = []
    client = ScriptedClient(
        [
            tool_turn("write_file", {"path": "x.txt", "content": "hello"}),
            text_turn("I could not write the file."),
        ]
    )
    result = AgentLoop(
        client,
        make_executor(workdir, on_tool_event=events.append),
        approval=lambda call: False,
    ).run(messages())
    assert result.status == "failed"
    assert any(
        str(event.get("text") or "").startswith("← denied") for event in events
    )


def test_invalid_call_is_reported(workdir: Path) -> None:
    events: list[dict[str, Any]] = []
    client = ScriptedClient(
        [
            tool_turn("frobnicate", {}),
            text_turn("I will use read_file instead."),
        ]
    )
    result = AgentLoop(
        client,
        make_executor(workdir, on_tool_event=events.append),
    ).run(messages())
    assert result.status == "success"
    assert any(
        str(event.get("text") or "").startswith("← invalid") for event in events
    )
