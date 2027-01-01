"""이 PC 의 문제 신고와 채팅 엔진의 두 입구(D897)."""
from __future__ import annotations

import asyncio
import importlib
import json
import locale
import os
import platform
import re
import sys
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from backend import api_auth, chat_engine_api, connect_store, version
from backend.chat_engine import EngineError
from backend.connect_errors import ConnectError
from backend.problem_reports import ProblemReports, ReportRefusal

router = APIRouter()
_RELAY = connect_store.DEFAULT_RELAY_URL
_LOGIN_TIMEOUT = 10
_ENGINE = "/connections/{conn_id}/engine/share"


def _app_info() -> dict:
    system = {"win32": "windows", "darwin": "macos", "linux": "linux"}.get(sys.platform, "unknown")
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine, machine)
    release = platform.version() if system == "windows" else platform.release()
    number = re.match(r"\d+(?:\.\d+)*", release)
    language = (locale.getlocale()[0] or "").partition("_")[0].lower()
    return {"version": version.app_version(), "commit": version.git_commit() or "",
            "os": system, "os_version": number.group() if number else "unknown",
            "arch": arch if arch in {"x64", "arm64", "x86", "i386", "i686", "armv7l"} else "unknown",
            "surface": "desktop" if os.getenv("NABLA_DESKTOP_SHELL") == "1" else "web",
            "lang": language if re.fullmatch("[a-z]{2,3}", language) else "unknown"}


def build(app, loop: asyncio.AbstractEventLoop, *, clock=time.time) -> ProblemReports:
    """키링 읽기는 동기 호출자, 토큰 갱신은 Connect 를 띄운 루프에서 한다."""
    def account():
        manager = getattr(app.state, "connect_manager", None)
        if manager is None or manager.store.get_settings()["relay_url"] != _RELAY:
            return None
        auth = manager.store.load_auth(_RELAY)
        if not auth or auth.get("relay_url") != _RELAY:
            return None
        profile = connect_store.account_profile(auth)
        return {"id": profile["user_id"], "email": profile["email"]}

    def login():
        manager = getattr(app.state, "connect_manager", None)
        if manager is None or not loop.is_running():
            raise ReportRefusal(503, "unavailable")
        if manager.store.get_settings()["relay_url"] != _RELAY:
            return None
        pending = asyncio.run_coroutine_threadsafe(manager._require_access_token(_RELAY), loop)
        try:
            relay, token, auth = pending.result(timeout=_LOGIN_TIMEOUT)
        except TimeoutError:
            pending.cancel()
            raise ReportRefusal(503, "unavailable") from None
        except ConnectError as exc:
            if exc.status == 401 and exc.code == "not_signed_in":
                return None
            raise ReportRefusal(503, "unavailable") from None
        # 갱신 도중의 계정 전환과 릴레이 변경도 확인한다. 만료된 옛 토큰은 갱신 실패일 수 있다.
        if relay != _RELAY or auth.get("relay_url") != _RELAY or manager.store.get_settings()["relay_url"] != _RELAY:
            return None
        if token != auth.get("access_token") or int(auth.get("expires_at") or 0) <= clock():
            raise ReportRefusal(503, "unavailable")
        return {"id": connect_store.account_profile(auth)["user_id"], "token": token}

    return ProblemReports(app.state.api_auth.root, clock=clock, app_info=_app_info, account=account, login=login)


