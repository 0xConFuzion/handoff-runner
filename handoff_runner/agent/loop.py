"""The bounded local-model agent loop.

The loop is deliberately small and deterministic: every exit is one of the
documented states, and a response that only *looks* like a tool call can never
be recorded as success without an executed call.
"""
from __future__ import annotations

import itertools
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from handoff_runner.agent.chat import ChatResult, ToolCall
from handoff_runner.agent.parsing import has_tool_markup, parse_tool_calls
from handoff_runner.agent.tools import (
    ParsedToolCall,
    ToolCallError,
    ToolExecutor,
)

_DENIED_TEXT = "Denied by user."


@dataclass
class AgentResult:
    """The outcome of one item's agent loop."""

    status: str
    text: str = ""
    note: str | None = None
    steps: int = 0
    tool_calls: int = 0
    denied: int = 0
    messages: list[dict[str, Any]] | None = None
    #: One timing dict per model turn, in step order (see ``agent.timing``).
    timings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "success"


class AgentLoop:
    """Run a chat client and a :class:`ToolExecutor` until a final answer."""

    def __init__(
        self,
        client: Any,
        executor: ToolExecutor,
        *,
        max_steps: int = 24,
        deadline: float | None = None,
        timeout: float | None = None,
        stop_event: Any | None = None,
        on_text: Callable[[str], None] | None = None,
        on_step: Callable[[int, int], None] | None = None,
        on_timing: Callable[[int, dict[str, Any]], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
        approval: Callable[[ParsedToolCall], Any] | Any | None = None,
        approve_all: bool = False,
        context_budget: int | None = None,
        tool_context_budget: int | None = None,
        output_limit: int | None = None,
        tool_output_limit: int | None = None,
        approval_timeout: float | None = 300.0,
        max_invalid_calls: int = 3,
        max_identical_calls: int = 3,
    ) -> None:
        self.client = client
        self.executor = executor
        # A value of 0 (or less) disables the step limit entirely.
        self.max_steps = max(0, int(max_steps))
        self.deadline = _normalise_deadline(deadline, timeout)
        self.stop_event = stop_event
        self.on_text = on_text
        self.on_step = on_step
        self.on_timing = on_timing
        self.on_reasoning = on_reasoning
        self.approval = approval
        self.approve_all = bool(approve_all)
        self.context_budget = int(
            context_budget
            if context_budget is not None
            else (tool_context_budget if tool_context_budget is not None else 120_000)
        )
        self.output_limit = int(
            output_limit
            if output_limit is not None
            else (tool_output_limit if tool_output_limit is not None else 20_000)
        )
        self.approval_timeout = approval_timeout
        self.max_invalid_calls = max(1, int(max_invalid_calls))
        self.max_identical_calls = max(2, int(max_identical_calls))
        self._allow_run_tools: set[str] = set()
        self._chunk_text = ""
        #: Once a server rejects ``tools`` we stop sending them for the rest of
        #: the run and rely on the textual parser (avoids a 400 on every step).
        self._tools_unsupported = False
        self._timings: list[dict[str, Any]] = []

    # -- public API -------------------------------------------------------
    def run(self, messages: list[dict[str, Any]], **overrides: Any) -> AgentResult:
        for key in (
            "max_steps",
            "deadline",
            "timeout",
            "stop_event",
            "on_text",
            "on_step",
            "on_timing",
            "on_reasoning",
            "approval",
            "approve_all",
            "context_budget",
            "output_limit",
            "approval_timeout",
        ):
            if key in overrides:
                if key == "deadline" or key == "timeout":
                    self.deadline = _normalise_deadline(
                        overrides.get("deadline"), overrides.get("timeout")
                    )
                elif key == "max_steps":
                    self.max_steps = max(0, int(overrides[key]))
                else:
                    setattr(self, key, overrides[key])

        self._timings = []
        steps = 0
        executed_any = False
        tool_call_count = 0
        denied_count = 0
        denied_since_success = False
        invalid_streak = 0
        identical_streak = 0
        last_signature: tuple[str, str] | None = None

        step_range = (
            range(1, self.max_steps + 1)
            if self.max_steps > 0
            else itertools.count(1)
        )
        for step in step_range:
            preflight = self._preflight(
                messages, steps, tool_call_count, denied_count
            )
            if preflight is not None:
                return preflight

            self.trim_context(messages)
            self._chunk_text = ""
            try:
                result = self._invoke_stream(messages)
            except Exception as exc:  # noqa: BLE001 - normalise every exit
                if self._stopped():
                    return self._finish(
                        "cancelled", messages, steps, tool_call_count, denied_count,
                        note="Stopped by user",
                    )
                if exc.__class__.__name__ == "LlamaCancelled":
                    return self._finish(
                        "cancelled", messages, steps, tool_call_count, denied_count,
                        note="Stopped by user",
                    )
                text = str(exc) or exc.__class__.__name__
                return self._finish(
                    "failed", messages, steps, tool_call_count, denied_count,
                    note=text,
                )

            steps = step
            if self._stopped():
                return self._finish(
                    "cancelled", messages, steps, tool_call_count, denied_count,
                    note="Stopped by user",
                )
            if not isinstance(result, ChatResult):
                result = _coerce_chat_result(result)
            if getattr(result, "tools_unsupported", False):
                self._tools_unsupported = True
            if result.timing:
                self._timings.append(result.timing)
                if self.on_timing is not None:
                    self.on_timing(step, result.timing)
            if result.content and not self._chunk_text:
                self._emit_text(result.content)

            native_calls = list(result.tool_calls)
            if result.finish_reason == "tool_calls" and not native_calls:
                return self._finish(
                    "failed", messages, steps, tool_call_count, denied_count,
                    note="invalid tool call: finish_reason was tool_calls but no "
                    "tool calls were assembled",
                )

            calls = native_calls
            textual = False
            if not calls:
                try:
                    calls = parse_tool_calls(result.content, validate=False)
                except ToolCallError as exc:
                    return self._finish(
                        "failed", messages, steps, tool_call_count, denied_count,
                        note=f"invalid tool call: {exc}",
                    )
                textual = bool(calls)

            assistant = result.assistant_message or {
                "role": "assistant",
                "content": result.content,
            }
            if textual:
                assistant = dict(assistant)
                assistant["tool_calls"] = [call.to_message() for call in calls]
            messages.append(assistant)

            if not calls:
                return self._final_text_result(
                    result, messages, steps, tool_call_count, denied_count,
                    denied_since_success, executed_any,
                )

            if result.finish_reason == "length":
                return self._finish(
                    "failed", messages, steps, tool_call_count, denied_count,
                    note="tool call was truncated; raise Max tokens or split the task",
                )

            if self.on_step is not None:
                self.on_step(step, self.max_steps)

            for call in calls:
                preflight = self._preflight(
                    messages, steps, tool_call_count, denied_count
                )
                if preflight is not None:
                    return preflight
                try:
                    parsed = self.executor.validate(call)
                except ToolCallError as exc:
                    invalid_streak += 1
                    detail = str(exc)
                    if len(detail) > 120:
                        detail = detail[:119] + "…"
                    self.executor.report(
                        "tool_result",
                        f"← invalid · {call.name} · {detail}",
                        stream="error",
                        name=call.name,
                    )
                    messages.append(
                        self._tool_message(call.id, str(exc), name=call.name)
                    )
                    if invalid_streak >= self.max_invalid_calls:
                        return self._finish(
                            "failed", messages, steps, tool_call_count, denied_count,
                            note="model kept calling unknown tools",
                        )
                    continue
                invalid_streak = 0

                signature = (
                    parsed.name,
                    json.dumps(parsed.arguments, sort_keys=True, ensure_ascii=False),
                )
                if signature == last_signature:
                    identical_streak += 1
                else:
                    identical_streak = 1
                    last_signature = signature
                if identical_streak >= self.max_identical_calls:
                    return self._finish(
                        "failed", messages, steps, tool_call_count, denied_count,
                        note="no progress: three identical tool calls in a row",
                    )

                if (
                    parsed.mutating or self.approve_all
                ) and parsed.name not in self._allow_run_tools:
                    decision = self._request_approval(parsed)
                    if decision == "stop":
                        return self._finish(
                            "cancelled", messages, steps, tool_call_count,
                            denied_count, note="Stopped by user",
                        )
                    if decision == "allow_run":
                        self._allow_run_tools.add(parsed.name)
                    elif decision != "allow":
                        denied_count += 1
                        denied_since_success = True
                        self.executor.report(
                            "tool_result", f"← denied · {parsed.name}", name=parsed.name
                        )
                        messages.append(
                            self._tool_message(call.id, _DENIED_TEXT, name=call.name)
                        )
                        continue

                outcome = self.executor.execute(parsed)
                tool_call_count += 1
                if outcome.cancelled or self._stopped():
                    return self._finish(
                        "cancelled", messages, steps, tool_call_count,
                        denied_count, note="Stopped by user",
                    )
                text = self._cap_text(outcome.text)
                messages.append(
                    self._tool_message(call.id, text, name=parsed.name)
                )
                if outcome.ok:
                    executed_any = True
                    denied_since_success = False
                if self._past_deadline():
                    return self._finish(
                        "failed", messages, steps, tool_call_count, denied_count,
                        note="timed out",
                    )

        note = "tool step limit reached"
        if denied_count:
            note += f"; {denied_count} tool call{'s' if denied_count != 1 else ''} denied"
        return self._finish(
            "failed", messages, steps, tool_call_count, denied_count, note=note
        )

    # -- context ----------------------------------------------------------
    def trim_context(
        self, messages: list[dict[str, Any]], budget: int | None = None
    ) -> None:
        """Trim the oldest tool results when the context budget is exceeded.

        The system prompt, the original handoff, and the most recent tool
        result are always kept intact.
        """
        budget = self.context_budget if budget is None else int(budget)
        if budget <= 0 or _context_size(messages) <= budget:
            return
        tool_indices = [
            index for index, message in enumerate(messages)
            if message.get("role") == "tool"
        ]
        if not tool_indices:
            return
        newest = tool_indices[-1]
        for index in tool_indices:
            if index == newest:
                continue
            message = messages[index]
            content = str(message.get("content") or "")
            if content.startswith("[trimmed tool output:"):
                continue
            message["content"] = f"[trimmed tool output: {len(content)} chars]"
            if _context_size(messages) <= budget:
                break

    # -- streaming --------------------------------------------------------
    def _invoke_stream(self, messages: list[dict[str, Any]]) -> ChatResult:
        import inspect

        remaining = self._remaining()
        kwargs: dict[str, Any] = {
            "stop_event": self.stop_event,
            "on_chunk": self._on_chunk,
            "on_reasoning": self._on_reasoning,
            "timeout": remaining,
        }
        if not self._tools_unsupported:
            kwargs["tools"] = self.executor.specs()
            kwargs["tool_choice"] = "auto"
        function = self.client.stream
        try:
            signature = inspect.signature(function)
        except (TypeError, ValueError):
            return function(messages, **kwargs)
        parameters = signature.parameters
        if any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        ):
            return function(messages, **kwargs)
        filtered = {key: value for key, value in kwargs.items() if key in parameters}
        return function(messages, **filtered)

    def _on_chunk(self, text: str) -> None:
        if not text:
            return
        self._chunk_text += text
        self._emit_text(text)

    def _on_reasoning(self, text: str) -> None:
        if self.on_reasoning is not None and text:
            self.on_reasoning(text)

    def _emit_text(self, text: str) -> None:
        if self.on_text is not None and text:
            self.on_text(text)

    # -- checks -----------------------------------------------------------
    def _stopped(self) -> bool:
        return bool(self.stop_event is not None and self.stop_event.is_set())

    def _remaining(self) -> float | None:
        if self.deadline is None:
            return None
        return max(0.0, self.deadline - time.monotonic())

    def _past_deadline(self) -> bool:
        return self.deadline is not None and time.monotonic() >= self.deadline

    def _preflight(
        self,
        messages: list[dict[str, Any]],
        steps: int,
        tool_calls: int = 0,
        denied: int = 0,
    ) -> AgentResult | None:
        if self._stopped():
            return self._finish(
                "cancelled", messages, steps, tool_calls, denied,
                note="Stopped by user",
            )
        if self._past_deadline():
            return self._finish(
                "failed", messages, steps, tool_calls, denied, note="timed out"
            )
        return None

    # -- approval ---------------------------------------------------------
    def _request_approval(self, call: ParsedToolCall) -> str:
        if self.approval is None:
            return "allow"
        if call.name in self._allow_run_tools:
            return "allow"
        target = self.approval
        if hasattr(target, "request") and callable(target.request):
            target = target.request
        if not callable(target):
            return "deny"

        timeout = self.approval_timeout
        if timeout is None or timeout <= 0:
            try:
                return _approval_decision(target(call))
            except TimeoutError:
                return "timeout"
            except Exception as exc:  # noqa: BLE001
                if exc.__class__.__name__ == "LlamaCancelled":
                    return "stop"
                return "deny"

        box: list[tuple[str, Any]] = []

        def worker() -> None:
            try:
                box.append(("ok", target(call)))
            except BaseException as exc:  # noqa: BLE001 - propagate below
                box.append(("error", exc))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        end = time.monotonic() + float(timeout)
        while thread.is_alive():
            if self._stopped():
                return "stop"
            if time.monotonic() >= end:
                return "timeout"
            thread.join(timeout=0.05)
        if not box:
            return "deny"
        kind, value = box[0]
        if kind == "error":
            if isinstance(value, TimeoutError):
                return "timeout"
            if value.__class__.__name__ == "LlamaCancelled":
                return "stop"
            return "deny"
        return _approval_decision(value)

    # -- finalisation -----------------------------------------------------
    def _final_text_result(
        self,
        result: ChatResult,
        messages: list[dict[str, Any]],
        steps: int,
        tool_calls: int,
        denied_count: int,
        denied_since_success: bool,
        executed_any: bool,
    ) -> AgentResult:
        content = result.content or ""
        if result.finish_reason == "length":
            return self._finish(
                "failed", messages, steps, tool_calls, denied_count,
                note="response was truncated; raise Max tokens or split the task",
            )
        if denied_since_success:
            note = "tool call denied"
            if denied_count > 1:
                note += f" ({denied_count} denials)"
            return self._finish(
                "failed", messages, steps, tool_calls, denied_count, note=note
            )
        if has_tool_markup(content) and not executed_any:
            return self._finish(
                "failed", messages, steps, tool_calls, denied_count,
                note="invalid tool call: tool-call markup was not executed",
            )
        if not content.strip():
            return self._finish(
                "failed", messages, steps, tool_calls, denied_count,
                note="empty response",
            )
        note = None
        if denied_count:
            note = (
                f"{denied_count} tool call"
                f"{'s' if denied_count != 1 else ''} denied"
            )
        return self._finish(
            "success", messages, steps, tool_calls, denied_count,
            note=note, text=content,
        )

    def _finish(
        self,
        status: str,
        messages: list[dict[str, Any]],
        steps: int,
        tool_calls: int,
        denied: int,
        *,
        note: str | None = None,
        text: str = "",
    ) -> AgentResult:
        return AgentResult(
            status=status,
            text=text,
            note=note,
            steps=steps,
            tool_calls=tool_calls,
            denied=denied,
            messages=messages,
            timings=list(self._timings),
        )

    @staticmethod
    def _tool_message(call_id: str, text: str, *, name: str = "") -> dict[str, Any]:
        message: dict[str, Any] = {
            "role": "tool",
            "tool_call_id": call_id or "call_0",
            "content": text,
        }
        if name:
            message["name"] = name
        return message

    def _cap_text(self, text: str) -> str:
        if self.output_limit <= 0 or len(text) <= self.output_limit:
            return text
        return text[: self.output_limit] + (
            f"\n… [truncated at {self.output_limit} characters]"
        )


