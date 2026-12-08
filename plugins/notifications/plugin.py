"""Notifications service: delivers alerts to external channels.

Runs two daemon threads, separate from the Flask and runner threads:

  * ``notifications-monitor`` consumes app events: it mirrors the run
    lifecycle (run started/finished, item failed/success) and forwards
    ``alert`` events published by the watchdog or any other producer.
  * ``notifications-notify`` drains a bounded outbox, formats one payload per
    configured notifier, and posts it with retries.

The service works on its own (lifecycle mirror) or beside the watchdog
(anomaly alerts over the app event bus). Disabling it stops delivery but
leaves the rest of the app untouched.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import traceback
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from handoff_runner.alerts import (
    ALERT_EVENT,
    Alert,
    check_url,
    duration,
    now_iso,
    number,
    parse_ts,
    post_json,
    safe_error,
    severity_at_least,
    truthy,
)
from handoff_runner.plugin_api import BaseService, ServiceContext

TERMINAL = {"success", "failed", "cancelled", "skipped"}
MAX_OUTBOX = 100
MAX_SENDS_PER_MINUTE = 20

RULE_SEVERITY = {
    "run.started": "info",
    "run.finished": "info",
    "run.resolved": "info",
    "item.success": "info",
    "item.failed": "critical",
}

RULE_SETTING = {
    "run.started": "notify_run_started",
    "run.finished": "notify_run_finished",
    "item.success": "notify_item_success",
    "item.failed": "notify_item_failed",
}

# Settings the old combined watchdog owned that now belong to notifications.
MOVED_SETTINGS = (
    "notify_level",
    "notify_run_started",
    "notify_run_finished",
    "notify_item_success",
    "notify_item_failed",
    "include_log_tail",
    "log_tail_lines",
    "timeout_seconds",
    "cooldown_seconds",
    "slack_webhook_url",
    "discord_webhook_url",
    "telegram_bot_token",
    "telegram_chat_id",
    "pushover_app_token",
    "pushover_user_key",
    "opsgenie_api_key",
    "pagerduty_routing_key",
    "gotify_server_url",
    "gotify_app_token",
    "generic_webhook_url",
)


# -- notifier adapters ------------------------------------------------------
def _build_slack(config: dict[str, Any], alert: Alert):
    return config.get("slack_webhook_url"), {}, {"text": alert.text(39000)}


def _build_discord(config: dict[str, Any], alert: Alert):
    url = str(config.get("discord_webhook_url") or "")
    if "wait=" not in url:
        url += ("&" if "?" in url else "?") + "wait=true"
    return url, {}, {"content": alert.text(2000)}


def _build_telegram(config: dict[str, Any], alert: Alert):
    token = str(config.get("telegram_bot_token") or "")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": str(config.get("telegram_chat_id") or ""),
        "text": alert.text(4096),
        "disable_web_page_preview": True,
    }
    return url, {}, payload


def _build_pushover(config: dict[str, Any], alert: Alert):
    payload = {
        "token": str(config.get("pushover_app_token") or ""),
        "user": str(config.get("pushover_user_key") or ""),
        "title": alert.title[:100],
        "message": alert.text(1024),
    }
    return "https://api.pushover.net/1/messages.json", {}, payload


def _build_opsgenie(config: dict[str, Any], alert: Alert):
    headers = {"Authorization": f"GenieKey {config.get('opsgenie_api_key')}"}
    payload = {
        "message": alert.title[:130] or alert.rule,
        "description": alert.text(15000),
        "alias": alert.key or alert.rule,
        "priority": {"critical": "P1", "warning": "P3", "info": "P5"}.get(
            alert.severity, "P3"
        ),
    }
    return "https://api.opsgenie.com/v2/alerts", headers, payload


def _build_pagerduty(config: dict[str, Any], alert: Alert):
    routing_key = str(config.get("pagerduty_routing_key") or "")
    dedup_key = alert.key or alert.rule
    if alert.resolve:
        return (
            "https://events.pagerduty.com/v2/enqueue",
            {},
            {"routing_key": routing_key, "event_action": "resolve", "dedup_key": dedup_key},
        )
    payload = {
        "routing_key": routing_key,
        "event_action": "trigger",
        "dedup_key": dedup_key,
        "payload": {
            "summary": alert.title[:1024],
            "source": "handoff-runner",
            "severity": {"critical": "critical", "warning": "warning", "info": "info"}.get(
                alert.severity, "error"
            ),
            "custom_details": {"message": alert.text(8000), "rule": alert.rule},
        },
    }
    return "https://events.pagerduty.com/v2/enqueue", {}, payload


def _build_gotify(config: dict[str, Any], alert: Alert):
    server = str(config.get("gotify_server_url") or "").rstrip("/")
    headers = {"X-Gotify-Key": str(config.get("gotify_app_token") or "")}
    payload = {
        "title": alert.title[:100],
        "message": alert.text(),
        "priority": {"critical": 8, "warning": 5, "info": 2}.get(alert.severity, 5),
    }
    return server + "/message", headers, payload


def _build_generic(config: dict[str, Any], alert: Alert):
    return config.get("generic_webhook_url"), {}, alert.envelope()


NOTIFIERS = [
    {"id": "slack", "label": "Slack", "fields": ("slack_webhook_url",), "build": _build_slack},
    {"id": "discord", "label": "Discord", "fields": ("discord_webhook_url",), "build": _build_discord},
    {
        "id": "telegram",
        "label": "Telegram",
        "fields": ("telegram_bot_token", "telegram_chat_id"),
        "build": _build_telegram,
    },
    {
        "id": "pushover",
        "label": "Pushover",
        "fields": ("pushover_app_token", "pushover_user_key"),
        "build": _build_pushover,
    },
    {"id": "opsgenie", "label": "Opsgenie", "fields": ("opsgenie_api_key",), "build": _build_opsgenie},
    {
        "id": "pagerduty",
        "label": "PagerDuty",
        "fields": ("pagerduty_routing_key",),
        "build": _build_pagerduty,
    },
    {
        "id": "gotify",
        "label": "Gotify",
        "fields": ("gotify_server_url", "gotify_app_token"),
        "build": _build_gotify,
    },
    {"id": "generic", "label": "Generic webhook", "fields": ("generic_webhook_url",), "build": _build_generic},
]


def _configured(notifier: dict[str, Any], config: dict[str, Any]) -> bool:
    return all(str(config.get(field) or "").strip() for field in notifier["fields"])


def configured_notifier_ids(config: dict[str, Any]) -> list[str]:
    return [item["id"] for item in NOTIFIERS if _configured(item, config)]


def _migrate_legacy_settings(ctx: ServiceContext) -> None:
    """Copy notifier settings from the old combined watchdog exactly once."""
    try:
        settings = ctx.store.get_settings()
    except Exception:  # noqa: BLE001 - migration is best effort
        return
    updates = {
        f"plugin.notifications.{key}": settings[f"plugin.watchdog.{key}"]
        for key in MOVED_SETTINGS
        if f"plugin.notifications.{key}" not in settings
        and f"plugin.watchdog.{key}" in settings
    }
    if updates:
        try:
            ctx.store.set_settings(updates)
        except Exception:  # noqa: BLE001
            pass


# -- the service -------------------------------------------------------------
class NotificationsService(BaseService):
    id = "notifications"
    name = "Notifications"
    version = "1.0.0"
    description = (
        "Delivers run and watchdog alerts to Slack, Discord, Telegram, Pushover, "
        "Opsgenie, PagerDuty, Gotify, or a generic webhook."
    )
    config_schema = [
        {"key": "notify_level", "label": "Notification level", "type": "select",
         "default": "important",
         "options": [
             {"value": "errors", "label": "Errors only"},
             {"value": "important", "label": "Important (errors + warnings)"},
             {"value": "everything", "label": "Everything"},
         ]},
        {"key": "slack_webhook_url", "label": "Slack webhook URL", "type": "secret", "optional": True},
        {"key": "discord_webhook_url", "label": "Discord webhook URL", "type": "secret", "optional": True},
        {"key": "telegram_bot_token", "label": "Telegram bot token", "type": "secret", "optional": True},
        {"key": "telegram_chat_id", "label": "Telegram chat id", "type": "text", "optional": True},
        {"key": "pushover_app_token", "label": "Pushover app token", "type": "secret", "optional": True},
        {"key": "pushover_user_key", "label": "Pushover user key", "type": "secret", "optional": True},
        {"key": "opsgenie_api_key", "label": "Opsgenie API key", "type": "secret", "optional": True},
        {"key": "pagerduty_routing_key", "label": "PagerDuty routing key", "type": "secret", "optional": True},
        {"key": "gotify_server_url", "label": "Gotify server URL", "type": "text", "optional": True},
        {"key": "gotify_app_token", "label": "Gotify app token", "type": "secret", "optional": True},
        {"key": "generic_webhook_url", "label": "Generic webhook URL", "type": "secret", "optional": True},
        {"key": "notify_run_started", "label": "Notify when a run starts", "type": "switch", "default": "0"},
        {"key": "notify_run_finished", "label": "Notify when a run finishes", "type": "switch", "default": "1"},
        {"key": "notify_item_success", "label": "Notify for each successful item", "type": "switch", "default": "0"},
        {"key": "notify_item_failed", "label": "Notify when an item fails", "type": "switch", "default": "1"},
        {"key": "include_log_tail", "label": "Include recent log lines with errors", "type": "switch", "default": "1"},
        {"key": "log_tail_lines", "label": "Log lines to include", "type": "number", "default": "10"},
        {"key": "timeout_seconds", "label": "Webhook timeout (seconds)", "type": "number", "default": "10"},
        {"key": "cooldown_seconds", "label": "Repeat cooldown (seconds)", "type": "number", "default": "300"},
    ]
    config_actions = [{"id": "test", "label": "Send test notification"}]

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._ctx: ServiceContext | None = None
        self._stop = threading.Event()
        self._subscription: Any = None
        self._monitor_thread: threading.Thread | None = None
        self._notify_thread: threading.Thread | None = None
        self._outbox: queue.Queue[Alert] = queue.Queue(maxsize=MAX_OUTBOX)
        self._state_path: Path | None = None
        self._state: dict[str, Any] = {"sent": {}, "open": {}}
        self._status: dict[str, Any] = {
            "running": False,
            "started_at": None,
            "sent": 0,
            "failed": 0,
            "dropped": 0,
            "last_alert": None,
            "last_error": "",
            "queue_depth": 0,
            "notifiers": [],
        }
        self._last_publish = 0.0
        self._send_times: deque[float] = deque(maxlen=MAX_SENDS_PER_MINUTE)
        self._initialized = False
        self._run_id: int | None = None
        self._run_status: str | None = None
        self._item_status: dict[int, str] = {}
        self._notified_run_end = False

    # -- contract ----------------------------------------------------------
    def validate(self, options: dict[str, Any]) -> None:
        for key, label, local in (
            ("slack_webhook_url", "Slack webhook URL", False),
            ("discord_webhook_url", "Discord webhook URL", False),
            ("generic_webhook_url", "Generic webhook URL", False),
            ("gotify_server_url", "Gotify server URL", True),
        ):
            value = str(options.get(key) or "").strip()
            if value:
                check_url(value, label, allow_local_http=local)
        pairs = (
            ("telegram_bot_token", "telegram_chat_id", "Telegram bot token", "Telegram chat id"),
            ("pushover_app_token", "pushover_user_key", "Pushover app token", "Pushover user key"),
            ("gotify_server_url", "gotify_app_token", "Gotify server URL", "Gotify app token"),
        )
        for left, right, left_label, right_label in pairs:
            has_left = bool(str(options.get(left) or "").strip())
            has_right = bool(str(options.get(right) or "").strip())
            if has_left != has_right:
                missing = right_label if has_left else left_label
                raise ValueError(f"{missing} is required when the other field is set.")
        for key, low, high in (
            ("timeout_seconds", 1, 120),
            ("cooldown_seconds", 0, 86400),
            ("log_tail_lines", 0, 100),
        ):
            raw = options.get(key)
            if raw in (None, ""):
                continue
            value = number(raw, -1)
            if value < low or value > high:
                raise ValueError(f"{key} must be between {low} and {high}.")

    def status(self, options: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._status))

    def action(self, action_id: str, options: dict[str, Any]) -> dict[str, Any]:
        if action_id != "test":
            raise RuntimeError(f"Unknown action: {action_id}")
        config = options or {}
        notifiers = [item for item in NOTIFIERS if _configured(item, config)]
        if not notifiers:
            raise RuntimeError("No notifiers are configured.")
        alert = Alert(
            rule="test",
            severity="warning",
            title="Watchdog test notification",
            lines=["Sent at " + now_iso(), f"{len(notifiers)} notifier(s) configured."],
        )
        results = []
        for notifier in notifiers:
            try:
                url, headers, payload = notifier["build"](config, alert)
                post_json(url, payload, headers, number(config.get("timeout_seconds"), 10))
                results.append({"provider": notifier["id"], "ok": True})
            except Exception as exc:  # noqa: BLE001 - report per notifier
                results.append(
                    {"provider": notifier["id"], "ok": False, "error": safe_error(exc)}
                )
        return {"ok": all(item["ok"] for item in results), "results": results}

    def start(self, ctx: ServiceContext) -> None:
        _migrate_legacy_settings(ctx)
        with self._lock:
            if self._monitor_thread is not None and self._monitor_thread.is_alive():
                return
            self._ctx = ctx
            self._stop = threading.Event()
            self._state_path = Path(ctx.data_dir) / "notifications-state.json"
            self._state = self._load_state()
            self._initialized = False
            self._run_id = None
            self._run_status = None
            self._item_status = {}
            self._notified_run_end = False
            self._subscription = ctx.manager.subscribe()
            try:
                while True:
                    self._outbox.get_nowait()
            except queue.Empty:
                pass
            self._status.update({"running": True, "started_at": now_iso()})
            stop = self._stop
            self._monitor_thread = threading.Thread(
                target=self._monitor_loop, args=(stop,), name="notifications-monitor", daemon=True
            )
            self._notify_thread = threading.Thread(
                target=self._notify_loop, args=(stop,), name="notifications-notify", daemon=True
            )
            self._monitor_thread.start()
            self._notify_thread.start()
        self._publish_status(force=True)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            subscription, self._subscription = self._subscription, None
            threads = [t for t in (self._monitor_thread, self._notify_thread) if t]
            self._monitor_thread = None
            self._notify_thread = None
        if subscription is not None and self._ctx is not None:
            try:
                self._ctx.manager.unsubscribe(subscription)
            except Exception:  # noqa: BLE001
                pass
        for thread in threads:
            thread.join(timeout=1)
        with self._lock:
            self._status["running"] = False
        self._publish_status(force=True)

    # -- monitor -----------------------------------------------------------
    def _monitor_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                config = self._ctx.current_config() if self._ctx else {}
                self._drain_events(config)
                self._reconcile(config, stop)
            except Exception:  # noqa: BLE001 - the loop must survive anything
                self._record_error("monitor", traceback.format_exc())
            stop.wait(1.0)

    def _drain_events(self, config: dict[str, Any]) -> None:
        if self._subscription is None:
            return
        while True:
            try:
                message = self._subscription.get_nowait()
            except queue.Empty:
                return
            if message.get("event") == ALERT_EVENT:
                self._handle_bus_alert(message.get("data"), config)

    def _handle_bus_alert(self, payload: Any, config: dict[str, Any]) -> None:
        alert = Alert.from_payload(payload)
        if alert is None:
            return
        level = str(config.get("notify_level") or "important")
        if not severity_at_least(alert.severity, level):
            return
        if alert.severity == "critical" and alert.run_id is not None:
            with self._lock:
                self._state.setdefault("open", {})[alert.key or alert.rule] = alert.run_id
                self._save_state()
        self._enqueue(alert)

    def _reconcile(self, config: dict[str, Any], stop: threading.Event) -> None:
        if self._ctx is None:
            return
        snapshot = self._ctx.manager.snapshot()
        run = snapshot.get("run")
        if not run:
            self._initialized = True
            return

        run_id = run.get("id")
        status = str(run.get("status") or "")
        if self._run_id != run_id:
            self._run_id = run_id
            self._run_status = status
            self._item_status = {item["id"]: item["status"] for item in run.get("items", [])}
            self._notified_run_end = False
            if self._initialized and snapshot.get("state") == "running":
                self._alert_run_started(config, run)
            self._initialized = True
            return

        if status != self._run_status:
            self._run_status = status
            if status in TERMINAL and not self._notified_run_end:
                self._notified_run_end = True
                self._alert_run_finished(config, run, snapshot)

        for item in run.get("items", []):
            item_id = item["id"]
            old = self._item_status.get(item_id)
            new = item["status"]
            self._item_status[item_id] = new
            if old == new or new not in {"failed", "success"}:
                continue
            if not self._is_leaf(run, item):
                continue
            if new == "failed":
                self._alert_item_failed(config, run, item, snapshot)
            else:
                self._alert_item_success(config, run, item)

    @staticmethod
    def _is_leaf(run: dict[str, Any], item: dict[str, Any]) -> bool:
        containers = {
            other["parent_id"] for other in run.get("items", []) if other["parent_id"] is not None
        }
        return item["id"] not in containers

    # -- lifecycle alerts --------------------------------------------------
    def _alert_run_started(self, config: dict[str, Any], run: dict[str, Any]) -> None:
        files = len({item["filename"] for item in run.get("items", []) if item["parent_id"] is None})
        self._maybe_alert(
            config,
            Alert(
                rule="run.started",
                severity="info",
                title=f"Run #{run['id']} started",
                lines=[f"{files} handoff(s) · engine {run.get('engine') or 'n/a'}"],
                key=f"run.started:{run['id']}",
                run_id=run["id"],
            ),
        )

    def _alert_run_finished(
        self, config: dict[str, Any], run: dict[str, Any], snapshot: dict[str, Any]
    ) -> None:
        status = str(run.get("status") or "")
        severity = "critical" if status == "failed" else "warning" if status == "cancelled" else "info"
        took = duration(run.get("started_at"), run.get("finished_at"))
        lines = [
            f"{run.get('completed_items', 0)}/{run.get('total_items', 0)} files · "
            f"{run.get('completed_steps', 0)}/{run.get('total_steps', 0)} steps"
            + (f" · {took}" if took else ""),
        ]
        parents = [item for item in run.get("items", []) if item["parent_id"] is None]
        if parents:
            lines.append("Finished:")
            for item in parents[:10]:
                mark = {"success": "✓", "failed": "✗", "cancelled": "–", "skipped": "–"}.get(
                    item["status"], "·"
                )
                item_took = duration(item.get("started_at"), item.get("finished_at"))
                lines.append(
                    f"  {mark} {item['filename']} ({item['status']}"
                    + (f", {item_took}" if item_took else "")
                    + ")"
                )
            if len(parents) > 10:
                lines.append(f"  … and {len(parents) - 10} more")
        failed = [item for item in run.get("items", []) if item["status"] == "failed"]
        leaves = [item for item in failed if self._is_leaf(run, item)]
        if leaves:
            lines.append("Errors:")
            for item in leaves[:5]:
                step = f"step {item['step_index']} " if item.get("step_index") else ""
                exit_code = item.get("exit_code")
                lines.append(
                    f"  {item['filename']} · {step}· exit {exit_code if exit_code is not None else '?'}"
                    f" · {item.get('note') or item.get('status')}"
                )
                tail = self._log_tail(snapshot, item["id"], config)
                if tail:
                    lines.extend(f"    {line}" for line in tail)
            if len(leaves) > 5:
                lines.append(f"  … and {len(leaves) - 5} more")
        self._maybe_alert(
            config,
            Alert(
                rule="run.finished",
                severity=severity,
                title=f"Run #{run['id']} finished · {status}",
                lines=lines,
                key=f"run.finished:{run['id']}",
                run_id=run["id"],
            ),
        )
        if status in {"success", "cancelled"}:
            self._resolve_open_incidents(run["id"])

    def _alert_item_failed(
        self,
        config: dict[str, Any],
        run: dict[str, Any],
        item: dict[str, Any],
        snapshot: dict[str, Any],
    ) -> None:
        step = f"step {item['step_index']} · " if item.get("step_index") else ""
        title = item.get("title") or item["filename"]
        lines = [
            f"{item['filename']} · {step}{title}",
            f"exit {item.get('exit_code') if item.get('exit_code') is not None else '?'}"
            f" · {item.get('note') or 'failed'}",
        ]
        tail = self._log_tail(snapshot, item["id"], config)
        if tail:
            lines.append("last lines:")
            lines.extend(f"  {line}" for line in tail)
        self._maybe_alert(
            config,
            Alert(
                rule="item.failed",
                severity="critical",
                title=f"Run #{run['id']} · item failed",
                lines=lines,
                key=f"item.failed:{item['id']}",
                run_id=run["id"],
            ),
        )

    def _alert_item_success(
        self, config: dict[str, Any], run: dict[str, Any], item: dict[str, Any]
    ) -> None:
        took = duration(item.get("started_at"), item.get("finished_at"))
        self._maybe_alert(
            config,
            Alert(
                rule="item.success",
                severity="info",
                title=f"Run #{run['id']} · item succeeded",
                lines=[item["filename"] + (f" ({took})" if took else "")],
                key=f"item.success:{item['id']}",
                run_id=run["id"],
            ),
        )

    def _resolve_open_incidents(self, run_id: int) -> None:
        with self._lock:
            open_items = dict(self._state.get("open", {}))
            keys = [key for key, value in open_items.items() if value == run_id]
            for key in keys:
                open_items.pop(key, None)
            self._state["open"] = open_items
            if keys:
                self._save_state()
        for key in keys:
            self._enqueue(
                Alert(
                    rule="run.resolved",
                    severity="info",
                    title=f"Run #{run_id} recovered",
                    lines=["The failing condition is resolved."],
                    key=key,
                    run_id=run_id,
                    resolve=True,
                )
            )

    # -- alerting ----------------------------------------------------------
    def _maybe_alert(self, config: dict[str, Any], alert: Alert) -> None:
        level = str(config.get("notify_level") or "important")
        setting = RULE_SETTING.get(alert.rule)
        if setting and not truthy(config.get(setting)):
            return
        if not severity_at_least(alert.severity, level):
            return
        now = time.time()
        cooldown = number(config.get("cooldown_seconds"), 300)
        key = alert.key or alert.rule
        with self._lock:
            last = float(self._state.get("sent", {}).get(key, 0) or 0)
            if cooldown > 0 and now - last < cooldown:
                return
            self._state.setdefault("sent", {})[key] = now
            if alert.severity == "critical" and alert.run_id is not None:
                self._state.setdefault("open", {})[key] = alert.run_id
            self._save_state()
        self._enqueue(alert)

    def _enqueue(self, alert: Alert) -> None:
        try:
            self._outbox.put_nowait(alert)
        except queue.Full:
            try:
                self._outbox.get_nowait()
            except queue.Empty:
                pass
            with self._lock:
                self._status["dropped"] += 1
            try:
                self._outbox.put_nowait(alert)
            except queue.Full:
                pass
        with self._lock:
            self._status["queue_depth"] = self._outbox.qsize()

    # -- notify ------------------------------------------------------------
    def _notify_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                alert = self._outbox.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._deliver(alert, stop)
            except Exception:  # noqa: BLE001
                self._record_error("notify", traceback.format_exc())
            with self._lock:
                self._status["queue_depth"] = self._outbox.qsize()

    def _deliver(self, alert: Alert, stop: threading.Event) -> None:
        if self._ctx is None:
            return
        config = self._ctx.current_config()
        notifiers = [item for item in NOTIFIERS if _configured(item, config)]
        if not notifiers:
            with self._lock:
                self._status["failed"] += 1
                self._status["last_error"] = "no notifiers configured"
            return
        if not self._take_rate_slot():
            with self._lock:
                self._status["dropped"] += 1
            return
        timeout = number(config.get("timeout_seconds"), 10)
        for notifier in notifiers:
            try:
                url, headers, payload = notifier["build"](config, alert)
            except Exception as exc:  # noqa: BLE001
                self._record_delivery(notifier["id"], alert, False, safe_error(exc))
                continue
            error = ""
            for attempt in range(3):
                try:
                    post_json(url, payload, headers, timeout)
                    error = ""
                    break
                except Exception as exc:  # noqa: BLE001
                    error = safe_error(exc)
                    if attempt < 2:
                        stop.wait(0.5 * (2**attempt))
            self._record_delivery(notifier["id"], alert, not error, error)

    def _take_rate_slot(self) -> bool:
        now = time.monotonic()
        while self._send_times and now - self._send_times[0] > 60:
            self._send_times.popleft()
        if len(self._send_times) >= MAX_SENDS_PER_MINUTE:
            return False
        self._send_times.append(now)
        return True

    def _record_delivery(self, provider: str, alert: Alert, ok: bool, error: str) -> None:
        with self._lock:
            if ok:
                self._status["sent"] += 1
            else:
                self._status["failed"] += 1
                self._status["last_error"] = f"{provider}: {error}"[:300]
            self._status["last_alert"] = {
                "rule": alert.rule,
                "provider": provider,
                "ok": ok,
                "at": now_iso(),
                "error": error,
            }
            self._status["notifiers"] = configured_notifier_ids(
                self._ctx.current_config() if self._ctx else {}
            )
        self._publish_status()

    # -- utilities ---------------------------------------------------------
    def _log_tail(
        self, snapshot: dict[str, Any], item_id: int, config: dict[str, Any]
    ) -> list[str]:
        if not truthy(config.get("include_log_tail")):
            return []
        limit = int(number(config.get("log_tail_lines"), 10))
        if limit <= 0:
            return []
        lines = [
            str(entry.get("text") or "")
            for entry in snapshot.get("logs", [])
            if entry.get("item_id") == item_id
        ][-limit:]
        out: list[str] = []
        budget = 1500
        for line in lines:
            if budget <= 0:
                break
            clipped = line[:budget]
            budget -= len(clipped)
            out.append(clipped)
        return out

    def _record_error(self, where: str, message: str) -> None:
        clean = " ".join(str(message or "").splitlines()[-1:])[:300]
        with self._lock:
            self._status["last_error"] = f"{where}: {clean}"
        self._publish_status(force=True)

    def _publish_status(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_publish < 2:
            return
        self._last_publish = now
        if self._ctx is None:
            return
        try:
            # A distinct event name keeps this status separate from the
            # watchdog's. The UI can subscribe to ``service`` when it wants.
            self._ctx.manager.publish(
                "service", {"id": self.id, "status": self.status({})}
            )
        except Exception:  # noqa: BLE001
            pass

    def _load_state(self) -> dict[str, Any]:
        default = {"sent": {}, "open": {}}
        path = self._state_path
        if path is None or not path.is_file():
            return default
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return default
            for key, value in default.items():
                data.setdefault(key, value)
            return data
        except (OSError, ValueError):
            return default

    def _save_state(self) -> None:
        path = self._state_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
            os.chmod(temp, 0o600)
            os.replace(temp, path)
        except OSError:
            pass


SERVICE = NotificationsService()
