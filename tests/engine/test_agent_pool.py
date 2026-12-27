"""에이전트 풀(D138) — 리더가 하위작업마다 담당을 고른다. 풀은 템플릿에 미리 적어 둔 목록이고 그 밖은 못 고른다.

예전엔 스폰 인스턴스가 전부 템플릿 하나의 에이전트로 돌았다 — "조사는 A, 코드는 B" 를 팀 JSON 으로 적을 길이 없었다.
"""
from __future__ import annotations

import json

import pytest

from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import edge, events_of, node, team
from _m2_helpers import run as _run
from _optional import needs_seed_roster

@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    """안전망 — 이 파일의 어떤 테스트도 실제 TUI 를 띄우지 않는다(pty 전송로로 새면 여기서 멈춘다)."""
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


LEAD = {"subtasks": "list", "final_answer": "str"}


def _j(nid, schema, **extra):
    return node(nid, output_contract="structured_json", output_schema=dict(schema), **extra)


def _pool_team(pool=("codex", "kimi"), policy=None) -> dict:
    return team(
        [_j("lead", LEAD), node("worker", is_template=True, pool=list(pool))],
        [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 4}),
         edge("worker", "lead", max_iterations=1)],
        "lead", policy=policy)


def _split(*items) -> str:
    return json.dumps({"subtasks": list(items), "final_answer": ""})


MERGED = json.dumps({"subtasks": [], "final_answer": "merged"})


def run(struct, tmp_path, **kw):
    # 로스터 담당(codex·kimi)의 기본 전송로는 pty 다 — mock 이라도 headless 로 못 박지 않으면 실제 TUI 가 뜬다
    return _run(struct, tmp_path, mock_headless=True, **kw)


def _models(out) -> dict[str, str]:
    return {e["node"]: e["model"] for e in out["node_executions"] if e["node"].startswith("worker#")}


@needs_seed_roster
def test_each_instance_runs_on_the_agent_the_leader_assigned(tmp_path):
    s = _pool_team()
    assert validate_structure(s).errors == []
    lead = [_split({"task": "search", "assignee": "kimi"}, {"task": "code", "assignee": "codex"}, "plain"), MERGED]
    out, r = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    assert out["status"] == "completed"
    assert _models(out) == {"worker#0": "kimi", "worker#1": "codex", "worker#2": "claude-code"}
    assert r.node_states["worker#0"]["agent_id"] == "kimi"
    spawn = next(ev for ev in events_of(r) if ev["event"] == "spawn")
    assert spawn["assignees"] == ["kimi", "codex", None]


# ⚠️ 여기서는 MockAdapter 를 하위 클래스로 감싸지 않는다 — 러너의 mock 판정은 어댑터 **이름**을 본다(`_session_for`). 이름이
# 다르면 pty 담당(codex·kimi)이 mock 이 아니라 실제 TUI 로 뜬다(2026-09-29 이 파일을 쓰다가 실제로 떴다). 프롬프트와 호출은
# 실행 기록(`node_executions`·`call_executions`)으로 본다.
def test_the_leader_is_told_the_pool(tmp_path):
    out, _ = run(_pool_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": [_split("a"), MERGED]}))
    prompt = next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "lead")
    assert "[담당 풀]" in prompt and "codex, kimi" in prompt and "assignee" in prompt


def test_an_assignee_outside_the_pool_fails_that_instance_without_a_call(tmp_path):
    s = _pool_team(policy={"on_node_failure": "skip"})
    lead = [_split({"task": "x", "assignee": "grok"}, {"task": "y", "assignee": "kimi"}), MERGED]
    out, r = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    calls = [c.get("node") for c in out["call_executions"]]
    assert "worker#0" not in calls and "worker#1" in calls
    failed = next(e for e in out["node_executions"] if e["node"] == "worker#0")
    assert failed["status"] == "failed" and "not in the agent pool" in failed["error"]
    assert r.node_states["worker#0"]["state"] == "failed"
    assert out["status"] == "completed", "skip 정책이면 나머지 인스턴스로 이어 간다"


