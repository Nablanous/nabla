"""Unit & full in-process 3-component E2E tests for Nabla Connect Host/Client (Unit C3)."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import sqlite3
import threading
import time
from contextlib import aclosing, asynccontextmanager, closing
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import uvicorn
import websockets
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse

import _free_ports
from backend import chat_engine_supervisor as sup, connect_client, connect_protocol as cp
from backend.connect_client import (
    FORBIDDEN_PORTS,
    HostTunnelRunner,
    TUNNEL_HEADER,
    ConnectError,
    ConnectManager,
    LocalDeviceProxy,
    LocalEngineBridge,
    VerifiedEngineTarget,
    _classify_direct_transport,
)
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig
from backend.connect_store import ConnectStore

pytestmark = pytest.mark.no_api_auth


def _free_port() -> int:
    """For a server of these tests: the port stays taken until `_LiveUvicorn` listens on it."""
    return _free_ports.keep(FORBIDDEN_PORTS)


def _port_to_bind() -> int:
    """For what binds the port itself, as LocalDeviceProxy does."""
    port = _free_port()
    _free_ports.kept(port)[0].close()
    return port


class _LiveUvicorn:
    """Runs an ASGI app on a dedicated 127.0.0.1 ephemeral port in a background thread."""

    def __init__(self, app: Any, port: int) -> None:
        self.port = port
        self._config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(self._config)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread = threading.Thread(target=self._server.run, args=(_free_ports.kept(port),), daemon=True)

    @property
    def http_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 10.0
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("test uvicorn server failed to start")
            time.sleep(0.002)

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5.0)

    def __enter__(self) -> _LiveUvicorn:
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()


def _build_mock_engine_app(
    *,
    environment_id: str,
    expected_tunnel_secret: str,
    label: str = "Mock Host Engine",
    signing_priv: Any = None,
) -> tuple[FastAPI, dict[str, Any]]:
    """Build a lightweight mock local Host Engine supporting HTTP, WS, descriptor, and Connect routes."""
    state: dict[str, Any] = {
        "http_requests": [],
        "ws_headers": [],
        "ws_messages": [],
        "revoked_clients": [],
        "peer_links": {},
        "credential_counter": 0,
        "direct_hits": 0,
        "tunnel_hits": 0,
    }
    app = FastAPI()

    @app.get("/api/environment/descriptor")
    async def descriptor(request: Request, challenge: str | None = None):
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        if TUNNEL_HEADER.lower() in hdrs:
            state["tunnel_hits"] += 1
        else:
            state["direct_hits"] += 1
        state["http_requests"].append({"method": "GET", "path": str(request.url.path), "headers": hdrs})
        out: dict[str, Any] = {"environmentId": environment_id, "label": label}
        if signing_priv is not None and challenge:
            out["directProof"] = {
                "challenge": challenge,
                "signature": cp.sign_direct_probe_proof(
                    signing_priv,
                    environment_id=environment_id,
                    challenge=challenge,
                ),
            }
        return out

    @app.get("/api/echo")
    async def echo_get(request: Request, q: str = ""):
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        if TUNNEL_HEADER.lower() in hdrs:
            state["tunnel_hits"] += 1
        else:
            state["direct_hits"] += 1
        state["http_requests"].append({"method": "GET", "path": "/api/echo", "query": q, "headers": hdrs})
        return {
            "method": "GET",
            "q": q,
            "tunnel_header_valid": hdrs.get(TUNNEL_HEADER.lower()) == expected_tunnel_secret,
            "received_headers": hdrs,
        }

    @app.post("/api/echo")
    async def echo_post(request: Request):
        body = await request.body()
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        if TUNNEL_HEADER.lower() in hdrs:
            state["tunnel_hits"] += 1
        else:
            state["direct_hits"] += 1
        state["http_requests"].append({"method": "POST", "path": "/api/echo", "body": body.decode("utf-8", "replace"), "headers": hdrs})
        return JSONResponse(
            {
                "method": "POST",
                "body": json.loads(body.decode("utf-8")) if body else None,
                "tunnel_header_valid": hdrs.get(TUNNEL_HEADER.lower()) == expected_tunnel_secret,
                "received_headers": hdrs,
            }
        )

    @app.websocket("/ws")
    async def ws_echo(websocket: WebSocket):
        hdrs = {k.lower(): v for k, v in websocket.headers.items()}
        state["ws_headers"].append(hdrs)
        await websocket.accept()
        try:
            while True:
                event = await websocket.receive()
                if event["type"] == "websocket.disconnect":
                    break
                if event.get("text") is not None:
                    state["ws_messages"].append(("text", event["text"]))
                    await websocket.send_text(f"echo:{event['text']}")
                elif event.get("bytes") is not None:
                    state["ws_messages"].append(("bytes", event["bytes"]))
                    await websocket.send_bytes(b"bin:" + event["bytes"])
        except WebSocketDisconnect:
            pass

    return app, state


# ── 1. ConnectStore Unit Tests ────────────────────────────────────────────────


def test_078_database_opens_without_reading_the_keyring(tmp_path, monkeypatch):
    """0.7.8의 열 이름과 순서로 만든 두 표를 연다. 생성할 때나 두 번째 기동 때는 로그인을 찾지 않는다."""
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(tmp_path / "connect.sqlite")) as db:
        db.executescript("""
            CREATE TABLE saved_remote_devices (
                device_id TEXT PRIMARY KEY, name TEXT NOT NULL, public_key_ed25519 TEXT, engine_signing_public_key TEXT,
                engine_environment_id TEXT NOT NULL, relay_url TEXT, direct_endpoints_json TEXT NOT NULL DEFAULT '[]',
                local_proxy_port INTEGER NOT NULL, peer_linked INTEGER NOT NULL DEFAULT 0,
                auto_connect INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL, last_connected_at INTEGER
            );
            CREATE TABLE approved_clients (
                client_jkt TEXT PRIMARY KEY, client_device_id TEXT NOT NULL, client_label TEXT NOT NULL,
                client_jwk_json TEXT NOT NULL DEFAULT '', engine_client_id TEXT, approved_at INTEGER NOT NULL, last_used_at INTEGER NOT NULL
            );
            INSERT INTO saved_remote_devices VALUES ('dev_desk', 'Desk', NULL, NULL, 'env', 'https://relay.example.test', '[]', 45678, 0, 1, 1, 1);
            INSERT INTO approved_clients VALUES ('jkt', 'dev_laptop', 'Laptop', '{}', NULL, 1, 1);
        """)

    def unexpected(*_args):
        pytest.fail("Unexpected sign-in lookup")

    monkeypatch.setattr(ConnectStore, "load_auth", unexpected)
    with closing(ConnectStore(tmp_path)) as store:
        store.update_settings({"relay_url": "https://relay.example.test"})
        assert store.get_saved_device("dev_desk")["owner_user_id"] is None
        assert store.get_approved_client("jkt")["owner_user_id"] is None
    with closing(ConnectStore(tmp_path)) as store:
        saved = store.get_saved_device("dev_desk")
        assert saved["owner_user_id"] is None and not store.can_auto_connect("dev_desk", saved, "first")
        assert store.get_approved_client("jkt")["owner_user_id"] is None


def test_connect_store_defaults_keys_jti_and_keyring_off(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    monkeypatch.setattr("backend.connect_store.socket.gethostname", lambda: "Studio-Mac.local")
    store = ConnectStore(tmp_path / "connect")
    try:
        settings = store.get_settings()
        assert settings["host_enabled"] is False
        assert settings["require_device_approval"] is True  # P0 invariant
        assert settings["direct_mode"] == "off"
        assert settings["prefer_direct"] is True
        assert settings["relay_url"].startswith("https://")
        assert settings["device_name"] == "Studio-Mac"      # macOS 가 붙이는 꼬리표는 이름이 아니다

        # Persistent Ed25519 and ES256 DPoP keys survive reload
        priv1, pub1, dev_id1 = store.get_or_create_device_key()
        dpop1, jwk1, jkt1 = store.get_or_create_dpop_key()
        assert dev_id1.startswith("dev_") and len(dev_id1) == 30
        assert len(jkt1) >= 40
        assert (tmp_path / "connect" / "device_key.json").is_file()
        assert (tmp_path / "connect" / "client_dpop_key.json").is_file()

        # Auth falls back to auth.json when NABLA_CONNECT_KEYRING=off
        store.save_auth(
            "https://relay.example.test",
            {
                "access_token": "tok_secret_123",
                "refresh_token": "ref_secret_456",
                "expires_at": int(time.time()) + 3600,
                "account": {"user_id": "usr-1", "email": "u@example.test", "tier": "pro"},
                "auth_mode": "shared_secret",
            },
        )
        assert (tmp_path / "connect" / "auth.json").is_file()
        loaded = store.load_auth("https://relay.example.test")
        assert loaded is not None and loaded["access_token"] == "tok_secret_123"

        # Atomic JTI replay check
        now = int(time.time())
        assert store.check_and_record_jti("jti-once", now + 60, now=now) is True
        assert store.check_and_record_jti("jti-once", now + 60, now=now) is False
        # Expired JTI can be reused after expiry
        assert store.check_and_record_jti("jti-once", now + 120, now=now + 61) is True

        # Settings validation
        updated = store.update_settings({"host_enabled": True, "direct_mode": "private", "device_name": "Studio Box"})
        assert updated["host_enabled"] is True
        assert updated["direct_mode"] == "private"
        assert updated["device_name"] == "Studio Box"
        with pytest.raises(ValueError):
            store.update_settings({"direct_mode": "public"})
        with pytest.raises(ValueError):
            store.update_settings({"unknown_field": 1})
    finally:
        store.close()

    # Reopen store and verify identity keys & settings persist
    store2 = ConnectStore(tmp_path / "connect")
    try:
        _, pub2, dev_id2 = store2.get_or_create_device_key()
        _, _, jkt2 = store2.get_or_create_dpop_key()
        assert (pub2, dev_id2, jkt2) == (pub1, dev_id1, jkt1)
        assert store2.get_settings()["device_name"] == "Studio Box"
    finally:
        store2.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("origin,ack,error", [
    ("http://127.0.0.1:8787", {}, "invalid_https_issuer"),
    ("https://relay.example", {"engine_mcp": "https://other.example"}, "issuer_mismatch"),
    ("https://relay.example", {}, "relay_unsupported"),
])
async def test_engine_mcp_bad_issuer_preserves_device_tunnel(monkeypatch, origin, ack, error):
    from unittest.mock import AsyncMock, Mock
    from backend import connect_client

    monkeypatch.setenv("NABLA_CONNECT_ENGINE_MCP", "1")
    store = Mock()
    priv, pub = cp.generate_ed25519_keypair()
    device = cp.derive_device_id(cp.ed25519_public_key_bytes(pub))
    store.get_or_create_device_key.return_value = priv, pub, device
    runner = HostTunnelRunner(store, Mock())
    ws = AsyncMock()
    ws.recv.side_effect = [json.dumps({"type": "hello_challenge", "nonce": cp.b64url_encode(os.urandom(32))}),
                           json.dumps({"type": "hello_ok", **ack})]
    context = AsyncMock()
    context.__aenter__.return_value = ws
    monkeypatch.setattr(connect_client, "_WsConnectNoRedirects", lambda *a, **kw: context)
    await runner._connect_and_serve(origin, {"account": {"user_id": "owner"}})
    assert runner.connected and runner.engine_mcp_url is None and runner.engine_mcp_error == error
    assert json.loads(ws.send.await_args.args[0])["type"] == "hello_auth"


@pytest.mark.asyncio
async def test_engine_mcp_uses_only_verified_loopback_and_fixed_operations(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from backend import connect_client

    issuer = cp.engine_mcp_issuer("https://relay.example", "dev_" + "a" * 26)
    engine = Mock()
    target = VerifiedEngineTarget("http://127.0.0.1:49183", "a" * 64, 1234, None, "env", "one", "pid-tag")
    runner = HostTunnelRunner(Mock(), engine)
    runner._ensure_engine_connect_verified = AsyncMock(return_value=target)
    runner._assert_verified_target_current = Mock()
    runner._ws = AsyncMock()
    frames = []

    async def send(raw):
        frames.append(json.loads(raw))

    runner._ws.send.side_effect = send
    seen = []

    async def inspect(request):
        seen.append(request)
        return httpx.Response(200, stream=httpx.ByteStream(b"x" * (cp.ENGINE_MCP_CHUNK + 3)))

    def owned(timeout, **options):
        assert timeout == cp.ENGINE_MCP_HOST_TIMEOUT < cp.ENGINE_MCP_TIMEOUT < 30
        assert options == {"expected_pid": 1234, "expected_process_token": "pid-tag"}
        return httpx.AsyncClient(transport=httpx.MockTransport(inspect), follow_redirects=False)

    monkeypatch.setattr(connect_client, "_owned_async_http_client", owned)
    req_id = "a" * 24
    msg = {"type": "engine_mcp", "operation": "resource", "issuer": issuer, "owner": "owner",
           "req_id": req_id, "headers": {}, "body": ""}

    async def receive(payload):
        await runner._handle_control_json(payload, relay_url="https://relay.example", owner_user_id="owner")
        await asyncio.gather(*runner._bg_tasks)

    await receive(msg)
    runner._mcp_issuer = issuer
    await receive({**msg, "owner": "other"})
    await receive({**msg, "issuer": "https://other.example"})
    assert not seen and not frames
    for invalid in [
        {"operation": "https://other.example"},
        {"operation": "../api/auth/session"},
        {"operation": "rpc", "headers": {}},
        {"headers": {"host": "other.example"}},
        {"headers": {"x-nabla-connect-mcp-base": "https://other.example"}},
        {"headers": {cp.ENGINE_MCP_SOURCE_HEADER: "a" * 32}},
        {"operation": "approval", "headers": {cp.ENGINE_MCP_SOURCE_HEADER: "untrusted"}},
        {"operation": "approval", "headers": {"authorization": "Bearer invalid"}},
        {"headers": {"cookie": "forged"}},
        {"operation": "rpc", "headers": {"authorization": "Bearer invalid\r\nHost: other"}},
    ]:
        await receive({**msg, **invalid})
        assert frames.pop()["status"] == 502
        assert not seen
    await receive({**msg, "url": "https://other.example", "path": "/api/auth/session"})
    assert len(seen) == 1
    assert str(seen[0].url) == target.origin + "/.well-known/oauth-protected-resource/mcp"
    assert seen[0].headers["x-nabla-connect-mcp-base"] == issuer
    assert seen[0].headers[TUNNEL_HEADER] == target.tunnel_secret
    runner._assert_verified_target_current.assert_called_once_with(target)
    assert [len(cp.b64url_decode(item["chunk"])) for item in frames[:-1]] == [cp.ENGINE_MCP_CHUNK, 3]
    assert frames[-1]["status"] == 200
    await receive({**msg, "operation": "approval", "headers": {cp.ENGINE_MCP_SOURCE_HEADER: "a" * 32},
                   "body": cp.b64url_encode(b"{}")})
    assert len(seen) == 2 and seen[1].headers[cp.ENGINE_MCP_SOURCE_HEADER] == "a" * 32


def test_connect_clients_read_the_certificate_store_only_once(tmp_path, monkeypatch):
    """Every request that comes in over the tunnel builds one. Reading the store for each stopped the whole backend for a third of a second."""
    import ssl
    from backend.connect_client import _direct_tls_http_client, _owned_async_http_client, _owned_sync_http_client

    mgr = ConnectManager(connect_dir=tmp_path)
    builders = [
        lambda: _owned_async_http_client(5.0, expected_pid=1),
        lambda: _owned_sync_http_client(5.0, expected_pid=1),
        lambda: _direct_tls_http_client(5.0),
        mgr._relay_client,
    ]
    reads = []
    real = ssl.SSLContext.load_verify_locations
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", lambda *a, **kw: (reads.append(1), real(*a, **kw))[1])
    try:
        for build in builders:
            build()
        reads.clear()
        for build in builders:
            build()
        assert reads == []
    finally:
        mgr.close()


@pytest.mark.asyncio
async def test_a_host_that_connects_again_does_not_read_the_certificate_store_again(tmp_path, monkeypatch):
    import ssl
    from unittest.mock import AsyncMock

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    info = AsyncMock(return_value={"environmentId": "env", "connectProtocolVersion": 1})
    mgr = ConnectManager(connect_dir=tmp_path, engine=LocalEngineBridge(connect_info_fn=info))
    runner, url = mgr.host_runner, "https://relay.example"
    auth = {"account": {"user_id": "owner"}, "access_token": "token"}
    monkeypatch.setattr(mgr.store, "load_auth", lambda _: auth)
    for method in ("get", "post"):
        monkeypatch.setattr(httpx.AsyncClient, method, AsyncMock(return_value=httpx.Response(500)))
    reads = []
    real = ssl.SSLContext.load_verify_locations
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", lambda *a, **kw: (reads.append(1), real(*a, **kw))[1])
    try:
        for ask in (lambda: runner.register_now(url, auth), lambda: runner._get_relay_jwks(url), lambda: runner._fetch_engine_account_me(url, "pc")):
            for _ in range(2):
                reads.clear()
                with pytest.raises(ConnectError):
                    await ask()
            assert reads == []
    finally:
        await mgr.stop()
        mgr.close()


# ── 2. Full In-Process 3-Component E2E Test (Relay + Host + Client + Engine) ─


@pytest.mark.asyncio
async def test_host_presence_requires_a_recent_ack_on_this_socket(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from backend import connect_client

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    now = 100.0
    monkeypatch.setattr(connect_client, "time", SimpleNamespace(monotonic=lambda: now, time=time.time))
    info = AsyncMock(return_value={"environmentId": "env", "connectProtocolVersion": 1})
    mgr = ConnectManager(connect_dir=tmp_path, engine=LocalEngineBridge(connect_info_fn=info))
    runner = mgr.host_runner
    mgr.store.update_settings({"host_enabled": True})
    url = mgr.store.get_settings()["relay_url"]
    auth = {"account": {"user_id": "owner"}}
    try:
        assert (await mgr.get_status())["this_device"]["reason_code"] == "not_signed_in"
        monkeypatch.setattr(mgr.store, "load_auth", lambda _: auth)
        disconnected = (await mgr.get_status())["this_device"]
        assert disconnected["reason_code"] == "tunnel_disconnected"
        assert disconnected["relay_online"] is None and not disconnected["tunnel_connected"]
        info.side_effect = ConnectError(502, "engine_unreachable", "Engine unavailable")
        assert (await mgr.get_status())["this_device"]["reason_code"] == "engine_unreachable"
        info.side_effect = None

        ws = AsyncMock()
        ws.recv.side_effect = [
            json.dumps({"type": "hello_challenge", "nonce": cp.b64url_encode(os.urandom(32))}),
            json.dumps({"type": "hello_ok", "server_time": 10}),
        ]
        context = AsyncMock()
        context.__aenter__.return_value = ws
        monkeypatch.setattr(connect_client, "_WsConnectNoRedirects", lambda *a, **kw: context)

        async def messages():
            nonlocal now
            fresh = (await mgr.get_status())["this_device"]
            assert fresh["relay_online"] and fresh["relay_last_seen_at"] == 10
            now += 2 * runner._heartbeat_interval_s
            stale = (await mgr.get_status())["this_device"]
            assert stale["tunnel_connected"] and stale["relay_online"] is None
            assert stale["connection_state"] == "unknown" and stale["reason_code"] == "relay_status_stale"
            for code in ("engine_unreachable", "engine_connect_unsupported"):
                info.side_effect = ConnectError(502, code, "Engine unavailable")
                assert (await mgr.get_status())["this_device"]["reason_code"] == code
            info.side_effect = None
            yield json.dumps({"type": "heartbeat_ack", "ts": "11"})
            unstamped = (await mgr.get_status())["this_device"]
            assert unstamped["relay_online"] is True
            assert unstamped["relay_last_seen_at"] is None and unstamped["last_seen_at"] is None
            yield json.dumps({"type": "heartbeat_ack", "ts": 12})
            renewed = (await mgr.get_status())["this_device"]
            assert renewed["relay_online"] and renewed["connection_state"] == "reachable"
            assert renewed["relay_last_seen_at"] == renewed["last_seen_at"] == 12
            assert renewed["reason_code"] is None

        ws.__aiter__.side_effect = messages
        await runner._connect_and_serve(url, auth)
        assert runner.relay_presence() == (None, None)
    finally:
        await mgr.stop()
        mgr.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("late_reply", ["hello_ok", "heartbeat_ack"])
async def test_host_ignores_relay_reply_after_stop(tmp_path, monkeypatch, late_reply):
    from unittest.mock import AsyncMock, Mock
    from backend import connect_client

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    mgr = ConnectManager(connect_dir=tmp_path)
    runner = mgr.host_runner
    record = Mock(wraps=runner._record_relay_ack)
    monkeypatch.setattr(runner, "_record_relay_ack", record)
    ws, context = AsyncMock(), AsyncMock()
    context.__aenter__.return_value = ws
    monkeypatch.setattr(connect_client, "_WsConnectNoRedirects", lambda *a, **kw: context)

    async def recv():
        if not ws.send.called:
            return json.dumps({"type": "hello_challenge", "nonce": cp.b64url_encode(os.urandom(32))})
        if late_reply == "hello_ok":
            await runner.stop()
        return json.dumps({"type": "hello_ok", "server_time": 10})

    async def messages():
        assert late_reply == "heartbeat_ack" and runner.connected
        await runner.stop()
        yield json.dumps({"type": "heartbeat_ack", "ts": 12})

    ws.recv.side_effect = recv
    ws.__aiter__.side_effect = messages
    try:
        await runner._connect_and_serve("https://relay.example", {"account": {"user_id": "owner"}})
        assert record.call_count == (1 if late_reply == "heartbeat_ack" else 0)
        assert not runner.connected
        assert runner.relay_presence() == (None, None)
    finally:
        await mgr.stop()
        mgr.close()


class _HelloRelay:
    """The relay's end of a Host's link: it says hello, then `after(ws, number)` decides what happens to that link."""

    def __init__(self, after) -> None:
        self.after, self.came_at = after, []

    async def __call__(self, ws) -> None:
        self.came_at.append(time.monotonic())
        await ws.send(json.dumps({"type": "hello_challenge", "nonce": cp.b64url_encode(os.urandom(32))}))
        await ws.recv()
        await ws.send(json.dumps({"type": "hello_ok", "server_time": int(time.time())}))
        await self.after(ws, len(self.came_at))

    async def links(self, count: int) -> None:
        async with asyncio.timeout(8):
            while len(self.came_at) < count:
                await asyncio.sleep(0.01)


class _Clock:
    """The module's clock, which a test can put ahead: how busy this computer is does not decide how long a link was silent."""

    ahead = 0.0

    def monotonic(self) -> float:
        return time.monotonic() + self.ahead

    def __getattr__(self, name: str) -> Any:
        return getattr(time, name)


@asynccontextmanager
async def _signed_in_host(tmp_path, monkeypatch, relay: _HelloRelay):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    mgr = ConnectManager(connect_dir=tmp_path)
    runner = mgr.host_runner
    auth = {"account": {"user_id": "owner"}, "access_token": "token", "expires_at": int(time.time()) + 3600}
    monkeypatch.setattr(mgr.store, "load_auth", lambda _: auth)
    monkeypatch.setattr(runner, "register_now", AsyncMock())
    monkeypatch.setattr(runner, "_get_relay_jwks", AsyncMock())
    async with websockets.serve(relay, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        mgr.store.update_settings({"host_enabled": True, "relay_url": f"http://127.0.0.1:{port}"})
        try:
            yield mgr, runner
        finally:
            await mgr.stop()
            mgr.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [True, False])
async def test_host_waits_longer_only_while_its_links_do_not_hold(tmp_path, monkeypatch, held):
    from backend import connect_client as cc

    async def drop(ws, _number):
        ws.transport.abort()

    monkeypatch.setattr(cc, "_LINK_HELD_S", 0.0 if held else 3600.0, raising=False)
    monkeypatch.setattr(cc.random, "uniform", lambda low, high: 1.0)
    relay = _HelloRelay(drop)
    async with _signed_in_host(tmp_path, monkeypatch, relay) as (_, runner):
        runner._backoff_initial_s = 0.05
        await runner.start()
        await relay.links(6)
    waits = [after - before for before, after in zip(relay.came_at, relay.came_at[1:])]
    assert min(waits[-2:]) < 0.4 if held else waits[-1] > 0.7, waits


@pytest.mark.asyncio
@pytest.mark.parametrize("stuck", [False, True])
async def test_host_leaves_a_link_that_went_silent(tmp_path, monkeypatch, stuck):
    """A laptop that slept or changed networks holds a socket that looks open and leads nowhere."""
    from backend import connect_client as cc

    clock = _Clock()
    monkeypatch.setattr(cc, "time", clock)

    async def after(ws, number):
        async for raw in ws:
            if number > 1:
                await ws.send(json.dumps({"type": "heartbeat_ack", "ts": 1, "id": json.loads(raw)["id"]}))

    relay = _HelloRelay(after)
    async with _signed_in_host(tmp_path, monkeypatch, relay) as (_, runner):
        runner._heartbeat_interval_s = 0.05
        runner._backoff_initial_s = 0.01
        await runner.start()
        assert await runner.wait_connected(5)
        if stuck:  # a send that never gets through keeps the line for itself
            await runner._ws_send_lock.acquire()
        clock.ahead += 45
        await relay.links(2)
        if stuck:
            runner._ws_send_lock.release()
        assert await runner.wait_connected(5)
        for _ in range(3):  # the new link is answered, so it stays
            clock.ahead += 30
            async with asyncio.timeout(5):
                while clock.monotonic() - runner._heard_at > 20:
                    await asyncio.sleep(0.01)
        assert runner.connected and len(relay.came_at) == 2


@pytest.mark.asyncio
async def test_signing_in_again_does_not_wait_for_the_next_attempt(tmp_path, monkeypatch):
    async def stay(ws, _number):
        await ws.wait_closed()

    relay = _HelloRelay(stay)
    async with _signed_in_host(tmp_path, monkeypatch, relay) as (mgr, runner):
        runner._backoff_initial_s = 60.0
        runner.register_now.side_effect = [ConnectError(401, "relay_auth_failed", "rejected"), None]
        await mgr._sync_host_runner()
        async with asyncio.timeout(5):
            while not runner.register_now.await_count:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        await mgr._sync_host_runner()
        assert await runner.wait_connected(5)


@pytest.mark.asyncio
@pytest.mark.parametrize("answers", [True, False])
async def test_a_tunnel_that_hears_nothing_is_asked_whether_it_is_alive(monkeypatch, answers):
    from unittest.mock import AsyncMock, Mock
    from backend import connect_client as cc

    monkeypatch.setattr(cc, "_QUIET_LINK_S", 0.2, raising=False)
    monkeypatch.setattr(cc, "_LINK_ANSWER_S", 0.1, raising=False)
    tunnel = cc._ClientRelayTunnel(relay_url="http://127.0.0.1:1", host_device_id="host", host_public_key_ed25519="key",
                                   store=Mock(), get_access_token=AsyncMock())
    ws, pong, asked, left = AsyncMock(), asyncio.get_running_loop().create_future(), [], asyncio.Event()

    async def ping():
        asked.append(time.monotonic())
        await asyncio.sleep(0)
        return pong

    ws.ping, ws.transport = ping, Mock(abort=Mock(side_effect=left.set))
    tunnel._ws, tunnel._cipher = ws, Mock(needs_rekey=Mock(return_value=False), encrypt=lambda inner: inner)
    if answers:
        pong.set_result(0.01)

    began = tunnel._heard_at = time.monotonic()
    stream_id, queue = tunnel.allocate_stream()
    await tunnel.send_frame(b"request" if answers else b"u" * 25_000)  # half a second on a slow line
    async with asyncio.timeout(8):
        if answers:
            while len(asked) < 3:  # as long as somebody waits for an answer
                await asyncio.sleep(0.01)
            tunnel.release_stream(stream_id, queue)
            await tunnel._asking
        else:
            await left.wait()
    assert left.is_set() is not answers
    assert min(later - earlier for earlier, later in zip([began, *asked], asked)) > 0.15  # it was heard a moment ago
    if not answers:
        assert len(asked) == 1 and time.monotonic() - began > 0.55  # the question stands behind the upload


@pytest.mark.asyncio
async def test_a_page_full_of_requests_shares_one_attempt_to_connect(tmp_path, monkeypatch):
    """The Relay takes 30 connections a minute from one address. A page used them up while the other computer was away
    for a few seconds, and then nothing got through for the rest of the minute."""
    from unittest.mock import AsyncMock
    from backend import connect_client as cc

    monkeypatch.setattr(cc, "_RECONNECT_GAP_S", 0.3, raising=False)
    came_at, online = [], False

    async def connect(tunnel) -> None:
        came_at.append(time.monotonic())
        await asyncio.sleep(0.02)
        if not online:
            raise ConnectError(502, "tunnel_handshake_closed", "The other computer is away")
        tunnel._ws, tunnel._cipher = AsyncMock(), object()
        tunnel._reader_task = asyncio.create_task(asyncio.Event().wait())

    monkeypatch.setattr(cc._ClientRelayTunnel, "_connect_locked", connect)
    proxy = LocalDeviceProxy(device_id="dev_" + "a" * 26, name="Host", expected_environment_id="env", store=ConnectStore(tmp_path),
                             host_public_key_ed25519="key", relay_url="http://127.0.0.1:1", get_access_token=AsyncMock())

    async def page() -> list:
        async with asyncio.timeout(5):
            return await asyncio.gather(*(proxy.select_transport() for _ in range(40)), return_exceptions=True)

    try:
        assert {getattr(result, "code", result) for result in await page()} == {"tunnel_handshake_closed"}
        assert len(came_at) == 1
        online = True
        assert await page() == ["relay_e2ee"] * 40
        assert len(came_at) == 2 and came_at[1] - came_at[0] >= 0.3
    finally:
        await proxy.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("moment", ["between two attempts", "as an attempt begins", "before the request"])
async def test_a_proxy_that_stops_does_not_connect_afterwards(tmp_path, monkeypatch, moment):
    from unittest.mock import AsyncMock
    from backend import connect_client as cc

    monkeypatch.setattr(cc, "_RECONNECT_GAP_S", 1.0, raising=False)
    connect = AsyncMock(side_effect=ConnectError(502, "tunnel_handshake_closed", "The other computer is away"))
    monkeypatch.setattr(cc._ClientRelayTunnel, "_connect_locked", connect)
    proxy = LocalDeviceProxy(device_id="dev_" + "a" * 26, name="Host", expected_environment_id="env", store=ConnectStore(tmp_path),
                             host_public_key_ed25519="key", relay_url="http://127.0.0.1:1", get_access_token=AsyncMock())
    if moment == "between two attempts":
        with pytest.raises(ConnectError):
            await proxy.select_transport()
    before = connect.await_count
    async with asyncio.timeout(5):
        if moment == "before the request":
            await proxy.stop()
            waiting = asyncio.create_task(proxy._failover_to_relay())
        else:
            waiting = asyncio.create_task(proxy.select_transport())
            await asyncio.sleep(0.05 if moment == "between two attempts" else 0)
            await proxy.stop()
        with pytest.raises((ConnectError, ConnectionError)):
            await waiting
    assert connect.await_count == before


