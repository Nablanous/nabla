"""Nabla Connect 일회용 페어링 코드(D725) - 진짜 Relay · 호스트 터널 · 새 기기를 한 프로세스에 띄워, 쓰는 사람이 겪는 결과로 잰다."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partialmethod
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from backend import connect_api, connect_pairing as pairing, connect_protocol as cp
from backend.connect_client import ConnectError, ConnectManager, LocalEngineBridge
from backend.connect_store import ConnectStore
from backend.connect_relay import app as relay
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.broker import HostConnection, RelayBroker
from backend.connect_relay.config import RelayConfig
from tests.test_connect_client import _build_mock_engine_app, _free_port, _LiveUvicorn

pytestmark = pytest.mark.no_api_auth


@pytest.fixture(autouse=True)
def _fast_scrypt_for_tests(monkeypatch):
    """프로덕션 기본값(`SCRYPT_N == 2**17`)을 잠그고, 모든 페어링 테스트에서는 경량 `2**4` 를 쓴다."""
    assert pairing.SCRYPT_N == 2**17
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)

SECRET = "pairing-shared-secret-5566778899"
ENV_ID = "env-pairing-host"


def withdrawal(credential_id: str, state: str, consumed_by: dict[str, Any] | None = None) -> dict[str, Any]:
    """자격 하나를 거두라는 요청에 Chat 이 하는 답(D725). `revoked` 는 이번 요청이 거두었는지만 말한다."""
    return {
        "ok": True,
        "revoked": state == "withdrawn",
        "kind": "credential",
        "credentialId": credential_id,
        "state": state,
        "consumedBy": consumed_by,
        "revokedGrants": int(state == "withdrawn"),
        "revokedSessions": 0,
    }


class Chat:
    """호스트의 Chat 엔진 흉내 - 자격을 기기 키에 묶어 두고, 그 키의 것을 모두 지우거나 아직 안 쓴 자격 하나를 번호로 거둔다."""

    def __init__(self) -> None:
        self.issued = 0
        self.roles: list[str] = []
        self.credentials: dict[str, list[str]] = {}  # 기기 키마다 아직 살아 있는 자격(안 쓴 것과, 쓴 뒤 세션이 살아 있는 것)
        self.owner: dict[str, str] = {}
        self.used: list[str] = []
        self.down = False
        self.asked = threading.Event()
        self.ready = asyncio.Event()
        self.ready.set()

    async def mint(self, _label: str, role: str, ttl_seconds: int, *, device_thumbprint: str) -> dict[str, Any]:
        self.asked.set()
        await self.ready.wait()
        if self.down:
            raise ConnectError(503, "engine_unavailable", "Chat is not running")
        self.issued += 1
        self.roles.append(role)
        credential = f"cred-{self.issued}"
        self.credentials.setdefault(device_thumbprint, []).append(credential)
        self.owner[credential] = device_thumbprint
        return {
            "credential": credential,
            "credentialId": f"id-{credential}",
            "environmentId": ENV_ID,
            "expiresAt": int(time.time()) + ttl_seconds,
        }

    async def revoke(self, device_thumbprint: str) -> bool:
        self.credentials.pop(device_thumbprint, None)
        return True

    def take_back(self, credential_id: str) -> dict[str, Any]:
        """자격 하나를 거둔다. 쓰인 자격은 그 자격이 연 세션(자격과 같은 번호)이 어떤지로 답한다."""
        credential = credential_id.removeprefix("id-")
        device = self.owner.get(credential)
        if device is None:
            return withdrawal(credential_id, "not_found")
        kept = self.credentials.get(device, [])
        if credential in self.used:
            live = credential in kept
            session = {"sessionId": credential_id, "active": live, "deviceThumbprint": device if live else None}
            return withdrawal(credential_id, "consumed", session)
        if credential not in kept:
            return withdrawal(credential_id, "already_revoked")
        kept.remove(credential)
        if not kept:
            del self.credentials[device]
        return withdrawal(credential_id, "withdrawn")

    async def withdraw(self, credential_id: str) -> dict[str, Any]:
        self.asked.set()
        await asyncio.sleep(0.1)
        await self.ready.wait()
        return self.take_back(credential_id)


@dataclass
class World:
    host: ConnectManager
    laptop: ConnectManager
    tablet: ConnectManager
    relay_url: str
    relay_bodies: list[bytes]
    chat: Chat

    def approved(self) -> list[str]:
        return [c["client_label"] for c in self.host.list_clients()["clients"]]

    def expire_code(self) -> None:
        self.host.host_runner.pairing._clock = lambda: time.time() + pairing.CODE_TTL_S


@asynccontextmanager
async def connect_world(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)
    tunnel_secret = "c" * 64
    engine_port, relay_port = _free_port(), _free_port()
    relay_url = f"http://127.0.0.1:{relay_port}"
    engine_app, _ = _build_mock_engine_app(environment_id=ENV_ID, expected_tunnel_secret=tunnel_secret)
    relay_app = create_relay_app(
        RelayConfig(public_url=relay_url, auth_mode="shared_secret", data_dir=tmp_path / "relay", shared_secret=SECRET)
    )
    relay_bodies: list[bytes] = []

    async def recording_relay(scope, receive, send):
        async def record():
            message = await receive()
            relay_bodies.append(message.get("body") or (message.get("text") or "").encode() or message.get("bytes") or b"")
            return message

        await relay_app(scope, record, send)

    chat = Chat()

    async def connect_info() -> dict[str, Any]:
        return {"environmentId": ENV_ID, "connectProtocolVersion": 1, "directEndpoints": []}

    def manager(name: str) -> ConnectManager:
        bridge = LocalEngineBridge(
            engine_origin_provider=lambda: f"http://127.0.0.1:{engine_port}",
            tunnel_secret_provider=lambda: tunnel_secret,
            connect_info_fn=connect_info,
            mint_credential_fn=chat.mint,
            revoke_client_fn=chat.revoke,
        )
        bridge.withdraw_credential = chat.withdraw
        return ConnectManager(connect_dir=tmp_path / name, engine=bridge)

    managers = {name: manager(name) for name in ("Studio PC", "Travel Laptop", "Tablet")}
    with _LiveUvicorn(recording_relay, relay_port), _LiveUvicorn(engine_app, engine_port):
        try:
            for name, mgr in managers.items():
                await mgr.login_shared_secret(shared_secret=SECRET, relay_url=relay_url)
                await mgr.update_settings({"device_name": name})
            host = managers["Studio PC"]
            await host.update_settings({"host_enabled": True})
            assert await host.host_runner.wait_connected(timeout=30.0)
            yield World(host, managers["Travel Laptop"], managers["Tablet"], relay_url, relay_bodies, chat)
        finally:
            for mgr in reversed(managers.values()):
                await mgr.stop()
                mgr.close()


async def refused(call, code: str) -> ConnectError:
    with pytest.raises(ConnectError) as err:
        await call
    assert err.value.code == code
    return err.value


async def until_paired(w: World, code_id: str) -> dict[str, Any]:
    """호스트의 창이 새 기기가 연결됐다고 말할 때까지."""
    async with asyncio.timeout(30):
        while (window := w.host.get_pairing_code(code_id))["status"] != "paired":
            await asyncio.sleep(0.01)
    return window


def wrong_code(code: str) -> str:
    """같은 컴퓨터로 가지만(첫 글자) 비밀이 틀린 코드."""
    return code[:-1] + ("0" if code[-1] != "0" else "1")


# ── 정상 페어링 ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_typed_code_connects_a_new_device_without_a_second_approval(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        assert shown["status"] == "waiting" and shown["reachable"] is True

        connected = await w.laptop.redeem_pairing_code(shown["code"].lower().replace("-", " "))

        assert (connected["status"], connected["environment_id"], connected["name"]) == ("connected", ENV_ID, "Studio PC")
        assert connected["proxy_origin"].startswith("http://127.0.0.1:")
        assert w.approved() == ["Travel Laptop"]
        assert w.host.list_approvals()["approvals"] == []
        after = await until_paired(w, shown["id"])
        assert after["device"]["label"] == "Travel Laptop"
        assert "code" not in after and "link" not in after


@pytest.mark.asyncio
async def test_only_a_valid_pairing_code_restores_auto_connect(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        host = w.host.store.get_or_create_device_key()[2]
        await w.laptop.disconnect_device(host)
        shown = await w.host.create_pairing_code()
        await refused(w.laptop.redeem_pairing_code(wrong_code(shown["code"])), "pairing_code_rejected")
        await refused(w.laptop.connect_device(host, approved_only=True), "device_disconnected")
        assert (await w.laptop.redeem_pairing_code(shown["code"]))["status"] == "connected"
        await until_paired(w, shown["id"])
        assert next(d for d in (await w.laptop.list_devices())["devices"] if d["device_id"] == host)["auto_connect"] is True
        jkt = w.laptop.store.get_or_create_dpop_key()[2]
        owner = w.laptop.store.get_saved_device(host)["owner_user_id"]
        assert owner and w.host.store.get_approved_client(jkt)["owner_user_id"] == owner


@pytest.mark.asyncio
async def test_the_link_connects_and_the_relay_never_sees_the_code(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()

        assert (await w.laptop.redeem_pairing_code(f"  {shown['link']}\n"))["status"] == "connected"

        secret = shown["code"].replace("-", "").encode()
        carried = b"".join(w.relay_bodies) + (tmp_path / "relay" / "relay.sqlite").read_bytes()
        assert carried and secret not in carried


@pytest.mark.asyncio
async def test_a_device_that_already_asked_for_approval_leaves_no_request_behind(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        status, _ = await w.laptop.connect_device(host_id)
        assert status == 202 and len(w.host.list_approvals()["approvals"]) == 1

        await w.laptop.redeem_pairing_code((await w.host.create_pairing_code())["code"])

        assert w.host.list_approvals()["approvals"] == []


# ── 만료 · 1회 소비 · 시도 제한 · 기기 키 ─────────────────────────────────────


@pytest.mark.asyncio
async def test_an_expired_code_is_refused(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        assert 0 < shown["expires_at"] - time.time() <= 300
        w.expire_code()

        await refused(w.laptop.redeem_pairing_code(shown["code"]), "pairing_code_rejected")

        assert w.approved() == []
        assert w.host.get_pairing_code(shown["id"])["status"] == "expired"


@pytest.mark.asyncio
async def test_a_used_code_does_not_admit_another_device_key(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        await w.laptop.redeem_pairing_code(shown["code"])

        await refused(w.tablet.redeem_pairing_code(shown["code"]), "pairing_code_rejected")
        await refused(w.tablet.redeem_pairing_code(shown["link"]), "pairing_code_rejected")

        assert w.approved() == ["Travel Laptop"]


@pytest.mark.asyncio
async def test_a_removed_device_cannot_return_with_the_code_it_used(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        await w.laptop.redeem_pairing_code(shown["code"])
        assert (await w.laptop.redeem_pairing_code(shown["code"]))["status"] == "connected"  # 답을 잃은 기기의 재시도

        await w.host.revoke_client(w.host.get_pairing_code(shown["id"])["device"]["client_jkt"])

        await refused(w.laptop.redeem_pairing_code(shown["code"]), "pairing_code_rejected")
        assert w.approved() == []


@pytest.mark.asyncio
async def test_five_wrong_codes_lock_the_right_one(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        for _ in range(pairing.MAX_ATTEMPTS):
            await refused(w.tablet.redeem_pairing_code(wrong_code(shown["code"])), "pairing_code_rejected")

        assert w.host.get_pairing_code(shown["id"])["status"] == "locked"
        await refused(w.laptop.redeem_pairing_code(shown["code"]), "pairing_code_rejected")
        assert w.approved() == []
        assert w.host.list_approvals()["approvals"] == []  # 틀린 코드가 승인 요청으로 바뀌지 않는다


DESK_HOST = "dev_" + "a" * 26


def desk_proof(client_jkt: str, code: str | None = None, host_device_id: str = DESK_HOST) -> cp.ClientMintProofClaims:
    """기기 하나의 요청 - `code` 를 알면 맞는 꼬리표, 모르면 아무 꼬리표."""
    request = dict(host_device_id=host_device_id, client_jkt=client_jkt, client_enc_pub="e", requested_role="client", jti=f"jti-{client_jkt}")
    tag = pairing.pairing_tags(code.replace("-", ""), **request).client if code else "A" * 43
    return cp.ClientMintProofClaims(**request, client_jwk={}, iat=0, exp=1, pairing_proof=tag)


@pytest.mark.asyncio
async def test_guesses_sent_together_cannot_pass_the_limit(monkeypatch):
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)
    checked: list[str] = []
    real = pairing.pairing_tags
    monkeypatch.setattr(pairing, "pairing_tags", lambda code, **kw: (checked.append(kw["jti"]), real(code, **kw))[1])
    desk = pairing.PairingDesk()
    desk.open(DESK_HOST)

    answers = await asyncio.gather(*(desk.redeem(desk_proof(f"key-{n}"), client_label="x") for n in range(20)))

    assert answers == [None] * 20
    assert len(checked) == pairing.MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_two_devices_with_the_right_code_at_the_same_moment_admit_one(monkeypatch):
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)
    desk = pairing.PairingDesk()
    shown = desk.open(DESK_HOST)
    laptop, tablet = desk_proof("laptop", shown["code"]), desk_proof("tablet", shown["code"])

    first, second = await asyncio.gather(
        desk.redeem(laptop, client_label="Laptop"),
        desk.redeem(tablet, client_label="Tablet"),
    )

    assert first and second is None
    assert desk.status(shown["id"])["device"] == {"client_jkt": "laptop", "label": "Laptop"}
    assert await desk.redeem(tablet, client_label="Tablet") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("got_its_credential", "status"), [(True, "paired"), (False, "expired")])
async def test_the_device_that_used_a_code_has_a_few_retries_of_its_own(monkeypatch, got_its_credential, status):
    """답을 잃은 기기는 다시 낼 수 있지만, 한 코드로 호스트에 계산을 끝없이 시킬 수는 없다."""
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)
    desk = pairing.PairingDesk()
    shown = desk.open(DESK_HOST)
    laptop = desk_proof("laptop", shown["code"])
    for _ in range(pairing.MAX_ATTEMPTS - 1):  # 앞서 틀린 시도는 그 기기의 재시도를 깎지 않는다
        assert await desk.redeem(desk_proof("tablet"), client_label="Tablet") is None
    assert await desk.redeem(laptop, client_label="Laptop")
    if got_its_credential:
        desk.paired("laptop")

    retries = [await desk.redeem(laptop, client_label="Laptop") for _ in range(pairing.MAX_ATTEMPTS + 1)]

    assert all(retries[:-1]) and retries[-1] is None
    assert desk.status(shown["id"])["status"] == status


@pytest.fixture
def running_checks(monkeypatch):
    """한순간에 함께 돈 scrypt 계산의 가장 큰 수 - 하나가 128MB 를 쓴다."""
    real, lock, seen = pairing.Scrypt, threading.Lock(), {"now": 0, "peak": 0, "total": 0}
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)

    class Measured:
        def __init__(self, **kwargs):
            self._scrypt = real(**kwargs)

        def derive(self, key):
            with lock:
                seen["now"] += 1
                seen["total"] += 1
                seen["peak"] = max(seen["peak"], seen["now"])
            time.sleep(0.05)
            with lock:
                seen["now"] -= 1
            return self._scrypt.derive(key)

    monkeypatch.setattr(pairing, "Scrypt", Measured)
    return seen


def pause_check(monkeypatch, nth: int) -> tuple[threading.Event, threading.Event]:
    """`nth` 번째 계산에서 멈춘다 - 기기가 코드를 내면 첫째가 그 기기의 계산이고 둘째가 호스트의 확인이다."""
    real, calls = pairing.pairing_tags, []
    checking, finish = threading.Event(), threading.Event()

    def tags(code, **request):
        calls.append(code)
        if len(calls) == nth:
            checking.set()
            finish.wait(60)
        return real(code, **request)

    monkeypatch.setattr(pairing, "pairing_tags", tags)
    return checking, finish


async def ask(device: ConnectManager, host_id: str) -> str:
    """코드 없는 평범한 요청의 답. 호스트가 Relay 에서 떨어져 있으면 돌아올 때까지 다시 묻는다."""
    async with asyncio.timeout(30):
        while True:
            try:
                return (await device.connect_device(host_id))[1]["status"]
            except ConnectError as exc:
                if exc.code != "host_offline":
                    return exc.code
            await asyncio.sleep(0.05)


async def enter_and_hang_up(manager: ConnectManager, text: str) -> None:
    """코드를 보낸 브라우저가 답을 기다리지 않고 끊는다."""
    api = FastAPI()
    api.include_router(connect_api.router)
    api.state.connect_manager = manager
    from_browser = iter([{"type": "http.request", "body": json.dumps({"code": text}).encode()}])

    async def receive():
        return next(from_browser, {"type": "http.disconnect"})

    async def send(_message):
        pass

    await api(
        {
            "type": "http", "method": "POST", "path": "/connect/pairing-codes/redeem", "query_string": b"",
            "client": ("127.0.0.1", 50000), "headers": [(b"content-type", b"application/json")],
            "state": {"nabla_auth": {"kind": "session", "session": "here"}},
        },
        receive,
        send,
    )


@pytest.mark.asyncio
async def test_codes_entered_while_one_is_worked_out_are_refused_at_once(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        working, finish = pause_check(monkeypatch, 1)
        first = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        assert await asyncio.to_thread(working.wait, 30)

        async with asyncio.timeout(30):
            for _ in range(8):
                await refused(w.laptop.redeem_pairing_code(shown["link"]), "pairing_busy")

        finish.set()
        assert (await first)["status"] == "connected"


@pytest.mark.asyncio
async def test_browsers_that_hang_up_leave_no_codes_to_work_out(tmp_path, monkeypatch, running_checks):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        working, finish = pause_check(monkeypatch, 1)
        first = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        assert await asyncio.to_thread(working.wait, 30)

        dropped = [asyncio.create_task(enter_and_hang_up(w.laptop, shown["link"])) for _ in range(8)]
        await asyncio.wait(dropped, timeout=30)
        finish.set()
        await asyncio.gather(first, *dropped)

        assert running_checks["total"] == 2  # 먼저 온 코드의 새 기기 쪽과 호스트 쪽


@pytest.mark.asyncio
async def test_codes_entered_on_this_computer_do_not_hold_up_the_code_it_shows(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        await w.tablet.update_settings({"host_enabled": True})
        assert await w.tablet.host_runner.wait_connected(timeout=30.0)
        elsewhere = (await w.tablet.create_pairing_code())["link"]
        shown = await w.host.create_pairing_code()
        _, _, host_id = w.host.store.get_or_create_device_key()
        laptop = desk_proof("laptop", shown["code"], host_id)
        working, finish = pause_check(monkeypatch, 1)
        burst = [asyncio.create_task(w.host.redeem_pairing_code(elsewhere)) for _ in range(8)]
        assert await asyncio.to_thread(working.wait, 30)

        async with asyncio.timeout(30):
            assert await w.host.host_runner.pairing.redeem(laptop, client_label="Laptop")

        finish.set()
        await asyncio.gather(*burst, return_exceptions=True)


@pytest.mark.asyncio
async def test_requests_dropped_midway_do_not_pile_up_checks_on_the_host(running_checks):
    """Relay 가 요청을 보내고 끊기를 되풀이해도, 돌던 계산이 끝나야 다음 계산이 시작한다."""
    desk = pairing.PairingDesk()
    desk.open(DESK_HOST)
    proof = desk_proof("laptop")

    for started in range(1, pairing.MAX_ATTEMPTS):
        check = asyncio.create_task(desk.redeem(proof, client_label="Laptop"))
        async with asyncio.timeout(30):
            while running_checks["total"] < started:
                await asyncio.sleep(0.001)
        check.cancel()
    assert await desk.redeem(proof, client_label="Laptop") is None

    assert running_checks["peak"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["the new device hangs up", "the host loses the Relay"])
async def test_requests_cut_off_at_the_relay_leave_no_place_taken_on_the_host(tmp_path, monkeypatch, cut):
    """호스트가 한 번에 맡는 요청은 여덟이다. 끊긴 요청은 확인이 돌던 중이어도 자리를 바로 비우고, 아무도 승인하지 않는다."""
    monkeypatch.setattr(relay, "MINT_RATE_LIMIT_PER_MIN", 1000)
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)
    # 바쁜 PC 에서도 여덟 자리가 다 찰 때까지 먼저 온 요청이 답을 기다리게 한다
    monkeypatch.setattr(cp, "MINT_TIMEOUT_S", 60)
    monkeypatch.setattr(RelayBroker, "request_mint", partialmethod(RelayBroker.request_mint, timeout_s=60))
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        shown = await w.host.create_pairing_code()
        checking, finish = pause_check(monkeypatch, 2)

        async def ask_until(answer: str) -> None:
            async with asyncio.timeout(30):
                while await ask(w.tablet, host_id) != answer:
                    await asyncio.sleep(0.05)

        waiting = []
        for sent in range(8):
            waiting.append(asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"])))
            async with asyncio.timeout(30):
                while sum(b"client_mint_proof" in body for body in w.relay_bodies) <= sent:
                    await asyncio.sleep(0.01)
            assert await asyncio.to_thread(checking.wait, 30)
        await ask_until("invalid_host_response")  # 여덟 자리가 다 찼다

        if cut == "the new device hangs up":
            for request in waiting:
                request.cancel()
        else:
            await w.host.host_runner._ws.close()
        await asyncio.gather(*waiting, return_exceptions=True)

        await ask_until("approval_required")
        assert not finish.is_set()  # 첫 요청의 계산은 아직 돌고 있다
        finish.set()
        assert (await w.tablet.redeem_pairing_code(shown["link"]))["status"] == "connected"
        assert w.approved() == ["Tablet"]


# ── 코드가 맞은 뒤에 끊긴 요청 ────────────────────────────────────────────────


async def hold_answer(w: World, monkeypatch, stage: str, request) -> tuple[asyncio.Task, list[asyncio.Task]]:
    """`request` 를 보내고 그 답을 `stage` 에 붙잡는다. 보낸 요청과, 호스트가 그 요청을 다루는 작업을 돌려준다."""
    held = threading.Event()
    if stage == "Chat makes the credential":
        held = w.chat.asked
        held.clear()
        w.chat.ready.clear()
    elif stage == "the host sends the answer":
        tunnel = w.host.host_runner._ws
        send = tunnel.send

        async def stuck(message):
            if not held.is_set() and isinstance(message, str) and "mint_response" in message:
                held.set()
                await asyncio.Event().wait()
            await send(message)

        monkeypatch.setattr(tunnel, "send", stuck)
    else:
        take = RelayBroker.handle_host_json

        async def take_late(broker, conn, message):
            if not held.is_set() and message.get("type") == "mint_response":
                held.set()
                while message["req_id"] in broker._pending_mints:
                    await asyncio.sleep(0.01)
            await take(broker, conn, message)

        monkeypatch.setattr(RelayBroker, "handle_host_json", take_late)

    sent = asyncio.create_task(request)
    assert await asyncio.to_thread(held.wait, 30)
    return sent, list(w.host.host_runner._mint_tasks)


def relay_never_sends(monkeypatch, kind: str) -> None:
    """Relay 가 호스트에 `kind` 메시지를 보내지 않는다."""
    send = HostConnection.send_json

    async def without_it(conn, message):
        if message["type"] != kind:
            await send(conn, message)

    monkeypatch.setattr(HostConnection, "send_json", without_it)


async def finished(*tasks: asyncio.Task) -> None:
    async with asyncio.timeout(30):
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["the new device hangs up", "the host loses the Relay"])
@pytest.mark.parametrize("stage", ["Chat makes the credential", "the host sends the answer", "the answer is on its way"])
async def test_a_device_cut_off_before_it_has_its_credential_keeps_nothing(tmp_path, monkeypatch, stage, cut):
    """승인도 자격도 남지 않아 처음처럼 승인을 받아야 한다. 답을 잃은 그 기기가 같은 코드로 다시 시도할 수는 있다."""
    monkeypatch.setattr(relay, "MINT_RATE_LIMIT_PER_MIN", 1000)
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(w, monkeypatch, stage, w.laptop.redeem_pairing_code(shown["link"]))

        if cut == "the new device hangs up":
            request.cancel()
        else:
            w.host.host_runner._ws.transport.abort()
        await finished(*at_the_host)
        w.chat.ready.set()
        await finished(request)

        assert w.approved() == []
        async with asyncio.timeout(30):
            while not w.chat.issued or w.chat.credentials:
                await asyncio.sleep(0.01)
        assert w.host.get_pairing_code(shown["id"])["status"] == "waiting"
        assert await ask(w.laptop, host_id) == "approval_required"

        assert (await w.laptop.redeem_pairing_code(shown["link"]))["status"] == "connected"
        await until_paired(w, shown["id"])
        assert w.approved() == ["Travel Laptop"]
        assert [len(kept) for kept in w.chat.credentials.values()] == [1]


@pytest.mark.asyncio
async def test_a_retry_is_not_mixed_up_with_the_credential_that_came_too_late(tmp_path, monkeypatch):
    """Chat 이 끊긴 요청의 자격을 아직 만들고 있어도, 다시 시도한 기기에는 제 자격 하나만 남는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, at_the_host = await hold_answer(w, monkeypatch, "Chat makes the credential", redeem)
        request.cancel()
        await finished(*at_the_host)

        retry = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        async with asyncio.timeout(30):
            while not w.host.host_runner._mint_tasks:
                await asyncio.sleep(0.01)
        w.chat.ready.set()

        assert (await retry)["status"] == "connected"
        await until_paired(w, shown["id"])
        assert [len(kept) for kept in w.chat.credentials.values()] == [1]


