"""core 기억 — 에이전트가 세션을 넘어 스스로 고쳐 쓰는 작은 작업 문맥(D546, PRD §9 · U3c).

사실(`memory_entries`)은 찾아서 쓰고, core 는 켜진 설치의 세션 시작에 그대로 실린다. **기본 켜짐이다** — 꺼지면 에이전트의 core 도구와 앞으로의 주입이 멈추고 블록과 이력은 남는다. 사람은 꺼져 있어도 관리할 수 있다. 사실로 넘어가는 자동 경로는 없다 — 에이전트가 core 를 고쳐도 확정이 되지 않는다.

- **이름공간은 서버가 정한다.** 블록은 (주인, 에이전트, 범위, 과제, 자리, 이름)에 하나다. 에이전트는 자기 블록만 읽고 고치고, 사람이 잠근(`human_locked`) 블록은 읽기만 한다. 에이전트가 주인 · 상한 · 잠금을 주장할 길이 없다.
- **블록은 쓰인 자리에 남는다(D564 · D787).** 자리는 세션이 든 조직 Workspace(`policy.session_workspace`)이고 없으면 Personal 이다. 세션은 자기 자리의 블록과 주인의 Personal 블록을 읽고, 자기 자리의 것만 고친다. 다른 Workspace 의 블록은 보이지 않는다 — 작업 메모는 에이전트를 따라다니므로 가르지 않으면 한 Workspace 의 글이 다른 Workspace 의 프롬프트에 실린다. 같은 이름의 블록이 두 자리에 있으면 세션에는 자기 자리의 것만 실린다. 자리는 `partition_key` 의 꼬리이고 옛 블록은 꼬리가 없어 Personal 이다(표는 그대로다). 공유 세션(D582)의 차례는 개인 범위 블록을 읽지도 쓰지도 않는다 — 그 대화의 과제 블록만이다(`policy.shared_session`).
- **쓰기는 CAS 다.** `expected_version` 이 필수이고 새 블록은 0 이다. 두 세션이 같은 블록을 고치면 하나만 된다 — 다른 쪽은 409 와 지금 판을 받아 다시 읽고 판단한다. 재전송은 `request_id` 로 한 번만 쓴다(append 가 두 번 붙지 않는다).
- **상한.** 블록 2,000자 · 에이전트당 4개(합계는 저절로 8,000자 안이다, 코드 포인트). 넘으면 400 이고 자르지 않는다. 주입은 사실과 합쳐 꾸러미 예산 안에서 core 최대 2,000자이고(이름 · id · 판의 머리까지 잰 길이다), 넘치는 블록은 통째로 빠지며 뺀 id 를 적는다.
- **plan 은 읽기만이다** — 열쇠가 먼저 막고(`api.caller_for`) 여기가 두 번째 겹이다. 동료(계정 세션)는 닿지 못한다 — core 는 개인 · 과제 범위의 것이다.
- **본문은 이 표에만 있다.** 감사에는 id · 판 · 동작만 간다.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Mapping, Optional

import sqlalchemy as sa

from backend.db import memory_core_blocks as B
from backend.db import memory_core_revisions as V
from backend.memory import database as memdb
from backend.memory import locks, policy, task_access
from backend.memory import settings as memory_settings
from backend.memory.models import (Caller, MemoryConflict, MemoryDenied, MemoryInvalid, MemoryNotFound, MemoryUnavailable, TierOff, check_request_id,
                                   check_task_id, injection_suspect)

LABEL = re.compile(r"^[a-z0-9_]{1,32}$")
BLOCK_ID = re.compile(r"^blk_[0-9a-f]{32}$")
BLOCK_MAX = 2000
AGENT_BLOCKS = 4
INJECT_MAX = 2000
MUTABILITY = ("human_locked", "agent_owned")
OPERATIONS = ("replace", "append")
OFF = "Core memory is off in this installation"
ELSEWHERE = "This note belongs to work outside this project's organization, so it can only be read here. Save your own note with the same label and expected_version 0"
AGENT_FIELDS = {"target", "block_id", "label", "operation", "body", "expected_version", "scope", "task_id", "request_id", "connection"}


def _check_label(value: Any) -> str:
    if not isinstance(value, str) or not LABEL.fullmatch(value):
        raise MemoryInvalid("label must be 1-32 lower-case letters, digits or underscores")
    return value


def _check_id(value: Any) -> str:
    if not isinstance(value, str) or not BLOCK_ID.fullmatch(value):
        raise MemoryInvalid("Block ids look like blk_ followed by 32 hex characters")
    return value


def _check_text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MemoryInvalid("body must be non-empty text")
    return value.replace("\x00", "")


def _check_version(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise MemoryInvalid("expected_version is required: the version you read, or 0 for a new block")
    return value


def _partition(owner: Optional[str], agent: str, scope: str, task: Optional[str], workspace: Optional[str] = None) -> str:
    base = "|".join((owner or "", agent, scope, task or ""))
    return f"{base}|{workspace}" if workspace else base


def _place(row: Any) -> Optional[str]:
    """블록이 쓰인 조직 Workspace — 꼬리가 없으면 Personal(None)이다."""
    return row.partition_key[len(_partition(row.owner_id, row.agent_id, row.scope, row.task_id)) + 1:] or None


def _writable(caller: Caller) -> None:
    from backend.memory.store import _check_writable

    _check_writable(caller)
    if caller.is_member:
        raise MemoryDenied(policy.MEMBERS_SHARED_ONLY)


def _agent_tier(caller: Caller) -> None:
    if caller.is_agent and not memory_settings.enabled("core"):
        raise TierOff(OFF)


def _can_read_task(caller: Caller, task_id: Optional[str]) -> bool:
    if task_id is None:
        return False
    if task_access.is_delegated_task(task_id):
        return task_access.evaluate_task_access(task_id, caller).can_read
    return task_id in caller.task_ids


def _can_write_task(caller: Caller, task_id: Optional[str]) -> bool:
    if task_id is None:
        return False
    if task_access.is_delegated_task(task_id):
        return task_access.evaluate_task_access(task_id, caller).can_write
    return task_id in caller.task_ids


def _can_read(caller: Caller, row: Any) -> bool:
    if caller.is_owner:
        return True
    if not caller.is_agent or row.agent_id != caller.agent_id or (row.owner_id or None) != (caller.owner_id or None):
        return False
    if row.scope == "personal" and policy.shared_session(caller):
        return False                    # 공유 세션(D582)의 차례에는 주인 쪽 작업 메모가 실리지 않는다 - 그 대화의 과제 블록만이다
    if row.scope == "task" and policy.context_closed(caller, row.task_id):
        return False                    # 컨텍스트 열쇠(D715)의 블록도 주인 쪽 메모다
    place = _place(row)
    if place is not None and place != policy.session_workspace(caller):
        return False                    # 다른 Workspace 의 메모다. 주인의 Personal 블록은 회사 프로젝트의 세션도 읽는다 — 개인 기억과 같다(D564 개정 · D787)
    return row.scope == "personal" or _can_read_task(caller, row.task_id)


def _check_here(row: Any, workspace: Optional[str]) -> None:
    """에이전트는 자기 자리의 블록만 고친다 — Personal 블록에 회사의 글을 적으면 다른 일의 세션이 읽는다."""
    if _place(row) != workspace:
        raise MemoryDenied(ELSEWHERE)


def _row(c: sa.Connection, block_id: Any, *, lock: bool = False) -> Any:
    query = sa.select(B).where(B.c.block_id == _check_id(block_id))
    return c.execute(query.with_for_update() if lock else query).first()


def _readable(c: sa.Connection, caller: Caller, block_id: Any, *, lock: bool = False) -> Any:
    """읽을 수 없는 블록은 없는 것이다 — 남의 id 를 추측해도 있는지 알 수 없다(PRD §8)."""
    row = _row(c, block_id, lock=lock)
    if row is None or not _can_read(caller, row):
        raise MemoryNotFound("No core block with that id")
    return row


def _view(row: Any, *, body: bool) -> dict[str, Any]:
    from backend.memory.store import _iso

    out = {"id": row.block_id, "label": row.label, "scope": row.scope, "agent_id": row.agent_id, "task_id": row.task_id, "workspace_id": _place(row), "mutability": row.mutability,
           "char_limit": int(row.char_limit), "position": int(row.position), "version": int(row.version), "size": len(row.body),
           "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at)}
    return {**out, "body": row.body} if body else out


def _check_room(c: sa.Connection, owner: Optional[str], agent: str, workspace: Optional[str]) -> None:
    """새 블록의 자리 — 에이전트당 개수 상한. 한 자리의 블록만 센다 — Workspace 하나를 채운 것이 다른 Workspace 의 쓰기를 막지 않는다."""
    rows = c.execute(sa.select(B).where(B.c.agent_id == agent, (B.c.owner_id.is_(None) if owner is None else B.c.owner_id == owner))).all()
    if sum(_place(row) == workspace for row in rows) >= AGENT_BLOCKS:
        raise MemoryInvalid(f"An agent can keep at most {AGENT_BLOCKS} core blocks")


def _actor(caller: Caller) -> dict[str, Any]:
    return {"by_agent": caller.agent_id if caller.is_agent else None, "by_user": caller.owner_id, "connection": caller.connection,
            "session_id": caller.session_id, "run_id": caller.run_id}


def _put_revision(c: sa.Connection, block_id: str, version: int, body: str, operation: str, caller: Caller, now: Any) -> None:
    c.execute(sa.insert(V).values(block_id=block_id, version=version, body=body, operation=operation, recorded_at=now, **_actor(caller)))


def _lock_agent(c: sa.Connection, owner: Optional[str], agent: str) -> None:
    """한 에이전트의 블록 쓰기를 한 줄로 세운다 — 개수 상한과 이름 겹침을 같은 잠금으로 잰다. 행 잠금보다 먼저 잡는다. SQLite 는 쓰기 트랜잭션이 이미 하나다."""
    if c.dialect.name == "postgresql":
        c.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"core|{owner or ''}|{agent}"})


def _payload(doc: Mapping[str, Any], partition: str) -> str:
    # 서버가 푼 칸(`partition`)도 내용이다 — `task_id` 를 생략한 쓰기는 지금 묶인 과제로 풀리므로, 다른 run 의 재전송은 같은 요청이 아니다
    fields = {**{k: doc.get(k) for k in ("block_id", "label", "operation", "body", "expected_version", "scope", "task_id")}, "partition": partition}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def write(store: Any, caller: Caller, doc: Any) -> dict[str, Any]:
    """`memory_write(target=core)` — 에이전트가 자기 블록을 만들거나 고친다. 사람은 `create` · `update` 를 쓴다."""
    _writable(caller)
    if not caller.is_agent:
        raise MemoryInvalid("People manage core blocks at /api/memory/core")
    _agent_tier(caller)
    if not caller.agent_id:
        raise MemoryDenied("This key names no agent, so it has no core blocks")
    if not isinstance(doc, dict):
        raise MemoryInvalid("A core write must be a JSON object")
    if set(doc) - AGENT_FIELDS:
        raise MemoryInvalid("A core write holds block_id or label, operation, body, expected_version, scope and task_id. Limits and ownership are set by Nabla")
    operation = doc.get("operation", "replace")
    if operation not in OPERATIONS:
        raise MemoryInvalid("operation must be replace or append for a core block")
    body = _check_text(doc.get("body"))
    expected = _check_version(doc.get("expected_version"))
    request_id = check_request_id(doc.get("request_id"))
    agent = caller.agent_id
    shared = policy.shared_session(caller)
    scope = doc.get("scope", "task" if shared else "personal")
    if scope not in ("personal", "task"):
        raise MemoryInvalid("Core blocks are personal or task memory")
    if shared and scope == "personal":
        raise MemoryDenied(policy.SHARED_SESSION)
    task = check_task_id(doc.get("task_id"))
    legacy_task = None
    if scope == "task":
        task = task or caller.primary_task
        if task is None:
            raise MemoryDenied("This agent is not bound to that task")
        if task_access.is_delegated_task(task):
            decision = task_access.evaluate_task_access(task, caller)
            if not decision.can_write or decision.root_id is None:
                raise MemoryDenied("This agent is not bound to that task")
            legacy_task = task
            task = decision.root_id
        elif task not in caller.task_ids:
            raise MemoryDenied("This agent is not bound to that task")
        if policy.context_closed(caller, task):
            raise MemoryDenied(policy.SHARED_SESSION_CONTEXT)
    elif task is not None:
        raise MemoryInvalid("task_id belongs to scope task")
    label = _check_label(doc["label"]) if doc.get("label") is not None else None
    if doc.get("block_id") is None and label is None:
        raise MemoryInvalid("Give block_id, or label for a new block")
    now = store.now()
    workspace = policy.session_workspace(caller)
    key = _partition(caller.owner_id, agent, scope, task, workspace)
    legacy_hash = (_payload(doc, _partition(caller.owner_id, agent, scope, legacy_task, workspace))
                   if legacy_task and task != legacy_task else None)
    with memdb.writing(store.engine()).begin() as c:
        _lock_agent(c, caller.owner_id, agent)
        answered = store._prior_raw(c, caller, request_id, _payload(doc, key), legacy_hash=legacy_hash)
        if answered is not None:
            # 재전송도 지금 읽을 수 있는 블록에만 답한다 — 쓴 뒤 과제 묶임이 풀렸거나 블록이 지워졌을 수 있다. 라벨로 만든 블록도 같다
            _readable(c, caller, answered["id"])
            return answered
        locks.refuse_copy(c, caller, body)
        row = (_readable(c, caller, doc["block_id"], lock=True) if doc.get("block_id") is not None
               else c.execute(sa.select(B).where(B.c.partition_key == key, B.c.label == label).with_for_update()).first())
        if row is None:
            if expected != 0:
                raise MemoryConflict("There is no such block yet. Use expected_version 0 to create it", current_version=0)
            if operation == "append":
                raise MemoryInvalid("A new block starts with operation replace")
            if len(body) > BLOCK_MAX:
                raise MemoryInvalid(f"A core block holds at most {BLOCK_MAX} characters")
            _check_room(c, caller.owner_id, agent, workspace)
            block_id = "blk_" + uuid.uuid4().hex
            c.execute(sa.insert(B).values(block_id=block_id, partition_key=key, label=label, scope=scope, owner_id=caller.owner_id, agent_id=agent, task_id=task,
                                          mutability="agent_owned", char_limit=BLOCK_MAX, position=0, body=body, version=1, written_by_person=False, created_at=now, updated_at=now))
            _put_revision(c, block_id, 1, body, "create", caller, now)
            result = {"id": block_id, "label": label, "version": 1, "size": len(body), "created": True}
        else:
            _check_here(row, workspace)
            if row.scope == "task" and not _can_write_task(caller, row.task_id):
                raise MemoryDenied("This agent is not bound to that task")
            if row.mutability == "human_locked":
                raise MemoryDenied("A person locked this core block. Agents can only read it")
            if int(row.version) != expected:
                raise MemoryConflict("This core block has changed since you read it. Read it again", current_version=int(row.version))
            text = row.body + "\n" + body if operation == "append" else body
            if len(text) > int(row.char_limit):
                raise MemoryInvalid(f"This core block holds at most {int(row.char_limit)} characters. Replace it with something shorter")
            version = int(row.version) + 1
            c.execute(sa.update(B).where(B.c.block_id == row.block_id).values(body=text, version=version, written_by_person=False, updated_at=now))
            _put_revision(c, row.block_id, version, text, operation, caller, now)
            result = {"id": row.block_id, "label": row.label, "version": version, "size": len(text), "created": False}
        store._remember_raw(c, caller, request_id, _payload(doc, key), operation, result, now)
    store._audit("memory_core_saved", caller, {"id": result["id"], "version": result["version"]}, summary="Core block saved")
    return result


def create(store: Any, caller: Caller, doc: Any) -> dict[str, Any]:
    """사람이 어느 에이전트의 블록을 만든다 — 기본은 잠금(`human_locked`). 켜짐과 상관없이 미리 넣어 둘 수 있다."""
    _writable(caller)
    if caller.is_agent:
        raise MemoryDenied("Agents save core blocks with memory_write")
    if not isinstance(doc, dict) or set(doc) - {"agent_id", "label", "body", "scope", "task_id", "mutability", "char_limit", "position"}:
        raise MemoryInvalid("A core block holds agent_id, label, body, scope, task_id, mutability, char_limit and position")
    from backend.memory.models import check_agent

    agent = check_agent(doc.get("agent_id"))
    if not agent:
        raise MemoryInvalid("agent_id is required")
    label, body = _check_label(doc.get("label")), _check_text(doc.get("body"))
    scope = doc.get("scope", "personal")
    if scope not in ("personal", "task"):
        raise MemoryInvalid("Core blocks are personal or task memory")
    task = check_task_id(doc.get("task_id"))
    if (scope == "task") != (task is not None):
        raise MemoryInvalid("task_id is required for scope task, and only for it")
    if scope == "task" and task_access.is_delegated_task(task):
        task = task_access.root_task_id(task) or task
    mutability = doc.get("mutability", "human_locked")
    if mutability not in MUTABILITY:
        raise MemoryInvalid("mutability must be human_locked or agent_owned")
    limit = _limit(doc.get("char_limit", BLOCK_MAX))
    position = _position(doc.get("position", 0))
    if len(body) > limit:
        raise MemoryInvalid(f"This core block holds at most {limit} characters")
    now = store.now()
    key = _partition(caller.owner_id, agent, scope, task)
    with memdb.writing(store.engine()).begin() as c:
        _lock_agent(c, caller.owner_id, agent)
        if c.execute(sa.select(B.c.block_id).where(B.c.partition_key == key, B.c.label == label)).first() is not None:
            raise MemoryConflict("That agent already has a block with this label")
        _check_room(c, caller.owner_id, agent, None)
        block_id = "blk_" + uuid.uuid4().hex
        c.execute(sa.insert(B).values(block_id=block_id, partition_key=key, label=label, scope=scope, owner_id=caller.owner_id, agent_id=agent, task_id=task, mutability=mutability,
                                      char_limit=limit, position=position, body=body, version=1, written_by_person=True, created_at=now, updated_at=now))
        _put_revision(c, block_id, 1, body, "create", caller, now)
        row = _row(c, block_id)
    store._audit("memory_core_saved", caller, {"id": block_id, "version": 1}, summary="Core block saved")
    return _view(row, body=True)


def _limit(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= BLOCK_MAX:
        raise MemoryInvalid(f"char_limit must be 1 to {BLOCK_MAX}")
    return value


def _position(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise MemoryInvalid("position must be 0 to 100")
    return value


def update(store: Any, caller: Caller, block_id: Any, doc: Any) -> dict[str, Any]:
    """사람의 수정 — 본문 · 이름 · 상한 · 잠금 · 순서. 사람이 저장한 판은 주입의 글꼴 거름을 받지 않는다(PRD §9.2)."""
    _writable(caller)
    if caller.is_agent:
        raise MemoryDenied("Agents save core blocks with memory_write")
    if not isinstance(doc, dict) or set(doc) - {"body", "label", "mutability", "char_limit", "position", "expected_version"}:
        raise MemoryInvalid("A core block update holds body, label, mutability, char_limit, position and expected_version")
    expected = _check_version(doc.get("expected_version"))
    now = store.now()
    with memdb.writing(store.engine()).begin() as c:
        row = _readable(c, caller, block_id)
        _lock_agent(c, row.owner_id, row.agent_id)
        row = _readable(c, caller, block_id, lock=True)
        if int(row.version) != expected:
            raise MemoryConflict("This core block has changed since you read it. Read it again", current_version=int(row.version))
        values: dict[str, Any] = {"updated_at": now, "version": int(row.version) + 1, "written_by_person": True}
        if "label" in doc:
            label = _check_label(doc["label"])
            if c.execute(sa.select(B.c.block_id).where(B.c.partition_key == row.partition_key, B.c.label == label, B.c.block_id != row.block_id)).first() is not None:
                raise MemoryConflict("That agent already has a block with this label")
            values["label"] = label
        if "mutability" in doc:
            if doc["mutability"] not in MUTABILITY:
                raise MemoryInvalid("mutability must be human_locked or agent_owned")
            values["mutability"] = doc["mutability"]
        if "char_limit" in doc:
            values["char_limit"] = _limit(doc["char_limit"])
        if "position" in doc:
            values["position"] = _position(doc["position"])
        text = _check_text(doc["body"]) if "body" in doc else row.body
        if len(text) > int(values.get("char_limit", row.char_limit)):
            raise MemoryInvalid("The text is longer than the limit of this block")
        values["body"] = text
        c.execute(sa.update(B).where(B.c.block_id == row.block_id).values(**values))
        _put_revision(c, row.block_id, values["version"], text, "person", caller, now)
        row = _row(c, row.block_id)
    store._audit("memory_core_saved", caller, {"id": row.block_id, "version": int(row.version)}, summary="Core block saved")
    return _view(row, body=True)


def forget(store: Any, caller: Caller, block_id: Any) -> dict[str, Any]:
    """블록과 그 이력을 지운다 — 사람은 어느 것이든, 에이전트는 자기가 고칠 수 있는 것만."""
    _writable(caller)
    _agent_tier(caller)
    with memdb.writing(store.engine()).begin() as c:
        row = _readable(c, caller, block_id, lock=True)
        if caller.is_agent:
            _check_here(row, policy.session_workspace(caller))
        if caller.is_agent and row.scope == "task" and not _can_write_task(caller, row.task_id):
            raise MemoryDenied("This agent is not bound to that task")
        if caller.is_agent and row.mutability != "agent_owned":
            raise MemoryDenied("A person locked this core block. Agents can only read it")
        c.execute(sa.delete(B).where(B.c.block_id == row.block_id))
    store._audit("memory_core_forgotten", caller, {"id": row.block_id, "version": int(row.version)}, summary="Core block forgotten")
    return {"id": row.block_id, "forgotten": True}


def read(store: Any, caller: Caller, block_id: Any) -> dict[str, Any]:
    if caller.is_member:
        raise MemoryNotFound("No core block with that id")
    _agent_tier(caller)
    with store.engine().connect() as c:
        return _view(_readable(c, caller, block_id), body=True)


def listing(store: Any, caller: Caller, *, agent: Optional[str] = None, include_body: bool = False) -> dict[str, Any]:
    """읽을 수 있는 블록의 목록 — 주입에서 빠진 블록도 여기서 찾아 고칠 수 있다(A5). 권한이 없으면 빈 목록이다."""
    if caller.is_member:
        return {"blocks": []}
    _agent_tier(caller)
    with store.engine().connect() as c:
        query = sa.select(B)
        if caller.is_agent:
            query = query.where(B.c.agent_id == (caller.agent_id or ""))
        elif agent:
            query = query.where(B.c.agent_id == agent)
        rows = [r for r in c.execute(query.order_by(B.c.agent_id, B.c.position, B.c.label)).all() if _can_read(caller, r)]
    return {"blocks": [_view(r, body=include_body) for r in rows]}


def of_session(store: Any, caller: Caller) -> list[dict[str, Any]]:
    """이 세션이 읽는 자기 블록 `{id, label, version, body}` — 자기 자리의 것부터 사람이 정한 순서대로다. 꺼졌거나 에이전트가 아니면 없다. 사람이 쓰지 않은 판 가운데 지시를 뒤집으려는
    글꼴은 뺀다(PRD §9.2 — 스스로 읽으면 그대로 보인다)."""
    if not caller.is_agent or not caller.agent_id or not memory_settings.enabled("core"):
        return []
    with store.engine().connect() as c:
        rows = c.execute(sa.select(B).where(B.c.agent_id == caller.agent_id).order_by(B.c.position, B.c.label)).all()
    found = [row for row in rows if _carried(caller, row)]
    here = {(row.scope, row.task_id, row.label) for row in found if _place(row) is not None}
    readable = [row for row in found if _place(row) is not None]
    readable += [row for row in found if _place(row) is None and (row.scope, row.task_id, row.label) not in here]
    return [{"id": row.block_id, "label": row.label, "version": int(row.version), "body": row.body} for row in readable
            if row.written_by_person or row.mutability != "agent_owned" or not injection_suspect(row.body)]


def for_session(store: Any, caller: Caller, *, room: int = INJECT_MAX) -> list[dict[str, Any]]:
    """`of_session` 가운데 프롬프트에 글째 싣는 블록 — 넘치는 블록은 통째로 뺀다(자르지 않는다)."""
    shown: list[dict[str, Any]] = []
    used = 0
    cap = min(room, INJECT_MAX)
    for block in of_session(store, caller):
        size = len(_rendered(block)) + (1 if shown else 0)         # 프롬프트에 실리는 길이 — 머리와 블록 사이 줄바꿈까지
        # 첫 블록은 본문이 상한 안이면 머리 때문에 빠지지 않는다 — 꽉 찬 블록이 영영 실리지 않으면 쓸모가 없다
        if used + size > cap and (shown or len(block["body"]) > cap):
            continue
        used += size
        shown.append(block)
    return shown


def _carried(caller: Caller, row: Any) -> bool:
    """세션에 실을 블록인가 — 어느 자리의 세션인지 모르면(명부를 못 읽음) 자리가 적힌 블록만 빠진다. 명부의 문제가 꾸러미의 다른 기억까지 끌고 가지 않는다."""
    try:
        return _can_read(caller, row)
    except MemoryUnavailable:
        return False


def _rendered(block: Mapping[str, Any]) -> str:
    return f"### {block['label']} (core block {block['id']}, version {block['version']})\n{block['body']}"


def render(blocks: list[dict[str, Any]]) -> str:
    """꾸러미의 울타리 안에 들어가는 글 — 블록마다 이름과 판."""
    return "\n".join(_rendered(b) for b in blocks)
