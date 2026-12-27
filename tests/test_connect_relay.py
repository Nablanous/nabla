"""Integration & security tests for backend/connect_relay/ (Nabla Connect D684)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import socket
import ssl
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
import uvicorn
import websockets
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import connect_protocol as cp
from backend.connect_relay import app as relay_app
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.auth import ExternalJwksCache, RelayAuthService
from backend.connect_relay.config import RelayConfig

pytestmark = pytest.mark.no_api_auth

_FORBIDDEN_PORTS = frozenset({3773, 13773, 8000, 5173, 8100, 5273, 43773, 43733})


def _free_ephemeral_port() -> int:
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port not in _FORBIDDEN_PORTS:
            return port
    raise RuntimeError("could not allocate an ephemeral port outside FORBIDDEN_PORTS")


def _ec_public_jwk(priv: ec.EllipticCurvePrivateKey, kid: str) -> dict[str, str]:
    pub_jwk = cp.dpop_public_jwk(priv.public_key())
    return {**pub_jwk, "alg": "ES256", "use": "sig", "kid": kid}


def _rsa_public_jwk(priv: rsa.RSAPrivateKey, kid: str) -> dict[str, str]:
    nums = priv.public_key().public_numbers()
    n_bytes = nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")
    e_bytes = nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big")
    return {
        "kty": "RSA",
        "alg": "RS256",
        "use": "sig",
        "kid": kid,
        "n": cp.b64url_encode(n_bytes),
        "e": cp.b64url_encode(e_bytes),
    }


def _register_host(
    client: TestClient,
    token: str,
    owner_user_id: str,
    *,
    name: str = "Desktop",
    platform: str = "windows",
    direct_endpoints: list[str] | None = None,
    engine_signing_public_key: str | None = None,
):
    priv, pub = cp.generate_ed25519_keypair()
    pub_b64 = cp.ed25519_public_key_to_b64(pub)
    device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(pub))
    env_id = f"env-{device_id[-6:]}"
    endpoints = list(direct_endpoints or [])
    sig, ts, nonce = cp.sign_device_registration(
        priv,
        device_id=device_id,
        owner_user_id=owner_user_id,
        name=name,
        platform=platform,
        engine_environment_id=env_id,
        engine_signing_public_key=engine_signing_public_key,
        direct_endpoints=endpoints,
    )
    resp = client.post(
        "/v1/devices/register",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "device_id": device_id,
            "public_key_ed25519": pub_b64,
            "name": name,
            "platform": platform,
            "engine_environment_id": env_id,
            "engine_signing_public_key": engine_signing_public_key,
            "direct_endpoints": endpoints,
            "protocol_version": cp.PROTOCOL_VERSION,
            "timestamp": ts,
            "nonce": nonce,
            "signature": sig,
        },
    )
    return resp, priv, pub_b64, device_id


def _continue_sign_in(client: TestClient, go_token: str) -> httpx.Response:
    """Open a sign-in link and press the button on its page, as the person at that computer does."""
    page = client.get("/v1/auth/go", params={"s": go_token}, follow_redirects=False)
    assert page.status_code == 200 and "location" not in page.headers and "nabla_connect_oauth" not in page.cookies
    return client.post("/v1/auth/go", params={"s": go_token}, follow_redirects=False)


class _LiveRelayServer:
    """Runs the Relay FastAPI ASGI app on an ephemeral 127.0.0.1 port for real WS tests."""

    def __init__(self, app, port: int) -> None:
        self.port = port
        self._config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        self._server = uvicorn.Server(self._config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    @property
    def http_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}"

    def __enter__(self) -> _LiveRelayServer:
        self._thread.start()
        deadline = time.monotonic() + 10.0
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("uvicorn test server did not start in time")
            time.sleep(0.02)
        return self

    def __exit__(self, *_exc) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5.0)


# ── Health, Discovery & Shared Secret Mode ────────────────────────────────────


@pytest.mark.parametrize("replaced_at", [None, "before_touch", "after_touch"])
def test_host_hello_rechecks_registration_and_tolerates_sqlite_busy(tmp_path, monkeypatch, replaced_at):
    import secrets
    import sqlite3
    from unittest.mock import Mock

    origin = "https://relay.example"
    cfg = RelayConfig(public_url=origin, auth_mode="shared_secret", data_dir=tmp_path,
                      shared_secret=secrets.token_urlsafe(32))
    app = create_relay_app(cfg)
    rt = app.state.relay
    with TestClient(app, base_url=origin) as client:
        auth = client.post("/v1/auth/shared-secret", json={"secret": cfg.shared_secret}).json()
        token = auth["access_token"]
        _, priv, _, device = _register_host(client, token, auth["account"]["user_id"])
        touch = Mock(side_effect=sqlite3.OperationalError("database is locked"))
        monkeypatch.setattr(rt.store, "touch_device_seen", touch)
        done = threading.Event()
        sent = []
        register, unregister = rt.broker.register_host, rt.broker.unregister_host

        async def track_registration(**kwargs):
            conn = await register(**kwargs)
            greet = conn.greet

            async def record(payload):
                sent.append(payload["type"])
                await greet(payload)

            conn.greet = record
            return conn

        async def on_exit(device_id, conn):
            await unregister(device_id, conn)
            done.set()

        monkeypatch.setattr(rt.broker, "register_host", track_registration)
        monkeypatch.setattr(rt.broker, "unregister_host", on_exit)
        if replaced_at:
            results = [False] if replaced_at == "before_touch" else [True, False]
            monkeypatch.setattr(rt.broker, "is_current_host", Mock(side_effect=results))
        with client.websocket_connect("/v1/tunnel/host") as ws:
            nonce = ws.receive_json()["nonce"]
            ws.send_json({"type": "hello_auth", "device_id": device, "access_token": token,
                          "signature": cp.sign_host_hello(priv, device_id=device, nonce=nonce)})
            if replaced_at:
                assert done.wait(timeout=5)
                assert not sent and not rt.broker.is_online(device)
            else:
                assert ws.receive_json()["type"] == "hello_ok" and rt.broker.is_online(device)
            assert touch.call_count == (0 if replaced_at == "before_touch" else 1)


def test_a_device_that_keeps_asking_does_not_keep_a_returning_host_away(tmp_path, monkeypatch):
    """A Host drops a connection whose first message is not hello_ok, so a request that comes while it is being let in must not reach it first."""
    import secrets

    from backend.connect_relay.broker import HostOfflineError

    origin = "https://relay.example"
    cfg = RelayConfig(public_url=origin, auth_mode="shared_secret", data_dir=tmp_path, shared_secret=secrets.token_urlsafe(32))
    app = create_relay_app(cfg)
    broker, store = app.state.relay.broker, app.state.relay.store
    with TestClient(app, base_url=origin) as client:
        auth = client.post("/v1/auth/shared-secret", json={"secret": cfg.shared_secret}).json()
        token, owner = auth["access_token"], auth["account"]["user_id"]
        _, priv, _, device = _register_host(client, token, owner)
        touch, refused = store.touch_device_seen, []

        async def ask():
            await broker.request_mint(host_device_id=device, owner_user_id=owner, mint_assertion_jwt="signed", timeout_s=0.2)

        def asked_while_being_let_in(*args, **kwargs):
            try:
                client.portal.call(ask)
            except Exception as exc:  # noqa: BLE001 - the assertion below names it
                refused.append(type(exc))
            return touch(*args, **kwargs)

        monkeypatch.setattr(store, "touch_device_seen", asked_while_being_let_in)
        with client.websocket_connect("/v1/tunnel/host") as ws:
            nonce = ws.receive_json()["nonce"]
            ws.send_json({"type": "hello_auth", "device_id": device, "access_token": token,
                          "signature": cp.sign_host_hello(priv, device_id=device, nonce=nonce)})
            assert ws.receive_json()["type"] == "hello_ok"
            assert refused == [HostOfflineError]

            asking = client.portal.start_task_soon(ask)
            request = ws.receive_json()
            assert (request["type"], request["assertion"]) == ("mint_request", "signed")
            asking.cancel()


@pytest.mark.asyncio
async def test_nobody_reaches_a_host_until_it_was_told_it_is_connected():
    from backend.connect_relay.broker import HostOfflineError, RelayBroker

    sent, writing = [], asyncio.Event()

    class Socket:
        async def send_json(self, payload):
            await writing.wait()
            sent.append(payload["type"])

    broker = RelayBroker()
    host = await broker.register_host(device_id="dev", owner_user_id="owner", websocket=Socket(), engine_issuer="issuer", guests=True, ready=False)
    asks = {
        "mint_request": lambda: broker.request_mint(host_device_id="dev", owner_user_id="owner", mint_assertion_jwt="signed", timeout_s=0.05),
        "engine_mcp": lambda: broker.request_engine_mcp(device_id="dev", owner="owner", issuer="issuer", operation="resource", headers={}, body=""),
        "guest": lambda: broker.request_guest(device_id="dev", account="friend", op="read", body="sealed"),
        "session_open": lambda: broker.open_client_session(host_device_id="dev", owner_user_id="owner", client_jkt="laptop", websocket=Socket()),
    }
    for ask in asks.values():
        with pytest.raises(HostOfflineError):
            await ask()

    greeting = asyncio.create_task(host.greet({"type": "hello_ok"}))
    await asyncio.sleep(0)
    waiting = [asyncio.create_task(ask()) for ask in asks.values()]
    await asyncio.sleep(0)
    writing.set()
    await greeting
    async with asyncio.timeout(5):
        while len(sent) <= len(asks):
            await asyncio.sleep(0)
    assert sent[0] == "hello_ok" and set(asks) == set(sent[1:len(asks) + 1])
    for task in waiting:
        task.cancel()
    await asyncio.gather(*waiting, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", [False, True], ids=["as the request goes away", "after the request went away"])
async def test_a_host_hears_that_nobody_took_its_answer_before_its_heartbeat_is_answered(gone):
    """The answer to the heartbeat behind a credential tells the Host that the credential arrived."""
    from backend.connect_relay.broker import RelayBroker

    sent = []

    class Socket:
        async def send_json(self, payload):
            sent.append(payload)

    broker = RelayBroker()
    host = await broker.register_host(device_id="dev", owner_user_id="owner", websocket=Socket(), engine_issuer="issuer")
    asking = asyncio.create_task(broker.request_mint(host_device_id="dev", owner_user_id="owner", mint_assertion_jwt="signed"))
    async with asyncio.timeout(5):
        while not sent:
            await asyncio.sleep(0)
    request = sent.pop()
    asking.cancel()
    if gone:
        await asyncio.gather(asking, return_exceptions=True)
    await broker.handle_host_json(host, {"type": "mint_response", "req_id": request["req_id"], "status": "connected"})
    await broker.handle_host_json(host, {"type": "heartbeat", "id": 7})
    answered = [message["type"] for message in sent].index("heartbeat_ack")
    assert {"type": "mint_cancel", "req_id": request["req_id"]} in sent[:answered]
    await asyncio.gather(asking, return_exceptions=True)


def test_host_last_seen_tracks_server_heartbeat_and_reconnect(tmp_path, monkeypatch):
    import secrets
    from types import SimpleNamespace

    from backend.connect_relay import broker

    origin = "https://relay.example"
    cfg = RelayConfig(public_url=origin, auth_mode="shared_secret", data_dir=tmp_path,
                      shared_secret=secrets.token_urlsafe(32))
    app = create_relay_app(cfg)
    with TestClient(app, base_url=origin) as client:
        auth = client.post("/v1/auth/shared-secret", json={"secret": cfg.shared_secret}).json()
        token = auth["access_token"]
        _, priv, _, device = _register_host(client, token, auth["account"]["user_id"])
        now = int(time.time()) + 1
        monkeypatch.setattr(broker, "time", SimpleNamespace(time=lambda: now, monotonic=time.monotonic))

        def check(online, seen):
            row, = client.get("/v1/devices", headers={"Authorization": f"Bearer {token}"}).json()["devices"]
            assert row["online"] is online
            assert row["last_seen_at"] == seen

        def hello(ws):
            nonce = ws.receive_json()["nonce"]
            ws.send_json({"type": "hello_auth", "device_id": device, "access_token": token,
                          "signature": cp.sign_host_hello(priv, device_id=device, nonce=nonce)})
            assert ws.receive_json()["type"] == "hello_ok"

        with client.websocket_connect("/v1/tunnel/host") as first:
            hello(first)
            check(True, now)
            now += 25
            first.send_json({"type": "heartbeat", "ts": now + 99999})
            assert first.receive_json() == {"type": "heartbeat_ack", "ts": now}
            check(True, now)
            now += 1
            with client.websocket_connect("/v1/tunnel/host") as second:
                hello(second)
                assert first.receive()["type"] == "websocket.close"
                check(True, now)
                now += 25
                second.send_json({"type": "ping"})
                assert second.receive_json()["type"] == "heartbeat_ack"
                app.state.relay.store.touch_device_seen(device, now=now - 50)
                check(True, now)
        check(False, now)
        now += 1
        with client.websocket_connect("/v1/tunnel/host") as third:
            hello(third)
            check(True, now)
        check(False, now)


def test_a_computer_that_only_reads_is_not_idle(tmp_path, monkeypatch):
    """A long answer comes in for minutes, and the computer that reads it has nothing to send."""
    import secrets

    monkeypatch.setattr("backend.connect_relay.app.TUNNEL_IDLE_TIMEOUT_S", 1.5)
    origin = "https://relay.example"
    cfg = RelayConfig(public_url=origin, auth_mode="shared_secret", data_dir=tmp_path, shared_secret=secrets.token_urlsafe(32))
    with TestClient(create_relay_app(cfg), base_url=origin) as client:
        auth = client.post("/v1/auth/shared-secret", json={"secret": cfg.shared_secret}).json()
        token = auth["access_token"]
        _, priv, _, device = _register_host(client, token, auth["account"]["user_id"])
        path = f"/v1/tunnel/client/{device}"
        proof = cp.create_dpop_proof(cp.generate_dpop_keypair()[0], "GET", f"wss://relay.example{path}", access_token=token)
        with client.websocket_connect("/v1/tunnel/host") as host:
            nonce = host.receive_json()["nonce"]
            host.send_json({"type": "hello_auth", "device_id": device, "access_token": token,
                            "signature": cp.sign_host_hello(priv, device_id=device, nonce=nonce)})
            assert host.receive_json()["type"] == "hello_ok"
            with client.websocket_connect(path, headers={"Authorization": f"Bearer {token}", "DPoP": proof}) as reader:
                session = bytes.fromhex(host.receive_json()["session_id"])
                until = time.monotonic() + 2.5
                while time.monotonic() < until:
                    host.send_bytes(cp.pack_session_frame(session, b"piece"))
                    assert reader.receive_bytes() == b"piece"
                    time.sleep(0.05)

                time.sleep(1)
                host.send_json({"type": "heartbeat"})  # The host is still there. Only the two computers have nothing to say.
                with pytest.raises(WebSocketDisconnect) as closed:
                    reader.receive_bytes()
                assert (closed.value.code, closed.value.reason) == (1001, "idle_timeout")


@pytest.mark.asyncio
async def test_host_replacement_ignores_stale_heartbeat_and_close():
    from backend.connect_relay.broker import RelayBroker

    closing = asyncio.Event()
    release = asyncio.Event()

    class Socket:
        async def close(self, **kwargs):
            closing.set()
            await release.wait()

        async def send_json(self, payload):
            pytest.fail("An inactive host must not receive a heartbeat acknowledgement")

    broker = RelayBroker()
    old = await broker.register_host(device_id="dev", owner_user_id="owner", websocket=Socket())
    replacement = asyncio.create_task(
        broker.register_host(device_id="dev", owner_user_id="owner", websocket=Socket())
    )
    await asyncio.wait_for(closing.wait(), timeout=2)
    assert broker.is_online("dev")
    before = old.last_heartbeat_at
    await broker.handle_host_json(old, {"type": "heartbeat"})
    assert old.last_heartbeat_at == before
    await broker.unregister_host("dev", old)
    assert broker.is_online("dev")
    release.set()
    current = await replacement
    closing.clear()
    release.clear()
    close = asyncio.create_task(current.close())
    await asyncio.wait_for(closing.wait(), timeout=2)
    assert not broker.is_online("dev")
    await broker.handle_host_json(current, {"type": "ping"})
    release.set()
    await close
    assert not broker.is_online("dev")
    await broker.unregister_host("dev", current)


class _Line:
    """The relay's end of a WebSocket. The far side takes something only while `taking` is set."""

    def __init__(self, *, taking: bool = True) -> None:
        self.taking = asyncio.Event()
        if taking:
            self.taking.set()
        self.got: list[bytes] = []
        self.told: list[dict[str, Any]] = []
        self.closed: tuple[int, str] | None = None

    async def send_bytes(self, data: bytes) -> None:
        await self.taking.wait()
        self.got.append(data)

    async def send_json(self, payload: dict[str, Any]) -> None:
        await self.taking.wait()
        self.told.append(payload)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        await self.taking.wait()
        self.closed = (code, reason)


