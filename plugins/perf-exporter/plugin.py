"""Performance exporter service: file snapshots, webhook push, and alerts.

The service is deliberately read-only with respect to the collector: it opens
``data/perf.db`` through :class:`PerfStore`, never initializes or writes it, and
does nothing while tracking is disabled. Every tick:

* writes ``data/perf-export/latest.json`` (atomic replace) with the latest
  sample, totals, recent runs, and model aggregates;
* optionally POSTs the same JSON to a configured webhook;
* evaluates thermal/memory/stall thresholds and publishes ``alert`` events on
  the app event bus, which the bundled notifications service can deliver.

Alerts resolve when the condition clears. A cooldown keeps a flapping value
from spamming the notifier. All failures are contained inside the thread.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from handoff_runner.alerts import (
    ALERT_EVENT,
    Alert,
    check_url,
    now_iso,
    number,
    post_json,
    safe_error,
    truthy,
)
from handoff_runner.performance.storage import SAMPLE_FIELDS, PerfStore
from handoff_runner.plugin_api import BaseService, ServiceContext

MIN_INTERVAL = 10.0
MAX_INTERVAL = 3600.0
DEFAULT_INTERVAL = 60.0
ALERT_TICK = 15.0
FAILURE_ALERT_AFTER = 3

LATEST_FIELDS = SAMPLE_FIELDS


class PerfExporterService(BaseService):
    id = "perf-exporter"
    name = "Performance exporter"
    version = "1.0.0"
    description = (
        "Snapshots performance history to JSON, optionally POSTs it to a "
        "webhook, and alerts on hot CPUs/GPUs, high app memory, and a stalled "
        "sampler."
    )
    config_schema = [
        {"key": "export_enabled", "label": "Write JSON snapshots", "type": "switch", "default": "1"},
        {"key": "export_interval_seconds", "label": "Export every (seconds)", "type": "number", "default": "60"},
        {"key": "export_runs", "label": "Runs per snapshot", "type": "number", "default": "20"},
        {"key": "export_url", "label": "POST snapshot URL", "type": "secret", "optional": True},
        {"key": "export_timeout_seconds", "label": "Webhook timeout (seconds)", "type": "number", "default": "10"},
        {"key": "alerts_enabled", "label": "Raise performance alerts", "type": "switch", "default": "1"},
        {"key": "cpu_temp_c", "label": "CPU temperature threshold (°C, 0 = off)", "type": "number", "default": "85"},
        {"key": "gpu_temp_c", "label": "GPU temperature threshold (°C, 0 = off)", "type": "number", "default": "85"},
        {"key": "app_memory_mb", "label": "App memory threshold (MB, 0 = off)", "type": "number", "default": "4096"},
        {"key": "stalled_after_seconds", "label": "Sampler stalled after (seconds, 0 = off)", "type": "number", "default": "300"},
        {"key": "cooldown_seconds", "label": "Repeat alert cooldown (seconds)", "type": "number", "default": "600"},
    ]
    config_actions = [{"id": "export_now", "label": "Export now"}]

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._ctx: ServiceContext | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state_path: Path | None = None
        self._state: dict[str, Any] = {"sent": {}, "active": {}}
        self._started_mono = 0.0
        self._next_export = 0.0
        self._failures = 0
        self._last_publish = 0.0
        self._status: dict[str, Any] = {
            "running": False,
            "started_at": None,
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

    # -- contract ----------------------------------------------------------
    def validate(self, options: dict[str, Any]) -> None:
        for key, low, high in (
            ("export_interval_seconds", MIN_INTERVAL, MAX_INTERVAL),
            ("export_runs", 1, 200),
            ("export_timeout_seconds", 1, 60),
            ("cpu_temp_c", 0, 150),
            ("gpu_temp_c", 0, 150),
            ("app_memory_mb", 0, 10_000_000),
            ("stalled_after_seconds", 0, 86_400),
            ("cooldown_seconds", 0, 86_400),
        ):
            raw = options.get(key)
            if raw in (None, ""):
                continue
            value = number(raw, -1)
            if value < low or value > high:
                raise ValueError(f"{key} must be between {low} and {high}.")
        url = str(options.get("export_url") or "").strip()
        if url:
            check_url(url, "Export URL", allow_local_http=True)

    def status(self, options: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._status))

    def action(self, action_id: str, options: dict[str, Any]) -> dict[str, Any]:
        if action_id != "export_now":
            raise RuntimeError(f"Unknown action: {action_id}")
        ctx = self._ctx
        if ctx is None:
            raise RuntimeError("The exporter is not running.")
        settings = ctx.store.get_settings()
        if not truthy(settings.get("perf_enabled")):
            raise RuntimeError("Performance tracking is off, so there is nothing to export.")
        store = self._store(ctx)
        if store is None:
            raise RuntimeError("No performance history exists yet.")
        payload = self._build_payload(store, settings, options)
        path = self._write(payload)
        pushed = self._push(payload, options)
        return {
            "ok": True,
            "path": str(path),
            "bytes": path.stat().st_size if path.is_file() else 0,
            "pushed": pushed,
            "message": "Snapshot written and pushed." if pushed else "Snapshot written.",
        }

    def start(self, ctx: ServiceContext) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._ctx = ctx
            self._stop = threading.Event()
            self._state_path = Path(ctx.data_dir) / "perf-exporter-state.json"
            self._state = self._load_state()
            self._started_mono = time.monotonic()
            self._next_export = 0.0
            self._failures = 0
            self._status.update({"running": True, "started_at": now_iso(), "last_error": ""})
            self._thread = threading.Thread(
                target=self._loop, args=(self._stop,), name="perf-exporter", daemon=True
            )
            self._thread.start()
        self._publish_status(force=True)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=2)
        with self._lock:
            self._status["running"] = False
        self._publish_status(force=True)

    # -- thread ------------------------------------------------------------
    def _loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                ctx = self._ctx
                if ctx is None:
                    return
                config = ctx.current_config()
                self._tick(ctx, config)
            except Exception:  # noqa: BLE001 - the service must never break the app
                self._record_error("loop", traceback.format_exc())
            stop.wait(ALERT_TICK)

    def _tick(self, ctx: ServiceContext, config: dict[str, Any]) -> None:
        try:
            settings = ctx.store.get_settings()
        except Exception:  # noqa: BLE001
            self._record_error("settings", "could not read settings")
            return
        if not truthy(settings.get("perf_enabled")):
            with self._lock:
                changed = bool(self._status["tracking"])
                self._status["tracking"] = False
            self._resolve_all()
            if changed:
                self._publish_status(force=True)
            return

        store = self._store(ctx)
        if store is None:
            with self._lock:
                self._status["tracking"] = False
            return
        try:
            latest = store.latest_sample()
            stats = store.db_stats()
        except sqlite3.Error:
            self._record_error("read", "performance database is not readable yet")
            return

        with self._lock:
            self._status["tracking"] = True
        self._evaluate_alerts(config, latest or {}, stats)
        if time.monotonic() >= self._next_export:
            if stats.get("samples") or stats.get("runs"):
                self._export(store, settings, config)
            else:
                # The collector exists but has not written anything yet (or
                # the history was just reset). Try again shortly instead of
                # publishing an empty snapshot.
                self._next_export = time.monotonic() + ALERT_TICK

    def _export(
        self,
        store: PerfStore,
        settings: dict[str, Any],
        config: dict[str, Any],
    ) -> None:
        if not truthy(config.get("export_enabled")):
            return
        interval = number(config.get("export_interval_seconds"), DEFAULT_INTERVAL)
        interval = max(MIN_INTERVAL, min(MAX_INTERVAL, interval))
        self._next_export = time.monotonic() + interval
        try:
            payload = self._build_payload(store, settings, config)
            path = self._write(payload)
        except Exception as exc:  # noqa: BLE001
            self._record_error("export", safe_error(exc))
            return
        with self._lock:
            self._status["last_export_at"] = now_iso()
            self._status["last_export_bytes"] = path.stat().st_size if path.is_file() else 0
            self._status["export_path"] = str(path)
            self._status["runs_exported"] = len(payload.get("runs") or [])
        if str(config.get("export_url") or "").strip():
            self._push(payload, config)
        self._publish_status()

    # -- payload -----------------------------------------------------------
    def _build_payload(
        self,
        store: PerfStore,
        settings: dict[str, Any],
        config: dict[str, Any],
    ) -> dict[str, Any]:
        limit = int(number(config.get("export_runs"), 20))
        latest = store.latest_sample() or {}
        stats = store.db_stats()
        payload = {
            "source": "handoff-runner",
            "schema": 1,
            "exported_at": now_iso(),
            "tracking": {
                "enabled": True,
                "sample_seconds": number(settings.get("perf_sample_seconds"), 5),
                "history_days": number(settings.get("perf_history_days"), 14),
                "samples": stats.get("samples") or 0,
                "runs": stats.get("runs") or 0,
                "first_ts": stats.get("first_ts"),
                "last_ts": stats.get("last_ts"),
                "db_bytes": stats.get("bytes") or 0,
            },
            "latest": {field: latest.get(field) for field in LATEST_FIELDS},
            "totals": {
                "today": store.totals(86_400),
                "all": store.totals(0),
            },
            "runs": store.run_history(limit),
            "models": store.model_stats(7 * 86_400),
        }
        return payload

    def _write(self, payload: dict[str, Any]) -> Path:
        ctx = self._ctx
        folder = Path(ctx.data_dir) / "perf-export" if ctx is not None else Path("perf-export")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "latest.json"
        temp = folder / f"latest-{os.getpid()}-{threading.get_ident()}.tmp"
        with self._lock:
            temp.write_text(
                json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n",
                encoding="utf-8",
            )
            try:
                os.chmod(temp, 0o600)
            except OSError:
                pass
            os.replace(temp, path)
        return path

    def _push(self, payload: dict[str, Any], config: dict[str, Any]) -> bool:
        url = str(config.get("export_url") or "").strip()
        if not url:
            return False
        timeout = number(config.get("export_timeout_seconds"), 10)
        try:
            status = post_json(url, payload, timeout=max(1.0, min(60.0, timeout)))
        except Exception as exc:  # noqa: BLE001 - never leak the URL
            self._failures += 1
            self._record_error("push", safe_error(exc))
            if self._failures >= FAILURE_ALERT_AFTER:
                self._set_alert(
                    config,
                    rule="perf.export_failed",
                    title="Performance export is failing",
                    lines=[f"{self._failures} consecutive failures", safe_error(exc)],
                    severity="warning",
                    cooldown=number(config.get("cooldown_seconds"), 600),
                )
            return False
        self._failures = 0
        self._resolve_alert("perf.export_failed")
        with self._lock:
            self._status["last_push_at"] = now_iso()
            self._status["last_push_status"] = int(status)
        return True

    # -- alerts ------------------------------------------------------------
    def _evaluate_alerts(
        self,
        config: dict[str, Any],
        latest: dict[str, Any],
        stats: dict[str, Any],
    ) -> None:
        rules = (
            (
                "perf.cpu_temp",
                "CPU temperature is high",
                number(latest.get("cpu_temp_c"), 0),
                number(config.get("cpu_temp_c"), 85),
                "°C",
            ),
            (
                "perf.gpu_temp",
                "GPU temperature is high",
                number(latest.get("gpu_temp_c"), 0),
                number(config.get("gpu_temp_c"), 85),
                "°C",
            ),
            (
                "perf.app_memory",
                "App memory is high",
                number(latest.get("rss_bytes"), 0) / 1024**2,
                number(config.get("app_memory_mb"), 4096),
                "MB",
            ),
        )
        for rule, title, value, threshold, unit in rules:
            if threshold <= 0:
                self._resolve_alert(rule)
                continue
            if value >= threshold > 0:
                self._set_alert(
                    config,
                    rule=rule,
                    title=title,
                    lines=[
                        f"{value:.0f} {unit} (threshold {threshold:.0f} {unit})",
                        self._run_line(),
                    ],
                    severity="warning",
                    cooldown=number(config.get("cooldown_seconds"), 600),
                )
            else:
                self._resolve_alert(rule)

        stalled = number(config.get("stalled_after_seconds"), 300)
        last_ts = number(stats.get("last_ts"), 0)
        age = time.time() - last_ts if last_ts else 0.0
        warm = time.monotonic() - self._started_mono
        if (
            stalled > 0
            and last_ts
            and age >= stalled
            and warm >= stalled
        ):
            self._set_alert(
                config,
                rule="perf.stalled",
                title="Performance sampler is stalled",
                lines=[f"no sample for {int(age)}s (limit {int(stalled)}s)"],
                severity="critical",
                cooldown=number(config.get("cooldown_seconds"), 600),
            )
        else:
            self._resolve_alert("perf.stalled")

    def _set_alert(
        self,
        config: dict[str, Any],
        *,
        rule: str,
        title: str,
        lines: list[str],
        severity: str,
        cooldown: float,
    ) -> None:
        if not truthy(config.get("alerts_enabled")):
            return
        now = time.time()
        with self._lock:
            active = bool(self._state.get("active", {}).get(rule))
            last = float(self._state.get("sent", {}).get(rule, 0) or 0)
            if active and cooldown > 0 and now - last < cooldown:
                return
            if not active:
                self._state.setdefault("active", {})[rule] = True
                self._state.setdefault("sent", {})[rule] = now
                first = True
            else:
                self._state.setdefault("sent", {})[rule] = now
                first = False
        self._publish_alert(
            Alert(
                rule=rule,
                severity=severity,
                title=title,
                lines=[line for line in lines if line],
                key=rule,
            )
        )
        if first:
            with self._lock:
                self._status["alerts_sent"] += 1
        self._save_state()

    def _resolve_alert(self, rule: str) -> None:
        with self._lock:
            if not self._state.get("active", {}).get(rule):
                return
            self._state["active"][rule] = False
            self._state.get("sent", {}).pop(rule, None)
        self._publish_alert(
            Alert(
                rule=rule,
                severity="info",
                title="Recovered",
                lines=[],
                key=rule,
                resolve=True,
            )
        )
        with self._lock:
            self._status["alerts_resolved"] += 1
        self._save_state()
        self._publish_status()

    def _resolve_all(self) -> None:
        for rule in list(self._state.get("active", {})):
            self._resolve_alert(rule)

    def _publish_alert(self, alert: Alert) -> None:
        ctx = self._ctx
        if ctx is None:
            return
        try:
            ctx.manager.publish(ALERT_EVENT, alert.to_payload())
        except Exception:  # noqa: BLE001
            self._record_error("alert", "could not publish an alert")

    def _run_line(self) -> str:
        ctx = self._ctx
        if ctx is None:
            return ""
        try:
            snapshot = ctx.manager.snapshot()
        except Exception:  # noqa: BLE001
            return ""
        run = snapshot.get("run") or {}
        if snapshot.get("state") != "running" or not run.get("id"):
            return "no active run"
        current = next(
            (item for item in run.get("items") or [] if item.get("status") == "running"),
            None,
        )
        label = current.get("filename") if current else "unknown handoff"
        return f"run #{run['id']} · {label}"

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _store(ctx: ServiceContext) -> PerfStore | None:
        path = Path(ctx.data_dir) / "perf.db"
        if not path.is_file():
            return None
        return PerfStore(path)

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
        ctx = self._ctx
        if ctx is None:
            return
        try:
            ctx.manager.publish("service", {"id": self.id, "status": self.status({})})
        except Exception:  # noqa: BLE001
            pass

    def _load_state(self) -> dict[str, Any]:
        default = {"sent": {}, "active": {}}
        path = self._state_path
        if path is None or not path.is_file():
            return default
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default
        if not isinstance(data, dict):
            return default
        for key, value in default.items():
            data.setdefault(key, value)
        return data

    def _save_state(self) -> None:
        path = self._state_path
        if path is None:
            return
        try:
            path.write_text(
                json.dumps(self._state, indent=2, sort_keys=True), encoding="utf-8"
            )
        except OSError:
            pass


SERVICE = PerfExporterService()
