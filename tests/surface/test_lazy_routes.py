"""라우트를 처음 쓰일 때 조립한다(D782, `backend/lazy_routes.py`) - 켜는 동안은 아무 라우트도 짓지 않고, 지은 뒤의 답은 FastAPI 가 지은 것과 같다.

같은지는 앱 전체로 잰다. 자식 파이썬에서 `backend.lazy_routes` 를 FastAPI 의 것 그대로로 바꿔 끼워 앱을 하나 더 만들고, 두 앱의 OpenAPI 문서(모든 라우트를 조립해야 나온다 - 경로 · 인자 ·
본문 · 응답 · 이름)와 경로마다 실제로 맞는 처리기를 맞댄다. 등록 순서는 `test_route_order_golden.py` 가 잰다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import APIRouter, Body, Depends, Header, WebSocket
from fastapi.routing import APIRoute
from starlette.testclient import TestClient

from backend.lazy_routes import LazyAPI, LazyRoute
from _paths import REPO_ROOT

DESCRIBE = r"""
import asyncio, json, re, sys, types
if sys.argv[1] == "plain":
    from fastapi import FastAPI
    plain = sys.modules["backend.lazy_routes"] = types.ModuleType("backend.lazy_routes")
    plain.LazyAPI = FastAPI
import fastapi.routing
from backend.main import create_app

async def stop(**_): raise RuntimeError("chosen")     # 라우트를 고른 뒤, 의존성 · 처리기가 돌기 전에 멈춘다

async def receive(): return {"type": "http.request", "body": b"", "more_body": False}

async def send(message): pass

async def handler(method, path):
    scope = {"type": "http", "method": method.upper(), "path": path, "root_path": "", "headers": [], "query_string": b"", "path_params": {}, "app": app,
             "fastapi_middleware_astack": None}
    try:
        await app.router(scope, receive, send)
    except Exception:                                 # 빈 본문을 읽다 먼저 멈추기도 한다 - 고른 뒤이면 된다
        pass
    endpoint = scope["endpoint"]                      # 고른 라우트가 요청에 적는다
    return f"{endpoint.__module__}.{endpoint.__qualname__}"

async def handlers():
    return {f"{method} {path}": await handler(method, re.sub(r"\{[^}]+\}", "x1", path)) for path, methods in doc["paths"].items() for method in methods}

