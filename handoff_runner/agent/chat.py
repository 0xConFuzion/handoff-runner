"""Chat primitives shared by the local OpenAI-compatible engines.

The two engines (``openai_api`` and ``llamacpp``) receive slightly different
wire formats from the many local servers they support.  This module owns the
one piece they must agree on: assembling streamed ``delta.tool_calls``
fragments (and non-streamed ``message.tool_calls``) into complete tool calls.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


@dataclass
class ToolCall:
    """A complete tool call.

    ``arguments`` is the raw JSON string exactly as the model sent it.  Keeping
    it raw lets the executor distinguish malformed JSON from schema errors and
    lets tests assert on the original text.
    """

    id: str
    name: str
    arguments: str = ""

    def to_message(self) -> dict[str, Any]:
        """Return the OpenAI ``assistant.tool_calls`` representation."""
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }

    @classmethod
    def from_message(cls, item: dict[str, Any], *, index: int = 0) -> "ToolCall":
        """Build a call from an OpenAI-shaped message entry."""
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(function, dict):
            function = item if isinstance(item, dict) else {}
        name = function.get("name") or item.get("name") or ""
        arguments = function.get("arguments")
        if arguments is None:
            arguments = item.get("arguments")
        return cls(
            id=str(item.get("id") or f"call_{index}"),
            name=str(name or ""),
            arguments=_arguments_text(arguments),
        )


@dataclass
class ChatResult:
    """One assistant turn returned by a chat client."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict[str, Any] | None = None
    assistant_message: dict[str, Any] = field(default_factory=dict)
    #: Set by the HTTP clients after a server rejected ``tools`` with a 400 and
    #: the request was retried without them.  The loop then uses the textual
    #: parser instead of expecting native calls.
    tools_unsupported: bool = False
    reasoning: str = ""
    #: Per-turn timing from the HTTP client (see ``agent.timing.TurnTimer``).
    timing: dict[str, Any] | None = None

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


class ChatClient(Protocol):
    """The narrow client surface :class:`AgentLoop` needs."""

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        stop_event: Any | None = None,
        on_chunk: Callable[[str], None] | None = None,
        timeout: float | None = None,
    ) -> ChatResult: ...


def content_to_text(value: Any) -> str:
    """Normalise OpenAI content (string or list of content parts) to text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if text is None:
                    text = item.get("content")
                if text is not None:
                    parts.append(str(text))
        return "".join(parts)
    return str(value)


def _arguments_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            return str(value)
    return str(value)


class StreamAssembler:
    """Assemble one assistant turn from SSE/NDJSON events.

    Tool-call fragments are keyed by their ``index``.  ``function.name`` and
    ``function.arguments`` are concatenated in arrival order, which is how
    OpenAI-compatible servers stream a single call over many events.
    """

    def __init__(self, on_first_output: Callable[[], None] | None = None) -> None:
        self._content: list[str] = []
        self._fragments: dict[int, dict[str, str]] = {}
        self._finish_reason = ""
        self._usage: dict[str, Any] | None = None
        self._timings: dict[str, Any] | None = None
        self._saw_message_tool_calls = False
        self._reasoning: list[str] = []
        self._on_first_output = on_first_output
        self._saw_output = False
        self.reasoning_delta = ""

    # -- ingestion --------------------------------------------------------
    def consume(self, event: dict[str, Any]) -> str:
        """Consume one decoded event and return the text delta it contained."""
        self.reasoning_delta = ""
        if not isinstance(event, dict):
            return ""
        usage = event.get("usage")
        if isinstance(usage, dict):
            self._usage = usage
        timings = event.get("timings")
        if isinstance(timings, dict):
            self._timings = timings

        choices = event.get("choices") or []
        if not isinstance(choices, list) or not choices:
            return ""
        choice = choices[0]
        if not isinstance(choice, dict):
            return ""

        finish = choice.get("finish_reason")
        if finish:
            self._finish_reason = str(finish)

        delta = choice.get("delta")
        message = choice.get("message")
        delta = delta if isinstance(delta, dict) else None
        message = message if isinstance(message, dict) else None

        piece = ""
        produced = False
        # Most servers use delta while streaming, message when non-streaming.
        source = delta if delta else message
        if source is not None:
            piece = content_to_text(source.get("content"))
            if piece:
                self._content.append(piece)
                produced = True
            reasoning = source.get("reasoning_content")
            if reasoning is None:
                reasoning = source.get("reasoning")
            if reasoning is None:
                reasoning = source.get("thinking")
            reasoning_piece = content_to_text(reasoning)
            if reasoning_piece:
                self._reasoning.append(reasoning_piece)
                self.reasoning_delta = reasoning_piece
                produced = True
            calls = source.get("tool_calls")
            if isinstance(calls, list) and calls:
                self._consume_calls(calls, complete=source is message)
                produced = True

        # A few servers send ``delta: {}`` with the final ``message`` carrying
        # the tool calls.  Pick those up without duplicating content.
        if delta and message:
            if not delta.get("tool_calls") and isinstance(message.get("tool_calls"), list):
                self._consume_calls(message["tool_calls"], complete=True)
                produced = True
            if not content_to_text(delta.get("content")):
                extra = content_to_text(message.get("content"))
                if extra:
                    self._content.append(extra)
                    piece += extra
                    produced = True
        if produced:
            self._note_output()
        return piece

    def _consume_calls(self, calls: list[Any], *, complete: bool) -> None:
        for position, item in enumerate(calls):
            if not isinstance(item, dict):
                continue
            index = item.get("index", position)
            try:
                index = int(index)
            except (TypeError, ValueError):
                index = position
            fragment = self._fragments.setdefault(
                index, {"id": "", "name": "", "arguments": ""}
            )
            if item.get("id") and not fragment["id"]:
                fragment["id"] = str(item["id"])

            function = item.get("function")
            if not isinstance(function, dict):
                function = {}
            name = function.get("name", item.get("name"))
            if name:
                fragment["name"] += str(name)
            arguments = function.get("arguments", item.get("arguments"))
            if arguments is not None:
                fragment["arguments"] += _arguments_text(arguments)
            if complete:
                self._saw_message_tool_calls = True

    def _note_output(self) -> None:
        if self._saw_output:
            return
        self._saw_output = True
        if self._on_first_output is not None:
            self._on_first_output()

    def server_timings(self) -> dict[str, Any] | None:
        """The last ``timings`` object the server sent, if any."""
        return self._timings

    # -- result -----------------------------------------------------------
    def tool_calls(self) -> list[ToolCall]:
        calls: list[ToolCall] = []
        used_ids: set[str] = set()
        for index in sorted(self._fragments):
            fragment = self._fragments[index]
            name = fragment["name"].strip()
            arguments = fragment["arguments"]
            if not name and not arguments:
                continue
            call_id = fragment["id"] or f"call_{index}"
            if call_id in used_ids:
                call_id = f"{call_id}_{index}"
            used_ids.add(call_id)
            calls.append(
                ToolCall(id=call_id, name=name, arguments=arguments)
            )
        return calls

    def result(self) -> ChatResult:
        content = "".join(self._content)
        calls = self.tool_calls()
        assistant: dict[str, Any] = {"role": "assistant", "content": content}
        if calls:
            assistant["tool_calls"] = [call.to_message() for call in calls]
        finish = self._finish_reason or ("tool_calls" if calls else "stop")
        return ChatResult(
            content=content,
            tool_calls=calls,
            finish_reason=finish,
            usage=self._usage,
            assistant_message=assistant,
            reasoning="".join(self._reasoning),
        )
