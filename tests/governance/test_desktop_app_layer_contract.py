"""데스크톱 셸 · 앱 층 경로 계약(D145 · D146): 셸과 스테이징 스크립트가 글자로 부르는 백엔드 경로가 추적 트리에 실재하는가.

설치본의 앱 층(`resources/app`)은 작업 트리가 아니라 `git archive` 에서 `desktop/release-hygiene.json` 의 `app_layer` 만 모은 폴더이고,
셸 `desktop/src/backend.js` 는 그 위에서 동봉 파이썬으로 `python -m backend.serve` 를 띄운다. 이 사슬의 고리는 모두 글자다. 런타임 층의
`._pth` 가 `..\\app` 을 경로에 올리고(`desktop/scripts/stage-runtime.mjs`), electron-builder 훅(`desktop/scripts/before-pack.cjs`)이
스테이징된 `backend/main.py` 를 요구하고, 백엔드 모듈은 `Path(__file__).resolve().parents[N]` 으로 앱 층 뿌리를, `with_name(...)` 으로 곁의
파일을 찾는다. 백엔드 파일을 옮기거나 한 단계 깊이 넣는 변경은 pytest 를 모두 초록으로 남긴 채 이 고리를 끊을 수 있다. 깨지는 것은 릴리스
빌드나 설치본의 첫 기동이라, 그때는 병합된 지 오래다. 이 파일이 그 고리를 트리와 대조한다.

node 없이 정규식과 파일 읽기(표준 라이브러리 `tokenize` 포함)만 쓰고(그래서 `tests/conftest.py` 의 frontend_tools 목록에 들지 않는다)
백엔드를 import 하지 않는다. 경로가 있는지는 `git ls-files` 의 글자 그대로(대소문자 구분)와 디스크를 함께 본다. 앱 층이 커밋된 트리에서
오므로 추적되지 않은 파일은 설치본에 없고, 글자로 재면 Windows 의 대소문자 무시 파일 시스템이 리눅스 CI 와 다른 답을 내지 않는다. 읽기가
낡아 검사가 빈 목록으로 통과하지 않게, 각 검사는 지금 트리에서 알려진 항목을 찾았는지도 함께 잰다. 그 항목(파일 경로 · 함수)을 옮기는 PR 은
이 파일의 표를 같은 PR 에서 고친다.

Python 파일은 물리 줄이 아니라 논리 줄로 읽는다. `tokenize` 로 주석을 버리고, 괄호 · 역슬래시로 여러 줄에 나눈 식을 한 줄로 잇고,
`__file__` 을 품은 문자열(독스트링 · 인용)과 여러 줄 문자열은 빈 문자열로 바꾼 뒤 같은 정규식을 건다. 그래서 나눈 닻도 깊이를 재고, 주석 ·
독스트링 속 `Path(__file__)` 는 닻으로도 읽지 못한 꼴로도 세지 않는다. 따라가지 않는 것도 있다. 닻을 이름에 담아 뒷줄에서 이름을 붙이는
꼴은 `NAMED_TARGETS` 에 적은 자리(`db._alembic_config`)만 본다. 자기 파일 · 자기 폴더를 이름에 담거나 돌려주는 꼴은 `SELF_USES` 에
선언한 자리만 받고 그 뒤의 결합은 따라가지 않으며, 선언하지 않은 꼴(`HERE = Path(__file__).resolve()` 뒤 `HERE.parents[1]`, 인자로 넘기는
`Path(__file__).parent`)은 읽지 못한 꼴로 빨갛다. 다른 모듈의 `__file__` 은 capability_tool 실행 경로만 읽는다.
`importlib.resources` 는 보지 않는다. 셸 쪽은 `desktop/src` 의 모든 `.js` 에서 `//` 주석을 뗀 줄의 라우트 글자를 읽는다.
"""
from __future__ import annotations

import functools
import io
import json
import re
import subprocess
import tokenize
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

import pytest
from _paths import REPO_ROOT
from _optional import needs, withheld

DESKTOP = REPO_ROOT / "desktop"
HYGIENE = json.loads((DESKTOP / "release-hygiene.json").read_text(encoding="utf-8"))
APP_LAYER: list[str] = HYGIENE["app_layer"]
# 아카이브한 트리에 있을 때만 실리는 선택 앱 층(Del 의 `agents`). 실리는 자리인지는 함께 재고, 트리에 있어야 하는지는 재지 않는다
OPTIONAL_APP_LAYER: list[str] = HYGIENE["optional_app_layer"]
# 소스 없이 바이트코드만 싣는 우리만의 기술(D801) - 설치본은 누구나 받는 공개물이다
COMPILED_ONLY: list[str] = HYGIENE["compiled_only"]
# 앱 층 아래에 있지만 바이트코드로도 싣지 않는 것 - 우리 서버에서만 도는 셈(D774)
LEFT_OUT: list[str] = HYGIENE["left_out"]
# 그 표의 일곱: 고르는 기준과 셈 · 전문 도구의 표 · 도구를 짓는 작업대 · 에이전트를 시험하고 견주는 셈 · 나누고 배분하고 합치는 엔진 · 전문가를 짓는 방법 · Labs. 파일을 옮기면 `compiled_only` 의 꼴도 같은 PR 에서 옮긴다
OWN_METHODS = ("backend/selection/", "backend/expertise/", "backend/toolsmith/", "backend/evaluation/", "backend/swarm", "backend/executor/swarm_", "backend/agent_kit", "backend/agent_practices",
               "backend/labs/", "backend/labs_api", "backend/labs_service", "backend/insights_api",
               "backend/report_triage")
# 그 가운데 소스가 아니어서 그대로 실리는 파일 - 받는 것의 이름 · 주소 · 크기 · 해시와, 컴퓨터를 빌려주는 회사의 이름 · 공식 주소뿐이다
OWN_DATA = {"backend/labs/hosts/providers.json", "backend/labs/library/suggestions.json", "backend/labs/runtimes/engine.json", "backend/labs/training/bases.json",
            "backend/labs/training/requirements.txt", "backend/labs/training/tools.json"}
