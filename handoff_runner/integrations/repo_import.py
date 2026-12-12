"""Import a git repository into the workspace with a restorable temp backup.

The import targets a single folder inside the working directory
(``<workdir>/<repo>``), never the workspace itself. Before that folder is
cleared it is zipped under ``data/tmp/workspace-import/`` and kept for
:data:`RETENTION_DAYS` days so the operator can restore it from the UI.

A GitHub personal access token is used for the clone when the URL points at
``https://github.com``. The token is passed through the child environment and
an inline credential helper, never through argv, the clone URL, or the repo's
``.git/config``. Insecure ``http://`` and ``git://`` GitHub URLs are rejected
rather than downgrading the token to plaintext.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from handoff_runner import backup, config

RETENTION_DAYS = 3
MAX_REPO_NAME = 60
CLONE_TIMEOUT = 3600

EXTRA_SKIP_NAMES = {
    "tmp",
    "temp",
    ".tmp",
    ".DS_Store",
    "Thumbs.db",
    ".turbo",
    ".parcel-cache",
}

_CREDENTIAL_HELPER = (
    '!f() { echo username=x-access-token; echo "password=$GIT_IMPORT_TOKEN"; }; f'
)
_INSECURE_SCHEMES = {"http", "git"}
_PERCENT = re.compile(r"(\d{1,3})%")
_TOKEN_PATTERNS = (
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)(authorization:\s*(?:bearer|basic)\s+)\S+"),
)


class RepoImportError(RuntimeError):
    """The repository could not be imported."""


class RepoImportCancelled(RepoImportError):
    """The operator cancelled the import."""


# -- secrets -----------------------------------------------------------------
def redact(text: object, token: str = "") -> str:
    """Remove the token and anything token-shaped from *text*."""
    value = str(text or "")
    if token:
        value = value.replace(token, "***")
    for pattern in _TOKEN_PATTERNS:
        if pattern.groups:
            value = pattern.sub(lambda match: match.group(1) + "***", value)
        else:
            value = pattern.sub("***", value)
    return value


def _git_env(token: str = "") -> dict[str, str]:
    """A minimal environment for git: no unrelated app secrets."""
    env: dict[str, str] = {}
    for key in (
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "TEMP",
        "TMP",
        "SYSTEMROOT",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
    ):
        value = os.environ.get(key)
        if value:
            env[key] = value
    env.setdefault("PATH", os.defpath)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    if token:
        env["GIT_IMPORT_TOKEN"] = token
    return env


def _ssh_available() -> bool:
    """Whether this deployment can authenticate an SSH clone.

    An ``ssh://`` or ``git@host:owner/repo`` URL fails deep inside git when the
    server has no OpenSSH client or no agent/key. Check for those first so the
    UI can return a clear message instead of a confusing clone failure.
    """
    if os.environ.get("GIT_SSH_COMMAND") or os.environ.get("GIT_SSH"):
        return True
    if not shutil.which("ssh"):
        return False
    if os.environ.get("SSH_AUTH_SOCK"):
        return True
    try:
        for entry in (Path.home() / ".ssh").iterdir():
            if (
                entry.name.startswith("id_")
                and not entry.name.endswith(".pub")
                and entry.is_file()
            ):
                return True
    except OSError:
        pass
    return False


# -- URLs --------------------------------------------------------------------
def parse_repo_url(raw: object) -> dict:
    """Return ``{clone_url, clean_url, host, owner, repo, local}`` for *raw*.

    Credentials embedded in the URL are rejected: the only accepted token is
    the one configured for the GitHub MCP tool source.
    """
    text = str(raw or "").strip()
    if not text:
        raise RepoImportError("Enter a repository URL.")
    if text.startswith("file://"):
        local_path = urlparse(text).path
        if not local_path.startswith("/"):
            raise RepoImportError(f"Local repository path must be absolute: {local_path}")
        name = os.path.basename(local_path.rstrip("/"))
        if name.endswith(".git"):
            name = name[:-4]
        return {
            "clone_url": text,
            "clean_url": text,
            "host": "",
            "owner": "",
            "repo": name or "repo",
            "local": True,
        }

    if "://" in text:
        parsed = urlparse(text)
        if parsed.scheme not in {"http", "https", "ssh", "git"}:
            raise RepoImportError(
                "Use https://github.com/owner/repo, git@github.com:owner/repo, or file://."
            )
        if parsed.username or parsed.password:
            raise RepoImportError(
                "Remove credentials from the URL; the GitHub token comes from the plugin settings."
            )
        host = (parsed.hostname or "").lower()
        path = parsed.path
    else:
        host_part, separator, ssh_path = text.partition(":")
        if not separator or not ssh_path:
            raise RepoImportError(
                "Use https://github.com/owner/repo or git@github.com:owner/repo."
            )
        host = host_part.rsplit("@", 1)[-1].lower()
        if not host or "/" in host:
            raise RepoImportError(
                "Use https://github.com/owner/repo or git@github.com:owner/repo."
            )
        path = ssh_path

    parts = [part for part in path.strip("/").split("/") if part]
    if not host or not parts:
        raise RepoImportError("The repository URL is missing a host or repository name.")
    repo = parts[-1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    return {
        "clone_url": text,
        "clean_url": text,
        "host": host,
        "owner": "/".join(parts[:-1]),
        "repo": repo,
        "local": False,
    }


def safe_repo_name(name: object) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", str(name or "")).strip(".-")
    value = value[:MAX_REPO_NAME].rstrip(".-")
    return value or "repo"


# -- target safety -----------------------------------------------------------
def protected_roots() -> list[Path]:
    roots: list[Path] = []
    for value in (
        config.DATA_DIR,
        config.HANDOFFS_DIR,
        config.MODELS_DIR,
        config.TOOLS_DIR,
        config.BACKUPS_DIR,
        config.PACKAGE_DIR,
    ):
        try:
            roots.append(Path(value).expanduser().resolve())
        except (OSError, RuntimeError):
            continue
    return roots


def ensure_clearable(target: Path) -> Path:
    """Refuse targets that overlap the app's own folders or the workspace root."""
    resolved = Path(target).expanduser().resolve()
    for root in protected_roots():
        if resolved == root or resolved.is_relative_to(root):
            raise RepoImportError(
                f"Refusing to clear {resolved}: it is inside {root}."
            )
        if root.is_relative_to(resolved):
            raise RepoImportError(
                f"Refusing to clear {resolved}: it contains {root}."
            )
    return resolved