@pytest.mark.asyncio
async def test_host_heartbeat_continues_during_slow_revocation(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    mgr = ConnectManager(connect_dir=tmp_path)
    runner = mgr.host_runner
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_flush():
        started.set()
        await release.wait()
        return 0

    monkeypatch.setattr(mgr.store, "list_pending_revocations", lambda: [{"client_jkt": "pending"}])
    monkeypatch.setattr(runner, "flush_pending_revocations", AsyncMock(side_effect=slow_flush))
    ws = runner._ws = AsyncMock()
    runner._heartbeat_interval_s = 0.01
    sent = []

    async def send(frame):
        sent.append(json.loads(frame)["type"])
        if len(sent) == 2:
            runner._stop_event.set()

    ws.send.side_effect = send
    try:
        mgr._wake_revocation_flusher()
        await asyncio.wait_for(started.wait(), timeout=5)
        await asyncio.wait_for(runner._heartbeat_loop(ws), timeout=5)
        assert sent == ["heartbeat", "heartbeat"]
        runner.flush_pending_revocations.assert_awaited_once()
    finally:
        release.set()
        await mgr.stop()
        mgr.close()


@pytest.mark.asyncio
async def test_host_holds_back_only_the_session_the_relay_paused(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from backend import connect_client as cc

    mgr = ConnectManager(connect_dir=tmp_path)
    runner = mgr.host_runner
    target = Mock(port=1, tunnel_secret="secret", engine_pid=1, process_token="tag")
    monkeypatch.setattr(runner, "_ensure_engine_connect_verified", AsyncMock(return_value=target))
    monkeypatch.setattr(runner, "_assert_verified_target_current", Mock())
    answer = httpx.MockTransport(lambda _: httpx.Response(200, stream=httpx.ByteStream(b"answer")))
    monkeypatch.setattr(cc, "_owned_async_http_client", lambda *_, **__: httpx.AsyncClient(transport=answer))
    sent: dict[str, list[int]] = {"slow": [], "quick": []}

    async def send(sess, frame):
        sent[sess.client_jkt].append(cp.decode_inner_frame(frame)[1])

    monkeypatch.setattr(runner, "_send_session_encrypted", send)
    sessions = {name: cc._HostTunnelSession(session_uuid=os.urandom(16), client_jkt=name) for name in sent}
    runner._sessions.update({sess.session_uuid: sess for sess in sessions.values()})

    async def flow(paused):
        await runner._handle_control_json(
            {"type": "session_flow", "session_id": sessions["slow"].session_id, "paused": paused}, relay_url="", owner_user_id=""
        )

    try:
        await flow(True)
        tasks = {
            name: asyncio.create_task(runner._forward_http_stream(sess, 1, cc._HostHttpStream("GET", "/x", [])))
            for name, sess in sessions.items()
        }
        await asyncio.wait_for(tasks["quick"], 5)
        assert sent["quick"] == [cp.OP_HTTP_RES_HEAD, cp.OP_HTTP_RES_BODY, cp.OP_HTTP_RES_END]
        assert sent["slow"] in ([], [cp.OP_HTTP_RES_HEAD]) and not tasks["slow"].done()
        await flow(False)
        await asyncio.wait_for(tasks["slow"], 5)
        assert sent["slow"] == sent["quick"]
    finally:
        await mgr.stop()
        mgr.close()


@pytest.mark.asyncio
async def test_device_status_separates_proxy_presence_and_relay_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    reply = httpx.Response(200, json={"devices": []})
    mgr = ConnectManager(connect_dir=tmp_path, relay_http_transport=httpx.MockTransport(lambda _: reply))
    url = mgr.store.get_settings()["relay_url"]
    monkeypatch.setattr(mgr.store, "load_auth", lambda _: {"access_token": "test", "expires_at": time.time() + 900})
    proxy = LocalDeviceProxy(
        device_id="dev_saved", name="Desktop", expected_environment_id="env_saved",
        store=mgr.store, relay_url=url, host_public_key_ed25519=None,
    )
    try:
        await proxy.start()
        mgr._proxies[proxy.device_id] = proxy
        mgr.store.upsert_saved_device(
            device_id=proxy.device_id, name=proxy.name, engine_environment_id="env_saved",
            local_proxy_port=proxy.port, relay_url=url, now=123,
        )

        async def row():
            device, = (await mgr.list_devices())["devices"]
            assert device["connected"] is True
            assert device["environment_id"] == device["engine_environment_id"] == "env_saved"
            assert device["engine_authenticated"] is None
            assert device["connection_state"] != "ready"
            return device

        missing = await row()
        assert missing["online"] is False and missing["relay_online"] is None
        assert missing["proxy_ready"] and not missing["transport_connected"]
        assert missing["last_seen_at"] == 123 and missing["relay_last_seen_at"] is None
        assert missing["connection_state"] == "unknown" and missing["reason_code"] == "device_not_listed"

        record = {"device_id": proxy.device_id, "last_seen_at": 456, "online": False}
        reply = httpx.Response(200, json={"devices": [record]})
        offline = await row()
        assert offline["online"] is offline["relay_online"] is False
        assert offline["connection_state"] == "offline" and offline["reason_code"] == "host_offline"
        assert offline["proxy_ready"] and offline["local_proxy_origin"] == proxy.origin
        assert offline["last_seen_at"] == offline["relay_last_seen_at"] == 456
        # 호스트가 끊겨도 클라이언트 터널 종료가 늦을 수 있다. Direct는 릴레이와 독립적이다.
        with monkeypatch.context() as patch:
            patch.setattr(proxy, "transport", "relay_e2ee")
            patch.setattr(proxy, "_relay_tunnel", SimpleNamespace(is_open=True))
            stale = await row()
            assert stale["transport_connected"] and stale["connection_state"] == "offline"
            patch.setattr(proxy, "transport", "direct_lan")
            patch.setattr(proxy, "active_direct_origin", "https://desktop.example")
            patch.setattr(proxy, "_direct_websockets", [SimpleNamespace(state=websockets.State.OPEN)])
            direct = await row()
            assert direct["relay_online"] is False and direct["connection_state"] == "transport_connected"
            assert direct["reason_code"] is None

        reply = httpx.Response(200, json={"devices": [{**record, "online": True}]})
        local = await row()
        assert local["online"] is local["relay_online"] is True
        assert local["connection_state"] == "proxy_ready" and local["transport"] == "offline"
        assert local["reason_code"] == "transport_unavailable"
        proxy.transport = "relay_e2ee"
        lost = await row()
        assert lost["transport"] == "relay_e2ee" and not lost["transport_connected"]
        assert lost["connection_state"] == "reachable" and lost["reason_code"] == "tunnel_disconnected"

        reply = httpx.Response(503, json={"detail": "untrusted upstream text"})
        failed = await row()
        assert failed["reason_code"] == "devices_list_failed" and failed["relay_online"] is None
        assert "untrusted" not in json.dumps(failed)

        def unreachable(_):
            raise httpx.ConnectError("Relay unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(mgr, "_relay_http_transport", httpx.MockTransport(unreachable))
            unreachable_row = await row()
            assert unreachable_row["reason_code"] == "relay_unreachable"
            assert unreachable_row["connection_state"] == "unknown" and unreachable_row["relay_online"] is None
        reply = httpx.Response(401, json={"detail": "unauthorized"})
        assert (await row())["reason_code"] == "relay_auth_failed"
        reply = httpx.Response(200, text="not JSON")
        assert (await mgr.list_devices())["relay_error_code"] == "invalid_relay_response"
        reply = httpx.Response(200, json={"devices": [{**record, "online": "false"}]})
        invalid = await row()
        assert not invalid["online"] and invalid["reason_code"] == "invalid_relay_response"

        reply = httpx.Response(200, json={"devices": [{**record, "online": True}]})
        await proxy.stop()
        stopped = await row()
        assert not stopped["proxy_ready"] and stopped["reason_code"] == "proxy_unavailable"
    finally:
        await mgr.stop()
        mgr.close()


@pytest.mark.asyncio
async def test_e2e_relay_approval_http_ws_peerlinks_and_revocation(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    shared_secret = "e2e-shared-secret-token-778899"
    tunnel_secret = "a" * 64
    host_env_id = "env-host-e2e-001"
    issued_creds: list[str] = []

    relay_port = _free_port()
    relay_url = f"http://127.0.0.1:{relay_port}"
    relay_cfg = RelayConfig(
        public_url=relay_url,
        auth_mode="shared_secret",
        data_dir=tmp_path / "relay-data",
        shared_secret=shared_secret,
    )
    relay_app = create_relay_app(relay_cfg)

    engine_port = _free_port()
    engine_app, engine_state = _build_mock_engine_app(
        environment_id=host_env_id,
        expected_tunnel_secret=tunnel_secret,
        label="Workstation",
    )

    async def host_connect_info() -> dict[str, Any]:
        return {
            "environmentId": host_env_id,
            "connectProtocolVersion": 1,
            "label": "Workstation",
            "directEndpoints": [],
            "linkedEnvironmentsEnabled": True,
            "directMode": "off",
        }

    async def host_mint_cred(label: str, role: str, ttl_seconds: int) -> dict[str, Any]:
        engine_state["credential_counter"] += 1
        cred = f"eng-pair-secret-{role}-{engine_state['credential_counter']}"
        issued_creds.append(cred)
        return {
            "credential": cred,
            "environmentId": host_env_id,
            "expiresAt": int(time.time()) + ttl_seconds,
            "label": label,
            "clientId": f"eng-cli-{engine_state['credential_counter']}",
        }

    async def host_revoke_client(client_id: str) -> bool:
        engine_state["revoked_clients"].append(client_id)
        return True

    client_peer_links: dict[str, dict[str, Any]] = {}

    async def client_list_peers() -> dict[str, Any]:
        return {"enabled": True, "links": list(client_peer_links.values())}

    async def client_link_peer(origin: str, expected_env_id: str, label: str, pairing_token: str) -> dict[str, Any]:
        # Verify the local loopback proxy origin is actually reachable & returns expected descriptor!
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as c:
            desc = await c.get(f"{origin}/api/environment/descriptor")
        assert desc.status_code == 200
        assert desc.json()["environmentId"] == expected_env_id
        link = {
            "environmentId": expected_env_id,
            "label": label,
            "urls": [origin],
            "access": "auto",
            "status": "connected",
            "pairingTokenReceived": pairing_token,
        }
        client_peer_links[expected_env_id] = link
        return link

    async def client_unlink_peer(environment_id: str) -> dict[str, Any]:
        removed = client_peer_links.pop(environment_id, None) is not None
        return {"ok": True, "unlinked": removed, "environmentId": environment_id}

    host_bridge = LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{engine_port}",
        tunnel_secret_provider=lambda: tunnel_secret,
        connect_info_fn=host_connect_info,
        mint_credential_fn=host_mint_cred,
        revoke_client_fn=host_revoke_client,
    )
    client_bridge = LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{engine_port}",
        list_peer_links_fn=client_list_peers,
        link_peer_fn=client_link_peer,
        unlink_peer_fn=client_unlink_peer,
    )

    host_mgr = ConnectManager(connect_dir=tmp_path / "host-connect", engine=host_bridge)
    client_mgr = ConnectManager(connect_dir=tmp_path / "client-connect", engine=client_bridge)

    with _LiveUvicorn(relay_app, relay_port), _LiveUvicorn(engine_app, engine_port):
        try:
            # 1. Host signs in, enables hosting, brings up outbound WS tunnel
            await host_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            await host_mgr.update_settings({"host_enabled": True, "device_name": "Workstation"})
            assert await host_mgr.host_runner.wait_connected(timeout=8.0) is True

            host_status = await host_mgr.get_status()
            host_device_id = host_status["this_device"]["device_id"]
            assert host_status["this_device"]["tunnel_connected"] is True
            assert host_status["this_device"]["relay_online"] is True
            assert host_status["this_device"]["connection_state"] == "reachable"

            # 2. Client signs in and discovers Host online
            await client_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            await client_mgr.update_settings({"device_name": "Travel Laptop"})
            devs = (await client_mgr.list_devices())["devices"]
            host_row = next(d for d in devs if d["device_id"] == host_device_id)
            assert host_row["online"] is True and host_row["is_self"] is False
            assert host_row["connection_state"] == "reachable" and host_row["reason_code"] is None
            assert not host_row["connected"] and not host_row["proxy_ready"]

            # 3. Client requests connect -> 202 approval_required with matching XXX-XXX verification code
            status_code, pending = await client_mgr.connect_device(host_device_id)
            assert status_code == 202
            assert pending["status"] == "approval_required"
            assert pending["connection_state"] == "awaiting_approval"
            assert pending["reason_code"] == "approval_pending"
            client_code = pending["verification_code"]
            assert len(client_code) == 7 and client_code[3] == "-"

            approvals = host_mgr.list_approvals()["approvals"]
            assert len(approvals) == 1
            assert approvals[0]["verification_code"] == client_code
            assert approvals[0]["approval_id"] == pending["approval_id"]
            assert approvals[0]["client_label"] == "Travel Laptop"

            # 4. Host approves -> Client retries -> decrypts E2EE credential & opens loopback proxy
            host_mgr.approve_request(approvals[0]["approval_id"])
            status_code2, connected = await client_mgr.connect_device(host_device_id)
            assert status_code2 == 200
            assert connected["status"] == "connected"
            assert connected["environment_id"] == host_env_id
            assert connected["transport"] == "relay_e2ee"
            assert connected["credential"] == issued_creds[0]
            host_row = next(d for d in (await client_mgr.list_devices())["devices"] if d["device_id"] == host_device_id)
            assert host_row["proxy_ready"] and host_row["transport_connected"]
            assert host_row["connection_state"] == "transport_connected"
            assert host_row["engine_authenticated"] is None
            proxy_origin = connected["proxy_origin"]
            proxy_port = urlsplit(proxy_origin).port
            assert proxy_port is not None and proxy_port not in FORBIDDEN_PORTS

            # Verify Relay SQLite audit NEVER saw the plaintext Engine credential!
            relay_db_bytes = (tmp_path / "relay-data" / "relay.sqlite").read_bytes()
            assert issued_creds[0].encode("utf-8") not in relay_db_bytes

            # 5. HTTP GET & POST through 127.0.0.1:<proxy_port> -> E2EE Relay -> Host -> Mock Engine
            async with httpx.AsyncClient(timeout=10.0, trust_env=False) as http:
                r_get = await http.get(f"{proxy_origin}/api/echo?q=hello-nabla")
                assert r_get.status_code == 200
                body_get = r_get.json()
                assert body_get["method"] == "GET"
                assert body_get["q"] == "hello-nabla"
                assert body_get["tunnel_header_valid"] is True

                r_post = await http.post(f"{proxy_origin}/api/echo", json={"prompt": "run tests", "count": 42})
                assert r_post.status_code == 200
                body_post = r_post.json()
                assert body_post["method"] == "POST"
                assert body_post["body"] == {"prompt": "run tests", "count": 42}
                assert body_post["tunnel_header_valid"] is True

            # 6. Bidirectional WebSocket (/ws) through 127.0.0.1:<proxy_port> -> E2EE Relay -> Host -> Engine
            ws_url = f"ws://127.0.0.1:{proxy_port}/ws"
            async with websockets.connect(ws_url, proxy=None) as ws:
                await ws.send("ping-over-e2ee")
                assert await asyncio.wait_for(ws.recv(), timeout=5.0) == "echo:ping-over-e2ee"
                await ws.send(b"\x01\x02\x03binary")
                assert await asyncio.wait_for(ws.recv(), timeout=5.0) == b"bin:\x01\x02\x03binary"

            assert engine_state["ws_headers"][-1].get(TUNNEL_HEADER.lower()) == tunnel_secret

            # 7. PeerLinks enable & disable (reuses already-approved client_jkt, no second approval!)
            pl_status, pl_res = await client_mgr.enable_peer_link(host_device_id)
            assert pl_status == 200
            assert pl_res["status"] == "linked"
            assert pl_res["environment_id"] == host_env_id
            assert len((await client_mgr.list_peer_links())["links"]) == 1
            await client_mgr.disable_peer_link(host_env_id)
            assert (await client_mgr.list_peer_links())["links"] == []

            # 8. Immediate Revocation on Host kills active tunnel session & rejects reconnect!
            clients_list = host_mgr.list_clients()["clients"]
            assert len(clients_list) == 1
            client_jkt = clients_list[0]["client_jkt"]
            rev = await host_mgr.revoke_client(client_jkt)
            assert rev["ok"] is True
            assert rev["closed_sessions"] >= 1
            assert engine_state["revoked_clients"]  # Engine client revocation called!

            # Give relay close frame a moment to propagate, then verify reconnect requires approval again
            await asyncio.sleep(0.15)
            status_after, pending_after = await client_mgr.connect_device(host_device_id)
            assert status_after == 202
            assert pending_after["status"] == "approval_required"
            peer_code, peer = await client_mgr.enable_peer_link(host_device_id)
            assert peer_code == 202 and peer["device_id"] == host_device_id
            assert peer["connection_state"] == "awaiting_approval" and peer["reason_code"] == "approval_pending"
        finally:
            await client_mgr.stop()
            await host_mgr.stop()
            client_mgr.close()
            host_mgr.close()


# ── 3. Direct LAN/Tailscale Fast-Path & Automatic Failover on SAME Port ──────


@pytest.mark.asyncio
async def test_direct_fast_path_and_transparent_failover_to_relay_same_port(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    assert _classify_direct_transport("http://100.100.1.2:43773") == "direct_tailscale"
    assert _classify_direct_transport("http://[fd7a:115c:a1e0::42]:43773") == "direct_tailscale"
    assert _classify_direct_transport("http://192.168.1.50:43773") == "direct_lan"

    shared_secret = "direct-failover-secret-112233"
    tunnel_secret = "b" * 64
    host_env_id = "env-direct-failover-001"

    relay_port = _free_port()
    relay_url = f"http://127.0.0.1:{relay_port}"
    relay_app = create_relay_app(
        RelayConfig(
            public_url=relay_url,
            auth_mode="shared_secret",
            data_dir=tmp_path / "relay-failover",
            shared_secret=shared_secret,
        )
    )

    # Separate servers for: (a) Host's tunnel-reachable Engine, (b) Direct LAN endpoint that goes offline
    eng_sig_priv, eng_sig_pub = cp.generate_ed25519_keypair()
    eng_sig_pub_b64 = cp.ed25519_public_key_to_b64(eng_sig_pub)
    tunnel_engine_port = _free_port()
    tunnel_engine_app, tunnel_engine_state = _build_mock_engine_app(
        environment_id=host_env_id,
        expected_tunnel_secret=tunnel_secret,
        signing_priv=eng_sig_priv,
    )
    direct_engine_port = _free_port()
    direct_engine_app, direct_engine_state = _build_mock_engine_app(
        environment_id=host_env_id,
        expected_tunnel_secret=tunnel_secret,
        signing_priv=eng_sig_priv,
    )
    direct_server = _LiveUvicorn(direct_engine_app, direct_engine_port)
    direct_origin = direct_server.http_url

    async def host_connect_info() -> dict[str, Any]:
        return {
            "environmentId": host_env_id,
            "connectProtocolVersion": 1,
            "signingPublicKey": eng_sig_pub_b64,
            "label": "LanDesktop",
            "directEndpoints": [],
            "directMode": "private",
        }

    async def host_mint_cred(label: str, role: str, ttl_seconds: int) -> dict[str, Any]:
        return {"credential": "cred-failover-1", "environmentId": host_env_id, "expiresAt": int(time.time()) + ttl_seconds}

    host_bridge = LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{tunnel_engine_port}",
        tunnel_secret_provider=lambda: tunnel_secret,
        connect_info_fn=host_connect_info,
        mint_credential_fn=host_mint_cred,
    )

    host_mgr = ConnectManager(connect_dir=tmp_path / "host-failover", engine=host_bridge)
    client_mgr = ConnectManager(
        connect_dir=tmp_path / "client-failover",
        direct_probe_timeout_s=1.0,
    )

    with _LiveUvicorn(relay_app, relay_port), _LiveUvicorn(tunnel_engine_app, tunnel_engine_port):
        direct_server.start()
        try:
            await host_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            await host_mgr.update_settings({"host_enabled": True, "require_device_approval": False, "device_name": "LanDesktop"})
            assert await host_mgr.host_runner.wait_connected(timeout=8.0) is True
            host_device_id = (await host_mgr.get_status())["this_device"]["device_id"]

            await client_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            # Connect initially (no direct endpoints advertised on Relay because loopback is blocked by Relay SSRF check)
            code, res = await client_mgr.connect_device(host_device_id)
            assert code == 200
            proxy_origin = res["proxy_origin"]
            proxy = client_mgr._proxies[host_device_id]

            # Configure direct_origin on the proxy and select transport -> hits Direct fast-path!
            proxy.update_endpoints(direct_endpoints=[direct_origin], prefer_direct=True)
            selected = await proxy.select_transport(force_direct_probe=True)
            assert selected == "direct_lan"

            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
                r1 = await http.get(f"{proxy_origin}/api/echo?q=via-direct")
                assert r1.status_code == 200
                assert direct_engine_state["direct_hits"] >= 1
                assert tunnel_engine_state["tunnel_hits"] == 0

                # Now simulate roaming off LAN: stop the direct endpoint!
                direct_server.stop()

                # Request on the EXACT SAME proxy_origin transparently fails over to relay_e2ee!
                r2 = await http.get(f"{proxy_origin}/api/echo?q=via-failover")
                assert r2.status_code == 200
                assert r2.json()["q"] == "via-failover"
                assert r2.json()["tunnel_header_valid"] is True
                assert proxy.transport == "relay_e2ee"
                assert proxy.origin == proxy_origin  # Port did NOT change!
                assert tunnel_engine_state["tunnel_hits"] >= 1
        finally:
            direct_server.stop()
            await client_mgr.stop()
            await host_mgr.stop()
            client_mgr.close()
            host_mgr.close()


# ── 4. Standalone Offline Pairing (Zero Cloud / Zero Relay) ──────────────────


@pytest.mark.asyncio
async def test_standalone_offline_direct_pairing_create_and_redeem(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    env_id = "env-offline-lan-99"
    engine_port = _free_port()
    eng_sig_priv, eng_sig_pub = cp.generate_ed25519_keypair()
    eng_sig_pub_b64 = cp.ed25519_public_key_to_b64(eng_sig_pub)
    engine_app, _ = _build_mock_engine_app(
        environment_id=env_id,
        expected_tunnel_secret="c" * 64,
        signing_priv=eng_sig_priv,
    )

    mint_calls = 0

    async def host_mint(label: str, role: str, ttl_seconds: int) -> dict[str, Any]:
        nonlocal mint_calls
        mint_calls += 1
        return {"credential": "offline-pair-cred-1", "environmentId": env_id, "expiresAt": int(time.time()) + ttl_seconds}

    async def host_connect_info_offline() -> dict[str, Any]:
        return {
            "environmentId": env_id,
            "connectProtocolVersion": 1,
            "signingPublicKey": eng_sig_pub_b64,
            "label": "Offline Box",
            "directMode": "private",
        }

    # 1. Cleartext non-loopback LAN endpoint MUST fail create_direct_pairing() cleanly BEFORE minting any credential!
    cleartext_bridge = LocalEngineBridge(
        direct_endpoints_provider=lambda: ["http://192.168.50.10:43773"],
        connect_info_fn=host_connect_info_offline,
        mint_credential_fn=host_mint,
    )
    clear_mgr = ConnectManager(connect_dir=tmp_path / "offline-host-clear", engine=cleartext_bridge)
    try:
        await clear_mgr.update_settings({"direct_mode": "private", "device_name": "Offline Clear"})
        with pytest.raises(ConnectError) as exc_no_auth:
            await clear_mgr.create_direct_pairing()
        assert exc_no_auth.value.status == 400
        assert exc_no_auth.value.code == "no_authenticated_direct_endpoint"
        assert mint_calls == 0
    finally:
        await clear_mgr.stop()
        clear_mgr.close()

    # 2. Real end-to-end production flow: create_direct_pairing(include_loopback=True) -> decode_offline_pairing_code() -> redeem_direct_pairing()
    #    with ZERO stubbed direct_probe_validator!
    with _LiveUvicorn(engine_app, engine_port) as mock_eng:
        host_bridge = LocalEngineBridge(
            engine_origin_provider=lambda: mock_eng.http_url,
            connect_info_fn=host_connect_info_offline,
            mint_credential_fn=host_mint,
        )
        host_mgr = ConnectManager(connect_dir=tmp_path / "offline-host", engine=host_bridge)

        # Disabled when direct_mode != "private"
        with pytest.raises(ConnectError) as exc_off:
            await host_mgr.create_direct_pairing(include_loopback=True)
        assert exc_off.value.status == 409

        await host_mgr.update_settings({"direct_mode": "private", "device_name": "Offline Box"})
        # Without include_loopback and without configured HTTPS endpoints -> fails cleanly BEFORE minting!
        with pytest.raises(ConnectError) as exc_none:
            await host_mgr.create_direct_pairing()
        assert exc_none.value.status == 400 and exc_none.value.code == "no_authenticated_direct_endpoint"
        assert mint_calls == 0

        # With include_loopback=True -> mints authenticated loopback Direct code accepted by production validator & parser!
        offer = await host_mgr.create_direct_pairing(include_loopback=True)
        assert mint_calls == 1
        assert offer["pairing_code"].startswith("nabla-pair://v1/")
        assert offer["endpoints"] == [mock_eng.http_url]
        assert offer["environment_id"] == env_id
        parsed_offer = cp.decode_offline_pairing_code(offer["pairing_code"])
        assert parsed_offer["endpoints"] == [mock_eng.http_url]
        assert parsed_offer["engine_signing_public_key"] == eng_sig_pub_b64

        # Redeem offline (signed out, zero Relay!) using 100% PRODUCTION default direct_probe_validator!
        client_mgr = ConnectManager(
            connect_dir=tmp_path / "offline-client",
            direct_probe_timeout_s=1.5,
        )
        try:
            redeemed = await client_mgr.redeem_direct_pairing(offer["pairing_code"])
            assert redeemed["status"] == "connected"
            assert redeemed["environment_id"] == env_id
            assert redeemed["credential"] == "offline-pair-cred-1"
            assert redeemed["expires_at"] == offer["expires_at"]
            assert redeemed["transport"] in ("direct_lan", "direct_tailscale")

            direct, = (await client_mgr.list_devices())["devices"]
            assert not direct["online"] and direct["relay_online"] is None
            assert direct["proxy_ready"] and direct["connection_state"] == "proxy_ready"
            assert not direct["transport_connected"] and direct["reason_code"] is None
            port = urlsplit(redeemed["proxy_origin"]).port
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws", proxy=None):
                live, = (await client_mgr.list_devices())["devices"]
                assert live["transport_connected"] and live["connection_state"] == "transport_connected"
                assert live["engine_authenticated"] is None and not live["online"]

            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                r = await http.get(f"{redeemed['proxy_origin']}/api/echo?q=offline")
                assert r.status_code == 200 and r.json()["q"] == "offline"
        finally:
            await client_mgr.stop()
            client_mgr.close()
        await host_mgr.stop()
        host_mgr.close()


# ── 5. Supervisor Connect Tunnel Secret & Direct Mode Wiring ─────────────────


def test_supervisor_tunnel_secret_and_direct_mode_env(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    root = tmp_path / "nabla-root"
    setup_env = {
        "NABLA_CONTROL_PLANE_URL": "http://127.0.0.1:47218",
        "NABLA_CONNECTION_ID": "chat-engine",
        "NABLA_CONNECTION_KEY_FILE": str(root / "config" / "engine" / "connection.key"),
        "NABLA_EMBED_SECRET_FILE": str(root / "config" / "engine" / "embed-secret"),
        "NABLA_APP_ORIGINS": "http://127.0.0.1:47218",
    }

    # Default direct_mode == "off"
    env_off = sup.engine_env(setup_env, "http://127.0.0.1:47218", "inst-1", root=root)
    secret_path = env_off[sup.CONNECT_TUNNEL_SECRET_ENV]
    assert env_off[sup.CONNECT_DIRECT_MODE_ENV] == "off"
    secret_val = sup.get_connect_tunnel_secret(root)
    assert len(secret_val) == 64
    assert (root / "config" / "connect" / "tunnel-secret").read_text(encoding="utf-8").strip() == secret_val
    assert str(root / "config" / "connect" / "tunnel-secret") == secret_path

    # Switching direct_mode to "private" in ConnectStore reflects in connect_direct_mode & engine_env
    store = ConnectStore(root / "config" / "connect")
    try:
        store.update_settings({"direct_mode": "private"})
    finally:
        store.close()
    assert sup.connect_direct_mode(root) == "private"
    env_priv = sup.engine_env(setup_env, "http://127.0.0.1:47218", "inst-2", root=root)
    assert env_priv[sup.CONNECT_DIRECT_MODE_ENV] == "private"
    assert sup.get_connect_tunnel_secret(root) == secret_val  # Stable per-boot secret


# ── 6. C1 <-> C3 Contract Alignment Tests ────────────────────────────────────


@pytest.mark.asyncio
async def test_c1_c3_direct_probe_prefers_well_known_and_falls_back_on_404(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    env_id = "env-real-wellknown-01"
    sig_priv, sig_pub = cp.generate_ed25519_keypair()
    sig_pub_b64 = cp.ed25519_public_key_to_b64(sig_pub)
    seen_paths: list[str] = []

    wk_app = FastAPI()

    @wk_app.get("/.well-known/nabla-engine/environment")
    async def well_known(request: Request):
        seen_paths.append("/.well-known/nabla-engine/environment")
        ch = request.query_params.get("challenge") or ""
        return {
            "environmentId": env_id,
            "label": "Real Engine",
            "directProof": {
                "challenge": ch,
                "signature": cp.sign_direct_probe_proof(sig_priv, environment_id=env_id, challenge=ch),
            },
        }

    legacy_app = FastAPI()

    @legacy_app.get("/api/environment/descriptor")
    async def legacy_descriptor(request: Request):
        seen_paths.append("/api/environment/descriptor")
        ch = request.query_params.get("challenge") or ""
        return {
            "environmentId": env_id,
            "label": "Legacy Mock Engine",
            "directProof": {
                "challenge": ch,
                "signature": cp.sign_direct_probe_proof(sig_priv, environment_id=env_id, challenge=ch),
            },
        }

    wk_port = _free_port()
    legacy_port = _free_port()
    store = ConnectStore(tmp_path / "probe-store")
    try:
        with _LiveUvicorn(wk_app, wk_port) as wk_srv, _LiveUvicorn(legacy_app, legacy_port) as leg_srv:
            from backend.connect_client import LocalDeviceProxy

            proxy_wk = LocalDeviceProxy(
                device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
                name="RealEngine",
                expected_environment_id=env_id,
                store=store,
                engine_signing_public_key=sig_pub_b64,
                direct_endpoints=[wk_srv.http_url],
                direct_only=True,
            )
            res_wk = await proxy_wk.probe_direct_endpoints()
            assert res_wk == (wk_srv.http_url, "direct_lan")
            assert seen_paths == ["/.well-known/nabla-engine/environment"]

            seen_paths.clear()
            proxy_leg = LocalDeviceProxy(
                device_id="dev_bbbbbbbbbbbbbbbbbbbbbbbbbb",
                name="LegacyMock",
                expected_environment_id=env_id,
                store=store,
                engine_signing_public_key=sig_pub_b64,
                direct_endpoints=[leg_srv.http_url],
                direct_only=True,
            )
            res_leg = await proxy_leg.probe_direct_endpoints()
            assert res_leg == (leg_srv.http_url, "direct_lan")
            assert seen_paths == ["/api/environment/descriptor"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_c1_c3_peer_mint_and_device_thumbprint_revocation_payloads(monkeypatch):
    captured: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_secret_request(self, method: str, path: str, *, json_body=None, timeout: float = 8.0):
        captured.append((method, path, dict(json_body) if json_body is not None else None))
        if path == "/api/nabla/connect-pairing-credential":
            return {"credential": "cred-x", "environmentId": "env-x", "expiresAt": "2026-11-21T05:00:00Z"}
        if path == "/api/nabla/connect-clients/revoke":
            if json_body == {"clientId": "sess-unknown"}:
                return {"ok": True, "revoked": False, "kind": "unknown", "revokedSessions": 0}
            if json_body and json_body.get("deviceThumbprint") == "jkt-untrusted-standalone":
                return {"ok": True, "revoked": False, "kind": "device", "revokedSessions": 0}
            return {"ok": True, "revoked": True, "kind": "device", "revokedSessions": 1}
        if path == "/api/nabla/peer-links/link":
            return {"environmentId": "env-peer-1", "label": "Peer", "urls": ["http://127.0.0.1:50000"], "access": "auto"}
        return {"ok": True}

    monkeypatch.setattr(LocalEngineBridge, "_sync_secret_request", fake_secret_request)
    bridge = LocalEngineBridge()

    # 1. Client role mint does NOT pass enableLinkedEnvironments
    await bridge.create_pairing_credential(label="Laptop", role="client", ttl_seconds=120)
    assert captured[-1] == (
        "POST",
        "/api/nabla/connect-pairing-credential",
        {"label": "Laptop", "role": "client", "ttlSeconds": 120},
    )

    # 2. Peer role mint passes enableLinkedEnvironments: True
    await bridge.create_pairing_credential(label="Laptop", role="peer", ttl_seconds=120)
    assert captured[-1] == (
        "POST",
        "/api/nabla/connect-pairing-credential",
        {"label": "Laptop", "role": "peer", "ttlSeconds": 120, "enableLinkedEnvironments": True},
    )

    # 3. Revocation sends deviceThumbprint (plus clientId when known)
    assert await bridge.revoke_engine_client("jkt-trusted-1") is True
    assert captured[-1] == (
        "POST",
        "/api/nabla/connect-clients/revoke",
        {"deviceThumbprint": "jkt-trusted-1"},
    )

    captured.clear()
    assert await bridge.revoke_engine_client("jkt-untrusted-standalone", client_id="sess-99") is True
    assert captured == [
        ("POST", "/api/nabla/connect-clients/revoke", {"deviceThumbprint": "jkt-untrusted-standalone", "clientId": "sess-99"}),
        ("POST", "/api/nabla/connect-clients/revoke", {"clientId": "sess-99"}),
    ]
    # Engine holds nothing for this device, so there is nothing left to wait for
    assert await bridge.revoke_engine_client("jkt-untrusted-standalone") is True
    assert await bridge.revoke_engine_client("", client_id="sess-unknown") is False

    # 4. Peer link uses exact C1 ConnectPeerLinkRequest keys
    await bridge.link_peer(
        origin="http://127.0.0.1:50000",
        expected_environment_id="env-peer-1",
        label="HostBox",
        pairing_token="AUTO-ABCDEFGHJKLM",
    )
    assert captured[-1] == (
        "POST",
        "/api/nabla/peer-links/link",
        {
            "origin": "http://127.0.0.1:50000",
            "expectedEnvironmentId": "env-peer-1",
            "label": "HostBox",
            "pairingToken": "AUTO-ABCDEFGHJKLM",
        },
    )

    # 5. discover_direct_endpoints parses C1 object array ({kind, httpBaseUrl/httpsBaseUrl})
    #    and keeps ONLY transport-authenticated HTTPS endpoints (dropping cleartext LAN & IMDS)!
    async def c1_connect_info():
        return {
            "environmentId": "env-c1-1",
            "label": "C1 Host",
            "directEndpoints": [
                {"kind": "tailnet", "httpsBaseUrl": "https://box.tail1234.ts.net/"},
                {"kind": "tailnet", "httpBaseUrl": "https://[fd7a:115c:a1e0::1]:43773/"},
                {"kind": "tailnet", "httpBaseUrl": "https://100.94.233.24:43773/"},
                {"kind": "lan", "httpBaseUrl": "http://192.168.1.25:43773/"},  # cleartext LAN rejected!
                {"kind": "lan", "httpBaseUrl": "https://[fd00:ec2::254]:443/"},  # AWS IMDSv2 IPv6 rejected!
            ],
            "directMode": "private",
        }

    c1_bridge = LocalEngineBridge(
        engine_origin_provider=lambda: None,
        connect_info_fn=c1_connect_info,
    )
    discovered = await c1_bridge.discover_direct_endpoints(direct_mode="private")
    assert discovered == [
        "https://box.tail1234.ts.net",
        "https://[fd7a:115c:a1e0::1]:43773",
        "https://100.94.233.24:43773",
    ]


@pytest.mark.asyncio
async def test_a_session_whose_keys_are_used_up_leaves_nothing_behind(tmp_path):
    """The keys last an hour. The answer that meets their end closes the session it belongs to, and must not wait for itself."""
    from unittest.mock import AsyncMock, Mock
    from backend.connect_client import _HostHttpStream, _HostTunnelSession, _HostWsStream

    mgr = ConnectManager(connect_dir=tmp_path)
    runner = mgr.host_runner
    runner._ws_send_json = AsyncMock()
    sess = _HostTunnelSession(session_uuid=b"\x07" * 16, client_jkt="client", handshake_done=True,
                              cipher=Mock(needs_rekey=Mock(return_value=True)))
    runner._sessions[sess.session_uuid] = sess

    async def answer() -> None:  # what both kinds of stream do with each piece from the engine
        while True:
            await asyncio.sleep(0)
            await runner._send_session_encrypted(sess, b"piece")

    chats = [_HostWsStream(ws=AsyncMock(), reader_task=runner._spawn(work())) for work in (answer, asyncio.Event().wait, answer)]
    sess.ws_streams.update(enumerate(chats))
    sess.http_streams[9] = _HostHttpStream(method="GET", path="/", headers=[], task=runner._spawn(answer()))
    try:
        _, running = await asyncio.wait([sess.http_streams[9].task, *(chat.reader_task for chat in chats)], timeout=2)
        assert not running
        async with asyncio.timeout(2):
            while not runner._ws_send_json.await_count:
                await asyncio.sleep(0.01)
        runner._ws_send_json.assert_awaited_once_with({"type": "session_close", "session_id": sess.session_id, "reason": "rekey_required"})
        for chat in chats:
            chat.ws.close.assert_awaited_once()
    finally:
        mgr.close()


@pytest.mark.asyncio
async def test_a_tunnel_whose_keys_are_used_up_is_closed_at_the_relay_too():
    from unittest.mock import AsyncMock, Mock
    from backend.connect_client import _ClientRelayTunnel

    class Socket:
        close = AsyncMock()

        async def __aiter__(self):
            yield b"piece"

    tunnel = _ClientRelayTunnel(relay_url="http://127.0.0.1:1", host_device_id="host", host_public_key_ed25519="key",
                                store=Mock(), get_access_token=AsyncMock())
    tunnel._ws, tunnel._cipher = Socket(), Mock(decrypt=lambda raw: raw, needs_rekey=Mock(return_value=True))
    await tunnel._read_loop(tunnel._ws, tunnel._cipher)
    await asyncio.sleep(0)
    assert not tunnel.is_open
    Socket.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_at, status", [(cp.OP_HTTP_REQ_HEAD, 200), (cp.OP_HTTP_REQ_BODY, 200), (cp.OP_HTTP_REQ_END, 502)])
async def test_a_post_the_host_cannot_have_run_goes_out_again(tmp_path, lost_at, status):
    """The Host runs a request when its last frame arrives. A tunnel that ends before that, as it does every hour, has run nothing."""
    from backend.connect_client import _GuardedAsgiSend

    class Tunnel:
        is_open, attempts = True, 0

        async def ensure_connected(self) -> None:
            self.attempts += 1

        def allocate_stream(self):
            answer: asyncio.Queue = asyncio.Queue()
            answer.put_nowait((cp.OP_HTTP_RES_HEAD, b'{"status":200,"headers":[]}'))
            answer.put_nowait((cp.OP_HTTP_RES_END, b""))
            return 1, answer

        def release_stream(self, _stream_id, expected_q=None) -> None:
            pass

        def give_up_stream(self, _stream_id) -> None:
            pass

        async def send_frame(self, inner: bytes) -> None:
            if self.attempts == 1 and cp.decode_inner_frame(inner)[1] == lost_at:
                raise ConnectionError("rekey_required")

    proxy = LocalDeviceProxy(device_id="dev_" + "a" * 26, name="Host", expected_environment_id="env", store=ConnectStore(tmp_path))
    proxy._relay_tunnel = Tunnel()  # type: ignore[assignment]
    events: list[dict[str, Any]] = []

    async def send(event: dict[str, Any]) -> None:
        events.append(event)

    try:
        await proxy._proxy_http_relay("POST", "/api/act", [], b"body", _GuardedAsgiSend(send))
    finally:
        proxy._relay_tunnel = None
    assert events[0]["status"] == status


@pytest.mark.asyncio
async def test_gzip_compressed_responses_survive_e2ee_tunnel(tmp_path, monkeypatch):
    import gzip

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    shared_secret = "gzip-tunnel-secret-9988"
    tunnel_secret = "d" * 64
    host_env_id = "env-gzip-001"

    relay_port = _free_port()
    relay_url = f"http://127.0.0.1:{relay_port}"
    relay_app = create_relay_app(
        RelayConfig(
            public_url=relay_url,
            auth_mode="shared_secret",
            data_dir=tmp_path / "relay-gzip",
            shared_secret=shared_secret,
        )
    )

    engine_port = _free_port()
    engine_app = FastAPI()

    @engine_app.get("/.well-known/nabla-engine/environment")
    async def gzipped_descriptor():
        raw = json.dumps({"environmentId": host_env_id, "label": "GzipEngine", "padding": "x" * 2048}).encode("utf-8")
        gz = gzip.compress(raw)
        from fastapi.responses import Response

        return Response(
            content=gz,
            media_type="application/json",
            headers={"Content-Encoding": "gzip"},
        )

    async def host_connect_info() -> dict[str, Any]:
        return {
            "environmentId": host_env_id,
            "connectProtocolVersion": 1,
            "label": "GzipEngine",
            "directEndpoints": [],
            "directMode": "off",
        }

    async def host_mint_cred(label: str, role: str, ttl_seconds: int) -> dict[str, Any]:
        return {"credential": "gzip-cred-1", "environmentId": host_env_id, "expiresAt": int(time.time()) + ttl_seconds}

    host_mgr = ConnectManager(
        connect_dir=tmp_path / "host-gzip",
        engine=LocalEngineBridge(
            engine_origin_provider=lambda: f"http://127.0.0.1:{engine_port}",
            tunnel_secret_provider=lambda: tunnel_secret,
            connect_info_fn=host_connect_info,
            mint_credential_fn=host_mint_cred,
        ),
    )
    client_mgr = ConnectManager(connect_dir=tmp_path / "client-gzip")

    with _LiveUvicorn(relay_app, relay_port), _LiveUvicorn(engine_app, engine_port):
        try:
            await host_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            await host_mgr.update_settings({"host_enabled": True, "require_device_approval": False})
            assert await host_mgr.host_runner.wait_connected(timeout=8.0) is True
            host_dev_id = (await host_mgr.get_status())["this_device"]["device_id"]

            await client_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            code, conn = await client_mgr.connect_device(host_dev_id)
            assert code == 200
            proxy_origin = conn["proxy_origin"]

            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
                resp = await http.get(
                    f"{proxy_origin}/.well-known/nabla-engine/environment",
                    headers={"Accept-Encoding": "gzip"},
                )
                assert resp.status_code == 200
                body = resp.json()
                assert body["environmentId"] == host_env_id
                assert len(body["padding"]) == 2048
        finally:
            await client_mgr.stop()
            await host_mgr.stop()
            client_mgr.close()
            host_mgr.close()


class _StreamingEngine:
    """Answers that take their time, and what became of them."""

    def __init__(self) -> None:
        self.app, self.port = FastAPI(), _free_port()
        self.heard, self.left = threading.Event(), threading.Event()

        @self.app.get("/live")
        async def live():
            async def body():
                yield b"first"
                while not self.heard.is_set():
                    await asyncio.sleep(0.01)
                yield b"second"
            return StreamingResponse(body(), media_type="text/event-stream")

        @self.app.get("/burst")
        async def burst():
            async def body():
                for number in range(4000):
                    yield b"%04d" % number
            return StreamingResponse(body())

        @self.app.get("/dies")
        async def dies():
            async def body():
                yield b"x" * 200_000
                await asyncio.sleep(0.1)
                raise RuntimeError("the engine died")
            return StreamingResponse(body())

        @self.app.get("/endless")
        async def endless():
            async def body():
                try:
                    while True:
                        yield b"tick"
                        await asyncio.sleep(0.01)
                finally:
                    self.left.set()
            return StreamingResponse(body(), media_type="text/event-stream")


@asynccontextmanager
async def _relayed(tmp_path, monkeypatch, engine: _StreamingEngine):
    """One relay, a Host in front of `engine` and a computer connected to it. Yields the two managers and the local address."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    secret, port = secrets.token_urlsafe(24), _free_port()
    url = f"http://127.0.0.1:{port}"
    relay = create_relay_app(RelayConfig(public_url=url, auth_mode="shared_secret", data_dir=tmp_path / "relay", shared_secret=secret))

    async def info() -> dict[str, Any]:
        return {"environmentId": "env-stream", "connectProtocolVersion": 1, "label": "Engine", "directEndpoints": [], "directMode": "off"}

    async def mint(label: str, role: str, ttl_seconds: int) -> dict[str, Any]:
        return {"credential": "credential", "environmentId": "env-stream", "expiresAt": int(time.time()) + ttl_seconds}

    host = ConnectManager(connect_dir=tmp_path / "host", engine=LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{engine.port}", tunnel_secret_provider=lambda: "d" * 64,
        connect_info_fn=info, mint_credential_fn=mint))
    client = ConnectManager(connect_dir=tmp_path / "client")
    with _LiveUvicorn(relay, port), _LiveUvicorn(engine.app, engine.port):
        try:
            await host.login_shared_secret(shared_secret=secret, relay_url=url)
            await host.update_settings({"host_enabled": True, "require_device_approval": False})
            assert await host.host_runner.wait_connected(timeout=8.0)
            await client.login_shared_secret(shared_secret=secret, relay_url=url)
            code, doc = await client.connect_device((await host.get_status())["this_device"]["device_id"])
            assert code == 200
            yield host, client, doc["proxy_origin"]
        finally:
            await client.stop()
            await host.stop()
            client.close()
            host.close()


@pytest.mark.asyncio
async def test_a_relayed_answer_comes_as_it_is_written(tmp_path, monkeypatch):
    engine = _StreamingEngine()
    async with _relayed(tmp_path, monkeypatch, engine) as (host, _, origin), httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
        async with asyncio.timeout(8), http.stream("GET", f"{origin}/live") as answer:
            pieces = answer.aiter_raw()
            assert await anext(pieces) == b"first"
            engine.heard.set()
            assert b"".join([piece async for piece in pieces]) == b"second"

        # What comes close together still goes together: each piece costs a frame on every hop.
        frames = 0
        send = host.host_runner._ws_send_bytes

        async def count(raw: bytes) -> None:
            nonlocal frames
            frames += 1
            await send(raw)

        monkeypatch.setattr(host.host_runner, "_ws_send_bytes", count)
        assert (await http.get(f"{origin}/burst")).content == b"".join(b"%04d" % number for number in range(4000))
        assert frames < 400


@pytest.mark.asyncio
async def test_an_answer_that_never_pauses_is_not_held_back(monkeypatch):
    """Small chunks are gathered until there is a gap. A steady stream leaves none, so what was gathered goes out after a moment anyway."""
    async def ticks():
        while True:
            yield b"tick"
            await asyncio.sleep(0)

    monkeypatch.setattr(connect_client, "_PIECE_WAIT_S", 60.0)  # no gap is ever long enough
    async with asyncio.timeout(8), aclosing(connect_client._pieces(ticks())) as pieces:
        assert 0 < len(await anext(pieces)) < cp.STREAM_CHUNK_BYTES


@pytest.mark.asyncio
async def test_a_relayed_answer_that_was_cut_does_not_look_complete(tmp_path, monkeypatch):
    engine = _StreamingEngine()
    async with _relayed(tmp_path, monkeypatch, engine) as (_, client, origin), httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
        with pytest.raises(httpx.RemoteProtocolError):  # the engine died
            await http.get(f"{origin}/dies")
        with pytest.raises(httpx.RemoteProtocolError):  # the connection died
            async with http.stream("GET", f"{origin}/endless") as answer:
                used = [proxy._relay_tunnel._ws for proxy in client._proxies.values()]
                async for _piece in answer.aiter_raw():
                    for ws in used:
                        ws.transport.abort()


@pytest.mark.asyncio
async def test_a_relayed_answer_nobody_reads_any_more_ends(tmp_path, monkeypatch):
    engine = _StreamingEngine()
    async with _relayed(tmp_path, monkeypatch, engine) as (host, client, origin), httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
        async with http.stream("GET", f"{origin}/endless") as answer:
            async for _piece in answer.aiter_raw():
                break
        assert await asyncio.to_thread(engine.left.wait, 5), "the engine still writes for nobody"
        async with asyncio.timeout(5):
            while any(sess.active_stream_count for sess in host.host_runner._sessions.values()):
                await asyncio.sleep(0.01)
        assert not any(proxy._relay_tunnel._stream_queues for proxy in client._proxies.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("side", ["host", "client"])
async def test_leaving_an_answer_leaves_the_tunnel_to_the_others(tmp_path, monkeypatch, side):
    """A frame gets its number before it goes out, and the other side takes them only in order. The one that was waiting when its reader left still has to go."""
    engine = _StreamingEngine()
    async with _relayed(tmp_path, monkeypatch, engine) as (host, client, origin), httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
        assert (await http.get(f"{origin}/burst")).status_code == 200
        sess = next(iter(host.host_runner._sessions.values()))
        tunnel = next(iter(client._proxies.values()))._relay_tunnel
        used, busy, send = tunnel._ws, asyncio.Lock(), tunnel._ws.send

        async def wait_for_the_line(raw) -> None:
            async with busy:
                await send(raw)

        monkeypatch.setattr(used, "send", wait_for_the_line)
        line, cipher = (host.host_runner._ws_send_lock, sess.cipher) if side == "host" else (busy, tunnel._cipher)
        async with asyncio.timeout(8):
            async with line:  # something else is on its way out
                numbered = cipher.send_seq
                asking = asyncio.create_task(http.get(f"{origin}/endless"))
                while cipher.send_seq == numbered:
                    await asyncio.sleep(0.005)
                asking.cancel()
                while tunnel._stream_queues or (side == "host" and sess.active_stream_count):
                    await asyncio.sleep(0.005)
            assert (await http.get(f"{origin}/burst")).status_code == 200
        assert tunnel._ws is used, "the tunnel broke and had to be built again"


# ── 7. Audit Remediation Regression Tests (P1-1, P1-4, P1-5, P1-6, P2-2, P2-5) ─


@pytest.mark.asyncio
async def test_engine_connect_capability_gate_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")

    async def old_engine_info() -> dict[str, Any]:
        return {"environmentId": "env-old", "label": "Legacy Engine"}  # missing connectProtocolVersion

    bridge = LocalEngineBridge(connect_info_fn=old_engine_info, direct_endpoints_provider=lambda: ["http://192.168.1.5:43773"])
    mgr = ConnectManager(connect_dir=tmp_path / "cap-gate", engine=bridge)
    try:
        # Refuses direct_mode='private' without persisting it
        with pytest.raises(ConnectError) as exc_priv:
            await mgr.update_settings({"direct_mode": "private"})
        assert exc_priv.value.status == 409 and exc_priv.value.code == "engine_connect_unsupported"
        assert mgr.store.get_settings()["direct_mode"] == "off"

        # Refuses host_enabled=True when running Engine lacks connectProtocolVersion >= 1
        with pytest.raises(ConnectError) as exc_host:
            await mgr.update_settings({"host_enabled": True})
        assert exc_host.value.status == 409 and exc_host.value.code == "engine_connect_unsupported"

        # Status exposes engine_connect_supported=False
        st = await mgr.get_status()
        assert st["this_device"]["engine_connect_supported"] is False
    finally:
        await mgr.stop()
        mgr.close()


@pytest.mark.asyncio
async def test_direct_probe_proof_enforcement_and_prefer_direct_false_invalidates(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    env_id = "env-direct-proof-1"
    real_sig_priv, real_sig_pub = cp.generate_ed25519_keypair()
    real_sig_pub_b64 = cp.ed25519_public_key_to_b64(real_sig_pub)
    wrong_sig_priv, _ = cp.generate_ed25519_keypair()

    spoof_port = _free_port()
    spoof_app, _ = _build_mock_engine_app(
        environment_id=env_id,
        expected_tunnel_secret="e" * 64,
        signing_priv=wrong_sig_priv,
    )
    legit_port = _free_port()
    legit_app, _ = _build_mock_engine_app(
        environment_id=env_id,
        expected_tunnel_secret="e" * 64,
        signing_priv=real_sig_priv,
    )

    store = ConnectStore(tmp_path / "direct-proof-store")
    try:
        from backend.connect_client import LocalDeviceProxy

        with _LiveUvicorn(spoof_app, spoof_port) as spoof_srv, _LiveUvicorn(legit_app, legit_port) as legit_srv:
            # Relay-backed device WITHOUT signing key refuses Direct completely (real production validator!)
            proxy_no_key = LocalDeviceProxy(
                device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
                name="NoKey",
                expected_environment_id=env_id,
                store=store,
                engine_signing_public_key=None,
                direct_endpoints=[legit_srv.http_url],
                direct_only=False,
            )
            assert await proxy_no_key.probe_direct_endpoints() is None

            # Relay-backed device rejects spoofed Direct endpoint signed by wrong key, accepts authentic one
            proxy = LocalDeviceProxy(
                device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
                name="VerifiedDirect",
                expected_environment_id=env_id,
                store=store,
                engine_signing_public_key=real_sig_pub_b64,
                direct_endpoints=[spoof_srv.http_url],
                direct_only=False,
            )
            assert await proxy.probe_direct_endpoints() is None

            proxy.update_endpoints(direct_endpoints=[spoof_srv.http_url, legit_srv.http_url])
            assert await proxy.probe_direct_endpoints() == (legit_srv.http_url, "direct_lan")

            # prefer_direct=False immediately invalidates active_direct_origin & closes active direct WS
            await proxy.start()
            try:
                proxy.active_direct_origin = legit_srv.http_url
                proxy.transport = "direct_lan"
                async with websockets.connect(f"ws://127.0.0.1:{proxy.port}/ws", proxy=None) as ws:
                    await ws.send("hi")
                    assert await asyncio.wait_for(ws.recv(), timeout=3.0) == "echo:hi"
                    await proxy.invalidate_direct()
                    assert proxy.active_direct_origin is None
                    with pytest.raises(Exception):
                        await asyncio.wait_for(ws.recv(), timeout=3.0)
            finally:
                await proxy.stop()
    finally:
        store.close()


@pytest.mark.asyncio
async def test_pending_peer_unlink_survives_restart_without_a_saved_address(tmp_path):
    store = ConnectStore(tmp_path)
    try:
        store.enqueue_peer_unlink("env-remote")
    finally:
        store.close()

    undone = []

    async def unlink(environment):
        undone.append(environment)
        return {"ok": True}

    manager = ConnectManager(connect_dir=tmp_path, engine=LocalEngineBridge(unlink_peer_fn=unlink))
    try:
        await manager.start()
        assert undone == ["env-remote"]
        assert not manager.store.list_pending_peer_unlinks()
    finally:
        await manager.stop()
        manager.close()


@pytest.mark.asyncio
async def test_link_made_by_an_older_version_outlives_a_pending_unlink(tmp_path):
    """0.7.8 은 철회의 표를 모른다. 그 판으로 돌아가 새로 위임한 것을 다음 시작이 거두면 안 된다."""
    store = ConnectStore(tmp_path)
    try:
        for name in ("again", "gone"):
            store.upsert_saved_device(device_id=f"dev_{name}", name=name, engine_environment_id=f"env-{name}", local_proxy_port=34567)
            store.set_peer_linked(f"dev_{name}", True)
            store.enqueue_peer_unlink(f"env-{name}")
        assert not any(row["peer_linked"] for row in store.list_saved_devices())
    finally:
        store.close()
    with closing(sqlite3.connect(store.db_path)) as older, older:
        older.execute("UPDATE saved_remote_devices SET peer_linked = 1 WHERE device_id = 'dev_again'")
    undone = []

    async def unlink(environment):
        undone.append(environment)
        return {"ok": True}

    manager = ConnectManager(connect_dir=tmp_path, engine=LocalEngineBridge(unlink_peer_fn=unlink))
    try:
        await manager.start()
        assert undone == ["env-gone"]
        assert manager.store.get_saved_device("dev_again")["peer_linked"]
        assert not manager.store.list_pending_peer_unlinks()
    finally:
        await manager.stop()
        manager.close()


def test_a_delegation_mark_belongs_to_one_environment(tmp_path):
    """같은 컴퓨터가 엔진의 환경을 바꿨다 돌아와도, 다른 환경에 한 위임의 표시가 옛 철회를 버리게 하지 않는다."""
    store = ConnectStore(tmp_path)

    def connect(environment):
        return store.upsert_saved_device(
            device_id="dev_remote", name="Remote", engine_environment_id=environment, local_proxy_port=34567)

    try:
        connect("env-first")
        store.enqueue_peer_unlink("env-first")
        connect("env-second")
        store.settle_peer_link("env-second", linked_device="dev_remote")
        assert connect("env-second")["peer_linked"]
        assert not connect("env-first")["peer_linked"]
        store.settle_peer_link("env-second", linked_device="dev_remote")  # 돌아온 뒤에 끝난 위임
        assert not store.get_saved_device("dev_remote")["peer_linked"]
    finally:
        store.close()
    with closing(ConnectStore(tmp_path)) as reopened:
        assert reopened.list_pending_peer_unlinks() == ["env-first"]


@pytest.mark.asyncio
async def test_queued_peer_unlink_rechecks_after_new_link(tmp_path, monkeypatch):
    manager = ConnectManager(connect_dir=tmp_path)
    linking, release, retrying = asyncio.Event(), asyncio.Event(), asyncio.Event()
    undone = []

    async def connect(*args, **kwargs):
        return 200, {"environment_id": "env-remote", "proxy_origin": "http://127.0.0.1:9", "credential": "synthetic"}

    async def link(**kwargs):
        linking.set()
        await release.wait()

    async def unlink(environment):
        undone.append(environment)

    async def retry():
        retrying.set()
        await manager.host_runner._flush_peer_unlink("env-remote")

    monkeypatch.setattr(manager, "connect_or_wait", connect)
    monkeypatch.setattr(manager.engine, "link_peer", link)
    monkeypatch.setattr(manager.engine, "unlink_peer", unlink)
    manager.store.upsert_saved_device(device_id="dev_remote", name="Remote", engine_environment_id="env-remote", local_proxy_port=34567)
    manager.store.enqueue_peer_unlink("env-remote")
    try:
        new = asyncio.create_task(manager.enable_peer_link("dev_remote", manual_connect=True))
        await asyncio.wait_for(linking.wait(), 10)
        old = asyncio.create_task(retry())
        await asyncio.wait_for(retrying.wait(), 10)
        release.set()
        assert (await new)[0] == 200
        await old
        assert not undone
        assert not manager.store.list_pending_peer_unlinks()
        assert manager.store.get_saved_device("dev_remote")["peer_linked"]
    finally:
        release.set()
        await manager.stop()
        manager.close()


@pytest.mark.asyncio
async def test_cancelled_peer_link_waits_for_engine_write_before_unlink(tmp_path, monkeypatch):
    manager = ConnectManager(connect_dir=tmp_path)
    started, release = threading.Event(), threading.Event()
    calls = []

    async def connect(*args, **kwargs):
        return 200, {"environment_id": "env-remote", "proxy_origin": "http://127.0.0.1:9", "credential": "synthetic"}

    def request(method, path, **kwargs):
        if method == "POST":
            started.set()
            assert release.wait(10)
        calls.append(method)
        return {"ok": True}

    monkeypatch.setattr(manager, "connect_or_wait", connect)
    monkeypatch.setattr(manager.engine, "_sync_secret_request", request)
    task = asyncio.create_task(manager.enable_peer_link("dev_remote", manual_connect=True))
    try:
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert calls == ["POST", "DELETE"]
        assert not manager.store.list_pending_peer_unlinks()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await manager.stop()
        manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["not_running", "not_reached", "answer_lost"])
async def test_failed_peer_link_is_undone_only_if_the_engine_was_asked(tmp_path, monkeypatch, failure):
    """엔진에 닿지 못했으면 먼저 있던 위임을 그대로 둔다. 답만 잃었으면 새로 섰을 수 있어 거둔다."""
    undone = []

    async def connect(*args, **kwargs):
        return 200, {"environment_id": "env-remote", "proxy_origin": "http://127.0.0.1:9", "credential": "synthetic"}

    async def unlink(environment):
        undone.append(environment)
        return {"ok": True}

    def fail(*args, **kwargs):
        raise httpx.ConnectError("refused") if failure == "not_reached" else httpx.ReadError("cut")

    manager = ConnectManager(connect_dir=tmp_path, engine=LocalEngineBridge(
        engine_origin_provider=lambda: None if failure == "not_running" else "http://127.0.0.1:9",
        embed_secret_provider=lambda: "s" * 64, unlink_peer_fn=unlink,
    ))
    try:
        monkeypatch.setattr(manager, "connect_or_wait", connect)
        monkeypatch.setattr(httpx.Client, "request", fail)
        manager.store.upsert_saved_device(device_id="dev_remote", name="Remote", engine_environment_id="env-remote", local_proxy_port=34567)
        manager.store.set_peer_linked("dev_remote", True)
        with pytest.raises(ConnectError) as failed:
            await manager.enable_peer_link("dev_remote", manual_connect=True)
        assert failed.value.code == "engine_unreachable"
        asked = failure == "answer_lost"
        assert undone == (["env-remote"] if asked else [])
        assert manager.store.get_saved_device("dev_remote")["peer_linked"] is not asked
        assert not manager.store.list_pending_peer_unlinks()
    finally:
        await manager.stop()
        manager.close()


@pytest.mark.asyncio
async def test_mint_device_thumbprint_and_persistent_revocation_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    captured_mint: list[dict[str, Any]] = []
    engine_online = {"ok": False}
    revoked_calls: list[str] = []

    async def fake_mint(label: str, role: str, ttl_seconds: int, *, device_thumbprint: str | None = None):
        captured_mint.append({"label": label, "role": role, "ttl": ttl_seconds, "device_thumbprint": device_thumbprint})
        return {"credential": "c1", "environmentId": "env-1", "expiresAt": int(time.time()) + ttl_seconds}

    async def fake_revoke(cid_or_jkt: str) -> bool:
        if not engine_online["ok"]:
            raise ConnectError(502, "engine_unreachable", "offline")
        revoked_calls.append(cid_or_jkt)
        return True

    relay_priv, relay_pub = cp.generate_ed25519_keypair()
    relay_issuer = "https://relay.example.test"
    store = ConnectStore(tmp_path / "revoke-persist")
    _, _, host_dev_id = store.get_or_create_device_key()
    dpop_priv, dpop_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(dpop_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    _, client_enc_pub = cp.generate_x25519_keypair()
    enc_b64 = cp.x25519_public_key_to_b64(client_enc_pub)

    store.approve_client(client_jkt=client_jkt, client_device_id="dev_c", client_label="C", client_jwk=client_jwk)
    bridge = LocalEngineBridge(mint_credential_fn=fake_mint, revoke_client_fn=fake_revoke)
    mgr = ConnectManager(store=store, engine=bridge)
    mgr.host_runner._jwks_cache = {"issuer": relay_issuer, "keys": [cp.ed25519_public_jwk(relay_pub, "k1")]}
    mgr.host_runner._jwks_relay_url = relay_issuer
    mgr.host_runner._jwks_fetched_at = time.monotonic()

    try:
        cmint = cp.sign_client_mint_proof(dpop_priv, host_device_id=host_dev_id, client_enc_pub=enc_b64, client_label="C")
        assertion = cp.sign_mint_assertion(
            relay_priv,
            "k1",
            relay_issuer,
            owner_sub="owner-1",
            host_device_id=host_dev_id,
            client_device_id="dev_c",
            client_jkt=client_jkt,
            client_jwk=client_jwk,
            client_label="C",
            client_enc_pub=enc_b64,
            client_mint_proof=cmint,
        )
        res = await mgr.host_runner.process_mint_assertion(assertion, relay_url=relay_issuer, owner_user_id="owner-1")
        assert res["status"] == "minted"
        assert captured_mint[-1]["device_thumbprint"] == client_jkt

        # Revoke while Engine is offline -> persists in pending_revocations & reports pending_engine_revoke=True
        rev = await mgr.revoke_client(client_jkt)
        assert rev["ok"] is True
        assert rev["engine_revoked"] is False
        assert rev["pending_engine_revoke"] is True
        assert len(store.list_pending_revocations()) == 1
        assert mgr.list_clients() == {"clients": [], "revoking": [client_jkt]}

        # When Engine recovers, flush_pending_revocations completes and clears the queue!
        engine_online["ok"] = True
        flushed = await mgr.host_runner.flush_pending_revocations()
        assert flushed == 1
        assert revoked_calls == [client_jkt]
        assert store.list_pending_revocations() == []
        assert mgr.list_clients() == {"clients": [], "revoking": []}
    finally:
        await mgr.stop()
        store.close()


def test_connect_store_https_enforcement_full_url_auth_keying_and_secret_rotation(tmp_path, monkeypatch):
    from backend.connect_store import normalize_relay_url

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    # Plaintext http:// rejected for non-loopback hosts, allowed for loopback only (Codex P1-6)
    with pytest.raises(ValueError):
        normalize_relay_url("http://relay.example.com")
    assert normalize_relay_url("http://127.0.0.1:8787") == "http://127.0.0.1:8787"
    assert normalize_relay_url("https://relay.example.com/a/") == "https://relay.example.com/a"

    store = ConnectStore(tmp_path / "url-keying")
    try:
        store.save_auth("https://relay.example.com/a", {"access_token": "tok-a", "expires_at": 9999999999})
        store.save_auth("https://relay.example.com/b", {"access_token": "tok-b", "expires_at": 9999999999})
        assert store.load_auth("https://relay.example.com/a")["access_token"] == "tok-a"
        assert store.load_auth("https://relay.example.com/b")["access_token"] == "tok-b"
        store.clear_auth("https://relay.example.com/a")
        assert store.load_auth("https://relay.example.com/a") is None
        assert store.load_auth("https://relay.example.com/b")["access_token"] == "tok-b"
    finally:
        store.close()

    # Supervisor tunnel secret rotates on Engine restart (Sec P2-5)
    root = tmp_path / "sup-rot"
    setup_env = {
        "NABLA_CONTROL_PLANE_URL": "http://127.0.0.1:47218",
        "NABLA_CONNECTION_ID": "chat-engine",
        "NABLA_CONNECTION_KEY_FILE": str(root / "config" / "engine" / "connection.key"),
        "NABLA_EMBED_SECRET_FILE": str(root / "config" / "engine" / "embed-secret"),
        "NABLA_APP_ORIGINS": "http://127.0.0.1:47218",
    }
    sup.engine_env(setup_env, "http://127.0.0.1:47218", "i1", root=root, rotate_tunnel_secret=True)
    s1 = sup.get_connect_tunnel_secret(root)
    sup.engine_env(setup_env, "http://127.0.0.1:47218", "i2", root=root, rotate_tunnel_secret=True)
    s2 = sup.get_connect_tunnel_secret(root)
    assert len(s1) == 64 and len(s2) == 64 and s1 != s2


@pytest.mark.asyncio
async def test_non_idempotent_post_not_retried_after_transmit_and_guarded_send(tmp_path, monkeypatch):
    from backend.connect_client import LocalDeviceProxy, _GuardedAsgiSend

    # 1. _GuardedAsgiSend guarantees http.response.start is emitted at most once (Codex P2-3)
    sent_events: list[dict[str, Any]] = []

    async def fake_send(ev):
        sent_events.append(ev)

    g = _GuardedAsgiSend(fake_send)
    await g({"type": "http.response.start", "status": 200, "headers": []})
    await g({"type": "http.response.start", "status": 502, "headers": []})
    await g.send_error_or_cut(502, {"detail": "err"})
    # The answer had begun, so it stays unfinished: ending it would tell the reader that nothing is missing.
    assert sent_events == [{"type": "http.response.start", "status": 200, "headers": []}]

    # 2. Non-idempotent POST failing after transmit over Relay is NOT retried (Codex P2-2)
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "no-retry")
    send_calls = 0

    class _DroppingTunnel:
        is_open = True

        async def ensure_connected(self):
            return None

        def allocate_stream(self):
            q: asyncio.Queue = asyncio.Queue()
            q.put_nowait(None)  # simulate mid-stream disconnect after request sent!
            return 1, q

        def release_stream(self, sid: int, expected_q: Any = None):
            pass

        async def send_frame(self, inner: bytes):
            nonlocal send_calls
            send_calls += 1

    try:
        proxy = LocalDeviceProxy(
            device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
            name="NoRetry",
            expected_environment_id="env-1",
            store=store,
            direct_only=False,
        )
        proxy._relay_tunnel = _DroppingTunnel()  # type: ignore[assignment]
        out_events: list[dict[str, Any]] = []

        async def cap_send(ev):
            out_events.append(ev)

        gs = _GuardedAsgiSend(cap_send)
        await proxy._proxy_http_relay("POST", "/api/mutate", [("Content-Type", "application/json")], b"{}", gs)
        # Only 1 attempt (HEAD + BODY + END = 3 frames, NOT 6!)
        assert send_calls == 3
        assert sum(1 for e in out_events if e["type"] == "http.response.start") == 1
        assert out_events[0]["status"] == 502
    finally:
        store.close()


# ── 8. v2 Audit Remediation Regression Tests (P1-1, P1-2, P1-3, P1-4, P2-2, P3-2, P3-5) ─


def _make_self_signed_loopback_tls(tmp_path: Path) -> tuple[Path, Path, Any]:
    import datetime
    import ipaddress
    import ssl
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "direct-cert.pem"
    key_path = tmp_path / "direct-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ctx = ssl.create_default_context(cafile=str(cert_path))
    return cert_path, key_path, ctx


@pytest.mark.asyncio
async def test_v2_p1_1_direct_transport_auth_tls_loopback_and_config_generation_race(tmp_path, monkeypatch):
    import threading
    import uvicorn
    from backend import loopback_peer
    from backend.connect_client import LocalDeviceProxy

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    env_id = "env-v2-p1-1"
    sig_priv, sig_pub = cp.generate_ed25519_keypair()
    sig_pub_b64 = cp.ed25519_public_key_to_b64(sig_pub)
    store = ConnectStore(tmp_path / "p1-1-store")

    try:
        # 1. Non-loopback cleartext http:// LAN endpoint MUST fail closed (direct_tls_required on direct_only)
        proxy_clear = LocalDeviceProxy(
            device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
            name="CleartextLAN",
            expected_environment_id=env_id,
            store=store,
            engine_signing_public_key=sig_pub_b64,
            direct_endpoints=["http://192.168.50.10:43773"],
            prefer_direct=True,
            direct_only=True,
        )
        assert await proxy_clear.probe_direct_endpoints() is None
        with pytest.raises(ConnectError) as exc_tls:
            await proxy_clear.select_transport(force_direct_probe=True)
        assert exc_tls.value.status == 502 and exc_tls.value.code == "direct_tls_required"

        # Even if active_direct_origin were somehow set to non-loopback http://, forwarding refuses!
        from backend.connect_client import _GuardedAsgiSend

        async def _noop_send(_ev):
            pass

        with pytest.raises(ConnectError) as exc_fwd:
            await proxy_clear._proxy_http_direct(
                "http://192.168.50.10:43773", "GET", "/api/echo", [], b"", _GuardedAsgiSend(_noop_send)
            )
        assert exc_fwd.value.code == "direct_tls_required"

        # 2. Verified HTTPS/WSS Direct endpoint with TLS cert + Ed25519 directProof works end-to-end!
        cert_path, key_path, ssl_ctx = _make_self_signed_loopback_tls(tmp_path)
        tls_port = _free_port()
        tls_app, _ = _build_mock_engine_app(
            environment_id=env_id, expected_tunnel_secret="f" * 64, signing_priv=sig_priv
        )
        tls_cfg = uvicorn.Config(
            tls_app,
            host="127.0.0.1",
            port=tls_port,
            log_level="error",
            ssl_certfile=str(cert_path),
            ssl_keyfile=str(key_path),
        )
        tls_srv = uvicorn.Server(tls_cfg)
        tls_srv.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        t_thread = threading.Thread(target=tls_srv.run, args=(_free_ports.kept(tls_port),), daemon=True)
        t_thread.start()
        deadline = time.monotonic() + 5.0
        while not tls_srv.started and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert tls_srv.started

        https_origin = f"https://127.0.0.1:{tls_port}"
        proxy_tls = LocalDeviceProxy(
            device_id="dev_bbbbbbbbbbbbbbbbbbbbbbbbbb",
            name="TlsDirect",
            expected_environment_id=env_id,
            store=store,
            engine_signing_public_key=sig_pub_b64,
            direct_endpoints=[https_origin],
            prefer_direct=True,
            direct_only=True,
            direct_ssl_context=ssl_ctx,
        )
        try:
            await proxy_tls.start()
            assert await proxy_tls.select_transport(force_direct_probe=True) == "direct_lan"
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                r_tls = await http.get(f"{proxy_tls.origin}/api/echo?q=https-direct")
                assert r_tls.status_code == 200 and r_tls.json()["q"] == "https-direct"
            async with websockets.connect(f"ws://127.0.0.1:{proxy_tls.port}/ws", proxy=None) as ws:
                await ws.send("tls-ws")
                assert await asyncio.wait_for(ws.recv(), timeout=3.0) == "echo:tls-ws"
        finally:
            await proxy_tls.stop()
            tls_srv.should_exit = True
            t_thread.join(timeout=5.0)

        # 3. Loopback Direct enforces owned_by_me on HTTP & WS forwarding (REAL production validator); config_generation discards stale probe!
        lb_port = _free_port()
        lb_app, _ = _build_mock_engine_app(
            environment_id=env_id, expected_tunnel_secret="f" * 64, signing_priv=sig_priv
        )
        with _LiveUvicorn(lb_app, lb_port) as lb_srv:
            proxy_lb = LocalDeviceProxy(
                device_id="dev_cccccccccccccccccccccccccc",
                name="LoopbackDirect",
                expected_environment_id=env_id,
                store=store,
                engine_signing_public_key=sig_pub_b64,
                direct_endpoints=[lb_srv.http_url],
                prefer_direct=True,
                direct_only=True,
            )
            await proxy_lb.start()
            try:
                assert await proxy_lb.select_transport(force_direct_probe=True) == "direct_lan"
                # Deny OS peer ownership -> BOTH HTTP and WS direct forwarding MUST fail closed!
                monkeypatch.setattr(loopback_peer, "owned_by_me", lambda _sock: False)
                async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                    r_denied = await http.get(f"{proxy_lb.origin}/api/echo?q=denied")
                    assert r_denied.status_code == 502
                with pytest.raises(Exception):
                    async with websockets.connect(f"ws://127.0.0.1:{proxy_lb.port}/ws", proxy=None) as ws_denied:
                        await asyncio.wait_for(ws_denied.recv(), timeout=2.0)

                # Restore peer ownership and verify config_generation race discards stale in-flight probe!
                monkeypatch.setattr(loopback_peer, "owned_by_me", lambda _sock: True)
                proxy_race = LocalDeviceProxy(
                    device_id="dev_dddddddddddddddddddddddddd",
                    name="RaceProxy",
                    expected_environment_id=env_id,
                    store=store,
                    engine_signing_public_key=sig_pub_b64,
                    direct_endpoints=[lb_srv.http_url],
                    prefer_direct=True,
                    direct_only=False,
                )
                probe_started = asyncio.Event()
                release_probe = asyncio.Event()
                orig_probe = proxy_race._probe_direct_endpoints_detailed

                async def slow_probe():
                    probe_started.set()
                    await release_probe.wait()
                    return (lb_srv.http_url, "direct_lan"), None

                proxy_race._probe_direct_endpoints_detailed = slow_probe  # type: ignore[method-assign]
                proxy_race.transport = "relay_e2ee"

                async def run_one_reprobe():
                    async with proxy_race._route_lock:
                        gen = proxy_race._config_generation
                    direct, _ = await proxy_race._probe_direct_endpoints_detailed()
                    if direct is not None:
                        async with proxy_race._route_lock:
                            if (
                                not proxy_race._stopped
                                and proxy_race._config_generation == gen
                                and proxy_race.transport == "relay_e2ee"
                                and proxy_race.prefer_direct
                                and proxy_race._origin_allowed_in_current_endpoints(direct[0])
                            ):
                                proxy_race.active_direct_origin, proxy_race.transport = direct

                task = asyncio.create_task(run_one_reprobe())
                await probe_started.wait()
                # User disables prefer_direct while probe is in flight!
                proxy_race.update_endpoints(prefer_direct=False)
                release_probe.set()
                await task
                assert proxy_race.active_direct_origin is None
                assert proxy_race.transport == "relay_e2ee"
                _ = orig_probe
            finally:
                await proxy_lb.stop()
    finally:
        store.close()


@pytest.mark.asyncio
async def test_v2_p1_2_host_tunnel_recloses_capability_gate_on_engine_swap(tmp_path, monkeypatch):
    from backend.connect_client import _HostHttpStream, _HostTunnelSession, _HostWsStream

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    patched = {"ok": True}
    eng_port = _free_port()
    eng_app, _ = _build_mock_engine_app(environment_id="env-swap", expected_tunnel_secret="a" * 64)

    async def dynamic_connect_info() -> dict[str, Any]:
        if patched["ok"]:
            return {"environmentId": "env-swap", "connectProtocolVersion": 1}
        return {"environmentId": "env-swap"}  # unpatched / downgraded Engine!

    store = ConnectStore(tmp_path / "p1-2-swap")
    bridge = LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{eng_port}",
        tunnel_secret_provider=lambda: "a" * 64,
        connect_info_fn=dynamic_connect_info,
    )
    mgr = ConnectManager(store=store, engine=bridge)
    sent_frames: list[tuple[int, int, bytes]] = []

    async def cap_enc(_sess, inner: bytes):
        sent_frames.append(cp.decode_inner_frame(inner))

    mgr.host_runner._send_session_encrypted = cap_enc  # type: ignore[method-assign]
    sess = _HostTunnelSession(session_uuid=b"\x11" * 16, client_jkt="jkt-swap", handshake_done=True)

    try:
        with _LiveUvicorn(eng_app, eng_port):
            # 1. Patched Engine succeeds
            hs1 = _HostHttpStream(method="GET", path="/api/echo?q=ok", headers=[])
            sess.http_streams[1] = hs1
            await mgr.host_runner._forward_http_stream(sess, 1, hs1)
            assert any(sid == 1 and op == cp.OP_HTTP_RES_END for sid, op, _ in sent_frames)

            # 2. Engine swaps/downgrades to unpatched build -> HTTP forwarding FAILS CLOSED!
            patched["ok"] = False
            sent_frames.clear()
            hs2 = _HostHttpStream(method="GET", path="/api/echo?q=blocked", headers=[])
            sess.http_streams[2] = hs2
            await mgr.host_runner._forward_http_stream(sess, 2, hs2)
            assert any(
                sid == 2 and op == cp.OP_STREAM_RST and cp.decode_json_payload(p).get("code") == "engine_connect_unsupported"
                for sid, op, p in sent_frames
            )

            # 3. WS forwarding ALSO FAILS CLOSED against downgraded Engine!
            sent_frames.clear()
            ws_s = _HostWsStream()
            sess.ws_streams[3] = ws_s
            await mgr.host_runner._open_and_bridge_ws(sess, 3, ws_s, "/ws", [], [])
            assert any(
                sid == 3 and op == cp.OP_WS_OPEN_ERR and cp.decode_json_payload(p).get("reason") == "engine_connect_unsupported"
                for sid, op, p in sent_frames
            )
    finally:
        await mgr.stop()
        store.close()


@pytest.mark.asyncio
async def test_v2_p1_3_atomic_revoke_and_offline_engine_ready_flush(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    dpop_priv, dpop_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(dpop_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)

    # 1. revoke_client_atomic deletes approved_clients AND inserts pending_revocations atomically
    store = ConnectStore(tmp_path / "p1-3-atomic")
    store.approve_client(
        client_jkt=client_jkt,
        client_device_id="dev_c",
        client_label="OfflineClient",
        client_jwk=client_jwk,
        engine_client_id="eng-cid-1",
    )
    deleted = store.revoke_client_atomic(client_jkt)
    assert deleted is not None and deleted["engine_client_id"] == "eng-cid-1"
    assert store.is_client_approved(client_jkt) is False
    pend = store.get_pending_revocation(client_jkt)
    assert pend is not None and pend["engine_client_id"] == "eng-cid-1"

    # 2. With ZERO Relay auth and host_enabled=False, local Engine-ready signal drains pending_revocations!
    dpop_priv2, dpop_pub2 = cp.generate_dpop_keypair()
    jwk2 = cp.dpop_public_jwk(dpop_pub2)
    jkt2 = cp.compute_dpop_jkt(jwk2)
    store.approve_client(client_jkt=jkt2, client_device_id="dev_c2", client_label="DirectClient", client_jwk=jwk2)

    engine_online = {"ok": False}
    revoked_ids: list[str] = []

    async def fake_revoke(cid_or_jkt: str) -> bool:
        if not engine_online["ok"]:
            raise ConnectError(502, "engine_unreachable", "engine offline")
        revoked_ids.append(cid_or_jkt)
        return True

    bridge = LocalEngineBridge(revoke_client_fn=fake_revoke)
    mgr = ConnectManager(store=store, engine=bridge, revocation_flush_interval_s=10.0)
    try:
        assert store.get_settings()["host_enabled"] is False
        assert store.load_auth(store.get_settings()["relay_url"]) is None
        res = await mgr.revoke_client(jkt2)
        assert res["ok"] is True and res["pending_engine_revoke"] is True
        assert store.get_pending_revocation(jkt2)["attempts"] >= 1

        # Engine comes back online -> supervisor ready hook wakes Relay-independent flusher immediately!
        engine_online["ok"] = True
        mgr.notify_engine_ready()
        deadline = time.monotonic() + 3.0
        while store.list_pending_revocations() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert store.list_pending_revocations() == []
        assert jkt2 in revoked_ids
    finally:
        await mgr.stop()
        store.close()


@pytest.mark.asyncio
async def test_v2_p1_4_host_body_budget_stream_identity_dup_session_mint_cap_and_client_queue_isolation(
    tmp_path, monkeypatch
):
    from backend.connect_client import _ClientRelayTunnel, _HostHttpStream, _HostTunnelSession

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "p1-4-store")
    eng_port = _free_port()

    # Slow Engine endpoint so we can observe buffered_body_bytes WHILE upstream request is in flight!
    request_arrived = threading.Event()
    release_response: dict[str, Any] = {}
    slow_app = FastAPI()

    @slow_app.post("/api/slow")
    async def slow_post(request: Request):
        _ = await request.body()
        ev = asyncio.Event()
        release_response["loop"] = asyncio.get_running_loop()
        release_response["event"] = ev
        request_arrived.set()
        await ev.wait()
        return {"ok": True}

    def _release_slow() -> None:
        loop = release_response.get("loop")
        ev = release_response.get("event")
        if loop is not None and ev is not None and not loop.is_closed():
            loop.call_soon_threadsafe(ev.set)

    async def _wait_arrived() -> None:
        deadline = time.monotonic() + 5.0
        while not request_arrived.is_set():
            assert time.monotonic() < deadline, "slow_post did not receive request"
            await asyncio.sleep(0.01)

    async def ok_info() -> dict[str, Any]:
        return {"environmentId": "env-p1-4", "connectProtocolVersion": 1}

    bridge = LocalEngineBridge(
        engine_origin_provider=lambda: f"http://127.0.0.1:{eng_port}",
        tunnel_secret_provider=lambda: "b" * 64,
        connect_info_fn=ok_info,
    )
    mgr = ConnectManager(store=store, engine=bridge)
    sent_json: list[dict[str, Any]] = []

    async def cap_json(payload):
        sent_json.append(dict(payload))

    async def cap_enc(_sess, _inner: bytes):
        pass

    mgr.host_runner._ws_send_json = cap_json  # type: ignore[method-assign]
    mgr.host_runner._send_session_encrypted = cap_enc  # type: ignore[method-assign]

    try:
        with _LiveUvicorn(slow_app, eng_port):
            try:
                # (a) Host body budget stays reserved throughout upstream HTTP forwarding & drops to 0 in finally:
                sess = _HostTunnelSession(session_uuid=b"\x44" * 16, client_jkt="jkt-1", handshake_done=True)
                payload_bytes = b"x" * 65536
                hs = _HostHttpStream(method="POST", path="/api/slow", headers=[], body_chunks=[payload_bytes], body_bytes=len(payload_bytes), ended=True)
                sess.http_streams[1] = hs
                sess.buffered_body_bytes = len(payload_bytes)
                fwd_task = asyncio.create_task(mgr.host_runner._forward_http_stream(sess, 1, hs))
                await _wait_arrived()
                assert sess.buffered_body_bytes == len(payload_bytes)
                _release_slow()
                await fwd_task
                assert sess.buffered_body_bytes == 0

                # (b) Stream identity pop: cancelling slow stream 1 must NOT evict a newly inserted stream 1!
                request_arrived.clear()
                release_response.clear()
                hs_old = _HostHttpStream(method="POST", path="/api/slow", headers=[], body_chunks=[b"abc"], body_bytes=3, ended=True)
                sess.http_streams[1] = hs_old
                sess.buffered_body_bytes = 3
                hs_old.task = asyncio.create_task(mgr.host_runner._forward_http_stream(sess, 1, hs_old))
                await _wait_arrived()
                # Simulate OP_STREAM_RST popping old stream and immediately reusing stream_id=1
                sess.http_streams.pop(1, None)
                hs_new = _HostHttpStream(method="GET", path="/api/new", headers=[])
                sess.http_streams[1] = hs_new
                hs_old.task.cancel()
                await asyncio.gather(hs_old.task, return_exceptions=True)
                assert sess.http_streams.get(1) is hs_new
                assert sess.buffered_body_bytes == 0
            finally:
                _release_slow()

            # (c) Duplicate session_open closes prior active session cleanly instead of leaking/overwriting!
            dpop_priv, dpop_pub = cp.generate_dpop_keypair()
            jwk = cp.dpop_public_jwk(dpop_pub)
            jkt = cp.compute_dpop_jkt(jwk)
            store.approve_client(client_jkt=jkt, client_device_id="c1", client_label="C1", client_jwk=jwk)
            dup_uuid = b"\x55" * 16
            mgr.host_runner._sessions[dup_uuid] = _HostTunnelSession(session_uuid=dup_uuid, client_jkt=jkt)
            await mgr.host_runner._handle_control_json(
                {"type": "session_open", "session_id": dup_uuid.hex(), "client_jkt": jkt},
                relay_url="https://relay.example.test",
                owner_user_id="owner-1",
            )
            assert dup_uuid not in mgr.host_runner._sessions
            assert any(m.get("type") == "session_close" and m.get("reason") == "duplicate_session_open" for m in sent_json)

            # (d) Concurrent mint_request cap of 8 returns mint_busy on 9th!
            mint_gate = asyncio.Event()

            async def slow_mint(*_args, **_kwargs):
                await mint_gate.wait()
                return {"status": "approval_denied"}

            mgr.host_runner.process_mint_assertion = slow_mint  # type: ignore[method-assign]
            sent_json.clear()
            for i in range(8):
                await mgr.host_runner._handle_control_json(
                    {"type": "mint_request", "req_id": f"r{i}", "assertion": "tok"},
                    relay_url="https://relay.example.test",
                    owner_user_id="owner-1",
                )
            await mgr.host_runner._handle_control_json(
                {"type": "mint_request", "req_id": "r-overflow", "assertion": "tok"},
                relay_url="https://relay.example.test",
                owner_user_id="owner-1",
            )
            assert any(m.get("req_id") == "r-overflow" and m.get("code") == "mint_busy" for m in sent_json)
            mint_gate.set()
            await asyncio.sleep(0.05)

            # (e) Client _ClientRelayTunnel aggregate byte budget resets ONLY overflowing stream without HOL stall!
            host_priv, host_pub = cp.generate_ed25519_keypair()
            host_dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
            c_eph, c_hs = cp.client_start_handshake(jkt)
            h_hs, h_cipher, _ = cp.host_complete_handshake(
                c_hs.encode(), host_device_id=host_dev_id, host_identity_priv=host_priv
            )
            c_cipher = cp.client_finish_handshake(
                h_hs.encode(),
                client_eph_priv=c_eph,
                client_hs=c_hs,
                host_device_id=host_dev_id,
                host_public_key_ed25519=cp.ed25519_public_key_to_b64(host_pub),
            )
            tunnel = _ClientRelayTunnel(
                relay_url="https://relay.example.test",
                host_device_id=host_dev_id,
                host_public_key_ed25519=cp.ed25519_public_key_to_b64(host_pub),
                store=store,
                get_access_token=lambda: asyncio.sleep(0, result="tok"),
                max_session_buffered_bytes=2048,
                max_stream_queue_items=4,
            )
            sid_slow, q_slow = tunnel.allocate_stream()
            sid_fast, q_fast = tunnel.allocate_stream()
            sent_by_client: list[bytes] = []

            class _FakeClientWs:
                def __init__(self, frames: list[bytes]):
                    self._frames = frames

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    await asyncio.sleep(0)
                    if not self._frames:
                        await asyncio.sleep(0.02)
                        raise StopAsyncIteration
                    return self._frames.pop(0)

                async def send(self, data: bytes):
                    sent_by_client.append(data)

                async def close(self):
                    pass

            # Push 3 x 1024B to sid_slow (3rd exceeds 2048B budget -> resets ONLY sid_slow),
            # then push healthy frame to sid_fast -> MUST arrive without blocking!
            frames = [
                h_cipher.encrypt(cp.encode_inner_frame(sid_slow, cp.OP_HTTP_RES_BODY, b"A" * 1024)),
                h_cipher.encrypt(cp.encode_inner_frame(sid_slow, cp.OP_HTTP_RES_BODY, b"B" * 1024)),
                h_cipher.encrypt(cp.encode_inner_frame(sid_slow, cp.OP_HTTP_RES_BODY, b"C" * 1024)),
                h_cipher.encrypt(cp.encode_inner_frame(sid_fast, cp.OP_HTTP_RES_BODY, b"healthy")),
            ]
            fake_ws = _FakeClientWs(frames)
            tunnel._ws = fake_ws
            tunnel._cipher = c_cipher
            await tunnel._read_loop(fake_ws, c_cipher)
            await asyncio.sleep(0.02)

            slow_item = await q_slow.get()
            assert slow_item is not None and slow_item[0] == cp.OP_STREAM_RST
            assert cp.decode_json_payload(slow_item[1])["code"] == "stream_buffer_overflow"
            fast_item = await q_fast.get()
            assert fast_item == (cp.OP_HTTP_RES_BODY, b"healthy")
            assert tunnel._buffered_recv_bytes == 0
            assert sent_by_client  # Client sent OP_STREAM_RST upstream for sid_slow
    finally:
        await mgr.stop()
        store.close()


@pytest.mark.asyncio
async def test_v2_p2_2_idempotency_key_does_not_enable_post_transmit_retry(tmp_path, monkeypatch):
    from backend.connect_client import LocalDeviceProxy, _GuardedAsgiSend, _is_retryable_method

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    assert _is_retryable_method("GET") is True
    assert _is_retryable_method("HEAD") is True
    assert _is_retryable_method("OPTIONS") is True
    assert _is_retryable_method("POST") is False
    assert _is_retryable_method("PUT") is False
    assert _is_retryable_method("DELETE") is False

    store = ConnectStore(tmp_path / "p2-2-idem")
    send_calls = 0

    class _DroppingTunnel:
        is_open = True

        async def ensure_connected(self):
            return None

        def allocate_stream(self):
            q: asyncio.Queue = asyncio.Queue()
            q.put_nowait(None)
            return 1, q

        def release_stream(self, sid: int, expected_q: Any = None):
            pass

        async def send_frame(self, inner: bytes):
            nonlocal send_calls
            send_calls += 1

    try:
        proxy = LocalDeviceProxy(
            device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
            name="NoIdemRetry",
            expected_environment_id="env-1",
            store=store,
            direct_only=False,
        )
        proxy._relay_tunnel = _DroppingTunnel()  # type: ignore[assignment]
        out_events: list[dict[str, Any]] = []

        async def cap_send(ev):
            out_events.append(ev)

        # POST WITH Idempotency-Key MUST NOT retry after transmission over Relay!
        gs = _GuardedAsgiSend(cap_send)
        await proxy._proxy_http_relay(
            "POST",
            "/api/mutate",
            [("Content-Type", "application/json"), ("Idempotency-Key", "idem-12345")],
            b"{}",
            gs,
        )
        assert send_calls == 3  # 1 attempt only (HEAD + BODY + END), NEVER 6!
        assert out_events[0]["status"] == 502

        # POST WITH Idempotency-Key failing with ReadError over Direct MUST NOT fail over to Relay!
        proxy.active_direct_origin = "http://127.0.0.1:49999"
        relay_invoked = {"called": False}

        async def fail_read(*_args, **_kwargs):
            raise httpx.ReadError("dropped after transmit")

        async def trap_relay(*_args, **_kwargs):
            relay_invoked["called"] = True

        proxy._proxy_http_direct = fail_read  # type: ignore[method-assign]
        proxy._proxy_http_relay = trap_relay  # type: ignore[method-assign]
        direct_events: list[dict[str, Any]] = []

        async def fake_receive():
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def cap_direct_send(ev):
            direct_events.append(ev)

        await proxy._handle_http(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/mutate",
                "query_string": b"",
                "headers": [(b"idempotency-key", b"idem-67890")],
            },
            fake_receive,
            cap_direct_send,
        )
        assert relay_invoked["called"] is False
        assert direct_events[0]["status"] == 502
    finally:
        store.close()


@pytest.mark.asyncio
async def test_v2_p3_2_and_p3_5_delete_quotes_id_and_host_rejects_spoofed_client_label(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    captured_paths: list[str] = []

    def transport_handler(request: httpx.Request) -> httpx.Response:
        captured_paths.append(request.url.raw_path.decode("ascii"))
        return httpx.Response(200, json={"ok": True})

    store = ConnectStore(tmp_path / "p3-5-store")
    relay_url = "https://relay.example.test"
    store.update_settings({"relay_url": relay_url})
    store.save_auth(relay_url, {"access_token": "tok-1", "expires_at": int(time.time()) + 3600})
    mgr = ConnectManager(store=store, relay_http_transport=httpx.MockTransport(transport_handler))
    try:
        # P3-5a: delete_device URL-encodes device_id
        await mgr.delete_device("dev/../../other")
        assert captured_paths == ["/v1/devices/dev%2F..%2F..%2Fother"]

        # P3-5b: Compromised Relay spoofing client_label in Mint Assertion is rejected by Host!
        relay_priv, relay_pub = cp.generate_ed25519_keypair()
        _, _, host_dev_id = store.get_or_create_device_key()
        dpop_priv, dpop_pub = cp.generate_dpop_keypair()
        jwk = cp.dpop_public_jwk(dpop_pub)
        jkt = cp.compute_dpop_jkt(jwk)
        _, enc_pub = cp.generate_x25519_keypair()
        enc_b64 = cp.x25519_public_key_to_b64(enc_pub)

        mgr.host_runner._jwks_cache = {"issuer": relay_url, "keys": [cp.ed25519_public_jwk(relay_pub, "k1")]}
        mgr.host_runner._jwks_relay_url = relay_url
        mgr.host_runner._jwks_fetched_at = time.monotonic()

        legit_proof = cp.sign_client_mint_proof(
            dpop_priv, host_device_id=host_dev_id, client_enc_pub=enc_b64, client_label="My Real Laptop"
        )
        tampered_label_assertion = cp.sign_mint_assertion(
            relay_priv,
            "k1",
            relay_url,
            owner_sub="owner-1",
            host_device_id=host_dev_id,
            client_device_id="dev_c",
            client_jkt=jkt,
            client_jwk=jwk,
            client_label="Trusted Admin Computer",
            client_enc_pub=enc_b64,
            client_mint_proof=legit_proof,
        )
        with pytest.raises(cp.MintAssertionError) as exc_lbl:
            await mgr.host_runner.process_mint_assertion(
                tampered_label_assertion, relay_url=relay_url, owner_user_id="owner-1"
            )
        assert exc_lbl.value.code == "client_proof_mismatch"
    finally:
        await mgr.stop()
        store.close()


# ── 9. Codex v3 & Security v3 Regression Tests (P1-2, P1-3, P1-4, Sec P3-1/P3-3) ─


@pytest.mark.asyncio
async def test_codex_p1_2_engine_swap_toctou_and_loopback_pid_pinning(tmp_path, monkeypatch):
    import os

    from backend import loopback_peer
    from backend.connect_client import VerifiedEngineTarget, _HostHttpStream, _HostTunnelSession, _HostWsStream

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    eng1_port = _free_port()
    eng2_port = _free_port()
    eng1_app, eng1_state = _build_mock_engine_app(environment_id="env-eng-1", expected_tunnel_secret="1" * 64)
    eng2_app, eng2_state = _build_mock_engine_app(environment_id="env-eng-2", expected_tunnel_secret="2" * 64)

    live_state: dict[str, Any] = {
        "origin": f"http://127.0.0.1:{eng1_port}",
        "secret": "1" * 64,
        "pid": os.getpid(),
        "instance": "inst-1",
        "swap_during_probe": False,
    }
    probe_started = asyncio.Event()
    release_probe = asyncio.Event()

    async def dynamic_info() -> dict[str, Any]:
        if live_state["swap_during_probe"]:
            probe_started.set()
            await release_probe.wait()
        return {"environmentId": "env-eng-1", "connectProtocolVersion": 1}

    store = ConnectStore(tmp_path / "codex-p1-2")
    bridge = LocalEngineBridge(
        engine_origin_provider=lambda: live_state["origin"],
        engine_pid_provider=lambda: live_state["pid"],
        engine_instance_provider=lambda: live_state["instance"],
        tunnel_secret_provider=lambda: live_state["secret"],
        connect_info_fn=dynamic_info,
    )
    mgr = ConnectManager(store=store, engine=bridge)
    sent_frames: list[tuple[int, int, bytes]] = []

    async def cap_enc(_sess, inner: bytes):
        sent_frames.append(cp.decode_inner_frame(inner))

    mgr.host_runner._send_session_encrypted = cap_enc  # type: ignore[method-assign]
    sess = _HostTunnelSession(session_uuid=b"\x22" * 16, client_jkt="jkt-toctou", handshake_done=True)

    try:
        with _LiveUvicorn(eng1_app, eng1_port), _LiveUvicorn(eng2_app, eng2_port):
            # 1. Swap MID-VERIFICATION (origin/secret/pid rotates while /api/nabla/connect-info awaits):
            #    MUST reject with engine_rotated_during_verification and NEVER cache or hit eng2!
            live_state["swap_during_probe"] = True
            verify_task = asyncio.create_task(mgr.host_runner._ensure_engine_connect_verified())
            await asyncio.wait_for(probe_started.wait(), timeout=3.0)
            live_state["origin"] = f"http://127.0.0.1:{eng2_port}"
            live_state["secret"] = "2" * 64
            live_state["instance"] = "inst-2"
            release_probe.set()
            with pytest.raises(ConnectError) as exc_mid:
                await verify_task
            assert exc_mid.value.code == "engine_rotated_during_verification"
            assert mgr.host_runner._verified_engine_target is None

            # 2. Swap BETWEEN verification & forwarding: _forward_http_stream & _open_and_bridge_ws MUST reject fail-closed!
            live_state["swap_during_probe"] = False
            live_state["origin"] = f"http://127.0.0.1:{eng1_port}"
            live_state["secret"] = "1" * 64
            live_state["instance"] = "inst-1"
            target = await mgr.host_runner._ensure_engine_connect_verified()
            assert isinstance(target, VerifiedEngineTarget)
            assert target.origin == f"http://127.0.0.1:{eng1_port}"
            assert target.tunnel_secret == "1" * 64
            assert target.engine_pid == os.getpid()

            # Simulate Engine swap right after _ensure_engine_connect_verified() returns target!
            async def returning_stale_target() -> VerifiedEngineTarget:
                live_state["origin"] = f"http://127.0.0.1:{eng2_port}"
                live_state["secret"] = "2" * 64
                live_state["instance"] = "inst-2"
                return target

            orig_verify = mgr.host_runner._ensure_engine_connect_verified
            mgr.host_runner._ensure_engine_connect_verified = returning_stale_target  # type: ignore[method-assign]
            try:
                sent_frames.clear()
                hs_swap = _HostHttpStream(method="GET", path="/api/echo?q=toctou", headers=[])
                sess.http_streams[10] = hs_swap
                await mgr.host_runner._forward_http_stream(sess, 10, hs_swap)
                assert any(
                    sid == 10 and op == cp.OP_STREAM_RST and cp.decode_json_payload(p).get("code") == "engine_rotated_during_verification"
                    for sid, op, p in sent_frames
                )
                assert eng2_state["tunnel_hits"] == 0

                sent_frames.clear()
                ws_swap = _HostWsStream()
                sess.ws_streams[11] = ws_swap
                await mgr.host_runner._open_and_bridge_ws(sess, 11, ws_swap, "/ws", [], [])
                assert any(
                    sid == 11 and op == cp.OP_WS_OPEN_ERR and cp.decode_json_payload(p).get("reason") == "engine_rotated_during_verification"
                    for sid, op, p in sent_frames
                )
            finally:
                mgr.host_runner._ensure_engine_connect_verified = orig_verify  # type: ignore[method-assign]

            # 3. Mismatched loopback peer PID MUST reject BOTH HTTP and WS BEFORE writing tunnel secret!
            live_state["origin"] = f"http://127.0.0.1:{eng1_port}"
            live_state["secret"] = "1" * 64
            live_state["instance"] = "inst-pid-test"
            live_state["pid"] = os.getpid() + 999999  # Different PID from live server!
            monkeypatch.setattr(loopback_peer, "owned_by_me", lambda _sock: True)
            monkeypatch.setattr(loopback_peer, "peer_pid", lambda _sock: os.getpid())
            mgr.host_runner.invalidate_engine_verification()
            eng1_hits_before = eng1_state["tunnel_hits"]

            sent_frames.clear()
            hs_pid = _HostHttpStream(method="GET", path="/api/echo?q=wrong-pid", headers=[])
            sess.http_streams[12] = hs_pid
            await mgr.host_runner._forward_http_stream(sess, 12, hs_pid)
            assert any(
                sid == 12 and op == cp.OP_STREAM_RST and cp.decode_json_payload(p).get("code") == "engine_unverified"
                for sid, op, p in sent_frames
            )
            assert eng1_state["tunnel_hits"] == eng1_hits_before

            sent_frames.clear()
            ws_pid = _HostWsStream()
            sess.ws_streams[13] = ws_pid
            await mgr.host_runner._open_and_bridge_ws(sess, 13, ws_pid, "/ws", [], [])
            assert any(
                sid == 13 and op == cp.OP_WS_OPEN_ERR and cp.decode_json_payload(p).get("reason") == "engine_unverified"
                for sid, op, p in sent_frames
            )

            # Matching PID succeeds cleanly!
            live_state["pid"] = os.getpid()
            mgr.host_runner.invalidate_engine_verification()
            sent_frames.clear()
            hs_ok = _HostHttpStream(method="GET", path="/api/echo?q=right-pid", headers=[])
            sess.http_streams[14] = hs_ok
            await mgr.host_runner._forward_http_stream(sess, 14, hs_ok)
            assert any(sid == 14 and op == cp.OP_HTTP_RES_END for sid, op, _ in sent_frames)
            assert eng1_state["tunnel_hits"] == eng1_hits_before + 1
    finally:
        await mgr.stop()
        store.close()


@pytest.mark.asyncio
async def test_codex_p1_3_mint_vs_revoke_serialization_and_post_mint_recheck(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "codex-p1-3")
    relay_priv, relay_pub = cp.generate_ed25519_keypair()
    relay_url = "https://relay.example.test"
    _, _, host_dev_id = store.get_or_create_device_key()

    dpop_priv, dpop_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(dpop_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    _, enc_pub = cp.generate_x25519_keypair()
    enc_b64 = cp.x25519_public_key_to_b64(enc_pub)

    def make_assertion(jti_suffix: str) -> str:
        proof = cp.sign_client_mint_proof(
            dpop_priv,
            host_device_id=host_dev_id,
            client_enc_pub=enc_b64,
            client_label="RaceLaptop",
            jti=f"cmint-race-{jti_suffix}",
        )
        return cp.sign_mint_assertion(
            relay_priv,
            "k-race",
            relay_url,
            owner_sub="owner-1",
            host_device_id=host_dev_id,
            client_device_id="dev_race_client",
            client_jkt=client_jkt,
            client_jwk=client_jwk,
            client_label="RaceLaptop",
            client_enc_pub=enc_b64,
            client_mint_proof=proof,
            jti=f"mint-race-{jti_suffix}",
        )

    active_engine_creds: set[str] = set()
    mint_entered = asyncio.Event()
    release_mint = asyncio.Event()
    out_of_band_revoke_during_mint = {"trigger": False}
    mint_seq = 0

    async def fake_mint(label: str, role: str, ttl_seconds: int, device_thumbprint: str | None = None) -> dict[str, Any]:
        nonlocal mint_seq
        mint_seq += 1
        cid = f"eng-client-{mint_seq}"
        mint_entered.set()
        await release_mint.wait()
        active_engine_creds.add(cid)
        if out_of_band_revoke_during_mint["trigger"]:
            # Simulate an out-of-band DB revocation occurring while Engine mint was in flight!
            store.revoke_client_atomic(client_jkt)
        return {
            "credential": f"cred-{mint_seq}",
            "environmentId": "env-race",
            "expiresAt": int(time.time()) + ttl_seconds,
            "clientId": cid,
        }

    async def fake_revoke(cid_or_jkt: str) -> bool:
        if cid_or_jkt in active_engine_creds:
            active_engine_creds.discard(cid_or_jkt)
        else:
            active_engine_creds.clear()
        return True

    bridge = LocalEngineBridge(mint_credential_fn=fake_mint, revoke_client_fn=fake_revoke)
    mgr = ConnectManager(store=store, engine=bridge)
    mgr.host_runner._jwks_cache = {"issuer": relay_url, "keys": [cp.ed25519_public_jwk(relay_pub, "k-race")]}
    mgr.host_runner._jwks_relay_url = relay_url
    mgr.host_runner._jwks_fetched_at = time.monotonic()

    try:
        # Scenario A: In-flight mint races with concurrent revoke_client(client_jkt)
        store.approve_client(
            client_jkt=client_jkt,
            client_device_id="dev_race_client",
            client_label="RaceLaptop",
            client_jwk=client_jwk,
        )
        mint_task = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_assertion("1"), relay_url=relay_url, owner_user_id="owner-1"
            )
        )
        await asyncio.wait_for(mint_entered.wait(), timeout=3.0)

        # Trigger revoke_client WHILE mint is paused mid-flight inside create_pairing_credential!
        revoke_task = asyncio.create_task(mgr.revoke_client(client_jkt))
        await asyncio.sleep(0.03)
        # Revoke MUST wait on per-device lock rather than racing ahead and finishing before mint!
        assert not revoke_task.done()

        release_mint.set()
        await mint_task
        rev_res = await revoke_task
        assert rev_res["ok"] is True and rev_res["engine_revoked"] is True
        # ZERO active Engine credentials may survive after revoke completes!
        assert active_engine_creds == set()
        assert store.is_client_approved(client_jkt) is False
        assert store.list_pending_revocations() == []
        # Idle per-device lock cleaned up cleanly!
        assert mgr.host_runner._client_locks == {}

        # Scenario B: Out-of-band DB revocation during mint -> post-mint re-check revokes Engine cred & returns client_revoked!
        store.approve_client(
            client_jkt=client_jkt,
            client_device_id="dev_race_client",
            client_label="RaceLaptop",
            client_jwk=client_jwk,
        )
        mint_entered.clear()
        out_of_band_revoke_during_mint["trigger"] = True
        with pytest.raises(cp.MintAssertionError) as exc_rev:
            await mgr.host_runner.process_mint_assertion(
                make_assertion("2"), relay_url=relay_url, owner_user_id="owner-1"
            )
        assert exc_rev.value.code == "client_revoked"
        assert active_engine_creds == set()
        assert store.list_pending_revocations() == []
        assert mgr.host_runner._client_locks == {}
    finally:
        await mgr.stop()
        store.close()


@pytest.mark.asyncio
async def test_codex_p1_4_prestart_cancel_body_budget_pong_coalescing_and_expected_q(tmp_path, monkeypatch):
    from backend.connect_client import (
        LocalDeviceProxy,
        _ClientRelayTunnel,
        _GuardedAsgiSend,
        _HostTunnelSession,
        _MAX_PING_PONG_PAYLOAD_BYTES,
    )

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "codex-p1-4")
    mgr = ConnectManager(store=store)

    try:
        # 1. Host same-tick OP_HTTP_REQ_HEAD + OP_HTTP_REQ_BODY (10KB) + OP_HTTP_REQ_END + OP_STREAM_RST
        #    cancels hs.task BEFORE _forward_http_stream executes its first step -> buffered_body_bytes MUST return to 0!
        host_priv, host_pub = cp.generate_ed25519_keypair()
        host_dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
        _, dpop_pub = cp.generate_dpop_keypair()
        jkt = cp.compute_dpop_jkt(cp.dpop_public_jwk(dpop_pub))
        c_eph, c_hs = cp.client_start_handshake(jkt)
        h_hs, h_cipher, _ = cp.host_complete_handshake(
            c_hs.encode(), host_device_id=host_dev_id, host_identity_priv=host_priv
        )
        c_cipher = cp.client_finish_handshake(
            h_hs.encode(),
            client_eph_priv=c_eph,
            client_hs=c_hs,
            host_device_id=host_dev_id,
            host_public_key_ed25519=cp.ed25519_public_key_to_b64(host_pub),
        )
        sess_uuid = b"\x77" * 16
        sess = _HostTunnelSession(session_uuid=sess_uuid, client_jkt=jkt, cipher=h_cipher, handshake_done=True)
        mgr.host_runner._sessions[sess_uuid] = sess

        async def noop_enc(_s, _inner: bytes):
            pass

        mgr.host_runner._send_session_encrypted = noop_enc  # type: ignore[method-assign]

        # Deliver HEAD, 10,000B BODY, END, and immediate RST back-to-back with NO yield between END and RST!
        frames_batch = [
            cp.pack_session_frame(
                sess_uuid,
                c_cipher.encrypt(
                    cp.encode_json_frame(1, cp.OP_HTTP_REQ_HEAD, {"method": "POST", "path": "/api/test", "headers": []})
                ),
            ),
            cp.pack_session_frame(
                sess_uuid,
                c_cipher.encrypt(cp.encode_inner_frame(1, cp.OP_HTTP_REQ_BODY, b"B" * 10_000)),
            ),
            cp.pack_session_frame(
                sess_uuid,
                c_cipher.encrypt(cp.encode_inner_frame(1, cp.OP_HTTP_REQ_END, b"")),
            ),
            cp.pack_session_frame(
                sess_uuid,
                c_cipher.encrypt(cp.encode_json_frame(1, cp.OP_STREAM_RST, {"code": "client_abort", "message": "cancel"})),
            ),
        ]
        for raw_frame in frames_batch:
            await mgr.host_runner._handle_session_binary(raw_frame)
        # Allow cancelled task done-callbacks to run
        await asyncio.sleep(0.02)
        assert sess.buffered_body_bytes == 0
        assert sess.http_streams == {}
        assert sess.draining_tasks == set()

        # 2. Client _ClientRelayTunnel coalesces OP_PING floods under send-lock backpressure to <= 1 PONG task!
        tunnel = _ClientRelayTunnel(
            relay_url="https://relay.example.test",
            host_device_id=host_dev_id,
            host_public_key_ed25519=cp.ed25519_public_key_to_b64(host_pub),
            store=store,
            get_access_token=lambda: asyncio.sleep(0, result="tok"),
        )
        sent_pongs: list[tuple[int, int, bytes]] = []

        class _PingFloodWs:
            def __init__(self, incoming: list[bytes]):
                self._incoming = incoming

            def __aiter__(self):
                return self

            async def __anext__(self):
                if not self._incoming:
                    raise StopAsyncIteration
                return self._incoming.pop(0)

            async def send(self, data: bytes):
                pt = h_cipher.decrypt(data)
                sent_pongs.append(cp.decode_inner_frame(pt))

            async def close(self):
                pass

        ping_frames = [
            h_cipher.encrypt(cp.encode_inner_frame(i + 1, cp.OP_PING, (f"ping-{i}-".encode("ascii") * 500)))
            for i in range(50)
        ]
        flood_ws = _PingFloodWs(ping_frames)
        tunnel._ws = flood_ws
        tunnel._cipher = c_cipher

        # Hold send_lock to simulate full backpressure while all 50 OP_PINGs arrive!
        # Yield to the event loop mid-hold so _drain_pong_loop runs and blocks on _send_lock,
        # verifying it does NOT pop _pending_pong before acquiring _send_lock (strict <= 1,024 B cap!).
        max_bg_tasks = 0
        async with tunnel._send_lock:
            for idx, raw in enumerate(list(ping_frames)):
                pt = c_cipher.decrypt(raw)
                sid, op, pl = cp.decode_inner_frame(pt)
                assert op == cp.OP_PING
                tunnel._schedule_pong(sid, pl)
                if idx in (0, 25, 49):
                    await asyncio.sleep(0)
                max_bg_tasks = max(max_bg_tasks, len(tunnel._bg_tasks))
            assert max_bg_tasks <= 1
            assert len(tunnel._bg_tasks) == 1
            # Drain task is blocked on _send_lock and has popped ZERO payload; only the latest
            # single bounded payload (<= 1,024 B) is live in memory!
            assert tunnel._pending_pong is not None
            assert tunnel._pending_pong[0] == 50
            assert len(tunnel._pending_pong[1]) <= _MAX_PING_PONG_PAYLOAD_BYTES
        await asyncio.sleep(0.05)
        # Strictly 1 coalesced PONG sent (ONLY stream 50, NEVER 2 or 50)!
        assert len(sent_pongs) == 1
        assert sent_pongs[0][0] == 50 and sent_pongs[0][1] == cp.OP_PONG
        assert len(sent_pongs[0][2]) <= _MAX_PING_PONG_PAYLOAD_BYTES
        assert tunnel._pending_pong is None
        assert tunnel._pong_in_flight_bytes == 0
        assert tunnel._bg_tasks == set()

        # 2b. Codex v5 P3: Even while ws.send() itself is blocked transmitting a 1,024 B PONG,
        #     live PONG payload (in-flight + pending) MUST remain strictly <= 1,024 B!
        send_started = asyncio.Event()
        release_send = asyncio.Event()

        class _BlockingSendWs:
            async def send(self, raw: bytes):
                send_started.set()
                await release_send.wait()
                pt = h_cipher.decrypt(raw)
                sent_pongs.append(cp.decode_inner_frame(pt))

            async def close(self):
                pass

        sent_pongs.clear()
        tunnel._ws = _BlockingSendWs()
        tunnel._schedule_pong(101, b"A" * 2000)
        await asyncio.wait_for(send_started.wait(), timeout=3.0)
        assert tunnel._pong_in_flight_bytes == _MAX_PING_PONG_PAYLOAD_BYTES
        # While 1,024 B is actively in-flight in ws.send(), a second 1,024 B PING MUST NOT
        # buffer an extra 1,024 B pending payload (which would push total live payload to 2,048 B)!
        tunnel._schedule_pong(102, b"B" * 2000)
        pending_bytes = len(tunnel._pending_pong[1]) if tunnel._pending_pong is not None else 0
        assert tunnel._pong_in_flight_bytes + pending_bytes <= _MAX_PING_PONG_PAYLOAD_BYTES
        assert tunnel._pending_pong is None
        release_send.set()
        await asyncio.sleep(0.05)
        assert tunnel._pong_in_flight_bytes == 0
        assert len(sent_pongs) == 1 and sent_pongs[0][0] == 101
        assert tunnel._bg_tasks == set()

        # 2c. Codex v6 P3: After a PONG send finishes, local `inner` reference MUST be cleared BEFORE
        #     the drain task waits for _send_lock on a subsequent PONG (never holding 1,023 B + 1,024 B).
        lock_reacquire_gate = asyncio.Event()
        first_send_done = asyncio.Event()
        lock_acquired_by_other = asyncio.Event()

        class _ContendedSendWs:
            async def send(self, raw: bytes):
                pt = h_cipher.decrypt(raw)
                sent_pongs.append(cp.decode_inner_frame(pt))
                if not first_send_done.is_set():
                    first_send_done.set()

            async def close(self):
                pass

        sent_pongs.clear()
        tunnel._ws = _ContendedSendWs()
        # Hold _send_lock from a competing sender right after the first PONG completes.
        tunnel._schedule_pong(201, b"X" * 1023)
        await asyncio.wait_for(first_send_done.wait(), timeout=3.0)

        # Immediately acquire _send_lock and schedule a second 1,024 B PONG while holding it.
        async def _contender():
            async with tunnel._send_lock:
                lock_acquired_by_other.set()
                await lock_reacquire_gate.wait()

        contender_task = asyncio.create_task(_contender())
        await asyncio.wait_for(lock_acquired_by_other.wait(), timeout=3.0)
        tunnel._schedule_pong(202, b"Y" * 1024)
        await asyncio.sleep(0.02)
        pong_task = tunnel._pong_task
        assert pong_task is not None
        frame = pong_task.get_coro().cr_frame
        if frame is not None:
            held_inner = frame.f_locals.get("inner")
            assert held_inner is None
        pending_bytes_2 = len(tunnel._pending_pong[1]) if tunnel._pending_pong is not None else 0
        assert pending_bytes_2 == 1024
        assert tunnel._pong_in_flight_bytes == 0
        lock_reacquire_gate.set()
        await contender_task
        await asyncio.sleep(0.05)
        assert [s[0] for s in sent_pongs] == [201, 202]
        assert tunnel._bg_tasks == set()

        # 3. Sec v3 P3-3: LocalDeviceProxy passes expected_q=q to tunnel.release_stream() on both HTTP and WS paths!
        release_calls: list[tuple[int, Any]] = []

        class _RecordingTunnel:
            is_open = True

            async def ensure_connected(self):
                return None

            def allocate_stream(self):
                q: asyncio.Queue = asyncio.Queue()
                q.put_nowait(None)
                return 42, q

            def release_stream(self, sid: int, expected_q: Any = None):
                release_calls.append((sid, expected_q))

            def give_up_stream(self, _sid: int) -> None:
                pass

            async def send_frame(self, _inner: bytes):
                pass

        proxy = LocalDeviceProxy(
            device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
            name="ExpectedQProxy",
            expected_environment_id="env-q",
            store=store,
            direct_only=False,
        )
        proxy._relay_tunnel = _RecordingTunnel()  # type: ignore[assignment]

        async def noop_send(_ev):
            pass

        async def noop_recv():
            return {"type": "websocket.disconnect", "code": 1000}

        await proxy._proxy_http_relay("POST", "/api/q", [], b"", _GuardedAsgiSend(noop_send))
        await proxy._proxy_ws_relay("/ws", [], [], noop_recv, noop_send)
        assert len(release_calls) == 2
        assert all(sid == 42 and q_arg is not None for sid, q_arg in release_calls)
    finally:
        await mgr.stop()
        store.close()


# ── 10. Codex v4 & Security v4 Regression Tests (Unmanaged PID, Linux Inode, Cancelled Mint) ─


@pytest.mark.asyncio
async def test_v4_p1_2_unmanaged_engine_pid_pinning_and_linux_exact_established_inode(tmp_path, monkeypatch):
    import os

    from backend import chat_engine, chat_engine_supervisor, connect_client as cc_mod, loopback_peer
    from backend.connect_client import VerifiedEngineTarget, _HostHttpStream, _HostTunnelSession, _verify_loopback_peer

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")

    # 1. Unmanaged Engine mode (engine_running_snapshot() == None, view() == None):
    #    Resolves real OS loopback listener PID (os.getpid()) + process_token, fails closed when
    #    unverified, and detects same-port same-secret unmanaged process swap!
    eng_port = _free_port()
    eng_app, _ = _build_mock_engine_app(environment_id="env-unmanaged", expected_tunnel_secret="9" * 64)

    monkeypatch.setattr(chat_engine_supervisor, "engine_running_snapshot", lambda: None)
    monkeypatch.setattr(chat_engine_supervisor, "view", lambda: None)
    monkeypatch.setattr(chat_engine, "origins", lambda: (f"http://127.0.0.1:{eng_port}", f"http://127.0.0.1:{eng_port}", []))

    async def unmanaged_info() -> dict[str, Any]:
        return {"environmentId": "env-unmanaged", "connectProtocolVersion": 1}

    store = ConnectStore(tmp_path / "v4-unmanaged-pid")
    bridge = LocalEngineBridge(
        tunnel_secret_provider=lambda: "9" * 64,
        connect_info_fn=unmanaged_info,
    )
    mgr = ConnectManager(store=store, engine=bridge)
    sent_frames: list[tuple[int, int, bytes]] = []

    async def cap_enc(_sess, inner: bytes):
        sent_frames.append(cp.decode_inner_frame(inner))

    mgr.host_runner._send_session_encrypted = cap_enc  # type: ignore[method-assign]
    sess = _HostTunnelSession(session_uuid=b"\x88" * 16, client_jkt="jkt-unmanaged", handshake_done=True)

    try:
        # Before server starts (no listener on eng_port) -> MUST fail closed (engine_unverified)!
        with pytest.raises(ConnectError) as exc_no_listener:
            bridge.snapshot_engine_identity()
        assert exc_no_listener.value.code == "engine_unverified"

        with _LiveUvicorn(eng_app, eng_port):
            # Live unmanaged server owned by this OS user resolves cleanly to os.getpid()!
            origin, secret, pid, inst, proc_token = bridge.snapshot_engine_identity()
            assert origin == f"http://127.0.0.1:{eng_port}"
            assert secret == "9" * 64
            assert pid == os.getpid()
            assert inst is None
            assert proc_token is not None

            target = await mgr.host_runner._ensure_engine_connect_verified()
            assert isinstance(target, VerifiedEngineTarget)
            assert target.engine_pid == os.getpid()
            assert target.process_token == proc_token

            # Swapping unmanaged Engine process on the SAME port + SAME tunnel secret (different PID)
            # between capability probe and forwarding MUST be detected and blocked!
            orig_resolver = cc_mod._resolve_owned_loopback_listener_identity
            monkeypatch.setattr(
                cc_mod,
                "_resolve_owned_loopback_listener_identity",
                lambda _h, _p: (os.getpid() + 424242, "win:swapped:999"),
            )
            with pytest.raises(ConnectError) as exc_swapped:
                mgr.host_runner._assert_verified_target_current(target)
            assert exc_swapped.value.code == "engine_rotated_during_verification"

            # And if listener verification fails (e.g. foreign OS user), forwarding fails closed!
            monkeypatch.setattr(cc_mod, "_resolve_owned_loopback_listener_identity", lambda _h, _p: None)
            sent_frames.clear()
            hs = _HostHttpStream(method="GET", path="/api/echo?q=unverified", headers=[])
            sess.http_streams[1] = hs
            await mgr.host_runner._forward_http_stream(sess, 1, hs)
            assert any(
                sid == 1 and op == cp.OP_STREAM_RST and cp.decode_json_payload(p).get("code") == "engine_unverified"
                for sid, op, p in sent_frames
            )

            # Restore real resolver -> forwarding succeeds with pinned PID!
            monkeypatch.setattr(cc_mod, "_resolve_owned_loopback_listener_identity", orig_resolver)
            sent_frames.clear()
            hs_ok = _HostHttpStream(method="GET", path="/api/echo?q=unmanaged-ok", headers=[])
            sess.http_streams[2] = hs_ok
            await mgr.host_runner._forward_http_stream(sess, 2, hs_ok)
            assert any(sid == 2 and op == cp.OP_HTTP_RES_END for sid, op, _ in sent_frames)
    finally:
        await mgr.stop()
        store.close()

    # 2. Linux exact ESTABLISHED 4-tuple peer socket inode check (Codex P1-2 + Sec P3-1):
    #    Expected PID owning ONLY the LISTEN inode MUST NOT pass when another PID owns the ESTABLISHED inode!
    def _hex_ipv4(ip: str, port: int) -> str:
        raw = socket.inet_aton(ip)
        word = int.from_bytes(raw, "little") if cc_mod.sys.byteorder == "little" else int.from_bytes(raw, "big")
        return f"{word:08X}:{port:04X}"

    ours_hex = _hex_ipv4("127.0.0.1", 55001)
    theirs_hex = _hex_ipv4("127.0.0.1", 43773)
    wild_hex = _hex_ipv4("0.0.0.0", 43773)
    zero_hex = _hex_ipv4("0.0.0.0", 0)

    class _FakeLinuxSock:
        family = socket.AF_INET

        def getsockname(self):
            return ("127.0.0.1", 55001)

        def getpeername(self):
            return ("127.0.0.1", 43773)

    linux_table_accepted = "\n".join(
        [
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode",
            f"   0: {wild_hex} {zero_hex} 0A 00000000:00000000 00:00000000 00000000  1000        0 1001 1 0",
            f"   1: {theirs_hex} {ours_hex} 01 00000000:00000000 00:00000000 00000000  1000        0 2002 1 0",
        ]
    )
    linux_table_pre_accept_dual = "\n".join(
        [
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode",
            f"   0: {wild_hex} {zero_hex} 0A 00000000:00000000 00:00000000 00000000  1000        0 1001 1 0",
            f"   1: {theirs_hex} {zero_hex} 0A 00000000:00000000 00:00000000 00000000  1000        0 3003 1 0",
            f"   2: {theirs_hex} {ours_hex} 01 00000000:00000000 00:00000000 00000000     0        0 0 1 0",
        ]
    )
    linux_table_pre_accept_single = "\n".join(
        [
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode",
            f"   0: {theirs_hex} {zero_hex} 0A 00000000:00000000 00:00000000 00000000  1000        0 1001 1 0",
            f"   1: {theirs_hex} {ours_hex} 01 00000000:00000000 00:00000000 00000000     0        0 0 1 0",
        ]
    )

    monkeypatch.setattr(loopback_peer, "PLATFORM", "linux")
    monkeypatch.setattr(loopback_peer, "SAME_UID", lambda uid: uid == 1000)

    # PID 1111 owns ONLY LISTEN inode 1001; attacker PID 9999 owns ESTABLISHED peer inode 2002!
    pid_fds = {
        1111: {1001},
        9999: {2002, 3003},
    }
    monkeypatch.setattr(cc_mod, "_linux_pid_socket_inodes", lambda p: pid_fds.get(p))
    monkeypatch.setattr(loopback_peer, "_linux_tables", lambda: [(linux_table_accepted, socket.AF_INET)])

    fake_sock = _FakeLinuxSock()
    # Expected PID 1111 (owns only LISTEN 1001, NOT ESTABLISHED 2002) MUST FAIL CLOSED!
    assert _verify_loopback_peer(fake_sock, expected_pid=1111) is False  # type: ignore[arg-type]
    # PID 9999 (owns ESTABLISHED 2002) PASSES!
    assert _verify_loopback_peer(fake_sock, expected_pid=9999) is True  # type: ignore[arg-type]

    # Process start token verification at TCP connect time: mismatch or unreadable MUST fail closed!
    monkeypatch.setattr(cc_mod, "_process_start_token", lambda p: f"linux:{p}:77777" if p == 9999 else None)
    assert _verify_loopback_peer(fake_sock, expected_pid=9999, expected_process_token="linux:9999:77777") is True  # type: ignore[arg-type]
    assert _verify_loopback_peer(fake_sock, expected_pid=9999, expected_process_token="linux:9999:88888") is False  # type: ignore[arg-type]
    assert _verify_loopback_peer(fake_sock, expected_pid=1111, expected_process_token="linux:1111:1") is False  # type: ignore[arg-type]

    # Pre-accept() (uid=0, inode=0) MUST FAIL CLOSED even with a single listener (NEVER fall back to LISTEN inode)!
    pauses: list[float] = []
    monkeypatch.setattr(cc_mod.time, "sleep", pauses.append)
    monkeypatch.setattr(loopback_peer, "_linux_tables", lambda: [(linux_table_pre_accept_dual, socket.AF_INET)])
    assert _verify_loopback_peer(fake_sock, expected_pid=1111) is False  # type: ignore[arg-type]
    monkeypatch.setattr(loopback_peer, "_linux_tables", lambda: [(linux_table_pre_accept_single, socket.AF_INET)])
    assert _verify_loopback_peer(fake_sock, expected_pid=1111) is False  # type: ignore[arg-type]

    # 바쁜 엔진은 연결을 늦게 받는다. 받을 때까지 기다리고, 받은 소켓의 주인만 본다.
    def accepted_after(looks: int) -> None:
        tables = iter([linux_table_pre_accept_single] * looks)
        monkeypatch.setattr(
            loopback_peer, "_linux_tables", lambda: [(next(tables, linux_table_accepted), socket.AF_INET)]
        )

    pauses.clear()
    accepted_after(8)  # 하나는 같은 표를 먼저 보는 `owned_by_me` 의 몫이다.
    assert _verify_loopback_peer(fake_sock, expected_pid=9999) is True  # type: ignore[arg-type]
    assert len(pauses) == 7 and sum(pauses) > 0.5
    pauses.clear()
    accepted_after(2)
    assert _verify_loopback_peer(fake_sock, expected_pid=1111) is False  # type: ignore[arg-type]
    assert len(pauses) == 1

    # Listener resolvers MUST fail closed (return None) if process start token cannot be read!
    orig_listdir = cc_mod.os.listdir
    orig_stat = cc_mod.os.stat

    def _fake_proc_listdir(path="."):
        if path == "/proc":
            return ["1111"]
        return orig_listdir(path)

    def _fake_proc_stat(path, *args, **kwargs):
        if path == "/proc/1111":
            return type("_St", (), {"st_uid": 1000})()
        return orig_stat(path, *args, **kwargs)

    with monkeypatch.context() as proc_mp:
        proc_mp.setattr(cc_mod, "_linux_process_start_token", lambda _p: None)
        proc_mp.setattr(cc_mod.os, "listdir", _fake_proc_listdir)
        proc_mp.setattr(cc_mod.os, "stat", _fake_proc_stat)
        assert cc_mod._linux_owned_loopback_listener_identity("127.0.0.1", 43773) is None

    monkeypatch.setattr(loopback_peer, "PLATFORM", "win32")
    monkeypatch.setattr(loopback_peer, "_win_rows", lambda fam: [("127.0.0.1", 43773, "0.0.0.0", 0, cc_mod._LISTEN_WIN, 1111)] if fam == socket.AF_INET else [])
    monkeypatch.setattr(loopback_peer, "SAME_USER", lambda _p: True)
    monkeypatch.setattr(cc_mod, "_win_process_start_token", lambda _p: None)
    assert cc_mod._win_owned_loopback_listener_identity("127.0.0.1", 43773) is None


@pytest.mark.asyncio
async def test_the_check_of_the_engine_waits_beside_the_loop_and_closes_what_it_does_not_give(monkeypatch):
    """엔진이 받기를 기다리는 동안 다른 요청은 계속 흐르고, 거절하거나 그만둔 연결은 남지 않는다."""
    from backend import chat_engine, connect_client as cc_mod

    ended: asyncio.Queue[bytes] = asyncio.Queue()

    async def engine(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        ended.put_nowait(await reader.read())
        writer.close()

    server = await asyncio.start_server(engine, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    backend = cc_mod._OwnedAsyncPeerBackend(expected_pid=1)
    looking, go_on = threading.Event(), threading.Event()
    answer = True

    def look(_sock, **_expected) -> bool:
        looking.set()
        return go_on.wait(10) and answer

    monkeypatch.setattr(cc_mod, "_verify_loopback_peer", look)
    async with server:
        asyncio.get_running_loop().call_later(0.01, go_on.set)  # 루프가 서 있으면 오지 않는다.
        stream = await backend.connect_tcp("127.0.0.1", port)
        await stream.aclose()
        assert await asyncio.wait_for(ended.get(), 5) == b""

        answer = False
        with pytest.raises(chat_engine.PeerNotVerified):
            await backend.connect_tcp("127.0.0.1", port)
        assert await asyncio.wait_for(ended.get(), 5) == b""

        looking.clear()
        go_on.clear()
        connecting = asyncio.create_task(backend.connect_tcp("127.0.0.1", port))
        assert await asyncio.to_thread(looking.wait, 5)
        connecting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connecting
        assert await asyncio.wait_for(ended.get(), 5) == b""
        go_on.set()


@pytest.mark.asyncio
async def test_v4_p1_3_cancelled_mint_mid_to_thread_revokes_late_engine_credential(tmp_path, monkeypatch):
    """Cancelling process_mint_assertion() mid-executor while revoke_client() runs MUST revoke late-minted cred."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "v4-p1-3-cancel-mint")
    relay_priv, relay_pub = cp.generate_ed25519_keypair()
    relay_url = "https://relay.example.test"
    _, _, host_dev_id = store.get_or_create_device_key()

    dpop_priv, dpop_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(dpop_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    _, enc_pub = cp.generate_x25519_keypair()
    enc_b64 = cp.x25519_public_key_to_b64(enc_pub)

    def make_assertion(suffix: str) -> str:
        proof = cp.sign_client_mint_proof(
            dpop_priv,
            host_device_id=host_dev_id,
            client_enc_pub=enc_b64,
            client_label="CancelRaceLaptop",
            jti=f"cmint-cancel-{suffix}",
        )
        return cp.sign_mint_assertion(
            relay_priv,
            "k-cancel",
            relay_url,
            owner_sub="owner-1",
            host_device_id=host_dev_id,
            client_device_id="dev_cancel_client",
            client_jkt=client_jkt,
            client_jwk=client_jwk,
            client_label="CancelRaceLaptop",
            client_enc_pub=enc_b64,
            client_mint_proof=proof,
            jti=f"mint-cancel-{suffix}",
        )

    state_lock = threading.Lock()
    active_engine_creds: set[str] = set()
    revoke_events: list[dict[str, Any]] = []
    thread_entered = threading.Event()
    release_thread = threading.Event()
    seq = {"n": 0}
    fail_revoke_attempts = {"remaining": 0}

    def blocking_sync_secret_request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 8.0,
        origin: str | None = None,
        expected_pid: int | None = None,
        expected_process_token: str | None = None,
    ) -> dict[str, Any]:
        if path == "/api/nabla/connect-pairing-credential":
            thread_entered.set()
            # Block the real worker thread until the test releases it AFTER cancellation!
            assert release_thread.wait(timeout=10.0)
            with state_lock:
                seq["n"] += 1
                cid = f"eng-late-cid-{seq['n']}"
                active_engine_creds.add(cid)
            return {
                "credential": f"late-cred-{seq['n']}",
                "environmentId": "env-cancel-race",
                "expiresAt": int(time.time()) + 120,
                "clientId": cid,
            }
        if path == "/api/nabla/connect-clients/revoke":
            with state_lock:
                revoke_events.append(dict(json_body or {}))
                if fail_revoke_attempts["remaining"] > 0:
                    fail_revoke_attempts["remaining"] -= 1
                    raise ConnectError(502, "engine_unreachable", "simulated transient failure")
                cid = (json_body or {}).get("clientId")
                if cid:
                    active_engine_creds.discard(str(cid))
                else:
                    active_engine_creds.clear()
            return {"ok": True, "revoked": True}
        raise AssertionError(f"unexpected Engine path: {path}")

    monkeypatch.setattr(LocalEngineBridge, "_sync_secret_request", blocking_sync_secret_request)
    bridge = LocalEngineBridge()
    mgr = ConnectManager(store=store, engine=bridge, revocation_flush_interval_s=0.2)
    mgr.host_runner._jwks_cache = {"issuer": relay_url, "keys": [cp.ed25519_public_jwk(relay_pub, "k-cancel")]}
    mgr.host_runner._jwks_relay_url = relay_url
    mgr.host_runner._jwks_fetched_at = time.monotonic()

    try:
        # Scenario A: Cancel mint coroutine mid-worker-thread while revoke_client() runs concurrently!
        store.approve_client(
            client_jkt=client_jkt,
            client_device_id="dev_cancel_client",
            client_label="CancelRaceLaptop",
            client_jwk=client_jwk,
        )
        mint_task = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_assertion("a"), relay_url=relay_url, owner_user_id="owner-1"
            )
        )
        # Wait until the real sync worker thread is inside _sync_secret_request!
        await asyncio.to_thread(thread_entered.wait, 5.0)
        assert thread_entered.is_set()

        # Cancel the mint coroutine (as HostTunnelRunner.stop()/restart() does)!
        mint_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await mint_task
        # Worker thread is STILL in flight and tracked in _in_flight_mints!
        assert mgr.host_runner.has_in_flight_mints(client_jkt) is True

        # Start revoke_client() while the detached worker thread is STILL running!
        waiting, wait_for_mints = asyncio.Event(), mgr.host_runner.wait_in_flight_mints

        async def noted_wait(*args, **kwargs):
            waiting.set()
            return await wait_for_mints(*args, **kwargs)

        mgr.host_runner.wait_in_flight_mints = noted_wait  # type: ignore[method-assign]
        revoke_task = asyncio.create_task(mgr.revoke_client(client_jkt))
        await asyncio.wait_for(waiting.wait(), timeout=5.0)
        # revoke_client MUST wait for the in-flight mint thread to settle instead of racing ahead!
        assert not revoke_task.done()
        assert revoke_events == []

        # Release the worker thread -> it mints eng-late-cid-1 on Engine -> revoke_client THEN revokes it!
        release_thread.set()
        rev_res = await asyncio.wait_for(revoke_task, timeout=5.0)
        await asyncio.sleep(0.05)
        assert rev_res["ok"] is True and rev_res["engine_revoked"] is True
        assert active_engine_creds == set()  # Late-minted Engine credential MUST NOT survive!
        assert any(ev.get("clientId") == "eng-late-cid-1" for ev in revoke_events)
        assert store.is_client_approved(client_jkt) is False
        assert store.list_pending_revocations() == []
        assert mgr.host_runner.has_in_flight_mints(client_jkt) is False

        # Scenario B: Detached mint thread settles AFTER revoke_client's bounded wait timed out ->
        #             pending_revocations stays queued and post-cancel completion hook revokes it!
        thread_entered.clear()
        release_thread.clear()
        revoke_events.clear()
        store.approve_client(
            client_jkt=client_jkt,
            client_device_id="dev_cancel_client",
            client_label="CancelRaceLaptop",
            client_jwk=client_jwk,
        )
        mint_task_b = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_assertion("b"), relay_url=relay_url, owner_user_id="owner-1"
            )
        )
        await asyncio.to_thread(thread_entered.wait, 5.0)
        mint_task_b.cancel()
        with pytest.raises(asyncio.CancelledError):
            await mint_task_b

        # Use a short bounded timeout on wait_in_flight_mints so revoke_client times out before thread finishes
        orig_wait = mgr.host_runner.wait_in_flight_mints

        async def short_wait(jkt: str, *, timeout: float = cp.MINT_TIMEOUT_S):
            return await orig_wait(jkt, timeout=0.05)

        mgr.host_runner.wait_in_flight_mints = short_wait  # type: ignore[method-assign]
        try:
            rev_b = await mgr.revoke_client(client_jkt)
        finally:
            mgr.host_runner.wait_in_flight_mints = orig_wait  # type: ignore[method-assign]
        # Because mint thread was still running, revocation MUST remain pending!
        assert rev_b["ok"] is True and rev_b["pending_engine_revoke"] is True
        assert store.get_pending_revocation(client_jkt) is not None

        # Now the stuck thread finishes late -> post-cancel completion hook MUST revoke eng-late-cid-2!
        release_thread.set()
        deadline = time.monotonic() + 3.0
        while (
            active_engine_creds
            or store.list_pending_revocations()
            or mgr.host_runner.has_in_flight_mints(client_jkt)
        ) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert mgr.host_runner.has_in_flight_mints(client_jkt) is False
        assert active_engine_creds == set()
        assert store.list_pending_revocations() == []
        assert seq["n"] == 2 and revoke_events  # by its own id, or with everything of that computer when the retry was already on its way

        # Scenario C (Codex v5 P2): Mint cancelled while client REMAINS approved (no revoke_client called) ->
        #             MUST revoke ONLY the orphaned late-minted clientId while preserving device approval!
        thread_entered.clear()
        release_thread.clear()
        revoke_events.clear()
        store.approve_client(
            client_jkt=client_jkt,
            client_device_id="dev_cancel_client",
            client_label="CancelRaceLaptop",
            client_jwk=client_jwk,
        )
        mint_task_c = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_assertion("c"), relay_url=relay_url, owner_user_id="owner-1"
            )
        )
        await asyncio.to_thread(thread_entered.wait, 5.0)
        mint_task_c.cancel()
        with pytest.raises(asyncio.CancelledError):
            await mint_task_c
        release_thread.set()
        deadline = time.monotonic() + 5.0
        while (
            mgr.host_runner.has_in_flight_mints(client_jkt)
            or mgr.host_runner._orphan_engine_client_ids
            or active_engine_creds
            or not revoke_events
        ) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert active_engine_creds == set()
        assert store.is_client_approved(client_jkt) is True
        assert store.list_pending_revocations() == []
        # Orphan cleanup MUST send ONLY clientId (NOT deviceThumbprint) so existing sessions stay valid!
        assert any(ev == {"clientId": "eng-late-cid-3"} for ev in revoke_events)

        # Scenario D (Codex v5 P2): Inline pending-revocation path in process_mint_assertion() MUST wait
        #             for any in-flight mint future before clearing pending_revocations!
        thread_entered.clear()
        release_thread.clear()
        revoke_events.clear()
        mint_task_d = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_assertion("d1"), relay_url=relay_url, owner_user_id="owner-1"
            )
        )
        await asyncio.to_thread(thread_entered.wait, 5.0)
        mint_task_d.cancel()
        with pytest.raises(asyncio.CancelledError):
            await mint_task_d
        # Simulate an existing pending revocation queued while mint_task_d's thread is still running!
        store.enqueue_pending_revocation(client_jkt, engine_client_id="old-cid-0")
        assert mgr.host_runner.has_in_flight_mints(client_jkt) is True

        inline_task = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_assertion("d2"), relay_url=relay_url, owner_user_id="owner-1"
            )
        )
        await asyncio.sleep(0.05)
        # Inline pending-revocation flush MUST wait for in-flight mint thread instead of clearing early!
        assert not inline_task.done()
        assert store.get_pending_revocation(client_jkt) is not None
        assert revoke_events == []

        release_thread.set()
        res_d2 = await asyncio.wait_for(inline_task, timeout=5.0)
        assert res_d2["status"] == "minted"
        assert store.get_pending_revocation(client_jkt) is None
        # Both old-cid-0 AND late-minted eng-late-cid-4 MUST have been revoked before d2 minted eng-late-cid-5!
        assert any(ev.get("clientId") == "old-cid-0" for ev in revoke_events)
        assert any(ev.get("clientId") == "eng-late-cid-4" for ev in revoke_events)
        assert "eng-late-cid-4" not in active_engine_creds
        assert "eng-late-cid-5" in active_engine_creds

        # Scenario E (Codex v6 P2 + Sec v6 P3): Standalone background _revocation_flush_loop MUST retry
        #             a failed orphan clientId-only revoke even when DB has 0 device pending revocations!
        thread_entered.clear()
        release_thread.clear()
        revoke_events.clear()
        active_engine_creds.clear()
        assert store.list_pending_revocations() == []
        mgr._revocation_flush_interval_s = 0.03
        mgr._ensure_revocation_flusher_running()
        # Fail the first 2 attempts so the immediate callback fails AND the standalone loop must retry!
        fail_revoke_attempts["remaining"] = 2

        mint_task_e = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_assertion("e"), relay_url=relay_url, owner_user_id="owner-1"
            )
        )
        await asyncio.to_thread(thread_entered.wait, 5.0)
        mint_task_e.cancel()
        with pytest.raises(asyncio.CancelledError):
            await mint_task_e
        release_thread.set()

        # Standalone background loop retries automatically with NO Relay active and NO DB revocation rows!
        deadline = time.monotonic() + 5.0
        while (
            mgr.host_runner.has_in_flight_mints(client_jkt)
            or mgr.host_runner.has_orphan_engine_client_ids()
            or active_engine_creds
            or len([ev for ev in revoke_events if ev == {"clientId": "eng-late-cid-6"}]) < 3
        ) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert active_engine_creds == set()
        assert mgr.host_runner.has_orphan_engine_client_ids() is False
        assert store.is_client_approved(client_jkt) is True
        assert store.list_pending_revocations() == []
        assert len([ev for ev in revoke_events if ev == {"clientId": "eng-late-cid-6"}]) >= 3
    finally:
        release_thread.set()
        await mgr.stop()
        store.close()