RUNTIME = json.loads((DESKTOP / "runtime.json").read_text(encoding="utf-8"))["python"]
BEFORE_PACK = (DESKTOP / "scripts" / "before-pack.cjs").read_text(encoding="utf-8")
STAGE_APP = (DESKTOP / "scripts" / "stage-app.mjs").read_text(encoding="utf-8")
STAGE_RUNTIME = (DESKTOP / "scripts" / "stage-runtime.mjs").read_text(encoding="utf-8")
BUILDER_CONFIG = (DESKTOP / "scripts" / "builder-config.cjs").read_text(encoding="utf-8")
BACKEND_JS = (DESKTOP / "src" / "backend.js").read_text(encoding="utf-8")
# 라우트 골든은 읽기만 한다. 다시 굽는 것은 tests/surface/test_route_order_golden.py 의 일이다
ROUTE_GOLDEN = json.loads((REPO_ROOT / "tests" / "surface" / "route_order.golden.json").read_text(encoding="utf-8"))

# stage-app.mjs 가 아카이브 밖에서 지어 staging/app 에 쓰는 자리(화면 빌드 · 씨앗 · 제3자 고지 묶음 · 성공 표지). 아래 읽기가 지금 이 넷을 찾아야 한다
STAGE_APP_OUTPUTS = {"frontend/dist", "seed", "licenses", ".nabla-app.json"}
# 같은 스크립트가 층의 바이트코드를 모아 짓는 파일(`packLayer`, D781). 이름은 짓는 쪽과 읽는 쪽이 함께 쓴다(`tests/surface/test_codepack.py` 가 맞댄다)
CODE_PACK = "code.pack"
# before-pack.cjs 의 REQUIRED 가운데 아카이브한 트리에서 오는 행. 생성물이 아니므로 app_layer 아래 추적 파일이어야 한다
REQUIRED_FROM_TREE = {"backend/main.py", "pyproject.toml"}
# backend.js 가 backend.serve 에 넘기는 플래그
SHELL_FLAGS = {"--port", "--instance", "--exit-on-stdin-eof", "--nabla-names"}
# 셸이 부르는 라우트(backend.js 의 기동 확인 · 닫기 전 셈 · run 정지 · 로그인 출처, main.js 의 판 읽기, signin.js 의 콜백). 경로 변수는 `{}` 로 맞춘다
SHELL_ROUTES = {
    ("GET", "/health"),
    ("GET", "/api/runs/active"),
    ("GET", "/api/terminals"),
    # 채팅 엔진에서 도는 차례(D659 7 개정 - `?active=1`). 질의 문자열은 라우트를 고르지 않으므로 읽기가 떼고 맞댄다
    ("GET", "/api/engine/threads"),
    ("POST", "/api/runs/{}/stop"),
    ("GET", "/api/auth/status"),
    # 시스템 브라우저가 로그인 뒤 여는 이 PC 백엔드의 콜백(signin.js 의 CALLBACK_PATH). 셸이 직접 부르지는 않지만 셸이 글자로 쥔다
    ("GET", "/api/auth/callback"),
}
# 셸 파일마다 라우트 글자를 찾아야 하는 것(읽기가 낡아 다른 파일의 라우트를 못 보는 일을 막는다)
SHELL_ROUTE_FILES = {"desktop/src/backend.js", "desktop/src/main.js", "desktop/src/signin.js"}
# parents[N] 의 N 이 파일 깊이와 다른 자리. claude_cli.py 는 parents[2](= backend/)에 approval_hook.py 를 붙인다
DEPTH_EXCEPTIONS = {"backend/executor/adapters/claude_cli.py": 2}
# 닻이 있어야 하는 파일 몇(읽기가 빈 목록으로 통과하지 않게). 이름 붙은 대상의 파일과 app_layer 의 다른 최상위 폴더의 닻
KNOWN_ANCHOR_FILES = {
    "backend/db.py", "backend/model_catalog.py", "backend/platform_agents.py", "backend/version.py",
    "backend/executor/adapters/claude_cli.py", "backend/mcp/app_bridge.py", "backend/memory/bridge.py", "migrations/env.py",
}
# 닻에 붙여 앱 층 안의 파일 · 폴더를 찾는 이름: 대상 -> (그 이름을 붙이는 파일, 함수 또는 None, 그 글자의 정규식들)
NAMED_TARGETS = {
    "registry/model-catalog.json": ("backend/model_catalog.py", None,
                                    (r'FILE_NAME = "model-catalog\.json"', r'Path\(__file__\)\.resolve\(\)\.parents\[\d+\] / "registry" / FILE_NAME')),
    "agents": ("backend/platform_agents.py", None, (r'Path\(__file__\)\.resolve\(\)\.parents\[\d+\] / "agents"',)),
    "pyproject.toml": ("backend/version.py", None, (r'Path\(__file__\)\.resolve\(\)\.parents\[\d+\] / "pyproject\.toml"',)),
    "alembic.ini": ("backend/db.py", "_alembic_config", (r"root = Path\(__file__\)\.resolve\(\)\.parents\[\d+\]", r'root / "alembic\.ini"')),
    "migrations": ("backend/db.py", "_alembic_config", (r"root = Path\(__file__\)\.resolve\(\)\.parents\[\d+\]", r'root / "migrations"')),
    "backend/approval_hook.py": ("backend/executor/adapters/claude_cli.py", None,
                                 (r'Path\(__file__\)\.resolve\(\)\.parents\[\d+\] / "approval_hook\.py"',)),
}
# 모듈 곁에 with_name · with_suffix · `.parent / ...` 로 붙이는 형제 파일: (붙이는 파일, 대상)
KNOWN_SIBLINGS = {
    ("backend/builder_library.py", "backend/mcp/capability_tool.py"),
    ("backend/mcp/app_server.py", "backend/mcp/app_bridge.py"),
    ("backend/mcp/registry.py", "backend/mcp/bundle_bridge.py"),
    ("backend/memory/keys.py", "backend/memory/bridge.py"),
    ("backend/mcp_oauth.py", "backend/mcp_oauth_trusted.json"),
    ("backend/app_catalog.py", "backend/app_catalog.json"),
    ("backend/app_sources.py", "backend/app_read_only.json"),
    ("backend/hermes_import/discovery.py", "backend/hermes_import/probe.py"),
    ("backend/hermes_import/runner.py", "backend/hermes_import/wsl_run.py"),
    ("backend/eval_store.py", "backend/schema/eval.schema.json"),
    ("backend/repository_bundle_store.py", "backend/schema/repository_bundle.schema.json"),
    ("backend/roster.py", "backend/schema/agent.schema.json"),
    ("backend/schema/validator.py", "backend/schema/structure.schema.json"),
}
# 공개판에 싣는 모듈이 이름만 쥐고 공개판이 일부러 빼는 형제 파일(D663). 이 표에 없는 형제가 공개판에서 빠지면 그대로 빨강이다 - 공개판의 트리에는
# 매니페스트가 없어 '일부러 뺐다' 와 '실수로 빠졌다' 를 가를 수 없기 때문이다. 표의 경로가 정말 공개판에서 빠지는지는 dev 의 test_oss_manifest 가 잰다.
#   chat_engine.DESIGN_LAUNCHER - Del 의 설계 도구 · 앱 중계를 띄우는 MCP stdio 띄우개. MCP 가 있을 때만 부른다
#   builder_library.preset_server - MCP 모듈이 있을 때만 가져와 경로로 실행하는 도구
WITHHELD_SIBLING_TARGETS = frozenset({"backend/mcp/engine_launch.py", "backend/mcp/capability_tool.py"})
# 자기 파일 · 자기 폴더를 이름에 담거나 돌려주는 자리: (파일, 논리 줄 글자). 이 뒤의 결합은 따라가지 않으므로 선언한 자리만 받는다.
# HOOK_SCRIPT 와 TEMPLATE_SCRIPT 와 BRIDGE_SCRIPT 는 자기 파일을 `python -I` 로 다시 부르는 경로(A0-07 이 잰다)이고, guides 는 안내서 폴더 자신이다. `backend/__init__.py` 의
# `_APP` 은 스테이징이 짓는 `code.pack` 의 자리다 - 그 꾸러미를 걸기 전이라 pathlib 도 부르지 않는다(D781). workspace 의 NO_HOOKS 는 git 에 훅 자리로 주는 값이다 -
# 열지도 잇지도 않고, 꾸러미 안이라 그 파일이 디스크에 없어도 훅이 없다는 뜻은 같다(D820)
SELF_USES = {
    ("backend/__init__.py", "_APP = _os.path.dirname(_os.path.dirname(__file__))"),
    ("backend/builder_templates.py", "TEMPLATE_SCRIPT = Path(__file__).resolve()"),
    ("backend/terminal/hooks.py", "HOOK_SCRIPT = Path(__file__).resolve()"),
    ("backend/mcp/model_bridge.py", "BRIDGE_SCRIPT = Path(__file__).resolve()"),
    ("backend/guides/__init__.py", "return Path(__file__).resolve().parent"),
    ("backend/workspace.py", "NO_HOOKS = os.path.abspath(__file__)"),
}

