"""D114 표면 — `/health` 의 db 블록, `GET /api/runs` 페이지, 동시 실행 상한(429), run 종료 시 인덱스 쓰기."""
from __future__ import annotations

import asyncio
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import db, storage
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app

from _db_index import clear_postgres_index
from _paths import REPO_ROOT
from _optional import needs_index_workspace, needs_seed_roster

GATE: dict[str, asyncio.Event] = {}


class BlockingMock(MockAdapter):
    """첫 호출이 이벤트를 기다린다 — 상한 검사를 위해 run 을 '도는 중' 으로 붙들어 둔다."""

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        ev = GATE.get("gate")
        if ev is not None:
            await ev.wait()
        return await super().call(prompt, node_spec, workspace_dir, **kw)


@pytest.fixture
def app(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    from backend import roster

    monkeypatch.setattr(roster, "default_transport", lambda doc: "headless")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    a = create_app()
    a.state.adapter_factory = lambda entry: BlockingMock(entry)
    GATE.clear()
    return a


def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _team(sid="dbapi"):
    return {"meta": {"id": sid, "name": "db api", "version": 1, "status": "testing"},
            "graph": {"nodes": [{"id": "one", "agent_ref": "claude", "role_prompt": "do", "transport": "headless"}],
                      "edges": [], "parallel_groups": [], "final_output": "one"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


async def _wait_done(app, run_id, tries=400):
    h = app.state.manager.handles[run_id]
    for _ in range(tries):
        if h.done.is_set():
            return h.result
        await asyncio.sleep(0.02)
    raise AssertionError("run did not finish")


async def test_health_reports_db_block(app):
    async with _c(app) as c:
        body = (await c.get("/health")).json()
    assert body["ok"] is True
    assert body["db"] == {"configured": False, "ok": None, "url": None, "error": None}


async def test_health_keeps_database_diagnostics_local(app, monkeypatch):
    monkeypatch.setattr(db, "configured", lambda: True)
    monkeypatch.setattr(db, "available", lambda: False)
    monkeypatch.setattr(db, "_down_error", "private driver diagnostic")
    async with _c(app) as c:
        response = await c.get("/health")
    assert response.status_code == 200 and "private driver diagnostic" not in response.text
    assert response.json()["db"]["ok"] is False and "nabla db status" in response.json()["db"]["error"]
    assert db.health()["error"] == "private driver diagnostic"


@needs_seed_roster
async def test_a_busy_computer_refuses_a_run_with_429_and_runs_have_no_fixed_cap(app, monkeypatch):
    """옛 동시 실행 상한(D114, 8)은 없다 — 도는 run 이 있어도 시작하고, 이 PC 가 바쁠 때만 429 다(D568)."""
    from backend import system_load

    reading = {"doc": None}
    monkeypatch.setattr(system_load.sampler, "latest", lambda max_age=system_load.FRESH_S: reading["doc"])
    GATE["gate"] = asyncio.Event()
    async with _c(app) as c:
        assert (await c.post("/api/structures", json=_team())).status_code == 200
        r1 = await c.post("/api/runs", json={"structure_id": "dbapi", "query": "q1", "mode": "web"})
        assert r1.status_code == 200, r1.text
        reading["doc"] = {"state": "critical", "can_start": 0, "limited_by": ["memory"], "gpus": None, "memory": {"total_gb": 62.0, "available_gb": 2.1, "used_percent": 96.6}, "cpu": {"logical": 16, "used_percent": 30.0}}
        r2 = await c.post("/api/runs", json={"structure_id": "dbapi", "query": "q2", "mode": "web"})
        assert r2.status_code == 429 and "an agent needs" in r2.json()["detail"]
        reading["doc"] = None
        GATE["gate"].set()
        await _wait_done(app, r1.json()["run_id"])
        r3 = await c.post("/api/runs", json={"structure_id": "dbapi", "query": "q3", "mode": "web"})
        assert r3.status_code == 200
        await _wait_done(app, r3.json()["run_id"])
        page = (await c.get("/api/runs", params={"limit": 1, "offset": 0})).json()
        assert page["total"] == 2 and len(page["runs"]) == 1
        assert page["runs"][0]["query"] == "q3"
        page2 = (await c.get("/api/runs", params={"limit": 1, "offset": 1, "structure_id": "dbapi"})).json()
        assert page2["total"] == 2 and page2["runs"][0]["query"] == "q1"


@needs_index_workspace
async def test_run_end_indexes_into_db(app, tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'index.db').as_posix()}"
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    db.create_all()
    try:
        async with _c(app) as c:
            assert (await c.post("/api/structures", json=_team("dbidx"))).status_code == 200
            r = await c.post("/api/runs", json={"structure_id": "dbidx", "query": "index me", "mode": "web"})
            assert r.status_code == 200, r.text
            run_id = r.json()["run_id"]
            await _wait_done(app, run_id)
            await asyncio.sleep(0.05)
            assert db.run_location(run_id) is not None                   # 쓰기 관통
            body = (await c.get("/api/runs")).json()
            assert body["runs"][0]["run_id"] == run_id and body["runs"][0]["query"] == "index me"
            assert (await c.get("/health")).json()["db"]["ok"] is True
            rated = await c.post(f"/api/runs/{run_id}/rating", json={"rating": 4})
            assert rated.status_code == 200, rated.text
            assert db.run_doc(run_id)["rating"] == 4
    finally:
        db.reset()


@pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
@needs_index_workspace
async def test_session_list_reads_summaries_without_transcripts(app, tmp_path, monkeypatch, dialect):
    """DB 모드의 사이드바 목록은 트랜스크립트를 표에서 빼고 읽는다(감사 S-16) — 값의 타입은 그대로, 순서도 같다.

    Postgres 는 `NABLA_TEST_DATABASE_URL`(nabla_test) 이 있을 때만 돈다. ⚠️ 표를 비운다 — 실 `nabla` DB 를 가리키지 마라.
    """
    import os

    import sqlalchemy as sa

    from backend import sessions

    if dialect == "sqlite":
        url = f"sqlite:///{(tmp_path / 'index.db').as_posix()}"
    else:
        url = os.environ.get("NABLA_TEST_DATABASE_URL")
        if not url:
            pytest.skip("NABLA_TEST_DATABASE_URL not set")
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    try:
        if dialect == "sqlite":
            db.create_all()
        else:
            clear_postgres_index()
            db.upgrade()
        big = [{"role": "user", "text": "q" * 2000}, {"role": "assistant", "text": "a" * 2000}] * 50
        for i, sid in enumerate(("s-old", "s-new")):
            sessions.save_doc({"id": sid, "history": [["q", "a"]], "messages": big, "mode": "model",
                               "model": {"id": "claude-code", "submodel": None}, "mcp": [],
                               "dynamic_workflow": bool(i)})
            with db.begin() as conn:                                   # 순서를 뚜렷하게
                conn.execute(sa.update(db.chat_sessions).where(db.chat_sessions.c.id == sid)
                             .values(updated_at=f"2026-09-0{i + 1}T00:00:00"))
        slim = db.list_session_summaries()
        assert [d["id"] for d in slim] == [d["id"] for d in db.list_sessions()] == ["s-new", "s-old"]
        assert all("messages" not in d and "history" not in d for d in slim)
        assert slim[0]["dynamic_workflow"] is True and slim[1]["dynamic_workflow"] is False   # 불린이 1/0 이 안 된다
        assert slim[0]["model"] == {"id": "claude-code", "submodel": None} and slim[0]["mcp"] == []

        def _full_docs_not_allowed():
            raise AssertionError("the sidebar list must not load full transcripts")

        monkeypatch.setattr(db, "list_sessions", _full_docs_not_allowed)
        async with _c(app) as c:
            body = (await c.get("/api/chat/sessions")).json()
        assert [s["id"] for s in body["sessions"]] == ["s-new", "s-old"]
        assert body["sessions"][0] == sessions.summary(sessions.load_doc("s-new"))
    finally:
        db.reset()
