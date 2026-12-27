"""대화형 CLI 가 로컬 서버와 말하는 얇은 층 — 웹 화면이 부르는 것과 **같은 API** 만 부른다.

설계 대화의 승인·제작·자동 저장(D113·D122)은 서버에만 있다. CLI 가 그 판정을 다시 구현하면 두 표면이 갈라지므로
이 층은 요청을 보내고 받는 일만 한다. Origin 헤더를 붙이지 않는다 — 브라우저발 요청 차단(D117)은 CLI·curl 을 통과시킨다.
"""
from __future__ import annotations

import os
from typing import Any, Optional

import httpx

from backend import api_auth

DEFAULT_API = "http://127.0.0.1:8000"
DEFAULT_WEB = "http://localhost:5173"
TERMINAL_STATUSES = frozenset({"completed", "done", "failed", "error", "aborted_budget", "timeout", "stopped",
                               "verification_failed"})


class ServerUnavailable(RuntimeError):
    """서버에 닿지 않는다(꺼져 있음·주소 틀림)."""


class ApiError(RuntimeError):
    """서버가 요청을 거절했다 — `status` 와 서버가 준 사유(`detail`), 그 답의 나머지 칸(`body` - 비용 승인의 id 따위)을 싣는다."""

    def __init__(self, status: int, detail: str, body: Optional[dict[str, Any]] = None):
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail
        self.body = body or {}


def api_url() -> str:
    return (os.environ.get("NABLA_API_URL") or DEFAULT_API).rstrip("/")


def web_url() -> str:
    return (os.environ.get("NABLA_WEB_URL") or DEFAULT_WEB).rstrip("/")


class Client:
    """동기 HTTP 클라이언트. 테스트는 같은 메서드(get·post·put·delete)를 가진 가짜를 넣는다."""

    def __init__(self, base: Optional[str] = None, *, timeout: float = 60.0,
                 transport: Optional[httpx.BaseTransport] = None):
        self.base = (base or api_url()).rstrip("/")
        try:
            headers = api_auth.bearer_headers()
        except api_auth.TokenError:
            headers = {}  # /health 는 토큰이 없어도 호출할 수 있다. 첫 API 요청에서 오류를 낸다.
        self._http = httpx.Client(base_url=self.base, timeout=timeout, transport=transport, trust_env=False,
                                  headers=headers, event_hooks={"request": [self._authenticate]})

    def _authenticate(self, request: httpx.Request) -> None:
        if request.url.path == "/api" or request.url.path.startswith("/api/"):
            try:
                request.headers.update(api_auth.bearer_headers())
            except api_auth.TokenError as exc:
                raise ApiError(401, str(exc)) from exc
        else:
            request.headers.pop("authorization", None)

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        try:
            r = self._http.request(method, path, json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ServerUnavailable(f"Nabla server is not reachable at {self.base}") from exc
        except httpx.HTTPError as exc:
            raise ServerUnavailable(f"{self.base}: {exc}") from exc
        if r.status_code >= 400:
            try:
                doc = r.json()
            except ValueError:
                doc = None
            doc = doc if isinstance(doc, dict) else {}
            raise ApiError(r.status_code, str(doc.get("detail") or r.text or r.reason_phrase)[:500], doc)
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return r.text

    def get(self, path: str) -> Any:
        return self._call("GET", path)

    def post(self, path: str, body: Any = None) -> Any:
        return self._call("POST", path, {} if body is None else body)

    def put(self, path: str, body: Any) -> Any:
        return self._call("PUT", path, body)

    def patch(self, path: str, body: Any) -> Any:
        return self._call("PATCH", path, body)

    def delete(self, path: str) -> Any:
        return self._call("DELETE", path)

    def close(self) -> None:
        self._http.close()


def reachable(client: Any) -> bool:
    try:
        client.get("/health")
        return True
    except (ServerUnavailable, ApiError):
        return False


def stop_run(client: Any, run_id: str) -> None:
    try:
        client.post(f"/api/runs/{run_id}/stop", {})
    except (ServerUnavailable, ApiError):
        pass
