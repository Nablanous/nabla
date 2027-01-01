"""지운 컴퓨터는 전에 받은 승인도 잃는다(D924) - 진짜 릴레이 · 진짜 터널 · 진짜 앱으로 잰다."""
from __future__ import annotations

import asyncio
import json
import os
import threading
from unittest.mock import AsyncMock

import httpx
import pytest

from _guest_world import Person
from _own_world import _manager, connect, two
from test_connect_e2e import _wait_until
from backend import connect_client as cc, connect_protocol as cp
from backend.connect_errors import ConnectError
from backend.connect_relay.store import RelayStore
from backend.connect_store import ConnectStore

pytestmark = pytest.mark.no_api_auth


async def _refused(awaitable) -> tuple[int, str]:
    with pytest.raises(ConnectError) as caught:
        await awaitable
    return caught.value.status, caught.value.code


class _EchoOwn:
    """본인의 다른 컴퓨터가 연 세션을 받기 위한 최소 핸들러."""

    def opens(self) -> list[str]:
        return ["provider-accounts"]

    async def call(self, device, question, body):
        return cc.connect_own.Answer(200, b"{}", {"content-type": "application/json"})


async def _make_host(tmp_path, monkeypatch, relay, who, name: str):
    """같은 릴레이와 계정에 호스트로 붙는 컴퓨터 하나를 띄운다."""
    pc = _manager(tmp_path / f"{name}-connect", name, monkeypatch)
    pc.host_runner.own = _EchoOwn()
    relay.sign_in(pc, who)
    pc.store.update_settings({"device_name": name, "host_enabled": True})
    await pc.start()
    assert await pc.host_runner.wait_connected(timeout=8.0) is True
    return pc


async def _stop_and_close(pc) -> None:
    await pc.stop()
    pc.close()


async def test_deleting_computer_revokes_its_approval_and_sessions_keeping_third_and_reverse(tmp_path, monkeypatch):
    """A 가 B 를 지우면 B 의 승인과 열린 세션이 없어지고 다시 Connect 하면 approval_required 다.
    셋째 컴퓨터의 승인과 세션, B 가 A 에게 내준 승인, 휴대전화(코드 기기) 승인은 그대로다."""
    async with two(tmp_path, monkeypatch) as pc:
        # A = pc.asked, B = pc.asking (이미 A 에 승인되고 세션 열림)
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True

        # 역방향: B 가 A 에게 승인해 둔 상태 (B 가 A 에게 내준 승인은 그대로여야 한다)
        dev_b = client_b.store.get_or_create_device_key()[2]
        await connect(host_a, client_b)
        jkt_a = host_a.store.get_or_create_dpop_key()[2]
        assert client_b.store.is_client_approved(jkt_a)

        # 셋째 컴퓨터 C 도 A 에 승인되고 열린 세션을 가진다
        comp_c = await _make_host(tmp_path, monkeypatch, pc.relay, pc.who, "Studio C")
        try:
            await connect(comp_c, host_a)
            jkt_c = comp_c.store.get_or_create_dpop_key()[2]
            assert (await pc.ask("GET", "/provider-accounts"))[0] == 200
            # C 도 A 에 세션을 연다
            assert (await comp_c._proxies[pc.device].line.ask(
                cc.connect_own.Question("GET", "/api/provider-accounts")
            )).status == 200
            assert any(s.client_jkt == pc.jkt for s in host_a.host_runner._sessions.values())
            assert any(s.client_jkt == jkt_c for s in host_a.host_runner._sessions.values())

            # 휴대전화처럼 다른 기기 id 의 승인도 A 에 있다
            _, phone_pub = cp.generate_dpop_keypair()
            phone_jwk = cp.dpop_public_jwk(phone_pub)
            phone_jkt = cp.compute_dpop_jkt(phone_jwk)
            host_a.store.approve_client(
                client_jkt=phone_jkt,
                client_device_id="phone_pixel",
                client_label="Phone",
                client_jwk=phone_jwk,
                owner_user_id=pc.who.user_id,
            )

            # A 가 B 를 지운다
            res = await host_a.delete_device(dev_b)
            assert res["ok"] is True

            # B 의 승인과 열린 세션은 즉시 사라진다
            assert not host_a.store.is_client_approved(pc.jkt)
            assert not any(s.client_jkt == pc.jkt for s in host_a.host_runner._sessions.values())

            # 셋째 컴퓨터 C 의 승인과 세션, 휴대전화의 승인, B 가 A 에게 내준 승인은 그대로다
            assert host_a.store.is_client_approved(jkt_c)
            assert any(s.client_jkt == jkt_c for s in host_a.host_runner._sessions.values())
            assert (await comp_c._proxies[pc.device].line.ask(
                cc.connect_own.Question("GET", "/api/provider-accounts")
            )).status == 200
            assert host_a.store.is_client_approved(phone_jkt)
            assert client_b.store.is_client_approved(jkt_a)

            # B 가 돌아와 다시 Connect 하면 approval_required 다
            await _wait_until(lambda: client_b.store.get_settings()["host_removed"])
            await client_b.update_settings({"host_enabled": True})
            assert await client_b.host_runner.wait_connected(timeout=8.0) is True
            status, body = await client_b.connect_device(pc.device, manual_connect=True)
            assert (status, body["status"]) == (202, "approval_required")
        finally:
            await _stop_and_close(comp_c)


