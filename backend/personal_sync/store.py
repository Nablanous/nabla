"""AWS-side sidecar SQLite store for personal sync & dispatch (NPP-9).

Stored in an isolated sidecar SQLite file — never mutates Nabla's core memory
database, Alembic migrations, Task JSON files, or Supabase schema.

Manages:
- Server `epoch` (rotation invalidates prior snapshots & prevents old-epoch job replay)
- Monotonic per-(tenant, device, dataset) snapshot generations and frozen page snapshots
  bound to `(scope_fingerprint, credential_generation)`
- Replay/idempotency ledger enforcing original `expires_at`, payload fingerprint, and
  cross-generation idempotency without duplicate mutation
- Explicit resource bounds on snapshots, pending dispatch jobs, and idempotency rows
- Snapshot receipts, dispatch job ledger, device revocation, and min credential generation
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import math
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from backend.personal_sync.protocol import (
    ALLOWED_DISPATCH_PERMISSIONS,
    ALLOWED_JOB_KINDS,
    canonical_job_kind,
    DATASET_DISPATCH,
    DEFAULT_PAGE_SIZE,
    JOB_OUTCOMES,
    MAX_CLOCK_SKEW_SECONDS,
    MAX_IDEMPOTENCY_ROWS_PER_DEVICE,
    MAX_PENDING_JOBS_PER_DEVICE,
    MAX_PAGE_SIZE,
    MAX_RESPONSE_BODY_BYTES,
    MAX_SNAPSHOT_BYTES,
    MAX_SNAPSHOT_ITEMS,
    PERM_JOB_RECEIVE,
    PERM_SYNC_READ,
    DevicePrincipal,
    DispatchJob,
    DispatchResultSubmission,
    EpochMismatchError,
    SnapshotHeader,
    SnapshotItem,
    SnapshotPage,
    SyncConflictError,
    SyncError,
    SyncForbiddenError,
    SyncInvalidError,
    SyncNotFoundError,
    SyncReplayError,
    compute_page_hash,
    compute_snapshot_hash,
    format_iso,
    parse_iso,
    utc_now,
    validate_device_id,
    validate_epoch,
    validate_expiry,
    validate_job_id,
    validate_target_id,
    validate_tenant,
    validate_workspace_alias,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sync_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshot_generations (
    tenant TEXT NOT NULL,
    device_id TEXT NOT NULL,
    dataset TEXT NOT NULL,
    epoch TEXT NOT NULL,
    generation INTEGER NOT NULL,
    scope_fingerprint TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant, device_id, dataset)
);

CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    device_id TEXT NOT NULL,
    dataset TEXT NOT NULL,
    epoch TEXT NOT NULL,
    generation INTEGER NOT NULL,
    scope_fingerprint TEXT NOT NULL,
    credential_generation INTEGER NOT NULL,
    item_count INTEGER NOT NULL,
    page_size INTEGER NOT NULL,
    page_count INTEGER NOT NULL,
    snapshot_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshot_items (
    snapshot_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, seq),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS idempotency_ledger (
    tenant TEXT NOT NULL,
    device_id TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    request_id TEXT NOT NULL,
    credential_generation INTEGER NOT NULL,
    body_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant, device_id, endpoint, request_id)
);

CREATE INDEX IF NOT EXISTS idx_idempotency_expiry
    ON idempotency_ledger (tenant, device_id, expires_at);

CREATE TABLE IF NOT EXISTS snapshot_receipts (
    tenant TEXT NOT NULL,
    device_id TEXT NOT NULL,
    dataset TEXT NOT NULL,
    epoch TEXT NOT NULL,
    generation INTEGER NOT NULL,
    snapshot_id TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    acked_at TEXT NOT NULL,
    PRIMARY KEY (tenant, device_id, dataset)
);

CREATE TABLE IF NOT EXISTS dispatch_jobs (
    job_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    epoch TEXT NOT NULL,
    tenant TEXT NOT NULL,
    device_id TEXT NOT NULL,
    source_ref_json TEXT NOT NULL,
    job_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    workspace_alias TEXT,
    permission TEXT NOT NULL,
    query TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    acked_at TEXT,
    result_outcome TEXT,
    result_summary TEXT,
    local_run_id TEXT,
    error_code TEXT,
    completed_at TEXT,
    PRIMARY KEY (job_id, attempt_id)
);

CREATE INDEX IF NOT EXISTS idx_dispatch_jobs_device
    ON dispatch_jobs (tenant, device_id, epoch, status);

CREATE TABLE IF NOT EXISTS revoked_devices (
    device_id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    revoked_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (tenant, device_id)
);

CREATE TABLE IF NOT EXISTS device_generations (
    device_id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    min_generation INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant, device_id)
);
"""

_TERMINAL_JOB_STATES = frozenset({"completed", "failed", "rejected", "unknown", "expired", "expired_epoch"})
_MAX_RETAINED_SNAPSHOTS_PER_DATASET = 4


