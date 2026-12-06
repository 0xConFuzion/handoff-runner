"""Safe preview provider: stream the handoff file without executing it."""
from __future__ import annotations

from handoff_runner.plugin_api import BaseProvider, ProviderContext, ProviderResult


class PreviewProvider(BaseProvider):
    id = "preview"
    name = "Preview (cat)"
    version = "1.0.0"
    description = "Print the handoff file exactly as-is. No model or command is run."
    config_schema = []

    def label(self, options: dict) -> str:
        return "Preview · cat"

    def run(self, ctx: ProviderContext, *, system_prompt: str = "", capture=None, read_only: bool = False) -> ProviderResult:
        try:
            content = ctx.read_handoff()
        except OSError as exc:
            ctx.log(f"Could not read handoff: {exc}", "error")
            return ProviderResult("failed", None, f"Could not read handoff: {exc}")
        for line in content.splitlines():
            if capture is not None:
                capture.append(line + "\n")
            ctx.log(line)
        return ProviderResult("success", 0)