class _OneHost:
    """A broker with one Host online and any number of its owner's computers."""

    def __init__(self) -> None:
        from backend.connect_relay.broker import RelayBroker

        self.broker, self.line = RelayBroker(), _Line()

    async def start(self) -> "_OneHost":
        self.conn = await self.broker.register_host(device_id="dev", owner_user_id="owner", websocket=self.line)
        return self

    async def join(self, line: _Line):
        return await self.broker.open_client_session(host_device_id="dev", owner_user_id="owner", client_jkt="jkt", websocket=line)

    async def send(self, session, payload: bytes, times: int = 1) -> None:
        for _ in range(times):
            await self.broker.handle_host_binary(self.conn, cp.pack_session_frame(session.session_uuid, payload))

    def told(self, kind: str) -> list[dict[str, Any]]:
        return [message for message in self.line.told if message["type"] == kind]


async def _soon(check) -> None:
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_a_slow_client_holds_up_neither_the_host_nor_other_clients():
    relay = await _OneHost().start()
    asleep, awake = _Line(taking=False), _Line()
    slow, quick = await relay.join(asleep), await relay.join(awake)
    async with asyncio.timeout(5):
        await relay.send(slow, b"x" * cp.STREAM_CHUNK_BYTES, times=20)
        await relay.send(quick, b"hello")
    await _soon(lambda: awake.got == [b"hello"])

    # The Host is asked, once, to hold back only that session, and to go on when the Client has caught up.
    pause = {"type": "session_flow", "session_id": slow.session_id, "paused": True}
    await _soon(lambda: relay.told("session_flow") == [pause])
    asleep.taking.set()
    await _soon(lambda: relay.told("session_flow") == [pause, {**pause, "paused": False}])
    await _soon(lambda: len(asleep.got) == 20)
    assert relay.broker.waiting_bytes == slow.waiting_bytes == 0


@pytest.mark.asyncio
async def test_a_host_that_cannot_hold_back_loses_only_the_client_that_sleeps(monkeypatch):
    from backend.connect_relay import broker

    monkeypatch.setattr(broker, "CLIENT_MAX_BYTES", 2 * cp.STREAM_CHUNK_BYTES)
    monkeypatch.setattr(broker, "CLIENT_STALL_S", 0.05)
    relay = await _OneHost().start()
    awake = _Line()
    sleeping, quick = await relay.join(_Line(taking=False)), await relay.join(awake)
    async with asyncio.timeout(5):
        await relay.send(sleeping, b"x" * cp.STREAM_CHUNK_BYTES, times=8)
        await relay.send(quick, b"hello")
    await _soon(lambda: awake.got == [b"hello"])
    gone = {"type": "session_close", "session_id": sleeping.session_id, "reason": "client_stalled"}
    await _soon(lambda: relay.told("session_close") == [gone])
    assert list(relay.conn.sessions.values()) == [quick]
    assert relay.broker.waiting_bytes == 0


@pytest.mark.asyncio
async def test_many_tiny_pieces_count_for_the_memory_they_take(monkeypatch):
    from backend.connect_relay import broker

    monkeypatch.setattr(broker, "CLIENT_MAX_BYTES", cp.STREAM_CHUNK_BYTES)
    monkeypatch.setattr(broker, "CLIENT_STALL_S", 0.05)
    relay = await _OneHost().start()
    sleeping = await relay.join(_Line(taking=False))
    async with asyncio.timeout(5):
        await relay.send(sleeping, b"", times=2000)
    gone = {"type": "session_close", "session_id": sleeping.session_id, "reason": "client_stalled"}
    await _soon(lambda: relay.told("session_close") == [gone])
    assert relay.broker.waiting_bytes == 0


@pytest.mark.asyncio
async def test_a_client_that_takes_nothing_for_long_is_let_go(monkeypatch):
    from backend.connect_relay import broker

    monkeypatch.setattr(broker, "CLIENT_GONE_S", 0.05)
    relay = await _OneHost().start()
    slow_line = _Line()
    asleep, slow = await relay.join(_Line(taking=False)), await relay.join(slow_line)
    for _ in range(4):  # one that takes a piece now and then stays
        await relay.send(slow, b"piece")
        await relay.send(asleep, b"piece")
        await asyncio.sleep(0.03)
    gone = {"type": "session_close", "session_id": asleep.session_id, "reason": "client_stalled"}
    await _soon(lambda: relay.told("session_close") == [gone])
    assert list(relay.conn.sessions.values()) == [slow] and slow_line.got == [b"piece"] * 4
    assert relay.broker.waiting_bytes == 0


@pytest.mark.asyncio
async def test_what_the_host_sent_before_it_closed_a_session_still_arrives():
    relay = await _OneHost().start()
    line = _Line(taking=False)
    session = await relay.join(line)
    async with asyncio.timeout(5):
        await relay.send(session, b"last words", times=3)
        await relay.broker.handle_host_json(
            relay.conn, {"type": "session_close", "session_id": session.session_id, "reason": "rekey_required"}
        )
    line.taking.set()
    await _soon(lambda: line.closed == (1000, "rekey_required"))
    assert line.got == [b"last words"] * 3


@pytest.mark.asyncio
async def test_a_client_that_still_speaks_hears_why_the_host_closed_its_session():
    relay = await _OneHost().start()
    line = _Line()
    session = await relay.join(line)
    await relay.broker.handle_host_json(
        relay.conn, {"type": "session_close", "session_id": session.session_id, "reason": "client_not_approved"}
    )
    await relay.broker.forward_client_binary(session, b"its first message, on the way since before")
    await _soon(lambda: line.closed == (1000, "client_not_approved"))
    assert relay.line.got == []


@pytest.mark.asyncio
async def test_a_host_comes_back_while_its_old_connection_and_a_client_sleep(monkeypatch):
    from backend.connect_relay import broker

    monkeypatch.setattr(broker, "CLOSE_WAIT_S", 0.05)
    relay = await _OneHost().start()
    awake = _Line()
    await relay.join(_Line(taking=False))
    await relay.join(awake)
    relay.line.taking.clear()
    async with asyncio.timeout(5):
        current = await relay.broker.register_host(device_id="dev", owner_user_id="owner", websocket=_Line())
    assert relay.broker.is_current_host(current)
    assert awake.closed == (1001, "host_reconnected")


def test_engine_mcp_public_routes_and_authenticated_host(tmp_path):
    import secrets
    from concurrent.futures import ThreadPoolExecutor

    origin = "https://relay.example"
    cfg = RelayConfig(public_url=origin, auth_mode="shared_secret", data_dir=tmp_path,
                      shared_secret=secrets.token_urlsafe(32))
    app = create_relay_app(cfg)
    with TestClient(app, base_url=origin) as client:
        auth = client.post("/v1/auth/shared-secret", json={"secret": cfg.shared_secret}).json()
        token = auth["access_token"]
        _, priv, _, device = _register_host(client, token, auth["account"]["user_id"])
        issuer = cp.engine_mcp_issuer(origin, device)
        mount = issuer[len(origin):]
        rpc = f"{mount}/mcp"
        metadata = f"/.well-known/oauth-protected-resource{rpc}"
        challenge = client.post(rpc, json={})
        assert challenge.status_code == 401
        assert origin + metadata in challenge.headers["www-authenticate"]
        assert client.get(metadata).status_code == 503
        assert client.get(f"{mount}/api/auth/session").status_code == 404
        assert client.post(rpc, headers={"origin": "https://other.example"}, json={}).status_code == 403
        assert client.post(f"{mount}/oauth/mcp/authorize", data={"action": "allow"}).status_code == 403
        assert client.get(f"{mount}/oauth/mcp/authorize?state=a&state=b").status_code == 400
        assert client.post(rpc + "?url=http://other.example", json={}).status_code == 400
        with client.websocket_connect("/v1/tunnel/host") as ws:
            nonce = ws.receive_json()["nonce"]
            ws.send_json({"type": "hello_auth", "device_id": device, "access_token": token,
                          "engine_mcp": "https://other.example",
                          "signature": cp.sign_host_hello(priv, device_id=device, nonce=nonce)})
            hello = ws.receive_json()
            assert hello["type"] == "hello_ok" and hello["engine_mcp_error"] == "issuer_mismatch"
            assert "engine_mcp" not in hello and client.get(metadata).status_code == 503
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"
        with client.websocket_connect("/v1/tunnel/host") as ws, ThreadPoolExecutor(1) as pool:
            nonce = ws.receive_json()["nonce"]
            ws.send_json({
                "type": "hello_auth", "device_id": device, "access_token": token,
                "engine_mcp": issuer,
                "signature": cp.sign_host_hello(priv, device_id=device, nonce=nonce),
            })
            hello = ws.receive_json()
            assert hello["type"] == "hello_ok" and hello["engine_mcp"] == issuer

            def answer(operation, result):
                request = ws.receive_json()
                assert request["operation"] == operation
                assert request["issuer"] == issuer
                assert request["owner"] == auth["account"]["user_id"]
                envelope = {"type": "engine_mcp_reply", "req_id": request["req_id"]}
                ws.send_json({**envelope, "chunk": cp.b64url_encode(json.dumps(result).encode())})
                ws.send_json({**envelope, "status": 200, "session": "one", "set-cookie": "bad"})
                return request

            pending = pool.submit(client.get, metadata)
            answer("resource", {"resource": issuer + "/mcp"})
            assert pending.result().json() == {"resource": issuer + "/mcp"}
            callback = "grokbot://mcp/oauth/callback"
            params = {"redirect_uri": callback, "resource": issuer + "/mcp"}
            authorize = f"{mount}/oauth/mcp/authorize"
            pending = pool.submit(client.get, authorize, params=params, headers={
                cp.ENGINE_MCP_SOURCE_HEADER: "f" * 32, "x-forwarded-for": "192.0.2.1",
            })
            info = {"clientName": "<script>bad</script>", "relayRequestId": "request-on-pc"}
            forwarded = answer("approval", info)
            source = forwarded["headers"][cp.ENGINE_MCP_SOURCE_HEADER]
            assert len(source) == 32 and source != "f" * 32
            consent = pending.result()
            assert source not in consent.text
            pending = pool.submit(client.get, authorize, params={**params, "state": "retry"})
            assert answer("approval", info)["headers"] == {cp.ENGINE_MCP_SOURCE_HEADER: source}
            assert pending.result().status_code == 200
            assert consent.status_code == 200 and "<script>" not in consent.text
            assert "Supervised" not in consent.text
            assert "request-on-p" in consent.text and "terminates TLS" in consent.text and "Desktop" in consent.text
            for foreign in ("null", "https://other.example"):
                assert client.post(authorize, headers={"origin": foreign}, data={"action": "deny"}).status_code == 403
            pending = pool.submit(client.post, authorize, headers={"origin": origin},
                                  data={"request": json.dumps(params), "action": "deny"},
                                  follow_redirects=False)
            answer("decision", {"redirectTo": callback + "?error=access_denied"})
            assert pending.result().headers["location"] == callback + "?error=access_denied"
            bearer = "Bearer " + secrets.token_urlsafe(20)
            pending = pool.submit(client.post, rpc, json={"method": "tools/list"}, headers={
                "authorization": bearer, "x-nabla-connect-tunnel": "forged",
                "x-forwarded-host": "other.example", "cookie": "untrusted",
            })
            forwarded = answer("rpc", {"tools": []})
            assert forwarded["headers"] == {"authorization": bearer}
            response = pending.result()
            assert response.json() == {"tools": []}
            assert response.headers["mcp-session-id"] == "one" and "set-cookie" not in response.headers


def test_engine_mcp_browser_submits_approve_deny_and_retries(tmp_path, monkeypatch):
    """Chromium이 폼과 Origin을 만들고 실제 릴레이가 판정한다. 바깥 네트워크는 쓰지 않는다."""
    import secrets
    import subprocess
    from contextlib import ExitStack
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from unittest.mock import AsyncMock
    from backend.executor.adapters.cli_common import clean_env
    from backend.connect_relay.broker import RelayBroker
    from tests.test_connect_client import _make_self_signed_loopback_tls
    from tests.test_connect_e2e import _bind_loopback_socket, _LiveUvicorn

    frontend = Path(__file__).resolve().parents[1] / "frontend"
    if not (frontend / "node_modules/playwright").is_dir():
        pytest.skip("Requires the frontend Playwright installation")
    with TemporaryDirectory(dir=tmp_path) as tls, _bind_loopback_socket() as sock, ExitStack() as stack:
        cert, key, trust = _make_self_signed_loopback_tls(Path(tls))
        origin = f"https://127.0.0.1:{sock.getsockname()[1]}"
        config = RelayConfig(public_url=origin, auth_mode="shared_secret", data_dir=tmp_path,
                             shared_secret=secrets.token_urlsafe(32))
        callback = origin + "/healthz"
        server = _LiveUvicorn(create_relay_app(config), sock=sock, ssl_certfile=str(cert), ssl_keyfile=str(key))
        stack.enter_context(server)
        client = stack.enter_context(httpx.Client(base_url=origin, verify=trust, trust_env=False))
        auth = client.post("/v1/auth/shared-secret", json={"secret": config.shared_secret}).json()
        _, _, _, device = _register_host(client, auth["access_token"], auth["account"]["user_id"])
        authorize = cp.engine_mcp_issuer(origin, device) + "/oauth/mcp/authorize"

        def answer(**request):
            if request["operation"] == "approval":
                data = {"clientName": "Browser test", "relayRequestId": "request-from-pc"}
            else:
                decision = json.loads(cp.b64url_decode(request["body"]))["decision"]
                if decision.get("code") == "incorrect":
                    return {"status": 400, "body": b"{}"}
                data = {"redirectTo": callback + ("?error=access_denied" if decision["_tag"] == "deny" else "?code=ok")}
            return {"status": 200, "body": json.dumps(data).encode()}

        monkeypatch.setattr(RelayBroker, "request_engine_mcp", AsyncMock(side_effect=answer))
        response = client.get(authorize, params={"redirect_uri": callback, "state": "original"})
        assert response.status_code == 200
        script = """
          const {chromium} = require('playwright')
          const {url,callback} = JSON.parse(require('node:fs').readFileSync(0,'utf8'))
          ;(async () => {
            const browser = await chromium.launch()
            try {
              const page = await browser.newPage({ignoreHTTPSErrors:true})
              page.setDefaultTimeout(10000)
              await page.goto(url)
              await page.getByLabel('Approval code').fill('incorrect')
              await page.getByRole('button',{name:'Approve'}).click()
              await page.getByRole('alert').waitFor()
              const retry = page.url()
              await page.getByLabel('Approval code').fill('correct')
              await page.getByRole('button',{name:'Approve'}).click()
              await page.waitForURL(callback+'?code=ok')
              await page.goto(url)
              await page.getByRole('button',{name:'Deny'}).click()
              await page.waitForURL(callback+'?error=access_denied')
              process.stdout.write(retry)
            } finally { await browser.close() }
          })().catch(error=>{ console.error(error); process.exitCode=1 })
        """
        assert response.headers["referrer-policy"] == "no-referrer"
        result = subprocess.run(["node", "-e", script], cwd=frontend, env=clean_env(), check=True,
                                input=json.dumps({"url": str(response.url), "callback": callback}),
                                capture_output=True, text=True, timeout=65)
        assert "incorrect" not in result.stdout
        assert parse_qs(urlsplit(result.stdout).query)["state"] == ["original"]


