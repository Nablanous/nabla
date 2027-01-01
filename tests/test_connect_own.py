"""본인의 다른 컴퓨터가 이 앱에 직접 부탁하는 문(D883) - 진짜 릴레이 · 진짜 터널 · 진짜 두 앱. 여는 것보다 닫는 것을 먼저 잰다."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.routing import iter_route_contexts

from _guest_world import Person
from _optional import has
from _own_world import ONLY_ASKED, Screen, connect, make_app, token, two
from _reviewed import assert_reviewed
from test_connect_e2e import _wait_until
from tests.test_connect_pairing import Chat
from backend import api_auth, approval_policy, connect_api
from backend import connect_own, connect_protocol as cp, connection_keys, ingress, own_computers, route_capabilities
from backend.connect_client import LocalDeviceProxy, _ClientRelayTunnel
from backend.connect_errors import ConnectError
from backend.connect_own import Answer, Question
from backend.connect_store import ConnectStore

pytestmark = pytest.mark.no_api_auth
LAPTOP = ingress.Device("j" * 43, "dev_" + "a" * 26, "Laptop", lambda: True)
#: 조직과 함께 쓰는 세션의 길(D885)은 사람 모듈이 붙인다 - 그 모듈이 없는 설치(공개판)의 앱에는 이 길이 없다(D663)
TEAM = ("/api/organizations", "/api/shared-sessions")


class Echo:
    """받은 부탁을 적어 두고 그대로 돌려주는 앱."""

    def __init__(self, *opens: str) -> None:
        self.names = list(opens or ("echo",))
        self.asked: list[tuple[str, Question, bytes]] = []
        self.hold: asyncio.Event | None = None
        self.finished = 0

    def opens(self) -> list[str]:
        return self.names

    async def call(self, device, question, body):
        self.asked.append((device.label, question, body))
        if self.hold is not None and len(self.asked) == 1:
            await self.hold.wait()
        self.finished += 1
        return Answer(200, json.dumps({"n": len(self.asked), "sent": len(body)}).encode(), {"content-type": "application/json"})


async def refused(awaitable) -> tuple[int, str]:
    with pytest.raises(ConnectError) as caught:
        await awaitable
    return caught.value.status, caught.value.code


# ── 누가 물을 수 있나 - 보는 쪽 ────────────────────────────────────────────────────────
async def test_resume_never_asks_for_approval_or_undoes_disconnect(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path = f"/api/connect/devices/{pc.device}/connect"

        async def resume():
            return (await pc.screen("POST", path, json={"requested_role": "resume"}))[0]

        assert await resume() == 403
        assert not pc.asked.list_approvals()["approvals"]
        await connect(pc.asking, pc.asked, role="peer")
        assert await resume() == 403
        assert not pc.asked.list_approvals()["approvals"]
        await connect(pc.asking, pc.asked)
        await pc.asking.stop()
        pc.asking.store.delete_saved_device(pc.device)
        await pc.asking.start()
        assert await resume() == 200
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200
        await pc.asking.disconnect_device(pc.device)
        assert await resume() == 409
        assert not pc.asking._proxies
        assert not pc.asked.list_approvals()["approvals"]


async def _auto_connect(manager, device):
    return next(d["auto_connect"] for d in (await manager.list_devices())["devices"] if d["device_id"] == device)


async def _remove_and_return(here, there):
    await here.delete_device(there.store.get_or_create_device_key()[2])
    await _wait_until(lambda: there.store.get_settings()["host_removed"])
    await there.update_settings({"host_enabled": True})
    assert await there.host_runner.wait_connected(timeout=8.0)


@pytest.mark.parametrize("action", ["remove", "disconnect_while_waiting"])
async def test_resume_waits_for_connect_even_without_a_saved_device(tmp_path, monkeypatch, action):
    async with two(tmp_path, monkeypatch, connected=action == "remove") as pc:
        if action == "remove":
            await _remove_and_return(pc.asking, pc.asked)
        else:
            assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 202
            await pc.asking.disconnect_device(pc.device)
            pc.asked.approve_request(pc.asked.list_approvals()["approvals"][0]["approval_id"])
        assert pc.asking.store.get_saved_device(pc.device) is None
        await pc.asking.stop()
        await pc.asking.start()
        assert pc.device not in pc.asking._proxies
        assert await _auto_connect(pc.asking, pc.device) is False
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="resume")) == (409, "device_disconnected")
        assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 200
        assert await _auto_connect(pc.asking, pc.device) is True
        assert (await pc.asking.connect_or_wait(pc.device, requested_role="resume"))[0] == 200
        assert not pc.asked.list_approvals()["approvals"]


async def test_removed_client_cannot_resume_into_the_computer_that_removed_it(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        await pc.asking.update_settings({"host_enabled": True})
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        await _remove_and_return(pc.asked, pc.asking)
        await pc.asked.stop()
        await pc.asked.start()
        assert await pc.asked.host_runner.wait_connected(timeout=8.0)
        # D924: 지운 컴퓨터의 승인이 거두어져 자동 재연결은 터널 단계에서 거절되고, 수동 Connect 도 새 승인을 받는다.
        assert await refused(pc.asking.connect_device(pc.device, approved_only=True)) == (403, "client_not_approved")
        assert not pc.asked.list_approvals()["approvals"]
        assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 202
        pc.asked.approve_request(pc.asked.list_approvals()["approvals"][0]["approval_id"])
        assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 200
        assert (await pc.asking.connect_device(pc.device, approved_only=True))[0] == 200


@pytest.mark.parametrize(("failure", "error"), [
    ("offline", (502, "relay_unreachable")),
    ("server_error", (503, "device_delete_failed")),
    ("lost_reply", (502, "relay_unreachable")),
])
async def test_failed_delete_blocks_both_directions_before_the_relay(tmp_path, monkeypatch, failure, error):
    async with two(tmp_path, monkeypatch) as pc:
        pc.asking.host_runner.own = Echo()
        await pc.asking.update_settings({"host_enabled": True})
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        laptop = await connect(pc.asked, pc.asking)
        peer_key = pc.asked.store.get_or_create_dpop_key()[2]
        before = pc.asking.store.get_saved_device(pc.device)
        proxy = pc.asking._proxies[pc.device]
        stop, delete = proxy.stop, httpx.AsyncClient.delete
        observed = []

        def read_block():
            with closing(ConnectStore(pc.asking.store.connect_dir)) as reopened:
                saved = reopened.get_saved_device(pc.device)
                assert saved == {**before, "auto_connect": False}
                assert not reopened.can_auto_connect(pc.device, None, pc.who.user_id)
                # D924: 릴레이를 부르기 전에 반대 방향 승인을 거둔다.
                assert reopened.get_approved_client(peer_key) is None

        async def stopping():
            await stop()
            read_block()
            observed.append("stop")

        async def failing(client, url, **kwargs):
            read_block()
            observed.append("delete")
            assert await refused(pc.asked.connect_device(laptop, approved_only=True)) == (403, "client_not_approved")
            if failure == "offline":
                raise httpx.ConnectError("offline")
            if failure == "lost_reply":
                assert (await delete(client, url, **kwargs)).is_success
                raise httpx.ReadTimeout("lost reply")
            return httpx.Response(503)

        with monkeypatch.context() as m:
            m.setattr(proxy, "stop", stopping)
            m.setattr(httpx.AsyncClient, "delete", failing)
            assert await refused(pc.asking.delete_device(pc.device)) == error
        assert observed == ["stop", "delete"]
        read_block()
        assert await _auto_connect(pc.asking, pc.device) is False
        if failure == "lost_reply":
            await _wait_until(lambda: pc.asked.store.get_settings()["host_removed"])
            await pc.asked.update_settings({"host_enabled": True})
            assert await pc.asked.host_runner.wait_connected(timeout=8.0)
        await pc.asking.stop()
        await pc.asking.start()
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        assert pc.device not in pc.asking._proxies
        assert await refused(pc.asking.connect_device(pc.device, approved_only=True)) == (409, "device_disconnected")
        assert await refused(pc.asked.connect_device(laptop, approved_only=True)) == (403, "client_not_approved")
        if failure == "offline":
            assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 200
            assert await _auto_connect(pc.asking, pc.device) is True
        else:
            await pc.asking.delete_device(pc.device)
            assert pc.asking.store.get_saved_device(pc.device) is None


async def test_signed_out_delete_removes_locally_and_waits_for_connect(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        pc.asking.host_runner.own = Echo()
        await pc.asking.update_settings({"host_enabled": True})
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        await connect(pc.asked, pc.asking)
        peer_key = pc.asked.store.get_or_create_dpop_key()[2]
        await pc.asking.logout()
        with monkeypatch.context() as m:
            m.setattr(pc.asking, "_relay_client", lambda: pytest.fail("Unexpected relay request"))
            assert (await pc.asking.delete_device(pc.device))["ok"]
        assert pc.asking.store.get_saved_device(pc.device) is None
        # D924: 로그아웃 상태에서 지워도 이 컴퓨터에 남아 있던 상대 승인을 거둔다.
        assert pc.asking.store.get_approved_client(peer_key) is None
        await pc.asking.stop()
        pc.relay.sign_in(pc.asking, pc.who)
        await pc.asking.start()
        assert pc.device not in pc.asking._proxies
        assert await _auto_connect(pc.asking, pc.device) is False
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="resume")) == (409, "device_disconnected")
        assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 200
        assert await _auto_connect(pc.asking, pc.device) is True


async def _move_both(pc, who):
    for manager in (pc.asking, pc.asked):
        await manager.logout()
        await manager.stop()
        pc.relay.sign_in(manager, who)
    await pc.asked.start()
    assert await pc.asked.host_runner.wait_connected(timeout=8.0)
    await pc.asking.start()


async def test_resume_and_restore_follow_the_account_that_connected(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        await _move_both(pc, Person("ana@example.test"))
        assert pc.device not in pc.asking._proxies
        assert await _auto_connect(pc.asking, pc.device) is False
        assert await refused(pc.asking.connect_device(pc.device, approved_only=True)) == (409, "device_disconnected")
        await _move_both(pc, pc.who)
        assert pc.device in pc.asking._proxies
        assert await _auto_connect(pc.asking, pc.device) is True
        assert (await pc.asking.connect_device(pc.device, approved_only=True))[0] == 200


async def test_both_directions_wait_after_switch_and_rebind_on_connect(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        pc.asking.host_runner.own = Echo()
        await pc.asking.update_settings({"host_enabled": True})
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        laptop = await connect(pc.asked, pc.asking)
        await _move_both(pc, Person("ana@example.test"))
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        for manager, device in ((pc.asking, pc.device), (pc.asked, laptop)):
            assert device not in manager._proxies
            assert await _auto_connect(manager, device) is False
            assert await refused(manager.connect_device(device, approved_only=True)) == (409, "device_disconnected")
            assert (await manager.connect_device(device, manual_connect=True))[0] == 200
            assert await _auto_connect(manager, device) is True
            assert (await manager.connect_device(device, approved_only=True))[0] == 200
        assert not pc.asking.list_approvals()["approvals"] and not pc.asked.list_approvals()["approvals"]


async def test_host_checks_the_approval_account_even_for_an_old_client(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        # 0.7.8처럼 붙는 쪽이 저장한 계정을 재지 않고 서명한 요청을 보낸다.
        pc.asking.store.delete_saved_device(pc.device)
        await _move_both(pc, Person("ana@example.test"))
        assert await refused(pc.asking.connect_device(pc.device, approved_only=True)) == (403, "approval_denied")
        assert not pc.asked.list_approvals()["approvals"]
        assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 200
        assert (await pc.asking.connect_device(pc.device, approved_only=True))[0] == 200


async def _start_after_078(pc, who, *, signed_in=True):
    for manager in (pc.asking, pc.asked):
        await manager.logout()
        await manager.stop()
        if signed_in:
            pc.relay.sign_in(manager, who)
        # 0.7.8의 두 표에 새 칸을 더한 직후의 행이다.
        with closing(sqlite3.connect(manager.store.db_path)) as db, db:
            db.execute("UPDATE saved_remote_devices SET owner_user_id = NULL")
            db.execute("UPDATE approved_clients SET owner_user_id = NULL")
        if not signed_in:
            await manager.start()
            await manager.stop()
            pc.relay.sign_in(manager, who)
    await pc.asked.start()
    assert await pc.asked.host_runner.wait_connected(timeout=8.0)
    await pc.asking.start()


@pytest.mark.parametrize("signed_in", [True, False])
async def test_first_start_after_078_waits_for_connect_on_both_computers(tmp_path, monkeypatch, signed_in):
    async with two(tmp_path, monkeypatch) as pc:
        pc.asking.host_runner.own = Echo()
        await pc.asking.update_settings({"host_enabled": True})
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        laptop = await connect(pc.asked, pc.asking)
        other = Person("ana@example.test")
        await _start_after_078(pc, other, signed_in=signed_in)
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        directions = [(pc.asking, pc.asked, pc.device), (pc.asked, pc.asking, laptop)]
        for here, there, device in directions:
            jkt = here.store.get_or_create_dpop_key()[2]
            assert here.store.get_saved_device(device)["owner_user_id"] is None
            assert there.store.get_approved_client(jkt)["owner_user_id"] is None
            assert not there.host_runner._may_resume(jkt, other.user_id)
            assert device not in here._proxies
            assert await _auto_connect(here, device) is False
            assert await refused(here.connect_device(device, approved_only=True)) == (409, "device_disconnected")
        for here, there, device in directions:
            assert (await here.connect_device(device, manual_connect=True))[0] == 200
            assert not there.list_approvals()["approvals"]
            assert here.store.get_saved_device(device)["owner_user_id"] == other.user_id
            assert there.store.get_approved_client(here.store.get_or_create_dpop_key()[2])["owner_user_id"] == other.user_id
        for manager in (pc.asking, pc.asked):
            await manager.stop()
            await manager.start()
            assert await manager.host_runner.wait_connected(timeout=8.0)
        for here, _, device in directions:
            assert device in here._proxies
            assert await _auto_connect(here, device) is True
            assert (await here.connect_device(device, approved_only=True))[0] == 200


@pytest.mark.parametrize("change", ["remove", "offline", "upgrade", "switch"])
async def test_organizations_follow_the_current_remote_access_account(tmp_path, monkeypatch, change):
    async with two(tmp_path, monkeypatch) as pc:
        host = pc.asked.host_runner
        echo = host.own = Echo("organizations")
        assert (await pc.ask("GET", "/organizations"))[0] == 200
        device = host._own_device(pc.jkt)
        assert device.let_in()
        if change in ("remove", "offline"):
            await pc.asking.update_settings({"host_enabled": True})
            assert await pc.asking.host_runner.wait_connected(timeout=8.0)
            if change == "remove":
                await _remove_and_return(pc.asked, pc.asking)
            else:
                async def offline(*args, **kwargs):
                    raise httpx.ConnectError("offline")

                with monkeypatch.context() as m:
                    m.setattr(httpx.AsyncClient, "delete", offline)
                    laptop = pc.asking.store.get_or_create_device_key()[2]
                    assert await refused(pc.asked.delete_device(laptop)) == (502, "relay_unreachable")
                # D924: 릴레이가 닿지 않아도 지운 기기의 승인과 열린 세션은 먼저 닫는다.
                assert not host._sessions
        else:
            if change == "upgrade":
                await _start_after_078(pc, pc.who)
            else:
                await _move_both(pc, Person("ana@example.test"))
            assert (await pc.asking.connect_device(pc.device, requested_role="peer", manual_connect=True))[0] == 200
        status, body = await pc.ask("GET", "/organizations")
        expected_code = "client_not_approved" if change in ("remove", "offline") else "remote_access_needed"
        assert (status, body.get("code"), device.let_in(), len(echo.asked)) == (403, expected_code, False, 1)
        if change in ("remove", "offline"):
            # D924: 지운 뒤에는 승인을 다시 받아야 한다.
            await connect(pc.asking, pc.asked)
        else:
            assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 200
        assert (await pc.ask("GET", "/organizations"))[0] == 200
        assert device.let_in()


async def test_078_delegation_proxy_returns_only_after_manual_delegation(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        await connect(pc.asking, pc.asked, role="peer")
        pc.asking.store.set_peer_linked(pc.device, True)
        await _start_after_078(pc, pc.who)
        assert pc.device not in pc.asking._proxies
        assert await _auto_connect(pc.asking, pc.device) is False

        async def link_peer(**kwargs):
            assert kwargs["expected_environment_id"] == "env-there"

        monkeypatch.setattr(pc.asking.engine, "link_peer", link_peer)
        assert (await pc.asking.enable_peer_link(pc.device, manual_connect=True))[0] == 200
        assert pc.asking.store.get_saved_device(pc.device)["owner_user_id"] == pc.who.user_id
        assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] is None
        assert pc.asked.store.may_only_delegate(pc.jkt)
        await pc.asking.stop()
        await pc.asking.start()
        assert pc.device in pc.asking._proxies
        assert (await refused(pc.asking.connect_or_wait(pc.device, requested_role="pair")))[0] == 403
        assert not pc.asked.list_approvals()["approvals"]


async def test_delegation_only_binds_the_address_after_switch_and_disconnect(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        other = Person("ana@example.test")
        await _move_both(pc, other)
        await pc.asking.disconnect_device(pc.device)
        assert (await pc.asking.connect_device(pc.device, requested_role="peer", manual_connect=True))[0] == 200
        saved = pc.asking.store.get_saved_device(pc.device)
        assert saved["owner_user_id"] == other.user_id
        assert not saved["auto_connect"]
        assert not pc.asking.store.can_auto_connect(pc.device, None, other.user_id)
        assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == pc.who.user_id


async def test_only_a_successful_manual_connection_clears_disconnect(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        await pc.asking.disconnect_device(pc.device)
        await pc.asking.disconnect_device(pc.device)
        assert (await pc.asking.connect_device(pc.device, requested_role="peer", manual_connect=True))[0] == 200
        assert await _auto_connect(pc.asking, pc.device) is False
        await pc.asked.revoke_client(pc.jkt)
        assert (await pc.asking.connect_device(pc.device, manual_connect=True))[0] == 202
        pc.asked.deny_request(pc.asked.list_approvals()["approvals"][0]["approval_id"])
        assert await refused(pc.asking.connect_device(pc.device, manual_connect=True)) == (403, "approval_denied")
        assert await refused(pc.asking.connect_device(pc.device, approved_only=True)) == (409, "device_disconnected")
        await connect(pc.asking, pc.asked)
        assert await _auto_connect(pc.asking, pc.device) is True


@pytest.mark.parametrize("action", ["disconnect", "delete", "switch", "no_proxy"])
async def test_late_chat_pair_cannot_reconnect_or_change_accounts(tmp_path, monkeypatch, action):
    async with two(tmp_path, monkeypatch) as pc:
        if action == "disconnect":
            await pc.asking.disconnect_device(pc.device)
        elif action == "delete":
            await _remove_and_return(pc.asking, pc.asked)
        elif action == "switch":
            await _move_both(pc, Person("ana@example.test"))
        else:
            await pc.asking.stop()
        saved = pc.asking.store.get_saved_device(pc.device)
        owner = pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"]
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="pair")) == (409, "device_disconnected")
        assert pc.device not in pc.asking._proxies
        assert pc.asking.store.get_saved_device(pc.device) == saved
        assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == owner
        assert await _auto_connect(pc.asking, pc.device) is (action == "no_proxy")
        assert not pc.asked.list_approvals()["approvals"]


async def test_chat_pair_needs_auto_connect_even_with_a_proxy(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        await pc.asking.disconnect_device(pc.device)
        assert (await pc.asking.connect_device(pc.device, requested_role="peer", manual_connect=True))[0] == 200
        assert pc.device in pc.asking._proxies
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="pair")) == (409, "device_disconnected")
        assert await _auto_connect(pc.asking, pc.device) is False


async def test_chat_pair_never_upgrades_delegation_or_rebinds_host_approval(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        await connect(pc.asking, pc.asked, role="peer")
        path = f"/api/connect/devices/{pc.device}/connect"

        async def pair():
            return (await pc.screen("POST", path, json={"requested_role": "pair"}))[0]

        assert await pair() == 403
        assert pc.asked.store.may_only_delegate(pc.jkt)
        assert not pc.asked.list_approvals()["approvals"]
        await connect(pc.asking, pc.asked)
        assert await pair() == 200
        pc.asked.store.bind_approved_client(pc.jkt, "another")
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="pair")) == (403, "approval_denied")
        assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == "another"
        assert not pc.asked.list_approvals()["approvals"]


@pytest.mark.parametrize("action", ["disconnect", "delete", "logout"])
async def test_chat_pair_checks_for_teardown_after_old_hello(tmp_path, monkeypatch, action):
    async with two(tmp_path, monkeypatch) as pc:
        async def interrupted(line):
            if action == "logout":
                await pc.asking.logout()
            elif action == "delete":
                await _remove_and_return(pc.asking, pc.asked)
            else:
                await pc.asking.disconnect_device(pc.device)
            raise ConnectError(409, "update_needed", "Older host")

        monkeypatch.setattr(connect_own.Line, "check_resume", interrupted)
        expected = (401, "not_signed_in") if action == "logout" else (409, "device_disconnected")
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="pair")) == expected
        assert pc.device not in pc.asking._proxies
        if action != "logout":
            assert await _auto_connect(pc.asking, pc.device) is False


async def test_resume_stays_closed_when_approval_changes_after_hello(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        original = connect_own.Line.check_resume

        async def revoke(line):
            await original(line)
            await pc.asked.revoke_client(pc.jkt)

        monkeypatch.setattr(connect_own.Line, "check_resume", revoke)
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="resume")) == (403, "approval_denied")
        assert not pc.asked.list_approvals()["approvals"]


@pytest.mark.parametrize("request_kind", ["pair_fallback", "unmarked", "old_window", "disconnected"])
async def test_only_manual_connect_updates_the_account(tmp_path, monkeypatch, request_kind):
    async with two(tmp_path, monkeypatch) as pc:
        path = f"/api/connect/devices/{pc.device}/connect"
        pc.asked.store.bind_approved_client(pc.jkt, "previous")
        if request_kind == "pair_fallback":
            async def old_hello(line):
                raise ConnectError(409, "update_needed", "Older host")

            monkeypatch.setattr(connect_own.Line, "check_resume", old_hello)
            assert (await pc.screen("POST", path, json={"requested_role": "pair"}))[0] == 200
        elif request_kind == "disconnected":
            await pc.asking.disconnect_device(pc.device)
            for body in ({}, {"manual_connect": "true"}, {"manual_connect": 1}):
                status, answer = await pc.screen("POST", path, json=body)
                assert status == 409 and answer["error"]["code"] == "refresh_needed"
                assert "Refresh" in answer["detail"] and "Connect" in answer["detail"]
                assert await _auto_connect(pc.asking, pc.device) is False
        else:
            if request_kind == "old_window":
                await _move_both(pc, Person("ana@example.test"))
            assert (await pc.screen("POST", path, json={}))[0] == 200
            assert pc.asking.store.get_saved_device(pc.device)["owner_user_id"] == pc.who.user_id
        assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == "previous"
        assert (await pc.screen("POST", path, json={"manual_connect": True}))[0] == 200
        assert await _auto_connect(pc.asking, pc.device) is True
        assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == pc.asking.store.get_saved_device(pc.device)["owner_user_id"]


@pytest.mark.parametrize("card", [True, False])
async def test_an_unmarked_connection_gets_chat_and_only_a_card_binds_the_host(tmp_path, monkeypatch, card):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path = f"/api/connect/devices/{pc.device}/connect"
        if card:
            assert (await pc.screen("POST", path, json={}))[0] == 202
            pc.asked.approve_request(pc.asked.list_approvals()["approvals"][0]["approval_id"])
        else:
            await pc.asked.update_settings({"require_device_approval": False})
        status, answer = await pc.screen("POST", path, json={})
        assert status == 200 and answer["status"] == "connected" and answer["credential"]
        assert not pc.asking.store.get_saved_device(pc.device)["owner_user_id"]
        assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == (pc.who.user_id if card else "")


def _connect_target(pc, role):
    if role == "peer":
        return "/api/connect/peer-links", {"device_id": pc.device}
    return f"/api/connect/devices/{pc.device}/connect", {}


def _as_caller(monkeypatch, auth):
    def resolve(self, headers, scope, lan):
        if auth.get("remote"):
            scope["client"] = (ingress.LISTENER_SOURCE, 50000)
        return auth, False, False, None, None

    monkeypatch.setattr(api_auth.ApiAuth, "_resolve", resolve)


@pytest.mark.parametrize(("path", "operation"), [
    ("approvals/a/approve", "approve_request"),
    ("pairing-codes", "create_pairing_code"),
    ("pairing-link", "create_pairing_link"),
    ("direct-pairing/create", "create_direct_pairing"),
])
async def test_approval_and_code_issue_require_owner_session_here_or_away(tmp_path, monkeypatch, path, operation):
    app = make_app(tmp_path, monkeypatch)
    window = await Screen.open(app)
    machine = Screen(app, Authorization=f"Bearer {token()}")
    monkeypatch.setattr(approval_policy, "load", lambda: {**approval_policy.DEFAULT, "mode": "none"})
    action = (Mock if operation == "approve_request" else AsyncMock)(return_value={"ok": True})
    app.state.connect_manager = SimpleNamespace(**{operation: action})
    url = f"/api/connect/{path}"
    assert (await Screen(app)("POST", url))[0] == 401
    status, refused = await machine("POST", url)
    assert status == 403 and refused["needs"] == "session"
    with monkeypatch.context() as caller:
        _as_caller(caller, {"kind": "tailnet"})
        assert (await window("POST", url))[0] == 403
    action.assert_not_called()
    assert await window("POST", url) == (200, {"ok": True})
    _as_caller(monkeypatch, {"kind": "session", "session": "away", "remote": True})
    assert await window("POST", url) == (200, {"ok": True})
    assert action.call_count == 2


@pytest.mark.parametrize("mode", ["none", "all"])
@pytest.mark.parametrize("direct", [False, True])
async def test_redeem_requires_a_local_session(tmp_path, monkeypatch, mode, direct):
    async with two(tmp_path, monkeypatch) as pc:
        pc.asked.store.bind_approved_client(pc.jkt, "previous")
        await pc.asking.disconnect_device(pc.device)
        saved = pc.asking.store.get_saved_device(pc.device)["owner_user_id"]
        monkeypatch.setattr(approval_policy, "load", lambda: {**approval_policy.DEFAULT, "mode": mode})
        if direct:
            path = "/api/connect/direct-pairing/redeem"
            body = {"pairing_code": cp.encode_offline_pairing_code({
                "endpoints": ["https://desk.example.test"], "environment_id": "env-there",
                "credential": "synthetic", "expires_at": 4102444800,
            })}
            monkeypatch.setattr(LocalDeviceProxy, "select_transport", AsyncMock(return_value="direct"))
        else:
            path = "/api/connect/pairing-codes/redeem"
            body = {"code": (await pc.asked.create_pairing_code())["code"]}
        manager = AsyncMock(wraps=connect_api._manager)
        monkeypatch.setattr(connect_api, "_manager", manager)
        for auth in ({"kind": "token"}, {"kind": "tailnet"}, {"kind": "session", "session": "away", "remote": True}):
            with monkeypatch.context() as caller:
                _as_caller(caller, auth)
                status, answer = await pc.screen("POST", path, json=body)
            assert status == 403
            if auth.get("remote"):
                assert answer["error"]["code"] == "this_computer_only"
            manager.assert_not_called()
            assert pc.asking.store.was_disconnected(pc.device)
            assert pc.asking.store.get_saved_device(pc.device)["owner_user_id"] == saved
            assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == "previous"
        status, done = await pc.screen("POST", path, json=body)
        assert status == 200 and done["status"] == "connected"
        manager.assert_awaited_once()


@pytest.mark.parametrize("role", ["client", "peer"])
@pytest.mark.parametrize("unmarked_role", ["client", "peer"])
async def test_unmarked_request_preserves_manual_wait(tmp_path, monkeypatch, role, unmarked_role):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, target = _connect_target(pc, role)
        old_window = await Screen.open(pc.here)
        monkeypatch.setattr(pc.asking.engine, "link_peer", AsyncMock())
        status, waiting = await pc.screen("POST", path, json={**target, "manual_connect": True})
        assert status == 202
        with monkeypatch.context() as caller:
            ask = AsyncMock(wraps=pc.asking.connect_device)
            caller.setattr(pc.asking, "connect_device", ask)
            other_path, other_target = _connect_target(pc, unmarked_role)
            status, answer = await old_window("POST", other_path, json=other_target)
            assert status == 409 and answer["error"]["code"] == "refresh_needed"
            ask.assert_not_called()
        pc.asked.approve_request(waiting["approval_id"])
        status, done = await pc.screen("POST", path, json={**target, "wait_id": waiting["wait_id"]})
        assert (status, done["status"]) == (200, "linked" if role == "peer" else "connected")


@pytest.mark.parametrize("role", ["client", "peer"])
@pytest.mark.parametrize("approved", [False, True])
async def test_a_click_outranks_an_unmarked_request_answered_first(tmp_path, monkeypatch, role, approved):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, target = _connect_target(pc, role)
        monkeypatch.setattr(pc.asking.engine, "link_peer", AsyncMock())
        ask, clicked, answered = pc.asking.connect_device, asyncio.Event(), asyncio.Event()

        async def held(*args, manual_connect=False, _wait=None, **kwargs):
            if manual_connect:
                clicked.set()
                await answered.wait()
            return await ask(*args, manual_connect=manual_connect, _wait=_wait, **kwargs)

        monkeypatch.setattr(pc.asking, "connect_device", held)
        click = asyncio.create_task(pc.screen("POST", path, json={**target, "manual_connect": True}))
        await clicked.wait()
        status, old = await pc.screen("POST", path, json=target)
        assert status == 202
        if approved:
            pc.asked.approve_request(old["approval_id"])
        answered.set()
        status, done = await click
        if not approved:
            assert status == 202
            # 밀려난 옛 창은 누른 대기를 건드리지 못한다.
            status, answer = await pc.screen("POST", path, json=target)
            assert status == 409 and answer["error"]["code"] == "refresh_needed"
            pc.asked.approve_request(done["approval_id"])
            status, done = await pc.screen("POST", path, json={**target, "wait_id": done["wait_id"]})
        assert (status, done["status"]) == (200, "linked" if role == "peer" else "connected")


@pytest.mark.parametrize("role", ["client", "peer"])
@pytest.mark.parametrize("end", ["logout", "disconnect", "remove"])
async def test_late_click_preserves_wait_started_after_teardown(tmp_path, monkeypatch, role, end):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, target = _connect_target(pc, role)
        ask = pc.asking.connect_device
        ready, release = asyncio.Event(), asyncio.Event()

        async def hold_first_answer(*args, **kwargs):
            result = await ask(*args, **kwargs)
            if kwargs.get("manual_connect") and not ready.is_set():
                assert result[0] == 202
                ready.set()
                await release.wait()
            return result

        monkeypatch.setattr(pc.asking, "connect_device", hold_first_answer)
        click = asyncio.create_task(pc.screen("POST", path, json={**target, "manual_connect": True}))
        try:
            await asyncio.wait_for(ready.wait(), timeout=10)
            if end == "logout":
                await pc.asking.logout()
                pc.relay.sign_in(pc.asking, pc.who)
            else:
                if end == "disconnect":
                    await pc.asking.disconnect_device(pc.device)
                else:
                    await _remove_and_return(pc.asking, pc.asked)
                # 끊은 뒤에는 사람이 다시 이어야 옛 창도 물을 수 있다. 호스트는 승인을 다시 묻도록 한다.
                await connect(pc.asking, pc.asked)
                await pc.asked.revoke_client(pc.jkt)
            status, pending = await pc.screen("POST", path, json=target)
            assert status == 202
            fresh = pc.asking._approval_waits[pc.device, role]
        finally:
            release.set()
            status, answer = await click
        assert status == 409 and answer["error"]["code"] == "approval_wait_ended"
        # 번호 없는 조회도 새 대기를 다시 만들지 않고 이어야 한다.
        status, again = await pc.screen("POST", path, json=target)
        assert status == 202 and again["approval_id"] == pending["approval_id"]
        assert pc.asking._approval_waits[pc.device, role] is fresh


@pytest.mark.parametrize("role", ["client", "peer"])
@pytest.mark.parametrize("mode", ["none", "all"])
async def test_every_connect_and_wait_requires_a_local_session(tmp_path, monkeypatch, role, mode):
    async with two(tmp_path, monkeypatch) as pc:
        pc.asked.store.bind_approved_client(pc.jkt, "previous")
        await pc.asking.disconnect_device(pc.device)
        path, target = _connect_target(pc, role)
        monkeypatch.setattr(approval_policy, "load", lambda: {**approval_policy.DEFAULT, "mode": mode})
        manager = AsyncMock(wraps=connect_api._manager)
        monkeypatch.setattr(connect_api, "_manager", manager)
        monkeypatch.setattr(pc.asking.engine, "link_peer", AsyncMock())

        # 인증을 마친 다섯 신원을 주입한다. 원격 주인은 리스너 쪽에서 온 세션이다.
        for auth in ({"kind": "token"}, {"kind": "tailnet"}, {"kind": "session", "session": "away", "remote": True},
                     {"kind": "account", "access_role": "viewer", "relay": True}, {"kind": "device"}):
            _as_caller(monkeypatch, auth)
            for body in ({}, {"manual_connect": True}, {"wait_id": "unknown"}, {"wait_id": None}):
                status, answer = await pc.screen("POST", path, json={**target, **body})
                assert status == 403, (auth["kind"], body, status)
                if auth.get("remote"):
                    assert answer["error"]["code"] == "this_computer_only"
                    assert answer["detail"] == "Open Nabla on this computer to do this"
                manager.assert_not_called()
                assert pc.asked.store.get_approved_client(pc.jkt)["owner_user_id"] == "previous"
                assert pc.asking.store.was_disconnected(pc.device)


@pytest.mark.parametrize("end", ["disconnect", "remove", "logout"])
async def test_a_delegation_that_finishes_after_teardown_is_taken_back(tmp_path, monkeypatch, end):
    async with two(tmp_path, monkeypatch) as pc:
        path, target = _connect_target(pc, "peer")
        linking, answer = asyncio.Event(), asyncio.Event()

        async def link(**_):
            linking.set()
            await answer.wait()

        unlink = AsyncMock()
        monkeypatch.setattr(pc.asking.engine, "link_peer", link)
        monkeypatch.setattr(pc.asking.engine, "unlink_peer", unlink)
        click = asyncio.create_task(pc.screen("POST", path, json={**target, "manual_connect": True}))
        try:
            await asyncio.wait_for(linking.wait(), timeout=10)
            await {"disconnect": lambda: pc.asking.disconnect_device(pc.device), "remove": lambda: pc.asking.delete_device(pc.device),
                   "logout": pc.asking.logout}[end]()
        finally:
            answer.set()
            status, _ = await click
        assert status == (401 if end == "logout" else 409)
        unlink.assert_awaited_once_with("env-there")
        saved = pc.asking.store.get_saved_device(pc.device)
        assert saved is None if end == "remove" else not saved["peer_linked"]


@pytest.mark.parametrize("outcome", ["refuse", "timeout", "logout_timeout", "lost_link_reply", "cancel", "superseded"])
async def test_peer_cleanup_preserves_teardown_and_new_links(tmp_path, monkeypatch, outcome):
    async with two(tmp_path, monkeypatch) as pc:
        manager = pc.asking
        path, target = _connect_target(pc, "peer")
        linked = {}
        began, reply, next_connected = asyncio.Event(), asyncio.Event(), asyncio.Event()
        connect_peer = manager.connect_or_wait
        failing = outcome in ("refuse", "timeout", "logout_timeout")

        async def connected(*args, **kwargs):
            result = await connect_peer(*args, **kwargs)
            if began.is_set():
                next_connected.set()
            return result

        async def link(**kwargs):
            linked[kwargs["expected_environment_id"]] = "new" if began.is_set() else "old"
            if not began.is_set():
                began.set()
                await reply.wait()
                if outcome == "lost_link_reply":
                    raise ConnectError(502, "engine_unreachable", "No reply")
            return {}

        async def unlink(environment):
            if failing:
                raise ConnectError(503 if outcome == "refuse" else 502, "engine_error", "Try later")
            linked.pop(environment, None)
            return {}

        def click():
            return pc.screen("POST", path, json={**target, "manual_connect": True})

        undo = AsyncMock(side_effect=unlink)
        monkeypatch.setattr(manager, "connect_or_wait", connected)
        monkeypatch.setattr(manager.engine, "link_peer", link)
        monkeypatch.setattr(manager.engine, "unlink_peer", undo)
        old = asyncio.create_task(manager.enable_peer_link(pc.device, manual_connect=True) if outcome == "cancel" else click())
        new = None
        try:
            await asyncio.wait_for(began.wait(), 10)
            if outcome == "logout_timeout":
                await manager.logout()
            else:
                await manager.disconnect_device(pc.device)
            assert pc.device not in manager._proxies
            if outcome == "superseded":
                new = asyncio.create_task(click())
                await asyncio.wait_for(next_connected.wait(), 10)
            if outcome == "cancel":
                old.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await old
        finally:
            reply.set()
            if new:
                assert (await new)[0] == 200
        if outcome != "cancel":
            status, body = await old
            assert (status, body["error"]["code"]) == (
                (401, "not_signed_in") if outcome == "logout_timeout" else (409, "device_disconnected")
            )
        if failing:
            undo.assert_awaited_with("env-there")
            assert linked == {"env-there": "old"}
            with closing(ConnectStore(manager.store.connect_dir)) as reopened:
                assert reopened.list_pending_peer_unlinks() == ["env-there"]
            failing = False
            manager.notify_engine_ready()
            await _wait_until(lambda: not manager.store.list_pending_peer_unlinks())
        assert linked == ({"env-there": "new"} if new else {})
        assert manager.store.get_saved_device(pc.device)["peer_linked"] is bool(new)


@pytest.mark.parametrize("end", ["switch", "remove"])
async def test_a_card_left_from_before_cannot_be_approved(tmp_path, monkeypatch, end):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        status, waiting = await pc.asking.connect_device(pc.device, manual_connect=True)
        assert (status, waiting["status"]) == (202, "approval_required")
        if end == "switch":
            await _move_both(pc, Person("ana@example.test"))
        else:
            await pc.asked.delete_device(pc.asking.store.get_or_create_device_key()[2])
        assert pc.asked.list_approvals()["approvals"] == []
        with pytest.raises(ConnectError) as caught:
            pc.asked.approve_request(waiting["approval_id"])
        assert (caught.value.status, caught.value.code) == (404, "approval_not_found")
        assert not pc.asked.store.is_client_approved(pc.jkt)


async def test_a_card_is_approved_only_by_the_account_it_was_asked_under(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        await pc.asking.connect_device(pc.device, manual_connect=True)
        store, card = pc.asked.store, pc.asked.list_approvals()["approvals"][0]["approval_id"]
        for other in ("", "someone-else"):
            assert store.approve_pending(card, owner_user_id=other) is None
        assert not store.is_client_approved(pc.jkt)
        assert pc.asked.approve_request(card)["ok"]
        # 다른 계정으로 다시 청하면 앞의 카드를 잇지 않고 새 번호로 묻는다.
        ask = dict(client_jkt=pc.jkt, client_device_id="dev_laptop", client_label="Laptop", client_jwk=pc.asking.store.get_or_create_dpop_key()[1],
                   verification_code="A7K-9QM")
        first, again, other = (store.create_or_get_pending_approval(**ask, owner_user_id=who)["approval_id"] for who in ("one", "one", "two"))
        assert first == again != other
        assert [row["approval_id"] for row in store.list_pending_approvals()] == [other]


@pytest.mark.parametrize("when", ["before_delete", "during_delete", "delete_succeeded"])
async def test_removal_blocks_pending_card_writes(tmp_path, monkeypatch, when):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        host = pc.asked
        laptop = pc.asking.store.get_or_create_device_key()[2]
        verify = host.host_runner._verify_mint_assertion_with_jwks
        verified, release = asyncio.Event(), asyncio.Event()
        deleting, finish = asyncio.Event(), asyncio.Event()

        async def delayed(*args, **kwargs):
            result = await verify(*args, **kwargs)
            verified.set()
            await release.wait()
            return result

        async def unavailable(*args, **kwargs):
            deleting.set()
            await finish.wait()
            return httpx.Response(503)

        monkeypatch.setattr(host.host_runner, "_verify_mint_assertion_with_jwks", delayed)
        removing = None
        if when != "delete_succeeded":
            monkeypatch.setattr(httpx.AsyncClient, "delete", unavailable)
        if when == "during_delete":
            removing = asyncio.create_task(host.delete_device(laptop))
            await asyncio.wait_for(deleting.wait(), 10)
        asking = asyncio.create_task(pc.asking.connect_device(pc.device, manual_connect=True))
        try:
            await asyncio.wait_for(verified.wait(), 10)
            if when == "delete_succeeded":
                assert (await host.delete_device(laptop))["ok"]
            elif when == "before_delete":
                removing = asyncio.create_task(host.delete_device(laptop))
                await asyncio.wait_for(deleting.wait(), 10)
            assert host.store.was_disconnected(laptop)
            release.set()
            assert await refused(asking) == (403, "approval_denied")
            assert not host.list_approvals()["approvals"]
        finally:
            release.set()
            finish.set()
            await asyncio.gather(asking, return_exceptions=True)
            if removing is not None:
                assert await refused(removing) == (503, "device_delete_failed")
        assert not host.host_runner._may_resume(pc.jkt, pc.who.user_id)


@pytest.mark.parametrize("role", ["client", "peer"])
async def test_removed_wait_cannot_open_another_card(tmp_path, monkeypatch, role):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, target = _connect_target(pc, role)
        status, first = await pc.screen("POST", path, json={**target, "manual_connect": True})
        assert status == 202
        laptop = pc.asking.store.get_or_create_device_key()[2]
        with monkeypatch.context() as patch:
            patch.setattr(httpx.AsyncClient, "delete", AsyncMock(return_value=httpx.Response(503)))
            assert await refused(pc.asked.delete_device(laptop)) == (503, "device_delete_failed")
        assert not pc.asked.list_approvals()["approvals"]
        status, body = await pc.screen("POST", path, json={**target, "wait_id": first["wait_id"]})
        assert (status, body["error"]["code"]) == (409, "approval_wait_ended")
        assert not pc.asked.list_approvals()["approvals"]
        assert not pc.asked.store.is_client_approved(pc.jkt)


@pytest.mark.parametrize("role", ["client", "peer"])
@pytest.mark.parametrize("when", ["before_the_answer", "during_the_answer"])
async def test_removal_after_approval_ends_the_wait(tmp_path, monkeypatch, role, when):
    """승인은 지운 뒤에도 남지만, 지우기 전에 시작한 기다림이 그 승인으로 붙지는 않는다."""
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, target = _connect_target(pc, role)
        link = AsyncMock(return_value={})
        monkeypatch.setattr(pc.asking.engine, "link_peer", link)
        status, waiting = await pc.screen("POST", path, json={**target, "manual_connect": True})
        assert status == 202
        assert pc.asked.approve_request(waiting["approval_id"])["ok"]
        laptop = pc.asking.store.get_or_create_device_key()[2]
        issue = pc.asked.engine._mint_credential_fn

        def remove():
            pc.asked.store.disconnect_device(laptop, both_directions=True)

        async def remove_while_issuing(*args, **kwargs):
            remove()
            return await issue(*args, **kwargs)

        with monkeypatch.context() as patch:
            if when == "before_the_answer":
                remove()
            else:
                patch.setattr(pc.asked.engine, "_mint_credential_fn", remove_while_issuing)
            for _ in range(2):
                status, answer = await pc.screen("POST", path, json={**target, "wait_id": waiting["wait_id"]})
                assert (status, answer["error"]["code"]) == (409, "approval_wait_ended")
        assert pc.asked.store.was_disconnected(laptop)
        assert pc.device not in pc.asking._proxies and pc.asking.store.get_saved_device(pc.device) is None
        link.assert_not_called()
        assert not pc.asked.list_approvals()["approvals"]
        # 지운 뒤에 사람이 다시 누른 것은 새 요청이다.
        status, done = await pc.screen("POST", path, json={**target, "manual_connect": True})
        assert (status, done["status"]) == (200, "linked" if role == "peer" else "connected")


def _chat_there(pc, monkeypatch):
    """부탁받는 쪽의 채팅 엔진이 자격마다 번호를 붙인다. 거둔 번호는 `withdrawn` 에 남는다."""
    chat = Chat()
    chat.withdrawn = []

    async def mint(*args, **kwargs):
        return {**await chat.mint(*args, **kwargs), "environmentId": "env-there"}

    async def withdraw(credential_id):
        chat.withdrawn.append(credential_id)
        return chat.take_back(credential_id)

    monkeypatch.setattr(pc.asked.engine, "_mint_credential_fn", mint)
    monkeypatch.setattr(pc.asked.engine, "_revoke_client_fn", chat.revoke)
    monkeypatch.setattr(pc.asked.engine, "withdraw_credential", withdraw)
    monkeypatch.setattr(pc.asking.engine, "link_peer", AsyncMock(return_value={}))
    return chat


@pytest.mark.parametrize("asked", ["client", "peer", "client_without_approval", "resume"])
async def test_removal_while_the_answer_waits_to_be_sent(tmp_path, monkeypatch, asked):
    """자격을 받은 뒤에도 답은 앞선 답이 나가기를 기다린다. 그동안 지운 컴퓨터에는 보내지 않고 그 자격만 거둔다."""
    async with two(tmp_path, monkeypatch, connected=asked == "resume") as pc:
        chat = _chat_there(pc, monkeypatch)
        path, target = _connect_target(pc, "peer" if asked == "peer" else "client")
        if asked == "resume":
            body = {"requested_role": "resume"}
        else:
            status, waiting = await pc.screen("POST", path, json={**target, "manual_connect": True})
            assert status == 202
            body = {**target, "wait_id": waiting["wait_id"]}
            if asked == "client_without_approval":
                pc.asked.store.update_settings({"require_device_approval": False})
            else:
                assert pc.asked.approve_request(waiting["approval_id"])["ok"]
        laptop = pc.asking.store.get_or_create_device_key()[2]
        runner = pc.asked.host_runner
        heartbeat = runner._heartbeat

        async def behind_another_answer(*frames, **kwargs):
            if not (frames and frames[0].get("status") == "minted"):
                return await heartbeat(*frames, **kwargs)
            async with runner._ws_send_lock:
                sending = asyncio.create_task(heartbeat(*frames, **kwargs))
                await asyncio.sleep(0)
                pc.asked._begin_device_teardown(laptop)
                pc.asked.store.disconnect_device(laptop, both_directions=True)
                pc.asked._end_device_teardown(laptop)
            return await sending

        approved = pc.asked.store.is_client_approved(pc.jkt)
        monkeypatch.setattr(runner, "_heartbeat", behind_another_answer)
        status, answer = await pc.screen("POST", path, json=body)
        assert (status, answer["error"]["code"]) == (
            (403, "approval_denied") if asked == "resume" else (409, "approval_wait_ended"))
        await _wait_until(lambda: chat.withdrawn == ["id-cred-1"])
        assert chat.issued == 1 and pc.asked.store.is_client_approved(pc.jkt) is approved
        pc.asking.engine.link_peer.assert_not_called()
        if asked != "resume":
            assert pc.device not in pc.asking._proxies and pc.asking.store.get_saved_device(pc.device) is None
        assert not pc.asked.store.list_pending_revocations()


@pytest.mark.parametrize("role,newer", [("client", "peer"), ("peer", "client")])
@pytest.mark.parametrize("card", ["replaced", "denied"])
async def test_a_wait_only_goes_on_with_its_own_card(tmp_path, monkeypatch, role, newer, card):
    """다른 카드로 승인된 기기라도, 밀려났거나 거절된 카드로 기다리던 요청은 하지 않는다."""
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        chat = _chat_there(pc, monkeypatch)
        path, target = _connect_target(pc, role)
        status, old = await pc.screen("POST", path, json={**target, "manual_connect": True})
        assert status == 202
        window = await Screen.open(pc.here)
        newer_path, newer_target = _connect_target(pc, newer)
        fresh = {**newer_target, "manual_connect": True}
        if card == "denied":
            assert pc.asked.deny_request(old["approval_id"])["ok"]
            assert (await window("POST", newer_path, json=fresh))[0] == 403  # 거절은 그 기기에 한 번 알린다
        status, new = await window("POST", newer_path, json=fresh)
        assert status == 202 and new["approval_id"] != old["approval_id"]
        assert pc.asked.approve_request(new["approval_id"])["ok"]

        status, answer = await pc.screen("POST", path, json={**target, "wait_id": old["wait_id"]})
        assert (status, answer["error"]["code"]) == (
            (403, "approval_denied") if card == "denied" else (409, "approval_wait_ended"))
        assert chat.issued == 0
        pc.asking.engine.link_peer.assert_not_called()
        assert (await window("POST", newer_path, json={**newer_target, "wait_id": new["wait_id"]}))[0] == 200


async def test_fresh_click_after_removal_can_be_approved(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, _ = _connect_target(pc, "client")
        status, first = await pc.screen("POST", path, json={"manual_connect": True})
        assert status == 202
        await pc.asking.update_settings({"host_enabled": True})
        assert await pc.asking.host_runner.wait_connected(timeout=8.0)
        await _remove_and_return(pc.asked, pc.asking)
        status, new = await pc.screen("POST", path, json={"manual_connect": True})
        assert status == 202 and new["approval_id"] != first["approval_id"]
        assert pc.asked.approve_request(new["approval_id"])["ok"]
        status, done = await pc.screen("POST", path, json={"wait_id": new["wait_id"]})
        assert (status, done["status"]) == (200, "connected")
        assert pc.asked.host_runner._may_resume(pc.jkt, pc.who.user_id)


def _insert_078_card(db, public):
    # 0.7.8 은 계정 칸을 모른다. 새 DB 를 다시 열어도 이 칸은 쓰지 않는다.
    db.execute("""
        INSERT INTO pending_approvals (
            approval_id, client_jkt, client_device_id, client_label, client_jwk_json,
            verification_code, requested_role, created_at, expires_at, status
        ) VALUES ('apr_legacy', ?, 'dev_sample', 'Sample', ?, 'ABC-DEF', 'client', 1, 4102444800, 'pending')
    """, (cp.compute_dpop_jkt(public), json.dumps(public)))


def test_upgrade_expires_078_cards_without_an_account(tmp_path):
    public = cp.dpop_public_jwk(cp.generate_dpop_keypair()[1])
    with closing(ConnectStore(tmp_path)) as store:
        store._conn.execute("ALTER TABLE pending_approvals DROP COLUMN owner_user_id")
        _insert_078_card(store._conn, public)
    with closing(ConnectStore(tmp_path)) as store:
        assert not store.list_pending_approvals()
        assert store.approve_pending("apr_legacy", owner_user_id="") is None
        assert store.approve_pending("apr_legacy", owner_user_id="new") is None
        assert not store.is_client_approved(cp.compute_dpop_jkt(public))


async def test_signing_out_blocks_both_current_and_ownerless_cards(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        host = pc.asked
        _, pending = await pc.asking.connect_device(pc.device, manual_connect=True)
        public = cp.dpop_public_jwk(cp.generate_dpop_keypair()[1])
        started, release = asyncio.Event(), asyncio.Event()

        async def hold(*args):
            started.set()
            await release.wait()

        monkeypatch.setattr(host, "_leave_account", hold)
        signing_out = asyncio.create_task(host.logout())
        try:
            await asyncio.wait_for(started.wait(), 10)
            with closing(sqlite3.connect(host.store.db_path)) as db, db:
                _insert_078_card(db, public)
            for card in (pending["approval_id"], "apr_legacy"):
                with pytest.raises(ConnectError) as denied:
                    host.approve_request(card)
                assert denied.value.status == 404
            assert not host.store.is_client_approved(cp.compute_dpop_jkt(public))
            assert not host.store.is_client_approved(pc.jkt)
        finally:
            release.set()
            await signing_out
        assert not host.list_approvals()["approvals"]


async def test_signing_out_blocks_incoming_cards(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        host = pc.asked
        stop = host.host_runner.stop
        started, release = asyncio.Event(), asyncio.Event()

        async def hold():
            started.set()
            await release.wait()
            await stop()

        monkeypatch.setattr(host.host_runner, "stop", hold)
        monkeypatch.setattr(host, "_leave_account", AsyncMock())
        signing_out = asyncio.create_task(host.logout())
        try:
            await asyncio.wait_for(started.wait(), 10)
            assert await refused(pc.asking.connect_device(pc.device, manual_connect=True)) == (403, "approval_denied")
            assert not host.list_approvals()["approvals"]
        finally:
            release.set()
            await signing_out
        assert not host.list_approvals()["approvals"]


async def test_only_a_new_click_can_change_the_role_on_a_pending_card(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        peer, target = _connect_target(pc, "peer")
        client, _ = _connect_target(pc, "client")
        assert (await pc.screen("POST", peer, json=target))[0] == 202
        status, first = await pc.screen("POST", client, json={"manual_connect": True})
        assert status == 202 and first["wait_id"]
        status, refused = await pc.screen("POST", peer, json=target)
        assert status == 409 and refused["error"]["code"] == "refresh_needed"
        status, second = await pc.screen("POST", peer, json={**target, "manual_connect": True})
        assert status == 202 and second["approval_id"] != first["approval_id"]
        cards = pc.asked.list_approvals()["approvals"]
        assert [(card["requested_role"], card["approval_id"]) for card in cards] == [("peer", second["approval_id"])]


@pytest.mark.parametrize("role", ["client", "peer"])
async def test_unmarked_wait_has_no_id_and_can_poll_without_one(tmp_path, monkeypatch, role):
    # 방금 물었으면(기다린 시간의 4분의 1) 상대에게 다시 묻지 않고 앞선 답을 준다. 여기서는 승인하자마자 다시 묻는다.
    monkeypatch.setattr("backend.connect_client._APPROVAL_ASK_S", 0)
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, target = _connect_target(pc, role)
        monkeypatch.setattr(pc.asking.engine, "link_peer", AsyncMock())
        other = await Screen.open(pc.here)
        status, waiting = await pc.screen("POST", path, json=target)
        assert status == 202 and "wait_id" not in waiting
        status, again = await other("POST", path, json=target)
        assert status == 202 and "wait_id" not in again
        assert again["approval_id"] == waiting["approval_id"]
        status, answer = await pc.screen("POST", path, json={**target, "wait_id": "unknown"})
        assert status == 409 and answer["error"]["code"] == "approval_wait_ended"
        pc.asked.approve_request(waiting["approval_id"])
        status, done = await pc.screen("POST", path, json=target)
        assert (status, done["status"]) == (200, "linked" if role == "peer" else "connected")


@pytest.mark.parametrize("role", ["client", "peer"])
async def test_only_the_starting_browser_session_can_finish_approval(tmp_path, monkeypatch, role):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path, target = _connect_target(pc, role)
        link = AsyncMock()
        monkeypatch.setattr(pc.asking.engine, "link_peer", link)
        other = await Screen.open(pc.here)
        await pc.asking.disconnect_device(pc.device)
        status, waiting = await pc.screen("POST", path, json={**target, "manual_connect": True})
        assert status == 202 and waiting["status"] == "approval_required"
        retry = {**target, "wait_id": waiting["wait_id"]}
        pc.asked.approve_request(waiting["approval_id"])
        status, answer = await other("POST", path, json=retry)
        assert status == 409 and answer["error"]["code"] == "approval_wait_ended"
        assert answer == (await other("POST", path, json={**target, "wait_id": "unknown"}))[1]
        assert pc.asking.store.was_disconnected(pc.device)
        link.assert_not_called()
        status, done = await pc.screen("POST", path, json=retry)
        assert (status, done["status"]) == (200, "linked" if role == "peer" else "connected")
        assert link.await_count == (1 if role == "peer" else 0)
        assert pc.asking.store.was_disconnected(pc.device) == (role == "peer")


@pytest.mark.parametrize("role", ["client", "peer"])
@pytest.mark.parametrize("end", ["disconnect", "remove", "logout", "timeout"])
async def test_approval_retry_only_continues_a_live_wait(tmp_path, monkeypatch, role, end):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path = f"/api/connect/devices/{pc.device}/connect"
        target = {}
        linked = []

        async def link_peer(**kwargs):
            linked.append(kwargs["expected_environment_id"])

        monkeypatch.setattr(pc.asking.engine, "link_peer", link_peer)
        if role == "peer":
            path = "/api/connect/peer-links"
            target = {"device_id": pc.device}

        async def post(**body):
            return await pc.screen("POST", path, json={**target, **body})

        # 지운 주소가 이미 없는 컴퓨터도 기다리는 동안에는 다시 켜지지 않는다.
        await pc.asking.disconnect_device(pc.device)
        status, waiting = await post(manual_connect=True)
        assert status == 202
        pc.asked.approve_request(pc.asked.list_approvals()["approvals"][0]["approval_id"])
        if end == "remove":
            await _remove_and_return(pc.asking, pc.asked)
        elif end == "logout":
            await pc.asking.logout()
            pc.relay.sign_in(pc.asking, pc.who)
        elif end == "disconnect":
            await pc.asking.disconnect_device(pc.device)
        else:
            pc.asking._approval_waits[pc.device, role].since -= cp.PENDING_APPROVAL_TTL_S

        for _ in range(2):
            status, body = await post(wait_id=waiting["wait_id"])
            assert status == 409 and body["error"]["code"] == "approval_wait_ended"
            assert pc.device not in pc.asking._proxies and not linked
            assert pc.asking.store.get_saved_device(pc.device) is None
            assert pc.asking.store.was_disconnected(pc.device)
        assert (await post(manual_connect=True))[0] == 200
        assert pc.device in pc.asking._proxies
        assert pc.asking.store.was_disconnected(pc.device) == (role == "peer")
        assert linked == (["env-there"] if role == "peer" else [])


async def test_approval_wait_is_bound_to_one_device_role_and_attempt(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path = f"/api/connect/devices/{pc.device}/connect"

        async def post(**body):
            return await pc.screen("POST", path, json=body)

        await pc.asking.disconnect_device(pc.device)
        status, pending = await post(manual_connect=True)
        assert status == 202
        wait_id = pending["wait_id"]
        assert wait_id and wait_id != pending["approval_id"]
        for wrong in ({"wait_id": "unknown"}, {"wait_id": ""}, {"wait_id": None},
                      {"wait_id": wait_id, "requested_role": "peer"}):
            status, error = await post(**wrong)
            assert (status, error["error"]["code"]) == (409, "approval_wait_ended")
        assert (await pc.screen("POST", "/api/connect/devices/other/connect", json={"wait_id": wait_id}))[0] == 409
        assert (await post(wait_id=wait_id))[1]["wait_id"] == wait_id
        status, fresh = await post(manual_connect=True)
        assert status == 202 and fresh["wait_id"] != wait_id
        assert (await post(wait_id=wait_id))[0] == 409
        pc.asked.approve_request(pc.asked.list_approvals()["approvals"][0]["approval_id"])
        signed = []
        sign = cp.sign_client_mint_proof

        def record(*args, **kwargs):
            signed.append(kwargs["manual_connect"])
            return sign(*args, **kwargs)

        monkeypatch.setattr(cp, "sign_client_mint_proof", record)
        assert (await post(wait_id=fresh["wait_id"]))[0] == 200
        assert signed == [False]
        assert not pc.asking.store.was_disconnected(pc.device)
        assert await _auto_connect(pc.asking, pc.device)
        assert (await post(wait_id=fresh["wait_id"]))[0] == 409


async def test_wait_must_still_be_live_when_the_answer_arrives(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        path = f"/api/connect/devices/{pc.device}/connect"
        await pc.asking.disconnect_device(pc.device)
        status, pending = await pc.screen("POST", path, json={"manual_connect": True})
        assert status == 202
        pc.asked.approve_request(pc.asked.list_approvals()["approvals"][0]["approval_id"])
        post = httpx.AsyncClient.post

        async def last_answer(client, url, **kwargs):
            response = await post(client, url, **kwargs)
            if url.endswith("/mint"):
                pc.asking._approval_waits[pc.device, "client"].since -= cp.PENDING_APPROVAL_TTL_S
            return response

        monkeypatch.setattr(httpx.AsyncClient, "post", last_answer)
        status, body = await pc.screen("POST", path, json={"wait_id": pending["wait_id"]})
        assert status == 409 and body["error"]["code"] == "approval_wait_ended"
        assert pc.asking.store.was_disconnected(pc.device)
        assert pc.device not in pc.asking._proxies


async def test_resume_will_not_mint_on_an_older_host(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        async def old_hello(tunnel, question, body=b""):
            assert question.is_hello
            return Answer(200, b'{"opens":["organizations"]}')

        monkeypatch.setattr(connect_own.Line, "_exchange", staticmethod(old_hello))
        assert await refused(pc.asking.connect_or_wait(pc.device, requested_role="resume")) == (409, "update_needed")
        saved = pc.asking.store.get_saved_device(pc.device)
        sign = cp.sign_client_mint_proof
        flags = []

        def record(*args, **kwargs):
            flags.append((kwargs["requested_role"], kwargs["approved_only"]))
            return sign(*args, **kwargs)

        monkeypatch.setattr(cp, "sign_client_mint_proof", record)
        assert (await pc.asking.connect_or_wait(pc.device, requested_role="pair"))[0] == 200
        assert flags == [("client", False)]
        assert pc.asking.store.get_saved_device(pc.device) == saved


async def test_the_screen_here_asks_the_app_there(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        assert await pc.ask("GET", "/provider-accounts") == (200, {"accounts": []})
        assert pc.screen.answer.headers["cache-control"] == "no-store" and "set-cookie" not in pc.screen.answer.headers
        # 창이 아닌 것은 이 컴퓨터를 거쳐 저 컴퓨터에 말하지 못한다
        assert (await Screen(pc.here, Authorization=f"Bearer {token()}")("GET", f"{pc.base}/provider-accounts"))[0] == 403
        # 저 컴퓨터를 거쳐 셋째 컴퓨터로 건너가지도 못한다
        assert await pc.ask("GET", f"/computers/{pc.device}/api/provider-accounts") == (409, {
            "code": "update_needed", "detail": "Update Nabla on that computer to do this from here"})


async def test_only_a_person_at_a_window_can_ask(tmp_path, monkeypatch):
    """기계 토큰 · 연결 열쇠 · 다른 페이지 · 전달된 요청은 여기서 끝난다. 초대받은 사람과 다른 기기의 주인은 `surface/test_people_computers.py` 가 잰다."""
    app, asked, url = make_app(tmp_path, monkeypatch), [], "/api/computers/dev_x/api/provider-accounts"

    async def ask_computer(device, question, body):
        asked.append((device, question, body))
        return Answer(200, b"{}")

    app.state.connect_manager = SimpleNamespace(ask_computer=ask_computer)
    window, process = await Screen.open(app), Screen(app)
    assert await window("GET", url + "?opened=true") == (200, {})
    assert await window("POST", url, json={"a": 1}) == (200, {})
    assert asked == [("dev_x", Question("GET", "/api/provider-accounts", "opened=true"), b""), ("dev_x", Question("POST", "/api/provider-accounts"), b'{"a":1}')]
    asked.clear()
    bearer, key = {"Authorization": f"Bearer {token()}"}, {"X-Nabla-Connection-Key": "nck_" + "k" * 40}
    monkeypatch.setattr(connection_keys, "verify", lambda raw: {"id": "helper", "can": ["*"]})
    monkeypatch.setattr(connection_keys, "stamp_for_verified", lambda conn, raw: None)
    resume = "/api/connect/devices/dev_x/connect"
    for headers, status in (({}, 401), (bearer, 403), (key, 403), ({"Authorization": "Bearer expired"}, 401)):
        for role in ("resume", "pair"):
            assert (await process("POST", resume, headers=headers, json={"requested_role": role}))[0] == status
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        assert [(await process(method, url, headers=headers))[0] for headers in ({}, bearer, key)] == [401, 403, 403]
        assert (await process(method, url, headers={**bearer, "X-Nabla-Ingress": "lan", "X-Forwarded-For": "192.168.0.9"}))[0] in (401, 403)
        assert (await process(method, url, headers={**bearer, "Tailscale-User-Login": "pat@example.test"}))[0] == 403
        # 이 창의 쿠키를 들고 있어도 다른 페이지가 부른 것이면 아니다
        assert (await window(method, url, headers={"Origin": "https://evil.example.test"}))[0] == 403
        assert (await window(method, url, headers={"Sec-Fetch-Site": "cross-site"}))[0] == 403
        assert (await window(method, url, headers={"X-Forwarded-For": "203.0.113.9"}))[0] == 403
    assert (await Screen(app, Cookie=window.headers["Cookie"])("POST", url, json={}))[0] == 403
    for kind in ("agent", "personal"):
        monkeypatch.setattr(connection_keys, "verify", lambda raw: {"id": "helper", "kind": kind, "can": ["*"]})
        for path in ("/api/agent-hub", "/api/computers/dev_x/api/agent-hub",
                     "/api/agent-hub/agents/reviewer", "/api/computers/dev_x/api/agent-hub/agents/reviewer"):
            assert (await process("GET", path, headers=key))[0] == 403
    assert not asked


# ── 무엇이 열리나 - 부탁받는 쪽 ────────────────────────────────────────────────────────
async def test_another_computer_opens_only_what_is_listed(tmp_path, monkeypatch):
    """앱의 모든 라우트를 승인된 다른 컴퓨터의 이름으로 부른다. 표에 없는 길은 어느 처리기에도 닿지 않는다."""
    app = make_app(tmp_path, monkeypatch)
    reached: list[str] = []

    async def record(scope, receive, send):
        reached.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    gate = next(layer for layer in _layers(app) if type(layer).__name__ == "ApiAuth")
    monkeypatch.setattr(gate, "app", record)
    listed = {row for row in route_capabilities.DEVICE_ROUTES if has("backend.people_api") or not row[1].startswith(TEAM)}
    routes = sorted({("GET" if method == "HEAD" else method, context.path_format) for context in iter_route_contexts(app.router.routes)
                     if getattr(context, "path_format", "").startswith("/api") for method in getattr(context, "methods", None) or ()})
    assert listed < set(routes) and len(routes) > 400
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=own_computers._Asked(app, LAPTOP)), base_url="http://127.0.0.1") as computer:
        for method, template in routes:
            path = template.replace("{path:path}", "x").replace("{", "").replace("}", "")
            answer = await computer.request(method, path, json={})
            assert (answer.status_code == 200) == ((method, template) in listed), (method, template, answer.status_code)
            assert answer.status_code == 200 or (answer.status_code, answer.json()) == (403, {"detail": route_capabilities.NOT_FROM_COMPUTER})
        assert (await computer.get("/health")).status_code == 404
        assert (await computer.options("/api/provider-accounts")).status_code in (400, 403, 405)
        # 자격을 함께 실어도 넓어지지 않는다
        assert (await computer.get("/api/registry/roster", headers={"Authorization": f"Bearer {token()}"})).status_code == 403
    assert len(reached) == len(listed)


def _layers(app):
    layer = app.build_middleware_stack() if app.middleware_stack is None else app.middleware_stack
    app.middleware_stack = layer
    while layer is not None:
        yield layer
        layer = getattr(layer, "app", None)


# 다른 PC만 쓰는 길과 이 PC도 쓰는 길을 따로 검토한다. 메서드, 경로 순으로 한 줄씩 적는다.
ASKED_ONLY_ROUTES = [
    ("DELETE", "/api/provider-sign-ins/{attempt}"),
    ("GET", "/api/agent-hub"),
    ("GET", "/api/agent-hub/agents/{agent_id}"),
    ("GET", "/api/chat-cards/models"),
    ("GET", "/api/chat-cards/providers"),
    ("GET", "/api/chat-cards/routines"),
    ("GET", "/api/chat-cards/routines/{ident}"),
    ("GET", "/api/chat-cards/run"),
    ("GET", "/api/chat-cards/setup-requests/{ident}"),
    ("GET", "/api/chat-cards/teams"),
    ("GET", "/api/chat-cards/waiting"),
    ("GET", "/api/new-agents"),
    ("GET", "/api/new-agents/programs"),
    ("GET", "/api/provider-accounts"),
    ("GET", "/api/provider-sign-ins/{attempt}"),
    ("POST", "/api/chat-cards/capability"),
    ("POST", "/api/chat-cards/crew"),
    ("POST", "/api/chat-cards/evals"),
    ("POST", "/api/chat-cards/evals/attach"),
    ("POST", "/api/chat-cards/routines/{ident}/off"),
    ("POST", "/api/chat-cards/routines/{ident}/on"),
    ("POST", "/api/chat-cards/routines/{ident}/run"),
    ("POST", "/api/chat-cards/run/resume"),
    ("POST", "/api/chat-cards/run/stop"),
    ("POST", "/api/chat-cards/run/use"),
    ("POST", "/api/chat-cards/setup-requests/{ident}/approve"),
    ("POST", "/api/chat-cards/setup-requests/{ident}/decline"),
    ("POST", "/api/chat-cards/swarm"),
    ("POST", "/api/chat-cards/teams"),
    ("POST", "/api/chat-cards/teams/check"),
    ("POST", "/api/chat-cards/test"),
    ("POST", "/api/chat-cards/test-plan"),
    ("POST", "/api/chat-cards/tools"),
    ("POST", "/api/new-agents"),
    ("POST", "/api/new-agents/check"),
    ("POST", "/api/provider-sign-ins"),
    ("POST", "/api/provider-sign-ins/{attempt}/code"),
]

OTHER_DEVICE_ROUTES = [
    ("DELETE", "/api/organizations/{org_id}/projects/{project_id}"),
    ("DELETE", "/api/organizations/{org_id}/projects/{project_id}/claims/{claim_id}"),
    ("DELETE", "/api/organizations/{org_id}/projects/{project_id}/room/messages/{message_id}"),
    ("DELETE", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}"),
    ("GET", "/api/engine/targets"),
    ("GET", "/api/organizations"),
    ("GET", "/api/organizations/chat"),
    ("GET", "/api/organizations/task-boards"),
    ("GET", "/api/organizations/{org_id}/activity"),
    ("GET", "/api/organizations/{org_id}/messages"),
    ("GET", "/api/organizations/{org_id}/now"),
    ("GET", "/api/organizations/{org_id}/projects"),
    ("GET", "/api/organizations/{org_id}/projects/{project_id}/board"),
    ("GET", "/api/organizations/{org_id}/projects/{project_id}/claims"),
    ("GET", "/api/organizations/{org_id}/projects/{project_id}/room"),
    ("GET", "/api/projects/session-counts"),
    ("GET", "/api/projects/{project_id}/activity"),
    ("GET", "/api/projects/{project_id}/overview"),
    ("GET", "/api/projects/{project_id}/room"),
    ("GET", "/api/projects/{project_id}/sessions"),
    ("GET", "/api/projects/{project_id}/sessions/{thread_id}"),
    ("GET", "/api/shared-sessions"),
    ("GET", "/api/shared-sessions/agents"),
    ("GET", "/api/shared-sessions/{sid}"),
    ("PATCH", "/api/organizations/{org_id}/projects/{project_id}"),
    ("PATCH", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}"),
    ("POST", "/api/organizations/{org_id}/messages"),
    ("POST", "/api/organizations/{org_id}/projects"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/claims"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/presence/leave"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/restore"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/room/messages"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/todos"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/finish"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/move"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/reopen"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/start"),
    ("POST", "/api/projects/{project_id}/sessions"),
    ("POST", "/api/projects/{project_id}/sessions/{thread_id}/archive"),
    ("POST", "/api/projects/{project_id}/sessions/{thread_id}/messages"),
    ("POST", "/api/projects/{project_id}/sessions/{thread_id}/stop"),
    ("POST", "/api/runs/{run_id}/stop"),
    ("POST", "/api/shared-sessions"),
    ("POST", "/api/shared-sessions/{sid}/messages"),
    ("POST", "/api/shared-sessions/{sid}/stop"),
    ("PUT", "/api/organizations/{org_id}/projects/{project_id}/threads/{thread_id}"),
]


async def test_the_routes_made_for_it_are_closed_to_this_computer_itself(tmp_path, monkeypatch):
    """로그인(D883)과 대화의 카드(D886)를 부탁하는 길은 이 PC 의 창도, 토큰도, 연결 열쇠도 열지 못한다(조직의 줄은 이 PC 의 화면도 쓰던 길이다)."""
    app = make_app(tmp_path, monkeypatch)
    window, process = await Screen.open(app), Screen(app)
    monkeypatch.setattr(connection_keys, "verify", lambda raw: {"id": "helper", "can": ["*"]})
    monkeypatch.setattr(connection_keys, "stamp_for_verified", lambda conn, raw: None)
    made = sorted(row for row in route_capabilities.DEVICE_ROUTES if row[1].startswith(ONLY_ASKED))
    other = route_capabilities.DEVICE_ROUTES - set(made)
    assert_reviewed(made, ASKED_ONLY_ROUTES, "ASKED_ONLY_ROUTES in test_connect_own.py")
    assert_reviewed(other, OTHER_DEVICE_ROUTES, "OTHER_DEVICE_ROUTES in test_connect_own.py")
    for method, template in made:
        path, body = template.replace("{attempt}", "a" * 20).replace("{agent_id}", "reviewer"), {"json": {}} if method == "POST" else {}
        assert (await window(method, path, **body))[0] == 403
        assert [(await process(method, path, headers=headers, **body))[0]
                for headers in ({}, {"Authorization": f"Bearer {token()}"}, {"X-Nabla-Connection-Key": "nck_" + "k" * 40})] == [401, 403, 403]


def test_a_request_cannot_say_it_is_another_computer():
    for value in (None, "Laptop", {"jkt": "j", "device_id": "d", "label": "l"}, True):
        assert ingress.device({"nabla.device": value, "headers": [(b"nabla.device", b"1")]}) is None
    marked = ingress.mark_device({"type": "http", "headers": []}, LAPTOP)
    assert ingress.device(marked) is LAPTOP and ingress.is_lan(marked)


async def test_what_is_running_has_a_limit_and_finishes_when_the_asker_leaves():
    release, finished = asyncio.Event(), []

    async def slow(scope, receive, send):
        await release.wait()
        finished.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    door = own_computers.Door(slow)
    asking = [asyncio.create_task(door.call(LAPTOP, Question("POST", f"/api/x/{n}"), b"{}")) for n in range(own_computers.AT_ONCE)]
    await asyncio.sleep(0)
    assert (await door.call(LAPTOP, Question("GET", "/api/x"), b"")).status == 429
    asking[0].cancel()
    await asyncio.sleep(0)
    release.set()
    assert {answer.status for answer in await asyncio.gather(*asking[1:])} == {200}
    for _ in range(100):
        if len(finished) == own_computers.AT_ONCE:
            break
        await asyncio.sleep(0.01)
    assert "/api/x/0" in finished and not door._running


async def test_a_read_nobody_waits_for_ends():
    """새 말을 기다리는 읽기는 창이 닫히면 함께 끝난다 - 자리를 비우고, 쓰는 일은 끝까지 간다."""
    ended: list[str] = []

    async def waits(scope, receive, send):
        try:
            await asyncio.sleep(0.05 if scope["method"] == "POST" else 60)
            ended.append("done " + scope["path"])
        except asyncio.CancelledError:
            ended.append("left " + scope["path"])
            raise

    door = own_computers.Door(waits)
    asking = [asyncio.create_task(door.call(LAPTOP, Question(method, f"/api/{method}"), b"{}")) for method in ("GET", "POST")]
    await asyncio.sleep(0.01)
    assert len(door._running) == 2
    for task in asking:
        task.cancel()
    await asyncio.wait(asking)
    for _ in range(100):
        if not door._running:
            break
        await asyncio.sleep(0.01)
    assert sorted(ended) == ["done /api/POST", "left /api/GET"] and not door._running


# ── 어느 컴퓨터가 물을 수 있나 - 승인 · 계정 · 로그인 ───────────────────────────────────────
async def test_only_a_computer_with_remote_access_is_answered(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        echo = pc.asked.host_runner.own = Echo()
        assert await pc.ask("GET", "/echo") == (409, {"code": "not_connected", "detail": "Connect to that computer first"})

        # 에이전트에게 맡기기만 승인했다 - 터널은 열리지만 앱은 답하지 않는다
        await connect(pc.asking, pc.asked, role="peer")
        assert pc.asked.store.may_only_delegate(pc.jkt)
        status, said = await pc.ask("GET", "/echo")
        assert (status, said["code"], echo.asked) == (403, "remote_access_needed", [])

        # 원격 접속까지 승인하면 그 자리에서 열린다
        await connect(pc.asking, pc.asked)
        assert (await pc.ask("GET", "/echo"))[0] == 200 and echo.asked[0][0] == "Laptop"

        # 세션이 열린 채로 승인이 거두어져도 다음 부탁부터 닫힌다
        pc.asked.store.revoke_client_atomic(pc.jkt)
        assert pc.asked.host_runner._sessions
        assert (await pc.ask("GET", "/echo"))[1]["code"] == "remote_access_needed" and len(echo.asked) == 1

        # 거두는 단추는 세션까지 끊는다
        await pc.asked.revoke_client(pc.jkt)
        status, said = await pc.ask("GET", "/echo")
        assert (status, said["code"], len(echo.asked)) == (403, "client_not_approved", 1)


async def test_another_account_and_a_signed_out_computer_are_not_answered(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        echo = pc.asked.host_runner.own = Echo()
        assert (await pc.ask("GET", "/echo"))[0] == 200
        proxy = pc.asking._proxies[pc.device]

        # 다른 계정은 같은 기기 열쇠를 들고 와도 릴레이가 문 앞에서 돌려보낸다
        stranger = pc.relay.token(Person("ana@example.test", "Ana Lee"))
        tunnel = _ClientRelayTunnel(relay_url=pc.relay.url, host_device_id=pc.device, host_public_key_ed25519=proxy.host_public_key_ed25519,
                                    store=pc.asking.store, get_access_token=lambda: asyncio.sleep(0, stranger))
        assert await refused(connect_own.Line(lambda: tunnel).ask(Question("GET", "/api/echo"))) == (502, "unreachable")

        # 부탁받는 컴퓨터가 꺼지면 한 줄로 말하고, 다시 켜지면 다시 된다
        await pc.asked.host_runner.stop()
        status, said = await pc.ask("GET", "/echo")
        assert (status, said) == (503, {"code": "computer_offline", "detail": "That computer is off or not connected"})
        await pc.asked.host_runner.start()
        assert await pc.asked.host_runner.wait_connected(timeout=8.0) is True
        assert (await pc.ask("GET", "/echo"))[0] == 200

        # 여기서 로그아웃하면 이어 둔 것이 모두 끊긴다
        asked = len(echo.asked)
        await pc.asking.logout()
        assert (await pc.ask("GET", "/echo"))[1]["code"] == "not_connected" and len(echo.asked) == asked
        with pytest.raises(ConnectError):
            await proxy.line.ask(Question("GET", "/api/echo"))               # 들고 있던 것으로도 다시 이을 수 없다
        assert len(echo.asked) == asked


class SignsIn(httpx.AsyncBaseTransport):
    """브라우저에서 로그인을 마친 사람을 흉내 낸다 - 로그인 답 둘만 짓고 나머지는 진짜 릴레이로 보낸다."""

    def __init__(self, relay, who) -> None:
        self.real = httpx.AsyncHTTPTransport()
        self.answers = {"/v1/auth/start": {"login_id": "login", "poll_token": "poll", "authorize_url": "https://accounts.example.test/authorize", "expires_in": 300},
                        "/v1/auth/poll": {"access_token": relay.token(who), "refresh_token": who.user_id, "expires_at": int(time.time()) + 3600,
                                          "account": {"user_id": who.user_id, "email": who.email, "tier": "free"}}}

    async def handle_async_request(self, request):
        answer = self.answers.get(request.url.path)
        return httpx.Response(200, json=answer) if answer else await self.real.handle_async_request(request)


async def test_what_one_account_opened_is_closed_when_another_signs_in(tmp_path, monkeypatch):
    """로그아웃하지 않고 다른 계정으로 로그인한 사람이 앞 사람의 컴퓨터에 닿지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        echo, proxy = Echo(), pc.asking._proxies[pc.device]
        pc.asked.host_runner.own = echo

        async def sign_in(who):
            monkeypatch.setattr(pc.asking, "_relay_http_transport", SignsIn(pc.relay, who))
            status, done = await pc.asking.poll_auth((await pc.asking.start_auth())["login_id"])
            assert (status, done["status"], pc.asking.store.load_auth(pc.relay.url)["account"]["email"]) == (200, "authenticated", who.email)

        assert (await pc.ask("GET", "/echo"))[0] == 200
        await sign_in(pc.who)                                                 # 같은 사람이 다시 로그인하면 이어 둔 것이 그대로다
        assert pc.asking._proxies == {pc.device: proxy} and (await pc.ask("GET", "/echo"))[0] == 200

        await sign_in(Person("ana@example.test", "Ana Lee"))
        assert (await pc.ask("POST", "/echo", json={"a": 1}))[1]["code"] == "not_connected" and not pc.asking._proxies
        with pytest.raises(ConnectError):
            await proxy.line.ask(Question("GET", "/api/echo"))
        assert len(echo.asked) == 2