def resolve_target(workdir: str | Path, repo_name: str) -> Path:
    root = Path(workdir).expanduser().resolve()
    if not root.is_dir():
        raise RepoImportError(f"Working directory does not exist: {root}")
    target = (root / safe_repo_name(repo_name)).resolve()
    if target == root or not target.is_relative_to(root):
        raise RepoImportError(
            "The repository target must be a folder inside the working directory."
        )
    return ensure_clearable(target)


def workspace_root(workdir: str | Path, settings: dict | None = None) -> Path:
    """The folder imports live under, kept separate from the active workdir.

    An import switches the working directory to ``<root>/<repo>``. The next
    import must land beside that repo in the root, not nested inside it, so
    the stored ``workspace_root`` wins while the workdir stays inside it.
    A workdir moved outside the stored root starts a new root.
    """
    current = Path(workdir).expanduser().resolve()
    raw = str((settings or {}).get("workspace_root") or "").strip()
    if raw:
        try:
            candidate = Path(raw).expanduser().resolve()
        except (OSError, RuntimeError):
            candidate = None
        if candidate is not None and current.is_relative_to(candidate):
            return candidate
    return current


# -- temp backups ------------------------------------------------------------
def backup_root() -> Path:
    return Path(config.DATA_DIR).expanduser() / "tmp" / "workspace-import"


def _manifest_path(archive: Path) -> Path:
    return Path(os.path.realpath(str(archive) + ".json"))


