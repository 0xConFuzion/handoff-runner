"""Model discovery, Hugging Face search/download, and llama.cpp server routes."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request

from handoff_runner import config
from handoff_runner.engines import opencode, openai_api
from handoff_runner.engines.llamacpp import LlamaError, scan_models
from handoff_runner.integrations import huggingface
from handoff_runner.web import deps, helpers

bp = Blueprint("models", __name__)


@bp.get("/api/opencode/models")
def api_opencode_models():
    settings = helpers.raw_settings()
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
        return helpers.error(str(exc), 502)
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
    data = request.get_json(silent=True) or {}
    cfg = llama_config()
    if data.get("model_path"):
        cfg["model_path"] = str(data["model_path"])
    if not cfg["binary"] or not Path(cfg["binary"]).expanduser().is_file():
        return helpers.error("llama-server was not found. Set its path in Settings.")
    if not cfg["model_path"] or not Path(cfg["model_path"]).expanduser().is_file():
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


@bp.get("/api/huggingface/search")
def api_huggingface_search():
    try:
        data = huggingface.search_models(
            query=request.args.get("q", ""),
            sort=request.args.get("sort", "downloads"),
            skip=request.args.get("skip", "0"),
            limit=request.args.get("limit", "30"),
        )
    except huggingface.HuggingFaceError as exc:
        return helpers.error(str(exc), 502)
    return jsonify(data)


@bp.get("/api/huggingface/models/<path:repo_id>")
def api_huggingface_model(repo_id: str):
    try:
        return jsonify(huggingface.model_detail(repo_id))
    except huggingface.HuggingFaceError as exc:
        return helpers.error(str(exc), 502)


@bp.post("/api/models/download")
def api_models_download():
    data = request.get_json(silent=True) or {}
    repo_id = str(data.get("repo_id") or "").strip()
    filename = str(data.get("filename") or "").strip()
    if not repo_id or not filename:
        return helpers.error("Choose a Hugging Face model file to download.")
    models_dir = helpers.resolve_dir(
        helpers.raw_settings().get("models_dir") or str(config.MODELS_DIR)
    )
    try:
        status = deps.model_downloads.start(repo_id, filename, models_dir)
    except huggingface.HuggingFaceError as exc:
        return helpers.error(str(exc))
    return jsonify(status), 202


@bp.get("/api/models/download/status")
def api_models_download_status():
    return jsonify(deps.model_downloads.status())


@bp.post("/api/models/download/cancel")
def api_models_download_cancel():
    try:
        return jsonify(deps.model_downloads.cancel()), 202
    except huggingface.HuggingFaceError as exc:
        return helpers.error(str(exc), 409)
