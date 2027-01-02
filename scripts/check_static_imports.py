"""정적 import 해석 검사 - 파일을 옮기거나 이름을 바꾼 뒤 남은 낡은 import · 다시 내보내지 않은 이름 · 낡은 문자열 표적을 잡는다.

    python scripts/check_static_imports.py [--repo <경로>] [--json]

표준 라이브러리만 쓰고 저장소의 코드는 import 하지 않는다(의존성을 깔지 않은 러너에서 돈다). ruff 는 모듈 사이의 import 를 풀지 못하고
`dev` 로 가는 PR 의 CI 는 시험 파일 다섯만 import 하므로, 이 검사가 없으면 이동 PR 이 깨뜨린 import 는 출시 PR 의 전체 CI 에서야 드러난다.
잴 뿌리는 `--repo`(기본: 지금 폴더의 `git rev-parse --show-toplevel`)다. 파일이 있는지는 파일 시스템이 아니라 그 뿌리의 `git ls-files`
글자 그대로(대소문자 구분)로 잰다 - Windows 로컬과 리눅스 CI 가 같은 답을 내게 하려는 것이다. 그래서 새 파일은 `git add` 한 뒤에야 보이고,
추적되는데 작업 트리에서 지운 파일은 문제로 찍힌다. 내용은 작업 트리에서 읽는다. 아무것도 쓰지 않는다.

재는 것 다섯:
  1. `backend/` · `tests/` · `scripts/` · `migrations/` · `toolbase/` 의 Python 이 `backend` 나 `toolbase` 를 가리키는 import(절대 · 상대, 함수 안의
     늦은 import 까지)가
     모듈로 풀리고, `from backend.x import name` 의 `name` 이 그 모듈의 최상위 이름(def · class · 대입 · import · 함수 안의 `global`)이거나
     하위 모듈이다. `if TYPE_CHECKING:` 안에서만 묶인 이름은 실행 중에는 없으므로 같은 꼴의 블록 안에 있는 import 만 그 이름을 받는다.
     모듈은 Python 의 PathFinder 처럼 찾는다: sys.path 자리마다 꾸러미 → 모듈 파일 → 이름 공간 조각 차례이고, 앞 자리의 이름 공간 조각은
     뒤 자리의 꾸러미 · 모듈에 지며, 조각만 있으면 모든 자리의 조각을 합친다(`tests/backend/` 같은 자료 폴더가 `backend` 를 가리지 않는다).
     `sys.modules[__name__] = <모듈>` 꼴 shim 은 별칭 대상의 이름과 하위 모듈로 잰다(실행 중에는 대상의 `__path__` 에서 하위 모듈을 찾는다).
  2. 시험 도우미 import: `tests/conftest.py` 가 `tests/` 를 sys.path 에 넣어 맨 이름으로 부르는 `from _paths import ...`(`tests/_*.py`) ·
     `from conftest import ...` · `from hermes_stub import ...`, 몇 시험이 `scripts/` 를 넣고 부르는 `import build_seed`, 그리고
     `from tests.<pkg>.test_x import ...` · `from scripts import ...` · 시험 안의 상대 import 가 풀린다. 맨 이름은 글자만으로 바깥 꾸러미와
     가를 수 없어 이렇게 정한다. 밑줄로 시작하는 이름은 표준 라이브러리나 `KNOWN_EXTERNAL` 이 아니면 꼭 풀려야 한다. 밑줄 없는 저장소 모듈
     이름은 `BARE_REPO_MODULES` 에 적고, 거기 든 이름은 꼭 풀려야 한다(모듈을 옮기거나 지우고 import 를 남기면 잡힌다). 표에 없는 맨 이름이
     지금 저장소 모듈로 풀리면 그것도 문제다(`unlisted_bare_module`) - 표에 더해야 그 모듈의 다음 이름 바꾸기를 잡는다. 표에도 없고
     저장소 모듈로도 풀리지 않는 맨 이름은 바깥 꾸러미로 본다.
  3. 문자열 표적: 다섯 뿌리 Python 의 글자 전체가 `backend.x.y` 나 `backend.x:Y` 꼴인 문자열(시험의 `mock.patch("backend.x.y")` ·
     `monkeypatch.setattr("backend.x.y", ...)`, `backend/` 의 어댑터 표 `"backend.x:Cls"` 와 `-m` 모듈 이름)이 모듈과 그 모듈의 첫 이름으로
     풀린다. 일부러 만든 가짜 이름은 `INTENDED_FAKES` 에 (파일, 글자)와 까닭으로 둔다.
  4. 프런트: `frontend/src` · `frontend/tests` 의 정적 상대 import(`import ... from` · `export ... from` · 부수 효과 import, 여러 줄 꼴과 절 안의
     `//` · `/* */` 주석 포함, 줄 머리나 같은 줄의 `;` · `*/` 뒤에서 시작하는 문)와 `frontend/src` 의 글자 그대로인 `import('./x')` 가 추적
     파일로 풀린다(Vite 처럼 그대로 → 확장자 → 폴더의 `index`). `frontend/src` 의 정적 import 순환은 `MAX_FRONTEND_CYCLES` 개 이하이고 알려진
     순환(`KNOWN_FRONTEND_CYCLE`, FE-STRUCT-21)의 부분이어야 한다.
  5. 한 시험 모듈(`tests/**/test_*.py` · `*_test.py`) 안에서 같은 몸(모듈 맨 위, 또는 한 클래스) 안에 같은 이름의 `def test*` · `class Test*`
     가 둘 없다. 뒤의 정의가 앞의 것을 덮어 시험 하나가 조용히 사라진다. ruff 래칫이 `tests/**` 의 F811 을 끄므로 여기서 잰다.

못 보는 것(출력 끝에도 찍는다, `NOT_CHECKED`):
  - 모듈 객체와 이름을 따로 주는 바꿔 끼우기(`monkeypatch.setattr(storage, "root", ...)`, `setattr(mod, "name", v)`, `mock.patch.object`).
    시험의 패치 대부분이 이 꼴이다.
  - 이름을 식으로 짓는 import: f-string · `importlib.import_module(<식>)` · `__import__` · `spec_from_file_location` 의 경로, 프런트의 식 `import()` ·
    `import.meta.glob`.
  - 문자열 표적의 둘째 이름부터(`backend.x.Cls.method` 의 `method`) - 상속으로 오는 이름은 정적으로 가릴 수 없다.
  - Python · 프런트 소스 밖의 참조(`desktop/` · PowerShell · 서비스 파일 · JSON 매니페스트 · `pyproject.toml` 의 진입점 · 워크플로 · 문서)와
    문자열로 적은 저장소 경로(`"backend/x.py"`).
  - `__getattr__` 을 둔 모듈, 이 검사가 따라가지 못하는 식으로 자기를 별칭하는 shim, 저장소 밖에서 `*` 로 가져오는 모듈, `globals()` 에
    쓰는 모듈의 이름(모듈이 있는지만 잰다).
  - 표(`BARE_REPO_MODULES`)에도 없고 추적 모듈로도 풀리지 않는 맨 이름 import(바깥 꾸러미로 본다). 표에 없는 추적 모듈은 잡으므로,
    재지 않고 지나가는 것은 처음부터 저장소 모듈이 아니었던 이름뿐이다.
  - 줄 머리나 같은 줄의 `;` · `*/` 뒤가 아닌 자리에서 시작하는 프런트 import 문(같은 줄의 식 뒤, 템플릿 글자 안), 그리고 `frontend/tests` 의
    `import()` - Playwright 스펙에서는 Node 에서 도는 `import()` 와 `page.evaluate` 안에서 브라우저 주소로 도는 `import()` 가 글자로 갈리지 않는다.
  - 잴 뿌리 밖의 Python(`desktop/`)과 `desktop/src` 의 JS.

공개판(D663)처럼 비공개 · 선택 꾸러미(`scripts/check_import_boundaries.py` 의 `PY_PRIVATE` · `PY_OPTIONAL`)를 싣지 않은 트리에서는 그 모듈을 가리키는
모듈 · 이름 · 문자열 표적이 풀리지 않는 것이 설계다 - 그 모듈이 트리에 아예 없을 때만 문제가 아니라 `withheld_targets` 셈으로 남긴다.
이 검사는 import 가 풀리는가만 잰다 - 그 늦은 import 가 묻고(`optional_modules.present`) 도는지는 보지 않는다. 공개판이 싣는 입구(라우트 · CLI 명령)가 묻지 않고
그 꾸러미를 부르는 것은 `scripts/check_import_boundaries.py` 의 입구 규칙(R4)이 잡는다.

허용 표(`INTENDED_FAKES` · `KNOWN_FRONTEND_CYCLE`)의 항목이 더는 걸리지 않으면 알리기만 한다(그것을 걷어 낸 PR 을 빨갛게 하지 않는다,
`scripts/check_import_boundaries.py` 와 같은 규칙). 새 가짜 이름 · 새 순환은 표에 까닭과 함께 더해야 통과하고, 표의 크기는
`tests/governance/test_static_imports.py` 가 늘지 않게 잰다. `BARE_REPO_MODULES` 는 허용 표가 아니라 꼭 풀려야 하는 이름의 표라 늘어도 된다.
그 표의 이름을 아무도 부르지 않게 되면 역시 알리기만 한다.

종료 코드: 0 문제 없음, 1 문제 있음, 2 재지 못함(git 이 없거나 git 작업 트리가 아니다).
"""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ProcessPoolExecutor
import json
import os
import posixpath
import re
import subprocess
import sys
import time
import warnings
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

