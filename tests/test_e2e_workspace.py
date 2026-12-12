"""Playwright end-to-end test: import a repository into the workspace.

The app and the browser share the temp tree, so a local bare repository can be
imported through the Settings UI with a ``file://`` URL, then restored from the
temp backup it created.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(shutil.which("git") is None, reason="git is required"),
]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def _bare_repo(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    _git(source, "config", "user.email", "test@example.com")
    _git(source, "config", "user.name", "Test")
    (source / "README.md").write_text("hello\n", encoding="utf-8")
    _git(source, "add", ".")
    _git(source, "commit", "-q", "-m", "initial")
    bare = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(source), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare


def test_import_repository_round_trip(e2e_page):
    page = e2e_page.page
    tmp_path = e2e_page.tmp
    bare = _bare_repo(tmp_path)
    target = tmp_path / "repo"
    target.mkdir()
    (target / "old.txt").write_text("old\n", encoding="utf-8")

    page.goto(e2e_page.base)
    page.click("#tabSettings")
    url = page.locator("#workspaceRepoUrl")
    url.wait_for(state="visible")
    url.fill(f"file://{bare}")
    page.click("#workspaceImportBtn")

    page.wait_for_function(
        "() => (document.querySelector('#workspaceImportMeta').textContent || '').includes('Imported')",
        timeout=60_000,
    )
    assert (target / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert not (target / "old.txt").exists()
    page.wait_for_function(
        "(expected) => document.querySelector('[name=workdir]').value === expected",
        arg=str(target),
    )
    page.wait_for_function(
        "(expected) => document.querySelector('[name=workspace_root]').value === expected",
        arg=str(tmp_path),
    )

    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("[data-workspace-restore]").first.click()
    page.wait_for_function(
        "() => (document.querySelector('#workspaceImportMeta').textContent || '').includes('Restored')",
        timeout=60_000,
    )
    assert (target / "old.txt").read_text(encoding="utf-8") == "old\n"
