"""Deployment Host/Origin policy for the control API.

The default deployment is loopback-only.  An operator who deliberately
exposes the app on a LAN adds the approved Host values (hostnames or IPs,
with or without a port) via ``--allow-host`` or ``HANDOFF_ALLOWED_HOSTS``.
Binding ``0.0.0.0`` or ``::`` on its own never widens the allowlist.

Origin validation compares the ``Origin`` header against the exact
deployment the request arrived at (scheme, host, and port) and, when
``HANDOFF_EXPECTED_ORIGINS`` is set, additionally requires the origin to be
one of the configured values.
"""
from __future__ import annotations

import os
from typing import Iterable

#: Host values that always pass the guard, on any deployment.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

ENV_ALLOWED_HOSTS = "HANDOFF_ALLOWED_HOSTS"
ENV_EXPECTED_ORIGINS = "HANDOFF_EXPECTED_ORIGINS"

# Hosts added through --allow-host for this process.
_extra_hosts: frozenset[str] = frozenset()


def configure(extra_hosts: Iterable[str] = ()) -> None:
    """Set the explicitly approved Host values for this deployment.

    Called once from the entry point with the ``--allow-host`` values.
    Replaces any previous value (the environment variable is read
    independently on every request).
    """
    global _extra_hosts
    _extra_hosts = frozenset(normalize_host(value) for value in extra_hosts if value.strip())


def parse_host_header(value: str) -> tuple[str, str | None]:
    """Split a ``Host`` header into ``(host, port)``.

    Honours bracketed IPv6 (``[::1]:8765``) and bare IPv6 literals
    (``::1``).  Malformed values are returned verbatim so the guard can
    reject them instead of collapsing them to an empty (allowed) host.
    """
    value = (value or "").strip()
    if not value:
        return "", None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return value, None
        host = value[1:end]
        rest = value[end + 1:]
        if rest == "":
            return host, None
        if rest.startswith(":"):
            return host, rest[1:]
        return value, None
    if value.count(":") == 1:
        host, port = value.split(":", 1)
        return host, port
    return value, None


def normalize_host(value: str) -> str:
    """Canonical form of a Host value for allowlist comparison."""
    host, _port = parse_host_header(value)
    return host.strip().lower()


def allowed_hosts() -> frozenset[str]:
    """Loopback hosts plus every explicitly approved Host value."""
    from_env = set()
    for raw in os.environ.get(ENV_ALLOWED_HOSTS, "").split(","):
        if raw.strip():
            from_env.add(normalize_host(raw))
    return LOOPBACK_HOSTS | _extra_hosts | from_env


def is_allowed_host(value: str) -> bool:
    return normalize_host(value) in allowed_hosts()


def origin_allowed(origin: str, secure: bool, request_host: str) -> bool:
    """True when ``origin`` names exactly this deployment.

    The origin must equal ``scheme://<request host>`` (scheme, host, and
    port).  When ``HANDOFF_EXPECTED_ORIGINS`` is set, the value must also
    be one of the configured origins.
    """
    scheme = "https" if secure else "http"
    candidate = f"{scheme}://{request_host}".lower()
    if origin.strip().lower() != candidate:
        return False
    configured = {
        raw.strip().lower()
        for raw in os.environ.get(ENV_EXPECTED_ORIGINS, "").split(",")
        if raw.strip()
    }
    if configured:
        return candidate in configured
    return True


def loopback_browser_host(bind: str) -> str:
    """A browser-openable loopback host for a bind address.

    ``0.0.0.0``/``""`` map to ``127.0.0.1`` and ``::`` maps to ``::1``
    (the caller brackets IPv6 hosts when building the URL).
    """
    bind = (bind or "").strip()
    if bind in ("", "0.0.0.0"):
        return "127.0.0.1"
    if bind == "::":
        return "::1"
    return bind
