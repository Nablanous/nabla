"""REST API contract & HOST-auth tests for /api/connect/* (Unit C3)."""

from __future__ import annotations

import base64
import hashlib
import time
import threading
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from backend import approval_policy, atomic_io, connect_client, connect_protocol as cp, connection_keys, route_capabilities as caps, tasks
from backend.connect_client import ConnectError, ConnectManager, LocalEngineBridge
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth

AUTH_HEADERS = {"Authorization": f"Bearer {TEST_API_TOKEN}"}


def _make_app_and_client(tmp_path, monkeypatch, *, manager: ConnectManager | None = None):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    app = create_app()
    if manager is not None:
        app.state.connect_manager = manager
    client = TestClient(app, base_url="http://127.0.0.1:47218", client=("127.0.0.1", 50000))
    return app, client


def _browser_session(client: TestClient) -> dict[str, str]:
    store = client.app.state.api_auth
    store.initialize()
    status, raw = store.login(TEST_API_TOKEN, "pytest connect human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def test_connect_status_settings_approvals_clients_and_peer_links_api(tmp_path, monkeypatch):
    from backend import connect_protocol as cp

    peer_links_store: dict[str, dict[str, Any]] = {}
    _, eng_sig_pub = cp.generate_ed25519_keypair()
    eng_sig_pub_b64 = cp.ed25519_public_key_to_b64(eng_sig_pub)
    direct_eps = ["https://api-box.tailnet.ts.net:8443"]

    async def fake_connect_info():
        return {
            "environmentId": "env-api-test-1",
            "connectProtocolVersion": 1,
            "signingPublicKey": eng_sig_pub_b64,
            "label": "API Test Box",
            "directEndpoints": list(direct_eps),
            "linkedEnvironmentsEnabled": True,
            "directMode": "private",
        }

    async def fake_mint_cred(label: str, role: str, ttl_seconds: int):
        return {
            "credential": "api-offline-cred-1",
            "environmentId": "env-api-test-1",
            "expiresAt": int(time.time()) + ttl_seconds,
            "label": label,
        }

    async def fake_list_peers():
        return {"enabled": True, "links": list(peer_links_store.values())}

    async def fake_unlink_peer(env_id: str):
        peer_links_store.pop(env_id, None)
        return {"ok": True, "unlinked": True, "environmentId": env_id}

    bridge = LocalEngineBridge(
        connect_info_fn=fake_connect_info,
        mint_credential_fn=fake_mint_cred,
        direct_endpoints_provider=lambda: list(direct_eps),
        list_peer_links_fn=fake_list_peers,
        unlink_peer_fn=fake_unlink_peer,
    )
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect", engine=bridge)
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)

    # 1. GET /api/connect/status exact schema
    r = client.get("/api/connect/status", headers=AUTH_HEADERS)
    assert r.status_code == 200, r.text
    status = r.json()
    assert status["signed_in"] is False
    assert status["account"] is None
    assert isinstance(status["relay_url"], str)
    td = status["this_device"]
    assert td["device_id"].startswith("dev_")
    assert td["host_enabled"] is False
    assert td["tunnel_connected"] is False
    assert td["relay_online"] is None and td["proxy_ready"] is False
    assert td["relay_last_seen_at"] is None and td["transport_connected"] is False
    assert td["connection_state"] == "unknown" and td["reason_code"] == "host_disabled"
    assert td["engine_authenticated"] is None
    assert td["environment_id"] == td["engine_environment_id"]
    assert td["require_device_approval"] is True
    assert td["direct_mode"] == "off"
    assert td["prefer_direct"] is True
    assert td["direct_endpoints"] == []
    assert td["engine_environment_id"] == "env-api-test-1"
    assert status["pending_approvals_count"] == 0
    assert status["active_connections_count"] == 0

    # 2. PUT /api/connect/settings returns updated status & validates input
    bad = client.put("/api/connect/settings", headers=AUTH_HEADERS, json={"direct_mode": "invalid"})
    assert bad.status_code == 400
    no_relay = client.put("/api/connect/settings", headers=AUTH_HEADERS, json={"relay_url": "http://relay.example.test"})
    assert no_relay.json()["error"]["code"] == "invalid_relay_url"
    ok = client.put(
        "/api/connect/settings",
        headers=AUTH_HEADERS,
        json={"device_name": "Lab Machine", "direct_mode": "private", "prefer_direct": False},
    )
    assert ok.status_code == 200, ok.text
    updated = ok.json()
    assert updated["this_device"]["name"] == "Lab Machine"
    assert updated["this_device"]["direct_mode"] == "private"
    assert updated["this_device"]["prefer_direct"] is False
    assert updated["this_device"]["direct_endpoints"] == ["https://api-box.tailnet.ts.net:8443"]

    # 3. Direct pairing create fails cleanly when only cleartext LAN HTTP exists, succeeds with HTTPS Direct!
    direct_eps[:] = ["http://192.168.10.20:43773"]
    dp_clear = client.post("/api/connect/direct-pairing/create", headers=_browser_session(client))
    assert dp_clear.status_code == 400
    assert dp_clear.json()["error"]["code"] == "no_authenticated_direct_endpoint"

    direct_eps[:] = ["https://api-box.tailnet.ts.net:8443"]
    dp = client.post("/api/connect/direct-pairing/create", headers=_browser_session(client))
    assert dp.status_code == 200, dp.text
    dp_body = dp.json()
    assert dp_body["pairing_code"].startswith("nabla-pair://v1/")
    assert dp_body["environment_id"] == "env-api-test-1"
    assert dp_body["endpoints"] == ["https://api-box.tailnet.ts.net:8443"]

    # Invalid direct pairing redeem -> 400
    bad_redeem = client.post(
        "/api/connect/direct-pairing/redeem",
        headers=_browser_session(client),
        json={"pairing_code": "nabla-pair://v1/not-valid"},
    )
    assert bad_redeem.status_code == 400

    # 4. Approvals & Clients lifecycle

    _, pub_a = cp.generate_dpop_keypair()
    jwk_a = cp.dpop_public_jwk(pub_a)
    jkt_a = cp.compute_dpop_jkt(jwk_a)
    _, pub_b = cp.generate_dpop_keypair()
    jwk_b = cp.dpop_public_jwk(pub_b)
    jkt_b = cp.compute_dpop_jkt(jwk_b)

    relay_url = mgr.store.get_settings()["relay_url"]
    mgr.store.save_auth(relay_url, {"access_token": "synthetic", "account": {"user_id": "owner"}})
    pending_row = mgr.store.create_or_get_pending_approval(
        owner_user_id="owner",
        client_jkt=jkt_a,
        client_device_id="dev_client1",
        client_label="Laptop A",
        client_jwk=jwk_a,
        verification_code="A7K-9QM",
        requested_role="client",
    )
    pending_deny = mgr.store.create_or_get_pending_approval(
        owner_user_id="owner",
        client_jkt=jkt_b,
        client_device_id="dev_client2",
        client_label="Laptop B",
        client_jwk=jwk_b,
        verification_code="B2M-4NP",
        requested_role="peer",
    )

    ap_list = client.get("/api/connect/approvals", headers=AUTH_HEADERS)
    assert ap_list.status_code == 200
    assert len(ap_list.json()["approvals"]) == 2

    ap_ok = client.post(f"/api/connect/approvals/{pending_row['approval_id']}/approve", headers=_browser_session(client))
    assert ap_ok.status_code == 200 and ap_ok.json()["ok"] is True

    dn_ok = client.post(f"/api/connect/approvals/{pending_deny['approval_id']}/deny", headers=AUTH_HEADERS)
    assert dn_ok.status_code == 200 and dn_ok.json()["ok"] is True

    # Missing approval -> 404
    assert client.post("/api/connect/approvals/apr_nonexistent/approve", headers=_browser_session(client)).status_code == 404

    cli_list = client.get("/api/connect/clients", headers=AUTH_HEADERS)
    assert cli_list.status_code == 200
    clients = cli_list.json()["clients"]
    assert len(clients) == 1
    assert clients[0]["client_jkt"] == jkt_a
    assert clients[0]["client_label"] == "Laptop A"

    rev = client.delete(f"/api/connect/clients/{jkt_a}", headers=AUTH_HEADERS)
    assert rev.status_code == 200 and rev.json()["ok"] is True
    assert client.get("/api/connect/clients", headers=AUTH_HEADERS).json()["clients"] == []
    assert client.delete("/api/connect/clients/nonexistent-jkt", headers=AUTH_HEADERS).status_code == 404

    mgr.store.clear_auth(relay_url)
    # 5. Devices list, disconnect, delete, and PeerLinks list/delete
    assert client.get("/api/connect/devices", headers=AUTH_HEADERS).json() == {"devices": []}
    disc = client.post("/api/connect/devices/dev_unknown/disconnect", headers=AUTH_HEADERS)
    assert disc.status_code == 200 and disc.json()["ok"] is True

    peer_links_store["env-remote-1"] = {
        "environmentId": "env-remote-1",
        "label": "Remote Box",
        "urls": ["http://127.0.0.1:51234"],
        "access": "auto",
        "status": "connected",
    }
    pl = client.get("/api/connect/peer-links", headers=AUTH_HEADERS)
    assert pl.status_code == 200
    assert pl.json()["links"][0]["environment_id"] == "env-remote-1"
    pl_del = client.delete("/api/connect/peer-links/env-remote-1", headers=AUTH_HEADERS)
    assert pl_del.status_code == 200 and pl_del.json()["ok"] is True
    assert client.get("/api/connect/peer-links", headers=AUTH_HEADERS).json() == {"links": []}

    # 6. Auth shared-secret & logout via in-process ASGI Relay transport
    relay_app = create_relay_app(
        RelayConfig(
            public_url="https://relay.local",
            auth_mode="shared_secret",
            data_dir=tmp_path / "relay-api-test",
            shared_secret="api-test-secret-55",
        )
    )
    mgr._relay_http_transport = httpx.ASGITransport(app=relay_app)

    bad_login = client.post(
        "/api/connect/auth/shared-secret",
        headers=AUTH_HEADERS,
        json={"relay_url": "https://relay.local", "shared_secret": "wrong"},
    )
    assert bad_login.status_code == 401

    good_login = client.post(
        "/api/connect/auth/shared-secret",
        headers=AUTH_HEADERS,
        json={"relay_url": "https://relay.local", "shared_secret": "api-test-secret-55"},
    )
    assert good_login.status_code == 200, good_login.text
    assert good_login.json()["status"] == "authenticated"
    assert "access_token" not in good_login.json()

    st_signed = client.get("/api/connect/status", headers=AUTH_HEADERS).json()
    assert st_signed["signed_in"] is True
    assert st_signed["auth_mode"] == "shared_secret"
    assert st_signed["account"]["user_id"] == "local-owner"

    out = client.post("/api/connect/auth/logout", headers=AUTH_HEADERS)
    assert out.status_code == 200 and out.json()["ok"] is True
    assert client.get("/api/connect/status", headers=AUTH_HEADERS).json()["signed_in"] is False
    mgr.close()


