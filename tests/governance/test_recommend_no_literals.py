"""Recommended · Orchestrator 표지와 풀 자동 배정에 에이전트 · 모델 이름이 박혀 있지 않은가(D194, PRD orchestration §5.6 · 수용 기준 N3).

표지는 **계산된다** — 누가 Recommended 인지, 누가 orchestrator 자리에 모자라는지, 풀이 누구를 고르는지는 레지스트리 · 프로필 · 정책 ·
결과 지표에서 규칙으로 나온다. 코드에 이름을 박으면(예 "이 에이전트면 표지") 로스터가 바뀌어도 표지가 따라오지 않고, 같은 낱말에 손 규칙과
계산 규칙이 갈린다. 그래서 그 일을 하는 함수 · 파일의 문자열 상수에 다음이 없어야 한다:

- 추적 레지스트리의 이름 그대로 — 로스터 id · 모델 엔트리 id · 서브모델 · `cli_model` · `api.model`(이 시험이 레지스트리에서 읽는다)
- 모델 계열 낱말(아래 FAMILY — 레지스트리가 바뀌어도 새로 생기는 이름을 잡으려고 둔 목록)

제한 모델(Fable · 별칭)을 빼는 규칙도 이름이 아니라 한 곳(`profile_sources.is_restricted_model_token`)과 카탈로그의 선언으로 잰다.
"""
from __future__ import annotations

import ast
import json
import re

import pytest

from _paths import REPO_ROOT
from _models import load_models

FAMILY = ("claude", "gpt", "gemini", "kimi", "grok", "deepseek", "fable", "opus", "sonnet", "haiku", "codex", "hermes",
          "qwen", "llama", "mistral", "cursor", "opencode", "antigravity")

# (파일, 함수 · 상수 이름들) — 표지 · 자격 · 풀 배정을 계산하거나 그리는 자리
PY_TARGETS = {
    "backend/agent_profiles.py": (
        "is_eligible_for_recommendation", "_compute_recommendations_for_profiles", "recommendations",
        "attach_roster_recommendations", "attach_model_recommendations", "orchestrator_fit", "roster_eligibility",
        "attach_roster_eligibility", "ORCHESTRATOR_FIT_MESSAGES",
    ),
    "backend/assignment.py": (
        "pool_drop_message", "pool_cell_facts", "pool_drop_reason", "_pool_rate", "pool_cell_evidence",
        "pool_public_metric", "_pool_pinned", "_band_sort", "_pool_route_id", "pool_assign", "_POOL_DROP_MESSAGES",
    ),
    "backend/executor/team_runner.py": (
        "_pool_candidates", "_cell_facts", "_pool_facts", "_pool_task_kind", "_pool_decisions", "_route_summary",
        "_apply_route", "_refresh_brief_facts", "_brief_facts_for", "_pool_brief_lines", "_pool_brief", "_dispatch_brief",
        "_BRIEF_REASON",
    ),
    "backend/graph_util.py": ("orchestrator_roles",),
}
# (파일, 내보낸 함수 · 상수 이름들 — None 이면 파일 전체)
JS_TARGETS = {
    "frontend/src/lib/agentPick.js": None,
    "frontend/src/lib/models.js": ("recommendedBadge",),
    "frontend/src/lib/graph.js": ("orchestratorRoles",),
    "frontend/src/lib/graphEdit.js": ("offWhenOrchestrating", "spawnLeaders"),
    "frontend/src/components/canvas/BlockTile.jsx": ("ORCHESTRATOR_HINT", "OrchestratorMark"),
}


def _registry_names() -> set[str]:
    names: set[str] = set()
    for f in (REPO_ROOT / "registry" / "roster").glob("*.json"):
        doc = json.loads(f.read_text(encoding="utf-8"))
        if doc.get("id"):
            names.add(str(doc["id"]).lower())
    for m in load_models():
        for v in (m.get("id"), m.get("cli_model"), (m.get("api") or {}).get("model"), *(m.get("submodels") or [])):
            if isinstance(v, str) and v.strip():
                names.add(v.strip().lower())
    return names


