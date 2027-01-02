"""코어 코드가 비공개 모듈을 import 하지 못하게 막는다 — 공개(OSS) 레포로 내보낼 때 빠질 모듈에 코어가 기대면 공개판이 서지 않는다.

    python scripts/check_import_boundaries.py                    # 새 위반이 있으면 종료 코드 1 (.github/workflows/oss-guards.yml 이 PR 마다 부른다)
    python scripts/check_import_boundaries.py --write-allowlist  # 허용 목록을 지금의 위반 그대로 다시 쓴다 — 더해진 줄이 곧 새 위반이니 diff 를 읽고 커밋한다

표준 라이브러리만 쓴다(의존성을 깔지 않은 러너에서 돈다). 비공개 모듈은 유료 · 사람 여럿 · 호스티드 쪽이다.
  - 파이썬(`ast` 로 import 문을 읽는다): `backend/people*` · `backend/tenancy*` · `backend/memory/shared` · `backend/presence` · `backend/google_oidc`.
    (`backend/hosted_db` 는 D155 의 호스티드 DB 거절 안전벨트라 코어다 - Q-53 · C2-16.) 함수 안의 늦은 import 와 상대 import 도 잡는다.
  - 파이썬의 선택 꾸러미(D663, `PY_OPTIONAL`): MCP 처리 코드(`backend/mcp` · `backend/mcp_oauth*` · `backend/pc_home_door` · `backend/task_delegation` ·
    `backend/memory/mcp_tools` · `backend/hermes_import/mcp`)와 Del 모듈(`backend/platform_*` 의 Del 몫 · `backend/del_*`), 우리만의 기술(`backend/selection` · `backend/selection_build` · `backend/expertise` · `backend/toolsmith` · `backend/evaluation` · 스웜 엔진(`backend/swarm_*` 다섯과 `backend/executor/swarm_*` 여섯) · `backend/agent_kit` · `backend/agent_practices`, D801 · D774 · D804 · D805 · D806). 공개판에 싣지 않지만 코어가 "없으면 그 기능이 없다" 로 받는 모듈이라(`backend/optional_modules.py`) **모듈 맨 위의 import 만** 센다 -
    맨 위에서 부르면 공개판에서 import 부터 넘어진다. 함수 안의 늦은 import 는 그 기능을 쓸 때만 도는 설계된 길이라 세지 않는다(쓰면 그때
    `ModuleNotFoundError` 다 - 그 길이 공개판에서 넘어지는지는 `export_oss.py verify --full` 의 core-alone 시험이 잰다). **다만 입구는 센다(R4):**
    라우트 처리기(`@<라우터>.get(...)` 꼴)와 CLI 명령(`set_defaults(fn=…)`)의 그 import 가 **그 꾸러미가 있을 때만 닿는** 자리가 아니고(그 꾸러미를
    묻는 `present(…)` · 도우미의 참 가지 안이거나, 없을 때의 가지가 `return` · `raise` 로 떠난 뒤 - 아래 「입구의 늦은 import」) import 오류를 받는
    `try` 안도 아니면 간선이다. core-alone 시험은 공개판에 가는 시험만 돌리는데 그 입구의 시험은 MCP 쪽이라 공개판에 없어서, 공개판의 MCP 설정 라우트 넷과
    `nabla mcp` 가 500 · 트레이스로 넘어지는 것을 아무것도 잡지 못했다. 입구가 부르는 다른 함수 속은 따라가지 않는다 - 그 길은 공개판 흉내의 쓸기 시험이 잰다.
  - 프런트: `frontend/src/features/people` · `frontend/src/features/plan` · `frontend/src/features/team`(공유 세션 · Workspace 의 사람 여럿 화면, C2-28),
    `frontend/src/features/del` · `frontend/src/features/design-plan`(Del 화면, F5 · D663). 문법을 읽지 않는다 — 파일의 따옴표(' " `) 하나하나를 저마다 글자의
    시작으로 보고, 그 값이 그 폴더 안을 가리키면 위반이다: 그 파일에서 푼 상대 경로(`./` · `../`), Vite 뿌리(`frontend/`) 기준 `/src/…`,
    `frontend/src/features/<이름>` 을 품은 절대 경로(`/@fs/…` · `C:/…` · `file:` 주소), 그 폴더 이름을 적은 글롭(`../features/{people,plan}/*.jsx`).
    값은 실행될 때처럼 이스케이프를 풀고, 퍼센트 인코딩 · 역빗금 · 질의(`?raw`) · 조각 · 마디 끝의 점과 빈칸을 걷은 꼴도 본다.
    앞을 어떻게 읽든 진짜 import 의 경로 글자는 따옴표 바로 뒤에서 시작하므로 import · export from · import() · require · import.meta.glob ·
    `new URL(…, import.meta.url)` 어느 꼴도 놓치지 않는다. 대가는 오탐이다 — 주석 · 글자 · JSX 글에 따옴표로 적은 경로도 센다. 그런 언급은
    따옴표 없이 적거나, 그럴 수 없으면 허용 목록에 까닭을 단 줄로 넣는다.

검사하지 않는 것:
  - 비공개 모듈 자신 — 그 안끼리의 import 는 같이 빠진다.
  - 공개판에 가지 않는 파일 — 뿌리에 내보내기 매니페스트(`scripts/oss_manifest.json`)와 이 스크립트 옆의 `export_oss.py` 가 있으면(dev 체크아웃)
    매니페스트가 내보내는(`open` · `overlay`) 파일만 잰다(C2-20, D663). 빠지는 파일은 공개판에 없으니 그 import 는 공개판을 넘어뜨리지 않는다.
    내보낸 트리 · 공개 저장소에는 매니페스트가 없으므로 모든 파일을 잰다.
  - 그 모듈의 시험 — `tests` · `test` 폴더 안에서 파일 이름에 그 모듈의 낱말(`people` · `tenancy` · `memory_shared` · `presence` ·
    `plan`)이 든 파일은 그 모듈을 import 해도 된다(모듈과 같이 옮겨 간다). 다른 비공개 모듈까지 풀어 주지는 않는다.
  - 이름을 적지 않고 고르는 import — 파이썬의 이름으로 부르는 동적 import(`importlib.import_module("…")`), 프런트의 폴더 이름 자리가 와일드카드 ·
    템플릿 구멍인 글롭(`import.meta.glob('./features/*/tab.jsx')` · `` import(`./features/${name}/index.js`) ``), 식으로 지은 경로(`'./features/' + x`).
    `backend.memory.policy.load_shared()` 처럼 있는 것을 골라 부르는 것이 설계된 연결 자리이고, 모듈이 없으면 고를 것이 줄 뿐 코어가 서지
    못하는 것은 아니다. 프런트의 Vite 별칭은 엔진 웹(`runtime/apps/web`)을 가리키는 `@nabla-engine/web/native` 하나이고 tsconfig paths 는
    런타임 자기 tsconfig 아래 파일에만 걸린다(D685 M3) — 비공개 폴더로 가는 별칭을 들이면 `js_private_folders` 가 그 이름도 풀어야 한다.
    다만 **입구 함수 안**에서 이름을 글자(또는 모듈 상수)로 적은 `importlib.import_module("…")` · `__import__("…")` 는 선택 꾸러미의 늦은 import 와
    같이 센다(R4 재검 셋째) - 입구에서는 그 꼴도 묻지 않고 부르면 공개판에서 넘어진다. 입구 밖의 이름 import 는 여전히 세지 않는다.

허용 목록(`scripts/import_boundary_allowlist.txt`)은 이 검사를 들일 때(2026-10-27) 이미 있던 간선 `<파일> -> <비공개 모듈>` 이다. 새 import 를
위해 줄을 더하지 말고 지워 나간다. 프런트에서 import 가 아닌 언급이 걸려 따옴표를 뺄 수 없을 때만 그 줄 끝에 `# 까닭` 을 달아 더한다(그 줄은
그 파일의 그 폴더를 통째로 풀어 주니 언급을 지울 수 있으면 지운다). 목록에 있는데 더는 없는 간선은 알리기만 한다 — 다른 PR 이 import 를 걷어
냈다고 그 PR 을 빨갛게 하지 않으려는 것이다. 간선의 단위는 (파일, 모듈)이다 — 줄 번호를 적으면 상관없는 수정마다 목록이 낡는다.
"""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ProcessPoolExecutor
import functools
import os
import posixpath
import re
import subprocess
import sys
import unicodedata
import warnings
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import unquote

