"""A WebSocket message that does not fit one tunnel frame (D816), through a real relay, Host and local proxy."""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from contextlib import asynccontextmanager
from typing import Any

import pytest
import websockets
from fastapi import FastAPI, WebSocket

from backend import connect_protocol as cp
from backend.connect_client import ConnectManager, LocalEngineBridge
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig
from tests.test_connect_client import _free_port, _LiveUvicorn


def _engine() -> FastAPI:
    """Sends back what it gets, or as many characters as it is asked to give."""
    app = FastAPI()

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        while (event := await socket.receive())["type"] != "websocket.disconnect":
            text = event.get("text")
            if text is None:
                await socket.send_bytes(event["bytes"])
            else:
                await socket.send_text("x" * int(text.removeprefix("give ")) if text.startswith("give ") else text)

    return app


@asynccontextmanager
async def _connected(tmp_path, monkeypatch, engine: FastAPI | None = None):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    secret, relay_port, engine_port = secrets.token_urlsafe(24), _free_port(), _free_port()
    url = f"http://127.0.0.1:{relay_port}"
    relay = create_relay_app(RelayConfig(public_url=url, auth_mode="shared_secret", data_dir=tmp_path / "relay", shared_secret=secret))

    async def info() -> dict[str, Any]:
        return {"environmentId": "env-large", "connectProtocolVersion": 1, "label": "Engine", "directEndpoints": [], "directMode": "off"}

    async def mint(label: str, role: str, ttl_seconds: int) -> dict[str, Any]:
        return {"credential": "credential", "environmentId": "env-large", "expiresAt": int(time.time()) + ttl_seconds}

    host = ConnectManager(connect_dir=tmp_path / "host", engine=LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{engine_port}", tunnel_secret_provider=lambda: "d" * 64,
        connect_info_fn=info, mint_credential_fn=mint))
    client = ConnectManager(connect_dir=tmp_path / "client")
    with _LiveUvicorn(relay, relay_port), _LiveUvicorn(engine or _engine(), engine_port):
        try:
            await host.login_shared_secret(shared_secret=secret, relay_url=url)
            await host.update_settings({"host_enabled": True, "require_device_approval": False})
            assert await host.host_runner.wait_connected(timeout=8.0)
            await client.login_shared_secret(shared_secret=secret, relay_url=url)
            code, doc = await client.connect_device((await host.get_status())["this_device"]["device_id"])
            assert code == 200

            def socket():
                return websockets.connect(doc["proxy_origin"].replace("http://", "ws://") + "/ws", max_size=None, proxy=None)

            async with asyncio.timeout(20):
                yield host, client, socket
        finally:
            await client.stop()
            await host.stop()
            client.close()
            host.close()


@pytest.mark.asyncio
async def test_a_message_larger_than_a_frame_goes_both_ways(tmp_path, monkeypatch):
    text, raw = "가a" * 400_000, os.urandom(3_000_000)  # the pieces end in the middle of a letter
    async with _connected(tmp_path, monkeypatch) as (_, _, socket), socket() as large, socket() as small:
        await large.send(text)
        await small.send("small")
        assert await small.recv() == "small"
        assert await large.recv() == text
        await large.send(raw)
        assert await large.recv() == raw
        await large.send("still the same connection")
        assert await large.recv() == "still the same connection"


@pytest.mark.asyncio
@pytest.mark.parametrize("older", ["client", "host"])
async def test_an_older_app_never_gets_a_piece(tmp_path, monkeypatch, older):
    """An older app ends the whole session at a frame it does not know, so only the connection with the large message may close."""
    says_it_in = {"client": cp.OP_WS_OPEN, "host": cp.OP_WS_OPEN_OK}[older]
    encode_json, encode, sent = cp.encode_json_frame, cp.encode_inner_frame, set()

    def older_json(stream_id: int, opcode: int, body: dict[str, Any]) -> bytes:
        return encode_json(stream_id, opcode, {k: v for k, v in body.items() if opcode != says_it_in or k != "parts"})

    def seen(stream_id: int, opcode: int, payload: bytes = b"") -> bytes:
        sent.add(opcode)
        return encode(stream_id, opcode, payload)

    monkeypatch.setattr(cp, "encode_json_frame", older_json)
    monkeypatch.setattr(cp, "encode_inner_frame", seen)
    async with _connected(tmp_path, monkeypatch) as (host, _, socket), socket() as large, socket() as small:
        await large.send("give 200000")
        assert len(await large.recv()) == 200_000
        await large.send("give 600000" if older == "client" else "u" * 600_000)
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await large.recv()
        assert closed.value.rcvd.code == 1009
        await small.send("small")
        assert await small.recv() == "small"
        (session,) = host.host_runner._sessions.values()
        assert len(session.ws_streams) == 1, "the Host keeps the engine's side of a connection that is gone"
    assert cp.OP_WS_PART not in sent


@pytest.mark.asyncio
async def test_a_message_without_an_end_closes_only_its_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "MAX_WS_MESSAGE_BYTES", 1_000_000)
    async with _connected(tmp_path, monkeypatch) as (host, client, socket), socket() as small:
        (proxy,) = client._proxies.values()
        tunnel = proxy._relay_tunnel
        stream_id, frames = tunnel.allocate_stream()
        await tunnel.send_frame(cp.encode_json_frame(stream_id, cp.OP_WS_OPEN, {"path": "/ws", "headers": [], "subprotocols": [], "parts": True}))
        assert (await frames.get())[0] == cp.OP_WS_OPEN_OK
        for _ in range(16):
            await tunnel.send_frame(cp.encode_inner_frame(stream_id, cp.OP_WS_PART, b"x" * cp.STREAM_CHUNK_BYTES))
        opcode, payload = await frames.get()
        assert opcode == cp.OP_WS_CLOSE and cp.decode_ws_close_payload(payload)[0] == 1009
        await small.send("give 2000000")  # the same limit on the way back
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await small.recv()
        assert closed.value.rcvd.code == 1009
        (session,) = host.host_runner._sessions.values()
        assert not session.ws_streams
