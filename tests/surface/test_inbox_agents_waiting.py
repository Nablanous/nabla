"""Inbox 의 `Agents waiting for you`(TB4, D617) - 도는 run 이 사람을 기다리면 그 질문이 `GET /api/runs/active` 의 `asks` 로 서고, 사람이 답하면
그 답이 같은 run 의 하류 에이전트에게 가서 run 이 이어진다. 위임 Task 의 run 이면 Task 가 `waiting` 에서 이어 끝나고, 보드의 `run-<id>` 는 그 run 을 품은 일로 풀린다.

실제 실행 관리자 · 러너에 가짜 어댑터(`MockAdapter` - 모델 호출 0)로 잰다.
"""
from __future__ import annotations

import asyncio
import secrets
from typing import Any

import pytest

from backend import storage, tasks
from backend.runs_api import RunRequest
from backend.tasks_api import ServerRuns

from _surface_helpers import client_for, make_surface_app, until_done, until_waiting

pytestmark = pytest.mark.human_api


def _team(sid: str, nodes: list[dict], edges: list[dict], final: str) -> dict:
    return {
        "meta": {"id": sid, "name": "Ask crew", "version": 1, "status": "draft"},
        "graph": {"nodes": nodes, "edges": edges, "parallel_groups": [], "final_output": final},
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


def asking_team() -> dict:
    """planner → ask(사람 노드의 질문) → impl. 사람의 답이 impl 의 입력이 된다."""
    return _team("ask-crew", [
        {"id": "planner", "model": {"id": "claude-code"}, "role_prompt": "List two database options"},
        {"id": "ask", "kind": "human", "prompt": "Which database should we use?", "role": {"title": "Pick the database"}},
        {"id": "impl", "model": {"id": "claude-code"}, "role_prompt": "Build with the chosen database"},
    ], [
        {"from": "planner", "to": "ask", "transfer": {"mode": "relay"}},
        {"from": "ask", "to": "impl", "transfer": {"mode": "relay"}},
    ], "impl")


def gated_team() -> dict:
    """planner → impl, 엣지에 승인 게이트(D109) - 인계 검토."""
    return _team("review-crew", [
        {"id": "planner", "model": {"id": "claude-code"}, "role_prompt": "plan"},
        {"id": "impl", "model": {"id": "claude-code"}, "role_prompt": "do"},
    ], [{"from": "planner", "to": "impl", "transfer": {"mode": "relay"}, "approval": True}], "impl")


async def _active_row(c, rid: str) -> dict[str, Any]:
    for run in (await c.get("/api/runs/active")).json()["runs"]:
        if run["run_id"] == rid:
            return run
    raise AssertionError(f"run {rid} is not active")


async def _asked(c, rid: str, node: str, tries: int = 300) -> dict[str, Any]:
    """그 노드의 질문이 `asks` 에 설 때까지 - 기다림(`node_states`)과 질문 사건은 같은 차례에 선다."""
    for _ in range(tries):
        row = await _active_row(c, rid)
        hit = next((a for a in row.get("asks") or [] if a["node"] == node), None)
        if hit is not None:
            return row
        await asyncio.sleep(0.01)
    raise AssertionError(f"{node} never asked")


async def _event_ask_id(c, rid: str, node: str) -> str:
    events = (await c.get(f"/api/runs/{rid}/events", params={"since": 0})).json()["events"]
    return [e for e in events if e["event"] == "approval_required" and e.get("node") == node][-1]["ask_id"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)        # 위임 Task 파일(inbox/tasks)도 임시 뿌리에
    return make_surface_app(tmp_path, monkeypatch)


async def test_a_waiting_human_node_shows_its_question_and_the_answer_reaches_the_next_agent(app):
    async with client_for(app) as c:
        rid = (await c.post("/api/runs", json={"query": "Build the store", "structure": asking_team()})).json()["run_id"]
        await until_waiting(c, rid, "ask")
        row = await _asked(c, rid, "ask")
        [ask] = [a for a in row["asks"] if a["node"] == "ask"]
        assert (ask["kind"], ask["role"], ask["question"], ask["edge"]) == ("question", "Pick the database", "Which database should we use?", None)
        assert ask["ask_id"] == await _event_ask_id(c, rid, "ask")
        assert ask["handoff"] and ask["handoff_chars"] >= len(ask["handoff"])          # 앞 에이전트(planner)가 넘긴 것의 앞부분
        assert row["task_id"] is None and row["chat_session_id"] is None
        assert "context_path" not in ask
        answered = await c.post(f"/api/runs/{rid}/nodes/ask/approve", json={"text": "Use Postgres", "ask_id": ask["ask_id"]})
        assert answered.status_code == 200, answered.text
        # 답을 받은 질문은 다시 서지 않는다 - 같은 질문에 두 번째 답이 가지 않게
        rows = (await c.get("/api/runs/active")).json()["runs"]
        assert not [a for r in rows if r["run_id"] == rid for a in r.get("asks") or [] if a["ask_id"] == ask["ask_id"]]
        final = await until_done(c, rid)
    assert final["status"] == "completed"
    by_node = {e["node"]: e for e in final["node_executions"]}
    assert by_node["ask"]["output_raw"] == "approved: Use Postgres"
    assert "Use Postgres" in by_node["impl"]["prompt_composed"]                       # 답이 그 다음 에이전트에게 갔다


async def test_an_edge_gate_is_a_review_and_a_stale_answer_is_refused(app):
    async with client_for(app) as c:
        rid = (await c.post("/api/runs", json={"query": "q", "structure": gated_team()})).json()["run_id"]
        row = await _asked(c, rid, "impl")
        [ask] = row["asks"]
        assert (ask["kind"], ask["edge"]) == ("review", "planner->impl")
        stale = await c.post(f"/api/runs/{rid}/nodes/impl/approve", json={"text": "late", "ask_id": "000000000000"})
        assert stale.status_code == 409, stale.text
        assert (await c.post(f"/api/runs/{rid}/nodes/impl/approve", json={"text": "Looks right", "ask_id": ask["ask_id"]})).status_code == 200
        final = await until_done(c, rid)
    assert final["status"] == "completed"
    assert "Looks right" in next(e for e in final["node_executions"] if e["node"] == "impl")["prompt_composed"]


async def test_a_delegated_task_waits_on_the_question_and_finishes_after_the_answer(app):
    """위임 Task 가 시작한 run(`origin.task_id`)이 사람 노드에서 기다리면 Task 는 `waiting`, 행은 그 Task 를 가리킨다. 답하면 같은 run 이 이어지고
    Task 가 그 run 을 따라 끝난다. 보드는 그 run 의 id 를 그 Task 의 일로 푼다(`Open in Tasks`)."""
    task_id = "task_" + secrets.token_hex(16)
    async with client_for(app) as c:
        manager = app.state.manager
        out = await manager.launchers.team_run(RunRequest(query="Pick a database and build", structure=asking_team()),
                                                origin={"task_id": task_id, "connection": "grok-bot", "service": "grok"}, max_permission="plan")
        rid = out["run_id"]
        now = tasks._now()
        tasks._write_task({"id": task_id, "connection": "grok-bot", "service": "grok", "status": "running", "permission": "plan",
                           "assignee": {"team_id": "ask-crew"}, "brief": {"task": "Pick a database and build", "context": "", "completion_criteria": []},
                           "runs": [{"run_id": rid, "kind": "initial", "resumed": False, "started_at": now}],
                           "approval": {"state": "approved", "by": "human", "at": now}, "result": dict(tasks._EMPTY_RESULT),
                           "created_at": now, "updated_at": now})
        service = tasks.TaskService(ServerRuns(manager))
        row = await _asked(c, rid, "ask")
        assert row["task_id"] == task_id
        assert (await service.get(task_id))["status"] == "waiting"
        board = await c.get(f"/api/task-board/run-{rid}")
        assert board.status_code == 200, board.text
        assert board.json()["ref"] == task_id and board.json()["status"] == "waiting"
        [ask] = row["asks"]
        assert (await c.post(f"/api/runs/{rid}/nodes/ask/approve", json={"text": "SQLite is enough", "ask_id": ask["ask_id"]})).status_code == 200
        final = await until_done(c, rid)
        assert final["status"] == "completed"
        done = await service.get(task_id)
    assert done["status"] == "completed" and done["result"]["run_status"] == "completed"
    assert len(done["runs"]) == 1                                                    # 같은 run 이 이어졌다 - 새 run · 새 Task 가 없다
    assert "SQLite is enough" in next(e for e in final["node_executions"] if e["node"] == "impl")["prompt_composed"]


async def test_the_board_opens_a_resumed_run_that_waits_again_as_its_chain(app):
    """재개(D19)한 run 이 같은 질문에서 다시 기다리면 Inbox 는 새 run 의 id 만 안다 - 보드가 그 id 를 사슬의 뿌리 일로 푼다."""
    async with client_for(app) as c:
        first = (await c.post("/api/runs", json={"query": "q", "structure": asking_team()})).json()["run_id"]
        await _asked(c, first, "ask")
        assert (await c.post(f"/api/runs/{first}/stop")).status_code == 200
        assert (await until_done(c, first))["status"] == "stopped"
        resumed = await c.post(f"/api/runs/{first}/resume")
        assert resumed.status_code == 200, resumed.text
        second = resumed.json()["run_id"]
        row = await _asked(c, second, "ask")
        assert [a["node"] for a in row["asks"]] == ["ask"]
        detail = await c.get(f"/api/task-board/run-{second}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["ref"] == f"run-{first}"
        assert [h["run_id"] for h in detail.json()["history"]] == [first, second]
        assert (await c.get("/api/task-board/run-0123456789ab")).status_code == 404     # 모르는 run 은 그대로 없는 일
        await c.post(f"/api/runs/{second}/stop")
        await until_done(c, second)
