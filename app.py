"""Handoff Runner — a local web app for running markdown handoffs in order."""
from __future__ import annotations

import argparse
import atexit
import json
import queue
import re
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, stream_with_context

import config
import huggingface
from downloads import DownloadCancelled
import llama_installer
import opencode
import openai_api
import sandbox
from plugin_registry import PluginRegistry
from llamacpp import LlamaError, scan_models
from runner import RunManager, RunnerError
from store import Store, iso_from_mtime

app = Flask(__name__)
app.json.sort_keys = False

store = Store(config.DB_PATH)
store.ensure_settings(config.default_settings())
store.migrate_settings(config.migrate_settings)
registry = PluginRegistry()
manager = RunManager(store, registry)
model_downloads = huggingface.ModelDownloadManager(manager.publish)

atexit.register(manager.shutdown)

installer_lock = threading.Lock()
installer_state: dict[str, Any] = {
    "state": "idle",
    "label": "",
    "variant": "",
    "tag": "",
    "bytes": 0,
    "total": 0,
    "percent": 0,
    "speed": 0,
    "eta": None,
    "message": "",
    "binary": "",
    "started_at": None,
    "updated_at": None,
}
installer_cancel = threading.Event()

ALLOWED_SETTINGS = {
    "handoff_dir",
    "workdir",
    "engine",
    "command_template",
    "opencode_binary",
    "opencode_model",
    "opencode_agent",
    "opencode_plan_agent",
    "opencode_auto",
    "opencode_attach_file",
    "llama_binary",
    "models_dir",
    "model_path",
    "llama_port",
    "llama_ctx",
    "llama_gpu_layers",
    "llama_threads",
    "llama_extra_args",
    "local_system_prompt",
    "local_temperature",
    "local_max_tokens",
    "llama_variant",
    "llama_tag",
    "api_base_url",
    "api_model",
    "api_key",
    "api_system_prompt",
    "api_temperature",
    "api_max_tokens",
    "per_file_timeout",
    "stop_on_failure",
    "backup_before_run",
    "sandbox_runs",
    "plan_then_code",
}

BOOLEAN_SETTINGS = {
    "opencode_auto",
    "opencode_attach_file",
    "stop_on_failure",
    "backup_before_run",
    "sandbox_runs",
    "plan_then_code",
}

NUMERIC_SETTINGS = {
    "llama_port": (1, 65535),
    "llama_ctx": (0, 4_000_000),
    "local_max_tokens": (-1, 4_000_000),
    "local_temperature": (0.0, 2.0),
    "api_temperature": (0.0, 2.0),
    "api_max_tokens": (-1, 4_000_000),
    "per_file_timeout": (0, 86_400),
}


# -- helpers --------------------------------------------------------------
def raw_settings() -> dict[str, str]:
    values = config.default_settings()
    values.update(store.get_settings())
    if not values.get("llama_binary"):
        detected = config.find_llama_binary()
        if detected:
            values["llama_binary"] = detected
    return values


def public_settings() -> dict[str, Any]:
    raw = raw_settings()
    result: dict[str, Any] = dict(raw)
    result["api_key_set"] = bool(raw.get("api_key"))
    result["api_key"] = ""
    for key in registry.secret_keys():
        if result.get(key):
            result[key] = ""
            result[key + "__set"] = True
    for key in BOOLEAN_SETTINGS:
        result[key] = raw.get(key, "0") in {"1", "true", "True", "on"}
    for key, (low, high) in NUMERIC_SETTINGS.items():
        try:
            value = float(raw.get(key, "0"))
            result[key] = int(value) if value.is_integer() else value
        except (TypeError, ValueError):
            result[key] = low
    return result


def resolve_dir(value: str, *, create: bool = True) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = config.BASE_DIR / path
    path = path.resolve()
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def sanitize_filename(name: str) -> str:
    name = Path(str(name or "")).name.strip()
    name = re.sub(r"[^A-Za-z0-9 ._()-]+", "-", name)
    name = re.sub(r"-{2,}", "-", name).strip(" .-")
    if not name:
        name = "handoff"
    if not name.lower().endswith(".md"):
        name += ".md"
    stem = Path(name).stem[:80]
    return stem + ".md"


def unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix or ".md"
    for index in range(2, 1000):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError("Could not find a free filename.")


def file_title(path: Path) -> str:
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return path.stem
    for line in head.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            line = line.lstrip("#").strip()
        if line:
            return line[:120]
    return path.stem


def queue_payload() -> list[dict]:
    settings = raw_settings()
    directory = resolve_dir(settings["handoff_dir"])
    rows = store.sync_queue(directory)
    latest = store.latest_item_by_filename()
    entries: list[dict] = []
    for row in rows:
        try:
            path = sandbox.ensure_inside(
                sandbox.safe_join(directory, row["filename"]),
                directory,
                label="Handoff",
            )
            stat = path.stat()
            last = latest.get(row["filename"])
            changed_since_run = None
            if last and last.get("finished_at"):
                try:
                    finished = datetime.fromisoformat(str(last["finished_at"]))
                    changed_since_run = stat.st_mtime > finished.timestamp()
                except ValueError:
                    changed_since_run = None
            entries.append(
                {
                    "filename": row["filename"],
                    "position": row["position"],
                    "enabled": row["enabled"],
                    "title": file_title(path),
                    "size": stat.st_size,
                    "modified": iso_from_mtime(stat.st_mtime),
                    "exists": True,
                    "last_run": (
                        {
                            "run_id": last.get("run_id"),
                            "status": last.get("status"),
                            "note": last.get("note"),
                            "finished_at": last.get("finished_at"),
                        }
                        if last
                        else None
                    ),
                    "changed_since_run": changed_since_run,
                }
            )
        except (OSError, sandbox.AccessError):
            continue
    return entries


def run_options() -> dict[str, Any]:
    settings = public_settings()
    raw = raw_settings()
    return {
        "engine": settings["engine"],
        "handoff_dir": settings["handoff_dir"],
        "workdir": settings["workdir"],
        "command_template": settings["command_template"],
        "per_file_timeout": settings["per_file_timeout"],
        "stop_on_failure": settings["stop_on_failure"],
        "backup_before_run": settings["backup_before_run"],
        "sandbox_runs": settings["sandbox_runs"],
        "plan_then_code": settings["plan_then_code"],
        "backups_dir": str(config.BACKUPS_DIR),
        "data_dir": str(config.DATA_DIR),
        "opencode_binary": settings["opencode_binary"],
        "opencode_model": settings["opencode_model"],
        "opencode_agent": settings["opencode_agent"],
        "opencode_plan_agent": settings["opencode_plan_agent"],
        "opencode_auto": settings["opencode_auto"],
        "opencode_attach_file": settings["opencode_attach_file"],
        "llama_binary": settings["llama_binary"],
        "model_path": settings["model_path"],
        "llama_port": settings["llama_port"],
        "llama_ctx": settings["llama_ctx"],
        "llama_gpu_layers": settings["llama_gpu_layers"],
        "llama_threads": settings["llama_threads"],
        "llama_extra_args": settings["llama_extra_args"],
        "local_system_prompt": settings["local_system_prompt"],
        "local_temperature": settings["local_temperature"],
        "local_max_tokens": settings["local_max_tokens"],
        "api_base_url": settings["api_base_url"],
        "api_model": settings["api_model"],
        "api_key": raw.get("api_key", ""),
        "api_system_prompt": settings["api_system_prompt"],
        "api_temperature": settings["api_temperature"],
        "api_max_tokens": settings["api_max_tokens"],
        "plugin_config": registry.config_map(raw_settings()),
    }


def state_payload() -> dict[str, Any]:
    settings = public_settings()
    return {
        "version": config.VERSION,
        "files": queue_payload(),
        "runner": manager.snapshot(),
        "settings": settings,
        "detected": config.detect_clis(),
        "llama": manager.llama.status(),
        "sandbox": {"available": sandbox.bwrap_available()},
        "gpu": llama_installer.detect_gpu(),
        "installer": _installer_snapshot(),
        "model_download": model_downloads.status(),
        "plugins": _plugin_descriptors(),
        "paths": {
            "base": str(config.BASE_DIR),
            "data": str(config.DATA_DIR),
            "backups": str(config.BACKUPS_DIR),
        },
    }


