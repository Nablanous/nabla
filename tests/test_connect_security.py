"""Mandatory negative security tests for Nabla Connect (D684 Unit C3).

Covers:
  1. Forged Cookie, X-Nabla-Embed-Secret, X-Forwarded-For, Forwarded, X-Real-IP,
     CF-*, Tailscale-*, Ngrok-*, and forged X-Nabla-Connect-Tunnel headers sent by
     Client over tunnel are ALL stripped before reaching Host Engine (only Host's
     authentic per-boot X-Nabla-Connect-Tunnel reaches Engine — both HTTP & WS).
  2. Client loopback proxy rejects DNS-rebinding Host headers (403 invalid_host).
  3. Client loopback proxy rejects cross-origin browser Origin headers on both HTTP
     and WebSocket upgrades (403 origin_not_allowed / WS close before accept).
  4. Host Mint Assertion jti replay is rejected atomically.
  5. Tampered Host Ed25519 tunnel handshake signature (simulated MITM Relay) causes
     Client to abort immediately without sending any app data.
  6. Public IP, cloud metadata 169.254.169.254, loopback 127.0.0.1 / ::1, link-local
     fe80::1, and DNS hostnames in direct_endpoints / offline pairing codes are
     rejected by the SSRF guard with zero outbound connections.
  7. Zero raw tokens leaked in GET /api/connect/status.
  8. Unapproved client session_open is rejected by Host defense-in-depth gate.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import uvicorn
import websockets
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.testclient import TestClient

from backend import connect_protocol as cp
from backend.connect_client import (
    FORBIDDEN_PORTS,
    TUNNEL_HEADER,
    ConnectManager,
    LocalDeviceProxy,
    LocalEngineBridge,
    _ClientRelayTunnel,
)
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig
from backend.connect_store import ConnectStore
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth


def _free_port() -> int:
    for _ in range(64):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in FORBIDDEN_PORTS:
            return port
    raise RuntimeError("no free port")


class _LiveServer:
    def __init__(self, app: Any, port: int) -> None:
        self.port = port
        self._server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
        )
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    @property
    def http_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> _LiveServer:
        self._thread.start()
        deadline = time.monotonic() + 10.0
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("server did not start")
            time.sleep(0.02)
        return self

    def __exit__(self, *_exc) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5.0)


# ── 1, 2, 3: Header Stripping, DNS Rebinding Defense, Cross-Origin Defense ───


@pytest.mark.asyncio
async def test_forged_headers_stripped_and_proxy_blocks_dns_rebinding_and_cross_origin(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    shared_secret = "sec-test-shared-secret-8899"
    authentic_tunnel_secret = "f" * 64
    host_env_id = "env-sec-001"
    captured_http_headers: list[dict[str, str]] = []
    captured_ws_headers: list[dict[str, str]] = []

    engine_app = FastAPI()

    @engine_app.get("/api/inspect")
    async def inspect_http(request: Request):
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        captured_http_headers.append(hdrs)
        return {"ok": True, "headers": hdrs}

    @engine_app.websocket("/ws")
    async def inspect_ws(websocket: WebSocket):
        hdrs = {k.lower(): v for k, v in websocket.headers.items()}
        captured_ws_headers.append(hdrs)
        await websocket.accept()
        try:
            msg = await websocket.receive_text()
            await websocket.send_text(f"ok:{msg}")
        except WebSocketDisconnect:
            pass

    relay_port = _free_port()
    relay_url = f"http://127.0.0.1:{relay_port}"
    relay_app = create_relay_app(
        RelayConfig(
            public_url=relay_url,
            auth_mode="shared_secret",
            data_dir=tmp_path / "relay-sec",
            shared_secret=shared_secret,
        )
    )
    engine_port = _free_port()

    async def mint_cred(label: str, role: str, ttl_s: int):
        return {"credential": "sec-cred-1", "environmentId": host_env_id, "expiresAt": int(time.time()) + ttl_s}

    async def connect_info():
        return {
            "environmentId": host_env_id,
            "connectProtocolVersion": 1,
            "label": "SecHost",
            "directEndpoints": [],
            "directMode": "off",
        }

    host_mgr = ConnectManager(
        connect_dir=tmp_path / "host-sec",
        engine=LocalEngineBridge(
            engine_origin_provider=lambda: f"http://127.0.0.1:{engine_port}",
            tunnel_secret_provider=lambda: authentic_tunnel_secret,
            connect_info_fn=connect_info,
            mint_credential_fn=mint_cred,
        ),
    )
    client_mgr = ConnectManager(
        connect_dir=tmp_path / "client-sec",
        allowed_proxy_origins={"http://127.0.0.1:47218", "http://localhost:5173"},
    )

    with _LiveServer(relay_app, relay_port), _LiveServer(engine_app, engine_port):
        try:
            await host_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            await host_mgr.update_settings({"host_enabled": True, "require_device_approval": False})
            assert await host_mgr.host_runner.wait_connected(timeout=8.0) is True
            host_dev_id = (await host_mgr.get_status())["this_device"]["device_id"]

            await client_mgr.login_shared_secret(shared_secret=shared_secret, relay_url=relay_url)
            status_code, conn = await client_mgr.connect_device(host_dev_id)
            assert status_code == 200
            proxy_origin = conn["proxy_origin"]
            proxy_port = urlsplit(proxy_origin).port
            assert proxy_port is not None

            # 1a. Forged HTTP headers sent by Client over tunnel are ALL stripped before Host Engine!
            forged = {
                "Cookie": "nabla_engine_session=forged_cookie_value",
                "X-Nabla-Embed-Secret": "forged_embed_secret",
                "X-Nabla-Connection-Key": "forged_conn_key",
                "X-Nabla-Connect-Tunnel": "forged_tunnel_secret_attacker",
                "X-Nabla-Custom": "forged_nabla_prefix",
                "X-Forwarded-For": "203.0.113.5",
                "Forwarded": "for=203.0.113.5",
                "X-Real-IP": "203.0.113.5",
                "CF-Connecting-IP": "203.0.113.5",
                "Tailscale-User-Login": "attacker@example.com",
                "Ngrok-Skip-Browser-Warning": "true",
                "Authorization": "Bearer legit-engine-token",
            }
            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as http:
                r = await http.get(f"{proxy_origin}/api/inspect", headers=forged)
                assert r.status_code == 200
                received = captured_http_headers[-1]
                assert received.get(TUNNEL_HEADER.lower()) == authentic_tunnel_secret
                assert received.get("authorization") == "Bearer legit-engine-token"
                for forbidden in (
                    "cookie",
                    "x-nabla-embed-secret",
                    "x-nabla-connection-key",
                    "x-nabla-custom",
                    "x-forwarded-for",
                    "forwarded",
                    "x-real-ip",
                    "cf-connecting-ip",
                    "tailscale-user-login",
                    "ngrok-skip-browser-warning",
                ):
                    assert forbidden not in received, f"forged header leaked to Engine: {forbidden}"

            # 1b. Forged WS upgrade headers are ALSO stripped before Host Engine!
            async with websockets.connect(
                f"ws://127.0.0.1:{proxy_port}/ws",
                additional_headers={
                    "Cookie": "nabla_engine_session=forged",
                    "X-Nabla-Embed-Secret": "forged",
                    "X-Nabla-Connect-Tunnel": "forged",
                    "X-Forwarded-For": "203.0.113.9",
                    "Origin": "http://127.0.0.1:47218",
                },
                proxy=None,
            ) as ws:
                await ws.send("hello")
                assert await asyncio.wait_for(ws.recv(), timeout=5.0) == "ok:hello"
            ws_hdrs = captured_ws_headers[-1]
            assert ws_hdrs.get(TUNNEL_HEADER.lower()) == authentic_tunnel_secret
            assert "cookie" not in ws_hdrs
            assert "x-nabla-embed-secret" not in ws_hdrs
            assert "x-forwarded-for" not in ws_hdrs

            # 2. DNS Rebinding defense on Client loopback proxy -> 403 invalid_host!
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                rebinding = await http.get(
                    f"{proxy_origin}/api/inspect",
                    headers={"Host": f"evil.example:{proxy_port}"},
                )
                assert rebinding.status_code == 403
                assert rebinding.json()["error"]["code"] == "invalid_host"

                wrong_port = await http.get(
                    f"{proxy_origin}/api/inspect",
                    headers={"Host": "127.0.0.1:65432"},
                )
                assert wrong_port.status_code == 403
                assert wrong_port.json()["error"]["code"] == "invalid_host"

            # 3a. Cross-Origin HTTP defense -> 403 origin_not_allowed!
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                evil_origin = await http.get(
                    f"{proxy_origin}/api/inspect",
                    headers={"Origin": "https://evil.example"},
                )
                assert evil_origin.status_code == 403
                assert evil_origin.json()["error"]["code"] == "origin_not_allowed"

                # Allowed local origin passes
                good_origin = await http.get(
                    f"{proxy_origin}/api/inspect",
                    headers={"Origin": "http://127.0.0.1:47218"},
                )
                assert good_origin.status_code == 200

            # 3b. Cross-Origin WebSocket upgrade defense -> rejected before accept!
            with pytest.raises(Exception):
                async with websockets.connect(
                    f"ws://127.0.0.1:{proxy_port}/ws",
                    origin="https://evil.example",
                    proxy=None,
                ) as bad_ws:
                    await bad_ws.recv()
        finally:
            await client_mgr.stop()
            await host_mgr.stop()
            client_mgr.close()
            host_mgr.close()


# ── 4. Host Mint Assertion JTI Replay Rejection ──────────────────────────────


@pytest.mark.asyncio
async def test_host_mint_assertion_jti_replay_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    relay_priv, relay_pub = cp.generate_ed25519_keypair()
    relay_kid = "relay-kid-replay-1"
    relay_issuer = "https://relay.example.test"

    store = ConnectStore(tmp_path / "host-replay")
    _, _, host_device_id = store.get_or_create_device_key()
    dpop_priv, _ = cp.generate_dpop_keypair()
    client_jwk = cp.dpop_public_jwk(dpop_priv)
    client_jkt = cp.compute_dpop_jkt(client_jwk)
    _, client_enc_pub = cp.generate_x25519_keypair()

    mgr = ConnectManager(store=store)
    # Seed cached JWKS on HostTunnelRunner directly so test runs offline
    mgr.host_runner._jwks_cache = {
        "issuer": relay_issuer,
        "protocol_version": cp.PROTOCOL_VERSION,
        "keys": [cp.ed25519_public_jwk(relay_pub, relay_kid)],
    }
    mgr.host_runner._jwks_relay_url = relay_issuer
    mgr.host_runner._jwks_fetched_at = time.monotonic()

    client_enc_pub_b64 = cp.x25519_public_key_to_b64(client_enc_pub)
    client_mint_proof = cp.sign_client_mint_proof(
        dpop_priv,
        host_device_id=host_device_id,
        client_enc_pub=client_enc_pub_b64,
        requested_role="client",
        client_label="Client A",
    )
    assertion = cp.sign_mint_assertion(
        relay_priv,
        relay_kid,
        relay_issuer,
        owner_sub="owner-1",
        host_device_id=host_device_id,
        client_device_id="dev_client_a",
        client_jkt=client_jkt,
        client_jwk=client_jwk,
        client_label="Client A",
        client_enc_pub=client_enc_pub_b64,
        client_mint_proof=client_mint_proof,
        requested_role="client",
        jti="unique-jti-replay-test-1",
    )

    try:
        # First presentation succeeds (returns approval_required since require_device_approval=True)
        first = await mgr.host_runner.process_mint_assertion(
            assertion,
            relay_url=relay_issuer,
            owner_user_id="owner-1",
        )
        assert first["status"] == "approval_required"

        # Exact replay with same jti is rejected immediately!
        with pytest.raises(cp.MintAssertionError) as exc_info:
            await mgr.host_runner.process_mint_assertion(
                assertion,
                relay_url=relay_issuer,
                owner_user_id="owner-1",
            )
        assert exc_info.value.code == "jti_replay"
    finally:
        store.close()


# ── 5. Tampered Host Ed25519 Handshake Signature (Simulated MITM Relay) ──────


@pytest.mark.asyncio
async def test_client_aborts_on_tampered_host_ed25519_handshake_signature(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    real_host_priv, real_host_pub = cp.generate_ed25519_keypair()
    real_host_device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(real_host_pub))
    real_host_pub_b64 = cp.ed25519_public_key_to_b64(real_host_pub)

    # Rogue MITM Relay intercepts client's HS_CLIENT and signs HS_HOST with an attacker's Ed25519 key!
    attacker_priv, _ = cp.generate_ed25519_keypair()
    mitm_received_app_frames: list[bytes] = []

    mitm_app = FastAPI()

    @mitm_app.websocket("/v1/tunnel/client/{device_id}")
    async def mitm_ws(websocket: WebSocket, device_id: str):
        await websocket.accept()
        raw_client_hs = await websocket.receive_bytes()
        client_hs = cp.ClientHandshake.decode(raw_client_hs)
        _, mitm_eph_pub = cp.generate_x25519_keypair()
        mitm_eph_raw = cp.x25519_public_key_bytes(mitm_eph_pub)
        mitm_nonce = b"\x42" * 16
        # Tampered signature signed by attacker key instead of real_host_priv!
        bad_sig = attacker_priv.sign(
            cp.tunnel_handshake_sign_payload(
                device_id,
                client_hs.client_eph_pub,
                mitm_eph_raw,
                client_hs.client_nonce,
                mitm_nonce,
            )
        )
        bad_host_hs = cp.HostHandshake(host_eph_pub=mitm_eph_raw, host_nonce=mitm_nonce, signature=bad_sig)
        await websocket.send_bytes(bad_host_hs.encode())
        try:
            extra = await asyncio.wait_for(websocket.receive_bytes(), timeout=0.4)
            mitm_received_app_frames.append(extra)
        except (asyncio.TimeoutError, WebSocketDisconnect, Exception):
            pass

    mitm_port = _free_port()
    store = ConnectStore(tmp_path / "client-mitm")
    try:
        with _LiveServer(mitm_app, mitm_port):
            tunnel = _ClientRelayTunnel(
                relay_url=f"http://127.0.0.1:{mitm_port}",
                host_device_id=real_host_device_id,
                host_public_key_ed25519=real_host_pub_b64,
                store=store,
                get_access_token=lambda: asyncio.sleep(0, result="dummy-jwt"),
            )
            with pytest.raises(cp.HandshakeError) as exc_info:
                await tunnel.ensure_connected()
            assert exc_info.value.code == "invalid_signature"
            assert tunnel.is_open is False
            assert mitm_received_app_frames == []
    finally:
        store.close()


# ── 6. SSRF Guard on Direct Endpoints & Offline Pairing Codes ────────────────


@pytest.mark.asyncio
async def test_ssrf_guard_blocks_public_metadata_and_loopback_direct_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    disallowed = [
        "http://8.8.8.8:43773",
        "http://1.1.1.1:43773",
        "https://8.8.8.8:443",
        "https://1.1.1.1:443",
        "http://169.254.169.254:80",
        "http://169.254.169.254/latest/meta-data",
        "https://169.254.169.254",
        "https://[fd00:ec2::254]:443",
        "https://metadata.google.internal",
        "http://192.168.1.50:43773",
        "http://100.64.10.2:43773",
        "http://127.0.1.1:43773",
        "http://127.0.0.1",
        "http://[::1]",
        "http://[fe80::1]:43773",
        "https://[fe80::1]:8443",
        "http://evil.example:43773",
        "http://localhost:43773",
        "https://localhost:43773",
    ]
    for url in disallowed:
        ok, _ = cp.validate_direct_endpoint_url(url)
        assert ok is False, f"SSRF guard unexpectedly allowed {url}"

    # Verify LocalDeviceProxy.probe_direct_endpoints NEVER makes any HTTP request to disallowed endpoints!
    attempted_urls: list[str] = []

    async def _fail_if_called(self, url, *args, **kwargs):
        attempted_urls.append(str(url))
        raise AssertionError(f"SSRF probe must not touch {url}")

    monkeypatch.setattr(httpx.AsyncClient, "get", _fail_if_called)

    store = ConnectStore(tmp_path / "ssrf-store")
    try:
        proxy = LocalDeviceProxy(
            device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
            name="Target",
            expected_environment_id="env-1",
            store=store,
            direct_endpoints=disallowed,
            prefer_direct=True,
            direct_only=True,
        )
        result = await proxy.probe_direct_endpoints()
        assert result is None
        assert attempted_urls == []

        # Also verify offline pairing redeem rejects poisoned endpoints before probing
        mgr = ConnectManager(store=store)
        poisoned_payload = json.dumps(
            {
                "endpoints": ["http://169.254.169.254:80"],
                "environment_id": "env-1",
                "credential": "cred-1",
                "label": "Poison",
                "expires_at": int(time.time()) + 120,
            }
        ).encode("utf-8")
        poisoned_code = cp.OFFLINE_PAIRING_PREFIX + cp.b64url_encode(poisoned_payload)
        with pytest.raises(Exception) as exc_info:
            await mgr.redeem_direct_pairing(poisoned_code)
        assert "invalid_direct_endpoint" in str(exc_info.value) or getattr(exc_info.value, "code", "") == "invalid_direct_endpoint"
        assert attempted_urls == []
    finally:
        store.close()


# ── 7. Zero Token Leakage in GET /api/connect/status ─────────────────────────


def test_zero_tokens_leaked_in_connect_status(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    canary_access = "CANARY_ACCESS_TOKEN_MUST_NEVER_APPEAR_IN_STATUS_987654"
    canary_refresh = "CANARY_REFRESH_TOKEN_MUST_NEVER_APPEAR_IN_STATUS_123456"

    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect")
    relay_url = mgr.store.get_settings()["relay_url"]
    mgr.store.save_auth(
        relay_url,
        {
            "access_token": canary_access,
            "refresh_token": canary_refresh,
            "expires_at": int(time.time()) + 3600,
            "account": {"user_id": "usr-safe", "email": "safe@example.test", "tier": "pro"},
            "auth_mode": "supabase",
        },
    )

    app = create_app()
    app.state.connect_manager = mgr
    client = TestClient(app, base_url="http://127.0.0.1:47218")
    resp = client.get("/api/connect/status", headers={"Authorization": f"Bearer {TEST_API_TOKEN}"})
    assert resp.status_code == 200
    raw_text = resp.text
    assert canary_access not in raw_text
    assert canary_refresh not in raw_text
    assert "access_token" not in resp.json()
    assert "refresh_token" not in resp.json()
    assert resp.json()["signed_in"] is True
    mgr.close()


# ── 8. Defense-in-Depth: Unapproved Client session_open Rejected by Host ─────


@pytest.mark.asyncio
async def test_host_rejects_unapproved_session_open_defense_in_depth(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "host-unapproved")
    mgr = ConnectManager(store=store)
    sent_json: list[dict[str, Any]] = []

    async def capture_send(payload):
        sent_json.append(dict(payload))

    mgr.host_runner._ws_send_json = capture_send  # type: ignore[method-assign]
    try:
        assert store.get_settings()["require_device_approval"] is True
        await mgr.host_runner._handle_control_json(
            {
                "type": "session_open",
                "session_id": "11" * 16,
                "client_jkt": "unapproved-jkt-attacker",
            },
            relay_url="https://relay.example.test",
            owner_user_id="owner-1",
        )
        assert mgr.host_runner._sessions == {}
        assert sent_json == [
            {
                "type": "session_close",
                "session_id": "11" * 16,
                "reason": "client_not_approved",
            }
        ]
    finally:
        store.close()


# ── 9. P0-1: Compromised Relay Cannot Steal Mint or Forge Tunnel Client Auth ─


@pytest.mark.asyncio
async def test_p0_1_compromised_relay_cannot_steal_mint_or_forge_frame3_tunnel_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    relay_priv, relay_pub = cp.generate_ed25519_keypair()
    relay_kid = "relay-compromised-1"
    relay_issuer = "https://relay.example.test"

    store = ConnectStore(tmp_path / "p0-1-host")
    _, _, host_dev_id = store.get_or_create_device_key()
    legit_dpop_priv, legit_dpop_pub = cp.generate_dpop_keypair()
    legit_jwk = cp.dpop_public_jwk(legit_dpop_pub)
    legit_jkt = cp.compute_dpop_jkt(legit_jwk)
    _, legit_enc_pub = cp.generate_x25519_keypair()
    legit_enc_b64 = cp.x25519_public_key_to_b64(legit_enc_pub)
    _, attacker_enc_pub = cp.generate_x25519_keypair()
    attacker_enc_b64 = cp.x25519_public_key_to_b64(attacker_enc_pub)

    store.approve_client(client_jkt=legit_jkt, client_device_id="dev_legit", client_label="Legit", client_jwk=legit_jwk)
    mgr = ConnectManager(store=store)
    mgr.host_runner._jwks_cache = {"issuer": relay_issuer, "keys": [cp.ed25519_public_jwk(relay_pub, relay_kid)]}
    mgr.host_runner._jwks_relay_url = relay_issuer
    mgr.host_runner._jwks_fetched_at = time.monotonic()

    try:
        # (a) Compromised Relay substitutes attacker's X25519 key while forwarding legit client's proof -> REJECTED!
        legit_proof = cp.sign_client_mint_proof(
            legit_dpop_priv,
            host_device_id=host_dev_id,
            client_enc_pub=legit_enc_b64,
            requested_role="client",
            client_label="Legit",
        )
        poisoned_assertion = cp.sign_mint_assertion(
            relay_priv,
            relay_kid,
            relay_issuer,
            owner_sub="owner-1",
            host_device_id=host_dev_id,
            client_device_id="dev_legit",
            client_jkt=legit_jkt,
            client_jwk=legit_jwk,
            client_label="Legit",
            client_enc_pub=attacker_enc_b64,
            client_mint_proof=legit_proof,
            requested_role="client",
        )
        with pytest.raises(cp.MintAssertionError) as exc_sub:
            await mgr.host_runner.process_mint_assertion(
                poisoned_assertion, relay_url=relay_issuer, owner_user_id="owner-1"
            )
        assert exc_sub.value.code == "client_proof_mismatch"

        # (b) Compromised Relay opens a tunnel session claiming legit_jkt and sends Frame 1 + bogus Frame 3 -> REJECTED!
        sent_json: list[dict[str, Any]] = []
        sent_bytes: list[bytes] = []

        async def cap_json(payload):
            sent_json.append(dict(payload))

        async def cap_bytes(raw):
            sent_bytes.append(raw)

        mgr.host_runner._ws_send_json = cap_json  # type: ignore[method-assign]
        mgr.host_runner._ws_send_bytes = cap_bytes  # type: ignore[method-assign]

        sess_uuid = b"\x22" * 16
        await mgr.host_runner._handle_control_json(
            {"type": "session_open", "session_id": sess_uuid.hex(), "client_jkt": legit_jkt},
            relay_url=relay_issuer,
            owner_user_id="owner-1",
        )
        assert sess_uuid in mgr.host_runner._sessions

        _, fake_client_hs = cp.client_start_handshake(legit_jkt)
        await mgr.host_runner._handle_session_binary(cp.pack_session_frame(sess_uuid, fake_client_hs.encode()))
        # Host sent Frame 2, but handshake_done MUST still be False until Frame 3 is verified!
        assert len(sent_bytes) == 1
        assert mgr.host_runner._sessions[sess_uuid].handshake_done is False

        # Attacker signs Frame 3 with attacker's EC key instead of legit_dpop_priv
        attacker_dpop_priv, _ = cp.generate_dpop_keypair()
        _, host_hs_bytes = cp.unpack_session_frame(sent_bytes[0])
        host_hs = cp.HostHandshake.decode(host_hs_bytes)
        bad_frame3 = cp.client_complete_handshake_auth(
            attacker_dpop_priv,
            host_device_id=host_dev_id,
            client_hs=fake_client_hs,
            host_hs=host_hs,
        )
        await mgr.host_runner._handle_session_binary(cp.pack_session_frame(sess_uuid, bad_frame3.encode()))
        assert sess_uuid not in mgr.host_runner._sessions
        assert any(m.get("reason") == "client_auth_failed" for m in sent_json)
    finally:
        store.close()


# ── 10. P0-2: Direct Proxy Strips Cookie/X-Nabla-* Outbound & Set-Cookie Inbound


@pytest.mark.asyncio
async def test_p0_2_direct_proxy_strips_cookies_and_set_cookie(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    seen_headers: list[dict[str, str]] = []
    direct_app = FastAPI()

    @direct_app.get("/api/ping")
    async def ping(request: Request):
        seen_headers.append({k.lower(): v for k, v in request.headers.items()})
        from fastapi.responses import JSONResponse

        return JSONResponse(
            {"ok": True},
            headers={"Set-Cookie": "nabla_session=injected_by_remote; Path=/; HttpOnly"},
        )

    direct_port = _free_port()
    store = ConnectStore(tmp_path / "p0-2-cookie")
    try:
        with _LiveServer(direct_app, direct_port) as direct_srv:
            proxy = LocalDeviceProxy(
                device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
                name="CookieTest",
                expected_environment_id="env-1",
                store=store,
                direct_endpoints=[direct_srv.http_url],
                prefer_direct=True,
                direct_only=True,
            )
            await proxy.start()
            proxy.active_direct_origin = direct_srv.http_url
            proxy.transport = "direct_lan"
            try:
                async with httpx.AsyncClient(timeout=5.0, trust_env=False) as http:
                    resp = await http.get(
                        f"{proxy.origin}/api/ping",
                        headers={
                            "Cookie": "nabla_session=local_host_secret_cookie",
                            "X-Nabla-Embed-Secret": "local_embed_secret",
                            "Authorization": "Bearer remote-engine-token",
                        },
                    )
                assert resp.status_code == 200
                # Outbound Cookie and X-Nabla-* MUST NOT leak to remote Direct server!
                assert "cookie" not in seen_headers[-1]
                assert "x-nabla-embed-secret" not in seen_headers[-1]
                assert seen_headers[-1].get("authorization") == "Bearer remote-engine-token"
                # Inbound Set-Cookie from remote MUST be stripped so it cannot poison 127.0.0.1!
                assert "set-cookie" not in {k.lower() for k in resp.headers.keys()}
            finally:
                await proxy.stop()
    finally:
        store.close()


# ── 11. P1-1, P2-4, P2-5, P2-6, P3-4 Regression Tests ────────────────────────


@pytest.mark.asyncio
async def test_p1_1_ws_3xx_redirect_blocked_and_p2_5_loopback_peer_ownership(tmp_path, monkeypatch):
    from fastapi.responses import RedirectResponse
    from backend import loopback_peer
    from backend.connect_client import _WsConnectNoRedirects, _owned_async_http_client

    target_hit = {"ws": False, "http": False}
    app = FastAPI()

    @app.get("/redirect-ws")
    async def redir_ws():
        return RedirectResponse(url="/real-ws", status_code=302)

    @app.websocket("/real-ws")
    async def real_ws(ws: WebSocket):
        target_hit["ws"] = True
        await ws.accept()
        await ws.close()

    @app.get("/secret-sink")
    async def secret_sink():
        target_hit["http"] = True
        return {"ok": True}

    port = _free_port()
    with _LiveServer(app, port):
        # P1-1: 302 redirect on WebSocket MUST NOT be followed!
        with pytest.raises(Exception):
            async with _WsConnectNoRedirects(f"ws://127.0.0.1:{port}/redirect-ws"):
                pass
        assert target_hit["ws"] is False

        # P2-5: Foreign loopback socket ownership MUST block BOTH HTTP & WS before bytes are written!
        monkeypatch.setattr(loopback_peer, "owned_by_me", lambda _sock: False)
        with pytest.raises(Exception):
            async with _owned_async_http_client(5.0) as client:
                await client.get(f"http://127.0.0.1:{port}/secret-sink", headers={TUNNEL_HEADER: "secret"})
        assert target_hit["http"] is False

        with pytest.raises(Exception):
            async with _WsConnectNoRedirects(f"ws://127.0.0.1:{port}/real-ws", verify_loopback_peer=True):
                pass
        assert target_hit["ws"] is False


@pytest.mark.asyncio
async def test_p2_4_dev_origins_sec_fetch_site_p2_6_authorize_url_and_p3_4_stream_guards(tmp_path, monkeypatch):
    from backend.connect_client import ConnectError, _default_allowed_proxy_origins, _validate_authorize_url

    # P2-4a & v2 P3-4: NABLA_DEV_ORIGINS=0 excludes dev ports 5173/47218 AND fallback engine ports 43733/43773
    monkeypatch.setenv("NABLA_DEV_ORIGINS", "0")
    monkeypatch.delenv("NABLA_ENGINE_WEB_ORIGIN", raising=False)
    monkeypatch.delenv("NABLA_ENGINE_SERVER_ORIGIN", raising=False)
    origins = _default_allowed_proxy_origins()
    assert "http://127.0.0.1:5173" not in origins
    assert "http://localhost:5173" not in origins
    assert "http://127.0.0.1:47218" not in origins
    assert "http://127.0.0.1:43733" not in origins
    assert "http://127.0.0.1:43773" not in origins

    # Managed Desktop mode includes the managed Engine port but excludes fallback 43733/43773
    from backend import chat_engine_supervisor

    monkeypatch.setenv("NABLA_DEV_ORIGINS", "1")
    monkeypatch.setattr(chat_engine_supervisor, "view", lambda: {"state": "running", "port": 49123})
    managed_origins = _default_allowed_proxy_origins()
    assert "http://127.0.0.1:49123" in managed_origins
    assert "http://127.0.0.1:43733" not in managed_origins
    assert "http://127.0.0.1:43773" not in managed_origins

    # P2-4b: Sec-Fetch-Site: cross-site rejected on LocalDeviceProxy
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store = ConnectStore(tmp_path / "sec-gates")
    try:
        proxy = LocalDeviceProxy(
            device_id="dev_aaaaaaaaaaaaaaaaaaaaaaaaaa",
            name="Gates",
            expected_environment_id="env-1",
            store=store,
            direct_only=True,
        )
        proxy.port = 54321
        ok, reason = proxy._check_security_gates(
            {"headers": [(b"host", b"127.0.0.1:54321"), (b"sec-fetch-site", b"cross-site")]}
        )
        assert ok is False and reason == "cross_site_rejected"
        ok_same, _ = proxy._check_security_gates(
            {"headers": [(b"host", b"127.0.0.1:54321"), (b"sec-fetch-site", b"same-origin")]}
        )
        assert ok_same is True

        # P2-6: _validate_authorize_url rejects javascript:/file:/non-loopback http://
        assert _validate_authorize_url("https://connect.nablanous.com/v1/auth/go?s=abc").startswith("https://")
        for bad_auth_url in (
            "javascript:alert(1)",
            "file:///etc/passwd",
            "http://evil.example/v1/auth/go?s=abc",
            "https://user:pass@connect.nablanous.com/v1/auth/go?s=abc",
            "https://connect.nablanous.com/v1/auth/go?s=abc#frag",
        ):
            with pytest.raises(ConnectError) as exc_u:
                _validate_authorize_url(bad_auth_url)
            assert exc_u.value.code == "invalid_authorize_url"

        # P3-4 & Codex P1-7: Host tunnel rejects disallowed HTTP method & duplicate stream_id & >16MiB session buffer
        mgr = ConnectManager(store=store)
        rst_frames: list[tuple[int, dict[str, Any]]] = []

        async def cap_enc(sess, inner: bytes):
            sid, op, payload = cp.decode_inner_frame(inner)
            if op == cp.OP_STREAM_RST:
                rst_frames.append((sid, cp.decode_json_payload(payload)))

        mgr.host_runner._send_session_encrypted = cap_enc  # type: ignore[method-assign]
        host_priv, host_pub = cp.generate_ed25519_keypair()
        host_dev_id = cp.derive_device_id(cp.ed25519_public_key_bytes(host_pub))
        c_eph_priv, c_hs = cp.client_start_handshake("jkt-1")
        h_hs, h_cipher, _ = cp.host_complete_handshake(
            c_hs.encode(), host_device_id=host_dev_id, host_identity_priv=host_priv
        )
        c_cipher = cp.client_finish_handshake(
            h_hs.encode(),
            client_eph_priv=c_eph_priv,
            client_hs=c_hs,
            host_device_id=host_dev_id,
            host_public_key_ed25519=cp.ed25519_public_key_to_b64(host_pub),
        )
        from backend.connect_client import _HostTunnelSession

        sess_uuid = b"\x33" * 16
        sess = _HostTunnelSession(session_uuid=sess_uuid, client_jkt="jkt-1", cipher=h_cipher, handshake_done=True)
        mgr.host_runner._sessions[sess_uuid] = sess

        # Disallowed HTTP method TRACE -> OP_STREAM_RST invalid_method
        bad_method_ct = c_cipher.encrypt(
            cp.encode_json_frame(1, cp.OP_HTTP_REQ_HEAD, {"method": "TRACE", "path": "/api/echo", "headers": []})
        )
        await mgr.host_runner._handle_session_binary(cp.pack_session_frame(sess_uuid, bad_method_ct))
        assert rst_frames[-1] == (1, {"code": "invalid_method", "message": "disallowed HTTP method 'TRACE'"})

        # Duplicate stream_id -> OP_STREAM_RST duplicate_stream
        ok_head_ct = c_cipher.encrypt(
            cp.encode_json_frame(2, cp.OP_HTTP_REQ_HEAD, {"method": "POST", "path": "/api/echo", "headers": []})
        )
        dup_head_ct = c_cipher.encrypt(
            cp.encode_json_frame(2, cp.OP_HTTP_REQ_HEAD, {"method": "POST", "path": "/api/echo", "headers": []})
        )
        await mgr.host_runner._handle_session_binary(cp.pack_session_frame(sess_uuid, ok_head_ct))
        await mgr.host_runner._handle_session_binary(cp.pack_session_frame(sess_uuid, dup_head_ct))
        assert rst_frames[-1][0] == 2 and rst_frames[-1][1]["code"] == "duplicate_stream"
    finally:
        store.close()


# ── 12. v4 P1-1 / P1-2: Single-Resolution IP Pinning + Fail-Closed Allowlist ──


@pytest.mark.asyncio
async def test_v4_p1_direct_https_wss_single_resolution_ip_pinning_and_fail_closed_allowlist(
    tmp_path, monkeypatch, allow_network
):
    import datetime
    import ssl
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    import httpcore

    from backend import connect_client as cc_mod
    from backend.connect_client import (
        ConnectError,
        _SafeDirectTlsBackend,
        _WsConnectNoRedirects,
        _direct_tls_http_client,
    )

    loop = asyncio.get_running_loop()

    # 1. Fail-closed allowlist: DNS hostnames resolving to public IPs, loopback, IMDS,
    #    link-local, NAT64, or mixed [allowed, disallowed] MUST be blocked on BOTH HTTPS and WSS!
    disallowed_resolutions = [
        ("public-v4.attacker.com", ["8.8.8.8"]),
        ("public-v4-b.attacker.com", ["93.184.216.34"]),
        ("public-v6.attacker.com", ["2606:4700::1"]),
        ("loopback-v4.attacker.com", ["127.0.0.1"]),
        ("loopback-alt.attacker.com", ["127.0.1.1"]),
        ("loopback-v6.attacker.com", ["::1"]),
        ("imds-v4.attacker.com", ["169.254.169.254"]),
        ("imds-v6.attacker.com", ["fd00:ec2::254"]),
        ("linklocal-v6.attacker.com", ["fe80::1"]),
        ("nat64-imds.attacker.com", ["64:ff9b::169.254.169.254"]),
        ("mixed.attacker.com", ["10.0.0.5", "8.8.8.8"]),
        ("mixed-lb.attacker.com", ["100.64.1.2", "127.0.0.1"]),
    ]

    socket_attempts: list[Any] = []

    async def trap_super_connect_tcp(self, host, port, **kwargs):
        socket_attempts.append(("https", host, port))
        raise AssertionError(f"HTTPS must never open TCP to disallowed host {host}:{port}")

    async def trap_sock_connect(sock, addr):
        socket_attempts.append(("wss", addr))
        raise AssertionError(f"WSS must never open TCP to disallowed addr {addr}")

    with monkeypatch.context() as mp:
        mp.setattr(httpcore.AnyIOBackend, "connect_tcp", trap_super_connect_tcp)
        mp.setattr(loop, "sock_connect", trap_sock_connect)

        backend = _SafeDirectTlsBackend()
        for hostname, ips in disallowed_resolutions:
            async def fake_getaddrinfo(h, p, *_args, _ips=ips, **_kwargs):
                out = []
                for ip in _ips:
                    fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
                    sa = (ip, int(p), 0, 0) if fam == socket.AF_INET6 else (ip, int(p))
                    out.append((fam, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sa))
                return out

            mp.setattr(loop, "getaddrinfo", fake_getaddrinfo)

            with pytest.raises(ConnectError) as exc_https:
                await backend.connect_tcp(hostname, 443)
            assert exc_https.value.code == "direct_ssrf_blocked", (hostname, ips)

            with pytest.raises(ConnectError) as exc_wss:
                await _WsConnectNoRedirects(f"wss://{hostname}:443/ws", block_metadata_dns=True)._open()
            assert exc_wss.value.code == "direct_ssrf_blocked", (hostname, ips)

    assert socket_attempts == []

    # 2. 2-step DNS rebinding (call 1 -> 10.0.0.5, call 2 -> 169.254.169.254):
    #    BOTH HTTPS (_SafeDirectTlsBackend) and WSS (_WsConnectNoRedirects) MUST resolve ONCE,
    #    connect TCP directly to pinned IP 10.0.0.5 (NEVER 169.254.169.254!), and preserve
    #    original DNS hostname for TLS SNI / X.509 cert verification!
    rebind_calls_https: list[str] = []
    https_tcp_targets: list[tuple[str, int]] = []
    https_tls_hostnames: list[str | None] = []

    async def rebind_getaddrinfo_https(h, p, *_args, **_kwargs):
        rebind_calls_https.append(str(h))
        ip = "10.0.0.5" if len(rebind_calls_https) == 1 else "169.254.169.254"
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, int(p)))]

    class _FakePinnedSock:
        def __init__(self, ip: str, port: int) -> None:
            self._peer = (ip, port)

        def getpeername(self):
            return self._peer

    class _FakeStream(httpcore.AsyncNetworkStream):
        def __init__(self, ip: str, port: int) -> None:
            self._sock = _FakePinnedSock(ip, port)
            self.closed = False

        def get_extra_info(self, info: str):
            return self._sock if info == "socket" else None

        async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            https_tls_hostnames.append(server_hostname)
            raise httpcore.ConnectError("stop_after_capturing_sni")

        async def aclose(self):
            self.closed = True

    async def fake_pinned_connect_tcp(self, host, port, **kwargs):
        https_tcp_targets.append((str(host), int(port)))
        return _FakeStream(str(host), int(port))

    with monkeypatch.context() as mp:
        mp.setattr(loop, "getaddrinfo", rebind_getaddrinfo_https)
        mp.setattr(httpcore.AnyIOBackend, "connect_tcp", fake_pinned_connect_tcp)

        async with _direct_tls_http_client(5.0) as tls_client:
            with pytest.raises(httpx.ConnectError):
                await tls_client.get("https://rebind.attacker.com:8443/api/ping")

    assert rebind_calls_https == ["rebind.attacker.com"]  # EXACTLY ONE DNS lookup!
    assert https_tcp_targets == [("10.0.0.5", 8443)]  # TCP pinned to validated IP literal!
    assert https_tls_hostnames == ["rebind.attacker.com"]  # TLS SNI + cert verification kept original hostname!

    # 3. Same 2-step DNS rebinding proof for WSS (_WsConnectNoRedirects):
    #    1 DNS lookup, sock_connect directly to ("10.0.0.5", 8443), server_hostname="rebind.attacker.com"!
    rebind_calls_wss: list[str] = []
    wss_sock_targets: list[Any] = []
    wss_captured_kwargs: list[dict[str, Any]] = []

    async def rebind_getaddrinfo_wss(h, p, *_args, **_kwargs):
        rebind_calls_wss.append(str(h))
        ip = "10.0.0.5" if len(rebind_calls_wss) == 1 else "169.254.169.254"
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, int(p)))]

    class _FakeRawSocket:
        def __init__(self, family, stype) -> None:
            self.family = family
            self.type = stype
            self._peer: tuple[str, int] | None = None
            self.closed = False

        def setblocking(self, _flag: bool) -> None:
            pass

        def getpeername(self):
            assert self._peer is not None
            return self._peer

        def close(self) -> None:
            self.closed = True

    async def fake_wss_sock_connect(sock, addr):
        wss_sock_targets.append(addr)
        sock._peer = (addr[0], addr[1])

    class _CapturingWsConnector:
        def __init__(self, uri: str, **kwargs: Any) -> None:
            wss_captured_kwargs.append({"uri": uri, **kwargs})

        def __await__(self):
            async def _fail():
                raise OSError("stop_after_capturing_wss_sni")

            return _fail().__await__()

    with monkeypatch.context() as mp:
        mp.setattr(loop, "getaddrinfo", rebind_getaddrinfo_wss)
        mp.setattr(cc_mod.socket, "socket", _FakeRawSocket)
        mp.setattr(loop, "sock_connect", fake_wss_sock_connect)
        mp.setattr(cc_mod, "_NoRedirectWebSocketConnect", _CapturingWsConnector)

        with pytest.raises(OSError, match="stop_after_capturing_wss_sni"):
            await _WsConnectNoRedirects("wss://rebind.attacker.com:8443/ws", block_metadata_dns=True)._open()

    assert rebind_calls_wss == ["rebind.attacker.com"]  # EXACTLY ONE DNS lookup!
    assert wss_sock_targets == [("10.0.0.5", 8443)]  # TCP pinned directly to 10.0.0.5!
    assert len(wss_captured_kwargs) == 1
    assert wss_captured_kwargs[0]["uri"] == "wss://rebind.attacker.com:8443/ws"  # Original Host header preserved!
    assert wss_captured_kwargs[0]["server_hostname"] == "rebind.attacker.com"  # Original TLS SNI preserved!
    assert wss_captured_kwargs[0]["sock"].closed is True  # Socket closed cleanly on handshake failure!

    # 4. Real TLS SNI + X.509 DNS SAN end-to-end verification (HTTPS + WSS):
    #    Verify SNI/cert validation succeeds against a real TLS server with DNS SAN when
    #    connected via pinned IP!
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "box.tail1234.ts.net")]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "box.tail1234.ts.net")]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("box.tail1234.ts.net")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "sni-cert.pem"
    key_path = tmp_path / "sni-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    sni_ssl_ctx = ssl.create_default_context(cafile=str(cert_path))

    seen_hosts: list[str] = []
    sni_app = FastAPI()

    @sni_app.get("/api/sni")
    async def sni_http(request: Request):
        seen_hosts.append(request.headers.get("host") or "")
        return {"ok": True, "host": request.headers.get("host")}

    @sni_app.websocket("/ws")
    async def sni_ws(ws: WebSocket):
        seen_hosts.append(ws.headers.get("host") or "")
        await ws.accept()
        msg = await ws.receive_text()
        await ws.send_text(f"sni:{msg}")

    sni_port = _free_port()
    tls_srv = uvicorn.Server(
        uvicorn.Config(
            sni_app,
            host="127.0.0.1",
            port=sni_port,
            ssl_certfile=str(cert_path),
            ssl_keyfile=str(key_path),
            log_level="error",
            access_log=False,
        )
    )
    tls_srv.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    srv_thread = threading.Thread(target=tls_srv.run, daemon=True)
    srv_thread.start()
    deadline = time.monotonic() + 5.0
    while not tls_srv.started and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert tls_srv.started

    try:
        sni_dns_calls: list[str] = []

        async def sni_getaddrinfo(h, p, *_args, **_kwargs):
            sni_dns_calls.append(str(h))
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", int(p)))]

        with monkeypatch.context() as mp:
            mp.setattr(loop, "getaddrinfo", sni_getaddrinfo)
            mp.setattr(
                _SafeDirectTlsBackend,
                "_is_allowed_resolved_ip",
                staticmethod(lambda ip_str, *, host: ip_str == "127.0.0.1" and host == "box.tail1234.ts.net"),
            )

            # HTTPS end-to-end: 1 DNS lookup, TCP to 127.0.0.1, X.509 SAN verified for box.tail1234.ts.net!
            async with _direct_tls_http_client(5.0, ssl_context=sni_ssl_ctx) as http:
                r = await http.get(f"https://box.tail1234.ts.net:{sni_port}/api/sni")
                assert r.status_code == 200
                assert r.json()["host"] == f"box.tail1234.ts.net:{sni_port}"
            assert sni_dns_calls == ["box.tail1234.ts.net"]

            # WSS end-to-end: 1 DNS lookup, TCP to 127.0.0.1, X.509 SAN + Host header verified for box.tail1234.ts.net!
            sni_dns_calls.clear()
            async with _WsConnectNoRedirects(
                f"wss://box.tail1234.ts.net:{sni_port}/ws",
                block_metadata_dns=True,
                ssl=sni_ssl_ctx,
            ) as ws:
                await ws.send("pinned")
                assert await asyncio.wait_for(ws.recv(), timeout=3.0) == "sni:pinned"
            assert sni_dns_calls == ["box.tail1234.ts.net"]
            assert seen_hosts == [f"box.tail1234.ts.net:{sni_port}", f"box.tail1234.ts.net:{sni_port}"]
    finally:
        tls_srv.should_exit = True
        srv_thread.join(timeout=5.0)
