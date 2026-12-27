"""주인의 신뢰 정책(D741, `backend/agent_trust.py`) — 정책 파일의 기본 · 실패 · 넓히기 규칙, 읽기 캐시, 구역과 주인의 테두리 판정을 앱 없이 잰다."""
from __future__ import annotations

import json
import os
import shutil

import pytest

from _paths import REPO_ROOT
from backend import agent_trust, atomic_io, handoff_packs, reports, tasks


@pytest.fixture
def root(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    shutil.copytree(REPO_ROOT / "registry", data / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(data))
    return data


def conn(cid, *, tenant=None, kind="personal", can=None, revoked=False):
    body = {"kind": kind, "service": "other", "can": can if can is not None else {"messages": True, "handoffs": True}}
    if tenant is not None:
        body["tenant"] = tenant
    tasks.put_connection(cid, body)
    doc = tasks.get_connection(cid)
    if revoked:
        doc = {**doc, "revoked_at": "2026-12-12T00:00:00Z"}
    return doc


# ── 정책 파일 ───────────────────────────────────────────────────────────────────────────────
def test_the_policy_defaults_to_on_and_reads_a_broken_file_as_off(root):
    assert agent_trust.policy() == {"auto_handoffs": True, "open_messages": True, "updated_at": None}
    assert agent_trust.view()["scope"] == "same_owner"
    path = root / "config" / "agent-trust.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    for broken in ("{not json", "[]", "null"):
        path.write_text(broken, encoding="utf-8")
        assert agent_trust.policy() == {"auto_handoffs": False, "open_messages": False, "updated_at": None, "unreadable": True}
        assert agent_trust.view()["unreadable"] is True
    path.write_text(json.dumps({"auto_handoffs": "yes", "open_messages": True}), encoding="utf-8")
    assert agent_trust.policy()["auto_handoffs"] is False and agent_trust.policy()["open_messages"] is True
    path.unlink()
    path.mkdir()                                                                       # 파일이 아닌 것은 없는 것과 같다(기본값)
    assert agent_trust.policy()["open_messages"] is True


def test_turning_on_is_session_only_and_turning_off_is_not(root):
    off = agent_trust.set_policy({"open_messages": False}, session=False)
    assert off["open_messages"] is False and off["auto_handoffs"] is True
    with pytest.raises(tasks.SessionOnly):
        agent_trust.set_policy({"open_messages": True}, session=False)
    assert agent_trust.policy()["open_messages"] is False                             # 거절된 넓히기는 아무것도 쓰지 않았다
    assert agent_trust.set_policy({"open_messages": True}, session=True)["open_messages"] is True
    for bad in ({}, {"open_messages": 1}, {"auto_handoffs": "on"}, {"other": True}, [], None):
        with pytest.raises(tasks.Invalid):
            agent_trust.set_policy(bad, session=True)
    stored = json.loads((root / "config" / "agent-trust.json").read_text(encoding="utf-8"))
    assert stored["schema"] == agent_trust.SCHEMA and stored["open_messages"] is True and stored["updated_at"]


def test_a_stored_handoff_choice_is_read_as_on_kept_as_written_and_an_unreadable_file_still_holds_it_off(root):
    # D750 - 예전 판이 저장한 `auto_handoffs: false` 는 읽는 자리에서 무시한다(인계는 늘 켜짐). 메시지 칸은 저장된 그대로다
    path = root / "config" / "agent-trust.json"
    atomic_io.write_json(path, {"schema": 1, "auto_handoffs": False, "open_messages": False, "updated_at": "2026-12-13T00:00:00Z"})
    assert agent_trust.policy() == {"auto_handoffs": True, "open_messages": False, "updated_at": "2026-12-13T00:00:00Z"}
    assert agent_trust.view()["auto_handoffs"] is True
    # 다른 칸을 고쳐도 옛 값은 원본에 그대로 남는다 - 내려간 판이 제 값을 찾는다. 판정은 여전히 켜짐이다
    agent_trust.set_policy({"open_messages": True}, session=True)
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["auto_handoffs"] is False and stored["open_messages"] is True
    assert agent_trust.policy()["auto_handoffs"] is True
    # 옛 손님이 보내는 인계 칸도 받는다 - 원본에만 쓰고 판정을 바꾸지 않으며, 늘 켜진 칸의 "켜기" 는 넓히기가 아니다(토큰으로도 된다)
    assert agent_trust.set_policy({"auto_handoffs": True}, session=False)["auto_handoffs"] is True
    assert json.loads(path.read_text(encoding="utf-8"))["auto_handoffs"] is True
    assert agent_trust.set_policy({"auto_handoffs": False}, session=False)["auto_handoffs"] is True
    assert json.loads(path.read_text(encoding="utf-8"))["auto_handoffs"] is False
    # 꼴이 틀린 칸과 못 읽는 파일은 고정과 상관없이 꺼짐이다(넓게 읽지 않는다)
    path.write_text(json.dumps({"auto_handoffs": None, "open_messages": True}), encoding="utf-8")
    assert agent_trust.policy()["auto_handoffs"] is False
    path.write_text("{broken", encoding="utf-8")
    assert agent_trust.policy()["auto_handoffs"] is False and agent_trust.view()["unreadable"] is True
    # 못 읽는 파일을 다시 쓰면 고정된 인계가 다시 켜진다 - 넓히기라 브라우저 세션만이고, 거절된 저장은 아무것도 쓰지 않는다
    with pytest.raises(tasks.SessionOnly):
        agent_trust.set_policy({"open_messages": False}, session=False)
    assert path.read_text(encoding="utf-8") == "{broken"
    again = agent_trust.set_policy({"open_messages": False}, session=True)
    assert again["auto_handoffs"] is True and again["open_messages"] is False and "unreadable" not in again


def test_the_read_cache_follows_every_change_to_the_file(root, monkeypatch):
    agent_trust.set_policy({"open_messages": False}, session=False)
    agent_trust._forget()                                                              # 저장의 답(`view`)이 이미 캐시를 채웠다 - 처음부터 센다
    reads = []
    real = agent_trust._parse
    monkeypatch.setattr(agent_trust, "_parse", lambda path: (reads.append(path), real(path))[1])
    for _ in range(50):
        assert agent_trust.policy()["open_messages"] is False
    assert len(reads) == 1                                                             # 같은 파일은 한 번만 해석한다
    # 다른 손이 고친 파일(원자적 쓰기 - 새 파일)은 다음 판정에서 다시 읽는다(`updated_at` 이 사라진 것이 다시 읽은 표지다). 인계 칸은 고정이다(D750)
    atomic_io.write_json(root / "config" / "agent-trust.json", {"schema": 1, "auto_handoffs": False, "open_messages": False})
    assert agent_trust.policy() == {"auto_handoffs": True, "open_messages": False, "updated_at": None}
    # 같은 크기로 그 자리에서 고쳐도 바뀐 시각이 다르면 다시 읽는다
    path = root / "config" / "agent-trust.json"
    text = path.read_text(encoding="utf-8")
    flipped = text.replace('"open_messages": false', '"open_messages": true ')
    assert len(flipped) == len(text)
    st = path.stat()
    path.write_text(flipped, encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert agent_trust.policy()["open_messages"] is True
    # 못 읽은 결과는 담지 않는다 - 고친 뒤 곧바로 다시 읽는다
    path.write_text("{oops", encoding="utf-8")
    assert agent_trust.policy()["unreadable"] is True
    path.write_text(json.dumps({"auto_handoffs": True, "open_messages": False}), encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 3_000_000_000))
    assert agent_trust.policy()["open_messages"] is False and "unreadable" not in agent_trust.policy()
    # 데이터 뿌리가 바뀌면 다른 파일이다
    other = root.parent / "other"
    other.mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(other))
    assert agent_trust.policy() == {"auto_handoffs": True, "open_messages": True, "updated_at": None}


# ── 구역 · 테두리 ──────────────────────────────────────────────────────────────────────────
def test_the_owner_circle_is_the_local_scope_and_the_fixed_agent_hub_tenants(root):
    assert agent_trust.OWNER_TENANTS == frozenset(reports.FIXED_CLOUD_CONNECTIONS)
    local, hermes = conn("claude-code", kind="local"), conn("hermes")
    grok, dot, *others = (conn(c, tenant=c) for c in reports.FIXED_CLOUD_CONNECTIONS)
    outsider, outsider2 = conn("x-bot", tenant="team-x"), conn("x-bot-2", tenant="team-x")
    circle = (local, hermes, grok, dot, *others)
    for a in circle:
        for b in circle:
            if a["id"] != b["id"]:
                assert agent_trust.same_owner(a, b) and agent_trust.trusted_pair(a, b, "messages"), (a["id"], b["id"])
                assert agent_trust.messages_open(a, b)
    # 인수인계는 같은 구역만이다 - 꾸러미 · Task · 기억이 구역마다 갈려 있다
    assert agent_trust.trusted_pair(local, hermes, "handoffs", partition_only=True)
    assert not agent_trust.trusted_pair(grok, dot, "handoffs", partition_only=True)
    assert not agent_trust.trusted_pair(hermes, grok, "handoffs", partition_only=True)
    assert agent_trust.crosses_partition(grok, dot) and not agent_trust.crosses_partition(local, hermes)
    # 테두리 밖의 구역은 어느 쪽으로도 이어지지 않는다 - 같은 구역끼리만이다
    for a in circle:
        assert not agent_trust.same_owner(a, outsider) and not agent_trust.same_owner(outsider, a)
        assert not agent_trust.messages_open(a, outsider) and not agent_trust.messages_open(outsider, a)
    assert agent_trust.messages_open(outsider, outsider2)


def test_trust_needs_a_live_member_with_the_capability_and_the_policy(root):
    a, b = conn("a"), conn("b")
    assert agent_trust.messages_open(a, b)
    assert not agent_trust.messages_open(a, a)                                         # 자기 자신은 상대가 아니다
    assert not agent_trust.messages_open(a, conn("c", revoked=True))
    assert not agent_trust.messages_open(a, conn("d", can={"handoffs": True}))         # messages 를 켜지 않았다
    assert not agent_trust.messages_open(a, {**b, "tenant": "Bad Tenant!"})            # 꼴이 틀린 구역
    assert not agent_trust.messages_open(a, {**b, "id": "../escape"})
    agent_trust.set_policy({"open_messages": False}, session=False)
    assert not agent_trust.messages_open(a, b) and agent_trust.trusted_pair(a, b, "messages")


def test_every_reason_a_handoff_waits_has_a_note_for_the_sender():
    """적용하지 않은 까닭 낱말마다 보낸 쪽이 읽을 안내가 하나씩 있다 - 까닭을 더하면 안내도 같이 더한다(`for_owner` 처럼)."""
    reasons = {agent_trust.MANUAL, agent_trust.FOR_OWNER, agent_trust.UNTRUSTED, agent_trust.NOT_HOLDER,
               agent_trust.TASK_RUNNING, agent_trust.STALE_REVISION, agent_trust.NOT_APPLIED}
    assert set(handoff_packs.AUTO_WAIT_NOTES) == reasons
    assert all(note.startswith("Saved as a proposal") and len(note) <= 200 for note in handoff_packs.AUTO_WAIT_NOTES.values())
