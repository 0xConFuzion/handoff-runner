"""Flask API tests for queue mode and model override endpoints.

The app reads its paths at import time, so the fixture patches ``config`` before
importing ``app`` and removes the module afterwards to keep other tests isolated.
"""
from __future__ import annotations

import sys

import pytest

from auth_util import authenticate

PLAN = "# Plan\n\n- [ ] First task\n- [ ] Second task\n"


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
        {"handoff_dir": str(handoffs), "workdir": str(tmp_path), "engine": "preview"}
    )
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, handoffs
    sys.modules.pop("app", None)


def _write(handoffs, name="plan.md", content=PLAN):
    path = handoffs / name
    path.write_text(content, encoding="utf-8")
    return path


def _rescan(test_client):
    response = test_client.post("/api/queue/rescan")
    assert response.status_code == 200
    return response.get_json()


def _file(data, filename="plan.md"):
    return next(item for item in data["files"] if item["filename"] == filename)


# -- mode --------------------------------------------------------------------
def test_mode_round_trip_and_payload_includes_it(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/mode",
        json={
            "filename": "plan.md",
            "mode": "steps",
            "importer": "markdown-tasks",
            "steps_mode": "checkbox",
        },
    )

    assert response.status_code == 200
    data = response.get_json()
    item = _file(data)
    assert item["mode"] == "steps"
    assert item["steps_importer"] == "markdown-tasks"
    assert item["steps_mode"] == "checkbox"
    entry = app_module.store.get_queue_entry("plan.md")
    assert entry["mode"] == "steps"
    assert entry["steps_importer"] == "markdown-tasks"
    assert entry["steps_mode"] == "checkbox"

    # Switching back updates only the mode and leaves the other fields alone.
    response = test_client.post(
        "/api/queue/mode", json={"filename": "plan.md", "mode": "single"}
    )
    assert response.status_code == 200
    item = _file(response.get_json())
    assert item["mode"] == "single"
    assert item["steps_importer"] == "markdown-tasks"
    assert item["steps_mode"] == "checkbox"


def test_mode_rejects_invalid_mode(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/mode", json={"filename": "plan.md", "mode": "batch"}
    )

    assert response.status_code == 400
    assert response.is_json
    assert app_module.store.get_queue_entry("plan.md")["mode"] == "single"


def test_unknown_file_returns_404(client):
    test_client, _app, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    for path, payload in (
        ("/api/queue/mode", {"filename": "ghost.md", "mode": "steps"}),
        ("/api/queue/model", {"filename": "ghost.md", "model": "gpt-5"}),
        ("/api/queue/github-readonly", {"filename": "ghost.md", "enabled": True}),
        (
            "/api/queue/step-model",
            {"filename": "ghost.md", "step_key": "a" * 16, "model": "gpt-5"},
        ),
    ):
        response = test_client.post(path, json=payload)
        assert response.status_code == 404
        assert response.get_json()["error"] == "Handoff not found in the queue."


def test_non_json_body_is_rejected(client):
    test_client, _app, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/mode", data="not json", content_type="application/json"
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "Expected a JSON object."

    # A JSON array is not an object either.
    response = test_client.post("/api/queue/model", json=["plan.md", "gpt-5"])
    assert response.status_code == 400
    assert response.get_json()["error"] == "Expected a JSON object."


def test_mode_rejects_unknown_importer(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/mode",
        json={"filename": "plan.md", "mode": "steps", "importer": "not-a-plugin"},
    )

    assert response.status_code == 400
    assert response.is_json
    entry = app_module.store.get_queue_entry("plan.md")
    assert entry["mode"] == "single"
    assert entry["steps_importer"] == "markdown-tasks"


def test_mode_rejects_unknown_steps_mode(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/mode",
        json={"filename": "plan.md", "mode": "steps", "steps_mode": "bogus"},
    )

    assert response.status_code == 400
    assert response.is_json
    assert app_module.store.get_queue_entry("plan.md")["steps_mode"] == "auto"