_JS_STRING = re.compile(r"'((?:[^'\\]|\\.)*)'")
_JS_ROUTE = re.compile(r"(['\"`])(/(?:health|api/[^'\"`]+))\1")
_PY_STRING = r"(?:\"[^\"]+\"|'[^']+')"
_SEGMENTS = rf"((?:\s*/\s*{_PY_STRING})*)"
_FILE_CALL = re.compile(r"Path\(__file__\)")
_FILE_NAME_USE = re.compile(r"(?<!\w)__file__(?!\w)")
_ANCHOR = re.compile(rf"(?:\.resolve\(\))?\.parents\[(\d+)\]{_SEGMENTS}")
_WITH_NAME = re.compile(rf"(?:\.resolve\(\))?\.with_name\(({_PY_STRING})\)")
_WITH_SUFFIX = re.compile(rf"(?:\.resolve\(\))?\.with_suffix\(({_PY_STRING})\)")
_PARENT_JOIN = re.compile(rf"(?:\.resolve\(\))?\.parent((?:\s*/\s*{_PY_STRING})+)")
# 논리 줄에 남기지 않는 토큰. 주석은 버리고, 줄 끝 · 들여쓰기는 논리 줄의 경계와 머리에서 따로 다룬다
_DROP = {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING}
# 글자를 품는 토큰. 3.12 부터 f-string 의 글자 부분은 FSTRING_MIDDLE 이고 그 안의 식은 보통 토큰이다
_TEXT_TOKENS = {tokenize.STRING} | {getattr(tokenize, "FSTRING_MIDDLE", tokenize.STRING)}
_WORD = re.compile(r"\w")
_F_PREFIX = re.compile(r"(?i:r?fr?)['\"]")


@functools.lru_cache(maxsize=1)
def _tracked() -> frozenset[str]:
    """추적 파일 가운데 디스크에도 있는 것. 이름만 바꾸고 `git mv` 하지 않은 파일도, 지우고 색인에 남은 파일도 빠진다."""
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True)
    return frozenset(p for p in out.stdout.decode("utf-8").split("\0") if p and (REPO_ROOT / p).is_file())


@functools.lru_cache(maxsize=1)
def _tracked_dirs() -> frozenset[str]:
    return frozenset(str(parent) for p in _tracked() for parent in PurePosixPath(p).parents if str(parent) != ".")


def _present(rel: str) -> bool:
    """추적 파일이거나 추적 파일을 품은 폴더다."""
    return rel in _tracked() or rel in _tracked_dirs()


def _under(rel: str, entries: list[str]) -> bool:
    return any(rel == entry or rel.startswith(entry + "/") for entry in entries)


def _in_app_layer(rel: str) -> bool:
    return _under(rel, [*APP_LAYER, *OPTIONAL_APP_LAYER]) and not _under(rel, LEFT_OUT)


def _js_strings(text: str) -> list[str]:
    """작은따옴표 JS 문자열들. 겹친 역슬래시(`'..\\\\app'`)만 하나로 푼다."""
    return [m.group(1).replace("\\\\", "\\") for m in _JS_STRING.finditer(text)]