@pytest.mark.asyncio
async def test_a_request_the_relay_gave_up_without_a_word_approves_no_one(tmp_path, monkeypatch):
    """재배포하지 않은 Relay 는 요청을 버려도 호스트에 알리지 않는다. 호스트는 Relay 가 기다리는 시간이 지나면 스스로 버린다."""
    relay_never_sends(monkeypatch, "mint_cancel")
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        monkeypatch.setattr(cp, "MINT_TIMEOUT_S", 5)
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, at_the_host = await hold_answer(w, monkeypatch, "Chat makes the credential", redeem)

        request.cancel()
        await finished(*at_the_host)
        w.chat.ready.set()

        assert w.approved() == []


@pytest.mark.asyncio
async def test_a_connected_device_stays_connected_when_only_the_confirmation_is_lost(tmp_path, monkeypatch):
    """답은 기기에 갔고 Relay 의 확인만 호스트에 오지 않는다. 승인도 자격도 연결도 그대로다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        relay_never_sends(monkeypatch, "heartbeat_ack")
        monkeypatch.setattr(cp, "MINT_TIMEOUT_S", 5)

        connected = await w.laptop.redeem_pairing_code(shown["link"])
        await finished(*w.host.host_runner._mint_tasks)

        assert w.approved() == ["Travel Laptop"]
        assert w.host.get_pairing_code(shown["id"])["status"] == "paired"
        assert [len(kept) for kept in w.chat.credentials.values()] == [1]
        async with httpx.AsyncClient(timeout=30) as browser:
            assert (await browser.get(f"{connected['proxy_origin']}/api/echo")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["the host loses the Relay", "the host app closes", "the host is switched off"])
async def test_a_device_that_used_its_credential_stays_approved_whatever_is_cut(tmp_path, monkeypatch, cut):
    """같은 네트워크로 바로 로그인한 기기는 호스트의 터널에 보이지 않는다. 자격을 썼는지는 Chat 이 안다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, at_the_host = await hold_answer(w, monkeypatch, "the answer is on its way", redeem)
        w.chat.used += sum(w.chat.credentials.values(), [])

        if cut == "the host loses the Relay":
            w.host.host_runner._ws.transport.abort()
        elif cut == "the host app closes":
            await w.host.stop()
        else:
            await w.host.update_settings({"host_enabled": False})
        await finished(*at_the_host, request)

        assert w.approved() == ["Travel Laptop"]
        assert [len(kept) for kept in w.chat.credentials.values()] == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["Chat makes the credential", "the host sends the answer", "the answer is on its way"])
async def test_a_device_approved_by_hand_stays_approved_when_its_code_request_is_cut(tmp_path, monkeypatch, stage):
    """6자로 한 승인은 코드 요청의 것이 아니다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(w, monkeypatch, stage, w.laptop.redeem_pairing_code(shown["link"]))

        w.host.approve_request(on_screen)
        request.cancel()
        await finished(*at_the_host)
        w.chat.ready.set()

        assert w.approved() == ["Travel Laptop"]
        assert w.host.list_clients()["revoking"] == []
        assert await ask(w.laptop, host_id) == "connected"


@pytest.mark.asyncio
async def test_a_device_approved_by_hand_while_chat_made_its_credential_stays_approved(tmp_path, monkeypatch):
    """승인이 먼저 왔고, 그 뒤에 만든 자격을 보내다가 끊겼다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]
        shown = await w.host.create_pairing_code()
        w.chat.ready.clear()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        answer = asyncio.create_task(hold_answer(w, monkeypatch, "the host sends the answer", redeem))
        assert await asyncio.to_thread(w.chat.asked.wait, 30)

        w.host.approve_request(on_screen)
        w.chat.ready.set()
        request, at_the_host = await answer
        request.cancel()
        await finished(*at_the_host)

        assert w.approved() == ["Travel Laptop"]
        assert await ask(w.laptop, host_id) == "connected"


@pytest.mark.asyncio
async def test_a_device_approved_by_hand_while_chat_takes_its_credential_back_stays_approved(tmp_path, monkeypatch):
    """끊긴 요청의 승인을 되돌리려던 참이었다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]
        shown = await w.host.create_pairing_code()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, at_the_host = await hold_answer(w, monkeypatch, "the host sends the answer", redeem)
        w.chat.asked.clear()
        w.chat.ready.clear()
        request.cancel()
        assert await asyncio.to_thread(w.chat.asked.wait, 30)

        w.host.approve_request(on_screen)
        w.chat.ready.set()
        await finished(*at_the_host)

        assert w.approved() == ["Travel Laptop"]
        assert await ask(w.laptop, host_id) == "connected"


def _session(session_id: str = "id-1", *, active: bool = True, device: str | None = "device-key") -> dict[str, Any]:
    return {"sessionId": session_id, "active": active, "deviceThumbprint": device}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "outcome", "used_by_device"),
    [
        (withdrawal("id-1", "withdrawn"), "withdrawn", False),
        (withdrawal("id-1", "already_revoked"), "already_revoked", False),
        (withdrawal("id-1", "not_found"), "not_found", False),
        (withdrawal("id-1", "consumed", _session()), "consumed", True),
        # 쓰였다는 것만으로는 이 기기가 들어온 것이 아니다: 그 자격이 연 바로 그 세션이 살아 있고 이 기기 키에 묶여야 한다
        (withdrawal("id-1", "consumed", _session("an-older-session")), "consumed", False),
        (withdrawal("id-1", "consumed", _session(active=False)), "consumed", False),
        (withdrawal("id-1", "consumed", _session(device="another-key")), "consumed", False),
        (withdrawal("id-1", "consumed", None), "consumed", False),
        # 상태를 말하지 않거나 서로 맞지 않는 답은 아무것도 단정하지 않는다
        ({"ok": True, "revoked": False, "kind": "credential", "revokedGrants": 0, "revokedSessions": 0}, "unknown", False),
        ({"ok": True, "kind": "credential"}, "unknown", False),
        ({**withdrawal("id-1", "already_revoked"), "revoked": True}, "unknown", False),
        ({**withdrawal("id-1", "withdrawn"), "credentialId": "id-2"}, "unknown", False),
        ({**withdrawal("id-1", "consumed", _session()), "state": "used"}, "unknown", False),
        (ConnectError(400, "invalid_request", "An older Chat"), "unsupported", False),
        (ConnectError(503, "engine_unavailable", "Chat is restarting"), "engine_error", False),
    ],
)
async def test_a_credential_counts_as_used_only_by_the_session_it_opened(monkeypatch, answer, outcome, used_by_device):
    asked = []

    def chat(_bridge, method, path, *, json_body, **_kwargs):
        asked.append((method, path, json_body))
        if isinstance(answer, ConnectError):
            raise answer
        return answer

    monkeypatch.setattr(LocalEngineBridge, "_sync_secret_request", chat)

    result = await LocalEngineBridge().try_withdraw_credential("id-1")

    assert (result.outcome, result.used_by("device-key")) == (outcome, used_by_device)
    assert result.settled is (outcome in ("withdrawn", "consumed", "already_revoked", "not_found"))
    assert asked == [("POST", "/api/nabla/connect-clients/revoke", {"credentialId": "id-1"})]


@pytest.mark.asyncio
async def test_closing_the_host_app_before_a_device_has_its_credential_keeps_nothing(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, _ = await hold_answer(w, monkeypatch, "the host sends the answer", redeem)

        await w.host.stop()
        await finished(request)

        assert w.approved() == []
        assert not [task for task in asyncio.all_tasks() if "revocation" in task.get_name()]  # 꺼진 앱이 새 일을 시작하지 않는다
        await w.host.start()
        assert w.chat.credentials == {}


@pytest.mark.asyncio
async def test_switching_the_host_off_before_a_device_has_its_credential_keeps_nothing(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, _ = await hold_answer(w, monkeypatch, "the host sends the answer", redeem)

        await w.host.update_settings({"host_enabled": False})
        await finished(request)

        assert w.approved() == []
        async with asyncio.timeout(30):
            while w.chat.credentials:
                await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_a_device_that_chat_could_not_let_in_is_not_approved(tmp_path, monkeypatch):
    """호스트의 창도 연결됐다고 말하지 않는다. Chat 이 돌아오면 같은 코드로 다시 시도할 수 있다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        w.chat.down = True
        with pytest.raises(ConnectError):
            await w.laptop.redeem_pairing_code(shown["link"])

        assert w.approved() == []
        assert w.host.get_pairing_code(shown["id"])["status"] == "waiting"

        w.chat.down = False
        assert (await w.laptop.redeem_pairing_code(shown["link"]))["status"] == "connected"


