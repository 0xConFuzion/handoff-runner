"""Watchdog service: detects stuck runs, waiting approvals, and app problems.

The watchdog does **not** deliver notifications. It publishes
:class:`handoff_runner.alerts.Alert` payloads as ``alert`` events on the app
event bus; the notifications service (or any other subscriber) decides how to
deliver them. It can optionally stop a stuck run or retry a failed one, and
those actions run here.

One daemon thread, wholly separate from the Flask and runner threads, does the
work. Every failure inside this plugin is contained so the app keeps working.
"""
from __future__ import annotations

import json
import os
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from handoff_runner.alerts import (
    ALERT_EVENT,
    Alert,
    now_iso,
    number,
    parse_ts,
    truthy,
)
from handoff_runner.plugin_api import BaseService, ServiceContext

TERMINAL = {"success", "failed", "cancelled", "skipped"}
ACTIVITY_EVENTS = {"log", "tool", "item", "run", "task_output", "task_status"}
PROBE_INTERVAL = 30.0

RULE_SETTING = {
    "approval.waiting": "notify_approval_waiting",
    "run.stuck": "notify_run_stuck",
    "run.task_stuck": "notify_task_stuck",
    "app.db_error": "notify_app_error",
    "disk.low": "notify_disk_low",
}


class WatchdogService(BaseService):
    id = "watchdog"
    name = "Watchdog"
    version = "1.1.0"
    description = (
        "Detects stuck runs, waiting approvals, and app problems, and can stop "
        "or retry runs. Alerts go to the notifications service."
    )
    config_schema = [
        {"key": "notify_run_stuck", "label": "Detect stuck runs", "type": "switch", "default": "1"},
        {"key": "notify_task_stuck", "label": "Detect idle background tasks", "type": "switch", "default": "1"},
        {"key": "notify_approval_waiting", "label": "Detect waiting approvals", "type": "switch", "default": "1"},
        {"key": "notify_app_error", "label": "Detect app/database errors", "type": "switch", "default": "1"},
        {"key": "notify_disk_low", "label": "Detect low disk space", "type": "switch", "default": "1"},
        {"key": "approval_wait_minutes", "label": "Approval waiting threshold (minutes)", "type": "number", "default": "2"},
        {"key": "stuck_after_minutes", "label": "Stuck after (minutes without output)", "type": "number", "default": "10"},
        {"key": "disk_low_gb", "label": "Low disk threshold (GB)", "type": "number", "default": "1"},
        {"key": "cooldown_seconds", "label": "Repeat cooldown (seconds)", "type": "number", "default": "300"},
        {"key": "auto_stop_stuck", "label": "Stop a stuck run automatically", "type": "switch", "default": "0"},
        {"key": "auto_retry_failed", "label": "Retry a failed run automatically", "type": "switch", "default": "0"},
        {"key": "max_auto_retries", "label": "Maximum automatic retries per run", "type": "number", "default": "1"},
    ]
    config_actions: list[dict[str, Any]] = []

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._ctx: ServiceContext | None = None
        self._stop = threading.Event()
        self._subscription: Any = None
        self._thread: threading.Thread | None = None
        self._state_path: Path | None = None
        self._state: dict[str, Any] = {"sent": {}, "retries": {}, "stopped": []}
        self._status: dict[str, Any] = {
            "running": False,
            "started_at": None,
            "last_alert": None,
            "last_error": "",
            "stopped_runs": 0,
            "retries": 0,
        }
        self._last_publish = 0.0
        self._initialized = False
        self._run_id: int | None = None
        self._run_status: str | None = None
        self._handled_run_end = False
        self._last_activity = time.monotonic()
        self._approval_key: str | None = None
        self._approval_since = 0.0
        self._last_probe = 0.0

    # -- contract ----------------------------------------------------------
    def validate(self, options: dict[str, Any]) -> None:
        for key, low, high in (
            ("approval_wait_minutes", 1, 1440),
            ("stuck_after_minutes", 1, 1440),
            ("disk_low_gb", 0, 100000),
            ("cooldown_seconds", 0, 86400),
            ("max_auto_retries", 0, 10),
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

    def start(self, ctx: ServiceContext) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._ctx = ctx
            self._stop = threading.Event()
            self._state_path = Path(ctx.data_dir) / "watchdog-state.json"
            self._state = self._load_state()
            self._initialized = False
            self._run_id = None
            self._run_status = None
            self._handled_run_end = False
            self._approval_key = None
            self._approval_since = 0.0
            self._last_activity = time.monotonic()
            self._last_probe = 0.0
            self._subscription = ctx.manager.subscribe()
            self._status.update({"running": True, "started_at": now_iso()})
            self._thread = threading.Thread(
                target=self._monitor_loop, args=(self._stop,), name="watchdog-monitor", daemon=True
            )
            self._thread.start()
        self._publish_status(force=True)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            subscription, self._subscription = self._subscription, None
            thread, self._thread = self._thread, None
        if subscription is not None and self._ctx is not None:
            try:
                self._ctx.manager.unsubscribe(subscription)
            except Exception:  # noqa: BLE001
                pass
        if thread is not None:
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
            except Exception:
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
            self._handled_run_end = False
            self._last_activity = self._activity_from_logs(snapshot, run)
            self._initialized = True
            return

        if status != self._run_status:
            self._run_status = status
            if status in TERMINAL and not self._handled_run_end:
                self._handled_run_end = True
                self._maybe_auto_retry(config, run, stop)

        self._check_approval(config, snapshot)
        if state == "running":
            latest = self._activity_from_logs(snapshot, run)
            if latest > self._last_activity:
                self._last_activity = latest
            has_tasks = self._check_tasks(config, snapshot, run)
            if not has_tasks:
                self._check_stuck(config, run, stop)

    def _activity_from_logs(self, snapshot: dict[str, Any], run: dict[str, Any]) -> float:
        item_ids = {item["id"] for item in run.get("items", [])}
        latest = None
        for entry in snapshot.get("logs", []):
            if entry.get("item_id") in item_ids:
                parsed = parse_ts(entry.get("ts"))
                if parsed is not None and (latest is None or parsed > latest):
                    latest = parsed
        if latest is None:
            return time.monotonic()
        age = max(0.0, (datetime.now(timezone.utc) - latest).total_seconds())
        return time.monotonic() - age

    # -- detection ---------------------------------------------------------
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
        threshold = number(config.get("approval_wait_minutes"), 2) * 60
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

    def _check_tasks(
        self,
        config: dict[str, Any],
        snapshot: dict[str, Any],
        run: dict[str, Any],
    ) -> bool:
        """Alert on idle background tasks; true when any are still active."""
        tasks = [
            task
            for task in (snapshot.get("tasks") or [])
            if str(task.get("status") or "") in {"running", "waiting"}
        ]
        if not tasks:
            return False
        threshold = number(config.get("stuck_after_minutes"), 10) * 60
        now = datetime.now(timezone.utc)
        for task in tasks:
            parsed = parse_ts(task.get("last_activity") or task.get("started_at"))
            idle = (now - parsed).total_seconds() if parsed else threshold
            if idle < threshold:
                continue
            run_id = run.get("id")
            self._maybe_alert(
                config,
                Alert(
                    rule="run.task_stuck",
                    severity="warning",
                    title="Background task may be stuck",
                    lines=[
                        f"{task.get('title') or task.get('id')} · "
                        f"{task.get('status')}",
                        f"no output for {int(idle // 60)} min",
                        f"run #{run_id}",
                    ],
                    key=f"run.task_stuck:{run_id}:{task.get('id')}",
                    run_id=run_id if isinstance(run_id, int) else None,
                ),
            )
        return True

    def _check_stuck(
        self, config: dict[str, Any], run: dict[str, Any], stop: threading.Event
    ) -> None:
        threshold = number(config.get("stuck_after_minutes"), 10) * 60
        idle = time.monotonic() - self._last_activity
        if idle < threshold:
            return
        run_id = run["id"]
        if truthy(config.get("auto_stop_stuck")):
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
            (item for item in run.get("items", []) if item["status"] not in TERMINAL),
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
        if run.get("status") != "failed" or not truthy(config.get("auto_retry_failed")):
            return
        if self._ctx is None or self._ctx.manager.is_running or stop.is_set():
            return
        run_id = run["id"]
        with self._lock:
            attempts = int(self._state.get("retries", {}).get(str(run_id), 0))
        maximum = int(number(config.get("max_auto_retries"), 1))
        if attempts >= maximum:
            return
        containers = {
            item["parent_id"] for item in run.get("items", []) if item["parent_id"] is not None
        }
        failed_ids = [
            item["id"]
            for item in run.get("items", [])
            if item["status"] == "failed" and item["id"] not in containers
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
            import shutil

            usage = shutil.disk_usage(self._ctx.data_dir)
            limit = number(config.get("disk_low_gb"), 1) * 1024**3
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

    # -- alerting ----------------------------------------------------------
    def _maybe_alert(self, config: dict[str, Any], alert: Alert) -> None:
        setting = RULE_SETTING.get(alert.rule)
        if setting and not truthy(config.get(setting)):
            return
        now = time.time()
        cooldown = number(config.get("cooldown_seconds"), 300)
        key = alert.key or alert.rule
        with self._lock:
            last = float(self._state.get("sent", {}).get(key, 0) or 0)
            if cooldown > 0 and now - last < cooldown:
                return
            self._state.setdefault("sent", {})[key] = now
            self._save_state()
        if self._ctx is not None:
            try:
                self._ctx.manager.publish(ALERT_EVENT, alert.to_payload())
            except Exception as exc:  # noqa: BLE001
                self._record_error("publish", str(exc))
        with self._lock:
            self._status["last_alert"] = {
                "rule": alert.rule,
                "severity": alert.severity,
                "title": alert.title,
                "at": now_iso(),
            }
        self._publish_status()

    # -- utilities ---------------------------------------------------------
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
            self._ctx.manager.publish(
                "service", {"id": self.id, "status": self.status({})}
            )
        except Exception:  # noqa: BLE001
            pass

    def _load_state(self) -> dict[str, Any]:
        default = {"sent": {}, "retries": {}, "stopped": []}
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
