"""Existing OpenAI-compatible local API provider."""
from __future__ import annotations

from handoff_runner.engines import openai_api
from handoff_runner.plugin_api import BaseProvider, ProviderContext, ProviderResult
from handoff_runner.providers.agent_runner import run_agent_loop
from handoff_runner.providers.chat_clients import OpenAIChatClient


class LocalApiProvider(BaseProvider):
    id = "api"
    name = "Local API"
    version = "1.0.0"
    description = "Use an existing OpenAI-compatible server such as LM Studio, Ollama, or vLLM."
    model_key = "api_model"
    plan_model_key = "api_plan_model"
    config_schema = [
        {"key": "api_base_url", "label": "Base URL", "type": "text"},
        {"key": "api_model", "label": "Model", "type": "text"},
        {"key": "api_plan_model", "label": "Plan model", "type": "text", "optional": True},
        {"key": "api_key", "label": "API key", "type": "secret", "optional": True},
        {"key": "api_system_prompt", "label": "System prompt", "type": "textarea"},
        {"key": "api_temperature", "label": "Temperature", "type": "number"},
        {"key": "api_max_tokens", "label": "Max tokens", "type": "number"},
    ]

    def validate(self, options: dict) -> None:
        openai_api.normalize_base_url(str(options.get("api_base_url") or ""))
        if not str(options.get("api_model") or "").strip():
            raise ValueError("Choose a model for the Local API engine.")

    def label(self, options: dict) -> str:
        return f"Local API · {options.get('api_model') or 'model'}"

    def run(self, ctx: ProviderContext, *, system_prompt: str = "", capture=None, read_only: bool = False) -> ProviderResult:
        client = OpenAIChatClient(
            str(ctx.options.get("api_base_url") or ""),
            str(ctx.options.get("api_model") or ""),
            api_key=str(ctx.options.get("api_key") or ""),
            temperature=float(ctx.options.get("api_temperature") or 0.3),
            max_tokens=int(ctx.options.get("api_max_tokens") or 0),
        )
        ctx.log("Sending handoff to the local API…", "system")
        return run_agent_loop(
            ctx,
            client,
            system_prompt=system_prompt
            or str(ctx.options.get("api_system_prompt") or ""),
            capture=capture,
            read_only=read_only or ctx.read_only,
        )