@pytest.mark.asyncio
async def test_a_device_that_has_its_credential_stays_approved(tmp_path, monkeypatch):
    """답을 받은 뒤에는 호스트가 Relay 를 잃어도, 그 기기의 다음 요청이 끊겨도 승인이 남는다."""
    monkeypatch.setattr(relay, "MINT_RATE_LIMIT_PER_MIN", 1000)
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        shown = await w.host.create_pairing_code()
        await w.laptop.redeem_pairing_code(shown["link"])
        await until_paired(w, shown["id"])

        w.host.host_runner._ws.transport.abort()
        assert await ask(w.laptop, host_id) == "connected"

        request, _ = await hold_answer(w, monkeypatch, "the host sends the answer", w.laptop.connect_device(host_id))
        request.cancel()
        assert await ask(w.laptop, host_id) == "connected"


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["Chat makes the credential", "the host sends the answer"])
async def test_late_or_unsent_answer_does_not_reenable_a_removed_client(tmp_path, monkeypatch, stage):
    async with connect_world(tmp_path, monkeypatch) as w:
        host = w.host.store.get_or_create_device_key()[2]
        laptop = w.laptop.store.get_or_create_device_key()[2]
        shown = await w.host.create_pairing_code()
        await w.laptop.redeem_pairing_code(shown["link"])
        jkt = (await until_paired(w, shown["id"]))["device"]["client_jkt"]
        # D924: delete_device 가 승인을 거두므로, 계정만 비워 둔 승인을 만들고 연결 중 지우기와 미전달 답을 각각 잰다.
        w.host.store.bind_approved_client(jkt, "")
        request, handling = await hold_answer(w, monkeypatch, stage, w.laptop.connect_device(host, manual_connect=True))
        if stage == "Chat makes the credential":
            removing = asyncio.create_task(w.host.delete_device(laptop))
            while not w.host.store.was_disconnected(laptop):
                await asyncio.sleep(0.01)
            w.chat.ready.set()
            await removing
            await finished(request, *handling)
            assert w.approved() == []
            assert w.host.store.get_approved_client(jkt) is None
            assert (await w.laptop.connect_device(host, manual_connect=True))[0] == 202
        else:
            request.cancel()
            await finished(request, *handling)
            assert w.approved() == ["Travel Laptop"]
            assert not w.host.store.get_approved_client(jkt)["owner_user_id"]
            assert (await w.laptop.connect_device(host, manual_connect=True))[0] == 200
            await finished(*list(w.host.host_runner._mint_tasks))
            assert w.host.store.get_approved_client(jkt)["owner_user_id"] == w.laptop.store.get_saved_device(host)["owner_user_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["remove", "offline", "disconnect", "logout", "other", "new", "delivery"])
async def test_approval_account_follows_changes_during_verification(tmp_path, monkeypatch, change):
    async with connect_world(tmp_path, monkeypatch) as w:
        host = w.host.store.get_or_create_device_key()[2]
        laptop = w.laptop.store.get_or_create_device_key()[2]
        jkt = w.laptop.store.get_or_create_dpop_key()[2]
        if change in ("new", "delivery"):
            await w.host.update_settings({"require_device_approval": False})
        else:
            shown = await w.host.create_pairing_code()
            await w.laptop.redeem_pairing_code(shown["link"])
            await until_paired(w, shown["id"])
            w.host.store.bind_approved_client(jkt, "")

        runner = w.host.host_runner
        verify = runner._verify_mint_assertion_with_jwks

        async def verify_while_changing(*args, **kwargs):
            if change == "logout":
                # 로그아웃해도 이미 보낸 답의 전달 확인이 돌아오는 순서를 만든다.
                async def keep_transport(*args):
                    pass

                with monkeypatch.context() as m:
                    m.setattr(runner, "stop", keep_transport)
                    m.setattr(w.host, "_leave_account", keep_transport)
                    await w.host.logout()
            elif change == "offline":
                async def offline(*args, **kwargs):
                    raise httpx.ConnectError("offline")

                with monkeypatch.context() as m:
                    m.setattr(httpx.AsyncClient, "delete", offline)
                    await refused(w.host.delete_device(laptop), "relay_unreachable")
            elif change in ("remove", "new"):
                await w.host.delete_device(laptop)
            else:
                await w.host.disconnect_device(laptop if change == "disconnect" else w.tablet.store.get_or_create_device_key()[2])
            return await verify(*args, **kwargs)

        if change == "delivery":
            heartbeat = runner._heartbeat

            async def deliver(message, **kwargs):
                if message.get("type") == "mint_response":
                    await w.host.disconnect_device(laptop)
                return await heartbeat(message, **kwargs)

            monkeypatch.setattr(runner, "_heartbeat", deliver)
        else:
            monkeypatch.setattr(runner, "_verify_mint_assertion_with_jwks", verify_while_changing)
        if change in ("remove", "offline"):
            # D924: 서명 확인 중 지우기가 일어나면(릴레이 오류여도) 승인이 거두어져 요청이 거절된다.
            await refused(w.laptop.connect_device(host, manual_connect=True), "approval_denied")
            await finished(*list(runner._mint_tasks))
            assert w.host.store.get_approved_client(jkt) is None
            return
        assert (await w.laptop.connect_device(host, manual_connect=True))[0] == 200
        await finished(*list(runner._mint_tasks))
        owner = w.laptop.store.get_saved_device(host)["owner_user_id"]
        assert owner
        assert w.host.store.get_approved_client(jkt)["owner_user_id"] == (owner if change == "other" else "")


@pytest.mark.asyncio
async def test_an_approved_device_can_be_revoked_at_once_while_its_answer_is_stuck(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        shown = await w.host.create_pairing_code()
        await w.laptop.redeem_pairing_code(shown["link"])
        device = (await until_paired(w, shown["id"]))["device"]
        request, _ = await hold_answer(w, monkeypatch, "the host sends the answer", w.laptop.connect_device(host_id))

        revoke = asyncio.create_task(w.host.revoke_client(device["client_jkt"]))
        async with asyncio.timeout(cp.MINT_TIMEOUT_S / 2):
            while w.approved():
                await asyncio.sleep(0.01)

        request.cancel()
        await finished(request, revoke)


@pytest.mark.asyncio
async def test_a_removed_device_cannot_return_with_a_code_that_never_let_it_in(tmp_path, monkeypatch):
    """코드를 쓴 요청이 끊긴 뒤 6자 승인으로 들어온 기기도, 호스트가 빼면 그 코드로 돌아올 수 없다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        shown = await w.host.create_pairing_code()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, at_the_host = await hold_answer(w, monkeypatch, "the host sends the answer", redeem)
        request.cancel()
        await finished(*at_the_host)

        assert await ask(w.laptop, host_id) == "approval_required"
        w.host.approve_request(w.host.list_approvals()["approvals"][0]["approval_id"])
        assert await ask(w.laptop, host_id) == "connected"
        await w.host.revoke_client((await until_paired(w, shown["id"]))["device"]["client_jkt"])

        await refused(w.laptop.redeem_pairing_code(shown["link"]), "pairing_code_rejected")
        assert w.approved() == []


@pytest.mark.asyncio
async def test_closing_the_screen_while_a_code_is_being_checked_refuses_it(monkeypatch):
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)
    desk = pairing.PairingDesk()
    shown = desk.open(DESK_HOST)
    proof = desk_proof("laptop", shown["code"])
    real = pairing.pairing_tags
    monkeypatch.setattr(pairing, "pairing_tags", lambda code, **kw: (desk.close(shown["id"]), real(code, **kw))[1])

    assert await desk.redeem(proof, client_label="Laptop") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["close", "replace", "sign_out", "host_off"])
async def test_a_code_dies_with_the_screen_that_showed_it(tmp_path, monkeypatch, end):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        if end == "close":
            w.host.cancel_pairing_code(shown["id"])
        elif end == "replace":
            await w.host.create_pairing_code()
        elif end == "sign_out":
            await w.host.logout()
            await w.host.login_shared_secret(shared_secret=SECRET, relay_url=w.relay_url)
            assert await w.host.host_runner.wait_connected(timeout=30.0)
        else:
            await w.host.update_settings({"host_enabled": False})
            await w.host.update_settings({"host_enabled": True})
            assert await w.host.host_runner.wait_connected(timeout=30.0)

        await refused(w.laptop.redeem_pairing_code(shown["link"]), "pairing_code_rejected")

        assert w.approved() == []
        with pytest.raises(ConnectError, match="no longer active"):
            w.host.get_pairing_code(shown["id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("entered", ["before", "after"])
async def test_switching_the_host_off_stops_codes_at_once(tmp_path, monkeypatch, entered):
    """끄는 요청이 나가는 연결의 정리를 기다리는 동안에도 코드는 기기를 승인하지 못한다 - 그때 확인 중이던 코드도."""
    async with connect_world(tmp_path, monkeypatch) as w:
        await w.tablet.update_settings({"host_enabled": True})
        assert await w.tablet.host_runner.wait_connected(timeout=30.0)
        await w.host.redeem_pairing_code((await w.tablet.create_pairing_code())["code"])
        (busy,) = w.host._proxies.values()
        shown = await w.host.create_pairing_code()
        checking, finish_check = pause_check(monkeypatch, 2)

        async with busy._route_lock:
            if entered == "before":
                attempt = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
                assert await asyncio.to_thread(checking.wait, 30)
            switching_off = asyncio.create_task(w.host.update_settings({"host_enabled": False, "prefer_direct": False}))
            async with asyncio.timeout(30):
                while w.host.store.get_settings()["host_enabled"]:
                    await asyncio.sleep(0.01)
            finish_check.set()
            if entered == "after":
                attempt = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
            await refused(attempt, "host_offline")
            assert not switching_off.done()
        await switching_off

        assert w.approved() == []


@pytest.mark.asyncio
async def test_a_code_checked_while_the_host_is_switched_off_approves_no_one(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        checking, finish_check = pause_check(monkeypatch, 2)
        attempt = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        assert await asyncio.to_thread(checking.wait, 30)

        w.host.store.update_settings({"host_enabled": False})
        finish_check.set()

        await refused(attempt, "pairing_code_rejected")
        assert w.approved() == []


@pytest.mark.asyncio
async def test_a_credential_made_while_the_host_is_switched_off_approves_no_one(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        redeem = w.laptop.redeem_pairing_code(shown["link"])
        request, _ = await hold_answer(w, monkeypatch, "Chat makes the credential", redeem)

        w.host.store.update_settings({"host_enabled": False})
        w.chat.ready.set()

        with pytest.raises(ConnectError):
            await request
        assert w.approved() == []
        assert w.chat.credentials == {}


@pytest.mark.asyncio
async def test_closing_an_old_dialog_keeps_the_newer_code(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        old, new = await w.host.create_pairing_code(), await w.host.create_pairing_code()
        w.host.cancel_pairing_code(old["id"])

        assert (await w.laptop.redeem_pairing_code(new["code"]))["status"] == "connected"


@pytest.mark.asyncio
async def test_a_code_is_made_only_while_this_computer_can_be_reached(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        await w.host.update_settings({"host_enabled": False})
        await refused(w.host.create_pairing_code(), "host_disabled")

        await w.host.update_settings({"host_enabled": True})
        await w.host.logout()
        await refused(w.host.create_pairing_code(), "not_signed_in")


@pytest.mark.asyncio
async def test_no_code_is_made_when_the_host_goes_off_while_the_sign_in_is_checked(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        real = w.host._require_access_token

        async def switched_off_meanwhile(*args):
            signed_in = await real(*args)
            await w.host.update_settings({"host_enabled": False})
            return signed_in

        monkeypatch.setattr(w.host, "_require_access_token", switched_off_meanwhile)

        await refused(w.host.create_pairing_code(), "host_disabled")


@pytest.mark.asyncio
async def test_a_new_code_reaches_for_the_relay_at_once(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        runner = w.host.host_runner
        runner._backoff_initial_s = 60.0
        await runner._ws.close()
        async with asyncio.timeout(30):
            while runner.connected:
                await asyncio.sleep(0.01)

        assert (await w.host.create_pairing_code())["reachable"] is False

        assert await runner.wait_connected(timeout=30.0)


# ── 설정이 겹칠 때 ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_older_settings_change_does_not_undo_a_newer_one_on_open_connections(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        await w.laptop.redeem_pairing_code((await w.host.create_pairing_code())["code"])
        await w.laptop.update_settings({"host_enabled": True})
        (connection,) = w.laptop._proxies.values()
        restarting, go_on, real = asyncio.Event(), asyncio.Event(), w.laptop.host_runner.restart

        async def slow_restart():
            restarting.set()
            await go_on.wait()
            await real()

        monkeypatch.setattr(w.laptop.host_runner, "restart", slow_restart)
        older = asyncio.create_task(w.laptop.update_settings({"device_name": "Renamed", "prefer_direct": False}))
        await restarting.wait()
        await w.laptop.update_settings({"prefer_direct": True})
        go_on.set()
        await older

        assert connection.prefer_direct is True


# ── 상대를 속이는 쪽 ──────────────────────────────────────────────────────────


def test_a_proof_belongs_to_one_request_of_one_device():
    """맞는 꼬리표를 훔쳐도 다른 기기 키 · 다른 호스트 · 다른 요청에서는 맞지 않는다."""
    request = dict(host_device_id="dev_h", client_jkt="key", client_enc_pub="enc", requested_role="client", jti="jti")
    tags = pairing.pairing_tags("K7M4QP2X", **request)

    assert pairing.pairing_tags("K7M4QP2X", **request) == tags
    assert tags.client != tags.host
    for field in request:
        assert pairing.pairing_tags("K7M4QP2X", **{**request, field: "other"}).client != tags.client


@pytest.mark.asyncio
async def test_a_computer_that_does_not_know_the_code_is_not_saved(tmp_path, monkeypatch):
    """Relay 가 다른 호스트를 끼워 넣어 아무 꼬리표나 답하게 해도, 새 기기는 그 컴퓨터에 연결하지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()

        async def answers_anything(*_args, **_kwargs):
            return "B" * 43

        monkeypatch.setattr(w.host.host_runner.pairing, "redeem", answers_anything)

        await refused(w.laptop.redeem_pairing_code(shown["code"]), "pairing_host_not_verified")
        assert w.laptop.store.list_saved_devices() == []


@pytest.mark.asyncio
async def test_an_older_host_is_not_taken_for_the_one_that_shows_the_code(tmp_path, monkeypatch):
    """꼬리표를 모르는 옛 호스트는 승인을 청한다 - 새 기기는 그것을 코드가 맞은 것으로 여기지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        real = cp.verify_client_mint_proof

        def without_claim(token, **kwargs):
            claims = real(token, **kwargs)
            return cp.ClientMintProofClaims(**{**claims.__dict__, "pairing_proof": ""})

        monkeypatch.setattr(cp, "verify_client_mint_proof", without_claim)

        await refused(w.laptop.redeem_pairing_code(shown["code"]), "pairing_code_rejected")
        assert w.approved() == []


def test_a_malformed_proof_is_refused_before_the_host_acts():
    priv, jwk, jkt = _client_key()
    _, enc_pub = cp.generate_x25519_keypair()
    token = cp.sign_client_mint_proof(
        priv, host_device_id="dev_h", client_enc_pub=cp.x25519_public_key_to_b64(enc_pub), pairing_proof="too-short",
    )
    with pytest.raises(cp.ClientMintProofError):
        cp.verify_client_mint_proof(token, expected_host_device_id="dev_h", expected_client_jwk=jwk, expected_client_jkt=jkt)


def _client_key():
    from cryptography.hazmat.primitives.asymmetric import ec

    priv = ec.generate_private_key(ec.SECP256R1())
    jwk = cp.dpop_public_jwk(priv)
    return priv, jwk, cp.compute_dpop_jkt(jwk)


# ── 새 기기에 넣는 글 ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_entering_the_code_on_the_computer_that_shows_it_says_so(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        for text in (shown["code"], shown["link"]):
            err = await refused(w.host.redeem_pairing_code(text), "cannot_connect_self")
            assert "other device" in err.message
        w.host.cancel_pairing_code(shown["id"])
        err = await refused(w.host.redeem_pairing_code(shown["link"]), "cannot_connect_self")
        assert "other device" in err.message


@pytest.mark.asyncio
async def test_a_code_from_another_account_finds_no_computer(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()

        async def no_computers(*_args):
            return []  # Relay 는 그 계정의 컴퓨터만 답한다

        monkeypatch.setattr(w.laptop, "_fetch_relay_devices", no_computers)

        for text in (shown["code"], shown["link"]):
            err = await refused(w.laptop.redeem_pairing_code(text), "pairing_code_not_found")
            assert "same account" in err.message
        assert w.approved() == []


@pytest.mark.asyncio
async def test_an_offline_computer_and_too_many_tries_are_told_in_words(tmp_path, monkeypatch):
    """링크를 늦게 눌렀거나 코드를 거듭 틀린 사람에게 Relay 의 오류 낱말을 그대로 보이지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        monkeypatch.setattr("backend.connect_relay.app.MINT_RATE_LIMIT_PER_MIN", 0)
        err = await refused(w.laptop.redeem_pairing_code(shown["code"]), "rate_limited")
        assert "Wait a minute" in err.message

        monkeypatch.setattr("backend.connect_relay.app.MINT_RATE_LIMIT_PER_MIN", 10)
        await w.host.update_settings({"host_enabled": False})
        err = await refused(w.laptop.redeem_pairing_code(shown["link"]), "host_offline")
        assert "is offline" in err.message


@pytest.mark.asyncio
async def test_signing_in_on_a_shared_secret_relay_says_where_to_enter_the_secret(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        err = await refused(w.laptop.start_auth(), "oauth_not_enabled")
        assert "Self-hosted relay" in err.message


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("K7M4-QP2X", "K7M4QP2X"),
        (" k7m4 qp2x ", "K7M4QP2X"),
        ("O1IL-0000", "01110000"),  # 닮은 글자
        ("nabla-pair://relay/v1/dev_" + "a" * 26 + "/K7M4QP2X", "K7M4QP2X"),
        ("K7M4-QP2", None),
        ("K7M4-QP2U", None),  # U 는 코드에 없다
        ("https://example.com/K7M4QP2X", None),
        ("nabla-pair://relay/v1/dev_short/K7M4QP2X", None),
        ("nabla-pair://relay/v1/dev_" + "a" * 26 + "/K7M4QP2X?relay=https://evil.example", None),
        ("nabla-pair://v1/eyJlIjpbXX0", None),  # 기존 Direct 코드는 자기 입구로 간다
    ],
)
def test_what_a_person_can_type_or_paste(text, code):
    entered = pairing.parse_pairing_input(text)
    assert (entered.code if entered else None) == code


# ── 기존 길 ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_devices_without_a_code_still_need_the_comparison_and_approval(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        await w.host.create_pairing_code()
        _, _, host_id = w.host.store.get_or_create_device_key()

        status, pending = await w.laptop.connect_device(host_id)

        assert status == 202
        approval = w.host.list_approvals()["approvals"][0]
        assert approval["verification_code"] == pending["verification_code"]
        w.host.approve_request(approval["approval_id"])
        status, connected = await w.laptop.connect_device(host_id)
        assert (status, connected["status"]) == (200, "connected")


def test_pairing_codes_are_open_to_this_computers_owner_only(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import route_capabilities as caps
    from backend.main import create_app

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    client = TestClient(create_app(), base_url="http://127.0.0.1:47218")
    for method, path in (
        ("POST", "/api/connect/pairing-codes"),
        ("POST", "/api/connect/pairing-codes/redeem"),
        ("GET", "/api/connect/pairing-codes/{code_id}"),
        ("DELETE", "/api/connect/pairing-codes/{code_id}"),
    ):
        assert caps.ROUTE_CAPABILITIES[(method, path)] == caps.HOST
        assert client.request(method, path.replace("{code_id}", "pair_1"), content=json.dumps({})).status_code == 401


# ── 시계 역행 · 최소 권한 · 하드 스톱(#1004) · 하트비트(#990) 회귀 ─────────────


@pytest.mark.asyncio
async def test_an_expired_code_stays_expired_when_the_system_clock_moves_backwards(tmp_path, monkeypatch):
    """만료된 코드는 시스템 시계를 뒤로 돌려도 다시 유효해지거나 waiting 으로 돌아가지 않는다."""
    monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)
    wall = [1_000.0]
    mono = [50.0]
    desk = pairing.PairingDesk(clock=lambda: wall[0], monotonic=lambda: mono[0])
    shown = desk.open(DESK_HOST)
    assert desk.status(shown["id"])["status"] == "waiting"

    # 300초에 만료된 뒤 시계를 1초 뒤로(299초), 다시 생성 시각 이전으로 되돌려도 만료 상태가 고정된다
    wall[0] = 1_000.0 + pairing.CODE_TTL_S
    mono[0] = 51.0
    assert desk.status(shown["id"])["status"] == "expired"
    for rewound in (1_000.0 + pairing.CODE_TTL_S - 1.0, 900.0):
        wall[0] = rewound
        assert desk.status(shown["id"])["status"] == "expired"
        assert await desk.redeem(desk_proof("laptop", shown["code"]), client_label="Laptop") is None

    # 상태 조회 없이 벽시계가 뒤로 튀어도 단조 시계가 300초 흐르면 redeem 과 status 모두 만료로 거절한다
    wall[0] = 2_000.0
    mono[0] = 100.0
    second = desk.open(DESK_HOST)
    wall[0] = 1_500.0
    mono[0] = 100.0 + pairing.CODE_TTL_S
    assert await desk.redeem(desk_proof("laptop", second["code"]), client_label="Laptop") is None
    assert desk.status(second["id"])["status"] == "expired"

    # 실제 호스트 매니저에서도 만료 뒤 시계가 되돌아가도 코드가 되살아나지 않는다
    async with connect_world(tmp_path, monkeypatch) as w:
        live_code = await w.host.create_pairing_code()
        w.expire_code()
        assert w.host.get_pairing_code(live_code["id"])["status"] == "expired"
        w.host.host_runner.pairing._clock = time.time
        assert w.host.get_pairing_code(live_code["id"])["status"] == "expired"
        await refused(w.laptop.redeem_pairing_code(live_code["code"]), "pairing_code_rejected")


@pytest.mark.asyncio
async def test_code_pairing_grants_only_minimum_client_scope_and_no_delegated_permissions(tmp_path, monkeypatch):
    """코드 페어링은 기존 6자 승인과 같은 최소 client 범위만 내주며 peer 나 #1004 위임 권한을 열지 않는다."""
    from backend import engine_delegation as ed, engine_forward, engine_grants

    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()

        # 1) 기존 6자 승인으로 연결한 태블릿
        status_code, _ = await w.tablet.connect_device(host_id)
        assert status_code == 202
        approval_id = w.host.list_approvals()["approvals"][0]["approval_id"]
        w.host.approve_request(approval_id)
        status_code, approved_conn = await w.tablet.connect_device(host_id)
        assert status_code == 200 and approved_conn["status"] == "connected"

        # 2) 코드 페어링으로 연결한 노트북
        shown = await w.host.create_pairing_code()
        code_conn = await w.laptop.redeem_pairing_code(shown["code"])
        assert code_conn["status"] == "connected"

        # 두 기기 모두 엔진에 정확히 client 역할로만 일회용 자격을 발급받았고 peer_linked 나 위임 grant 가 없다
        assert w.chat.roles == ["client", "client"]
        assert (await w.laptop.list_peer_links())["links"] == []
        laptop_views = [d for d in (await w.laptop.list_devices())["devices"] if d["device_id"] == host_id]
        assert len(laptop_views) == 1 and laptop_views[0]["peer_linked"] is False
        assert list(w.host.store.connect_dir.rglob("grant-*.json")) == []
        grants_root = w.host.store.connect_dir / "engine-grants"
        assert not grants_root.exists() or list(grants_root.iterdir()) == []

        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        from backend import atomic_io

        delegate_priv = Ed25519PrivateKey.generate()
        delegate_pub_b64 = cp.ed25519_public_key_to_b64(delegate_priv.public_key())
        link_id = ed.digest(code_conn["credential"].encode())
        issuer = ed.issuer(host_id)
        owner = "self_host_owner"
        read_op = sorted(ed.READ)[0]
        with pytest.raises(FileNotFoundError):
            engine_grants.active(grants_root, link_id, owner)

        class _StubMcpStream:
            status_code = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return False

            async def aiter_bytes(self, chunk_size: int = 1024):
                _ = chunk_size
                yield ed.encode({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": read_op}]}})

        class _StubMcpClient:
            def stream(self, *_args: Any, **_kwargs: Any) -> _StubMcpStream:
                return _StubMcpStream()

        async def send_delegated(root, *, nonce: str) -> list[dict[str, Any]]:
            raw_body = ed.encode(
                {
                    "link": link_id,
                    "audience": f"{issuer}/mcp",
                    "issued": time.time(),
                    "nonce": nonce,
                    "operations": [read_op],
                    "name": None,
                    "args": {},
                }
            )
            sig = cp.b64url_encode(delegate_priv.sign(raw_body))
            replies: list[dict[str, Any]] = []

            async def record_reply(**kw: Any) -> None:
                replies.append(kw)

            await engine_forward.forward(
                root,
                issuer,
                owner,
                {"authorization": f"{ed.PREFIX}{sig}"},
                raw_body,
                _StubMcpClient(),
                "http://127.0.0.1:1/mcp",
                None,
                record_reply,
            )
            return replies

        # 양성 대조군: 똑같은 서명 요청과 경로 형식이 실제 grant 파일이 있을 때는 engine_grants.active 를 통과해 200 을 낸다
        control_root = tmp_path / "control-grants"
        control_root.mkdir(parents=True, exist_ok=True)
        atomic_io.write_json(
            engine_grants._path(control_root, link_id),
            {
                "owner": engine_grants.owner_id(owner),
                "device": host_id,
                "public": delegate_pub_b64,
                "operations": [read_op],
                "expires": time.time() + 300,
                "accountClaim": "a" * 64,
                "thread": "thr_control",
                "seen": {},
                "writes": [],
            },
            mode=0o600,
        )
        control_replies = await send_delegated(control_root, nonce="a" * 32)
        assert control_replies[-1] == {"status": 200}

        # 실제 호스트의 engine-grants 경로에는 코드 페어링 뒤 어떤 grant 도 없으므로 똑같은 서명 요청이 403 으로 거절된다
        assert await send_delegated(grants_root, nonce="b" * 32) == [{"status": 403}]

        # 3) 클라이언트 · 호스트 양쪽 모두 페어링 코드로 peer 역할을 청하는 요청을 거절한다
        peer_offer = await w.host.create_pairing_code()
        await refused(
            w.tablet.connect_device(host_id, requested_role="peer", pairing_code=peer_offer["code"]),
            "invalid_role",
        )

        priv, jwk, jkt = _client_key()
        _, enc_pub = cp.generate_x25519_keypair()
        enc_pub_b64 = cp.x25519_public_key_to_b64(enc_pub)
        jti = "jti-forged-peer"
        tag = pairing.pairing_tags(
            peer_offer["code"].replace("-", ""),
            host_device_id=host_id,
            client_jkt=jkt,
            client_enc_pub=enc_pub_b64,
            requested_role="peer",
            jti=jti,
        ).client
        proof = cp.sign_client_mint_proof(
            priv,
            host_device_id=host_id,
            client_enc_pub=enc_pub_b64,
            requested_role="peer",
            jti=jti,
            pairing_proof=tag,
        )
        verified_claims = cp.verify_client_mint_proof(
            proof,
            expected_host_device_id=host_id,
            expected_client_jwk=jwk,
            expected_client_jkt=jkt,
        )
        assert await w.host.host_runner.pairing.redeem(verified_claims, client_label="Forged Peer") is None
        assert w.host.store.is_client_approved(jkt) is False


def test_protected_hard_stops_team_naming_and_delegation_wiring():
    """#1004 보호 경로 넷과 connect_pairing.py 가 모두 보호 목록에 있고 새 페어링 파일에 옛 squad 용어가 없다."""
    from _paths import REPO_ROOT
    from backend import guardrails, hard_stops

    protected_auth = set(hard_stops.PROTECTED_PATHS["auth"])
    required = {
        "backend/connect_pairing.py",
        "backend/engine_delegation.py",
        "backend/engine_forward.py",
        "backend/engine_grants.py",
        "backend/mcp/engine_gateway.py",
    }
    assert required <= protected_auth
    for path in sorted(required):
        change = hard_stops.Change(status="M", path=path, old_path=None, old_mode="100644", new_mode="100644")
        verdict = hard_stops.assess_changes([change], policy=guardrails.DEFAULT)
        assert verdict["status"] == "approval_required"
        assert [(r["code"], r["area"], r["path"]) for r in verdict["reasons"]] == [("protected_path", "auth", path)]

    for rel in (
        "backend/connect_pairing.py",
        "frontend/src/components/settings/ConnectPairing.jsx",
        "frontend/src/components/settings/connectErrors.js",
        "desktop/src/pair-link.js",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "squad" not in text.lower(), f"unexpected legacy wording in {rel}"


@pytest.mark.asyncio
async def test_heartbeat_ack_refreshes_presence_and_confirms_delivery_without_blocking_on_slow_revocation(
    tmp_path, monkeypatch
):
    """#990 heartbeat_ack 존재 판정과 #840 전달 확인이 공존하며 느린 철회가 하트비트를 막지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        runner = w.host.host_runner
        assert runner.connected is True
        assert runner.relay_presence()[0] is True

        shown = await w.host.create_pairing_code()
        assert shown["reachable"] is True

        # 소켓이 열려 있어도 heartbeat_ack 가 오래되면(#990) relay_presence 와 페어링 화면 reachable 모두 거짓이 된다
        runner._last_relay_ack = (time.monotonic() - 120.0, int(time.time()) - 120)
        assert runner.connected is True
        assert runner.relay_presence()[0] is None
        assert w.host.get_pairing_code(shown["id"])["reachable"] is False
        assert (await w.host.get_status())["this_device"]["reason_code"] == "relay_status_stale"

        # 엔진 철회가 느리게 멈춰 있어도 _heartbeat 는 철회를 기다리지 않고 ack 로 존재와 전달 확인을 즉시 갱신한다
        release_revoke = asyncio.Event()
        revoke_started = asyncio.Event()

        async def slow_revoke(_thumbprint: str) -> bool:
            revoke_started.set()
            await release_revoke.wait()
            return True

        monkeypatch.setattr(w.host.engine, "_revoke_client_fn", slow_revoke)
        _, slow_jwk, slow_jkt = _client_key()
        w.host.store.approve_client(
            client_jkt=slow_jkt, client_jwk=slow_jwk, client_device_id="dev_slow", client_label="Slow Device"
        )
        revoking_task = asyncio.create_task(w.host.revoke_client(slow_jkt))
        await revoke_started.wait()

        try:
            answered = await runner._heartbeat()
            assert answered is not None
            await asyncio.wait_for(answered.wait(), timeout=5.0)
            assert runner.relay_presence()[0] is True
            assert w.host.get_pairing_code(shown["id"])["reachable"] is True
        finally:
            release_revoke.set()
            await revoking_task


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["cancel", "replace", "expire"])
async def test_cancelling_replacing_or_expiring_a_code_during_mint_does_not_approve_or_leave_unused_credentials(
    tmp_path, monkeypatch, ending
):
    """코드 검증 뒤 Chat 이 자격을 발급하는 사이 호스트가 코드를 닫거나 새로 띄우거나 만료되면 기기는 승인되지 않고 미사용 자격도 즉시 거둬진다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.laptop.redeem_pairing_code(shown["link"])
        )
        assert w.approved() == []

        if ending == "cancel":
            w.host.cancel_pairing_code(shown["id"])
        elif ending == "replace":
            replacement = await w.host.create_pairing_code()
            assert replacement["id"] != shown["id"]
        else:
            w.expire_code()

        w.chat.ready.set()
        await refused(request, "pairing_code_rejected")
        await finished(*at_the_host, *w.host.host_runner._mint_cleanup_tasks)

        assert w.approved() == []
        assert w.host.list_clients()["revoking"] == []
        assert w.chat.credentials == {}


@pytest.mark.asyncio
async def test_disconnecting_during_short_code_lookup_stops_late_reconnect_and_auto_connect(tmp_path, monkeypatch):
    """짧은 코드로 호스트를 찾는 첫 비동기 조회 중에 Disconnect 를 누르면 늦은 조회 응답이 연결과 auto_connect 를 되살리지 못한다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        first = await w.host.create_pairing_code()
        assert (await w.laptop.redeem_pairing_code(first["code"]))["status"] == "connected"
        assert host_id in w.laptop._proxies
        assert w.laptop.store.get_saved_device(host_id)["auto_connect"] is True

        second = await w.host.create_pairing_code()
        real_fetch = w.laptop._fetch_relay_devices
        lookup_started = asyncio.Event()
        release_lookup = asyncio.Event()
        calls = 0

        async def held_first_lookup(relay_url: str, token: str):
            nonlocal calls
            calls += 1
            devices = await real_fetch(relay_url, token)
            if calls == 1:
                lookup_started.set()
                await release_lookup.wait()
            return devices

        monkeypatch.setattr(w.laptop, "_fetch_relay_devices", held_first_lookup)
        exchange = asyncio.create_task(w.laptop.redeem_pairing_code(second["code"]))
        await asyncio.wait_for(lookup_started.wait(), timeout=10.0)

        await w.laptop.disconnect_device(host_id)
        assert host_id not in w.laptop._proxies
        assert w.laptop.store.get_saved_device(host_id)["auto_connect"] is False

        release_lookup.set()
        await refused(exchange, "device_disconnected")
        assert host_id not in w.laptop._proxies
        assert w.laptop.store.get_saved_device(host_id)["auto_connect"] is False


@pytest.mark.asyncio
async def test_cancelling_a_request_from_an_already_approved_device_withdraws_the_unused_credential_without_revoking_the_device(
    tmp_path, monkeypatch
):
    """이미 승인된 기기의 요청이 자격 발급 중 취소되면 기존 승인과 사용된 자격은 남기고 미사용 자격만 credentialId 로 거둔다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown = await w.host.create_pairing_code()
        assert (await w.laptop.redeem_pairing_code(shown["code"]))["status"] == "connected"
        assert w.chat.credentials[laptop_jkt] == ["cred-1"]
        w.chat.used.append("cred-1")

        request, at_the_host = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.laptop.connect_device(host_id)
        )
        request.cancel()
        await finished(*at_the_host)

        w.chat.ready.set()
        async with asyncio.timeout(30):
            while w.chat.issued < 2 or w.host.host_runner._mint_cleanup_tasks:
                await finished(*w.host.host_runner._mint_cleanup_tasks)
                await asyncio.sleep(0.01)

        assert w.approved() == ["Travel Laptop"]
        assert w.host.list_clients()["revoking"] == []
        assert w.host.host_runner.has_orphan_engine_client_ids() is False
        assert w.chat.credentials[laptop_jkt] == ["cred-1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["cancel", "replace", "expire"])
async def test_cancelling_replacing_or_expiring_a_code_while_answer_delivery_is_delayed_revokes_provisional_approval_and_credential(
    tmp_path, monkeypatch, ending
):
    """자격 발급이 끝난 뒤 호스트가 답을 보내는 구간이 지연될 때 코드를 닫거나 바꾸거나 만료시키면 임시 승인과 미사용 자격이 모두 거둬진다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        shown = await w.host.create_pairing_code()
        tunnel = w.host.host_runner._ws
        real_send = tunnel.send
        send_held = asyncio.Event()
        release_send = asyncio.Event()

        async def delayed_mint_send(message):
            if not send_held.is_set() and isinstance(message, str) and "mint_response" in message:
                send_held.set()
                await release_send.wait()
            await real_send(message)

        monkeypatch.setattr(tunnel, "send", delayed_mint_send)
        request = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        await asyncio.wait_for(send_held.wait(), timeout=15.0)
        assert w.chat.issued == 1
        assert w.host.get_pairing_code(shown["id"])["status"] == "waiting"

        if ending == "cancel":
            w.host.cancel_pairing_code(shown["id"])
        elif ending == "replace":
            replacement = await w.host.create_pairing_code()
            assert replacement["id"] != shown["id"]
        else:
            w.expire_code()
            await asyncio.sleep(0.05)

        release_send.set()
        await refused(request, "pairing_code_rejected")
        await finished(*w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)

        assert w.approved() == []
        assert w.host.list_clients()["revoking"] == []
        assert w.chat.credentials == {}


@pytest.mark.asyncio
async def test_cancelling_a_code_during_delivery_preserves_already_used_credentials_and_human_approvals(
    tmp_path, monkeypatch
):
    """답 전달이 확정되기 전에 코드를 닫아도 이미 자격을 쓴 기기와 사람이 직접 승인한 기기는 그대로 유지된다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()

        # 1) 이미 자격을 소비한 기기: 답이 가는 중 코드를 닫아도 승인과 자격이 남는다
        first = await w.host.create_pairing_code()
        req1, at_host1 = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(first["link"])
        )
        w.chat.used.extend(w.chat.credentials[laptop_jkt])
        w.host.cancel_pairing_code(first["id"])
        await finished(*at_host1, req1)
        assert w.approved() == ["Travel Laptop"]
        assert w.chat.credentials[laptop_jkt] == ["cred-1"]

        # 2) 사람이 6자 요청을 직접 승인한 기기(Tablet): 답 전송 지연 중 코드를 닫아도 사람의 승인은 그대로 남는다
        status_code, _ = await w.tablet.connect_device(host_id)
        assert status_code == 202
        approval_id = w.host.list_approvals()["approvals"][0]["approval_id"]
        second = await w.host.create_pairing_code()
        tunnel = w.host.host_runner._ws
        real_send = tunnel.send
        send_held = asyncio.Event()
        release_send = asyncio.Event()

        async def delayed_tablet_send(message):
            if not send_held.is_set() and isinstance(message, str) and "mint_response" in message:
                send_held.set()
                await release_send.wait()
            await real_send(message)

        monkeypatch.setattr(tunnel, "send", delayed_tablet_send)
        req2 = asyncio.create_task(w.tablet.redeem_pairing_code(second["link"]))
        await asyncio.wait_for(send_held.wait(), timeout=15.0)
        w.host.approve_request(approval_id)
        w.host.cancel_pairing_code(second["id"])
        release_send.set()
        assert (await req2)["status"] == "connected"
        assert set(w.approved()) == {"Travel Laptop", "Tablet"}


@pytest.mark.asyncio
async def test_browser_aborting_redeem_http_request_during_lookup_cancels_server_connect_for_new_and_disconnected_devices(
    tmp_path, monkeypatch
):
    """브라우저가 짧은 코드 조회 중 HTTP 요청을 끊으면 서버 쪽 연결도 취소되어 새 기기 승인과 기존 끊긴 기기의 프록시·auto_connect 복원이 일어나지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()

        # laptop 은 한 번 연결한 뒤 Disconnect 해서 프록시도 없고 auto_connect=False 인 상태로 둔다
        first = await w.host.create_pairing_code()
        assert (await w.laptop.redeem_pairing_code(first["code"]))["status"] == "connected"
        await w.laptop.disconnect_device(host_id)
        assert host_id not in w.laptop._proxies
        assert w.laptop.store.get_saved_device(host_id)["auto_connect"] is False

        async def abort_during_lookup(client_mgr: ConnectManager, code_text: str) -> None:
            api_port = _free_port()
            api_app = FastAPI()
            api_app.state.connect_manager = client_mgr

            @api_app.middleware("http")
            async def _session_auth(req, call_next):
                req.state.nabla_auth = {"kind": "session", "session": "here"}
                return await call_next(req)

            api_app.include_router(connect_api.router, prefix="/api")

            real_fetch = client_mgr._fetch_relay_devices
            lookup_started = asyncio.Event()
            release_lookup = asyncio.Event()
            calls = 0

            async def held_lookup(relay_url: str, token: str):
                nonlocal calls
                calls += 1
                devices = await real_fetch(relay_url, token)
                if calls == 1:
                    lookup_started.set()
                    await release_lookup.wait()
                return devices

            monkeypatch.setattr(client_mgr, "_fetch_relay_devices", held_lookup)
            with _LiveUvicorn(api_app, api_port):
                async with httpx.AsyncClient(timeout=30.0) as browser:
                    req_task = asyncio.create_task(
                        browser.post(
                            f"http://127.0.0.1:{api_port}/api/connect/pairing-codes/redeem",
                            json={"code": code_text},
                        )
                    )
                    await asyncio.wait_for(lookup_started.wait(), timeout=10.0)
                    req_task.cancel()
                    await asyncio.gather(req_task, return_exceptions=True)
                await asyncio.sleep(0.05)
                release_lookup.set()
                await asyncio.sleep(0.25)

        # 1) 새 기기(Tablet): 브라우저가 끊으면 호스트에서 승인되지 않는다
        tablet_code = await w.host.create_pairing_code()
        await abort_during_lookup(w.tablet, tablet_code["code"])
        assert w.approved() == ["Travel Laptop"]
        assert w.tablet.store.list_saved_devices() == []

        # 2) 이전에 Disconnect 한 기기(Travel Laptop): 브라우저가 끊으면 프록시와 auto_connect=True 가 복원되지 않는다
        laptop_code = await w.host.create_pairing_code()
        await abort_during_lookup(w.laptop, laptop_code["code"])
        assert host_id not in w.laptop._proxies
        assert w.laptop.store.get_saved_device(host_id)["auto_connect"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["the host sends the answer", "the answer is on its way"])
async def test_cancelling_an_already_approved_device_request_during_answer_send_or_relay_delivery_withdraws_only_unused_credential(
    tmp_path, monkeypatch, stage
):
    """이미 승인된 기기의 요청이 발급 완료 뒤 답 전송·Relay 전달 중 취소되면 기존 승인은 남기고 미전달 credentialId 만 거둔다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown = await w.host.create_pairing_code()
        assert (await w.laptop.redeem_pairing_code(shown["code"]))["status"] == "connected"
        assert w.chat.credentials[laptop_jkt] == ["cred-1"]
        w.chat.used.append("cred-1")

        withdraw_calls: list[str] = []
        real_withdraw = w.chat.withdraw

        async def counted_withdraw(credential_id: str) -> dict[str, Any]:
            withdraw_calls.append(credential_id)
            return await real_withdraw(credential_id)

        w.host.engine.withdraw_credential = counted_withdraw

        request, at_the_host = await hold_answer(
            w, monkeypatch, stage, w.laptop.connect_device(host_id)
        )
        assert w.chat.credentials[laptop_jkt] == ["cred-1", "cred-2"]
        request.cancel()
        await finished(*at_the_host, request)
        async with asyncio.timeout(30):
            while w.host.host_runner._mint_cleanup_tasks:
                await finished(*w.host.host_runner._mint_cleanup_tasks)
                await asyncio.sleep(0.01)

        assert w.approved() == ["Travel Laptop"]
        assert w.host.list_clients()["revoking"] == []
        assert withdraw_calls == ["id-cred-2"]
        assert w.host.host_runner.has_orphan_engine_client_ids() is False
        assert w.chat.credentials[laptop_jkt] == ["cred-1"]


@pytest.mark.asyncio
async def test_cancelled_new_device_mint_clears_already_revoked_credential_and_failed_withdrawals_respect_backoff(
    tmp_path, monkeypatch
):
    """전체 기기 철회가 먼저 성공해 credentialId 회수가 revoked:false 를 돌려주면 큐에서 비우고, 실패한 재시도는 백오프 주기를 지킨다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        w.host._revocation_flush_interval_s = 5.0

        # 1) 새 기기 발급 취소 뒤 기기 전체 철회가 먼저 성공해 credentialId 회수가 revoked:false 여도 큐에서 즉시 빠져 반복 호출되지 않는다
        revoke_bodies: list[dict[str, Any]] = []
        del w.host.engine.__dict__["withdraw_credential"]
        w.host.engine._revoke_client_fn = None

        def fake_secret_request(method: str, path: str, *, json_body: Any = None, **_kwargs: Any) -> dict[str, Any]:
            assert (method, path) == ("POST", "/api/nabla/connect-clients/revoke")
            body = dict(json_body or {})
            revoke_bodies.append(body)
            if "deviceThumbprint" in body:
                w.chat.credentials.pop(body["deviceThumbprint"], None)
                return {"ok": True, "revoked": True, "kind": "device", "revokedGrants": 1, "revokedSessions": 0}
            return w.chat.take_back(body["credentialId"])

        monkeypatch.setattr(w.host.engine, "_sync_secret_request", fake_secret_request)

        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.tablet.redeem_pairing_code(shown["link"])
        )
        request.cancel()
        await finished(*at_the_host)
        w.chat.ready.set()
        async with asyncio.timeout(10):
            while w.chat.issued < 1 or w.host.host_runner._mint_cleanup_tasks:
                await finished(*w.host.host_runner._mint_cleanup_tasks)
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.4)

        cred_calls = [b for b in revoke_bodies if "credentialId" in b]
        assert w.host.host_runner.has_orphan_engine_client_ids() is False
        assert len(cred_calls) <= 1

        # 2) 엔진이 일시 장애(503)일 때는 큐에 남되 스스로 깨워 돌지 않고 5초 백오프 주기를 지키며, 엔진 준비 알림에 즉시 비운다
        revoke_bodies.clear()
        engine_down = True

        def flaky_secret_request(method: str, path: str, *, json_body: Any = None, **_kwargs: Any) -> dict[str, Any]:
            assert (method, path) == ("POST", "/api/nabla/connect-clients/revoke")
            body = dict(json_body or {})
            revoke_bodies.append(body)
            if engine_down:
                raise ConnectError(503, "engine_unavailable", "Chat is restarting")
            return w.chat.take_back(body["credentialId"])

        monkeypatch.setattr(w.host.engine, "_sync_secret_request", flaky_secret_request)

        pair_laptop = await w.host.create_pairing_code()
        assert (await w.laptop.redeem_pairing_code(pair_laptop["code"]))["status"] == "connected"
        req2, at_host2 = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.laptop.connect_device(host_id)
        )
        req2.cancel()
        await finished(*at_host2)
        w.chat.ready.set()
        async with asyncio.timeout(10):
            while w.chat.issued < 3 or w.host.host_runner._mint_cleanup_tasks:
                await finished(*w.host.host_runner._mint_cleanup_tasks)
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.5)

        assert w.host.host_runner.has_orphan_engine_client_ids() is True
        assert len(revoke_bodies) == 1

        engine_down = False
        w.host.notify_engine_ready()
        async with asyncio.timeout(10):
            while w.host.host_runner.has_orphan_engine_client_ids():
                await asyncio.sleep(0.02)
        assert len(revoke_bodies) == 2


# ── 3차 보안 재검토 회귀: 코드 페어링 승인 전 주기(발급 -> 전송 -> Relay 처리 -> 터널 인증) ──


async def _wait_flag(flag: threading.Event, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not flag.is_set():
        if time.monotonic() >= deadline:
            raise TimeoutError("timed out waiting for test synchronization flag")
        await asyncio.sleep(0.005)


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["cancel", "replace", "expire"])
async def test_late_tunnel_auth_cannot_confirm_a_cancelled_replaced_or_expired_provisional_approval(
    tmp_path, monkeypatch, ending
):
    """발급 뒤 Relay 가 답을 처리하기 전에 코드가 취소·교체·만료되었고 Chat 의 회수가 끝나기 전에 답이 기기에 닿아도 늦은 터널 인증이 임시 승인을 확정하지 못한다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        shown = await w.host.create_pairing_code()

        real_handle = RelayBroker.handle_host_json
        real_relay_send = HostConnection.send_json
        mint_at_relay = threading.Event()
        release_mint_to_client = threading.Event()
        release_ack = threading.Event()

        async def controlled_handle(broker, conn, message):
            if message.get("type") == "mint_response" and not mint_at_relay.is_set():
                mint_at_relay.set()
                await _wait_flag(release_mint_to_client, 10.0)
            await real_handle(broker, conn, message)

        async def delayed_ack(conn, message):
            if message.get("type") == "heartbeat_ack" and not release_ack.is_set():
                async def _send_ack_later():
                    await _wait_flag(release_ack, 10.0)
                    try:
                        await real_relay_send(conn, message)
                    except Exception:  # noqa: BLE001
                        pass

                asyncio.create_task(_send_ack_later())
                return
            await real_relay_send(conn, message)

        monkeypatch.setattr(RelayBroker, "handle_host_json", controlled_handle)
        monkeypatch.setattr(HostConnection, "send_json", delayed_ack)

        withdraw_started = threading.Event()
        release_withdraw = threading.Event()
        real_withdraw = w.chat.withdraw

        async def held_withdraw(credential_id: str) -> dict[str, Any]:
            withdraw_started.set()
            await _wait_flag(release_withdraw, 10.0)
            return await real_withdraw(credential_id)

        w.host.engine.withdraw_credential = held_withdraw

        request = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        try:
            await _wait_flag(mint_at_relay, 10.0)

            if ending == "cancel":
                w.host.cancel_pairing_code(shown["id"])
            elif ending == "replace":
                replacement = await w.host.create_pairing_code()
                assert replacement["id"] != shown["id"]
            else:
                w.expire_code()

            await _wait_flag(withdraw_started, 5.0)
            # Chat 의 자격 회수가 끝나기 전에 답이 클라이언트에 도착해 터널 인증(session_open + await_client_auth)을 시도한다
            release_mint_to_client.set()
            with pytest.raises(ConnectError):
                await asyncio.wait_for(request, timeout=8.0)

            release_withdraw.set()
            release_ack.set()
            await finished(*w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)

            assert w.approved() == []
            assert w.host.host_runner._sessions == {}
            assert w.chat.credentials == {}
            assert host_id not in w.laptop._proxies
            saved = w.laptop.store.get_saved_device(host_id)
            assert saved is None or saved["auto_connect"] is False

            status_code, pending = await w.laptop.connect_device(host_id)
            assert status_code == 202 and pending["status"] == "approval_required"
        finally:
            release_mint_to_client.set()
            release_withdraw.set()
            release_ack.set()
            if not request.done():
                request.cancel()
            await finished(request, *w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["before_send", "during_relay_delivery"])
async def test_failed_chat_withdrawal_keeps_provisional_approval_revoked_and_queued_until_withdrawn(
    tmp_path, monkeypatch, stage
):
    """코드 취소 시 Chat 회수가 503 으로 실패해도 영구 승인으로 바뀌지 않으며, 회수 큐에 남았다가 엔진 복구 뒤 정리되어 코드 없는 재연결이 거절된다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        w.host._revocation_flush_interval_s = 5.0
        del w.host.engine.__dict__["withdraw_credential"]
        w.host.engine._revoke_client_fn = None

        engine_down = True
        revoke_calls: list[dict[str, Any]] = []

        def engine_revoke(method: str, path: str, *, json_body: Any = None, **_kwargs: Any) -> dict[str, Any]:
            assert (method, path) == ("POST", "/api/nabla/connect-clients/revoke")
            body = dict(json_body or {})
            revoke_calls.append(body)
            if engine_down:
                raise ConnectError(503, "engine_unavailable", "Chat is unavailable")
            if "credentialId" in body:
                return w.chat.take_back(str(body["credentialId"]))
            if "deviceThumbprint" in body:
                removed = w.chat.credentials.pop(str(body["deviceThumbprint"]), None)
                return {
                    "ok": True,
                    "revoked": bool(removed),
                    "kind": "device",
                    "revokedGrants": len(removed or ()),
                    "revokedSessions": 0,
                }
            return {"ok": True, "revoked": False, "kind": "session", "revokedGrants": 0, "revokedSessions": 0}

        monkeypatch.setattr(w.host.engine, "_sync_secret_request", engine_revoke)

        shown = await w.host.create_pairing_code()
        send_held = threading.Event()
        release_send = threading.Event()
        mint_held = threading.Event()
        release_mint = threading.Event()
        request: asyncio.Task[Any] | None = None
        try:
            if stage == "before_send":
                tunnel = w.host.host_runner._ws
                real_send = tunnel.send

                async def delayed_send(message):
                    if not send_held.is_set() and isinstance(message, str) and "mint_response" in message:
                        send_held.set()
                        await _wait_flag(release_send, 10.0)
                    await real_send(message)

                monkeypatch.setattr(tunnel, "send", delayed_send)
                request = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
                await _wait_flag(send_held, 10.0)
                at_the_host = list(w.host.host_runner._mint_tasks)
                w.host.cancel_pairing_code(shown["id"])
                release_send.set()
                await refused(asyncio.wait_for(request, timeout=10.0), "pairing_code_rejected")
            else:
                real_handle = RelayBroker.handle_host_json

                async def drop_cancelled_mint(broker, conn, message):
                    if message.get("type") == "mint_response" and not mint_held.is_set():
                        mint_held.set()
                        await _wait_flag(release_mint, 10.0)
                        return
                    await real_handle(broker, conn, message)

                monkeypatch.setattr(RelayBroker, "handle_host_json", drop_cancelled_mint)
                request = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
                await _wait_flag(mint_held, 10.0)
                at_the_host = list(w.host.host_runner._mint_tasks)
                w.host.cancel_pairing_code(shown["id"])
                request.cancel()
                release_mint.set()
                await finished(request)

            await finished(
                *at_the_host,
                *w.host.host_runner._mint_tasks,
                *getattr(w.host.host_runner, "_draining_mint_tasks", ()),
                *w.host.host_runner._mint_cleanup_tasks,
            )

            # 엔진이 503 인 동안에도 임시 승인은 즉시 철회되고 회수 의무는 큐에 남아 있어야 한다
            assert w.approved() == []
            assert w.host.host_runner.has_orphan_engine_client_ids() is True
            assert len(w.host.list_clients()["revoking"]) == 1

            # 엔진 복구 뒤 큐가 비워지고 미사용 자격이 제거되며 코드 없는 재연결은 202 approval_required 로 거절된다
            engine_down = False
            w.host.notify_engine_ready()
            async with asyncio.timeout(8.0):
                while w.host.host_runner.has_orphan_engine_client_ids() or w.host.list_clients()["revoking"]:
                    await asyncio.sleep(0.02)

            assert w.approved() == []
            assert w.chat.credentials == {}
            status_code, pending = await w.laptop.connect_device(host_id)
            assert status_code == 202 and pending["status"] == "approval_required"
        finally:
            engine_down = False
            release_send.set()
            release_mint.set()
            if request is not None and not request.done():
                request.cancel()
                await finished(request)


@pytest.mark.asyncio
async def test_cancelled_heartbeat_send_does_not_let_earlier_ack_confirm_the_next_device(tmp_path, monkeypatch):
    """첫 페어링의 heartbeat 가 소켓에 쓰인 뒤 전송 대기 중 취소되어도 늦은 첫 heartbeat_ack 가 다음 기기의 전달 확인으로 오인되지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        tunnel = w.host.host_runner._ws
        real_tunnel_send = tunnel.send
        real_relay_send = HostConnection.send_json
        real_relay_handle = RelayBroker.handle_host_json

        hb1_written = threading.Event()
        hold_hb1_after_write = threading.Event()
        ack1_held = threading.Event()
        release_ack1 = threading.Event()
        mint2_at_relay = threading.Event()
        release_mint2 = threading.Event()
        hb_sends = 0
        ack_sends = 0
        mint_responses = 0

        async def controlled_tunnel_send(message):
            nonlocal hb_sends
            await real_tunnel_send(message)
            if isinstance(message, str) and ('"type": "heartbeat"' in message or '"type":"heartbeat"' in message):
                hb_sends += 1
                if hb_sends == 1:
                    hb1_written.set()
                    await _wait_flag(hold_hb1_after_write, 10.0)

        async def controlled_relay_send(conn, message):
            nonlocal ack_sends
            if message.get("type") == "heartbeat_ack":
                ack_sends += 1
                if ack_sends == 1:
                    ack1_held.set()

                    async def _send_ack1_later():
                        await _wait_flag(release_ack1, 10.0)
                        try:
                            await real_relay_send(conn, message)
                        except Exception:  # noqa: BLE001
                            pass

                    asyncio.create_task(_send_ack1_later())
                    return
            await real_relay_send(conn, message)

        async def controlled_relay_handle(broker, conn, message):
            nonlocal mint_responses
            if message.get("type") == "mint_response":
                mint_responses += 1
                if mint_responses == 2:
                    mint2_at_relay.set()
                    await _wait_flag(release_mint2, 10.0)
                    # 답을 버리는 것은 Relay 가 취소를 안 다음이다. 그보다 먼저 다음 heartbeat 를 확인해 주면 버린 답이 전달된 것으로 읽힌다.
                    async with asyncio.timeout(10.0):
                        while message["req_id"] in broker._pending_mints:
                            await asyncio.sleep(0.005)
                    return
            await real_relay_handle(broker, conn, message)

        monkeypatch.setattr(tunnel, "send", controlled_tunnel_send)
        monkeypatch.setattr(HostConnection, "send_json", controlled_relay_send)
        monkeypatch.setattr(RelayBroker, "handle_host_json", controlled_relay_handle)

        req1: asyncio.Task[Any] | None = None
        req2: asyncio.Task[Any] | None = None
        try:
            code1 = await w.host.create_pairing_code()
            req1 = asyncio.create_task(w.laptop.redeem_pairing_code(code1["link"]))
            await _wait_flag(hb1_written, 10.0)
            await _wait_flag(ack1_held, 10.0)

            # 첫 페어링이 heartbeat 를 소켓에 쓴 뒤 send 완료 전에 취소된다
            w.host.cancel_pairing_code(code1["id"])
            req1.cancel()
            await finished(req1, *w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)
            assert w.approved() == []

            # 두 번째 기기의 답은 아직 Relay 가 처리하기 전인데, 첫 heartbeat 의 늦은 ACK 가 먼저 호스트에 도착한다
            code2 = await w.host.create_pairing_code()
            req2 = asyncio.create_task(w.tablet.redeem_pairing_code(code2["link"]))
            await _wait_flag(mint2_at_relay, 10.0)
            async with asyncio.timeout(5.0):
                while hb_sends < 2:
                    await asyncio.sleep(0.01)

            release_ack1.set()
            await asyncio.sleep(0.15)

            assert w.host.get_pairing_code(code2["id"])["status"] == "waiting"

            # 두 번째 요청도 전달 완료 전에 취소되면 승인과 미사용 자격이 모두 거둬져야 한다
            req2.cancel()
            release_mint2.set()
            await finished(req2, *w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)

            assert w.approved() == []
            assert w.chat.credentials == {}
        finally:
            hold_hb1_after_write.set()
            release_ack1.set()
            release_mint2.set()
            for req in (req1, req2):
                if req is not None and not req.done():
                    req.cancel()
            await finished(
                *(r for r in (req1, req2) if r is not None),
                *w.host.host_runner._mint_tasks,
                *w.host.host_runner._mint_cleanup_tasks,
            )


async def check_removed_while_connecting(w, request, started, *, code=False):
    error = await refused(request, "pairing_code_rejected" if code else "approval_denied")
    assert error.status == 403
    assert time.monotonic() - started < cp.MINT_TIMEOUT_S / 2
    await until_tidy(w.host)
    assert not w.approved() and not w.host.store.list_provisional_clients()
    assert not w.chat.credentials
    host = w.host.store.get_or_create_device_key()[2]
    w.host.store.update_settings({"require_device_approval": True})
    await refused(w.laptop.connect_device(host, approved_only=True), "client_not_approved")
    assert not w.host.list_approvals()["approvals"]
    status, answer = await w.laptop.connect_device(host, manual_connect=True)
    assert (status, answer["status"]) == (202, "approval_required")
    w.host.approve_request(answer["approval_id"])
    assert (await w.laptop.connect_device(host, manual_connect=True))[0] == 200


@pytest.mark.asyncio
async def test_removed_while_connecting_after_tunnel_confirmation_before_send(tmp_path, monkeypatch):
    """답이 전송 차례를 기다린다. 터널이 먼저 확인되고 지우기가 카드를 닫은 직후에 차례가 온다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        host = w.host.store.get_or_create_device_key()[2]
        laptop = w.laptop.store.get_or_create_device_key()[2]
        jkt = w.laptop.store.get_or_create_dpop_key()[2]
        runner = w.host.host_runner
        assert (await w.laptop.connect_or_wait(host, manual_connect=True))[0] == 202
        wait = w.laptop._approval_waits[host, "client"]
        w.host.store.update_settings({"require_device_approval": False})
        closed = asyncio.Event()
        revoke = w.host._revoke_device_approvals

        async def after_answer(device_id):
            closed.set()
            await finished(*runner._mint_tasks)
            await revoke(device_id)

        monkeypatch.setattr(w.host, "_revoke_device_approvals", after_answer)
        async with runner._ws_send_lock:
            request = asyncio.create_task(w.laptop.connect_device(host, _wait=wait))
            async with asyncio.timeout(10):
                while jkt not in runner.provisional:
                    await asyncio.sleep(0.01)
            assert runner._confirm_provisional_via_tunnel(jkt)
            started = time.monotonic()
            removal = asyncio.create_task(w.host.delete_device(laptop))
            await asyncio.wait_for(closed.wait(), 5)
        assert (await removal)["ok"]
        await check_removed_while_connecting(w, request, started)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["delete", "revoke", "revoke with code"])
async def test_removed_while_connecting_during_send(tmp_path, monkeypatch, action):
    """임시 자격을 보내다가 지우거나 승인을 거두면 릴레이가 기다리는 요청도 바로 끝난다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        host = w.host.store.get_or_create_device_key()[2]
        laptop = w.laptop.store.get_or_create_device_key()[2]
        jkt = w.laptop.store.get_or_create_dpop_key()[2]
        code = action == "revoke with code"
        if code:
            shown = await w.host.create_pairing_code()
            connect = w.laptop.redeem_pairing_code(shown["link"])
        else:
            w.host.store.update_settings({"require_device_approval": False})
            connect = w.laptop.connect_device(host, manual_connect=True)
        request, handling = await hold_answer(w, monkeypatch, "the host sends the answer", connect)
        if action == "delete":
            assert w.host.host_runner._confirm_provisional_via_tunnel(jkt)
        started = time.monotonic()
        if action == "delete":
            assert (await w.host.delete_device(laptop))["ok"]
        else:
            assert (await w.host.revoke_client(jkt))["ok"]
        await finished(*handling)
        assert all(not task.cancelled() and not task.cancelling() for task in handling)
        await check_removed_while_connecting(w, request, started, code=code)


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["revoke", "timeout"])
async def test_no_second_answer_when_the_socket_already_has_the_frame(tmp_path, monkeypatch, end):
    """소켓은 답을 썼지만 send 가 아직 돌아오지 않았다. 철회와 호스트의 시간 초과 모두 답을 덧보내지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        runner = w.host.host_runner
        host = w.host.store.get_or_create_device_key()[2]
        jkt = w.laptop.store.get_or_create_dpop_key()[2]
        w.host.store.update_settings({"require_device_approval": False})
        sent = asyncio.Event()
        send = runner._ws.send
        answers = []

        async def slow_drain(message):
            await send(message)
            if isinstance(message, str) and "mint_response" in message:
                answers.append(json.loads(message)["status"])
                if not sent.is_set():
                    sent.set()
                    await asyncio.Event().wait()

        monkeypatch.setattr(runner._ws, "send", slow_drain)
        if end == "timeout":
            monkeypatch.setattr(cp, "MINT_TIMEOUT_S", 3)
        request = asyncio.create_task(w.laptop.connect_device(host, manual_connect=True))
        await asyncio.wait_for(sent.wait(), 10)
        handling = list(runner._mint_tasks)
        if end == "revoke":
            assert (await w.host.revoke_client(jkt))["ok"]
        await finished(*handling, request)
        assert answers == ["minted"]
        assert not w.chat.credentials and not w.approved()


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["mint_cancel", "disconnect", "stop"])
async def test_no_denial_when_the_request_itself_is_cancelled(tmp_path, monkeypatch, end):
    async with connect_world(tmp_path, monkeypatch) as w:
        runner = w.host.host_runner
        shown = await w.host.create_pairing_code()
        request, handling = await hold_answer(
            w, monkeypatch, "the host sends the answer", w.laptop.redeem_pairing_code(shown["link"])
        )
        send = runner._ws_send_json
        answers = []

        async def record(payload, **kwargs):
            if payload.get("type") == "mint_response":
                answers.append(payload["status"])
            await send(payload, **kwargs)

        monkeypatch.setattr(runner, "_ws_send_json", record)
        if end == "mint_cancel":
            request.cancel()
        elif end == "disconnect":
            runner._ws.transport.abort()
        else:
            await w.host.stop()
        await finished(*handling, request)
        assert not answers
        assert not w.chat.credentials and not w.approved()


@pytest.mark.asyncio
async def test_revoking_device_with_existing_tunnel_does_not_wait_on_delayed_answer_send(tmp_path, monkeypatch):
    """기존 터널 세션이 열려 있을 때 답 전송이 지연 중이어도 명시적 Revoke 는 세션 종료 알림 전송을 기다리지 않고 즉시 엔진 철회를 마친다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown = await w.host.create_pairing_code()
        connected = await w.laptop.redeem_pairing_code(shown["code"])
        async with httpx.AsyncClient(timeout=10.0) as browser:
            assert (await browser.get(f"{connected['proxy_origin']}/api/echo")).status_code == 200
        assert len(w.host.host_runner._sessions) == 1

        revoke_calls = 0
        real_revoke = w.chat.revoke

        async def counted_revoke(thumbprint: str) -> bool:
            nonlocal revoke_calls
            revoke_calls += 1
            return await real_revoke(thumbprint)

        monkeypatch.setattr(w.host.engine, "_revoke_client_fn", counted_revoke)

        request, _ = await hold_answer(w, monkeypatch, "the host sends the answer", w.laptop.connect_device(host_id))
        revoke_task = asyncio.create_task(w.host.revoke_client(laptop_jkt))
        try:
            res = await asyncio.wait_for(asyncio.shield(revoke_task), timeout=0.6)
            assert res["engine_revoked"] is True
            assert revoke_calls == 1
            assert w.approved() == []
            assert laptop_jkt not in w.host.host_runner._client_locks
        finally:
            request.cancel()
            await finished(request, revoke_task, *w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["the host sends the answer", "the answer is on its way"])
async def test_manual_approval_after_issuance_keeps_approval_but_withdraws_cancelled_credential(
    tmp_path, monkeypatch, stage
):
    """자격 발급 직후(답 전송 중·Relay 전달 중) 사람이 6자 승인을 누른 뒤 요청이 취소되면 사람의 승인은 유지하되 미전달 자격은 반드시 회수한다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]

        withdraw_calls: list[str] = []
        real_withdraw = w.chat.withdraw

        async def counted_withdraw(credential_id: str) -> dict[str, Any]:
            withdraw_calls.append(credential_id)
            return await real_withdraw(credential_id)

        w.host.engine.withdraw_credential = counted_withdraw

        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, stage, w.laptop.redeem_pairing_code(shown["link"])
        )
        try:
            assert w.chat.issued == 1

            w.host.approve_request(on_screen)
            request.cancel()
            await finished(*at_the_host, request)
            async with asyncio.timeout(5.0):
                while w.host.host_runner._mint_cleanup_tasks:
                    await finished(*w.host.host_runner._mint_cleanup_tasks)
                    await asyncio.sleep(0.01)

            assert w.approved() == ["Travel Laptop"]
            assert w.host.list_clients()["revoking"] == []
            assert withdraw_calls == ["id-cred-1"]
            assert w.chat.credentials == {}
        finally:
            if not request.done():
                request.cancel()
            await finished(request, *at_the_host, *w.host.host_runner._mint_cleanup_tasks)


@pytest.mark.asyncio
async def test_overlapping_withdrawals_and_revocations_keep_per_item_retry_intervals(tmp_path, monkeypatch):
    """여러 회수·철회가 겹쳐도 기존 실패 항목이 다른 기기 정리 때문에 일찍 재시도되지 않고, 느린 회수가 0.5초 기기 철회를 지연시키지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        # 1) 5초 간격 실패 항목이 0.05초 뒤 다른 기기 정리로 조기 재시도되지 않는다
        w.host._revocation_flush_interval_s = 5.0
        cred_attempts: dict[str, int] = {}

        async def selective_withdraw(credential_id: str) -> dict[str, Any]:
            cred_attempts[credential_id] = cred_attempts.get(credential_id, 0) + 1
            if credential_id == "id-fail-5s":
                raise ConnectError(503, "engine_unavailable", "still failing")
            return w.chat.take_back(credential_id)

        w.host.engine.withdraw_credential = selective_withdraw

        assert await w.host.host_runner._withdraw_orphan_engine_credential("id-fail-5s") is False
        assert cred_attempts["id-fail-5s"] == 1

        await asyncio.sleep(0.05)
        shown = await w.host.create_pairing_code()
        req, at_host = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.tablet.redeem_pairing_code(shown["link"])
        )
        req.cancel()
        await finished(*at_host)
        w.chat.ready.set()
        async with asyncio.timeout(5.0):
            while w.chat.issued < 1 or w.host.host_runner._mint_cleanup_tasks:
                await finished(*w.host.host_runner._mint_cleanup_tasks)
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.25)

        first_part_attempts = cred_attempts["id-fail-5s"]
        w.host.host_runner._orphan_engine_credential_ids.discard("id-fail-5s")
        assert first_part_attempts == 1

        # 2) 끝나지 않는 회수들이 겹쳐 있어도 0.5초 기기 철회는 자기 주기에 맞춰 완료된다
        w.host._revocation_flush_interval_s = 0.5
        _, fast_jwk, fast_jkt = _client_key()
        w.host.store.approve_client(
            client_jkt=fast_jkt,
            client_jwk=fast_jwk,
            client_device_id="dev_fast_rev",
            client_label="Fast Revoke Device",
        )

        hanging = asyncio.Event()

        async def slow_failing_withdraw(credential_id: str) -> dict[str, Any]:
            await hanging.wait()
            raise ConnectError(503, "engine_unavailable", f"slow failure {credential_id}")

        device_revoke_times: list[float] = []

        async def flaky_device_revoke(_thumbprint: str) -> bool:
            device_revoke_times.append(time.monotonic())
            return len(device_revoke_times) >= 2

        w.host.engine.withdraw_credential = slow_failing_withdraw
        monkeypatch.setattr(w.host.engine, "_revoke_client_fn", flaky_device_revoke)

        slow1 = asyncio.create_task(w.host.host_runner._withdraw_orphan_engine_credential("id-slow-1"))
        slow2 = asyncio.create_task(w.host.host_runner._withdraw_orphan_engine_credential("id-slow-2"))
        try:
            await asyncio.sleep(0.05)
            rev_res = await w.host.revoke_client(fast_jkt)
            assert rev_res["pending_engine_revoke"] is True
            assert len(device_revoke_times) == 1

            async with asyncio.timeout(10):
                while fast_jkt in w.host.list_clients()["revoking"]:
                    await asyncio.sleep(0.02)

            assert not slow1.done() and not slow2.done()
            assert len(device_revoke_times) >= 2
            assert device_revoke_times[1] - device_revoke_times[0] >= 0.4
        finally:
            hanging.set()
            w.host.host_runner._orphan_engine_credential_ids.clear()
            await asyncio.gather(slow1, slow2, return_exceptions=True)


