"""메시지 · 대화 읽기의 빠른 길(D741) — 줄인 읽기가 예전 답과 같은지를 앱 없이 잰다.

- `sessions.list_operated_docs` 는 `operator` 칸 이름의 바이트가 없는 대화 파일을 해석하지 않는다. 답은 `list_docs()` 를 그 칸으로 거른 것과 같아야 한다.
- `network_mail._readable_boxes` 는 모든 대화 문서 대신 메일 상자 파일 이름으로 후보를 고른다. 안 읽은 수(`counts`)와 답할 메일 찾기가 예전과 같아야 한다.
"""
from __future__ import annotations

import json
import shutil

import pytest

from _paths import REPO_ROOT
from backend import chat_operate, network_mail as nm, sessions, storage, tasks

AGENT = "deepseek-v4-flash"


@pytest.fixture
def root(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    shutil.copytree(REPO_ROOT / "registry", data / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(data))
    return data


def conn(cid):
    tasks.put_connection(cid, {"kind": "personal", "service": "grok-bot", "can": {"messages": True, "chat_operate": True},
                               "allow": {"agents": [AGENT], "max_permission": "plan"}})
    return tasks.get_connection(cid)


def bot_chat(sid, operator, *, since=None):
    owner = tasks.get_connection(operator)
    doc = {"id": sid, "title": f"Chat of {operator}", "mode": "agent", "agent": AGENT,
           "operator": {"kind": "connection", "id": operator, "service": "grok-bot", "name": operator,
                        "since": since or owner["created_at"]},
           "messages": [{"role": "user", "text": "start", "author": "conn:" + operator}], "queue": [], "running": None}
    sessions.update_doc(sid, lambda _: doc)


def old_owned(conn_doc):
    """예전 길 - 모든 대화 문서를 해석하고 거른다(바꾸기 전 `chat_operate.owned_docs` 의 몸)."""
    return [d for d in (sessions.sanitize_doc(r) for r in sessions.list_docs() if isinstance(r, dict) and r.get("operator") is not None)
            if chat_operate._owned(d, conn_doc)]


def test_the_operated_scan_returns_exactly_what_the_full_scan_filtered(root):
    conn("a")
    conn("b")
    bot_chat("20261212-090000-aa01", "a")
    bot_chat("20261212-090000-aa02", "b")
    sessions.save_doc({"id": "20261212-090000-hh01", "title": "Mine", "mode": "agent", "agent": AGENT,
                       "messages": [{"role": "user", "text": 'the word "operator" and operator: a'}]})
    folder = storage.runs_dir() / "chat" / "sessions"
    (folder / "20261212-090000-nu01.json").write_text(json.dumps({"id": "20261212-090000-nu01", "operator": None, "messages": []}),
                                                       encoding="utf-8")
    (folder / "20261212-090000-br01.json").write_text('{"id": "20261212-090000-br01", "operator": {', encoding="utf-8")
    (folder / "20261212-090000-bo01.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"id": "20261212-090000-bo01", "operator": {"id": "a"}}).encode())
    (folder / "20261212-090000-bad1.json").write_bytes(b'{"id": "x", "operator": "\xff"}')
    full = [d for d in sessions.list_docs() if d.get("operator") is not None]
    fast = sessions.list_operated_docs()
    assert [d["id"] for d in fast] == [d["id"] for d in full]
    assert {d["id"] for d in fast} == {"20261212-090000-aa01", "20261212-090000-aa02"}
    for cid in ("a", "b"):
        c = tasks.get_connection(cid)
        assert [d["id"] for d in chat_operate.owned_docs(c)] == [d["id"] for d in old_owned(c)]


def test_the_human_chats_are_not_parsed(root, monkeypatch):
    conn("a")
    bot_chat("20261212-090000-aa01", "a")
    for i in range(30):
        sessions.save_doc({"id": f"20261212-0900{i:02d}-hh{i:02d}", "title": "Mine", "mode": "agent", "agent": AGENT,
                           "messages": [{"role": "user", "text": "hello"}]})
    parsed = []
    real = json.loads
    monkeypatch.setattr(sessions.json, "loads", lambda raw, *a, **kw: (parsed.append(1), real(raw, *a, **kw))[1])
    assert [d["id"] for d in sessions.list_operated_docs()] == ["20261212-090000-aa01"]
    assert len(parsed) == 1


def test_readable_boxes_come_from_mail_box_names_and_match_the_old_counts(root):
    a, b = conn("a"), conn("b")
    tasks.put_connection("b", {**{k: v for k, v in b.items() if k in ("kind", "service", "can")}, "allow": {"agents": [AGENT], "message_peers": ["a"]}})
    bot_chat("20261212-090000-ma01", "a")                                             # 메일을 받을 대화
    bot_chat("20261212-090000-ma02", "a")                                             # 메일이 없는 대화 - 후보에 들 까닭이 없다
    bot_chat("20261212-090000-mb01", "b")
    bot_chat("20261212-090000-st01", "a", since="1999-01-01T00:00:00Z")               # 지웠다 다시 만든 연결의 옛 대화
    sender = tasks.get_connection("b")
    for i, to in enumerate(("chat:20261212-090000-ma01", "chat:20261212-090000-ma01", "pa:a", "chat:20261212-090000-mb01")):
        assert nm.send(sender, {"to": to, "message": f"note {i}", "request_id": f"r-{i}"})[0]["state"] == "queued", to
    nm._append(nm._box_path("chat", "20261212-090000-st01"), [{"t": "msg", "id": nm.new_id(), "from": "pa:b", "to": "chat:x", "body": "old",
                                                               "sent_at": nm._iso(nm._now())}])
    a = tasks.get_connection("a")
    assert nm._readable_boxes(a) == [("pa", "a"), ("chat", "20261212-090000-ma01")]
    # 예전 답(모든 대화 문서로 고른 상자)과 같은 수다
    old_boxes = [("pa", "a")] + [("chat", d["id"]) for d in old_owned(a)]
    old_chats = sum(1 for kind, ident in old_boxes[1:] for m in nm._fold(nm._read_rows(nm._box_path(kind, ident)))
                    if m.get("state") == "queued" and nm._tenant_ok(m, a))
    assert nm.counts(a) == {"unread": 1, "chats_waiting": old_chats} == {"unread": 1, "chats_waiting": 2}
    # 받은 메일에 답할 때 찾는 상자도 같다 - 대화로 받은 메일에도 답한다
    got = nm._fold(nm._read_rows(nm._box_path("chat", "20261212-090000-ma01")))[0]
    reply, _ = nm.send(a, {"to": "pa:b", "message": "On it", "request_id": "re-1", "reply_to": got["id"]})
    assert reply["state"] == "queued" and reply["thread_id"] == got["thread_id"]
    # 꼴이 틀린 상자 이름 · 다른 파일은 고르지 않는다
    (nm.mail_dir() / "to-chat-..%2Fescape.jsonl").write_text("", encoding="utf-8")
    (nm.mail_dir() / "notes.txt").write_text("", encoding="utf-8")
    assert nm._chat_box_ids() == ["20261212-090000-ma01", "20261212-090000-mb01", "20261212-090000-st01"]
