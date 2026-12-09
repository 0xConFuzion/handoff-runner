"""Environment filtering for subprocesses the app launches on demand.

Agent handoff commands get :func:`allowlisted_environ` through the runner.
Helper subprocesses spawned by the Flask process itself (model listings, the
llama.cpp server, the installer) must get the same treatment so the app's
own environment — API keys, cloud credentials, session material — never
leaks into a child that a handoff can steer.
"""
from __future__ import annotations

import os

# Environment variables a coding agent legitimately needs. Everything else in
# the parent environment (API keys, tokens, cloud credentials) is withheld.
ENV_ALLOWLIST = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "LC_ALL",
    "LC_CTYPE", "TERM", "COLORTERM", "TMPDIR", "TZ", "XDG_CONFIG_HOME",
    "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
    "VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "no_proxy",
)


def allowlisted_environ() -> dict[str, str]:
    """Return the parent environment filtered to the agent allowlist."""
    env: dict[str, str] = {}
    for key in ENV_ALLOWLIST:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    # Keep anything the user explicitly exported for handoffs.
    for key, value in os.environ.items():
        if key.startswith(("HANDOFF_", "OPENCODE_", "LLAMA_")):
            env[key] = value
    return env
