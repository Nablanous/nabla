"""FastAPI routes for the `/api/runtime/*` single-origin HTTP + WebSocket reverse proxy (D685 Milestone 2)."""
from __future__ import annotations

from fastapi import APIRouter, Request, WebSocket

from backend.api_auth import require_session

router = APIRouter()

# OPTIONS 는 등록하지 않는다 — ApiAuth 는 CORS 사전 흐름만 면제하며 어떤 FastAPI 라우트도 OPTIONS 를 받지 않는다.
_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")


async def runtime_proxy_root(request: Request):
    """Reverse-proxy `/api/runtime` root HTTP requests to the local loopback runtime."""
    require_session(request, "Runtime access requires a Nabla browser session")
    from backend import runtime_proxy

    return await runtime_proxy.proxy_http(request, "")


async def runtime_proxy_path(path: str, request: Request):
    """Reverse-proxy `/api/runtime/{path}` HTTP requests to the local loopback runtime."""
    require_session(request, "Runtime access requires a Nabla browser session")
    from backend import runtime_proxy

    return await runtime_proxy.proxy_http(request, path)


for _method in _HTTP_METHODS:
    router.add_api_route(
        "/runtime",
        runtime_proxy_root,
        methods=[_method],
        name=f"runtime_proxy_root_{_method.lower()}",
        operation_id=f"runtime_proxy_root_{_method.lower()}",
    )

for _method in _HTTP_METHODS:
    router.add_api_route(
        "/runtime/{path:path}",
        runtime_proxy_path,
        methods=[_method],
        name=f"runtime_proxy_path_{_method.lower()}",
        operation_id=f"runtime_proxy_path_{_method.lower()}",
    )


@router.websocket("/runtime/{path:path}")
async def runtime_proxy_ws(websocket: WebSocket, path: str):
    """Bidirectional WebSocket reverse proxy for `/api/runtime/{path}`."""
    from backend import runtime_proxy

    await runtime_proxy.proxy_websocket(websocket, path)
