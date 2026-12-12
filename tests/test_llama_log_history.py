"""Tests for persisting llama-server output as run history.

The managed llama.cpp engine reads its child process output on a background
thread. These tests feed that path directly through the same sink the runner
wires up, without launching a real model server.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from handoff_runner import config
from handoff_runner.engines.llamacpp import LlamaServer
from handoff_runner.llama_log_analysis import analyze_llama_logs
from handoff_runner.plugin_api import BaseProvider, ProviderResult
from handoff_runner.runner import RunManager
from handoff_runner.store import Store


def test_llama_server_lines_reach_the_sink_redacted_by_ansi_only() -> None:
    published: list[tuple[str, dict]] = []
    lines: list[str] = []
    server = LlamaServer(
        lambda event, data: published.append((event, data)),
        line_sink=lines.append,
    )

    server._append_log("\x1b[31merror loading model\x1b[0m\n")
    server._append_log("\x00")
    server._append_log("main: server is listening\n")

    assert lines == ["error loading model", "main: server is listening"]
    assert [event for event, _ in published] == ["llama_log", "llama_log"]
    assert server.status()["logs"] == ["error loading model", "main: server is listening"]


def test_sink_failure_does_not_break_the_reader() -> None:
    lines: list[str] = []

    def exploding_sink(text: str) -> None:
        lines.append(text)
        raise RuntimeError("sink failed")

    server = LlamaServer(lambda *_args: None, line_sink=exploding_sink)
    server._append_log("still readable")

    assert lines == ["still readable"]
    assert server.status()["logs"] == ["still readable"]


class EmittingProvider(BaseProvider):
    """Emits llama-server lines from inside a real run."""

    id = "emitting"
    name = "Emitting provider"
    version = "1.0.0"
    description = "Writes llama-server log lines through the engine (test only)."
    config_schema = []

    def __init__(self, lines: list[str], outcome: str = "success") -> None:
        self.lines = lines
        self.outcome = outcome

    def label(self, options: dict) -> str:
        return "Emitting provider"

    def run(
        self,
        ctx,
        *,
        system_prompt: str = "",
        capture=None,
        read_only: bool = False,
    ) -> ProviderResult:
        for line in self.lines:
            ctx.llama._append_log(line)
        return ProviderResult(self.outcome, 0 if self.outcome == "success" else 1)


class FakeRegistry:
    def __init__(self, provider: EmittingProvider) -> None:
        self._provider = provider

    def provider(self, engine: str):
        return self._provider if engine == self._provider.id else None

    def provider_enabled(self, engine: str, options: dict) -> bool:
        return engine == self._provider.id

    def secret_keys(self) -> set[str]:
        return set()

    def enabled_workflows(self, options: dict) -> list:
        return []

    def workflow_config(self, workflow_id: str, options: dict) -> dict:
        return {}


def _wait_idle(manager: RunManager, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if manager.snapshot()["state"] == "idle":
            thread = manager._thread
            if thread is not None:
                thread.join(timeout=max(0.05, deadline - time.monotonic()))
            return
        time.sleep(0.01)
    raise AssertionError("run did not finish")


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    workdir = tmp_path / "work"
    workdir.mkdir()
    (handoffs / "one.md").write_text("# one\n", encoding="utf-8")
    provider = EmittingProvider(
        [
            "llama_model_loader: loaded meta data",
            "\x1b[31mCUDA error: out of memory\x1b[0m",
            "failed to allocate KV cache",
            "main: server is listening on 127.0.0.1:8090",
        ]
    )
    manager = RunManager(store, FakeRegistry(provider))
    try:
        yield {
            "store": store,
            "manager": manager,
            "handoffs": handoffs,
            "workdir": workdir,
            "provider": provider,
        }
    finally:
        _wait_idle(manager)
        manager.shutdown()


def _options(env: dict) -> dict:
    return {
        "engine": env["provider"].id,
        "handoff_dir": str(env["handoffs"]),
        "workdir": str(env["workdir"]),
        "per_file_timeout": 10,
        "stop_on_failure": True,
        "backup_before_run": False,
        "sandbox_runs": False,
        "tool_approval_mode": "auto_safe",
    }


def _run(env: dict) -> int:
    snapshot = env["manager"].start(["one.md"], _options(env))
    _wait_idle(env["manager"])
    return snapshot["run"]["id"]


def test_run_history_keeps_llama_server_lines(env) -> None:
    run_id = _run(env)

    logs = env["store"].get_stream_logs(run_id, "llama")

    assert [log["text"] for log in logs] == [
        "llama_model_loader: loaded meta data",
        "CUDA error: out of memory",
        "failed to allocate KV cache",
        "main: server is listening on 127.0.0.1:8090",
    ]
    assert {log["stream"] for log in logs} == {"llama"}
    assert all(log["item_id"] is not None for log in logs)


def test_history_capture_can_be_disabled(env) -> None:
    env["store"].set_settings({"llama_log_history": "0"})

    run_id = _run(env)

    assert env["store"].get_stream_logs(run_id, "llama") == []


def test_history_capture_respects_the_line_cap(env) -> None:
    env["store"].set_settings({"llama_log_max_lines": "2"})

    run_id = _run(env)

    logs = env["store"].get_stream_logs(run_id, "llama")

    assert [log["text"] for log in logs] == [
        "llama_model_loader: loaded meta data",
        "CUDA error: out of memory",
    ]


def test_failed_model_load_is_detected_in_history(env) -> None:
    env["provider"].lines = [
        "llama_model_loader: failed to load model from bad.gguf",
        "llama-server stopped unexpectedly (exit code 1).",
    ]
    env["provider"].outcome = "failed"

    run_id = _run(env)

    logs = env["store"].get_stream_logs(run_id, "llama")
    categories = [issue["category"] for issue in analyze_llama_logs(logs)]

    assert categories == ["model_load", "server_exit"]


def test_llama_lines_outside_a_run_are_not_persisted(env) -> None:
    manager = env["manager"]

    manager._on_llama_line("CUDA error: outside a run")

    assert env["store"].list_runs() == []
