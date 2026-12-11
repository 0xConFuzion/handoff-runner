"""Unit tests for per-step timing collection and formatting."""
from __future__ import annotations

from handoff_runner.agent.timing import (
    TurnTimer,
    append,
    format_duration,
    format_step,
    format_tokens,
    format_totals,
    totals_summary,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_timer_uses_server_timings_and_first_output() -> None:
    clock = FakeClock()
    timer = TurnTimer(clock)
    clock.now = 0.1
    timer.mark()
    clock.now = 0.5

    timing = timer.summary(
        {"prompt_tokens": 100, "completion_tokens": 50},
        {
            "prompt_n": 100,
            "prompt_ms": 200.0,
            "prompt_per_second": 500.0,
            "predicted_n": 50,
            "predicted_ms": 500.0,
            "predicted_per_second": 100.0,
        },
    )

    assert timing["wall_ms"] == 500.0
    assert timing["ttft_ms"] == 100.0
    assert timing["prompt_tokens"] == 100
    assert timing["completion_tokens"] == 50
    assert timing["context_tokens"] == 150
    assert timing["prefill_ms"] == 200.0
    assert timing["decode_ms"] == 500.0
    assert timing["decode_tps"] == 100.0
    assert timing["source"] == "server"


def test_timer_estimates_rates_from_usage_and_wall_time() -> None:
    clock = FakeClock()
    timer = TurnTimer(clock)
    clock.now = 0.1
    timer.mark()
    clock.now = 0.5

    timing = timer.summary({"prompt_tokens": 100, "completion_tokens": 50})

    assert timing["source"] == "usage"
    assert timing["prefill_ms"] is None
    assert timing["prefill_tps"] == 1000.0
    assert timing["decode_tps"] == 125.0


def test_timer_without_usage_reports_client_source() -> None:
    clock = FakeClock()
    timer = TurnTimer(clock)
    clock.now = 0.25

    timing = timer.summary()

    assert timing["source"] == "client"
    assert timing["wall_ms"] == 250.0
    assert timing["ttft_ms"] is None
    assert timing["prompt_tokens"] is None
    assert timing["context_tokens"] is None
    assert timing["decode_tps"] is None


def test_append_and_totals_summary() -> None:
    total: dict = {}
    append(
        total,
        {
            "wall_ms": 1000.0,
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "decode_ms": 500.0,
        },
    )
    append(
        total,
        {
            "wall_ms": 500.0,
            "prompt_tokens": 50,
            "completion_tokens": 5,
            "decode_ms": 250.0,
        },
    )

    assert total["steps"] == 2
    assert total["wall_ms"] == 1500.0
    assert total["prompt_tokens"] == 150.0
    assert total["completion_tokens"] == 15.0

    summary = totals_summary(total)
    assert summary is not None
    assert summary["tokens_per_second"] == 10.0
    assert summary["decode_tps"] == 20.0
    assert totals_summary({}) is None


def test_format_helpers() -> None:
    assert format_duration(None) == "?"
    assert format_duration(250) == "250ms"
    assert format_duration(1500) == "1.5s"
    assert format_duration(65_000) == "1m05s"
    assert format_tokens(None) == "?"
    assert format_tokens(999) == "999"
    assert format_tokens(12_345) == "12.3k"

    line = format_step(
        3,
        {
            "wall_ms": 1200.0,
            "ttft_ms": 300.0,
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "prefill_ms": 200.0,
            "decode_tps": 100.0,
        },
    )
    assert line.startswith("⏱ step 3 · 1.2s")
    assert "100→50 tok" in line
    assert "prefill 200ms" in line
    assert "100 tok/s" in line
    assert "ttft 300ms" in line

    totals = format_totals(
        {
            "steps": 2,
            "wall_ms": 1500.0,
            "prompt_tokens": 150,
            "completion_tokens": 15,
            "tokens_per_second": 10.0,
        }
    )
    assert totals == "⏱ 2 steps · 1.5s · 150→15 tok · avg 10 tok/s"
    assert format_totals(None) is None
