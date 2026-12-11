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

    @pytest.mark.parametrize(
        "command",
        [
            # rg: preprocessor execution, any option position or = form.
            "rg --pre ./payload.sh pattern .",
            "rg --pre=sh pattern .",
            "rg pattern . --pre cmd",
            # git branch: ref creation, rename, deletion.
            "git branch -D topic",
            "git branch --force new",
            "git branch --move old new",
            "git branch topic",
            "git branch --edit-description topic",
            # git tag: creation and mutation; only listing forms are read-only.
            "git tag v1.2.3",
            "git tag -d old",
            "git tag -a v1 -m msg",
            "git tag --force v1",
            # git remote: every subcommand mutates or uses the network.
            "git remote remove origin",
            "git remote update",
            "git remote add origin https://example.com/x.git",
            "git remote show origin",
            # external diff / textconv execution on read subcommands.
            "git diff --textconv a.txt b.txt",
            "git diff --ext-diff a.txt b.txt",
            "git log --ext-diff --oneline",
            # sort: output redirection and compressor execution.
            "sort -o notes.txt notes.txt",
            "sort --output=notes.txt notes.txt",
            "sort -oFILE notes.txt",
            "sort notes.txt -o out.txt",
            "sort --compress-program=gzip out in",
            # find: write / execution / delete forms.
            "find . -fls listing.txt",
            "find . -fprint0 out.txt",
            "find . -okdir dir chmod 755 dir",
            "find . -delete",
            "find . -name x -fls out.txt",
            # jq: filter program loaded from a file.
            "jq -f filter.jq data.json",
            "jq -rf filter.jq data.json",
            "jq --from-file f.jq d.json",
            # diff: writing the result to a file.
            "diff --to-file out.txt a.txt b.txt",
            # date: setting the system clock.
            "date -s '2020-01-01'",
            "date --set=x",
        ],
    )
    def test_option_sensitive_read_only_commands_escalate(self, review, tmp_path, command):
        assert review.judge_command(command, workdir=tmp_path)["decision"] == "escalate"

    @pytest.mark.parametrize(
        "command",
        [
            "rg -uu pattern .",
            "git branch -a -v",
            "git branch --list main",
            "git branch --merged main",
            "git tag",
            "git tag -l v1",
            "git tag -n 2",
            "git tag --merged main",
            "git remote",
            "git remote -v",
            "git diff --no-ext-diff a.txt b.txt",
            "sort -n -r notes.txt",
            "find . -maxdepth 2 -type f -print",
            "find . -name a -o -name b",
            "jq -r '.a' data.json",
            "date -u +%s",
            "diff -u a.txt b.txt",
        ],
    )
    def test_read_only_option_variants_still_allowed(self, review, tmp_path, command):
        assert review.judge_command(command, workdir=tmp_path)["decision"] == "allow"

    def test_symlink_escaping_the_workdir_is_denied(self, review, tmp_path):
        outside = tmp_path.parent / f"outside-{tmp_path.name}.txt"
        outside.write_text("secret", encoding="utf-8")
        (tmp_path / "evil.txt").symlink_to(outside)
        assert review.judge_command("cat evil.txt", workdir=tmp_path)["decision"] == "deny"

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

    @pytest.mark.parametrize(
        "command",
        [
            "rg --pre ./payload.sh pattern .",
            "git branch -D topic",
            "git tag v1.2.3",
            "git remote remove origin",
            "git remote update",
            "sort -o notes.txt notes.txt",
            "find . -fls listing.txt",
            "jq -f filter.jq data.json",
            "diff --to-file out.txt a.txt b.txt",
            "date -s '2020-01-01'",
            "git diff --textconv a.txt b.txt",
            "sort --compress-program=gzip out in",
            "git branch --force new",
            "git tag -a v1 -m msg",
            "find . -okdir dir chmod 755 dir",
            "jq -rf filter.jq data.json",
            "sort -oFILE notes.txt",
            "git remote add origin https://example.com/x.git",
        ],
    )
    def test_auto_never_allows_option_sensitive_commands(self, review, tmp_path, command):
        # Auto mode must only act on proven-safe verdicts: these escalate
        # verdicts must never produce a decide_approval(..., "allow").
        manager = FakeManager()
        service = _service(review, _ctx(manager, tmp_path))
        service._on_approval(
            _approval(command), {"review_mode": "auto", "auto_max_per_run": "10"}
        )
        assert manager.decisions == []
        published = _reviews(manager)
        assert published[0]["verdict"]["decision"] == "escalate"
        assert published[0]["verdict"]["source"] == "judge"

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

    def test_triage_update_publishes_service_status(self, review, tmp_path):
        # The web client's service row relies on a forced status publish
        # after the triage summary changes, not on the 2 s throttle.
        manager = FakeManager(self._snapshot())
        service = _service(review, _ctx(manager, tmp_path))
        item = self._snapshot()["run"]["items"][0]
        service._on_item({"item": item}, {"triage_failures": "1"})
        statuses = [data for event, data in manager.published if event == "service"]
        assert statuses, "triage update must publish service status"
        assert "pytest -q" in statuses[-1]["status"]["last_triage"]["summary"]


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

    def test_model_endpoint_uses_local_api_when_it_is_the_active_engine(self, review, tmp_path):
        store = FakeStore(
            {
                "engine": "api",
                "api_base_url": "http://127.0.0.1:1234",
                "api_model": "tiny",
                "api_key": "k",
                "llama_port": "9090",
            }
        )
        service = _service(review, _ctx(FakeManager(), tmp_path, store=store))
        url, model, key = service._model_endpoint({})
        assert url == "http://127.0.0.1:1234/v1/chat/completions"
        assert model == "tiny" and key == "k"

    def test_model_endpoint_uses_llama_port_when_llama_is_active(self, review, tmp_path):
        # A configured Local API model must not win while llama.cpp is active.
        store = FakeStore(
            {
                "engine": "local",
                "api_base_url": "http://127.0.0.1:1234",
                "api_model": "tiny",
                "llama_port": "9090",
                "model_path": "/models/qwen.gguf",
            }
        )
        service = _service(review, _ctx(FakeManager(), tmp_path, store=store))
        url, model, key = service._model_endpoint({})
        assert url == "http://127.0.0.1:9090/v1/chat/completions"
        assert model == "qwen.gguf" and key == ""

    def test_model_endpoint_is_none_for_engines_without_a_chat_api(self, review, tmp_path):
        for engine in ("opencode", "cli", "preview"):
            store = FakeStore(
                {
                    "engine": engine,
                    "api_model": "tiny",
                    "api_base_url": "http://127.0.0.1:1234",
                }
            )
            service = _service(review, _ctx(FakeManager(), tmp_path, store=store))
            assert service._model_endpoint({}) is None

    def test_active_run_engine_and_item_model_win_over_settings(self, review, tmp_path):
        # The run snapshots its engine and per-item model; Settings may have
        # changed since. The review must question the model the run uses.
        snapshot = {
            "state": "running",
            "run": {
                "id": 7,
                "engine": "api",
                "items": [{"id": 5, "model": "override-model"}],
            },
            "logs": [],
            "pending_approval": None,
        }
        store = FakeStore(
            {
                "engine": "local",
                "api_base_url": "http://127.0.0.1:1234",
                "api_model": "settings-model",
                "llama_port": "9090",
            }
        )
        service = _service(
            review, _ctx(FakeManager(snapshot), tmp_path, store=store)
        )
        url, model, key = service._model_endpoint({}, item_id=5)
        assert url == "http://127.0.0.1:1234/v1/chat/completions"
        assert model == "override-model"

    def test_read_only_plan_approval_prefers_the_plan_model(self, review, tmp_path):
        snapshot = {
            "state": "running",
            "run": {"id": 7, "engine": "api", "items": [{"id": 5, "model": "code-model"}]},
            "logs": [],
            "pending_approval": None,
        }
        store = FakeStore(
            {
                "engine": "api",
                "api_base_url": "http://127.0.0.1:1234",
                "api_model": "settings-model",
                "api_plan_model": "plan-model",
                "plan_then_code": "1",
            }
        )
        service = _service(
            review, _ctx(FakeManager(snapshot), tmp_path, store=store)
        )
        assert service._model_endpoint({}, item_id=5, read_only=True)[1] == "plan-model"
        # The code pass still uses the run model.
        assert service._model_endpoint({}, item_id=5, read_only=False)[1] == "code-model"

    def test_ask_model_skips_engines_without_a_chat_api_and_says_why(self, review, tmp_path):
        store = FakeStore({"engine": "opencode", "opencode_model": "some-model"})
        service = _service(review, _ctx(FakeManager(), tmp_path, store=store))
        assert service._ask_model("prompt", 1.0, {}) is None
        status = service.status({})
        assert status["model"] == "unavailable"
        assert "opencode" in status["last_error"]

    def test_explicit_model_url_wins_and_names_the_active_model(self, review, tmp_path):
        store = FakeStore(
            {
                "engine": "api",
                "api_base_url": "http://127.0.0.1:1234",
                "api_model": "settings-model",
            }
        )
        service = _service(review, _ctx(FakeManager(), tmp_path, store=store))
        url, model, key = service._model_endpoint(
            {"model_url": "https://reviewer.example/v1"}
        )
        assert url == "https://reviewer.example/v1/chat/completions"
        assert model == "settings-model"


