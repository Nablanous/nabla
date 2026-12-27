"""A person approves what the card says. A computer let in for agent delegation gets remote access only after a card that says so."""

from __future__ import annotations

import pytest

from backend.connect_client import ConnectError
from backend.connect_store import ConnectStore
from tests.test_connect_pairing import World, connect_world

pytestmark = pytest.mark.no_api_auth


async def ask(w: World, role: str) -> int:
    """The laptop asks the Studio PC to let it in: 200 is in, 202 waits for a person at the Studio PC."""
    status, _ = await w.laptop.connect_device(w.host.store.get_or_create_device_key()[2], requested_role=role)
    return status


def cards(w: World) -> dict[str, str]:
    """The cards on the Studio PC's screen, by what each of them asks for."""
    return {card["requested_role"]: card["approval_id"] for card in w.host.list_approvals()["approvals"]}


@pytest.mark.asyncio
async def test_a_computer_approved_for_delegation_asks_again_for_remote_access(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        assert await ask(w, "peer") == 202
        w.host.approve_request(cards(w)["peer"])
        assert await ask(w, "peer") == 200

        assert await ask(w, "client") == 202 and w.chat.roles == ["peer"]  # Chat was not asked for anything wider
        assert await ask(w, "peer") == 200 and list(cards(w)) == ["client"]  # delegation goes on, and the card stays

        w.host.deny_request(cards(w)["client"])
        with pytest.raises(ConnectError) as no:
            await ask(w, "client")
        assert no.value.code == "approval_denied" and await ask(w, "peer") == 200

        assert await ask(w, "client") == 202
        w.host.approve_request(cards(w)["client"])
        assert await ask(w, "client") == 200 and await ask(w, "peer") == 200 and cards(w) == {}


@pytest.mark.asyncio
async def test_a_card_on_the_screen_never_comes_to_mean_more(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        await ask(w, "peer")
        on_screen = cards(w)["peer"]
        await ask(w, "client")  # before the person at the Studio PC has pressed Approve
        with pytest.raises(ConnectError) as gone:
            w.host.approve_request(on_screen)
        assert gone.value.code == "approval_not_found"
        assert w.approved() == [] and list(cards(w)) == ["client"]


@pytest.mark.asyncio
async def test_what_a_computer_was_approved_for_lasts_until_it_is_removed_or_enters_a_code(tmp_path, monkeypatch):
    async with connect_world(tmp_path, monkeypatch) as w:
        key = w.laptop.store.get_or_create_dpop_key()[2]
        await ask(w, "client")
        w.host.approve_request(cards(w)["client"])
        assert await ask(w, "client") == 200 and await ask(w, "peer") == 200 and cards(w) == {}  # remote access includes delegation

        for _ in range(2):
            await w.host.revoke_client(key)
            assert cards(w) == {}  # nor does it leave a card behind
            await ask(w, "peer")
            w.host.approve_request(cards(w)["peer"])
            assert await ask(w, "client") == 202
        after_a_restart = ConnectStore(tmp_path / "Studio PC")
        try:
            assert after_a_restart.may_only_delegate(key)
        finally:
            after_a_restart.close()

        shown = await w.host.create_pairing_code()
        assert (await w.laptop.redeem_pairing_code(shown["code"]))["status"] == "connected"  # a code gives remote access (D725)
        assert await ask(w, "client") == 200 and cards(w) == {}
