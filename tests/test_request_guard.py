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


# -- host allowlist: LAN opt-in and IPv6 parsing (fix plan step 2) ----------

def _sign_in_for_host(test_client, app_module, host: str) -> None:
    """Exchange the current one-time token as a visitor arriving via `host`.

    The session cookie is host-only, exactly like a browser that opened the
    first-run link printed for that host, so per-host sign-in is the
    realistic way to test non-localhost Host values.
    """
    response = test_client.get(
        f"/first-run?{app_module.control.bootstrap_query()}",
        headers={"Host": host},
    )
    assert response.status_code == 302


def test_parse_host_header_variants():
    from handoff_runner.web import deployment

    parse = deployment.parse_host_header
    assert parse("localhost") == ("localhost", None)
    assert parse("localhost:8765") == ("localhost", "8765")
    assert parse("127.0.0.1:8765") == ("127.0.0.1", "8765")
    assert parse("[::1]") == ("::1", None)
    assert parse("[::1]:8765") == ("::1", "8765")
    assert parse("[fe80::1]:8765") == ("fe80::1", "8765")
    assert parse("::1") == ("::1", None)
    assert parse("evil.example") == ("evil.example", None)
    # Malformed input must not collapse to an empty (allowed) host.
    assert parse("[broken") == ("[broken", None)
    assert parse("") == ("", None)


def test_bracketed_ipv6_loopback_host_is_allowed(client):
    test_client, app_module = client
    for host in ("[::1]", "[::1]:8765"):
        _sign_in_for_host(test_client, app_module, host)
        response = test_client.get("/api/system", headers={"Host": host})
        assert response.status_code == 200, host


def test_bare_ipv6_loopback_host_is_allowed(client):
    test_client, app_module = client
    _sign_in_for_host(test_client, app_module, "::1")
    response = test_client.get("/api/system", headers={"Host": "::1"})
    assert response.status_code == 200


def test_unconfigured_lan_host_is_rejected_by_default(client):
    test_client, _app = client
    response = test_client.get("/api/system", headers={"Host": "192.168.1.50"})
    assert response.status_code == 400
    assert response.get_json()["error"] == "Forbidden host."


def test_configured_lan_hosts_are_allowed(client, monkeypatch):
    test_client, app_module = client
    monkeypatch.setenv(
        "HANDOFF_ALLOWED_HOSTS", "runner.lan,192.168.1.50,[fe80::123]:8765"
    )
    for host in ("runner.lan", "runner.lan:8765", "192.168.1.50", "[fe80::123]:8765"):
        _sign_in_for_host(test_client, app_module, host)
        assert test_client.get("/api/system", headers={"Host": host}).status_code == 200, host
    # A neighboring address on the same LAN is not approved; the guard
    # rejects before the session check, so no sign-in is needed.
    assert test_client.get("/api/system", headers={"Host": "192.168.1.51"}).status_code == 400
    assert test_client.get("/api/system", headers={"Host": "[fe80::456]"}).status_code == 400


def test_allow_host_flag_is_allowed(client):
    test_client, app_module = client
    from handoff_runner.web import deployment

    deployment.configure(["nas.local"])
    try:
        for host in ("nas.local", "NAS.Local:9000"):
            _sign_in_for_host(test_client, app_module, host)
            assert test_client.get("/api/system", headers={"Host": host}).status_code == 200, host
        assert test_client.get("/api/system", headers={"Host": "other.local"}).status_code == 400
    finally:
        deployment.configure()


def test_configured_lan_hostname_works_end_to_end_with_auth(client, monkeypatch):
    test_client, app_module = client
    monkeypatch.setenv("HANDOFF_ALLOWED_HOSTS", "runner.lan")
    _sign_in_for_host(test_client, app_module, "runner.lan")
    # An Origin matching the configured hostname passes the CSRF check; the
    # empty selection then fails as a normal validation error, not a 403.
    response = test_client.post(
        "/api/run/start",
        json={"filenames": []},
        headers={"Host": "runner.lan", "Origin": "http://runner.lan"},
    )
    assert response.status_code == 400


def test_expected_origins_env_restricts_origin(client, monkeypatch):
    test_client, _app = client
    monkeypatch.setenv("HANDOFF_EXPECTED_ORIGINS", "http://localhost:9999")
    # Same deployment, but not one of the configured expected origins.
    response = test_client.post(
        "/api/run/start",
        json={},
        headers={"Origin": "http://localhost"},
    )
    assert response.status_code == 403
    assert response.get_json()["error"] == "Forbidden origin."


def test_host_spoofing_is_not_authentication(client):
    _test_client, app_module = client
    # A fresh client with no session cookie: an allowed Host value passes the
    # host guard but does not mint or imply a session.
    with app_module.app.test_client() as fresh:
        response = fresh.get("/api/system", headers={"Host": "127.0.0.1"})
    assert response.status_code == 401


# -- loopback URL generation (fix plan step 2) -------------------------------

def test_loopback_browser_host_mapping():
    from handoff_runner.web import deployment

    assert deployment.loopback_browser_host("0.0.0.0") == "127.0.0.1"
    assert deployment.loopback_browser_host("") == "127.0.0.1"
    assert deployment.loopback_browser_host("::") == "::1"
    assert deployment.loopback_browser_host("127.0.0.1") == "127.0.0.1"
    assert deployment.loopback_browser_host("::1") == "::1"


def test_ipv6_bootstrap_url_is_bracketed(client):
    _test_client, app_module = client
    url = app_module.control.bootstrap_url("::1", 8765)
    assert url.startswith("http://[::1]:8765/first-run?bootstrap=")


# -- compose regression -------------------------------------------------------

def test_compose_publishes_loopback_only():
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / "compose.yaml").read_text(encoding="utf-8")
    mappings = re.findall(r'^\s*-\s*"([^"]+)"', text, re.MULTILINE)
    assert mappings, "no quoted port mappings found in compose.yaml"
    for mapping in mappings:
        assert ":" in mapping, mapping
        published = mapping.split(":")[0]
        assert published == "127.0.0.1", (
            f"compose.yaml publishes {mapping!r}; the default must stay loopback-only"
        )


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


def test_env_block_values_are_redacted_from_log_text(client):
    _test_client, app_module = client
    from handoff_runner.runner import _collect_secrets, _redact

    env = "GITHUB_PERSONAL_ACCESS_TOKEN=ghp_env_secret\nDEBUG=1"
    options = {"plugin_config": {"mcp-github": {"env": env}}}
    registry = app_module.registry
    original = registry.secret_keys
    registry.secret_keys = lambda: ["plugin.mcp-github.env"]  # type: ignore[method-assign]
    try:
        secrets = _collect_secrets(options, registry)
    finally:
        registry.secret_keys = original  # type: ignore[method-assign]

    assert env in secrets
    assert "ghp_env_secret" in secrets
    text = "env block=" + env + " token=ghp_env_secret"
    redacted = _redact(text, secrets)
    assert "ghp_env_secret" not in redacted


# -- permissions -------------------------------------------------------------
def test_database_and_data_dir_are_owner_only(client):
    _test_client, app_module = client
    db = app_module.config.DB_PATH
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    assert stat.S_IMODE(db.parent.stat().st_mode) == 0o700
