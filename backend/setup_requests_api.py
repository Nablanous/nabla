"""설정 요청을 보고 결정하는 이 PC 의 사람 세션 전용 문(D894)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from backend import account_login, api_auth, setup_requests

router = APIRouter(prefix="/setup-requests")


def _local(request):
    # 원격 주인과 tailnet 브라우저도 세션일 수 있다. D886 의 다른 기기에는 열지 않는다.
    auth = request.state.nabla_auth
    if api_auth.remote_owner_session(auth) or auth.get("tailnet") or account_login.side(request.scope) != account_login.LOCAL:
        raise HTTPException(403, "Review this request in Nabla on this computer.")


def call(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except setup_requests.RequestError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except (OSError, ValueError):
        raise HTTPException(503, "Could not read or save this setup request. Try again.") from None


def picked_query(request: Request):
    permission = request.query_params.get("permission")
    runtime_seconds = request.query_params.get("runtime_seconds")
    picked = {}
    if permission is not None:
        picked["permission"] = permission
    if runtime_seconds is not None:
        # 정수로 바꿀 수 있는 소수 표기도 받지 않는다.
        if not (runtime_seconds.isascii() and runtime_seconds.isdecimal() and len(runtime_seconds) <= 5):
            raise HTTPException(422, "Choose a time limit in whole seconds from the card.")
        picked["runtime_seconds"] = int(runtime_seconds)
    return picked or None


@router.get("")
def list_requests(request: Request, state: str = "pending"):
    api_auth.require_session(request)
    _local(request)
    return {"requests": call(setup_requests.list_requests, state)}


@router.get("/{id}")
def get_request(id: str, request: Request):
    api_auth.require_session(request)
    _local(request)
    return call(setup_requests.get, id, picked=picked_query(request))


@router.post("/{id}/approve")
def approve(id: str, request: Request, body: Any = Body(None)):
    api_auth.require_session(request)
    api_auth.require_human(request)
    _local(request)
    if not isinstance(body, dict) or set(body) - {"set"} != {"seen"} or not isinstance(body["seen"], str) or not body["seen"]:
        raise HTTPException(422, "Send the mark of the settings you reviewed.")
    if "set" in body and not isinstance(body["set"], dict):
        raise HTTPException(422, "Send the settings you chose on the card.")
    return call(setup_requests.approve, id, body["seen"], picked=body.get("set"))


@router.post("/{id}/decline")
def decline(id: str, request: Request):
    api_auth.require_session(request)
    api_auth.require_human(request)
    _local(request)
    return call(setup_requests.decline, id)
