"""Task 공유 컨텍스트 권한 검증 계약(Persistent Agent v2 Phase 2).

새 메모리 엔진이나 새 scope 를 만들지 않고 기존 `task` scope 에 안정적인 root Task ID(`task_<32hex>`)를 쓴다.
호출자가 Task ID 를 안다는 이유만으로 읽거나 쓸 수 없어야 하며, 서버가 디스크의 Task 문서 계보(`parent_task`)에서
확인한 허가 참여자만 접근한다:

- **현재 관리자(`manager`, Phase 1 연동)** — root Task 의 관리 책임자. 읽기 · 쓰기 가능. 관리 책임이 다른 에이전트로
  이전되면 이전 관리자의 관리 기반 접근권은 즉시 회수되며, 이전 관리자의 `agent` 메모리나 다른 Task 메모리는 따라가지 않는다.
- **활성 실행자(`assignee` · `executor`)** — 인계·철회되지 않은 현재 실행 Task 의 지정·실제 실행 에이전트 또는 활성 run.
  읽기 · 쓰기 가능.
- **명시적 참여자(`participants`)** — root Task 에 명시적으로 등록된 협업자(`access: "read" | "write"`).
- **최초 요청자 연결(`connection`)** — 기존 연결 계약과의 하위 호환. `manager` 가 없으면 기존과 같이 읽기 · 쓰기,
  다른 `manager` 가 지정된 뒤에는 관리 쓰기 권한 없이 요청자 읽기 가시성만 별도로 판정한다(철회된 연결은 차단).

이 모듈은 코어(OSS)이며 FastAPI · MCP · Pro 모듈을 import 하지 않는다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from backend.memory.models import Caller, normalize_agent_ref

_DELEGATED_TASK = re.compile(r"^task_[0-9a-f]{32}$")
CHAIN_MAX = 50
# 실행자 권한은 실제로 실행·대기 중인 Task 에만 부여한다 — 완료·실패·중단·거절·철회·미승인·인계된 Task 의 이전 담당자에게 권한이 남지 않는다.
ACTIVE_EXECUTION_STATUSES = frozenset({"running", "waiting"})
TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "stopped", "rejected", "withdrawn", "timeout", "parse_error"})


@dataclass(frozen=True)
class TaskPermissions:
    """root Task 하나의 서버 확인 참여자 권한 요약."""

    root_id: str
    lineage_ids: frozenset[str]
    manager: Optional[str]
    executors: frozenset[str]
    explicit_read: frozenset[str]
    explicit_write: frozenset[str]
    requester_connections: frozenset[str]
    active_run_ids: frozenset[str]
    inactive_run_ids: frozenset[str]
    active_engine_tasks: frozenset[tuple[str, str]]
    owner_id: Optional[str] = None
    tenant_invalid: bool = False


@dataclass(frozen=True)
class TaskAccessDecision:
    can_read: bool
    can_write: bool
    role: Optional[str] = None
    root_id: Optional[str] = None


def is_delegated_task(task_id: Any) -> bool:
    return isinstance(task_id, str) and bool(_DELEGATED_TASK.fullmatch(task_id))


def extract_agent_ref(value: Any, *, default_kind: str = "personal") -> Optional[str]:
    """Task 문서의 `manager`(Phase 1 `{kind: "personal_agent" | "agent", id: ...}` 포함) · `executor` · `assignee` · `participants` 항목 → 정규화된 `personal:<id>` 또는 `roster:<id>`."""
    if value is None:
        return None
    if isinstance(value, str):
        return normalize_agent_ref(value, kind=default_kind)
    if isinstance(value, dict):
        for key in ("ref", "agent_ref", "owner_agent_id"):
            found = normalize_agent_ref(value.get(key))
            if found:
                return found
        kind = value.get("kind")
        ident = value.get("id")
        if kind in ("personal", "personal_agent") and isinstance(ident, str):
            return normalize_agent_ref(ident, kind="personal")
        if kind in ("roster", "agent", "roster_agent") and isinstance(ident, str):
            return normalize_agent_ref(ident, kind="roster")
        if isinstance(value.get("personal_agent"), str):
            return normalize_agent_ref(value["personal_agent"], kind="personal")
        if isinstance(value.get("agent_id"), str):
            return normalize_agent_ref(value["agent_id"], kind="roster")
        if isinstance(value.get("agent"), (str, dict)):
            return extract_agent_ref(value["agent"], default_kind=default_kind)
    return None


def _read_task_file(path: Path) -> Optional[dict[str, Any]]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("id") != path.stem:
        return None
    return doc


def _load_all_tasks() -> dict[str, dict[str, Any]]:
    """지금의 위임 Task 문서 전부. 여러 판정이 함께 쓰는 문서라 고치지 않는다(`task_files.shared` - 부를 때마다 파일이 바뀌었는지 재고, 바뀐 것만 다시 연다)."""
    from backend import task_files, tasks

    try:
        docs, _unreadable = task_files.shared(tasks.tasks_dir())
    except OSError:
        return {}
    return {tid: doc for tid, doc in docs.items() if is_delegated_task(tid)}


def task_exists(task_id: Any, *, _all: Optional[dict[str, dict[str, Any]]] = None) -> bool:
    if not is_delegated_task(task_id):
        return False
    if _all is not None:
        return task_id in _all
    from backend import tasks

    path = tasks.task_path(task_id)
    return path is not None and path.is_file() and _read_task_file(path) is not None


def _root_in_map(task_id: str, docs: dict[str, dict[str, Any]]) -> Optional[str]:
    if task_id not in docs:
        return None
    cur = task_id
    seen = {cur}
    for _ in range(CHAIN_MAX):
        parent = docs[cur].get("parent_task")
        if parent is None:
            return cur
        if not is_delegated_task(parent) or parent in seen or parent not in docs:
            return None
        seen.add(parent)
        cur = parent
    return None


class Lineage:
    """Task 문서 한 벌(`docs`)에서 한 번 짓는 계보 조회표 — 판정 하나가(또는 같은 문서 한 벌로 하는 판정 여럿이) 함께 쓴다.

    예전에는 root 를 물을 때마다 `parent_task` 사슬을 처음부터 걸었고, 권한을 물을 때마다 **모든** 문서의 사슬을 다시 걸어 그 root 의 계보를 모았다.
    읽을 수 있는 과제를 모으는 판정(`authorized_read_task_ids`)은 root 마다 그 일을 두 번 했으므로 문서 N 개에 사슬 걷기가 N² 번이었다. 여기서는 문서마다
    사슬을 한 번만 걷고(`root_of`), 계보를 한 번만 모으고(`members`), root 마다 권한 요약을 한 번만 짓는다(`permissions`).

    **규칙은 하나도 바꾸지 않는다.** `root_of` 의 답은 `_root_in_map` 의 답과 같다 — 사슬이 끊겼거나(없는 부모 · 위임 Task 가 아닌 값) 돌거나 `CHAIN_MAX` 를
    넘으면 root 가 없고, root 가 없는 Task 는 어느 계보에도 들지 않으며 누구에게도 열리지 않는다(닫는 쪽). 연결의 철회(`_connection_revoked`)는 기억해 두지 않고
    판정마다 다시 읽는다.

    이 표는 `docs` 를 읽은 그 순간의 것이다. 판정이 끝나면 버린다 — 오래 들고 있으면 그사이 바뀐 Task(관리 책임 이전 · 인계 · 참여자 철회)를 모른다.
    """

    __slots__ = ("docs", "_resolved", "_members", "_permissions")

    def __init__(self, docs: dict[str, dict[str, Any]]):
        self.docs = docs
        self._resolved: dict[str, Optional[tuple[str, int]]] = {}       # Task id → (root id, root 까지의 걸음 수). root 가 없으면 None
        self._members: Optional[dict[str, list[dict[str, Any]]]] = None
        self._permissions: dict[str, TaskPermissions] = {}

    def root_of(self, task_id: Any) -> Optional[str]:
        """`_root_in_map(task_id, docs)` 와 같은 답. 한 번 걸은 사슬은 다시 걷지 않는다."""
        if task_id not in self.docs:
            return None
        found = self._resolve(task_id)
        return found[0] if found is not None else None

    def _resolve(self, task_id: str) -> Optional[tuple[str, int]]:
        """`task_id` 에서 위로 걸으며, 이미 푼 문서를 만나거나 사슬이 끝나는 데까지의 문서를 한꺼번에 푼다. `_root_in_map` 은 자기에서 root 까지
        `CHAIN_MAX - 1` 걸음 안일 때만 root 를 낸다 — 그보다 먼 문서는 사슬이 멀쩡해도 root 가 없다."""
        resolved, docs = self._resolved, self.docs
        if task_id in resolved:
            return resolved[task_id]
        parent = docs[task_id].get("parent_task")
        if parent is None:
            # 부모가 없는 문서가 root 다(없는 칸과 null 만 — 빈 글 · 0 은 틀린 값이다). 대부분의 Task 가 여기서 끝난다 — 걸을 사슬이 없다
            resolved[task_id] = (task_id, 0)
            return resolved[task_id]
        path = [task_id]
        walking = {task_id}
        top: Optional[tuple[str, int]]
        while True:                                                     # `parent` 는 `path[-1]` 의 부모이고 None 이 아니다
            if not is_delegated_task(parent) or parent in walking or parent not in docs:
                top = None                                              # 틀린 부모 · 도는 사슬 · 없는 부모 — 이 사슬의 문서는 모두 root 가 없다
                break
            if parent in resolved:
                above = resolved[parent]
                top = None if above is None or above[1] + 1 >= CHAIN_MAX else (above[0], above[1] + 1)
                break
            path.append(parent)
            walking.add(parent)
            parent = docs[parent].get("parent_task")
            if parent is None:
                top = (path[-1], 0)
                break
        resolved[path[-1]] = top
        for tid in reversed(path[:-1]):
            top = None if top is None or top[1] + 1 >= CHAIN_MAX else (top[0], top[1] + 1)
            resolved[tid] = top
        return resolved[task_id]

    def members(self) -> dict[str, list[dict[str, Any]]]:
        """root id → 그 계보의 문서(`docs` 의 순서 그대로). root 가 없는 문서는 어디에도 들지 않는다."""
        if self._members is None:
            groups: dict[str, list[dict[str, Any]]] = {}
            resolve = self._resolve
            for tid, doc in self.docs.items():
                found = resolve(tid)
                if found is not None:
                    groups.setdefault(found[0], []).append(doc)
            self._members = groups
        return self._members

    def permissions(self, task_id: Any) -> Optional[TaskPermissions]:
        """`task_permissions` 의 답 — 그 Task 가 든 계보의 권한 요약. root 마다 한 번 짓는다. 위임 Task 가 아니거나 root 가 없으면 None."""
        if not is_delegated_task(task_id):
            return None
        root_id = self.root_of(task_id)
        if root_id is None:
            return None
        if root_id not in self._permissions:
            self._permissions[root_id] = _permissions_of(root_id, self.docs[root_id], self.members()[root_id])
        return self._permissions[root_id]

    def evaluate(self, task_id: Any, caller: Caller) -> TaskAccessDecision:
        """`evaluate_task_access` 의 판정 — 이 표의 문서로 잰다."""
        if not is_delegated_task(task_id):
            return TaskAccessDecision(can_read=False, can_write=False)
        return _decide(self.permissions(task_id), caller)

    def readable_ids(self, caller: Caller) -> frozenset[str]:
        """`authorized_read_task_ids` 의 답 — 에이전트 호출자가 읽을 수 있는 계보의 Task id 전부. 계보마다 한 번만 판정한다."""
        if not caller.is_agent:
            return frozenset()
        allowed: set[str] = set()
        for root_id in self.members():
            if self.evaluate(root_id, caller).can_read:
                perms = self.permissions(root_id)
                if perms is not None:
                    allowed.update(perms.lineage_ids)
                else:
                    allowed.add(root_id)
        return frozenset(allowed)


def root_task_id(task_id: Any, *, _all: Optional[dict[str, dict[str, Any]]] = None) -> Optional[str]:
    """위임 Task ID → 계보(`parent_task`)의 안정적인 root Task ID. 디스크에 Task 가 없으면 None."""
    if not is_delegated_task(task_id):
        return None
    docs = _all if _all is not None else _load_all_tasks()
    return _root_in_map(task_id, docs)


def _parse_participants(root_doc: dict[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
    """root Task 의 명시적 참여자 목록 → (read_only, read_write) 집합."""
    reads: set[str] = set()
    writes: set[str] = set()
    for field in ("participants", "shared_context_participants", "context_participants"):
        raw = root_doc.get(field)
        if not isinstance(raw, list):
            continue
        for item in raw:
            if isinstance(item, str):
                ref = extract_agent_ref(item)
                if ref:
                    writes.add(ref)
            elif isinstance(item, dict):
                if item.get("revoked") is True or item.get("revoked_at"):
                    continue
                ref = extract_agent_ref(item)
                if not ref:
                    continue
                access = str(item.get("access") or "").strip().lower()
                if access == "read" or item.get("read_only") is True:
                    reads.add(ref)
                elif access in ("", "write", "read_write"):
                    writes.add(ref)
    return frozenset(reads - writes), frozenset(writes)


def _is_active_execution(doc: dict[str, Any]) -> bool:
    """실행자 권한을 부여할 활성 실행 Task 인가 — `running` · `waiting` 이고 인계(`handed_off_to`)되지 않아야 한다."""
    return doc.get("status") in ACTIVE_EXECUTION_STATUSES and not doc.get("handed_off_to")


def _active_engine_executor(doc: dict[str, Any]) -> Optional[tuple[str, str]]:
    runner = doc.get("runner")
    if not isinstance(runner, dict) or runner.get("kind") != "engine":
        return None
    from backend import task_threads

    runs = doc.get("runs") or []
    if doc.get("handed_off_to") or (runs and isinstance(runs[-1], dict) and runs[-1].get("stop_requested_at")):
        return None
    if not _is_active_execution(doc) and not (doc.get("status") == "requested" and task_threads.live_start(doc)):
        return None
    agent = task_threads.memory_agent(runner)
    return (doc["id"], agent) if agent else None


def _active_executors(lineage: list[dict[str, Any]]) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """Task 의 현재 run 만 실행자 권한을 얻는다. 옛 실행 줄에는 status 칸이 없을 수 있다."""
    executors: set[str] = set()
    run_ids: set[str] = set()
    inactive_ids: set[str] = set()
    for doc in lineage:
        active = _is_active_execution(doc)
        runs = doc.get("runs")
        if active:
            runner = doc.get("runner")
            target = runner.get("target") if isinstance(runner, dict) else None
            for candidate in (doc.get("executor"), doc.get("assignee"), doc.get("target"), target):
                ref = extract_agent_ref(candidate, default_kind="roster")
                if ref:
                    executors.add(ref)
        if isinstance(runs, list):
            for index, entry in enumerate(runs):
                if not isinstance(entry, dict):
                    continue
                rid = entry.get("run_id")
                current = (active and index == len(runs) - 1 and not entry.get("stop_requested_at")
                           and entry.get("status") not in TERMINAL_RUN_STATUSES)
                if isinstance(rid, str) and rid:
                    (run_ids if current else inactive_ids).add(rid)
                if current:
                    ex = extract_agent_ref(entry.get("executor") or entry.get("agent_id"), default_kind="roster")
                    if ex:
                        executors.add(ex)
    return frozenset(executors), frozenset(run_ids - inactive_ids), frozenset(inactive_ids)


def task_owner_id(doc: Any) -> tuple[Optional[str], bool]:
    """Task 문서의 D550 소유 구역(`owner_id`, None 은 로컬 주인)과 구역 손상 여부(`invalid`)를 푼다."""
    from backend import tasks

    if not isinstance(doc, dict):
        return None, True
    conn_id = doc.get("connection")
    connection_owner = None
    if conn_id is not None:
        try:
            conn = tasks.get_connection(conn_id)
            if conn is None:
                return None, True
            connection_owner = tasks.connection_memory_owner(conn)
        except (OSError, ValueError):
            return None, True
    if "owner_id" in doc and doc["owner_id"] is not None:
        raw = doc["owner_id"]
        if not isinstance(raw, str) or not raw.strip():
            return None, True
        return raw, conn_id is not None and raw != connection_owner
    if "tenant" in doc and doc["tenant"] is not None:
        tenant = doc["tenant"]
        if not tasks.valid_tenant(tenant):
            return None, True
        owner = "tenant:" + tenant
        return owner, conn_id is not None and owner != connection_owner
    return connection_owner, False


def task_permissions(task_id: Any, *, _all: Optional[dict[str, dict[str, Any]]] = None) -> Optional[TaskPermissions]:
    """Task 계보의 root Task 기준 서버 확인 권한 정보를 계산한다. 없는 Task 면 None."""
    if not is_delegated_task(task_id):
        return None
    return Lineage(_all if _all is not None else _load_all_tasks()).permissions(task_id)


def _permissions_of(root_id: str, root_doc: dict[str, Any], lineage: list[dict[str, Any]]) -> TaskPermissions:
    """root Task 와 그 계보의 문서(`Lineage.members`) → 권한 요약."""
    owner_id, tenant_invalid = task_owner_id(root_doc)
    for doc in lineage:
        if doc is root_doc:
            continue
        doc_owner, doc_invalid = task_owner_id(doc)
        if doc_invalid or doc_owner != owner_id:
            tenant_invalid = True
            break
    manager = extract_agent_ref(root_doc.get("manager"), default_kind="personal")
    executors, active_run_ids, inactive_run_ids = _active_executors(lineage)
    explicit_read, explicit_write = _parse_participants(root_doc)
    requesters = frozenset(
        str(d["connection"]) for d in lineage if isinstance(d.get("connection"), str) and d.get("connection")
    )
    return TaskPermissions(
        root_id=root_id,
        lineage_ids=frozenset(str(d["id"]) for d in lineage if d.get("id")),
        manager=manager,
        executors=executors,
        explicit_read=explicit_read,
        explicit_write=explicit_write,
        requester_connections=requesters,
        active_run_ids=active_run_ids,
        inactive_run_ids=inactive_run_ids,
        active_engine_tasks=frozenset(binding for doc in lineage if (binding := _active_engine_executor(doc)) is not None),
        owner_id=owner_id,
        tenant_invalid=tenant_invalid,
    )


def _connection_revoked(conn_id: str) -> bool:
    from backend import tasks

    conn = tasks.get_connection(conn_id)
    return conn is None or bool(conn.get("revoked_at"))


def evaluate_task_access(task_id: Any, caller: Caller, *, _all: Optional[dict[str, dict[str, Any]]] = None) -> TaskAccessDecision:
    """호출자가 해당 위임 Task 공유 컨텍스트를 읽고 쓸 수 있는지 서버 기준으로 판정한다(fail-closed + D550 테넌트 일치 필수)."""
    if not is_delegated_task(task_id):
        return TaskAccessDecision(can_read=False, can_write=False)
    return _decide(task_permissions(task_id, _all=_all), caller)


def _decide(perms: Optional[TaskPermissions], caller: Caller) -> TaskAccessDecision:
    """계보의 권한 요약과 호출자 → 판정. 요약이 없거나(없는 Task · 끊긴 계보) 소유 구역이 어긋나면 누구에게도 닫힌다."""
    if perms is None or perms.tenant_invalid:
        return TaskAccessDecision(can_read=False, can_write=False)
    if caller.is_owner:
        return TaskAccessDecision(can_read=True, can_write=not caller.read_only, role="owner", root_id=perms.root_id)
    if not caller.is_agent:
        return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)
    # D550 테넌트 격리 — Task 소유 구역(None = 로컬 주인, 또는 `tenant:<id>`)과 호출자의 `owner_id` 가 정확히 일치해야 한다.
    if caller.owner_id != perms.owner_id:
        return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)
    if caller.run_id and caller.run_id in perms.inactive_run_ids:
        return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)

    agent_ref = caller.canonical_agent_id
    can_write_flag = not caller.read_only
    if caller.engine_task_id and caller.agent_id and (caller.engine_task_id, caller.agent_id) in perms.active_engine_tasks:
        return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="executor", root_id=perms.root_id)
    if agent_ref:
        if perms.manager and agent_ref == perms.manager:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="manager", root_id=perms.root_id)
        if agent_ref in perms.executors:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="executor", root_id=perms.root_id)
        if agent_ref in perms.explicit_write:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="participant", root_id=perms.root_id)
        if agent_ref in perms.explicit_read:
            return TaskAccessDecision(can_read=True, can_write=False, role="participant", root_id=perms.root_id)

    if caller.run_id and caller.run_id in perms.active_run_ids:
        return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="executor", root_id=perms.root_id)

    # 엔진 연결은 여러 스레드와 에이전트가 함께 쓴다. 위임 실행은 위의 서버 기록으로 확인한다.
    if (caller.connection and not (caller.session_id or "").startswith("engine:")
            and caller.connection in perms.requester_connections and not _connection_revoked(caller.connection)):
        # Phase 1: `manager` 가 다른 에이전트로 설정(또는 이전)된 경우, 기존 요청자 연결은 관리 쓰기 권한을 잃고 요청자 읽기 가시성만 남는다.
        if perms.manager is None:
            return TaskAccessDecision(can_read=True, can_write=can_write_flag, role="requester", root_id=perms.root_id)
        return TaskAccessDecision(can_read=True, can_write=False, role="requester", root_id=perms.root_id)

    return TaskAccessDecision(can_read=False, can_write=False, root_id=perms.root_id)


def authorized_read_task_ids(caller: Caller, *, _all: Optional[dict[str, dict[str, Any]]] = None) -> frozenset[str]:
    """호출자가 읽을 수 있는 모든 위임 Task 의 root Task ID(및 계보 내 기존 행 호환 ID) 집합."""
    if not caller.is_agent:
        return frozenset()
    docs = _all if _all is not None else _load_all_tasks()
    if not docs:
        return frozenset()
    return Lineage(docs).readable_ids(caller)


def describe_participants(perms: TaskPermissions) -> dict[str, Any]:
    """사람(PC 주인)이 보는 Task 공유 컨텍스트 참여자 요약."""
    return {
        "root_task_id": perms.root_id,
        "manager": perms.manager,
        "executors": sorted(perms.executors),
        "participants": [
            *({"agent": a, "access": "write"} for a in sorted(perms.explicit_write)),
            *({"agent": a, "access": "read"} for a in sorted(perms.explicit_read)),
        ],
    }