def _py_strings(text: str) -> list[str]:
    return [a or b for a, b in re.findall(r"\"([^\"]+)\"|'([^']+)'", text)]


def _required_rows() -> list[tuple[str, ...]]:
    m = re.search(r"^const REQUIRED = \[\n(.*?)^\]", BEFORE_PACK, re.S | re.M)
    assert m, "before-pack.cjs 의 REQUIRED 를 못 찾았다. 이 시험의 읽기를 고쳐라"
    rows = [tuple(_js_strings(row)) for row in re.findall(r"\[([^\[\]]*)\]", m.group(1))]
    assert rows and all(len(row) >= 3 and row[0] == "staging" for row in rows), f"REQUIRED 의 행을 읽지 못했다: {rows}"
    return rows


@dataclass(frozen=True)
class _Anchor:
    file: str
    line: int
    n: int
    segments: tuple[str, ...]


@dataclass(frozen=True)
class _Sibling:
    file: str
    line: int
    target: str


@dataclass(frozen=True)
class _FileRefs:
    anchors: tuple[_Anchor, ...]
    siblings: tuple[_Sibling, ...]
    self_uses: frozenset[tuple[str, str]]
    unknown: tuple[str, ...]


def _logical_lines(source: str) -> list[tuple[int, str]]:
    """Python 글을 논리 줄로 읽는다: (첫 물리 줄 번호, 들여쓰기를 살린 글).

    주석을 버리고, 괄호 · 역슬래시로 나눈 식을 한 줄로 잇는다. 같은 물리 줄의 토큰 사이는 원래 공백을 두고, 줄을 넘는 자리는
    낱말 둘이 붙지 않을 만큼만(빈 칸 하나 또는 없음) 띄운다. `__file__` 을 품은 문자열과 여러 줄 문자열(독스트링)은 `""` 로 바꾼다.
    경로 조각으로 붙이는 한 줄 문자열(`"registry"`, `with_name("x.py")`)은 그대로 둔다.
    """
    rows = source.splitlines()
    out: list[tuple[int, str]] = []
    parts: list[str] = []
    start = prev = None
    tail = ""   # 지금까지 이은 글의 마지막 글자
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
            if parts:
                out.append((start[0], rows[start[0] - 1][:start[1]] + "".join(parts)))
            parts, start, prev, tail = [], None, None, ""
            continue
        if tok.type in _DROP:
            continue
        text = tok.string
        # 3.11 의 f-string 은 STRING 토큰 하나라 그 안의 식을 지우지 않게 남긴다(3.12 는 식이 보통 토큰이라 같은 글이 된다)
        quoted = "__file__" in text and not (tok.type == tokenize.STRING and _F_PREFIX.match(text))
        if tok.type in _TEXT_TOKENS and (quoted or "\n" in text):
            text = '""' if tok.type == tokenize.STRING else ""
        if prev is None:
            start = tok.start
        elif prev.end[0] == tok.start[0]:
            gap = rows[tok.start[0] - 1][prev.end[1]:tok.start[1]]
            parts.append(gap if gap.isspace() else "")   # f-string 토큰의 위치가 어긋난 자리에서 원문이 새어 들지 않게
        elif _WORD.fullmatch(tail) and _WORD.match(text):
            parts.append(" ")
        parts.append(text)
        tail = text[-1:] or tail
        prev = tok
    return out


@functools.lru_cache(maxsize=None)
def _code(rel: str) -> tuple[tuple[int, str], ...]:
    return tuple(_logical_lines((REPO_ROOT / rel).read_text(encoding="utf-8")))


def _code_text(rel: str) -> str:
    """주석 · `__file__` 인용 · 독스트링을 걷은 글. 아는 글자를 찾을 때 독스트링 속 인용이 대신 맞지 않게 이것을 읽는다."""
    return "\n".join(text for _, text in _code(rel))


def _js_code(rel: str, no: int, line: str) -> str:
    """JS 한 줄에서 문자열 밖 주석을 뗀다. 줄을 넘는 블록 주석은 뒤의 코드를 놓칠 수 있어 거절한다."""
    quote, i = None, 0
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif line.startswith("//", i):
            return line[:i]
        elif line.startswith("/*", i):
            end = line.find("*/", i + 2)
            if end < 0:
                raise AssertionError(f"{rel}:{no} 에서 끝나지 않은 블록 주석")
            line = line[:i] + " " + line[end + 2:]
        i += 1
    return line


def _classify(rel: str, lines) -> _FileRefs:
    """한 파일의 논리 줄에서 `Path(__file__)` 를 꼴로 나눈다: 뿌리 닻(parents[N]), 형제 파일, 선언한 자기 사용, 그리고 읽지 못한 꼴."""
    anchors, siblings, self_uses, unknown = [], [], set(), []
    here = PurePosixPath(rel)
    for no, line in lines:
        # 가져온 모듈과 실행 파일의 일치는 test_entry_points 에서도 대조한다.
        if rel == "backend/builder_library.py" and '["-I", str(capability_tool.__file__),' in line:
            siblings.append(_Sibling(rel, no, "backend/mcp/capability_tool.py"))
            line = line.replace("str(capability_tool.__file__)", '""', 1)
        if (rel, line.strip()) in SELF_USES:
            self_uses.add((rel, line.strip()))
            continue
        calls = list(_FILE_CALL.finditer(line))
        if len(_FILE_NAME_USE.findall(line)) != len(calls):
            unknown.append(f"{rel}:{no}: {line.strip()}")
        for call in calls:
            rest = line[call.end():]
            if m := _ANCHOR.match(rest):
                anchors.append(_Anchor(rel, no, int(m.group(1)), tuple(_py_strings(m.group(2)))))
            elif m := _WITH_NAME.match(rest):
                siblings.append(_Sibling(rel, no, here.with_name(_py_strings(m.group(1))[0]).as_posix()))
            elif m := _WITH_SUFFIX.match(rest):
                siblings.append(_Sibling(rel, no, here.with_suffix(_py_strings(m.group(1))[0]).as_posix()))
            elif m := _PARENT_JOIN.match(rest):
                siblings.append(_Sibling(rel, no, here.parent.joinpath(*_py_strings(m.group(1))).as_posix()))
            else:
                unknown.append(f"{rel}:{no}: {line.strip()}")
    return _FileRefs(tuple(anchors), tuple(siblings), frozenset(self_uses), tuple(unknown))


