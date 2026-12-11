"""Shared harness for the Playwright end-to-end test files.

Each e2e test boots the *real* Flask app, but all of its state lives under
pytest's per-test temporary directory: the ``config`` path constants are
patched **before** ``app`` is imported, so the import-time ``Store``,
``RunManager`` and ``PluginRegistry`` never touch project data. The app is
served on a random ``127.0.0.1`` port by a daemon thread.

Two app flavours are available:

* ``e2e_app`` — the stock app; the plugin registry reads the bundled
  ``plugins/`` directory.
* ``e2e_app_temp`` — ``config.BASE_DIR`` is repointed at a temp directory
  whose ``plugins/`` holds copies of the bundled plugins plus a generated
  ``echo-tool`` provider plugin. The bundled plugins do not expose a
  "Configure" button (``opencode`` uses flat settings, ``plan-then-code``
  has no schema), so the plugin settings modal cannot be exercised without
  a plugin that has a ``config_schema``.

``e2e_page`` and ``e2e_page_temp`` additionally open headless Chromium and
hand out a page with a generous default timeout (a cold Chromium start can
be slow on a loaded VM).

Without the ``playwright`` package (or a Chromium build) the fixtures skip
instead of failing, so the unit suite stays runnable everywhere::

    .venv/bin/pytest -m e2e           # browser tests only
    .venv/bin/pytest -m "not e2e"     # unit tests only
"""
from __future__ import annotations

import shutil
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

# Never write __pycache__ into the project tree while the app imports
# production modules under patched paths.
sys.dont_write_bytecode = True

try:
    from playwright.sync_api import sync_playwright

    _HAVE_PLAYWRIGHT = True
except ImportError:  # pragma: no cover - exercised only without playwright
    _HAVE_PLAYWRIGHT = False

PAGE_TIMEOUT = 30_000


def _skip_without_playwright() -> None:
    if not _HAVE_PLAYWRIGHT:
        pytest.skip("playwright is not installed (python -m playwright install chromium)")


# -- the generated echo-tool plugin -----------------------------------------
#
# A minimal non-bundled provider with a config_schema, written into the
# temp plugins directory by the e2e_app_temp fixture.

ECHO_TOOL_PLUGIN_JSON = """\
{
  "id": "echo-tool",
  "name": "Echo tool",
  "version": "1.0.0",
  "api_version": 1,
  "kind": "provider",
  "entry": "plugin.py",
  "description": "Logs a greeting taken from the plugin settings (e2e fixture plugin).",
  "enabled_by_default": true
}
"""

ECHO_TOOL_PLUGIN_PY = '''\
"""Generated provider plugin for the e2e suite (never shipped)."""
from __future__ import annotations

from handoff_runner.plugin_api import BaseProvider, ProviderContext, ProviderResult


class EchoToolProvider(BaseProvider):
    id = "echo-tool"
    name = "Echo tool"
    version = "1.0.0"
    description = "Logs a greeting from the plugin settings. No command is run."
    config_schema = [
        {"key": "greeting", "label": "Greeting", "type": "text"},
        {"key": "loud", "label": "LOUD", "type": "switch"},
    ]

    def label(self, options: dict) -> str:
        plugin_opts = (options.get("plugin_config") or {}).get(self.id) or {}
        return "Echo · " + str(plugin_opts.get("greeting") or "hi")

    def run(self, ctx, *, system_prompt: str = "", capture=None, read_only: bool = False) -> ProviderResult:
        plugin_opts = (ctx.options.get("plugin_config") or {}).get(self.id) or {}
        word = str(plugin_opts.get("greeting") or "hi")
        line = word.upper() if plugin_opts.get("loud") else word
        if capture is not None:
            capture.append(line + "\\n")
        ctx.log(line)
        return ProviderResult("success", 0)


PROVIDER = EchoToolProvider()
'''


def _write_echo_tool(plugins_dir: Path) -> None:
    folder = plugins_dir / "echo-tool"
    folder.mkdir(parents=True)
    (folder / "plugin.json").write_text(ECHO_TOOL_PLUGIN_JSON, encoding="utf-8")
    (folder / "plugin.py").write_text(ECHO_TOOL_PLUGIN_PY, encoding="utf-8")


# -- app boot ---------------------------------------------------------------


