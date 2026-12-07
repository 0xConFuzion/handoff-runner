"""Sequential handoff runner with live streaming and cancellation.

Supports four execution engines:
  * ``opencode`` — the OpenCode CLI with a model from a Go subscription
  * ``cli``      — any custom shell command template
  * ``local``    — a managed llama.cpp server running a local GGUF model
  * ``api``      — an existing OpenAI-compatible local model server
"""
from __future__ import annotations

import copy
import errno
import os
import pty
import queue
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from handoff_runner import config, sandbox
from handoff_runner.backup import (
    create_backup,
    prune_backups_from_settings,
    timestamp_slug,
)
from handoff_runner.engines.llamacpp import LlamaServer
from handoff_runner.plugin_api import ProviderContext, ProviderResult, WorkflowContext
from handoff_runner.store import Store, now_iso

ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)
MAX_LINE_LENGTH = 4000
LOG_FLUSH_EVERY = 50
LOG_FLUSH_INTERVAL = 0.25

ENGINE_LABELS = {
    "preview": "Preview",
    "opencode": "OpenCode",
    "cli": "Custom CLI",
    "local": "Local llama.cpp",
    "api": "Local API",
}

class RunnerError(RuntimeError):
    """Raised when a run cannot be started or configured."""


def _clean_line(text: str) -> str:
    text = ANSI_RE.sub("", text).replace("\x00", "")
    if len(text) > MAX_LINE_LENGTH:
        text = text[:MAX_LINE_LENGTH] + " …"
    return text


def _clean_pty_line(text: str) -> str:
    """Collapse PTY CRLF endings and carriage-return redraws."""
    text = text.rstrip("\r")
    if "\r" in text:
        text = text.rsplit("\r", 1)[-1]
    return text


def _format_bytes(value: int | float) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1024 or unit == "TB":
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TB"


_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _slug(name: str) -> str:
    stem = Path(str(name or "")).stem
    slug = _SLUG_RE.sub("-", stem).strip("._-")
    return (slug or "handoff")[:60]


def _unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix or ".md"
    for index in range(2, 1000):
        candidate = directory / f"{stem}-{index}{suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise OSError("Could not find a free filename for the planned handoff.")