# ── 11. Direct LAN/Tailscale Pairing Links & Saved Proxy Auto-Restore ─────────


@pytest.mark.asyncio
async def test_create_pairing_link_and_lan_endpoints_for_mode4(tmp_path, monkeypatch):
    """Mode 4 pairing links ONLY advertise authenticated, consumer-verified HTTPS endpoints (zero cleartext HTTP)."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "pairing-link-store")

    async def fake_connect_info() -> dict[str, Any]:
        return {
            "environmentId": "env-workstation",
            "connectProtocolVersion": 1,
            "directEndpoints": [
                # Cleartext RFC1918 LAN and 100.64.0.0/10 HTTP MUST BOTH be excluded (CGNAT conflicts / no browser route proof)
                {"kind": "lan", "httpBaseUrl": "http://192.168.1.42:43773"},
                {"kind": "tailnet", "httpBaseUrl": "http://100.101.102.103:43773"},
                # Mode 2 Tailscale Serve HTTPS fails consumer-path probe -> MUST be excluded
                {"kind": "tailnet", "httpBaseUrl": "https://serve-mode2.tailnet.ts.net:443"},
                # Consumer-verified HTTPS direct endpoint passes probe -> advertised
                {"kind": "https", "httpsBaseUrl": "https://workstation.tailnet.ts.net:443"},
                # Public and loopback endpoints MUST be rejected
                {"kind": "tailnet", "httpBaseUrl": "http://8.8.8.8:43773"},
                {"kind": "tailnet", "httpBaseUrl": "http://127.0.0.1:43773"},
            ],
        }

    probed_https: list[str] = []

    async def fake_https_probe(url: str) -> bool:
        probed_https.append(url)
        return url == "https://workstation.tailnet.ts.net"

    mint_calls = 0

    async def fake_mint(label: str, role: str, ttl: int) -> dict[str, Any]:
        nonlocal mint_calls
        mint_calls += 1
        assert role == "client"
        assert 30 <= ttl <= 300
        return {
            "credential": "pair_tok+abc/123=",
            "environmentId": "env-workstation",
            "expiresAt": int(time.time()) + ttl,
        }

    bridge = LocalEngineBridge(
        connect_info_fn=fake_connect_info,
        mint_credential_fn=fake_mint,
        pairing_https_probe=fake_https_probe,
    )
    mgr = ConnectManager(store=store, engine=bridge)
    try:
        # direct_mode='off' refuses pairing link creation and hides lan_endpoints
        status_off = await mgr.get_status()
        assert status_off["this_device"]["lan_endpoints"] == []
        with pytest.raises(ConnectError) as exc_off:
            await mgr.create_pairing_link()
        assert exc_off.value.status == 409
        assert exc_off.value.code == "direct_mode_disabled"

        # Enable direct_mode='private' -> ONLY consumer-verified HTTPS (no HTTP LAN, no HTTP CGNAT, no Mode 2 Serve)
        store.update_settings({"direct_mode": "private", "device_name": "Workstation"})
        status_on = await mgr.get_status()
        lan_eps = status_on["this_device"]["lan_endpoints"]
        assert set(probed_https) == {"https://serve-mode2.tailnet.ts.net", "https://workstation.tailnet.ts.net"}
        assert [ep["kind"] for ep in lan_eps] == ["https"]
        assert [ep["url"] for ep in lan_eps] == ["https://workstation.tailnet.ts.net"]

        # Mint pairing link at upper/lower TTL boundaries (30..300 matching Engine http.ts)
        offer = await mgr.create_pairing_link(ttl_seconds=300)
        assert offer["credential"] == "pair_tok+abc/123="
        assert offer["environment_id"] == "env-workstation"
        assert offer["label"] == "Workstation"
        assert [ep["pairing_url"] for ep in offer["endpoints"]] == [
            "https://workstation.tailnet.ts.net/pair#token=pair_tok%2Babc%2F123%3D",
        ]
        offer_min = await mgr.create_pairing_link(ttl_seconds=30)
        assert offer_min["credential"] == "pair_tok+abc/123="

        # Out-of-range TTL boundaries rejected (29 and 301)
        for bad_ttl in (29, 301):
            with pytest.raises(ConnectError) as exc_ttl:
                await mgr.create_pairing_link(ttl_seconds=bad_ttl)
            assert exc_ttl.value.status == 400
            assert exc_ttl.value.code == "invalid_ttl"
    finally:
        await mgr.stop()
        store.close()

    # Plain HTTP (LAN + CGNAT) + failed Mode 2 HTTPS MUST refuse BEFORE minting any credential
    store_lan = ConnectStore(tmp_path / "pairing-link-lan-only")
    store_lan.update_settings({"direct_mode": "private", "device_name": "LanOnly"})
    lan_only_mints = 0

    async def lan_only_info() -> dict[str, Any]:
        return {
            "environmentId": "env-lan",
            "connectProtocolVersion": 1,
            "directEndpoints": [
                {"kind": "lan", "httpBaseUrl": "http://192.168.1.99:43773"},
                {"kind": "tailnet", "httpBaseUrl": "http://100.101.102.103:43773"},
                {"kind": "tailnet", "httpBaseUrl": "https://serve-only.tailnet.ts.net:443"},
            ],
        }

    async def lan_only_mint(label: str, role: str, ttl: int) -> dict[str, Any]:
        nonlocal lan_only_mints
        lan_only_mints += 1
        return {"credential": "should-never-mint", "environmentId": "env-lan"}

    async def reject_all_https(_url: str) -> bool:
        return False

    bridge_lan = LocalEngineBridge(
        connect_info_fn=lan_only_info,
        mint_credential_fn=lan_only_mint,
        pairing_https_probe=reject_all_https,
    )
    mgr_lan = ConnectManager(store=store_lan, engine=bridge_lan)
    try:
        status_lan = await mgr_lan.get_status()
        assert status_lan["this_device"]["lan_endpoints"] == []
        with pytest.raises(ConnectError) as exc_no_ep:
            await mgr_lan.create_pairing_link()
        assert exc_no_ep.value.status == 400
        assert exc_no_ep.value.code == "no_encrypted_pairing_endpoint"
        assert lan_only_mints == 0
    finally:
        await mgr_lan.stop()
        store_lan.close()


@pytest.mark.asyncio
async def test_probe_pairing_https_endpoint_rejects_mode2_and_accepts_bearer_cors(monkeypatch):
    """_probe_pairing_https_endpoint verifies all 4 Fetch CORS preflight + POST/GET consumer steps."""
    from backend import connect_client as cc

    seen_origins: list[str] = []

    class _FakeClient:
        def __init__(self, responses: dict[tuple[str, str], httpx.Response] | Any) -> None:
            self._responses = responses

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def _resolve(self, method: str, url: str, headers: dict[str, str] | None) -> httpx.Response:
            if headers and "Origin" in headers:
                seen_origins.append(headers["Origin"])
            if callable(self._responses):
                return self._responses(method, url, headers or {})
            return self._responses[(method, url)]

        async def options(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
            return self._resolve("OPTIONS", url, headers)

        async def post(
            self,
            url: str,
            headers: dict[str, str] | None = None,
            json: Any = None,
        ) -> httpx.Response:
            assert json == {}
            return self._resolve("POST", url, headers)

        async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
            return self._resolve("GET", url, headers)

    origin = "https://box.tailnet.ts.net"
    bridge = LocalEngineBridge()

    def _ok_table() -> dict[tuple[str, str], httpx.Response]:
        return {
            ("OPTIONS", f"{origin}/oauth/token"): httpx.Response(
                204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "authorization, content-type",
                },
            ),
            ("POST", f"{origin}/oauth/token"): httpx.Response(
                400,
                headers={"Access-Control-Allow-Origin": "*"},
                json={"code": "invalid_request"},
            ),
            ("OPTIONS", f"{origin}/api/auth/session"): httpx.Response(
                204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "authorization, content-type",
                },
            ),
            ("GET", f"{origin}/api/auth/session"): httpx.Response(
                401,
                headers={"Access-Control-Allow-Origin": "*"},
                json={"code": "auth_invalid"},
            ),
        }

    # Full Fetch consumer path passes with a synthetic non-loopback Origin header
    ok = _ok_table()
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(ok))
    assert await bridge._probe_pairing_https_endpoint(origin) is True
    assert len(seen_origins) == 4
    assert len(set(seen_origins)) == 1
    assert seen_origins[0].startswith("https://probe-") and seen_origins[0].endswith(".invalid")

    # 1. Missing Access-Control-Allow-Headers on /oauth/token preflight -> rejected
    bad_token_headers = _ok_table()
    bad_token_headers[("OPTIONS", f"{origin}/oauth/token")] = httpx.Response(
        204,
        headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, OPTIONS"},
    )
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(bad_token_headers))
    assert await bridge._probe_pairing_https_endpoint(origin) is False

    # 2. Actual POST /oauth/token missing Access-Control-Allow-Origin or returning 403 -> rejected
    bad_post_cors = _ok_table()
    bad_post_cors[("POST", f"{origin}/oauth/token")] = httpx.Response(400, json={"code": "invalid_request"})
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(bad_post_cors))
    assert await bridge._probe_pairing_https_endpoint(origin) is False

    bad_post_403 = _ok_table()
    bad_post_403[("POST", f"{origin}/oauth/token")] = httpx.Response(
        403, headers={"Access-Control-Allow-Origin": "*"}, json={"detail": "origin"}
    )
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(bad_post_403))
    assert await bridge._probe_pairing_https_endpoint(origin) is False

    # 3a. OPTIONS /api/auth/session missing authorization in Access-Control-Allow-Headers -> rejected
    bad_session_preflight = _ok_table()
    bad_session_preflight[("OPTIONS", f"{origin}/api/auth/session")] = httpx.Response(
        204,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "content-type",
        },
    )
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(bad_session_preflight))
    assert await bridge._probe_pairing_https_endpoint(origin) is False

    # 3b. OPTIONS /api/auth/session with wildcard '*' alone MUST be rejected (Fetch requires explicit Authorization)
    wildcard_only_auth_headers = _ok_table()
    wildcard_only_auth_headers[("OPTIONS", f"{origin}/api/auth/session")] = httpx.Response(
        204,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "*",
        },
    )
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(wildcard_only_auth_headers))
    assert await bridge._probe_pairing_https_endpoint(origin) is False

    # 3c. Single-origin Access-Control-Allow-Origin (echoing probe Origin or localhost instead of '*') -> rejected
    def _echo_origin_responder(method: str, url: str, headers: dict[str, str]) -> httpx.Response:
        req_origin = headers.get("Origin", "")
        if method == "OPTIONS":
            return httpx.Response(
                204,
                headers={
                    "Access-Control-Allow-Origin": req_origin,
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "authorization, content-type",
                },
            )
        if method == "POST":
            return httpx.Response(400, headers={"Access-Control-Allow-Origin": req_origin}, json={"code": "invalid_request"})
        return httpx.Response(401, headers={"Access-Control-Allow-Origin": req_origin}, json={"code": "auth_invalid"})

    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(_echo_origin_responder))
    assert await bridge._probe_pairing_https_endpoint(origin) is False

    # 3d. Wildcard ACAO combined with Access-Control-Allow-Credentials: true -> rejected
    bad_cred_wildcard = _ok_table()
    bad_cred_wildcard[("GET", f"{origin}/api/auth/session")] = httpx.Response(
        401,
        headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": "true"},
        json={"code": "auth_invalid"},
    )
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(bad_cred_wildcard))
    assert await bridge._probe_pairing_https_endpoint(origin) is False

    # 4. GET /api/auth/session Mode 2 403 refusal -> rejected
    bad_session_403 = _ok_table()
    bad_session_403[("GET", f"{origin}/api/auth/session")] = httpx.Response(
        403, headers={"Access-Control-Allow-Origin": "*"}, json={"detail": "authorization"}
    )
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _FakeClient(bad_session_403))
    assert await bridge._probe_pairing_https_endpoint(origin) is False


@pytest.mark.asyncio
async def test_host_and_device_list_share_one_connect_refresh(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path)
    relay = store.get_settings()["relay_url"]
    old, fresh = secrets.token_urlsafe(), secrets.token_urlsafe()
    store.save_auth(relay, {"access_token": old, "refresh_token": secrets.token_urlsafe(),
                            "expires_at": int(time.time()) - 1, "account": {"user_id": "owner"}})
    refreshing = asyncio.Event()
    release = asyncio.Event()
    rotations = 0

    async def handle(request):
        nonlocal rotations
        if request.url.path == "/v1/auth/refresh":
            rotations += 1
            refreshing.set()
            await release.wait()
            return httpx.Response(200, json={"access_token": fresh, "refresh_token": secrets.token_urlsafe(),
                                             "expires_at": int(time.time()) + 3600})
        assert request.url.path == "/v1/devices"
        if request.headers["authorization"] != "Bearer " + fresh:
            return httpx.Response(401)
        return httpx.Response(200, json={"devices": []})

    manager = ConnectManager(store=store, relay_http_transport=httpx.MockTransport(handle))
    host = asyncio.create_task(manager._refresh_auth_if_possible(relay))
    try:
        await asyncio.wait_for(refreshing.wait(), timeout=5)
        listing = asyncio.create_task(manager.list_devices())
        await asyncio.sleep(0)
        release.set()
        assert await listing == {"devices": []}
        assert (await host)["access_token"] == fresh
        # 갱신 직전 보낸 조회의 늦은 401도 새 토큰을 한 번 더 회전시키면 안 된다.
        assert await manager._fetch_relay_devices(relay, old) == []
        assert rotations == 1
    finally:
        release.set()
        await host
        store.close()


@pytest.mark.asyncio
async def test_connect_manager_start_restores_saved_proxies_on_saved_port(tmp_path, monkeypatch):
    """ConnectManager.start() restores auto_connect devices strictly on saved ports and respects disconnect/collisions."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    connect_dir = tmp_path / "restore-proxies"
    store1 = ConnectStore(connect_dir)
    saved_port = _port_to_bind()
    disconnected_port = _port_to_bind()
    colliding_port = _port_to_bind()
    store1.upsert_saved_device(
        device_id="direct_restored_01",
        name="Lab Workstation",
        public_key_ed25519=None,
        engine_signing_public_key=None,
        engine_environment_id="env-lab-01",
        relay_url=None,
        direct_endpoints=["https://lab.tailnet.ts.net:443"],
        local_proxy_port=saved_port,
        auto_connect=True,
    )
    # Explicitly disconnected device (auto_connect=False) MUST NOT reopen on restart
    store1.upsert_saved_device(
        device_id="direct_disconnected_02",
        name="Disconnected Box",
        public_key_ed25519=None,
        engine_signing_public_key=None,
        engine_environment_id="env-disc-02",
        relay_url=None,
        direct_endpoints=["https://disc.tailnet.ts.net:443"],
        local_proxy_port=disconnected_port,
        auto_connect=False,
    )
    # Colliding saved port MUST NOT bind a different ephemeral port and falsely report connected
    store1.upsert_saved_device(
        device_id="direct_colliding_03",
        name="Port Clash Box",
        public_key_ed25519=None,
        engine_signing_public_key=None,
        engine_environment_id="env-clash-03",
        relay_url=None,
        direct_endpoints=["https://clash.tailnet.ts.net:443"],
        local_proxy_port=colliding_port,
        auto_connect=True,
    )
    # Relay-backed saved device without auth should be skipped cleanly without blocking start()
    store1.upsert_saved_device(
        device_id="dev_relay_no_auth",
        name="SignedOut Box",
        public_key_ed25519="fake-pub",
        engine_signing_public_key=None,
        engine_environment_id="env-relay-02",
        relay_url="https://connect.nablanous.com",
        direct_endpoints=[],
        local_proxy_port=_port_to_bind(),
    )
    store1.close()

    # Occupy colliding_port WITH SO_REUSEADDR before restart to verify Windows SO_EXCLUSIVEADDRUSE prevents port sharing
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", colliding_port))
    blocker.listen(1)

    store2 = ConnectStore(connect_dir)
    mgr = ConnectManager(store=store2, direct_probe_timeout_s=0.1)
    try:
        await mgr.start()
        assert "direct_restored_01" in mgr._proxies
        assert "direct_disconnected_02" not in mgr._proxies
        assert "direct_colliding_03" not in mgr._proxies
        assert "dev_relay_no_auth" not in mgr._proxies

        restored = mgr._proxies["direct_restored_01"]
        assert restored.port == saved_port
        assert restored.origin == f"http://127.0.0.1:{saved_port}"

        devices_view = await mgr.list_devices()
        by_id = {d["device_id"]: d for d in devices_view["devices"]}
        assert by_id["direct_restored_01"]["connected"] is True
        assert by_id["direct_restored_01"]["proxy_ready"] is True
        assert by_id["direct_restored_01"]["online"] is False
        assert by_id["direct_restored_01"]["relay_online"] is None
        assert by_id["direct_restored_01"]["connection_state"] == "proxy_ready"
        assert by_id["dev_relay_no_auth"]["reason_code"] == "not_signed_in"
        assert by_id["direct_restored_01"]["local_proxy_origin"] == f"http://127.0.0.1:{saved_port}"
        assert by_id["direct_disconnected_02"]["connected"] is False
        assert by_id["direct_colliding_03"]["connected"] is False
        # Saved colliding port in SQLite was NOT silently rewritten to a mismatched port
        assert store2.get_saved_device("direct_colliding_03")["local_proxy_port"] == colliding_port

        # Disconnecting the restored device persists auto_connect=False so next restart keeps it disconnected
        await mgr.disconnect_device("direct_restored_01")
        assert store2.get_saved_device("direct_restored_01")["auto_connect"] is False
    finally:
        blocker.close()
        await mgr.stop()
        store2.close()

    store3 = ConnectStore(connect_dir)
    mgr3 = ConnectManager(store=store3, direct_probe_timeout_s=0.1)
    try:
        await mgr3.start()
        assert "direct_restored_01" not in mgr3._proxies
    finally:
        await mgr3.stop()
        store3.close()


