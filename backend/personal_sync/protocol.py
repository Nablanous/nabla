"""Versioned protocol models, principal/scope types, canonical hashing, and NPP-8 seams.

Security invariants enforced here:
- `DevicePrincipal` is constructed exclusively by the server's authentication layer;
  request payloads cannot declare or override tenant, device_id, owner_id, or scopes.
- Per-device permissions are strictly separated into four classes:
  `sync:read`, `proposal:submit`, `job:receive`, `result:submit`.
- Cloud-to-PC dispatch jobs are limited to `agent_run` and `team_run` with
  permissions `plan` or `edits` (never `full`, never shell/PTY/file browsing,
  never policy mutation).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Mapping, Optional, Protocol, Sequence, runtime_checkable

from backend import tasks

PROTOCOL_VERSION = 1

DEFAULT_POLL_INTERVAL_SECONDS = 30.0
DEFAULT_STALE_AFTER_SECONDS = 24 * 60 * 60
DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500
MAX_REQUEST_TTL_SECONDS = 24 * 60 * 60
MAX_CLOCK_SKEW_SECONDS = 60

# Explicit API and durable-storage resource bounds.
MAX_REQUEST_BODY_BYTES = 256 * 1024
MAX_RESPONSE_BODY_BYTES = 32 * 1024 * 1024
MAX_RECEIPT_SNAPSHOTS = 32
MAX_RECEIPT_JOB_ACKS = 100
MAX_SNAPSHOT_ITEMS = 10_000
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
MAX_PENDING_JOBS_PER_DEVICE = 100
MAX_IDEMPOTENCY_ROWS_PER_DEVICE = 2_000

# Separate per-device permission classes (no single credential needs all of them).
PERM_SYNC_READ = "sync:read"
PERM_PROPOSAL_SUBMIT = "proposal:submit"
PERM_JOB_RECEIVE = "job:receive"
PERM_RESULT_SUBMIT = "result:submit"
ALL_PERMISSIONS = frozenset({
    PERM_SYNC_READ,
    PERM_PROPOSAL_SUBMIT,
    PERM_JOB_RECEIVE,
    PERM_RESULT_SUBMIT,
})

# Canonical datasets served by V1 personal sync.
DATASET_MEMORY = "memory"
DATASET_AGENTS = "agents"
DATASET_CORE_STATE = "core_state"
DATASET_REPORTS = "reports"
DATASET_TASKS = "tasks"
DATASET_UPDATES = "updates"
DATASET_MESSAGES = "messages"
DATASET_DISPATCH = "dispatch"
ALL_DATASETS = (
    DATASET_MEMORY,
    DATASET_AGENTS,
    DATASET_CORE_STATE,
    DATASET_REPORTS,
    DATASET_TASKS,
    DATASET_UPDATES,
    DATASET_MESSAGES,
    DATASET_DISPATCH,
)
ALL_DATASETS_SET = frozenset(ALL_DATASETS)

# Bounded proposal kinds accepted from PC clients.
PROPOSAL_MEMORY_ADD = "memory.add"
PROPOSAL_MEMORY_REPLACE = "memory.replace"
ALLOWED_PROPOSAL_KINDS = frozenset({
    PROPOSAL_MEMORY_ADD,
    PROPOSAL_MEMORY_REPLACE,
})

# Bounded cloud -> PC dispatch job kinds and permissions.
JOB_KIND_AGENT_RUN = "agent_run"
JOB_KIND_TEAM_RUN = "team_run"
LEGACY_TEAM_RUN = "squad_run"


def canonical_job_kind(kind: str) -> str:
    return JOB_KIND_TEAM_RUN if kind == LEGACY_TEAM_RUN else kind


ALLOWED_JOB_KINDS = frozenset({
    JOB_KIND_AGENT_RUN,
    JOB_KIND_TEAM_RUN,
})
ALLOWED_DISPATCH_PERMISSIONS = ("plan", "edits")
PERMISSION_RANK = {"plan": 0, "edits": 1}

JOB_OUTCOMES = frozenset({"completed", "failed", "rejected", "unknown"})

# Fields that a client request body must NEVER supply (server derives them from auth).
FORBIDDEN_IDENTITY_FIELDS = frozenset({
    "tenant",
    "tenant_id",
    "owner_id",
    "memory_owner",
    "device_id",
    "principal",
    "permissions",
    "credential_generation",
    "allowed_connections",
    "allowed_core_agents",
    "allowed_message_connections",
    "allowed_datasets",
})

_DEVICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{4,96}$")
_EPOCH_RE = re.compile(r"^[A-Za-z0-9._:-]{4,64}$")
_SNAPSHOT_ID_RE = re.compile(r"^snap_[0-9a-f]{32}$")
_TARGET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
_ALIAS_ROOT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_ALIAS_SEG_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


# ── Errors ───────────────────────────────────────────────────────────────

class SyncError(Exception):
    """Base error for personal sync & dispatch (never echoes secrets or host paths)."""

    status: int = 400
    code: str = "sync_error"

    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        code: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code
        self.extra: dict[str, Any] = dict(extra or {})

    def body(self) -> dict[str, Any]:
        return {"detail": str(self), "code": self.code, **self.extra}


class SyncDisabledError(SyncError):
    status = 503
    code = "personal_sync_disabled"


class SyncUnauthorizedError(SyncError):
    status = 401
    code = "unauthorized"


class SyncForbiddenError(SyncError):
    status = 403
    code = "forbidden"


class DeviceRevokedError(SyncForbiddenError):
    status = 403
    code = "device_revoked"


class SyncInvalidError(SyncError):
    status = 400
    code = "invalid"


class SyncNotFoundError(SyncError):
    status = 404
    code = "not_found"


class SyncConflictError(SyncError):
    status = 409
    code = "conflict"

    def __init__(
        self,
        message: str,
        *,
        current_version: Optional[int] = None,
        code: str = "conflict",
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        merged = dict(extra or {})
        if current_version is not None:
            merged["current_version"] = current_version
        super().__init__(message, status=409, code=code, extra=merged)
        self.current_version = current_version


class SyncReplayError(SyncConflictError):
    def __init__(self, message: str, *, code: str = "replay_rejected") -> None:
        super().__init__(message, code=code)


class EpochMismatchError(SyncConflictError):
    def __init__(self, message: str, *, current_epoch: str) -> None:
        super().__init__(message, code="epoch_mismatch", extra={"current_epoch": current_epoch})
        self.current_epoch = current_epoch


class ReplicaIntegrityError(SyncError):
    status = 500
    code = "replica_integrity_error"


class ReplicaAccessChangedError(SyncForbiddenError):
    """권한이 무효화된 동기화 세대는 더 이상 저장하거나 전송할 수 없다."""

    code = "sync_access_changed"


# ── Time & canonical hashing helpers ─────────────────────────────────────

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso(value: Any, *, field_name: str = "timestamp") -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise SyncInvalidError(f"{field_name} must be an ISO-8601 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise SyncInvalidError(f"{field_name} must include a timezone offset or Z")
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise SyncInvalidError(f"{field_name} must be a valid ISO-8601 UTC timestamp") from exc


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def body_fingerprint(obj: Any) -> str:
    return sha256_hex(canonical_json(obj))


# ── Validators ───────────────────────────────────────────────────────────

def validate_device_id(value: Any) -> str:
    if not isinstance(value, str) or not _DEVICE_ID_RE.fullmatch(value):
        raise SyncInvalidError("device_id must be 1-64 lowercase letters, digits, dots, underscores or hyphens")
    return value


def validate_tenant(value: Any) -> str:
    if not tasks.valid_tenant(value):
        raise SyncInvalidError("tenant must be a valid tenant identifier")
    return str(value)


def validate_request_id(value: Any) -> str:
    if not isinstance(value, str) or not _REQUEST_ID_RE.fullmatch(value):
        raise SyncInvalidError("request_id must be 8-128 safe identifier characters")
    return value


def validate_job_id(value: Any, *, field_name: str = "job_id") -> str:
    if not isinstance(value, str) or not _JOB_ID_RE.fullmatch(value):
        raise SyncInvalidError(f"{field_name} must be 4-96 safe identifier characters")
    return value


def validate_epoch(value: Any) -> str:
    if not isinstance(value, str) or not _EPOCH_RE.fullmatch(value):
        raise SyncInvalidError("epoch must be 4-64 safe identifier characters")
    return value


def validate_snapshot_id(value: Any) -> str:
    if not isinstance(value, str) or not _SNAPSHOT_ID_RE.fullmatch(value):
        raise SyncInvalidError("snapshot_id is malformed")
    return value


def validate_target_id(value: Any) -> str:
    if not isinstance(value, str) or not _TARGET_ID_RE.fullmatch(value):
        raise SyncInvalidError("target_id is malformed")
    return value


def validate_workspace_alias(value: Any) -> Optional[str]:
    """Validate a portable workspace alias (`root` or `root/sub/dir`). Never accepts absolute paths."""
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > 512:
        raise SyncInvalidError("workspace_alias must be a short workspace alias")
    if "\\" in value or "\x00" in value:
        raise SyncInvalidError("workspace_alias must use forward slashes and no control characters")
    if PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute():
        raise SyncInvalidError("workspace_alias must be an alias, never an absolute host path")
    parts = value.split("/")
    if not _ALIAS_ROOT_RE.fullmatch(parts[0]):
        raise SyncInvalidError("workspace_alias root is invalid")
    for seg in parts[1:]:
        if seg in ("", ".", "..") or not _ALIAS_SEG_RE.fullmatch(seg):
            raise SyncInvalidError("workspace_alias contains an invalid path segment")
    return value


def reject_forbidden_identity_fields(body: Mapping[str, Any]) -> None:
    forbidden = sorted(FORBIDDEN_IDENTITY_FIELDS & set(body.keys()))
    if forbidden:
        raise SyncInvalidError(
            "Request body must not specify identity or scope fields; the server derives them from device authentication"
        )


def validate_expiry(expires_at: Any, *, now: datetime, max_ttl_seconds: int = MAX_REQUEST_TTL_SECONDS) -> datetime:
    exp = parse_iso(expires_at, field_name="expires_at")
    if exp <= now - timedelta(seconds=MAX_CLOCK_SKEW_SECONDS):
        raise SyncReplayError("Request has expired", code="request_expired")
    if exp > now + timedelta(seconds=max_ttl_seconds + MAX_CLOCK_SKEW_SECONDS):
        raise SyncInvalidError("expires_at exceeds the maximum allowed request lifetime")
    return exp


# ── Principal & ReadScope ────────────────────────────────────────────────

@dataclass(frozen=True)
class ReadScope:
    """Server-derived read scope passed to `SnapshotSource.read(scope)`."""

    tenant: str
    memory_owner: str
    device_id: str
    dataset: str
    allowed_connections: frozenset[str] = field(default_factory=frozenset)
    allowed_core_agents: frozenset[str] = field(default_factory=frozenset)
    allowed_message_connections: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        validate_tenant(self.tenant)
        validate_device_id(self.device_id)
        if self.memory_owner != f"tenant:{self.tenant}":
            raise SyncInvalidError("memory_owner must match tenant:<tenant>")


@dataclass(frozen=True)
class DevicePrincipal:
    """Authenticated PC device principal derived exclusively on the server."""

    device_id: str
    tenant: str
    credential_generation: int = 1
    permissions: frozenset[str] = field(default_factory=frozenset)
    allowed_connections: frozenset[str] = field(default_factory=frozenset)
    allowed_core_agents: frozenset[str] = field(default_factory=frozenset)
    allowed_message_connections: frozenset[str] = field(default_factory=frozenset)
    allowed_datasets: frozenset[str] = field(default_factory=lambda: frozenset({
        DATASET_MEMORY,
        DATASET_AGENTS,
        DATASET_REPORTS,
        DATASET_TASKS,
        DATASET_UPDATES,
    }))
    revoked: bool = False
    authority_revision: str = ""

    def __post_init__(self) -> None:
        validate_device_id(self.device_id)
        validate_tenant(self.tenant)
        if isinstance(self.credential_generation, bool) or self.credential_generation < 1:
            raise SyncInvalidError("credential_generation must be a positive integer")
        bad_perms = set(self.permissions) - ALL_PERMISSIONS
        if bad_perms:
            raise SyncInvalidError("Unknown device permission class")
        bad_datasets = set(self.allowed_datasets) - ALL_DATASETS_SET
        if bad_datasets:
            raise SyncInvalidError("Unknown dataset in allowed_datasets")

    @property
    def memory_owner(self) -> str:
        return f"tenant:{self.tenant}"

    @property
    def replay_scope_key(self) -> str:
        """Bind request IDs and idempotency ledger strictly to tenant + device + credential generation."""
        return f"{self.tenant}|{self.device_id}|g{self.credential_generation}"

    def has_permission(self, permission: str) -> bool:
        return permission in self.permissions

    def require_permission(self, permission: str) -> None:
        if not self.has_permission(permission):
            raise SyncForbiddenError(f"This device credential lacks required permission: {permission}")

    def to_read_scope(self, dataset: str) -> ReadScope:
        return ReadScope(
            tenant=self.tenant,
            memory_owner=self.memory_owner,
            device_id=self.device_id,
            dataset=dataset,
            allowed_connections=self.allowed_connections,
            allowed_core_agents=self.allowed_core_agents,
            allowed_message_connections=self.allowed_message_connections,
        )

    def access_scope_fingerprint(self, dataset: str) -> str:
        """Bind frozen snapshots to the exact effective read scope and credential generation."""
        return body_fingerprint({
            "tenant": self.tenant,
            "device_id": self.device_id,
            "credential_generation": self.credential_generation,
            "dataset": dataset,
            "dataset_allowed": dataset in self.allowed_datasets,
            "has_sync_read": PERM_SYNC_READ in self.permissions,
            "has_job_receive": PERM_JOB_RECEIVE in self.permissions,
            "allowed_connections": sorted(self.allowed_connections),
            "allowed_core_agents": sorted(self.allowed_core_agents),
            "allowed_message_connections": sorted(self.allowed_message_connections),
            "authority_revision": self.authority_revision,
        })


# ── Snapshot models ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class SnapshotItem:
    item_id: str
    revision: str
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "revision": self.revision,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, doc: Mapping[str, Any]) -> SnapshotItem:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Snapshot item must be an object")
        item_id = doc.get("item_id")
        revision = doc.get("revision")
        payload = doc.get("payload")
        if not isinstance(item_id, str) or not item_id:
            raise SyncInvalidError("Snapshot item requires non-empty item_id")
        if not isinstance(revision, str):
            raise SyncInvalidError("Snapshot item requires string revision")
        if not isinstance(payload, dict):
            raise SyncInvalidError("Snapshot item payload must be an object")
        return cls(item_id=item_id, revision=revision, payload=dict(payload))


def compute_snapshot_hash(items: Sequence[SnapshotItem]) -> str:
    ordered = sorted(items, key=lambda it: it.item_id)
    material = [[it.item_id, it.revision, it.payload] for it in ordered]
    return body_fingerprint(material)


def compute_page_hash(items: Sequence[SnapshotItem]) -> str:
    material = [[it.item_id, it.revision, it.payload] for it in items]
    return body_fingerprint(material)


def _require_int(value: Any, *, field_name: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= 2**63 - 1:
        raise SyncInvalidError(f"{field_name} must be an integer >= {minimum}")
    return value


@dataclass(frozen=True)
class SnapshotHeader:
    dataset: str
    epoch: str
    generation: int
    snapshot_id: str
    item_count: int
    page_size: int
    page_count: int
    snapshot_hash: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "epoch": self.epoch,
            "generation": self.generation,
            "snapshot_id": self.snapshot_id,
            "item_count": self.item_count,
            "page_size": self.page_size,
            "page_count": self.page_count,
            "snapshot_hash": self.snapshot_hash,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, doc: Mapping[str, Any]) -> SnapshotHeader:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Snapshot header must be an object")
        dataset = str(doc.get("dataset") or "")
        if dataset not in ALL_DATASETS_SET:
            raise SyncInvalidError("Unknown snapshot dataset")
        snapshot_hash = doc.get("snapshot_hash")
        created_at = doc.get("created_at")
        if not isinstance(snapshot_hash, str) or not snapshot_hash:
            raise SyncInvalidError("Snapshot header requires snapshot_hash")
        if not isinstance(created_at, str) or not created_at:
            raise SyncInvalidError("Snapshot header requires created_at")
        return cls(
            dataset=dataset,
            epoch=validate_epoch(doc.get("epoch")),
            generation=_require_int(doc.get("generation"), field_name="generation", minimum=1),
            snapshot_id=validate_snapshot_id(doc.get("snapshot_id")),
            item_count=_require_int(doc.get("item_count"), field_name="item_count", minimum=0),
            page_size=_require_int(doc.get("page_size"), field_name="page_size", minimum=1),
            page_count=_require_int(doc.get("page_count"), field_name="page_count", minimum=1),
            snapshot_hash=snapshot_hash,
            created_at=created_at,
        )


@dataclass(frozen=True)
class SnapshotPage:
    snapshot_id: str
    dataset: str
    epoch: str
    generation: int
    page_index: int
    page_count: int
    snapshot_hash: str
    items: tuple[SnapshotItem, ...]
    page_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "dataset": self.dataset,
            "epoch": self.epoch,
            "generation": self.generation,
            "page_index": self.page_index,
            "page_count": self.page_count,
            "snapshot_hash": self.snapshot_hash,
            "items": [it.to_dict() for it in self.items],
            "page_hash": self.page_hash,
        }

    @classmethod
    def from_dict(cls, doc: Mapping[str, Any]) -> SnapshotPage:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Snapshot page must be an object")
        raw_items = doc.get("items")
        if not isinstance(raw_items, list):
            raise SyncInvalidError("Snapshot page items must be a list")
        items = tuple(SnapshotItem.from_dict(it) for it in raw_items)
        snapshot_hash = doc.get("snapshot_hash")
        page_hash = doc.get("page_hash")
        if not isinstance(snapshot_hash, str) or not snapshot_hash:
            raise SyncInvalidError("Snapshot page requires snapshot_hash")
        if not isinstance(page_hash, str) or not page_hash:
            raise SyncInvalidError("Snapshot page requires page_hash")
        return cls(
            snapshot_id=validate_snapshot_id(doc.get("snapshot_id")),
            dataset=str(doc.get("dataset") or ""),
            epoch=validate_epoch(doc.get("epoch")),
            generation=_require_int(doc.get("generation"), field_name="generation", minimum=1),
            page_index=_require_int(doc.get("page_index"), field_name="page_index", minimum=0),
            page_count=_require_int(doc.get("page_count"), field_name="page_count", minimum=1),
            snapshot_hash=snapshot_hash,
            items=items,
            page_hash=page_hash,
        )


# ── Request & Dispatch models ────────────────────────────────────────────

@dataclass(frozen=True)
class PullRequest:
    known_epoch: Optional[str] = None
    known_generations: dict[str, int] = field(default_factory=dict)
    datasets: Optional[tuple[str, ...]] = None
    page_size: int = DEFAULT_PAGE_SIZE
    include_jobs: bool = True
    include_first_pages: bool = True
    response_byte_limit: int = MAX_RESPONSE_BODY_BYTES

    @classmethod
    def from_dict(cls, doc: Any) -> PullRequest:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Pull request body must be a JSON object")
        reject_forbidden_identity_fields(doc)
        allowed_keys = {"protocol_version", "known_epoch", "known_generations", "datasets", "page_size", "include_jobs",
                        "include_first_pages", "response_byte_limit"}
        if set(doc) - allowed_keys:
            raise SyncInvalidError("Pull request contains unsupported fields")
        if "protocol_version" in doc and doc["protocol_version"] != PROTOCOL_VERSION:
            raise SyncInvalidError("Unsupported protocol_version")
        known_epoch = validate_epoch(doc["known_epoch"]) if doc.get("known_epoch") is not None else None
        raw_gens = doc.get("known_generations") or {}
        if not isinstance(raw_gens, Mapping):
            raise SyncInvalidError("known_generations must be a mapping")
        known_gens: dict[str, int] = {}
        for k, v in raw_gens.items():
            if not isinstance(k, str) or k not in ALL_DATASETS_SET:
                raise SyncInvalidError("known_generations contains an unknown dataset")
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise SyncInvalidError("known_generations values must be non-negative integers")
            known_gens[k] = v
        raw_ds = doc.get("datasets")
        datasets: Optional[tuple[str, ...]] = None
        if raw_ds is not None:
            if not isinstance(raw_ds, list) or not all(isinstance(x, str) for x in raw_ds):
                raise SyncInvalidError("datasets must be a list of dataset names")
            for ds in raw_ds:
                if ds not in ALL_DATASETS_SET:
                    raise SyncInvalidError("Unknown dataset requested")
            datasets = tuple(dict.fromkeys(raw_ds))
        page_size = doc.get("page_size", DEFAULT_PAGE_SIZE)
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise SyncInvalidError(f"page_size must be an integer between 1 and {MAX_PAGE_SIZE}")
        include_jobs = doc.get("include_jobs", True)
        if not isinstance(include_jobs, bool):
            raise SyncInvalidError("include_jobs must be a boolean")
        include_first_pages = doc.get("include_first_pages", True)
        if not isinstance(include_first_pages, bool):
            raise SyncInvalidError("include_first_pages must be a boolean")
        response_byte_limit = doc.get("response_byte_limit", MAX_RESPONSE_BODY_BYTES)
        if type(response_byte_limit) is not int or not 1 <= response_byte_limit <= MAX_RESPONSE_BODY_BYTES:
            raise SyncInvalidError("response_byte_limit is outside the supported range")
        return cls(
            known_epoch=known_epoch,
            known_generations=known_gens,
            datasets=datasets,
            page_size=page_size,
            include_jobs=include_jobs,
            include_first_pages=include_first_pages,
            response_byte_limit=response_byte_limit,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "protocol_version": PROTOCOL_VERSION,
            "known_generations": dict(self.known_generations),
            "page_size": self.page_size,
            "include_jobs": self.include_jobs,
            "include_first_pages": self.include_first_pages,
            "response_byte_limit": self.response_byte_limit,
        }
        if self.known_epoch is not None:
            out["known_epoch"] = self.known_epoch
        if self.datasets is not None:
            out["datasets"] = list(self.datasets)
        return out


@dataclass(frozen=True)
class ProposalRequest:
    request_id: str
    expires_at: str
    kind: str
    payload: dict[str, Any]

    def fingerprint(self) -> str:
        # Request ID is the lookup key; fingerprint covers semantic payload so reusing an ID
        # with a different kind or payload is rejected even if expires_at changes on retry.
        return body_fingerprint({"kind": self.kind, "payload": self.payload})

    @classmethod
    def from_dict(cls, doc: Any) -> ProposalRequest:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Proposal body must be a JSON object")
        reject_forbidden_identity_fields(doc)
        allowed_keys = {"protocol_version", "request_id", "expires_at", "kind", "payload"}
        if set(doc) - allowed_keys:
            raise SyncInvalidError("Proposal contains unsupported fields")
        if "protocol_version" in doc and doc["protocol_version"] != PROTOCOL_VERSION:
            raise SyncInvalidError("Unsupported protocol_version")
        request_id = validate_request_id(doc.get("request_id"))
        expires_at = doc.get("expires_at")
        parse_iso(expires_at, field_name="expires_at")
        kind = doc.get("kind")
        if not isinstance(kind, str) or kind not in ALLOWED_PROPOSAL_KINDS:
            raise SyncInvalidError("Unsupported proposal kind")
        payload = doc.get("payload")
        if not isinstance(payload, dict):
            raise SyncInvalidError("Proposal payload must be a JSON object")
        reject_forbidden_identity_fields(payload)
        return cls(request_id=request_id, expires_at=str(expires_at), kind=kind, payload=dict(payload))

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": self.request_id,
            "expires_at": self.expires_at,
            "kind": self.kind,
            "payload": dict(self.payload),
        }


@dataclass(frozen=True)
class DispatchJob:
    job_id: str
    attempt_id: str
    epoch: str
    tenant: str
    device_id: str
    source_ref: dict[str, Any]
    job_kind: str
    target_id: str
    workspace_alias: Optional[str]
    permission: str
    query: str
    payload_hash: str
    created_at: str
    expires_at: str
    status: str = "queued"

    @staticmethod
    def compute_payload_hash(
        *,
        job_kind: str,
        target_id: str,
        workspace_alias: Optional[str],
        permission: str,
        query: str,
        source_ref: Mapping[str, Any],
    ) -> str:
        return body_fingerprint({
            # 저장된 요청과의 멱등 비교에는 원래의 철자를 유지한다.
            "job_kind": LEGACY_TEAM_RUN if job_kind == JOB_KIND_TEAM_RUN else job_kind,
            "target_id": target_id,
            "workspace_alias": workspace_alias,
            "permission": permission,
            "query": query,
            "source_ref": dict(source_ref),
        })

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "epoch": self.epoch,
            "tenant": self.tenant,
            "device_id": self.device_id,
            "source_ref": dict(self.source_ref),
            "job_kind": self.job_kind,
            "target_id": self.target_id,
            "workspace_alias": self.workspace_alias,
            "permission": self.permission,
            "query": self.query,
            "payload_hash": self.payload_hash,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, doc: Mapping[str, Any]) -> DispatchJob:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Dispatch job must be an object")
        job_kind = canonical_job_kind(str(doc.get("job_kind") or ""))
        target_id = validate_target_id(doc.get("target_id"))
        workspace_alias = validate_workspace_alias(doc.get("workspace_alias"))
        permission = str(doc.get("permission") or "")
        query = doc.get("query")
        if not isinstance(query, str) or not query.strip():
            raise SyncInvalidError("Dispatch job query must be non-empty text")
        source_ref = doc.get("source_ref")
        if not isinstance(source_ref, Mapping):
            raise SyncInvalidError("Dispatch job source_ref must be an object")
        expected_hash = cls.compute_payload_hash(
            job_kind=job_kind,
            target_id=target_id,
            workspace_alias=workspace_alias,
            permission=permission,
            query=query,
            source_ref=source_ref,
        )
        given_hash = str(doc.get("payload_hash") or "")
        if given_hash != expected_hash:
            raise SyncInvalidError("Dispatch job payload_hash does not match job body")
        return cls(
            job_id=validate_job_id(doc.get("job_id"), field_name="job_id"),
            attempt_id=validate_job_id(doc.get("attempt_id"), field_name="attempt_id"),
            epoch=validate_epoch(doc.get("epoch")),
            tenant=validate_tenant(doc.get("tenant")),
            device_id=validate_device_id(doc.get("device_id")),
            source_ref=dict(source_ref),
            job_kind=job_kind,
            target_id=target_id,
            workspace_alias=workspace_alias,
            permission=permission,
            query=query,
            payload_hash=given_hash,
            created_at=str(doc.get("created_at") or ""),
            expires_at=str(doc.get("expires_at") or ""),
            status=str(doc.get("status") or "queued"),
        )


@dataclass(frozen=True)
class DispatchResultSubmission:
    request_id: str
    expires_at: str
    job_id: str
    attempt_id: str
    epoch: str
    outcome: str
    summary: str = ""
    local_run_id: Optional[str] = None
    error_code: Optional[str] = None

    def fingerprint(self) -> str:
        return body_fingerprint({
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "epoch": self.epoch,
            "outcome": self.outcome,
            "summary": self.summary,
            "local_run_id": self.local_run_id,
            "error_code": self.error_code,
        })

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": self.request_id,
            "expires_at": self.expires_at,
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "epoch": self.epoch,
            "outcome": self.outcome,
            "summary": self.summary,
            "local_run_id": self.local_run_id,
            "error_code": self.error_code,
        }

    @classmethod
    def from_dict(cls, doc: Any) -> DispatchResultSubmission:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Result submission must be a JSON object")
        reject_forbidden_identity_fields(doc)
        allowed_keys = {
            "protocol_version", "request_id", "expires_at",
            "job_id", "attempt_id", "epoch", "outcome",
            "summary", "local_run_id", "error_code",
        }
        if set(doc) - allowed_keys:
            raise SyncInvalidError("Result submission contains unsupported fields")
        if "protocol_version" in doc and doc["protocol_version"] != PROTOCOL_VERSION:
            raise SyncInvalidError("Unsupported protocol_version")
        request_id = validate_request_id(doc.get("request_id"))
        expires_at = doc.get("expires_at")
        parse_iso(expires_at, field_name="expires_at")
        outcome = doc.get("outcome")
        if not isinstance(outcome, str) or outcome not in JOB_OUTCOMES:
            raise SyncInvalidError("outcome must be completed, failed, rejected or unknown")
        summary = doc.get("summary", "")
        if not isinstance(summary, str) or len(summary) > 16_000:
            raise SyncInvalidError("summary must be a string up to 16000 characters")
        local_run_id = doc.get("local_run_id")
        if local_run_id is not None and (not isinstance(local_run_id, str) or len(local_run_id) > 128):
            raise SyncInvalidError("local_run_id must be a short string")
        error_code = doc.get("error_code")
        if error_code is not None and (not isinstance(error_code, str) or len(error_code) > 96):
            raise SyncInvalidError("error_code must be a short string")
        return cls(
            request_id=request_id,
            expires_at=str(expires_at),
            job_id=validate_job_id(doc.get("job_id"), field_name="job_id"),
            attempt_id=validate_job_id(doc.get("attempt_id"), field_name="attempt_id"),
            epoch=validate_epoch(doc.get("epoch")),
            outcome=outcome,
            summary=summary,
            local_run_id=local_run_id,
            error_code=error_code,
        )


@dataclass(frozen=True)
class ReceiptSubmission:
    request_id: str
    expires_at: str
    snapshot_receipts: tuple[dict[str, Any], ...] = ()
    job_acks: tuple[dict[str, Any], ...] = ()

    def fingerprint(self) -> str:
        return body_fingerprint({
            "snapshot_receipts": list(self.snapshot_receipts),
            "job_acks": list(self.job_acks),
        })

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": self.request_id,
            "expires_at": self.expires_at,
            "snapshot_receipts": [dict(r) for r in self.snapshot_receipts],
            "job_acks": [dict(a) for a in self.job_acks],
        }

    @classmethod
    def from_dict(cls, doc: Any) -> ReceiptSubmission:
        if not isinstance(doc, Mapping):
            raise SyncInvalidError("Receipt body must be a JSON object")
        reject_forbidden_identity_fields(doc)
        allowed_keys = {"protocol_version", "request_id", "expires_at", "snapshot_receipts", "job_acks"}
        if set(doc) - allowed_keys:
            raise SyncInvalidError("Receipt contains unsupported fields")
        if "protocol_version" in doc and doc["protocol_version"] != PROTOCOL_VERSION:
            raise SyncInvalidError("Unsupported protocol_version")
        request_id = validate_request_id(doc.get("request_id"))
        expires_at = doc.get("expires_at")
        parse_iso(expires_at, field_name="expires_at")
        raw_snaps = doc.get("snapshot_receipts") or []
        raw_acks = doc.get("job_acks") or []
        if not isinstance(raw_snaps, list) or not isinstance(raw_acks, list):
            raise SyncInvalidError("snapshot_receipts and job_acks must be lists")
        if not raw_snaps and not raw_acks:
            raise SyncInvalidError("Receipt must contain at least one snapshot_receipt or job_ack")
        if len(raw_snaps) > MAX_RECEIPT_SNAPSHOTS:
            raise SyncInvalidError(f"snapshot_receipts exceeds maximum of {MAX_RECEIPT_SNAPSHOTS} entries")
        if len(raw_acks) > MAX_RECEIPT_JOB_ACKS:
            raise SyncInvalidError(f"job_acks exceeds maximum of {MAX_RECEIPT_JOB_ACKS} entries")
        snaps: list[dict[str, Any]] = []
        for entry in raw_snaps:
            if not isinstance(entry, Mapping):
                raise SyncInvalidError("Each snapshot_receipt must be an object")
            dataset = str(entry.get("dataset") or "")
            if dataset not in ALL_DATASETS_SET:
                raise SyncInvalidError("Unknown dataset in snapshot_receipt")
            snap_hash = entry.get("snapshot_hash")
            if not isinstance(snap_hash, str) or not snap_hash:
                raise SyncInvalidError("snapshot_receipt requires snapshot_hash")
            snaps.append({
                "dataset": dataset,
                "epoch": validate_epoch(entry.get("epoch")),
                "generation": _require_int(entry.get("generation"), field_name="generation", minimum=1),
                "snapshot_id": validate_snapshot_id(entry.get("snapshot_id")),
                "snapshot_hash": snap_hash,
            })
        acks: list[dict[str, Any]] = []
        for entry in raw_acks:
            if not isinstance(entry, Mapping):
                raise SyncInvalidError("Each job_ack must be an object")
            acks.append({
                "job_id": validate_job_id(entry.get("job_id"), field_name="job_id"),
                "attempt_id": validate_job_id(entry.get("attempt_id"), field_name="attempt_id"),
                "epoch": validate_epoch(entry.get("epoch")),
            })
        return cls(
            request_id=request_id,
            expires_at=str(expires_at),
            snapshot_receipts=tuple(snaps),
            job_acks=tuple(acks),
        )


# ── NPP-8 integration seam protocols ─────────────────────────────────────

@runtime_checkable
class SnapshotSource(Protocol):
    """Read-only adapter returning the complete authorized dataset for a `ReadScope`."""

    dataset: str

    def read(self, scope: ReadScope) -> list[SnapshotItem]: ...


@runtime_checkable
class MutationSink(Protocol):
    """Applies a bounded PC-originated change proposal to the AWS canonical store."""

    def apply(self, principal: DevicePrincipal, request_id: str, proposal: ProposalRequest) -> dict[str, Any]: ...


@runtime_checkable
class DispatchPort(Protocol):
    """Registers an authorized cloud -> PC execution request in the dispatch ledger."""

    def enqueue(
        self,
        principal: DevicePrincipal,
        source_ref: Mapping[str, Any],
        intent: Mapping[str, Any],
        *,
        expires_at: str,
        job_id: Optional[str] = None,
        attempt_id: Optional[str] = None,
    ) -> DispatchJob: ...