TOOL = "check_static_imports"
SELF = "scripts/check_static_imports.py"  # 허용 표의 글자를 문자열 표적으로 다시 세지 않으려고 문자열 표적 검사에서만 뺀다
PY_ROOTS = ("backend", "tests", "scripts", "migrations", "toolbase")
# 맨 위 이름이 이것이면 저장소의 꾸러미다 - 저장소 뿌리에서 풀려야 한다(`scripts` 는 `__init__.py` 없는 이름 공간 꾸러미다).
# `toolbase` 는 공개판에 싣지 않고, 그것을 부르는 시험도 함께 빠진다(D857)
REPO_PACKAGES = ("backend", "tests", "scripts", "toolbase")
# 밑줄로 시작하지만 시험 도우미가 아닌 바깥 꾸러미(표준 라이브러리는 `sys.stdlib_module_names` 로 가린다)
KNOWN_EXTERNAL = frozenset({"_pytest"})
# 밑줄 없이 맨 이름으로 부르는 저장소 모듈. 글자만으로는 바깥 꾸러미와 가를 수 없어 이 표가 이름을 기억한다 - 여기 든 이름은 꼭 풀려야 하므로
# 모듈을 옮기거나 지우고 import 를 남기면 잡힌다. 표에 없는 맨 이름이 저장소 모듈로 풀리면 `unlisted_bare_module` 로 빨갛다(더해야 통과한다)
BARE_REPO_MODULES = frozenset({
    "conftest",  # tests/conftest.py
    "hermes_stub",  # tests/hermes_stub.py
    "web_engine_fake",  # tests/web_engine_fake.py
    "test_connect_e2e",  # tests/test_connect_e2e.py (릴레이를 띄우는 도우미를 시험들이 나눠 쓴다)
    "build_seed",  # scripts/build_seed.py (시험이 scripts/ 를 sys.path 에 넣고 부른다, 아래 넷도 같다)
    "build_skill_catalog",  # scripts/build_skill_catalog.py
    "bump_version",  # scripts/bump_version.py
    "browser_tests",  # scripts/browser_tests.py
    "release",  # scripts/release.py
})
FRONTEND_ROOTS = ("frontend/src", "frontend/tests")
FRONTEND_GRAPH_ROOT = "frontend/src"
JS_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")
# Vite 의 `resolve.extensions` 기본값(이 레포의 vite.config.js 는 바꾸지 않는다). 그대로 → 확장자 → 폴더의 index 차례로 찾는다
VITE_EXTENSIONS = (".mjs", ".js", ".mts", ".ts", ".jsx", ".tsx", ".json")
MAX_FRONTEND_CYCLES = 0
# FE-STRUCT-21(`AssistantMessage` 와 `SideChat` 사이의 순환)은 두 파일이 Nabla 의 Chat 화면과 함께 걷히며 끊겼다(D654). 새 순환이 생기면 여기에 적지 말고 끊는다
KNOWN_FRONTEND_CYCLE: frozenset[str] = frozenset()
# 문자열 표적 꼴이지만 일부러 풀리지 않게 만든 글자 - (파일, 글자): 까닭. 줄 번호 대신 글자로 적어 상관없는 수정에 낡지 않게 한다
INTENDED_FAKES: dict[tuple[str, str], str] = {
    ("tests/hermes_import_e2e.py", "backend.log"): "e2e 작업 폴더의 로그 파일 이름이다(모듈이 아니다)",
    ("tests/governance/test_desktop_app_layer_contract.py", "backend.js"): "데스크톱 셸의 파일 이름 desktop/src/backend.js 다",
    ("tests/governance/test_desktop_browser.py", "backend.js"): "데스크톱 셸의 파일 이름 desktop/src/backend.js 다",
    ("tests/governance/test_desktop_shell.py", "backend.js"): "데스크톱 셸의 파일 이름 desktop/src/backend.js 다",
    ("tests/governance/test_hard_stop_consumers.py", "backend.example.require_owner"): "교차 파일 가드 감사에 넣는 지어낸 모듈이다",
    ("tests/model/test_guardrails.py", "backend.billing_hooks.charge"): "보호 이름 표 시험이 주인 설정에 적는 지어낸 이름이다",
    ("tests/surface/test_owner_identity.py", "backend.no_such_team_module"): "팀 모듈이 없는 길을 재려고 일부러 없는 모듈을 부른다",
}
NOT_CHECKED = (
    "patches that pass a module object and a name separately (monkeypatch.setattr(mod, \"name\", ...), setattr, "
    "mock.patch.object)",
    "imports whose name is computed (f-strings, importlib.import_module(<expr>), __import__, spec_from_file_location paths, "
    "non-literal import() and import.meta.glob in the frontend)",
    "attributes after the first name of a string target (the method in backend.x.Cls.method)",
    "references outside Python and frontend sources (desktop/, PowerShell, service files, JSON manifests, pyproject entry "
    "points, workflows, docs) and repository paths written as strings",
    "names of modules that define __getattr__, alias themselves (sys.modules[__name__] = ...) through an expression the "
    "check cannot follow, star-import from outside the repository or write to globals() (only the module itself is checked)",
    "a bare import whose name is neither a tracked module nor in BARE_REPO_MODULES (taken to be an outside package; a "
    "tracked module missing from that table is reported, so only names that never were repository modules go unchecked)",
    "frontend import statements that start neither a line nor right after ';' or '*/' on it (after an expression on the "
    "same line, inside template strings), and import() in frontend/tests (Node-side and page.evaluate browser-side "
    "import() look the same)",
    "Python outside backend/, tests/, scripts/, migrations/ and toolbase/ (desktop/) and JavaScript in desktop/src",
)

