"""서버 · 하네스가 준 오류 글의 한 줄 - `frontend/src/lib/oneLine.js` 를 node 로 불러 잰다(UI5)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

ONE_LINE = REPO_ROOT / "frontend" / "src" / "lib" / "oneLine.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [calls_path] = process.argv.slice(2)
const calls = JSON.parse(readFileSync(calls_path, 'utf8'))
const mods = {}
const out = []
for (const [mod, fn, args] of calls) {
  mods[mod] ??= await import(pathToFileURL(mod).href)
  out.push(mods[mod][fn](...args) ?? null)
}
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    """(모듈 경로, 함수 이름, 인자 목록)들을 한 프로세스에서 차례로 부른다."""
    node = _node()
    runner = tmp_path / "runner.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[str(m), fn, args] for m, fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_one_line_takes_the_first_line_and_cuts_with_an_ellipsis(tmp_path):
    out = _js(tmp_path,
              (ONE_LINE, "oneLine", ["first\nsecond"]),
              (ONE_LINE, "oneLine", ["\n\n  spaced   out  \nnext"]),                     # 빈 줄은 건너뛰고 공백은 한 칸으로
              (ONE_LINE, "oneLine", ["a" * 120]),
              (ONE_LINE, "oneLine", ["a" * 120, 10]),
              (ONE_LINE, "oneLine", ["short", 10]),
              (ONE_LINE, "oneLine", [None]),
              (ONE_LINE, "oneLine", [42]),
              (ONE_LINE, "oneLine", ["abcdef", 0]),                                       # 상한이 이상해도 한 글자는 남는다
              (ONE_LINE, "oneLine", ["a b c d e f g h i j", 8]))
    assert out[0] == "first"
    assert out[1] == "spaced out"
    assert out[2] == "a" * 99 + "…" and len(out[2]) == 100
    assert out[3] == "a" * 9 + "…"
    assert out[4] == "short"
    assert out[5] == "" and out[6] == "42"
    assert out[7] == "…"
    assert out[8] == "a b c d…"                                                            # 잘린 끝의 공백은 남기지 않는다


def test_one_line_never_cuts_an_address_in_the_middle(tmp_path):
    """D703 - 잘린 주소(`owner.pr…`)는 메일 판정을 빠져나가 가림 밖에 남는다. 자를 자리가 주소 안이면 주소를 통째로 남기고 그 뒤에 … 를 붙인다."""
    # 따옴표 로컬 부분 안의 `! ` 는 문장 끝이 아니다 - 문장에서 끊는 길도 주소 안의 자리는 건너뛴다
    quoted = 'Signed in as "review-owner! workspace"@example.test but the workspace could not be opened for this agent at all today'
    out = _js(tmp_path,
              (ONE_LINE, "oneLine", ["x" * 90 + " owner.private@example.com tail", 100]),
              (ONE_LINE, "oneLine", ["a@example.com " + "b" * 200, 5]),
              (ONE_LINE, "oneLine", [quoted, 100]))
    assert out[0] == "x" * 90 + " owner.private@example.com…"
    assert out[1] == "a@example.com…"
    assert len(quoted) > 100 and out[2] == quoted[:99].rstrip() + "…"


def test_one_line_prefers_the_last_whole_sentence_inside_the_limit(tmp_path):
    """서버 글은 문장 둘을 한 줄로 잇는 일이 많다 - 한계에서 낱말 중간을 끊지 말고 온전한 앞 문장까지만 보인다(나머지는 Details)."""
    server = ("Nabla cannot cap what this connection test would spend (price). This model has no price row for the chosen model name. "
              "Add input and output prices to the model entry, then try again.")
    first, second = server.split(". ")[0] + ".", "This model has no price row for the chosen model name."
    out = _js(tmp_path,
              (ONE_LINE, "oneLine", [server, 86]),
              (ONE_LINE, "oneLine", [server, 100]),                                       # 둘째 문장은 118자째에 끝난다 - 100자 안에는 첫 문장뿐
              (ONE_LINE, "oneLine", [server, 120]),                                       # 120자면 문장 둘
              (ONE_LINE, "oneLine", [server, 40]),                                        # 첫 문장도 안 들어가면 글자 수로
              (ONE_LINE, "oneLine", ["No. " + "word " * 40, 30]),                         # 앞 문장이 너무 짧으면(`No.`) 문장에서 끊지 않는다
              (ONE_LINE, "oneLine", ["Version 1.2 is out and it is a very long message about things " * 3, 50]))   # `1.2` 의 점은 문장 끝이 아니다
    assert len(first) == 63
    assert out[0] == first and out[1] == first
    assert out[2] == f"{first} {second}" and len(out[2]) == 118
    assert len(out[3]) == 40 and out[3].endswith("…") and out[3].startswith("Nabla cannot cap what this connection")
    assert out[4].endswith("…") and out[4].startswith("No. word")
    assert out[5].endswith("…") and out[5].startswith("Version 1.2 is out")


def test_failure_line_joins_prefix_and_first_line_inside_the_limit(tmp_path):
    out = _js(tmp_path,
              (ONE_LINE, "failureLine", ["Didn't work", "connect ECONNREFUSED 127.0.0.1:9"]),
              (ONE_LINE, "failureLine", ["Didn't work", ""]),
              (ONE_LINE, "failureLine", ["Didn't work", None]),
              (ONE_LINE, "failureLine", ["Didn't work", "x" * 300]),
              (ONE_LINE, "failureLine", ["Didn't work", "first\nsecond"]),
              (ONE_LINE, "failureLine", ["Didn't add", "y" * 300, 40]))
    assert out[0] == "Didn't work — connect ECONNREFUSED 127.0.0.1:9"
    assert out[1] == "Didn't work" and out[2] == "Didn't work"                              # 글이 없으면 접두만
    assert len(out[3]) == 100 and out[3].endswith("…") and out[3].startswith("Didn't work — x")
    assert out[4] == "Didn't work — first"
    assert len(out[5]) == 40
