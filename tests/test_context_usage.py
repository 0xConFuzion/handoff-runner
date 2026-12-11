"""Context-usage reporting for the runner view and the performance log.

Every engine must keep working: the local llama.cpp engine contributes token
usage, a window, and KV-cache fill; the OpenAI-compatible engine contributes
tokens only; engines with no telemetry report nothing and must never raise.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from handoff_runner.agent.chat import ChatResult
from handoff_runner.performance import set_sink
from handoff_runner.plugin_api import ProviderContext
from handoff_runner.providers import agent_runner
from handoff_runner.providers.agent_runner import (
    context_payload,
    context_window,
    kv_cache_pct,
    run_agent_loop,
)


class FakeLlama:
    def __init__(self, state: str = "running", port: int = 8090) -> None:
        self._status = {"state": state, "port": port}

    def status(self) -> dict[str, Any]:
        return dict(self._status)


def _ctx(tmp_path: Path, **options: Any) -> tuple[ProviderContext, list[dict]]:
    handoff = tmp_path / "task.md"
    handoff.write_text("# Do the thing\n", encoding="utf-8")
    contexts: list[dict] = []
    base_options = {"local_max_steps": 2}
    base_options.update(options)
    ctx = ProviderContext(
        run_id=7,
        item={"id": 3, "filename": handoff.name},
        path=handoff,
        workdir=tmp_path,
        options=base_options,
        stop_event=threading.Event(),
        llama=FakeLlama(),
        log=lambda _text, _stream="stdout": None,
        process_runner=lambda *_a, **_k: ("success", 0, None),
        emit_context=contexts.append,
    )
    return ctx, contexts


# -- capability detection ----------------------------------------------------
def test_context_window_only_for_the_local_engine() -> None:
    assert context_window({"engine": "local", "llama_ctx": "32768"}) == 32768
    assert context_window({"engine": "local", "llama_ctx": 8192}) == 8192
    # Every settings map carries llama_ctx; non-local engines must ignore it.
    assert context_window({"engine": "api", "llama_ctx": "32768"}) is None
    assert context_window({"engine": "opencode", "llama_ctx": "32768"}) is None
    assert context_window({"engine": "local", "llama_ctx": "0"}) is None
    assert context_window({"engine": "local", "llama_ctx": "nope"}) is None
    assert context_window({}) is None


def test_kv_cache_is_local_only_and_never_raises(tmp_path, monkeypatch) -> None:
    calls: list[int] = []

    def metrics(port):
        calls.append(port)
        return {"kv_cache": 0.25}

    monkeypatch.setattr(agent_runner.probes, "llama_metrics", metrics)

    local, _ = _ctx(tmp_path, engine="local", llama_ctx="8192")
    assert kv_cache_pct(local) == 25.0
    assert calls == [8090]

    api, _ = _ctx(tmp_path, engine="api", llama_ctx="8192")
    assert kv_cache_pct(api) is None
    assert calls == [8090]  # the probe never ran for a non-local engine

    # A stopped or missing server is simply unavailable.
    local.llama = FakeLlama(state="stopped")
    assert kv_cache_pct(local) is None

    local.llama = None
    assert kv_cache_pct(local) is None

    broken, _ = _ctx(tmp_path, engine="local")

    def boom(_port):
        raise OSError("metrics unreachable")

    monkeypatch.setattr(agent_runner.probes, "llama_metrics", boom)
    assert kv_cache_pct(broken) is None


def test_kv_cache_clamps_and_ignores_bad_values(tmp_path, monkeypatch) -> None:
    local, _ = _ctx(tmp_path, engine="local")
    for value, expected in ((1.5, 100.0), (-0.2, None), (True, None), ("junk", None)):
        monkeypatch.setattr(
            agent_runner.probes, "llama_metrics", lambda _port, value=value: {"kv_cache": value}
        )
        assert kv_cache_pct(local) == expected


# -- payload shape -----------------------------------------------------------
def test_context_payload_uses_tokens_and_optional_window(tmp_path) -> None:
    ctx, _ = _ctx(tmp_path, engine="local")

    payload = context_payload(
        ctx,
        step=2,
        model="qwen",
        role="code",
        timing={"context_tokens": 1200},
        window=8192,
        kv_pct=40.0,
    )
    assert payload == {
        "run_id": 7,
        "item_id": 3,
        "step": 2,
        "model": "qwen",
        "role": "code",
        "context_tokens": 1200,
        "context_window": 8192,
        "kv_cache_pct": 40.0,
    }


def test_context_payload_falls_back_to_prompt_plus_completion(tmp_path) -> None:
    ctx, _ = _ctx(tmp_path, engine="api")

    payload = context_payload(
        ctx,
        step=1,
        model="m",
        role="code",
        timing={"prompt_tokens": 900, "completion_tokens": 100},
        window=None,
        kv_pct=None,
    )
    assert payload is not None
    assert payload["context_tokens"] == 1000
    assert payload["context_window"] is None
    assert payload["kv_cache_pct"] is None


def test_context_payload_is_none_without_any_data(tmp_path) -> None:
    ctx, _ = _ctx(tmp_path, engine="opencode")
    assert context_payload(
        ctx, step=1, model="", role="code", timing={}, window=None, kv_pct=None
    ) is None
    # KV alone is still useful (local engine without token usage).
    payload = context_payload(
        ctx, step=1, model="", role="code", timing={}, window=None, kv_pct=12.5
    )
    assert payload is not None and payload["context_tokens"] is None


# -- end to end through the agent loop ---------------------------------------
class _Client:
    def __init__(self, timing: dict[str, Any]) -> None:
        self.timing = timing

    def stream(self, messages, **_kwargs) -> ChatResult:
        return ChatResult(content="Done.", timing=self.timing)


def test_local_agent_loop_emits_context_and_timing(tmp_path, monkeypatch) -> None:
    ctx, contexts = _ctx(tmp_path, engine="local", llama_ctx="4096")
    monkeypatch.setattr(
        agent_runner.probes, "llama_metrics", lambda _port: {"kv_cache": 0.4}
    )
    timings: list[dict] = []
    set_sink(timings.append)
    try:
        result = run_agent_loop(
            ctx,
            _Client(
                {
                    "wall_ms": 12.0,
                    "prompt_tokens": 900,
                    "completion_tokens": 100,
                    "context_tokens": 1000,
                }
            ),
        )
    finally:
        set_sink(None)

    assert result.status == "success"
    assert contexts[-1]["context_tokens"] == 1000
    assert contexts[-1]["context_window"] == 4096
    assert contexts[-1]["kv_cache_pct"] == 40.0
    assert timings[-1]["context_tokens"] == 1000
    assert timings[-1]["context_window"] == 4096
    assert timings[-1]["kv_cache_pct"] == 40.0


def test_api_agent_loop_reports_tokens_without_window(tmp_path, monkeypatch) -> None:
    ctx, contexts = _ctx(tmp_path, engine="api", llama_ctx="4096")
    monkeypatch.setattr(
        agent_runner.probes, "llama_metrics", lambda _port: {"kv_cache": 0.4}
    )
    set_sink(lambda _payload: None)
    try:
        result = run_agent_loop(
            ctx,
            _Client(
                {
                    "wall_ms": 8.0,
                    "prompt_tokens": 300,
                    "completion_tokens": 20,
                    "context_tokens": 320,
                }
            ),
        )
    finally:
        set_sink(None)

    assert result.status == "success"
    assert contexts[-1]["context_tokens"] == 320
    assert contexts[-1]["context_window"] is None
    assert contexts[-1]["kv_cache_pct"] is None


def test_engine_without_usage_emits_nothing(tmp_path) -> None:
    ctx, contexts = _ctx(tmp_path, engine="opencode")
    set_sink(lambda _payload: None)
    try:
        result = run_agent_loop(ctx, _Client({"wall_ms": 5.0}))
    finally:
        set_sink(None)

    assert result.status == "success"
    assert contexts == []


def test_report_context_is_optional(tmp_path) -> None:
    """A provider context without the callback stays a silent no-op."""
    handoff = tmp_path / "task.md"
    handoff.write_text("x", encoding="utf-8")
    ctx = ProviderContext(
        run_id=1,
        item={"id": 1},
        path=handoff,
        workdir=tmp_path,
        options={"engine": "cli"},
        stop_event=threading.Event(),
        llama=None,
        log=lambda *_a: None,
        process_runner=lambda *_a, **_k: ("success", 0, None),
    )
    ctx.report_context({"context_tokens": 1})  # must not raise


# -- runner snapshot ---------------------------------------------------------
def test_manager_broadcasts_and_snapshots_context(tmp_path, monkeypatch) -> None:
    from handoff_runner import config
    from handoff_runner.runner import RunManager
    from handoff_runner.store import Store

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    manager = RunManager(Store(tmp_path / "app.db"), None)
    subscription = manager.subscribe()
    assert subscription is not None
    try:
        payload = {
            "run_id": 9,
            "item_id": 4,
            "step": 1,
            "model": "qwen",
            "role": "code",
            "context_tokens": 1500,
            "context_window": 4096,
            "kv_cache_pct": 37.0,
        }
        manager._emit_context(payload)
        message = subscription.get_nowait()
    finally:
        manager.unsubscribe(subscription)

    assert message["event"] == "context"
    assert message["data"] == payload
    assert manager.snapshot()["context"] == payload