def error(message: str, status: int = 400):
    return jsonify({"error": message}), status


# -- pages ----------------------------------------------------------------
@app.get("/")
def index():
    return render_template("index.html", version=config.VERSION)


@app.get("/api/state")
def api_state():
    return jsonify(state_payload())


def _directory_stats(path: Path) -> dict[str, Any]:
    total = 0
    files = 0
    if path.is_dir():
        try:
            for entry in path.rglob("*"):
                if entry.is_file():
                    try:
                        total += entry.stat().st_size
                        files += 1
                    except OSError:
                        continue
        except OSError:
            pass
    return {"files": files, "bytes": total}


@app.get("/api/system")
def api_system():
    backups = config.BACKUPS_DIR
    backup_dirs = 0
    if backups.is_dir():
        try:
            backup_dirs = sum(1 for entry in backups.iterdir() if entry.is_dir())
        except OSError:
            backup_dirs = 0
    return jsonify(
        {
            "version": config.VERSION,
            "paths": {
                "base": str(config.BASE_DIR),
                "data": str(config.DATA_DIR),
                "backups": str(backups),
            },
            "sandbox": {"available": sandbox.bwrap_available()},
            "gpu": llama_installer.detect_gpu(),
            "installer": _installer_snapshot(),
            "backups": {**_directory_stats(backups), "runs": backup_dirs},
        }
    )


# -- files ----------------------------------------------------------------
@app.post("/api/files")
def api_create_file():
    data = request.get_json(silent=True) or {}
    filename = sanitize_filename(str(data.get("filename") or "handoff.md"))
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return error("The handoff content is empty.")
    if len(content.encode("utf-8")) > 5 * 1024 * 1024:
        return error("Handoffs are limited to 5 MB.")

    directory = resolve_dir(raw_settings()["handoff_dir"])
    path = unique_path(directory, filename)
    try:
        sandbox.ensure_inside(path, directory, label="Handoff")
    except sandbox.AccessError as exc:
        return error(str(exc))
    try:
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        return error(f"Could not save the file: {exc}")

    return jsonify(
        {
            "filename": path.name,
            "files": queue_payload(),
        }
    )


@app.put("/api/files/<path:filename>")
def api_update_file(filename: str):
    data = request.get_json(silent=True) or {}
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return error("The handoff content is empty.")
    if len(content.encode("utf-8")) > 5 * 1024 * 1024:
        return error("Handoffs are limited to 5 MB.")

    directory = resolve_dir(raw_settings()["handoff_dir"])
    try:
        path = sandbox.ensure_inside(
            sandbox.safe_join(directory, filename),
            directory,
            label="Handoff",
        )
    except sandbox.AccessError:
        return error("Invalid filename.")
    if not path.is_file():
        return error("File not found.", 404)
    try:
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        return error(f"Could not save the file: {exc}")

    return jsonify({"filename": path.name, "files": queue_payload()})


@app.delete("/api/files/<path:filename>")
def api_delete_file(filename: str):
    directory = resolve_dir(raw_settings()["handoff_dir"])
    try:
        path = sandbox.safe_join(directory, filename)
    except sandbox.AccessError:
        return error("Invalid filename.")
    if path.is_symlink() or (path.exists() and path.is_file()):
        try:
            path.unlink()
        except OSError as exc:
            return error(f"Could not delete the file: {exc}")
    return jsonify({"files": queue_payload()})


@app.get("/api/files/<path:filename>/content")
def api_file_content(filename: str):
    directory = resolve_dir(raw_settings()["handoff_dir"])
    try:
        path = sandbox.ensure_inside(
            sandbox.safe_join(directory, filename),
            directory,
            label="Handoff",
        )
    except sandbox.AccessError:
        return error("Invalid filename.")
    if not path.is_file():
        return error("File not found.", 404)
    try:
        if path.stat().st_size > 5 * 1024 * 1024:
            return error("File is too large to preview.")
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return error(f"Could not read the file: {exc}")
    return jsonify({"filename": filename, "content": content})


# -- queue ----------------------------------------------------------------
@app.post("/api/queue/order")
def api_queue_order():
    data = request.get_json(silent=True) or {}
    order = data.get("order")
    if not isinstance(order, list) or not all(isinstance(name, str) for name in order):
        return error("Expected an ordered list of filenames.")
    store.set_order(order)
    return jsonify({"files": queue_payload()})


