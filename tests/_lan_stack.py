"""LAN 리스너 E2E 시험(`test_lan_listener_e2e.py` · `test_lan_mcp_unreachable.py` · `test_lan_terminals_e2e.py`)의 공용 토대 - 실제 `vite preview` 리스너(node 하네스) 앞뒤를 파이썬에서 세운다.

- **백엔드**: 실제 `create_app()` 을 uvicorn 에 스레드로 띄운다(루프백 임시 포트). 맨 바깥에 기록기(`Recorder`)를 감싸 리스너가 실제로 보낸 요청(TCP 상대 · 머리)을 센다.
- **리스너**: `tests/fixtures/lan/probe.mjs` 가 `frontend/lan/` 의 설정을 실제 Vite 에 꽂아 `127.0.0.2` 에서 띄운다(루프백이라 LAN 에 닿지 않는다). 일회용 인증서는 시험 안에서 `openssl` 로
  만든다 - 키는 tmp 에만 있고 어디에도 싣지 않는다. tailnet 모드(LP2)는 같은 하네스가 `127.0.0.1` 의 임시 포트에서 평문으로 띄운다(인증서 없음 - 운영의 TLS 는 tailscaled 가 끝낸다).
- 외부 네트워크 · 실제 LAN 주소 · 상주 포트(8000 · 5173 · 8790)는 쓰지 않는다. 실제 소켓은 루프백의 임시 포트뿐이다(`allow_network` 가 필요 없다 - httpx · urllib 을 쓰지 않는다).
도구(node · `frontend/node_modules/vite` · openssl)가 없으면 skip 이고, 부르는 시험 파일이 `required`(= `NABLA_REQUIRE_FRONTEND_TOOLS` 가 있다 - CI 의 프런트 단계)를 주면 실패다.
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
PROBE = REPO_ROOT / "tests" / "fixtures" / "lan" / "probe.mjs"
LAN_HOST = "lan-test.invalid"
LAN_BIND = "127.0.0.2"
WS_KEY = "dGhlIHNhbXBsZSBub25jZQ=="  # gitleaks:allow - RFC 6455 1.3 의 예시 nonce. Sec-WebSocket-Key 는 16바이트의 base64 라 낱말을 넣을 수 없다


def _missing(what: str, required: bool) -> None:
    if required:
        pytest.fail(f"{what} is required for the LAN listener tests")
    pytest.skip(f"{what} is not available")


def find_openssl() -> str | None:
    """PATH 의 openssl, 없으면 Git for Windows 가 싣고 오는 것(`usr/bin` · `mingw64/bin`)."""
    found = shutil.which("openssl")
    if found:
        return found
    git = shutil.which("git")
    if git:
        for parent in list(Path(git).resolve().parents)[:4]:
            for relative in ("usr/bin/openssl.exe", "mingw64/bin/openssl.exe"):
                if (parent / relative).is_file():
                    return str(parent / relative)
    return None


def require_tools(required: bool = False) -> str:
    """node 경로를 돌려준다. node · vite · openssl 중 하나라도 없으면 skip - `required`(CI 의 프런트 단계, 시험 파일이 `NABLA_REQUIRE_FRONTEND_TOOLS` 로 정한다)면 실패다."""
    node = shutil.which("node")
    if not node:
        _missing("node", required)
    if not (FRONTEND / "node_modules" / "vite" / "dist" / "vite" / "node" / "index.js").is_file():   # Vite+ 코어(`vite` 별칭)의 자리 - probe.mjs 가 읽는 파일
        _missing("frontend/node_modules/vite", required)
    if not find_openssl():
        _missing("openssl", required)
    return node


def make_certificate(directory: Path) -> tuple[Path, Path]:
    """`lan-test.invalid` · `127.0.0.2` 의 일회용 자체 서명 인증서(P-256, 1일). 키는 이 폴더에만 있다."""
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run([find_openssl(), "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                    "-keyout", str(key), "-out", str(cert), "-days", "1", "-subj", f"/CN={LAN_HOST}",
                    "-addext", f"subjectAltName=DNS:{LAN_HOST},IP:{LAN_BIND}"],
                   check=True, capture_output=True, timeout=60)
    return cert, key


def free_port(host: str = LAN_BIND) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return probe.getsockname()[1]


def build_app(tmp_path: Path, monkeypatch, origin: str, *, public: bool = False):
    """실제 `create_app()` + 시험 입구(`/api/lan-probe`, WS `/api/lan-probe/stream`). 데이터 뿌리는 tmp 이고, LAN 출처는 가드의 허용 목록과 백엔드 거름의 설정(`NABLA_LAN_ORIGINS`)에 같이 넣는다
    (운영은 `serve-backend.ps1` 이 두 목록을 같은 값에서 채운다). `public` 이면 tailnet 모드(LP2)처럼 그 출처를 공개 출처(`NABLA_PUBLIC_ORIGIN`)로 넣는다."""
    from fastapi import WebSocket

    from backend import http_guard, ingress
    from backend.main import create_app

    (tmp_path / "data").mkdir(exist_ok=True)
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv(ingress.PUBLIC_ORIGIN_ENV if public else ingress.ORIGINS_ENV, origin)
    allowed = [*http_guard.ALLOWED_ORIGINS, origin]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", allowed)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", allowed)
    app = create_app()
    app.add_api_route("/api/lan-probe", lambda: {"ok": True}, methods=["GET", "POST"])

    @app.websocket("/api/lan-probe/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"ok": True})
        await ws.close()

    return app


class Recorder:
    """맨 바깥 ASGI 래퍼 - 백엔드가 실제로 받은 요청의 TCP 상대와 머리를 센다. uvicorn 의 proxy headers 처리 *뒤*의 값이다."""

    def __init__(self, app):
        self.app = app
        self.seen: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"}:
            row = {"type": scope["type"], "method": scope.get("method"), "path": scope["path"],
                   "client": tuple(scope.get("client") or ()),
                   "headers": [(k.decode("latin-1").lower(), v.decode("latin-1")) for k, v in scope["headers"]]}
            with self._lock:
                self.seen.append(row)
        await self.app(scope, receive, send)

    def paths(self) -> list[str]:
        with self._lock:
            return [row["path"] for row in self.seen]

    def count(self) -> int:
        with self._lock:
            return len(self.seen)


class Served:
    """uvicorn 서버 하나를 스레드로 — 루프백 임시 포트. `lifespan="off"` 라 앱의 기동 작업(스케줄러 · 예열)은 돌지 않는다(인증 경계만 잰다)."""

    def __init__(self, app, *, proxy_headers: bool = True, forwarded_allow_ips: str | None = None, ws: str = "auto"):
        import uvicorn

        self.app = app
        self.config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off", access_log=False,
                                     server_header=False, proxy_headers=proxy_headers, forwarded_allow_ips=forwarded_allow_ips, ws=ws)
        self.server = uvicorn.Server(self.config)
        self.thread = threading.Thread(target=self.server.run, name="lan-e2e-backend", daemon=True)
        self.port = 0

    def __enter__(self) -> "Served":
        self.thread.start()
        deadline = time.monotonic() + 30
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("the test backend did not start")
            time.sleep(0.02)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        return self

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self.thread.join(15)


def raw_http(method: str, target: str, host: str | None, headers: list[tuple[str, str]] | tuple = (), body: str = "", *,
             close: bool = True) -> str:
    """요청 전문. 머리는 주어진 순서 그대로 한 줄씩 쓴다(같은 이름을 두 번 줄 수 있다). Host 가 None 이면 Host 줄을 쓰지 않는다."""
    lines = [f"{method} {target} HTTP/1.1"]
    if host is not None:
        lines.append(f"Host: {host}")
    lines.extend(f"{name}: {value}" for name, value in headers)
    if close:
        lines.append("Connection: close")
    if body:
        lines += ["Content-Type: application/json", f"Content-Length: {len(body.encode('utf-8'))}"]
    return "\r\n".join(lines) + "\r\n\r\n" + body


def raw_upgrade(target: str, host: str | None, headers: list[tuple[str, str]] | tuple = ()) -> str:
    return raw_http("GET", target, host, [("Upgrade", "websocket"), ("Connection", "Upgrade"), ("Sec-WebSocket-Key", WS_KEY),
                                          ("Sec-WebSocket-Version", "13"), *headers], close=False)


def run_probe(tmp: Path, node: str, spec: dict[str, Any], *, timeout: float = 120) -> dict[str, Any]:
    """하네스를 한 번 돌린다. 명세에 인증서 · 경로 · 포트를 채워 넣고 마지막 stdout 줄(JSON)을 돌려준다."""
    full = {"frontend": str(FRONTEND), "root": str(tmp), "bind": LAN_BIND, "hostnames": [LAN_HOST], **spec}
    spec_file = tmp / "probe-spec.json"
    spec_file.write_text(json.dumps(full), encoding="utf-8")
    done = subprocess.run([node, str(PROBE), str(spec_file)], capture_output=True, text=True, timeout=timeout, cwd=tmp)
    lines = [line for line in done.stdout.splitlines() if line.strip().startswith("{")]
    assert done.returncode == 0 and lines, f"the LAN listener probe failed (exit {done.returncode}): {done.stderr[-1500:]}"
    return json.loads(lines[-1])
