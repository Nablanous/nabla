"""조직 블록(kind=org, D26) 검증 — 평탄화 컴파일러 + validator 규칙 + 실행 E2E.

핵심 명제: 실행기는 무수정 — 조직 블록은 run 시작 전에 `<블록id>.<내부id>` 로
인라인 전개되고, 실행기 상태(loop_counts·재개·이벤트)는 문자열 키라 자연 동작한다.

블록은 org 하나다. 옛 패턴 블록(kind method · 개명 전 component)은 빌더와 함께 없어졌고, 맨 아래 절이
"저장도 실행도 그 노드를 에이전트로 흘려보내지 않는다" 와 "그 시절 run 스냅샷은 계속 열리고 재개된다" 를 잠근다.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from httpx import ASGITransport, AsyncClient

from _teams import solo
from backend import composite, sessions, storage
from backend.composite import CompositeError, flatten_structure
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

MODELS = [
    # submodels 는 번들 가져오기 검증(D117 — 폼 등록과 같은 규칙: 기본 모델이 목록 안)이 요구한다
    {"id": "test-api", "provider": "t", "interface": "api", "tier": "mid",
     "api": {"format": "openai_compat", "base_url": "http://localhost:9",
             "api_key_env": "NABLA_TEST_KEY", "model": "m"}, "submodels": ["m"]},
]


def _node(nid, prompt="일해라", **kw):
    return {"id": nid, "model": {"id": "test-api"}, "role_prompt": prompt, **kw}


def _edge(a, b, **kw):
    return {"from": a, "to": b, "transfer": {"mode": "relay", "payload": "full"}, **kw}


def _struct(sid, nodes, edges, final, status="testing", policy=None):
    return {"meta": {"id": sid, "name": sid, "status": status},
            "graph": {"nodes": nodes, "edges": edges, "final_output": final},
            "policy": policy or {}}


# team: a → b (entry=a, exit=b)
TEAM = _struct("team", [_node("a"), _node("b")], [_edge("a", "b")], "b")
# wrapper: intro → [T=team] → outro
WRAPPER = _struct("wrapper", [
    _node("intro"),
    {"id": "T", "kind": "org", "org_ref": "team"},
    _node("outro"),
], [_edge("intro", "T"), _edge("T", "outro")], "outro")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    (tmp_path / "registry").mkdir()
    (tmp_path / "registry" / "models.json").write_text(json.dumps(MODELS), encoding="utf-8")
    sd = tmp_path / "structures"           # 사용자가 저장한 팀의 자리(source saved)
    sd.mkdir(parents=True)
    for s in (TEAM, WRAPPER):
        (sd / f"{s['meta']['id']}.json").write_text(json.dumps(s), encoding="utf-8")
    return tmp_path


def _lookup(*extra):
    """storage 없이 순수 룩업 — extra 구조를 dict 로 주입."""
    table = {s["meta"]["id"]: s for s in (TEAM, WRAPPER) + extra}
    return lambda sid: json.loads(json.dumps(table.get(sid))) if sid in table else None


# ── 평탄화 ──────────────────────────────────────────────────────────
def test_flatten_basic():
    flat, warns = flatten_structure(json.loads(json.dumps(WRAPPER)), _lookup())
    ids = {n["id"] for n in flat["graph"]["nodes"]}
    assert ids == {"intro", "T.a", "T.b", "outro"}
    edges = {(e["from"], e["to"]) for e in flat["graph"]["edges"]}
    assert ("intro", "T.a") in edges       # 들어오는 엣지 → entry
    assert ("T.b", "outro") in edges       # 나가는 엣지 → exit 에서
    assert ("T.a", "T.b") in edges         # 내부 엣지 보존
    assert flat["graph"]["final_output"] == "outro"
    exp = flat["meta"]["expansion"]
    assert exp["composites"]["T"] == {"ref": "team", "entries": ["T.a"], "exit": "T.b"}
    assert exp["source"]["graph"]["nodes"][1]["kind"] == "org"  # 원본 보존
    assert warns == []
    # 평탄 구조엔 org 노드 없음 → 재평탄화는 no-op(멱등)
    flat2, _ = flatten_structure(flat, _lookup())
    assert flat2 is flat


def test_flatten_no_composites_identity():
    s = json.loads(json.dumps(TEAM))
    flat, warns = flatten_structure(s, _lookup())
    assert flat is s and warns == []


def test_flatten_briefing_injected():
    w = json.loads(json.dumps(WRAPPER))
    w["graph"]["nodes"][1]["role_prompt"] = "추진 시스템에 집중하라"
    flat, _ = flatten_structure(w, _lookup())
    entry = next(n for n in flat["graph"]["nodes"] if n["id"] == "T.a")
    assert entry["role_prompt"].startswith("[상위 조직 브리핑 — T]\n추진 시스템에 집중하라")
    # 비-entry 노드는 브리핑 미주입
    other = next(n for n in flat["graph"]["nodes"] if n["id"] == "T.b")
    assert "브리핑" not in other["role_prompt"]


def _debate_team():
    """진입이 둘인 팀 — debater_a · debater_b 가 병렬 그룹 debate_round 로 2라운드를 돌고 synthesizer 가 합친다."""
    t = _struct("debate-team", [_node("debater_a"), _node("debater_b"), _node("synthesizer")],
                [_edge("debater_a", "synthesizer"), _edge("debater_b", "synthesizer")], "synthesizer")
    t["graph"]["parallel_groups"] = [{"id": "debate_round", "nodes": ["debater_a", "debater_b"], "rounds": 2}]
    return t


def test_flatten_namespaces_a_team_with_a_parallel_group():
    """병렬 그룹을 품은 팀을 블록으로 — 블록을 앞에 선언해도 전개된 노드는 비블록 노드 뒤에 붙고, 들어오는 엣지는 진입마다
    복제되고, 출구가 final_output 으로 승격되고, 그룹은 id 와 멤버가 함께 네임스페이스를 받는다. 다시 평탄화하면 그대로다."""
    w = _struct("w", [{"id": "deb", "kind": "org", "org_ref": "debate-team"}, _node("intro", "정리")],
                [_edge("intro", "deb")], "deb")
    flat, _ = flatten_structure(w, _lookup(_debate_team()))
    ids = [n["id"] for n in flat["graph"]["nodes"]]
    assert ids == ["intro", "deb.debater_a", "deb.debater_b", "deb.synthesizer"]
    edges = [(e["from"], e["to"]) for e in flat["graph"]["edges"]]
    assert ("intro", "deb.debater_a") in edges and ("intro", "deb.debater_b") in edges   # 각 entry 로 복제(fan-in)
    assert flat["graph"]["final_output"] == "deb.synthesizer"
    assert flat["graph"]["parallel_groups"] == [
        {"id": "deb.debate_round", "nodes": ["deb.debater_a", "deb.debater_b"], "rounds": 2}]
    again, _ = flatten_structure(flat, _lookup(_debate_team()))     # 재전개는 멱등(이미 평탄한 구조)
    assert [n["id"] for n in again["graph"]["nodes"]] == ids


def test_flatten_briefing_reaches_every_entry():
    """브리핑은 진입 노드 **전부**에 붙고(진입이 둘인 팀) 진입이 아닌 노드에는 안 붙는다."""
    w = _struct("w", [{"id": "deb", "kind": "org", "org_ref": "debate-team",
                       "role_prompt": "우주 추진 관점으로"}], [], "deb")
    flat, _ = flatten_structure(w, _lookup(_debate_team()))
    by = {n["id"]: n for n in flat["graph"]["nodes"]}
    for entry in ("deb.debater_a", "deb.debater_b"):
        assert by[entry]["role_prompt"].startswith("[상위 조직 브리핑 — deb]\n우주 추진 관점으로"), by[entry]
    assert "우주 추진 관점으로" not in by["deb.synthesizer"]["role_prompt"]


def test_flatten_nested():
    team2 = _struct("team2", [{"id": "U", "kind": "org", "org_ref": "team"}], [], "U")
    wrapper2 = _struct("wrapper2", [
        _node("start"), {"id": "V", "kind": "org", "org_ref": "team2"},
    ], [_edge("start", "V")], "V")
    flat, _ = flatten_structure(wrapper2, _lookup(team2))
    ids = {n["id"] for n in flat["graph"]["nodes"]}
    assert ids == {"start", "V.U.a", "V.U.b"}          # 중첩 네임스페이스 연쇄
    assert flat["graph"]["final_output"] == "V.U.b"
    exp = flat["meta"]["expansion"]["composites"]
    assert exp["V"]["exit"] == "V.U.b"
    assert exp["V.U"] == {"ref": "team", "entries": ["V.U.a"], "exit": "V.U.b"}


def test_flatten_cycle_and_depth():
    a = _struct("cyc-a", [{"id": "x", "kind": "org", "org_ref": "cyc-b"}], [], "x")
    b = _struct("cyc-b", [{"id": "y", "kind": "org", "org_ref": "cyc-a"}], [], "y")
    with pytest.raises(CompositeError, match="Circular organization reference"):
        flatten_structure(a, _lookup(a, b))
    selfref = _struct("selfy", [{"id": "s", "kind": "org", "org_ref": "selfy"}], [], "s")
    with pytest.raises(CompositeError, match="Circular organization reference"):
        flatten_structure(selfref, _lookup(selfref))


def test_flatten_depth_limit(monkeypatch):
    monkeypatch.setattr(composite, "MAX_DEPTH", 1)
    lvl2 = _struct("lvl2", [{"id": "L", "kind": "org", "org_ref": "team"}], [], "L")
    lvl1 = _struct("lvl1", [{"id": "K", "kind": "org", "org_ref": "lvl2"}], [], "K")
    with pytest.raises(CompositeError, match="nesting deeper"):
        flatten_structure(lvl1, _lookup(lvl2))


def test_flatten_missing_ref():
    w = json.loads(json.dumps(WRAPPER))
    w["graph"]["nodes"][1]["org_ref"] = "ghost"
    with pytest.raises(CompositeError, match="ghost"):
        flatten_structure(w, _lookup())


def test_flatten_self_loop_becomes_exit_to_entry():
    w = json.loads(json.dumps(WRAPPER))
    w["graph"]["edges"].append(_edge("T", "T", condition="output.verdict == 'fail'",
                                     max_iterations=3))
    flat, _ = flatten_structure(w, _lookup())
    loop = next(e for e in flat["graph"]["edges"] if e.get("condition"))
    assert (loop["from"], loop["to"]) == ("T.b", "T.a")  # exit → entry(조직 반복)
    assert loop["max_iterations"] == 3


def test_flatten_fanin_duplicates_to_entries():
    multi = _struct("multi", [_node("e1"), _node("e2"), _node("j")],
                    [_edge("e1", "j"), _edge("e2", "j")], "j")
    w = _struct("w", [_node("intro"), {"id": "M", "kind": "org", "org_ref": "multi"}],
                [_edge("intro", "M")], "M")
    flat, _ = flatten_structure(w, _lookup(multi))
    edges = {(e["from"], e["to"]) for e in flat["graph"]["edges"]}
    assert ("intro", "M.e1") in edges and ("intro", "M.e2") in edges  # 각 entry 로 복제


def test_flatten_multi_entry_loopback_rejected():
    multi = _struct("multi", [_node("e1"), _node("e2"), _node("j")],
                    [_edge("e1", "j"), _edge("e2", "j")], "j")
    w = _struct("w", [{"id": "M", "kind": "org", "org_ref": "multi"}, _node("check")],
                [_edge("M", "check"), _edge("check", "M", condition="output.v == 'f'")],
                "check")
    with pytest.raises(CompositeError, match="multi-entry"):
        flatten_structure(w, _lookup(multi))


def test_flatten_policy_merge():
    team_ws = json.loads(json.dumps(TEAM))
    team_ws["meta"]["id"] = "team-ws"
    team_ws["policy"] = {"workspace": "required", "max_total_calls": 10}
    w = _struct("w", [{"id": "T", "kind": "org", "org_ref": "team-ws"}], [], "T",
                policy={"max_total_calls": 100})
    flat, warns = flatten_structure(w, _lookup(team_ws))
    assert flat["policy"]["workspace"] == "required"      # 유일한 자동 승격
    assert flat["policy"]["max_total_calls"] == 100       # 상위 우선
    assert any("workspace" in x for x in warns)
    assert any("max_total_calls" in x for x in warns)


def test_flatten_duplicate_id_backstop():
    # 저작 노드 id 가 전개 결과와 충돌 — validator 예약문자 규칙의 백스톱
    w = _struct("w", [_node("T.a"), {"id": "T", "kind": "org", "org_ref": "team"}], [], "T")
    with pytest.raises(CompositeError, match="collision"):
        flatten_structure(w, _lookup())


# ── 적대 리뷰 수정 회귀(2026-07-13) ─────────────────────────────────
def test_loop_classification_consistent_between_validator_and_flatten():
    """[리뷰3] 루프 분류는 원 그래프 1회 스냅샷 — 조직 전개 순서로 재분류돼
    '검증 통과·실행 400' 이 갈리던 순서 의존 제거."""
    single = _struct("single", [_node("s1")], [], "s1")
    multi = _struct("multi", [_node("e1"), _node("e2"), _node("j")],
                    [_edge("e1", "j"), _edge("e2", "j")], "j")
    # 노드 순서 [B(단일), A(다중), start] — 사이클 A↔B 에서 DFS 가 A→B 를 back 으로 분류
    w = _struct("w", [
        {"id": "B", "kind": "org", "org_ref": "single"},
        {"id": "A", "kind": "org", "org_ref": "multi"},
        _node("start"),
    ], [
        _edge("A", "B", max_iterations=2),
        _edge("B", "A", max_iterations=2),
        _edge("start", "A"),
    ], "B")
    res = validate_structure(w, registry_dir="/nonexistent-registry",
                             structure_lookup=_lookup(single, multi))
    flat_ok = True
    try:
        flatten_structure(json.loads(json.dumps(w)), _lookup(single, multi))
    except CompositeError:
        flat_ok = False
    # 계약: 두 판정이 반드시 일치(둘 다 허용이든 둘 다 거부든)
    assert res.valid == flat_ok
    # 평탄 결과에 내부 마커(__loop)가 새지 않아야 함(스키마 오염 방지)
    if flat_ok:
        flat, _ = flatten_structure(json.loads(json.dumps(w)), _lookup(single, multi))
        assert not any("__loop" in e for e in flat["graph"]["edges"])


def test_validator_effective_entries_nested():
    """[리뷰4] 중첩 org entry 는 전개 후 개수로 — 자기루프가 검증만 통과하던 불일치 제거."""
    multi = _struct("multi", [_node("e1"), _node("e2"), _node("j")],
                    [_edge("e1", "j"), _edge("e2", "j")], "j")
    shell = _struct("shell", [{"id": "M", "kind": "org", "org_ref": "multi"}], [], "M")
    # shell 의 전개 전 entry 는 1개(M)지만 전개 후엔 2개 — 자기루프는 거부돼야 함
    w = _struct("w", [{"id": "S", "kind": "org", "org_ref": "shell"}],
                [_edge("S", "S", max_iterations=2)], "S")
    res = validate_structure(w, registry_dir="/nonexistent-registry",
                             structure_lookup=_lookup(multi, shell))
    assert any("multi-entry" in e for e in res.errors)
    with pytest.raises(CompositeError, match="multi-entry"):
        flatten_structure(json.loads(json.dumps(w)), _lookup(multi, shell))


def test_validator_exit_chain_resolved_no_false_warning():
    """[리뷰5] 출구가 중첩 org 여도 실제 agent exit 계약으로 판정 — false-positive 경고 제거."""
    jsonteam = _struct("jsonteam", [
        _node("a", output_contract="structured_json", output_schema={"verdict": "str"}),
    ], [], "a")
    shell = _struct("shell2", [{"id": "J", "kind": "org", "org_ref": "jsonteam"}], [], "J")
    # fix →(정방향) S, S →(루프백 cond) fix — 조건 루프의 source 가 조직 블록 S.
    # 노드 순서 [fix, S] 로 DFS 가 S→fix 를 back 으로 분류하게 구성.
    w = _struct("w", [
        _node("fix"), {"id": "S", "kind": "org", "org_ref": "shell2"},
    ], [
        _edge("fix", "S"),
        _edge("S", "fix", condition="output.verdict == 'fail'"),
    ], "fix")
    res = validate_structure(w, registry_dir="/nonexistent-registry",
                             structure_lookup=_lookup(jsonteam, shell))
    # 출구 체인(S→shell2→jsonteam.a)이 structured_json 이므로 prose 경고가 없어야 함
    assert not any("only evaluated when" in x for x in res.warnings), res.warnings


# ── 적대 리뷰 수정 회귀(2026-07-20, D33 교차) ───────────────────────
def _branchy_org(final_output="A", final_outputs=None, ref="team"):
    """R 라우터 → A(단순) | ORG(조직 블록) 분기 + 다중 종착점(D33) 선언."""
    return {
        "meta": {"id": "w-branch", "name": "w-branch", "status": "testing"},
        "graph": {
            "nodes": [
                {"id": "R", "model": {"id": "test-api"}, "role_prompt": "분류",
                 "output_contract": "structured_json",
                 "output_schema": {"route": "a|org", "reason": "str"}},
                _node("A"),
                {"id": "ORG", "kind": "org", "org_ref": ref},
            ],
            "edges": [
                _edge("R", "A", condition="output.route == 'a'"),
                _edge("R", "ORG", condition="output.route == 'org'"),
            ],
            "final_output": final_output,
            "final_outputs": final_outputs or ["A", "ORG"],
        },
        "policy": {},
    }


def test_flatten_rewrites_final_outputs():
    """[리뷰3] 조직 블록을 final_outputs 후보로 선언 — flatten 이 후보도 exit 로
    재작성해 '저장 통과·실행 400'(평탄 재검증 '실재 노드 아님') 분열이 사라진다."""
    flat, _ = flatten_structure(_branchy_org(), _lookup())
    assert flat["graph"]["final_outputs"] == ["A", "ORG.b"]
    # main.py POST /runs 의 평탄 재검증과 동일 — 이전엔 'ORG 실재 아님' 에러로 400
    res = validate_structure(flat, registry_dir="/nonexistent-registry")
    assert res.valid, res.errors

    # final_output 자체가 조직 블록인 변형 — 2중 에러(실재 아님+목록에 없음)도 해소
    flat2, _ = flatten_structure(
        _branchy_org(final_output="ORG", final_outputs=["ORG", "A"]), _lookup())
    assert flat2["graph"]["final_output"] == "ORG.b"
    assert flat2["graph"]["final_outputs"] == ["ORG.b", "A"]
    res2 = validate_structure(flat2, registry_dir="/nonexistent-registry")
    assert res2.valid, res2.errors


def test_flattened_org_final_candidate_runs(tmp_path):
    """[리뷰3] 평탄화된 org-final 후보 구조가 실제 실행돼 org exit 가 최종 출력이 된다."""
    from backend.executor.team_runner import TeamRunner

    flat, _ = flatten_structure(
        _branchy_org(final_output="ORG", final_outputs=["ORG", "A"]), _lookup())
    runner = TeamRunner(
        flat, "질문", registry_dir=tmp_path, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e, scripted={
            "R": [json.dumps({"route": "org", "reason": "t"}, ensure_ascii=False)]}),
        models=MODELS, timeout_grace=0.0,
    )
    run = asyncio.run(runner.run())
    assert run["status"] == "completed"
    assert run["final_output_node"] == "ORG.b"
    assert run["skipped_nodes"] == ["A"]


def test_validator_rejects_conditional_edge_into_group_entry_org():
    """[리뷰4] 조건 엣지 → 병렬그룹-entry 조직(debate 형): flatten 이 엣지를 entry 로
    복제해 '조건 엣지 → 그룹 멤버'(v1 금지)가 되므로 저장 시점 ERROR 로 앞당긴다."""
    deb = _struct("deb", [_node("d1"), _node("d2"), _node("judge")],
                  [_edge("d1", "judge"), _edge("d2", "judge")], "judge")
    deb["graph"]["parallel_groups"] = [{"id": "pg", "nodes": ["d1", "d2"]}]
    w = _branchy_org(ref="deb")
    res = _validate(w, deb)
    assert any("parallel group" in e and "ORG" in e for e in res.errors), res.errors
    # 평탄 재검증도 같은 구조를 거부(§5) — 두 판정 일치(저장 OK·실행 400 분열 제거)
    flat, _ = flatten_structure(json.loads(json.dumps(w)), _lookup(deb))
    fres = validate_structure(flat, registry_dir="/nonexistent-registry")
    assert not fres.valid and any("parallel group" in e for e in fres.errors)

    # 무조건 엣지는 여전히 허용(그룹은 통째 스킵 의미론이라 충돌 없음)
    w_ok = _branchy_org(ref="deb")
    for e in w_ok["graph"]["edges"]:
        e.pop("condition", None)
    assert not any("parallel group" in e for e in _validate(w_ok, deb).errors)

    # 중첩: entry 가 org 이고 그 (전개된) entry 가 그룹 멤버인 경우도 재귀 감지
    shell = _struct("deb-shell", [{"id": "N", "kind": "org", "org_ref": "deb"}], [], "N")
    res2 = _validate(_branchy_org(ref="deb-shell"), deb, shell)
    assert any("parallel group" in e for e in res2.errors), res2.errors


# ── validator 규칙 (§7c) ────────────────────────────────────────────
def _validate(s, *extra):
    # registry 미존재 경로 → 참조 검증은 경고로 생략(순수 조직 블록 규칙만 검사)
    return validate_structure(s, registry_dir="/nonexistent-registry",
                              structure_lookup=_lookup(*extra))


def test_validator_schema_split():
    # org 노드는 model/role_prompt 없이 통과, agent 는 여전히 필수
    assert _validate(WRAPPER).valid
    bad = json.loads(json.dumps(WRAPPER))
    del bad["graph"]["nodes"][1]["org_ref"]
    assert any("org_ref" in e for e in _validate(bad).errors)
    bad2 = json.loads(json.dumps(TEAM))
    del bad2["graph"]["nodes"][0]["role_prompt"]
    assert not _validate(bad2).valid


def test_validator_missing_ref_and_cycle():
    w = json.loads(json.dumps(WRAPPER))
    w["graph"]["nodes"][1]["org_ref"] = "ghost"
    assert any("ghost" in e and "not found" in e for e in _validate(w).errors)

    a = _struct("cyc-a", [{"id": "x", "kind": "org", "org_ref": "cyc-b"}], [], "x")
    b = _struct("cyc-b", [{"id": "y", "kind": "org", "org_ref": "cyc-a"}], [], "y")
    res = _validate(a, a, b)
    assert any("circular organization reference" in e for e in res.errors)


def test_validator_reserved_chars_scoped():
    # 조직 블록 없는 구조는 '.' id 허용(하위호환)
    plain = _struct("p", [_node("v1.2")], [], "v1.2")
    assert _validate(plain).valid
    # 조직 블록이 있으면 예약 문자 금지
    w = _struct("w", [_node("bad.id"), {"id": "T", "kind": "org", "org_ref": "team"}],
                [_edge("bad.id", "T")], "T")
    assert any("reserved separators" in e for e in _validate(w).errors)
    # 하위 조직의 id 도 검사
    dotted = _struct("dotted", [_node("in.ner")], [], "in.ner")
    w2 = _struct("w2", [{"id": "T", "kind": "org", "org_ref": "dotted"}], [], "T")
    assert any("reserved separators" in e for e in _validate(w2, dotted).errors)


def test_validator_forbidden_combos():
    w = json.loads(json.dumps(WRAPPER))
    w["graph"]["nodes"][1]["model"] = {"id": "test-api"}     # agent 전용 필드
    w["graph"]["nodes"][1]["is_template"] = True
    res = _validate(w)
    assert any("agent-only fields" in e for e in res.errors)

    w2 = json.loads(json.dumps(WRAPPER))
    w2["graph"]["parallel_groups"] = [{"id": "g", "nodes": ["T"]}]
    assert any("cannot be a member of a parallel group" in e for e in _validate(w2).errors)

    w3 = json.loads(json.dumps(WRAPPER))
    w3["graph"]["nodes"].append(_node("lead", output_contract="structured_json",
                                      output_schema={"items": "list"}))
    w3["graph"]["edges"].append(
        _edge("lead", "T", spawn={"from_field": "items", "max_instances": 2}))
    assert any("not allowed as a fan-out target" in e for e in _validate(w3).errors)


def test_validator_draft_sub_warning():
    draft = json.loads(json.dumps(TEAM))
    draft["meta"]["id"] = "draft-team"
    draft["meta"]["status"] = "draft"
    w = _struct("w", [{"id": "T", "kind": "org", "org_ref": "draft-team"}], [], "T")
    res = _validate(w, draft)
    assert res.valid and any("is a draft (unverified)" in x for x in res.warnings)


def test_validator_sub_errors_promoted():
    broken = _struct("broken", [_node("a")], [], "nope")  # final_output 실재 X
    w = _struct("w", [{"id": "T", "kind": "org", "org_ref": "broken"}], [], "T")
    res = _validate(w, broken)
    assert any("Organization block 'T'→'broken'" in e and "final_output" in e
               for e in res.errors)


# ── 실행 E2E (mock) — 실행기 무수정으로 평탄 구조가 그대로 돈다 ──────
@pytest.fixture
def app(root):
    from backend.main import create_app

    a = create_app()
    a.state.adapter_factory = lambda e: MockAdapter(e)
    return a


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _wait_done(c, rid, tries=300):
    for _ in range(tries):
        r = (await c.get(f"/api/runs/{rid}")).json()
        if r.get("status") not in (None, "running"):
            return r
        await asyncio.sleep(0.02)
    raise AssertionError("run 미완료")


async def test_api_run_with_composite(app):
    async with await _c(app) as c:
        # 빌더 실시간 검증도 조직 블록 참조를 해석
        v = (await c.post("/api/structures/validate", json=WRAPPER)).json()
        assert v["valid"] is True

        r = await c.post("/api/runs", json={"structure_id": "wrapper", "query": "질문"})
        assert r.status_code == 200
        run = await _wait_done(c, r.json()["run_id"])
        assert run["status"] == "completed"
        # run.json = 평탄 스냅샷 + expansion(원본·매핑)
        ids = {e["node"] for e in run["node_executions"]}
        assert {"intro", "T.a", "T.b", "outro"} <= ids
        exp = run["structure"]["meta"]["expansion"]
        assert exp["composites"]["T"]["exit"] == "T.b"
        assert exp["source"]["meta"]["id"] == "wrapper"

        # 참조 소실 시 실행이 검증 단계에서 깨끗하게 거부되는지(인라인 구조로 재현)
        bad = json.loads(json.dumps(WRAPPER))
        bad["graph"]["nodes"][1]["org_ref"] = "ghost"
        r2 = await c.post("/api/runs", json={"structure": bad, "query": "q"})
        assert r2.status_code == 400 and "ghost" in r2.json()["detail"]


# ── 번들 정합 (M4: 재귀 폐포 + 조건부 fv) ───────────────────────────
def test_bundle_nested_export_import(root, tmp_path, monkeypatch):
    import io
    import zipfile

    from backend import bundle

    data = bundle.build_bundle_zip("wrapper")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert "structures/team.json" in names  # 하위 조직 동봉
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format_version"] == 2  # 중첩 포함 → fv 승격
        assert manifest["includes"]["nested_structures"] == ["team"]
        models = json.loads(zf.read("models_required.json"))
        assert {m["id"] for m in models} == {"test-api"}  # 폐포 합집합

    # 중첩 없는 번들은 fv=1 유지(구버전 호환)
    with zipfile.ZipFile(io.BytesIO(bundle.build_bundle_zip("team"))) as zf:
        assert json.loads(zf.read("manifest.json"))["format_version"] == 1

    # 빈 인스턴스로 이식 → 하위 조직까지 복원되고 검증 통과
    dst = tmp_path / "dst"
    (dst / "registry").mkdir(parents=True)
    (dst / "registry" / "models.json").write_text("[]", encoding="utf-8")
    monkeypatch.setenv("NABLA_ROOT", str(dst))
    probe = bundle.import_bundle_zip(data, dry_run=True)
    assert probe["nested"] == [{"id": "team", "exists": False, "identical": False}]
    res = bundle.import_bundle_zip(data)
    assert res["added_structures"] == ["team"]
    assert storage.get_structure("team") is not None
    flat, _ = flatten_structure(storage.get_structure("wrapper"), storage.get_structure)
    assert {n["id"] for n in flat["graph"]["nodes"]} == {"intro", "T.a", "T.b", "outro"}


def test_bundle_nested_conflict_fork_rewrites_refs(root, tmp_path, monkeypatch):
    from backend import bundle

    data = bundle.build_bundle_zip("wrapper")
    dst = tmp_path / "dst"
    (dst / "registry").mkdir(parents=True)
    (dst / "registry" / "models.json").write_text(json.dumps(MODELS), encoding="utf-8")
    sd = dst / "structures"
    sd.mkdir(parents=True)
    # dst 의 team 는 같은 id·다른 내용(노드 1개) — fork + 참조 재작성돼야 함
    other_team = _struct("team", [_node("solo")], [], "solo")
    (sd / "team.json").write_text(json.dumps(other_team), encoding="utf-8")
    monkeypatch.setenv("NABLA_ROOT", str(dst))

    res = bundle.import_bundle_zip(data)
    assert len(res["added_structures"]) == 1
    forked = res["added_structures"][0]
    assert forked.startswith("team-import-")
    # 로컬 team 는 비파괴 보존
    assert storage.get_structure("team")["graph"]["nodes"][0]["id"] == "solo"
    # 메인 wrapper 의 org_ref 가 fork 된 id 로 재작성됨
    w = storage.get_structure("wrapper")
    assert next(n for n in w["graph"]["nodes"] if n.get("kind") == "org")["org_ref"] == forked

    # 재이식은 fork 의미론상 새 복사본을 또 만든다(메인 구조 fork 와 동일 — 비파괴 우선)
    res2 = bundle.import_bundle_zip(data)
    assert len(res2["added_structures"]) == 1
    assert res2["structure"]["meta"]["id"].startswith("wrapper-import-")


async def test_api_run_composite_resume(app):
    """평탄 스냅샷 재개 — 완료 노드 스킵이 네임스페이스 id 로 성립."""
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={"structure_id": "wrapper", "query": "q"})
        run = await _wait_done(c, r.json()["run_id"])
        storage.update_run(run["run_id"], {"status": "stopped"})
        r2 = await c.post(f"/api/runs/{run['run_id']}/resume")
        assert r2.status_code == 200
        run2 = await _wait_done(c, r2.json()["run_id"])
        assert run2["status"] == "completed"
        assert run2["resumed_from"] == run["run_id"]
        # 전 노드 완료 스냅샷 재개 → 새 모델 호출 없이 복원(스킵)만으로 종료
        assert run2["totals"]["calls"] == 0
        assert run2["final_output"] == run["final_output"]


# ── 옛 패턴 블록(kind method · 개명 전 component) — 저장도 실행도 막는다 ──
# 빌더(옛 backend/methods.py)가 없어 그 노드는 전개할 수 없다. 평탄기가 그냥 통과시키면 model 없는 노드가 에이전트처럼
# 실행기까지 내려간다. 그래서 검증기(저장)와 평탄기(실행)가 같은 문구로 막는다 — 앞의 `Node '<id>'` 는 캔버스가 읽는다.
LEGACY = "pattern blocks were removed — replace this node with agent nodes"


def _legacy(kind="method", *, behind_router=False):
    """옛 패턴 블록 하나가 최종 노드인 팀 — 홀로 있거나, 조건 분기(라우터) 뒤에 있거나."""
    block = {"id": "deb", "kind": kind, "method_id": "debate", "params": {}}
    if not behind_router:
        return _struct("legacy", [block], [], "deb")
    router = _node("router", "분류", output_contract="structured_json", output_schema={"route": "a|b"})
    return _struct("legacy", [block, router], [_edge("router", "deb", condition="output.route == 'a'")], "deb")


def _judgments(struct, *extra):
    """저장 판정(검증기 — 조직 조회 포함)과 실행 판정(평탄화 → 평탄 결과 재검증) — 둘이 갈리면 "저장 통과 · 실행 400" 이다.
    룩업은 dict 다(레포의 저장 팀을 읽지 않는다). 실행 판정의 CompositeError 문구도 돌려준다."""
    save = validate_structure(struct, registry_dir="/nonexistent-registry", structure_lookup=_lookup(*extra))
    try:
        flat, _ = flatten_structure(json.loads(json.dumps(struct)), _lookup(*extra))
    except CompositeError as e:
        return save, False, str(e)
    return save, validate_structure(flat, registry_dir="/nonexistent-registry").valid, ""


@pytest.mark.parametrize("struct", [_legacy(), _legacy(behind_router=True), _legacy("component")],
                         ids=["alone", "behind-a-router", "old-name-component"])
def test_a_legacy_pattern_block_is_refused_at_save_and_at_run(struct):
    save, run_ok, run_error = _judgments(struct)
    assert save.errors == [f"Node 'deb': {LEGACY}"]
    assert run_ok is False and run_error == f"Node 'deb': {LEGACY}"


def test_a_legacy_pattern_block_inside_a_nested_team_is_refused_at_save_and_at_run():
    """옛 팀을 org 블록으로 품은 팀 — 전개하면 그 노드가 이 그래프에 섞이므로 평탄기도 블록 경로를 단 문구로 막는다.
    검증기는 패턴 블록마다 한 줄, 평탄기는 한 예외에 `; ` 로 잇는다."""
    inner = _struct("inner", [_node("a"), {"id": "p1", "kind": "method", "method_id": "debate"},
                              {"id": "p2", "kind": "component", "method_id": "best_of_n"}],
                    [_edge("a", "p1"), _edge("p1", "p2")], "p2")
    w = _struct("w", [_node("intro"), {"id": "blk", "kind": "org", "org_ref": "inner"}],
                [_edge("intro", "blk")], "blk")
    save, run_ok, run_error = _judgments(w, inner)
    prefix = "Organization block 'blk'→'inner': "
    assert save.errors == [f"{prefix}Node 'p1': {LEGACY}", f"{prefix}Node 'p2': {LEGACY}"]
    assert run_ok is False
    assert run_error == f"{prefix}Node 'p1': {LEGACY}; Node 'p2': {LEGACY}"


def test_the_method_id_prefix_stays_reserved(tmp_path, monkeypatch):
    """옛 기법 모드의 휘발성 run 이 meta.id `method_<기법>` 으로 디스크에 남아 있다 — 같은 id 의 저장 팀이 생기면 그 run 들의
    집계 · Runs 필터가 오염되므로, 빌더가 없어져도 접두어 예약은 남는다(`component_` 와 같은 이유)."""
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    with pytest.raises(ValueError, match="'method_' prefix is reserved"):
        storage.save_structure(solo(sid="method_debate"))
    assert not (tmp_path / "structures" / "method_debate.json").exists()


async def test_api_refuses_a_legacy_pattern_block_on_save_run_and_duplicate(app, root):
    msg = f"Node 'deb': {LEGACY}"
    legacy = _legacy()
    async with await _c(app) as c:
        r = await c.post("/api/structures", json=legacy)
        assert r.status_code == 400 and r.json()["detail"] == msg
        v = (await c.post("/api/structures/validate", json=legacy)).json()
        assert v["valid"] is False and v["errors"] == [msg]
        r = await c.post("/api/runs", json={"structure": legacy, "query": "q"})
        assert r.status_code == 400 and r.json()["detail"] == msg
        # 옛 화면의 패턴 모드 실행(method_id)은 받는 칸이 없다 — 즉석 팀이 아니라 깨끗한 400 이다
        r = await c.post("/api/runs", json={"query": "q", "method_id": "best_of_n"})
        assert r.status_code == 400 and r.json()["detail"] == "structure, structure_id, model_id, agent or swarm required"

        # 옛 판이 저장해 둔 팀(디스크의 파일) — id 로 돌려도, 복제(Duplicate)해도 같은 문구의 400 이다. 없는 원본은 계속 404
        (root / "structures" / "legacy.json").write_text(json.dumps(legacy), encoding="utf-8")
        r = await c.post("/api/runs", json={"structure_id": "legacy", "query": "q"})
        assert r.status_code == 400 and r.json()["detail"] == msg
        r = await c.post("/api/structures/legacy/fork", json={})
        assert r.status_code == 400 and r.json()["detail"] == msg
        assert (await c.post("/api/structures/ghost/fork", json={})).status_code == 404

        # 그 팀을 org 블록으로 품은 저장 팀 — 블록 경로를 단 문구
        nest = _struct("nest", [_node("intro"), {"id": "blk", "kind": "org", "org_ref": "legacy"}],
                       [_edge("intro", "blk")], "blk")
        (root / "structures" / "nest.json").write_text(json.dumps(nest), encoding="utf-8")
        r = await c.post("/api/runs", json={"structure_id": "nest", "query": "q"})
        assert r.status_code == 400
        assert r.json()["detail"] == f"Organization block 'blk'→'legacy': {msg}"
    assert not list((root / "structures").glob("legacy-fork-*.json")), "거절한 복제가 파일을 남겼다"


async def test_api_keeps_opening_and_resuming_a_run_flattened_from_a_pattern_block(app):
    """불변식 5 — 그 시절 run.json 은 이미 평탄하다(노드 `T.a`·`T.b`). `meta.expansion.source` 에만 패턴 블록이 남아 있고,
    보기와 재개는 그 원본을 다시 전개하지도 검증하지도 않는다 — 고쳐 쓰지도 않는다."""
    async with await _c(app) as c:
        r = await c.post("/api/runs", json={"structure_id": "wrapper", "query": "q"})
        run = await _wait_done(c, r.json()["run_id"])
        flat = json.loads(json.dumps(run["structure"]))
        exp = flat["meta"]["expansion"]
        exp["source"]["graph"]["nodes"][1] = {"id": "T", "kind": "method", "method_id": "debate", "params": {}}
        exp["composites"]["T"]["ref"] = "method:debate"
        storage.update_run(run["run_id"], {"status": "stopped", "structure": flat})

        got = await c.get(f"/api/runs/{run['run_id']}")
        assert got.status_code == 200
        assert got.json()["structure"]["meta"]["expansion"]["source"]["graph"]["nodes"][1]["kind"] == "method"
        r2 = await c.post(f"/api/runs/{run['run_id']}/resume")
        assert r2.status_code == 200, r2.text
        run2 = await _wait_done(c, r2.json()["run_id"])
        assert run2["status"] == "completed"
        assert run2["final_output"] == run["final_output"]
        assert run2["structure"]["meta"]["expansion"]["source"]["graph"]["nodes"][1]["kind"] == "method"


async def test_a_chat_session_from_the_pattern_mode_keeps_its_mode(app):
    """옛 채팅의 패턴 모드(mode 'method' + 고른 패턴 {id, params})로 저장된 세션 문서는 계속 열린다 — 세션 화이트리스트가
    그 값을 버리지 않는다. 목록 요약에도 실린다(사이드바가 라벨을 그린다). 문서는 저장소 함수로 쓴다(통째 저장 라우트는 D651 3단계에 걷었다)."""
    async with await _c(app) as c:
        sid = sessions.new_session_id()
        sessions.save_doc({"id": sid, "messages": [{"role": "user", "text": "안녕"}], "mode": "method",
                           "method": {"id": "debate", "params": {"rounds": 3}}})
        doc = (await c.get(f"/api/chat/sessions/{sid}")).json()
        assert doc["mode"] == "method"
        assert doc["method"] == {"id": "debate", "params": {"rounds": 3}}
        rows = (await c.get("/api/chat/sessions")).json()["sessions"]
        row = next(x for x in rows if x["id"] == sid)
        assert row["method"]["id"] == "debate"
