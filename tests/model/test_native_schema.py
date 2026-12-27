"""JSON 노드의 출력 계약을 벤더가 강제하게 한다(D130) — 힌트 스키마 → JSON Schema → 벤더의 구조화 출력 플래그.

노드의 `output_schema` 는 사람이 읽는 힌트(`"verdict": "pass|fail — 설명"`)라 지금까지 프롬프트의 부탁이었다. claude·grok 의
`--json-schema` 와 codex 의 `--output-schema` 는 같은 계약을 벤더가 지키게 한다. 2026-09-28 에 이 기계에서 세 벤더 모두
스키마에 맞는 JSON 을 답으로 냈고, codex 는 `items` 없는 배열을 400 으로 거절했다 — 그래서 codex 에는 엄격한 모양으로 옮긴다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from backend.automations.scheduler import REPORT_SCHEMA
from backend.executor.adapters import claude_cli, codex_cli, grok_cli
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.output_parser import json_schema_of, native_schema, parse_output
from backend.executor.prompt_composer import _output_instructions

VERDICT = {"verdict": "pass|fail — 산출물이 기준을 이겼을 때만 pass",
           "failed_items": "list - 통과하지 못한 수용 기준 원문과 이유", "feedback": "str"}
ANSWER = {"verdict": "fail", "failed_items": ["handles empty input"], "feedback": "handle it"}
REPORT = {"report": {"title": "All 3 tests pass", "body": "Nothing to fix.", "links": []}, "state": {"failed": 0}}


# ── 변환 ───────────────────────────────────────────────────────────────
def test_a_verdict_schema_becomes_a_closed_object():
    out = json_schema_of(VERDICT)
    assert out == {
        "type": "object", "additionalProperties": False, "required": ["verdict", "failed_items", "feedback"],
        "properties": {
            "verdict": {"type": "string", "enum": ["pass", "fail"], "description": "산출물이 기준을 이겼을 때만 pass"},
            "failed_items": {"type": "array", "description": "통과하지 못한 수용 기준 원문과 이유"},
            "feedback": {"type": "string"},
        },
    }


def test_strict_gives_every_array_an_item_type():
    out = json_schema_of(VERDICT, strict=True)
    assert out["properties"]["failed_items"] == {"type": "array", "items": {"type": "string"},
                                                 "description": "통과하지 못한 수용 기준 원문과 이유"}


@pytest.mark.parametrize("hint,expected", [
    ("str", {"type": "string"}), ("text — 본문", {"type": "string", "description": "본문"}),
    ("int", {"type": "integer"}), ("number - 점수", {"type": "number", "description": "점수"}),
    ("bool", {"type": "boolean"}), ("한 문단 요약", {"type": "string", "description": "한 문단 요약"}),
    ("retry|stop", {"type": "string", "enum": ["retry", "stop"]}),
    (["str"], {"type": "array", "items": {"type": "string"}}),
    ({"score": "number"}, {"type": "object", "properties": {"score": {"type": "number"}}, "required": ["score"],
                           "additionalProperties": False}),
    ([{"name": "str"}], {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}},
                                                    "required": ["name"], "additionalProperties": False}}),
])
def test_each_hint_shape(hint, expected):
    assert json_schema_of({"f": hint})["properties"]["f"] == expected
    assert json_schema_of({"f": hint}, strict=True)["properties"]["f"] == expected


@pytest.mark.parametrize("schema", [None, {}, [], "verdict", 3, {"": "str"}, {1: "str"}])
def test_nothing_to_convert_is_none(schema):
    assert json_schema_of(schema) is None and json_schema_of(schema, strict=True) is None


@pytest.mark.parametrize("hint", ["dict", "object — 메타", 3, None, [{"x": "dict"}], {"inner": "dict"}])
def test_strict_gives_up_on_what_it_cannot_describe(hint):
    """속성을 모르는 객체는 엄격한 벤더가 받지 않는다 — 그 호출은 플래그 없이 간다(프롬프트의 계약은 남는다)."""
    assert json_schema_of({"f": hint, "g": "str"}, strict=True) is None
    assert json_schema_of({"f": hint, "g": "str"}) is not None


# 팀이 노드에 쓰는 힌트 스키마의 표본 — 지운 출하 프리셋(2026-10-11)의 것에서 힌트 꼴마다 하나 이상 골랐다(설명 없는 열거 · `—` 설명이
# 붙은 열거 · `-`/`—` 설명이 붙은 목록과 글 · 맨 str/list · 갈래가 셋 이상인 열거). 문구는 원본 그대로다.
TEAM_HINTS = {
    "gauntlet_critic": {"winner": "work|reference — 나란히 놓고 비교해 이긴 쪽",
                        "verdict": "pass|fail — 산출물이 기준을 이겼을 때만 pass",
                        "biggest_gap": "str — 남은 격차 중 가장 큰 것 하나",
                        "instruction": "str — 다음 라운드에 무엇을 할지, 실행 가능한 지시"},
    "plan_build_verify_planner": {"goal": "str - 무엇을 왜 만드는가", "plan": "list - 순서 있는 구현 단계",
                                  "files": "list - 만들거나 고칠 파일 경로",
                                  "acceptance_criteria": "list - 참/거짓으로 확인 가능한 관찰 문장",
                                  "risks": "list - 가정과 위험"},
    "plan_build_verify_reviewer": {"verdict": "approve|replan", "reasons": "list - 판단 근거와 재계획이 필요한 이유",
                                   "final_answer": "str - 사용자에게 전할 결과와 남은 위험"},
    "router_triage": {"route": "code|research|analysis|general", "reason": "str - 그 경로를 고른 근거 한두 문장",
                      "brief": "str - 전문가에게 넘길 과제 정리(사용자의 제약·수치·형식 요구 보존)"},
    "supervisor_manager": {"next": "builder|checker|done", "instruction": "str", "final_answer": "str"},
    "map_reduce_mapper": {"status": "done|blocked", "item": "str - 맡은 항목을 한 줄로",
                          "result": "str - 처리 결과와 근거 위치"},
    "critic_panel_critic": {"severity": "blocking|minor|none", "findings": "list - 위치 · 틀린 것 · 근거 · 고칠 방향",
                            "unverified": "list - 확인하지 못한 주장과 확인에 필요한 것"},
    "llm_blender_ranker": {"ranking": "list — 우수한 순서의 참여자 라벨", "pairwise_notes": "str",
                           "top_strengths": "str — 상위 후보들의 강점 요약"},
    "pipeline_verifier": {"verdict": "pass|fail", "failed_items": "list", "feedback": "str"},
    "research_concept": {"status": "complete|blocked", "artifacts": "list - 실제 생성한 이미지 파일 경로",
                         "missing_tools": "list - 없는 도구", "handoff": "str - 이미지 생성 인계",
                         "approved_design": "str - 전체 설계와 근거"},
}


@pytest.mark.parametrize("name", sorted(TEAM_HINTS))
def test_team_hint_schemas_convert_and_are_valid_json_schemas(name):
    """팀이 쓰는 힌트는 전부 옮겨지고(느슨 · 엄격 둘 다), 결과는 JSON Schema 로 읽힌다. 예전엔 출하 프리셋 전부를 훑었다."""
    for strict in (False, True):
        out = json_schema_of(TEAM_HINTS[name], strict=strict)
        assert out is not None, (name, strict)
        Draft202012Validator.check_schema(out)


def test_a_conforming_answer_passes_both_the_schema_and_the_parser():
    Draft202012Validator(json_schema_of(VERDICT, strict=True)).validate(ANSWER)
    parsed = parse_output(json.dumps(ANSWER), "structured_json", VERDICT)
    assert parsed.ok and parsed.value == ANSWER


@pytest.mark.parametrize("node", [
    {"output_contract": "prose", "output_schema": VERDICT}, {"output_schema": VERDICT},
    {"output_contract": "structured_json"}, {"output_contract": "structured_json", "output_schema": {}},
])
def test_only_json_nodes_with_a_schema_get_the_flag(node):
    assert native_schema(node) is None


# ── 이미 JSON Schema 인 계약(보고 Routine) ─────────────────────────────
def test_a_contract_that_is_a_json_schema_already_keeps_its_shape():
    """힌트로 읽으면 `{"type": …, "properties": …}` 꼴의 답을 강제한다 — 보고가 나올 수 없고, 파서는 그 답을 되비침으로 버린다."""
    assert json_schema_of(REPORT_SCHEMA) == REPORT_SCHEMA
    # 엄격한 벤더의 규칙(모든 객체에 속성)은 지키지 않는 스키마다 — 플래그 없이 프롬프트의 계약으로 간다
    assert json_schema_of(REPORT_SCHEMA, strict=True) is None


def test_the_prompt_calls_a_json_schema_by_its_name():
    """"키와 각 값의 의미" 라고 하면 `type` · `properties` 가 답의 키가 된다."""
    told = _output_instructions({"output_contract": "structured_json", "output_schema": REPORT_SCHEMA})
    assert "아래 JSON Schema 에 맞는" in told and "키와 각 값의 의미" not in told and '"maxLength": 120' in told
    assert "스키마(키와 각 값의 의미)" in _output_instructions({"output_contract": "structured_json", "output_schema": VERDICT})


def test_a_vendor_that_knows_no_limits_gets_the_shape_alone():
    schema = {"type": "object", "properties": {"maxItems": {"type": "integer"}, "names": {"type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 9}}}}
    node = {"output_contract": "structured_json", "output_schema": schema}
    assert native_schema(node) == schema
    assert native_schema(node, limits=False)["properties"] == {"maxItems": {"type": "integer"}, "names": {"type": "array", "items": {"type": "string"}}}
    assert native_schema({"output_contract": "prose"}, limits=False) is None


def test_the_parser_takes_the_report_and_not_an_example_after_it():
    text = json.dumps(REPORT) + '\nThe next one could look like {"title": "Two tests fail"}.'
    parsed = parse_output(text, "structured_json", REPORT_SCHEMA)
    assert parsed.ok and parsed.value == REPORT


# ── 어댑터 ─────────────────────────────────────────────────────────────
JSON_NODE = {"id": "n", "output_contract": "structured_json", "output_schema": VERDICT}


def _call(monkeypatch, tmp_path, mod, adapter, stdout, node, *, lastmsg=None, **kw):
    cap: dict = {}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"] = list(args)
        if "--output-schema" in args:
            cap["schema_file"] = json.loads(Path(args[args.index("--output-schema") + 1]).read_text(encoding="utf-8"))
        if lastmsg is not None and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(lastmsg, encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(mod, "run_cli", _run)
    cap["result"] = asyncio.run(adapter.call("p", node, tmp_path, **kw))
    return cap


def test_claude_sends_the_schema_and_reads_the_answer(monkeypatch, tmp_path):
    out = json.dumps({"type": "result", "subtype": "success", "result": json.dumps(ANSWER),
                      "structured_output": ANSWER, "usage": {"input_tokens": 1, "output_tokens": 1}})
    cap = _call(monkeypatch, tmp_path, claude_cli, ClaudeCLIAdapter({"id": "claude-code", "command": "claude"}),
                out, JSON_NODE)
    sent = json.loads(cap["args"][cap["args"].index("--json-schema") + 1])
    assert sent == json_schema_of(VERDICT)
    assert json.loads(cap["result"].text) == ANSWER


@pytest.mark.parametrize("mod,adapter,limits", [
    (claude_cli, ClaudeCLIAdapter({"id": "claude-code", "command": "claude"}), True), (grok_cli, GrokCLIAdapter({"id": "grok-cli", "command": "grok"}), False),
])
def test_a_report_routine_asks_the_vendor_for_a_report(monkeypatch, tmp_path, mod, adapter, limits):
    cap = _call(monkeypatch, tmp_path, mod, adapter, json.dumps({"result": json.dumps(REPORT), "text": json.dumps(REPORT)}),
                {"id": "n", "output_contract": "structured_json", "output_schema": REPORT_SCHEMA})
    asked = json.loads(cap["args"][cap["args"].index("--json-schema") + 1])
    assert Draft202012Validator(asked).is_valid(REPORT) and set(asked["properties"]) == {"report", "state"}
    assert ("maxLength" in json.dumps(asked)) is limits
    parsed = parse_output(cap["result"].text, "structured_json", REPORT_SCHEMA)
    assert parsed.ok and parsed.value == REPORT


def test_claude_falls_back_to_the_structured_object_when_the_text_is_empty(monkeypatch, tmp_path):
    out = json.dumps({"type": "result", "subtype": "success", "result": "", "structured_output": ANSWER})
    cap = _call(monkeypatch, tmp_path, claude_cli, ClaudeCLIAdapter({"id": "claude-code", "command": "claude"}),
                out, JSON_NODE)
    assert cap["result"].ok and json.loads(cap["result"].text) == ANSWER


@pytest.mark.parametrize("key", ["structuredOutput", "structured_output"])
def test_grok_sends_the_schema_and_reads_either_spelling(monkeypatch, tmp_path, key):
    cap = _call(monkeypatch, tmp_path, grok_cli, GrokCLIAdapter({"id": "grok-cli", "command": "grok"}),
                json.dumps({"text": "", "stopReason": "end_turn", key: ANSWER}), JSON_NODE)
    assert json.loads(cap["args"][cap["args"].index("--json-schema") + 1]) == json_schema_of(VERDICT)
    assert cap["result"].ok and json.loads(cap["result"].text) == ANSWER


# 격리 모드 Codex 는 홈의 `auth.json` 을 격리 홈에 링크(안 되면 복사)한다 - `sealed_home` 이 없으면 그 원본이 이 기계의 실홈이다(`_hermetic_codex_home`)
@pytest.mark.usefixtures("sealed_home")
def test_codex_writes_a_strict_schema_file_next_to_the_answer(monkeypatch, tmp_path):
    art = tmp_path / "art"
    art.mkdir()
    cap = _call(monkeypatch, tmp_path, codex_cli, CodexCLIAdapter({"id": "codex", "command": "codex"}), "",
                JSON_NODE, lastmsg=json.dumps(ANSWER), artifacts_dir=art)
    assert cap["schema_file"] == json_schema_of(VERDICT, strict=True)
    assert Path(cap["args"][cap["args"].index("--output-schema") + 1]).parent == art.resolve()
    assert json.loads(cap["result"].text) == ANSWER


@pytest.mark.usefixtures("sealed_home")
def test_codex_leaves_no_schema_file_behind_without_an_artifacts_folder(monkeypatch, tmp_path):
    cap = _call(monkeypatch, tmp_path, codex_cli, CodexCLIAdapter({"id": "codex", "command": "codex"}), "",
                JSON_NODE, lastmsg=json.dumps(ANSWER))
    assert not Path(cap["args"][cap["args"].index("--output-schema") + 1]).exists()


@pytest.mark.usefixtures("sealed_home")
def test_codex_does_not_send_the_flag_on_resume(monkeypatch, tmp_path):
    """`codex exec resume` 는 받는 인자가 적다 — 모르는 플래그는 기동 실패다."""
    entry = {"id": "codex", "command": "codex", "supports_session": True}
    stdout = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(ANSWER)}})
    cap = _call(monkeypatch, tmp_path, codex_cli, CodexCLIAdapter(entry), stdout,
                {**JSON_NODE, "memory": "session"}, resume_token="t-1")
    assert "--output-schema" not in cap["args"] and cap["args"][1:3] == ["exec", "resume"]


@pytest.mark.parametrize("mod,adapter,stdout,flag", [
    (claude_cli, ClaudeCLIAdapter({"id": "claude-code", "command": "claude"}), json.dumps({"result": "x"}), "--json-schema"),
    (grok_cli, GrokCLIAdapter({"id": "grok-cli", "command": "grok"}), json.dumps({"text": "x"}), "--json-schema"),
    (codex_cli, CodexCLIAdapter({"id": "codex", "command": "codex"}), "", "--output-schema"),
])
@pytest.mark.usefixtures("sealed_home")
def test_prose_nodes_get_no_flag(monkeypatch, tmp_path, mod, adapter, stdout, flag):
    cap = _call(monkeypatch, tmp_path, mod, adapter, stdout, {"id": "n"}, lastmsg="x")
    assert flag not in cap["args"]
