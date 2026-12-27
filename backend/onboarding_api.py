"""첫 실행 온보딩(D512) - `GET /api/onboarding` · `PUT /api/onboarding`.

둘 다 **자기 기록만** 다룬다(`route_capabilities.MEMBER_SELF` - 계정 세션은 멤버(Viewer · Editor)만 닿고 owner 계정의 LP2 범위는 그대로다, D504). 사람이 아닌 자격(연결 열쇠 ·
OAuth · 승인 · 기억 열쇠)은 403 이다.
응답 `{state, at, auto_open}` 의 `auto_open` 은 화면이 로그인 직후 환영 창을 스스로 열지다 - 기록이 `new` 이거나, 기록이 없고 멤버이거나 이 뿌리를 아직 쓰지 않았을 때
(`onboarding.used_before`). 이미 써 온 설치에서 업데이트 뒤 환영 창이 갑자기 뜨지 않게 하려는 것이다 - 그 사람도 Settings · Menu 에서 연다.
쓰기는 사람이 고를 때만 온다(끝냄 · 건너뜀 · 다시 보이기) - 화면은 앱을 열 때 쓰지 않는다.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from backend import onboarding, storage

router = APIRouter()

NOT_A_PERSON = "Only a person signed in to Nabla has onboarding"


def _key(request: Request) -> str:
    key = onboarding.principal(getattr(request.state, "nabla_auth", None))
    if key is None:
        raise HTTPException(403, NOT_A_PERSON)
    return key


def _answer(key: str) -> dict[str, Any]:
    found = onboarding.record(storage.root(), key)
    if found is None:
        return {"state": "new", "at": None, "auto_open": key != onboarding.OWNER or not onboarding.used_before()}
    return {"state": found["state"], "at": found["at"], "auto_open": found["state"] == "new"}


@router.get("/onboarding")
def get_onboarding(request: Request):
    return _answer(_key(request))


@router.put("/onboarding")
def put_onboarding(request: Request, body: Any = Body(None)):
    """`{"state": "completed" | "skipped" | "new"}` - 끝냄 · 건너뜀 · 다음에 다시 보이기. 다른 칸이 있거나 값이 틀리면 400 이다(본문을 되돌려 주지 않는다)."""
    key = _key(request)
    if not isinstance(body, dict) or set(body) != {"state"} or body["state"] not in onboarding.STATES:
        raise HTTPException(400, 'Send {"state": "completed"}, {"state": "skipped"} or {"state": "new"}')
    try:
        onboarding.save(storage.root(), key, body["state"])
    except (OSError, TimeoutError) as exc:
        raise HTTPException(503, "Onboarding storage is busy — try again") from exc
    return _answer(key)
