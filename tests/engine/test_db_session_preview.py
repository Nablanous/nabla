"""대화 목록의 미리보기 — 기록 행의 둘째 줄이다. 저장하지 않고 읽을 때 만든다: 옛 대화도 같고 `runs/` 를 다시 쓰지 않는다(불변식 5).

파일 모드는 문서에서, DB 모드는 표가 꺼낸 꼬리 글에서 만들고 둘의 값이 같아야 한다 — 어느 쪽이든 트랜스크립트 전문은 목록으로 나가지 않는다.
"""
from __future__ import annotations

import json
import os

import pytest

from backend import db, sessions, storage

from _db_index import clear_postgres_index
from _optional import needs_index_workspace


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    return tmp_path


@pytest.fixture(params=["sqlite", "postgres"])
def index_db(request, tmp_path, monkeypatch):
    """두 방언 모두 — Postgres 는 `NABLA_TEST_DATABASE_URL`(`*_test` DB)이 있을 때만 돈다."""
    url = f"sqlite:///{(tmp_path / 'index.db').as_posix()}" if request.param == "sqlite" else os.environ.get("NABLA_TEST_DATABASE_URL")
    if not url:
        pytest.skip("NABLA_TEST_DATABASE_URL not set")
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    try:
        if request.param == "sqlite":
            db.create_all()
        else:
            clear_postgres_index()
            db.upgrade()
        yield request.param
    finally:
        db.reset()


def _save(sid: str, messages: list, history: list | None = None) -> dict:
    return sessions.save_doc({"id": sid, "history": history or [], "messages": messages, "mode": "agent", "agent": "del"})


def _chat(*texts: str) -> list:
    return [{"role": "user" if i % 2 == 0 else "assistant", "text": text} for i, text in enumerate(texts)]


def test_the_preview_is_the_last_message_whoever_said_it(root):
    assert sessions.summary(_save("answered", _chat("question", "the answer")))["preview"] == "the answer"
    assert sessions.summary(_save("waiting", _chat("question", "answer", "next question")))["preview"] == "next question"


def test_the_preview_skips_blank_messages_and_trims(root):
    assert sessions.summary(_save("blank", _chat("question", "  the answer \n", "   ", "\n")))["preview"] == "the answer"


def test_a_long_message_stops_at_the_cap(root):
    long = "가" * (sessions.PREVIEW_CHARS * 3)
    preview = sessions.summary(_save("long", _chat("question", long)))["preview"]
    assert preview == "가" * sessions.PREVIEW_CHARS


def test_an_old_chat_without_a_transcript_reads_its_last_pair(root):
    pairs = [["first question", "first answer"], ["last question", "last answer"]]
    assert sessions.summary(_save("old", [], pairs))["preview"] == "last answer"
    assert sessions.summary(_save("unanswered", [], [["only question", ""]]))["preview"] == "only question"


def test_a_summary_without_text_says_nothing():
    assert sessions.summary({"id": "empty"})["preview"] == ""
    assert sessions.summary({"id": "odd", "messages": "not a list", "history": 5})["preview"] == ""
    assert sessions.summary({"id": "odd-row", "messages": [None, {"text": 3}], "history": [None]})["preview"] == ""


def test_listing_does_not_write_the_preview_into_the_chat_file(root):
    _save("kept", _chat("question", "the answer"))
    path = sessions.sessions_dir() / "kept.json"
    before = path.read_bytes()
    assert sessions.list_summaries()[0]["preview"] == "the answer"
    assert path.read_bytes() == before
    assert "preview" not in json.loads(before)


@needs_index_workspace
def test_db_mode_makes_the_same_preview_without_the_transcript(root, index_db):
    filler = _chat(*[f"old message {i}" for i in range(20)])
    cases = {
        "answered": (_chat("question", "the answer"), None),
        "blank-tail": (_chat("question", "the answer", "  ", " "), None),
        "only-blank": (_chat(" ", " "), [["paired question", "paired answer"]]),
        "pair-only": ([], [["paired question", "paired answer"]]),
        "unanswered": ([], [["paired question", ""]]),
        "long": (_chat("question", "가" * (sessions.PREVIEW_CHARS * 3)), None),
        "deep": (filler + _chat("question", "the last answer"), None),
        "indented": (_chat("question", " \n" * sessions.PREVIEW_CHARS + "the indented answer"), None),
    }
    for sid, (messages, history) in cases.items():
        _save(sid, messages, history)
    listed = {row["id"]: row for row in db.list_session_summaries()}
    assert set(listed) == set(cases)
    for sid in cases:
        assert "messages" not in listed[sid] and "history" not in listed[sid]
        assert sessions.summary(listed[sid]) == sessions.summary(sessions.load_doc(sid)), sid
    assert listed["deep"]["preview"] == "the last answer"
    assert listed["indented"]["preview"] == "the indented answer"
    assert listed["pair-only"]["preview"] == "paired answer"
    assert listed["unanswered"]["preview"] == "paired question"
