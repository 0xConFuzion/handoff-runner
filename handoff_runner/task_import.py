"""Core side of importer plugins: validate sources, render tasks, write files.

Importer plugins only parse text. This module owns everything that touches the
filesystem or queue so a plugin cannot escape the handoff folder or reorder
other items directly.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import unquote, urljoin, urlsplit

from handoff_runner.file_names import sanitize_filename, write_text_unique
from handoff_runner.plugin_api import ParsedTask

MAX_SOURCE_BYTES = 5 * 1024 * 1024
MAX_SOURCE_LINES = 20_000
MAX_TASKS = 250
URL_TIMEOUT = 10
URL_TOTAL_TIMEOUT = 20
MAX_REDIRECTS = 3
MAX_URL_LENGTH = 2048
USER_AGENT = "HandoffRunner/1.7"
VALID_MODES = {
    "auto",
    "checkbox",
    "checkboxes",
    "numbered",
    "number",
    "ordered",
    "ordered-list",
    "section",
    "sections",
    "heading",
    "headings",
    "document",
    "whole",
    "whole-document",
    "file",
}

_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_PREVIEW_KEY = secrets.token_bytes(32)


class TaskImportError(ValueError):
    """A user-facing import problem."""

    status = 400


class TaskImportConflict(TaskImportError):
    """The preview is stale compared with the submitted source."""

    status = 409


class TaskImportUpstream(TaskImportError):
    """A remote URL could not be fetched."""

    status = 502


class TaskImportTooLarge(TaskImportError):
    """The request body is larger than the importer accepts."""

    status = 413


@dataclass
class Source:
    text: str
    name: str
    hash: str
    bytes: int


def truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def _slug(value: str, limit: int = 60) -> str:
    slug = _SLUG_RE.sub("-", str(value or "")).strip("._-")
    return (slug or "task")[:limit]


def _clean_source_name(name: str, fallback: str = "pasted.md") -> str:
    text = unquote(str(name or "")).strip()
    text = Path(text).name
    text = re.sub(r"[\x00-\x1f\x7f`]+", " ", text).strip()
    if not text:
        text = fallback
    if not text.lower().endswith((".md", ".markdown")):
        text += ".md"
    return text[:120]


def _normalize_text(content: str) -> str:
    return content.replace("\r\n", "\n").replace("\r", "\n")


def source_from_text(text: str, name: str = "pasted.md") -> Source:
    """Validate a markdown string and return a Source (same limits as payloads)."""
    content = _normalize_text(text)
    try:
        raw = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise TaskImportError("The markdown source is not valid UTF-8 text.") from exc
    if not content.strip():
        raise TaskImportError("The markdown source is empty.")
    if len(raw) > MAX_SOURCE_BYTES:
        raise TaskImportTooLarge("Markdown sources are limited to 5 MB.")
    if len(content.splitlines()) > MAX_SOURCE_LINES:
        raise TaskImportTooLarge(f"Markdown sources are limited to {MAX_SOURCE_LINES:,} lines.")
    return Source(
        text=content,
        name=_clean_source_name(name),
        hash=hashlib.sha256(raw).hexdigest(),
        bytes=len(raw),
    )


def source_from_payload(data: dict[str, Any]) -> Source:
    content = data.get("content")
    if not isinstance(content, str):
        raise TaskImportError("Expected markdown content.")
    source_name = data.get("source_name")
    if source_name is not None and not isinstance(source_name, str):
        raise TaskImportError("Source name must be text.")
    return source_from_text(content, source_name or "pasted.md")


def validate_mode(mode: Any) -> str | None:
    if mode is None or mode == "":
        return None
    if not isinstance(mode, str):
        raise TaskImportError("Detection mode must be text.")
    value = mode.strip().lower()
    if value not in VALID_MODES:
        raise TaskImportError("Unknown detection mode.")
    aliases = {
        "checkboxes": "checkbox",
        "number": "numbered",
        "ordered": "numbered",
        "ordered-list": "numbered",
        "section": "sections",
        "heading": "sections",
        "headings": "sections",
        "whole": "document",
        "whole-document": "document",
        "file": "document",
    }
    return aliases.get(value, value)


# -- remote sources ----------------------------------------------------------
def _allowed_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
    allow_private: bool,
) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if (
        address.is_multicast
        or address.is_unspecified
        or address.is_link_local
        or address.is_reserved
    ):
        return False
    if allow_private:
        return True
    return address.is_global


def _resolve_allowed(
    host: str,
    port: int,
    allow_private: bool,
    timeout: float,
) -> str:
    outcome: dict[str, Any] = {}

    def resolve() -> None:
        try:
            outcome["infos"] = socket.getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
        except Exception as exc:  # noqa: BLE001 - handed back to the caller
            outcome["error"] = exc

    worker = threading.Thread(target=resolve, name="handoff-dns", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TaskImportUpstream("Resolving the URL's host took too long.")
    error = outcome.get("error")
    if isinstance(error, socket.gaierror):
        raise TaskImportError("Could not resolve that URL's host.") from error
    if error is not None:
        raise TaskImportUpstream("Could not resolve that URL's host.") from error
    infos = outcome.get("infos") or []
    saw_address = False
    for info in infos:
        if not info[4]:
            continue
        raw = str(info[4][0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            continue
        saw_address = True
        if _allowed_address(address, allow_private):
            return raw
    if not saw_address:
        raise TaskImportError("Could not resolve that URL's host.")
    if allow_private:
        raise TaskImportError("That URL points at a blocked network address.")
    raise TaskImportError(
        "That URL points at a private or local address. Enable "
        "“Allow private-network URLs” in the importer settings if you "
        "really need it."
    )


def _parse_remote_url(
    url: str,
    *,
    allow_private: bool = False,
    deadline: float | None = None,
) -> tuple[Any, str, str, int]:
    text = str(url or "").strip()
    if not text:
        raise TaskImportError("Enter a URL.")
    if len(text) > MAX_URL_LENGTH:
        raise TaskImportError("That URL is too long.")
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise TaskImportError("That URL is not valid.") from exc
    if parts.scheme not in {"http", "https"}:
        raise TaskImportError("Only http:// and https:// URLs can be loaded.")
    if not parts.hostname:
        raise TaskImportError("That URL does not have a host.")
    if parts.username or parts.password:
        raise TaskImportError("URLs with embedded credentials are not supported.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise TaskImportError("That URL has an invalid port.") from exc
    try:
        host = parts.hostname.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise TaskImportError("That URL has an invalid host name.") from exc
    if deadline is None:
        deadline = time.monotonic() + URL_TIMEOUT
    timeout = min(URL_TIMEOUT, max(0.1, deadline - time.monotonic()))
    address = _resolve_allowed(host, port, allow_private, timeout)
    return parts, host, address, port


def validate_remote_url(url: str, *, allow_private: bool = False) -> str:
    _parse_remote_url(url, allow_private=allow_private)
    return str(url or "").strip()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a validated IP while keeping the original SNI/host."""

    def __init__(self, host, port, *, server_hostname, timeout, context):
        super().__init__(host, port, timeout=timeout, context=context)
        self._server_hostname = server_hostname

    def connect(self):
        sock = socket.create_connection((self.host, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(
                sock,
                server_hostname=self._server_hostname,
            )
        except Exception:
            sock.close()
            raise


def _remote_filename(url: str, headers) -> str:
    disposition = headers.get("Content-Disposition", "") if headers else ""
    match = re.search(
        r"filename\*?=(?:UTF-8''|[\"']?)([^\"';]+)",
        disposition,
        flags=re.IGNORECASE,
    )
    if match:
        return _clean_source_name(match.group(1), fallback="remote.md")
    path = unquote(urlsplit(url).path)
    name = Path(path).name
    return _clean_source_name(name, fallback="remote.md")


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TaskImportUpstream("The remote request took too long.")
    return remaining


def _host_header(parts: Any, host: str) -> str:
    rendered = f"[{host}]" if ":" in host else host
    default_port = 443 if parts.scheme == "https" else 80
    if parts.port and parts.port != default_port:
        rendered += f":{parts.port}"
    return rendered


@dataclass
class _RemoteResponse:
    status: int
    location: str
    text: str
    name: str


def _redirect_location(value: str) -> str:
    """Return a validated redirect ``Location`` header value.

    ``http.client`` decodes headers into ``str``, but a malformed upstream
    response can still smuggle CR/LF into the value. Reject it before the URL
    is joined and re-requested.
    """
    location = str(value or "")
    if "\r" in location or "\n" in location:
        raise TaskImportUpstream("Redirect URL contains invalid characters.")
    return location


def _request_once(
    url: str,
    *,
    allow_private: bool,
    deadline: float,
) -> _RemoteResponse:
    parts, host, address, port = _parse_remote_url(
        url,
        allow_private=allow_private,
        deadline=deadline,
    )
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    timeout = min(URL_TIMEOUT, _remaining(deadline))
    if parts.scheme == "https":
        connection: http.client.HTTPConnection = _PinnedHTTPSConnection(
            address,
            port,
            server_hostname=host,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    else:
        connection = http.client.HTTPConnection(address, port, timeout=timeout)
    try:
        connection.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", _host_header(parts, host))
        connection.putheader("User-Agent", USER_AGENT)
        connection.putheader("Accept", "text/markdown, text/plain, text/x-markdown, */*")
        connection.putheader("Connection", "close")
        connection.endheaders()
        response = connection.getresponse()
        status = response.status
        if status in {301, 302, 303, 307, 308}:
            location = _redirect_location(response.getheader("Location") or "")
            return _RemoteResponse(status, location, "", "")
        if status != 200:
            raise TaskImportUpstream(f"Remote server returned HTTP {status}.")
        content_type = response.headers.get_content_type().lower()
        if content_type == "text/html" or not (
            content_type.startswith("text/")
            or content_type in {"application/octet-stream", "application/x-markdown"}
        ):
            raise TaskImportUpstream(
                f"That URL returned {content_type or 'an unknown content type'}, not markdown."
            )
        length_header = response.getheader("Content-Length")
        if length_header:
            try:
                length = int(length_header)
            except (TypeError, ValueError):
                length = None
            if length is not None and length > MAX_SOURCE_BYTES:
                raise TaskImportError("Remote markdown files are limited to 5 MB.")
        chunks: list[bytes] = []
        total = 0
        while True:
            if connection.sock is not None:
                connection.sock.settimeout(
                    min(URL_TIMEOUT, _remaining(deadline))
                )
            else:
                _remaining(deadline)
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SOURCE_BYTES:
                raise TaskImportError("Remote markdown files are limited to 5 MB.")
            chunks.append(chunk)
        raw = b"".join(chunks)
        charset = response.headers.get_content_charset() or "utf-8"
        try:
            text = raw.decode(charset, errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")
        return _RemoteResponse(200, "", text, _remote_filename(url, response.headers))
    finally:
        connection.close()


def fetch_url(url: str, *, allow_private: bool = False) -> Source:
    deadline = time.monotonic() + URL_TOTAL_TIMEOUT
    current = str(url or "").strip()
    text = ""
    name = ""
    for redirects in range(MAX_REDIRECTS + 1):
        _remaining(deadline)
        try:
            result = _request_once(
                current,
                allow_private=allow_private,
                deadline=deadline,
            )
        except TaskImportError:
            raise
        except (TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            raise TaskImportUpstream(f"Could not load that URL: {exc}") from exc
        if result.status in {301, 302, 303, 307, 308}:
            if not result.location:
                raise TaskImportUpstream(
                    f"Remote server returned HTTP {result.status} without a Location header."
                )
            if redirects >= MAX_REDIRECTS:
                raise TaskImportError("The URL redirected too many times.")
            # Resolve relative redirects first; the SSRF policy needs an
            # absolute URL before it can inspect scheme, host, and address.
            next_url = urljoin(current, result.location)
            try:
                _parse_remote_url(next_url, allow_private=allow_private, deadline=deadline)
            except TaskImportError:
                raise TaskImportUpstream("Redirect URL is not allowed.") from None
            current = next_url
            continue
        text = result.text
        name = result.name
        break
    else:
        raise TaskImportError("The URL redirected too many times.")

    text = _normalize_text(text)
    if not text.strip():
        raise TaskImportError("The remote markdown file is empty.")
    try:
        canonical = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise TaskImportError("The remote markdown file is not valid UTF-8 text.") from exc
    if len(canonical) > MAX_SOURCE_BYTES:
        raise TaskImportError("Remote markdown files are limited to 5 MB.")
    if len(text.splitlines()) > MAX_SOURCE_LINES:
        raise TaskImportError(f"Remote markdown files are limited to {MAX_SOURCE_LINES:,} lines.")
    return Source(
        text=text,
        name=name,
        hash=hashlib.sha256(canonical).hexdigest(),
        bytes=len(canonical),
    )


# -- parsing and rendering ---------------------------------------------------
def _excerpt(text: str, limit: int = 220) -> str:
    compact = re.sub(r"\s+", " ", text or "").strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


def _mode_label(tasks: list[ParsedTask], mode: str | None) -> str:
    requested = str(mode or "auto").lower()
    if requested not in {"auto", ""}:
        return requested
    if not tasks:
        return "auto"
    kind = tasks[0].kind or "auto"
    return {"heading": "sections"}.get(kind, kind)


def _parser_options(config: dict[str, Any], mode: str | None) -> dict[str, Any]:
    options = dict(config or {})
    if mode:
        options["mode"] = str(mode)
    return options


def preview_fingerprint(
    importer: Any,
    config: dict[str, Any],
    source: Source,
    mode: str | None = None,
) -> str:
    options = _parser_options(config, mode)
    payload = {
        "source": source.hash,
        "importer": str(getattr(importer, "id", "")),
        "version": str(getattr(importer, "version", "")),
        "options": {str(key): str(value) for key, value in sorted(options.items())},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(_PREVIEW_KEY, encoded, hashlib.sha256).hexdigest()


def parse_tasks(
    importer: Any,
    config: dict[str, Any],
    source: Source,
    mode: str | None = None,
) -> tuple[list[ParsedTask], list[str]]:
    """Public wrapper around the validated importer parse."""
    return _parse(importer, config, source, mode)


def step_key(task: ParsedTask) -> str:
    """Stable 16-char key for a task: sha256(title + '\\0' + body)[:16]."""
    payload = f"{task.title}\0{task.body}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _parse(
    importer: Any,
    config: dict[str, Any],
    source: Source,
    mode: str | None = None,
) -> tuple[list[ParsedTask], list[str]]:
    options = _parser_options(config, mode)
    try:
        importer.validate(options)
        result = importer.parse(source.text, filename=source.name, options=options)
    except Exception as exc:  # noqa: BLE001 - a plugin error is shown to the user
        raise TaskImportError(f"Importer failed: {exc}") from exc
    if not isinstance(result, list):
        raise TaskImportError("The importer returned an invalid task list.")

    warnings: list[str] = []
    raw_tasks = [task for task in result if isinstance(task, ParsedTask)]
    if len(raw_tasks) < len(result):
        warnings.append("Some importer results were not valid tasks and were ignored.")
    if len(raw_tasks) > MAX_TASKS:
        warnings.append(f"Only the first {MAX_TASKS} tasks were kept.")
        raw_tasks = raw_tasks[:MAX_TASKS]

    tasks: list[ParsedTask] = []
    for index, task in enumerate(raw_tasks):
        try:
            title = str(task.title or "").strip() or f"Task {index + 1}"
            body = str(task.body or "").strip("\n")
            start = max(1, int(task.start_line or index + 1))
            end = max(start, int(task.end_line or start))
        except (TypeError, ValueError) as exc:
            raise TaskImportError("The importer returned an invalid task.") from exc
        task.index = index
        cleaned_title = re.sub(r"[\x00-\x1f\x7f\s]+", " ", title).strip()
        task.title = (cleaned_title or f"Task {index + 1}")[:200]
        task.body = body
        task.start_line = start
        task.end_line = end
        task.kind = str(task.kind or "task")[:40]
        task.completed = bool(task.completed)
        task.section = re.sub(
            r"[\x00-\x1f\x7f\s]+", " ", str(task.section or "")
        ).strip()[:120]
        tasks.append(task)
    if not tasks:
        warnings.append(
            "No tasks were detected. Try a different detection mode or choose "
            "the whole-document mode."
        )
    return tasks, warnings


def preview(
    importer: Any,
    config: dict[str, Any],
    source: Source,
    mode: str | None = None,
) -> dict[str, Any]:
    tasks, warnings = _parse(importer, config, source, mode)
    completed = sum(1 for task in tasks if task.completed)
    return {
        "source": {
            "name": source.name,
            "hash": source.hash,
            "bytes": source.bytes,
            "lines": len(source.text.splitlines()),
        },
        "mode": _mode_label(tasks, mode),
        "preview_hash": preview_fingerprint(importer, config, source, mode),
        "tasks": [
            {
                "index": task.index,
                "title": task.title,
                "key": step_key(task),
                "kind": task.kind,
                "completed": task.completed,
                "start_line": task.start_line,
                "end_line": task.end_line,
                "section": task.section,
                "excerpt": _excerpt(task.body),
            }
            for task in tasks
        ],
        "completed": completed,
        "warnings": warnings,
    }


def _render_task(
    task: ParsedTask,
    source_name: str,
    position: int,
    total: int,
    options: dict[str, Any],
) -> str:
    lines = [f"# {task.title}", ""]
    include_source = options.get("include_source")
    if include_source is None or str(include_source).strip() == "":
        include_source = "1"
    if truthy(include_source):
        meta = (
            f"> Imported from `{source_name}` · task {position} of {total} · "
            f"source lines {task.start_line}–{task.end_line}"
        )
        if task.section:
            meta += f"\n> Section: {task.section}"
        lines.extend([meta, ""])
    if task.body:
        lines.extend([task.body, ""])
    return "\n".join(lines).rstrip() + "\n"


def render_task(
    task: ParsedTask,
    source_name: str,
    position: int,
    total: int,
    options: dict[str, Any],
) -> str:
    """Public wrapper for the existing task renderer."""
    return _render_task(task, source_name, position, total, options)


def _build_filename(
    source_name: str,
    task: ParsedTask,
    position: int,
    total: int,
    options: dict[str, Any],
) -> str:
    prefix = _slug(options.get("filename_prefix") or "", 20)
    if prefix == "task" and not (options.get("filename_prefix") or "").strip():
        prefix = ""
    source = _slug(Path(source_name).stem, 30)
    title = _slug(task.title, 40)
    width = max(2, len(str(total)))
    number = str(position).zfill(width)
    parts = [part for part in (prefix, source, number, title) if part]
    return sanitize_filename("-".join(parts) + ".md")


def _validate_selection(
    importer: Any,
    config: dict[str, Any],
    source: Source,
    *,
    indexes: Iterable[int],
    source_hash: str,
    preview_hash: str,
    mode: str | None,
    include_completed: bool | None,
) -> tuple[list[ParsedTask], list[ParsedTask]]:
    """Validate hashes/indexes exactly the way every add path must."""
    if not source_hash:
        raise TaskImportError("Preview the source before adding tasks.")
    if source_hash != source.hash:
        raise TaskImportConflict("The source changed since the preview. Preview it again.")
    expected_preview = preview_fingerprint(importer, config, source, mode)
    if not re.fullmatch(r"[0-9a-f]{64}", str(preview_hash or "")):
        raise TaskImportConflict("The preview is stale. Preview the source again.")
    if not hmac.compare_digest(preview_hash, expected_preview):
        raise TaskImportConflict("The preview is stale. Preview the source again.")
    tasks, _ = _parse(importer, config, source, mode)
    if not tasks:
        raise TaskImportError("No tasks were detected.")
    if include_completed is None:
        include_completed = truthy(config.get("include_completed"))
    if not isinstance(indexes, (list, tuple)):
        raise TaskImportError("Expected a list of task indexes.")
    requested: list[int] = []
    for value in indexes:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TaskImportError("Task indexes must be whole numbers.")
        requested.append(value)
    if not requested:
        raise TaskImportError("Select at least one task.")
    selected: list[ParsedTask] = []
    seen: set[int] = set()
    for index in requested:
        if index < 0 or index >= len(tasks):
            raise TaskImportError("One of the selected tasks no longer exists.")
        if index in seen:
            continue
        seen.add(index)
        task = tasks[index]
        if task.completed and not include_completed:
            raise TaskImportError(
                f"“{task.title}” is already completed. Enable “Include completed” first."
            )
        selected.append(task)
    return tasks, selected


def render_substeps_document(tasks: list[ParsedTask], source_name: str) -> str:
    """Render tasks as one markdown document that re-parses to the same tasks."""
    lines = [f"# {source_name} · {len(tasks)} tasks", ""]
    for task in tasks:
        mark = "x" if task.completed else " "
        lines.append(f"- [{mark}] {task.title}")
        body = str(task.body or "").strip("\n")
        if body:
            for line in body.split("\n"):
                lines.append(f"    {line}" if line else "    ")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def add(
    importer: Any,
    config: dict[str, Any],
    store: Any,
    directory: str | Path,
    source: Source,
    *,
    indexes: Iterable[int],
    source_hash: str,
    preview_hash: str,
    mode: str | None = None,
    enabled: bool = True,
    include_completed: bool | None = None,
    github_readonly: bool = False,
) -> list[dict[str, Any]]:
    tasks, selected = _validate_selection(
        importer,
        config,
        source,
        indexes=indexes,
        source_hash=source_hash,
        preview_hash=preview_hash,
        mode=mode,
        include_completed=include_completed,
    )

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    added: list[dict[str, Any]] = []
    queue_guard = getattr(store, "queue_lock", None)
    lock = queue_guard() if callable(queue_guard) else nullcontext()
    with lock:
        try:
            for task in selected:
                position = task.index + 1
                content = _render_task(task, source.name, position, len(tasks), config)
                filename = _build_filename(source.name, task, position, len(tasks), config)
                try:
                    data = content.encode("utf-8")
                except UnicodeEncodeError as exc:
                    raise TaskImportError(f"“{task.title}” is not valid UTF-8 text.") from exc
                if len(data) > MAX_SOURCE_BYTES:
                    raise TaskImportError(f"“{task.title}” is too large to save as a handoff.")
                path = write_text_unique(directory, filename, content)
                written.append(path)
                added.append(
                    {
                        "filename": path.name,
                        "title": task.title,
                        "index": task.index,
                    }
                )
            store.sync_queue(directory)
            if not enabled:
                for path in written:
                    store.set_enabled(path.name, False)
            if github_readonly:
                for path in written:
                    store.set_queue_github_readonly(path.name, True)
        except Exception:
            for path in written:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            # Reconcile even if sync_queue() never returned successfully: it
            # may have committed rows before failing, and files are gone now.
            try:
                store.sync_queue(directory)
            except Exception:
                pass
            raise
    return added


def add_substeps(
    importer: Any,
    config: dict[str, Any],
    store: Any,
    directory: str | Path,
    source: Source,
    *,
    indexes: Iterable[int],
    source_hash: str,
    preview_hash: str,
    mode: str | None = None,
    include_completed: bool | None = None,
    github_readonly: bool = False,
) -> dict[str, Any]:
    """Validate like add(), then write one combined handoff in steps mode."""
    _tasks, selected = _validate_selection(
        importer,
        config,
        source,
        indexes=indexes,
        source_hash=source_hash,
        preview_hash=preview_hash,
        mode=mode,
        include_completed=include_completed,
    )
    if str(getattr(importer, "id", "")) != "markdown-tasks":
        raise TaskImportError(
            "Only the Markdown Tasks importer supports combined step handoffs."
        )

    content = render_substeps_document(selected, source.name)
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise TaskImportError("The combined handoff is not valid UTF-8 text.") from exc
    if len(data) > MAX_SOURCE_BYTES:
        raise TaskImportError("The combined handoff is too large to save.")

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    filename = sanitize_filename(f"{Path(source.name).stem}-steps.md")
    queue_guard = getattr(store, "queue_lock", None)
    lock = queue_guard() if callable(queue_guard) else nullcontext()
    written: Path | None = None
    with lock:
        try:
            path = write_text_unique(directory, filename, content)
            written = path
            store.sync_queue(directory)
            store.set_queue_mode(
                path.name,
                "steps",
                importer="markdown-tasks",
                steps_mode="checkbox",
            )
            if github_readonly:
                store.set_queue_github_readonly(path.name, True)
        except Exception:
            if written is not None:
                try:
                    written.unlink(missing_ok=True)
                except OSError:
                    pass
            # Reconcile even if sync_queue() never returned successfully: it
            # may have committed rows before failing, and files are gone now.
            try:
                store.sync_queue(directory)
            except Exception:
                pass
            raise
    return {"filename": path.name, "tasks": len(selected)}
