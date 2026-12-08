"""Shared alert primitives for service plugins.

The watchdog *detects* problems and publishes :class:`Alert` payloads on the
app event bus (``RunManager.publish``); delivery plugins such as notifications
consume them. Keeping the schema and the small HTTP helpers here means both
sides agree without importing each other.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

ALERT_EVENT = "alert"
HTTP_USER_AGENT = "HandoffRunner/1.0"

SEVERITIES = {"info": 1, "warning": 2, "critical": 3}
LEVELS = {"errors": 3, "important": 2, "everything": 1}


# -- small value helpers -----------------------------------------------------
def truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def number(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def duration(start: Any, end: Any) -> str:
    a, b = parse_ts(start), parse_ts(end)
    if a is None or b is None:
        return ""
    seconds = max(0, int((b - a).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def severity_at_least(severity: str, level: str) -> bool:
    return SEVERITIES.get(severity, 1) >= LEVELS.get(level, 2)


# -- alert schema ------------------------------------------------------------
@dataclass
class Alert:
    rule: str
    severity: str
    title: str
    lines: list[str] = field(default_factory=list)
    key: str = ""
    run_id: int | None = None
    resolve: bool = False
    ts: str = field(default_factory=now_iso)

    def message(self) -> str:
        head = f"[{self.severity.upper()}] {self.title}"
        return "\n".join([head, *self.lines]) if self.lines else head

    def text(self, limit: int | None = None) -> str:
        message = self.message()
        if limit and len(message) > limit:
            return message[: limit - 1] + "…"
        return message

    def envelope(self) -> dict[str, Any]:
        """Structured payload for the generic webhook notifier."""
        return {
            "source": "handoff-runner",
            "rule": self.rule,
            "severity": self.severity,
            "title": self.title,
            "message": self.message(),
            "run_id": self.run_id,
            "ts": self.ts,
        }

    def to_payload(self) -> dict[str, Any]:
        """JSON-safe shape put on the event bus."""
        return {
            "rule": self.rule,
            "severity": self.severity,
            "title": self.title,
            "lines": list(self.lines),
            "key": self.key,
            "run_id": self.run_id,
            "resolve": self.resolve,
            "ts": self.ts,
        }

    @classmethod
    def from_payload(cls, payload: Any) -> "Alert | None":
        if not isinstance(payload, dict) or not payload.get("rule"):
            return None
        severity = str(payload.get("severity") or "info")
        if severity not in SEVERITIES:
            severity = "info"
        lines = payload.get("lines")
        return cls(
            rule=str(payload.get("rule")),
            severity=severity,
            title=str(payload.get("title") or payload.get("rule")),
            lines=[str(line) for line in lines] if isinstance(lines, list) else [],
            key=str(payload.get("key") or ""),
            run_id=payload.get("run_id") if isinstance(payload.get("run_id"), int) else None,
            resolve=bool(payload.get("resolve")),
            ts=str(payload.get("ts") or now_iso()),
        )


# -- HTTP ----------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a webhook can never downgrade to plain HTTP."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = 10,
) -> int:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": HTTP_USER_AGENT,
            "Content-Type": "application/json",
            **(headers or {}),
        },
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(request, timeout=timeout) as response:
        response.read()
        return int(getattr(response, "status", 200) or 200)


def safe_error(exc: BaseException) -> str:
    """Describe an error without leaking the webhook URL or token."""
    if isinstance(exc, urllib.error.HTTPError):
        detail = ""
        try:
            raw = exc.read(2048)
            data = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(data, dict):
                message = " ".join(str(data.get("message") or "").split())[:160]
                code = data.get("code")
                if message:
                    detail = f": {message}"
                if code is not None:
                    detail += f" (code {code})"
        except Exception:  # noqa: BLE001 - the body is best effort
            detail = ""
        return f"HTTP {exc.code}{detail}"
    if isinstance(exc, urllib.error.URLError):
        return f"connection error ({type(exc.reason).__name__})"
    return type(exc).__name__


def check_url(value: str, label: str, allow_local_http: bool = False) -> None:
    parsed = urlparse(str(value or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{label} must be a full URL.")
    host = (parsed.hostname or "").lower()
    local = host in {"localhost", "127.0.0.1", "::1"} or host.startswith("127.")
    if parsed.scheme != "https" and not (allow_local_http and local):
        raise ValueError(f"{label} must use https:// (http:// is allowed only for localhost).")
