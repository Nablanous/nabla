"""Tenant-scoped read adapters (`SnapshotSource`) and mutation sink (`MutationSink`) for AWS canonical stores.

Security guarantees:
- Every read adapter filters strictly by `ReadScope` derived from the server's
  authenticated `DevicePrincipal` (never from client request bodies).
- Local PC owner memory (`owner_id IS NULL`) is NEVER exported; only explicit
  `tenant:<tenant>` memory is readable.
- Connections listed in `scope.allowed_connections` are double-checked against
  their canonical `tenant` field in `inbox/connections/` so a misconfigured
  device principal can never read another tenant's connections, agents, reports,
  tasks, updates, or messages.
- Same-tenant isolation for agent-private state:
  - `CoreStateSnapshotSource` reads ONLY `agent_id in scope.allowed_core_agents`.
  - `MessagesSnapshotSource` reads ONLY `conn_id in (allowed_connections & allowed_message_connections)`
    using read-only folding (`network_mail._read_rows` + `_fold`) without side effects.
- Local host absolute paths in tasks are stripped before export; only workspace
  aliases are returned.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import math
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable, Mapping, Optional

import sqlalchemy as sa

from backend import db, network_mail, pa_confirmation, reports, safepath, team_compat, tasks, updates_cursor
from backend.db import memory_core_blocks as CORE_B
from backend.db import memory_entries as MEM_E
from backend.db import memory_revisions as MEM_R
from backend.memory.models import (
    Caller,
    MemoryConflict,
    MemoryDenied,
    MemoryInvalid,
    MemoryNotFound,
    MemoryUnavailable,
    WriteRequest,
)
from backend.memory.store import MemoryStore
from backend.personal_sync.protocol import (
    DATASET_AGENTS,
    DATASET_CORE_STATE,
    DATASET_DISPATCH,
    DATASET_MEMORY,
    DATASET_MESSAGES,
    DATASET_REPORTS,
    DATASET_TASKS,
    DATASET_UPDATES,
    MAX_SNAPSHOT_ITEMS,
    MAX_SNAPSHOT_BYTES,
    PROPOSAL_MEMORY_ADD,
    PROPOSAL_MEMORY_REPLACE,
    DevicePrincipal,
    ProposalRequest,
    ReadScope,
    SnapshotItem,
    SnapshotSource,
    SyncConflictError,
    SyncError,
    SyncForbiddenError,
    SyncInvalidError,
    SyncNotFoundError,
    body_fingerprint,
    sha256_hex,
)
from backend.personal_sync.store import SyncStore

_SOURCE_BOUNDS = contextvars.ContextVar("personal_sync_source_bounds", default=(MAX_SNAPSHOT_ITEMS, MAX_SNAPSHOT_BYTES))
# 정본 파일의 테넌트 색인이 없는 Phase A에서도 전체 탐색 자체는 유한하게 한다.
# 이 탐색 상한은 테넌트별 snapshot/read 예산과 별개다.
MAX_CANONICAL_SCAN_FILES = 100_000
MAX_CANONICAL_SCAN_BYTES = 256 * 1024 * 1024
MAX_CANONICAL_DOCUMENT_BYTES = MAX_SNAPSHOT_BYTES


@contextlib.contextmanager
def source_bounds(max_items: int, max_bytes: int):
    token = _SOURCE_BOUNDS.set((max_items, max_bytes))
    try:
        yield
    finally:
        _SOURCE_BOUNDS.reset(token)


def _source_too_large() -> SyncError:
    return SyncError("Canonical dataset exceeds read budget", status=413, code="snapshot_too_large")


class _BoundedItems(list):
    def __init__(self):
        super().__init__()
        self._bytes = 0

    def append(self, item: SnapshotItem) -> None:
        max_items, max_bytes = _SOURCE_BOUNDS.get()
        self._bytes += len(json.dumps(item.to_dict(), ensure_ascii=False).encode("utf-8"))
        if len(self) >= max_items or self._bytes > max_bytes:
            raise _source_too_large()
        super().append(item)


def _bounded_rows(conn, stmt):
    """행을 한꺼번에 가져오지 않고 누적 예산 안에서만 물질화한다."""
    max_items, max_bytes = _SOURCE_BOUNDS.get()
    rows = []
    total = 0
    for row in conn.execution_options(stream_results=True, max_row_buffer=1).execute(stmt.limit(max_items + 1)).yield_per(1):
        total += sum(len(str(value).encode("utf-8")) for value in row if value is not None)
        if len(rows) >= max_items or total > max_bytes:
            raise _source_too_large()
        rows.append(row)
    return rows


def _bounded_documents(directory: Path, *, allowed: Callable[[dict[str, Any]], bool],
                       prefix: str = "", monthly: bool = False):
    """전체 파일 탐색과 권한 확인 후 해당 tenant 자료의 예산을 따로 잰다."""
    max_items, max_bytes = _SOURCE_BOUNDS.get()
    scanned = scan_bytes = matched = matched_bytes = 0

    def scan_limit() -> SyncError:
        return SyncError("Canonical file scan budget reached", status=503, code="canonical_scan_limit")

    def scan(folder: Path, *, descend: bool):
        nonlocal scanned, scan_bytes, matched, matched_bytes
        if not folder.is_dir():
            return
        with os.scandir(folder) as entries:
            for entry in entries:
                scanned += 1
                if scanned > MAX_CANONICAL_SCAN_FILES:
                    raise scan_limit()
                path = Path(entry.path)
                if (entry.is_dir(follow_symlinks=False) and descend
                        and re.fullmatch(r"\d{4}-\d{2}", entry.name) and safepath.inside(directory, path)):
                    yield from scan(path, descend=False)
                    continue
                if (not entry.is_file(follow_symlinks=False) or not entry.name.startswith(prefix)
                        or path.suffix != ".json" or not safepath.inside(directory, path)):
                    continue
                try:
                    with path.open("rb") as handle:
                        read_limit = min(MAX_CANONICAL_DOCUMENT_BYTES, MAX_CANONICAL_SCAN_BYTES - scan_bytes)
                        raw = handle.read(read_limit + 1)
                except OSError:
                    continue
                scan_bytes += len(raw)
                if len(raw) > read_limit:
                    raise scan_limit()
                try:
                    doc = json.loads(raw)
                except (UnicodeError, ValueError, RecursionError):
                    continue
                if isinstance(doc, dict) and doc.get("id") == path.stem and allowed(doc):
                    matched += 1
                    matched_bytes += len(raw)
                    if matched > max_items or matched_bytes > max_bytes:
                        raise _source_too_large()
                    yield doc

    yield from scan(directory, descend=monthly)


def _connection_allowed(doc: dict[str, Any], conns) -> bool:
    cid = doc.get("connection")
    return isinstance(cid, str) and cid in conns


def _bounded_mail_rows(path: Optional[Path]) -> list[dict[str, Any]]:
    if path is None:
        return []
    max_items, max_bytes = _SOURCE_BOUNDS.get()
    rows = []
    used = count = 0
    try:
        with path.open("rb") as handle:
            while line := handle.readline(max_bytes - used + 1):
                used += len(line)
                count += 1
                if used > max_bytes or count > max_items:
                    raise _source_too_large()
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    return rows


_TASK_HOST_ONLY_FIELDS = frozenset({
    "workspace",
    "workspace_path",
    "resolved_workspace",
    "cwd",
    "host_path",
    "local_path",
})


def _looks_like_absolute_path(value: str) -> bool:
    if not value:
        return False
    return PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute()


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds").replace("+00:00", "Z")
    return str(value)


def _decode_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except ValueError:
            pass
    return []


def _tenant_connections(scope: ReadScope, *, restrict_to: Optional[frozenset[str]] = None) -> set[str]:
    """Return active personal connection IDs verified to belong to `scope.tenant` and allowed by scope."""
    allowed = scope.allowed_connections if restrict_to is None else (scope.allowed_connections & restrict_to)
    if not allowed:
        return set()
    matched: set[str] = set()
    for cid in allowed:
        conn = tasks.get_connection(cid)
        if conn is None:
            continue
        if conn.get("kind") != "personal" or conn.get("revoked_at"):
            continue
        try:
            owner = tasks.connection_memory_owner(conn)
        except ValueError:
            continue
        if owner == scope.memory_owner:
            matched.add(cid)
    return matched



def effective_principal(principal: DevicePrincipal) -> DevicePrincipal:
    """현재 정본 연결 소유권을 매번 검증해 frozen snapshot 권한에도 결합한다."""
    scope = principal.to_read_scope(DATASET_AGENTS)
    conns = frozenset(_tenant_connections(scope))
    bindings = []
    if conns:
        bindings = sorted((str(doc["id"]), str(doc["connection"])) for doc in _bounded_documents(
            reports.personal_dir(), allowed=lambda doc: _connection_allowed(doc, conns),
        ))
    return replace(
        principal,
        authority_revision=body_fingerprint(bindings),
        allowed_connections=conns,
        allowed_message_connections=principal.allowed_message_connections & conns,
    )


def _sanitize_task(doc: Mapping[str, Any]) -> dict[str, Any]:
    """Strip host-only local filesystem paths from a task record before syncing.

    Preserves portable `workspace_ref` while removing `workspace` (absolute path in
    `backend/tasks.py`) and any other absolute host path field.
    """
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if k in _TASK_HOST_ONLY_FIELDS:
            continue
        if isinstance(v, dict):
            out[k] = _sanitize_task(v)
        elif isinstance(v, list):
            out[k] = [
                _sanitize_task(item) if isinstance(item, dict)
                else (None if isinstance(item, str) and _looks_like_absolute_path(item) else item)
                for item in v
            ]
        elif isinstance(v, str) and _looks_like_absolute_path(v):
            continue
        else:
            out[k] = v
    return out


class MemorySnapshotSource:
    """Tenant-shared personal memory snapshot adapter (`owner_id == 'tenant:<tenant>'`)."""

    dataset = DATASET_MEMORY

    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        eng = self._store.engine()
        with eng.connect() as conn:
            stmt = (
                sa.select(
                    MEM_E.c.id,
                    MEM_E.c.scope,
                    MEM_E.c.owner_id,
                    MEM_E.c.kind,
                    MEM_E.c.status,
                    MEM_E.c.body,
                    MEM_E.c.tags,
                    MEM_E.c.importance,
                    MEM_E.c.support,
                    MEM_E.c.origin,
                    MEM_E.c.by_agent,
                    MEM_E.c.connection,
                    MEM_E.c.version,
                    MEM_E.c.latest_revision_id,
                    MEM_E.c.created_at,
                    MEM_E.c.updated_at,
                    MEM_E.c.retired_at,
                    MEM_R.c.body.label("rev_body"),
                    MEM_R.c.status.label("rev_status"),
                    MEM_R.c.tags.label("rev_tags"),
                    MEM_R.c.importance.label("rev_importance"),
                )
                .select_from(MEM_E.outerjoin(MEM_R, MEM_R.c.revision_id == MEM_E.c.latest_revision_id))
                .where(
                    MEM_E.c.scope == "personal",
                    MEM_E.c.owner_id == scope.memory_owner,
                    MEM_E.c.purged_at.is_(None),
                )
                .order_by(MEM_E.c.id.asc())
            )
            rows = _bounded_rows(conn, stmt)

        items: list[SnapshotItem] = _BoundedItems()
        for row in rows:
            body = row.rev_body if row.rev_body is not None else row.body
            status = row.rev_status if row.rev_status is not None else row.status
            tags = _decode_tags(row.rev_tags if row.rev_tags is not None else row.tags)
            importance = float(row.rev_importance if row.rev_importance is not None else row.importance)
            version = int(row.version)
            payload = {
                "id": str(row.id),
                "scope": str(row.scope),
                "kind": str(row.kind),
                "status": str(status),
                "body": str(body),
                "tags": tags,
                "importance": importance,
                "support": int(row.support),
                "origin": str(row.origin),
                "by_agent": row.by_agent,
                "connection": row.connection,
                "version": version,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
                "retired_at": _iso(row.retired_at),
            }
            revision = f"v{version}:{row.latest_revision_id or ''}"
            items.append(SnapshotItem(item_id=str(row.id), revision=revision, payload=payload))
        return items


class AgentsSnapshotSource:
    """Personal agent definitions & duties scoped to verified tenant connections."""

    dataset = DATASET_AGENTS

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        conns = _tenant_connections(scope)
        if not conns:
            return []
        items: list[SnapshotItem] = _BoundedItems()
        for doc in _bounded_documents(reports.personal_dir(), allowed=lambda doc: _connection_allowed(doc, conns)):
            aid = str(doc["id"])
            revision = f"{doc.get('updated_at') or ''}:{body_fingerprint(doc)[:16]}"
            items.append(SnapshotItem(item_id=aid, revision=revision, payload=dict(doc)))
        items.sort(key=lambda it: it.item_id)
        return items


class CoreStateSnapshotSource:
    """Agent-scoped core memory blocks strictly limited to `scope.allowed_core_agents`.

    Same-tenant devices NEVER receive core blocks for agents not explicitly listed
    in `scope.allowed_core_agents`. Local owner (`owner_id IS NULL`) blocks are never returned.
    """

    dataset = DATASET_CORE_STATE

    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        if not scope.allowed_core_agents:
            return []
        eng = self._store.engine()
        agents = sorted(scope.allowed_core_agents)
        with eng.connect() as conn:
            stmt = (
                sa.select(CORE_B)
                .where(
                    CORE_B.c.owner_id == scope.memory_owner,
                    CORE_B.c.scope == "personal",
                    CORE_B.c.agent_id.in_(agents),
                )
                .order_by(CORE_B.c.block_id.asc())
            )
            rows = _bounded_rows(conn, stmt)

        items: list[SnapshotItem] = _BoundedItems()
        for row in rows:
            version = int(row.version)
            payload = {
                "id": str(row.block_id),
                "label": str(row.label),
                "scope": str(row.scope),
                "agent_id": str(row.agent_id),
                "mutability": str(row.mutability),
                "char_limit": int(row.char_limit),
                "position": int(row.position),
                "version": version,
                "body": str(row.body),
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }
            items.append(SnapshotItem(item_id=str(row.block_id), revision=f"v{version}", payload=payload))
        return items


class ReportsSnapshotSource:
    """Personal agent reports scoped to agents bound to verified tenant connections.

    Verifies BOTH `personal_agent == agent_id` AND `connection == agent['connection']`
    (matching `reports.collect_updates`) so historical reports from a deleted agent ID
    bound to a different connection/tenant can never leak.
    """

    dataset = DATASET_REPORTS

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        conns = _tenant_connections(scope)
        if not conns:
            return []
        agent_to_conn = {
            str(doc["id"]): str(doc["connection"])
            for doc in _bounded_documents(reports.personal_dir(), allowed=lambda doc: _connection_allowed(doc, conns))
        }
        if not agent_to_conn:
            return []
        def report_allowed(doc: dict[str, Any]) -> bool:
            aid = doc.get("personal_agent")
            return isinstance(aid, str) and aid in agent_to_conn and doc.get("connection") == agent_to_conn[aid]
        items: list[SnapshotItem] = _BoundedItems()
        for doc in _bounded_documents(reports.reports_dir(), prefix="rpt_", monthly=True, allowed=report_allowed):
            rid = str(doc["id"])
            revision = f"{doc.get('updated_at') or doc.get('created_at') or ''}:{body_fingerprint(doc)[:16]}"
            items.append(SnapshotItem(item_id=rid, revision=revision, payload=dict(doc)))
        items.sort(key=lambda it: it.item_id)
        return items


class TasksSnapshotSource:
    """Tasks scoped to verified tenant connections, stripped of host-only paths."""

    dataset = DATASET_TASKS

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        conns = _tenant_connections(scope)
        if not conns:
            return []
        items: list[SnapshotItem] = _BoundedItems()
        for doc in _bounded_documents(tasks.tasks_dir(), prefix="task_", allowed=lambda doc: _connection_allowed(doc, conns)):
            clean = _sanitize_task(doc)
            tid = str(clean["id"])
            revision = f"{clean.get('updated_at') or clean.get('created_at') or ''}:{body_fingerprint(clean)[:16]}"
            items.append(SnapshotItem(item_id=tid, revision=revision, payload=clean))
        items.sort(key=lambda it: it.item_id)
        return items


class UpdatesSnapshotSource:
    """Collected updates for personal agents bound to verified tenant connections."""

    dataset = DATASET_UPDATES

    def __init__(self, *, view: Optional[Callable[[str], Optional[dict[str, Any]]]] = None) -> None:
        # Snapshot은 읽기 전용이다. run 상태를 정본 Task에 쓰는 view는 호출하지 않는다.
        self._view = view

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        conns = _tenant_connections(scope)
        if not conns:
            return []
        items: list[SnapshotItem] = _BoundedItems()
        agents = {
            doc["id"]: doc for doc in _bounded_documents(
                reports.personal_dir(), allowed=lambda doc: _connection_allowed(doc, conns),
            )
        }
        if not agents:
            return []
        by_connection: dict[str, list[dict[str, Any]]] = {}
        for agent in agents.values():
            by_connection.setdefault(agent["connection"], []).append(agent)
        connections = {cid: tasks.get_connection(cid) for cid in by_connection}
        owned_reports: dict[str, dict[str, Any]] = {}

        def append(aid: str, update: dict[str, Any]) -> None:
            # reports.collect_updates의 행과 같은 형식을 유지하되 읽기는 상한 있는 iterator로 수행한다.
            ref = body_fingerprint(update)[:16]
            clean = _sanitize_task(update)
            revision = f"{clean.get('at') or ''}:{body_fingerprint(clean)[:16]}"
            items.append(SnapshotItem(item_id=f"{aid}:update:{ref}", revision=revision,
                                      payload={**clean, "personal_agent": aid}))

        def report_allowed(doc: dict[str, Any]) -> bool:
            aid = doc.get("personal_agent")
            return isinstance(aid, str) and aid in agents and doc.get("connection") == agents[aid]["connection"]

        for report in _bounded_documents(reports.reports_dir(), prefix="rpt_", monthly=True, allowed=report_allowed):
            aid = report.get("personal_agent")
            agent = agents.get(aid) if isinstance(aid, str) else None
            if agent is None or report.get("connection") != agent["connection"]:
                continue
            rid = report["id"]
            owned_reports[rid] = report
            hide = reports._redactor(connections[agent["connection"]])
            for n, note in enumerate(report.get("notes") or []):
                if isinstance(note, dict) and isinstance(note.get("text"), str):
                    append(aid, {"key": updates_cursor.note_key(rid, n),
                                 "at": updates_cursor.stamp_or_epoch(note.get("at")), "row": {
                                     "type": "note", "report_id": rid, "report_key": report.get("report_key"),
                                     "note": {"text": reports._cut(hide, note["text"], reports.NOTE_CHARS)[0]},
                                 }})

        for task in _bounded_documents(tasks.tasks_dir(), prefix="task_", allowed=lambda doc: _connection_allowed(doc, by_connection)):
            cid = task.get("connection")
            if not isinstance(cid, str) or cid not in by_connection:
                continue
            conn = connections[cid]
            src = tasks.source_of(task)
            for agent in by_connection[cid]:
                aid = agent["id"]
                if src["kind"] == tasks.RUN_REQUEST:
                    row = reports._run_request_row(task, conn, reports._redactor(conn))
                else:
                    report_id = src.get("report_id")
                    report = owned_reports.get(report_id) if src["kind"] == "report" and isinstance(report_id, str) else None
                    if report is None or report.get("personal_agent") != aid or report.get("connection") != cid:
                        continue
                    shared = reports._share_results(agent, report)
                    view_task = {"task_id": task["id"], "status": task.get("status"),
                                 "approval": (task.get("approval") or {}).get("state"),
                                 "assignee": task.get("assignee"), "permission": task.get("permission"),
                                 "workspace": task.get("workspace_ref"), "result_shared": shared}
                    result = task.get("result") if isinstance(task.get("result"), dict) else {}
                    if shared and task.get("status") in tasks.TERMINAL:
                        summary, cut = reports._cut(reports._redactor(conn, task),
                                                    result.get("summary") if isinstance(result.get("summary"), str) else "",
                                                    reports.RESULT_CHARS)
                        view_task["result"] = {"summary": summary, "summary_truncated": bool(result.get("summary_truncated")) or cut,
                                               "run_status": result.get("run_status"), "verification": tasks.VERIFICATION}
                    if pa_confirmation.is_personal_assistant(conn):
                        view_task = pa_confirmation.stamp_execution(view_task, task, caller=conn)
                    row = {"type": "task", "report_id": report["id"], "report_key": report.get("report_key"),
                           "task": team_compat.response_aliases(view_task, nested=("assignee",))}
                append(aid, {"key": updates_cursor.task_key(task["id"]),
                             "at": updates_cursor.stamp_or_epoch(task.get("updated_at") or task.get("created_at")),
                             "row": row})
        items.sort(key=lambda it: it.item_id)
        return items


class MessagesSnapshotSource:
    """Read-only mailbox view strictly limited to `scope.allowed_message_connections`.

    Does NOT mutate message state (no lease/hand/read transitions) and NEVER exposes
    other agents' mailboxes even within the same tenant.
    """

    dataset = DATASET_MESSAGES

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        conns = _tenant_connections(scope, restrict_to=scope.allowed_message_connections)
        if not conns:
            return []
        items: list[SnapshotItem] = _BoundedItems()
        for conn_id in sorted(conns):
            path = network_mail._box_path("pa", conn_id)
            rows = _bounded_mail_rows(path)
            folded = network_mail._fold(rows)
            for msg in folded:
                mid = str(msg.get("id") or "")
                if not mid:
                    continue
                view = network_mail._view_row(msg)
                view["to"] = network_mail.address("pa", conn_id)
                view["connection"] = conn_id
                item_id = f"{conn_id}:{mid}"
                revision = f"{view.get('state') or ''}:{body_fingerprint(view)[:16]}"
                items.append(SnapshotItem(item_id=item_id, revision=revision, payload=view))
        items.sort(key=lambda it: it.item_id)
        return items


class DispatchSnapshotSource:
    """Dispatch ledger entries scoped to `(scope.tenant, scope.device_id)`."""

    dataset = DATASET_DISPATCH

    def __init__(self, sync_store: SyncStore) -> None:
        self._sync_store = sync_store

    def read(self, scope: ReadScope) -> list[SnapshotItem]:
        jobs = self._sync_store.list_jobs_for_device(
            tenant=scope.tenant, device_id=scope.device_id, max_items=_SOURCE_BOUNDS.get()[0],
        )
        items: list[SnapshotItem] = _BoundedItems()
        for job in jobs:
            item_id = f"{job['job_id']}:{job['attempt_id']}"
            revision = f"{job['status']}:{body_fingerprint(job)[:16]}"
            items.append(SnapshotItem(item_id=item_id, revision=revision, payload=job))
        items.sort(key=lambda it: it.item_id)
        return items


class SourceRegistry:
    """Registry of dataset `SnapshotSource` providers (extensible by NPP-8)."""

    def __init__(self, sources: Optional[Mapping[str, SnapshotSource]] = None) -> None:
        self._sources: dict[str, SnapshotSource] = dict(sources or {})

    def register(self, source: SnapshotSource) -> None:
        self._sources[source.dataset] = source

    def get(self, dataset: str) -> Optional[SnapshotSource]:
        return self._sources.get(dataset)

    def datasets(self) -> tuple[str, ...]:
        return tuple(self._sources.keys())


def build_default_sources(
    *,
    memory_store: Optional[MemoryStore] = None,
    sync_store: Optional[SyncStore] = None,
    update_view: Optional[Callable[[str], Optional[dict[str, Any]]]] = None,
) -> SourceRegistry:
    """Assemble the default V1 canonical read adapters."""
    reg = SourceRegistry()
    if memory_store is not None:
        reg.register(MemorySnapshotSource(memory_store))
        reg.register(CoreStateSnapshotSource(memory_store))
    reg.register(AgentsSnapshotSource())
    reg.register(ReportsSnapshotSource())
    reg.register(TasksSnapshotSource())
    reg.register(UpdatesSnapshotSource(view=update_view))
    reg.register(MessagesSnapshotSource())
    if sync_store is not None:
        reg.register(DispatchSnapshotSource(sync_store))
    return reg


class MemoryMutationSink:
    """Applies bounded PC memory proposals against canonical `MemoryStore`.

    Strictly restricted to `scope == 'personal'` and `owner_id == principal.memory_owner`
    (`tenant:<tenant>`). Never inherits installation-owner permissions over task,
    workspace, org, or local-owner (`owner_id=None`) memory entries.
    """

    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def _scoped_request_id(self, principal: DevicePrincipal, request_id: str) -> str:
        # Stable across credential_generation rotation for the same (tenant, device_id)
        # so an already-committed mutation is never duplicated after credential rotation.
        digest = sha256_hex(f"{principal.tenant}|{principal.device_id}|{request_id}")[:48]
        return f"psync_{digest}"

    @staticmethod
    def _parse_body(payload: Mapping[str, Any]) -> str:
        body = payload.get("body")
        if not isinstance(body, str) or not body.strip():
            raise SyncInvalidError("body must be non-empty text")
        return body

    @staticmethod
    def _parse_tags(payload: Mapping[str, Any]) -> list[str]:
        if "tags" not in payload or payload["tags"] is None:
            return []
        raw = payload["tags"]
        if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
            raise SyncInvalidError("tags must be a list of strings")
        return list(raw)

    @staticmethod
    def _parse_importance(payload: Mapping[str, Any]) -> float:
        if "importance" not in payload or payload["importance"] is None:
            return 0.5
        raw = payload["importance"]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise SyncInvalidError("importance must be a finite number between 0 and 1")
        try:
            val = float(raw)
        except (OverflowError, ValueError):
            raise SyncInvalidError("importance must be a finite number between 0 and 1") from None
        if not math.isfinite(val) or not 0.0 <= val <= 1.0:
            raise SyncInvalidError("importance must be a finite number between 0 and 1")
        return val

    def _assert_tenant_personal_target(self, principal: DevicePrincipal, memory_id: str) -> None:
        """Verify target row is strictly `scope == 'personal'` and owned by `principal.memory_owner`."""
        with self._store.engine().connect() as conn:
            row = conn.execute(
                sa.select(MEM_E.c.scope, MEM_E.c.owner_id, MEM_E.c.purged_at)
                .where(MEM_E.c.id == memory_id)
            ).first()
        if (
            row is None
            or str(row.scope) != "personal"
            or row.owner_id != principal.memory_owner
            or row.purged_at is not None
        ):
            raise SyncNotFoundError("Target memory entry was not found in this tenant")

    def apply(self, principal: DevicePrincipal, request_id: str, proposal: ProposalRequest) -> dict[str, Any]:
        if not principal.memory_owner.startswith("tenant:"):
            raise SyncForbiddenError("Personal sync proposals require an explicit tenant owner")
        caller = Caller(kind="human", owner_id=principal.memory_owner)
        scoped_req_id = self._scoped_request_id(principal, request_id)
        payload = proposal.payload

        try:
            if proposal.kind == PROPOSAL_MEMORY_ADD:
                allowed = {"body", "kind", "tags", "importance"}
                if set(payload) - allowed:
                    raise SyncInvalidError("memory.add accepts only body, kind, tags and importance")
                body = self._parse_body(payload)
                kind_raw = payload.get("kind", "semantic")
                if not isinstance(kind_raw, str):
                    raise SyncInvalidError("kind must be a string")
                tags = self._parse_tags(payload)
                importance = self._parse_importance(payload)
                req = WriteRequest(
                    scope="personal",
                    body=body,
                    kind=kind_raw,
                    tags=tags,
                    importance=importance,
                    operation="add",
                    request_id=scoped_req_id,
                    given=frozenset(payload.keys()),
                )
                return self._store.write(caller, req)

            if proposal.kind == PROPOSAL_MEMORY_REPLACE:
                allowed = {"memory_id", "expected_version", "body", "tags", "importance"}
                if set(payload) - allowed:
                    raise SyncInvalidError("memory.replace accepts only memory_id, expected_version, body, tags and importance")
                expected = payload.get("expected_version")
                if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
                    raise SyncInvalidError("memory.replace requires a positive integer expected_version")
                memory_id = payload.get("memory_id")
                if not isinstance(memory_id, str) or not memory_id:
                    raise SyncInvalidError("memory.replace requires memory_id")
                body = self._parse_body(payload)
                tags = self._parse_tags(payload)
                importance = self._parse_importance(payload)
                # Enforce strict tenant-personal scope BEFORE delegating to MemoryStore._write_replace
                # so Caller(kind="human") can never modify task/workspace/org/local-owner memories.
                self._assert_tenant_personal_target(principal, memory_id)
                req = WriteRequest(
                    scope="personal",
                    body=body,
                    tags=tags,
                    importance=importance,
                    operation="replace",
                    memory_id=memory_id,
                    expected_version=expected,
                    request_id=scoped_req_id,
                    given=frozenset(payload.keys()),
                )
                return self._store.write(caller, req)

            raise SyncInvalidError("Unsupported proposal kind")
        except MemoryConflict as exc:
            raise SyncConflictError(
                "Memory version conflict; pull the latest snapshot before retrying",
                current_version=exc.current_version,
            ) from None
        except MemoryNotFound:
            raise SyncNotFoundError("Target memory entry was not found in this tenant") from None
        except MemoryDenied:
            if proposal.kind == PROPOSAL_MEMORY_REPLACE:
                raise SyncNotFoundError("Target memory entry was not found in this tenant") from None
            raise SyncForbiddenError("This device is not permitted to modify that memory entry") from None
        except MemoryInvalid as exc:
            raise SyncInvalidError(str(exc)) from None
        except MemoryUnavailable:
            raise SyncError("Canonical memory store is unavailable", status=503, code="store_unavailable") from None
