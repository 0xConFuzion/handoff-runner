"""Unit tests for the strict textual tool-call parser (Phase 4)."""
from __future__ import annotations

import json

import pytest

from handoff_runner.agent.parsing import (
    ToolParseError,
    contains_tool_call,
    detect_tool_calls,
    has_tool_markup,
    parse_tool_calls,
)
from handoff_runner.agent.tools import ToolCallError, ToolValidationError


def _args(call) -> dict:
    return json.loads(call.arguments)


def test_qwen_xml_single_call() -> None:
    text = (
        "<tool_call>\n"
        "<function=read_file>\n"
        "<parameter=path>src/app.py</parameter>\n"
        "<parameter=start_line>3</parameter>\n"
        "<parameter=end_line>8</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    calls = parse_tool_calls(text)
    assert len(calls) == 1
    assert calls[0].name == "read_file"
    assert _args(calls[0]) == {
        "path": "src/app.py",
        "start_line": 3,
        "end_line": 8,
    }


def test_qwen_xml_multiple_calls_and_alias_normalisation() -> None:
    text = (
        "<tool_call><function=Bash><parameter=command>ls -la</parameter>"
        "</function></tool_call>\n"
        "<tool_call><function=cat><parameter=path>README.md</parameter>"
        "</function></tool_call>"
    )
    calls = parse_tool_calls(text)
    assert [call.name for call in calls] == ["run_command", "read_file"]
    assert _args(calls[0]) == {"command": "ls -la"}
    assert _args(calls[1]) == {"path": "README.md"}


def test_qwen_xml_value_preserves_indentation() -> None:
    text = (
        "<tool_call><function=write_file><parameter=path>x.py</parameter>"
        "<parameter=content>\n    indented\nline\n</parameter>"
        "</function></tool_call>"
    )
    calls = parse_tool_calls(text)
    assert _args(calls[0])["content"] == "    indented\nline"


def test_qwen_xml_malformed_missing_parameter_close() -> None:
    text = "<tool_call><function=read_file><parameter=path>x.py</function></tool_call>"
    with pytest.raises(ToolParseError):
        parse_tool_calls(text)


def test_qwen_xml_malformed_unterminated_block() -> None:
    text = "<tool_call><function=read_file><parameter=path>x.py</parameter></function>"
    with pytest.raises(ToolParseError):
        parse_tool_calls(text)


def test_hermes_json_call() -> None:
    text = (
        '<tool_call>{"name": "read", "arguments": {"path": "a.txt", '
        '"start_line": 2}}</tool_call>'
    )
    calls = parse_tool_calls(text)
    assert calls[0].name == "read_file"
    assert _args(calls[0]) == {"path": "a.txt", "start_line": 2}


def test_hermes_json_arguments_as_string() -> None:
    text = (
        '<tool_call>{"name": "write_file", "arguments": '
        '"{\\"path\\": \\"x\\", \\"content\\": \\"hi\\"}"}</tool_call>'
    )
    calls = parse_tool_calls(text)
    assert _args(calls[0]) == {"path": "x", "content": "hi"}


def test_hermes_json_list_of_calls() -> None:
    text = (
        '<tool_call>[{"name": "list_dir", "arguments": {"path": "."}}, '
        '{"name": "search_files", "arguments": {"query": "needle"}}]'
        "</tool_call>"
    )
    calls = parse_tool_calls(text)
    assert [call.name for call in calls] == ["list_dir", "search_files"]


def test_mistral_call() -> None:
    text = (
        '[TOOL_CALLS] [{"name": "run_command", "arguments": '
        '{"command": "git status", "timeout": 30}}]'
    )
    calls = parse_tool_calls(text)
    assert calls[0].name == "run_command"
    assert _args(calls[0]) == {"command": "git status", "timeout": 30}


def test_llama_call() -> None:
    text = (
        '<|python_tag|>{"name": "read_file", "parameters": '
        '{"path": "README.md"}}'
    )
    calls = parse_tool_calls(text)
    assert calls[0].name == "read_file"
    assert _args(calls[0]) == {"path": "README.md"}


def test_llama_multiple_objects_and_special_tokens() -> None:
    text = (
        '<|python_tag|>{"name": "list_dir", "parameters": {"path": "."}}\n'
        '{"name": "read_file", "parameters": {"path": "a"}}<|eom_id|>'
    )
    calls = parse_tool_calls(text)
    assert [call.name for call in calls] == ["list_dir", "read_file"]


@pytest.mark.parametrize(
    "text",
    [
        'Here is an example:\n<tool_call>{"name":"list_dir","arguments":{}}</tool_call>',
        'Example:\n[TOOL_CALLS] [{"name":"list_dir","arguments":{}}]',
        'Example:\n<|python_tag|>{"name":"list_dir","parameters":{}}',
        'Before <tool_call>{"name":"list_dir","arguments":{}}</tool_call> after',
        '[TOOL_CALLS] [{"name":"list_dir","arguments":{}}] and then prose',
        '<|python_tag|>{"name":"list_dir","parameters":{}} and then prose',
    ],
)
def test_prose_guard_never_returns_calls(text: str) -> None:
    assert parse_tool_calls(text) == []


def test_plain_text_has_no_calls() -> None:
    assert parse_tool_calls("Just a normal answer.") == []
    assert not has_tool_markup("Just a normal answer.")
    assert not detect_tool_calls("Just a normal answer.")
    assert not contains_tool_call("Just a normal answer.")


def test_markup_detection() -> None:
    assert has_tool_markup("<tool_call>")
    assert detect_tool_calls("[TOOL_CALLS]")
    assert contains_tool_call("<|python_tag|>")


def test_unknown_tool_name_is_rejected() -> None:
    text = '<tool_call>{"name": "rm_rf", "arguments": {"path": "/"}}</tool_call>'
    with pytest.raises(ToolValidationError):
        parse_tool_calls(text)


def test_unknown_argument_is_rejected() -> None:
    text = '<tool_call>{"name": "read_file", "arguments": {"path": "x", "mode": "r"}}</tool_call>'
    with pytest.raises(ToolValidationError):
        parse_tool_calls(text)


def test_wrong_argument_type_is_rejected() -> None:
    text = '<tool_call>{"name": "read_file", "arguments": {"path": 7}}</tool_call>'
    with pytest.raises(ToolValidationError):
        parse_tool_calls(text)


def test_oversized_argument_is_rejected() -> None:
    text = json.dumps(
        {"name": "write_file", "arguments": {"path": "x", "content": "a" * 1_000_001}}
    )
    with pytest.raises(ToolValidationError):
        parse_tool_calls(f"<tool_call>{text}</tool_call>")


def test_nul_byte_argument_is_rejected() -> None:
    text = '<tool_call>{"name": "read_file", "arguments": {"path": "a\\u0000b"}}</tool_call>'
    with pytest.raises(ToolValidationError):
        parse_tool_calls(text)


def test_malformed_json_block() -> None:
    with pytest.raises(ToolParseError):
        parse_tool_calls('<tool_call>{"name": "read_file",</tool_call>')


def test_malformed_mistral_json() -> None:
    with pytest.raises(ToolParseError):
        parse_tool_calls("[TOOL_CALLS] [{")


def test_malformed_llama_json() -> None:
    with pytest.raises(ToolParseError):
        parse_tool_calls('<|python_tag|>{"name": ')


def test_parse_without_validation_preserves_unknown_name_for_feedback() -> None:
    text = '<tool_call>{"name": "rm_rf", "arguments": {}}</tool_call>'
    calls = parse_tool_calls(text, validate=False)
    assert calls[0].name == "rm_rf"


def test_xml_boolean_and_integer_coercion() -> None:
    # No boolean tool exists, but integer coercion is exercised by timeout.
    text = (
        "<tool_call><function=run_command><parameter=command>true</parameter>"
        "<parameter=timeout>12</parameter></function></tool_call>"
    )
    assert _args(parse_tool_calls(text)[0])["timeout"] == 12


def test_tool_call_error_is_public_base() -> None:
    assert issubclass(ToolParseError, ToolCallError)
    assert issubclass(ToolValidationError, ToolCallError)
