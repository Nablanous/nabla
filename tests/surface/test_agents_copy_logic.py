"""Agents 화면의 글을 정하는 순수 판정 — `frontend/src/lib/agentsCopy.js` 를 node 로 불러 표로 잰다(UI5).

토스트 한 줄(`Added …` · `Couldn't rescan`), Setup 띠의 문제 줄(막힌 것만), Test 결과의 머리 한 줄(`Works · 3.2s` · `Didn't work`),
Del 의 모델 칸의 판정(옛 `frontend/src/features/del/agentsCopy.js`)은 D673 에 칸과 함께 걷었다 - 아무도 Del 의 모델을 고르지 않는다.
서버 문장은 고치지 않는다 - 화면이 한 줄로 줄이고 원문은 접힌 곳에 남는다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "agentsCopy.js"
EN_DASH = chr(0x2013)          # 이 저장소는 en dash 를 금지한다 - 부정 단언에서도 글자를 소스에 적지 않는다

# 함수면 부르고 상수면 값을 돌려준다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, args]) => {
  const value = mod[name]
  return (typeof value === 'function' ? value(...args) : value) ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls, module=MODULE):
    runner = tmp_path / "agents-copy.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(module), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _agent(id_, name=None):
    return {"id": id_, "name": name}


# ── 토스트 ──────────────────────────────────────────────────────────────────

def test_adopted_line_names_one_agent_counts_several_and_counts_the_ones_to_review(tmp_path):
    out = _js(
        tmp_path,
        ("adoptedLine", [None]),
        ("adoptedLine", [{}]),
        ("adoptedLine", [{"added": []}]),
        ("adoptedLine", [{"added": [_agent("claude", "Claude Code")]}]),
        ("adoptedLine", [{"added": [_agent("a", "A"), _agent("b", "B"), _agent("c", "C")]}]),
        ("adoptedLine", [{"added": [_agent("x", "Band New")], "disabled_models": ["band-model"]}]),
        ("adoptedLine", [{"added": [_agent("a", "A"), _agent("b", "B"), _agent("c", "C")], "disabled_models": ["m1"]}]),
        ("adoptedLine", [{"added": [_agent("a", "A"), _agent("b", "B"), _agent("c", "C")], "disabled_models": ["m1", "m2"]}]),
        ("adoptedLine", [{"added": [_agent("only-id")]}]),                                    # 이름이 없으면 id
        ("adoptedLine", [{"added": [{"id": "", "name": ""}]}]),                              # 이름도 id 도 없으면 수만 말한다
        ("adoptedLine", [{"added": [_agent("x", "Band New")], "disabled_models": None}]),
    )
    assert out[0] is None and out[1] is None and out[2] is None                                 # 들인 것이 없으면 말하지 않는다
    assert out[3] == "Added Claude Code"
    assert out[4] == "Added 3 agents"                                                           # 이름 목록은 싣지 않는다
    assert out[5] == "Added Band New · 1 needs review"
    assert out[6] == "Added 3 agents · 1 needs review"
    assert out[7] == "Added 3 agents · 2 need review"
    assert out[8] == "Added only-id"
    assert out[9] == "Added 1 agent"
    assert out[10] == "Added Band New"


def test_the_name_shown_is_whatever_the_caller_passes(tmp_path):
    """`displayName`(HTML 엔터티 풀기)은 document 를 써서 순수 모듈 밖이다 - 호출 쪽이 `nameOf` 로 넘기는 모양을 쓴다."""
    # nameOf 는 함수라 JSON 으로 못 넘긴다 - 모듈의 기본 모양만 잰다
    out = _js(tmp_path, ("adoptedLine", [{"added": [{"id": "i", "name": "Named"}]}]), ("adoptedLine", [{"added": [{"id": "i"}]}]))
    assert out == ["Added Named", "Added i"]


def test_rescan_line_reports_new_agents_real_errors_or_nothing_new(tmp_path):
    expected = {"id": "dsh", "error": "'dsh' has neither a measured argv nor a launch command — Nabla cannot start it"}
    real = {"id": "x", "error": "the harness catalog could not be read\nsecond line that is never shown"}
    out = _js(
        tmp_path,
        ("rescanLine", [{"added": [_agent("n", "Band New")], "errors": [real]}]),                  # 들인 것이 있으면 오류는 말하지 않는다
        ("rescanLine", [{"added": [], "errors": [expected]}]),                                   # 예상된 오류는 띄우지 않는다
        ("rescanLine", [{"added": [], "errors": []}]),
        ("rescanLine", [None]),
        ("rescanLine", [{"added": [], "errors": [expected, real]}]),
        ("rescanLine", [{"added": [], "errors": [{"id": "only-id"}]}]),
        ("rescanLine", [{"added": [], "errors": [{"id": "e1", "error": "The catalog is busy"}, {"id": "e2", "error": "second problem"}]}]),
    )
    assert out[0] == "Added Band New"
    assert out[1] == "Nothing new on this computer"
    assert out[2] == "Nothing new on this computer" and out[3] == "Nothing new on this computer"
    assert out[4] == out[5] == {"text": "Couldn't rescan", "tone": "err"}                        # 읽을 까닭이 없으면 id 도 원문도 싣지 않는다
    assert out[6] == {"text": "Couldn't rescan — the catalog is busy", "tone": "err"}            # 첫 오류만


def test_toasts_and_test_results_never_carry_or_cut_into_an_address(tmp_path):
    """D703 - 토스트와 Test 결과의 머리는 서버 문장 속 주소를 `…` 로 뺀 뒤 싣는다. 답의 앞 장식을 벗길 때 주소에 든 글자(`#@example.test` 의 `#`)는 남긴다."""
    out = _js(
        tmp_path,
        ("failedLine", ["Couldn't read C:\\Profiles\\scan.owner@example.test\\settings.json"]),
        ("chatChangeFailedLine", ["switch.owner@example.test is not allowed"]),
        ("chatChangeFailedLine", [""]),
        ("probeHeadline", [{"ok": False, "reason": "owner.private@example.com is signed out"}]),
        ("probeAnswer", ["#@example.test"]),
        ("probeAnswer", ["• NABLA_PROBE_OK"]),
        ("probeAnswer", ["- owner@example.com"]),
        ("probeAnswer", ["Signed in as work@example.test " + "y" * 60]),
    )
    assert out[0] == "Couldn't rescan"
    assert out[1] == "Couldn't change Chat — … is not allowed"
    assert out[2] == "Couldn't change Chat"
    assert out[3] == {"text": "Didn't work — … is signed out", "tone": "err"}
    assert out[4] == "#@example.test"
    assert out[5] == "NABLA_PROBE_OK"
    assert out[6] == "owner@example.com"
    assert out[7] == "Signed in as work@example.test " + "y" * 29


def test_after_shell_toast_says_what_to_do_next(tmp_path):
    out = _js(tmp_path, ("afterShellLine", ["sign-in"]), ("afterShellLine", ["probe"]), ("afterShellLine", [None]), ("afterShellLine", ["other"]))
    assert out == ["Rescanned — sign in next", "Rescanned — add it, then run Test", None, None]


# ── Setup 띠 ────────────────────────────────────────────────────────────────

FINE = {"node": {"ok": True, "version": "22.11.0"}, "git": {"ok": True, "version": "2.47.1"}, "dsh": {"ok": True, "path": "dsh"},
        "logins": {"ok": False, "count": 0, "agents": []}}


def test_setup_band_draws_only_what_is_blocked(tmp_path):
    dsh_agent = {"id": "d", "runtime": "dsh"}
    cli_agent = {"id": "c", "runtime": "cli"}
    missing = {**FINE, "git": {"ok": False, "version": None}, "node": {"ok": False, "version": None},
               "dsh": {"ok": False, "path": None, "install": "npm i -g deepseek-harness"}}
    out = _js(
        tmp_path,
        ("setupProblems", [FINE, [dsh_agent]]),                                    # 다 괜찮다 - 로그인이 0 이어도 띠에 말할 것이 아니다
        ("setupProblems", [None, [dsh_agent]]),                                    # 서버가 못 답했다
        ("setupProblems", [{}, [dsh_agent]]),                                      # 키가 없는 응답은 모름이다
        ("setupProblems", ["nope", []]),
        ("setupProblems", [missing, [cli_agent]]),                                 # dsh 에이전트가 없으면 dsh 줄이 없다
        ("setupProblems", [missing, [cli_agent, dsh_agent]]),
        ("setupProblems", [{**FINE, "git": {"ok": False}}, []]),
        ("setupProblems", [{"node": {"ok": False}}, None]),                        # git 이 없는 옛 응답 - git 줄은 없다
        ("setupProblems", [{**FINE, "dsh": {"ok": False, "install": None}}, [dsh_agent]]),
        ("setupProblems", [{**FINE, "dsh": {"ok": False}}, [None, "x", dsh_agent]]),
    )
    assert out[0] == [] and out[1] == [] and out[2] == [] and out[3] == []
    assert [p["id"] for p in out[4]] == ["git", "node"]
    assert [p["id"] for p in out[5]] == ["git", "node", "dsh"]
    git, node, dsh = out[5]
    assert git == {"id": "git", "text": "Git isn't installed. Agents that work in a folder need it.",
                   "link": {"label": "Get Git", "href": "https://git-scm.com/downloads"}, "install": None}
    assert node == {"id": "node", "text": "Node.js isn't installed. Some agents need it.",
                    "link": {"label": "Get Node.js", "href": "https://nodejs.org"}, "install": None}
    assert dsh == {"id": "dsh", "text": "dsh isn't installed. Agents built on it need it.", "link": None, "install": "npm i -g deepseek-harness"}
    assert [p["id"] for p in out[6]] == ["git"]
    assert [p["id"] for p in out[7]] == ["node"]
    assert out[8][0]["install"] is None                                           # 설치 명령이 없으면 단추가 없다
    assert [p["id"] for p in out[9]] == ["dsh"]


def test_every_problem_line_obeys_the_copy_rules(tmp_path):
    missing = {"git": {"ok": False}, "node": {"ok": False}, "dsh": {"ok": False, "install": "x"}}
    [lines] = _js(tmp_path, ("setupProblems", [missing, [{"runtime": "dsh"}]]))
    assert len(lines) == 3
    for line in lines:
        assert len(line["text"]) <= 100, line                                     # 늘 보이는 글 100자 이하(C1)
        assert EN_DASH not in line["text"] and "!" not in line["text"]
        for word in ("harness", "headless", "roster", "argv", "ACP", "pty", "PATH"):
            assert word not in line["text"], (word, line)                         # 구현 낱말은 늘 보이는 글에 없다(C11)
        if line["link"]:
            assert len(line["link"]["label"].split()) <= 3                        # 단추 · 링크는 동사 1~3 낱말(C2)


# ── Test 결과 ───────────────────────────────────────────────────────────────

def test_probe_headline_is_one_line_for_a_pass_or_a_failure(tmp_path):
    out = _js(
        tmp_path,
        ("probeHeadline", [None]),
        ("probeHeadline", [{"ok": True, "seconds": 3.2, "answer": "NABLA_PROBE_OK"}]),
        ("probeHeadline", [{"ok": True}]),                                          # 시간을 모르면 생략
        ("probeHeadline", [{"ok": True, "seconds": 0}]),
        ("probeHeadline", [{"ok": False, "reason": "the CLI exited with code 2\nstack trace line"}]),
        ("probeHeadline", [{"ok": False, "error": "HTTP 500"}]),
        ("probeHeadline", [{"ok": False}]),
        ("probeHeadline", [{"ok": False, "reason": "Not signed in"}]),
        ("probeHeadline", [{"error": "The network is down"}]),                      # 호출 자체가 던졌다(ok 가 없다)
    )
    assert out[0] is None
    assert out[1] == {"text": "Works · 3.2s", "tone": "ok"}
    assert out[2] == {"text": "Works", "tone": "ok"}
    assert out[3] == {"text": "Works · 0s", "tone": "ok"}
    assert out[4] == out[5] == out[6] == {"text": "Didn't work", "tone": "err"}                 # 종료 코드 · 상태 숫자는 접힌 Details 에만 있다
    assert out[7] == {"text": "Didn't work — not signed in", "tone": "err"}
    assert out[8] == {"text": "Didn't work — the network is down", "tone": "err"}