REPO = Path(__file__).resolve().parents[1]
ALLOWLIST_NAME = "scripts/import_boundary_allowlist.txt"

# 비공개 파이썬 모듈 — (점 이름의 꼴, 그 모듈의 시험 파일 이름에 드는 낱말). 꼴은 점으로 끊은 앞부분 전체와 맞춘다(`backend.memory.shared.x` → `backend.memory.shared`).
PY_PRIVATE = (
    (re.compile(r"backend\.people\w*"), "people"),
    (re.compile(r"backend\.tenancy\w*"), "tenancy"),
    (re.compile(r"backend\.memory\.shared"), "memory_shared"),
    (re.compile(r"backend\.presence"), "presence"),
    (re.compile(r"backend\.google_oidc"), "google_oidc"),
)
# 선택 꾸러미 — 같은 꼴의 (점 이름의 꼴, 시험 낱말)이지만 모듈 맨 위의 import 만 간선이다(머리말 참고). 목록은 매니페스트가 빼는 MCP · Del 모듈과 같다
# (tests/governance/test_import_boundaries.py 가 잰다)
PY_OPTIONAL = (
    (re.compile(r"backend\.mcp"), "mcp"),
    (re.compile(r"backend\.mcp_oauth\w*"), "mcp"),
    # MCP 만을 위한 표면 넷(매니페스트의 같은 줄) - 컴퓨터가 게이트웨이에 거는 호출의 답(D870), MCP 위임 다리, 기억의 MCP 도구, Hermes 의 MCP 가져오기
    (re.compile(r"backend\.pc_home_door"), "pc_home_door"),
    (re.compile(r"backend\.task_delegation"), "task_delegation"),
    (re.compile(r"backend\.memory\.mcp_tools"), "mcp"),
    (re.compile(r"backend\.hermes_import\.mcp"), "mcp"),
    (re.compile(r"backend\.platform_(?:agents|api|candidates|drafts|edit|roles|skills|tools)"), "platform"),
    (re.compile(r"backend\.del_\w+"), "del"),
    # 우리만의 기술(D801) - 없는 설치는 예전 규칙으로 고른다. 뒤의 것은 우리 서버에서만 돌아 설치본에도 없다(D774)
    (re.compile(r"backend\.selection"), "selection"),
    (re.compile(r"backend\.selection_build"), "selection"),
    (re.compile(r"backend\.expertise"), "expertise"),
    (re.compile(r"backend\.toolsmith"), "toolsmith"),
    (re.compile(r"backend\.evaluation"), "evaluation"),
    (re.compile(r"backend\.swarm_(?:ledger|plan|launch|git|room)"), "swarm_engine"),
    (re.compile(r"backend\.executor\.swarm_(?:codex|engine|folders|record|resume|seats)"), "swarm_engine"),
    (re.compile(r"backend\.agent_(?:kit|practices)"), "agent_kit"),
    (re.compile(r"backend\.installed_skills"), "agent_kit"),
    # 관리자 앱은 공식 설치본에만, 관리자 서버는 우리 릴레이에만 있다(D897).
    (re.compile(r"backend\.(?:insights_api|report_triage)"), "insights"),
    (re.compile(r"backend\.connect_relay\.insights_admin"), "insights"),
    # Nabla Labs(D810) - 계약을 읽는 `backend.labs_descriptor` 는 코어의 것이라 들지 않는다
    (re.compile(r"backend\.labs(?:_api|_service)?"), "labs"),
)
# 위 모듈을 정적으로 import 하는 파일이면 (NFKC 로 접은 뒤) 반드시 든 글자 — 하나도 없는 파일은 파싱하지 않는다(대부분이 그렇다)
_PY_PRIVATE_WORDS = ("people", "tenancy", "shared", "presence", "google_oidc", "mcp", "pc_home_door", "platform_", "del_", "delegation", "selection", "expertise", "toolsmith", "evaluation", "swarm_", "agent_kit", "agent_practices", "installed_skills", "labs", "insights", "report_triage")
# 비공개 프런트 폴더 — (레포 기준 폴더, 그 폴더의 시험 파일 이름에 드는 낱말)
JS_PRIVATE = (
    ("frontend/src/features/people", "people"),
    ("frontend/src/features/plan", "plan"),
    ("frontend/src/features/team", "team"),
    ("frontend/src/features/del", "del"),
    ("frontend/src/features/design-plan", "design_plan"),
    ("frontend/src/features/labs", "labs"),
    ("frontend/src/features/admin", "admin"),
)
JS_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
# 비공개 폴더 안을 가리키는 값은 그 폴더 이름을 글자로 적는다(퍼센트 인코딩이면 `%` 가 있다) — 둘 다 없는 값(거의 전부다)은 풀어 보지 않는다
_JS_PRIVATE_NAMES = tuple(folder.rsplit("/", 1)[-1] for folder, _ in JS_PRIVATE)
_JS_PRIVATE_RE = re.compile("|".join(re.escape(name) for name in _JS_PRIVATE_NAMES), re.IGNORECASE)
_TEST_DIRS = frozenset({"tests", "test"})
_WALK_SKIP = frozenset({".git", "node_modules", ".venv", "__pycache__", "dist", "dist-lan"})

HEADER = (
    "# 코어 → 비공개 모듈 import 가운데 이 검사를 들일 때(2026-10-27) 이미 있던 것 — scripts/check_import_boundaries.py 가 읽는다.\n"
    "# 새 import 를 위해 줄을 더하지 않는다. 의존을 걷어 내면 그 줄을 지운다. 형식: <import 하는 파일> -> <비공개 모듈 또는 폴더>\n"
    "# 프런트는 따옴표로 적은 경로를 다 센다. import 가 아닌 언급이 걸렸는데 따옴표를 뺄 수 없을 때만 줄 끝에 `# 까닭` 을 달아 더한다.\n"
)


@dataclass(frozen=True, order=True)
class Edge:
    importer: str   # 레포 기준 경로(슬래시)
    target: str     # 비공개 모듈의 점 이름(파이썬) 또는 레포 기준 폴더(프런트)

    def line(self) -> str:
        return f"{self.importer} -> {self.target}"


# ── 판정 ───────────────────────────────────────────────────────────────
def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def is_test_of(rel: str, word: str) -> bool:
    """시험 폴더(`tests` · `test`) 안의 파일이고 이름에 그 비공개 모듈의 낱말이 낱말째 들었는가 — 모듈과 같이 옮겨 갈 시험이다."""
    parts = rel.split("/")
    if not any(part.lower() in _TEST_DIRS for part in parts[:-1]):
        return False
    name, want = _words(parts[-1]), _words(word)
    return any(name[i:i + len(want)] == want for i in range(len(name) - len(want) + 1))


@functools.lru_cache(maxsize=8192)
def py_private(module: str) -> Optional[tuple[str, str]]:
    """점 이름 → (비공개 모듈, 낱말). 비공개(선택 꾸러미 포함)가 아니면 None."""
    if not module.startswith("backend."):
        return None
    parts = module.split(".")
    for end in range(2, len(parts) + 1):
        head = ".".join(parts[:end])
        for pattern, word in PY_PRIVATE + PY_OPTIONAL:
            if pattern.fullmatch(head):
                return head, word
    return None


def module_name(rel: str) -> str:
    """`backend/memory/shared/__init__.py` → `backend.memory.shared`."""
    parts = rel[:-len(".py")].split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


