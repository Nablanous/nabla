"""범위 정책 — 누가 어느 범위의 어느 열쇠를 읽고 쓰고 지우는가(D175, #37 §8.2).

코어(OSS)는 `personal` · `task` 를 싣는다. `workspace` · `org` 는 Pro 의 범위다(2026-10-12 제품 결정, D175) — `backend/memory/shared/`
가 같은 등록표에 붙이고, **코어는 그 패키지를 import 하지 않는다.** 붙이는 문은 Pro 의 판정이다(`shared_enabled`, D548 - 서명 라이선스, 정체의 이음매
`member_allowance` 로 묻는다). 열리면 `load_shared()` 가 그 모듈을 이름으로 부른다. 닫혀 있거나 모듈이 없으면 두 범위는 `ScopeNotEnabled` 다 — 그 모듈이 이미 읽혔어도 부를
때마다 다시 잰다(Free · 유예가 지난 만료는 not-enabled 를 지킨다). `NABLA_MEMORY_SHARED_SCOPES=0` 은 Pro 설치에서도 두 범위를 끄는 스위치다(D787). 열린 설치에서도 조직마다의
지식 베이스 스위치(기본 꺼짐)를 켜기 전에는 아무도 그 조직의 기억을 읽거나 쓰지 못한다.

한 사람 설치(Free)에서는 모든 범위의 사람이 그 한 사람이다 — 사람 호출자는 막히지 않는다(#37 §8.2 끝 줄). 막히는 것은 에이전트다.
에이전트는 주인의 개인 범위와 자기가 묶인 과제의 범위만 읽고 쓰며(쓰기는 후보, `inferred`), 자기가 쓴 후보만 지운다. 동료(`member`, 계정 세션)는
공유 범위만 닿는다 — 코어의 두 범위는 어느 길로도 열리지 않는다.

**범위를 주지 않은 쓰기의 자리(`with_default_scope`, D770).** 앞에서부터 처음 맞는 것이다.
1. `task_id` 를 주었으면 과제 기억이다.
2. 조직 Workspace 에 든 세션(`session_workspace`, D564)은 그 조직이 지식 베이스를 켰으면(`knowledge_base_open`) 그 `workspace` 다.
3. 공유 세션(`shared_session`, D582)의 차례는 그 대화의 과제(`chat:<id>`)다. 그 차례의 프롬프트와 답은 세션의 모든 사람이 읽으므로 개인 범위 · 컨텍스트 열쇠가 닫힌다 — 플래그 · Pro 와 상관없다.
4. 등록 프로젝트에서 도는 Nabla 의 세션은 그 프로젝트(`project:<id>`)다. 일하다 알게 된 사실은 대개 그 프로젝트의 것이고, 주인의 개인 기억에 섞이면 다른 일의 세션이 읽는다. Chat 의 대화도 같은
   순서다(D788, `chat_engine._default_kind`).
5. 회사의 세션인데 적을 프로젝트가 없으면 그 run · 대화의 과제다. 그 밖은 주인의 개인 기억이다. 바깥 연결과 Del 도 여기다.

**회사 프로젝트의 자리는 요금제와 상관없다(D787).** 조직에 배정된 프로젝트의 세션이 쓴 과제 · 개인 · 에이전트 기억에는 그 Workspace 를 적는다(`workspace_id`). 과제 · 에이전트 기억은 그 자리의 세션만
읽어서 프로젝트 · 대화가 옮겨 가도 따라가지 않고, 어느 것도 바깥 연결과 주인의 임베딩 끝점으로 가지 않는다(D564 · D598). 자기 주인의 개인 기억은 어디서나 읽고 쓴다(D564 개정, 2026-11-11).

**어느 프로젝트인지 모르면 기억하지 않는다(D599 · D770).** 회사(조직)에 배정된 프로젝트가 하나라도 있는 설치에서 작업 폴더의 프로젝트를 확인하지 못하면 `project_for` 가 `MemoryUnavailable` 이다 —
플래그 · Pro 가 꺼져 있어도 그렇다. "프로젝트 없음" 으로 읽으면 회사 폴더의 글이 주인의 개인 기억으로 간다.
"""
from __future__ import annotations

import importlib
import logging
import os
from dataclasses import replace
from typing import Any, Callable, Optional

from backend.optional_modules import lazy

from backend.memory import contexts, lock_notes, task_access
from backend.memory.models import (CORE_SCOPES, Caller, MemoryDenied, MemoryLocked, MemoryNotFound, MemoryUnavailable, ScopeNotEnabled,
                                   WriteRequest, check_owner_agent_id, check_scope, check_task_id)

sa = lazy("sqlalchemy")

_log = logging.getLogger("nabla.memory")

