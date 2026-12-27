"""`POST /api/runs/{run_id}/nodes/{node}/chat` (S11) — 404 · 400 · 409 · 200. 대화 본체는 가짜다(엔진 테스트가 잠근다)."""
from __future__ import annotations

import json

import pytest
from httpx import ASGITransport, AsyncClient

from backend import node_chat, storage
from backend.main import create_app


@pytest.fixture
async def client():
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


def _plant_run(tmp_path, run_id="abc123", status="completed"):
    rd = tmp_path / "2026-09-08" / f"run_{run_id}"
    rd.mkdir(parents=True)
    (rd / "run.json").write_text(json.dumps({
        "run_id": run_id, "status": status, "run_dir": str(rd), "permission": "edits",
        "structure": {"graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "x"}]}},
        "node_executions": [{"node": "a", "status": "ok", "output_raw": "did it", "prompt_composed": "q"}],
    }), encoding="utf-8")
    return rd


async def test_the_chat_route_answers_404_400_409_and_200(tmp_path, monkeypatch, client):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    r = await client.post("/api/runs/nope/nodes/a/chat", json={"message": "hi"})
    assert r.status_code == 404
    _plant_run(tmp_path)
    assert (await client.post("/api/runs/abc123/nodes/zzz/chat", json={"message": "hi"})).status_code == 404
    assert (await client.post("/api/runs/abc123/nodes/a/chat", json={"message": "   "})).status_code == 400

    async def busy(*a, **kw):
        raise node_chat.NodeChatError(409, "node is running — its session is in use")

    monkeypatch.setattr(node_chat, "chat", busy)
    r = await client.post("/api/runs/abc123/nodes/a/chat", json={"message": "hi"})
    assert r.status_code == 409 and "running" in r.json()["detail"]

    seen = {}

    async def ok(run_id, node, message, *, manager=None, done=None, adapter_factory=None, run=None):
        seen.update(run_id=run_id, node=node, message=message, done=done, has_manager=manager is not None, has_run=run is not None)
        return {"run_id": run_id, "node": node, "mode": "resume", "answer": "I read the repo.", "ok": True,
                "error": None, "session_token": "tok", "seconds": 0.1}

    monkeypatch.setattr(node_chat, "chat", ok)
    r = await client.post("/api/runs/abc123/nodes/a/chat", json={"message": "what did you do?"})
    assert r.status_code == 200 and r.json()["answer"] == "I read the repo." and r.json()["mode"] == "resume"
    # 라우트가 `_run_is_done`(run.json 종결 상태 → True)과 RunManager 를 넘긴다
    assert seen == {"run_id": "abc123", "node": "a", "message": "what did you do?", "done": True, "has_manager": True, "has_run": True}


async def test_the_route_reports_a_run_in_progress_as_not_done(tmp_path, monkeypatch, client):
    """핸들이 없고 run.json 이 종결 상태가 아니면 `_run_is_done` 의 판정(하트비트)이 `done` 으로 간다 — 라우트는 그것을 그대로 넘긴다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    rd = _plant_run(tmp_path, run_id="live001", status="running")
    (rd / "live.json").write_text("{}", encoding="utf-8")          # 방금 움직인 하트비트 → 아직 도는 run
    seen = {}

    async def spy(run_id, node, message, *, manager=None, done=None, adapter_factory=None, run=None):
        seen["done"] = done
        raise node_chat.NodeChatError(409, "run is still in progress — a loop may re-enter this node")

    monkeypatch.setattr(node_chat, "chat", spy)
    r = await client.post("/api/runs/live001/nodes/a/chat", json={"message": "hi"})
    assert r.status_code == 409 and seen["done"] is False


async def test_a_busy_computer_refuses_a_new_node_chat_session_before_any_adapter(tmp_path, monkeypatch):
    """끝난 run 의 노드 대화는 새 CLI 세션을 연다 — 이 PC 가 바쁘면 다른 새 일처럼 429 다(D568, 리뷰 1회차 P1). 어댑터는 한 번도 만들지 않는다."""
    from backend import system_load

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    _plant_run(tmp_path)
    busy = {"state": "critical", "can_start": 0, "limited_by": ["cpu"], "gpus": None, "memory": None,
            "cpu": {"logical": 16, "used_percent": 97.0}}
    monkeypatch.setattr(system_load.sampler, "latest", lambda max_age=system_load.FRESH_S: dict(busy))
    made = []
    app = create_app()
    app.state.adapter_factory = lambda entry: made.append(entry) or pytest.fail("no adapter may be built while the computer is too busy")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/runs/abc123/nodes/a/chat", json={"message": "what did you do?"})
    assert r.status_code == 429 and "an agent needs" in r.json()["detail"] and made == []