def test_an_assignee_outside_the_pool_aborts_under_the_default_policy(tmp_path):
    lead = [_split({"task": "x", "assignee": "grok"}), MERGED]
    out, _ = run(_pool_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    assert out["status"] == "failed"


@needs_seed_roster
def test_a_disabled_pool_assignee_is_skipped_without_a_call(tmp_path, monkeypatch):
    from backend import roster

    original = roster.get_agent

    def _get(aid):
        doc = original(aid)
        return {**doc, "enabled": False} if aid == "codex" and doc else doc

    monkeypatch.setattr(roster, "get_agent", _get)
    lead = [_split({"task": "x", "assignee": "codex"}, {"task": "y", "assignee": "kimi"}), MERGED]
    out, _ = run(_pool_team(policy={"on_node_failure": "skip"}), tmp_path,
                 factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    calls = [c.get("node") for c in out["call_executions"]]
    assert "worker#0" not in calls and "worker#1" in calls
    failed = next(e for e in out["node_executions"] if e["node"] == "worker#0")
    assert failed["status"] == "failed" and "disabled" in failed["error"]
    assert out["status"] == "completed"


def test_a_template_without_a_pool_ignores_assignee(tmp_path):
    s = _pool_team()
    s["graph"]["nodes"][1].pop("pool")
    lead = [_split({"task": "x", "assignee": "kimi"}), MERGED]
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    assert out["status"] == "completed"
    assert _models(out) == {"worker#0": "claude-code"}


def test_a_changed_assignee_on_respawn_does_not_reuse_the_old_model(tmp_path):
    """인스턴스 id 는 회차마다 같다(`worker#0`) — 다시 펼칠 때 담당이 바뀌면 그 id 에 묶인 모델을 버려야 한다."""
    s = team(
        [node("planner"), _j("lead", LEAD), node("worker", is_template=True, pool=["codex", "kimi"]),
         _j("review", {"verdict": "pass|fail"})],
        [edge("planner", "lead"),
         edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
         edge("worker", "lead", max_iterations=1), edge("lead", "review"),
         edge("review", "planner", condition="output.verdict != 'pass'", max_iterations=1)],
        "review")
    assert validate_structure(s).errors == []
    lead = [_split({"task": "x", "assignee": "codex"}), MERGED, _split({"task": "x", "assignee": "kimi"}), MERGED]
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "lead": lead, "review": [json.dumps({"verdict": "fail"}), json.dumps({"verdict": "pass"})]}))
    runs = [(e["iteration"], e["model"]) for e in out["node_executions"] if e["node"] == "worker#0"]
    assert [m for _, m in runs] == ["codex", "kimi"], runs
    assert runs[0][0] < runs[1][0], "재스폰은 리더의 재실행 회차를 따른다(첫 펼침과 구별된다)"


def test_pool_validation():
    s = _pool_team(pool=("codex", "no-such-agent-or-model"))
    assert any("pool entry 'no-such-agent-or-model'" in x for x in validate_structure(s).errors)
    s2 = _pool_team()
    s2["graph"]["nodes"][0]["pool"] = ["codex"]
    assert any("works only on a worker template" in x for x in validate_structure(s2).errors)


