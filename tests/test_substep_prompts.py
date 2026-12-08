"""Tests for per-child prompt files and the child execution environment.

A steps-mode run renders one app-owned prompt file per child under
``data/substeps/run-<id>/``. Child commands read that file through
``HANDOFF_FILE`` and receive the source handoff plus step metadata in extra
``HANDOFF_*`` variables. The directory is scratch data and is removed when the
run ends or when the next manager starts after a restart.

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

THREE_TASKS = """\
# Plan

- [ ] First task
  Details for the first task.
- [ ] Second task
  Details for the second task.
- [ ] Third task
  Details for the third task.
"""


class PromptCaptureProvider(BaseProvider):
    """Reads the child prompt directory while the parent run is active."""

    id = "prompt-capture"
    name = "Prompt capture"
    version = "1.0.0"
    description = "Captures the rendered child prompt files (test only)."
    config_schema = []

    def __init__(self) -> None:
        self.captures: list[dict] = []

    def label(self, options: dict) -> str:
        return "Prompt capture"

    def run(
        self,
        ctx,
        *,
        system_prompt: str = "",
        capture=None,
        read_only: bool = False,
    ) -> ProviderResult:
        directory = config.DATA_DIR / "substeps" / f"run-{ctx.run_id}"
        files = sorted(directory.glob("item-*.md"))
        self.captures.append(
            {
                "directory": directory,
                "files": {
                    path.name: path.read_text(encoding="utf-8") for path in files
                },
                "modes": {
                    path.name: path.stat().st_mode & 0o777 for path in files
                },
            }
        )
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
    manager = RunManager(store, registry)
    try:
        yield SimpleNamespace(
            store=store,
            handoffs=handoffs,
            manager=manager,
            registry=registry,
            tmp=tmp_path,
        )
    finally:
        _wait_idle(manager)
        manager.shutdown()


def _options(
    env,
    *,
    engine: str = "preview",
    extra: dict | None = None,
) -> dict:
    options = {
        "engine": engine,
        "handoff_dir": str(env.handoffs),
        "workdir": str(env.tmp),
        "command_template": "cat {file}",
        "per_file_timeout": 10,
        "stop_on_failure": True,
        "backup_before_run": False,
        "sandbox_runs": False,
        "tool_approval_mode": "auto_safe",
        "plugin_config": {
            "markdown-tasks": {
                "include_completed": "0",
            }
        },
    }
    options.update(extra or {})
    return options


def _queue_file(env, name: str, content: str) -> None:
    (env.handoffs / name).write_text(content, encoding="utf-8")
    env.store.sync_queue(env.handoffs)
    env.store.set_queue_mode(name, "steps")


def _start(env, filenames, **kwargs):
    snapshot = env.manager.start(filenames, _options(env, **kwargs))
    _wait_idle(env.manager)
    return snapshot


def _children(run: dict) -> list[dict]:
    return [item for item in run["items"] if item.get("parent_id") is not None]


def test_three_task_run_writes_one_prompt_per_child(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    provider = PromptCaptureProvider()
    env.registry.providers[provider.id] = provider
    try:
        snapshot = _start(
            env,
            ["plan.md"],
            engine=provider.id,
            extra={"plugin.prompt-capture.enabled": "1"},
        )
    finally:
        env.registry.providers.pop(provider.id, None)

    run = snapshot["run"]
    children = _children(run)
    assert len(children) == 3
    # Every child executes once and sees the same rendered prompt directory.
    assert len(provider.captures) == 3

    capture = provider.captures[0]
    expected = {f"item-{child['id']}.md" for child in children}
    assert set(capture["files"]) == expected
    assert set(capture["modes"].values()) == {0o600}
    assert all(
        other["files"] == capture["files"]
        and other["modes"] == capture["modes"]
        for other in provider.captures[1:]
    )

    by_id = {child["id"]: child for child in children}
    for name, content in capture["files"].items():
        child_id = int(name.removeprefix("item-").removesuffix(".md"))
        child = by_id[child_id]
        position = child["step_index"]
        title = child["title"]
        body = f"Details for the {title.lower()}."
        assert content.startswith(f"# {title}\n")
        assert body in content
        # Only this task is rendered, not the whole source document.
        assert "# Plan" not in content
        for other in children:
            if other["id"] != child_id:
                assert other["title"] not in content
        assert f"task {position} of 3" in content


def test_child_command_receives_provenance_environment(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    snapshot = _start(env, ["plan.md"])
    run = snapshot["run"]
    child = _children(run)[0]

    prompt_path = env.manager._leaf_path(child, env.handoffs, run["id"])
    assert prompt_path == env.manager._substep_prompt_path(run["id"], child["id"])

    captured: list[str] = []
    command = (
        "printf '%s\\n' \"$HANDOFF_FILE\" \"$HANDOFF_STEP_INDEX\" "
        "\"$HANDOFF_STEP_TITLE\" \"$HANDOFF_PARENT_FILE\""
    )
    status, exit_code, note = env.manager._execute_process(
        child,
        command,
        env.tmp,
        10,
        prompt_path,
        engine="cli",
        options=_options(env),
        capture=captured,
    )
    assert (status, exit_code, note) == ("success", 0, None)
    assert [line.rstrip("\n") for line in captured] == [
        str(prompt_path),
        str(child["step_index"]),
        child["title"],
        str(env.handoffs / child["filename"]),
    ]


def test_prompt_directory_is_removed_when_the_run_ends(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    snapshot = _start(env, ["plan.md"])
    run_id = snapshot["run"]["id"]

    assert not (config.DATA_DIR / "substeps" / f"run-{run_id}").exists()


def test_leftover_prompt_directories_are_removed_on_startup(env):
    leftover = config.DATA_DIR / "substeps" / "run-999" / "item-1.md"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("stale prompt\n", encoding="utf-8")

    manager = RunManager(env.store, env.registry)
    try:
        assert not leftover.exists()
        assert not leftover.parent.exists()
        assert not (config.DATA_DIR / "substeps").exists()
    finally:
        manager.shutdown()