@pytest.mark.asyncio
async def test_engine_mcp_pending_replies_bound_to_owner_and_socket():
    from unittest.mock import AsyncMock
    from backend.connect_relay.broker import HostOfflineError, RelayBroker

    broker = RelayBroker()
    sent = asyncio.Queue()
    ws = AsyncMock()
    ws.send_json.side_effect = sent.put
    host = await broker.register_host(device_id="a", owner_user_id="owner", websocket=ws, engine_issuer="a")
    other = await broker.register_host(device_id="b", owner_user_id="other", websocket=AsyncMock(), engine_issuer="b")

    def dispatch(owner):
        return broker.request_engine_mcp(device_id="a", owner=owner, issuer="a",
                                         operation="resource", headers={}, body="")

    with pytest.raises(HostOfflineError):
        await dispatch("other")
    result = asyncio.create_task(dispatch("owner"))
    request = await sent.get()
    reply = {"type": "engine_mcp_reply", "req_id": request["req_id"], "status": 200}
    await broker.handle_host_json(other, reply)
    assert request["req_id"] in host.pending_mcp and not result.done()
    await broker.register_host(device_id="a", owner_user_id="owner", websocket=AsyncMock())
    await broker.handle_host_json(host, reply)
    with pytest.raises(HostOfflineError):
        await result
    assert not host.pending_mcp


def test_healthz_well_known_and_shared_secret_mode(tmp_path, monkeypatch):
    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="shared_secret",
        data_dir=tmp_path / "relay-data",
        shared_secret="test-shared-secret-value-99",
    )
    app = create_relay_app(cfg)
    with TestClient(app) as client:
        r = client.get("/healthz")
        assert r.status_code == 200
        assert r.json() == {
            "ok": True,
            "service": "nabla-connect-relay",
            "auth_mode": "shared_secret",
            "protocol": cp.PROTOCOL_VERSION,
        }

        # 디스크가 차면 살아 있다고 답하지 않는다
        with monkeypatch.context() as patch:
            patch.setattr(relay_app, "STORE_ROOM", 1 << 62)
            full = client.get("/healthz")
            assert (full.status_code, full.json()["ok"]) == (503, False)

        wk = client.get("/.well-known/nabla-connect.json")
        assert wk.status_code == 200
        wk_body = wk.json()
        assert wk_body["issuer"] == "http://testserver"
        assert wk_body["protocol_version"] == cp.PROTOCOL_VERSION
        assert len(wk_body["keys"]) == 1
        kid_first = wk_body["keys"][0]["kid"]
        assert wk_body["keys"][0]["kty"] == "OKP"
        assert wk_body["keys"][0]["crv"] == "Ed25519"
        assert wk_body["keys"][0]["alg"] == "EdDSA"

        # Wrong shared secret -> 401
        bad = client.post("/v1/auth/shared-secret", json={"secret": "wrong-secret"})
        assert bad.status_code == 401

        # Correct shared secret -> 200 + Relay EdDSA JWT strictly bound to local-owner
        ok = client.post("/v1/auth/shared-secret", json={"secret": "test-shared-secret-value-99"})
        assert ok.status_code == 200
        tokens = ok.json()
        assert tokens["account"]["user_id"] == "local-owner"
        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]

        # Shared-secret mode MUST reject arbitrary account_id claims (Codex P2-6)
        spoof_acct = client.post(
            "/v1/auth/shared-secret",
            json={"secret": "test-shared-secret-value-99", "account_id": "other-owner"},
        )
        assert spoof_acct.status_code == 400
        assert spoof_acct.json()["detail"] == "account_id_not_allowed"

        me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
        assert me.status_code == 200
        assert me.json()["user_id"] == "local-owner"
        assert me.json()["entitlement_ok"] is True

        # Refresh token rotation
        refreshed = client.post("/v1/auth/refresh", json={"refresh_token": refresh_token})
        assert refreshed.status_code == 200
        assert refreshed.json()["account"]["user_id"] == "local-owner"

        # OAuth PKCE endpoints disabled in shared_secret mode
        assert client.post(
            "/v1/auth/start",
            json={"code_challenge": "a" * 43, "code_challenge_method": "S256", "device_name": "Box"},
        ).status_code == 404

    # Restarting with the same data_dir preserves the Relay signing keypair & kid
    app2 = create_relay_app(cfg)
    with TestClient(app2) as client2:
        assert client2.get("/.well-known/nabla-connect.json").json()["keys"][0]["kid"] == kid_first


# ── Supabase Mode: PKCE, JWKS (ES256/RS256 only) & RLS Entitlement Check ──────


def test_the_relay_reads_the_certificate_store_only_once(tmp_path, monkeypatch):
    """It asks the sign-in service about every computer that comes online. Reading the store for each stopped all open connections meanwhile."""
    service = RelayAuthService(RelayConfig(auth_mode="supabase", data_dir=tmp_path, supabase_url="https://auth.example", supabase_publishable_key="pk"))
    builders = [service._http_client, ExternalJwksCache(jwks_url="https://auth.example/jwks")._client]
    reads = []
    real = ssl.SSLContext.load_verify_locations
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", lambda *a, **kw: (reads.append(1), real(*a, **kw))[1])
    for _ in range(3):
        for build in builders:
            assert build()._transport._pool._ssl_context.verify_mode == ssl.CERT_REQUIRED
    assert len(reads) <= 1


def test_supabase_mode_pkce_jwks_and_rls_entitlement(tmp_path):
    idp_priv, _ = cp.generate_dpop_keypair()
    idp_kid = "sb-es256-kid-1"
    jwks_payload = {"keys": [_ec_public_jwk(idp_priv, idp_kid)]}
    publishable_key = "sb_publishable_demo_key_123456"
    supabase_url = "https://example.supabase.co"

    entitlement_state: dict[str, Any] = {
        "rows": [{"tier": "pro", "expires_at": "2099-01-01T00:00:00Z"}],
        "captured_headers": [],
        "user_confirmed": True,
        "user_calls": 0,
    }

    def make_sb_jwt(
        *,
        sub: str = "11111111-2222-3333-4444-555555555555",
        email: str = "alice@example.com",
        email_verified: bool | None = True,
        user_metadata: dict[str, Any] | None = None,
        amr: list[dict[str, Any]] | None = None,
        alg: str = "ES256",
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": f"{supabase_url}/auth/v1",
            "aud": "authenticated",
            "sub": sub,
            "role": "authenticated",
            "email": email,
            "iat": now,
            "exp": now + 3600,
        }
        if email_verified is not None:
            claims["email_verified"] = email_verified
        if user_metadata is not None:
            claims["user_metadata"] = user_metadata
        if amr is not None:
            claims["amr"] = amr
        if alg == "ES256":
            return jwt.encode(claims, idp_priv, algorithm="ES256", headers={"kid": idp_kid, "alg": "ES256"})
        if alg == "HS256":
            return jwt.encode(
                claims,
                "forged-hmac-key-at-least-32-bytes-long",
                algorithm="HS256",
                headers={"kid": idp_kid, "alg": "HS256"},
            )
        header = cp.b64url_encode(json.dumps({"alg": "none", "kid": idp_kid}).encode())
        body = cp.b64url_encode(json.dumps(claims).encode())
        return f"{header}.{body}."

    def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/.well-known/jwks.json":
            return httpx.Response(200, json=jwks_payload)
        if request.url.path == "/auth/v1/user":
            entitlement_state["user_calls"] += 1
            auth_hdr = request.headers.get("authorization", "")
            tok_raw = auth_hdr.split(" ", 1)[1] if " " in auth_hdr else ""
            sub_val = jwt.decode(tok_raw, options={"verify_signature": False}).get("sub")
            return httpx.Response(
                200,
                json={
                    "id": sub_val,
                    "identities": entitlement_state.get("identities", []),
                    "email_confirmed_at": "2026-01-01T00:00:00Z" if entitlement_state["user_confirmed"] else None,
                },
            )
        if request.url.path == "/auth/v1/token" and request.url.params.get("grant_type") == "refresh_token":
            return httpx.Response(200, json={
                "access_token": make_sb_jwt(user_metadata={"avatar_url": "https://lh3.googleusercontent.com/a/new"}),
                "expires_in": 3600,
            })
        if request.url.path == "/auth/v1/token" and request.url.params.get("grant_type") == "pkce":
            assert request.headers.get("apikey") == publishable_key
            return httpx.Response(
                200,
                json={
                    "access_token": make_sb_jwt(user_metadata={"picture": "https://lh3.googleusercontent.com/a/pat"}),
                    "user": {"id": "11111111-2222-3333-4444-555555555555", "identities": [
                        {"provider": "google", "identity_data": {"avatar_url": "https://lh3.googleusercontent.com/a/google"}},
                    ]},
                    "refresh_token": "sb-refresh-token-1",
                    "expires_in": 3600,
                },
            )
        if request.url.path == "/rest/v1/entitlements":
            entitlement_state["captured_headers"].append(dict(request.headers))
            return httpx.Response(200, json=entitlement_state["rows"])
        return httpx.Response(404, json={"error": "not_found"})

    # Reject privileged key in config
    with pytest.raises(ValueError):
        RelayConfig(
            public_url="http://testserver",
            auth_mode="supabase",
            data_dir=tmp_path / "bad-cfg",
            supabase_url=supabase_url,
            supabase_publishable_key="sb_secret_never_allowed",
        )

    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="supabase",
        data_dir=tmp_path / "sb-relay",
        supabase_url=supabase_url,
        supabase_publishable_key=publishable_key,
        require_entitlement=True,
        allowed_emails=("alice@example.com",),
    )
    app = create_relay_app(cfg, http_transport=httpx.MockTransport(mock_handler))

    with TestClient(app) as client:
        # Shared-secret endpoint MUST return 404 in supabase mode
        assert client.post("/v1/auth/shared-secret", json={"secret": "anything"}).status_code == 404

        # Full Supabase PKCE flow: start -> /v1/auth/go (asks, then 303 + HttpOnly cookie, NO state to Supabase)
        # -> poll(202) -> callback(cookie correlation, NO state param) -> poll(200)
        verifier = "v" * 64
        challenge = cp.b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        started = client.post(
            "/v1/auth/start",
            json={"code_challenge": challenge, "code_challenge_method": "S256", "device_name": "Laptop"},
        )
        assert started.status_code == 200
        start_body = started.json()
        parsed_go = urlsplit(start_body["authorize_url"])
        go_qs = parse_qs(parsed_go.query)
        assert parsed_go.path == "/v1/auth/go"
        assert len(go_qs.get("s") or []) == 1
        go_token = go_qs["s"][0]

        # Continue on /v1/auth/go without auto-following the redirect
        go_resp = _continue_sign_in(client, go_token)
        assert go_resp.status_code == 303
        loc_parsed = urlsplit(go_resp.headers["location"])
        loc_qs = parse_qs(loc_parsed.query)
        assert loc_parsed.path == "/auth/v1/authorize"
        assert loc_qs["provider"] == ["google"]
        assert loc_qs["redirect_to"] == ["http://testserver/v1/auth/callback"]
        assert loc_qs["code_challenge"] == [challenge]
        assert "state" not in loc_qs  # Never pass external state to Supabase GoTrue!
        set_cookie = go_resp.headers.get("set-cookie", "")
        assert "nabla_connect_oauth=" in set_cookie and "httponly" in set_cookie.lower() and "samesite=lax" in set_cookie.lower()
        cookie_val = go_resp.cookies["nabla_connect_oauth"]

        # One-time go token cannot be replayed
        assert client.get("/v1/auth/go", params={"s": go_token}, follow_redirects=False).status_code == 400
        assert client.post("/v1/auth/go", params={"s": go_token}, follow_redirects=False).status_code == 400

        # Poll before callback -> 202 pending
        pending = client.post(
            "/v1/auth/poll",
            json={
                "login_id": start_body["login_id"],
                "poll_token": start_body["poll_token"],
                "code_verifier": verifier,
            },
        )
        assert pending.status_code == 202

        # Callback WITHOUT cookie fails even if query state supplied
        client.cookies.clear()
        no_cookie_cb = client.get("/v1/auth/callback", params={"state": "forged", "code": "pkce-code-123"})
        assert no_cookie_cb.status_code == 400

        # XSS payload in callback error with valid cookie is HTML-escaped and CSP has zero script-src
        started_xss = client.post(
            "/v1/auth/start",
            json={"code_challenge": challenge, "code_challenge_method": "S256", "device_name": "X"},
        ).json()
        go_xss = _continue_sign_in(client, parse_qs(urlsplit(started_xss["authorize_url"]).query)["s"][0])
        client.cookies.clear()
        client.cookies.set("nabla_connect_oauth", go_xss.cookies["nabla_connect_oauth"])
        xss_cb = client.get("/v1/auth/callback", params={"error": "<script>alert(1)</script>"})
        assert xss_cb.status_code == 400
        assert "<script>" not in xss_cb.text
        assert "&lt;script&gt;" in xss_cb.text
        assert "default-src 'none'" in xss_cb.headers["content-security-policy"]

        # Real callback with signed HttpOnly cookie and NO query state succeeds
        client.cookies.clear()
        client.cookies.set("nabla_connect_oauth", cookie_val)
        cb = client.get("/v1/auth/callback", params={"code": "pkce-code-123"})
        assert cb.status_code == 200
        assert "default-src 'none'" in cb.headers["content-security-policy"]

        # Poll after callback -> 200 + verified account
        polled = client.post(
            "/v1/auth/poll",
            json={
                "login_id": start_body["login_id"],
                "poll_token": start_body["poll_token"],
                "code_verifier": verifier,
            },
        )
        assert polled.status_code == 200
        access_token = polled.json()["access_token"]
        assert polled.json()["account"]["email"] == "alice@example.com"
        assert polled.json()["account"]["tier"] == "pro"
        assert polled.json()["account"]["picture"] == "https://lh3.googleusercontent.com/a/google"

        # Verify PostgREST entitlement call used user's own JWT + publishable key, ZERO service role key!
        assert entitlement_state["captured_headers"]
        last_hdrs = {k.lower(): v for k, v in entitlement_state["captured_headers"][-1].items()}
        assert last_hdrs["authorization"] == f"Bearer {access_token}"
        assert last_hdrs["apikey"] == publishable_key
        assert "service_role" not in json.dumps(last_hdrs).lower()

        me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
        assert me.json()["picture"] == "https://lh3.googleusercontent.com/a/pat"
        assert "engine_account" not in me.json()
        response, _, _, device_id = _register_host(client, access_token, me.json()["user_id"])
        assert response.status_code == 200
        def check_account(token=access_token):
            return client.get("/v1/auth/me", headers={
                "Authorization": f"Bearer {token}", cp.ENGINE_DEVICE_HEADER: device_id})

        identity = {"provider": "google", "id": "google-owner", "identity_data": {
            "email": me.json()["email"], "email_verified": True, "sub": "google-owner"}}
        for identities in [[], [identity, identity], [{**identity, "id": "mismatch"}],
                           [{**identity, "identity_data": {**identity["identity_data"], "email_verified": False}}]]:
            entitlement_state["identities"] = identities
            assert check_account().status_code == 403
        entitlement_state["identities"] = [identity]
        assert check_account().json()["engine_account"] == cp.engine_account_claim(
            device_id, cp.engine_account_key("google-owner"), me.json()["email"])
        assert check_account(make_sb_jwt(sub="99999999-2222-3333-4444-555555555555")).status_code == 403
        refreshed = client.post("/v1/auth/refresh", json={"refresh_token": polled.json()["refresh_token"]})
        assert refreshed.status_code == 200
        assert refreshed.json()["account"]["picture"] == "https://lh3.googleusercontent.com/a/new"
        invalid = make_sb_jwt(user_metadata={"picture": "https://lh3.googleusercontent.com.example.org/photo"})
        no_photo = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {invalid}"})
        assert no_photo.status_code == 200 and "picture" not in no_photo.json()

        # Reject HS256 & alg=none JWTs
        for bad_tok in (make_sb_jwt(alg="HS256"), make_sb_jwt(alg="none")):
            assert client.get("/v1/devices", headers={"Authorization": f"Bearer {bad_tok}"}).status_code == 401

        # Reject unverified email
        unverified_tok = make_sb_jwt(email_verified=False)
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {unverified_tok}"}).status_code == 403

        # Spoofed user_metadata.email_verified=True + amr oauth MUST NOT bypass /auth/v1/user confirmation!
        entitlement_state["user_confirmed"] = False
        spoofed_meta_tok = make_sb_jwt(
            sub="22222222-2222-3333-4444-555555555555",
            email_verified=None,
            user_metadata={"email_verified": True},
            amr=[{"method": "oauth"}],
        )
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {spoofed_meta_tok}"}).status_code == 403
        assert entitlement_state["user_calls"] >= 1
        entitlement_state["user_confirmed"] = True
        confirmed_tok = make_sb_jwt(
            sub="33333333-2222-3333-4444-555555555555",
            email_verified=None,
            user_metadata={},
        )
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {confirmed_tok}"}).status_code == 200

        # Reject email outside allowed_emails
        blocked_email_tok = make_sb_jwt(email="mallory@example.com")
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {blocked_email_tok}"}).status_code == 403

        # Entitlement fail-closed: null expires_at and 'free' tier MUST be rejected (Sec P2-2)
        entitlement_state["rows"] = [{"tier": "pro", "expires_at": None}]
        null_exp_tok = make_sb_jwt(sub="44444444-2222-3333-4444-555555555555")
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {null_exp_tok}"}).status_code == 403

        entitlement_state["rows"] = [{"tier": "free", "expires_at": "2099-01-01T00:00:00Z"}]
        free_tier_tok = make_sb_jwt(sub="55555555-2222-3333-4444-555555555555")
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {free_tier_tok}"}).status_code == 403

        # Unentitled user -> 403 on protected endpoints
        entitlement_state["rows"] = []
        unentitled_tok = make_sb_jwt(sub="99999999-2222-3333-4444-555555555555")
        resp_unentitled = client.get("/v1/devices", headers={"Authorization": f"Bearer {unentitled_tok}"})
        assert resp_unentitled.status_code == 403
        assert resp_unentitled.json()["detail"] == "entitlement_required"

        # /v1/auth/me reports entitlement_ok=False without raising 403 so UI can show upgrade prompt
        me_unentitled = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {unentitled_tok}"})
        assert me_unentitled.status_code == 200
        assert me_unentitled.json()["entitlement_ok"] is False