SHARED_FLAG = "NABLA_MEMORY_SHARED_SCOPES"
SHARED_MODULE = "backend.memory.shared"
#: 설계 어시스턴트(Del)의 쓴 쪽 이름(`TeamRunner._memory_caller`) — 그 턴의 기억은 어느 폴더에서 이야기하든 그 사람의 것이다(D580)
DESIGNER = "del"
TEAM_PLAN_MESSAGE = ("Shared workspace and organization memory is off here. It requires Nabla Pro. "
                     "Access to organizations and their projects is unchanged. Use personal, task or agent memory where allowed.")
MEMBERS_SHARED_ONLY = "Members can use workspace and organization memory only"
SHARED_SESSION = "This session is shared with your team, so personal memory stays out of it. Save to task memory"
SHARED_SESSION_AGENT = "This session is shared with your team, so private agent memory stays out of it. Save to task memory"
SHARED_SESSION_CONTEXT = "This session is shared with your team, so team and project memory stay out of it. Save to this chat's task memory"


def locked(row: Any) -> bool:
    """사람이 잠근 기억의 행인가(D785, `backend/memory/locks.py`)."""
    return getattr(row, "locked_at", None) is not None


class ScopePolicy:
    """범위 하나의 규칙. `enabled` 가 거짓이면 그 범위의 모든 호출이 `reason` 으로 거절된다."""
    name = ""
    enabled = True
    reason = ""
    #: 읽을 수 없는 행을 403 대신 404 로 답한다 — 공유 범위는 그런 기억이 있다는 것도 말하지 않는다
    conceal = False

    def write_columns(self, caller: Caller, req: WriteRequest) -> dict[str, Any]:
        """이 쓰기의 열쇠 칸(owner_id · task_id · workspace_id · org_id 중 범위의 것). 쓸 수 없으면 `MemoryDenied`."""
        raise NotImplementedError

    def read_clause(self, caller: Caller, t: sa.Table) -> Optional[sa.ColumnElement]:
        """이 범위에서 호출자가 읽는 행의 조건. None 이면 하나도 없다."""
        raise NotImplementedError

    def can_read(self, caller: Caller, row: Any) -> bool:
        raise NotImplementedError

    def _active_keys(self, caller: Caller) -> list[str]:
        """호출자가 닿고 지식 베이스가 켜진 이 범위의 열쇠 — 명부로 열쇠를 푸는 공유 범위만 답한다(`backend/memory/shared/`)."""
        return []

    def require_read(self, caller: Caller, row: Any) -> None:
        """읽을 수 없으면 거절한다 — 동료에게는 범위와 상관없이, 공유 범위는 누구에게나 그런 기억이 있다는 것도 말하지 않는다(404). 닿기는 하지만 사람이 잠근 기억은
        화면 앞의 사람(`Caller.present`)만 지난다 — 에이전트가 허락을 받아 읽는 길은 `locks.require_read` 하나다. 거절하며 에이전트에게는 묻는 법을, 화면 밖의 사람(토큰 · CLI)에게는
        읽는 자리를 말한다."""
        if self.can_read(caller, row):
            if locked(row) and not caller.present:
                raise MemoryLocked(lock_notes.how_to_read(lock_notes.RUN_READ) if caller.is_agent else lock_notes.OUTSIDE)
            return
        if self.conceal or caller.is_member:
            raise MemoryNotFound("No memory with that id")
        raise MemoryDenied("This caller cannot read that memory")

    def can_manage(self, caller: Caller, row: Any) -> bool:
        """사람의 확정 · 폐기 · 되살리기(`set_status`) — 그 범위에 쓸 수 있는 사람만(#37 §8.2). 에이전트는 어느 범위도 못 한다."""
        return not caller.is_agent and self.can_read(caller, row)

    def change_refusal(self, caller: Caller) -> str:
        """`can_forget` 이 거짓일 때의 문장 — 호출자가 그 행을 읽을 수 있는 경우에만 쓰인다."""
        return "Agents can forget only the unconfirmed memories they wrote"

    def can_forget(self, caller: Caller, row: Any) -> bool:
        """사람은 읽을 수 있는 것을 지운다. 에이전트는 자기가 쓴 후보만(#37 §8.2 — 바깥 forget 은 자기 추정만)."""
        if not self.can_read(caller, row):
            return False
        if not caller.is_agent:
            return True
        if row.status != "inferred":
            return False
        if caller.connection:
            return row.connection == caller.connection
        return bool(caller.agent_id) and row.by_agent == caller.agent_id and not row.connection


def _owner_clause(t: sa.Table, owner_id: Optional[str]) -> sa.ColumnElement:
    return t.c.owner_id.is_(None) if owner_id is None else t.c.owner_id == owner_id


