"""담당 인계(D609 패키지 2 둘째 조각, `tasks.TaskService.hand_off` · `POST /api/task-board/{ref}/assignee`) - 다른 에이전트에게 넘기면 원 Task 의 일을 실은
새 자식 Task 가 PC 주인의 시작 승인을 기다리고(run 0), 승인 대기였던 원 Task 는 철회된다. 도는 중 · 범위 밖 · 낡은 판은 아무것도 쓰지 않는다. 라우트는 줄의
지금 Task(후속 사슬의 마지막)를 넘기고, 줄은 새 담당을 보인다. 라우트 시험은 `tasks_api.make_router` 만 얹은 작은 앱이다(비용 문을 지나는 인계는
`test_spend_gate_tasks.py` 가 실제 앱으로 잰다). 모델 호출 0."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend import storage, task_board, tasks, tasks_api

CONN = "grok-bot"
TASK = tasks.task_id_for(CONN, "req-0001")
FOLLOW = tasks.task_id_for(CONN, "req-0002")
APPROVED = {"state": "approved", "by": "human", "at": None, "comment": None, "fingerprint": None}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(tasks, "START_APPROVAL", True)        # 실제 앱의 값 - conftest 가 시험 길에서 끈다
    (tmp_path / "structures").mkdir()
    (tmp_path / "registry" / "roster").mkdir(parents=True)
    for agent in ("codex", "claude", "kimi"):
        (tmp_path / "registry" / "roster" / f"{agent}.json").write_text(json.dumps({"id": agent, "name": agent.title()}), encoding="utf-8")
    tasks.put_connection(CONN, {"allow": {"agents": ["codex", "claude"]}})
    return tmp_path


@pytest.fixture
def service(root):
    return tasks.TaskService(tasks_api.ServerRuns(SimpleNamespace(handles={}, approvals=None, launchers=None)))


def _task(root, task_id=TASK, *, status="requested", **fields):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    doc = {"schema": 1, "id": task_id, "connection": CONN, "service": "grok", "request_id": "req-0001", "assignee": {"agent_id": "codex"},
           "brief": {"task": "Fix the login race", "context": "", "completion_criteria": []}, "workspace_ref": None, "workspace": None,
           "permission": "plan", "origin": None, "source": {"kind": "chat"}, "parent_task": None,
           "approval": {"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None},
           "runs": [], "status": status, "result": {"summary": "", "run_status": status}, "created_at": stamp, "updated_at": stamp, **fields}
    folder = root / "inbox" / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def _files(root):
    return sorted(p.name for p in (root / "inbox" / "tasks").glob("task_*.json"))


def _stored(root, task_id=TASK):
    return json.loads((root / "inbox" / "tasks" / f"{task_id}.json").read_text(encoding="utf-8"))


TO_CLAUDE = {"assignee": {"kind": "agent", "id": "claude"}}


async def test_a_waiting_task_moves_to_a_new_child_that_waits_for_the_owner_and_the_original_is_withdrawn(root, service):
    _task(root)
    out = await service.hand_off(TASK, TO_CLAUDE)
    child = out["task"]
    assert child["assignee"] == {"agent_id": "claude"} and child["parent_task"] == TASK
    assert child["status"] == "requested" and child["approval"]["state"] == "pending" and child["runs"] == []    # 시작은 주인의 승인
    assert child["brief"]["task"] == "Fix the login race" and child["permission"] == "plan" and child["connection"] == CONN
    parent = _stored(root)
    assert parent["status"] == "withdrawn" and parent["handed_off_to"] == child["id"]
    again = await service.hand_off(TASK, TO_CLAUDE)                       # 다시 보내도 같은 자식 하나
    assert again["task"]["id"] == child["id"] and len(_files(root)) == 2


async def test_a_finished_task_is_handed_off_and_stays_as_it_was(root, service):
    _task(root, status="completed", approval={"state": "approved", "by": "human", "at": None, "comment": None, "fingerprint": None})
    out = await service.hand_off(TASK, TO_CLAUDE)
    assert out["task"]["status"] == "requested" and _stored(root)["status"] == "completed"


@pytest.mark.parametrize("status, body, error", [
    ("running", TO_CLAUDE, tasks.Conflict),                                         # 먼저 멈춘다
    ("requested", {"assignee": {"kind": "agent", "id": "kimi"}}, tasks.TaskError),   # 그 연결의 범위 밖
    ("requested", {"assignee": {"kind": "agent", "id": "codex"}}, tasks.Conflict),   # 이미 그 에이전트다
    ("requested", {"assignee": {"kind": "person", "id": "usr_x"}}, tasks.Invalid),   # 사람 담당은 이번 범위 밖
    ("requested", {"assignee": {"kind": "agent", "id": "claude"}, "note": "x"}, tasks.Invalid),
])
async def test_a_refused_handoff_writes_nothing(root, service, status, body, error):
    _task(root, status=status)
    before = _stored(root)
    with pytest.raises(error):
        await service.hand_off(TASK, body)
    assert _files(root) == [f"{TASK}.json"] and _stored(root) == before


async def test_a_stale_board_row_stops_the_handoff_before_anything_is_written(root, service):
    _task(root)
    before = _stored(root)

    async def stale():
        raise tasks_api.StaleRevision("f" * 16)

    with pytest.raises(tasks_api.StaleRevision):
        await service.hand_off(TASK, TO_CLAUDE, check=stale)
    assert _files(root) == [f"{TASK}.json"] and _stored(root) == before


# ── 라우트 `POST /api/task-board/{ref}/assignee` ─────────────────────────────
@pytest.fixture
def app(root):
    task_board._view_cache.clear()
    task_board._name_cache.clear()
    manager = SimpleNamespace(handles={}, approvals=None, launchers=None)
    application = FastAPI()
    application.include_router(tasks_api.make_router(manager), prefix="/api")
    return application


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _row(api, ref=TASK):
    res = await api.get(f"/api/task-board/{ref}")
    assert res.status_code == 200, res.text
    return res.json()


async def test_the_route_hands_the_row_to_another_agent_and_the_row_shows_the_new_assignee(app, root):
    _task(root)
    async with _client(app) as api:
        assert (await _row(api))["assignee"]["id"] == "codex"
        res = await api.post(f"/api/task-board/{TASK}/assignee", json=TO_CLAUDE)
        assert res.status_code == 200, res.text
        out = res.json()
        row = await _row(api)
    assert out["task"]["assignee"]["agent_id"] == "claude" and out["task"]["parent_task"] == TASK and out["task"]["runs"] == []
    assert out["from"]["id"] == TASK and out["from"]["status"] == "withdrawn" and out["from"]["handed_off_to"] == out["task"]["id"]
    # 같은 줄이 새 담당을 보이고, 그 시작은 주인의 승인을 기다린다
    assert row["ref"] == TASK and row["assignee"] == {"kind": "agent", "id": "claude", "name": "Claude"}
    assert (row["status"], row["waiting_on"]) == ("waiting", "approval")


async def test_the_route_moves_the_rows_current_task_so_only_one_assignee_waits(app, root):
    """뿌리는 끝났고 그 후속이 승인을 기다린다 - 인계는 뿌리가 아니라 그 후속을 철회하고 그 아래에 새 담당의 자식을 단다. 뿌리를 넘기면 옛 담당의 후속과
    새 담당의 자식이 한 줄에서 둘 다 기다린다."""
    _task(root, status="completed", approval=APPROVED)
    _task(root, FOLLOW, request_id="req-0002", parent_task=TASK)
    async with _client(app) as api:
        res = await api.post(f"/api/task-board/{TASK}/assignee", json=TO_CLAUDE)
        assert res.status_code == 200, res.text
        child = res.json()["task"]
        row = await _row(api)
        again = await api.post(f"/api/task-board/{FOLLOW}/assignee", json=TO_CLAUDE)      # 사슬의 Task id 도 같은 줄이다 - 그 줄은 이제 claude 다
    assert child["parent_task"] == FOLLOW and _stored(root, FOLLOW)["status"] == "withdrawn" and _stored(root)["status"] == "completed"
    assert [name for name in _files(root) if _stored(root, name[:-5])["status"] == "requested"] == [f"{child['id']}.json"]
    assert row["ref"] == TASK and row["assignee"]["id"] == "claude"
    assert again.status_code == 409 and again.json() == {"detail": "This agent already has this task"} and len(_files(root)) == 3


async def test_a_stale_row_stops_the_route_before_anything_is_written(app, root):
    _task(root)
    async with _client(app) as api:
        seen = (await _row(api))["revision"]
        before = _stored(root)
        stale = "0" * 16 if seen != "0" * 16 else "1" * 16
        res = await api.post(f"/api/task-board/{TASK}/assignee", json={**TO_CLAUDE, "base_revision": stale})
        assert res.status_code == 409 and res.json() == {"detail": tasks_api.STALE, "revision": seen}
        assert _files(root) == [f"{TASK}.json"] and _stored(root) == before
        res = await api.post(f"/api/task-board/{TASK}/assignee", json={**TO_CLAUDE, "base_revision": seen})
    assert res.status_code == 200, res.text
    assert _stored(root)["status"] == "withdrawn"


@pytest.mark.parametrize("ref", ["chat-abc", "run-abc", f"task_{'e' * 32}", "not-a-ref"])
async def test_only_a_delegated_tasks_row_can_be_handed_off(app, root, ref):
    _task(root)
    before = _stored(root)
    async with _client(app) as api:
        res = await api.post(f"/api/task-board/{ref}/assignee", json=TO_CLAUDE)
    assert res.status_code == 404 and res.json() == {"detail": "Task not found"}
    assert _files(root) == [f"{TASK}.json"] and _stored(root) == before


@pytest.mark.parametrize("status, body, code", [
    ("running", TO_CLAUDE, 409),
    ("requested", {"assignee": {"kind": "agent", "id": "kimi"}}, 403),
    ("requested", {"assignee": {"kind": "person", "id": "usr_x"}}, 400),
    ("requested", {"assignee": {"kind": "agent", "id": "claude"}, "note": "x"}, 400),
])
async def test_a_refused_handoff_answers_with_the_services_status_and_writes_nothing(app, root, status, body, code):
    _task(root, status=status)
    before = _stored(root)
    async with _client(app) as api:
        res = await api.post(f"/api/task-board/{TASK}/assignee", json=body)
    assert res.status_code == code and isinstance(res.json()["detail"], str), res.text
    assert _files(root) == [f"{TASK}.json"] and _stored(root) == before
