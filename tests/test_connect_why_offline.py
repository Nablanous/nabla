"""A computer that Nabla Connect does not let in says what its person can do about it: sign in again, or set the clock."""

from __future__ import annotations

import time
from email.utils import formatdate
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import connect_client as cc
from backend import connect_protocol as cp
from backend.connect_client import ConnectError, ConnectManager, LocalDeviceProxy, LocalEngineBridge
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig

pytestmark = pytest.mark.no_api_auth


class Relay:
    """Takes the access token "new", answers `renewal` when asked for one, and refuses what is signed far from its own time."""

    def __init__(self):
        _, public = cp.generate_ed25519_keypair()
        self.other = {"device_id": cp.derive_device_id(cp.ed25519_public_key_bytes(public)), "name": "Desktop",
                      "public_key_ed25519": cp.ed25519_public_key_to_b64(public), "online": True}
        self.renewal, self.renewals, self.ahead = 401, 0, 0

    def __call__(self, request):
        status, body = self.answer(request)
        return httpx.Response(status, json=body, headers={"date": formatdate(time.time() + self.ahead, usegmt=True)})

    def answer(self, request):
        path = request.url.path
        if path == "/v1/auth/refresh":
            self.renewals += 1
            if self.renewal != 200:
                return self.renewal, {"detail": "synthetic"}
            return 200, {"access_token": "new", "refresh_token": "next", "expires_at": int(time.time()) + 3600}
        if request.headers["authorization"] != "Bearer new":
            return 401, {"detail": "invalid_token_claims"}
        if path == "/v1/devices":
            return 200, {"devices": [self.other]}
        if abs(self.ahead) > cp.CLOCK_SKEW_S:
            return 401, {"detail": "invalid_device_signature"}
        return (200, {}) if path == "/v1/devices/register" else (503, {"detail": "host_offline"})


@pytest.fixture
def relay():
    return Relay()


@pytest.fixture
def manager(tmp_path, monkeypatch, relay):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    engine = LocalEngineBridge(
        engine_origin_provider=lambda: "http://127.0.0.1:47399", engine_pid_provider=lambda: 1, tunnel_secret_provider=lambda: "a" * 64,
        connect_info_fn=AsyncMock(return_value={"environmentId": "env", "connectProtocolVersion": 1}))
    mgr = ConnectManager(connect_dir=tmp_path, engine=engine, relay_http_transport=httpx.MockTransport(relay))
    mgr.store.update_settings({"host_enabled": True})
    yield mgr
    mgr.close()


def signed_in(manager, *, access="old", refresh="old", expires_in=-1):
    url = manager.store.get_settings()["relay_url"]
    manager.store.save_auth(url, {"access_token": access, "refresh_token": refresh, "expires_at": int(time.time()) + expires_in,
                                  "account": {"user_id": "owner", "email": "owner@example.test"}})
    return url


async def test_a_refused_sign_in_asks_to_sign_in_again(manager):
    signed_in(manager)
    assert (await manager.get_status())["signed_in"] is True                # nobody has asked the relay yet
    assert (await manager.list_devices())["sign_in_expired"] is True
    status = await manager.get_status()
    assert status["signed_in"] is False and status["sign_in_expired"] is True
    assert status["this_device"]["reason_code"] == "not_signed_in"
    assert manager.invite_reach()["state"] == "sign_in"
    with pytest.raises(ConnectError) as refused:
        await manager.connect_device("dev_other")
    assert refused.value.code == "not_signed_in"

    signed_in(manager, access="new", refresh="fresh", expires_in=3600)       # the person signs in again
    status = await manager.get_status()
    assert status["signed_in"] is True and "sign_in_expired" not in status
    assert "sign_in_expired" not in await manager.list_devices()


