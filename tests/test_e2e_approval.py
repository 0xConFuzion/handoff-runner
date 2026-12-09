"""Playwright end-to-end tests for the local tool-loop approval flow.

A scripted OpenAI-compatible server emits a ``write_file`` tool call and then
a final answer.  The real app runs the Local API provider, so the approval
banner comes from the runner broker rather than a mock.
"""
from __future__ import annotations

import json

import pytest

from conftest import wait_for_terminal
from tests.agent_mock_server import MockOpenAIServer, delta, fragment

pytestmark = pytest.mark.e2e


def _write_turn(path: str, content: str) -> list[dict]:
    return [
        delta(
            tool_calls=[
                fragment(
                    0,
                    call_id="call_1",
                    name="write_file",
                    arguments=json.dumps({"path": path, "content": content}),
                )
            ],
            finish_reason="tool_calls",
        )
    ]


def _command_turn(command: str) -> list[dict]:
    return [
        delta(
            tool_calls=[
                fragment(
                    0,
                    call_id="call_1",
                    name="run_command",
                    arguments=json.dumps({"command": command}),
                )
            ],
            finish_reason="tool_calls",
        )
    ]


def _final_turn(text: str) -> list[dict]:
    return [delta(content=text)]


def _seed_api(app, server: MockOpenAIServer, workdir) -> None:
    app.store.set_settings(
        {
            "engine": "api",
            "api_base_url": server.base_url,
            "api_model": "test-model",
            "api_temperature": "0",
            "workdir": str(workdir),
            "sandbox_runs": "0",
            "backup_before_run": "0",
            "plan_then_code": "0",
            "tool_approval_mode": "auto_safe",
            "local_max_steps": "5",
            "per_file_timeout": "60",
        }
    )


def _prepare(e2e_page):
    workdir = e2e_page.tmp / "work"
    workdir.mkdir(exist_ok=True)
    handoff = e2e_page.handoffs / "approval.md"
    handoff.write_text("# Approval check\nCreate out.txt.\n", encoding="utf-8")
    return workdir, handoff


