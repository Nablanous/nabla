"""The chats of a computer that takes its messages slowly end, through a real relay, Host and local proxy. All computers share the
Host's one connection, so nobody else may wait for that."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import pytest
from fastapi import FastAPI, WebSocket

from tests import test_connect_large_messages
from tests.test_connect_large_messages import _connected


async def _until(true: Callable[[], bool]) -> None:
    async with asyncio.timeout(3):
        while not true():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["it closes them", "it goes away", "the host loses its own connection"])
async def test_ending_chats_that_have_messages_waiting_keeps_nobody_waiting(tmp_path, monkeypatch, end):
    async with _connected(tmp_path, monkeypatch) as (host, client, socket), socket() as one, socket() as two, socket() as three:
        runner = host.host_runner
        (session,) = runner._sessions.values()
        engine = [stream.ws for stream in session.ws_streams.values()]
        assert len(engine) == 3
        session.flowing.clear()  # what the Relay asks for while this computer has enough waiting (D815)
        for chat in (one, two, three):
            for _ in range(40):
                await chat.send("this comes back")
        await _until(lambda: not any(ws.transport.is_reading() for ws in engine))

        if end == "it closes them":
            await one.close()
            await two.close(1001)
            three.transport.abort()  # comes as 1006, which cannot be sent on to the engine
            await _until(lambda: len(session.ws_streams) < 3)
        elif end == "it goes away":
            (proxy,) = client._proxies.values()
            proxy._relay_tunnel._ws.transport.abort()
            await _until(lambda: not runner._sessions)
        else:
            runner._ws.transport.abort()
            await _until(lambda: not runner.connected)
            assert await runner.wait_connected(timeout=5)
        await asyncio.wait_for((await runner._heartbeat()).wait(), 1)  # The Host reads the answer in the same line as all it is sent.
        await _until(lambda: all(ws.transport.is_closing() for ws in engine))


@pytest.mark.asyncio
async def test_what_a_person_sent_last_arrives_though_the_engine_was_busy(tmp_path, monkeypatch):
    """The person writes, closes the chat, and the engine only gets to it after closing has given up. Much it wrote before still waits
    for the slow computer. Nothing of it may stay unread: a connection cut with something unread takes back what was sent over it."""
    engine, got = FastAPI(), []

    @engine.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        writing = []
        while (event := await socket.receive())["type"] != "websocket.disconnect":
            got.append(event["text"])
            if event["text"] == "much":
                writing += [asyncio.create_task(socket.send_text("x" * 60_000)) for _ in range(40)]
            elif event["text"] == "busy":
                time.sleep(1.5)
        await asyncio.gather(*writing, return_exceptions=True)

    monkeypatch.setattr(test_connect_large_messages, "_engine", lambda: engine)
    async with _connected(tmp_path, monkeypatch) as (host, _, socket), socket() as chat:
        (session,) = host.host_runner._sessions.values()
        (stream,) = session.ws_streams.values()
        session.flowing.clear()
        await chat.send("much")
        await _until(lambda: not stream.ws.transport.is_reading())
        await chat.send("busy")
        await _until(lambda: "busy" in got)
        await chat.send("the last one")
        await chat.close()
        await _until(lambda: stream.ws.transport.is_reading())
        await _until(lambda: "the last one" in got)
