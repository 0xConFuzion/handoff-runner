"""Unit tests for the bundled performance exporter service plugin.

The plugin is loaded from its real file so the tests exercise what the registry
imports. It reads a temporary ``perf.db`` (never the project's), writes its
snapshot under a temporary data dir, and publishes alerts on a fake event bus.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from handoff_runner.performance.storage import PerfStore

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "plugins" / "perf-exporter" / "plugin.py"


@pytest.fixture
def exporter():
    name = "perf_exporter_plugin_under_test"
    spec = importlib.util.spec_from_file_location(name, PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(name, None)


# -- fakes -------------------------------------------------------------------
class FakeStore:
    def __init__(self, settings=None):
        self.settings = dict(settings or {"perf_enabled": "1"})

    def get_settings(self):
        return dict(self.settings)


class FakeManager:
    def __init__(self):
        self.published = []
        self._snapshot = {
            "state": "idle",
            "run": None,
            "logs": [],
            "pending_approval": None,
        }

    def snapshot(self):
        return self._snapshot

    def publish(self, event, data):
        self.published.append((event, data))


def _ctx(manager, tmp_path, config=None, store=None):
    config = config or {}
    return SimpleNamespace(
        store=store or FakeStore(),
        manager=manager,
        config=config,
        data_dir=tmp_path,
        log=lambda text: None,
        retry_failed=lambda *args: None,
        current_config=lambda: config,
    )


def _service(exporter, ctx, tmp_path):
    service = exporter.SERVICE
    service._ctx = ctx
    service._state_path = tmp_path / "perf-exporter-state.json"
    service._started_mono = time.monotonic() - 1000
    service._next_export = 0.0
    service._failures = 0
    service._state = {"sent": {}, "active": {}}
    service._status.update(
        {
            "tracking": False,
            "last_export_at": None,
            "last_export_bytes": 0,
            "export_path": "",
            "last_push_at": None,
            "last_push_status": None,
            "last_error": "",
            "alerts_sent": 0,
            "alerts_resolved": 0,
            "runs_exported": 0,
        }
    )
    return service


def _seed_db(tmp_path, *, cpu_temp=70.0, gpu_temp=60.0, rss=512 * 1024**2, ts=None):
    store = PerfStore(tmp_path / "perf.db")
    store.initialize()
    store.insert_sample(
        {
            "ts": ts if ts is not None else time.time(),
            "cpu_pct": 12.0,
            "rss_bytes": int(rss),
            "cpu_temp_c": cpu_temp,
            "gpu_temp_c": gpu_temp,
            "gpu_util": 30.0,
            "model": "qwen",
        }
    )
    now = time.time()
    store.upsert_run(
        {
            "run_id": 1,
            "engine": "local",
            "started_at": "2026-01-01T00:00:00+00:00",
            "started_ts": now - 60,
            "finished_at": "2026-01-01T00:01:00+00:00",
            "wall_s": 60,
            "items": 1,
            "success": 1,
            "failed": 0,
            "cancelled": 0,
            "skipped": 0,
            "completion_tokens": 100,
            "tokens_per_second": 20.0,
            "models": '["qwen"]',
        },
        [("qwen", "code")],
    )
    return store


def _alerts(manager):
    return [payload for event, payload in manager.published if event == "alert"]


# -- configuration -----------------------------------------------------------
class TestDiscovery:
    def test_registry_loads_the_bundled_plugin(self, tmp_path):
        import shutil

        from handoff_runner.plugin_registry import PluginRegistry

        target = tmp_path / "plugins"
        shutil.copytree(PLUGIN_PATH.parent, target / "perf-exporter")
        registry = PluginRegistry(target)
        descriptor = next(
            item for item in registry.descriptors if item["id"] == "perf-exporter"
        )
        assert descriptor["kind"] == "service"
        assert descriptor["config_actions"] == [
            {"id": "export_now", "label": "Export now"}
        ]
        assert registry.service("perf-exporter") is not None
        config = registry.config_for("perf-exporter", {})
        assert config["export_interval_seconds"] == "60"
        assert config["cpu_temp_c"] == "85"
        assert not registry.errors


class TestValidate:
    def test_empty_config_is_valid(self, exporter):
        exporter.SERVICE.validate({})

    @pytest.mark.parametrize(
        "config",
        [
            {"export_interval_seconds": 1},
            {"export_runs": 0},
            {"export_timeout_seconds": 0},
            {"cpu_temp_c": -1},
            {"gpu_temp_c": 200},
            {"stalled_after_seconds": -1},
            {"cooldown_seconds": -1},
        ],
    )
    def test_numeric_ranges(self, exporter, config):
        with pytest.raises(ValueError, match="must be between"):
            exporter.SERVICE.validate(config)

    def test_remote_http_url_is_rejected(self, exporter):
        with pytest.raises(ValueError, match="https"):
            exporter.SERVICE.validate({"export_url": "http://example.com/sink"})

    def test_local_http_url_is_allowed(self, exporter):
        exporter.SERVICE.validate({"export_url": "http://127.0.0.1:9090/sink"})

    def test_status_defaults(self, exporter):
        status = exporter.SERVICE.status({})
        assert status["running"] is False
        assert status["tracking"] is False
        assert status["last_export_at"] is None


# -- export ------------------------------------------------------------------
class TestExport:
    def test_tick_writes_the_snapshot(self, exporter, tmp_path):
        _seed_db(tmp_path)
        manager = FakeManager()
        config = {"export_enabled": "1", "export_interval_seconds": "60", "export_runs": "5"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)

        path = tmp_path / "perf-export" / "latest.json"
        assert path.is_file()
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["source"] == "handoff-runner"
        assert payload["tracking"]["enabled"] is True
        assert payload["tracking"]["samples"] == 1
        assert payload["latest"]["cpu_temp_c"] == 70.0
        assert payload["runs"][0]["run_id"] == 1
        assert payload["models"][0]["model"] == "qwen"
        assert service.status({})["last_export_at"]
        assert service.status({})["runs_exported"] == 1
        # The file is private to the app user.
        assert path.stat().st_mode & 0o077 == 0

    def test_disabled_tracking_writes_nothing(self, exporter, tmp_path):
        _seed_db(tmp_path)
        manager = FakeManager()
        config = {"export_enabled": "1"}
        store = FakeStore({"perf_enabled": "0"})
        service = _service(exporter, _ctx(manager, tmp_path, config, store), tmp_path)

        service._tick(service._ctx, config)

        assert not (tmp_path / "perf-export" / "latest.json").exists()
        assert service.status({})["tracking"] is False

    def test_no_database_is_safe(self, exporter, tmp_path):
        manager = FakeManager()
        config = {"export_enabled": "1"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)

        assert not (tmp_path / "perf.db").exists()
        assert not (tmp_path / "perf-export").exists()

    def test_no_empty_snapshot_before_the_first_sample(self, exporter, tmp_path):
        PerfStore(tmp_path / "perf.db").initialize()
        manager = FakeManager()
        config = {"export_enabled": "1", "export_interval_seconds": "60"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)

        assert not (tmp_path / "perf-export" / "latest.json").exists()

    def test_action_exports_now(self, exporter, tmp_path):
        _seed_db(tmp_path)
        manager = FakeManager()
        config = {"export_enabled": "1"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        result = service.action("export_now", config)

        assert result["ok"] is True
        assert Path(result["path"]).is_file()
        assert result["bytes"] > 0
        assert result["pushed"] is False
        assert result["message"] == "Snapshot written."

    def test_action_requires_history(self, exporter, tmp_path):
        manager = FakeManager()
        config = {"export_enabled": "1"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        with pytest.raises(RuntimeError, match="No performance history"):
            service.action("export_now", config)


# -- alerts ------------------------------------------------------------------
class TestAlerts:
    def test_hot_cpu_alerts_then_resolves(self, exporter, tmp_path):
        _seed_db(tmp_path, cpu_temp=95.0)
        manager = FakeManager()
        config = {"alerts_enabled": "1", "cpu_temp_c": "85", "cooldown_seconds": "0"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)
        alerts = _alerts(manager)
        assert alerts and alerts[-1]["rule"] == "perf.cpu_temp"
        assert alerts[-1]["resolve"] is False
        assert service.status({})["alerts_sent"] == 1

        # A fresh sample below the threshold publishes one recovery.
        _seed_db(tmp_path, cpu_temp=60.0)
        service._tick(service._ctx, config)
        alerts = _alerts(manager)
        assert alerts[-1]["rule"] == "perf.cpu_temp"
        assert alerts[-1]["resolve"] is True
        assert service.status({})["alerts_resolved"] == 1

        # Recovery is not repeated.
        count = len(_alerts(manager))
        service._tick(service._ctx, config)
        assert len(_alerts(manager)) == count

    def test_cooldown_suppresses_repeats(self, exporter, tmp_path):
        _seed_db(tmp_path, cpu_temp=95.0)
        manager = FakeManager()
        config = {"alerts_enabled": "1", "cpu_temp_c": "85", "cooldown_seconds": "600"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)
        service._tick(service._ctx, config)
        assert len(_alerts(manager)) == 1

    def test_memory_threshold(self, exporter, tmp_path):
        _seed_db(tmp_path, rss=8 * 1024**3)
        manager = FakeManager()
        config = {"alerts_enabled": "1", "app_memory_mb": "1024", "cooldown_seconds": "0"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)
        assert _alerts(manager)[-1]["rule"] == "perf.app_memory"

    def test_thresholds_of_zero_disable_rules(self, exporter, tmp_path):
        _seed_db(tmp_path, cpu_temp=120.0, gpu_temp=120.0, rss=16 * 1024**3)
        manager = FakeManager()
        config = {
            "alerts_enabled": "1",
            "cpu_temp_c": "0",
            "gpu_temp_c": "0",
            "app_memory_mb": "0",
        }
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)
        assert _alerts(manager) == []

    def test_stalled_sampler_alert(self, exporter, tmp_path):
        _seed_db(tmp_path, ts=time.time() - 600)
        manager = FakeManager()
        config = {"alerts_enabled": "1", "stalled_after_seconds": "300"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        service._tick(service._ctx, config)
        assert any(alert["rule"] == "perf.stalled" for alert in _alerts(manager))

    def test_disabled_tracking_resolves_active_alerts(self, exporter, tmp_path):
        _seed_db(tmp_path, cpu_temp=95.0)
        manager = FakeManager()
        config = {"alerts_enabled": "1", "cpu_temp_c": "85", "cooldown_seconds": "0"}
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)
        service._tick(service._ctx, config)
        assert _alerts(manager)[-1]["rule"] == "perf.cpu_temp"

        service._ctx.store.settings["perf_enabled"] = "0"
        service._tick(service._ctx, config)
        assert _alerts(manager)[-1]["resolve"] is True

    def test_export_failures_alert_after_three_tries(self, exporter, tmp_path, monkeypatch):
        _seed_db(tmp_path)
        manager = FakeManager()
        config = {
            "export_enabled": "1",
            "export_url": "http://127.0.0.1:1/sink",
            "export_timeout_seconds": "1",
            "alerts_enabled": "1",
            "cooldown_seconds": "0",
        }

        def fail(*args, **kwargs):
            raise OSError("connection refused")

        monkeypatch.setattr(exporter, "post_json", fail)
        service = _service(exporter, _ctx(manager, tmp_path, config), tmp_path)

        for _ in range(3):
            service._next_export = 0.0
            service._tick(service._ctx, config)

        assert any(alert["rule"] == "perf.export_failed" for alert in _alerts(manager))
        status = service.status({})
        assert status["last_export_at"]  # the local file still landed
        assert "push" in status["last_error"]
        assert "127.0.0.1" not in status["last_error"]
