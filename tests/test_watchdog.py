"""Unit tests for the bundled watchdog service plugin (detection + actions).

The plugin is loaded from its real file so the tests exercise exactly what
the registry imports. The watchdog publishes alerts on the app event bus; the
delivery side lives in tests/test_notifications.py.
"""
from __future__ import annotations

import importlib.util
import json
import queue
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from handoff_runner.alerts import Alert
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.runner import select_retry_items

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "plugins" / "watchdog" / "plugin.py"


@pytest.fixture
def watchdog():
    name = "watchdog_plugin_under_test"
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
        self.settings = dict(settings or {})

    def get_settings(self):
        return dict(self.settings)

    def set_settings(self, updates):
        self.settings.update(updates)


class FakeManager:
    def __init__(self, snapshot=None):
        self.queue = queue.Queue()
        self.published = []
        self._snapshot = snapshot or {
            "state": "idle", "run": None, "logs": [], "pending_approval": None
        }
        self.stop_calls = 0
        self.is_running = False

    def subscribe(self):
        return self.queue

    def unsubscribe(self, subscription):
        return None

    def snapshot(self):
        return self._snapshot

    def set_snapshot(self, snapshot):
        self._snapshot = snapshot

    def publish(self, event, data):
        self.published.append((event, data))

    def stop(self):
        self.stop_calls += 1
        return True


def _ctx(manager, tmp_path, config=None, store=None, retry=None):
    config = config or {}
    return SimpleNamespace(
        store=store or FakeStore(),
        manager=manager,
        config=config,
        data_dir=tmp_path,
        log=lambda text: None,
        retry_failed=retry or (lambda *args: None),
        current_config=lambda: config,
    )


def _service(watchdog, ctx, tmp_path):
    service = watchdog.SERVICE
    service._ctx = ctx
    service._state_path = tmp_path / "watchdog-state.json"
    return service


def _running_run(run_id=5):
    return {
        "id": run_id,
        "status": "running",
        "started_at": "2026-12-07T10:00:00+00:00",
        "finished_at": None,
        "completed_items": 0,
        "total_items": 1,
        "completed_steps": 0,
        "total_steps": 1,
        "engine": "cli",
        "items": [
            {
                "id": run_id * 10, "filename": "build.md", "status": "running",
                "parent_id": None, "step_index": 0, "exit_code": None, "note": None,
                "title": "", "model": "",
                "started_at": "2026-12-07T10:00:00+00:00", "finished_at": None,
            },
        ],
    }


def _alerts(manager):
    return [payload for event, payload in manager.published if event == "alert"]


def _failed_run(run_id=6):
    run = _running_run(run_id)
    run["status"] = "failed"
    run["finished_at"] = "2026-12-07T10:05:00+00:00"
    run["items"][0]["status"] = "failed"
    run["items"][0]["exit_code"] = 1
    run["items"][0]["note"] = "boom"
    return run


# -- configuration -----------------------------------------------------------
class TestValidate:
    def test_empty_config_is_valid(self, watchdog):
        watchdog.SERVICE.validate({})

    @pytest.mark.parametrize(
        "config",
        [
            {"stuck_after_minutes": 0},
            {"approval_wait_minutes": 0},
            {"cooldown_seconds": -1},
            {"max_auto_retries": 50},
        ],
    )
    def test_numeric_ranges(self, watchdog, config):
        with pytest.raises(ValueError, match="must be between"):
            watchdog.SERVICE.validate(config)

    def test_status_defaults(self, watchdog):
        status = watchdog.SERVICE.status({})
        assert status["running"] is False
        assert status["retries"] == 0
        assert status["last_alert"] is None


