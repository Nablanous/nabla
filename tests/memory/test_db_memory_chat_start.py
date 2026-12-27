"""새 대화가 처음에 듣는 말과 에이전트가 고르는 목록(D794) - `chat_engine_start.begin` 과 `chat_engine.memory_lookup` 을 실제 저장소 위에서 부른다.

재는 것은 넷이다. 기억의 글은 저절로 나가지 않는다. 그 대화의 에이전트가 찾을 수 있는 만큼만 있다고 말한다. 찾으면 한 줄씩 보이고 고른 것만 전체가 나온다. 기억이 고장 나도 대화는 시작한다. 회사 프로젝트의
대화는 `test_db_memory_chat_company.py` 가 잰다.
"""
from __future__ import annotations

import re

import pytest
import sqlalchemy as sa

from backend import chat_engine, chat_engine_start, db, engine_threads, projects
from backend.memory import database as memory_database
from backend.memory import notes
from backend.memory.models import Caller, WriteRequest, normalize_agent_ref
from backend.memory.store import default_store

PROJECT_KEY = "git:example/repo"
OTHER_KEY = "git:example/other"
PROJECT = "project:" + projects.project_id(PROJECT_KEY)
ALICE = "usr_" + "a" * 32
WS = "ws_" + "1" * 32
ENGINE = {"id": chat_engine.CONNECTION_ID, "kind": "local"}


def _run(run: str, *contexts: str, owner: str | None = None) -> Caller:
    return Caller(kind="agent", owner_id=owner, agent_id="claude", task_ids=frozenset({f"run:{run}", *contexts}),
                  session_id=f"run:{run}/n1", run_id=run)


@pytest.fixture
def threads(memdb, monkeypatch, tmp_path):
    """`t-repo` · `t-new` 는 등록 프로젝트의 폴더, `t-other` 는 다른 프로젝트, `t-loose` 는 프로젝트가 아닌 폴더다."""
    folders = {"t-repo": "repo", "t-new": "repo", "t-other": "other", "t-loose": "loose"}
    keys = {str(tmp_path / "repo"): PROJECT_KEY, str(tmp_path / "other"): OTHER_KEY}
    monkeypatch.setattr(projects, "key_for_path", lambda path: keys.get(str(path)))
    monkeypatch.setattr(engine_threads, "read_record", lambda thread: {
        "workspace": {"path": str(tmp_path / folders[thread])}, "caller": {"kind": "tui", "key": thread}} if thread in folders else None)
    monkeypatch.setattr(engine_threads, "configured", lambda: False)


def _save(thread: str, body: str, kind: str | None = None, agent: str = "basic:claudeAgent") -> dict:
    doc = {"threadId": thread, "agentId": agent, "body": body, **({"kind": kind} if kind else {})}
    return chat_engine.memory_write(ENGINE, doc)["entry"]


def _begin(thread: str, query: str = "", agent: str = "basic:claudeAgent", **more) -> dict:
    return chat_engine_start.begin(ENGINE, {"threadId": thread, "agentId": agent, "query": query, **more})


def _told(thread: str, query: str = "", agent: str = "basic:claudeAgent") -> str:
    return _begin(thread, query, agent)["text"]


def _words(text: str) -> list[str]:
    said = re.search(r"appear in them: (.+?)\. Search for these", text)
    return said[1].split(", ") if said else []


def _listed(thread: str, query: str = "", agent: str = "basic:claudeAgent") -> list[dict]:
    return chat_engine.memory_lookup(ENGINE, {"threadId": thread, "agentId": agent, "query": query, "limit": 20})["entries"]


# ── 글은 저절로 나가지 않는다 ──────────────────────────────────────────────
def test_a_new_chat_hears_what_there_is_and_none_of_its_text(threads):
    _save("t-repo", "The build uses pnpm, never npm.")
    _save("t-loose", "Prefers answers in Korean.", "personal")
    _save("t-other", "The other project ships on Fridays.")

    told = _told("t-new", "Why does the build fail on Fridays?", agent="basic:codex")
    assert told.startswith("## Memory\n") and "1 about this project, 1 about the user" in told
    assert _words(told) == ["build"]                                        # `fridays` 는 다른 프로젝트의 기억에만 있다
    for unsaid in ("pnpm", "npm", "Korean", "ships"):
        assert unsaid not in told
    assert "nabla_memory_search" in told and "nabla_memory_read" in told


@pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)                 # PostgreSQL 은 한국어를 낱말 그대로만 맞춘다
def test_a_korean_message_is_matched_whatever_the_word_endings(threads):
    _save("t-loose", "배포는 화요일 오전에 한다.", "personal")
    told = _told("t-new", "이번 주에는 언제 배포하지? 확인해줘")
    assert _words(told) == ["배포"] and "화요일" not in told and "오전" not in told


def test_words_that_help_nobody_choose_are_left_out(threads):
    """셋 가운데 하나 넘게 나오는 낱말과, 일을 시킬 때 늘 쓰는 낱말은 무엇을 찾을지 알려 주지 않는다."""
    for n in range(12):
        _save("t-loose", f"The garden needs a fix on day {n}.", "personal")
    _save("t-loose", "Invoices go through the billing service.", "personal")
    told = _told("t-new", "Please fix 3 invoices for the garden")
    assert _words(told) == ["invoices"] and "13 about the user" in told
    assert _words(_told("t-new", "Please fix it")) == []


def test_the_rarest_words_come_first_and_only_a_few(threads):
    words = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet"]
    for n, word in enumerate(words):
        for copy in range(1 + (word == "alpha")):
            _save("t-loose", f"Note {n}-{copy}: {word} matters here.", "personal")
    said = _words(_told("t-new", " ".join(words)))
    assert said == words[1:9]                                                # 두 기억에 든 `alpha` 는 뒤로 가고, 여덟 개까지다


def test_operators_in_a_message_are_words_not_search_syntax(threads):
    _save("t-loose", "Releases need a changelog entry.", "personal")
    assert _words(_told("t-new", '- "releases" or -changelog')) == ["releases", "changelog"]


# ── 찾을 수 있는 만큼만 있다고 말한다 ────────────────────────────────────────
def test_a_chat_is_told_of_as_many_as_its_agent_can_find(threads):
    store = default_store()
    store.write(_run("r1", PROJECT), WriteRequest(scope="task", body="Project note of the owner.", task_id=PROJECT))
    store.write(_run("r2", PROJECT, owner=ALICE), WriteRequest(scope="task", body="Project note of Alice.", task_id=PROJECT))
    placed = store.write(_run("r3", PROJECT), WriteRequest(scope="task", body="Company rollout plan.", task_id=PROJECT))
    with memory_database.engine().begin() as c:
        c.execute(sa.update(db.memory_entries).where(db.memory_entries.c.id == placed["id"]).values(workspace_id=WS))
    reviewer = Caller(kind="agent", agent_id="reviewer", owner_agent_id=normalize_agent_ref("reviewer", kind="roster"), session_id="run:r4/n1",
                      run_id="r4", task_ids=frozenset({"run:r4"}))
    store.write(reviewer, WriteRequest(scope="agent", body="Private habit of the reviewer."))
    _save("t-repo", "Scratch note of another chat.", "task")

    counts = {}
    for thread, agent in (("t-new", "basic:claudeAgent"), ("t-repo", "basic:codex"), ("t-other", "basic:claudeAgent"), ("t-loose", "basic:codex")):
        told = _told(thread, "Alice rollout habit reviewer scratch", agent)
        counts[thread] = sum(int(n) for n in re.findall(r"(\d+) (?:about|of|that)", told))
        assert counts[thread] == len(_listed(thread, agent=agent)), (thread, told)
        assert not {"alice", "rollout", "habit", "reviewer"} & set(_words(told)), (thread, told)
    assert counts == {"t-new": 1, "t-repo": 2, "t-other": 0, "t-loose": 0}
    assert _words(_told("t-repo", "Alice rollout habit reviewer scratch")) == ["scratch"]


