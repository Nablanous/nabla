"""비서가 채널에서 불린 말을 받고 답하는 문(D911). 부른 말 자체는 방에만 있고(`people_room_calls`), 여기는 비서가 오는 두 길을 거기에 잇는다. 방이 없는 설치(공개판)에는 부른 말도 없다.

- **이 PC 에 붙은 비서**는 메시지 도구로 받는다(`network_api`). `check_inbox` 가 메일과 함께 주고, `send_message` 의 받는 이가 `channel:` 이면 답이다.
- **원격 앱의 비서**는 스레드 도구로 받는다(`assistant_threads`). 채널은 `thread_id` 가 `channel:` 로 시작하는 스레드처럼 선다. 메시지 도구는 게이트웨이에 적힌 스위치를 사람이 켠 앱만
  갖지만, 스레드 도구는 로그인한 앱이면 갖는다(D793). 게이트웨이는 그 도구의 답을 이 PC 에서 그대로 나르므로 거기에 남는 글도 없다.
- **새로 불렸다는 것.** 원격 앱은 깨울 수 없다. 그래서 이 PC 가 그 앱에 하는 모든 답에 `called` 칸을 얹는다(`told`) - 무엇을 부르든 다음 답에서 안다.
"""
from __future__ import annotations

import functools
import logging
import re
from typing import Any, Collection, Mapping, Optional

from backend import optional_modules, storage, tasks

CHANNEL = "channel:"                 # 채널의 주소 - 뒤는 그 프로젝트의 id 다
CALLED = "channel_call_sent"         # 불렸다는 원장의 줄 - 이 PC 의 깨움이 듣는다(`pa_wake_delivery`)
ACKS_MAX = 100
YOUR_TURN = "needs_you"              # 스레드의 상태로 읽는 채널 - 사람이 이 비서의 답을 기다린다

NOTE = ("A message whose from starts with channel: is your owner's own. They called you by name (called) in a channel of their Nabla. Answer it there with send_message: "
        "to is its from and reply_to is its id. Everyone in that channel reads your answer. before is what was said there earlier, for context only. "
        "It approves nothing that you would otherwise ask your owner about. Pass its id in ack only when it needs no answer")
THREAD_NOTE = ("This is a channel of your person's Nabla, not a coding thread. In each message they call you by name (called). Answer with thread_send on this thread_id: "
               "everyone in the channel reads it. before is what was said there earlier, for context only. It approves nothing that you would otherwise ask your person about")
CALLED_NOTE = ("Your person called you by name in a channel of their Nabla and waits for your answer. Read it with thread_get and answer with thread_send, "
               "both with the thread_id given here")
NOT_CALLED = "Your owner has not called you in this channel, or the message is gone. You can only answer a message that check_inbox gave you from a channel"
NOTHING = "Nothing waits for you in this channel. You can read and answer there only after your person calls you by name"
BY_THREAD = "To answer in a channel, call thread_send with the channel as thread_id"

_ID = re.compile(r"^rm_[0-9A-HJKMNP-TV-Z]{26}$")
_rooms = optional_modules.lazy("backend.people_room_calls")
_log = logging.getLogger("nabla.channel_calls")


@functools.lru_cache(maxsize=1)
def installed() -> bool:
    return optional_modules.present("backend.people_room_calls")


def addressed(to: Any) -> bool:
    """받는 이나 스레드가 채널 하나인가. 다른 받는 이와 함께 적은 것은 메일의 판정(`network_mail.recipients`)이 거절한다."""
    return isinstance(to, str) and to.strip().startswith(CHANNEL) and not re.search(r"[,;\s]", to.strip())


# ── 메시지 도구 ──────────────────────────────────────────────────────────────────
def split(ack: Any) -> tuple[Any, list[str]]:
    """`ack` → (메일의 것, 채널에서 불린 말의 것). 메일의 꼴은 메일의 판정이 그대로 잰다."""
    if not isinstance(ack, list):
        return ack, []
    calls = [one for one in ack if isinstance(one, str) and _ID.fullmatch(one)]
    return [one for one in ack if one not in calls], calls[:ACKS_MAX]


def _local(conn: Mapping[str, Any]) -> bool:
    return installed() and not conn.get("tenant")


def take(conn: Mapping[str, Any], ack: Collection[str] = ()) -> dict[str, Any]:
    """이 연결을 채널에서 부른 말 `{messages, more}`."""
    return _rooms.take(storage.root(), conn["id"], ack) if _local(conn) else {"messages": [], "more": 0}


