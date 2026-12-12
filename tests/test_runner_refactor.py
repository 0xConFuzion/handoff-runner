"""Focused tests for the extracted ``RunManager._execute_leaf`` helper."""
from __future__ import annotations

from pathlib import Path

import pytest

from handoff_runner import config
from handoff_runner.plugin_api import BaseProvider, ProviderResult
from handoff_runner.runner import RunManager
from handoff_runner.store import Store, now_iso


class FakeProvider(BaseProvider):
    id = "fake"
    name = "Fake provider"
    version = "1.0.0"
    description = "Returns a fixed result for the refactor test."
    config_schema = []

    def __init__(self, result_status: str) -> None:
        self.result_status = result_status
        self.calls = 0

    def run(
        self,
        ctx,
        *,
        system_prompt: str = "",
        capture=None,
        read_only: bool = False,
    ) -> ProviderResult:
        self.calls += 1
        exit_code = 0 if self.result_status == "success" else 1
        return ProviderResult(self.result_status, exit_code)


class FakeRegistry:
    def __init__(self, provider: FakeProvider) -> None:
        self._provider = provider

    def provider(self, engine: str):
        return self._provider if engine == self._provider.id else None

    def enabled_workflows(self, options: dict) -> list:
        return []

    def workflow_config(self, workflow_id: str, options: dict) -> dict:
        return {}

    def enabled_tool_sources(self, options: dict) -> list:
        return []


class FakeToolSource:
    def __init__(self, source_id: str) -> None:
        self.id = source_id


class ToolSourceRegistry(FakeRegistry):
    def enabled_tool_sources(self, options: dict) -> list:
        return [
            (FakeToolSource("mcp-github"), {"token": "ghp_test", "readonly": "0"}),
            (FakeToolSource("mcp-other"), {"url": "https://example.test/mcp"}),
        ]


class CapturingProvider(FakeProvider):
    """Records the tool sources the runner hands to the provider."""

    def __init__(self) -> None:
        super().__init__("success")
        self.tool_sources: list = []

    def run(self, ctx, **kwargs) -> ProviderResult:
        self.tool_sources = list(ctx.tool_sources or [])
        return super().run(ctx, **kwargs)


@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled"])
def test_execute_leaf_returns_the_provider_outcome(
    tmp_path: Path, monkeypatch, outcome: str
) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    workdir = tmp_path / "work"
    workdir.mkdir()
    (handoffs / "single.md").write_text("# single\n", encoding="utf-8")

    provider = FakeProvider(outcome)
    manager = RunManager(store, FakeRegistry(provider))
    try:
        run_id, items = store.create_run(
            "fake", str(workdir), ["single.md"], started_at=now_iso()
        )
        item = items[0]
        manager._run = {
            "id": run_id,
            "status": "running",
            "items": [item],
            "completed_items": 0,
        }
        options = {
            "engine": provider.id,
            "handoff_dir": str(handoffs),
            "workdir": str(workdir),
            "per_file_timeout": 10,
            "sandbox_runs": False,
            "backup_before_run": False,
        }

        status = manager._execute_leaf(
            item, handoffs, workdir, options, run_id, do_backup=False
        )

        assert status == outcome
        assert provider.calls == 1
        assert item["status"] == outcome
    finally:
        manager.shutdown()


def test_queue_github_readonly_reaches_the_tool_source(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    store = Store(tmp_path / "app.db")
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    workdir = tmp_path / "work"
    workdir.mkdir()
    (handoffs / "single.md").write_text("# single\n", encoding="utf-8")
    store.sync_queue(handoffs)
    store.set_queue_github_readonly("single.md", True)

    provider = CapturingProvider()
    manager = RunManager(store, ToolSourceRegistry(provider))
    try:
        run_id, items = store.create_run(
            "fake", str(workdir), ["single.md"], started_at=now_iso()
        )
        item = items[0]
        manager._run = {
            "id": run_id,
            "status": "running",
            "items": [item],
            "completed_items": 0,
        }
        options = {
            "engine": provider.id,
            "handoff_dir": str(handoffs),
            "workdir": str(workdir),
            "per_file_timeout": 10,
            "sandbox_runs": False,
            "backup_before_run": False,
        }

        status = manager._execute_leaf(
            item, handoffs, workdir, options, run_id, do_backup=False
        )

        assert status == "success"
        configs = {source.id: config for source, config in provider.tool_sources}
        assert configs["mcp-github"]["readonly"] == "1"
        assert configs["mcp-github"]["token"] == "ghp_test"
        assert "readonly" not in configs["mcp-other"]
    finally:
        manager.shutdown()
