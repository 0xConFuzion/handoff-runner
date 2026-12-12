"""Real-container checks for the MCP tool sources and headless Chromium.

The host may not carry the same Node/Chromium setup as the shipped image, so
these run inside the actual Docker image (marked ``e2e``, like the sandbox
smoke test). They prove:

- Node.js and the globally installed MCP servers exist in the image,
- the Taskmanager and Playwright MCP servers complete a ``tools/list``
  handshake through the app's own :class:`McpToolSource`,
- headless Chromium launches and renders a page.

They skip when Docker is not available.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "handoff-runner-mcp-smoke:latest"


def _docker(*args: str, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    return _docker("info", "--format", "{{.ServerVersion}}").returncode == 0


@pytest.fixture(scope="module")
def image():
    if not _docker_available():
        pytest.skip("Docker is not available")
    build = _docker(
        "build", "-t", IMAGE, "-f", str(ROOT / "Dockerfile"), str(ROOT)
    )
    assert build.returncode == 0, f"docker build failed:\n{build.stderr[-2000:]}"
    yield IMAGE


def _last_line(result: subprocess.CompletedProcess) -> str:
    lines = [line for line in result.stdout.strip().splitlines() if line.strip()]
    assert lines, f"no output from docker run:\n{result.stderr[-2000:]}"
    return lines[-1]


def _mcp_tool_names(image: str, script: str) -> list[str]:
    result = _docker("run", "--rm", image, "python", "-c", script)
    assert result.returncode == 0, (
        f"MCP handshake failed:\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}"
    )
    names = json.loads(_last_line(result))
    assert isinstance(names, list) and names, f"no tools advertised: {names}"
    return names


@pytest.mark.e2e
def test_node_and_mcp_servers_present(image):
    result = _docker(
        "run",
        "--rm",
        image,
        "sh",
        "-c",
        "node --version && npx --version "
        "&& command -v playwright-mcp "
        "&& command -v mcp-shrimp-task-manager "
        "&& command -v context7-mcp",
    )
    assert result.returncode == 0, (
        f"missing runtime pieces:\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}"
    )


TASKMANAGER_HANDSHAKE = r"""
import json
from handoff_runner.agent.mcp import McpToolSource

source = McpToolSource(id="mcp-taskmanager", name="Taskmanager")
try:
    tools = source.list_tools(
        {"command": "mcp-shrimp-task-manager", "env": "DATA_DIR=/tmp/tasks", "timeout": "60"}
    )
finally:
    source.close()
print(json.dumps([str(tool.get("name")) for tool in tools]))
"""


@pytest.mark.e2e
def test_taskmanager_mcp_handshake(image):
    names = _mcp_tool_names(image, TASKMANAGER_HANDSHAKE)
    assert any("task" in name.lower() for name in names), names


PLAYWRIGHT_HANDSHAKE = r"""
import json
from handoff_runner.agent.mcp import McpToolSource

source = McpToolSource(id="mcp-playwright", name="Playwright")
try:
    tools = source.list_tools(
        {
            "command": "playwright-mcp",
            "args": "--headless --no-sandbox --isolated",
            "timeout": "120",
        }
    )
finally:
    source.close()
print(json.dumps([str(tool.get("name")) for tool in tools]))
"""


@pytest.mark.e2e
def test_playwright_mcp_handshake(image):
    names = _mcp_tool_names(image, PLAYWRIGHT_HANDSHAKE)
    assert any("browser" in name.lower() or "navigate" in name.lower() for name in names), names


CHROMIUM_SCRIPT = r"""
// playwright is a nested dependency of @playwright/mcp, so resolve it from
// there instead of relying on NODE_PATH finding a hoisted copy.
const path = require('path');
const root = path.join(process.env.PW_GLOBAL_ROOT || '', '@playwright/mcp');
const { chromium } = require(require.resolve('playwright', { paths: [root] }));
(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const page = await browser.newPage();
  await page.setContent('<title>chromium-ok</title><p>hello</p>');
  console.log(await page.title());
  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""


@pytest.mark.e2e
def test_headless_chromium_launches(image):
    result = _docker(
        "run",
        "--rm",
        "--shm-size=1g",
        "--security-opt",
        "seccomp:unconfined",
        image,
        "sh",
        "-c",
        'PW_GLOBAL_ROOT="$(npm root -g)" node -e "$0"',
        CHROMIUM_SCRIPT,
    )
    assert result.returncode == 0, (
        f"Chromium launch failed:\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}"
    )
    assert _last_line(result) == "chromium-ok"


@pytest.mark.e2e
def test_git_is_present(image):
    result = _docker("run", "--rm", image, "git", "--version")
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.startswith("git version")