# -- detection ---------------------------------------------------------------
class TestDetection:
    def test_stuck_run_publishes_a_bus_alert(self, watchdog, tmp_path):
        manager = FakeManager()
        service = _service(watchdog, _ctx(manager, tmp_path), tmp_path)
        service._last_activity = time.monotonic() - 700
        config = {"stuck_after_minutes": "10", "notify_run_stuck": "1"}
        service._check_stuck(config, _running_run(), threading.Event())
        published = _alerts(manager)
        assert len(published) == 1
        payload = published[0]
        assert payload["rule"] == "run.stuck"
        assert payload["severity"] == "critical"
        assert Alert.from_payload(payload).rule == "run.stuck"

    def test_stuck_switch_disables_detection(self, watchdog, tmp_path):
        manager = FakeManager()
        service = _service(watchdog, _ctx(manager, tmp_path), tmp_path)
        service._last_activity = time.monotonic() - 700
        service._check_stuck(
            {"stuck_after_minutes": "10", "notify_run_stuck": "0"},
            _running_run(),
            threading.Event(),
        )
        assert manager.published == []

    def test_cooldown_suppresses_repeats(self, watchdog, tmp_path):
        manager = FakeManager()
        service = _service(watchdog, _ctx(manager, tmp_path), tmp_path)
        service._last_activity = time.monotonic() - 700
        config = {"stuck_after_minutes": "10", "notify_run_stuck": "1", "cooldown_seconds": "300"}
        service._check_stuck(config, _running_run(), threading.Event())
        service._check_stuck(config, _running_run(), threading.Event())
        assert len(_alerts(manager)) == 1

    def test_auto_stop_happens_once_per_run(self, watchdog, tmp_path):
        manager = FakeManager()
        service = _service(watchdog, _ctx(manager, tmp_path), tmp_path)
        service._last_activity = time.monotonic() - 700
        config = {
            "stuck_after_minutes": "10",
            "notify_run_stuck": "1",
            "auto_stop_stuck": "1",
            "cooldown_seconds": "0",
        }
        service._check_stuck(config, _running_run(), threading.Event())
        service._check_stuck(config, _running_run(), threading.Event())
        assert manager.stop_calls == 1
        assert service.status({})["stopped_runs"] == 1

    def test_approval_waiting_is_detected(self, watchdog, tmp_path):
        approval = {"id": "approval-1", "tool_name": "run_command", "summary": "pytest -q"}
        manager = FakeManager(
            {"state": "running", "run": _running_run(), "logs": [], "pending_approval": approval}
        )
        service = _service(watchdog, _ctx(manager, tmp_path), tmp_path)
        config = {"approval_wait_minutes": "2", "notify_approval_waiting": "1"}
        service._check_approval(config, {"pending_approval": approval})
        service._approval_since = time.monotonic() - 200
        service._check_approval(config, {"pending_approval": approval})
        rules = [payload["rule"] for payload in _alerts(manager)]
        assert "approval.waiting" in rules

    def test_watchdog_does_not_duplicate_lifecycle_alerts(self, watchdog, tmp_path):
        manager = FakeManager()
        service = _service(watchdog, _ctx(manager, tmp_path), tmp_path)
        service._initialized = True
        service._run_id = 6
        service._run_status = "running"
        snapshot = {"state": "idle", "run": _failed_run(), "logs": []}
        manager.set_snapshot(snapshot)
        service._reconcile({}, threading.Event())
        rules = [payload["rule"] for event, payload in manager.published if event == "alert"]
        assert "run.finished" not in rules
        assert "item.failed" not in rules

    def test_auto_retry_is_capped_and_persisted(self, watchdog, tmp_path):
        calls = []
        manager = FakeManager()
        ctx = _ctx(manager, tmp_path, retry=lambda *args: calls.append(args))
        service = _service(watchdog, ctx, tmp_path)
        config = {"auto_retry_failed": "1", "max_auto_retries": "1"}
        service._maybe_auto_retry(config, _failed_run(), threading.Event())
        service._maybe_auto_retry(config, _failed_run(), threading.Event())
        assert calls == [(6, [60], False)]
        assert service.status({})["retries"] == 1

    def test_auto_retry_skips_cancelled_runs(self, watchdog, tmp_path):
        calls = []
        run = _failed_run()
        run["status"] = "cancelled"
        service = _service(
            watchdog, _ctx(FakeManager(), tmp_path, retry=lambda *a: calls.append(a)), tmp_path
        )
        service._maybe_auto_retry({"auto_retry_failed": "1"}, run, threading.Event())
        assert calls == []


# -- lifecycle ------------------------------------------------------------------
class TestLifecycle:
    def test_start_is_idempotent_and_stop_joins_the_thread(self, watchdog, tmp_path):
        service = watchdog.SERVICE
        manager = FakeManager()
        ctx = _ctx(manager, tmp_path)
        service.start(ctx)
        assert service.status({})["running"] is True
        assert service._thread.is_alive()
        service.start(ctx)
        service.stop()
        assert service.status({})["running"] is False
        assert service._thread is None

    def test_enabled_services_follow_the_toggle(self, tmp_path):
        plugins_dir = tmp_path / "plugins"
        folder = plugins_dir / "worker"
        folder.mkdir(parents=True)
        (folder / "plugin.json").write_text(
            json.dumps(
                {
                    "id": "worker",
                    "api_version": 1,
                    "kind": "service",
                    "entry": "plugin.py",
                    "enabled_by_default": False,
                }
            ),
            encoding="utf-8",
        )
        (folder / "plugin.py").write_text(
            "class S:\n"
            "    id = 'worker'\n"
            "    config_schema = []\n"
            "    def start(self, ctx):\n"
            "        return None\n"
            "    def stop(self):\n"
            "        return None\n"
            "SERVICE = S()\n",
            encoding="utf-8",
        )
        registry = PluginRegistry(plugins_dir)
        assert registry.enabled_services({}) == []
        enabled = registry.enabled_services({"plugin.worker.enabled": "1"})
        assert [service.id for service in enabled] == ["worker"]


# -- shared retry selection -------------------------------------------------------
class TestRetrySelection:
    def _run(self):
        return {
            "items": [
                {"id": 1, "filename": "a.md", "status": "failed", "parent_id": None,
                 "step_key": "", "step_index": 0, "model": ""},
                {"id": 2, "filename": "a.md", "status": "failed", "parent_id": 1,
                 "step_key": "abcd1234abcd1234", "step_index": 1, "model": "m1"},
                {"id": 3, "filename": "b.md", "status": "success", "parent_id": None,
                 "step_key": "", "step_index": 0, "model": ""},
            ]
        }

    def test_failed_step_becomes_a_step_override(self):
        filenames, only_steps = select_retry_items(self._run(), [2], False)
        assert filenames == ["a.md"]
        assert only_steps == {"a.md": {"abcd1234abcd1234": "m1"}}

    def test_failed_parent_with_failed_child_is_skipped(self):
        filenames, only_steps = select_retry_items(self._run(), [1], False)
        assert filenames == [] and only_steps == {}

    def test_successful_item_is_ignored(self):
        assert select_retry_items(self._run(), [3], False) == ([], {})

    def test_unknown_item_raises(self):
        with pytest.raises(ValueError, match="was not found"):
            select_retry_items(self._run(), [99], False)
