"""구조화 출력이 자기 스키마의 되비침이거나 열거 힌트 밖의 값이면 parse_error 다 (D116, 실모델 run 82b3d2feaf65).

화면 스크랩이 TUI 에 되비친 프롬프트 속 스키마 JSON(`{"verdict": "pass|fail", "failed_items": "list", ...}`)을
검증 결과로 넘겼고, `verdict: "pass|fail"` 이 판정이 되어 재작업 조건이 거짓이 됐다 — 검증 없이 종합으로 넘어갔다.
여기서 잠그는 것: 파서가 그것을 답으로 안 받고, 러너는 1회 재요청 규칙을 그대로 지키며, 옛 run 의 그런 기록은
재개가 복원하지 않고, mock 은 열거 힌트 안에서 답한다(R-6).
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.output_parser import enum_values, parse_output, schema_violation

from _m2_helpers import edge, make_runner, node, run, team

SCHEMA = {"verdict": "pass|fail", "failed_items": "list", "correct_answers": "str", "feedback": "str"}
ECHO = json.dumps(SCHEMA)


# ── 파서 ─────────────────────────────────────────────────────────────
def test_enum_hints_are_read_from_the_first_word_only():
    assert enum_values("pass|fail") == ["pass", "fail"]
    assert enum_values("retry|stop — 설명이 뒤에 붙는다") == ["retry", "stop"]
    assert enum_values("work|reference - 이긴 쪽") == ["work", "reference"]
    assert enum_values("list — 참여자 라벨") is None
    assert enum_values("str - a|b 가 설명에 있어도 첫 낱말이 아니면 열거가 아니다") is None
    assert enum_values(None) is None


def test_the_echoed_schema_is_a_parse_error_not_a_verdict():
    p = parse_output(f"prompt text …\n{ECHO}\n", "structured_json", SCHEMA)
    assert not p.ok and p.value is None
    assert p.error.startswith("schema echo:") and "verdict" in p.error


def test_a_type_word_echo_is_caught_even_alone():
    p = parse_output(json.dumps({"verdict": "fail", "failed_items": "list", "feedback": "x"}),
                     "structured_json", SCHEMA)
    assert not p.ok and "failed_items" in p.error


def test_a_value_outside_the_enum_is_a_parse_error():
    p = parse_output(json.dumps({"verdict": "maybe", "feedback": "x"}), "structured_json", SCHEMA)
    assert not p.ok and p.error.startswith("enum:") and "verdict" in p.error
    p2 = parse_output(json.dumps({"verdict": None}), "structured_json", SCHEMA)
    assert not p2.ok


def test_case_only_differences_are_canonicalised_to_the_hint_spelling():
    p = parse_output(json.dumps({"verdict": " PASS ", "feedback": "ok"}), "structured_json", SCHEMA)
    assert p.ok and p.value["verdict"] == "pass", "조건식은 대소문자를 구별한다 — 힌트 철자로 고쳐 넣는다"


def test_a_real_answer_and_a_schemaless_parse_are_unchanged():
    good = {"verdict": "fail", "failed_items": ["q2"], "correct_answers": "1591", "feedback": "q2 wrong"}
    p = parse_output(json.dumps(good), "structured_json", SCHEMA)
    assert p.ok and p.value == good
    assert parse_output(ECHO, "structured_json").ok, "스키마를 안 주면 종전 그대로(추출만)"
    assert schema_violation({"x": 1}, None) is None


# ── 러너 ─────────────────────────────────────────────────────────────
def _checker(**extra):
    return node("verifier", output_contract="structured_json", output_schema=dict(SCHEMA), **extra)


def test_an_echo_twice_is_parse_error_and_the_retry_prompt_names_the_rule(tmp_path):
    seen: list[str] = []

    class Echo(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            seen.append(prompt)
            return AdapterResult(text=ECHO, duration=0.0, ok=True)

    s = team([_checker()], [], "verifier")
    out, _ = run(s, tmp_path, factory=lambda e: Echo(e))
    ex = out["node_executions"][-1]
    assert ex["status"] == "parse_error" and ex["parse_error"].startswith("schema echo")
    assert ex["output_parsed"] is None
    assert out["status"] == "failed"
    assert len(seen) == 2, "재요청은 1회다"
    assert "스키마의 설명을 옮겨 적은 것이 아니라" in seen[1]


def test_an_echoed_verdict_does_not_close_the_rework_loop(tmp_path):
    """skip 정책이어도 되비친 판정으로 루프가 닫히지 않는다 — 미해결로 남는다(종료 코드 1)."""
    s = team([node("worker"), _checker()],
             [edge("worker", "verifier"),
              edge("verifier", "worker", condition="output.verdict == 'fail'", max_iterations=1)],
             "worker", policy={"on_node_failure": "skip"})
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={"verifier": [ECHO]}))
    assert out["outcome"]["unresolved"], "판정을 못 읽었는데 미해결 기록이 없다"
    assert out["outcome"]["unresolved"][0]["checker"] == "verifier"
    assert out["outcome"]["verifier_verdict"] != "pass|fail"


def test_resume_does_not_restore_an_echoed_verdict(tmp_path):
    s = team([node("worker"), _checker()], [edge("worker", "verifier")], "verifier")
    prev = {"run_id": "old", "loop_counts": {}, "node_executions": [
        {"node": "worker", "iteration": 1, "status": "ok", "output_raw": "w", "output_parsed": None},
        {"node": "verifier", "iteration": 1, "status": "ok", "output_raw": ECHO, "output_parsed": dict(SCHEMA)},
    ]}
    r = make_runner(s, tmp_path, resume_from=prev)
    assert "worker" in r._resume_skip and "verifier" not in r._resume_skip
    out = asyncio.run(r.run())
    assert [e["node"] for e in out["node_executions"]] == ["verifier"]
    assert out["node_executions"][0]["output_parsed"]["verdict"] in ("pass", "fail")


# ── mock 이 열거 힌트를 따른다(R-6) ────────────────────────────────────
def test_the_mock_answers_inside_enum_hints_and_ends_reflexion_before_the_cap(tmp_path):
    from _teams import reflexion          # 판정 열거 `pass|fail` 의 evaluator 와 교훈만 쓰는 reflector · 상한 4

    out, _ = run(reflexion(), tmp_path)
    assert out["status"] == "completed", out["status"]
    assert out["loop_counts"]["evaluator->reflector"] == 1, "fail → pass — 상한(4) 전에 끝나야 한다"
    assert not out["outcome"]["unresolved"]
    assert not [e for e in out["node_executions"] if e["status"] == "parse_error"]


def test_the_mock_keeps_non_verdict_enums_on_the_first_alternative():
    from backend.executor.adapters.mock import default_responder

    raw = default_responder("p", {"id": "sources", "output_contract": "structured_json",
                                  "output_schema": {"status": "ready|blocked", "sources": "list"}}, 0, "m")
    obj = json.loads(raw)
    assert obj["status"] == "ready" and isinstance(obj["sources"], list)
    raw2 = default_responder("p", {"id": "reflector", "output_contract": "structured_json",
                                   "output_schema": {"verdict": "retry|stop", "lessons": "list"}}, 0, "m")
    raw3 = default_responder("p", {"id": "reflector", "output_contract": "structured_json",
                                   "output_schema": {"verdict": "retry|stop", "lessons": "list"}}, 1, "m")
    assert json.loads(raw2)["verdict"] == "retry" and json.loads(raw3)["verdict"] == "stop"


# ── 테스트 품질(2차 감사) — 돌연변이가 살아남던 갈래 ─────────────────────────
def test_a_type_word_echo_behind_a_described_hint_is_caught():
    """타입 낱말 갈래 — 힌트가 `"list - 설명"` 이고 값이 `"list"` 하나면 되비침이다. 위 테스트는 힌트가 낱말 그대로라
    '힌트 문장 그대로' 갈래가 먼저 잡아, 이 갈래를 꺼도 초록이었다(돌연변이 R1b.type_word_echo_off)."""
    schema = {"verdict": "pass|fail", "sources": "list - 직접 확인한 URL", "count": "int - 개수"}
    p = parse_output(json.dumps({"verdict": "pass", "sources": "list", "count": 3}), "structured_json", schema)
    assert not p.ok and p.error == "schema echo: sources"
    p2 = parse_output(json.dumps({"verdict": "pass", "sources": ["https://a"], "count": "INT"}), "structured_json", schema)
    assert not p2.ok and p2.error == "schema echo: count"
    ok = parse_output(json.dumps({"verdict": "pass", "sources": ["list"], "count": 3}), "structured_json", schema)
    assert ok.ok, "목록 안의 낱말은 되비침이 아니다"


def test_a_fallback_candidate_is_checked_against_the_schema_too(tmp_path):
    """폴백 후보의 답도 스키마 가드를 지난다 — 폴백 경로에서 schema 를 빼도 초록이던 갈래(돌연변이
    R1b.fallback_parse_without_schema). 되비친 스키마가 폴백의 '성공' 으로 판정이 되면 안 된다."""
    echo = json.dumps({"verdict": "pass|fail", "feedback": "str"})

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if self.model_entry.get("id") == "claude-code":
                return AdapterResult(text="", duration=0.0, ok=False, error="429 rate limit exceeded")
            return AdapterResult(text=echo, duration=0.0, ok=True)

    n = node("judge", output_contract="structured_json", output_schema=dict(SCHEMA), fallback_models=[{"id": "codex"}])
    out, _ = run(team([n], [], "judge", policy={"retry_per_node": 0}), tmp_path, factory=lambda e: A(e))
    assert out["model_fallbacks"] and out["model_fallbacks"][0]["to"] == "codex"
    last = out["node_executions"][-1]
    assert last["status"] == "parse_error" and last["parse_error"].startswith("schema echo")


def test_a_nested_schema_is_guarded_too():
    """중첩 스키마(2차 감사 V2-E-19) — 예전엔 top-level 만 봐서 안쪽 객체의 되비침·열거 밖 값이 그대로 통과했다."""
    schema = {"result": {"verdict": "pass|fail", "notes": "str"}, "items": [{"status": "ready|blocked"}]}
    echo = parse_output(json.dumps({"result": {"verdict": "pass|fail", "notes": "x"}, "items": []}), "structured_json", schema)
    assert not echo.ok and echo.error == "schema echo: result.verdict"
    bad = parse_output(json.dumps({"result": {"verdict": "pass", "notes": "x"},
                                   "items": [{"status": "ready"}, {"status": "maybe"}]}), "structured_json", schema)
    assert not bad.ok and bad.error.startswith("enum: items[1].status='maybe'")
    good = parse_output(json.dumps({"result": {"verdict": "PASS", "notes": "x"}, "items": [{"status": "Ready"}]}),
                        "structured_json", schema)
    assert good.ok and good.value["result"]["verdict"] == "pass" and good.value["items"][0]["status"] == "ready"
