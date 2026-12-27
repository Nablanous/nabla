"""모델·강도 판정 — `frontend/src/lib/chatModel.js` 의 순수한 부분을 node 로 불러 잰다.

모델(submodel)과 추론 강도를 무엇을 보이고 무엇을 요청에 싣는지가 화면의 판정 한 곳(`chatModel.js`)에 있어서 여기서 표로 잰다(2026-09-29 요청).
Agent Hub · Studio 가 같은 판정을 쓰고, 서버의 판정이 이 표와 같아야 한다(D144). 웹 Chat 의 칩 · 선택 저장 · 앞 대화 싣기
(`chatPicks.js` · `chatReplay.js`)는 Nabla 의 Chat 화면과 함께 걷었다(D654). 터미널 Chat(TUI)은 엔진 대화가 되어(D651 3단계) 기본 에이전트의 모델 · 강도 목록만
같은 규칙으로 읽는다(`backend/tui/model.py` - 그 대조는 `tests/surface/test_effort_parity.py` 가 잰다).

1. 강도 목록의 기준 — 화면의 `effortBasis`·`allowedEfforts` 와 서버의 `single.effort_basis`·`allowed_efforts` 가 같은 입력에
   같은 답을 내는지 **같은 표**로 잰다(두 언어가 갈라지면 픽커엔 뜨는데 실행이 400 을 내거나, 그 반대가 된다). 서버 쪽 표
   (`tests/model/test_effort_basis.py` 의 CASES)를 화면에 그대로 먹이고, 실제 카탈로그 모양의 자리 몇 개는 여기서 두 언어를 함께 잰다.
2. DeepSeek 강도 별칭은 지금 값일 때만 보이고, 동적 워크플로 강도는 ⚡ 로 표시된다.
3. Del 의 선택지 — 에이전트별 무리(고정한 에이전트 먼저, 그다음 로스터 순서), 작업형 행은 빠지고 끊긴 행은 고를 수 없다.
   아무것도 안 고른 Del 턴의 요청에는 실행체·모델·강도가 없다. 점수로 고르기 전(첫 턴 전)에는 강도 칩이 없다.
   이미 고른 행은 그 뒤 끊기거나 사라져도 요청에 남는다(서버가 까닭과 함께 거절한다 — 조용히 다른 실행체로 넘어가지 않는다).
   끊긴 선택·고정은 칩 글과 따로 알린다(`warn` — 칩 글은 폭에서 잘린다). plan 을 프롬프트로만 부탁하는 행은 'no plan' 표지를 단다.
   별칭 강도는 칩과 답 머리가 실제로 도는 단계로 보인다. 이 묶음은 옛 터미널 Chat 의 규칙이었다(D651 3단계부터 터미널의 Del 도 엔진 위 Del 이라 쓰지 않는다) —
   웹 Chat 의 Del 은 칩이 없고 턴마다 매니페스트의 첫 선호 모델을 싣는다(`delLockFields`, owner 결정 2026-11-06). 서버는 그 턴을 고정값 · 앞 실행체와
   무관하게 그 모델로 돌리고, 끊기면 넘어가지 않고 거절한다.
4. 로스터 턴의 요청에는 **고른 것이고 지금도 맞는 것**만 실린다. 앞 턴의 재개 열쇠는 상대·작업 폴더·세션의 자리(계정 폴더 · 끝점)·도는 모델이 같을 때만
   잇는다 — 재개한 세션을 새 모델로 잇는 에이전트(로스터 응답의 `chat_resume`)만 모델이 달라도 잇는다(D535).
5. 서버의 거절(400) 뒤 한 마디 — 그 거절의 까닭이 고른 것일 때만 지우는 칩을 말하고, 모델을 안 고른 Del 턴이 꼬리 없는 실행체
   없음 거절(연결된 실행체가 아예 없다 — 첫 실행)을 받았을 때만 Agents 를 열라고 한다. 서버 거절 문구의 머리로 된 표로 잰다(작업 폴더·git·첨부 같은
   거절에 "Default 를 고르라" 고 하지 않고, 서버가 꼬리로 할 일을 이미 말한 거절에 덧붙이지 않는다).

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT
from _optional import needs

LIB = REPO_ROOT / "frontend" / "src" / "lib"
CHAT_MODEL = LIB / "chatModel.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => (typeof mod[fn] === 'function' ? mod[fn](...args) : mod[fn]) ?? null)))
"""

