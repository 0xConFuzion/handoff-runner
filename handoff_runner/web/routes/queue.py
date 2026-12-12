"""Queue ordering, enable/disable, step mode, and model override routes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from handoff_runner import task_import
from handoff_runner.store import STEP_KEY_RE
from handoff_runner.web import deps, helpers

bp = Blueprint("queue", __name__)

MAX_MODEL_LENGTH = 200


def _json_object():
    """Return (data, error_response) for a JSON request body."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, helpers.error("Expected a JSON object.")
    return data, None


def _queue_entry(data: dict[str, object]):
    """Return (queue entry, error_response) for the request's filename."""
    filename = str(data.get("filename") or "")
    entry = deps.store.get_queue_entry(filename) if filename else None
    if entry is None:
        return None, helpers.error("Handoff not found in the queue.", 404)
    return entry, None


def _model_value(data: dict[str, object]) -> tuple[str | None, str | None]:
    """Return (model, error) for a queue model request."""
    value = data.get("model")
    if not isinstance(value, str):
        return None, "Model must be text."
    model = value.strip()
    if len(model) > MAX_MODEL_LENGTH:
        return None, f"Model names are limited to {MAX_MODEL_LENGTH} characters."
    return model, None


def _model_engine(data: dict[str, object]) -> tuple[str, str | None]:
    """Return (engine, error) for the engine a model override belongs to.

    An empty engine means "any engine" and is always accepted. A named engine
    must be a registered provider so a stale plugin id cannot be stored.
    """
    value = data.get("engine", "")
    if value is None:
        return "", None
    if not isinstance(value, str):
        return "", "Engine must be text."
    engine = value.strip()
    if not engine:
        return "", None
    if len(engine) > 64 or deps.registry.provider(engine) is None:
        return "", "Unknown engine."
    return engine, None


def _validate_step_key(step_key: str) -> tuple[str | None, str | None]:
    """Validate a step key and return (step_key, error)."""
    if not isinstance(step_key, str) or not STEP_KEY_RE.fullmatch(step_key):
        return None, "Step keys must be 16 lowercase hexadecimal characters."
    return step_key, None


