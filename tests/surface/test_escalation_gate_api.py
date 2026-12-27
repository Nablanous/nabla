"""사람 에스컬레이션 게이트 HTTP 표면 시험 — `GET /api/runs/active` `asks` 와 approve/reject 선택지(resume · redirect · stop).

실제 실행 관리자 · 러너에 가짜 어댑터(`MockAdapter` - 모델 호출 0)를 꽂아 잰다.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend import run_asks, storage
from backend.executor.adapters.mock import MockAdapter

from _surface_helpers import client_for, make_surface_app, until_done, until_waiting

pytestmark = pytest.mark.human_api

VERIFIER_SCHEMA = {"verdict": "pass|fail", "feedback": "str", "failed_items": "list"}


def _fail(note: str, items: list[str]) -> str:
    return json.dumps({"verdict": "fail", "feedback": note, "failed_items": items})


def _pass(note: str = "passed") -> str:
    return json.dumps({"verdict": "pass", "feedback": note, "failed_items": []})


def _escalating_team(threshold: int = 2) -> dict[str, Any]:
    return {
        "meta": {"id": "esc-crew", "name": "Fix & Verify Team", "version": 1, "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "fixer", "model": {"id": "claude-code"}, "role": {"title": "Fixer"}, "role_prompt": "Fix issues"},
                {
                    "id": "verifier",
                    "model": {"id": "claude-code"},
                    "role": {"title": "Code Verifier"},
                    "role_prompt": "Verify the fix",
                    "output_contract": "structured_json",
                    "output_schema": dict(VERIFIER_SCHEMA),
                },
            ],
            "edges": [
                {"from": "fixer", "to": "verifier", "transfer": {"mode": "relay"}},
                {
                    "from": "verifier",
                    "to": "fixer",
                    "condition": "output.verdict != 'pass'",
                    "escalation": {"enabled": True, "max_consecutive_failures": threshold},
                    "transfer": {"mode": "relay"},
                },
            ],
            "parallel_groups": [],
            "final_output": "fixer",
        },
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


async def _asked(c, rid: str, node: str, tries: int = 300) -> dict[str, Any]:
    for _ in range(tries):
        runs = (await c.get("/api/runs/active")).json()["runs"]
        row = next((r for r in runs if r["run_id"] == rid), None)
        if row is not None and any(a["node"] == node and a["kind"] == "escalation" for a in row.get("asks") or []):
            return row
        await asyncio.sleep(0.01)
    raise AssertionError(f"escalation ask on {node} never appeared")


def _app_with_script(tmp_path, monkeypatch, scripted: dict[str, list[str]]):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    app = make_surface_app(tmp_path, monkeypatch)
    app.state.adapter_factory = lambda entry: MockAdapter(entry, scripted=scripted)
    return app


def test_open_asks_formats_escalation_without_leaking_context_path():
    node_states = {"verifier": {"state": "waiting", "reason": "awaiting_input", "iteration": 3}}
    events = [{
        "event": "approval_required",
        "node": "verifier",
        "iteration": 3,
        "prompt": "Failed verification 3 times in a row. Choose how to proceed.",
        "ask_id": "esc123456789",
        "edge": "verifier->fixer",
        "kind": "escalation",
        "context_preview": "Loop: verifier->fixer",
        "context_path": "/secret/local/path/gates/verifier-3.md",
        "context_chars": 21,
        "escalation": {
            "edge": "verifier->fixer",
            "checker": "verifier",
            "target": "fixer",
            "attempts": 3,
            "consecutive_failures": 3,
            "threshold": 3,
            "last_verdict": "fail",
            "last_evaluation": "Retry timeout still flakes under load.",
            "unresolved_issues": ["test_worker_timeout failed", "missing backoff cap"],
        },
    }]
    asks = run_asks.open_asks(node_states, events, nodes={"verifier": {"role": {"title": "Code Verifier"}}})
    assert len(asks) == 1
    ask = asks[0]
    assert ask["kind"] == "escalation"
    assert ask["role"] == "Code Verifier"
    assert "context_path" not in ask
    assert ask["escalation"]["attempts"] == 3
    assert ask["escalation"]["consecutive_failures"] == 3
    assert ask["escalation"]["last_verdict"] == "fail"
    assert ask["escalation"]["last_evaluation"] == "Retry timeout still flakes under load."
    assert ask["escalation"]["unresolved_issues"] == ["test_worker_timeout failed", "missing backoff cap"]


async def test_api_escalation_resume_and_redirect_validation(tmp_path, monkeypatch):
    app = _app_with_script(tmp_path, monkeypatch, {
        "fixer": ["v0", "v1", "v2", "v3"],
        "verifier": [
            _fail("init", ["err-0"]),
            _fail("first retry failed", ["err-1"]),
            _fail("second retry failed", ["err-1", "err-2"]),
            _pass("fixed"),
        ],
    })
    async with client_for(app) as c:
        rid = (await c.post("/api/runs", json={"query": "fix it", "structure": _escalating_team(3)})).json()["run_id"]
        await until_waiting(c, rid, "verifier")
        row = await _asked(c, rid, "verifier")
        [ask] = [a for a in row["asks"] if a["node"] == "verifier"]
        assert ask["kind"] == "escalation"
        assert ask["escalation"]["attempts"] == 3
        assert ask["escalation"]["last_verdict"] == "fail"
        assert "second retry failed" in ask["escalation"]["last_evaluation"]
        assert ask["escalation"]["unresolved_issues"] == ["err-1", "err-2"]

        # 잘못된 action 과 빈 redirect 지시는 400 으로 거절된다
        bad_action = await c.post(f"/api/runs/{rid}/nodes/verifier/approve", json={"action": "stop", "ask_id": ask["ask_id"]})
        assert bad_action.status_code == 400
        empty_redirect = await c.post(f"/api/runs/{rid}/nodes/verifier/approve", json={"action": "redirect", "text": "   ", "ask_id": ask["ask_id"]})
        assert empty_redirect.status_code == 400

        # Resume 으로 이어간다
        resumed = await c.post(f"/api/runs/{rid}/nodes/verifier/approve", json={"action": "resume", "ask_id": ask["ask_id"]})
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["action"] == "resume"

        # 같은 질문에 두 번째 답은 409(D575)
        dup = await c.post(f"/api/runs/{rid}/nodes/verifier/approve", json={"action": "resume", "ask_id": ask["ask_id"]})
        assert dup.status_code == 409

        final = await until_done(c, rid)
    assert final["status"] == "completed"
    assert final["loop_counts"]["verifier->fixer"] == 3


async def test_api_escalation_redirect_sends_direction_to_worker(tmp_path, monkeypatch):
    app = _app_with_script(tmp_path, monkeypatch, {
        "fixer": ["v0", "v1", "v2", "v3-redirected"],
        "verifier": [
            _fail("init", ["err-0"]),
            _fail("try 1", ["err-1"]),
            _fail("try 2", ["err-2"]),
            _pass("ok"),
        ],
    })
    async with client_for(app) as c:
        rid = (await c.post("/api/runs", json={"query": "fix it", "structure": _escalating_team(3)})).json()["run_id"]
        row = await _asked(c, rid, "verifier")
        ask_id = row["asks"][0]["ask_id"]
        resp = await c.post(
            f"/api/runs/{rid}/nodes/verifier/approve",
            json={"action": "redirect", "text": "Switch to token bucket rate limiter", "ask_id": ask_id},
        )
        assert resp.status_code == 200, resp.text
        final = await until_done(c, rid)
    assert final["status"] == "completed"
    fixer_runs = [e for e in final["node_executions"] if e["node"] == "fixer"]
    assert "Switch to token bucket rate limiter" in fixer_runs[-1]["prompt_composed"]


async def test_api_escalation_stop_halts_run_with_unresolved_record(tmp_path, monkeypatch):
    app = _app_with_script(tmp_path, monkeypatch, {
        "fixer": ["v0", "v1", "v2", "NEVER"],
        "verifier": [
            _fail("init", ["err-0"]),
            _fail("try 1", ["err-1"]),
            _fail("try 2", ["still broken"]),
            _pass("NEVER"),
        ],
    })
    async with client_for(app) as c:
        rid = (await c.post("/api/runs", json={"query": "fix it", "structure": _escalating_team(3)})).json()["run_id"]
        row = await _asked(c, rid, "verifier")
        ask_id = row["asks"][0]["ask_id"]
        bad_reject = await c.post(f"/api/runs/{rid}/nodes/verifier/reject", json={"action": "resume", "ask_id": ask_id})
        assert bad_reject.status_code == 400
        stopped = await c.post(f"/api/runs/{rid}/nodes/verifier/reject", json={"action": "stop", "ask_id": ask_id})
        assert stopped.status_code == 200, stopped.text
        assert stopped.json()["action"] == "stop"
        final = await until_done(c, rid)
    assert final["status"] == "stopped"
    assert final["loop_counts"]["verifier->fixer"] == 2
    assert final["outcome"]["unresolved"][0]["escalated"] is True
    assert final["outcome"]["unresolved"][0]["failed_items"] == ["still broken"]
