"""산문 노드의 루프 종료 조건 — 텍스트 술어 (S6 prose-loop-condition).

`text [not] contains '<표지>'` 는 계약이 아니라 **조건이 평가 대상을 정한다**는 규칙을 들여온다.
이 파일이 고정하는 것은 넷이다 — 표지가 나올 때까지 돈다 · 첫 회차에 있으면 0회 ·
정체 감지(`_loop_fingerprint`)는 그대로 끊는다 · 산문 + 텍스트 술어에서 `loop_skipped` 가
더는 안 난다(JSON 필드를 참조하는 조건에서는 여전히 난다).

⚠️ **불변식 4**: 이 sprint 는 `graph_util` 을 건드리지 않는다. 루프가 무엇인가는 그대로고
바뀌는 것은 조건을 무엇에 대고 평가하느냐뿐이다 — `tests/engine/test_graph_util.py` 무변경.
"""
from __future__ import annotations

import json

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, node, run, team


def _prose_loop(condition: str, max_iterations: int | None = None) -> dict:
    """coder → checker, checker ⇄ coder 재시도 루프. **둘 다 산문 노드다.**"""
    back: dict = {"condition": condition}
    if max_iterations is not None:
        back["max_iterations"] = max_iterations
    return team(
        [node("coder", "초안을 써라"), node("checker", "검토하고 통과면 표지를 남겨라")],
        [edge("coder", "checker"), edge("checker", "coder", **back)],
        "checker",
    )


def _scripted(**by_node: list[str]):
    return lambda entry: MockAdapter(entry, scripted=dict(by_node))


def _loops(r) -> list[dict]:
    return [e for e in events_of(r) if e["event"] == "loop"]


def _named(r, name: str) -> list[dict]:
    return [e for e in events_of(r) if e["event"] == name]


# ── 표지가 나올 때까지 돈다 ─────────────────────────────────────────

def test_a_prose_loop_runs_until_the_marker_appears(tmp_path):
    out, r = run(
        _prose_loop("text not contains 'LGTM'"), tmp_path,
        factory=_scripted(
            coder=["draft 1", "draft 2", "draft 3"],
            checker=["needs work: add tests", "still thin", "LGTM — ship it"],
        ),
    )
    assert out["status"] == "completed"
    # 두 회차 더 돌고 세 번째 검토에서 표지가 나왔다
    assert r.loop_counts["checker->coder"] == 2
    assert [e["iteration"] for e in _loops(r)] == [1, 2]
    assert r.outputs["checker"].text == "LGTM — ship it"
    assert r.loops_unresolved == []


def test_a_marker_in_the_first_answer_means_zero_rounds(tmp_path):
    out, r = run(
        _prose_loop("text not contains 'LGTM'"), tmp_path,
        factory=_scripted(coder=["draft 1"], checker=["LGTM — ship it"]),
    )
    assert out["status"] == "completed"
    assert out["loop_counts"] == {}
    assert _loops(r) == []
    assert r.loops_unresolved == []


# ── loop_skipped 는 더 이상 안 난다 (텍스트 술어 한정) ───────────────

def test_a_text_condition_no_longer_skips_the_loop(tmp_path):
    """산문 검증자 + 텍스트 술어 = 판정 가능. 'passed unjudged' 가 나오면 안 된다."""
    _, r = run(
        _prose_loop("text not contains 'LGTM'"), tmp_path,
        factory=_scripted(coder=["draft 1", "draft 2"], checker=["nope", "LGTM"]),
    )
    assert _named(r, "loop_skipped") == []
    assert r.loop_counts["checker->coder"] == 1


def test_a_json_condition_still_reports_an_unreadable_verdict(tmp_path):
    """JSON 필드를 참조하는 조건에서는 가드가 그대로다 — 심사자가 죽으면 미해결로 남는다."""
    _, r = run(
        _prose_loop("output.verdict != 'pass'"), tmp_path,
        factory=_scripted(coder=["draft 1"], checker=["산문이라 verdict 를 못 읽는다"]),
    )
    skipped = _named(r, "loop_skipped")
    assert len(skipped) == 1
    assert "passed unjudged" in skipped[0]["reason"]
    assert [u["edge"] for u in r.loops_unresolved] == ["checker->coder"]