@bp.patch("/api/queue/files/<path:filename>")
def api_queue_files_patch(filename):
    """Patch queue file with partial model, engine, mode, enabled and step_models."""
    data, problem = _json_object()
    if problem is not None:
        return problem

    entry = deps.store.get_queue_entry(filename)
    if entry is None:
        return helpers.error("Handoff not found in the queue.", 404)

    # Handle model override
    if "model" in data:
        model, error = _model_value(data)
        if error is not None:
            return helpers.error(error)
        engine, error = _model_engine(data)
        if error is not None:
            return helpers.error(error)
        deps.store.set_queue_model(filename, model or "", engine)

    # Handle step models
    if "step_models" in data:
        step_models = data.get("step_models", {})
        if not isinstance(step_models, dict):
            return helpers.error("Step models must be an object.")
        
        for step_key, value in step_models.items():
            # Validate each step key
            validated_step_key, error = _validate_step_key(step_key)
            if error is not None:
                return helpers.error(error)
            
            # Validate step model value
            if isinstance(value, dict):
                model = value.get("model", "")
                engine = value.get("engine", "")
            elif isinstance(value, str):
                model = value
                engine = ""
            else:
                return helpers.error("Step model must be a string or object with 'model' and 'engine' keys.")
            
            # Validate model name
            if not isinstance(model, str):
                return helpers.error("Step model name must be text.")
            model = model.strip()
            if len(model) > MAX_MODEL_LENGTH:
                return helpers.error(f"Model names are limited to {MAX_MODEL_LENGTH} characters.")
            
            # Validate engine 
            if not isinstance(engine, str):
                return helpers.error("Step engine must be text.")
            engine = engine.strip()
            if engine and (len(engine) > 64 or deps.registry.provider(engine) is None):
                return helpers.error("Unknown step engine.")
            
            deps.store.set_queue_step_model(filename, validated_step_key, model, engine)

    # Handle mode
    if "mode" in data:
        mode = data.get("mode")
        if mode not in ("single", "steps"):
            return helpers.error("Queue mode must be 'single' or 'steps'.")

        importer: str | None = None
        if data.get("importer") is not None:
            value = data.get("importer")
            if not isinstance(value, str) or deps.registry.importer(value) is None:
                return helpers.error("Unknown importer.")
            importer = value

        steps_mode: str | None = None
        if data.get("steps_mode") is not None:
            try:
                steps_mode = task_import.validate_mode(data.get("steps_mode"))
            except task_import.TaskImportError as exc:
                return helpers.error(str(exc), exc.status)

        deps.store.set_queue_mode(
            filename,
            mode,
            importer=importer,
            steps_mode=steps_mode,
        )

    # Handle enabled
    if "enabled" in data:
        deps.store.set_enabled(filename, bool(data.get("enabled")))

    # Return the updated queue files
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/order")
def api_queue_order():
    """Reimplement as thin wrapper over PATCH endpoint."""
    data = request.get_json(silent=True) or {}
    order = data.get("order")
    if not isinstance(order, list) or not all(isinstance(name, str) for name in order):
        return helpers.error("Expected an ordered list of filenames.")
    deps.store.set_order(order)
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/toggle")
def api_queue_toggle():
    """Reimplement as thin wrapper over PATCH endpoint."""
    data = request.get_json(silent=True) or {}
    filename = str(data.get("filename") or "")
    if not filename:
        return helpers.error("Missing filename.")
    deps.store.set_enabled(filename, bool(data.get("enabled")))
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/rescan")
def api_queue_rescan():
    """Reimplement as thin wrapper over PATCH endpoint."""
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/mode")
def api_queue_mode():
    """Reimplement as thin wrapper over PATCH endpoint."""
    data, problem = _json_object()
    if problem is not None:
        return problem
    entry, problem = _queue_entry(data)
    if problem is not None:
        return problem

    mode = data.get("mode")
    if mode not in ("single", "steps"):
        return helpers.error("Queue mode must be 'single' or 'steps'.")

    importer: str | None = None
    if data.get("importer") is not None:
        value = data.get("importer")
        if not isinstance(value, str) or deps.registry.importer(value) is None:
            return helpers.error("Unknown importer.")
        importer = value

    steps_mode: str | None = None
    if data.get("steps_mode") is not None:
        try:
            steps_mode = task_import.validate_mode(data.get("steps_mode"))
        except task_import.TaskImportError as exc:
            return helpers.error(str(exc), exc.status)

    deps.store.set_queue_mode(
        entry["filename"],
        mode,
        importer=importer,
        steps_mode=steps_mode,
    )
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/model")
def api_queue_model():
    """Reimplement as thin wrapper over PATCH endpoint."""
    data, problem = _json_object()
    if problem is not None:
        return problem
    entry, problem = _queue_entry(data)
    if problem is not None:
        return problem

    model, error = _model_value(data)
    if error is not None:
        return helpers.error(error)
    engine, error = _model_engine(data)
    if error is not None:
        return helpers.error(error)
    deps.store.set_queue_model(entry["filename"], model or "", engine)
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/step-model")
def api_queue_step_model():
    """Reimplement as thin wrapper over PATCH endpoint."""
    data, problem = _json_object()
    if problem is not None:
        return problem
    entry, problem = _queue_entry(data)
    if problem is not None:
        return problem

    step_key = data.get("step_key")
    if not isinstance(step_key, str) or not STEP_KEY_RE.fullmatch(step_key):
        return helpers.error(
            "Step keys must be 16 lowercase hexadecimal characters."
        )

    model, error = _model_value(data)
    if error is not None:
        return helpers.error(error)
    engine, error = _model_engine(data)
    if error is not None:
        return helpers.error(error)

    deps.store.set_queue_step_model(entry["filename"], step_key, model or "", engine)
    stored = deps.store.get_queue_entry(entry["filename"]) or {}
    return jsonify(
        {
            "files": helpers.queue_payload(),
            "steps": stored.get("step_models") or {},
        }
    )
