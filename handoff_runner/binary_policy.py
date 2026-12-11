"""Trusted-helper policy for binaries the app resolves and executes.

The privileged Flask process launches helper binaries on the operator's
behalf: the OpenCode CLI (model listings, auth state, agent runs) and the
llama.cpp server/installer.  An agent running a handoff shares the host
network, so an unauthenticated control API would let it point those helpers
at a script it wrote under its own working directory.  The policy therefore
resolves every configured helper canonically (realpath, following symlinks)
and rejects it when it lives under a folder the app — not the operator —
controls: the working directory, the handoff folder, the app root, the data,
backup, and model folders.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from handoff_runner import config, sandbox


class UntrustedBinaryError(ValueError):
    """A helper binary resolves into an agent-writable or app-owned folder."""


def managed_llama_root() -> Path:
    """Folder where the app's verified llama.cpp installer writes binaries.

    This is still inside the app-controlled data folder, so the general
    policy rejects it; llama_binary alone may use it because the installer
    downloads from the official releases and verifies the archive checksum
    and the resulting ``--version`` output.
    """
    return sandbox.canonical(config.TOOLS_DIR / "llama.cpp")


def app_untrusted_roots(*, workdir: str = "", handoff_dir: str = "") -> tuple[Path, ...]:
    """Folders a helper binary must never live in, resolved and deduplicated."""
    candidates: list[Path] = [
        config.BASE_DIR,      # app code and bundled plugins
        config.DATA_DIR,      # app.db, tools, substep prompts
        config.BACKUPS_DIR,
        config.MODELS_DIR,
        config.HANDOFFS_DIR,  # default handoff folder
    ]
    if workdir:
        candidates.append(Path(workdir).expanduser())
    if handoff_dir:
        candidates.append(Path(handoff_dir).expanduser())
    seen: set[Path] = set()
    roots: list[Path] = []
    for candidate in candidates:
        try:
            resolved = sandbox.canonical(candidate)
        except OSError:
            continue
        if resolved not in seen:
            seen.add(resolved)
            roots.append(resolved)
    return tuple(roots)


def ensure_trusted(
    path: str | Path,
    roots: tuple[Path, ...],
    *,
    label: str = "helper binary",
    allowed_roots: tuple[Path, ...] = (),
) -> Path:
    """Resolve *path* and raise :class:`UntrustedBinaryError` under any root.

    ``allowed_roots`` are explicit exceptions checked first (currently the
    app-managed llama.cpp install folder for ``llama_binary``).
    """
    resolved = sandbox.canonical(path)
    for allowed in allowed_roots:
        if sandbox.is_inside(resolved, allowed):
            return resolved
    for root in roots:
        if sandbox.is_inside(resolved, root):
            raise UntrustedBinaryError(
                f"{label} must not live in a folder the app controls ({root}). "
                "Point it at an administrator-installed binary instead."
            )
    return resolved


def resolve_configured(
    configured: str,
    roots: tuple[Path, ...],
    *,
    label: str = "helper binary",
    allowed_roots: tuple[Path, ...] = (),
) -> Path | None:
    """Resolve a user-supplied binary path/name and enforce the policy.

    Returns ``None`` when nothing resolves (the setting stays as typed and
    fails later with a clear "not found" error).  Raises
    :class:`UntrustedBinaryError` when the resolved file sits under an
    untrusted root.
    """
    value = str(configured or "").strip()
    if not value:
        return None
    expanded = Path(value).expanduser()
    resolved: Path | None
    if expanded.is_file():
        resolved = expanded
    else:
        found = shutil.which(value)
        resolved = Path(found) if found else None
    if resolved is None:
        return None
    return ensure_trusted(resolved, roots, label=label, allowed_roots=allowed_roots)


def find_with_policy(configured: str, roots: tuple[Path, ...], fallback_name: str = "") -> str:
    """Like the engine ``find_binary`` helpers, with the policy enforced.

    Falls back to ``fallback_name`` on PATH when *configured* is empty, then
    checks the resolved result against the untrusted roots.
    """
    value = str(configured or "").strip()
    resolved: str = ""
    if value:
        expanded = Path(value).expanduser()
        if expanded.is_file():
            resolved = str(expanded)
        else:
            found = shutil.which(value)
            resolved = found or ""
    if not resolved and fallback_name:
        resolved = shutil.which(fallback_name) or ""
    if not resolved:
        return ""
    ensure_trusted(resolved, roots, label="helper binary")
    return resolved