def _coerce_chat_result(value: Any) -> ChatResult:
    if isinstance(value, ChatResult):
        return value
    if isinstance(value, str):
        return ChatResult(content=value)
    if isinstance(value, dict):
        raw_calls = list(value.get("tool_calls") or [])
        calls: list[ToolCall] = []
        for index, item in enumerate(raw_calls):
            if isinstance(item, ToolCall):
                calls.append(item)
            elif isinstance(item, dict):
                calls.append(ToolCall.from_message(item, index=index))
        return ChatResult(
            content=str(value.get("content") or ""),
            tool_calls=calls,
            finish_reason=str(value.get("finish_reason") or "stop"),
            usage=value.get("usage"),
            assistant_message=value.get("assistant_message") or {},
            timing=value.get("timing"),
        )
    return ChatResult(content=str(value or ""))


def _approval_decision(value: Any) -> str:
    if value is True:
        return "allow"
    if value is False or value is None:
        return "deny"
    if isinstance(value, dict):
        value = value.get("decision")
    text = str(value or "").strip().lower()
    if text in {"allow", "allowed", "yes", "true", "allow_once", "approve"}:
        return "allow"
    if text in {
        "allow_run",
        "allow_all_run",
        "allow-for-run",
        "allow_for_run",
        "always",
    }:
        return "allow_run"
    if text in {"timeout", "timed_out", "timed-out"}:
        return "timeout"
    if text in {"stop", "cancelled", "canceled"}:
        return "stop"
    return "deny"