@functools.lru_cache(maxsize=1)
def _file_refs() -> _FileRefs:
    """앱 층의 모든 추적 Python 파일을 `_classify` 로 읽어 합친다."""
    per_file = [_classify(rel, _code(rel)) for rel in sorted(p for p in _tracked() if p.endswith(".py") and _in_app_layer(p))]
    return _FileRefs(tuple(a for r in per_file for a in r.anchors), tuple(s for r in per_file for s in r.siblings),
                     frozenset(u for r in per_file for u in r.self_uses), tuple(u for r in per_file for u in r.unknown))


def _function_source(text: str, name: str) -> str:
    m = re.search(rf"^def {name}\(.*?(?=^\S|\Z)", text, re.S | re.M)
    assert m, f"함수 {name} 를 못 찾았다"
    return m.group(0)


def test_every_app_layer_entry_is_a_tracked_path():
    """`stage-app.mjs` 는 `app_layer` 를 그대로 복사하고 없는 경로에서 멈춘다. 그것은 릴리스 빌드 때라 낡은 항목을 여기서 먼저 잡는다."""
    assert APP_LAYER, "release-hygiene.json 의 app_layer 가 비었다"
    missing = [entry for entry in APP_LAYER if not _present(entry)]
    assert not missing, f"app_layer 의 항목이 추적 트리에 없다(스테이징이 멈춘다): {missing}"


@needs("backend.agent_kit", "backend.selection")
def test_our_own_methods_are_shipped_without_their_source():
    """`stage-app.mjs` 는 `compiled_only` 에 맞는 소스를 설치본에서 뺀다(D801). 새 파일이 표 밖에 생기거나 옮겨진 뒤 꼴이 낡으면 소스가 공개된다."""
    assert "packLayer(bundled, app, ['.'], ['backend', 'backend.codepack'], HYGIENE.compiled_only)" in STAGE_APP
    shipped = {rel for rel in _tracked() if _in_app_layer(rel)}
    assert not (as_is := {rel for rel in shipped if rel.startswith(OWN_METHODS) and not rel.endswith(".py")} - OWN_DATA), \
        f"소스가 아닌 파일은 그대로 실린다. 숨길 값은 모듈 안에 둔다: {sorted(as_is)}"
    own = {rel for rel in shipped if rel.startswith(OWN_METHODS)} - OWN_DATA
    hidden = {rel for rel in shipped if any(fnmatchcase(rel, pattern) for pattern in COMPILED_ONLY)} - OWN_DATA
    empty = [pattern for pattern in COMPILED_ONLY if not any(fnmatchcase(rel, pattern) for rel in hidden)]
    assert not empty, f"맞는 파일이 없는 꼴이다(스테이징이 멈춘다): {empty}"
    assert own == hidden, f"설치본에 소스가 실리는 우리만의 기술: {sorted(own - hidden)}, 표에 없는 것: {sorted(hidden - own)}"
    # 바이트코드로 돌리면 빠지는 것에 기대지 않는다 - 독스트링을 읽거나 자기 파일을 여는 모듈은 설치본에서만 깨진다
    leaning = [rel for rel in sorted(own) if re.search(r"__doc__|__file__|getsource", _code_text(rel))]
    assert not leaning, f"소스나 독스트링을 읽는다: {leaning}"


def test_what_only_macos_uses_never_reaches_the_windows_installer():
    """맥판(D832)은 같은 소스에서 나오지만 Windows 설치본의 파일은 그대로다. macOS 만 쓰는 파일은 싣지 않으므로, 싣는 코드는 그것을 macOS 의 갈래 안에서만 부른다."""
    left = HYGIENE["left_out_on"]
    assert left == {"win32": ["backend/_macos.py"]} and all(_present(entry) and _in_app_layer(entry) for entry in left["win32"])
    names = re.compile(r"^(?:from|import)\s.*\b_macos\b", re.M)
    users = [rel for rel in _tracked() if rel.endswith(".py") and _in_app_layer(rel) and names.search((REPO_ROOT / rel).read_text(encoding="utf-8"))]
    assert users == [], f"모듈을 읽는 순간 Windows 설치본이 깨진다: {users}"


def test_what_only_our_server_runs_never_reaches_the_installer():
    """선택 표를 계산하는 셈(D774)과 우리 릴레이의 관리자 자리(D897)는 앱 층 아래에 있지만 싣지 않는다. 실리는 코드가 그것을 import 하면 설치본에서만 깨진다."""
    assert LEFT_OUT == ["backend/connect_relay/insights_admin.py", "backend/selection_build"]
    assert all((_present(entry) or withheld(entry)) and _under(entry, APP_LAYER) for entry in LEFT_OUT)
    names = re.compile(r"^\s*(?:from|import)\s+(?:backend\.selection_build|backend\.connect_relay\.insights_admin|"
                       r"backend\s+import\s.*\bselection_build|backend\.connect_relay\s+import\s.*\binsights_admin)\b", re.M)
    users = [rel for rel in _tracked() if rel.endswith(".py") and _in_app_layer(rel) and names.search((REPO_ROOT / rel).read_text(encoding="utf-8"))]
    # 릴레이의 앱은 그 파일이 있을 때만 붙인다(`test_absent_admin_module_or_disabled_flag_keeps_old_routes`)
    assert users == ["backend/connect_relay/app.py"]
    assert 'if util.find_spec("backend.connect_relay.insights_admin") is not None:' in (REPO_ROOT / users[0]).read_text(encoding="utf-8")


