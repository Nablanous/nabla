"""도는 run 의 열린 질문(TB4, D617) - `backend.run_asks.open_asks` 의 순수 판정.

기다리는 노드(`awaiting_input`)마다 그 노드의 가장 최근 `approval_required` 하나가 질문이고, 이미 답을 받았거나 사건이 지금 질문과 다르면 빠진다.
권한 요청(`awaiting_permission`)은 승인 대기열이 정본이라 여기 없다.
"""
from __future__ import annotations

from backend import run_asks


def ask_event(node: str, ask_id: str, *, prompt: str = "Which database should we use?", preview: str = "planner says: postgres or sqlite",
              chars: int | None = None, iteration: int = 1, **extra) -> dict:
    return {"event": "approval_required", "node": node, "iteration": iteration, "prompt": prompt, "ask_id": ask_id,
            "context_preview": preview, "context_path": "C:/Users/someone/run/gates/ask-1.md",
            "context_chars": len(preview) if chars is None else chars, **extra}


WAITING = {"state": "waiting", "reason": "awaiting_input", "iteration": 1}


def test_a_waiting_human_node_is_one_question_with_its_handoff_and_no_host_path():
    events = [{"event": "node_start", "node": "planner"}, ask_event("ask", "a1b2c3d4e5f6")]
    nodes = {"ask": {"id": "ask", "kind": "human", "role": {"title": "Pick the database"}}}
    [ask] = run_asks.open_asks({"planner": {"state": "done"}, "ask": WAITING}, events, nodes=nodes)
    assert ask == {"node": "ask", "ask_id": "a1b2c3d4e5f6", "iteration": 1, "kind": "question", "edge": None, "role": "Pick the database",
                   "question": "Which database should we use?", "handoff": "planner says: postgres or sqlite",
                   "handoff_chars": len("planner says: postgres or sqlite"), "handoff_truncated": False}
    assert "context_path" not in ask and not any("C:/Users" in str(v) for v in ask.values())


def test_an_edge_gate_is_a_review_that_names_its_edge():
    [ask] = run_asks.open_asks({"impl": WAITING}, [ask_event("impl", "0f0f0f0f0f0f", prompt="Approve the handoff into 'impl'.", edge="planner->impl")])
    assert (ask["kind"], ask["edge"], ask["role"]) == ("review", "planner->impl", None)


def test_nothing_waits_for_input_so_there_is_no_question():
    events = [ask_event("ask", "a1b2c3d4e5f6")]
    assert run_asks.open_asks({}, events) == []
    assert run_asks.open_asks({"ask": {"state": "running"}}, events) == []
    # 권한 요청은 대기열이 정본이다 - 같은 노드에 옛 질문 사건이 있어도 질문으로 세지 않는다
    assert run_asks.open_asks({"ask": {"state": "waiting", "reason": "awaiting_permission"}}, events) == []


def test_the_latest_question_of_a_node_wins_and_a_question_without_an_id_is_left_out():
    events = [ask_event("join", "111111111111", prompt="first gate"), ask_event("join", "222222222222", prompt="second gate")]
    [ask] = run_asks.open_asks({"join": WAITING}, events)
    assert (ask["ask_id"], ask["question"]) == ("222222222222", "second gate")
    assert run_asks.open_asks({"join": WAITING}, [ask_event("join", "")]) == []
    assert run_asks.open_asks({"join": WAITING}, [{"event": "approval_required", "node": "join"}]) == []


def test_an_answered_question_or_one_the_runner_has_not_reached_is_left_out():
    events = [ask_event("ask", "a1b2c3d4e5f6")]
    answered = lambda nid: {"ask_id": "a1b2c3d4e5f6", "decided": "approved"}       # 답은 받았고 러너가 아직 깨지 않았다
    newer = lambda nid: {"ask_id": "999999999999", "decided": None}                # 러너는 새 질문을 냈는데 사건은 옛 것이다
    open_now = lambda nid: {"ask_id": "a1b2c3d4e5f6", "decided": None}
    assert run_asks.open_asks({"ask": WAITING}, events, question=answered) == []
    assert run_asks.open_asks({"ask": WAITING}, events, question=newer) == []
    assert [a["ask_id"] for a in run_asks.open_asks({"ask": WAITING}, events, question=open_now)] == ["a1b2c3d4e5f6"]
    # 러너가 질문을 모르면(None) 사건을 그대로 믿는다 - 옛 러너 · 시험의 가짜
    assert len(run_asks.open_asks({"ask": WAITING}, events, question=lambda nid: None)) == 1


def test_long_text_is_cut_and_the_handoff_says_how_much_more_there_is():
    long_prompt = "word " * 600
    preview = "x" * 2000
    [ask] = run_asks.open_asks({"ask": WAITING}, [ask_event("ask", "a1b2c3d4e5f6", prompt=long_prompt, preview=preview, chars=40000)])
    assert len(ask["question"]) <= run_asks.QUESTION_CHARS and ask["question"].startswith("word word")
    assert len(ask["handoff"]) <= run_asks.HANDOFF_CHARS
    assert ask["handoff_chars"] == 40000 and ask["handoff_truncated"] is True


def test_odd_events_and_states_are_skipped_and_the_count_is_bounded():
    states = {f"n{i}": WAITING for i in range(run_asks.ASKS_MAX + 5)}
    events = ["not-an-event", None, {"event": "approval_required"}] + [ask_event(f"n{i}", f"{i:012x}") for i in range(run_asks.ASKS_MAX + 5)]
    asks = run_asks.open_asks({**states, 7: WAITING, "bad": "waiting"}, events)
    assert len(asks) == run_asks.ASKS_MAX
    assert all(a["iteration"] == 1 for a in asks)
    [odd] = run_asks.open_asks({"ask": WAITING}, [ask_event("ask", "a1b2c3d4e5f6", iteration=True, chars=-3, prompt=None)])
    assert (odd["iteration"], odd["question"], odd["handoff_chars"]) == (0, "", len("planner says: postgres or sqlite"))