async def test_relay_503_still_leaves_approval_revoked_and_revoke_error_aborts_delete(tmp_path, monkeypatch):
    """릴레이가 503 이면 지우기는 실패로 답하되 승인은 거두어져 있다.
    반대로 승인 거두기가 실패하면 릴레이를 부르지 않고 지우기도 실패로 답해 다시 누를 수 있다."""
    async with two(tmp_path, monkeypatch) as pc:
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True
        dev_b = client_b.store.get_or_create_device_key()[2]
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200
        assert host_a.store.is_client_approved(pc.jkt)

        # 1) 승인 거두기가 실패하면 지우기도 실패하고 릴레이에 delete 를 보내지 않는다
        relay_called = False
        orig_delete = httpx.AsyncClient.delete

        async def spy_delete(client, url, **kwargs):
            nonlocal relay_called
            relay_called = True
            return await orig_delete(client, url, **kwargs)

        with monkeypatch.context() as m:
            m.setattr(host_a, "revoke_client", AsyncMock(side_effect=ConnectError(500, "revoke_failed", "boom")))
            m.setattr(httpx.AsyncClient, "delete", spy_delete)
            assert await _refused(host_a.delete_device(dev_b)) == (500, "revoke_failed")
        assert not relay_called
        assert host_a.store.is_client_approved(pc.jkt)

        # 2) 릴레이가 503 이면 지우기는 실패로 답하고 승인과 세션은 이미 거두어져 있다
        with monkeypatch.context() as m:
            m.setattr(httpx.AsyncClient, "delete", AsyncMock(return_value=httpx.Response(503)))
            assert await _refused(host_a.delete_device(dev_b)) == (503, "device_delete_failed")
        assert not host_a.store.is_client_approved(pc.jkt)
        assert not any(s.client_jkt == pc.jkt for s in host_a.host_runner._sessions.values())
        status, body = await client_b.connect_device(pc.device, manual_connect=True)
        assert (status, body["status"]) == (202, "approval_required")

        # 3) 이미 승인이 없는 상태(client_not_found)에서도 다시 지우면 지나간다
        assert (await host_a.delete_device(dev_b))["ok"] is True


