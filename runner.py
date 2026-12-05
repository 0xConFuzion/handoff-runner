"""Sequential handoff runner with live streaming and cancellation.

Supports four execution engines:
  * ``opencode`` — the OpenCode CLI with a model from a Go subscription
  * ``cli``      — any custom shell command template
  * ``local``    — a managed llama.cpp server running a local GGUF model
  * ``api``      — an existing OpenAI-compatible local model server
"""
from __future__ import annotations

import copy
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import opencode
import openai_api
import sandbox
from backup import create_backup, timestamp_slug
from llamacpp import LlamaCancelled, LlamaError, LlamaServer
from store import Store, now_iso

ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)
MAX_LINE_LENGTH = 4000
LOG_FLUSH_EVERY = 1

ENGINE_LABELS = {
    "opencode": "OpenCode",
    "cli": "Custom CLI",
    "local": "Local llama.cpp",
    "api": "Local API",
}

PLAN_PROMPT = """You are running a planning session only. Do not modify, create, or delete project files. Explore the repository read-only if you need to.

Read the handoff below and produce a new markdown handoff document for a coding session. The new document must be self-contained and include:
- a short title
- the goal and relevant context
- concrete, ordered implementation steps
- the files or areas likely to change
- how to verify the change

Return only the markdown document. Do not wrap it in code fences and do not add commentary before or after it.

--- BEGIN HANDOFF {filename} ---
{content}
--- END HANDOFF ---
"""

PLAN_SYSTEM_PROMPT = (
    "You are a read-only planning agent. Never modify files. Study the handoff "
    "and reply with a self-contained markdown handoff document for a coding "
    "session, including goal, ordered steps, files to touch, and verification."
)


class RunnerError(RuntimeError):
    """Raised when a run cannot be started or configured."""


def build_command(template: str, file_path: Path, workdir: Path) -> str:
    """Substitute shell-safe placeholders in a command template."""
    content = file_path.read_text(encoding="utf-8", errors="replace")
    mapping = {
        "file": str(file_path),
        "filename": file_path.name,
        "content": content,
        "dir": str(file_path.parent),
        "workdir": str(workdir),
    }
    pattern = re.compile(r"\{(file|filename|content|dir|workdir)\}")

    def replace(match: re.Match[str]) -> str:
        return shlex.quote(mapping[match.group(1)])

    return pattern.sub(replace, template)