def test_connect_api_pkce_auth_start_and_poll_flow(tmp_path, monkeypatch):
    # Fake Relay implementing /v1/auth/start, /v1/auth/poll, /healthz
    state: dict[str, Any] = {"ready": False, "challenge": None}

    def fake_relay(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"ok": True, "auth_mode": "supabase", "protocol": 1})
        if request.url.path == "/v1/auth/start":
            body = request.read()
            import json as _json

            doc = _json.loads(body)
            state["challenge"] = doc["code_challenge"]
            return httpx.Response(
                200,
                json={
                    "login_id": "lg_test_1",
                    "poll_token": "pt_secret_1",
                    "authorize_url": "https://auth.example.test/authorize?state=xyz",
                    "expires_in": 300,
                },
            )
        if request.url.path == "/v1/auth/poll":
            import json as _json

            doc = _json.loads(request.read())
            assert doc["login_id"] == "lg_test_1"
            assert doc["poll_token"] == "pt_secret_1"
            verifier = doc["code_verifier"]
            expected_ch = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
            assert expected_ch == state["challenge"]
            if not state["ready"]:
                return httpx.Response(202, json={"status": "pending"})
            return httpx.Response(
                200,
                json={
                    "access_token": "sb-access-token-canary",
                    "refresh_token": "sb-refresh-token-canary",
                    "expires_at": int(time.time()) + 3600,
                    "account": {"user_id": "u-123", "email": "alice@example.test", "tier": "free",
                                "picture": "https://lh3.googleusercontent.com/a/alice=s96-c"},
                },
            )
        return httpx.Response(404)

    mgr = ConnectManager(
        connect_dir=tmp_path / "config" / "connect",
        relay_http_transport=httpx.MockTransport(fake_relay),
    )
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)

    started = client.post(
        "/api/connect/auth/start",
        headers=AUTH_HEADERS,
        json={"relay_url": "https://relay.example.test"},
    )
    assert started.status_code == 200
    s_doc = started.json()
    assert s_doc["login_id"] == "lg_test_1"
    assert s_doc["authorize_url"].startswith("https://auth.example.test/")
    # poll_token & code_verifier are NEVER exposed to browser
    assert "poll_token" not in s_doc and "code_verifier" not in s_doc

    p1 = client.post("/api/connect/auth/poll", headers=AUTH_HEADERS, json={"login_id": "lg_test_1"})
    assert p1.status_code == 202 and p1.json()["status"] == "pending"

    state["ready"] = True
    p2 = client.post("/api/connect/auth/poll", headers=AUTH_HEADERS, json={"login_id": "lg_test_1"})
    assert p2.status_code == 200
    assert p2.json()["status"] == "authenticated"
    assert p2.json()["account"]["email"] == "alice@example.test"
    assert p2.json()["account"]["picture"] == "https://lh3.googleusercontent.com/a/alice=s96-c"
    assert "access_token" not in p2.json() and "refresh_token" not in p2.json()
    status = client.get("/api/connect/status", headers=AUTH_HEADERS).json()
    assert status["account"] == p2.json()["account"]
    assert "access_token" not in status and "refresh_token" not in status

    mgr.close()


