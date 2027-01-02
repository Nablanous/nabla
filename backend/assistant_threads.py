"""코딩 스레드(D761) — 연결한 비서(Claude Duet · ChatGPT Dots · Grok Bots …)와 이 PC 의 에이전트가 Chat 의 코딩 스레드를 보고, 열고, 메시지를 보낸다.

`chat_operate`(D587)의 대화는 Nabla 가 격리해 돌리는 봇의 것이고, 여기의 스레드는 주인이 Chat 에서 쓰는 채팅 엔진의 것이다 — 에이전트는 주인의 설정 · 스킬 · MCP 로 프로젝트
폴더에서 일하고, 비서가 연 스레드도 주인의 목록에 선다. 판정은 이 모듈 한 곳이다(라우트 `assistant_threads_api`, 도구 `mcp/thread_tools`, 원격은 PC Home `pc_home_forward`).

- **보이는 것.** 연결에 허락한 작업 폴더의 스레드와, 이 호출자가 스크래치에 연 스레드다. 그 밖은 없는 스레드와 같은 404 다. 읽기의 허락은 능력 `threads` 를 켜는 것이다(켤 때의
  문장이 그렇게 말한다). 글은 비밀 거름망(`redact.audit_text`)을 지나고 로컬 경로는 싣지 않는다.
- **비서가 제 대화에서 묻는다(D763).** 새 스레드를 열 때와 남이 연 스레드에 처음 말할 때, 비서는 사람에게 한 번 묻고(D755 의 확인 번호) 답을 받으면 곧바로 돈다. Nabla 에서
  기다리는 승인은 없다. 물은 스레드에 이어 보내는 말은 묻지 않는다 - 에이전트 · 모델 · 강도가 바뀌었거나 주인이 스레드의 접근을 넓혔거나 연결의 상한을 낮췄으면 다시 묻는다.
  "Don't ask" 연결은 묻지 않지만, 연결의 상한보다 접근이 넓은 스레드는 그래도 묻는다. 연결에 허락하지 않은 에이전트의 스레드는 읽기만 되고, 물어도 말을 보내지 못한다.
- **답한 그대로 한다.** 답은 물은 접근 · worktree · 에이전트 · 모델 · 강도의 것이다. 답을 받은 뒤 엔진에 넣기 전에 그 가운데 하나라도 바뀌었으면 보내지 않고 닫는다(`_hand_over`).
- **한 번만.** 스레드 id 는 (호출자, request_id)에서 정해지고 메시지 id 는 요청에 적힌다. 답을 잃고 다시 보내도 엔진은 되풀이로 답한다.
- **기록.** `inbox/assistant-threads/` 에 스레드마다 하나 - 누가 열었나, 사람이 무엇에 답했나, 요청의 상태다. 보낼 글은 요청이 끝날 때까지만 둔다.
- **팀(D813).** 저장한 팀은 Chat 에서 한 에이전트로 서므로 스레드를 팀에게 열 수 있다.
- **맡은 프로젝트(D813).** 사람이 비서에게 말로 프로젝트를 맡기면(`project_manage`), 비서는 그 폴더에서 연 스레드의 일을 매번 묻지 않는다(`project_managers.rule`).
- **채널(D911).** 주인이 이 비서를 부른 채널은 `channel:` 로 시작하는 스레드로 읽고 답한다. 엔진의 스레드가 아니라서 판정은 `channel_calls` 가 한다.
- **비용.** 여기서 모델을 부르지 않는다. 차례마다 엔진이 비용 문(D649)을 지난다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional, TypeVar

from backend import (agent_ids, assistant_work, atomic_io, audit, channel_calls, chat_engine, chat_engine_leads, chat_engine_teams, chat_engines, chat_operate, connection_reach, engine_threads,
                     filelock, network_mail, pa_confirmation, pa_questions, pc_home, read_scope, redact, roster, safepath, storage, task_conditions, tasks, text_clean)
from backend.chat_engine import EngineError
from backend.chat_engine_leads import team_agent_id
from backend.project_managers import rule as project_rule
from backend.task_threads import problem_of
from backend.textcut import cut_at_token
from backend.thread_delivery import LATER

T = TypeVar("T")

CAPABILITY = "threads"
SCHEMA = 1
RECORDS = "assistant-threads"
LOCK_SECONDS = 10.0
STATUSES = ("queued", "running", "needs_owner", "idle")
BUSY = ("queued", "running")
POLL_AFTER = {"queued": 5, "running": 10, "needs_owner": 30, "idle": 30}
WAIT_MAX = chat_operate.WAIT_MAX
WAIT_POLL = 0.7
TURNS, PAGE = 3, 40                       # `thread_get` 한 번의 차례 수 · 말의 수
READS_MAX = 3                             # 읽는 사이에 허락한 폴더가 바뀌어 다시 읽는 것까지
REQUESTS_SHOWN = 5
ASKS_KEPT = 100
MINE_MAX = 200                            # 목록이 훑는 이 호출자의 기록(새것부터)
TITLE_CHARS = 80
PROBLEM_CHARS = 500
QUEUED_TTL = timedelta(minutes=30)        # 채팅 엔진이 꺼져 있던 요청을 다시 넣어 보는 동안
RUNNING_MAX = 5
BURST, BURST_SECONDS = 30, 600.0

# 긴 계정 이름은 _shown 이 이미 열쇠로 보고 가렸을 수 있다. 주소에 실린 메일은 글자마다 %XX 로 싸일 수 있어 이름은 64자의 세 배까지 본다. `/` 는 넘지 않는다: 꾸러미의 주소(`…/%40scope`)는 메일이 아니다.
_PROBLEM_EMAIL = re.compile(r"""(?:<redacted>|[^\s@<>()\[\],;:"/]{1,192})(?:@|%40)(?:[\w.-]|%[0-9A-Fa-f]{2})*(?:\w|%[0-9A-Fa-f]{2})""")
_FRAME = re.compile(r"^\[Nabla network\][^\n]*\n<<<(nm_[0-9A-HJKMNP-TV-Z]{26})>>>\n([\s\S]*)\n<<<end \1>>>\n[^\n]*$")
NOTE = chat_operate.NOTE
NOT_ENABLED = f"Coding threads are turned off for this connection. {tasks.access_where(switch='Coding threads')}"
NOT_ENABLED_THERE = ("Coding threads are turned off on the owner's computer. Ask the owner to turn on Coding threads in Nabla on that computer "
                     "(Settings › Agent access)")
NOT_FOUND = "Thread not found. Use a thread_id from thread_list or thread_start"
NOT_SET_UP = "Chat is not set up on this computer, so it has no coding threads. Ask the owner to open Chat in Nabla once"
AGENT_NOT_ALLOWED = f"This agent is not allowed for this connection. Pick one from thread_agents, or {tasks.or_access_where()}"
ONE_OF = "Give agent_id for one agent or team_id for a team, not both"
TEAM_NOT_ALLOWED = "You may not start this team. Pick one from thread_agents. A team that starts with ready: works only in a project that you manage"
AGENT_NOT_USABLE = f"You can read this thread, but its agent is not allowed or cannot run now. {tasks.access_where(allow='allow its agent')}"


def _caller_conn(caller: "Caller") -> Mapping[str, Any]:
    """거절 안내가 참조할 연결 문서 — 원격 비서는 `policy`, 로컬 연결은 원래 `conn` 의 `kind` 와 `personal_assistant` 를 따른다."""
    return caller.policy if caller.remote else caller.conn


def not_enabled(conn: Optional[Mapping[str, Any]] = None) -> str:
    return f"Coding threads are turned off for this connection. {tasks.access_where(conn, switch='Coding threads')}"


def agent_not_allowed(caller: Optional["Caller"] = None, *, agent_id: Optional[str] = None) -> str:
    if agent_ids.is_reserved(agent_id):
        return "Del and other design assistants cannot be used in coding threads. Pick an agent from thread_agents"
    if caller is None:
        return AGENT_NOT_ALLOWED
    return f"This agent is not allowed for this connection. Pick one from thread_agents, or {tasks.or_access_where(_caller_conn(caller), remote=caller.remote)}"


def team_not_allowed(caller: Optional["Caller"] = None) -> str:
    if caller is None:
        return TEAM_NOT_ALLOWED
    return f"This team is not allowed for this connection. Pick one from thread_agents, or {tasks.or_access_where(_caller_conn(caller), remote=caller.remote)}"


def agent_not_usable(caller: Optional["Caller"] = None) -> str:
    if caller is None:
        return AGENT_NOT_USABLE
    return f"You can read this thread, but its agent is not allowed or cannot run now. {tasks.access_where(_caller_conn(caller), allow='allow its agent', remote=caller.remote)}"


OWN_MODEL_ONLY = "This agent runs only on its own model and effort. Omit model and effort"
SIGN_IN_PENDING = "Nabla is still checking this agent's sign-in. Try again in a few seconds"
NOT_GIT = "This workspace is not a git repository, so it has no worktrees. Omit worktree"
NO_FOLDER = "This folder does not exist on the owner's computer. Name a workspace from thread_agents, or a folder that is inside one"
FOLDER_UNUSABLE = ("The folder of this thread cannot be used on the owner's computer. It may have been moved or deleted. Start a new thread in a "
                   "workspace from thread_agents")
GIT_UNREADABLE = ("Nabla could not read the git repository of this workspace. Send worktree false to work in the folder itself, or try again "
                  "in a moment")
CHANGED = ("The agent, model, effort or access changed after your person answered, so nothing was sent. Ask again with a new request_id")
ARCHIVED = "This thread is archived. Start a new thread, or restore it if you started it"
NOT_STARTED = "This thread has not started yet. Follow it with thread_get, or start a new thread"
STILL_WORKING = "This thread is still working. Archive it when it is idle"
NOT_YOURS = "Only a thread that this connection started can be archived or stopped"
NOT_YOUR_TURN = "Someone else started the turn that is running, so it was not stopped. Ask the owner to stop it"
TOO_MANY_RUNNING = f"This connection already has {RUNNING_MAX} threads working. Wait for one to finish"
TOO_FAST = f"This connection sent {BURST} requests in the last 10 minutes. Wait a few minutes"
TURN_FAILED = ("The agent stopped with an error before it finished, often because of a usage limit or an expired sign-in. The owner can see why in "
               "this thread in Nabla, so tell them. When it is solved, thread_send lets the agent go on")
TURN_UNDONE = "The owner undid this turn in Nabla"
RECORDS_BUSY = "Nabla could not read or save its thread records. Try again in a moment"
READY = "ready:"                          # 아직 더하지 않은 준비된 팀(D812)의 team_id 앞머리
BEING_EDITED = "Your person's agents are being edited right now. Try again in a moment with the same request_id"


# ── 부른 쪽 ───────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Caller:
    """도구를 부른 쪽. `conn` 은 지금의 허락(폴더 · 에이전트 · 팀 · 권한 상한 - 모두 쓰는 연결이면 편 것이다)이고 `policy` 는 물을지를 재는 문서다. `every_team` 은 팀을 모두 쓰는
    연결이라는 뜻이고, `bot` 은 한 연결을 나눠 쓰는 앱에서 지금 말한 봇 `{id, name}` 이다. `charges` 는 맡은 프로젝트들이고 `charge` 는 지금 재는 일이 그 가운데 하나의 것일
    때다(D813)."""
    id: str
    name: str
    conn: dict[str, Any]
    policy: dict[str, Any]
    remote: bool = False
    every_team: bool = False
    bot: Optional[Mapping[str, str]] = None
    charges: tuple[project_rule.Charge, ...] = ()
    charge: Optional[project_rule.Charge] = None
    work_scope: Optional[str] = None

    @property
    def key(self) -> str:
        return f"remote:{self.id}" if self.remote else self.id

    @property
    def since(self) -> str:
        """연결을 지웠다가 같은 id 로 다시 만들면 앞 연결의 스레드는 새 연결의 것이 아니다."""
        return str(self.conn.get("created_at") or "")


def connection(conn_id: Any, *, here: bool = True) -> dict[str, Any]:
    """이 도구를 쓰는 연결 - 없으면 404, 철회됐으면 403, 지금 읽지 못하면 503 이다. `here` 는 이 컴퓨터의 스레드를 쓴다는 뜻이고 `Coding threads` 를 켠 연결만 된다. 짝지은 PC 로 가는
    요청(`here=False`)은 앱의 로그인 허락을 문이 이미 쟀고 여는 것은 그 PC 가 정한다(D793)."""
    if not tasks.valid_connection_id(conn_id):
        raise tasks.NotFound(chat_operate.NO_CONNECTION)
    conn, unreadable = tasks.get_connection_checked(conn_id)
    if unreadable:
        raise tasks.StartRefused(503, RECORDS_BUSY)
    if conn is None:
        raise tasks.NotFound(chat_operate.NO_CONNECTION)
    if conn.get("revoked_at"):
        raise tasks.Forbidden(chat_operate.REVOKED)
    if here and not _on(conn):                                # 원격 앱의 스레드는 그 사람의 PC 에 있다 - 여기까지 왔으면 짝지은 PC 가 없다
        raise tasks.Conflict(pc_home.NOT_PAIRED) if conn.get("tenant") else tasks.Forbidden(not_enabled(conn))
    return conn


def _on(conn: Mapping[str, Any]) -> bool:
    from backend import connection_capabilities

    return connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), CAPABILITY)


