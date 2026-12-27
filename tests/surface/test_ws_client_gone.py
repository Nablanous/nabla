"""클라이언트가 먼저 떠난 WebSocket 은 정상 종료다 — run 스트림·터미널 스트림(프런트 e2e 서버 로그의 `ClientDisconnected` 두 번).

결과를 받은 화면이 곧바로 닫으면 서버의 마지막 close 가 떠난 연결에 간다. uvicorn 은 그때 `ClientDisconnected`(OSError)를 내고
Starlette 는 연결 중이면 그것을 `WebSocketDisconnect` 로 바꾼다 — 예전 finally 는 RuntimeError 만 삼켜서 그 예외가
"Exception in ASGI application" 으로 찍혔다. 터미널 스트림은 붙자마자 떠난 뷰어에서 구독까지 남겼다.

`TestClient` 로는 못 잰다 — 앱의 send 를 무한 버퍼에 넣어 절대 실패하지 않는다. 그래서 uvicorn 처럼 구는 ASGI 운전기를 쓴다:
떠난 연결에 대한 send·close 는 uvicorn 0.52 `asgi_send` 그대로 `ClientDisconnected` 를 낸다.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from uvicorn.protocols.utils import ClientDisconnected

from backend.main import create_app
from backend.run_manager import RunHandle


def _scope(path: str) -> dict:
    return {"type": "websocket", "asgi": {"version": "3.0", "spec_version": "2.4"}, "scheme": "ws", "http_version": "1.1",
            "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
            "headers": [(b"host", b"127.0.0.1:8000"),
                        (b"authorization", ("Bearer " + os.environ["NABLA_API_TOKEN"]).encode())],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000), "subprotocols": [], "state": {}}


async def _drive(app, path: str, *, gone_after: int, incoming: tuple = ()) -> list[dict]:
    """accept 뒤 앱이 보내는 메시지를 `gone_after` 개까지 받고, 그 뒤로는 클라이언트가 떠난 연결처럼 군다."""
    sent: list[dict] = []
    inbox = [{"type": "websocket.connect"}, *incoming]

    async def receive():
        if inbox:
            return inbox.pop(0)
        await asyncio.Event().wait()                 # 말 없는 클라이언트

    async def send(msg):
        if msg["type"] != "websocket.accept" and sum(m["type"] != "websocket.accept" for m in sent) >= gone_after:
            raise ClientDisconnected()
        sent.append(msg)

    await asyncio.wait_for(app(_scope(path), receive, send), timeout=5)
    return sent


def _run_handle(app, run_id: str) -> None:
    # 라우트가 읽는 진짜 RunHandle 이다 - 흉내 낸 객체는 스트림 계수(active_streams)와 러너 놓기가 더해질 때 뒤처졌다(PR #748)
    h = RunHandle(run_id)
    h.events.append({"event": "node_state", "node": "a"})
    h.result = {"run_id": run_id, "status": "completed"}
    h.done.set()
    app.state.manager.handles[run_id] = h


def test_run_stream_close_after_the_viewer_left_is_a_normal_end():
    app = create_app()
    _run_handle(app, "r1")
    sent = asyncio.run(_drive(app, "/api/runs/r1/stream", gone_after=2))      # 이벤트 하나 + result 를 받고 떠났다
    assert [m["type"] for m in sent] == ["websocket.accept", "websocket.send", "websocket.send"]


def test_run_stream_viewer_gone_mid_stream_or_before_not_found_is_a_normal_end():
    app = create_app()
    _run_handle(app, "r2")
    assert [m["type"] for m in asyncio.run(_drive(app, "/api/runs/r2/stream", gone_after=0))] == ["websocket.accept"]
    # 없는 run 에 붙자마자 떠난 뷰어 — 예전엔 오류 알림 send 가 try 밖이라 예외가 새었다
    assert [m["type"] for m in asyncio.run(_drive(app, "/api/runs/nope/stream", gone_after=0))] == ["websocket.accept"]


@pytest.mark.asyncio
async def test_idle_run_viewers_wake_on_output_disconnect_and_completion():
    app = create_app()
    h = RunHandle("live")
    app.state.manager.handles["live"] = h
    inboxes = [asyncio.Queue() for _ in range(2)]
    outboxes = [asyncio.Queue() for _ in inboxes]
    viewers = []
    for inbox, outbox in zip(inboxes, outboxes):
        inbox.put_nowait({"type": "websocket.connect"})
        viewers.append(asyncio.create_task(app(_scope("/api/runs/live/stream"), inbox.get, outbox.put)))
        assert (await asyncio.wait_for(outbox.get(), 2))["type"] == "websocket.accept"
    h.append_event({"event": "node_start"})
    for outbox in outboxes:
        assert "node_start" in (await asyncio.wait_for(outbox.get(), 2))["text"]
    inboxes[0].put_nowait({"type": "websocket.disconnect", "code": 1001})
    await asyncio.wait_for(viewers[0], 2)
    assert h.active_streams == 1 and not h.done.is_set()
    h.result = {"run_id": "live", "status": "completed"}
    h.done.set()
    h.changed.set()
    await asyncio.wait_for(viewers[1], 2)
    assert "result" in outboxes[1].get_nowait()["text"]
    assert h.active_streams == 0


class _FakeTerminal:
    def __init__(self):
        self.cols, self.rows = 80, 24
        self.queues: list = []

    def subscribe(self):
        q = asyncio.Queue()
        self.queues.append(q)
        return q

    def unsubscribe(self, q):
        self.queues.remove(q)

    def buffer(self):
        return ""

    def info(self):
        return {"id": "t1"}

    def write(self, data):
        pass

    def resize(self, cols, rows):
        pass


@pytest.fixture
def terminal(monkeypatch):
    from backend.terminal import registry as term_registry

    t = _FakeTerminal()
    monkeypatch.setattr(term_registry, "get", lambda sid: t if sid == "t1" else None)
    return t


def test_terminal_viewer_gone_before_the_backlog_unsubscribes_quietly(terminal):
    sent = asyncio.run(_drive(create_app(), "/api/terminals/t1/stream", gone_after=0))
    assert [m["type"] for m in sent] == ["websocket.accept"]
    assert terminal.queues == [], "떠난 뷰어의 구독이 남았다"


@pytest.mark.asyncio
@pytest.mark.parametrize("during_backlog", [True, False])
async def test_cancelled_terminal_viewer_reaps_subscription_and_pumps(terminal, during_backlog):
    ready = asyncio.Event()
    receiving = asyncio.Event()
    inbox = [{"type": "websocket.connect"}]

    async def receive():
        if inbox:
            return inbox.pop()
        receiving.set()
        ready.set()
        try:
            await asyncio.Future()
        finally:
            receiving.clear()

    async def send(message):
        if during_backlog and message["type"] == "websocket.send":
            ready.set()
            await asyncio.Future()

    task = asyncio.create_task(create_app()(_scope("/api/terminals/t1/stream"), receive, send))
    await asyncio.wait_for(ready.wait(), 2)
    assert len(terminal.queues) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert terminal.queues == [] and not receiving.is_set()


def test_terminal_viewer_that_closes_first_ends_without_an_error(terminal):
    sent = asyncio.run(_drive(create_app(), "/api/terminals/t1/stream", gone_after=1,
                              incoming=({"type": "websocket.disconnect", "code": 1001},)))
    assert [m["type"] for m in sent] == ["websocket.accept", "websocket.send"]     # backlog 만 — 떠난 뒤 close 를 안 보낸다
    assert terminal.queues == []
