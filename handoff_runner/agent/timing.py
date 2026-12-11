"""Wall-clock and token timing for one local agent turn.

The HTTP engines measure the client side (time to first output, total wall
time) and pass through whatever the server reports. llama.cpp sends a
``timings`` object with its own prefill/decode split; OpenAI-compatible
servers usually send ``usage`` instead.
"""
from __future__ import annotations

import time
from typing import Any, Callable


def _number(source: dict[str, Any] | None, key: str) -> float | None:
    if not isinstance(source, dict):
        return None
    value = source.get(key)
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(source: dict[str, Any] | None, key: str) -> int | None:
    value = _number(source, key)
    return int(value) if value is not None else None


class TurnTimer:
    """Measure one request from dispatch to the last streamed byte."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._started = clock()
        self._first_output: float | None = None
        self._finished: float | None = None

    def mark(self) -> None:
        """Record the first visible output (content, reasoning, or tool call)."""
        if self._first_output is None:
            self._first_output = self._clock()

    def stop(self) -> None:
        if self._finished is None:
            self._finished = self._clock()

    def summary(
        self,
        usage: dict[str, Any] | None = None,
        server: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.stop()
        wall_ms = max(0.0, (self._finished - self._started) * 1000)
        ttft_ms = (
            max(0.0, (self._first_output - self._started) * 1000)
            if self._first_output is not None
            else None
        )
        prompt = _int(usage, "prompt_tokens")
        completion = _int(usage, "completion_tokens")
        prefill_ms = _number(server, "prompt_ms")
        decode_ms = _number(server, "predicted_ms")
        prefill_tps = _number(server, "prompt_per_second")
        decode_tps = _number(server, "predicted_per_second")
        if prompt is None:
            prompt = _int(server, "prompt_n")
        if completion is None:
            completion = _int(server, "predicted_n")
        #: How much of the context window the turn occupied: everything the
        #: model read plus everything it generated. ``None`` when the server
        #: reports no usage at all (engines like OpenCode and custom CLIs).
        context_tokens = None
        if prompt is not None or completion is not None:
            context_tokens = int(prompt or 0) + int(completion or 0)
        if decode_tps is None and completion:
            window_ms = wall_ms - (ttft_ms or 0.0)
            if window_ms > 0:
                decode_tps = completion / (window_ms / 1000)
        if prefill_tps is None and prompt and ttft_ms:
            prefill_tps = prompt / max(0.001, ttft_ms / 1000)
        if server:
            source = "server"
        elif usage:
            source = "usage"
        else:
            source = "client"
        return {
            "wall_ms": round(wall_ms, 1),
            "ttft_ms": round(ttft_ms, 1) if ttft_ms is not None else None,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "context_tokens": context_tokens,
            "prefill_ms": round(prefill_ms, 1) if prefill_ms is not None else None,
            "decode_ms": round(decode_ms, 1) if decode_ms is not None else None,
            "prefill_tps": round(prefill_tps, 1) if prefill_tps else None,
            "decode_tps": round(decode_tps, 1) if decode_tps else None,
            "source": source,
        }


def append(total: dict[str, Any], timing: dict[str, Any]) -> dict[str, Any]:
    """Accumulate one turn's timing into a running total."""
    total["steps"] = int(total.get("steps") or 0) + 1
    total["wall_ms"] = round(
        float(total.get("wall_ms") or 0.0) + float(timing.get("wall_ms") or 0.0), 1
    )
    for key, field in (
        ("prompt_tokens", "prompt_tokens"),
        ("completion_tokens", "completion_tokens"),
        ("prefill_ms", "prefill_ms"),
        ("decode_ms", "decode_ms"),
    ):
        value = timing.get(field)
        if value is None:
            continue
        total[key] = round(float(total.get(key) or 0.0) + float(value), 1)
    return total


def totals_summary(total: dict[str, Any] | None) -> dict[str, Any] | None:
    """Add derived rates to an accumulated total."""
    if not total or not total.get("steps"):
        return None
    wall_ms = float(total.get("wall_ms") or 0.0)
    completion = total.get("completion_tokens")
    decode_ms = total.get("decode_ms")
    summary = dict(total)
    if completion and wall_ms:
        summary["tokens_per_second"] = round(
            float(completion) / (wall_ms / 1000), 1
        )
    if completion and decode_ms:
        summary["decode_tps"] = round(float(completion) / (decode_ms / 1000), 1)
    return summary


def format_duration(ms: float | None) -> str:
    if ms is None:
        return "?"
    if ms < 1000:
        return f"{int(round(ms))}ms"
    if ms < 60_000:
        return f"{ms / 1000:.1f}s"
    minutes, seconds = divmod(int(round(ms / 1000)), 60)
    return f"{minutes}m{seconds:02d}s"


def format_tokens(count: int | float | None) -> str:
    if count is None:
        return "?"
    count = int(count)
    if count >= 10_000:
        return f"{count / 1000:.1f}k"
    return str(count)


def format_step(step: int, timing: dict[str, Any]) -> str:
    parts = [f"⏱ step {step}", format_duration(timing.get("wall_ms"))]
    prompt = timing.get("prompt_tokens")
    completion = timing.get("completion_tokens")
    if prompt is not None or completion is not None:
        parts.append(f"{format_tokens(prompt)}→{format_tokens(completion)} tok")
    prefill = timing.get("prefill_ms")
    if prefill is not None:
        parts.append(f"prefill {format_duration(prefill)}")
    decode = timing.get("decode_tps")
    if decode:
        parts.append(f"{decode:.0f} tok/s")
    elif timing.get("tokens_per_second"):
        parts.append(f"avg {timing['tokens_per_second']:.0f} tok/s")
    ttft = timing.get("ttft_ms")
    if ttft is not None:
        parts.append(f"ttft {format_duration(ttft)}")
    return " · ".join(parts)


def format_totals(summary: dict[str, Any] | None) -> str | None:
    if not summary:
        return None
    parts = [
        f"⏱ {summary.get('steps')} step{'' if summary.get('steps') == 1 else 's'}",
        format_duration(summary.get("wall_ms")),
    ]
    prompt = summary.get("prompt_tokens")
    completion = summary.get("completion_tokens")
    if prompt is not None or completion is not None:
        parts.append(f"{format_tokens(prompt)}→{format_tokens(completion)} tok")
    if summary.get("prefill_ms"):
        parts.append(f"prefill {format_duration(summary.get('prefill_ms'))}")
    rate = summary.get("decode_tps") or summary.get("tokens_per_second")
    if rate:
        parts.append(f"avg {rate:.0f} tok/s")
    return " · ".join(parts)