def test_pool_agents_run_on_the_seats_transport(tmp_path):
    """풀은 누가 하는지만 바꾼다 — 로스터의 데스크탑 에이전트(기본 pty)라도 자리가 headless 면 headless 로 돈다(mock_headless 없이)."""
    lead = [_split({"task": "x", "assignee": "codex"}), MERGED]
    out, _ = _run(_pool_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    rec = next(e for e in out["node_executions"] if e["node"] == "worker#0")
    assert out["status"] == "completed"
    assert rec["model"] == "codex" and rec.get("transport", "headless") == "headless"


def test_a_pty_only_pool_agent_on_a_headless_seat_is_an_error(tmp_path):
    import shutil

    from _paths import REPO_ROOT

    reg = tmp_path / "registry"
    shutil.copytree(REPO_ROOT / "registry", reg)
    (reg / "roster" / "ttyonly.json").write_text(json.dumps({
        "id": "ttyonly", "name": "TTY only", "surface": "pty", "engine": {"model_id": "claude-code"}}), encoding="utf-8")
    errs = validate_structure(_pool_team(pool=("ttyonly",)), registry_dir=reg).errors
    assert any("pool agent 'TTY only' has not passed Test connection yet" in e for e in errs), errs


# ── 풀 자동 배정(D194, PRD orchestration §5.2 · 수용 기준 N1) ─────────────────────────────────────────────
# `assign: "auto"` 는 그린 후보(풀의 값 ∪ 템플릿 자신) 안에서만, 그 담당이 **실제로 돌 칸**의 근거(사람의 지정 · 정책이 켠 Nabla 측정)로만
# 고른다. 근거가 없으면 템플릿 자신으로 돌고(D138 과 같은 결과), 템플릿 자신도 자격이 없으면 부르지 않고 `no_eligible_assignee` 로 실패한다.
# 설치 · 로그인은 이 기계의 PATH 와 무관하게 픽스처가 정한다(배정의 거름은 양성 증거로만 거른다). 결과 지표 · 정책은 tmp 에만 쓴다.
from pathlib import Path  # noqa: E402

from backend import assignment, outcomes  # noqa: E402
from backend.executor.adapters import codex_cli, kimi_cli  # noqa: E402
from backend.executor.adapters.cli_common import ProcResult  # noqa: E402
from backend.executor.adapters.codex_cli import CodexCLIAdapter  # noqa: E402
from backend.executor.adapters.kimi_cli import KimiCLIAdapter  # noqa: E402
from backend.executor.team_runner import TeamRunner  # noqa: E402

from _m2_helpers import MODELS, REGISTRY  # noqa: E402

_KIMI_STREAM = json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})


@pytest.fixture
def installed(monkeypatch):
    """설치 · 로그인을 '있다' 로 — 모델 id 마다 덮어쓸 수 있다(`installed["grok-cli"] = {...}`)."""
    from backend import availability

    ready = {"installed": True, "signed_in": "yes", "available": True, "reason": "Connected"}
    overrides: dict[str, dict] = {}

    def _status(entry, agent, **_kw):
        return dict(overrides.get((entry or {}).get("id"), ready))

    monkeypatch.setattr(availability, "cached_entry_status", _status)
    return overrides


@pytest.fixture
def fake_home(monkeypatch, tmp_path):
    """실제 어댑터(argv 만 뜬다)가 이 기계의 CLI 홈을 읽지 않게 — test_native_fanout 의 `_fake_home` 과 같은 봉인."""
    home = tmp_path / "home"
    (home / ".kimi-code").mkdir(parents=True)
    (home / ".kimi-code" / "config.toml").write_text('default_model = "kimi-code/k3"\n', encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    for k in ("CODEX_HOME", "KIMI_CODE_HOME", "GROK_HOME", "CLAUDE_CONFIG_DIR", "KIMI_CODE_AGENT_SWARM_MAX_CONCURRENCY"):
        monkeypatch.delenv(k, raising=False)
    return home


def _policy(**doc) -> None:
    path = assignment.policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def _cell(n: int = 20, lower: float = 0.7, upper: float = 0.95) -> dict:
    """OR3 결과 지표 칸 하나(합성 값 — 실제 측정이 아니다)."""
    return {"n_executions": n,
            "first_review_clean": {"rate": 0.85, "lower": lower, "upper": upper, "n": n, "passes": int(n * 0.85), "layer": "run"},
            "failure_rate": {"rate": 0.05, "lower": 0.01, "upper": 0.2, "n": n, "failures": 1},
            "median_seconds": {"value": 12.0}, "median_usd_per_task": {"value": 0.05}}


def _outcomes(root: Path, cells: dict) -> None:
    """러너가 읽는 결과 지표 캐시(`<runs_root>/cache/outcomes.json`) — 칸 열쇠는 OR3 의 5-열쇠 그대로."""
    (root / "cache").mkdir(parents=True, exist_ok=True)
    doc = {"cells": {outcomes.cell_key_str(k): v for k, v in cells.items()}}
    (root / "cache" / "outcomes.json").write_text(json.dumps(doc), encoding="utf-8")


def _auto_team(pool=("codex", "kimi"), *, task_kind="coding", policy=None, **tmpl) -> dict:
    worker = node("worker", is_template=True, pool=list(pool), assign="auto", **tmpl)
    if task_kind:
        worker["task_kind"] = task_kind
    return team(
        [_j("lead", LEAD), worker],
        [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 4}),
         edge("worker", "lead", max_iterations=1)],
        "lead", policy=policy)