@functools.lru_cache(maxsize=4096)
def is_optional(module: str) -> bool:
    """그 비공개 모듈이 선택 꾸러미(`PY_OPTIONAL`)인가 - 모듈 맨 위의 import 만 간선이다."""
    return any(pattern.fullmatch(module) for pattern, _ in PY_OPTIONAL)


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_COMPOUND_STMTS = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith,
    ast.Try, getattr(ast, "TryStar", ast.Try), ast.FunctionDef, ast.AsyncFunctionDef,
    ast.ClassDef, ast.Match, ast.ExceptHandler, ast.match_case,
)


def module_level_nodes(tree: ast.AST):
    """import 될 때 도는 마디 - 함수 · 람다의 몸을 뺀 전부(클래스 몸 · `if` · `try` 는 import 때 돈다)."""
    stack = [tree]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(child for child in ast.iter_child_nodes(node) if not isinstance(child, _SCOPES))


def _iter_stmts(tree: ast.AST, *, skip_functions: bool = False) -> Iterable[ast.stmt]:
    """문장 자리(`body` · `handlers` · `orelse` · `finalbody` · `cases`)만 너비 우선(`ast.walk` 와 같은 깊이 · 차례)으로 걷는다 — 식 트리 안에는 import · def 문이 없다."""
    queue: deque[ast.AST] = deque([tree] if isinstance(tree, ast.stmt) else getattr(tree, "body", ()))
    while queue:
        node = queue.popleft()
        if isinstance(node, ast.stmt):
            yield node
            if skip_functions and isinstance(node, _FUNCTIONS):
                continue
        if not isinstance(node, _COMPOUND_STMTS):
            continue
        body = getattr(node, "body", None)
        if isinstance(body, list):
            queue.extend(body)
        handlers = getattr(node, "handlers", None)
        if isinstance(handlers, list):
            queue.extend(handlers)
        orelse = getattr(node, "orelse", None)
        if isinstance(orelse, list):
            queue.extend(orelse)
        finalbody = getattr(node, "finalbody", None)
        if isinstance(finalbody, list):
            queue.extend(finalbody)
        cases = getattr(node, "cases", None)
        if isinstance(cases, list):
            queue.extend(cases)


def imported_modules(tree: ast.AST, rel: str, *, module_level: bool = False) -> set[str]:
    """파일 하나가 import 하는 모듈 이름 — 함수 안의 늦은 import 와 상대 import 까지(`module_level` 이면 import 될 때 도는 것만). `from X import y` 는
    `X` 와 `X.y` 를 둘 다 낸다 (`y` 가 하위 모듈일 수 있다 — `from backend import people`). 꾸러미 밖으로 나가는 상대 import 는 풀 수 없어 건너뛴다."""
    own = module_name(rel).split(".")
    package = own if rel.rsplit("/", 1)[-1] == "__init__.py" else own[:-1]
    out: set[str] = set()
    for node in _iter_stmts(tree, skip_functions=module_level):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module.split(".") if node.module else []
            if node.level:
                if node.level > len(package):
                    continue
                base = package[:len(package) - node.level + 1] + base
            if not base:
                continue
            prefix = ".".join(base)
            out.add(prefix)
            out.update(f"{prefix}.{alias.name}" for alias in node.names if alias.name != "*")
    return out


# ── 입구의 늦은 import(R4) ─────────────────────────────────────────────────
# 선택 꾸러미의 늦은 import 는 "그 기능을 쓸 때만 돈다" 는 설계지만, 공개판이 싣는 **입구**(라우트 처리기 · CLI 명령)가 묻지 않고 부르면 사람이 그 입구를
# 부르는 순간 `ModuleNotFoundError`(HTTP 500 · 트레이스)다 - 공개판의 MCP 설정 라우트 넷과 `nabla mcp` 가 그랬다. core-alone 시험은 공개판에 가는 시험만
# 돌리고 그 입구의 시험은 MCP 쪽이라 공개판에 없으니, 그 자리는 여기서 글자로 잰다: 입구 함수 안의 선택 꾸러미 import 는 **그 꾸러미가 있을 때만 닿아야**
# 하거나 `ModuleNotFoundError` · `ImportError` 를 받는 `try` 안에 있어야 한다. 입구가 부르는 다른 함수 안의 import 는 따라가지 않는다 - 그 길은 공개판
# 흉내에서 등록된 라우트 전부와 `nabla` 하위 명령 전부를 부르는 쓸기(tests/surface/test_core_starts_without_optional_packages.py, 공개판에도 가는 시험)가 부른다.
#
# "있을 때만 닿는다" 는 물음이 import 를 **지배하는** 것이다(R4 재검 둘째, 2026-11-20). 물음을 앞줄에 적기만 하면 되던 규칙은 경고를 찍고 그냥 import 하는 꼴,
# `if present(X): pass` 뒤의 import, `else` 가지의 import, `True or present(X)`, 값을 뒤집어 쓴 도우미를 다 통과시켰다. 이제 import 까지 가는 길에서 아는
# 사실만 센다:
#   - `if <조건>:` 의 몸 안이면 조건이 참일 때의 사실을, `else` 안이면 거짓일 때의 사실을 안다.
#   - 같은 문장 줄에서 앞선 `if <조건>:` 의 몸이 늘 함수를 떠나면(마지막 문장이 `return` · `raise` 이고 밖의 반복으로 빠지는 `break` · `continue` 가
#     없다) 그 뒤에서는 조건이 거짓일 때의 사실을 안다(`else` 가 늘 떠나면 참일 때의 사실). 몸이 떠나지 않는 `if` 는 아무것도 알려 주지 않는다.
#   - 조건의 사실은 꼴에서 나온다: `present(X)` 가 참이면 X 가 있고 거짓이면 없다, `not` 은 뒤집는다, `A and B` 가 참이면 둘의 사실을 다 알고
#     `A or B` 가 거짓이면 둘의 사실을 다 안다. 그 밖의 경우(`and` 가 거짓, `or` 가 참)는 모든 항에 공통인 사실만 남는다 - 그래서 `True or present(X)` 는
#     아무것도 알려 주지 않는다. 그 밖의 식(비교 · 대입 · 조건식)도 아무것도 알려 주지 않는다.
#   - 앞선 문장이 부름 하나(`mcp_missing()`)면 그 부름이 무엇을 돌려주든 성립하는 사실을 안다 - 없으면 `raise` 하는 도우미만 그런 사실이 있다.
#   - `assert` 는 세지 않는다(`python -O` 가 지운다). `while` 의 몸은 조건이 참일 때의 사실을 안다.
# 물음의 이름은 글자, 또는 같은 파일 · 읽은 파일의 모듈 상수(`chat_cli.BRIDGE`)이고 그 선택 꾸러미(`optional_unit` - `backend.mcp.registry` 와
# `backend.mcp.groups` 는 둘 다 `backend.mcp`)가 import 하는 모듈의 것과 같아야 한다. 도우미는 이름이 아니라 그 모듈의 그 함수로 푼다
# (`from backend import chat_cli` 의 `chat_cli.bridge_missing` → `backend.chat_cli.bridge_missing`). 도우미로 치는 함수는 첫 문장(설명 · import 다음)의
# 꼴이 셋뿐이고, 그 꼴이 돌려주는 값과 사실의 관계를 그대로 옮긴다:
#   - `return <조건>` - 참을 돌려주면 조건이 참일 때의 사실, 거짓이면 거짓일 때의 사실.
#   - `if <조건>:` 의 몸이 `return` 없이 `raise` 로 끝난다 - 돌아오면 조건이 거짓이었다(무엇을 돌려주든).
#   - `if <조건>:` 의 몸이 같은 참 · 거짓 상수 b 만 돌려주며 끝나고, 나머지가 `not b` 만 돌려주며 늘 떠난다 - b 를 돌려주면 조건이 참이었다.
# 몸 어딘가에서 묻기만 하는 함수(`harness.validate` 꼴)는 도우미가 아니다. `async def` 와 생성기도 도우미가 아니다 - `await` 없이 부르면 몸이 돌지 않는다.
# R4 재검 셋째(2026-11-20, 독립 검토): 입구 · 도우미 · 모듈 안에서 import 가 아닌 길로 다시 묶은 이름(`present = lambda m: True`, 매개변수
# `optional_modules`, 같은 이름의 `def`)의 부름은 묻지 않은 것이다. 입구 안의 글자 이름 import(`importlib.import_module("…")` · `__import__("…")`)도
# import 문과 같이 잰다 - 조건식(`a if present(X) else b`)과 `and` · `or` 의 짧은 셈은 그 가지의 사실을 준다.
_ROUTE_DECORATORS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "api_route", "websocket", "route"})
_IMPORT_ERRORS = frozenset({"ModuleNotFoundError", "ImportError"})
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_LOOPS = (ast.For, ast.AsyncFor, ast.While)
PRESENT = "backend.optional_modules.present"
NOTHING: frozenset = frozenset()


