"""WebSocket Origin 체크 — 임의 웹페이지가 실행 스트림을 읽는 것을 막는다.

CORS 는 브라우저가 XHR/fetch 에만 적용하는 규약이라 WebSocket 을 막지 않는다.
이 체크가 없으면 사용자가 방문한 아무 페이지나
`ws://127.0.0.1:8000/api/runs/<id>/stream` 을 열어 노드 프롬프트와 출력을 읽어간다
(run_id 만 맞히면 된다).

Origin 없는 클라이언트(CLI·테스트·curl)는 통과시킨다 — 브라우저는 WS 에 항상 Origin 을
붙이므로 차단 대상인 "내가 방문한 페이지"는 전부 걸린다.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import storage
from backend.main import ALLOWED_ORIGINS, create_app

from _paths import REPO_ROOT


WS_PATH = "/api/runs/does-not-exist/stream"


@pytest.fixture
def client(tmp_path, monkeypatch):
    real_registry = REPO_ROOT / "registry"
    shutil.copytree(real_registry, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    with TestClient(create_app()) as c:
        yield c


def _connect(client: TestClient, origin: str | None):
    # TestClient 는 Origin 을 스스로 붙이지 않는다 — 빈 dict = Origin 없는 클라이언트
    headers = {"Origin": origin} if origin is not None else {}
    return client.websocket_connect(WS_PATH, headers=headers)


def test_foreign_origin_is_rejected(client):
    """차단은 accept() 전에 일어나야 한다 — 핸드셰이크가 끝나면 이미 연결된 것."""
    with pytest.raises(WebSocketDisconnect) as exc:
        with _connect(client, "http://evil.example") as ws:
            ws.receive_json()
    assert exc.value.code == 1008  # policy violation


@pytest.mark.parametrize("origin", ALLOWED_ORIGINS)
def test_allowed_origins_connect(client, origin):
    with _connect(client, origin) as ws:
        # 없는 run 이므로 에러 메시지를 받고 닫힌다 — 중요한 건 '연결됐다'는 것
        assert ws.receive_json() == {"event": "error", "message": "Run not found"}


def test_no_origin_header_connects(client):
    """CLI·테스트·curl 은 Origin 을 안 보낸다. 이걸 막으면 로컬 도구가 깨진다."""
    with _connect(client, None) as ws:
        assert ws.receive_json() == {"event": "error", "message": "Run not found"}


def test_cors_and_ws_share_one_origin_list():
    """두 목록이 갈라지면 한쪽만 잠긴 구멍이 생긴다 — 실제로 그랬다."""
    app = create_app()
    cors = [m for m in app.user_middleware if "CORS" in str(m.cls)]
    assert cors, "CORS 미들웨어가 없다"
    configured = cors[0].kwargs.get("allow_origins")
    assert configured == ALLOWED_ORIGINS
