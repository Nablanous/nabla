"""본인의 다른 컴퓨터가 이 컴퓨터의 제공자를 보고 로그인하는 길(D883) - `own_computers.Door` 로만 닿는다.

- **로그인은 이 컴퓨터에서 돈다.** 공식 CLI 를 앱 안 로그인 세션(`agent_login`)으로 띄우고, 다른 컴퓨터에는 승인 페이지의 주소 · 일회용 코드 · 지금 단계만 말한다. 자격은 CLI 가 늘 두던
  곳에 남고, 화면 조각 · 경로 · 명령의 출력은 어떤 답에도 싣지 않는다.
- **시작은 사람이 누른 그 한 번이다.** 화면이 누를 때마다 번호(`attempt`)를 새로 짓는다. 같은 번호가 다시 오면 하던 것을 보여 줄 뿐 새로 시작하지 않는다 - 답을 잃은 화면이 되물어도, 이미
  끝난 부탁이 되풀이되어도 로그인이 또 열리지 않는다. 주소와 코드는 시작한 그 컴퓨터만 읽는다. 한 계정의 로그인은 하나라 나중에 누른 것이 앞의 것을 닫는다(이 컴퓨터에서 누른 것과 같다).
- **승인이 있는 동안만이다.** 도는 내내 그 컴퓨터를 아직 들이는지 다시 본다. 승인을 거두거나 이 컴퓨터를 닫으면(끄기 · 로그아웃) 하던 로그인도 끝난다.
- **끝났다는 말은 따로 확인한다.** 이 컴퓨터의 상태를 새로 재어 로그인됐다고 나올 때만 `signed_in` 이다. 이미 이어진 계정이면 `duplicate` 다.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Body, HTTPException, Request

from backend import agent_catalog, agent_login, api_auth, api_errors, audit, ingress, repository_edit, roster, roster_api

if TYPE_CHECKING:
    from backend.terminal.session import TerminalSession

DETACH_TTL = 180.0                  # 뒤로 간 브라우저 탭은 되묻기를 1분에 한 번으로 늦춘다 - 사람이 휴대폰에서 승인하는 동안 끊지 않는다
PAGE_WAIT = 90.0                    # 이만큼 기다려도 승인 페이지가 없으면 그 CLI 는 여기서 끝낼 수 없다
CONFIRM_FOR = 30.0
LOOK_EVERY = 3.0
AT_ONCE = 4
KEEP = 200
_ATTEMPT = re.compile(r"[A-Za-z0-9-]{16,64}")
_PASTED = re.compile(r"[!-~]{4,2048}")
_STATUS = ("installed", "logged_in", "checking", "email", "org", "uniqueness_verified", "duplicate_of", "key")
_OPEN = ("starting", "checking")
_NOT_STARTED = "Could not start the sign-in on that computer"

_log = logging.getLogger("nabla.away_sign_ins")
router = APIRouter()


def _asker(request: Request) -> ingress.Device:
    """부탁한 컴퓨터. 이 컴퓨터의 세션 · 토큰도, 에이전트와 비서의 연결도, 초대받은 사람도 이 길로는 아무것도 못 한다 - 이 컴퓨터의 로그인 창은 `roster_api` 의 문이 연다."""
    device = api_auth.own_device(request)
    if device is None:
        raise HTTPException(403, "Only your other computers can use this")
    return device


def _no_store(content: dict[str, Any]):
    from fastapi.responses import JSONResponse

    return JSONResponse(content, headers={"Cache-Control": "no-store"})


# ── 제공자와 계정 ─────────────────────────────────────────────────────────────────────
@router.get("/provider-accounts")
async def provider_accounts(request: Request, opened: bool = False):
    """이 컴퓨터에 들인 제공자의 계정마다 한 줄 - 화면이 이 컴퓨터의 목록과 같은 낱말로 그린다. 경로와 키는 싣지 않는다. `opened` 는 `roster_agent_status` 의 것과 같다."""
    from backend.accounts import names

    _asker(request)
    found = await asyncio.to_thread(agent_catalog.base_registrations)
    states = await asyncio.gather(*(roster_api.screen_status_async(doc, opened=opened) for _, doc, _ in found))
    return _no_store({"accounts": [{
        "id": doc["id"], "harness": harness, "name": str(doc.get("name") or doc["id"]), "title": names.title(doc), "account": account,
        "enabled": doc.get("enabled") is not False,
        "wsl": (doc.get("engine") or {}).get("wsl_distro"),
        "status": {key: state[key] for key in _STATUS if key in state},
        "sign_in": _way(doc),
    } for (harness, doc, account), state in zip(found, states)]})


def _way(doc: dict[str, Any]) -> dict[str, Any] | None:
    """다른 컴퓨터에서 끝낼 수 있는 로그인이면 그 모양, 아니면 None. `signs_out` 이면 누르기 전에 먼저 말해야 한다(`agent_installers.AWAY_LOGINS`)."""
    found = agent_login.away_command_for(doc)
    return {"signs_out": bool(found[2].get("signs_out"))} if found else None


# ── 로그인 하나 ───────────────────────────────────────────────────────────────────────
@dataclass
class _Attempt:
    id: str
    agent_id: str
    asker: ingress.Device
    stage: str = "starting"
    detail: str = ""
    session: "TerminalSession | None" = None
    was_out: bool = False                                      # 시작할 때 로그아웃돼 있었다 - 로그인됐다는 말이 곧 이 로그인의 끝이다
    code_sent: bool = False

    def view(self) -> dict[str, Any]:
        prompt = (self.session.auth_prompt if self.session is not None and self.stage == "starting" else None) or {}
        return {"attempt": self.id, "agent_id": self.agent_id, "stage": "approve" if prompt else self.stage, "detail": self.detail,
                "url": prompt.get("url"), "code": prompt.get("code"), "paste": bool(prompt.get("paste")) and not self.code_sent,
                "rejected": bool(prompt.get("rejected"))}

    def end(self, stage: str, detail: str = "") -> None:
        self.stage, self.detail, session, self.session = stage, detail, self.session, None
        if session is not None:
            from backend.terminal import session as term

            term.registry.close(session.id)


class SignIns:
    """이 앱이 지금까지 받은 부탁들. 메모리에만 있다 - 앱을 다시 켜면 하던 로그인도 함께 끝난다."""

    def __init__(self) -> None:
        self._attempts: OrderedDict[str, _Attempt] = OrderedDict()
        self._tasks: set[asyncio.Task[None]] = set()

    def find(self, asker: ingress.Device, attempt_id: str) -> _Attempt:
        found = self._attempts.get(attempt_id)
        if found is None or found.asker.jkt != asker.jkt:
            raise HTTPException(404, "This sign-in is no longer open")
        if found.session is not None:
            found.session.detached_at = time.time()            # 묻는 동안은 보는 사람이 있다
        return found

    def start(self, asker: ingress.Device, agent_id: str, attempt_id: str) -> _Attempt:
        found = self._attempts.get(attempt_id)
        if found is not None:
            if (found.asker.jkt, found.agent_id) != (asker.jkt, agent_id):
                raise HTTPException(409, "Start this sign-in again")
            return found
        if sum(a.stage in _OPEN for a in self._attempts.values()) >= AT_ONCE:
            raise HTTPException(429, "Finish the other sign-ins on that computer first")
        found = self._attempts[attempt_id] = _Attempt(attempt_id, agent_id, asker)
        for old in [key for key, a in self._attempts.items() if a.stage not in _OPEN][:max(0, len(self._attempts) - KEEP)]:
            del self._attempts[old]
        task = asyncio.create_task(self._run(found))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return found

    async def _run(self, attempt: _Attempt) -> None:
        try:
            session = await self._open(attempt)
        except (KeyError, repository_edit.DocumentConflict):
            return attempt.end("failed", "This account changed during the sign-in")
        except ValueError as exc:
            return attempt.end("failed", api_errors.own_detail(exc, fallback=_NOT_STARTED, logger=_log, context="A sign-in asked for by another computer"))
        except Exception:  # noqa: BLE001 - 띄우지 못한 까닭은 그 컴퓨터의 로그에 남는다
            _log.warning("Could not open a sign-in asked for by another computer", exc_info=True)
            return attempt.end("failed", _NOT_STARTED)
        attempt.session, session.login_detach_ttl = session, DETACH_TTL
        if attempt.stage != "starting":                        # 띄우는 사이에 그만두었다
            return attempt.end(attempt.stage, attempt.detail)
        audit.record("provider_sign_in", "Sign-in started from another computer", agent=attempt.agent_id)
        unfinished = await self._until_done(attempt, session)
        if attempt.stage != "starting":                        # 그 사이에 그만두었다
            return None
        if unfinished:
            return attempt.end(*unfinished)
        attempt.end("checking")
        attempt.end(*await self._confirm(attempt.agent_id))

    @staticmethod
    async def _until_done(attempt: _Attempt, session: "TerminalSession") -> tuple[str, str] | None:
        """로그인이 끝날 때까지 기다린다. 마치지 못했으면 그 단계와 까닭이다."""
        opened = looked = time.monotonic()
        while session.alive:
            if not attempt.asker.let_in():
                return "ended", ""
            if session.auth_prompt is None and time.monotonic() - opened > PAGE_WAIT:
                return "failed", "Sign in on that computer instead"
            if attempt.code_sent and attempt.was_out and time.monotonic() - looked > LOOK_EVERY:
                if await asyncio.to_thread(_outcome, attempt.agent_id):   # 로그인을 마치고도 끝나지 않는 CLI 가 있다(옛 `agy` 는 대화 화면으로 간다)
                    return None
                looked = time.monotonic()
            await asyncio.sleep(0.2)
        if session.close_reason is not None:                   # 그 컴퓨터에서 다시 로그인했거나, 묻는 화면이 사라졌다
            return "ended", ""
        for _ in range(60):                                    # 종료 코드는 마지막 화면 조각 뒤에 온다
            if session.exit_note is not None:
                break
            await asyncio.sleep(0.05)
        return None if session.exitstatus == 0 else ("failed", "")

    @staticmethod
    async def _open(attempt: _Attempt) -> "TerminalSession":
        doc = await asyncio.to_thread(roster.get_agent, attempt.agent_id)
        if doc is None:
            raise KeyError(attempt.agent_id)
        if doc.get("enabled") is False:
            raise agent_login.NotOpened("Turn this on on that computer first")
        plan = await asyncio.to_thread(agent_login.plan, doc, away=True)
        attempt.was_out = (await roster_api.screen_status_async(doc)).get("logged_in") is False
        return await asyncio.to_thread(agent_login.start, plan, loop=asyncio.get_running_loop(),
                                       on_finished=lambda: roster_api.invalidate_status_refresh(attempt.agent_id))

    @staticmethod
    async def _confirm(agent_id: str) -> tuple[str, str]:
        until = time.monotonic() + CONFIRM_FOR
        while True:
            found = await asyncio.to_thread(_outcome, agent_id)
            if found:
                return found
            if time.monotonic() > until:
                return "unconfirmed", ""
            await asyncio.sleep(1.5)


def _outcome(agent_id: str) -> tuple[str, str] | None:
    """그 계정의 상태를 지금 새로 재어 로그인이 어떻게 끝났는지 읽는다. 아직 로그인되지 않았으면 None 이다."""
    from backend.accounts import store as accounts

    doc = roster.get_agent(agent_id)
    # 방금 로그인한 계정이 이미 이어진 것이면 등록이 벌써 거두어졌을 수 있다
    state = roster_api.fresh_status(doc) if doc is not None else accounts.recent_duplicate_outcome(agent_id)
    if state is None:
        return "failed", "This account was removed on that computer"
    if state.get("duplicate_of"):
        return "duplicate", ""
    return ("signed_in", "") if state.get("logged_in") is True and state.get("uniqueness_verified") is not False else None


def _desk(request: Request) -> SignIns:
    found = getattr(request.app.state, "away_sign_ins", None)
    if found is None:
        found = request.app.state.away_sign_ins = SignIns()
    return found


@router.post("/provider-sign-ins")
async def start_sign_in(request: Request, body: dict[str, Any] = Body(...)):
    asker = _asker(request)
    agent_id, attempt = body.get("agent_id"), body.get("attempt")
    if set(body) != {"agent_id", "attempt"} or not isinstance(agent_id, str) or not isinstance(attempt, str) or not _ATTEMPT.fullmatch(attempt):
        raise HTTPException(400, "Send agent_id and attempt")
    return _no_store(_desk(request).start(asker, agent_id, attempt).view())


@router.get("/provider-sign-ins/{attempt}")
async def read_sign_in(attempt: str, request: Request):
    return _no_store(_desk(request).find(_asker(request), attempt).view())


@router.post("/provider-sign-ins/{attempt}/code")
async def paste_code(attempt: str, request: Request, body: dict[str, Any] = Body(...)):
    """승인 페이지가 준 코드를 기다리는 CLI 에 그 코드를 친다. 한 줄의 인쇄되는 글자이고 로그인마다 한 번이다 - 그 뒤에 CLI 가 무엇을 묻든 이 길로는 답할 수 없다. 틀린 코드였으면 화면이
    로그인을 새로 시작한다(이 컴퓨터의 카드도 그렇다)."""
    from backend.terminal import session as term

    found = _desk(request).find(_asker(request), attempt)
    code = body.get("code")
    if not isinstance(code, str) or not _PASTED.fullmatch(code):
        raise HTTPException(400, "That does not look like a code")
    session = found.session
    if session is None or found.code_sent or not (session.auth_prompt or {}).get("paste"):
        raise HTTPException(409, "This sign-in is not waiting for a code")
    found.code_sent = True
    try:
        async with asyncio.timeout(10):
            await asyncio.wrap_future(session.write(code))
            await asyncio.sleep(0.12)                          # 붙여 넣은 글과 Enter 가 한 덩어리로 가면 줄바꿈까지 코드로 읽는 CLI 가 있다
            await asyncio.wrap_future(session.write("\r"))
    except (OSError, term.SessionError):
        raise HTTPException(409, "This sign-in is no longer open") from None
    return _no_store(found.view())


@router.delete("/provider-sign-ins/{attempt}")
async def stop_sign_in(attempt: str, request: Request):
    found = _desk(request).find(_asker(request), attempt)
    if found.stage == "starting":
        found.end("ended")
    return _no_store(found.view())
