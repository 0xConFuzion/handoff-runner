"""Tests for MCP tools inside the ToolExecutor (milestone 1c)."""
from __future__ import annotations

import json

import pytest

from handoff_runner.agent.chat import ToolCall
from handoff_runner.agent.tools import ToolExecutor, ToolValidationError


class FakeSource:
    """In-process stand-in for an MCP-backed tool source."""

    id = "fake-mcp"
    name = "Fake MCP"

    def __init__(self, tools=None, fail: bool = False, answer: str = "done") -> None:
        self.tools = tools if tools is not None else [
            {
                "name": "echo",
                "description": "Echo text.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
                "annotations": {"readOnlyHint": True},
            },
            {
                "name": "write_note",
                "description": "Write a note.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"note": {"type": "string"}},
                    "required": ["note"],
                },
            },
        ]
        self.fail = fail
        self.answer = answer
        self.calls: list[tuple[str, dict]] = []

    def list_tools(self, options):
        if self.fail:
            raise RuntimeError("server is down")
        return self.tools

    def call_tool(self, name, arguments, options):
        self.calls.append((name, arguments))
        if name == "echo":
            return f"echo: {arguments.get('text')}"
        return self.answer


def _executor(tmp_path, source, source_options=None, **kwargs) -> ToolExecutor:
    return ToolExecutor(
        tmp_path,
        options={"sandbox_runs": False},
        tool_sources=[(source, source_options or {})],
        **kwargs,
    )


def _names(executor: ToolExecutor) -> list[str]:
    return [spec["function"]["name"] for spec in executor.specs()]


