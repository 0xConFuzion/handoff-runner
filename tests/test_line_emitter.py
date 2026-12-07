"""Unit tests for LineEmitter partial (token-level) streaming."""
from __future__ import annotations

from handoff_runner.providers.common import LineEmitter


def test_partial_contains_full_buffer() -> None:
    lines, partials = [], []
    emitter = LineEmitter(
        lambda text, stream="stdout": lines.append(text),
        None,
        on_partial=partials.append,
        partial_interval=0.0,
    )
    emitter.feed("hel")
    emitter.feed("lo")
    assert partials == ["hel", "hello"]
    assert lines == []


def test_newline_commits_and_resets_partial() -> None:
    lines, partials = [], []
    emitter = LineEmitter(
        lambda text, stream="stdout": lines.append(text),
        None,
        on_partial=partials.append,
        partial_interval=0.0,
    )
    emitter.feed("hello\nwor")
    assert lines == ["hello"]
    assert partials[-1] == "wor"
    emitter.finish()
    assert lines == ["hello", "wor"]


def test_throttle_limits_partials() -> None:
    partials = []
    emitter = LineEmitter(
        lambda text, stream="stdout": None,
        None,
        on_partial=partials.append,
        partial_interval=10.0,
    )
    emitter.feed("a")
    emitter.feed("b")
    assert partials == ["a"]


def test_without_partial_callback_long_buffer_is_flushed() -> None:
    lines = []
    emitter = LineEmitter(lambda text, stream="stdout": lines.append(text), None)
    emitter.feed("x" * 241)
    assert lines == ["x" * 241]