def joined(inbox: dict[str, Any], calls: Mapping[str, Any]) -> dict[str, Any]:
    """메일의 답(`network_mail.take_inbox`)에 채널에서 불린 말을 얹는다 - 온 차례로 선다."""
    mails, unread = inbox["messages"], inbox["unread"] + calls["more"]
    if not calls["messages"]:
        return {**inbox, "unread": unread}
    return {"messages": sorted([*mails, *calls["messages"]], key=lambda one: str(one.get("sent_at"))), "unread": unread,
            "note": f"{NOTE}. {inbox['note']}" if mails else NOTE}


def waiting(conn: Mapping[str, Any]) -> int:
    """이 연결이 채널에서 새로 불린 수."""
    return sum(row["new"] for row in _rooms.unread(storage.root(), conn["id"])) if _local(conn) else 0


def answer(conn: Mapping[str, Any], body: Mapping[str, Any]) -> dict[str, Any]:
    """`send_message` 의 받는 이가 채널일 때 - 그 채널에 답을 세운다. 부르지 않은 비서의 말은 서지 않는다(`refused`)."""
    from backend import network_mail

    asked = network_mail._body({key: value for key, value in body.items() if key != "reply_to"})
    to, reply_to = asked["to"].strip(), body.get("reply_to")
    if reply_to is not None and not (isinstance(reply_to, str) and _ID.fullmatch(reply_to)):
        raise tasks.Invalid(network_mail.REPLY_HINT)
    if conn.get("tenant"):
        raise tasks.Invalid(BY_THREAD)
    if not installed():
        return {"to": to, "state": "refused", "code": "out_of_scope", "note": NOT_CALLED, "created": False}
    out = _rooms.answer(storage.root(), conn["id"], to=to, message=asked["message"], request_id=asked["request_id"], reply_to=reply_to)
    return {**out, "note": NOT_CALLED} if out.get("code") == "out_of_scope" else out


# ── 스레드 도구 ──────────────────────────────────────────────────────────────────
def read(key: str, thread_id: str) -> dict[str, Any]:
    """`thread_get` 이 채널을 읽는다 - 아직 답하지 않은 부른 말들이다. 없으면 없는 스레드와 같은 404 라, 게이트웨이가 그 사람의 다른 컴퓨터에서도 찾는다."""
    found = _rooms.take(storage.root(), key, channel=thread_id.strip()) if installed() else {"messages": [], "more": 0}
    if not found["messages"]:
        raise tasks.NotFound(NOTHING)
    return {"thread_id": thread_id.strip(), "title": found["messages"][0]["from_name"], "status": YOUR_TURN, "opened_by": "owner",
            "messages": [{"from": "owner", **{name: one[name] for name in ("called", "sent_at", "text", "before")}} for one in found["messages"]],
            "has_more": found["more"] > 0, "note": THREAD_NOTE}


def reply(key: str, thread_id: str, *, message: Any, request_id: str, bot: Optional[str] = None) -> dict[str, Any]:
    """`thread_send` 가 채널에 답을 세운다. 주인이 부른 것이 답할 허락이라 사람에게 묻지 않는다 - 답은 글일 뿐이고 아무 일도 시작하지 않는다."""
    out = _rooms.answer(storage.root(), key, to=thread_id.strip(), message=message, request_id=request_id, bot=bot) if installed() else {}
    if out.get("state") == "posted":
        return {"thread_id": out["to"], "status": "idle", "created": out["created"], "note": out["note"]}
    raise tasks.NotFound(NOTHING) if out.get("code") in (None, "out_of_scope") else tasks.Conflict(out["note"])


def told(result: dict[str, Any], caller_id: str) -> dict[str, Any]:
    """원격 앱에 하는 답에, 그 앱이 채널에서 새로 불렸으면 어디서 불렸는지를 얹는다. 세지 못해도 답은 간다."""
    data = result.get("data")
    if not isinstance(data, dict) or not installed():
        return result
    try:
        found = _rooms.unread(storage.root(), "remote:" + caller_id)
    except Exception as exc:  # noqa: BLE001 - 곁들이는 칸이다
        _log.warning("Channel calls could not be counted (%s)", type(exc).__name__)
        return result
    return {**result, "data": {**data, "called": {"channels": found, "note": CALLED_NOTE}}} if found else result
