"""Builder Studio 에이전트(D195)는 풀의 어느 길로도 판정 없이 · 상한 밖으로 돌지 않는다 — PR #106 교차 리뷰 P1(`a1761e9f`).

리뷰가 잰 결함: `assign: "auto"` 의 자동 배정이 고른 담당은 `agent_specs.run_refusal` 을 지나지 않았다. 리더가 이름을 적은 담당만
`_pool_assignee` 가 거절했고, 라우트 정책이 지정한 프로필은 "Not available on this version" · "Needs an account" 인데도 `_run_node` 까지
내려가 자리(템플릿)의 full 권한으로 돌았다 — 덮개가 권한 상한을 싣지 않으므로 plan 프로필이 full 로 돌았다. 지금은 다섯이 막는다:

1. 실행 준비 — 풀 담당도 템플릿 자신과 같은 판정(`composite._refuse_pool_members`)
2. 자동 배정의 자격 거름 — 지금 돌 수 없는 프로필은 `cannot_run` 으로 빠진다(`assignment.pool_drop_reason`)
3. 부르기 직전의 재판정 — 어느 길로 고른 담당이든(`TeamRunner._dispatch_refusal`)
4. 손으로 쓴 정의 — v2 칸을 싣고도 쓰기 문의 꼴이 아니면 거절(`agent_specs._shape_refusal`)
5. 권한 파생의 상한 — 그 노드를 돌 에이전트의 `harness.permission` 보다 넓지 않다(`permissions.within`)

실제 TUI · 모델은 띄우지 않는다(mock 어댑터, headless). 프로필은 추적 로스터의 기반 편에 v2 표지 · 칸을 얹은 손편집 정의로 흉내 낸다.
"""
from __future__ import annotations

import json

import pytest

from backend import agent_bindings, agent_specs, assignment, composite, permissions, roster
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import REGISTRY, edge, node, team
from _m2_helpers import run as _run
from _optional import needs_seed_roster


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    """안전망 — 이 파일의 어떤 시험도 실제 TUI 를 띄우지 않는다(pty 전송로로 새면 여기서 멈춘다)."""
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


@pytest.fixture
def installed(monkeypatch):
    """설치 · 로그인을 '있다' 로 — 배정의 거름이 이 기계의 PATH 와 무관하게 프로필의 판정 하나만 보게 한다."""
    from backend import availability

    ready = {"installed": True, "signed_in": "yes", "available": True, "reason": "Connected"}
    monkeypatch.setattr(availability, "cached_entry_status", lambda entry, agent, **_kw: dict(ready))


LEAD = {"subtasks": "list", "final_answer": "str"}
MERGED = json.dumps({"subtasks": [], "final_answer": "merged"})


def _lead(*items) -> list[str]:
    return [json.dumps({"subtasks": list(items), "final_answer": ""}), MERGED]


def _team(pool=("codex", "kimi"), *, auto=True, policy=None) -> dict:
    extra = {"assign": "auto", "task_kind": "coding"} if auto else {}
    return team(
        [node("lead", output_contract="structured_json", output_schema=dict(LEAD)),
         node("worker", is_template=True, pool=list(pool), **extra)],
        [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 4}),
         edge("worker", "lead", max_iterations=1)],
        "lead", policy=policy)


def run(struct, tmp_path, lead, **kw):
    # 로스터 담당(codex · kimi)의 기본 전송로는 pty 다 — headless 로 못 박지 않으면 실제 TUI 가 뜬다
    return _run(struct, tmp_path, mock_headless=True,
                factory=lambda e: MockAdapter(e, scripted={"lead": lead}), **kw)


def _rec(out, nid) -> dict:
    return next(e for e in out["node_executions"] if e["node"] == nid)


def _called(out) -> list[str]:
    return [c.get("node") for c in out["call_executions"]]