async def test_direct_saved_device_delete_also_revokes_its_approval(tmp_path, monkeypatch):
    """direct_... 로 저장한 컴퓨터를 지울 때도 같은 client_device_id 의 승인을 거둔다."""
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        host_a = pc.asked
        direct_id = "direct_lab_box"
        _, pub = cp.generate_dpop_keypair()
        jwk = cp.dpop_public_jwk(pub)
        jkt = cp.compute_dpop_jkt(jwk)
        host_a.store.upsert_saved_device(
            device_id=direct_id,
            name="Lab Box",
            engine_environment_id="env-lab",
            local_proxy_port=45123,
            direct_endpoints=["https://lab.example.test"],
            relay_url=None,
        )
        host_a.store.approve_client(
            client_jkt=jkt,
            client_device_id=direct_id,
            client_label="Lab Box",
            client_jwk=jwk,
            owner_user_id=pc.who.user_id,
        )
        assert (await host_a.delete_device(direct_id))["ok"] is True
        assert not host_a.store.is_client_approved(jkt)
        assert host_a.store.get_saved_device(direct_id) is None


async def test_connected_and_offline_other_computer_revokes_removed_device(tmp_path, monkeypatch):
    """A 가 B 를 지우면 이어져 있던 C 와 꺼져 있던 D 모두 B 의 승인을 거둔다."""
    async with two(tmp_path, monkeypatch) as pc:
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True
        dev_b = client_b.store.get_or_create_device_key()[2]

        comp_c = await _make_host(tmp_path, monkeypatch, pc.relay, pc.who, "Online C")
        comp_d = await _make_host(tmp_path, monkeypatch, pc.relay, pc.who, "Offline D")
        try:
            dev_c = await connect(client_b, comp_c)
            dev_d = await connect(client_b, comp_d)
            assert comp_c.store.is_client_approved(pc.jkt)
            assert comp_d.store.is_client_approved(pc.jkt)
            # C 에 열린 세션을 하나 만들어 둔다
            assert (await client_b._proxies[dev_c].line.ask(
                cc.connect_own.Question("GET", "/api/provider-accounts")
            )).status == 200
            assert any(s.client_jkt == pc.jkt for s in comp_c.host_runner._sessions.values())

            # D 는 지우기 전에 꺼 둔다
            await comp_d.host_runner.stop()

            # A 가 B 를 지운다
            assert (await host_a.delete_device(dev_b))["ok"] is True

            # 이어져 있던 C 는 실시간 알림으로 B 의 승인과 세션을 거둔다
            await _wait_until(lambda: not comp_c.store.is_client_approved(pc.jkt))
            await _wait_until(lambda: not any(s.client_jkt == pc.jkt for s in comp_c.host_runner._sessions.values()))

            # 꺼져 있던 D 는 아직 승인을 들고 있다가, 켜져 릴레이에 이어지면 hello_ok 목록으로 거둔다
            assert comp_d.store.is_client_approved(pc.jkt)
            await comp_d.host_runner.start()
            assert await comp_d.host_runner.wait_connected(timeout=8.0) is True
            await _wait_until(lambda: not comp_d.store.is_client_approved(pc.jkt))

            # B 가 돌아와 C 와 D 에 Connect 하면 둘 다 approval_required 다
            await _wait_until(lambda: client_b.store.get_settings()["host_removed"])
            await client_b.update_settings({"host_enabled": True})
            assert await client_b.host_runner.wait_connected(timeout=8.0) is True
            for target_dev in (dev_c, dev_d):
                status, body = await client_b.connect_device(target_dev, manual_connect=True)
                assert (status, body["status"]) == (202, "approval_required")
        finally:
            await _stop_and_close(comp_c)
            await _stop_and_close(comp_d)


