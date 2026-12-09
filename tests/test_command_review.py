"""Unit tests for the command-review service plugin.

The deterministic judge is the security-relevant core, so most cases pin its
allow / escalate / deny policy. Auto mode is tested against a fake manager that
records approval decisions; no real run is started.
"""
from __future__ import annotations

import importlib.util
import json
import queue
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN_PATH = (
    Path(__file__).resolve().parent.parent / "plugins" / "command-review" / "plugin.py"
)


@pytest.fixture
def review():
    name = "command_review_plugin_under_test"
    spec = importlib.util.spec_from_file_location(name, PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(name, None)


class FakeStore:
    def __init__(self, settings=None):
        self.settings = dict(settings or {})

    def get_settings(self):
        return dict(self.settings)

    def set_settings(self, updates):
        self.settings.update(updates)


class FakeManager:
    def __init__(self, snapshot=None):
        self.queue = queue.Queue()
        self.published = []
        self.decisions = []
        self._snapshot = snapshot or {
            "state": "idle", "run": None, "logs": [], "pending_approval": None
        }
        self.is_running = False

    def subscribe(self):
        return self.queue

    def unsubscribe(self, subscription):
        return None

    def snapshot(self):
        return self._snapshot

    def publish(self, event, data):
        self.published.append((event, data))

    def decide_approval(self, approval_id, decision):
        self.decisions.append((approval_id, decision))
        return True


def _ctx(manager, tmp_path, config=None, store=None):
    config = config or {}
    return SimpleNamespace(
        store=store or FakeStore({"workdir": str(tmp_path)}),
        manager=manager,
        config=config,
        data_dir=tmp_path,
        log=lambda text: None,
        retry_failed=lambda *args: None,
        current_config=lambda: config,
    )


def _service(review, ctx):
    service = review.SERVICE
    service._ctx = ctx
    return service


def _approval(command, approval_id="approval-1", item_id=5):
    return {
        "id": approval_id,
        "item_id": item_id,
        "tool_name": "run_command",
        "summary": command,
        "arguments": {"command": command},
    }


def _reviews(manager):
    return [data for event, data in manager.published if event == "review"]


# -- deterministic judge -------------------------------------------------------
class TestJudge:
    @pytest.mark.parametrize(
        "command",
        [
            "git status",
            "git log --oneline -5",
            "ls -la",
            "grep -n foo notes.md",
            "cat notes.md",
            "find . -name README.md",
            "pwd",
        ],
    )
    def test_read_only_commands_are_allowed(self, review, tmp_path, command):
        result = review.judge_command(command, workdir=tmp_path)
        assert result["decision"] == "allow", result
        assert result["source"] == "judge"

    @pytest.mark.parametrize(
        "command,expected",
        [
            ("cat /etc/passwd", "deny"),
            ("cat ../../secrets.txt", "deny"),
            ("cat .env", "deny"),
            ("sudo ls", "deny"),
            ("mkfs.ext4 /dev/sda", "deny"),
            ("rm -rf build", "escalate"),
            ("curl https://example.com", "escalate"),
            ("git push origin main", "escalate"),
            ("mytool --x", "escalate"),
            ("python script.py", "escalate"),
            ("ls | wc -l", "escalate"),
            ("echo $(whoami)", "escalate"),
            ("FOO=1 ls", "escalate"),
            ("cat ~/notes.txt", "escalate"),
            ("find . -name '*.py'", "escalate"),
            ("", "escalate"),
        ],
    )
    def test_risky_commands(self, review, tmp_path, command, expected):
        assert review.judge_command(command, workdir=tmp_path)["decision"] == expected

    def test_writes_escalate_by_default(self, review, tmp_path):
        assert review.judge_command("mkdir out", workdir=tmp_path)["decision"] == "escalate"

    def test_writes_allowed_when_enabled(self, review, tmp_path):
        result = review.judge_command(
            "mkdir out", workdir=tmp_path, allow_workdir_writes=True
        )
        assert result["decision"] == "allow"

    def test_write_outside_workdir_is_denied(self, review, tmp_path):
        result = review.judge_command(
            "mkdir /tmp/elsewhere", workdir=tmp_path, allow_workdir_writes=True
        )
        assert result["decision"] == "deny"

    def test_write_during_read_only_pass_escalates(self, review, tmp_path):
        result = review.judge_command(
            "touch notes.md", workdir=tmp_path, allow_workdir_writes=True, read_only=True
        )
        assert result["decision"] == "escalate"

    def test_build_commands_escalate_by_default(self, review, tmp_path):
        assert review.judge_command("pytest -q", workdir=tmp_path)["decision"] == "escalate"

    def test_build_commands_allowed_with_writes(self, review, tmp_path):
        result = review.judge_command(
            "pytest -q", workdir=tmp_path, allow_workdir_writes=True
        )
        assert result["decision"] == "allow"

    def test_collect_only_is_read_only(self, review, tmp_path):
        assert review.judge_command("pytest --collect-only", workdir=tmp_path)["decision"] == "allow"

    def test_package_install_is_network(self, review, tmp_path):
        assert review.judge_command("npm install", workdir=tmp_path)["decision"] == "escalate"

    def test_package_script_can_be_allowed_with_writes(self, review, tmp_path):
        result = review.judge_command(
            "npm test", workdir=tmp_path, allow_workdir_writes=True
        )
        assert result["decision"] == "allow"


# -- model verdict parsing ------------------------------------------------------
class TestModelParsing:
    def test_extracts_fenced_json(self, review):
        assert review._extract_json('```json\n{"risk": "low"}\n```') == {"risk": "low"}

    def test_extracts_json_from_prose(self, review):
        assert review._extract_json('Sure: {"a": 1} done') == {"a": 1}

    def test_rejects_garbage(self, review):
        assert review._extract_json("no json here") is None
        assert review._extract_json("[1, 2]") is None

    def test_clamp_falls_back(self, review):
        assert review._clamp("HIGH", {"high", "low"}, "low") == "high"
        assert review._clamp("nonsense", {"high", "low"}, "low") == "low"


# -- approval handling -----------------------------------------------------------
class TestApprovals:
    def test_advise_publishes_a_review(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(_approval("ls -la"), {"review_mode": "advise"})
        published = _reviews(manager)
        assert len(published) == 1
        assert published[0]["verdict"]["decision"] == "allow"
        assert service.status({})["reviewed"] == 1

    def test_off_publishes_nothing(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(_approval("ls -la"), {"review_mode": "off"})
        assert _reviews(manager) == []
        assert service.status({})["reviewed"] == 0

    def test_repeated_approval_event_is_ignored(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(_approval("ls -la"), {"review_mode": "advise"})
        service._on_approval(_approval("ls -la"), {"review_mode": "advise"})
        assert len(_reviews(manager)) == 1

    def test_auto_allows_proven_safe_command(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(
            _approval("ls -la"), {"review_mode": "auto", "auto_max_per_run": "10"}
        )
        assert manager.decisions == [("approval-1", "allow")]
        assert service.status({})["auto_allowed"] == 1

    def test_auto_respects_the_cap(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(
            _approval("ls -la"), {"review_mode": "auto", "auto_max_per_run": "0"}
        )
        assert manager.decisions == []
        assert _reviews(manager)

    def test_auto_denies_too_destructive(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(
            _approval("mkfs.ext4 /dev/sda"), {"review_mode": "auto", "auto_max_per_run": "10"}
        )
        assert manager.decisions == [("approval-1", "deny")]

    def test_auto_allows_writes_during_writable_pass(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(
            _approval("touch notes.md", approval_id="approval-w"),
            {
                "review_mode": "auto",
                "auto_max_per_run": "10",
                "allow_workdir_writes": "1",
            },
        )
        assert manager.decisions == [("approval-w", "allow")]

    def test_auto_holds_writes_during_read_only_pass(self, review, tmp_path):
        # The runner stamps approvals from a planning pass with read_only;
        # auto mode must not let a write through on that basis.
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        approval = _approval("touch notes.md", approval_id="approval-ro")
        approval["read_only"] = True
        service._on_approval(
            approval,
            {
                "review_mode": "auto",
                "auto_max_per_run": "10",
                "allow_workdir_writes": "1",
            },
        )
        assert manager.decisions == []
        published = _reviews(manager)
        assert published[0]["verdict"]["decision"] == "escalate"
        assert "read-only pass" in published[0]["verdict"]["reason"]

    def test_auto_does_not_allow_medium_confidence(self, review, tmp_path):
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(
            _approval("pytest -q"),
            {"review_mode": "auto", "auto_max_per_run": "10", "allow_workdir_writes": "1"},
        )
        assert manager.decisions == []
        assert _reviews(manager)

    def test_uncertain_commands_are_queued_for_the_model(self, review, tmp_path):
        service = _service(review, _ctx(FakeManager(), tmp_path))
        service._on_approval(_approval("mytool --x"), {"review_mode": "advise"})
        assert service._jobs.qsize() == 1

    def test_verdicts_are_audited(self, review, tmp_path):
        service = _service(
            review, _ctx(FakeManager(), tmp_path, config={"audit_verdicts": "1"})
        )
        judged = review.judge_command("ls -la", workdir=tmp_path)
        service._record_verdict(_approval("ls -la"), judged, "advise")
        lines = (tmp_path / "command-review-audit.jsonl").read_text(encoding="utf-8").splitlines()
        assert json.loads(lines[0])["action"] == "judged"

    def test_audit_can_be_disabled(self, review, tmp_path):
        service = _service(
            review, _ctx(FakeManager(), tmp_path, config={"audit_verdicts": "0"})
        )
        judged = review.judge_command("ls -la", workdir=tmp_path)
        service._record_verdict(_approval("ls -la"), judged, "advise")
        assert not (tmp_path / "command-review-audit.jsonl").exists()


# -- failure triage ---------------------------------------------------------------
class TestTriage:
    def _snapshot(self):
        item = {
            "id": 5, "filename": "build.md", "status": "failed", "parent_id": None,
            "step_index": 0, "exit_code": 1, "note": "exit 1", "title": "", "model": "",
            "started_at": "2026-12-07T10:00:00+00:00",
            "finished_at": "2026-12-07T10:01:00+00:00",
        }
        run = {
            "id": 3, "status": "failed", "items": [item], "engine": "local",
            "started_at": "2026-12-07T10:00:00+00:00",
            "finished_at": "2026-12-07T10:01:00+00:00",
        }
        logs = [
            {"item_id": 5, "text": "→ run_command · pytest -q", "ts": "2026-12-07T10:00:10+00:00"},
            {"item_id": 5, "text": "3 failed, 12 passed", "ts": "2026-12-07T10:00:50+00:00"},
        ]
        return {"state": "idle", "run": run, "logs": logs, "pending_approval": None}

    def test_failed_command_is_triaged(self, review, tmp_path):
        manager = FakeManager(self._snapshot())
        service = _service(review, _ctx(manager, tmp_path))
        item = self._snapshot()["run"]["items"][0]
        service._on_item({"item": item}, {"triage_failures": "1"})
        summary = service.status({})["last_triage"]
        assert "pytest -q" in summary["summary"]
        assert _reviews(manager)
        assert service._jobs.qsize() == 1

    def test_triage_can_be_disabled(self, review, tmp_path):
        manager = FakeManager(self._snapshot())
        service = _service(review, _ctx(manager, tmp_path))
        item = self._snapshot()["run"]["items"][0]
        service._on_item({"item": item}, {"triage_failures": "0"})
        assert service.status({})["last_triage"] is None

    def test_same_item_is_not_triaged_twice(self, review, tmp_path):
        manager = FakeManager(self._snapshot())
        service = _service(review, _ctx(manager, tmp_path))
        item = self._snapshot()["run"]["items"][0]
        config = {"triage_failures": "1"}
        service._on_item({"item": item}, config)
        service._on_item({"item": item}, config)
        assert service._jobs.qsize() == 1


# -- lifecycle ---------------------------------------------------------------------
class TestLifecycle:
    def test_start_is_idempotent_and_stop_joins_threads(self, review, tmp_path):
        service = review.SERVICE
        ctx = _ctx(FakeManager(), tmp_path)
        service.start(ctx)
        assert service.status({})["running"] is True
        assert service._monitor_thread.is_alive()
        service.start(ctx)
        service.stop()
        assert service.status({})["running"] is False
        assert service._monitor_thread is None

    def test_model_endpoint_prefers_configured_local_api(self, review, tmp_path):
        store = FakeStore(
            {
                "api_base_url": "http://127.0.0.1:1234",
                "api_model": "tiny",
                "api_key": "k",
            }
        )
        service = _service(review, _ctx(FakeManager(), tmp_path, store=store))
        url, model, key = service._model_endpoint({})
        assert url == "http://127.0.0.1:1234/v1/chat/completions"
        assert model == "tiny" and key == "k"

    def test_model_endpoint_falls_back_to_llama_port(self, review, tmp_path):
        store = FakeStore({"llama_port": "9090"})
        service = _service(review, _ctx(FakeManager(), tmp_path, store=store))
        url, model, key = service._model_endpoint({})
        assert url == "http://127.0.0.1:9090/v1/chat/completions"
        assert model == "local" and key == ""