def test_nothing_is_said_when_nothing_is_remembered(threads):
    assert _begin("t-new", "hello") == {"text": ""}


# ── 앞 대화를 이어도 되는가 ────────────────────────────────────────────────
def test_a_chat_that_opened_notes_or_a_locked_memory_is_not_continued(threads, monkeypatch):
    opened = {"t-notes"}
    monkeypatch.setattr(notes, "opened", lambda thread: thread in opened)
    monkeypatch.setattr(type(default_store()), "opened_locked", lambda self, sessions: "engine:t-locked" in set(sessions))
    assert [_begin("t-new", previousThreadId=thread)["previousChat"] for thread in ("t-repo", "t-notes", "t-locked")] == ["open", "closed", "closed"]
    assert "previousChat" not in _begin("t-new")

    def broken(self, sessions):
        raise RuntimeError("postgresql://owner:secret@db/nabla")

    monkeypatch.setattr(type(default_store()), "opened_locked", broken)
    assert _begin("t-new", previousThreadId="t-repo")["previousChat"] == "closed"             # 모르면 잇지 않는다


# ── 고르는 목록 ─────────────────────────────────────────────────────────────
def test_a_search_lists_memories_and_reading_one_opens_it(threads):
    long = ("Deploy notes\n\nDeploys go out on Tuesday mornings. " + "The dashboard shows each step as it happens. " * 8
            + "When the health check fails twice, run nabla release undo.")
    entry = _save("t-repo", long)
    _save("t-repo", "The health page is public.")

    by_title = {row["title"]: row["body"] for row in _listed("t-new", "health check failure")}
    assert by_title["The health page is public."] == "The health page is public."            # 짧은 기억은 그대로다
    shown = by_title["Deploy notes"]
    assert shown.startswith("When the health check fails twice, run nabla release undo.") and "dashboard" not in shown and "Tuesday" not in shown
    assert re.search(r"Read this entry for all \d+ characters\.$", shown)
    opened = chat_engine.memory_read(ENGINE, entry["id"], {"threadId": "t-new", "agentId": "basic:claudeAgent"})["entry"]
    assert "Tuesday" in opened["body"] and opened["body"].endswith("run nabla release undo.")


def test_a_search_never_shows_more_than_a_line_of_a_long_memory(threads):
    _save("t-loose", "zebra " + "word " * 700, "personal")                                    # 문장 부호가 없는 긴 글
    _save("t-loose", "First line without it.\n" + "filler " * 200 + "then a zebra crosses " + "filler " * 200, "personal")
    for query in ("zebra", ""):
        rows = _listed("t-new", query)
        assert len(rows) == 2 and all(len(row["title"]) <= 120 and len(row["body"]) <= 260 for row in rows)
    middle = next(row for row in _listed("t-new", "zebra") if row["title"].startswith("First"))
    assert "a zebra crosses" in middle["body"] and middle["body"].startswith("…")


# ── 고장 · 잘못된 요청 ──────────────────────────────────────────────────────
def test_a_chat_starts_even_when_memory_is_broken(threads, monkeypatch, caplog):
    from backend.memory import brief

    _save("t-loose", "Prefers answers in Korean.", "personal")

    def broken(*args, **kwargs):
        raise RuntimeError("postgresql://owner:secret@db/nabla")

    monkeypatch.setattr(brief, "shelf", broken)
    assert _begin("t-new", "나의 비밀 계획") == {"text": ""}
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text and "비밀" not in caplog.text


@pytest.mark.parametrize("bad", [None, [], {"threadId": "t-new", "query": 3}, {"query": "x"}, {"threadId": "../x"},
                                 {"threadId": "t-new", "previousThreadId": "../x"}, {"threadId": "t-new", "previousThreadId": 3}])
def test_a_malformed_request_is_refused(threads, bad):
    with pytest.raises(chat_engine.EngineError) as caught:
        chat_engine_start.begin(ENGINE, bad)
    assert caught.value.status == 400
