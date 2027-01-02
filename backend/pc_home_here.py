"""이 컴퓨터를 주인의 AI 앱에 한 번 눌러 연결하고 기본으로 고른다(D870) - Settings › Computers 의 한 줄과, 연결되지 않은 컴퓨터에서 뜨는 알림이 쓴다.

이 컴퓨터가 게이트웨이에 제 이야기를 하고(`_ask`, 답은 `pc_home_door`), 사람이 누르면 게이트웨이의 제안에 제 허락을 적은 뒤 연결을 청한다. 게이트웨이가 릴레이 너머로 이 컴퓨터에 서명된 확인을 보내
그 허락을 듣고서야 연결이 바뀐다.

- 게이트웨이의 주소와 서명 열쇠는 앱에 박힌 것뿐이다(`ed.GATEWAY`, `cp.DEFAULT_TRUSTED_MCP_KEYS`). 답이 다른 열쇠나 다른 계정을 말하면 허락하지 않는다.
- 게이트웨이가 연결하지 않았으면 방금 적은 허락을 거둔다. 앞의 연결은 새 연결이 선 뒤에만 거둔다.
- 알림은 이 컴퓨터가 묻고 이 컴퓨터가 고른다 - 게이트웨이나 앱이 연결되지 않은 컴퓨터에 알림을 밀어 넣는 길은 없다. 한 번 닫은 알림은 이 컴퓨터에서 다시 뜨지 않는다.
- 연결된 컴퓨터는 다른 컴퓨터가 새로 연결됐거나 기본이 옮겨 갔으면 사람에게 한 번 말한다(`_news`). 게이트웨이는 다른 컴퓨터에서 사람이 눌렀는지 알지 못하므로, 훔친 로그인으로 이은 낯선 컴퓨터가 말없이
  있지 못하게 한다. 이 컴퓨터에서 누른 일은 말하지 않는다.
- 이 컴퓨터가 꺼 둔 일(Make this computer reachable, Allow Remote MCP apps)이면 먼저 말을 걸지 않는다. 서버에 닿지 못하거나 옛 서버면 화면은 전과 같다.
- 저장된 비밀은 나가지 않는다. 가는 것은 공개 열쇠, 릴레이가 서명한 계정 증명, 이 컴퓨터의 서명뿐이다.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

import httpx

from backend import atomic_io, audit, connect_protocol as cp, connection_contact, engine_delegation as ed, engine_grants, filelock, loopback_peer, pc_home, pc_home_links as links, tasks
from backend import assistant_work, pc_home_callers
from backend.connect_errors import ConnectError

URL = ed.GATEWAY + "/mcp"            # 새 주소가 아니다 - 앞단 프록시가 이미 여는 경로이고, 이 호출을 모르는 서버는 401 이다
SECONDS = 12.0                       # 게이트웨이가 제 서버를 기다리는 10초보다 길다
MAX_ANSWER = 64 * 1024
HELD_SECONDS = 100.0                 # 화면이 2분마다 묻는 알림은 이 사이에 한 번만 서버에 간다
HELD_FOR = {"linked": 1800.0,        # 연결된 컴퓨터는 반 시간에 한 번, 이 계정으로 로그인한 앱이 없거나 옛 서버면 하루에 한 번이다
            "unknown_account": 86400.0, "server_too_old": 86400.0}
NOTICES = ("asked", "connect")       # 앱이 이 컴퓨터를 청했다 · 앱들이 다른 컴퓨터에서 일하고 있다
NEWS = ("joined", "moved")           # 다른 컴퓨터가 새로 연결됐다 · 앱들의 기본이 다른 컴퓨터로 옮겨 갔다

#: 거절의 코드 → 상태와 화면의 글. 앞의 넷은 이 컴퓨터가 스스로 말을 걸지 않는 까닭이다
SAID = {
    "not_signed_in": (409, "Sign in to Nabla on this computer first."),
    "other_relay": (409, "This computer uses another relay server, so Nabla's server cannot reach it."),
    "host_off": (409, "Turn on Make this computer reachable first."),
    "apps_off": (409, "Turn on Allow Remote MCP apps first."),
    "server_too_old": (409, "Nabla's server cannot connect a computer from here yet. Sign in to Nabla again from your AI app while this computer is on, and pick it there."),
    "unknown_account": (409, "No AI app has signed in to Nabla with this Google account yet. Add Nabla to Claude, ChatGPT or another app first."),
    "clock_wrong": (409, "This computer's clock is wrong. Set it to the right time and try again."),
    "not_reachable": (409, "Nabla's server could not reach this computer. Wait until it says Relay connected and try again."),
    "too_many_computers": (409, f"{links.MAX_LINKED} computers are connected already. Disconnect one of them in Nabla on that computer and try again."),
    "not_linked": (409, "This computer is not connected to your AI apps. Connect it first."),
    "unknown_app": (404, "This AI app is not connected to your account. Refresh the list and try again."),
    "already_connecting": (409, "This computer is being connected right now. Wait a moment."),
    "access_revoked": (409, "Access for remote apps was revoked on this computer (Settings › Agent access), so it cannot be connected."),
    "rate_limited": (429, "Too many tries. Wait a minute and try again."),
    "server_unreachable": (502, "Could not reach Nabla's server. Check the internet connection and try again."),
    "not_confirmed": (502, "Nabla's server did not confirm it in time. Look here again in a minute before you try again."),
    "invalid_call": (502, "Nabla's server did not accept this computer. Sign in to Nabla on this computer again, then try again."),
    "invalid_offer": (502, "This app could not check the answer from Nabla's server. Update Nabla and try again."),
    "server_busy": (503, "Nabla's server could not do this right now. Try again in a moment."),
}

_TRANSPORT: Optional[httpx.AsyncBaseTransport] = None                              # 시험이 바꾼다
_PRESSED: set[tuple[str, str]] = set()                                            # 지금 연결하는 (주인, 기기) - 두 창에서 함께 누르면 서로의 허락을 거둔다


@dataclass(frozen=True)
class _Here:
    store: Any
    owner: str                           # Connect 계정의 id
    device: str
    name: str
    off: Optional[str]                   # 지금 연결할 수 없는 까닭(`SAID` 의 열쇠)

    @property
    def grants(self) -> Path:
        return self.store.connect_dir / "engine-grants"

    @property
    def key(self) -> tuple[str, str]:
        return self.owner, self.device


@dataclass(frozen=True)
class _Heard:
    """게이트웨이에서 마지막으로 들은 것."""
    until: float                         # 이때까지 다시 쓴다
    paired: bool                         # 그때 이 컴퓨터에 허락이 있었는가 - 달라졌으면 바로 다시 묻는다
    view: dict[str, Any]
    others: dict[str, dict[str, Any]]    # 연결된 다른 컴퓨터 - id → 이름과 기본인가. 끊긴 기본은 뺀다


_HELD: dict[tuple[str, str], _Heard] = {}


def _said(code: str) -> ConnectError:
    """화면이 그대로 보이는 고정 문장 - 서버나 릴레이가 보낸 글은 싣지 않고, 모르는 코드는 `server_busy` 다."""
    code = code if code in SAID else "server_busy"
    return ConnectError(SAID[code][0], code, SAID[code][1])


def _here(store: Any) -> _Here:
    settings = store.get_settings()
    relay = str(settings.get("relay_url") or "").rstrip("/")
    owner = str(((store.load_auth(relay) or {}).get("account") or {}).get("user_id") or "") if relay else ""
    off = ("not_signed_in" if not owner else "other_relay" if relay != ed.RELAY else "host_off" if not settings.get("host_enabled")
           else "apps_off" if not settings.get("allow_remote_mcp", True) else None)
    return _Here(store, owner, store.get_or_create_device_key()[2], str(settings.get("device_name") or ""), off)


# ── 게이트웨이에 묻기 ─────────────────────────────────────────────────────────
async def _account(manager: Any, here: _Here) -> dict[str, Any]:
    """릴레이가 방금 서명한, 이 컴퓨터가 이 Google 계정의 것이라는 증명."""
    try:
        me = await manager.host_runner._fetch_engine_account_me(ed.RELAY, here.device)
    except ConnectError as exc:
        raise _said("not_signed_in" if exc.code == "not_signed_in" else "server_unreachable") from None
    except (httpx.HTTPError, OSError):
        raise _said("server_unreachable") from None
    if me.get("user_id") != here.owner or not isinstance(me.get("engine_account"), str) or not isinstance(me.get("engine_account_proof"), str):
        raise _said("not_signed_in")
    return me


async def _ask(here: _Here, me: Mapping[str, Any], op: str, *, app: Optional[str] = None) -> dict[str, Any]:
    """이 컴퓨터의 기기 열쇠로 서명한 호출 하나와 그 답. 거절은 `ConnectError` 다."""
    priv, _public, _device = await asyncio.to_thread(here.store.get_or_create_device_key)
    body = pc_home.encode_json({"audience": URL, "issued": int(time.time()), "nonce": secrets.token_hex(16), "key": cp.ed25519_public_key_to_b64(priv),
                                "account": me["engine_account"], "proof": me["engine_account_proof"], "op": op, **({"app": app} if app is not None else {})})
    try:
        async with asyncio.timeout(SECONDS), httpx.AsyncClient(timeout=SECONDS, trust_env=False, follow_redirects=False, transport=_TRANSPORT,
                                                               verify=loopback_peer.default_ssl_context(trust_env=False)) as client:
            resp = await client.post(URL, content=body, headers={"Authorization": "Bearer " + cp.sign_computer_call(priv, body), "Content-Type": "application/json",
                                                                 "Accept": "application/json", "Accept-Encoding": "identity"})
    except (TimeoutError, httpx.HTTPError, OSError):
        raise _said("server_unreachable") from None
    if resp.status_code in (401, 404, 405):
        raise _said("server_too_old")
    if resp.status_code == 429:
        raise _said("rate_limited")
    try:
        said = resp.json() if resp.status_code == 200 and len(resp.content) <= MAX_ANSWER else None
    except ValueError:
        said = None
    if not isinstance(said, dict):
        raise _said("server_unreachable")
    if said.get("ok") is not True:
        raise _said(str(said.get("code")))
    if said.get("known") is not True:
        raise _said("unknown_account")
    return said


def _grant(here: _Here, link: Any) -> Optional[dict[str, Any]]:
    """게이트웨이가 말하는 연결에 이 컴퓨터의 허락이 지금 살아 있는가."""
    try:
        return engine_grants.active_home(here.grants, link, here.owner) if isinstance(link, str) else None
    except (ValueError, TypeError, OSError, KeyError):
        return None


def _apps(value: Any) -> Optional[dict[str, Any]]:
    """옛 서버는 이 칸을 보내지 않는다. 화면에는 자리 네 칸만 보낸다."""
    if not isinstance(value, dict) or type(value.get("limit")) is not int or not isinstance(value.get("rows"), list):
        return None
    return {"limit": value["limit"],
            "rows": [{"id": row["id"], "name": links.clean_name(row.get("name")), "added_at": connection_contact.latest_stamp(row.get("added_at")),
                      "last_contact_at": connection_contact.latest_stamp(row.get("last_contact_at"))}
                     for row in value["rows"] if isinstance(row, dict) and tasks.valid_connection_id(row.get("id"))]}


def _view(here: _Here, said: Mapping[str, Any], before: Optional[dict[str, set[str]]] = None) -> dict[str, Any]:
    """화면의 상태 - 게이트웨이의 기록과 이 컴퓨터의 허락이 모두 있어야 연결된 것이다. 두 컴퓨터의 화면이 같은 `main` 을 읽는다."""
    grant = _grant(here, said.get("link"))
    linked = bool(grant)
    apps = _apps(said.get("apps")) if linked else None
    # 잘못된 줄을 거른 목록으로는 어느 자리가 사라졌는지 알 수 없다.
    if grant and before and apps and len(apps["rows"]) == len(said["apps"]["rows"]):
        known = before.get(assistant_work.scope(grant), set())
        pc_home_callers.mark_removed(grant, known - {row["id"] for row in apps["rows"]})
    rows = [{"name": here.name if row.get("this") is True else links.clean_name(row.get("name")), "os": links.about({"platform": row.get("os")}).get("os"),
             "main": row.get("main") is True, "this": row.get("this") is True, **({"left": True} if row.get("left") is True else {})}
            for row in said.get("computers") or () if isinstance(row, dict) and (linked or row.get("this") is not True)][:links.MAX_LINKED]
    return {"status": "linked" if linked else "not_linked", "computers": rows, "main": next((row for row in rows if row["main"]), None),
            "asked_by": None if linked else links.clean_name(said.get("asked_by")) or None, "apps": apps}


async def look(manager: Any, *, notice: bool = False) -> dict[str, Any]:
    """이 컴퓨터가 주인의 AI 앱에 이어져 있는가 → `{status, …}`. `status` 는 `linked` · `not_linked` · `off`(까닭은 `reason`) · 서버의 거절(`SAID` 의 열쇠, 글은 `message`)이다.
    `notice` 는 알림을 띄울지 묻는 화면의 되풀이다: 들은 답을 한동안(`HELD_SECONDS` · `HELD_FOR`) 다시 쓰고, 연결되지 않은 채 알림을 다 닫은 컴퓨터는 서버에 묻지 않는다. 띄울 것이 있으면 `notice` 가
    `NOTICES` 나 `NEWS` 의 하나이고, `NEWS` 면 `computer` 가 그 컴퓨터의 이름이다."""
    here = await asyncio.to_thread(_here, manager.store)
    if here.off:
        return {"status": "off", "reason": here.off, "message": SAID[here.off][1], "apps": None}
    paired = await _paired(here)
    if not notice:
        return (await _hear(manager, here, paired)).view
    if not paired and len(await asyncio.to_thread(_closed, here)) == len(NOTICES):
        return {"status": "quiet", "notice": None}                                 # 더 띄울 것이 없다 - 묻지도 않는다
    heard = _HELD.get(here.key)
    if heard is None or heard.until <= time.monotonic() or heard.paired != paired:
        heard = await _hear(manager, here, paired)
    return {**heard.view, **await asyncio.to_thread(_news if heard.view["status"] == "linked" else _notice, here, heard)}


async def _paired(here: _Here) -> bool:
    """이 컴퓨터에 살아 있는 허락이 있는가."""
    return (await asyncio.to_thread(engine_grants.active_home_summary, here.grants, here.owner))["paired"]


async def _hear(manager: Any, here: _Here, paired: bool) -> _Heard:
    said: Mapping[str, Any] = {}
    try:
        before = await asyncio.to_thread(pc_home_callers.seen_by_scope) if paired else None
        said = await _ask(here, await _account(manager, here), "look")
        view = await asyncio.to_thread(_view, here, said, before)
    except ConnectError as exc:
        view = {"status": exc.code, "message": exc.message, "apps": None}
    heard = _HELD[here.key] = _Heard(time.monotonic() + HELD_FOR.get(view["status"], HELD_SECONDS), paired, view, _others(said))
    return heard


# ── 사람이 누르는 것 ──────────────────────────────────────────────────────────
async def connect(manager: Any) -> dict[str, Any]:
    """이 컴퓨터를 주인의 AI 앱에 연결한다 - 브라우저 세션이 있는 사람의 클릭에서만 부른다(`connect_api`). 처음 연결하는 컴퓨터가 기본이 되고, 이미 쓰던 컴퓨터가 있으면 기본은 그대로다."""
    here = await _ready(manager)
    if here.key in _PRESSED:
        raise _said("already_connecting")
    _PRESSED.add(here.key)
    try:
        return await _connect(manager, here)
    finally:
        _PRESSED.discard(here.key)


async def _connect(manager: Any, here: _Here) -> dict[str, Any]:
    me = await _account(manager, here)
    offered = await _ask(here, me, "offer")
    link, public = _checked(here, me, offered)
    await asyncio.to_thread(_approve, here, me, link, public)
    trouble: Optional[ConnectError] = None
    try:
        said = await _ask(here, me, "link")
    except ConnectError as exc:                                                    # 답을 못 들었거나 늦었을 뿐 이미 이어졌을 수 있다 - 물어보고 정한다
        trouble = exc
        try:
            said = await _ask(here, me, "look")
        except ConnectError:
            if exc.code in ("server_unreachable", "not_reachable", "server_busy"):
                raise _said("not_confirmed") from None
            said = {}
    if said.get("link") != link:
        await asyncio.to_thread(engine_grants.revoke_home, here.grants, link)
        raise trouble or _said("not_reachable")
    await asyncio.to_thread(_settled, here, link, public)
    return await _changed(here, said)


async def make_main(manager: Any) -> dict[str, Any]:
    """이 컴퓨터를 주인의 기본으로 - 컴퓨터를 적지 않은 앱의 호출이 모두 여기로 온다. 사람의 클릭에서만 부른다."""
    here = await _ready(manager)
    if not await _paired(here):
        raise _said("not_linked")
    said = await _ask(here, await _account(manager, here), "main")
    await asyncio.to_thread(audit.record, "pc_home.made_main_here", "The owner made this computer the main one for remote apps", detail={"device": here.device})
    return await _changed(here, said)


async def remove_app(manager: Any, app_id: str) -> dict[str, Any]:
    """이 컴퓨터 앞의 사람이 고른 앱 하나를 계정에서 뺀다. 옛 서버에는 묻기만 한다."""
    here = await _ready(manager)
    if not await _paired(here):
        raise _said("not_linked")
    if not tasks.valid_connection_id(app_id):
        raise _said("unknown_app")
    me = await _account(manager, here)
    current = await _ask(here, me, "look")
    grant = await asyncio.to_thread(_grant, here, current.get("link"))
    if not grant:
        raise _said("not_linked")
    if "apps" not in current:                                                    # 옛 서버다. 새 서버가 지금 목록을 읽지 못한 것(None)과 다르다
        raise _said("server_too_old")
    said = await _ask(here, me, "remove_app", app=app_id)
    await asyncio.to_thread(pc_home_callers.mark_removed, grant, {app_id})
    await asyncio.to_thread(audit.record, "pc_home.removed_app_here", "The owner removed a remote app from their account",
                            connection=grant["person"], detail={"device": here.device, "app": app_id})
    # 앱을 뺀 사람이 다른 컴퓨터의 연결이나 기본 변경까지 본 것은 아니다.
    _HELD.pop(here.key, None)
    return await asyncio.to_thread(_view, here, said)


async def _ready(manager: Any) -> _Here:
    here = await asyncio.to_thread(_here, manager.store)
    if here.off:
        raise _said(here.off)
    return here


async def _changed(here: _Here, said: Mapping[str, Any]) -> dict[str, Any]:
    _HELD.pop(here.key, None)
    await asyncio.to_thread(_remember, here, _others(said))                          # 여기서 누른 사람은 이미 안다
    return await asyncio.to_thread(_view, here, said)


def _checked(here: _Here, me: Mapping[str, Any], offered: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """게이트웨이의 제안이 이 컴퓨터, 이 계정, 앱에 박힌 열쇠의 것인가."""
    try:
        link, public = str(offered["offer"]), json.loads(cp.b64url_decode(offered["public"]))
        good = (ed.digest(ed.encode(public)) == link and public["kind"] == pc_home.KIND and public["device"] == here.device
                and tasks.valid_connection_id(public["person"]) and tasks.valid_connection_id(public["tenant"])
                and time.time() < public["expires"] <= time.time() + pc_home.MAX_OFFER_AGE + cp.CLOCK_SKEW_S
                and hmac.compare_digest(public["accountClaim"], me["engine_account"]) and public["public"] in cp.DEFAULT_TRUSTED_MCP_KEYS[ed.GATEWAY])
    except (cp.ProtocolError, ValueError, KeyError, TypeError):
        good = False
    if not good:
        raise _said("invalid_offer")
    return link, public


def _approve(here: _Here, me: Mapping[str, Any], link: str, public: Mapping[str, Any]) -> None:
    here.grants.mkdir(mode=0o700, exist_ok=True)
    try:
        with _locked(here):
            engine_grants.save_home(here.grants, link, owner=here.owner, device=here.device, person=public["person"], tenant=public["tenant"], public=public["public"],
                                    issuer=ed.GATEWAY, claim=me["engine_account"], proof=me["engine_account_proof"], via="settings")
    except ValueError:                                                             # 원격 앱이 쓰는 이 컴퓨터의 연결을 주인이 거뒀다(`engine_grants._validate_home_connection`)
        raise _said("access_revoked") from None


def _settled(here: _Here, link: str, public: Mapping[str, Any]) -> None:
    with _locked(here):
        engine_grants.revoke_replaced(here.grants, owner=here.owner, person=public["person"], issuer=ed.GATEWAY, keep=link)
    _quiet(here, "connect")
    audit.record("pc_home.connected_here", "The owner connected this computer to their remote apps", detail={"person": public["person"], "tenant": public["tenant"]})


def _locked(here: _Here) -> Any:
    return filelock.exclusive(here.grants / "lock", timeout=5)


# ── 알림 ──────────────────────────────────────────────────────────────────────
def _notes(here: _Here) -> dict[str, Any]:
    try:
        doc = json.loads(atomic_io.read_text(here.store.connect_dir / "pc-home-notice.json"))
    except (OSError, ValueError):
        return {}
    return {key: row for key, row in doc.items() if isinstance(row, dict)} if isinstance(doc, dict) else {}


def _closed(here: _Here) -> set[str]:
    """이 컴퓨터의 이 계정에서 닫은 알림."""
    return {kind for kind in _notes(here).get(engine_grants.owner_id(here.owner), {}) if kind in NOTICES}


def _notice(here: _Here, heard: _Heard) -> dict[str, Any]:
    """연결되지 않은 컴퓨터의 알림."""
    view = heard.view
    if view["status"] != "not_linked":
        return {"notice": None}
    closed = _closed(here)
    if view["asked_by"] and "asked" not in closed:
        return {"notice": "asked"}
    working = any(not row.get("left") for row in view["computers"])
    return {"notice": "connect" if working and "connect" not in closed else None}     # 연결된 컴퓨터가 하나도 없으면 권하지 않는다 - 한 대만 쓰는 사람이다


def _others(said: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["id"]: {"name": links.clean_name(row.get("name")), "main": row.get("main") is True} for row in said.get("computers") or ()
            if isinstance(row, dict) and links.is_device(row.get("id")) and row.get("this") is not True and row.get("left") is not True}


def _news(here: _Here, heard: _Heard) -> dict[str, Any]:
    """연결된 컴퓨터의 알림 - 이 컴퓨터가 앞서 본 것과 견준다. 처음 보는 때와 줄어든 때는 적어 두기만 한다."""
    known = _notes(here).get(engine_grants.owner_id(here.owner), {}).get("others")
    if isinstance(known, dict):
        for kind, new in (("moved", [row for one, row in heard.others.items() if row["main"] and known.get(one) is not True]),
                          ("joined", [row for one, row in heard.others.items() if one not in known])):
            if new:
                return {"notice": kind, "computer": new[0]["name"]}
    _remember(here, heard.others)
    return {"notice": None}


def _remember(here: _Here, others: Mapping[str, Mapping[str, Any]]) -> None:
    """사람이 아는 다른 컴퓨터들 - id → 그때 기본이었는가."""
    known = {one: row["main"] for one, row in others.items()}
    if _notes(here).get(engine_grants.owner_id(here.owner), {}).get("others") != known:
        _note(here, others=known)


def _note(here: _Here, **more: Any) -> None:
    notes, owner = _notes(here), engine_grants.owner_id(here.owner)
    notes[owner] = {**notes.pop(owner, {}), **more}
    atomic_io.write_json(here.store.connect_dir / "pc-home-notice.json", dict(list(notes.items())[-8:]), mode=0o600)


def _quiet(here: _Here, kind: str) -> None:
    _note(here, **{kind: int(time.time())})


async def quiet(manager: Any, kind: Any) -> dict[str, Any]:
    """알림을 닫았다 - 이 컴퓨터의 이 계정에는 다시 뜨지 않는다. Settings › Computers 의 줄은 그대로다."""
    if kind not in NOTICES + NEWS:
        raise ConnectError(400, "invalid_request", "kind must be asked, connect, joined or moved")
    here = await asyncio.to_thread(_here, manager.store)
    if here.owner and kind in NOTICES:
        await asyncio.to_thread(_quiet, here, kind)
    elif here.key in _HELD:                                                        # 사람이 본 것까지만 안다고 적는다 - 그 뒤에 바뀐 것은 다시 말한다
        await asyncio.to_thread(_remember, here, _HELD[here.key].others)
    return {"notice": None}


async def left(store: Any) -> None:
    """주인이 이 컴퓨터를 끊었다 - 스스로 끊은 사람에게 연결하라고 다시 권하지 않는다."""
    here = await asyncio.to_thread(_here, store)
    _HELD.pop(here.key, None)
    if here.owner:
        await asyncio.to_thread(_quiet, here, "connect")