@pytest.mark.asyncio
async def test_holistic_code_pairing_lifecycle_across_mid_handshake_expiry_provisional_revoke_and_late_manual_approval(
    tmp_path, monkeypatch
):
    """인접 구간(터널 핸드셰이크 도중 만료, 임시 전달 지연 중 명시적 Revoke, 발급 취소 뒤 수동 승인)에서도 승인과 자격 정합성이 깨지지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        _, _, tablet_jkt = w.tablet.store.get_or_create_dpop_key()

        # 1) 터널 핸드셰이크 Frame 2(await_hello) 와 Frame 3(await_client_auth) 사이에 코드가 만료되면(20ms 감시 주기 전이어도) 양쪽 모두 거절된다
        shown1 = await w.host.create_pairing_code()
        relay_never_sends(monkeypatch, "heartbeat_ack")
        real_session_binary = w.host.host_runner._handle_session_binary
        binary_frames = 0

        async def expire_before_frame3(raw: bytes) -> None:
            nonlocal binary_frames
            binary_frames += 1
            if binary_frames == 2:
                w.expire_code()
            await real_session_binary(raw)

        monkeypatch.setattr(w.host.host_runner, "_handle_session_binary", expire_before_frame3)
        await refused(w.laptop.redeem_pairing_code(shown1["link"]), "pairing_code_rejected")
        await finished(*w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)
        assert w.approved() == []
        assert w.chat.credentials == {}
        assert host_id not in w.laptop._proxies
        assert w.laptop.store.get_saved_device(host_id) is None

        monkeypatch.undo()
        monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
        monkeypatch.setattr(pairing, "SCRYPT_N", 2**4)

        # 2) 새 기기의 임시 답 전달(heartbeat_ack 대기)이 지연 중일 때 명시적 Revoke 를 누르면 30초 타임아웃을 기다리지 않고 즉시 철회한다
        w.host.host_runner.pairing._clock = time.time
        shown2 = await w.host.create_pairing_code()
        req2, at_host2 = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.tablet.redeem_pairing_code(shown2["link"])
        )
        try:
            rev = await asyncio.wait_for(w.host.revoke_client(tablet_jkt), timeout=1.0)
            assert rev["ok"] is True
            req2.cancel()
            await finished(req2, *at_host2, *w.host.host_runner._mint_cleanup_tasks)
            assert w.approved() == []
            assert w.chat.credentials == {}
        finally:
            if not req2.done():
                req2.cancel()
            await finished(req2, *at_host2)

        # 3) 코드 요청이 Chat 발급 중 취소된 뒤 사람이 6자 승인을 누르면, 늦게 나온 취소분 자격은 회수하되 사람의 승인은 살아 연결된다
        status_code, _ = await w.laptop.connect_device(host_id)
        assert status_code == 202
        approval_id = w.host.list_approvals()["approvals"][0]["approval_id"]
        shown3 = await w.host.create_pairing_code()
        req3, at_host3 = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.laptop.redeem_pairing_code(shown3["link"])
        )
        req3.cancel()
        await finished(*at_host3, req3)
        w.host.approve_request(approval_id)
        assert w.host.list_clients()["revoking"] == []
        w.chat.ready.set()
        async with asyncio.timeout(5.0):
            while w.chat.issued < 3 or w.host.host_runner._mint_cleanup_tasks:
                await finished(*w.host.host_runner._mint_cleanup_tasks)
                await asyncio.sleep(0.01)
        assert w.approved() == ["Travel Laptop"]
        assert w.chat.credentials == {}
        status_code, connected = await w.laptop.connect_device(host_id)
        assert status_code == 200 and connected["status"] == "connected"
        assert len(w.chat.credentials[laptop_jkt]) == 1


# ── 4차 보안 재검토 회귀: 구형·핀 고정 엔진 호환 · 재시작 내구성 · 드레인 · PONG 취소 · 재연결 백오프 · 실패 발급 정리 ──


@pytest.mark.asyncio
@pytest.mark.parametrize("engine_variant", ["pinned_no_credential_id", "missing_revoked_field"])
async def test_cancelled_code_pairing_blocks_provisional_approval_when_withdrawal_support_or_consumption_is_unclear(
    tmp_path, monkeypatch, engine_variant
):
    """단일 자격 회수 지원 여부를 코드 페어링 시작 전에 확인하고, credentialId 누락·revoked 필드 누락으로 소비 여부가 불명확할 때 임시 승인을 확정하지 않고 차단한다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()

        # 1) 현재 핀 고정된 엔진처럼 connectProtocolVersion:1 이지만 credentialId 회수를 HTTP 400 으로 거절하는 실제 HTTP 엔진에서는
        #    코드 페어링 시작 단계(create_pairing_code)에서부터 지원 불가를 판별해 거절한다
        pinned_bridge = LocalEngineBridge(
            engine_origin_provider=lambda: "http://127.0.0.1:9",
            tunnel_secret_provider=lambda: "c" * 64,
        )

        def pinned_http_request(method: str, path: str, *, json_body: Any = None, **_kwargs: Any) -> dict[str, Any]:
            if (method, path) == ("GET", "/api/nabla/connect-info"):
                return {"environmentId": ENV_ID, "connectProtocolVersion": 1, "directEndpoints": []}
            if (method, path) == ("POST", "/api/nabla/connect-clients/revoke"):
                body = dict(json_body or {})
                if "credentialId" in body and not any(k in body for k in ("deviceThumbprint", "sessionId", "clientId")):
                    raise ConnectError(400, "invalid_request", "One of deviceThumbprint, sessionId, or clientId is required.")
                return {"ok": True, "revoked": False, "kind": "device", "revokedGrants": 0, "revokedSessions": 0}
            raise AssertionError(f"unexpected pinned probe request: {method} {path}")

        monkeypatch.setattr(pinned_bridge, "_sync_secret_request", pinned_http_request)
        pinned_mgr = ConnectManager(connect_dir=tmp_path / f"PinnedHost-{engine_variant}", engine=pinned_bridge)
        try:
            await pinned_mgr.login_shared_secret(shared_secret=SECRET, relay_url=w.relay_url)
            pinned_mgr.store.update_settings({"host_enabled": True})
            await refused(pinned_mgr.create_pairing_code(), "engine_connect_unsupported")
        finally:
            await pinned_mgr.stop()
            pinned_mgr.close()

        # 2) 진행 중인 코드 페어링에서 엔진이 credentialId 없는 응답을 주거나 revoke 응답에 revoked 필드가 빠진 경우에도
        #    답 전달 지연 중 코드를 닫으면 임시 승인이 영구 승인으로 남지 않고 코드 없는 재연결은 202 로 거절된다
        del w.host.engine.__dict__["withdraw_credential"]
        w.host.engine._revoke_client_fn = None

        if engine_variant == "pinned_no_credential_id":
            real_mint = w.chat.mint

            async def mint_without_credential_id(label: str, role: str, ttl_seconds: int, *, device_thumbprint: str) -> dict[str, Any]:
                issued = dict(await real_mint(label, role, ttl_seconds, device_thumbprint=device_thumbprint))
                issued.pop("credentialId", None)
                return issued

            w.host.engine._mint_credential_fn = mint_without_credential_id

        def variant_revoke(method: str, path: str, *, json_body: Any = None, **_kwargs: Any) -> dict[str, Any]:
            if (method, path) == ("GET", "/api/nabla/connect-clients"):
                return {"clients": []}
            assert (method, path) == ("POST", "/api/nabla/connect-clients/revoke")
            body = dict(json_body or {})
            if "credentialId" in body:
                if engine_variant == "pinned_no_credential_id":
                    raise ConnectError(400, "invalid_request", "One of deviceThumbprint, sessionId, or clientId is required.")
                return {"ok": True, "kind": "credential"}
            if "deviceThumbprint" in body:
                removed = w.chat.credentials.pop(str(body["deviceThumbprint"]), None)
                return {"ok": True, "revoked": bool(removed), "kind": "device", "revokedGrants": len(removed or ()), "revokedSessions": 0}
            return {"ok": True, "revoked": False, "kind": "session", "revokedGrants": 0, "revokedSessions": 0}

        shown = await w.host.create_pairing_code()
        monkeypatch.setattr(w.host.engine, "_sync_secret_request", variant_revoke)

        real_handle = RelayBroker.handle_host_json
        mint_held = threading.Event()
        release_mint = threading.Event()

        async def drop_delayed_mint(broker, conn, message):
            if message.get("type") == "mint_response" and not mint_held.is_set():
                mint_held.set()
                await _wait_flag(release_mint, 10.0)
                return
            await real_handle(broker, conn, message)

        monkeypatch.setattr(RelayBroker, "handle_host_json", drop_delayed_mint)
        req = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        try:
            await _wait_flag(mint_held, 10.0)
            at_host = list(w.host.host_runner._mint_tasks)
            w.host.cancel_pairing_code(shown["id"])
            req.cancel()
            release_mint.set()
            await finished(
                req,
                *at_host,
                *w.host.host_runner._mint_tasks,
                *getattr(w.host.host_runner, "_draining_mint_tasks", ()),
                *w.host.host_runner._mint_cleanup_tasks,
            )

            assert w.approved() == []
            assert w.chat.credentials == {}
            status_code, pending = await w.laptop.connect_device(host_id)
            assert status_code == 202 and pending["status"] == "approval_required"
        finally:
            release_mint.set()
            if not req.done():
                req.cancel()
                await finished(req)