class PersonalPolicy(ScopePolicy):
    """개인 범위 — 열쇠는 주인. 에이전트는 자기 주인의 것만(한 사람 설치는 모든 에이전트의 주인이 로컬 주인이다). Workspace 에 든 세션도 자기 주인의 개인 기억은
    읽고 쓴다(D564 개정, 2026-11-11) — 다른 사람의 개인 기억은 주인 조건(`_owner_clause` · `row.owner_id`)이 막는다. 공유 세션의 차례만 닫힌다(D582)."""
    name = "personal"

    def write_columns(self, caller: Caller, req: WriteRequest) -> dict[str, Any]:
        if caller.is_member:
            raise MemoryDenied(MEMBERS_SHARED_ONLY)
        if shared_session(caller):
            raise MemoryDenied(SHARED_SESSION)
        if req.task_id is not None:
            raise MemoryDenied("task_id belongs to task memory — use scope task")
        # Workspace 세션이 쓴 개인 기억에는 쓴 자리를 적는다(과제 기억의 D564 6 과 같다) — 읽기는 주인 조건이라 그 사람에게는 어디서나 보이고, 자리가 찍힌 본문은
        # 주인의 임베딩 끝점으로 가지 않는다(D598 `jobs.owner_place`). 명부를 읽지 못하면 자리를 몰라 503 이다
        place = session_workspace(caller)
        return {"owner_id": caller.owner_id, **({"workspace_id": place} if place else {})}

    def read_clause(self, caller: Caller, t: sa.Table) -> Optional[sa.ColumnElement]:
        if caller.is_member or _kept_out(caller):
            return None
        clause = _owner_clause(t, caller.owner_id)
        if caller.outside:
            return sa.and_(clause, t.c.workspace_id.is_(None), t.c.org_id.is_(None))
        return clause

    def can_read(self, caller: Caller, row: Any) -> bool:
        if caller.is_member or _kept_out(caller) or row.owner_id != caller.owner_id:
            return False
        if caller.outside and (getattr(row, "workspace_id", None) is not None or getattr(row, "org_id", None) is not None):
            return False
        return True


class TaskPolicy(ScopePolicy):
    """과제 범위 — 열쇠는 과제 id. 에이전트는 묶인 과제(`Caller.task_ids`) 또는 서버가 확인한 Task 참여자 권한만, 사람은 모든 과제.

    위임 Task(`task_<32hex>`)가 디스크에 존재하면 계보의 안정적인 root Task ID 로 정규화하고, 관리자(`manager`) ·
    활성 실행자(`assignee` · `executor`) · 명시적 참여자(`participants`) · 최초 요청자 계약을 `task_access` 로
    매번 재검증한다(Task ID 를 안다는 이유만으로 접근 불가).

    컨텍스트 열쇠(`team:` · `project:`, D715 — `backend/memory/contexts.py`)는 여러 사람의 일이 같은 값을 갖는다. 그 열쇠로 쓴 행에는 주인을 찍고(`owner_id`)
    에이전트는 자기 주인의 행만 읽고 고친다. 바깥 연결(MCP 연결)은 그에 더해 Workspace 가 적히지 않은 행만이다 — 연결의 대답은 그 Workspace 밖으로 나간다(`Caller.outside`).
    공유 세션(D582)의 차례에는 컨텍스트 열쇠가 닫힌다 — 주인 본인의 기억이라 개인 범위와 같은 까닭이다(`context_closed`)."""
    name = "task"

    def write_columns(self, caller: Caller, req: WriteRequest) -> dict[str, Any]:
        if caller.is_member:
            raise MemoryDenied(MEMBERS_SHARED_ONLY)
        task_id = check_task_id(req.task_id)
        if task_id is None:
            task_id = caller.primary_task if caller.is_agent else None
            if task_id is None:
                raise MemoryDenied("task_id is required for task memory" if not caller.is_agent or not caller.task_ids
                                   else "This session is bound to several tasks — pass task_id")
        if task_access.is_delegated_task(task_id):
            if caller.is_agent:
                # fail-closed: 위임 Task 문서를 읽지 못하거나 검증에 실패하면 Caller.task_ids 로 폴백하지 않고 반드시 차단한다.
                decision = task_access.evaluate_task_access(task_id, caller)
                if not decision.can_write or decision.root_id is None:
                    raise MemoryDenied("This agent is not bound to that task")
                task_id = decision.root_id
            else:
                task_id = task_access.root_task_id(task_id) or task_id
        elif caller.is_agent and caller.task_ids.isdisjoint(contexts.spellings(task_id)):
            raise MemoryDenied("This agent is not bound to that task")
        if context_closed(caller, task_id):
            raise MemoryDenied(SHARED_SESSION_CONTEXT)
        workspace = session_workspace(caller)
        cols: dict[str, Any] = {"task_id": task_id, **({"workspace_id": workspace} if workspace else {})}
        if contexts.is_context(task_id):
            # 컨텍스트 열쇠의 주인(D715) — 사람의 쓰기는 이 설치의 주인(None)이다. 합치기 · 메아리 막이의 열쇠(`MemoryStore._same_key`)도 주인마다 갈린다
            cols["owner_id"] = caller.owner_id
        return cols

    def read_clause(self, caller: Caller, t: sa.Table) -> Optional[sa.ColumnElement]:
        if caller.is_owner:
            return sa.true()
        if caller.is_member or not caller.is_agent:
            return None
        place = _place_or_none(caller)
        docs = task_access._load_all_tasks()
        own_set: set[str] = set()
        shared_set: set[str] = set()
        for tid in caller.task_ids:
            if contexts.is_context(tid):
                shared_set.update(contexts.spellings(tid))
            elif task_access.is_delegated_task(tid):
                # fail-closed: 위임 Task 는 서버가 디스크 문서에서 확인한 집합(`authorized_read_task_ids`)만 허용한다.
                continue
            else:
                own_set.add(tid)
        if docs:
            own_set |= task_access.authorized_read_task_ids(caller, _all=docs)
        own = sorted(own_set)
        shared = sorted(shared_set)
        parts = []
        if own:
            parts.append(sa.and_(t.c.task_id.in_(own), sa.or_(t.c.workspace_id.is_(None), t.c.workspace_id == place)))
        if shared and not shared_session(caller):
            where = t.c.workspace_id.is_(None) if caller.outside else sa.or_(t.c.workspace_id.is_(None), t.c.workspace_id == place)
            parts.append(sa.and_(t.c.task_id.in_(shared), _owner_clause(t, caller.owner_id), where))
        return sa.or_(*parts) if parts else None

    def can_read(self, caller: Caller, row: Any, *, lineage: Optional[task_access.Lineage] = None) -> bool:
        """`lineage` 는 같은 묶음의 행이 함께 쓰는 Task 계보다(`row_reader`). 주지 않으면 이 판정이 Task 폴더를 지금 읽는다."""
        if caller.is_owner:
            return True
        if not caller.is_agent:
            return False
        if task_access.is_delegated_task(row.task_id):
            # fail-closed: 문서 부재 · 손상 · 테넌트 불일치 · 비참여자는 모두 차단한다.
            if lineage is not None:
                decision = lineage.evaluate(row.task_id, caller)
            else:
                decision = task_access.evaluate_task_access(row.task_id, caller, _all=task_access._load_all_tasks())
            return decision.can_read and row.workspace_id in (None, _place_or_none(caller))
        if caller.task_ids.isdisjoint(contexts.spellings(row.task_id)):
            return False
        if not contexts.is_context(row.task_id):
            return row.workspace_id in (None, _place_or_none(caller))
        if row.owner_id != caller.owner_id or context_closed(caller, row.task_id):
            return False
        return row.workspace_id is None if caller.outside else row.workspace_id in (None, _place_or_none(caller))

    def can_forget(self, caller: Caller, row: Any) -> bool:
        """Workspace 세션은 그 자리에서 쓴 후보만 고친다 — 자리가 없는 행을 고치면 Workspace 의 글이 그 행을 읽는 다른 세션으로 나간다. 명부를 읽지 못하면 503 이다(읽기와 달리 어디인지 모르는 채 쓰지 않는다)."""
        if not super().can_forget(caller, row):
            return False
        if caller.is_agent:
            if row.workspace_id != session_workspace(caller):
                return False
            if task_access.is_delegated_task(row.task_id) and task_access.task_exists(row.task_id):
                if not task_access.evaluate_task_access(row.task_id, caller).can_write:
                    return False
        return True