def _clean_line(text: str) -> str:
    text = ANSI_RE.sub("", text).replace("\x00", "")
    if len(text) > MAX_LINE_LENGTH:
        text = text[:MAX_LINE_LENGTH] + " …"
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

    def __init__(self, store: Store) -> None:
        self._store = store
        self._lock = threading.RLock()
        self._subscribers: set[queue.Queue] = set()
        self._logs: deque[dict] = deque(maxlen=5000)
        self._state = "idle"  # idle | running | stopping
        self._run: dict | None = None
        self._current_item_id: int | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: Any = None
        self._log_conn = None
        self._log_pending = 0
        self.llama = LlamaServer(self._broadcast)
        self._load_last_run()

    # -- startup recovery -------------------------------------------------
    def _load_last_run(self) -> None:
        interrupted = self._store.fail_stale_runs()
        last = self._store.last_run()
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
        for log in last["logs"][-5000:]:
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
        if engine not in ENGINE_LABELS:
            raise RunnerError(f"Unknown engine: {engine}")

        label = self._validate_engine(engine, options)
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
            )
            self._state = "running"
            self._stop_event.clear()
            self._logs.clear()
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
            self._thread.start()

        self._broadcast("status", self._status_payload())
        return self.snapshot()

    def stop(self) -> bool:
        with self._lock:
            if self._state != "running":
                return False
            self._state = "stopping"
            self._stop_event.set()
            proc = self._proc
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

    def _validate_engine(self, engine: str, options: dict[str, Any]) -> str:
        if engine == "opencode":
            binary = opencode.find_binary(str(options.get("opencode_binary") or ""))
            if not binary:
                raise RunnerError(
                    "OpenCode CLI was not found. Install it or update the binary "
                    "path in Settings."
                )
            model = str(options.get("opencode_model") or "").strip()
            label = f"OpenCode · {model or 'default model'}"
            if options.get("opencode_attach_file"):
                label += " · attached file"
            return label

        if engine == "api":
            base = str(options.get("api_base_url") or "").strip()
            if not base:
                raise RunnerError("Set the Local API base URL in Settings.")
            try:
                openai_api.normalize_base_url(base)
            except LlamaError as exc:
                raise RunnerError(str(exc)) from exc
            model = str(options.get("api_model") or "").strip()
            if not model:
                raise RunnerError("Choose a model for the Local API engine.")
            return f"Local API · {model}"

        if engine == "local":
            binary = Path(str(options.get("llama_binary") or "")).expanduser()
            if not binary.is_file():
                raise RunnerError(
                    "llama-server was not found. Set its path in Settings or install "
                    "llama.cpp first."
                )
            model_path = Path(str(options.get("model_path") or "")).expanduser()
            if not model_path.is_file():
                raise RunnerError("Choose a valid GGUF model file in Settings.")
            ctx = options.get("llama_ctx") or "?"
            return f"llama.cpp · {model_path.name} · {ctx} ctx"

        template = str(options.get("command_template") or "").strip()
        if not template:
            raise RunnerError("The runner command is empty. Add one in Settings.")
        return template

    # -- internals --------------------------------------------------------
    def _status_payload(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "run": copy.deepcopy(self._run),
                "current_item_id": self._current_item_id,
            }

    def _open_log_connection(self) -> None:
        self._log_conn = self._store.connect()
        self._log_pending = 0

    def _flush_logs(self) -> None:
        if self._log_conn is not None:
            self._log_conn.commit()
            self._log_pending = 0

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
        self._broadcast("log", entry)
        if run_id is None:
            return
        if self._log_conn is not None:
            self._log_conn.execute(
                "INSERT INTO run_logs(run_id, item_id, ts, stream, text) VALUES (?, ?, ?, ?, ?)",
                (run_id, item_id, entry["ts"], stream, text),
            )
            self._log_pending += 1
            if self._log_pending >= LOG_FLUSH_EVERY:
                self._flush_logs()
        else:
            self._store.add_logs([(run_id, item_id, entry["ts"], stream, text)])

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
        timeout = int(options.get("per_file_timeout", 1800) or 0)
        stop_on_failure = bool(options.get("stop_on_failure", True))
        plan_then_code = bool(options.get("plan_then_code", False))
        any_failed = False
        stop_requested = False

        self._open_log_connection()
        try:
            self._log(
                None,
                f"Run #{run_id} started · {len(items)} handoff"
                f"{'s' if len(items) != 1 else ''} · {ENGINE_LABELS.get(engine, engine)}",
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
            backups_root = Path(backup_value).expanduser()
            backup_enabled = bool(options.get("backup_before_run", True)) and bool(
                backup_value
            )
            backup_stamp = timestamp_slug()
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

                if plan_then_code and backup_ok and not self._stop_event.is_set():
                    plan_text, plan_error = self._plan_handoff(
                        item, path, workdir, timeout, options
                    )
                    if plan_error is None:
                        try:
                            exec_path = self._write_plan_handoff(
                                handoff_dir, item, plan_text
                            )
                        except Exception as exc:  # noqa: BLE001
                            plan_error = f"could not save the plan handoff: {exc}"
                        else:
                            exec_item = {**item, "filename": exec_path.name}
                            self._log(
                                item["id"],
                                f"Code handoff created: {exec_path}",
                                "system",
                            )
                    if plan_error is not None:
                        self._log(
                            item["id"],
                            f"Planning failed: {plan_error}",
                            "error",
                        )

                if not backup_ok:
                    status, exit_code, note = (
                        "failed",
                        None,
                        "Backup failed; handoff was not run",
                    )
                elif plan_error is not None:
                    status, exit_code, note = (
                        "failed",
                        None,
                        f"Planning failed: {plan_error}",
                    )
                elif self._stop_event.is_set():
                    status, exit_code, note = "cancelled", None, "Stopped by user"
                    stop_requested = True
                else:
                    try:
                        if engine == "local":
                            status, exit_code, note = self._execute_local(
                                exec_item, exec_path, workdir, options
                            )
                        elif engine == "api":
                            status, exit_code, note = self._execute_api(
                                exec_item, exec_path, workdir, options
                            )
                        elif engine == "opencode":
                            status, exit_code, note = self._execute_opencode(
                                exec_item, exec_path, workdir, timeout, options
                            )
                        else:
                            status, exit_code, note = self._execute_shell(
                                exec_item, exec_path, workdir, timeout, options
                            )
                    except Exception as exc:  # noqa: BLE001 - keep the queue alive
                        status, exit_code, note = (
                            "failed",
                            None,
                            f"Runner error: {exc}",
                        )

                if status == "success" and exec_path != path:
                    note = f"Plan → {exec_path.name}"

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
                    finished_at=run_snapshot["finished_at"] if run_snapshot else now_iso(),
                    completed_items=self._run["completed_items"] if self._run else 0,
                )
            except Exception:
                pass

            self._log(
                None,
                f"Run finished · {run_snapshot['status'] if run_snapshot else 'failed'}",
                "system",
            )
            self._flush_logs()
            if self._log_conn is not None:
                try:
                    self._log_conn.close()
                except Exception:
                    pass
                self._log_conn = None
            self._broadcast("status", self._status_payload())
            if run_snapshot:
                self._broadcast("run", {"run": run_snapshot})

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

    def _plan_handoff(
        self,
        item: dict,
        path: Path,
        workdir: Path,
        timeout: int,
        options: dict[str, Any],
    ) -> tuple[str, str | None]:
        """Run a read-only planning pass and return the generated markdown."""
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return "", f"could not read the handoff: {exc}"

        prompt = PLAN_PROMPT.format(filename=item["filename"], content=content)
        data_dir = str(options.get("data_dir") or "").strip()
        prompt_root = (
            Path(data_dir).expanduser()
            if data_dir
            else Path(tempfile.gettempdir())
        )
        prompt_dir = prompt_root / "plan-prompts"
        run_id = self._run["id"] if self._run else 0
        prompt_path = prompt_dir / f"run-{run_id}-item-{item['id']}.md"
        try:
            prompt_dir.mkdir(parents=True, exist_ok=True)
            prompt_path.write_text(prompt, encoding="utf-8")
        except OSError as exc:
            return "", f"could not prepare the planning prompt: {exc}"

        engine = str(options.get("engine") or "cli")
        plan_options = dict(options)
        if engine == "local":
            plan_options["local_system_prompt"] = PLAN_SYSTEM_PROMPT
        elif engine == "api":
            plan_options["api_system_prompt"] = PLAN_SYSTEM_PROMPT
        elif engine == "opencode":
            plan_options["opencode_agent"] = str(
                options.get("opencode_plan_agent") or "plan"
            )
            plan_options["opencode_attach_file"] = False

        capture: list[str] = []
        self._log(item["id"], "Planning session started (read-only)…", "system")
        if bool(options.get("sandbox_runs", True)) and not sandbox.bwrap_available():
            self._log(
                item["id"],
                "Planning without a filesystem sandbox; relying on the plan prompt.",
                "system",
            )
        try:
            if engine == "local":
                status, _code, note = self._execute_local(
                    item, prompt_path, workdir, plan_options, capture=capture
                )
            elif engine == "api":
                status, _code, note = self._execute_api(
                    item, prompt_path, workdir, plan_options, capture=capture
                )
            elif engine == "opencode":
                status, _code, note = self._execute_opencode(
                    item,
                    prompt_path,
                    workdir,
                    timeout,
                    plan_options,
                    capture=capture,
                    read_only=True,
                )
            else:
                status, _code, note = self._execute_shell(
                    item,
                    prompt_path,
                    workdir,
                    timeout,
                    plan_options,
                    capture=capture,
                    read_only=True,
                )
        finally:
            try:
                prompt_path.unlink(missing_ok=True)
            except OSError:
                pass

        if status != "success":
            return "", note or f"planning {status}"
        text = "\n".join(capture).strip()
        if not text:
            return "", "the planning session produced no output"
        self._log(
            item["id"],
            f"Planning complete · {len(text)} characters",
            "system",
        )
        return text, None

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

    def _execute_shell(
        self,
        item: dict,
        path: Path,
        workdir: Path,
        timeout: int,
        options: dict[str, Any],
        *,
        capture: list[str] | None = None,
        read_only: bool = False,
    ) -> tuple[str, int | None, str | None]:
        try:
            command = build_command(
                str(options.get("command_template") or ""), path, workdir
            )
        except Exception as exc:  # noqa: BLE001
            self._log(item["id"], f"Could not prepare command: {exc}", "error")
            return "failed", None, f"Could not prepare command: {exc}"
        return self._execute_process(
            item,
            command,
            workdir,
            timeout,
            path,
            "cli",
            options,
            capture=capture,
            read_only=read_only,
        )

    def _execute_opencode(
        self,
        item: dict,
        path: Path,
        workdir: Path,
        timeout: int,
        options: dict[str, Any],
        *,
        capture: list[str] | None = None,
        read_only: bool = False,
    ) -> tuple[str, int | None, str | None]:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            command = opencode.build_command(
                binary=str(options.get("opencode_binary") or ""),
                content=content,
                filename=item["filename"],
                model=str(options.get("opencode_model") or ""),
                agent=str(options.get("opencode_agent") or ""),
                auto=bool(options.get("opencode_auto", True)),
                attach_file=bool(options.get("opencode_attach_file", False)),
                file_path=str(path),
            )
        except (opencode.OpenCodeError, OSError) as exc:
            self._log(item["id"], str(exc), "error")
            return "failed", None, str(exc)
        return self._execute_process(
            item,
            command,
            workdir,
            timeout,
            path,
            "opencode",
            options,
            capture=capture,
            read_only=read_only,
        )

    def _execute_local(
        self,
        item: dict,
        path: Path,
        workdir: Path,
        options: dict[str, Any],
        *,
        capture: list[str] | None = None,
    ) -> tuple[str, int | None, str | None]:
        config = {
            "binary": str(options.get("llama_binary") or ""),
            "model_path": str(options.get("model_path") or ""),
            "port": int(options.get("llama_port") or 8090),
            "ctx": int(options.get("llama_ctx") or 0),
            "gpu_layers": str(options.get("llama_gpu_layers") or "auto"),
            "threads": str(options.get("llama_threads") or ""),
            "extra_args": str(options.get("llama_extra_args") or ""),
        }
        item_id = item["id"]
        self._log(item_id, "Loading local model if needed…", "system")
        try:
            self.llama.ensure_running(config, self._stop_event)
        except LlamaCancelled:
            self.llama.stop()
            return "cancelled", None, "Stopped while loading the model"
        except LlamaError as exc:
            self._log(item_id, str(exc), "error")
            return "failed", None, str(exc)

        if self._stop_event.is_set():
            return "cancelled", None, "Stopped by user"

        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return "failed", None, f"Could not read handoff: {exc}"

        self._log(item_id, "Model ready — sending handoff.", "system")
        buffer = [""]

        def emit_lines(force: bool = False) -> None:
            while "\n" in buffer[0]:
                line, buffer[0] = buffer[0].split("\n", 1)
                self._log(item_id, line)
            if force and buffer[0]:
                self._log(item_id, buffer[0])
                buffer[0] = ""
            elif len(buffer[0]) > 240:
                self._log(item_id, buffer[0])
                buffer[0] = ""

        def on_chunk(text: str) -> None:
            if capture is not None:
                capture.append(text)
            buffer[0] += text
            emit_lines()

        try:
            self.llama.chat_stream(
                content,
                system_prompt=str(options.get("local_system_prompt") or ""),
                temperature=float(options.get("local_temperature") or 0.3),
                max_tokens=int(options.get("local_max_tokens") or 0),
                stop_event=self._stop_event,
                on_chunk=on_chunk,
            )
        except LlamaCancelled:
            emit_lines(force=True)
            return "cancelled", None, "Stopped by user"
        except LlamaError as exc:
            emit_lines(force=True)
            self._log(item_id, str(exc), "error")
            return "failed", None, str(exc)
        except Exception as exc:  # noqa: BLE001
            emit_lines(force=True)
            self._log(item_id, f"Local model error: {exc}", "error")
            return "failed", None, f"Local model error: {exc}"

        emit_lines(force=True)
        return "success", 0, None

    def _execute_api(
        self,
        item: dict,
        path: Path,
        workdir: Path,
        options: dict[str, Any],
        *,
        capture: list[str] | None = None,
    ) -> tuple[str, int | None, str | None]:
        item_id = item["id"]
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return "failed", None, f"Could not read handoff: {exc}"

        self._log(item_id, "Sending handoff to the local API…", "system")
        buffer = [""]

        def emit_lines(force: bool = False) -> None:
            while "\n" in buffer[0]:
                line, buffer[0] = buffer[0].split("\n", 1)
                self._log(item_id, line)
            if force and buffer[0]:
                self._log(item_id, buffer[0])
                buffer[0] = ""
            elif len(buffer[0]) > 240:
                self._log(item_id, buffer[0])
                buffer[0] = ""

        def on_chunk(text: str) -> None:
            if capture is not None:
                capture.append(text)
            buffer[0] += text
            emit_lines()

        try:
            openai_api.chat_stream(
                str(options.get("api_base_url") or ""),
                str(options.get("api_model") or ""),
                content,
                system_prompt=str(options.get("api_system_prompt") or ""),
                api_key=str(options.get("api_key") or ""),
                temperature=float(options.get("api_temperature") or 0.3),
                max_tokens=int(options.get("api_max_tokens") or 0),
                stop_event=self._stop_event,
                on_chunk=on_chunk,
            )
        except LlamaCancelled:
            emit_lines(force=True)
            return "cancelled", None, "Stopped by user"
        except LlamaError as exc:
            emit_lines(force=True)
            self._log(item_id, str(exc), "error")
            return "failed", None, str(exc)
        except Exception as exc:  # noqa: BLE001
            emit_lines(force=True)
            self._log(item_id, f"Local API error: {exc}", "error")
            return "failed", None, f"Local API error: {exc}"

        emit_lines(force=True)
        return "success", 0, None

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

        try:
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
            self._log(item["id"], f"Could not launch command: {exc}", "error")
            return "failed", None, f"Could not launch command: {exc}"

        with self._lock:
            self._proc = proc

        line_queue: queue.Queue = queue.Queue()
        reader = threading.Thread(
            target=self._pump_output,
            args=(proc.stdout, line_queue),
            daemon=True,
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
