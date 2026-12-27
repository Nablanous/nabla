"""대화 전문의 한 쪽(`backend/chat_transcript.py`) — 기억 다리의 도구 `chat_thread`(D555)가 읽는 글.

도구와 라우트의 열쇠 경계(묶인 대화만 · 사람의 토큰은 닫힘)는 `tests/memory/test_db_memory_mcp.py` 가 잰다. 여기서는 글의 꼴을 잰다 — 답한 쪽의 이름,
옛 대화에 남은 중계 글(D556)의 표지, 메시지가 없는 옛 대화의 질문 · 답 쌍, 긴 메시지의 조각과 쪽 넘김, 없는 대화.
"""
from __future__ import annotations

import pytest

from backend import chat_transcript, sessions, storage


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    return tmp_path


def test_rows_name_who_answered_and_mark_relayed_text_as_not_the_persons(root):
    sessions.save_doc({"id": "c1", "agent": "codex", "messages": [
        {"role": "user", "text": "Review the parser", "id": "m_1"},
        {"role": "assistant", "text": "Done", "speaker": "nabla-unknown-agent", "reply_to": "m_1"},
        {"role": "user", "text": "Del says: check the tests", "speaker": "agent:del", "id": "m_2"},
        {"role": "assistant", "text": "Checked", "speaker": "del", "reply_to": "m_2"}]})
    got = chat_transcript.page("c1")
    assert [m["n"] for m in got["messages"]] == [1, 2, 3, 4] and got["total"] == 4 and "next_offset" not in got
    assert [m["who"] for m in got["messages"]] == [chat_transcript.USER, "nabla-unknown-agent", chat_transcript.RELAYED.format(sender="Del"), "Del"]
    assert [bool(m.get("relayed")) for m in got["messages"]] == [False, False, True, False]
    assert [m["n"] for m in chat_transcript.page("c1", query="CHECK")["messages"]] == [3, 4]


def test_an_old_chat_without_messages_reads_its_question_answer_pairs(root):
    sessions.save_doc({"id": "c2", "agent": "fixture-agent", "history": [["q1", "a1"], ["q2", "a2"]]})
    got = chat_transcript.page("c2")
    assert [(m["who"], m["text"]) for m in got["messages"]] == [(chat_transcript.USER, "q1"), ("fixture-agent", "a1"), (chat_transcript.USER, "q2"), ("fixture-agent", "a2")]


def test_long_messages_come_in_parts_and_pages_continue_by_offset(root):
    long = "x" * (chat_transcript.PAGE_CHARS + 5)
    sessions.save_doc({"id": "c3", "agent": "codex", "messages": [{"role": "user", "text": long}, {"role": "assistant", "text": "short", "speaker": "codex"}]})
    first = chat_transcript.page("c3")
    assert first["total"] == 3 and [m.get("part") for m in first["messages"]] == [1] and first["next_offset"] == 1
    second = chat_transcript.page("c3", offset=first["next_offset"])
    assert [(m.get("part"), m["text"]) for m in second["messages"]] == [(2, "xxxxx"), (None, "short")] and "next_offset" not in second


def test_a_missing_or_malformed_chat_has_no_transcript(root):
    assert chat_transcript.page("no-such-chat") is None
    assert chat_transcript.page("a:b") is None


def test_in_progress_running_turn_is_included_without_exposing_queue(root):
    """봇 대화 · 공유 세션의 진행 중인 턴(`running`)은 `messages` 정산 전에도 `chat_thread` 에 보이고, 미승인일 수 있는 `queue` 는 숨긴다."""
    op = {"kind": "connection", "id": "bot-1", "name": "Bot", "service": "claude"}
    sessions.update_doc("bot-1", lambda _: {
        "id": "bot-1",
        "agent": "claude",
        "operator": op,
        "messages": [],
        "running": {"id": "q_turn1", "author": "conn:bot-1", "text": "First prompt in progress", "at": "2026-12-17T00:00:00Z"},
        "queue": [{"id": "q_queued", "author": "conn:bot-1", "text": "Unapproved queued prompt", "approval": "pending"}],
    })
    first = chat_transcript.page("bot-1")
    assert first["chat_id"] == "bot-1" and first["total"] == 1
    assert first["messages"] == [{
        "n": 1, "who": chat_transcript.USER, "text": "First prompt in progress",
        "in_progress": True, "timestamp": "2026-12-17T00:00:00Z",
    }]
    # 정산된 메시지 뒤에 진행 중인 턴이 있으면 끝에 붙이고, 같은 id 가 이미 정산됐으면 중복하지 않는다
    sessions.update_doc("bot-2", lambda _: {
        "id": "bot-2",
        "agent": "claude",
        "operator": op,
        "messages": [
            {"role": "user", "id": "q_1", "text": "Turn 1"},
            {"role": "assistant", "reply_to": "q_1", "speaker": "claude", "text": "Answer 1"},
        ],
        "running": {"id": "q_2", "author": "conn:bot-1", "text": "Turn 2 running", "at": "2026-12-17T00:01:00Z"},
    })
    second = chat_transcript.page("bot-2")
    assert second["total"] == 3
    assert [m["text"] for m in second["messages"]] == ["Turn 1", "Answer 1", "Turn 2 running"]
    assert second["messages"][2].get("in_progress") is True
    # 이미 정산된 id 와 같으면 중복되지 않는다
    sessions.update_doc("bot-3", lambda _: {
        "id": "bot-3",
        "agent": "claude",
        "operator": op,
        "messages": [{"role": "user", "id": "q_1", "text": "Turn 1"}],
        "running": {"id": "q_1", "author": "conn:bot-1", "text": "Turn 1", "at": "2026-12-17T00:00:00Z"},
    })
    assert chat_transcript.page("bot-3")["total"] == 1
