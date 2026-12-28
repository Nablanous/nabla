"""초대받은 사람이 남의 PC 에 말하는 봉투와 릴레이의 길(D780) - 처리기는 흉내이고, 릴레이와 호스트 터널은 진짜다."""
from __future__ import annotations

import asyncio
import json
import re
import time

import httpx
import jwt
import pytest

from _guest_world import Person, Relay, manager, tunnel
from test_connect_e2e import _wait_until
from backend import connect_guest, connect_protocol as cp
from backend.connect_errors import ConnectError

TOKEN = "niv_" + "a" * 43


class Echo:
    """들인 사람을 적어 두고, 받은 요청을 그대로 돌려주는 처리기."""

    def __init__(self) -> None:
        self.visits: list[tuple] = []
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def enter(self, visitor, ask, token):
        self.visits.append((visitor, ask, token))
        return {"hello": visitor.name}

    async def call(self, request):
        if request["path"] == "/slow":
            self.started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                self.cancelled.set()
                raise
        if request["path"] == "/big":
            return {"status": 200, "body": "가" * 700_000}
        return {"status": 200, "body": json.dumps({key: request[key] for key in ("method", "path", "query", "session")}), "sent": request.get("body")}


# ── 링크와 증명 ───────────────────────────────────────────────────────────────────────
def test_links_name_one_computer_and_never_a_server():
    device = "dev_" + "a" * 26
    link = connect_guest.make_link("https://connect.nablanous.com", device, TOKEN)
    assert connect_guest.parse_link(f"  {link}\n") == (device, TOKEN)
    assert connect_guest.parse_link(f"nabla-pair://join/v1/{device}/{TOKEN}") == (device, TOKEN)
    for bad in (None, 3, "", link + "x", link.replace("dev_", "dov_"), link.replace("/join#", "/join?"), f"http://a.test/join#{device}.{TOKEN}",
                f"nabla-pair://relay/v1/{device}/{TOKEN}", link + "." * 400):
        assert connect_guest.parse_link(bad) is None


def test_proof_holds_only_for_one_body_one_computer_and_one_minute():
    key, public = cp.generate_ed25519_keypair()
    device = cp.derive_device_id(cp.ed25519_public_key_bytes(public))
    jwks = {"keys": [{"kty": "OKP", "crv": "Ed25519", "alg": "EdDSA", "use": "sig", "kid": "k1", "x": cp.ed25519_public_key_to_b64(public)}]}
    digest = cp.guest_body_digest(b"sealed")
    signed = dict(device_id=device, user_id="u1", google_sub="1234", email="ana@example.test", name="Ana", body_digest=digest)
    proof = cp.sign_guest_proof(key, "k1", "https://relay.test", **signed)
    good = dict(expected_issuer="https://relay.test", expected_device_id=device, body_digest=digest)
    assert cp.verify_guest_proof(proof, jwks, **good)["google_sub"] == "1234"
    for change in ({"expected_issuer": "https://other.test"}, {"expected_device_id": "dev_" + "b" * 26}, {"body_digest": cp.guest_body_digest(b"other")},
                   {"now": time.time() + cp.GUEST_PROOF_TTL_S + cp.CLOCK_SKEW_S + 5}):
        with pytest.raises(cp.ProtocolError):
            cp.verify_guest_proof(proof, jwks, **{**good, **change})
    # 같은 열쇠로 서명한 다른 종류의 표는 쓸 수 없다
    claims = jwt.decode(proof, options={"verify_signature": False})
    other = jwt.encode(claims, key, algorithm="EdDSA", headers={"kid": "k1", "typ": cp.ENGINE_ACCOUNT_PROOF_TYP})
    with pytest.raises(cp.ProtocolError):
        cp.verify_guest_proof(other, jwks, **good)


def test_reply_cannot_be_moved_or_blown_up():
    key = b"k" * 32
    sealed = connect_guest.seal_reply(key, "dev_x", "j1", {"a": 1})
    assert connect_guest.open_reply(key, "dev_x", "j1", sealed) == {"a": 1}
    for args in ((key, "dev_x", "j2", sealed), (key, "dev_y", "j1", sealed), (b"z" * 32, "dev_x", "j1", sealed)):
        with pytest.raises(Exception):
            connect_guest.open_reply(*args)
    bomb = connect_guest.seal_reply(key, "dev_x", "j1", {"a": "0" * (connect_guest.PLAIN_MAX + 10)})
    assert len(bomb) < 100_000
    with pytest.raises(ValueError):
        connect_guest.open_reply(key, "dev_x", "j1", bomb)