def _pin(agent_id: str) -> None:
    """라우트 정책이 `coding` 을 그 에이전트로 지정한다 — 리뷰가 잰 길(지정된 프로필을 자동 배정이 고른다)."""
    path = assignment.policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pinned": {"coding": {"agent_id": agent_id}}}), encoding="utf-8")


def _profile_doc(aid: str, **harness) -> dict:
    """추적 로스터의 기반 편에 명세 v2 표지(`schema` · `revision` · `made_as: custom`)와 v2 칸을 얹은 정의 — 손으로 쓴 v2 와 같은 꼴이다."""
    base = json.loads((REGISTRY / "roster" / f"{aid}.json").read_text(encoding="utf-8"))
    return {**base, "schema": 2, "revision": 1,
            "provenance": {**(base.get("provenance") or {}), "made_as": "custom"},
            "harness": {**(base.get("harness") or {}), **harness}}


def _profile(monkeypatch, aid: str, *, base_agent: str | None = None, **harness) -> dict:
    """풀의 담당 하나를 Builder Studio 에이전트로 바꿔 끼운다.
    `base_agent` 를 주지 않으면 계정 바인딩이 없다(`Needs an account`). 주면 그 이름의 기반 계정에 묶는다."""
    doc = _profile_doc(aid, **harness)
    bound_base = ({**json.loads((REGISTRY / "roster" / f"{aid}.json").read_text(encoding="utf-8")), "id": base_agent}
                  if base_agent else None)
    original = roster.get_agent

    def _get_agent(x):
        if x == aid:
            return json.loads(json.dumps(doc))
        if bound_base is not None and x == base_agent:
            return json.loads(json.dumps(bound_base))
        return original(x)

    monkeypatch.setattr(roster, "get_agent", _get_agent)
    monkeypatch.setattr(agent_bindings, "get",
                        lambda x: {"base_agent": base_agent} if base_agent and x == aid else None)
    return doc


def _spy_permissions(monkeypatch) -> dict[str, str]:
    """어댑터가 실제로 받은 권한(노드 id → 권한). 어댑터를 하위 클래스로 감싸지 않는다 — 러너의 mock 판정은 클래스 **이름**을 본다."""
    seen: dict[str, str] = {}
    original = MockAdapter.call

    async def spy(self, prompt, node_spec, workspace_dir, **kw):
        seen[str(node_spec.get("id"))] = kw.get("permission")
        return await original(self, prompt, node_spec, workspace_dir, **kw)

    monkeypatch.setattr(MockAdapter, "call", spy)
    return seen


# ── 2 · 3: 자동 배정 · 부르기 직전 ─────────────────────────────────────────────────────────────────────────────

@needs_seed_roster
def test_auto_assign_never_runs_a_profile_that_cannot_run(tmp_path, installed, monkeypatch):
    """리뷰의 재현 그대로 — 정책이 지정한 프로필(덮개 없음 · 계정 없음)을 자동 배정이 고르지 않는다. 템플릿 자신이 돈다."""
    _profile(monkeypatch, "codex", permission="plan")
    _pin("codex")
    seen = _spy_permissions(monkeypatch)
    out, _ = run(_team(), tmp_path, _lead({"task": "a"}))
    assert out["status"] == "completed"
    rec = _rec(out, "worker#0")
    assert rec["model"] == "claude-code" and rec.get("agent_id") != "codex"
    assert seen.get("worker#0") == "full", "도는 것은 템플릿 자신 — 자리의 권한 그대로"
    route = rec["route"]
    assert route["auto_pick"] is False and route["assignee"] is None
    assert {c["candidate"]: c["reason"] for c in route["candidates"]}["codex"] == "cannot_run"


@needs_seed_roster
def test_the_leader_is_told_a_profile_cannot_run(tmp_path, installed, monkeypatch):
    """과제 절의 후보 줄 — 리더 모드에서도 이름으로 적어 봐야 소용없는 사유로 말한다."""
    _profile(monkeypatch, "codex")
    out, _ = run(_team(auto=False), tmp_path, _lead({"task": "a", "assignee": "kimi"}))
    prompt = _rec(out, "lead")["prompt_composed"]
    line = next(x for x in prompt.splitlines() if x.startswith("- codex"))
    assert "지금 이 판에서는 돌 수 없는 에이전트다" in line


