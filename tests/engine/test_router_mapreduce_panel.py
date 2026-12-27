"""Router · Map-Reduce · Critic Panel 모양의 팀 — mock 실행.

셋 다 엔진이 이미 아는 프리미티브(조건 분기 D33 · 스폰 · 병렬 그룹 · 교정 루프)의 조합이다. 출하 프리셋(D131)은 없어졌고,
같은 그래프를 `tests/_teams.py` 의 인라인 빌더(router · map_reduce · critic_panel · hierarchy)가 짓는다. 여기서 잠그는 것:
  - Router       고른 담당 하나만 돌고 나머지는 모델 호출 없이 건너뛴다. 목록 밖의 값은 run 을 실패시킨다(아무 담당도 안 돈 채
                 completed 가 되지 않는다). 다른 팀 안에 중첩 팀(org 블록)으로 넣어도 출구 하나로 다음 노드에 답이 닿는다.
  - Map-Reduce   항목 수만큼(상한까지) 인스턴스가 돌고, 취합자는 항목 목록과 결과를 같이 받는다. 실패한 항목은 건너뛰되
                 표식이 붙어 간다. 항목이 없으면 취합자만 돈다. 취합자(최종 노드)가 죽으면 failed 인 것은
                 `test_final_node_failure.py` 의 map_reduce 경우가 잰다.
  - Critic Panel 심사자 셋은 같은 초안을 서로 보지 않고 읽는다. 판정은 판정자 하나의 것이고 되돌림 엣지의 출발지다.
                 수정 상한을 다 쓰면 미해결이다.
실 모델은 부르지 않는다(mock 어댑터).
"""
from __future__ import annotations

import json
import re

import pytest

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, run
from _teams import critic_panel, hierarchy, map_reduce, router

FENCE = re.compile(r"<<<NABLA-UNTRUSTED:(\w+)>>>(.*?)<<</NABLA-UNTRUSTED:\1>>>", re.S)


def _edge(s: dict, a: str, b: str) -> dict:
    return next(e for e in s["graph"]["edges"] if e["from"] == a and e["to"] == b)


class Spy(MockAdapter):
    """부른 순서와 프롬프트를 적고, `dies` 에 든 노드는 실패시킨다."""

    def __init__(self, entry, seen, scripted=None, dies=()):
        super().__init__(entry, scripted=scripted or {})
        self._seen, self._dies = seen, set(dies)

    async def call(self, prompt, node_spec, ws, **kw):
        self._seen.append((node_spec["id"], prompt))
        if node_spec["id"] in self._dies:
            return AdapterResult(text="", duration=0.0, ok=False, error="boom")
        return await super().call(prompt, node_spec, ws, **kw)


def _run(struct, tmp_path, *, scripted=None, dies=(), query="ORIGINAL-QUERY"):
    seen: list = []
    out, _ = run(struct, tmp_path, query=query,
                 factory=lambda e: Spy(e, seen, scripted=scripted, dies=dies))
    return out, seen


def _ran(out) -> list[str]:
    return [e["node"] for e in out["node_executions"]]


def _input(prompt: str) -> str:
    """프롬프트의 불신 구역(상류 입력) — 역할 지시에 든 낱말과 섞이지 않게 여기만 본다."""
    return "\n".join(m.group(2) for m in FENCE.finditer(prompt))


