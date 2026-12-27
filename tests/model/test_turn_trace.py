"""Chat 턴의 작업 기록(D588) — run 사건 → 시간 순서의 단계. `backend/turn_trace.py` 의 순수 접기와 파일 · 세션 읽기를 잰다.

시각은 Nabla 가 사건을 받은 때다. 모델 단계는 앞 경계에서 그 출력이 온 때까지, 도구는 호출 조각에서 결과 조각까지, 승인은 요청에서 해결까지(PRD §6).
사건은 합성이고 계열(모델 항목)은 아래 ENTRIES 가 정한다 — 실 벤더 · 실 run 기록을 읽지 않는다.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import turn_trace
from backend.turn_trace import build, public, session_lines, text_lines

T0 = datetime(2026, 11, 6, 3, 0, 0, tzinfo=timezone.utc)
ENTRIES = {
    "claude-code": {"id": "claude-code", "command": "claude"},
    "codex": {"id": "codex", "command": "codex"},
    "kimi": {"id": "kimi", "command": "kimi"},
    "kimi-legacy": {"id": "kimi-legacy", "command": "kimi-cli"},
    "grok-cli": {"id": "grok-cli", "command": "grok"},
    "antigravity": {"id": "antigravity", "command": "agy"},
    "kimi-acp": {"id": "kimi-acp", "adapter": "acp", "command": "kimi", "name": "Kimi (ACP)"},
    "deepseek-api": {"id": "deepseek-api", "interface": "api", "provider": "deepseek", "api": {"format": "openai_compat"}},
    "openai-api": {"id": "openai-api", "interface": "api", "provider": "openai", "api": {"format": "openai_compat"}},
    "router": {"id": "router", "interface": "api", "provider": "openrouter", "api": {"format": "openai_compat"}},
    "hermes": {"id": "hermes", "adapter": "external", "command": "hermes", "name": "Hermes"},
    "claude-api": {"id": "claude-api", "interface": "api", "provider": "anthropic", "api": {"format": "anthropic"}},
}


def ts(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def out(seconds: float, node: str = "agent", **fields):
    return {"event": "node_output", "node": node, "iteration": 1, "ts": ts(seconds), **fields}


def start(seconds: float = 0, model: str = "claude-code", node: str = "agent", **fields):
    return {"event": "node_start", "node": node, "iteration": 1, "ts": ts(seconds), "model": model, "agent_id": "claude",
            "transport": "headless", **fields}


def end(seconds: float, status: str = "ok", node: str = "agent"):
    return {"event": "node_end", "node": node, "iteration": 1, "status": status, "ts": ts(seconds), "seconds": seconds}


def trace(*events, live=False, now=None, **kw):
    return build(list(events), entries=ENTRIES, live=live, now=now or T0 + timedelta(seconds=600), **kw)


def steps(result, index=0):
    return result["turns"][index]["steps"]


def kinds(result, index=0):
    return [step["kind"] for step in steps(result, index)]


CLAUDE_TURN = [
    {"event": "run_start", "ts": ts(0), "run_id": "r1"},
    start(0),
    out(3, kind="think", text=""),                                   # Claude 5 계열이 생략해 보낸 생각(글 없음)
    out(3, kind="tool", tool="Read", target="notes.txt", call_id="1:toolu_1"),
    out(3.2, kind="result", call_id="1:toolu_1", ok=True, text="alpha\nbeta", lines=2),
    out(8, kind="tool", tool="Bash", target="npm test", desc="Run the tests", call_id="1:toolu_2"),
    out(13, kind="result", call_id="1:toolu_2", ok=True, text="12 passed", lines=1, exit_code=0),
    out(15, kind="say", text="All tests pass.\n\n"),
    end(15.5),
    {"event": "run_end", "ts": ts(15.6), "status": "completed"},
]


# ── 접기 ──────────────────────────────────────────────────────────────
def test_a_claude_turn_folds_into_timed_steps_in_order():
    result = trace(*CLAUDE_TURN)
    turn = result["turns"][0]
    assert kinds(result) == ["thinking", "tool", "model", "tool", "answer"]
    think, read, model, bash, answer = turn["steps"]
    assert (think["offset"], think["seconds"], think["source"], think["detail"]) == (0.0, 3.0, "omitted", "Text not provided")
    assert (read["title"], read["category"], read["detail"], read["offset"], read["seconds"], read["status"]) == \
        ("Read", "read", "notes.txt", 3.0, 0.2, "ok")
    assert (model["title"], model["offset"], model["seconds"]) == ("Model working", 3.2, 4.8)
    assert (bash["title"], bash["category"], bash["seconds"], bash["result"]["exit_code"], bash["desc"]) == \
        ("Bash", "shell", 5.0, 0, "Run the tests")
    assert (answer["offset"], answer["seconds"], answer["chars"]) == (13.0, 2.0, len("All tests pass."))
    assert "text" not in answer                                      # 답 본문은 화면이 이미 그린다
    assert turn["slowest"] == [bash["id"], model["id"], think["id"]]
    assert turn["seconds"] == 15.5 and turn["status"] == "ok" and turn["harness"] == "Claude Code"
    assert turn["totals"] == {"steps": 5, "thinking": 1, "tools": 2, "failed": 0, "model_seconds": 9.8,
                              "tool_seconds": 5.2, "waiting_seconds": 0}
    assert turn["coverage"]["thinking"] == "summary"
    assert turn["coverage"]["thinking_label"] == "Claude Code sent its thinking without text"
    assert result["status"] == "completed" and result["seconds"] == 15.6 and result["live"] is False


def test_a_state_event_before_the_start_does_not_take_the_turns_identity():
    """러너는 `node_start` 보다 먼저 `node_state`(queued)를 낸다 — 그것이 신원 없는 턴을 열면 계열을 잃는다(실제 러너로 잰 회귀)."""
    queued = {"event": "node_state", "node": "agent", "iteration": 1, "state": "queued", "ts": ts(0)}
    result = trace(queued, start(0.1), out(1, kind="say", text="ok"), end(1.2))
    turn = result["turns"][0]
    assert (turn["model"], turn["harness"], kinds(result)) == ("claude-code", "Claude Code", ["answer"])
    early = trace(out(0.5, kind="status", text="booting"), start(0.1), out(1, kind="say", text="ok"), end(1.2))
    assert early["turns"][0]["model"] == "claude-code" and early["turns"][0]["started_at"] == ts(0.1)
    again = trace(start(0), start(1), out(1.5, kind="say", text="ok"), end(2))
    assert any(s["kind"] == "note" and s["text"] == "Started again" for s in steps(again))


def test_shares_are_fractions_of_the_turn():
    turn = trace(*CLAUDE_TURN)["turns"][0]
    bash = turn["steps"][3]
    assert bash["share"] == round(5.0 / 15.5, 4)
    assert all(0 <= s["share"] <= 1 for s in turn["steps"] if s["share"] is not None)


def test_a_ready_marker_splits_cli_start_from_model_time():
    result = trace(start(0), {"event": "node_commands", "node": "agent", "iteration": 1, "ts": ts(2), "commands": ["compact"]},
                   out(3, kind="think", text="Plan the change."), out(3, kind="say", text="Done.\n\n"), end(3.1))
    assert kinds(result) == ["start", "thinking", "answer"]
    first, thought, _ = steps(result)
    assert (first["title"], first["seconds"]) == ("Starting", 2.0)
    assert (thought["offset"], thought["seconds"], thought["text"]) == (2.0, 1.0, "Plan the change.")


def test_a_gap_before_the_first_call_without_a_ready_marker_is_the_start():
    result = trace(start(0), out(4, kind="tool", tool="Read", target="a.py", call_id="c1"),
                   out(4.5, kind="result", call_id="c1", ok=True), end(5))
    assert kinds(result) == ["start", "tool"]
    assert steps(result)[0]["seconds"] == 4.0


def test_parallel_calls_start_together_and_the_boundary_waits_for_results():
    result = trace(start(0), out(0.5, kind="tool", tool="Read", target="a", call_id="a"),
                   out(0.5, kind="tool", tool="Read", target="b", call_id="b"), out(1.0, kind="result", call_id="a", ok=True),
                   out(2.0, kind="result", call_id="b", ok=True), out(2.1, kind="say", text="ok"), end(2.2))
    assert kinds(result) == ["tool", "tool", "answer"]
    a, b, answer = steps(result)
    assert (a["seconds"], b["seconds"]) == (0.5, 1.5) and answer["offset"] == 2.0


def test_the_same_call_seen_twice_is_one_step():
    result = trace(start(0), out(1, kind="write", tool="patch", target="", call_id="i1"),
                   out(1.1, kind="write", tool="patch", target="src/a.py", call_id="i1", added=3, removed=1),
                   out(2, kind="result", call_id="i1", ok=True), end(2.2))
    (call,) = [s for s in steps(result) if s["kind"] == "tool"]
    assert (call["category"], call["detail"], call["changes"]) == ("edit", "src/a.py", {"added": 3, "removed": 1})


def test_a_later_result_of_the_same_call_keeps_the_first_end():
    """Codex 의 계획(todo_list)은 갱신마다 같은 호출의 결과를 다시 낸다 — 첫 결과가 끝이고 글만 바뀐다."""
    result = trace(start(0), out(1, kind="tool", tool="update_plan", target="", call_id="p"),
                   out(1.2, kind="result", call_id="p", text="□ a"), out(9, kind="result", call_id="p", text="✔ a"), end(10))
    (plan,) = [s for s in steps(result) if s["kind"] == "tool"]
    assert plan["seconds"] == 0.2 and plan["result"]["text"] == "✔ a" and plan["category"] == "todo"


def test_failed_and_unknown_results():
    result = trace(start(0, model="kimi"), out(1, kind="tool", tool="Bash", target="false", call_id="x"),
                   out(2, kind="result", call_id="x", ok=False, text="boom", exit_code=1),
                   out(3, kind="tool", tool="Read", target="b", call_id="y"), out(4, kind="result", call_id="y", text="ok"),
                   end(5, status="failed"))
    assert kinds(result) == ["start", "tool", "model", "tool", "finish"]
    bad, model, unknown = [s for s in steps(result) if s["kind"] in ("tool", "model")]
    assert bad["status"] == "failed" and result["turns"][0]["totals"]["failed"] == 1
    assert model["seconds"] == 1.0
    assert unknown["status"] == "done"                               # 결과는 왔지만 성공 여부를 모른다(Kimi)


def test_old_records_without_call_ids_or_results_still_fold():
    """D533 이전 기록 · 결과를 내지 않던 API 에이전트 — 결과가 없는 호출은 길이를 모르고, 그 뒤의 빈 시간은 도구인지 모델인지 몰라 이름을 붙이지 않는다."""
    result = trace(start(0, model="openai-api"), out(2, kind="tool", tool="search", text="search {\"q\": \"x\"}"),
                   out(5, kind="tool", tool="fetch", text="fetch {}"), out(7, kind="text", text="Answer"), end(8))
    assert kinds(result) == ["start", "tool", "tool", "answer"]
    first_call = steps(result)[1]
    assert (first_call["seconds"], first_call["status"], first_call["detail"]) == (None, "unknown", '{"q": "x"}')


def test_a_result_with_no_call_attaches_to_the_open_call():
    result = trace(start(0), out(1, kind="tool", tool="Read", target="a"), out(1.4, kind="result", ok=True), end(2))
    (call,) = [s for s in steps(result) if s["kind"] == "tool"]
    assert call["seconds"] == 0.4 and call["status"] == "ok"


def test_approval_waits_are_their_own_step():
    approval = {"id": "ap1", "state": "pending", "action": {"tool": "Bash", "command": "rm -rf build"}}
    result = trace(start(0), out(1, kind="tool", tool="Bash", target="rm -rf build", call_id="c"),
                   {"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(1.2), "approval": approval},
                   {"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(61.2),
                    "approval": {**approval, "state": "allowed"}},
                   out(62, kind="result", call_id="c", ok=True), out(63, kind="say", text="Removed."), end(63.5))
    assert kinds(result) == ["start", "tool", "approval", "answer"]
    _, call, wait, _ = steps(result)
    assert (wait["title"], wait["detail"], wait["status"], wait["seconds"]) == ("Waiting for approval", "Bash rm -rf build", "allowed", 60.0)
    turn = result["turns"][0]
    assert call["seconds"] == 61.0                                   # 도구 시간은 승인 대기를 품는다 — 대기는 따로 보인다
    assert turn["totals"]["waiting_seconds"] == 60.0 and turn["slowest"][:2] == [call["id"], wait["id"]]


def test_a_start_approval_is_not_counted_again_as_thinking():
    """새 대화의 기본(Approve everything)은 노드 시작부터 사람이 허락한다 — 그 대기 뒤의 첫 생각은 결정 뒤부터 잰다(2026-11-06 실제 E2E 에서 찾았다).
    단계의 말은 사람이 누른 카드와 같고(작업 폴더 경로를 적지 않는다), 도는 동안의 꼬리도 결정 뒤부터다."""
    ask = {"id": "ap-start", "state": "pending", "action": {"source": "node", "tool": "Start node", "permission": "edits",
                                                            "workspace": "C:/work/x", "paths": ["C:/work/x"], "preview": "## Role ..."}}
    events = [start(0),
              {"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(0.05), "approval": ask},
              {"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(2.55), "approval": {**ask, "state": "allowed"}}]
    waiting = trace(*events, live=True, now=T0 + timedelta(seconds=4.0))
    assert kinds(waiting) == ["approval", "start"] and steps(waiting)[1]["seconds"] == 1.45   # CLI 를 띄우는 중 — 대기 2.5초를 다시 세지 않는다
    result = trace(*events, out(3.15, kind="think", text="Plan."), out(3.15, kind="tool", tool="Read", target="notes.txt", call_id="r"),
                   out(3.45, kind="result", call_id="r", ok=True), out(4.75, kind="tool", tool="Bash", target="echo ok", call_id="b"),
                   out(6.55, kind="result", call_id="b", ok=True, exit_code=0), out(6.85, kind="say", text="Done."), end(6.9))
    assert kinds(result) == ["approval", "thinking", "tool", "model", "tool", "answer"]
    wait, think, *_ = steps(result)
    assert (wait["detail"], wait["status"], wait["seconds"]) == ("Start with permission to edit files", "allowed", 2.5)
    assert think["seconds"] == 0.6 and think["offset"] == 2.55
    assert result["turns"][0]["totals"]["waiting_seconds"] == 2.5
    other = {**ask, "action": {**ask["action"], "permission": "research"}}
    assert turn_trace._approval_detail(other) == "Start this agent"


_START_ASK = {"id": "ap-start", "state": "pending", "action": {"source": "node", "tool": "Start node", "permission": "edits",
                                                                "workspace": "C:/work/x", "paths": ["C:/work/x"], "preview": "## Role ..."}}


def _start_approval(requested, decided):
    return [{"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(requested), "approval": _START_ASK},
            {"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(decided), "approval": {**_START_ASK, "state": "allowed"}}]


def test_a_cli_ready_marker_after_the_start_approval_does_not_count_the_wait_twice():
    """Antigravity 처럼 CLI 가 시작 허락 뒤에 떠서 준비를 알리면 시작 단계는 결정 뒤부터다. 노드 시작부터 잡으면 대기 2.5초가 시작 · 대기 · 답에
    세 번 세고 가장 느린 단계 첫째에 사람의 시간이 든다(검토 RM1, 2026-11-08 — 실측에서 모델 시간 6.0 + 대기 2.5 = 8.5초가 턴 6.1초를 넘었다)."""
    result = trace(start(0, model="antigravity"), *_start_approval(0.05, 2.55),
                   out(4.0, kind="status", text="Antigravity connected; waiting for response."), out(6.0, kind="say", text="Done."), end(6.1))
    assert kinds(result) == ["approval", "start", "note", "answer"]                    # 시간 순서: 대기, 그 뒤의 시작
    wait, first, _, answer = steps(result)
    assert (wait["offset"], wait["seconds"]) == (0.05, 2.5)
    assert (first["offset"], first["seconds"]) == (2.55, 1.45)                         # 결정 뒤부터 CLI 가 준비될 때까지
    assert (answer["offset"], answer["seconds"]) == (4.0, 2.0)
    turn = result["turns"][0]
    assert turn["totals"]["waiting_seconds"] == 2.5
    assert turn["totals"]["model_seconds"] + turn["totals"]["waiting_seconds"] <= turn["seconds"]   # 같은 시간을 두 번 세지 않는다


def test_a_start_gap_before_the_approval_and_a_ready_marker_after_it_stay_apart():
    """허락을 묻기 전 1초 넘는 틈(기억 계획)도 시작이고, 결정 뒤 준비 알림까지도 시작이다 — 둘은 서로도 대기와도 겹치지 않는다."""
    result = trace(start(0, model="antigravity"), *_start_approval(1.2, 3.7),
                   out(5.0, kind="status", text="Antigravity connected; waiting for response."), out(7.0, kind="say", text="Done."), end(7.1))
    assert kinds(result) == ["start", "approval", "start", "note", "answer"]
    before, wait, after, _, answer = steps(result)
    assert [(s["offset"], s["seconds"]) for s in (before, wait, after)] == [(0.0, 1.2), (1.2, 2.5), (3.7, 1.3)]
    assert answer["offset"] == 5.0
    spans = [(s["offset"], s["offset"] + s["seconds"]) for s in steps(result) if s["kind"] != "note"]
    assert all(a[1] <= b[0] + 0.001 for a, b in zip(spans, spans[1:]))               # 이어서 서고 겹치지 않는다


def test_a_ready_marker_that_comes_before_the_decision_adds_no_start_step():
    """준비 알림이 결정보다 앞이면 결정 뒤에는 시작할 것이 남지 않는다 — 대기만 단계이고 답은 결정 뒤부터 잰다."""
    result = trace(start(0, model="antigravity"), {"event": "node_commands", "node": "agent", "iteration": 1, "ts": ts(1.0), "commands": []},
                   *_start_approval(0.05, 2.55), out(3.0, kind="say", text="Done."), end(3.1))
    assert kinds(result) == ["approval", "answer"] and steps(result)[1]["offset"] == 2.55


def test_a_ready_marker_before_the_approval_request_keeps_its_start_step():
    """준비 알림이 승인 요청보다 앞이면 그 앞의 시작은 대기와 겹치지 않으므로 그대로 시작 단계다(검토 RM1 의 첫 수정이 이 구간을 버려 시간 누락이
    50/6000 에서 940/6000 으로 늘었다 — 속성 탐색이 잡았다)."""
    result = trace(start(0, model="antigravity"), {"event": "node_commands", "node": "agent", "iteration": 1, "ts": ts(2.63), "commands": ["x"]},
                   *_start_approval(2.727, 3.997), out(6.6, kind="say", text="Done."), end(6.7))
    assert kinds(result) == ["start", "approval", "answer"]
    first, wait, answer = steps(result)
    assert [(s["offset"], s["seconds"]) for s in (first, wait, answer)] == [(0.0, 2.63), (2.727, 1.27), (3.997, 2.603)]


def _ready(at):
    return {"event": "node_commands", "node": "agent", "iteration": 1, "ts": ts(at), "commands": ["x"]}


def _ask(ident, requested, decided, state="allowed"):
    action = {"tool": "Bash", "command": "make test"}
    return [{"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(requested), "approval": {"id": ident, "action": action}},
            {"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(decided),
             "approval": {"id": ident, "state": state, "action": action}}]


def test_model_time_between_the_ready_marker_and_an_approval_request_is_its_own_step():
    """CLI 가 준비를 알린 뒤 · 첫 내용 앞에 승인을 물으면 준비까지는 시작, 준비부터 요청까지는 모델 시간이다. 시작을 첫 내용이 올 때까지 미루던
    판은 그 구간을 이름 없이 버렸다(교차 검토 P2 — 준비 2초 · 요청 4초면 2초). 결정과 다음 요청 사이도 모델 시간이고, 내용 없이 거절로 끝난 턴도
    시작을 잃지 않는다(첫 내용이 오지 않아 시작이 아예 서지 않았다)."""
    one = trace(start(0, model="antigravity"), _ready(2), *_ask("a1", 4, 6), out(8, kind="say", text="Done."), end(8))
    assert kinds(one) == ["start", "model", "approval", "answer"]
    assert [(s["offset"], s["seconds"]) for s in steps(one)] == [(0.0, 2.0), (2.0, 2.0), (4.0, 2.0), (6.0, 2.0)]
    two = trace(start(0, model="antigravity"), _ready(2), *_ask("a1", 4, 6), *_ask("a2", 9, 10), out(12, kind="say", text="Done."), end(12))
    assert kinds(two) == ["start", "model", "approval", "model", "approval", "answer"]
    assert [s["seconds"] for s in steps(two)] == [2.0, 2.0, 2.0, 3.0, 1.0, 2.0]
    denied = trace(start(0, model="antigravity"), _ready(2), *_ask("a1", 4, 6, state="denied"), end(6.5, status="failed"))
    assert kinds(denied) == ["start", "model", "approval"] and steps(denied)[2]["status"] == "denied"
    assert [s["seconds"] for s in steps(denied)] == [2.0, 2.0, 2.0]


def test_a_start_shorter_than_a_second_folds_into_the_model_time_before_a_request():
    """준비까지가 1초가 안 돼 시작이 서지 않으면 그 조각은 다음 단계가 품는다 — 첫 내용이 도구 호출일 때와 같다. 두 조각(0.881 + 0.272초)이
    따로는 1초가 안 된다고 둘 다 버리면 1.153초가 어느 단계에도 들지 않는다(속성 탐색 e8 이 잡던 50~62판이 전부 이 꼴이었다)."""
    result = trace(start(0, model="antigravity"), _ready(0.881), *_ask("a1", 1.153, 2.012), out(4.0, kind="say", text="Done."), end(4.0))
    assert kinds(result) == ["model", "approval", "answer"]
    assert [(s["offset"], s["seconds"]) for s in steps(result)] == [(0.0, 1.153), (1.153, 0.859), (2.012, 1.988)]


def _random_turn(rng, *, wide=False, backward=False):
    """그럴듯한 무작위 턴 — 노드 시작 허락 · CLI 준비 알림(허락의 앞 또는 뒤) · 생각 · 글 · 도구(승인 포함).
    `wide` 는 요청 앞의 말 없는 틈을 3초까지 넓히고 첫 내용 앞의 승인 요청(거절로 끝나기도 한다)을 섞는다 — 틈을 0.3초로 묶은 기본 꼴은
    준비 뒤 · 요청 앞의 모델 시간 누락(교차 검토 P2)을 만들지 못했다. `backward` 는 요청의 35% 를 앞 사건보다 0.5~4초 이르게 찍는다
    (시계가 되돌아갔다). 기본 꼴의 난수 소비는 그대로다(같은 시드 · 같은 턴)."""
    events, now = [start(0, model="antigravity")], 0.0

    def tick(low=0.0, high=3.0):
        nonlocal now
        now = round(now + rng.uniform(low, high), 3)
        return now

    def ask(ident, action, state="allowed"):
        at = tick(0, rng.choice((0.3, 3.0)) if wide else 0.3)
        if backward and rng.random() < 0.35:
            at = round(max(0.0, at - rng.uniform(0.5, 4.0)), 3)
        events.append({"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(at), "approval": {"id": ident, "action": action}})
        events.append({"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(tick(0.5, 6)),
                       "approval": {"id": ident, "state": state, "action": action}})

    def ready():
        events.append({"event": "node_commands", "node": "agent", "iteration": 1, "ts": ts(tick(0.2, 3)), "commands": ["x"]})

    ready_first = rng.random() < 0.5
    if ready_first and rng.random() < 0.4:
        ready()
    if rng.random() < 0.5:
        ask("s", {"source": "node", "permission": "edits"})
    if not ready_first and rng.random() < 0.4:
        ready()
    for k in range(rng.choice((0, 1, 2)) if wide else 0):
        denied = rng.random() < 0.15
        ask(f"e{k}", {"tool": "Bash"}, "denied" if denied else "allowed")
        if denied:
            events.append(end(tick(0, 3), status="failed"))
            return events
    for n in range(rng.randint(1, 4)):
        choice = rng.choice(["think", "say", "tool", "tool_ask"])
        if choice in ("think", "say"):
            events.append(out(tick(), kind=choice, text="t\n\n"))
            continue
        events.append(out(tick(), kind="tool", tool="Bash", target="x", call_id=f"c{n}"))
        if choice == "tool_ask":
            ask(f"a{n}", {"tool": "Bash"})
        events.append(out(tick(), kind="result", call_id=f"c{n}", ok=True, text="r"))
    events.append(out(tick(), kind="say", text="done\n\n"))
    events.append(end(tick(0, 3)))
    return events


def test_model_time_never_overlaps_a_wait_or_itself_on_random_turns():
    """속성: 모델 시간 단계(시작 · 생각 · 글 · 모델 · 답 · 마무리)는 서로도 승인 대기와도 겹치지 않는다 — 사람의 시간이 두 번 세지 않는다.
    같은 시드의 탐색이 RM1 에서는 4,000판 중 807판을 잡았다."""
    import random

    rng = random.Random(7)
    bad = [clash for _ in range(600) for clash in _clashes(trace(*_random_turn(rng)))]
    assert not bad, bad[:3]


_MODEL_TIME = {"start", "thinking", "message", "model", "answer", "finish"}


def _clashes(result):
    """모델 시간 단계끼리 · 모델 시간 단계와 승인 대기가 겹친 쌍."""
    spans = [(s["kind"], s["offset"], round(s["offset"] + (s["seconds"] or 0), 3)) for s in steps(result)
             if s["offset"] is not None and s["seconds"] is not None]
    bad = []
    for i, (kind_a, a0, a1) in enumerate(spans):
        for kind_b, b0, b1 in spans[i + 1:]:
            a_model, b_model = kind_a in _MODEL_TIME, kind_b in _MODEL_TIME
            clash = (a_model and b_model) or (a_model and kind_b == "approval") or (b_model and kind_a == "approval")
            if clash and min(a1, b1) - max(a0, b0) > 0.0005:
                bad.append((kind_a, (a0, a1), kind_b, (b0, b1)))
    return bad


def _unnamed(result):
    """어느 단계에도 들지 않은 1초 넘는 구간(턴 시작부터의 초). 알림은 점이라 덮지 않는다. 반올림 몫으로 경계가 흔들리지 않게 1밀리초를 둔다."""
    turn = result["turns"][0]
    gaps, cursor = [], 0.0
    for begin, finish in sorted((s["offset"], s["offset"] + s["seconds"]) for s in turn["steps"]
                               if s["kind"] != "note" and s["offset"] is not None and s["seconds"] is not None):
        if begin - cursor > turn_trace.GAP_SECONDS + 0.001:
            gaps.append((round(cursor, 3), begin))
        cursor = max(cursor, finish)
    if (turn["seconds"] or 0) - cursor > turn_trace.GAP_SECONDS + 0.001:
        gaps.append((round(cursor, 3), turn["seconds"]))
    return gaps


def test_no_stretch_of_a_turn_goes_unnamed_when_requests_come_before_the_first_content():
    """속성: 첫 내용 앞의 승인 요청 · 거절 · 요청 앞 3초까지의 말 없는 틈을 섞은 무작위 턴에서도 1초 넘는 구간이 어느 단계에도 들지 않는 일이
    없고, 모델 시간 단계는 서로도 대기와도 겹치지 않는다. 같은 시드에서 고치기 전 판(e2f8acfb)은 600판 중 117판이 시간을 잃었다(교차 검토 P2)."""
    import random

    rng = random.Random(13)
    lost, bad = [], []
    for _ in range(600):
        result = trace(*_random_turn(rng, wide=True))
        if _unnamed(result):
            lost.append((_unnamed(result), kinds(result)))
        bad += _clashes(result)
    assert not lost, f"{len(lost)} of 600 turns lost time: {lost[:3]}"
    assert not bad, bad[:3]


def test_a_request_stamped_before_time_already_counted_starts_where_that_time_ends():
    """기록 순서보다 이른 시각이 찍힌 승인 요청(시계가 되돌아갔다)은 이미 닫힌 단계의 끝에서 시작한다 — 앞 모델 시간과 겹쳐 같은 초를 두 번
    세지 않게(교차 검토 P2, d8903323: 시작 0 · 준비 2 · 요청 A 4 · 허락 6 다음에 3초로 찍힌 요청 B 가 model [2,4] 와 겹쳤다). 준비 알림이 status
    조각이어도, B 가 아직 열린 도는 턴이어도 같다. 호출보다 이르게 찍힌 호출 안의 승인은 그 호출의 시작에서 기다린다(이 꼴은 처음부터 겹쳤다)."""
    events = [start(0, model="antigravity"), _ready(2), *_ask("a", 4, 6), *_ask("b", 3, 7), out(8, kind="say", text="Done."), end(8)]
    result = trace(*events)
    assert kinds(result) == ["start", "model", "approval", "approval", "answer"]
    assert [(s["offset"], s["seconds"]) for s in steps(result)] == [(0.0, 2.0), (2.0, 2.0), (4.0, 2.0), (6.0, 1.0), (7.0, 1.0)]
    live = trace(*events[:5], live=True, now=T0 + timedelta(seconds=7.5))
    assert not _clashes(live) and steps(live)[-1]["kind"] == "approval" and steps(live)[-1]["offset"] == 6.0
    assert not _clashes(trace(start(0, model="antigravity"), out(2, kind="status", text="Connected"), *events[2:]))
    inside = trace(start(0), out(1, kind="say", text="Running the tests."), out(5, kind="tool", tool="Bash", target="make test", call_id="c"),
                   *_ask("t", 3, 9), out(10, kind="result", call_id="c", ok=True), out(11, kind="say", text="Passed."), end(11))
    assert not _clashes(inside)
    wait = next(s for s in steps(inside) if s["kind"] == "approval")
    assert (wait["offset"], wait["seconds"]) == (5.0, 4.0)


def test_requests_stamped_out_of_order_never_double_count_time_on_random_turns():
    """속성: 요청의 35% 가 앞 사건보다 이르게 찍혀도 모델 시간 단계는 대기와도 서로도 겹치지 않는다 — 끝난 턴과, 사건마다 자른 도는 턴 모두.
    같은 시드에서 끝난 턴 300판 중 d8903323 은 34판, e2f8acfb 는 33판이 겹쳤다(교차 검토 P2 — 이 부류는 처음부터 있었다)."""
    import random

    rng = random.Random(29)
    bad, turns = [], 0
    for _ in range(300):
        events = _random_turn(rng, wide=True, backward=True)
        done = _clashes(trace(*events))
        turns += bool(done)
        bad += done
        for cut in range(2, len(events)):
            last = max(datetime.fromisoformat(e["ts"].replace("Z", "+00:00")) for e in events[:cut])
            bad += _clashes(trace(*events[:cut], live=True, now=last + timedelta(seconds=0.7)))
    assert not bad, f"{turns} of 300 finished turns overlap: {bad[:3]}"


def test_model_time_before_an_approval_request_is_its_own_step():
    """승인을 먼저 묻고 호출을 뒤에 내는 하네스 — 요청 앞의 말 없는 틈은 모델 시간, 대기는 대기, 호출은 결정 뒤부터다(서로 겹치지 않는다)."""
    ask = {"id": "ap2", "state": "pending", "action": {"tool": "shell", "command": "rm -rf build"}}
    result = trace(start(0, model="codex"), out(0.5, kind="say", text="I'll clean the build folder."),
                   {"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(2.5), "approval": ask},
                   {"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(12.5), "approval": {**ask, "state": "allowed"}},
                   out(12.6, kind="tool", tool="shell", target="rm -rf build", call_id="c"), out(13.0, kind="result", call_id="c", ok=True),
                   out(13.2, kind="say", text="Removed."), end(13.3))
    assert kinds(result) == ["message", "model", "approval", "tool", "answer"]
    _, model, wait, call, _ = steps(result)
    assert (model["seconds"], wait["seconds"], call["seconds"]) == (2.0, 10.0, 0.4)
    first = trace(start(0, model="codex"), {"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(3), "approval": ask},
                  {"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(5), "approval": {**ask, "state": "denied"}},
                  end(5.2, status="failed"))
    assert kinds(first) == ["start", "approval"] and steps(first)[1]["status"] == "denied"


def test_notes_are_points_and_do_not_take_model_time():
    result = trace(start(0, model="antigravity"), out(1.5, kind="status", text="Antigravity connected; waiting for response."),
                   out(4, kind="say", text="Hi"), end(4.1))
    assert kinds(result) == ["start", "note", "answer"]
    first, note, answer = steps(result)
    assert first["seconds"] == 1.5 and note["seconds"] is None and answer["offset"] == 1.5
    assert result["turns"][0]["coverage"]["thinking_label"] == "Antigravity does not report its thinking"


def test_fallbacks_and_notices_are_notes():
    """폴백은 알림 한 점이다. 그 앞의 말없는 시간은 앞 모델의 몫이고(첫 내용 앞이면 시작), 넘어간 뒤의 단계는 새 모델의 것이라 거기서부터 잰다."""
    result = trace(start(0), {"event": "model_fallback", "node": "agent", "ts": ts(1), "from": "opus", "to": "sonnet",
                              "reason": "limit"}, out(2, kind="say", text="ok"), end(2.1))
    assert kinds(result) == ["start", "note", "answer"]
    assert steps(result)[1]["text"] == "Switched model opus → sonnet (limit)"
    assert steps(result)[2]["offset"] == 1.0


def test_a_fallback_to_another_family_relabels_what_comes_after_it():
    """한 노드 안의 폴백(#397 의 Del: OpenRouter 가 실패하면 Codex). 턴은 답을 낸 모델로 적고, 생각 단계는 그 단계를 낸 모델의 출처를 달며,
    앞 모델이 실패하기까지 쓴 시간은 생각이 아니라 그 모델의 시간이다(검토 RM2 · 검토자 둘이 짚었다)."""
    result = trace(start(0, model="router"), out(1, kind="think", text="(router thought)"),
                   {"event": "model_fallback", "node": "agent", "ts": ts(2), "from": "router", "to": "codex", "reason": "quota"},
                   out(8, kind="think", text="Codex reasoning summary."), out(9, kind="say", text="Done."), end(9.1))
    turn = result["turns"][0]
    assert kinds(result) == ["thinking", "model", "note", "thinking", "answer"]
    before, failed, _, after, _ = steps(result)
    assert (before["source"], after["source"]) == ("reported", "summary")
    assert (failed["offset"], failed["seconds"], after["offset"], after["seconds"]) == (1.0, 1.0, 2.0, 6.0)
    assert (turn["model"], turn["harness"], turn["coverage"]["thinking"]) == ("codex", "Codex", "summary")
    assert turn["coverage"]["thinking_label"] == "Thinking summary — raw thinking is not provided by Codex"
    assert "Switched from OpenRouter to Codex during this turn; earlier steps came from OpenRouter" in turn["coverage"]["note"]


def test_a_call_left_open_by_the_failed_model_ends_without_a_result():
    """앞 모델이 결과 없이 남긴 호출은 넘어갈 때 닫힌다 — 끝을 모르는 호출이 남아 그 뒤의 모델 · 마무리 단계가 하나도 서지 않던 것을 막는다."""
    result = trace(start(0), out(1, kind="tool", tool="Bash", target="make", call_id="1:c1"),
                   {"event": "model_fallback", "node": "agent", "ts": ts(3), "from": "claude-code", "to": "codex", "reason": "error"},
                   out(6, kind="tool", tool="Bash", target="make", call_id="2:c1"), out(7, kind="result", call_id="2:c1", ok=True),
                   out(9, kind="say", text="Built."), end(12))
    assert kinds(result) == ["start", "tool", "note", "model", "tool", "answer", "finish"]
    orphan = steps(result)[1]
    assert (orphan["status"], orphan["seconds"]) == ("unknown", 2.0)
    spans = [(s["offset"], s["offset"] + s["seconds"]) for s in steps(result) if s["kind"] != "note"]
    assert all(a[1] <= b[0] + 0.001 for a, b in zip(spans, spans[1:]))


def test_events_without_an_iteration_belong_to_the_nodes_latest_turn():
    """`model_fallback` · `session_downgrade` 는 회차를 싣지 않는다 — 루프 둘째 회차의 알림이 첫 회차에 붙거나, 재개한 run 에 시작 없는 턴이
    생기지 않는다(검토 OC2)."""
    second = [start(10, iteration=2), {"event": "session_downgrade", "node": "agent", "ts": ts(11), "model": "codex"},
              out(12, kind="say", text="ok", iteration=2), {"event": "node_end", "node": "agent", "iteration": 2, "status": "ok", "ts": ts(12.1)}]
    looped = trace(start(0), out(1, kind="say", text="first"), end(1.1), *second)
    assert [(t["iteration"], [s["kind"] for s in t["steps"]]) for t in looped["turns"]] == [(1, ["answer"]), (2, ["note", "answer"])]
    resumed = trace(*second)
    assert [t["iteration"] for t in resumed["turns"]] == [2]


def test_a_human_nodes_wait_is_an_approval_step_and_says_a_person_answers():
    """human 노드(D108)의 `approval_required` 는 사람의 대기다 — 해결 사건이 따로 없어 그 노드의 다음 사건에서 끝난다. 예전에는 길이 없는 알림이라
    한 시간 대기가 마무리 단계 · 모델 시간으로 셌다(검토 RM4)."""
    ask = {"event": "approval_required", "node": "agent", "iteration": 1, "ts": ts(0.1), "prompt": "Approve the release plan?", "ask_id": "a1"}
    done = trace(start(0, model="human", agent_id=None, transport="human"), ask, end(3600))
    turn = done["turns"][0]
    assert kinds(done) == ["approval"]
    wait = steps(done)[0]
    assert (wait["detail"], wait["status"], wait["seconds"]) == ("Approve the release plan?", "resolved", 3599.9)
    assert (turn["harness"], turn["family"], turn["coverage"]["thinking_label"]) == ("Person", "human", "A person answers this step")
    assert (turn["totals"]["waiting_seconds"], turn["totals"]["model_seconds"]) == (3599.9, 0)
    deciding = trace(start(0, model="human", agent_id=None, transport="human"), ask, live=True, now=T0 + timedelta(minutes=30))
    assert [(s["kind"], s["status"], s["seconds"]) for s in steps(deciding)] == [("approval", "pending", 1799.9)]


def test_an_edge_gate_waits_before_its_target_starts():
    """엣지 게이트(D109)는 대상 노드가 시작하기 전에 묻는다 — 대상이 시작하면 허락된 것이고, 그 턴은 게이트에서 시작한다."""
    result = trace({"event": "approval_required", "node": "agent", "iteration": 1, "ts": ts(5), "prompt": "Ship it?", "edge": "plan->agent"},
                   start(12), out(14, kind="say", text="Shipped."), end(14.1))
    assert kinds(result) == ["approval", "answer"]
    wait, answer = steps(result)
    assert (wait["seconds"], wait["status"], answer["offset"]) == (7.0, "resolved", 7.0)
    assert result["turns"][0]["harness"] == "Claude Code"


def test_a_gate_stamped_before_the_last_closed_wait_starts_where_that_wait_ended():
    """사람 게이트도 승인 요청처럼 이미 닫힌 단계 안에서 시작하지 않는다(`_not_before_closed`) — 거꾸로 찍힌 두 번째 게이트가 앞 대기와 겹쳐
    사람의 시간을 두 번 세지 않게(대기끼리의 겹침이라 모델 시간 겹침 검사로는 드러나지 않는다)."""
    def gate(at, prompt):
        return {"event": "approval_required", "node": "agent", "iteration": 1, "ts": ts(at), "prompt": prompt}

    result = trace(start(0, model="human", transport="human"), gate(0.1, "Approve the plan?"),
                   {"event": "node_state", "node": "agent", "iteration": 1, "ts": ts(5), "state": "running"},
                   gate(3, "Approve the release?"), end(9))
    assert [(s["offset"], s["seconds"], s["status"]) for s in steps(result) if s["kind"] == "approval"] == [
        (0.1, 4.9, "resolved"), (5.0, 4.0, "resolved")]


def test_a_backwards_stamp_is_an_unknown_length_not_zero():
    """끝이 시작보다 앞인 시각(시계가 되돌아갔다)은 0초가 아니라 모름이다(PRD §6.2 — 모르면 null)."""
    result = trace(start(0), out(10, kind="tool", tool="Read", target="a", call_id="c"), out(8, kind="result", call_id="c", ok=True), end(11))
    tool = next(s for s in steps(result) if s["kind"] == "tool")
    assert tool["seconds"] is None and tool["status"] == "ok"


def test_damaged_records_are_skipped_not_raised(tmp_path, monkeypatch):
    """끝없이 겹친 배열 줄 · UTC 로 못 옮기는 시각 · 목록이 아닌 승인 경로 — 손상된 기록 하나가 읽기 전체를 죽이지 않는다(검토 RM10)."""
    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folder = tmp_path / "run_rx"
    folder.mkdir()
    deep = "[" * 100_000 + "]" * 100_000
    lines = [json.dumps(start(0)), deep, json.dumps(out(1, kind="say", text="ok")), json.dumps(end(1.1))]
    (folder / "events.ndjson").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert kinds(turn_trace.run_trace("rx", folder=folder)) == ["answer"]
    odd = trace({"event": "node_start", "node": "agent", "iteration": 1, "ts": "0001-01-01T00:00:00+01:00", "model": "claude-code"})
    assert odd["turns"][0]["started_at"] is None
    assert turn_trace._approval_detail({"action": {"tool": "Bash", "paths": 5, "urls": "x"}}) == "Bash"


@pytest.mark.parametrize("seconds, text", [(59.94, "59.9s"), (59.95, "1m 0s"), (0.05, "0.1s")])
def test_seconds_text_rounds_before_it_picks_the_unit(seconds, text):
    assert turn_trace.seconds_text(seconds) == text


@pytest.mark.parametrize("seconds, text", [(4.6, "+0:04.6"), (0.7, "+0:00.7"), (8.3, "+0:08.3"), (59.96, "+1:00.0"), (-1, "+?")])
def test_offsets_do_not_truncate_float_tenths(seconds, text):
    assert turn_trace._offset_text(seconds) == text


def test_the_pieces_of_one_block_are_one_text():
    """낱말 가운데서 끊긴 조각은 띄우지 않고 잇고, 통째로 다시 온 글은 앞의 것을 간다 — 화면의 접기(`cliTranscript.js`)와 같다. 다른 블록의 생각은 띄운다."""
    grow = {"text_mode": "append"}
    result = trace(start(0), out(1, kind="think", text="The user wants a li", block_id="t1", **grow), out(1.5, kind="think", text="st.", block_id="t1", **grow),
                   out(2, kind="think", text="Two rows.", block_id="t2", **grow), out(3, kind="say", text="I loo", block_id="b1", **grow),
                   out(3.5, kind="say", text="I look first.", block_id="b1", text_mode="replace", block_done=True), out(4, kind="tool", tool="Read", target="a.py", call_id="r"),
                   out(5, kind="result", call_id="r", ok=True, text="x"), out(6, kind="say", text="Done."), end(6.1))
    assert [step["text"] for step in steps(result) if step["kind"] in ("thinking", "message")] == ["The user wants a list. Two rows.", "I look first."]


def test_a_family_that_says_it_has_no_thinking_but_sends_some_is_reported():
    """Kimi Code 는 생각을 쓰지 않는다고 적혀 있지만 어댑터는 think 블록이 오면 읽는다 — 그때는 본 것이 이긴다(출처 칸과 문장이 맞는다, 검토 RM6)."""
    turn = trace(start(0, model="kimi"), out(1, kind="think", text="Plan."), out(2, kind="say", text="ok"), end(2.1))["turns"][0]
    assert turn["coverage"]["thinking"] == "reported" and turn["coverage"]["thinking_label"] == "Thinking as reported by Kimi Code"
    assert turn["steps"][0]["source"] == "reported"


def test_a_failed_turn_keeps_its_last_text_as_a_message():
    result = trace(start(0), out(1, kind="say", text="Trying"), end(2, status="failed"))
    assert kinds(result) == ["message", "finish"] and steps(result)[0]["text"] == "Trying"


def test_a_finish_step_covers_a_slow_teardown():
    result = trace(start(0), out(1, kind="say", text="ok"), end(4))
    assert kinds(result) == ["answer", "finish"] and steps(result)[1]["seconds"] == 3.0


# ── 도는 턴 · 끝나지 않은 턴 ─────────────────────────────────────────────
def test_a_live_turn_has_a_running_call():
    now = T0 + timedelta(seconds=20)
    result = trace(start(0), out(2, kind="tool", tool="Bash", target="sleep 60", call_id="c"), live=True, now=now)
    call = next(s for s in steps(result) if s["kind"] == "tool")
    assert (call["status"], call["ended_at"], call["seconds"]) == ("running", None, 18.0)
    assert result["live"] is True and result["status"] == "running" and result["turns"][0]["status"] == "running"
    assert result["turns"][0]["seconds"] == 20.0 and result["ended_at"] is None


def test_a_live_turn_waiting_on_the_model_has_an_open_model_step():
    now = T0 + timedelta(seconds=30)
    result = trace(start(0), out(2, kind="tool", tool="Read", target="a", call_id="c"), out(3, kind="result", call_id="c", ok=True),
                   live=True, now=now)
    assert kinds(result)[-1] == "model"
    assert (steps(result)[-1]["status"], steps(result)[-1]["seconds"]) == ("running", 27.0)


def test_a_turn_that_never_ended_is_unknown_not_interrupted():
    result = trace(start(0), out(2, kind="tool", tool="Bash", target="x", call_id="c"), live=False)
    turn = result["turns"][0]
    assert turn["status"] == "unknown" and next(s for s in turn["steps"] if s["kind"] == "tool")["status"] == "unknown"


# ── 계열 · 출처 ───────────────────────────────────────────────────────
@pytest.mark.parametrize("model,events,label", [
    ("codex", [out(1, kind="think", text="**Planning**\n\nRead the tests first.")],
     "Thinking summary — raw thinking is not provided by Codex"),
    ("codex", [], "No thinking summary in this turn — raw thinking is not provided by Codex"),
    ("grok-cli", [out(1, kind="think", text="weighing")], "Thinking summary — raw thinking is not provided by Grok Build"),
    ("kimi", [], "Kimi Code does not report its thinking"),
    ("kimi-legacy", [out(1, kind="think", text="Check")], "Thinking as reported by Kimi Code"),
    ("deepseek-api", [out(1, kind="think", text="Let me think")], "Thinking as streamed by DeepSeek API"),
    ("openai-api", [out(1, kind="think", text="Plan")], "Thinking summary — raw thinking is not provided by OpenAI API"),
    ("router", [out(1, kind="think", text="Plan")], "Thinking as reported by OpenRouter"),
    ("router", [], "OpenRouter reported no thinking for this turn"),
    ("kimi-acp", [out(1, kind="think", text="line one"), out(1.1, kind="think", text="line two")], "Thinking as reported by Kimi (ACP)"),
    ("hermes", [], "Hermes does not report its thinking"),
    ("claude-api", [], "Anthropic API does not report its thinking"),
    ("nope", [], "Where this agent's thinking comes from is not known"),
])
def test_the_thinking_label_says_what_this_harness_gave(model, events, label):
    result = trace(start(0, model=model), *events, out(2, kind="say", text="ok"), end(2.1))
    assert result["turns"][0]["coverage"]["thinking_label"] == label


def test_acp_thought_lines_join_into_one_step():
    result = trace(start(0, model="kimi-acp"), out(1, kind="think", text="line one"), out(1.1, kind="think", text="line two"),
                   out(2, kind="say", text="ok"), end(2.1))
    assert steps(result)[0]["text"] == "line one line two" and steps(result)[0]["source"] == "reported"


def test_a_long_thought_keeps_its_paragraphs():
    result = trace(start(0, model="codex"), out(1, kind="think", text="First.\n\nSecond paragraph."), out(2, kind="say", text="ok"), end(2.1))
    assert steps(result)[0]["text"] == "First.\n\nSecond paragraph." and steps(result)[0]["detail"] == "First. Second paragraph."


def test_tools_coverage_notes():
    assert trace(start(0, model="hermes"), out(1, kind="say", text="hi"), end(1.1))["turns"][0]["coverage"]["note"] == \
        "Hermes does not report tool steps"
    pty = trace(start(0, transport="pty"), out(1, kind="pty", text="screen"), end(9))["turns"][0]
    assert pty["coverage"]["note"] == "Terminal turn — Nabla keeps the screen only, not each step"
    assert pty["coverage"]["tools"] == "none" and pty["steps"] == [] and pty["seconds"] == 9.0   # 단계를 지어내지 않는다


def test_a_mock_run_reads_as_the_mock_agent():
    result = build([start(0), out(1, kind="say", text="ok"), end(1.1)], run={"mock_run": True}, entries=ENTRIES, now=T0)
    assert result["turns"][0]["family"] == "mock" and result["turns"][0]["harness"] == "Mock agent"


@pytest.mark.parametrize("name,write,category", [
    ("Read", False, "read"), ("mcp__github__search_code", False, "mcp"), ("github.search", False, "mcp"),
    ("Bash", False, "shell"), ("Edit", True, "edit"), ("Write", True, "write"), ("WebFetch", False, "fetch"),
    ("web_search", False, "web"), ("Task", False, "agent"), ("TodoWrite", False, "todo"), ("frobnicate", False, "other"),
])
def test_tool_categories_match_the_screen_table(name, write, category):
    assert turn_trace.tool_category(name, write=write) == category


def test_mcp_titles_read_server_dot_tool():
    result = trace(start(0), out(1, kind="tool", tool="mcp__github__get_pr", call_id="m"), out(2, kind="result", call_id="m", ok=True),
                   end(2.1))
    assert next(s for s in steps(result) if s["kind"] == "tool")["title"] == "github.get_pr"


# ── 여러 노드 · 노드 거름 ───────────────────────────────────────────────
def test_several_nodes_come_in_start_order_and_can_be_filtered():
    events = [start(0, node="plan"), start(1, node="code", model="codex"), out(2, node="code", kind="say", text="b"),
              out(3, node="plan", kind="say", text="a"), end(4, node="plan"), end(5, node="code")]
    result = trace(*events)
    assert [t["node"] for t in result["turns"]] == ["plan", "code"]
    assert [t["node"] for t in trace(*events, node="code")["turns"]] == ["code"]


def test_old_node_progress_is_read_only_without_node_output():
    old = {"event": "node_progress", "node": "agent", "iteration": 1, "ts": ts(1), "kind": "tool", "tool": "Read", "target": "a"}
    assert kinds(trace(start(0), old, end(2))) == ["start", "tool"]
    both = trace(start(0), out(1, kind="tool", tool="Read", target="a", call_id="c"), {**old, "ts": ts(1.1)}, end(2))
    assert sum(1 for s in steps(both) if s["kind"] == "tool") == 1


# ── 바깥 꼴 · 글 ──────────────────────────────────────────────────────
def test_the_public_form_carries_no_bodies():
    events = [*CLAUDE_TURN[:-2], out(14, kind="tool", tool="Read C:/Users/secret/plan.md", target="C:/Users/secret/plan.md", call_id="z"),
              out(14.5, kind="result", call_id="z", ok=True, text="TOKEN=abc"), out(15, kind="think", text="the key is abc"), end(16)]
    full = trace(*events)
    shown = public(full)
    blob = json.dumps(shown)
    for secret in ("notes.txt", "npm test", "12 passed", "secret", "TOKEN", "the key", "Run the tests"):
        assert secret not in blob
    tool_titles = [s["title"] for s in shown["turns"][0]["steps"] if s["kind"] == "tool"]
    assert tool_titles == ["Read", "Bash", "tool"]                   # 식별자 꼴이 아닌 이름은 `tool`
    think = next(s for s in shown["turns"][0]["steps"] if s["kind"] == "thinking" and s.get("chars"))
    assert think["chars"] == len("the key is abc") and "text" not in think
    assert shown["turns"][0]["steps"][1]["result"] == {"ok": True, "exit_code": None, "lines": 2}


def test_text_lines_are_a_readable_timeline_without_frozen_glyphs():
    lines = text_lines(trace(*CLAUDE_TURN))
    assert lines[0] == "Trace · run None · completed · 15.6s"
    assert any(line.strip().startswith("+0:08.0") and "Bash" in line and "5.0s" in line and line.endswith("slow") for line in lines)
    assert lines[-1].startswith("  Slowest: Bash 5.0s")
    assert not any(line.lstrip().startswith(("▸", "✓", "✗", "↺")) for line in lines)     # 불변식 6 의 CLI 줄과 섞이지 않는다


@pytest.mark.parametrize("seconds,text", [(None, "—"), (0, "0.0s"), (9.24, "9.2s"), (75, "1m 15s"), (4000, "1h 6m")])
def test_seconds_text(seconds, text):
    assert turn_trace.seconds_text(seconds) == text


# ── 파일 · 세션 읽기 ───────────────────────────────────────────────────
def _write_run(folder, events, run=None, tail=""):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "events.ndjson").write_bytes(("".join(json.dumps(e) + "\n" for e in events) + tail).encode("utf-8"))
    if run is not None:
        (folder / "run.json").write_text(json.dumps(run), encoding="utf-8")
    return folder


def test_run_trace_reads_a_finished_run_folder_and_caches_it(tmp_path, monkeypatch):
    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folder = _write_run(tmp_path / "run_r1", CLAUDE_TURN, run={"run_id": "r1", "status": "completed", "chat_session_id": "s1"})
    first = turn_trace.run_trace("r1", folder=folder)
    assert first["run_id"] == "r1" and first["chat_session_id"] == "s1" and first["live"] is False
    assert turn_trace.run_trace("r1", folder=folder) is first             # 끝난 run 은 크기 · 수정 시각으로 쥔다
    _write_run(folder, CLAUDE_TURN + [{"event": "artifact", "ts": ts(16)}], run={"run_id": "r1", "status": "completed"})
    assert turn_trace.run_trace("r1", folder=folder) is not first         # 파일이 바뀌면 다시 접는다


def test_run_trace_sees_a_running_run_and_skips_a_half_written_line(tmp_path, monkeypatch):
    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folder = _write_run(tmp_path / "run_r2", CLAUDE_TURN[:5], tail='{"event": "node_output", "node": "agent", "ki')
    (folder / "live.json").write_text("{}", encoding="utf-8")                  # 도는 run 은 하트비트를 쓴다 — 소유 신원이 없어도 방금 움직였으면 도는 중이다
    result = turn_trace.run_trace("r2", folder=folder, now=T0 + timedelta(seconds=6))
    assert result["live"] is True and result["status"] == "running"       # run.json 도 run_end 도 없다
    assert [s["kind"] for s in result["turns"][0]["steps"]] == ["thinking", "tool", "model"]


def test_run_trace_refuses_bad_ids_and_missing_folders(tmp_path):
    assert turn_trace.run_trace("../etc") is None
    assert turn_trace.run_trace("r3", folder=tmp_path / "nope") is None


def test_run_trace_for_a_connection_is_the_public_form(tmp_path, monkeypatch):
    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folder = _write_run(tmp_path / "run_r4", CLAUDE_TURN, run={"run_id": "r4", "status": "completed"})
    assert "notes.txt" not in json.dumps(turn_trace.run_trace("r4", folder=folder, audience="connection"))


def test_a_run_whose_owner_is_gone_reads_unknown_without_a_server(tmp_path, monkeypatch):
    """`run.json` 없이 소유 프로세스가 죽은 run. 서버 없는 `nabla trace` 와 대화 목록(live 를 모른다)도 HTTP 라우트처럼 unknown 이다 —
    예전에는 파일만 보고 도는 중으로 읽어 시간이 끝없이 늘었다(검토 RM3 · 세 검토자가 같은 것을 짚었다)."""
    from backend import procinfo

    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folder = _write_run(tmp_path / "run_r5", CLAUDE_TURN[:5])
    (folder / "live.json").write_text(json.dumps({"pid": 4242, "pid_started_at": 1.0, "pid_platform": "any"}), encoding="utf-8")
    later = T0 + timedelta(hours=5)
    monkeypatch.setattr(procinfo, "alive", lambda pid, started, platform=None: False)
    gone = turn_trace.run_trace("r5", folder=folder, now=later)
    assert gone["live"] is False and gone["status"] == "unknown" and gone["seconds"] is None
    assert gone["turns"][0]["status"] == "unknown"
    http = turn_trace.run_trace("r5", folder=folder, live=False, now=later)                     # 라우트가 `_run_is_done` 으로 정해 넘기는 값
    assert {k: v for k, v in gone.items() if k != "generated_at"} == {k: v for k, v in http.items() if k != "generated_at"}
    monkeypatch.setattr(procinfo, "alive", lambda pid, started, platform=None: True)
    assert turn_trace.run_trace("r5", folder=folder, now=later)["live"] is True               # 소유 프로세스가 살아 있으면 그대로 도는 중


def test_only_the_owner_audience_gets_bodies(tmp_path, monkeypatch):
    """본문은 `owner` 에만 싣는다 — 모르는 청중 값(대소문자 · 오타 · 새 청중)은 열리지 않고 닫힌다(검토 RM11)."""
    from backend import sessions

    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folder = _write_run(tmp_path / "run_r6", CLAUDE_TURN, run={"run_id": "r6", "status": "completed"})
    assert "notes.txt" in json.dumps(turn_trace.run_trace("r6", folder=folder))
    doc = {"id": "s6", "title": "Private title", "messages": [{"role": "user", "text": "secret question", "id": "q"},
                                                              {"role": "assistant", "text": "a", "run_id": "r6", "reply_to": "q"}]}
    monkeypatch.setattr(sessions, "load_doc", lambda sid: doc if sid == "s6" else None)
    monkeypatch.setattr(turn_trace, "run_folder", lambda run_id: folder if run_id == "r6" else None)
    assert "secret question" in json.dumps(turn_trace.session_trace("s6"))
    for audience in ("connection", "Connection", "bot", ""):
        assert "notes.txt" not in json.dumps(turn_trace.run_trace("r6", folder=folder, audience=audience))
        assert "secret question" not in json.dumps(turn_trace.session_trace("s6", audience=audience))


def test_session_trace_lists_turns_with_their_summaries(tmp_path, monkeypatch):
    from backend import sessions

    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folders = {"ra": _write_run(tmp_path / "run_ra", CLAUDE_TURN, run={"run_id": "ra", "status": "completed"}),
               "rb": _write_run(tmp_path / "run_rb", [start(0, model="codex"), out(1, kind="say", text="x"), end(1.5)],
                                run={"run_id": "rb", "status": "completed"})}
    monkeypatch.setattr(turn_trace, "run_folder", lambda run_id: folders.get(run_id))
    doc = {"id": "s1", "title": "Fix the tests", "messages": [
        {"role": "user", "text": "Run the tests and fix them", "id": "q1", "timestamp": "2026-11-06T03:00:00Z"},
        {"role": "assistant", "text": "All tests pass.", "run_id": "ra", "speaker": "claude", "reply_to": "q1"},
        {"role": "user", "text": "Now say x", "id": "q2"},
        {"role": "assistant", "text": "x", "run_id": "rb", "speaker": "codex"},
        {"role": "user", "text": "And again", "id": "q3"},
        {"role": "assistant", "text": "lost", "run_id": "gone", "speaker": "codex"},
    ]}
    monkeypatch.setattr(sessions, "load_doc", lambda sid: doc if sid == "s1" else None)
    result = turn_trace.session_trace("s1")
    assert [r["turn"] for r in result["turns"]] == [1, 2, 3] and result["before"] is None and result["title"] == "Fix the tests"
    first, second, missing = result["turns"]
    assert (first["run_id"], first["question"], first["asked_at"], first["harness"]) == \
        ("ra", "Run the tests and fix them", "2026-11-06T03:00:00Z", "Claude Code")
    assert first["slowest"][0] == {"title": "Bash", "detail": "npm test", "kind": "tool", "seconds": 5.0}
    assert first["totals"]["tools"] == 2 and second["harness"] == "Codex"
    assert missing["status"] == "missing" and missing["totals"] is None
    page = turn_trace.session_trace("s1", limit=1)
    assert [r["turn"] for r in page["turns"]] == [3] and page["before"] == 3
    older = turn_trace.session_trace("s1", limit=1, before=page["before"])
    assert [r["turn"] for r in older["turns"]] == [2] and older["before"] == 2
    shown = turn_trace.session_trace("s1", audience="connection")
    assert "Run the tests" not in json.dumps(shown) and "npm test" not in json.dumps(shown) and "title" not in shown
    assert turn_trace.session_trace("nope") is None
    lines = session_lines(result)
    assert lines[0] == "Trace · chat s1 · Fix the tests" and "#1   run ra" in lines[1]


# ── 화면 시험의 가짜 trace — Playwright 가 이 파일을 그대로 돌려준다. 손으로 쓰지 않고 이 읽기 모델의 출력이다 ──────────────
#   다시 짓기: python -m pytest tests/model/test_turn_trace.py -k screen_fixture --golden-update
def _screen_cases():
    approval = {"id": "ap1", "state": "pending", "action": {"tool": "Bash", "command": "rm -rf build"}}
    claude = [
        {"event": "run_start", "ts": ts(0), "run_id": "chips-run-1"},
        start(0),
        {"event": "node_commands", "node": "agent", "iteration": 1, "ts": ts(1.2), "commands": ["compact"]},
        out(4.1, kind="think", text=""),
        out(4.1, kind="tool", tool="Read", target="src/load.js", call_id="1:c1"),
        out(4.3, kind="result", call_id="1:c1", ok=True, lines=48,
            text="import { readFile } from 'node:fs/promises'\nexport async function loadConfig(path) {"),
        out(4.3, kind="tool", tool="Grep", target="loadConfig", call_id="1:c2"),
        out(4.6, kind="result", call_id="1:c2", ok=True, lines=3, text="src/load.js:2\nsrc/app.js:5\ntest/load.test.js:3"),
        out(9.0, kind="tool", tool="Bash", target="npm test", desc="Run the tests", call_id="1:c3"),
        out(21.5, kind="result", call_id="1:c3", ok=False, exit_code=1, lines=24,
            text="  11 passing\n  1 failing\n\n  1) loads the config\n     Error: ENOENT: no such file, open 'config.json'"),
        out(24.0, kind="think", text=""),
        out(24.0, kind="write", tool="Edit", target="src/load.js", call_id="1:c4", added=3, removed=1),
        out(24.2, kind="result", call_id="1:c4", ok=True, lines=1, text="The file src/load.js has been updated."),
        out(26.0, kind="tool", tool="Bash", target="npm test", desc="Run the tests again", call_id="1:c5"),
        out(34.1, kind="result", call_id="1:c5", ok=True, exit_code=0, lines=1, text="  12 passing"),
        out(36.0, kind="say", text="Fixed the config path in `src/load.js`; all 12 tests pass.\n\n"),
        end(36.4),
        {"event": "run_end", "ts": ts(36.5), "status": "completed"},
    ]
    codex = [
        start(0, model="codex"),
        out(3.0, kind="think", text="**Planning the fix**\n\nI'll run the failing test first, then read the loader."),
        out(3.0, kind="tool", tool="shell", target="pytest -q tests/test_load.py", call_id="1:i1"),
        out(7.5, kind="result", call_id="1:i1", ok=False, exit_code=1, lines=2, text="F\n1 failed in 0.4s"),
        out(10.0, kind="think", text="**Patching the loader**\n\nThe path is relative to the working folder; resolve it from the module."),
        out(10.0, kind="write", tool="patch", target="src/load.py", call_id="1:i2", added=4, removed=2),
        out(10.3, kind="result", call_id="1:i2", ok=True),
        out(10.4, kind="tool", tool="shell", target="pytest -q", call_id="1:i3"),
        out(18.0, kind="result", call_id="1:i3", ok=True, exit_code=0, lines=1, text="14 passed in 2.1s"),
        out(19.0, kind="say", text="Resolved the config path from the module; 14 tests pass.\n\n"),
        end(19.3),
    ]
    waits = [
        start(0),
        out(2.0, kind="tool", tool="Bash", target="rm -rf build", desc="Remove the old build", call_id="1:c1"),
        {"event": "permission_required", "node": "agent", "iteration": 1, "ts": ts(2.1), "approval": approval},
        {"event": "permission_resolved", "node": "agent", "iteration": 1, "ts": ts(47.1), "approval": {**approval, "state": "allowed"}},
        out(48.0, kind="result", call_id="1:c1", ok=True, exit_code=0, lines=0, text=""),
        out(49.0, kind="say", text="Removed the old build folder.\n\n"),
        end(49.2),
    ]
    deepseek = [
        start(0, model="deepseek-api"),
        out(5.2, kind="think", text="The user asks when 2.4 shipped. The changelog says 2.4.0 on 14 October; "
            "2.4.1 was a patch two days later. Answer with the minor release."),
        out(5.4, kind="text", text="Version 2.4 shipped "), out(5.7, kind="text", text="on 14 October."),
        end(5.9),
    ]
    hermes = [start(0, model="hermes"), out(1.5, kind="say", text="Here is the summary.\n\n"), end(1.8)]
    team = [
        {"event": "run_start", "ts": ts(0), "run_id": "chips-run-1"},
        start(0, node="plan"),
        out(2.5, node="plan", kind="say", text="1. Reproduce the failure. 2. Fix the loader.\n\n"),
        end(2.8, node="plan"),
        start(3.0, node="code", model="codex"),
        out(4.0, node="code", kind="think", text="Run the failing test first."),
        out(4.0, node="code", kind="tool", tool="shell", target="pytest -q", call_id="2:i1"),
        out(9.5, node="code", kind="result", call_id="2:i1", ok=True, exit_code=0, lines=1, text="14 passed"),
        out(10.0, node="code", kind="say", text="Fixed.\n\n"),
        end(10.2, node="code"),
        {"event": "run_end", "ts": ts(10.3), "status": "completed"},
    ]
    done = T0 + timedelta(seconds=60)
    return {
        "claude_live": build(claude[:9], entries=ENTRIES, live=True, now=T0 + timedelta(seconds=15), run_id="chips-run-1"),
        "claude_done": build(claude, run={"status": "completed"}, entries=ENTRIES, now=done, run_id="chips-run-1"),
        "codex_done": build(codex, run={"status": "completed"}, entries=ENTRIES, now=done, run_id="chips-run-1"),
        "approval_done": build(waits, run={"status": "completed"}, entries=ENTRIES, now=done, run_id="chips-run-1"),
        "deepseek_done": build(deepseek, run={"status": "completed"}, entries=ENTRIES, now=done, run_id="chips-run-1"),
        "hermes_done": build(hermes, run={"status": "completed"}, entries=ENTRIES, now=done, run_id="chips-run-1"),
        "team_done": build(team, run={"status": "completed"}, entries=ENTRIES, now=done, run_id="chips-run-1"),
    }


def test_the_screen_fixture_is_this_read_models_output(pytestconfig):
    from _paths import REPO_ROOT

    fixture = REPO_ROOT / "frontend" / "tests" / "fixtures" / "chat-trace.json"
    cases = json.loads(json.dumps(_screen_cases()))
    if pytestconfig.getoption("--golden-update", default=False):
        fixture.write_bytes((json.dumps(cases, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    assert json.loads(fixture.read_text(encoding="utf-8")) == cases, "re-run with --golden-update after changing the read model"
    done = cases["claude_done"]["turns"][0]
    assert [s["kind"] for s in done["steps"]] == ["start", "thinking", "tool", "tool", "model", "tool", "thinking", "tool",
                                                  "model", "tool", "answer"]
    by_id = {s["id"]: s for s in done["steps"]}
    assert [(by_id[i]["title"], by_id[i]["seconds"]) for i in done["slowest"]] == [("Bash", 12.5), ("Bash", 8.1), ("Model working", 4.4)]


def test_incremental_trace_reuses_closed_steps_and_handles_partial_lines_reset_and_finish(tmp_path, monkeypatch):
    monkeypatch.setattr(turn_trace, "_entries", lambda: ENTRIES)
    folder = _write_run(tmp_path / "run_inc", CLAUDE_TURN[:5])
    path = folder / "events.ndjson"
    next_line = json.dumps(CLAUDE_TURN[5]).encode() + b"\n"
    with path.open("ab") as stream:
        stream.write(next_line[:10])
    calls, steps = [], []
    feed, render = turn_trace._Fold.feed, turn_trace._step_out

    def count(fold, event):
        calls.append(event)
        return feed(fold, event)

    def step(data, *args, **kwargs):
        steps.append(data["kind"])
        return render(data, *args, **kwargs)

    now = T0 + timedelta(seconds=8)
    expected = turn_trace.build(CLAUDE_TURN[:6], entries=ENTRIES, run_id="inc", live=True, now=now)
    monkeypatch.setattr(turn_trace._Fold, "feed", count)
    monkeypatch.setattr(turn_trace, "_step_out", step)
    turn_trace.run_trace("inc", folder=folder, live=True, now=now)
    steps.clear()
    turn_trace.run_trace("inc", folder=folder, live=True, now=now)
    assert len(calls) == 5 and "thinking" not in steps
    with path.open("ab") as stream:
        stream.write(next_line[10:])
    assert turn_trace.run_trace("inc", folder=folder, live=True, now=now) == expected
    assert len(calls) == 6
    with path.open("ab") as stream:
        for event in CLAUDE_TURN[6:]:
            stream.write(json.dumps(event).encode() + b"\n")
    final = turn_trace.run_trace("inc", folder=folder, live=False, now=now)
    assert len(calls) == len(CLAUDE_TURN)
    assert final == turn_trace.build(CLAUDE_TURN, entries=ENTRIES, run_id="inc", now=now)
    turn_trace.run_trace("inc", folder=folder, live=True, now=now)
    _write_run(folder, [{"event": "run_start", "ts": ts(0)}])
    assert turn_trace.run_trace("inc", folder=folder, live=True, now=now)["turns"] == []


# ── 하위 에이전트(D765) ───────────────────────────────────────────────

def test_a_subagents_calls_point_at_the_call_that_started_it():
    result = trace(
        start(0),
        out(1, kind="tool", tool="Agent", target="Look for the config loader", desc="Find the loader", agent="Explore", call_id="1:task"),
        out(2, kind="tool", tool="Grep", target="load_config", call_id="1:grep", parent_id="1:task"),
        out(3, kind="result", call_id="1:grep", ok=True, lines=4, parent_id="1:task"),
        out(4, kind="tool", tool="Read", target="a.py", call_id="1:read"),
        out(5, kind="result", call_id="1:read", ok=True),
        out(6, kind="result", call_id="1:task", ok=True, text="found it"),
        out(6, kind="tool", tool="Read", target="b.py", call_id="1:lost", parent_id="1:gone"),
        end(7))
    tools = {step["target"]: step for step in steps(result) if step["kind"] == "tool"}
    task = tools["Look for the config loader"]
    assert (task["agent"], task["category"], task["desc"]) == ("Explore", "agent", "Find the loader")
    assert tools["load_config"]["parent"] == task["id"] and "parent" not in tools["a.py"]
    assert "parent" not in tools["b.py"]                    # 띄운 호출이 기록에 없으면 지어내지 않는다
    assert all("agent" not in step for step in steps(public(result)))
