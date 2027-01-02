"""한 사람의 에이전트 목록 · 등록 · 일 맡기기 · PC Home 잇기(D754) — 원격 MCP 의 `agents_list` · `agent_create` · `agent_invoke` · `pc_pair` 코어.

**누구의 에이전트인가.** 사람의 연결(원격 게이트웨이의 `--oauth-user` 가 가리키는 personal 연결)과 그 아래의 자리(D753 - `seat_of` · `seat_app`,
`backend/agent_seats.py`), 그리고 주인이 Nabla Connect 로 짝지은 자기 컴퓨터(`backend/pc_home.py`, 클라우드 단독 설치면 그 호스트)의 실행 에이전트가
그 사람의 에이전트들이다. 부르는 연결은 그 사람의 연결이거나 그 사람의 살아 있는 자리여야 하고, 다른 구역 · 다른 사람의 연결은 보이지도 닿지도 않는다.

**등록(`agent_create`).**
- 바깥 어시스턴트 자리(`kind: "seat"`): 그 사람 아래에 이름 하나의 자리를 세운다(`ensure_seat(session=False)`). 열쇠도 토큰도 없고 사람만 켜는
  능력(`tasks.SESSION_ONLY_CAPABILITIES`)과 메시지 짝을 싣지 않는다 — 그 이름의 앱이 Google 로그인으로 동의해야 앉고 주인이 능력을 켠다.
- 실행 에이전트(`kind: "execution"` 또는 `location: "pc"` · `base_agent` · `persona` 지정): 짝지어진 주인의 PC(없고 `location: "host"` 면 이 설치)에
  Agent Hub 의 에이전트를 만든다. 새 Access 선택이 있으면 확인 정책을 거쳐 켜고, 옛 연결의 기본은 꺼짐이다(D929).
- 이름만 적으면 연결된 컴퓨터가 있을 때는 그 컴퓨터의 실행 에이전트이고, 없을 때는 자리다(D870) - 사람이 말하는 "에이전트 하나" 는 일하는 것이지 다른 앱이 앉을 자리가 아니다.

**맡기기(`agent_invoke`).**
- 자리(`kind: "seat"`): 그 에이전트의 메일함에 일 하나를 넣는다(`network_mail.send`). 받는 쪽이 `check_inbox` 로 가져간다.
- 실행 에이전트(`kind: "execution"`): 주인의 Nabla(짝지어진 PC 또는 이 설치)에 대화(`chat_operate.start`)를 연다. 비서가 먼저 제 대화에서 사람에게 묻고(D763),
  답을 받으면 곧바로 돈다. 비용 문(`COST_DOOR`)은 그대로 지난다.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Optional

from backend import agent_seats, agent_specs, assistant_setup, atomic_io, audit, chat_engine, chat_operate, connection_capabilities, connection_reach, filelock, network_mail, optional_modules, pa_questions, pc_home, pc_home_computers, pc_home_links, reports, roster, safepath, storage, tasks

CAPABILITY = "agents"
MAX_HOST_AGENTS_PER_PERSON = 16
LOCATIONS = ("host", "pc")
KINDS = ("seat", "execution")
TASK_PREFIX = "Task: "
TARGET_CHARS = 128
_CREATE_FIELDS = frozenset({
    "name", "service", "location", "kind", "base_agent", "persona", "description", "model_id", "submodel", "computer",
    "turn_on", "can_edit", "confirmation_id", "human_confirmed",
})
_EXECUTION_HINTS = frozenset({"base_agent", "persona", "description", "model_id", "submodel"})
_INVOKE_FIELDS = frozenset({"agent", "task", "request_id"})
_PAIR_FIELDS = frozenset({"computer", "device_id", "sync_memory"})
_NOT_COPIED_ALLOW = ("message_peers", "memory_contexts")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}\Z")

NOT_ENABLED = "Agent tools are turned off for this connection. Ask the owner to turn on Agents for this connection in Nabla (Settings › Agent access)"
NOT_A_PERSON = "This connection does not belong to a person with a workspace on this host"
MESSAGES_OFF = "Giving a connected app work uses messages, which are turned off. Ask the owner to turn on Messages for this connection in Nabla (Settings › Agent access)"
CHATS_OFF = "Running an execution agent opens a chat, which is turned off. Ask the owner to turn on Chats for this connection in Nabla (Settings › Agent access)"
OWNERS_APP = ("That app already uses your owner's own connection in Nabla, so it cannot be registered as another agent. "
              "It gets an agent of its own when it signs in again")
UNREADABLE = "Nabla could not read its sign-in records. Try again in a moment"
UNKNOWN_AGENT = "No agent with that ID or name in your workspace. Call agents_list to see them"
YOURSELF = "That agent is you. Pick another agent from agents_list"
TURNED_OFF = "This agent is turned off. Ask your owner to turn it on in Agent Hub first"
LIST_NOTE = ("Connected apps (kind seat) pick up work from check_inbox; execution agents (kind execution) run on your owner's Nabla "
             "after your person says yes")
CREATED_NOTE = ("Registered. The app with exactly this name lands on this agent when your owner connects it to this same address and signs in; "
                "your owner sees its abilities on the sign-in screen. Messages and handoffs for it stay off until your owner turns them on")
EXISTING_NOTE = "An agent with this name is already registered in your workspace. Nothing changed"
INVOKE_NOTE = "The agent picks this up with check_inbox on its next turn. Follow it with message_status; never claim the agent did the work"
REFUSED_INVOKE_NOTE = "The message could not be delivered to that agent's inbox. Check delivery.code and delivery.note before retrying"
CHAT_INVOKE_NOTE = ("The chat is open in your owner's Nabla. Follow it with chat_get; status pending_approval means that your owner must approve "
                    "it in Nabla first. Never claim the agent ran before completion")
MEMORY_SYNC_DENIED = "Syncing personal memory requires both memory_read and memory_write permissions on this connection and token"


class Unavailable(tasks.TaskError):
    status = 503


def _owner_only() -> tuple[str, ...]:
    """에이전트의 등록이 싣지 않는 능력 - 사람만 켜는 것(세션 전용)과 이 능력 자신."""
    return tuple(tasks.SESSION_ONLY_CAPABILITIES) + tuple(tasks.SESSION_ONLY_BY_KIND.get("personal", ())) + (CAPABILITY,)


def _caller(conn: Any) -> dict[str, Any]:
    """부른 연결 - 살아 있는 연결이고 `agents` 를 켰으며(personal 만 켠다) 구역이 있다. 아니면 403."""
    if (not isinstance(conn, dict) or conn.get("revoked_at")
            or not connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), CAPABILITY)):
        raise tasks.Forbidden(NOT_ENABLED)
    if conn.get("kind") != "personal" or not conn.get("tenant"):
        raise tasks.Forbidden(NOT_A_PERSON)
    return conn


def _oauth_state(person: str) -> tuple[frozenset[str], frozenset[str]]:
    """(그 사람의 연결 자체를 쥔 앱 이름들, 설정의 OAuth 줄) - 원격 OAuth 가 없는 설치(공개판 · 상태 파일 없음)면 빈 집합 둘. 읽지 못하면 503(닫힌 채)."""
    if not optional_modules.present("backend.mcp_oauth"):
        return frozenset(), frozenset()
    from backend import mcp_oauth

    found = mcp_oauth.apps_on_person(person)
    if found is None:
        raise Unavailable(UNREADABLE)
    return found


def _person(me: dict[str, Any]) -> tuple[dict[str, Any], frozenset[str], frozenset[str]]:
    """부른 연결의 사람 - (사람의 연결, 그 연결을 쥔 앱 이름들, 설정의 OAuth 줄)."""
    seat_of = me.get("seat_of")
    person = seat_of if isinstance(seat_of, str) and seat_of else me["id"]
    holders, users = _oauth_state(person)
    try:
        base = agent_seats.person_base(person)
    except tasks.Invalid:
        raise tasks.Forbidden(NOT_A_PERSON) from None
    except OSError:
        raise Unavailable(UNREADABLE) from None
    if person != me["id"] and not agent_seats.belongs(me, base, reserved=users):
        raise tasks.Forbidden(NOT_A_PERSON)
    if base.get("tenant") != me.get("tenant"):
        raise tasks.Forbidden(NOT_A_PERSON)
    return base, holders, users


def _family(base: dict[str, Any], users: frozenset[str]) -> list[dict[str, Any]]:
    """그 사람의 자리 에이전트 - 사람의 연결과 그 아래의 쓸 수 있는 자리(먼저 만든 것부터)."""
    every, unreadable = tasks.list_connections_checked()
    other_users = frozenset(users) - {base["id"]}
    if "*" in unreadable or any(
        agent_seats.connection_may_belong_to(cid, base["id"], base.get("tenant"), other_users=other_users)
        for cid in unreadable
    ):
        raise Unavailable(UNREADABLE)
    seats = [c for c in agent_seats.seats_of(base["id"], every=every) if agent_seats.belongs(c, base, reserved=users)]
    return [base] + sorted(seats, key=lambda c: (str(c.get("created_at") or ""), c["id"]))


def _seat_row(c: dict[str, Any], me: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """자리 에이전트 줄 하나 - 경로 · 주소 · 열쇠 · 능력은 싣지 않는다."""
    agent_doc, agent_unreadable = reports.agent_for_connection_checked(c["id"])
    if agent_unreadable:
        raise Unavailable(UNREADABLE)
    agent = agent_doc or {}
    can_msg = (c["id"] != me["id"] and network_mail.member(me) and network_mail.member(c)
               and network_mail.allowed_peer(me, c))
    return {
        "name": agent.get("name") or c.get("seat_app") or c["id"],
        "agent_id": agent.get("id"),
        "connection": c["id"],
        "kind": "seat",
        "service": agent.get("service") or "other",
        "main": c["id"] == base["id"],
        "you": c["id"] == me["id"],
        "location": "host",
        "enabled": True,
        "can_message": can_msg,
        "can_invoke": can_msg,
    }


def _is_studio_custom(doc: dict[str, Any]) -> bool:
    if doc.get("schema") == roster.SPEC_VERSION:
        return True
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    return prov.get("made_as") == roster.CUSTOM or prov.get("source") in roster.CUSTOM_ORIGINS


def _same_display_name(a: Any, b: str) -> bool:
    if not isinstance(a, str):
        return False
    na = " ".join(a.split())
    nb = " ".join(b.split())
    return bool(na) and na.casefold() == nb.casefold()


def _host_agents_path() -> Path:
    return storage.root() / "config" / "pc-home" / "host-agents.json"


def _load_host_agent_owners() -> dict[str, dict[str, str]]:
    path = _host_agents_path()
    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        raise Unavailable("Nabla could not read its host agent records. Try again in a moment") from None
    try:
        raw = json.loads(raw_text)
    except ValueError:
        raise Unavailable("Nabla could not read its host agent records. Try again in a moment") from None
    if not isinstance(raw, dict):
        raise Unavailable("Nabla could not read its host agent records. Try again in a moment")
    return {
        k: v for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, dict)
        and isinstance(v.get("person"), str) and isinstance(v.get("tenant"), str)
    }


def _host_agent_visible(doc: dict[str, Any], allowed: set[str], base: dict[str, Any], owners: dict[str, dict[str, str]]) -> bool:
    aid = doc.get("id")
    if not isinstance(aid, str):
        return False
    if aid in allowed:
        return True
    if not _is_studio_custom(doc):
        return False
    rec = owners.get(aid)
    return isinstance(rec, dict) and rec.get("person") == base.get("id") and rec.get("tenant") == base.get("tenant")


def _confirmed_deleted_roster_ids(candidate_ids: list[str], live_roster_ids: set[str]) -> list[str]:
    """일시적인 파일 잠금(`PermissionError`)과 실제 파일 삭제(`FileNotFoundError`)를 구별해 진짜 지워진 로스터 ID 만 고른다."""
    if not candidate_ids:
        return []
    rdir = roster.roster_dir()
    if not rdir.exists():
        return []
    try:
        names = os.listdir(rdir)
    except OSError:
        return []
    on_disk_stems = {
        os.path.normcase(name[:-5])
        for name in names
        if os.path.normcase(name).endswith(".json")
    }
    deleted: list[str] = []
    for aid in candidate_ids:
        if aid in live_roster_ids or os.path.normcase(aid) in on_disk_stems:
            continue
        rpath = safepath.child(rdir, aid, ".json")
        if rpath is None:
            continue
        try:
            os.stat(rpath)
        except FileNotFoundError:
            deleted.append(aid)
        except OSError:
            continue
    return deleted


def _local_execution_rows(me: dict[str, Any], base: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """PC Home 이 없는 단독 · 클라우드 설치에서 이 연결에 허락되었거나 이 사람이 만든 로컬 실행 에이전트 줄."""
    person_base = base if isinstance(base, dict) else me
    allowed = set((me.get("allow") or {}).get("agents") or ())
    can_chat = connection_capabilities.capability_on(me.get("can"), me.get("kind"), "chat_operate")
    owners = _load_host_agent_owners()
    try:
        roster_docs = pc_home.list_roster_checked()
    except pc_home.HomeUnavailable as exc:
        raise Unavailable(str(exc)) from None
    live_roster_ids = {str(doc["id"]) for doc in roster_docs if isinstance(doc.get("id"), str)}
    stale_ids = _confirmed_deleted_roster_ids([aid for aid in owners if aid not in live_roster_ids], live_roster_ids)
    if stale_ids:
        try:
            base_dir = pc_home._dir()
            with filelock.exclusive(base_dir / "lock", timeout=2):
                fresh_owners = _load_host_agent_owners()
                fresh_docs = pc_home.list_roster_checked()
                fresh_live = {str(doc["id"]) for doc in fresh_docs if isinstance(doc.get("id"), str)}
                confirmed_stale = _confirmed_deleted_roster_ids(
                    [aid for aid in fresh_owners if aid not in fresh_live], fresh_live,
                )
                if confirmed_stale:
                    for aid in confirmed_stale:
                        fresh_owners.pop(aid, None)
                    atomic_io.write_json(_host_agents_path(), fresh_owners, mode=0o600)
                owners = fresh_owners
                roster_docs = fresh_docs
        except pc_home.HomeUnavailable as exc:
            raise Unavailable(str(exc)) from None
        except (OSError, TimeoutError, Unavailable):
            pass
    rows: list[dict[str, Any]] = []
    for doc in roster_docs:
        aid = doc.get("id")
        if not isinstance(aid, str) or not _host_agent_visible(doc, allowed, person_base, owners):
            continue
        enabled = doc.get("enabled", True) is not False
        engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
        rows.append({
            "name": doc.get("name") or aid,
            "agent_id": aid,
            "connection": None,
            "kind": "execution",
            "service": str(engine.get("model_id") or "other"),
            "main": False,
            "you": False,
            "location": "host",
            "enabled": enabled,
            "can_message": False,
            "can_invoke": bool(enabled and aid in allowed and can_chat),
        })
    return rows


async def members_async(conn: Any, computer: Any = None) -> dict[str, Any]:
    """`agents_list` - 그 사람의 자리 에이전트들과(짝지어진 PC 또는 이 설치의) 실행 에이전트들. 연결된 컴퓨터가 여럿이면 `computer` 의 것이고, 모두를 `computers` 가 말한다(D870)."""
    me, base, users = await asyncio.to_thread(_resolve_caller_and_person, conn)
    rows = await asyncio.to_thread(lambda: [_seat_row(c, me, base) for c in _family(base, users)])
    pc_info: dict[str, Any] = {"status": "unpaired"}
    can_chat = connection_capabilities.capability_on(me.get("can"), me.get("kind"), "chat_operate")
    route: Optional[pc_home_computers.Route] = None
    try:
        route = await pc_home_computers.route(me, computer)
        if route is not None:
            remote = await route.call("agents_list", {})
            rows += [{**item, "location": "pc", "can_invoke": bool(item.get("can_invoke")) and can_chat} for item in remote.get("agents") or [] if isinstance(item, dict)]
            pc_info = {"status": "online", **_computer(route.home)}
        else:
            if await asyncio.to_thread(pc_home.has_home_or_pending, me):
                pc_info = {"status": "pending_approval"}
            rows += await asyncio.to_thread(_local_execution_rows, me, base)
    except (Unavailable, pc_home.RemoteExecutionUnavailable, pc_home.HomeRecordsUnavailable) as exc:
        raise Unavailable(str(exc)) from None
    except tasks.TooManyRequests:
        raise
    except tasks.TaskError:
        if computer is not None:
            raise
        saved = route.home if route is not None else await asyncio.to_thread(pc_home.active_home, base["id"], base["tenant"])
        pc_info = {"status": "offline", **(_computer(saved) if saved else {})}
    out = {"agents": rows, "pc": pc_info, "limit": agent_seats.SEATS_PER_PERSON, "note": LIST_NOTE}
    if route is not None and route.several:
        out["computers"] = await route.computers(answered=pc_info["status"] == "online")
    return route.told(out) if route is not None else out


def _computer(home: dict[str, Any]) -> dict[str, Any]:
    """`pc` 칸의 컴퓨터 - 기기 id 와 마지막으로 본 이름 · 운영체제 · 버전."""
    return {"device_id": str(home["device"]), **{key: home[key] for key in ("name", "os", "version") if home.get(key)}}


def members(conn: Any) -> dict[str, Any]:
    return asyncio.run(members_async(conn))


def _resolve_caller_and_person(conn: Any) -> tuple[dict[str, Any], dict[str, Any], frozenset[str]]:
    me = _caller(conn)
    base, _holders, users = _person(me)
    return me, base, users


def _set_up_agent(seat_id: str, name: str, service: str) -> bool:
    """새 자리의 개인 에이전트 - id 가 자리 id 이고 담당 업무가 없다."""
    existing_agent, agent_unreadable = reports.agent_for_connection_checked(seat_id)
    if agent_unreadable:
        raise Unavailable(UNREADABLE)
    if existing_agent is not None:
        return False
    can_bind, bind_unreadable = reports.bindable_checked(seat_id)
    if bind_unreadable:
        raise Unavailable(UNREADABLE)
    if not can_bind:
        return False
    try:
        reports.put_agent(seat_id, {"name": name, "service": service, "connection": seat_id, "duties": []},
                          now=reports.utc_now(), create_only=True)
        return True
    except reports.Unavailable:
        raise Unavailable(UNREADABLE) from None
    except tasks.TaskError:
        return False


def _refused(exc: chat_engine.EngineError) -> tasks.TaskError:
    """에이전트를 만드는 문의 거절을 이 도구의 거절로."""
    if exc.code == "no_base":
        return tasks.Conflict("No agent can run on this host. " + pc_home.NOT_PAIRED)
    return {409: tasks.Conflict, 503: Unavailable}.get(exc.status, tasks.Invalid)(exc.message)


def _create_local_execution_agent(
    me: dict[str, Any],
    base: dict[str, Any],
    name: str,
    body: dict[str, Any],
    *,
    turn_on: bool = False,
    can_edit: bool = False,
    confirmation_id: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    from backend import pa_confirmation, pc_home_self

    wanted = name.strip()
    wanted_id = agent_specs.id_from_name(wanted)
    allowed = set((me.get("allow") or {}).get("agents") or ())
    can_chat = connection_capabilities.capability_on(me.get("can"), me.get("kind"), "chat_operate")

    def _existing_local(doc: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        aid = str(doc["id"])
        enabled = doc.get("enabled", True) is not False
        engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
        row = {
            "name": doc.get("name") or aid,
            "agent_id": aid,
            "connection": None,
            "kind": "execution",
            "service": str(engine.get("model_id") or "other"),
            "main": False,
            "you": False,
            "location": "host",
            "enabled": enabled,
            "can_message": False,
            "can_invoke": bool(enabled and aid in allowed and can_chat),
        }
        return {"agent": row, "state": "existing", "note": EXISTING_NOTE}, False

    if turn_on:
        if can_edit and (me.get("allow") or {}).get("max_permission") not in ("edits", "full"):
            raise tasks.Forbidden(
                "This assistant is not allowed to edit files (max_permission must allow edits), so it cannot create an agent with can_edit true"
            )
        owners_pre = _load_host_agent_owners()
        try:
            roster_pre = pc_home.list_roster_checked()
        except pc_home.HomeUnavailable as exc:
            raise Unavailable(str(exc)) from None
        for doc in roster_pre:
            if _host_agent_visible(doc, allowed, base, owners_pre) and (doc.get("id") == wanted or _same_display_name(doc.get("name"), wanted)):
                return _existing_local(doc)
        try:
            base_info = chat_engine.describe_base_for(body.get("base_agent"), body.get("model_id"), body.get("submodel"), subscription_only=True)
        except chat_engine.EngineError as exc:
            raise _refused(exc) from None
        assistant_setup.check_creation_quota(me["id"])
        role_line = str(body.get("description") or pc_home_self.AGENT_ROLE)
        question = pa_questions.create_agent(wanted, role_line, base_info["runs_on"], can_edit=can_edit)
        args_for_hash = {
            "name": wanted,
            "description": str(body.get("description") or ""),
            "persona": str(body.get("persona") or ""),
            "base_agent": base_info["base_id"],
            "model_id": base_info["model_id"],
            "submodel": str(body.get("submodel") or ""),
            "turn_on": True,
            "can_edit": can_edit,
        }
        execution = pa_confirmation.format_execution({"agent": base_info["base_id"], "model": base_info["model"]})
        pa_confirmation.enforce_pa_gate(
            me,
            tool="agent_create",
            args_for_hash=args_for_hash,
            execution=execution,
            confirmation_id=confirmation_id,
            agent_id=base_info["base_id"],
            question=question,
        )

    made_by = assistant_setup.creator_info(me["id"], _seat_row(me, me, base)["name"]) if turn_on else None
    try:
        base_dir = pc_home._dir()
        with filelock.exclusive(base_dir / "lock", timeout=5), (assistant_setup.creating() if turn_on else nullcontext()):
            owners = _load_host_agent_owners()
            try:
                roster_docs = pc_home.list_roster_checked()
            except pc_home.HomeUnavailable as exc:
                raise Unavailable(str(exc)) from None
            live_roster_ids = {str(doc["id"]) for doc in roster_docs if isinstance(doc.get("id"), str)}
            stale_owner_ids = _confirmed_deleted_roster_ids(
                [aid for aid in list(owners) if aid not in live_roster_ids], live_roster_ids,
            )
            for aid in stale_owner_ids:
                owners.pop(aid, None)
            if stale_owner_ids:
                atomic_io.write_json(_host_agents_path(), owners, mode=0o600)
            wanted_rpath = safepath.child(roster.roster_dir(), wanted_id, ".json")
            if wanted_id not in live_roster_ids and wanted_rpath is not None:
                try:
                    with wanted_rpath.open("rb"):
                        pass
                except FileNotFoundError:
                    pass
                except OSError:
                    raise Unavailable("Nabla could not read its agent roster. Try again in a moment") from None
            for doc in roster_docs:
                if not _host_agent_visible(doc, allowed, base, owners):
                    continue
                if doc.get("id") == wanted or _same_display_name(doc.get("name"), wanted):
                    return _existing_local(doc)
            if turn_on:
                assistant_setup.check_creation_quota(me["id"])
            else:
                owned_count = sum(
                    1 for rec in owners.values()
                    if rec.get("person") == base.get("id") and rec.get("tenant") == base.get("tenant")
                )
                if owned_count >= MAX_HOST_AGENTS_PER_PERSON:
                    raise tasks.Conflict("This workspace has reached the maximum number of agents on this host")

            def own(aid: str) -> None:
                atomic_io.write_json(_host_agents_path(), {**owners, aid: {"person": str(base["id"]), "tenant": str(base["tenant"])}}, mode=0o600)

            try:
                aid, chosen_model = chat_engine.save_for_review(
                    {**body, "name": name},
                    record=own,
                    enabled=turn_on,
                    can_edit=can_edit,
                    created_by=made_by,
                    subscription_only=turn_on,
                )
            except chat_engine.EngineError as exc:
                raise _refused(exc) from None
            if turn_on:
                assistant_setup.record_creation(me["id"], kind="agent", item_id=aid)
    except Unavailable:
        raise
    except TimeoutError:
        raise Unavailable("Nabla is busy updating its agent roster. Try again in a moment") from None
    except OSError:
        raise Unavailable("Nabla could not read or update its agent roster. Try again in a moment") from None
    audit.record(
        "agent_registered",
        "An agent created and turned on another agent in its owner's workspace" if turn_on else "An agent created another agent, turned off, in its owner's workspace",
        connection=me["id"],
        detail={"agent_id": aid, "location": "host", **({"enabled": True, "can_edit": can_edit, "created_by": made_by} if turn_on else {})},
    )
    allowed_after = set(connection_reach.allow(me).get("agents") or ()) if turn_on else allowed
    row = {
        "name": name,
        "agent_id": aid,
        "connection": None,
        "kind": "execution",
        "service": chosen_model,
        "main": False,
        "you": False,
        "location": "host",
        "enabled": turn_on,
        "can_message": False,
        "can_invoke": bool(turn_on and aid in allowed_after and can_chat),
        **({"can_edit": can_edit, "created_by": made_by} if turn_on else {}),
    }
    return {
        "agent": row,
        "state": "created",
        "note": (
            (f'Created and turned on "{name}". You can use it now' if aid in allowed_after else assistant_setup.not_yet_allowed(name))
            if turn_on
            else "Created, turned off. Ask your owner to turn it on in Agent Hub and allow it for this connection before invoking it"
        ),
    }, True


def _validate_execution_fields(body: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, cap in (("base_agent", 128), ("model_id", 128), ("submodel", 128), ("description", 240), ("persona", agent_specs.PERSONA_CAP)):
        val = body.get(key)
        if val is None:
            continue
        if not isinstance(val, str) or not val.strip() or len(val) > cap or "\x00" in val:
            raise tasks.Invalid(f"{key} must be non-empty text of at most {cap} characters")
        out[key] = val.strip() if key != "persona" else val
    return out


def _create_seat(me: dict[str, Any], name: str, service: str) -> tuple[dict[str, Any], bool]:
    base, holders, users = _person(me)
    person = base["id"]
    try:
        existing = agent_seats.own_seat(person, name, reserved=users, base=base)
        if existing is None:
            home_agent, home_unreadable = reports.agent_for_connection_checked(person)
            if home_unreadable:
                raise Unavailable(UNREADABLE)
            home = (home_agent or {}).get("name")
            if agent_seats.same_app(home, name) or any(agent_seats.same_app(app, name) for app in holders):
                raise tasks.Conflict(OWNERS_APP)
        owner_only = _owner_only()
        can = {k: v for k, v in (me.get("can") or {}).items() if isinstance(v, bool) and k not in owner_only}
        can[CAPABILITY] = False
        allow = {k: v for k, v in (me.get("allow") or {}).items() if k not in _NOT_COPIED_ALLOW}
        seat_id, made = agent_seats.ensure_seat(person, name, can=can, allow=allow, reserved=users, session=False,
                                                said="Agent registered by another agent")
        seat_doc, seat_unreadable = tasks.get_connection_checked(seat_id)
        if seat_unreadable:
            raise OSError(f"Seat connection {seat_id} is temporarily unreadable")
        seat = seat_doc or {"id": seat_id}
        needs_agent = made or seat.get("said") == "Agent registered by another agent"
        made_agent = _set_up_agent(seat_id, name, service) if needs_agent else False
        if made:
            audit.record("agent_registered", "An agent registered another agent in its owner's workspace", connection=me["id"],
                         detail={"seat": seat_id, "personal_agent": made_agent})
        row = _seat_row(seat, me, base)
    except (OSError, TimeoutError):
        raise Unavailable(UNREADABLE) from None
    return {"agent": row, "state": "created" if made else "existing",
            "note": CREATED_NOTE if made else EXISTING_NOTE}, made


async def create_async(conn: Any, body: Any) -> tuple[dict[str, Any], bool]:
    """`agent_create` - 자리(`seat`) 또는 실행 에이전트(`execution`, PC Home 또는 이 설치)를 등록한다."""
    me, base, _users = await asyncio.to_thread(_resolve_caller_and_person, conn)
    if not isinstance(body, dict) or set(body) - _CREATE_FIELDS:
        raise tasks.Invalid(
            "agent_create takes name, and optionally kind, location, service, base_agent, persona, description, "
            "model_id, submodel, computer, turn_on, can_edit and confirmation_id"
        )
    turn_on = body.get("turn_on", False)
    if not isinstance(turn_on, bool):
        raise tasks.Invalid("turn_on must be true or false")
    can_edit = body.get("can_edit", False)
    if not isinstance(can_edit, bool):
        raise tasks.Invalid("can_edit must be true or false")
    confirmation_id = body.get("confirmation_id")
    if confirmation_id is not None and not isinstance(confirmation_id, str):
        raise tasks.Invalid("confirmation_id must be a string")
    if body.get("human_confirmed") not in (None, True, False):
        raise tasks.Invalid("human_confirmed must be true or false")

    raw_loc = body.get("location")
    if raw_loc is not None and raw_loc not in LOCATIONS:
        raise tasks.Invalid("location must be host or pc")
    raw_kind = body.get("kind")
    if raw_kind is not None and raw_kind not in KINDS:
        raise tasks.Invalid("kind must be seat or execution")
    computer = body.get("computer")
    has_exec_fields = bool(set(body) & _EXECUTION_HINTS) or turn_on or can_edit
    if raw_kind == "seat" and (raw_loc == "pc" or has_exec_fields or computer is not None):
        raise tasks.Invalid("A connected app seat (kind seat) lives on host and does not take execution fields; use kind execution for agents that run on your owner's Nabla")
    is_execution = raw_kind == "execution" or raw_loc == "pc" or has_exec_fields or computer is not None
    if not is_execution and not set(body) & {"kind", "location", "service"}:
        is_execution = await asyncio.to_thread(pc_home.has_home_or_pending, me)
    name = agent_seats.agent_name(body.get("name"), "") if isinstance(body.get("name"), str) else ""
    if not name:
        raise tasks.Invalid(f"name is the agent's display name, 1-{reports.AGENT_NAME_CHARS} characters")
    service = body.get("service", "other")
    if service not in reports.SERVICES:
        raise tasks.Invalid("service must be one of " + ", ".join(reports.SERVICES))

    if not is_execution:
        return await asyncio.to_thread(_create_seat, me, name, service)

    from backend import pa_confirmation

    turn_on = turn_on or bool(pa_confirmation.assistant_access(me))
    exec_fields = _validate_execution_fields(body)
    route = await pc_home_computers.route(me, computer)
    # 이 PC 에서만 고른 Access 는 게이트웨이에서 알 수 없다. 짝지은 곳에서 그 비서의 선택으로 판정한다.
    if route is None and can_edit and not turn_on:
        raise tasks.Invalid("can_edit can only be true when turn_on is true")
    if raw_loc == "host" and route is not None:
        raise tasks.Conflict(
            "This workspace is paired with your owner's computer, so execution agents live on pc. "
            "Omit location or pass location 'pc'"
        )
    if raw_loc == "pc" and route is None:
        raise tasks.Conflict(pc_home.NOT_PAIRED)
    if route is not None:
        req_slug = agent_specs.id_from_name(name) or "agent"
        req_id = f"create-{req_slug[:80]}-{secrets.token_hex(6)}"
        if turn_on or confirmation_id:
            pc_args = {
                "name": name,
                **exec_fields,
                "turn_on": True,
                "can_edit": can_edit,
                **({"confirmation_id": confirmation_id} if confirmation_id else {}),
            }
            res = await route.call("agent_create_live", pc_args, request_id=req_id)
        else:
            res = await route.call("agent_create", {"name": name, **exec_fields, **({"can_edit": True} if can_edit else {})}, request_id=req_id)
        if res.get("confirmation_required") is True:
            asked = {k: v for k, v in res.items() if k != "ok"}
            if isinstance(asked.get("question"), str) and isinstance(asked.get("question_ko"), str) and 'Computer: "' not in asked["question"]:
                asked["question"], asked["question_ko"] = pa_questions.on_computer(
                    (asked["question"], asked["question_ko"]),
                    route.home.get("name") or route.home["device"],
                )
            return route.told(asked), False
        turn_on = (res.get("agent") or {}).get("enabled") is True
        created = bool(res.get("created"))
        if created:
            await asyncio.to_thread(
                audit.record, "agent_registered",
                (
                    "An agent created and turned on another agent on its owner's paired computer"
                    if turn_on
                    else "An agent created another agent, turned off, on its owner's paired computer"
                ),
                connection=me["id"],
                detail={"name": name, "location": "pc", **({"enabled": True, "can_edit": can_edit} if turn_on else {})},
            )
        can_chat = connection_capabilities.capability_on(me.get("can"), me.get("kind"), "chat_operate")
        agent_row = dict(res.get("agent") or {})
        agent_row["can_invoke"] = bool(agent_row.get("can_invoke")) and can_chat
        return route.told({"agent": agent_row, "state": res.get("state") or ("created" if created else "existing"),
                           "note": res.get("note") or CREATED_NOTE}), created
    return await asyncio.to_thread(
        _create_local_execution_agent, me, base, name, exec_fields, turn_on=turn_on, can_edit=can_edit, confirmation_id=confirmation_id
    )


def create(conn: Any, body: Any) -> tuple[dict[str, Any], bool]:
    return asyncio.run(create_async(conn, body))


async def create_team_async(conn: Any, body: Any) -> tuple[dict[str, Any], bool]:
    """`team_create` - 켜진 에이전트들로 동적 팀을 만들어 바로 쓴다(D926)."""
    me, base, _users = await asyncio.to_thread(_resolve_caller_and_person, conn)
    parsed = assistant_setup.parse_team_body(body)
    route = await pc_home_computers.route(me, parsed.get("computer"))
    if route is None and me.get("tenant") and not connection_reach.allow(me).get("agents"):
        raise tasks.Conflict(pc_home.NOT_PAIRED)                       # 여러 사람의 게이트웨이다 - 팀이 될 에이전트는 그 사람의 컴퓨터에 있다
    if route is not None:
        pc_args = {k: v for k, v in parsed.items() if k != "computer" and v is not None}
        res = await route.call("team_create", pc_args, request_id=parsed["request_id"])
        if res.get("confirmation_required") is True:
            asked = {k: v for k, v in res.items() if k != "ok"}
            if isinstance(asked.get("question"), str) and isinstance(asked.get("question_ko"), str) and 'Computer: "' not in asked["question"]:
                asked["question"], asked["question_ko"] = pa_questions.on_computer(
                    (asked["question"], asked["question_ko"]),
                    route.home.get("name") or route.home["device"],
                )
            return route.told(asked), False
        created = bool(res.get("created"))
        if created:
            await asyncio.to_thread(
                audit.record,
                "team_created",
                "An agent created a team on its owner's paired computer",
                connection=me["id"],
                detail={"team_id": (res.get("team") or {}).get("team_id"), "name": parsed["name"], "location": "pc"},
            )
        return route.told({k: v for k, v in res.items() if k not in ("ok", "created")}), created

    def _local() -> tuple[dict[str, Any], bool]:
        creator_name = _seat_row(me, me, base)["name"]
        return assistant_setup.create_team(me, me, body, creator_id=me["id"], creator_name=creator_name)

    return await asyncio.to_thread(_local)


def _match_seat(me: dict[str, Any], base: dict[str, Any], users: frozenset[str], wanted: str) -> tuple[list[dict[str, Any]], bool]:
    hits = []
    for c in _family(base, users):
        agent_doc, agent_unreadable = reports.agent_for_connection_checked(c["id"])
        if agent_unreadable:
            raise Unavailable(UNREADABLE)
        agent = agent_doc or {}
        names = (agent.get("name"), c.get("seat_app"))
        if wanted in (c["id"], agent.get("id")) or any(agent_seats.same_app(n, wanted) for n in names):
            hits.append(c)
    self_hit = any(c["id"] == me["id"] for c in hits)
    others = [c for c in hits if c["id"] != me["id"]]
    return others, self_hit


def _match_execution(rows: list[dict[str, Any]], wanted: str) -> list[dict[str, Any]]:
    hits = []
    for row in rows:
        if wanted == row.get("agent_id") or _same_display_name(row.get("name"), wanted):
            hits.append(row)
    return hits


def oauth_allows(auth: Optional[dict[str, Any]], required_scope: str, required_tool: str) -> bool:
    if not isinstance(auth, dict) or auth.get("kind") != "oauth":
        return True
    granted = set(str(auth.get("scope") or "").split())
    tools = set(auth.get("tools") or ())
    return required_scope in granted and required_tool in tools


def _check_pick(agent_id: str, model: Optional[str], effort: Optional[str]) -> None:
    """이 PC 의 에이전트가 받지 않을 모델 · 강도를 사람에게 묻기 전에 가린다."""
    try:
        with roster.strict_io():
            why = chat_operate._pick_problem(agent_id, model, effort)
    except OSError:
        raise Unavailable("Nabla could not read its agent roster. Try again in a moment") from None
    if why:
        raise tasks.Invalid(why)


async def invoke_async(
    conn: Any,
    body: Any,
    *,
    auth: Optional[dict[str, Any]] = None,
    app: Any = None,
) -> tuple[dict[str, Any], bool]:
    """`agent_invoke` - 자리 에이전트면 메일함에, 실행 에이전트면(짝지어진 PC 또는 로컬) 권한 단계에 맞춰 대화를 연다."""
    from backend import pa_confirmation

    me, base, users = await asyncio.to_thread(_resolve_caller_and_person, conn)
    is_pa = pa_confirmation.is_personal_assistant(me)
    allowed_fields = _INVOKE_FIELDS | {"model", "effort", "computer"} | ({"confirmation_id", "human_confirmed"} if is_pa else set())
    if not isinstance(body, dict) or not (_INVOKE_FIELDS <= set(body) <= allowed_fields):
        raise tasks.Invalid("agent_invoke takes agent, task and request_id, and optional model, effort and computer")
    confirmation_id = body.get("confirmation_id") if is_pa else None
    human_confirmed = body.get("human_confirmed") if is_pa else None
    if human_confirmed not in (None, True, False):
        raise tasks.Invalid("human_confirmed must be true or false")
    req_model = body.get("model")
    req_effort = body.get("effort")
    for fname, fval in (("model", req_model), ("effort", req_effort)):
        if fval is not None and (not isinstance(fval, str) or not fval.strip() or len(fval) > 120):
            raise tasks.Invalid(f"{fname} must be a non-empty string")
    ref = body["agent"]
    if not isinstance(ref, str) or not ref.strip() or len(ref) > TARGET_CHARS:
        raise tasks.Invalid("agent is an agent's name, agent ID or connection from agents_list")
    work = body["task"]
    if not isinstance(work, str) or not work.strip():
        raise tasks.Invalid("task is the work to hand over, as text")
    req_id = body["request_id"]
    if not isinstance(req_id, str) or not _REQUEST_ID_RE.fullmatch(req_id):
        raise tasks.Invalid("request_id must be 1-128 letters, digits, hyphens or underscores")
    wanted = ref.strip()

    seat_hits, self_hit = await asyncio.to_thread(_match_seat, me, base, users, wanted)
    route = await pc_home_computers.route(me, body.get("computer"))
    if route is not None and route.asked:              # 컴퓨터를 골랐으면 거기서 도는 에이전트를 말한 것이다 - 앱의 자리는 컴퓨터에 있지 않다
        seat_hits, self_hit = [], False
    exec_rows: list[dict[str, Any]] = []
    if route is not None:
        try:
            remote = await route.call("agents_list", {})
            exec_rows = [{**r, "location": "pc"} for r in (remote.get("agents") or []) if isinstance(r, dict)]
        except (pc_home.RemoteExecutionUnavailable, pc_home.HomeRecordsUnavailable) as exc:
            raise Unavailable(str(exc)) from None
        except (pc_home.HomeUnavailable, pc_home.HomeTimeout, tasks.Forbidden, tasks.TooManyRequests):
            if not seat_hits:                      # 부른 봇과 이름이 같은 에이전트가 PC 에 있을 수 있다(Claude 와 claude) - "그건 너다" 라고 하지 않는다
                raise
            exec_rows = []
    else:
        exec_rows = await asyncio.to_thread(_local_execution_rows, me, base)
    exec_hits = _match_execution(exec_rows, wanted)

    total = len(seat_hits) + len(exec_hits)
    if total == 0:
        raise tasks.Invalid(YOURSELF) if self_hit else tasks.NotFound(UNKNOWN_AGENT)
    if total > 1:
        raise tasks.Invalid("More than one agent matches that name. Use its exact agent_id or connection from agents_list")

    if seat_hits:
        if not network_mail.member(me):
            raise tasks.Forbidden(MESSAGES_OFF)
        if not oauth_allows(auth, "nabla:messages:write", "send_message"):
            raise tasks.Forbidden("Handing a task to a connected app seat requires nabla:messages:write permission on this token")
        target_conn = seat_hits[0]

        def _send_and_view() -> tuple[dict[str, Any], bool, dict[str, Any]]:
            sent_out, was_created = network_mail.send(
                me,
                {"to": network_mail.address("pa", target_conn["id"]), "message": TASK_PREFIX + work.strip(), "request_id": req_id},
            )
            return sent_out, was_created, _seat_row(target_conn, me, base)

        out, created, seat_view = await asyncio.to_thread(_send_and_view)
        note = str(out.get("note") or REFUSED_INVOKE_NOTE) if out.get("state") == "refused" else INVOKE_NOTE
        return {"agent": seat_view, "mode": "inbox", "delivery": out, "note": note}, created

    target_exec = dict(exec_hits[0])
    if not connection_capabilities.capability_on(me.get("can"), me.get("kind"), "chat_operate"):
        raise tasks.Forbidden(CHATS_OFF)
    if not oauth_allows(auth, "nabla:write", "chat_start"):
        raise tasks.Forbidden("Invoking an execution agent opens a chat with it and requires nabla:write permission on this token")
    target_aid = str(target_exec["agent_id"])
    start_payload: dict[str, Any] = {"request_id": req_id, "agent_id": target_aid, "message": work.strip()}
    if isinstance(req_model, str) and req_model.strip():
        start_payload["model"] = req_model.strip()
    if isinstance(req_effort, str) and req_effort.strip():
        start_payload["effort"] = req_effort.strip()
    pa_conf: Optional[dict[str, Any]] = None
    resolved_exec: Optional[dict[str, Any]] = None
    names: dict[str, str] = {}
    gate_me = me
    if is_pa:
        if confirmation_id in (None, "") and target_exec.get("enabled") is False:      # 사람에게 묻기 전에 말한다 - "예" 라는 답을 받고도 시작하지 못한다
            raise tasks.Forbidden(TURNED_OFF)
        if route is not None:
            opts_data = (await route.call("chat_agents", {})).get("data")
            names = pa_questions.names_in(opts_data)
            gate_me = pa_confirmation.apply_pc_caller_policy(me, opts_data)
            if confirmation_id in (None, ""):               # 사람에게 묻기 전에만 - 답을 받은 다시 부르기는 PC 가 잰다
                chat_operate.check_listed(opts_data, target_aid, start_payload.get("model"), start_payload.get("effort"), conn=gate_me, remote=True)
            resolved_exec = pa_confirmation.resolve_execution_from_agents_list(
                opts_data, target_aid, model=start_payload.get("model"), effort=start_payload.get("effort"),
            )
        else:
            if confirmation_id in (None, ""):
                if not target_exec["can_invoke"]:
                    raise tasks.Forbidden(chat_operate.agent_not_allowed(me, agent_id=target_aid))
                await asyncio.to_thread(_check_pick, target_aid, start_payload.get("model"), start_payload.get("effort"))
            resolved_exec = await asyncio.to_thread(
                pa_confirmation.resolve_agent_execution,
                target_aid,
                model=start_payload.get("model"),
                effort=start_payload.get("effort"),
                harness_mode="isolated",
                transport="headless",
                conn=me,
            )
        try:
            pa_conf = await asyncio.to_thread(
                pa_confirmation.enforce_pa_gate,
                gate_me,
                tool="agent_invoke",
                args_for_hash={"agent": target_aid, "task": work.strip(), "model": start_payload.get("model"), "effort": start_payload.get("effort"),
                               **(route.key() if route is not None else {})},
                execution=resolved_exec,
                confirmation_id=confirmation_id,
                request_id=req_id,
                agent_id=target_aid,
                question=pa_questions.chat(pa_questions.who(resolved_exec, names), None, work, chat_operate.DEFAULT_PERMISSION),
            )
        except pa_confirmation.ConfirmationRequired as exc:
            if route is None:
                raise
            return route.told(exc.response), False
    if route is not None:
        pc_payload = {**start_payload, **({"pa_confirmation": pa_conf} if pa_conf is not None else {})}
        res = await route.call("chat_start", pc_payload, request_id=req_id)
        view = res["data"]
        if isinstance(view, dict):
            route.remember(view.get("session_id"))
        if is_pa and isinstance(view, dict):
            view = pa_confirmation.stamp_execution(view, view, caller=me, fallback=resolved_exec)
        created = bool(view.get("created", res.get("created", False)))
    else:
        def _do_local_start() -> tuple[dict[str, Any], dict[str, Any], bool]:
            try:
                with roster.strict_io():
                    started_doc, was_created = chat_operate.start(me, start_payload, pre_confirmed=pa_conf)
            except OSError:
                raise Unavailable("Nabla could not read its agent roster. Try again in a moment") from None
            return started_doc, {**chat_operate.bot_view(started_doc, me["id"]), "created": was_created}, was_created

        started_doc, view, created = await asyncio.to_thread(_do_local_start)
        if app is not None and chat_operate.status_of(started_doc) == "queued":
            chat_operate.wake(app, started_doc["id"])
    target_exec["can_invoke"] = True
    out_doc: dict[str, Any] = {"agent": target_exec, "mode": "chat", "delivery": view, "note": CHAT_INVOKE_NOTE}
    if is_pa:
        out_doc = pa_confirmation.stamp_execution(out_doc, view, caller=me, fallback=resolved_exec)
    return (route.told(out_doc) if route is not None else out_doc), created


def invoke(conn: Any, body: Any, *, auth: Optional[dict[str, Any]] = None) -> tuple[dict[str, Any], bool]:
    return asyncio.run(invoke_async(conn, body, auth=auth))


def _can_sync_memory(me: dict[str, Any], auth: Optional[dict[str, Any]]) -> bool:
    if not (connection_capabilities.capability_on(me.get("can"), me.get("kind"), "memory_read")
            and connection_capabilities.capability_on(me.get("can"), me.get("kind"), "memory_write")):
        return False
    if isinstance(auth, dict) and auth.get("kind") == "oauth":
        granted = set(str(auth.get("scope") or "").split())
        tools = set(auth.get("tools") or ())
        if not ({"nabla:read", "nabla:write"} <= granted and {"memory_search", "memory_write"} <= tools):
            return False
    return True


async def _unreachable(me: dict[str, Any], linked: list[dict[str, Any]], device: Optional[str], exc: tasks.TaskError) -> tasks.TaskError:
    """`pc_pair` 가 확인하던 컴퓨터가 답하지 못한 까닭 - 여러 대면 그 이름과 지금 켜져 있는 다른 컴퓨터를 함께 말한다."""
    row = next((one for one in linked if one["device"] == device), None)
    return exc if row is None else await pc_home_computers.Route(me, row, linked).why(exc, "ping")


async def pair_pc_async(conn: Any, body: Any, *, auth: Optional[dict[str, Any]] = None) -> tuple[dict[str, Any], bool]:
    """`pc_pair` - 연결 상태를 확인하고 선택적으로 개인 기억을 동기화한다. `computer` 가 이미 연결된 컴퓨터면 **이 앱의** 호출이 거기로 간다(D870) - 다른 앱도 사람의 기본도 그대로다.
    연결되지 않은 컴퓨터면 주인이 그 컴퓨터에서 승인할 제안을 만든다 - 앱은 새 컴퓨터를 혼자 연결하지 못한다. 연결되지 않은 컴퓨터의 이름은 `workspace_overview` 를 허락한 앱에만 통하고, 다른 앱에는
    그런 이름이 있는지도 말하지 않는다. 기기 id 는 앱이 이미 아는 것이라 그대로 받는다."""
    me, base, _users = await asyncio.to_thread(_resolve_caller_and_person, conn)
    if body is None:
        body = {}
    if not isinstance(body, dict) or set(body) - _PAIR_FIELDS:
        raise tasks.Invalid("pc_pair takes optional computer and sync_memory")
    sync_mem = body.get("sync_memory", False)
    if not isinstance(sync_mem, bool):
        raise tasks.Invalid("sync_memory must be true or false")
    if sync_mem and not _can_sync_memory(me, auth):
        raise tasks.Forbidden(MEMORY_SYNC_DENIED)

    wanted = body.get("computer") if body.get("computer") is not None else body.get("device_id")
    budget_state = {"charged": False}
    linked = await asyncio.to_thread(pc_home.computers, base["id"], base["tenant"])
    if wanted is not None:
        if not isinstance(wanted, str) or not wanted.strip() or len(wanted) > pc_home_computers.COMPUTER_CHARS:
            raise tasks.Invalid("computer is a linked computer's name or its Nabla Connect device ID (starts with dev_)")
        wanted_dev = wanted.strip()
        knows = oauth_allows(auth, "nabla:computers:read", "workspace_overview")
        others = await asyncio.to_thread(pc_home.others, base["id"], base["tenant"]) if knows else []
        if not pc_home_links.is_device(wanted_dev) and (body.get("computer") is not None or linked):
            if not linked and not pc_home_links.find(others, wanted_dev):
                raise tasks.Conflict(pc_home.NOT_PAIRED)
            wanted_dev = pc_home_computers.pick(wanted_dev, linked, others)["device"]
        try:
            home = await pc_home.resolve_live_home(
                me, probe_active=True, preferred_device=wanted_dev, _budget_state=budget_state,
            )
        except tasks.Forbidden:
            home = None
        except tasks.TaskError as exc:
            raise await _unreachable(me, linked, wanted_dev, exc) from None
        if home is None or home.get("device") != wanted_dev:
            offer = await asyncio.to_thread(pc_home.create_offer, me, wanted_dev)
            await asyncio.to_thread(
                audit.record, "pc_home_offered", "An agent created a PC Home pairing offer for its owner's computer",
                connection=me["id"], detail={"device": wanted_dev, "offer": offer["offer_id"]},
            )
            named = next((row["name"] for row in others if row["device"] == wanted_dev and row.get("name")), None)
            return {**offer, **({"computer": named} if named else {})}, True
        await asyncio.to_thread(pc_home.choose_for_app, me, base["id"], base["tenant"], wanted_dev)
    else:
        try:
            home = await pc_home.resolve_live_home(
                me, probe_active=True, promote_pending=True, _budget_state=budget_state,
            )
        except tasks.TaskError as exc:
            mine, _ = await asyncio.to_thread(pc_home.chosen, me, base["id"], base["tenant"])
            raise await _unreachable(me, linked, (mine or {}).get("device"), exc) from None
        if home is None:
            raise tasks.Conflict(pc_home.NOT_PAIRED)
    linked = await asyncio.to_thread(pc_home.computers, base["id"], base["tenant"])
    home = next((row for row in linked if row["device"] == home["device"]), home)
    out: dict[str, Any] = {"status": "paired", **_computer(home), "person": base["id"]}
    route = pc_home_computers.Route(me, home, linked, spent=budget_state)
    if route.several:
        out = {**route.told(out), "computers": await route.computers(), "note": f"Your calls go to {route.quoted} unless you pass computer. "
               + ("It is your owner's main computer" if home["main"] else "Only your own calls: other apps and your owner's main computer did not change")}
    if sync_mem:
        out["memory_sync"] = await pc_home.sync_personal_memory(
            me, _budget_state=budget_state, pinned_home=home,
        )
    return out, False