def _tool_name(command: str) -> str:
    """Best-effort name of the program a shell command will launch."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return ""
    for token in tokens:
        if _ENV_ASSIGN.match(token):
            continue
        return Path(token).name
    return ""


class RunManager:
    """Owns the background runner thread and fans events out to SSE clients."""

    def __init__(self, store: Store, registry: Any = None) -> None:
        self._store = store
        self.registry = registry
        self._lock = threading.RLock()
        self._subscribers: set[queue.Queue] = set()
        self._logs: deque[dict] = deque(maxlen=5000)
        self._state = "idle"  # idle | running | stopping
        self._run: dict | None = None
        self._current_item_id: int | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: Any = None
        self._log_lock = threading.Lock()
        self._log_buffer: list[tuple[int, int | None, str, str, str]] = []
        self._last_log_flush = time.monotonic()
        self._approval_lock = threading.Lock()
        self._approval_counter = 0
        self._pending_approval: dict | None = None
        self._approval_event: threading.Event | None = None
        self._approval_decision: str | None = None
        self._effective_approval_mode = "auto_safe"
        self.llama = LlamaServer(self._broadcast)
        self._load_last_run()

    # -- startup recovery -------------------------------------------------
    def _load_last_run(self) -> None:
        interrupted = self._store.fail_stale_runs()
        last = self._store.last_run(include_logs=False)
        if not last:
            return
        completed = sum(
            1
            for item in last["items"]
            if item["status"] in {"success", "failed", "cancelled", "skipped"}
        )
        self._run = {
            "id": last["id"],
            "status": last["status"],
            "started_at": last["started_at"],
            "finished_at": last["finished_at"],
            "total_items": last["total_items"],
            "completed_items": completed,
            "command_template": last["command_template"],
            "workdir": last["workdir"],
            "items": last["items"],
            "interrupted": interrupted > 0,
            "backups": [],
        }
        for log in self._store.get_recent_logs(last["id"], 5000):
            entry = {
                "ts": log["ts"],
                "text": log["text"],
                "stream": log["stream"],
                "item_id": log["item_id"],
            }
            self._logs.append(entry)

    # -- pub/sub ----------------------------------------------------------
    def subscribe(self) -> queue.Queue:
        subscription: queue.Queue = queue.Queue(maxsize=2000)
        with self._lock:
            self._subscribers.add(subscription)
        return subscription

    def unsubscribe(self, subscription: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(subscription)

    def _broadcast(self, event: str, data: Any) -> None:
        message = {"event": event, "data": data}
        with self._lock:
            subscribers = list(self._subscribers)
        for subscription in subscribers:
            try:
                subscription.put_nowait(message)
            except queue.Full:
                pass

    def publish(self, event: str, data: Any) -> None:
        """Publish an app-level event (downloads, installs) over the SSE stream."""
        self._broadcast(event, data)

    # -- public API -------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "run": copy.deepcopy(self._run),
                "logs": list(self._logs),
                "current_item_id": self._current_item_id,
                "pending_approval": copy.deepcopy(self._pending_approval),
            }

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._state in {"running", "stopping"}

    def start(self, filenames: list[str], options: dict[str, Any]) -> dict:
        if not filenames:
            raise RunnerError("No handoffs selected to run.")

        workdir = Path(options["workdir"]).expanduser()
        if not workdir.is_dir():
            raise RunnerError(f"Working directory does not exist: {workdir}")

        engine = str(options.get("engine") or "cli")
        if self.registry is None:
            raise RunnerError("Provider registry is not available.")
        provider = self.registry.provider(engine)
        if provider is None:
            raise RunnerError(f"Unknown provider: {engine}")
        if not self.registry.provider_enabled(engine, options):
            raise RunnerError(f"The “{engine}” provider is disabled. Enable it in Plugins.")
        try:
            provider.validate(options)
        except ValueError as exc:
            raise RunnerError(str(exc)) from exc
        label = provider.label(options)
        stop_on_failure = bool(options.get("stop_on_failure", True))
        timeout = int(options.get("per_file_timeout", 1800) or 0)

        with self._lock:
            if self._state != "idle":
                raise RunnerError("A run is already in progress.")

            started_at = now_iso()
            run_id, items = self._store.create_run(
                template=label,
                workdir=str(workdir),
                filenames=filenames,
                started_at=started_at,
                engine=engine,
            )
            self._state = "running"
            self._stop_event.clear()
            self._effective_approval_mode = str(
                options.get("tool_approval_mode") or "auto_safe"
            )
            self._pending_approval = None
            self._approval_event = None
            self._approval_decision = None
            self._logs.clear()
            self._log_buffer.clear()
            self._last_log_flush = time.monotonic()
            self._current_item_id = None
            self._run = {
                "id": run_id,
                "status": "running",
                "started_at": started_at,
                "finished_at": None,
                "total_items": len(items),
                "completed_items": 0,
                "command_template": label,
                "workdir": str(workdir),
                "items": items,
                "interrupted": False,
                "engine": engine,
                "backups": [],
            }
            self._thread = threading.Thread(
                target=self._run_queue,
                args=(
                    run_id,
                    items,
                    Path(options["handoff_dir"]).expanduser(),
                    workdir,
                    options,
                ),
                name=f"handoff-run-{run_id}",
                daemon=True,
            )

        # Publish the running state before the worker can emit log/item events.
        # Otherwise a fast worker can log first and the client's status handler
        # clears the terminal it just populated.
        self._broadcast("status", self._status_payload())
        # Capture the response before the worker starts: live SSE log events are
        # newer than this snapshot, so it must never contain lines the client
        # could mistake for the complete terminal history.
        initial_snapshot = self.snapshot()
        self._thread.start()
        return initial_snapshot

    def stop(self) -> bool:
        with self._lock:
            if self._state != "running":
                return False
            self._state = "stopping"
            self._stop_event.set()
            proc = self._proc
        self._deny_pending_approval()
        self._broadcast("status", self._status_payload())
        if proc is not None:
            self._terminate(proc)
        return True

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            proc = self._proc
        if proc is not None:
            self._terminate(proc)
        self.llama.shutdown()

    # -- internals --------------------------------------------------------
    def _status_payload(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "run": copy.deepcopy(self._run),
                "current_item_id": self._current_item_id,
                "pending_approval": copy.deepcopy(self._pending_approval),
            }

    # -- tool approvals ---------------------------------------------------
    def _pending_approval_snapshot(self) -> dict | None:
        with self._approval_lock:
            return copy.deepcopy(self._pending_approval)

    @staticmethod
    def _call_attribute(call: Any, key: str, default: Any = None) -> Any:
        if isinstance(call, dict):
            return call.get(key, default)
        return getattr(call, key, default)

    @classmethod
    def _approval_summary(cls, call: Any) -> str:
        name = str(cls._call_attribute(call, "name", "") or "")
        arguments = cls._call_attribute(call, "arguments", {}) or {}
        if not isinstance(arguments, dict):
            return name
        if name == "run_command":
            return str(arguments.get("command") or "")
        if name in {"write_file", "edit_file"}:
            return str(arguments.get("path") or "")
        return name

    def request_tool_approval(
        self,
        item: dict,
        call: Any,
        *,
        deadline: float | None = None,
    ) -> str:
        """Block until the user allows or denies one mutating tool call.

        Returns one of ``allow``, ``deny``, ``timeout`` or ``stop`` — the same
        vocabulary :class:`AgentLoop` understands.
        """
        mode = self._effective_approval_mode
        if mode == "never":
            return "allow"
        if mode == "auto_safe" and not bool(
            self._call_attribute(call, "mutating", False)
        ):
            return "allow"
        if self._stop_event.is_set():
            return "stop"

        approval_deadline = time.monotonic() + 300.0
        if deadline is not None:
            approval_deadline = min(approval_deadline, deadline)
        with self._approval_lock:
            self._approval_counter += 1
            approval_id = f"approval-{self._approval_counter}"
            event = threading.Event()
            self._pending_approval = {
                "id": approval_id,
                "item_id": item.get("id"),
                "tool_name": str(self._call_attribute(call, "name", "") or ""),
                "summary": self._approval_summary(call),
                "arguments": copy.deepcopy(
                    self._call_attribute(call, "arguments", {}) or {}
                ),
                "deadline": approval_deadline,
                "decision": None,
            }
            self._approval_event = event
            self._approval_decision = None

        self._broadcast("approval", self._pending_approval_snapshot())
        self._broadcast("status", self._status_payload())

        decision: str | None = None
        while True:
            if self._stop_event.is_set():
                decision = "stop"
                break
            if event.wait(0.1):
                with self._approval_lock:
                    decision = self._approval_decision
                break
            if time.monotonic() >= approval_deadline:
                decision = "timeout"
                break

        with self._approval_lock:
            self._pending_approval = None
            self._approval_event = None
            self._approval_decision = None

        self._broadcast("approval", None)
        self._broadcast("status", self._status_payload())

        if decision == "allow_all_run":
            with self._approval_lock:
                self._effective_approval_mode = "never"
            return "allow"
        if decision == "allow":
            return "allow"
        if decision == "stop":
            return "stop"
        if decision == "timeout":
            return "timeout"
        return "deny"

    def decide_approval(self, approval_id: str, decision: str) -> bool:
        """Resolve a pending approval.  Returns False for stale ids."""
        if decision not in {"allow", "allow_all_run", "deny"}:
            return False
        with self._approval_lock:
            pending = self._pending_approval
            if (
                not pending
                or pending.get("id") != approval_id
                or pending.get("decision") is not None
            ):
                return False
            pending["decision"] = decision
            event = self._approval_event
            self._approval_decision = decision
        if event is not None:
            event.set()
        return True

    def _deny_pending_approval(self) -> None:
        with self._approval_lock:
            if self._pending_approval is None:
                return
            event = self._approval_event
            self._approval_decision = "deny"
            # Hide the prompt immediately; the waiting worker still reads the
            # decision from the lock and then finishes its cleanup.
            self._pending_approval = None
            self._approval_event = None
        if event is not None:
            event.set()
        self._broadcast("approval", None)

    def _clear_pending_approval(self) -> None:
        with self._approval_lock:
            self._pending_approval = None
            self._approval_event = None
            self._approval_decision = None

    def _emit_tool_event(self, item_id: int | None, event: dict) -> None:
        """Persist and broadcast one structured tool line."""
        text = str(event.get("text") or "")
        if text:
            stream = str(event.get("stream") or "tool")
            if stream == "system":
                stream = "tool"
            self._log(item_id, text, stream)
        payload = dict(event)
        payload["item_id"] = item_id
        self._broadcast("tool", payload)

    def _flush_logs(self) -> None:
        with self._log_lock:
            with self._lock:
                rows = self._log_buffer
                self._log_buffer = []
                self._last_log_flush = time.monotonic()
            if rows:
                self._store.append_logs_batch(rows)

    def _log(self, item_id: int | None, text: str, stream: str = "stdout") -> None:
        text = _clean_line(text)
        entry = {
            "ts": now_iso(),
            "text": text,
            "stream": stream,
            "item_id": item_id,
        }
        with self._lock:
            self._logs.append(entry)
            run_id = self._run["id"] if self._run else None
            if run_id is not None:
                self._log_buffer.append(
                    (run_id, item_id, entry["ts"], stream, text)
                )
            should_flush = bool(
                run_id is not None
                and self._log_buffer
                and (
                    len(self._log_buffer) >= LOG_FLUSH_EVERY
                    or (time.monotonic() - self._last_log_flush)
                    >= LOG_FLUSH_INTERVAL
                )
            )
        self._broadcast("log", entry)
        if should_flush:
            self._flush_logs()

    def _log_partial(self, item_id: int | None, text: str, stream: str = "stdout") -> None:
        """Broadcast an in-progress line without persisting it."""
        if not text:
            return
        self._broadcast(
            "log_partial",
            {
                "item_id": item_id,
                "text": text,
                "stream": stream,
                "ts": now_iso(),
            },
        )

    def _update_item(self, item: dict, **fields: Any) -> None:
        self._store.update_run_item(item["id"], **fields)
        with self._lock:
            item.update(fields)
        payload = {
            "item": copy.deepcopy(item),
            "state": self._state,
            "current_item_id": self._current_item_id,
            "completed_items": self._run["completed_items"] if self._run else 0,
            "run_status": self._run["status"] if self._run else None,
        }
        self._broadcast("item", payload)

    def _set_completed(self) -> None:
        with self._lock:
            if self._run:
                self._run["completed_items"] = sum(
                    1
                    for item in self._run["items"]
                    if item["status"] in {"success", "failed", "cancelled", "skipped"}
                )

    def _run_queue(
        self,
        run_id: int,
        items: list[dict],
        handoff_dir: Path,
        workdir: Path,
        options: dict[str, Any],
    ) -> None:
        engine = str(options.get("engine") or "cli")
        provider = self.registry.provider(engine) if self.registry else None
        timeout = int(options.get("per_file_timeout", 1800) or 0)
        stop_on_failure = bool(options.get("stop_on_failure", True))
        any_failed = False
        stop_requested = False
        backup_stamp = timestamp_slug()
        backups_root: Path | None = None
        prune_protect: tuple[Path, ...] = ()

        try:
            self._log(
                None,
                f"Run #{run_id} started · {len(items)} handoff"
                f"{'s' if len(items) != 1 else ''} · {(provider.name if provider else ENGINE_LABELS.get(engine, engine))}",
                "system",
            )

            if bool(options.get("sandbox_runs", True)):
                if sandbox.bwrap_available():
                    self._log(
                        None,
                        f"Filesystem sandbox active · writes limited to {workdir}",
                        "system",
                    )
                else:
                    self._log(
                        None,
                        "Filesystem sandbox unavailable (install bubblewrap) · "
                        "running without confinement",
                        "system",
                    )

            backup_value = str(options.get("backups_dir") or "").strip()
            backups_root = Path(backup_value).expanduser() if backup_value else None
            backup_enabled = bool(options.get("backup_before_run", True)) and bool(
                backup_value
            )
            if backup_enabled and backups_root is not None:
                prune_protect = (
                    backups_root / f"run-{run_id:06d}-{backup_stamp}",
                )
            if bool(options.get("backup_before_run", True)) and not backup_value:
                self._log(
                    None,
                    "Backups are enabled but no backup folder is configured.",
                    "error",
                )
            if backup_enabled:
                self._log(
                    None,
                    "Backups: snapshot before each handoff.",
                    "system",
                )

            for item in items:
                if self._stop_event.is_set():
                    stop_requested = True
                    break

                path = handoff_dir / item["filename"]
                try:
                    path.resolve().relative_to(handoff_dir.resolve())
                except ValueError:
                    self._mark_failed(item, "Invalid file path")
                    any_failed = True
                    if stop_on_failure:
                        self._skip_remaining(items, item)
                        break
                    continue

                if not path.is_file():
                    self._mark_failed(item, "File not found")
                    self._log(item["id"], f"File not found: {path}", "error")
                    any_failed = True
                    if stop_on_failure:
                        self._skip_remaining(items, item)
                        break
                    continue

                with self._lock:
                    self._current_item_id = item["id"]
                self._update_item(item, status="running", started_at=now_iso(), note=None)
                self._log(item["id"], f"▶ {item['filename']}", "system")

                backup_ok = True
                if backup_enabled:
                    backup_ok = self._backup_before_item(
                        item, run_id, workdir, backups_root, backup_stamp
                    )

                exec_item = item
                exec_path = path
                plan_error: str | None = None

                workflow_error: str | None = None
                workflow_note: str | None = None
                if backup_ok and not self._stop_event.is_set():
                    for workflow in self.registry.enabled_workflows(options):
                        try:
                            wctx = WorkflowContext(
                                run=self._run,
                                item=item,
                                path=exec_path,
                                workdir=workdir,
                                options=options,
                                stop_event=self._stop_event,
                                provider=provider,
                                log=lambda text, stream="system": self._log(item["id"], text, stream),
                                execute_provider=lambda prompt_path, **kwargs: self._run_provider(
                                    provider,
                                    item,
                                    prompt_path,
                                    workdir,
                                    options,
                                    plan_pass=True,
                                    **kwargs,
                                ),
                                write_plan_handoff=lambda text: self._write_plan_handoff(handoff_dir, item, text),
                            )
                            result = workflow.before_item(wctx, self.registry.workflow_config(workflow.id, options))
                        except Exception as exc:  # noqa: BLE001 - keep the queue alive
                            workflow_error = f"{workflow.name} failed: {exc}"
                            break
                        if not result:
                            continue
                        if result.error:
                            workflow_error = result.error
                            break
                        if result.execute_path:
                            exec_path = result.execute_path
                            exec_item = {**item, "filename": exec_path.name}
                        if result.note:
                            workflow_note = result.note
                    if workflow_error is not None:
                        self._log(item["id"], f"Workflow failed: {workflow_error}", "error")

                if not backup_ok:
                    status, exit_code, note = (
                        "failed",
                        None,
                        "Backup failed; handoff was not run",
                    )
                elif workflow_error is not None:
                    status, exit_code, note = (
                        "failed",
                        None,
                        f"Workflow failed: {workflow_error}",
                    )
                elif self._stop_event.is_set():
                    status, exit_code, note = "cancelled", None, "Stopped by user"
                    stop_requested = True
                else:
                    try:
                        result = self._run_provider(provider, exec_item, exec_path, workdir, options)
                        status, exit_code, note = result.status, result.exit_code, result.note
                    except Exception as exc:  # noqa: BLE001 - keep the queue alive
                        status, exit_code, note = (
                            "failed",
                            None,
                            f"Runner error: {exc}",
                        )

                if status == "success" and exec_path != path:
                    note = workflow_note or f"Plan → {exec_path.name}"

                if self._stop_event.is_set():
                    status = "cancelled"
                    note = "Stopped by user"
                    stop_requested = True

                with self._lock:
                    self._current_item_id = None
                self._update_item(
                    item,
                    status=status,
                    exit_code=exit_code,
                    note=note,
                    finished_at=now_iso(),
                )
                if status == "success":
                    self._log(item["id"], f"✓ {item['filename']} completed", "system")
                else:
                    self._log(
                        item["id"],
                        f"✕ {item['filename']} {note or status}",
                        "error" if status != "cancelled" else "system",
                    )
                self._set_completed()

                if status == "cancelled":
                    break
                if status == "failed":
                    any_failed = True
                    if stop_on_failure:
                        self._skip_remaining(items, item)
                        break

        except Exception as exc:  # noqa: BLE001 - never leave a run hanging
            any_failed = True
            self._log(None, f"Runner error: {exc}", "error")
        finally:
            run_snapshot = None
            try:
                for item in items:
                    if item["status"] == "queued":
                        self._update_item(
                            item,
                            status="skipped",
                            note="Run cancelled" if stop_requested else "Not reached",
                            finished_at=now_iso(),
                        )
                with self._lock:
                    if self._run and self._state in {"running", "stopping"}:
                        if stop_requested:
                            final_status = "cancelled"
                        elif any_failed:
                            final_status = "failed"
                        else:
                            final_status = "success"
                        self._run["status"] = final_status
                        self._run["finished_at"] = now_iso()
                        self._run["completed_items"] = self._run["total_items"]
                        self._current_item_id = None
                        self._state = "idle"
                        run_snapshot = copy.deepcopy(self._run)
                    else:
                        run_snapshot = copy.deepcopy(self._run)

                try:
                    self._store.update_run(
                        run_id,
                        status=run_snapshot["status"] if run_snapshot else "failed",
                        finished_at=(
                            run_snapshot["finished_at"] if run_snapshot else now_iso()
                        ),
                        completed_items=(
                            self._run["completed_items"] if self._run else 0
                        ),
                    )
                except Exception:
                    pass

                self._log(
                    None,
                    f"Run finished · {run_snapshot['status'] if run_snapshot else 'failed'}",
                    "system",
                )
            finally:
                # Always persist buffered lines before terminal run events.
                self._clear_pending_approval()
                try:
                    self._flush_logs()
                finally:
                    self._broadcast("status", self._status_payload())
                    if run_snapshot:
                        self._broadcast("run", {"run": run_snapshot})
                    if backups_root is not None:
                        try:
                            prune_backups_from_settings(
                                backups_root,
                                self._store.get_settings(),
                                protect=prune_protect,
                            )
                        except Exception:  # noqa: BLE001 - retention is best-effort
                            pass

    # -- provider execution ----------------------------------------------
    def _run_provider(
        self,
        provider: Any,
        item: dict,
        path: Path,
        workdir: Path,
        options: dict[str, Any],
        *,
        plan_pass: bool = False,
        system_prompt: str = "",
        read_only: bool = False,
        capture: list[str] | None = None,
    ) -> ProviderResult:
        provider_options = dict(options)
        if plan_pass and provider.id == "opencode":
            provider_options["opencode_agent"] = str(
                options.get("opencode_plan_agent") or "plan"
            )
            provider_options["_plan_pass"] = True
        timeout = int(provider_options.get("per_file_timeout", 0) or 0)
        deadline = time.monotonic() + timeout if timeout > 0 else None
        max_steps = int(provider_options.get("local_max_steps", 25) or 25)
        ctx = ProviderContext(
            run_id=self._run["id"] if self._run else None,
            item=item,
            path=path,
            workdir=workdir,
            options=provider_options,
            stop_event=self._stop_event,
            llama=self.llama,
            log=lambda text, stream="stdout": self._log(item["id"], text, stream),
            process_runner=self._execute_process,
            max_steps=max_steps,
            deadline=deadline,
            read_only=read_only,
            request_approval=lambda call: self.request_tool_approval(
                item, call, deadline=deadline
            ),
            emit_tool_event=lambda event: self._emit_tool_event(item["id"], event),
            log_partial=lambda text, stream="stdout": self._log_partial(
                item["id"], text, stream
            ),
        )
        return provider.run(
            ctx,
            system_prompt=system_prompt,
            capture=capture,
            read_only=read_only,
        )

    # -- engines ----------------------------------------------------------
    def _backup_before_item(
        self,
        item: dict,
        run_id: int,
        workdir: Path,
        backups_root: Path,
        stamp: str,
    ) -> bool:
        position = int(item.get("position", 0)) + 1
        label = f"run-{run_id:06d}-{stamp}/{position:02d}-{_slug(item['filename'])}"
        self._log(
            item["id"],
            f"Backing up before {item['filename']}…",
            "system",
        )
        try:
            info = create_backup(
                workdir,
                backups_root,
                run_id=run_id,
                timestamp=stamp,
                label=label,
                exclude_paths=(config.DATA_DIR, config.MODELS_DIR),
            )
        except Exception as exc:  # noqa: BLE001 - a backup must not abort the run
            self._log(item["id"], f"Backup failed: {exc}", "error")
            return False

        with self._lock:
            if self._run is not None:
                self._run.setdefault("backups", []).append(info)
                self._run["backup"] = info
        summary = f"{info['file_count']} file{'s' if info['file_count'] != 1 else ''}"
        self._log(
            item["id"],
            f"Backup saved: {info['path']} ({summary}, {_format_bytes(info['bytes'])})",
            "system",
        )
        for message in info.get("errors", [])[:5]:
            self._log(item["id"], f"Backup warning: {message}", "error")
        self._broadcast("status", self._status_payload())
        return True

    def _write_plan_handoff(
        self, handoff_dir: Path, item: dict, plan_text: str
    ) -> Path:
        timestamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        filename = f"plan-{timestamp}-{_slug(item['filename'])}.md"
        path = _unique_path(handoff_dir, filename)
        sandbox.ensure_inside(path, handoff_dir, label="Generated handoff")
        header = (
            f"# Code handoff · {Path(item['filename']).stem}\n\n"
            f"> Generated by a read-only planning session on {now_iso()}.\n"
            f"> Source handoff: `{item['filename']}`\n\n"
        )
        path.write_text(header + plan_text.rstrip() + "\n", encoding="utf-8")
        # Make it available for review/reruns without letting the next queue
        # run pick it up automatically and do the work twice.
        try:
            self._store.sync_queue(handoff_dir)
            self._store.set_enabled(path.name, False)
        except Exception:  # noqa: BLE001 - the file is still usable on disk
            pass
        return path

    def _execute_process(
        self,
        item: dict,
        command: str,
        workdir: Path,
        timeout: int,
        file_path: Path,
        engine: str = "cli",
        options: dict[str, Any] | None = None,
        *,
        capture: list[str] | None = None,
        read_only: bool = False,
    ) -> tuple[str, int | None, str | None]:
        options = options or {}
        env = {
            **os.environ,
            "HANDOFF_FILE": str(file_path),
            "HANDOFF_FILENAME": str(item.get("filename", "")),
            "HANDOFF_DIR": str(file_path.parent),
            "HANDOFF_RUN_ID": str(self._run["id"] if self._run else ""),
            "HANDOFF_ITEM_ID": str(item["id"]),
            "PYTHONUNBUFFERED": "1",
        }

        use_pty = (
            engine == "opencode"
            and bool(options.get("opencode_live_output"))
            and hasattr(pty, "openpty")
        )
        if use_pty:
            env["TERM"] = "dumb"
            env["NO_COLOR"] = "1"

        shell = "/bin/bash" if Path("/bin/bash").exists() else (
            shutil.which("sh") or "/bin/sh"
        )
        wrapped: list[str] | None = None
        if bool(options.get("sandbox_runs", True)):
            protected = [file_path.parent]
            for key in ("data_dir", "backups_dir"):
                value = str(options.get(key) or "")
                if value:
                    protected.append(Path(value))
            try:
                wrapped = sandbox.wrap_command(
                    [shell, "-c", command],
                    workdir=workdir,
                    engine=engine,
                    tool=_tool_name(command),
                    read_only=read_only,
                    protected_paths=protected,
                )
            except Exception:  # noqa: BLE001 - fall back to an unwrapped run
                wrapped = None

        if wrapped is not None:
            launch: Any = wrapped
            launch_options: dict[str, Any] = {"shell": False}
        else:
            launch = command
            launch_options = {
                "shell": True,
                "executable": shell if Path(shell).exists() else None,
            }

        master_fd: int | None = None
        try:
            if use_pty:
                master_fd, slave_fd = pty.openpty()
                try:
                    proc = subprocess.Popen(
                        launch,
                        cwd=str(workdir),
                        stdout=slave_fd,
                        stderr=slave_fd,
                        stdin=subprocess.DEVNULL,
                        start_new_session=True,
                        env=env,
                        **launch_options,
                    )
                finally:
                    os.close(slave_fd)
            else:
                proc = subprocess.Popen(
                    launch,
                    cwd=str(workdir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    start_new_session=True,
                    env=env,
                    **launch_options,
                )
        except Exception as exc:  # noqa: BLE001
            if master_fd is not None:
                os.close(master_fd)
            self._log(item["id"], f"Could not launch command: {exc}", "error")
            return "failed", None, f"Could not launch command: {exc}"

        with self._lock:
            self._proc = proc

        line_queue: queue.Queue = queue.Queue()
        if use_pty:
            reader = threading.Thread(
                target=self._pump_pty, args=(master_fd, line_queue), daemon=True
            )
        else:
            reader = threading.Thread(
                target=self._pump_output, args=(proc.stdout, line_queue), daemon=True
            )
        reader.start()

        deadline = time.monotonic() + timeout if timeout > 0 else None
        timed_out = False
        stopped = False
        while True:
            if self._stop_event.is_set():
                stopped = True
                self._terminate(proc)
                break
            if deadline is not None and time.monotonic() > deadline:
                timed_out = True
                self._log(
                    item["id"],
                    f"Timed out after {timeout}s — terminating process.",
                    "error",
                )
                self._terminate(proc)
                break
            try:
                line = line_queue.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None and not reader.is_alive():
                    break
                continue
            if line is None:
                break
            if capture is not None:
                capture.append(_clean_line(line))
            self._log(item["id"], line)

        # Drain anything buffered after the process exited.
        while True:
            try:
                line = line_queue.get_nowait()
            except queue.Empty:
                break
            if line is not None:
                if capture is not None:
                    capture.append(_clean_line(line))
                self._log(item["id"], line)
        try:
            reader.join(timeout=2)
        except RuntimeError:
            pass

        try:
            exit_code = proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self._terminate(proc)
            exit_code = proc.poll()

        with self._lock:
            self._proc = None

        if stopped:
            return "cancelled", exit_code, "Stopped by user"
        if timed_out:
            return "failed", exit_code, f"Timed out after {timeout}s"
        if exit_code == 0:
            return "success", 0, None
        return "failed", exit_code, f"Exited with code {exit_code}"

    def _mark_failed(self, item: dict, note: str) -> None:
        self._update_item(
            item,
            status="failed",
            note=note,
            started_at=item.get("started_at") or now_iso(),
            finished_at=now_iso(),
        )
        self._set_completed()

    def _skip_remaining(self, items: list[dict], current: dict) -> None:
        for item in items:
            if item["position"] > current["position"] and item["status"] == "queued":
                self._update_item(
                    item,
                    status="skipped",
                    note="Skipped after failure",
                    finished_at=now_iso(),
                )
        self._set_completed()

    @staticmethod
    def _pump_output(stream: Any, out: queue.Queue) -> None:
        try:
            while True:
                line = stream.readline()
                if line == "":
                    break
                out.put(line.rstrip("\r\n"))
        except Exception as exc:  # noqa: BLE001
            out.put(f"[stream error: {exc}]")
        finally:
            try:
                stream.close()
            except Exception:
                pass
            out.put(None)

    @staticmethod
    def _pump_pty(fd: int, out: queue.Queue) -> None:
        """Read a PTY until the child closes it, emitting cleaned lines."""
        buffer = ""
        try:
            while True:
                try:
                    chunk = os.read(fd, 4096)
                except OSError as exc:
                    if exc.errno == errno.EIO:  # normal EOF on Linux PTYs
                        break
                    raise
                if not chunk:
                    break
                buffer += chunk.decode("utf-8", "replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    out.put(_clean_pty_line(line))
            if buffer:
                out.put(_clean_pty_line(buffer))
        except Exception as exc:  # noqa: BLE001
            out.put(f"[stream error: {exc}]")
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            out.put(None)

    @staticmethod
    def _terminate(proc: Any) -> None:
        if proc is None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
            return
        except Exception:
            pass
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except Exception:
                pass
