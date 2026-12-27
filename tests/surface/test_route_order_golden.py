"""라우트 등록 **순서**를 고정한다 — `main.py` 분할의 안전망.

FastAPI 는 등록 순서대로 매칭한다. `/registry/{kind}` 가 `/registry/models` 보다 먼저 오면
`{kind}` 가 `models` 를 삼키고, **404 도 500 도 없이 다른 핸들러가 응답한다.**
`main.py` 는 이 레포에서 가장 큰 표면 모듈이고 라우트가 전부 `create_app()` 클로저 안에
있어서, 쪼갤 때 순서가 바뀌기 쉽다. 그래서 순서를 골든 파일로 못 박는다.

**골든이 깨지면 먼저 "순서가 바뀐 게 의도인가"를 물어라.** 의도라면 골든을 갱신한다:
    python -m pytest tests/surface/test_route_order_golden.py --golden-update
"""
from __future__ import annotations

import functools
import json
import re

import pytest
from fastapi.routing import APIRoute

from _paths import REPO_ROOT

from backend import optional_modules
from backend.main import create_app

GOLDEN = REPO_ROOT / "tests" / "surface" / "route_order.golden.json"
#: 이것이 다 있어야 골든의 모든 라우트가 선다 - MCP 처리 코드와 팀 모듈(사람 관리 · 테넌시)
FULL_BUILD = ("backend.mcp", "backend.people_api", "backend.tenancy_api")

def _shadows(concrete: str, param: str) -> bool:
    """`param` 이 `concrete` 를 가릴 수 있는가.

    세그먼트 수가 같고, 자리마다 같거나 `param` 쪽이 `{…}` 이면 가려진다.
    `/api/registry/models` 와 `/api/registry/{kind}` 가 그 짝이다.
    """
    a, b = concrete.strip("/").split("/"), param.strip("/").split("/")
    if len(a) != len(b):
        return False
    saw = False
    for x, y in zip(a, b):
        if x == y:
            continue
        if y.startswith("{") and not x.startswith("{"):
            saw = True
            continue
        return False
    return saw


def _order_constraints(routes):
    """가림 짝을 **전수 계산**한다 — 목록을 손으로 적지 않는다.

    처음에는 아는 짝 3개를 하드코딩했다가 계산으로 바꿨다. 계산이 `/api/runs/summary` <
    `/api/runs/{run_id}` 와 `/api/memory/global` < `/api/memory/{project_id}` **둘을 더**
    찾아냈다. 손으로 적은 목록은 새로 생기는 짝을 못 잡는다 — 그게 이 검사를 무용하게 만든다.
    """
    out = []
    for i, (mi, pi) in enumerate(routes):
        for j, (mj, pj) in enumerate(routes):
            if i == j:
                continue
            if set(mi.split(",")) & set(mj.split(",")) and _shadows(pi, pj):
                out.append((i, pi, j, pj))
    return out


def _walk(routes, prefix: str = ""):
    """등록 순서를 유지하며 평탄화한다 — 경로는 **실제로 서빙되는** 경로다.

    ⚠️ 이 FastAPI 버전은 `include_router` 한 라우터를 **객체 하나**로 `app.routes` 에 넣는다
    (`_IncludedRouter`). 그 객체는 `.routes` 도 `.router` 도 노출하지 않고
    **`.original_router`** 만 준다 — 재귀를 안 하면 라우트 6개만 보이고 실제 140여 개를 놓친다.
    처음에 그걸 몰라 골든이 5줄로 생겼고, `test_known_order_traps_hold` 가 그걸 잡았다.

    접두는 `include_context.prefix` 를 누적해 붙인다. 이 값은 "부모 라우터의 prefix + include 때 준 prefix" 다 —
    `APIRouter(prefix="/api")` 에 **직접** 단 라우트는 `.path` 에 이미 `/api` 가 들어 있고(그 라우터를 app 에 넣는
    include 의 접두는 빈 값), 그 라우터에 **포함한** 라우터(roster_api·platform_api …)의 라우트는 `.path` 에 접두가
    없다. 예전 `_walk` 는 후자를 `/registry/setup` 처럼 적어서 가림 검사가 main 라우트와 포함 라우터 사이를
    비교하지 못했다(감사 S-23). 라우터의 `.prefix` 를 더하면 전자가 `/api/api/...` 가 된다(한 번 그렇게 만들었다).
    """
    for r in routes:
        inner = getattr(r, "original_router", None) or getattr(r, "router", None)
        sub = getattr(inner, "routes", None) if inner is not None else getattr(r, "routes", None)
        if sub:
            ctx = getattr(r, "include_context", None)
            yield from _walk(sub, prefix + (getattr(ctx, "prefix", "") or ""))
            continue
        path = getattr(r, "path", None)
        if not path:
            continue
        methods = sorted(getattr(r, "methods", None) or ["WS"])
        yield [",".join(methods), prefix + path]


@functools.lru_cache(maxsize=2)
def _app(remote_oauth: bool):
    """이 파일의 시험들은 앱의 라우트 표를 읽기만 한다 — 모드마다 한 번 만든 앱을 재사용한다."""
    return create_app(remote_oauth=remote_oauth)


