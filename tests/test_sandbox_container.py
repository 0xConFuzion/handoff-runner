"""Container detection and its effect on the sandbox.

In a container the container itself is the filesystem boundary, so the runner
skips bubblewrap and the UI hides its controls.
"""
from __future__ import annotations

from handoff_runner import sandbox


def _reset(monkeypatch, inside: bool = False) -> None:
    monkeypatch.setattr(sandbox, "_CONTAINER", {"checked": False, "inside": inside})


def test_in_container_is_cached(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setattr(sandbox, "_detect_container", lambda: True)
    assert sandbox.in_container() is True

    # The probe runs once; later calls use the cached answer.
    monkeypatch.setattr(sandbox, "_detect_container", lambda: False)
    assert sandbox.in_container() is True


def test_in_container_is_false_without_markers(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setattr(sandbox, "_detect_container", lambda: False)
    assert sandbox.in_container() is False
