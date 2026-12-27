"""Tasks 보드 라우트(D590) — `GET /api/task-board` · `GET /api/task-board/{ref}`.

앱 전체(`create_app`) 대신 `tasks_api.make_router` 만 얹은 작은 앱을 쓴다 — 보드 라우트는 그 함수 안에서 붙으므로 실제 배선 그대로이고, 위임 Task 의 상태를 따라 적는
`TaskService` 가 Task 라우트와 같은 인스턴스인지도 잰다. 계정 세션의 문은 능력 표의 고정 시험으로 잰다(표의 완전성은 `test_route_capabilities.py` 가 맡는다).
"""
from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend import route_capabilities, storage, task_board, tasks_api


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    (tmp_path / "registry" / "roster").mkdir(parents=True)
    (tmp_path / "registry" / "roster" / "codex.json").write_text(json.dumps({"id": "codex", "name": "Codex"}), encoding="utf-8")
    task_board._view_cache.clear()
    task_board._name_cache.clear()
    return tmp_path


def _run(root, run_id, *, status="failed", **fields):
    folder = root / "runs" / "2026-11-06" / f"run_{run_id}"
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"run_id": run_id, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "status": status, "query": "Fix the login race",
           "structure": {"meta": {"id": "agent_codex", "name": "Agent · Codex"}, "graph": {"nodes": [{"id": "agent", "agent_ref": "codex"}]}},
           "final_output": "Patched the race", **fields}
    (folder / "run.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def app(root):
    manager = SimpleNamespace(handles={}, approvals=None, launchers=None)
    router = tasks_api.make_router(manager)
    application = FastAPI()
    application.include_router(router, prefix="/api")
    application.state.manager = manager
    return application


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_the_list_and_the_detail_share_one_task_identity(app, root):
    _run(root, "r_one")
    async with _client(app) as api:
        listed = await api.get("/api/task-board")
        assert listed.status_code == 200
        body = listed.json()
        assert [item["ref"] for item in body["items"]] == ["run-r_one"]
        assert body["items"][0]["status"] == "failed" and body["items"][0]["assignee"]["name"] == "Codex"
        assert body["facets"]["kinds"] == {"personal": 1, "team": 0}
        detail = await api.get("/api/task-board/run-r_one")
        assert detail.status_code == 200
        doc = detail.json()
        assert doc["ref"] == "run-r_one" and doc["retry"] == {"available": True, "run_id": "r_one", "reason": None}
        assert doc["result"]["text"] == "Patched the race"


async def test_queries_are_checked_and_unknown_refs_are_404(app, root):
    async with _client(app) as api:
        bad = await api.get("/api/task-board", params={"kind": "everything"})
        assert bad.status_code == 400 and "everything" not in bad.text
        assert (await api.get("/api/task-board", params={"project": "nope"})).status_code == 400
        missing = await api.get("/api/task-board/run-nothing")
        assert missing.status_code == 404 and missing.json()["detail"] == "Task not found"
        assert (await api.get("/api/task-board/not a ref")).status_code == 404


async def test_the_board_reads_delegated_tasks_through_the_task_service_of_the_task_routes(root, monkeypatch):
    manager = SimpleNamespace(handles={}, approvals=None, launchers=None)
    seen = []
    real = task_board.Board

    def board(service=None, manager=None, **kwargs):                  # 보드를 만드는 자리만 엿본다(이름 갈아 끼우기 - 던더 접근 없이)
        seen.append(service)
        return real(service, manager, **kwargs)

    monkeypatch.setattr(task_board, "Board", board)
    tasks_api.make_router(manager)
    assert seen and seen[0] is manager.task_service                 # Task 라우트와 같은 인스턴스 - 같은 Task 의 잠금이 둘로 갈리지 않는다


def test_the_board_reads_are_read_and_the_sources_stay_host_only():
    """D601 - 보드의 읽기 둘은 `read` 다(처리기가 계정 세션을 그 사람의 조직의 일로 거른다, D590 PRD §13 Q6 의 답). 원본과 갱신은 그대로 `host` 다."""
    for path in ("/api/task-board", "/api/task-board/{ref}"):
        assert route_capabilities.ROUTE_CAPABILITIES[("GET", path)] is route_capabilities.READ
        found = ("GET", path, {})
        assert route_capabilities.account_route_allowed(found, "viewer") and route_capabilities.account_route_allowed(found, "editor")
        assert not route_capabilities.account_route_allowed(found, "owner")                    # 주인의 계정 세션(다른 기기의 로비)은 앱이 아니다 - 닫힌 채다
    for key in (("GET", "/api/tasks"), ("GET", "/api/tasks/{task_id}"), ("POST", "/api/tasks/{task_id}/stop"), ("GET", "/api/runs"),
                ("GET", "/api/chat/sessions")):
        assert route_capabilities.ROUTE_CAPABILITIES[key] is route_capabilities.HOST, key
    # 보드가 새로 연 쓰기는 없다. 기존 Editor 의 `run`(run 멈춤 · 승인 거절)은 그대로다 - `account_run_scope.require_shared_run` 이 출처 없는 manual · web 팀 run 과
    # 그 계보만 받는다(D601 이 적은 기존 예외, 시험은 tests/surface/test_role_capabilities.py 의 `test_editor_stop_*`)
    assert route_capabilities.ROUTE_CAPABILITIES[("POST", "/api/runs/{run_id}/stop")] is route_capabilities.RUN


def _seat(app, auth):
    """인증 미들웨어 대신 - 서버가 인증한 신원(`request.state.nabla_auth`)을 앉힌다."""
    @app.middleware("http")
    async def seat(request, call_next):
        request.state.nabla_auth = auth
        return await call_next(request)


ADA = "usr_" + "a" * 32


async def test_an_account_session_sees_only_what_the_team_judge_grants_and_query_values_cannot_widen_it(app, root, monkeypatch):
    _run(root, "r_one")
    asked = []
    monkeypatch.setattr(task_board, "_member_source", lambda base, uid: asked.append(uid) or frozenset())
    _seat(app, {"kind": "account", "session": "k", "user_id": ADA, "access_role": "editor", "remote": True})
    async with _client(app) as api:
        listed = await api.get("/api/task-board", params={"scope": "all", "owner": "1", "role": "owner", "member": "usr_" + "b" * 32})
        assert listed.status_code == 200
        body = listed.json()
        assert body["items"] == [] and body["total"] == 0 and body["facets"]["scopes"]["personal"]["total"] == 0
        missing, real = await api.get("/api/task-board/run-r_missing"), await api.get("/api/task-board/run-r_one")
        assert (missing.status_code, real.status_code) == (404, 404) and missing.json() == real.json()      # 있는 일도 없는 일과 같은 답이다
    assert set(asked) == {ADA}                                                                       # 서버가 인증한 id 만 판정에 갔다


async def test_without_a_team_judge_or_a_person_id_an_account_session_sees_nothing(app, root, monkeypatch):
    _run(root, "r_one")
    monkeypatch.setattr(task_board, "_member_source", None)                                         # 공개판 - 팀 층이 없다
    _seat(app, {"kind": "account", "session": "k", "user_id": ADA, "access_role": "viewer", "remote": True})
    async with _client(app) as api:
        assert (await api.get("/api/task-board")).json()["items"] == []
    monkeypatch.setattr(task_board, "_member_source", lambda base, uid: frozenset({"org_" + "1" * 32}))
    assert task_board.member_orgs(root, None) == frozenset() and task_board.member_orgs(root, "") == frozenset()
    monkeypatch.setattr(task_board, "_member_source", lambda base, uid: (_ for _ in ()).throw(RuntimeError("broken")))
    assert task_board.member_orgs(root, ADA) == frozenset()                                          # 깨진 판정은 닫힌다


async def test_the_owner_board_never_asks_the_member_judge(app, root, monkeypatch):
    _run(root, "r_one")
    monkeypatch.setattr(task_board, "_member_source", lambda base, uid: (_ for _ in ()).throw(AssertionError("asked for the owner")))
    async with _client(app) as api:
        assert [it["ref"] for it in (await api.get("/api/task-board")).json()["items"]] == ["run-r_one"]
        assert (await api.get("/api/task-board/run-r_one")).status_code == 200


# ── D597: 계약의 거름 · 쪽 · 연결 범위의 계약 칸 ───────────────────────────────────
def _task(root, task_id, *, status="requested", runs=(), **fields):
    folder = root / "inbox" / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    doc = {"schema": 1, "id": task_id, "connection": "grok-bot", "service": "grok", "request_id": task_id[-8:], "assignee": {"agent_id": "codex"},
           "brief": {"task": "Fix the login race", "context": "", "completion_criteria": []}, "workspace_ref": None, "workspace": None,
           "permission": "plan", "origin": None, "source": {"kind": "chat"}, "parent_task": None,
           "approval": {"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None},
           "runs": [{"run_id": r, "kind": "initial", "resumed": False, "started_at": stamp} for r in runs], "status": status,
           "result": {"summary": "", "run_status": status}, "created_at": stamp, "updated_at": stamp, **fields}
    (folder / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")


async def test_contract_filters_reach_the_board_and_bad_values_are_400(app, root):
    _run(root, "r_failed", status="failed")
    _run(root, "r_done", status="completed")
    async with _client(app) as api:
        body = (await api.get("/api/task-board", params={"scope": "personal", "phase": "done", "status": "failed"})).json()
        assert body["schema"] == "nabla.task_board/1" and [it["ref"] for it in body["items"]] == ["run-r_failed"]
        assert body["items"][0]["outcome"] == "failed" and body["items"][0]["phase"] == "done"
        assert body["facets"]["phases"] == {"in_progress": 0, "done": 2} and "scopes" in body["facets"]
        assert (await api.get("/api/task-board", params={"assignee": "agent:codex"})).json()["total"] == 2
        for params in ({"scope": "team"}, {"org": "org_" + "a" * 32}, {"phase": "finished"}, {"status": "happy"},
                       {"assignee": "person:ada"}, {"since": "soon"}, {"cursor": "not a cursor"}, *([{"since": "0001-01-01T00:00:00"}] if os.name == "nt" else [])):
            bad = await api.get("/api/task-board", params=params)
            assert bad.status_code == 400, params
            for value in params.values():
                assert value not in bad.text                         # 값을 되비추지 않는다


async def test_cursor_pages_over_http(app, root):
    for n in range(3):
        _run(root, f"r_http{n}", status="completed")
    async with _client(app) as api:
        first = (await api.get("/api/task-board", params={"limit": 2})).json()
        assert len(first["items"]) == 2 and first["truncated"] is True and first["next_cursor"]
        second = (await api.get("/api/task-board", params={"limit": 2, "cursor": first["next_cursor"]})).json()
        assert len(second["items"]) == 1 and second["next_cursor"] is None
        assert {it["ref"] for it in first["items"] + second["items"]} == {"run-r_http0", "run-r_http1", "run-r_http2"}


async def test_a_connections_tasks_carry_the_board_block(app, root):
    task_id = "task_" + "e" * 32
    _task(root, task_id, start_approval=True, expires_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600)))
    async with _client(app) as api:
        one = await api.get(f"/api/tasks/{task_id}", params={"connection": "grok-bot"})
        assert one.status_code == 200
        board = one.json()["board"]
        assert board["ref"] == task_id and board["phase"] == "in_progress" and board["outcome"] is None
        assert board["blocked"] == {"reason": "approval", "needs": "person"} and board["step"] is None
        assert "scope" not in board and "project" not in board        # 연결에게는 범위 · 프로젝트를 싣지 않는다
        listed = (await api.get("/api/tasks", params={"connection": "grok-bot"})).json()["tasks"]
        assert [row["board"]["phase"] for row in listed] == ["in_progress"]
        other = await api.get(f"/api/tasks/{task_id}", params={"connection": "other-bot"})
        assert other.status_code == 404                               # 남의 연결의 Task 는 없는 것이다


# ── D651 3단계: 엔진 스레드에서 도는 위임 Task ───────────────────────────────────────────
THREAD = "0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01"


def _engine_entry(n: int, kind: str = "initial", **extra) -> dict:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return {"engine": {"thread_id": THREAD, "message_id": f"a2b9c0d4-5e6f-4a1b-8c2d-3e4f5a6b7c{n:02d}",
                       "run_id": f"run:thread:{THREAD}:ordinal:{n}", **extra}, "kind": kind, "resumed": kind == "retry", "started_at": stamp}


async def test_an_engine_tasks_row_links_its_thread_and_reads_its_records_without_the_engine(app, root):
    """엔진 스레드의 Task(D651 3단계)는 run.json 이 없다 - 줄 · 기록 · 재시도는 Task 의 run 줄(`engine`)에서 서고 `links.thread_id` 가 Chat 에서 열 스레드다. 엔진이 닿지 않으면
    (여기서는 구성되지 않았다) 적힌 상태 그대로 보인다."""
    task_id = "task_" + "a" * 32
    runner = {"kind": "engine", "reason": None, "target": {"kind": "basic", "agent_id": None, "roster_agent": "codex", "driver": "codex", "name": "Codex"}}
    _task(root, task_id, status="waiting", runs=(), runner=runner, approval={"state": "approved", "by": "human", "at": None, "comment": None,
                                                                             "fingerprint": None})
    doc = json.loads((root / "inbox" / "tasks" / f"{task_id}.json").read_text(encoding="utf-8"))
    doc["runs"] = [_engine_entry(1, status="failed"), _engine_entry(2, "retry")]
    (root / "inbox" / "tasks" / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")
    async with _client(app) as api:
        [row] = (await api.get("/api/task-board")).json()["items"]
        assert row["ref"] == task_id and row["status"] == "waiting" and row["waiting_on"] == "permission"
        assert row["runs"] == 2 and row["live"] is True and row["blocked"] == {"reason": "permission", "needs": "person"}
        assert row["links"] == {"task_id": task_id, "chat_id": None, "team_id": None, "run_id": None, "thread_id": THREAD}
        detail = (await api.get(f"/api/task-board/{task_id}")).json()
        assert detail["waiting"]["where"] == "engine" and detail["task"]["runner"] == {"kind": "engine", "reason": None, "model": None,
                                                                                      "effort": None, "runtime_mode": None, "workspace_strategy": None}
        assert [(h["kind"], h["status"], h["thread_id"], h["live"]) for h in detail["history"]] == [
            ("initial", "failed", THREAD, False), ("retry", "waiting", THREAD, True)]
        assert detail["steps"] == [] and detail["retry"] == {"available": False, "run_id": None, "reason": None}
        doc["status"], doc["result"] = "failed", {"summary": "It broke.", "run_status": "failed", "error": "The run failed in the chat engine."}
        (root / "inbox" / "tasks" / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")
        failed = (await api.get(f"/api/task-board/{task_id}")).json()
        assert failed["retry"] == {"available": True, "run_id": None, "reason": None, "via": "task", "thread_id": THREAD}
        assert failed["result"]["thread_id"] == THREAD and failed["result"]["text"] == "It broke."
        contract = (await api.get(f"/api/tasks/{task_id}", params={"connection": "grok-bot"})).json()["board"]
        assert contract["run_id"] is None and contract["outcome"] == "failed"                # 연결에게 엔진의 id 가 나가지 않는다