@functools.lru_cache(maxsize=1)
def _cached_routes() -> tuple[tuple[str, str], ...]:
    out = tuple((m, p) for m, p in _walk(_app(True).routes))
    # 이 레포의 표면은 100개가 넘는다. 그보다 훨씬 적게 잡히면 평탄화가 실패한 것이고,
    # 그 상태의 골든은 아무것도 지키지 못한다 — 조용히 통과하는 골든이 없는 골든보다 나쁘다.
    assert len(out) > 40, (
        "라우트를 %d개만 읽었다 — _IncludedRouter 평탄화가 깨졌다. "
        "이 상태로 골든을 만들면 안 된다." % len(out))
    return out


def _routes() -> list[list[str]]:
    """(정렬된 메서드, 경로) 를 **등록 순서대로**."""
    return [[m, p] for m, p in _cached_routes()]


@pytest.mark.parametrize("remote_oauth", [False, True])
def test_walked_paths_are_the_served_paths(remote_oauth):
    """`_walk` 가 적는 경로가 실제로 서빙되는 경로인가 — OpenAPI 가 계산한 경로 집합과 같아야 한다(감사 S-23).

    골든과 가림 검사는 `_walk` 의 경로를 믿는다. 포함 라우터의 접두를 빠뜨리면 두 검사가 **조용히** 틀린 경로를
    비교한다(예전엔 `/platform-agents` 로 적었지만 그 경로는 404 이고 `/api/platform-agents` 가 200 이었다).
    """
    app = _app(remote_oauth)
    # OpenAPI 경로 키는 Starlette 경로 변환기(`{path:path}`)를 `{path}` 로 정규화한다
    walked = {re.sub(r"\{([^}:]+):[^}]+\}", r"{\1}", p) for m, p in _walk(app.routes)
              if m != "WS" and not p.startswith(("/openapi", "/docs", "/redoc"))}
    served = set(app.openapi()["paths"])
    assert walked == served, ("걸은 경로와 서빙 경로가 다르다 — 없는 경로: %s / 모르는 경로: %s"
                              % (sorted(served - walked)[:5], sorted(walked - served)[:5]))


def test_route_order_matches_golden(pytestconfig):
    current = _routes()
    if pytestconfig.getoption("--golden-update", default=False):
        GOLDEN.write_text(json.dumps(current, ensure_ascii=False, indent=2) + chr(10),
                          encoding="utf-8", newline="\n")   # LF 고정 — 빼면 Windows 에서 골든 전량이 CRLF 로 뒤집힌다
        pytest.skip("골든 갱신: %d개 라우트" % len(current))

    assert GOLDEN.is_file(), (
        "골든 파일이 없다. 만들려면: "
        "python -m pytest tests/surface/test_route_order_golden.py --golden-update")
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))
    if not all(optional_modules.present(name) for name in FULL_BUILD):
        # 골든은 모든 꾸러미가 있는 설치의 순서다. MCP · 팀 모듈이 없는 설치(공개판, D663)는 그 라우트만 빠진다 - 남은 라우트는 골든의 순서 그대로이고 새 라우트는 없다
        served = {tuple(x) for x in current}
        want = [x for x in want if tuple(x) in served]

    if want != current:
        want_t = [tuple(x) for x in want]
        cur_t = [tuple(x) for x in current]
        gone = [x for x in want_t if x not in cur_t]
        new = [x for x in cur_t if x not in want_t]
        moved = [(i, w, c) for i, (w, c) in enumerate(zip(want_t, cur_t)) if w != c][:5]
        raise AssertionError(
            "라우트 등록이 바뀌었다.\n"
            "  사라짐: %s\n  새로 생김: %s\n  순서 달라진 첫 자리: %s\n"
            "  개수: 골든 %d → 현재 %d\n"
            "의도한 변경이면 --golden-update 로 갱신하라."
            % (gone[:5], new[:5], moved, len(want), len(current)))


def test_no_parameterized_route_shadows_a_concrete_one():
    """구체 경로가 자기를 가릴 수 있는 `{param}` 경로보다 **먼저** 등록되는가.

    골든과 별도로 두는 이유: 골든은 "바뀌었다"만 말하고 **왜 위험한지**는 말하지 않는다.
    그리고 `main.py` 를 계열별로 쪼갤 때 등록 순서는 **바뀌어도 된다** — 바뀌면 안 되는 것은
    이 가림 짝뿐이다. 그래서 골든은 갱신 가능하고 이쪽은 갱신 불가다.

    2026-08-19 실측: 짝 5개, 전부 같은 계열 안. **계열을 넘는 제약은 0개**다.
    """
    routes = [(m, p) for m, p in _routes()]
    order = {}
    for i, (_m, path) in enumerate(routes):
        order.setdefault(path, i)

    cons = _order_constraints(routes)
    assert cons, "가림 짝이 하나도 안 잡혔다 — 계산이 깨졌나(전에는 5개였다)"

    bad = [(pi, pj) for i, pi, j, pj in cons if order[pi] > order[pj]]
    assert not bad, (
        "파라미터 경로가 구체 경로보다 먼저 등록됐다 — 404 도 500 도 없이 **다른 핸들러가 응답한다**:\n"
        + "\n".join("  %s 가 %s 에 가려진다" % (a, b) for a, b in bad))