@pytest.mark.parametrize("mixed", [False, True])
async def test_full_wait_list_protects_manual_attempts(tmp_path, monkeypatch, mixed):
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect")
    now, asked = 1000.0, []

    async def pending(device_id, **kwargs):
        asked.append(device_id)
        return 202, {"approval_id": device_id}

    monkeypatch.setattr(connect_client, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: now))
    monkeypatch.setattr(mgr, "connect_device", pending)
    try:
        for i in range(32):
            await mgr.connect_or_wait(str(i), manual_connect=not (mixed and i in (5, 8)), session_key="here")
            now += 1
        before = dict(mgr._approval_waits)
        if mixed:
            assert (await mgr.connect_or_wait("legacy"))[0] == 202
            assert set(mgr._approval_waits) == (before.keys() - {("5", "client")}) | {("legacy", "client")}
        else:
            with pytest.raises(ConnectError) as refused:
                await mgr.connect_or_wait("legacy")
            assert (refused.value.status, refused.value.code) == (409, "refresh_needed")
            assert len(asked) == 32 and mgr._approval_waits == before
        assert (await mgr.connect_or_wait("new", manual_connect=True, session_key="here"))[0] == 202
        assert len(mgr._approval_waits) == 32
        assert ("8" if mixed else "0", "client") not in mgr._approval_waits
        assert (("0", "client") in mgr._approval_waits) == mixed
    finally:
        mgr.close()


