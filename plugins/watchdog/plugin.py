"""Watchdog service: monitors Handoff Runner and sends notifications.

Runs two daemon threads that are wholly separate from the Flask and runner
threads:

  * ``watchdog-monitor`` consumes RunManager events, reconciles against the
    live snapshot, runs periodic probes, and applies the rule engine.
  * ``watchdog-notify`` drains a bounded outbox, formats one payload per
    configured notifier, and posts it with retries.

The app only ever calls ``start(ctx)`` and ``stop()``; every failure inside
this plugin is contained so the application keeps working.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import threading
import time
import traceback
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from handoff_runner.plugin_api import BaseService, ServiceContext

SEVERITIES = {"info": 1, "warning": 2, "critical": 3}
LEVELS = {"errors": 3, "important": 2, "everything": 1}

RULE_SEVERITY = {
    "run.started": "info",
    "run.finished": "info",
    "run.resolved": "info",
    "item.success": "info",
    "item.failed": "critical",
    "approval.waiting": "warning",
    "run.stuck": "critical",
    "app.db_error": "critical",
    "disk.low": "warning",
    "test": "warning",
}

RULE_SETTING = {
    "run.started": "notify_run_started",
    "run.finished": "notify_run_finished",
    "item.success": "notify_item_success",
    "item.failed": "notify_item_failed",
    "approval.waiting": "notify_approval_waiting",
    "run.stuck": "notify_run_stuck",
    "app.db_error": "notify_app_error",
    "disk.low": "notify_disk_low",
}

TERMINAL = {"success", "failed", "cancelled", "skipped"}
ACTIVITY_EVENTS = {"log", "tool", "item", "run"}
MAX_OUTBOX = 100
MAX_SENDS_PER_MINUTE = 20
PROBE_INTERVAL = 30.0


# -- helpers ---------------------------------------------------------------
def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def _number(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _duration(start: Any, end: Any) -> str:
    a, b = _parse_ts(start), _parse_ts(end)
    if a is None or b is None:
        return ""
    seconds = max(0, int((b - a).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a webhook can never downgrade to plain HTTP."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = 10,
) -> int:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(request, timeout=timeout) as response:
        response.read()
        return int(getattr(response, "status", 200) or 200)


def _safe_error(exc: BaseException) -> str:
    """Describe an error without leaking the webhook URL or token."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return f"connection error ({type(exc.reason).__name__})"
    return type(exc).__name__


def _check_url(value: str, label: str, allow_local_http: bool = False) -> None:
    parsed = urlparse(str(value or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{label} must be a full URL.")
    host = (parsed.hostname or "").lower()
    local = host in {"localhost", "127.0.0.1", "::1"} or host.startswith("127.")
    if parsed.scheme != "https" and not (allow_local_http and local):
        raise ValueError(f"{label} must use https:// (http:// is allowed only for localhost).")


# -- alerts ----------------------------------------------------------------
@dataclass
class Alert:
    rule: str
    severity: str
    title: str
    lines: list[str] = field(default_factory=list)
    key: str = ""
    run_id: int | None = None
    resolve: bool = False

    def message(self) -> str:
        head = f"[{self.severity.upper()}] {self.title}"
        return "\n".join([head, *self.lines]) if self.lines else head

    def envelope(self) -> dict[str, Any]:
        return {
            "source": "handoff-runner",
            "rule": self.rule,
            "severity": self.severity,
            "title": self.title,
            "message": self.message(),
            "run_id": self.run_id,
            "ts": _now_iso(),
        }


def _text(alert: Alert, limit: int | None = None) -> str:
    message = alert.message()
    if limit and len(message) > limit:
        return message[: limit - 1] + "…"
    return message


# -- notifier adapters ------------------------------------------------------
def _build_slack(config: dict[str, Any], alert: Alert):
    return config.get("slack_webhook_url"), {}, {"text": _text(alert, 39000)}


def _build_discord(config: dict[str, Any], alert: Alert):
    return config.get("discord_webhook_url"), {}, {"content": _text(alert, 2000)}


def _build_telegram(config: dict[str, Any], alert: Alert):
    token = str(config.get("telegram_bot_token") or "")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": str(config.get("telegram_chat_id") or ""),
        "text": _text(alert, 4096),
        "disable_web_page_preview": True,
    }
    return url, {}, payload


def _build_pushover(config: dict[str, Any], alert: Alert):
    payload = {
        "token": str(config.get("pushover_app_token") or ""),
        "user": str(config.get("pushover_user_key") or ""),
        "title": alert.title[:100],
        "message": _text(alert, 1024),
    }
    return "https://api.pushover.net/1/messages.json", {}, payload


def _build_opsgenie(config: dict[str, Any], alert: Alert):
    headers = {"Authorization": f"GenieKey {config.get('opsgenie_api_key')}"}
    payload = {
        "message": alert.title[:130] or alert.rule,
        "description": _text(alert, 15000),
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
            "custom_details": {"message": _text(alert, 8000), "rule": alert.rule},
        },
    }
    return "https://events.pagerduty.com/v2/enqueue", {}, payload