# -- github read-only ---------------------------------------------------------
def test_github_readonly_round_trip(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/github-readonly", json={"filename": "plan.md", "enabled": True}
    )
    assert response.status_code == 200
    assert _file(response.get_json())["github_readonly"] is True
    assert app_module.store.get_queue_entry("plan.md")["github_readonly"] is True

    response = test_client.post(
        "/api/queue/github-readonly", json={"filename": "plan.md", "enabled": False}
    )
    assert response.status_code == 200
    assert _file(response.get_json())["github_readonly"] is False
    assert app_module.store.get_queue_entry("plan.md")["github_readonly"] is False


def test_github_readonly_requires_a_boolean(client):
    test_client, _app, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/github-readonly", json={"filename": "plan.md", "enabled": "yes"}
    )
    assert response.status_code == 400
    assert response.is_json


# -- models -------------------------------------------------------------------
def test_model_set_strip_and_clear(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/model", json={"filename": "plan.md", "model": "  gpt-5  "}
    )
    assert response.status_code == 200
    assert _file(response.get_json())["model"] == "gpt-5"
    assert app_module.store.get_queue_entry("plan.md")["model"] == "gpt-5"

    response = test_client.post(
        "/api/queue/model", json={"filename": "plan.md", "model": ""}
    )
    assert response.status_code == 200
    assert _file(response.get_json())["model"] == ""
    assert app_module.store.get_queue_entry("plan.md")["model"] == ""


def test_model_length_limit(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/model", json={"filename": "plan.md", "model": "m" * 200}
    )
    assert response.status_code == 200
    assert app_module.store.get_queue_entry("plan.md")["model"] == "m" * 200

    response = test_client.post(
        "/api/queue/model", json={"filename": "plan.md", "model": "m" * 201}
    )
    assert response.status_code == 400
    assert app_module.store.get_queue_entry("plan.md")["model"] == "m" * 200

    response = test_client.post(
        "/api/queue/model", json={"filename": "plan.md", "model": 123}
    )
    assert response.status_code == 400


# -- step models --------------------------------------------------------------
def test_step_model_set_merge_and_clear(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)
    first_key = "a" * 16
    second_key = "b" * 16

    response = test_client.post(
        "/api/queue/step-model",
        json={"filename": "plan.md", "step_key": first_key, "model": "model-a"},
    )
    assert response.status_code == 200
    assert response.get_json()["steps"] == {
        first_key: {"model": "model-a", "engine": ""}
    }

    response = test_client.post(
        "/api/queue/step-model",
        json={"filename": "plan.md", "step_key": second_key, "model": "model-b"},
    )
    assert response.status_code == 200
    assert response.get_json()["steps"] == {
        first_key: {"model": "model-a", "engine": ""},
        second_key: {"model": "model-b", "engine": ""},
    }
    assert _file(response.get_json())["step_models"] == {
        first_key: {"model": "model-a", "engine": ""},
        second_key: {"model": "model-b", "engine": ""},
    }

    response = test_client.post(
        "/api/queue/step-model",
        json={"filename": "plan.md", "step_key": first_key, "model": ""},
    )
    assert response.status_code == 200
    assert response.get_json()["steps"] == {
        second_key: {"model": "model-b", "engine": ""}
    }
    assert app_module.store.get_queue_entry("plan.md")["step_models"] == {
        second_key: {"model": "model-b", "engine": ""}
    }


def test_step_model_rejects_invalid_key(client):
    test_client, app_module, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    for bad in ("", "abc", "A" * 16, "g" * 16, "a" * 15, "a" * 17):
        response = test_client.post(
            "/api/queue/step-model",
            json={"filename": "plan.md", "step_key": bad, "model": "gpt-5"},
        )
        assert response.status_code == 400
        assert response.is_json

    assert app_module.store.get_queue_entry("plan.md")["step_models"] == {}


