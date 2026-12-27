"""봇 대화(D587)의 문서 칸 - `sessions` 의 정리 · 통째 저장 거절 · 목록 표지 · 기억 판정과 `chat_operate` 의 순수 판정(상태 · 대화 id · 앞 대화 싣기).

서버 앱 · 모델 · 구동기는 쓰지 않는다. 라우트와 차례는 `tests/surface/test_chat_operate_api.py` 가 잰다.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import chat_operate, chat_replay, session_state, sessions

OPERATOR = {"kind": "connection", "id": "grok-bot", "service": "grok-bot", "name": "Grok Bot", "since": "2026-11-06T09:00:00"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def operated(sid: str = "mcp-" + "a" * 20, **extra) -> dict:
    return {"id": sid, "operator": dict(OPERATOR), "created_at": "2026-11-06T09:00:00Z", "start_request": "c-1", "title": "Summarise",
            "mode": "agent", "agent": "codex", "permission": "plan", "workspace_ref": "work",
            "messages": [], "history": [],
            "queue": [{"id": "q_" + "1" * 16, "author": "conn:grok-bot", "text": "Summarise", "at": "2026-11-06T09:00:00Z",
                       # 만료는 늘 앞날이다 - 고정 시각(2026-11-07T09:00:00Z)은 그 시각이 지나면 `_tidy` 가 기다리던 지시를 걷어 시험이 달력에 따라 빨개졌다
                       "request_id": "c-1", "approval": "pending",
                       "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}],
            "running": None, "grant": None, "closed": None, **extra}


def write_raw(root, doc: dict) -> None:
    folder = root / "runs" / "chat" / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{doc['id']}.json").write_text(json.dumps(doc), encoding="utf-8")


def test_a_bot_chat_keeps_its_operator_queue_and_authors_through_sanitizing():
    doc = sessions.sanitize_doc(operated(messages=[{"role": "user", "text": "Hi", "author": "conn:grok-bot", "request_id": "c-0", "id": "q_x"},
                                                   {"role": "assistant", "text": "No", "status": "rejected", "reply_to": "q_x"}]))
    assert sessions.is_operated(doc) and doc["operator"] == OPERATOR
    assert doc["queue"][0]["approval"] == "pending" and doc["queue"][0]["request_id"] == "c-1"
    assert doc["messages"][0]["author"] == "conn:grok-bot" and doc["messages"][0]["request_id"] == "c-0"
    assert doc["messages"][1]["status"] == "rejected" and doc["workspace_ref"] == "work"


def test_a_malformed_operator_is_not_a_bot_chat_and_bad_authors_are_dropped():
    assert not sessions.is_operated(sessions.sanitize_doc({**operated(), "operator": "grok-bot"}))
    assert not sessions.is_operated(sessions.sanitize_doc({**operated(), "operator": {"kind": "person", "id": "x"}}))
    doc = sessions.sanitize_doc(operated(messages=[{"role": "user", "text": "a", "author": "conn:Not Valid"},
                                                   {"role": "user", "text": "b", "author": "someone"}]))
    assert [m.get("author") for m in doc["messages"]] == [None, None]
    # 승인 상태를 모르는 큐 줄은 기다리는 것이다(닫는 쪽)
    raw = operated()
    raw["queue"][0].pop("approval")
    assert sessions.sanitize_doc(raw)["queue"][0]["approval"] == "pending"


def test_a_shared_session_wins_over_an_operator_field():
    doc = sessions.sanitize_doc({**operated(), "visibility": sessions.SHARED, "owner": "usr_" + "0" * 32, "project_key": "k"})
    assert sessions.is_shared(doc) and not sessions.is_operated(doc) and "operator" not in doc


def test_a_whole_document_save_cannot_create_or_overwrite_a_bot_chat(root):
    with pytest.raises(sessions.SessionOperated):
        sessions.save_doc(operated())
    write_raw(root, operated())
    with pytest.raises(sessions.SessionOperated):
        sessions.save_doc({"id": operated()["id"], "messages": [{"role": "user", "text": "forged"}]})
    # 손으로 고쳐 꼴이 어긋난 `operator` 칸이 든 파일도 봇 대화로 본다(닫는 쪽)
    write_raw(root, {**operated(sid="mcp-" + "b" * 20), "operator": "garbled"})
    with pytest.raises(sessions.SessionOperated):
        sessions.save_doc({"id": "mcp-" + "b" * 20, "messages": [{"role": "user", "text": "forged"}]})


def test_the_list_marks_bot_chats_and_leaves_people_chats_byte_for_byte_alone(root):
    write_raw(root, operated())
    sessions.save_doc({"id": "20261106-090000-abcd", "messages": [{"role": "user", "text": "mine"}, {"role": "assistant", "text": "ok"}]})
    rows = {row["id"]: row for row in sessions.list_summaries()}
    assert rows[operated()["id"]]["operator"] == OPERATOR
    assert "operator" not in rows["20261106-090000-abcd"]


def test_answers_of_a_bot_chat_count_as_read_by_someone_else_so_owner_memory_and_apps_stay_out(root):
    write_raw(root, operated())
    sessions.save_doc({"id": "20261106-090000-abcd", "messages": [{"role": "user", "text": "mine"}, {"role": "assistant", "text": "ok"}]})
    assert sessions.shared_or_unreadable(operated()["id"]) is True
    assert sessions.shared_or_unreadable("20261106-090000-abcd") is False


def test_session_state_calls_a_waiting_instruction_waiting_for_approval(root):
    write_raw(root, operated())
    row = session_state.snapshot(None, root=root)["sessions"][f"chat:{operated()['id']}"]
    assert row["state"] == "Waiting" and row["evidence"] == "approval" and row["reason"] == "start_approval"
    approved = operated()
    approved["queue"][0]["approval"] = "approved"
    write_raw(root, approved)
    session_state._doc_cache.clear()
    assert session_state.snapshot(None, root=root)["sessions"][f"chat:{operated()['id']}"]["state"] != "Waiting"


def test_status_follows_the_head_of_the_queue_and_a_live_grant():
    doc = sessions.sanitize_doc(operated())
    assert chat_operate.status_of(doc) == "pending_approval"
    now = datetime.now(timezone.utc)
    doc["grant"] = {"scope": "chat", "at": chat_operate._iso(now), "until": chat_operate._iso(now + timedelta(hours=1))}
    assert chat_operate.status_of(doc) == "queued"
    doc["grant"]["until"] = chat_operate._iso(now - timedelta(seconds=1))
    assert chat_operate.status_of(doc) == "pending_approval"
    doc["queue"] = []
    assert chat_operate.status_of(doc) == "idle"
    doc["running"] = {"id": "q_1"}
    assert chat_operate.status_of(doc) == "running"
    doc["closed"] = {"at": "x", "by": "owner", "reason": ""}
    assert chat_operate.status_of(doc) == "closed"


def test_ids_come_from_the_connection_and_request_id_and_are_valid_session_ids():
    one = chat_operate.session_id_for("grok-bot", "c-1")
    assert one == chat_operate.session_id_for("grok-bot", "c-1") and one != chat_operate.session_id_for("dot", "c-1")
    assert sessions.valid_sid(one) and one.startswith("mcp-")
    item = chat_operate.request_item_id(one, "c-2")
    assert item.startswith("q_") and item != chat_operate.request_item_id(one, "c-3")


def test_the_replayed_prompt_carries_earlier_answered_turns_without_names():
    doc = {"messages": [{"role": "user", "id": "q_1", "text": "First", "author": "conn:grok-bot"},
                        {"role": "assistant", "reply_to": "q_1", "text": "Answer one"},
                        {"role": "user", "id": "q_2", "text": "Second"},
                        {"role": "assistant", "reply_to": "q_2", "text": "Declined", "status": "rejected"}]}
    query = chat_operate.replay_query(doc, "Third")
    assert query.startswith(chat_replay.HEADER) and query.endswith(chat_replay.QUESTION + "Third")
    assert "사용자: First" in query and "Agent: Answer one" in query and "Second" not in query and "grok-bot" not in query
    assert chat_operate.replay_query({"messages": []}, "Only") == "Only"


# ── 사람의 개입(D595) ─────────────────────────────────────────────────────────
def test_the_owner_is_a_valid_author_and_control_keeps_only_its_known_shape():
    owner_line = {"id": "q_" + "2" * 16, "author": "owner", "text": "Wait, use plan B", "at": "2026-11-06T09:05:00Z",
                  "request_id": "u-1", "approval": "approved", "approved_at": "2026-11-06T09:05:00Z"}
    doc = sessions.sanitize_doc(operated(queue=[owner_line], control={"by": "owner", "at": "2026-11-06T09:04:00Z", "junk": 1},
                                         messages=[{"role": "user", "text": "Use plan B", "author": "owner", "id": "q_x"}]))
    assert doc["queue"][0]["author"] == "owner" and doc["queue"][0]["approval"] == "approved" and doc["queue"][0]["request_id"] == "u-1"
    assert doc["messages"][0]["author"] == "owner"
    assert doc["control"] == {"by": "owner", "at": "2026-11-06T09:04:00Z"}               # 모르는 칸은 버린다
    # 모르는 주체의 control 은 없는 것이다 - 봇이 스스로 control 을 적을 길이 없다
    assert sessions.sanitize_doc(operated(control={"by": "connection", "at": "x"}))["control"] is None
    assert sessions.sanitize_doc(operated())["control"] is None
    # 사람 id 꼴 `usr_…` 는 공유 세션의 것이고 `owner` 와 닮은 글은 받지 않는다
    stray = sessions.sanitize_doc(operated(messages=[{"role": "user", "text": "a", "author": "Owner"}, {"role": "user", "text": "b", "author": "owner "}]))
    assert [m.get("author") for m in stray["messages"]] == [None, None]


def test_the_bot_view_names_the_owner_and_says_who_drives_without_leaking_a_profile():
    owner_line = {"id": "q_" + "2" * 16, "author": "owner", "text": "Hold on", "at": "2026-11-06T09:05:00Z", "request_id": "u-1", "approval": "approved"}
    mixed = operated(queue=[owner_line, operated()["queue"][0]],
                     messages=[{"role": "user", "id": "q_a", "author": "owner", "text": "First, from the owner", "timestamp": "2026-11-06T09:00:00Z"},
                               {"role": "user", "id": "q_b", "author": "conn:grok-bot", "text": "From me", "request_id": "c-0", "timestamp": "2026-11-06T09:01:00Z"},
                               {"role": "user", "id": "q_c", "author": "conn:other-bot", "text": "From a stranger", "timestamp": "2026-11-06T09:02:00Z"}])
    doc = sessions.sanitize_doc(mixed)
    view = chat_operate.bot_view(doc, "grok-bot", after=0)
    assert [m["from"] for m in view["messages"]] == ["owner", "you", "other"]
    assert view["control"] == "bot" and view["owner_turn"] is True
    assert [w["request_id"] for w in view["waiting"]] == ["c-1"]                          # 봇은 자기 줄만 본다 - 사람의 줄은 알림(`owner_turn`)뿐이다
    assert "owner" not in json.dumps(view["waiting"]) and "name" not in view["messages"][0]
    assert chat_operate.status_of(doc) == "queued"                                         # 머리가 사람의 줄이면 승인 없이 곧 돈다
    taken = sessions.sanitize_doc(operated(control={"by": "owner", "at": "2026-11-06T09:04:00Z"}))
    assert chat_operate.bot_view(taken, "grok-bot")["control"] == "owner" and chat_operate.owner_view(taken)["control"]["by"] == "owner"
    assert chat_operate.bot_view(sessions.sanitize_doc(operated()), "grok-bot")["owner_turn"] is False
    assert chat_operate.owner_view(sessions.sanitize_doc(operated()))["control"] is None


def test_an_owner_instruction_stands_in_front_of_the_bots_and_nothing_else_moves(root):
    sid = operated()["id"]
    write_raw(root, operated(queue=[operated()["queue"][0], {**operated()["queue"][0], "id": "q_" + "3" * 16, "request_id": "c-2"}]))
    doc, created, run = chat_operate.owner_send(sid, {"request_id": "u-1", "message": "Stop, change course"})
    assert created is True and run is None
    assert [(q["author"], q["request_id"]) for q in doc["queue"]] == [("owner", "u-1"), ("conn:grok-bot", "c-1"), ("conn:grok-bot", "c-2")]
    assert doc["queue"][0]["approval"] == "approved" and [q["approval"] for q in doc["queue"][1:]] == ["pending", "pending"]
    second, created2, _ = chat_operate.owner_send(sid, {"request_id": "u-2", "message": "And one more"})
    assert created2 is True and [q["request_id"] for q in second["queue"]] == ["u-1", "u-2", "c-1", "c-2"]       # 사람끼리는 도착순
    again, created3, _ = chat_operate.owner_send(sid, {"request_id": "u-1", "message": "Stop, change course"})
    assert created3 is False and [q["request_id"] for q in again["queue"]] == ["u-1", "u-2", "c-1", "c-2"]
    for body, why in (({"request_id": "u-1", "message": "Different words"}, "reused"), ({"request_id": "u-3", "message": "  "}, "empty"),
                      ({"request_id": "u-4", "message": "x", "interrupt": "yes"}, "interrupt type"), ({"request_id": "u-5", "message": "x", "extra": 1}, "extra field"),
                      ({"message": "x"}, "missing request_id")):
        with pytest.raises(Exception) as caught:
            chat_operate.owner_send(sid, body)
        assert getattr(caught.value, "status", None) in (400, 409), why
    assert chat_operate.status_of(sessions.sanitize_doc(again)) == "queued"


def test_the_owner_hits_the_same_queue_limit_as_the_bot_and_a_closed_chat_takes_no_owner_line(root):
    sid = operated()["id"]
    full = [{"id": "q_" + format(n, "016x"), "author": "owner", "text": f"line {n}", "at": "2026-11-06T09:00:00Z", "request_id": f"u-{n}", "approval": "approved"}
            for n in range(sessions.QUEUE_MAX)]
    write_raw(root, operated(queue=full))
    with pytest.raises(chat_operate.tasks.Conflict) as caught:
        chat_operate.owner_send(sid, {"request_id": "u-extra", "message": "One too many"})
    assert str(caught.value) == chat_operate.QUEUE_FULL
    closed_id = "mcp-" + "b" * 20
    write_raw(root, operated(sid=closed_id, queue=[], closed={"at": "2026-11-06T09:30:00Z", "by": "owner", "reason": ""}))
    with pytest.raises(chat_operate.tasks.Conflict) as shut:
        chat_operate.owner_send(closed_id, {"request_id": "u-1", "message": "Anyone there?"})
    assert str(shut.value) == chat_operate.CLOSED