@dataclass(frozen=True)
class Guard:
    """도우미 하나 - 그 부름이 참 · 거짓을 돌려줄 때 아는 사실. 사실은 (선택 꾸러미, 있는가) 의 묶음이다.
    없으면 `raise` 하는 도우미는 둘이 같다(돌아왔다는 것만으로 안다)."""
    true: frozenset
    false: frozenset


@dataclass
class Guards:
    """레포 전체에서 모은 도우미(`<모듈>.<함수>` → Guard)와 모듈 상수(`<모듈>.<이름>` → 글자)."""
    helpers: dict
    constants: dict


def _callee(node: ast.Call) -> str:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def optional_unit(module: str) -> Optional[str]:
    """그 모듈이 속한 선택 꾸러미(`backend.mcp.registry` → `backend.mcp`). 선택 꾸러미가 아니면 None."""
    hit = py_private(module)
    return hit[0] if hit and is_optional(hit[0]) else None


def _dotted(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def bindings(tree: ast.AST, rel: str) -> dict[str, str]:
    """그 파일의 import 가 묶은 이름 → 그 이름이 가리키는 점 이름(모듈 또는 모듈의 속성). 함수 안의 늦은 import 도 센다 - 입구는 대개 도우미 모듈을
    함수 안에서 부른다. 같은 이름을 다르게 묶은 자리가 여럿이면 마지막 것이다."""
    own = module_name(rel).split(".")
    package = own if rel.rsplit("/", 1)[-1] == "__init__.py" else own[:-1]
    out: dict[str, str] = {}
    for node in _iter_stmts(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    out[alias.asname] = alias.name
                else:
                    out[alias.name.split(".")[0]] = alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            base = node.module.split(".") if node.module else []
            if node.level:
                if node.level > len(package):
                    continue
                base = package[:len(package) - node.level + 1] + base
            for alias in node.names:
                if alias.name != "*":
                    out[alias.asname or alias.name] = ".".join(base + [alias.name])
    return out


def _qualify(node: ast.AST, names: dict[str, str], own: str) -> Optional[str]:
    """식(`chat_cli.bridge_missing` · `present` · `BRIDGE`)이 가리키는 점 이름 - import 로 묶인 이름은 그 대상으로, 아니면 이 모듈의 이름으로 푼다."""
    dotted = _dotted(node)
    if not dotted:
        return None
    head, _, rest = dotted.partition(".")
    if head in names:
        return names[head] + (f".{rest}" if rest else "")
    return f"{own}.{dotted}"


def module_constants(tree: ast.AST, rel: str) -> dict[str, str]:
    """모듈 맨 위의 `<이름> = "<글자>"` - `present(BRIDGE)` 의 이름을 푼다."""
    own = module_name(rel)
    return {f"{own}.{target.id}": node.value.value for node in getattr(tree, "body", []) if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
            for target in node.targets if isinstance(target, ast.Name)}


@dataclass(frozen=True)
class _Scope:
    """한 파일에서 식을 읽을 때 쓰는 것 - import 로 묶인 이름, 이 모듈의 이름, 모듈 상수, 도우미."""
    names: dict
    own: str
    constants: dict
    helpers: dict


def _asked_unit(node: ast.AST, scope: _Scope) -> Optional[str]:
    """`present(<이름>)` 부름이면 그 이름의 선택 꾸러미 - 다른 부름이거나 이름을 풀 수 없으면 None."""
    if not (isinstance(node, ast.Call) and _qualify(node.func, scope.names, scope.own) == PRESENT and len(node.args) == 1 and not node.keywords):
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return optional_unit(arg.value)
    target = _qualify(arg, scope.names, scope.own)
    return optional_unit(scope.constants[target]) if target in scope.constants else None


def facts(test: ast.AST, value: bool, scope: _Scope) -> frozenset:
    """식 `test` 의 참 · 거짓이 `value` 일 때 아는 사실 - (선택 꾸러미, 있는가) 의 묶음. 꼴이 보장하지 않는 것은 넣지 않는다(위 설명)."""
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return facts(test.operand, not value, scope)
    if isinstance(test, ast.BoolOp):
        parts = [facts(item, value, scope) for item in test.values]
        if isinstance(test.op, ast.And) == value:            # `and` 가 참 · `or` 가 거짓 - 모든 항이 그 값이다
            return frozenset().union(*parts)
        return frozenset.intersection(*parts)                # 어느 한 항만 그 값이다 - 모두에 공통인 것만 안다
    if isinstance(test, ast.Call):
        unit = _asked_unit(test, scope)
        if unit:
            return frozenset({(unit, value)})
        helper = scope.helpers.get(_qualify(test.func, scope.names, scope.own) or "")
        if helper:
            return helper.true if value else helper.false
    return NOTHING


def _escapes(stmts: list) -> bool:
    """문장 줄 안에 그 줄을 감싼 반복으로 빠지는 `break` · `continue` 가 있는가 - 줄 안에서 연 반복의 몸 속 것은 그 반복의 것이다(그 `else` 속 것은 아니다)."""
    stack = list(stmts)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Break, ast.Continue)):
            return True
        if isinstance(node, _SCOPES + (ast.ClassDef,)):
            continue
        if isinstance(node, _LOOPS):
            stack.extend(node.orelse)
            continue
        stack.extend(child for child in ast.iter_child_nodes(node) if isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)))
    return False


def _returns(stmts: list) -> list[ast.Return]:
    """문장 줄 안의 `return` - 안에서 연 함수 · 클래스의 것은 뺀다."""
    out, stack = [], list(stmts)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Return):
            out.append(node)
        elif not isinstance(node, _SCOPES + (ast.ClassDef,)):
            stack.extend(child for child in ast.iter_child_nodes(node) if isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)))
    return out


def leaves(stmts: list) -> bool:
    """그 문장 줄이 늘 함수를 떠나는가 - 마지막 문장이 `return` · `raise` 이고 밖의 반복으로 빠지는 `break` · `continue` 가 없다."""
    return bool(stmts) and isinstance(stmts[-1], (ast.Return, ast.Raise)) and not _escapes(stmts)


def _bool_constant(node: Optional[ast.AST]) -> Optional[bool]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, bool) else None


#: 함수 · 모듈 안에서 다시 묶여 import 가 묶은 대상을 더는 가리키지 않는 이름이 풀리는 자리 - 어떤 점 이름과도 맞지 않는다
_LOCAL = "<rebound>"