def test_oidc_mode_rs256_verification(tmp_path):
    # OIDC mode MUST fail closed if issuer or audience/client_id is omitted (Sec P1-2)
    with pytest.raises(ValueError):
        RelayConfig(public_url="http://testserver", auth_mode="oidc", data_dir=tmp_path / "bad-oidc-1")
    with pytest.raises(ValueError):
        RelayConfig(
            public_url="http://testserver",
            auth_mode="oidc",
            data_dir=tmp_path / "bad-oidc-2",
            oidc_issuer="https://idp.example.org",
        )

    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "oidc-rs256-1"
    jwks_doc = {"keys": [_rsa_public_jwk(rsa_priv, kid)]}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/jwks.json":
            return httpx.Response(200, json=jwks_doc)
        return httpx.Response(404)

    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="oidc",
        data_dir=tmp_path / "oidc-relay",
        oidc_issuer="https://idp.example.org",
        oidc_client_id="nabla-connect-client",
        oidc_audience="nabla-connect-client",
    )
    app = create_relay_app(cfg, http_transport=httpx.MockTransport(handler))
    now = int(time.time())
    token = jwt.encode(
        {
            "iss": "https://idp.example.org",
            "aud": "nabla-connect-client",
            "sub": "oidc-user-7",
            "email": "bob@example.org",
            "email_verified": True,
            "iat": now,
            "exp": now + 3600,
        },
        rsa_priv,
        algorithm="RS256",
        headers={"kid": kid, "alg": "RS256"},
    )
    no_verified_tok = jwt.encode(
        {
            "iss": "https://idp.example.org",
            "aud": "nabla-connect-client",
            "sub": "oidc-user-8",
            "email": "unverified@example.org",
            "iat": now,
            "exp": now + 3600,
        },
        rsa_priv,
        algorithm="RS256",
        headers={"kid": kid, "alg": "RS256"},
    )
    wrong_aud_tok = jwt.encode(
        {
            "iss": "https://idp.example.org",
            "aud": "other-client",
            "sub": "oidc-user-7",
            "email": "bob@example.org",
            "email_verified": True,
            "iat": now,
            "exp": now + 3600,
        },
        rsa_priv,
        algorithm="RS256",
        headers={"kid": kid, "alg": "RS256"},
    )
    with TestClient(app) as client:
        r = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        assert r.json()["user_id"] == "oidc-user-7"
        assert client.get("/v1/auth/me", headers={"Authorization": f"Bearer {no_verified_tok}"}).status_code == 403
        assert client.get("/v1/auth/me", headers={"Authorization": f"Bearer {wrong_aud_tok}"}).status_code == 401


# ── Device Registry, Limits & Cross-Owner Isolation ───────────────────────────


