"""Helpers for running handoffs through the OpenCode CLI and its models."""
from __future__ import annotations

import shlex
import shutil
import subprocess
import time
from pathlib import Path

from handoff_runner import binary_policy
from handoff_runner.envpolicy import allowlisted_environ

_CACHE: dict[str, object] = {"at": 0.0, "models": [], "binary": ""}
# Linux caps a single argv element at 128 KiB; stay well below it.
MAX_ARGV_CONTENT_BYTES = 64 * 1024
_CACHE_TTL = 60.0


class OpenCodeError(RuntimeError):
    pass


def find_binary(configured: str = "", *, untrusted: tuple[Path, ...] = ()) -> str:
    """Resolve the CLI, refusing binaries under app-controlled folders.

    When *untrusted* roots are given (the working directory, handoff folder,
    app/data/backup/model folders), a configured binary that resolves inside
    any of them raises :class:`OpenCodeError` instead of being executed.
    """
    if untrusted:
        try:
            return binary_policy.find_with_policy(configured, tuple(untrusted), "opencode")
        except binary_policy.UntrustedBinaryError as exc:
            raise OpenCodeError(str(exc)) from exc
    if configured:
        expanded = str(Path(configured).expanduser())
        if Path(expanded).is_file():
            return expanded
        found = shutil.which(configured)
        if found:
            return found
    return shutil.which("opencode") or ""


def list_models(
    binary: str,
    force: bool = False,
    provider: str = "opencode-go",
    *,
    untrusted: tuple[Path, ...] = (),
) -> dict:
    """List models available to the locally signed-in OpenCode account.

    Filters to the paid ``opencode-go`` subscription by default, since that is
    the plan this integration targets. Pass ``provider=""`` for every provider.

    The CLI runs with the same scrubbed environment the runner gives to agents
    so the Flask process's credentials never reach the helper.
    """
    now = time.time()
    if (
        not force
        and _CACHE["models"]
        and _CACHE["binary"] == binary
        and now - float(_CACHE["at"]) < _CACHE_TTL
    ):
        all_models = _CACHE["models"]
        return {
            "models": _filter_provider(all_models, provider),
            "total": len(all_models),
            "provider": provider,
            "cached": True,
        }

    resolved = find_binary(binary, untrusted=untrusted)
    if not resolved:
        raise OpenCodeError(
            "OpenCode CLI was not found. Install it or set the binary path in Settings."
        )

    try:
        result = subprocess.run(
            [resolved, "models"],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
            env=allowlisted_environ(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OpenCodeError(f"Could not list OpenCode models: {exc}") from exc

    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        message = detail[-1] if detail else "unknown error"
        raise OpenCodeError(f"opencode models failed: {message}")

    models = []
    for line in result.stdout.splitlines():
        name = line.strip()
        if not name or " " in name or "/" not in name:
            continue
        provider_name, _, model = name.partition("/")
        if not provider_name or not model:
            continue
        models.append({"id": name, "provider": provider_name, "model": model})

    _CACHE.update({"at": now, "models": models, "binary": binary})
    return {
        "models": _filter_provider(models, provider),
        "total": len(models),
        "provider": provider,
        "cached": False,
    }


def _filter_provider(models: list[dict], provider: str) -> list[dict]:
    if not provider:
        return models
    return [model for model in models if model["provider"] == provider]



def auth_lines(binary: str, *, untrusted: tuple[Path, ...] = ()) -> list[str]:
    resolved = find_binary(binary, untrusted=untrusted)
    if not resolved:
        return []
    try:
        result = subprocess.run(
            [resolved, "auth", "list"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            env=allowlisted_environ(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return [
        " ".join(line.split())
        for line in result.stdout.splitlines()
        if line.strip()
    ]


def build_command(
    binary: str,
    content: str,
    filename: str,
    model: str = "",
    agent: str = "",
    auto: bool = True,
    attach_file: bool = False,
    file_path: str = "",
    *,
    untrusted: tuple[Path, ...] = (),
) -> str:
    """Build a shell-safe `opencode run` command for one handoff."""
    resolved = find_binary(binary, untrusted=untrusted)
    if not resolved:
        raise OpenCodeError(
            "OpenCode CLI was not found. Install it or set the binary path in Settings."
        )

    args = [resolved, "run"]
    if model.strip():
        args += ["--model", model.strip()]
    if agent.strip():
        args += ["--agent", agent.strip()]
    if auto:
        args.append("--auto")
    if attach_file and file_path:
        args += ["--file", file_path]
        args.append(
            "Read and execute the handoff document in the attached file. "
            "Follow it carefully in the current working directory."
        )
    elif file_path and len(content.encode("utf-8", "replace")) > MAX_ARGV_CONTENT_BYTES:
        # Long handoffs exceed the per-argument limit (MAX_ARG_STRLEN on Linux).
        # Attach the handoff file the runner already manages instead.
        args += ["--file", file_path]
        args.append(
            "Read and execute the handoff document in the attached file. "
            "Follow it carefully in the current working directory."
        )
    else:
        args.append(content)
    return shlex.join(args)