# 무늬는 글자로 두고 `re.fullmatch` · `re.finditer` 에 바로 넘긴다(`re` 가 컴파일한 것을 기억한다). `re.compile` 호출은 주인 설정
# `dynamic_calls` 가 동적 호출로 세어 이 파일을 고치는 PR 을 승인으로 만든다(A0-01 기록 조각과 같은 까닭)
_STRING_TARGET = r"(?a)backend(?:\.[A-Za-z_]\w*)+(?::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)?"
# 문자열 표적은 따옴표 바로 뒤에 `backend.` 가 오는 파일에만 있다 - 나머지 파일은 식까지 훑지 않는다
_STRING_HINT = r"""['"]backend\."""
_IDENTIFIER = r"(?a)[A-Za-z_]\w*"
# 프런트: 줄 머리, 또는 같은 줄의 `;` · `*/` 바로 뒤에서 시작하는 import · export 문만 본다(주석 · 글자 안의 언급은 대개 그 자리에 오지 않는다).
# 절은 이름 · 별 · 중괄호 · 쉼표 · 빈칸과 주석(`// ...` 줄 끝까지, `/* ... */`)만이고 다른 import · export 를 넘지 않으므로 여러 줄 꼴
# (`import {\n a, // 메모\n} from './x'`)도 한 문으로 잡는다. 주석은 통째로 먹으므로 주석 안의 `from './y'` 는 문의 끝이 되지 않는다.
# 주석은 원자 묶음(`(?>...)`, Python 3.11+, pyproject 의 requires-python 과 같다)이다 - 아니면 `from` 없는 `export { a as b }` 뒤의 주석 줄을
# 실패할 때마다 낱말 글자로 다시 읽거나 블록 주석을 뒤의 `*/` 까지 늘려 보며 되짚어, `frontend/src/lib/liveData.js` 한 파일이 3.7초 걸렸다
_JS_START = r"""(?m)(?:^|;|\*/)[ \t]*"""
_JS_FROM = (_JS_START + r"""(?:import|export)\b(?!\s*\()"""
            r"""(?:(?!\b(?:import|export)\b)(?:[\w$*{},\s]|(?>//[^\n]*)|(?>/\*[\s\S]*?\*/)))*?\bfrom\s*(['"])([^'"\n]+)\1""")
_JS_SIDE_EFFECT = _JS_START + r"""import\s*(['"])([^'"\n]+)\1"""
_JS_DYNAMIC = r"""\bimport\(\s*(['"`])([^'"`$\n]+)\1\s*\)"""


class CheckError(Exception):
    """재지 못한 까닭. 화면에 그대로 찍는 영어 문장이다."""


@dataclass(frozen=True)
class Problem:
    kind: str
    path: str
    line: int
    detail: str

    def text(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}: {self.detail}"


@dataclass(frozen=True)
class Mod:
    """풀린 모듈 하나. `stem` 은 확장자 없는 저장소 기준 경로(이름 공간 꾸러미는 첫 조각), `file` 은 읽을 `.py`(이름 공간 꾸러미는 없다),
    `portions` 는 하위 모듈을 찾는 폴더들(`__path__`: 꾸러미는 자기 폴더, 이름 공간 꾸러미는 sys.path 자리마다 모은 조각, 모듈은 비었다)."""

    kind: str  # "package" · "module" · "namespace" · "unknown"(별칭 대상을 풀 수 없는 shim 의 표지)
    stem: str
    file: Optional[str]
    portions: tuple[str, ...] = ()


_UNKNOWN_TARGET = Mod("unknown", "", None)


@dataclass
class Names:
    """한 모듈 파일이 최상위에 묶는 이름."""

    runtime: set[str] = field(default_factory=set)
    typing_only: set[str] = field(default_factory=set)
    dynamic: bool = False
    stars: list[tuple[Optional[str], int]] = field(default_factory=list)  # (모듈, level) - 뒤에 푼다
    alias: Optional[ast.expr] = None  # `sys.modules[__name__] = <식>` 의 식
    module_aliases: dict[str, tuple[Optional[str], int, Optional[str]]] = field(default_factory=dict)
    public: Optional[set[str]] = None  # 글자 그대로의 `__all__`


#: 공개판에서 빠진 모듈을 가리킬 때 셈으로만 남기는 문제의 종류(D663) - 모듈 · 이름 · 문자열 표적
_WITHHELD_KINDS = frozenset({"missing_module", "missing_name", "missing_string_target"})
#: 공개판(D663)에 싣지 않는 dev 전용 · 팀 · Del 시험 도우미와 도구 - 점 이름 → (그 파일, 까닭). 부르는 자리가 그것이 없을 때를 받는다(이름을 본
#: `ModuleNotFoundError` 거름 · 매니페스트가 있을 때만 부르기). 그 파일이 트리에 아예 없을 때만 셈으로 남긴다. 매니페스트가 이 파일들을 정말
#: 빼는지는 tests/governance/test_import_boundaries.py 가 잰다 - 내보내는 모듈을 여기 적으면 그 시험이 빨갛다
WITHHELD_HELPERS: dict[str, tuple[str, str]] = {
    "scripts.export_oss": ("scripts/export_oss.py", "내보내기 도구는 dev 전용 - tree_secret_scan 은 매니페스트가 있는 트리에서만 부르고, 시험은 그 파일이 없으면 건너뛴다"),
    "_tenancy_license": ("tests/_tenancy_license.py", "PRO 시험 도우미(C2-22) - tests/conftest.py 의 _pro_plan 이 그 이름의 ModuleNotFoundError 를 받는다"),
    "tests.del_harness.seal": ("tests/del_harness/seal.py", "Del 시험 자리(F5) - tests/conftest.py 가 그 이름의 ModuleNotFoundError 를 받는다"),
}
_BOUNDARIES: list = []


def _boundaries():
    """옆의 `check_import_boundaries.py`(비공개 · 선택 꾸러미의 정본) - 저장소의 코드가 아니라 같은 폴더의 표준 라이브러리 스크립트다. 없으면 None."""
    if not _BOUNDARIES:
        import importlib.util

        path = Path(__file__).with_name("check_import_boundaries.py")
        module = None
        if path.is_file():
            spec = importlib.util.spec_from_file_location("_nabla_check_import_boundaries", path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module           # 그 스크립트의 dataclass 가 제 모듈을 sys.modules 에서 찾는다
            spec.loader.exec_module(module)
        _BOUNDARIES.append(module)
    return _BOUNDARIES[0]


@dataclass
class Report:
    problems: list[Problem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)
    cycles: list[list[str]] = field(default_factory=list)
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return {"tool": TOOL, "ok": not self.problems, "seconds": round(self.seconds, 2), "counts": dict(sorted(self.counts.items())),
                "problems": [{"kind": p.kind, "path": p.path, "line": p.line, "detail": p.detail} for p in self.problems],
                "notes": self.notes, "cycles": self.cycles,
                "not_checked": list(NOT_CHECKED)}


def repo_root(start: Path) -> Path:
    """`start` 를 품은 Git 작업 트리의 뿌리. 읽기만 하는 `rev-parse` 하나다."""
    try:
        result = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], stdin=subprocess.DEVNULL,
                                capture_output=True, check=False, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CheckError(f"git is not available: {exc}") from exc
    if result.returncode:
        raise CheckError(f"{start} is not inside a Git work tree")
    return Path(result.stdout.decode("utf-8").strip()).resolve()


