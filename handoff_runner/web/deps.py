"""Import-time singletons shared by the web route modules.

``app.py`` calls :func:`initialize` every time it is imported.  The test
harness pops ``sys.modules["app"]`` to re-run import-time code with patched
``config`` paths, so the singletons must be refreshed here while the route
modules keep referring to this module (``deps.store``, ``deps.manager`` …)
instead of caching the values themselves.
"""
from __future__ import annotations

import threading
from typing import Any

from handoff_runner import backup, config
from handoff_runner.integrations import huggingface
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.runner import RunManager
from handoff_runner.store import Store

store: Store
registry: PluginRegistry
manager: RunManager
model_downloads: huggingface.ModelDownloadManager
installer_lock: threading.Lock
installer_state: dict[str, Any]
installer_cancel: threading.Event


def initialize() -> None:
    """Create the process-wide singletons for the current app import."""
    global store, registry, manager, model_downloads
    global installer_lock, installer_state, installer_cancel

    store = Store(config.DB_PATH)
    store.ensure_settings(config.default_settings())
    store.migrate_settings(config.migrate_settings)
    store.enforce_history_retention()
    try:
        backup.prune_backups_from_settings(config.BACKUPS_DIR, store.get_settings())
    except Exception:  # noqa: BLE001 - startup must survive a bad backup folder
        pass
    registry = PluginRegistry()
    manager = RunManager(store, registry)
    model_downloads = huggingface.ModelDownloadManager(manager.publish)

    installer_lock = threading.Lock()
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