NAMES = _registry_names()


def _hits(text: str) -> list[str]:
    low = text.lower()
    out = [n for n in NAMES if low == n]
    words = re.sub(r"\\[a-z]", " ", low)                    # 정규식 이스케이프(`\b` 등)가 낱말에 붙어 경계를 가리지 않게
    out += [f for f in FAMILY if re.search(rf"(?<![a-z]){f}(?![a-z])", words)]
    return out


def _py_strings(node: ast.AST) -> list[str]:
    """코드의 문자열 상수 — docstring(설명 글)은 빼고."""
    docs: set[int] = set()
    for n in ast.walk(node):
        body = getattr(n, "body", None)
        if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) and body
                and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            docs.add(id(body[0].value))
    return [c.value for c in ast.walk(node)
            if isinstance(c, ast.Constant) and isinstance(c.value, str) and id(c) not in docs]


@pytest.mark.parametrize("path", sorted(PY_TARGETS))
def test_backend_recommendation_and_pool_code_names_no_agent_or_model(path):
    tree = ast.parse((REPO_ROOT / path).read_text(encoding="utf-8"))
    wanted = set(PY_TARGETS[path])
    found: dict[str, list[str]] = {}
    for n in ast.walk(tree):
        name = None
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = n.name
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            name = next((t.id for t in targets if isinstance(t, ast.Name) and t.id in wanted), None)
            if name is None:
                name = next((t.attr for t in targets if isinstance(t, ast.Attribute) and t.attr in wanted), None)
        if name in wanted:
            found[name] = [s for s in _py_strings(n) for _ in _hits(s)]
    assert set(found) == wanted, f"{path}: 함수 · 상수를 못 찾았다 — {sorted(wanted - set(found))} (이름이 바뀌면 이 표를 고친다)"
    bad = {k: v for k, v in found.items() if v}
    assert not bad, f"{path}: 에이전트 · 모델 이름 리터럴 {bad}"


_JS_STRING = re.compile(r"'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|`(?:\\.|[^`\\])*`|/(?![/*])(?:\\.|[^/\\\n])+/[a-z]*")


def _js_slice(text: str, name: str) -> str:
    m = re.search(rf"^(?:export\s+)?(?:const|function)\s+{re.escape(name)}\b", text, re.M)
    assert m, f"{name} 을 못 찾았다(이름이 바뀌면 이 표를 고친다)"
    end = re.search(r"^\S", text[m.end():], re.M)          # 다음 최상위 문장까지
    return text[m.start(): m.end() + (end.start() if end else len(text))]


@pytest.mark.parametrize("path", sorted(JS_TARGETS))
def test_frontend_badge_code_names_no_agent_or_model(path):
    text = (REPO_ROOT / path).read_text(encoding="utf-8")
    names = JS_TARGETS[path]
    chunks = [text] if names is None else [_js_slice(text, n) for n in names]
    lines = [ln for chunk in chunks for ln in chunk.splitlines() if not ln.strip().startswith(("//", "*", "/*"))]
    bad = [lit for ln in lines for lit in _JS_STRING.findall(ln) for _ in _hits(lit.strip("'\"`/"))]
    assert not bad, f"{path}: 에이전트 · 모델 이름 리터럴 {bad}"


def test_the_scan_sees_a_planted_name():
    """검사가 헛돌지 않는가 — 레지스트리의 이름 하나를 심은 조각은 걸려야 한다."""
    sample = next(iter(sorted(NAMES)))
    assert _hits(sample)
    tree = ast.parse(f"def f():\n    return x == {sample!r}\n")
    assert any(_hits(s) for s in _py_strings(tree))
    assert _JS_STRING.findall(f"const a = b === '{sample}'") and _hits(sample)
    # 지운 옛 줄(모델 계열을 정규식으로 거르던 것)이 돌아오면 걸린다
    old = r"if (!submodel || /\bfable\b/i.test(String(submodel))) return null"
    assert any(_hits(lit.strip("'\"`/")) for lit in _JS_STRING.findall(old))
