"""판정용 가용성 읽기는 수명(TTL)이 지난 로그인 프로브 값을 받지 않는다 - 낡은 값은 표시용 범위(`availability.display_reads`)를 연 쪽만 받는다(D642, PR #558 교차 검토 1차 P1).

실행 전 판정(HTTP `_preflight_models` · `ModelResolver.resolve` · 러너의 물러남 거르기 · 풀의 `_cell_facts`)은 모두 `storage.list_models()` → `enrich_models` →
`check_availability` → `auth_probe_state` 를 지난다. 이들은 스레드풀(`asyncio.to_thread`)에서 불리므로, 스레드에서 낡은 값을 내면 로그인한 뒤에도 옛 False 로 run 을
거절하거나 다른 등급 모델을 고르고, 로그아웃한 뒤에도 옛 True 로 들인다. 여기서는 프로브 이음매(`availability._run_auth_probe`)만 갈아끼우고, 판정은 스레드에서 부른다.
"""
from __future__ import annotations

import ast
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend import harness_catalog
from backend import availability as av
from backend.executor.model_resolver import ModelResolver

MARKER = "not logged into Antigravity"
ROWS = [
    {"id": "agy-a", "interface": "cli", "command": "agy", "tier": "mid",
     "auth_probe": {"command": ["agy", "models"], "unauthenticated_marker": MARKER, "reason": "Not logged into Antigravity"}},
    {"id": "other-b", "interface": "cli", "command": "other", "tier": "mid"},
]
STRUCT = {"graph": {"nodes": [{"id": "n1", "model": {"id": "agy-a"}}]}}


@pytest.fixture
def probe(monkeypatch):
    """지금의 로그인 상태(`state["in"]`)대로 답하는 가짜 프로브. 부른 스레드 이름을 남긴다."""
    state = {"in": True, "calls": []}

    def fake(cmd, *, timeout=None):
        state["calls"].append(threading.current_thread().name)
        if state["in"]:
            return subprocess.CompletedProcess(cmd, 0, "gemini-3\tGemini 3\n", "")
        return subprocess.CompletedProcess(cmd, 1, "", f"error: You are {MARKER}.\n")

    monkeypatch.setattr(av, "_run_auth_probe", fake)
    monkeypatch.setattr(av, "_has_adapter", lambda entry: True)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda name: f"C:/fake/{name}.exe")
    monkeypatch.setattr(av, "_bg_probes", {})
    monkeypatch.setattr(av, "_probe_locks", {})
    av.clear_cache()
    yield state
    for t in [t for t in threading.enumerate() if t.name.startswith("nabla-auth-probe:")]:
        t.join(10)
    av.clear_cache()


def _expired(state: bool) -> None:
    """agy-a 의 프로브 값을 TTL 이 지난 것으로 적는다 - 값은 `state`, 잰 시각은 TTL 너머."""
    av._cache.clear()
    at = time.monotonic() - av._AUTH_PROBE_TTL - 1
    av._probe_cache["agy-a"] = (at, state, "" if state else "Not logged into Antigravity")