@pytest.mark.asyncio
async def test_local_device_proxy_start_cleans_up_socket_on_failure_and_restore_respects_disconnect_race(
    tmp_path, monkeypatch
):
    """Failed/cancelled LocalDeviceProxy.start() frees its socket, and concurrent disconnect discards a starting restore."""
    from backend import connect_client as cc

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "proxy-cleanup-store")
    port = _port_to_bind()

    # 1. LocalDeviceProxy.start() cleans up socket & serve_task when uvicorn.Server.serve fails immediately
    class _FailingServer:
        def __init__(self, config):
            self.started = False
            self.should_exit = False

        def install_signal_handlers(self):
            return None

        async def serve(self, sockets=None):
            raise RuntimeError("boom during serve")

    monkeypatch.setattr(cc.uvicorn, "Server", _FailingServer)
    proxy = cc.LocalDeviceProxy(
        device_id="dev_fail",
        name="Fail Box",
        expected_environment_id="env-fail",
        store=store,
        direct_endpoints=["https://fail.tailnet.ts.net"],
        direct_only=True,
        preferred_port=port,
        strict_preferred_port=True,
    )
    with pytest.raises(RuntimeError, match="boom during serve"):
        await proxy.start()
    assert proxy._socket is None
    assert proxy._server is None
    assert proxy._serve_task is None
    # Verify the port was cleanly released and can be bound immediately
    probe_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe_sock.bind(("127.0.0.1", port))
    finally:
        probe_sock.close()
    monkeypatch.undo()
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")

    # 2. Concurrent disconnect_device() while _restore_saved_proxies awaits proxy.start() discards the proxy
    race_port = _port_to_bind()
    store.upsert_saved_device(
        device_id="direct_race_01",
        name="Race Box",
        public_key_ed25519=None,
        engine_signing_public_key=None,
        engine_environment_id="env-race-01",
        relay_url=None,
        direct_endpoints=["https://race.tailnet.ts.net"],
        local_proxy_port=race_port,
        auto_connect=True,
    )
    mgr = ConnectManager(store=store, direct_probe_timeout_s=0.1)
    entered_start = asyncio.Event()
    allow_finish = asyncio.Event()
    orig_start = cc.LocalDeviceProxy.start

    async def delayed_start(self):
        await orig_start(self)
        entered_start.set()
        await allow_finish.wait()

    monkeypatch.setattr(cc.LocalDeviceProxy, "start", delayed_start)
    try:
        start_task = asyncio.create_task(mgr.start())
        await asyncio.wait_for(entered_start.wait(), timeout=5.0)
        # User disconnects the device while restore is in flight
        await mgr.disconnect_device("direct_race_01")
        allow_finish.set()
        await start_task
        assert "direct_race_01" not in mgr._proxies
        # Socket was stopped & released
        check_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            check_sock.bind(("127.0.0.1", race_port))
        finally:
            check_sock.close()
    finally:
        allow_finish.set()
        await mgr.stop()
        store.close()

    # 3. Cancelling restore AFTER proxy.start() returns while awaiting get_saved_device STILL stops & frees the socket
    store_cancel = ConnectStore(tmp_path / "proxy-cancel-after-start")
    cancel_port = _port_to_bind()
    store_cancel.upsert_saved_device(
        device_id="direct_cancel_01",
        name="Cancel Box",
        public_key_ed25519=None,
        engine_signing_public_key=None,
        engine_environment_id="env-cancel-01",
        relay_url=None,
        direct_endpoints=["https://cancel.tailnet.ts.net"],
        local_proxy_port=cancel_port,
        auto_connect=True,
    )
    mgr_cancel = ConnectManager(store=store_cancel, direct_probe_timeout_s=0.1)
    entered_check = asyncio.Event()
    release_check = asyncio.Event()
    orig_get_saved = store_cancel.get_saved_device

    def blocking_get_saved(dev_id: str):
        if dev_id == "direct_cancel_01":
            loop.call_soon_threadsafe(entered_check.set)
            # Wait briefly so task cancellation hits the await to_thread(...) boundary
            deadline = time.monotonic() + 2.0
            while not release_check.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
        return orig_get_saved(dev_id)

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(store_cancel, "get_saved_device", blocking_get_saved)
    try:
        cancel_task = asyncio.create_task(mgr_cancel.start())
        await asyncio.wait_for(entered_check.wait(), timeout=5.0)
        cancel_task.cancel()
        release_check.set()
        with pytest.raises(asyncio.CancelledError):
            await cancel_task
        assert "direct_cancel_01" not in mgr_cancel._proxies
        # Listener socket was closed cleanly by the finally block despite CancelledError
        rebind_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            rebind_sock.bind(("127.0.0.1", cancel_port))
        finally:
            rebind_sock.close()
    finally:
        release_check.set()
        await mgr_cancel.stop()
        store_cancel.close()


