"""이 앱의 화면이 본인의 다른 컴퓨터에 부탁하는 한 길(D883) - `/api/computers/<컴퓨터>/api/<그 앱의 길>`.

- **사람의 화면만 연다.** 문은 앱 안 로그인 창과 같고(`terminal.api.login_denied` - 직접 연결한 로컬 UI 또는 D510 의 주인 세션) 거기에 브라우저 세션만(`require_session`)이다. 기계 토큰,
  연결 열쇠, 비서의 OAuth, tailnet 신원, 초대받은 사람은 이 컴퓨터를 거쳐 다른 컴퓨터에 말하지 못한다. 다른 컴퓨터가 이 길로 셋째 컴퓨터에 건너가지도 못한다(`DEVICE_ROUTES` 에 없다).
- **무엇이 열리는지는 그 컴퓨터가 정한다**(`route_capabilities.DEVICE_ROUTES`). 여기는 이미 이어 둔 컴퓨터에 그대로 전하고 그 답을 그대로 돌려줄 뿐이고, 아무것도 적어 두지 않는다.
"""
from __future__ import annotations

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from backend import connect_own
from backend.api_auth import require_session
from backend.connect_api import _await_or_cancel_on_disconnect, _manager
from backend.connect_errors import ConnectError
from backend.terminal.api import login_denied

router = APIRouter(prefix="/computers")


async def forward(device_id: str, path: str, request: Request):
    refused = login_denied(request.scope, request.headers)
    if refused:
        return JSONResponse({"detail": refused}, status_code=403)
    require_session(request, "Using your other computers needs the Nabla window")
    try:
        if not connect_own.valid_path(request.method, "/api/" + path, request.url.query):
            raise ConnectError(404, "not_found", "Not Found")
        body = await request.body()
        if len(body) > connect_own.REQUEST_MAX:
            raise ConnectError(413, "too_large", "That is too long to send")
        manager = await _manager(request)
        found = await _await_or_cancel_on_disconnect(
            request, manager.ask_computer(device_id, connect_own.Question(request.method, "/api/" + path, request.url.query), body))
    except ConnectError as exc:
        found = connect_own.problem(exc.status, exc.code, exc.message)
    # 401 은 이 앱의 로그인이 끝났다는 말로 읽힌다 - 그 컴퓨터의 사정으로 여기서 나가게 하지 않는다. 늘 JSON 으로만 돌려준다
    return Response(found.body, status_code=409 if found.status == 401 else found.status, media_type="application/json", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        **({"Retry-After": found.headers["retry-after"]} if "retry-after" in found.headers else {})})


# 메서드마다 라우트 하나 - `people_joined` 와 같은 까닭이다
for _method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
    router.add_api_route("/{device_id}/api/{path:path}", forward, methods=[_method], operation_id=f"computer_forward_{_method.lower()}")
