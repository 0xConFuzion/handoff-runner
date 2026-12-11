"""Backup inventory, deletion, restore, and retention routes."""
from __future__ import annotations

import logging
import traceback
from pathlib import Path

from flask import Blueprint, jsonify, request

from handoff_runner import backup, config
from handoff_runner.runner import RunnerConflict
from handoff_runner.web import deps, helpers

bp = Blueprint("backups", __name__)


def _root() -> Path:
    return Path(config.BACKUPS_DIR).expanduser().resolve()


def _policy() -> dict:
    settings = helpers.raw_settings()
    try:
        max_backups = int(settings.get("max_backups") or 0)
    except (TypeError, ValueError):
        max_backups = 0
    try:
        max_days = int(settings.get("backup_retention_days") or 0)
    except (TypeError, ValueError):
        max_days = 0
    return {
        "mode": str(settings.get("backup_retention_mode") or "keep_all"),
        "max_backups": max_backups,
        "max_days": max_days,
    }


def _payload() -> dict:
    root = _root()
    runs = backup.list_backup_runs(root)
    snapshots = [snap for run in runs for snap in run["snapshots"]]
    return {
        "root": str(root),
        "policy": _policy(),
        "totals": {
            "runs": len(runs),
            "snapshots": len(snapshots),
            "bytes": sum(snap.get("bytes", 0) for snap in snapshots),
            "files": sum(snap.get("files", 0) for snap in snapshots),
        },
        "runs": runs,
    }


def _group(run: str) -> dict:
    root = _root()
    raw = str(run or "")
    parts = Path(raw).parts
    loose_root = raw in {".", "./"}
    if (
        not raw
        or Path(raw).is_absolute()
        or (not loose_root and any(part in {"", ".."} for part in parts))
    ):
        raise backup.BackupError("Invalid backup run path.")
    candidate = root if loose_root else (root / raw).resolve()
    if not candidate.is_relative_to(root):
        raise backup.BackupError("Backup run is outside the backup root.")
    if candidate == root and not loose_root:
        raise backup.BackupError("The backup root cannot be changed.")

    for group in backup.list_backup_runs(root):
        try:
            group_path = Path(group["path"]).resolve()
        except (OSError, RuntimeError):
            continue
        if group_path == candidate:
            return group
    raise backup.BackupError("Unknown backup run.")


def _snapshots_in(group: dict, names: list[str] | None) -> list[dict]:
    available = {snap["name"]: snap for snap in group["snapshots"]}
    by_relative = {snap["relative"]: snap for snap in group["snapshots"]}
    if names is None:
        return list(group["snapshots"])
    selected: list[dict] = []
    seen: set[str] = set()
    for name in names:
        if not isinstance(name, str):
            raise backup.BackupError("Snapshot names must be text.")
        snapshot = available.get(name) or by_relative.get(name)
        if snapshot is None:
            raise backup.BackupError(f"Unknown snapshot: {name}")
        if snapshot["path"] in seen:
            continue
        seen.add(snapshot["path"])
        selected.append(snapshot)
    return selected


def _active_protect() -> tuple[Path, ...]:
    if not deps.manager.is_running:
        return ()
    snapshot = deps.manager.snapshot()
    run = snapshot.get("run") or {}
    protected: list[Path] = []
    for info in run.get("backups") or []:
        path = str(info.get("path") or "")
        if path:
            protected.append(Path(path).parent)
    return tuple(protected)


@bp.get("/api/backups")
def api_backups():
    return jsonify(_payload())


@bp.delete("/api/backups/<path:run>")
def api_backups_delete(run: str):
    data = request.get_json(silent=True)
    names = None
    if data is not None:
        if not isinstance(data, dict):
            return helpers.error("Expected a JSON object.")
        if "snapshots" in data:
            if not isinstance(data["snapshots"], list):
                return helpers.error("snapshots must be a list.")
            names = data["snapshots"]

    try:
        group = _group(run)
        if names is None and group.get("loose"):
            raise backup.BackupError("The backup root cannot be deleted.")
        selected = _snapshots_in(group, names)
        deleted: list[str] = []
        total_bytes = 0
        for snapshot in selected:
            if backup.delete_backup(snapshot["path"], backups_dir=_root()):
                deleted.append(snapshot["relative"])
                total_bytes += int(snapshot.get("bytes", 0) or 0)
        run_removed = not group.get("loose") and not Path(group["path"]).exists()
        return jsonify(
            {
                "deleted": deleted,
                "bytes": total_bytes,
                "run_removed": run_removed,
                "backups": _payload(),
            }
        )
    except backup.BackupError as exc:
        logging.error("Backup error: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("Could not create backup.")


@bp.post("/api/backups/prune")
def api_backups_prune():
    try:
        report = backup.prune_backups_from_settings(
            _root(), helpers.raw_settings(), protect=_active_protect()
        )
    except backup.BackupError as exc:
        logging.error("Backup error: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("Could not prune backups.")
    return jsonify({"prune": report, "backups": _payload()})


@bp.post("/api/backups/<path:run>/restore")
def api_backups_restore(run: str):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return helpers.error("Expected a JSON object.")
    if data.get("confirm") is not True:
        return helpers.error("Restore requires explicit confirmation.")

    # The restore holds the shared workdir operation gate for the whole
    # archive-create-and-extract sequence, and rechecks is_running *under*
    # the gate, so a run that started after any earlier check can no longer
    # modify the workdir mid-extraction.  Run starts hold the same gate, so
    # the two can never overlap.
    try:
        with deps.manager.restore_gate():
            group = _group(run)
            selected = _snapshots_in(group, [data.get("snapshot")])
            if not selected:
                return helpers.error("Choose a snapshot to restore.")
            snapshot = selected[0]
            workdir = Path(helpers.raw_settings()["workdir"]).expanduser().resolve()
            if not workdir.is_dir():
                return helpers.error(f"Working directory does not exist: {workdir}")
            stamp = backup.timestamp_slug()
            pre_restore = backup.create_backup(
                workdir,
                _root(),
                timestamp=stamp,
                label=f"restore-{stamp}/pre-restore",
                exclude_paths=(config.DATA_DIR, config.MODELS_DIR),
            )
            restored = backup.restore_backup(
                snapshot["path"], workdir, backups_dir=_root()
            )
    except RunnerConflict as exc:
        logging.error("Runner conflict: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("A run is in progress. Stop it before restoring.", 409)
    except backup.BackupError as exc:
        logging.error("Backup error: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("Could not restore backup.")

    return jsonify(
        {
            "restored": restored,
            "pre_restore": pre_restore,
            "backups": _payload(),
        }
    )