def test_device_crud_cap_hijack_and_cross_owner_isolation(tmp_path):
    idp_priv, _ = cp.generate_dpop_keypair()
    idp_kid = "iso-es256-1"
    jwks_doc = {"keys": [_ec_public_jwk(idp_priv, idp_kid)]}

    def make_oidc_token(sub: str, email: str) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": "https://idp.example.org",
                "aud": "nabla-connect-client",
                "sub": sub,
                "email": email,
                "email_verified": True,
                "iat": now,
                "exp": now + 3600,
            },
            idp_priv,
            algorithm="ES256",
            headers={"kid": idp_kid, "alg": "ES256"},
        )

    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="oidc",
        data_dir=tmp_path / "iso-relay",
        oidc_issuer="https://idp.example.org",
        oidc_client_id="nabla-connect-client",
        oidc_audience="nabla-connect-client",
    )
    app = create_relay_app(
        cfg,
        http_transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json=jwks_doc) if req.url.path == "/.well-known/jwks.json" else httpx.Response(404)
        ),
    )
    with TestClient(app) as client:
        tok_a = make_oidc_token("owner-a", "a@example.org")
        tok_b = make_oidc_token("owner-b", "b@example.org")

        # Register device for Owner A with valid authenticated HTTPS direct endpoint & engine signing key
        _, eng_pub = cp.generate_ed25519_keypair()
        eng_pub_b64 = cp.ed25519_public_key_to_b64(eng_pub)
        r, priv_a, pub_a, dev_a = _register_host(
            client,
            tok_a,
            "owner-a",
            name="Owner-A-PC",
            direct_endpoints=["https://100.64.1.2:41234"],
            engine_signing_public_key=eng_pub_b64,
        )
        assert r.status_code == 200
        reg_doc = r.json()
        assert reg_doc["device_id"] == dev_a
        assert reg_doc["direct_endpoints"] == ["https://100.64.1.2:41234"]
        assert reg_doc["engine_signing_public_key"] == eng_pub_b64
        assert reg_doc["registration_payload_json"] and reg_doc["registration_signature"]

        # Replaying the exact same registration nonce MUST be rejected with 401 registration_replay
        replay_sig, replay_ts, replay_nonce = cp.sign_device_registration(
            priv_a,
            device_id=dev_a,
            owner_user_id="owner-a",
            name="Owner-A-PC",
            platform="windows",
            engine_environment_id=f"env-{dev_a[-6:]}",
            engine_signing_public_key=eng_pub_b64,
            direct_endpoints=["https://100.64.1.2:41234"],
        )
        replay_body = {
            "device_id": dev_a,
            "public_key_ed25519": pub_a,
            "name": "Owner-A-PC",
            "platform": "windows",
            "engine_environment_id": f"env-{dev_a[-6:]}",
            "engine_signing_public_key": eng_pub_b64,
            "direct_endpoints": ["https://100.64.1.2:41234"],
            "protocol_version": cp.PROTOCOL_VERSION,
            "timestamp": replay_ts,
            "nonce": replay_nonce,
            "signature": replay_sig,
        }
        assert client.post("/v1/devices/register", headers={"Authorization": f"Bearer {tok_a}"}, json=replay_body).status_code == 200
        r_dup = client.post("/v1/devices/register", headers={"Authorization": f"Bearer {tok_a}"}, json=replay_body)
        assert r_dup.status_code == 401 and r_dup.json()["detail"] == "registration_replay"

        # Reject cleartext non-loopback LAN endpoint AND SSRF metadata endpoint on register
        for bad_ep in ("http://100.64.1.2:41234", "http://169.254.169.254:80", "https://[fd00:ec2::254]:443"):
            r_bad, _, _, _ = _register_host(
                client,
                tok_a,
                "owner-a",
                name="Bad-EP",
                direct_endpoints=[bad_ep],
            )
            assert r_bad.status_code == 400, bad_ep

        # Cross-owner hijack of Owner A's device_id -> 409!
        hijack_sig, hijack_ts, hijack_nonce = cp.sign_device_registration(
            priv_a,
            device_id=dev_a,
            owner_user_id="owner-b",
            name="Stolen",
            platform="linux",
        )
        r_hijack = client.post(
            "/v1/devices/register",
            headers={"Authorization": f"Bearer {tok_b}"},
            json={
                "device_id": dev_a,
                "public_key_ed25519": pub_a,
                "name": "Stolen",
                "platform": "linux",
                "protocol_version": cp.PROTOCOL_VERSION,
                "timestamp": hijack_ts,
                "nonce": hijack_nonce,
                "signature": hijack_sig,
            },
        )
        assert r_hijack.status_code == 409

        # Owner B cannot list, delete, or mint Owner A's device
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {tok_b}"}).json()["devices"] == []
        assert client.delete(f"/v1/devices/{dev_a}", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 404

        dpop_priv, _ = cp.generate_dpop_keypair()
        _, enc_pub = cp.generate_x25519_keypair()
        enc_b64 = cp.x25519_public_key_to_b64(enc_pub)
        dpop_proof = cp.create_dpop_proof(dpop_priv, "POST", f"http://testserver/v1/devices/{dev_a}/mint", access_token=tok_b)
        client_proof = cp.sign_client_mint_proof(
            dpop_priv, host_device_id=dev_a, client_enc_pub=enc_b64, client_label="Intruder"
        )
        r_cross_mint = client.post(
            f"/v1/devices/{dev_a}/mint",
            headers={"Authorization": f"Bearer {tok_b}", "DPoP": dpop_proof},
            json={
                "client_device_id": "client-b",
                "client_label": "Intruder",
                "client_enc_pub": enc_b64,
                "client_mint_proof": client_proof,
            },
        )
        assert r_cross_mint.status_code == 404

        # Enforce MAX_DEVICES_PER_OWNER = 20 (Owner A already has 1; add 19 more -> 21st rejected)
        for idx in range(cp.MAX_DEVICES_PER_OWNER - 1):
            resp_i, _, _, _ = _register_host(client, tok_a, "owner-a", name=f"Box-{idx}")
            assert resp_i.status_code == 200
        resp_overflow, _, _, _ = _register_host(client, tok_a, "owner-a", name="Box-Overflow")
        assert resp_overflow.status_code == 400
        assert resp_overflow.json()["detail"] == "device_limit_exceeded"

        # Owner A deletes dev_a -> now can register a fresh one
        assert client.delete(f"/v1/devices/{dev_a}", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 200
        resp_after_del, _, _, _ = _register_host(client, tok_a, "owner-a", name="Box-Replacement")
        assert resp_after_del.status_code == 200


# ── Live WebSocket Tests: Host Auth, Mint Roundtrip, DPoP Replay & Blind E2EE ─


def test_live_host_ws_mint_roundtrip_dpop_replay_and_e2ee_tunnel(tmp_path):
    port = _free_ephemeral_port()
    public_url = f"http://127.0.0.1:{port}"
    idp_priv, _ = cp.generate_dpop_keypair()
    idp_kid = "live-oidc-1"
    jwks_doc = {"keys": [_ec_public_jwk(idp_priv, idp_kid)]}

    def make_tok(sub: str) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": "https://idp.example.org",
                "aud": "nabla-connect-client",
                "sub": sub,
                "email": f"{sub}@example.org",
                "email_verified": True,
                "iat": now,
                "exp": now + 3600,
            },
            idp_priv,
            algorithm="ES256",
            headers={"kid": idp_kid, "alg": "ES256"},
        )

    cfg = RelayConfig(
        public_url=public_url,
        auth_mode="oidc",
        data_dir=tmp_path / "live-relay",
        oidc_issuer="https://idp.example.org",
        oidc_client_id="nabla-connect-client",
        oidc_audience="nabla-connect-client",
        bind_host="127.0.0.1",
        bind_port=port,
    )
    app = create_relay_app(
        cfg,
        http_transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json=jwks_doc) if req.url.path == "/.well-known/jwks.json" else httpx.Response(404)
        ),
    )

    async def scenario():
        async with httpx.AsyncClient(base_url=public_url, timeout=10.0) as http:
            tok_a = make_tok("owner-a")
            tok_b = make_tok("owner-b")
            jwks = (await http.get("/.well-known/nabla-connect.json")).json()

            # Register Host
            host_priv, host_pub = cp.generate_ed25519_keypair()
            host_pub_b64 = cp.ed25519_public_key_to_b64(host_pub)
            host_dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
            sig, ts, nonce = cp.sign_device_registration(
                host_priv,
                device_id=host_dev_id,
                owner_user_id="owner-a",
                name="Studio Desktop",
                platform="linux",
            )
            reg = await http.post(
                "/v1/devices/register",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={
                    "device_id": host_dev_id,
                    "public_key_ed25519": host_pub_b64,
                    "name": "Studio Desktop",
                    "platform": "linux",
                    "protocol_version": cp.PROTOCOL_VERSION,
                    "timestamp": ts,
                    "nonce": nonce,
                    "signature": sig,
                },
            )
            assert reg.status_code == 200

            # Offline host -> mint returns 503
            dpop_priv, _ = cp.generate_dpop_keypair()
            client_enc_priv, client_enc_pub = cp.generate_x25519_keypair()
            client_enc_pub_b64 = cp.x25519_public_key_to_b64(client_enc_pub)
            mint_url = f"{public_url}/v1/devices/{host_dev_id}/mint"

            # DPoP proof missing `ath` (access_token hash) MUST be rejected with 401 (Sec P3-3)
            no_ath_proof = cp.create_dpop_proof(dpop_priv, "POST", mint_url)
            r_no_ath = await http.post(
                f"/v1/devices/{host_dev_id}/mint",
                headers={"Authorization": f"Bearer {tok_a}", "DPoP": no_ath_proof},
                json={
                    "client_device_id": "laptop-1",
                    "client_label": "Laptop",
                    "client_enc_pub": client_enc_pub_b64,
                    "client_mint_proof": cp.sign_client_mint_proof(
                        dpop_priv, host_device_id=host_dev_id, client_enc_pub=client_enc_pub_b64, client_label="Laptop"
                    ),
                },
            )
            assert r_no_ath.status_code == 401
            assert r_no_ath.json()["detail"] == "invalid_dpop:access_token_hash_mismatch"

            offline_proof = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=tok_a)
            r_off = await http.post(
                f"/v1/devices/{host_dev_id}/mint",
                headers={"Authorization": f"Bearer {tok_a}", "DPoP": offline_proof},
                json={
                    "client_device_id": "laptop-1",
                    "client_label": "Laptop",
                    "client_enc_pub": client_enc_pub_b64,
                    "client_mint_proof": cp.sign_client_mint_proof(
                        dpop_priv, host_device_id=host_dev_id, client_enc_pub=client_enc_pub_b64, client_label="Laptop"
                    ),
                },
            )
            assert r_off.status_code == 503

            # Replaying the exact same DPoP proof (same jti) is rejected with 401 dpop_replay!
            r_replay = await http.post(
                f"/v1/devices/{host_dev_id}/mint",
                headers={"Authorization": f"Bearer {tok_a}", "DPoP": offline_proof},
                json={
                    "client_device_id": "laptop-1",
                    "client_label": "Laptop",
                    "client_enc_pub": client_enc_pub_b64,
                    "client_mint_proof": cp.sign_client_mint_proof(
                        dpop_priv, host_device_id=host_dev_id, client_enc_pub=client_enc_pub_b64, client_label="Laptop"
                    ),
                },
            )
            assert r_replay.status_code == 401
            assert r_replay.json()["detail"] == "dpop_replay"

            # Host WS rejects invalid signature
            async with websockets.connect(f"ws://127.0.0.1:{port}/v1/tunnel/host") as bad_ws:
                ch = json.loads(await bad_ws.recv())
                assert ch["type"] == "hello_challenge"
                await bad_ws.send(
                    json.dumps(
                        {
                            "type": "hello_auth",
                            "device_id": host_dev_id,
                            "access_token": tok_a,
                            "signature": cp.b64url_encode(b"\x00" * 64),
                        }
                    )
                )
                with pytest.raises(websockets.exceptions.ConnectionClosed) as close_exc:
                    await bad_ws.recv()
                assert close_exc.value.rcvd.code == 4401

            # Connect legitimate Host WS and run background host handler task
            mint_mode = {"mode": "approval_required"}
            host_seen_plaintext: list[bytes] = []

            async with websockets.connect(f"ws://127.0.0.1:{port}/v1/tunnel/host", max_size=None) as host_ws:
                challenge = json.loads(await host_ws.recv())
                assert challenge["type"] == "hello_challenge"
                hello_sig = cp.sign_host_hello(host_priv, device_id=host_dev_id, nonce=challenge["nonce"])
                await host_ws.send(
                    json.dumps(
                        {
                            "type": "hello_auth",
                            "device_id": host_dev_id,
                            "access_token": tok_a,
                            "signature": hello_sig,
                        }
                    )
                )
                hello_ok = json.loads(await host_ws.recv())
                assert hello_ok["type"] == "hello_ok"

                # Device now shows online=True
                devices = (await http.get("/v1/devices", headers={"Authorization": f"Bearer {tok_a}"})).json()["devices"]
                assert devices[0]["online"] is True

                session_ciphers: dict[bytes, cp.TunnelCipher] = {}

                async def host_loop():
                    try:
                        async for raw in host_ws:
                            if isinstance(raw, str):
                                msg = json.loads(raw)
                                if msg.get("type") == "mint_request":
                                    claims = cp.verify_mint_assertion(
                                        msg["assertion"],
                                        jwks,
                                        public_url,
                                        host_dev_id,
                                        "owner-a",
                                    )
                                    if mint_mode["mode"] == "approval_required":
                                        vcode = cp.compute_verification_code(host_dev_id, claims["client_jkt"])
                                        await host_ws.send(
                                            json.dumps(
                                                {
                                                    "type": "mint_response",
                                                    "req_id": msg["req_id"],
                                                    "status": "approval_required",
                                                    "approval_id": "appr-1",
                                                    "verification_code": vcode,
                                                    "expires_at": int(time.time()) + 300,
                                                }
                                            )
                                        )
                                    elif mint_mode["mode"] == "approval_denied":
                                        await host_ws.send(
                                            json.dumps(
                                                {
                                                    "type": "mint_response",
                                                    "req_id": msg["req_id"],
                                                    "status": "approval_denied",
                                                }
                                            )
                                        )
                                    else:
                                        env = cp.encrypt_mint_credential(
                                            {
                                                "credential": "e2ee-one-time-cred-789",
                                                "environment_id": "env-host-1",
                                                "expires_at": int(time.time()) + 120,
                                                "host_label": "Studio Desktop",
                                            },
                                            claims["client_enc_pub"],
                                            host_device_id=host_dev_id,
                                            client_jkt=claims["client_jkt"],
                                            aad_jti=claims["jti"],
                                        )
                                        host_sig = cp.sign_host_mint_response(
                                            host_priv,
                                            host_device_id=host_dev_id,
                                            client_jkt=claims["client_jkt"],
                                            aad_jti=claims["jti"],
                                            host_ephemeral_pub=env["host_ephemeral_pub"],
                                            nonce=env["nonce"],
                                            ciphertext=env["ciphertext"],
                                        )
                                        await host_ws.send(
                                            json.dumps(
                                                {
                                                    "type": "mint_response",
                                                    "req_id": msg["req_id"],
                                                    "status": "minted",
                                                    **env,
                                                    "host_signature": host_sig,
                                                }
                                            )
                                        )
                                elif msg.get("type") == "session_close":
                                    session_ciphers.pop(bytes.fromhex(msg["session_id"]), None)
                            else:
                                sess_uuid, payload = cp.unpack_session_frame(raw)
                                if sess_uuid not in session_ciphers:
                                    hs_reply, cipher, _ = cp.host_complete_handshake(
                                        payload,
                                        host_device_id=host_dev_id,
                                        host_identity_priv=host_priv,
                                    )
                                    session_ciphers[sess_uuid] = cipher
                                    await host_ws.send(cp.pack_session_frame(sess_uuid, hs_reply.encode()))
                                else:
                                    cipher = session_ciphers[sess_uuid]
                                    pt = cipher.decrypt(payload)
                                    host_seen_plaintext.append(pt)
                                    stream_id, opcode, body = cp.decode_inner_frame(pt)
                                    assert opcode == cp.OP_PING
                                    pong = cp.encode_inner_frame(stream_id, cp.OP_PONG, b"echo:" + body)
                                    await host_ws.send(cp.pack_session_frame(sess_uuid, cipher.encrypt(pong)))
                    except websockets.exceptions.ConnectionClosed:
                        pass

                host_task = asyncio.create_task(host_loop())
                try:
                    # 1) Mint roundtrip -> 202 approval_required
                    p1 = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=tok_a)
                    r_pending = await http.post(
                        f"/v1/devices/{host_dev_id}/mint",
                        headers={"Authorization": f"Bearer {tok_a}", "DPoP": p1},
                        json={
                            "client_device_id": "laptop-1",
                            "client_label": "Laptop",
                            "client_enc_pub": client_enc_pub_b64,
                            "client_mint_proof": cp.sign_client_mint_proof(
                                dpop_priv,
                                host_device_id=host_dev_id,
                                client_enc_pub=client_enc_pub_b64,
                                client_label="Laptop",
                            ),
                        },
                    )
                    assert r_pending.status_code == 202
                    expected_vcode = cp.compute_verification_code(
                        host_dev_id, cp.compute_dpop_jkt(cp.dpop_public_jwk(dpop_priv))
                    )
                    assert r_pending.json()["verification_code"] == expected_vcode

                    # 2) Mint roundtrip -> 403 approval_denied
                    mint_mode["mode"] = "approval_denied"
                    p_denied = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=tok_a)
                    r_denied = await http.post(
                        f"/v1/devices/{host_dev_id}/mint",
                        headers={"Authorization": f"Bearer {tok_a}", "DPoP": p_denied},
                        json={
                            "client_device_id": "laptop-1",
                            "client_label": "Laptop",
                            "client_enc_pub": client_enc_pub_b64,
                            "client_mint_proof": cp.sign_client_mint_proof(
                                dpop_priv,
                                host_device_id=host_dev_id,
                                client_enc_pub=client_enc_pub_b64,
                                client_label="Laptop",
                            ),
                        },
                    )
                    assert r_denied.status_code == 403
                    assert r_denied.json()["status"] == "approval_denied"

                    # 3) Mint roundtrip -> 200 minted + host signature check + E2EE decryption
                    mint_mode["mode"] = "minted"
                    p2 = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=tok_a)
                    r_minted = await http.post(
                        f"/v1/devices/{host_dev_id}/mint",
                        headers={"Authorization": f"Bearer {tok_a}", "DPoP": p2},
                        json={
                            "client_device_id": "laptop-1",
                            "client_label": "Laptop",
                            "client_enc_pub": client_enc_pub_b64,
                            "client_mint_proof": cp.sign_client_mint_proof(
                                dpop_priv,
                                host_device_id=host_dev_id,
                                client_enc_pub=client_enc_pub_b64,
                                client_label="Laptop",
                            ),
                        },
                    )
                    assert r_minted.status_code == 200
                    minted_body = r_minted.json()
                    assert minted_body["status"] == "minted"
                    assert cp.verify_host_mint_response(
                        host_pub_b64,
                        minted_body["host_signature"],
                        host_device_id=host_dev_id,
                        client_jkt=cp.compute_dpop_jkt(cp.dpop_public_jwk(dpop_priv)),
                        aad_jti=minted_body["aad_jti"],
                        host_ephemeral_pub=minted_body["host_ephemeral_pub"],
                        nonce=minted_body["nonce"],
                        ciphertext=minted_body["ciphertext"],
                    )
                    decrypted = cp.decrypt_mint_credential(
                        minted_body,
                        client_enc_priv,
                        host_device_id=host_dev_id,
                        client_jkt=cp.compute_dpop_jkt(cp.dpop_public_jwk(dpop_priv)),
                        aad_jti=minted_body["aad_jti"],
                    )
                    assert decrypted["credential"] == "e2ee-one-time-cred-789"

                    # 3) Cross-owner cannot open Client WS tunnel
                    tunnel_ws_url = f"ws://127.0.0.1:{port}/v1/tunnel/client/{host_dev_id}"
                    cross_dpop = cp.create_dpop_proof(dpop_priv, "GET", tunnel_ws_url, access_token=tok_b)
                    with pytest.raises(Exception):
                        async with websockets.connect(
                            tunnel_ws_url,
                            additional_headers={"Authorization": f"Bearer {tok_b}", "DPoP": cross_dpop},
                        ) as bad_client:
                            await bad_client.recv()

                    # 4) Full blind E2EE binary switching Client <-> Relay <-> Host
                    client_dpop = cp.create_dpop_proof(dpop_priv, "GET", tunnel_ws_url, access_token=tok_a)
                    async with websockets.connect(
                        tunnel_ws_url,
                        additional_headers={"Authorization": f"Bearer {tok_a}", "DPoP": client_dpop},
                        max_size=None,
                    ) as client_ws:
                        c_eph_priv, c_hs = cp.client_start_handshake(cp.compute_dpop_jkt(cp.dpop_public_jwk(dpop_priv)))
                        await client_ws.send(c_hs.encode())
                        h_hs_raw = await client_ws.recv()
                        assert isinstance(h_hs_raw, bytes)
                        client_cipher = cp.client_finish_handshake(
                            h_hs_raw,
                            client_eph_priv=c_eph_priv,
                            client_hs=c_hs,
                            host_device_id=host_dev_id,
                            host_public_key_ed25519=host_pub_b64,
                        )
                        ping_ct = client_cipher.encrypt(cp.encode_inner_frame(7, cp.OP_PING, b"secret-e2ee-msg"))
                        await client_ws.send(ping_ct)
                        pong_ct = await client_ws.recv()
                        assert isinstance(pong_ct, bytes)
                        stream_id, opcode, body = cp.decode_inner_frame(client_cipher.decrypt(pong_ct))
                        assert (stream_id, opcode, body) == (7, cp.OP_PONG, b"echo:secret-e2ee-msg")

                    # 5) Oversize binary frame (> MAX_FRAME_BYTES) rejected immediately with close 1009
                    oversize_dpop = cp.create_dpop_proof(dpop_priv, "GET", tunnel_ws_url, access_token=tok_a)
                    async with websockets.connect(
                        tunnel_ws_url,
                        additional_headers={"Authorization": f"Bearer {tok_a}", "DPoP": oversize_dpop},
                        max_size=None,
                    ) as oversize_ws:
                        await oversize_ws.send(b"\x00" * (cp.MAX_FRAME_BYTES + 1))
                        with pytest.raises(websockets.exceptions.ConnectionClosed) as closed_over:
                            await oversize_ws.recv()
                        assert closed_over.value.rcvd.code == 1009

                    # 6) Deleting device tears down active Client WS AND Host WS immediately!
                    teardown_dpop = cp.create_dpop_proof(dpop_priv, "GET", tunnel_ws_url, access_token=tok_a)
                    async with websockets.connect(
                        tunnel_ws_url,
                        additional_headers={"Authorization": f"Bearer {tok_a}", "DPoP": teardown_dpop},
                    ) as live_client_ws:
                        del_resp = await http.delete(
                            f"/v1/devices/{host_dev_id}",
                            headers={"Authorization": f"Bearer {tok_a}"},
                        )
                        assert del_resp.status_code == 200
                        with pytest.raises(websockets.exceptions.ConnectionClosed) as closed_del:
                            await asyncio.wait_for(live_client_ws.recv(), timeout=3.0)
                        assert closed_del.value.rcvd.code == 1001
                finally:
                    host_task.cancel()
                    try:
                        await host_task
                    except asyncio.CancelledError:
                        pass

    with _LiveRelayServer(app, port):
        asyncio.run(scenario())