class NoStore:
    """인증 단계에서 거절한 답까지 신고 주소에만 저장을 막는다."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        owner = path == "/api/share" or path.startswith("/api/share/")
        engine = path.startswith("/api/connections/") and path.endswith(("/engine/share", "/engine/share/reports"))
        service = path.startswith("/api/service/") or (path.startswith("/api/connections/") and "/engine/service/" in path)
        if scope["type"] != "http" or not (owner or engine or service):
            return await self.app(scope, receive, send)

        async def respond(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, respond)


async def refusal(request: Request, exc: ReportRefusal):
    return JSONResponse({"detail": exc.code}, status_code=exc.status)


def _service(request: Request) -> ProblemReports:
    service = getattr(request.app.state, "problem_reports", None)
    if service is None:
        raise ReportRefusal(503, "unavailable")
    return service


def _owner(request: Request) -> ProblemReports:
    if request.state.nabla_auth.get("kind") not in {"session", "token", "tailnet"}:
        raise ReportRefusal(403, "not_allowed")
    return _service(request)


def _local(request: Request) -> ProblemReports:
    if not chat_engine_api._on_this_computer(request.scope):
        raise ReportRefusal(409, "on_that_computer")
    return _service(request)


async def _body(request: Request):
    # FastAPI 의 검증 오류에 원문이 실리지 않게 한다. 엔진의 거절은 연결 검사와 감사 안에서 만든다.
    try:
        raw = await request.body()
        return json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return None


def _fields(body: Any, *allowed: str) -> dict:
    if not isinstance(body, dict) or (allowed and body.keys() - set(allowed)):
        raise ReportRefusal(422, "invalid")
    return body


@router.get("/share")
def settings(request: Request):
    return _owner(request).settings()


@router.put("/share")
def change_settings(request: Request, body=Depends(_body)):
    api_auth.require_session(request, "session")
    service = _local(request)
    changes = _fields(body, "reports", "with_account", "usage")
    if "usage" in changes:
        raise ReportRefusal(409, "not_offered")
    return service.update_settings(**changes)


@router.delete("/share")
def delete_all(request: Request, body=Depends(_body)):
    api_auth.require_session(request, "session")
    service = _local(request)
    if body != {}:
        raise ReportRefusal(422, "invalid")
    service.delete_all()
    return {"ok": True}


@router.post("/share/reports")
def create(request: Request, body=Depends(_body)):
    service = _owner(request)
    by = "person" if request.state.nabla_auth["kind"] == "session" else "agent"
    return service.create({**_fields(body), "by": by})


@router.get("/share/reports")
def list_reports(request: Request):
    return _owner(request).list_reports()


@router.get("/share/reports/{report_id}")
def get(report_id: str, request: Request):
    return _owner(request).get(report_id)


@router.patch("/share/reports/{report_id}")
def update(report_id: str, request: Request, body=Depends(_body)):
    api_auth.require_session(request, "session")
    return _local(request).update(report_id, **_fields(body, "excerpt", "with_account"))


@router.post("/share/reports/{report_id}/send")
def send(report_id: str, request: Request, body=Depends(_body)):
    api_auth.require_session(request, "session")
    service = _local(request)
    digest = _fields(body, "digest").get("digest")
    if not isinstance(digest, str):
        raise ReportRefusal(422, "invalid")
    return service.send(report_id, digest)


@router.post("/share/reports/{report_id}/dismiss")
def dismiss(report_id: str, request: Request, body=Depends(_body)):
    api_auth.require_session(request, "session")
    service = _local(request)
    if body != {}:
        raise ReportRefusal(422, "invalid")
    return service.dismiss(report_id)


def _engine(request: Request, conn_id: str, route: str, work):
    def checked(conn):
        try:
            return work(_service(request))
        except ReportRefusal as exc:
            raise EngineError(exc.status, exc.code, exc.code) from None

    return chat_engine_api._serve(request, conn_id, route, checked)


def _review_enabled(service: ProblemReports) -> bool:
    try:
        return bool(importlib.import_module("backend.tenancy_license").is_admin(service._root))
    except ModuleNotFoundError as exc:
        if exc.name == "backend.tenancy_license":
            return False
        raise


@router.get(_ENGINE)
def engine_share(conn_id: str, request: Request):
    def share(service: ProblemReports):
        body: dict[str, Any] = {"reports": service.report_mode()}
        if _review_enabled(service):
            body["review"] = True
        return body

    return _engine(request, conn_id, "share", share)


@router.post(_ENGINE + "/reports")
def engine_report(conn_id: str, request: Request, body=Depends(_body)):
    def draft(service):
        from backend.automations.agent_authoring import roster_id

        data = _fields(body)
        agent = data.get("agent")
        if isinstance(agent, dict) and isinstance(agent.get("provider"), str):
            agent["provider"] = roster_id(agent["provider"])
        return service.create({**data, "by": "agent"})

    return _engine(request, conn_id, "share.reports", draft)
