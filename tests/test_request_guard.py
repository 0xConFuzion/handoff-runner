"""Regression tests for the request guard, security headers, and secret redaction."""
from __future__ import annotations

import stat
import sys

import pytest

from auth_util import authenticate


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
        yield test_client, app_module
    sys.modules.pop("app", None)


# -- request guard -----------------------------------------------------------
def test_foreign_origin_is_rejected_on_mutating_api(client):
    test_client, _app = client
    response = test_client.post(
        "/api/run/start",
        json={},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert response.get_json()["error"] == "Forbidden origin."


def test_local_origin_is_allowed(client):
    test_client, _app = client
    # The origin must name this exact deployment (scheme, host, port); the
    # test client's requests arrive with Host: localhost.
    response = test_client.post(
        "/api/run/start",
        json={"filenames": []},
        headers={"Origin": "http://localhost"},
    )
    # Empty selection is a validation error, not a CSRF rejection.
    assert response.status_code == 400


def test_local_origin_on_another_port_is_rejected(client):
    test_client, _app = client
    response = test_client.post(
        "/api/run/start",
        json={},
        headers={"Origin": "http://localhost:9999"},
    )
    assert response.status_code == 403
    assert response.get_json()["error"] == "Forbidden origin."


def test_local_ip_origin_for_a_different_host_is_rejected(client):
    test_client, _app = client
    response = test_client.post(
        "/api/run/start",
        json={},
        headers={"Origin": "http://127.0.0.1"},
    )
    assert response.status_code == 403
    assert response.get_json()["error"] == "Forbidden origin."


def test_form_content_type_is_rejected(client):
    test_client, _app = client
    response = test_client.post(
        "/api/run/start",
        data="x=1",
        content_type="application/x-www-form-urlencoded",
    )
    assert response.status_code == 415


def test_text_plain_is_rejected(client):
    test_client, _app = client
    response = test_client.post(
        "/api/run/start", data="x", content_type="text/plain"
    )
    assert response.status_code == 415


def test_bodyless_post_is_allowed(client):
    test_client, _app = client
    assert test_client.post("/api/queue/rescan").status_code == 200


def test_foreign_host_is_rejected(client):
    test_client, _app = client
    response = test_client.get("/api/system", headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert response.get_json()["error"] == "Forbidden host."


# -- headers and JSON errors -------------------------------------------------
def test_security_headers_are_present(client):
    test_client, _app = client
    headers = test_client.get("/").headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


def test_unknown_api_route_returns_json(client):
    test_client, _app = client
    response = test_client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.get_json()["error"] == "Not found."


def test_api_method_not_allowed_returns_json(client):
    test_client, _app = client
    response = test_client.patch("/api/settings", json={})
    assert response.status_code == 405
    assert response.get_json()["error"] == "Method not allowed."


# -- redaction ---------------------------------------------------------------
def test_secrets_are_redacted_from_log_text(client):
    test_client, app_module = client
    from handoff_runner.runner import _collect_secrets, _redact
    from handoff_runner.web import deps

    options = {"api_key": "sk-super-secret", "plugin_config": {"notifications": {"webhook": "https://hooks.example/abc123"}}}
    monkeypatch_registry = deps.registry
    original = monkeypatch_registry.secret_keys
    monkeypatch_registry.secret_keys = lambda: ["plugin.notifications.webhook"]  # type: ignore[method-assign]
    try:
        secrets = _collect_secrets(options, monkeypatch_registry)
    finally:
        monkeypatch_registry.secret_keys = original  # type: ignore[method-assign]
    assert "sk-super-secret" in secrets
    assert "https://hooks.example/abc123" in secrets
    text = "url=https://hooks.example/abc123 key=sk-super-secret"
    redacted = _redact(text, secrets)
    assert "abc123" not in redacted
    assert "sk-super-secret" not in redacted


# -- permissions -------------------------------------------------------------
def test_database_and_data_dir_are_owner_only(client):
    _test_client, app_module = client
    db = app_module.config.DB_PATH
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    assert stat.S_IMODE(db.parent.stat().st_mode) == 0o700
