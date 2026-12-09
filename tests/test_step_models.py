"""Per-step model resolution and application tests.

Step 08 lets a queue file and each parsed sub-step override the model chosen in
Settings. The queue stores only overrides (an empty value means "use the
Settings model"), while every run item records the effective model that ran.

Every test builds its own database, handoff folder, and data directory under
pytest's temp directory; no project data is touched.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from handoff_runner import config, task_import
from handoff_runner.plugin_api import BaseProvider, ProviderResult
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.runner import RunManager, RunnerError
from handoff_runner.store import Store

from auth_util import authenticate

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


class CapturingProvider(BaseProvider):
    """Records the ``api_model`` every leaf actually receives."""

    id = "model-capture"
    name = "Model capture"
    version = "1.0.0"
    description = "Captures per-step model options (test only)."
    model_key = "api_model"
    config_schema = []

    def __init__(self) -> None:
        self.models: list[str] = []
        self.options: list[dict] = []

    def label(self, options: dict) -> str:
        return "Model capture"

    def run(
        self,
        ctx,
        *,
        system_prompt: str = "",
        capture=None,
        read_only: bool = False,
    ) -> ProviderResult:
        self.models.append(str(ctx.options.get("api_model") or ""))
        self.options.append(dict(ctx.options))
        return ProviderResult("success", 0)


class NoModelProvider(CapturingProvider):
    """A provider without a model option; overrides must be ignored."""

    id = "no-model"
    name = "No model"
    description = "Has no model setting (test only)."
    model_key = ""


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    registry = PluginRegistry(ROOT / "plugins")
    assert registry.errors == []
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    workdir = tmp_path / "work"
    workdir.mkdir()

    provider = CapturingProvider()
    plain = NoModelProvider()
    registry.providers[provider.id] = provider
    registry.providers[plain.id] = plain
    manager = RunManager(store, registry)
    try:
        yield SimpleNamespace(
            store=store,
            handoffs=handoffs,
            workdir=workdir,
            manager=manager,
            provider=provider,
            plain=plain,
            registry=registry,
            tmp=tmp_path,
        )
    finally:
        _wait_idle(manager)
        registry.providers.pop(provider.id, None)
        registry.providers.pop(plain.id, None)
        manager.shutdown()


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


def _options(
    env,
    *,
    engine: str | None = None,
    enable_step_models: bool = False,
    global_model: str = "global-model",
) -> dict:
    engine = engine or env.provider.id
    return {
        "engine": engine,
        "handoff_dir": str(env.handoffs),
        "workdir": str(env.workdir),
        "per_file_timeout": 10,
        "stop_on_failure": True,
        "backup_before_run": False,
        "sandbox_runs": False,
        "tool_approval_mode": "auto_safe",
        "api_model": global_model,
        "enable_step_models": enable_step_models,
        f"plugin.{engine}.enabled": "1",
        "plugin_config": {
            "markdown-tasks": {
                "include_completed": "0",
            }
        },
    }


def _queue_file(env, name: str, content: str, *, mode: str = "steps") -> None:
    (env.handoffs / name).write_text(content, encoding="utf-8")
    env.store.sync_queue(env.handoffs)
    env.store.set_queue_mode(name, mode)


def _step_keys(env, name: str) -> list[str]:
    text = (env.handoffs / name).read_text(encoding="utf-8")
    importer = env.registry.importer("markdown-tasks")
    source = task_import.source_from_text(text, name)
    tasks, _ = task_import.parse_tasks(
        importer, {"include_completed": "0"}, source, None
    )
    return [task_import.step_key(task) for task in tasks]


def _start(env, filenames, options: dict) -> dict:
    snapshot = env.manager.start(filenames, options)
    _wait_idle(env.manager)
    return snapshot


def _items(env, run_id: int) -> tuple[list[dict], list[dict]]:
    persisted = env.store.get_run(run_id, include_logs=False)
    parents = [item for item in persisted["items"] if item["parent_id"] is None]
    children = [item for item in persisted["items"] if item["parent_id"] is not None]
    return parents, children


def test_toggle_off_ignores_stored_overrides_and_records_global_model(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    keys = _step_keys(env, "plan.md")
    env.store.set_queue_model("plan.md", "parent-override")
    env.store.set_queue_step_model("plan.md", keys[0], "child-override")

    snapshot = _start(
        env,
        ["plan.md"],
        _options(env, enable_step_models=False, global_model="global-model"),
    )

    assert env.provider.models == ["global-model"] * 3
    parents, children = _items(env, snapshot["run"]["id"])
    assert parents[0]["model"] == "global-model"
    assert [child["model"] for child in children] == ["global-model"] * 3

    # Turning the feature off never deletes the stored overrides.
    entry = env.store.get_queue_entry("plan.md")
    assert entry["model"] == "parent-override"
    assert entry["step_models"][keys[0]] == {
        "model": "child-override",
        "engine": "",
    }


def test_toggle_on_parent_override_applies_to_all_children_and_single_files(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    _queue_file(env, "single.md", "# Single\n", mode="single")
    env.store.set_queue_model("plan.md", "parent-model")
    env.store.set_queue_model("single.md", "single-model")

    snapshot = _start(
        env,
        ["plan.md", "single.md"],
        _options(env, enable_step_models=True, global_model="global-model"),
    )

    assert env.provider.models == ["parent-model"] * 3 + ["single-model"]
    parents, children = _items(env, snapshot["run"]["id"])
    by_name = {item["filename"]: item for item in parents}
    assert by_name["plan.md"]["model"] == "parent-model"
    assert by_name["single.md"]["model"] == "single-model"
    assert [child["model"] for child in children] == ["parent-model"] * 3


def test_child_override_wins_over_parent_override(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    keys = _step_keys(env, "plan.md")
    env.store.set_queue_model("plan.md", "parent-model")
    env.store.set_queue_step_model("plan.md", keys[1], "child-model")

    snapshot = _start(
        env,
        ["plan.md"],
        _options(env, enable_step_models=True, global_model="global-model"),
    )

    assert env.provider.models == ["parent-model", "child-model", "parent-model"]
    _, children = _items(env, snapshot["run"]["id"])
    assert [child["model"] for child in children] == [
        "parent-model",
        "child-model",
        "parent-model",
    ]


def test_build_command_substitutes_the_model_placeholder(tmp_path):
    from handoff_runner.providers.common import build_command

    handoff = tmp_path / "x.md"
    handoff.write_text("hi", encoding="utf-8")

    command = build_command("tool --model {model} {file}", handoff, tmp_path, "my model")

    assert "--model 'my model'" in command
    assert str(handoff) in command


def test_cli_provider_receives_step_model_through_template(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    keys = _step_keys(env, "plan.md")
    env.store.set_queue_step_model("plan.md", keys[1], "cli-step-model")

    options = _options(
        env, engine="cli", enable_step_models=True, global_model="unused"
    )
    options["command_template"] = "printf 'model=%s\\n' {model}"
    options["cli_model"] = "cli-global"
    _start(env, ["plan.md"], options)

    texts = [entry["text"] for entry in env.manager.snapshot()["logs"]]
    assert "model=cli-global" in texts
    assert "model=cli-step-model" in texts


def test_engine_without_model_key_ignores_overrides(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    keys = _step_keys(env, "plan.md")
    env.store.set_queue_model("plan.md", "parent-override")
    env.store.set_queue_step_model("plan.md", keys[0], "child-override")

    snapshot = _start(
        env,
        ["plan.md"],
        _options(
            env,
            engine=env.plain.id,
            enable_step_models=True,
            global_model="global-model",
        ),
    )

    # The provider has no model key, so its options are untouched and the
    # overrides never reach it.
    assert env.plain.models == ["global-model"] * 3
    parents, children = _items(env, snapshot["run"]["id"])
    assert parents[0]["model"] == ""
    assert [child["model"] for child in children] == [""] * 3


def test_step_model_saved_for_another_engine_is_ignored(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    keys = _step_keys(env, "plan.md")
    env.store.set_queue_step_model(
        "plan.md", keys[0], "other-engine-model", engine="some-other"
    )
    env.store.set_queue_step_model(
        "plan.md", keys[1], "matching-model", engine=env.provider.id
    )

    _start(
        env,
        ["plan.md"],
        _options(env, enable_step_models=True, global_model="global-model"),
    )

    assert env.provider.models == [
        "global-model",
        "matching-model",
        "global-model",
    ]
    texts = [entry["text"] for entry in env.manager.snapshot()["logs"]]
    assert any("ignoring model" in text and "some-other" in text for text in texts)


def test_parent_model_saved_for_another_engine_is_ignored(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    env.store.set_queue_model("plan.md", "opencode-model", engine="opencode")

    _start(
        env,
        ["plan.md"],
        _options(env, enable_step_models=True, global_model="global-model"),
    )

    assert env.provider.models == ["global-model"] * 3


def test_only_steps_runs_a_single_selected_step(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    keys = _step_keys(env, "plan.md")

    snapshot = env.manager.start(
        ["plan.md"],
        _options(env, enable_step_models=True, global_model="global-model"),
        only_steps={"plan.md": {keys[1]: "retry-model"}},
    )
    _wait_idle(env.manager)

    # Exactly one step ran, with the model preserved from the failed attempt.
    assert env.provider.models == ["retry-model"]
    persisted = env.store.get_run(snapshot["run"]["id"], include_logs=False)
    children = [item for item in persisted["items"] if item["parent_id"] is not None]
    assert len(children) == 1
    assert children[0]["step_key"] == keys[1]
    assert children[0]["title"] == "Second task"
    assert children[0]["model"] == "retry-model"


def test_only_steps_accepts_a_step_index_fallback(env):
    _queue_file(env, "plan.md", THREE_TASKS)

    snapshot = env.manager.start(
        ["plan.md"],
        _options(env),
        only_steps={"plan.md": {"#2": "indexed-model"}},
    )
    _wait_idle(env.manager)

    assert env.provider.models == ["indexed-model"]
    persisted = env.store.get_run(snapshot["run"]["id"], include_logs=False)
    children = [item for item in persisted["items"] if item["parent_id"] is not None]
    assert [child["title"] for child in children] == ["Second task"]


def test_only_steps_with_a_missing_key_fails_the_start(env):
    _queue_file(env, "plan.md", THREE_TASKS)

    with pytest.raises(RunnerError, match="None of the selected steps"):
        env.manager.start(
            ["plan.md"],
            _options(env),
            only_steps={"plan.md": {"f" * 16: ""}},
        )

    assert env.manager.snapshot()["state"] == "idle"


def test_provider_receives_the_overridden_option(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    keys = _step_keys(env, "plan.md")
    env.store.set_queue_step_model("plan.md", keys[0], "step-model")

    _start(
        env,
        ["plan.md"],
        _options(env, enable_step_models=True, global_model="global-model"),
    )

    assert env.provider.options[0]["api_model"] == "step-model"
    assert env.provider.options[1]["api_model"] == "global-model"


def test_overlong_override_is_rejected_at_start(env):
    _queue_file(env, "plan.md", THREE_TASKS)
    env.store.set_queue_model("plan.md", "m" * 201)

    with pytest.raises(RunnerError):
        env.manager.start(
            ["plan.md"],
            _options(env, enable_step_models=True, global_model="global-model"),
        )


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module

    handoffs = tmp_path / "handoffs"
    handoffs.mkdir(parents=True, exist_ok=True)
    app_module.store.set_settings(
        {"handoff_dir": str(handoffs), "workdir": str(tmp_path), "engine": "preview"}
    )
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, handoffs
    sys.modules.pop("app", None)


def test_queue_api_rejects_a_model_longer_than_200_characters(client):
    test_client, _app, handoffs = client
    (handoffs / "plan.md").write_text("# Plan\n", encoding="utf-8")
    test_client.post("/api/queue/rescan")

    response = test_client.post(
        "/api/queue/model",
        json={"filename": "plan.md", "model": "m" * 201},
    )

    assert response.status_code == 400
    assert response.is_json
    entry = _app.store.get_queue_entry("plan.md")
    assert entry["model"] == ""
