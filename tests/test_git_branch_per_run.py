"""The bundled git-branch-per-run workflow plugin.

Every run gets one branch named ``<prefix>run-<run_id>-<slug>``. The tests use
a throwaway git repository under pytest's temp directory.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from handoff_runner.plugin_api import WorkflowContext
from handoff_runner.plugin_registry import PluginRegistry

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")

pytestmark = pytest.mark.skipif(GIT is None, reason="git is required")


@pytest.fixture(scope="module")
def workflow():
    registry = PluginRegistry(ROOT / "plugins")
    assert registry.errors == []
    source = registry.workflow("git-branch-per-run")
    assert source is not None
    return source


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "initial")
    return repo


def _ctx(repo: Path, filename: str, run_id: int, logs: list[str]) -> WorkflowContext:
    return WorkflowContext(
        run={"id": run_id},
        item={"id": 1, "filename": filename},
        path=repo / filename,
        workdir=repo,
        options={},
        stop_event=threading.Event(),
        provider=None,
        log=lambda text, stream="system": logs.append(text),
        execute_provider=lambda *args, **kwargs: None,
        write_plan_handoff=lambda text: repo / "plan.md",
    )


def _current(repo: Path) -> str:
    return _git(repo, "rev-parse", "--abbrev-ref", "HEAD")


def test_enabled_from_run_options_plugin_states():
    """A UI toggle in plugin_states enables the workflow for a run."""
    registry = PluginRegistry(ROOT / "plugins")
    options = {
        "plugin_states": {"git-branch-per-run": True},
        "plugin_config": {"git-branch-per-run": {"branch_prefix": "bot/"}},
    }

    assert [flow.id for flow in registry.enabled_workflows(options)] == [
        "git-branch-per-run"
    ]
    assert registry.workflow_config("git-branch-per-run", options)["branch_prefix"] == "bot/"


def test_first_item_creates_a_run_branch(workflow, tmp_path):
    repo = _repo(tmp_path)
    logs: list[str] = []
    workflow.before_item(_ctx(repo, "Fix Login!!.md", 7, logs), {})
    assert _current(repo) == "agent/run-7-fix-login"
    assert any("agent/run-7-fix-login" in line for line in logs)


def test_later_items_reuse_the_run_branch(workflow, tmp_path):
    repo = _repo(tmp_path)
    workflow.before_item(_ctx(repo, "alpha.md", 7, []), {})
    workflow.before_item(_ctx(repo, "beta.md", 7, []), {})
    assert _current(repo) == "agent/run-7-alpha"


def test_a_new_run_gets_a_new_branch(workflow, tmp_path):
    repo = _repo(tmp_path)
    workflow.before_item(_ctx(repo, "alpha.md", 7, []), {})
    workflow.before_item(_ctx(repo, "beta.md", 8, []), {})
    assert _current(repo) == "agent/run-8-beta"


def test_existing_run_branch_is_reused_after_restart(workflow, tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "switch", "-c", "agent/run-7-alpha")
    _git(repo, "switch", "main")
    workflow.before_item(_ctx(repo, "other.md", 7, []), {})
    assert _current(repo) == "agent/run-7-alpha"


def test_prefix_is_configurable(workflow, tmp_path):
    repo = _repo(tmp_path)
    workflow.before_item(_ctx(repo, "alpha.md", 3, []), {"branch_prefix": "bot"})
    assert _current(repo) == "bot/run-3-alpha"


def test_non_repository_is_skipped(workflow, tmp_path):
    logs: list[str] = []
    workflow.before_item(_ctx(tmp_path, "alpha.md", 1, logs), {})
    assert any("not a git repository" in line for line in logs)
