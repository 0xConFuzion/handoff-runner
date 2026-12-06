"""Strict textual tool-call parsers for local models.

Supported formats:

* Qwen XML — ``<tool_call><function=NAME><parameter=K>V</parameter>…``
* Hermes/Qwen JSON — ``<tool_call>{"name": …, "arguments": {…}}</tool_call>``
* Mistral — ``[TOOL_CALLS] [{"name": …, "arguments": {…}}]``
* Llama — ``<|python_tag|>{"name": …, "parameters": {…}}``

Parsing is all-or-nothing.  A malformed block raises :class:`ToolParseError`;
a message that mixes prose with a block is treated as plain text (the prose
guard) so an illustrative example is never executed.
"""
from __future__ import annotations

import json
import re
from typing import Any

from handoff_runner.agent.chat import ToolCall
from handoff_runner.agent.tools import (
    ToolCallError,
    normalize_tool_name,
    validate_arguments,
)

TOOL_CALL_OPEN = "<tool_call>"
TOOL_CALL_CLOSE = "</tool_call>"
MISTRAL_MARKER = "[TOOL_CALLS]"
LLAMA_MARKER = "<|python_tag|>"

_SPECIAL_RE = re.compile(r"<\|[^|>]*\|>|</s>|<s>")
_FUNCTION_RE = re.compile(r"<function=([^>\s]+)>(.*)</function>", re.S)
_PARAMETER_RE = re.compile(r"<parameter=([^>\s]+)>(.*?)</parameter>", re.S)
_JSON_DECODER = json.JSONDecoder()


class ToolParseError(ToolCallError):
    """A tool-call block was malformed and must not be executed."""

    def __init__(self, message: str, snippet: str = "") -> None:
        super().__init__(message)
        self.snippet = snippet


def _snippet(text: str, limit: int = 240) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def _strip_special(text: str) -> str:
    return _SPECIAL_RE.sub("", text)


def _is_blank(text: str) -> bool:
    return not _strip_special(text).strip()


def has_tool_markup(text: str) -> bool:
    """Return True when *text* contains any supported tool-call marker."""
    if not text:
        return False
    return any(
        marker in text
        for marker in (TOOL_CALL_OPEN, TOOL_CALL_CLOSE, MISTRAL_MARKER, LLAMA_MARKER)
    )


def detect_tool_calls(text: str) -> bool:
    """Alias used by callers that only need a boolean."""
    return has_tool_markup(text)


contains_tool_call = has_tool_markup


def parse_tool_calls(text: str, *, validate: bool = True) -> list[ToolCall]:
    """Parse *text* into tool calls.

    Returns an empty list when the message has no tool markup, or when prose is
    mixed with a tool block (prose guard).  Raises :class:`ToolParseError` for a
    malformed tool-call block.
    """
    if not text:
        return []
    if TOOL_CALL_OPEN in text or TOOL_CALL_CLOSE in text:
        calls = _parse_tool_call_blocks(text)
    elif MISTRAL_MARKER in text:
        calls = _parse_mistral(text)
    elif LLAMA_MARKER in text:
        calls = _parse_llama(text)
    else:
        return []

    result: list[ToolCall] = []
    for number, call in enumerate(calls, 1):
        try:
            canonical = normalize_tool_name(call.name)
        except ToolCallError:
            if validate:
                raise
            canonical = str(call.name or "").strip()
        raw_arguments = call.arguments
        if validate:
            arguments = validate_arguments(canonical, raw_arguments)
        else:
            arguments = _arguments_object(raw_arguments)
        result.append(
            ToolCall(
                id=call.id or f"text_call_{number}",
                name=canonical,
                arguments=json.dumps(arguments, ensure_ascii=False),
            )
        )
    return result


# -- <tool_call> blocks (Qwen XML and Hermes JSON) -------------------------


def _parse_tool_call_blocks(text: str) -> list[ToolCall]:
    opens = [match.start() for match in re.finditer(re.escape(TOOL_CALL_OPEN), text)]
    closes = [match.end() for match in re.finditer(re.escape(TOOL_CALL_CLOSE), text)]
    if len(opens) != len(closes):
        raise ToolParseError(
            "unterminated <tool_call> block", _snippet(text)
        )
    if not opens:
        return []

    blocks: list[str] = []
    for start, end in zip(opens, closes):
        blocks.append(text[start + len(TOOL_CALL_OPEN) : end - len(TOOL_CALL_CLOSE)])

    remainder = text
    for start, end in reversed(list(zip(opens, closes))):
        remainder = remainder[:start] + remainder[end:]
    if not _is_blank(remainder):
        # Prose mixed with an example block: treat the whole message as text.
        return []

    calls: list[ToolCall] = []
    for block in blocks:
        calls.extend(_parse_single_block(block))
    if not calls:
        raise ToolParseError("empty <tool_call> block", _snippet(text))
    return calls


def _parse_single_block(block: str) -> list[ToolCall]:
    stripped = block.strip()
    if not stripped:
        raise ToolParseError("empty <tool_call> block", _snippet(block))
    if stripped.startswith("<function=") or "<function=" in stripped:
        return [_parse_qwen_xml(stripped)]
    return _parse_json_payload(stripped)


