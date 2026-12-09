"""Filesystem guardrails for Handoff Runner.

The web app only needs a handful of folders: the configured working directory,
the handoff folder, the app's own data, and the models folder.  Everything the
app does on behalf of a request is resolved through the helpers in this module
so a handoff name, a symlink, or a crafted path cannot reach anything else.

Runner processes get a second, best-effort layer: when ``bubblewrap`` is
installed and the sandbox setting is on, the command runs in a mount namespace
that shows the machine read-only and only makes the working directory (plus the
tool's own config folders) writable.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Iterable

from handoff_runner import config

# Config folders autonomous CLIs need to write to while they run.  Everything
# else outside the working directory stays read-only inside the sandbox.
TOOL_WRITABLE_DIRS: dict[str, tuple[str, ...]] = {
    "opencode": (
        "~/.config/opencode",
        "~/.local/share/opencode",
        "~/.local/state/opencode",
        "~/.cache/opencode",
    ),
    "claude": (
        "~/.claude",
        "~/.config/claude",
        "~/.cache/claude",
    ),
    "codex": (
        "~/.codex",
        "~/.config/codex",
        "~/.cache/codex",
    ),
    "aider": (
        "~/.aider",
        "~/.config/aider",
        "~/.cache/aider",
    ),
}

_BWRAP: dict[str, object] = {"checked": False, "binary": "", "usable": False}
_CONTAINER: dict[str, object] = {"checked": False, "inside": False}


def _detect_container() -> bool:
    """Best-effort check for Docker, Podman, Kubernetes, or LXC."""
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        return True
    try:
        cgroup = Path("/proc/1/cgroup").read_text(
            encoding="utf-8", errors="replace"
        ).lower()
    except OSError:
        return False
    return any(
        marker in cgroup
        for marker in ("docker", "podman", "kubepods", "containerd", "lxc")
    )


def in_container() -> bool:
    """Return True when the app runs inside a container (cached).

    Used for the System card's diagnostics; the runner applies the same
    per-command bubblewrap boundary inside containers as on the host.
    """
    if _CONTAINER["checked"]:
        return bool(_CONTAINER["inside"])
    _CONTAINER["checked"] = True
    _CONTAINER["inside"] = _detect_container()
    return bool(_CONTAINER["inside"])



class AccessError(PermissionError):
    """A path escaped the folders the app is allowed to use."""


def canonical(path: str | Path) -> Path:
    """Return the real path, following every symlink."""
    return Path(os.path.realpath(Path(path).expanduser()))


def is_inside(path: str | Path, root: str | Path) -> bool:
    try:
        canonical(path).relative_to(canonical(root))
        return True
    except (ValueError, OSError):
        return False


def ensure_inside(path: str | Path, root: str | Path, *, label: str = "Path") -> Path:
    """Resolve *path* and raise if it is not inside *root*."""
    target = canonical(path)
    if not is_inside(target, root):
        raise AccessError(
            f"{label} is outside the allowed folder ({canonical(root)})."
        )
    return target


def safe_join(root: str | Path, name: str, *, label: str = "Filename") -> Path:
    """Join a single path component to *root*, rejecting traversal and symlinks.

    The returned path is the path under *root* (not its resolved target) so it
    is safe to pass to ``unlink`` without deleting a symlink's destination.
    """
    text = str(name or "")
    if not text or text in {".", ".."} or Path(text).name != text:
        raise AccessError(f"Invalid {label.lower()}.")
    if "\x00" in text:
        raise AccessError(f"Invalid {label.lower()}.")
    root_path = Path(root)
    target = root_path / text
    ensure_inside(target, root_path, label=label)
    return target


def bwrap_available() -> bool:
    """Return True when bubblewrap can actually create a namespace here."""
    if _BWRAP["checked"]:
        return bool(_BWRAP["usable"])
    _BWRAP["checked"] = True
    binary = shutil.which("bwrap")
    if not binary:
        return False
    true_binary = shutil.which("true") or "/bin/true"
    try:
        result = subprocess.run(
            [
                binary,
                "--ro-bind",
                "/",
                "/",
                "--dev-bind",
                "/dev",
                "/dev",
                "--proc",
                "/proc",
                "--",
                true_binary,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
        usable = result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        usable = False
    _BWRAP["binary"] = binary if usable else ""
    _BWRAP["usable"] = usable
    return usable


def wrap_command(
    argv: list[str],
    *,
    workdir: str | Path,
    engine: str = "cli",
    tool: str = "",
    read_only: bool = False,
    protected_paths: Iterable[str | Path] = (),
) -> list[str] | None:
    """Wrap *argv* in a bubblewrap sandbox with a controlled workdir.

    Returns ``None`` when bubblewrap is unavailable, the working directory is a
    filesystem root (never turn the whole disk writable), or the sandbox cannot
    be built.  Callers should fall back to running the command unwrapped.
    """
    if not bwrap_available():
        return None

    workdir_path = canonical(workdir)
    try:
        root = Path(workdir_path.anchor)
    except (OSError, ValueError):
        return None
    if not workdir_path.is_dir() or workdir_path == root:
        return None

    binary = str(_BWRAP["binary"])
    args = [
        binary,
        "--die-with-parent",
        # A read-only view of the host: binaries, libraries, config, devices.
        "--ro-bind",
        "/",
        "/",
        "--dev-bind",
        "/dev",
        "/dev",
        "--proc",
        "/proc",
        # Scratch space stays writable but is thrown away with the process.
        "--tmpfs",
        "/tmp",
    ]

    # Planning sessions get the working directory read-only; code sessions get
    # it writable.  The explicit bind also keeps it visible when it lives under
    # /tmp, which is replaced by a private tmpfs above.
    if read_only:
        args += ["--ro-bind", str(workdir_path), str(workdir_path)]
    else:
        args += ["--bind", str(workdir_path), str(workdir_path)]

    # The application's own code and bundled plugins are administrator-owned.
    # The default project layout puts the app inside the working directory, so
    # without these the run could rewrite the very process that supervises it
    # (plugin imports, settings defaults, shipped templates).  The binds come
    # after the workdir bind so they also win there; a run whose workdir sits
    # under an app folder keeps the writable workdir visible.
    for name in ("plugins", "handoff_runner", "templates", "static"):
        path = config.BASE_DIR / name
        if not path.exists() or path == workdir_path:
            continue
        if is_inside(workdir_path, path):
            continue
        args += ["--ro-bind", str(path), str(path)]

    # Give the tool a writable home for its own config, even on a fresh install
    # where the folder does not exist yet.  Unknown custom commands get none:
    # they can still write inside the working directory.
    tool_key = tool if tool in TOOL_WRITABLE_DIRS else engine
    for relative in TOOL_WRITABLE_DIRS.get(tool_key, ()):
        path = Path(relative).expanduser()
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            if path.exists():
                args += ["--bind", str(path), str(path)]
            continue
        args += ["--bind", str(path), str(path)]

    # Keep source handoffs and backups read-only even when they live inside the
    # working directory (the default layout puts both under the project).  The
    # explicit bind also makes them visible when they sit under /tmp, which the
    # sandbox replaces with a private tmpfs.
    seen: set[Path] = set()
    for raw in protected_paths:
        try:
            path = canonical(raw)
        except OSError:
            continue
        if path in seen or path == workdir_path or not path.exists():
            continue
        if is_inside(workdir_path, path):
            # The protected folder contains the working directory; making it
            # read-only would break the run.
            continue
        seen.add(path)
        args += ["--ro-bind", str(path), str(path)]

    args += ["--chdir", str(workdir_path), "--", *argv]
    return args