async def test_the_chat_does_not_take_an_ended_sign_in_for_the_other_computers_answer(manager, relay):
    """A 401 tells the chat that the other computer turned its session away."""
    url = signed_in(manager)

    async def token():
        return (await manager._require_access_token(url))[1]

    proxy = LocalDeviceProxy(device_id=relay.other["device_id"], name="Desktop", expected_environment_id="env-other", store=manager.store,
                             relay_url=url, host_public_key_ed25519=relay.other["public_key_ed25519"], get_access_token=token)
    await proxy.start()
    try:
        async with httpx.AsyncClient(trust_env=False) as chat:
            answer = await chat.get(proxy.origin + "/api/session")
        assert answer.status_code == 503 and answer.json()["error"]["code"] == "not_signed_in"
    finally:
        await proxy.stop()


async def test_a_refused_sign_in_is_not_asked_about_again_and_again(manager, relay, monkeypatch):
    """The sign-in service counts everybody's requests together, so a few computers that keep asking would lock all others out."""
    signed_in(manager)
    for _ in range(5):
        await manager.list_devices()
    assert relay.renewals == 1

    relay.renewal = 200                                                    # an older relay also refuses while the service is only busy
    monkeypatch.setattr(cc, "_REFUSED_RENEWAL_S", 0)
    assert (await manager.list_devices())["devices"][0]["name"] == "Desktop"
    assert (await manager.get_status())["signed_in"] is True


@pytest.mark.parametrize("busy", [429, 503])
async def test_a_busy_relay_does_not_end_the_sign_in(manager, relay, busy):
    signed_in(manager)
    relay.renewal = busy
    assert "sign_in_expired" not in await manager.list_devices()
    assert (await manager.get_status())["signed_in"] is True
    relay.renewal = 200
    assert (await manager.list_devices())["devices"][0]["name"] == "Desktop"


async def test_a_sign_in_that_cannot_be_renewed_ends_with_its_token(manager, relay):
    signed_in(manager, access="new", refresh="", expires_in=30)
    assert (await manager.get_status())["signed_in"] is True
    signed_in(manager, access="new", refresh="", expires_in=-1)
    assert (await manager.get_status())["sign_in_expired"] is True


@pytest.mark.parametrize("ahead", [180, -4000])
async def test_a_wrong_clock_is_named(manager, relay, monkeypatch, ahead):
    client = httpx.AsyncClient
    monkeypatch.setattr(cc.httpx, "AsyncClient", lambda **kw: client(**{**kw, "transport": httpx.MockTransport(relay)}))
    url = signed_in(manager, access="new", expires_in=3600 + ahead)          # the relay says when it ends, by its own clock

    async def register():
        await manager.host_runner.register_now(url, manager.store.load_auth(url))

    async def reason():
        return (await manager.get_status())["this_device"]["reason_code"]

    relay.ahead = ahead
    with pytest.raises(ConnectError) as refused:
        await register()
    assert refused.value.code == "register_failed"
    assert await reason() == "clock_wrong"
    with pytest.raises(ConnectError) as refused:
        await manager.connect_device(relay.other["device_id"])
    assert refused.value.code == "clock_wrong"
    assert relay.renewals == 0                                             # nor is a token renewed that only this clock calls ended

    relay.ahead = 0
    with pytest.raises(ConnectError) as refused:
        await manager.connect_device(relay.other["device_id"])
    assert refused.value.code == "host_offline"
    await register()
    assert await reason() == "tunnel_disconnected"


@pytest.mark.parametrize("mode", [
    {"auth_mode": "supabase", "supabase_url": "https://example.supabase.co", "supabase_publishable_key": "sb_publishable_synthetic"},
    {"auth_mode": "oidc", "oidc_issuer": "https://idp.example.org", "oidc_client_id": "nabla", "oidc_audience": "nabla",
     "oidc_token_url": "https://idp.example.org/token"},
], ids=["supabase", "oidc"])
def test_the_relay_tells_a_busy_sign_in_service_from_a_refused_sign_in(tmp_path, mode):
    answer = httpx.Response(429)
    relay = create_relay_app(RelayConfig(public_url="http://testserver", data_dir=tmp_path, **mode),
                             http_transport=httpx.MockTransport(lambda _: answer))
    with TestClient(relay) as client:
        assert client.post("/v1/auth/refresh", json={"refresh_token": "synthetic"}).status_code == 503
        answer = httpx.Response(400)
        assert client.post("/v1/auth/refresh", json={"refresh_token": "synthetic"}).status_code == 401