def rebound_names(nodes: Iterable[ast.AST], *, skip: Optional[ast.AST] = None) -> set[str]:
    """import 가 아닌 길로 묶는 이름 - 대입 · 지우기 · 매개변수 · 안에서 연 함수와 클래스 · `except … as` · `match` 의 이름. 입구 · 도우미가
    `present` · `optional_modules` · 도우미 모듈의 이름을 다시 묶으면(`present = lambda m: True`) 그 이름의 물음은 import 가 묶은 것이 아니다
    (R4 재검 셋째). 안에서 연 함수의 것까지 넓게 센다 - 더 센 쪽(간선이 더 난다)으로만 틀린다."""
    out: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            out.add(node.id)
        elif isinstance(node, ast.arg):
            out.add(node.arg)
        elif isinstance(node, _FUNCTIONS + (ast.ClassDef,)) and node is not skip:
            out.add(node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            out.add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            out.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            out.add(node.rest)
    return out


def module_rebound(tree: ast.AST, names: dict[str, str]) -> set[str]:
    """import 가 묶은 이름 가운데 import 될 때 도는 자리(모듈 · 클래스 몸 · `if` · `try`)에서 다시 묶인 것 - 대입이든 `def` 든."""
    out: set[str] = set()
    for node in module_level_nodes(tree):
        out |= rebound_names([node])
        out |= {child.name for child in ast.iter_child_nodes(node) if isinstance(child, _FUNCTIONS)}
    return {name for name in out if name in names}


def shadowed(names: dict[str, str], hidden: Iterable[str]) -> dict[str, str]:
    """`names` 에서 다시 묶인 이름을 아무것도 가리키지 않게 한 사본 - 그 이름의 `present` · 도우미 부름은 묻지 않은 것이다."""
    return {**names, **{name: _LOCAL for name in hidden}}


def _generator(fn: ast.AST) -> bool:
    """몸에 `yield` 가 있는가(안에서 연 함수 · 클래스의 것은 뺀다) - 부르면 몸이 돌지 않고 생성기만 생긴다."""
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return True
        if not isinstance(node, _SCOPES + (ast.ClassDef,)):
            stack.extend(ast.iter_child_nodes(node))
    return False


def guard_helpers(tree: ast.AST, rel: str, constants: dict[str, str], helpers: Optional[dict] = None) -> dict[str, Guard]:
    """그 파일의 모듈 수준 함수 가운데 도우미 꼴(위 설명)인 것 - `<모듈>.<함수>` → Guard. 사실이 하나도 없는 함수는 도우미가 아니다.
    `async def` 와 생성기는 도우미가 아니다 - `await` 없이 부르면 몸이 돌지 않고(없어도 `raise` 하지 않는다) 그 값은 늘 참인 코루틴 · 생성기다(R4 재검 셋째)."""
    own = module_name(rel)
    names = bindings(tree, rel)
    names = shadowed(names, module_rebound(tree, names))
    raw_scope = _Scope(names, own, constants, helpers or {})
    found: dict[str, Guard] = {}
    for fn in getattr(tree, "body", []):
        if not isinstance(fn, ast.FunctionDef):
            continue
        body = [stmt for stmt in fn.body if not isinstance(stmt, (ast.Import, ast.ImportFrom))
                and not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str))]
        if not body:
            continue
        first, rest = body[0], body[1:]
        # 이름 가리기는 사실을 줄이기만 하므로, 가리기 전에 사실이 비면 본문 전체 순회를 생략한다.
        if isinstance(first, ast.Return):
            if first.value is None or not (facts(first.value, True, raw_scope) or facts(first.value, False, raw_scope)):
                continue
        elif isinstance(first, ast.If):
            if first.orelse or not leaves(first.body) or not (facts(first.test, True, raw_scope) or facts(first.test, False, raw_scope)):
                continue
        else:
            continue
        if _generator(fn):
            continue
        scope = _Scope(shadowed(names, rebound_names(ast.walk(fn), skip=fn)), own, constants, helpers or {})
        guard = None
        if isinstance(first, ast.Return) and first.value is not None:
            guard = Guard(facts(first.value, True, scope), facts(first.value, False, scope))
        elif isinstance(first, ast.If) and not first.orelse and leaves(first.body):
            inside = _returns(first.body)
            if not inside and isinstance(first.body[-1], ast.Raise):
                known = facts(first.test, False, scope)       # 돌아왔으면 조건이 거짓이었다
                guard = Guard(known, known)
            else:
                b = _bool_constant(first.body[-1].value) if isinstance(first.body[-1], ast.Return) else None
                if (b is not None and all(_bool_constant(r.value) is b for r in inside)
                        and leaves(rest) and all(_bool_constant(r.value) is (not b) for r in _returns(rest))):
                    when_true, when_false = facts(first.test, True, scope), facts(first.test, False, scope)
                    guard = Guard(when_true, when_false) if b else Guard(when_false, when_true)
        if guard and (guard.true or guard.false):
            found[f"{own}.{fn.name}"] = guard
    return found


def entry_points(tree: ast.AST, *, has_set_defaults: bool = True) -> list[ast.AST]:
    """라우트 처리기(`@<라우터>.get(...)` 꼴의 장식)와 CLI 명령(같은 파일의 `set_defaults(fn=<이름>)` 이 건 함수)."""
    commands = ({kw.value.id for n in ast.walk(tree) if isinstance(n, ast.Call) and _callee(n) == "set_defaults"
                 for kw in n.keywords if kw.arg == "fn" and isinstance(kw.value, ast.Name)}
                if has_set_defaults else set())
    return [fn for fn in _iter_stmts(tree) if isinstance(fn, _FUNCTIONS)
            and (fn.name in commands or any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in _ROUTE_DECORATORS
                                            for d in fn.decorator_list))]


def _catches_import_error(handler: ast.ExceptHandler) -> bool:
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(k, ast.Name) and k.id in _IMPORT_ERRORS for k in kinds)


_DYNAMIC_IMPORTS = frozenset({"importlib.import_module", "builtins.__import__"})


def dynamic_import(node: ast.AST, scope: _Scope) -> Optional[str]:
    """`importlib.import_module("<모듈>")` · `__import__("<모듈>")` 처럼 이름을 글자(또는 모듈 상수)로 적은 부름이면 그 모듈 - 상대 이름 · 식으로 지은
    이름은 None 이다(그 길은 위 「검사하지 않는 것」의 고르는 import 다)."""
    if not isinstance(node, ast.Call) or not node.args:
        return None
    callee = _qualify(node.func, scope.names, scope.own)
    if callee not in _DYNAMIC_IMPORTS and not (isinstance(node.func, ast.Name) and node.func.id == "__import__" and "__import__" not in scope.names):
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        name = arg.value
    else:
        name = scope.constants.get(_qualify(arg, scope.names, scope.own) or "")
    return name if isinstance(name, str) and name and not name.startswith(".") else None