app = create_app(remote_oauth=True)
doc = app.openapi()
fastapi.routing.solve_dependencies = stop
print(json.dumps({"openapi": doc, "handlers": asyncio.run(handlers()), "kinds": sorted({type(route).__name__ for route in app.router.routes})}))
"""


def _describe(mode: str) -> dict:
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "NABLA_MOCK": "1"}
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", DESCRIBE, mode], cwd=REPO_ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=170)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.splitlines()[-1])


def test_the_whole_app_answers_like_the_one_fastapi_builds(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    with ThreadPoolExecutor(2) as pool:
        lazy, plain = pool.map(_describe, ("lazy", "plain"))
    assert "LazyRoute" in lazy["kinds"] and "LazyRoute" not in plain["kinds"]
    assert len(plain["handlers"]) > 400
    different = [key for key in plain["handlers"] if lazy["handlers"].get(key) != plain["handlers"][key]]
    assert different == [] and lazy["handlers"].keys() == plain["handlers"].keys()
    for path, methods in plain["openapi"]["paths"].items():
        assert lazy["openapi"]["paths"].get(path) == methods, path
    assert lazy["openapi"] == plain["openapi"]


def test_starting_the_server_builds_no_route_and_a_request_builds_its_own(tmp_path, monkeypatch):
    from backend.main import create_app

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    app = create_app()

    def built() -> list[str]:
        return [route.path for route in app.router.routes if type(route) is LazyRoute and route.built]

    assert sum(type(route) is LazyRoute for route in app.router.routes) > 400
    assert built() == []
    with TestClient(app) as client:
        assert built() == []
        assert client.get("/api/session-state").status_code == 200
        assert built() == ["/api/session-state"]
        assert client.get("/api/no-such-thing").status_code == 404
        assert built() == ["/api/session-state"]


# ── 라우트 하나 ───────────────────────────────────────────────────────────────
def _app(router: APIRouter, **options) -> LazyAPI:
    app = LazyAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(router, **options)
    return app


def test_nested_routers_join_their_prefixes_and_keep_their_order():
    inner, outer = APIRouter(prefix="/deep"), APIRouter(prefix="/api")
    inner.get("/{name}")(lambda name: {"inner": name})
    outer.get("/first")(lambda: {"at": "first"})
    outer.include_router(inner)
    outer.get("/{rest:path}")(lambda rest: {"rest": rest})
    app = _app(outer, prefix="/v1")
    assert [(type(route), route.path) for route in app.router.routes] == [(LazyRoute, "/v1/api/first"), (LazyRoute, "/v1/api/deep/{name}"), (LazyRoute, "/v1/api/{rest:path}")]
    client = TestClient(app)
    assert client.get("/v1/api/deep/one").json() == {"inner": "one"}
    assert client.get("/v1/api/deep/one/two").json() == {"rest": "deep/one/two"}
    assert client.post("/v1/api/first").status_code == 405


def test_an_include_that_adds_more_than_a_prefix_is_left_to_fastapi():
    def signed(x_name: str = Header()) -> str:
        return x_name

    router = APIRouter()
    router.get("/kept")(lambda: {"ok": True})
    app = _app(router, prefix="/api", dependencies=[Depends(signed)], tags=["kept"])
    assert not any(type(route) is LazyRoute for route in app.router.routes)
    client = TestClient(app)
    assert client.get("/api/kept").status_code == 422 and client.get("/api/kept", headers={"x-name": "a"}).json() == {"ok": True}


def test_replaced_dependencies_reach_the_routes():
    def who() -> str:
        return "real"

    router = APIRouter()
    router.get("/who")(lambda name=Depends(who): {"name": name})
    app = _app(router)
    app.dependency_overrides[who] = lambda: "replaced"
    assert TestClient(app).get("/who").json() == {"name": "replaced"}


def test_a_web_socket_keeps_its_place():
    router = APIRouter(prefix="/live")

    @router.websocket("/{name}")
    async def talk(socket: WebSocket, name: str):
        await socket.accept()
        await socket.send_text(name)
        await socket.close()

    router.get("/{name}")(lambda name: {"name": name})
    client = TestClient(_app(router, prefix="/api"))
    with client.websocket_connect("/api/live/one") as socket:
        assert socket.receive_text() == "one"
    assert client.get("/api/live/one").json() == {"name": "one"}


def test_a_mounted_app_still_sees_the_rest_of_the_path():
    """맞는지 볼 때 고정된 앞부분부터 보는 지름길이 `root_path` 아래에서도 맞다."""
    router = APIRouter()
    router.get("/part/{name}")(lambda name: {"name": name})
    app = LazyAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/under", _app(router))
    assert TestClient(app).get("/under/part/one").json() == {"name": "one"}


def test_first_requests_at_the_same_time_build_a_route_once(monkeypatch):
    built = []
    build = APIRoute.__init__

    def counted(self, path, endpoint, **options):
        built.append(path)
        build(self, path, endpoint, **options)

    monkeypatch.setattr(APIRoute, "__init__", counted)
    router = APIRouter()
    router.post("/echo")(lambda body=Body(): body)
    client = TestClient(_app(router))
    together = threading.Barrier(8)

    def ask(number: int):
        together.wait()
        return client.post("/echo", json={"n": number}).json()

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(ask, range(8))) == [{"n": number} for number in range(8)]
    assert built == ["/echo"]


def test_a_route_written_wrong_fails_when_it_is_built():
    router = APIRouter()
    router.get("/wrong")(lambda value=Depends("not callable"): value)
    route = next(iter(router.routes))
    assert not route.built and route.path == "/wrong"
    with pytest.raises(Exception):
        route.dependant
    assert not route.built


def test_no_dependency_asks_for_the_life_of_the_server():
    """`LazyAPI` 는 FastAPI 가 켤 때 모든 라우트를 조립해 찾는 수명 의존성을 찾지 않는다 - 쓰는 곳이 생기면 돌지 않으므로 여기서 멈춘다."""
    used = [path.relative_to(REPO_ROOT).as_posix() for path in (REPO_ROOT / "backend").rglob("*.py")
            if re.search(r"scope\s*=\s*[\"']lifespan[\"']", path.read_text(encoding="utf-8")) and path.name != "lazy_routes.py"]
    assert used == []