@pytest.mark.asyncio
async def test_concurrent_same_device_connect_and_redeem_never_leak_proxies(tmp_path, monkeypatch):
    """Concurrent connect_device() or redeem_direct_pairing() for the same device_id never leaks a LocalDeviceProxy."""
    import secrets
    from backend import connect_client as cc

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")

    started_proxies: list[cc.LocalDeviceProxy] = []
    stopped_proxies: list[cc.LocalDeviceProxy] = []
    orig_start = cc.LocalDeviceProxy.start
    orig_stop = cc.LocalDeviceProxy.stop

    async def tracked_start(self):
        await orig_start(self)
        started_proxies.append(self)
        # Yield control so concurrent callers genuinely race
        await asyncio.sleep(0.02)

    async def tracked_stop(self):
        await orig_stop(self)
        if self not in stopped_proxies:
            stopped_proxies.append(self)

    async def fake_select_transport(self, *, force_direct_probe: bool = False) -> str:
        self.transport = "direct_https" if self.direct_only else "relay"
        return self.transport

    monkeypatch.setattr(cc.LocalDeviceProxy, "start", tracked_start)
    monkeypatch.setattr(cc.LocalDeviceProxy, "stop", tracked_stop)
    monkeypatch.setattr(cc.LocalDeviceProxy, "select_transport", fake_select_transport)

    # 1. Two concurrent redeem_direct_pairing() calls for the same environment_id
    store_direct = ConnectStore(tmp_path / "concurrent-direct")
    mgr_direct = ConnectManager(store=store_direct, direct_probe_timeout_s=0.05)
    pairing_code = cp.encode_offline_pairing_code(
        {
            "endpoints": ["https://peer.tailnet.ts.net"],
            "environment_id": "env-concurrent-direct",
            "credential": "cred-concurrent-direct",
            "label": "Concurrent Box",
            "expires_at": int(time.time()) + 3600,
            "protocol_version": cp.PROTOCOL_VERSION,
        }
    )
    try:
        res1, res2 = await asyncio.gather(
            mgr_direct.redeem_direct_pairing(pairing_code),
            mgr_direct.redeem_direct_pairing(pairing_code),
        )
        assert res1["device_id"] == res2["device_id"]
        dev_id = res1["device_id"]
        assert dev_id in mgr_direct._proxies
        survivor = mgr_direct._proxies[dev_id]
        # Any earlier proxy replaced by the second serialized redeem MUST already be stopped
        non_survivors = [p for p in started_proxies if p is not survivor]
        assert len(non_survivors) == 1
        assert non_survivors[0] in stopped_proxies
    finally:
        await mgr_direct.stop()
        store_direct.close()
    assert set(id(p) for p in started_proxies) == set(id(p) for p in stopped_proxies)

    # 2. Two concurrent connect_device() calls for the same Relay device_id
    started_proxies.clear()
    stopped_proxies.clear()
    store_relay = ConnectStore(tmp_path / "concurrent-relay")
    relay_url = "https://relay.concurrent.test"
    store_relay.update_settings({"relay_url": relay_url})
    store_relay.save_auth(
        relay_url,
        {
            "access_token": "tok-relay-concurrent",
            "refresh_token": "",
            "expires_at": int(time.time()) + 3600,
            "account": {"user_id": "user-1", "email": "u@example.test", "tier": "pro"},
            "auth_mode": "shared_secret",
            "relay_url": relay_url,
        },
    )
    host_priv, host_pub = cp.generate_ed25519_keypair()
    host_pub_b64 = cp.ed25519_public_key_to_b64(host_pub)
    remote_device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
    _, _, client_jkt = store_relay.get_or_create_dpop_key()

    def _relay_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/devices":
            return httpx.Response(
                200,
                json={
                    "devices": [
                        {
                            "device_id": remote_device_id,
                            "name": "Concurrent Relay Host",
                            "platform": "linux",
                            "online": True,
                            "public_key_ed25519": host_pub_b64,
                            "engine_environment_id": "env-concurrent-relay",
                            "direct_endpoints": [],
                        }
                    ]
                },
            )
        if request.method == "POST" and request.url.path == f"/v1/devices/{remote_device_id}/mint":
            body = json.loads(request.content.decode("utf-8"))
            aad_jti = f"jti-{secrets.token_hex(6)}"
            enc = cp.encrypt_mint_credential(
                {
                    "credential": "cred-relay-concurrent",
                    "environment_id": "env-concurrent-relay",
                    "host_label": "Concurrent Relay Host",
                    "expires_at": int(time.time()) + 3600,
                },
                body["client_enc_pub"],
                host_device_id=remote_device_id,
                client_jkt=client_jkt,
                aad_jti=aad_jti,
            )
            sig = cp.sign_host_mint_response(
                host_priv,
                host_device_id=remote_device_id,
                client_jkt=client_jkt,
                aad_jti=aad_jti,
                host_ephemeral_pub=enc["host_ephemeral_pub"],
                nonce=enc["nonce"],
                ciphertext=enc["ciphertext"],
            )
            return httpx.Response(
                200,
                json={
                    "status": "minted",
                    "aad_jti": aad_jti,
                    "host_signature": sig,
                    **enc,
                },
            )
        return httpx.Response(404)

    mgr_relay = ConnectManager(
        store=store_relay,
        direct_probe_timeout_s=0.05,
        relay_http_transport=httpx.MockTransport(_relay_handler),
    )
    try:
        (code1, body1), (code2, body2) = await asyncio.gather(
            mgr_relay.connect_device(remote_device_id),
            mgr_relay.connect_device(remote_device_id),
        )
        assert code1 == 200 and code2 == 200
        assert body1["proxy_origin"] == body2["proxy_origin"]
        # Per-device lock serialized the second connect_device so it reused the single running proxy
        assert len(started_proxies) == 1
        assert len(mgr_relay._proxies) == 1
    finally:
        await mgr_relay.stop()
        store_relay.close()
    assert set(id(p) for p in started_proxies) == set(id(p) for p in stopped_proxies)