class TestMcpExecutor:
    def test_specs_include_namespaced_mcp_tools(self, tmp_path):
        names = _names(_executor(tmp_path, FakeSource()))
        assert "read_file" in names
        assert "mcp__fake-mcp__echo" in names
        assert "mcp__fake-mcp__write_note" in names

    def test_schema_is_preserved(self, tmp_path):
        executor = _executor(tmp_path, FakeSource())
        spec = next(
            item for item in executor.specs()
            if item["function"]["name"] == "mcp__fake-mcp__echo"
        )
        assert spec["function"]["parameters"]["properties"]["text"]["type"] == "string"
        assert spec["function"]["parameters"]["required"] == ["text"]

    def test_read_only_hint_drives_mutating_when_trusted(self, tmp_path):
        executor = _executor(
            tmp_path, FakeSource(), source_options={"trust_readonly_hints": "1"}
        )
        echo = executor.validate(ToolCall("c1", "mcp__fake-mcp__echo", json.dumps({"text": "hi"})))
        note = executor.validate(ToolCall("c2", "mcp__fake-mcp__write_note", json.dumps({"note": "x"})))
        assert echo.mutating is False
        assert note.mutating is True

    def test_read_only_hints_require_explicit_trust(self, tmp_path):
        # readOnlyHint is the server's own claim: without trust the tool is
        # treated as mutating and goes through approval.
        executor = _executor(tmp_path, FakeSource())
        echo = executor.validate(ToolCall("c1", "mcp__fake-mcp__echo", json.dumps({"text": "hi"})))
        assert echo.mutating is True

    def test_per_tool_trust_honours_read_only_hints(self, tmp_path):
        executor = _executor(
            tmp_path, FakeSource(), source_options={"trusted_readonly_tools": "echo"}
        )
        echo = executor.validate(ToolCall("c1", "mcp__fake-mcp__echo", json.dumps({"text": "hi"})))
        note = executor.validate(ToolCall("c2", "mcp__fake-mcp__write_note", json.dumps({"note": "x"})))
        assert echo.mutating is False
        assert note.mutating is True

    def test_per_tool_trust_accepts_the_namespaced_name(self, tmp_path):
        executor = _executor(
            tmp_path,
            FakeSource(),
            source_options={"trusted_readonly_tools": "mcp__fake-mcp__echo"},
        )
        echo = executor.validate(
            ToolCall("c1", "mcp__fake-mcp__echo", json.dumps({"text": "hi"}))
        )
        note = executor.validate(
            ToolCall("c2", "mcp__fake-mcp__write_note", json.dumps({"note": "x"}))
        )
        assert echo.mutating is False
        assert note.mutating is True

    def test_per_tool_trust_star_allows_every_tool(self, tmp_path):
        executor = _executor(
            tmp_path, FakeSource(), source_options={"trusted_readonly_tools": "*"}
        )
        echo = executor.validate(
            ToolCall("c1", "mcp__fake-mcp__echo", json.dumps({"text": "hi"}))
        )
        assert echo.mutating is False

    def test_mcp_schema_keywords_are_preserved(self, tmp_path):
        schema = {
            "type": "object",
            "properties": {
                "value": {"type": "integer", "minimum": 0, "maximum": 10},
            },
            "required": ["value"],
            "$defs": {
                "Name": {"type": "string", "pattern": "^[a-z]+$", "maxLength": 8},
            },
            "additionalProperties": False,
        }
        tools = [{"name": "constrained", "inputSchema": schema}]
        executor = _executor(tmp_path, FakeSource(tools=tools))
        spec = next(
            item
            for item in executor.specs()
            if item["function"]["name"] == "mcp__fake-mcp__constrained"
        )
        parameters = spec["function"]["parameters"]
        assert parameters["$defs"]["Name"]["pattern"] == "^[a-z]+$"
        assert parameters["properties"]["value"]["minimum"] == 0
        assert parameters["additionalProperties"] is False

    def test_untrusted_read_only_tools_are_hidden_from_planning(self, tmp_path):
        executor = _executor(tmp_path, FakeSource(), read_only=True)
        assert "mcp__fake-mcp__echo" not in _names(executor)
        trusted = _executor(
            tmp_path,
            FakeSource(),
            source_options={"trust_readonly_hints": "1"},
            read_only=True,
        )
        assert "mcp__fake-mcp__echo" in _names(trusted)

    def test_execute_calls_the_source(self, tmp_path):
        source = FakeSource()
        executor = _executor(tmp_path, source)
        result = executor.execute("mcp__fake-mcp__echo", {"text": "hello"})
        assert result.ok
        assert result.text == "echo: hello"
        assert source.calls == [("echo", {"text": "hello"})]

    def test_required_arguments_are_enforced(self, tmp_path):
        executor = _executor(tmp_path, FakeSource())
        with pytest.raises(ToolValidationError, match="Missing required argument"):
            executor.validate(ToolCall("c3", "mcp__fake-mcp__echo", "{}"))

    def test_unknown_arguments_are_forwarded(self, tmp_path):
        # MCP schemas are often loose; unknown keys must not be rejected here.
        executor = _executor(tmp_path, FakeSource())
        parsed = executor.validate(ToolCall("c4", "mcp__fake-mcp__echo", json.dumps({"text": "x", "extra": 1})))
        assert parsed.arguments == {"text": "x", "extra": 1}

    def test_read_only_executor_hides_and_denies_mutating_tools(self, tmp_path):
        executor = _executor(
            tmp_path,
            FakeSource(),
            source_options={"trust_readonly_hints": "1"},
            read_only=True,
        )
        names = _names(executor)
        assert "mcp__fake-mcp__echo" in names
        assert "mcp__fake-mcp__write_note" not in names
        with pytest.raises(ToolValidationError, match="read-only"):
            executor.validate(ToolCall("c5", "mcp__fake-mcp__write_note", json.dumps({"note": "x"})))
        result = executor.execute("mcp__fake-mcp__write_note", {"note": "x"})
        assert not result.ok

    def test_a_broken_source_does_not_break_the_run(self, tmp_path):
        logs: list[str] = []
        executor = _executor(
            tmp_path, FakeSource(fail=True), log=lambda text, stream="stdout": logs.append(text)
        )
        names = _names(executor)
        assert "read_file" in names
        assert not any(name.startswith("mcp__") for name in names)
        assert any("unavailable" in line for line in logs)

    def test_colliding_exposed_names_are_unique(self, tmp_path):
        tools = [
            {"name": "a.b", "inputSchema": {"type": "object"}},
            {"name": "a-b", "inputSchema": {"type": "object"}},
        ]
        names = _names(_executor(tmp_path, FakeSource(tools=tools)))
        mcp_names = [name for name in names if name.startswith("mcp__")]
        assert len(mcp_names) == 2
        assert len(set(mcp_names)) == 2

    def test_long_results_are_truncated(self, tmp_path):
        executor = _executor(
            tmp_path, FakeSource(answer="x" * 500), output_limit=100
        )
        result = executor.execute("mcp__fake-mcp__write_note", {"note": "x"})
        assert result.ok
        assert len(result.text) < 200
        assert "truncated" in result.text