def tracked_files(root: Path) -> list[str]:
    """`git ls-files` 의 글자 그대로. 파일이 있는지는 이것만으로 잰다(대소문자 구분)."""
    try:
        result = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], stdin=subprocess.DEVNULL, capture_output=True,
                                check=False, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CheckError(f"git ls-files failed: {exc}") from exc
    if result.returncode:
        raise CheckError(f"git ls-files failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return [p for p in result.stdout.decode("utf-8", "surrogateescape").split("\0") if p]


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


def _target_names(target: ast.expr) -> Iterator[str]:
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from _target_names(element)
    elif isinstance(target, ast.Starred):
        yield from _target_names(target.value)


def _is_call_to(node: ast.expr, name: str) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name


def _is_sys_modules(node: ast.expr) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "modules" and isinstance(node.value, ast.Name) and node.value.id == "sys"


def _literal_names(node: ast.expr) -> Optional[set[str]]:
    if isinstance(node, (ast.List, ast.Tuple)) and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
        return {e.value for e in node.elts}
    return None


def _blocks(node: ast.stmt) -> list[list[ast.stmt]]:
    """문 하나가 품은 문 목록들. `if` 는 본문이 맨 앞이다."""
    if isinstance(node, ast.If):
        return [node.body, node.orelse]
    if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
        return [node.body, node.orelse]
    if isinstance(node, (ast.Try, ast.TryStar)):
        return [node.body, *(handler.body for handler in node.handlers), node.orelse, node.finalbody]
    if isinstance(node, (ast.With, ast.AsyncWith, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.body]
    if isinstance(node, ast.Match):
        return [case.body for case in node.cases]
    return []


_COMPOUND_STMTS = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar,
    ast.With, ast.AsyncWith, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Match,
)


def statements(tree: ast.Module) -> Iterator[tuple[ast.stmt, bool]]:
    """모든 문(함수 · 클래스 몸 안까지)과 그 문이 `if TYPE_CHECKING:` 안인지. import 는 문이므로 식 안으로는 들어가지 않는다(빠르다)."""
    stack: list[tuple[ast.stmt, bool]] = [(stmt, False) for stmt in reversed(tree.body)]
    while stack:
        node, typing = stack.pop()
        yield node, typing
        if not isinstance(node, _COMPOUND_STMTS):
            continue
        blocks = _blocks(node)
        checked = isinstance(node, ast.If) and _is_type_checking(node.test)
        for index in range(len(blocks) - 1, -1, -1):
            flag = typing or (checked and index == 0)
            stack.extend((child, flag) for child in reversed(blocks[index]))


def collect_names(tree: ast.Module, source: str) -> Names:
    """모듈 맨 위(그리고 그 안의 if · try · with · for · while · match 블록)에서 묶이는 이름. 함수 · 클래스 몸은 들어가지 않는다.
    `source` 는 드문 꼴(바다코끼리 · `globals()` · `sys.modules`)을 찾으려 식까지 훑을지 미리 거르는 데만 쓴다."""
    names = Names()
    typing_names: set[str] = set()
    stack: list[tuple[ast.stmt, bool]] = [(stmt, False) for stmt in reversed(tree.body)]
    while stack:
        stmt, typing = stack.pop()
        bound = typing_names if typing else names.runtime
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(stmt.name)
            if stmt.name == "__getattr__" and not isinstance(stmt, ast.ClassDef):
                names.dynamic = True
            continue
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                bound.add(local)
                names.module_aliases[local] = (alias.name if alias.asname else local, 0, None)
            continue
        if isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name == "*":
                    names.stars.append((stmt.module, stmt.level))
                    continue
                local = alias.asname or alias.name
                bound.add(local)
                names.module_aliases[local] = (stmt.module, stmt.level, alias.name)
            continue
        if ":=" in source:
            for node in ast.walk(stmt):  # 맨 위 문 안의 바다코끼리 대입
                if isinstance(node, ast.NamedExpr):
                    bound.update(_target_names(node.target))
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                bound.update(_target_names(target))
                if isinstance(target, ast.Subscript):
                    if _is_sys_modules(target.value) and isinstance(target.slice, ast.Name) and target.slice.id == "__name__":
                        names.alias = stmt.value
                    elif _is_call_to(target.value, "globals"):
                        names.dynamic = True
                if isinstance(target, ast.Name) and target.id == "__all__":
                    names.public = _literal_names(stmt.value)
        elif isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:  # 값 없는 표지(`x: int`)는 실행 중에 이름을 묶지 않는다
                bound.update(_target_names(stmt.target))
        elif isinstance(stmt, ast.AugAssign):
            bound.update(_target_names(stmt.target))
        elif isinstance(stmt, ast.If):
            inner = typing or _is_type_checking(stmt.test)
            stack.extend((s, inner) for s in reversed(stmt.body))
            stack.extend((s, typing) for s in reversed(stmt.orelse))
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            for block in (stmt.body, *[h.body for h in stmt.handlers], stmt.orelse, stmt.finalbody):
                stack.extend((s, typing) for s in reversed(block))
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                if item.optional_vars is not None:
                    bound.update(_target_names(item.optional_vars))
            stack.extend((s, typing) for s in reversed(stmt.body))
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            bound.update(_target_names(stmt.target))
            stack.extend((s, typing) for s in reversed(stmt.body + stmt.orelse))
        elif isinstance(stmt, ast.While):
            stack.extend((s, typing) for s in reversed(stmt.body + stmt.orelse))
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                stack.extend((s, typing) for s in reversed(case.body))
    if "global" in source:
        for stmt, _ in statements(tree):
            if isinstance(stmt, ast.Global):  # 함수 안의 `global x` 는 부르면 모듈 이름을 묶는다
                names.runtime.update(stmt.names)
    if "globals(" not in source and "sys.modules" not in source:
        names.typing_only = typing_names - names.runtime
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            # `globals().update(...)` · `setattr(sys.modules[__name__], ...)` 는 이름을 식으로 묶는다
            if isinstance(node.func, ast.Attribute):
                if node.func.attr in ("update", "setdefault") and _is_call_to(node.func.value, "globals"):
                    names.dynamic = True
            elif _is_call_to(node, "setattr") and node.args:
                first = node.args[0]
                if isinstance(first, ast.Subscript) and _is_sys_modules(first.value):
                    names.dynamic = True
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Subscript) and _is_call_to(target.value, "globals"):
                    names.dynamic = True
    names.typing_only = typing_names - names.runtime
    return names


def _find_string_targets(tree: ast.Module, source: str) -> list[tuple[int, str]]:
    if not re.search(_STRING_HINT, source):
        return []
    out: list[tuple[int, str]] = []
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        kind = type(node)
        if kind is ast.JoinedStr:
            stack.extend(v for v in node.values if type(v) is not ast.Constant)
            continue
        if kind is ast.Constant:
            if type(node.value) is str and re.fullmatch(_STRING_TARGET, node.value):
                out.append((node.lineno, node.value))
            continue
        if kind is ast.Name:
            continue
        for val in node.__dict__.values():
            if type(val) is list:
                stack.extend(item for item in val if isinstance(item, ast.AST))
            elif isinstance(val, ast.AST):
                stack.append(val)
    return out


