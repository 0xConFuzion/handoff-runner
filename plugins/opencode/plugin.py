"""Bundled OpenCode provider plugin."""
from __future__ import annotations

from handoff_runner import binary_policy
from handoff_runner.engines import opencode
from handoff_runner.plugin_api import BaseProvider, ProviderContext, ProviderResult


def _untrusted_roots(options: dict):
    """App-controlled folders the CLI must not live in, from run options."""
    return binary_policy.app_untrusted_roots(
        workdir=str(options.get("workdir") or ""),
        handoff_dir=str(options.get("handoff_dir") or ""),
    )


class OpenCodeProvider(BaseProvider):
    id = "opencode"
    name = "OpenCode Go"
    version = "1.0.0"
    description = "OpenCode CLI with opencode-go subscription models."
    model_key = "opencode_model"
    plan_model_key = "opencode_plan_model"
    config_schema = [
        {"key": "opencode_binary", "label": "opencode binary", "type": "text", "placeholder": "opencode"},
        {"key": "opencode_model", "label": "Go model", "type": "text", "options_source": "opencode_models"},
        {"key": "opencode_plan_model", "label": "Plan model", "type": "text", "optional": True, "options_source": "opencode_models"},
        {"key": "opencode_agent", "label": "Agent", "type": "text", "optional": True},
        {"key": "opencode_plan_agent", "label": "Plan agent", "type": "text", "optional": True},
        {"key": "opencode_auto", "label": "Auto-approve tool actions", "type": "switch"},
        {"key": "opencode_attach_file", "label": "Attach file instead of inlining", "type": "switch"},
    ]

    def validate(self, options: dict) -> None:
        binary = opencode.find_binary(str(options.get("opencode_binary") or ""))
        if not binary:
            raise ValueError(
                "OpenCode CLI was not found. Install it or update the binary path in Settings."
            )

    def label(self, options: dict) -> str:
        model = str(options.get("opencode_model") or "").strip() or "default model"
        label = f"OpenCode · {model}"
        if options.get("opencode_attach_file"):
            label += " · attached file"
        if options.get("_plan_pass"):
            label += " · plan"
        return label

    def status(self, options: dict) -> dict | None:
        binary = opencode.find_binary(str(options.get("opencode_binary") or ""))
        auth = opencode.auth_lines(binary) if binary else []
        return {
            "binary": binary or "",
            "auth": auth,
            "ok": bool(binary),
            "message": "Signed in · " + " · ".join(auth) if auth else (
                "No OpenCode credentials found. Run “opencode auth login”." if binary else "opencode binary not found."
            ),
        }

    def field_options(self, field: str, options: dict) -> list[dict]:
        if field != "opencode_model":
            return []
        binary = opencode.find_binary(str(options.get("opencode_binary") or ""))
        try:
            data = opencode.list_models(binary, provider="opencode-go")
            return [{"value": model.get("id"), "label": model.get("name") or model.get("id")} for model in data.get("models", [])]
        except Exception:
            return []

    def run(self, ctx: ProviderContext, *, system_prompt: str = "", capture=None, read_only: bool = False) -> ProviderResult:
        try:
            content = ctx.read_handoff()
            command = opencode.build_command(
                binary=str(ctx.options.get("opencode_binary") or ""),
                content=content,
                filename=ctx.item["filename"],
                model=str(ctx.options.get("opencode_model") or ""),
                agent=str(ctx.options.get("opencode_agent") or ""),
                auto=bool(ctx.options.get("opencode_auto", True)),
                attach_file=bool(ctx.options.get("opencode_attach_file", False)),
                file_path=str(ctx.path),
                untrusted=_untrusted_roots(ctx.options),
            )
        except (opencode.OpenCodeError, OSError) as exc:
            ctx.log(str(exc), "error")
            return ProviderResult("failed", None, str(exc))
        status, code, note = ctx.run_process(command, engine="opencode", capture=capture, read_only=read_only)
        return ProviderResult(status, code, note)


PROVIDER = OpenCodeProvider()
