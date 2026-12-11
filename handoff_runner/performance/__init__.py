"""Performance tracking for the app and the local AI.

The package is intentionally light at import time: only the collector owns a
thread, and it is started by :mod:`handoff_runner.web.deps` when the operator
enables tracking. Providers report per-turn token timings through
:func:`emit_timing`, which is a no-op while no collector is running.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

_sink: Callable[[dict[str, Any]], None] | None = None
_lock = threading.Lock()


def set_sink(sink: Callable[[dict[str, Any]], None] | None) -> None:
    """Route provider timing events to the active collector (or clear it)."""
    global _sink
    with _lock:
        _sink = sink


def emit_timing(payload: dict[str, Any]) -> None:
    """Best-effort: never let performance tracking break a model run."""
    sink = _sink
    if sink is None:
        return
    try:
        sink(payload)
    except Exception:  # noqa: BLE001 - telemetry must stay invisible to runs
        pass


__all__ = ["emit_timing", "set_sink"]
