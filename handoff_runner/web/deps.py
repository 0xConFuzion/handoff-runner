"""Import-time singletons shared by the web route modules.

``app.py`` calls :func:`initialize` every time it is imported.  The test
harness pops ``sys.modules["app"]`` to re-run import-time code with patched
``config`` paths, so the singletons must be refreshed here while the route
modules keep referring to this module (``deps.store``, ``deps.manager`` …)
instead of caching the values themselves.
"""
from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Any

from handoff_runner import backup, config, model_profiles
from handoff_runner.integrations import repo_import
from handoff_runner.integrations.model_downloads import (
    ModelDownloadManager,
    migrate_model_storage,
    rewrite_stored_path,
)
from handoff_runner.performance.collector import PerfCollector, perf_enabled
from handoff_runner.plugin_api import ServiceContext
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.runner import RunManager, select_retry_items
from handoff_runner.store import Store
from handoff_runner.web.auth import ControlChannel

store: Store
registry: PluginRegistry
manager: RunManager
control: ControlChannel
model_downloads: ModelDownloadManager
performance: PerfCollector | None = None
installer_lock: threading.Lock
installer_state: dict[str, Any]
installer_cancel: threading.Event
# Bumped by every install start (under installer_lock); the worker of an
# older generation must not publish state or finalize installation files.
installer_generation: int
workspace_lock: threading.Lock
workspace_state: dict[str, Any]
workspace_cancel: threading.Event
workspace_generation: int
services: list[Any] = []
_service_lock = threading.RLock()
_perf_lock = threading.Lock()


def _service_log(text: str) -> None:
    print(f"[service] {text}", flush=True)


def _service_retry_failed(run_id: int, item_ids: list[int], whole: bool = False) -> Any:
    """Shared retry path for service plugins (the web layer owns run options)."""
    from handoff_runner.web import helpers

    run = store.get_run(run_id, include_logs=False)
    if run is None:
        raise RuntimeError(f"Run {run_id} not found.")
    filenames, only_steps = select_retry_items(run, item_ids, whole)
    if not filenames:
        raise RuntimeError("No failed items to retry.")
    return manager.start(
        filenames,
        helpers.run_options(),
        only_steps=only_steps or None,
    )


def _service_context(service_id: str, settings: dict[str, Any]) -> ServiceContext:
    return ServiceContext(
        store=store,
        manager=manager,
        config=registry.config_for(service_id, settings),
        data_dir=config.DATA_DIR,
        log=_service_log,
        retry_failed=_service_retry_failed,
        current_config=lambda: registry.config_for(service_id, store.get_settings()),
    )


def apply_performance_state() -> None:
    """Start or stop the sampler to match the saved opt-in toggle.

    Nothing is created while tracking is off: the collector (and therefore
    ``perf.db``) only exists after the operator enables it.
    """
    global performance
    settings = store.get_settings()
    with _perf_lock:
        if perf_enabled(settings):
            if performance is None:
                performance = PerfCollector(
                    db_path=config.DATA_DIR / "perf.db",
                    app_store=store,
                    manager=manager,
                    settings_getter=lambda: store.get_settings(),
                    log=_service_log,
                )
            try:
                performance.start()
            except Exception:  # noqa: BLE001 - never block settings save
                traceback.print_exc()
                performance = None
        elif performance is not None:
            try:
                performance.stop()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            performance = None


def stop_performance() -> None:
    """Stop the sampler (shutdown and app re-import both call this)."""
    global performance
    with _perf_lock:
        collector, performance = performance, None
    if collector is not None:
        try:
            collector.stop()
        except Exception:  # noqa: BLE001
            traceback.print_exc()


def start_services() -> None:
    """Start enabled service plugins that are not running yet."""
    with _service_lock:
        settings = store.get_settings()
        running = {service.id for service in services}
        for service in registry.enabled_services(settings):
            if service.id in running:
                continue
            try:
                service.start(_service_context(service.id, settings))
                services.append(service)
            except Exception:  # noqa: BLE001 - a service must never break the app
                traceback.print_exc()


def stop_services() -> None:
    """Stop every running service. Safe to call repeatedly."""
    with _service_lock:
        for service in list(services):
            try:
                service.stop()
            except Exception:  # noqa: BLE001 - shutdown must keep going
                traceback.print_exc()
        services.clear()


def apply_service_state() -> None:
    """Reconcile running services with the saved enabled toggles."""
    with _service_lock:
        settings = store.get_settings()
        enabled = {service.id for service in registry.enabled_services(settings)}
        for service in list(services):
            if service.id not in enabled:
                try:
                    service.stop()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                services.remove(service)
        start_services()


def reload_plugins() -> PluginRegistry:
    """Reload manifests without leaving old service threads behind."""
    stop_services()
    registry.reload()
    start_services()
    return registry


def shutdown() -> None:
    stop_services()
    stop_performance()
    registry.close_tool_sources()
    manager.shutdown()


def _migrate_model_storage() -> None:
    """Rename legacy model folders and rewrite a stored model path."""
    settings = store.get_settings()
    models_dir = Path(str(settings.get("models_dir") or config.MODELS_DIR)).expanduser()
    if not models_dir.is_absolute():
        models_dir = config.BASE_DIR / models_dir
    renamed = migrate_model_storage(models_dir.resolve())
    if not renamed:
        return
    model_path = str(settings.get("model_path") or "")
    updated = rewrite_stored_path(model_path, renamed, config.BASE_DIR)
    if updated != model_path:
        store.set_settings({"model_path": updated})


def initialize() -> None:
    """Create the process-wide singletons for the current app import."""
    global store, registry, manager, model_downloads, services
    global installer_lock, installer_state, installer_cancel, installer_generation
    global workspace_lock, workspace_state, workspace_cancel, workspace_generation
    global control

    # A re-import (the test harness does this) must not leave old service
    # threads running against the previous singletons.
    stop_services()
    stop_performance()
    services = []

    # A fresh one-time bootstrap token per app import: each process start
    # prints a new first-run URL, and old sessions from another process are
    # meaningless anyway (in-memory, process-local).
    control = ControlChannel()

    store = Store(config.DB_PATH)
    store.ensure_settings(config.default_settings())
    store.migrate_settings(config.migrate_settings)
    store.enforce_history_retention()
    try:
        backup.prune_backups_from_settings(config.BACKUPS_DIR, store.get_settings())
    except Exception:  # noqa: BLE001 - startup must survive a bad backup folder
        pass
    try:
        repo_import.prune_temp_backups()
    except Exception:  # noqa: BLE001 - startup must survive a bad temp folder
        pass
    registry = PluginRegistry()
    try:
        model_profiles.apply_active_profile(store, registry)
    except Exception:  # noqa: BLE001 - a bad profile file must not block startup
        pass
    manager = RunManager(store, registry)
    model_downloads = ModelDownloadManager(manager.publish)
    _migrate_model_storage()
    start_services()
    apply_performance_state()

    installer_lock = threading.Lock()
    installer_generation = 0
    installer_state = {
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

    workspace_lock = threading.Lock()
    workspace_generation = 0
    workspace_state = {
        "state": "idle",
        "url": "",
        "repo": "",
        "target": "",
        "branch": "",
        "message": "",
        "percent": None,
        "error": "",
        "backup": None,
        "started_at": None,
        "finished_at": None,
        "updated_at": None,
    }
    workspace_cancel = threading.Event()