def test_approval_allow_writes_the_file(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    workdir, _handoff = _prepare(e2e_page)
    with MockOpenAIServer(
        [_write_turn("out.txt", "hello from the model"), _final_turn("Created out.txt.")],
        mode="sse",
    ) as server:
        _seed_api(app, server, workdir)
        page.goto(e2e_page.base)
        page.wait_for_selector(
            '.queue-item[data-filename="approval.md"]', state="visible"
        )

        page.click("#globalRunBtn")
        page.wait_for_selector("#approvalBanner:not([hidden])")
        assert "write_file" in page.locator("#approvalTitle").inner_text()
        assert "out.txt" in page.locator("#approvalArgs").inner_text()

        page.click("#approvalAllowBtn")
        page.wait_for_selector("#runPill.is-success")
        wait_for_terminal(page, "Created out.txt.")

    assert (workdir / "out.txt").read_text(encoding="utf-8") == "hello from the model"
    last = app.store.last_run()
    assert last["status"] == "success"


def test_approval_allow_runs_a_command(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    workdir, _handoff = _prepare(e2e_page)
    with MockOpenAIServer(
        [
            _command_turn("printf hello > cmd.txt"),
            _final_turn("Ran the command."),
        ],
        mode="sse",
    ) as server:
        _seed_api(app, server, workdir)
        page.goto(e2e_page.base)
        page.wait_for_selector(
            '.queue-item[data-filename="approval.md"]', state="visible"
        )

        page.click("#globalRunBtn")
        page.wait_for_selector("#approvalBanner:not([hidden])")
        assert "run_command" in page.locator("#approvalTitle").inner_text()
        assert "printf hello" in page.locator("#approvalArgs").inner_text()

        page.click("#approvalAllowBtn")
        page.wait_for_selector("#runPill.is-success")
        wait_for_terminal(page, "Ran the command.")

    assert (workdir / "cmd.txt").read_text(encoding="utf-8") == "hello"
    last = app.store.last_run()
    assert last["status"] == "success"


def test_approval_deny_leaves_the_workspace_untouched(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    workdir, _handoff = _prepare(e2e_page)
    with MockOpenAIServer(
        [
            _write_turn("denied.txt", "should not exist"),
            _final_turn("I did not write the file."),
        ],
        mode="sse",
    ) as server:
        _seed_api(app, server, workdir)
        page.goto(e2e_page.base)
        page.wait_for_selector(
            '.queue-item[data-filename="approval.md"]', state="visible"
        )

        page.click("#globalRunBtn")
        page.wait_for_selector("#approvalBanner:not([hidden])")
        page.click("#approvalDenyBtn")
        page.wait_for_selector("#runPill.is-failed")
        wait_for_terminal(page, "I did not write the file.")

    assert not (workdir / "denied.txt").exists()
    last = app.store.last_run()
    assert last["status"] == "failed"
    notes = " ".join(item.get("note") or "" for item in last["items"])
    assert "denied" in notes.lower()


def _model_review_response(payload: dict) -> dict:
    """One json-mode response: a model review as the completion body."""
    return {
        "choices": [{"message": {"content": json.dumps(payload)}}]
    }


def test_review_verdicts_track_the_pending_approval(e2e_page):
    """Judge and model verdicts appear on the matching approval card only.

    Approval 1 (``printf hello > cmd.txt``) is escalated by the judge and
    the delayed local-model verdict then updates the same card.  Approval 2
    (``dd``) is denied by the judge; the first approval's model verdict must
    never leak onto its card.  The service row shows review health and the
    triage without exposing command text.
    """
    page, app = e2e_page.page, e2e_page.app
    workdir = e2e_page.tmp / "work"
    workdir.mkdir(exist_ok=True)
    handoff = e2e_page.handoffs / "approval.md"
    handoff.write_text(
        "# Review check\nCreate cmd.txt, then stop.\n", encoding="utf-8"
    )
    agent = MockOpenAIServer(
        [
            _command_turn("printf hello > cmd.txt"),
            _command_turn("dd if=/dev/zero of=big.img bs=1M count=1"),
            _final_turn("Stopped before dd ran."),
        ],
        mode="sse",
    )
    model = MockOpenAIServer(
        [
            [
                _model_review_response(
                    {
                        "decision": "allow",
                        "confidence": "high",
                        "risk": "low",
                        "reason": "one small file inside the workdir",
                        "authorization": "neutral",
                        "correctness": "ok",
                    }
                )
            ],
            [
                _model_review_response(
                    {
                        "real": True,
                        "severity": "warning",
                        "summary": "denied by the operator before it ran",
                        "category": "expected",
                    }
                )
            ],
        ],
        mode="json",
        delay=1.5,
    )
    with agent, model:
        _seed_api(app, agent, workdir)
        app.store.set_settings(
            {
                "plugin.command-review.enabled": "1",
                "plugin.command-review.model_url": model.base_url,
            }
        )
        app.deps.apply_service_state()
        page.goto(e2e_page.base)
        page.wait_for_selector(
            '.queue-item[data-filename="approval.md"]', state="visible"
        )

        page.click("#globalRunBtn")
        page.wait_for_selector("#approvalBanner:not([hidden])")
        assert "run_command" in page.locator("#approvalTitle").inner_text()
        assert "printf hello" in page.locator("#approvalArgs").inner_text()
        verdict = page.locator("#approvalVerdict")

        # First the deterministic judge's verdict on the approval card...
        page.wait_for_function(
            "() => {"
            " const badge = document.querySelector('#approvalVerdictBadge');"
            " return !!badge && badge.textContent.includes('your call');"
            "}"
        )
        assert "unmodeled shell syntax" in verdict.inner_text()
        assert "deterministic judge" in verdict.inner_text()

        # ...then the delayed model verdict updates the same card.
        page.wait_for_function(
            "() => {"
            " const badge = document.querySelector('#approvalVerdictBadge');"
            " return !!badge && badge.textContent.includes('safe to allow');"
            "}"
        )
        assert "local model" in verdict.inner_text()
        assert "one small file inside the workdir" in verdict.inner_text()

        page.click("#approvalAllowBtn")

        # Second approval: its own verdict only — the first approval's
        # model verdict must not leak across.
        page.wait_for_function(
            "() => {"
            " const el = document.querySelector('#approvalArgs');"
            " return !!el && el.textContent.includes('dd if=/dev/zero');"
            "}"
        )
        page.wait_for_function(
            "() => {"
            " const badge = document.querySelector('#approvalVerdictBadge');"
            " return !!badge && badge.textContent.includes('do not run');"
            "}"
        )
        assert "safe to allow" not in verdict.inner_text()
        assert "dd is not auto-reviewable" in verdict.inner_text()

        page.click("#approvalDenyBtn")
        page.wait_for_selector("#runPill.is-failed")
        wait_for_terminal(page, "Stopped before dd ran.")

        # The service row shows review health and the model-enhanced
        # triage, without exposing command text.
        page.wait_for_function(
            "() => {"
            " const rows = document.querySelectorAll('#pluginServices .plugin-row');"
            " for (const row of rows) {"
            "   if (!row.textContent.includes('Command Review')) continue;"
            "   const line = row.querySelector('.plugin-status');"
            "   return !!line && line.textContent.includes('triage: warning expected');"
            " }"
            " return false;"
            "}"
        )
        text = page.locator(
            "#pluginServices .plugin-row", has_text="Command Review"
        ).locator(".plugin-status").inner_text()
        assert "Running" in text
        assert "2 reviewed" in text
        assert "model: ready" in text
        assert "last: deny (too_destructive risk, judge)" in text
        assert "triage: warning expected" in text
        assert "dd" not in text
        assert "printf" not in text

    assert (workdir / "cmd.txt").read_text(encoding="utf-8") == "hello"
    assert not (workdir / "big.img").exists()
    last = app.store.last_run()
    assert last["status"] == "failed"


def test_stop_while_approval_is_pending(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    workdir, _handoff = _prepare(e2e_page)
    with MockOpenAIServer(
        [_write_turn("never.txt", "nope"), _final_turn("Done.")],
        mode="sse",
    ) as server:
        _seed_api(app, server, workdir)
        page.goto(e2e_page.base)
        page.wait_for_selector(
            '.queue-item[data-filename="approval.md"]', state="visible"
        )

        page.click("#globalRunBtn")
        page.wait_for_selector("#approvalBanner:not([hidden])")
        page.click("#stopBtn")
        page.wait_for_selector("#approvalBanner", state="hidden")
        page.wait_for_selector("#runPill.is-cancelled")

    assert not (workdir / "never.txt").exists()
    last = app.store.last_run()
    assert last["status"] == "cancelled"
