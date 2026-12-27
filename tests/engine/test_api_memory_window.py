"""API 에이전트의 세션 = 기억 파일(S13) — 파일이 자라고 창이 자르며, 레코드 토큰이 `api:` 이고 다른 run 이 이어받는다. 실 API 0."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from backend import storage
from backend.executor import api_memory
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.sessions import HeadlessSession

from _m2_helpers import node, run, team


class Capturing(MockAdapter):
    """API 어댑터처럼 `history` 를 받는 가짜 — 받은 것을 기록한다."""
    accepts_history = True
    seen: list[list[dict]] = []

    def __init__(self, entry):
        super().__init__(entry)
        self.supports_session = False

    async def call(self, prompt, node_spec, workspace_dir, *, resume_token=None, history=None, **kw):
        Capturing.seen.append(list(history or []))
        res = await super().call(prompt, node_spec, workspace_dir, **kw)
        return AdapterResult(text=f"answer to: {prompt[-20:]}", duration=res.duration, tokens=res.tokens)


@pytest.fixture
def runs_at(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    Capturing.seen = []
    return tmp_path


def test_a_corrupt_memory_file_is_set_aside_not_overwritten(runs_at):
    """깨진 파일 → `load` 는 [](기억 없음)이고, 다음 `append` 는 원본을 `.json.corrupt` 로 비켜 둔 뒤 새로 시작한다."""
    tok = api_memory.new_token()
    p = api_memory.path_for(tok)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json", encoding="utf-8")
    assert api_memory.load(tok) == []
    api_memory.append(tok, "q", "a")
    assert p.with_suffix(".json.corrupt").read_text(encoding="utf-8") == "{not json"
    assert api_memory.turn_count(tok) == 1 and api_memory.load(tok)[0]["content"] == "q"


def test_the_memory_file_grows_and_the_window_trims(runs_at):
    tok = api_memory.new_token()
    assert api_memory.is_token(tok) and api_memory.load(tok) == []
    for i in range(3):
        api_memory.append(tok, f"q{i}", f"a{i}")
    assert api_memory.turn_count(tok) == 3
    h = api_memory.load(tok, window=2)
    assert [m["content"] for m in h] == ["q1", "a1", "q2", "a2"]
    p = api_memory.path_for(tok)
    assert p.name == tok[len("api:"):] + ".json" and ":" not in p.name          # Windows 파일명 — 접두를 뗀다
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert doc["token"] == tok and len(doc["turns"]) == 3 and doc["turns"][0]["ts"].endswith("Z")
    with pytest.raises(ValueError):
        api_memory.path_for("../evil")
    assert api_memory.load("9a3f2c1e-claude-uuid") == []                       # CLI 토큰이 씨앗으로 오면 기억 없음


def test_a_stateless_node_leaves_no_file_and_no_token(runs_at):
    """명시적 `memory: stateless` 만 끈다 — 기본은 러너의 `_session_enabled` 대로 켜짐이다(아래 테스트)."""
    out, r = run(team([node("a", memory="stateless")], [], "a"), runs_at, factory=lambda e: Capturing(e))
    assert out["node_executions"][0]["session_token"] is None
    assert Capturing.seen == [[]] and not (runs_at / "runs" / "api-sessions").exists()


def test_a_node_with_no_memory_field_remembers_by_default(runs_at):
    """`memory`·`session_scope` 가 둘 다 없으면 러너는 세션을 켠다 — API 노드도 같은 규칙으로 토큰·기억 파일을 갖는다(화면 배지도 같은 규칙)."""
    out, r = run(team([node("a")], [], "a"), runs_at, factory=lambda e: Capturing(e))
    tok = out["node_executions"][0]["session_token"]
    assert api_memory.is_token(tok) and api_memory.turn_count(tok) == 1


def test_a_session_node_records_an_api_token_and_the_next_run_continues_it(runs_at):
    s = team([node("a", memory="session", memory_window=2)], [], "a")
    out, r = run(s, runs_at, factory=lambda e: Capturing(e))
    tok = out["node_executions"][0]["session_token"]
    assert api_memory.is_token(tok) and api_memory.turn_count(tok) == 1
    assert Capturing.seen[-1] == []                                        # 첫 턴 — 기억 없음
    # 둘째 run 이 토큰을 심으면(Chat 의 resume_token 배관) 첫 쌍이 history 로 간다
    out2, r2 = run(s, runs_at, factory=lambda e: Capturing(e), session_tokens={"a": tok})
    assert out2["node_executions"][0]["session_token"] == tok
    assert [m["role"] for m in Capturing.seen[-1]] == ["user", "assistant"]
    assert Capturing.seen[-1][1]["content"].startswith("answer to:")
    assert api_memory.turn_count(tok) == 2
    # 창 2 — 셋째·넷째 턴 뒤엔 마지막 둘만
    run(s, runs_at, factory=lambda e: Capturing(e), session_tokens={"a": tok})
    run(s, runs_at, factory=lambda e: Capturing(e), session_tokens={"a": tok})
    assert len(Capturing.seen[-1]) == 4 and api_memory.turn_count(tok) == 4


def test_no_downgrade_event_for_an_api_agent_with_session_memory(runs_at):
    seen = []
    run(team([node("a", memory="session")], [], "a"), runs_at, factory=lambda e: Capturing(e), event_cb=lambda t, d: seen.append(t))
    assert "session_downgrade" not in seen


def test_old_runs_without_the_field_read_with_the_default_window(runs_at):
    """`memory_window` 없는 노드(옛 구조)는 기본 5 — 그리고 run.json 에 새 키가 생기지 않는다(불변식 5)."""
    tok = api_memory.new_token()
    for i in range(7):
        api_memory.append(tok, f"q{i}", f"a{i}")
    s = team([node("a", memory="session")], [], "a")
    out, r = run(s, runs_at, factory=lambda e: Capturing(e), session_tokens={"a": tok})
    assert len(Capturing.seen[-1]) == 10                                  # 마지막 5 쌍
    rec = out["node_executions"][0]
    assert "memory_window" not in rec and set(rec) >= {"node", "session_token", "cwd"}


async def test_the_file_of_a_conversation_is_read_and_written_off_the_event_loop(runs_at, monkeypatch):
    """대화 하나의 파일은 작지만 일꾼 천이 함께 끝나면 그 쓰기가 이벤트 루프를 붙잡는다(D851). 쓰는 사이 멈춰도 그 차례는 남고, 멈춤도 잃지 않는다."""
    where, main = [], threading.current_thread()
    load, append = api_memory.load, api_memory.append
    monkeypatch.setattr(api_memory, "load", lambda *a, **kw: where.append(("load", threading.current_thread() is main)) or load(*a, **kw))
    session = HeadlessSession(Capturing({"id": "claude-code"}))
    spec = {"id": "w", "session": True}
    monkeypatch.setattr(api_memory, "append", lambda *a, **kw: where.append(("append", threading.current_thread() is main)) or append(*a, **kw))
    await session.send("first", spec, runs_at, use_session=True)
    await session.send("second", spec, runs_at, use_session=True)
    assert where == [("append", False), ("load", False), ("append", False)]             # 새 대화에는 읽을 것이 없다
    assert [message["content"] for message in Capturing.seen[1]] == ["first", "answer to: first"]

    begun = threading.Event()

    def slow(*a, **kw):
        begun.set()
        time.sleep(0.1)
        return append(*a, **kw)
    monkeypatch.setattr(api_memory, "append", slow)
    job = asyncio.create_task(session.send("third", spec, runs_at, use_session=True))
    while not begun.is_set():
        await asyncio.sleep(0.005)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert api_memory.turn_count(session.token) == 3