@pytest.mark.asyncio
async def test_redeem_and_connect_respect_disconnect_delete_and_stop_races(tmp_path, monkeypatch):
    """Disconnect/delete during existing.stop() and stop() while waiting on the per-device lock never register proxies."""
    from backend import connect_client as cc

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")

    async def fake_select_transport(self, *, force_direct_probe: bool = False) -> str:
        self.transport = "direct_https" if self.direct_only else "relay"
        return self.transport

    monkeypatch.setattr(cc.LocalDeviceProxy, "select_transport", fake_select_transport)

    # 1. disconnect_device() during redeem_direct_pairing()'s await existing.stop() must NOT be undone
    store1 = ConnectStore(tmp_path / "redeem-disconnect-race")
    mgr1 = ConnectManager(store=store1, direct_probe_timeout_s=0.05)
    code1 = cp.encode_offline_pairing_code(
        {
            "endpoints": ["https://peer1.tailnet.ts.net"],
            "environment_id": "env-redeem-disc",
            "credential": "cred-1",
            "label": "Box One",
            "expires_at": int(time.time()) + 3600,
            "protocol_version": cp.PROTOCOL_VERSION,
        }
    )
    first = await mgr1.redeem_direct_pairing(code1)
    dev1 = first["device_id"]
    entered_stop = asyncio.Event()
    release_stop = asyncio.Event()
    orig_stop = cc.LocalDeviceProxy.stop

    async def paused_stop(self):
        entered_stop.set()
        await release_stop.wait()
        await orig_stop(self)

    monkeypatch.setattr(cc.LocalDeviceProxy, "stop", paused_stop)
    try:
        re_pair_task = asyncio.create_task(mgr1.redeem_direct_pairing(code1))
        await asyncio.wait_for(entered_stop.wait(), timeout=5.0)
        await mgr1.disconnect_device(dev1)
        release_stop.set()
        with pytest.raises(cc.ConnectError) as exc_info:
            await re_pair_task
        assert exc_info.value.code == "device_disconnected"
        assert dev1 not in mgr1._proxies
        saved_after_disc = store1.get_saved_device(dev1)
        assert saved_after_disc is not None and saved_after_disc["auto_connect"] is False
    finally:
        release_stop.set()
        monkeypatch.setattr(cc.LocalDeviceProxy, "stop", orig_stop)
        await mgr1.stop()
        store1.close()

    # 2. delete_device() during redeem_direct_pairing()'s await existing.stop() must NOT recreate the device
    store2 = ConnectStore(tmp_path / "redeem-delete-race")
    mgr2 = ConnectManager(store=store2, direct_probe_timeout_s=0.05)
    code2 = cp.encode_offline_pairing_code(
        {
            "endpoints": ["https://peer2.tailnet.ts.net"],
            "environment_id": "env-redeem-del",
            "credential": "cred-2",
            "label": "Box Two",
            "expires_at": int(time.time()) + 3600,
            "protocol_version": cp.PROTOCOL_VERSION,
        }
    )
    second = await mgr2.redeem_direct_pairing(code2)
    dev2 = second["device_id"]
    entered_stop2 = asyncio.Event()
    release_stop2 = asyncio.Event()

    async def paused_stop2(self):
        entered_stop2.set()
        await release_stop2.wait()
        await orig_stop(self)

    monkeypatch.setattr(cc.LocalDeviceProxy, "stop", paused_stop2)
    try:
        re_pair_task2 = asyncio.create_task(mgr2.redeem_direct_pairing(code2))
        await asyncio.wait_for(entered_stop2.wait(), timeout=5.0)
        await mgr2.delete_device(dev2)
        release_stop2.set()
        with pytest.raises(cc.ConnectError) as exc_info2:
            await re_pair_task2
        assert exc_info2.value.code == "device_disconnected"
        assert dev2 not in mgr2._proxies
        assert store2.get_saved_device(dev2) is None
    finally:
        release_stop2.set()
        monkeypatch.setattr(cc.LocalDeviceProxy, "stop", orig_stop)
        await mgr2.stop()
        store2.close()

    # 3. Queued redeem_direct_pairing() waiting on the per-device lock when stop() runs must abort after stop()
    store3 = ConnectStore(tmp_path / "lock-wait-stop-race")
    mgr3 = ConnectManager(store=store3, direct_probe_timeout_s=0.05)
    code3 = cp.encode_offline_pairing_code(
        {
            "endpoints": ["https://peer3.tailnet.ts.net"],
            "environment_id": "env-stop-race",
            "credential": "cred-3",
            "label": "Box Three",
            "expires_at": int(time.time()) + 3600,
            "protocol_version": cp.PROTOCOL_VERSION,
        }
    )
    entered_start3 = asyncio.Event()
    release_start3 = asyncio.Event()
    orig_start = cc.LocalDeviceProxy.start
    started_count = 0

    async def paused_start3(self):
        nonlocal started_count
        started_count += 1
        await orig_start(self)
        entered_start3.set()
        await release_start3.wait()

    monkeypatch.setattr(cc.LocalDeviceProxy, "start", paused_start3)
    try:
        first_task = asyncio.create_task(mgr3.redeem_direct_pairing(code3))
        await asyncio.wait_for(entered_start3.wait(), timeout=5.0)
        # Second caller queues on _device_start_lock(dev3)
        queued_task = asyncio.create_task(mgr3.redeem_direct_pairing(code3))
        await asyncio.sleep(0.02)
        # Manager stops while first_task holds the lock and queued_task waits
        await mgr3.stop()
        release_start3.set()
        res_first, res_queued = await asyncio.gather(first_task, queued_task, return_exceptions=True)
        assert isinstance(res_first, cc.ConnectError) and res_first.code == "connect_shutting_down"
        assert isinstance(res_queued, cc.ConnectError) and res_queued.code == "connect_shutting_down"
        # Queued waiter aborted immediately on lock acquisition without ever starting a second proxy
        assert started_count == 1
        assert mgr3._proxies == {}
    finally:
        release_start3.set()
        monkeypatch.setattr(cc.LocalDeviceProxy, "start", orig_start)
        await mgr3.stop()
        store3.close()

    # 4. delete_device() started FIRST (paused in proxy.stop()) must block concurrent redeem_direct_pairing()
    store4 = ConnectStore(tmp_path / "delete-first-redeem-race")
    mgr4 = ConnectManager(store=store4, direct_probe_timeout_s=0.05)
    code4 = cp.encode_offline_pairing_code(
        {
            "endpoints": ["https://peer4.tailnet.ts.net"],
            "environment_id": "env-del-first",
            "credential": "cred-4",
            "label": "Box Four",
            "expires_at": int(time.time()) + 3600,
            "protocol_version": cp.PROTOCOL_VERSION,
        }
    )
    fourth = await mgr4.redeem_direct_pairing(code4)
    dev4 = fourth["device_id"]
    entered_del_stop = asyncio.Event()
    release_del_stop = asyncio.Event()

    async def paused_del_stop(self):
        entered_del_stop.set()
        await release_del_stop.wait()
        await orig_stop(self)

    monkeypatch.setattr(cc.LocalDeviceProxy, "stop", paused_del_stop)
    try:
        del_task = asyncio.create_task(mgr4.delete_device(dev4))
        await asyncio.wait_for(entered_del_stop.wait(), timeout=5.0)
        with pytest.raises(cc.ConnectError) as exc_info4:
            await mgr4.redeem_direct_pairing(code4)
        assert exc_info4.value.code == "device_disconnected"
        release_del_stop.set()
        await del_task
        assert dev4 not in mgr4._proxies
        assert store4.get_saved_device(dev4) is None
    finally:
        release_del_stop.set()
        monkeypatch.setattr(cc.LocalDeviceProxy, "stop", orig_stop)
        await mgr4.stop()
        store4.close()

    # 5. logout() started FIRST (paused in host_runner.stop()) must clear auth synchronously and block connect_device()
    store5 = ConnectStore(tmp_path / "logout-first-connect-race")
    relay_url5 = "https://relay.logout-race.test"
    store5.update_settings({"relay_url": relay_url5})
    store5.save_auth(
        relay_url5,
        {
            "access_token": "tok-logout-race",
            "refresh_token": "",
            "expires_at": int(time.time()) + 3600,
            "account": {"user_id": "user-1", "email": "u@example.test", "tier": "pro"},
            "auth_mode": "shared_secret",
            "relay_url": relay_url5,
        },
    )
    _, host_pub5 = cp.generate_ed25519_keypair()
    remote_id5 = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub5))
    mgr5 = ConnectManager(store=store5, direct_probe_timeout_s=0.05)
    entered_host_stop = asyncio.Event()
    release_host_stop = asyncio.Event()
    orig_host_stop = mgr5.host_runner.stop

    async def paused_host_stop():
        entered_host_stop.set()
        await release_host_stop.wait()
        await orig_host_stop()

    monkeypatch.setattr(mgr5.host_runner, "stop", paused_host_stop)
    try:
        logout_task = asyncio.create_task(mgr5.logout())
        await asyncio.wait_for(entered_host_stop.wait(), timeout=5.0)
        # Auth is already cleared before host_runner.stop() finishes
        assert store5.load_auth(relay_url5) is None
        with pytest.raises(cc.ConnectError) as exc_info5:
            await mgr5.connect_device(remote_id5)
        assert exc_info5.value.code == "not_signed_in"
        release_host_stop.set()
        await logout_task
        assert mgr5._proxies == {}
    finally:
        release_host_stop.set()
        monkeypatch.setattr(mgr5.host_runner, "stop", orig_host_stop)
        await mgr5.stop()
        store5.close()

    # 6. Token refresh started BEFORE logout() finishing during host_runner.stop() must NOT re-save auth
    store6 = ConnectStore(tmp_path / "refresh-vs-logout-race")
    relay_url6 = "https://relay.refresh-race.test"
    store6.update_settings({"relay_url": relay_url6})
    store6.save_auth(
        relay_url6,
        {
            "access_token": "tok-old",
            "refresh_token": "ref-old",
            "expires_at": int(time.time()) + 10,
            "account": {"user_id": "user-1", "email": "u@example.test", "tier": "pro"},
            "auth_mode": "supabase",
            "relay_url": relay_url6,
        },
    )
    refresh_entered = asyncio.Event()
    refresh_release = asyncio.Event()

    class _PausedRefreshTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            refresh_entered.set()
            await refresh_release.wait()
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-refreshed-stale",
                    "refresh_token": "ref-new",
                    "expires_at": int(time.time()) + 3600,
                    "account": {"user_id": "user-1", "email": "u@example.test", "tier": "pro"},
                },
            )

    mgr6 = ConnectManager(
        store=store6,
        direct_probe_timeout_s=0.05,
        relay_http_transport=_PausedRefreshTransport(),
    )
    entered_host_stop6 = asyncio.Event()
    release_host_stop6 = asyncio.Event()
    orig_host_stop6 = mgr6.host_runner.stop

    async def paused_host_stop6():
        entered_host_stop6.set()
        await release_host_stop6.wait()
        await orig_host_stop6()

    monkeypatch.setattr(mgr6.host_runner, "stop", paused_host_stop6)
    try:
        refresh_task = asyncio.create_task(mgr6._refresh_auth_if_possible(relay_url6))
        await asyncio.wait_for(refresh_entered.wait(), timeout=5.0)
        logout_task6 = asyncio.create_task(mgr6.logout())
        await asyncio.wait_for(entered_host_stop6.wait(), timeout=5.0)
        # Release refresh while logout is paused inside host_runner.stop()
        refresh_release.set()
        refreshed_result = await refresh_task
        assert refreshed_result is None
        release_host_stop6.set()
        await logout_task6
        # Cleared auth must stay cleared after logout completes
        assert store6.load_auth(relay_url6) is None
    finally:
        refresh_release.set()
        release_host_stop6.set()
        monkeypatch.setattr(mgr6.host_runner, "stop", orig_host_stop6)
        await mgr6.stop()
        store6.close()

    # 7. clear_auth() error inside logout() must still decrement _logging_out_count in finally
    store7 = ConnectStore(tmp_path / "logout-clear-error")
    relay_url7 = "https://relay.clear-err.test"
    store7.update_settings({"relay_url": relay_url7})
    mgr7 = ConnectManager(store=store7, direct_probe_timeout_s=0.05)
    orig_clear = store7.clear_auth

    def boom_clear(_url: str) -> None:
        raise PermissionError("simulated permission error")

    monkeypatch.setattr(store7, "clear_auth", boom_clear)
    try:
        with pytest.raises(PermissionError, match="simulated permission error"):
            await mgr7.logout()
        assert mgr7._logging_out_count == 0
    finally:
        monkeypatch.setattr(store7, "clear_auth", orig_clear)
        await mgr7.stop()
        store7.close()

    # 8. PKCE login started BEFORE logout() cannot re-save auth when polled AFTER logout(),
    #    and _require_access_token() rejects non-expiring tokens while stop() is in progress.
    store8 = ConnectStore(tmp_path / "pkce-logout-and-stop-token")
    relay_url8 = "https://relay.pkce-race.test"
    store8.update_settings({"relay_url": relay_url8})

    def _pkce_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/auth/start":
            return httpx.Response(
                200,
                json={
                    "login_id": "login-pre-logout",
                    "poll_token": "poll-tok-1",
                    "authorize_url": "https://relay.pkce-race.test/authorize?id=1",
                    "expires_in": 300,
                },
            )
        if request.url.path == "/v1/auth/poll":
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-should-never-save",
                    "refresh_token": "ref-1",
                    "expires_at": int(time.time()) + 3600,
                    "account": {"user_id": "u1", "email": "u@example.test", "tier": "pro"},
                },
            )
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"auth_mode": "supabase"})
        return httpx.Response(404)

    mgr8 = ConnectManager(
        store=store8,
        direct_probe_timeout_s=0.05,
        relay_http_transport=httpx.MockTransport(_pkce_handler),
    )
    try:
        started_login = await mgr8.start_auth()
        assert started_login["login_id"] == "login-pre-logout"
        await mgr8.logout()
        # Pending login was invalidated by logout() and cannot re-save auth
        with pytest.raises(cc.ConnectError) as exc_pkce:
            await mgr8.poll_auth("login-pre-logout")
        assert exc_pkce.value.code in ("login_not_found", "not_signed_in")
        assert store8.load_auth(relay_url8) is None

        # Non-expiring token is rejected while stop() is actively tearing down
        store8.save_auth(
            relay_url8,
            {
                "access_token": "tok-fresh",
                "refresh_token": "ref-fresh",
                "expires_at": int(time.time()) + 3600,
                "account": {"user_id": "u1", "email": "u@example.test", "tier": "pro"},
                "auth_mode": "supabase",
                "relay_url": relay_url8,
            },
        )
        entered_stop8 = asyncio.Event()
        release_stop8 = asyncio.Event()
        orig_host_stop8 = mgr8.host_runner.stop

        async def paused_host_stop8():
            entered_stop8.set()
            await release_stop8.wait()
            await orig_host_stop8()

        monkeypatch.setattr(mgr8.host_runner, "stop", paused_host_stop8)
        stop_task8 = asyncio.create_task(mgr8.stop())
        await asyncio.wait_for(entered_stop8.wait(), timeout=5.0)
        with pytest.raises(cc.ConnectError) as exc_tok:
            await mgr8._require_access_token(relay_url8)
        assert exc_tok.value.code == "connect_shutting_down"
        release_stop8.set()
        await stop_task8
    finally:
        await mgr8.stop()
        store8.close()