def reached_imports(fn: ast.AST, scope: _Scope) -> list[tuple[ast.AST, frozenset, bool]]:
    """입구 함수 안의 import 마다 (마디, 그 자리에서 아는 사실, import 오류를 받는 `try` 의 몸 안인가). 안에서 연 함수는 사실을 물려받되(있음은 프로세스
    동안 바뀌지 않는다) `try` 는 물려받지 않는다 - 그 함수는 나중에 `try` 밖에서 불릴 수 있다."""
    found: list = []

    def walk(stmts: list, known: frozenset, caught: bool) -> None:
        for stmt in stmts:
            visit(stmt, known, caught)
            if isinstance(stmt, ast.If):
                if leaves(stmt.body):
                    known = known | facts(stmt.test, False, scope)
                if leaves(stmt.orelse):
                    known = known | facts(stmt.test, True, scope)
            elif isinstance(stmt, ast.Expr):
                known = known | (facts(stmt.value, True, scope) & facts(stmt.value, False, scope))

    def scan(node: ast.AST, known: frozenset, caught: bool) -> None:
        """식 안의 이름 import(`importlib.import_module("…")` · `__import__("…")`) - 조건식 · `and` · `or` 는 그 가지에서 아는 사실을 더한다."""
        if isinstance(node, ast.IfExp):
            scan(node.test, known, caught)
            scan(node.body, known | facts(node.test, True, scope), caught)
            scan(node.orelse, known | facts(node.test, False, scope), caught)
            return
        if isinstance(node, ast.BoolOp):
            for value in node.values:                         # `a and b` 의 b 는 a 가 참일 때만, `a or b` 의 b 는 a 가 거짓일 때만 돈다
                scan(value, known, caught)
                known = known | facts(value, isinstance(node.op, ast.And), scope)
            return
        if isinstance(node, ast.Lambda):
            scan(node.body, known, False)                     # 나중에 `try` 밖에서 불릴 수 있다(안에서 연 함수와 같다)
            return
        named = dynamic_import(node, scope)
        if named:
            found.append((ast.copy_location(ast.Import(names=[ast.alias(name=named)]), node), known, caught))
        for child in ast.iter_child_nodes(node):
            scan(child, known, caught)

    def visit(stmt: ast.AST, known: frozenset, caught: bool) -> None:
        for child in ast.iter_child_nodes(stmt):              # 문장 자신의 식(조건 · 값 · 장식 · 기본값) - 몸의 문장은 아래에서 사실과 함께 걷는다
            if not isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)):
                scan(child, known, caught)
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            found.append((stmt, known, caught))
        elif isinstance(stmt, ast.If):
            walk(stmt.body, known | facts(stmt.test, True, scope), caught)
            walk(stmt.orelse, known | facts(stmt.test, False, scope), caught)
        elif isinstance(stmt, ast.While):
            walk(stmt.body, known | facts(stmt.test, True, scope), caught)
            walk(stmt.orelse, known, caught)
        elif isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
            walk(stmt.body, known, caught or any(_catches_import_error(h) for h in stmt.handlers))
            for handler in stmt.handlers:
                walk(handler.body, known, caught)
            walk(stmt.orelse, known, caught)
            walk(stmt.finalbody, known, caught)
        elif isinstance(stmt, _FUNCTIONS):
            walk(stmt.body, known, False)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                walk(case.body, known, caught)
        else:
            for field in ("body", "orelse", "finalbody"):        # for · with · class
                inner = getattr(stmt, field, None)
                if isinstance(inner, list):
                    walk(inner, known, caught)

    walk(fn.body, NOTHING, False)
    return found


def unguarded_imports(fn: ast.AST, rel: str, names: dict[str, str], guards: Guards) -> list[tuple[ast.AST, str]]:
    """입구 함수 안의 선택 꾸러미 import 가운데 그 꾸러미가 없을 때도 닿을 수 있는 것 - (import 마디, 그 꾸러미). 닿는 길에서 그 꾸러미가 있다는 사실을
    알지 못하고(위 설명) import 오류를 받는 `try` 안도 아니다."""
    scope = _Scope(names, module_name(rel), guards.constants, guards.helpers)
    found = []
    for node, known, caught in reached_imports(fn, scope):
        if caught:
            continue
        for name in imported_modules(ast.Module(body=[node], type_ignores=[]), rel):
            unit = optional_unit(name)
            if unit and (unit, True) not in known:
                found.append((node, unit))
    return found


def python_edges(root: Path, rel: str, guards: Optional[Guards] = None, *,
                 source: Optional[bytes] = None, parsed: Optional[ast.AST] = None) -> tuple[set[Edge], Optional[str]]:
    if py_private(module_name(rel)):
        return set(), None                                   # 비공개 모듈 자신
    if source is None:
        source = (root / rel).read_bytes()
    text = source.decode("utf-8", errors="replace")
    if not text.isascii():
        text = unicodedata.normalize("NFKC", text)           # 파이썬은 이름을 NFKC 로 읽는다 — 전각 글자로 적은 people 도 people 이다
    if not any(word in text for word in _PY_PRIVATE_WORDS):
        return set(), None                                   # 정적 import 는 모듈 이름을 글자로 적는다 — 그 글자가 없으면 파싱할 것도 없다
    if parsed is not None:
        tree = parsed
    else:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")              # 잘못된 이스케이프 같은 SyntaxWarning 은 이 검사의 일이 아니다
                tree = ast.parse(source, filename=rel)
        except (SyntaxError, ValueError) as exc:
            return set(), f"{rel}: cannot parse ({type(exc).__name__}: {exc})"
    edges = set()
    top = None
    has_optional_import = False
    for name in imported_modules(tree, rel):
        hit = py_private(name)
        if not hit:
            continue
        if is_optional(hit[0]):
            has_optional_import = True
        if is_test_of(rel, hit[1]):
            continue
        if is_optional(hit[0]):
            top = imported_modules(tree, rel, module_level=True) if top is None else top
            if name not in top:
                continue                                     # 선택 꾸러미의 늦은 import - 그 기능을 쓸 때만 돈다(입구는 아래에서 따로 잰다)
        edges.add(Edge(rel, hit[0]))
    if has_optional_import or "import_module" in text or "__import__" in text:
        entries = entry_points(tree, has_set_defaults="set_defaults" in text)
        if entries:
            constants = {**(guards.constants if guards else {}), **module_constants(tree, rel)}
            asking = Guards({**(guards.helpers if guards else {}), **guard_helpers(tree, rel, constants)}, constants)
            names = bindings(tree, rel)
            names = shadowed(names, module_rebound(tree, names))
            for fn in entries:
                # 입구 안에서 다시 묶은 이름(`present = …` · 매개변수 `optional_modules`)의 물음은 import 가 묶은 것을 묻지 않는다(R4 재검 셋째)
                for _, unit in unguarded_imports(fn, rel, shadowed(names, rebound_names(ast.walk(fn), skip=fn)), asking):
                    if not is_test_of(rel, py_private(unit)[1]):
                        edges.add(Edge(rel, unit))           # 그 꾸러미를 묻지 않고 부르는 입구 - 공개판에서 부르면 넘어진다
    return edges, None


def collect_guards(root: Path, files: Iterable[str], *,
                   blobs: Optional[dict[str, bytes]] = None,
                   py_sources: Optional[dict[str, bytes]] = None,
                   py_trees: Optional[dict[str, ast.AST]] = None) -> Guards:
    """`present(` 를 적은 파이썬 파일의 도우미와 모듈 상수 - 입구가 다른 모듈의 도우미(`chat_cli.bridge_missing`)로 물어도 그 모듈의 그 함수로 알아본다."""
    parsed = []
    for rel in files:
        if not rel.endswith(".py"):
            continue
        source = blobs[rel] if blobs is not None and rel in blobs else (root / rel).read_bytes()
        if py_sources is not None:
            py_sources[rel] = source
        if b"present(" not in source:
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(source, filename=rel)
                parsed.append((rel, tree))
                if py_trees is not None:
                    py_trees[rel] = tree
        except (SyntaxError, ValueError):
            continue                                         # 파싱 오류는 `python_edges` 가 그 파일의 문제로 알린다
    constants: dict[str, str] = {}
    for rel, tree in parsed:
        constants.update(module_constants(tree, rel))
    helpers: dict[str, Guard] = {}
    for rel, tree in parsed:
        helpers.update(guard_helpers(tree, rel, constants))
    return Guards(helpers, constants)


# ── 프런트: 따옴표 속 경로 ────────────────────────────────────────────────
# 문법을 읽지 않는다. 손으로 짠 토큰 읽개는 JS · JSX · TS 의 한 자리를 잘못 읽으면(JSX 글의 `'`, `)` · `}` 뒤에서 여는 JSX …) 거기서부터 글자 ·
# 주석의 경계가 어긋나 뒤의 진짜 import 를 조용히 놓쳤고, 고칠 때마다 다른 자리가 나왔다. 여기서는 따옴표마다 그 뒤를 글자로 읽어 본다 — 자리마다
# 따로 읽으니(겹쳐 읽는다) 앞의 어떤 읽기도 뒤를 바꾸지 못하고, import 의 경로 글자는 어느 파일에서든 읽힌다. 놓침은 없고 오탐만 있다.
# 글자는 같은 따옴표나 줄 끝에서 끝난다(템플릿도 — 경로는 줄을 넘지 않는다). `\` 와 그 뒤 한 글자는 이스케이프다.
_QUOTED = re.compile(r"""(?=(['"`])((?:(?!\1)[^\\\r\n]|\\(?:\r\n|[\s\S]))*))""")
_ESCAPE = re.compile(r"\\(?:u\{([0-9A-Fa-f]+)\}|u([0-9A-Fa-f]{4})|x([0-9A-Fa-f]{2})|([0-3][0-7]{0,2}|[4-7][0-7]?)|(\r\n|[\r\n\u2028\u2029])|([\s\S]))")
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v"}
# 글롭이 되는 글자(`{` 는 템플릿 구멍 `${…}` 도 잡는다) — 그 앞의 마디까지가 고정된 경로다
_GLOB = re.compile(r"[*?\[\]{}()]")
_HOLE = re.compile(r"\$\{[^{}]*\}")


