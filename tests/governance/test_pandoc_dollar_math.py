"""채팅의 `$` — 가격이 든 문단이 수식으로 그려지지 않는다(D142 상주 앱 재시험).

remark-math 는 `$` 두 개 사이를 무조건 수식으로 읽는다. 설계 어시스턴트가 tps·가격을 인용하기 시작하자 "Fable 5.1 blended $20 … Opus $1.5" 같은 문단이 통째로
하나의 수식으로 그려져 공백이 사라지고 글이 깨졌다(화면에 "20vsOpus1.5"). `frontend/src/lib/pandocDollarMath.js` 는 한 개짜리 `$` 를 Pandoc 규칙으로만 수식으로 읽는다 —
여는 `$` 의 오른쪽은 공백이 아니고, 닫는 `$` 의 왼쪽은 공백이 아니며 바로 뒤가 숫자가 아니어야 한다. 이 시험은 그 모듈을 node 로 그대로 import 해 remark 파서에 물려
어떤 글이 수식이 되고 어떤 글이 그대로 남는지 본다(`test_loop_classification_parity.py` 와 같은 방식). `node` 나 `frontend/node_modules` 가 없으면 skip 하고,
CI 는 `npm ci` 뒤에 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 다시 돌려 skip 을 실패로 바꾼다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
MODULE = FRONTEND / "src" / "lib" / "pandocDollarMath.js"
COMPONENT = FRONTEND / "src" / "components" / "Markdown.jsx"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
const [modulePath, corpusJson] = process.argv.slice(1)
const { unified } = await import('unified')
const remarkParse = (await import('remark-parse')).default
const remarkGfm = (await import('remark-gfm')).default
const remarkMath = (await import('remark-math')).default
const pandoc = (await import(pathToFileURL(modulePath).href)).default
// Markdown.jsx 의 REMARK_PLUGINS 와 같은 구성이다
const processor = unified().use(remarkParse).use(remarkGfm).use(remarkMath, { singleDollarTextMath: false }).use(pandoc)
const collect = (node, out) => {
  if (node.type === 'inlineMath') out.push(['inline', node.value])
  else if (node.type === 'math') out.push(['block', node.value])
  if (node.children) node.children.forEach((child) => collect(child, out))
  return out
}
process.stdout.write(JSON.stringify(JSON.parse(corpusJson).map((md) => collect(processor.parse(md), []))))
"""

# (글, 수식으로 읽혀야 하는 것들 — 없으면 글 그대로)
CASES: list[tuple[str, list[list[str]]]] = [
    # 가격 — 수식이 아니다
    ("Fable 5.1 is $20 blended, and Opus is $1.5 per 1M", []),
    ("costs $5, and $10 or $20.", []),
    ("USD $1,000 and $2,000 in total", []),
    ("Fable: $10/$50 per 1M", []),
    ("| a | b |\n|---|---|\n| $5 | $6 |", []),
    ("escaped \\$5 and \\$6", []),
    ("`$5 and $6` in code", []),
    ("lone $ sign", []),
    ("end $", []),
    # 짝이 Pandoc 규칙에 맞지 않는 것 — 글 그대로
    ("$ x $ has spaces", []),
    ("a $ b $ c", []),
    ("$x$5 is not math", []),
    # 수식
    ("inline $x^2$ math", [["inline", "x^2"]]),
    ("$a$ and $b$", [["inline", "a"], ["inline", "b"]]),
    ("the $2\\pi r$ formula", [["inline", "2\\pi r"]]),
    ("$\\alpha_1 + \\beta_2$", [["inline", "\\alpha_1 + \\beta_2"]]),
    ("*emph* $a*b*c$ text", [["inline", "a*b*c"]]),
    ("multi\nline $a +\nb$ math", [["inline", "a +\nb"]]),
    ("$a \\$ b$", [["inline", "a \\$ b"]]),
    # 가격과 수식이 한 문단에 — 가격은 글로, 수식은 수식으로
    ("it is $5 and $x$ here", [["inline", "x"]]),
    ("$5 or $6 with $x$ math", [["inline", "x"]]),
    ("$x$ then $5 and $6", [["inline", "x"]]),
    ("sum $a$ costs $5 total $b$", [["inline", "a"], ["inline", "b"]]),
    # remark-math 가 그대로 맡는 것
    ("double $$x+1$$ dollars", [["inline", "x+1"]]),
    ("$$\nx = 1\n$$", [["block", "x = 1"]]),
]


def _node_or_skip() -> str:
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    node = shutil.which("node")
    if not node:
        stop("node 가 PATH 에 없다 — 수식 시험은 node 로 돈다")
    for mod in ("unified", "remark-parse", "remark-gfm", "remark-math"):
        if not (FRONTEND / "node_modules" / mod).is_dir():
            stop(f"frontend/node_modules/{mod} 가 없다 — npm install 전의 체크아웃")
    return node


def test_dollar_amounts_stay_text_and_real_math_is_still_math():
    node = _node_or_skip()
    proc = subprocess.run(
        [node, "--input-type=module", "-e", RUNNER, str(MODULE), json.dumps([md for md, _ in CASES])],
        cwd=FRONTEND, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    got = json.loads(proc.stdout)
    wrong = [(md, want, have) for (md, want), have in zip(CASES, got) if want != have]
    assert not wrong, "\n".join(f"{md!r}: wanted {want}, got {have}" for md, want, have in wrong)


def test_the_component_uses_the_pandoc_rule_and_turns_remark_maths_single_dollar_off():
    """모듈이 있어도 컴포넌트가 안 쓰면 소용없다 — `singleDollarTextMath: false` 없이 remark-math 가 단독이면 옛 결함이 돌아온다."""
    source = COMPONENT.read_text(encoding="utf-8")
    assert "pandocDollarMath.js" in source and "singleDollarTextMath: false" in source
    assert MODULE.is_file()
