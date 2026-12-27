"""바깥 서비스가 부르는 주소의 약속(D824) - `backend/connect_hooks.py`."""
from __future__ import annotations

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend import connect_hooks as hooks


def test_an_address_is_the_same_each_time_and_differs_by_computer_and_name():
    mine, other = (hooks.key_of(Ed25519PrivateKey.generate()) for _ in range(2))
    token = hooks.token_of(mine, "triage.a1b2")

    assert hooks.TOKEN.fullmatch(token)
    assert token == hooks.token_of(mine, "triage.a1b2")
    assert len({token, hooks.token_of(mine, "triage.c3d4"), hooks.token_of(other, "triage.a1b2")}) == 3
    assert hooks.address("https://connect.example.com", "dev_a", token) == f"https://connect.example.com/v1/devices/dev_a/hooks/{token}"


def test_the_key_of_an_address_does_not_tell_the_key_of_the_computer():
    identity = Ed25519PrivateKey.generate()

    assert hooks.key_of(identity) == hooks.key_of(identity)
    assert identity.private_bytes_raw() not in (hooks.key_of(identity), hooks.key_of(identity)[::-1])


def test_a_request_never_prints_what_came_from_outside():
    request = hooks.HookRequest(token="nhk_" + "t" * 43, method="POST", query="key=hidden-query", headers={"authorization": "hidden-header"},
                                body=b"hidden-body", received_at=1.0)

    assert "hidden" not in repr(request) and "nhk_" not in repr(request)