async def test_reapproved_device_survives_reconnect_and_is_revoked_on_second_removal(tmp_path, monkeypatch):
    """지운 뒤 B 가 돌아와 C 에서 새로 승인받으면, C 가 릴레이에 다시 이어져도 새 승인이 남는다.
    한 번 더 지우면(같은 초 안이라도) 다시 없어진다."""
    async with two(tmp_path, monkeypatch) as pc:
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True
        dev_b = client_b.store.get_or_create_device_key()[2]

        comp_c = await _make_host(tmp_path, monkeypatch, pc.relay, pc.who, "Studio C")
        try:
            dev_c = await connect(client_b, comp_c)
            assert comp_c.store.is_client_approved(pc.jkt)

            # 1차 지우기
            assert (await host_a.delete_device(dev_b))["ok"] is True
            await _wait_until(lambda: not comp_c.store.is_client_approved(pc.jkt))
            await _wait_until(lambda: client_b.store.get_settings()["host_removed"])

            # B 가 돌아와 C 에서 새로 승인받는다
            await client_b.update_settings({"host_enabled": True})
            assert await client_b.host_runner.wait_connected(timeout=8.0) is True
            await connect(client_b, comp_c)
            assert comp_c.store.is_client_approved(pc.jkt)

            # C 가 릴레이에 끊겼다 다시 이어져도(hello_ok 에 옛 지우기 기록이 남아 있음) 새 승인은 남는다
            await comp_c.host_runner.stop()
            await comp_c.host_runner.start()
            assert await comp_c.host_runner.wait_connected(timeout=8.0) is True
            assert comp_c.store.is_client_approved(pc.jkt)
            assert (await client_b.connect_device(dev_c, approved_only=True))[0] == 200

            # 2차 지우기 -> C 의 새 승인이 다시 없어진다
            assert (await host_a.delete_device(dev_b))["ok"] is True
            await _wait_until(lambda: not comp_c.store.is_client_approved(pc.jkt))
        finally:
            await _stop_and_close(comp_c)


async def test_logged_out_and_self_removed_computer_keeps_its_approvals(tmp_path, monkeypatch):
    """로그아웃하거나 자기 자신을 지운 컴퓨터(may_return)의 승인은 다른 컴퓨터에 남는다."""
    async with two(tmp_path, monkeypatch) as pc:
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True
        dev_b = client_b.store.get_or_create_device_key()[2]

        comp_c = await _make_host(tmp_path, monkeypatch, pc.relay, pc.who, "Studio C")
        try:
            dev_c = await connect(client_b, comp_c)
            assert host_a.store.is_client_approved(pc.jkt)
            assert comp_c.store.is_client_approved(pc.jkt)

            # 1) B 가 로그아웃한다 -> A 와 C 의 승인이 남는다
            await client_b.logout()
            # C 가 다시 이어져도 hello_ok 에 B 가 없으므로 승인이 남는다
            await comp_c.host_runner.stop()
            await comp_c.host_runner.start()
            assert await comp_c.host_runner.wait_connected(timeout=8.0) is True
            assert host_a.store.is_client_approved(pc.jkt)
            assert comp_c.store.is_client_approved(pc.jkt)

            # 2) B 가 다시 로그인하고 자기 자신을 지운다(may_return) -> A 와 C 의 승인이 남는다
            pc.relay.sign_in(client_b, pc.who)
            client_b.store.update_settings({"host_enabled": True})
            await client_b.host_runner.start()
            assert await client_b.host_runner.wait_connected(timeout=8.0) is True
            assert (await client_b.delete_device(dev_b))["ok"] is True

            await comp_c.host_runner.stop()
            await comp_c.host_runner.start()
            assert await comp_c.host_runner.wait_connected(timeout=8.0) is True
            assert host_a.store.is_client_approved(pc.jkt)
            assert comp_c.store.is_client_approved(pc.jkt)

            # B 가 다시 켜고 들어가면 승인 카드 없이 그대로 붙는다
            await client_b.update_settings({"host_enabled": True})
            assert await client_b.host_runner.wait_connected(timeout=8.0) is True
            assert (await client_b.connect_device(dev_c, approved_only=True))[0] == 200
        finally:
            await _stop_and_close(comp_c)


