"""이 컴퓨터가 게이트웨이에 하는 제 소개(D870) - 모든 답에 붙는 이름표(`card`)와 읽기 op `overview` 의 답.

부르는 쪽(`pc_home_forward`)이 게이트웨이의 서명과 이 컴퓨터의 허락을 이미 쟀다. `overview` 는 청한 칸만 모으고, 한 칸을 읽지 못해도 나머지는 간다 - 그 칸에는 까닭이 온다.

- `ops` 이 컴퓨터가 아는 일. 게이트웨이는 여기 없는 도구를 "아직 못 한다" 고 말한다.
- `threads` · `chats` · `projects` 열린 일의 수와 그 비서가 맡은 프로젝트. 보이는 것은 그 비서의 `thread_list` · `chat_list` · `project_status` 와 같다.
- `defaults` 사람이 "하나 만들어줘" 라고만 했을 때 이 컴퓨터가 채우는 값. 모델의 이름은 이 컴퓨터의 목록에서 읽는다.
- `others` 이 컴퓨터의 Connect 계정에 있는 다른 컴퓨터의 이름 · 운영체제 · 켜짐. 주소와 시각은 주지 않는다.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
from typing import Any, Awaitable, Callable, Iterator, Mapping, Optional

from backend import assistant_setup, chat_engine, chat_operate, connection_contact, open_work, pc_home, pc_home_links, roster, task_conditions, tasks
from backend.version import app_version

_OVERVIEW_CALLER: contextvars.ContextVar[Optional[tuple[str, str]]] = contextvars.ContextVar("nabla_overview_caller", default=None)


@contextlib.contextmanager
def for_caller(caller_id: str, caller_key: str) -> Iterator[None]:
    """`overview` 호출 동안 현재 원격 비서의 id 와 열쇠를 문맥으로 전달한다(함수 서명은 그대로 둔다)."""
    token = _OVERVIEW_CALLER.set((caller_id, caller_key))
    try:
        yield
    finally:
        _OVERVIEW_CALLER.reset(token)

PARTS = ("threads", "projects", "chats", "defaults", "others")
OTHERS_SECONDS = 2.0                 # 릴레이에 계정의 컴퓨터를 묻는 시간 - 늦으면 이 칸만 비운다
AGENT_NAME = "Helper"
AGENT_ROLE = "Answers questions and plans small jobs"
CHATS_SHOWN = 5
PROJECT_CONTEXT = ("organizations", "organizations_note", "teams")


def card(settings: Any) -> dict[str, str]:
    """이름표 `{name, platform, version}`. 이름은 주인이 Settings › Computers 에서 정한 것이다."""
    from backend import connect_client

    name = settings.get("device_name") if isinstance(settings, Mapping) else None
    return {"name": name if isinstance(name, str) else "", "platform": connect_client._platform_name(), "version": app_version()}


async def overview(args: Mapping[str, Any], app: Any, *, threads: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
                   chats: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """청한 칸(`args` 의 참인 `PARTS`)의 답. `threads(op, args)` 와 `chats()` 는 그 비서의 허락으로 읽는 `pc_home_forward` 의 것이다."""
    out: dict[str, Any] = {"ops": sorted(pc_home.OPS)}
    want_waiting = args.get("waiting") is True
    ctx = _OVERVIEW_CALLER.get()
    caller_id, caller_key = ctx if ctx is not None else (None, None)
    prev_check: Optional[str] = None
    curr_check: Optional[str] = None
    if caller_id:
        prev_check = await asyncio.to_thread(connection_contact.last_check, caller_id)
        if args.get("check") is True:
            await asyncio.to_thread(connection_contact.record_check, caller_id)
            curr_check = await asyncio.to_thread(connection_contact.last_check, caller_id)
        else:
            curr_check = prev_check
    raw_threads: Any = None
    if args.get("threads") is True:
        raw_threads = await _part(lambda: threads("thread_list", {"status": None, "limit": str(chat_operate.LIST_MAX)}))
        out["threads"] = raw_threads if isinstance(raw_threads, dict) and "unavailable" in raw_threads else open_work.counts(raw_threads)
    # 옛 게이트웨이만 projects를 생략한다. 그때는 0.7.8처럼 담당 id와 이름만 보낸다.
    projects = args.get("projects") is True
    raw_projects: Any = None
    if projects or ("projects" not in args and args.get("threads") is True):
        raw_projects = await _part(lambda: threads("project_status", {}))
        out.update(project_summary(raw_projects, context=projects))
    raw_chats: Any = None
    if args.get("chats") is True:
        raw_chats = await _part(chats)
        out["chats"] = raw_chats if isinstance(raw_chats, dict) and "unavailable" in raw_chats else own_chats(raw_chats)
    if args.get("defaults") is True:
        out["defaults"] = {"agent": await _part(lambda: asyncio.to_thread(new_agent)), "thread": await _part(lambda: _new_thread(threads))}
    if args.get("others") is True and (others := await _others(app)) is not None:
        out["others"] = others
    if want_waiting:
        out["_waiting"] = await asyncio.to_thread(
            assistant_setup.collect_pc_waiting,
            threads_data=raw_threads if isinstance(raw_threads, dict) and "unavailable" not in raw_threads else None,
            chats_data=raw_chats if isinstance(raw_chats, dict) and "unavailable" not in raw_chats else None,
            projects_data=raw_projects if isinstance(raw_projects, dict) and "unavailable" not in raw_projects else None,
            caller_key=caller_key,
        )
        out["_check"] = {"previous": prev_check, "current": curr_check}
    return out


async def _part(read: Callable[[], Awaitable[Any]]) -> Any:
    try:
        return await read()
    except tasks.TaskError as exc:
        return {"unavailable": str(exc)}
    except chat_engine.EngineError as exc:
        return {"unavailable": exc.message}
    except (OSError, TimeoutError):
        return {"unavailable": "Nabla could not read this right now. Try again in a moment"}


async def _threads(ask: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    return open_work.counts(await ask("thread_list", {"status": None, "limit": str(chat_operate.LIST_MAX)}))


def project_summary(found: Mapping[str, Any], *, context: bool = True) -> dict[str, Any]:
    """한 번 읽은 project_status에서 담당 목표나 보고 일정은 빼고, 첫 답에 쓸 칸만 남긴다."""
    if "unavailable" in found:
        return {"projects": {"unavailable": found["unavailable"]}}
    fields = ("project_id", "name", "organization") if context else ("project_id", "name")
    projects = [{key: row[key] for key in fields if key in row} for row in found.get("projects") or () if isinstance(row, dict)]
    return {"projects": projects, **{key: found[key] for key in PROJECT_CONTEXT if context and key in found}}


async def _chats(ask: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    return own_chats(await ask())


def own_chats(answer: Mapping[str, Any]) -> dict[str, Any]:
    """이 비서가 연 대화의 수와 최근 몇 개."""
    rows = [row for row in answer.get("chats") or () if isinstance(row, dict) and row.get("status") != "closed"]
    return {"open": len(rows), "running": sum(row.get("status") in ("queued", "running") for row in rows),
            "waiting_for_person": sum(row.get("status") == "pending_approval" for row in rows),
            "latest": [{"session_id": row.get("session_id"), "title": row.get("title"), "status": row.get("status")} for row in rows[:CHATS_SHOWN]]}


def new_agent() -> dict[str, Any]:
    """이름만 적은 `agent_create` 가 만드는 에이전트 - 아직 없는 이름의 예, 역할의 예, 그것이 도는 에이전트와 그 기본 모델, 권한."""
    with roster.strict_io():
        base, _model_row = chat_engine.base_for(None, None)
        taken = {" ".join(str(doc.get("name") or "").split()).casefold() for doc in pc_home.list_roster_checked()}
        name = next(name for name in (AGENT_NAME, *(f"{AGENT_NAME} {n}" for n in range(2, len(taken) + 3))) if name.casefold() not in taken)
        return {"name": name, "description": AGENT_ROLE, "base_agent": base, "model": task_conditions.model_options(base)[1], "permission": "plan"}


async def _new_thread(ask: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    return first_agent(await ask("thread_agents", {}))


def first_agent(answer: Mapping[str, Any]) -> dict[str, Any]:
    """에이전트를 적지 않은 `thread_start` 와 `chat_start` 가 고르는 것 - 지금 돌 수 있는 첫 에이전트(`pa_run_policy._pick_default_scoped_agent` 와 같은 규칙)."""
    row = next((row for row in answer.get("agents") or () if isinstance(row, dict) and row.get("agent_id") and not row.get("unavailable")), None)
    if row is None:
        return {"unavailable": "No agent can start work on this computer right now"}
    return {"agent_id": row["agent_id"], "name": row.get("name"), "model": row.get("default_model"), "permission": chat_operate.DEFAULT_PERMISSION}


async def _others(app: Any) -> Optional[list[dict[str, Any]]]:
    """이 컴퓨터의 계정에 있는 다른 컴퓨터. 로그인이 풀렸거나 릴레이가 늦으면 모른다(None) - 빈 목록은 "다른 컴퓨터가 없다" 는 말이라 게이트웨이가 아는 이름을 지운다."""
    manager: Optional[Any] = getattr(getattr(app, "state", None), "connect_manager", None)
    if manager is None:
        return None
    try:
        async with asyncio.timeout(OTHERS_SECONDS):
            rows = (await manager.list_devices())["devices"]
    except Exception:  # noqa: BLE001 - 곁들이는 칸이다. 릴레이의 실패가 이 컴퓨터의 답을 막지 않는다
        return None
    return [{"device_id": row["device_id"], "name": row["name"], "platform": row["platform"], "online": row["online"] is True}
            for row in rows if row.get("is_self") is not True][:pc_home_links.MAX_OTHERS]
