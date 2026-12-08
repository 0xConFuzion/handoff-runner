"""Unit tests for the bundled watchdog service plugin.

The plugin is loaded from its real file so the tests exercise exactly what
the registry imports. Network access is either monkeypatched or pointed at a
throwaway loopback HTTP server; no real webhook is ever contacted.
"""
from __future__ import annotations

import importlib.util
import json
import queue
import sys
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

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


FULL_CONFIG = {
    "slack_webhook_url": "https://hooks.slack.com/services/x",
    "discord_webhook_url": "https://discord.com/api/webhooks/x",
    "telegram_bot_token": "123:abc",
    "telegram_chat_id": "42",
    "pushover_app_token": "app-token",
    "pushover_user_key": "user-key",
    "opsgenie_api_key": "ops-key",
    "pagerduty_routing_key": "pd-key",
    "gotify_server_url": "https://gotify.example",
    "gotify_app_token": "gotify-token",
    "generic_webhook_url": "https://example.com/hook",
}


def _alert(watchdog, **overrides):
    data = {
        "rule": "item.failed",
        "severity": "critical",
        "title": "Run #1 · item failed",
        "lines": ["a.md · exit 1"],
        "key": "item.failed:1",
        "run_id": 1,
    }
    data.update(overrides)
    return watchdog.Alert(**data)


def _run(**overrides):
    run = {
        "id": 7,
        "status": "failed",
        "started_at": "2026-12-07T10:00:00+00:00",
        "finished_at": "2026-12-07T10:06:12+00:00",
        "completed_items": 1,
        "total_items": 2,
        "completed_steps": 3,
        "total_steps": 5,
        "engine": "cli",
        "items": [
            {
                "id": 11, "filename": "plan.md", "status": "success", "parent_id": None,
                "step_index": 0, "exit_code": 0, "note": None, "title": "", "model": "",
                "started_at": "2026-12-07T10:00:00+00:00",
                "finished_at": "2026-12-07T10:00:42+00:00",
            },
            {
                "id": 12, "filename": "build.md", "status": "failed", "parent_id": None,
                "step_index": 0, "exit_code": 1, "note": "tool call denied", "title": "",
                "model": "", "started_at": "2026-12-07T10:01:00+00:00",
                "finished_at": "2026-12-07T10:06:12+00:00",
            },
        ],
    }
    run.update(overrides)
    return run


# -- configuration -----------------------------------------------------------
class TestValidate:
    def test_empty_config_is_valid(self, watchdog):
        watchdog.SERVICE.validate({})

    def test_webhook_must_be_https(self, watchdog):
        with pytest.raises(ValueError, match="https"):
            watchdog.SERVICE.validate({"slack_webhook_url": "http://slack.example/hook"})

    def test_local_gotify_may_use_http(self, watchdog):
        watchdog.SERVICE.validate(
            {"gotify_server_url": "http://127.0.0.1:8080", "gotify_app_token": "t"}
        )

    def test_remote_gotify_must_be_https(self, watchdog):
        with pytest.raises(ValueError, match="https"):
            watchdog.SERVICE.validate(
                {"gotify_server_url": "http://gotify.example", "gotify_app_token": "t"}
            )

    def test_url_must_be_absolute(self, watchdog):
        with pytest.raises(ValueError, match="full URL"):
            watchdog.SERVICE.validate({"generic_webhook_url": "not-a-url"})

    @pytest.mark.parametrize(
        "config",
        [
            {"telegram_bot_token": "123:abc"},
            {"telegram_chat_id": "42"},
            {"pushover_app_token": "app"},
            {"gotify_server_url": "https://gotify.example"},
        ],
    )
    def test_paired_fields_are_required_together(self, watchdog, config):
        with pytest.raises(ValueError, match="required when the other field is set"):
            watchdog.SERVICE.validate(config)

    @pytest.mark.parametrize(
        "config",
        [
            {"timeout_seconds": 0},
            {"stuck_after_minutes": 0},
            {"cooldown_seconds": -1},
            {"log_tail_lines": 500},
            {"max_auto_retries": 50},
        ],
    )
    def test_numeric_ranges(self, watchdog, config):
        with pytest.raises(ValueError, match="must be between"):
            watchdog.SERVICE.validate(config)


