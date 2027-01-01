"""앱의 첫 호출 하나가 읽는 맥락(D870) - `workspace_overview` 와 `GET /api/connections/{id}/overview`.

누구의 작업 공간이고 이 앱은 누구로 들어와 있는지, 컴퓨터마다 이름 · 버전 · 켜짐 · 기본인지, 무엇이 열려 있는지, 새로 만들 때 무엇을 쓰면 되는지를 한 번에 준다.

- 이메일 전체와 연결되지 않은 컴퓨터의 이름은 이 답에만 있다. 그래서 따로 동의를 받는 범위(`nabla:computers:read`)의 도구이고, 로그에도 감사에도 적지 않는다.
- 컴퓨터마다 나란히 짧게 묻는다. 답하지 않는 한 대는 제 줄에 그렇다고 적힐 뿐 나머지를 막지 않는다.
- 열린 스레드와 대화는 이 앱이 그것을 읽을 허락을 받았을 때만 센다.
- `overview` 를 모르는 옛 앱(0.7.0 까지)에는 이미 있는 읽기로 묻고, 거절당한 일을 "아직 못 하는 도구" 로 적는다. 버전은 지어내지 않는다.
"""
from __future__ import annotations

import asyncio
from typing import Any, Mapping, Optional

from backend import (
    agent_directory,
    assistant_setup,
    channel_calls,
    connection_capabilities,
    connection_contact,
    network_mail,
    open_work,
    optional_modules,
    pc_home,
    pc_home_computers as places,
    pc_home_self,
    reports,
    tasks,
)

SECONDS = 6.0
DETAILED = 4                          # 열린 일까지 묻는 컴퓨터. 그 뒤로는 켜져 있는지만 묻는다 - 이 답 하나가 `pc_home.RPC_PER_PERSON` 을 다 쓰지 않는다
THREAD_TOOLS = tuple(sorted(op for op in pc_home.OPS if op.startswith("thread_")))
PROJECT_TOOLS = tuple(sorted(op for op in pc_home.OPS if op.startswith("project_")))
NEW_AGENT_TOOLS = ("team_create",)

WORKSPACE_NOTE = "account.workspace names the account. Look for organizations separately under each computer"
OLDER_ORGANIZATIONS = "Nabla on this computer does not report organizations yet"
THREADS_CLOSED = "This app may not read them yet. Call thread_list and your person is asked to allow it"
SEVERAL_NOTE = 'Your calls go to {main} unless you pass computer. Pass computer "{other}" to use that one'
ONE_NOTE = "Your calls go to {main}"
BUSY_NOTE = "Your workspace asked its computers too often in the last minute, so some of this is missing. Call this again in a minute"
INTRODUCE = "If your person gave you a name of your own, call introduce_yourself with it once in this conversation. Your person then sees your name and picture in Nabla"
APPS_NOTE = "This app is connected to Nabla {count} times. Your person can keep one connector for this address and remove the others in the app"