def _label(name: Any, fallback: str) -> str:
    """엔진이 받는 이름표 - 다듬은 80자, 보이지 않는 글자 없이."""
    return engine_threads.sanitize_project_title(name) or fallback


@read_scope.scoped
def local_caller(conn: dict[str, Any], bot: Optional[Mapping[str, str]] = None) -> Caller:
    """이 PC 의 연결. 스레드에는 Nabla 의 승인이 없으므로 비서가 아니라고 표시한 연결도 묻는다."""
    return project_rule.in_charge(Caller(
        id=conn["id"], name=_label(bot["name"] if bot else chat_operate._display_name(conn), conn["id"]), conn=connection_reach.opened(conn),
        policy={**conn, "personal_assistant": True}, every_team=connection_reach.is_open(conn), bot=bot))


@read_scope.scoped
def remote_caller(conn: dict[str, Any], who: Mapping[str, Any], *, work_scope: Optional[str] = None) -> Caller:
    """PC Home 으로 온 봇(`pc_home_forward._speaker`) - 허락은 이 PC 의 PC Home 연결에 주인이 그 봇에 정한 범위를 얹은 것이고, 물을지는 이 PC 의 등록부가 말한다."""
    from backend import pc_home_callers

    if not _on(conn):
        raise tasks.Forbidden(NOT_ENABLED_THERE)
    policy = {"id": who["id"], "kind": "personal", "personal_assistant": True, "created_at": conn.get("created_at"),
              **{key: who.get(key) for key in ("permission_tier", "full_access_expires_at", "full_access_scope", "assistant_access")}}
    return project_rule.in_charge(Caller(
        id=who["id"], name=_label(who.get("name"), who["id"]), conn=pc_home_callers.scoped_pc_connection(conn, who), policy=policy, remote=True, work_scope=work_scope,
        every_team=(connection_reach.is_open(conn) or bool(pa_confirmation.assistant_access(who))) and who.get("allowed_agents") is None, bot=who.get("bot")))


def _is_team(agent_id: str) -> bool:
    return agent_id.startswith(chat_engine_leads.TEAM_AGENT_PREFIX)


def _teams(caller: Caller) -> list[str]:
    """이 연결이 쓸 수 있는 팀의 id."""
    return [team for team in (caller.conn.get("allow") or {}).get("teams") or [] if isinstance(team, str)]


def _allowed(caller: Caller) -> list[str]:
    """이 연결이 스레드를 맡길 수 있는 에이전트와 팀(`squad--…`)의 id."""
    return [*chat_operate._allowed_agents(caller.conn), *map(team_agent_id, _teams(caller))]


def _for(caller: Caller, folder: Optional[str], *, own: bool, alone: bool) -> Caller:
    """이 폴더(이 PC 의 경로)의 일을 할 때의 호출자 - 맡은 프로젝트면 그 규칙(`project_managers.rule`)을 얹는다. `own` 은 이 비서가 여는(연) 스레드인가, `alone` 은 주인의 폴더를 건드리지 않는
    일(계획만이거나 제 worktree)인가다."""
    if not caller.charges or not folder:
        return caller
    scoped = project_rule.under(caller, _place(folder), own=own, alone=alone)
    # 명시한 Access 는 먼저 묻기도 그대로 지킨다. 프로젝트 담당자에게 준 예외로 바꾸지 않는다.
    return replace(scoped, policy=caller.policy) if pa_confirmation.assistant_access(caller.policy) else scoped


# ── 기록 ──────────────────────────────────────────────────────────────────────
def _dir() -> Path:
    return storage.root() / "inbox" / RECORDS


def _path(thread_id: str) -> Path:
    return _dir() / (hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:32] + ".json")


