"""Model discovery, Hugging Face search/download, and llama.cpp server routes."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request

from handoff_runner import binary_policy, config
from handoff_runner.engines import opencode, openai_api
from handoff_runner.engines.llamacpp import LlamaError, scan_models
from handoff_runner.web import deps, helpers

bp = Blueprint("models", __name__)


def _untrusted_roots() -> tuple:
    settings = helpers.raw_settings()
    return binary_policy.app_untrusted_roots(
        workdir=str(settings.get("workdir") or ""),
        handoff_dir=str(settings.get("handoff_dir") or ""),
    )


@bp.get("/api/opencode/models")
def api_opencode_models():
    # A forced refresh launches the CLI; that is a helper launch and is
    # paused while a run is active.  Cached reads stay available.
    if request.args.get("refresh") == "1":
        conflict = helpers.run_conflict()
        if conflict:
            return conflict
    roots = _untrusted_roots()
    settings = helpers.raw_settings()
    binary = settings["opencode_binary"]
    force = request.args.get("refresh") == "1"
    try:
        data = opencode.list_models(
            binary, force=force, provider="opencode-go", untrusted=roots
        )
    except opencode.OpenCodeError as exc:
        # The binary may itself be the problem (e.g. it sits under an
        # untrusted folder), so the diagnostics must not raise again.
        logging.error("OpenCode error: %s", exc)
        try:
            binary_path = opencode.find_binary(binary, untrusted=roots)
        except opencode.OpenCodeError:
            binary_path = ""
        try:
            auth = opencode.auth_lines(binary, untrusted=roots)
        except opencode.OpenCodeError:
            auth = []
        return jsonify(
            {
                "error": "Could not load OpenCode models.",
                "models": [],
                "auth": auth,
                "binary": binary_path,
            }
        ), 400
    return jsonify(
        {
            **data,
            "auth": opencode.auth_lines(binary, untrusted=roots),
            "binary": opencode.find_binary(binary, untrusted=roots),
            "models": data["models"],
        }
    )


@bp.route("/api/localapi/models", methods=["GET", "POST"])
def api_localapi_models():
    settings = helpers.raw_settings()
    data = request.get_json(silent=True) or {}
    base = str(data.get("base_url") or settings.get("api_base_url") or "").strip()
    key = str(data.get("api_key") or settings.get("api_key") or "").strip()
    if not base:
        return helpers.error("Set the Local API base URL first.")
    try:
        models = openai_api.list_models(base, key)
    except openai_api.LlamaError as exc:
        return helpers.safe_error(exc, status=502, message="Could not load Local API models.")
    return jsonify({"models": models, "base_url": openai_api.normalize_base_url(base)})


def llama_config() -> dict[str, Any]:
    settings = helpers.public_settings()
    return {
        "binary": settings["llama_binary"],
        "model_path": settings["model_path"],
        "port": settings["llama_port"],
        "ctx": settings["llama_ctx"],
        "gpu_layers": settings["llama_gpu_layers"],
        "threads": settings["llama_threads"],
        "extra_args": settings["llama_extra_args"],
    }


@bp.get("/api/llama/status")
def api_llama_status():
    return jsonify(deps.manager.llama.status())


@bp.post("/api/llama/start")
def api_llama_start():
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    data = request.get_json(silent=True) or {}
    cfg = llama_config()
    if data.get("model_path"):
        cfg["model_path"] = str(data["model_path"])
    if not cfg["binary"] or not Path(cfg["binary"]).expanduser().is_file():
        return helpers.error("llama-server was not found. Set its path in Settings.")

    # Confine model_path to the configured models directory.
    if not cfg["model_path"]:
        return helpers.error("Choose a valid GGUF model file first.")

    model_path = Path(cfg["model_path"]).expanduser().resolve()
    settings = helpers.raw_settings()
    models_dir = Path(settings.get("models_dir", config.MODELS_DIR)).expanduser().resolve()

    # Ensure the model path is within the allowed models directory.
    if not (model_path.is_relative_to(models_dir) or model_path == models_dir):
        return helpers.error("Model path must be within the configured models directory.")

    if not model_path.is_file():
        return helpers.error("Choose a valid GGUF model file first.")

    def load() -> None:
        try:
            deps.manager.llama.ensure_running(cfg)
        except LlamaError:
            pass

    threading.Thread(target=load, daemon=True, name="llama-load").start()
    return jsonify({"starting": True, "status": deps.manager.llama.status()}), 202


@bp.post("/api/llama/stop")
def api_llama_stop():
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    deps.manager.llama.stop()
    return jsonify(deps.manager.llama.status())


@bp.get("/api/models")
def api_models():
    settings = helpers.raw_settings()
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