def test_the_staged_app_files_before_pack_requires_come_from_the_app_layer():
    """before-pack 은 스테이징된 `backend/main.py` 가 없으면 빌드를 멈춘다. `backend/main.py` 를 옮기면 이 시험이 먼저 빨갛다."""
    outputs = {"/".join(_js_strings(m.group(1))) for m in re.finditer(r"path\.join\(app, ((?:'[^']*'(?:, )?)+)\)", STAGE_APP)}
    assert STAGE_APP_OUTPUTS <= outputs, f"stage-app.mjs 가 staging/app 에 짓는 자리를 못 읽었다: {sorted(STAGE_APP_OUTPUTS - outputs)}"
    rows = _required_rows()
    assert {row[1] for row in rows} <= {"app", "python"}, f"REQUIRED 에 모르는 층이 있다: {rows}"
    app_rows = ["/".join(row[2:]) for row in rows if row[1] == "app"]
    assert "packLayer(bundled, app," in STAGE_APP and CODE_PACK in app_rows, "앱 층의 바이트코드 꾸러미를 짓지 않거나 before-pack 이 그것을 요구하지 않는다"
    built = STAGE_APP_OUTPUTS | {CODE_PACK}
    from_tree = [rel for rel in app_rows if not any(rel == out or rel.startswith(out + "/") for out in built)]
    assert REQUIRED_FROM_TREE <= set(from_tree), f"REQUIRED 에서 트리에서 오는 행을 못 읽었다: {sorted(REQUIRED_FROM_TREE - set(from_tree))}"
    untracked = [rel for rel in from_tree if rel not in _tracked()]
    assert not untracked, f"before-pack.cjs 가 요구하는 스테이징 파일의 원본이 추적 트리에 없다(릴리스 빌드가 멈춘다): {untracked}"
    outside = [rel for rel in from_tree if not _in_app_layer(rel)]
    assert not outside, f"before-pack.cjs 가 요구하는 파일이 app_layer 밖이다(stage-app 이 복사하지 않는다): {outside}"


def test_the_runtime_pth_names_the_bundled_interpreter_and_reaches_the_app_layer():
    """`._pth` 의 이름과 내용이 격리와 `-m backend.serve` 를 함께 정한다. 이름이 틀리면 파이썬은 그 파일을 무시하고 사용자의 PYTHONPATH 를 읽는다."""
    pth = RUNTIME["pth"]
    major, minor = RUNTIME["version"].split(".")[:2]
    assert pth in {f"python{major}{minor}._pth", "python._pth"}, \
        f"CPython 은 DLL(python{major}{minor}.dll)이나 실행 파일과 같은 이름의 ._pth 만 읽는다. 판을 올리면 이름도 바꾼다: {pth}"
    assert ("staging", "python", pth) in _required_rows(), "before-pack.cjs 의 REQUIRED 가 runtime.json 의 python.pth 와 다른 ._pth 를 요구한다"
    assert "const SPEC = readJson(path.join(DESKTOP, 'runtime.json'))" in STAGE_RUNTIME
    assert "const RUNTIME = SPEC.python" in STAGE_RUNTIME
    assert "fs.writeFileSync(path.join(py, RUNTIME.pth), PTH.join(" in STAGE_RUNTIME, "stage-runtime.mjs 가 runtime.json 의 이름으로 ._pth 를 쓰지 않는다"
    m = re.search(r"^const PTH = \[([^\n]*)\]$", STAGE_RUNTIME, re.M)
    assert m, "stage-runtime.mjs 의 PTH 를 못 찾았다. 이 시험의 읽기를 고쳐라"
    assert "..\\app" in _js_strings(m.group(1)), "PTH 가 앱 층(..\\app)을 경로에 올리지 않는다. 설치본에서 backend 를 import 하지 못한다"
    # 런타임 층과 앱 층은 resources 아래 형제 폴더다. 그래서 python 폴더의 ..\app 이 앱 층이다
    assert "{ from: 'staging/python', to: 'python' }" in BUILDER_CONFIG and "{ from: 'staging/app', to: 'app' }" in BUILDER_CONFIG


def test_the_shell_launches_a_tracked_module_with_flags_it_declares():
    """셸은 `-m <모듈>` 과 플래그 넷을 넘긴다. 모듈 파일을 옮기거나 argparse 의 플래그 이름을 바꾸면 설치본이 뜨지 않는다."""
    m = re.search(r"const args = \[([^\]]*)\]", BACKEND_JS)
    assert m and "spawn(code.python, args, { cwd: code.appDir" in BACKEND_JS, "backend.js 의 기동 인자를 못 찾았다. 이 시험의 읽기를 고쳐라"
    items = _js_strings(m.group(1))
    assert "-m" in items, items
    module = items[items.index("-m") + 1]
    parts = module.split(".")
    candidates = ["/".join(parts) + ".py", "/".join(parts) + "/__init__.py"]
    source = next((rel for rel in candidates if rel in _tracked()), None)
    assert source, f"backend.js 가 띄우는 모듈 {module} 의 파일이 추적 트리에 없다: {candidates}"
    assert _in_app_layer(source), f"{source} 가 app_layer 밖이다"
    packages = ["/".join(parts[:i]) + "/__init__.py" for i in range(1, len(parts))]
    assert all(pkg in _tracked() for pkg in packages), f"-m {module} 이 앱 층 뿌리에서 풀리려면 꾸러미 파일이 있어야 한다: {packages}"
    passed = {item for item in items if item.startswith("--")}
    assert SHELL_FLAGS <= passed, f"backend.js 의 플래그를 못 읽었다: {sorted(SHELL_FLAGS - passed)}"
    lines = [line for line in (REPO_ROOT / source).read_text(encoding="utf-8").splitlines() if "add_argument(" in line]
    declared = {f for line in lines for f in re.findall(r"add_argument\(\s*[\"'](--[\w-]+)[\"']", line)}
    required = {f for line in lines if "required=True" in line for f in re.findall(r"add_argument\(\s*[\"'](--[\w-]+)[\"']", line)}
    assert sorted(passed - declared) == [], f"{source} 의 argparse 에 없는 플래그를 셸이 넘긴다: {sorted(passed - declared)}"
    assert sorted(required - passed) == [], f"{source} 가 요구하는 플래그를 셸이 넘기지 않는다: {sorted(required - passed)}"