async def test_new_approval_wait_prunes_expired_and_oldest_attempts(tmp_path, monkeypatch):
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect")
    now = 1000.0

    async def pending(device_id, **kwargs):
        expires = now + (1 if device_id == "short" else 600)
        return 202, {"status": "approval_required", "approval_id": device_id, "expires_at": expires}

    monkeypatch.setattr(connect_client, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: now))
    monkeypatch.setattr(mgr, "connect_device", pending)
    try:
        await mgr.connect_or_wait("expired")
        now += cp.PENDING_APPROVAL_TTL_S
        _, first = await mgr.connect_or_wait("first", manual_connect=True, session_key="here")
        assert list(mgr._approval_waits) == [("first", "client")]
        limit = connect_client._MAX_APPROVAL_WAITS
        assert limit == 32
        for i in range(limit - 2):
            now += 1
            await mgr.connect_or_wait(str(i), requested_role="peer" if i % 2 else "client", manual_connect=i != 0)
        await mgr.connect_or_wait("short", manual_connect=True, session_key="here")
        assert len(mgr._approval_waits) == limit
        now += 1
        await mgr.connect_or_wait("next", manual_connect=True)
        assert len(mgr._approval_waits) == limit and ("short", "client") not in mgr._approval_waits
        assert ("0", "client") in mgr._approval_waits
        assert ("first", "client") in mgr._approval_waits
        await mgr.connect_or_wait("after-expiry", manual_connect=True)
        assert ("0", "client") not in mgr._approval_waits
        assert ("first", "client") in mgr._approval_waits
        await mgr.connect_or_wait("last", manual_connect=True)
        assert len(mgr._approval_waits) == limit and ("last", "client") in mgr._approval_waits
        with pytest.raises(ConnectError) as ended:
            await mgr.connect_or_wait("first", wait_id=first["wait_id"], session_key="here")
        assert (ended.value.status, ended.value.code) == (409, "approval_wait_ended")
    finally:
        mgr.close()