# ── 릴레이를 지나는 길 ─────────────────────────────────────────────────────────────────
async def test_two_computers_talk_through_the_relay(tmp_path, monkeypatch):
    ana, owner, echo = Person("ana@example.test", "Ana Lee"), Person("owner@example.test"), Echo()
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "host", monkeypatch, owner, echo) as host:
            device = host.store.get_or_create_device_key()[2]
            assert host.invite_reach() == {"state": "ready", "relay_url": relay.url, "device_id": device, "name": "Test Person", "email": "owner@example.test"}
            guest = manager(tmp_path / "guest", monkeypatch)
            relay.sign_in(guest, ana)

            assert await guest.guest_caller.enter(device, "peek", TOKEN) == {"hello": "Ana Lee"}
            visitor, ask, token = echo.visits[0]
            assert (ask, token, visitor.google_sub, visitor.email) == ("peek", TOKEN, ana.google_sub, ana.email)
            assert visitor.device_id == guest.store.get_or_create_device_key()[2]

            answer = await guest.guest_caller.call(device, session="s" * 43, method="POST", path="/api/x", query="a=1", body='{"b":"가"}')
            assert json.loads(answer["body"]) == {"method": "POST", "path": "/api/x", "query": "a=1", "session": "s" * 43}
            assert answer["sent"] == '{"b":"가"}'
            assert len((await guest.guest_caller.call(device, session="s" * 43, method="GET", path="/big"))["body"]) == 700_000
            # 릴레이가 지닌 파일 어디에도 초대와 요청의 글이 없다
            stored = b"".join(path.read_bytes() for path in (tmp_path / "relay").rglob("*") if path.is_file())
            assert TOKEN.encode() not in stored and b"/api/x" not in stored

            # 호스트가 다시 붙으면 열쇠가 바뀐다. 손님의 앱이 스스로 다시 받는다
            before = guest.guest_caller._keys[device]
            await host.host_runner.stop()
            with pytest.raises(ConnectError) as offline:
                await guest.guest_caller.call(device, session="s" * 43, method="GET", path="/api/x")
            assert (offline.value.status, offline.value.code) == (503, "host_offline")
            await host.host_runner.start()
            assert await host.host_runner.wait_connected(timeout=8.0) is True
            assert (await guest.guest_caller.call(device, session="s" * 43, method="GET", path="/api/x"))["status"] == 200
            assert guest.guest_caller._keys[device] is not before

            # 자기 PC 의 초대는 열리지 않는다
            mine = manager(tmp_path / "mine", monkeypatch)
            relay.sign_in(mine, owner)
            with pytest.raises(ConnectError) as own:
                await mine.guest_caller.enter(device, "peek", TOKEN)
            assert own.value.code == "own_computer"
            # 확인되지 않은 Google 메일은 들어오지 못한다
            stranger = manager(tmp_path / "stranger", monkeypatch)
            relay.sign_in(stranger, Person("odd@example.test", verified=False))
            with pytest.raises(ConnectError) as odd:
                await stranger.guest_caller.enter(device, "peek", TOKEN)
            assert odd.value.code == "engine_account_unverified"
            assert len(echo.visits) == 1


async def test_a_closed_window_stops_the_work_on_the_other_computer(tmp_path, monkeypatch):
    echo = Echo()
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "host", monkeypatch, Person("owner@example.test"), echo) as host:
            guest = manager(tmp_path / "guest", monkeypatch)
            relay.sign_in(guest, Person("ana@example.test"))
            device = host.store.get_or_create_device_key()[2]
            slow = asyncio.create_task(guest.guest_caller.call(device, session="s" * 43, method="GET", path="/slow"))
            await asyncio.wait_for(echo.started.wait(), 5)
            slow.cancel()
            await asyncio.wait_for(echo.cancelled.wait(), 5)
            await _wait_until(lambda: not host.host_runner._guest_tasks)


async def test_an_old_host_and_a_solo_install_take_no_guests(tmp_path, monkeypatch):
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "host", monkeypatch, Person("owner@example.test"), None) as host:
            assert host.invite_reach()["state"] == "unavailable"
            guest = manager(tmp_path / "guest", monkeypatch)
            relay.sign_in(guest, Person("ana@example.test"))
            with pytest.raises(ConnectError) as old:
                await guest.guest_caller.enter(host.store.get_or_create_device_key()[2], "peek", TOKEN)
            assert old.value.code == "host_outdated"
            with pytest.raises(ConnectError) as nobody:
                await guest.guest_caller.enter("dev_" + "a" * 26, "peek", TOKEN)
            assert nobody.value.code == "host_not_found"