@pytest.mark.asyncio
async def test_host_restart_during_provisional_cancellation_does_not_restore_permanent_approval(tmp_path, monkeypatch):
    """코드 취소 뒤 Chat 회수 응답 대기 중 호스트가 재시작(같은 DB 를 새 ConnectManager 로 재오픈)해도 임시 승인이 영구 승인으로 복원되지 않고 차단·정리된다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown = await w.host.create_pairing_code()

        tunnel = w.host.host_runner._ws
        real_send = tunnel.send
        send_held = threading.Event()
        release_send = threading.Event()
        withdraw_entered = threading.Event()
        release_withdraw = threading.Event()
        real_withdraw = w.chat.withdraw

        async def delayed_send(message):
            if not send_held.is_set() and isinstance(message, str) and "mint_response" in message:
                send_held.set()
                await _wait_flag(release_send, 30.0)
            await real_send(message)

        async def held_withdraw(_credential_id: str) -> dict[str, Any]:
            # 옛 호스트는 Chat 의 답을 끝내 듣지 못한다. 풀려나는 때를 테스트가 정하므로 타이머 경주가 없다.
            withdraw_entered.set()
            await _wait_flag(release_withdraw, 30.0)
            raise ConnectionError("Chat closed before it answered the old host")

        monkeypatch.setattr(tunnel, "send", delayed_send)
        w.host.engine.withdraw_credential = held_withdraw

        request = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        restarted: ConnectManager | None = None
        try:
            await _wait_flag(send_held, 30.0)
            w.host.cancel_pairing_code(shown["id"])
            release_send.set()
            await _wait_flag(withdraw_entered, 30.0)

            assert w.host.host_runner._is_client_allowed_for_tunnel(laptop_jkt) is False

            # 회수가 끝나기 전 같은 connect_dir DB 를 새 ConnectManager 로 열어 호스트 재시작을 재현한다
            restarted_bridge = LocalEngineBridge(
                engine_origin_provider=w.host.engine._engine_origin_provider,
                tunnel_secret_provider=w.host.engine._tunnel_secret_provider,
                connect_info_fn=w.host.engine._connect_info_fn,
                mint_credential_fn=w.chat.mint,
                revoke_client_fn=w.chat.revoke,
            )
            restarted_bridge.withdraw_credential = real_withdraw
            restarted = ConnectManager(
                connect_dir=w.host.store.connect_dir,
                engine=restarted_bridge,
                revocation_flush_interval_s=0.2,
            )

            assert restarted.host_runner._is_client_allowed_for_tunnel(laptop_jkt) is False
            assert restarted.store.is_client_approved(laptop_jkt) is False
            assert restarted.list_clients()["clients"] == []
            # 재시작은 끝나지 못한 임시 승인을 지우지도, 기기 전체 철회로 바꾸지도 않는다. Chat 이 답할 때까지 막아 둔다
            assert restarted.host_runner.has_orphan_engine_client_ids() is True
            assert restarted.store.get_pending_revocation(laptop_jkt) is None

            # 옛 호스트의 회수 요청이 답 없이 끝난다(엔진 오류). 옛 호스트는 기기를 철회 대기열에 넣고 요청을 거절한다
            release_withdraw.set()
            await refused(asyncio.wait_for(request, timeout=30.0), "pairing_code_rejected")
            await w.host.stop()

            await restarted.start()
            assert await restarted.host_runner.wait_connected(timeout=15.0)
            async with asyncio.timeout(15.0):
                while restarted.list_clients()["revoking"] or restarted.host_runner.has_orphan_engine_client_ids():
                    await asyncio.sleep(0.02)

            assert restarted.list_clients()["clients"] == []
            assert w.chat.credentials == {}
            status_code, pending = await w.laptop.connect_device(host_id)
            assert status_code == 202 and pending["status"] == "approval_required"
        finally:
            release_send.set()
            release_withdraw.set()
            if not request.done():
                request.cancel()
                await finished(request)
            if restarted is not None:
                await restarted.stop()
                restarted.close()


@pytest.mark.asyncio
async def test_direct_device_whose_credential_was_used_while_answer_send_drains_is_preserved(tmp_path, monkeypatch):
    """mint_response 프레임이 소켓에 기록되어 기기가 Direct 로 자격을 이미 소비한 뒤 ws.send(drain) 완료 전에 코드가 취소되어도 사용된 자격과 승인은 보존된다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown = await w.host.create_pairing_code()

        tunnel = w.host.host_runner._ws
        real_send = tunnel.send
        answer_written = threading.Event()
        release_drain = threading.Event()

        async def send_then_delay_drain(message):
            await real_send(message)
            if not answer_written.is_set() and isinstance(message, str) and "mint_response" in message:
                answer_written.set()
                await _wait_flag(release_drain, 10.0)

        monkeypatch.setattr(tunnel, "send", send_then_delay_drain)
        request = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        try:
            await _wait_flag(answer_written, 10.0)
            # 클라이언트가 이미 답을 받아 Direct 경로로 자격을 소비했지만 호스트의 ws.send() 는 아직 반환 전인 구간
            w.chat.used.extend(w.chat.credentials[laptop_jkt])
            at_host = list(w.host.host_runner._mint_tasks)
            w.host.cancel_pairing_code(shown["id"])
            release_drain.set()

            await finished(
                request,
                *at_host,
                *w.host.host_runner._mint_tasks,
                *getattr(w.host.host_runner, "_draining_mint_tasks", ()),
                *w.host.host_runner._mint_cleanup_tasks,
            )

            assert w.approved() == ["Travel Laptop"]
            assert w.chat.credentials.get(laptop_jkt) == ["cred-1"]
            assert await ask(w.laptop, host_id) == "connected"
        finally:
            release_drain.set()
            if not request.done():
                request.cancel()
                await finished(request)


