"""Managed local llama.cpp provider."""
from __future__ import annotations

import time
from pathlib import Path

from handoff_runner.engines.llamacpp import LlamaCancelled, LlamaError
from handoff_runner.plugin_api import BaseProvider, ProviderContext, ProviderResult
from handoff_runner.providers.agent_runner import run_agent_loop
from handoff_runner.providers.chat_clients import LlamaChatClient


class LocalLlamaProvider(BaseProvider):
    id = "local"
    name = "Local llama.cpp"
    version = "1.0.0"
    description = "Run a managed llama.cpp server with a local GGUF model."
    model_key = "model_path"
    plan_model_key = "local_plan_model"
    config_schema = [
        {"key": "llama_binary", "label": "llama-server binary", "type": "path"},
        {"key": "model_path", "label": "Model file", "type": "path"},
        {"key": "local_plan_model", "label": "Plan model", "type": "path", "optional": True},
        {"key": "models_dir", "label": "Models folder", "type": "path"},
        {"key": "llama_port", "label": "Port", "type": "number"},
        {"key": "llama_ctx", "label": "Context", "type": "number"},
        {"key": "llama_gpu_layers", "label": "GPU layers", "type": "text"},
        {"key": "llama_threads", "label": "Threads", "type": "text", "optional": True},
        {"key": "llama_extra_args", "label": "Extra args", "type": "text", "optional": True},
        {"key": "local_system_prompt", "label": "System prompt", "type": "textarea"},
        {"key": "local_temperature", "label": "Temperature", "type": "number"},
        {"key": "local_max_tokens", "label": "Max tokens", "type": "number"},
    ]

    def validate(self, options: dict) -> None:
        binary = Path(str(options.get("llama_binary") or "")).expanduser()
        if not binary.is_file():
            raise ValueError(
                "llama-server was not found. Set its path in Settings or install llama.cpp first."
            )
        model = Path(str(options.get("model_path") or "")).expanduser()
        if not model.is_file():
            raise ValueError("Choose a valid GGUF model file in Settings.")
        plan_model = str(options.get("local_plan_model") or "").strip()
        if plan_model and not Path(plan_model).expanduser().is_file():
            raise ValueError(
                "The plan model was not found. Set a valid GGUF path or clear it."
            )

    def label(self, options: dict) -> str:
        model = Path(str(options.get("model_path") or "")).expanduser()
        ctx = options.get("llama_ctx") or "?"
        return f"llama.cpp · {model.name} · {ctx} ctx"

    def run(self, ctx: ProviderContext, *, system_prompt: str = "", capture=None, read_only: bool = False) -> ProviderResult:
        config = {
            "binary": str(ctx.options.get("llama_binary") or ""),
            "model_path": str(ctx.options.get("model_path") or ""),
            "port": int(ctx.options.get("llama_port") or 8090),
            "ctx": int(ctx.options.get("llama_ctx") or 0),
            "gpu_layers": str(ctx.options.get("llama_gpu_layers") or "auto"),
            "threads": str(ctx.options.get("llama_threads") or ""),
            "extra_args": str(ctx.options.get("llama_extra_args") or ""),
        }
        ctx.log("Loading local model if needed…", "system")
        before = ctx.llama.status()
        started = time.monotonic()
        try:
            ctx.llama.ensure_running(config, ctx.stop_event)
        except LlamaCancelled:
            ctx.llama.stop()
            return ProviderResult("cancelled", None, "Stopped while loading the model")
        except LlamaError as exc:
            ctx.log(str(exc), "error")
            return ProviderResult("failed", None, str(exc))
        elapsed = time.monotonic() - started
        after = ctx.llama.status()
        reloaded = (
            before.get("pid") != after.get("pid")
            or before.get("model") != after.get("model")
        )
        if reloaded:
            ctx.log(f"Model loaded in {elapsed:.1f}s", "system")
        if ctx.stop_event.is_set():
            return ProviderResult("cancelled", None, "Stopped by user")
        ctx.log("Model ready — sending handoff.", "system")
        client = LlamaChatClient(
            ctx.llama,
            temperature=float(ctx.options.get("local_temperature") or 0.3),
            max_tokens=int(ctx.options.get("local_max_tokens") or 0),
        )
        return run_agent_loop(
            ctx,
            client,
            system_prompt=system_prompt
            or str(ctx.options.get("local_system_prompt") or ""),
            capture=capture,
            read_only=read_only or ctx.read_only,
        )
