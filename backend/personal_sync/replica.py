"""PC-side read-only replica and durable outbox (NPP-9).

Stored in an isolated PC sidecar SQLite file — never modifies the PC's local
owner memory (`owner_id=None`), local credentials, or execution policies.

Guarantees:
- Replica items are read-only; updates occur exclusively via atomic multi-page
  staged snapshot swap (`begin_staging` -> `stage_page` -> `commit_staged_snapshot`).
- Refuses generation regression within the same epoch.
- Interrupted downloads, missing pages, or corrupt hashes abort staging and leave
  the prior committed replica completely intact.
- Global `epoch` and `last_sync_at` advance ONLY when a complete sync cycle succeeds
  across all expected datasets (`mark_sync_complete`), preventing partially stale
  replicas from appearing globally fresh.
- PC-originated proposals and dispatch results are queued in a durable outbox
  that preserves BOTH `request_id` AND original `expires_at` + `credential_generation`
  across offline retries, and marks stale-version conflicts explicitly without
  ever auto-overwriting.
- Online revocation confirmation wipes and removes the local replica files.
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

from backend import atomic_io
from backend.personal_sync.protocol import (
    ALLOWED_PROPOSAL_KINDS,
    DEFAULT_STALE_AFTER_SECONDS,
    JOB_OUTCOMES,
    MAX_REQUEST_BODY_BYTES,
    MAX_REQUEST_TTL_SECONDS,
    MAX_SNAPSHOT_BYTES,
    MAX_SNAPSHOT_ITEMS,
    MAX_PAGE_SIZE,
    DeviceRevokedError,
    ReplicaIntegrityError,
    ReplicaAccessChangedError,
    ReceiptSubmission,
    SnapshotHeader,
    SnapshotItem,
    SnapshotPage,
    SyncInvalidError,
    compute_page_hash,
    compute_snapshot_hash,
    format_iso,
    parse_iso,
    utc_now,
    validate_request_id,
    body_fingerprint,
    validate_epoch,
    SyncForbiddenError,
)

DEFAULT_OUTBOX_TTL_SECONDS = 3600

_REPLICA_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS replica_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS replica_datasets (
    dataset TEXT PRIMARY KEY,
    epoch TEXT NOT NULL,
    generation INTEGER NOT NULL,
    snapshot_id TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    item_count INTEGER NOT NULL,
    synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS replica_items (
    dataset TEXT NOT NULL,
    item_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (dataset, item_id)
);

CREATE TABLE IF NOT EXISTS staging_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    dataset TEXT NOT NULL,
    epoch TEXT NOT NULL,
    generation INTEGER NOT NULL,
    item_count INTEGER NOT NULL,
    page_count INTEGER NOT NULL,
    expected_hash TEXT NOT NULL,
    access_revision INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS staging_pages (
    snapshot_id TEXT NOT NULL,
    page_index INTEGER NOT NULL,
    items_json TEXT NOT NULL,
    item_count INTEGER NOT NULL,
    page_hash TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, page_index),
    FOREIGN KEY (snapshot_id) REFERENCES staging_snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS outbox (
    outbox_id TEXT PRIMARY KEY,
    entry_type TEXT NOT NULL,
    kind TEXT NOT NULL,
    request_id TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    credential_generation INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    response_json TEXT,
    conflict_detail_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class ReplicaStore:
    """PC-side read-only replica + atomic staging + durable outbox."""

    def __init__(
        self,
        db_path: Path,
        *,
        clock: Callable[[], datetime] = utc_now,
        stale_after_seconds: int = DEFAULT_STALE_AFTER_SECONDS,
    ) -> None:
        self.db_path = Path(db_path)
        self._clock = clock
        self.stale_after_seconds = int(stale_after_seconds)
        self._revoked = self.revocation_marker.exists()
        if self._revoked:
            self.wipe_on_revocation()
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def revocation_marker(self) -> Path:
        return Path(str(self.db_path) + ".revoked")

    def bind_identity(self, tenant: str, device_id: str, *, credential_generation: Optional[int] = None,
                      scopes: Optional[Mapping[str, str]] = None) -> Optional[int]:
        """한 sidecar는 PC 등록 주체 하나에만 귀속된다."""
        if scopes is not None and credential_generation is None:
            raise SyncInvalidError("Verified access requires a registered credential generation")
        binding = body_fingerprint([tenant, device_id])
        with self._conn(write=True) as conn:
            row = conn.execute("SELECT value FROM replica_meta WHERE key = 'identity'").fetchone()
            if row is not None:
                if row["value"] != binding:
                    raise SyncForbiddenError("Replica belongs to another device")
            else:
                if any(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                       for table in ("replica_items", "replica_datasets", "staging_snapshots", "outbox")):
                    raise SyncForbiddenError("Unbound replica data cannot be adopted")
                conn.execute("INSERT INTO replica_meta VALUES ('identity', ?)", (binding,))
            if credential_generation is not None:
                if type(credential_generation) is not int or credential_generation < 1:
                    raise SyncInvalidError("Credential generation must be a positive integer")
                current = conn.execute(
                    "SELECT value FROM replica_meta WHERE key = 'credential_generation'"
                ).fetchone()
                if current is not None and credential_generation < int(current["value"]):
                    raise SyncForbiddenError("Replica registration generation regressed")
                if current is None or credential_generation != int(current["value"]):
                    self._restrict_access_locked(conn, {}, force=True)
                conn.execute(
                    """INSERT INTO replica_meta VALUES ('credential_generation', ?)
                       ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                    (str(credential_generation),),
                )
            # 서버에서 함께 검증된 identity/generation/scope를 한 쓰기 트랜잭션에 결합한다.
            if scopes is not None:
                return self._restrict_access_locked(conn, scopes)
        return None

    def registration_fingerprint(self) -> Optional[str]:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT value FROM replica_meta WHERE key = 'identity'").fetchone()
            return str(row["value"]) if row else None

    def restrict_access(self, scopes: Mapping[str, str]) -> int:
        """권한이 없거나 변경된 dataset을 다음 pull 이전에 원자적으로 제거한다."""
        with self._conn(write=True) as conn:
            return self._restrict_access_locked(conn, scopes)

    @staticmethod
    def _access_revision_locked(conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT value FROM replica_meta WHERE key = 'access_revision'").fetchone()
        return int(row["value"]) if row else 0

    def access_revision(self) -> int:
        with self._conn(write=False) as conn:
            return self._access_revision_locked(conn)

    def _restrict_access_locked(self, conn: sqlite3.Connection, scopes: Mapping[str, str], *, force: bool = False) -> int:
        prior = conn.execute("SELECT value FROM replica_meta WHERE key = 'scopes'").fetchone()
        old = json.loads(prior["value"]) if prior is not None else {}
        revision = self._access_revision_locked(conn)
        removed = [r["dataset"] for r in conn.execute("SELECT dataset FROM replica_datasets UNION SELECT dataset FROM replica_items")
                   if force or r["dataset"] not in scopes or old.get(r["dataset"]) != scopes[r["dataset"]]]
        for dataset in removed:
            conn.execute("DELETE FROM replica_items WHERE dataset = ?", (dataset,))
            conn.execute("DELETE FROM replica_datasets WHERE dataset = ?", (dataset,))
        if force or prior is None or old != dict(scopes) or removed:
            revision += 1
            conn.execute("DELETE FROM staging_snapshots")
            conn.execute("DELETE FROM replica_meta WHERE key = 'last_sync_at'")
            conn.execute("INSERT INTO replica_meta VALUES ('incomplete', '1') ON CONFLICT(key) DO UPDATE SET value = '1'")
            conn.execute(
                """UPDATE outbox SET status = 'conflict', last_error = 'sync_access_changed'
                   WHERE entry_type = 'receipt' AND status = 'pending'"""
            )
        conn.execute("INSERT INTO replica_meta VALUES ('scopes', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (json.dumps(dict(scopes), sort_keys=True),))
        conn.execute("INSERT INTO replica_meta VALUES ('access_revision', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (str(revision),))
        return revision

    def invalidate_access(self, *, expected_revision: Optional[int] = None,
                          denied_outbox_id: Optional[str] = None,
                          now: Optional[datetime] = None) -> bool:
        """권한 폐기와 거절된 논리 요청의 종결을 동일 트랜잭션에 기록한다."""
        with self._conn(write=True) as conn:
            terminalized = False
            if denied_outbox_id is not None:
                detail = {"code": "outbox_permission_denied", "detail": "Request forbidden; manual resubmission is required"}
                result = conn.execute(
                    """UPDATE outbox
                       SET status = 'conflict', attempts = attempts + 1, conflict_detail_json = ?,
                           last_error = ?, updated_at = ?
                       WHERE outbox_id = ? AND status = 'pending'""",
                    (json.dumps(detail), detail["code"], format_iso(now or self._clock()), denied_outbox_id),
                )
                terminalized = result.rowcount == 1
            if expected_revision is not None and self._access_revision_locked(conn) != expected_revision:
                # 이후 검증된 scope는 지우지 않되, 명시적으로 거절된 요청은 종결한다.
                return terminalized
            self._restrict_access_locked(conn, {}, force=True)
            return terminalized

    def _assert_access(self, conn: sqlite3.Connection, revision: Optional[int], dataset: Optional[str] = None) -> None:
        scope_row = conn.execute("SELECT value FROM replica_meta WHERE key = 'scopes'").fetchone()
        if scope_row is None:
            # 등록되지 않은 독립 저장소의 상태기 시험에 한해서만 fence 없는 staging을 허용한다.
            if revision is None and conn.execute("SELECT 1 FROM replica_meta WHERE key = 'identity'").fetchone() is None:
                return
            raise ReplicaAccessChangedError("Replica access has not been verified")
        if revision != self._access_revision_locked(conn):
            raise ReplicaAccessChangedError("Replica access revision changed")
        if dataset is not None and dataset not in json.loads(scope_row["value"]):
            raise ReplicaAccessChangedError("Dataset is outside current replica access")

    def require_access_revision(self, revision: int) -> None:
        with self._conn(write=False) as conn:
            self._assert_access(conn, revision)

    def observe_epoch(self, epoch: str, revision: Optional[int] = None) -> None:
        """이미 지나간 epoch는 재수락하지 않고 부분 동기화에서도 전환을 영속화한다."""
        validate_epoch(epoch)
        with self._conn(write=True) as conn:
            row = conn.execute("SELECT value FROM replica_meta WHERE key = 'observed_epoch'").fetchone()
            previous = row["value"] if row is not None else None
            serial = conn.execute("SELECT value FROM replica_meta WHERE key = 'epoch_revision'").fetchone()
            if revision is not None:
                if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
                    raise ReplicaIntegrityError("Invalid epoch revision")
                if serial is not None and (revision < int(serial["value"]) or
                        (revision == int(serial["value"]) and previous != epoch)):
                    raise ReplicaIntegrityError("Refusing epoch revision regression")
                conn.execute("INSERT INTO replica_meta VALUES ('epoch_revision', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                             (str(revision),))
            elif serial is not None and previous != epoch:
                raise ReplicaIntegrityError("New epoch requires authenticated revision")
            if previous == epoch:
                return
            seen = conn.execute("SELECT value FROM replica_meta WHERE key = 'retired_epochs'").fetchone()
            retired = json.loads(seen["value"]) if seen else []
            if epoch in retired:
                raise ReplicaIntegrityError("Refusing retired epoch")
            if previous is not None:
                if len(retired) >= 2000:
                    raise ReplicaIntegrityError("Epoch history capacity reached")
                retired.append(previous)
            conn.execute("INSERT INTO replica_meta VALUES ('retired_epochs', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (json.dumps(retired),))
            conn.execute("INSERT INTO replica_meta VALUES ('observed_epoch', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (epoch,))
            conn.execute("DELETE FROM staging_snapshots")
            conn.execute("DELETE FROM replica_meta WHERE key = 'last_sync_at'")

    def _require_active(self) -> None:
        if self._revoked or self.revocation_marker.exists():
            raise DeviceRevokedError("Local replica was wiped after device revocation")

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        self._require_active()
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

    def _init_schema(self) -> None:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.executescript(_REPLICA_SCHEMA_SQL)
            if "item_count" not in {row[1] for row in conn.execute("PRAGMA table_info(staging_pages)")}:
                raise SyncInvalidError("Incompatible draft replica schema; explicit migration is required")
            if "access_revision" not in {row[1] for row in conn.execute("PRAGMA table_info(staging_snapshots)")}:
                raise SyncInvalidError("Incompatible draft replica schema; explicit migration is required")
        finally:
            conn.close()

    # ── Read-only replica inspection ─────────────────────────────────────

    def is_revoked(self) -> bool:
        return self._revoked or self.revocation_marker.exists()

    def observed_epoch(self) -> Optional[str]:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT value FROM replica_meta WHERE key = 'observed_epoch'").fetchone()
            return str(row["value"]) if row else None

    def current_epoch(self) -> Optional[str]:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT value FROM replica_meta WHERE key = 'epoch'").fetchone()
            return str(row["value"]) if row is not None else None

    def last_sync_at(self) -> Optional[str]:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT value FROM replica_meta WHERE key = 'last_sync_at'").fetchone()
            return str(row["value"]) if row is not None else None

    def is_stale(
        self,
        *,
        now: Optional[datetime] = None,
        stale_after_seconds: Optional[int] = None,
        expected_datasets: Optional[Sequence[str]] = None,
    ) -> bool:
        """Return True if global sync or any committed/expected dataset is stale or on a mixed epoch."""
        moment = now or self._clock()
        ttl = timedelta(seconds=self.stale_after_seconds if stale_after_seconds is None else int(stale_after_seconds))
        with self._conn(write=False) as conn:
            meta_rows = {str(r["key"]): str(r["value"]) for r in conn.execute("SELECT key, value FROM replica_meta").fetchall()}
            last = meta_rows.get("last_sync_at")
            if meta_rows.get("incomplete") == "1":
                return True
            cur_epoch = meta_rows.get("epoch")
            if last is None or cur_epoch is None:
                return True
            if (moment - parse_iso(last, field_name="last_sync_at")) > ttl:
                return True
            ds_rows = {
                str(r["dataset"]): (str(r["epoch"]), str(r["synced_at"]))
                for r in conn.execute("SELECT dataset, epoch, synced_at FROM replica_datasets").fetchall()
            }
            for _ds, (ds_epoch, ds_synced_at) in ds_rows.items():
                if ds_epoch != cur_epoch:
                    return True
                if (moment - parse_iso(ds_synced_at, field_name="synced_at")) > ttl:
                    return True
            if expected_datasets is not None:
                for ds in expected_datasets:
                    if ds not in ds_rows:
                        return True
        return False

    def known_generations(self) -> dict[str, int]:
        with self._conn(write=False) as conn:
            epoch_row = conn.execute("SELECT value FROM replica_meta WHERE key = 'epoch'").fetchone()
            cur_epoch = str(epoch_row["value"]) if epoch_row is not None else None
            rows = conn.execute("SELECT dataset, epoch, generation FROM replica_datasets").fetchall()
            out: dict[str, int] = {}
            for r in rows:
                if cur_epoch is not None and str(r["epoch"]) == cur_epoch:
                    out[str(r["dataset"])] = int(r["generation"])
            return out

    def dataset_state(self, dataset: str) -> Optional[dict[str, Any]]:
        with self._conn(write=False) as conn:
            row = conn.execute(
                """
                SELECT dataset, epoch, generation, snapshot_id, snapshot_hash, item_count, synced_at
                  FROM replica_datasets
                 WHERE dataset = ?
                """,
                (dataset,),
            ).fetchone()
            return dict(row) if row is not None else None

    def list_items(self, dataset: str) -> list[SnapshotItem]:
        with self._conn(write=False) as conn:
            rows = conn.execute(
                """
                SELECT item_id, revision, payload_json
                  FROM replica_items
                 WHERE dataset = ?
                 ORDER BY item_id ASC
                """,
                (dataset,),
            ).fetchall()
            return [
                SnapshotItem(
                    item_id=str(r["item_id"]),
                    revision=str(r["revision"]),
                    payload=json.loads(str(r["payload_json"])),
                )
                for r in rows
            ]

    def get_item(self, dataset: str, item_id: str) -> Optional[SnapshotItem]:
        with self._conn(write=False) as conn:
            row = conn.execute(
                """
                SELECT item_id, revision, payload_json
                  FROM replica_items
                 WHERE dataset = ? AND item_id = ?
                """,
                (dataset, item_id),
            ).fetchone()
            if row is None:
                return None
            return SnapshotItem(
                item_id=str(row["item_id"]),
                revision=str(row["revision"]),
                payload=json.loads(str(row["payload_json"])),
            )

    def mark_sync_incomplete(self) -> None:
        with self._conn(write=True) as conn:
            conn.execute("INSERT INTO replica_meta VALUES ('incomplete', '1') ON CONFLICT(key) DO UPDATE SET value = '1'")

    def mark_sync_complete(
        self,
        *,
        epoch: str,
        unchanged_datasets: Sequence[str] = (),
        expected_datasets: Optional[Sequence[str]] = None,
        access_revision: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> None:
        """Advance global `epoch` and `last_sync_at` ONLY after all datasets in a sync cycle succeeded."""
        with self._conn(write=False) as conn:
            self._assert_access(conn, access_revision)
        self.observe_epoch(epoch)
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            self._assert_access(conn, access_revision)
            if expected_datasets is not None:
                current = {r["dataset"]: r["epoch"] for r in conn.execute("SELECT dataset, epoch FROM replica_datasets")}
                if set(current) != set(expected_datasets) or any(value != epoch for value in current.values()):
                    raise ReplicaIntegrityError("Incomplete replica cannot be marked current")
            for ds in unchanged_datasets:
                conn.execute(
                    """
                    UPDATE replica_datasets
                       SET synced_at = ?
                     WHERE dataset = ? AND epoch = ?
                    """,
                    (stamp, ds, epoch),
                )
            conn.execute(
                "INSERT INTO replica_meta (key, value) VALUES ('epoch', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (epoch,),
            )
            conn.execute(
                "INSERT INTO replica_meta (key, value) VALUES ('last_sync_at', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (stamp,),
            )
            conn.execute("DELETE FROM replica_meta WHERE key = 'incomplete'")

    def mark_sync_heartbeat(self, *, epoch: str, now: Optional[datetime] = None) -> None:
        """Backwards-compatible alias for `mark_sync_complete` on a clean no-change cycle."""
        self.mark_sync_complete(epoch=epoch, now=now)

    # ── Atomic multi-page staging & swap ─────────────────────────────────

    def begin_staging(self, header: SnapshotHeader, *, now: Optional[datetime] = None,
                      access_revision: Optional[int] = None) -> None:
        if (header.item_count > MAX_SNAPSHOT_ITEMS or header.page_size > MAX_PAGE_SIZE
                or header.page_count > MAX_SNAPSHOT_ITEMS):
            raise ReplicaIntegrityError("Snapshot exceeds replica staging limits")
        with self._conn(write=False) as conn:
            self._assert_access(conn, access_revision, header.dataset)
        self.observe_epoch(header.epoch)
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            self._assert_access(conn, access_revision, header.dataset)
            conn.execute("DELETE FROM staging_snapshots WHERE dataset = ? OR snapshot_id = ?",
                         (header.dataset, header.snapshot_id))
            conn.execute(
                """
                INSERT INTO staging_snapshots
                    (snapshot_id, dataset, epoch, generation, item_count, page_count, expected_hash, access_revision, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    header.snapshot_id,
                    header.dataset,
                    header.epoch,
                    header.generation,
                    header.item_count,
                    header.page_count,
                    header.snapshot_hash,
                    access_revision,
                    stamp,
                ),
            )

    def stage_page(self, page: SnapshotPage, *, access_revision: Optional[int] = None) -> None:
        computed_page_hash = compute_page_hash(page.items)
        if computed_page_hash != page.page_hash:
            raise ReplicaIntegrityError("Snapshot page hash mismatch; rejecting corrupted page")

        with self._conn(write=True) as conn:
            staged = conn.execute(
                "SELECT * FROM staging_snapshots WHERE snapshot_id = ?",
                (page.snapshot_id,),
            ).fetchone()
            if staged is None:
                raise ReplicaIntegrityError("Staging snapshot header was not initialized")
            if staged["access_revision"] != access_revision:
                raise ReplicaAccessChangedError("Staging snapshot belongs to a different access revision")
            self._assert_access(conn, access_revision, staged["dataset"])
            if (
                str(staged["dataset"]) != page.dataset
                or str(staged["epoch"]) != page.epoch
                or int(staged["generation"]) != page.generation
                or int(staged["page_count"]) != page.page_count
                or str(staged["expected_hash"]) != page.snapshot_hash
            ):
                raise ReplicaIntegrityError("Snapshot page metadata does not match staged snapshot header")
            if page.page_index < 0 or page.page_index >= int(staged["page_count"]):
                raise ReplicaIntegrityError("Snapshot page_index out of range")

            serialized = json.dumps([it.to_dict() for it in page.items], ensure_ascii=False)
            if len(page.items) > MAX_PAGE_SIZE or len(serialized.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
                raise ReplicaIntegrityError("Snapshot page exceeds replica staging limits")
            usage = conn.execute(
                """SELECT COALESCE(SUM(LENGTH(CAST(items_json AS BLOB))), 0) AS bytes,
                          COALESCE(SUM(item_count), 0) AS items
                   FROM staging_pages WHERE snapshot_id = ? AND page_index != ?""",
                (page.snapshot_id, page.page_index),
            ).fetchone()
            if usage["bytes"] + len(serialized.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
                raise ReplicaIntegrityError("Snapshot exceeds replica staging byte limit")
            if usage["items"] + len(page.items) > int(staged["item_count"]):
                raise ReplicaIntegrityError("Snapshot exceeds declared item count")
            conn.execute(
                """
                INSERT INTO staging_pages (snapshot_id, page_index, items_json, item_count, page_hash)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_id, page_index) DO UPDATE
                    SET items_json = excluded.items_json, item_count = excluded.item_count, page_hash = excluded.page_hash
                """,
                (page.snapshot_id, page.page_index, serialized, len(page.items), page.page_hash),
            )

    def abort_staging(self, snapshot_id: str, *, access_revision: Optional[int] = None) -> None:
        with self._conn(write=True) as conn:
            conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ? AND access_revision IS ?",
                         (snapshot_id, access_revision))

    def commit_staged_snapshot(self, snapshot_id: str, *, now: Optional[datetime] = None,
                               receipt_generation: Optional[int] = None,
                               access_revision: Optional[int] = None) -> dict[str, Any]:
        """Verify completeness, monotonic generation, and full hash; atomically swap one dataset.

        Does NOT update global `replica_meta['epoch']` or `last_sync_at`; callers invoke
        `mark_sync_complete` only after all datasets in a sync cycle succeed.
        """
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            staged = conn.execute(
                "SELECT * FROM staging_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
            if staged is None:
                raise ReplicaIntegrityError("No staged snapshot found to commit")
            if staged["access_revision"] != access_revision:
                raise ReplicaAccessChangedError("Staging snapshot belongs to a different access revision")
            self._assert_access(conn, access_revision, staged["dataset"])

            page_count = int(staged["page_count"])
            expected_count = int(staged["item_count"])
            expected_hash = str(staged["expected_hash"])
            dataset = str(staged["dataset"])
            epoch = str(staged["epoch"])
            generation = int(staged["generation"])

            observed = conn.execute("SELECT value FROM replica_meta WHERE key = 'observed_epoch'").fetchone()
            if observed is None or observed["value"] != epoch:
                raise ReplicaIntegrityError("Snapshot belongs to an unverified epoch")
            # Prevent generation regression within the same epoch
            prior = conn.execute(
                "SELECT epoch, generation, snapshot_hash FROM replica_datasets WHERE dataset = ?",
                (dataset,),
            ).fetchone()
            if prior is not None and str(prior["epoch"]) == epoch and (generation < int(prior["generation"]) or
                    (generation == int(prior["generation"]) and expected_hash != prior["snapshot_hash"])):
                conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ?", (snapshot_id,))
                raise ReplicaIntegrityError(
                    "Refusing snapshot generation regression; preserving newer committed replica"
                )

            pages = conn.execute(
                """
                SELECT page_index, items_json, page_hash
                  FROM staging_pages
                 WHERE snapshot_id = ?
                 ORDER BY page_index ASC
                """,
                (snapshot_id,),
            ).fetchall()

            indices = [int(p["page_index"]) for p in pages]
            if indices != list(range(page_count)):
                conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ?", (snapshot_id,))
                raise ReplicaIntegrityError("Incomplete snapshot page set; preserving prior replica")

            all_items: list[SnapshotItem] = []
            seen_ids: set[str] = set()
            for p in pages:
                page_items = [SnapshotItem.from_dict(d) for d in json.loads(str(p["items_json"]))]
                if compute_page_hash(page_items) != str(p["page_hash"]):
                    conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ?", (snapshot_id,))
                    raise ReplicaIntegrityError("Staged page hash mismatch; preserving prior replica")
                for it in page_items:
                    if it.item_id in seen_ids:
                        conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ?", (snapshot_id,))
                        raise ReplicaIntegrityError("Duplicate item_id across snapshot pages; preserving prior replica")
                    seen_ids.add(it.item_id)
                    all_items.append(it)

            if len(all_items) != expected_count:
                conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ?", (snapshot_id,))
                raise ReplicaIntegrityError("Snapshot item count mismatch; preserving prior replica")

            actual_hash = compute_snapshot_hash(all_items)
            if actual_hash != expected_hash:
                conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ?", (snapshot_id,))
                raise ReplicaIntegrityError("Snapshot integrity hash mismatch; preserving prior replica")

            # Atomic swap for this dataset inside the single BEGIN IMMEDIATE transaction
            conn.execute("DELETE FROM replica_items WHERE dataset = ?", (dataset,))
            if all_items:
                conn.executemany(
                    """
                    INSERT INTO replica_items (dataset, item_id, revision, payload_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    [
                        (dataset, it.item_id, it.revision, json.dumps(it.payload, ensure_ascii=False))
                        for it in all_items
                    ],
                )
            conn.execute(
                """
                INSERT INTO replica_datasets
                    (dataset, epoch, generation, snapshot_id, snapshot_hash, item_count, synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dataset) DO UPDATE
                    SET epoch = excluded.epoch,
                        generation = excluded.generation,
                        snapshot_id = excluded.snapshot_id,
                        snapshot_hash = excluded.snapshot_hash,
                        item_count = excluded.item_count,
                        synced_at = excluded.synced_at
                """,
                (dataset, epoch, generation, snapshot_id, expected_hash, len(all_items), stamp),
            )
            if receipt_generation is not None:
                receipt = ReceiptSubmission(
                    request_id="rcpt_" + body_fingerprint([snapshot_id, receipt_generation]),
                    expires_at=format_iso((now or self._clock()) + timedelta(seconds=DEFAULT_OUTBOX_TTL_SECONDS)),
                    snapshot_receipts=({"dataset": dataset, "epoch": epoch, "generation": generation,
                                        "snapshot_id": snapshot_id, "snapshot_hash": expected_hash},),
                )
                self._insert_receipt(conn, receipt, use_job_token=False,
                                     credential_generation=receipt_generation, stamp=stamp)
            conn.execute("DELETE FROM staging_snapshots WHERE snapshot_id = ?", (snapshot_id,))

        return {
            "dataset": dataset,
            "epoch": epoch,
            "generation": generation,
            "snapshot_id": snapshot_id,
            "snapshot_hash": expected_hash,
            "item_count": len(all_items),
            "synced_at": stamp,
        }

    # ── Durable outbox ───────────────────────────────────────────────────

    def _compute_outbox_expiry(self, *, moment: datetime, expires_at: Optional[str], ttl_seconds: int) -> str:
        if expires_at is not None:
            parsed = parse_iso(expires_at, field_name="expires_at")
            return format_iso(parsed)
        bounded_ttl = max(60, min(int(ttl_seconds), MAX_REQUEST_TTL_SECONDS))
        return format_iso(moment + timedelta(seconds=bounded_ttl))

    def enqueue_proposal(
        self,
        *,
        kind: str,
        payload: Mapping[str, Any],
        request_id: Optional[str] = None,
        expires_at: Optional[str] = None,
        ttl_seconds: int = DEFAULT_OUTBOX_TTL_SECONDS,
        credential_generation: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if kind not in ALLOWED_PROPOSAL_KINDS:
            raise SyncInvalidError("Unsupported proposal kind")
        if credential_generation is not None and (type(credential_generation) is not int or credential_generation < 1):
            raise SyncInvalidError("credential_generation must be a positive integer")
        req_id = validate_request_id(request_id) if request_id else f"prop_{uuid.uuid4().hex}"
        outbox_id = f"out_{uuid.uuid4().hex[:24]}"
        moment = now or self._clock()
        stamp = format_iso(moment)
        exp_str = self._compute_outbox_expiry(moment=moment, expires_at=expires_at, ttl_seconds=ttl_seconds)
        with self._conn(write=True) as conn:
            self._require_binding(conn)
            current = conn.execute("SELECT value FROM replica_meta WHERE key = 'credential_generation'").fetchone()
            if current is None:
                raise SyncForbiddenError("Replica credential generation is not registered")
            registered_generation = int(current["value"])
            if credential_generation is not None and credential_generation != registered_generation:
                raise SyncForbiddenError("Proposal generation differs from current registration")
            if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_REQUEST_BODY_BYTES - 1024:
                raise SyncInvalidError("Proposal exceeds local outbox size limit")
            self._require_outbox_capacity(conn)
            conn.execute(
                """
                INSERT INTO outbox
                    (outbox_id, entry_type, kind, request_id, payload_json,
                     expires_at, credential_generation, status, attempts, created_at, updated_at)
                VALUES (?, 'proposal', ?, ?, ?, ?, ?, 'pending', 0, ?, ?)
                """,
                (
                    outbox_id,
                    kind,
                    req_id,
                    json.dumps(dict(payload), ensure_ascii=False),
                    exp_str,
                    registered_generation,
                    stamp,
                    stamp,
                ),
            )
            row = conn.execute("SELECT * FROM outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            assert row is not None
            return self._outbox_dict(row)

    def enqueue_dispatch_result(
        self,
        *,
        job_id: str,
        attempt_id: str,
        epoch: str,
        outcome: str,
        summary: str = "",
        local_run_id: Optional[str] = None,
        error_code: Optional[str] = None,
        request_id: Optional[str] = None,
        expires_at: Optional[str] = None,
        ttl_seconds: int = DEFAULT_OUTBOX_TTL_SECONDS,
        credential_generation: int = 1,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if outcome not in JOB_OUTCOMES:
            raise SyncInvalidError("Invalid dispatch result outcome")
        if isinstance(credential_generation, bool) or credential_generation < 1:
            raise SyncInvalidError("credential_generation must be a positive integer")
        req_id = validate_request_id(request_id) if request_id else f"res_{uuid.uuid4().hex}"
        outbox_id = f"out_{uuid.uuid4().hex[:24]}"
        moment = now or self._clock()
        stamp = format_iso(moment)
        exp_str = self._compute_outbox_expiry(moment=moment, expires_at=expires_at, ttl_seconds=ttl_seconds)
        payload = {
            "job_id": job_id,
            "attempt_id": attempt_id,
            "epoch": epoch,
            "outcome": outcome,
            "summary": summary,
            "local_run_id": local_run_id,
            "error_code": error_code,
        }
        with self._conn(write=True) as conn:
            self._require_binding(conn)
            self._require_outbox_capacity(conn)
            conn.execute(
                """
                INSERT INTO outbox
                    (outbox_id, entry_type, kind, request_id, payload_json,
                     expires_at, credential_generation, status, attempts, created_at, updated_at)
                VALUES (?, 'dispatch_result', 'dispatch.result', ?, ?, ?, ?, 'pending', 0, ?, ?)
                """,
                (
                    outbox_id,
                    req_id,
                    json.dumps(payload, ensure_ascii=False),
                    exp_str,
                    int(credential_generation),
                    stamp,
                    stamp,
                ),
            )
            row = conn.execute("SELECT * FROM outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            assert row is not None
            return self._outbox_dict(row)

    def _outbox_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "outbox_id": str(row["outbox_id"]),
            "entry_type": str(row["entry_type"]),
            "kind": str(row["kind"]),
            "request_id": str(row["request_id"]),
            "payload": json.loads(str(row["payload_json"])),
            "expires_at": str(row["expires_at"]),
            "credential_generation": int(row["credential_generation"]),
            "status": str(row["status"]),
            "attempts": int(row["attempts"]),
            "last_error": row["last_error"],
            "response": json.loads(str(row["response_json"])) if row["response_json"] else None,
            "conflict_detail": json.loads(str(row["conflict_detail_json"])) if row["conflict_detail_json"] else None,
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    @staticmethod
    def _require_outbox_capacity(conn: sqlite3.Connection) -> None:
        if conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] >= 2000:
            raise SyncForbiddenError("Local request history capacity reached")

    @staticmethod
    def _require_binding(conn: sqlite3.Connection) -> None:
        if conn.execute("SELECT 1 FROM replica_meta WHERE key = 'identity'").fetchone() is None:
            raise SyncForbiddenError("Replica must be registered before queuing mutations")

    def enqueue_receipt(self, receipt: ReceiptSubmission, *, use_job_token: bool,
                        credential_generation: int, now: datetime, access_revision: Optional[int] = None) -> None:
        stamp = format_iso(now)
        with self._conn(write=True) as conn:
            self._assert_access(conn, access_revision)
            for snap in receipt.snapshot_receipts:
                self._assert_access(conn, access_revision, snap["dataset"])
            self._insert_receipt(conn, receipt, use_job_token=use_job_token,
                                 credential_generation=credential_generation, stamp=stamp)

    def ensure_snapshot_receipt(self, snapshot: dict[str, Any], *,
                                credential_generation: int, now: datetime, access_revision: Optional[int] = None) -> None:
        receipt = ReceiptSubmission(
            request_id="rcpt_" + uuid.uuid4().hex,
            expires_at=format_iso(now + timedelta(seconds=DEFAULT_OUTBOX_TTL_SECONDS)),
            snapshot_receipts=(snapshot,),
        )
        self.enqueue_receipt(receipt, use_job_token=False,
                             credential_generation=credential_generation, now=now, access_revision=access_revision)

    def _insert_receipt(self, conn: sqlite3.Connection, receipt: ReceiptSubmission, *,
                        use_job_token: bool, credential_generation: int, stamp: str) -> None:
        self._require_binding(conn)
        kind = "jobs" if use_job_token else "snapshots"
        payload = receipt.to_dict()
        # 같은 내용의 미전달/완료 receipt는 새 논리 요청을 만들 필요가 없다.
        for row in conn.execute(
            """SELECT payload_json FROM outbox WHERE entry_type = 'receipt'
               AND kind = ? AND credential_generation = ? AND status IN ('pending', 'sent')""",
            (kind, credential_generation),
        ):
            prior = json.loads(row["payload_json"])
            if (prior.get("snapshot_receipts") == payload.get("snapshot_receipts")
                    and prior.get("job_acks") == payload.get("job_acks")):
                return
        self._require_outbox_capacity(conn)
        conn.execute(
            """INSERT INTO outbox (outbox_id, entry_type, kind, request_id, payload_json,
               expires_at, credential_generation, status, attempts, created_at, updated_at)
               VALUES (?, 'receipt', ?, ?, ?, ?, ?, 'pending', 0, ?, ?)""",
            (uuid.uuid4().hex, kind, receipt.request_id,
             json.dumps(payload), receipt.expires_at, credential_generation, stamp, stamp),
        )

    def find_outbox_request(self, request_id: str) -> Optional[dict[str, Any]]:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT * FROM outbox WHERE request_id = ?", (request_id,)).fetchone()
            return self._outbox_dict(row) if row is not None else None

    def pending_outbox(self) -> list[dict[str, Any]]:
        with self._conn(write=False) as conn:
            rows = conn.execute(
                "SELECT * FROM outbox WHERE status = 'pending' ORDER BY CASE WHEN entry_type = 'receipt' THEN 0 ELSE 1 END, created_at ASC, rowid ASC"
            ).fetchall()
            return [self._outbox_dict(r) for r in rows]

    def get_outbox_entry(self, outbox_id: str) -> Optional[dict[str, Any]]:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT * FROM outbox WHERE outbox_id = ?", (outbox_id,)).fetchone()
            return self._outbox_dict(row) if row is not None else None

    def mark_outbox_sent(self, outbox_id: str, response: dict[str, Any], *, now: Optional[datetime] = None) -> None:
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            conn.execute(
                """
                UPDATE outbox
                   SET status = 'sent',
                       attempts = attempts + 1,
                       last_error = NULL,
                       response_json = ?,
                       updated_at = ?
                 WHERE outbox_id = ?
                """,
                (json.dumps(response, ensure_ascii=False), stamp, outbox_id),
            )

    def mark_outbox_conflict(self, outbox_id: str, conflict_detail: dict[str, Any], *, now: Optional[datetime] = None) -> None:
        """Record an explicit conflict (e.g. stale memory version); never auto-retries or auto-overwrites."""
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            conn.execute(
                """
                UPDATE outbox
                   SET status = 'conflict',
                       attempts = attempts + 1,
                       conflict_detail_json = ?,
                       last_error = ?,
                       updated_at = ?
                 WHERE outbox_id = ?
                """,
                (
                    json.dumps(conflict_detail, ensure_ascii=False),
                    str(conflict_detail.get("detail") or "conflict"),
                    stamp,
                    outbox_id,
                ),
            )

    def mark_outbox_expired(self, outbox_id: str, *, now: Optional[datetime] = None) -> None:
        """Mark an outbox entry expired once its original `expires_at` has elapsed."""
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            conn.execute(
                """
                UPDATE outbox
                   SET status = 'expired',
                       last_error = 'request_expired',
                       updated_at = ?
                 WHERE outbox_id = ? AND status = 'pending'
                """,
                (stamp, outbox_id),
            )

    def record_outbox_retryable_error(self, outbox_id: str, error_message: str, *, now: Optional[datetime] = None) -> None:
        """Keep entry `pending` with its exact same `request_id` & `expires_at` for idempotent retry."""
        stamp = format_iso(now or self._clock())
        with self._conn(write=True) as conn:
            conn.execute(
                """
                UPDATE outbox
                   SET attempts = attempts + 1,
                       last_error = ?,
                       updated_at = ?
                 WHERE outbox_id = ? AND status = 'pending'
                """,
                (error_message[:500], stamp, outbox_id),
            )

    # ── Revocation wipe ──────────────────────────────────────────────────

    def wipe_on_revocation(self, *, remove_files: bool = True) -> None:
        """Remove all replicated data upon online revocation confirmation."""
        self.revocation_marker.parent.mkdir(parents=True, exist_ok=True)
        atomic_io.write_text(self.revocation_marker, "revoked\n")
        self._revoked = True
        if remove_files:
            for suffix in ("", "-wal", "-shm"):
                target = Path(str(self.db_path) + suffix)
                atomic_io.unlink(target, missing_ok=True)
        elif self.db_path.exists():
            # Marker already blocks public reads; clear the physical content without
            # reopening the revoked store through its normal access path.
            with sqlite3.connect(str(self.db_path)) as conn:
                conn.execute("PRAGMA foreign_keys = ON")
                for table in ("replica_items", "replica_datasets", "staging_pages",
                              "staging_snapshots", "outbox", "replica_meta"):
                    conn.execute(f"DELETE FROM {table}")