@contextmanager
def _boot_app(tmp_path: Path, monkeypatch, base_dir: Path | None = None):
    """Boot the app with temp-only paths and yield an app namespace.

    When ``base_dir`` is given, ``config.BASE_DIR`` is repointed there and a
    temp ``plugins/`` directory is built (bundled plugins + echo-tool), so
    the app's ``PluginRegistry()`` loads plugins from the temp tree.
    """
    _skip_without_playwright()

    from handoff_runner import config

    bundled_plugins = config.BASE_DIR / "plugins"

    # app.py reads these at import time; patch them before the import.
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")

    if base_dir is not None:
        plugins_dir = base_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        for name in ("opencode", "plan_then_code", "huggingface", "modelscope"):
            shutil.copytree(
                bundled_plugins / name,
                plugins_dir / name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        _write_echo_tool(plugins_dir)
        monkeypatch.setattr(config, "BASE_DIR", base_dir)

    # A second e2e test in the same process must re-run app's import-time
    # code against its own temp paths.
    sys.modules.pop("app", None)
    import app as app_module

    handoffs = config.HANDOFFS_DIR
    handoffs.mkdir(parents=True, exist_ok=True)
    (tmp_path / "models").mkdir(parents=True, exist_ok=True)

    # Keep every path the run touches inside the temp tree.
    app_module.store.set_settings(
        {"handoff_dir": str(handoffs), "workdir": str(tmp_path)}
    )

    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    thread = threading.Thread(
        target=server.serve_forever, daemon=True, name="hr-e2e-server"
    )
    thread.start()
    try:
        yield SimpleNamespace(
            url=f"http://127.0.0.1:{server.server_address[1]}",
            app=app_module,
            config=config,
            tmp=tmp_path,
            handoffs=handoffs,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        app_module.deps.stop_performance()
        app_module.manager.shutdown()
        sys.modules.pop("app", None)


@pytest.fixture()
def e2e_app(tmp_path, monkeypatch):
    """The real app on a random port; all state under tmp_path."""
    with _boot_app(tmp_path, monkeypatch) as app:
        yield app


@pytest.fixture()
def e2e_app_temp(tmp_path, monkeypatch):
    """e2e_app with the plugin registry pointed at a temp plugins dir."""
    with _boot_app(tmp_path, monkeypatch, base_dir=tmp_path / "app-home") as app:
        yield app


# -- browser ----------------------------------------------------------------


def _open_browser():
    playwright = sync_playwright().start()
    browser = playwright.chromium.launch(headless=True)
    # The app ships a strict CSP; the harness itself uses eval-based helpers
    # (wait_for_function with string predicates), so bypass CSP in tests.
    context = browser.new_context(bypass_csp=True)
    page = context.new_page()
    page.set_default_timeout(PAGE_TIMEOUT)
    return playwright, browser, page


def _sign_in(page, app_module, url: str) -> None:
    """Open the one-time first-run URL so the page holds the operator session.

    The browser is the operator; everything it loads afterwards carries the
    HttpOnly session cookie.  Tests that simulate an unauthenticated agent
    caller open their own fresh context instead.
    """
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    response = page.goto(app_module.control.bootstrap_url(parts.hostname, parts.port))
    assert response is not None and response.ok, "bootstrap exchange failed"
    # Leave the page at about:blank so each test's goto is a real navigation
    # (init scripts, hash-only gotos, ...) exactly as before sessions existed.
    page.goto("about:blank")


@pytest.fixture()
def e2e_page(e2e_app):
    """e2e_app plus a headless Chromium page.

    Namespace: page, base (URL), app (module), config, tmp, handoffs.
    """
    playwright, browser, page = _open_browser()
    try:
        _sign_in(page, e2e_app.app, e2e_app.url)
        yield SimpleNamespace(
            page=page,
            base=e2e_app.url,
            app=e2e_app.app,
            config=e2e_app.config,
            tmp=e2e_app.tmp,
            handoffs=e2e_app.handoffs,
        )
    finally:
        browser.close()
        playwright.stop()


@pytest.fixture()
def e2e_page_temp(e2e_app_temp):
    """e2e_page with the temp-plugins app variant."""
    playwright, browser, page = _open_browser()
    try:
        _sign_in(page, e2e_app_temp.app, e2e_app_temp.url)
        yield SimpleNamespace(
            page=page,
            base=e2e_app_temp.url,
            app=e2e_app_temp.app,
            config=e2e_app_temp.config,
            tmp=e2e_app_temp.tmp,
            handoffs=e2e_app_temp.handoffs,
        )
    finally:
        browser.close()
        playwright.stop()


# -- small page helpers -------------------------------------------------------


def wait_for_terminal(page, text: str, timeout: int = PAGE_TIMEOUT) -> None:
    """Wait until the runner terminal shows ``text``."""
    page.wait_for_function(
        "(text) => {"
        " const el = document.querySelector('#terminal');"
        " return !!el && el.innerText.includes(text);"
        "}",
        arg=text,
        timeout=timeout,
    )