def test_host_disconnect_tears_down_active_client_ws(tmp_path):
    port = _free_ephemeral_port()
    public_url = f"http://127.0.0.1:{port}"
    cfg = RelayConfig(
        public_url=public_url,
        auth_mode="shared_secret",
        data_dir=tmp_path / "disconnect-relay",
        shared_secret="disconnect-secret-88",
        bind_host="127.0.0.1",
        bind_port=port,
    )
    app = create_relay_app(cfg)

    async def scenario():
        async with httpx.AsyncClient(base_url=public_url, timeout=10.0) as http:
            tok = (
                await http.post("/v1/auth/shared-secret", json={"secret": "disconnect-secret-88"})
            ).json()["access_token"]
            host_priv, host_pub = cp.generate_ed25519_keypair()
            host_pub_b64 = cp.ed25519_public_key_to_b64(host_pub)
            host_dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
            sig, ts, nonce = cp.sign_device_registration(
                host_priv,
                device_id=host_dev_id,
                owner_user_id="local-owner",
                name="Transient Host",
                platform="darwin",
            )
            assert (
                await http.post(
                    "/v1/devices/register",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={
                        "device_id": host_dev_id,
                        "public_key_ed25519": host_pub_b64,
                        "name": "Transient Host",
                        "platform": "darwin",
                        "protocol_version": cp.PROTOCOL_VERSION,
                        "timestamp": ts,
                        "nonce": nonce,
                        "signature": sig,
                    },
                )
            ).status_code == 200

            dpop_priv, _ = cp.generate_dpop_keypair()
            tunnel_ws_url = f"ws://127.0.0.1:{port}/v1/tunnel/client/{host_dev_id}"
            client_dpop = cp.create_dpop_proof(dpop_priv, "GET", tunnel_ws_url, access_token=tok)

            host_ws = await websockets.connect(f"ws://127.0.0.1:{port}/v1/tunnel/host")
            challenge = json.loads(await host_ws.recv())
            await host_ws.send(
                json.dumps(
                    {
                        "type": "hello_auth",
                        "device_id": host_dev_id,
                        "access_token": tok,
                        "signature": cp.sign_host_hello(host_priv, device_id=host_dev_id, nonce=challenge["nonce"]),
                    }
                )
            )
            assert json.loads(await host_ws.recv())["type"] == "hello_ok"

            async with websockets.connect(
                tunnel_ws_url,
                additional_headers={"Authorization": f"Bearer {tok}", "DPoP": client_dpop},
            ) as client_ws:
                opened = json.loads(await host_ws.recv())
                assert opened["type"] == "session_open"
                # Drop Host WS abruptly -> Client WS must close immediately with 1001!
                await host_ws.close()
                with pytest.raises(websockets.exceptions.ConnectionClosed) as closed_exc:
                    await asyncio.wait_for(client_ws.recv(), timeout=3.0)
                assert closed_exc.value.rcvd.code == 1001

    with _LiveRelayServer(app, port):
        asyncio.run(scenario())


def test_rate_limits_key_rotation_and_max_concurrent_sessions(tmp_path):
    # 1) Previous key overlap in /.well-known/nabla-connect.json
    data_dir = tmp_path / "rot-relay"
    data_dir.mkdir(parents=True, exist_ok=True)
    prev_priv, prev_pub = cp.generate_ed25519_keypair()
    (data_dir / "relay_key_prev.pem").write_bytes(cp.ed25519_private_key_to_pem(prev_priv))
    (data_dir / "relay_key_prev.meta.json").write_text(
        json.dumps({"rotated_at": int(time.time())}),
        encoding="utf-8",
    )

    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="shared_secret",
        data_dir=data_dir,
        shared_secret="rate-limit-secret-55",
    )
    app = create_relay_app(cfg)
    with TestClient(app) as client:
        wk = client.get("/.well-known/nabla-connect.json").json()
        assert len(wk["keys"]) == 2
        prev_x = cp.ed25519_public_key_to_b64(prev_pub)
        assert any(k["x"] == prev_x for k in wk["keys"])

        # Mint rate limit: MAX 10/min per (owner, host_device_id)
        tok = client.post("/v1/auth/shared-secret", json={"secret": "rate-limit-secret-55"}).json()["access_token"]
        r_reg, _, _, dev_id = _register_host(client, tok, "local-owner", name="RateHost")
        assert r_reg.status_code == 200

        dpop_priv, _ = cp.generate_dpop_keypair()
        _, enc_pub = cp.generate_x25519_keypair()
        enc_b64 = cp.x25519_public_key_to_b64(enc_pub)
        mint_url = f"http://testserver/v1/devices/{dev_id}/mint"

        for _ in range(cp.MINT_RATE_LIMIT_PER_MIN):
            proof = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=tok)
            resp = client.post(
                f"/v1/devices/{dev_id}/mint",
                headers={"Authorization": f"Bearer {tok}", "DPoP": proof},
                json={
                    "client_device_id": "c1",
                    "client_label": "L",
                    "client_enc_pub": enc_b64,
                    "client_mint_proof": cp.sign_client_mint_proof(
                        dpop_priv, host_device_id=dev_id, client_enc_pub=enc_b64, client_label="L"
                    ),
                },
            )
            assert resp.status_code == 503  # host offline, passed rate limit

        proof_over = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=tok)
        resp_429 = client.post(
            f"/v1/devices/{dev_id}/mint",
            headers={"Authorization": f"Bearer {tok}", "DPoP": proof_over},
            json={
                "client_device_id": "c1",
                "client_label": "L",
                "client_enc_pub": enc_b64,
                "client_mint_proof": cp.sign_client_mint_proof(
                    dpop_priv, host_device_id=dev_id, client_enc_pub=enc_b64, client_label="L"
                ),
            },
        )
        assert resp_429.status_code == 429

    # 2) Auth start rate limit (20/min per IP)
    sb_cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="supabase",
        data_dir=tmp_path / "sb-rl",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="sb_publishable_rl_test",
    )
    with TestClient(create_relay_app(sb_cfg)) as client:
        for _ in range(cp.AUTH_START_RATE_LIMIT_PER_MIN):
            r = client.post(
                "/v1/auth/start",
                json={"code_challenge": "a" * 43, "code_challenge_method": "S256", "device_name": "X"},
            )
            assert r.status_code == 200
        r_over = client.post(
            "/v1/auth/start",
            json={"code_challenge": "a" * 43, "code_challenge_method": "S256", "device_name": "X"},
        )
        assert r_over.status_code == 429

    # 3) MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST = 16 enforced on live WS
    port = _free_ephemeral_port()
    public_url = f"http://127.0.0.1:{port}"
    live_cfg = RelayConfig(
        public_url=public_url,
        auth_mode="shared_secret",
        data_dir=tmp_path / "cap-relay",
        shared_secret="cap-secret-66",
        bind_host="127.0.0.1",
        bind_port=port,
    )
    live_app = create_relay_app(live_cfg)

    async def session_cap_scenario():
        async with httpx.AsyncClient(base_url=public_url, timeout=10.0) as http:
            tok = (await http.post("/v1/auth/shared-secret", json={"secret": "cap-secret-66"})).json()["access_token"]
            host_priv, host_pub = cp.generate_ed25519_keypair()
            host_dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
            sig, ts, nonce = cp.sign_device_registration(
                host_priv,
                device_id=host_dev_id,
                owner_user_id="local-owner",
                name="CapHost",
                platform="linux",
            )
            assert (
                await http.post(
                    "/v1/devices/register",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={
                        "device_id": host_dev_id,
                        "public_key_ed25519": cp.ed25519_public_key_to_b64(host_pub),
                        "name": "CapHost",
                        "platform": "linux",
                        "protocol_version": cp.PROTOCOL_VERSION,
                        "timestamp": ts,
                        "nonce": nonce,
                        "signature": sig,
                    },
                )
            ).status_code == 200

            dpop_priv, _ = cp.generate_dpop_keypair()
            tunnel_url = f"ws://127.0.0.1:{port}/v1/tunnel/client/{host_dev_id}"

            async with websockets.connect(f"ws://127.0.0.1:{port}/v1/tunnel/host") as host_ws:
                ch = json.loads(await host_ws.recv())
                await host_ws.send(
                    json.dumps(
                        {
                            "type": "hello_auth",
                            "device_id": host_dev_id,
                            "access_token": tok,
                            "signature": cp.sign_host_hello(host_priv, device_id=host_dev_id, nonce=ch["nonce"]),
                        }
                    )
                )
                assert json.loads(await host_ws.recv())["type"] == "hello_ok"

                opened_clients = []
                try:
                    for _ in range(cp.MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST):
                        proof = cp.create_dpop_proof(dpop_priv, "GET", tunnel_url, access_token=tok)
                        ws = await websockets.connect(
                            tunnel_url,
                            additional_headers={"Authorization": f"Bearer {tok}", "DPoP": proof},
                        )
                        opened_clients.append(ws)
                        msg = json.loads(await host_ws.recv())
                        assert msg["type"] == "session_open"

                    # 17th concurrent session MUST be rejected with 4429!
                    proof_17 = cp.create_dpop_proof(dpop_priv, "GET", tunnel_url, access_token=tok)
                    async with websockets.connect(
                        tunnel_url,
                        additional_headers={"Authorization": f"Bearer {tok}", "DPoP": proof_17},
                    ) as ws_17:
                        with pytest.raises(websockets.exceptions.ConnectionClosed) as exc_17:
                            await asyncio.wait_for(ws_17.recv(), timeout=3.0)
                        assert exc_17.value.rcvd.code == 4429
                finally:
                    for ws in opened_clients:
                        await ws.close()

    with _LiveRelayServer(live_app, port):
        asyncio.run(session_cap_scenario())


def test_prev_key_7day_expiry_rate_limiter_no_eviction_and_audit_pruning(tmp_path):
    from backend.connect_relay.auth import PREV_KEY_ROTATION_TTL_S, RelayKeyring, SlidingWindowRateLimiter
    from backend.connect_relay.store import RelayStore

    # 1. Previous rotation key expires strictly after 7 days (Codex P2-4)
    key_dir = tmp_path / "exp-keys"
    key_dir.mkdir(parents=True)
    prev_priv, _ = cp.generate_ed25519_keypair()
    prev_path = key_dir / "relay_key_prev.pem"
    prev_path.write_bytes(cp.ed25519_private_key_to_pem(prev_priv))
    now = int(time.time())
    (key_dir / "relay_key_prev.meta.json").write_text(
        json.dumps({"rotated_at": now - PREV_KEY_ROTATION_TTL_S - 10}),
        encoding="utf-8",
    )
    kr = RelayKeyring(key_dir / "relay_key.pem", prev_path)
    assert len(kr.jwks_document("https://connect.nablanous.com")["keys"]) == 1
    assert len(kr.all_public_keys()) == 1

    # 2. SlidingWindowRateLimiter NEVER evicts active throttled keys when full (Sec P2-1)
    limiter = SlidingWindowRateLimiter(max_keys=2)
    assert limiter.allow("attacker", limit=1, now=100.0) is True
    assert limiter.allow("attacker", limit=1, now=101.0) is False
    assert limiter.allow("filler", limit=1, now=102.0) is True
    # Table is full of active keys -> new key refused (returns False), 'attacker' NOT evicted!
    assert limiter.allow("flooder", limit=1, now=103.0) is False
    assert limiter.allow("attacker", limit=1, now=104.0) is False

    # 3. Audit events pruning bounds retention & max rows (Sec P2-1)
    store = RelayStore(tmp_path / "audit.sqlite")
    try:
        for i in range(10):
            store.record_audit("ev", detail={"i": i}, now=1000 + i)
        deleted = store.prune_audit_events(now=1000 + 31 * 86400, retention_s=30 * 86400, max_rows=50000)
        assert deleted == 10
        assert store.list_audit_events() == []
        for i in range(15):
            store.record_audit("ev2", detail={"i": i}, now=2000 + i)
        deleted_cap = store.prune_audit_events(now=2020, retention_s=30 * 86400, max_rows=5)
        assert deleted_cap == 10
        assert len(store.list_audit_events(limit=100)) == 5
    finally:
        store.close()

    # 4. /v1/auth/poll and /v1/auth/refresh rate limits enforced (Sec P2-1)
    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="shared_secret",
        data_dir=tmp_path / "rl-poll-refresh",
        shared_secret="rl-secret-99",
    )
    app = create_relay_app(cfg)
    with TestClient(app) as client:
        for _ in range(cp.AUTH_REFRESH_RATE_LIMIT_PER_MIN):
            r = client.post("/v1/auth/refresh", json={"refresh_token": "bad"})
            assert r.status_code == 401
        assert client.post("/v1/auth/refresh", json={"refresh_token": "bad"}).status_code == 429


# ── v2 Audit Remediation Regression Tests (P2-1, P2-3, P2-4, P3-1, P3-5) ─────


def test_v2_p2_3_prev_key_metadata_fails_closed_and_clamps_7day_ceiling(tmp_path):
    from backend.connect_relay.auth import PREVIOUS_KEY_MAX_AGE_S, RelayKeyring

    prev_priv, prev_pub = cp.generate_ed25519_keypair()
    now = int(time.time())

    def load_with_meta(name: str, meta_content: str | None) -> RelayKeyring:
        d = tmp_path / name
        d.mkdir(parents=True, exist_ok=True)
        prev_path = d / "relay_key_prev.pem"
        prev_path.write_bytes(cp.ed25519_private_key_to_pem(prev_priv))
        if meta_content is not None:
            (d / "relay_key_prev.meta.json").write_text(meta_content, encoding="utf-8")
        return RelayKeyring(d / "relay_key.pem", prev_path)

    # 1. Missing .meta.json -> fails closed (prev key NOT loaded)
    assert len(load_with_meta("missing-meta", None).all_public_keys()) == 1
    # 2. Corrupt JSON -> fails closed
    assert len(load_with_meta("corrupt-meta", "{not-json").all_public_keys()) == 1
    # 3. Non-dict JSON -> fails closed
    assert len(load_with_meta("list-meta", "[1, 2]").all_public_keys()) == 1
    # 4. Bool rotated_at -> fails closed
    assert len(load_with_meta("bool-meta", json.dumps({"rotated_at": True})).all_public_keys()) == 1
    # 5. Non-finite Infinity / NaN rotated_at or expires_at -> fails closed
    assert len(load_with_meta("inf-meta", '{"rotated_at": Infinity}').all_public_keys()) == 1
    assert len(load_with_meta("nan-meta", '{"rotated_at": NaN}').all_public_keys()) == 1
    assert len(load_with_meta("inf-exp", f'{{"rotated_at": {now}, "expires_at": Infinity}}').all_public_keys()) == 1
    # 6. Future rotated_at (> now + CLOCK_SKEW_S) -> fails closed
    assert len(load_with_meta("future-rot", json.dumps({"rotated_at": now + 600})).all_public_keys()) == 1
    # 7. Far-future expires_at with rotated_at > 7d ago MUST be clamped to rotated_at + 7d and rejected!
    old_rot = now - PREVIOUS_KEY_MAX_AGE_S - 60
    assert len(
        load_with_meta("unbounded-exp", json.dumps({"rotated_at": old_rot, "expires_at": now + 999_999_999})).all_public_keys()
    ) == 1
    # 8. Valid recent rotated_at with huge expires_at IS loaded but clamped to rotated_at + 7d
    kr_clamped = load_with_meta("clamped-exp", json.dumps({"rotated_at": now - 10, "expires_at": now + 999_999_999}))
    assert len(kr_clamped.all_public_keys()) == 2
    assert len(kr_clamped.previous_public_keys) == 1
    _, clamped_exp = next(iter(kr_clamped.previous_public_keys.values()))
    assert clamped_exp <= (now - 10) + PREVIOUS_KEY_MAX_AGE_S

    # 9. Huge JSON integer (10**400 -> float OverflowError) drops ONLY the previous key and loads current key cleanly (Codex P2-3)
    huge_int = 10**400
    kr_huge_rot = load_with_meta("huge-rot", f'{{"rotated_at": {huge_int}}}')
    assert len(kr_huge_rot.all_public_keys()) == 1
    assert kr_huge_rot.previous_public_keys == {}
    kr_huge_exp = load_with_meta("huge-exp", f'{{"rotated_at": {now - 10}, "expires_at": {huge_int}}}')
    assert len(kr_huge_exp.all_public_keys()) == 1
    assert kr_huge_exp.previous_public_keys == {}


