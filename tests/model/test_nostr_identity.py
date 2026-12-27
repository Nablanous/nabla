"""에이전트 Nostr 신원(`backend/nostr_identity.py`, D589) — 봉인된 가짜 키링(`fake_keyring`)과 임시 데이터 뿌리로만 잰다.

처음 필요할 때 만들기(lazy, owner 결정 Q2) · 키링을 쓸 수 없을 때 오류 없이 건너뛰기 · 상태 여덟 · 끊긴 쓰기 · 바꾸기 · NIP-49 백업과
되살리기 · 데이터 뿌리를 옮긴 뒤의 다시 잇기(복사만) · 에이전트 지우기의 orphaned · 지우기 · Del 의 예약 범위 · 만들지 않는 읽기 · 감사 · CLI.
열쇠는 모두 시험이 그 자리에서 뽑은 일회용이고, 비밀 꼴을 찾는 단언은 참 · 거짓만 남겨 실패해도 값을 찍지 않는다.
"""
from __future__ import annotations
from _optional import needs

import json
import re
import shutil
import time
from pathlib import Path

import pytest

from backend import app_secrets, atomic_io, audit, cli, nostr_codec, nostr_identity as ni, redact, roster

APP = app_secrets.APP_IDENTITY
SECRETISH = re.compile(r"(?i)\b(?:nsec|ncryptsec)1[02-9ac-hj-np-z]{20,}")
RAW_NSEC = re.compile(r"(?i)\bnsec1[02-9ac-hj-np-z]{20,}")
FAST = 4                      # 시험 안에서만 쓰는 약한 백업 강도 — 실제 선택지(16 · 18)는 한 번에 1초 남짓이다
PASSPHRASE = "a long enough passphrase"


def _clean(value, pattern=SECRETISH) -> bool:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return pattern.search(text) is None


@pytest.fixture
def root(tmp_path, monkeypatch, fake_keyring):
    data = tmp_path / "root"
    (data / "registry" / "roster").mkdir(parents=True)
    monkeypatch.setenv("NABLA_ROOT", str(data))
    monkeypatch.setattr(ni, "LOG_N_CHOICES", (FAST, 16, 18))
    audit.flush()
    yield data
    audit.flush()