# ── 정체 감지는 그대로 산다 ─────────────────────────────────────────

def test_stall_detection_still_ends_a_prose_loop(tmp_path):
    """표지가 안 나오는데 초안이 글자 그대로 같으면 더 돌아도 나올 게 없다."""
    _, r = run(
        _prose_loop("text not contains 'LGTM'"), tmp_path,
        factory=_scripted(coder=["같은 초안"], checker=["아직 아니다"]),
    )
    stalled = _named(r, "loop_stalled")
    assert len(stalled) == 1
    assert stalled[0]["repeated_iteration"] == 0
    assert stalled[0]["nodes"] == ["coder"]     # 판정자는 지문에 안 넣는다
    assert [u.get("stalled") for u in r.loops_unresolved] == [True]


def test_the_cap_still_ends_a_prose_loop(tmp_path):
    """max_iterations 를 두면 표지가 안 나와도 거기서 끝나고 미해결로 남는다."""
    _, r = run(
        _prose_loop("text not contains 'LGTM'", max_iterations=2), tmp_path,
        factory=_scripted(coder=["a", "b", "c", "d"], checker=["no", "no", "no", "no"]),
    )
    assert r.loop_counts["checker->coder"] == 2
    assert len(_named(r, "loop_exhausted")) == 1
    assert [u["iterations"] for u in r.loops_unresolved] == [2]


# ── 문법의 두 갈래 ──────────────────────────────────────────────────

def test_contains_repeats_while_the_marker_is_present(tmp_path):
    """`not` 없는 쪽도 판정이다 — 표지가 있는 동안 돈다."""
    _, r = run(
        _prose_loop("text contains 'RETRY'"), tmp_path,
        factory=_scripted(coder=["draft 1", "draft 2"], checker=["RETRY: 근거가 없다", "충분하다"]),
    )
    assert r.loop_counts["checker->coder"] == 1
    assert _named(r, "loop_skipped") == []


def test_a_marker_with_spaces_works(tmp_path):
    """따옴표 안의 공백 — 표지를 한 낱말로 줄이지 않아도 된다."""
    _, r = run(
        _prose_loop("text not contains 'looks good to me'"), tmp_path,
        factory=_scripted(
            coder=["draft 1", "draft 2"],
            checker=["not yet", "this looks good to me, ship it"],
        ),
    )
    assert r.loop_counts["checker->coder"] == 1
    assert r.loops_unresolved == []


# ── 판정자가 답을 안 냈을 때 (iterate 2회차 — S6 이 낸 구멍 둘) ──────

def test_a_silent_judge_is_recorded_not_passed(tmp_path):
    """`contains` 방향: 빈 판정은 거짓이라 0회로 끝난다 — **조용히 끝나면 무심사 통과다.**"""
    _, r = run(
        _prose_loop("text contains 'RETRY'"), tmp_path,
        factory=_scripted(coder=["draft 1"], checker=[""]),
    )
    skipped = _named(r, "loop_skipped")
    assert len(skipped) == 1 and "passed unjudged" in skipped[0]["reason"]
    assert [u["edge"] for u in r.loops_unresolved] == ["checker->coder"]
    assert r.loop_counts.get("checker->coder") is None


def test_a_silent_judge_does_not_spin_forever(tmp_path):
    """`not contains` 방향: 빈 판정은 참이라 상한이 없으면 영영 돈다 — 유료 CLI 를 계속 부른다.

    정체 감지는 이 자리를 못 막는다. `_loop_fingerprint` 는 본문이 매번 다른 초안을 내면
    지문이 안 겹쳐서 원래 안 걸리게 만들어진 물건이다(코더는 멀쩡한 경우가 가장 흔하다).
    """
    _, r = run(
        _prose_loop("text not contains 'LGTM'"), tmp_path,   # max_iterations 없음
        factory=_scripted(coder=["draft 1", "draft 2", "draft 3"], checker=[""]),
    )
    assert r.loop_counts.get("checker->coder") is None       # 0회 — 진입에서 끊었다
    assert len(_named(r, "loop_skipped")) == 1
    assert [u["iterations"] for u in r.loops_unresolved] == [0]