def _rec(out, nid) -> dict:
    return next(e for e in out["node_executions"] if e["node"] == nid)


def _spawn(r) -> dict:
    return next(ev for ev in events_of(r) if ev["event"] == "spawn")


def _lead(*items) -> list[str]:
    return [_split(*items), MERGED]


def test_auto_without_evidence_runs_the_templates_own_agent(tmp_path, installed):
    s = _auto_team()
    assert validate_structure(s).errors == []
    lead = _lead({"task": "a"}, {"task": "b", "assignee": "auto"})
    out, r = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    assert out["status"] == "completed"
    assert _models(out) == {"worker#0": "claude-code", "worker#1": "claude-code"}
    spawn = _spawn(r)
    assert spawn["assignees"] == [None, None]
    assert all(x["auto_pick"] is False and x["template_self"] and not x["off"] for x in spawn["routes"])
    rec = _rec(out, "worker#0")
    assert rec["route"]["route_id"].startswith("rte_") and rec["route_id"] == rec["route"]["route_id"]
    assert rec["task_kind"] == "coding"
    assert rec["fanout"] != "off", "근거 없이 템플릿 자신으로 돌아가는 길에는 끄는 값을 얹지 않는다"
    assert {c["candidate"] for c in rec["route"]["candidates"]} == {"codex", "kimi", "claude-code"}