class AgentPolicy(ScopePolicy):
    """에이전트 고유 범위(`agent`) — 열쇠는 정규화된 소유 에이전트 식별자(`owner_agent_id`: `personal:<id>` · `roster:<id>`).

    - 작성자(`by_agent`)와 소유자(`owner_agent_id`)를 분리해 세션이나 실행 하네스가 바뀌어도 같은 에이전트 정체성에 기억이 귀속된다.
    - 에이전트 A 는 에이전트 B 의 개별 기억을 조회 · 검색 · 수정 · 삭제할 수 없으며, `conceal = True` 로 거절 시 404 를 반환해
      숨겨진 항목의 존재를 추론할 수 없게 한다.
    - 공유 세션(D582)과 조직 동료(`member`)에게는 닫혀 있고, Workspace 세션 경계(D564 · D598)를 그대로 지킨다.
    """
    name = "agent"
    conceal = True

    def write_columns(self, caller: Caller, req: WriteRequest) -> dict[str, Any]:
        if caller.is_member:
            raise MemoryDenied(MEMBERS_SHARED_ONLY)
        if shared_session(caller):
            raise MemoryDenied(SHARED_SESSION_AGENT)
        if req.task_id is not None:
            raise MemoryDenied("task_id belongs to task memory — use scope task")
        requested = check_owner_agent_id(req.owner_agent_id, required=not caller.is_agent)
        if caller.is_agent:
            mine = caller.canonical_agent_id
            if not mine:
                raise MemoryDenied("This agent has no canonical agent id for agent memory")
            if requested is not None and requested != mine:
                raise MemoryNotFound("No memory with that id")
            owner_agent = mine
        else:
            assert requested is not None
            owner_agent = requested
        place = session_workspace(caller)
        return {"owner_id": caller.owner_id, "owner_agent_id": owner_agent, **({"workspace_id": place} if place else {})}

    def read_clause(self, caller: Caller, t: sa.Table) -> Optional[sa.ColumnElement]:
        if caller.is_member or _kept_out(caller):
            return None
        if caller.is_owner:
            return _owner_clause(t, caller.owner_id)
        if not caller.is_agent:
            return None
        mine = caller.canonical_agent_id
        if not mine:
            return None
        place = _place_or_none(caller)
        where = t.c.workspace_id.is_(None) if caller.outside else sa.or_(t.c.workspace_id.is_(None), t.c.workspace_id == place)
        return sa.and_(_owner_clause(t, caller.owner_id), t.c.owner_agent_id == mine, where)

    def can_read(self, caller: Caller, row: Any) -> bool:
        if caller.is_member or _kept_out(caller):
            return False
        if caller.is_owner:
            return row.owner_id == caller.owner_id
        if not caller.is_agent:
            return False
        mine = caller.canonical_agent_id
        if not mine or row.owner_agent_id != mine or row.owner_id != caller.owner_id:
            return False
        return row.workspace_id is None if caller.outside else row.workspace_id in (None, _place_or_none(caller))

    def can_forget(self, caller: Caller, row: Any) -> bool:
        if not self.can_read(caller, row):
            return False
        if not caller.is_agent:
            return True
        if row.status != "inferred" or row.origin == "human":
            return False
        if row.workspace_id != session_workspace(caller):
            return False
        return bool(caller.canonical_agent_id) and row.owner_agent_id == caller.canonical_agent_id