def test_a_judge_that_goes_silent_mid_loop_is_recorded(tmp_path):
    """첫 회차는 답하고 그 뒤 조용해지는 판정자 — 진입 가드는 첫 회차만 본다."""
    _, r = run(
        _prose_loop("text not contains 'LGTM'"), tmp_path,
        factory=_scripted(coder=["draft 1", "draft 2", "draft 3"],
                          checker=["아직 아니다", "", ""]),
    )
    assert r.loop_counts["checker->coder"] == 1              # 한 회차 돌고 끊었다
    skipped = _named(r, "loop_skipped")
    assert len(skipped) == 1 and "stopped answering" in skipped[0]["reason"]
    assert [u["iterations"] for u in r.loops_unresolved] == [1]


# ── 정방향 분기도 같은 규칙을 받는다 ────────────────────────────────

def _prose_branch(cond_a: str, cond_b: str) -> dict:
    s = team(
        [node("router", "분류하라"), node("simple", "즉답하라"), node("deep", "깊게 파라")],
        [edge("router", "simple", condition=cond_a), edge("router", "deep", condition=cond_b)],
        "deep",
    )
    s["graph"]["final_outputs"] = ["deep", "simple"]
    return s


def test_a_text_branch_condition_selects_a_path(tmp_path):
    out, _ = run(
        _prose_branch("text contains 'SIMPLE'", "text not contains 'SIMPLE'"), tmp_path,
        factory=_scripted(router=["verdict: SIMPLE — 한 줄이면 된다"]),
    )
    assert out["status"] == "completed"
    assert {e["node"] for e in out["node_executions"]} == {"router", "simple"}
    assert out["skipped_nodes"] == ["deep"]
    assert out["branches"] == {"router->simple": True, "router->deep": False}


def test_a_silent_source_does_not_open_a_text_branch(tmp_path):
    """분기의 fail-closed 는 '안 간다' 쪽 — 빈 원문으로 `not contains` 엣지가 열리면 안 된다."""
    out, _ = run(
        _prose_branch("text contains 'SIMPLE'", "text not contains 'SIMPLE'"), tmp_path,
        factory=_scripted(router=[""]),
    )
    assert out["branches"] == {"router->simple": False, "router->deep": False}
    assert sorted(out["skipped_nodes"]) == ["deep", "simple"]


def test_a_text_branch_condition_prunes_the_other_way(tmp_path):
    out, _ = run(
        _prose_branch("text contains 'SIMPLE'", "text not contains 'SIMPLE'"), tmp_path,
        factory=_scripted(router=["이건 조사가 필요하다"]),
    )
    assert {e["node"] for e in out["node_executions"]} == {"router", "deep"}
    assert out["skipped_nodes"] == ["simple"]


def test_a_json_field_named_text_is_not_a_text_predicate(tmp_path):
    """`output.text == …` 는 여전히 파싱된 객체를 본다 — 연산자로 갈린다."""
    checker = node("checker", "검토하라", output_contract="structured_json",
                   output_schema={"text": "str"})
    s = team([node("coder"), checker],
             [edge("coder", "checker"),
              edge("checker", "coder", condition="output.text != 'LGTM'")],
             "checker")
    _, r = run(s, tmp_path, factory=_scripted(
        coder=["draft 1", "draft 2"],
        checker=[json.dumps({"text": "not yet"}), json.dumps({"text": "LGTM"})]))
    assert r.loop_counts["checker->coder"] == 1
    assert _named(r, "loop_skipped") == []