def _in_thread(fn):
    """판정 길은 스레드풀에서 돈다(`asyncio.to_thread`) - 같은 조건에서 부른다."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(fn).result(timeout=30)


def _row(models, mid):
    return next(m for m in models if m["id"] == mid)


def test_after_signing_in_the_preflight_does_not_reject_on_an_expired_false(probe):
    _expired(False)
    probe["in"] = True
    models = _in_thread(lambda: av.enrich_models([dict(r) for r in ROWS]))
    assert _row(models, "agy-a")["available"] is True, "an expired 'signed out' must be measured again before a run is judged"
    assert av.unavailable_models_in(STRUCT, models) == []


def test_after_signing_in_the_tier_pick_is_not_moved_to_another_model(probe):
    _expired(False)
    probe["in"] = True
    models = _in_thread(lambda: av.enrich_models([dict(r) for r in ROWS]))
    assert ModelResolver(models).resolve({"tier": "mid"})["id"] == "agy-a"


def test_after_signing_out_an_expired_true_does_not_admit_the_run(probe):
    _expired(True)
    probe["in"] = False
    models = _in_thread(lambda: av.enrich_models([dict(r) for r in ROWS]))
    assert _row(models, "agy-a")["available"] is False
    assert av.unavailable_models_in(STRUCT, models), "a signed-out agent must be refused before the run starts"


def test_a_display_read_takes_the_expired_value_without_waiting_and_never_feeds_the_decision_cache(probe):
    """표시용 범위만 낡은 값을 받는다 - 그 자리에서 재지 않고(호출자 스레드가 프로브를 띄우지 않는다), 판정용 15초 캐시(`_cache`)에도 그 답을 적지 않는다."""
    _expired(False)
    probe["in"] = True

    def display():
        with av.display_reads():
            return av.enrich_models([dict(r) for r in ROWS])

    shown = _in_thread(display)
    assert _row(shown, "agy-a")["available"] is False                 # 낡은 값(표시용) - 그대로 보인다
    assert not any(not name.startswith("nabla-auth-probe:") for name in probe["calls"]), "a display read must not probe in place"
    assert av._cache == {}, "a display answer must not land in the cache that decision reads use"
    judged = _in_thread(lambda: av.enrich_models([dict(r) for r in ROWS]))
    assert _row(judged, "agy-a")["available"] is True


def test_cached_available_keeps_the_ttl_for_eligibility_and_executor_choice(probe):
    """`agent_profiles` · `platform_agents` 의 자격 · 실행기 고르기가 읽는 캐시 판정 - 수명이 지난 False 를 "Sign in required" 로 쓰지 않는다(dev 와 같다)."""
    _expired(False)
    ok, why = av.cached_available(dict(ROWS[0]), {"id": "agy-a", "runtime": "cli"})
    assert (ok, why) == (True, "Connected; authentication checked at run start")


def _callee(node) -> str:
    f = node.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else type(f).__name__


def _display_doors() -> tuple[dict, dict, list]:
    """백엔드 전체에서 낡은 값을 받는 문을 연 자리를 AST 로 모은다.
    - 표시용 범위: `with … display_reads()` 블록마다 (파일, 감싼 함수) → 블록 몸 안에서 부르는 함수 이름들
    - `stale_ok`: 거짓 상수가 아닌 `stale_ok=` 를 넘기는 호출마다 (파일, 감싼 함수) → 부른 함수 이름들
    - `with` 밖에서 `display_reads()` 를 부른 자리(ExitStack 따위로 범위를 숨기면 이 시험이 못 본다 - 그래서 그것 자체를 막는다)"""
    root = Path(__file__).resolve().parents[2] / "backend"
    scopes: dict[tuple[str, str], set[str]] = {}
    stale: dict[tuple[str, str], set[str]] = {}
    loose: list[tuple[str, int]] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        in_with: set[int] = set()

        def visit(node, func: str) -> None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func = node.name
            if isinstance(node, (ast.With, ast.AsyncWith)):
                doors = [i.context_expr for i in node.items
                         if isinstance(i.context_expr, ast.Call) and _callee(i.context_expr) == "display_reads"]
                for d in doors:
                    in_with.add(id(d))
                if doors:
                    body = scopes.setdefault((rel, func), set())
                    for stmt in node.body:
                        body.update(_callee(c) for c in ast.walk(stmt) if isinstance(c, ast.Call))
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "stale_ok" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                        stale.setdefault((rel, func), set()).add(_callee(node))
            for child in ast.iter_child_nodes(node):
                visit(child, func)

        visit(tree, "<module>")
        loose.extend((rel, c.lineno) for c in ast.walk(tree)
                     if isinstance(c, ast.Call) and _callee(c) == "display_reads" and id(c) not in in_with)
    return scopes, stale, loose


def test_only_the_status_screen_opens_a_display_read():
    """낡은 값을 받는 문(`display_reads` · `stale_ok`)을 여는 자리와 **그 안에서 부르는 함수**까지 잠근다(PR #558 교차 검토 2차) - 파일 이름만 보던 옛 시험은
    `roster_api.py` 의 표시용 범위 안에 판정 호출이 더해져도 초록이었다. 여기 없는 호출이 범위 안에 들어오거나 새 자리가 문을 열면 이 시험이 먼저 막는다.
    늘릴 때는 그 호출이 서브프로세스 · 잠금 대기 없이 캐시만 읽는지, 그 답이 판정(실행 전 검사 · 비용 문 · 권한 문)으로 새지 않는지 보고 더한다."""
    scopes, stale, loose = _display_doors()
    assert loose == [], f"display_reads() outside a with-block hides the scope from this lock: {loose}"
    assert {k: sorted(v) for k, v in scopes.items()} == {
        ("account_dependencies.py", "inspect_orphans"): ["_inspect_orphans"],    # 고아 배너 표시 읽기(D927)
        ("agent_status.py", "snapshot"): ["_snapshot"],                          # 상태 스냅숏의 화면 판(`purpose="screen"`)
        ("away_agents.py", "_hub_agent_detail"): ["_hub_agent_detail_body"],     # 원격 Agent Hub 상세 표시 읽기(D927)
        ("away_agents.py", "_hub_cards"): ["_hub_cards_body"],                   # 원격 Agent Hub 카드 표시 읽기(D927)
        ("harness_catalog.py", "adopt_all"): ["scan"],                           # 자동 등록과 들이기 - 로그인 답을 쓰지 않는다
        ("harness_catalog.py", "import_harness"): ["_import_harness"],
        ("registry_api.py", "registry_models"): ["_models_response"],            # 주인 화면 모델 목록 표시 읽기(D927)
        ("registry_api.py", "registry_roster"): ["_roster_response"],            # 주인 화면 로스터 목록 표시 읽기(D927)
        ("roster_api.py", "agent_status"): ["_agent_status"],                     # 화면의 상태 읽기(캐시 전용 판)
        ("roster_api.py", "_probe_entry"): ["_model_entry"],                      # 화면이 첫 답을 기다릴지와 사람이 돌아온 편의 확인 명령 - 모델 행만 읽는다
        ("roster_api.py", "setup_status"): ["_logged_in", "_model_entry", "get", "list_agents", "sorted", "str"],   # Setup 띠의 로그인 수
    }, scopes
    assert {k: sorted(v) for k, v in stale.items()} == {
        ("availability.py", "login_state"): ["login_evidence"],                   # 판정만 내는 옛 이름 - 몸은 `login_evidence`
        ("availability.py", "login_evidence"): ["cached_auth_probe_state"],
        ("agent_status.py", "auth_status"): ["login_evidence"],
        ("agent_status.py", "_snapshot"): ["auth_status"],                        # `stale_ok=cached_only`(화면 판만)
        ("roster_api.py", "_logged_in"): ["auth_status"],
        ("roster_api.py", "setup_status"): ["_logged_in"],
    }, stale


def test_a_display_list_in_the_same_request_scope_does_not_reach_a_decision_read(probe, tmp_path, monkeypatch):
    """같은 요청 범위에서 표시용 목록을 먼저 지어도 판정용 `storage.list_models()` 는 그 기억을 받지 않는다(기억 열쇠가 다르다)."""
    import json
    from backend import read_scope, storage

    _expired(False)
    probe["in"] = True

    def both():
        with read_scope.scope():
            with av.display_reads():
                shown = storage.list_models()
            judged = storage.list_models()
        return shown, judged

    (tmp_path / "models.json").write_text(json.dumps(ROWS), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path)
    shown, judged = _in_thread(both)
    assert _row(shown, "agy-a")["available"] is False
    assert _row(judged, "agy-a")["available"] is True