@app.post("/api/queue/toggle")
def api_queue_toggle():
    data = request.get_json(silent=True) or {}
    filename = str(data.get("filename") or "")
    if not filename:
        return error("Missing filename.")
    store.set_enabled(filename, bool(data.get("enabled")))
    return jsonify({"files": queue_payload()})


@app.post("/api/queue/rescan")
def api_queue_rescan():
    return jsonify({"files": queue_payload()})


# -- runs -----------------------------------------------------------------
@app.post("/api/run/start")
def api_run_start():
    data = request.get_json(silent=True) or {}
    settings = public_settings()
    directory = resolve_dir(settings["handoff_dir"])
    store.sync_queue(directory)

    names = data.get("filenames")
    if names is None and data.get("filename"):
        names = [data["filename"]]
    if names is None:
        names = store.enabled_filenames()
    if not isinstance(names, list) or not names:
        return error("The queue is empty. Add or enable at least one handoff.")
    if not all(isinstance(name, str) for name in names):
        return error("Invalid file list.")

    valid: set[str] = set()
    for entry in directory.iterdir():
        if not entry.is_file() or entry.suffix.lower() != ".md":
            continue
        try:
            sandbox.ensure_inside(
                sandbox.safe_join(directory, entry.name),
                directory,
                label="Handoff",
            )
        except sandbox.AccessError:
            continue
        valid.add(entry.name)
    missing = [name for name in names if Path(name).name != name or name not in valid]
    if missing:
        return error(f"Handoff file not found: {', '.join(missing[:3])}")

    try:
        snapshot = manager.start(names, run_options())
    except RunnerError as exc:
        return error(str(exc))
    return jsonify(snapshot), 202


@app.post("/api/run/stop")
def api_run_stop():
    stopped = manager.stop()
    if not stopped:
        return error("No run is in progress.", 409)
    return jsonify(manager.snapshot())