def _normalise_deadline(
    deadline: float | None, timeout: float | None
) -> float | None:
    if deadline is None:
        if timeout is None:
            return None
        return time.monotonic() + float(timeout)
    try:
        value = float(deadline)
    except (TypeError, ValueError):
        return None
    # Accept a small duration ("deadline=5") as well as an absolute monotonic
    # timestamp.  A value far in the past is a duration; a value near the
    # current clock (including slightly in the past) is an absolute deadline.
    now = time.monotonic()
    if value < now - 3600:
        return now + value
    return value


def _context_size(messages: list[dict[str, Any]]) -> int:
    size = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            size += len(content)
        elif content is not None:
            size += len(str(content))
        calls = message.get("tool_calls")
        if calls:
            try:
                size += len(json.dumps(calls, ensure_ascii=False))
            except (TypeError, ValueError):
                size += len(str(calls))
    return size


def run(
    client: Any,
    messages: list[dict[str, Any]],
    executor: ToolExecutor,
    *,
    max_steps: int = 24,
    deadline: float | None = None,
    timeout: float | None = None,
    stop_event: Any | None = None,
    on_text: Callable[[str], None] | None = None,
    approval: Callable[[ParsedToolCall], Any] | Any | None = None,
    **kwargs: Any,
) -> AgentResult:
    """Convenience wrapper matching the plan's ``run(client, messages, …)``."""
    loop = AgentLoop(
        client,
        executor,
        max_steps=max_steps,
        deadline=deadline,
        timeout=timeout,
        stop_event=stop_event,
        on_text=on_text,
        approval=approval,
        **kwargs,
    )
    return loop.run(messages)


def trim_context(
    messages: list[dict[str, Any]], budget: int = 120_000
) -> list[dict[str, Any]]:
    """Trim old tool results in place and return *messages* for convenience."""
    AgentLoop(object(), None, context_budget=budget).trim_context(messages)  # type: ignore[arg-type]
    return messages
