"""Real-container smoke test for the per-command sandbox boundary.

Unit tests exercise ``sandbox.wrap_command`` with mocked state; this test
builds the actual Docker image and runs the app's own sandbox code inside a
real container, proving the boundary end to end:

- the bubblewrap probe passes in the image (so confined runs are not
  refused by accident),
- a read-only (planning) wrap cannot create a workdir file,
- a code wrap can write the workdir but not a host bind-mounted data
  folder, not ``/``, and not the app's own code,
- the host bind mount reflects the same confinement as the container view.

It is marked ``e2e`` (like the Playwright suite, run with ``-m e2e``) and
skips when Docker is not available.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "handoff-runner-step3-smoke:latest"


def _docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=900,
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


# Runs inside the image as the unprivileged runner user (uid 1000). It
# exercises sandbox.wrap_command directly - the same call the runner makes
# per command - against a workdir and data folder bind-mounted from the
# host.
SMOKE_SCRIPT = r"""
import json
import subprocess
from pathlib import Path

from handoff_runner import sandbox

out = {}
out["in_container"] = sandbox.in_container()
out["bwrap_available"] = sandbox.bwrap_available()

workdir = Path("/work")
data = Path("/data")
assert workdir.is_dir() and data.is_dir()

def run(command, read_only):
    wrapped = sandbox.wrap_command(
        ["sh", "-c", command],
        workdir=workdir,
        engine="cli",
        tool="",
        read_only=read_only,
        protected_paths=[data],
    )
    if wrapped is None:
        import shutil
        binary = shutil.which("bwrap") or "bwrap"
        probe = subprocess.run(
            [binary, "--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev",
             "--proc", "/proc", "--", "/bin/true"],
            capture_output=True, text=True,
        )
        notes = []
        for key in ("apparmor_restrict_unprivileged_userns",
                    "unprivileged_userns_clone", "max_user_namespaces"):
            path = Path("/proc/sys/kernel") / key
            try:
                notes.append(f"{key}={path.read_text().strip()}")
            except OSError as exc:
                notes.append(f"{key}=<{exc}>")
        raise AssertionError(
            "wrap_command returned None in the container; "
            f"binary={binary} probe_rc={probe.returncode} "
            f"probe_err={probe.stderr.strip()[-400:]!r} "
            + " ".join(notes)
        )
    proc = subprocess.run(wrapped, capture_output=True, text=True, timeout=120)
    return proc.returncode, proc.stdout, proc.stderr

# 1. Planning pass: the workdir is mounted read-only.
rc, so, se = run("touch /work/pwn-planned && echo WROTE", read_only=True)
out["planning_rc"] = rc
out["planning_blocked"] = "WROTE" not in so
out["planning_file_in_container"] = Path("/work/pwn-planned").exists()
out["planning_stderr"] = se.strip()[:200]

# 2. Code pass: the workdir is writable...
rc, so, se = run("printf ok > /work/writable.txt", read_only=False)
out["code_rc"] = rc
out["code_file_in_container"] = Path("/work/writable.txt").exists()

# ...but the host data volume, the root, and the app code are not.
rc, so, se = run(
    "touch /data/pwn || echo DATA-BLOCKED; "
    "touch /pwn-root || echo ROOT-BLOCKED; "
    "touch /app/handoff_runner/pwn || echo APP-BLOCKED",
    read_only=False,
)
out["data_blocked"] = "DATA-BLOCKED" in so
out["data_file_in_container"] = Path("/data/pwn").exists()
out["root_blocked"] = "ROOT-BLOCKED" in so
out["root_file_in_container"] = Path("/pwn-root").exists()
out["app_blocked"] = "APP-BLOCKED" in so
out["app_file_in_container"] = Path("/app/handoff_runner/pwn").exists()

print(json.dumps(out))
"""


def _last_line(result: subprocess.CompletedProcess) -> str:
    lines = [line for line in result.stdout.strip().splitlines() if line.strip()]
    assert lines, f"no output from docker run:\n{result.stderr[-2000:]}"
    return lines[-1]


@pytest.mark.e2e
def test_default_seccomp_blocks_bwrap(image):
    """Why compose.yaml lifts seccomp: Docker's default profile blocks it."""
    result = _docker(
        "run",
        "--rm",
        IMAGE,
        "python",
        "-c",
        "from handoff_runner import sandbox; print(sandbox.bwrap_available())",
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert _last_line(result) == "False"


@pytest.mark.e2e
def test_container_sandbox_confines_commands(image, tmp_path):
    host_data = tmp_path / "host-data"
    host_data.mkdir()
    host_work = tmp_path / "host-work"
    host_work.mkdir()

    # --security-opt seccomp:unconfined mirrors compose.yaml; without it the
    # probe above fails and the app would refuse confined runs.
    result = _docker(
        "run",
        "--rm",
        "-v", f"{host_data}:/data",
        "-v", f"{host_work}:/work",
        "--security-opt",
        "seccomp:unconfined",
        IMAGE,
        "python",
        "-c",
        SMOKE_SCRIPT,
    )
    assert result.returncode == 0, (
        f"smoke script failed:\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}"
    )
    out = json.loads(_last_line(result))

    # The image is a container with a working bubblewrap.
    assert out["in_container"] is True
    assert out["bwrap_available"] is True

    # 1. A planning command cannot create a workdir file.
    assert out["planning_blocked"] is True
    assert out["planning_file_in_container"] is False
    assert not (host_work / "pwn-planned").exists()

    # 2. A code command writes the intended workdir (host sees it too).
    assert out["code_rc"] == 0
    assert out["code_file_in_container"] is True
    assert (host_work / "writable.txt").read_text(encoding="utf-8") == "ok"

    # 3. Nothing else is writable: host data volume, root, app code.
    assert out["data_blocked"] is True
    assert out["data_file_in_container"] is False
    assert not (host_data / "pwn").exists()
    assert out["root_blocked"] is True
    assert out["root_file_in_container"] is False
    assert out["app_blocked"] is True
    assert out["app_file_in_container"] is False


@pytest.mark.e2e
def test_probe_matrix(image):
    """TEMP diagnostics: which docker flags let bwrap work on this host."""
    import subprocess

    combos = [
        ("seccomp", ["--security-opt", "seccomp:unconfined"]),
        (
            "seccomp+apparmor",
            ["--security-opt", "seccomp:unconfined",
             "--security-opt", "apparmor=unconfined"],
        ),
        (
            "seccomp+cap_sys_admin",
            ["--security-opt", "seccomp:unconfined", "--cap-add", "SYS_ADMIN"],
        ),
        (
            "seccomp+apparmor+cap",
            ["--security-opt", "seccomp:unconfined",
             "--security-opt", "apparmor=unconfined", "--cap-add", "SYS_ADMIN"],
        ),
    ]
    script = (
        "bwrap --ro-bind / / --dev-bind /dev /dev --proc /proc -- /bin/true "
        "2>&1; echo rc=$?; unshare -Ur true 2>&1; echo unshare_rc=$?"
    )
    lines = []
    for setting in ("1", "0"):
        proc = subprocess.run(
            ["sudo", "sysctl", "-w",
             f"kernel.apparmor_restrict_unprivileged_userns={setting}"],
            capture_output=True, text=True,
        )
        lines.append(f"sysctl->{setting}: {proc.stdout.strip() or proc.stderr.strip()}")
        for name, opts in combos:
            result = _docker("run", "--rm", *opts, image, "sh", "-c", script)
            lines.append(f"  {name}: {result.stdout.strip()!r}")
    raise AssertionError("\n".join(lines))