def _build_gotify(config: dict[str, Any], alert: Alert):
    server = str(config.get("gotify_server_url") or "").rstrip("/")
    headers = {"X-Gotify-Key": str(config.get("gotify_app_token") or "")}
    payload = {
        "title": alert.title[:100],
        "message": _text(alert),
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


# -- the service -------------------------------------------------------------
class WatchdogService(BaseService):
    id = "watchdog"
    name = "Watchdog"
    version = "1.0.0"
    description = "Monitors runs and app health in the background and sends notifications."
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
        {"key": "notify_approval_waiting", "label": "Notify when an approval is waiting", "type": "switch", "default": "1"},
        {"key": "notify_run_stuck", "label": "Notify when a run looks stuck", "type": "switch", "default": "1"},
        {"key": "notify_app_error", "label": "Notify on app/database errors", "type": "switch", "default": "1"},
        {"key": "notify_disk_low", "label": "Notify on low disk space", "type": "switch", "default": "1"},
        {"key": "approval_wait_minutes", "label": "Approval waiting threshold (minutes)", "type": "number", "default": "2"},
        {"key": "stuck_after_minutes", "label": "Stuck after (minutes without output)", "type": "number", "default": "10"},
        {"key": "disk_low_gb", "label": "Low disk threshold (GB)", "type": "number", "default": "1"},
        {"key": "cooldown_seconds", "label": "Repeat cooldown (seconds)", "type": "number", "default": "300"},
        {"key": "timeout_seconds", "label": "Webhook timeout (seconds)", "type": "number", "default": "10"},
        {"key": "include_log_tail", "label": "Include recent log lines with errors", "type": "switch", "default": "1"},
        {"key": "log_tail_lines", "label": "Log lines to include", "type": "number", "default": "10"},
        {"key": "auto_stop_stuck", "label": "Stop a stuck run automatically", "type": "switch", "default": "0"},
        {"key": "auto_retry_failed", "label": "Retry a failed run automatically", "type": "switch", "default": "0"},
        {"key": "max_auto_retries", "label": "Maximum automatic retries per run", "type": "number", "default": "1"},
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
        self._state: dict[str, Any] = {"sent": {}, "retries": {}, "stopped": [], "open": {}}
        self._status: dict[str, Any] = {
            "running": False,
            "started_at": None,
            "sent": 0,
            "failed": 0,
            "dropped": 0,
            "last_alert": None,
            "last_error": "",
            "stopped_runs": 0,
            "retries": 0,
            "queue_depth": 0,
            "notifiers": [],
        }
        self._last_publish = 0.0
        self._send_times: deque[float] = deque(maxlen=MAX_SENDS_PER_MINUTE)
        # Run tracking.
        self._initialized = False
        self._run_id: int | None = None
        self._run_status: str | None = None
        self._item_status: dict[int, str] = {}
        self._notified_run_end = False
        self._last_activity = time.monotonic()
        self._approval_key: str | None = None
        self._approval_since = 0.0
        self._last_probe = 0.0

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
                _check_url(value, label, allow_local_http=local)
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
            ("approval_wait_minutes", 1, 1440),
            ("stuck_after_minutes", 1, 1440),
            ("disk_low_gb", 0, 100000),
            ("cooldown_seconds", 0, 86400),
            ("timeout_seconds", 1, 120),
            ("log_tail_lines", 0, 100),
            ("max_auto_retries", 0, 10),
        ):
            raw = options.get(key)
            if raw in (None, ""):
                continue
            value = _number(raw, -1)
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
            lines=["Sent at " + _now_iso(), f"{len(notifiers)} notifier(s) configured."],
        )
        results = []
        for notifier in notifiers:
            try:
                url, headers, payload = notifier["build"](config, alert)
                _post_json(url, payload, headers, _number(config.get("timeout_seconds"), 10))
                results.append({"provider": notifier["id"], "ok": True})
            except Exception as exc:  # noqa: BLE001 - report per notifier
                results.append(
                    {"provider": notifier["id"], "ok": False, "error": _safe_error(exc)}
                )
        return {"ok": all(item["ok"] for item in results), "results": results}

    def start(self, ctx: ServiceContext) -> None:
        with self._lock:
            if self._monitor_thread is not None and self._monitor_thread.is_alive():
                return
            self._ctx = ctx
            self._stop.clear()
            self._state_path = Path(ctx.data_dir) / "watchdog-state.json"
            self._state = self._load_state()
            self._initialized = False
            self._run_id = None
            self._run_status = None
            self._item_status = {}
            self._notified_run_end = False
            self._approval_key = None
            self._approval_since = 0.0
            self._last_activity = time.monotonic()
            self._last_probe = 0.0
            self._subscription = ctx.manager.subscribe()
            try:
                while True:
                    self._outbox.get_nowait()
            except queue.Empty:
                pass
            self._status.update({"running": True, "started_at": _now_iso()})
            stop = self._stop
            self._monitor_thread = threading.Thread(
                target=self._monitor_loop, args=(stop,), name="watchdog-monitor", daemon=True
            )
            self._notify_thread = threading.Thread(
                target=self._notify_loop, args=(stop,), name="watchdog-notify", daemon=True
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
                self._drain_events()
                self._reconcile(config, stop)
                if time.monotonic() - self._last_probe >= PROBE_INTERVAL:
                    self._last_probe = time.monotonic()
                    self._probe(config)
            except Exception:  # noqa: BLE001 - the loop must survive anything
                self._record_error("monitor", traceback.format_exc())
            stop.wait(1.0)

    def _drain_events(self) -> None:
        if self._subscription is None:
            return
        while True:
            try:
                message = self._subscription.get_nowait()
            except queue.Empty:
                return
            if message.get("event") in ACTIVITY_EVENTS:
                self._last_activity = time.monotonic()

    def _reconcile(self, config: dict[str, Any], stop: threading.Event) -> None:
        if self._ctx is None:
            return
        snapshot = self._ctx.manager.snapshot()
        state = snapshot.get("state")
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
            self._last_activity = self._activity_from_logs(snapshot, run)
            if self._initialized and state == "running":
                self._alert_run_started(config, run)
            self._initialized = True
            return

        if status != self._run_status:
            self._run_status = status
            if status in TERMINAL and not self._notified_run_end:
                self._notified_run_end = True
                self._alert_run_finished(config, run, snapshot)
                self._maybe_auto_retry(config, run, stop)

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

        self._check_approval(config, snapshot)
        if state == "running":
            # Re-derive activity from the log buffer so a dropped SSE event
            # can never make a busy run look stuck.
            latest = self._activity_from_logs(snapshot, run)
            if latest > self._last_activity:
                self._last_activity = latest
            self._check_stuck(config, run, stop)

    @staticmethod
    def _is_leaf(run: dict[str, Any], item: dict[str, Any]) -> bool:
        containers = {
            other["parent_id"] for other in run.get("items", []) if other["parent_id"] is not None
        }
        return item["id"] not in containers

    def _activity_from_logs(self, snapshot: dict[str, Any], run: dict[str, Any]) -> float:
        item_ids = {item["id"] for item in run.get("items", [])}
        latest = None
        for entry in snapshot.get("logs", []):
            if entry.get("item_id") in item_ids:
                parsed = _parse_ts(entry.get("ts"))
                if parsed is not None and (latest is None or parsed > latest):
                    latest = parsed
        if latest is None:
            return time.monotonic()
        age = max(0.0, (datetime.now(timezone.utc) - latest).total_seconds())
        return time.monotonic() - age

    # -- rules -------------------------------------------------------------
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
        duration = _duration(run.get("started_at"), run.get("finished_at"))
        lines = [
            f"{run.get('completed_items', 0)}/{run.get('total_items', 0)} files · "
            f"{run.get('completed_steps', 0)}/{run.get('total_steps', 0)} steps"
            + (f" · {duration}" if duration else ""),
        ]
        parents = [item for item in run.get("items", []) if item["parent_id"] is None]
        if parents:
            lines.append("Finished:")
            for item in parents[:10]:
                mark = {"success": "✓", "failed": "✗", "cancelled": "–", "skipped": "–"}.get(
                    item["status"], "·"
                )
                took = _duration(item.get("started_at"), item.get("finished_at"))
                lines.append(
                    f"  {mark} {item['filename']} ({item['status']}"
                    + (f", {took}" if took else "")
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
        alert = Alert(
            rule="run.finished",
            severity=severity,
            title=f"Run #{run['id']} finished · {status}",
            lines=lines,
            key=f"run.finished:{run['id']}",
            run_id=run["id"],
        )
        self._maybe_alert(config, alert)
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
        took = _duration(item.get("started_at"), item.get("finished_at"))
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

    def _check_approval(self, config: dict[str, Any], snapshot: dict[str, Any]) -> None:
        approval = snapshot.get("pending_approval")
        if not approval:
            self._approval_key = None
            self._approval_since = 0.0
            return
        key = str(approval.get("id") or "")
        if key != self._approval_key:
            self._approval_key = key
            self._approval_since = time.monotonic()
            return
        threshold = _number(config.get("approval_wait_minutes"), 2) * 60
        if time.monotonic() - self._approval_since < threshold:
            return
        self._maybe_alert(
            config,
            Alert(
                rule="approval.waiting",
                severity="warning",
                title="Tool approval is waiting",
                lines=[
                    f"{approval.get('tool_name') or 'tool'} · {approval.get('summary') or ''}",
                    f"waiting {int(time.monotonic() - self._approval_since)}s",
                ],
                key=f"approval.waiting:{key}",
            ),
        )

    def _check_stuck(
        self, config: dict[str, Any], run: dict[str, Any], stop: threading.Event
    ) -> None:
        threshold = _number(config.get("stuck_after_minutes"), 10) * 60
        idle = time.monotonic() - self._last_activity
        if idle < threshold:
            return
        run_id = run["id"]
        if _truthy(config.get("auto_stop_stuck")):
            with self._lock:
                stopped = run_id in self._state.get("stopped", [])
            if not stopped and self._ctx is not None and not stop.is_set():
                try:
                    self._ctx.manager.stop()
                except Exception as exc:  # noqa: BLE001
                    self._record_error("auto-stop", str(exc))
                else:
                    with self._lock:
                        self._state.setdefault("stopped", []).append(run_id)
                        self._save_state()
                        self._status["stopped_runs"] += 1
                    self._publish_status(force=True)
        current = next(
            (
                item
                for item in run.get("items", [])
                if item["status"] not in TERMINAL
            ),
            None,
        )
        self._maybe_alert(
            config,
            Alert(
                rule="run.stuck",
                severity="critical",
                title=f"Run #{run_id} looks stuck",
                lines=[
                    f"no output for {int(idle // 60)} min",
                    f"current: {current['filename']}" if current else "current: unknown",
                ],
                key=f"run.stuck:{run_id}",
                run_id=run_id,
            ),
        )

    def _maybe_auto_retry(
        self, config: dict[str, Any], run: dict[str, Any], stop: threading.Event
    ) -> None:
        if run.get("status") != "failed" or not _truthy(config.get("auto_retry_failed")):
            return
        if self._ctx is None or self._ctx.manager.is_running or stop.is_set():
            return
        run_id = run["id"]
        with self._lock:
            attempts = int(self._state.get("retries", {}).get(str(run_id), 0))
        maximum = int(_number(config.get("max_auto_retries"), 1))
        if attempts >= maximum:
            return
        failed_ids = [
            item["id"] for item in run.get("items", [])
            if item["status"] == "failed" and self._is_leaf(run, item)
        ]
        if not failed_ids:
            return
        with self._lock:
            self._state.setdefault("retries", {})[str(run_id)] = attempts + 1
            self._save_state()
        try:
            self._ctx.retry_failed(run_id, failed_ids, False)
        except Exception as exc:  # noqa: BLE001
            self._record_error("auto-retry", str(exc))
            return
        with self._lock:
            self._status["retries"] += 1
        self._publish_status(force=True)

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
        level = LEVELS.get(str(config.get("notify_level") or "important"), 2)
        setting = RULE_SETTING.get(alert.rule)
        if setting and not _truthy(config.get(setting)):
            return
        if SEVERITIES.get(alert.severity, 1) < level:
            return
        now = time.time()
        cooldown = _number(config.get("cooldown_seconds"), 300)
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
        timeout = _number(config.get("timeout_seconds"), 10)
        for notifier in notifiers:
            try:
                url, headers, payload = notifier["build"](config, alert)
            except Exception as exc:  # noqa: BLE001
                self._record_delivery(notifier["id"], alert, False, _safe_error(exc))
                continue
            error = ""
            for attempt in range(3):
                try:
                    _post_json(url, payload, headers, timeout)
                    error = ""
                    break
                except Exception as exc:  # noqa: BLE001
                    error = _safe_error(exc)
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

    def _record_delivery(
        self, provider: str, alert: Alert, ok: bool, error: str
    ) -> None:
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
                "at": _now_iso(),
                "error": error,
            }
            self._status["notifiers"] = configured_notifier_ids(
                self._ctx.current_config() if self._ctx else {}
            )
        self._publish_status()

    # -- probes ------------------------------------------------------------
    def _probe(self, config: dict[str, Any]) -> None:
        if self._ctx is None:
            return
        try:
            self._ctx.store.get_settings()
        except Exception as exc:  # noqa: BLE001
            self._maybe_alert(
                config,
                Alert(
                    rule="app.db_error",
                    severity="critical",
                    title="Database error",
                    lines=[str(exc)[:200]],
                    key="app.db_error",
                ),
            )
        try:
            usage = shutil.disk_usage(self._ctx.data_dir)
            limit = _number(config.get("disk_low_gb"), 1) * 1024**3
            if usage.free < limit:
                self._maybe_alert(
                    config,
                    Alert(
                        rule="disk.low",
                        severity="warning",
                        title="Low disk space",
                        lines=[f"{usage.free / 1024**3:.1f} GB free in {self._ctx.data_dir}"],
                        key="disk.low",
                    ),
                )
        except OSError:
            pass
        with self._lock:
            self._status["notifiers"] = configured_notifier_ids(config)

    # -- small utilities ---------------------------------------------------
    def _log_tail(
        self, snapshot: dict[str, Any], item_id: int, config: dict[str, Any]
    ) -> list[str]:
        if not _truthy(config.get("include_log_tail")):
            return []
        limit = int(_number(config.get("log_tail_lines"), 10))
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
            self._ctx.manager.publish("watchdog", self.status({}))
        except Exception:  # noqa: BLE001
            pass

    def _load_state(self) -> dict[str, Any]:
        default = {"sent": {}, "retries": {}, "stopped": [], "open": {}}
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


SERVICE = WatchdogService()