def _unescape(body: str) -> str:
    """JS 글자의 이스케이프를 실행될 때처럼 푼다 — `'./features/peo\\u0070le/x.js'` 도 people 이다."""
    def one(match: re.Match) -> str:
        brace, four, two, octal, newline, other = match.groups()
        if brace or four or two:
            code = int(brace or four or two, 16)
            return chr(code) if code <= 0x10FFFF else ""
        if octal:
            return chr(int(octal, 8))                        # 옛 8진(`\101`) — 느슨한 모드(`.cjs`)에서만 쓰인다
        return "" if newline else _SIMPLE_ESCAPES.get(other, other)
    return _ESCAPE.sub(one, body) if "\\" in body else body


def quoted_values(text: str) -> list[tuple[int, str]]:
    """(자리, 값) — 파일의 따옴표마다 그 뒤를 글자로 읽은 값(이스케이프를 푼 것). 그 따옴표가 정말 글자를 여는지는 가리지 않는다."""
    return [(match.start(), _unescape(match.group(2))) for match in _QUOTED.finditer(text)]


def _forms(value: str) -> set[str]:
    """값이 경로로 읽힐 수 있는 꼴 — 그대로, 퍼센트 인코딩을 푼 것(Node 는 경로를 URL 로 읽는다), 역빗금을 빗금으로 본 것(Windows),
    질의 · 조각을 걷은 것(`?raw` · `?url` · `#…`)."""
    forms = {value, unquote(value)}
    forms |= {form.replace("\\", "/") for form in forms}
    return forms | {re.split(r"[?#]", form, maxsplit=1)[0] for form in forms}


def _repo_path(path: str) -> str:
    """정규화해 대소문자를 접는다. 마디 끝의 점 · 빈칸은 걷는다 — Windows 는 `people.` 을 `people` 로 연다."""
    trimmed = "/".join(part if part in (".", "..") else part.rstrip(". ") for part in path.split("/"))
    return posixpath.normpath(trimmed).casefold()


def _resolve(importer: str, form: str) -> Optional[str]:
    """상대 경로(`./` · `../`)는 그 파일에서, `/…` 는 Vite 뿌리(`frontend/`)에서 푼 레포 기준 경로(접은 꼴). 둘 다 아니면 None."""
    if form.startswith(("./", "../")):
        return _repo_path(posixpath.join(posixpath.dirname(importer), form))
    if form.startswith("/") and not form.startswith("//"):
        return _repo_path("frontend" + form)
    return None


def _glob_reaches(base: str, rest: str, folder: str) -> bool:
    """고정된 앞(`base`, 레포 기준 접은 꼴) 뒤의 글롭(`rest`, 접은 꼴)이 그 폴더 안에 닿을 수 있는가 — 앞이 그 폴더 안이면 닿고, 위라면 그 폴더
    이름을 적었고 마디가 모자라지 않아야 한다. 템플릿 구멍(`${…}`)은 Vite 처럼 한 마디 와일드카드다(그 속의 이름은 적은 것이 아니다).
    `*` · `?` · `[…]` 도 `/` 를 넘지 않고, `**` · `{…}` · `(…)` 는 넘을 수 있다고 본다."""
    if base == folder or base.startswith(folder + "/"):
        return True
    rest = _HOLE.sub("*", rest)
    if not folder.startswith(base + "/") or folder.rsplit("/", 1)[1] not in rest:
        return False
    depth = folder.count("/") - base.count("/")              # 앞에서 그 폴더까지의 마디 수
    return "**" in rest or any(char in rest for char in "{(") or rest.count("/") + 1 >= depth


def js_private_folders(importer: str, value: str) -> set[tuple[str, str]]:
    """따옴표 속 값 하나가 가리킬 수 있는 (비공개 폴더, 낱말) — 그 폴더 안(폴더 자신 포함)으로 풀리는 경로, 그 폴더를 마디째 품은 경로(절대 경로 ·
    `/@fs/` · `file:` 주소), 그 폴더 이름을 적고 그 안에 닿을 수 있는 글롭 · 템플릿. 이름 자리가 와일드카드인 글롭은 고르는 것이라 세지 않는다
    (모듈 docstring). 대소문자는 접는다(Windows 체크아웃은 가리지 않는다)."""
    if not ("/" in value or "\\" in value or "%" in value):
        return set()                                         # 다른 폴더 안을 가리키려면 마디를 나눠야 한다
    folded = value.casefold()
    if "%" not in value and not any(name in folded for name in _JS_PRIVATE_NAMES):
        return set()
    hits = set()
    for form in _forms(value):
        resolved = _resolve(importer, form)
        whole = f"/{_repo_path(form)}/"
        glob = _GLOB.search(form)
        head = form[:form.rfind("/", 0, glob.start()) + 1] if glob else ""
        base = _resolve(importer, head) if head else None
        rest = form[len(head):].casefold()
        for folder, word in JS_PRIVATE:
            if ((resolved is not None and (resolved == folder or resolved.startswith(folder + "/")))
                    or f"/{folder}/" in whole
                    or (base is not None and _glob_reaches(base, rest, folder))):
                hits.add((folder, word))
    return hits


def js_mentions(text: str, importer: str) -> list[tuple[int, str, str]]:
    """(줄, 값, 비공개 폴더) — 따옴표로 적은 값 가운데 그 파일에서 비공개 폴더를 가리킬 수 있는 것. import 와 언급을 가르지 않는다."""
    if "'" not in text and '"' not in text and "`" not in text:
        return []
    if "\\" not in text and "%" not in text:
        if "/" not in text or not _JS_PRIVATE_RE.search(text):
            return []
    found = []
    if "\\\n" not in text and "\\\r" not in text:
        for lineno, line in enumerate(text.split("\n"), 1):
            if "'" not in line and '"' not in line and "`" not in line:
                continue
            if "\\" not in line and "%" not in line:
                if "/" not in line or not _JS_PRIVATE_RE.search(line):
                    continue
            for match in _QUOTED.finditer(line):
                raw = match.group(2)
                if "\\" not in raw and "/" not in raw and "%" not in raw:
                    continue
                value = _unescape(raw)
                for folder, _ in sorted(js_private_folders(importer, value)):
                    found.append((lineno, value, folder))
        return found
    for at, value in quoted_values(text):
        for folder, _ in sorted(js_private_folders(importer, value)):
            found.append((text.count("\n", 0, at) + 1, value, folder))
    return found


def js_edges(root: Path, rel: str, *, source: Optional[bytes] = None) -> tuple[set[Edge], Optional[str]]:
    if any(rel.casefold().startswith(folder + "/") for folder, _ in JS_PRIVATE):
        return set(), None                                   # 비공개 폴더 자신
    text = source.decode("utf-8", errors="replace") if source is not None else (root / rel).read_text(encoding="utf-8", errors="replace")
    words = dict(JS_PRIVATE)
    return {Edge(rel, folder) for _, _, folder in js_mentions(text, rel) if not is_test_of(rel, words[folder])}, None


def _collect_batch(args: tuple[Path, list[tuple[int, str]], Guards]) -> tuple[set[Edge], list[tuple[int, str]]]:
    root, batch, guards = args
    edges: set[Edge] = set()
    problems: list[tuple[int, str]] = []
    for idx, rel in batch:
        found, problem = python_edges(root, rel, guards) if rel.endswith(".py") else js_edges(root, rel)
        edges |= found
        if problem:
            problems.append((idx, problem))
    return edges, problems