async def read(conn: dict[str, Any], *, auth: Optional[Mapping[str, Any]] = None, check: bool = False, setup: bool = False) -> dict[str, Any]:
    """`check` 는 비서의 정기 확인이고 `setup` 은 사람이 그것을 세워 달라고 한 부름이다."""
    me, base, _users = await asyncio.to_thread(agent_directory._resolve_caller_and_person, conn)
    route = await _route(me)
    wants = {"threads": _may(me, auth, "nabla:threads:read", "thread_list", "threads"),
             "projects": _may(me, auth, "nabla:threads:read", "project_status", "threads"),
             "chats": _may(me, auth, "nabla:read", "chat_list", "chat_operate")}
    gw_prev = await asyncio.to_thread(connection_contact.last_check, me["id"])
    if check:
        await asyncio.to_thread(connection_contact.record_check, me["id"])
        gw_curr = await asyncio.to_thread(connection_contact.last_check, me["id"])
    else:
        gw_curr = gw_prev
    out: dict[str, Any] = {"account": await asyncio.to_thread(_account, base), "workspace_note": WORKSPACE_NOTE, "you": await asyncio.to_thread(_you, me, base)}
    if _may(me, auth, "nabla:write", "introduce_yourself", "report"):
        out["you"]["introduce"] = INTRODUCE
    notes = []
    rows: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    unreadable: list[str] = []
    if route is None:
        notes.append(pc_home.NOT_PAIRED)
    else:
        mine_first = [route.home, *route.rest()]                       # 자세히 묻는 몇 대에는 이 앱이 쓰는 컴퓨터가 먼저 든다
        found = await asyncio.gather(*(_computer(route, row, wants, auth, detailed=n < DETAILED, check=check) for n, row in enumerate(mine_first)))
        rows = sorted((one["shown"] for one in found), key=lambda shown: [row["device"] for row in route.linked].index(shown["id"]))
        out["you"]["computer"] = route.label
        if route.several:
            on = {shown["id"] for shown in rows if shown["online"]}
            other = next((row for row in route.rest() if row["device"] in on), None)
            notes.append(SEVERAL_NOTE.format(main=route.quoted, other=places.links.label(other, route.linked)) if other else ONE_NOTE.format(main=route.quoted))
        out["defaults"] = next((one["defaults"] for one in found if one.get("defaults")), None)
        if any(one.get("busy") for one in found):
            notes.append(BUSY_NOTE)
        for one in found:
            unreadable.extend(one.get("unreadable") or ())
    others = await asyncio.to_thread(_others, base, [one["others"] for one in found if one.get("others") is not None])
    if any(row["online"] is not False for row in others) and route is not None:
        notes.append(places.LINK_HOW)
    out["computers"] = rows + others
    twice = await asyncio.to_thread(_connectors, me)
    if twice > 1:
        notes.append(APPS_NOTE.format(count=twice))
    if not out.get("defaults"):
        out.pop("defaults", None)

    pc_prev_stamps = [one["check"]["previous"] for one in found if isinstance(one.get("check"), Mapping) and one["check"].get("previous")]
    pc_curr_stamps = [one["check"]["current"] for one in found if isinstance(one.get("check"), Mapping) and one["check"].get("current")]
    prev_check_at = connection_contact.latest_stamp(gw_prev, *pc_prev_stamps)
    curr_check_at = connection_contact.latest_stamp(gw_curr, *pc_curr_stamps)

    host_counts = await asyncio.to_thread(_host_waiting_counts, me, auth)
    unreadable.extend(host_counts["unreadable"])
    pc_items = [
        {"computer": one["label"], "called": one.get("called"), "waiting": one.get("waiting")}
        for one in found if one.get("label")
    ]
    waiting, waiting_note = assistant_setup.build_waiting(
        pc_items=pc_items,
        local_channel_calls=host_counts["local_calls"],
        unread_inbox=host_counts["unread_inbox"],
        unread_updates=host_counts["unread_updates"],
        previous_check_at=prev_check_at,
        show_computer=bool(route is not None and route.several),
        unreadable=unreadable,
    )
    out["waiting"] = waiting
    if waiting_note:
        out["waiting_note"] = waiting_note

    guide = assistant_setup.build_setup(
        last_check_at=curr_check_at,
        asked=setup,
        can_report=_may(me, auth, "nabla:write", "submit_report", "report"),
        can_memory_read=_may(me, auth, "nabla:read", "memory_search", "memory_read"),
        can_memory_write=_may(me, auth, "nabla:write", "memory_write", "memory_write"),
        can_agent_create=_may(me, auth, "nabla:agents:write", "agent_create", "agents"),
        can_team_create=_may(me, auth, "nabla:agents:write", "team_create", "agents"),
        can_thread_start=_may(me, auth, "nabla:threads:write", "thread_start", "threads"),
    )
    if guide is not None and not setup and not await asyncio.to_thread(connection_contact.offer_setup, me["id"]):
        out["you"]["regular_check"] = assistant_setup.NO_CHECK_HINT
        guide = None
    return {**({"setup": guide} if guide is not None else {}), **out, **({"note": ". ".join(note.rstrip(".") for note in notes)} if notes else {})}