_POLICIES: dict[str, ScopePolicy] = {}
_shared_loaded = False


def register(policy: ScopePolicy) -> None:
    check_scope(policy.name)
    _POLICIES[policy.name] = policy


def flag_on() -> bool:
    """공유 범위를 끄지 않은 설치인가(`NABLA_MEMORY_SHARED_SCOPES`) - 비어 있거나 켬의 말(`1` · `true` · `yes` · `on`)이면 켜진 것이고, 그 밖의 말은 모두 끈 것이다(D787). 이 플래그는 Pro 의 판정이
    생기기 전에 그 자리를 대신하던 것이라(D543), 판정이 선 뒤(D548)에는 끄는 스위치로만 남는다. 상태 라우트가 그대로 싣는다. 범위가 열리는가는 `shared_enabled` 다."""
    return (os.environ.get(SHARED_FLAG) or "").strip().lower() in {"", "1", "true", "yes", "on"}


def shared_enabled() -> bool:
    """공유 범위(Pro)가 이 설치에서 열려 있는가 - Pro 의 문(D548)이 열려 있고 플래그로 끄지 않았을 때다. Free 와 유예가 지난 만료는 플래그와 상관없이 닫힌다
    (Codex #328 6회차 P2): 범위 조회 · 팀 기억 라우트 · 코어 라우트의 공유 범위 · 에이전트의 Workspace 쓰기가 모두 이 문을 지난다. Pro 판정은 정체의 이음매 하나로 묻는다 -
    코어는 라이선스 파일을 읽지 않는다(팀 모듈이 없는 판의 기본값은 `NO_MEMBERS` 라 닫힌다)."""
    if not flag_on():
        return False
    from backend import owner_identity, storage

    return owner_identity.current().member_allowance(storage.root()).pro


