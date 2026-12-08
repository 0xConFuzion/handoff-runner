"""Small helpers shared by built-in providers."""
from __future__ import annotations

import re
import shlex
import time
from pathlib import Path
from typing import Callable


COMMAND_PATTERN = re.compile(r"\{(file|filename|content|dir|workdir|model)\}")


def build_command(
    template: str, file_path: Path, workdir: Path, model: str = ""
) -> str:
    """Substitute shell-safe placeholders in a custom command template."""
    content = file_path.read_text(encoding="utf-8", errors="replace")
    mapping = {
        "file": str(file_path),
        "filename": file_path.name,
        "content": content,
        "dir": str(file_path.parent),
        "workdir": str(workdir),
        "model": model,
    }
    return COMMAND_PATTERN.sub(lambda match: shlex.quote(mapping[match.group(1)]), template)


class LineEmitter:
    """Turn streamed chunks into terminal lines while capturing the full text."""

    def __init__(
        self,
        log: Callable[[str, str], None],
        capture: list[str] | None,
        *,
        on_partial: Callable[[str], None] | None = None,
        partial_interval: float = 0.1,
    ) -> None:
        self.log = log
        self.capture = capture
        self.on_partial = on_partial
        self.partial_interval = float(partial_interval)
        self.buffer = ""
        self._last_partial = 0.0

    def feed(self, chunk: str) -> None:
        if self.capture is not None:
            self.capture.append(chunk)
        self.buffer += chunk
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            self.log(line)
            self._last_partial = 0.0
        if not self.buffer:
            return
        if self.on_partial is None:
            if len(self.buffer) > 240:
                self.log(self.buffer)
                self.buffer = ""
            return
        now = time.monotonic()
        if now - self._last_partial >= self.partial_interval:
            self._last_partial = now
            self.on_partial(self.buffer)

    def finish(self) -> None:
        if self.buffer:
            self.log(self.buffer)
            self.buffer = ""