@pytest.mark.parametrize("ask", [("devices/pc/connect", {}), ("peer-links", {"device_id": "pc"})])
@pytest.mark.parametrize("legacy", [True, False])
def test_a_person_may_take_their_time_to_approve_on_the_other_computer(tmp_path, monkeypatch, ask, legacy):
    """The screen asks every three seconds and stops at the first error. The relay takes ten questions a minute about one computer."""
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect")
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)
    now, asked = 1000.0, []
    trouble = iter([ConnectError(429, "rate_limited", "x"), ConnectError(502, "relay_unreachable", "x"), ConnectError(503, "host_offline", "x"),
                    ConnectError(504, "mint_timeout", "x"), ConnectError(502, "mint_failed", "x"), ConnectError(503, "devices_list_failed", "x")])
    answer = None

    async def connect_device(device_id, *, requested_role, manual_connect, _wait):
        asked.append(now)
        if len(asked) % 3 == 0 and (gone := next(trouble, None)):
            raise gone
        if answer is not None:
            raise answer
        return 202, {"status": "approval_required", "approval_id": "a", "verification_code": "ABC-123", "expires_at": 1300}

    monkeypatch.setattr(connect_client, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: now))
    monkeypatch.setattr(mgr, "connect_device", connect_device)

    headers = _browser_session(client)
    wait_id = None

    def screen():
        body = {} if legacy else ({"wait_id": wait_id} if wait_id else {"manual_connect": True})
        return client.post(f"/api/connect/{ask[0]}", headers=headers, json={**ask[1], **body})

    for _ in range(95):  # almost five minutes
        waiting = screen()
        assert (waiting.status_code, waiting.json()["verification_code"]) == (202, "ABC-123")
        if legacy:
            assert "wait_id" not in waiting.json()
        else:
            if wait_id is None:
                wait_id = waiting.json()["wait_id"]
            assert wait_id and waiting.json()["wait_id"] == wait_id
        now += 3
    assert next(trouble, None) is None
    assert max(sum(start <= at < start + 60 for at in asked) for start in asked) <= cp.MINT_RATE_LIMIT_PER_MIN
    assert asked[:4] == [1000, 1003, 1006, 1009]  # both computers on one desk: it goes on right after the approval
    assert max(later - at for at, later in zip(asked, asked[1:])) <= 12

    answer = ConnectError(403, "approval_denied", "no")
    now += 12
    assert screen().status_code == 403
    if not legacy:
        assert screen().status_code == 409
        wait_id = None
    assert screen().status_code == 403 and asked[-1] == asked[-2]  # it is over: the next question is a new one
    mgr.close()


