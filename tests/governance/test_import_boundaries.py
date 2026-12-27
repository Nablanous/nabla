"""코어 → 비공개 모듈 import 검사(`scripts/check_import_boundaries.py`) — 이 레포에 새 간선이 없는가, 그리고 검사가 잡을 꼴을 실제로 잡는가.

비공개 모듈은 공개(OSS) 레포로 내보낼 때 빠진다. 코어가 그것을 import 하면 공개판이 서지 않으므로 PR 마다 `oss-guards.yml` 이 같은 스크립트를
부르고, 여기서는 지어낸 트리로 판정 규칙(정적 · 늦은 · 상대 import, 비공개 모듈 자신과 그 시험의 예외, 허용 목록)을 잰다.
프런트는 문법을 읽지 않고 따옴표마다 그 뒤의 값을 경로로 풀어 보므로 어떤 코드 사이에 있어도 import 를 놓치지 않아야 한다 — 손으로 짠 토큰
읽개가 놓쳤던 꼴(리뷰 세 번의 재현: 주석이 낀 import, JSX 글의 `'`, 제어문 · 함수 선언 뒤의 JSX)과 그 읽개의 시험 입력을 모두 다시 잰다.
그 대가인 오탐(주석 · 글자 속에 따옴표로 적은 경로)도 센다는 것과, 허용 목록의 `# 까닭` 줄로 푸는 길도 잰다.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from _paths import REPO_ROOT
from scripts import check_import_boundaries as boundaries

Edge = boundaries.Edge
PEOPLE, PLAN = "frontend/src/features/people", "frontend/src/features/plan"


def _tree(root: Path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return sorted(files)


def _folders(source: str, importer: str = "frontend/src/core.jsx") -> set[str]:
    """그 파일에 그 글이 있을 때 걸리는 비공개 폴더의 이름."""
    return {folder.rsplit("/", 1)[1] for _, _, folder in boundaries.js_mentions(source, importer)}


def test_the_repository_adds_no_new_private_imports():
    edges, problems = boundaries.collect(REPO_ROOT, boundaries.checked_files(REPO_ROOT))
    allowed = boundaries.read_allowlist(REPO_ROOT / boundaries.ALLOWLIST_NAME)
    assert problems == []
    assert sorted(edge.line() for edge in edges - allowed) == [], "코어가 비공개 모듈을 새로 import 한다 — 허용 목록에 더하지 말고 의존을 걷어 낸다"


def test_the_allowlist_is_sorted_and_names_only_private_targets():
    path = REPO_ROOT / boundaries.ALLOWLIST_NAME
    lines = [line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    assert lines == sorted(set(lines))
    folders = {folder for folder, _ in boundaries.JS_PRIVATE}
    for edge in boundaries.read_allowlist(path):
        assert edge.target in folders or boundaries.py_private(edge.target)[0] == edge.target, edge.line()
        assert (REPO_ROOT / edge.importer).is_file(), edge.line()


PYTHON = {
    "backend/core_a.py": "from backend import people, storage\n",
    "backend/core_b.py": "def later():\n    from backend.people_api import require_local_owner\n    return require_local_owner\n",
    "backend/executor/core_c.py": "from ..presence import heartbeat\n",
    "backend/memory/core_d.py": "from .shared import policy\n",
    "backend/core_e.py": "import backend.tenancy_api as tenancy_api\n",
    "backend/core_f.py": "from backend.memory.shared.scopes import workspace\n",
    "backend/core_g.py": "try:\n    from backend import presence as p\nexcept ImportError:\n    p = None\n",
    # 파이썬은 이름을 NFKC 로 읽는다 — 전각 글자로 적어도 people 이고, 바이트에 `people` 이 없어도 걸러지지 않는다
    "backend/core_h.py": "from backend import \uff50\uff45\uff4f\uff50\uff4c\uff45\n",
    # 비공개가 아니다: 다른 모듈 · 이름으로 부르는 동적 import · 글로만 적은 이름 · 비슷한 이름
    "backend/clean.py": ('"""backend.people 와 backend.tenancy 를 글로만 적는다."""\nimport importlib\nfrom backend import pricing, storage\n'
                         'from backend.storage import presence_note\n'
                         'SHARED = importlib.import_module("backend.memory.shared")\n'),
    "backend/memory/policy.py": "from . import store\nSHARED_MODULE = 'backend.memory.shared'\n",
    # 비공개 모듈 자신 — 서로 import 해도 된다
    "backend/people.py": "from backend import tenancy, presence\n",
    "backend/people_api.py": "from backend import people, presence\n",
    "backend/memory/shared/__init__.py": "from backend import tenancy\nfrom ..policy import load_shared\n",
    # 시험: 이름의 낱말이 그 모듈의 시험만 풀어 준다
    "tests/model/test_people_store.py": "from backend import people, tenancy\n",
    "tests/memory/test_memory_shared_boundary.py": "from backend.memory import shared\n",
    "tests/engine/test_db_tenancy.py": "from backend import db, tenancy\n",
    "tests/surface/test_account.py": "from backend import presence\n",
    "tests/surface/test_peoplesoft.py": "from backend import people\n",
    "scripts/tool.py": "from backend.tenancy_orgs import OrgStore\n",
}
PYTHON_EDGES = {
    ("backend/core_a.py", "backend.people"),
    ("backend/core_b.py", "backend.people_api"),
    ("backend/executor/core_c.py", "backend.presence"),
    ("backend/memory/core_d.py", "backend.memory.shared"),
    ("backend/core_e.py", "backend.tenancy_api"),
    ("backend/core_f.py", "backend.memory.shared"),
    ("backend/core_g.py", "backend.presence"),
    ("backend/core_h.py", "backend.people"),
    ("tests/model/test_people_store.py", "backend.tenancy"),
    ("tests/surface/test_account.py", "backend.presence"),
    ("tests/surface/test_peoplesoft.py", "backend.people"),     # 낱말째가 아니다(`peoplesoft`)
    ("scripts/tool.py", "backend.tenancy_orgs"),
}

JAVASCRIPT = {
    "frontend/src/App.jsx": "import { isOwnerSession } from './features/people/accessStatus.js'\n",
    "frontend/src/components/Settings.jsx": ("import {\n  PLANS,\n  NO_RESALE,\n} from \"../features/plan/plans.js\"\n"
                                             "const Members = lazy(() => import('../features/people/MembersSettings.jsx'))\n"),
    "frontend/src/lib/again.js": "export * from '../features/plan/index.js'\n",
    "frontend/src/lib/old.cjs": "const people = require(\"../features/people/personText.js\")\n",
    "frontend/src/lib/rooted.js": "import { PLANS } from '/src/features/plan/plans.js'\n",
    "frontend/src/lib/side.js": "import '../features/People/style.css'\n",
    "frontend/src/lib/template.js": "export const load = (name) => import(`../features/people/${name}.jsx`)\n",
    "frontend/src/lib/module.mts": "export { PLANS } from '../features/plan/plans.js'\n",
    # 리뷰 1: 주석이 낀 진짜 import — 번들러에 주는 주석(webpackChunkName · @vite-ignore), from 뒤의 주석, 줄 주석 다음 줄의 경로
    "frontend/src/lib/annotated.js": "const Members = lazy(() => import(/* webpackChunkName: \"members\" */ '../features/people/MembersSettings.jsx'))\n",
    "frontend/src/lib/annotated_vite.js": "export const load = () => import(/* @vite-ignore */ \"../features/plan/plans.js\")\n",
    "frontend/src/lib/comment_after_from.js": "import { PLANS } from /* the price table */ '../features/plan/plans.js'\n",
    "frontend/src/lib/comment_lines.js": ("import {\n  displayName, // shown in the header\n} from // the folder below\n"
                                          "  '../features/people/personText.js'\n"),
    "frontend/src/lib/comment_side_effect.js": "import /* style only */ '../features/plan/style.css'\n",
    # 리뷰 2: JSX 글의 `'` 가 같은 줄의 import 를 가리지 않는다
    "frontend/src/lib/jsx_text.jsx": ("export const view = <div>Don't <button onClick={() => import('../features/people/personText.js')}>"
                                      "Load</button></div>\n"),
    # 리뷰 3: 제어문의 `)` 뒤, 함수 선언의 `}` 뒤에서 여는 JSX
    "frontend/src/core.jsx": "if (enabled) <div>Don't {import('./features/people/x.js')}</div>\n",
    "frontend/src/lib/after_function.jsx": "function Panel() {}\n<div>Don't {import('../features/plan/x.js')}</div>\n",
    # `.tsx` 의 타입 매개변수 · `.ts` 의 타입 단언 사이
    "frontend/src/lib/generic.tsx": ("type Pick = <T>(items: T[]) => T\nexport const first = <T,>(items: T[]): T => items[0]\n"
                                     "export const View = () => <p>Don't {import('../features/plan/plans.js')}</p>\n"),
    "frontend/src/lib/cast.ts": "const n = <number>value\nimport { displayName } from '../features/people/personText.js'\n",
    # 옛 읽개가 끝까지 못 읽던 파일(닫히지 않는 블록 주석 · 템플릿 · JSX)도 끝까지 훑는다
    "frontend/src/lib/unclosed_comment.js": "import a from './a.js'\n/* never closed\nimport { PLANS } from '../features/plan/plans.js'\n",
    "frontend/src/lib/unclosed_template.js": "const t = `never closed ${x}\nimport { x } from '../features/people/x.js'\n",
    "frontend/src/lib/unclosed_jsx.jsx": "export const v = <div>Don't {import('../features/people/x.js')}\n",
    # 글롭 · 주소로 부르는 것도 그 폴더 이름을 적었으면 import 다
    "frontend/src/lib/registry.js": "const tabs = import.meta.glob('../features/{people,plan}/tab.jsx', { eager: true })\n",
    "frontend/src/lib/worker.js": "export const w = new Worker(new URL('../features/people/worker.js', import.meta.url))\n",
    # 오탐(언급)이지만 센다 — 주석으로 막은 import · JSDoc 의 타입 · 글자와 템플릿 속 예시 · 속성 이름(`x.from`) · JSX 글과 속성 글자
    "frontend/src/lib/commented.js": ("// import { PLANS } from '../features/plan/plans.js'\n"
                                      "/* import Members from '../features/people/MembersSettings.jsx' */\n"
                                      "/** @type {import('../features/people/personText.js').Person} */\n"
                                      "export const kept = 1\n"),
    "frontend/src/lib/examples.js": ("export const hint = \"import { PLANS } from '../features/plan/plans.js'\"\n"
                                     "rxjs.from('../features/people/a.js')\n"),
    "frontend/src/lib/jsx_examples.jsx": ("export const Help = () => <p title=\"require('../features/people/x.js')\">"
                                          "import x from '../features/plan/x.js' <Link from='../features/people/y.js' /></p>\n"),
    # 비공개가 아니다: 비슷한 이름의 폴더 · 그 폴더 이름의 파일 · 꾸러미 이름 · URL · 따옴표 없는 글 · 이름을 적지 않고 고르는 글롭 · 템플릿 · 식
    "frontend/src/lib/clean.js": ("import a from '../features/peoplex/a.js'\nimport b from '../features/planner/b.js'\nimport people from 'people'\n"
                                  "import c from 'https://example.com/features/people/c.js'\nimport d from '../features/people.js'\n"
                                  "// copied from the people page under features/people\n"
                                  "const tabs = import.meta.glob('../features/*/tab.jsx')\n"
                                  "const load = (name) => import(`../features/${name}/index.js`)\n"
                                  "const later = (name) => import('../features/' + name + '/index.js')\n"),
    # 비공개 폴더 자신 — 서로 import 해도 된다
    "frontend/src/features/people/MembersSettings.jsx": "import { PLANS } from '../plan/plans.js'\nimport { x } from './personText.js'\n",
    "frontend/src/features/plan/PlanSettings.jsx": "import { CONTACT_EMAIL } from './plans.js'\n",
    # 시험: 그 폴더의 낱말이 든 이름만
    "frontend/tests/people.js": "export { displayName } from '../src/features/people/personText.js'\n",
    "frontend/tests/settings-plan.spec.js": "import { PLANS } from '../src/features/plan/plans.js'\n",
    "frontend/tests/chat.spec.js": "import { displayName } from '../src/features/people/personText.js'\n",
}
JAVASCRIPT_EDGES = {
    ("frontend/src/App.jsx", PEOPLE),
    ("frontend/src/components/Settings.jsx", PLAN),
    ("frontend/src/components/Settings.jsx", PEOPLE),
    ("frontend/src/lib/again.js", PLAN),
    ("frontend/src/lib/old.cjs", PEOPLE),
    ("frontend/src/lib/rooted.js", PLAN),
    ("frontend/src/lib/side.js", PEOPLE),                       # Windows 체크아웃은 대소문자를 가리지 않는다
    ("frontend/src/lib/template.js", PEOPLE),
    ("frontend/src/lib/module.mts", PLAN),
    ("frontend/src/lib/annotated.js", PEOPLE),
    ("frontend/src/lib/annotated_vite.js", PLAN),
    ("frontend/src/lib/comment_after_from.js", PLAN),
    ("frontend/src/lib/comment_lines.js", PEOPLE),
    ("frontend/src/lib/comment_side_effect.js", PLAN),
    ("frontend/src/lib/jsx_text.jsx", PEOPLE),
    ("frontend/src/core.jsx", PEOPLE),
    ("frontend/src/lib/after_function.jsx", PLAN),
    ("frontend/src/lib/generic.tsx", PLAN),
    ("frontend/src/lib/cast.ts", PEOPLE),
    ("frontend/src/lib/unclosed_comment.js", PLAN),
    ("frontend/src/lib/unclosed_template.js", PEOPLE),
    ("frontend/src/lib/unclosed_jsx.jsx", PEOPLE),
    ("frontend/src/lib/registry.js", PEOPLE),
    ("frontend/src/lib/registry.js", PLAN),
    ("frontend/src/lib/worker.js", PEOPLE),
    ("frontend/src/lib/commented.js", PLAN),
    ("frontend/src/lib/commented.js", PEOPLE),
    ("frontend/src/lib/examples.js", PLAN),
    ("frontend/src/lib/examples.js", PEOPLE),
    ("frontend/src/lib/jsx_examples.jsx", PEOPLE),
    ("frontend/src/lib/jsx_examples.jsx", PLAN),
    ("frontend/tests/chat.spec.js", PEOPLE),
}


def test_python_imports_are_read_with_ast_including_late_and_relative_ones(tmp_path):
    edges, problems = boundaries.collect(tmp_path, _tree(tmp_path, PYTHON))
    assert problems == []
    assert {(e.importer, e.target) for e in edges} == PYTHON_EDGES


def test_every_quoted_path_into_a_private_folder_is_an_edge(tmp_path):
    edges, problems = boundaries.collect(tmp_path, _tree(tmp_path, JAVASCRIPT))
    assert problems == []
    assert {(e.importer, e.target) for e in edges} == JAVASCRIPT_EDGES


_DEEP = "const v = " + "<div>" * 3000 + "</div>" * 3000 + "\nimport x from './features/people/x.js'\n"
_TYPE_PARAMETERS = "type F = <T>(x: T) => T\n" * 2000 + "const v = <p>Don't {import('./features/people/v.js')}</p>\n"


@pytest.mark.parametrize("source", [
    # 리뷰 세 번의 재현 — 옛 읽개는 셋 다 간선 0 · 종료 코드 0 이었다
    pytest.param("import { PLANS } from /* the price table */ './features/people/plans.js'", id="r1-comment-after-from"),
    pytest.param("const M = lazy(() => import(/* webpackChunkName: \"members\" */ './features/people/M.jsx'))", id="r1-annotated"),
    pytest.param("export * from // next line\n'./features/people/c.js'", id="r1-line-comment"),
    pytest.param("export const view = <div>Don't <button onClick={() => import('./features/people/t.js')}>Load</button></div>",
                 id="r2-jsx-apostrophe"),
    pytest.param("if (enabled) <div>Don't {import('./features/people/x.js')}</div>", id="r3-jsx-after-control-flow"),
    pytest.param("function Panel() {}\n<div>Don't {import('./features/people/x.js')}</div>", id="r3-jsx-after-function-declaration"),
    pytest.param("while (busy) <p>Don't {import('./features/people/x.js')}</p>", id="jsx-after-while"),
    pytest.param("if (a) { b() }\n<p>Don't {import('./features/people/x.js')}</p>", id="jsx-after-block"),
    # 옛 읽개의 시험 입력 — 글의 따옴표 · 템플릿 표 · 빗금, 속성 글자, 겹친 요소 · 조각, 비교와 자리 옮김, 타입 매개변수와 단언
    pytest.param("const v = <p>6\" tall {require('./features/people/b.js')}</p>", id="jsx-double-quote"),
    pytest.param("const v = <p>Press ` to search</p>\nimport c from './features/people/c.js'", id="jsx-backtick"),
    pytest.param("const v = <p>Docs at https://example.com {import('./features/people/d.js')}</p>", id="jsx-line-comment-opener"),
    pytest.param("const v = <p>Glob /* all</p>\nimport e from './features/people/e.js'\nconst w = <p>and */ too</p>", id="jsx-block-opener"),
    pytest.param("const v = <p>/ separates {import('./features/people/f.js')}</p>", id="jsx-slash"),
    pytest.param("const v = <input pattern=\"C:\\\" onFocus={() => import('./features/people/g.js')} />", id="attribute-backslash"),
    pytest.param("const v = <div title=\"two\nlines, it's\" onClick={() => import('./features/people/h.js')}>x</div>",
                 id="attribute-two-lines"),
    pytest.param("const v = <A>{ok && <B>It's {import('./features/people/i.js')}</B>}</A>", id="nested-elements"),
    pytest.param("const v = <><Foo.Bar {...p} xlink:href='x' aria-label=\"it's\" icon=<I /> /* it's */>Don't</Foo.Bar>{/* it's */}"
                 "{import('./features/people/j.js')}</>", id="fragment-and-names"),
    pytest.param("const s = html`${<b>Don't</b>}` + import('./features/people/k.js')", id="jsx-in-template-hole"),
    pytest.param("const v = <p>a > b } c {import('./features/people/w.js')}</p>", id="jsx-gt-and-brace"),
    pytest.param("for (let i = 0; i++ < n;) {}\nconst m = a << b > c, d = x.default < y\nif (of < limit) {}\nimport o from './features/people/o.js'",
                 id="comparisons-and-shifts"),
    pytest.param("type F = <T>(x: T) => T\nconst g = <T,>(x: T) => x\nconst h = <T extends object>(x: T) => <p>Don't {import('./features/people/p.js')}</p>",
                 id="tsx-type-parameters"),
    pytest.param("const v = <Select<Option> label='x'>Don't {import('./features/people/q.js')}</Select>", id="tsx-type-arguments"),
    pytest.param("const n = <number>value; import('./features/people/r.js')", id="ts-type-assertion"),
    pytest.param("export default <p>Don't {import('./features/people/s.js')}</p>", id="export-default-jsx"),
    pytest.param("const t = `${/'/.test(s)}`; import('./features/people/t.js')", id="regex-in-template-hole"),
    pytest.param("module.exports = { ...require('./features/people/u.js') }", id="spread-require"),
    pytest.param("const url = 'https://example.com/*'\nconst re = /['\"`]\\/\\*/g\nconst half = total / 2 / 3\n"
                 "const t = `a ${ { b: '}' }.b } c`\nimport { P } from './features/people/plans.js'", id="string-regex-division-template"),
    # 옛 읽개가 끝까지 못 읽거나 닫히지 않는다고 알리던 파일
    pytest.param("const v = <div>Don't {import('./features/people/a.js')}\n", id="jsx-never-closed"),
    pytest.param("const a = 1\nconst v = <div>x</span>\nimport y from './features/people/y.js'\n", id="jsx-wrong-closing-tag"),
    pytest.param("const v = <p>a < b</p>\nimport y from './features/people/y.js'\n", id="jsx-text-lt"),
    pytest.param("/* never closed\nimport { P } from './features/people/plans.js'\n", id="block-comment-never-closed"),
    pytest.param("const t = `never closed ${x}\nimport { x } from './features/people/x.js'\n", id="template-never-closed"),
    pytest.param(_DEEP, id="jsx-3000-deep"),
    pytest.param(_TYPE_PARAMETERS, id="tsx-2000-type-parameters"),
    pytest.param("const v = <p>Rock'./ is a path</p>{import('./features/people/x.js')}", id="false-string-ends-on-the-real-quote"),
    # 실행될 때의 값으로 푼다 — 이스케이프 · 줄 잇기 · 퍼센트 인코딩 · 역빗금 · 대소문자 · 마디 끝의 점 · 질의
    pytest.param("import('./features/peo\\u0070le/x.js')", id="unicode-escape"),
    pytest.param("import('./features/peo\\u{70}le/x.js')", id="unicode-code-point-escape"),
    pytest.param("import('./features/peo\\x70le/x.js')", id="hex-escape"),
    pytest.param("import('./features/peo\\\nple/x.js')", id="line-continuation"),
    pytest.param("import('./features/peo%70le/x.js')", id="percent-encoding"),
    pytest.param("import('.\\\\features\\\\people\\\\x.js')", id="backslashes"),
    pytest.param("import('./features/People/x.js')", id="case"),
    pytest.param("import('./features/people./x.js')", id="trailing-dot"),
    pytest.param("import raw from './features/people/x.svg?raw'\nimport('./features/people?url')", id="query"),
    # 부르는 꼴 — Vite 뿌리 · 절대 경로 · 주소 · 글롭 · 템플릿 · URL · 이름을 이스케이프한 require · 괄호 · 세 빗금 지시문
    pytest.param("import x from '/src/features/people/x.js'", id="vite-root"),
    pytest.param("import x from '/@fs/C:/repo/frontend/src/features/people/x.js'", id="vite-fs"),
    pytest.param("import x from 'file:///C:/repo/frontend/src/features/people/x.js'", id="file-url"),
    pytest.param("import.meta.glob('./features/@(people|admin)/*.jsx')", id="extglob-names-the-folder"),
    pytest.param("import.meta.glob('./*/people/*.jsx')", id="glob-wildcard-above-the-name"),
    pytest.param("import.meta.glob('/src/**/people/*.jsx')", id="vite-root-glob"),
    pytest.param("import(`./features/people/${name}.jsx`)", id="template-with-hole"),
    pytest.param("new URL('./features/people/w.js', import.meta.url)", id="new-url"),
    pytest.param("requir\\u0065('./features/people/x.js')", id="escaped-require"),
    pytest.param("import((('./features/people/x.js')))", id="parenthesized"),
    pytest.param("/// <reference path=\"./features/people/types.d.ts\" />", id="triple-slash-reference"),
])
def test_no_code_around_an_import_can_hide_it(source):
    """따옴표마다 따로 읽으니 앞의 무엇도 뒤의 경로 글자를 가리지 못한다 — 문법을 어떻게 읽든 그 import 는 걸린다."""
    assert _folders(source) == {"people"}


@pytest.mark.parametrize("source", [
    pytest.param("// import y from './features/people/g.js'\n/* require('./features/people/h.js') */", id="commented-out"),
    pytest.param("const s = \"import z from './features/people/i.js'\"; const t = `from './features/people/j.js'`", id="string-example"),
    pytest.param("x.from('./features/people/k.js'); y.import('./features/people/l.js'); z?.require('./features/people/m.js')",
                 id="property-calls"),
    pytest.param("const r = /from '.\\/features\\/people\\/n.js'/", id="regex"),
    pytest.param("const v = <p title=\"import('./features/people/l.js')\">import m from './features/people/m.js'</p>", id="jsx-text"),
    pytest.param("/** @type {import('./features/people/personText.js').Person} */", id="jsdoc-type"),
])
def test_a_quoted_mention_counts_too(source):
    """오탐이다 — 그 따옴표가 글자를 여는지 묻지 않는 대가다. 따옴표 없이 적거나 허용 목록에 까닭을 단 줄로 푼다."""
    assert _folders(source) == {"people"}


@pytest.mark.parametrize("source", [
    pytest.param("import a from './features/peoplex/a.js'\nimport b from './features/planner/b.js'", id="similar-folders"),
    pytest.param("import a from './features/people.js'\nimport b from './features/plan.json'", id="files-named-like-the-folder"),
    pytest.param("import people from 'people'\nimport plan from '@scope/plan/x.js'", id="packages"),
    pytest.param("import c from 'https://example.com/features/people/c.js'", id="url"),
    pytest.param("// copied from the people page under features/people", id="unquoted"),
    pytest.param("const tabs = import.meta.glob('./features/*/tab.jsx')", id="wildcard-glob-picks"),
    pytest.param("const load = (name) => import(`./features/${name}/index.js`)", id="template-picks"),
    pytest.param("const later = (name) => import('./features/' + name + '/index.js')", id="built-by-an-expression"),
    pytest.param("const page = (name) => import(`./${name}.jsx`)", id="template-one-level"),
    pytest.param("const load = (people) => import(`./features/${people}/index.js`)", id="template-hole-is-not-a-name"),
    pytest.param("fetch('/people?active=1'); fetch(`/plan?from=${day}`)", id="short-root-path-with-a-query"),
])
def test_a_path_that_does_not_name_a_private_folder_does_not_count(source):
    """비슷한 이름 · 꾸러미 · 주소 · 따옴표 없는 글은 그 폴더가 아니고, 이름 자리가 와일드카드 · 구멍 · 식인 import 는 있는 것을 고르는 확장 자리다."""
    assert _folders(source) == set()


def test_the_reviewed_repros_fail_the_check(tmp_path, capsys):
    """리뷰 세 번의 재현을 실제 명령으로 — 옛 검사는 셋 다 `import boundaries OK` 와 종료 코드 0 이었다."""
    _tree(tmp_path, {"frontend/src/core.jsx": "if (enabled) <div>Don't {import('./features/people/x.js')}</div>\n",
                     "frontend/src/components/Demo.jsx": ("export const view = <div>Don't <button onClick={() => "
                                                          "import('../features/people/personText.js')}>Load</button></div>\n"),
                     "frontend/src/lib/annotated.js": "import { PLANS } from /* c */ '../features/plan/plans.js'\n"})
    assert boundaries.main(["--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    for line in ("frontend/src/core.jsx -> frontend/src/features/people", "frontend/src/components/Demo.jsx -> frontend/src/features/people",
                 "frontend/src/lib/annotated.js -> frontend/src/features/plan"):
        assert f"error: core imports a private module: {line}" in out
    assert "quoted path on line 1 of frontend/src/core.jsx" in out


def test_an_allowlist_line_with_a_reason_lets_a_mention_through_and_keeps_its_reason(tmp_path, capsys):
    _tree(tmp_path, {"frontend/src/lib/help.js": "export const tip = 1\n// the members screen lives in '../features/people/MembersSettings.jsx'\n"})
    assert boundaries.main(["--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "error: core imports a private module: frontend/src/lib/help.js -> frontend/src/features/people" in out
    assert "quoted path on line 2 of frontend/src/lib/help.js" in out and "write it without quotes" in out

    allowlist = tmp_path / boundaries.ALLOWLIST_NAME
    allowlist.parent.mkdir(parents=True, exist_ok=True)
    allowlist.write_text("frontend/src/lib/help.js -> frontend/src/features/people  # a comment names the screen, not an import\n",
                         encoding="utf-8")
    assert boundaries.main(["--root", str(tmp_path)]) == 0
    assert "import boundaries OK" in capsys.readouterr().out

    assert boundaries.main(["--root", str(tmp_path), "--write-allowlist"]) == 0
    assert allowlist.read_text(encoding="utf-8").splitlines()[-1] == (
        "frontend/src/lib/help.js -> frontend/src/features/people  # a comment names the screen, not an import")


def test_a_python_file_that_names_a_private_module_but_does_not_parse_is_an_error(tmp_path):
    files = _tree(tmp_path, {"backend/broken.py": "from backend import people\ndef (:\n", "backend/odd.py": "def (:\n"})
    edges, problems = boundaries.collect(tmp_path, files)
    assert edges == set()
    assert len(problems) == 1 and problems[0].startswith("backend/broken.py: cannot parse")


@pytest.mark.parametrize(("rel", "word", "expected"), [
    ("tests/model/test_people_store.py", "people", True),
    ("tests/memory/test_memory_shared_boundary.py", "memory_shared", True),
    ("frontend/tests/members-plan.spec.js", "plan", True),
    ("desktop/test/plan.test.mjs", "plan", True),
    ("tests/model/test_planner.py", "plan", False),
    ("tests/model/test_shared_memory.py", "memory_shared", False),
    ("backend/people_view.py", "people", False),                       # 시험 폴더가 아니다
    ("tests/model/test_account.py", "people", False),
])
def test_only_a_test_named_after_the_private_module_is_exempt(rel, word, expected):
    assert boundaries.is_test_of(rel, word) is expected


def test_main_passes_with_the_allowlist_and_fails_on_a_new_import(tmp_path, capsys):
    _tree(tmp_path, {"backend/core.py": "from backend import people\n", "backend/people.py": "",
                     "frontend/src/App.jsx": "import x from './features/plan/plans.js'\n"})
    allowlist = tmp_path / boundaries.ALLOWLIST_NAME
    assert boundaries.main(["--root", str(tmp_path), "--write-allowlist"]) == 0
    text = allowlist.read_bytes().decode("utf-8")
    assert "\r" not in text and text.startswith("# ")
    assert text.splitlines()[-2:] == ["backend/core.py -> backend.people", "frontend/src/App.jsx -> frontend/src/features/plan"]
    capsys.readouterr()

    assert boundaries.main(["--root", str(tmp_path)]) == 0
    assert "import boundaries OK" in capsys.readouterr().out

    (tmp_path / "backend" / "more.py").write_text("from backend.tenancy_orgs import OrgStore\n", encoding="utf-8")
    assert boundaries.main(["--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "error: core imports a private module: backend/more.py -> backend.tenancy_orgs" in out
    assert "backend/core.py" not in out


def test_a_stale_allowlist_line_is_only_a_note(tmp_path, capsys):
    _tree(tmp_path, {"backend/core.py": "from backend import storage\n"})
    allowlist = tmp_path / "allow.txt"
    allowlist.write_text("# 지난 간선\nbackend/core.py -> backend.people\n", encoding="utf-8")
    assert boundaries.main(["--root", str(tmp_path), "--allowlist", str(allowlist)]) == 0
    assert "note: allowlisted import no longer exists, remove its line: backend/core.py -> backend.people" in capsys.readouterr().out


def test_a_malformed_allowlist_stops_the_check(tmp_path, capsys):
    _tree(tmp_path, {"backend/core.py": "from backend import storage\n"})
    allowlist = tmp_path / "allow.txt"
    allowlist.write_text("backend/core.py backend.people\n", encoding="utf-8")
    assert boundaries.main(["--root", str(tmp_path), "--allowlist", str(allowlist)]) == 2
    assert "expected '<file> -> <private module>'" in capsys.readouterr().out


# ── 선택 꾸러미(MCP · Del)와 매니페스트(D663) ─────────────────────────────────
OPTIONAL = {
    "backend/core_mcp_top.py": "from backend.mcp import registry\n",
    "backend/core_mcp_late.py": "def later():\n    from backend.mcp import registry\n    return registry\n",
    "backend/core_del_top.py": "from backend import platform_agents, storage\n",
    "backend/core_del_class.py": "class Holder:\n    from backend import del_quota\n",
    "backend/core_oauth_if.py": "import os\nif os.name == 'nt':\n    from backend import mcp_oauth\n",
    "backend/core_not_del.py": "from backend import platform_other, model_catalog\n",          # 목록에 없는 `platform_` 이름은 Del 몫이 아니다
    "backend/mcp/registry.py": "from backend import people\n",                                        # 선택 꾸러미 자신은 재지 않는다
    "tests/model/test_mcp_registry.py": "from backend.mcp import registry\n",                           # 그 꾸러미의 낱말을 단 시험
    "tests/model/test_core.py": "import backend.platform_skills as skills\n",
}
OPTIONAL_EDGES = {
    ("backend/core_mcp_top.py", "backend.mcp"),
    ("backend/core_del_top.py", "backend.platform_agents"),
    ("backend/core_del_class.py", "backend.del_quota"),
    ("backend/core_oauth_if.py", "backend.mcp_oauth"),
    ("tests/model/test_core.py", "backend.platform_skills"),
}


def test_an_optional_module_is_an_edge_only_when_imported_at_module_level(tmp_path):
    """MCP · Del 은 공개판에 없지만 코어가 "없으면 그 기능이 없다" 로 받는다 - 함수 안의 늦은 import 는 설계된 길이고, import 때 도는 자리(모듈 · 클래스 몸 ·
    `if`)의 import 만 공개판을 넘어뜨린다."""
    edges, problems = boundaries.collect(tmp_path, _tree(tmp_path, OPTIONAL))
    assert problems == []
    assert {(e.importer, e.target) for e in edges} == OPTIONAL_EDGES


OM = "from backend import optional_modules\n"
ENTRIES = {
    # 묻지 않고 부르는 입구 - 공개판에서 부르면 `ModuleNotFoundError` 다(R4 의 MCP 설정 라우트 · `nabla mcp`)
    "backend/route_bare.py": "@router.get('/mcp/servers')\ndef listing():\n    from backend.mcp import registry\n    return registry.list_servers()\n",
    "backend/route_async.py": "@app.post('/x')\nasync def handler():\n    import backend.del_quota as quota\n    return quota\n",
    "backend/cli_bare.py": ("def _cmd(args):\n    from backend.mcp.call_cli import command\n    return command.run(args)\n\n"
                            "def add(sub):\n    sub.add_parser('x').set_defaults(fn=_cmd)\n"),
    "backend/route_late_ask.py": (OM + "@router.get('/y')\ndef late():\n    from backend.mcp import registry\n"
                                  "    if not optional_modules.present('backend.mcp'):\n        return None\n    return registry\n"),
    # 묻는 것처럼 보이지만 그 꾸러미를 묻지 않는 입구(R4 재검) - 몸 어딘가에서 present 를 부르는 아무 함수(`harness.validate` 꼴), 다른 꾸러미를 묻는
    # present, 값을 버린 present, 참 · 거짓 도우미를 분기 밖에서 부른 것, 이 파일에 묶이지 않은 이름의 present
    "backend/harness_like.py": (OM + "def validate(spec):\n    if spec.get('mcp') and not optional_modules.present('backend.mcp.registry'):\n"
                                "        raise ValueError('no')\n    return spec\n"),
    "backend/route_any_helper.py": ("from backend import harness_like\n@router.post('/v')\ndef v(spec: dict):\n    harness_like.validate(spec)\n"
                                    "    from backend.mcp import registry\n    return registry\n"),
    "backend/route_other_unit.py": (OM + "@router.get('/o')\ndef o():\n    if not optional_modules.present('backend.del_quota'):\n        return None\n"
                                    "    from backend.mcp import registry\n    return registry\n"),
    "backend/route_discarded.py": (OM + "@router.get('/d')\ndef d():\n    optional_modules.present('backend.mcp')\n"
                                   "    from backend.mcp import registry\n    return registry\n"),
    "backend/cli_ignored.py": ("from backend import bridge\ndef run(args):\n    bridge.bridge_missing('x')\n    from backend.task_delegation import DelegationError\n"
                               "    return 0\n\ndef add(p):\n    p.set_defaults(fn=run)\n"),
    "backend/route_unbound.py": ("@router.get('/u')\ndef u():\n    if not optional_modules.present('backend.mcp'):\n        return None\n"
                                 "    from backend.mcp import registry\n    return registry\n"),
    # 물음이 import 를 지배하지 않는 입구(R4 재검 둘째, census probe_g) - 경고만 찍고 import, `if present: pass` 뒤, 거꾸로 묻고 떠남, `else` 가지,
    # `True or present`, present 를 그대로 돌려주는 도우미를 뒤집어 쓴 것, 밖의 반복으로 빠지는 break, assert
    "backend/route_noexit.py": (OM + "@router.get('/ne')\ndef ne():\n    if not optional_modules.present('backend.mcp.registry'):\n"
                                "        print('missing')\n    from backend.mcp import registry\n    return registry\n"),
    "backend/route_pass.py": (OM + "@router.get('/p')\ndef p():\n    if optional_modules.present('backend.mcp.registry'):\n        pass\n"
                              "    from backend.mcp import registry\n    return registry\n"),
    "backend/route_wrong_polarity.py": (OM + "@router.get('/wp')\ndef wp():\n    if optional_modules.present('backend.mcp'):\n        return None\n"
                                        "    from backend.mcp import registry\n    return registry\n"),
    "backend/route_else.py": (OM + "@router.get('/e')\ndef e():\n    if optional_modules.present('backend.mcp.registry'):\n        return 1\n"
                              "    else:\n        from backend.mcp import registry\n        return registry\n"),
    "backend/route_or.py": (OM + "@router.get('/or')\ndef o():\n    if True or optional_modules.present('backend.mcp.registry'):\n"
                            "        from backend.mcp import registry\n        return registry\n"),
    "backend/helper_here.py": OM + "def mcp_here():\n    return optional_modules.present('backend.mcp.registry')\n",
    "backend/route_helper_inverted.py": ("from backend import helper_here\n@router.get('/hi')\ndef hi():\n    if not helper_here.mcp_here():\n"
                                         "        from backend.mcp import registry\n        return registry\n    return 0\n"),
    "backend/route_break.py": (OM + "@router.get('/br')\ndef br(items):\n    for item in items:\n"
                               "        if not optional_modules.present('backend.mcp'):\n            break\n    from backend.mcp import registry\n    return registry\n"),
    "backend/route_assert.py": (OM + "@router.get('/as')\ndef a():\n    assert optional_modules.present('backend.mcp')\n"
                                "    from backend.mcp import registry\n    return registry\n"),
    # 물음처럼 보이지만 아무것도 보장하지 않는 입구(R4 재검 셋째, 독립 검토) - `await` 없이 부른 async 도우미(코루틴만 생긴다 · 늘 참이다), 생성기
    # 도우미, 입구 · 모듈 안에서 다시 묶은 present 와 매개변수로 가린 optional_modules, 이름 import(`importlib.import_module` · `__import__`)
    "backend/helper_async.py": (OM + "async def mcp_missing():\n    if not optional_modules.present('backend.mcp'):\n        raise ValueError('no')\n\n"
                                "async def mcp_here():\n    return optional_modules.present('backend.mcp')\n\n"
                                "def mcp_gen():\n    if not optional_modules.present('backend.mcp'):\n        raise ValueError('no')\n    yield 1\n"),
    "backend/route_async_noawait.py": ("from backend import helper_async\n@router.get('/an')\nasync def an():\n    helper_async.mcp_missing()\n"
                                       "    from backend.mcp import registry\n    return registry\n"),
    "backend/route_async_cond.py": ("from backend import helper_async\n@router.get('/ac')\nasync def ac():\n    if helper_async.mcp_here():\n"
                                    "        from backend.mcp import registry\n        return registry\n    return None\n"),
    "backend/route_generator.py": ("from backend import helper_async\n@router.get('/ge')\ndef ge():\n    helper_async.mcp_gen()\n"
                                   "    from backend.mcp import registry\n    return registry\n"),
    "backend/route_shadow.py": ("from backend.optional_modules import present\n@router.get('/sh')\ndef sh():\n    present = lambda m: True\n"
                                "    if not present('backend.mcp'):\n        return None\n    from backend.mcp import registry\n    return registry\n"),
    "backend/route_shadow_param.py": (OM + "@router.get('/sp')\ndef sp(optional_modules):\n    if not optional_modules.present('backend.mcp'):\n"
                                      "        return None\n    from backend.mcp import registry\n    return registry\n"),
    "backend/route_shadow_module.py": ("from backend.optional_modules import present\npresent = lambda m: True\n@router.get('/sm')\ndef sm():\n"
                                       "    if not present('backend.mcp'):\n        return None\n    from backend.mcp import registry\n    return registry\n"),
    "backend/route_importlib.py": "import importlib\n@router.get('/il')\ndef il():\n    return importlib.import_module('backend.mcp.registry')\n",
    "backend/route_dunder.py": "@router.get('/du')\ndef du():\n    return __import__('backend.mcp.registry')\n",
    "backend/route_importlib_or.py": (OM + "from importlib import import_module\n@router.get('/ir')\ndef ir():\n"
                                      "    return optional_modules.present('backend.mcp') or import_module('backend.mcp.registry')\n"),
    # 먼저 묻는 입구 - 분기의 조건에서 그 꾸러미를 present 로(글자 · 모듈 상수), 같은 파일의 도우미로, 다른 파일의 도우미로(그 모듈의 그 함수로
    # 푼다), 또는 import 오류를 받는 try 안에서. 조건이 묶음이어도 꼴이 보장하면 센다 - `present and …` 의 참 가지, `… or not present` 가 떠난 뒤,
    # 떠난 물음 뒤의 반복 안, present 를 그대로 돌려주는 도우미의 참 가지
    "backend/route_compound_ok.py": (OM + "@router.get('/ca')\ndef ca(flag):\n    if optional_modules.present('backend.mcp') and flag:\n"
                                     "        from backend.mcp import registry\n        return registry\n    return None\n\n"
                                     "@router.get('/cb')\ndef cb(flag):\n    if flag or not optional_modules.present('backend.mcp'):\n        raise ValueError('no')\n"
                                     "    from backend.mcp import registry\n    return registry\n\n"
                                     "@router.get('/cc')\ndef cc():\n    if not optional_modules.present('backend.mcp'):\n        return None\n"
                                     "    for item in range(2):\n        from backend.mcp import registry\n    return registry\n"),
    "backend/route_helper_direct.py": ("from backend import helper_here\n@router.get('/hd')\ndef hd():\n    if helper_here.mcp_here():\n"
                                       "        from backend.mcp import registry\n        return registry\n    return 0\n"),
    "backend/route_asks.py": (OM + "@router.get('/a')\ndef asks():\n    if not optional_modules.present('backend.mcp.registry'):\n"
                              "        raise HTTPException(404, 'no')\n    from backend.mcp import groups\n    return groups\n\n"
                              "def mcp_missing():\n    if not optional_modules.present('backend.mcp'):\n        raise HTTPException(404, 'no')\n\n"
                              "@router.delete('/b')\ndef helper():\n    mcp_missing()\n    from backend.mcp import registry\n    return registry\n"),
    "backend/bridge.py": (OM + "BRIDGE = 'backend.task_delegation'\n\ndef bridge_missing(name):\n    '''묻는다.'''\n"
                          "    if optional_modules.present(BRIDGE):\n        return False\n    print(name)\n    return True\n"),
    "backend/cli_asks.py": ("from backend import bridge\ndef run(args):\n    if bridge.bridge_missing('x'):\n        return 2\n"
                            "    from backend.task_delegation import DelegationError\n    return 0\n\ndef add(p):\n    p.set_defaults(fn=run)\n"),
    "backend/cli_constant.py": ("from backend.optional_modules import present\nfrom backend.bridge import BRIDGE\ndef run(args):\n"
                                "    if not present(BRIDGE):\n        return 2\n    from backend.task_delegation import DelegationError\n    return 0\n\n"
                                "def add(p):\n    p.set_defaults(fn=run)\n"),
    "backend/route_try.py": ("@router.get('/c')\ndef tries():\n    try:\n        from backend.mcp import registry\n    except ModuleNotFoundError:\n"
                             "        return None\n    return registry\n"),
    # 이름 import 도 같은 규칙으로 센다 - 떠난 물음 뒤, 조건식의 참 가지, `present and …`
    "backend/route_importlib_ok.py": (OM + "import importlib\n@router.get('/io')\ndef io():\n    if not optional_modules.present('backend.mcp'):\n"
                                      "        return None\n    return importlib.import_module('backend.mcp.registry')\n\n"
                                      "@router.get('/ie')\ndef ie():\n    return importlib.import_module('backend.mcp.registry') if optional_modules.present('backend.mcp') else None\n\n"
                                      "@router.get('/ia')\ndef ia():\n    return optional_modules.present('backend.mcp') and importlib.import_module('backend.mcp.registry')\n"),
    # 입구가 아닌 함수의 늦은 import 는 예전처럼 세지 않는다
    "backend/helper_late.py": "def helper():\n    from backend.mcp import registry\n    return registry\n",
    # 입구 안에서 연 함수가 importlib 를 별칭으로 들여와 그 꾸러미를 부른다(R7-C W2) - 입구의 몸으로 내려가 보는 검사는 그 안쪽 함수의 import 가
    # 묶은 별칭도 알아야 한다. 이름을 입구의 범위로만 좁힌 판(R6-C 12 의 시도, 되돌렸다)은 이 간선을 놓쳤다
    "backend/route_nested_dynamic.py": ("@router.get('/nd')\ndef nd():\n    def load():\n        import importlib as il\n"
                                        "        return il.import_module('backend.mcp.registry')\n    return load()\n"),
}
ENTRY_EDGES = {("backend/route_bare.py", "backend.mcp"), ("backend/route_async.py", "backend.del_quota"), ("backend/cli_bare.py", "backend.mcp"),
               ("backend/route_late_ask.py", "backend.mcp"), ("backend/route_any_helper.py", "backend.mcp"),
               ("backend/route_other_unit.py", "backend.mcp"), ("backend/route_discarded.py", "backend.mcp"),
               ("backend/cli_ignored.py", "backend.task_delegation"), ("backend/route_unbound.py", "backend.mcp"),
               ("backend/route_noexit.py", "backend.mcp"), ("backend/route_pass.py", "backend.mcp"), ("backend/route_wrong_polarity.py", "backend.mcp"),
               ("backend/route_else.py", "backend.mcp"), ("backend/route_or.py", "backend.mcp"), ("backend/route_helper_inverted.py", "backend.mcp"),
               ("backend/route_break.py", "backend.mcp"), ("backend/route_assert.py", "backend.mcp"),
               ("backend/route_async_noawait.py", "backend.mcp"), ("backend/route_async_cond.py", "backend.mcp"), ("backend/route_generator.py", "backend.mcp"),
               ("backend/route_shadow.py", "backend.mcp"), ("backend/route_shadow_param.py", "backend.mcp"), ("backend/route_shadow_module.py", "backend.mcp"),
               ("backend/route_importlib.py", "backend.mcp"), ("backend/route_dunder.py", "backend.mcp"), ("backend/route_importlib_or.py", "backend.mcp"),
               ("backend/route_nested_dynamic.py", "backend.mcp")}


def test_an_entry_point_must_ask_before_it_imports_an_optional_module_lazily(tmp_path):
    """R4: 공개판이 싣는 라우트 처리기 · CLI 명령이 MCP · Del 을 묻지 않고 늦게 부르면 간선이다 - core-alone 시험은 그 입구를 부르지 않아 놓쳤다.
    묻는 것은 import 보다 앞에서 **그 꾸러미를** 묻는 것이다(R4 재검): 분기 조건의 `optional_modules.present(<그 꾸러미>)`, 도우미 꼴의 함수(첫 문장이
    그 물음인 것)를 그 모듈의 그 함수로 푼 부름, 또는 import 오류를 받는 `try`. 아무 함수 · 다른 꾸러미 · 버린 값은 묻지 않은 것이다.
    R4 재검 둘째: 물음은 import 를 지배해야 센다 - 참 가지 안이거나, 없을 때의 가지가 return · raise 로 떠난 뒤다. 앞줄에 적기만 한 물음(경고만 찍기 ·
    `pass` · 거꾸로 · `else` · `True or` · 뒤집은 도우미 · break · assert)은 묻지 않은 것이다."""
    edges, problems = boundaries.collect(tmp_path, _tree(tmp_path, ENTRIES))
    assert problems == []
    assert {(e.importer, e.target) for e in edges} == ENTRY_EDGES


def test_the_repository_helpers_are_the_ones_that_only_ask():
    """레포에서 도우미로 치는 함수는 첫 문장이 그 꾸러미를 묻는 것뿐이다 - 예전에는 몸 어딘가에서 present 를 부르는 함수 이름 33개(call · validate ·
    get_settings · create_app …)가 레포 전체에서 묻는 것으로 통했다."""
    guards = boundaries.collect_guards(REPO_ROOT, boundaries.checked_files(REPO_ROOT))
    assert {"backend.cli.mcp_missing", "backend.settings_api.mcp_missing", "backend.chat_cli.bridge_missing"} <= set(guards.helpers)
    # 참을 돌려주면 없다(거짓이면 있다) - 부르는 쪽은 참 가지에서 떠나야 그 뒤가 있을 때만 닿는다
    assert guards.helpers["backend.chat_cli.bridge_missing"] == boundaries.Guard(frozenset({("backend.task_delegation", False)}),
                                                                                 frozenset({("backend.task_delegation", True)}))
    # 없으면 raise - 돌아왔으면 무엇을 돌려주든 있다
    assert guards.helpers["backend.settings_api.mcp_missing"] == boundaries.Guard(frozenset({("backend.mcp", True)}), frozenset({("backend.mcp", True)}))
    assert guards.helpers["backend.harness._mcp_present"] == boundaries.Guard(frozenset({("backend.mcp", True)}), frozenset({("backend.mcp", False)}))
    assert not {"validate", "call", "create_app", "get_settings", "put_settings"} & {name.rsplit(".", 1)[1] for name in guards.helpers}


def test_the_del_and_design_plan_folders_are_private_frontend_folders(tmp_path):
    files = {"frontend/src/App.jsx": "import Card from './features/design-plan/Card.jsx'\nimport D from './features/del/Del.jsx'\n",
             "frontend/src/features/del/Del.jsx": "import x from '../people/x.js'\n"}            # 비공개 폴더 자신은 재지 않는다
    edges, _ = boundaries.collect(tmp_path, _tree(tmp_path, files))
    assert {(e.importer, e.target) for e in edges} == {("frontend/src/App.jsx", "frontend/src/features/design-plan"),
                                                      ("frontend/src/App.jsx", "frontend/src/features/del")}


def _manifest() -> tuple[list[str], set[str]]:
    if not (REPO_ROOT / "scripts" / "oss_manifest.json").is_file() or not (REPO_ROOT / "scripts" / "export_oss.py").is_file():
        pytest.skip("the export manifest and its tool are dev-only files (not in the open-source tree)")
    from scripts import export_oss

    manifest = export_oss.Manifest.load(REPO_ROOT / "scripts" / "oss_manifest.json")
    tracked = boundaries.tracked_files(REPO_ROOT)
    return tracked, set(manifest.export_map(tracked).values())


def test_every_optional_and_private_module_is_withheld_by_the_manifest():
    """`PY_PRIVATE` · `PY_OPTIONAL` · `JS_PRIVATE` 가 가리키는 파일은 하나도 공개판에 가지 않는다 - 내보내는 모듈을 비공개로 적으면 이 검사가 코어의 import 를
    까닭 없이 막는다. 꼴마다 가리키는 파일이 하나는 있다(낡은 꼴이 없다)."""
    tracked, exported = _manifest()
    backend_py = [rel for rel in tracked if rel.startswith("backend/") and rel.endswith(".py")]
    covered = [rel for rel in backend_py if boundaries.py_private(boundaries.module_name(rel))]
    covered += [rel for rel in tracked if any(rel.startswith(folder + "/") for folder, _ in boundaries.JS_PRIVATE)]
    assert covered and sorted(set(covered) & exported) == []
    for pattern, _ in boundaries.PY_PRIVATE + boundaries.PY_OPTIONAL:
        assert any(boundaries.py_private(boundaries.module_name(rel)) and pattern.fullmatch(boundaries.py_private(boundaries.module_name(rel))[0])
                   for rel in backend_py), pattern.pattern
    for folder, _ in boundaries.JS_PRIVATE:
        assert any(rel.startswith(folder + "/") for rel in tracked), folder


def test_the_withheld_mcp_and_del_modules_are_all_optional():
    """매니페스트가 MCP · Del 몫으로 빼는 백엔드 모듈은 모두 `PY_OPTIONAL` 이다 - 빠뜨리면 코어가 그것을 모듈 맨 위에서 불러도 dev 의 검사가 모른다."""
    tracked, exported = _manifest()
    withheld = [rel for rel in tracked if rel.startswith("backend/") and rel.endswith(".py") and rel not in exported]
    mcp_or_del = [rel for rel in withheld if rel.startswith(("backend/mcp/", "backend/mcp_oauth", "backend/del_"))
                  or (rel.startswith("backend/platform_") and rel.count("/") == 1)]
    assert mcp_or_del
    missing = [rel for rel in mcp_or_del if not (boundaries.py_private(boundaries.module_name(rel))
                                                and boundaries.is_optional(boundaries.py_private(boundaries.module_name(rel))[0]))]
    assert missing == []


def test_every_withheld_backend_module_is_private_or_optional():
    """매니페스트가 공개판에서 빼는 백엔드 모듈은 하나도 빠짐없이 `PY_PRIVATE` 나 `PY_OPTIONAL` 이 가리킨다(D663) - 빠진 모듈을 코어가 모듈 맨 위에서
    부르면 dev 의 경계 검사도 core-alone 잡도 모른 채 공개판이 import 에서 넘어진다(MCP 위임 다리 `task_delegation` · 기억의 `mcp_tools` · Hermes 의 `mcp` 가
    그렇게 빠져 있었다). 경로 꼴로 고르지 않고 매니페스트가 내보내지 않는 `backend/**/*.py` 전부를 잰다."""
    tracked, exported = _manifest()
    withheld = [rel for rel in tracked if rel.startswith("backend/") and rel.endswith(".py") and rel not in exported]
    assert withheld
    assert [rel for rel in withheld if not boundaries.py_private(boundaries.module_name(rel))] == []


def test_the_core_alone_plugin_blocks_every_withheld_optional_module():
    """core-alone 플러그인(`tests/_core_alone.py`)의 `BLOCKED` 가 매니페스트가 빼는 선택 꾸러미 모듈을 모두 막는다 - 막는 이름(또는 그 부모 꾸러미)이 없으면
    dev 의 core-alone 이 그 모듈을 그대로 읽어 공개판의 늦은 import 실패를 모른다."""
    import ast

    tracked, exported = _manifest()
    tree = ast.parse((REPO_ROOT / "tests" / "_core_alone.py").read_text(encoding="utf-8"))
    blocked = next(set(ast.literal_eval(node.value)) for node in tree.body
                   if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "BLOCKED" for t in node.targets))
    optional = {boundaries.module_name(rel) for rel in tracked if rel.startswith("backend/") and rel.endswith(".py") and rel not in exported
                and boundaries.py_private(boundaries.module_name(rel)) and boundaries.is_optional(boundaries.py_private(boundaries.module_name(rel))[0])}
    assert optional

    def covered(module: str) -> bool:
        parts = module.split(".")
        return any(".".join(parts[:end]) in blocked for end in range(1, len(parts) + 1))

    assert sorted(m for m in optional if not covered(m)) == []


def test_files_the_manifest_withholds_are_not_checked(tmp_path):
    """dev 체크아웃에서는 공개판에 가는 파일만 잰다(C2-20) - 빠지는 팀 시험이 팀 모듈을 불러도 공개판은 서므로 허용 목록이 필요 없다. 매니페스트가 없는 트리는 전부 잰다."""
    import json

    if not Path(boundaries.__file__).with_name("export_oss.py").is_file():
        pytest.skip("the export tool is a dev-only file - without it the check reads every file (the open-source tree has no manifest)")
    files = {"backend/core.py": "from backend import people\n", "tests/test_team.py": "from backend import people\n"}
    _tree(tmp_path, files)
    assert boundaries.checked_files(tmp_path) == sorted(files)                          # 매니페스트가 없다 - 전부
    (tmp_path / "scripts").mkdir()
    rules = [{"glob": "tests/test_team.py", "class": "pro_test", "why": "team test"},
             {"glob": "backend/**", "class": "open", "why": "core"}, {"glob": "scripts/**", "class": "dev_only", "why": "tools"}]
    (tmp_path / "scripts" / "oss_manifest.json").write_text(json.dumps({"schema": 1, "rules": rules}), encoding="utf-8")
    assert boundaries.checked_files(tmp_path) == ["backend/core.py"]
    (tmp_path / "scripts" / "oss_manifest.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="cannot read scripts/oss_manifest.json"):
        boundaries.checked_files(tmp_path)


def test_the_allowlist_is_empty_now_that_withheld_files_are_skipped():
    """C2-20 의 끝 - 남은 간선이던 팀 시험 13개는 공개판에 가지 않는 파일이라 이제 재지 않는다. 공개판에 가는 허용 목록이 내보내지 않는 파일 이름을 싣지 않는다."""
    assert boundaries.read_allowlist(REPO_ROOT / boundaries.ALLOWLIST_NAME) == set()


def test_the_static_import_check_only_excuses_helpers_the_manifest_withholds():
    """`scripts/check_static_imports.py` 의 `WITHHELD_HELPERS` 는 공개판에서 빠진 도우미를 가리킬 때만 셈으로 남긴다(D663) - 적힌 파일은 모두 이 레포에
    추적되고 매니페스트가 내보내지 않는다. 내보내는 모듈을 적으면 공개판에서 그 낡은 import 를 숨기게 된다."""
    from scripts import check_static_imports as static

    tracked, exported = _manifest()
    assert static.WITHHELD_HELPERS
    for dotted, (rel, why) in static.WITHHELD_HELPERS.items():
        assert rel in tracked and rel not in exported and why, (dotted, rel)


# ── A3 최적화 동등성: 메모리 blobs · js_mentions 프리필터 · 문장 AST 순회 ─────
def test_collect_with_in_memory_blobs_matches_disk_collection_exactly(tmp_path):
    """`export_oss.py verify --light` 가 디스크를 다시 훑지 않고 넘기는 `blobs` 경로는 디스크 읽기 경로와 간선 · 오류가 완전히 같다."""
    combined = {
        **PYTHON,
        **JAVASCRIPT,
        **OPTIONAL,
        **ENTRIES,
        "backend/broken.py": "from backend import people\ndef (:\n",
        "backend/odd.py": "def (:\n",
    }
    files = _tree(tmp_path, combined)
    blobs = {rel: (tmp_path / rel).read_bytes() for rel in files}
    disk_edges, disk_problems = boundaries.collect(tmp_path, files)
    mem_edges, mem_problems = boundaries.collect(tmp_path / "does-not-exist", files, blobs=blobs)
    assert mem_edges == disk_edges
    assert mem_problems == disk_problems


def test_js_mentions_prefilter_matches_unprefiltered_scan_on_tricky_inputs():
    """`js_mentions` 의 파일/줄 프리필터는 이스케이프 · 줄 잇기 · 퍼센트 인코딩 · bare CR · 비공개 폴더 안 importer 까지 원본과 완전히 같다."""
    def reference(text: str, importer: str) -> list[tuple[int, str, str]]:
        found = []
        for at, value in boundaries.quoted_values(text):
            for folder, _ in sorted(boundaries.js_private_folders(importer, value)):
                found.append((text.count("\n", 0, at) + 1, value, folder))
        return found

    cases = [
        ("frontend/src/App.jsx", "export const ok = 'hello world'\nconst n = 100 / 2\n"),
        ("frontend/src/App.jsx", "const re = /foo\\bar/\nimport x from './features/peo\\u0070le/x.js'\n"),
        ("frontend/src/App.jsx", "import('./features/peo\\u{70}le/x.js')\nimport('./features/peo\\x70le/x.js')\n"),
        ("frontend/src/App.jsx", "import('./features/peo\\\nple/x.js')\nimport('./features/pl\\\r\nan/y.js')\n"),
        ("frontend/src/App.jsx", "const a = './features/people/a.js'\rconst b = './features/plan/b.js'"),
        ("frontend/src/App.jsx", "const p = '100%'\nimport('./features/peo%70le/x.js')\nimport('.%2ffeatures%2fplan%2fy.js')\n"),
        ("frontend/src/App.jsx", "const v = <div>Don't {import('./features/design-plan/Card.jsx')}</div>\n"),
        ("frontend/src/features/people/a.js", "import './b.js'\nimport './b.js?x=100%'\n"),
        ("frontend/src/lib/clean.js", JAVASCRIPT["frontend/src/lib/clean.js"]),
        ("frontend/src/lib/examples.js", JAVASCRIPT["frontend/src/lib/examples.js"]),
    ]
    for importer, text in cases:
        assert boundaries.js_mentions(text, importer) == reference(text, importer), (importer, text)


def test_statement_walker_matches_ast_walk_for_imports_bindings_and_functions():
    """`_iter_stmts` 는 모든 파이썬 복합 문장(if/for/while/with/try/match/class/def)에서 `ast.walk` 와 같은 import · binding · 함수를 같은 순서로 본다."""
    import ast

    source = (
        "import os as x\n"
        "if True:\n"
        "    import sys as x\n"
        "else:\n"
        "    from pathlib import Path\n"
        "for _ in range(1):\n"
        "    from backend import people\n"
        "else:\n"
        "    import json\n"
        "while False:\n"
        "    import re\n"
        "else:\n"
        "    import math\n"
        "with open('a') as f:\n"
        "    from backend.mcp import registry\n"
        "try:\n"
        "    import a as dup\n"
        "except ImportError:\n"
        "    import b as dup\n"
        "else:\n"
        "    import c as dup\n"
        "finally:\n"
        "    import d as dup\n"
        "match 1:\n"
        "    case 1:\n"
        "        from backend import presence\n"
        "class C:\n"
        "    def m(self):\n"
        "        from backend import del_quota\n"
        "async def af():\n"
        "    import importlib\n"
    )
    tree = ast.parse(source)
    stmt_imports = [n for n in boundaries._iter_stmts(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    walk_imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert stmt_imports == walk_imports
    stmt_fns = [n.name for n in boundaries._iter_stmts(tree) if isinstance(n, boundaries._FUNCTIONS)]
    walk_fns = [n.name for n in ast.walk(tree) if isinstance(n, boundaries._FUNCTIONS)]
    assert stmt_fns == walk_fns
    assert boundaries.bindings(tree, "backend/sample.py")["dup"] == "b"       # `ast.walk` BFS 에서 ExceptHandler 안의 import 가 가장 깊어 마지막이다