async def test_slow_other_computer_does_not_delay_delete_reply(tmp_path, monkeypatch):
    """느리거나 실패하는 다른 컴퓨터가 있어도 릴레이의 지우기 답은 기다리지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True
        dev_b = client_b.store.get_or_create_device_key()[2]

        comp_c = await _make_host(tmp_path, monkeypatch, pc.relay, pc.who, "Slow C")
        try:
            dev_c = comp_c.store.get_or_create_device_key()[2]
            broker = pc.relay.app.state.relay.broker
            conn_c = broker._hosts[dev_c]
            orig_send_json = conn_c.send_json
            release_slow = threading.Event()
            slow_entered = threading.Event()

            async def stuck_send(payload):
                if payload.get("type") == "device_removed":
                    slow_entered.set()
                    await asyncio.to_thread(release_slow.wait, 5.0)
                    return
                await orig_send_json(payload)

            monkeypatch.setattr(conn_c, "send_json", stuck_send)
            try:
                # release_slow 가 닫혀 있어도 delete_device 는 곧바로 끝난다
                res = await host_a.delete_device(dev_b)
                assert res["ok"] is True
                await _wait_until(slow_entered.is_set)
            finally:
                release_slow.set()
        finally:
            await _stop_and_close(comp_c)


async def test_c_marks_handled_only_after_revoke_succeeds_and_treats_engine_offline_as_done(tmp_path, monkeypatch):
    """C 는 다 거둔 뒤에만 했다고 적는다. Chat 엔진이 꺼져 pending_revocations 에 남은 것은 거둔 것으로 친다."""
    async with two(tmp_path, monkeypatch) as pc:
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True
        dev_b = client_b.store.get_or_create_device_key()[2]

        comp_c = await _make_host(tmp_path, monkeypatch, pc.relay, pc.who, "Studio C")
        try:
            await connect(client_b, comp_c)
            # 1) revoke_client 가 실패하면 했다고 적지 않고, 재연결 시 다시 시도해 거둔다
            failed_once = asyncio.Event()
            orig_revoke = comp_c.revoke_client

            async def fail_first(jkt):
                if not failed_once.is_set():
                    failed_once.set()
                    raise RuntimeError("transient store error")
                return await orig_revoke(jkt)

            monkeypatch.setattr(comp_c, "revoke_client", fail_first)
            assert (await host_a.delete_device(dev_b))["ok"] is True
            await asyncio.wait_for(failed_once.wait(), timeout=5.0)
            # 실패했으므로 승인은 남아 있고 handled 도 적히지 않았다
            assert comp_c.store.is_client_approved(pc.jkt)

            # 2) Chat 엔진이 꺼져 있어도(revoke_engine_client -> False) pending_revocations 에 남기고 거둔 것으로 친다
            monkeypatch.setattr(comp_c.engine, "_revoke_client_fn", AsyncMock(return_value=False))
            await comp_c.host_runner.stop()
            await comp_c.host_runner.start()
            assert await comp_c.host_runner.wait_connected(timeout=8.0) is True
            await _wait_until(lambda: not comp_c.store.is_client_approved(pc.jkt))
            assert comp_c.store.get_pending_revocation(pc.jkt) is not None

            # B 가 돌아와 새로 승인받으면 이미 handled 로 적혔으므로 재연결해도 새 승인이 남는다
            monkeypatch.setattr(comp_c.engine, "_revoke_client_fn", AsyncMock(return_value=True))
            comp_c.notify_engine_ready()
            await _wait_until(lambda: comp_c.store.get_pending_revocation(pc.jkt) is None)
            await _wait_until(lambda: client_b.store.get_settings()["host_removed"])
            await client_b.update_settings({"host_enabled": True})
            assert await client_b.host_runner.wait_connected(timeout=8.0) is True
            await connect(client_b, comp_c)
            await comp_c.host_runner.stop()
            await comp_c.host_runner.start()
            assert await comp_c.host_runner.wait_connected(timeout=8.0) is True
            assert comp_c.store.is_client_approved(pc.jkt)
        finally:
            await _stop_and_close(comp_c)


async def test_old_relay_hello_ok_and_malformed_or_self_notices(tmp_path, monkeypatch):
    """옛 릴레이(removed 없음)와 어긋난 모양의 알림, 자기 자신의 번호는 안전하게 무시하고 맞는 줄만 처리한다."""
    store = ConnectStore(tmp_path / "c-store")
    relay_url = "https://relay.example.test"
    store.update_settings({"relay_url": relay_url, "host_enabled": True})
    store.save_auth(
        relay_url,
        {
            "access_token": "tok",
            "refresh_token": "",
            "expires_at": 4102444800,
            "account": {"user_id": "usr_pat", "email": "pat@example.test", "tier": "pro"},
            "auth_mode": "shared_secret",
            "relay_url": relay_url,
        },
    )
    mgr = _manager(tmp_path / "c-store", "C", monkeypatch)
    # _manager 가 같은 폴더를 연다
    store.close()
    try:
        _, _, self_id = mgr.store.get_or_create_device_key()

        def add_approved(dev_id: str) -> str:
            _, pub = cp.generate_dpop_keypair()
            jwk = cp.dpop_public_jwk(pub)
            jkt = cp.compute_dpop_jkt(jwk)
            mgr.store.approve_client(
                client_jkt=jkt,
                client_device_id=dev_id,
                client_label=dev_id,
                client_jwk=jwk,
                owner_user_id="usr_pat",
            )
            return jkt

        jkt_self = add_approved(self_id)
        jkt_valid_hello = add_approved("dev_good_hello")
        jkt_valid_push = add_approved("dev_good_push")
        jkt_untouched = add_approved("dev_untouched")

        async def run_ws_session(hello_ok_payload: dict, push_messages: list[dict]) -> None:
            class FakeWs:
                def __init__(self) -> None:
                    self._incoming = [
                        json.dumps({"type": "hello_challenge", "nonce": cp.b64url_encode(os.urandom(32))}),
                        json.dumps(hello_ok_payload),
                    ]
                    self._pushes = [json.dumps(m) for m in push_messages]
                    self.sent: list[str] = []

                async def recv(self):
                    return self._incoming.pop(0)

                async def send(self, raw):
                    self.sent.append(raw)

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    if not self._pushes:
                        raise StopAsyncIteration
                    return self._pushes.pop(0)

            ws = FakeWs()

            class Ctx:
                async def __aenter__(self):
                    return ws

                async def __aexit__(self, *args):
                    return False

            monkeypatch.setattr(cc, "_WsConnectNoRedirects", lambda *a, **kw: Ctx())
            await mgr.host_runner._connect_and_serve(relay_url, mgr.store.load_auth(relay_url))
            if mgr.host_runner._bg_tasks:
                await asyncio.gather(*list(mgr.host_runner._bg_tasks), return_exceptions=True)

        # 1) 옛 릴레이: removed 가 없는 hello_ok -> 문제없이 이어지고 아무것도 지우지 않는다
        await run_ws_session({"type": "hello_ok", "device_id": self_id, "server_time": 100}, [])
        assert mgr.store.is_client_approved(jkt_self)
        assert mgr.store.is_client_approved(jkt_valid_hello)
        assert mgr.store.is_client_approved(jkt_valid_push)
        assert mgr.store.is_client_approved(jkt_untouched)

        # 2) removed 가 리스트가 아닌 어긋난 hello_ok -> 무시하고 정상 연결
        await run_ws_session({"type": "hello_ok", "device_id": self_id, "server_time": 101, "removed": "bad"}, [])
        assert mgr.store.is_client_approved(jkt_valid_hello)

        # 3) 어긋난 줄들과 자기 자신의 번호가 섞인 hello_ok 와 push 알림 -> 어긋난 줄과 자기 자신만 버리고 맞는 줄만 거둔다
        await run_ws_session(
            {
                "type": "hello_ok",
                "device_id": self_id,
                "server_time": 102,
                "removed": [
                    None,
                    "not-a-dict",
                    {"device_id": "", "removed_at": 10},
                    {"device_id": "dev_untouched", "removed_at": "10"},
                    {"device_id": "dev_untouched", "removed_at": True},
                    {"device_id": "dev_untouched", "removed_at": 0},
                    {"device_id": "dev_untouched", "removed_at": -5},
                    {"device_id": "dev_untouched"},
                    {"device_id": self_id, "removed_at": 50},
                    {"device_id": "dev_good_hello", "removed_at": 50},
                ],
            },
            [
                {"type": "device_removed", "device_id": self_id, "removed_at": 60},
                {"type": "device_removed", "device_id": "dev_untouched", "removed_at": "bad"},
                {"type": "device_removed", "device_id": "dev_untouched", "removed_at": False},
                {"type": "device_removed", "device_id": "dev_untouched", "removed_at": -1},
                {"type": "device_removed", "device_id": "", "removed_at": 60},
                {"type": "device_removed", "device_id": "dev_good_push", "removed_at": 60},
            ],
        )
        assert mgr.store.is_client_approved(jkt_self)
        assert not mgr.store.is_client_approved(jkt_valid_hello)
        assert not mgr.store.is_client_approved(jkt_valid_push)
        assert mgr.store.is_client_approved(jkt_untouched)
    finally:
        await _stop_and_close(mgr)


def test_relay_store_notices_persist_across_rejoin_and_local_store_bounds_handled(tmp_path, monkeypatch):
    """릴레이 알림 표는 stay_away 로만 적히고 rejoin 해도 남으며 MAX_REMOVED_PER_OWNER 로 잘린다.
    로컬 settings 기록도 목록 상한을 넘지 않는다."""
    monkeypatch.setattr("backend.connect_relay.store.MAX_REMOVED_PER_OWNER", 2)
    rstore = RelayStore(tmp_path / "relay.sqlite")
    try:
        def reg(dev: str, owner: str = "pat", **kw):
            return rstore.upsert_device(
                device_id=dev, owner_user_id=owner, public_key_ed25519="k", name="PC", platform="windows", **kw
            )

        # may_return(stay_away=False) 은 알림 표에 적지 않는다
        reg("self_left")
        assert rstore.delete_device("self_left", "pat", stay_away=False, now=10) is True
        assert rstore.list_removed_device_notices("pat") == []

        # stay_away=True 는 적고, rejoin 으로 돌아와도 알림 표는 지우지 않는다
        reg("dev_1")
        assert rstore.delete_device("dev_1", "pat", stay_away=True, now=10) is True
        reg("dev_1", rejoin=True)
        notices = rstore.list_removed_device_notices("pat")
        assert notices == [{"device_id": "dev_1", "removed_at": 10}]

        # 같은 초에 한 번 더 지워도 removed_at 이 커진다
        assert rstore.delete_device("dev_1", "pat", stay_away=True, now=10) is True
        notices2 = rstore.list_removed_device_notices("pat")
        assert notices2[0]["device_id"] == "dev_1" and notices2[0]["removed_at"] > 10

        # MAX_REMOVED_PER_OWNER(2) 로 잘리고 계정별로 분리된다
        reg("dev_2")
        assert rstore.delete_device("dev_2", "pat", stay_away=True, now=20) is True
        reg("dev_3")
        assert rstore.delete_device("dev_3", "pat", stay_away=True, now=30) is True
        assert [row["device_id"] for row in rstore.list_removed_device_notices("pat")] == ["dev_3", "dev_2"]
        assert rstore.list_removed_device_notices("ana") == []
    finally:
        rstore.close()

    monkeypatch.setattr("backend.connect_store.MAX_HANDLED_REMOVED_DEVICES", 2)
    lstore = ConnectStore(tmp_path / "local")
    try:
        lstore.mark_removal_handled("pat", "d1", 10)
        lstore.mark_removal_handled("pat", "d2", 20)
        lstore.mark_removal_handled("pat", "d3", 30)
        assert not lstore.is_removal_handled("pat", "d1", 10)
        assert lstore.is_removal_handled("pat", "d2", 20)
        assert lstore.is_removal_handled("pat", "d3", 30)
        # settings 표의 기록은 목록 상한(2)보다 길어지지 않는다
        row = lstore._conn.execute(
            "SELECT value_json FROM settings WHERE key = '_handled_removed_devices'"
        ).fetchone()
        assert row is not None and len(json.loads(row["value_json"])) == 2
    finally:
        lstore.close()


async def test_provisional_approval_is_also_revoked_when_device_is_removed(tmp_path, monkeypatch):
    """아직 확정되지 않은 임시 승인도 컴퓨터를 지우면 함께 거두어지고 pending_revocations 가 처리된다."""
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        host_a, client_b = pc.asked, pc.asking
        await client_b.update_settings({"host_enabled": True})
        assert await client_b.host_runner.wait_connected(timeout=8.0) is True
        dev_b = client_b.store.get_or_create_device_key()[2]
        _, pub, jkt_b = client_b.store.get_or_create_dpop_key()

        revoked_targets: list[str] = []

        async def record_revoke(target: str) -> bool:
            revoked_targets.append(target)
            return True

        monkeypatch.setattr(host_a.engine, "_revoke_client_fn", record_revoke)
        host_a.store.save_provisional_client(
            client_jkt=jkt_b,
            client_device_id=dev_b,
            client_label="Laptop",
            client_jwk=pub,
            owner_user_id=pc.who.user_id,
            credential_id="cred_prov_1",
            engine_client_id="eng_prov_1",
        )
        assert host_a.store.get_provisional_client(jkt_b) is not None

        assert (await host_a.delete_device(dev_b))["ok"] is True
        assert host_a.store.get_provisional_client(jkt_b) is None
        assert not host_a.store.is_client_approved(jkt_b)
        assert "eng_prov_1" in revoked_targets


async def test_another_accounts_removal_never_revokes_this_accounts_approval(tmp_path, monkeypatch):
    """다른 계정에서 지운 알림은 이 계정의 컴퓨터에 오지 않으며, 계정이 다르면 처리하지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        host_a = pc.asked
        ana = Person("ana@example.test", "Ana Lee")
        comp_other_owner = await _make_host(tmp_path, monkeypatch, pc.relay, ana, "Ana PC")
        comp_other_del = await _make_host(tmp_path, monkeypatch, pc.relay, ana, "Ana Target")
        try:
            dev_target = comp_other_del.store.get_or_create_device_key()[2]
            # host_a(pat 계정)에 같은 device_id 의 승인이 있다고 가정한다
            _, pub = cp.generate_dpop_keypair()
            jwk = cp.dpop_public_jwk(pub)
            jkt = cp.compute_dpop_jkt(jwk)
            host_a.store.approve_client(
                client_jkt=jkt,
                client_device_id=dev_target,
                client_label="Shared Name",
                client_jwk=jwk,
                owner_user_id=pc.who.user_id,
            )

            # ana 계정에서 dev_target 을 지워도 pat 계정의 host_a 는 알림을 받지 않고 승인을 유지한다
            assert (await comp_other_owner.delete_device(dev_target))["ok"] is True
            await host_a.host_runner.stop()
            await host_a.host_runner.start()
            assert await host_a.host_runner.wait_connected(timeout=8.0) is True
            assert host_a.store.is_client_approved(jkt)

            # 직접 잘못된 owner_user_id 로 핸들러를 불러도 현재 로그인 계정과 달라 무시한다
            await host_a._handle_device_removed_notice(pc.relay.url, ana.user_id, dev_target, 999)
            assert host_a.store.is_client_approved(jkt)
        finally:
            await _stop_and_close(comp_other_owner)
            await _stop_and_close(comp_other_del)
