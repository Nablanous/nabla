"""PTY 턴의 타임아웃·정지 뒤처리 (E-15·E-25).

  - E-15: 시간이 다 된 PTY 턴은 TUI 안에서 계속 돈다. 같은 세션에 다음 턴을 치면 claude 리더가 `since` 뒤에 찍힌 앞
    턴의 늦은 end_turn 을 이번 턴의 답(exact)으로 집었다 — 리더는 완료 뒤의 새 프롬프트에서 턴을 새로 시작하고,
    러너는 타임아웃된 PTY 세션을 닫아 다음 회차를 새 TUI 로 띄운다.
  - E-25: `request_stop` 은 태스크를 취소한 뒤 세션을 닫는다. `send` 의 finally 가 비워진 `self.session` 을 읽어
    AttributeError 가 CancelledError 를 덮었다 — 호출 원장에 정지가 'failed' 로 남았다.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import answer_source as asrc
from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.sessions import PtySession

from _m2_helpers import edge, make_runner, node, team


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def test_a_late_answer_of_the_previous_turn_is_not_this_turns_answer(tmp_path):
    since = 1_750_000_100.0                       # 이번 턴을 타이핑한 시각
    rows = [
        {"type": "user", "timestamp": _iso(since - 300), "message": {"content": "turn N prompt"}},
        {"type": "assistant", "timestamp": _iso(since + 2),       # 앞 턴의 답이 타임아웃 **뒤**에 도착
         "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "ANSWER OF TURN N"}]}},
        {"type": "user", "timestamp": _iso(since + 3), "message": {"content": "turn N+1 prompt"}},
    ]
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert asrc._read_claude_jsonl(p, since=since) == (asrc.IN_PROGRESS, "")


def test_a_tool_result_line_does_not_restart_the_turn(tmp_path):
    since = 1_750_000_100.0
    rows = [
        {"type": "user", "timestamp": _iso(since + 1), "message": {"content": "do it"}},
        {"type": "assistant", "timestamp": _iso(since + 2),
         "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]}},
        {"type": "user", "timestamp": _iso(since + 3),
         "message": {"content": [{"type": "tool_result", "content": "x"}]}},
    ]
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert asrc._read_claude_jsonl(p, since=since) == (asrc.COMPLETE, "done")


_ROW = {"id": "fake", "name": "Fake TUI", "detect": "claude", "launch": ["fake-tui"], "inject": "argv"}


class TimeoutOnce(PtySession):
    made: list["TimeoutOnce"] = []
    closed: list[int] = []

    def __init__(self, row, **kw):
        super().__init__(row, **kw)
        type(self).made.append(self)

    async def send(self, prompt, node_spec, workspace_dir, **kw):
        self.calls += 1
        if len(type(self).made) == 1 and self.calls == 1:
            return AdapterResult(text="", duration=0.0, ok=False, error="timeout")
        res = AdapterResult(text=f"answer from session {len(type(self).made)}", duration=0.0, tokens={})
        res.confidence, res.answer_source = "exact", "claude-jsonl"
        return res

    def close(self):
        type(self).closed.append(id(self))


def test_a_timed_out_pty_session_is_closed_and_the_next_round_gets_a_fresh_tui(tmp_path, monkeypatch):
    TimeoutOnce.made, TimeoutOnce.closed = [], []
    monkeypatch.setattr(team_runner, "PtySession", TimeoutOnce)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: _ROW)
    s = team([node("worker", transport="pty", harness_mode="inherit"), node("gate", "check")],
             [edge("worker", "gate"), edge("gate", "worker", max_iterations=1)],
             "worker", policy={"on_node_failure": "skip"})
    out = asyncio.run(make_runner(s, tmp_path).run())
    assert [e["status"] for e in out["node_executions"] if e["node"] == "worker"] == ["timeout", "ok"]
    assert len(TimeoutOnce.made) == 2, "타임아웃된 세션을 다음 회차가 그대로 다시 썼다"
    assert id(TimeoutOnce.made[0]) in TimeoutOnce.closed


class _Term:
    id = "fake-term"
    alive = True
    cols, rows = 80, 24
    exit_note = None

    def subscribe(self):
        return asyncio.Queue()

    def unsubscribe(self, q):
        pass

    def buffer(self):
        return ""


def test_a_stop_while_a_pty_turn_waits_surfaces_as_a_cancellation(monkeypatch):
    from backend.terminal import idle, inject

    async def slow_idle(*a, **k):
        await asyncio.sleep(30)
        return "idle"

    async def typed(*a, **k):
        return True

    monkeypatch.setattr(idle, "wait_idle", slow_idle)
    monkeypatch.setattr(inject, "type_prompt", typed)

    async def go():
        s = PtySession({"id": "fake", "launch": ["fake"]}, node_id="n")
        s.session = _Term()                              # 이미 떠 있는 세션(루프 2회차 모양)
        t = asyncio.ensure_future(s.send("hi", {"id": "n"}, Path("."), on_output=lambda ev: None))
        await asyncio.sleep(0.05)
        t.cancel()                                        # request_stop 과 같은 순서: 취소 → 닫기
        s.close()
        with pytest.raises(asyncio.CancelledError):
            await t

    asyncio.run(go())