def test_a_name_the_leader_wrote_wins_and_outside_names_still_fail(tmp_path, installed):
    _policy(pinned={"coding": {"agent_id": "codex"}})
    lead = _lead({"task": "a", "assignee": "kimi"}, {"task": "b", "assignee": "claude-code"},
                 {"task": "c", "assignee": "grok"}, {"task": "d"})
    out, r = run(_auto_team(policy={"on_node_failure": "skip"}), tmp_path,
                 factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    models = _models(out)
    assert models["worker#0"] == "kimi", "리더가 적은 풀 안의 이름이 이긴다"
    assert models["worker#1"] == "claude-code", "템플릿 자신의 이름은 풀 밖이어도 받는다(D138)"
    assert models["worker#3"] == "codex", "적지 않은 항목은 배정기가 고른다"
    failed = _rec(out, "worker#2")
    assert failed["status"] == "failed" and "not in the agent pool" in failed["error"]
    spawn = _spawn(r)
    assert spawn["routes"][:3] == [None, None, None]
    assert spawn["routes"][3]["tier"] == "pinned" and spawn["assignees"][3] == "codex"


@needs_seed_roster
def test_a_pinned_candidate_runs_its_cell_with_sub_agents_off(tmp_path, installed):
    _policy(pinned={"coding": {"agent_id": "codex"}})
    out, r = run(_auto_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    rec = _rec(out, "worker#0")
    assert rec["model"] == "codex" and rec["agent_id"] == "codex"
    assert rec["fanout"] == "off"
    assert rec["route"]["tier"] == "pinned" and rec["route"]["auto_pick"] is True and rec["route"]["off"] is True
    assert r.node_states["worker#0"]["agent_id"] == "codex"


def test_a_pin_outside_the_drawn_candidates_is_never_used(tmp_path, installed):
    _policy(pinned={"coding": {"agent_id": "grok"}})
    out, _ = run(_auto_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    assert _models(out) == {"worker#0": "claude-code"}
    assert _rec(out, "worker#0")["route"]["auto_pick"] is False


@needs_seed_roster
def test_measured_evidence_counts_only_for_the_cell_that_would_run(tmp_path, installed):
    """그 에이전트의 다른 강도만 측정됐으면 근거가 아니다 — 후보 칸은 `_assign` 이 입힐 로스터 설정(여기서는 강도 없음)이다."""
    _policy(measured_overrides_public=True)
    other = tmp_path / "other-effort"
    _outcomes(other, {("codex", "codex", None, "xhigh", "coding"): _cell()})
    out, _ = run(_auto_team(), other, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    assert _models(out) == {"worker#0": "claude-code"}
    same = tmp_path / "same-cell"
    _outcomes(same, {("codex", "codex", None, None, "coding"): _cell()})
    out, _ = run(_auto_team(), same, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    rec = _rec(out, "worker#0")
    assert rec["model"] == "codex" and rec["route"]["tier"] == "measured" and rec["fanout"] == "off"
    assert "lower bound 0.7" in rec["route"]["why"] and "n=20" in rec["route"]["why"]


def test_measured_evidence_is_not_used_while_the_policy_keeps_it_off(tmp_path, installed):
    """10/14 결정 4 — 결과 지표는 정책이 켤 때까지 기록 · 표시만 하고 고르지 않는다(`measured_overrides_public`)."""
    _outcomes(tmp_path, {("codex", "codex", None, None, "coding"): _cell()})
    out, _ = run(_auto_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    assert _models(out) == {"worker#0": "claude-code"}


def test_the_off_switch_reaches_the_chosen_agents_argv(tmp_path, installed, fake_home, monkeypatch):
    _policy(pinned={"coding": {"agent_id": "codex"}})
    seen: list[list[str]] = []

    async def _run_cli(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        seen.append(list(args))
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_text("done", encoding="utf-8")
        return ProcResult(0, "", "", 0.1, False)

    monkeypatch.setattr(codex_cli, "run_cli", _run_cli)
    lead = _lead({"task": "a"})

    def factory(e):
        return CodexCLIAdapter(e) if e["id"] == "codex" else MockAdapter(e, scripted={"lead": lead})

    out, _ = run(_auto_team(), tmp_path, factory=factory)
    assert seen, "codex 담당이 실제 어댑터로 불리지 않았다"
    overrides = [seen[0][i + 1] for i, a in enumerate(seen[0]) if a == "-c"]
    assert "agents.enabled=false" in overrides
    assert _rec(out, "worker#0")["fanout"] == "off"


@needs_seed_roster
def test_an_auto_off_run_never_resumes_a_session_opened_without_it(tmp_path, installed, fake_home, monkeypatch):
    """같은 담당이 기본값으로 연 세션(이름으로 부른 실행)은 끄는 실행이 잇지 않는다 — 새 세션이고, 그 세션에 끄는 도구 정책
    (kimi 의 `--agent-file`)이 실리고, 기록된 `fanout` 이 off 다. 이름으로 부른 실행은 지금처럼 이어 간다."""
    _policy(pinned={"coding": {"agent_id": "kimi"}})
    calls: list[dict] = []

    async def _run_cli(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        rec = {"args": list(args)}
        if "--agent-file" in args:
            rec["agent"] = Path(args[args.index("--agent-file") + 1]).read_text(encoding="utf-8")
        calls.append(rec)
        return ProcResult(0, _KIMI_STREAM, "", 0.1, False)

    monkeypatch.setattr(kimi_cli, "run_cli", _run_cli)
    results = {}
    for label, item in (("named", {"task": "x", "assignee": "kimi"}), ("auto", {"task": "x"})):
        lead = _lead(item)
        calls.clear()

        def factory(e, lead=lead):
            return KimiCLIAdapter(e) if e["id"] == "kimi" else MockAdapter(e, scripted={"lead": lead})

        out, _ = run(_auto_team(memory="session"), tmp_path / label,
                     session_tokens={"worker#0": "tok-opened-by-default"}, factory=factory)
        results[label] = (list(calls), _rec(out, "worker#0"))
    named_calls, _named_rec = results["named"]
    assert "-S" in named_calls[0]["args"], "이름으로 부른 실행은 심어 둔 세션을 잇는다(지금 그대로)"
    auto_calls, auto_rec = results["auto"]
    assert "-S" not in auto_calls[0]["args"], "끄는 실행은 끄지 않고 연 세션을 잇지 않는다"
    assert "disallowedTools:\n  - Agent\n  - AgentSwarm\n" in auto_calls[0].get("agent", "")
    assert auto_rec["fanout"] == "off" and auto_rec["route"]["off"] is True


def test_off_runs_keep_their_own_session_key(tmp_path, installed):
    """세션 열쇠의 경계에 실효 팬아웃이 든다 — 같은 담당이라도 끈 채로 연 세션과 기본값으로 연 세션은 다른 열쇠다."""
    _policy(pinned={"coding": {"agent_id": "codex"}})
    _, r = run(_auto_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    inst = {**r.nodes["worker"], "id": "worker#0", "is_template": False}
    entry = r.resolver.by_id["codex"]
    named = r._overlay_for(inst, "codex")
    assert r._session_key("worker#0", named, entry) != r._session_key("worker#0", {**named, "dynamic_workflow": "off"}, entry)
    for scope_node in (named, {**named, "session_scope": "run"}):
        assert (r._session_key("worker#0", scope_node, entry)
                != r._session_key("worker#0", {**scope_node, "dynamic_workflow": "off"}, entry))


def test_a_template_self_that_cannot_run_fails_without_a_call(tmp_path, installed):
    installed["grok-cli"] = {"installed": False, "signed_in": "unknown", "available": False, "reason": "missing"}
    s = _auto_team(policy={"on_node_failure": "skip"}, model={"id": "grok-cli"})
    out, r = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    assert "worker#0" not in [c.get("node") for c in out["call_executions"]]
    rec = _rec(out, "worker#0")
    assert rec["status"] == "failed" and rec["reason"] == "no_eligible_assignee"
    assert "Not installed" in rec["error"]
    assert r.node_states["worker#0"]["reason"] == "no_eligible_assignee"
    assert rec["route"]["auto_pick"] is False and out["status"] == "completed"


def test_an_exhausted_template_self_still_runs_but_an_exhausted_candidate_is_skipped(tmp_path, installed, monkeypatch):
    from backend import agent_profiles

    real = agent_profiles._build_capacity_section

    def _cap(agent, entry, snap, *, computed_at):
        out = real(agent, entry, snap, computed_at=computed_at)
        return {**out, "state": "exhausted"} if entry.get("id") in ("claude-code", "codex") else out

    monkeypatch.setattr(agent_profiles, "_build_capacity_section", _cap)
    _policy(pinned={"coding": {"agent_id": "codex"}})
    out, _ = run(_auto_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    rec = _rec(out, "worker#0")
    assert rec["model"] == "claude-code", "소진된 템플릿 자신은 그대로 돈다 — 전환 순서가 맡는다"
    reasons = {c["candidate"]: c["reason"] for c in rec["route"]["candidates"]}
    assert reasons["codex"] == "capacity_exhausted", "후보 사이의 고르기에서는 소진된 후보가 걸러진다"


@pytest.mark.parametrize("seat", ["headless", "pty"])
@needs_seed_roster
def test_who_can_be_picked_depends_on_the_path_it_would_run(tmp_path, installed, monkeypatch, seat):
    """실행 길과 팬아웃을 따로 잰다 — 등록된 API 에이전트는 터미널 자리에서 갈 길이 없고, 맨 모델 id 의 API 모델은 언제나 headless 로
    돌며, launch 행이 있는 무리 없는 CLI 는 터미널 자리에서도 후보다. 무리가 있는 데스크톱 에이전트는 터미널 자리에서 끌 길이 없다."""
    import backend.executor.team_runner as tr
    from backend import roster

    plain = {"id": "plaincli", "name": "Plain CLI", "interface": "cli", "command": "plaincli", "native_fanout": "none",
             "cli": {"args": ["{prompt}"]}, "available": True}
    original_row, original_agent = tr.harness_row_for, roster.get_agent
    monkeypatch.setattr(tr, "harness_row_for", lambda aid, entry: (
        {"id": "plaincli", "launch": ["plaincli"]} if aid == "plaincli" else original_row(aid, entry)))
    monkeypatch.setattr(roster, "get_agent", lambda aid: (
        {"id": "plaincli", "name": "Plain CLI", "runtime": "cli", "engine": {"model_id": "plaincli"}}
        if aid == "plaincli" else original_agent(aid)))
    extra = {"transport": "pty", "harness_mode": "inherit"} if seat == "pty" else {}
    s = _auto_team(pool=("deepseek-v4-flash", "deepseek-api", "plaincli", "codex"), **extra)
    r = TeamRunner(s, "q", registry_dir=REGISTRY, runs_root=tmp_path, adapter_factory=MockAdapter,
                   models=[*MODELS, plain], timeout_grace=0.0, mock_headless=True)
    policy = assignment.validate_policy({"allow_metered": True})
    facts = {f["candidate"]: f for f in r._pool_facts("worker") if not f["template_self"]}
    codes = {c: (assignment.pool_drop_reason(f, policy=policy) or {}).get("code") for c, f in facts.items()}
    assert facts["deepseek-api"]["transport"] == "headless" and codes["deepseek-api"] is None
    assert facts["deepseek-api"]["fanout"] == "none"
    assert codes["plaincli"] is None and facts["plaincli"]["fanout"] == "none"
    if seat == "pty":
        assert codes["deepseek-v4-flash"] == "transport_unfit", "등록된 API 에이전트에는 터미널 launch 가 없다"
        assert codes["codex"] == "capability_missing", "터미널 자리의 데스크톱 에이전트는 자체 하위 에이전트를 끌 길이 없다"
    else:
        assert codes["deepseek-v4-flash"] is None and codes["codex"] is None


def test_a_worker_without_sub_agents_is_picked_on_measured_none_runs(tmp_path, installed):
    _policy(measured_overrides_public=True, allow_metered=True)
    _outcomes(tmp_path, {(None, "deepseek-api", None, None, "coding"): _cell()})
    out, _ = run(_auto_team(pool=("deepseek-api", "codex")), tmp_path,
                 factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    rec = _rec(out, "worker#0")
    assert rec["model"] == "deepseek-api" and rec["route"]["tier"] == "measured"
    assert rec["fanout"] == "none", "무리가 없는 담당은 끄는 스위치 없이도 끈 모양이다"


def test_metered_candidates_need_consent(tmp_path, installed):
    _policy(measured_overrides_public=True)
    _outcomes(tmp_path, {(None, "deepseek-api", None, None, "coding"): _cell()})
    out, _ = run(_auto_team(pool=("deepseek-api",)), tmp_path,
                 factory=lambda e: MockAdapter(e, scripted={"lead": _lead({"task": "a"})}))
    rec = _rec(out, "worker#0")
    assert rec["model"] == "claude-code"
    assert {c["candidate"]: c["reason"] for c in rec["route"]["candidates"]}["deepseek-api"] == "policy_blocked"


def test_an_items_task_kind_steers_routing_and_unknown_names_are_noted(tmp_path, installed):
    _policy(pinned={"coding": {"agent_id": "codex"}, "research": {"agent_id": "kimi"}})
    lead = _lead({"task": "a", "task_kind": "research"}, {"task": "b", "task_kind": "cooking"})
    out, _ = run(_auto_team(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"lead": lead}))
    assert _models(out) == {"worker#0": "kimi", "worker#1": "codex"}
    assert _rec(out, "worker#0")["task_kind"] == "research"
    noted = _rec(out, "worker#1")["route"]
    assert noted["ignored_task_kind"] == "cooking" and noted["routed_as"] == "coding"


def test_auto_assign_validation():
    s = _auto_team()
    s["graph"]["nodes"][1].pop("pool")
    assert any('assign "auto" needs an agent pool' in e for e in validate_structure(s).errors)
    s2 = _auto_team()
    s2["graph"]["nodes"][0]["assign"] = "leader"
    assert any("assign works only on a worker template" in e for e in validate_structure(s2).errors)
    s3 = _pool_team()
    s3["graph"]["nodes"][1]["prefer"] = "cost"
    res = validate_structure(s3)
    assert res.errors == [] and any('prefer does nothing unless assign is "auto"' in w for w in res.warnings)
    assert validate_structure(_auto_team(prefer="speed")).errors == []


def test_the_schema_preferences_match_the_router():
    from backend.schema.validator import load_schema

    props = load_schema()["$defs"]["node"]["properties"]
    assert set(props["prefer"]["enum"]) == set(assignment.PREFERENCES)
    assert tuple(props["assign"]["enum"]) == assignment.POOL_ASSIGN_MODES