# ── 되풀이한 요청 ─────────────────────────────────────────────────────────────────────
async def test_a_repeated_frame_is_not_a_second_question(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        echo = pc.asked.host_runner.own = Echo()
        assert (await pc.ask("GET", "/echo"))[0] == 200
        tunnel = pc.asking._proxies[pc.device]._relay_tunnel
        wire, send = [], tunnel._ws.send

        async def tapped(data):
            wire.append(data)
            await send(data)

        monkeypatch.setattr(tunnel._ws, "send", tapped)
        assert (await pc.ask("POST", "/echo", json={"a": 1}))[0] == 200
        assert len(echo.asked) == 2 and len(wire) >= 3

        # 릴레이가 그 조각들을 그대로 다시 보낸다 - 순번이 지난 조각이라 세션이 끝나고, 새 세션에서는 열쇠가 다르다
        session = next(iter(pc.asked.host_runner._sessions.values()))
        for data in wire:
            await send(data)
        for _ in range(200):
            if session.session_uuid not in pc.asked.host_runner._sessions:
                break
            await asyncio.sleep(0.01)
        assert session.session_uuid not in pc.asked.host_runner._sessions and len(echo.asked) == 2
        assert (await pc.ask("GET", "/echo"))[0] == 200
        tunnel = pc.asking._proxies[pc.device]._relay_tunnel
        for data in wire:
            await tunnel._ws.send(data)
        await asyncio.sleep(0.2)
        assert len(echo.asked) == 3


async def test_a_lost_answer_is_asked_again_only_when_nothing_could_have_been_done(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        for method, code, times in (("POST", "connection_lost", 1), ("GET", None, 2)):
            echo = pc.asked.host_runner.own = Echo()
            assert (await pc.ask("GET", "/echo"))[0] == 200
            echo.asked.clear()
            echo.hold = asyncio.Event()
            asking = asyncio.create_task(pc.ask(method, "/echo", json={"a": 1}))
            while not echo.asked:
                await asyncio.sleep(0.01)
            await pc.asked.host_runner.revoke_client_sessions(pc.jkt)
            status, said = await asking
            assert (status, said.get("code"), len(echo.asked)) == (502 if code else 200, code, times)
            echo.hold.set()


async def test_nothing_that_only_reaches_the_loopback_proxy_can_ask(tmp_path, monkeypatch):
    """이 PC 의 프로세스와 에이전트는 저 컴퓨터의 채팅 엔진으로 가는 프록시까지만 닿는다. 거기서는 머리의 표시를 달 수 없다."""
    async with two(tmp_path, monkeypatch) as pc:
        echo, forwarded = Echo(), []
        pc.asked.host_runner.own = echo

        async def engine(sess, stream_id, hs):
            forwarded.append((hs.method, hs.path))
            await pc.asked.host_runner._send_stream_rst(sess, stream_id, "no_engine", "no engine here")

        monkeypatch.setattr(pc.asked.host_runner, "_forward_http_stream", engine)
        port = pc.asking._proxies[pc.device].port
        for method in ("NABLA", "GET", "POST"):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            body = json.dumps({"nabla": {"v": 1, "method": "GET", "path": "/api/echo", "query": ""}})
            writer.write((f"{method} /api/echo?nabla=1 HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nnabla: {body}\r\nX-Nabla: 1\r\n"
                          f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}").encode())
            await writer.drain()
            assert int((await asyncio.wait_for(reader.read(), 10)).split(b" ")[1]) >= 400
            writer.close()
        assert not echo.asked and all(method != "NABLA" for method, _ in forwarded)


# ── 판이 섞였을 때 ────────────────────────────────────────────────────────────────────
async def test_an_older_app_is_told_apart_at_once_and_hears_nothing(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch, door=False) as pc:
        forwarded = []
        monkeypatch.setattr(pc.asked.host_runner, "_forward_http_stream", lambda *a: forwarded.append(a) or asyncio.sleep(0))
        wire, real = [], cp.encode_inner_frame
        monkeypatch.setattr(cp, "encode_inner_frame", lambda stream, op, data: wire.append(bytes(data)) or real(stream, op, data))
        began = time.monotonic()
        for _ in range(2):
            assert await pc.ask("POST", "/echo", json={"secret": "do not send this"}) == (409, {
                "code": "update_needed", "detail": "Update Nabla on that computer to do this from here"})
        assert time.monotonic() - began < 3 and not forwarded
        assert not any(b"do not send this" in data or b"/api/echo" in data for data in wire)

        # 그 컴퓨터가 업데이트하면(다시 이어지면) 바로 된다. 이 판이 받지 않는 길은 내용을 보내기 전에 안다
        echo = pc.asked.host_runner.own = Echo("echo")
        await pc.asked.host_runner.stop()
        await pc.asked.host_runner.start()
        assert await pc.asked.host_runner.wait_connected(timeout=8.0) is True
        assert (await pc.ask("POST", "/echo", json={}))[0] == 200
        assert (await pc.ask("POST", "/newer", json={}))[1]["code"] == "update_needed"
        assert [question.path for _, question, _ in echo.asked] == ["/api/echo"]


# ── 크기와 꼴 ─────────────────────────────────────────────────────────────────────────
async def test_sizes_answers_and_the_other_computers_401(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        echo = pc.asked.host_runner.own = Echo()
        full = b"x" * connect_own.REQUEST_MAX
        assert await pc.ask("POST", "/echo", content=full) == (200, {"n": 1, "sent": len(full)})
        assert (await pc.ask("POST", "/echo", content=full + b"x"))[0] == 413 and len(echo.asked) == 1
        # 이 앱의 문을 거치지 않고 보내도 저쪽에서 끊긴다
        line = pc.asking._proxies[pc.device].line
        assert await refused(line.ask(Question("POST", "/api/echo"), full + b"x")) == (502, "computer_failed")

        answers = {"big": Answer(200, b"y" * (connect_own.ANSWER_MAX + 1)), "login": Answer(401, b'{"detail":"no"}'), "page": Answer(200, b"<b>hi</b>", {"content-type": "text/html"}),
                   "wait": Answer(429, b"{}", {"retry-after": "3", "set-cookie": "a=b", "location": "https://evil.example.test"})}

        async def call(device, question, body):
            return answers[question.path.rsplit("/", 1)[1]]

        monkeypatch.setattr(echo, "call", call)
        assert (await pc.ask("GET", "/echo/big"))[1]["code"] == "answer_too_large"
        assert await pc.ask("GET", "/echo/login") == (409, {"detail": "no"})      # 401 은 이 앱의 로그인이 끝났다는 말이다
        found = await pc.screen.http.get(f"{pc.base}/echo/page", headers=pc.screen.headers)
        assert (found.headers["content-type"], found.headers["x-content-type-options"]) == ("application/json", "nosniff")
        assert (await pc.ask("GET", "/echo/wait"))[0] == 429
        assert pc.screen.answer.headers["retry-after"] == "3" and not {"set-cookie", "location"} & set(pc.screen.answer.headers)


async def test_a_computer_that_says_nothing_is_waited_for_once(tmp_path, monkeypatch):
    """인사에 대답이 없으면 그것을 기다리던 부탁이 함께 끝난다 - 차례로 기다리지 않는다. 본문 없는 GET 은 첫 인사와 함께 나가고, 본문 있는 POST 는 인사 뒤에만 나간다(D927)."""
    async with two(tmp_path, monkeypatch) as pc:
        hellos, answer = [], pc.asked.host_runner._answer_own_computer

        async def silent(sess, stream_id, hs):
            hellos.append(hs.question)
            await asyncio.Event().wait()

        monkeypatch.setattr(connect_own, "HELLO_TIMEOUT_S", 0.6)
        monkeypatch.setattr(pc.asked.host_runner, "_answer_own_computer", silent)
        began = time.monotonic()
        said = await asyncio.gather(*(pc.ask("GET", "/provider-accounts") for _ in range(6)))
        assert {(status, body["code"]) for status, body in said} == {(504, "computer_slow")}
        assert time.monotonic() - began < 3 and sum(q.is_hello for q in hellos) == 1
        # 본문이 있는 POST 는 인사에 답이 오기 전에 절대 나가지 않는다(D883)
        hellos.clear()
        post_said = await asyncio.gather(*(pc.ask("POST", "/provider-sign-ins", json={"provider": "claude"}) for _ in range(3)))
        assert {(status, body["code"]) for status, body in post_said} == {(504, "computer_slow")}
        assert len(hellos) == 1 and hellos[0].is_hello
        # 그 앱이 돌아오면 다음 부탁이 다시 묻는다
        monkeypatch.setattr(pc.asked.host_runner, "_answer_own_computer", answer)
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200


async def test_first_bodyless_get_pipelines_with_hello_in_one_round_trip(tmp_path, monkeypatch):
    """본문 없는 첫 GET 은 인사와 같은 왕복(1 RTT)에 나가고, 본문이 있는 POST 는 인사 답 뒤(2 RTT)에 나간다(D927)."""
    async with two(tmp_path, monkeypatch) as pc:
        pc.asked.host_runner.own = Echo("echo")
        real_answer = pc.asked.host_runner._answer_own_computer
        hello_answered = False
        arrivals: list[tuple[Question, bool]] = []
        get_arrived = asyncio.Event()
        wait_for_get = True

        async def traced(sess, stream_id, hs):
            nonlocal hello_answered
            arrivals.append((hs.question, hello_answered))
            if hs.question.path == "/api/echo" and hs.question.method == "GET":
                get_arrived.set()
            if hs.question.is_hello:
                if wait_for_get:
                    # 본문 없는 GET 이 인사 답 전에 도착해야만 인사가 풀린다(1 RTT 증명)
                    await asyncio.wait_for(get_arrived.wait(), timeout=5.0)
                await real_answer(sess, stream_id, hs)
                hello_answered = True
                return
            await real_answer(sess, stream_id, hs)

        monkeypatch.setattr(pc.asked.host_runner, "_answer_own_computer", traced)
        # 1. 본문 없는 첫 GET: hello 답 전에 GET 이 도착한다(1 RTT)
        assert (await pc.ask("GET", "/echo")) == (200, {"n": 1, "sent": 0})
        assert len(arrivals) == 2
        assert {q.path for q, after in arrivals if not after} == {"", "/api/echo"}

        # 2. 새 연결에서 본문이 있는 첫 POST: hello 답 뒤(after=True)에만 도착한다(2 RTT)
        arrivals.clear()
        hello_answered = False
        wait_for_get = False
        await pc.asked.host_runner.revoke_client_sessions(pc.jkt)
        assert (await pc.ask("POST", "/echo", json={"k": "v"})) == (200, {"n": 2, "sent": 9})
        assert len(arrivals) == 2
        assert arrivals[0][0].is_hello and arrivals[0][1] is False
        assert arrivals[1][0].method == "POST" and arrivals[1][1] is True


async def test_pipelined_get_against_old_host_refuses_with_409_and_sends_no_body(tmp_path, monkeypatch):
    """옛 호스트(문 없음 · 해당 경로 모름)에 본문 없는 GET 을 보내면 409 update_needed 로 끝나고 본문은 나가지 않는다(D927)."""
    async with two(tmp_path, monkeypatch, door=False) as pc:
        wire, real = [], cp.encode_inner_frame
        monkeypatch.setattr(cp, "encode_inner_frame", lambda stream, op, data: wire.append((op, bytes(data))) or real(stream, op, data))
        assert await pc.ask("GET", "/echo") == (409, {
            "code": "update_needed", "detail": "Update Nabla on that computer to do this from here"})
        assert not any(op == cp.OP_HTTP_REQ_BODY and data for op, data in wire)

        # 문은 있지만 해당 경로를 모르는 옛 판도 409 update_needed 이고, 두 번째 요청은 인사가 끝나 있어 아예 보내지 않는다
        echo = pc.asked.host_runner.own = Echo("echo")
        await pc.asked.host_runner.stop()
        await pc.asked.host_runner.start()
        assert await pc.asked.host_runner.wait_connected(timeout=8.0) is True
        wire.clear()
        assert (await pc.ask("GET", "/newer"))[0] == 409
        assert not any(op == cp.OP_HTTP_REQ_BODY and data for op, data in wire)
        assert echo.asked == []
        wire.clear()
        assert (await pc.ask("GET", "/newer"))[0] == 409
        assert wire == []


async def test_pipelined_get_recovers_when_connection_drops_mid_flight(tmp_path, monkeypatch):
    """인사와 함께 보낸 첫 GET 이 답을 듣기 전에 연결이 끊겨도 한 번 다시 이어 정상 응답한다(D927)."""
    async with two(tmp_path, monkeypatch) as pc:
        pc.asked.host_runner.own = Echo("echo")
        real_answer = pc.asked.host_runner._answer_own_computer
        arrived = asyncio.Event()
        first_sess: list[object] = []

        async def hold_once(sess, stream_id, hs):
            if not first_sess:
                first_sess.append(sess)
            if sess is first_sess[0]:
                arrived.set()
                await asyncio.Event().wait()
            await real_answer(sess, stream_id, hs)

        monkeypatch.setattr(pc.asked.host_runner, "_answer_own_computer", hold_once)
        asking = asyncio.create_task(pc.ask("GET", "/echo"))
        await asyncio.wait_for(arrived.wait(), timeout=5)
        await pc.asked.host_runner.revoke_client_sessions(pc.jkt)
        status, body = await asking
        assert len(first_sess) == 1 and (status, body) == (200, {"n": 1, "sent": 0})


async def test_two_concurrent_questions_share_one_hello_and_only_bodyless_gets_pipeline(tmp_path, monkeypatch):
    """동시에 온 두 본문 없는 GET 은 인사 하나를 나누어 1 RTT 에 끝나고, 함께 온 POST 는 인사 뒤에만 나간다(D927)."""
    async with two(tmp_path, monkeypatch) as pc:
        pc.asked.host_runner.own = Echo("echo")
        real_answer = pc.asked.host_runner._answer_own_computer
        hello_answered = False
        arrivals: list[tuple[Question, bool]] = []
        seen_gets: set[str] = set()
        both_gets = asyncio.Event()

        async def traced(sess, stream_id, hs):
            nonlocal hello_answered
            arrivals.append((hs.question, hello_answered))
            if hs.question.method == "GET" and hs.question.path in ("/api/echo/first", "/api/echo/second"):
                seen_gets.add(hs.question.path)
                if len(seen_gets) == 2:
                    both_gets.set()
            if hs.question.is_hello:
                # 두 본문 없는 GET 이 인사 답 전에 모두 도착해야만 인사가 풀린다(1 RTT 증명)
                await asyncio.wait_for(both_gets.wait(), timeout=5.0)
                await real_answer(sess, stream_id, hs)
                hello_answered = True
                return
            await real_answer(sess, stream_id, hs)

        monkeypatch.setattr(pc.asked.host_runner, "_answer_own_computer", traced)
        a, b, c = await asyncio.gather(
            pc.ask("GET", "/echo/first"),
            pc.ask("GET", "/echo/second"),
            pc.ask("POST", "/echo/third", json={"x": 1}),
        )
        assert a[0] == 200 and b[0] == 200 and c[0] == 200
        assert sum(q.is_hello for q, _ in arrivals) == 1
        assert {q.path for q, after in arrivals if not after} == {"", "/api/echo/first", "/api/echo/second"}
        post_arrivals = [after for q, after in arrivals if q.method == "POST"]
        assert post_arrivals == [True]


async def test_an_unreadable_frame_costs_only_the_computer_that_sent_it(tmp_path, monkeypatch):
    """릴레이와의 줄은 하나라 끊기면 모든 컴퓨터가 끊긴다. 승인된 컴퓨터가 보낸 이상한 조각 하나로는 끊기지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        host, proxy, deep = pc.asked.host_runner, pc.asking._proxies[pc.device], b"[" * 60_000
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200
        link, tunnel = host._ws, proxy._relay_tunnel

        async def answered(opcode, payload) -> dict:
            stream_id, queue = tunnel.allocate_stream()
            await tunnel.send_frame(cp.encode_inner_frame(stream_id, opcode, payload))
            return json.loads((await asyncio.wait_for(queue.get(), 5))[1])

        for method in ([], {}, 7, None, True):
            said = await answered(cp.OP_HTTP_REQ_HEAD, json.dumps({"method": "NABLA", "nabla": {"v": 1, "method": method, "path": "/api/x", "query": ""}}).encode())
            assert said["code"] == "invalid_question"
        for payload in (deep, b'{"nabla":' + b"9" * 5_000 + b"}"):
            assert (await answered(cp.OP_HTTP_REQ_HEAD, payload))["code"] == "invalid_frame"
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200 and proxy._relay_tunnel is tunnel

        # 이 앱이 미처 모르는 꼴이면 그 컴퓨터의 세션만 끝난다
        await tunnel.send_frame(cp.encode_inner_frame(tunnel.allocate_stream()[0], cp.OP_WS_OPEN, json.dumps({"path": "/ws", "headers": [], "subprotocols": 5}).encode()))
        for _ in range(200):
            if not host._sessions:
                break
            await asyncio.sleep(0.01)
        assert not host._sessions and host._ws is link
        assert (await pc.ask("GET", "/provider-accounts"))[0] == 200 and host._ws is link


@pytest.mark.parametrize("odd", ["head", "hello", "reset", "status"])
async def test_nonsense_from_that_computer_is_one_line_here(tmp_path, monkeypatch, odd):
    async with two(tmp_path, monkeypatch) as pc:
        deep = b"[" * 60_000

        def frames(stream_id, found):
            if odd == "reset":
                yield cp.encode_inner_frame(stream_id, cp.OP_STREAM_RST, deep)
            elif odd in ("head", "status"):
                yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_HEAD, deep if odd == "head" else b'{"nabla":1,"status":' + b"9" * 5_000 + b"}")
            else:
                yield cp.encode_json_frame(stream_id, cp.OP_HTTP_RES_HEAD, {"status": 200, "headers": [], "nabla": 1})
                yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_BODY, deep)
                yield cp.encode_inner_frame(stream_id, cp.OP_HTTP_RES_END, b"")

        monkeypatch.setattr(connect_own, "answer_frames", frames)
        status, said = await pc.ask("GET", "/provider-accounts")
        assert (status, said["code"]) == ((409, "update_needed") if odd == "hello" else (502, "computer_failed"))


@pytest.mark.parametrize("path", ["/api/x/../y", "/api//x", "/api/x y", "/api/x#y", "/api/" + "x/" * 13 + "x", "/engine/x", "/api", "/api/x\\y", "/api/%00"[:4]])
def test_odd_paths_are_not_questions(path):
    assert not connect_own.valid_path("GET", path, "")
    with pytest.raises(cp.ProtocolError):
        connect_own.question_in({"method": "NABLA", "nabla": {"v": 1, "method": "GET", "path": path, "query": ""}})


def test_a_question_is_read_only_in_its_own_shape():
    ok = {"v": 1, "method": "POST", "path": "/api/x", "query": "a=1"}
    assert connect_own.question_in({"method": "NABLA", "nabla": ok}) == Question("POST", "/api/x", "a=1")
    assert connect_own.question_in({"method": "NABLA", "nabla": {"v": 1}}).is_hello
    assert connect_own.question_in({"method": "GET", "path": "/api/x"}) is None
    for head in ({"method": "GET", "nabla": ok}, {"method": "NABLA", "nabla": "x"}, {"method": "NABLA", "nabla": {**ok, "method": "TRACE"}},
                 {"method": "NABLA", "nabla": {**ok, "query": "a\nb"}}, {"method": "NABLA", "nabla": {**ok, "query": None}}):
        with pytest.raises(cp.ProtocolError):
            connect_own.question_in(head)
    assert Question("GET", "/api/x").head()["method"] not in cp.ALLOWED_TUNNEL_HTTP_METHODS
