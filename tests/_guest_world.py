"""초대 링크로 다른 PC 에서 들어오는 길(D780)의 시험 토대 - 진짜 릴레이(루프백 포트, 가짜 Supabase), 진짜 호스트 터널, 진짜 두 앱.

- `Relay` 는 릴레이 앱을 루프백 포트에서 돌린다. 계정은 `Person` 하나가 하나이고 토큰은 가짜 발급자가 서명한다. 바깥 네트워크는 쓰지 않는다.
- `host(world)` 는 `_team_world.make_world` 의 앱에 Connect 를 붙여 터널을 연다. 채팅 엔진은 없고 그 확인만 바꿔 끼운다.
"""
from __future__ import annotations

import contextlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from backend import connect_protocol as cp
from backend.connect_client import ConnectManager, LocalEngineBridge, VerifiedEngineTarget
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig
from test_connect_e2e import _LiveUvicorn, _bind_loopback_socket

# 설정을 하나도 고치지 않은 설치 - `_team_world.make_world(**SOLO)`
SOLO = dict(switch=False, NABLA_SUPABASE_URL=None, NABLA_SUPABASE_PUBLISHABLE_KEY=None, NABLA_OWNER_EMAIL=None, NABLA_PUBLIC_ORIGIN=None)
SUPABASE = "https://example.supabase.co"
KID = "sb-es256-guest"


@dataclass
class Person:
    email: str
    name: str = "Test Person"
    google_sub: str = field(default_factory=lambda: str(uuid.uuid4().int)[:21])
    user_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    verified: bool = True


class Relay:
    def __init__(self, tmp_path) -> None:
        self._idp, _ = cp.generate_dpop_keypair()
        self.people: dict[str, Person] = {}
        self._sock = _bind_loopback_socket()
        self.url = f"http://127.0.0.1:{self._sock.getsockname()[1]}"
        self.app = create_relay_app(
            RelayConfig(public_url=self.url, auth_mode="supabase", data_dir=tmp_path / "relay", supabase_url=SUPABASE,
                        supabase_publishable_key="sb_publishable_" + "c" * 24, require_entitlement=False),
            http_transport=httpx.MockTransport(self._supabase))
        self._server = _LiveUvicorn(self.app, sock=self._sock)

    def _supabase(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/jwks.json"):
            return httpx.Response(200, json={"keys": [{**cp.dpop_public_jwk(self._idp.public_key()), "alg": "ES256", "use": "sig", "kid": KID}]})
        if request.url.path == "/auth/v1/user":
            who = self.people[jwt.decode(request.headers["authorization"].split(" ")[1], options={"verify_signature": False})["sub"]]
            return httpx.Response(200, json={
                "id": who.user_id, "email": who.email, "email_confirmed_at": "2026-01-01T00:00:00Z",
                "identities": [{"provider": "google", "id": who.google_sub, "identity_data": {
                    "sub": who.google_sub, "email": who.email, "email_verified": who.verified, "full_name": who.name}}]})
        if request.url.path == "/auth/v1/token":                  # the refresh token of a person is their user_id
            who = self.people[json.loads(request.content)["refresh_token"]]
            return httpx.Response(200, json={"access_token": self.token(who), "refresh_token": who.user_id, "expires_in": 3600})
        return httpx.Response(200, json=[])

    def token(self, who: Person) -> str:
        self.people[who.user_id] = who
        now = int(time.time())
        return jwt.encode({"iss": f"{SUPABASE}/auth/v1", "aud": "authenticated", "sub": who.user_id, "role": "authenticated", "email": who.email,
                           "email_verified": True, "iat": now, "exp": now + 3600, "user_metadata": {"full_name": who.name}},
                          self._idp, algorithm="ES256", headers={"kid": KID})

    def sign_in(self, manager: ConnectManager, who: Person) -> None:
        manager.store.update_settings({"relay_url": self.url})
        manager.store.save_auth(self.url, {"access_token": self.token(who), "refresh_token": "", "expires_at": int(time.time()) + 3600,
                                           "account": {"user_id": who.user_id, "email": who.email, "tier": "free"}, "auth_mode": "supabase"})

    def __enter__(self) -> "Relay":
        self._server.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._server.stop()


def manager(path, monkeypatch) -> ConnectManager:
    """엔진 없이 릴레이에만 붙는 Connect."""
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    found = ConnectManager(connect_dir=path, engine=LocalEngineBridge(engine_origin_provider=lambda: "http://127.0.0.1:9", tunnel_secret_provider=lambda: "x" * 40))
    target = VerifiedEngineTarget("http://127.0.0.1:9", "x" * 40, None, None, "env-guest-tests", None)

    async def verified():
        return target

    monkeypatch.setattr(found.host_runner, "_ensure_engine_connect_verified", verified)
    return found


@contextlib.asynccontextmanager
async def tunnel(relay: Relay, path, monkeypatch, who: Person, guests: Any, hooks: Any = None):
    """`guests` · `hooks` 처리기를 단 호스트 하나를 릴레이에 붙인다."""
    host = manager(path, monkeypatch)
    host.host_runner.guests, host.host_runner.hooks = guests, hooks
    relay.sign_in(host, who)
    host.store.update_settings({"host_enabled": True, "device_name": "Host PC"})
    await host.host_runner.start()
    try:
        assert await host.host_runner.wait_connected(timeout=8.0) is True
        yield host
    finally:
        await host.host_runner.stop()