@pytest.mark.parametrize(
    ("refused", "method", "path", "body"),
    [
        ("/v1/auth/start", "POST", "auth/start", {}),
        ("/v1/auth/poll", "POST", "auth/poll", {"login_id": "lg_1"}),
        ("/v1/auth/shared-secret", "POST", "auth/shared-secret", {"shared_secret": "wrong"}),
        ("/v1/devices", "POST", "pairing-codes/redeem", {"code": "K7M4-QP2X"}),
        ("/v1/devices/{host}/mint", "POST", "devices/{host}/connect", {}),
        ("/v1/devices/{host}", "DELETE", "devices/{host}", None),
    ],
)
def test_the_text_of_a_relay_error_never_comes_back_from_this_api(tmp_path, monkeypatch, refused, method, path, body):
    """A relay can put anything in an error, such as what its sign-in provider sent, and several screens show these answers."""
    _, host_key = cp.generate_ed25519_keypair()
    host = cp.derive_device_id(cp.ed25519_public_key_bytes(host_key))
    answers = {
        "/v1/auth/start": {"login_id": "lg_1", "poll_token": "pt_1", "authorize_url": "https://auth.example.test/", "expires_in": 300},
        "/v1/auth/shared-secret": {"access_token": "tok_1", "expires_at": int(time.time()) + 3600, "account": {"user_id": "u-1"}},
        "/v1/devices": {"devices": [{"device_id": host, "online": True, "public_key_ed25519": cp.ed25519_public_key_to_b64(host_key)}]},
    }
    refusing: list[str] = []

    def relay(request: httpx.Request) -> httpx.Response:
        if request.url.path in refusing:
            return httpx.Response(400, json={"detail": "oauth_error:access_token=synthetic-4f9c21"})
        return httpx.Response(200, json=answers.get(request.url.path, {}))

    mgr = ConnectManager(connect_dir=tmp_path / "connect", relay_http_transport=httpx.MockTransport(relay))
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)

    def ask(method: str, path: str, body: dict[str, Any] | None) -> httpx.Response:
        return client.request(method, f"/api/connect/{path.format(host=host)}", headers=_browser_session(client), json=body)

    assert ask("POST", "auth/shared-secret", {"shared_secret": "right"}).status_code == 200
    assert ask("POST", "auth/start", {}).status_code == 200
    refusing.append(refused.format(host=host))

    answer = ask(method, path, body)

    assert answer.status_code == 400
    assert "synthetic" not in answer.text
    mgr.close()


def test_connect_status_recovers_only_a_matching_legacy_supabase_photo(tmp_path, monkeypatch):
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect")
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)
    account = {"user_id": "u1", "email": "pat@example.test", "tier": "free"}
    picture = "https://lh3.googleusercontent.com/a/pat=s96-c"
    metadata = {"picture": "https://other.example/photo", "avatar_url": picture, "tier": "pro"}

    # 예전 판으로 저장된 세션 - 새 save_auth 를 거치지 않는다.
    def status(sub, mode="supabase", meta=metadata):
        token = jwt.encode({"sub": sub, "user_metadata": meta}, key="", algorithm="none")
        monkeypatch.setattr(mgr.store, "load_auth", lambda _: {"account": account, "auth_mode": mode, "access_token": token})
        return client.get("/api/connect/status", headers=AUTH_HEADERS).json()["account"]

    try:
        assert status("u1") == {**account, "picture": picture}
        assert status("u2") == account
        assert status("u1", mode="shared_secret") == account
        assert status("u1", meta={"picture": "https://lh3.googleusercontent.com@other.example/photo"}) == account
        assert status("u1", meta=["bad"]) == account
    finally:
        mgr.close()