@needs_seed_roster
def test_a_profile_that_slips_past_selection_is_refused_before_it_runs(tmp_path, installed, monkeypatch):
    """배정의 거름을 비켜 간 담당(여기서는 거절을 지운 배정기)도 부르기 직전의 재판정이 막는다 — 호출 0, 실패 기록에 그 까닭."""
    _profile(monkeypatch, "codex", permission="plan")
    _pin("codex")
    real = assignment.pool_assign

    def ignores_refusals(candidates, **kw):
        return real([{**f, "refusal": None} for f in candidates], **kw)

    monkeypatch.setattr(assignment, "pool_assign", ignores_refusals)
    out, _ = run(_team(policy={"on_node_failure": "skip"}), tmp_path, _lead({"task": "a"}, {"task": "b", "assignee": "kimi"}))
    rec = _rec(out, "worker#0")
    assert rec["route"]["assignee"] == "codex", "배정은 프로필을 골랐다"
    assert rec["status"] == "failed" and "Agent 'codex' can't run: Needs an account" in rec["error"]
    assert "worker#0" not in _called(out) and "worker#1" in _called(out)
    assert out["status"] == "completed", "skip 정책이면 나머지 인스턴스로 이어 간다"


@needs_seed_roster
def test_a_profile_the_leader_names_is_refused_without_a_call(tmp_path, installed, monkeypatch):
    _profile(monkeypatch, "codex")
    out, _ = run(_team(policy={"on_node_failure": "skip"}), tmp_path,
                 _lead({"task": "a", "assignee": "codex"}, {"task": "b", "assignee": "kimi"}))
    failed = _rec(out, "worker#0")
    assert failed["status"] == "failed" and "Agent 'codex' can't run: Needs an account" in failed["error"]
    assert "worker#0" not in _called(out) and _rec(out, "worker#1")["model"] == "kimi"


# ── 5: 권한 상한 ──────────────────────────────────────────────────────────────────────────────────────────────

@needs_seed_roster
def test_a_profile_never_runs_wider_than_its_permission_ceiling(tmp_path, installed, monkeypatch):
    """판정이 프로필을 들여보내는 판(덮개가 생긴 AP2 이후)을 흉내 낸다 — 그래도 어댑터에 가는 권한은 그 에이전트의 상한(plan) 안이다.
    full run · 상한 없는 자리라도 그렇고, 같은 run 의 다른 노드(리더)는 종전대로 full 이다."""
    _profile(monkeypatch, "codex", base_agent="codex-account", permission="plan")
    monkeypatch.setattr(agent_specs, "gate_refusals", lambda *a, **k: [])
    _pin("codex")
    seen = _spy_permissions(monkeypatch)
    out, r = run(_team(), tmp_path, _lead({"task": "a"}), permission="full")
    assert _rec(out, "worker#0")["model"] == "codex"
    assert seen["worker#0"] == "plan" and seen["lead"] == "full"
    inst = {"id": "worker#0", "agent_ref": "codex", "permission": "full"}
    assert r._node_permission(inst) == "plan", "자리가 full 을 명시해도 상한이 이긴다"
    assert r._memory_access(inst) == r._memory_access({"id": "x", "permission": "plan"}), "기억 열쇠의 허락도 상한 안이다"


@pytest.mark.parametrize("perm,ceiling,expected", [
    ("full", "plan", "plan"), ("edits", "plan", "plan"), ("full", "edits", "edits"),
    ("plan", "full", "plan"), ("edits", "full", "edits"), ("full", None, "full"), ("unknown", "edits", "edits"),
])
def test_the_ceiling_only_narrows(perm, ceiling, expected):
    assert permissions.within(perm, ceiling) == expected