def _host_waiting_counts(me: dict[str, Any], auth: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """게이트웨이/이 PC 의 값싼 읽기(안 읽은 메일 · 보고 답 · 로컬 채널 호출). 실패하면 없다고 하지 않고 못 읽었다고 적는다."""
    unread_inbox = 0
    unread_updates = 0
    local_calls = 0
    unreadable: list[str] = []
    if _may(me, auth, "nabla:messages:read", "check_inbox", "messages") and network_mail.member(me):
        try:
            unread_inbox = int(network_mail.counts(me).get("unread") or 0)
        except Exception:  # noqa: BLE001
            unreadable.append("inbox")
        if not me.get("tenant"):
            try:
                local_calls = int(channel_calls.waiting(me) or 0)
            except Exception:  # noqa: BLE001
                unreadable.append("channels")
    if _may(me, auth, "nabla:read", "get_updates", "report"):
        try:
            agent_doc = reports.agent_for_connection(me["id"])
            if isinstance(agent_doc, dict):
                unread_updates = int(reports.unread_update_count(agent_doc) or 0)
        except Exception:  # noqa: BLE001
            unreadable.append("report updates")
    return {"unread_inbox": unread_inbox, "unread_updates": unread_updates, "local_calls": local_calls, "unreadable": unreadable}


async def _route(me: dict[str, Any]) -> Optional[places.Route]:
    """이 앱의 컴퓨터. 연결된 것이 답하지 못해도 그 컴퓨터의 줄은 선다 - 아무 컴퓨터도 없을 때만 None 이다."""
    try:
        return await places.route(me)
    except (pc_home.HomeRecordsUnavailable, tasks.TooManyRequests):
        raise
    except tasks.TaskError:
        return None


def _may(me: Mapping[str, Any], auth: Optional[Mapping[str, Any]], scope: str, tool: str, capability: str) -> bool:
    """이 앱이 그 읽기를 할 수 있나 - 로그인한 앱은 그 범위와 도구, 열쇠의 연결은 그 능력이다."""
    if isinstance(auth, Mapping) and auth.get("kind") == "oauth":
        return agent_directory.oauth_allows(dict(auth), scope, tool)
    return connection_capabilities.capability_on(me.get("can"), me.get("kind"), capability)


# ── 누구인가 ──────────────────────────────────────────────────────────────────
def _account(base: dict[str, Any]) -> dict[str, Any]:
    email = None
    if optional_modules.present("backend.mcp_oauth"):
        from backend import mcp_oauth

        found = mcp_oauth.person_account(base["id"])
        email = found[1] if isinstance(found, tuple) else None
    return {**({"email": email} if email else {}), "workspace": base["tenant"], "person": base["id"]}


def _you(me: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    from backend import pa_confirmation

    row = agent_directory._seat_row(me, me, base)
    name, service = pc_home.app_identity(me, row["name"], row["service"])
    return {"name": name, "service": service, "permission_tier": pa_confirmation.normalize_permission_tier(me)}


def _connectors(me: dict[str, Any]) -> int:
    """이 앱이 이 자리에 살아 있는 등록을 몇 개 갖고 있나 - 앱 안에 같은 주소의 커넥터가 여럿이면 1 보다 크다."""
    if not optional_modules.present("backend.mcp_oauth"):
        return 0
    from backend import mcp_oauth

    return mcp_oauth.live_registrations(me["id"])


# ── 컴퓨터 ────────────────────────────────────────────────────────────────────
async def _computer(
    route: places.Route,
    row: dict[str, Any],
    wants: dict[str, bool],
    auth: Optional[Mapping[str, Any]],
    *,
    detailed: bool,
    check: bool = False,
) -> dict[str, Any]:
    """컴퓨터 한 줄 → `{shown, defaults?, others?, busy?, label?, called?, waiting?, check?, unreadable?}`. 제 버전을 말하는 앱은 `overview` 를 안다 - 버전을 모르면 먼저 핑으로 듣는다."""
    mine = row is route.home
    label = places.links.label(row, route.linked)
    ov_args = {**wants, "defaults": mine, "others": True, "waiting": True, "check": bool(check)}
    answer: Any = None
    if detailed and row.get("version"):
        answer = await route.ask(row, "overview", ov_args, seconds=SECONDS)
    if answer is None or isinstance(answer, pc_home.LinkRefused):
        alive = await route.ask(row, "ping", {}, seconds=places.PING_SECONDS)
        if isinstance(alive, tasks.TaskError):
            return _silent(row, alive, label=label)
        if not detailed:
            return {"shown": {**places.shown(row), "online": True, "linked": True}, "label": label, "unreadable": [f"{label} (details skipped)"]}
        if row.get("version") and answer is None:
            answer = await route.ask(row, "overview", ov_args, seconds=SECONDS)
    if isinstance(answer, dict):
        data = answer["data"] if isinstance(answer.get("data"), dict) else {}
        shown = {"chats": data["chats"]} if wants["chats"] and data.get("chats") else {}
        if wants["threads"]:
            shown.update({key: data[key] for key in ("threads", "called", "assistant_work") if key in data})      # `called` 는 주인이 채널에서 이 앱을 불렀다는 말이다(D911)
        # 0.7.8은 projects를 무시하고 threads만으로 담당 목록도 보낸다.
        if wants["projects"]:
            shown.update({key: data[key] for key in ("projects", *pc_home_self.PROJECT_CONTEXT) if key in data})
        unreadable: list[str] = []
        for part in ("threads", "projects", "chats"):
            if wants[part] and isinstance(shown.get(part), dict) and "unavailable" in shown[part]:
                unreadable.append(f"{label} {part}")
        ops = set(data.get("ops") or ())
        missing = [op for op in (*THREAD_TOOLS, *PROJECT_TOOLS, *NEW_AGENT_TOOLS) if op not in ops]
        return {
            "shown": _row(row, shown, wants, missing, auth),
            "defaults": data.get("defaults"),
            "others": data.get("others"),
            "label": label,
            "called": shown.get("called"),
            "waiting": data.get("_waiting") if isinstance(data.get("_waiting"), dict) else None,
            "check": data.get("_check") if isinstance(data.get("_check"), dict) else None,
            "unreadable": unreadable,
        }
    if isinstance(answer, tasks.TaskError) and not isinstance(answer, pc_home.LinkRefused):
        return _silent(row, answer, label=label)
    return await _older(route, row, wants, auth, mine=mine, label=label)


def _silent(row: dict[str, Any], why: tasks.TaskError, *, label: Optional[str] = None) -> dict[str, Any]:
    """답하지 못한 컴퓨터. `busy` 는 이 사람의 호출이 한도에 닿아 묻지도 못했다는 뜻이다 - 컴퓨터의 탓이 아니다."""
    name = label or row.get("name") or row["device"]
    return {
        "shown": {**places.shown(row), **places.reach(why)},
        "busy": isinstance(why, tasks.TooManyRequests),
        "label": name,
        "unreadable": [name],
    }


async def _older(
    route: places.Route,
    row: dict[str, Any],
    wants: dict[str, bool],
    auth: Optional[Mapping[str, Any]],
    *,
    mine: bool,
    label: Optional[str] = None,
) -> dict[str, Any]:
    """`overview` 를 모르는 앱 - 이미 있는 읽기를 나란히 묻는다. 거절(`LinkRefused`)은 그 앱에 그 일이 아직 없다는 뜻이다(방금 핑에 답했다)."""
    reads = {}
    if wants["threads"]:
        reads["threads"] = ("thread_list", {"status": None, "limit": "50"})
    if wants["projects"]:
        reads["projects"] = ("project_status", {})
    if wants["chats"]:
        reads["chats"] = ("chat_list", {"status": None, "limit": "50"})
        if mine:
            reads["agents"] = ("chat_agents", {})
    got = dict(zip(reads, await asyncio.gather(*(route.ask(row, op, args, seconds=SECONDS) for op, args in reads.values()))))
    data = {key: value.get("data") if isinstance(value, dict) else None for key, value in got.items()}
    shown: dict[str, Any] = {}
    unreadable: list[str] = []
    name = label or row.get("name") or row["device"]
    if isinstance(data.get("threads"), dict):
        shown["threads"] = open_work.counts(data["threads"])
    elif wants["threads"] and isinstance(got.get("threads"), tasks.TaskError):
        unreadable.append(f"{name} threads")
    if isinstance(data.get("projects"), dict):
        shown.update(pc_home_self.project_summary(data["projects"]))
    elif isinstance(got.get("projects"), tasks.TaskError) and not isinstance(got["projects"], pc_home.LinkRefused):
        shown["projects"] = {"unavailable": "Nabla could not read projects on this computer"}
        unreadable.append(f"{name} projects")
    elif wants["projects"] and isinstance(got.get("projects"), pc_home.LinkRefused):
        unreadable.append(f"{name} projects")
    if isinstance(data.get("chats"), dict):
        shown["chats"] = pc_home_self.own_chats(data["chats"])
    elif wants["chats"] and isinstance(got.get("chats"), tasks.TaskError):
        unreadable.append(f"{name} chats")
    missing = [*(THREAD_TOOLS if isinstance(got.get("threads"), pc_home.LinkRefused) else ()), *(PROJECT_TOOLS if isinstance(got.get("projects"), pc_home.LinkRefused) else ())]
    agents = data.get("agents")
    waiting_raw = assistant_setup.collect_pc_waiting(
        threads_data=data.get("threads") if isinstance(data.get("threads"), dict) else None,
        chats_data=data.get("chats") if isinstance(data.get("chats"), dict) else None,
        projects_data=data.get("projects") if isinstance(data.get("projects"), dict) else None,
        caller_key=None,
    )
    return {
        "shown": _row(row, shown, wants, missing, auth),
        "defaults": {"thread": pc_home_self.first_agent(agents)} if isinstance(agents, dict) else None,
        "busy": any(isinstance(value, tasks.TooManyRequests) for value in got.values()),
        "label": name,
        "waiting": waiting_raw,
        "unreadable": unreadable,
    }


def _row(row: dict[str, Any], shown: dict[str, Any], wants: dict[str, bool], missing: list[str], auth: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    mine = set((auth or {}).get("tools") or ()) if (auth or {}).get("kind") == "oauth" else None
    if wants["projects"] and "organizations" not in shown and not isinstance(shown.get("projects"), dict):
        shown["organizations_note"] = OLDER_ORGANIZATIONS
    missing = [tool for tool in missing if mine is None or tool in mine]
    return {**places.shown(row), "online": True, "linked": True, **shown, **({} if wants["threads"] else {"threads": {"unavailable": THREADS_CLOSED}}),
            **({"cannot_yet": missing, "how_to_update": places.UPDATE_HOW} if missing else {})}


def _others(base: dict[str, Any], told: list[Any]) -> list[dict[str, Any]]:
    """연결되지 않은 컴퓨터의 줄들. 방금 연결된 컴퓨터가 알려 준 것이 있으면 그것을 적어 두고, 없으면 마지막으로 들은 것이다(켜져 있는지는 모른다)."""
    if told:
        rows = pc_home.note_others(base["id"], base["tenant"], [row for rows in told if isinstance(rows, list) for row in rows])
        return [{**_plain(row), "online": row["online"], "linked": False} for row in rows]
    return [{**_plain(row), "online": None, "linked": False} for row in pc_home.others(base["id"], base["tenant"])]


def _plain(row: Mapping[str, Any]) -> dict[str, Any]:
    return {**{key: row[key] for key in ("name", "os") if row.get(key)}, "id": row["device"]}