def _load(path: Path) -> dict[str, Any]:
    """스레드 하나의 기록. 없거나 깨졌으면 빈 기록이고, 지금 읽지 못하면 OSError 를 올린다(빈 기록으로 덮지 않는다)."""
    try:
        doc = json.loads(atomic_io._retrying(path.read_bytes).decode("utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return doc if isinstance(doc, dict) and isinstance(doc.get("callers"), dict) else {}


def _entry(doc: Mapping[str, Any], caller: Caller) -> Optional[dict[str, Any]]:
    entry = (doc.get("callers") or {}).get(caller.key)
    return entry if isinstance(entry, dict) and entry.get("since") == caller.since else None


def _read(caller: Caller, thread_id: str) -> Optional[dict[str, Any]]:
    return _entry(_load(_path(thread_id)), caller)


def _edit(caller: Caller, thread_id: str, change: Callable[[dict[str, Any]], T]) -> T:
    """이 호출자의 칸을 잠금 안에서 고친다."""
    path = _path(thread_id)
    with filelock.exclusive(_dir() / ".lock", timeout=LOCK_SECONDS):
        doc = _load(path) or {"schema": SCHEMA, "thread_id": thread_id, "callers": {}}
        entry = _entry(doc, caller) or {"id": caller.id, "since": caller.since, "connection": caller.conn["id"], "opened": None,
                                        "confirmed": None, "asks": {}}
        out = change(entry)
        for old in [key for key, ask in entry["asks"].items() if ask["state"] != "queued"][:max(0, len(entry["asks"]) - ASKS_KEPT)]:
            del entry["asks"][old]
        doc["callers"][caller.key] = entry
        atomic_io.write_json(path, doc)
    return out


def scratch(thread_id: str) -> bool:
    """비서가 프로젝트 없이 빈 폴더에 연 스레드인가. 기록을 읽지 못하면 그런 것으로 본다."""
    try:
        callers = _load(_path(thread_id)).get("callers") or {}
    except OSError:
        return True
    return any(isinstance(entry, dict) and isinstance(entry.get("opened"), dict) and not entry["opened"].get("folder") for entry in callers.values())


def _mine(caller: Caller) -> dict[str, dict[str, Any]]:
    """이 호출자의 칸이 있는 스레드들(새로 적힌 것부터)."""
    def written(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    out: dict[str, dict[str, Any]] = {}
    for path in sorted(_dir().glob("*.json"), key=written, reverse=True)[:MINE_MAX]:
        doc = _load(path)
        entry = _entry(doc, caller)
        if entry is not None and isinstance(doc.get("thread_id"), str):
            out[doc["thread_id"]] = entry
    return out


def _finish(caller: Caller, thread_id: str, request_id: str, state: str, reason: Optional[str] = None, **result: Any) -> None:
    """요청 하나를 닫는다 - 보낼 글은 더 두지 않는다."""
    def change(entry: dict[str, Any]) -> None:
        ask = entry["asks"][request_id]
        ask.pop("text", None)
        ask.update(state=state, at=chat_operate._iso(chat_operate._now()), **({"reason": reason} if reason else {}), **result)

    _edit(caller, thread_id, change)


def _queued(entry: Optional[Mapping[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """이 호출자의 요청 가운데 엔진이 아직 받지 못한 것(글을 쥐고 있다)."""
    return [(request_id, ask) for request_id, ask in (entry or {}).get("asks", {}).items() if ask["state"] == "queued"]


def _unborn(entry: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """이 호출자가 열려고 했지만 아직 엔진에 없는 스레드면 그 요청, 아니면 None."""
    opened = (entry or {}).get("opened")
    ask = entry["asks"].get(opened["request_id"]) if opened else None
    return ask if ask is not None and ask["state"] != "sent" else None


# ── 폴더 ──────────────────────────────────────────────────────────────────────
def _place(raw: Any) -> Optional[Path]:
    """해석한 폴더 - 이 PC 의 절대 경로가 아니면 None(UNC 는 열어 보지 않는다)."""
    if not isinstance(raw, str) or safepath.network_path(raw) or not Path(raw).is_absolute():
        return None
    try:
        return safepath._resolved(Path(raw))
    except (OSError, RuntimeError, ValueError):
        return None


class _Folders:
    """연결이 허락한 작업 폴더. 한 호출 안에서만 쓴다 - 같은 폴더를 두 번 해석하지 않는다."""

    def __init__(self, conn: Mapping[str, Any]) -> None:
        rows = [row for row in (conn.get("allow") or {}).get("workspace_roots") or [] if isinstance(row, dict) and isinstance(row.get("name"), str)]
        roots = [(row["name"], row["path"], place) for row in rows if (place := _place(row.get("path"))) is not None]
        self._roots = sorted(roots, key=lambda root: len(root[2].parts), reverse=True)      # 겹치면 더 안쪽 이름이 이긴다
        self._names: dict[str, Optional[str]] = {}

    def name(self, folder: Any) -> Optional[str]:
        """폴더를 연결의 이름(`name` · `name/하위 폴더`)으로. 허락한 폴더 밖이면 None."""
        if not isinstance(folder, str):
            return None
        if folder not in self._names:
            place = _place(folder)
            self._names[folder] = None if place is None else next(
                ("/".join((name, *place.relative_to(root).parts)) for name, _, root in self._roots if place == root or root in place.parents), None)
        return self._names[folder]

    def known(self) -> list[str]:
        """엔진에 스레드의 소속을 물을 폴더 - 뿌리와 그 안에 등록된 프로젝트의 클론이다."""
        from backend import projects

        try:
            clones = [clone.get("path") for project in projects.list_projects(include_hidden=True) for clone in project.get("clones") or []]
        except (projects.ProjectError, OSError):
            clones = []
        return list(dict.fromkeys([*(path for _, path, _ in self._roots), *(path for path in clones if self.name(path) is not None)]))[:128]


# ── 스레드 하나 ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Seat:
    """호출자가 볼 수 있는 스레드 하나. `row` 는 엔진의 스레드 줄, `folder` 는 연결의 폴더 이름(None 은 스크래치)이고 `path` 는 그 폴더, `doc` 은 엔진의 읽기 답이다."""
    row: dict[str, Any]
    folder: Optional[str]
    path: Optional[str]
    own: bool
    doc: dict[str, Any]

    @property
    def modes(self) -> tuple[str, str]:
        return str(self.row.get("runtimeMode")), str(self.row.get("interactionMode"))


def _find(caller: Caller, thread_id: str, entry: Optional[Mapping[str, Any]], *, after: Optional[int] = None) -> Seat:
    """이 호출자가 볼 수 있는 스레드 - 없거나 범위 밖이면 같은 404 다. `after` 를 주면 그 자리 다음의 말도 읽는다."""
    opened = (entry or {}).get("opened")
    folders = _Folders(caller.conn)
    row: dict[str, Any] = {}
    if opened:
        path = opened["folder"]
    else:
        row = _listed(thread_id, folders)
        path = row.get("projectPath") or row.get("workspacePath")
    folder = folders.name(path)
    if folder is None and (path or not opened):
        raise tasks.NotFound(NOT_FOUND)
    doc = (engine_threads.peek(thread_id, runs=TURNS) if after is None
           else engine_threads.messages(thread_id, after=after - 1, limit=PAGE, runs=TURNS))
    return Seat(row={**row, **doc["thread"]}, folder=folder, path=path, own=bool(opened), doc=doc)


def _listed(thread_id: str, folders: _Folders) -> dict[str, Any]:
    """다른 사람이 연 스레드의 껍데기 - 허락한 폴더의 것이고 Task 의 스레드 · 하위 에이전트가 아닌 것만. 없으면 빈 줄이다."""
    known = folders.known()
    if not known:
        return {}
    row = engine_threads.folder_thread(known, thread_id)
    if row is None:                       # 뿌리 안쪽의 등록하지 않은 프로젝트
        row = next((one for one in engine_threads.open_threads()["threads"] if one["threadId"] == thread_id), None)
    record = engine_threads.read_record(thread_id)
    return {} if row is None or (record and record["caller"]["kind"] == "task") else row


def _namer() -> Callable[[Any], str]:
    """엔진 instance 의 사람이 읽는 이름 - 특화 에이전트는 Nabla 의 이름이다."""
    engine_name = chat_engines.display_namer()
    ours = {chat_engine.instance_id(agent_id): row["name"] for agent_id, row in chat_engine.visible_agents().items()}
    return lambda instance: ours.get(instance) or engine_name(instance) or "An agent"


def _permission(row: Mapping[str, Any]) -> str:
    """스레드의 접근을 한 낱말로 - `ask` 는 고치거나 명령을 돌리기 전에 주인에게 묻는다."""
    if row.get("interactionMode") == "plan":
        return "plan"
    return {"approval-required": "ask", "auto-accept-edits": "edits"}.get(str(row.get("runtimeMode")), "full")


def _status(row: Mapping[str, Any], entry: Optional[Mapping[str, Any]]) -> str:
    """스레드의 상태 한 낱말. 이 호출자의 요청이 엔진을 기다리면 그것이 먼저다 - 봇이 앞 차례의 끝을 제 요청의 끝으로 읽지 않는다."""
    if _queued(entry):
        return "queued"
    if row.get("archived"):
        return "archived"
    if row.get("pendingRequest") or row.get("pendingRequestCount"):
        return "needs_owner"
    return "running" if engine_threads.turn_in_flight(row) else "idle"


def _shown(text: Any, folder: Any = None) -> str:
    """연결이 읽는 글 - 비밀과 로컬 경로를 가린다."""
    return redact.audit_text(text, data_root=storage.root(), workspace=folder) if isinstance(text, str) else ""


def _card(row: Mapping[str, Any], entry: Optional[Mapping[str, Any]], folder: Optional[str], own: bool, name: Callable[[Any], str]) -> dict[str, Any]:
    """목록과 읽기가 같이 쓰는 스레드의 머리."""
    project, working = row.get("projectPath"), row.get("workspacePath")
    apart = entry["opened"]["worktree"] if own and entry else bool(project and working) and project != working
    return {"thread_id": row["threadId"], "title": _shown(row.get("title"), working), "status": _status(row, entry),
            "agent": name(row.get("instanceId")), "model": row.get("model"), "workspace": folder, **({"worktree": True} if apart else {}),
            "permission": _permission(row),
            "opened_by": "you" if own else _opener(row),
            "last_activity_at": row.get("lastActivityAt") or row.get("updatedAt")}


def _opener(row: Mapping[str, Any]) -> str:
    """이 호출자가 열지 않은 스레드를 누가 열었나. 다른 비서가 연 스레드는 엔진에 주인의 것으로 서므로 우리 기록이 먼저 말한다."""
    if any(isinstance(other, dict) and other.get("opened") for other in _load(_path(row["threadId"])).get("callers", {}).values()):
        return "agent"
    return {"user": "owner", "agent": "agent"}.get(str(row.get("createdBy")), "nabla")


def _requests(entry: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """이 호출자의 요청들 - 끝나지 않은 것은 모두, 닫힌 것은 최근 몇 개."""
    rows = [{"request_id": request_id, "status": ask["state"], "at": ask["at"], **({"reason": ask["reason"]} if ask.get("reason") else {})}
            for request_id, ask in (entry or {}).get("asks", {}).items()]
    return [*[row for row in rows if row["status"] == "queued"], *[row for row in rows if row["status"] != "queued"][-REQUESTS_SHOWN:]]


def _failure_reason(run: dict[str, Any], folder: Any) -> str:
    """엔진이 알려 준 까닭에서 비밀과 경로, 계정 메일을 먼저 가리고 줄인다."""
    shown = _PROBLEM_EMAIL.sub("<email>", _shown(problem_of(run), folder))
    problem, cut = cut_at_token(shown.strip(), PROBLEM_CHARS)
    if not problem:
        return TURN_FAILED
    return f"{problem.rstrip()}{'…' if cut else ''}\nTell the owner. Once the issue is resolved, use thread_send to continue."


def _turns(doc: Mapping[str, Any], folder: Any) -> list[dict[str, Any]]:
    """최근 차례를 먼저 돈 것부터 싣는다. 실패한 차례에는 까닭과 다음에 할 일을 함께 보인다."""
    asked = {ask.get("runId") for ask in doc.get("pendingRequests") or [] if isinstance(ask, dict)}
    return [{"turn": run.get("ordinal"),
             "status": "needs_owner" if run.get("runId") in asked else engine_threads._TASK_ENDS.get(run.get("status"), "running"),
             "started_at": run.get("startedAt"), "finished_at": run.get("completedAt"), "answer": _shown(run.get("finalText"), folder),
             **({"truncated": True} if run.get("finalTextTruncated") else {}),
             **({"reason": _failure_reason(run, folder)} if run.get("status") == "failed" else
                {"reason": TURN_UNDONE} if run.get("status") == "rolled_back" else {})}
            for run in reversed(doc["runs"]) if isinstance(run, dict)]


def _said(items: list[Any], entry: Optional[Mapping[str, Any]], folder: Any) -> list[dict[str, Any]]:
    """대화 한 쪽. 다른 에이전트의 말은 엔진이 씌운 틀을 벗기고 그 말만 싣는다."""
    mine = {engine_threads.network_message_id(ask["mail"]) for ask in (entry or {}).get("asks", {}).values()}
    out = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            continue
        text, by = item["text"], item.get("createdBy")
        if item.get("type") != "user_message":
            who = "agent"
        elif by == "agent":
            who = "you" if item.get("messageId") in mine else "another_agent"
            framed = _FRAME.match(text)
            text = framed[2] if framed else text
        else:
            who = "owner" if by == "user" else "nabla"
        out.append({"from": who, "text": _shown(text, folder), **({"truncated": True} if item.get("textTruncated") else {})})
    return out


def _unborn_view(thread_id: str, entry: Mapping[str, Any], ask: Mapping[str, Any]) -> dict[str, Any]:
    opened = entry["opened"]
    return {"thread_id": thread_id, "title": opened["title"], "status": ask["state"],
            "agent": opened["agent_name"], "model": opened["model"], "workspace": opened["workspace"],
            **({"worktree": True} if opened["worktree"] else {}), "permission": opened["permission"], "opened_by": "you",
            "last_activity_at": ask["at"]}


def _view(caller: Caller, thread_id: str, *, after: Optional[int] = None) -> dict[str, Any]:
    entry = _read(caller, thread_id)
    unborn = _unborn(entry)
    effort = ((entry or {}).get("opened") or {}).get("effort")
    if unborn is not None:
        view = _unborn_view(thread_id, entry, unborn)
        turns, extra = [], {} if after is None else {"messages": [], "next_after": after, "has_more": False}
    else:
        seat = _find(caller, thread_id, entry, after=after)
        folder = seat.row.get("workspacePath")
        view = _card(seat.row, entry, seat.folder, seat.own, _namer())
        turns, extra, effort = _turns(seat.doc, folder), {}, seat.row.get("effort") or effort
        if view["status"] == "needs_owner":
            extra["owner_must_answer"] = [_shown(ask.get("title"), folder) for ask in seat.doc.get("pendingRequests") or [] if isinstance(ask, dict)]
        if after is not None:
            position = seat.doc.get("nextPosition")
            extra.update(messages=_said(seat.doc["items"], entry, folder), has_more=seat.doc.get("hasMore") is True,
                         next_after=position + 1 if isinstance(position, int) and seat.doc["items"] else after)
    view = {**view, "requests": _requests(entry), "turns": turns, **extra, "poll_after_seconds": POLL_AFTER.get(view["status"], 0), "note": NOTE}
    return pa_confirmation.stamp_execution(view, {"execution": {"agent": view["agent"], "model": view["model"], "effort": effort}},
                                           caller=caller.policy)


# ── 요청 ──────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Plan:
    """열기의 조건 - 지금의 허락으로 잰 것이다."""
    target: engine_threads.Target
    folder: Optional[str]
    worktree: bool
    model: Optional[str]
    effort: Optional[str]
    modes: tuple[str, str]


def _targets(agent_ids: list[str]) -> dict[str, tuple[Optional[engine_threads.Target], Optional[dict[str, str]]]]:
    """에이전트마다 엔진 대상, 아니면 지금 돌 수 없는 까닭. 앱이 막 떠 로그인을 아직 확인하지 못한 에이전트는 그 첫 확인을 한 번 잠깐 기다린다."""
    found = {agent_id: engine_threads.target_for(agent_id) for agent_id in agent_ids}
    pending = [agent_id for agent_id, (_, refusal) in found.items() if _unchecked(refusal)]
    if pending:
        chat_engines.settle_first_checks()
        found.update({agent_id: engine_threads.target_for(agent_id) for agent_id in pending})
    return found


def _unchecked(refusal: Optional[Mapping[str, str]]) -> bool:
    return refusal is not None and refusal["code"] == "account_unverified"


def _plan(caller: Caller, want: Mapping[str, Any], folder: Optional[str]) -> Plan:
    agent_id, permission = want["agent_id"], want["permission"]
    team = _is_team(agent_id)
    if agent_id not in _allowed(caller) or not (team or chat_operate._agent_doc(agent_id)):
        raise tasks.Forbidden(team_not_allowed(caller) if team else agent_not_allowed(caller, agent_id=agent_id))
    if tasks._RANK[permission] > chat_operate._cap_rank(caller.conn):
        raise tasks.Forbidden(chat_operate.permission_refused(_caller_conn(caller), permission=permission, remote=caller.remote))
    target, refusal = _targets([agent_id])[agent_id]
    if target is None:
        raise tasks.StartRefused(503, SIGN_IN_PENDING) if _unchecked(refusal) else tasks.Conflict(refusal["message"])
    modes = engine_threads.modes_for(permission)
    if permission == "edits" and pa_confirmation.assistant_access(caller.policy):
        # 기본 에이전트는 명령마다 멈추지 않는다. 저장한 에이전트와 팀 리더의 상한, 명시한 계획 전용 요청은 그대로다.
        if target.kind == "basic":
            modes = engine_threads.modes_for("full")
        elif target.ceiling == "approval-required":
            modes = engine_threads.modes_for("plan")
        elif target.ceiling:
            modes = (target.ceiling, "default")
    if target.ceiling is not None and engine_threads.above(modes, (target.ceiling, "default")):
        raise tasks.Forbidden(f"{target.name} may not edit files. Use permission plan")
    model, effort = want["model"], want["effort"]
    if target.kind == "basic":
        problem = task_conditions.pick_problem(agent_id, {"model": model, "effort": effort})
        if problem:
            raise tasks.Invalid(problem.replace("list_agents", "thread_agents"))
        model, effort = target.pick(model, effort)
    elif (model or target.model) != target.model or (effort or target.effort) != target.effort:
        raise tasks.Invalid(OWN_MODEL_ONLY)
    worktree = permission == "edits" if want["worktree"] is None else want["worktree"]
    if worktree and (folder is None or not _in_git(folder)):
        if want["worktree"]:
            raise tasks.Invalid(NOT_GIT)
        worktree = False
    return Plan(target=target, folder=folder, model=model, effort=effort, worktree=worktree, modes=modes)


def _in_git(folder: str) -> bool:
    """새 worktree 를 세울 수 있는 폴더인가. 저장소인데 지금 읽지 못했으면 "아니다" 가 아니라 503 이다 - 새 worktree 에서 할 일이 주인의 폴더에서 돌지 않는다."""
    from backend import projects

    takes = projects.takes_worktree(folder)
    if takes is None:
        raise tasks.StartRefused(503, GIT_UNREADABLE)
    return takes


def _digest(act: str, text: str, want: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps([act, text, dict(want)], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _text(value: Any) -> str:
    """사람이 본 글이 에이전트가 읽는 글이다 - 사람에게 보이지 않는 글자를 먼저 걷는다."""
    return chat_operate._message(text_clean.strip(value)[0])


def _seen(caller: Caller, thread_id: str, request_id: str, digest: str) -> bool:
    """같은 요청을 이미 받았는가. 같은 request_id 의 다른 요청은 409 다."""
    ask = ((_read(caller, thread_id) or {}).get("asks") or {}).get(request_id)
    if ask is not None and ask["digest"] != digest:
        raise tasks.Conflict(chat_operate.REQUEST_REUSED)
    return ask is not None


def _ready(caller: Caller) -> None:
    if not engine_threads.configured():
        raise tasks.Conflict(pc_home.NOT_PAIRED if caller.conn.get("tenant") else NOT_SET_UP)


_BURSTS: dict[str, deque[float]] = {}
_BURST_LOCK = threading.Lock()


def _room(caller: Caller) -> None:
    """새 요청 하나의 자리가 있는가. 확인 번호(D755)는 한 번만 쓸 수 있으므로 그것을 쓰기 전에 잰다."""
    moment = time.monotonic()
    with _BURST_LOCK:
        recent = _BURSTS.setdefault(caller.key, deque())
        while recent and moment - recent[0] > BURST_SECONDS:
            recent.popleft()
        if len(recent) >= BURST:
            raise tasks.TooManyRequests(TOO_FAST)
        recent.append(moment)


def _crowded(caller: Caller) -> None:
    """이 호출자가 연 스레드 가운데 지금 도는 것의 상한."""
    ours = [thread_id for thread_id, entry in _mine(caller).items() if entry["opened"] and _unborn(entry) is None][:engine_threads.BATCH]
    rows = engine_threads.statuses(ours)["threads"].values() if len(ours) >= RUNNING_MAX else ()
    if sum(1 for row in rows if engine_threads.turn_in_flight(row)) >= RUNNING_MAX:
        raise tasks.TooManyRequests(TOO_MANY_RUNNING)


def start(caller: Caller, body: Any) -> dict[str, Any]:
    """`thread_start` — 새 코딩 스레드와 첫 말. 사람이 비서의 물음에 답했으면 곧바로 연다. 같은 request_id 의 같은 요청은 같은 스레드다."""
    body = chat_operate._only(body, ("request_id", "agent_id", "team_id", "message", "workspace", "permission", "worktree", "model", "effort", "title",
                                     "confirmation_id", "human_confirmed"), ("request_id", "message"))
    request_id, text = chat_operate._request_id(body["request_id"]), _text(body["message"])
    if (body.get("agent_id") is None) == (body.get("team_id") is None):
        raise tasks.Invalid(ONE_OF)
    if body.get("worktree") not in (None, True, False):
        raise tasks.Invalid("worktree must be true or false")
    if body.get("permission") not in (None, *tasks.PERMISSIONS):
        raise tasks.Invalid(chat_operate.PERMISSION_HINT)
    for key in ("agent_id", "team_id", "model", "effort", "title"):
        if body.get(key) is not None and (not isinstance(body[key], str) or not body[key].strip() or len(body[key]) > engine_threads.TITLE_MAX):
            raise tasks.Invalid(f"{key} must be a short text that is not empty")
    team = body.get("team_id")
    want = {"agent_id": body.get("agent_id") or (team if team.startswith(READY) else team_agent_id(team)), "workspace": tasks.parse_workspace_ref(body.get("workspace")),
            "permission": body.get("permission") or ("edits" if pa_confirmation.assistant_access(caller.policy) else chat_operate.DEFAULT_PERMISSION),
            "worktree": body.get("worktree"),
            "model": body.get("model"), "effort": body.get("effort"),
            "title": text_clean.one_line(body.get("title") or text.splitlines()[0], TITLE_CHARS) or engine_threads.DEFAULT_TITLE}
    thread_id = engine_threads.derived_uuid(f"assistant:{caller.key}:{caller.since}:{request_id}:thread")
    digest = _digest("start", text, want)
    if _seen(caller, thread_id, request_id, digest):
        return {**get(caller, thread_id), "created": False}
    _ready(caller)
    folder = tasks.resolve_workspace(caller.conn, want["workspace"], caller=_caller_conn(caller), remote=caller.remote)
    if folder is not None and not os.path.isdir(folder):         # 이름을 잘못 적은 폴더다 - 열 수 없는 스레드를 사람에게 묻지 않는다
        raise tasks.Invalid(NO_FOLDER)
    if want["agent_id"].startswith(READY):
        caller, want = _ready_made(caller, want, folder)
    plan = _plan(caller, want, folder)
    caller = _for(caller, folder, own=True, alone=_alone(want, plan.worktree))
    verdict = engine_threads.resolve_targets([plan.target.body])[0]
    if verdict["refusal"]:
        raise tasks.Conflict(verdict["refusal"]["message"])
    _crowded(caller)
    _room(caller)
    model, titled = plan.model or verdict["model"], bool(body.get("title"))
    execution = pa_confirmation.format_execution({"agent": team or want["agent_id"], "model": model, "effort": plan.effort})
    access = _permission({"runtimeMode": plan.modes[0], "interactionMode": plan.modes[1]})
    answer = pa_confirmation.enforce_pa_gate(
        caller.policy, tool="thread_start", args_for_hash={**want, "message": text, "worktree": plan.worktree, "modes": list(plan.modes)}, execution=execution,
        confirmation_id=body.get("confirmation_id"), agent_id=want["agent_id"], workspace_ref=want["workspace"], request_id=request_id,
        question=pa_questions.thread(want["title"] if titled else None, text, _who(_is_team(want["agent_id"]), plan.target.name, execution),
                                     want["workspace"],
                                     "worktree" if access == "edits" and plan.worktree else access))
    # `asked` 는 비서가 적은 그대로다 - 제 모델이 없는 에이전트에 엔진이 고른 모델을 비서가 고른 것으로 다시 재지 않는다(`_hand_over`)
    opened = {**want, "modes": list(plan.modes), "request_id": request_id, "agent_name": plan.target.name, "folder": plan.folder, "worktree": plan.worktree,
              "model": model, "effort": plan.effort, "asked": {"model": want["model"], "effort": want["effort"]}, "titled": titled}
    created = _submit(caller, thread_id, request_id, act="start", digest=digest, text=text, opened=opened, answered=answer["mode"],
                      confirmed=_yes(caller, verdict["instanceId"], model, plan.effort, plan.modes))
    return {**get(caller, thread_id), "created": created}


def _alone(want: Mapping[str, Any], worktree: bool) -> bool:
    return want["permission"] == "plan" or worktree


def _ready_made(caller: Caller, want: dict[str, Any], folder: Optional[str]) -> tuple[Caller, dict[str, Any]]:
    """아직 더하지 않은 준비된 팀(D812)에게 여는 스레드 - 맡아서 일하는 프로젝트에서 팀을 모두 쓰는 비서면 그 팀을 더하고 진짜 팀으로 바꾼다. 사람이 이 프로젝트를 맡길 때 그 팀들을
    쓴다는 말에 이미 답했다."""
    from backend.ready_teams import add

    charge = project_rule.at(caller, _place(folder))
    if charge is None or not charge.works:
        raise tasks.Forbidden(TEAM_NOT_ALLOWED)
    if not caller.every_team:
        raise tasks.Forbidden(team_not_allowed(caller))
    try:
        team = add.add(want["agent_id"][len(READY):])["team"]
    except add.ReadyTeamError as exc:
        raise (tasks.NotFound if exc.status == 404 else tasks.Conflict)(str(exc)) from None
    except TimeoutError:
        raise tasks.StartRefused(503, BEING_EDITED) from None
    allow = {**caller.conn["allow"], "teams": list(dict.fromkeys([*_teams(caller), team]))}
    return replace(caller, conn={**caller.conn, "allow": allow}), {**want, "agent_id": team_agent_id(team)}


def _who(team: bool, name: str, execution: Mapping[str, Any]) -> str | pa_questions.Words:
    """물음에 적는 상대 - 에이전트는 모델과 강도까지, 팀은 이름이다(멤버마다 모델이 다르다)."""
    return pa_questions.team(name) if team else pa_questions.picked(name, execution)


def send(caller: Caller, thread_id: Any, body: Any) -> dict[str, Any]:
    """`thread_send` — 스레드에 말 하나. 쉬는 스레드는 차례를 시작하고 도는 스레드는 지금 차례에서 읽거나 다음 차례로 기다린다."""
    body = chat_operate._only(body, ("request_id", "message", "confirmation_id", "human_confirmed"), ("request_id", "message"))
    if assistant_work.addressed(thread_id):
        return assistant_work.reply(caller, thread_id, body["message"], chat_operate._request_id(body["request_id"]))
    if channel_calls.addressed(thread_id):
        return channel_calls.reply(caller.key, thread_id, message=body["message"], request_id=chat_operate._request_id(body["request_id"]), bot=(caller.bot or {}).get("id"))
    thread_id = _thread_id(thread_id)
    request_id, text = chat_operate._request_id(body["request_id"]), _text(body["message"])
    digest = _digest("send", text, {})
    if _seen(caller, thread_id, request_id, digest):
        return {**get(caller, thread_id), "created": False}
    _ready(caller)
    entry = sync(caller, thread_id)
    if _unborn(entry) is not None:
        raise tasks.Conflict(NOT_STARTED)
    seat = _find(caller, thread_id, entry)
    if seat.row.get("archived"):
        raise tasks.Conflict(ARCHIVED)
    instance, model, effort = seat.row.get("instanceId"), seat.row.get("model"), _effort(entry, seat)
    agent_id = _agent_of(caller, instance)
    caller = _for(caller, seat.path, own=seat.own, alone=_apart(entry, seat))
    _room(caller)
    answered = "confirmed"
    if project_rule.held(caller) or not _agreed(caller, entry, seat):
        execution = pa_confirmation.format_execution({"agent": agent_id, "model": model, "effort": effort})
        title = text_clean.one_line(_shown(seat.row.get("title"), seat.row.get("workspacePath")), TITLE_CHARS) or engine_threads.DEFAULT_TITLE
        answered = pa_confirmation.enforce_pa_gate(
            caller.policy, tool="thread_send", args_for_hash={"thread_id": thread_id, "message": text, "modes": list(seat.modes)},
            execution=execution, confirmation_id=body.get("confirmation_id"), agent_id=agent_id, workspace_ref=seat.folder, request_id=request_id,
            question=pa_questions.thread_message(title, text, _who(_is_team(agent_id), _namer()(instance), execution), seat.folder,
                                                 _permission(seat.row)),
            always=_outside(caller, seat))["mode"]
    created = _submit(caller, thread_id, request_id, act="send", digest=digest, text=text, opened=None, answered=answered,
                      confirmed=_yes(caller, instance, model, effort, seat.modes))
    return {**get(caller, thread_id), "created": created}


def _thread_id(value: Any) -> str:
    try:
        return engine_threads.engine_id(value)
    except EngineError:
        raise tasks.NotFound(NOT_FOUND) from None


def _limit(caller: Caller) -> str:
    """연결의 권한 상한 낱말."""
    return (caller.conn.get("allow") or {}).get("max_permission") or chat_operate.DEFAULT_PERMISSION


def edits(caller: Caller) -> bool:
    """이 연결의 스레드가 파일을 고칠 수 있는가."""
    return _limit(caller) == "edits"


def _outside(caller: Caller, seat: Seat) -> bool:
    """스레드의 접근이 연결의 상한보다 넓은가."""
    if edits(caller) and pa_confirmation.assistant_access(caller.policy):
        return False
    return engine_threads.above(seat.modes, engine_threads.modes_for(_limit(caller)))


def _apart(entry: Optional[Mapping[str, Any]], seat: Seat) -> bool:
    """이 비서가 연 스레드가 주인의 폴더를 건드리지 않는가 - 계획만 하거나 제 worktree 에서 고친다."""
    return _permission(seat.row) == "plan" or bool(((entry or {}).get("opened") or {}).get("worktree"))


def _effort(entry: Optional[Mapping[str, Any]], seat: Seat) -> Optional[str]:
    return seat.row.get("effort") or ((entry or {}).get("opened") or {}).get("effort")


def _yes(caller: Caller, instance: Any, model: Any, effort: Any, modes: tuple[str, str]) -> dict[str, Any]:
    """사람의 답이 무엇에 대한 것이었나 - 이어 보내는 말을 다시 물을지를 이것으로 잰다(`_agreed`)."""
    return {"instance": instance, "model": model, "effort": effort, "modes": list(modes), "limit": _limit(caller)}


def _agreed(caller: Caller, entry: Optional[Mapping[str, Any]], seat: Seat) -> bool:
    """사람이 이 스레드에 이미 답했고, 그 뒤로 에이전트 · 모델 · 강도가 그대로이고, 스레드의 접근이 넓어지지도 연결의 상한이 그 접근 아래로 내려가지도 않았는가."""
    yes = (entry or {}).get("confirmed")
    if not isinstance(yes, dict) or (yes["instance"], yes["model"], yes["effort"]) != (seat.row.get("instanceId"), seat.row.get("model"), _effort(entry, seat)):
        return False
    return not engine_threads.above(seat.modes, tuple(yes["modes"])) and (not _outside(caller, seat) or yes["limit"] == _limit(caller))


def _agent_of(caller: Caller, instance: Any) -> str:
    """스레드를 돌리는 에이전트의 로스터 id(팀은 `squad--…`). 이 연결이 쓸 수 있는 에이전트가 아니면 403 이다 - 사람이 답해도 연결의 범위는 넓어지지 않는다. 특화 에이전트와 팀은 제 이름의 instance 에서
    돌고, 기본 에이전트의 instance 는 엔진에 묻는다."""
    named = next((one for one in _allowed(caller) if chat_engine.instance_id(one) == instance), None)
    targets = _targets([named] if named else chat_operate._allowed_agents(caller.conn))
    if named and targets[named][0] is not None:
        return named
    asked = [(agent_id, target) for agent_id, (target, _) in targets.items() if target is not None and target.kind == "basic"]
    for (agent_id, _), got in zip(asked, engine_threads.resolve_targets([target.body for _, target in asked])):
        if instance and got["instanceId"] == instance:
            return agent_id
    if any(_unchecked(refusal) for _, refusal in targets.values()):
        raise tasks.StartRefused(503, SIGN_IN_PENDING)
    raise tasks.Forbidden(agent_not_usable(caller))


def _submit(caller: Caller, thread_id: str, request_id: str, *, act: str, digest: str, text: str, opened: Optional[dict[str, Any]],
            answered: str, confirmed: dict[str, Any]) -> bool:
    """사람이 답한 요청을 적고 곧바로 엔진에 넣는다. 엔진이 지금 받지 못하면 요청은 남아 `sync` 가 다시 넣는다. 같은 요청이 먼저 적혀 있었으면 거짓이다."""
    ask: dict[str, Any] = {"act": act, "mail": network_mail.new_id(), "digest": digest, "text": text, "state": "queued", "answered": answered,
                           "at": chat_operate._iso(chat_operate._now())}

    def change(entry: dict[str, Any]) -> bool:
        first = entry["asks"].get(request_id)
        if first is not None:                                    # 같은 request_id 가 동시에 왔다 - 먼저 적힌 것이 이기고, 다른 요청이면 409 다
            if first["digest"] != digest:
                raise tasks.Conflict(chat_operate.REQUEST_REUSED)
            return False
        entry["asks"][request_id] = ask
        if answered == "confirmed":                              # 묻지 않고 연 스레드는 주인이 멈추거나 거두면 한 번 묻는다
            entry["confirmed"] = confirmed
        entry["opened"] = opened or entry["opened"]
        return True

    created = _edit(caller, thread_id, change)
    try:
        _run(caller, thread_id, request_id)
    except tasks.TaskError as exc:
        if exc.status < 500:
            raise
        raise tasks.StartRefused(503, f"{exc} with the same request_id") from None
    return created


_RUNNING = [threading.Lock() for _ in range(64)]


def _run(caller: Caller, thread_id: str, request_id: str) -> None:
    """요청 하나를 엔진에 넣는다. 엔진이 지금 받지 못하면 요청은 그대로 남고(503), 받지 않겠다고 하면 닫힌다."""
    with _RUNNING[int(_path(thread_id).stem[:2], 16) % len(_RUNNING)]:
        entry = _read(caller, thread_id) or {"asks": {}}
        ask = entry["asks"].get(request_id)
        if ask is None or ask["state"] != "queued":
            return
        try:
            done = _hand_over(caller, thread_id, entry, ask)
        except EngineError as exc:
            refused = _refused(exc)
            if refused.status < 500:
                _finish(caller, thread_id, request_id, "failed", str(refused))
            raise refused from None
        except tasks.TaskError as exc:              # 그새 주인이 폴더 · 에이전트 · 권한을 거뒀다. 503 이면 요청은 남는다
            if exc.status < 500:
                _finish(caller, thread_id, request_id, "failed", str(exc))
            raise
        _finish(caller, thread_id, request_id, "sent", run=done["runId"], delivery=done["delivery"])
    detail = {"thread": thread_id, "delivery": done["delivery"], "run": done["runId"], "answered": ask["answered"]}
    kind, summary = (("assistant_thread_started", "A connection opened a coding thread") if ask["act"] == "start"
                     else ("assistant_thread_message", "A connection's message reached a coding thread"))
    audit.record(kind, summary, data_root=storage.root(), actor={"type": "connection", "id": caller.id}, detail=detail, connection=caller.id)


def _unasked(caller: Caller, tool: str, agent_id: str, folder: Optional[str]) -> bool:
    return pa_confirmation.effective_permission_tier(caller.policy, tool=tool, agent_id=agent_id, workspace_ref=folder) == pa_confirmation.DONT_ASK


def _hand_over(caller: Caller, thread_id: str, entry: Mapping[str, Any], ask: Mapping[str, Any]) -> dict[str, Any]:
    """요청 하나를 엔진에 넣는다. 허락과 답은 지금 다시 잰다 - 엔진을 기다린 동안(30분까지) 주인이 바꾼 것 위로 앞의 답이 지나가지 않는다."""
    agreed = ask["answered"] == "confirmed"
    if ask["act"] == "start":
        want = entry["opened"]
        folder = tasks.resolve_workspace(caller.conn, want["workspace"], caller=_caller_conn(caller), remote=caller.remote)
        plan = _plan(caller, {**want, **want["asked"]}, folder)
        caller = _for(caller, folder, own=True, alone=_alone(want, plan.worktree))
        if ((plan.model or want["model"], plan.effort) != (want["model"], want["effort"])
                or not (agreed or _unasked(caller, "thread_start", want["agent_id"], want["workspace"]))):
            raise tasks.Conflict(CHANGED)
        modes = plan.modes
        if list(modes) != want.get("modes", list(engine_threads.modes_for(want["permission"]))):
            raise tasks.Conflict(CHANGED)
        place = {"path": plan.folder, "strategy": "worktree" if plan.worktree else "root"} if plan.folder else {"scratch": True}
        made = engine_threads.person_thread(
            thread_id=thread_id, command=_command(thread_id, "create", want["request_id"]), message_id=None, target=plan.target,
            workspace=engine_threads.check_workspace(place), title=want["title"], runtime_mode=modes[0], interaction_mode=modes[1], text=None,
            model=plan.model, effort=plan.effort, keep_title=want["titled"],
            opening=engine_threads.agent_opening(text=ask["text"], source=_source(caller, modes), mail_id=ask["mail"]))
        return {"runId": made["runId"], "delivery": "started"}
    seat = _find(caller, thread_id, entry)
    if seat.row.get("archived"):
        raise tasks.Conflict(ARCHIVED)
    agent_id = _agent_of(caller, seat.row.get("instanceId"))
    caller = _for(caller, seat.path, own=seat.own, alone=_apart(entry, seat))
    if not (_agreed(caller, entry, seat) if agreed else not _outside(caller, seat) and _unasked(caller, "thread_send", agent_id, seat.folder)):
        raise tasks.Conflict(CHANGED)
    return engine_threads.agent_message(thread_id, text=ask["text"], source=_source(caller, seat.modes), mail_id=ask["mail"])


def _source(caller: Caller, modes: tuple[str, str]) -> dict[str, Any]:
    """엔진이 아는 이 비서. 상한은 이미 쟀거나 사람이 이 스레드에 답했다 - 받는 스레드의 모드로 말한다."""
    return {"address": f"pa:{caller.id}", "name": caller.name, "runtimeMode": modes[0], "interactionMode": modes[1]}


def _command(thread_id: str, action: str, key: str) -> str:
    return engine_threads.workspace_command_id("assistant", thread_id, action, key)


def _refused(exc: EngineError) -> tasks.TaskError:
    """엔진의 실패를 봇이 읽을 문장으로. 503 은 시간이 지나면 풀리는 것이다."""
    if exc.code == "engine_not_configured":
        return tasks.Conflict(NOT_SET_UP)
    if exc.status == 404:
        return tasks.NotFound(NOT_FOUND)
    if exc.code == "workspace_unusable":                          # 엔진의 상태는 422 라 문장이 비서에게 가지 않고(`task_delegation._detail`), 그 문장에는 경로가 있다
        return tasks.Conflict(FOLDER_UNUSABLE)
    if exc.status >= 500 or exc.code in LATER:
        return tasks.StartRefused(503, f"{exc.message.rstrip('.')}. Try again in a moment")
    return tasks.StartRefused(exc.status, exc.message)


def sync(caller: Caller, thread_id: str) -> Optional[dict[str, Any]]:
    """엔진이 꺼져 있어 남은 요청을 지금 넣어 보고, 이 호출자의 칸을 돌려준다. 오래 남은 요청은 닫는다."""
    for request_id, ask in _queued(_read(caller, thread_id)):
        asked = chat_operate._parse(ask["at"])
        if asked is None or chat_operate._now() - asked > QUEUED_TTL:
            _finish(caller, thread_id, request_id, "expired")
            continue
        try:
            _run(caller, thread_id, request_id)
        except tasks.TaskError:
            pass                          # 까닭은 요청에 적혔거나, 엔진이 돌아오면 다시 넣는다
    return _read(caller, thread_id)


# ── 도구의 본체 ───────────────────────────────────────────────────────────────
@read_scope.scoped
def options(caller: Caller) -> dict[str, Any]:
    """`thread_agents` — 스레드를 열 수 있는 에이전트와 모델 · 강도, 작업 폴더 이름, 권한 상한, 한도. 지금 돌 수 없는 에이전트는 까닭과 함께 온다."""
    _ready(caller)
    rows: list[dict[str, Any]] = []
    asked: list[tuple[dict[str, Any], engine_threads.Target]] = []
    allowed = chat_operate._allowed_agents(caller.conn)
    targets = _targets(allowed)
    for agent_id in allowed:
        doc = chat_operate._agent_doc(agent_id)
        if doc is None:
            continue
        row = {"agent_id": agent_id, "name": str(doc.get("name") or agent_id)[:120], "description": str(doc.get("description") or "")[:300]}
        rows.append(row)
        target, refusal = targets[agent_id]
        if target is None:
            row["unavailable"] = SIGN_IN_PENDING if _unchecked(refusal) else refusal["message"]
        else:
            asked.append((row, target))
    try:
        verdicts = engine_threads.resolve_targets([target.body for _, target in asked])
    except EngineError as exc:
        verdicts = [{"refusal": {"message": exc.message}}] * len(asked)
    for (row, target), verdict in zip(asked, verdicts):
        if verdict["refusal"]:
            row["unavailable"] = verdict["refusal"]["message"]
            continue
        row["default_model"] = target.model or verdict["model"]
        if target.kind == "basic":
            row["models"] = task_conditions.model_options(row["agent_id"])[0][:30]
        else:
            row["models"] = [{"model": row["default_model"], "efforts": [target.effort] if target.effort else []}]
    asks = not (pa_confirmation.is_auto_mode(caller.policy) and pa_confirmation.covers_all_work(caller.policy))
    cap = chat_operate._cap_rank(caller.conn)
    return {"agents": rows,
            "teams": _team_rows(caller),
            "workspaces": [row["name"] for row in (caller.conn.get("allow") or {}).get("workspace_roots") or [] if isinstance(row, dict) and row.get("name")],
            "permissions": [word for word in tasks.PERMISSIONS if tasks._RANK[word] <= cap],
            "permission_tier": pa_confirmation.ASK_FIRST if asks else pa_confirmation.DONT_ASK,
            "approval": ("You ask your person in your own chat before a new thread, and before your first message to a thread you did not "
                         "start. The tool gives you the question. After their yes it starts at once." if asks else
                         "Threads and messages inside this connection's limits start at once. Only a thread with more access than those limits "
                         "needs a question to your person first."),
            "limits": {"working_threads": RUNNING_MAX, "message_chars": chat_operate.TEXT_CHARS},
            "note": "Start a thread with thread_start, or message one from thread_list with thread_send. Then follow it with thread_get."}


@read_scope.scoped
def _team_rows(caller: Caller) -> list[dict[str, Any]]:
    """스레드를 맡길 수 있는 팀들. 맡은 프로젝트가 있는 비서에게는 아직 더하지 않은 준비된 팀(D812)도 온다 - 처음 쓸 때 Nabla 가 더한다(`_ready_made`)."""
    from backend.ready_teams import shelf

    rows = []
    for team in _teams(caller):
        doc = chat_engine_teams._team_doc(team)
        if doc is None:
            continue
        meta, (target, refusal) = doc.get("meta") or {}, engine_threads.target_for(team_agent_id(team))
        rows.append({"team_id": team, "name": _shown(meta.get("name") or team)[:120], "description": _shown(meta.get("description"))[:300],
                     **({"unavailable": SIGN_IN_PENDING if _unchecked(refusal) else refusal["message"]} if target is None else {})})
    waiting = shelf.waiting() if caller.every_team and any(charge.works for charge in caller.charges) else []
    return [*rows, *({"team_id": READY + team.id, "name": _shown(team.name), "description": _shown(team.line), "ready_made": True} for team in waiting)]


def listing(caller: Caller, *, status: Any = None, limit: Any = None) -> dict[str, Any]:
    """`thread_list` — 이 호출자가 볼 수 있는 열린 스레드(최근에 움직인 것부터)와, 엔진을 기다리는 새 스레드."""
    wanted = [word for word in status.split(",") if word] if isinstance(status, str) else []
    if not set(wanted) <= set(STATUSES):
        raise tasks.Invalid("status is a comma-separated list of " + ", ".join(STATUSES))
    try:
        count = chat_operate.LIST_DEFAULT if limit in (None, "") else int(limit)
    except (TypeError, ValueError):
        count = 0
    if not 1 <= count <= chat_operate.LIST_MAX:
        raise tasks.Invalid(f"limit must be a number from 1 to {chat_operate.LIST_MAX}")
    _ready(caller)
    rows, truncated = open_rows(caller)
    rows = [row for row in rows if not wanted or row["status"] in wanted]
    return {"threads": rows[:count], "total": len(rows), "truncated": truncated or len(rows) > count, "note": NOTE}


def open_rows(caller: Caller, charge: Optional[project_rule.Charge] = None) -> tuple[list[dict[str, Any]], bool]:
    """이 호출자가 볼 수 있는 열린 스레드와, 엔진이 다 주지 못했는가. `charge` 를 주면 그 맡은 프로젝트의 것만이다(D813)."""
    def wanted(path: Any) -> bool:
        return charge is None or project_rule.at(caller, _place(path)) is charge

    mine = {thread_id: sync(caller, thread_id) if _queued(entry) else entry for thread_id, entry in _mine(caller).items()}
    rows = [_unborn_view(thread_id, entry, ask) for thread_id, entry in mine.items()
            if (ask := _unborn(entry)) is not None and ask["state"] == "queued" and wanted(entry["opened"]["folder"])]
    folders, name = _Folders(caller.conn), _namer()
    found = engine_threads.open_threads()
    for row in found["threads"]:
        entry, path = mine.get(row["threadId"]), row["projectPath"] or row["workspacePath"]
        opened = (entry or {}).get("opened")
        folder = folders.name(path)
        if (folder is not None or (opened and not opened["folder"])) and wanted(path):
            rows.append(_card(row, entry, folder, bool(opened), name))
    return rows, found["truncated"] is True


def get(caller: Caller, thread_id: Any, *, after: Optional[int] = None) -> dict[str, Any]:
    """`thread_get` — 상태, 이 호출자의 요청, 마지막 차례들의 답. `after` 를 주면 그 자리 다음의 대화도 싣는다(0 은 처음부터)."""
    if assistant_work.addressed(thread_id):
        return assistant_work.read(caller, thread_id)
    if channel_calls.addressed(thread_id):
        return channel_calls.read(caller.key, thread_id)
    thread_id = _thread_id(thread_id)
    sync(caller, thread_id)
    return _view(caller, thread_id, after=after)


def archive(caller: Caller, thread_id: Any, *, archived: bool = True) -> dict[str, Any]:
    """`thread_archive` — 이 호출자가 연 스레드를 보관하거나 되돌린다. 아직 시작하지 않은 스레드면 그 요청을 거둔다."""
    thread_id = _thread_id(thread_id)
    entry = sync(caller, thread_id)
    if not (entry or {}).get("opened"):
        _find(caller, thread_id, entry)       # 범위 밖이면 404 가 먼저다
        raise tasks.Forbidden(NOT_YOURS)
    if archived:
        _withdraw(caller, thread_id, entry)
    if _unborn(entry) is None:
        if archived and _status(_find(caller, thread_id, entry).row, None) in ("running", "needs_owner"):
            raise tasks.Conflict(STILL_WORKING)
        engine_threads.archive_thread(thread_id, archived=archived, command=_command(thread_id, "archive" if archived else "restore", uuid.uuid4().hex))
        _note(caller, "assistant_thread_archived", "A connection archived its coding thread" if archived else "A connection restored its coding thread", thread_id)
    return _view(caller, thread_id)


def stop(caller: Caller, thread_id: Any) -> dict[str, Any]:
    """`thread_stop` — 엔진이 아직 받지 못한 이 호출자의 요청을 거두고, 이 호출자가 연 스레드에서 이 호출자의 말로 시작한 차례를 멈춘다."""
    thread_id = _thread_id(thread_id)
    entry = sync(caller, thread_id)
    withdrawn = _withdraw(caller, thread_id, entry)
    if _unborn(entry) is None:
        seat = _find(caller, thread_id, entry)
        if not seat.own and not withdrawn:
            raise tasks.Forbidden(NOT_YOURS)
        if seat.own:
            _stop_own_turn(caller, thread_id, entry, seat.row.get("activeRunId"))
    return _view(caller, thread_id)


def _stop_own_turn(caller: Caller, thread_id: str, entry: Optional[Mapping[str, Any]], running: Any) -> None:
    """도는 차례가 이 호출자의 말로 시작했을 때만 멈춘다. 확인한 차례를 엔진에 함께 말하므로, 그사이 사람의 차례가 시작했으면 엔진이 거절하고 누구의
    차례인지 한 번 더 본다."""
    for last in (False, True):
        if not running:
            return
        started = {ask.get("run") for ask in (entry or {"asks": {}})["asks"].values() if ask.get("delivery") != "steered"}
        if running not in started:
            raise tasks.Conflict(NOT_YOUR_TURN)
        try:
            engine_threads.stop_thread(thread_id, run_id=running, command=_command(thread_id, "stop", uuid.uuid4().hex),
                                       reason=f"Stopped by {caller.name}")
        except EngineError as exc:
            if last or exc.code != "thread_not_interruptible":
                raise
            entry = sync(caller, thread_id)
            running = _find(caller, thread_id, entry).row.get("activeRunId")
            continue
        _note(caller, "assistant_thread_stopped", "A connection stopped its turn in a coding thread", thread_id)
        return


def _withdraw(caller: Caller, thread_id: str, entry: Optional[Mapping[str, Any]]) -> bool:
    queued = _queued(entry)
    for request_id, _ in queued:
        _finish(caller, thread_id, request_id, "withdrawn")
    return bool(queued)


def _note(caller: Caller, kind: str, summary: str, thread_id: str) -> None:
    audit.record(kind, summary, data_root=storage.root(), actor={"type": "connection", "id": caller.id}, detail={"thread": thread_id},
                 connection=caller.id)


def serve(caller: Caller, op: str, args: Mapping[str, Any], *, recheck: Optional[Callable] = None) -> dict[str, Any]:
    """도구 하나 - 이 PC 의 라우트와 PC Home 으로 온 요청이 같은 문을 지난다. 기다리는 `thread_get` 은 `get_waiting` 이다."""
    thread_id = args.get("thread_id")
    if op == "thread_agents":
        return options(caller)
    if op == "thread_list":
        return listing(caller, status=args.get("status"), limit=args.get("limit"))
    if op == "thread_start":
        return start(caller, args.get("body"))
    if op == "thread_send":
        return send(caller, thread_id, args.get("body"))
    if op == "thread_archive":
        return archive(caller, thread_id, archived=args.get("archived") is not False)
    if op == "thread_stop":
        return stop(caller, thread_id)
    if op.startswith("project_"):
        from backend.project_managers import desk

        return desk.serve(caller, op, args, recheck=recheck)
    raise tasks.Invalid("Unsupported thread operation")


def call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """이 모듈의 본체를 부르는 한 문 - 엔진 · 기록의 실패를 상태 코드가 있는 `tasks.TaskError` 로 옮긴다."""
    try:
        with roster.strict_io():
            return fn(*args, **kwargs)
    except EngineError as exc:
        raise _refused(exc) from None
    except OSError as exc:
        raise tasks.StartRefused(503, RECORDS_BUSY) from exc


def _pulse(caller: Caller, thread_id: str) -> Any:
    """기다리는 동안 보는 것 - 이 호출자의 요청의 상태와, 시작한 스레드면 엔진의 상태 줄이다. 대화는 읽지 않는다."""
    entry = _read(caller, thread_id) or {"asks": {}}
    asks = [(request_id, ask["state"]) for request_id, ask in entry["asks"].items()]
    if entry.get("opened") and _unborn(entry) is not None:
        return asks
    row = engine_threads.statuses([thread_id])["threads"].get(thread_id) or {}
    return asks, row.get("status"), row.get("latestRunId"), row.get("activeRunId"), row.get("pendingRequestCount")


def _reach(caller: Caller) -> tuple[str, Any]:
    """읽기의 허락 - 어느 연결이고 어느 폴더까지인가."""
    return caller.since, (caller.conn.get("allow") or {}).get("workspace_roots")


async def get_waiting(load: Callable[[], Caller], thread_id: Any, *, after: Optional[int], wait: float,
                      still_there: Callable[[], Awaitable[bool]]) -> dict[str, Any]:
    """`thread_get` 의 기다림 — 일하는 중이면 상태가 바뀔 때까지 `wait` 초 안에서 기다린다. 볼 때마다 호출자의 허락을 다시 읽는다(`load`).

    엔진이 답하는 사이에 열쇠나 폴더를 거두었을 수 있다. 그래서 답을 내보내기 바로 앞에서 둘 다 다시 보고, 허락한 폴더가 달라졌으면 새 허락으로 다시 읽는다."""
    def look(pulse: bool) -> tuple[Any, tuple[str, Any], dict[str, Any]]:
        caller = load()
        before = _pulse(caller, _thread_id(thread_id)) if pulse else None        # 읽기보다 먼저 - 그 사이의 변화를 놓치지 않는다
        return before, _reach(caller), get(caller, thread_id, after=after)

    if channel_calls.addressed(thread_id) or assistant_work.addressed(thread_id):
        view = await asyncio.to_thread(call, lambda: get(load(), thread_id))
        await still_there()
        return view
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    before, reach, view = await asyncio.to_thread(call, look, wait > 0)
    again = False
    while not again and view["status"] in BUSY and loop.time() < deadline and await still_there():
        await asyncio.sleep(WAIT_POLL)
        again = await asyncio.to_thread(call, lambda: _pulse(load(), view["thread_id"])) != before
    for _ in range(READS_MAX):
        if again:
            _, reach, view = await asyncio.to_thread(call, look, False)
        await still_there()
        if await asyncio.to_thread(call, lambda: _reach(load())) == reach:
            return view
        again = True
    raise tasks.StartRefused(503, RECORDS_BUSY)
