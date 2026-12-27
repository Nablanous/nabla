"""`POST /api/terminals/{sid}/turn` — 훅이 알려 주는 턴 신호의 수신 끝 (S3 console-grid, 2026-09-04).

Claude·Codex 의 프롬프트 제출/응답 종료 훅이 이 자리로 `{"state": "start"|"stop"}` 을 보내면 세션의
`turn` 이 `working`·`waiting` 이 되고 `GET /api/terminals` 에 실려 화면의 pane 머리에 뜬다.
실 터미널은 안 띄운다 — 대장에 가짜 세션을 꽂는다.
"""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from backend.main import create_app
from backend.terminal import registry
from backend.terminal import session as term


class _FakeSession:
    def __init__(self, sid: str):
        self.id = sid
        self.turn = None
        self.turn_at = None
        self.alive = True
        self.run_id = "r1"          # 러너의 세션이다 — 턴이 끝나도 러너가 닫는다(D568 의 `close_if_finished` 밖)

    def set_turn(self, state: str) -> None:
        term.TerminalSession.set_turn(self, state)  # type: ignore[arg-type] — 같은 규칙을 쓴다

    def info(self):
        return {"id": self.id, "agent_id": "claude", "run_id": "r1", "node_id": "implementer",
                "turn": self.turn, "turn_at": self.turn_at, "alive": self.alive}

    def close(self):
        self.alive = False


@pytest.fixture
def fake(monkeypatch):
    s = _FakeSession("t-turn")
    monkeypatch.setitem(registry._by_id, s.id, s)
    return s


def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_start_and_stop_become_working_and_waiting(fake):
    app = create_app()
    async with _c(app) as c:
        r = await c.post(f"/api/terminals/{fake.id}/turn", json={"state": "start"})
        assert r.status_code == 200, r.text
        assert r.json()["turn"] == "working" and r.json()["run_id"] == "r1"
        r = await c.post(f"/api/terminals/{fake.id}/turn", json={"state": "stop"})
        assert r.json()["turn"] == "waiting"
        listed = (await c.get("/api/terminals")).json()["terminals"]
        assert any(t["id"] == fake.id and t["turn"] == "waiting" for t in listed)


async def test_unknown_session_is_404_and_bad_state_is_400(fake):
    app = create_app()
    async with _c(app) as c:
        assert (await c.post("/api/terminals/nope/turn", json={"state": "start"})).status_code == 404
        r = await c.post(f"/api/terminals/{fake.id}/turn", json={"state": "later"})
        assert r.status_code == 400 and "start" in r.json()["detail"]
        assert fake.turn is None
