"""Persistent Agent v2 Phase 1 — Task 관리 책임(`manager`) · 실행 주체(`executor`) 분리 및 변경 이력(`assignment_history`) 검증.

- 최초 요청자(`requester`, 불변) · 관리자(`manager`, Task 당 1명 또는 미지정) · 지정 실행 대상(`assignee`) · 실제 실행자(`executor`) 구별
- Grok Bot 관리 / Codex 실행 -> Hermes 로 관리자 변경 시 기존 Codex 실행 기록(`runs/` 파일 포함)과 `requester` 불변
- 미지정 기존 Task 호환성(`manager: None`, 일괄 추정 없음)
- 관리 책임 전용 CAS(`manager_revision` / `base_manager_revision`): 실행 진행률 변화로 깨지지 않고, 동시 관리자 변경만 409 충돌
- 실행 중(`running`/`waiting`, 사슬 자식 포함) Task 의 관리자 변경 거절(409) 및 기존 실행 미중단
- 권한 · 인증 · 테넌트 · 멤버 투영 · 필터 · CLI 동등성
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient

from backend import (
    api_auth,
    approval_policy,
    connection_keys,
    reports,
    route_capabilities,
    storage,
    task_board,
    task_board_cli,
    tasks,
    tasks_api,
)

CONN = "local-dev"
PA_CONN = "grok-bot"
PA_ID = "grok-bot"
OTHER_PA_CONN = "other-pa"
OTHER_PA_ID = "other-pa"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(tasks, "START_APPROVAL", True)
    task_board._view_cache.clear()
    task_board._name_cache.clear()
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    (tmp_path / "registry" / "roster").mkdir(parents=True, exist_ok=True)
    for agent_id, name in (("codex", "Codex"), ("claude", "Claude"), ("hermes", "Hermes")):
        (tmp_path / "registry" / "roster" / f"{agent_id}.json").write_text(
            json.dumps({"id": agent_id, "name": name, "runtime": "cli", "engine": {"model_id": agent_id}}),
            encoding="utf-8",
        )
    tasks.put_connection(CONN, {"kind": "local", "service": "claude", "allow": {"agents": ["codex", "claude", "hermes"]}})
    tasks.put_connection(PA_CONN, {"kind": "personal", "service": "grok", "can": {"report": True}, "allow": {"agents": ["codex"]}})
    reports.put_agent(PA_ID, {"name": "Grok Bot", "service": "grok-bot", "connection": PA_CONN}, now=reports.utc_now())
    return tmp_path


def _write_run(root, run_id: str, *, agent_id: str = "codex", status: str = "completed", structure_id: str | None = None,
               task_id: str | None = None, nodes: list[dict] | None = None,
               node_executions: list[dict] | None = None) -> tuple[dict, bytes]:
    day = "2026-12-11"
    run_dir = root / "runs" / day / f"run_{run_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    node_list = nodes if nodes is not None else [{"id": "n1", "kind": "agent", "agent_ref": agent_id, "model_id": agent_id}]
    doc = {
        "run_id": run_id,
        "status": status,
        "source": "chat",
        "origin": {"task_id": task_id} if task_id else {},
        "structure": {
            "meta": {"id": structure_id or f"agent_{agent_id}", "name": f"Agent · {agent_id.title()}"},
            "graph": {"nodes": node_list, "edges": []},
        },
        "started_at": "2026-12-11T09:00:00Z",
        "finished_at": "2026-12-11T09:01:00Z",
        "node_executions": node_executions if node_executions is not None else [
            {"node_id": "n1", "agent_id": agent_id, "model_id": agent_id, "status": "ok", "output": "Done"}
        ],
    }
    raw = json.dumps(doc, indent=2).encode("utf-8")
    (run_dir / "run.json").write_bytes(raw)
    return doc, raw


def _write_task(root, task_id: str, *, connection: str = CONN, service: str = "claude", status: str = "requested",
                assignee: dict | None = None, runs: list | None = None, parent_task: str | None = None,
                extra: dict | None = None) -> dict:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    doc = {
        "schema": 1,
        "id": task_id,
        "connection": connection,
        "service": service,
        "request_id": f"req-{task_id[-6:]}",
        "assignee": assignee or {"agent_id": "codex"},
        "brief": {"task": "Refactor authentication pipeline", "context": "", "completion_criteria": []},
        "workspace_ref": None,
        "workspace": None,
        "permission": "plan",
        "origin": None,
        "source": {"kind": "chat"},
        "parent_task": parent_task,
        "approval": {"state": "pending" if status == "requested" else "approved", "by": None if status == "requested" else "human",
                     "at": None, "comment": None, "fingerprint": None},
        "runs": runs if runs is not None else [],
        "status": status,
        "result": {"summary": "Completed" if status == "completed" else "", "run_status": status},
        "created_at": stamp,
        "updated_at": stamp,
        **(extra or {}),
    }
    folder = root / "inbox" / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def _stored(root, task_id: str) -> dict:
    return json.loads((root / "inbox" / "tasks" / f"{task_id}.json").read_text(encoding="utf-8"))


def _attach_human_handler(application: FastAPI) -> None:
    @application.exception_handler(api_auth.HumanRequired)
    async def _human_required(_request, exc: api_auth.HumanRequired):
        return JSONResponse({"detail": exc.detail, "needs": exc.needs}, status_code=exc.status)


@pytest.fixture
def harness(root):
    stopped: list[str] = []
    manager = SimpleNamespace(handles={}, approvals=None, launchers=SimpleNamespace(stop=lambda rid: (stopped.append(rid), {"already_done": False})[1]))
    application = FastAPI()
    _attach_human_handler(application)

    @application.middleware("http")
    async def attach_session(request, call_next):
        request.state.nabla_auth = {"kind": "session", "session": "sess1234"}
        return await call_next(request)

    application.include_router(tasks_api.make_router(manager), prefix="/api")
    return SimpleNamespace(app=application, manager=manager, stopped=stopped, root=root)


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_grok_manages_codex_executes_then_hermes_takes_over_preserving_history_and_runs(harness):
    """Grok Bot 이 관리하고 Codex 가 실행한 Task 를 Hermes 로 이관해도 과거 Codex 실행 이력 · runs/ 파일 · requester 는 불변이다."""
    root = harness.root
    run_id = "20261211_090000_aaaa1111"
    _, run_bytes_before = _write_run(root, run_id, agent_id="codex", status="completed")

    async with _client(harness.app) as api:
        created = await api.post("/api/tasks", json={
            "connection": CONN,
            "request_id": "grok-manages-codex",
            "agent_id": "codex",
            "task": "Implement token refresh",
            "manager": {"kind": "personal_agent", "id": PA_ID},
        })
        assert created.status_code == 200, created.text
        task_id = created.json()["id"]

        # 완료된 Codex 실행 기록을 부착 (기존 runs/ 불변 파일 참조)
        doc = _stored(root, task_id)
        doc["status"] = "completed"
        doc["approval"]["state"] = "approved"
        doc["runs"] = [{"run_id": run_id, "kind": "initial", "started_at": "2026-12-11T09:00:00Z", "resumed": False}]
        doc["result"] = {"summary": "Implemented refresh", "run_status": "completed"}
        (root / "inbox" / "tasks" / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")

        listing = await api.get("/api/task-board")
        assert listing.status_code == 200, listing.text
        item = next(row for row in listing.json()["items"] if row["ref"] == task_id)
        assert item["requester"]["name"] == CONN
        assert item["manager"] == {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"}
        assert item["assignee"] == {"kind": "agent", "id": "codex", "name": "Codex"}
        assert item["executor"] == {"kind": "agent", "id": "codex", "name": "Codex", "model": "codex", "runner": "nabla"}
        assert len(item["assignment_history"]) == 2
        assert item["assignment_history"][0]["role"] == "assignee"
        assert item["assignment_history"][0]["action"] == "assigned"
        assert item["assignment_history"][0]["from"] is None
        assert item["assignment_history"][0]["to"]["id"] == "codex"
        assert item["assignment_history"][0]["by"] == {"kind": "connection", "id": CONN}
        assert item["assignment_history"][1]["role"] == "manager"
        assert item["assignment_history"][1]["action"] == "assigned"
        assert item["assignment_history"][1]["from"] is None
        assert item["assignment_history"][1]["to"]["id"] == PA_ID

        detail_before = (await api.get(f"/api/task-board/{task_id}")).json()
        assert detail_before["history"][0]["executor"] == {"kind": "agent", "id": "codex", "name": "Codex", "model": "codex", "runner": "nabla"}
        rev1 = detail_before["manager_revision"]
        assert isinstance(rev1, str) and len(rev1) == 16

        # 관리 책임을 Hermes 로 변경
        changed = await api.post(f"/api/task-board/{task_id}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"},
            "base_manager_revision": rev1,
            "reason": "Handing follow-up coordination to Hermes",
        })
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert body["manager"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
        assert body["previous_manager"] == {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"}
        assert body["manager_version"] == 2
        assert body["manager_revision"] != rev1

        task_detail = (await api.get(f"/api/tasks/{task_id}")).json()
        assert task_detail["board"]["manager_revision"] == body["manager_revision"]
        assert task_detail["board"]["manager"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
        assert task_detail["board"]["executor"] == {"kind": "agent", "id": "codex", "name": "Codex", "model": "codex", "runner": "nabla"}

        detail_after = (await api.get(f"/api/task-board/{task_id}")).json()

    # 현재 관리자는 Hermes, 최초 요청자 · 지정 실행 대상 · 실제 실행자는 불변
    assert detail_after["requester"] == detail_before["requester"]
    assert detail_after["manager"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
    assert detail_after["assignee"] == {"kind": "agent", "id": "codex", "name": "Codex"}
    assert detail_after["executor"] == {"kind": "agent", "id": "codex", "name": "Codex", "model": "codex", "runner": "nabla"}
    assert detail_after["history"][0]["run_id"] == run_id
    assert detail_after["history"][0]["executor"] == {"kind": "agent", "id": "codex", "name": "Codex", "model": "codex", "runner": "nabla"}

    # assignment_history 는 추가만 허용되며 초기 assignee · 과거(Grok Bot) · 현재(Hermes) 관리자와 변경 시각이 모두 남는다
    hist = detail_after["assignment_history"]
    assert len(hist) == 3
    assert hist[0]["seq"] == 1 and hist[0]["role"] == "assignee" and hist[0]["to"]["id"] == "codex"
    assert hist[1]["seq"] == 2 and hist[1]["role"] == "manager" and hist[1]["action"] == "assigned" and hist[1]["to"]["id"] == PA_ID and hist[1]["at"]
    assert hist[2]["seq"] == 3 and hist[2]["role"] == "manager" and hist[2]["action"] == "reassigned"
    assert hist[2]["from"] == {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"}
    assert hist[2]["to"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
    assert hist[2]["by"] == {"kind": "human", "id": "sess1234"}  # 인증 방식("session")이 아닌 실제 행위자 식별자
    assert hist[2]["at"] and hist[2]["reason"] == "Handing follow-up coordination to Hermes"

    # runs/ 원본 파일 바이트 불변성(불변식 5)
    assert (root / "runs" / "2026-12-11" / f"run_{run_id}" / "run.json").read_bytes() == run_bytes_before


async def test_task_memory_follows_manager_changes_and_keeps_private_memory_separate(harness, memory_on):
    from backend.memory import api as memory_api
    from backend.memory.models import Caller, MemoryDenied, MemoryNotFound, WriteRequest
    from backend.memory.store import default_store

    harness.app.include_router(memory_api.router, prefix="/api")
    tasks.put_connection(PA_CONN, {"kind": "personal", "service": "grok",
                                  "can": {"report": True, "memory_read": True, "memory_write": True}})
    async with _client(harness.app) as api:
        created = await api.post("/api/tasks", json={
            "connection": CONN, "request_id": "manager-memory", "agent_id": "codex",
            "task": "Document the migration checks", "manager": {"kind": "personal_agent", "id": PA_ID},
        })
        assert created.status_code == 200, created.text
        root_id = created.json()["id"]

        saved = await api.post("/api/memory", json={
            "connection": PA_CONN, "scope": "agent", "body": "Keep the original migration fixture intact.",
        })
        assert saved.status_code == 200, saved.text
        private_id = saved.json()["id"]
        assert saved.json()["owner_agent_id"] == f"personal:{PA_ID}"
        shared = await api.post(f"/api/memory/{private_id}/share", json={"connection": PA_CONN, "task_id": root_id})
        assert shared.status_code == 200, shared.text

        handoff = await api.post(f"/api/task-board/{root_id}/assignee", json={"assignee": {"kind": "agent", "id": "claude"}})
        assert handoff.status_code == 200, handoff.text
        child_id = handoff.json()["task"]["id"]
        context = f"/api/memory/tasks/{child_id}/context"
        view = await api.get(context, params={"connection": PA_CONN})
        assert view.status_code == 200, view.text
        assert view.json()["root_task_id"] == root_id
        assert [entry["id"] for entry in view.json()["results"]] == [shared.json()["id"]]

        board = (await api.get(f"/api/task-board/{child_id}")).json()
        changed = await api.post(f"/api/task-board/{child_id}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"}, "base_manager_revision": board["manager_revision"],
        })
        assert changed.status_code == 200, changed.text
        assert changed.json()["manager"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
        assert changed.json()["assignment_history"][-1]["action"] == "reassigned"
        assert (await api.get(context, params={"connection": PA_CONN})).status_code == 404
        denied = await api.post("/api/memory", json={
            "connection": PA_CONN, "scope": "task", "task_id": child_id, "body": "Write after reassignment.",
        })
        assert denied.status_code == 403, denied.text
        assert (await api.get(f"/api/memory/{private_id}", params={"connection": PA_CONN})).status_code == 200

    store = default_store()
    new_manager = Caller(kind="agent", agent_id="hermes", owner_agent_id="roster:hermes")
    assert store.read(new_manager, shared.json()["id"])["task_id"] == root_id
    assert store.write(new_manager, WriteRequest(scope="task", task_id=child_id, body="The checks are now complete."))["task_id"] == root_id
    pending_assignee = Caller(kind="agent", agent_id="claude", owner_agent_id="roster:claude")
    with pytest.raises(MemoryDenied):
        store.read(pending_assignee, shared.json()["id"])
    with pytest.raises(MemoryNotFound):
        store.read(new_manager, private_id)


async def test_same_agent_can_manage_and_execute_while_roles_stay_distinct(harness):
    """관리자와 실행자가 같은 에이전트(Hermes)여도 데이터 모델과 API 에서 manager · assignee · executor 역할이 구별된다."""
    root = harness.root
    run_id = "20261211_091000_bbbb2222"
    _write_run(root, run_id, agent_id="hermes", status="completed")

    async with _client(harness.app) as api:
        created = await api.post("/api/tasks", json={
            "connection": CONN,
            "request_id": "hermes-both",
            "agent_id": "hermes",
            "task": "Audit nightly logs",
            "manager": {"kind": "agent", "id": "hermes"},
        })
        assert created.status_code == 200, created.text
        task_id = created.json()["id"]
        doc = _stored(root, task_id)
        doc["status"] = "completed"
        doc["approval"]["state"] = "approved"
        doc["runs"] = [{"run_id": run_id, "kind": "initial", "started_at": "2026-12-11T09:10:00Z", "resumed": False}]
        (root / "inbox" / "tasks" / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")

        detail = (await api.get(f"/api/task-board/{task_id}")).json()

    assert detail["manager"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
    assert detail["assignee"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
    assert detail["executor"] == {"kind": "agent", "id": "hermes", "name": "Hermes", "model": "hermes", "runner": "nabla"}
    assert detail["requester"]["name"] == CONN


async def test_legacy_unassigned_task_remains_unassigned_and_compatible(harness):
    """증거가 없는 기존 Task 는 manager 를 requester/assignee 로 추정하지 않고 null(Unassigned)로 유지한다."""
    root = harness.root
    legacy_id = tasks.task_id_for(CONN, "legacy-no-manager")
    _write_task(root, legacy_id, status="completed", assignee={"agent_id": "codex"})
    raw = _stored(root, legacy_id)
    assert "manager" not in raw and "manager_version" not in raw and "assignment_history" not in raw

    async with _client(harness.app) as api:
        detail = (await api.get(f"/api/task-board/{legacy_id}")).json()
        assert detail["manager"] is None
        assert detail["assignment_history"] == []
        assert detail["executor"] is None
        assert isinstance(detail["manager_revision"], str) and len(detail["manager_revision"]) == 16

        unassigned = (await api.get("/api/task-board", params={"manager": "unassigned"})).json()
        assert [row["ref"] for row in unassigned["items"]] == [legacy_id]

        # 미지정 Task 에 나중에 관리자를 지정하고 다시 해제할 수 있다
        assigned = await api.post(f"/api/task-board/{legacy_id}/manager", json={
            "manager": {"kind": "personal_agent", "id": PA_ID},
            "base_manager_revision": detail["manager_revision"],
        })
        assert assigned.status_code == 200, assigned.text
        rev2 = assigned.json()["manager_revision"]

        cleared = await api.post(f"/api/task-board/{legacy_id}/manager", json={
            "manager": None,
            "base_manager_revision": rev2,
            "reason": "Returning to unassigned queue",
        })
        assert cleared.status_code == 200, cleared.text
        final = (await api.get(f"/api/task-board/{legacy_id}")).json()

    assert final["manager"] is None
    assert [h["action"] for h in final["assignment_history"]] == ["assigned", "unassigned"]
    assert final["assignment_history"][1]["from"]["id"] == PA_ID and final["assignment_history"][1]["to"] is None


async def test_concurrent_manager_updates_enforce_dedicated_cas_and_ignore_execution_progress(harness):
    """관리 책임 전용 CAS 는 실행 진행률(보드 revision) 변화로 실패하지 않고, 동시 관리자 변경 충돌만 409 로 막는다."""
    root = harness.root
    task_id = tasks.task_id_for(CONN, "cas-manager-task")
    _write_task(root, task_id, status="requested", assignee={"agent_id": "codex"})

    async with _client(harness.app) as api:
        before = (await api.get(f"/api/task-board/{task_id}")).json()
        board_rev_before = before["revision"]
        mgr_rev_before = before["manager_revision"]

        # 실행이 진행되어 완료되고 보드 revision 이 바뀐다
        run_id = "20261211_092000_cccc3333"
        _write_run(root, run_id, agent_id="codex", status="completed")
        doc = _stored(root, task_id)
        doc["status"] = "completed"
        doc["approval"]["state"] = "approved"
        doc["runs"] = [{"run_id": run_id, "kind": "initial", "started_at": "2026-12-11T09:20:00Z", "resumed": False}]
        doc["result"] = {"summary": "Execution progressed", "run_status": "completed"}
        (root / "inbox" / "tasks" / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")

        progressed = (await api.get(f"/api/task-board/{task_id}")).json()
        assert progressed["revision"] != board_rev_before
        assert progressed["manager_revision"] == mgr_rev_before  # 실행 진행률 변화에도 manager_revision 불변

        # 동시 관리자 변경 2건이 같은 base_manager_revision 으로 경쟁 -> 정확히 하나만 200, 나머지 하나는 409 + 새 manager_revision
        r1, r2 = await asyncio.gather(
            api.post(f"/api/task-board/{task_id}/manager", json={
                "manager": {"kind": "personal_agent", "id": PA_ID},
                "base_manager_revision": mgr_rev_before,
            }),
            api.post(f"/api/task-board/{task_id}/manager", json={
                "manager": {"kind": "agent", "id": "hermes"},
                "base_manager_revision": mgr_rev_before,
            }),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 409]
        winner = r1 if r1.status_code == 200 else r2
        loser = r2 if r1.status_code == 200 else r1
        assert loser.json()["manager_revision"] == winner.json()["manager_revision"]

        # 잘못된 base_manager_revision 은 400 이고 입력값을 되비추지 않는다
        bad = await api.post(f"/api/task-board/{task_id}/manager", json={
            "manager": {"kind": "agent", "id": "claude"},
            "base_manager_revision": "SECRET-NOT-HEX-123",
        })
        assert bad.status_code == 400
        assert "SECRET-NOT-HEX-123" not in bad.text


@pytest.mark.parametrize("live_status", ["running", "waiting"])
async def test_running_or_waiting_task_refuses_manager_change_without_stopping_run(harness, live_status):
    """실행 중(running/waiting)인 Task 의 관리 책임 변경은 409 로 거절하고 기존 실행을 절대 중단하지 않는다."""
    root = harness.root
    task_id = tasks.task_id_for(CONN, f"live-{live_status}")
    run_id = f"20261211_093000_{live_status[:4]}4444"
    done_evt = asyncio.Event()
    harness.manager.handles[run_id] = SimpleNamespace(
        done=done_evt,
        runner=SimpleNamespace(node_states={"n1": {"state": "waiting" if live_status == "waiting" else "running"}}),
        result=None,
    )
    _write_task(
        root,
        task_id,
        status=live_status,
        runs=[{"run_id": run_id, "kind": "initial", "started_at": "2026-12-11T09:30:00Z", "resumed": False}],
        extra={"manager": {"kind": "personal_agent", "id": PA_ID}, "manager_version": 1},
    )
    async with _client(harness.app) as api:
        rev = (await api.get(f"/api/task-board/{task_id}")).json()["manager_revision"]
        before_bytes = (root / "inbox" / "tasks" / f"{task_id}.json").read_bytes()
        res = await api.post(f"/api/task-board/{task_id}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"},
            "base_manager_revision": rev,
        })

    assert res.status_code == 409
    assert "running" in res.json()["detail"].lower()
    assert harness.stopped == []  # 기존 실행 자동 중단 금지
    assert not done_evt.is_set()
    assert (root / "inbox" / "tasks" / f"{task_id}.json").read_bytes() == before_bytes


@pytest.mark.parametrize("depth", [1, 51])
async def test_running_followup_child_also_blocks_manager_change_without_stopping(harness, depth):
    """root Task 는 완료됐더라도 후속 자식 Task 가 실행 중이면 관리 책임 즉시 변경을 거절하고 실행을 멈추지 않는다."""
    root = harness.root
    root_id = tasks.task_id_for(CONN, "chain-root")
    child_id = tasks.task_id_for(CONN, "chain-child")
    run_id = "20261211_093500_dddd5555"
    harness.manager.handles[run_id] = SimpleNamespace(
        done=asyncio.Event(),
        runner=SimpleNamespace(node_states={"n1": {"state": "running"}}),
        result=None,
    )
    _write_task(root, root_id, status="completed", extra={"manager": {"kind": "personal_agent", "id": PA_ID}, "manager_version": 1})
    parent_id = root_id
    for index in range(depth - 1):
        descendant = tasks.task_id_for(CONN, f"chain-child-{index}")
        _write_task(root, descendant, status="completed", parent_task=parent_id)
        parent_id = descendant
    _write_task(root, child_id, status="running", parent_task=parent_id,
                runs=[{"run_id": run_id, "kind": "initial", "started_at": "2026-12-11T09:35:00Z", "resumed": False}])
    before_root = (root / "inbox" / "tasks" / f"{root_id}.json").read_bytes()

    async with _client(harness.app) as api:
        rev = (await api.get(f"/api/task-board/{root_id}")).json()["manager_revision"]
        res = await api.post(f"/api/task-board/{root_id}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"},
            "base_manager_revision": rev,
        })
        child_ref = (await api.get(f"/api/tasks/{child_id}")).json()["board"]["ref"]

    assert res.status_code == 409
    assert child_ref == root_id
    assert harness.stopped == []
    assert (root / "inbox" / "tasks" / f"{root_id}.json").read_bytes() == before_root


@pytest.mark.parametrize("winner", ["approval", "handoff"])
async def test_handoff_and_start_approval_cannot_both_commit(harness, monkeypatch, winner):
    service = harness.manager.task_service
    parent = await service.create({"connection": CONN, "request_id": "handoff-race", "agent_id": "codex", "task": "Review the changes"})
    task_id = parent["id"]
    starting = asyncio.Event()
    handoff_preparing = asyncio.Event()
    queued = asyncio.Event()
    release = asyncio.Event()
    run_id = "20261211_093500_dddd5555"
    launches = []

    async def start_agent(**kwargs):
        launches.append(kwargs["agent_id"])
        starting.set()
        await release.wait()
        return run_id

    async def prepare_handoff(_task):
        handoff_preparing.set()
        await release.wait()

    chain_lock_for = service._chain_lock_for

    def observe_chain_lock(root_id):
        if asyncio.current_task().get_name() == "competing-write":
            queued.set()
        return chain_lock_for(root_id)

    monkeypatch.setattr(service, "_chain_lock_for", observe_chain_lock)
    monkeypatch.setattr(service.port, "start_agent", start_agent)
    monkeypatch.setattr(service.port, "view", lambda _rid: {"live": True, "status": "running"})
    monkeypatch.setattr(service, "_place", prepare_handoff)

    async def approve():
        return await service.approve(task_id, proof={"by": "session", "session": "sess1234"})

    async def handoff():
        return await service.hand_off(task_id, {"assignee": {"kind": "agent", "id": "claude"}})

    first, second = (approve, handoff) if winner == "approval" else (handoff, approve)
    active = asyncio.create_task(first())
    await asyncio.wait_for((starting if winner == "approval" else handoff_preparing).wait(), timeout=5)
    competing = asyncio.create_task(second(), name="competing-write")
    try:
        await asyncio.wait_for(queued.wait(), timeout=5)
    finally:
        release.set()
    result = await active
    with pytest.raises(tasks.Conflict):
        await competing

    saved = _stored(harness.root, task_id)
    children = [task for task in tasks.list_tasks(connection=CONN) if task.get("parent_task") == task_id]
    if winner == "approval":
        assert launches == ["codex"]
        assert result["status"] == saved["status"] == "running"
        assert children == []
        assert saved["assignment_history"] == parent["assignment_history"]
    else:
        assert launches == []
        assert saved["status"] == saved["approval"]["state"] == "withdrawn"
        assert children == [result["task"]]
        assert children[0]["status"] == "requested"
        assert saved["assignment_history"][-1]["task_id"] == children[0]["id"]

    async with _client(harness.app) as api:
        board = (await api.get(f"/api/task-board/{task_id}")).json()
    assert board["assignee"]["id"] == ("codex" if winner == "approval" else "claude")
    assert board["assignment_history"] == saved["assignment_history"]


async def test_handoff_returns_429_at_capacity_and_can_replace_a_pending_task(harness, monkeypatch):
    monkeypatch.setattr(tasks, "START_APPROVALS_PENDING_MAX", 1)
    service = harness.manager.task_service
    pending = await service.create({"connection": CONN, "request_id": "pending-at-limit", "agent_id": "codex", "task": "Review the changes"})
    finished = tasks.task_id_for(CONN, "finished-at-limit")
    _write_task(harness.root, finished, status="completed")
    body = {"assignee": {"kind": "agent", "id": "claude"}}

    async with _client(harness.app) as api:
        refused = await api.post(f"/api/task-board/{finished}/assignee", json=body)
        assert refused.status_code == 429, refused.text
        assert {task["id"] for task in tasks.list_tasks(connection=CONN)} == {finished, pending["id"]}
        replaced = await api.post(f"/api/task-board/{pending['id']}/assignee", json=body)
        assert replaced.status_code == 200, replaced.text
        assert replaced.json()["task"]["status"] == "requested"
        assert _stored(harness.root, pending["id"])["status"] == "withdrawn"


async def test_assignee_handoff_preserves_d609_and_appends_assignee_history_without_changing_manager(harness):
    """기존 담당 인계(D609)는 그대로 동작하면서 root Task 의 assignment_history 에 assignee 변경을 멱등 기록하고 manager 는 건드리지 않는다."""
    root = harness.root
    task_id = tasks.task_id_for(CONN, "handoff-keeps-manager")
    _write_task(root, task_id, status="requested", assignee={"agent_id": "codex"}, extra={
        "manager": {"kind": "personal_agent", "id": PA_ID},
        "manager_version": 1,
        "assignment_history": [{
            "seq": 1, "role": "manager", "action": "assigned",
            "from": None, "to": {"kind": "personal_agent", "id": PA_ID},
            "at": "2026-12-11T09:00:00Z", "by": {"kind": "human", "id": "human"},
        }],
    })

    async with _client(harness.app) as api:
        res1 = await api.post(f"/api/task-board/{task_id}/assignee", json={"assignee": {"kind": "agent", "id": "claude"}})
        assert res1.status_code == 200, res1.text
        # 같은 인계 재시도는 멱등이며 중복 이력을 쓰지 않는다
        res2 = await api.post(f"/api/task-board/{task_id}/assignee", json={"assignee": {"kind": "agent", "id": "claude"}})
        assert res2.status_code in (200, 409)
        detail = (await api.get(f"/api/task-board/{task_id}")).json()

    assert detail["manager"] == {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"}
    assert detail["assignee"] == {"kind": "agent", "id": "claude", "name": "Claude"}
    assignee_events = [h for h in detail["assignment_history"] if h["role"] == "assignee"]
    assert len(assignee_events) == 1
    assert assignee_events[0]["action"] == "reassigned"
    assert assignee_events[0]["from"] == {"kind": "agent", "id": "codex", "name": "Codex"}
    assert assignee_events[0]["to"] == {"kind": "agent", "id": "claude", "name": "Claude"}


async def test_filters_facets_and_engine_executor_projection(harness):
    """manager · executor 필터와 facets.managers, 그리고 엔진 스레드 실행의 executor 표시를 검증한다."""
    root = harness.root
    t1 = tasks.task_id_for(CONN, "filter-grok-codex")
    t2 = tasks.task_id_for(CONN, "filter-hermes-engine")
    t3 = tasks.task_id_for(CONN, "filter-unassigned")

    run_id = "20261211_094000_eeee6666"
    _write_run(root, run_id, agent_id="codex", status="completed", task_id=t1)
    _write_task(root, t1, status="completed", assignee={"agent_id": "codex"},
                runs=[{"run_id": run_id, "kind": "initial", "started_at": "2026-12-11T09:40:00Z", "resumed": False}],
                extra={"manager": {"kind": "personal_agent", "id": PA_ID}, "manager_version": 1})
    _write_task(root, t2, status="completed", assignee={"agent_id": "claude"},
                runs=[{"engine": {"thread_id": "00000000-0000-4000-8000-000000000001", "message_id": "msg_1", "run_id": "eng_1"},
                       "kind": "initial", "started_at": "2026-12-11T09:41:00Z"}],
                extra={"manager": {"kind": "agent", "id": "hermes"}, "manager_version": 1,
                       "runner": {"kind": "engine", "target": {"roster_agent": "claude", "name": "Claude"}, "model": "claude-sonnet"}})
    _write_task(root, t3, status="requested", assignee={"agent_id": "codex"})

    async with _client(harness.app) as api:
        all_board = (await api.get("/api/task-board")).json()
        mgr_facets = {(m["kind"], m["id"]): m["count"] for m in all_board["facets"]["managers"]}
        assert mgr_facets[("unassigned", "unassigned")] == 1
        assert mgr_facets[("personal_agent", PA_ID)] == 1
        assert mgr_facets[("agent", "hermes")] == 1

        by_grok = (await api.get("/api/task-board", params={"manager": f"personal_agent:{PA_ID}"})).json()
        assert [row["ref"] for row in by_grok["items"]] == [t1]

        by_hermes = (await api.get("/api/task-board", params={"manager": "agent:hermes"})).json()
        assert [row["ref"] for row in by_hermes["items"]] == [t2]
        assert by_hermes["items"][0]["executor"] == {"kind": "agent", "id": "claude", "name": "Claude", "model": "claude-sonnet", "runner": "engine"}

        by_exec_none = (await api.get("/api/task-board", params={"executor": "none"})).json()
        assert [row["ref"] for row in by_exec_none["items"]] == [t3]

        by_exec_codex = (await api.get("/api/task-board", params={"executor": "agent:codex"})).json()
        assert [row["ref"] for row in by_exec_codex["items"]] == [t1]

        bad_filter = await api.get("/api/task-board", params={"manager": "bad:format"})
        assert bad_filter.status_code == 400


async def test_security_boundaries_host_capability_require_human_reserved_and_tenant(harness, monkeypatch):
    """권한 · 인증 · 테넌트 · 예약 에이전트 · 연결 열쇠 · 멤버 투영 경계를 약화시키지 않는다."""
    root = harness.root
    assert route_capabilities.ROUTE_CAPABILITIES[("POST", "/api/task-board/{ref}/manager")] == route_capabilities.HOST
    pa_conn_doc = tasks.get_connection(PA_CONN)
    assert connection_keys.authorize(
        ("POST", "/api/task-board/{ref}/manager", {"ref": f"task_{'a' * 32}"}),
        b"",
        pa_conn_doc,
    ) == connection_keys.NOT_AN_ENDPOINT

    # 예약 어시스턴트(del)는 manager 로 지정 불가(403)
    task_id = tasks.task_id_for(CONN, "sec-reserved")
    _write_task(root, task_id, status="requested")
    async with _client(harness.app) as api:
        rev = (await api.get(f"/api/task-board/{task_id}")).json()["manager_revision"]
        res_del = await api.post(f"/api/task-board/{task_id}/manager", json={
            "manager": {"kind": "agent", "id": "del"},
            "base_manager_revision": rev,
        })
        assert res_del.status_code == 403

    # 승인 정책(require_human)이 켜졌을 때 토큰 호출은 403 session 요구
    monkeypatch.setattr(approval_policy, "load", lambda: {"mode": "session"})

    app_strict = FastAPI()
    _attach_human_handler(app_strict)

    @app_strict.middleware("http")
    async def attach_token(request, call_next):
        request.state.nabla_auth = {"kind": "token"}
        return await call_next(request)

    app_strict.include_router(tasks_api.make_router(harness.manager), prefix="/api")
    async with _client(app_strict) as api:
        denied = await api.post(f"/api/task-board/{task_id}/manager", json={"manager": {"kind": "agent", "id": "hermes"}})
    assert denied.status_code == 403
    assert denied.json().get("needs") == "session"

    # 테넌트 격리: 다른 테넌트의 personal_agent 를 manager 로 지정할 수 없다(404 비열거 거절)
    tasks.put_connection("tenant-a-pa", {"kind": "personal", "service": "grok", "tenant": "org-a", "can": {"report": True}, "allow": {"agents": ["codex"]}})
    reports.put_agent("tenant-a-agent", {"name": "Tenant A", "service": "grok-bot", "connection": "tenant-a-pa"}, now=reports.utc_now())
    tasks.put_connection("tenant-b-pa", {"kind": "personal", "service": "grok", "tenant": "org-b", "can": {"report": True}, "allow": {"agents": ["codex"]}})
    reports.put_agent("tenant-b-agent", {"name": "Tenant B", "service": "grok-bot", "connection": "tenant-b-pa"}, now=reports.utc_now())
    with pytest.raises(tasks.NotFound):
        tasks.resolve_manager({"kind": "personal_agent", "id": "tenant-b-agent"}, conn=tasks.get_connection("tenant-a-pa"))

    # 멤버 투영(member_row)은 manager_revision 과 내부 task_id 를 제거하고 경로를 가린다
    sample = {
        "ref": task_id,
        "title": "Demo",
        "manager": {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"},
        "manager_revision": "0123456789abcdef",
        "executor": {"kind": "agent", "id": "codex", "name": "Codex"},
        "assignment_history": [{
            "seq": 1,
            "role": "manager",
            "action": "reassigned",
            "from": {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"},
            "to": {"kind": "agent", "id": "hermes", "name": "Hermes"},
            "at": "2026-12-11T09:00:00Z",
            "by": {"kind": "human", "id": "human"},
            "task_id": task_id,
            "reason": r"Moved from C:\Users\secret\repo to Hermes",
        }],
    }
    projected = task_board.member_row(sample)
    assert "manager_revision" not in projected
    assert "task_id" not in projected["assignment_history"][0]
    assert projected["assignment_history"][0]["by"] == dict(task_board.MEMBER_OWNER)
    assert "secret" not in projected["assignment_history"][0]["reason"]


def test_cli_manager_subcommand_and_detail_rendering(capsys):
    """CLI `nabla tasks manager` · `--manager` · `--executor` · `render_detail` 의 REST 동등성을 검증한다."""
    calls: list[tuple[str, str, dict | None]] = []

    class FakeClient:
        def post(self, path, body):
            calls.append(("POST", path, body))
            return {
                "ref": "task_" + "a" * 32,
                "manager": body["manager"],
                "manager_revision": "fedcba9876543210",
            }

        def get(self, path):
            calls.append(("GET", path, None))
            if path.startswith("/api/task-board/task_"):
                return {"ref": path.rsplit("/", 1)[-1], "manager_revision": "1111222233334444"}
            return {
                "schema": "nabla.task_board/1",
                "items": [],
                "total": 0,
            }

        def close(self):
            pass

    p = task_board_cli.parser()
    ref = "task_" + "a" * 32

    args_set = p.parse_args(["manager", ref, "--agent", "hermes", "--base-manager-revision", "0123456789abcdef", "--reason", "Shift manager", "--json"])
    assert task_board_cli.main(args_set, client=FakeClient()) == 0
    assert calls[-1] == ("POST", f"/api/task-board/{ref}/manager", {
        "manager": {"kind": "agent", "id": "hermes"},
        "base_manager_revision": "0123456789abcdef",
        "reason": "Shift manager",
    })
    assert json.loads(capsys.readouterr().out)["manager_revision"] == "fedcba9876543210"

    args_clear = p.parse_args(["manager", ref, "--unassign"])
    assert task_board_cli.main(args_clear, client=FakeClient()) == 0
    assert calls[-1] == ("POST", f"/api/task-board/{ref}/manager", {
        "manager": None,
        "base_manager_revision": "1111222233334444",
    })
    assert "Unassigned" in capsys.readouterr().out

    args_list = p.parse_args(["list", "--manager", "personal_agent:grok-bot", "--executor", "agent:codex"])
    assert task_board_cli.main(args_list, client=FakeClient()) == 0
    assert "manager=personal_agent%3Agrok-bot" in calls[-1][1]
    assert "executor=agent%3Acodex" in calls[-1][1]

    rendered = task_board_cli.render_detail({
        "title": "Build auth",
        "status": "done",
        "assignee": {"kind": "agent", "id": "codex", "name": "Codex"},
        "manager": {"kind": "personal_agent", "id": "grok-bot", "name": "Grok Bot"},
        "executor": {"kind": "agent", "id": "codex", "name": "Codex"},
        "requester": {"kind": "external", "name": "Claude"},
        "scope": {"kind": "personal"},
        "ref": ref,
        "assignment_history": [{
            "seq": 1,
            "role": "manager",
            "action": "assigned",
            "from": None,
            "to": {"kind": "personal_agent", "id": "grok-bot", "name": "Grok Bot"},
            "at": "2026-12-11T09:00:00Z",
        }],
    })
    assert "Manager    Grok Bot" in rendered
    assert "Executor   Codex" in rendered
    assert "Assignment history" in rendered
    assert "Unassigned -> Grok Bot" in rendered


# ── PR #914 리뷰 회귀 테스트 (P1 6건 · P2 4건) ───────────────────────────────

@pytest.mark.parametrize("depth", [1, 51])
async def test_p1_1_concurrent_child_start_and_root_set_manager_serialize_without_violating_running_invariant(root, monkeypatch, depth):
    """P1-1: 자식 Task 의 승인/실행 시작과 root Task 의 set_manager 가 같은 사슬 잠금으로 직렬화되어 실행 시작 중 409 거절 불변식이 깨지지 않는다."""
    root_id = tasks.task_id_for(CONN, "race-root")
    child_id = tasks.task_id_for(CONN, "race-child")
    _write_task(root, root_id, status="completed", extra={"manager": {"kind": "personal_agent", "id": PA_ID}, "manager_version": 1})
    parent_id = root_id
    for index in range(depth - 1):
        descendant = tasks.task_id_for(CONN, f"race-child-{index}")
        _write_task(root, descendant, status="completed", parent_task=parent_id)
        parent_id = descendant
    _write_task(root, child_id, status="requested", parent_task=parent_id, assignee={"agent_id": "codex"})
    # 실제 지문 설정(승인 문 통과용)
    child_doc = _stored(root, child_id)
    child_doc["fingerprint"] = tasks.fingerprint_of(child_doc)
    (root / "inbox" / "tasks" / f"{child_id}.json").write_text(json.dumps(child_doc), encoding="utf-8")

    started_evt = asyncio.Event()
    release_evt = asyncio.Event()
    live_runs: set[str] = set()
    stopped: list[str] = []

    class SlowStartPort:
        async def start_agent(self, **_kw):
            started_evt.set()
            await release_evt.wait()
            rid = "20261212_120000_cafe1111"
            live_runs.add(rid)
            return rid

        async def start_team(self, **_kw):
            raise AssertionError("unused")

        def stop(self, run_id: str) -> bool:
            stopped.append(run_id)
            return True

        def view(self, run_id: str):
            return {"live": True, "waiting": False} if run_id in live_runs else None

    service = tasks.TaskService(SlowStartPort())
    queued = asyncio.Event()
    lock_keys = []
    chain_lock_for = service._chain_lock_for

    def observe_chain_lock(chain_id):
        lock_keys.append(chain_id)
        if len(lock_keys) == 2:
            queued.set()
        return chain_lock_for(chain_id)

    monkeypatch.setattr(service, "_chain_lock_for", observe_chain_lock)
    rev = tasks.manager_revision_of(_stored(root, root_id))

    approve_task = asyncio.create_task(service.approve(child_id, proof={"by": "session", "session": "sess1234"}))
    await started_evt.wait()

    # 자식 Task 실행 시작 도중 root Task 관리자 변경 요청 -> 사슬 잠금에서 대기한 뒤 자식이 running 이 되자마자 409 거절!
    mgr_task = asyncio.create_task(service.set_manager(root_id, {
        "manager": {"kind": "agent", "id": "hermes"},
        "base_manager_revision": rev,
    }, proof={"by": "session", "session": "sess1234"}))
    try:
        await asyncio.wait_for(queued.wait(), timeout=5)
        assert not mgr_task.done()
    finally:
        release_evt.set()

    approved = await approve_task
    assert approved["status"] == "running"
    with pytest.raises(tasks.Conflict, match="running"):
        await mgr_task
    assert lock_keys == [root_id, root_id]
    assert stopped == []  # 기존 실행 미중단
    assert tasks.manager_of(_stored(root, root_id))["id"] == PA_ID


async def test_p1_2_base_manager_revision_is_mandatory_and_get_task_snapshot_is_consistent(harness, monkeypatch):
    """P1-2: base_manager_revision 생략 시 400 거절(CAS 우회 불가), GET /api/tasks/{id} 는 단일 스냅샷에서 manager 와 manager_revision 을 일관되게 반환한다."""
    root = harness.root
    task_id = tasks.task_id_for(CONN, "p1-2-cas-mandatory")
    _write_task(root, task_id, status="requested", extra={"manager": {"kind": "personal_agent", "id": PA_ID}, "manager_version": 1})

    async with _client(harness.app) as api:
        omitted = await api.post(f"/api/task-board/{task_id}/manager", json={"manager": {"kind": "agent", "id": "hermes"}})
        assert omitted.status_code == 400
        assert "base_manager_revision" in omitted.json()["detail"]

        null_rev = await api.post(f"/api/task-board/{task_id}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"},
            "base_manager_revision": None,
        })
        assert null_rev.status_code == 400

        # GET /api/tasks/{id} 가 task_contracts 이후 별도 tasks.read_task(root_ref) 를 호출해 엇갈린 판을 만들지 않음을 검증
        orig_contracts = task_board.task_contracts
        mutated = False

        def spy_contracts(rows, manager, **kwargs):
            nonlocal mutated
            out = orig_contracts(rows, manager, **kwargs)
            if not mutated:
                mutated = True
                # 스냅샷 직후 디스크의 manager 가 바뀌어도 이미 만든 응답의 manager 와 manager_revision 은 같은 스냅샷 쌍이어야 한다
                doc = _stored(root, task_id)
                doc["manager"] = {"kind": "agent", "id": "hermes", "name": "Hermes"}
                doc["manager_version"] = 2
                (root / "inbox" / "tasks" / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")
            return out

        monkeypatch.setattr(task_board, "task_contracts", spy_contracts)
        resp = await api.get(f"/api/tasks/{task_id}")
        assert resp.status_code == 200, resp.text
        board = resp.json()["board"]
        # 반환된 manager(Grok Bot 또는 Hermes)와 manager_revision 은 반드시 같은 스냅샷의 쌍이어야 한다
        expected_v1 = tasks.manager_revision_of({"id": task_id, "manager": {"kind": "personal_agent", "id": PA_ID}, "manager_version": 1})
        expected_v2 = tasks.manager_revision_of({"id": task_id, "manager": {"kind": "agent", "id": "hermes"}, "manager_version": 2})
        if board["manager"]["id"] == PA_ID:
            assert board["manager_revision"] == expected_v1
        else:
            assert board["manager"]["id"] == "hermes" and board["manager_revision"] == expected_v2


async def test_p1_3_initial_manager_participates_in_idempotency_fingerprint_and_report_draft(harness):
    """P1-3: 같은 request_id 에 초기 관리자만 다른 요청은 409 충돌이고, 대기 중 관리자 변경 후에도 승인이 깨지지 않으며, 보고 위임 초안의 request_id 도 초기 관리자를 반영한다."""
    root = harness.root
    async with _client(harness.app) as api:
        first = await api.post("/api/tasks", json={
            "connection": CONN,
            "request_id": "idem-mgr-1",
            "agent_id": "codex",
            "task": "Check billing sync",
            "manager": {"kind": "personal_agent", "id": PA_ID},
        })
        assert first.status_code == 200, first.text
        tid = first.json()["id"]

        # 같은 request_id + 같은 manager -> 멱등 재응답(200)
        same = await api.post("/api/tasks", json={
            "connection": CONN,
            "request_id": "idem-mgr-1",
            "agent_id": "codex",
            "task": "Check billing sync",
            "manager": {"kind": "personal_agent", "id": PA_ID},
        })
        assert same.status_code == 200 and same.json()["id"] == tid

        # 같은 request_id + 다른 manager -> 409 충돌
        diff_mgr = await api.post("/api/tasks", json={
            "connection": CONN,
            "request_id": "idem-mgr-1",
            "agent_id": "codex",
            "task": "Check billing sync",
            "manager": {"kind": "agent", "id": "hermes"},
        })
        assert diff_mgr.status_code == 409

        # 같은 request_id + manager 생략 -> 409 충돌
        no_mgr = await api.post("/api/tasks", json={
            "connection": CONN,
            "request_id": "idem-mgr-1",
            "agent_id": "codex",
            "task": "Check billing sync",
        })
        assert no_mgr.status_code == 409

        # 대기 중 Task 의 관리자를 변경해도 initial_manager 기반 fingerprint 는 불변이라 승인 검사가 깨지지 않는다
        rev = (await api.get(f"/api/task-board/{tid}")).json()["manager_revision"]
        changed = await api.post(f"/api/task-board/{tid}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"},
            "base_manager_revision": rev,
        })
        assert changed.status_code == 200
        stored = _stored(root, tid)
        assert tasks.fingerprint_of(stored) == stored["fingerprint"]

    # reports.delegation_draft: manager 차이에 따라 request_id 가 구별되고, 생략 시 기존 해시 유지
    agent_doc = reports.get_agent(PA_ID)
    conn_doc = tasks.get_connection(PA_CONN)
    fake_report = {"id": "rpt_" + "1" * 32, "personal_agent": PA_ID, "connection": PA_CONN, "duty": None, "suggested_tasks": []}
    d_none = reports.delegation_draft(fake_report, agent_doc, conn_doc, {"agent_id": "codex", "task": "Run checks"})
    d_grok = reports.delegation_draft(fake_report, agent_doc, conn_doc, {
        "agent_id": "codex", "task": "Run checks", "manager": {"kind": "personal_agent", "id": PA_ID},
    })
    d_hermes = reports.delegation_draft(fake_report, agent_doc, conn_doc, {
        "agent_id": "codex", "task": "Run checks", "manager": {"kind": "agent", "id": "hermes"},
    })
    assert len({d_none["request_id"], d_grok["request_id"], d_hermes["request_id"]}) == 3


async def test_p1_4_handoff_write_failure_rolls_back_atomically_without_losing_history_or_leaving_orphan_child(root, monkeypatch):
    """P1-4: hand_off 커밋 중 root Task 쓰기가 실패하면 자식 생성 · 부모 철회를 모두 원복해 부분 상태를 남기지 않는다."""
    task_id = tasks.task_id_for(CONN, "atomic-handoff-root")
    _write_task(root, task_id, status="requested", assignee={"agent_id": "codex"}, extra={
        "manager": {"kind": "personal_agent", "id": PA_ID},
        "manager_version": 1,
    })
    before_bytes = (root / "inbox" / "tasks" / f"{task_id}.json").read_bytes()

    real_write = tasks._write_task

    def fail_on_root(doc):
        if doc.get("id") == task_id:
            raise OSError("synthetic disk error on root history write")
        return real_write(doc)

    monkeypatch.setattr(tasks, "_write_task", fail_on_root)
    service = tasks.TaskService(tasks_api.ServerRuns(SimpleNamespace(handles={}, approvals=None, launchers=None)))
    with pytest.raises(OSError, match="synthetic disk error"):
        await service.hand_off(task_id, {"assignee": {"kind": "agent", "id": "claude"}}, auth={"kind": "session", "session": "sess9999"})

    # 자식 파일이 롤백 삭제되었고 root Task 는 철회되지 않은 원래 바이트 그대로다
    task_files = sorted(p.name for p in (root / "inbox" / "tasks").glob("task_*.json"))
    assert task_files == [f"{task_id}.json"]
    assert (root / "inbox" / "tasks" / f"{task_id}.json").read_bytes() == before_bytes


async def test_p1_5_executor_reads_real_model_and_model_ref_without_inferential_fallback(harness):
    """P1-5: executor 는 node_executions[].model/model_ref 와 실제 실행된 노드의 agent_ref 를 읽으며, 증거가 없으면 선언된 노드나 assignee 로 추론하지 않는다."""
    root = harness.root
    t_real = tasks.task_id_for(CONN, "exec-real-fields")
    t_model_only = tasks.task_id_for(CONN, "exec-direct-model")
    t_empty_exec = tasks.task_id_for(CONN, "exec-empty-evidence")
    t_missing_run = tasks.task_id_for(CONN, "exec-missing-run")
    t_engine_no_target = tasks.task_id_for(CONN, "exec-engine-no-target")

    # 1) 실제 TeamRunner 기록 형식(node / model / model_ref, agent_id 없음)
    r_real = "20261212_121000_aaaa0001"
    _write_run(
        root, r_real, agent_id="codex", status="completed", task_id=t_real,
        nodes=[{"id": "step1", "kind": "agent", "agent_ref": "codex"}],
        node_executions=[{"node": "step1", "model": "codex", "model_ref": {"id": "codex", "submodel": "gpt-5.3-codex"}, "status": "ok"}],
    )
    _write_task(root, t_real, status="completed", assignee={"agent_id": "claude"},
                runs=[{"run_id": r_real, "kind": "initial", "started_at": "2026-12-12T12:10:00Z"}])

    # 2) 직접 모델 실행(agent_ref 없는 노드, model/model_ref 만 존재)
    r_model = "20261212_121100_aaaa0002"
    _write_run(
        root, r_model, agent_id="codex", status="completed", structure_id="model_o3", task_id=t_model_only,
        nodes=[{"id": "step1", "kind": "model"}],
        node_executions=[{"node": "step1", "model": "o3", "model_ref": {"id": "o3", "submodel": "o3-high"}, "status": "ok"}],
    )
    _write_task(root, t_model_only, status="completed", assignee={"agent_id": "codex"},
                runs=[{"run_id": r_model, "kind": "initial", "started_at": "2026-12-12T12:11:00Z"}])

    # 3) node_executions 가 비었거나 skipped 뿐 -> 선언된 노드나 assignee 로 추론하지 않고 None
    r_empty = "20261212_121200_aaaa0003"
    _write_run(
        root, r_empty, agent_id="codex", status="failed", task_id=t_empty_exec,
        nodes=[{"id": "step1", "kind": "agent", "agent_ref": "codex"}],
        node_executions=[{"node": "step1", "model": "codex", "status": "skipped"}],
    )
    _write_task(root, t_empty_exec, status="failed", assignee={"agent_id": "codex"},
                runs=[{"run_id": r_empty, "kind": "initial", "started_at": "2026-12-12T12:12:00Z"}])

    # 4) run.json 이 없는 Task -> assignee 로 추론하지 않고 None
    _write_task(root, t_missing_run, status="completed", assignee={"agent_id": "codex"},
                runs=[{"run_id": "20261212_121300_aaaa0004", "kind": "initial", "started_at": "2026-12-12T12:13:00Z"}])

    # 5) 엔진 스레드 기록에 runner.target 이 없으면 assignee 로 추론하지 않고 None
    _write_task(root, t_engine_no_target, status="completed", assignee={"agent_id": "claude"},
                runs=[{"engine": {"thread_id": "00000000-0000-4000-8000-000000000099", "message_id": "m1", "run_id": "e1"},
                       "kind": "initial", "started_at": "2026-12-12T12:14:00Z"}])

    async with _client(harness.app) as api:
        d_real = (await api.get(f"/api/task-board/{t_real}")).json()
        d_model = (await api.get(f"/api/task-board/{t_model_only}")).json()
        d_empty = (await api.get(f"/api/task-board/{t_empty_exec}")).json()
        d_missing = (await api.get(f"/api/task-board/{t_missing_run}")).json()
        d_eng_none = (await api.get(f"/api/task-board/{t_engine_no_target}")).json()

    assert d_real["executor"] == {"kind": "agent", "id": "codex", "name": "Codex", "model": "gpt-5.3-codex", "runner": "nabla"}
    assert d_model["executor"] == {"kind": "model", "id": "o3", "name": "Codex", "model": "o3-high", "runner": "nabla"}
    assert d_empty["executor"] is None
    assert d_missing["executor"] is None
    assert d_eng_none["executor"] is None


async def test_p1_6_engine_tasks_list_exposes_structured_manager_executor_and_full_history(harness, monkeypatch):
    """P1-6: 엔진 MCP `nabla_tasks_list`(`chat_engine.tasks_list`)가 구조화된 manager · executor · 전체 assignmentHistory 를 반환한다."""
    from backend import chat_engine

    root = harness.root
    task_id = tasks.task_id_for(CONN, "engine-list-parity")
    run_id = "20261212_122000_bbbb0001"
    _write_run(
        root, run_id, agent_id="codex", status="completed", task_id=task_id,
        nodes=[{"id": "n1", "kind": "agent", "agent_ref": "codex"}],
        node_executions=[{"node": "n1", "model": "codex", "model_ref": {"id": "codex", "submodel": "gpt-5.3-codex"}, "status": "ok"}],
    )
    history = [
        {"seq": i + 1, "role": "manager", "action": "reassigned", "from": {"kind": "agent", "id": "hermes", "name": "Hermes"},
         "to": {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"}, "at": "2026-12-12T12:20:00Z",
         "by": {"kind": "human", "id": "sess1234"}}
        for i in range(55)
    ]
    _write_task(root, task_id, status="completed", assignee={"agent_id": "codex"},
                runs=[{"run_id": run_id, "kind": "initial", "started_at": "2026-12-12T12:20:00Z"}],
                extra={"manager": {"kind": "personal_agent", "id": PA_ID}, "manager_version": 55, "assignment_history": history})

    monkeypatch.setattr(chat_engine, "_caller_agent", lambda params: None)
    monkeypatch.setattr(chat_engine, "_thread_board_scope", lambda thread, scopes: ("personal", None))
    caller = {"threadId": "t-1", "agentId": "reviewer"}
    out = chat_engine.tasks_list({**caller, "manager": f"personal_agent:{PA_ID}", "executor": "agent:codex"},
                                 manager=harness.manager)
    row = next(it for it in out["items"] if it["ref"] == task_id)
    assert row["manager"] == {"kind": "personal_agent", "id": PA_ID, "name": "Grok Bot"}
    assert row["executor"] == {"kind": "agent", "id": "codex", "name": "Codex", "model": "gpt-5.3-codex"}
    assert len(row["assignmentHistory"]) == 55
    assert chat_engine.tasks_list({**caller, "manager": f"personal_agent:{PA_ID}", "executor": "none"},
                                  manager=harness.manager)["items"] == []


async def test_pre_call_failure_has_no_executor_on_board_or_connection_reads(harness):
    task_id = tasks.task_id_for(CONN, "exec-failed-before-model-call")
    run_id = "20261212_121000_aaaa0005"
    _write_run(
        harness.root, run_id, status="failed", task_id=task_id,
        nodes=[{"id": "n1", "kind": "agent", "agent_ref": "codex"}],
        node_executions=[{"node": "n1", "model": None, "agent_ref": "codex", "status": "failed"}],
    )
    _write_task(harness.root, task_id, status="failed", runs=[{"run_id": run_id, "kind": "initial"}])

    async with _client(harness.app) as api:
        assert (await api.get(f"/api/task-board/{task_id}")).json()["executor"] is None
        detail = await api.get(f"/api/tasks/{task_id}", params={"connection": CONN})
        assert detail.json()["board"]["executor"] is None


async def test_connection_list_and_detail_both_omit_manager_revision(harness):
    task_id = tasks.task_id_for(CONN, "connection-manager-revision")
    doc = _write_task(harness.root, task_id, extra={"manager": {"kind": "agent", "id": "hermes"}, "manager_version": 1})
    async with _client(harness.app) as api:
        for params in ({}, {"connection": CONN}):
            rows = (await api.get("/api/tasks", params=params)).json()["tasks"]
            listed = next(row["board"] for row in rows if row["id"] == task_id)
            detail = (await api.get(f"/api/tasks/{task_id}", params=params)).json()["board"]
            assert listed["manager"] == detail["manager"] == {"kind": "agent", "id": "hermes", "name": "Hermes"}
            if params:
                assert "manager_revision" not in listed and "manager_revision" not in detail
            else:
                assert listed["manager_revision"] == detail["manager_revision"] == tasks.manager_revision_of(doc)


@pytest.mark.parametrize("tailnet_auth", [
    {"kind": "session", "session": "s987654321", "tailnet": "alice@example.ts"},
    {"kind": "tailnet", "login": "alice@example.ts"},
])
async def test_p2_actors_revision_keys_and_host_tenant_parity(harness, monkeypatch, tailnet_auth):
    """P2-2/P2-3/P2-4: 실제 행위자 ID 기록(인계 포함), 동일 초 내 이력 변경 시 보드 revision 갱신, 호스트 set_manager 의 테넌트 격리 일치를 검증한다."""
    root = harness.root
    assert "manager_revision" in task_board._REVISION_KEYS
    assert "assignment_history" in task_board._REVISION_KEYS

    # P2-2: 인계(hand_off)와 관리자 변경 모두 인증 방식("session"/"token") 대신 실제 행위자 식별자를 기록한다
    t_actor = tasks.task_id_for(CONN, "p2-actor-check")
    _write_task(root, t_actor, status="requested", assignee={"agent_id": "codex"})

    app_tailnet = FastAPI()
    _attach_human_handler(app_tailnet)
    monkeypatch.setattr(approval_policy, "load", lambda: {"mode": "none"})

    @app_tailnet.middleware("http")
    async def attach_tailnet(request, call_next):
        request.state.nabla_auth = tailnet_auth
        return await call_next(request)

    app_tailnet.include_router(tasks_api.make_router(harness.manager), prefix="/api")
    async with _client(app_tailnet) as api:
        before = (await api.get(f"/api/task-board/{t_actor}")).json()
        # P2-3: 같은 updated_at 초 안에서 manager_revision / assignment_history 변경이 보드 revision 을 바꾼다
        changed = await api.post(f"/api/task-board/{t_actor}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"},
            "base_manager_revision": before["manager_revision"],
        })
        assert changed.status_code == 200
        mid = (await api.get(f"/api/task-board/{t_actor}")).json()
        assert mid["revision"] != before["revision"]
        assert mid["assignment_history"][-1]["by"] == {"kind": "human", "id": "alice@example.ts"}

        handed = await api.post(f"/api/task-board/{t_actor}/assignee", json={"assignee": {"kind": "agent", "id": "claude"}})
        assert handed.status_code == 200
        after = (await api.get(f"/api/task-board/{t_actor}")).json()
        assert after["assignment_history"][-1]["role"] == "assignee"
        assert after["assignment_history"][-1]["by"] == {"kind": "human", "id": "alice@example.ts"}

    # P2-4: 호스트 set_manager 도 생성 경로와 동일한 테넌트 격리 정책을 집행한다
    tasks.put_connection("ten-a-conn", {"kind": "personal", "service": "grok", "tenant": "org-a", "can": {"report": True}, "allow": {"agents": ["codex"]}})
    reports.put_agent("ten-a-pa", {"name": "Tenant A PA", "service": "grok-bot", "connection": "ten-a-conn"}, now=reports.utc_now())
    tasks.put_connection("ten-b-conn", {"kind": "personal", "service": "grok", "tenant": "org-b", "can": {"report": True}, "allow": {"agents": ["codex"]}})
    reports.put_agent("ten-b-pa", {"name": "Tenant B PA", "service": "grok-bot", "connection": "ten-b-conn"}, now=reports.utc_now())

    t_tenant = tasks.task_id_for("ten-a-conn", "tenant-a-task")
    _write_task(root, t_tenant, connection="ten-a-conn", status="requested", assignee={"agent_id": "codex"})
    t_local = tasks.task_id_for(CONN, "local-no-tenant-task")
    _write_task(root, t_local, connection=CONN, status="requested", assignee={"agent_id": "codex"})

    async with _client(harness.app) as api:
        rev_ta = (await api.get(f"/api/task-board/{t_tenant}")).json()["manager_revision"]
        # 다른 테넌트의 PA -> 404 거절
        cross_pa = await api.post(f"/api/task-board/{t_tenant}/manager", json={
            "manager": {"kind": "personal_agent", "id": "ten-b-pa"},
            "base_manager_revision": rev_ta,
        })
        assert cross_pa.status_code == 404
        # 테넌트 연결에 허락되지 않은 에이전트(hermes) -> 403 거절
        disallowed_agent = await api.post(f"/api/task-board/{t_tenant}/manager", json={
            "manager": {"kind": "agent", "id": "hermes"},
            "base_manager_revision": rev_ta,
        })
        assert disallowed_agent.status_code == 403
        # 같은 테넌트의 PA -> 200 성공
        same_pa = await api.post(f"/api/task-board/{t_tenant}/manager", json={
            "manager": {"kind": "personal_agent", "id": "ten-a-pa"},
            "base_manager_revision": rev_ta,
        })
        assert same_pa.status_code == 200

        # 비테넌트 Task 에 테넌트 귀속 PA 지정 -> 404 거절(대칭 격리)
        rev_loc = (await api.get(f"/api/task-board/{t_local}")).json()["manager_revision"]
        cross_back = await api.post(f"/api/task-board/{t_local}/manager", json={
            "manager": {"kind": "personal_agent", "id": "ten-a-pa"},
            "base_manager_revision": rev_loc,
        })
        assert cross_back.status_code == 404
