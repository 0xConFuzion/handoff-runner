"""Container detection and its effect on the sandbox.

Detection is cached and feeds the System card's diagnostics. It no longer
changes enforcement: the runner applies the same per-command bubblewrap
boundary inside a container as on the host (and refuses to run when the
boundary cannot be built), so the UI keeps the sandbox controls visible.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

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


def _sandbox_env(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    """Force a usable bwrap state, pretend to be in a container, make dirs."""
    binary = shutil.which("bwrap")
    if not binary:
        pytest.skip("bubblewrap is not installed")
    monkeypatch.setattr(
        sandbox, "_BWRAP", {"checked": True, "binary": binary, "usable": True}
    )
    monkeypatch.setattr(sandbox, "in_container", lambda: True)
    workdir = tmp_path / "work"
    workdir.mkdir()
    protected = tmp_path / "data"
    protected.mkdir()
    return workdir, protected


def test_wrap_is_built_inside_a_container(monkeypatch, tmp_path):
    workdir, protected = _sandbox_env(monkeypatch, tmp_path)
    argv = sandbox.wrap_command(
        ["true"],
        workdir=workdir,
        engine="cli",
        tool="",
        read_only=False,
        protected_paths=[protected],
    )
    assert argv is not None, "container detection must not skip the wrap"
    text = " ".join(argv)
    workdir_c = str(sandbox.canonical(workdir))
    protected_c = str(sandbox.canonical(protected))
    assert f"--bind {workdir_c} {workdir_c}" in text
    assert f"--ro-bind {protected_c} {protected_c}" in text


def test_read_only_wrap_is_built_inside_a_container(monkeypatch, tmp_path):
    workdir, protected = _sandbox_env(monkeypatch, tmp_path)
    argv = sandbox.wrap_command(
        ["true"],
        workdir=workdir,
        engine="cli",
        tool="",
        read_only=True,
        protected_paths=[protected],
    )
    assert argv is not None, "container detection must not skip the wrap"
    text = " ".join(argv)
    workdir_c = str(sandbox.canonical(workdir))
    protected_c = str(sandbox.canonical(protected))
    assert f"--ro-bind {workdir_c} {workdir_c}" in text
    assert f"--bind {workdir_c} {workdir_c}" not in text
    assert f"--ro-bind {protected_c} {protected_c}" in text