@pytest.mark.asyncio
async def test_cancelling_client_request_during_tunnel_pong_confirmation_closes_authenticated_session(
    tmp_path, monkeypatch
):
    """첫 터널 OP_PONG 확인을 기다리는 동안 클라이언트 연결 요청이 취소되면 아직 self._ws 로 이전되기 전 소켓도 즉시 닫혀 호스트에 인증된 세션이 남지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        shown = await w.host.create_pairing_code()

        # 양성 대조군: 정상 연결 뒤 Disconnect 하면 호스트의 인증된 터널 세션이 0개다
        assert (await w.tablet.redeem_pairing_code(shown["code"]))["status"] == "connected"
        assert len(w.host.host_runner._sessions) == 1
        await w.tablet.disconnect_device(host_id)
        async with asyncio.timeout(5.0):
            while w.host.host_runner._sessions:
                await asyncio.sleep(0.02)
        assert len(w.host.host_runner._sessions) == 0

        # 이제 새 기기(laptop)의 핸드셰이크 마지막 OP_PONG 응답을 붙잡은 상태에서 클라이언트 요청을 취소한다
        shown2 = await w.host.create_pairing_code()
        real_send_enc = w.host.host_runner._send_session_encrypted
        pong_held = threading.Event()
        release_pong = threading.Event()

        async def hold_first_pong(sess, inner: bytes) -> None:
            _, opcode, _ = cp.decode_inner_frame(inner)
            if opcode == cp.OP_PONG and not pong_held.is_set():
                pong_held.set()
                await _wait_flag(release_pong, 10.0)
            await real_send_enc(sess, inner)

        monkeypatch.setattr(w.host.host_runner, "_send_session_encrypted", hold_first_pong)
        req = asyncio.create_task(w.laptop.redeem_pairing_code(shown2["link"]))
        try:
            await _wait_flag(pong_held, 10.0)
            assert any(s.handshake_done for s in w.host.host_runner._sessions.values())

            req.cancel()
            await finished(req)
            release_pong.set()

            async with asyncio.timeout(5.0):
                while w.host.host_runner._sessions:
                    await asyncio.sleep(0.02)
            assert len(w.host.host_runner._sessions) == 0
        finally:
            release_pong.set()
            if not req.done():
                req.cancel()
                await finished(req)


@pytest.mark.asyncio
async def test_relay_reconnect_respects_credential_withdrawal_retry_deadlines_and_does_not_block_on_slow_engine(
    tmp_path, monkeypatch
):
    """Relay 재연결 경로도 항목별 재시도 기한(_retry_next_at)을 그대로 지키며 느린 엔진 때문에 Relay 재등록이 지연되지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        w.host._revocation_flush_interval_s = 5.0
        w.host.host_runner._backoff_initial_s = 0.1
        attempts = 0
        slow_mode = False

        async def failing_withdraw(_credential_id: str) -> dict[str, Any]:
            nonlocal attempts
            attempts += 1
            if slow_mode:
                await asyncio.sleep(1.2)
            raise ConnectError(503, "engine_unavailable", "Chat is restarting")

        w.host.engine.withdraw_credential = failing_withdraw
        try:
            assert await w.host.host_runner._withdraw_orphan_engine_credential("id-reconnect-5s") is False
            assert attempts == 1

            slow_mode = True
            old_ws = w.host.host_runner._ws
            await old_ws.close()
            async with asyncio.timeout(5.0):
                while w.host.host_runner._ws is old_ws or not w.host.host_runner.connected:
                    await asyncio.sleep(0.02)

            await asyncio.sleep(0.55)
            # 5초 재시도 간격이 남아 있으므로 Relay 재연결 직후(0.4~0.6초)에 두 번째 회수가 조기 실행되지 않아야 한다
            assert attempts == 1
        finally:
            w.host.host_runner._orphan_engine_credential_ids.clear()


@pytest.mark.asyncio
async def test_cancelled_issuance_that_later_fails_wakes_revocation_scheduler_and_clears_provisional_mark(
    tmp_path, monkeypatch
):
    """자격 발급 중 취소되어 revoking 큐에 들어간 뒤 발급 future 가 예외로 끝나도 스케줄러가 스스로 깨어 큐와 임시 표시를 정리한다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        w.host._revocation_flush_interval_s = 0.25
        shown = await w.host.create_pairing_code()

        req, at_host = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.laptop.redeem_pairing_code(shown["link"])
        )
        try:
            req.cancel()
            await finished(*at_host, req)
            assert laptop_jkt in w.host.list_clients()["revoking"]

            # 뒤늦게 끝나는 발급 작업이 예외(503)로 실패하더라도 스케줄러가 깨어나 notify_engine_ready 없이 정리해야 한다
            w.chat.down = True
            w.chat.ready.set()
            await asyncio.sleep(0.05)
            w.chat.down = False

            async with asyncio.timeout(1.5):
                while laptop_jkt in w.host.list_clients()["revoking"] or w.host.host_runner.has_in_flight_mints(laptop_jkt):
                    await asyncio.sleep(0.02)

            assert w.host.list_clients()["revoking"] == []
            assert laptop_jkt not in w.host.host_runner._provisional_pending_revocations
        finally:
            w.chat.down = False
            w.chat.ready.set()
            if not req.done():
                req.cancel()
                await finished(req)


# ── 5차 보안 재검토 회귀: 자격 하나가 어떻게 됐는지는 Chat 이 그 자격에 대해 말한 것으로만 정한다 ──────────


def chat_over_http(
    w: World,
    monkeypatch,
    bridge: LocalEngineBridge | None = None,
    *,
    credential_answer: Callable[[str], dict[str, Any]] | None = None,
    older_sessions: list[dict[str, Any]] | None = None,
) -> None:
    """호스트가 Chat 을 진짜 HTTP 길로 부르게 한다. 고치기 전의 호스트도 같은 답을 같은 길로 받는다."""
    bridge = bridge or w.host.engine
    bridge.__dict__.pop("withdraw_credential", None)

    def chat(method: str, path: str, *, json_body: Any = None, **_kwargs: Any) -> dict[str, Any]:
        if (method, path) == ("GET", "/api/nabla/connect-clients"):
            return {"clients": older_sessions or []}
        assert (method, path) == ("POST", "/api/nabla/connect-clients/revoke")
        body = dict(json_body or {})
        if "credentialId" in body:
            return (credential_answer or w.chat.take_back)(str(body["credentialId"]))
        removed = w.chat.credentials.pop(str(body.get("deviceThumbprint") or ""), None)
        return {"ok": True, "revoked": bool(removed), "kind": "device", "revokedGrants": len(removed or ()), "revokedSessions": 0}

    monkeypatch.setattr(bridge, "_sync_secret_request", chat)


def held_until(entered: threading.Event, release: threading.Event, answer: Callable[[str], dict[str, Any]]):
    """Chat 이 답하기 전에 멈춘다. HTTP 요청은 작업 스레드에서 돌므로 스레드 이벤트로 기다린다."""

    def held(credential_id: str) -> dict[str, Any]:
        entered.set()
        assert release.wait(30)
        return answer(credential_id)

    return held


def bridge_for_restart(w: World) -> LocalEngineBridge:
    return LocalEngineBridge(
        engine_origin_provider=w.host.engine._engine_origin_provider,
        tunnel_secret_provider=w.host.engine._tunnel_secret_provider,
        connect_info_fn=w.host.engine._connect_info_fn,
        mint_credential_fn=w.chat.mint,
        revoke_client_fn=w.chat.revoke,
    )


async def until_tidy(manager: ConnectManager) -> None:
    async with asyncio.timeout(15):
        while manager.list_clients()["revoking"] or manager.host_runner.has_orphan_engine_client_ids():
            await asyncio.sleep(0.02)


async def switch_off_while_chat_is_asked(w: World) -> asyncio.Task:
    """호스트를 끈다. 되돌리기가 Chat 의 답을 기다리는 동안 끄기는 끝나지 않으므로, Relay 에서 떨어질 때까지만 기다린다."""
    stopping = asyncio.create_task(w.host.stop())
    async with asyncio.timeout(30):
        while w.host.host_runner._task is not None:
            await asyncio.sleep(0.01)
    return stopping


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_says", ["it was already taken back", "nothing clear, and the key has an older session"])
async def test_a_cancelled_device_is_not_approved_by_an_answer_about_something_else(tmp_path, monkeypatch, chat_says):
    """답이 Relay 로 나간 뒤 코드를 닫았다. revoked:false 는 이번 요청이 거둔 것이 없다는 뜻일 뿐이고, 같은 기기 키의 옛 세션은 이
    자격이 쓰였다는 증거가 아니다. 어느 쪽이든 그 기기는 코드 없이 다시 오면 승인을 받아야 한다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        if chat_says == "it was already taken back":
            chat_over_http(w, monkeypatch)
        else:
            chat_over_http(
                w,
                monkeypatch,
                credential_answer=lambda _credential_id: {"ok": True, "kind": "credential"},
                older_sessions=[{"deviceThumbprint": laptop_jkt, "activeSessionIds": ["an-older-session"]}],
            )
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(shown["link"])
        )
        if chat_says == "it was already taken back":
            assert w.chat.take_back(f"id-{w.chat.credentials[laptop_jkt][0]}")["state"] == "withdrawn"

        w.host.cancel_pairing_code(shown["id"])
        request.cancel()
        await finished(*at_the_host, request)

        assert w.approved() == []
        assert await ask(w.laptop, host_id) == "approval_required"


@pytest.mark.asyncio
async def test_a_cancelled_device_stays_unapproved_when_the_old_host_hears_back_after_a_restart(tmp_path, monkeypatch):
    """코드를 닫은 옛 호스트가 Chat 의 답을 기다리는 사이 호스트가 다시 켜져 그 자격을 먼저 거두었다. 옛 호스트에 늦게 온
    revoked:false 가 취소된 기기를 승인하지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        asked, answer = threading.Event(), threading.Event()
        chat_over_http(w, monkeypatch, credential_answer=held_until(asked, answer, w.chat.take_back))
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(shown["link"])
        )
        restarted: ConnectManager | None = None
        stopping: asyncio.Task | None = None
        try:
            w.host.cancel_pairing_code(shown["id"])
            assert await asyncio.to_thread(asked.wait, 30)
            request.cancel()
            await finished(request)
            stopping = await switch_off_while_chat_is_asked(w)

            bridge = bridge_for_restart(w)
            chat_over_http(w, monkeypatch, bridge)
            restarted = ConnectManager(connect_dir=w.host.store.connect_dir, engine=bridge, revocation_flush_interval_s=0.2)
            await restarted.start()
            assert await restarted.host_runner.wait_connected(timeout=15.0)
            await until_tidy(restarted)

            answer.set()  # 옛 호스트가 이제서야 Chat 의 답(revoked:false)을 듣는다
            await finished(stopping, *at_the_host)

            assert restarted.list_clients()["clients"] == []
            assert await ask(w.laptop, host_id) == "approval_required"
        finally:
            answer.set()
            await finished(request, *at_the_host, *([stopping] if stopping is not None else []))
            if restarted is not None:
                await restarted.stop()
                restarted.close()


@pytest.mark.asyncio
async def test_an_approval_that_reaches_the_database_while_chat_is_asked_is_kept(tmp_path, monkeypatch):
    """코드 요청을 되돌리는 사이 다른 곳(같은 DB 를 연 다른 호스트 프로세스)에서 사람이 승인했다. 되돌리기가 그 승인을 지우지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]
        asked, answer = threading.Event(), threading.Event()
        chat_over_http(w, monkeypatch, credential_answer=held_until(asked, answer, w.chat.take_back))
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the host sends the answer", w.laptop.redeem_pairing_code(shown["link"])
        )
        try:
            request.cancel()
            assert await asyncio.to_thread(asked.wait, 30)
            elsewhere = ConnectStore(w.host.store.connect_dir)
            try:
                owner = elsewhere.load_auth(elsewhere.get_settings()["relay_url"])["account"]["user_id"]
                assert elsewhere.approve_pending(on_screen, owner_user_id=owner) is not None
            finally:
                elsewhere.close()
            answer.set()
            await finished(*at_the_host, request)

            assert w.approved() == ["Travel Laptop"]
            assert w.host.list_clients()["revoking"] == []
            assert w.chat.credentials == {}
            assert await ask(w.laptop, host_id) == "connected"
        finally:
            answer.set()
            await finished(request, *at_the_host)


@pytest.mark.asyncio
async def test_an_approval_by_hand_while_the_sessions_close_stops_the_device_revocation(tmp_path, monkeypatch):
    """Chat 이 그 자격을 말하지 못해 기기 전체 철회가 걸렸는데, 세션을 닫는 사이 사람이 승인했다. 그 승인이 철회를
    거두므로 Chat 에 기기 전체 철회를 보내지 않고, 그 기기는 승인된 채 이어진다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]
        chat_over_http(w, monkeypatch, credential_answer=lambda _credential_id: {"ok": True, "kind": "credential"})
        closing, let_close = asyncio.Event(), asyncio.Event()
        close_sessions = w.host.host_runner.revoke_client_sessions

        async def slow_close(client_jkt: str, **kwargs: Any) -> int:
            closing.set()
            async with asyncio.timeout(30):
                await let_close.wait()
            return await close_sessions(client_jkt, **kwargs)

        monkeypatch.setattr(w.host.host_runner, "revoke_client_sessions", slow_close)
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(shown["link"])
        )
        try:
            request.cancel()
            async with asyncio.timeout(30):
                await closing.wait()
            w.host.approve_request(on_screen)
            let_close.set()
            await finished(*at_the_host, request)

            assert w.approved() == ["Travel Laptop"]
            assert w.host.list_clients()["revoking"] == []
            assert w.chat.credentials == {laptop_jkt: ["cred-1"]}  # 기기 전체 철회가 Chat 에 나가지 않았다
            assert await ask(w.laptop, host_id) == "connected"
        finally:
            let_close.set()
            await finished(request, *at_the_host)


@pytest.mark.asyncio
async def test_an_unclear_answer_keeps_a_hand_approved_device_s_credential_queued_across_restarts(tmp_path, monkeypatch):
    """사람이 승인한 기기라도 끊긴 요청의 자격을 Chat 이 어떻게 됐다고 말하지 않으면 버리지 않는다. 두 번 다시 켜도 남았다가 Chat 이 답하면 거둔다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        chat_says_clearly = False

        def credential_answer(credential_id: str) -> dict[str, Any]:
            return w.chat.take_back(credential_id) if chat_says_clearly else {"ok": True, "kind": "credential"}

        chat_over_http(w, monkeypatch, credential_answer=credential_answer)
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(shown["link"])
        )
        w.host.approve_request(on_screen)
        request.cancel()
        await finished(*at_the_host, request)

        assert w.approved() == ["Travel Laptop"]
        assert w.chat.credentials == {laptop_jkt: ["cred-1"]}
        assert w.host.host_runner.has_orphan_engine_client_ids() is True
        await w.host.stop()

        for _ in range(2):
            bridge = bridge_for_restart(w)
            chat_over_http(w, monkeypatch, bridge, credential_answer=credential_answer)
            again = ConnectManager(connect_dir=w.host.store.connect_dir, engine=bridge, revocation_flush_interval_s=0.2)
            try:
                assert again.host_runner.has_orphan_engine_client_ids() is True
                await again.start()  # 켜면서 한 번 묻지만 Chat 은 여전히 불분명하게 답한다
                assert again.host_runner.has_orphan_engine_client_ids() is True
            finally:
                await again.stop()
                again.close()

        chat_says_clearly = True
        bridge = bridge_for_restart(w)
        chat_over_http(w, monkeypatch, bridge, credential_answer=credential_answer)
        last = ConnectManager(connect_dir=w.host.store.connect_dir, engine=bridge, revocation_flush_interval_s=0.2)
        try:
            await last.start()
            await until_tidy(last)
            assert w.chat.credentials == {}
            assert [c["client_label"] for c in last.list_clients()["clients"]] == ["Travel Laptop"]
        finally:
            await last.stop()
            last.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chat_after_restart", "kept"),
    [("answers at once", True), ("is still starting", True), ("cannot say what became of it", False)],
)
async def test_a_restart_settles_a_device_the_host_left_open_by_what_chat_says_of_its_credential(
    tmp_path, monkeypatch, chat_after_restart, kept
):
    """답을 받은 기기가 자격을 바로 쓴 뒤 호스트가 되돌리기를 끝내지 못하고 꺼졌다. 다시 켠 호스트는 Chat 에 그 자격을
    물어 그 기기가 썼다고 하면 승인으로 올린다. Chat 이 아직 뜨는 중이면 기기를 막아 둔 채 기다리고 기기 전체 철회로
    바꾸지 않는다. 그 자격을 말할 수 없는 옛 Chat 이면 기기 전체를 끊고, 기기는 승인을 다시 받아야 한다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        asked, answer = threading.Event(), threading.Event()
        chat_over_http(w, monkeypatch, credential_answer=held_until(asked, answer, w.chat.take_back))
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(shown["link"])
        )
        w.chat.used.extend(w.chat.credentials[laptop_jkt])  # 기기가 받은 자격을 같은 네트워크로 바로 썼다
        starting = threading.Event()
        if chat_after_restart == "is still starting":
            starting.set()
        asked_while_starting: list[str] = []

        def chat_after_restart_answers(credential_id: str) -> dict[str, Any]:
            if chat_after_restart == "cannot say what became of it":
                raise ConnectError(404, "not_found", "Not found")
            if starting.is_set():
                asked_while_starting.append(credential_id)
                raise ConnectError(503, "engine_unavailable", "Chat is starting")
            return w.chat.take_back(credential_id)

        restarted: ConnectManager | None = None
        stopping: asyncio.Task | None = None
        try:
            request.cancel()
            await finished(request)
            assert await asyncio.to_thread(asked.wait, 30)
            stopping = await switch_off_while_chat_is_asked(w)  # 되돌리기는 Chat 의 답을 기다리다 끝나지 못한다

            bridge = bridge_for_restart(w)
            chat_over_http(w, monkeypatch, bridge, credential_answer=chat_after_restart_answers)
            restarted = ConnectManager(connect_dir=w.host.store.connect_dir, engine=bridge, revocation_flush_interval_s=0.2)
            assert restarted.host_runner._is_client_allowed_for_tunnel(laptop_jkt) is False
            await restarted.start()
            assert await restarted.host_runner.wait_connected(timeout=15.0)
            if starting.is_set():
                async with asyncio.timeout(15):
                    while len(asked_while_starting) < 2:  # 켜면서 한 번, 그 뒤 다시 한 번 물었다
                        await asyncio.sleep(0.02)
                assert restarted.list_clients() == {"clients": [], "revoking": []}
                assert restarted.host_runner._is_client_allowed_for_tunnel(laptop_jkt) is False
                assert w.chat.credentials.get(laptop_jkt) == ["cred-1"]
                starting.clear()

            if kept:
                await until_tidy(restarted)
                assert [c["client_label"] for c in restarted.list_clients()["clients"]] == ["Travel Laptop"]
                assert w.chat.credentials.get(laptop_jkt) == ["cred-1"]
                assert await ask(w.laptop, host_id) == "connected"
            else:
                async with asyncio.timeout(15):
                    while restarted.list_clients()["revoking"] or laptop_jkt in w.chat.credentials:
                        await asyncio.sleep(0.02)
                assert restarted.list_clients()["clients"] == []
                assert await ask(w.laptop, host_id) == "approval_required"
        finally:
            answer.set()
            await finished(request, *at_the_host, *([stopping] if stopping is not None else []))
            if restarted is not None:
                await restarted.stop()
                restarted.close()


@pytest.mark.asyncio
async def test_a_slow_session_close_after_a_failed_withdrawal_leaves_the_cleanup_on_disk(tmp_path, monkeypatch):
    """Chat 이 503 으로 답하고 세션 닫기가 늦어지는 사이 호스트가 꺼져도, 다시 연 DB 에 기기 철회와 자격 회수가 남아 있다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()

        def chat_is_down(_credential_id: str) -> dict[str, Any]:
            raise ConnectError(503, "engine_unavailable", "Chat is restarting")

        chat_over_http(w, monkeypatch, credential_answer=chat_is_down)
        closing, let_close = asyncio.Event(), asyncio.Event()
        close_sessions = w.host.host_runner.revoke_client_sessions

        async def slow_close(client_jkt: str, **kwargs: Any) -> int:
            closing.set()
            async with asyncio.timeout(30):
                await let_close.wait()
            return await close_sessions(client_jkt, **kwargs)

        monkeypatch.setattr(w.host.host_runner, "revoke_client_sessions", slow_close)
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(shown["link"])
        )
        try:
            w.host.cancel_pairing_code(shown["id"])
            request.cancel()
            async with asyncio.timeout(30):
                await closing.wait()

            reopened = ConnectManager(connect_dir=w.host.store.connect_dir, engine=bridge_for_restart(w))
            try:
                assert reopened.list_clients()["revoking"] == [laptop_jkt]
                assert reopened.host_runner.has_orphan_engine_client_ids() is True
                assert reopened.list_clients()["clients"] == []
            finally:
                reopened.close()
        finally:
            let_close.set()
            await finished(request, *at_the_host)


# ── 6차 보안 재검토 회귀: 자격 회수 의무는 그 자격이 쓰일 수 있는 동안 들고, 승격과 같은 쓰기에 적고, 끊겨도 이어받는다 ──


@pytest.mark.asyncio
async def test_a_credential_chat_cannot_speak_of_is_let_go_once_its_lifetime_is_over(tmp_path, monkeypatch):
    """Chat 이 자격 하나를 어떻게 됐다고 말하지 못하면, 그 자격이 아직 쓰일 수 있는 동안만 들고 다시 묻는다. 받은 수명이
    지난 자격은 Chat 이 세션으로 바꿔 주지 않으므로 한 번 물은 뒤 내려놓고 더 묻지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        await w.host.stop()
        lifetime_over = int(time.time()) - cp.CREDENTIAL_TTL_S - 3600
        w.host.store.add_credential_withdrawal("id-issued-long-ago", client_jkt="an-old-device", now=lifetime_over)
        w.host.store.add_credential_withdrawal("id-issued-just-now", client_jkt="a-new-device")
        asked: list[str] = []

        def cannot_say(credential_id: str) -> dict[str, Any]:
            asked.append(credential_id)
            raise ConnectError(404, "not_found", "Not found")  # 자격 하나를 거두는 길이 없는 옛 Chat

        bridge = bridge_for_restart(w)
        chat_over_http(w, monkeypatch, bridge, credential_answer=cannot_say)
        again = ConnectManager(connect_dir=w.host.store.connect_dir, engine=bridge, revocation_flush_interval_s=0.1)
        try:
            await again.start()
            async with asyncio.timeout(15):
                while asked.count("id-issued-just-now") < 3:
                    await asyncio.sleep(0.02)

            assert asked.count("id-issued-long-ago") == 1
            assert [e["credential_id"] for e in again.store.list_credential_withdrawals()] == ["id-issued-just-now"]
            assert again.host_runner.has_orphan_engine_client_ids() is True
        finally:
            await again.stop()
            again.close()


@pytest.mark.asyncio
async def test_a_device_promoted_while_chat_is_unclear_has_the_withdrawal_on_disk_with_its_approval(tmp_path, monkeypatch):
    """사람이 승인한 기기의 끊긴 요청을 되돌리며 Chat 에 묻는 사이 그 기기 키로 연 터널이 인증을 마쳐 승인으로 올라갔고,
    Chat 은 그 자격을 어떻게 됐다고 말하지 못했다. 승인이 디스크에 적힌 바로 그때 꺼져도 그 자격을 거둘 의무가 남아 있다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        assert await ask(w.laptop, host_id) == "approval_required"
        on_screen = w.host.list_approvals()["approvals"][0]["approval_id"]
        asked, answer = threading.Event(), threading.Event()
        cannot_say = held_until(asked, answer, lambda _credential_id: {"ok": True, "kind": "credential"})
        chat_over_http(w, monkeypatch, credential_answer=cannot_say)
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the answer is on its way", w.laptop.redeem_pairing_code(shown["link"])
        )
        on_disk_at_the_crash: list[dict[str, Any]] = []
        promote = w.host.store.promote_provisional_client

        def promote_and_crash_right_after(**kwargs: Any) -> dict[str, Any]:
            row = promote(**kwargs)
            elsewhere = ConnectStore(w.host.store.connect_dir)  # 여기서 꺼졌다면 다음에 켜진 호스트가 읽을 디스크
            try:
                on_disk_at_the_crash.append(
                    {
                        "approved": elsewhere.is_client_approved(kwargs["client_jkt"]),
                        "withdrawals": [e["credential_id"] for e in elsewhere.list_credential_withdrawals()],
                    }
                )
            finally:
                elsewhere.close()
            return row

        try:
            w.host.approve_request(on_screen)
            request.cancel()
            assert await asyncio.to_thread(asked.wait, 30)
            # 되돌리기가 Chat 의 답을 기다리는 사이 그 기기 키로 연 터널이 인증을 마쳤다(호스트가 터널 인증 끝에 부르는 확인)
            assert w.host.host_runner._confirm_provisional_via_tunnel(laptop_jkt) is True
            monkeypatch.setattr(w.host.store, "promote_provisional_client", promote_and_crash_right_after)
            answer.set()
            await finished(*at_the_host, request)

            assert on_disk_at_the_crash == [{"approved": True, "withdrawals": ["id-cred-1"]}]
            assert w.approved() == ["Travel Laptop"]
            assert w.host.host_runner.has_orphan_engine_client_ids() is True
        finally:
            answer.set()
            await finished(request, *at_the_host)


