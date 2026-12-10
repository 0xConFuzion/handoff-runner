"""Custom shell-command provider."""
from __future__ import annotations

from handoff_runner.plugin_api import BaseProvider, ProviderContext, ProviderResult
from handoff_runner.providers.common import build_command


class CliProvider(BaseProvider):
    id = "cli"
    name = "Custom CLI"
    version = "1.0.0"
    description = "Run any shell command template with shell-quoted handoff placeholders."
    model_key = "cli_model"
    plan_model_key = "cli_plan_model"
    config_schema = [
        {
            "key": "command_template",
            "label": "Command template",
            "type": "textarea",
            "placeholders": [
                "{file}",
                "{filename}",
                "{content}",
                "{dir}",
                "{workdir}",
                "{model}",
            ],
        },
        {
            "key": "cli_model",
            "label": "Model (optional)",
            "type": "text",
        },
        {
            "key": "cli_plan_model",
            "label": "Plan model (optional)",
            "type": "text",
        },
    ]

    def validate(self, options: dict) -> None:
        if not str(options.get("command_template") or "").strip():
            raise ValueError("The runner command is empty. Add one in Settings.")

    def label(self, options: dict) -> str:
        return str(options.get("command_template") or "Custom CLI")

    def run(self, ctx: ProviderContext, *, system_prompt: str = "", capture=None, read_only: bool = False) -> ProviderResult:
        try:
            command = build_command(
                str(ctx.options.get("command_template") or ""),
                ctx.path,
                ctx.workdir,
                str(ctx.options.get("cli_model") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            ctx.log(f"Could not prepare command: {exc}", "error")
            return ProviderResult("failed", None, f"Could not prepare command: {exc}")
        status, code, note = ctx.run_process(command, engine="cli", capture=capture, read_only=read_only)
        return ProviderResult(status, code, note)
