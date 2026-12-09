"""Flask API tests for the read-only step-preview endpoint.

The app reads its paths at import time, so the fixture patches ``config`` before
importing ``app`` and removes the module afterwards to keep other tests isolated.
"""
from __future__ import annotations

import hashlib
import re
import sys

import pytest

from auth_util import authenticate

CHECKBOX_DOC = """# Plan

- [ ] First task
  Details for the first task.
- [ ] Second task
  Details for the second task.
"""

KEY_RE = re.compile(r"^[0-9a-f]{16}$")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from handoff_runner import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module

    handoffs = tmp_path / "handoffs"
    handoffs.mkdir(parents=True, exist_ok=True)
    app_module.store.set_settings(
        {
            "handoff_dir": str(handoffs),
            "workdir": str(tmp_path),
            "engine": "preview",
        }
    )
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, handoffs
    sys.modules.pop("app", None)


def _write(handoffs, name, content):
    path = handoffs / name
    path.write_text(content, encoding="utf-8")
    return path


def test_checkbox_document_returns_one_task_per_checkbox_with_stable_keys(client):
    test_client, _app, handoffs = client
    _write(handoffs, "plan.md", CHECKBOX_DOC)
    before = sorted(p.name for p in handoffs.iterdir())

    response = test_client.get("/api/files/plan.md/steps")
    assert response.status_code == 200
    data = response.get_json()
    assert data["filename"] == "plan.md"
    assert data["mode"] == "checkbox"
    assert data["source"]["name"] == "plan.md"
    assert data["source"]["bytes"] == len(CHECKBOX_DOC.encode("utf-8"))
    assert data["source"]["lines"] == len(CHECKBOX_DOC.splitlines())
    assert data["source"]["hash"] == hashlib.sha256(
        CHECKBOX_DOC.encode("utf-8")
    ).hexdigest()
    assert data["preview_hash"]
    assert data["completed"] == 0
    assert data["warnings"] == []
    assert [task["title"] for task in data["tasks"]] == ["First task", "Second task"]
    assert [task["index"] for task in data["tasks"]] == [0, 1]
    assert data["tasks"][0]["start_line"] >= 1
    for task in data["tasks"]:
        assert KEY_RE.match(task["key"])

    # The endpoint is read-only: no files were created or renamed.
    assert sorted(p.name for p in handoffs.iterdir()) == before


def test_same_document_previewed_twice_returns_same_keys(client):
    test_client, _app, handoffs = client
    _write(handoffs, "plan.md", CHECKBOX_DOC)
    first = test_client.get("/api/files/plan.md/steps").get_json()
    second = test_client.get("/api/files/plan.md/steps").get_json()
    assert [task["key"] for task in first["tasks"]] == [
        task["key"] for task in second["tasks"]
    ]
    assert first["preview_hash"] == second["preview_hash"]


def test_editing_a_task_changes_its_key(client):
    test_client, _app, handoffs = client
    path = _write(handoffs, "plan.md", CHECKBOX_DOC)
    first = test_client.get("/api/files/plan.md/steps").get_json()
    keys_before = [task["key"] for task in first["tasks"]]

    # Edit only the first task's title; the second task must keep its key.
    path.write_text(
        CHECKBOX_DOC.replace("First task", "Renamed task"), encoding="utf-8"
    )
    second = test_client.get("/api/files/plan.md/steps").get_json()
    keys_after = [task["key"] for task in second["tasks"]]
    assert keys_after[0] != keys_before[0]
    assert keys_after[1] == keys_before[1]


def test_missing_file_returns_404(client):
    test_client, _app, _handoffs = client
    response = test_client.get("/api/files/nope.md/steps")
    assert response.status_code == 404
    assert response.is_json