# -- delayed model verdicts ----------------------------------------------------
_MODEL_JSON = {
    "decision": "allow",
    "confidence": "high",
    "risk": "low",
    "reason": "the model reviewed it",
    "authorization": "neutral",
    "correctness": "ok",
}


class TestModelVerdicts:
    def _job(self, approval_id="approval-m1"):
        return {
            "kind": "approval",
            "approval_id": approval_id,
            "item_id": 5,
            "command": "mytool --x",
            "judged": None,
            "context": "",
        }

    def _service_with_model(self, review, tmp_path, snapshot, model_json=None):
        manager = FakeManager(snapshot)
        service = _service(review, _ctx(manager, tmp_path))
        service._ask_model = (
            lambda prompt, timeout, config, **kwargs: dict(model_json or _MODEL_JSON)
        )
        return manager, service

    @staticmethod
    def _running_snapshot(pending_id):
        return {
            "state": "running",
            "run": None,
            "logs": [],
            "pending_approval": {"id": pending_id} if pending_id else None,
        }

    def test_model_verdict_is_published_while_approval_is_pending(self, review, tmp_path):
        manager, service = self._service_with_model(
            review, tmp_path, self._running_snapshot("approval-m1")
        )
        service._run_model_job(self._job())
        events = _reviews(manager)
        assert [event["approval_id"] for event in events] == ["approval-m1"]
        assert events[0]["verdict"]["source"] == "model"
        assert events[0]["verdict"]["decision"] == "allow"
        assert service.status({})["model_verdicts"] == 1
        statuses = [data for event, data in manager.published if event == "service"]
        assert statuses and statuses[-1]["status"]["model_verdicts"] == 1

    def test_stale_model_verdict_is_dropped(self, review, tmp_path):
        # The human decided (or the run moved on) before the model answered:
        # the verdict must not be published and must not count.
        manager, service = self._service_with_model(
            review, tmp_path, self._running_snapshot("approval-next")
        )
        service._run_model_job(self._job("approval-m1"))
        assert _reviews(manager) == []
        assert service.status({})["model_verdicts"] == 0

    def test_model_verdict_is_dropped_when_nothing_is_pending(self, review, tmp_path):
        manager, service = self._service_with_model(
            review, tmp_path, self._running_snapshot(None)
        )
        service._run_model_job(self._job())
        assert _reviews(manager) == []
        assert service.status({})["model_verdicts"] == 0

    def test_model_too_destructive_verdict_is_downgraded_to_deny(self, review, tmp_path):
        manager, service = self._service_with_model(
            review,
            tmp_path,
            self._running_snapshot("approval-m1"),
            model_json={**_MODEL_JSON, "decision": "allow", "risk": "too_destructive"},
        )
        service._run_model_job(self._job())
        assert _reviews(manager)[0]["verdict"]["decision"] == "deny"

    def test_high_risk_allow_needs_explicit_authorization(self, review, tmp_path):
        manager, service = self._service_with_model(
            review,
            tmp_path,
            self._running_snapshot("approval-m1"),
            model_json={**_MODEL_JSON, "decision": "allow", "risk": "high"},
        )
        service._run_model_job(self._job())
        assert _reviews(manager)[0]["verdict"]["decision"] == "escalate"