def test_connect_api_strictly_host_gated_and_requires_human_when_enabled(tmp_path, monkeypatch):
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect")
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)

    # 1. Every /api/connect/* route is classified HOST in route_capabilities.py
    connect_rows = {k: v for k, v in caps.ROUTE_CAPABILITIES.items() if k[1].startswith("/api/connect/")}
    assert len(connect_rows) == 34
    for key, row in connect_rows.items():
        assert row == caps.HOST, key
        for role in ("owner", "editor", "viewer"):
            assert caps.account_route_allowed((*key, {}), role) is False, (key, role)

    # 2. Unauthenticated -> 401
    assert client.get("/api/connect/status").status_code == 401

    # 3. Connection key -> 403
    tasks.put_connection("test-conn", {"kind": "local", "service": "other", "can": {"chat_engine": True}, "allow": {}}, create_only=True)
    conn_key = connection_keys.issue("test-conn")["key"]
    assert client.get("/api/connect/status", headers={connection_keys.HEADER: conn_key}).status_code == 403

    # 4. When approval policy is active ("all"), Bearer token is refused on mutating routes (403 needs: session),
    #    while browser session succeeds!
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "all"})
    refused = client.put("/api/connect/settings", headers=AUTH_HEADERS, json={"host_enabled": True})
    assert refused.status_code == 403 and refused.json().get("needs") == "session"
    refused_pc_home = client.delete("/api/connect/pc-home", headers=AUTH_HEADERS)
    assert refused_pc_home.status_code == 403 and refused_pc_home.json().get("needs") == "session"

    human_headers = _browser_session(client)
    allowed = client.put("/api/connect/settings", headers=human_headers, json={"device_name": "Approved Box"})
    assert allowed.status_code == 200 and allowed.json()["this_device"]["name"] == "Approved Box"

    mgr.close()


def test_connect_manager_init_failure_returns_503_without_crashing_app(tmp_path, monkeypatch):
    import backend.connect_api as connect_api_mod

    def _boom(*args, **kwargs):
        raise OSError("simulated connect sqlite permission error")

    monkeypatch.setattr(connect_api_mod, "ConnectManager", _boom)
    _, client = _make_app_and_client(tmp_path, monkeypatch)
    r = client.get("/api/connect/status", headers=AUTH_HEADERS)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "connect_unavailable"



def test_lifespan_closes_app_owned_connect_store(tmp_path, monkeypatch):
    from backend import connect_api

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    main_thread = threading.get_ident()
    created = []

    def construct():
        assert threading.get_ident() != main_thread
        manager = ConnectManager(data_root=tmp_path)
        created.append((manager, threading.get_ident()))
        return manager

    monkeypatch.setattr(connect_api, "ConnectManager", construct)
    app = create_app()
    # 시작과 종료를 같은 서버 루프에서 관찰한다.
    with TestClient(app):
        assert len(created) == 1
        manager, worker = created[0]
        assert app.state.connect_manager is manager
        assert manager._loop is not None and manager._loop._thread_id != worker
        assert manager.store.get_settings()

    assert app.state.connect_manager is None
    import sqlite3

    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        manager.store.get_settings()


