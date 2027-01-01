"""SQLite WAL storage for the Nabla Connect Relay Server (Section 6.1 schema)."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from backend.connect_protocol import MAX_DEVICES_PER_OWNER, PROTOCOL_VERSION

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS devices (
  device_id                  TEXT PRIMARY KEY,
  owner_user_id              TEXT NOT NULL,
  public_key_ed25519         TEXT NOT NULL,
  name                       TEXT NOT NULL,
  platform                   TEXT NOT NULL,
  engine_environment_id      TEXT,
  engine_signing_public_key  TEXT,
  direct_endpoints_json      TEXT NOT NULL DEFAULT '[]',
  registration_payload_json  TEXT,
  registration_signature     TEXT,
  protocol_version           INTEGER NOT NULL DEFAULT 1,
  created_at                 INTEGER NOT NULL,
  last_seen_at               INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_devices_owner ON devices(owner_user_id);

CREATE TABLE IF NOT EXISTS removed_devices (
  device_id                  TEXT NOT NULL,
  owner_user_id              TEXT NOT NULL,
  removed_at                 INTEGER NOT NULL,
  PRIMARY KEY (owner_user_id, device_id)
);

CREATE TABLE IF NOT EXISTS removed_device_notices (
  owner_user_id              TEXT NOT NULL,
  device_id                  TEXT NOT NULL,
  removed_at                 INTEGER NOT NULL,
  PRIMARY KEY (owner_user_id, device_id)
);

CREATE TABLE IF NOT EXISTS seen_jti (
  jti                    TEXT PRIMARY KEY,
  expires_at             INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_seen_jti_exp ON seen_jti(expires_at);

CREATE TABLE IF NOT EXISTS audit_events (
  id                     INTEGER PRIMARY KEY AUTOINCREMENT,
  ts                     INTEGER NOT NULL,
  owner_user_id          TEXT,
  device_id              TEXT,
  event_type             TEXT NOT NULL,
  detail_json            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_events(ts);
"""

AUDIT_RETENTION_S = 30 * 86400
AUDIT_MAX_ROWS = 50_000
_AUDIT_PRUNE_EVERY = 128
MAX_REMOVED_PER_OWNER = 64  # An older removal is forgotten, and that computer could come back by itself.


class StoreError(Exception):
    """Base error raised by RelayStore."""


class DeviceOwnershipConflictError(StoreError):
    """Raised when a user tries to overwrite a device_id owned by a different user."""


class DeviceLimitExceededError(StoreError):
    """Raised when an owner exceeds MAX_DEVICES_PER_OWNER."""


class DeviceRemovedError(StoreError):
    """Raised when a computer that was removed from the account comes back by itself (D828)."""


@dataclass(frozen=True)
class DeviceRecord:
    device_id: str
    owner_user_id: str
    public_key_ed25519: str
    name: str
    platform: str
    engine_environment_id: str | None
    direct_endpoints: tuple[str, ...]
    protocol_version: int
    created_at: int
    last_seen_at: int
    engine_signing_public_key: str | None = None
    registration_payload_json: str | None = None
    registration_signature: str | None = None
    engine_account_key: str | None = None
    owner_email: str | None = None

    def to_public_dict(self, *, online: bool) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "platform": self.platform,
            "online": bool(online),
            "last_seen_at": self.last_seen_at,
            "engine_environment_id": self.engine_environment_id,
            "engine_signing_public_key": self.engine_signing_public_key,
            "direct_endpoints": list(self.direct_endpoints),
            "public_key_ed25519": self.public_key_ed25519,
            "registration_payload_json": self.registration_payload_json,
            "registration_signature": self.registration_signature,
            "protocol_version": self.protocol_version,
        }


def _chmod_private(path: Path, mode: int) -> None:
    if os.name == "posix":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _row_to_device(row: sqlite3.Row) -> DeviceRecord:
    try:
        endpoints = json.loads(row["direct_endpoints_json"])
        if not isinstance(endpoints, list):
            endpoints = []
    except (ValueError, TypeError):
        endpoints = []
    keys = row.keys()
    return DeviceRecord(
        device_id=row["device_id"],
        owner_user_id=row["owner_user_id"],
        public_key_ed25519=row["public_key_ed25519"],
        name=row["name"],
        platform=row["platform"],
        engine_environment_id=row["engine_environment_id"],
        direct_endpoints=tuple(str(ep) for ep in endpoints if isinstance(ep, str)),
        protocol_version=int(row["protocol_version"]),
        created_at=int(row["created_at"]),
        last_seen_at=int(row["last_seen_at"]),
        engine_signing_public_key=row["engine_signing_public_key"] if "engine_signing_public_key" in keys else None,
        registration_payload_json=row["registration_payload_json"] if "registration_payload_json" in keys else None,
        registration_signature=row["registration_signature"] if "registration_signature" in keys else None,
        engine_account_key=row["engine_account_key"] if "engine_account_key" in keys else None,
        owner_email=row["owner_email"] if "owner_email" in keys else None,
    )