def add_agent(data: Path, agent_id: str) -> None:
    doc = {"id": agent_id, "name": agent_id.title(), "runtime": "cli", "source": "user"}
    (data / "registry" / "roster" / f"{agent_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def record_path(data: Path, kind: str, ident: str) -> Path:
    return data / "config" / "agent-identity" / kind / f"{ident}.json"


def record(data: Path, kind: str = "roster", ident: str = "scout") -> dict:
    return json.loads(record_path(data, kind, ident).read_text(encoding="utf-8"))


def stored_pubkey(scope: str, field: str):
    value = app_secrets.get(scope, APP, field)
    return None if value is None else nostr_codec.public_key_hex(nostr_codec.nsec_decode(value))


def writes(fake_keyring) -> list:
    return [call for call in fake_keyring.calls if call[0] in ("set", "delete")]


def scout(data: Path) -> ni.Subject:
    add_agent(data, "scout")
    return ni.subject("roster", "scout")


# ── 처음 필요할 때 만들기 · 키링이 없을 때 ───────────────────────────────────

def test_the_first_need_creates_the_identity_once_and_the_secret_lives_only_in_the_keyring(root, fake_keyring):
    subj = scout(root)
    view = ni.ensure(subj)
    assert view["state"] == "ready" and view["seq"] == 1 and view["created_by"] == "lazy" and view["store"] == "hermetic"
    assert view["npub"] == nostr_codec.npub_encode(bytes.fromhex(view["pubkey"]))
    rec = record(root)
    assert rec["pubkey"] == view["pubkey"] and rec["root_id"] == app_secrets.root_id(root) and rec["state"] == "active"
    assert stored_pubkey("scout", "nostr.1") == rec["pubkey"]
    assert _clean(record_path(root, "roster", "scout").read_text(encoding="utf-8")) and _clean(view)
    before = writes(fake_keyring)
    again = ni.ensure(subj)
    assert again["npub"] == view["npub"] and writes(fake_keyring) == before      # 두 번째부터는 읽기만


def test_without_secure_storage_nothing_is_created_nothing_raises_and_no_lock_is_taken(root, monkeypatch):
    subj = scout(root)

    def no_keyring():
        raise app_secrets.SecureStorageUnavailable()

    monkeypatch.setattr(app_secrets, "_load_backend", no_keyring)
    view = ni.ensure(subj)
    assert (view["state"], view["npub"], view["store"]) == ("unavailable", None, None)
    assert not (root / "config" / "agent-identity").exists() and not (root / "config" / "apps" / "locks").exists()
    assert ni.status(subj, check=False)["state"] == "none"
    listing = ni.list_all()
    assert listing["available"] is False and {row["state"] for row in listing["identities"]} == {"none"}
    for call in (lambda: ni.create(subj), ni.create_missing):
        with pytest.raises(ni.IdentityError) as refused:
            call()
        assert refused.value.status == 503 and str(refused.value) == ni.UNAVAILABLE


def test_a_keyring_that_refuses_the_write_is_skipped_and_the_next_need_retries(root, fake_keyring):
    subj = scout(root)
    fake_keyring.broken = True
    view = ni.ensure(subj)
    assert view["state"] == "unavailable" and view["npub"] is None and not record_path(root, "roster", "scout").exists()
    fake_keyring.broken = False
    assert ni.ensure(subj)["state"] == "ready"


def test_a_missing_agent_gets_no_identity(root):
    with pytest.raises(ni.IdentityError) as missing:
        ni.subject("roster", "ghost")
    assert missing.value.status == 404
    for kind, ident in (("roster", "Bad Id"), ("roster", "../x"), ("platform", "zed"), ("node", "scout"), ("roster", 7)):
        with pytest.raises(ni.IdentityError):
            ni.subject(kind, ident)


# ── 상태 ─────────────────────────────────────────────────────────────────

def test_key_missing_mismatch_and_moved_are_told_apart_and_never_replaced_silently(root, fake_keyring):
    subj = scout(root)
    first = ni.ensure(subj)
    with app_secrets.lock("scout"):
        app_secrets.delete("scout", APP, "nostr.1")
    assert ni.status(subj)["state"] == "key_missing"
    assert ni.status(subj, check=False)["state"] == "ready"                 # 기록만 보면 모른다
    kept = ni.ensure(subj)
    assert kept["state"] == "key_missing" and kept["npub"] == first["npub"] and not app_secrets.get("scout", APP, "nostr.1")
    with app_secrets.lock("scout"):
        app_secrets.put("scout", APP, "nostr.1", nostr_codec.nsec_encode(nostr_codec.new_secret()))
    assert ni.status(subj)["state"] == "mismatch"
    doc = record(root)
    doc["root_id"] = "0" * 16
    record_path(root, "roster", "scout").write_text(json.dumps(doc), encoding="utf-8")
    assert ni.status(subj)["state"] == "moved" and ni.ensure(subj)["npub"] == first["npub"]


def test_an_unreadable_record_is_reported_and_never_overwritten(root, fake_keyring):
    subj = scout(root)
    path = record_path(root, "roster", "scout")
    path.parent.mkdir(parents=True)
    for broken in ("{not json", json.dumps({"state": "active", "seq": 1, "pubkey": "zz", "root_id": "0" * 16}), json.dumps([1])):
        path.write_text(broken, encoding="utf-8")
        with pytest.raises(ni.IdentityError) as unreadable:
            ni.ensure(subj)
        assert unreadable.value.status == 409 and path.read_text(encoding="utf-8") == broken
    assert [row["state"] for row in ni.list_all()["identities"] if row["id"] == "scout"] == ["unreadable"]
    assert ni.profile_view("scout")["state"] == "none"


def test_a_record_saved_in_another_encoding_is_unreadable_and_listing_and_backup_carry_on(root, fake_keyring):
    """손으로 고치다 UTF-16 으로 저장한 기록 — 그 대상만 "읽을 수 없음"(409)이고, 목록 · 모두 백업은 그 줄을 건너뛰고 계속하며 파일은 그대로다(Codex 4회차)."""
    subj = scout(root)
    add_agent(root, "critic")
    ni.ensure(subj)
    ni.ensure(ni.subject("roster", "critic"))
    path = record_path(root, "roster", "scout")
    damaged = path.read_text(encoding="utf-8").encode("utf-16")
    path.write_bytes(damaged)
    with pytest.raises(ni.IdentityError) as unreadable:
        ni.ensure(subj)
    assert unreadable.value.status == 409 and str(unreadable.value) == ni.UNREADABLE
    rows = {row["id"]: row["state"] for row in ni.list_all()["identities"]}
    assert rows["scout"] == "unreadable" and rows["critic"] == "ready"
    doc = ni.export_all(PASSPHRASE, log_n=FAST)
    assert [item["subject"]["id"] for item in doc["identities"]] == ["critic"]        # Del 은 이 시험에서 신원을 만든 적이 없다
    assert [(s["id"], s["reason"]) for s in doc["skipped"]] == [("scout", ni.UNREADABLE)]
    assert ni.profile_view("scout")["state"] == "none" and path.read_bytes() == damaged


def test_a_failed_record_write_after_the_key_write_is_reported_and_the_next_need_starts_over(root, fake_keyring, monkeypatch):
    subj = scout(root)
    real = atomic_io.write_json

    def full_disk(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(atomic_io, "write_json", full_disk)
    with pytest.raises(ni.IdentityError) as unsaved:
        ni.ensure(subj)
    assert unsaved.value.status == 500 and str(unsaved.value) == ni.UNSAVED and "disk" not in str(unsaved.value)
    monkeypatch.setattr(atomic_io, "write_json", real)
    view = ni.ensure(subj)
    assert view["state"] == "ready" and view["seq"] == 1 and stored_pubkey("scout", "nostr.1") == view["pubkey"]


# ── 만들지 않는 읽기 ──────────────────────────────────────────────────────

@needs("backend.platform_agents")
def test_listing_and_the_profile_neither_create_nor_open_the_keyring(root, fake_keyring):
    subj = scout(root)
    listing = ni.list_all()
    assert {(row["kind"], row["id"]) for row in listing["identities"]} == {("roster", "scout"), ("platform", "del")}
    assert ni.profile_view("scout") == {"state": "none", "npub": None, "pubkey": None}
    assert ni.status(subj, check=False)["state"] == "none"
    assert fake_keyring.calls == [] and not (root / "config" / "agent-identity").exists()
    made = ni.ensure(subj)
    fake_keyring.calls.clear()
    assert [row["npub"] for row in ni.list_all()["identities"] if row["id"] == "scout"] == [made["npub"]]
    assert ni.profile_view("scout") == {"state": "active", "npub": made["npub"], "pubkey": made["pubkey"]}
    assert ni.ensure(subj, check=False)["state"] == "ready" and fake_keyring.calls == []


def test_the_agent_profile_carries_the_npub_from_the_record_without_opening_the_keyring(root, fake_keyring):
    from backend import agent_profiles

    subj = scout(root)
    assert agent_profiles.build("scout")["identity"]["state"] == "none" and not (root / "config" / "agent-identity").exists()
    made = ni.ensure(subj)
    fake_keyring.calls.clear()
    section = agent_profiles.build("scout")["identity"]
    assert (section["state"], section["npub"], section["source"]) == ("active", made["npub"], "nostr_identity") and fake_keyring.calls == []
    assert "identity" in agent_profiles.HOST_SECTIONS                       # 이 PC 의 키링에 사는 열쇠의 이름 — 내보내기에서는 host_only 다


@needs("backend.platform_agents")
def test_create_now_and_create_missing_are_the_optional_eager_path(root, fake_keyring):
    subj = scout(root)
    add_agent(root, "critic")
    ni.ensure(subj)
    with pytest.raises(ni.IdentityError) as already:
        ni.create(subj)
    assert already.value.status == 409
    assert ni.create(ni.subject("roster", "critic"))["created_by"] == "session"
    done = ni.create_missing()["results"]
    assert [(row["kind"], row["id"], row["result"]) for row in done] == [("platform", "del", "created")]
    assert ni.create_missing()["results"] == []


# ── 바꾸기 · 백업 · 되살리기 ──────────────────────────────────────────────

def test_rotation_keeps_the_old_name_in_history_and_drops_the_old_slot(root, fake_keyring):
    subj = scout(root)
    old = ni.ensure(subj)
    with pytest.raises(ni.IdentityError) as unconfirmed:
        ni.rotate(subj, confirm="Scout")
    assert unconfirmed.value.status == 400 and str(unconfirmed.value) == ni.CONFIRM
    new = ni.rotate(subj, confirm="scout")
    assert new["state"] == "ready" and new["seq"] == 2 and new["npub"] != old["npub"]
    assert [(item["npub"], item["reason"]) for item in new["history"]] == [(old["npub"], "rotated")]
    assert app_secrets.get("scout", APP, "nostr.1") is None and stored_pubkey("scout", "nostr.2") == new["pubkey"]
    with app_secrets.lock("scout"):
        app_secrets.delete("scout", APP, "nostr.2")
    replaced = ni.rotate(subj, confirm="scout")
    assert replaced["history"][-1]["reason"] == "replaced_missing" and ni.status(subj)["state"] == "ready"


def test_a_backup_opens_only_with_its_passphrase_and_restores_a_missing_key(root, fake_keyring):
    subj = scout(root)
    made = ni.ensure(subj)
    for passphrase, strength, why in (("short", FAST, ni.SHORT_PASSPHRASE), (PASSPHRASE, 17, ni.BAD_LOG_N), (PASSPHRASE, True, ni.BAD_LOG_N),
                                      (None, FAST, ni.SHORT_PASSPHRASE)):
        with pytest.raises(ni.IdentityError) as refused:
            ni.export_backup(subj, passphrase, log_n=strength)
        assert str(refused.value) == why
    out = ni.export_backup(subj, PASSPHRASE, log_n=FAST)
    assert out["npub"] == made["npub"] and out["ncryptsec"].startswith("ncryptsec1") and _clean(out, RAW_NSEC)
    secret, key_security = nostr_codec.decrypt_secret(out["ncryptsec"], PASSPHRASE)
    assert nostr_codec.public_key_hex(secret) == made["pubkey"] and key_security == 0x01
    assert record(root)["backup"]["log_n"] == FAST and ni.status(subj)["backup"]["log_n"] == FAST
    with app_secrets.lock("scout"):
        app_secrets.delete("scout", APP, "nostr.1")
    with pytest.raises(ni.IdentityError) as wrong:
        ni.restore(out["ncryptsec"], "not the passphrase", kind="roster", subject_id="scout")
    assert (wrong.value.status, str(wrong.value)) == (400, nostr_codec.BAD_PASSPHRASE) and ni.status(subj)["state"] == "key_missing"
    back = ni.restore(out["ncryptsec"], PASSPHRASE, kind="roster", subject_id="scout")["results"]
    assert [(r["result"], r["npub"]) for r in back] == [("restored", made["npub"])] and ni.status(subj)["state"] == "ready"


def test_restoring_a_backup_over_a_record_keeps_the_worse_key_security_byte(root, fake_keyring, tmp_path, monkeypatch):
    """같은 열쇠의 백업을 기록 위에 되살리면 NIP-49 열쇠 보안 바이트는 기록과 백업 가운데 더 나쁜 쪽이고(`0x00` > `0x02` > `0x01`) 다음 백업이 그 값을
    싣는다. 기록이 없는 자리에 들이면 백업의 값 그대로다(Codex, db7dfc7d: `0x00` 백업을 `0x01` 기록 위에 되살리면 `0x01` 이 남아, 다음 백업이 위험하게
    다뤄진 적이 없다고 적었다)."""
    subj = scout(root)
    made = ni.ensure(subj)
    secret, _ = nostr_codec.decrypt_secret(ni.export_backup(subj, PASSPHRASE, log_n=FAST)["ncryptsec"], PASSPHRASE)

    def backup(key_security: int) -> str:
        return nostr_codec.encrypt_secret(secret, PASSPHRASE, log_n=FAST, key_security=key_security)

    def carried() -> int:                                                     # 다음 백업이 싣는 값
        return nostr_codec.decrypt_secret(ni.export_backup(subj, PASSPHRASE, log_n=FAST)["ncryptsec"], PASSPHRASE)[1]

    worse = {(0x01, 0x01): 0x01, (0x01, 0x00): 0x00, (0x01, 0x02): 0x02, (0x00, 0x01): 0x00, (0x00, 0x02): 0x00,
             (0x00, 0x00): 0x00, (0x02, 0x01): 0x02, (0x02, 0x00): 0x00, (0x02, 0x02): 0x02}
    for (held, imported), saved in worse.items():
        doc = record(root)
        doc["key_security"] = held
        record_path(root, "roster", "scout").write_text(json.dumps(doc), encoding="utf-8")
        back = ni.restore(backup(imported), PASSPHRASE, kind="roster", subject_id="scout")["results"]
        assert [(r["result"], r["npub"]) for r in back] == [("restored", made["npub"])]
        assert (held, imported, record(root)["key_security"], carried()) == (held, imported, saved, saved)
    other = tmp_path / "new-pc"
    shutil.copytree(root / "registry", other / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(other))
    back = ni.restore(backup(0x00), PASSPHRASE, kind="roster", subject_id="scout")["results"]
    assert [(r["result"], r["npub"]) for r in back] == [("imported", made["npub"])]
    assert (record(other)["key_security"], carried()) == (0x00, 0x00)


def test_restore_refuses_a_raw_secret_key_and_another_agents_backup(root, fake_keyring):
    subj = scout(root)
    add_agent(root, "critic")
    ni.ensure(subj)
    ni.ensure(ni.subject("roster", "critic"))
    with pytest.raises(ni.IdentityError) as raw:
        ni.restore(nostr_codec.nsec_encode(nostr_codec.new_secret()), PASSPHRASE, kind="roster", subject_id="scout")
    assert raw.value.status == 400 and str(raw.value) == ni.RAW_SECRET
    critic_backup = ni.export_backup(ni.subject("roster", "critic"), PASSPHRASE, log_n=FAST)["ncryptsec"]
    with pytest.raises(ni.IdentityError) as crossed:
        ni.restore(critic_backup, PASSPHRASE, kind="roster", subject_id="scout")
    assert (crossed.value.status, str(crossed.value)) == (400, ni.WRONG_AGENT)
    assert ni.status(subj)["state"] == "ready"
    # 신원이 없는 에이전트에도 다른 에이전트의 백업은 들이지 않는다 — 두 에이전트가 한 열쇠를 나눠 갖게 된다
    add_agent(root, "scribe")
    with pytest.raises(ni.IdentityError) as shared:
        ni.restore(critic_backup, PASSPHRASE, kind="roster", subject_id="scribe")
    assert (shared.value.status, str(shared.value)) == (400, ni.WRONG_AGENT) and not record_path(root, "roster", "scribe").exists()


@needs("backend.platform_agents")
def test_a_backup_of_every_identity_restores_on_another_computer(root, fake_keyring, tmp_path, monkeypatch):
    subj = scout(root)
    add_agent(root, "critic")
    names = {(v["kind"], v["id"]): v["npub"] for v in (ni.ensure(subj), ni.ensure(ni.subject("roster", "critic")),
                                                        ni.ensure(ni.subject("platform", "del")))}
    doc = ni.export_all(PASSPHRASE, log_n=FAST)
    assert doc["format"] == ni.BACKUP_FORMAT and doc["skipped"] == [] and _clean(doc, RAW_NSEC)
    assert {(item["subject"]["kind"], item["subject"]["id"]): item["npub"] for item in doc["identities"]} == names
    other = tmp_path / "other-pc"
    shutil.copytree(root / "registry", other / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(other))
    results = ni.restore(json.loads(json.dumps(doc)), PASSPHRASE)["results"]
    assert sorted(r["result"] for r in results) == ["imported"] * 3
    assert {(k, i): ni.ensure(ni.subject(k, i))["npub"] for k, i in names} == names
    tampered = json.loads(json.dumps(doc))
    tampered["identities"][0]["npub"] = nostr_codec.npub_encode(nostr_codec.public_key(nostr_codec.new_secret()))   # 적힌 이름 ≠ 풀린 열쇠
    assert ni.restore(tampered, PASSPHRASE)["results"][0]["reason"] == ni.WRONG_AGENT
    for bad in ({"format": "other", "identities": []}, {"identities": "x"}, 42):
        with pytest.raises(ni.IdentityError) as refused:
            ni.restore(bad, PASSPHRASE)
        assert str(refused.value) == ni.BAD_BACKUP_FILE
    smuggled = json.loads(json.dumps(doc))
    smuggled["identities"][0]["ncryptsec"] = nostr_codec.nsec_encode(nostr_codec.new_secret())
    with pytest.raises(ni.IdentityError) as raw:
        ni.restore(smuggled, PASSPHRASE)
    assert str(raw.value) == ni.RAW_SECRET


@needs("backend.platform_agents")
def test_backup_and_restore_share_one_size_limit_and_never_cut_a_file_silently(root, fake_keyring, monkeypatch):
    """모두 백업과 되살리기는 같은 상한을 쓴다 — 넘으면 열쇠를 하나도 꺼내거나 들이기 전에 거절한다(Codex 3회차: 501 개를 내보내고 500 개만 말없이 들였다)."""
    for agent_id in ("scout", "critic"):
        add_agent(root, agent_id)
        ni.ensure(ni.subject("roster", agent_id))
    ni.ensure(ni.subject("platform", "del"))
    monkeypatch.setattr(ni, "BACKUP_MAX_ITEMS", 3)
    doc = ni.export_all(PASSPHRASE, log_n=FAST)
    assert len(doc["identities"]) == 3
    monkeypatch.setattr(ni, "BACKUP_MAX_ITEMS", 2)
    with pytest.raises(ni.IdentityError) as too_many:
        ni.export_all(PASSPHRASE, log_n=FAST)
    assert (too_many.value.status, str(too_many.value)) == (400, ni.TOO_MANY)
    for subj in (ni.subject("roster", "scout"), ni.subject("roster", "critic"), ni.subject("platform", "del")):
        ni.delete(subj, confirm=subj.id)
    with pytest.raises(ni.IdentityError) as refused:
        ni.restore(doc, PASSPHRASE)
    assert str(refused.value) == ni.TOO_MANY
    assert [record(root, k, i)["state"] for k, i in (("roster", "scout"), ("roster", "critic"), ("platform", "del"))] == ["deleted"] * 3


# ── 뿌리 옮김 · 에이전트 지우기 · 지우기 ───────────────────────────────────

def test_a_moved_data_root_is_reconnected_by_copying_the_key_and_the_old_slot_stays(root, fake_keyring, tmp_path, monkeypatch):
    subj = scout(root)
    made = ni.ensure(subj)
    old_rid = app_secrets.root_id(root)
    moved = tmp_path / "moved"
    shutil.copytree(root / "registry", moved / "registry")
    shutil.copytree(root / "config" / "agent-identity", moved / "config" / "agent-identity")
    monkeypatch.setenv("NABLA_ROOT", str(moved))
    assert ni.status(subj)["state"] == "moved" and ni.ensure(subj)["npub"] == made["npub"]
    back = ni.relink(subj)
    assert back["state"] == "ready" and back["npub"] == made["npub"] and record(moved)["root_id"] == app_secrets.root_id(moved)
    assert app_secrets.get_at_root_id(old_rid, "scout", APP, "nostr.1") is not None      # 복사만 — 옛 뿌리(다른 설치일 수 있다)는 그대로
    with pytest.raises(ni.IdentityError) as again:
        ni.relink(subj)
    assert again.value.status == 409 and str(again.value) == ni.NOT_MOVED
    doc = record(moved)
    doc["root_id"] = "f" * 16
    record_path(moved, "roster", "scout").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ni.IdentityError) as gone:
        ni.relink(subj)
    assert str(gone.value) == ni.OLD_KEY_GONE


def test_removing_the_agent_keeps_the_key_as_orphaned_and_a_re_added_agent_can_take_it_back(root, fake_keyring):
    subj = scout(root)
    made = ni.ensure(subj)
    roster.delete_agent("scout")
    rec = record(root)
    assert rec["state"] == "orphaned" and rec.get("orphaned_at") and stored_pubkey("scout", "nostr.1") == made["pubkey"]
    view = ni.ensure(ni.subject("roster", "scout", must_exist=False))
    assert view["state"] == "orphaned" and view["npub"] == made["npub"] and view["agent_exists"] is False
    assert [row["state"] for row in ni.list_all()["identities"] if row["id"] == "scout"] == ["orphaned"]
    add_agent(root, "scout")
    assert ni.ensure(subj)["state"] == "orphaned"                       # 같은 id 로 다시 들여도 사람이 고른다
    taken = ni.adopt(subj)
    assert taken["state"] == "ready" and taken["npub"] == made["npub"] and "orphaned_at" not in record(root)
    with pytest.raises(ni.IdentityError) as twice:
        ni.adopt(subj)
    assert twice.value.status == 409


def test_removing_a_user_model_removes_its_agent_without_a_dialog_and_still_keeps_the_key(root, fake_keyring):
    """모델 지우기(`DELETE /api/registry/models/{model_id}`)는 같은 id 의 로스터 편을 확인 창 없이 같이 지운다(`registry_api.remove_model` →
    `roster.delete_agent`) — 그 길에서도 신원은 `orphaned` 로 남고 서명 열쇠가 사라지지 않는다(PRD E8-3). 끝점 지우기의 연쇄도 같은 `delete_agent` 다."""
    from backend import registry_api

    (root / "registry" / "models.json").write_text(json.dumps([{"id": "apix", "interface": "api", "source": "user", "provider": "openai"}]), encoding="utf-8")
    add_agent(root, "apix")
    made = ni.ensure(ni.subject("roster", "apix"))
    assert registry_api.remove_model("apix") == {"deleted": True, "id": "apix"}
    assert roster.get_agent("apix") is None
    assert record(root, "roster", "apix")["state"] == "orphaned" and stored_pubkey("apix", "nostr.1") == made["pubkey"]


def test_a_single_line_backup_comes_back_after_the_fresh_identity_is_deleted(root, fake_keyring, tmp_path, monkeypatch):
    """새 PC 에서 상세를 처음 열면 새 신원이 생긴다. 옛 PC 의 한 줄짜리 백업을 들이려면 그 새 신원을 지운 뒤 되살린다 — 지운 신원은 다음 읽기가 다시
    만들지 않으므로 그 사이에 자리가 남는다(Codex 2회차)."""
    subj = scout(root)
    old = ni.ensure(subj)
    backup = ni.export_backup(subj, PASSPHRASE, log_n=FAST)["ncryptsec"]
    other = tmp_path / "new-pc"
    shutil.copytree(root / "registry", other / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(other))
    fresh = ni.ensure(subj)                                                   # 새 PC 의 첫 열기
    assert fresh["npub"] != old["npub"]
    ni.delete(subj, confirm="scout")
    assert ni.ensure(subj)["state"] == "deleted"
    back = ni.restore(backup, PASSPHRASE, kind="roster", subject_id="scout")["results"]
    assert [(r["result"], r["npub"]) for r in back] == [("imported", old["npub"])]
    assert ni.ensure(subj)["npub"] == old["npub"] and ni.status(subj)["state"] == "ready"


@needs("backend.platform_agents")
def test_two_restores_of_one_backup_into_different_agents_cannot_both_win(root, fake_keyring, monkeypatch):
    """같은 백업을 서로 다른 두 대상(로스터 에이전트 · Del)에 동시에 되살려도 한 쪽만 들인다 — 판정과 기록 쓰기가 설치 전체의 잠금 안이다(Codex 2회차)."""
    import threading

    subj = scout(root)
    ni.ensure(subj)
    backup = ni.export_backup(subj, PASSPHRASE, log_n=FAST)["ncryptsec"]
    ni.delete(subj, confirm="scout")                                          # scout 도 Del 도 그 열쇠를 쥐지 않은 채로 시작한다
    real = ni._held_elsewhere
    gate = threading.Barrier(2)

    def slow_check(*args, **kwargs):                                          # 판정과 쓰기 사이를 넓힌다 — 잠금이 없으면 둘 다 지난다
        answer = real(*args, **kwargs)
        time.sleep(0.3)
        return answer

    monkeypatch.setattr(ni, "_held_elsewhere", slow_check)
    results = {}

    def run(kind, ident):
        gate.wait()
        try:
            results[(kind, ident)] = ni.restore(backup, PASSPHRASE, kind=kind, subject_id=ident)["results"][0]["result"]
        except ni.IdentityError as exc:
            results[(kind, ident)] = str(exc)

    threads = [threading.Thread(target=run, args=args) for args in (("roster", "scout"), ("platform", "del"))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(results.values()) == sorted(["imported", ni.WRONG_AGENT]), results


def test_an_identity_problem_never_blocks_removing_the_agent(root, fake_keyring, monkeypatch):
    subj = scout(root)
    ni.ensure(subj)
    real = atomic_io.write_json

    def full_disk(path, *args, **kwargs):
        if "agent-identity" in str(path):
            raise OSError("disk full")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(atomic_io, "write_json", full_disk)
    assert roster.delete_agent("scout") == {"deleted": True, "id": "scout"}
    monkeypatch.setattr(atomic_io, "write_json", real)
    assert record(root)["state"] == "active" and ni.status(ni.subject("roster", "scout", must_exist=False))["state"] == "orphaned"


def test_delete_removes_every_slot_and_only_a_person_makes_the_next_identity(root, fake_keyring):
    subj = scout(root)
    first = ni.ensure(subj)
    second = ni.rotate(subj, confirm="scout")
    with pytest.raises(ni.IdentityError):
        ni.delete(subj, confirm="")
    gone = ni.delete(subj, confirm="scout")
    assert (gone["state"], gone["npub"]) == ("deleted", None) and app_secrets.fields("scout", APP) == []
    assert [item["npub"] for item in gone["history"]] == [first["npub"], second["npub"]]
    for again in (lambda: ni.delete(subj, confirm="scout"), lambda: ni.export_backup(subj, PASSPHRASE, log_n=FAST)):
        with pytest.raises(ni.IdentityError) as nothing:
            again()
        assert nothing.value.status == 404 and str(nothing.value) == ni.NO_IDENTITY
    kept = ni.ensure(subj)                                                     # 다음 읽기는 지운 신원을 저절로 다시 만들지 않는다
    assert (kept["state"], kept["npub"]) == ("deleted", None) and app_secrets.fields("scout", APP) == []
    fresh = ni.create(subj)                                                   # 사람이 고른다 — 앞당겨 만들기(또는 백업에서 되살리기)
    assert fresh["state"] == "ready" and fresh["seq"] == 3 and fresh["npub"] not in (first["npub"], second["npub"])


# ── Del 의 예약 범위 ─────────────────────────────────────────────────────

@needs("backend.platform_agents")
def test_del_keeps_its_key_in_the_reserved_platform_scope_apart_from_a_roster_agent_named_del(root, fake_keyring):
    add_agent(root, "del")
    platform = ni.ensure(ni.subject("platform", "del"))
    rostered = ni.ensure(ni.subject("roster", "del"))
    assert platform["npub"] != rostered["npub"]
    assert stored_pubkey(app_secrets.APP_PLATFORM, "del.nostr.1") == platform["pubkey"]
    assert stored_pubkey("del", "nostr.1") == rostered["pubkey"]
    assert ni.subject("platform", "nabla") == ni.Subject("platform", "del")          # 옛 이름(D136)


# ── 감사 · 가리기 · CLI ───────────────────────────────────────────────────

def test_the_audit_names_the_identity_and_never_a_secret(root, fake_keyring):
    subj = scout(root)
    made = ni.ensure(subj)
    ni.export_backup(subj, PASSPHRASE, log_n=FAST)
    ni.rotate(subj, confirm="scout")
    ni.delete(subj, confirm="scout")
    assert audit.flush()
    text = "".join(path.read_text(encoding="utf-8") for path in sorted((root / "audit").glob("*.jsonl")))
    kinds = [json.loads(line)["kind"] for line in text.splitlines() if line.strip()]
    assert [k for k in kinds if k.startswith("identity.")] == ["identity.create", "identity.export", "identity.rotate", "identity.delete"]
    assert made["npub"] in text and _clean(text) and PASSPHRASE not in text


def test_redaction_hides_nostr_secrets_and_their_backups_but_keeps_public_names(tmp_path):
    secret = nostr_codec.new_secret()
    nsec = nostr_codec.nsec_encode(secret)
    backup = nostr_codec.encrypt_secret(secret, PASSPHRASE, log_n=FAST)
    npub = nostr_codec.npub_encode(nostr_codec.public_key(secret))
    out = redact.audit_text(f"key={nsec} backup {backup} upper {nsec.upper()} name {npub}", data_root=tmp_path)
    assert _clean(out) and npub in out and out.count("<redacted>") >= 3


@needs("backend.platform_agents")
def test_the_cli_shows_an_npub_creating_it_on_first_need_and_lists_without_creating(root, fake_keyring, capsys):
    scout(root)
    assert cli.main(["agents", "identity", "list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert {row["state"] for row in listed["identities"]} == {"none"} and fake_keyring.calls == []
    assert cli.main(["agents", "identity", "show", "scout"]) == 0
    shown = capsys.readouterr().out.strip()
    assert shown == record(root)["npub"] and shown.startswith("npub1")
    assert cli.main(["agents", "identity", "show", "del", "--platform", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["kind"] == "platform" and doc["state"] == "ready" and _clean(doc)
    assert cli.main(["agents", "identity", "show", "ghost"]) == 2
    assert "Agent not found" in capsys.readouterr().err


def test_the_cli_says_secure_storage_is_missing_and_exits_1(root, monkeypatch, capsys):
    scout(root)

    def no_keyring():
        raise app_secrets.SecureStorageUnavailable()

    monkeypatch.setattr(app_secrets, "_load_backend", no_keyring)
    assert cli.main(["agents", "identity", "show", "scout"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "unavailable" in captured.err and ni.UNAVAILABLE in captured.err
