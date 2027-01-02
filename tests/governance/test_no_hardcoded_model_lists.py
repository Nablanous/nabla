"""모델 목록 · 강도 목록의 정본은 `registry/model-catalog.json` 하나다 — 코드 · 화면 · 로스터 파일에 두 번째 벌이 생기지 않게 잠근다.

모델을 따라가는 도구(24/7 추적기)가 한 곳만 고치면 되려면, 다른 곳이 모델 이름을 리터럴로 들고 있지 않아야 한다. 이 시험은 네 가지를 센다.
  1. `backend/` 의 파이썬 문자열 리터럴(독스트링 제외)에 카탈로그의 모델 id 나 벤더 모델 이름 꼴이 없다 — 아래 허용 목록의 이유 있는 둘을 빼고.
  2. `frontend/src/` 의 코드(주석 제외)에 같은 꼴의 리터럴이 없다 — 화면은 서버가 준 목록(`/api/registry/models`)을 그대로 그린다.
  3. 예전에 목록을 들고 있던 상수(`harness.MODEL_PRESETS` · `claude_cli._EFFORT_LEVELS` · `model_discovery._EFFORT_ORDER`)가 돌아오지 않는다.
  4. 추적되는 로스터 파일이 적은 모델 이름(`engine.submodels` · `engine.submodel`)은 카탈로그가 그 행에 둔 이름 안이다.
"""
from __future__ import annotations

import ast
import json
import re

from backend import model_catalog

from _models import load_models
from _paths import REPO_ROOT
from _optional import needs_seed_roster
from _repo_cache import read_text

CATALOG = model_catalog.load(use_user=False)
#: 모델이 아니라 선택 낱말인 것 — 카탈로그에도 이름으로 있어서(`auto` = Cursor 라우터, `agent-default` = 에이전트가 고른다) 리터럴로 쓰는 것이 맞다
NOT_A_MODEL = {"auto", "agent-default", "default"}
FAMILY = re.compile(r"^(claude-(opus|sonnet|haiku|fable)-\d|gpt-\d|gemini-\d|grok-\d|grok-build|kimi-code/|deepseek-(flash|v4|chat|reasoner)|"
                    r"opencode/|qwen3|fugu|big-pickle|o[134]-)")
#: 이유가 있어 남은 리터럴 — (파일, 리터럴) → 이유. 새로 늘리지 않는다: 늘리고 싶으면 카탈로그에 쓸 수 있는지 먼저 본다.
ALLOWED = {
    ("backend/assignment.py", "o1-"): "OpenAI 모델 이름 접두 → 벤더 추측 표(`_VENDOR_HINTS`) — 이름 하나가 아니라 접두 규칙이다",
    ("backend/assignment.py", "o3-"): "위와 같다",
    ("backend/assignment.py", "o4-"): "위와 같다",
    ("backend/assignment.py", "claude-opus-4-6"): "테스트 픽스처 기본값(`_make_profile`)을 알아보는 호환 분기 — 모델 목록이 아니다",
    ("backend/decision_providers.py", "gpt-6-luna"): "Decision 비용 문은 주소, 모델, 문맥 크기와 입력 백만 토큰당 단가 상한을 함께 고정한다(D921)",
    ("backend/storage.py", "claude-fable-5-1"): "Chat 기본 선택 `chat_defaults.submodel` — 목록이 아니라 정책 값 하나이고 읽는 코드도 없다. 오케스트레이션 PRD §4.5 가 "
                                                "이 값과 추적 `registry/settings.json` 을 함께 고치기로 한 자리(OR0a)라 이 PR 이 조용히 바꾸지 않는다",
}


_MODEL_IDS = frozenset(c["model"] for c in CATALOG.combos) - NOT_A_MODEL


def _model_literals_from_source(source: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    hits = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and len(n.value) <= 80 and n.value not in NOT_A_MODEL and (n.value in _MODEL_IDS or FAMILY.match(n.value))]
    if not hits:
        return []
    docs = {id(s.value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            for s in n.body if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str)}
    return [(n.lineno, n.value) for n in hits if id(n) not in docs]


def _model_literals(path) -> list[tuple[int, str]]:
    return _model_literals_from_source(path.read_text(encoding="utf-8"))