def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _run(node: str, args: list[str]) -> list:
    proc = subprocess.run([node, *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _js(tmp_path, *calls, module=CHAT_MODEL):
    """`module`(기본 chatModel.js)의 함수를 차례로 부른 결과 — calls 는 (함수 이름, [인자…])."""
    node = _node()
    runner = tmp_path / "chat-model.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    return _run(node, [str(runner), str(module), str(data)])


# ── 카탈로그 행(발견·동적 워크플로가 얹힌 `GET /api/registry/models` 모양) ─────────────────────────
GROK = {"id": "grok-cli", "interface": "cli", "cli_model": "grok-4.7", "submodels": ["grok-4.7", "grok-4.5"],
        "efforts": ["low", "medium", "high"],
        "submodel_efforts": {"grok-4.7": ["low", "medium", "high", "xhigh"], "grok-4.5": ["low", "medium", "high"]}}
# 기본 모델이 강도를 안 받는 변형이다 — 격리 모드에서 아무것도 안 고르면 강도가 없어야 한다
KIMI = {"id": "kimi", "interface": "cli", "cli_model": "kimi-code/kimi-for-coding-highspeed",
        "submodels": ["kimi-code/kimi-for-coding", "kimi-code/kimi-for-coding-highspeed"],
        "efforts": ["low", "high", "max"],
        "submodel_efforts": {"kimi-code/kimi-for-coding": ["low", "high", "max"], "kimi-code/kimi-for-coding-highspeed": []}}
# API 행은 api.model 이 도는 모델이다 — 떠돌이 cli_model 은 보지 않는다
GEMINI = {"id": "gemini-api", "interface": "api", "cli_model": "stray", "api": {"model": "gemini-3.6-flash"},
          "submodels": ["gemini-3.8-flash", "gemini-3.6-flash"], "efforts": ["low", "medium", "high"],
          "submodel_efforts": {"gemini-3.6-flash": ["minimal", "low", "medium", "high"], "stray": ["max"]}}
# 기본 모델이 없는 행 — submodels[0] 으로 떨어지지 않는다
NO_DEFAULT = {"id": "plain", "interface": "cli", "submodels": ["a", "b"], "efforts": ["y"], "submodel_efforts": {"a": ["x"]}}
# agy — 표시명의 강도가 submodel_efforts 로 쪼개진 모양(엔트리 목록은 비었다)
AGY = {"id": "antigravity", "interface": "cli", "cli_model": "Gemini 3.6 Flash",
       "submodels": ["Gemini 3.8 Flash", "Gemini 3.6 Flash"], "efforts": [],
       "submodel_efforts": {"Gemini 3.8 Flash": ["high", "medium", "low"], "Gemini 3.6 Flash": ["high", "medium", "low"]}}

# (무엇을, 엔트리, 고른 submodel, 하네스 모드, 기준, 받는 강도)
BASIS_CASES = [
    ("inherit agent without a submodel reads the entry list", GROK, "", "inherit", None, ["low", "medium", "high"]),
    ("isolated agent without a submodel reads the running default", GROK, "", "isolated", "grok-4.7",
     ["low", "medium", "high", "xhigh"]),
    ("a picked submodel wins over the mode", GROK, "grok-4.5", "inherit", "grok-4.5", ["low", "medium", "high"]),
    ("a submodel that is not a key reads the entry list", GROK, "grok-9", "isolated", "grok-9", ["low", "medium", "high"]),
    ("an empty per-submodel list wins", KIMI, "kimi-code/kimi-for-coding-highspeed", "inherit",
     "kimi-code/kimi-for-coding-highspeed", []),
    ("isolated default with an empty list takes no effort", KIMI, "", "isolated", "kimi-code/kimi-for-coding-highspeed", []),
    ("inherit ignores the isolated default", KIMI, "", "inherit", None, ["low", "high", "max"]),
    ("an api entry runs api.model, not cli_model", GEMINI, "", "isolated", "gemini-3.6-flash",
     ["minimal", "low", "medium", "high"]),
    ("no submodels[0] fallback", NO_DEFAULT, "", "isolated", None, ["y"]),
    ("agy isolated without a submodel uses the cli_model basis", AGY, "", "isolated", "Gemini 3.6 Flash",
     ["high", "medium", "low"]),
    ("agy inherit without a submodel takes no effort", AGY, "", "inherit", None, []),
]


def test_the_server_case_table_gives_the_same_answers_in_js(tmp_path):
    """서버 쪽 표(`tests/model/test_effort_basis.py` 의 CASES — 파이썬 절반이 같은 표를 잰다)를 화면의 규칙에 그대로 먹인다."""
    from tests.model.test_effort_basis import CASES

    js = _js(tmp_path, *[(fn, [c["entry"], c["submodel"], c["harness_mode"]]) for c in CASES
                         for fn in ("effortBasis", "allowedEfforts")])
    for i, case in enumerate(CASES):
        assert (js[2 * i] or None, js[2 * i + 1]) == (case["basis"], case["allowed"]), case["name"]


def test_effort_basis_is_one_rule_in_both_languages(tmp_path):
    """실제 카탈로그 모양의 자리들(agy 의 쪼갠 강도 · 강도 없는 기본 변형 · api.model) — 두 언어를 같은 표로 잰다."""
    from backend import single

    js = _js(tmp_path, *[(fn, [entry, sub, mode]) for _, entry, sub, mode, _, _ in BASIS_CASES
                         for fn in ("effortBasis", "allowedEfforts")])
    for i, (what, entry, sub, mode, basis, levels) in enumerate(BASIS_CASES):
        assert (js[2 * i] or None, js[2 * i + 1]) == (basis, levels), f"JS: {what}"
        py = (single.effort_basis(entry, sub or None, harness_mode=mode),
              single.allowed_efforts(entry, sub or None, harness_mode=mode))
        assert py == (basis, levels), f"Python: {what}"


def test_a_build_node_takes_the_efforts_of_the_submodel_its_flattened_node_runs(tmp_path):
    """Build 인스펙터의 강도 목록(`nodeEfforts`) — 평탄화(`composite.resolve_agents`)는 로스터 값을 키 단위 setdefault 로 얹으므로
    노드가 `model` 을 적었으면 그 submodel(없으면 빈 값), 안 적었으면 에이전트의 engine.submodel 이 기준이다. 하네스 모드는
    노드 > 로스터의 파생 칸 > 격리. 예전 인스펙터는 engine.submodel 을 안 봐서 haiku 로 고정한 에이전트에 xhigh 를 내보였고
    Ask with this role 은 게이트가 400 으로 거절했다(D144 후속)."""
    claude = {"id": "claude-code", "interface": "cli", "cli_model": "claude-fable-5-1",
              "submodels": ["claude-fable-5-1", "claude-haiku-4-5"], "efforts": ["low", "medium", "high", "xhigh", "max"],
              "submodel_efforts": {"claude-haiku-4-5": ["low", "medium", "high", "max"]}}
    full, haiku = ["low", "medium", "high", "xhigh", "max"], ["low", "medium", "high", "max"]
    quick = {"id": "quick", "engine": {"model_id": "claude-code", "submodel": "claude-haiku-4-5"},
             "effective_harness_mode": "inherit"}
    plain = {"id": "claude", "engine": {"model_id": "claude-code"}, "effective_harness_mode": "inherit"}
    kimi = {"id": "k", "engine": {"model_id": "kimi"}, "effective_harness_mode": "isolated"}
    cases = [
        # (무엇을, 엔트리, 노드, 에이전트, 기준 서브모델, 받는 강도)
        ("the agent's engine submodel", claude, {"agent_ref": "quick"}, quick, "claude-haiku-4-5", haiku),
        ("a node model wins", claude, {"agent_ref": "quick", "model": {"id": "claude-code", "submodel": "claude-fable-5-1"}},
         quick, "claude-fable-5-1", full),
        ("a node model without a submodel keeps the engine submodel off", claude,
         {"agent_ref": "quick", "model": {"id": "claude-code"}}, quick, "", full),
        ("no submodel anywhere, inherit", claude, {"agent_ref": "claude"}, plain, "", full),
        ("isolated falls to the running default", KIMI, {"agent_ref": "k"}, kimi, "", []),
        ("the node's own harness mode wins", KIMI, {"agent_ref": "k", "harness_mode": "inherit"}, kimi, "",
         ["low", "high", "max"]),
        ("a raw node with its own model", claude, {"model": {"id": "claude-code", "submodel": "claude-haiku-4-5"}}, None,
         "claude-haiku-4-5", haiku),
    ]
    out = _js(tmp_path, *[call for _, entry, node, agent, _, _ in cases
                          for call in (("nodeSubmodel", [node, agent]), ("nodeEfforts", [entry, node, agent]))])
    for i, (what, *_rest, sub, levels) in enumerate(cases):
        assert (out[2 * i], out[2 * i + 1]) == (sub, levels), what


DEEPSEEK = {"id": "deepseek-api", "interface": "api", "api": {"model": "deepseek-flash"},
            "submodels": ["deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash"],
            "efforts": ["none", "minimal", "low", "medium", "high", "xhigh", "max"],
            "effort_aliases": {"minimal": "low", "medium": "high", "xhigh": "high"}, "effort_vendor_default": "high"}
CLAUDE = {"id": "claude-code", "interface": "cli", "cli_model": "claude-fable-5-1",
          "submodels": ["claude-fable-5-1", "claude-opus-5-5", "claude-haiku-4-5"],
          "submodel_labels": {"claude-opus-5-5": "Opus 5.5"},
          "efforts": ["low", "medium", "high", "xhigh", "max", "ultracode"],
          "submodel_efforts": {"claude-haiku-4-5": ["low", "medium", "high", "max"]},
          "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh", "label": "Dynamic workflow orchestration"},
          "retiring": {}}


def test_deepseek_aliases_show_only_as_the_current_value_and_the_workflow_effort_is_marked(tmp_path):
    out = _js(tmp_path,
              ("pickerEfforts", [DEEPSEEK, "", "isolated", ""]),
              ("pickerEfforts", [DEEPSEEK, "", "isolated", "medium"]),
              ("pickerEffortLabel", [DEEPSEEK, "medium"]),
              ("pickerEffortLabel", [DEEPSEEK, "high"]),
              ("pickerEffortLabel", [CLAUDE, "ultracode"]),
              ("pickerEffortLabel", [CLAUDE, "xhigh"]),
              ("effortTitle", [CLAUDE, "ultracode"]),
              # 옛 서버 — 별칭 칸이 없으면 목록을 그대로 보인다
              ("pickerEfforts", [{**DEEPSEEK, "effort_aliases": None}, "", "isolated", ""]))
    assert out[0] == ["none", "low", "high", "max"]
    assert out[1] == ["none", "low", "medium", "high", "max"]
    assert out[2] == "medium → runs as high" and out[3] == "high"
    assert out[4] == "⚡ ultracode" and out[5] == "xhigh"
    assert out[6] == "Dynamic workflow orchestration"
    assert out[7] == DEEPSEEK["efforts"]


# ── 로스터 에이전트 ─────────────────────────────────────────────────────────────────────────────
CLAUDE_AGENT = {"id": "claude", "name": "Claude Code", "engine": {"model_id": "claude-code"},
                "effective_harness_mode": "inherit"}
DS_AGENT = {"id": "deepseek-v4-flash", "name": "DeepSeek",
            "engine": {"model_id": "deepseek-api", "submodel": "deepseek-flash", "submodels": ["deepseek-flash", "deepseek-v4-pro"]},
            "effective_harness_mode": "isolated"}
HERMES = {"id": "hermes", "interface": "cli", "cli_model": "claude-sonnet-4-6", "submodels": ["claude-sonnet-4-6"], "efforts": []}
HERMES_AGENT = {"id": "hermes", "name": "Hermes", "engine": {"model_id": "hermes"}, "effective_harness_mode": "inherit"}
OPENCODE = {"id": "opencode", "interface": "cli", "cli_model": "agent-default", "submodels": ["agent-default"], "efforts": []}
OPENCODE_AGENT = {"id": "opencode", "name": "opencode", "engine": {"model_id": "opencode"}, "effective_harness_mode": "inherit"}


def test_roster_body_carries_only_picked_and_still_valid_values(tmp_path):
    opus = {"model": {"id": "claude-code", "submodel": "claude-opus-5-5"}}
    out = _js(tmp_path,
              ("rosterFields", [CLAUDE_AGENT, CLAUDE, None]),
              ("rosterFields", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-opus-5-5", "effort": "high"}]),
              # 목록에서 빠진 모델은 안 싣는다 — 강도는 에이전트 자기 설정(상속 → 엔트리 목록)으로 잰다
              ("rosterFields", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-gone", "effort": "xhigh"}]),
              # 고른 모델이 못 받는 강도는 안 싣는다
              ("rosterFields", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-haiku-4-5", "effort": "xhigh"}]),
              # engine.model_id 가 없으면 카탈로그 id 는 에이전트 id 다
              ("rosterFields", [{"id": "claude-code", "engine": {}, "effective_harness_mode": "inherit"}, CLAUDE,
                                {"submodel": "claude-opus-5-5"}]),
              # 카탈로그 행이 없으면(못 읽었거나 모르는 모델) 칩도 요청 칸도 없고, 저장된 선택은 그대로 둔다
              ("rosterFields", [CLAUDE_AGENT, None, {"submodel": "claude-opus-5-5", "effort": "high"}]),
              ("reconcile", [CLAUDE_AGENT, None, {"submodel": "claude-opus-5-5", "effort": "high", "junk": 1}]),
              ("rosterFields", [CLAUDE_AGENT, CLAUDE, {"submodel": 5, "effort": ["high"]}]))
    assert out[0] == {}
    assert out[1] == {**opus, "effort": "high"}
    assert out[2] == {"effort": "xhigh"}
    assert out[3] == {"model": {"id": "claude-code", "submodel": "claude-haiku-4-5"}}
    assert out[4] == opus
    assert out[5] == {}
    assert out[6] == {"submodel": "claude-opus-5-5", "effort": "high"}
    assert out[7] == {}


def test_a_model_change_drops_an_effort_the_new_model_does_not_take(tmp_path):
    out = _js(tmp_path,
              ("rosterPickModel", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-opus-5-5", "effort": "xhigh"}, "claude-haiku-4-5"]),
              ("rosterPickModel", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-opus-5-5", "effort": "high"}, "claude-haiku-4-5"]),
              ("rosterPickModel", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-haiku-4-5", "effort": "max"}, ""]),
              ("rosterPickEffort", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-haiku-4-5", "effort": "max"}, ""]),
              ("rosterPickEffort", [CLAUDE_AGENT, CLAUDE, {"submodel": "claude-haiku-4-5"}, "ultracode"]))
    assert out[0] == {"submodel": "claude-haiku-4-5"}
    assert out[1] == {"submodel": "claude-haiku-4-5", "effort": "high"}
    assert out[2] == {"effort": "max"}
    assert out[3] == {"submodel": "claude-haiku-4-5"}
    assert out[4] == {"submodel": "claude-haiku-4-5"}          # haiku 는 xhigh 가 없어 ultracode 도 없다


def test_roster_chips_hide_when_there_is_nothing_to_choose(tmp_path):
    retired = {**CLAUDE, "retiring": {"claude-fable-5-1": -3, "claude-haiku-4-5": 12}}
    out = _js(tmp_path,
              ("rosterChoices", [HERMES_AGENT, HERMES, {"submodel": "claude-sonnet-4-6", "effort": "high"}]),
              ("rosterChoices", [OPENCODE_AGENT, OPENCODE, None]),
              ("rosterChoices", [CLAUDE_AGENT, CLAUDE, None]),
              ("rosterChoices", [CLAUDE_AGENT, retired, {"submodel": "claude-fable-5-1"}]),
              ("rosterChoices", [{**CLAUDE_AGENT, "platform_agent": "del"}, CLAUDE, None]))
    hermes, opencode, claude, retired_out, platform = out
    # 한 줄짜리 목록(도는 모델 하나)과 "에이전트가 스스로 고른다" 표지는 모델 칩이 없다. 강도를 안 받으면 강도 칩도 없다
    for chips in (hermes, opencode, platform):
        assert (chips["model"]["visible"], chips["effort"]["visible"], chips["fields"]) == (False, False, {})
    # 카탈로그 행에 기본 칸이 없으면(옛 서버) 상속이고 아무것도 안 골랐을 때 도는 모델을 모른다 — 기본 이름을 짐작해 적지 않고
    # CLI 자기 설정이라 말한다(ux02-default-model 전의 `default model` 자리)
    assert claude["model"]["label"] == "CLI's own setting" and claude["model"]["picked"] is False
    assert [o["value"] for o in claude["model"]["options"]] == ["", "claude-fable-5-1", "claude-opus-5-5", "claude-haiku-4-5"]
    assert claude["model"]["options"][0]["label"] == "CLI's own setting"
    assert claude["model"]["options"][2]["label"] == "Opus 5.5"
    assert claude["effort"]["label"] == "effort · CLI's own setting"
    assert [o["label"] for o in claude["effort"]["options"]] == [
        "CLI's own setting", "low", "medium", "high", "xhigh", "max", "⚡ ultracode"]
    # 이미 은퇴한 모델은 목록에서 빠지고, 그것을 고른 선택도 버린다(은퇴 예정은 남는다)
    assert "claude-fable-5-1" not in [o["value"] for o in retired_out["model"]["options"]]
    assert "claude-haiku-4-5" in [o["value"] for o in retired_out["model"]["options"]]
    assert retired_out["fields"] == {} and retired_out["pick"] == {}


CLAUDE_D = {**CLAUDE, "submodels": [*CLAUDE["submodels"], "claude-sonnet-5-5"], "default_submodel": "claude-sonnet-5-5",
            "default_effort": "high", "billing_notes": {"claude-fable-5-1": "usage credits 로 과금될 수 있다"}}


def test_an_unpicked_inherit_agent_names_the_catalog_default(tmp_path):
    """상속 에이전트가 안 고르면 서버의 평탄화가 카탈로그 기본을 싣는다(ux02-default-model) — 칩과 메뉴 첫 줄이 그 이름을 말하고
    `default` 글자가 없다. 요청 본문은 그대로 고른 것만이다(기본은 서버가 채운다). 표지 · 다른 모델을 고른 자리 · 과금 표시도 본다."""
    marked = {**CLAUDE_AGENT, "engine": {**CLAUDE_AGENT["engine"], "model_source": "cli"}}
    plain, opus, own, harness = _js(tmp_path,
                                    ("rosterChoices", [CLAUDE_AGENT, CLAUDE_D, None]),
                                    ("rosterChoices", [CLAUDE_AGENT, CLAUDE_D, {"submodel": "claude-opus-5-5"}]),
                                    ("rosterChoices", [marked, CLAUDE_D, None]),
                                    ("rosterChoices", [{**CLAUDE_AGENT, "harness": {"effort": "max"}}, CLAUDE_D, None]))
    assert (plain["model"]["label"], plain["effort"]["label"]) == ("Claude Sonnet 5.5", "effort · high")
    assert plain["model"]["options"][0]["label"] == "Agent's setting (Claude Sonnet 5.5)"
    assert plain["effort"]["options"][0]["label"] == "Agent's setting (high)"
    shown = [plain["model"]["label"], plain["effort"]["label"], plain["model"]["options"][0]["label"],
             plain["effort"]["options"][0]["label"]]
    assert not any("default" in s.lower() for s in shown), shown
    assert plain["fields"] == {} and plain["running"] == {"submodel": "claude-sonnet-5-5", "modelFrom": "catalog",
                                                         "effort": "high", "effortFrom": "catalog"}
    assert next(o for o in plain["model"]["options"] if o["value"] == "claude-fable-5-1")["note"] == "may bill usage credits"
    # 다른 모델을 고르면 강도 기본은 짝이 아니라 안 실린다 — 첫 줄이 그렇게 말한다
    assert (opus["model"]["label"], opus["effort"]["label"]) == ("Opus 5.5", "effort · CLI's own setting")
    assert opus["effort"]["options"][0]["label"] == "CLI's own setting"
    assert opus["fields"] == {"model": {"id": "claude-code", "submodel": "claude-opus-5-5"}}
    # 에이전트 상세에서 CLI 자기 설정을 고르면 예전(D111)처럼 아무것도 안 싣는다
    assert (own["model"]["label"], own["model"]["options"][0]["label"]) == ("CLI's own setting", "CLI's own setting")
    assert own["effort"]["label"] == "effort · CLI's own setting"
    # 로스터의 강도는 카탈로그 기본보다 먼저다
    assert harness["effort"]["label"] == "effort · max" and harness["effort"]["options"][0]["label"] == "Agent's setting (max)"


def test_an_isolated_agent_shows_its_running_model_and_the_vendor_default(tmp_path):
    chips, medium = _js(tmp_path,
                        ("rosterChoices", [DS_AGENT, DEEPSEEK, None]),
                        ("rosterChoices", [DS_AGENT, DEEPSEEK, {"effort": "medium"}]))
    # 로스터가 적은 submodel 목록 안에서만 고른다
    assert [o["value"] for o in chips["model"]["options"]] == ["", "deepseek-flash", "deepseek-v4-pro"]
    assert chips["model"]["label"] == "deepseek-flash" and chips["model"]["picked"] is False
    assert [o["value"] for o in chips["effort"]["options"]] == ["", "none", "low", "high", "max"]
    assert chips["effort"]["options"][0]["label"] == "Model's own setting (high)"      # API 엔트리 — 아무것도 안 보내면 벤더 기본
    assert [o["value"] for o in medium["effort"]["options"]] == ["", "none", "low", "medium", "high", "max"]
    assert medium["effort"]["options"][3]["label"] == "medium → runs as high"
    assert medium["fields"] == {"effort": "medium"}


# ── 설계 어시스턴트 Del ─────────────────────────────────────────────────────────────────────────
def _row(agent_id, name, model_id, submodel, *, available=True, efforts=("low", "medium", "high"), tools=False, **extra):
    return {"agent_id": agent_id, "agent_name": name, "model": {"id": model_id, "submodel": submodel},
            "runtime": "cli", "available": available, "availability_reason": None if available else "Not logged in",
            "supports_mcp": tools, "efforts": list(efforts), "default_effort": "low" if "low" in efforts else None,
            "effort_aliases": {}, "long_running": False, "score": 0.5, **extra}


CANDIDATES = [
    _row("claude", "Claude Code", "claude-code", "claude-opus-5-5", efforts=("low", "medium", "high", "xhigh", "max"), tools=True),
    _row("claude", "Claude Code", "claude-code", "claude-haiku-4-5", efforts=("low", "medium", "high", "max"), tools=True),
    _row("deepseek-v4-flash", "DeepSeek", "deepseek-api", "deepseek-flash", efforts=DEEPSEEK["efforts"], tools=True,
         effort_aliases=DEEPSEEK["effort_aliases"]),
    # 로스터가 적은 submodel 목록 밖 — 목록에서 빠진다
    _row("deepseek-v4-flash", "DeepSeek", "deepseek-api", "deepseek-v4-flash", efforts=DEEPSEEK["efforts"]),
    _row("codex", "Codex", "codex", "gpt-5.6-terra", available=False),
    # 작업형(조사 API) — 대화 한 턴에 쓰지 않는다
    {**_row("researcher", "Researcher", "gemini-deep-research", "deep-research-preview", efforts=()), "long_running": True},
]
ROSTER = [CLAUDE_AGENT, {"id": "codex", "name": "Codex", "engine": {"model_id": "codex"}}, DS_AGENT,
          {"id": "researcher", "name": "Researcher", "engine": {"model_id": "gemini-deep-research"}}]
DS_PIN = {"agent_id": "deepseek-v4-flash", "model_id": "deepseek-api", "submodel": "deepseek-flash", "effort": None}
HAIKU = {"agent_id": "claude", "model": {"id": "claude-code", "submodel": "claude-haiku-4-5"}}
OPUS = {"agent_id": "claude", "model": {"id": "claude-code", "submodel": "claude-opus-5-5"}}
# 목록에 없거나 고를 수 없는 행 — 끊긴 행 · 작업형 행 · 로스터가 적은 submodel 목록 밖의 행
CODEX = {"agent_id": "codex", "model": {"id": "codex", "submodel": "gpt-5.6-terra"}}
RESEARCHER = {"agent_id": "researcher", "model": {"id": "gemini-deep-research", "submodel": "deep-research-preview"}}
DS_OFF_LIST = {"agent_id": "deepseek-v4-flash", "model": {"id": "deepseek-api", "submodel": "deepseek-v4-flash"}}


def _groups(options):
    """메뉴 선택지 → [(무리 이름, [(값, 고를 수 없음)…])…] — 머리 없는 앞 칸은 무리 None."""
    out = [(None, [])]
    for o in options:
        if "group" in o:
            out.append((o["group"], []))
        else:
            out[-1][1].append((o["value"], bool(o.get("disabled"))))
    return out


def test_del_choices_are_grouped_by_agent_with_the_pinned_agent_first(tmp_path):
    auto, pinned = _js(tmp_path,
                       ("delChoices", [CANDIDATES, None, None, None, ROSTER]),
                       ("delChoices", [CANDIDATES, DS_PIN, None, None, ROSTER]))
    assert _groups(auto["model"]["options"]) == [
        (None, [("", False)]),
        ("Claude Code", [("claude|claude-code|claude-opus-5-5", False), ("claude|claude-code|claude-haiku-4-5", False)]),
        ("Codex", [("codex|codex|gpt-5.6-terra", True)]),            # 끊긴 행 — 보이지만 고를 수 없다
        ("DeepSeek", [("deepseek-v4-flash|deepseek-api|deepseek-flash", False)]),
    ]
    codex = next(o for o in auto["model"]["options"] if o.get("value") == "codex|codex|gpt-5.6-terra")
    assert codex["title"] == "Not logged in"
    assert [name for name, _ in _groups(pinned["model"]["options"])][1:] == ["DeepSeek", "Claude Code", "Codex"]
    # 첫 줄의 이름은 버튼의 말과 같다 - 고르지 않으면 Auto, 고정돼 있으면 Fixed · 모델(툴팁의 Fixed for Del 과 같은 낱말, 플랫폼 N7)
    assert auto["model"]["options"][0]["label"] == "Auto"
    assert pinned["model"]["options"][0]["label"] == "Fixed · deepseek-flash"
    assert [o.get("note") for o in auto["model"]["options"] if o.get("value") == "claude|claude-code|claude-opus-5-5"] == ["tools"]
    assert (auto["model"]["label"], pinned["model"]["label"]) == ("Auto", "Fixed · deepseek-flash")


NO_PLAN_WHY = "Plan mode is only asked in the prompt; it runs its own profile in the work folder"
NO_POOL = "No connected model enforces plan mode — pick one"


def test_del_rows_that_only_ask_for_plan_are_marked(tmp_path):
    """`enforces_plan` 이 **거짓인** 행(외부 에이전트 — 설계 턴의 plan 을 프롬프트로만 부탁하고 자기 프로필로 작업 폴더에서 돈다)은
    고를 수 있되 메뉴에 'no plan' 표지와 까닭을 단다. 칸이 없는 행(옛 서버)은 표지가 없다 — 없는 칸을 거짓으로 읽으면 전부 달린다.
    그런 행을 고르거나 고정했거나 이 대화의 실행체면 칩의 툴팁이 같은 까닭을 싣는다. 서버의 점수 배정은 그런 행을 고르지 않으므로
    고를 수 있는 행이 그것뿐이면 Auto 는 첫 턴에 거절된다 — 칩이 그렇다고 말한다."""
    hermes = _row("hermes", "Hermes", "hermes", "claude-sonnet-4-6", efforts=(), enforces_plan=False)
    outside = _row("outside", "Outside", "outside-cli", "x-1", efforts=(), tools=True, enforces_plan=False)
    hermes_off = {**hermes, "model": {"id": "hermes", "submodel": "claude-opus-4-6"}, "available": False,
                  "availability_reason": "Not logged in"}
    rows = [*[{**r, "enforces_plan": True} for r in CANDIDATES], hermes, outside, hermes_off]
    ref = {"agent_id": "hermes", "model": {"id": "hermes", "submodel": "claude-sonnet-4-6"}}
    pin = {"agent_id": "hermes", "model_id": "hermes", "submodel": "claude-sonnet-4-6", "effort": None}
    auto, picked, pinned, kept, only_loose, old_server = _js(
        tmp_path,
        ("delChoices", [rows, None, None, None, ROSTER]),
        ("delChoices", [rows, None, None, {"row": ref}, ROSTER]),
        ("delChoices", [rows, pin, None, None, ROSTER]),
        ("delChoices", [rows, None, {**ref, "effort": None}, None, ROSTER]),
        ("delChoices", [[hermes, outside], None, None, None, ROSTER]),
        ("delChoices", [CANDIDATES, None, None, None, ROSTER]))
    marks = {o["value"]: (o.get("note") or "", o.get("title")) for o in auto["model"]["options"] if o.get("value")}
    assert marks["hermes|hermes|claude-sonnet-4-6"] == ("no plan", NO_PLAN_WHY)
    assert marks["outside|outside-cli|x-1"] == ("tools · no plan", NO_PLAN_WHY)
    assert marks["hermes|hermes|claude-opus-4-6"] == ("no plan", f"Not logged in · {NO_PLAN_WHY}")
    assert marks["claude|claude-code|claude-opus-5-5"] == ("tools", None)
    assert marks["codex|codex|gpt-5.6-terra"] == ("", "Not logged in")
    assert not any("no plan" in (o.get("note") or "") for o in old_server["model"]["options"])
    # 칩의 툴팁 — 고른 행 · 고정한 행 · 이 대화의 실행체
    assert picked["model"]["title"] == f"Del runs on Hermes · claude-sonnet-4-6 in this chat · {NO_PLAN_WHY}"
    assert picked["fields"] == ref                                   # 사람이 고른 것이라 그대로 싣는다(서버도 받는다)
    assert pinned["model"]["title"] == f"Del's fixed model (Agent Hub › Providers) · {NO_PLAN_WHY}"
    assert (kept["model"]["label"], kept["model"]["title"]) == (
        "Auto → claude-sonnet-4-6", f"Kept from this chat · New chat re-scores · {NO_PLAN_WHY}")
    # Auto — 연결된 행이 전부 plan 을 부탁만 하면 점수 배정이 고를 것이 없다. 섞여 있거나 옛 서버면 평소대로다
    assert (only_loose["model"]["label"], only_loose["model"]["warn"], only_loose["model"]["title"]) == ("Auto", NO_POOL, NO_POOL)
    assert only_loose["model"]["options"][0]["title"] == NO_POOL
    for chips in (auto, old_server):
        assert chips["model"]["warn"] == ""
        assert chips["model"]["title"] == "Del scores the connected models on the first turn"


NO_FREE_POOL = "Auto skips pay-per-use models — pick one"


def test_del_auto_says_when_every_model_it_could_pick_bills_per_use(tmp_path):
    """서버의 점수 배정은 돈을 쓰는 행(`metered`)을 고르지 않는다(D567) — 고를 수 있는 행이 종량뿐이면 Auto 의 첫 턴이 거절되므로 칩이
    그 까닭을 말한다. 사람은 그 행을 고르거나 고정할 수 있다. Auto 가 고른 앞 실행체(`dynamic_workflow: off`)가 지금 종량이면 서버가
    다시 고르므로 칩도 Auto 다 — 사람이 고른 앞 실행체는 그대로다. 칸이 없는 옛 서버의 행은 종량으로 읽지 않는다."""
    paid = [{**r, "metered": r["model"]["id"] == "deepseek-api"} for r in CANDIDATES]
    only_paid = [r for r in paid if r["metered"]]
    ds = {"agent_id": "deepseek-v4-flash", "model": {"id": "deepseek-api", "submodel": "deepseek-flash"}}
    mixed, stuck, picked, pinned, auto_kept, person_kept, old_server = _js(
        tmp_path,
        ("delChoices", [paid, None, None, None, ROSTER]),
        ("delChoices", [only_paid, None, None, None, ROSTER]),
        ("delChoices", [only_paid, None, None, {"row": ds}, ROSTER]),
        ("delChoices", [paid, DS_PIN, None, None, ROSTER]),
        ("delChoices", [paid, None, {**ds, "effort": None, "dynamic_workflow": "off"}, None, ROSTER]),
        ("delChoices", [paid, None, {**ds, "effort": None}, None, ROSTER]),
        ("delChoices", [[{k: v for k, v in r.items() if k != "metered"} for r in only_paid], None, None, None, ROSTER]))
    assert (mixed["model"]["label"], mixed["model"]["warn"]) == ("Auto", "")
    assert (stuck["model"]["label"], stuck["model"]["warn"], stuck["model"]["title"]) == ("Auto", NO_FREE_POOL, NO_FREE_POOL)
    assert stuck["model"]["options"][0]["title"] == NO_FREE_POOL
    assert picked["model"]["warn"] == "" and picked["fields"] == ds
    assert (pinned["model"]["label"], pinned["model"]["warn"]) == ("Fixed · deepseek-flash", "")
    assert (auto_kept["model"]["label"], auto_kept["model"]["warn"]) == ("Auto", "")
    assert person_kept["model"]["label"] == "Auto → deepseek-flash"
    assert old_server["model"]["warn"] == ""


def test_del_default_body_has_no_executor_model_or_effort(tmp_path):
    out = _js(tmp_path,
              ("delFields", [CANDIDATES, None, None, None, ROSTER]),
              ("delFields", [CANDIDATES, DS_PIN, None, None, ROSTER]),
              ("delFields", [CANDIDATES, None, {**OPUS, "effort": "high"}, None, ROSTER]),
              ("delFields", [CANDIDATES, None, None, {"row": HAIKU, "effort": "max"}, ROSTER]),
              ("delFields", [CANDIDATES, None, None, {"row": HAIKU, "effort": "xhigh"}, ROSTER]),
              # 고른 행이 그 뒤 끊겼거나 작업형·로스터 목록 밖이 됐어도 그대로 싣는다 — 사람이 Default 로 지울 때까지 명시다.
              # 끊긴 것은 서버가 까닭을 붙여 거절한다(조용히 고정값·앞 실행체·점수로 넘어가지 않는다)
              *[("delFields", [CANDIDATES, None, None, {"row": row}, ROSTER]) for row in (CODEX, RESEARCHER, DS_OFF_LIST)])
    assert out[0] == {} and out[1] == {} and out[2] == {}
    assert out[3] == {**HAIKU, "effort": "max"}
    assert out[4] == HAIKU
    assert out[5:] == [CODEX, RESEARCHER, DS_OFF_LIST]


def test_a_picked_del_row_that_goes_offline_stays_picked_and_is_still_sent(tmp_path):
    """고른 실행체가 끊기거나 후보에서 사라져도 선택은 남아 요청에 실린다 — 서버의 명시 분기가 까닭을 붙여 거절한다. 칩은
    끊겼다고 말하고(자세한 까닭은 툴팁), 강도는 고정한 행이 아니라 고른 행의 목록으로 잰다. 행이 돌아오면 끊기기 전과 같다."""
    off = lambda rows, key, why: [{**r, "available": False, "availability_reason": why} if r["model"] == key["model"] else r
                                  for r in rows]
    opus_off = off(CANDIDATES, OPUS, "Sign in required")
    gone = [r for r in CANDIDATES if r["model"] != OPUS["model"]]
    # 후보가 고정한 행과 고른 행 둘뿐 — 고른 행이 끊기면 고를 수 있는 행은 고정한 것 하나다(그래도 칩이 숨으면 안 된다)
    two = [_row("deepseek-v4-flash", "DeepSeek", "deepseek-api", "deepseek-flash", efforts=DEEPSEEK["efforts"]),
           _row("claude", "Claude Code", "claude-code", "claude-opus-5-5", efforts=("low", "high", "xhigh"))]
    pick = {"row": OPUS, "effort": "xhigh"}
    out = _js(tmp_path,
              ("delChoices", [CANDIDATES, DS_PIN, None, pick, ROSTER]),
              ("delChoices", [opus_off, DS_PIN, None, pick, ROSTER]),
              ("delChoices", [gone, DS_PIN, None, pick, ROSTER]),
              ("delChoices", [off(two, OPUS, "Quota exhausted"), DS_PIN, None, pick, ROSTER]),
              # 고정한 DeepSeek 은 none 을 받지만 고른 claude 는 못 받는다
              ("delFields", [opus_off, DS_PIN, None, {"row": OPUS, "effort": "none"}, ROSTER]),
              ("delPickEffort", [opus_off, DS_PIN, None, {"row": OPUS}, "high", ROSTER]),
              ("delPickModel", [opus_off, DS_PIN, None, {"row": OPUS, "effort": "high"}, "", ROSTER]),
              # 끊긴 행을 새로 고르지는 않는다 — 지금 선택 그대로
              ("delPickModel", [opus_off, DS_PIN, None, {"row": HAIKU}, "claude|claude-code|claude-opus-5-5", ROSTER]),
              ("delPickModel", [CANDIDATES, None, None, None, "codex|codex|gpt-5.6-terra", ROSTER]))
    online, offline, vanished, two_rows, no_none, effort_kept, cleared, not_new, not_codex = out
    assert online["fields"] == {**OPUS, "effort": "xhigh"} and online["model"]["label"] == "claude-opus-5-5"
    assert online["model"]["warn"] == ""
    assert offline["fields"] == online["fields"] and offline["pick"] == pick
    # 끊겼다는 것은 칩 글 밖에서 말한다(warn — 칩이 경고 점을 그리고, 읽는 이름과 툴팁이 까닭을 싣는다)
    assert (offline["model"]["label"], offline["model"]["warn"], offline["model"]["title"]) == (
        "claude-opus-5-5", "Sign in required", "Sign in required")
    assert offline["model"]["ariaLabel"] == "Del model: claude-opus-5-5 · unavailable"
    assert offline["model"]["picked"] is True and offline["model"]["value"] == "claude|claude-code|claude-opus-5-5"
    assert offline["effort"]["label"] == "effort · xhigh"
    assert [o["value"] for o in offline["effort"]["options"]] == ["", "low", "medium", "high", "xhigh", "max"]
    # 후보에서 사라진 행 — 고른 때의 열쇠만 남아 그대로 싣는다. 그 행의 강도 목록을 몰라 강도 칩은 없다
    assert vanished["fields"] == OPUS and vanished["pick"] == {"row": OPUS, "effort": None}
    assert (vanished["model"]["label"], vanished["model"]["warn"], vanished["model"]["title"]) == (
        "claude-opus-5-5", "No longer listed", "No longer listed")
    assert vanished["effort"]["visible"] is False
    assert two_rows["model"]["visible"] is True and two_rows["fields"] == {**OPUS, "effort": "xhigh"}
    assert two_rows["model"]["title"] == "Quota exhausted"
    assert no_none == OPUS
    assert effort_kept == {"row": OPUS, "effort": "high"}
    assert cleared == {"row": None, "effort": "high"}           # Default 로 지우면 고정한 행이 받는 강도만 남는다
    assert not_new == {"row": HAIKU, "effort": None} and not_codex is None
    back = _js(tmp_path, ("delChoices", [CANDIDATES, DS_PIN, None, offline["pick"], ROSTER]))[0]
    assert back == online


def test_an_unavailable_pick_or_pin_is_flagged_apart_from_the_label(tmp_path):
    """끊겼다는 표지는 칩 글 뒤에 붙이지 않는다 — 칩은 폭에서 글을 자르므로 긴 이름(kimi-code/kimi-for-coding-highspeed)이면
    뒤에 붙인 ' · unavailable' 이 늘 잘려 평소 칩처럼 보였다. 이름 길이와 무관하게 `warn`(까닭)이 따로 온다. 고정한 행이
    끊겼거나(키가 없다) 후보에서 사라져도 같은 표지이고, 고치는 자리(설정)를 툴팁이 말한다 — 그 턴은 서버가 거절한다."""
    long_name = "kimi-code/kimi-for-coding-highspeed"
    kimi_off = {**_row("kimi", "Kimi", "kimi", long_name, efforts=()), "available": False,
                "availability_reason": "Not logged in"}
    ds_off = [{**r, "available": False, "availability_reason": "DEEPSEEK_API_KEY is not set"}
              if r["model"]["id"] == "deepseek-api" else r for r in CANDIDATES]
    ds_gone = [r for r in CANDIDATES if r["model"]["id"] != "deepseek-api"]
    pick = {"row": {"agent_id": "kimi", "model": {"id": "kimi", "submodel": long_name}}}
    offline, pin_off, pin_gone, pin_on = _js(tmp_path,
                                             ("delChoices", [[*CANDIDATES, kimi_off], None, None, pick, ROSTER]),
                                             ("delChoices", [ds_off, DS_PIN, None, None, ROSTER]),
                                             ("delChoices", [ds_gone, DS_PIN, None, None, ROSTER]),
                                             ("delChoices", [CANDIDATES, DS_PIN, None, None, ROSTER]))
    model = offline["model"]
    assert (model["label"], model["warn"], model["title"]) == (long_name, "Not logged in", "Not logged in")
    assert model["ariaLabel"] == f"Del model: {long_name} · unavailable"
    assert offline["fields"] == pick["row"]
    model = pin_off["model"]
    assert (model["label"], model["warn"]) == ("Fixed · deepseek-flash", "DEEPSEEK_API_KEY is not set")
    assert model["title"] == "DEEPSEEK_API_KEY is not set · Del's model is fixed (Agent Hub › Providers)"
    assert model["ariaLabel"] == "Del model: Fixed · deepseek-flash · unavailable"
    assert pin_off["effort"]["visible"] is False and pin_off["fields"] == {}
    assert (pin_gone["model"]["warn"], pin_gone["model"]["title"]) == (
        "No longer listed", "No longer listed · Del's model is fixed (Agent Hub › Providers)")
    assert (pin_on["model"]["warn"], pin_on["model"]["ariaLabel"]) == ("", "Del model: Fixed · deepseek-flash")
    assert pin_on["model"]["title"] == "Del's fixed model (Agent Hub › Providers)"


def test_del_effort_follows_the_executor_the_server_will_use(tmp_path):
    session = {**OPUS, "effort": "high"}
    out = _js(tmp_path,
              ("delChoices", [CANDIDATES, None, None, None, ROSTER]),                        # 점수로 고르기 전
              ("delChoices", [CANDIDATES, None, session, None, ROSTER]),                     # 이 대화의 앞 실행체
              ("delChoices", [CANDIDATES, DS_PIN, session, None, ROSTER]),                   # 고정이 앞 실행체를 이긴다
              ("delChoices", [CANDIDATES, {**DS_PIN, "effort": "max"}, None, None, ROSTER]),
              ("delChoices", [CANDIDATES, {**DS_PIN, "effort": "medium"}, None, None, ROSTER]),
              ("delChoices", [CANDIDATES, None, session, {"row": HAIKU}, ROSTER]),           # 명시는 앞 강도를 안 잇는다
              ("delChoices", [CANDIDATES, None, {**CODEX, "effort": "low"}, None, ROSTER]))   # 앞 실행체가 끊겼다
    auto, kept, pinned, pin_max, pin_alias, explicit, gone = out
    assert auto["effort"]["visible"] is False and auto["model"]["label"] == "Auto"
    assert kept["model"]["label"] == "Auto → claude-opus-5-5"
    assert kept["effort"]["options"][0]["label"] == "Default (high)" and kept["effort"]["label"] == "effort · high"
    assert kept["fields"] == {}
    assert pinned["model"]["label"] == "Fixed · deepseek-flash"
    assert pinned["effort"]["options"][0]["label"] == "Default (low)"
    assert [o["value"] for o in pinned["effort"]["options"]] == ["", "none", "low", "high", "max"]
    assert pin_max["effort"]["options"][0]["label"] == "Default (max)"
    assert pin_alias["effort"]["options"][0]["label"] == "Default (medium → runs as high)"
    assert explicit["effort"]["options"][0]["label"] == "Default (low)" and explicit["model"]["label"] == "claude-haiku-4-5"
    assert gone["model"]["label"] == "Auto" and gone["effort"]["visible"] is False


DS_REF = {"agent_id": "deepseek-v4-flash", "model": {"id": "deepseek-api", "submodel": "deepseek-flash"}}


def test_an_alias_effort_shows_the_level_it_runs_at(tmp_path):
    """DeepSeek 의 별칭(minimal·medium·xhigh)은 벤더가 다른 단계로 접는다 — 칩은 실제로 도는 단계를 보이고 고른 이름은 툴팁이
    말한다(메뉴의 줄은 따로 'xhigh → runs as high'). Opus 에서 고른 xhigh 를 DeepSeek 으로 옮긴 경우, 고정한 medium, 로스터
    에이전트에 남은 별칭이 다 같다. 요청에는 고른 이름 그대로 실린다(서버가 받는 이름이다)."""
    ds_key = "deepseek-v4-flash|deepseek-api|deepseek-flash"
    carried = _js(tmp_path, ("delPickModel", [CANDIDATES, None, None, {"row": OPUS, "effort": "xhigh"}, ds_key, ROSTER]))[0]
    assert carried == {"row": DS_REF, "effort": "xhigh"}
    moved, pin_medium, roster_medium, *shown = _js(
        tmp_path,
        ("delChoices", [CANDIDATES, None, None, carried, ROSTER]),
        ("delChoices", [CANDIDATES, {**DS_PIN, "effort": "medium"}, None, None, ROSTER]),
        ("rosterChoices", [DS_AGENT, DEEPSEEK, {"effort": "medium"}]),
        ("effortShown", [DEEPSEEK, "xhigh"]), ("effortShown", [DEEPSEEK, "max"]),
        ("effortShown", [None, "low"]), ("effortShown", [DEEPSEEK, None]))
    effort = moved["effort"]
    assert (effort["label"], effort["ariaLabel"]) == ("effort · high", "Del effort: high")
    assert effort["title"] == "Reasoning effort xhigh in this chat · runs as high"
    assert effort["value"] == "xhigh" and moved["fields"] == {**DS_REF, "effort": "xhigh"}
    effort = pin_medium["effort"]
    assert (effort["label"], effort["title"]) == ("effort · high", "Reasoning effort medium — Del's fixed effort · runs as high")
    assert effort["options"][0]["label"] == "Default (medium → runs as high)"
    effort = roster_medium["effort"]
    assert (effort["label"], effort["ariaLabel"]) == ("effort · high", "Effort: high")
    assert effort["title"] == "Reasoning effort medium — remembered for DeepSeek · runs as high"
    assert roster_medium["fields"] == {"effort": "medium"}
    assert shown == [{"text": "high", "alias": "xhigh"}, {"text": "max", "alias": ""}, {"text": "low", "alias": ""},
                     {"text": "", "alias": ""}]


def test_del_picks_drop_what_the_new_executor_cannot_take(tmp_path):
    session = {**OPUS, "effort": "high"}
    out = _js(tmp_path,
              ("delPickModel", [CANDIDATES, None, None, {"row": OPUS, "effort": "xhigh"}, "claude|claude-code|claude-haiku-4-5", ROSTER]),
              ("delPickModel", [CANDIDATES, None, None, {"row": OPUS, "effort": "high"}, "claude|claude-code|claude-haiku-4-5", ROSTER]),
              # Default 로 돌아가도 앞 실행체가 있으면 그 실행체로 강도를 잰다
              ("delPickModel", [CANDIDATES, None, session, {"row": HAIKU, "effort": "max"}, "", ROSTER]),
              # 점수로 고르기 전이면 강도만 남길 수 없다 — 서버가 고를 실행체가 그 강도를 못 받을 수 있다
              ("delPickModel", [CANDIDATES, None, None, {"row": HAIKU, "effort": "max"}, "", ROSTER]),
              ("delPickEffort", [CANDIDATES, None, session, None, "max", ROSTER]),
              ("delFields", [CANDIDATES, None, session, {"row": None, "effort": "max"}, ROSTER]),
              ("delPickEffort", [CANDIDATES, None, None, None, "max", ROSTER]))
    assert out[0] == {"row": HAIKU, "effort": None}
    assert out[1] == {"row": HAIKU, "effort": "high"}
    assert out[2] == {"row": None, "effort": "max"}
    assert out[3] is None
    assert out[4] == {"row": None, "effort": "max"}
    assert out[5] == {"effort": "max"}
    assert out[6] is None


def test_the_web_chat_offers_del_no_model_or_effort_chip(tmp_path):
    """웹 Chat 의 Del 칩은 `NO_CHOICES` 다(D577) - 모델 · 강도 칩이 모두 숨고 칩이 싣는 칸도 없다. 실행체는 칩이 아니라 `delLockFields` 가 싣는다(아래).
    고정값 → 앞 실행체 → 점수 순서로 고르는 판정(`delChoices` 묶음)은 서버의 고르기와의 대조(`test_effort_parity`)가 쓰므로 그대로 남는다."""
    choices, still = _js(tmp_path, ("NO_CHOICES", []), ("delChoices", [CANDIDATES, None, {**OPUS, "effort": "high"}, None, ROSTER]))
    assert choices["model"]["visible"] is False and choices["effort"]["visible"] is False
    assert choices["fields"] == {} and choices["pick"] is None
    assert still["model"]["label"] == "Auto → claude-opus-5-5" and still["effort"]["visible"] is True


def _web_del():
    """Chat 이 보는 Del — `GET /api/platform-agents` 의 매니페스트에 `platform_agent` 를 붙인 꼴(Chat.jsx 의 roster)."""
    from backend import platform_agents

    (manifest,) = platform_agents.list_platform_agents()
    return {**manifest, "platform_agent": manifest["id"]}


@needs("backend.platform_agents")
def test_every_web_del_turn_carries_the_manifests_first_model_and_nothing_else(tmp_path):
    """웹 Chat 의 Del 턴은 매니페스트의 첫 선호 모델을 늘 싣는다(owner 결정 2026-11-06 — Del 은 모델을 바꾸지 않는다). 실행체 id · 강도는 싣지 않는다.
    로스터 에이전트 · 선호 목록이 없거나 틀린 꼴인 매니페스트는 빈 칸이다."""
    del_agent = _web_del()
    first = del_agent["routing"]["preferred_models"][0]
    assert del_agent["chat_lock"] == {"agent_id": None, "model_id": first["id"], "submodel": first["submodel"], "effort": None}   # 개발 예외가 꺼진 기계(D608)
    del_agent = {k: v for k, v in del_agent.items() if k != "chat_lock"}   # 아래는 실효 잠금을 싣지 않는 옛 서버의 목록 - 매니페스트로 읽는다
    out = _js(tmp_path,
              ("delLockFields", [del_agent]),
              ("delLockFields", [{**del_agent, "routing": {"preferred_models": [{"id": " codex ", "submodel": ""}]}}]),
              ("delLockFields", [{**del_agent, "routing": {"preferred_models": []}}]),
              ("delLockFields", [{**del_agent, "routing": {"preferred_models": "codex"}}]),
              ("delLockFields", [{**del_agent, "routing": None}]),
              ("delLockFields", [{"id": "claude", "engine": {"model_id": "claude-code"}, "routing": del_agent["routing"]}]),
              ("delLockFields", [None]))
    assert out[0] == {"model": {"id": first["id"], "submodel": first["submodel"]}}
    # 지금 매니페스트의 값 — 추적 고정값과 같은 OpenRouter 의 Luna 다(D581 여덟째). 바뀌면 두 결정(Del 은 모델을 바꾸지 않는다 · D581)을 다시 본다
    assert out[0] == {"model": {"id": "openrouter-api", "submodel": "openai/gpt-6-luna"}}
    assert out[1] == {"model": {"id": "codex"}}
    assert out[2:] == [{}] * 5


@needs("backend.platform_agents")
def test_the_screen_carries_the_servers_effective_lock_first(tmp_path):
    """목록에 실린 실효 잠금(`chat_lock`, D608)이 매니페스트보다 먼저다 - 개발 예외가 켜진 기계에서 고른 같은 끝점의 변형을 싣는다.
    꼴이 틀린 잠금은 없는 것으로 읽어 매니페스트로 돌아간다."""
    del_agent = _web_del()
    picked = {**del_agent, "chat_lock": {"agent_id": None, "model_id": "openrouter-api", "submodel": "anthropic/claude-x", "effort": None}}
    out = _js(tmp_path,
              ("delLockFields", [picked]),
              ("delLockFields", [{**del_agent, "chat_lock": {"model_id": " codex ", "submodel": " "}}]),
              ("delLockFields", [{**del_agent, "chat_lock": {"model_id": ""}}]),
              ("delLockFields", [{**del_agent, "chat_lock": "openrouter-api"}]),
              ("delLockFields", [{"id": "claude", "chat_lock": picked["chat_lock"]}]))
    first = del_agent["routing"]["preferred_models"][0]
    assert out[0] == {"model": {"id": "openrouter-api", "submodel": "anthropic/claude-x"}}
    assert out[1] == {"model": {"id": "codex"}}
    assert out[2] == out[3] == {"model": {"id": first["id"], "submodel": first["submodel"]}}
    assert out[4] == {}


@needs("backend.platform_agents")
def test_the_server_reads_the_same_lock_as_the_screen(tmp_path):
    """서버의 `platform_agents.chat_lock` 은 화면의 `delLockFields` 와 같은 행을 읽는다 — Agent Hub 의 Del 상태 · 상세와 사용량의 월간 한도 창이
    웹 Chat 이 실제로 싣는 모델을 잰다는 근거다(D581 여덟째)."""
    from backend import platform_agents as pa

    (lock,) = _js(tmp_path, ("delLockFields", [_web_del()]))
    server = pa.chat_lock()
    assert {"id": server["model_id"], **({"submodel": server["submodel"]} if server["submodel"] else {})} == lock["model"]
    assert (server["agent_id"], server["effort"]) == (None, None)


def _connected(ctx, offline=None):
    """후보 행의 연결 여부를 손으로 정한 컨텍스트 사본 — 이 기계의 설치 · 로그인 상태와 무관하게. `offline` 은 (끊긴 모델 id, 그 까닭)."""
    rows = []
    for row in ctx["candidates"]:
        down = bool(offline) and row["model"]["id"] == offline[0]
        rows.append({**row, "available": not down, "availability_reason": offline[1] if down else "CLI available"})
    return {**ctx, "candidates": rows}


@needs("backend.platform_agents")
def test_the_server_runs_a_locked_web_del_turn_on_that_model_whatever_the_pin_or_the_last_turn(tmp_path):
    """화면이 짓는 칸을 서버의 실행체 고르기(`platform_agents.resolve_chat`)에 그대로 넘긴다 — 고정값과 이 대화의 앞 실행체가 다른 모델이어도 명시로 돌고,
    강도는 그 행의 기본이다(Del 매니페스트의 `default_effort`). 그 모델이 끊기면 다른 모델로 넘어가지 않고 까닭을 붙여 거절한다. 그 거절은 고른 것의
    표(`refusalCause`)로는 까닭이 없고(칩을 말하지 않는다), 웹 Chat 의 고정 턴 판정(`lockedRefusalCause`)이 Agents 를 말한다."""
    from backend import platform_agents as pa

    (lock,) = _js(tmp_path, ("delLockFields", [_web_del()]))
    claude_pin = {"agent_id": "claude", "model_id": "claude-code", "submodel": "claude-opus-5-5", "effort": "high"}
    earlier = {"executor": {"agent_id": "claude", "model": {"id": "claude-code", "submodel": "claude-opus-5-5"}, "effort": "high"}}
    ctx = pa.build_context("del", benchmarks=[], domain_benchmarks={}, servers=[], usage_snapshot={})
    for build in (False, True):
        answer = pa.resolve_chat("del", model=lock["model"], context=_connected(ctx), pin=claude_pin, design_state=earlier, build=build)
        assert answer["agent_id"] == "openrouter" and answer["model"] == lock["model"]
        assert (answer["routing"]["mode"], answer["routing"]["effort_source"], answer["effort"]) == ("explicit", "default", "low")
    # 같은 고정값 · 앞 실행체가 있어도 모델을 싣지 않은 턴(옛 화면)은 고정값으로 간다 — 위의 결과가 명시 덕분이라는 대조
    unlocked = pa.resolve_chat("del", context=_connected(ctx), pin=claude_pin, design_state=earlier)
    assert (unlocked["agent_id"], unlocked["routing"]["mode"]) == ("claude", "pinned")

    with pytest.raises(ValueError) as refused:
        pa.resolve_chat("del", model=lock["model"], context=_connected(ctx, ("openrouter-api", "API key not configured")), pin=claude_pin,
                        design_state=earlier)
    detail = str(refused.value)
    assert detail == f"{pa._NO_EXECUTOR} (openai/gpt-6-luna: API key not configured)"      # 실행체 id 를 안 실었으니 꼬리는 변형 이름뿐이다(`_label`)
    assert _js(tmp_path, ("refusalCause", [True, {}, 400, detail]), ("refusalHint", [True, {}, 400, detail]),
               ("lockedRefusalCause", [lock, 400, detail]), ("lockedRefusalCause", [lock, 409, detail]),
               ("lockedRefusalCause", [lock, 400, "Workspace must be a git repo"]), ("lockedRefusalCause", [{}, 400, detail])) == [
        "", "", "agents", "", "", ""]


def test_del_chips_hide_without_a_useful_choice_and_tolerate_an_old_server(tmp_path):
    only = [_row("claude", "Claude Code", "claude-code", "claude-opus-5-5")]
    pin = {"agent_id": "claude", "model_id": "claude-code", "submodel": "claude-opus-5-5", "effort": None}
    old = [{k: v for k, v in row.items() if k not in ("default_effort", "long_running", "effort_aliases")}
           for row in CANDIDATES]
    out = _js(tmp_path,
              ("delChoices", [[], None, None, None, ROSTER]),
              ("delChoices", [None, None, None, None, ROSTER]),
              # 고를 수 있는 행이 고정한 그 행뿐이면 모델 칩은 없다(이미 고른 것이 있으면 남는다 — 위의 끊긴 행 테스트)
              ("delChoices", [only, pin, None, None, ROSTER]),
              ("delChoices", [old, None, {**OPUS, "effort": None}, None, ROSTER]),
              ("candidatesPayload", [[]]),
              ("candidatesPayload", [{"candidates": "rows", "pinned": "x"}]),
              ("candidatesPayload", [{"candidates": [only[0], 5, None], "pinned": pin}]),
              ("defaultEffortOf", [{"efforts": ["medium", "high"]}]),
              ("defaultEffortOf", [{"efforts": ["low"], "default_effort": None}]))
    empty, missing, single_pin, old_server = out[:4]
    for chips in (empty, missing):
        assert (chips["model"]["visible"], chips["effort"]["visible"], chips["fields"]) == (False, False, {})
    assert single_pin["model"]["visible"] is False and single_pin["effort"]["visible"] is True
    assert single_pin["fields"] == {}
    # 옛 서버 — 기본 강도는 같은 규칙(low → medium)으로 짐작하고, 작업형 표지가 없으니 그 행도 목록에 있다
    assert old_server["effort"]["options"][0]["label"] == "Default (low)"
    assert any(o.get("value") == "researcher|gemini-deep-research|deep-research-preview" for o in old_server["model"]["options"])
    assert out[4] == {"candidates": [], "pinned": None}
    assert out[5] == {"candidates": [], "pinned": None}
    assert out[6] == {"candidates": [only[0]], "pinned": pin}
    assert out[7] == "medium" and out[8] is None


def test_the_answer_header_reads_the_effort_the_turn_used(tmp_path):
    selected = {"agent_id": "claude", "model": {"id": "claude-code", "submodel": "claude-opus-5-5"}}
    out = _js(tmp_path,
              ("routingEffort", [{"effort": "low", "effort_source": "default", "selected": selected}, None]),
              ("routingEffort", [{"effort": None, "effort_source": "none"}, {"executor": {**selected, "effort": "high"}}]),
              # 옛 서버 — 설계 상태의 실행체가 이 턴의 실행체일 때만 그 강도다
              ("routingEffort", [{"selected": selected}, {"executor": {**selected, "effort": "high"}}]),
              ("routingEffort", [{"selected": selected}, {"executor": {**HAIKU, "effort": "high"}}]),
              ("routingEffort", [None, None]))
    assert out == ["low", None, "high", None, None]


# ── 서버의 거절 뒤 한 마디 ─────────────────────────────────────────────────────────────────────
NO_EXECUTOR = "No connected headless agent has capacity for this platform assistant"
DEL_PICK = {"agent_id": "codex", "model": {"id": "codex", "submodel": "gpt-5.6-terra"}}
GIT_MISSING = "This folder needs git, but git is not installed (or not on PATH) — install git, then try again"
# (Del 턴인가, 그 턴에 보낸 칸, 상태, 서버 문구, 까닭) — 까닭은 model(모델 칩의 Default) · effort(강도 칩의 Default) ·
# agents(Agents 를 열라 — 연결된 실행체가 아예 없다) · ''(붙이지 않는다)
REFUSAL_CASES = [
    # Del — 고른 실행체가 연결돼 있지 않다(새 서버는 까닭을 괄호로 붙이고, 옛 서버는 머리만 준다). 고른 모델이 있으면 언제나 model
    (True, DEL_PICK, 400, NO_EXECUTOR + " (codex · gpt-5.6-terra: not signed in)", "model"),
    (True, {**DEL_PICK, "effort": "high"}, 400, NO_EXECUTOR, "model"),
    # 고른 강도를 실행체가 받지 않는다 — 모델을 같이 골랐어도 까닭은 강도다
    (True, {"effort": "none"}, 400, "Unsupported reasoning effort: none (claude · claude-sonnet-5; supported: low)", "effort"),
    (True, {**DEL_PICK, "effort": "max"}, 400, "Unsupported reasoning effort: max", "effort"),
    # 모델을 안 골랐는데 연결된 실행체가 아예 없다(꼬리 없는 머리뿐 — 첫 실행) — 강도를 골랐어도 그것이 까닭이 아니다
    (True, {}, 400, NO_EXECUTOR, "agents"),
    (True, {"effort": "high"}, 400, NO_EXECUTOR, "agents"),
    # 꼬리가 붙은 실행체 없음 거절 — 서버가 할 일을 이미 말한다(끊긴 앞 실행체 · Auto 가 건너뛴 에이전트)
    (True, {}, 400, NO_EXECUTOR + " (Previous executor codex · gpt-5.6-terra is unavailable (Sign in required))", ""),
    (True, {}, 400, NO_EXECUTOR + " (Auto skips outside, outside-2: plan mode not enforced — pick one as the model)", ""),
    # 고른 것과 무관한 거절 — 작업 폴더 · git · 첨부 · 올리기 · 고정 모델이 끊겼다 · 계획 판
    (True, {**DEL_PICK, "effort": "high"}, 400,
     "Workspace must be a git repo (recovery safeguard): C:\\gone — run `git init` and retry", ""),
    (True, DEL_PICK, 400, "Workspace path is not a directory: C:\\gone", ""),
    (True, {}, 400, GIT_MISSING, ""),
    (True, {**DEL_PICK, "effort": "high"}, 400, "Attachment not found: uploads/a.png", ""),
    (True, DEL_PICK, 400, "File too large (20MB limit)", ""),
    (True, {"effort": "high"}, 400, "Del's fixed model (codex · gpt-5.6-terra) is not available: gone. "
                                    "Agent Hub › Providers shows what Del needs.", ""),
    (True, {"effort": "high"}, 400, "Plan revision changed; reload the design", ""),
    # 400 이 아니다 · 고른 것이 없다
    (True, DEL_PICK, 500, NO_EXECUTOR, ""),
    (True, {}, 500, NO_EXECUTOR, ""),
    (True, {**DEL_PICK, "effort": "high"}, 429, "Unsupported reasoning effort: high", ""),
    (True, {}, 400, "Unsupported reasoning effort: xhigh", ""),
    # 로스터 에이전트 — 서버의 강도 게이트가 고른 강도를 거절했을 때만(Del 의 머리는 로스터 턴의 까닭이 아니다)
    (False, {"effort": "xhigh"}, 400, "Model 'claude-code' does not support effort 'xhigh' (supported: low, high)", "effort"),
    (False, {"model": {"id": "claude-code", "submodel": "claude-opus-5"}}, 400,
     "Unavailable models in structure — blocked before run: Node 'agent' → claude-code: retired", ""),
    (False, {"effort": "xhigh"}, 400, "Unregistered MCP server: x", ""),
    (False, {"model": {"id": "claude-code", "submodel": "x"}, "effort": "high"}, 400, NO_EXECUTOR, ""),
    (False, {}, 400, NO_EXECUTOR, ""),
    (False, {"effort": "high"}, 400, "Unsupported reasoning effort: high", ""),
    (False, {"effort": "high"}, 400, GIT_MISSING, ""),
]
def _web_hint(platform, cause):
    """Del 의 메뉴 첫 줄은 `Default` 다. 로스터 에이전트의 강도 첫 줄은 해석된 이름이라 다른 강도를 고르라고 말한다. 연결된
    실행체가 아예 없으면(agents) 칩이 아니라 Agents 탭을 말한다."""
    if not cause:
        return ""
    if cause == "agents":
        return " — open Agent Hub to register an agent or sign in"
    return f" — pick Default on the {cause} chip" if platform else f" — choose another effort on the {cause} chip"


@needs("backend.platform_agents")
def test_a_refusal_names_the_chip_only_when_the_pick_caused_it(tmp_path):
    """거절 뒤 "Default 를 고르라" 는 한 마디는 그 거절의 까닭이 고른 것일 때만 붙는다 — 문구 머리(서버 테스트가 잠가 둔 것)로
    가른다. 작업 폴더·git·첨부·올리기·고정 모델의 거절은 고른 것을 지워도 그대로라 붙이지 않는다. 칩이 아니라 Agents 를 말하는
    한 마디는 모델을 안 고른 Del 턴의 거절이 실행체 없음 머리와 **전문이 같을 때만**(연결된 실행체가 아예 없다 — 첫 실행) 붙는다.
    꼬리가 붙었으면 서버가 할 일을 이미 말했다. 그래서 표의 머리는 서버의 것과 글자째 같아야 한다. 이 표를 함께 먹던 터미널 Chat 의
    `refusal_hint` 는 터미널의 대화가 엔진 스레드가 되면서(D651 3단계) 걷혔다 - 엔진의 거절은 엔진의 낱말 그대로 보인다."""
    from backend import platform_agents

    assert NO_EXECUTOR == platform_agents._NO_EXECUTOR
    out = _js(tmp_path, *[(fn, [platform, fields, status, detail]) for platform, fields, status, detail, _ in REFUSAL_CASES
                          for fn in ("refusalCause", "refusalHint")])
    for i, (platform, fields, status, detail, cause) in enumerate(REFUSAL_CASES):
        assert (out[2 * i], out[2 * i + 1]) == (cause, _web_hint(platform, cause)), ("web", platform, fields, status, detail)


def test_a_resume_token_is_kept_only_for_the_same_agent_folder_and_model(tmp_path):
    """앞 턴의 재개 열쇠는 보낸 때와 지금의 상대·작업 폴더·실제로 도는 submodel 이 같을 때만 다음 턴에 쓴다 — 재개한 세션을 새 모델로 잇는다고
    잰 적이 없는 에이전트(`modelSwitch` 없음)에 모델이 바뀐 뒤 옛 세션을 이으면 벤더가 새 모델을 무시하거나 거절할 수 있다. 강도만 바뀐 것은
    같은 세션이다(판정에 강도가 없다)."""
    turn = {"agent": "claude", "workspace": "C:/repo", "pick": "claude-opus-5-5"}
    now = dict(turn)
    out = _js(tmp_path,
              ("keepsResumeToken", [turn, now]),
              ("keepsResumeToken", [turn, {**now, "pick": "claude-haiku-4-5"}]),
              ("keepsResumeToken", [turn, {**now, "pick": ""}]),                    # 고른 모델이 목록에서 빠졌다
              ("keepsResumeToken", [{**turn, "pick": ""}, {**now, "pick": None}]),  # 둘 다 안 골랐다
              ("keepsResumeToken", [turn, {**now, "agent": "codex"}]),
              ("keepsResumeToken", [turn, {**now, "workspace": "C:/other"}]),
              ("keepsResumeToken", [{**turn, "platform_agent": "del"}, now]),       # 설계 턴은 잇지 않는다
              ("keepsResumeToken", [None, now]))
    assert out == [True, False, False, True, False, False, False, False]


def test_a_resume_token_survives_a_model_change_only_where_the_vendor_session_switches_models(tmp_path):
    """D535 — 재개한 세션을 새 모델로 잇는 에이전트(`modelSwitch`)는 모델이 바뀌어도(이름 있는 에이전트 설정 · 카탈로그 기본으로 돌아가도) 같은 벤더 세션을
    잇는다. `pick` 은 실제로 도는 모델이다(`rosterChoices().running.submodel`). 이름 없는 CLI 기본으로 돌아가면('' — 호출에 모델 플래그가 없다) 버린다 — 재개가
    세션의 옛 모델을 되살린다(PR #303 Codex 2차 검토: 칩은 CLI 기본인데 Haiku 가 계속 답했다). 둘 다 CLI 기본이면 바뀐 것이 없다. 상대 · 작업 폴더 · 권한
    모드가 바뀌면 그래도 버린다. 설계 턴은 잇지 않는다. 표지는 불린 참만 받는다(서버 글 `native` 를 읽는 것은 `chatReplay.resumesAcrossModels` 한 곳이다)."""
    turn = {"agent": "claude", "workspace": "C:/repo", "pick": "claude-opus-5-5", "permission": "plan"}
    now = {**turn, "pick": "claude-haiku-4-5", "modelSwitch": True}
    out = _js(tmp_path,
              ("keepsResumeToken", [turn, now]),
              ("keepsResumeToken", [turn, {**now, "pick": ""}]),
              ("keepsResumeToken", [{**turn, "pick": ""}, now]),
              ("keepsResumeToken", [{**turn, "pick": ""}, {**now, "pick": ""}]),
              ("keepsResumeToken", [turn, {**now, "agent": "codex"}]),
              ("keepsResumeToken", [turn, {**now, "workspace": "C:/other"}]),
              ("keepsResumeToken", [turn, {**now, "permission": "full"}]),
              ("keepsResumeToken", [{**turn, "platform_agent": "del"}, now]),
              ("keepsResumeToken", [turn, {**now, "modelSwitch": "native"}]),
              ("keepsResumeToken", [turn, {**now, "modelSwitch": False}]))
    assert out == [True, False, True, True, False, False, False, False, False, False]


def test_switching_back_to_the_clis_own_setting_drops_the_token_when_no_model_would_be_sent(tmp_path):
    """PR #303 Codex 2차 검토 P2 — 상속 Claude(`engine.model_source: "cli"`)에서 Haiku 로 대화한 뒤 `CLI's own setting` 을 고르면 요청에 모델이 없고 어댑터도
    `--model` 을 빼서, 재개가 세션의 Haiku 를 되살렸다. 칩이 실제로 도는 모델(`running.submodel`)은 그때 '' 이고, 그 값으로 견주면 열쇠를 버려 새 세션이 CLI
    기본으로 열린다. 같은 에이전트라도 자기 설정이 모델을 적었으면(`engine.submodel`) 그 모델이 플래그로 가므로 잇는다."""
    entry = {"id": "claude-code", "interface": "cli", "cli_model": "claude-sonnet-5-5", "submodels": ["claude-sonnet-5-5", "claude-haiku-4-5"]}
    cli_own = {"id": "claude", "engine": {"model_id": "claude-code", "model_source": "cli"}, "effective_harness_mode": "inherit"}
    named = {"id": "claude", "engine": {"model_id": "claude-code", "submodel": "claude-sonnet-5-5"}, "effective_harness_mode": "inherit"}
    picked, own, named_own = _js(tmp_path,
                                 ("rosterChoices", [cli_own, entry, {"submodel": "claude-haiku-4-5"}]),
                                 ("rosterChoices", [cli_own, entry, None]),
                                 ("rosterChoices", [named, entry, None]))
    assert (picked["running"]["submodel"], own["running"]["submodel"], named_own["running"]["submodel"]) == (
        "claude-haiku-4-5", "", "claude-sonnet-5-5")
    turn = {"agent": "claude", "workspace": "", "pick": picked["running"]["submodel"], "permission": None}
    out = _js(tmp_path,
              ("keepsResumeToken", [turn, {**turn, "pick": own["running"]["submodel"], "modelSwitch": True}]),
              ("keepsResumeToken", [turn, {**turn, "pick": named_own["running"]["submodel"], "modelSwitch": True}]))
    assert out == [False, True]


def test_a_resume_token_is_dropped_when_the_sessions_place_changes(tmp_path):
    """D535 — 같은 에이전트라도 계정 폴더를 다시 잇거나 끝점 · 하네스 모드가 바뀌면(로스터 응답의 `chat_resume.binding`) 앞 세션은 새 자리에 없다. 모델을 바꿔도
    잇는 에이전트도, 모델이 그대로인 턴도 버린다 — 이으면 벤더가 세션을 못 찾아 턴이 실패하고 프롬프트에는 앞 대화가 없다(PR #303 Codex 검토 P2). 지문이 없는 옛
    서버의 응답은 둘 다 '' 라 종전 그대로 잇는다. 로스터가 지금 자리를 모르면(칸이 없다) 자리는 서버의 검사(`resume_binding`)에 맡긴다."""
    turn = {"agent": "claude", "workspace": "C:/repo", "pick": "claude-opus-5-5", "permission": None, "binding": "a1b2c3d4e5f60718"}
    out = _js(tmp_path,
              ("keepsResumeToken", [turn, {**turn}]),
              ("keepsResumeToken", [turn, {**turn, "binding": "ffffffffffffffff"}]),
              ("keepsResumeToken", [turn, {**turn, "binding": "ffffffffffffffff", "pick": "claude-haiku-4-5", "modelSwitch": True}]),
              ("keepsResumeToken", [turn, {**turn, "binding": None}]),
              ("keepsResumeToken", [{**turn, "binding": None}, {**turn, "binding": ""}]),
              ("keepsResumeToken", [{**turn, "binding": None}, {**turn}]))
    assert out == [True, False, False, True, True, False]


def test_roster_choices_show_recommended_badge_on_eligible_submodel_only(tmp_path):
    """추천 배지(OR2)는 `recommended` 목록의 적격 서브모델에만 붙고, Fable·제한 모델에는 붙지 않는다."""
    agent_with_rec = {
        **CLAUDE_AGENT,
        "recommended": [
            {"for": "frontier_model", "submodel": "claude-opus-5-5", "badge": "Recommended",
             "tooltip": "Highest SWE-bench score (72.1) among your connected models (Epoch AI, 2026-10-14)"},
            {"for": "frontier_model", "submodel": "claude-fable-5-1", "badge": "Recommended", "tooltip": "Should be ignored"},
        ],
    }
    chips, rec_opus, rec_fable = _js(
        tmp_path,
        ("rosterChoices", [agent_with_rec, CLAUDE_D, None]),
        ("recommendedBadge", [agent_with_rec, "claude-opus-5-5", "frontier_model", CLAUDE_D]),
        ("recommendedBadge", [agent_with_rec, "claude-fable-5-1", "frontier_model", CLAUDE_D]),
    )
    assert rec_opus["badge"] == "Recommended" and "Highest SWE-bench score" in rec_opus["tooltip"]
    assert rec_fable is None
    by_val = {o["value"]: o for o in chips["model"]["options"]}
    assert by_val["claude-opus-5-5"]["note"] == "Recommended"
    assert "Highest SWE-bench score" in by_val["claude-opus-5-5"]["title"]
    assert by_val["claude-fable-5-1"]["note"] == "may bill usage credits"
    assert "note" not in by_val["claude-haiku-4-5"]


def test_del_auto_chip_uses_router_one_line_why_and_checks_fanout_off(tmp_path):
    """OR4b: Chat 의 'Auto → ...' 칩 설명은 라우터의 한 줄 why 를 쓰고, fanout_off 미지원만 있으면 autoStuck 경고를 띄운다."""
    why_line = "Highest planning score (GPQA 88.0%) among connected models · 100% quota remaining"
    rows = [{**CANDIDATES[0], "why": why_line, "enforces_plan": True, "fanout_off": True}, *CANDIDATES[1:]]
    session_with_why = {**OPUS, "effort": "low", "why": why_line}
    session_from_row = {**OPUS, "effort": "low"}
    no_fanout = [{**CANDIDATES[0], "enforces_plan": True, "fanout_off": False}]
    with_why, from_row, stuck = _js(
        tmp_path,
        ("delChoices", [rows, None, session_with_why, None, ROSTER]),
        ("delChoices", [rows, None, session_from_row, None, ROSTER]),
        ("delChoices", [no_fanout, None, None, None, ROSTER]),
    )
    assert with_why["model"]["label"] == "Auto → claude-opus-5-5"
    assert with_why["model"]["title"] == why_line
    assert with_why["model"]["options"][0]["title"] == f"Keeps Claude Code · claude-opus-5-5 · {why_line}"
    assert from_row["model"]["title"] == why_line
    assert stuck["model"]["warn"] == NO_POOL