def create_temp_backup(target: Path, *, reason: str = "import") -> dict:
    """Zip *target* into the temp backup folder and return its manifest."""
    target = Path(target)
    if not target.is_dir() or not any(target.iterdir()):
        return {}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label = f"{safe_repo_name(target.name)}-{stamp}-{reason}"
    info = backup.create_backup(
        target,
        backup_root(),
        label=label,
        skip_names=EXTRA_SKIP_NAMES,
    )
    manifest = {
        "path": info["path"],
        "target": str(target),
        "created_at": info["created_at"],
        "file_count": info["file_count"],
        "bytes": info["bytes"],
        "errors": info.get("errors") or [],
        "error_count": info.get("error_count") or 0,
        "reason": reason,
    }
    _manifest_path(Path(info["path"])).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def _read_manifest(archive: Path) -> dict:
    try:
        value = json.loads(_manifest_path(archive).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _require_complete_backup(manifest: dict, action: str) -> None:
    """Abort before clearing anything when the safety archive is incomplete."""
    error_count = int(manifest.get("error_count") or 0)
    if error_count:
        raise RepoImportError(
            f"The {action} backup was incomplete ({error_count} file(s) could not "
            "be archived); refusing to clear the folder."
        )


def _raise_if_cancelled(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RepoImportCancelled("Workspace operation cancelled.")


def list_temp_backups() -> list[dict]:
    root = backup_root()
    if not root.is_dir():
        return []
    entries: list[dict] = []
    archives = sorted(
        (path for path in root.glob("*.zip") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for archive in archives:
        manifest = _read_manifest(archive)
        manifest["path"] = str(archive)
        manifest.setdefault("name", archive.name)
        manifest.setdefault(
            "created_at",
            datetime.fromtimestamp(archive.stat().st_mtime)
            .astimezone()
            .isoformat(timespec="seconds"),
        )
        manifest["archive_bytes"] = archive.stat().st_size
        manifest["restorable"] = bool(manifest.get("target"))
        entries.append(manifest)
    return entries


def prune_temp_backups(*, days: int = RETENTION_DAYS, now: datetime | None = None) -> int:
    """Delete temp backups older than *days*; return how many were removed."""
    root = backup_root()
    if not root.is_dir():
        return 0
    cutoff = (now or datetime.now().astimezone()) - timedelta(days=days)
    removed = 0
    for archive in list(root.glob("*.zip")):
        try:
            modified = datetime.fromtimestamp(archive.stat().st_mtime).astimezone()
        except OSError:
            continue
        if modified >= cutoff:
            continue
        try:
            archive.unlink()
            _manifest_path(archive).unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue
    for orphan in list(root.glob("*.json")):
        archive = Path(str(orphan)[: -len(".json")])
        if not archive.exists():
            try:
                orphan.unlink()
            except OSError:
                pass
    return removed


def _backup_path(raw: object) -> Path:
    """Map a client-supplied backup reference onto a file from the real listing."""
    wanted = os.path.basename(str(raw or ""))
    if not wanted.endswith(".zip"):
        raise RepoImportError("Unknown workspace backup.")
    for entry in list_temp_backups():
        archive = Path(entry["path"])
        if archive.name == wanted:
            if not archive.is_file():
                raise RepoImportError("That workspace backup no longer exists.")
            return archive
    raise RepoImportError("Unknown workspace backup.")


def delete_temp_backup(raw: object) -> None:
    archive = _backup_path(raw)
    try:
        archive.unlink()
        _manifest_path(archive).unlink(missing_ok=True)
    except OSError as exc:
        raise RepoImportError(f"Could not delete the backup: {exc}") from exc


def restore_temp_backup(
    raw: object, workdir: str | Path, *, cancel_event=None
) -> dict:
    """Restore one temp backup into its recorded target (which is re-backed up)."""
    archive = _backup_path(raw)
    manifest = _read_manifest(archive)
    raw_target = str(manifest.get("target") or "").strip()
    if not raw_target:
        raise RepoImportError("This backup has no recorded target.")
    target = Path(raw_target)
    root = Path(workdir).expanduser().resolve()
    try:
        target = target.expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise RepoImportError(f"Invalid backup target: {exc}") from exc
    if not target.is_relative_to(root):
        raise RepoImportError("The backup target is outside the current working directory.")
    ensure_clearable(target)
    if not archive.is_file():
        raise RepoImportError("That workspace backup no longer exists.")

    _raise_if_cancelled(cancel_event)
    safety = create_temp_backup(target, reason="pre-restore")
    _raise_if_cancelled(cancel_event)
    _require_complete_backup(safety, "pre-restore")
    staging = Path(tempfile.mkdtemp(prefix=".handoff-restore-", dir=str(target.parent)))
    try:
        backup.restore_backup(archive, staging)
        _raise_if_cancelled(cancel_event)
        try:
            (staging / backup.MANIFEST_NAME).unlink()
        except OSError:
            pass
        _raise_if_cancelled(cancel_event)
        clear_directory(target)
        target.mkdir(parents=True, exist_ok=True)
        _move_contents(staging, target)
    except Exception:
        if safety:
            try:
                _restore_archive(Path(safety["path"]), target)
            except Exception:  # noqa: BLE001 - report the original failure
                pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return {"target": str(target), "restored_from": str(archive), "safety_backup": safety}


# -- filesystem --------------------------------------------------------------
def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        path.unlink()


def _remove_tree(path: Path) -> None:
    for entry in list(path.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            _unlink(entry)
        else:
            _remove_tree(entry)
    try:
        path.rmdir()
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        path.rmdir()


def clear_directory(target: Path) -> None:
    target = Path(target)
    if not target.exists():
        return
    if target.is_symlink() or not target.is_dir():
        raise RepoImportError(f"Not a folder: {target}")
    for entry in list(target.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            _unlink(entry)
        else:
            _remove_tree(entry)


def _move_contents(source: Path, destination: Path) -> None:
    for entry in list(source.iterdir()):
        os.replace(entry, destination / entry.name)


def _restore_archive(archive: Path, target: Path) -> None:
    staging = Path(tempfile.mkdtemp(prefix=".handoff-restore-", dir=str(target.parent)))
    try:
        backup.restore_backup(archive, staging)
        try:
            (staging / backup.MANIFEST_NAME).unlink()
        except OSError:
            pass
        clear_directory(target)
        target.mkdir(parents=True, exist_ok=True)
        _move_contents(staging, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# -- clone -------------------------------------------------------------------
def _terminate(process: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(process.pid), 15)
        else:  # pragma: no cover - Windows
            process.terminate()
    except (OSError, ProcessLookupError):
        try:
            process.terminate()
        except OSError:
            pass


def clone_repository(
    clone_url: str,
    destination: Path,
    *,
    host: str = "",
    token: str = "",
    branch: str = "",
    cancel_event=None,
    progress=None,
) -> None:
    """Clone *clone_url* into *destination* (which must not exist yet)."""
    destination = Path(destination)
    if destination.exists():
        raise RepoImportError(f"Clone destination already exists: {destination}")
    parsed_url = urlparse(clone_url)
    scheme = (parsed_url.scheme or "").lower()
    url_host = (parsed_url.hostname or "").lower()
    ssh_url = scheme == "ssh" or (
        not scheme
        and "://" not in clone_url
        and "@" in clone_url
        and ":" in clone_url
    )
    if ssh_url and not _ssh_available():
        raise RepoImportError(
            "SSH repository URLs need an SSH client and key on the server; "
            "use https://github.com/owner/repo with the GitHub token instead."
        )
    # A credential helper only authenticates HTTPS requests safely. SSH and
    # scp-style URLs use their own keys, and http/git would expose the token.
    use_token = (
        bool(token)
        and host == "github.com"
        and scheme == "https"
        and url_host == "github.com"
    )
    if token and host == "github.com" and scheme in _INSECURE_SCHEMES:
        raise RepoImportError(
            "Refusing to send the GitHub token over an insecure URL; use https://github.com/owner/repo."
        )
    env = _git_env(token if use_token else "")
    command = ["git"]
    if use_token:
        command += ["-c", "credential.helper=", "-c", f"credential.helper={_CREDENTIAL_HELPER}"]
    command += ["clone", "--progress"]
    if branch:
        command += ["--branch", branch]
    command += ["--", clone_url, str(destination)]

    last_lines: list[str] = []
    try:
        process = subprocess.Popen(
            command,
            cwd=str(destination.parent),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
    except OSError as exc:
        raise RepoImportError(f"Could not start git: {exc}") from exc

    timer = None
    if CLONE_TIMEOUT:
        timer = threading.Timer(CLONE_TIMEOUT, _terminate, args=(process,))
        timer.daemon = True
        timer.start()
    try:
        assert process.stdout is not None
        for line in process.stdout:
            text = line.strip()
            if not text:
                continue
            last_lines = (last_lines + [redact(text, token)])[-8:]
            match = _PERCENT.search(text)
            if progress is not None:
                progress(
                    {
                        "percent": int(match.group(1)) if match else None,
                        "message": redact(text, token),
                    }
                )
            if cancel_event is not None and cancel_event.is_set():
                _terminate(process)
                raise RepoImportCancelled("Import cancelled.")
        code = process.wait()
    finally:
        if timer is not None:
            timer.cancel()
        if process.poll() is None:
            _terminate(process)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover - stubborn child
                process.kill()

    if code != 0:
        detail = last_lines[-1] if last_lines else f"git exited with {code}"
        raise RepoImportError(f"Clone failed: {detail}")
    if use_token:
        # Never leave the token-bearing helper or URL in the clone's config.
        subprocess.run(
            ["git", "-C", str(destination), "remote", "set-url", "origin", clone_url],
            env=_git_env(),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        config_path = destination / ".git" / "config"
        if config_path.is_file() and token in config_path.read_text(
            encoding="utf-8", errors="replace"
        ):
            raise RepoImportError("The clone stored a credential; refusing to continue.")


# -- import ------------------------------------------------------------------
def import_repository(
    workdir: str | Path,
    raw_url: object,
    *,
    token: str = "",
    branch: str = "",
    cancel_event=None,
    progress=None,
) -> dict:
    """Clone *raw_url* over ``<workdir>/<repo>`` after a temp backup."""
    parsed = parse_repo_url(raw_url)
    target = resolve_target(workdir, parsed["repo"])

    def report(stage: str, message: str, percent=None) -> None:
        if progress is not None:
            progress({"stage": stage, "message": message, "percent": percent})

    prune_temp_backups()
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".handoff-import-", dir=str(target.parent)))
    manifest: dict = {}
    cleared = False
    try:
        report("cloning", f"Cloning {parsed['repo']}…", 0)
        clone_repository(
            parsed["clone_url"],
            staging / "repo",
            host=parsed["host"],
            token=token,
            branch=branch,
            cancel_event=cancel_event,
            progress=lambda payload: report(
                "cloning", payload.get("message") or "Cloning…", payload.get("percent")
            ),
        )
        if cancel_event is not None and cancel_event.is_set():
            raise RepoImportCancelled("Import cancelled.")

        report("backing-up", "Backing up the current workspace folder…")
        manifest = create_temp_backup(target, reason="import")
        _require_complete_backup(manifest, "import")
        _raise_if_cancelled(cancel_event)
        report("clearing", f"Clearing {target}…")
        clear_directory(target)
        cleared = True
        target.mkdir(parents=True, exist_ok=True)
        _move_contents(staging / "repo", target)
        return {
            "target": str(target),
            "repo": parsed["repo"],
            "url": parsed["clean_url"],
            "backup": manifest,
        }
    except Exception:
        if cleared:
            try:
                if manifest:
                    _restore_archive(Path(manifest["path"]), target)
                else:
                    clear_directory(target)
            except Exception:  # noqa: BLE001 - surface the original failure
                pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
