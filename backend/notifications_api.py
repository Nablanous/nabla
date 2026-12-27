"""알림 채널(D182)의 라우트. 정의 · 비밀 · 글은 `notifications`, 보내기는 `notify_delivery` 다.

쓰기(채널 만들기 · 고치기 · 지우기 · 시험 전송, 구독 바꾸기)는 모두 사람 확인(`require_human`)을 지난다 — 바깥으로 데이터를 보내는 목적지를
에이전트가 바꾸지 못하게 하는 경계다(Off 는 토큰 · 세션, 승인이 켜지면 브라우저 세션만, D163).

⚠️ 채널 라우트는 요청 몸을 pydantic 모델로 받지 않고 직접 읽는다. FastAPI 의 검증 실패(422)는 빠진 칸 하나에도 `input` 에 몸 전체를
되비추므로 웹훅 주소와 비밀이 응답에 실린다. 여기서는 칸 이름과 모양만 보고, 문장에는 값을 싣지 않는다. 주소 · 비밀의 검사는
`notifications.check_url` · `check_secret` 이 한다. 오류 응답에도 예외 문장을 그대로 싣지 않는다(파일 경로가 들 수 있다).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from backend import audit, notifications
from backend.api_auth import require_human

router = APIRouter()
_log = logging.getLogger("nabla.notifications")


class SubscriptionIn(BaseModel):
    # 구독의 칸에는 비밀이 없다 — 채널 id · 사건 이름뿐이라 pydantic 의 검증 문장이 되비춰도 된다
    model_config = ConfigDict(extra="forbid")
    channels: list[str] = Field(default_factory=list, max_length=notifications.MAX_CHANNELS)
    events: list[str] = Field(default_factory=list, max_length=8)
    chat: bool = False
    excerpt: bool = False


_CHANNEL_FIELDS = {"create": {"kind", "name", "url", "secret"}, "update": {"name", "url", "secret", "enabled"}}


async def _channel_body(request: Request, mode: str) -> dict[str, Any]:
    """채널 쓰기의 몸 — JSON 객체 하나. 모르는 칸 · 틀린 모양은 값을 되비추지 않는 400 이다."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001 — JSON 이 아니거나 비었다
        raise HTTPException(400, "Send the channel as a JSON object") from None
    if not isinstance(data, dict):
        raise HTTPException(400, "Send the channel as a JSON object")
    if set(data) - _CHANNEL_FIELDS[mode]:
        raise HTTPException(400, "The request has a field this endpoint does not accept")
    for key in ("kind", "name", "url", "secret"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise HTTPException(400, f"{key} must be text")
    if data.get("enabled") is not None and not isinstance(data["enabled"], bool):
        raise HTTPException(400, "enabled must be true or false")
    if mode == "create" and data.get("kind") not in notifications.KINDS:
        raise HTTPException(400, "Choose Slack or Buzz")
    return data


def _problem(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(404, str(exc))
    if isinstance(exc, notifications.SecretCleanupError):
        return HTTPException(500, str(exc))
    if isinstance(exc, notifications.ConfigError):
        return HTTPException(409, str(exc))
    if isinstance(exc, TimeoutError):
        return HTTPException(409, "Notification settings are busy — try again")
    if isinstance(exc, ValueError):
        return HTTPException(400, str(exc))
    _log.warning("Notification settings could not be saved (%s)", type(exc).__name__)
    return HTTPException(500, "Notification settings could not be saved")


def _target_exists(target: str, ident: str) -> bool:
    if target == "agent":
        from backend import roster

        return roster.get_agent(ident) is not None
    from backend.automations import store

    try:
        return bool(store.definition(ident))
    except (OSError, ValueError):
        return False


@router.get("/notifications")
def get_notifications():
    return notifications.view()


@router.post("/notifications/channels")
async def create_channel(request: Request, proof: dict = Depends(require_human)):
    body = await _channel_body(request, "create")
    try:
        ident = await asyncio.to_thread(notifications.create_channel, body["kind"], body.get("name"), body.get("url"),
                                        body.get("secret"), actor=audit.actor(proof))
    except Exception as exc:  # noqa: BLE001 — 문장을 고른 뒤 내보낸다(`_problem`)
        raise _problem(exc) from None
    return {"channel_id": ident, **await asyncio.to_thread(notifications.view)}


@router.put("/notifications/channels/{channel_id}")
async def update_channel(channel_id: str, request: Request, proof: dict = Depends(require_human)):
    body = await _channel_body(request, "update")
    try:
        await asyncio.to_thread(lambda: notifications.update_channel(
            channel_id, name=body.get("name"), url=body.get("url"), secret=body.get("secret"),
            enabled=body.get("enabled"), actor=audit.actor(proof)))
    except Exception as exc:  # noqa: BLE001
        raise _problem(exc) from None
    return await asyncio.to_thread(notifications.view)


@router.delete("/notifications/channels/{channel_id}")
def delete_channel(channel_id: str, proof: dict = Depends(require_human)):
    try:
        notifications.delete_channel(channel_id, actor=audit.actor(proof))
    except Exception as exc:  # noqa: BLE001
        raise _problem(exc) from None
    return notifications.view()


@router.post("/notifications/channels/{channel_id}/test")
async def test_channel(channel_id: str, request: Request, proof: dict = Depends(require_human)):
    try:
        result = await request.app.state.notifier.test(channel_id)
    except Exception as exc:  # noqa: BLE001
        raise _problem(exc) from None
    return {"test": result, **await asyncio.to_thread(notifications.view)}


@router.put("/notifications/subscriptions/{target}/{target_id}")
def set_subscription(target: str, target_id: str, body: SubscriptionIn, proof: dict = Depends(require_human)):
    if target not in notifications.EVENTS:
        raise HTTPException(404, "Alerts are set per agent or per Routine")
    # 끄기는 대상이 없어도 받는다 — 지운 에이전트의 구독을 걷을 수 있게
    if body.channels and body.events and not _target_exists(target, target_id):
        raise HTTPException(404, "Agent not found" if target == "agent" else "Routine not found")
    try:
        sub = notifications.set_subscription(target, target_id, channels=body.channels, events=body.events,
                                             chat=body.chat, excerpt=body.excerpt, actor=audit.actor(proof))
    except Exception as exc:  # noqa: BLE001
        raise _problem(exc) from None
    return {"subscription": sub, **notifications.view()}