def test_v2_p2_4_oidc_uses_single_use_auth_go_and_requires_cookie_plus_state(tmp_path):
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "oidc-go-1"
    jwks_doc = {"keys": [_rsa_public_jwk(rsa_priv, kid)]}
    now = int(time.time())
    id_tok = jwt.encode(
        {
            "iss": "https://idp.example.org",
            "aud": "nabla-connect-client",
            "sub": "oidc-user-42",
            "email": "oidc@example.org",
            "email_verified": True,
            "iat": now,
            "exp": now + 3600,
        },
        rsa_priv,
        algorithm="RS256",
        headers={"kid": kid, "alg": "RS256"},
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/jwks.json":
            return httpx.Response(200, json=jwks_doc)
        if request.url.path == "/oauth/token":
            return httpx.Response(
                200,
                json={"access_token": id_tok, "refresh_token": "oidc-ref-1", "expires_in": 3600},
            )
        return httpx.Response(404)

    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="oidc",
        data_dir=tmp_path / "oidc-go-relay",
        oidc_issuer="https://idp.example.org",
        oidc_client_id="nabla-connect-client",
        oidc_audience="nabla-connect-client",
        oidc_authorize_url="https://idp.example.org/oauth/authorize",
        oidc_token_url="https://idp.example.org/oauth/token",
    )
    app = create_relay_app(cfg, http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        verifier = "w" * 64
        challenge = cp.b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        started = client.post(
            "/v1/auth/start",
            json={"code_challenge": challenge, "code_challenge_method": "S256", "device_name": "Desk"},
        )
        assert started.status_code == 200
        start_doc = started.json()
        parsed_go = urlsplit(start_doc["authorize_url"])
        assert parsed_go.path == "/v1/auth/go"
        go_token = parse_qs(parsed_go.query)["s"][0]

        # The button on /v1/auth/go issues 303 to IdP with state AND sets signed HttpOnly SameSite=Lax cookie
        go_resp = _continue_sign_in(client, go_token)
        assert go_resp.status_code == 303
        loc = urlsplit(go_resp.headers["location"])
        loc_qs = parse_qs(loc.query)
        assert loc.netloc == "idp.example.org" and loc.path == "/oauth/authorize"
        assert loc_qs["client_id"] == ["nabla-connect-client"]
        assert loc_qs["code_challenge"] == [challenge]
        state_val = loc_qs["state"][0]
        cookie_val = go_resp.cookies["nabla_connect_oauth"]
        assert "httponly" in go_resp.headers.get("set-cookie", "").lower()

        # One-time go token cannot be replayed
        assert client.get("/v1/auth/go", params={"s": go_token}, follow_redirects=False).status_code == 400
        assert client.post("/v1/auth/go", params={"s": go_token}, follow_redirects=False).status_code == 400

        # Callback without cookie MUST fail even with valid query state!
        client.cookies.clear()
        assert client.get("/v1/auth/callback", params={"state": state_val, "code": "c1"}).status_code == 400

        # Callback with valid cookie but missing query state MUST fail!
        client.cookies.set("nabla_connect_oauth", cookie_val)
        assert client.get("/v1/auth/callback", params={"code": "c1"}).status_code == 400

        # Callback with valid cookie but mismatched query state MUST fail!
        client.cookies.set("nabla_connect_oauth", cookie_val)
        assert client.get("/v1/auth/callback", params={"state": "wrong-state", "code": "c1"}).status_code == 400

        # Callback with valid cookie and non-ASCII query state MUST return 400 (never 500 TypeError) (Codex P3-1)!
        client.cookies.set("nabla_connect_oauth", cookie_val)
        assert client.get("/v1/auth/callback", params={"state": "한글-state-🔥", "code": "c1"}).status_code == 400

        # Non-ASCII oauth cookie MUST return False cleanly (never UnicodeEncodeError/TypeError)!
        assert app.state.relay.auth.keyring.verify_oauth_cookie("한글.9999999999.sig") is None
        assert app.state.relay.auth.keyring.verify_oauth_cookie(f"{state_val}.9999999999.한글") is None
        ok_bad_cookie, _ = app.state.relay.auth.handle_oauth_callback(
            state=state_val, code="c1", error=None, oauth_cookie="한글.9999999999.sig"
        )
        assert ok_bad_cookie is False

        # Callback with BOTH valid cookie AND matching query state succeeds!
        client.cookies.set("nabla_connect_oauth", cookie_val)
        ok_cb = client.get("/v1/auth/callback", params={"state": state_val, "code": "oidc-code-1"})
        assert ok_cb.status_code == 200

        polled = client.post(
            "/v1/auth/poll",
            json={
                "login_id": start_doc["login_id"],
                "poll_token": start_doc["poll_token"],
                "code_verifier": verifier,
            },
        )
        assert polled.status_code == 200
        assert polled.json()["account"]["user_id"] == "oidc-user-42"


def test_v2_p3_1_entitlement_cache_never_outlives_row_expires_at(tmp_path):
    from datetime import datetime, timedelta, timezone

    ec_priv, _ = cp.generate_dpop_keypair()
    kid = "sb-ent-exp-1"
    supabase_url = "https://ent-exp.supabase.co"
    pub_key = "sb_publishable_ent_exp_key"
    exp_iso = (datetime.now(timezone.utc) + timedelta(seconds=1.1)).isoformat()
    state = {"rows": [{"tier": "pro", "expires_at": exp_iso}], "calls": 0}

    def make_tok() -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": f"{supabase_url}/auth/v1",
                "aud": "authenticated",
                "sub": "11111111-aaaa-bbbb-cccc-111111111111",
                "email": "exp@example.com",
                "email_verified": True,
                "iat": now,
                "exp": now + 3600,
            },
            ec_priv,
            algorithm="ES256",
            headers={"kid": kid, "alg": "ES256"},
        )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/.well-known/jwks.json":
            return httpx.Response(200, json={"keys": [_ec_public_jwk(ec_priv, kid)]})
        if request.url.path == "/rest/v1/entitlements":
            state["calls"] += 1
            return httpx.Response(200, json=state["rows"])
        return httpx.Response(404)

    cfg = RelayConfig(
        public_url="http://testserver",
        auth_mode="supabase",
        data_dir=tmp_path / "sb-ent-exp",
        supabase_url=supabase_url,
        supabase_publishable_key=pub_key,
        require_entitlement=True,
    )
    app = create_relay_app(cfg, http_transport=httpx.MockTransport(handler))
    tok = make_tok()
    with TestClient(app) as client:
        # Allowed right before expiry, served from cache on immediate second call
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
        assert client.get("/v1/devices", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
        assert state["calls"] == 1

        # After the row's expires_at passes (~1.2s), cache MUST NOT serve stale positive entitlement!
        time.sleep(1.3)
        r_after = client.get("/v1/devices", headers={"Authorization": f"Bearer {tok}"})
        assert r_after.status_code == 403
        assert r_after.json()["detail"] == "entitlement_required"


def test_v2_p2_1_client_ws_rate_limit_preauth_and_global_ws_cap_and_p3_5_label_check(tmp_path):
    from backend.connect_relay.broker import RelayBroker, SessionLimitError

    # 1. RelayBroker enforces global active WS cap across Host + Client connections
    async def check_broker_cap():
        broker = RelayBroker(max_global_active_ws=3)

        class _FakeWs:
            async def close(self, code: int = 1000, reason: str = "") -> None:
                pass

            async def send_json(self, _data: Any) -> None:
                pass

        await broker.register_host(device_id="dev_h1", owner_user_id="owner-1", websocket=_FakeWs())  # 1/3
        await broker.register_host(device_id="dev_h2", owner_user_id="owner-1", websocket=_FakeWs())  # 2/3
        await broker.open_client_session(
            host_device_id="dev_h1", owner_user_id="owner-1", client_jkt="jkt-1", websocket=_FakeWs()
        )  # 3/3
        # 4th active WS (either new Host OR Client) MUST raise SessionLimitError!
        with pytest.raises(SessionLimitError):
            await broker.register_host(device_id="dev_h3", owner_user_id="owner-1", websocket=_FakeWs())
        with pytest.raises(SessionLimitError):
            await broker.open_client_session(
                host_device_id="dev_h2", owner_user_id="owner-1", client_jkt="jkt-2", websocket=_FakeWs()
            )

    asyncio.run(check_broker_cap())

    # 2. Live Relay enforces /v1/tunnel/client/{device_id} IP rate limit BEFORE auth + P3-5 client_label mismatch
    port = _free_ephemeral_port()
    public_url = f"http://127.0.0.1:{port}"
    cfg = RelayConfig(
        public_url=public_url,
        auth_mode="shared_secret",
        data_dir=tmp_path / "ws-cap-relay",
        shared_secret="ws-cap-secret-99",
        bind_host="127.0.0.1",
        bind_port=port,
    )
    app = create_relay_app(cfg)

    async def live_checks():
        async with httpx.AsyncClient(base_url=public_url, timeout=10.0) as http:
            tok = (await http.post("/v1/auth/shared-secret", json={"secret": "ws-cap-secret-99"})).json()["access_token"]
            host_priv, host_pub = cp.generate_ed25519_keypair()
            dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
            sig, ts, nonce = cp.sign_device_registration(
                host_priv, device_id=dev_id, owner_user_id="local-owner", name="H", platform="linux"
            )
            assert (
                await http.post(
                    "/v1/devices/register",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={
                        "device_id": dev_id,
                        "public_key_ed25519": cp.ed25519_public_key_to_b64(host_pub),
                        "name": "H",
                        "platform": "linux",
                        "protocol_version": cp.PROTOCOL_VERSION,
                        "timestamp": ts,
                        "nonce": nonce,
                        "signature": sig,
                    },
                )
            ).status_code == 200

            # P3-5: Mismatched client_label between mint body and signed client_mint_proof MUST be rejected!
            dpop_priv, _ = cp.generate_dpop_keypair()
            _, enc_pub = cp.generate_x25519_keypair()
            enc_b64 = cp.x25519_public_key_to_b64(enc_pub)
            mint_url = f"{public_url}/v1/devices/{dev_id}/mint"
            dpop_proof = cp.create_dpop_proof(dpop_priv, "POST", mint_url, access_token=tok)
            mismatched_proof = cp.sign_client_mint_proof(
                dpop_priv, host_device_id=dev_id, client_enc_pub=enc_b64, client_label="Real Laptop"
            )
            r_bad_label = await http.post(
                f"/v1/devices/{dev_id}/mint",
                headers={"Authorization": f"Bearer {tok}", "DPoP": dpop_proof},
                json={
                    "client_device_id": "c1",
                    "client_label": "Spoofed Admin Box",
                    "client_enc_pub": enc_b64,
                    "client_mint_proof": mismatched_proof,
                },
            )
            assert r_bad_label.status_code == 400
            assert r_bad_label.json()["detail"] == "client_mint_proof_mismatch"

        # Unauthenticated flood to /v1/tunnel/client/{device_id} rejects pre-accept (HTTP 403)
        # AND stops invoking verify_bearer_token once CLIENT_WS_RATE_LIMIT_PER_MIN is hit!
        ws_url = f"ws://127.0.0.1:{port}/v1/tunnel/client/dev_nonexistent"
        rt = app.state.relay
        orig_verify = rt.auth.verify_bearer_token
        verify_calls = 0

        async def counting_verify(token: str, *, check_entitlement: bool = True):
            nonlocal verify_calls
            verify_calls += 1
            return await orig_verify(token, check_entitlement=check_entitlement)

        rt.auth.verify_bearer_token = counting_verify  # type: ignore[method-assign]
        try:
            for _ in range(cp.CLIENT_WS_RATE_LIMIT_PER_MIN + 3):
                with pytest.raises(websockets.exceptions.InvalidStatus) as exc_s:
                    async with websockets.connect(
                        ws_url,
                        additional_headers={"Authorization": "Bearer fake-unauth-token"},
                        proxy=None,
                    ):
                        pass
                assert exc_s.value.response.status_code == 403
            # Only the first CLIENT_WS_RATE_LIMIT_PER_MIN attempts reached token verification;
            # the excess attempts were dropped by the IP rate limiter BEFORE auth!
            assert verify_calls == cp.CLIENT_WS_RATE_LIMIT_PER_MIN
        finally:
            rt.auth.verify_bearer_token = orig_verify  # type: ignore[method-assign]

    with _LiveRelayServer(app, port):
        asyncio.run(live_checks())


def test_codex_p2_1_broker_slot_cleanup_on_post_register_failure(tmp_path):
    """Failure in Host touch_device_seen/hello_ok or Client record_audit MUST release broker active_ws_count to 0."""
    port = _free_ephemeral_port()
    public_url = f"http://127.0.0.1:{port}"
    cfg = RelayConfig(
        public_url=public_url,
        auth_mode="shared_secret",
        data_dir=tmp_path / "p2-1-cleanup",
        shared_secret="cleanup-secret-77",
        bind_host="127.0.0.1",
        bind_port=port,
    )
    app = create_relay_app(cfg)

    async def scenario():
        async with httpx.AsyncClient(base_url=public_url, timeout=10.0) as http:
            tok = (await http.post("/v1/auth/shared-secret", json={"secret": "cleanup-secret-77"})).json()["access_token"]
            host_priv, host_pub = cp.generate_ed25519_keypair()
            dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
            sig, ts, nonce = cp.sign_device_registration(
                host_priv, device_id=dev_id, owner_user_id="local-owner", name="CleanupHost", platform="linux"
            )
            assert (
                await http.post(
                    "/v1/devices/register",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={
                        "device_id": dev_id,
                        "public_key_ed25519": cp.ed25519_public_key_to_b64(host_pub),
                        "name": "CleanupHost",
                        "platform": "linux",
                        "protocol_version": cp.PROTOCOL_VERSION,
                        "timestamp": ts,
                        "nonce": nonce,
                        "signature": sig,
                    },
                )
            ).status_code == 200

        rt = app.state.relay
        orig_touch = rt.store.touch_device_seen
        orig_audit = rt.store.record_audit

        # 1. Host touch_device_seen raises right after register_host -> broker.active_ws_count MUST return to 0!
        def boom_touch(_device_id: str, **_kwargs):
            raise RuntimeError("simulated sqlite busy in touch_device_seen")

        rt.store.touch_device_seen = boom_touch  # type: ignore[method-assign]
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}/v1/tunnel/host", proxy=None) as ws:
                ch = json.loads(await ws.recv())
                await ws.send(
                    json.dumps(
                        {
                            "type": "hello_auth",
                            "device_id": dev_id,
                            "access_token": tok,
                            "signature": cp.sign_host_hello(host_priv, device_id=dev_id, nonce=ch["nonce"]),
                        }
                    )
                )
                with pytest.raises(websockets.exceptions.ConnectionClosed):
                    await asyncio.wait_for(ws.recv(), timeout=3.0)
        finally:
            rt.store.touch_device_seen = orig_touch  # type: ignore[method-assign]

        for _ in range(40):
            if rt.broker.active_ws_count == 0:
                break
            await asyncio.sleep(0.02)
        assert rt.broker.active_ws_count == 0
        assert rt.broker.is_online(dev_id) is False

        # 2. Host hello_ok send fails (client disconnects immediately after sending hello_auth) -> active_ws_count == 0!
        orig_register = rt.broker.register_host

        async def register_with_failing_greeting(**kwargs):
            conn = await orig_register(**kwargs)

            async def boom_greet(_payload):
                raise RuntimeError("simulated hello_ok send error")

            conn.greet = boom_greet  # type: ignore[method-assign]
            return conn

        rt.broker.register_host = register_with_failing_greeting  # type: ignore[method-assign]
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}/v1/tunnel/host", proxy=None) as ws:
                ch = json.loads(await ws.recv())
                await ws.send(
                    json.dumps(
                        {
                            "type": "hello_auth",
                            "device_id": dev_id,
                            "access_token": tok,
                            "signature": cp.sign_host_hello(host_priv, device_id=dev_id, nonce=ch["nonce"]),
                        }
                    )
                )
                with pytest.raises(websockets.exceptions.ConnectionClosed):
                    await asyncio.wait_for(ws.recv(), timeout=3.0)
        finally:
            rt.broker.register_host = orig_register  # type: ignore[method-assign]

        for _ in range(40):
            if rt.broker.active_ws_count == 0:
                break
            await asyncio.sleep(0.02)
        assert rt.broker.active_ws_count == 0

        # 3. Client record_audit raises right after open_client_session -> client slot released, only Host remains (1 -> 0)!
        async with websockets.connect(f"ws://127.0.0.1:{port}/v1/tunnel/host", proxy=None) as host_ws:
            ch = json.loads(await host_ws.recv())
            await host_ws.send(
                json.dumps(
                    {
                        "type": "hello_auth",
                        "device_id": dev_id,
                        "access_token": tok,
                        "signature": cp.sign_host_hello(host_priv, device_id=dev_id, nonce=ch["nonce"]),
                    }
                )
            )
            assert json.loads(await host_ws.recv())["type"] == "hello_ok"
            assert rt.broker.active_ws_count == 1

            def boom_audit(*_args, **_kwargs):
                raise RuntimeError("simulated record_audit failure")

            rt.store.record_audit = boom_audit  # type: ignore[method-assign]
            try:
                dpop_priv, _ = cp.generate_dpop_keypair()
                client_ws_url = f"ws://127.0.0.1:{port}/v1/tunnel/client/{dev_id}"
                dpop = cp.create_dpop_proof(dpop_priv, "GET", client_ws_url, access_token=tok)
                async with websockets.connect(
                    client_ws_url,
                    additional_headers={"Authorization": f"Bearer {tok}", "DPoP": dpop},
                    proxy=None,
                ) as client_ws:
                    with pytest.raises(websockets.exceptions.ConnectionClosed):
                        await asyncio.wait_for(client_ws.recv(), timeout=3.0)
            finally:
                rt.store.record_audit = orig_audit  # type: ignore[method-assign]

            for _ in range(40):
                if rt.broker.active_ws_count == 1:
                    break
                await asyncio.sleep(0.02)
            assert rt.broker.active_ws_count == 1  # Only the Host remains; Client slot was freed!

        for _ in range(40):
            if rt.broker.active_ws_count == 0:
                break
            await asyncio.sleep(0.02)
        assert rt.broker.active_ws_count == 0

    with _LiveRelayServer(app, port):
        asyncio.run(scenario())