def _find_duplicate_tests(tree: ast.Module, path: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    bodies: list[tuple[list[ast.stmt], str]] = [(tree.body, "")]
    while bodies:
        body, owner = bodies.pop()
        seen: dict[str, int] = {}
        for stmt in body:
            name = stmt.name if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name.startswith("test") else None
            if isinstance(stmt, ast.ClassDef):
                bodies.append((stmt.body, f"{owner}{stmt.name}."))
                name = stmt.name if stmt.name.startswith("Test") else None
            if name is None:
                continue
            if name in seen:
                out.append((stmt.lineno, f"{owner}{name} is defined again (first at line {seen[name]}); the later definition hides the earlier test"))
            else:
                seen[name] = stmt.lineno
    return out


def _parse_py_batch(args: tuple[Path, list[str]]) -> list[tuple]:
    root, paths = args
    out = []
    for path in paths:
        try:
            source = (root / path).read_bytes().decode("utf-8-sig")
        except FileNotFoundError:
            out.append((path, ("missing_on_disk", 1, "the file is tracked but missing from the work tree (stage the move or deletion with git add / git rm)"), None, None, None, None))
            continue
        except (OSError, UnicodeDecodeError) as exc:
            msg = f"not UTF-8: {exc}" if isinstance(exc, UnicodeDecodeError) else f"cannot read the file: {exc}"
            out.append((path, ("unreadable", 1, msg), None, None, None, None))
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(source, filename=path)
        except SyntaxError as exc:
            out.append((path, ("syntax_error", exc.lineno or 1, f"cannot parse: {exc.msg}"), None, None, None, None))
            continue
        except (ValueError, RecursionError, MemoryError) as exc:
            out.append((path, ("syntax_error", 1, f"cannot parse: {type(exc).__name__}: {exc}"), None, None, None, None))
            continue
        base = posixpath.basename(path)
        is_test = path.startswith("tests/") and (base.startswith("test_") or base.endswith("_test.py"))
        names = None if is_test else collect_names(tree, source)
        imports = [(0, n.lineno, [a.name for a in n.names]) if isinstance(n, ast.Import) else (1, n.lineno, n.module, n.level, [a.name for a in n.names], t)
                   for n, t in statements(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        strings = _find_string_targets(tree, source) if path != SELF else []
        dups = _find_duplicate_tests(tree, path) if is_test else []
        out.append((path, None, names, imports, strings, dups))
    return out


class Checker:
    def __init__(self, root: Path, files: list[str]):
        self.root = root
        self.files = frozenset(files)
        dirs = set()
        for path in files:
            parent = posixpath.dirname(path)
            while parent and parent not in dirs:
                dirs.add(parent)
                parent = posixpath.dirname(parent)
        self.dirs = frozenset(dirs)
        self.report = Report()
        # 구문 나무는 그 파일을 다 잴 때까지만 쥔다(전부 쥐면 수백 MB 다). 이름 표는 작아서 끝까지 쥔다
        self._trees: dict[str, tuple[Optional[ast.Module], str]] = {}
        self._names: dict[str, Names] = {}
        self._failed: set[str] = set()
        self._done: set[str] = set()
        self._shims: dict[str, Optional[Mod]] = {}  # 파일 → 별칭 대상(shim 이 아니면 None)
        self._bare_used: set[str] = set()  # 어디선가 import 한 `BARE_REPO_MODULES` 의 이름

    # --- 읽기 ---------------------------------------------------------------------------------------------------------------
    def read(self, path: str) -> Optional[str]:
        target = self.root / path
        try:
            data = target.read_bytes()
        except FileNotFoundError:
            self.problem("missing_on_disk", path, 1, "the file is tracked but missing from the work tree (stage the move or "
                                                     "deletion with git add / git rm)")
            return None
        except OSError as exc:
            self.problem("unreadable", path, 1, f"cannot read the file: {exc}")
            return None
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            self.problem("unreadable", path, 1, f"not UTF-8: {exc}")
            return None

    def parsed(self, path: str) -> tuple[Optional[ast.Module], str]:
        """(구문 나무, 원문). 읽거나 풀지 못한 파일은 문제를 한 번만 찍고 (None, "")."""
        if path in self._failed:
            return None, ""
        if path not in self._trees:
            source = self.read(path)
            if source is None:
                self._failed.add(path)
                return None, ""
            try:
                with warnings.catch_warnings():  # 잘못된 이스케이프 같은 SyntaxWarning 은 이 검사의 몫이 아니다
                    warnings.simplefilter("ignore")
                    tree = ast.parse(source, filename=path)
            except SyntaxError as exc:
                self.problem("syntax_error", path, exc.lineno or 1, f"cannot parse: {exc.msg}")
                self._failed.add(path)
                return None, ""
            except (ValueError, RecursionError, MemoryError) as exc:  # 널 바이트 · 너무 깊은 식
                self.problem("syntax_error", path, 1, f"cannot parse: {type(exc).__name__}: {exc}")
                self._failed.add(path)
                return None, ""
            self._trees[path] = (tree, source)
        return self._trees[path]

    def names(self, path: str) -> Names:
        if path not in self._names:
            tree, source = self.parsed(path)
            self._names[path] = collect_names(tree, source) if tree is not None else Names(dynamic=True)
            if path in self._done:
                self._trees.pop(path, None)
        return self._names[path]

    def problem(self, kind: str, path: str, line: int, detail: str) -> None:
        if kind in _WITHHELD_KINDS and self.withheld(detail):
            # 공개판(D663)에 싣지 않는 비공개 · 선택 꾸러미 모듈이 이 트리에 없다 - 설계된 부재라 문제가 아니라 셈이다. 그 모듈을 모듈 맨 위에서
            # 부르는 코어는 `check_import_boundaries.py` 가 잡고, 늦은 import 의 길은 `optional_modules.present` 가 먼저 묻는다
            self.report.counts["withheld_targets"] += 1
            return
        self.report.problems.append(Problem(kind, path, line, detail))

    def withheld(self, detail: str) -> bool:
        """그 문제가 가리키는 `backend` 이름이 비공개 · 선택 꾸러미(`check_import_boundaries.py` 의 `PY_PRIVATE` · `PY_OPTIONAL`)이고 그 모듈이 이 트리에 아예 없는가.
        모듈이 있는 트리(dev)에서는 거짓이다 - 그 안의 이름 오타 · 옮긴 import 는 그대로 문제다."""
        for dotted, (rel, _) in WITHHELD_HELPERS.items():
            parent, _, last = dotted.rpartition(".")
            written_as = re.search(rf"(?<![\w.]){re.escape(dotted)}(?![\w])", detail) or (
                parent and detail.startswith(f"from {parent} import {last}:"))
            if written_as and rel not in self.files:
                return True
        boundaries = _boundaries()
        if boundaries is None:
            return False
        names = set(re.findall(r"backend(?:\.\w+)+", detail))
        written = re.match(r"from (backend(?:\.\w+)*) import (\w+)", detail)
        if written:
            names.add(f"{written.group(1)}.{written.group(2)}")
        for name in names:
            hit = boundaries.py_private(name)
            if hit is None:
                continue
            stem = hit[0].replace(".", "/")
            if f"{stem}.py" not in self.files and f"{stem}/__init__.py" not in self.files:
                return True
        return False

    # --- 모듈 찾기 ------------------------------------------------------------------------------------------------------------
    def locate(self, name: str, search: tuple[str, ...]) -> Optional[Mod]:
        """`search` 폴더들(sys.path 자리, 또는 꾸러미의 `__path__`)에서 `name`. Python 의 PathFinder 차례를 따른다: 자리마다 꾸러미 →
        모듈 파일 → 이름 공간 조각이고, 처음 나온 꾸러미 · 모듈이 이긴다. 꾸러미 · 모듈이 어디에도 없을 때만 모든 자리의 조각을 합쳐
        이름 공간 꾸러미 하나가 된다(그래서 앞 자리의 자료 폴더가 뒤 자리의 진짜 꾸러미를 가리지 않는다)."""
        if not (name.isascii() and name.isidentifier()):
            return None
        portions: list[str] = []
        for base in search:
            stem = posixpath.join(base, name) if base else name
            if f"{stem}/__init__.py" in self.files:
                return Mod("package", stem, f"{stem}/__init__.py", (stem,))
            if f"{stem}.py" in self.files:
                return Mod("module", stem, f"{stem}.py")
            # 저장소 뿌리의 이름 공간 폴더(`agents` · `docs` 같은 것)는 같은 이름의 바깥 꾸러미에 진다 - 뿌리에서는 저장소 꾸러미 이름만 받는다
            if stem in self.dirs and (base or name in REPO_PACKAGES):
                portions.append(stem)
        if portions:
            return Mod("namespace", portions[0], None, tuple(portions))
        return None

    def find(self, dotted: str, bases: tuple[str, ...]) -> Optional[Mod]:
        """맨 이름을 sys.path 자리들에서 찾고, 나머지는 바로 위 모듈의 `__path__` 에서 하나씩 내려간다."""
        parts = dotted.split(".")
        mod = self.locate(parts[0], bases)
        for part in parts[1:]:
            if mod is None:
                return None
            search = self.submodule_path(mod)
            if search is None:
                return None
            mod = self.locate(part, search)
        return mod

    def shim_target(self, mod: Mod) -> Optional[Mod]:
        """`mod` 의 파일이 `sys.modules[__name__] = <식>` 으로 자기를 바꾸는 shim 이면 그 대상, 대상을 풀 수 없으면 `_UNKNOWN_TARGET`,
        shim 이 아니면 None. 별칭 사슬이 고리를 이루면(풀다가 자기를 다시 만나면) 모른다고 본다."""
        if mod.file is None:
            return None
        if mod.file not in self._shims:
            names = self.names(mod.file)
            if names.alias is None:
                self._shims[mod.file] = None
            else:
                self._shims[mod.file] = _UNKNOWN_TARGET  # 푸는 동안 다시 만나면 이 표지를 본다
                target = self.alias_target(mod.file, names)
                self._shims[mod.file] = _UNKNOWN_TARGET if target is None or target.stem == mod.stem else target
        return self._shims[mod.file]

    def submodule_path(self, mod: Mod) -> Optional[tuple[str, ...]]:
        """`mod` 의 하위 모듈을 찾는 폴더들. 하위 모듈이 없는 모듈 파일이면 None. 별칭 shim 은 대상의 것을 쓴다 - 실행 중에는
        `sys.modules` 의 대상이 부모라 `import old.sub` 가 대상의 `__path__` 에서 `sub` 를 찾는다. 대상을 풀 수 없으면 shim 자신의 것을 쓴다."""
        seen: set[str] = set()
        while mod.stem not in seen:
            seen.add(mod.stem)
            target = self.shim_target(mod)
            if target is None or target is _UNKNOWN_TARGET:
                break
            mod = target
        return None if mod.kind == "module" else mod.portions

    @staticmethod
    def bases(path: str) -> tuple[str, ...]:
        """그 파일이 돌 때의 sys.path 가운데 저장소 안의 자리."""
        top = path.split("/", 1)[0]
        if top == "tests":
            # pytest 는 꾸러미 시험의 뿌리(저장소 뿌리)를 넣고, tests/conftest.py 가 tests/ 를 맨 앞에 넣는다. scripts/ 는 몇 시험이 넣는다
            return ("tests", "", "scripts")
        if top == "scripts":
            return (posixpath.dirname(path), "")  # `python scripts/x.py` 는 그 파일의 폴더를 맨 앞에 둔다
        return ("",)

    @staticmethod
    def dotted_of(path: str) -> Optional[tuple[str, bool]]:
        """저장소 뿌리에서 import 할 수 있는 파일이면 (점 이름, 꾸러미인가)."""
        if not path.endswith(".py"):
            return None
        parts = path[:-3].split("/")
        package = parts[-1] == "__init__"
        if package:
            parts = parts[:-1]
        if not parts or not all(p.isascii() and p.isidentifier() for p in parts):
            return None
        return ".".join(parts), package

    def absolute(self, path: str, module: Optional[str], level: int) -> tuple[Optional[str], Optional[str]]:
        """import 문의 모듈을 절대 점 이름으로. 상대 import 를 풀 수 없으면 (None, 까닭)."""
        if not level:
            return module or "", None
        own = self.dotted_of(path)
        if own is None:
            return None, "relative import in a file that is not inside an importable package"
        dotted, package = own
        parts = dotted.split(".") if package else dotted.split(".")[:-1]
        if level - 1 > len(parts) - 1:
            return None, "relative import goes above the top-level package"
        base = parts[: len(parts) - (level - 1)]
        return ".".join(base + ([module] if module else [])), None

    def resolve(self, path: str, module: Optional[str], level: int) -> Optional[Mod]:
        dotted, _ = self.absolute(path, module, level)
        if dotted is None:
            return None
        return self.find(dotted, ("",) if level else self.bases(path))

    # --- 이름 찾기 ------------------------------------------------------------------------------------------------------------
    def has_name(self, mod: Mod, name: str, *, typing_ok: bool = False, seen: Optional[set[str]] = None) -> Optional[bool]:
        """`mod` 에서 `name` 을 가져올 수 있는가. 모르면(동적 모듈) None."""
        seen = set() if seen is None else seen
        if mod.stem in seen:
            return None
        seen.add(mod.stem)
        target = self.shim_target(mod)
        if target is _UNKNOWN_TARGET:
            return None
        if target is not None:  # 실행 중의 모듈은 대상이다 - 이름도 하위 모듈도 대상에서 찾는다
            return self.has_name(target, name, typing_ok=typing_ok, seen=seen)
        if mod.kind != "module" and self.locate(name, mod.portions) is not None:
            return True
        if mod.file is None:
            return False
        names = self.names(mod.file)
        if name in names.runtime or (typing_ok and name in names.typing_only):
            return True
        unknown = names.dynamic
        for star_module, star_level in names.stars:
            star = self.resolve(mod.file, star_module, star_level)
            if star is None:
                unknown = True
                continue
            if star.file is not None and self.names(star.file).public is not None:
                if name not in (self.names(star.file).public or set()):
                    continue
            elif name.startswith("_"):
                continue
            found = self.has_name(star, name, seen=set(seen))
            if found:
                return True
            if found is None:
                unknown = True
        return None if unknown else False

    def alias_target(self, path: str, names: Names) -> Optional[Mod]:
        """`sys.modules[__name__] = <식>` 의 식이 가리키는 모듈. 풀 수 없으면 None."""
        expr = names.alias
        if _is_call_to(expr, "import_module") or (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute)
                                                  and expr.func.attr == "import_module"):
            if expr.args and isinstance(expr.args[0], ast.Constant) and isinstance(expr.args[0].value, str):
                return self.find(expr.args[0].value, self.bases(path))
            return None
        if not isinstance(expr, ast.Name) or expr.id not in names.module_aliases:
            return None
        module, level, member = names.module_aliases[expr.id]
        if member is None:
            return self.find(module or "", self.bases(path))
        base = self.resolve(path, module, level)
        search = None if base is None else self.submodule_path(base)
        return None if search is None else self.locate(member, search)

    # --- 1 · 2: Python import ---------------------------------------------------------------------------------------------
    def _bucket(self, mod: Optional[Mod], dotted: str, level: int) -> Optional[str]:
        """셈의 칸. 풀리지 않은 import 는 꼭 풀려야 하는 것만 센다(바깥 꾸러미 · 표준 라이브러리는 세지 않는다)."""
        if mod is None and not self._must_resolve(dotted, level):
            return None
        stem = mod.stem if mod is not None else dotted.replace(".", "/")
        top = stem.split("/", 1)[0]
        if top == "backend":
            return "backend"
        if top in ("scripts", "toolbase"):
            return top
        if top == "tests" or mod is None:
            return "tests_helper" if posixpath.basename(stem).startswith("_") else "tests_module"
        return None

    def _must_resolve(self, dotted: str, level: int) -> bool:
        top = dotted.split(".")[0]
        if level or top in REPO_PACKAGES or top in BARE_REPO_MODULES:
            return True
        return top.startswith("_") and top not in sys.stdlib_module_names and top not in KNOWN_EXTERNAL

    def _bare_name(self, path: str, line: int, dotted: str) -> None:
        """밑줄 없는 맨 이름 import 의 표 대조. 표에 든 이름은 쓰였다고 적고, 표에 없는데 추적 모듈로 풀리면 문제로 찍는다."""
        top = dotted.split(".")[0]
        if top in REPO_PACKAGES or top.startswith("_"):
            return
        if top in BARE_REPO_MODULES:
            self._bare_used.add(top)
            self.report.counts["imports_bare_listed"] += 1
        elif self.locate(top, self.bases(path)) is not None:
            self.problem("unlisted_bare_module", path, line,
                         f"{top} is a repository module imported by its bare name but is not in BARE_REPO_MODULES (add it to "
                         f"scripts/check_static_imports.py so that a later rename or removal of the module is caught)")

    def _check_imports(self, path: str, imports: list[tuple]) -> None:
        self.report.counts[f"python_files_{path.split('/', 1)[0]}"] += 1
        for item in imports:
            if item[0] == 0:
                _, lineno, alias_names = item
                for alias_name in alias_names:
                    self._bare_name(path, lineno, alias_name)
                    mod = self.find(alias_name, self.bases(path))
                    bucket = self._bucket(mod, alias_name, 0)
                    if bucket:
                        self.report.counts[f"imports_{bucket}"] += 1
                    if mod is None and self._must_resolve(alias_name, 0):
                        self.problem("missing_module", path, lineno, f"import {alias_name}: no such module")
                continue
            _, lineno, module, level, alias_names, typing = item
            dotted, why = self.absolute(path, module, level)
            if dotted is None:
                self.problem("missing_module", path, lineno, f"from {'.' * level}{module or ''} import ...: {why}")
                continue
            if not level:
                self._bare_name(path, lineno, dotted)
            mod = self.find(dotted, ("",) if level else self.bases(path))
            bucket = self._bucket(mod, dotted, level)
            if bucket:
                self.report.counts[f"imports_{bucket}"] += 1
            if level:
                self.report.counts["imports_relative"] += 1
            written = f"{'.' * level}{module or ''}"
            if mod is None:
                if self._must_resolve(dotted, level):
                    self.problem("missing_module", path, lineno, f"from {written} import ...: no such module ({dotted})")
                continue
            for alias_name in alias_names:
                if alias_name == "*":
                    continue
                found = self.has_name(mod, alias_name, typing_ok=typing)
                if found is False:
                    typed = self.names(mod.file).typing_only if mod.file else set()
                    hint = " (it is bound only under TYPE_CHECKING)" if alias_name in typed else ""
                    self.problem("missing_name", path, lineno,
                                 f"from {written} import {alias_name}: {dotted} has no top-level name or submodule "
                                 f"{alias_name!r}{hint}")
                elif found is None:
                    self.report.counts["names_unverifiable"] += 1

    def check_python_file(self, path: str) -> None:
        tree, _ = self.parsed(path)
        if tree is None:
            return
        imports = [(0, n.lineno, [a.name for a in n.names]) if isinstance(n, ast.Import) else (1, n.lineno, n.module, n.level, [a.name for a in n.names], t)
                   for n, t in statements(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        self._check_imports(path, imports)

    # --- 3: 문자열 표적 -------------------------------------------------------------------------------------------------------
    def _check_strings(self, path: str, items: list[tuple[int, str]]) -> set[tuple[str, str]]:
        used: set[tuple[str, str]] = set()
        for lineno, text in items:
            self.report.counts["string_targets"] += 1
            outcome = self.string_target(text)
            if outcome is not None:
                key = (path, text)
                if key in INTENDED_FAKES:
                    used.add(key)
                    self.report.counts["string_targets_intended_fakes"] += 1
                else:
                    self.problem("missing_string_target", path, lineno, f"{text!r}: {outcome}")
        return used

    def check_string_targets(self, path: str) -> set[tuple[str, str]]:
        tree, source = self.parsed(path)
        return set() if tree is None or path == SELF else self._check_strings(path, _find_string_targets(tree, source))

    def string_target(self, text: str) -> Optional[str]:
        """풀리면 None, 아니면 까닭."""
        module_part, colon, attr = text.partition(":")
        parts = module_part.split(".")
        if colon:
            mod = self.find(module_part, ("",))
            if mod is None:
                return f"no module {module_part}"
            rest = attr.split(".")
        else:
            for k in range(len(parts), 0, -1):
                mod = self.find(".".join(parts[:k]), ("",))
                if mod is not None:
                    break
            else:
                return f"no module {parts[0]}"
            rest = parts[k:]
            if not rest:
                self.report.counts["string_targets_modules"] += 1
                return None
        found = self.has_name(mod, rest[0])
        if found is False:
            return f"{mod.stem.replace('/', '.')} has no top-level name or submodule {rest[0]!r}"
        self.report.counts["string_targets_names" if found else "string_targets_unverifiable"] += 1
        return None

    # --- 4: 프런트 ------------------------------------------------------------------------------------------------------------
    def resolve_js(self, importer: str, spec: str) -> Optional[str]:
        spec = spec.split("?", 1)[0].split("#", 1)[0]
        target = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
        if target.startswith("../") or target == "..":
            return None
        for candidate in (target, *(target + ext for ext in VITE_EXTENSIONS), *(f"{target}/index{ext}" for ext in VITE_EXTENSIONS)):
            if candidate in self.files:
                return candidate
        return None

    def check_frontend(self, js_files: list[str]) -> dict[str, set[str]]:
        graph: dict[str, set[str]] = {}
        for path in js_files:
            text = self.read(path)
            if text is None:
                continue
            in_graph = path.startswith(FRONTEND_GRAPH_ROOT + "/")
            self.report.counts["frontend_files_" + ("src" if in_graph else "tests")] += 1
            edges = graph.setdefault(path, set()) if in_graph else set()
            found: list[tuple[int, str, bool]] = []
            for pattern in (_JS_FROM, _JS_SIDE_EFFECT):
                found.extend((m.start(2), m.group(2), False) for m in re.finditer(pattern, text))
            if in_graph:
                found.extend((m.start(2), m.group(2), True) for m in re.finditer(_JS_DYNAMIC, text))
            for offset, spec, dynamic in sorted(found):
                if not spec.startswith("."):
                    continue
                kind = "frontend_dynamic_imports" if dynamic else "frontend_relative_imports_" + ("src" if in_graph else "tests")
                self.report.counts[kind] += 1
                line = text.count("\n", 0, offset) + 1
                resolved = self.resolve_js(path, spec)
                if resolved is None:
                    self.problem("missing_frontend_file", path, line, f"{'import(' if dynamic else 'import '}{spec!r}: no tracked file "
                                 "matches (exact, + extension, or /index; tracked names are case-sensitive)")
                elif in_graph and not dynamic and resolved.startswith(FRONTEND_GRAPH_ROOT + "/") and resolved.endswith(JS_SUFFIXES):
                    edges.add(resolved)
        self.report.counts["frontend_src_edges"] = sum(len(v) for v in graph.values())
        return graph

    def check_cycles(self, graph: dict[str, set[str]]) -> None:
        cycles = strongly_connected(graph)
        self.report.cycles = cycles
        self.report.counts["frontend_cycles"] = len(cycles)
        for members in cycles:
            if not set(members) <= KNOWN_FRONTEND_CYCLE:
                self.problem("frontend_import_cycle", members[0], 1, "a new static import cycle in frontend/src: " + " -> ".join(members))
        if len(cycles) > MAX_FRONTEND_CYCLES:
            self.problem("frontend_import_cycle", FRONTEND_GRAPH_ROOT, 1,
                         f"{len(cycles)} static import cycles in frontend/src, at most {MAX_FRONTEND_CYCLES} allowed")
        if KNOWN_FRONTEND_CYCLE and not any(set(m) & KNOWN_FRONTEND_CYCLE for m in cycles):
            self.report.notes.append("the known frontend import cycle (FE-STRUCT-21) is gone: empty KNOWN_FRONTEND_CYCLE and lower "
                                     "MAX_FRONTEND_CYCLES in scripts/check_static_imports.py")

    # --- 5: 같은 이름의 시험 ----------------------------------------------------------------------------------------------------
    def check_duplicate_tests(self, path: str) -> None:
        tree, _ = self.parsed(path)
        if tree is None:
            return
        self.report.counts["test_modules"] += 1
        for lineno, detail in _find_duplicate_tests(tree, path):
            self.problem("duplicate_test", path, lineno, detail)

    # --- 전체 --------------------------------------------------------------------------------------------------------------
    def run(self) -> Report:
        started = time.perf_counter()
        py_files = sorted(p for p in self.files if p.endswith(".py") and p.split("/", 1)[0] in PY_ROOTS)
        used_fakes: set[tuple[str, str]] = set()
        workers = min(4, os.cpu_count() or 1)
        if __name__ in ("__main__", "scripts.check_static_imports") and len(py_files) >= 128 and workers > 1:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                scanned = {rec[0]: rec for batch in pool.map(_parse_py_batch, [(self.root, py_files[i::workers]) for i in range(workers)]) for rec in batch}
            for path in py_files:
                _, err, names, _, _, _ = scanned[path]
                if err is not None:
                    self.problem(err[0], path, err[1], err[2])
                    self._failed.add(path)
                    self._names[path] = Names(dynamic=True)
                elif names is not None:
                    self._names[path] = names
                self._done.add(path)
            for path in py_files:
                _, err, _, imports, strings, dups = scanned[path]
                if err is not None:
                    continue
                self._check_imports(path, imports)
                used_fakes |= self._check_strings(path, strings)
                base = posixpath.basename(path)
                if path.startswith("tests/") and (base.startswith("test_") or base.endswith("_test.py")):
                    self.report.counts["test_modules"] += 1
                    for lineno, detail in dups:
                        self.problem("duplicate_test", path, lineno, detail)
        else:
            for path in py_files:
                self.check_python_file(path)
                used_fakes |= self.check_string_targets(path)
                name = posixpath.basename(path)
                is_test = path.startswith("tests/") and (name.startswith("test_") or name.endswith("_test.py"))
                if is_test:
                    self.check_duplicate_tests(path)
                elif path not in self._names:
                    self.names(path)  # 트리가 살아 있을 때 이름 표를 한 번만 뽑아 둔다
                self._done.add(path)
                self._trees.pop(path, None)
        for key in sorted(set(INTENDED_FAKES) - used_fakes):
            self.report.notes.append(f"no unresolved string target matches this INTENDED_FAKES entry any more, remove it: {key[0]} "
                                     f"{key[1]!r}")
        for name in sorted(BARE_REPO_MODULES - self._bare_used):
            self.report.notes.append(f"no import uses this BARE_REPO_MODULES entry any more, remove it: {name}")
        js_files = sorted(p for p in self.files if p.endswith(JS_SUFFIXES) and any(p.startswith(r + "/") for r in FRONTEND_ROOTS))
        self.check_cycles(self.check_frontend(js_files))
        self.report.problems.sort(key=lambda p: (p.path, p.line, p.kind, p.detail))
        self.report.seconds = time.perf_counter() - started
        return self.report


def strongly_connected(graph: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan 의 강연결 요소(크기 2 이상, 또는 자기 자신을 가리키는 파일). 되부름 없이 돈다."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    result: list[list[str]] = []
    counter = 0
    for start in sorted(graph):
        if start in index:
            continue
        work = [(start, iter(sorted(graph.get(start, ()))))]
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(graph.get(child, ())))))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                members = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    members.append(member)
                    if member == node:
                        break
                if len(members) > 1 or node in graph.get(node, ()):
                    result.append(sorted(members))
    return sorted(result)


def check(root: Path) -> Report:
    return Checker(root, tracked_files(root)).run()


def _print_text(report: Report, root: Path) -> None:
    for problem in report.problems:
        print(f"error: {problem.text()}")
    for note in report.notes:
        print(f"note: {note}")
    c = report.counts
    print(f"python files: backend {c['python_files_backend']}, tests {c['python_files_tests']}, scripts {c['python_files_scripts']}, "
          f"migrations {c['python_files_migrations']}, toolbase {c['python_files_toolbase']}")
    print(f"imports into backend: {c['imports_backend']} (relative imports anywhere: {c['imports_relative']})")
    print(f"test helper imports: tests/_*.py helpers {c['imports_tests_helper']}, other test modules {c['imports_tests_module']}, "
          f"scripts modules {c['imports_scripts']}, toolbase modules {c['imports_toolbase']}; names that cannot be checked (dynamic modules): {c['names_unverifiable']}")
    print(f"bare imports of repository modules listed in BARE_REPO_MODULES: {c['imports_bare_listed']} "
          f"({len(BARE_REPO_MODULES)} names)")
    print(f"string targets: {c['string_targets']} (modules {c['string_targets_modules']}, names {c['string_targets_names']}, "
          f"unverifiable {c['string_targets_unverifiable']}, intended fakes {c['string_targets_intended_fakes']})")
    print(f"frontend: files src {c['frontend_files_src']}, tests {c['frontend_files_tests']}; relative imports src "
          f"{c['frontend_relative_imports_src']}, tests {c['frontend_relative_imports_tests']}, literal import() in src "
          f"{c['frontend_dynamic_imports']}; src file edges {c['frontend_src_edges']}; static import cycles {c['frontend_cycles']} "
          f"(at most {MAX_FRONTEND_CYCLES})")
    for members in report.cycles:
        print(f"  cycle: {' -> '.join(members)}")
    print(f"test modules checked for duplicate test names: {c['test_modules']}")
    print("not checked:")
    for item in NOT_CHECKED:
        print(f"  - {item}")
    verdict = "static imports OK" if not report.problems else f"{len(report.problems)} problem(s)"
    print(f"{verdict} in {report.seconds:.1f}s ({root})")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fail when a Python import, test helper import, string patch target or frontend "
                                                 "relative import no longer resolves, when frontend/src gains an import cycle, or when "
                                                 "a test module defines the same test twice.")
    parser.add_argument("--repo", type=Path, default=None, help="repository to check (default: the Git work tree of this folder)")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    try:
        root = repo_root(args.repo if args.repo is not None else Path.cwd())
        report = check(root)
    except CheckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        _print_text(report, root)
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