@app.get("/api/run/stream")
def api_run_stream():
    subscription = manager.subscribe()

    def events():
        try:
            yield _sse("snapshot", manager.snapshot())
            while True:
                try:
                    message = subscription.get(timeout=15)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                yield _sse(message["event"], message["data"])
        finally:
            manager.unsubscribe(subscription)

    return Response(
        stream_with_context(events()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# -- history --------------------------------------------------------------
@app.get("/api/history")
def api_history():
    try:
        limit = min(max(int(request.args.get("limit", 100)), 1), 500)
    except ValueError:
        limit = 100
    return jsonify({"runs": store.list_runs(limit)})


@app.get("/api/history/<int:run_id>")
def api_history_detail(run_id: int):
    lazy = request.args.get("lazy") == "1"
    run = store.get_run(run_id, include_logs=not lazy)
    if run is None:
        return error("Run not found.", 404)
    return jsonify({"run": run})


@app.get("/api/history/<int:run_id>/items/<int:item_id>/logs")
def api_history_item_logs(run_id: int, item_id: int):
    if store.get_run_item(run_id, item_id) is None:
        return error("Item not found.", 404)
    return jsonify(
        {
            "run_id": run_id,
            "item_id": item_id,
            "logs": store.get_item_logs(run_id, item_id),
        }
    )


@app.delete("/api/history/<int:run_id>")
def api_history_delete(run_id: int):
    snapshot = manager.snapshot()
    active = snapshot.get("run") if snapshot.get("state") in {"running", "stopping"} else None
    if active and active.get("id") == run_id:
        return error("Stop the current run before deleting it.", 409)
    if store.delete_run(run_id):
        return jsonify({"ok": True})
    return error("Run not found.", 404)


@app.delete("/api/history")
def api_history_clear():
    if manager.is_running:
        return error("Stop the current run before clearing history.", 409)
    store.clear_history()
    return jsonify({"ok": True})


# -- settings -------------------------------------------------------------
@app.get("/api/settings")
def api_settings_get():
    return jsonify(
        {
            "settings": public_settings(),
            "detected": config.detect_clis(),
            "llama": manager.llama.status(),
            "sandbox": {"available": sandbox.bwrap_available()},
        }
    )


@app.post("/api/settings")
def api_settings_save():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return error("Expected a settings object.")

    current = raw_settings()
    updated: dict[str, str] = {}
    allowed = set(ALLOWED_SETTINGS) | registry.config_keys()
    secret_keys = registry.secret_keys()
    for key, value in data.items():
        if key not in allowed:
            continue
        if key in secret_keys and isinstance(value, str) and not value.strip() and current.get(key):
            continue
        if key == "api_key" and isinstance(value, str) and not value.strip() and current.get("api_key"):
            # An empty field in the UI means "keep the stored key".
            continue
        if key in BOOLEAN_SETTINGS:
            updated[key] = "1" if bool(value) else "0"
            continue
        if key in NUMERIC_SETTINGS:
            low, high = NUMERIC_SETTINGS[key]
            try:
                number = float(value)
            except (TypeError, ValueError):
                return error(f"{key} must be a number.")
            if not low <= number <= high:
                return error(f"{key} must be between {low} and {high}.")
            updated[key] = str(int(number)) if number.is_integer() else str(number)
            continue
        if not isinstance(value, str):
            return error(f"{key} must be text.")
        if len(value) > 20000:
            return error(f"{key} is too long.")
        updated[key] = value.strip()

    if "engine" in updated and not registry.provider(updated["engine"]):
        return error("Unknown engine.")

    if "handoff_dir" in updated:
        try:
            updated["handoff_dir"] = str(resolve_dir(updated["handoff_dir"]))
        except OSError as exc:
            return error(f"Could not use that handoff folder: {exc}")
        if Path(updated["handoff_dir"]) == Path(Path(updated["handoff_dir"]).anchor):
            return error("The filesystem root cannot be used as a handoff folder.")
    if "models_dir" in updated:
        try:
            updated["models_dir"] = str(resolve_dir(updated["models_dir"]))
        except OSError as exc:
            return error(f"Could not use that models folder: {exc}")
        if Path(updated["models_dir"]) == Path(Path(updated["models_dir"]).anchor):
            return error("The filesystem root cannot be used as a models folder.")
    if "workdir" in updated:
        workdir = Path(updated["workdir"]).expanduser()
        if not workdir.is_absolute():
            workdir = config.BASE_DIR / workdir
        workdir = workdir.resolve()
        if not workdir.is_dir():
            return error(f"Working directory does not exist: {workdir}")
        if workdir == Path(workdir.anchor):
            return error("The filesystem root cannot be used as a working directory.")
        updated["workdir"] = str(workdir)

    if "llama_binary" in updated and updated["llama_binary"]:
        binary = Path(updated["llama_binary"]).expanduser()
        if not binary.is_file():
            return error(f"llama-server not found at: {binary}")
        updated["llama_binary"] = str(binary.resolve())
    if "model_path" in updated and updated["model_path"]:
        model = Path(updated["model_path"]).expanduser()
        if not model.is_file():
            return error(f"Model file not found: {model}")
        updated["model_path"] = str(model.resolve())
    if "opencode_model" in updated:
        model = updated["opencode_model"]
        if model and "/" not in model:
            return error("OpenCode models use the form provider/model.")
    if "api_base_url" in updated and updated["api_base_url"]:
        try:
            updated["api_base_url"] = openai_api.normalize_base_url(updated["api_base_url"])
        except openai_api.LlamaError as exc:
            return error(str(exc))

    llama_changed = any(
        key in updated
        for key in ("llama_binary", "model_path", "llama_port", "llama_ctx")
    ) and any(
        updated.get(key, current.get(key)) != current.get(key)
        for key in ("llama_binary", "model_path", "llama_port", "llama_ctx")
    )
    if llama_changed:
        manager.llama.stop()

    store.set_settings(updated)
    if "handoff_dir" in updated or "workdir" in updated:
        store.sync_queue(resolve_dir(raw_settings()["handoff_dir"]))

    return jsonify(
        {
            "settings": public_settings(),
            "files": queue_payload(),
            "detected": config.detect_clis(),
            "llama": manager.llama.status(),
            "sandbox": {"available": sandbox.bwrap_available()},
        }
    )


# -- opencode -------------------------------------------------------------
@app.get("/api/opencode/models")
def api_opencode_models():
    settings = raw_settings()
    binary = settings["opencode_binary"]
    force = request.args.get("refresh") == "1"
    try:
        data = opencode.list_models(binary, force=force, provider="opencode-go")
    except opencode.OpenCodeError as exc:
        return jsonify(
            {
                "error": str(exc),
                "models": [],
                "auth": opencode.auth_lines(binary),
                "binary": opencode.find_binary(binary),
            }
        ), 400
    return jsonify(
        {
            **data,
            "auth": opencode.auth_lines(binary),
            "binary": opencode.find_binary(binary),
            "models": data["models"],
        }
    )


# -- local OpenAI-compatible API ------------------------------------------
@app.route("/api/localapi/models", methods=["GET", "POST"])
def api_localapi_models():
    settings = raw_settings()
    data = request.get_json(silent=True) or {}
    base = str(data.get("base_url") or settings.get("api_base_url") or "").strip()
    key = str(data.get("api_key") or settings.get("api_key") or "").strip()
    if not base:
        return error("Set the Local API base URL first.")
    try:
        models = openai_api.list_models(base, key)
    except openai_api.LlamaError as exc:
        return error(str(exc), 502)
    return jsonify({"models": models, "base_url": openai_api.normalize_base_url(base)})


# -- llama.cpp ------------------------------------------------------------
def llama_config() -> dict[str, Any]:
    settings = public_settings()
    return {
        "binary": settings["llama_binary"],
        "model_path": settings["model_path"],
        "port": settings["llama_port"],
        "ctx": settings["llama_ctx"],
        "gpu_layers": settings["llama_gpu_layers"],
        "threads": settings["llama_threads"],
        "extra_args": settings["llama_extra_args"],
    }


@app.get("/api/llama/status")
def api_llama_status():
    return jsonify(manager.llama.status())


@app.post("/api/llama/start")
def api_llama_start():
    data = request.get_json(silent=True) or {}
    cfg = llama_config()
    if data.get("model_path"):
        cfg["model_path"] = str(data["model_path"])
    if not cfg["binary"] or not Path(cfg["binary"]).expanduser().is_file():
        return error("llama-server was not found. Set its path in Settings.")
    if not cfg["model_path"] or not Path(cfg["model_path"]).expanduser().is_file():
        return error("Choose a valid GGUF model file first.")

    def load() -> None:
        try:
            manager.llama.ensure_running(cfg)
        except LlamaError:
            pass

    threading.Thread(target=load, daemon=True, name="llama-load").start()
    return jsonify({"starting": True, "status": manager.llama.status()}), 202


@app.post("/api/llama/stop")
def api_llama_stop():
    manager.llama.stop()
    return jsonify(manager.llama.status())


@app.get("/api/models")
def api_models():
    settings = raw_settings()
    # Only look where the user pointed us (plus the bundled models folder) —
    # the app should not crawl the whole home directory looking for files.
    dirs: list[str] = []
    for candidate in (
        settings.get("models_dir", ""),
        str(config.MODELS_DIR),
    ):
        if candidate and candidate not in dirs:
            dirs.append(candidate)
    if settings.get("model_path"):
        parent = str(Path(settings["model_path"]).expanduser().parent)
        if parent not in dirs:
            dirs.append(parent)
    models = scan_models(*dirs)
    return jsonify(
        {
            "models": models,
            "dirs": [str(Path(directory).expanduser()) for directory in dirs],
            "selected": settings.get("model_path", ""),
        }
    )


# -- Hugging Face models ---------------------------------------------------
@app.get("/api/huggingface/search")
def api_huggingface_search():
    try:
        data = huggingface.search_models(
            query=request.args.get("q", ""),
            sort=request.args.get("sort", "downloads"),
            skip=request.args.get("skip", "0"),
            limit=request.args.get("limit", "30"),
        )
    except huggingface.HuggingFaceError as exc:
        return error(str(exc), 502)
    return jsonify(data)


@app.get("/api/huggingface/models/<path:repo_id>")
def api_huggingface_model(repo_id: str):
    try:
        return jsonify(huggingface.model_detail(repo_id))
    except huggingface.HuggingFaceError as exc:
        return error(str(exc), 502)


@app.post("/api/models/download")
def api_models_download():
    data = request.get_json(silent=True) or {}
    repo_id = str(data.get("repo_id") or "").strip()
    filename = str(data.get("filename") or "").strip()
    if not repo_id or not filename:
        return error("Choose a Hugging Face model file to download.")
    models_dir = resolve_dir(raw_settings().get("models_dir") or str(config.MODELS_DIR))
    try:
        status = model_downloads.start(repo_id, filename, models_dir)
    except huggingface.HuggingFaceError as exc:
        return error(str(exc))
    return jsonify(status), 202


@app.get("/api/models/download/status")
def api_models_download_status():
    return jsonify(model_downloads.status())


@app.post("/api/models/download/cancel")
def api_models_download_cancel():
    try:
        return jsonify(model_downloads.cancel()), 202
    except huggingface.HuggingFaceError as exc:
        return error(str(exc), 409)


# -- plugins ---------------------------------------------------------------
def _plugin_descriptors() -> list[dict[str, Any]]:
    settings = raw_settings()
    descriptors = registry.descriptors_for(settings)
    for descriptor in descriptors:
        config = registry.config_for(descriptor["id"], settings)
        for field in descriptor.get("config_schema", []):
            if field.get("type") == "secret":
                key = str(field.get("key") or "")
                if key and config.get(key):
                    config[key] = ""
                    config[key + "__set"] = True
        descriptor["config"] = config
    return descriptors


@app.get("/api/plugins")
def api_plugins():
    return jsonify({"plugins": _plugin_descriptors(), "errors": registry.errors})


@app.post("/api/plugins/reload")
def api_plugins_reload():
    registry.reload()
    return jsonify({"plugins": _plugin_descriptors(), "errors": registry.errors})


@app.post("/api/plugins/<plugin_id>/enable")
def api_plugin_enable(plugin_id: str):
    descriptor = next((item for item in registry.descriptors if item["id"] == plugin_id), None)
    if descriptor is None:
        return error("Plugin not found.", 404)
    if descriptor.get("builtin"):
        return error("Built-in providers are always enabled.")
    enabled = bool((request.get_json(silent=True) or {}).get("enabled"))
    if plugin_id == "plan-then-code":
        store.set_settings({"plan_then_code": "1" if enabled else "0"})
    else:
        store.set_settings({f"plugin.{plugin_id}.enabled": "1" if enabled else "0"})
    return jsonify({"plugins": _plugin_descriptors(), "settings": public_settings(), "errors": registry.errors})


@app.post("/api/plugins/<plugin_id>/config")
def api_plugin_config(plugin_id: str):
    descriptor = next((item for item in registry.descriptors if item["id"] == plugin_id), None)
    if descriptor is None:
        return error("Plugin not found.", 404)
    if descriptor.get("builtin"):
        return error("Built-in provider settings are edited in Settings.")
    body = request.get_json(silent=True) or {}
    updates: dict[str, str] = {}
    current = raw_settings()
    for field in descriptor.get("config_schema", []):
        key = str(field.get("key") or "")
        if not key or key not in body:
            continue
        value = body.get(key)
        setting_key = registry.setting_key(plugin_id, key)
        if field.get("type") == "switch":
            updates[setting_key] = "1" if bool(value) else "0"
            continue
        if field.get("type") == "secret":
            if value is None or str(value) == "":
                continue
            updates[setting_key] = str(value).strip()
            continue
        if field.get("type") == "number":
            try:
                number = float(value)
            except (TypeError, ValueError):
                return error(f"{field.get('label') or key} must be a number.")
            updates[setting_key] = str(int(number)) if number.is_integer() else str(number)
            continue
        updates[setting_key] = str(value or "").strip()
    store.set_settings(updates)
    return jsonify({"plugins": _plugin_descriptors(), "settings": public_settings(), "errors": registry.errors})


@app.post("/api/plugins/<plugin_id>/action")
def api_plugin_action(plugin_id: str):
    provider = registry.provider(plugin_id)
    if provider is None:
        return error("Plugin provider not found.", 404)
    action_id = str((request.get_json(silent=True) or {}).get("action") or "")
    try:
        result = provider.action(action_id, raw_settings())
    except Exception as exc:  # noqa: BLE001
        return error(str(exc))
    return jsonify({"result": result})


# -- llama.cpp installer ---------------------------------------------------
def _installer_snapshot() -> dict[str, Any]:
    with installer_lock:
        return dict(installer_state)


def _update_installer(**updates: Any) -> dict[str, Any]:
    with installer_lock:
        installer_state.update(updates)
        installer_state["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        snapshot = dict(installer_state)
    manager.publish("llama_install", snapshot)
    return snapshot


def _installer_progress(payload: dict[str, Any]) -> None:
    allowed = {"state", "label", "variant", "tag", "bytes", "total", "percent", "speed", "eta", "message", "binary", "verification"}
    _update_installer(**{key: value for key, value in payload.items() if key in allowed})


def _run_install(variant: str) -> None:
    try:
        _update_installer(state="resolving", message="Resolving the latest llama.cpp release…", label="llama.cpp")
        manifest = llama_installer.install_variant(
            variant,
            progress=_installer_progress,
            cancel_event=installer_cancel,
            force=True,
        )
        store.set_settings(
            {
                "llama_binary": manifest["binary"],
                "llama_gpu_layers": "0" if variant == "cpu" else "99",
                "llama_variant": variant,
                "llama_tag": manifest.get("tag", ""),
            }
        )
        manager.llama.stop()
        llama_installer.detect_gpu(force=True)
        _update_installer(
            state="done",
            label=manifest.get("label") or variant,
            variant=variant,
            tag=manifest.get("tag") or "",
            percent=100,
            bytes=manifest.get("bytes") or 0,
            total=manifest.get("bytes") or 0,
            binary=manifest["binary"],
            verification=manifest.get("verification") or {},
            message="llama.cpp installed. Save settings to review the selected binary.",
        )
    except DownloadCancelled:
        _update_installer(state="cancelled", message="Install cancelled. Partial download data is kept for resume.")
    except llama_installer.InstallerError as exc:
        _update_installer(state="error", message=str(exc))
    except Exception as exc:
        _update_installer(state="error", message=f"Install failed: {exc}")


@app.get("/api/llama/install-options")
def api_llama_install_options():
    try:
        return jsonify(llama_installer.install_options(force=request.args.get("refresh") == "1"))
    except llama_installer.InstallerError as exc:
        return error(str(exc), 502)


@app.get("/api/llama/install/status")
def api_llama_install_status():
    return jsonify(_installer_snapshot())


@app.post("/api/llama/install")
def api_llama_install():
    data = request.get_json(silent=True) or {}
    variant = str(data.get("variant") or "").strip()
    if not variant:
        return error("Choose a llama.cpp variant to install.")
    with installer_lock:
        if installer_state.get("state") in {"resolving", "downloading", "extracting", "verifying"}:
            return error("A llama.cpp install is already in progress.", 409)
    installer_cancel.clear()
    _update_installer(
        state="resolving",
        label="llama.cpp",
        variant=variant,
        tag="",
        bytes=0,
        total=0,
        percent=0,
        speed=0,
        eta=None,
        message="Starting install…",
        binary="",
        started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    threading.Thread(target=_run_install, args=(variant,), daemon=True, name="llama-install").start()
    return jsonify(_installer_snapshot()), 202


@app.post("/api/llama/install/cancel")
def api_llama_install_cancel():
    with installer_lock:
        active = installer_state.get("state") in {"resolving", "downloading", "extracting", "verifying"}
    if not active:
        return error("No llama.cpp install is in progress.", 409)
    installer_cancel.set()
    _update_installer(state="cancelling", message="Cancelling install…")
    return jsonify(_installer_snapshot()), 202


# -- entry point ----------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Run markdown handoffs in order.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="Don't open a browser.")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print(f"\n  Handoff Runner {config.VERSION}")
    print(f"  {url}\n")
    print(f"  Handoffs: {resolve_dir(raw_settings()['handoff_dir'])}")
    print(f"  Engine:   {raw_settings()['engine']}\n")

    if not args.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    try:
        app.run(
            host=args.host,
            port=args.port,
            debug=False,
            use_reloader=False,
            threaded=True,
        )
    finally:
        manager.shutdown()


if __name__ == "__main__":
    main()