def load_shared() -> bool:
    """공유 범위가 열려 있으면(`shared_enabled`) Pro 모듈을 이름으로 부른다(한 번). 코어는 그 모듈을 정적으로 import 하지 않는다.

    그 모듈 자체가 없는 설치(공개판)만 "없음" 으로 삼킨다 - `owner_identity._load` 와 같은 이름 대조다. 모듈은 있지만 안이 깨졌으면
    (그 안의 import 가 실패하면) Pro 가 아닌 척하지 않고 그 오류를 그대로 올린다."""
    global _shared_loaded
    if _shared_loaded or not shared_enabled():
        return _shared_loaded
    try:
        importlib.import_module(SHARED_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != SHARED_MODULE:
            raise
        return False
    _shared_loaded = True
    return True


def _registered(scope: str) -> Optional[ScopePolicy]:
    """그 범위의 정책 — 공유 범위는 문(`shared_enabled`)이 열린 동안만이다. 모듈이 이미 읽혀 표에 있어도(`tenancy_api` 의 라우터가 부른다) 문이 닫히면 없는 것과 같다.
    코어의 범위는 문을 묻지 않는다 — Pro 의 판정은 파일을 재는 일이라 검색마다 여러 번 부르면 쌓인다."""
    if scope in CORE_SCOPES:
        return _POLICIES.get(scope)
    if not shared_enabled():
        return None
    load_shared()
    return _POLICIES.get(scope)


def policy(scope: Any) -> ScopePolicy:
    scope = check_scope(scope)
    p = _registered(scope)
    if p is None:
        raise ScopeNotEnabled(TEAM_PLAN_MESSAGE)
    if not p.enabled:
        raise ScopeNotEnabled(p.reason or TEAM_PLAN_MESSAGE)
    return p


def row_reader(caller: Caller) -> Callable[[Any], bool]:
    """같은 호출자로 한 묶음의 행을 판정하는 함수 — 답은 행마다 `policy(row.scope).can_read(caller, row)` 를 부른 것과 같고, 잠근 기억(D785)은 누구에게도 없다(그래프에는
    글이 없는 점이 설 자리가 없다). 다른 것은 위임 Task 의 문서를 읽는 횟수뿐이다: 그 묶음에서 처음 필요할 때 Task 폴더를 한 번 읽고 남은 행에 그 계보(`task_access.Lineage`)를 쓴다. 행마다 폴더 전체를 다시 읽으면
    Task 과제의 기억이 든 이웃 조회가 행 수 × Task 수만큼 파일을 연다.

    **행을 읽은 뒤에 만들고 그 묶음이 끝나면 버린다.** 판정이 보는 Task 문서는 그 행을 읽은 뒤의 것이어야 한다 — 먼저 읽어 둔 문서로 판정하면 그사이 권한을
    잃은 호출자에게 그 뒤에 쓰인 행이 나간다. 묶음을 넘겨 들고 있지도 않는다(다음 묶음은 다시 읽는다). 읽기 전용 조회의 묶음에만 쓴다 — 쓰기 · 잊기 · 잇기의
    판정(`write_columns` · `can_forget` · `require_read`)은 그때마다 폴더를 다시 읽는다."""
    shared: list[task_access.Lineage] = []

    def can_read(row: Any) -> bool:
        if locked(row):
            return False
        scope = policy(row.scope)
        if not isinstance(scope, TaskPolicy) or not caller.is_agent or not task_access.is_delegated_task(row.task_id):
            return scope.can_read(caller, row)
        if not shared:
            shared.append(task_access.Lineage(task_access._load_all_tasks()))
        return scope.can_read(caller, row, lineage=shared[0])

    return can_read


def enabled_scopes() -> list[str]:
    from backend.memory.models import SCOPES

    return [s for s in SCOPES if (p := _registered(s)) is not None and p.enabled]


def scope_states() -> dict[str, str]:
    """범위 → `enabled` · `not_enabled` 와 그 까닭(상태 라우트가 싣는다)."""
    from backend.memory.models import SCOPES

    out = {}
    for s in SCOPES:
        p = _registered(s)
        out[s] = "enabled" if p is not None and p.enabled else (p.reason if p is not None else TEAM_PLAN_MESSAGE)
    return out


def session_workspace(caller: Caller) -> Optional[str]:
    """이 에이전트 세션이 든 조직 Workspace 의 id(D564) — 세션의 프로젝트가 배정된 곳이고 한 프로젝트는 조직 하나에만 배정된다. 사람 · 바깥 연결 · 어느 조직에도 배정되지 않은 프로젝트(Personal)는 None 이다.
    플래그 · Pro 와 상관없이 조직 파일 그대로다(D787) — 이 값은 쓴 자리를 적고 그 자리의 세션만 읽게 하는 데 쓰인다. 조직의 기억이 열렸는가는 `knowledge_base_open` 이다.
    부를 때마다 명부를 다시 재므로 배정을 풀면 다음 호출부터 Personal 이다. 명부를 읽지 못하면 `MemoryUnavailable` 이다."""
    if not caller.is_agent or caller.outside or not caller.project_key:
        return None
    return _org_places().get(caller.project_key)


def knowledge_base_open(caller: Caller) -> bool:
    """이 세션이 자기 조직의 Workspace 기억에 쓸 수 있는가 — 공유 범위(Pro)가 열렸고 그 조직이 지식 베이스를 켰을 때만이다. 명부를 읽지 못하면 `MemoryUnavailable` 이다."""
    if not caller.is_agent or caller.outside or not caller.project_key:
        return False
    scope = _registered("workspace")
    return scope is not None and scope.enabled and bool(scope._active_keys(caller))


def _place_or_none(caller: Caller) -> Optional[str]:
    """자리를 확인할 수 있을 때만 그 자리다 — 명부를 읽지 못하면 Workspace 에서 쓴 과제 기억은 보이지 않는다(닫는 쪽)."""
    try:
        return session_workspace(caller)
    except MemoryUnavailable:
        return None


def shared_session(caller: Caller) -> bool:
    """이 에이전트 세션이 공유 세션(D582)의 차례인가 - 세션이 Chat 대화이고 그 문서가 `visibility: workspace` 다. 공유 범위의 플래그 · Pro · 조직 배정과
    무관하게 잰다: 차례의 답은 그 세션의 모든 사람이 읽는다. 문서를 못 읽으면 공유로 본다(닫는 쪽)."""
    session = caller.session_id or ""
    if not caller.is_agent or not session.startswith("chat:"):
        return False
    from backend import sessions

    return sessions.shared_or_unreadable(session[len("chat:"):])


def context_closed(caller: Caller, task_id: Any) -> bool:
    """이 호출자에게 그 컨텍스트 열쇠(D715)가 닫혔는가 — 공유 세션(D582)의 차례다. 그 열쇠의 행은 주인 본인의 것이라 차례의 답을 읽는 다른 사람에게 가지 않게 한다.
    core 블록(`core._can_read` · 쓰기)도 같은 판정을 지난다."""
    return contexts.is_context(task_id) and shared_session(caller)


def _kept_out(caller: Caller) -> bool:
    """개인 범위가 닫힌 세션인가 — 공유 세션의 차례다(D582, 답을 그 세션의 모든 사람이 읽는다). Workspace 에 든 세션은 D564 개정(2026-11-11 owner 결정)부터
    닫지 않는다 — 자기 주인의 개인 기억만 보이는 것은 주인 조건이 지키므로 자리 · 명부와 상관없다."""
    return shared_session(caller)


def session_project(caller: Caller) -> Optional[str]:
    """이 세션이 도는 등록 프로젝트의 컨텍스트 열쇠(`project:<id>`) — Nabla 가 띄운 세션만이다. 바깥 연결의 열쇠는 사람이 읽으라고 묶어 준 것이지 그 연결이 일하는 곳이 아니고(D719),
    Del 의 설계 턴은 그 사람의 기억을 쓴다(D580). 여럿이 묶였으면 고르지 않는다."""
    if not caller.is_agent or caller.outside or caller.agent_id == DESIGNER:
        return None
    found = [t for t in caller.task_ids if t.startswith(contexts.PROJECT)]
    return found[0] if len(found) == 1 else None


def default_project(caller: Caller) -> Optional[str]:
    """범위를 주지 않은 이 호출자의 쓰기가 프로젝트로 가면 그 열쇠, 다른 자리로 가면 None — 세션 꾸러미의 안내가 `with_default_scope` 와 같은 답을 말하게 한다."""
    project = session_project(caller)
    try:
        return None if project is None or knowledge_base_open(caller) or shared_session(caller) else project
    except MemoryUnavailable:
        return None


def with_default_scope(caller: Caller, req: WriteRequest) -> WriteRequest:
    """범위를 주지 않은 요청의 자리(모듈 설명의 순서, D564 · D582 · D770 · D787). 표면(`models.write_request`)은 호출자를 모르고 개인 범위로 풀어 두므로 저장소가 `given` 을 보고 다시 푼다.
    `given` 에 본문이 없는 요청은 안쪽 호출이 범위까지 정해 지은 것이다."""
    if "body" not in req.given or "scope" in req.given:
        return req
    if req.task_id is not None:
        return replace(req, scope="task")
    if knowledge_base_open(caller):
        return replace(req, scope="workspace")
    if shared_session(caller):
        return replace(req, scope="task")
    project = session_project(caller)
    if project is not None:
        return replace(req, scope="task", task_id=project)
    return replace(req, scope="task") if caller.agent_id != DESIGNER and session_workspace(caller) else req


def _orgs_module() -> Any:
    """조직 저장소 모듈, 없는 공개판은 None — 이름으로 부른다."""
    try:
        return importlib.import_module("backend.tenancy_orgs")
    except ImportError:
        return None


def _org_places() -> dict[str, str]:
    """회사(조직)에 배정된 프로젝트의 열쇠 → 그 조직의 Workspace. 공유 범위의 플래그 · Pro 와 상관없이 조직 파일 그대로다. 조직 모듈이 없는 공개판과 배정이 없는 설치는 비어 있고,
    파일을 못 읽으면 `MemoryUnavailable` 이다(닫는 쪽)."""
    orgs_mod = _orgs_module()
    if orgs_mod is None:
        return {}
    from backend import storage

    try:
        return {key: org.workspace_id for org in orgs_mod.for_root(storage.root()).organizations() for key in org.projects}
    except Exception:  # noqa: BLE001 — 조직 명부를 못 읽으면 닫는 쪽
        raise MemoryUnavailable("The organizations file could not be read") from None


def org_projects() -> frozenset[str]:
    """회사(조직)에 배정된 프로젝트들의 컨텍스트 열쇠(`project:<id>`) — 폴더를 모르고 행의 열쇠만 볼 때 회사의 것인지 가른다(D771). 조직 파일을 못 읽으면 `MemoryUnavailable` 이다."""
    return frozenset(filter(None, map(contexts.project_of_key, _org_places())))


def has_org_projects() -> bool:
    """회사(조직)에 배정된 프로젝트가 있는 설치인가 — 그렇다면 어느 프로젝트인지 모르는 글을 개인 기억으로 보내지 않는다(D770). 조직 파일을 못 읽으면 있는 쪽이다."""
    try:
        return bool(_org_places())
    except MemoryUnavailable:
        return True


def org_workspace_for_path(workspace: Any) -> Optional[str]:
    """이 작업 폴더가 어느 조직에 배정된 프로젝트인지 확인한다 — 공유 범위의 플래그 · Pro 와 상관없이
    회사(조직) 프로젝트 내용이 개인 기억으로 자동 수집되지 않게 항상 닫는 쪽으로 판정한다.
    조직 모듈이 없는 공개판(OSS)은 None, 조직 파일이나 프로젝트 등록부를 못 읽으면 `MemoryUnavailable` 이다."""
    places = _org_places() if workspace else {}
    if not places:
        return None
    from backend import projects

    try:
        key = projects.key_for_path(workspace)
    except Exception:  # noqa: BLE001 — 프로젝트 신원을 모르면 안전하게 닫는다
        raise MemoryUnavailable("The project of this folder could not be looked up") from None
    return places.get(key) if key else None


def project_for(workspace: Any) -> Optional[str]:
    """이 run 의 작업 폴더가 든 프로젝트의 `project_key` — 회사의 자리(`session_workspace`)와 공유 범위의 묶임(`backend/memory/shared/`)은 이 값에서 나온다. 회사에 배정된 프로젝트가 없는 설치는
    이 값을 쓸 곳이 없어 등록부를 읽지도 않는다. 조회의 실패(등록부 · 조직 파일을 못 읽음 · 저장소 안인데 git 이 답하지 않음)는 "프로젝트 없음" 이 아니라 `MemoryUnavailable` 이다(D599) — 자리를 모르는
    세션을 Personal 로 읽으면 회사의 글이 주인의 개인 기억과 임베딩 끝점으로 간다. 러너는 그 노드의 기억을 건너뛴다(`TeamRunner._memory_plan`,
    기억은 노드를 막지 않는다)."""
    if not workspace or not _org_places():
        return None
    from backend import projects

    try:
        return projects.key_for_path(workspace)
    except Exception:  # noqa: BLE001 — 등록부 · git 의 어떤 실패든 이 세션의 자리를 모르는 것이다
        raise MemoryUnavailable("The project of this run's folder could not be looked up") from None


def access_clause(caller: Caller, scopes: list[str], t: sa.Table, *, implicit: bool = False,
                  skipped: Optional[dict[str, str]] = None, sealed: Optional[bool] = False) -> sa.ColumnElement:
    """여러 범위를 함께 읽는 검색의 조건 — 범위마다의 조건을 OR 로 잇는다. 연 범위가 하나도 없으면 거짓. `implicit` 은 호출자가 범위를 고르지 않은 검색 · 꾸러미다 — 공유 범위의 명부를 못 읽어도
    그 범위만 빠지고 개인 · 과제 기억은 그대로 나간다(문제는 공유 범위의 것이다). 범위를 고른 호출은 503 을 그대로 받는다.
    잠근 기억(D785)은 여기서 빠진다 — 검색 · 꾸러미 · 그래프 개요가 모두 이 조건을 지난다. `sealed` 가 참이면 그 반대로 닿는 자리의 잠근 기억만 고르고(이름 목록과 사람의 화면, `locks`), None 이면 가르지 않는다.
    Pro 전용 범위(`workspace` · `org`)가 꺼져 `ScopeNotEnabled` 가 나더라도 요청에 다른 활성 범위가 함께 있으면 그 범위만 건너뛰고(`skipped` 에 사유 기록)
    나머지 범위 결과를 돌려준다. 요청한 모든 범위가 비활성이면 첫 `ScopeNotEnabled` 를 그대로 올린다."""
    parts = []
    disabled: dict[str, str] = {}
    first_disabled: Optional[ScopeNotEnabled] = None
    enabled_count = 0
    for s in scopes:
        try:
            clause = policy(s).read_clause(caller, t)
        except ScopeNotEnabled as exc:
            disabled[s] = str(exc)
            if first_disabled is None:
                first_disabled = exc
            continue
        except MemoryUnavailable as exc:
            if not implicit or s in CORE_SCOPES:
                raise
            _log.warning("memory: the %s scope is left out of this read: %s", s, exc)
            continue
        enabled_count += 1
        if clause is not None:
            parts.append(sa.and_(t.c.scope == s, clause))
    if enabled_count == 0 and first_disabled is not None:
        raise first_disabled
    if skipped is not None and disabled:
        skipped.update(disabled)
    if not parts:
        return sa.false()
    reach = sa.or_(*parts)
    return reach if sealed is None else sa.and_(reach, t.c.locked_at.is_not(None) if sealed else t.c.locked_at.is_(None))


def write_status(caller: Caller) -> str:
    """사람이 쓰면 확정, 에이전트가 쓰면 후보(#37 §8.4 — 확정은 사람만)."""
    return "inferred" if caller.is_agent else "confirmed"


register(PersonalPolicy())
register(TaskPolicy())
register(AgentPolicy())
