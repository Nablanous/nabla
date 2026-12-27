"""첫 실행 안내의 판정과 글 - `frontend/src/features/first-run/notice.js` 를 node 로 불러 표로 잰다(UI6, D498).

잠그는 것: ① `registeredCount` · `addedAgents` - Del 은 어느 쪽에도 세지 않고 모양이 틀린 입력은 던지지 않고 접힌다. ② `noticeFor` - 종류는 들이기 전의 등록 수가
**정확히 0** 일 때만 `notice`(모름 · 문자열 · 양수는 `toast`), 들인 것이 없으면 `none`. 로그인 막힘은 `logged_in === false` 만, 검토 필요는 서버가 꺼 둔 모델
(`disabled_models`)을 쓰는 편만. ③ `noticeCopy` · `toastCopy` - 문장 표, 이름 줄이기(24자 + `…`), 이름이 비면 id 로. ④ 화면 문구 규칙(한 줄 100자 이하 · 느낌표 · 한글 ·
en dash · 구현 낱말 없음)을 만들어지는 모든 글에 건다 - 이 글은 JSX 가 아니라 순수 모듈의 문자열이라 `test_ui_copy_rules.py` 의 래칫이 못 보기 때문이다.
⑤ 소스 규칙 - 순수 모듈은 가져오기 · DOM 전역이 없고, 새 파일에는 en dash 와 CR 이 없다.

함수인 인자(`nameOf`)와 앞 호출의 결과를 쓰는 인자는 JSON 으로 못 넘기므로 러너가 작은 표지를 푼다: `{"$fn": 이름}` 은 러너의 함수 표, `{"$call": [이름, 인자들]}` 은 그 호출의 결과,
`{"$undef": true}` 는 undefined.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from _paths import REPO_ROOT

FIRST_RUN = REPO_ROOT / "frontend" / "src" / "features" / "first-run"
MODULE = FIRST_RUN / "notice.js"
VIEW = FIRST_RUN / "AgentsFoundNotice.jsx"
THIS = Path(__file__).resolve()
EN_DASH = chr(0x2013)          # 이 저장소는 en dash 를 금지한다 - 부정 단언에서도 글자를 소스에 적지 않는다
UNDEF = {"$undef": True}

# 함수면 부르고 상수면 값을 돌려준다. 인자의 표지(`$fn` · `$call` · `$undef`)는 호출 전에 푼다.
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))

const FNS = {
  upper: (agent) => String(agent?.name ?? '').toUpperCase(),
  fixed: () => 'Some Agent',
  blank: () => '   ',
  number: () => 42,
  boom: () => { throw new Error('nameOf boom') },
}
const revive = (value) => {
  if (Array.isArray(value)) return value.map(revive)
  if (value === null || typeof value !== 'object') return value
  if ('$undef' in value) return undefined
  if ('$fn' in value) return FNS[value.$fn]
  if ('$call' in value) return run(value.$call[0], value.$call[1])
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, revive(item)]))
}
function run(name, args) {
  const value = mod[name]
  return typeof value === 'function' ? value(...revive(args)) : value
}
process.stdout.write(JSON.stringify(calls.map(([name, args]) => run(name, args) ?? null)))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    runner = tmp_path / "first-run-notice.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]            # 던지면 여기서 빨개진다 - 모든 함수는 전체 함수여야 한다
    return json.loads(proc.stdout)


def _table(tmp_path, name, cases):
    """(인자 목록, 기대값) 표를 한 번의 node 호출로 재고, 어긋난 줄은 입력과 함께 보인다."""
    got = _js(tmp_path, *[(name, args) for args, _ in cases])
    assert len(got) == len(cases)
    for (args, want), have in zip(cases, got):
        assert have == want, f"{name}({json.dumps(args, ensure_ascii=False)})\n  got  {have!r}\n  want {want!r}"


def _agent(id_, name=None, model=None):
    """서버가 주는 에이전트 한 편의 모양 - id · name · engine.model_id."""
    return {"id": id_, "name": name if name is not None else id_, "engine": {"model_id": model if model is not None else id_}}


def _notice(added, signin=(), review=(), kind="notice"):
    """`noticeFor` 가 내는 알림을 손으로 짠다. 두 목록은 id 로 고른 같은 내용의 객체다 - JSON 을 거치면 서로 다른 객체가 되는 것까지 잰다."""
    return {"kind": kind, "added": added,
            "needsSignIn": [a for a in added if a["id"] in signin], "needsReview": [a for a in added if a["id"] in review]}


def _ids(agents):
    return [a["id"] for a in agents]


CLAUDE = _agent("claude", "Claude Code")
CODEX = _agent("codex", "Codex")
KIMI = _agent("kimi", "Kimi")
GEMINI = _agent("gemini", "Gemini CLI")
DEL = {"id": "del", "name": "Del", "platform_agent": True}
THREE = [CLAUDE, CODEX, KIMI]
NONE = {"kind": "none", "added": [], "needsSignIn": [], "needsReview": []}


def test_the_limits_are_four_faces_and_twenty_four_characters(tmp_path):
    assert _js(tmp_path, ("FACES_MAX", []), ("NAME_MAX", [])) == [4, 24]


# ── 등록 수 · 들인 것 ────────────────────────────────────────────────────────

def test_registered_count_skips_the_built_in_assistant_and_says_unknown_for_a_non_list(tmp_path):
    _table(tmp_path, "registeredCount", [
        ([None], None),
        ([UNDEF], None),
        ([{}], None),                                                           # 배열이 아니면 모름이지 0 이 아니다
        ([{"roster": [CLAUDE]}], None),
        (["claude"], None),
        ([[]], 0),
        ([[CLAUDE, CODEX]], 2),
        ([[DEL, CLAUDE]], 1),                                                   # platform_agent 로 Del
        ([[{"id": "del"}, CLAUDE, CODEX]], 2),                                  # id 로 Del
        ([[{"id": "assistant", "platform_agent": True}, CLAUDE]], 1),
        ([[DEL, {"id": "del"}]], 0),                                            # Del 뿐이면 비어 있는 것과 같다
        ([[{"id": "a", "platform_agent": False}, {"id": "b", "platform_agent": "yes"}]], 2),     # 엄격한 true 만 Del 이다
        ([[None, "claude", 7, [], CLAUDE]], 1),                                 # 객체가 아닌 것은 에이전트가 아니다
    ])


def test_added_agents_keeps_real_agents_once_and_in_order(tmp_path):
    no_id = [{"name": "No id A"}, {"name": "No id B"}, {"id": "", "name": "Empty id"}]
    _table(tmp_path, "addedAgents", [
        ([None], []),
        ([UNDEF], []),
        ([{}], []),
        ([{"added": "x"}], []),
        ([{"added": None}], []),
        ([{"added": {"0": CLAUDE}}], []),                                       # 객체는 목록이 아니다
        ([[CLAUDE]], []),                                                       # 응답 자체가 배열이면 added 가 없다
        ([{"added": []}], []),
        ([{"added": THREE}], THREE),
        ([{"added": [KIMI, CLAUDE, CODEX]}], [KIMI, CLAUDE, CODEX]),            # 순서는 서버가 준 그대로
        ([{"added": [CLAUDE, {**CLAUDE, "name": "Again"}, CODEX, CLAUDE]}], [CLAUDE, CODEX]),     # 같은 id 는 처음 것 하나
        ([{"added": [DEL, CLAUDE, {"id": "del", "name": "Impostor"}, {"id": "x", "platform_agent": True}]}], [CLAUDE]),
        ([{"added": [None, "claude", 7, True, [], CLAUDE]}], [CLAUDE]),         # 객체가 아닌 것
        ([{"added": no_id}], no_id),                                            # id 가 없으면 되풀이를 가릴 수 없어 모두 둔다
        ([{"added": [{**CLAUDE, "platform_agent": False}]}], [{**CLAUDE, "platform_agent": False}]),
    ])


# ── 알림의 종류 ──────────────────────────────────────────────────────────────

def test_only_a_count_of_exactly_zero_is_a_first_run_and_unknown_is_never_called_one(tmp_path):
    one = {"added": [GEMINI]}
    before = [(0, "notice"), (1, "toast"), (2, "toast"), (-1, "toast"), (None, "toast"), (UNDEF, "toast"), ("0", "toast"), (False, "toast"), ("", "toast")]
    got = _js(tmp_path, *[("noticeFor", [b, one]) for b, _ in before],
              ("noticeFor", [0, {"added": THREE, "disabled_models": []}]), ("noticeFor", [5, {"added": THREE, "disabled_models": []}]))
    for (b, want), have in zip(before, got):
        assert have == {"kind": want, "added": [GEMINI], "needsSignIn": [], "needsReview": []}, (b, have)
    assert got[-2]["kind"] == "notice" and got[-2]["added"] == THREE
    assert got[-1]["kind"] == "toast" and got[-1]["added"] == THREE


def test_nothing_added_is_none_for_every_count_and_never_throws(tmp_path):
    _table(tmp_path, "noticeFor", [
        ([0, {"added": []}], NONE),
        ([3, {"added": []}], NONE),
        ([None, {"added": []}], NONE),
        ([0, {"added": [DEL]}], NONE),                                          # Del 만 들어온 것은 들인 것이 아니다
        ([2, {"added": [DEL, {"id": "del"}]}], NONE),
        ([0, None], NONE),
        ([0], NONE),                                                            # result 가 undefined
        ([], NONE),
        ([0, {}], NONE),
        ([0, {"added": "x"}], NONE),
        ([0, "oops"], NONE),
        ([0, [CLAUDE]], NONE),
        ([0, {"added": [None, 3, "x"]}], NONE),
    ])


def test_del_is_dropped_from_a_real_addition_before_the_kind_is_decided(tmp_path):
    [out] = _js(tmp_path, ("noticeFor", [0, {"added": [DEL, CLAUDE, DEL]}]))
    assert out == {"kind": "notice", "added": [CLAUDE], "needsSignIn": [], "needsReview": []}


# ── 막힘 ─────────────────────────────────────────────────────────────────────

def test_only_a_login_status_that_says_false_blocks(tmp_path):
    agents = [_agent(i) for i in "abcdefghi"]
    statuses = {
        "a": {"logged_in": False},                                              # 막힘
        "b": {"logged_in": True},
        "c": {"logged_in": None},                                               # 모름(null)
        "d": {},                                                                # 칸이 없다
        # e: 상태 자체가 없다
        "f": None,                                                              # 상태를 못 읽었다
        "g": {"logged_in": 0},                                                  # falsy 이지만 false 가 아니다
        "h": {"logged_in": "false"},
        "i": {"logged_in": False, "email": "x@example.com"},                    # 다른 칸이 있어도 막힘
    }
    not_a_map = [None, UNDEF, {}, [{"logged_in": False}], "a", 5, True]
    out = _js(tmp_path, ("noticeFor", [0, {"added": agents, "statuses": statuses}]), ("noticeFor", [0, {"added": agents}]),
              *[("noticeFor", [0, {"added": agents, "statuses": s}]) for s in not_a_map])
    assert _ids(out[0]["needsSignIn"]) == ["a", "i"]
    assert out[0]["needsReview"] == [] and out[0]["added"] == agents
    for have, s in zip(out[1:], [None, *not_a_map]):
        assert have["needsSignIn"] == [], s                                     # 상태 모음이 없거나 모양이 틀리면 아무도 막히지 않는다


def test_agent_ids_named_like_inherited_properties_are_never_blocked(tmp_path):
    names = ["constructor", "toString", "hasOwnProperty", "__proto__", "valueOf"]
    [out] = _js(tmp_path, ("noticeFor", [0, {"added": [_agent(n) for n in names], "statuses": {}}]))
    assert out["kind"] == "notice" and _ids(out["added"]) == names
    assert out["needsSignIn"] == [] and out["needsReview"] == []


def test_review_means_the_server_turned_the_agents_model_off(tmp_path):
    agents = [
        _agent("a", model="m1"),                                                # 꺼진 모델
        _agent("b", model="m2"),
        {"id": "c", "name": "C"},                                               # engine 이 없다
        {"id": "d", "engine": None},
        {"id": "e", "engine": {}},
        {"id": "f", "engine": "m1"},                                            # engine 이 문자열
        {"id": "g", "engine": {"model_id": 1}},                                 # model_id 가 숫자
        _agent("h", model="m1"),                                                # 같은 모델을 쓰는 둘째 편
    ]
    cases = [(["m1"], ["a", "h"]), (["m2"], ["b"]), (["m1", "m2"], ["a", "b", "h"]), (["1"], []), ([1], []), ([], []), (["nope"], []),
             (["m2", 5, None], ["b"])]                                          # 숫자 1 도 문자열 "1" 도 숫자 model_id 1 을 꺼진 모델로 만들지 못한다 - 문자열 원소만 센다
    not_a_list = ["m1", {"m1": True}, None, 5, UNDEF, True]
    out = _js(tmp_path, *[("noticeFor", [0, {"added": agents, "disabled_models": d}]) for d, _ in cases],
              *[("noticeFor", [0, {"added": agents, "disabled_models": d}]) for d in not_a_list], ("noticeFor", [0, {"added": agents}]))
    for (d, want), have in zip(cases, out):
        assert _ids(have["needsReview"]) == want, d
        assert have["needsSignIn"] == []
    for d, have in zip(not_a_list, out[len(cases):]):
        assert have["needsReview"] == [], d                                     # 목록이 아니면 아무도 검토 대상이 아니다
    assert out[-1]["needsReview"] == []


def test_an_agent_can_be_in_both_lists_and_every_list_follows_the_order_of_added(tmp_path):
    a, b, c, d = (_agent(i, i.upper(), f"m{i}") for i in "abcd")
    result = {"added": [d, DEL, c, b, a, c], "disabled_models": ["ma", "mc", "md"],
              "statuses": {"a": {"logged_in": False}, "c": {"logged_in": False}, "b": {"logged_in": True}, "d": {"logged_in": None}}}
    [out] = _js(tmp_path, ("noticeFor", [0, result]))
    assert out["kind"] == "notice"
    assert _ids(out["added"]) == ["d", "c", "b", "a"]                           # Del 과 되풀이를 걷고 순서는 그대로
    assert _ids(out["needsSignIn"]) == ["c", "a"]                               # statuses 의 순서가 아니라 added 의 순서
    assert _ids(out["needsReview"]) == ["d", "c", "a"]                          # 둘 다인 편(c · a)이 두 목록에 모두 있다
    assert out["needsSignIn"][0] == c and out["needsReview"][1] == c            # 같은 내용의 객체를 그대로 들고 있다


# ── 안내 카드의 글 ───────────────────────────────────────────────────────────

def _copy_table(tmp_path, cases):
    got = _js(tmp_path, *[("noticeCopy", [_notice(added, signin, review)]) for added, signin, review, _, _ in cases])
    for (added, signin, review, title, lines), have in zip(cases, got):
        assert have == {"title": title, "lines": lines}, f"{_ids(added)} sign-in={list(signin)} review={list(review)}\n  got  {have!r}"


def test_notice_copy_says_what_is_ready_what_needs_a_sign_in_and_what_needs_review(tmp_path):
    one, three, two = "Found 1 agent on this computer", "Found 3 agents on this computer", "Found 2 agents on this computer"
    _copy_table(tmp_path, [
        # 준비됨
        ([CLAUDE], [], [], one, ["It's ready to use."]),
        ([CLAUDE, CODEX], [], [], two, ["They're ready to use."]),
        (THREE, [], [], three, ["They're ready to use."]),
        # 일부가 로그인 필요
        (THREE, ["kimi"], [], three, ["2 are ready to use.", "Kimi needs you to sign in."]),
        ([CLAUDE, KIMI], ["kimi"], [], two, ["1 is ready to use.", "Kimi needs you to sign in."]),
        # 전부 막힘 - 준비됨 줄이 없다
        ([KIMI], ["kimi"], [], one, ["Kimi needs you to sign in."]),
        ([CLAUDE, KIMI], ["claude", "kimi"], [], two, ["Claude Code and Kimi need you to sign in."]),
        (THREE, ["claude", "codex", "kimi"], [], three, ["3 agents need you to sign in."]),
        ([CLAUDE, CODEX, KIMI, GEMINI], ["claude", "codex", "kimi"], [], "Found 4 agents on this computer", ["1 is ready to use.", "3 agents need you to sign in."]),
        # 검토 필요 - 단수와 복수
        (THREE, [], ["kimi"], three, ["2 are ready to use.", "1 needs a quick review."]),
        (THREE, [], ["codex", "kimi"], three, ["1 is ready to use.", "2 need a quick review."]),
        ([CODEX, KIMI], [], ["codex", "kimi"], two, ["2 need a quick review."]),
        ([KIMI], [], ["kimi"], one, ["1 needs a quick review."]),
        # 두 줄이 같이 설 때 순서: 준비됨 → 로그인 → 검토
        (THREE, ["codex"], ["kimi"], three, ["1 is ready to use.", "Codex needs you to sign in.", "1 needs a quick review."]),
        # 한 편이 둘 다 - 준비된 수에서 한 번만 빠진다
        (THREE, ["kimi"], ["kimi"], three, ["2 are ready to use.", "Kimi needs you to sign in.", "1 needs a quick review."]),
        ([CLAUDE, KIMI], ["kimi"], ["kimi"], two, ["1 is ready to use.", "Kimi needs you to sign in.", "1 needs a quick review."]),
        ([KIMI], ["kimi"], ["kimi"], one, ["Kimi needs you to sign in.", "1 needs a quick review."]),
    ])


def test_notice_copy_reads_a_toast_kind_notice_the_same_way(tmp_path):
    [out] = _js(tmp_path, ("noticeCopy", [_notice(THREE, ["kimi"], kind="toast")]))
    assert out == {"title": "Found 3 agents on this computer", "lines": ["2 are ready to use.", "Kimi needs you to sign in."]}


def test_long_names_are_cut_to_twenty_four_characters_with_one_ellipsis(tmp_path):
    def sign_in_line(name):
        agent = {"id": "x", "name": name}
        return ("noticeCopy", [_notice([agent], ["x"])])

    cases = [
        ("A" * 40, "A" * 23 + "…"),
        ("B" * 25, "B" * 23 + "…"),
        ("C" * 24, "C" * 24),                                                   # 딱 24자는 그대로
        ("D" * 23, "D" * 23),
        ("\U0001F600" * 30, "\U0001F600" * 23 + "…"),                           # 이모지 한가운데를 쪼개지 않는다(코드 포인트로 센다)
        ("  Padded  ", "Padded"),                                               # 재기 전에 앞뒤 공백을 걷는다
    ]
    got = _js(tmp_path, *[sign_in_line(name) for name, _ in cases])
    for (name, shown), have in zip(cases, got):
        assert have["lines"] == [f"{shown} needs you to sign in."], name
    # 둘 다 길면 둘 다 줄인다
    two = [{"id": "p", "name": "P" * 50}, {"id": "q", "name": "Q" * 50}]
    [both] = _js(tmp_path, ("noticeCopy", [_notice(two, ["p", "q"])]))
    assert both["lines"] == [f"{'P' * 23}… and {'Q' * 23}… need you to sign in."]


def test_a_blank_name_falls_back_to_the_id_and_then_to_an_agent(tmp_path):
    cases = [
        ({"id": "my-agent", "name": "   "}, "my-agent"),
        ({"id": "my-agent", "name": ""}, "my-agent"),
        ({"id": "my-agent", "name": None}, "my-agent"),
        ({"id": "my-agent"}, "my-agent"),
        ({"id": "  ", "name": " "}, "An agent"),                                # 공백뿐인 id 는 비었다(그래도 id 로 같은 편은 가린다)
        ({"id": "i" * 40, "name": ""}, "i" * 23 + "…"),                         # 대신 쓴 id 도 줄인다
    ]
    got = _js(tmp_path, *[("noticeCopy", [_notice([agent], [agent["id"]])]) for agent, _ in cases])
    for (agent, shown), have in zip(cases, got):
        assert have["lines"] == [f"{shown} needs you to sign in."], agent
    # 이름도 id 도 없는 편은 줄과 칩이 같은 말을 쓴다
    assert _js(tmp_path, ("shortName", [{}]), ("shortName", [{"id": "", "name": ""}]), ("shortName", [None]), ("shortName", [UNDEF]),
               ("shortName", [{"id": "claude", "name": "Claude Code"}]), ("shortName", [{"id": "claude"}])) == \
        ["An agent", "An agent", "An agent", "An agent", "Claude Code", "claude"]


def test_a_custom_name_function_is_honoured_and_a_bad_one_never_breaks_the_line(tmp_path):
    notice = _notice([CLAUDE, KIMI], ["kimi"])
    got = _js(tmp_path, *[("noticeCopy", [notice, who]) for who in ({"$fn": "upper"}, {"$fn": "blank"}, {"$fn": "number"}, {"$fn": "boom"}, None, "not a function", UNDEF)])
    shown = ["KIMI", "kimi", "42", "kimi", "Kimi", "Kimi", "Kimi"]               # 빈 글이나 던짐은 id 로, 함수가 아니면 기본 이름으로
    for who, have in zip(shown, got):
        assert have["lines"] == ["1 is ready to use.", f"{who} needs you to sign in."], who
    [toast] = _js(tmp_path, ("toastCopy", [_notice([GEMINI], kind="toast"), {"$fn": "upper"}]))
    assert toast == "Added GEMINI CLI"


def test_nothing_to_announce_gives_empty_text_and_odd_shapes_never_throw(tmp_path):
    odd = [None, UNDEF, {}, "x", 5, [], {"added": "x"}, {"added": [None, "x", 3]}, {"kind": "none", "added": [], "needsSignIn": [], "needsReview": []}]
    got = _js(tmp_path, *[("noticeCopy", [n]) for n in odd], *[("toastCopy", [n]) for n in odd], ("noticeCopy", []), ("toastCopy", []))
    for have in got[:len(odd)]:
        assert have == {"title": "", "lines": []}                               # Notice 는 제목이 비면 아무것도 안 그린다
    for have in got[len(odd):2 * len(odd)]:
        assert have == ""                                                       # Toast 는 글이 비면 아무것도 안 그린다
    assert got[-2] == {"title": "", "lines": []} and got[-1] == ""
    # 목록 칸이 목록이 아니어도 "막힌 편 없음" 으로 접힌다
    [out] = _js(tmp_path, ("noticeCopy", [{"added": [CLAUDE], "needsSignIn": "x", "needsReview": None}]))
    assert out == {"title": "Found 1 agent on this computer", "lines": ["It's ready to use."]}


# ── 토스트 ───────────────────────────────────────────────────────────────────

def _toast(added, review=()):
    """review 는 added 의 id 로 고른다."""
    return ("toastCopy", [_notice(added, review=review, kind="toast")])


def _raw_toast(added, review):
    """id 로 못 고르는 편(이름도 id 도 없다)을 위해 두 목록을 그대로 쓴다."""
    return ("toastCopy", [{"kind": "toast", "added": added, "needsSignIn": [], "needsReview": review}])


def test_toast_copy_names_one_agent_counts_several_and_counts_the_ones_to_review(tmp_path):
    out = _js(
        tmp_path,
        _toast([GEMINI]),
        _toast([CLAUDE, CODEX]),
        _toast(THREE),
        _toast(THREE, ["kimi"]),
        _toast(THREE, ["codex", "kimi"]),
        _toast([GEMINI], ["gemini"]),
        _toast([{"id": "only-id"}]),
        _raw_toast([{"id": "", "name": ""}], []),
        _raw_toast([{}], []),
        _raw_toast([{"id": None, "name": None}], [{"id": None, "name": None}]),
        _toast([{"id": "x", "name": "N" * 60}]),
    )
    assert out == [
        "Added Gemini CLI",
        "Added 2 agents",
        "Added 3 agents",
        "Added 3 agents · 1 needs review",
        "Added 3 agents · 2 need review",
        "Added Gemini CLI · 1 needs review",
        "Added only-id",                                     # 이름이 없으면 id
        "Added 1 agent",                                     # 이름도 id 도 없으면 수만
        "Added 1 agent",
        "Added 1 agent · 1 needs review",
        "Added " + "N" * 23 + "…",                           # 토스트의 이름도 같은 길이로 줄인다
    ]


# ── 서버 응답에서 두 글까지 ──────────────────────────────────────────────────

def test_the_whole_chain_from_an_adopt_all_response_to_the_two_texts(tmp_path):
    response = {"added": THREE, "skipped": [], "errors": [], "disabled_models": ["kimi"],
                "statuses": {"claude": {"logged_in": True}, "codex": None, "kimi": {"logged_in": False}}}
    out = _js(
        tmp_path,
        ("noticeCopy", [{"$call": ["noticeFor", [0, response]]}]),                                # 등록이 0 이던 뿌리
        ("toastCopy", [{"$call": ["noticeFor", [2, response]]}]),                                 # 이미 둘이 있던 뿌리
        ("toastCopy", [{"$call": ["noticeFor", [2, {"added": [GEMINI], "disabled_models": []}]]}]),
        ("noticeCopy", [{"$call": ["noticeFor", [0, {"added": [DEL, CLAUDE], "disabled_models": []}]]}]),
        ("noticeCopy", [{"$call": ["noticeFor", [0, {"added": [DEL]}]]}]),                        # Del 뿐이면 말할 것이 없다
    )
    assert out[0] == {"title": "Found 3 agents on this computer",
                      "lines": ["2 are ready to use.", "Kimi needs you to sign in.", "1 needs a quick review."]}
    assert out[1] == "Added 3 agents · 1 needs review"
    assert out[2] == "Added Gemini CLI"
    assert out[3] == {"title": "Found 1 agent on this computer", "lines": ["It's ready to use."]}
    assert out[4] == {"title": "", "lines": []}


# ── 화면 문구 규칙 ───────────────────────────────────────────────────────────
# 래칫(`test_ui_copy_rules.py`)은 JSX 로 그려지는 글만 읽는다 - 이 모듈의 문자열은 여기서 같은 규칙으로 잰다(C1 100자 · C7 · C10 · C11 · C13 + en dash).

_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿]")
_C7_WORD = re.compile(r"\b(?:please|simply|just)\b", re.IGNORECASE)
_C10 = re.compile(r"\bD\d{2,3}\b|\bS\d{1,2}\b|\bux\d{2}\b|(?<![\w-])(?:registry|config)/|\.cli-home|\b[A-Z][A-Z0-9]+_[A-Z0-9_]+\b")
_C11_WORD = re.compile(r"\b(?:harness(?:es)?|headless|roster|argv|pty)\b", re.IGNORECASE)
_C11_ACP = re.compile(r"\bACP\b")                                                # 대문자 약어만 - 소문자 acp 는 코드 식별자와 구분이 안 된다
_HANGUL = re.compile(f"[{chr(0xAC00)}-{chr(0xD7A3)}]")


def _violations(text):
    """어긴 규칙 이름들 - 비면 깨끗하다."""
    out = []
    if len(text) > 100:
        out.append("C1")
    if _C7_WORD.search(text) or "Note:" in text or "!" in text or _EMOJI.search(text):
        out.append("C7")
    if _C10.search(text):
        out.append("C10")
    if _C11_WORD.search(text) or _C11_ACP.search(text):
        out.append("C11")
    if _HANGUL.search(text):
        out.append("C13")
    if EN_DASH in text:
        out.append("en dash")
    return out


def test_the_copy_checker_itself_catches_what_it_claims_to():
    """양성 대조 - 검사기가 비어 있으면 아래 훑기가 조용히 통과한다."""
    bad = [("x" * 101, "C1"), ("Please wait", "C7"), ("it is just fine", "C7"), ("Done!", "C7"), ("Note: x", "C7"), ("a \U0001F600 b", "C7"),
           ("see D94", "C10"), ("S13 only", "C10"), ("in config/x", "C10"), ("NABLA_ROOT is set", "C10"),
           ("the Harness", "C11"), ("a roster", "C11"), ("ACP agents", "C11"), ("agent " + chr(0xD55C), "C13"), ("a " + EN_DASH + " b", "en dash")]
    for text, rule in bad:
        assert rule in _violations(text), (text, rule)
    for fine in ("Found 3 agents on this computer", "Kimi needs you to sign in.", "Added 3 agents · 2 need review", "x" * 100, "acp is lower case"):
        assert _violations(fine) == [], fine


def _combos():
    """n 편(1 ~ 5) 중 앞 s 편은 로그인 막힘, 뒤 r 편은 검토 필요 - 겹치는 조합까지 전부."""
    for n in range(1, 6):
        for s in range(n + 1):
            for r in range(n + 1):
                yield {"added": [_agent(f"a{i}", f"Agent {i}", f"m{i}") for i in range(n)],
                       "disabled_models": [f"m{i}" for i in range(n - r, n)],
                       "statuses": {f"a{i}": {"logged_in": False} for i in range(s)}}


def _texts(out):
    texts = []
    for item in out:
        texts += [item["title"], *item["lines"]] if isinstance(item, dict) else [item]
    return texts


def test_every_text_the_module_can_make_obeys_the_screen_copy_rules(tmp_path):
    calls = []
    for result in _combos():
        notice = {"$call": ["noticeFor", [0, result]]}
        calls += [("noticeCopy", [notice, {"$fn": "fixed"}]), ("toastCopy", [notice, {"$fn": "fixed"}])]
    texts = _texts(_js(tmp_path, *calls))
    assert len(texts) >= 270 and all(texts), len(texts)                         # 양성 대조 - 90 조합마다 제목 · 줄 하나 이상 · 토스트가 있다
    assert {t for t in texts if t.startswith("Found")}, "제목이 하나도 안 만들어졌다"
    bad = [(t, v) for t in texts if (v := _violations(t))]
    assert not bad, bad[:5]
    assert all(t == t.strip() and "  " not in t for t in texts)


def test_very_long_names_and_very_many_agents_never_make_a_line_over_a_hundred_characters(tmp_path):
    def agents(count, name):
        return [{"id": f"id{i}", "name": f"{name}{i}", "engine": {"model_id": f"m{i}"}} for i in range(count)]

    def blocked(items):
        return {a["id"]: {"logged_in": False} for a in items}

    big, two, one = agents(300, "N" * 300), agents(2, "T" * 300), agents(1, "O" * 300)
    emoji = [{"id": "\U0001F600" * 80, "name": "\U0001F600" * 80, "engine": {"model_id": "m"}}]
    only_id = [{"id": "x" * 5000, "name": ""}, {"id": "y" * 5000, "name": "  "}]
    results = [
        {"added": one, "statuses": blocked(one)},
        {"added": two, "statuses": blocked(two), "disabled_models": ["m0", "m1"]},
        {"added": big, "statuses": blocked(big), "disabled_models": [f"m{i}" for i in range(300)]},
        {"added": only_id, "statuses": blocked(only_id)},
        {"added": emoji, "statuses": blocked(emoji), "disabled_models": ["m"]},        # 마지막 - 이름이 이모지라 C7 은 데이터 때문에 걸린다
    ]
    calls = []
    for result in results:
        notice = {"$call": ["noticeFor", [0, result]]}
        calls += [("noticeCopy", [notice]), ("toastCopy", [notice])]
    out = _js(tmp_path, *calls)
    texts = _texts(out)
    assert len(texts) >= 15 and all(texts)
    assert max(len(t) for t in texts) <= 100, [t for t in texts if len(t) > 100][:3]
    assert "Found 300 agents on this computer" in texts and "Added 300 agents · 300 need review" in texts
    ascii_texts = _texts(out[:-2])                                              # 이름이 ASCII 인 나머지는 나머지 규칙도 깨끗해야 한다
    assert len(ascii_texts) >= 12 and not [(t, v) for t in ascii_texts if (v := _violations(t))]


# ── 소스 규칙 ────────────────────────────────────────────────────────────────
# 순수 모듈의 글은 주석까지 포함해 가져오기 · DOM 전역을 입에 올리지 않게 쓰였다 - 주석을 걷는 정규식 없이 원문을 그대로 훑는다(훑을 글이 비면 실패).

_IMPURE = re.compile(r"\bimport\b|\brequire\b|\bdocument\b|\bwindow\b")


def _impure(text):
    return [(m.group(0), text.count("\n", 0, m.start()) + 1) for m in _IMPURE.finditer(text)]


def test_the_purity_scan_catches_what_it_claims_to():
    for bad in ("import x from './y.js'\n", "const m = await import('./y.js')", "const fs = require('fs')", "const t = document.title", "window.alert(1)"):
        assert _impure(bad), bad
    assert _impure("export const a = 1\n// a plain comment\n") == []


def test_the_pure_module_has_no_imports_and_touches_no_dom_globals():
    text = MODULE.read_text(encoding="utf-8")
    assert len(text) > 1000, "읽은 글이 비었다 - 훑기가 조용히 통과하지 않게"
    assert "export function noticeFor" in text and "export function noticeCopy" in text
    assert _impure(text) == []


@pytest.mark.parametrize("path", [MODULE, VIEW, THIS], ids=lambda p: p.name)
def test_the_new_files_have_no_en_dash_and_no_carriage_return(path):
    data = path.read_bytes()
    assert len(data) > 200, f"{path.name} 이 비었다 - 훑기가 조용히 통과하지 않게"
    assert EN_DASH not in data.decode("utf-8"), f"{path.name} 에 en dash 가 있다"
    assert b"\r" not in data, f"{path.name} 에 CR 이 있다 - 줄 끝은 LF 다"


def test_the_button_labels_in_the_view_are_short_verbs_that_pass_the_copy_rules():
    """JSX 속성의 객체 값(`primary={{ label: ... }}`)은 래칫이 읽지 않는다 - 단추 글은 여기서 잰다."""
    text = VIEW.read_text(encoding="utf-8")
    assert len(text) > 500
    labels = re.findall(r"label: '([^']+)'", text)
    assert {"View"} <= set(labels), labels                                      # 첫 실행 카드(View agents · Done)는 걷었다(D698 D11)
    for label in labels:
        assert 1 <= len(label.split()) <= 3, label                              # 단추는 한두 낱말(많아야 셋)
        assert _violations(label) == [], label
