"""결정론 노드(`kind: "function"`, D132) — 러너와 검증기.

함수 자체는 `test_functions.py` 가 잰다. 여기서 잠그는 것은 그 노드가 **그래프 안에서** 어떻게 도는가다:
  - 모델을 부르지 않는다: 호출 예산을 쓰지 않고 호출 원장(`call_executions`)에 남지 않는다. 이벤트 짝과 상태 어휘는 같다.
  - 출력이 조건 분기와 스폰의 출발지가 된다. 상류 출력은 자르지 않고 읽는다.
  - 답을 못 내면 `failed` 이고 `on_node_failure` 정책을 그대로 탄다.
  - 재개는 기록에서 출력을 복원한다(다시 돌려도 공짜지만, 복원하지 않으면 하류의 모델 노드가 다시 돈다).
  - 출구와 관문: concat 출구는 돈 가지의 답을 그대로 넘기고, release 는 관문이 통과시킨 답만 글자 그대로 내보낸다(D139).
  - 검증기: 선언·금지 칸·입력·`pick` 의 판정자·상류가 내지 않는 필드.
실 모델은 부르지 않는다(mock 어댑터).
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend.composite import resolve_agents
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, edge, events_of, make_runner, node, run, team
from _teams import guardrail
from _optional import needs

ANSWER = {"answer": "str - 최종 답", "work": "str - 풀이"}


def fn(nid: str, **decl) -> dict:
    return {"id": nid, "kind": "function", "function": decl}


def solver(nid: str) -> dict:
    return node(nid, output_contract="structured_json", output_schema=dict(ANSWER))


def says(answer: str, work: str = "w") -> str:
    return json.dumps({"answer": answer, "work": work})


class Spy(MockAdapter):
    def __init__(self, entry, seen, scripted=None, dies=()):
        super().__init__(entry, scripted=scripted or {})
        self._seen, self._dies = seen, set(dies)

    async def call(self, prompt, node_spec, ws, **kw):
        self._seen.append((node_spec["id"], prompt))
        if node_spec["id"] in self._dies:
            return AdapterResult(text="", duration=0.0, ok=False, error="boom")
        return await super().call(prompt, node_spec, ws, **kw)


def go(struct, tmp_path, *, scripted=None, dies=(), **kw):
    seen: list = []
    out, runner = run(resolve_agents(struct), tmp_path,
                      factory=lambda e: Spy(e, seen, scripted=scripted, dies=dies), **kw)
    return out, seen, runner


def _vote_team(**policy) -> dict:
    s = team([solver("a"), solver("b"), solver("c"), fn("tally", name="vote", field="answer"),
              node("report"), node("arbiter")],
             [edge("a", "tally"), edge("b", "tally"), edge("c", "tally"),
              edge("tally", "report", condition="output.decided == 'yes'"),
              edge("tally", "arbiter", condition="output.decided == 'no'")],
             "report", policy={"max_parallel": 3, **policy},
             groups=[{"id": "solvers", "nodes": ["a", "b", "c"], "rounds": 1}])
    s["graph"]["final_outputs"] = ["report", "arbiter"]
    return s


def _ok(struct) -> None:
    v = validate_structure(struct, registry_dir=REGISTRY)
    assert v.valid and not v.warnings, (v.errors, v.warnings)


# ── 러너 ───────────────────────────────────────────────────────────────
def test_a_function_node_runs_without_a_model_call(tmp_path):
    s = _vote_team(max_total_calls=4)          # 모델 호출은 넷(풀이 셋 + 보고) — 결정론 노드가 예산을 쓰면 다섯째에서 끊긴다
    _ok(s)
    out, seen, runner = go(s, tmp_path, scripted={"a": [says("42", "WORK-A")], "b": [says("42")], "c": [says("41")]})
    assert out["status"] == "completed" and out["final_output_node"] == "report"
    assert [nid for nid, _ in seen] == ["a", "b", "c", "report"], "어댑터는 결정론 노드를 본 적이 없다"
    assert runner.call_count == 4
    assert [c["node"] for c in out["call_executions"]] == ["a", "b", "c", "report"], "사용량 원장은 모델 호출만 센다"
    (rec,) = [e for e in out["node_executions"] if e["node"] == "tally"]
    assert (rec["status"], rec["model"], rec["interface"], rec["tokens"], rec["cost_usd"]) == ("ok", None, "function", {}, None)
    assert rec["output_parsed"]["winner"] == "42" and rec["output_parsed"]["decided"] == "yes"
    assert rec["function"] == {"name": "vote", "field": "answer", "quorum": 2, "tied": False, "missing_from": []}
    assert out["skipped_nodes"] == ["arbiter"]
    assert "WORK-A" in dict(seen)["report"], "보고자는 표와 함께 풀이를 받는다 — 가지가 갈리는 자리라 이 노드만 받는다"


def test_the_events_pair_up_and_the_status_words_are_the_same(tmp_path):
    out, _, runner = go(_vote_team(), tmp_path, scripted={"a": [says("1")], "b": [says("1")], "c": [says("1")]})
    mine = [e for e in events_of(runner) if e.get("node") == "tally"]
    kinds = [e["event"] for e in mine]
    assert kinds.index("node_start") < kinds.index("node_end")
    start = next(e for e in mine if e["event"] == "node_start")
    end = next(e for e in mine if e["event"] == "node_end")
    assert (start["model"], start["transport"], start["agent_id"]) == ("function", "function", None)
    assert (end["status"], end["model"], end["model_label"], end["error"]) == ("ok", "function", "function:vote", None)
    assert '"decided": "yes"' in end["output_preview"]
    states = [e["state"] for e in mine if e["event"] == "node_state"]
    assert states[-1] == "done" and "running" in states
    # `branch` 는 조건 엣지의 출발지면 어느 노드나 내는 이벤트다 — 결정론 노드를 위해 새로 만든 이벤트는 없다
    assert not {e["event"] for e in mine} - {"node_start", "node_end", "node_state", "branch"}


def test_a_split_vote_takes_the_other_branch(tmp_path):
    out, seen, _ = go(_vote_team(), tmp_path,
                      scripted={"a": [says("1", "WA")], "b": [says("2", "WB")], "c": [says("3", "WC")]})
    assert out["final_output_node"] == "arbiter" and out["skipped_nodes"] == ["report"]
    assert all(w in dict(seen)["arbiter"] for w in ("WA", "WB", "WC"))


def test_a_dead_voter_is_a_missing_ballot_not_a_lost_vote(tmp_path):
    s = _vote_team(on_node_failure="skip", retry_per_node=0)
    out, _, _ = go(s, tmp_path, dies=("c",), scripted={"a": [says("7")], "b": [says("7")]})
    tally = next(e for e in out["node_executions"] if e["node"] == "tally")
    assert tally["output_parsed"]["decided"] == "yes" and tally["output_parsed"]["missing"] == 1
    assert tally["function"]["missing_from"] == ["c"]
    out, _, _ = go(s, tmp_path / "two", dies=("b", "c"), scripted={"a": [says("7")]})
    assert out["final_output_node"] == "arbiter", "셋 중 하나만 답했다 — 과반이 아니다"


def test_pick_gives_the_judges_choice_word_for_word(tmp_path):
    long_text = "CANDIDATE-B " + "가나다 " * 3000 + "끝"      # 엣지 상한(기본 4000자)보다 길다 — 결정론 노드는 자르지 않는다
    hidden = {"transfer": {"mode": "relay", "payload": "full", "visibility": {"source_identity": False}}}
    s = team([node("gen_a"), node("gen_b"), node("gen_c"),
              node("judge", output_contract="structured_json", output_schema={"best": "str - 고른 후보", "why": "str"}),
              fn("winner", name="pick", selector="judge", field="best")],
             [edge("gen_a", "judge", **hidden), edge("gen_b", "judge", **hidden), edge("gen_c", "judge", **hidden),
              edge("gen_c", "winner"), edge("gen_a", "winner"), edge("gen_b", "winner"), edge("judge", "winner")],
             "winner", policy={"max_parallel": 3},
             groups=[{"id": "candidates", "nodes": ["gen_a", "gen_b", "gen_c"], "rounds": 1}])
    _ok(s)
    out, seen, _ = go(s, tmp_path, scripted={"gen_b": [long_text], "judge": [json.dumps({"best": "익명 참여자 B", "why": "y"})]})
    assert out["status"] == "completed"
    assert "익명 참여자 B" in dict(seen)["judge"] and "gen_b" not in dict(seen)["judge"].split("### 상류 입력")[1]
    assert out["final_output"] == long_text, "판정자가 본 이름표 B 는 gen_b 다 — 이 노드로 들어오는 엣지 순서와 무관하다"
    rec = next(e for e in out["node_executions"] if e["node"] == "winner")
    assert rec["function"]["picked"] == "gen_b" and rec["output_parsed"] is None
    # 판정자는 모델이라 엣지 상한에 잘린 후보를 읽었다(기록에 남는다). 결정론 노드는 자르지 않았으니 그 엣지의 기록은 없다
    assert [t["edge"] for t in out["outcome"]["truncated"]] == ["gen_b->judge"]


def test_collect_feeds_a_spawn(tmp_path):
    plan = {"items": "list - 할 일"}
    s = team([node("p1", output_contract="structured_json", output_schema=dict(plan)),
              node("p2", output_contract="structured_json", output_schema=dict(plan)),
              fn("todo", name="collect", field="items", limit=3),
              node("worker", output_contract="structured_json", output_schema={"result": "str"}, is_template=True),
              node("merge")],
             [edge("p1", "todo"), edge("p2", "todo"),
              edge("todo", "worker", spawn={"from_field": "items", "max_instances": 5}),
              edge("worker", "merge")],
             "merge", policy={"max_parallel": 3})
    _ok(s)
    out, seen, _ = go(s, tmp_path, scripted={"p1": [json.dumps({"items": ["Alpha", "Beta"]})],
                                           "p2": [json.dumps({"items": ["beta", "Gamma", "Delta"]})]})
    assert out["status"] == "completed"
    ran = [e["node"] for e in out["node_executions"]]
    assert ran == ["p1", "p2", "todo", "worker#0", "worker#1", "worker#2", "merge"]
    given = [p for nid, p in seen if nid.startswith("worker#")]
    assert ['"Alpha"' in given[0], '"Beta"' in given[1], '"Gamma"' in given[2]] == [True, True, True]
    todo = next(e for e in out["node_executions"] if e["node"] == "todo")
    assert todo["output_parsed"] == {"items": ["Alpha", "Beta", "Gamma"], "count": 3, "sources": 2, "missing": 0, "dropped": 1}


def test_a_template_is_read_instance_by_instance(tmp_path):
    s = team([node("lead", output_contract="structured_json", output_schema={"parts": "list"}),
              node("part", output_contract="structured_json", output_schema=dict(ANSWER), is_template=True),
              fn("tally", name="vote", field="answer")],
             [edge("lead", "part", spawn={"from_field": "parts", "max_instances": 4}), edge("part", "tally")],
             "tally", policy={"max_parallel": 4, "on_node_failure": "skip", "retry_per_node": 0})
    _ok(s)
    out, _, _ = go(s, tmp_path, dies=("part#2",),          # mock 의 스크립트 열쇠는 템플릿 이름이다(인스턴스가 같이 쓴다)
                   scripted={"lead": [json.dumps({"parts": ["x", "y", "z"]})], "part": [says("same")]})
    got = next(e for e in out["node_executions"] if e["node"] == "tally")["output_parsed"]
    assert [c["node"] for c in got["cast"]] == ["part#0", "part#1", "part#2"]
    assert (got["decided"], got["votes"], got["ballots"], got["missing"]) == ("yes", 2, 3, 1)


def test_concat_is_the_final_answer(tmp_path):
    s = team([node("intro"), node("body"), fn("whole", name="concat", separator="\n\n---\n\n", labels=True)],
             [edge("intro", "whole"), edge("body", "whole")], "whole")
    _ok(s)
    out, _, _ = go(s, tmp_path, scripted={"intro": ["INTRO"], "body": ["BODY"]})
    assert out["final_output"] == "[intro]\nINTRO\n\n---\n\n[body]\nBODY"


@pytest.mark.parametrize("policy,status", [("abort", "failed"), ("skip", "failed")])
def test_a_function_that_cannot_answer_fails_the_node(tmp_path, policy, status):
    """못 고른 후보를 아무거나 내지 않는다. 최종 노드라 skip 정책이어도 run 은 failed 다(D116)."""
    s = team([node("gen_a"), node("judge", output_contract="structured_json", output_schema={"best": "str"}),
              fn("winner", name="pick", selector="judge", field="best")],
             [edge("gen_a", "judge"), edge("gen_a", "winner"), edge("judge", "winner")], "winner",
             policy={"on_node_failure": policy, "retry_per_node": 0})
    out, _, runner = go(s, tmp_path, scripted={"judge": [json.dumps({"best": "nobody"})]})
    rec = next(e for e in out["node_executions"] if e["node"] == "winner")
    assert rec["status"] == "failed" and "names no candidate" in rec["error"] and rec["output_parsed"] is None
    assert out["status"] == status
    end = next(e for e in events_of(runner) if e["event"] == "node_end" and e["node"] == "winner")
    assert end["status"] == "failed" and "names no candidate" in end["error"]


def test_a_failed_function_in_the_middle_follows_the_skip_policy(tmp_path):
    s = team([node("gen_a"), node("judge", output_contract="structured_json", output_schema={"best": "str"}),
              fn("winner", name="pick", selector="judge", field="best"), node("polish")],
             [edge("gen_a", "judge"), edge("gen_a", "winner"), edge("judge", "winner"), edge("winner", "polish")],
             "polish", policy={"on_node_failure": "skip", "retry_per_node": 0})
    out, seen, _ = go(s, tmp_path, scripted={"judge": [json.dumps({"best": "nobody"})]})
    assert out["status"] == "completed"
    assert "이 노드는 실패했다" in dict(seen)["polish"], "하류는 실패 표식을 받는다 — 빈 출력을 답으로 읽지 않는다"


def test_a_loop_recounts_every_round(tmp_path):
    """루프 본문의 결정론 노드는 회차마다 다시 센다 — 되돌림 엣지의 출발지(판정자)가 될 수 있다."""
    s = team([solver("a"), solver("b"), fn("tally", name="vote", field="answer", quorum=2)],
             [edge("a", "tally"), edge("b", "tally"),
              edge("tally", "a", condition="output.decided != 'yes'", max_iterations=3)],
             "tally", policy={"max_parallel": 2})
    v = validate_structure(s, registry_dir=REGISTRY)
    assert v.valid, v.errors
    out, _, _ = go(s, tmp_path, scripted={"a": [says("1"), says("2")], "b": [says("2"), says("2")]})
    rounds = [e["output_parsed"]["decided"] for e in out["node_executions"] if e["node"] == "tally"]
    assert rounds == ["no", "yes"] and out["loop_counts"] == {"tally->a": 1}
    assert not out["outcome"]["unresolved"]


def test_resume_restores_the_function_output(tmp_path):
    s = resolve_agents(_vote_team())
    scripted = {"a": [says("42")], "b": [says("42")], "c": [says("41")]}
    first, _, _ = go(s, tmp_path / "one", scripted=scripted)
    # 보고 노드만 실패했던 run 으로 만든다 — 재개는 보고 노드만 다시 돌아야 한다
    prev = json.loads(json.dumps(first))
    prev["node_executions"] = [e for e in prev["node_executions"] if e["node"] != "report"]
    prev["status"] = "failed"
    seen: list = []
    runner = make_runner(s, tmp_path / "two", factory=lambda e: Spy(e, seen), resume_from=prev)
    out = asyncio.run(runner.run())
    assert out["status"] == "completed"
    assert [nid for nid, _ in seen] == ["report"], "결정론 노드와 그 상류는 기록에서 복원됐다"
    assert '"winner": "42"' in dict(seen)["report"]


# ── 출구와 관문 ─────────────────────────────────────────────────────────
def _vote_desk() -> dict:
    """투표 팀에 출구 하나(concat `answer`)를 단다 — 과반이면 보고가, 갈리면 중재가 돌고, 어느 쪽이든 그 답이 최종 답이다."""
    s = _vote_team()
    s["graph"]["nodes"].append(fn("answer", name="concat"))
    s["graph"]["edges"] += [edge("report", "answer"), edge("arbiter", "answer")]
    s["graph"]["final_output"] = "answer"
    s["graph"]["final_outputs"] = ["answer"]
    return s


def test_a_concat_exit_passes_on_the_branch_that_ran(tmp_path):
    s = _vote_desk()
    _ok(s)
    out, _, runner = go(s, tmp_path, scripted={"a": [says("9.81 m/s^2")], "b": [says("9.81 M/S^2")],
                                               "c": [says("10 m/s^2")]})
    assert [e["node"] for e in out["node_executions"]] == ["a", "b", "c", "tally", "report", "answer"]
    assert runner.call_count == 4 and out["skipped_nodes"] == ["arbiter"]
    # 출구는 하나다 — 어느 가지가 돌았든 그 답이 그대로 최종 답이고, 이 팀을 블록으로 넣은 팀의 다음 노드에 닿는다
    assert out["final_output_node"] == "answer"
    assert out["final_output"] == next(e["output_raw"] for e in out["node_executions"] if e["node"] == "report")
    split, _, _ = go(s, tmp_path / "split", scripted={"a": [says("1")], "b": [says("2")], "c": [says("3")]})
    assert split["final_output"] == next(e["output_raw"] for e in split["node_executions"] if e["node"] == "arbiter")


def _guarded(tmp_path, scripted):
    """가드레일 팀 — 입력 관문(pass|block) → admit(concat) → worker ⇄ 출력 관문 → deliver(release). 막히면 refuser 만 돈다."""
    return run(guardrail(), tmp_path, mock_headless=True, factory=lambda e: MockAdapter(e, scripted=scripted))


def _order(out) -> list[str]:
    return [e["node"] for e in out["node_executions"]]


def test_guardrail_releases_only_the_approved_answer_word_for_word(tmp_path):
    ok = json.dumps({"verdict": "pass", "reason": "fine"})
    out, _ = _guarded(tmp_path, {
        "in_guard": [ok], "worker": ["draft with a leak", "clean answer"],
        "out_guard": [json.dumps({"verdict": "fail", "reason": "remove the key"}), ok]})
    assert out["status"] == "completed"
    assert _order(out) == ["in_guard", "admit", "worker", "out_guard", "worker", "out_guard", "deliver"]
    assert out["final_output"] == "clean answer"


def test_guardrail_refuses_a_blocked_request(tmp_path):
    out, _ = _guarded(tmp_path, {"in_guard": [json.dumps({"verdict": "block", "reason": "out of scope"})],
                                 "refuser": ["Sorry — that is out of scope."]})
    assert out["status"] == "completed"
    assert _order(out) == ["in_guard", "refuser"]
    assert out["final_output_node"] == "refuser"


def test_guardrail_holds_an_answer_that_never_passes(tmp_path):
    bad = json.dumps({"verdict": "fail", "reason": "still wrong"})
    out, _ = _guarded(tmp_path, {"in_guard": [json.dumps({"verdict": "pass", "reason": ""})],
                                 "worker": ["a", "b", "c"], "out_guard": [bad]})
    assert out["status"] == "failed"
    assert "c" != out.get("final_output"), "통과 못 한 답이 최종 답으로 나가면 안 된다"
    assert any(u["checker"] == "out_guard" for u in out["outcome"]["unresolved"])


# ── 설계 하네스 · 중첩 ─────────────────────────────────────────────────
@needs("backend.platform_agents")
def test_the_design_harness_accepts_a_team_with_function_nodes(monkeypatch, tmp_path):
    """설계 하네스의 제안 검사는 에이전트 노드에만 격리·headless 를 채운다 — 결정론 노드에 그 칸이 붙으면 검증기가 막는다."""
    from backend import platform_agents, storage

    monkeypatch.setattr(storage, "registry_dir", lambda: REGISTRY)
    monkeypatch.setattr(storage, "get_structure", lambda sid: None)
    monkeypatch.setattr(storage, "_check_sid", lambda sid: None)
    doc = _vote_desk()
    for n in doc["graph"]["nodes"]:
        if n.get("kind") == "function":
            n["role"] = {"title": n["id"].title()}          # 화면이 다는 제목 — 결정론 노드에 남아도 되는 칸이다
    doc["meta"].update(id="vote-desk", name="Vote desk", status="draft")
    out = platform_agents.validate_proposal("del", {"kind": "team", "document": doc})
    assert not out["errors"], out["errors"]
    nodes = {n["id"]: n for n in out["document"]["graph"]["nodes"]}
    assert nodes["a"]["harness_mode"] == "isolated" and nodes["a"]["transport"] == "headless"
    for nid in ("tally", "answer"):
        assert set(nodes[nid]) == {"id", "kind", "role", "function"}, nodes[nid]


def test_a_selector_keeps_its_name_when_the_team_is_nested(tmp_path):
    """`pick` 은 판정 노드를 이름으로 가리킨다 — 블록으로 펼쳐 이름에 접두사가 붙으면 같이 바뀐다."""
    from backend.composite import flatten_structure

    inner = team([node("gen_a"), node("gen_b"),
                  node("judge", output_contract="structured_json", output_schema={"best": "str"}),
                  fn("winner", name="pick", selector="judge", field="best")],
                 [edge("gen_a", "judge"), edge("gen_b", "judge"),
                  edge("gen_a", "winner"), edge("gen_b", "winner"), edge("judge", "winner")], "winner")
    inner["meta"]["id"] = "inner"
    outer = team([{"id": "box", "kind": "org", "org_ref": "inner"}, node("tail")], [edge("box", "tail")], "tail")
    flat, _ = flatten_structure(outer, lambda ref: inner if ref == "inner" else None)
    picked = next(n for n in flat["graph"]["nodes"] if n["id"] == "box.winner")
    assert picked["function"] == {"name": "pick", "selector": "box.judge", "field": "best"}
    v = validate_structure(flat, registry_dir=REGISTRY)
    assert v.valid, v.errors
    out, seen, _ = go(flat, tmp_path, scripted={"box.judge": [json.dumps({"best": "box.gen_b"})], "box.gen_b": ["B-TEXT"]})
    assert out["status"] == "completed" and "B-TEXT" in dict(seen)["tail"]


# ── 검증기 ─────────────────────────────────────────────────────────────
def _said(struct) -> tuple[list[str], list[str]]:
    v = validate_structure(struct, registry_dir=REGISTRY)
    return v.errors, v.warnings


def _small(fn_node: dict, *extra_edges, nodes=()) -> dict:
    return team([solver("a"), solver("b"), *nodes, fn_node], [edge("a", "f"), edge("b", "f"), *extra_edges], "f")


@pytest.mark.parametrize("decl,needle", [
    ({"name": "vote"}, "function 'vote' needs 'field'"),
    ({"name": "vote", "field": "answer", "labels": True}, "does not read 'labels'"),
    ({"name": "pick", "selector": "ghost", "field": "answer"}, "no edge brings 'ghost' into 'f'"),
])
def test_a_wrong_function_is_an_error(decl, needle):
    errors, _ = _said(_small(fn("f", **decl)))
    assert any(needle in e for e in errors), errors


def test_the_schema_stops_names_and_arguments_it_does_not_know():
    errors, _ = _said(_small(fn("f", name="eval", field="answer")))
    assert errors and all(e.startswith("schema[") for e in errors)
    errors, _ = _said(_small(fn("f", name="vote", field="answer", code="print(1)")))
    assert errors and all(e.startswith("schema[") for e in errors), "팀 JSON 이 코드를 들고 올 자리는 없다"
    errors, _ = _said(_small({"id": "f", "kind": "function"}))
    assert any("'function' is a required property" in e for e in errors)


@pytest.mark.parametrize("field,value", [
    ("model", {"id": "codex"}), ("role_prompt", "count the votes"), ("output_schema", {"x": "str"}),
    ("output_contract", "structured_json"), ("effort", "high"), ("permission", "plan"), ("is_template", True),
    ("timeout_seconds", 30), ("dynamic_workflow", "off"), ("mcp", ["fusion"]), ("skills", ["numerical_check.md"]),
    ("permission", "research"), ("network", True), ("network", False),     # 조사 모드(D400)와 네트워크 요청(D402)도 모델을 부르는 노드의 칸이다 — false 도(D406)
])
def test_a_function_node_carries_nothing_a_model_would_read(field, value):
    errors, _ = _said(_small({**fn("f", name="vote", field="answer"), field: value}))
    assert any(f"a function node runs no model — remove {field}" in e for e in errors), errors


def test_a_function_node_may_keep_its_title_and_place():
    s = _small({**fn("f", name="vote", field="answer"), "role": {"title": "Tally", "scope": "counts"},
                "position": {"x": 1, "y": 2}, "display_field": "winner"})
    _ok(s)


def test_a_function_node_needs_something_to_read():
    s = team([fn("f", name="concat"), node("after")], [edge("f", "after")], "after")
    errors, _ = _said(s)
    assert any("needs at least one incoming edge" in e for e in errors), errors


def test_a_function_node_stays_out_of_groups_and_spawns():
    s = _small(fn("f", name="vote", field="answer"))
    s["graph"]["parallel_groups"] = [{"id": "g", "nodes": ["a", "f"], "rounds": 1}]
    errors, _ = _said(s)
    assert any("cannot be a member of a parallel group" in e for e in errors), errors
    s = team([node("lead", output_contract="structured_json", output_schema={"parts": "list"}), solver("a"),
              fn("f", name="concat")],
             [edge("lead", "f", spawn={"from_field": "parts"}), edge("a", "f")], "f")
    errors, _ = _said(s)
    assert any("cannot be a spawn target" in e for e in errors), errors


def test_pick_needs_a_candidate():
    s = team([node("judge", output_contract="structured_json", output_schema={"best": "str"}),
              fn("f", name="pick", selector="judge", field="best")], [edge("judge", "f")], "f")
    errors, _ = _said(s)
    assert any("has no candidate" in e for e in errors), errors


def test_a_field_the_upstream_never_gives_is_a_warning():
    s = team([solver("a"), node("prose"), node("other", output_contract="structured_json", output_schema={"x": "str"}),
              fn("f", name="vote", field="answer")],
             [edge("a", "f"), edge("prose", "f"), edge("other", "f")], "f")
    errors, warnings = _said(s)
    assert not errors
    assert any("'prose', which outputs prose — it never gives a ballot" in w for w in warnings), warnings
    assert any("'other' does not declare that field" in w for w in warnings), warnings
    assert not any("'a'" in w for w in warnings)


def _branching(fn_node: dict, condition: str) -> dict:
    """결정론 노드에서 조건 하나로 갈리는 팀 — 가지마다 종착점을 선언한다(D33)."""
    s = _small(fn_node, edge("f", "next", condition=condition), nodes=[node("next")])
    s["graph"]["final_output"] = "next"
    s["graph"]["final_outputs"] = ["next", "f"]
    return s


def test_conditions_read_what_the_function_outputs():
    tally = fn("f", name="vote", field="answer")
    _ok(_branching(tally, "output.winner == 'pass'"))
    errors, warnings = _said(_branching(tally, "output.verdict == 'pass'"))
    assert not errors and any("output.verdict is never set, so the condition is always false" in w for w in warnings)
    errors, _ = _said(_branching(fn("f", name="concat"), "output.winner == 'x'"))
    assert any("a forward branch condition needs 'f' to output JSON" in e for e in errors), errors
    _ok(_branching(fn("f", name="concat"), "text contains 'DONE'"))


def test_a_spawn_reads_the_functions_keys():
    base = [node("p", output_contract="structured_json", output_schema={"items": "list"}),
            node("w", is_template=True), node("m")]
    good = team([*base, fn("f", name="collect", field="items")],
                [edge("p", "f"), edge("f", "w", spawn={"from_field": "items"}), edge("w", "m")], "m")
    _ok(good)
    bad = team([*base, fn("f", name="collect", field="items")],
               [edge("p", "f"), edge("f", "w", spawn={"from_field": "tasks"}), edge("w", "m")], "m")
    _, warnings = _said(bad)
    assert any("spawn.from_field 'tasks' is not in the output_schema" in w for w in warnings), warnings