def test_the_routes_the_shell_calls_are_in_the_route_golden():
    """셸은 `/health` 로 기동을 확인하고, 닫기 · 업데이트 전에 run 과 터미널을 세고 멈추며, 로그인 출처와 콜백 경로를 쥔다. `desktop/src` 전부를 읽는다."""
    found, files = set(), set()
    for rel in sorted(p for p in _tracked() if p.startswith("desktop/src/") and p.endswith(".js")):
        for no, line in enumerate((REPO_ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            code = _js_code(rel, no, line)
            for m in _JS_ROUTE.finditer(code):
                method = re.search(r"method: '([A-Z]+)'", code)
                found.add((method.group(1) if method else "GET", re.sub(r"\$\{[^}]*\}", "{}", m.group(2)).split("?", 1)[0]))
                files.add(rel)
    assert SHELL_ROUTES <= found, f"desktop/src 에서 셸의 라우트를 못 읽었다: {sorted(SHELL_ROUTES - found)}"
    assert SHELL_ROUTE_FILES <= files, f"라우트 글자를 쥔 셸 파일을 못 읽었다: {sorted(SHELL_ROUTE_FILES - files)}"
    golden = {(method, re.sub(r"\{[^}]*\}", "{}", path)) for methods, path in ROUTE_GOLDEN for method in methods.split(",")}
    missing = sorted(found - golden)
    assert not missing, f"셸이 부르는 라우트가 tests/surface/route_order.golden.json 에 없다(설치본의 셸이 그 라우트를 잃는다): {missing}"


def test_the_shell_knocks_on_the_door_the_server_opens_before_the_app():
    """앱보다 먼저 여는 문(D795)의 길은 셸과 서버가 글자 그대로 같다 — 어긋나면 셸은 앱이 다 뜰 때까지 기다리고, 창은 말없이 전만큼 느려진다. 물음표를 떼면 앱의 라우트다."""
    knocks = re.search(r"^const STARTING_ROUTE = '([^']+)'$", BACKEND_JS, re.M)
    opens = re.search(r'^STARTING = "([^"]+)"$', (REPO_ROOT / "backend" / "front_door.py").read_text(encoding="utf-8"), re.M)
    assert knocks and opens and knocks[1] == opens[1]
    assert ("GET", knocks[1].split("?", 1)[0]) in SHELL_ROUTES


def test_every_file_reference_in_the_app_layer_has_a_shape_this_test_reads():
    """읽지 못한 꼴(`.parent.parent`, `os.path.dirname(__file__)`, 이름에 담아 뒤에서 붙이는 자기 파일 · 폴더, 인자로 넘기는 `.parent`)은
    아래 두 검사를 조용히 빠져나간다. 여러 줄로 나눈 식은 논리 줄로 이어 읽고, 주석 · 독스트링 속 글자는 세지 않는다."""
    refs = _file_refs()
    assert not refs.unknown, ("이 시험이 읽지 못하는 꼴의 __file__ 참조다. 뿌리는 Path(__file__).resolve().parents[N] 으로, 곁의 파일은 "
                              "with_name(...) 으로 쓰거나, 자기 파일 · 폴더를 그대로 쓰는 자리면 SELF_USES 에 선언하고 뒤의 결합을 따로 "
                              f"재라. 아니면 이 시험의 읽기를 넓혀라: {list(refs.unknown)}")
    stale = sorted(use for use in SELF_USES - refs.self_uses if not withheld(use[0]))
    assert not stale, f"선언한 자기 사용이 더는 트리에 없다. SELF_USES 를 고쳐라: {stale}"


# 읽기 자신을 지어낸(synthetic) 글로 잰다: (글, 닻 (줄, N, 붙인 이름), 형제 대상, 읽지 못한 꼴 수). 트리는 읽지 않는다
_READER_CASES = [
    ('ROOT = (Path(__file__)\n        .resolve().parents[1])\n', [(1, 1, ())], [], 0),
    ('ROOT = Path(__file__) \\\n    .resolve().parents[1] / "registry"\n', [(1, 1, ("registry",))], [], 0),
    ('BRIDGE = (Path(__file__)\n          .resolve().with_name("x_bridge.py"))\n', [], ["backend/deep/x_bridge.py"], 0),
    ('X = (Path(__file__).parent / "schema"\n     / "x.schema.json")\n', [], ["backend/deep/schema/x.schema.json"], 0),
    ('X = 1  # Path(__file__) 는 쓰지 않는다\n# 경로는 `__file__` 로 찾지 않는다\n', [], [], 0),
    ('"""뿌리는 Path(__file__).resolve().parents[1] 로 찾지 않는다."""\nX = "__file__"\n', [], [], 0),
    ('HERE = Path(__file__).resolve()\nROOT = HERE.parents[1]\n', [], [], 1),
    ('P = os.path.join(Path(__file__).parent, "nope.json")\n', [], [], 1),
    ('P = os.path.dirname(__file__)\n', [], [], 1),
    ('P = f"{Path(__file__).parent}"\n', [], [], 1),
]


def test_the_reader_joins_split_expressions_and_skips_comments_and_quotes():
    """위 검사들이 기대는 읽기 자신의 계약. 나눈 식은 이어 읽고, 주석 · 독스트링 속 글자는 세지 않으며, 두 단계 꼴은 읽지 못한 꼴이다."""
    for source, anchors, siblings, unknown in _READER_CASES:
        refs = _classify("backend/deep/probe.py", _logical_lines(source))
        assert [(a.line, a.n, a.segments) for a in refs.anchors] == anchors, (source, refs)
        assert [s.target for s in refs.siblings] == siblings, (source, refs)
        assert len(refs.unknown) == unknown, (source, refs)


def test_the_js_comment_stripper_keeps_strings_and_drops_comments():
    assert _js_code("x.js", 1, "get('/api/a') // '/api/b'") == "get('/api/a') "
    assert _js_code("x.js", 1, "const u = 'https://example.invalid/api/c' // c") == "const u = 'https://example.invalid/api/c' "
    assert _js_code("x.js", 1, "const t = `/api/${id}/stop` // `/api/d`") == "const t = `/api/${id}/stop` "
    assert _js_code("x.js", 1, "const m = '*/*'") == "const m = '*/*'"
    assert _js_code("x.js", 1, "/* '/api/e' */get('/api/f')/* end */") == " get('/api/f') "
    with pytest.raises(AssertionError, match="블록 주석"):
        _js_code("x.js", 1, "/* '/api/e'")


def test_every_code_root_anchor_climbs_exactly_to_the_app_layer_root():
    """설치본에서 레포 뿌리는 `resources/app` 이다. 파일을 한 단계 깊이 옮기고 N 을 그대로 두면 닻이 말없이 다른 폴더를 가리킨다."""
    anchors = _file_refs().anchors
    files = {a.file for a in anchors}
    known = {rel for rel in KNOWN_ANCHOR_FILES if not withheld(rel)}      # 공개판에 없는 MCP · Del 모듈의 닻은 셀 것이 없다(D663)
    assert known <= files, f"알려진 닻을 못 읽었다: {sorted(known - files)}"
    wrong = []
    for a in anchors:
        depth = len(PurePosixPath(a.file).parts) - 1
        want = DEPTH_EXCEPTIONS.get(a.file, depth)
        if a.n != want:
            wrong.append(f"{a.file}:{a.line} parents[{a.n}], 깊이 {depth}" + (f", 선언된 예외 {want}" if a.file in DEPTH_EXCEPTIONS else ""))
    assert not wrong, f"parents[N] 의 N 이 파일 깊이와 다르다(뿌리가 아닌 폴더를 가리킨다): {wrong}"
    stale = [f"{rel} parents[{n}]" for rel, n in DEPTH_EXCEPTIONS.items() if not any(a.file == rel and a.n == n for a in anchors)]
    assert not stale, f"선언된 예외가 더는 트리에 없다. DEPTH_EXCEPTIONS 에서 지워라: {stale}"


def test_the_names_joined_to_an_anchor_exist_in_the_app_layer():
    """닻 뒤에 붙인 이름(같은 줄이든 `db._alembic_config` 처럼 뒷줄이든)이 트리에 있어야 설치본에서도 그 파일을 찾는다."""
    missing = []
    for a in _file_refs().anchors:
        parents = PurePosixPath(a.file).parents
        if a.segments and a.n < len(parents):
            target = parents[a.n].joinpath(*a.segments).as_posix()
            if not _present(target):
                missing.append(f"{a.file}:{a.line} -> {target}")
    assert not missing, f"닻에 붙인 이름이 추적 트리에 없다: {missing}"
    for target, (rel, function, patterns) in NAMED_TARGETS.items():
        if withheld(rel):           # 그 이름을 붙이는 모듈이 공개판에 없다(Del 의 `agents`, D663)
            continue
        assert _present(target), f"{rel} 가 찾는 {target} 이 추적 트리에 없다"
        assert _in_app_layer(target), f"{rel} 가 찾는 {target} 이 app_layer 밖이다(설치본에 실리지 않는다)"
        text = _code_text(rel)   # 독스트링 속 인용이 옮긴 닻 대신 맞지 않게, 주석 · 인용을 걷은 글에서 찾는다
        if function:
            text = _function_source(text, function)
        for pattern in patterns:
            assert re.search(pattern, text), f"{rel}{'::' + function if function else ''} 에서 {target} 을 붙이는 글자({pattern})를 못 찾았다. 옮겼으면 NAMED_TARGETS 를 고쳐라"


def test_the_sibling_files_named_next_to_a_module_exist():
    """`with_name` · `with_suffix` · `.parent / ...` 로 붙이는 파일은 모듈과 함께 옮겨야 한다. 하나만 옮기면 첫 호출에서 FileNotFoundError 다."""
    siblings = _file_refs().siblings
    found = {(s.file, s.target) for s in siblings}
    known = {(rel, target) for rel, target in KNOWN_SIBLINGS if not withheld(rel)}     # 공개판에 없는 MCP 모듈의 형제는 셀 것이 없다(D663)
    assert known <= found, f"알려진 형제 파일 참조를 못 읽었다: {sorted(known - found)}"
    # 공개판에서 빠져도 되는 형제는 WITHHELD_SIBLING_TARGETS 에 적은 것뿐이다(D663)
    missing = [f"{s.file}:{s.line} -> {s.target}" for s in siblings
               if not _present(s.target) and not (s.target in WITHHELD_SIBLING_TARGETS and withheld(s.target))]
    assert not missing, f"모듈 곁에 붙이는 파일이 추적 트리에 없다: {missing}"
    outside = [f"{s.file}:{s.line} -> {s.target}" for s in siblings if not _in_app_layer(s.target)]
    assert not outside, f"모듈 곁에 붙이는 파일이 app_layer 밖이다: {outside}"


def test_the_paths_stage_app_reads_from_the_archived_tree_are_tracked():
    """stage-app 은 아카이브한 트리의 `scripts/build_seed.py` · `scripts/internal_skills.py` 로 씨앗을 굽고 위생 검사 목록을 얻는다."""
    reads = {"/".join(_js_strings(m.group(1))) for m in re.finditer(r"path\.join\(src, ((?:'[^']*'(?:, )?)+)\)", STAGE_APP)}
    assert {"scripts/build_seed.py", "scripts/internal_skills.py"} <= reads, f"stage-app.mjs 의 경로를 못 읽었다: {sorted(reads)}"
    # 조합 검사(D663 OSS-C)가 읽는 둘은 dev 전용이다 - 공개판의 checkout 에는 없고 stage-app 은 그때 검사를 건너뛴다
    composition = {"scripts/oss_manifest.json", "scripts/export_oss.py"}
    assert composition <= reads, f"stage-app.mjs 가 조합 검사의 도구를 읽지 않는다: {sorted(composition - reads)}"
    # 매니페스트가 없을 때 비공개 코드가 있는지 보는 표지 셋(MCP · Del · 팀) - 공개판의 checkout 에는 없어야 건너뛴다
    private_code = {"backend/mcp", "backend/del_assistant.py", "backend/people_api.py"}
    assert private_code <= reads, f"stage-app.mjs 가 비공개 코드의 표지를 보지 않는다: {sorted(private_code - reads)}"
    missing = sorted(rel for rel in reads if not _present(rel) and not (rel in composition | private_code and withheld(rel)))
    assert not missing, f"stage-app.mjs 가 아카이브한 트리에서 읽는 경로가 추적 트리에 없다: {missing}"