@pytest.mark.asyncio
@pytest.mark.parametrize("chat", ["numbers its credentials", "gives only a client id"])
async def test_a_credential_that_never_left_the_host_is_withdrawn_though_the_tunnel_confirmed_the_device_first(
    tmp_path, monkeypatch, chat
):
    """같은 기기 키로 연 터널이 먼저 인증을 마쳐 그 기기는 승인됐지만, 이번 요청의 답은 Relay 로 나가지 못한 채 끊겼다. 그
    답에 든 자격은 이 호스트 밖으로 나간 적이 없으니 승인은 두고 그 자격만 거둔다. 자격 번호를 주지 않는 옛 Chat 이면 그
    요청이 받은 client id 를 끊는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        w.host._revocation_flush_interval_s = 0.25
        _, _, host_id = w.host.store.get_or_create_device_key()
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        cut_off: list[str] = []
        if chat == "gives only a client id":
            mint, revoke = w.chat.mint, w.host.engine._revoke_client_fn

            async def old_chat_mint(label: str, role: str, ttl_seconds: int, *, device_thumbprint: str) -> dict[str, Any]:
                issued = await mint(label, role, ttl_seconds, device_thumbprint=device_thumbprint)
                issued.pop("credentialId")
                return {**issued, "clientId": f"client-{w.chat.issued}"}

            async def recorded_revoke(target: str) -> bool:
                cut_off.append(target)
                return await revoke(target)

            monkeypatch.setattr(w.host.engine, "_mint_credential_fn", old_chat_mint)
            monkeypatch.setattr(w.host.engine, "_revoke_client_fn", recorded_revoke)
        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "the host sends the answer", w.laptop.redeem_pairing_code(shown["link"])
        )
        try:
            assert w.host.host_runner._confirm_provisional_via_tunnel(laptop_jkt) is True
            request.cancel()
            await finished(*at_the_host, request)
            await until_tidy(w.host)

            assert w.approved() == ["Travel Laptop"]
            assert w.host.store.list_credential_withdrawals() == []
            if chat == "numbers its credentials":
                assert w.chat.credentials == {}
            else:
                assert cut_off == ["client-1"]
            assert await ask(w.laptop, host_id) == "connected"
        finally:
            if not request.done():
                request.cancel()
            await finished(request, *at_the_host)


@pytest.mark.asyncio
@pytest.mark.parametrize("cut_while", ["Chat is asked to take the credential back", "Chat is asked to cut the device off"])
async def test_a_cleanup_cut_short_after_the_credential_is_made_is_finished_by_the_retry_loop(
    tmp_path, monkeypatch, cut_while
):
    """Chat 이 자격을 만드는 사이 코드가 닫혀 호스트가 그 자격을 거두거나 기기를 끊는 중에 새 기기가 요청을 끊었다. 정리가
    중간에 끊겨도 남은 일은 재시도 루프가 이어받아 끝낸다. 다음 사건이나 재시작을 기다리지 않는다."""
    async with connect_world(tmp_path, monkeypatch) as w:
        w.host._revocation_flush_interval_s = 0.25
        cut_here = asyncio.Event()
        calls = 0

        async def hangs_the_first_time(answer: Callable[[], Any]) -> Any:
            nonlocal calls
            calls += 1
            if calls == 1:
                cut_here.set()
                async with asyncio.timeout(30):
                    await asyncio.Event().wait()  # 끊길 때까지 답하지 않는다
            return await answer()

        if cut_while == "Chat is asked to take the credential back":
            take_back = w.host.engine.withdraw_credential
            w.host.engine.withdraw_credential = lambda credential_id: hangs_the_first_time(lambda: take_back(credential_id))
        else:
            mint, cut_off = w.chat.mint, w.host.engine._revoke_client_fn

            async def mint_without_a_number(label: str, role: str, ttl_seconds: int, *, device_thumbprint: str) -> dict[str, Any]:
                issued = await mint(label, role, ttl_seconds, device_thumbprint=device_thumbprint)
                issued.pop("credentialId")  # 자격 번호를 주지 않는 Chat 이면 호스트는 기기 전체를 끊는다
                return issued

            monkeypatch.setattr(w.host.engine, "_mint_credential_fn", mint_without_a_number)
            monkeypatch.setattr(
                w.host.engine, "_revoke_client_fn", lambda thumbprint: hangs_the_first_time(lambda: cut_off(thumbprint))
            )

        shown = await w.host.create_pairing_code()
        request, at_the_host = await hold_answer(
            w, monkeypatch, "Chat makes the credential", w.laptop.redeem_pairing_code(shown["link"])
        )
        try:
            w.host.cancel_pairing_code(shown["id"])
            w.chat.ready.set()
            async with asyncio.timeout(30):
                await cut_here.wait()
            request.cancel()
            await finished(*at_the_host, request)
            await until_tidy(w.host)

            assert calls == 2
            assert w.chat.credentials == {}
            assert w.host.list_clients() == {"clients": [], "revoking": []}
            assert w.host.store.list_credential_withdrawals() == []
        finally:
            w.chat.ready.set()
            if not request.done():
                request.cancel()
            await finished(request, *at_the_host)


@pytest.mark.asyncio
async def test_stale_create_pairing_code_never_overwrites_a_newer_code_and_close_reason_is_not_echoed(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from websockets.exceptions import ConnectionClosed
    from websockets.frames import Close
    from backend import connect_client

    mgr = ConnectManager(connect_dir=tmp_path / "connect")
    try:
        mgr.store.update_settings({"host_enabled": True})
        first_entered = asyncio.Event()
        release_first = asyncio.Event()
        calls = 0

        async def gated_token(*a, **kw):
            nonlocal calls
            calls += 1
            if calls == 1:
                first_entered.set()
                await release_first.wait()
            return "tok"

        monkeypatch.setattr(mgr, "_require_access_token", gated_token)
        monkeypatch.setattr(mgr.engine, "ensure_code_pairing_supported", AsyncMock(return_value=None))
        monkeypatch.setattr(mgr.host_runner, "retry_now", lambda: None)

        task1 = asyncio.create_task(mgr.create_pairing_code())
        await first_entered.wait()
        task2 = asyncio.create_task(mgr.create_pairing_code())
        await asyncio.sleep(0.02)
        release_first.set()
        res2 = await task2
        with pytest.raises(ConnectError) as exc_info:
            await task1
        assert exc_info.value.code == "pairing_code_superseded"
        assert mgr.get_pairing_code(res2["id"])["status"] == "waiting"
        assert mgr.host_runner.pairing.shows(res2["code"].replace("-", ""))

        # Turning off host_enabled during ensure_code_pairing_supported must refuse without opening a new code.
        mgr.cancel_pairing_code(res2["id"])

        async def disable_during_engine(*a, **kw):
            mgr.store.update_settings({"host_enabled": False})

        monkeypatch.setattr(mgr.engine, "ensure_code_pairing_supported", disable_during_engine)
        with pytest.raises(ConnectError) as dis_exc:
            await mgr.create_pairing_code()
        assert dis_exc.value.code == "host_disabled"
        assert mgr.host_runner.pairing.active_offer() is None
    finally:
        await mgr.stop()

    # Attempt #5 (MAX_ATTEMPTS) must stay 'waiting' while scrypt is still checking, not prematurely report 'locked'.
    from backend import connect_pairing

    desk = connect_pairing.PairingDesk()
    opened = desk.open("dev_" + "c" * 26)
    clean_code = opened["code"].replace("-", "")
    offer = desk.active_offer()
    offer.attempts = connect_pairing.MAX_ATTEMPTS - 1
    in_scrypt = asyncio.Event()
    finish_scrypt = asyncio.Event()
    real_work = desk._worker.work_out

    async def paused_work(*a, **kw):
        in_scrypt.set()
        await finish_scrypt.wait()
        return await real_work(*a, **kw)

    monkeypatch.setattr(desk._worker, "work_out", paused_work)
    tags = connect_pairing.pairing_tags(
        clean_code,
        host_device_id="dev_" + "c" * 26,
        client_jkt="jkt_5",
        client_enc_pub="enc_5",
        requested_role="client",
        jti="jti_5",
    )
    proof = cp.ClientMintProofClaims(
        jti="jti_5",
        iat=int(time.time()),
        exp=int(time.time()) + 60,
        host_device_id="dev_" + "c" * 26,
        requested_role="client",
        client_jwk={},
        client_jkt="jkt_5",
        client_enc_pub="enc_5",
        pairing_proof=tags.client,
    )
    redeem_task = asyncio.create_task(desk.redeem(proof, client_label="Fifth Try Laptop"))
    await in_scrypt.wait()
    assert desk.status(opened["id"])["status"] == "waiting"
    finish_scrypt.set()
    assert await redeem_task == tags.host
    desk.paired("jkt_5")
    assert desk.status(opened["id"])["status"] == "paired"

    # Relay WebSocket close reason text must never be echoed into API ConnectError bodies (D725).
    _, host_pub, host_id = ConnectStore(tmp_path / "host-connect").get_or_create_device_key()
    tunnel = connect_client._ClientRelayTunnel(
        relay_url="https://connect.nablanous.com",
        host_device_id=host_id,
        host_public_key_ed25519=host_pub,
        store=ConnectStore(tmp_path / "client-connect"),
        get_access_token=AsyncMock(return_value="tok"),
    )

    class _ClosingWs:
        async def send(self, *a):
            pass

        async def recv(self):
            raise ConnectionClosed(Close(1008, "oauth_error:secret_relay_text_9988"), None)

        async def close(self):
            pass

    monkeypatch.setattr(connect_client, "_WsConnectNoRedirects", AsyncMock(return_value=_ClosingWs()))
    with pytest.raises(ConnectError) as closed_exc:
        await tunnel.ensure_connected()
    assert closed_exc.value.code == "tunnel_handshake_closed"
    assert "secret_relay_text_9988" not in json.dumps(closed_exc.value.body())


@pytest.mark.asyncio
async def test_create_pairing_code_disconnect_epochs_shielded_refresh_and_fifth_retry_delivery(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from backend import connect_pairing

    mgr = ConnectManager(connect_dir=tmp_path / "connect-create-edge")
    try:
        relay_url = mgr.store.get_settings()["relay_url"]
        mgr.store.update_settings({"host_enabled": True})
        mgr.store.save_auth(
            relay_url,
            {
                "access_token": "at_old_1",
                "refresh_token": "rt_old_1",
                "expires_at": int(time.time()) + 10,
                "account": {"user_id": "u_edge", "email": "edge@example.com"},
                "auth_mode": "supabase",
                "relay_url": relay_url,
            },
        )
        monkeypatch.setattr(mgr.engine, "ensure_code_pairing_supported", AsyncMock(return_value=None))
        monkeypatch.setattr(mgr.host_runner, "retry_now", lambda: None)

        refresh_entered = threading.Event()
        release_refresh = threading.Event()

        class _FakeRefreshResp:
            status_code = 200

            @staticmethod
            def json():
                return {
                    "access_token": "at_rotated_2",
                    "refresh_token": "rt_rotated_2",
                    "expires_at": int(time.time()) + 3600,
                }

        class _FakeRelayHttp:
            async def post(self, url, **kw):
                assert url.endswith("/v1/auth/refresh")
                refresh_entered.set()
                await asyncio.to_thread(release_refresh.wait, 10.0)
                return _FakeRefreshResp()

        @asynccontextmanager
        async def fake_relay_client():
            yield _FakeRelayHttp()

        monkeypatch.setattr(mgr, "_relay_client", fake_relay_client)

        api_port = _free_port()
        api_app = FastAPI()
        api_app.state.connect_manager = mgr

        @api_app.middleware("http")
        async def _session_auth(req, call_next):
            req.state.nabla_auth = {"kind": "session", "session": "here"}
            return await call_next(req)

        api_app.include_router(connect_api.router, prefix="/api")

        with _LiveUvicorn(api_app, api_port):
            # 1) Browser aborts POST /api/connect/pairing-codes mid-refresh: no code opens, yet rotated token is saved.
            async with httpx.AsyncClient(timeout=30.0) as browser:
                req_task = asyncio.create_task(
                    browser.post(f"http://127.0.0.1:{api_port}/api/connect/pairing-codes")
                )
                assert await asyncio.to_thread(refresh_entered.wait, 10.0)
                req_task.cancel()
                await asyncio.gather(req_task, return_exceptions=True)
            await asyncio.sleep(0.08)
            release_refresh.set()
            async with asyncio.timeout(10.0):
                while mgr._refresh_tasks:
                    await asyncio.sleep(0.02)
            await asyncio.sleep(0.05)

            assert mgr.host_runner.pairing.active_offer() is None
            saved_auth = mgr.store.load_auth(relay_url)
            assert saved_auth is not None
            assert saved_auth["access_token"] == "at_rotated_2"
            assert saved_auth["refresh_token"] == "rt_rotated_2"

            # 2) Browser aborts POST /api/connect/pairing-codes while engine check awaits: no code opens.
            engine_entered = threading.Event()
            release_engine = threading.Event()

            async def held_engine(*a, **kw):
                engine_entered.set()
                await asyncio.to_thread(release_engine.wait, 10.0)

            monkeypatch.setattr(mgr.engine, "ensure_code_pairing_supported", held_engine)
            async with httpx.AsyncClient(timeout=30.0) as browser:
                req_task2 = asyncio.create_task(
                    browser.post(f"http://127.0.0.1:{api_port}/api/connect/pairing-codes")
                )
                assert await asyncio.to_thread(engine_entered.wait, 10.0)
                req_task2.cancel()
                await asyncio.gather(req_task2, return_exceptions=True)
            await asyncio.sleep(0.08)
            release_engine.set()
            await asyncio.sleep(0.05)
            assert mgr.host_runner.pairing.active_offer() is None

            # 2b) Browser aborts POST /api/connect/auth/poll while relay poll is awaiting: server does not save auth.
            mgr.store.clear_auth(relay_url)
            poll_entered = threading.Event()
            release_poll = threading.Event()

            class _FakePollResp:
                status_code = 200

                @staticmethod
                def json():
                    return {
                        "access_token": "at_should_not_save",
                        "refresh_token": "rt_should_not_save",
                        "expires_at": int(time.time()) + 3600,
                        "account": {"user_id": "u_edge", "email": "edge@example.com"},
                    }

            class _FakePollHttp:
                async def post(self, url, **kw):
                    assert url.endswith("/v1/auth/poll")
                    poll_entered.set()
                    await asyncio.to_thread(release_poll.wait, 10.0)
                    return _FakePollResp()

            @asynccontextmanager
            async def fake_poll_client():
                yield _FakePollHttp()

            monkeypatch.setattr(mgr, "_relay_client", fake_poll_client)
            monkeypatch.setattr(mgr, "_detect_relay_auth_mode", AsyncMock(return_value="supabase"))
            from backend.connect_client import _PendingPkceLogin

            mgr._pending_logins["login_drop_1"] = _PendingPkceLogin(
                login_id="login_drop_1",
                poll_token="pt_1",
                code_verifier="cv_1",
                relay_url=relay_url,
                expires_at=time.monotonic() + 300.0,
                stop_epoch=mgr._stop_epoch,
                logout_epoch=mgr._logout_epoch,
            )
            async with httpx.AsyncClient(timeout=30.0) as browser:
                poll_req = asyncio.create_task(
                    browser.post(
                        f"http://127.0.0.1:{api_port}/api/connect/auth/poll",
                        json={"login_id": "login_drop_1"},
                    )
                )
                assert await asyncio.to_thread(poll_entered.wait, 10.0)
                poll_req.cancel()
                await asyncio.gather(poll_req, return_exceptions=True)
            await asyncio.sleep(0.08)
            release_poll.set()
            await asyncio.sleep(0.08)
            assert mgr.store.load_auth(relay_url) is None
            mgr.store.save_auth(
                relay_url,
                {
                    "access_token": "at_rotated_2",
                    "refresh_token": "rt_rotated_2",
                    "expires_at": int(time.time()) + 3600,
                    "account": {"user_id": "u_edge", "email": "edge@example.com"},
                    "auth_mode": "supabase",
                    "relay_url": relay_url,
                },
            )

        # 3) A completed logout (count back to 0, _logout_epoch incremented) during engine check refuses with 401.
        async def logout_and_resign_during_engine(*a, **kw):
            mgr._logout_epoch += 1

        monkeypatch.setattr(mgr.engine, "ensure_code_pairing_supported", logout_and_resign_during_engine)
        with pytest.raises(ConnectError) as out_exc:
            await mgr.create_pairing_code()
        assert out_exc.value.status == 401 and out_exc.value.code == "not_signed_in"
        assert mgr.host_runner.pairing.active_offer() is None

        # 4) A completed stop (_stop_epoch incremented, count back to 0) during engine check refuses with 503.
        async def stop_cycle_during_engine(*a, **kw):
            mgr._stop_epoch += 1

        monkeypatch.setattr(mgr.engine, "ensure_code_pairing_supported", stop_cycle_during_engine)
        with pytest.raises(ConnectError) as stop_exc:
            await mgr.create_pairing_code()
        assert stop_exc.value.status == 503 and stop_exc.value.code == "connect_shutting_down"
        assert mgr.host_runner.pairing.active_offer() is None

        # 4b) Calling mgr.stop() while _refresh_auth_if_possible is awaiting converts task cancel into 503 (not CancelledError/500).
        mgr.store.save_auth(
            relay_url,
            {
                "access_token": "at_expiring",
                "refresh_token": "rt_expiring",
                "expires_at": int(time.time()) + 5,
                "account": {"user_id": "u_edge", "email": "edge@example.com"},
                "auth_mode": "supabase",
                "relay_url": relay_url,
            },
        )
        in_stop_refresh = asyncio.Event()

        class _NeverEndingHttp:
            async def post(self, url, **kw):
                in_stop_refresh.set()
                await asyncio.Event().wait()

        @asynccontextmanager
        async def never_ending_client():
            yield _NeverEndingHttp()

        monkeypatch.setattr(mgr, "_relay_client", never_ending_client)
        monkeypatch.setattr(mgr.engine, "ensure_code_pairing_supported", AsyncMock(return_value=None))
        live_create = asyncio.create_task(mgr.create_pairing_code())
        await asyncio.wait_for(in_stop_refresh.wait(), timeout=5.0)
        await mgr.stop()
        with pytest.raises(ConnectError) as shutdown_exc:
            await live_create
        assert shutdown_exc.value.status == 503 and shutdown_exc.value.code == "connect_shutting_down"
    finally:
        await mgr.stop()


@pytest.mark.asyncio
async def test_fifth_retry_keeps_waiting_status_during_delivery(tmp_path, monkeypatch):
    from backend import connect_pairing

    # 5) A bound device's 5th retry stays 'waiting' while delivery is in progress, then becomes 'paired' or 'expired'.
    desk = connect_pairing.PairingDesk()
    host_dev = "dev_" + "d" * 26
    opened = desk.open(host_dev)
    clean_code = opened["code"].replace("-", "")

    def make_proof(jti: str) -> tuple[cp.ClientMintProofClaims, str]:
        tags = connect_pairing.pairing_tags(
            clean_code,
            host_device_id=host_dev,
            client_jkt="jkt_bound",
            client_enc_pub="enc_bound",
            requested_role="client",
            jti=jti,
        )
        return (
            cp.ClientMintProofClaims(
                jti=jti,
                iat=int(time.time()),
                exp=int(time.time()) + 60,
                host_device_id=host_dev,
                requested_role="client",
                client_jwk={},
                client_jkt="jkt_bound",
                client_enc_pub="enc_bound",
                pairing_proof=tags.client,
            ),
            tags.host,
        )

    p1, h1 = make_proof("jti_bound_1")
    assert await desk.redeem(p1, client_label="Bound Laptop") == h1
    offer = desk.active_offer()
    assert offer is not None and offer.client_jkt == "jkt_bound" and offer.attempts == 0

    offer.attempts = connect_pairing.MAX_ATTEMPTS - 1
    p5, h5 = make_proof("jti_bound_5")
    with desk.delivering(offer):
        assert await desk.redeem(p5, client_label="Bound Laptop") == h5
        assert offer.attempts == connect_pairing.MAX_ATTEMPTS
        assert desk.status(opened["id"])["status"] == "waiting"
    assert desk.status(opened["id"])["status"] == "expired"

    with desk.delivering(offer):
        assert desk.status(opened["id"])["status"] == "waiting"
        desk.paired("jkt_bound")
        assert desk.status(opened["id"])["status"] == "paired"

    # 6) Real HostTunnelRunner 5th-retry mint keeps status == 'waiting' while mint_response is in flight, then 'paired'.
    async with connect_world(tmp_path / "fifth-live", monkeypatch) as w:
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown = await w.host.create_pairing_code()
        live_offer = w.host.host_runner.pairing.active_offer()
        assert live_offer is not None
        live_offer.client_jkt = laptop_jkt
        live_offer.client_label = "Travel Laptop"
        live_offer.attempts = connect_pairing.MAX_ATTEMPTS - 1

        tunnel5 = w.host.host_runner._ws
        real_send5 = tunnel5.send
        send_held5 = asyncio.Event()
        release_send5 = asyncio.Event()

        async def paused_mint_send(message):
            if not send_held5.is_set() and isinstance(message, str) and "mint_response" in message:
                send_held5.set()
                await release_send5.wait()
            await real_send5(message)

        monkeypatch.setattr(tunnel5, "send", paused_mint_send)
        req5 = asyncio.create_task(w.laptop.redeem_pairing_code(shown["link"]))
        await asyncio.wait_for(send_held5.wait(), timeout=15.0)
        assert live_offer.attempts == connect_pairing.MAX_ATTEMPTS
        assert w.host.get_pairing_code(shown["id"])["status"] == "waiting"
        release_send5.set()
        assert (await req5)["status"] == "connected"
        assert w.host.get_pairing_code(shown["id"])["status"] == "paired"


@pytest.mark.asyncio
async def test_live_two_host_regression_matrix_and_abort_allowlist(tmp_path, monkeypatch):
    from backend import connect_pairing

    # 7) Table-driven live two-host regression matrix across the full class of per-host Relay, key,
    #    proof, cryptographic, and transport errors (no connect_device mock), plus abort-allowlist checks.
    from backend.connect_client import LocalDeviceProxy
    from backend.connect_relay import app as relay_app_mod
    from backend.connect_relay.broker import HostOfflineError, RelayBroker

    real_mint_limit = relay_app_mod.MINT_RATE_LIMIT_PER_MIN
    monkeypatch.setattr(relay_app_mod, "MINT_RATE_LIMIT_PER_MIN", 1000)
    async with connect_world(tmp_path / "live-two-host-matrix", monkeypatch) as w:
        await w.tablet.update_settings({"host_enabled": True})
        assert await w.tablet.host_runner.wait_connected(timeout=30.0)
        _, real_host_pub_b64, real_host_id = w.host.store.get_or_create_device_key()
        bad_priv, _, bad_host_id = w.tablet.store.get_or_create_device_key()

        real_locator = connect_pairing.locator
        real_fetch_devs = w.laptop._fetch_relay_devices
        real_relay_client = w.laptop._relay_client
        real_req_mint = RelayBroker.request_mint
        real_process_mint = w.tablet.host_runner.process_mint_assertion
        real_handle_mint = w.tablet.host_runner._handle_mint_request
        real_proxy_start = LocalDeviceProxy.start
        real_select_transport = LocalDeviceProxy.select_transport

        active_case: dict[str, Any] = {"mode": None, "clean_code": "", "bad_mint_statuses": []}

        async def matrix_fetch_devs(r_url: str, tok: str):
            mode = active_case["mode"]
            if mode == "acct_rate_limited" and active_case.get("in_connect_device"):
                raise ConnectError(429, "rate_limited", "Too many attempts. Wait a minute, then try again.")
            if mode == "acct_device_not_found" and active_case.get("in_connect_device"):
                raise ConnectError(404, "device_not_found", "Account-wide device_not_found")
            if mode in ("acct_email_not_allowed", "acct_entitlement_required") and active_case.get("in_connect_device"):
                code = mode.removeprefix("acct_")
                raise ConnectError(403, code, f"Account-wide {code}")
            devs = await real_fetch_devs(r_url, tok)
            bad_rows = [dict(d) for d in devs if d.get("device_id") == bad_host_id]
            rest_rows = [dict(d) for d in devs if d.get("device_id") != bad_host_id]
            if bad_rows:
                if mode == "missing_host_key":
                    bad_rows[0]["public_key_ed25519"] = ""
                elif mode == "invalid_host_key":
                    bad_rows[0]["public_key_ed25519"] = "not-valid-b64!!!"
                elif mode == "host_key_mismatch":
                    bad_rows[0]["public_key_ed25519"] = real_host_pub_b64
            return [*bad_rows, *rest_rows]

        @asynccontextmanager
        async def matrix_relay_client(**ckw):
            async with real_relay_client(**ckw) as inner:
                mode = active_case["mode"]

                class _MatrixHttp:
                    async def get(self, url, **gkw):
                        return await inner.get(url, **gkw)

                    async def post(self, url, **pkw):
                        if f"/v1/devices/{bad_host_id}/mint" in url or f"/v1/devices/{bad_host_id}%2F" in url:
                            if mode == "device_not_found":
                                return httpx.Response(404, json={"detail": "device_not_found"})
                            if mode == "mint_failed":
                                return httpx.Response(502, json={"detail": "unexpected_gateway_failure"})
                            if mode == "invalid_mint_response":
                                return httpx.Response(200, json={"status": "unexpected_status"})
                            if mode == "relay_unreachable":
                                raise httpx.ReadTimeout("Simulated per-host /mint read timeout")
                            res_bad = await inner.post(url, **pkw)
                            active_case["bad_mint_statuses"].append(res_bad.status_code)
                            return res_bad
                        return await inner.post(url, **pkw)

                yield _MatrixHttp()

        async def matrix_req_mint(self_broker, *, host_device_id: str, **mkw):
            mode = active_case["mode"]
            if host_device_id == bad_host_id:
                if mode == "host_offline":
                    raise HostOfflineError("simulated offline host")
                if mode == "mint_timeout":
                    mkw.pop("timeout_s", None)
                    return await real_req_mint(self_broker, host_device_id=host_device_id, timeout_s=0.12, **mkw)
            return await real_req_mint(self_broker, host_device_id=host_device_id, **mkw)

        async def matrix_handle_mint(*, req_id: str, assertion: str, relay_url: str, owner_user_id: str, unchanged):
            if active_case["mode"] == "mint_timeout":
                return None
            return await real_handle_mint(
                req_id=req_id,
                assertion=assertion,
                relay_url=relay_url,
                owner_user_id=owner_user_id,
                unchanged=unchanged,
            )

        async def matrix_process_mint(assertion: str, *, relay_url: str, owner_user_id: str, unchanged, req_id: str | None = None):
            mode = active_case["mode"]
            if mode == "pairing_code_rejected":
                return await real_process_mint(assertion, relay_url=relay_url, owner_user_id=owner_user_id, req_id=req_id, unchanged=unchanged)
            if mode == "invalid_host_response":
                return {"status": "bogus"}
            if mode == "approval_required_downgrade":
                return {
                    "status": "approval_required",
                    "approval_id": "apr_old",
                    "verification_code": "123-456",
                    "expires_at": int(time.time()) + 60,
                }
            if mode in (
                "invalid_host_mint_signature",
                "mint_decryption_failed",
                "low_order_x25519_pub",
                "non_ascii_aad_jti",
                "pairing_host_not_verified",
                "incomplete_credential",
                "client_not_approved_downgrade",
                "proxy_start_runtime_error",
                "tunnel_handshake_closed",
                "relay_tunnel_failed",
                "direct_unreachable",
                "direct_tls_required",
                "relay_unavailable",
                "proxy_stopped",
            ):
                claims = await w.tablet.host_runner._verify_mint_assertion_with_jwks(
                    assertion,
                    relay_url=relay_url,
                    host_device_id=bad_host_id,
                    owner_user_id=owner_user_id,
                )
                jti = str(claims["jti"])
                client_jkt = str(claims["client_jkt"])
                client_enc_pub = str(claims["client_enc_pub"])
                client_proof = cp.verify_client_mint_proof(
                    str(claims["client_mint_proof"]),
                    expected_host_device_id=bad_host_id,
                    expected_client_jwk=claims["client_jwk"],
                    expected_client_jkt=client_jkt,
                )
                tags = connect_pairing.pairing_tags(
                    active_case["clean_code"],
                    host_device_id=bad_host_id,
                    client_jkt=client_jkt,
                    client_enc_pub=client_enc_pub,
                    requested_role="client",
                    jti=client_proof.jti,
                )
                payload = {
                    "credential": "" if mode == "incomplete_credential" else "cred_synth_matrix",
                    "environment_id": ENV_ID,
                    "expires_at": "",
                    "host_label": "Tablet",
                    "pairing_proof": "" if mode == "pairing_host_not_verified" else tags.host,
                }
                env = cp.encrypt_mint_credential(
                    payload,
                    client_enc_pub,
                    host_device_id=bad_host_id,
                    client_jkt=client_jkt,
                    aad_jti=jti,
                )
                if mode == "mint_decryption_failed":
                    raw_ct = bytearray(cp.b64url_decode(env["ciphertext"]))
                    raw_ct[0] ^= 0xFF
                    env["ciphertext"] = cp.b64url_encode(bytes(raw_ct))
                elif mode == "low_order_x25519_pub":
                    env["host_ephemeral_pub"] = cp.b64url_encode(b"\x00" * 32)
                eff_aad_jti = "비ASCII-jti-한글" if mode == "non_ascii_aad_jti" else jti
                env["aad_jti"] = eff_aad_jti
                sig = cp.sign_host_mint_response(
                    bad_priv,
                    host_device_id=bad_host_id,
                    client_jkt=client_jkt,
                    aad_jti=eff_aad_jti,
                    host_ephemeral_pub=env["host_ephemeral_pub"],
                    nonce=env["nonce"],
                    ciphertext=env["ciphertext"],
                )
                if mode == "invalid_host_mint_signature":
                    raw_sig = bytearray(cp.b64url_decode(sig))
                    raw_sig[0] ^= 0xFF
                    sig = cp.b64url_encode(bytes(raw_sig))
                return {"status": "minted", **env, "host_signature": sig}
            return await real_process_mint(assertion, relay_url=relay_url, owner_user_id=owner_user_id, req_id=req_id, unchanged=unchanged)

        async def matrix_proxy_start(self_proxy: LocalDeviceProxy):
            if self_proxy.device_id == bad_host_id and active_case["mode"] == "proxy_start_runtime_error":
                raise RuntimeError("simulated local uvicorn startup failure")
            return await real_proxy_start(self_proxy)

        async def matrix_select_transport(self_proxy: LocalDeviceProxy, *, force_direct_probe: bool = False):
            mode = active_case["mode"]
            if self_proxy.device_id == bad_host_id:
                if mode == "tunnel_handshake_closed":
                    raise ConnectError(502, "tunnel_handshake_closed", "Relay tunnel closed during handshake")
                if mode == "relay_tunnel_failed":
                    raise cp.HandshakeError("simulated malformed tunnel handshake", code="invalid_handshake")
                if mode in ("direct_unreachable", "direct_tls_required", "relay_unavailable", "proxy_stopped"):
                    st = 503 if mode in ("relay_unavailable", "proxy_stopped") else 502
                    raise ConnectError(st, mode, f"Simulated {mode}")
            return await real_select_transport(self_proxy, force_direct_probe=force_direct_probe)

        monkeypatch.setattr(w.laptop, "_fetch_relay_devices", matrix_fetch_devs)
        monkeypatch.setattr(w.laptop, "_relay_client", matrix_relay_client)
        monkeypatch.setattr(RelayBroker, "request_mint", matrix_req_mint)
        monkeypatch.setattr(w.tablet.host_runner, "_handle_mint_request", matrix_handle_mint)
        monkeypatch.setattr(w.tablet.host_runner, "process_mint_assertion", matrix_process_mint)
        monkeypatch.setattr(LocalDeviceProxy, "start", matrix_proxy_start)
        monkeypatch.setattr(LocalDeviceProxy, "select_transport", matrix_select_transport)

        # (mode, expected_explicit_link_error_code)
        per_host_cases = [
            ("pairing_code_rejected", "pairing_code_rejected"),
            ("approval_required_downgrade", "pairing_code_rejected"),
            ("host_offline", "host_offline"),
            ("mint_timeout", "mint_timeout"),
            ("invalid_host_response", "invalid_host_response"),
            ("rate_limited", "rate_limited"),
            ("device_not_found", "pairing_code_not_found"),
            ("mint_failed", "mint_failed"),
            ("invalid_mint_response", "invalid_mint_response"),
            ("relay_unreachable", "relay_unreachable"),
            ("missing_host_key", "missing_host_key"),
            ("invalid_host_key", "invalid_host_key"),
            ("host_key_mismatch", "host_key_mismatch"),
            ("invalid_host_mint_signature", "invalid_host_mint_signature"),
            ("mint_decryption_failed", "mint_decryption_failed"),
            ("low_order_x25519_pub", "mint_decryption_failed"),
            ("non_ascii_aad_jti", "mint_decryption_failed"),
            ("pairing_host_not_verified", "pairing_host_not_verified"),
            ("incomplete_credential", "incomplete_credential"),
            ("client_not_approved_downgrade", "pairing_code_rejected"),
            ("proxy_start_runtime_error", "proxy_start_failed"),
            ("tunnel_handshake_closed", "tunnel_handshake_closed"),
            ("relay_tunnel_failed", "relay_tunnel_failed"),
            ("direct_unreachable", "direct_unreachable"),
            ("direct_tls_required", "direct_tls_required"),
            ("relay_unavailable", "relay_unavailable"),
            ("proxy_stopped", "proxy_stopped"),
        ]

        for mode, expected_link_code in per_host_cases:
            shown_row = await w.host.create_pairing_code()
            clean_row = shown_row["code"].replace("-", "")
            active_case["mode"] = mode
            active_case["in_connect_device"] = False
            active_case["bad_mint_statuses"] = []
            monkeypatch.setattr(
                connect_pairing,
                "locator",
                lambda did, _c=shown_row["code"][0]: _c if did == bad_host_id else real_locator(did),
            )
            bad_open_row = connect_pairing.PairingDesk().open(bad_host_id)
            bad_link_row = bad_open_row["link"]
            bad_clean_row = bad_open_row["code"].replace("-", "")
            if mode == "rate_limited":
                # Deterministically prime bad_host_id's current-minute bucket right here, then assert both
                # the explicit link and the 8-char probe receive HTTP 429 from the live Relay.
                active_case["mode"] = "pairing_code_rejected"
                for _ in range(8):
                    await refused(
                        w.laptop.redeem_pairing_code(connect_pairing.PairingDesk().open(bad_host_id)["link"]),
                        "pairing_code_rejected",
                    )
                active_case["mode"] = "rate_limited"
                active_case["bad_mint_statuses"] = []
                active_case["clean_code"] = bad_clean_row
                monkeypatch.setattr(relay_app_mod, "MINT_RATE_LIMIT_PER_MIN", 8)
                await refused(w.laptop.redeem_pairing_code(bad_link_row), "rate_limited")
                active_case["clean_code"] = clean_row
                paired_row = await w.laptop.redeem_pairing_code(shown_row["code"])
                assert active_case["bad_mint_statuses"] == [429, 429]
                monkeypatch.setattr(relay_app_mod, "MINT_RATE_LIMIT_PER_MIN", 1000)
            else:
                # 7a) Explicit link naming bad_host_id returns its exact error as today.
                active_case["clean_code"] = bad_clean_row
                await refused(w.laptop.redeem_pairing_code(bad_link_row), expected_link_code)
                # 7b) Typed 8-char code moves past bad_host_id and pairs with real_host_id.
                active_case["clean_code"] = clean_row
                paired_row = await w.laptop.redeem_pairing_code(shown_row["code"])
            assert paired_row["status"] == "connected" and paired_row["device_id"] == real_host_id, mode
            await w.laptop.disconnect_device(real_host_id)

        # 7c) When the host that proved the code fails transport and a second colliding host has no code,
        #     the verified host's transport error wins instead of being masked by pairing_code_rejected.
        unmatched_code = connect_pairing.PairingDesk().open(real_host_id)["code"]
        active_case["mode"] = "tunnel_handshake_closed"
        active_case["clean_code"] = unmatched_code.replace("-", "")
        monkeypatch.setattr(
            connect_pairing,
            "locator",
            lambda did, _c=unmatched_code[0]: _c if did in (bad_host_id, real_host_id) else real_locator(did),
        )
        await refused(w.laptop.redeem_pairing_code(unmatched_code), "tunnel_handshake_closed")

        # 7d) Account-wide / local-worker abort outcomes still stop immediately without probing real_host_id.
        real_connect_device = w.laptop.connect_device
        probed_abort: list[str] = []

        async def tracking_connect_device(did: str, **dkw):
            probed_abort.append(did)
            active_case["in_connect_device"] = True
            return await real_connect_device(did, **dkw)

        monkeypatch.setattr(w.laptop, "connect_device", tracking_connect_device)
        for abort_mode, expected_abort in (
            ("acct_rate_limited", "rate_limited"),
            ("acct_device_not_found", "device_not_found"),
            ("acct_email_not_allowed", "email_not_allowed"),
            ("acct_entitlement_required", "entitlement_required"),
        ):
            shown_abort = await w.host.create_pairing_code()
            active_case["mode"] = abort_mode
            active_case["in_connect_device"] = False
            probed_abort.clear()
            monkeypatch.setattr(
                connect_pairing,
                "locator",
                lambda did, _c=shown_abort["code"][0]: _c if did == bad_host_id else real_locator(did),
            )
            await refused(w.laptop.redeem_pairing_code(shown_abort["code"]), expected_abort)
            assert probed_abort == [bad_host_id], abort_mode

        monkeypatch.setattr(connect_pairing, "locator", real_locator)
        monkeypatch.setattr(relay_app_mod, "MINT_RATE_LIMIT_PER_MIN", real_mint_limit)


@pytest.mark.asyncio
async def test_non_string_withdrawal_state_preserves_cleanup_safety(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    # 8) Non-string JSON `state` in credential withdrawal responses is treated as 'unknown' (no TypeError)
    #    and preserves pending revocation / withdrawal safety on a cancelled provisional pairing.
    from backend.connect_client import _read_credential_withdrawal

    for non_str_state in ({"nested": "withdrawn"}, ["withdrawn"], 123, True, None):
        parsed_w = _read_credential_withdrawal(
            {"ok": True, "kind": "credential", "credentialId": "cred_1", "state": non_str_state, "revoked": False},
            "cred_1",
        )
        assert parsed_w.outcome == "unknown"

    async with connect_world(tmp_path / "withdraw-non-str-state", monkeypatch) as w:
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown_cancel = await w.host.create_pairing_code()
        with monkeypatch.context() as m:
            m.setattr(
                w.host.engine,
                "withdraw_credential",
                AsyncMock(
                    side_effect=lambda cid: {
                        "ok": True,
                        "kind": "credential",
                        "credentialId": cid,
                        "state": {"unexpected": "object"},
                        "revoked": False,
                    }
                ),
            )
            redeem_task, at_host = await hold_answer(
                w,
                m,
                "the host sends the answer",
                w.laptop.redeem_pairing_code(shown_cancel["link"]),
            )
            redeem_task.cancel()
            await finished(
                redeem_task,
                *at_host,
                *w.host.host_runner._mint_tasks,
                *getattr(w.host.host_runner, "_draining_mint_tasks", ()),
                *w.host.host_runner._mint_cleanup_tasks,
            )
        assert laptop_jkt not in w.host.host_runner._provisional
        assert not w.host.store.is_client_approved(laptop_jkt)
        assert any(row.get("client_jkt") == laptop_jkt for row in w.host.store.list_credential_withdrawals())


@pytest.mark.asyncio
async def test_host_side_encrypt_or_missing_cred_failure_rolls_back_immediately(tmp_path, monkeypatch):
    # 9) Host-side payload assembly or encryption failure after Engine mint immediately withdraws the unused credential
    # without leaving pending device revocations or credential withdrawals behind.
    async with connect_world(tmp_path / "host-encrypt-fail-rollback", monkeypatch) as w:
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown_enc_fail = await w.host.create_pairing_code()
        with monkeypatch.context() as m:
            m.setattr(
                cp,
                "encrypt_mint_credential",
                lambda *a, **kw: (_ for _ in ()).throw(
                    cp.ProtocolError("simulated host encrypt failure", code="invalid_ecdh")
                ),
            )
            await refused(w.laptop.redeem_pairing_code(shown_enc_fail["link"]), "invalid_host_response")
            await finished(*w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)
        assert w.chat.credentials == {}
        assert not w.host.store.is_client_approved(laptop_jkt)
        assert w.host.store.list_credential_withdrawals() == []
        assert w.host.store.list_pending_revocations() == []

    async with connect_world(tmp_path / "host-missing-cred-rollback", monkeypatch) as w:
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        shown_missing_cred = await w.host.create_pairing_code()
        real_start_mint = w.host.engine.start_pairing_credential_future

        def mint_without_secret(*a, **kw):
            fut = real_start_mint(*a, **kw)
            wrapped = asyncio.get_running_loop().create_future()

            def _done(done_fut):
                if done_fut.cancelled():
                    wrapped.cancel()
                elif done_fut.exception() is not None:
                    wrapped.set_exception(done_fut.exception())
                else:
                    body = dict(done_fut.result())
                    body.pop("credential", None)
                    wrapped.set_result(body)

            fut.add_done_callback(_done)
            return wrapped

        with monkeypatch.context() as m:
            m.setattr(w.host.engine, "start_pairing_credential_future", mint_without_secret)
            await refused(w.laptop.redeem_pairing_code(shown_missing_cred["link"]), "invalid_host_response")
            await finished(*w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)
        assert w.chat.credentials == {}
        assert not w.host.store.is_client_approved(laptop_jkt)
        assert w.host.store.list_credential_withdrawals() == []
        assert w.host.store.list_pending_revocations() == []


@pytest.mark.asyncio
async def test_approved_client_id_only_offer_ended_and_cancel_withdrawal_race(tmp_path, monkeypatch):
    # 10) Already-approved device re-pairing via a code that ends mid-mint while an older Engine returns only clientId
    # (no credentialId) revokes that orphan clientId (even if cut short by cancellation and handed off to the retry loop)
    # leaving only the original credential in Engine while preserving device approval.
    async with connect_world(tmp_path / "approved-client-id-only-offer-ended", monkeypatch) as w:
        w.host._revocation_flush_interval_s = 0.25
        first_shown = await w.host.create_pairing_code()
        assert (await w.laptop.redeem_pairing_code(first_shown["link"]))["status"] == "connected"
        _, _, laptop_jkt = w.laptop.store.get_or_create_dpop_key()
        assert w.host.store.is_client_approved(laptop_jkt)
        assert w.chat.credentials == {laptop_jkt: ["cred-1"]}

        second_shown = await w.host.create_pairing_code()
        real_mint_fn = w.chat.mint
        real_revoke_fn = w.host.engine._revoke_client_fn
        client_id_to_cred: dict[str, tuple[str, str]] = {}
        revoke_calls = 0
        cut_revoke = asyncio.Event()

        async def mint_client_id_only(label: str, role: str, ttl_seconds: int, *, device_thumbprint: str) -> dict[str, Any]:
            issued = await real_mint_fn(label, role, ttl_seconds, device_thumbprint=device_thumbprint)
            issued.pop("credentialId", None)
            cid = f"legacy-cid-{issued['credential']}"
            issued["clientId"] = cid
            client_id_to_cred[cid] = (device_thumbprint, issued["credential"])
            return issued

        async def revoke_by_cid_or_jkt(target: str) -> bool:
            nonlocal revoke_calls
            revoke_calls += 1
            if revoke_calls == 1:
                cut_revoke.set()
                async with asyncio.timeout(30):
                    await asyncio.Event().wait()
            if target in client_id_to_cred:
                dev, cred = client_id_to_cred[target]
                kept = w.chat.credentials.get(dev, [])
                if cred in kept:
                    kept.remove(cred)
                return True
            return await real_revoke_fn(target)

        with monkeypatch.context() as m:
            m.setattr(w.host.engine, "_mint_credential_fn", mint_client_id_only)
            m.setattr(w.host.engine, "_revoke_client_fn", revoke_by_cid_or_jkt)
            redeem_req, at_host2 = await hold_answer(
                w,
                m,
                "Chat makes the credential",
                w.laptop.redeem_pairing_code(second_shown["link"]),
            )
            w.host.cancel_pairing_code(second_shown["id"])
            w.chat.ready.set()
            async with asyncio.timeout(15):
                await cut_revoke.wait()
            redeem_req.cancel()
            await finished(redeem_req, *at_host2, *w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)
            await until_tidy(w.host)
        assert revoke_calls == 2
        assert w.chat.credentials == {laptop_jkt: ["cred-1"]}
        assert w.host.store.is_client_approved(laptop_jkt)

        # 11) 미승인 기기의 전체 철회(to_thread / executor)가 취소되어 스레드가 아직 도는 동안
        #     재시도 루프와 같은 기기의 재연결이 동시에 진행되어도 첫 철회 스레드 완료 전에는 새 자격이 발급되지 않아
        #     늦게 끝난 첫 철회가 새 자격을 지우지 않는다.
        await w.host.revoke_client(laptop_jkt)
        await until_tidy(w.host)
        assert not w.host.store.is_client_approved(laptop_jkt)
        assert w.chat.credentials == {}

        first_thread_entered = threading.Event()
        release_first_thread = threading.Event()
        sync_revoke_calls = 0
        sync_lock = threading.Lock()

        async def mint_without_cred_id(label: str, role: str, ttl_seconds: int, *, device_thumbprint: str) -> dict[str, Any]:
            issued = await real_mint_fn(label, role, ttl_seconds, device_thumbprint=device_thumbprint)
            issued.pop("credentialId", None)
            return issued

        def mock_sync_secret_request(method: str, path: str, *, json_body: Any = None, **kw: Any) -> dict[str, Any]:
            nonlocal sync_revoke_calls
            assert method == "POST" and path == "/api/nabla/connect-clients/revoke"
            target_dev = str((json_body or {}).get("deviceThumbprint") or "")
            with sync_lock:
                sync_revoke_calls += 1
                call_no = sync_revoke_calls
            if call_no == 1:
                first_thread_entered.set()
                assert release_first_thread.wait(timeout=15.0)
            removed = bool(w.chat.credentials.pop(target_dev, None))
            return {"ok": True, "kind": "device", "revoked": removed}

        third_shown = await w.host.create_pairing_code()
        with monkeypatch.context() as m:
            m.setattr(w.host.engine, "_mint_credential_fn", mint_without_cred_id)
            m.setattr(w.host.engine, "_revoke_client_fn", None)
            m.setattr(w.host.engine, "_sync_secret_request", mock_sync_secret_request)
            redeem_req3, at_host3 = await hold_answer(
                w,
                m,
                "Chat makes the credential",
                w.laptop.redeem_pairing_code(third_shown["link"]),
            )
            w.host.cancel_pairing_code(third_shown["id"])
            w.chat.ready.set()
            await asyncio.to_thread(first_thread_entered.wait, 15.0)
            assert first_thread_entered.is_set()
            redeem_req3.cancel()
            await finished(redeem_req3, *at_host3, *w.host.host_runner._mint_tasks, *w.host.host_runner._mint_cleanup_tasks)
            # 첫 철회 스레드가 아직 끝맺지 못한 동안에는 in-flight 추적이 유지되고 대기 철회도 지워지지 않는다
            assert w.host.host_runner.has_in_flight_revokes(laptop_jkt)
            await asyncio.sleep(0.35)
            assert w.host.store.get_pending_revocation(laptop_jkt) is not None

            fourth_shown = await w.host.create_pairing_code()
            reconnect_task = asyncio.create_task(w.laptop.redeem_pairing_code(fourth_shown["link"]))
            await asyncio.sleep(0.15)
            release_first_thread.set()
            reconnected = await reconnect_task
            assert reconnected["status"] == "connected"
            await until_paired(w, fourth_shown["id"])
            await until_tidy(w.host)
        assert w.host.store.is_client_approved(laptop_jkt)
        assert len(w.chat.credentials.get(laptop_jkt, [])) == 1
