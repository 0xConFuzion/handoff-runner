"""Discovery and lifecycle for built-in providers, workflows, and plugins."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

from handoff_runner import config

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
API_VERSION = 1


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


SECRET_FIELD_TYPES = {"secret", "secret_textarea"}


def is_secret_field(field: dict[str, Any]) -> bool:
    """Whether a config-schema field holds a value the API must mask."""
    return str(field.get("type") or "") in SECRET_FIELD_TYPES


class PluginRegistry:
    def __init__(self, plugins_dir: str | Path | None = None) -> None:
        self.plugins_dir = Path(plugins_dir or (config.BASE_DIR / "plugins"))
        self.providers: dict[str, Any] = {}
        self.workflows: dict[str, Any] = {}
        self.importers: dict[str, Any] = {}
        self.services: dict[str, Any] = {}
        self.model_sources: dict[str, Any] = {}
        self.tool_sources: dict[str, Any] = {}
        self.descriptors: list[dict[str, Any]] = []
        self.errors: list[dict[str, str]] = []
        self._manifests: dict[str, dict[str, Any]] = {}
        self.reload()

    def reload(self) -> None:
        self.providers = {}
        self.workflows = {}
        self.importers = {}
        self.services = {}
        self.model_sources = {}
        self.tool_sources = {}
        self.descriptors = []
        self.errors = []
        self._manifests = {}
        self._load_builtin_providers()
        self._load_plugins()

    # -- built-ins -------------------------------------------------------
    def _load_builtin_providers(self) -> None:
        from handoff_runner.providers.cli import CliProvider
        from handoff_runner.providers.local_api import LocalApiProvider
        from handoff_runner.providers.local_llama import LocalLlamaProvider
        from handoff_runner.providers.preview import PreviewProvider

        for provider in (PreviewProvider(), CliProvider(), LocalLlamaProvider(), LocalApiProvider()):
            self.providers[provider.id] = provider
            self.descriptors.append(
                {
                    "id": provider.id,
                    "name": provider.name,
                    "version": provider.version,
                    "kind": "provider",
                    "description": provider.description,
                    "builtin": True,
                    "bundled": True,
                    "enabled": True,
                    "healthy": True,
                    "error": "",
                    "config_schema": provider.config_schema,
                }
            )

    # -- plugin discovery ------------------------------------------------
    def _load_plugins(self) -> None:
        if not self.plugins_dir.is_dir():
            return
        seen: set[str] = set()
        for folder in sorted(self.plugins_dir.iterdir()):
            if not folder.is_dir() or folder.name.startswith("."):
                continue
            manifest_path = folder / "plugin.json"
            if not manifest_path.is_file():
                continue
            manifest: dict[str, Any] | None = None
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict):
                    raise ValueError("plugin.json must contain an object")
                plugin_id = str(manifest.get("id") or "")
                if not PLUGIN_ID_RE.match(plugin_id):
                    raise ValueError("invalid plugin id")
                if plugin_id in seen:
                    raise ValueError("duplicate plugin id")
                seen.add(plugin_id)
                if (
                    plugin_id in self.providers
                    or plugin_id in self.workflows
                    or plugin_id in self.importers
                    or plugin_id in self.services
                    or plugin_id in self.model_sources
                    or plugin_id in self.tool_sources
                ):
                    raise ValueError("plugin id collides with a built-in")
                if int(manifest.get("api_version") or 0) != API_VERSION:
                    raise ValueError(f"unsupported plugin api_version (expected {API_VERSION})")
                kind = str(manifest.get("kind") or "")
                if kind not in {
                    "provider",
                    "workflow",
                    "importer",
                    "service",
                    "model_source",
                    "tool_source",
                }:
                    raise ValueError(
                        "kind must be provider, workflow, importer, service, "
                        "model_source, or tool_source"
                    )
                entry_name = str(manifest.get("entry") or "plugin.py")
                entry = (folder / entry_name).resolve()
                try:
                    entry.relative_to(folder.resolve())
                except ValueError as exc:
                    raise ValueError("entry path escapes the plugin folder") from exc
                if not entry.is_file():
                    raise ValueError("entry file not found")
                module_name = "handoff_plugin_" + re.sub(r"[^a-z0-9_]", "_", plugin_id)
                spec = importlib.util.spec_from_file_location(module_name, entry)
                if spec is None or spec.loader is None:
                    raise ValueError("could not create an import spec")
                module = importlib.util.module_from_spec(spec)
                # Register before exec: dataclasses (and pickling) look the
                # owning module up in sys.modules while the class is created.
                sys.modules[module_name] = module
                try:
                    spec.loader.exec_module(module)
                except BaseException:
                    sys.modules.pop(module_name, None)
                    raise
                if kind == "importer":
                    instance = getattr(module, "IMPORTER", None)
                    if instance is None:
                        raise ValueError("plugin.py must export IMPORTER for an importer plugin")
                elif kind == "service":
                    instance = getattr(module, "SERVICE", None)
                    if instance is None:
                        raise ValueError("plugin.py must export SERVICE for a service plugin")
                elif kind == "model_source":
                    instance = getattr(module, "MODEL_SOURCE", None)
                    if instance is None:
                        raise ValueError("plugin.py must export MODEL_SOURCE for a model source plugin")
                elif kind == "tool_source":
                    instance = getattr(module, "TOOL_SOURCE", None)
                    if instance is None:
                        raise ValueError("plugin.py must export TOOL_SOURCE for a tool source plugin")
                else:
                    instance = getattr(module, "PROVIDER", None) or getattr(module, "WORKFLOW", None)
                    if instance is None:
                        raise ValueError("plugin.py must export PROVIDER or WORKFLOW")
                object_id = str(getattr(instance, "id", ""))
                if object_id != plugin_id:
                    raise ValueError(f"plugin object id “{object_id}” does not match manifest id “{plugin_id}”")
                config_schema = getattr(instance, "config_schema", []) or []
                if not isinstance(config_schema, list) or not all(
                    isinstance(field, dict) for field in config_schema
                ):
                    raise ValueError("config_schema must be a list of objects")
                descriptor = {
                    "id": plugin_id,
                    "name": str(manifest.get("name") or getattr(instance, "name", plugin_id)),
                    "version": str(manifest.get("version") or getattr(instance, "version", "")),
                    "kind": kind,
                    "description": str(manifest.get("description") or getattr(instance, "description", "")),
                    "builtin": False,
                    "bundled": plugin_id in {
                        "opencode",
                        "plan-then-code",
                        "markdown-tasks",
                        "huggingface",
                        "modelscope",
                        "mcp-context7",
                        "mcp-tavily",
                        "mcp-github",
                        "mcp-playwright",
                        "mcp-taskmanager",
                    },
                    "enabled": True,
                    "healthy": True,
                    "error": "",
                    "config_schema": config_schema,
                    "config_actions": list(getattr(instance, "config_actions", []) or []),
                    "hooks": list(getattr(instance, "hooks", []) or []),
                    "manifest": manifest,
                    "path": str(folder),
                }
                if kind == "provider":
                    self.providers[plugin_id] = instance
                elif kind == "workflow":
                    self.workflows[plugin_id] = instance
                elif kind == "service":
                    self.services[plugin_id] = instance
                elif kind == "model_source":
                    self.model_sources[plugin_id] = instance
                elif kind == "tool_source":
                    self.tool_sources[plugin_id] = instance
                else:
                    self.importers[plugin_id] = instance
                self._manifests[plugin_id] = manifest
                self.descriptors.append(descriptor)
            except Exception as exc:  # noqa: BLE001 - a bad plugin must not break the app
                safe_manifest = manifest if isinstance(manifest, dict) else {}
                plugin_id = str(safe_manifest.get("id") or folder.name)
                message = str(exc)
                self.errors.append({"id": plugin_id, "error": message})
                self.descriptors.append(
                    {
                        "id": plugin_id,
                        "name": str(safe_manifest.get("name") or plugin_id),
                        "version": str(safe_manifest.get("version") or ""),
                        "kind": str(safe_manifest.get("kind") or "unknown"),
                        "description": "",
                        "builtin": False,
                        "bundled": False,
                        "enabled": False,
                        "healthy": False,
                        "error": message,
                        "config_schema": [],
                    }
                )

    # -- lookup ----------------------------------------------------------
    def provider(self, provider_id: str) -> Any | None:
        return self.providers.get(provider_id)

    def workflow(self, workflow_id: str) -> Any | None:
        return self.workflows.get(workflow_id)

    def importer(self, importer_id: str) -> Any | None:
        return self.importers.get(importer_id)

    def service(self, service_id: str) -> Any | None:
        return self.services.get(service_id)

    def model_source(self, source_id: str) -> Any | None:
        return self.model_sources.get(source_id)

    def tool_source(self, source_id: str) -> Any | None:
        return self.tool_sources.get(source_id)

    def is_enabled(self, plugin_id: str, settings: dict[str, Any]) -> bool:
        if plugin_id in {"preview", "cli", "local", "api"}:
            return True
        # The runner derives this map from the saved settings, so it already
        # reflects every UI toggle (including the special plan_then_code key).
        states = settings.get("plugin_states")
        if isinstance(states, dict) and plugin_id in states:
            return bool(states[plugin_id])
        if plugin_id == "plan-then-code":
            return _truthy(settings.get("plan_then_code", "0"))
        key = f"plugin.{plugin_id}.enabled"
        if key in settings:
            return _truthy(settings[key])
        manifest = self._manifests.get(plugin_id) or {}
        return bool(manifest.get("enabled_by_default", False))

    def provider_enabled(self, provider_id: str, settings: dict[str, Any]) -> bool:
        return self.is_enabled(provider_id, settings)

    def enabled_workflows(self, settings: dict[str, Any]) -> list[Any]:
        workflows = []
        for workflow_id, workflow in self.workflows.items():
            if self.is_enabled(workflow_id, settings):
                workflows.append(workflow)
        workflows.sort(key=lambda item: int((self._manifests.get(item.id) or {}).get("order", 0)))
        return workflows

    def enabled_services(self, settings: dict[str, Any]) -> list[Any]:
        services = []
        for service_id, service in self.services.items():
            if self.is_enabled(service_id, settings):
                services.append(service)
        services.sort(key=lambda item: int((self._manifests.get(item.id) or {}).get("order", 0)))
        return services

    def enabled_tool_sources(
        self, settings: dict[str, Any]
    ) -> list[tuple[Any, dict[str, Any]]]:
        """Return ``(source, config)`` pairs for enabled tool-source plugins.

        ``settings`` is either the raw settings table or the runner's options
        dict. The runner carries a ``plugin_states`` map so a toggle saved in
        the UI is honoured without copying every ``plugin.*.enabled`` key into
        the options.
        """
        output: list[tuple[Any, dict[str, Any]]] = []
        for source_id, source in self.tool_sources.items():
            if self.is_enabled(source_id, settings):
                output.append((source, self.config_for(source_id, settings)))
        return output

    def close_tool_sources(self) -> None:
        """Stop MCP server children owned by tool-source plugins."""
        for source in list(self.tool_sources.values()):
            close = getattr(source, "close", None)
            if not callable(close):
                continue
            try:
                close()
            except Exception:  # noqa: BLE001 - shutdown must never fail
                pass

    # -- settings/config -------------------------------------------------
    def _namespace_key(self, plugin_id: str, key: str) -> str:
        if self._manifests.get(plugin_id, {}).get("builtin_config") or plugin_id == "opencode":
            return key
        return f"plugin.{plugin_id}.{key}"

    def setting_key(self, plugin_id: str, key: str) -> str:
        return self._namespace_key(plugin_id, key)

    def config_for(self, plugin_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        descriptor = next((item for item in self.descriptors if item["id"] == plugin_id), None)
        if not descriptor:
            return {}
        # Callers either pass the raw settings table (flat
        # ``plugin.<id>.<field>`` keys) or the runner's options dict, which
        # carries the same values in a nested ``plugin_config`` map.
        nested = settings.get("plugin_config")
        plugin_config = nested.get(plugin_id) if isinstance(nested, dict) else None
        if not isinstance(plugin_config, dict):
            plugin_config = {}
        config: dict[str, Any] = {}
        for field in descriptor.get("config_schema", []):
            key = str(field.get("key") or "")
            if not key:
                continue
            setting_key = self._namespace_key(plugin_id, key)
            value = settings.get(setting_key)
            if value is None:
                value = plugin_config.get(key)
            if value is None:
                value = field.get("default")
            config[key] = value if value is not None else ""
        return config

    def config_map(self, settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {item["id"]: self.config_for(item["id"], settings) for item in self.descriptors}

    def config_keys(self) -> set[str]:
        keys: set[str] = set()
        for descriptor in self.descriptors:
            plugin_id = descriptor["id"]
            if descriptor.get("builtin"):
                continue
            keys.add(f"plugin.{plugin_id}.enabled")
            for field in descriptor.get("config_schema", []):
                key = str(field.get("key") or "")
                if key:
                    keys.add(self._namespace_key(plugin_id, key))
        return keys

    def secret_keys(self) -> set[str]:
        keys: set[str] = set()
        for descriptor in self.descriptors:
            for field in descriptor.get("config_schema", []):
                if is_secret_field(field):
                    key = str(field.get("key") or "")
                    if key:
                        keys.add(self._namespace_key(descriptor["id"], key))
        return keys

    def descriptors_for(self, settings: dict[str, Any], kind: str | None = None) -> list[dict[str, Any]]:
        output = []
        for descriptor in self.descriptors:
            if kind and descriptor.get("kind") != kind:
                continue
            item = dict(descriptor)
            item["enabled"] = self.is_enabled(item["id"], settings) if not item.get("builtin") else True
            output.append(item)
        return output

    def workflow_config(self, workflow_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        return self.config_for(workflow_id, settings)