def test_sec_v4_p3_2_relay_registration_rejects_loopback_direct_endpoints(tmp_path):
    """Remote Relay POST /v1/devices/register MUST reject loopback direct_endpoints (Sec v4 P3-2)."""
    cfg = RelayConfig(
        public_url="https://relay.example.test",
        auth_mode="shared_secret",
        data_dir=tmp_path / "p3-2-loopback-reg",
        shared_secret="loopback-reg-secret-99",
    )
    app = create_relay_app(cfg)
    with TestClient(app) as client:
        tok = client.post("/v1/auth/shared-secret", json={"secret": "loopback-reg-secret-99"}).json()["access_token"]
        host_priv, host_pub = cp.generate_ed25519_keypair()
        dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
        pub_b64 = cp.ed25519_public_key_to_b64(host_pub)

        for lb_ep in (
            "http://127.0.0.1:43773",
            "http://[::1]:43773",
            "https://127.0.0.1:8443",
            "https://[::1]:8443",
        ):
            sig, ts, nonce = cp.sign_device_registration(
                host_priv,
                device_id=dev_id,
                owner_user_id="local-owner",
                name="LoopbackHost",
                platform="windows",
                direct_endpoints=[lb_ep],
            )
            resp = client.post(
                "/v1/devices/register",
                headers={"Authorization": f"Bearer {tok}"},
                json={
                    "device_id": dev_id,
                    "public_key_ed25519": pub_b64,
                    "name": "LoopbackHost",
                    "platform": "windows",
                    "direct_endpoints": [lb_ep],
                    "protocol_version": cp.PROTOCOL_VERSION,
                    "timestamp": ts,
                    "nonce": nonce,
                    "signature": sig,
                },
            )
            assert resp.status_code == 400, (lb_ep, resp.status_code, resp.text)
            assert resp.json()["detail"] == "invalid_direct_endpoint:loopback_not_allowed", (lb_ep, resp.text)

        # Valid non-loopback HTTPS Direct endpoint still registers cleanly!
        good_ep = "https://host-box.tail1234.ts.net:8443"
        sig_ok, ts_ok, nonce_ok = cp.sign_device_registration(
            host_priv,
            device_id=dev_id,
            owner_user_id="local-owner",
            name="LoopbackHost",
            platform="windows",
            direct_endpoints=[good_ep],
        )
        resp_ok = client.post(
            "/v1/devices/register",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "device_id": dev_id,
                "public_key_ed25519": pub_b64,
                "name": "LoopbackHost",
                "platform": "windows",
                "direct_endpoints": [good_ep],
                "protocol_version": cp.PROTOCOL_VERSION,
                "timestamp": ts_ok,
                "nonce": nonce_ok,
                "signature": sig_ok,
            },
        )
        assert resp_ok.status_code == 200, resp_ok.text
        assert resp_ok.json()["direct_endpoints"] == [good_ep]


def test_codex_v4_p2_1_broker_registration_cancellation_rollback():
    """Cancelling register_host() during old-host close or open_client_session() during notify MUST roll back slots."""
    from backend.connect_relay.broker import RelayBroker

    class _FakeWs:
        def __init__(self, *, block_close: asyncio.Event | None = None, block_send: asyncio.Event | None = None) -> None:
            self.block_close = block_close
            self.block_send = block_send
            self.close_entered = asyncio.Event()
            self.close_completed = asyncio.Event()
            self.send_entered = asyncio.Event()
            self.sent_json: list[dict[str, Any]] = []

        async def close(self, code: int = 1000, reason: str = "") -> None:
            self.close_entered.set()
            if self.block_close is not None:
                await self.block_close.wait()
            self.close_completed.set()

        async def send_json(self, payload: dict[str, Any]) -> None:
            self.sent_json.append(payload)
            self.send_entered.set()
            if self.block_send is not None and payload.get("type") == "session_open":
                await self.block_send.wait()

        async def send_bytes(self, data: bytes) -> None:
            pass

    async def scenario():
        broker = RelayBroker(max_global_active_ws=16)
        dev_id = "dev_aaaaaaaaaaaaaaaaaaaaaaaaaa"

        # 1. Cancel register_host() while awaiting old_conn.close() -> MUST roll back newly inserted host
        #    AND finish closing evicted old_ws + any stale client sessions in the background!
        hold_close = asyncio.Event()
        old_ws = _FakeWs(block_close=hold_close)
        await broker.register_host(device_id=dev_id, owner_user_id="owner-1", websocket=old_ws)  # type: ignore[arg-type]
        stale_client_ws = _FakeWs()
        await broker.open_client_session(
            host_device_id=dev_id,
            owner_user_id="owner-1",
            client_jkt="jkt-stale-client",
            websocket=stale_client_ws,  # type: ignore[arg-type]
        )
        assert broker.active_ws_count == 2
        assert broker.is_online(dev_id) is True

        new_ws = _FakeWs()
        reg_task = asyncio.create_task(
            broker.register_host(device_id=dev_id, owner_user_id="owner-1", websocket=new_ws)  # type: ignore[arg-type]
        )
        await asyncio.wait_for(old_ws.close_entered.wait(), timeout=3.0)
        reg_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reg_task
        assert broker.active_ws_count == 0
        assert broker.is_online(dev_id) is False
        assert broker._hosts == {}
        assert broker._pending_mints == {}
        assert stale_client_ws.close_completed.is_set()
        # Releasing hold_close lets the background cleanup finish closing the evicted old_ws!
        hold_close.set()
        await asyncio.wait_for(old_ws.close_completed.wait(), timeout=3.0)

        # 2. Cancel open_client_session() while awaiting conn.send_json() -> MUST roll back client session slot
        #    AND notify the Host with session_close so the Host releases its per-session slot!
        hold_send = asyncio.Event()
        host_ws = _FakeWs(block_send=hold_send)
        host_conn = await broker.register_host(device_id=dev_id, owner_user_id="owner-1", websocket=host_ws)  # type: ignore[arg-type]
        assert broker.active_ws_count == 1

        client_ws = _FakeWs()
        open_task = asyncio.create_task(
            broker.open_client_session(
                host_device_id=dev_id,
                owner_user_id="owner-1",
                client_jkt="jkt-cancel-test",
                websocket=client_ws,  # type: ignore[arg-type]
            )
        )
        await asyncio.wait_for(host_ws.send_entered.wait(), timeout=3.0)
        open_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await open_task
        # Client slot MUST be rolled back; only Host remains!
        assert broker.active_ws_count == 1
        assert host_conn.sessions == {}
        # Background cleanup MUST send session_close to Host for the cancelled session_open!
        opened_msgs = [m for m in host_ws.sent_json if m.get("type") == "session_open"]
        assert len(opened_msgs) == 1
        cancelled_sid = opened_msgs[0]["session_id"]
        deadline = time.monotonic() + 3.0
        while not any(m.get("type") == "session_close" and m.get("session_id") == cancelled_sid for m in host_ws.sent_json):
            assert time.monotonic() < deadline
            await asyncio.sleep(0.01)
        assert any(
            m.get("type") == "session_close"
            and m.get("session_id") == cancelled_sid
            and m.get("reason") == "open_cancelled"
            for m in host_ws.sent_json
        )

        await broker.unregister_host(dev_id, host_conn)
        assert broker.active_ws_count == 0
        assert broker._hosts == {}

        # 3. Codex v6 P2: Real Starlette WebSocket close MUST complete on BOTH evicted old Host and
        #    stale Client even when register_host() is cancelled while ASGI websocket.close is paused!
        from starlette.websockets import WebSocket as StarletteWebSocket

        async def _make_accepted_starlette_ws(
            *,
            block_close_gate: asyncio.Event | None = None,
        ) -> tuple[StarletteWebSocket, asyncio.Event, list[dict[str, Any]]]:
            close_started = asyncio.Event()
            sent_events: list[dict[str, Any]] = []
            incoming = [{"type": "websocket.connect"}]

            async def receive() -> dict[str, Any]:
                if incoming:
                    return incoming.pop(0)
                await asyncio.sleep(10.0)
                return {"type": "websocket.disconnect", "code": 1000}

            async def send(event: dict[str, Any]) -> None:
                if event.get("type") == "websocket.close":
                    close_started.set()
                    if block_close_gate is not None:
                        await block_close_gate.wait()
                sent_events.append(event)

            scope = {
                "type": "websocket",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "scheme": "ws",
                "path": "/v1/ws",
                "raw_path": b"/v1/ws",
                "query_string": b"",
                "headers": [],
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", 8000),
                "subprotocols": [],
            }
            ws = StarletteWebSocket(scope, receive=receive, send=send)
            await ws.accept()
            return ws, close_started, sent_events

        # 3a. Cancel during stale Client's Starlette WebSocket close -> BOTH stale Client and old Host complete close!
        client_close_gate = asyncio.Event()
        host_close_gate = asyncio.Event()
        real_old_host_ws, old_host_close_started, old_host_events = await _make_accepted_starlette_ws(
            block_close_gate=host_close_gate,
        )
        real_stale_client_ws, stale_client_close_started, stale_client_events = await _make_accepted_starlette_ws(
            block_close_gate=client_close_gate,
        )
        real_new_host_ws, _, _ = await _make_accepted_starlette_ws()

        await broker.register_host(device_id=dev_id, owner_user_id="owner-1", websocket=real_old_host_ws)
        await broker.open_client_session(
            host_device_id=dev_id,
            owner_user_id="owner-1",
            client_jkt="jkt-real-starlette",
            websocket=real_stale_client_ws,
        )
        assert broker.active_ws_count == 2

        reg_real_task = asyncio.create_task(
            broker.register_host(device_id=dev_id, owner_user_id="owner-1", websocket=real_new_host_ws)
        )
        # Wait until Starlette has transitioned stale_client to DISCONNECTED and paused in ASGI send(close)!
        await asyncio.wait_for(stale_client_close_started.wait(), timeout=3.0)
        reg_real_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reg_real_task
        assert broker.active_ws_count == 0

        # Release both close gates -> shielded close tasks MUST complete 1 websocket.close on BOTH sockets!
        client_close_gate.set()
        host_close_gate.set()
        await asyncio.wait_for(old_host_close_started.wait(), timeout=3.0)
        deadline = time.monotonic() + 3.0
        while (
            not any(ev.get("type") == "websocket.close" for ev in stale_client_events)
            or not any(ev.get("type") == "websocket.close" for ev in old_host_events)
        ) and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert len([ev for ev in stale_client_events if ev.get("type") == "websocket.close"]) == 1
        assert len([ev for ev in old_host_events if ev.get("type") == "websocket.close"]) == 1

    asyncio.run(scenario())
