"""A computer is on one Nabla account at a time, and an account has room for twenty. Signing out takes the computer off that account, so that the next one can
use it. A computer that was removed on another one stays away until somebody at it asks (D828). A computer that an account cannot take says why."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from _guest_world import Person, Relay, manager, tunnel
from test_connect_e2e import _wait_until
from backend import connect_client as cc
from backend.connect_client import ConnectError
from backend.connect_relay.store import DeviceRemovedError, RelayStore

pytestmark = pytest.mark.no_api_auth


async def computers(relay, who):
    async with httpx.AsyncClient() as client:
        answer = await client.get(f"{relay.url}/v1/devices", headers={"Authorization": f"Bearer {relay.token(who)}"})
    return [row["device_id"] for row in answer.json()["devices"]]


async def comes_online(relay, pc, who):
    relay.sign_in(pc, who)
    await pc.host_runner.start()
    assert await pc.host_runner.wait_connected(timeout=8.0) is True


async def reason(pc):
    pc.engine.get_connect_info = AsyncMock(return_value={"environmentId": "env", "connectProtocolVersion": 1})
    return (await pc.get_status())["this_device"]["reason_code"]


async def test_another_account_can_use_the_computer_after_signing_out(tmp_path, monkeypatch):
    pat, ana = Person("pat@example.test"), Person("ana@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "pc", monkeypatch, pat, None) as pc:
            me = pc.store.get_or_create_device_key()[2]
            assert await computers(relay, pat) == [me]
            assert await pc.logout() == {"ok": True}
            assert await computers(relay, pat) == []
            await comes_online(relay, pc, ana)
            assert await computers(relay, ana) == [me]


async def test_a_sign_in_that_has_ended_is_renewed_to_leave(tmp_path, monkeypatch):
    pat = Person("pat@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "pc", monkeypatch, pat, None) as pc:
            ended = {**pc.store.load_auth(relay.url), "access_token": "ended", "refresh_token": pat.user_id, "expires_at": int(time.time()) - 1}
            pc.store.save_auth(relay.url, ended)
            await pc.logout()
            assert await computers(relay, pat) == [] and pc.store.load_auth(relay.url) is None
            await comes_online(relay, pc, pat)


@pytest.mark.parametrize("trouble", ["away", "silent", "odd"])
async def test_signing_out_does_not_need_the_relay(tmp_path, monkeypatch, trouble):
    async def answer(_request):
        if trouble == "away":
            raise httpx.ConnectError("synthetic")
        if trouble == "silent":
            await asyncio.sleep(60)
        return httpx.Response(401, text="<html>")

    pat = Person("pat@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "pc", monkeypatch, pat, None) as pc:
            monkeypatch.setattr(cc, "_LEAVE_ACCOUNT_S", 0.2)
            monkeypatch.setattr(pc, "_relay_http_transport", httpx.MockTransport(answer))
            assert await asyncio.wait_for(pc.logout(), 5) == {"ok": True}
            assert pc.store.load_auth(relay.url) is None
            monkeypatch.setattr(pc, "_relay_http_transport", None)
            await comes_online(relay, pc, pat)


async def test_a_computer_that_is_still_on_another_account_says_so(tmp_path, monkeypatch):
    pat, ana = Person("pat@example.test"), Person("ana@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "pc", monkeypatch, pat, None) as pc:
            await pc.host_runner.stop()
            pc.store.clear_auth(relay.url)                                 # it signed out without a network, or in an older version
            relay.sign_in(pc, ana)
            with pytest.raises(ConnectError):
                await pc.host_runner.register_now(relay.url, pc.store.load_auth(relay.url))
            assert await reason(pc) == "on_another_account"

            await pc.logout()                                              # what the screen says to do
            relay.sign_in(pc, pat)
            await pc.logout()
            await comes_online(relay, pc, ana)
            assert await reason(pc) is None


async def test_a_computer_that_has_no_room_on_the_account_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.connect_relay.store.MAX_DEVICES_PER_OWNER", 1)
    pat = Person("pat@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "old", monkeypatch, pat, None) as old:
            await old.host_runner.stop()
            new = manager(tmp_path / "new", monkeypatch)
            relay.sign_in(new, pat)
            new.store.update_settings({"host_enabled": True})
            await new.host_runner.start()
            try:
                await _wait_until(lambda: new.host_runner.refusal is not None)
                assert await reason(new) == "too_many_computers"
                await new.delete_device(old.store.get_or_create_device_key()[2])
                assert await new.host_runner.wait_connected(timeout=8.0) is True          # by itself
                assert await reason(new) is None
            finally:
                await new.host_runner.stop()


async def removed(pc):
    await _wait_until(lambda: pc.store.get_settings()["host_removed"])
    return await reason(pc)


@pytest.mark.parametrize("was_on", [True, False])
async def test_a_removed_computer_stays_away_until_somebody_at_it_asks(tmp_path, monkeypatch, was_on):
    pat = Person("pat@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "old", monkeypatch, pat, None) as old:
            me, here = old.store.get_or_create_device_key()[2], manager(tmp_path / "here", monkeypatch)
            relay.sign_in(here, pat)
            if not was_on:
                await old.host_runner.stop()
            await here.delete_device(me)
            if not was_on:
                await old.host_runner.start()
            assert await removed(old) == "removed_from_account" and await computers(relay, pat) == []

            await old.update_settings({"host_enabled": True})                                   # the switch on that computer
            assert await old.host_runner.wait_connected(timeout=8.0) is True
            assert await reason(old) is None and await computers(relay, pat) == [me]

            await here.delete_device(me)                                                         # having asked once is not for ever
            assert await removed(old) == "removed_from_account" and await computers(relay, pat) == []


async def test_somebody_who_signs_in_while_the_relay_refuses_is_heard(tmp_path, monkeypatch):
    pat = Person("pat@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "old", monkeypatch, pat, None) as old:
            me, here, sent_code = old.store.get_or_create_device_key()[2], manager(tmp_path / "here", monkeypatch), cc._sent_code

            def signs_in(answer):
                old.host_runner.asked_here |= sent_code(answer) == "device_removed"
                return sent_code(answer)

            monkeypatch.setattr(cc, "_sent_code", signs_in)
            relay.sign_in(here, pat)
            await here.delete_device(me)
            await _wait_until(lambda: old.host_runner.asked_here)
            await _wait_until(lambda: old.host_runner.connected)
            assert await computers(relay, pat) == [me] and not old.store.get_settings()["host_removed"]


@pytest.mark.parametrize("leave", [lambda pc, _me: pc.logout(), lambda pc, me: pc.delete_device(me)], ids=["signs-out", "removes-itself"])
async def test_a_computer_that_leaves_by_itself_is_not_kept_away(tmp_path, monkeypatch, leave):
    pat = Person("pat@example.test")
    with Relay(tmp_path) as relay:
        async with tunnel(relay, tmp_path / "pc", monkeypatch, pat, None) as pc:
            await leave(pc, pc.store.get_or_create_device_key()[2])
            assert await computers(relay, pat) == []
            pc.store.update_settings({"host_enabled": True})
            await comes_online(relay, pc, pat)


def signs_in(pc, monkeypatch, how):
    """Sign in at a relay that answers with whoever is asked for."""
    login = {"login_id": "login", "poll_token": "poll", "authorize_url": "https://relay.example/auth/go/login", "expires_in": 300}
    signed_in = {"access_token": "new", "refresh_token": "", "expires_at": int(time.time()) + 3600}
    monkeypatch.setattr(pc, "_sync_host_runner", AsyncMock())
    pc.store.update_settings({"relay_url": "https://relay.example"})

    async def sign_in(user_id="usr_pat"):
        monkeypatch.setattr(pc, "_relay_http_transport", httpx.MockTransport(
            lambda request: httpx.Response(200, json=login if request.url.path == "/v1/auth/start" else {**signed_in, "account": {"user_id": user_id}})))
        if how == "google":
            await pc.poll_auth((await pc.start_auth())["login_id"])
        else:
            await pc.login_shared_secret(shared_secret="secret")
        return pc.store.get_settings()["host_enabled"]

    return sign_in


@pytest.mark.parametrize("how", ["google", "shared-secret"])
async def test_signing_in_on_a_removed_computer_brings_it_back(tmp_path, monkeypatch, how):
    pc = manager(tmp_path, monkeypatch)
    sign_in = signs_in(pc, monkeypatch, how)
    pc.store.update_settings({"host_enabled": False, "host_removed": True})
    assert await sign_in() is True and pc.host_runner.asked_here and not pc.store.get_settings()["host_removed"]
    pc.store.update_settings({"host_enabled": False})                                            # switched off by the person, not by a removal
    assert await sign_in() is False


@pytest.mark.parametrize("how", ["google", "shared-secret"])
async def test_only_another_account_ends_what_was_open(tmp_path, monkeypatch, how):
    """What one account opened to other computers does not go over to the next one, also when nobody signed out in between."""
    pc = manager(tmp_path, monkeypatch)
    sign_in = signs_in(pc, monkeypatch, how)

    def opened():
        pc._proxies.update({name: SimpleNamespace(direct_only=name == "by-code", stop=AsyncMock()) for name in ("by-code", "by-relay")})
        return pc._proxies["by-relay"].stop

    await sign_in()
    stop = opened()
    await sign_in()                                                                              # the same person, whose sign-in had expired
    assert set(pc._proxies) == {"by-code", "by-relay"} and not stop.called

    await sign_in("usr_ana")
    assert set(pc._proxies) == {"by-code"} and stop.await_count == 1
    assert pc.store.load_auth("https://relay.example")["account"]["user_id"] == "usr_ana"

    stop = opened()
    await sign_in("")                                                                            # a relay that does not say who it is
    assert stop.await_count == 1
    stop = opened()
    pc.store.update_settings({"relay_url": "https://other.example"})                             # and one on which nobody was signed in
    await sign_in("usr_ana")
    assert stop.await_count == 1 and set(pc._proxies) == {"by-code"}


async def test_signing_out_while_another_account_signs_in_wins(tmp_path, monkeypatch):
    pc = manager(tmp_path, monkeypatch)
    sign_in, log_out = signs_in(pc, monkeypatch, "google"), pc.logout
    await sign_in()

    async def twice():
        await log_out()
        return await log_out()

    monkeypatch.setattr(pc, "logout", twice)
    with pytest.raises(ConnectError) as refused:
        await sign_in("usr_ana")
    assert refused.value.code == "not_signed_in" and pc.store.load_auth("https://relay.example") is None


def test_what_the_relay_keeps_of_removed_computers(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.connect_relay.store.MAX_REMOVED_PER_OWNER", 2)
    store = RelayStore(tmp_path / "relay.sqlite")

    def comes(device, owner="pat", **said):
        return store.upsert_device(device_id=device, owner_user_id=owner, public_key_ed25519="key", name="PC", platform="windows", **said)

    try:
        for device in ("first", "second", "third"):
            comes(device)
            assert store.delete_device(device, "pat", stay_away=True, now=1) is True
        assert store.delete_device("unknown", "pat", stay_away=True) is False
        for device in ("first", "unknown"):                                                      # the oldest is forgotten, the other never was here
            comes(device, rejoin=False)
        for device in ("second", "third", "third"):                                              # a refusal does not end it
            with pytest.raises(DeviceRemovedError):
                comes(device, rejoin=False)
        comes("second", owner="ana", rejoin=False)                                               # another account decides for itself
        comes("third")                                                                           # an app before 0.5.0 does not say, and comes back as before
        comes("third", rejoin=False)
    finally:
        store.close()
