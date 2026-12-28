"""Where the sign-in of Nabla Connect is kept: in the system's key store, and in ``auth.json`` only when that does not take it.

The key store of these tests is the hermetic one. Like Windows it refuses an entry above 2,560 bytes, and a real sign-in is longer than that.
"""
from __future__ import annotations

import json

import pytest

from backend import app_secrets, connect_store
from backend.connect_store import KEYRING_SERVICE, ConnectStore

RELAY = "https://relay.example.test"
OTHER = "https://other.example.test"


@pytest.fixture(autouse=True)
def _key_store_on(monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "on")


@pytest.fixture
def store(tmp_path):
    opened = ConnectStore(tmp_path / "connect")
    yield opened
    opened.close()


def sign_in(*, turn: int = 1, token: int = 1300) -> dict:
    """As long as the ones Supabase gives out: a token of 1,300 characters, with the person's address and picture beside it."""
    return {
        "access_token": f"access-{turn}-".ljust(token, "a"), "refresh_token": f"refresh-{turn}", "expires_at": 1_800_000_000 + turn,
        "account": {"user_id": "usr-1", "email": "person@example.test", "tier": "free", "picture": "https://lh3.googleusercontent.com/a/" + "p" * 80},
        "auth_mode": "supabase",
    }


def tokens(found: dict | None) -> tuple[str, str] | None:
    return None if found is None else (found["access_token"], found["refresh_token"])


def test_a_real_sign_in_reaches_the_key_store_and_no_file(store, fake_keyring):
    given = sign_in()
    assert len(json.dumps(given, ensure_ascii=False).encode("utf-16-le")) > fake_keyring.BLOB_LIMIT      # one entry could not hold it
    store.save_auth(RELAY, given)
    assert not store.auth_file_path.exists()
    found = store.load_auth(RELAY)
    assert tokens(found) == tokens(given) and found["account"] == given["account"] and found["expires_at"] == given["expires_at"]
    assert store.load_auth(OTHER) is None


def test_a_renewal_replaces_every_part_and_signing_out_leaves_none(store, fake_keyring):
    store.save_auth(RELAY, sign_in(token=4000))
    long = len(fake_keyring.targets(KEYRING_SERVICE))
    store.save_auth(RELAY, sign_in(turn=2, token=300))
    assert tokens(store.load_auth(RELAY)) == tokens(sign_in(turn=2, token=300))
    assert 0 < len(fake_keyring.targets(KEYRING_SERVICE)) < long
    assert "access-1-" not in "".join(value for _target, _user, value in fake_keyring.entries.values())
    store.clear_auth(RELAY)
    assert store.load_auth(RELAY) is None and fake_keyring.targets(KEYRING_SERVICE) == [] and not store.auth_file_path.exists()


def test_a_sign_in_that_an_older_version_left_in_the_file_moves_at_the_next_renewal(store, fake_keyring, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    store.save_auth(RELAY, sign_in())
    store.put_secret("joined:one", "session-one")
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "on")
    assert store.auth_file_path.exists() and tokens(store.load_auth(RELAY)) == tokens(sign_in())        # still signed in after the update
    store.save_auth(RELAY, sign_in(turn=2))
    assert tokens(store.load_auth(RELAY)) == tokens(sign_in(turn=2))
    assert list(json.loads(store.auth_file_path.read_text(encoding="utf-8"))) == ["joined:one"]
    store.put_secret("joined:one", store.get_secret("joined:one"))
    assert not store.auth_file_path.exists() and store.get_secret("joined:one") == "session-one"


def test_an_entry_that_all_folders_shared_is_read_and_then_belongs_to_the_one_that_renewed_it(store, fake_keyring):
    name = connect_store._relay_keyring_username(RELAY)
    fake_keyring.set_password(KEYRING_SERVICE, name, json.dumps({**sign_in(token=60), "account": {"user_id": "usr-1"}, "relay_url": RELAY}))
    assert tokens(store.load_auth(RELAY)) == tokens(sign_in(token=60))
    store.save_auth(RELAY, sign_in(turn=2))
    assert fake_keyring.get_password(KEYRING_SERVICE, name) is None and tokens(store.load_auth(RELAY)) == tokens(sign_in(turn=2))


def test_the_file_holds_the_newest_sign_in_while_the_key_store_refuses(store, fake_keyring, caplog):
    store.save_auth(RELAY, sign_in())
    fake_keyring.broken = True
    store.save_auth(RELAY, sign_in(turn=2))
    assert tokens(store.load_auth(RELAY)) == tokens(sign_in(turn=2)) and "access-2-" not in caplog.text
    fake_keyring.broken = False                                              # the older one is still there, and does not come back
    assert tokens(store.load_auth(RELAY)) == tokens(sign_in(turn=2))
    store.save_auth(RELAY, sign_in(turn=3))
    assert tokens(store.load_auth(RELAY)) == tokens(sign_in(turn=3)) and not store.auth_file_path.exists()


def test_two_folders_of_one_computer_keep_their_own(store, tmp_path, fake_keyring):
    second = ConnectStore(tmp_path / "second")
    try:
        store.save_auth(RELAY, sign_in())
        assert second.load_auth(RELAY) is None
        second.save_auth(RELAY, sign_in(turn=2))
        store.clear_auth(RELAY)
        assert store.load_auth(RELAY) is None and tokens(second.load_auth(RELAY)) == tokens(sign_in(turn=2))
    finally:
        second.close()


def test_named_secrets_are_kept_and_dropped_the_same_way(store, fake_keyring):
    fake_keyring.set_password(KEYRING_SERVICE, "joined:old", "from-an-older-version")
    store.put_secret("joined:long", "s" * 3000)
    assert (store.get_secret("joined:long"), store.get_secret("joined:old"), store.get_secret("joined:none")) == ("s" * 3000, "from-an-older-version", None)
    assert not store.auth_file_path.exists()
    store.drop_secret("joined:long")
    store.drop_secret("joined:old")
    assert store.get_secret("joined:long") is None and store.get_secret("joined:old") is None and fake_keyring.targets(KEYRING_SERVICE) == []


def test_without_a_key_store_everything_stays_in_the_private_file(store, monkeypatch):
    def none_here():
        raise app_secrets.SecureStorageUnavailable()

    monkeypatch.setattr(app_secrets, "_load_backend", none_here)
    store.save_auth(RELAY, sign_in())
    store.put_secret("joined:one", "session-one")
    assert tokens(store.load_auth(RELAY)) == tokens(sign_in()) and store.get_secret("joined:one") == "session-one"
    store.clear_auth(RELAY)
    store.drop_secret("joined:one")
    assert not store.auth_file_path.exists()