# ── Router ─────────────────────────────────────────────────────────────
def test_the_router_works_as_a_block_inside_another_team(tmp_path):
    """출구가 하나라 어느 가지를 타도 그 답이 다음 노드에 닿는다 — 라우터 팀을 다른 팀의 중첩 팀(org 블록)으로 넣는다.

    하위 팀의 meta.status 는 testing 이다(draft 면 검증기가 'is a draft (unverified)' 경고를 낸다)."""
    from backend.composite import flatten_structure

    sub = router(sid="router-team")
    assert sub["meta"]["status"] == "testing"
    lookup = {"router-team": sub}.get
    wrapper = {"meta": {"id": "desk", "name": "Desk", "version": 1, "status": "draft"},
               "graph": {"nodes": [{"id": "desk", "kind": "org", "org_ref": "router-team"},
                                   {"id": "tail", "model": {"id": "codex"}, "role_prompt": "마무리하라"}],
                         "edges": [{"from": "desk", "to": "tail", "transfer": {"mode": "relay", "payload": "full"}}],
                         "final_output": "tail"},
               "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}
    v = validate_structure(wrapper, registry_dir=REGISTRY, structure_lookup=lookup)
    assert v.valid and not v.warnings, (v.errors, v.warnings)
    flat, _ = flatten_structure(wrapper, lookup)
    assert {"from": "desk.answer", "to": "tail", "transfer": {"mode": "relay", "payload": "full"}} in flat["graph"]["edges"]
    for route, specialist in (("research", "desk.researcher"), ("general", "desk.generalist")):
        seen: list = []
        verdict = json.dumps({"route": route, "reason": "r", "brief": "b"})
        out, _ = run(flat, tmp_path / route, factory=lambda e: Spy(e, seen, scripted={"desk.triage": [verdict]}))
        assert out["status"] == "completed", (route, out["status"])
        assert [nid for nid, _ in seen] == ["desk.triage", specialist, "tail"]
        assert f"{specialist} prose answer" in _input(dict(seen)["tail"])


@pytest.mark.parametrize("route,specialist", [
    ("code", "coder"), ("research", "researcher"), ("analysis", "analyst"), ("general", "generalist")])
def test_one_route_runs_one_specialist(tmp_path, route, specialist):
    verdict = json.dumps({"route": route, "reason": "REASON-MARK", "brief": "BRIEF-MARK"})
    out, seen = _run(router(), tmp_path, scripted={"triage": [verdict]})
    assert out["status"] == "completed"
    assert _ran(out) == ["triage", specialist, "answer"]
    assert [nid for nid, _ in seen] == ["triage", specialist], "모델 호출은 둘이다 — 출구는 코드다"
    assert sorted(out["skipped_nodes"]) == sorted({"coder", "researcher", "analyst", "generalist"} - {specialist})
    said = next(e["output_raw"] for e in out["node_executions"] if e["node"] == specialist)
    assert out["final_output_node"] == "answer" and out["final_output"] == said, "담당의 답이 그대로 최종 답이다"
    prompt = dict(seen)[specialist]
    assert "ORIGINAL-QUERY" in prompt, "담당은 원 질문을 직접 받는다 — 접수 담당의 정리에만 기대지 않는다"
    assert "BRIEF-MARK" in _input(prompt) and "REASON-MARK" in _input(prompt)


def test_a_route_outside_the_list_fails_the_run(tmp_path):
    """목록 밖의 값은 분기 조건 어느 것에도 안 맞는다 — 아무 담당도 안 돈 채 끝난 run 이 completed 가 되면 안 된다."""
    bogus = json.dumps({"route": "poetry", "reason": "r", "brief": "b"})
    out, _ = _run(router(), tmp_path, scripted={"triage": [bogus] * 4})
    assert out["status"] == "failed"
    assert set(_ran(out)) == {"triage"}
    assert not out["final_output"].strip()


# ── Map-Reduce ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("count,expected", [(1, 1), (3, 3), (6, 6), (8, 6)])
def test_one_instance_per_item_up_to_the_cap(tmp_path, count, expected):
    items = [f"ITEM-{i}" for i in range(count)]
    out, seen = _run(map_reduce(), tmp_path,
                     scripted={"splitter": [json.dumps({"items": items, "note": "NOTE-MARK"})]})
    assert out["status"] == "completed"
    assert _ran(out) == ["splitter", *[f"mapper#{i}" for i in range(expected)], "reducer"]
    for i in range(expected):
        given = _input(dict(seen)[f"mapper#{i}"])
        assert f"ITEM-{i}" in given and not any(f"ITEM-{j}" in given for j in range(count) if j != i), \
            "인스턴스는 자기 항목만 받는다"
    merged = _input(dict(seen)["reducer"])
    assert "NOTE-MARK" in merged and all(f"ITEM-{i}" in merged for i in range(count)), \
        "취합자는 상한에 잘린 항목까지 든 목록을 본다 — 처리하지 못한 항목을 말할 수 있어야 한다"
    assert merged.count("mock result") == expected


def test_no_items_means_only_the_reducer_speaks(tmp_path):
    out, seen = _run(map_reduce(), tmp_path,
                     scripted={"splitter": [json.dumps({"items": [], "note": "CANNOT-SPLIT"})]})
    assert out["status"] == "completed"
    assert _ran(out) == ["splitter", "reducer"]
    assert "CANNOT-SPLIT" in _input(dict(seen)["reducer"])


def test_a_failed_item_is_skipped_and_named(tmp_path):
    s = map_reduce()
    assert s["policy"]["on_node_failure"] == "skip"
    out, seen = _run(s, tmp_path, dies=("mapper#1",),
                     scripted={"splitter": [json.dumps({"items": ["ITEM-A", "ITEM-B", "ITEM-C"], "note": "n"})]})
    assert out["status"] == "completed"
    assert sorted((e["node"], e["status"]) for e in out["node_executions"] if e["node"].startswith("mapper")) == [
        ("mapper#0", "ok"), ("mapper#1", "failed"), ("mapper#2", "ok")]
    merged = _input(dict(seen)["reducer"])
    assert "(mapper#1 은 실패했다 — status=failed: boom." in merged and "2번째 자리" in merged
    assert "mapper#0 은 실패했다" not in merged and "mapper#2 은 실패했다" not in merged
    assert merged.count("mock result") == 2


# ── 구조화 페이로드의 실패한 인스턴스 표식(엔진) ───────────────────────
def test_the_marker_reaches_an_aggregating_leader_through_a_structured_payload(tmp_path):
    """hierarchy 의 집계 엣지는 구조화 페이로드다 — 실패한 인스턴스가 목록의 `null` 로만 가면 리더는 실패를 모른다."""
    s = hierarchy()
    s["policy"]["on_node_failure"] = "skip"
    s["policy"]["retry_per_node"] = 0
    assert _edge(s, "worker", "leader")["transfer"]["payload"] == "structured_json"
    seen: list = []
    out, _ = run(s, tmp_path, factory=lambda e: Spy(e, seen, dies=("worker#0",)))
    assert out["status"] == "completed"
    merge = _input([p for nid, p in seen if nid == "leader"][1])
    assert "(worker#0 은 실패했다 — status=failed: boom." in merge and "worker#1 은 실패했다" not in merge


def test_no_marker_when_every_instance_answered(tmp_path):
    _, seen = _run(map_reduce(), tmp_path,
                   scripted={"splitter": [json.dumps({"items": ["a", "b"], "note": "n"})]})
    assert "실패했다" not in _input(dict(seen)["reducer"])


# ── Critic Panel ───────────────────────────────────────────────────────
CRITICS = ["critic_accuracy", "critic_completeness", "critic_risk"]


def _review(mark: str) -> str:
    return json.dumps({"severity": "blocking", "findings": [mark], "unverified": []})


def test_critics_read_the_same_draft_and_not_each_other(tmp_path):
    scripted = {"critic_accuracy": [_review("ACC-1"), _review("ACC-2")],
                "critic_completeness": [_review("COM-1"), _review("COM-2")],
                "critic_risk": [_review("RSK-1"), _review("RSK-2")],
                "gatekeeper": [json.dumps({"verdict": "fail", "blocking": ["BLOCK-MARK"], "feedback": "FEED-MARK"}),
                               json.dumps({"verdict": "pass", "blocking": [], "feedback": "ok"})]}
    out, seen = _run(critic_panel(), tmp_path, scripted=scripted)
    assert out["status"] == "completed" and not out["outcome"]["unresolved"]
    assert [nid for nid, _ in seen] == ["writer", *CRITICS, "gatekeeper", "writer", *CRITICS, "gatekeeper"]
    assert out["loop_counts"] == {"gatekeeper->writer": 1}
    marks = {"critic_accuracy": "ACC", "critic_completeness": "COM", "critic_risk": "RSK"}
    for nid, prompt in seen:
        given = _input(prompt)
        if nid in marks:
            others = [m for c, m in marks.items() if c != nid]
            assert not any(f"{m}-" in given for m in others), f"{nid} 가 다른 심사자의 결과를 봤다"
            assert "BLOCK-MARK" not in given, "심사자는 앞 판정에 기대지 않고 초안을 다시 읽는다"
            assert "writer prose answer" in given
    first_gate, second_gate = [_input(p) for nid, p in seen if nid == "gatekeeper"]
    assert all(f"{m}-1" in first_gate for m in marks.values()) and "writer prose answer (call#0)" in first_gate
    assert all(f"{m}-2" in second_gate for m in marks.values()) and "writer prose answer (call#1)" in second_gate
    rewrite = [p for nid, p in seen if nid == "writer"][1]
    assert "[검증 피드백]" in rewrite and "BLOCK-MARK" in rewrite and "FEED-MARK" in rewrite
    assert out["final_output"] == "[claude-code] writer prose answer (call#1)."


def test_a_pass_ends_the_run_after_one_round(tmp_path):
    ok = json.dumps({"verdict": "pass", "blocking": [], "feedback": "f"})
    out, _ = _run(critic_panel(), tmp_path, scripted={"gatekeeper": [ok]})
    assert out["status"] == "completed" and _ran(out) == ["writer", *CRITICS, "gatekeeper"]
    assert out["outcome"]["verifier_verdict"] == "pass" and not out["outcome"]["unresolved"]


def test_running_out_of_revisions_is_unresolved_not_passed(tmp_path):
    no = json.dumps({"verdict": "fail", "blocking": ["x"], "feedback": "STILL-WRONG"})
    out, _ = _run(critic_panel(), tmp_path, scripted={"gatekeeper": [no] * 5})
    assert _ran(out).count("writer") == 3 and _ran(out).count("gatekeeper") == 3
    (left,) = out["outcome"]["unresolved"]
    assert left["edge"] == "gatekeeper->writer" and left["last_verdict"] == "fail"
    assert left["iterations"] == left["max_iterations"] == 2
    assert out["outcome"]["verifier_verdict"] == "fail"


def test_a_dead_critic_stops_the_run(tmp_path):
    """심사 하나가 빠진 채 통과 판정이 나면 그 관점은 심사된 적이 없다 — 이 팀은 건너뛰지 않고(abort) 멈춘다."""
    s = critic_panel()
    assert s["policy"]["on_node_failure"] == "abort"
    out, _ = _run(s, tmp_path, dies=("critic_risk",))
    assert out["status"] == "failed"
    assert "gatekeeper" not in _ran(out)