# -- notifier payloads ---------------------------------------------------------
class TestNotifiers:
    @pytest.mark.parametrize(
        "notifier_id",
        ["slack", "discord", "telegram", "pushover", "opsgenie", "pagerduty", "gotify", "generic"],
    )
    def test_every_notifier_builds_a_payload(self, watchdog, notifier_id):
        notifier = next(n for n in watchdog.NOTIFIERS if n["id"] == notifier_id)
        assert watchdog._configured(notifier, FULL_CONFIG)
        url, headers, payload = notifier["build"](FULL_CONFIG, _alert(watchdog))
        assert url.startswith("http")
        assert isinstance(headers, dict)
        assert isinstance(payload, dict)

    def test_specific_payload_shapes(self, watchdog):
        alert = _alert(watchdog)
        builds = {item["id"]: item["build"] for item in watchdog.NOTIFIERS}

        _, _, slack = builds["slack"](FULL_CONFIG, alert)
        assert "text" in slack
        _, _, discord = builds["discord"](FULL_CONFIG, alert)
        assert "content" in discord
        url, _, telegram = builds["telegram"](FULL_CONFIG, alert)
        assert "123:abc" in url and telegram["chat_id"] == "42"
        _, headers, opsgenie = builds["opsgenie"](FULL_CONFIG, alert)
        assert headers["Authorization"].startswith("GenieKey ")
        assert opsgenie["alias"] == alert.key
        _, _, pd = builds["pagerduty"](FULL_CONFIG, alert)
        assert pd["event_action"] == "trigger"
        _, _, pd_resolve = builds["pagerduty"](
            FULL_CONFIG, _alert(watchdog, resolve=True)
        )
        assert pd_resolve["event_action"] == "resolve"
        url, headers, gotify = builds["gotify"](FULL_CONFIG, alert)
        assert url.endswith("/message") and headers["X-Gotify-Key"]
        _, _, generic = builds["generic"](FULL_CONFIG, alert)
        assert generic["source"] == "handoff-runner"
        assert generic["severity"] == "critical"

    def test_configured_requires_every_field(self, watchdog):
        notifier = next(n for n in watchdog.NOTIFIERS if n["id"] == "telegram")
        assert not watchdog._configured(notifier, {"telegram_bot_token": "x"})
        assert watchdog._configured(
            notifier, {"telegram_bot_token": "x", "telegram_chat_id": "1"}
        )

    def test_text_truncation(self, watchdog):
        alert = _alert(watchdog, lines=["x" * 5000])
        assert len(watchdog._text(alert, 100)) == 100

    def test_safe_error_never_leaks_the_url(self, watchdog):
        error = urllib.error.HTTPError("https://secret.example/token", 500, "boom", {}, None)
        assert watchdog._safe_error(error) == "HTTP 500"
        assert "secret" not in watchdog._safe_error(error)


# -- rule engine ----------------------------------------------------------------
class TestRuleEngine:
    def test_level_filters_lower_severities(self, watchdog):
        service = watchdog.SERVICE
        config = {"notify_level": "errors", "notify_item_failed": "1"}
        service._maybe_alert(config, _alert(watchdog, severity="warning", key="w"))
        assert service._outbox.empty()

    def test_critical_passes_errors_level(self, watchdog):
        service = watchdog.SERVICE
        config = {"notify_level": "errors", "notify_item_failed": "1"}
        service._maybe_alert(config, _alert(watchdog))
        assert service._outbox.qsize() == 1

    def test_rule_switch_disables_alert(self, watchdog):
        service = watchdog.SERVICE
        config = {"notify_level": "everything", "notify_item_failed": "0"}
        service._maybe_alert(config, _alert(watchdog))
        assert service._outbox.empty()

    def test_cooldown_suppresses_repeats(self, watchdog):
        service = watchdog.SERVICE
        config = {"notify_level": "everything", "notify_item_failed": "1", "cooldown_seconds": 300}
        service._maybe_alert(config, _alert(watchdog))
        service._maybe_alert(config, _alert(watchdog))
        assert service._outbox.qsize() == 1

    def test_run_finished_alert_lists_finished_and_errors(self, watchdog):
        service = watchdog.SERVICE
        config = {
            "notify_level": "everything",
            "notify_run_finished": "1",
            "include_log_tail": "1",
            "log_tail_lines": "5",
        }
        snapshot = {
            "logs": [
                {"item_id": 12, "text": "→ run_command · pytest -q", "ts": "2026-12-07T10:05:00+00:00"},
                {"item_id": 12, "text": "3 failed, 12 passed", "ts": "2026-12-07T10:05:10+00:00"},
            ]
        }
        service._alert_run_finished(config, _run(), snapshot)
        alert = service._outbox.get_nowait()
        message = alert.message()
        assert "2 files" in message or "1/2 files" in message
        assert "✓ plan.md" in message
        assert "✗ build.md" in message
        assert "tool call denied" in message
        assert "pytest -q" in message

    def test_status_defaults(self, watchdog):
        status = watchdog.SERVICE.status({})
        assert status["running"] is False
        assert status["sent"] == 0
        assert status["last_alert"] is None