class RelayStore:
    """Thread-safe SQLite WAL store for Relay devices, JTI replay cache, and audit events."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        _chmod_private(self.db_path.parent, 0o700)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=1000")
            self._conn.executescript(_SCHEMA_SQL)
            self._migrate_schema_locked()
        self._chmod_db_files()
        self._jti_writes = 0
        self._audit_writes = 0

    def _migrate_schema_locked(self) -> None:
        cols = {str(r["name"]) for r in self._conn.execute("PRAGMA table_info(devices)").fetchall()}
        for col, ddl in (
            ("engine_signing_public_key", "TEXT"),
            ("registration_payload_json", "TEXT"),
            ("registration_signature", "TEXT"),
            ("engine_account_key", "TEXT"),
            ("owner_email", "TEXT"),
        ):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE devices ADD COLUMN {col} {ddl}")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_devices_engine_account ON devices(engine_account_key)"
        )

    def _chmod_db_files(self) -> None:
        for candidate in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
        ):
            if candidate.exists():
                _chmod_private(candidate, 0o600)

    def _prune_audit_locked(
        self,
        ts: int,
        *,
        retention_s: int = AUDIT_RETENTION_S,
        max_rows: int = AUDIT_MAX_ROWS,
    ) -> int:
        deleted = 0
        cutoff = int(ts) - int(retention_s)
        cur = self._conn.execute("DELETE FROM audit_events WHERE ts < ?", (cutoff,))
        deleted += int(cur.rowcount or 0)
        if max_rows > 0:
            cur2 = self._conn.execute(
                """
                DELETE FROM audit_events
                WHERE id <= (
                    SELECT id FROM audit_events
                    ORDER BY id DESC
                    LIMIT 1 OFFSET ?
                )
                """,
                (int(max_rows),),
            )
            deleted += int(cur2.rowcount or 0)
        return deleted

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def upsert_device(
        self,
        *,
        device_id: str,
        owner_user_id: str,
        public_key_ed25519: str,
        name: str,
        platform: str,
        engine_environment_id: str | None = None,
        engine_signing_public_key: str | None = None,
        direct_endpoints: Sequence[str] = (),
        registration_payload_json: str | None = None,
        registration_signature: str | None = None,
        engine_account_key: str | None = None,
        owner_email: str | None = None,
        protocol_version: int = PROTOCOL_VERSION,
        rejoin: bool | None = None,
        now: int | None = None,
    ) -> DeviceRecord:
        """`rejoin` says whether a person at that computer asked for it just now. An app that does not say (before 0.5.0) comes back as before."""
        ts = int(time.time()) if now is None else int(now)
        endpoints_json = json.dumps(list(direct_endpoints), separators=(",", ":"))
        norm_email = owner_email.strip().lower() if isinstance(owner_email, str) and owner_email.strip() else None
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT * FROM devices WHERE device_id = ?",
                    (device_id,),
                ).fetchone()
                if existing is not None:
                    if existing["owner_user_id"] != owner_user_id:
                        raise DeviceOwnershipConflictError("device_id is already owned by another account")
                was_removed = self._conn.execute(
                    "DELETE FROM removed_devices WHERE owner_user_id = ? AND device_id = ?", (owner_user_id, device_id)
                ).rowcount
                if was_removed and rejoin is False:
                    raise DeviceRemovedError("this computer was removed from the account")
                if existing is not None:
                    self._conn.execute(
                        """
                        UPDATE devices
                        SET public_key_ed25519 = ?,
                            name = ?,
                            platform = ?,
                            engine_environment_id = ?,
                            engine_signing_public_key = ?,
                            direct_endpoints_json = ?,
                            registration_payload_json = ?,
                            registration_signature = ?,
                            engine_account_key = COALESCE(?, engine_account_key),
                            owner_email = COALESCE(?, owner_email),
                            protocol_version = ?,
                            last_seen_at = MAX(last_seen_at, ?)
                        WHERE device_id = ? AND owner_user_id = ?
                        """,
                        (
                            public_key_ed25519,
                            name,
                            platform,
                            engine_environment_id,
                            engine_signing_public_key,
                            endpoints_json,
                            registration_payload_json,
                            registration_signature,
                            engine_account_key,
                            norm_email,
                            int(protocol_version),
                            ts,
                            device_id,
                            owner_user_id,
                        ),
                    )
                else:
                    count_row = self._conn.execute(
                        "SELECT COUNT(*) AS cnt FROM devices WHERE owner_user_id = ?",
                        (owner_user_id,),
                    ).fetchone()
                    if int(count_row["cnt"]) >= MAX_DEVICES_PER_OWNER:
                        raise DeviceLimitExceededError(
                            f"owner has reached MAX_DEVICES_PER_OWNER ({MAX_DEVICES_PER_OWNER})"
                        )
                    self._conn.execute(
                        """
                        INSERT INTO devices (
                            device_id, owner_user_id, public_key_ed25519, name, platform,
                            engine_environment_id, engine_signing_public_key,
                            direct_endpoints_json, registration_payload_json,
                            registration_signature, engine_account_key, owner_email,
                            protocol_version, created_at, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            device_id,
                            owner_user_id,
                            public_key_ed25519,
                            name,
                            platform,
                            engine_environment_id,
                            engine_signing_public_key,
                            endpoints_json,
                            registration_payload_json,
                            registration_signature,
                            engine_account_key,
                            norm_email,
                            int(protocol_version),
                            ts,
                            ts,
                        ),
                    )
                self._conn.execute(
                    """
                    INSERT INTO audit_events (ts, owner_user_id, device_id, event_type, detail_json)
                    VALUES (?, ?, ?, 'register', ?)
                    """,
                    (ts, owner_user_id, device_id, json.dumps({"platform": platform}, separators=(",", ":"))),
                )
                self._audit_writes += 1
                if self._audit_writes >= _AUDIT_PRUNE_EVERY:
                    self._audit_writes = 0
                    self._prune_audit_locked(ts)
                row = self._conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return _row_to_device(row)

    def get_device(self, device_id: str) -> DeviceRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        return _row_to_device(row) if row is not None else None

    def get_device_for_owner(self, device_id: str, owner_user_id: str) -> DeviceRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM devices WHERE device_id = ? AND owner_user_id = ?",
                (device_id, owner_user_id),
            ).fetchone()
        return _row_to_device(row) if row is not None else None

    def list_devices(self, owner_user_id: str) -> list[DeviceRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM devices WHERE owner_user_id = ? ORDER BY created_at ASC, device_id ASC",
                (owner_user_id,),
            ).fetchall()
        return [_row_to_device(r) for r in rows]

    def set_device_engine_account(
        self,
        device_id: str,
        owner_user_id: str,
        engine_account_key: str,
        owner_email: str,
    ) -> None:
        norm_email = owner_email.strip().lower()
        if not engine_account_key or not norm_email:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE devices SET engine_account_key = ?, owner_email = ? WHERE device_id = ? AND owner_user_id = ?",
                (engine_account_key, norm_email, device_id, owner_user_id),
            )

    def list_devices_by_engine_account(
        self,
        engine_account_key: str,
        owner_email: str,
    ) -> list[DeviceRecord]:
        norm_email = owner_email.strip().lower()
        if not engine_account_key or not norm_email:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM devices WHERE engine_account_key = ? AND owner_email = ? "
                "ORDER BY last_seen_at DESC, device_id ASC",
                (engine_account_key, norm_email),
            ).fetchall()
        return [_row_to_device(r) for r in rows]

    def touch_device_seen(self, device_id: str, *, now: int | None = None) -> None:
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            # 교체 전 소켓의 늦은 쓰기가 새 연결 시각을 되돌리지 않게 한다.
            self._conn.execute(
                "UPDATE devices SET last_seen_at = MAX(last_seen_at, ?) WHERE device_id = ?", (ts, device_id)
            )

    def remove_device(
        self,
        device_id: str,
        owner_user_id: str,
        *,
        stay_away: bool = False,
        now: int | None = None,
    ) -> tuple[bool, int | None]:
        """`stay_away`: that computer does not come back by itself, and other hosts of this owner are told to revoke its approvals (D828, D924)."""
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._conn.execute(
                    "DELETE FROM devices WHERE device_id = ? AND owner_user_id = ?",
                    (device_id, owner_user_id),
                )
                deleted = cursor.rowcount > 0
                notice_at: int | None = None
                if deleted:
                    self._conn.execute(
                        """
                        INSERT INTO audit_events (ts, owner_user_id, device_id, event_type, detail_json)
                        VALUES (?, ?, ?, 'delete', '{}')
                        """,
                        (ts, owner_user_id, device_id),
                    )
                if deleted and stay_away:
                    self._conn.execute("INSERT OR REPLACE INTO removed_devices VALUES (?, ?, ?)", (device_id, owner_user_id, ts))
                    self._conn.execute(
                        """
                        DELETE FROM removed_devices WHERE owner_user_id = ? AND device_id NOT IN (
                            SELECT device_id FROM removed_devices WHERE owner_user_id = ? ORDER BY removed_at DESC, rowid DESC LIMIT ?
                        )
                        """,
                        (owner_user_id, owner_user_id, MAX_REMOVED_PER_OWNER),
                    )
                    # Record a notice for other computers of this owner (D924). It survives rejoin and increases on re-removal.
                    prev = self._conn.execute(
                        "SELECT removed_at FROM removed_device_notices WHERE owner_user_id = ? AND device_id = ?",
                        (owner_user_id, device_id),
                    ).fetchone()
                    notice_at = max(1, ts, int(prev["removed_at"]) + 1) if prev is not None else max(1, ts)
                    self._conn.execute(
                        "INSERT OR REPLACE INTO removed_device_notices (owner_user_id, device_id, removed_at) VALUES (?, ?, ?)",
                        (owner_user_id, device_id, notice_at),
                    )
                    self._conn.execute(
                        """
                        DELETE FROM removed_device_notices WHERE owner_user_id = ? AND device_id NOT IN (
                            SELECT device_id FROM removed_device_notices
                            WHERE owner_user_id = ?
                            ORDER BY removed_at DESC, rowid DESC
                            LIMIT ?
                        )
                        """,
                        (owner_user_id, owner_user_id, MAX_REMOVED_PER_OWNER),
                    )
                self._conn.execute("COMMIT")
                return deleted, notice_at
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def delete_device(self, device_id: str, owner_user_id: str, *, stay_away: bool = False, now: int | None = None) -> bool:
        """`stay_away`: that computer does not come back by itself. Somebody at it has to ask for it (`upsert_device`)."""
        return self.remove_device(device_id, owner_user_id, stay_away=stay_away, now=now)[0]

    def list_removed_device_notices(self, owner_user_id: str) -> list[dict[str, Any]]:
        """Return the owner's removal notices so other hosts revoke those computers' approvals on connect (D924)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT device_id, removed_at
                FROM removed_device_notices
                WHERE owner_user_id = ?
                ORDER BY removed_at DESC, rowid DESC
                LIMIT ?
                """,
                (owner_user_id, MAX_REMOVED_PER_OWNER),
            ).fetchall()
        return [{"device_id": str(r["device_id"]), "removed_at": int(r["removed_at"])} for r in rows]

    def check_and_record_jti(self, jti: str, expires_at: int, *, now: int | None = None) -> bool:
        """Atomically record a JTI if not already active.

        Returns True on first use, False on replay.
        """
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("DELETE FROM seen_jti WHERE jti = ? AND expires_at <= ?", (jti, ts))
                try:
                    self._conn.execute(
                        "INSERT INTO seen_jti (jti, expires_at) VALUES (?, ?)",
                        (jti, int(expires_at)),
                    )
                except sqlite3.IntegrityError:
                    self._conn.execute("ROLLBACK")
                    return False
                self._jti_writes += 1
                if self._jti_writes >= 256:
                    self._jti_writes = 0
                    self._conn.execute("DELETE FROM seen_jti WHERE expires_at <= ?", (ts,))
                self._conn.execute("COMMIT")
                return True
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def prune_expired_jti(self, *, now: int | None = None) -> int:
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            cursor = self._conn.execute("DELETE FROM seen_jti WHERE expires_at <= ?", (ts,))
            return int(cursor.rowcount)

    def record_audit(
        self,
        event_type: str,
        *,
        owner_user_id: str | None = None,
        device_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
        now: int | None = None,
    ) -> None:
        ts = int(time.time()) if now is None else int(now)
        detail_json = json.dumps(dict(detail) if detail else {}, separators=(",", ":"), ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_events (ts, owner_user_id, device_id, event_type, detail_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ts, owner_user_id, device_id, event_type, detail_json),
            )
            self._audit_writes += 1
            if self._audit_writes >= _AUDIT_PRUNE_EVERY:
                self._audit_writes = 0
                self._prune_audit_locked(ts)

    def prune_audit_events(
        self,
        *,
        now: int | None = None,
        retention_s: int = AUDIT_RETENTION_S,
        max_rows: int = AUDIT_MAX_ROWS,
    ) -> int:
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            return self._prune_audit_locked(ts, retention_s=retention_s, max_rows=max_rows)

    def list_audit_events(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, owner_user_id, device_id, event_type, detail_json "
                "FROM audit_events ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                detail = json.loads(row["detail_json"])
            except (ValueError, TypeError):
                detail = {}
            out.append(
                {
                    "id": int(row["id"]),
                    "ts": int(row["ts"]),
                    "owner_user_id": row["owner_user_id"],
                    "device_id": row["device_id"],
                    "event_type": row["event_type"],
                    "detail": detail,
                }
            )
        return out