def test_path_traversal_returns_400(client):
    test_client, _app, handoffs = client
    _write(handoffs, "plan.md", CHECKBOX_DOC)
    (handoffs.parent / "secret.md").write_text("- [ ] Secret\n", encoding="utf-8")
    response = test_client.get("/api/files/../secret.md/steps")
    assert response.status_code == 400
    assert response.is_json


def test_oversized_file_returns_400(client):
    test_client, _app, handoffs = client
    from handoff_runner import task_import

    _write(handoffs, "big.md", "x" * (task_import.MAX_SOURCE_BYTES + 1))
    response = test_client.get("/api/files/big.md/steps")
    assert response.status_code == 400
    assert response.is_json


def test_unknown_mode_returns_400(client):
    test_client, _app, handoffs = client
    _write(handoffs, "plan.md", CHECKBOX_DOC)
    response = test_client.get("/api/files/plan.md/steps?mode=bogus")
    assert response.status_code == 400
    assert response.is_json


def test_mode_query_parameter_is_respected(client):
    test_client, _app, handoffs = client
    _write(handoffs, "plan.md", CHECKBOX_DOC)
    data = test_client.get("/api/files/plan.md/steps?mode=checkbox").get_json()
    assert data["mode"] == "checkbox"
    data = test_client.get("/api/files/plan.md/steps?mode=document").get_json()
    assert data["mode"] == "document"
    assert len(data["tasks"]) == 1


def test_disabled_importer_still_previews(client):
    # Documented behavior: the step preview is read-only, so a disabled
    # importer plugin can still be previewed (only add/execute are gated).
    test_client, app_module, handoffs = client
    _write(handoffs, "plan.md", CHECKBOX_DOC)
    app_module.store.set_settings({"plugin.markdown-tasks.enabled": "0"})
    response = test_client.get("/api/files/plan.md/steps")
    assert response.status_code == 200
    assert len(response.get_json()["tasks"]) == 2


def test_missing_importer_returns_409(client):
    test_client, app_module, handoffs = client
    _write(handoffs, "plan.md", CHECKBOX_DOC)
    saved = app_module.registry.importers.pop("markdown-tasks")
    try:
        response = test_client.get("/api/files/plan.md/steps")
    finally:
        app_module.registry.importers["markdown-tasks"] = saved
    assert response.status_code == 409
    assert response.get_json()["error"] == (
        "The Markdown Tasks importer is not available."
    )


def test_source_from_text_enforces_limits():
    from handoff_runner import task_import

    with pytest.raises(task_import.TaskImportTooLarge):
        task_import.source_from_text("a" * (task_import.MAX_SOURCE_BYTES + 1))
    with pytest.raises(task_import.TaskImportTooLarge):
        task_import.source_from_text(
            "\n".join("line" for _ in range(task_import.MAX_SOURCE_LINES + 1))
        )
    with pytest.raises(task_import.TaskImportError):
        task_import.source_from_text("   \n  ")

    source = task_import.source_from_text("- [ ] Task\n", "plan.md")
    assert source.name == "plan.md"
    assert source.bytes == len("- [ ] Task\n".encode("utf-8"))
    assert source.hash == hashlib.sha256(b"- [ ] Task\n").hexdigest()
    assert task_import.source_from_text("- [ ] Task\n").name == "pasted.md"


def test_step_key_is_stable_and_content_bound():
    from handoff_runner import task_import
    from handoff_runner.plugin_api import ParsedTask

    def make(title, body):
        return ParsedTask(
            index=0, title=title, body=body, start_line=1, end_line=1
        )

    key = task_import.step_key(make("First task", "Details for the first task."))
    assert KEY_RE.match(key)
    assert key == task_import.step_key(
        make("First task", "Details for the first task.")
    )
    assert key != task_import.step_key(make("Renamed", "Details for the first task."))
    assert key != task_import.step_key(make("First task", "Edited body."))
    # Title and body are separated so swaps cannot collide.
    assert task_import.step_key(make("a\0b", "")) != task_import.step_key(
        make("a", "b")
    )
