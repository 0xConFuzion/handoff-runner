"""Background sampler for app, AI, and host performance.

One daemon thread, like the watchdog service: it never runs in the Flask
request path and every failure is contained. Raw samples live in
``data/perf.db``; per-run summaries and per-model averages are derived from
the same rows plus the app's own run records and provider timing events.
"""
from __future__ import annotations

import os
import threading
import time
import traceback
from datetime import datetime, timezone
from typing import Any, Callable

from handoff_runner.performance import set_sink
from handoff_runner.performance import probes
from handoff_runner.performance.storage import PerfStore, dumps_models

TERMINAL = {"success", "failed", "cancelled", "skipped"}
SAMPLE_DEFAULTS = {
    "perf_sample_seconds": 5,
    "perf_history_days": 14,
    "perf_max_mb": 512,
}


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def perf_enabled(settings: dict[str, Any] | None) -> bool:
    """Tracking is strictly opt-in; anything but an explicit yes stays off."""
    return _truthy((settings or {}).get("perf_enabled", "0"))


def _number(value: Any, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: Any) -> float | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


class PerfCollector:
    def __init__(
        self,
        *,
        db_path: str | os.PathLike[str],
        app_store: Any,
        manager: Any,
        settings_getter: Callable[[], dict[str, Any]],
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.perf = PerfStore(db_path)
        self._app_store = app_store
        self._manager = manager
        self._get_settings = settings_getter
        self._log = log or (lambda _text: None)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._pending_timings: list[dict[str, Any]] = []
        self._prev_cpu: tuple[float, float] | None = None
        self._prev_app_cpu: float | None = None
        self._prev_tree_cpu: float | None = None
        self._prev_tree_io: dict[int, tuple[int, int]] = {}
        self._prev_disk: dict[str, tuple[int, int]] | None = None
        self._prev_rapl: tuple[int, float] | None = None
        self._llama_prev: dict[str, float] | None = None
        self._gpu_cache: dict[str, Any] | None = None
        self._gpu_unavailable_until = 0.0
        self._llama_unavailable_until = 0.0
        self._active: dict[str, Any] | None = None
        self._last_sample_mono: float | None = None
        self._last_prune = 0.0
        self._last_publish = 0.0
        self._status: dict[str, Any] = {
            "running": False,
            "started_at": None,
            "last_sample_at": None,
            "last_error": "",
            "samples": 0,
            "run_id": None,
        }

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self.perf.initialize()
            self._stop = threading.Event()
            self._status.update({"running": True, "started_at": _iso_now(), "last_error": ""})
            set_sink(self._on_timing)
            self._thread = threading.Thread(
                target=self._loop, name="perf-monitor", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        set_sink(None)
        with self._lock:
            thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=2)
        with self._lock:
            self._status["running"] = False

    # -- public data -------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self._lock:
            status = dict(self._status)
        status["db"] = self.perf.db_stats()
        return status

    def summary(self) -> dict[str, Any]:
        series = self.perf.series(900, 60)
        averages = self.perf.averages(900)
        current = self._current_payload()
        return {
            "enabled": True,
            "running": bool(self._status.get("running")),
            "status": self.status(),
            "live": self.perf.latest_sample() or {},
            "current": current,
            "series": series,
            "averages": averages,
            "totals": {
                "today": self.perf.totals(86400),
                "all": self.perf.totals(0),
            },
            "runs": self.perf.run_history(10),
            "models": self.perf.model_stats(30 * 86400),
        }

    def history(self, days: int = 14, limit: int = 50) -> list[dict[str, Any]]:
        seconds = max(1, int(days)) * 86400
        return self.perf.run_history(limit, since_ts=time.time() - seconds)

    def models(self, days: int = 30) -> list[dict[str, Any]]:
        return self.perf.model_stats(max(1, int(days)) * 86400)

    def export(self) -> dict[str, Any]:
        return self.perf.export()

    def reset(self) -> None:
        self.perf.reset()
        with self._lock:
            self._active = None
            self._pending_timings = []

    # -- timing ingestion (provider threads) -------------------------------
    def _on_timing(self, payload: dict[str, Any]) -> None:
        entry = dict(payload)
        entry["ts"] = time.time()
        with self._lock:
            if len(self._pending_timings) < 2000:
                self._pending_timings.append(entry)

    def _flush_timings(self) -> None:
        with self._lock:
            pending, self._pending_timings = self._pending_timings, []
        for entry in pending:
            try:
                self.perf.insert_timing(entry)
            except Exception:  # noqa: BLE001
                self._record_error(traceback.format_exc())
                continue

    # -- sampler -----------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                settings = self._get_settings() or {}
                interval = _number(
                    settings.get("perf_sample_seconds"),
                    SAMPLE_DEFAULTS["perf_sample_seconds"],
                    1,
                    3600,
                )
                self._collect_once(settings)
                self._flush_timings()
                if time.monotonic() - self._last_prune > 60:
                    self._last_prune = time.monotonic()
                    self._prune(settings)
            except Exception:  # noqa: BLE001 - the loop must survive anything
                self._record_error(traceback.format_exc())
            self._stop.wait(interval)

    def _collect_once(self, settings: dict[str, Any] | None = None) -> dict[str, Any]:
        settings = settings or {}
        now = time.time()
        mono = time.monotonic()
        elapsed = max(0.001, mono - self._last_sample_mono) if self._last_sample_mono else 0.0
        self._last_sample_mono = mono

        sample: dict[str, Any] = {"ts": now}

        cpu_times = probes.read_cpu_times()
        sample["cpu_pct"] = probes.cpu_percent(self._prev_cpu, cpu_times)
        self._prev_cpu = cpu_times or self._prev_cpu

        memory = probes.read_memory()
        if memory:
            sample.update(
                {
                    "sys_mem_used": memory["used"],
                    "sys_mem_total": memory["total"],
                    "sys_mem_pct": memory["pct"],
                }
            )
        sample["load1"] = probes.read_loadavg()

        app_pid = os.getpid()
        app_process = probes.read_process(app_pid)
        if app_process:
            sample["rss_bytes"] = app_process["rss_bytes"]
            sample["pss_bytes"] = app_process["pss_bytes"]
            sample["threads"] = app_process["threads"]
            sample["fds"] = app_process["fds"]
            cpu_seconds = float(app_process.get("cpu_seconds") or 0.0)
            if self._prev_app_cpu is not None and elapsed > 0:
                sample["app_cpu_pct"] = round(
                    max(0.0, (cpu_seconds - self._prev_app_cpu) / elapsed * 100), 1
                )
            self._prev_app_cpu = cpu_seconds

        snapshot = self._manager.snapshot()
        run = snapshot.get("run")
        self._track_run(run)
        active = self._active
        run_id = active["run_id"] if active else None
        current_item = self._running_item(run)
        model = ""
        if current_item and current_item.get("model"):
            model = str(current_item["model"])
        sample["run_id"] = run_id
        sample["item_id"] = current_item.get("id") if current_item else None

        tree_pids: list[int] = []
        if _truthy(settings.get("perf_track_ai", "1")):
            tree = probes.process_tree_usage(app_pid)
            if tree:
                tree_pids = list(tree.get("pid_list") or [])
                ai_rss = max(0, int(tree["rss_bytes"]) - int(sample.get("rss_bytes") or 0))
                sample["ai_rss_bytes"] = ai_rss
                sample["ai_processes"] = max(0, int(tree["pids"]) - 1)
                tree_cpu = float(tree.get("cpu_seconds") or 0.0)
                if self._prev_tree_cpu is not None and elapsed > 0:
                    tree_pct = max(0.0, (tree_cpu - self._prev_tree_cpu) / elapsed * 100)
                    # The tree includes the app itself; AI share is the rest.
                    app_pct = float(sample.get("app_cpu_pct") or 0.0)
                    sample["ai_cpu_pct"] = round(max(0.0, tree_pct - app_pct), 1)
                self._prev_tree_cpu = tree_cpu
            llama = self._manager.llama.status()
            llama_state = str(llama.get("state") or "")
            if llama_state in {"running", "starting"}:
                model = model or str(llama.get("model") or "")
                self._sample_llama(llama, active, now, sample)
            else:
                self._llama_prev = None

        gpu = None
        if _truthy(settings.get("perf_track_gpu", "1")):
            if mono >= self._gpu_unavailable_until:
                gpu = probes.read_gpu()
                if gpu is None:
                    self._gpu_unavailable_until = mono + 60
                self._gpu_cache = gpu
            else:
                gpu = self._gpu_cache
        if gpu:
            sample["gpu_util"] = gpu.get("util")
            sample["gpu_mem_used"] = gpu.get("mem_used")
            sample["gpu_mem_total"] = gpu.get("mem_total")
            sample["gpu_power_w"] = gpu.get("power_w")
            sample["gpu_temp_c"] = gpu.get("temp_c")

        if _truthy(settings.get("perf_track_temps", "1")):
            temps = probes.read_hwmon_temps()
            sample["cpu_temp_c"] = temps.get("cpu_c")
            sample["nvme_temp_c"] = temps.get("nvme_c")
            if sample.get("gpu_temp_c") is None:
                sample["gpu_temp_c"] = temps.get("gpu_c")

        if _truthy(settings.get("perf_track_disk_io", "1")):
            current_disk = probes.read_diskstats()
            if self._prev_disk is not None and elapsed > 0:
                rates = probes.io_rates(self._prev_disk, current_disk, elapsed)
                if rates:
                    sample["disk_read_bps"] = rates["read_bps"]
                    sample["disk_write_bps"] = rates["write_bps"]
            self._prev_disk = current_disk
            if active and tree_pids:
                reads, writes = self._tree_io(tree_pids)
                if reads is not None:
                    active["disk_read_bytes"] += reads
                    active["disk_write_bytes"] += writes

        if active:
            sample["model"] = model
            self._accumulate(active, sample, elapsed)

        self.perf.insert_sample(sample)
        with self._lock:
            self._status["last_sample_at"] = _iso_now()
            self._status["samples"] = int(self._status.get("samples") or 0) + 1
            self._status["run_id"] = run_id
        self._publish_live(sample)
        return sample

    def _sample_llama(
        self,
        llama: dict[str, Any],
        active: dict[str, Any] | None,
        now: float,
        sample: dict[str, Any] | None = None,
    ) -> None:
        if now < self._llama_unavailable_until:
            return
        metrics = probes.llama_metrics(llama.get("port"))
        if not metrics:
            self._llama_unavailable_until = now + 60
            return
        ratio = metrics.get("kv_cache")
        if ratio is not None and not isinstance(ratio, bool):
            try:
                kv_pct = round(max(0.0, min(1.0, float(ratio))) * 100.0, 1)
            except (TypeError, ValueError):
                kv_pct = None
            if kv_pct is not None and sample is not None:
                sample["kv_cache_pct"] = kv_pct
        prompt = metrics.get("prompt_tokens")
        predicted = metrics.get("predicted_tokens")
        if prompt is None and predicted is None:
            return
        previous = self._llama_prev
        self._llama_prev = {
            "prompt": float(prompt or 0.0),
            "predicted": float(predicted or 0.0),
            "ts": now,
        }
        if previous and active:
            elapsed = max(0.001, now - float(previous["ts"]))
            prompt_delta = max(0.0, float(prompt or 0.0) - previous["prompt"])
            predicted_delta = max(0.0, float(predicted or 0.0) - previous["predicted"])
            active["llama_prompt"] += int(prompt_delta)
            active["llama_predicted"] += int(predicted_delta)
            recent = active.setdefault("recent_tokens", [])
            recent.append(predicted_delta / elapsed)
            del recent[:-20]

    def _tree_io(self, pids: list[int]) -> tuple[int | None, int]:
        current: dict[int, tuple[int, int]] = {}
        for pid in pids:
            info = probes.read_process_io(pid)
            if info is None:
                continue
            current[pid] = (int(info.get("read_bytes") or 0), int(info.get("write_bytes") or 0))
        if not current or not self._prev_tree_io:
            self._prev_tree_io = current
            return None, 0
        reads = 0
        writes = 0
        for pid, (read, write) in current.items():
            old = self._prev_tree_io.get(pid)
            if old is None:
                continue
            reads += max(0, read - old[0])
            writes += max(0, write - old[1])
        self._prev_tree_io = current
        return reads, writes

    # -- run bookkeeping ---------------------------------------------------
    def _track_run(self, run: dict[str, Any] | None) -> None:
        if self._active is not None:
            run_id = run.get("id") if run else None
            finished = run is None or run_id != self._active["run_id"] or str(
                run.get("status") or ""
            ) in TERMINAL
            if finished:
                active, self._active = self._active, None
                self._safe_finalize(active)
        if self._active is not None or not run:
            return
        status = str(run.get("status") or "")
        if status == "running":
            self._active = self._new_active(run)
            return
        if status not in TERMINAL:
            return
        # A run that started and finished between two samples never became
        # active. Record its summary while it is still fresh, but never
        # backfill history from before tracking was enabled.
        run_id = int(run.get("id") or 0)
        finished = _parse_iso(run.get("finished_at")) or time.time()
        if not run_id or finished < time.time() - 60:
            return
        if not self.perf.has_run(run_id):
            self._safe_finalize(self._new_active(run))

    @staticmethod
    def _new_active(run: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": int(run["id"]),
            "started_ts": _parse_iso(run.get("started_at")) or time.time(),
            "energy_wh": 0.0,
            "disk_read_bytes": 0,
            "disk_write_bytes": 0,
            "llama_prompt": 0,
            "llama_predicted": 0,
            "peak_rss_bytes": None,
            "peak_ai_rss_bytes": None,
            "peak_gpu_mem": None,
            "peak_gpu_temp_c": None,
            "peak_cpu_temp_c": None,
            "peak_kv_cache_pct": None,
            "gpu_power_sum": 0.0,
            "gpu_power_samples": 0,
            "recent_tokens": [],
        }

    def _safe_finalize(self, active: dict[str, Any]) -> None:
        try:
            self._finalize_run(active)
        except Exception:  # noqa: BLE001 - one bad run must not stop the sampler
            self._record_error(traceback.format_exc())

    @staticmethod
    def _running_item(run: dict[str, Any] | None) -> dict[str, Any] | None:
        if not run:
            return None
        for item in run.get("items") or []:
            if item.get("status") == "running":
                return item
        return None

    def _accumulate(self, active: dict[str, Any], sample: dict[str, Any], elapsed: float) -> None:
        peaks = {
            "rss_bytes": "peak_rss_bytes",
            "ai_rss_bytes": "peak_ai_rss_bytes",
            "gpu_mem_used": "peak_gpu_mem",
            "gpu_temp_c": "peak_gpu_temp_c",
            "cpu_temp_c": "peak_cpu_temp_c",
            "kv_cache_pct": "peak_kv_cache_pct",
        }
        for source, target in peaks.items():
            value = sample.get(source)
            if value is None:
                continue
            current = active.get(target)
            active[target] = float(value) if current is None else max(float(current), float(value))
        power = sample.get("gpu_power_w")
        if power is not None and elapsed > 0:
            active["energy_wh"] += float(power) * elapsed / 3600.0
            active["gpu_power_sum"] += float(power)
            active["gpu_power_samples"] += 1
        rapl = probes.read_rapl_energy_uj()
        if rapl is not None and elapsed > 0:
            if self._prev_rapl is not None:
                delta = rapl - self._prev_rapl[0]
                if 0 < delta < 10**12:
                    active["energy_wh"] += delta / 3.6e9
            self._prev_rapl = (rapl, time.monotonic())

    def _finalize_run(self, active: dict[str, Any]) -> None:
        run_id = int(active["run_id"])
        try:
            run = self._app_store.get_run(run_id, include_logs=False)
        except Exception:  # noqa: BLE001
            run = None
        items = (run or {}).get("items") or []
        top = [item for item in items if item.get("parent_id") is None] or items
        counts = {status: 0 for status in TERMINAL}
        for item in top:
            status = str(item.get("status") or "")
            if status in counts:
                counts[status] += 1
        models: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for item in items:
            model = str(item.get("model") or "").strip()
            if model and (model, "code") not in seen:
                seen.add((model, "code"))
                models.append({"model": model, "role": "code"})
        timings = self.perf.timing_totals(run_id)
        for entry in timings.get("models", []):
            model = str(entry.get("model") or "").strip()
            role = str(entry.get("role") or "code")
            if model and (model, role) not in seen:
                seen.add((model, role))
                models.append({"model": model, "role": role})

        wall_s = None
        started = _parse_iso((run or {}).get("started_at"))
        finished = _parse_iso((run or {}).get("finished_at"))
        if started is not None and finished is not None:
            wall_s = max(0.0, finished - started)
        elif started is not None:
            wall_s = max(0.0, time.time() - started)

        aggregates = self.perf.run_aggregates(run_id)
        disk_read = int(active.get("disk_read_bytes") or 0)
        disk_write = int(active.get("disk_write_bytes") or 0)
        if not disk_read and not disk_write and aggregates.get("sample_count") and wall_s:
            disk_read = int((aggregates.get("disk_read_bps") or 0) * wall_s)
            disk_write = int((aggregates.get("disk_write_bps") or 0) * wall_s)

        completion = int(timings.get("completion_tokens") or 0)
        prompt = int(timings.get("prompt_tokens") or 0)
        if not completion:
            completion = int(active.get("llama_predicted") or 0)
            prompt = prompt or int(active.get("llama_prompt") or 0)
        tokens_per_second = timings.get("avg_decode_tps")
        if not tokens_per_second and wall_s and completion:
            tokens_per_second = round(completion / wall_s, 1)
        peak_context = int(timings.get("peak_context_tokens") or 0) or None
        context_window = int(timings.get("context_window") or 0) or None
        peak_kv = timings.get("peak_kv_cache_pct")
        if peak_kv is None:
            peak_kv = aggregates.get("peak_kv_cache_pct")
        if peak_kv is None:
            peak_kv = active.get("peak_kv_cache_pct")

        stats = {
            "run_id": run_id,
            "engine": str((run or {}).get("engine") or ""),
            "started_at": (run or {}).get("started_at"),
            "started_ts": started,
            "finished_at": (run or {}).get("finished_at"),
            "wall_s": round(wall_s, 2) if wall_s is not None else None,
            "items": len(top),
            "success": counts["success"],
            "failed": counts["failed"],
            "cancelled": counts["cancelled"],
            "skipped": counts["skipped"],
            "peak_rss_bytes": int(aggregates.get("peak_rss_bytes") or active.get("peak_rss_bytes") or 0) or None,
            "peak_ai_rss_bytes": int(aggregates.get("peak_ai_rss_bytes") or active.get("peak_ai_rss_bytes") or 0) or None,
            "peak_gpu_mem": int(aggregates.get("peak_gpu_mem") or active.get("peak_gpu_mem") or 0) or None,
            "peak_gpu_temp_c": aggregates.get("peak_gpu_temp_c") or active.get("peak_gpu_temp_c"),
            "peak_cpu_temp_c": aggregates.get("peak_cpu_temp_c") or active.get("peak_cpu_temp_c"),
            "gpu_power_avg_w": round(
                active["gpu_power_sum"] / active["gpu_power_samples"], 1
            )
            if active.get("gpu_power_samples")
            else None,
            "energy_wh": round(float(active.get("energy_wh") or 0.0), 3) or None,
            "disk_read_bytes": disk_read or None,
            "disk_write_bytes": disk_write or None,
            "prompt_tokens": prompt or None,
            "completion_tokens": completion or None,
            "tokens_per_second": tokens_per_second,
            "models": dumps_models(models),
            "peak_context_tokens": peak_context,
            "context_window": context_window,
            "peak_kv_cache_pct": peak_kv,
        }
        self.perf.upsert_run(stats, [(m["model"], m["role"]) for m in models])
        self._manager.publish("perf", {"run_finished": run_id})

    # -- helpers -----------------------------------------------------------
    def _current_payload(self) -> dict[str, Any]:
        active = self._active
        if not active:
            return {}
        recent = active.get("recent_tokens") or []
        return {
            "run_id": active["run_id"],
            "energy_wh": round(float(active.get("energy_wh") or 0.0), 3),
            "tokens_per_second": round(avg(recent), 1) if recent else None,
        }

    def _publish_live(self, sample: dict[str, Any]) -> None:
        now = time.monotonic()
        if now - self._last_publish < 2:
            return
        self._last_publish = now
        payload = {
            "live": {
                key: sample.get(key)
                for key in (
                    "ts",
                    "cpu_pct",
                    "rss_bytes",
                    "pss_bytes",
                    "threads",
                    "fds",
                    "load1",
                    "sys_mem_pct",
                    "gpu_util",
                    "gpu_mem_used",
                    "gpu_mem_total",
                    "gpu_power_w",
                    "gpu_temp_c",
                    "cpu_temp_c",
                    "disk_read_bps",
                    "disk_write_bps",
                    "ai_cpu_pct",
                    "app_cpu_pct",
                    "ai_rss_bytes",
                    "ai_processes",
                    "model",
                    "kv_cache_pct",
                )
            },
            "current": self._current_payload(),
        }
        try:
            self._manager.publish("perf", payload)
        except Exception:  # noqa: BLE001
            pass

    def _prune(self, settings: dict[str, Any]) -> None:
        days = _number(settings.get("perf_history_days"), SAMPLE_DEFAULTS["perf_history_days"], 0, 3650)
        max_mb = _number(settings.get("perf_max_mb"), SAMPLE_DEFAULTS["perf_max_mb"], 0, 100000)
        try:
            self.perf.prune(days, int(max_mb * 1024 * 1024))
        except Exception:  # noqa: BLE001
            self._record_error(traceback.format_exc())

    def _record_error(self, message: str) -> None:
        clean = " ".join(str(message).strip().splitlines()[-2:])[:300] or "unknown error"
        with self._lock:
            self._status["last_error"] = clean
        try:
            self._log(f"performance: {clean}")
        except Exception:  # noqa: BLE001
            pass
