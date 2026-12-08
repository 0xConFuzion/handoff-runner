"""Unit tests for the bundled notifications service plugin.

Covers the 8 notifier adapters, flood control, run-lifecycle mirroring, bus
alerts published by the watchdog, delivery retries, and the settings
migration from the old combined watchdog plugin.
"""
from __future__ import annotations

import importlib.util
import io
import json
import queue
import sys
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from handoff_runner.alerts import Alert, post_json, safe_error

PLUGIN_PATH = (
    Path(__file__).resolve().parent.parent / "plugins" / "notifications" / "plugin.py"
)


@pytest.fixture
def notifications():
    name = "notifications_plugin_under_test"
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


class FakeStore:
    def __init__(self, settings=None):
        self.settings = dict(settings or {})

    def get_settings(self):
        return dict(self.settings)

    def set_settings(self, updates):
        self.settings.update(updates)


class FakeManager:
    def __init__(self):
        self.queue = queue.Queue()
        self.published = []
        self.is_running = False

    def subscribe(self):
        return self.queue

    def unsubscribe(self, subscription):
        return None

    def snapshot(self):
        return {"state": "idle", "run": None, "logs": [], "pending_approval": None}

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


def _service(notifications, ctx, tmp_path):
    service = notifications.SERVICE
    service._ctx = ctx
    service._state_path = tmp_path / "notifications-state.json"
    return service


def _alert(notifications, **overrides):
    data = {
        "rule": "item.failed",
        "severity": "critical",
        "title": "Run #1 · item failed",
        "lines": ["a.md · exit 1"],
        "key": "item.failed:1",
        "run_id": 1,
    }
    data.update(overrides)
    return Alert(**data)