def collect(root: Path, files: Iterable[str], *, blobs: Optional[dict[str, bytes]] = None) -> tuple[set[Edge], list[str]]:
    """(코어 → 비공개 간선, 읽지 못한 파일의 문제). `blobs` 를 주면 이미 읽은 바이트를 써서 디스크를 다시 열지 않는다."""
    files = list(files)
    workers = min(4, os.cpu_count() or 1)
    work = [(i, rel) for i, rel in enumerate(files) if rel.endswith(".py") or rel.endswith(JS_SUFFIXES)]
    if blobs is None and __name__ in ("__main__", "scripts.check_import_boundaries") and len(work) >= 128 and workers > 1:
        guards = collect_guards(root, files)
        edges, indexed = set(), []
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for found, probs in pool.map(_collect_batch, [(root, work[i::workers], guards) for i in range(workers)]):
                edges |= found
                indexed.extend(probs)
        return edges, [msg for _, msg in sorted(indexed)]
    edges = set()
    problems: list[str] = []
    py_sources: dict[str, bytes] = {} if blobs is None else blobs
    py_trees: dict[str, ast.AST] = {}
    guards = collect_guards(root, files, blobs=blobs, py_sources=py_sources if blobs is None else None, py_trees=py_trees)
    for rel in files:
        if rel.endswith(".py"):
            found, problem = python_edges(root, rel, guards, source=py_sources.get(rel), parsed=py_trees.get(rel))
        elif rel.endswith(JS_SUFFIXES):
            found, problem = js_edges(root, rel, source=blobs.get(rel) if blobs is not None else None)
        else:
            continue
        edges |= found
        if problem:
            problems.append(problem)
    return edges, problems


# ── 파일 목록 · 허용 목록 ──────────────────────────────────────────────
MANIFEST_NAME = "scripts/oss_manifest.json"


def checked_files(root: Path) -> list[str]:
    """잴 파일 - `tracked_files` 가운데 공개판에 가는 것. 뿌리에 매니페스트가 있고 이 스크립트 옆에 `export_oss.py` 가 있으면(dev 체크아웃) 매니페스트가
    내보내는 원본 경로만 남긴다(C2-20). 없으면(내보낸 트리 · 공개 저장소) 전부다. 매니페스트를 읽지 못하면 ValueError - 조용히 전부로 돌아가지 않는다."""
    files = tracked_files(root)
    manifest = root / MANIFEST_NAME
    tool = Path(__file__).with_name("export_oss.py")
    if not manifest.is_file() or not tool.is_file():
        return files
    import importlib.util

    spec = importlib.util.spec_from_file_location("_nabla_export_oss", tool)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module                          # dataclass 가 제 모듈을 찾는다
    try:
        spec.loader.exec_module(module)
        exported = set(module.Manifest.load(manifest).export_map(files).values())
    except Exception as exc:                                 # ManifestError · JSON 오류 - 무엇이든 멈춘다
        raise ValueError(f"cannot read {MANIFEST_NAME}: {type(exc).__name__}: {exc}") from None
    finally:
        sys.modules.pop(spec.name, None)
    return [rel for rel in files if rel in exported]


def tracked_files(root: Path) -> list[str]:
    """`root` 가 git 작업 트리의 꼭대기면 추적 파일(git ls-files), 아니면(내려받은 아카이브 · 다른 레포 안의 폴더) 파일 시스템을 훑는다."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True)
    except OSError:                                          # git 이 없는 기계
        top = None
    if top is not None and top.returncode == 0 and Path(top.stdout.strip()).resolve() == root.resolve():
        out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True)
        prefix = os.fspath(root) + os.sep
        return sorted(p for p in out.stdout.decode("utf-8").split("\0") if p and os.path.isfile(prefix + p))
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _WALK_SKIP]
        base = Path(dirpath).relative_to(root).as_posix()
        found += [name if base == "." else f"{base}/{name}" for name in filenames]
    return sorted(found)


def allowlist_notes(path: Path) -> dict[Edge, str]:
    """허용 목록의 간선 → 그 줄 끝 `# 까닭`(없으면 빈 글). 형식이 틀린 줄이 있으면 ValueError."""
    notes: dict[Edge, str] = {}
    if not path.is_file():
        return notes
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line, _, note = raw.partition("#")
        if not line.strip():
            continue
        importer, arrow, target = (part.strip() for part in line.partition("->"))
        if not arrow or not importer or not target:
            raise ValueError(f"{path.name} line {number}: expected '<file> -> <private module>'")
        notes[Edge(importer, target)] = note.strip()
    return notes


def read_allowlist(path: Path) -> set[Edge]:
    return set(allowlist_notes(path))


def write_allowlist(path: Path, edges: Iterable[Edge], notes: Optional[dict[Edge, str]] = None) -> None:
    """목록을 그 간선 그대로 다시 쓴다. 남는 간선의 `# 까닭` 은 옮겨 적는다 — 언급을 풀어 준 까닭이 다시 쓰기로 사라지지 않게."""
    notes = notes or {}
    body = HEADER + "".join(edge.line() + (f"  # {notes[edge]}" if notes.get(edge) else "") + "\n" for edge in sorted(edges))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body.encode("utf-8"))                   # LF 고정 — 텍스트 모드 쓰기는 Windows 에서 CRLF 가 된다


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fail when core code imports a private module (team or paid-plan code).")
    parser.add_argument("--root", type=Path, default=REPO, help="repository root (default: this checkout)")
    parser.add_argument("--allowlist", type=Path, help=f"allowlist file (default: {ALLOWLIST_NAME} under the root)")
    parser.add_argument("--write-allowlist", action="store_true",
                        help="rewrite the allowlist to exactly the current imports, keeping each kept line's '# reason'; review the diff, "
                             "an added line is a new import")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    allowlist = args.allowlist or root / ALLOWLIST_NAME
    try:
        files = checked_files(root)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    edges, problems = collect(root, files)
    for problem in problems:
        print(f"error: {problem}")
    try:
        notes = allowlist_notes(allowlist)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    if args.write_allowlist:
        write_allowlist(allowlist, edges, notes)
        print(f"wrote {len(edges)} import(s) to {allowlist}")
        return 1 if problems else 0
    allowed = set(notes)
    new = sorted(edges - allowed)
    for edge in sorted(allowed - edges):
        print(f"note: allowlisted import no longer exists, remove its line: {edge.line()}")
    for edge in new:
        print(f"error: core imports a private module: {edge.line()}")
        if edge.importer.endswith(JS_SUFFIXES):              # 프런트는 어느 줄의 따옴표 속 경로인지 짚는다 — import 인지 언급인지는 사람이 본다
            text = (root / edge.importer).read_text(encoding="utf-8", errors="replace")
            lines = sorted({line for line, _, folder in js_mentions(text, edge.importer) if folder == edge.target})
            print(f"  quoted path on line {', '.join(map(str, lines))} of {edge.importer}")
    if new:
        print(f"{len(new)} new import(s) of private modules. Core code must not depend on backend people*, tenancy*, memory.shared "
              "or presence, or on frontend/src/features/people, plan, team, del or design-plan, and must not import MCP (backend.mcp*) "
              "or Del modules at module level (import them inside the function that uses them), and a route handler or CLI command must import "
              "them only where optional_modules.present(...) has shown they are there, inside the branch where it is true or after a branch "
              "that returns or raises when it is false (so a build without them answers that the feature is not in this build): "
              "move the code next to the private module, "
              f"or have the private side call into core. {ALLOWLIST_NAME} only lists imports that existed when this check was added. "
              "Frontend files count every quoted path into those folders, comments and strings included: if a line only mentions "
              "the path, write it without quotes, or add the allowlist line with a '# reason' comment.")
    elif not problems:
        print(f"import boundaries OK: no new imports of private modules ({len(edges)} existing ones are allowlisted)")
    return 1 if new or problems else 0


if __name__ == "__main__":
    sys.exit(main())
