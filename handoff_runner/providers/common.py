"""Small helpers shared by built-in providers."""
from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any, Callable


COMMAND_PATTERN = re.compile(r"\{(file|filename|content|dir|workdir)\}")


def build_command(template: str, file_path: Path, workdir: Path) -> str:
    """Substitute shell-safe placeholders in a custom command template."""
    content = file_path.read_text(encoding="utf-8", errors="replace")
    mapping = {
        "file": str(file_path),
        "filename": file_path.name,
        "content": content,
        "dir": str(file_path.parent),
        "workdir": str(workdir),
    }
    return COMMAND_PATTERN.sub(lambda match: shlex.quote(mapping[match.group(1)]), template)


class LineEmitter:
    """Turn streamed chunks into terminal lines while capturing the full text."""

    def __init__(self, log: Callable[[str, str], None], capture: list[str] | None) -> None:
        self.log = log
        self.capture = capture
        self.buffer = ""

    def feed(self, chunk: str) -> None:
        if self.capture is not None:
            self.capture.append(chunk)
        self.buffer += chunk
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            self.log(line)
        if len(self.buffer) > 240:
            self.log(self.buffer)
            self.buffer = ""

    def finish(self) -> None:
        if self.buffer:
            self.log(self.buffer)
            self.buffer = ""