def test_connect_pairing_link_endpoint_and_human_gate(tmp_path, monkeypatch):
    from backend.connect_client import LocalEngineBridge

    async def fake_connect_info():
        return {
            "environmentId": "env-workstation",
            "connectProtocolVersion": 1,
            "directEndpoints": [
                {"kind": "lan", "httpBaseUrl": "http://192.168.1.50:43773"},
                {"kind": "tailnet", "httpBaseUrl": "http://100.100.10.20:43773"},
                {"kind": "https", "httpsBaseUrl": "https://workstation.tailnet.ts.net:443"},
            ],
        }

    async def fake_https_probe(url: str) -> bool:
        return url == "https://workstation.tailnet.ts.net"

    async def fake_mint(label, role, ttl):
        return {
            "credential": "one-time-pair-cred",
            "environmentId": "env-workstation",
            "expiresAt": 1999999999,
        }

    bridge = LocalEngineBridge(
        connect_info_fn=fake_connect_info,
        mint_credential_fn=fake_mint,
        pairing_https_probe=fake_https_probe,
    )
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect", engine=bridge)
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)
    try:
        # 409 when direct_mode is off
        r_off = client.post("/api/connect/pairing-link", headers=_browser_session(client), json={})
        assert r_off.status_code == 409
        assert r_off.json()["error"]["code"] == "direct_mode_disabled"

        # Enable direct_mode='private' and request a pairing link (ONLY consumer-verified HTTPS included)
        mgr.store.update_settings({"direct_mode": "private", "device_name": "Workstation"})
        r_ok = client.post("/api/connect/pairing-link", headers=_browser_session(client), json={"ttl_seconds": 300})
        assert r_ok.status_code == 200
        assert r_ok.headers.get("cache-control") == "no-store"
        body = r_ok.json()
        assert body["credential"] == "one-time-pair-cred"
        assert body["environment_id"] == "env-workstation"
        assert body["label"] == "Workstation"
        assert [ep["kind"] for ep in body["endpoints"]] == ["https"]
        assert body["endpoints"][0]["pairing_url"] == "https://workstation.tailnet.ts.net/pair#token=one-time-pair-cred"

        # TTL above Engine's 300s cap is rejected cleanly with 400
        r_ttl_over = client.post("/api/connect/pairing-link", headers=_browser_session(client), json={"ttl_seconds": 301})
        assert r_ttl_over.status_code == 400
        assert r_ttl_over.json()["error"]["code"] == "invalid_ttl"

        # Enforces require_human when approval policy is active
        atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "all"})
        r_refused = client.post("/api/connect/pairing-link", headers=AUTH_HEADERS, json={})
        assert r_refused.status_code == 403
        assert r_refused.json().get("needs") == "session"

        human_headers = _browser_session(client)
        r_human = client.post("/api/connect/pairing-link", headers=human_headers, json={})
        assert r_human.status_code == 200
    finally:
        mgr.close()


def test_connect_api_direct_pairing_diagnostics_in_status_and_error_body(tmp_path, monkeypatch):
    """GET /api/connect/status and POST /api/connect/pairing-link return structured Direct diagnostics with no-store headers."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    probe_result: list[tuple[bool, str | None]] = [(False, "mode2_browser_proxy")]

    async def fake_connect_info():
        return {
            "environmentId": "env-diag-api",
            "connectProtocolVersion": 1,
            "directEndpoints": [{"kind": "https", "httpsBaseUrl": "https://mode2-host.tailnet.ts.net"}],
        }

    async def fake_probe(_url: str):
        return probe_result[0]

    bridge = LocalEngineBridge(connect_info_fn=fake_connect_info, pairing_https_probe=fake_probe)
    mgr = ConnectManager(connect_dir=tmp_path / "config" / "connect", engine=bridge)
    mgr.store.update_settings({"direct_mode": "private", "device_name": "DiagHost"})
    _, client = _make_app_and_client(tmp_path, monkeypatch, manager=mgr)
    try:
        r_st = client.get("/api/connect/status", headers=AUTH_HEADERS)
        assert r_st.status_code == 200
        assert r_st.headers.get("cache-control") == "no-store"
        td = r_st.json()["this_device"]
        assert td["lan_endpoints"] == []
        assert td["direct_pairing_diagnostic"]["code"] == "mode2_browser_proxy"

        r_link = client.post("/api/connect/pairing-link", headers=_browser_session(client), json={})
        assert r_link.status_code == 400
        assert r_link.headers.get("cache-control") == "no-store"
        body = r_link.json()
        assert body["error"]["code"] == "no_encrypted_pairing_endpoint"
        assert body["diagnostic"]["code"] == "mode2_browser_proxy"
        assert "mode 2" in body["detail"].lower()

        # Switch failure cause to untrusted cert and verify API distinguishes it cleanly
        probe_result[0] = (False, "tls_untrusted")
        r_st2 = client.get("/api/connect/status", headers=AUTH_HEADERS)
        assert r_st2.status_code == 200
        assert r_st2.json()["this_device"]["direct_pairing_diagnostic"]["code"] == "tls_untrusted"
    finally:
        mgr.close()