# ── 문 ────────────────────────────────────────────────────────────────────────────────
class Wire:
    """손님과 문 사이의 릴레이 자리 - 시험이 바이트를 바꾸거나 다시 보낸다."""

    def __init__(self, door):
        self.door, self.last = door, None

    async def token(self, _rejected=None):
        return "http://relay.test", "t"

    def client(self, **_kw):
        async def handler(request: httpx.Request) -> httpx.Response:
            op, body = request.url.params["op"], request.content
            if op != "key":
                self.last = (op, body)
            try:
                return httpx.Response(200, content=await self.door.answer(op, body, cp.guest_body_digest(body)))
            except connect_guest.Refused as exc:
                return httpx.Response({"key_changed": 409, "expired": 409}.get(exc.code, 403), json={"detail": exc.code})

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _pair():
    host, public = cp.generate_ed25519_keypair()
    device = cp.derive_device_id(cp.ed25519_public_key_bytes(public))
    echo = Echo()

    async def verify(proof, digest):
        if proof != digest:
            raise cp.ProtocolError("wrong body")
        return {"sub": "u1", "google_sub": "g1", "iss": "https://relay.test", "email": "ana@example.test", "name": "Ana"}

    door = connect_guest.GuestDoor(host, device, echo, verify)
    wire = Wire(door)
    me, _ = cp.generate_ed25519_keypair()
    return door, wire, connect_guest.GuestCaller(wire.client, wire.token, lambda: me), echo


async def test_the_door_opens_each_envelope_once():
    door, wire, caller, echo = _pair()
    await caller.enter(door.device_id, "join", TOKEN)
    op, sealed = wire.last
    for proof in (cp.guest_body_digest(sealed), "other"):
        with pytest.raises(connect_guest.Refused):
            await door.answer(op, sealed, proof)
    # 한 바이트를 바꾸거나 다른 물음으로 보내면 열리지 않는다
    await caller.call(door.device_id, session="s", method="GET", path="/x")
    op, sealed = wire.last
    for changed in ((op, sealed[:-1] + bytes([sealed[-1] ^ 1])), ("enter", sealed), ("call", sealed[:20])):
        with pytest.raises(connect_guest.Refused):
            await door.answer(*changed, cp.guest_body_digest(changed[1]))
    assert len(echo.visits) == 1


async def test_an_old_envelope_and_a_wrong_clock(monkeypatch):
    door, wire, caller, _ = _pair()
    await caller.call(door.device_id, session="s", method="GET", path="/x")
    real = time.time
    # 호스트의 시계가 한 시간 뒤로 가도 손님의 앱이 다시 맞춘다
    monkeypatch.setattr(connect_guest.time, "time", lambda: real() + (3600 if _in_door() else 0))
    assert (await caller.call(door.device_id, session="s", method="GET", path="/x"))["status"] == 200
    assert caller._keys[door.device_id].offset >= 3590


def _in_door() -> bool:
    import sys

    frame = sys._getframe(2)
    return isinstance(frame.f_locals.get("self"), connect_guest.GuestDoor)


async def test_another_computer_cannot_answer_for_the_invited_one():
    door, _, _, _ = _pair()
    impostor, wire, caller, _ = _pair()
    with pytest.raises(ConnectError) as failed:
        await caller.enter(door.device_id, "peek", TOKEN)            # 답하는 쪽의 기기가 초대에 적힌 기기가 아니다
    assert failed.value.code == "guest_failed" and wire.last is None


# ── 초대 창과 릴레이의 문 ───────────────────────────────────────────────────────────────────────────
def test_the_invite_page_keeps_the_invite_in_the_browser(tmp_path):
    with Relay(tmp_path) as relay:
        page = httpx.get(f"{relay.url}/join", trust_env=False)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store" and page.headers["referrer-policy"] == "no-referrer"
        csp = page.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "unsafe-inline" not in csp and "connect-src" not in csp
        assert "nabla-pair://join/v1/" in page.text and not re.search(r"\b(?:src|href)=\"(?!https://nablanous\.com\")", page.text)


@pytest.mark.parametrize("send, status", [
    (dict(params={"op": "nope"}, content=b"x"), 400), (dict(params={"op": "call"}), 400), (dict(params={"op": "key"}, content=b"x"), 400),
    (dict(params={"op": "call"}, content=b"x", headers={"Origin": "https://nablanous.com"}), 400),
    (dict(params={"op": "call"}, content=b"x" * (cp.GUEST_MAX_REQUEST + 1)), 413),
])
def test_the_relay_refuses_odd_requests(tmp_path, send, status):
    with Relay(tmp_path) as relay:
        path, headers = f"{relay.url}/v1/devices/dev_{'a' * 26}/guest", dict(send.pop("headers", {}))
        assert httpx.post(path, params={"op": "key"}, trust_env=False).status_code == 401
        token = relay.token(Person("ana@example.test"))
        assert httpx.post(path, **send, headers={"Authorization": f"Bearer {token}", **headers}, trust_env=False).status_code == status