def _run(status="failed"):
    return {
        "id": 7,
        "status": status,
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


# -- configuration -----------------------------------------------------------
class TestValidate:
    def test_empty_config_is_valid(self, notifications):
        notifications.SERVICE.validate({})

    def test_webhook_must_be_https(self, notifications):
        with pytest.raises(ValueError, match="https"):
            notifications.SERVICE.validate({"slack_webhook_url": "http://slack.example/hook"})

    def test_local_gotify_may_use_http(self, notifications):
        notifications.SERVICE.validate(
            {"gotify_server_url": "http://127.0.0.1:8080", "gotify_app_token": "t"}
        )

    @pytest.mark.parametrize(
        "config",
        [
            {"telegram_bot_token": "123:abc"},
            {"telegram_chat_id": "42"},
            {"pushover_app_token": "app"},
            {"gotify_server_url": "https://gotify.example"},
        ],
    )
    def test_paired_fields_are_required_together(self, notifications, config):
        with pytest.raises(ValueError, match="required when the other field is set"):
            notifications.SERVICE.validate(config)

    @pytest.mark.parametrize(
        "config",
        [
            {"timeout_seconds": 0},
            {"cooldown_seconds": -1},
            {"log_tail_lines": 500},
        ],
    )
    def test_numeric_ranges(self, notifications, config):
        with pytest.raises(ValueError, match="must be between"):
            notifications.SERVICE.validate(config)


# -- notifier payloads ---------------------------------------------------------
class TestNotifiers:
    @pytest.mark.parametrize(
        "notifier_id",
        ["slack", "discord", "telegram", "pushover", "opsgenie", "pagerduty", "gotify", "generic"],
    )
    def test_every_notifier_builds_a_payload(self, notifications, notifier_id):
        notifier = next(n for n in notifications.NOTIFIERS if n["id"] == notifier_id)
        assert notifications._configured(notifier, FULL_CONFIG)
        url, headers, payload = notifier["build"](
            FULL_CONFIG, _alert(notifications)
        )
        assert url.startswith("http")
        assert isinstance(headers, dict)
        assert isinstance(payload, dict)

    def test_specific_payload_shapes(self, notifications):
        alert = _alert(notifications)
        builds = {item["id"]: item["build"] for item in notifications.NOTIFIERS}

        _, _, slack = builds["slack"](FULL_CONFIG, alert)
        assert "text" in slack
        url, _, discord = builds["discord"](FULL_CONFIG, alert)
        assert "content" in discord and "wait=true" in url
        telegram_url, _, telegram = builds["telegram"](FULL_CONFIG, alert)
        assert "123:abc" in telegram_url and telegram["chat_id"] == "42"
        _, headers, opsgenie = builds["opsgenie"](FULL_CONFIG, alert)
        assert headers["Authorization"].startswith("GenieKey ")
        assert opsgenie["alias"] == alert.key
        _, _, pd = builds["pagerduty"](FULL_CONFIG, alert)
        assert pd["event_action"] == "trigger"
        _, _, pd_resolve = builds["pagerduty"](
            FULL_CONFIG, _alert(notifications, resolve=True)
        )
        assert pd_resolve["event_action"] == "resolve"
        gotify_url, gotify_headers, _ = builds["gotify"](FULL_CONFIG, alert)
        assert gotify_url.endswith("/message") and gotify_headers["X-Gotify-Key"]
        _, _, generic = builds["generic"](FULL_CONFIG, alert)
        assert generic["source"] == "handoff-runner"

    def test_discord_keeps_an_existing_query_string(self, notifications):
        build = next(n for n in notifications.NOTIFIERS if n["id"] == "discord")["build"]
        url, _, _ = build({"discord_webhook_url": "https://discord.com/api/webhooks/x?foo=1"}, _alert(notifications))
        assert url.endswith("?foo=1&wait=true")

    def test_configured_requires_every_field(self, notifications):
        notifier = next(n for n in notifications.NOTIFIERS if n["id"] == "telegram")
        assert not notifications._configured(notifier, {"telegram_bot_token": "x"})
        assert notifications._configured(
            notifier, {"telegram_bot_token": "x", "telegram_chat_id": "1"}
        )


# -- rule engine ----------------------------------------------------------------
class TestRuleEngine:
    def test_level_filters_lower_severities(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        service._maybe_alert(
            {"notify_level": "errors"}, _alert(notifications, severity="warning", key="w")
        )
        assert service._outbox.empty()

    def test_rule_switch_disables_alert(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        service._maybe_alert(
            {"notify_level": "everything", "notify_item_failed": "0"},
            _alert(notifications),
        )
        assert service._outbox.empty()

    def test_cooldown_suppresses_repeats(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        config = {
            "notify_level": "everything", "notify_item_failed": "1",
            "cooldown_seconds": "300",
        }
        service._maybe_alert(config, _alert(notifications))
        service._maybe_alert(config, _alert(notifications))
        assert service._outbox.qsize() == 1

    def test_run_finished_alert_lists_finished_and_errors(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        config = {
            "notify_level": "everything", "notify_run_finished": "1",
            "include_log_tail": "1", "log_tail_lines": "5",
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
        assert "1/2 files" in message
        assert "✓ plan.md" in message
        assert "✗ build.md" in message
        assert "tool call denied" in message
        assert "pytest -q" in message

    def test_bus_alert_from_watchdog_is_delivered(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        payload = Alert(
            rule="run.stuck", severity="critical", title="Run #5 looks stuck",
            lines=["no output for 12 min"], key="run.stuck:5", run_id=5,
        ).to_payload()
        service._handle_bus_alert(payload, {"notify_level": "important"})
        assert service._outbox.qsize() == 1
        assert service._outbox.get_nowait().rule == "run.stuck"

    def test_bus_alert_respects_the_level(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        payload = Alert(
            rule="approval.waiting", severity="warning", title="waiting", key="a:1"
        ).to_payload()
        service._handle_bus_alert(payload, {"notify_level": "errors"})
        assert service._outbox.empty()

    def test_malformed_bus_alert_is_ignored(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        service._handle_bus_alert({"nope": True}, {})
        service._handle_bus_alert("not-a-dict", {})
        assert service._outbox.empty()

    def test_successful_run_resolves_open_incidents(self, notifications, tmp_path):
        service = _service(notifications, _ctx(FakeManager(), tmp_path), tmp_path)
        service._state["open"] = {"run.stuck:5": 5, "item.failed:9": 5}
        service._resolve_open_incidents(5)
        resolved = [service._outbox.get_nowait() for _ in range(2)]
        assert all(alert.resolve for alert in resolved)
        assert {alert.key for alert in resolved} == {"run.stuck:5", "item.failed:9"}
        assert service._state["open"] == {}


# -- delivery -------------------------------------------------------------------
class TestDelivery:
    def test_test_action_posts_only_to_configured_notifiers(self, notifications, monkeypatch):
        calls = []

        def fake_post(url, payload, headers=None, timeout=10):
            calls.append((url, payload))
            return 200

        monkeypatch.setattr(notifications, "post_json", fake_post)
        result = notifications.SERVICE.action(
            "test", {"slack_webhook_url": "https://hooks.slack.com/x", "timeout_seconds": "5"}
        )
        assert result["ok"] is True
        assert len(calls) == 1
        assert calls[0][0] == "https://hooks.slack.com/x"

    def test_test_action_reports_per_notifier_failures(self, notifications, monkeypatch):
        def failing_post(*args, **kwargs):
            raise urllib.error.URLError(OSError("unreachable"))

        monkeypatch.setattr(notifications, "post_json", failing_post)
        result = notifications.SERVICE.action(
            "test",
            {
                "slack_webhook_url": "https://hooks.slack.com/x",
                "discord_webhook_url": "https://discord.com/api/webhooks/x",
            },
        )
        assert result["ok"] is False
        assert [item["provider"] for item in result["results"]] == ["slack", "discord"]
        assert all(not item["ok"] for item in result["results"])

    def test_test_action_requires_a_notifier(self, notifications):
        with pytest.raises(RuntimeError, match="No notifiers"):
            notifications.SERVICE.action("test", {})

    def test_unknown_action_is_rejected(self, notifications):
        with pytest.raises(RuntimeError, match="Unknown action"):
            notifications.SERVICE.action("nope", {})


class TestHttpTransport:
    def test_posts_json_with_a_real_user_agent_and_refuses_redirects(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                received.append(
                    (self.path, self.headers.get("User-Agent"), json.loads(self.rfile.read(length)))
                )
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
            assert post_json(base + "/hook", {"a": 1}) == 200
            path, agent, body = received[0]
            assert path == "/hook" and body == {"a": 1}
            assert agent and "Python-urllib" not in agent
            with pytest.raises(urllib.error.HTTPError):
                post_json(base + "/redirect", {"a": 2})
            # The redirect target was never contacted.
            assert [item[0] for item in received] == ["/hook", "/redirect"]
        finally:
            server.shutdown()
            server.server_close()

    def test_http_error_body_is_reported_without_the_url(self):
        error = urllib.error.HTTPError(
            "https://discord.com/api/webhooks/secret",
            403,
            "Forbidden",
            {},
            io.BytesIO(b'{"message": "Unknown Webhook", "code": 10015}'),
        )
        message = safe_error(error)
        assert message == "HTTP 403: Unknown Webhook (code 10015)"
        assert "discord.com" not in message


# -- lifecycle ------------------------------------------------------------------
class TestLifecycle:
    def test_start_is_idempotent_and_stop_joins_threads(self, notifications, tmp_path):
        service = notifications.SERVICE
        manager = FakeManager()
        ctx = _ctx(manager, tmp_path)
        service.start(ctx)
        assert service.status({})["running"] is True
        assert service._monitor_thread.is_alive()
        service.start(ctx)
        service.stop()
        assert service.status({})["running"] is False
        assert service._monitor_thread is None

    def test_legacy_watchdog_settings_are_migrated(self, notifications, tmp_path):
        store = FakeStore(
            {
                "plugin.watchdog.slack_webhook_url": "https://hooks.slack.com/old",
                "plugin.watchdog.notify_level": "errors",
            }
        )
        service = notifications.SERVICE
        service.start(_ctx(FakeManager(), tmp_path, store=store))
        try:
            assert store.settings["plugin.notifications.slack_webhook_url"] == "https://hooks.slack.com/old"
            assert store.settings["plugin.notifications.notify_level"] == "errors"
        finally:
            service.stop()

    def test_migration_never_overwrites_new_values(self, notifications, tmp_path):
        store = FakeStore(
            {
                "plugin.watchdog.slack_webhook_url": "https://old",
                "plugin.notifications.slack_webhook_url": "https://new",
            }
        )
        service = notifications.SERVICE
        service.start(_ctx(FakeManager(), tmp_path, store=store))
        try:
            assert store.settings["plugin.notifications.slack_webhook_url"] == "https://new"
        finally:
            service.stop()