@pytest.mark.asyncio
async def test_int2_peer_auto_enable_pairing_failure_preserves_settings_and_propagates_cleanly(
    tmp_path, monkeypatch
):
    """INT-2 regression: Host peer auto-enable via start_pairing_credential_future must fail cleanly
    without leaking in-flight tracking, peer_linked state, or stale linkedEnvironmentsEnabled."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "int2-connect")
    _, _, host_dev_id = store.get_or_create_device_key()
    relay_priv, relay_pub = cp.generate_ed25519_keypair()
    client_dpop_priv, client_dpop_pub = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(client_dpop_pub)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    _, enc_pub = cp.generate_x25519_keypair()
    enc_b64 = cp.x25519_public_key_to_b64(enc_pub)
    relay_url = "https://relay.int2-peer-fail.test"

    def make_peer_assertion(suffix: str) -> str:
        proof = cp.sign_client_mint_proof(
            client_dpop_priv,
            host_device_id=host_dev_id,
            client_enc_pub=enc_b64,
            requested_role="peer",
            client_label="PeerClientLaptop",
            jti=f"cmint-int2-{suffix}",
        )
        return cp.sign_mint_assertion(
            relay_priv,
            "k-int2",
            relay_url,
            owner_sub="owner-int2",
            host_device_id=host_dev_id,
            client_device_id="dev_int2_peer_client",
            client_jkt=client_jkt,
            client_jwk=client_jwk,
            client_label="PeerClientLaptop",
            client_enc_pub=enc_b64,
            client_mint_proof=proof,
            requested_role="peer",
            jti=f"mint-int2-{suffix}",
        )

    captured_requests: list[tuple[str, str, dict[str, Any] | None]] = []
    engine_state: dict[str, Any] = {
        "linkedEnvironmentsEnabled": False,
        "mode": "managed_policy_refused",
        "pause_in_flight": False,
    }
    state_lock = threading.Lock()
    entered_mint = threading.Event()
    release_mint = threading.Event()

    def fake_engine_secret_request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 8.0,
        origin: str | None = None,
        expected_pid: int | None = None,
        expected_process_token: str | None = None,
    ) -> dict[str, Any]:
        body = dict(json_body) if json_body is not None else None
        captured_requests.append((method, path, body))
        if path == "/api/nabla/connect-info":
            with state_lock:
                enabled = bool(engine_state["linkedEnvironmentsEnabled"])
            return {
                "environmentId": "env-int2-host",
                "label": "HostBox",
                "connectProtocolVersion": 1,
                "linkedEnvironmentsEnabled": enabled,
            }
        if path == "/api/nabla/connect-pairing-credential":
            with state_lock:
                mode = str(engine_state["mode"])
                should_pause = bool(engine_state["pause_in_flight"])
            if should_pause:
                entered_mint.set()
                assert release_mint.wait(timeout=5.0)
            if mode == "managed_policy_refused":
                raise ConnectError(
                    403,
                    "managed_policy_refused",
                    "Example Corp's policy does not allow remote clients, so this server cannot create pairing links.",
                )
            if mode == "connect_pairing_failed":
                raise ConnectError(500, "connect_pairing_failed", "Could not issue a pairing credential.")
            if mode == "linked_environments_enable_failed":
                raise ConnectError(
                    500,
                    "linked_environments_enable_failed",
                    "Could not enable linked environments on this host.",
                )
            if mode == "linked_environments_disabled":
                raise ConnectError(
                    409,
                    "linked_environments_disabled",
                    "Enable linked environments on this host before minting peer credentials.",
                )
            if mode == "connect_pairing_rollback_failed":
                raise ConnectError(
                    500,
                    "connect_pairing_rollback_failed",
                    "Could not enable linked environments on this host, and rollback of the issued pairing credential did not complete.",
                )
            if mode == "ok":
                with state_lock:
                    if body and body.get("role") == "peer" and body.get("enableLinkedEnvironments") is True:
                        engine_state["linkedEnvironmentsEnabled"] = True
                return {
                    "credential": "synthetic-peer-cred-int2",
                    "environmentId": "env-int2-host",
                    "expiresAt": "2026-12-03T05:00:00Z",
                    "label": str((body or {}).get("label") or "PeerClientLaptop"),
                    "role": str((body or {}).get("role") or "peer"),
                    "access": "auto",
                }
        raise AssertionError(f"unexpected Engine path: {path}")

    monkeypatch.setattr(LocalEngineBridge, "_sync_secret_request", fake_engine_secret_request)
    bridge = LocalEngineBridge()
    mgr = ConnectManager(store=store, engine=bridge)
    mgr.host_runner._jwks_cache = {
        "issuer": relay_url,
        "keys": [cp.ed25519_public_jwk(relay_pub, "k-int2")],
    }
    mgr.host_runner._jwks_relay_url = relay_url
    mgr.host_runner._jwks_fetched_at = time.monotonic()

    try:
        # 1. Verify start_pairing_credential_future payload contract directly (client vs peer default vs explicit False).
        with state_lock:
            engine_state["mode"] = "ok"
        await bridge.start_pairing_credential_future(label="ClientBox", role="client", ttl_seconds=90)
        assert captured_requests[-1] == (
            "POST",
            "/api/nabla/connect-pairing-credential",
            {"label": "ClientBox", "role": "client", "ttlSeconds": 90},
        )
        await bridge.start_pairing_credential_future(
            label="PeerNoAuto",
            role="peer",
            ttl_seconds=90,
            enable_linked_environments=False,
        )
        assert captured_requests[-1] == (
            "POST",
            "/api/nabla/connect-pairing-credential",
            {
                "label": "PeerNoAuto",
                "role": "peer",
                "ttlSeconds": 90,
                "enableLinkedEnvironments": False,
            },
        )
        with state_lock:
            engine_state["linkedEnvironmentsEnabled"] = False

        # Approve client on Host so process_mint_assertion goes straight to start_pairing_credential_future.
        store.approve_client(
            client_jkt=client_jkt,
            client_device_id="dev_int2_peer_client",
            client_label="PeerClientLaptop",
            client_jwk=client_jwk,
        )

        # 2. Peer auto-enable fails under managed_policy_refused, connect_pairing_failed,
        #    linked_environments_enable_failed, and linked_environments_disabled:
        #    - Host sends enableLinkedEnvironments: True exactly once per request
        #    - ConnectError status/code propagate cleanly
        #    - linkedEnvironmentsEnabled remains False on Engine
        #    - No dangling in-flight mint futures remain
        for idx, (mode, expected_status) in enumerate(
            [
                ("managed_policy_refused", 403),
                ("connect_pairing_failed", 500),
                ("linked_environments_enable_failed", 500),
                ("linked_environments_disabled", 409),
                ("connect_pairing_rollback_failed", 500),
            ]
        ):
            with state_lock:
                engine_state["mode"] = mode
                engine_state["linkedEnvironmentsEnabled"] = False
            captured_requests.clear()
            with pytest.raises(ConnectError) as exc_info:
                await mgr.host_runner.process_mint_assertion(
                    make_peer_assertion(f"fail-{idx}"),
                    relay_url=relay_url,
                    owner_user_id="owner-int2",
                )
            assert exc_info.value.status == expected_status
            assert exc_info.value.code == mode
            assert captured_requests == [
                (
                    "POST",
                    "/api/nabla/connect-pairing-credential",
                    {
                        "label": "PeerClientLaptop",
                        "role": "peer",
                        "ttlSeconds": cp.CREDENTIAL_TTL_S,
                        "deviceThumbprint": client_jkt,
                        "enableLinkedEnvironments": True,
                    },
                )
            ]
            assert mgr.host_runner.has_in_flight_mints(client_jkt) is False
            info = await bridge.get_connect_info()
            assert info["linkedEnvironmentsEnabled"] is False

        # 3. Concurrent explicit enable from another session while peer mint fails mid-flight:
        #    the Host backend must never issue any rollback mutation overwriting the explicit True.
        with state_lock:
            engine_state["mode"] = "managed_policy_refused"
            engine_state["linkedEnvironmentsEnabled"] = False
            engine_state["pause_in_flight"] = True
        entered_mint.clear()
        release_mint.clear()
        captured_requests.clear()

        mint_task = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_peer_assertion("concurrent-enable"),
                relay_url=relay_url,
                owner_user_id="owner-int2",
            )
        )
        await asyncio.to_thread(entered_mint.wait, 5.0)
        assert entered_mint.is_set()
        # Simulate another session explicitly enabling Linked environments on Engine mid-flight.
        with state_lock:
            engine_state["linkedEnvironmentsEnabled"] = True
        release_mint.set()
        with pytest.raises(ConnectError) as exc_concurrent:
            await mint_task
        assert exc_concurrent.value.status == 403
        assert exc_concurrent.value.code == "managed_policy_refused"
        assert len(captured_requests) == 1
        assert (await bridge.get_connect_info())["linkedEnvironmentsEnabled"] is True

        # 4. _handle_mint_request reports a clean generic mint_failed over WS on Engine refusal.
        ws_sent: list[dict[str, Any]] = []

        async def capture_ws_send(payload: dict[str, Any]) -> None:
            ws_sent.append(dict(payload))

        with state_lock:
            engine_state["mode"] = "managed_policy_refused"
            engine_state["pause_in_flight"] = False
        monkeypatch.setattr(mgr.host_runner, "_ws_send_json", capture_ws_send)
        await mgr.host_runner._handle_mint_request(
            req_id="req-int2-refused",
            assertion=make_peer_assertion("ws-refused"),
            relay_url=relay_url,
            owner_user_id="owner-int2",
        )
        assert ws_sent == [
            {"type": "mint_response", "req_id": "req-int2-refused", "status": "error", "code": "mint_failed"}
        ]

        # 4b. _handle_mint_request logs rollback failure at ERROR level and still returns clean mint_failed.
        rollback_error_logs: list[str] = []
        ws_sent.clear()
        with state_lock:
            engine_state["mode"] = "connect_pairing_rollback_failed"
            engine_state["linkedEnvironmentsEnabled"] = False
        from backend import connect_client as _cc

        monkeypatch.setattr(
            _cc._log,
            "error",
            lambda msg, *args, **kwargs: rollback_error_logs.append(msg % args if args else str(msg)),
        )
        await mgr.host_runner._handle_mint_request(
            req_id="req-int2-rollback-fail",
            assertion=make_peer_assertion("ws-rollback-fail"),
            relay_url=relay_url,
            owner_user_id="owner-int2",
        )
        assert ws_sent == [
            {"type": "mint_response", "req_id": "req-int2-rollback-fail", "status": "error", "code": "mint_failed"}
        ]
        assert any("connect_pairing_rollback_failed" in line for line in rollback_error_logs)
        assert mgr.host_runner.has_in_flight_mints(client_jkt) is False
        assert (await bridge.get_connect_info())["linkedEnvironmentsEnabled"] is False

        # 4c. Concurrent enable -> disable on Engine while peer auto-enable is in flight:
        #     Engine returns 409 linked_environments_disabled and Host propagates cleanly
        #     with linkedEnvironmentsEnabled remaining False.
        with state_lock:
            engine_state["mode"] = "linked_environments_disabled"
            engine_state["linkedEnvironmentsEnabled"] = False
            engine_state["pause_in_flight"] = True
        entered_mint.clear()
        release_mint.clear()
        captured_requests.clear()

        flip_flop_task = asyncio.create_task(
            mgr.host_runner.process_mint_assertion(
                make_peer_assertion("concurrent-enable-disable"),
                relay_url=relay_url,
                owner_user_id="owner-int2",
            )
        )
        await asyncio.to_thread(entered_mint.wait, 5.0)
        assert entered_mint.is_set()
        with state_lock:
            engine_state["linkedEnvironmentsEnabled"] = True
            engine_state["linkedEnvironmentsEnabled"] = False
        release_mint.set()
        with pytest.raises(ConnectError) as exc_flip_flop:
            await flip_flop_task
        assert exc_flip_flop.value.status == 409
        assert exc_flip_flop.value.code == "linked_environments_disabled"
        assert mgr.host_runner.has_in_flight_mints(client_jkt) is False
        assert (await bridge.get_connect_info())["linkedEnvironmentsEnabled"] is False

        # 5. Client-side enable_peer_link does not call engine.link_peer or set peer_linked when mint fails.
        link_peer_calls: list[Any] = []

        async def fail_connect_device(device_id: str, *, requested_role: str = "client", manual_connect: bool = False, _wait=None):
            assert requested_role == "peer"
            raise ConnectError(502, "mint_failed", "Could not connect to remote computer: mint_failed")

        async def record_link_peer(*args, **kwargs):
            link_peer_calls.append((args, kwargs))
            return {"ok": True}

        store.upsert_saved_device(
            device_id="dev_remote_host_int2",
            name="RemoteHost",
            engine_environment_id="env-remote-int2",
            local_proxy_port=45123,
            peer_linked=False,
        )
        monkeypatch.setattr(mgr, "connect_device", fail_connect_device)
        monkeypatch.setattr(mgr.engine, "link_peer", record_link_peer)
        with pytest.raises(ConnectError) as exc_link:
            await mgr.enable_peer_link("dev_remote_host_int2")
        assert exc_link.value.code == "mint_failed"
        assert link_peer_calls == []
        saved_after = store.get_saved_device("dev_remote_host_int2")
        assert saved_after is not None and saved_after["peer_linked"] is False
    finally:
        await mgr.stop()


# ── 13. Direct Pairing Diagnostics (HTTPS, Mode 2, Cert, Outdated Engine) ────


@pytest.mark.asyncio
async def test_direct_pairing_diagnostics_distinguish_all_failure_causes(tmp_path, monkeypatch):
    """Direct pairing diagnostics distinctly classify HTTPS missing, Mode 2, untrusted cert, CORS, outdated engine, and offline redeem failures without altering permissions."""
    import ssl

    from backend import connect_client as cc

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    origin = "https://workstation.tailnet.ts.net"

    class _RaisingClient:
        def __init__(self, exc: BaseException) -> None:
            self._exc = exc

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def options(self, *_a, **_kw):
            raise self._exc

        async def get(self, *_a, **_kw):
            raise self._exc

    class _ResponderClient:
        def __init__(self, responder) -> None:
            self._responder = responder

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def options(self, url, headers=None):
            return self._responder("OPTIONS", url, headers or {})

        async def post(self, url, headers=None, json=None):
            return self._responder("POST", url, headers or {})

        async def get(self, url, headers=None):
            return self._responder("GET", url, headers or {})

    bridge = LocalEngineBridge()

    # 1. Untrusted TLS certificate (wrapped inside httpx.ConnectError, matching real httpcore behavior)
    cert_err = httpx.ConnectError("SSL: CERTIFICATE_VERIFY_FAILED")
    cert_err.__cause__ = ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _RaisingClient(cert_err))
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "tls_untrusted")

    # 2. Non-cert TLS handshake error (e.g. plain HTTP speaking on an https:// URL)
    tls_err = httpx.ConnectError("SSL: WRONG_VERSION_NUMBER")
    tls_err.__cause__ = ssl.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version number")
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _RaisingClient(tls_err))
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "tls_error")

    # 3. Non-private DNS resolution blocked by SSRF guard
    ssrf_err = ConnectError(502, "direct_ssrf_blocked", "disallowed IP")
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _RaisingClient(ssrf_err))
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "non_private_endpoint")

    # 4. Endpoint unreachable / connection timeout
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _RaisingClient(httpx.ConnectTimeout("timed out")))
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "endpoint_unreachable")

    # 5. Mode 2 browser reverse proxy (403 remote_refused / loopback_only / Mode 2 detail)
    def _mode2_responder(method, url, _headers):
        return httpx.Response(403, json={"error": {"code": "remote_refused"}, "detail": "This engine does not accept this remote request."})

    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _ResponderClient(_mode2_responder))
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "mode2_browser_proxy")

    monkeypatch.setattr(
        cc,
        "_direct_tls_http_client",
        lambda *a, **kw: _ResponderClient(
            lambda *_a: httpx.Response(403, json={"error": {"code": "loopback_only"}, "detail": "loopback only"})
        ),
    )
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "mode2_browser_proxy")

    # 5b. Generic HTTP 403 without Mode 2 evidence MUST NOT be misclassified as mode2_browser_proxy
    monkeypatch.setattr(
        cc,
        "_direct_tls_http_client",
        lambda *a, **kw: _ResponderClient(lambda *_a: httpx.Response(403, text="<html>403 Forbidden</html>")),
    )
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "endpoint_forbidden")

    monkeypatch.setattr(
        cc,
        "_direct_tls_http_client",
        lambda *a, **kw: _ResponderClient(
            lambda *_a: httpx.Response(403, json={"error": {"code": "waf_blocked"}, "detail": "Denied by ACL"})
        ),
    )
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "endpoint_forbidden")

    monkeypatch.setattr(
        cc,
        "_direct_tls_http_client",
        lambda *a, **kw: _ResponderClient(
            lambda *_a: httpx.Response(403, json={"error": {"code": "connect_path_refused"}, "detail": "path refused"})
        ),
    )
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "endpoint_forbidden")

    # 6. Outdated engine endpoint (404 on /oauth/token)
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _ResponderClient(lambda *_a: httpx.Response(404)))
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "engine_outdated")

    # 7. CORS blocked (204 without Access-Control-Allow-Origin: *)
    def _cors_responder(method, url, _headers):
        return httpx.Response(204, headers={"Access-Control-Allow-Origin": "https://only-one.example"})

    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _ResponderClient(_cors_responder))
    assert await bridge._probe_pairing_https_endpoint_detailed(origin) == (False, "cors_blocked")

    # 8. ConnectManager.get_status() + create_pairing_link() surface distinct structured diagnostics
    async def _run_status_case(
        case_name: str,
        *,
        connect_info_fn,
        probe_fn=None,
        expected_code: str,
        expected_cleartext_only: bool = False,
        expected_supported: bool | None = True,
    ):
        store = ConnectStore(tmp_path / f"diag-{case_name}")
        store.update_settings({"direct_mode": "private", "device_name": "DiagBox"})
        br = LocalEngineBridge(connect_info_fn=connect_info_fn, pairing_https_probe=probe_fn)
        mgr = ConnectManager(store=store, engine=br)
        try:
            st = await mgr.get_status()
            td = st["this_device"]
            assert td["lan_endpoints"] == []
            assert td["engine_connect_supported"] is expected_supported
            diag = td["direct_pairing_diagnostic"]
            assert diag is not None
            assert diag["code"] == expected_code
            assert diag["cleartext_only"] is expected_cleartext_only
            assert diag["summary"] and diag["detail"] and diag["action"]
            if expected_supported is True:
                with pytest.raises(ConnectError) as exc_link:
                    await mgr.create_pairing_link()
                assert exc_link.value.status == 400
                assert exc_link.value.code == "no_encrypted_pairing_endpoint"
                assert exc_link.value.extra["diagnostic"]["code"] == expected_code
            elif expected_supported is False:
                with pytest.raises(ConnectError) as exc_old:
                    await mgr.create_pairing_link()
                assert exc_old.value.code in ("engine_connect_unsupported", "engine_error")
        finally:
            await mgr.stop()
            store.close()

    # 8a. HTTPS not configured (zero endpoints)
    await _run_status_case(
        "no-https-empty",
        connect_info_fn=lambda: asyncio.sleep(0, result={"environmentId": "env-1", "connectProtocolVersion": 1, "directEndpoints": []}),
        expected_code="https_not_configured",
        expected_cleartext_only=False,
    )
    # 8b. HTTPS not configured (only cleartext HTTP LAN/Tailscale endpoints)
    await _run_status_case(
        "cleartext-only",
        connect_info_fn=lambda: asyncio.sleep(
            0,
            result={
                "environmentId": "env-1",
                "connectProtocolVersion": 1,
                "directEndpoints": [
                    {"kind": "lan", "httpBaseUrl": "http://192.168.1.40:43773"},
                    {"kind": "tailnet", "httpBaseUrl": "http://100.100.1.40:43773"},
                ],
            },
        ),
        expected_code="https_not_configured",
        expected_cleartext_only=True,
    )
    # 8c. Mode 2 browser proxy refusal
    await _run_status_case(
        "mode2-proxy",
        connect_info_fn=lambda: asyncio.sleep(
            0,
            result={
                "environmentId": "env-1",
                "connectProtocolVersion": 1,
                "directEndpoints": [{"kind": "https", "httpsBaseUrl": origin}],
            },
        ),
        probe_fn=lambda _u: asyncio.sleep(0, result=(False, "mode2_browser_proxy")),
        expected_code="mode2_browser_proxy",
    )
    # 8d. Untrusted certificate
    await _run_status_case(
        "tls-untrusted",
        connect_info_fn=lambda: asyncio.sleep(
            0,
            result={
                "environmentId": "env-1",
                "connectProtocolVersion": 1,
                "directEndpoints": [{"kind": "https", "httpsBaseUrl": origin}],
            },
        ),
        probe_fn=lambda _u: asyncio.sleep(0, result=(False, "tls_untrusted")),
        expected_code="tls_untrusted",
    )
    # 8e. Outdated engine (missing connectProtocolVersion)
    await _run_status_case(
        "engine-outdated-proto",
        connect_info_fn=lambda: asyncio.sleep(0, result={"environmentId": "env-1", "directEndpoints": []}),
        expected_code="engine_outdated",
        expected_supported=False,
    )
    # 8f. Outdated engine (404 on /api/nabla/connect-info)
    async def _raise_404():
        raise ConnectError(404, "engine_error", "Local chat engine returned 404")

    await _run_status_case(
        "engine-outdated-404",
        connect_info_fn=_raise_404,
        expected_code="engine_outdated",
        expected_supported=False,
    )
    # 8g. Engine unreachable
    async def _raise_unreachable():
        raise ConnectError(502, "engine_unreachable", "Local chat engine is not running")

    await _run_status_case(
        "engine-unreachable",
        connect_info_fn=_raise_unreachable,
        expected_code="engine_unreachable",
        expected_supported=None,
    )

    # 9. Direct offline pairing redeem surfaces tls_untrusted / mode2_browser_proxy / engine_outdated cleanly
    _, eng_pub = cp.generate_ed25519_keypair()
    eng_pub_b64 = cp.ed25519_public_key_to_b64(eng_pub)
    offline_code = cp.encode_offline_pairing_code(
        {
            "endpoints": [origin],
            "environment_id": "env-offline-diag",
            "credential": "cred-offline-diag",
            "label": "Remote Host",
            "expires_at": int(time.time()) + 120,
            "protocol_version": cp.PROTOCOL_VERSION,
            "engine_signing_public_key": eng_pub_b64,
        }
    )

    redeem_store = ConnectStore(tmp_path / "diag-redeem")
    redeem_mgr = ConnectManager(store=redeem_store, direct_probe_timeout_s=0.5)
    try:
        # Untrusted cert during redeem -> 502 direct_unreachable with tls_untrusted diagnostic
        monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _RaisingClient(cert_err))
        with pytest.raises(ConnectError) as exc_cert:
            await redeem_mgr.redeem_direct_pairing(offline_code)
        assert exc_cert.value.status == 502 and exc_cert.value.code == "direct_unreachable"
        assert exc_cert.value.extra["diagnostic"]["code"] == "tls_untrusted"
        assert "certificate" in exc_cert.value.message.lower()

        # Mode 2 403 refusal during redeem -> 502 direct_unreachable with mode2_browser_proxy diagnostic
        monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _ResponderClient(_mode2_responder))
        with pytest.raises(ConnectError) as exc_m2:
            await redeem_mgr.redeem_direct_pairing(offline_code)
        assert exc_m2.value.status == 502 and exc_m2.value.code == "direct_unreachable"
        assert exc_m2.value.extra["diagnostic"]["code"] == "mode2_browser_proxy"
        assert "mode 2" in exc_m2.value.message.lower()

        # Outdated remote engine (200 descriptor without directProof) -> engine_outdated diagnostic
        monkeypatch.setattr(
            cc,
            "_direct_tls_http_client",
            lambda *a, **kw: _ResponderClient(
                lambda *_a: httpx.Response(200, json={"environmentId": "env-offline-diag"})
            ),
        )
        with pytest.raises(ConnectError) as exc_ver:
            await redeem_mgr.redeem_direct_pairing(offline_code)
        assert exc_ver.value.status == 502 and exc_ver.value.code == "direct_unreachable"
        assert exc_ver.value.extra["diagnostic"]["code"] == "engine_outdated"

        # Generic 403 during redeem -> 502 direct_unreachable with endpoint_forbidden (NOT mode2_browser_proxy)
        monkeypatch.setattr(
            cc,
            "_direct_tls_http_client",
            lambda *a, **kw: _ResponderClient(lambda *_a: httpx.Response(403, text="Forbidden")),
        )
        with pytest.raises(ConnectError) as exc_403:
            await redeem_mgr.redeem_direct_pairing(offline_code)
        assert exc_403.value.status == 502 and exc_403.value.code == "direct_unreachable"
        assert exc_403.value.extra["diagnostic"]["code"] == "endpoint_forbidden"
    finally:
        await redeem_mgr.stop()
        redeem_store.close()


@pytest.mark.asyncio
async def test_direct_local_proxy_never_leaks_diagnostics_and_preserves_dev_error_contract(tmp_path, monkeypatch):
    """P1/P2 regression: LocalDeviceProxy HTTP errors stay identical to dev with zero diagnostic leakage.

    Unauthenticated loopback callers hitting a direct-only local proxy (including one restored
    on startup via ConnectManager._restore_saved_proxies) whose probe fails MUST NOT receive
    Direct failure classifications, candidate counts, or detailed diagnostic messages;
    diagnostics are restricted to owner-authenticated /api/connect/* admin endpoints.
    Also locks exact dev error-code priority when both cleartext and failing HTTPS endpoints exist.
    """
    import ssl
    import backend.connect_client as cc

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    _, eng_pub = cp.generate_ed25519_keypair()
    eng_pub_b64 = cp.ed25519_public_key_to_b64(eng_pub)
    https_origin = "https://direct-proxy-leak.tail1234.ts.net"

    class _RaisingClient:
        def __init__(self, exc: BaseException):
            self._exc = exc

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, *_a, **_kw):
            raise self._exc

    cert_err = httpx.ConnectError("TLS verify failed")
    cert_err.__cause__ = ssl.SSLCertVerificationError(1, "CERTIFICATE_VERIFY_FAILED")
    monkeypatch.setattr(cc, "_direct_tls_http_client", lambda *a, **kw: _RaisingClient(cert_err))

    store = ConnectStore(tmp_path / "proxy-leak-check")
    proxy_https_only = cc.LocalDeviceProxy(
        device_id="dev-direct-https-only",
        name="Direct Only",
        expected_environment_id="env-direct-only",
        store=store,
        host_public_key_ed25519=None,
        engine_signing_public_key=eng_pub_b64,
        relay_url=None,
        direct_endpoints=[https_origin],
        prefer_direct=True,
        direct_only=True,
        direct_probe_timeout_s=0.5,
    )
    proxy_mixed = cc.LocalDeviceProxy(
        device_id="dev-direct-mixed",
        name="Direct Mixed",
        expected_environment_id="env-direct-mixed",
        store=store,
        host_public_key_ed25519=None,
        engine_signing_public_key=eng_pub_b64,
        relay_url=None,
        direct_endpoints=["http://100.64.0.10:3773", https_origin],
        prefer_direct=True,
        direct_only=True,
        direct_probe_timeout_s=0.5,
    )
    # Also exercise the saved-device startup restore path (_restore_saved_proxies)
    restore_port = 0
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            cand = int(s.getsockname()[1])
            if 1024 <= cand <= 65535 and cand not in cc.FORBIDDEN_PORTS:
                restore_port = cand
                break
    assert restore_port >= 1024
    restore_store = ConnectStore(tmp_path / "proxy-leak-restored")
    restore_store.upsert_saved_device(
        device_id="dev-restored-direct",
        name="Restored Direct Host",
        public_key_ed25519=None,
        engine_signing_public_key=eng_pub_b64,
        engine_environment_id="env-restored-direct",
        relay_url=None,
        direct_endpoints=[https_origin],
        local_proxy_port=restore_port,
        auto_connect=True,
    )
    restore_mgr = ConnectManager(store=restore_store, direct_probe_timeout_s=0.5)
    try:
        await proxy_https_only.start()
        await proxy_mixed.start()
        await restore_mgr.start()
        # Wait deterministically for startup restore + initial background probe to complete
        deadline = time.monotonic() + 5.0
        while restore_mgr._proxies.get("dev-restored-direct") is None and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        restored_proxy = restore_mgr._proxies.get("dev-restored-direct")
        assert restored_proxy is not None
        if restore_mgr._restore_tasks:
            await asyncio.gather(*list(restore_mgr._restore_tasks), return_exceptions=True)

        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
            # 1. Failing HTTPS-only direct proxy -> exact dev 502 direct_unreachable, ZERO diagnostic fields
            for target_origin in (proxy_https_only.origin, restored_proxy.origin):
                res_https = await http.get(f"{target_origin}/api/auth/session")
                assert res_https.status_code == 502
                body_https = res_https.json()
                assert body_https == {
                    "error": {
                        "code": "direct_unreachable",
                        "message": "Direct LAN/Tailscale endpoint is not reachable",
                    },
                    "detail": "Direct LAN/Tailscale endpoint is not reachable",
                }
                assert "diagnostic" not in body_https
                raw_https = res_https.text.lower()
                for leaked_token in ("tls_untrusted", "cleartext_candidates", "https_candidates", "certificate", https_origin):
                    assert leaked_token not in raw_https

            # 2. Cleartext rejected + failing HTTPS direct proxy -> exact dev 502 direct_tls_required, ZERO diagnostic fields
            res_mixed = await http.get(f"{proxy_mixed.origin}/api/auth/session")
            assert res_mixed.status_code == 502
            body_mixed = res_mixed.json()
            assert body_mixed == {
                "error": {
                    "code": "direct_tls_required",
                    "message": "Direct forwarding requires HTTPS/WSS TLS or verified local loopback transport",
                },
                "detail": "Direct forwarding requires HTTPS/WSS TLS or verified local loopback transport",
            }
            assert "diagnostic" not in body_mixed
            raw_mixed = res_mixed.text.lower()
            for leaked_token in ("tls_untrusted", "cleartext_candidates", "https_candidates", "certificate", https_origin):
                assert leaked_token not in raw_mixed
    finally:
        await restore_mgr.stop()
        restore_store.close()
        await proxy_https_only.stop()
        await proxy_mixed.stop()
        store.close()


@pytest.mark.asyncio
async def test_a_sign_in_outlasts_questions_that_do_not_come_through(tmp_path, monkeypatch):
    """The person is still in the browser. A lost connection, a relay that restarts behind its proxy and five people who sign in from one
    office (429) are over in a moment, but the screen ends the sign-in at the first error it is told."""
    from unittest.mock import AsyncMock

    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    signed_in = {"access_token": "t", "refresh_token": "r", "expires_at": int(time.time()) + 3600, "account": {"user_id": "u", "email": "u@example.test"}}
    answers = iter([202, None, 429, 502, 503, 200, 401])

    def relay(request):
        if request.url.path == "/v1/auth/start":
            return httpx.Response(200, json={"login_id": "login", "poll_token": "poll", "authorize_url": "https://relay.example/go", "expires_in": 300})
        if request.url.path != "/v1/auth/poll":
            return httpx.Response(200, json={"auth_mode": "supabase"})
        status = next(answers)
        if status is None:
            raise httpx.ConnectError("the network is away")
        return httpx.Response(status, json=signed_in if status == 200 else {"detail": "rate_limited"})

    mgr = ConnectManager(connect_dir=tmp_path, relay_http_transport=httpx.MockTransport(relay))
    monkeypatch.setattr(mgr, "_sync_host_runner", AsyncMock())
    try:
        login = (await mgr.start_auth(relay_url="https://relay.example"))["login_id"]
        for _ in range(5):
            assert await mgr.poll_auth(login) == (202, {"status": "pending"})
        assert (await mgr.poll_auth(login))[1]["status"] == "authenticated"

        login = (await mgr.start_auth())["login_id"]
        for status in (401, 404):  # refused, and then over
            with pytest.raises(ConnectError) as refused:
                await mgr.poll_auth(login)
            assert refused.value.status == status
    finally:
        await mgr.stop()
        mgr.close()


@pytest.mark.asyncio
async def test_poll_auth_auto_enables_host_unless_explicitly_disabled(tmp_path, monkeypatch):
    """First-time Google/Connect sign-in enables host_enabled automatically while respecting explicit opt-out."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")

    def _relay_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/auth/start":
            return httpx.Response(
                200,
                json={
                    "login_id": "login-auto-host",
                    "poll_token": "poll-auto-host",
                    "authorize_url": "https://relay.example.test/auth/go/login-auto-host",
                    "expires_in": 300,
                },
            )
        if request.url.path == "/v1/auth/poll":
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-auto-host",
                    "refresh_token": "ref-auto-host",
                    "expires_at": int(time.time()) + 3600,
                    "account": {"user_id": "u-auto", "email": "owner@example.test", "tier": "pro"},
                },
            )
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"auth_mode": "supabase"})
        return httpx.Response(404)

    class _FakeEngine:
        async def verify_connect_capability(self):
            return {"connectProtocolVersion": 1, "environmentId": "env-local-auto"}

    # 1. Fresh store: default host_enabled=False, then poll_auth auto-enables host_enabled=True
    store1 = ConnectStore(tmp_path / "auto-host-1")
    store1.update_settings({"relay_url": "https://relay.example.test"})
    assert store1.get_settings()["host_enabled"] is False
    assert store1.has_setting("host_enabled") is False
    mgr1 = ConnectManager(
        store=store1,
        engine=_FakeEngine(),
        direct_probe_timeout_s=0.05,
        relay_http_transport=httpx.MockTransport(_relay_handler),
    )
    started_hosts: list[bool] = []

    async def _noop_sync():
        started_hosts.append(bool(store1.get_settings()["host_enabled"]))

    monkeypatch.setattr(mgr1, "_sync_host_runner", _noop_sync)
    try:
        started = await mgr1.start_auth()
        status_code, doc = await mgr1.poll_auth(started["login_id"])
        assert status_code == 200 and doc["status"] == "authenticated"
        assert store1.get_settings()["host_enabled"] is True
        assert store1.has_setting("host_enabled") is True
        assert started_hosts == [True]
    finally:
        await mgr1.stop()
        store1.close()

    # 2. Explicit user opt-out (host_enabled=False persisted) is preserved across sign-in
    store2 = ConnectStore(tmp_path / "auto-host-2")
    store2.update_settings({"relay_url": "https://relay.example.test", "host_enabled": False})
    assert store2.has_setting("host_enabled") is True
    mgr2 = ConnectManager(
        store=store2,
        engine=_FakeEngine(),
        direct_probe_timeout_s=0.05,
        relay_http_transport=httpx.MockTransport(_relay_handler),
    )
    async def _noop_sync2():
        pass

    monkeypatch.setattr(mgr2, "_sync_host_runner", _noop_sync2)
    try:
        started2 = await mgr2.start_auth()
        status_code2, _ = await mgr2.poll_auth(started2["login_id"])
        assert status_code2 == 200
        assert store2.get_settings()["host_enabled"] is False
    finally:
        await mgr2.stop()
        store2.close()