def test_the_backend_holds_no_model_name_literals_outside_the_catalog():
    found: dict[tuple[str, str], list[int]] = {}
    for path in sorted((REPO_ROOT / "backend").rglob("*.py")):
        rel = path.relative_to(REPO_ROOT).as_posix()
        for line, value in _model_literals_from_source(read_text(rel)):
            found.setdefault((rel, value), []).append(line)
    stray = {k: v for k, v in found.items() if k not in ALLOWED}
    assert not stray, ("모델 이름이 코드에 박혀 있다 — 카탈로그(registry/model-catalog.json)에 쓰고 코드는 그것을 읽게 하라: "
                       + "; ".join(f"{f}:{lines[0]} {v!r}" for (f, v), lines in sorted(stray.items())))
    assert set(ALLOWED) <= set(found), f"허용 목록에 쓰이지 않는 항목이 있다: {sorted(set(ALLOWED) - set(found))}"


JS_LITERAL = re.compile(r"""['"`](claude-(?:opus|sonnet|haiku|fable)-\d[\w.\-\[\]]*|gpt-\d[\w.\-]*|gemini-\d[\w.\-]*|grok-\d[\w.\-]*|grok-build[\w.\-]*"""
                        r"""|deepseek-(?:flash|v4[\w\-]*|chat|reasoner)|kimi-code/[\w\-]+|opencode/[\w.\-]+)['"`]""")


_JS_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_JS_LINE_COMMENT = re.compile(r"(?<!:)//.*$")


def _strip_js_comments(src: str) -> str:
    src = _JS_BLOCK_COMMENT.sub("", src)
    return "\n".join(_JS_LINE_COMMENT.sub("", line) for line in src.splitlines())


def _js_model_hits(src: str) -> list[str]:
    # 블록 주석(`/*...*/`) 제거는 양쪽 문자열을 이어 붙일 수 있으므로 `/*` 가 있으면 먼저 걷고, 줄 끝 `//` 는 새 리터럴을 만들지 못한다.
    candidate = _JS_BLOCK_COMMENT.sub("", src) if "/*" in src else src
    if not JS_LITERAL.search(candidate):
        return []
    cleaned = "\n".join(_JS_LINE_COMMENT.sub("", line) for line in candidate.splitlines()) if "//" in candidate else candidate
    return sorted({m.group(1) for m in JS_LITERAL.finditer(cleaned)})


def test_the_frontend_holds_no_model_name_literals():
    stray = {}
    for path in sorted((REPO_ROOT / "frontend" / "src").rglob("*")):
        if path.suffix in (".js", ".jsx"):
            hits = _js_model_hits(path.read_text(encoding="utf-8"))
            if hits:
                stray[path.relative_to(REPO_ROOT).as_posix()] = hits
    assert not stray, f"화면 코드에 모델 이름이 박혀 있다 — 서버가 준 카탈로그 행을 그려라: {stray}"


def test_the_old_list_constants_did_not_come_back():
    from backend import harness, model_discovery
    from backend.executor.adapters import claude_cli

    assert not hasattr(harness, "MODEL_PRESETS") and callable(harness.model_presets)
    assert not hasattr(claude_cli, "_EFFORT_LEVELS")
    assert not hasattr(model_discovery, "_EFFORT_ORDER")
    # 후보는 카탈로그에서 나온다: dsh 가 아는 공급자 이름을 가진 끝점의 현행 모델만
    wanted = {c["model"] for c in CATALOG.combos
              if (CATALOG.endpoints[c["endpoint"]].get("harness_providers") or {}).get("dsh")
              and c.get("status", "active") == "active" and not c.get("superseded_by")}
    assert {p["model"] for p in harness.model_presets()} == wanted


@needs_seed_roster
def test_tracked_roster_files_name_only_models_the_catalog_lists_for_their_row():
    rows = {r["id"]: r for r in load_models()}
    checked = 0
    for path in sorted((REPO_ROOT / "registry" / "roster").glob("*.json")):
        engine = json.loads(path.read_text(encoding="utf-8")).get("engine") or {}
        row = rows.get(engine.get("model_id"))
        names = [*(engine.get("submodels") or []), engine.get("submodel")]
        names = [n for n in names if isinstance(n, str) and n]
        if row is None or "catalog" not in row or not names:
            continue
        checked += 1
        unknown = [n for n in names if n not in row["submodels"] and n != "agent-default"]
        assert not unknown, f"{path.name}: {unknown} is not in the model catalog for '{row['id']}'"
    assert checked >= 1                                       # deepseek-v4-flash.json 이 적은 두 이름 — 시험이 헛돌지 않는다
