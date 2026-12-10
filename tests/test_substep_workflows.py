"""Workflow execution for parent and child handoffs.

With the bundled ``plan-then-code`` workflow enabled, every leaf runs a
read-only planning pass followed by a coding pass. A child's generated plan is
scratch data written under ``data/substeps/run-<id>/plans/`` and is executed
immediately, while a top-level plan is written to the handoff folder and queued
disabled for later review.

Every test builds its own database and app-data directory under pytest's temp
directory; no project data is touched.
"""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from handoff_runner import config
from handoff_runner.plugin_api import BaseProvider, ProviderResult
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.runner import RunManager
from handoff_runner.store import Store

ROOT = Path(__file__).resolve().parents[1]

TWO_TASKS = """\
# Plan

- [ ] Alpha task
  Details for the alpha task.
- [ ] Beta task
  Details for the beta task.
"""

SINGLE = "# Single handoff\n"


class WorkflowRecordingProvider(BaseProvider):
    """Records the planning and coding passes without spawning processes."""

    id = "workflow-recording"
    name = "Workflow recording provider"
    version = "1.0.0"
    description = "Records workflow passes for tests (test only)."
    model_key = "test_model"
    plan_model_key = "test_plan_model"
    config_schema = []

    def __init__(self) -> None:
        self.plan_calls: list[dict] = []
        self.code_calls: list[dict] = []
        self.plan_text = "# Generated plan\n\nDo the work.\n"

    def label(self, options: dict) -> str:
        return "Workflow recording provider"

    def run(
        self,
        ctx,
        *,
        system_prompt: str = "",
        capture=None,
        read_only: bool = False,
    ) -> ProviderResult:
        entry = {
            "filename": ctx.item["filename"],
            "step_index": ctx.item.get("step_index"),
            "model": ctx.options.get("test_model", ""),
            "path": ctx.path,
            "exists": ctx.path.exists(),
            "text": (
                ctx.path.read_text(encoding="utf-8", errors="replace")
                if ctx.path.is_file()
                else ""
            ),
        }
        if read_only:
            self.plan_calls.append(entry)
            if capture is not None:
                capture.append(self.plan_text)
        else:
            self.code_calls.append(entry)
        return ProviderResult("success", 0)


@pytest.fixture(scope="module")
def registry() -> PluginRegistry:
    registry = PluginRegistry(ROOT / "plugins")
    assert registry.errors == []
    return registry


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
def env(tmp_path, registry, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    provider = WorkflowRecordingProvider()
    registry.providers[provider.id] = provider
    manager = RunManager(store, registry)
    try:
        yield SimpleNamespace(
            store=store,
            handoffs=handoffs,
            manager=manager,
            provider=provider,
            tmp=tmp_path,
        )
    finally:
        _wait_idle(manager)
        registry.providers.pop(provider.id, None)
        manager.shutdown()


def _options(env) -> dict:
    return {
        "engine": env.provider.id,
        "handoff_dir": str(env.handoffs),
        "workdir": str(env.tmp),
        "per_file_timeout": 10,
        "stop_on_failure": True,
        "backup_before_run": False,
        "sandbox_runs": False,
        "tool_approval_mode": "auto_safe",
        "plan_then_code": "1",
        "plugin.workflow-recording.enabled": "1",
        "data_dir": str(config.DATA_DIR),
        "plugin_config": {
            "markdown-tasks": {
                "include_completed": "0",
            }
        },
    }


def _queue_file(env, name: str, content: str, *, mode: str) -> None:
    (env.handoffs / name).write_text(content, encoding="utf-8")
    env.store.sync_queue(env.handoffs)
    env.store.set_queue_mode(name, mode)


def _start(env, filenames):
    snapshot = env.manager.start(filenames, _options(env))
    _wait_idle(env.manager)
    return snapshot


def test_child_plans_run_plan_and_code_pass_per_child(env):
    _queue_file(env, "plan.md", TWO_TASKS, mode="steps")

    snapshot = _start(env, ["plan.md"])
    run_id = snapshot["run"]["id"]

    assert sorted(
        call["step_index"] for call in env.provider.plan_calls
    ) == [1, 2]
    assert sorted(
        call["step_index"] for call in env.provider.code_calls
    ) == [1, 2]

    plan_dir = config.DATA_DIR / "substeps" / f"run-{run_id}" / "plans"
    paths = [call["path"] for call in env.provider.code_calls]
    assert len(set(paths)) == 2
    for call in env.provider.code_calls:
        # The coding pass received the generated plan, not the child prompt.
        assert call["exists"] is True
        assert call["path"].parent == plan_dir
        assert call["path"].name.startswith("plan-")
        assert env.provider.plan_text.strip() in call["text"]
        assert "# Code handoff" in call["text"]


def test_child_plan_files_do_not_enter_the_queue(env):
    _queue_file(env, "plan.md", TWO_TASKS, mode="steps")
    before = [row["filename"] for row in env.store.get_queue()]

    _start(env, ["plan.md"])

    after = [row["filename"] for row in env.store.get_queue()]
    assert after == before
    assert not any(name.startswith("plan-") for name in after)


def test_top_level_plan_is_written_to_handoffs_and_queued_disabled(env):
    _queue_file(env, "single.md", SINGLE, mode="single")

    _start(env, ["single.md"])

    assert len(env.provider.plan_calls) == 1
    assert len(env.provider.code_calls) == 1
    plan_path = env.provider.code_calls[0]["path"]
    assert env.provider.code_calls[0]["exists"] is True
    assert plan_path.parent == env.handoffs
    assert plan_path.name.startswith("plan-")

    rows = {row["filename"]: row for row in env.store.get_queue()}
    assert plan_path.name in rows
    assert rows[plan_path.name]["enabled"] is False
    assert rows["single.md"]["enabled"] is True


def test_plan_pass_uses_the_configured_plan_model(env):
    _queue_file(env, "single.md", SINGLE, mode="single")

    options = _options(env)
    options.update(
        {
            "test_model": "coder-big.gguf",
            "test_plan_model": "planner-small.gguf",
        }
    )
    env.manager.start(["single.md"], options)
    _wait_idle(env.manager)

    assert env.provider.plan_calls[0]["model"] == "planner-small.gguf"
    assert env.provider.code_calls[0]["model"] == "coder-big.gguf"


def test_plan_pass_falls_back_to_the_run_model(env):
    _queue_file(env, "single.md", SINGLE, mode="single")

    options = _options(env)
    options.update({"test_model": "coder-big.gguf", "test_plan_model": ""})
    env.manager.start(["single.md"], options)
    _wait_idle(env.manager)

    assert env.provider.plan_calls[0]["model"] == "coder-big.gguf"
    assert env.provider.code_calls[0]["model"] == "coder-big.gguf"