@needs_seed_roster
def test_the_ceiling_sits_on_top_of_every_permission_rule():
    """다노드 plan run 의 명시 없는 노드(D28 · D80 — 꼬리로 통일하고 플래그는 넓다)에도 상한이 마지막에 얹힌다. 상한이 없으면 종전 그대로."""
    plain = {"id": "w"}
    assert permissions.native(plain, "plan", single_model=False) == "full"
    assert permissions.native(plain, "plan", single_model=False, ceiling="plan") == "plan"
    assert permissions.native(plain, "plan", single_model=False, ceiling="edits") == "edits"
    assert permissions.native({"id": "w", "permission": "full"}, "full", single_model=False, ceiling="edits") == "edits"
    assert permissions.granted({"permission": "full"}, "full", ceiling="plan") == "plan"
    assert permissions.granted({"permission": "full"}, "full") == "full"
    assert permissions.for_node_chat({"permission": "full"}, {"permission": "full"}, ceiling="plan") == "plan"
    assert roster.permission_ceiling(_profile_doc("codex", permission="edits")) == "edits"
    assert roster.permission_ceiling(json.loads((REGISTRY / "roster" / "codex.json").read_text(encoding="utf-8"))) is None


# ── 1 · 4: 실행 준비 · 손으로 쓴 정의 ─────────────────────────────────────────────────────────────────────────

@needs_seed_roster
def test_preparation_refuses_a_pool_that_lists_a_profile_that_cannot_run(monkeypatch):
    """모델만 적은 템플릿의 풀이어도(앞의 `agent_ref` 조기 반환에 묻히지 않는다) — 평탄화가 400 의 문구로 거절한다."""
    monkeypatch.setattr(agent_bindings, "get", lambda x: None)
    docs = {"codex": _profile_doc("codex"),
            "kimi": json.loads((REGISTRY / "roster" / "kimi.json").read_text(encoding="utf-8"))}
    with pytest.raises(composite.CompositeError,
                       match=r"^Node 'worker': pool agent 'codex' can't run: Needs an account"):
        composite.flatten_structure(_team(), lambda _ref: None, docs.get)
    plain = _team(pool=("kimi",))
    assert composite.resolve_agents(plain, docs.get) is plain, "기반 담당만 있는 풀은 종전 그대로다"


@needs_seed_roster
def test_hand_written_profile_fields_are_refused_rather_than_dropped():
    """v2 칸을 싣고도 쓰기 문이 지은 꼴이 아닌 정의 — 판정을 비켜 가면 그 칸(권한 상한 등)을 버리고 기반처럼 돈다."""
    base = json.loads((REGISTRY / "roster" / "codex.json").read_text(encoding="utf-8"))
    assert agent_specs.run_refusal(base) is None, "표지도 v2 칸도 없는 기반 편은 지금처럼 돈다"
    v1_with_ceiling = {**base, "harness": {**(base.get("harness") or {}), "permission": "plan"}}
    assert agent_specs.run_refusal(v1_with_ceiling) == (
        "Agent definition is invalid: harness.permission need schema 2 (agents built in Studio)")
    claims_base = {**_profile_doc("codex"), "provenance": {**(base.get("provenance") or {}), "made_as": "base"}}
    assert agent_specs.run_refusal(claims_base) == (
        "Agent definition is invalid: schema 2 is only for agents built in Studio")


def test_cannot_run_is_a_closed_reason_with_its_own_line():
    facts = {"candidate": "a", "enabled": True, "refusal": "Needs an account — choose one in Studio"}
    drop = assignment.pool_drop_reason(facts)
    assert drop == {"code": "cannot_run", "detail": None,
                    "message": "Cannot run yet — check this agent in Studio"}
    assert assignment.pool_drop_reason(facts, fallback=True)["code"] == "cannot_run", "템플릿 자신으로 돌아가는 길도 막는다"
    assert "cannot_run" in assignment.POOL_DROP_REASONS
    assert assignment.pool_drop_reason({**facts, "enabled": False})["code"] == "disabled", "꺼진 것이 먼저다"