class SyncStore:
    """Sidecar SQLite store for the AWS personal-sync & dispatch service."""

    def __init__(
        self,
        db_path: Path,
        *,
        initial_epoch: Optional[str] = None,
        clock: Callable[[], datetime] = utc_now,
        max_snapshot_items: int = MAX_SNAPSHOT_ITEMS,
        max_snapshot_bytes: int = MAX_SNAPSHOT_BYTES,
        max_pending_jobs: int = MAX_PENDING_JOBS_PER_DEVICE,
        max_idempotency_rows: int = MAX_IDEMPOTENCY_ROWS_PER_DEVICE,
    ) -> None:
        self.db_path = Path(db_path)
        self._clock = clock
        self._transaction = contextvars.ContextVar("sync_transaction", default=None)
        self.max_snapshot_items = int(max_snapshot_items)
        self.max_snapshot_bytes = int(max_snapshot_bytes)
        self.max_pending_jobs = int(max_pending_jobs)
        self.max_idempotency_rows = int(max_idempotency_rows)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema(initial_epoch)

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        active = self._transaction.get()
        if active is not None:
            yield active
            return
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA max_page_count = 262144")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        """원장과 receipt/result 상태 변경을 한 SQLite 쓰기 트랜잭션에 묶는다."""
        with self._conn(write=True) as conn:
            token = self._transaction.set(conn)
            try:
                yield
            finally:
                self._transaction.reset(token)

    def _init_schema(self, initial_epoch: Optional[str]) -> None:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.executescript(_SCHEMA_SQL)
            generation_columns = {row[1] for row in conn.execute("PRAGMA table_info(device_generations)")}
            revocation_keys = {row[1] for row in conn.execute("PRAGMA table_info(revoked_devices)") if row[5]}
            if "tenant" not in generation_columns or revocation_keys != {"tenant", "device_id"}:
                raise SyncInvalidError("Incompatible draft sync schema; explicit migration is required")
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()
            if row is None:
                epoch = validate_epoch(initial_epoch) if initial_epoch else f"ep_{uuid.uuid4().hex[:16]}"
                conn.execute("INSERT INTO sync_meta (key, value) VALUES ('epoch', ?)", (epoch,))
            conn.execute("INSERT INTO sync_meta VALUES ('epoch_revision', '1') ON CONFLICT(key) DO NOTHING")
            conn.execute("COMMIT")
        finally:
            conn.close()

    # ── Epoch management ─────────────────────────────────────────────────

    def current_epoch(self) -> str:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()
            assert row is not None
            return str(row["value"])

    def epoch_revision(self) -> int:
        with self._conn(write=False) as conn:
            return int(conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch_revision'").fetchone()[0])

    def rotate_epoch(self, new_epoch: Optional[str] = None, *, now: Optional[datetime] = None) -> str:
        """Advance server epoch (e.g. after AWS restore). Forces full resync and expires old-epoch jobs."""
        stamp = format_iso(now or self._clock())
        epoch = validate_epoch(new_epoch) if new_epoch else f"ep_{uuid.uuid4().hex[:16]}"
        with self._conn(write=True) as conn:
            old_row = conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()
            if old_row is not None and str(old_row["value"]) == epoch:
                raise SyncInvalidError("New epoch must differ from current epoch")
            conn.execute("UPDATE sync_meta SET value = ? WHERE key = 'epoch'", (epoch,))
            conn.execute("UPDATE sync_meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'epoch_revision'")
            conn.execute(
                """
                UPDATE dispatch_jobs
                   SET status = 'expired_epoch', completed_at = ?
                 WHERE epoch != ? AND status IN ('queued', 'acked')
                """,
                (stamp, epoch),
            )
            conn.execute("DELETE FROM snapshot_generations")
            conn.execute("DELETE FROM snapshots")
        return epoch

    # ── Revocation & credential generation ───────────────────────────────

    def revoke_device(self, device_id: str, tenant: str, *, reason: str = "revoked_by_owner", now: Optional[datetime] = None) -> None:
        validate_device_id(device_id)
        validate_tenant(tenant)
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            conn.execute(
                """
                INSERT INTO revoked_devices (device_id, tenant, revoked_at, reason)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(tenant, device_id) DO UPDATE SET revoked_at = excluded.revoked_at, reason = excluded.reason
                """,
                (device_id, tenant, stamp, reason),
            )

    def is_revoked(self, device_id: str, tenant: str) -> bool:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT 1 FROM revoked_devices WHERE tenant = ? AND device_id = ?", (tenant, device_id)).fetchone()
            return row is not None

    def set_min_credential_generation(self, device_id: str, min_generation: int, *, tenant: str, now: Optional[datetime] = None) -> None:
        validate_device_id(device_id)
        if min_generation < 1:
            raise SyncInvalidError("min_generation must be >= 1")
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            conn.execute(
                """
                INSERT INTO device_generations (tenant, device_id, min_generation, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(tenant, device_id) DO UPDATE
                    SET min_generation = MAX(device_generations.min_generation, excluded.min_generation),
                        updated_at = excluded.updated_at
                """,
                (validate_tenant(tenant), device_id, int(min_generation), stamp),
            )

    def min_credential_generation(self, device_id: str, tenant: str) -> int:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT min_generation FROM device_generations WHERE tenant = ? AND device_id = ?", (tenant, device_id)).fetchone()
            return int(row["min_generation"]) if row is not None else 1

    # ── Snapshots & pagination ───────────────────────────────────────────

    def prepare_snapshot(
        self,
        *,
        principal: DevicePrincipal,
        dataset: str,
        items: Iterable[SnapshotItem],
        known_epoch: Optional[str],
        known_generation: Optional[int],
        page_size: int = DEFAULT_PAGE_SIZE,
        max_page_bytes: int = MAX_RESPONSE_BODY_BYTES,
        now: Optional[datetime] = None,
    ) -> tuple[bool, SnapshotHeader, Optional[SnapshotPage]]:
        """Compute snapshot state bound to `principal.access_scope_fingerprint(dataset)`.

        Returns `(changed, header, first_page)`.
        When `changed` is False, `first_page` is None and zero items are materialized/sent.
        """
        if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise SyncInvalidError("Invalid snapshot page size")
        if type(max_page_bytes) is not int or not 1 <= max_page_bytes <= MAX_RESPONSE_BODY_BYTES:
            raise SyncInvalidError("Invalid snapshot page byte limit")
        bounded = []
        total_bytes = 0
        for it in items:
            if len(bounded) >= self.max_snapshot_items:
                raise SyncError("Dataset exceeds maximum snapshot item limit", status=413, code="snapshot_too_large")
            payload_json = json.dumps(it.payload, ensure_ascii=False)
            item_bytes = len(json.dumps(it.to_dict(), ensure_ascii=False).encode("utf-8")) + 2
            total_bytes += item_bytes
            if total_bytes > self.max_snapshot_bytes:
                raise SyncError("Dataset exceeds maximum snapshot byte size limit", status=413, code="snapshot_too_large")
            bounded.append((it, payload_json, item_bytes))
        bounded.sort(key=lambda pair: pair[0].item_id)
        ordered = [it for it, _, _ in bounded]
        item_sizes = [item_bytes for _, _, item_bytes in bounded]
        serialized_rows = [(idx, it.item_id, it.revision, payload_json)
                           for idx, (it, payload_json, _) in enumerate(bounded)]

        snap_hash = compute_snapshot_hash(ordered)
        scope_fp = principal.access_scope_fingerprint(dataset)
        stamp = format_iso(now or self._clock())

        with self._conn(write=True) as conn:
            epoch_row = conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()
            assert epoch_row is not None
            epoch = str(epoch_row["value"])
            epoch_changed = known_epoch is not None and known_epoch != epoch

            gen_row = conn.execute(
                """
                SELECT epoch, generation, scope_fingerprint, snapshot_hash, snapshot_id, updated_at
                  FROM snapshot_generations
                 WHERE tenant = ? AND device_id = ? AND dataset = ?
                """,
                (principal.tenant, principal.device_id, dataset),
            ).fetchone()

            same_epoch = gen_row is not None and str(gen_row["epoch"]) == epoch
            same_content_and_scope = (
                same_epoch
                and str(gen_row["snapshot_hash"]) == snap_hash
                and str(gen_row["scope_fingerprint"]) == scope_fp
            )

            if same_content_and_scope:
                generation = int(gen_row["generation"])
                existing_snap_id = str(gen_row["snapshot_id"])
                if not epoch_changed and known_generation == generation:
                    header = SnapshotHeader(
                        dataset=dataset,
                        epoch=epoch,
                        generation=generation,
                        snapshot_id=existing_snap_id,
                        item_count=len(ordered),
                        page_size=page_size,
                        page_count=max(1, math.ceil(len(ordered) / page_size)),
                        snapshot_hash=snap_hash,
                        created_at=str(gen_row["updated_at"]),
                    )
                    return False, header, None
            elif same_epoch:
                generation = int(gen_row["generation"]) + 1
            else:
                generation = 1

            snapshot_id = "snap_" + uuid.uuid4().hex
            # 실제 page envelope의 최대 자리 수와 item 직렬화 바이트를 이용한다.
            # 일정한 행 수로 나눈 frozen page 중 하나라도 협상한 한도를 넘으면
            # 줄인 page_size를 저장한다. 한 item도 못 담는 설정은 명시적으로 거절한다.
            max_index = max(1, len(ordered))
            envelope = SnapshotPage(
                snapshot_id=snapshot_id, dataset=dataset, epoch=epoch, generation=generation,
                page_index=max_index, page_count=max_index, snapshot_hash=snap_hash,
                items=(), page_hash="0" * 64,
            )
            envelope_bytes = len(json.dumps(envelope.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            item_budget = max_page_bytes - envelope_bytes
            if item_budget < 0 or any(size > item_budget for size in item_sizes):
                raise SyncError("A snapshot page cannot fit the configured response limit",
                                status=413, code="snapshot_item_response_too_large")
            while any(sum(item_sizes[start:start + page_size]) > item_budget
                      for start in range(0, len(item_sizes), page_size)):
                page_size = max(1, page_size // 2)
            page_count = max(1, math.ceil(len(ordered) / page_size))

            conn.execute(
                """
                INSERT INTO snapshots
                    (snapshot_id, tenant, device_id, dataset, epoch, generation,
                     scope_fingerprint, credential_generation,
                     item_count, page_size, page_count, snapshot_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    principal.tenant,
                    principal.device_id,
                    dataset,
                    epoch,
                    generation,
                    scope_fp,
                    principal.credential_generation,
                    len(ordered),
                    page_size,
                    page_count,
                    snap_hash,
                    stamp,
                ),
            )
            if serialized_rows:
                conn.executemany(
                    """
                    INSERT INTO snapshot_items (snapshot_id, seq, item_id, revision, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [(snapshot_id, idx, iid, rev, pj) for idx, iid, rev, pj in serialized_rows],
                )
            conn.execute(
                """
                INSERT INTO snapshot_generations
                    (tenant, device_id, dataset, epoch, generation, scope_fingerprint,
                     snapshot_hash, snapshot_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant, device_id, dataset) DO UPDATE
                    SET epoch = excluded.epoch,
                        generation = excluded.generation,
                        scope_fingerprint = excluded.scope_fingerprint,
                        snapshot_hash = excluded.snapshot_hash,
                        snapshot_id = excluded.snapshot_id,
                        updated_at = excluded.updated_at
                """,
                (
                    principal.tenant,
                    principal.device_id,
                    dataset,
                    epoch,
                    generation,
                    scope_fp,
                    snap_hash,
                    snapshot_id,
                    stamp,
                ),
            )
            old_snaps = conn.execute(
                """
                SELECT snapshot_id FROM snapshots
                 WHERE tenant = ? AND device_id = ? AND dataset = ?
                 ORDER BY created_at DESC, rowid DESC
                 LIMIT -1 OFFSET ?
                """,
                (principal.tenant, principal.device_id, dataset, _MAX_RETAINED_SNAPSHOTS_PER_DATASET),
            ).fetchall()
            if old_snaps:
                conn.executemany(
                    "DELETE FROM snapshots WHERE snapshot_id = ?",
                    [(str(r["snapshot_id"]),) for r in old_snaps],
                )

        header = SnapshotHeader(
            dataset=dataset,
            epoch=epoch,
            generation=generation,
            snapshot_id=snapshot_id,
            item_count=len(ordered),
            page_size=page_size,
            page_count=page_count,
            snapshot_hash=snap_hash,
            created_at=stamp,
        )
        first_items = tuple(ordered[:page_size])
        first_page = SnapshotPage(
            snapshot_id=snapshot_id,
            dataset=dataset,
            epoch=epoch,
            generation=generation,
            page_index=0,
            page_count=page_count,
            snapshot_hash=snap_hash,
            items=first_items,
            page_hash=compute_page_hash(first_items),
        )
        return True, header, first_page

    def get_snapshot_page(
        self,
        *,
        principal: DevicePrincipal,
        snapshot_id: str,
        page_index: int,
    ) -> SnapshotPage:
        """Fetch one page of a frozen snapshot, enforcing current scope & credential generation."""
        with self._conn(write=False) as conn:
            snap = conn.execute(
                """
                SELECT snapshot_id, dataset, epoch, generation,
                       scope_fingerprint, credential_generation,
                       item_count, page_size, page_count, snapshot_hash
                  FROM snapshots
                 WHERE snapshot_id = ? AND tenant = ? AND device_id = ?
                """,
                (snapshot_id, principal.tenant, principal.device_id),
            ).fetchone()
            if snap is None:
                raise SyncNotFoundError("Snapshot not found")

            dataset = str(snap["dataset"])
            if dataset not in principal.allowed_datasets:
                raise SyncForbiddenError(f"This device is not permitted to read dataset: {dataset}")
            if dataset == DATASET_DISPATCH:
                principal.require_permission(PERM_JOB_RECEIVE)
            else:
                principal.require_permission(PERM_SYNC_READ)
            if (
                int(snap["credential_generation"]) != principal.credential_generation
                or str(snap["scope_fingerprint"]) != principal.access_scope_fingerprint(dataset)
            ):
                raise SyncForbiddenError(
                    "Snapshot access scope or credential generation changed; pull a fresh snapshot",
                    code="snapshot_scope_changed",
                )

            page_count = int(snap["page_count"])
            page_size = int(snap["page_size"])
            if page_index < 0 or page_index >= page_count:
                raise SyncNotFoundError("Snapshot page not found")
            start = page_index * page_size
            end = start + page_size
            rows = conn.execute(
                """
                SELECT item_id, revision, payload_json
                  FROM snapshot_items
                 WHERE snapshot_id = ? AND seq >= ? AND seq < ?
                 ORDER BY seq ASC
                """,
                (snapshot_id, start, end),
            ).fetchall()

        items = tuple(
            SnapshotItem(
                item_id=str(r["item_id"]),
                revision=str(r["revision"]),
                payload=json.loads(str(r["payload_json"])),
            )
            for r in rows
        )
        return SnapshotPage(
            snapshot_id=str(snap["snapshot_id"]),
            dataset=dataset,
            epoch=str(snap["epoch"]),
            generation=int(snap["generation"]),
            page_index=page_index,
            page_count=page_count,
            snapshot_hash=str(snap["snapshot_hash"]),
            items=items,
            page_hash=compute_page_hash(items),
        )

    # ── Idempotency & replay ledger ──────────────────────────────────────

    def check_idempotency(
        self,
        *,
        principal: DevicePrincipal,
        endpoint: str,
        request_id: str,
        body_hash: str,
        expires_at: str,
        now: Optional[datetime] = None,
        resume_unconfirmed: bool = False,
    ) -> Optional[tuple[int, dict[str, Any]]]:
        """Validate expiry and check replay ledger.

        - Enforces original stored `expires_at` on replays (never lets a caller extend expiry).
        - Rejects same `request_id` with different payload OR different `expires_at`.
        - Keyed by `(tenant, device_id, endpoint, request_id)` so a completed mutation is
          never duplicated after credential rotation.
        """
        moment = now or self._clock()
        validate_expiry(expires_at, now=moment)
        with self._conn(write=True) as conn:
            row = conn.execute(
                """
                SELECT credential_generation, body_hash, status_code, response_json, expires_at
                  FROM idempotency_ledger
                 WHERE tenant = ? AND device_id = ? AND endpoint = ? AND request_id = ?
                """,
                (principal.tenant, principal.device_id, endpoint, request_id),
            ).fetchone()
            if row is None:
                self._require_replay_capacity(conn, principal)
                conn.execute(
                    """INSERT INTO idempotency_ledger
                       (tenant, device_id, endpoint, request_id, credential_generation,
                        body_hash, status_code, response_json, expires_at, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, 0, '{}', ?, ?)""",
                    (principal.tenant, principal.device_id, endpoint, request_id,
                     principal.credential_generation, body_hash, expires_at, format_iso(moment)),
                )
                return None
            stored_exp_str = str(row["expires_at"])
            stored_exp = parse_iso(stored_exp_str, field_name="expires_at")
            if stored_exp <= moment - timedelta(seconds=MAX_CLOCK_SKEW_SECONDS):
                raise SyncReplayError("Original request has expired", code="request_expired")
            if str(row["body_hash"]) != body_hash or stored_exp_str != expires_at:
                raise SyncReplayError(
                    "This request_id was already used with a different payload or expiry",
                    code="replay_payload_mismatch",
                )
            if int(row["status_code"]) == 0:
                if resume_unconfirmed and int(row["credential_generation"]) == principal.credential_generation:
                    return None
                raise SyncReplayError("Prior request outcome is unconfirmed", code="request_unconfirmed")
            return int(row["status_code"]), json.loads(str(row["response_json"]))

    def record_idempotency(
        self,
        *,
        principal: DevicePrincipal,
        endpoint: str,
        request_id: str,
        body_hash: str,
        status_code: int,
        response: dict[str, Any],
        expires_at: str,
        now: Optional[datetime] = None,
    ) -> None:
        moment = now or self._clock()
        stamp = format_iso(moment)
        with self._conn(write=True) as conn:
            existing = conn.execute(
                """
                SELECT body_hash, expires_at, status_code FROM idempotency_ledger
                 WHERE tenant = ? AND device_id = ? AND endpoint = ? AND request_id = ?
                """,
                (principal.tenant, principal.device_id, endpoint, request_id),
            ).fetchone()
            if existing is not None:
                if str(existing["body_hash"]) != body_hash or str(existing["expires_at"]) != expires_at:
                    raise SyncReplayError(
                        "This request_id was already used with a different payload or expiry",
                        code="replay_payload_mismatch",
                    )
                if int(existing["status_code"]) == 0:
                    conn.execute(
                        """UPDATE idempotency_ledger SET status_code = ?, response_json = ?
                           WHERE tenant = ? AND device_id = ? AND endpoint = ? AND request_id = ?""",
                        (status_code, json.dumps(response, ensure_ascii=False), principal.tenant,
                         principal.device_id, endpoint, request_id),
                    )
                return
            self._require_replay_capacity(conn, principal)
            conn.execute(
                """
                INSERT INTO idempotency_ledger
                    (tenant, device_id, endpoint, request_id, credential_generation,
                     body_hash, status_code, response_json, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    principal.tenant,
                    principal.device_id,
                    endpoint,
                    request_id,
                    principal.credential_generation,
                    body_hash,
                    int(status_code),
                    json.dumps(response, ensure_ascii=False),
                    expires_at,
                    stamp,
                ),
            )

    def _require_replay_capacity(self, conn: sqlite3.Connection, principal: DevicePrincipal) -> None:
        count = conn.execute(
            "SELECT COUNT(*) FROM idempotency_ledger WHERE tenant = ? AND device_id = ?",
            (principal.tenant, principal.device_id),
        ).fetchone()[0]
        if count >= self.max_idempotency_rows or conn.execute("SELECT COUNT(*) FROM idempotency_ledger").fetchone()[0] >= 100_000:
            raise SyncError("Device request history capacity reached", status=429, code="replay_capacity")

    def idempotency_row_count(self, *, tenant: str, device_id: str) -> int:
        with self._conn(write=False) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM idempotency_ledger WHERE tenant = ? AND device_id = ?",
                (tenant, device_id),
            ).fetchone()
            return int(row["cnt"]) if row is not None else 0

    # ── Receipts ─────────────────────────────────────────────────────────

    def record_snapshot_receipt(
        self,
        *,
        tenant: str,
        device_id: str,
        dataset: str,
        epoch: str,
        generation: int,
        snapshot_id: str,
        snapshot_hash: str,
        now: Optional[datetime] = None,
    ) -> None:
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            cur_epoch = str(conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()["value"])
            if epoch != cur_epoch:
                raise EpochMismatchError("Snapshot receipt epoch does not match server epoch", current_epoch=cur_epoch)
            snap = conn.execute(
                """
                SELECT snapshot_hash, generation, dataset, epoch
                  FROM snapshots
                 WHERE snapshot_id = ? AND tenant = ? AND device_id = ?
                """,
                (snapshot_id, tenant, device_id),
            ).fetchone()
            if snap is None:
                raise SyncNotFoundError("Snapshot referenced by receipt was not found")
            if (
                str(snap["dataset"]) != dataset
                or int(snap["generation"]) != generation
                or str(snap["snapshot_hash"]) != snapshot_hash
            ):
                raise SyncConflictError("Snapshot receipt metadata does not match the recorded snapshot")
            conn.execute(
                """
                INSERT INTO snapshot_receipts
                    (tenant, device_id, dataset, epoch, generation, snapshot_id, snapshot_hash, acked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant, device_id, dataset) DO UPDATE
                    SET epoch = excluded.epoch,
                        generation = excluded.generation,
                        snapshot_id = excluded.snapshot_id,
                        snapshot_hash = excluded.snapshot_hash,
                        acked_at = excluded.acked_at
                """,
                (tenant, device_id, dataset, epoch, generation, snapshot_id, snapshot_hash, stamp),
            )

    def get_snapshot_receipt(self, tenant: str, device_id: str, dataset: str) -> Optional[dict[str, Any]]:
        with self._conn(write=False) as conn:
            row = conn.execute(
                """
                SELECT dataset, epoch, generation, snapshot_id, snapshot_hash, acked_at
                  FROM snapshot_receipts
                 WHERE tenant = ? AND device_id = ? AND dataset = ?
                """,
                (tenant, device_id, dataset),
            ).fetchone()
            return dict(row) if row is not None else None

    # ── Dispatch ledger (implements DispatchPort) ────────────────────────

    def enqueue(
        self,
        principal: DevicePrincipal,
        source_ref: Mapping[str, Any],
        intent: Mapping[str, Any],
        *,
        expires_at: str,
        job_id: Optional[str] = None,
        attempt_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> DispatchJob:
        """Register a bounded cloud -> PC execution request in the dispatch ledger."""
        moment = now or self._clock()
        exp = parse_iso(expires_at, field_name="expires_at")
        if exp <= moment:
            raise SyncInvalidError("Dispatch job expires_at must be in the future")
        if not isinstance(source_ref, Mapping) or not source_ref:
            raise SyncInvalidError("source_ref must be a non-empty mapping")
        if not isinstance(intent, Mapping):
            raise SyncInvalidError("intent must be a mapping")

        job_kind = canonical_job_kind(str(intent.get("job_kind") or ""))
        if job_kind not in ALLOWED_JOB_KINDS:
            raise SyncInvalidError("Dispatch job_kind must be agent_run or team_run")
        target_id = validate_target_id(intent.get("target_id"))
        workspace_alias = validate_workspace_alias(intent.get("workspace_alias"))
        permission = str(intent.get("permission") or "plan")
        if permission not in ALLOWED_DISPATCH_PERMISSIONS:
            raise SyncInvalidError("Dispatch permission must be plan or edits")
        query = intent.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 16_000:
            raise SyncInvalidError("Dispatch query must be non-empty text up to 16000 characters")

        jid = validate_job_id(job_id, field_name="job_id") if job_id else f"job_{uuid.uuid4().hex[:24]}"
        aid = validate_job_id(attempt_id, field_name="attempt_id") if attempt_id else f"att_{uuid.uuid4().hex[:16]}"
        src = dict(source_ref)
        if len(json.dumps(src, ensure_ascii=False).encode("utf-8")) > 16_000:
            raise SyncInvalidError("Dispatch source reference exceeds size limit")
        payload_hash = DispatchJob.compute_payload_hash(
            job_kind=job_kind,
            target_id=target_id,
            workspace_alias=workspace_alias,
            permission=permission,
            query=query,
            source_ref=src,
        )
        stamp = format_iso(moment)

        with self._conn(write=True) as conn:
            epoch = str(conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()["value"])
            existing = conn.execute(
                "SELECT * FROM dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (jid, aid),
            ).fetchone()
            if existing is not None:
                if (
                    str(existing["tenant"]) == principal.tenant
                    and str(existing["device_id"]) == principal.device_id
                    and str(existing["payload_hash"]) == payload_hash
                    and str(existing["epoch"]) == epoch
                ):
                    return self._row_to_job(existing)
                raise SyncConflictError(
                    "A dispatch job with this job_id and attempt_id already exists with different content"
                )
            if conn.execute(
                "SELECT COUNT(*) FROM dispatch_jobs WHERE tenant = ? AND device_id = ?",
                (principal.tenant, principal.device_id),
            ).fetchone()[0] >= self.max_idempotency_rows or conn.execute("SELECT COUNT(*) FROM dispatch_jobs").fetchone()[0] >= 100_000:
                raise SyncError("Device dispatch history capacity reached", status=429, code="dispatch_capacity")
            # Expire overdue jobs before enforcing pending-job quota
            conn.execute(
                """
                UPDATE dispatch_jobs
                   SET status = 'expired', completed_at = ?
                 WHERE tenant = ? AND device_id = ? AND status IN ('queued', 'acked') AND expires_at <= ?
                """,
                (stamp, principal.tenant, principal.device_id, stamp),
            )
            pending_cnt = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM dispatch_jobs
                     WHERE tenant = ? AND device_id = ? AND epoch = ? AND status IN ('queued', 'acked')
                    """,
                    (principal.tenant, principal.device_id, epoch),
                ).fetchone()["cnt"]
            )
            if pending_cnt >= self.max_pending_jobs:
                raise SyncError(
                    f"Device already has {self.max_pending_jobs} pending dispatch jobs",
                    status=429,
                    code="too_many_pending_jobs",
                )
            conn.execute(
                """
                INSERT INTO dispatch_jobs
                    (job_id, attempt_id, epoch, tenant, device_id, source_ref_json,
                     job_kind, target_id, workspace_alias, permission, query,
                     payload_hash, status, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    jid, aid, epoch, principal.tenant, principal.device_id,
                    json.dumps(src, ensure_ascii=False),
                    job_kind, target_id, workspace_alias, permission, query,
                    payload_hash, stamp, format_iso(exp),
                ),
            )
            created = conn.execute(
                "SELECT * FROM dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (jid, aid),
            ).fetchone()
            assert created is not None
            return self._row_to_job(created)

    def _row_to_job(self, row: sqlite3.Row) -> DispatchJob:
        return DispatchJob(
            job_id=str(row["job_id"]),
            attempt_id=str(row["attempt_id"]),
            epoch=str(row["epoch"]),
            tenant=str(row["tenant"]),
            device_id=str(row["device_id"]),
            source_ref=json.loads(str(row["source_ref_json"])),
            job_kind=canonical_job_kind(str(row["job_kind"])),
            target_id=str(row["target_id"]),
            workspace_alias=row["workspace_alias"],
            permission=str(row["permission"]),
            query=str(row["query"]),
            payload_hash=str(row["payload_hash"]),
            created_at=str(row["created_at"]),
            expires_at=str(row["expires_at"]),
            status=str(row["status"]),
        )

    def list_pending_jobs(self, *, tenant: str, device_id: str, now: Optional[datetime] = None) -> list[DispatchJob]:
        """Return only unexpired jobs for `(tenant, device_id)` in the CURRENT epoch."""
        moment = now or self._clock()
        stamp = format_iso(moment)
        with self._conn(write=True) as conn:
            epoch = str(conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()["value"])
            conn.execute(
                """
                UPDATE dispatch_jobs
                   SET status = 'expired', completed_at = ?
                 WHERE tenant = ? AND device_id = ? AND status IN ('queued', 'acked') AND expires_at <= ?
                """,
                (stamp, tenant, device_id, stamp),
            )
            rows = conn.execute(
                """
                SELECT * FROM dispatch_jobs
                 WHERE tenant = ? AND device_id = ? AND epoch = ?
                   AND status IN ('queued', 'acked') AND expires_at > ?
                 ORDER BY created_at ASC, job_id ASC, attempt_id ASC
                 LIMIT ?
                """,
                (tenant, device_id, epoch, stamp, self.max_pending_jobs),
            ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def list_jobs_for_device(self, *, tenant: str, device_id: str,
                             max_items: Optional[int] = None) -> list[dict[str, Any]]:
        limit = min(self.max_idempotency_rows, max_items) if max_items is not None else self.max_idempotency_rows
        with self._conn(write=False) as conn:
            rows = conn.execute(
                """
                SELECT * FROM dispatch_jobs
                 WHERE tenant = ? AND device_id = ?
                 ORDER BY created_at ASC, job_id ASC, attempt_id ASC
                 LIMIT ?
                """,
                (tenant, device_id, limit + 1),
            ).fetchall()
            if len(rows) > limit:
                raise SyncError("Dispatch dataset exceeds read budget", status=413, code="snapshot_too_large")
            out: list[dict[str, Any]] = []
            for r in rows:
                d = self._row_to_job(r).to_dict()
                d.update({
                    "acked_at": r["acked_at"],
                    "result_outcome": r["result_outcome"],
                    "result_summary": r["result_summary"],
                    "local_run_id": r["local_run_id"],
                    "error_code": r["error_code"],
                    "completed_at": r["completed_at"],
                })
                out.append(d)
            return out

    def get_job(self, *, tenant: str, device_id: str, job_id: str, attempt_id: str) -> Optional[dict[str, Any]]:
        with self._conn(write=False) as conn:
            row = conn.execute(
                """
                SELECT * FROM dispatch_jobs
                 WHERE tenant = ? AND device_id = ? AND job_id = ? AND attempt_id = ?
                """,
                (tenant, device_id, job_id, attempt_id),
            ).fetchone()
            if row is None:
                return None
            d = self._row_to_job(row).to_dict()
            d.update({
                "acked_at": row["acked_at"],
                "result_outcome": row["result_outcome"],
                "result_summary": row["result_summary"],
                "local_run_id": row["local_run_id"],
                "error_code": row["error_code"],
                "completed_at": row["completed_at"],
            })
            return d

    def ack_job(
        self,
        *,
        tenant: str,
        device_id: str,
        job_id: str,
        attempt_id: str,
        epoch: str,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            cur_epoch = str(conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()["value"])
            if epoch != cur_epoch:
                raise EpochMismatchError("Cannot acknowledge job from an outdated epoch", current_epoch=cur_epoch)
            row = conn.execute(
                """
                SELECT * FROM dispatch_jobs
                 WHERE tenant = ? AND device_id = ? AND job_id = ? AND attempt_id = ?
                """,
                (tenant, device_id, job_id, attempt_id),
            ).fetchone()
            if row is None:
                raise SyncNotFoundError("Dispatch job not found")
            if str(row["epoch"]) != cur_epoch:
                raise EpochMismatchError("Dispatch job belongs to an outdated epoch", current_epoch=cur_epoch)
            status = str(row["status"])
            if status == "queued":
                conn.execute(
                    """
                    UPDATE dispatch_jobs SET status = 'acked', acked_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (stamp, job_id, attempt_id),
                )
                status = "acked"
            elif status in _TERMINAL_JOB_STATES:
                raise SyncConflictError("Cannot acknowledge a dispatch job that is already terminal")
            return {"job_id": job_id, "attempt_id": attempt_id, "status": status}

    def record_result(
        self,
        *,
        tenant: str,
        device_id: str,
        submission: DispatchResultSubmission,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if submission.outcome not in JOB_OUTCOMES:
            raise SyncInvalidError("Invalid dispatch result outcome")
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            cur_epoch = str(conn.execute("SELECT value FROM sync_meta WHERE key = 'epoch'").fetchone()["value"])
            if submission.epoch != cur_epoch:
                raise EpochMismatchError("Cannot submit result for an outdated epoch", current_epoch=cur_epoch)
            row = conn.execute(
                """
                SELECT * FROM dispatch_jobs
                 WHERE tenant = ? AND device_id = ? AND job_id = ? AND attempt_id = ?
                """,
                (tenant, device_id, submission.job_id, submission.attempt_id),
            ).fetchone()
            if row is None:
                raise SyncNotFoundError("Dispatch job not found")
            if str(row["epoch"]) != cur_epoch:
                raise EpochMismatchError("Dispatch job belongs to an outdated epoch", current_epoch=cur_epoch)
            status = str(row["status"])
            if status in _TERMINAL_JOB_STATES:
                same = (
                    row["result_outcome"] == submission.outcome
                    and (row["result_summary"] or "") == submission.summary
                    and row["local_run_id"] == submission.local_run_id
                    and row["error_code"] == submission.error_code
                )
                if same:
                    return {
                        "job_id": submission.job_id,
                        "attempt_id": submission.attempt_id,
                        "status": status,
                        "outcome": submission.outcome,
                        "idempotent": True,
                    }
                raise SyncConflictError("Dispatch job already has a different terminal result")
            conn.execute(
                """
                UPDATE dispatch_jobs
                   SET status = ?,
                       result_outcome = ?,
                       result_summary = ?,
                       local_run_id = ?,
                       error_code = ?,
                       completed_at = ?
                 WHERE job_id = ? AND attempt_id = ?
                """,
                (
                    submission.outcome,
                    submission.outcome,
                    submission.summary,
                    submission.local_run_id,
                    submission.error_code,
                    stamp,
                    submission.job_id,
                    submission.attempt_id,
                ),
            )
            return {
                "job_id": submission.job_id,
                "attempt_id": submission.attempt_id,
                "status": submission.outcome,
                "outcome": submission.outcome,
                "idempotent": False,
            }
