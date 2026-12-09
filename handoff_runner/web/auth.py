"""Browser-session authentication for the control API.

Handoff Runner is a single-user local administration tool, but the agent
processes it launches share the host network and can reach the app over
loopback.  The only way to obtain an authenticated session is the one-time
bootstrap URL that the operator reads from the terminal at startup.  That URL:

* is high-entropy and unguessable (``secrets.token_urlsafe``),
* is single-use — the token is rotated the moment it is consumed,
* is short-lived — it expires if nobody opens it within a few minutes,
* is never embedded in the HTML/JS payload, written to logs, handoffs, or
  process environment variables, or handed to agent subprocesses.

Exchanging it sets a server-side session cookie (HttpOnly, SameSite=Strict).
Every ``/api/*`` route — GET and mutating alike — and the SSE stream require
that session, so an unauthenticated loopback caller (for example a coding
agent running under bubblewrap) can neither read nor mutate the control API
and cannot mint its own session.
"""
from __future__ import annotations

import secrets
import threading
import time

COOKIE_NAME = "hr_session"
# Sessions slide: every authenticated request extends the window.
SESSION_TTL_SECONDS = 12 * 60 * 60
# A bootstrap URL nobody opens within this window is dead; restart the app
# to print a fresh one.
BOOTSTRAP_TTL_SECONDS = 10 * 60


class ControlChannel:
    """Owns the one-time bootstrap token and the browser sessions.

    One instance per app process; ``deps.initialize()`` recreates it so the
    test harness (which re-imports ``app`` per test) always gets a fresh
    token.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token = self._new_token()
        self._token_born = time.monotonic()
        self._sessions: dict[str, float] = {}

    @staticmethod
    def _new_token() -> str:
        return secrets.token_urlsafe(32)

    # -- bootstrap -------------------------------------------------------
    @property
    def bootstrap_token(self) -> str:
        with self._lock:
            return self._token

    def bootstrap_query(self) -> str:
        """``bootstrap=<token>`` for the current one-time URL."""
        return f"bootstrap={self.bootstrap_token}"

    def bootstrap_url(self, host: str, port: int) -> str:
        hostpart = f"[{host}]" if ":" in host else host
        return f"http://{hostpart}:{port}/first-run?{self.bootstrap_query()}"

    def consume_bootstrap(self, token: str | None) -> str | None:
        """Exchange a still-valid one-time token for a session id.

        Returns ``None`` when the token is wrong, stale, or already used.
        A consumed token is rotated, so each printed URL works exactly once.
        """
        if not token:
            return None
        with self._lock:
            if not secrets.compare_digest(token, self._token):
                return None
            if time.monotonic() - self._token_born > BOOTSTRAP_TTL_SECONDS:
                return None
            session_id = secrets.token_urlsafe(32)
            self._sessions[session_id] = time.monotonic()
            self._purge_locked()
            self._token = self._new_token()
            self._token_born = time.monotonic()
            return session_id

    # -- sessions --------------------------------------------------------
    def validate_session(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        now = time.monotonic()
        with self._lock:
            seen = self._sessions.get(session_id)
            if seen is None:
                return False
            if now - seen > SESSION_TTL_SECONDS:
                self._sessions.pop(session_id, None)
                return False
            self._sessions[session_id] = now  # sliding expiry
            return True

    def logout(self, session_id: str | None) -> None:
        if not session_id:
            return
        with self._lock:
            self._sessions.pop(session_id, None)

    def _purge_locked(self) -> None:
        now = time.monotonic()
        for stale in (
            sid
            for sid, seen in self._sessions.items()
            if now - seen > SESSION_TTL_SECONDS
        ):
            self._sessions.pop(stale, None)
