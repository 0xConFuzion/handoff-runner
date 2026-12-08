"""Handoff file create, update, delete, and preview routes."""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from handoff_runner import sandbox, task_import
from handoff_runner.file_names import sanitize_filename, write_text_unique
from handoff_runner.web import deps, helpers

bp = Blueprint("files", __name__)


@bp.post("/api/files")
def api_create_file():
    data = request.get_json(silent=True) or {}
    filename = sanitize_filename(str(data.get("filename") or "handoff.md"))
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return helpers.error("The handoff content is empty.")
    if len(content.encode("utf-8")) > 5 * 1024 * 1024:
        return helpers.error("Handoffs are limited to 5 MB.")

    directory = helpers.resolve_dir(helpers.raw_settings()["handoff_dir"])
    try:
        path = write_text_unique(directory, filename, content)
    except (OSError, RuntimeError) as exc:
        return helpers.error(f"Could not save the file: {exc}")

    return jsonify(
        {
            "filename": path.name,
            "files": helpers.queue_payload(),
        }
    )


@bp.put("/api/files/<path:filename>")
def api_update_file(filename: str):
    data = request.get_json(silent=True) or {}
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return helpers.error("The handoff content is empty.")
    if len(content.encode("utf-8")) > 5 * 1024 * 1024:
        return helpers.error("Handoffs are limited to 5 MB.")

    directory = helpers.resolve_dir(helpers.raw_settings()["handoff_dir"])
    try:
        path = sandbox.ensure_inside(
            sandbox.safe_join(directory, filename),
            directory,
            label="Handoff",
        )
    except sandbox.AccessError:
        return helpers.error("Invalid filename.")
    if not path.is_file():
        return helpers.error("File not found.", 404)
    try:
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        return helpers.error(f"Could not save the file: {exc}")

    return jsonify({"filename": path.name, "files": helpers.queue_payload()})


@bp.delete("/api/files/<path:filename>")
def api_delete_file(filename: str):
    directory = helpers.resolve_dir(helpers.raw_settings()["handoff_dir"])
    try:
        path = sandbox.safe_join(directory, filename)
    except sandbox.AccessError:
        return helpers.error("Invalid filename.")
    if path.is_symlink() or (path.exists() and path.is_file()):
        try:
            path.unlink()
        except OSError as exc:
            return helpers.error(f"Could not delete the file: {exc}")
    return jsonify({"files": helpers.queue_payload()})


@bp.get("/api/files/<path:filename>/content")
def api_file_content(filename: str):
    directory = helpers.resolve_dir(helpers.raw_settings()["handoff_dir"])
    try:
        path = sandbox.ensure_inside(
            sandbox.safe_join(directory, filename),
            directory,
            label="Handoff",
        )
    except sandbox.AccessError:
        return helpers.error("Invalid filename.")
    if not path.is_file():
        return helpers.error("File not found.", 404)
    try:
        if path.stat().st_size > 5 * 1024 * 1024:
            return helpers.error("File is too large to preview.")
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return helpers.error(f"Could not read the file: {exc}")
    return jsonify({"filename": filename, "content": content})


@bp.get("/api/files/<path:filename>/steps")
def api_file_steps(filename: str):
    """Preview the sub-steps of one handoff file. Read-only: nothing is written."""
    directory = helpers.resolve_dir(helpers.raw_settings()["handoff_dir"])
    try:
        path = sandbox.ensure_inside(
            sandbox.safe_join(directory, filename),
            directory,
            label="Handoff",
        )
    except sandbox.AccessError:
        return helpers.error("Invalid filename.")
    if not path.is_file():
        return helpers.error("File not found.", 404)
    try:
        if path.stat().st_size > task_import.MAX_SOURCE_BYTES:
            return helpers.error("File is too large to preview.")
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return helpers.error(f"Could not read the file: {exc}")
    importer = deps.registry.importer("markdown-tasks")
    if importer is None:
        return helpers.error("The Markdown Tasks importer is not available.", 409)
    config = deps.registry.config_for("markdown-tasks", helpers.raw_settings())
    try:
        mode = task_import.validate_mode(request.args.get("mode"))
        source = task_import.source_from_text(text, path.name)
        result = task_import.preview(importer, config, source, mode=mode)
    except task_import.TaskImportError as exc:
        return helpers.error(str(exc), exc.status)
    except Exception:  # noqa: BLE001 - return JSON instead of Flask's HTML 500
        current_app.logger.exception("Step preview failed")
        return helpers.error("The step preview failed. Check the server log.", 500)
    result["filename"] = path.name
    return jsonify(result)
