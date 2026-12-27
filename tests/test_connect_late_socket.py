"""A chat connection that the engine lets in too late, through a real relay, Host and local proxy. Nobody uses it any more, so it must not stay open."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from fastapi import FastAPI, WebSocket

from tests.test_connect_large_messages import _connected


class _Engine:
    """Lets a connection in while the door is open, and then repeats what it hears."""

    def __init__(self) -> None:
        self.door, self.asked, self.open = True, 0, 0
        self.app = FastAPI()
        self.app.websocket("/ws")(self._ws)

    async def _ws(self, socket: WebSocket) -> None:
        self.asked += 1
        while not self.door:
            await asyncio.sleep(0.01)
        await socket.accept()
        self.open += 1
        while (event := await socket.receive())["type"] != "websocket.disconnect":
            await socket.send_text(event["text"])
        self.open -= 1


async def _until(true: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0.02)


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", ["the proxy stopped waiting", "the screen left"])
async def test_a_connection_that_opens_too_late_does_not_stay(tmp_path, monkeypatch, gone):
    engine = _Engine()
    async with _connected(tmp_path, monkeypatch, engine.app) as (host, _, socket), socket() as kept:
        (session,) = host.host_runner._sessions.values()
        if gone == "the proxy stopped waiting":
            monkeypatch.setattr("backend.connect_client._HANDSHAKE_TIMEOUT_S", 0.3)
        engine.door = False
        late = asyncio.ensure_future(socket().__aenter__())
        await _until(lambda: engine.asked == 2)
        if gone == "the screen left":
            late.cancel()
        await asyncio.wait([late])
        assert late.cancelled() or late.exception()
        engine.door = True
        await _until(lambda: len(session.ws_streams) == engine.open == 1)
        await kept.send("still here")
        assert await kept.recv() == "still here"