def _parse_qwen_xml(block: str) -> ToolCall:
    match = _FUNCTION_RE.fullmatch(block)
    if not match:
        raise ToolParseError("malformed <function> block", _snippet(block))
    name = match.group(1).strip()
    body = match.group(2)
    parameters: dict[str, str] = {}
    position = 0
    for parameter in _PARAMETER_RE.finditer(body):
        if body[position : parameter.start()].strip():
            raise ToolParseError("malformed <parameter> block", _snippet(block))
        key = parameter.group(1).strip()
        if key in parameters:
            raise ToolParseError(
                f"duplicate parameter {key!r}", _snippet(block)
            )
        value = parameter.group(2)
        # Qwen wraps values in newlines; keep indentation but drop the wrapper.
        if value.startswith("\r\n"):
            value = value[2:]
        elif value.startswith("\n"):
            value = value[1:]
        if value.endswith("\r\n"):
            value = value[:-2]
        elif value.endswith("\n"):
            value = value[:-1]
        parameters[key] = value
        position = parameter.end()
    if body[position:].strip():
        raise ToolParseError("malformed <parameter> block", _snippet(block))
    return ToolCall(
        id="",
        name=name,
        arguments=json.dumps(parameters, ensure_ascii=False),
    )


def _parse_json_payload(payload: str) -> list[ToolCall]:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ToolParseError(
            f"invalid JSON in <tool_call> block: {exc.msg}", _snippet(payload)
        ) from exc
    return _calls_from_json(data, snippet=payload)


def _calls_from_json(data: Any, *, snippet: str = "") -> list[ToolCall]:
    if isinstance(data, dict) and "tool_calls" in data:
        data = data.get("tool_calls")
    if isinstance(data, dict):
        items = [data]
    elif isinstance(data, list):
        items = data
    else:
        raise ToolParseError("tool call JSON must be an object or array", _snippet(snippet))

    calls: list[ToolCall] = []
    for item in items:
        if not isinstance(item, dict):
            raise ToolParseError("tool call entry must be an object", _snippet(snippet))
        function = item.get("function")
        if isinstance(function, dict):
            name = function.get("name")
            arguments = function.get("arguments")
        else:
            name = item.get("name") or item.get("tool")
            arguments = item.get("arguments", item.get("parameters"))
        if not isinstance(name, str) or not name.strip():
            raise ToolParseError("tool call is missing a name", _snippet(snippet))
        arguments_object = _arguments_object(arguments, snippet=snippet)
        calls.append(
            ToolCall(
                id=str(item.get("id") or ""),
                name=name.strip(),
                arguments=json.dumps(arguments_object, ensure_ascii=False),
            )
        )
    if not calls:
        raise ToolParseError("empty tool call list", _snippet(snippet))
    return calls


def _arguments_object(value: Any, *, snippet: str = "") -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ToolParseError(
                f"tool arguments are not valid JSON: {exc.msg}", _snippet(snippet or text)
            ) from exc
        if not isinstance(parsed, dict):
            raise ToolParseError("tool arguments must be an object", _snippet(text))
        return parsed
    raise ToolParseError("tool arguments must be an object", _snippet(snippet))


# -- Mistral ---------------------------------------------------------------


def _parse_mistral(text: str) -> list[ToolCall]:
    match = re.match(r"^\s*\[TOOL_CALLS\]\s*(.*)$", text, re.S)
    if not match:
        # Prose before the marker: never execute.
        return []
    payload = match.group(1).strip()
    if not payload:
        raise ToolParseError("empty [TOOL_CALLS] block", _snippet(text))
    try:
        data, end = _JSON_DECODER.raw_decode(payload)
    except json.JSONDecodeError as exc:
        raise ToolParseError(
            f"invalid JSON after [TOOL_CALLS]: {exc.msg}", _snippet(payload)
        ) from exc
    tail = payload[end:]
    if not _is_blank(tail):
        # Prose after the JSON: treat the message as text.
        return []
    return _calls_from_json(data, snippet=payload)


# -- Llama -----------------------------------------------------------------


def _parse_llama(text: str) -> list[ToolCall]:
    match = re.match(r"^\s*<\|python_tag\|>\s*(.*)$", text, re.S)
    if not match:
        return []
    payload = _strip_special(match.group(1)).strip()
    if not payload:
        raise ToolParseError("empty <|python_tag|> block", _snippet(text))
    calls: list[ToolCall] = []
    position = 0
    parsed_any = False
    while position < len(payload):
        while position < len(payload) and payload[position].isspace():
            position += 1
        if position >= len(payload):
            break
        try:
            data, end = _JSON_DECODER.raw_decode(payload, position)
        except json.JSONDecodeError as exc:
            tail = payload[position:].lstrip()
            if parsed_any and not (tail.startswith("{") or tail.startswith("[")):
                # Trailing prose after valid calls: prose guard.
                return []
            raise ToolParseError(
                f"invalid JSON after <|python_tag|>: {exc.msg}",
                _snippet(payload[position:]),
            ) from exc
        calls.extend(_calls_from_json(data, snippet=payload))
        parsed_any = True
        position = end
    if not calls:
        raise ToolParseError("empty <|python_tag|> block", _snippet(text))
    return calls
