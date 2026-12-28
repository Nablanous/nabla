"""The signed answer that says who runs the service (D882): how the Relay gives it, and how it is read."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from backend import connect_protocol as cp
from backend.connect_client import ConnectManager
from backend.connect_relay import __main__ as relay_main
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig
from backend.connect_store import ConnectStore

pytestmark = pytest.mark.no_api_auth

SUPABASE = "https://example.supabase.co"
RELAY = "http://testserver"
USER = "11111111-2222-3333-4444-555555555555"
ADMIN = "admin@example.com"
DAY = 86400
NOW = 1_800_000_000


class Supabase:
    """The sign-in service, as far as a sign-in needs it. Its answers can be changed from the test."""

    def __init__(self) -> None:
        self.key, public = cp.generate_dpop_keypair()
        self.jwks = {"keys": [{**cp.dpop_public_jwk(public), "alg": "ES256", "use": "sig", "kid": "k1"}]}
        self.email = ADMIN
        self.identities = self.google(ADMIN)
        self.user_status = 200
        self.asked = 0

    @staticmethod
    def google(email: str, **changes) -> list[dict]:
        data = {"sub": "google-sub-1", "email": email, "email_verified": True, **changes}
        return [{"provider": "google", "id": "google-sub-1", "provider_id": "google-sub-1", "identity_data": data}]

    def tokens(self) -> dict:
        now = int(time.time())
        claims = {"iss": f"{SUPABASE}/auth/v1", "aud": "authenticated", "sub": USER, "email": self.email,
                  "email_verified": True, "iat": now, "exp": now + 3600}
        access = jwt.encode(claims, self.key, algorithm="ES256", headers={"kid": "k1"})
        return {"access_token": access, "refresh_token": "refresh-1", "expires_in": 3600}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/.well-known/jwks.json":
            return httpx.Response(200, json=self.jwks)
        if request.url.path == "/auth/v1/token":
            return httpx.Response(200, json=self.tokens())
        if request.url.path == "/auth/v1/user":
            self.asked += 1
            return httpx.Response(self.user_status, json={"id": USER, "identities": self.identities})
        return httpx.Response(404, json={})


def relay(tmp_path, supabase, **changes):
    config = {"public_url": RELAY, "auth_mode": "supabase", "data_dir": tmp_path / "relay", "supabase_url": SUPABASE,
              "supabase_publishable_key": "sb_publishable_demo", "admin_emails": (ADMIN,), **changes}
    return create_relay_app(RelayConfig(**config), http_transport=httpx.MockTransport(supabase))


def sign_in(client: TestClient) -> dict:
    verifier = "v" * 64
    challenge = cp.b64url_encode(hashlib.sha256(verifier.encode()).digest())
    started = client.post("/v1/auth/start", json={"code_challenge": challenge, "code_challenge_method": "S256", "device_name": "PC"}).json()
    link = parse_qs(urlsplit(started["authorize_url"]).query)["s"][0]
    client.get("/v1/auth/go", params={"s": link}, follow_redirects=False)
    gone = client.post("/v1/auth/go", params={"s": link}, follow_redirects=False)
    client.cookies.clear()
    client.cookies.set("nabla_connect_oauth", gone.cookies["nabla_connect_oauth"])
    assert client.get("/v1/auth/callback", params={"code": "code-1"}).status_code == 200
    answer = client.post("/v1/auth/poll", json={"login_id": started["login_id"], "poll_token": started["poll_token"], "code_verifier": verifier})
    assert answer.status_code == 200, answer.text
    return answer.json()


def renew(client: TestClient) -> dict:
    answer = client.post("/v1/auth/refresh", json={"refresh_token": "refresh-1"})
    assert answer.status_code == 200, answer.text
    return answer.json()


def keys_of(client: TestClient) -> dict:
    return client.get("/.well-known/nabla-connect.json").json()


# ── the Relay's answer ───────────────────────────────────────────────────────


def test_the_admin_is_told_so_at_sign_in_and_at_every_renewal(tmp_path):
    supabase = Supabase()
    with TestClient(relay(tmp_path, supabase)) as client:
        for answer in (sign_in(client), renew(client)):
            role = cp.read_account_role_proof(answer["role_proof"], keys_of(client), expected_issuer=RELAY)
            assert (role.user_id, role.role) == (USER, "admin") and role.valid_at(time.time())
            assert answer["account"]["user_id"] == USER
            said = jwt.decode(answer["role_proof"], options={"verify_signature": False})
            assert set(said) == {"iss", "aud", "sub", "role", "iat", "exp"}          # no address travels with it
    assert supabase.asked == 2


def test_everybody_else_is_told_that_they_are_not_and_nobody_is_asked_about_them(tmp_path):
    supabase = Supabase()
    supabase.email, supabase.identities = "alice@example.com", Supabase.google("alice@example.com")
    with TestClient(relay(tmp_path, supabase)) as client:
        assert sign_in(client)["role_proof"] == "" and renew(client)["role_proof"] == ""
    assert supabase.asked == 0


def test_a_relay_without_admins_makes_none(tmp_path):
    supabase = Supabase()
    with TestClient(relay(tmp_path, supabase, admin_emails=())) as client:
        assert sign_in(client)["role_proof"] == "" and renew(client)["role_proof"] == ""


@pytest.mark.parametrize("identities", [
    [],                                                                               # signed up with an address and a password
    [{"provider": "email", "id": "1", "identity_data": {"email": ADMIN, "email_verified": True, "sub": "1"}}],
    Supabase.google(ADMIN, email_verified=False),
    Supabase.google("someone@example.com"),                                           # the Google account behind it is another one
    Supabase.google(ADMIN) + Supabase.google(ADMIN),
])
def test_the_address_alone_makes_nobody_an_admin(tmp_path, identities):
    supabase = Supabase()
    supabase.identities = identities
    with TestClient(relay(tmp_path, supabase)) as client:
        assert sign_in(client)["role_proof"] == "" and renew(client)["role_proof"] == ""


@pytest.mark.parametrize("status", [500, 503, 429])
def test_nothing_is_said_when_it_cannot_be_known_and_the_sign_in_still_works(tmp_path, status):
    supabase = Supabase()
    supabase.user_status = status
    with TestClient(relay(tmp_path, supabase)) as client:
        for answer in (sign_in(client), renew(client)):
            assert "role_proof" not in answer and answer["access_token"] and answer["account"]["email"] == ADMIN


def test_a_relay_with_a_shared_secret_says_nothing_about_roles(tmp_path):
    config = RelayConfig(public_url=RELAY, auth_mode="shared_secret", data_dir=tmp_path, shared_secret="s" * 32, admin_emails=(ADMIN,))
    with TestClient(create_relay_app(config)) as client:
        answer = client.post("/v1/auth/shared-secret", json={"secret": "s" * 32}).json()
        assert "role_proof" not in answer
        renewed = client.post("/v1/auth/refresh", json={"refresh_token": answer["refresh_token"]}).json()
        assert renewed["access_token"] and "role_proof" not in renewed


# ── its settings ─────────────────────────────────────────────────────────────


def test_the_admins_come_from_the_environment():
    assert RelayConfig.from_env({}).admin_emails == ()
    config = RelayConfig.from_env({"NABLA_CONNECT_ADMIN_EMAILS": " Admin@Example.com, admin@example.com ,second@example.com,"})
    assert config.admin_emails == ("admin@example.com", "second@example.com")


def test_starting_the_relay_by_hand_keeps_every_setting(tmp_path, monkeypatch):
    pin = cp.ed25519_public_key_to_b64(cp.generate_ed25519_keypair()[1])
    for name, value in {
        "NABLA_CONNECT_DATA_DIR": str(tmp_path / "from-env"), "NABLA_CONNECT_SHARED_SECRET": "s" * 32,
        "NABLA_CONNECT_ALLOWED_EMAILS": "a@example.com", "NABLA_CONNECT_ADMIN_EMAILS": ADMIN,
        "NABLA_CONNECT_TRUSTED_MCP_ISSUERS": "https://mcp.example.com", "NABLA_CONNECT_TRUSTED_MCP_KEYS": f"https://mcp.example.com={pin}",
        "NABLA_CONNECT_GOOGLE_CLIENT_IDS": "123-abc.apps.googleusercontent.com", "NABLA_CONNECT_SELECTION": "1",
    }.items():
        monkeypatch.setenv(name, value)
    made = []
    monkeypatch.setattr(relay_main, "create_relay_app", lambda config: made.append(config))
    monkeypatch.setattr(relay_main.uvicorn, "run", lambda app, **options: made.append(options))
    monkeypatch.setattr(relay_main._winaccept, "install", lambda: None)
    assert relay_main.main(["--port", "9191", "--data-dir", str(tmp_path / "given")]) == 0
    config, options = made
    wanted = {**vars(RelayConfig.from_env()), "bind_port": 9191, "data_dir": tmp_path / "given"}
    assert vars(config) == wanted and options["port"] == 9191
    assert config.trusted_google_client_ids and config.trusted_mcp_issuers == ("https://mcp.example.com",) and config.admin_emails == (ADMIN,)


# ── reading it ───────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def signer():
    private, public = cp.generate_ed25519_keypair()
    return private, {"keys": [cp.ed25519_public_jwk(public, "relay_1")]}


def proof(private, *, kid="relay_1", typ=cp.ACCOUNT_ROLE_PROOF_TYP, alg="EdDSA", key=None, **changes) -> str:
    claims = {"iss": RELAY, "aud": cp.ACCOUNT_ROLE_AUDIENCE, "sub": USER, "role": "admin", "iat": NOW, "exp": NOW + 30 * DAY, **changes}
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key or private, algorithm=alg, headers={"typ": typ, "kid": kid})


def test_it_holds_for_thirty_days_and_the_time_is_asked_each_time(signer):
    private, keys = signer
    token = cp.sign_account_role_proof(private, "relay_1", RELAY + "/", user_id=USER, role="admin", now=NOW)
    role = cp.read_account_role_proof(token, keys, expected_issuer=RELAY)
    assert role == cp.AccountRole(USER, "admin", NOW, NOW + 30 * DAY)
    assert role.valid_at(NOW) and role.valid_at(NOW + 30 * DAY - 1) and not role.valid_at(NOW + 30 * DAY)
    assert role.valid_at(NOW - DAY) and not role.valid_at(NOW - DAY - 1)               # the clock of a computer may be a day behind


@pytest.mark.parametrize("changes", [
    {"typ": cp.GUEST_PROOF_TYP}, {"typ": "JWT"}, {"kid": "relay_2"}, {"iss": "https://other.example"}, {"aud": "other"},
    {"role": "user"}, {"role": "owner"}, {"role": ["admin"]}, {"role": None}, {"sub": ""}, {"sub": None}, {"sub": "a b"},
    {"iat": None}, {"exp": None}, {"exp": NOW}, {"exp": NOW + 30 * DAY + 1}, {"iat": True}, {"exp": NOW + 0.5},
    {"alg": "HS256", "key": "k" * 40},
])
def test_anything_else_is_refused(signer, changes):
    private, keys = signer
    with pytest.raises(cp.ProtocolError):
        cp.read_account_role_proof(proof(private, **changes), keys, expected_issuer=RELAY)


def test_only_the_relay_can_sign_it(signer):
    private, keys = signer
    other, _ = cp.generate_ed25519_keypair()
    good = proof(private)
    head, body, signature = good.split(".")
    changed = cp.b64url_encode(cp.b64url_decode(body).replace(USER.encode(), b"9" * len(USER)))
    for token in (proof(other), f"{head}.{changed}.{signature}", f"{head}.{body}.", "", "x", "a.b.c", None, "x" * 9000):
        with pytest.raises(cp.ProtocolError):
            cp.read_account_role_proof(token, keys, expected_issuer=RELAY)
    assert cp.read_account_role_proof(good, keys, expected_issuer=RELAY).role == "admin"


@pytest.mark.parametrize(("user", "role"), [("", "admin"), ("a b", "admin"), (None, "admin"), (USER, "owner"), (USER, "")])
def test_nothing_else_is_ever_signed(signer, user, role):
    with pytest.raises(cp.ProtocolError):
        cp.sign_account_role_proof(signer[0], "relay_1", RELAY, user_id=user, role=role)


# ── how the app keeps it ─────────────────────────────────────────────────────

APP_RELAY = "https://relay.example.test"


class RelayOfTheApp:
    """What the app asks when it signs in, renews and signs out. ``says`` is what the answers carry beside the tokens."""

    def __init__(self, **says) -> None:
        self.says, self.status, self.renewals, self.hold = says, 200, 0, None

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/auth/start":
            return httpx.Response(200, json={"login_id": "login-1", "poll_token": "poll-1", "authorize_url": f"{APP_RELAY}/v1/auth/go?s=1", "expires_in": 300})
        if path in ("/v1/auth/poll", "/v1/auth/refresh", "/v1/auth/shared-secret"):
            if path == "/v1/auth/refresh":
                self.renewals += 1
                if self.hold is not None:
                    await self.hold.wait()
            tokens = {"access_token": f"access-{self.renewals}", "refresh_token": f"refresh-{self.renewals}", "expires_at": int(time.time()) + 3600}
            return httpx.Response(self.status, json={**tokens, "account": {"user_id": USER, "email": ADMIN}, **self.says})
        return httpx.Response(200, json={"auth_mode": "supabase"}) if path == "/healthz" else httpx.Response(404)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    opened = []

    def start(relay: RelayOfTheApp, *, signed_in: bool = False) -> tuple[ConnectManager, ConnectStore]:
        store = ConnectStore(tmp_path / "connect")
        store.update_settings({"relay_url": APP_RELAY, "host_enabled": False})
        if signed_in:
            store.save_auth(APP_RELAY, {"access_token": "access-0", "refresh_token": "refresh-0", "expires_at": int(time.time()) + 3600,
                                        "account": {"user_id": USER, "email": ADMIN}, "auth_mode": "supabase"})
        opened.append(store)
        return ConnectManager(store=store, relay_http_transport=httpx.MockTransport(relay)), store

    yield start
    for store in opened:
        store.close()


def kept(store: ConnectStore):
    return json.loads(store.role_path.read_text(encoding="utf-8"))["proof"] if store.role_known() else None


async def settled(manager: ConnectManager) -> None:
    while manager._refresh_tasks:
        await asyncio.gather(*list(manager._refresh_tasks))


@pytest.mark.asyncio
@pytest.mark.parametrize(("says", "wanted"), [({"role_proof": "signed"}, "signed"), ({"role_proof": ""}, ""), ({}, ""), ({"role_proof": 7}, "")])
async def test_a_sign_in_keeps_the_answer_and_signing_out_drops_it(app, says, wanted):
    manager, store = app(RelayOfTheApp(**says))
    try:
        assert kept(store) is None
        assert (await manager.poll_auth((await manager.start_auth())["login_id"]))[0] == 200
        assert kept(store) == wanted
        await manager.logout()
        assert kept(store) is None and store.load_auth(APP_RELAY) is None
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_signing_in_as_somebody_else_never_keeps_the_answer_of_the_last_one(app):
    relay = RelayOfTheApp(role_proof="signed")
    manager, store = app(relay)
    try:
        await manager.poll_auth((await manager.start_auth())["login_id"])
        assert kept(store) == "signed"
        relay.says = {}                                                               # the relay cannot tell for the next account
        await manager.poll_auth((await manager.start_auth())["login_id"])
        assert kept(store) == ""
        store.save_role_proof("signed")
        await manager.login_shared_secret(shared_secret="s" * 32)
        assert kept(store) == ""
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_every_renewal_brings_the_answer_and_a_relay_that_cannot_tell_changes_nothing(app):
    relay = RelayOfTheApp(role_proof="first")
    manager, store = app(relay, signed_in=True)

    async def renew_now() -> None:
        assert await manager._refresh_auth_if_possible(APP_RELAY, rejected=store.load_auth(APP_RELAY)["access_token"])

    try:
        for says, wanted in (({"role_proof": "first"}, "first"), ({}, "first"), ({"role_proof": "second"}, "second"), ({"role_proof": ""}, ""), ({}, "")):
            relay.says = says
            await renew_now()
            assert kept(store) == wanted, says
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_a_sign_in_from_before_asks_once_and_the_app_does_not_wait(app):
    relay = RelayOfTheApp(role_proof="signed")
    relay.hold = asyncio.Event()
    manager, store = app(relay, signed_in=True)
    try:
        await asyncio.wait_for(manager.start(), timeout=5)                            # the relay has not answered yet
        assert kept(store) is None
        relay.hold.set()
        await asyncio.wait_for(settled(manager), timeout=5)
        assert (kept(store), relay.renewals, store.load_auth(APP_RELAY)["access_token"]) == ("signed", 1, "access-1")
    finally:
        await manager.stop()
    again, store = app(relay)
    try:
        await again.start()
        await asyncio.wait_for(settled(again), timeout=5)
        assert relay.renewals == 1                                                    # it is known now
    finally:
        await again.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(("signed_in", "status", "renewals"), [(False, 200, 0), (True, 503, 1), (True, 401, 1)])
async def test_nobody_is_asked_without_a_sign_in_and_a_refusal_keeps_it(app, signed_in, status, renewals):
    relay = RelayOfTheApp(role_proof="signed")
    relay.status = status
    manager, store = app(relay, signed_in=signed_in)
    try:
        await manager.start()
        await asyncio.wait_for(settled(manager), timeout=5)
        assert relay.renewals == renewals and kept(store) is None
        assert (store.load_auth(APP_RELAY) is not None) is signed_in
    finally:
        await manager.stop()