def test_retry_endpoint_reruns_only_the_failed_step(client):
    test_client, app_module, handoffs = client
    path = _write(handoffs)
    _rescan(test_client)
    app_module.store.set_queue_mode("plan.md", "steps")

    from handoff_runner import task_import

    importer = app_module.registry.importer("markdown-tasks")
    source = task_import.source_from_text(
        path.read_text(encoding="utf-8"), "plan.md"
    )
    tasks, _ = task_import.parse_tasks(
        importer, {"include_completed": "0"}, source, None
    )
    keys = [task_import.step_key(task) for task in tasks]

    run_id, parents = app_module.store.create_run(
        template="retry", workdir=str(handoffs.parent), filenames=["plan.md"]
    )
    children = app_module.store.add_run_steps(
        run_id,
        parents[0]["id"],
        [
            {"title": "First task", "step_key": keys[0]},
            {"title": "Second task", "step_key": keys[1]},
        ],
    )
    app_module.store.update_run_item(parents[0]["id"], status="failed")
    app_module.store.update_run_item(children[0]["id"], status="success")
    app_module.store.update_run_item(children[1]["id"], status="failed")

    response = test_client.post(
        "/api/run/retry",
        json={"run_id": run_id, "item_ids": [children[1]["id"]]},
    )
    assert response.status_code == 202
    snapshot = response.get_json()

    import time

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if app_module.manager.snapshot()["state"] == "idle":
            break
        time.sleep(0.01)

    new_run = app_module.store.get_run(snapshot["run"]["id"], include_logs=False)
    retried = [item for item in new_run["items"] if item["parent_id"] is not None]
    assert [item["step_key"] for item in retried] == [keys[1]]
    assert [item["title"] for item in retried] == ["Second task"]


def test_retry_endpoint_rejects_an_unknown_run(client):
    test_client, _app, _handoffs = client
    response = test_client.post(
        "/api/run/retry", json={"run_id": 999, "item_ids": [1]}
    )
    assert response.status_code == 404
    assert response.is_json


def test_step_model_rejects_an_unknown_engine(client):
    test_client, _app, handoffs = client
    _write(handoffs)
    _rescan(test_client)

    response = test_client.post(
        "/api/queue/step-model",
        json={
            "filename": "plan.md",
            "step_key": "a" * 16,
            "model": "gpt-5",
            "engine": "not-an-engine",
        },
    )
    assert response.status_code == 400
    assert response.is_json


def test_queue_payload_keeps_step_models_as_an_object(client):
    test_client, _app, handoffs = client
    _write(handoffs)
    _rescan(test_client)
    key = "c" * 16

    response = test_client.post(
        "/api/queue/step-model",
        json={"filename": "plan.md", "step_key": key, "model": "gpt-5"},
    )

    item = _file(response.get_json())
    assert isinstance(item["step_models"], dict)
    assert item["step_models"] == {key: {"model": "gpt-5", "engine": ""}}

    rescan = _rescan(test_client)
    item = _file(rescan)
    assert isinstance(item["step_models"], dict)
    assert item["step_models"] == {key: {"model": "gpt-5", "engine": ""}}


# -- run guardrails ----------------------------------------------------------
def test_run_start_dedupes_duplicate_filenames(client, monkeypatch):
    test_client, _app, handoffs = client
    _write(handoffs)
    _rescan(test_client)
    from handoff_runner.web.routes import runs as runs_module

    captured = {}
    original = runs_module.deps.manager.start

    def fake_start(names, options, **kwargs):
        captured["names"] = list(names)
        raise runs_module.RunnerError("stop here")

    monkeypatch.setattr(runs_module.deps.manager, "start", fake_start)
    response = test_client.post(
        "/api/run/start", json={"filenames": ["plan.md", "plan.md", "plan.md"]}
    )
    assert response.status_code == 409
    assert captured["names"] == ["plan.md"]


def test_run_start_rejects_too_many_handoffs(client, monkeypatch):
    test_client, _app, handoffs = client
    _write(handoffs)
    _rescan(test_client)
    from handoff_runner.web.routes import runs as runs_module

    monkeypatch.setattr(runs_module, "MAX_RUN_ITEMS", 1)
    response = test_client.post(
        "/api/run/start", json={"filenames": ["plan.md", "plan.md"]}
    )
    # Duplicates collapse to one name, so this is allowed.
    assert response.status_code != 400
    _write(handoffs, "second.md")
    _rescan(test_client)
    response = test_client.post(
        "/api/run/start", json={"filenames": ["plan.md", "second.md"]}
    )
    assert response.status_code == 400
    assert "limited to 1 handoffs" in response.get_json()["error"]