# -- delivery -------------------------------------------------------------------
class TestDelivery:
    def test_test_action_posts_only_to_configured_notifiers(self, watchdog, monkeypatch):
        calls = []

        def fake_post(url, payload, headers=None, timeout=10):
            calls.append((url, payload))
            return 200

        monkeypatch.setattr(watchdog, "_post_json", fake_post)
        result = watchdog.SERVICE.action(
            "test", {"slack_webhook_url": "https://hooks.slack.com/x", "timeout_seconds": "5"}
        )
        assert result["ok"] is True
        assert len(calls) == 1
        assert calls[0][0] == "https://hooks.slack.com/x"

    def test_test_action_reports_per_notifier_failures(self, watchdog, monkeypatch):
        def failing_post(*args, **kwargs):
            raise urllib.error.URLError(OSError("unreachable"))

        monkeypatch.setattr(watchdog, "_post_json", failing_post)
        result = watchdog.SERVICE.action(
            "test",
            {
                "slack_webhook_url": "https://hooks.slack.com/x",
                "discord_webhook_url": "https://discord.com/api/webhooks/x",
            },
        )
        assert result["ok"] is False
        assert [item["provider"] for item in result["results"]] == ["slack", "discord"]
        assert all(not item["ok"] for item in result["results"])

    def test_test_action_requires_a_notifier(self, watchdog):
        with pytest.raises(RuntimeError, match="No notifiers"):
            watchdog.SERVICE.action("test", {})

    def test_unknown_action_is_rejected(self, watchdog):
        with pytest.raises(RuntimeError, match="Unknown action"):
            watchdog.SERVICE.action("nope", {})


class TestHttpTransport:
    def test_posts_json_and_refuses_redirects(self, watchdog):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                received.append((self.path, json.loads(self.rfile.read(length))))
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/hook")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            assert watchdog._post_json(base + "/hook", {"a": 1}) == 200
            assert received == [("/hook", {"a": 1})]
            with pytest.raises(urllib.error.HTTPError):
                watchdog._post_json(base + "/redirect", {"a": 2})
            # The redirect target was never contacted.
            assert [path for path, _ in received] == ["/hook", "/redirect"]
        finally:
            server.shutdown()
            server.server_close()


# -- lifecycle ------------------------------------------------------------------
class FakeStore:
    def get_settings(self):
        return {}


class FakeManager:
    def __init__(self):
        self.queue = queue.Queue()
        self.published = []

    def subscribe(self):
        return self.queue

    def unsubscribe(self, subscription):
        return None

    def snapshot(self):
        return {"state": "idle", "run": None, "logs": [], "pending_approval": None}

    def publish(self, event, data):
        self.published.append((event, data))

    def stop(self):
        return True

    is_running = False


class TestLifecycle:
    def test_start_is_idempotent_and_stop_joins_threads(self, watchdog, tmp_path):
        service = watchdog.SERVICE
        manager = FakeManager()
        ctx = SimpleNamespace(
            store=FakeStore(),
            manager=manager,
            config={},
            data_dir=tmp_path,
            log=lambda text: None,
            retry_failed=lambda *args: None,
            current_config=lambda: {},
        )
        service.start(ctx)
        assert service.status({})["running"] is True
        assert service._monitor_thread.is_alive()
        service.start(ctx)  # second start keeps the same thread
        service.stop()
        assert service.status({})["running"] is False
        assert service._monitor_thread is None
        assert any(event == "watchdog" for event, _ in manager.published)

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


# -- app integration --------------------------------------------------------------
@pytest.mark.e2e
def test_watchdog_starts_and_stops_when_toggled(e2e_app):
    """Enabling starts the service thread; disabling stops it again."""
    from handoff_runner.web import deps

    client = e2e_app.app.app.test_client()
    assert deps.services == []
    try:
        response = client.post("/api/plugins/watchdog/enable", json={"enabled": True})
        assert response.status_code == 200
        assert [service.id for service in deps.services] == ["watchdog"]
        assert deps.services[0].status({})["running"] is True
    finally:
        client.post("/api/plugins/watchdog/enable", json={"enabled": False})
    assert deps.services == []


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
