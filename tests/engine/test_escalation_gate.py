"""사람 에스컬레이션 게이트(Human Escalation Gate) — 조건 재시도 루프의 연속 검증 실패 개입.

- 정책 꺼짐(기본): 기존 D15 무제한 조건 반복 계약이 그대로 유지된다(3회 초과도 멈추지 않고 해결될 때까지 돈다).
- 정책 켜짐(`edge.escalation = {"enabled": True, "max_consecutive_failures": N}`):
  - 연속 N회 검증 실패 시 실행을 끝내지 않고 사람 결정 대기(`waiting` · `awaiting_input` · `approval_required` `kind="escalation"`)로 전환.
  - 카드 payload 에 마지막 판정(`last_verdict` · `last_evaluation`), 시도 횟수(`attempts` · `consecutive_failures` · `threshold`), 미해결 항목(`unresolved_issues`)이 담긴다.
  - 세 선택지:
    1. `resume`: 연속 실패 카운터를 초기화하고 같은 방향으로 루프를 이어 간다.
    2. `redirect`: 새 방향 지시를 신뢰 구역(`[사람의 방향 전환 지시]`)으로 작업 노드에 주입하고 루프를 이어 간다.
    3. `stop`: 미해결(`escalated=True`)을 기록하고 `status="stopped"` 로 깔끔히 종료한다.
  - 체크포인트 재개(`resume_from`): 에스컬레이션 대기 중 멈춘 run 을 재개하면 모델 호출을 더 태우지 않고 같은 에스컬레이션 게이트를 다시 연다.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import edge, events_of, make_runner, node, run, team

VERIFIER_SCHEMA = {"verdict": "pass|fail", "feedback": "str", "failed_items": "list"}


def _fail(note: str, items: list[str] | None = None) -> str:
    return json.dumps({
        "verdict": "fail",
        "feedback": note,
        "failed_items": items if items is not None else [f"Unresolved: {note}"],
    })


def _pass(note: str = "all checks passed") -> str:
    return json.dumps({"verdict": "pass", "feedback": note, "failed_items": []})


def _fix_verify(**loop_extra) -> dict:
    return team(
        [
            node("fixer", role={"title": "Fixer"}),
            node(
                "verifier",
                role={"title": "Verifier"},
                output_contract="structured_json",
                output_schema=dict(VERIFIER_SCHEMA),
            ),
        ],
        [
            edge("fixer", "verifier"),
            edge("verifier", "fixer", condition="output.verdict != 'pass'", **loop_extra),
        ],
        "fixer",
    )


def _prompts(out: dict, nid: str) -> list[str]:
    return [e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid]


# ── 1. 정책 꺼짐(기본): D15 무제한 반복 계약 보존 ─────────────────────────────
def test_policy_off_by_default_preserves_d15_unlimited_conditional_loop(tmp_path):
    """에스컬레이션 정책이 생략되면 기본 꺼짐이고, max_iterations 없는 조건 루프는 3회를 넘어 해결될 때까지 돈다(D15)."""
    scripted = {
        "fixer": [f"attempt-{i}" for i in range(1, 7)],
        "verifier": [_fail(f"err-{i}") for i in range(1, 6)] + [_pass()],
    }
    out, r = run(_fix_verify(), tmp_path / "default_off", factory=lambda e: MockAdapter(e, scripted=scripted))
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 5
    assert not [ev for ev in events_of(r) if ev["event"] == "approval_required"]


def test_policy_explicitly_disabled_preserves_d15_unlimited_conditional_loop(tmp_path):
    """escalation.enabled=False 면 임계값을 적어도 에스컬레이션이 발동하지 않고 D15 무제한 반복이 유지된다."""
    scripted = {
        "fixer": [f"draft-{i}" for i in range(1, 7)],
        "verifier": [_fail(f"gap-{i}") for i in range(1, 6)] + [_pass()],
    }
    struct = _fix_verify(escalation={"enabled": False, "max_consecutive_failures": 2})
    out, r = run(struct, tmp_path / "explicit_off", factory=lambda e: MockAdapter(e, scripted=scripted))
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 5
    assert not [ev for ev in events_of(r) if ev["event"] == "approval_required"]


# ── 2. 임계값 및 카드 내용 검증 ───────────────────────────────────────────────
def test_does_not_escalate_when_attempt_n_passes(tmp_path):
    """초기 판정을 포함한 N번째 검증이 통과하면 에스컬레이션 없이 정상 완료한다."""
    scripted = {
        "fixer": ["v0", "v1", "v2"],
        "verifier": [_fail("init"), _fail("try1"), _pass("fixed on attempt 3")],
    }
    struct = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 3})
    out, r = run(struct, tmp_path / "pass_on_3", factory=lambda e: MockAdapter(e, scripted=scripted))
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 2
    assert not [ev for ev in events_of(r) if ev["event"] == "approval_required"]


def test_escalation_fires_at_threshold_with_expected_card_payload_and_resume_continues(tmp_path):
    """연속 3회 실패 후 에스컬레이션 카드가 올라오고, Resume 을 고르면 루프가 이어져 4회차에 통과한다."""
    scripted = {
        "fixer": ["v0", "v1", "v2", "v3"],
        "verifier": [
            _fail("initial failure", ["test_auth failed"]),
            _fail("retry 1 failure", ["test_auth failed"]),
            _fail("retry 2 failure", ["test_timeout failed", "lint error in worker.py"]),
            _pass("resolved after resume"),
        ],
    }
    struct = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 3})
    seen_asks: list[dict] = []

    def on_event(kind: str, data: dict) -> None:
        if kind == "approval_required" and data.get("kind") == "escalation":
            seen_asks.append(dict(data))
            runner.resolve_human(data["node"], True, "", ask_id=data["ask_id"], action="resume")

    runner = make_runner(
        struct, tmp_path / "runs",
        query="fix the bug",
        factory=lambda e: MockAdapter(e, scripted=scripted),
        event_cb=on_event,
    )
    out = asyncio.run(runner.run())
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 3
    assert len(seen_asks) == 1
    esc = seen_asks[0]["escalation"]
    assert esc["edge"] == "verifier->fixer"
    assert esc["checker"] == "verifier"
    assert esc["target"] == "fixer"
    assert esc["attempts"] == 3
    assert esc["consecutive_failures"] == 3
    assert esc["threshold"] == 3
    assert esc["last_verdict"] == "fail"
    assert "retry 2 failure" in esc["last_evaluation"]
    assert esc["unresolved_issues"] == ["test_timeout failed", "lint error in worker.py"]
    resolved = [ev for ev in events_of(runner) if ev["event"] == "escalation_resolved"]
    assert len(resolved) == 1 and resolved[0]["action"] == "resume"


def test_custom_threshold_and_second_escalation_window_after_resume(tmp_path):
    """임계값 2일 때 2회 실패에서 1차 에스컬레이션, Resume 뒤 다시 2회 실패하면 2차 에스컬레이션이 뜬다."""
    scripted = {
        "fixer": [f"v{i}" for i in range(6)],
        "verifier": [_fail(f"f{i}", [f"issue-{i}"]) for i in range(5)] + [_pass()],
    }
    struct = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 2})
    seen_asks: list[dict] = []

    def on_event(kind: str, data: dict) -> None:
        if kind == "approval_required" and data.get("kind") == "escalation":
            seen_asks.append(dict(data))
            runner.resolve_human(data["node"], True, "", ask_id=data["ask_id"], action="resume")

    runner = make_runner(
        struct, tmp_path / "runs",
        query="fix",
        factory=lambda e: MockAdapter(e, scripted=scripted),
        event_cb=on_event,
    )
    out = asyncio.run(runner.run())
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 5
    assert [a["escalation"]["attempts"] for a in seen_asks] == [2, 4]
    assert [a["escalation"]["consecutive_failures"] for a in seen_asks] == [2, 2]


def test_resume_extends_max_iterations_when_cap_matches_threshold(tmp_path):
    """상한에 닿은 검증이 임계값에 닿으면 Resume 으로 다음 창만큼 이어서 돈다."""
    scripted = {
        "fixer": ["v0", "v1", "v2", "v3"],
        "verifier": [_fail("f0"), _fail("f1"), _fail("f2"), _pass("ok")],
    }
    struct = _fix_verify(max_iterations=2, escalation={"enabled": True, "max_consecutive_failures": 3})

    def on_event(kind: str, data: dict) -> None:
        if kind == "approval_required" and data.get("kind") == "escalation":
            runner.resolve_human(data["node"], True, "", ask_id=data["ask_id"], action="resume")

    runner = make_runner(
        struct, tmp_path / "runs",
        query="fix",
        factory=lambda e: MockAdapter(e, scripted=scripted),
        event_cb=on_event,
    )
    out = asyncio.run(runner.run())
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 3


# ── 3. Change direction (Redirect) ───────────────────────────────────────────
def test_redirect_injects_human_direction_into_next_rework_attempt(tmp_path):
    """Change direction(redirect) 을 고르면 사람의 새 방향 지시가 다음 작업자 프롬프트에 실리고 통과 시 완료된다."""
    scripted = {
        "fixer": ["v0", "v1", "v2-redirected"],
        "verifier": [_fail("f0"), _fail("f1", ["retry loop still leaks"]), _pass("clean")],
    }
    struct = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 2})
    guidance = "Use an explicit monotonic deadline instead of retrying inside the lock."

    def on_event(kind: str, data: dict) -> None:
        if kind == "approval_required" and data.get("kind") == "escalation":
            runner.resolve_human(data["node"], True, guidance, ask_id=data["ask_id"], action="redirect")

    runner = make_runner(
        struct, tmp_path / "runs",
        query="fix lock timeout",
        factory=lambda e: MockAdapter(e, scripted=scripted),
        event_cb=on_event,
    )
    out = asyncio.run(runner.run())
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 2
    fixer_prompts = _prompts(out, "fixer")
    assert len(fixer_prompts) == 3
    assert "[사람의 방향 전환 지시]" not in fixer_prompts[1]
    assert "[사람의 방향 전환 지시]" in fixer_prompts[2]
    assert guidance in fixer_prompts[2]
    resolved = [ev for ev in events_of(runner) if ev["event"] == "escalation_resolved"]
    assert len(resolved) == 1 and resolved[0]["action"] == "redirect"


# ── 4. Stop ──────────────────────────────────────────────────────────────────
def test_stop_decision_halts_run_cleanly_and_records_unresolved_escalation(tmp_path):
    """Stop 을 고르면 추가 호출 없이 status='stopped' 로 끝나고 outcome.unresolved 에 에스컬레이션 흔적이 남는다."""
    scripted = {
        "fixer": ["v0", "v1", "v2", "SHOULD_NOT_RUN"],
        "verifier": [
            _fail("init"),
            _fail("fail 1", ["missing null guard", "test_edge failed"]),
            _pass("should not run"),
        ],
    }
    struct = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 2})

    def on_event(kind: str, data: dict) -> None:
        if kind == "approval_required" and data.get("kind") == "escalation":
            runner.resolve_human(data["node"], False, "Will fix manually", ask_id=data["ask_id"], action="stop")

    runner = make_runner(
        struct, tmp_path / "runs",
        query="fix",
        factory=lambda e: MockAdapter(e, scripted=scripted),
        event_cb=on_event,
    )
    out = asyncio.run(runner.run())
    assert out["status"] == "stopped"
    assert out["loop_counts"]["verifier->fixer"] == 1
    assert len([e for e in out["node_executions"] if e["node"] == "fixer"]) == 2
    assert out["node_states"]["verifier"]["state"] == "stopped"
    assert len(out["outcome"]["unresolved"]) == 1
    unresolved = out["outcome"]["unresolved"][0]
    assert unresolved["escalated"] is True
    assert unresolved["edge"] == "verifier->fixer"
    assert unresolved["iterations"] == 1
    assert unresolved["failed_items"] == ["missing null guard", "test_edge failed"]
    resolved = [ev for ev in events_of(runner) if ev["event"] == "escalation_resolved"]
    assert len(resolved) == 1 and resolved[0]["action"] == "stop"


# ── 5. 체크포인트 재개 일관성 ─────────────────────────────────────────────────
def test_checkpoint_resume_reopens_escalation_without_burning_extra_model_calls(tmp_path):
    """에스컬레이션 대기 중 멈춘 run 을 재개하면 앞 호출을 다시 돌리지 않고 곧바로 에스컬레이션 게이트를 다시 연다."""
    scripted_first = {
        "fixer": ["v0", "v1", "v2"],
        "verifier": [_fail("init"), _fail("f1"), _fail("f2", ["still failing"])],
    }
    struct = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 2})
    # CLI 기본 정책(stop)으로 에스컬레이션 지점에서 멈춘다
    r1 = make_runner(
        struct, tmp_path / "runs",
        query="fix",
        factory=lambda e: MockAdapter(e, scripted=scripted_first),
        human_policy="stop",
    )
    out1 = asyncio.run(r1.run())
    assert out1["status"] == "stopped"
    assert out1["loop_counts"]["verifier->fixer"] == 1
    assert out1["escalation_failures"]["verifier->fixer"] == 2

    # 이제 재개하면 추가 모델 호출 없이 즉시 에스컬레이션이 열리고, redirect 뒤 1회차에 통과한다
    scripted_second = {
        "fixer": ["v3-fixed"],
        "verifier": [_pass("fixed after checkpoint resume")],
    }
    seen_on_resume: list[dict] = []

    def on_resume_event(kind: str, data: dict) -> None:
        if kind == "approval_required" and data.get("kind") == "escalation":
            seen_on_resume.append(dict(data))
            r2.resolve_human(data["node"], True, "Try approach B", ask_id=data["ask_id"], action="redirect")

    r2 = make_runner(
        struct, tmp_path / "runs",
        query="fix",
        factory=lambda e: MockAdapter(e, scripted=scripted_second),
        resume_from=out1,
        event_cb=on_resume_event,
    )
    out2 = asyncio.run(r2.run())
    assert out2["status"] == "completed"
    assert len(seen_on_resume) == 1
    assert seen_on_resume[0]["escalation"]["attempts"] == 2
    assert seen_on_resume[0]["escalation"]["consecutive_failures"] == 2
    # 재개 후 fixer 1번 + verifier 1번 = 딱 2번만 새 호출이 발생했다
    assert out2["totals"]["calls"] == 2
    assert out2["loop_counts"]["verifier->fixer"] == 2
    assert "Try approach B" in _prompts(out2, "fixer")[0]
    assert "escalation_failures" not in out2


class _ProcessLost(BaseException):
    """run() 의 정상 종결 기록을 건너뛰는 강제 종료 대역."""


def _recover_lost(runner, monkeypatch):
    from backend import run_recovery

    assert not (runner.run_dir / "run.json").exists()
    monkeypatch.setattr(run_recovery, "owner_alive", lambda _: False)
    recovered = run_recovery.recover(runner.run_dir)
    assert recovered is not None and recovered["outcome"]["interrupted"]
    return recovered


def test_process_loss_while_waiting_recovers_same_gate(tmp_path, monkeypatch):
    from backend import run_recovery

    structure = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 2})
    asks = []

    def die(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            asks.append(data["escalation"])
            raise _ProcessLost()

    r1 = make_runner(structure, tmp_path, event_cb=die, factory=lambda e: MockAdapter(e, scripted={
        "fixer": ["v0", "v1", "v2"], "verifier": [_fail("f0"), _fail("f1"), _fail("f2")],
    }))
    run_recovery.write_launch(r1, kind="server")
    with pytest.raises(_ProcessLost):
        asyncio.run(r1.run())
    recovered = _recover_lost(r1, monkeypatch)
    assert recovered["escalation_failures"]["verifier->fixer"] == 2

    def answer(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            assert data["escalation"] == asks[0]
            assert r2.call_count == 0
            r2.resolve_human(data["node"], True, "", ask_id=data["ask_id"], action="resume")

    r2 = make_runner(structure, tmp_path, resume_from=recovered, event_cb=answer,
                     factory=lambda e: MockAdapter(e, scripted={"fixer": ["fixed"], "verifier": [_pass()]}))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert out["status"] == "completed" and out["totals"]["calls"] == 2


@pytest.mark.parametrize("interrupt_at", ["answered", "escalation_resolved", "done", "loop", "node_start", "node_end"])
@pytest.mark.parametrize("crash", [False, True])
@pytest.mark.parametrize("action", ["resume", "redirect"])
def test_decision_checkpoint_survives_interruption(tmp_path, monkeypatch, interrupt_at, crash, action):
    from backend import run_recovery

    # 초기 판정을 포함해 3회 실패 = 재작업 2회, 상한과 동시에 게이트에 닿는다.
    structure = _fix_verify(max_iterations=2, escalation={"enabled": True, "max_consecutive_failures": 3})
    direction = "Try a different design." if action == "redirect" else ""
    answered = False
    error = _ProcessLost if crash else asyncio.CancelledError

    def interrupt(kind, data):
        nonlocal answered
        if kind == "approval_required" and data.get("kind") == "escalation":
            r1.resolve_human(data["node"], True, direction, ask_id=data["ask_id"], action=action)
            answered = True
            if interrupt_at == "answered":
                raise error()
        elif answered and (kind == interrupt_at or (interrupt_at == "done" and kind == "node_state"
                                                     and data.get("state") == "done")):
            raise error()

    r1 = make_runner(structure, tmp_path, event_cb=interrupt, factory=lambda e: MockAdapter(e, scripted={
        "fixer": ["v0", "v1", "v2", "v3"], "verifier": [_fail("f0"), _fail("f1"), _fail("f2"), _pass()],
    }))
    run_recovery.write_launch(r1, kind="server")
    with pytest.raises(error):
        asyncio.run(r1.run())
    prev = _recover_lost(r1, monkeypatch) if crash else json.loads((r1.run_dir / "run.json").read_text(encoding="utf-8"))
    checkpoint = prev["escalation_checkpoint"]
    state = checkpoint["states"]["verifier->fixer"]
    assert state["phase"] == "round" and state["resolved"]["action"] == action
    assert state["effective_maxit"] == 5 and state["human_direction"] == (direction or None)
    assert checkpoint["loop_counts"]["verifier->fixer"] == 3
    assert not checkpoint["escalation_failures"]

    def no_second_ask(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            pytest.fail("already-answered escalation reopened")

    # 예약 회차 뒤에도 원래 상한을 넘겨 재작업할 수 있어야 확장 예산이 실제로 복구된 것이다.
    r2 = make_runner(structure, tmp_path, resume_from=prev, event_cb=no_second_ask,
                     factory=lambda e: MockAdapter(e, scripted={
                         "fixer": ["new draft", "fixed"], "verifier": [_fail("still failing"), _pass()],
                     }))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert out["status"] == "completed"
    assert out["loop_counts"]["verifier->fixer"] == 4
    assert out["totals"]["calls"] == 4
    if action == "redirect":
        assert direction in _prompts(out, "fixer")[0]
        assert "[사람의 방향 전환 지시]" not in _prompts(out, "fixer")[1]
    else:
        assert "[사람의 방향 전환 지시]" not in _prompts(out, "fixer")[0]


def test_recovered_stop_is_not_a_pending_gate(tmp_path, monkeypatch):
    from backend import run_recovery

    structure = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 1})

    def stop_then_die(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            r1.resolve_human(data["node"], False, "", ask_id=data["ask_id"], action="stop")
            raise _ProcessLost()

    r1 = make_runner(structure, tmp_path, event_cb=stop_then_die, factory=lambda e: MockAdapter(e, scripted={
        "fixer": ["v0"], "verifier": [_fail("f0")],
    }))
    run_recovery.write_launch(r1, kind="server")
    with pytest.raises(_ProcessLost):
        asyncio.run(r1.run())
    prev = _recover_lost(r1, monkeypatch)
    assert prev["outcome"]["stopped_by_user"] is True
    assert prev["outcome"]["unresolved"][0]["escalated"] is True
    assert not prev.get("escalation_failures")

    def no_ask(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            pytest.fail("Stop decision was already resolved")

    r2 = make_runner(structure, tmp_path, resume_from=prev, event_cb=no_ask,
                     factory=lambda e: MockAdapter(e, scripted={"fixer": ["fixed"], "verifier": [_pass()]}))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert out["status"] == "completed" and out["totals"]["calls"] == 2


def test_recovery_before_threshold_keeps_consecutive_failures(tmp_path, monkeypatch):
    from backend import run_recovery

    structure = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 3})

    def die(kind, data):
        if kind == "loop" and data.get("iteration") == 2:
            raise _ProcessLost()

    r1 = make_runner(structure, tmp_path, event_cb=die, factory=lambda e: MockAdapter(e, scripted={
        "fixer": ["v0", "v1"], "verifier": [_fail("f0"), _fail("f1")],
    }))
    run_recovery.write_launch(r1, kind="server")
    with pytest.raises(_ProcessLost):
        asyncio.run(r1.run())
    prev = _recover_lost(r1, monkeypatch)
    assert prev["escalation_failures"]["verifier->fixer"] == 2

    def stop(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            assert data["escalation"]["consecutive_failures"] == 3
            assert data["escalation"]["attempts"] == 3
            assert r2.call_count == 2
            r2.resolve_human(data["node"], False, "", ask_id=data["ask_id"], action="stop")

    r2 = make_runner(structure, tmp_path, resume_from=prev, event_cb=stop,
                     factory=lambda e: MockAdapter(e, scripted={"fixer": ["v2"], "verifier": [_fail("f2")]}))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert out["outcome"]["stopped_by_user"] is True
    assert out["loop_counts"]["verifier->fixer"] == 2


def test_recovery_preserves_nested_gate_inside_reserved_outer_round(tmp_path, monkeypatch):
    from backend import run_recovery

    structure = team(
        [node("worker"), node("inner", output_contract="structured_json", output_schema=VERIFIER_SCHEMA),
         node("outer", output_contract="structured_json", output_schema=VERIFIER_SCHEMA)],
        [edge("worker", "inner"), edge("inner", "outer"),
         edge("inner", "worker", condition="output.verdict != 'pass'",
              escalation={"enabled": True, "max_consecutive_failures": 1}),
         edge("outer", "worker", condition="output.verdict != 'pass'",
              escalation={"enabled": True, "max_consecutive_failures": 3})],
        "outer",
    )
    seen = []

    def die(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            seen.append(data["escalation"])
            raise _ProcessLost()

    r1 = make_runner(structure, tmp_path, event_cb=die, factory=lambda e: MockAdapter(e, scripted={
        "worker": ["v0", "v1"], "inner": [_pass(), _fail("new defect")], "outer": [_fail("outer defect")],
    }))
    run_recovery.write_launch(r1, kind="server")
    with pytest.raises(_ProcessLost):
        asyncio.run(r1.run())
    prev = _recover_lost(r1, monkeypatch)
    assert seen[0]["edge"] == "inner->worker"
    reopened = []

    def answer(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            reopened.append(data["escalation"])
            assert r2.call_count == 0
            r2.resolve_human(data["node"], True, "Fix new defect", ask_id=data["ask_id"], action="redirect")

    r2 = make_runner(structure, tmp_path, resume_from=prev, event_cb=answer, factory=lambda e: MockAdapter(e, scripted={
        "worker": ["fixed"], "inner": [_pass()], "outer": [_pass()],
    }))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert reopened == seen
    assert out["status"] == "completed" and out["totals"]["calls"] == 3
    assert out["loop_counts"] == {"outer->worker": 1, "inner->worker": 1}
    assert "Fix new defect" in _prompts(out, "worker")[0]


def _parallel_verify():
    return team(
        [node("a"), node("b"), node("va", output_contract="structured_json", output_schema=VERIFIER_SCHEMA),
         node("vb", output_contract="structured_json", output_schema=VERIFIER_SCHEMA)],
        [edge("a", "va"), edge("b", "vb"),
         *[edge(v, w, condition="output.verdict != 'pass'", escalation={"enabled": True, "max_consecutive_failures": 2})
           for v, w in [("va", "a"), ("vb", "b")]]],
        "va", groups=[{"id": "verifiers", "nodes": ["va", "vb"], "rounds": 1}],
    )


def test_stop_one_of_two_parallel_escalations_wakes_sibling(tmp_path):
    structure = _parallel_verify()
    asks = []

    def on_event(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            asks.append(data)
            if len(asks) == 2:
                first = asks[0]
                runner.resolve_human(first["node"], False, "stop", ask_id=first["ask_id"], action="stop")

    runner = make_runner(structure, tmp_path, event_cb=on_event, factory=lambda e: MockAdapter(e, scripted={
        "a": ["a0", "a1", "a2"], "b": ["b0", "b1", "b2"],
        "va": [_fail("a0"), _fail("a1"), _fail("a2")], "vb": [_fail("b0"), _fail("b1"), _fail("b2")],
    }))
    out = asyncio.run(asyncio.wait_for(runner.run(), timeout=15))
    assert len(asks) == 2
    assert out["status"] == "stopped" and out["outcome"]["stopped_by_user"] is True
    assert all(state["state"] != "waiting" for state in out["node_states"].values())
    assert not runner._inflight


def test_parallel_checkpoint_distinguishes_accepted_and_pending_gates(tmp_path):
    structure = _parallel_verify()
    asks = []
    both_waiting = asyncio.Event()

    def on_event(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            asks.append(data)
            if len(asks) == 2:
                both_waiting.set()

    r1 = make_runner(structure, tmp_path, event_cb=on_event, factory=lambda e: MockAdapter(e, scripted={
        "a": ["a0", "a1"], "b": ["b0", "b1"],
        "va": [_fail("a0"), _fail("a1")], "vb": [_fail("b0"), _fail("b1")],
    }))

    async def interrupt():
        task = asyncio.create_task(r1.run())
        await asyncio.wait_for(both_waiting.wait(), 15)
        ask = next(a for a in asks if a["node"] == "va")
        assert r1.resolve_human("va", True, "New direction for a", ask_id=ask["ask_id"], action="redirect")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(interrupt())
    prev = json.loads((r1.run_dir / "run.json").read_text(encoding="utf-8"))
    assert prev["escalation_failures"] == {"vb->b": 2}
    reopened = []

    def on_resume(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            reopened.append(data["node"])
            r2.resolve_human(data["node"], True, "", ask_id=data["ask_id"], action="resume")

    r2 = make_runner(structure, tmp_path, resume_from=prev, event_cb=on_resume,
                     factory=lambda e: MockAdapter(e, scripted={
                         "a": ["fixed a"], "b": ["fixed b"], "va": [_pass()], "vb": [_pass()],
                     }))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert out["status"] == "completed"
    assert reopened == ["vb"]
    assert out["totals"]["calls"] == 4
    assert "New direction for a" in _prompts(out, "a")[0]


@pytest.mark.parametrize("decision", ["waiting", "resume", "redirect", "waiting_stop"])
@pytest.mark.parametrize("fresh_verdict", ["pass", "unreadable"])
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("recrash", [False, True])
def test_parallel_group_replay_preserves_pending_escalation(tmp_path, monkeypatch, decision, fresh_verdict, legacy, recrash):
    from backend import run_recovery

    structure = _parallel_verify()
    structure["policy"]["on_node_failure"] = "skip"
    original = []
    direction = "Use the approved alternative."

    def interrupt(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            original.append(data["escalation"])
            if decision in ("resume", "redirect"):
                assert r1.resolve_human(data["node"], True, direction if decision == "redirect" else "",
                                        ask_id=data["ask_id"], action=decision)
            raise _ProcessLost()

    r1 = make_runner(structure, tmp_path, event_cb=interrupt, factory=lambda e: MockAdapter(e, scripted={
        "a": ["a0", "a1"], "b": ["b0"], "va": [_fail("original failure"), _fail("original gap")],
        "vb": ["unreadable"],
    }))
    run_recovery.write_launch(r1, kind="server")
    with pytest.raises(_ProcessLost):
        asyncio.run(r1.run())
    r1._close_events()
    prev = _recover_lost(r1, monkeypatch)
    assert original[0]["edge"] == "va->a"
    assert any(e["node"] == "vb" and e["status"] == "parse_error"
               for e in prev["escalation_checkpoint"]["node_executions"])
    if legacy:
        # d4e92003의 체크포인트에는 대기 중인 판정의 별도 스냅샷이 없다.
        prev["escalation_checkpoint"]["states"]["va->a"].pop("pending_verdict", None)

    va_answers = [_pass("group replay passed")] if fresh_verdict == "pass" else ["unreadable"] * 2
    if recrash:
        # 후보가 무효화된 뒤 첫 판정의 기록 없이 다시 죽어도, 대기/예약의 원래 근거를 잃지 않는다.
        def interrupt_replay(kind, data):
            if kind == "node_end" and data.get("node") == "va":
                raise _ProcessLost()

        mid = make_runner(structure, tmp_path, resume_from=prev, event_cb=interrupt_replay,
                          factory=lambda e: MockAdapter(e, scripted={"va": va_answers, "vb": [_pass()]}))
        run_recovery.write_launch(mid, kind="server")
        with pytest.raises(_ProcessLost):
            asyncio.run(mid.run())
        mid._close_events()
        prev = _recover_lost(mid, monkeypatch)
        checkpoint = prev["escalation_checkpoint"]
        assert not any(e["node"] == "va" for e in checkpoint["node_executions"])
        assert "original gap" in checkpoint["states"]["va->a"]["pending_verdict"]["text"]

    reopened = []

    def on_resume(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            reopened.append(data["escalation"])
            if decision == "waiting_stop":
                r2.resolve_human(data["node"], False, "", ask_id=data["ask_id"], action="stop")
            else:
                r2.resolve_human(data["node"], True, direction, ask_id=data["ask_id"], action="redirect")

    # D19의 그룹 전체 재실행은 그대로 둔다. 새 판정은 저장된 사람 결정과 별개다.
    r2 = make_runner(structure, tmp_path, resume_from=prev, event_cb=on_resume,
                     factory=lambda e: MockAdapter(e, scripted={
                         "a": ["fixed a"], "va": [*va_answers, _pass()], "vb": [_pass()],
                     }))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert reopened == (original if decision.startswith("waiting") else [])
    if decision == "waiting_stop":
        assert out["status"] == "stopped" and out["outcome"]["stopped_by_user"] is True
        assert out["loop_counts"]["va->a"] == 1 and not _prompts(out, "a")
        assert len(_prompts(out, "va")) == 1 and len(_prompts(out, "vb")) == 1
        unresolved = next(u for u in out["outcome"]["unresolved"] if u["edge"] == "va->a")
        assert unresolved["last_verdict"] == "fail" and unresolved["gap"] == "original gap"
        return
    assert out["status"] == "completed"
    assert out["loop_counts"]["va->a"] == 2
    assert len(_prompts(out, "va")) == 2 and len(_prompts(out, "vb")) == 1
    [prompt] = _prompts(out, "a")
    assert "original gap" in prompt
    assert (direction in prompt) == (decision != "resume")
    assert out["escalation_checkpoint"]["states"]["va->a"]["phase"] == "done"
    assert not out.get("escalation_failures")


def test_replayed_branch_cannot_complete_with_unreachable_pending_gate(tmp_path, monkeypatch):
    from backend import run_recovery

    structure = _parallel_verify()
    structure["policy"]["on_node_failure"] = "skip"
    graph = structure["graph"]
    graph["nodes"].extend([
        node("router", output_contract="structured_json", output_schema={"route": "go|skip"}),
        node("broken", output_contract="structured_json", output_schema=VERIFIER_SCHEMA),
    ])
    graph["edges"].append(edge("router", "a", condition="output.route == 'go'"))
    graph["parallel_groups"].append({"id": "routing", "nodes": ["router", "broken"], "rounds": 1})
    graph["final_output"] = "vb"

    def interrupt(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            raise _ProcessLost()

    r1 = make_runner(structure, tmp_path, event_cb=interrupt, factory=lambda e: MockAdapter(e, scripted={
        "router": ['{"route":"go"}'], "broken": ["unreadable"],
        "a": ["a0", "a1"], "b": ["b0"], "va": [_fail("f0"), _fail("f1")], "vb": [_pass()],
    }))
    run_recovery.write_launch(r1, kind="server")
    with pytest.raises(_ProcessLost):
        asyncio.run(r1.run())
    r1._close_events()
    prev = _recover_lost(r1, monkeypatch)
    r2 = make_runner(structure, tmp_path, resume_from=prev, factory=lambda e: MockAdapter(e, scripted={
        "router": ['{"route":"skip"}'], "broken": [_pass()], "vb": [_pass()],
    }))
    out = asyncio.run(asyncio.wait_for(r2.run(), timeout=15))
    assert out["status"] == "verification_failed"
    assert not _prompts(out, "a") and not _prompts(out, "va")
    assert out["escalation_checkpoint"]["states"]["va->a"]["phase"] == "waiting"
    assert any(u["edge"] == "va->a" and u.get("escalated") for u in out["outcome"]["unresolved"])


@pytest.mark.parametrize("answer_first", [False, True])
def test_parallel_stop_orders_decisions_without_late_reservation(tmp_path, answer_first):
    asks = []
    accepted = []
    late_snapshots = []

    def on_event(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            asks.append(data)
            if len(asks) == 2:
                first, second = asks

                def stop():
                    accepted.append(runner.resolve_human(first["node"], False, "", ask_id=first["ask_id"], action="stop"))

                def redirect():
                    accepted.append(runner.resolve_human(second["node"], True, "Alternative", ask_id=second["ask_id"], action="redirect"))

                if answer_first:
                    redirect()
                    stop()
                else:
                    stop()
                    path = runner.run_dir / "escalation-checkpoint.json"
                    late_snapshots.append(path.read_bytes())
                    redirect()
                    late_snapshots.append(path.read_bytes())

    runner = make_runner(_parallel_verify(), tmp_path, event_cb=on_event, factory=lambda e: MockAdapter(e, scripted={
        "a": ["a0", "a1"], "b": ["b0", "b1"], "va": [_fail("a0"), _fail("a1")], "vb": [_fail("b0"), _fail("b1")],
    }))
    out = asyncio.run(asyncio.wait_for(runner.run(), timeout=15))
    assert accepted == [True, answer_first]
    assert out["status"] == "stopped" and out["outcome"]["stopped_by_user"] is True
    first, second = [a["escalation"]["edge"] for a in asks]
    states = out["escalation_checkpoint"]["states"]
    assert states[first]["phase"] == "stopped"
    assert states[second]["phase"] == ("round" if answer_first else "waiting")
    assert out["loop_counts"][second] == (2 if answer_first else 1)
    if not answer_first:
        assert len(late_snapshots) == 2 and late_snapshots[0] == late_snapshots[1]
        assert "resolved" not in states[second]
        assert out["escalation_failures"][second] == 2
        assert runner.human_question(asks[1]["node"])["decided"] is None


@pytest.mark.parametrize("policy", [{}, {"escalation": {"enabled": False, "max_consecutive_failures": 1}}])
def test_off_cap_exhaustion_before_stop_preserves_d15(tmp_path, policy):
    structure = _fix_verify(max_iterations=1, **policy)

    def on_event(kind, data):
        if kind == "node_end" and data.get("node") == "verifier" and data.get("iteration") == 2:
            runner.request_stop()

    runner = make_runner(structure, tmp_path, event_cb=on_event, factory=lambda e: MockAdapter(e, scripted={
        "fixer": ["v0", "v1"], "verifier": [_fail("f0"), _fail("f1")],
    }))
    out = asyncio.run(runner.run())
    assert out["status"] == "stopped"
    assert out["outcome"]["unresolved"][0]["max_iterations"] == 1
    assert any(ev["event"] == "loop_exhausted" for ev in events_of(runner))
    assert not any(key.startswith("escalation_") for key in out)


def test_initial_verification_counts_toward_threshold(tmp_path):
    structure = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 1})
    asks = []

    def on_event(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            asks.append(data["escalation"])
            runner.resolve_human(data["node"], False, "", ask_id=data["ask_id"], action="stop")

    runner = make_runner(structure, tmp_path, event_cb=on_event, factory=lambda e: MockAdapter(e, scripted={
        "fixer": ["v0", "v1"], "verifier": [_fail("f0"), _fail("f1")],
    }))
    out = asyncio.run(runner.run())
    assert len(asks) == 1 and asks[0]["consecutive_failures"] == 1
    assert out["totals"]["calls"] == 2
    assert out["loop_counts"].get("verifier->fixer", 0) == 0


def test_explicit_escalation_stop_is_user_stop(tmp_path):
    structure = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 1})

    def on_event(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            runner.resolve_human(data["node"], False, "", ask_id=data["ask_id"], action="stop")

    runner = make_runner(structure, tmp_path, event_cb=on_event, factory=lambda e: MockAdapter(e, scripted={
        "fixer": ["v0", "v1"], "verifier": [_fail("f0"), _fail("f1")],
    }))
    out = asyncio.run(runner.run())
    assert out["outcome"]["stopped_by_user"] is True
    assert not out.get("escalation_failures")


# ── 6. 스키마 · 검증기 검사 ───────────────────────────────────────────────────
@pytest.mark.parametrize("cap,threshold,reachable", [
    (1, 3, False), (2, 3, True), (2, 4, False), (3, 4, True), (None, 4, True),
])
def test_new_run_review_warning_matches_actual_gate(tmp_path, cap, threshold, reachable):
    """실제 러너에서 최초 실패와 마지막 재시도 직후 판정까지 세고, 검증기 경고와 대조한다."""
    structure = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": threshold})
    if cap is not None:
        structure["graph"]["edges"][1]["max_iterations"] = cap
    before = json.dumps(structure)
    result = validate_structure(structure, registry_dir=tmp_path)
    assert result.valid, result.errors
    warnings = [w for w in result.warnings if "Inbox escalation" in w]
    assert bool(warnings) is not reachable
    if not reachable:
        assert f"{cap + 1} checks max" in warnings[0] and f"after {threshold} failures" in warnings[0]
    assert json.dumps(structure) == before

    asks = []

    def on_event(kind, data):
        if kind == "approval_required" and data.get("kind") == "escalation":
            asks.append(data["escalation"]["consecutive_failures"])
            runner.resolve_human(data["node"], False, "", ask_id=data["ask_id"], action="stop")

    scripted = {"fixer": [f"attempt {i}" for i in range(threshold)],
                "verifier": [_fail(f"issue {i}") for i in range(threshold)]}
    runner = make_runner(structure, tmp_path, event_cb=on_event, factory=lambda e: MockAdapter(e, scripted=scripted))
    out = asyncio.run(asyncio.wait_for(runner.run(), timeout=15))
    assert asks == ([threshold] if reachable else [])
    checks = threshold if reachable else cap + 1
    assert len(_prompts(out, "verifier")) == checks
    assert out["loop_counts"]["verifier->fixer"] == checks - 1


def test_review_limit_only_applies_to_new_single_conditional_loops(tmp_path):
    from backend import run_prep

    def warned(structure):
        return any("Inbox escalation" in w for w in validate_structure(structure, registry_dir=tmp_path).warnings)

    structure = _fix_verify(max_iterations=1, escalation={"enabled": True})  # 기본 임계값 3
    assert warned(structure)
    restored = run_prep.prepare_structure(structure, snapshot=True)
    assert restored.ok and not any("Inbox escalation" in w for w in restored.warnings)
    assert not warned(_fix_verify(max_iterations=1, escalation={"enabled": False}))
    assert not warned(_fix_verify(max_iterations=1))

    loop = structure["graph"]["edges"][1]
    del loop["condition"]
    assert not warned(structure)  # 고정 횟수
    loop["condition"] = "text contains 'fail'"
    assert warned(structure)
    structure["graph"]["nodes"].append(node("outer"))
    structure["graph"]["edges"].extend([edge("verifier", "outer"), edge("outer", "fixer", max_iterations=2)])
    assert not warned(structure)  # 바깥 루프에서 다시 들어온 판정은 단순 상한으로 셀 수 없다.


def test_validator_accepts_escalation_on_conditional_loop_and_warns_elsewhere(tmp_path):
    good = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 3})
    res = validate_structure(good, registry_dir=tmp_path)
    assert not [e for e in res.errors if "escalation" in e]
    assert not [w for w in res.warnings if "escalation" in w]

    on_forward = team(
        [node("a"), node("b")],
        [edge("a", "b", escalation={"enabled": True, "max_consecutive_failures": 3})],
        "b",
    )
    res_fwd = validate_structure(on_forward, registry_dir=tmp_path)
    assert any("escalation only works on a conditional loop edge" in w for w in res_fwd.warnings)
    assert not any("Inbox escalation" in w for w in res_fwd.warnings)

    on_fixed_loop = team(
        [node("a"), node("b")],
        [edge("a", "b"), edge("b", "a", max_iterations=2, escalation={"enabled": True, "max_consecutive_failures": 2})],
        "b",
    )
    res_fixed = validate_structure(on_fixed_loop, registry_dir=tmp_path)
    assert any("escalation requires a repeat condition" in w for w in res_fixed.warnings)
    assert not any("Inbox escalation" in w for w in res_fixed.warnings)

    bad_threshold = _fix_verify(escalation={"enabled": True, "max_consecutive_failures": 0})
    res_bad = validate_structure(bad_threshold, registry_dir=tmp_path)
    assert not res_bad.valid
    assert any("escalation" in e for e in res_bad.errors)
