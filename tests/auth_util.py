"""Shared test helper for the control-channel authentication gate.

The real app issues operator sessions exactly one way: the one-time
first-run URL printed at startup.  Test fixtures mint a session the same
way an operator would — by visiting that URL once.  The Werkzeug test
client persists the resulting cookie, so one call authenticates the
client for its whole lifetime.
"""
from __future__ import annotations

from handoff_runner.web import auth  # noqa: F401  (re-exported for callers)


def authenticate(client, app_module) -> None:
    """Exchange the one-time bootstrap token so *client* holds a session."""
    control = app_module.control
    response = client.get(f"/first-run?{control.bootstrap_query()}")
    assert response.status_code == 302, (
        f"bootstrap exchange failed: {response.status_code} "
        f"{getattr(response, 'data', b'')[:200]!r}"
    )
