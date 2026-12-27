"""PC-side cloud-to-PC execution dispatch state machine, policy gate, and ExecutionPort (NPP-9).

Security & safety guarantees:
- Disabled by default (`NABLA_PC_DISPATCH=0`); when disabled, creates zero local
  state files and refuses all execution and finalization operations.
- Local-only `DispatchPolicy`: default deny (`opt_in=False`), immutable from the
  cloud, and enforces `safepath.inside` containment against PC-owned
  `workspace_roots` so aliases always resolve inside approved directories.
- Bounded job kinds only (`agent_run`, `team_run`), bounded permissions only
  (`plan`, `edits` — never `full`), no arbitrary shell/PTY/file browsing.
- Phase A never forwards a job to a real execution port. Policy-approved jobs
  enter `awaiting_confirmation`. Only the exact, callback-free built-in
  simulation port can exercise the rest of the state machine in isolated tests.
  The real-port adapter and the production session verifier both deny execution.
- Persistent revocation and active-epoch enforcement in `pc_dispatch_meta` survive
  process restarts; unverified or mismatched epochs block execution.
- Crash-safe write-ahead ledger (`starting` -> `unknown` on crash, never auto-retried)
  plus `result_enqueued` tracking so terminal results interrupted before outbox
  enqueue are durably recovered on startup without double-execution.
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Protocol, runtime_checkable

from backend import api_auth, safepath, spend_gate, tasks
from backend.personal_sync import dispatch_enabled
from backend.personal_sync.protocol import (
    ALLOWED_DISPATCH_PERMISSIONS,
    ALLOWED_JOB_KINDS,
    JOB_KIND_AGENT_RUN,
    JOB_KIND_TEAM_RUN,
    PERMISSION_RANK,
    DeviceRevokedError,
    DispatchJob,
    EpochMismatchError,
    SyncConflictError,
    SyncDisabledError,
    SyncForbiddenError,
    SyncInvalidError,
    SyncNotFoundError,
    format_iso,
    parse_iso,
    utc_now,
    validate_workspace_alias,
    body_fingerprint,
)
from backend.personal_sync.replica import ReplicaStore

_DISPATCH_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pc_dispatch_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pc_dispatch_jobs (
    job_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    epoch TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    credential_generation INTEGER NOT NULL DEFAULT 1,
    job_json TEXT NOT NULL,
    state TEXT NOT NULL,
    local_run_id TEXT,
    outcome TEXT,
    summary TEXT,
    error_code TEXT,
    confirmed_by TEXT,
    confirmed_at TEXT,
    result_enqueued INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (job_id, attempt_id)
);
"""

_TERMINAL_LOCAL_STATES = frozenset({
    "policy_rejected",
    "human_rejected",
    "expired",
    "expired_epoch",
    "revoked",
    "completed",
    "failed",
    "unknown",
})


# ── PC-only local policy (immutable from cloud) ──────────────────────────

@dataclass(frozen=True)
class DispatchPolicy:
    """PC-owned execution allowlist, workspace root bindings, and approval policy.

    Default is strictly deny-all (`opt_in=False`, empty allowlists, max_permission='plan').
    Only the PC owner can construct or change this object locally; cloud messages can
    never modify it.
    """

    opt_in: bool = False
    allowed_job_kinds: frozenset[str] = field(default_factory=frozenset)
    allowed_agents: frozenset[str] = field(default_factory=frozenset)
    allowed_teams: frozenset[str] = field(default_factory=frozenset)
    allowed_workspaces: frozenset[str] = field(default_factory=frozenset)
    workspace_roots: tuple[tuple[str, str], ...] = ()
    max_permission: str = "plan"
    require_workspace: bool = False

    def __post_init__(self) -> None:
        if self.max_permission not in ALLOWED_DISPATCH_PERMISSIONS:
            raise SyncInvalidError("DispatchPolicy max_permission must be plan or edits (never full)")
        bad_kinds = set(self.allowed_job_kinds) - ALLOWED_JOB_KINDS
        if bad_kinds:
            raise SyncInvalidError("DispatchPolicy allowed_job_kinds may contain only agent_run and team_run")
        seen: set[str] = set()
        for alias, root_dir in self.workspace_roots:
            validate_workspace_alias(alias)
            if "/" in alias:
                raise SyncInvalidError("workspace_roots keys must be top-level alias names")
            if alias in seen:
                raise SyncInvalidError("Duplicate workspace root alias")
            seen.add(alias)
            if not isinstance(root_dir, str) or not root_dir.strip():
                raise SyncInvalidError("workspace_roots values must be non-empty local paths")

    @classmethod
    def with_workspace_roots(
        cls,
        roots: Mapping[str, Path | str],
        *,
        opt_in: bool = False,
        allowed_job_kinds: frozenset[str] = frozenset(),
        allowed_agents: frozenset[str] = frozenset(),
        allowed_teams: frozenset[str] = frozenset(),
        allowed_workspaces: Optional[frozenset[str]] = None,
        max_permission: str = "plan",
        require_workspace: bool = False,
    ) -> DispatchPolicy:
        pairs = tuple((k, str(Path(v))) for k, v in sorted(roots.items()))
        ws_allow = frozenset(roots.keys()) if allowed_workspaces is None else allowed_workspaces
        return cls(
            opt_in=opt_in,
            allowed_job_kinds=allowed_job_kinds,
            allowed_agents=allowed_agents,
            allowed_teams=allowed_teams,
            allowed_workspaces=ws_allow,
            workspace_roots=pairs,
            max_permission=max_permission,
            require_workspace=require_workspace,
        )

    def _root_map(self) -> dict[str, Path]:
        return {alias: Path(path_str) for alias, path_str in self.workspace_roots}

    def resolve_approved_workspace(self, workspace_alias: Optional[str]) -> Optional[Path]:
        """Resolve a portable workspace alias strictly within the PC owner's approved root."""
        if workspace_alias is None:
            if self.require_workspace:
                raise SyncForbiddenError("Workspace is required by PC dispatch policy", code="workspace_required")
            return None
        validate_workspace_alias(workspace_alias)
        parts = workspace_alias.split("/")
        root_alias = parts[0]
        if root_alias not in self.allowed_workspaces:
            raise SyncForbiddenError("Workspace alias is not allowed by PC policy", code="workspace_not_allowed")
        roots = self._root_map()
        root_dir = roots.get(root_alias)
        if root_dir is None:
            raise SyncForbiddenError("Workspace root is not mapped in PC policy", code="workspace_root_unmapped")
        try:
            resolved_root = root_dir.resolve(strict=True)
        except OSError:
            raise SyncForbiddenError("Approved workspace root does not exist", code="workspace_root_missing") from None
        if not resolved_root.is_dir():
            raise SyncForbiddenError("Approved workspace root is not a directory", code="workspace_root_missing")
        candidate = resolved_root.joinpath(*parts[1:]) if len(parts) > 1 else resolved_root
        if not safepath.inside(resolved_root, candidate):
            raise SyncForbiddenError(
                "Resolved workspace path escapes the PC owner's approved root",
                code="workspace_path_outside_allowlist",
            )
        resolved = candidate.resolve()
        if not safepath.inside(resolved_root, resolved):
            raise SyncForbiddenError(
                "Resolved workspace path escapes the PC owner's approved root",
                code="workspace_path_outside_allowlist",
            )
        return resolved

    def evaluate(self, job: DispatchJob) -> tuple[bool, str]:
        """Return `(allowed, reason_code)` for a cloud dispatch job."""
        if not self.opt_in:
            return False, "pc_dispatch_not_opted_in"
        if job.job_kind not in ALLOWED_JOB_KINDS or job.job_kind not in self.allowed_job_kinds:
            return False, "job_kind_not_allowed"
        if job.permission not in ALLOWED_DISPATCH_PERMISSIONS:
            return False, "permission_not_allowed"
        if PERMISSION_RANK[job.permission] > PERMISSION_RANK[self.max_permission]:
            return False, "permission_exceeds_policy"
        if job.job_kind == JOB_KIND_AGENT_RUN:
            try:
                tasks._check_agent_id(job.target_id)
            except tasks.TaskError:
                return False, "agent_id_forbidden"
            if job.target_id not in self.allowed_agents:
                return False, "agent_not_allowed"
        elif job.job_kind == JOB_KIND_TEAM_RUN:
            if job.target_id not in self.allowed_teams:
                return False, "team_not_allowed"
        if job.workspace_alias is None:
            if self.require_workspace:
                return False, "workspace_required"
        else:
            try:
                self.resolve_approved_workspace(job.workspace_alias)
            except SyncInvalidError:
                return False, "workspace_invalid"
            except SyncForbiddenError as exc:
                return False, exc.code
        return True, "ok"


@dataclass(frozen=True)
class HumanConfirmation:
    """Explicit human confirmation captured from a local browser session.

    All approval flags default to `False` (fail-closed) and `session_token` is
    redacted from `repr` to prevent credential leaks in diagnostics.
    """

    job_id: str
    attempt_id: str
    payload_hash: str
    confirmed_by: str
    confirmed_at: str
    via_browser_session: bool = False
    approved: bool = False
    cost_approved: bool = False
    session_token: Optional[str] = field(default=None, repr=False)
    cost_approval_id: Optional[str] = None


# ── Browser session & spend-gate verifiers (fail-closed) ─────────────────

@runtime_checkable
class SessionVerifier(Protocol):
    """Verifies that a `HumanConfirmation` originates from an authenticated local browser session."""

    def verify_browser_session(self, confirmation: HumanConfirmation) -> bool: ...


class AuthStoreSessionVerifier:
    """Phase B 전까지 인증된 HTTP 요청을 증명할 수 없는 세션 검증기는 닫혀 있다."""

    def __init__(self, auth_store: api_auth.AuthStore) -> None:
        self._auth_store = auth_store

    def verify_browser_session(self, confirmation: HumanConfirmation) -> bool:
        # 이 foundation에는 인증된 HTTP 요청과 로컬 owner binding 표면이 없다.
        # 세션 문자열만으로는 요청의 전송 경계나 승인 주체를 증명할 수 없다.
        # Phase B에서 실제 요청의 owner authorization을 검증하기 전까지 거절한다.
        return False


SpendGateCheck = Callable[[DispatchJob, HumanConfirmation], None]


class PlatformSpendGateVerifier:
    """Verifies platform cost-door & run-admission readiness via `spend_gate.readiness(app)`.

    Fails closed when `tasks.COST_DOOR` is missing or `spend_gate.readiness(app)`
    reports either `tasks` or `runs` as not installed.
    """

    def __init__(self, app: Any = None) -> None:
        self._app = app

    def __call__(self, job: DispatchJob, confirmation: HumanConfirmation) -> None:
        if not confirmation.via_browser_session:
            raise SyncForbiddenError("Cloud dispatch execution requires browser-session human confirmation")
        if not confirmation.cost_approved:
            raise SyncForbiddenError("Cloud dispatch execution requires explicit cost gate approval")
        if tasks.COST_DOOR is None:
            raise SyncForbiddenError("Cost gate is not installed; refusing execution")
        ready = spend_gate.readiness(self._app)
        if not (ready.get("tasks") and ready.get("runs")):
            raise SyncForbiddenError(
                "Platform spend gate and run admission are not ready; refusing execution",
                code="spend_gate_not_ready",
            )


def default_spend_gate_check(job: DispatchJob, confirmation: HumanConfirmation) -> None:
    """Fail-closed default spend-gate check calling `spend_gate.readiness()`."""
    PlatformSpendGateVerifier(app=None)(job, confirmation)


# ── Abstract ExecutionPort + existing RunPort adapter ────────────────────

@runtime_checkable
class ExecutionPort(Protocol):
    """Phase B용 실행 경계의 형식. Phase A runner는 실 구현을 사용하지 않는다."""

    async def start_agent(
        self,
        *,
        agent_id: str,
        query: str,
        workspace: Optional[str],
        permission: str,
        origin: dict[str, Any],
    ) -> str: ...

    async def start_team(
        self,
        *,
        team_id: str,
        query: str,
        workspace: Optional[str],
        permission: str,
        max_permission: str,
        origin: dict[str, Any],
    ) -> str: ...

    def view(self, run_id: str) -> Optional[dict[str, Any]]: ...


class TaskRunPortExecutionAdapter:
    """Phase A의 실 RunPort 어댑터는 비활성 껍데기다. Phase B 승인 후에만 구현한다."""

    def __init__(
        self,
        run_port: tasks.RunPort,
        *,
        policy: Optional[DispatchPolicy] = None,
    ) -> None:
        # 실제 포트에 대한 참조조차 보존하지 않는다.
        self._policy = policy

    def _validate_ws(self, workspace: Optional[str]) -> Optional[str]:
        if workspace is None:
            return None
        if self._policy is not None:
            cand = Path(workspace)
            allowed_roots = [Path(p).resolve() for _, p in self._policy.workspace_roots]
            if not allowed_roots or not any(safepath.inside(root, cand) for root in allowed_roots):
                raise SyncForbiddenError(
                    "Resolved workspace path is outside PC owner's approved roots",
                    code="workspace_path_outside_allowlist",
                )
        return workspace

    async def start_agent(
        self,
        *,
        agent_id: str,
        query: str,
        workspace: Optional[str],
        permission: str,
        origin: dict[str, Any],
    ) -> str:
        self._validate_ws(workspace)
        raise SyncForbiddenError("Real execution is disabled in Phase A", code="phase_a_execution_disabled")

    async def start_team(
        self,
        *,
        team_id: str,
        query: str,
        workspace: Optional[str],
        permission: str,
        max_permission: str,
        origin: dict[str, Any],
    ) -> str:
        self._validate_ws(workspace)
        raise SyncForbiddenError("Real execution is disabled in Phase A", code="phase_a_execution_disabled")

    def view(self, run_id: str) -> Optional[dict[str, Any]]:
        return None


class SimulationExecutionPort:
    """격리 상태기 시험 전용. 외부 포트, 콜백, 네트워크 또는 프로세스 실행이 없다."""

    __slots__ = ("_calls", "_views", "_fail_start")

    def __init__(self, *, fail_start: bool = False) -> None:
        if type(fail_start) is not bool:
            raise SyncInvalidError("Simulation failure setting must be a boolean")
        self._calls: list[dict[str, Any]] = []
        self._views: dict[str, dict[str, Any]] = {}
        self._fail_start = fail_start

    @property
    def calls(self) -> list[dict[str, Any]]:
        return list(self._calls)

    def _record(self, kind: str, fields: dict[str, Any]) -> str:
        self._calls.append({"kind": kind, **fields})
        if self._fail_start:
            raise RuntimeError("Simulated interruption during start")
        run_id = f"sim_run_{kind}_{len(self._calls)}"
        self._views[run_id] = {"live": False, "status": "completed", "summary": "Simulated completion"}
        return run_id

    async def start_agent(self, *, agent_id: str, query: str, workspace: Optional[str],
                          permission: str, origin: dict[str, Any]) -> str:
        return self._record("agent", {"agent_id": agent_id, "query": query, "workspace": workspace,
                                     "permission": permission, "origin": origin})

    async def start_team(self, *, team_id: str, query: str, workspace: Optional[str],
                          permission: str, max_permission: str, origin: dict[str, Any]) -> str:
        return self._record("team", {"team_id": team_id, "query": query, "workspace": workspace,
                                     "permission": permission, "max_permission": max_permission, "origin": origin})

    def view(self, run_id: str) -> Optional[dict[str, Any]]:
        return self._views.get(run_id)


class SimulationSessionVerifier:
    """실제 인증이 아닌 상태기 시험용 승인 값 비교."""

    __slots__ = ("_expected",)

    def __init__(self, expected: str) -> None:
        if type(expected) is not str or not expected:
            raise SyncInvalidError("Simulation approval must be non-empty text")
        self._expected = expected

    def verify_browser_session(self, confirmation: HumanConfirmation) -> bool:
        return confirmation.via_browser_session and confirmation.session_token == self._expected


# ── Crash-safe PC dispatch ledger & runner ───────────────────────────────

class DispatchLedger:
    """Persistent PC-side ledger for received cloud dispatch jobs, revocation, and active epoch."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.executescript(_DISPATCH_SCHEMA_SQL)
            if "credential_generation" not in {row[1] for row in conn.execute("PRAGMA table_info(pc_dispatch_jobs)")}:
                raise SyncInvalidError("Incompatible draft dispatch schema; explicit migration is required")
        finally:
            conn.close()

    @contextlib.contextmanager
    def _conn(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def get_meta(self, key: str) -> Optional[str]:
        with self._conn(write=False) as conn:
            row = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row is not None else None

    def set_meta(self, key: str, value: str) -> None:
        with self._conn(write=True) as conn:
            conn.execute(
                "INSERT INTO pc_dispatch_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get(self, job_id: str, attempt_id: str) -> Optional[dict[str, Any]]:
        with self._conn(write=False) as conn:
            row = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (job_id, attempt_id),
            ).fetchone()
            return self._to_dict(row) if row is not None else None

    def list_all(self) -> list[dict[str, Any]]:
        with self._conn(write=False) as conn:
            rows = conn.execute("SELECT * FROM pc_dispatch_jobs ORDER BY created_at ASC, rowid ASC").fetchall()
            return [self._to_dict(r) for r in rows]

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": str(row["job_id"]),
            "attempt_id": str(row["attempt_id"]),
            "epoch": str(row["epoch"]),
            "payload_hash": str(row["payload_hash"]),
            "credential_generation": int(row["credential_generation"]),
            "job": json.loads(str(row["job_json"])),
            "state": str(row["state"]),
            "local_run_id": row["local_run_id"],
            "outcome": row["outcome"],
            "summary": row["summary"],
            "error_code": row["error_code"],
            "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"],
            "result_enqueued": bool(row["result_enqueued"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }


class DispatchRunner:
    """PC-side dispatch state machine: policy gate, browser session + spend gate, crash-safe execution."""

    def __init__(
        self,
        *,
        policy: Optional[DispatchPolicy] = None,
        enabled: Optional[bool] = None,
        ledger_path: Optional[Path] = None,
        ledger: Optional[DispatchLedger] = None,
        execution_port: Optional[ExecutionPort] = None,
        replica: Optional[ReplicaStore] = None,
        session_verifier: Optional[SessionVerifier] = None,
        spend_gate_check: Optional[SpendGateCheck] = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._enabled = dispatch_enabled() if enabled is None else bool(enabled)
        self._policy = policy if policy is not None else DispatchPolicy()
        self._ledger_path = Path(ledger_path) if ledger_path is not None else None
        self._ledger = ledger
        # 지원되는 Phase A 구성에는 외부 실행 포트가 없다. 호환 인자에
        # 전달되어도 보관하지 않으며 confirmation에서도 정확한 타입을 확인한다.
        self._port = execution_port if type(execution_port) is SimulationExecutionPort else None
        self._replica = replica
        self._session_verifier = session_verifier
        self._spend_gate_check = spend_gate_check if spend_gate_check is not None else default_spend_gate_check
        self._clock = clock
        self._revoked = False
        self._active_epoch: Optional[str] = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def policy(self) -> DispatchPolicy:
        return self._policy

    def _existing_ledger(self) -> Optional[DispatchLedger]:
        """Return ledger if already opened or file exists on disk — NEVER creates a new file."""
        if not self._enabled:
            return None
        if self._ledger is not None:
            return self._ledger
        if self._ledger_path is not None and self._ledger_path.exists():
            self._ledger = DispatchLedger(self._ledger_path)
            return self._ledger
        return None

    def _require_ledger(self) -> DispatchLedger:
        if not self._enabled:
            raise SyncDisabledError("PC dispatch is disabled")
        if self._ledger is None:
            if self._ledger_path is None:
                raise SyncDisabledError("PC dispatch ledger path is not configured")
            self._ledger = DispatchLedger(self._ledger_path)
        return self._ledger

    def is_revoked(self) -> bool:
        if self._revoked or (self._replica is not None and self._replica.is_revoked()):
            return True
        ledger = self._existing_ledger()
        if ledger is not None and ledger.get_meta("revoked") == "1":
            self._revoked = True
            return True
        return False

    @property
    def revoked(self) -> bool:
        return self.is_revoked()

    def active_epoch(self) -> Optional[str]:
        ledger = self._existing_ledger()
        if ledger is not None:
            persisted = ledger.get_meta("active_epoch")
            if persisted is not None:
                return persisted
        return self._active_epoch

    def record_verified_epoch(self, epoch: str) -> None:
        """Persist the latest server-verified epoch across restarts (no-op when disabled)."""
        if not self._enabled:
            return
        if self.active_epoch() != epoch:
            self.invalidate_old_epoch(epoch)
        else:
            self._active_epoch = epoch


    def on_revocation(self, *, now: Optional[datetime] = None) -> None:
        """Durably persist revocation and invalidate all unstarted local jobs."""
        if not self._enabled:
            return
        self._revoked = True
        ledger = self._existing_ledger()
        if ledger is None:
            if not self._enabled or self._ledger_path is None:
                return
            ledger = self._require_ledger()
        stamp = format_iso(now or self._clock())
        with ledger._conn(write=True) as conn:
            conn.execute(
                "INSERT INTO pc_dispatch_meta (key, value) VALUES ('revoked', '1') ON CONFLICT(key) DO UPDATE SET value = '1'"
            )
            conn.execute(
                "INSERT INTO pc_dispatch_meta (key, value) VALUES ('revoked_at', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (stamp,),
            )
            conn.execute(
                """
                UPDATE pc_dispatch_jobs
                   SET state = 'revoked',
                       outcome = 'rejected',
                       error_code = 'device_revoked',
                       updated_at = ?
                 WHERE state IN ('received', 'awaiting_confirmation')
                """,
                (stamp,),
            )

    def invalidate_old_epoch(self, new_epoch: str, *, now: Optional[datetime] = None) -> int:
        """Durably advance active epoch and expire any unstarted jobs from prior epochs."""
        self._active_epoch = new_epoch
        if not self._enabled:
            return 0
        ledger = self._existing_ledger()
        if ledger is None:
            if self._ledger_path is None:
                return 0
            ledger = self._require_ledger()
        stamp = format_iso(now or self._clock())
        with ledger._conn(write=True) as conn:
            conn.execute(
                "INSERT INTO pc_dispatch_meta (key, value) VALUES ('active_epoch', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (new_epoch,),
            )
            cur = conn.execute(
                """
                UPDATE pc_dispatch_jobs
                   SET state = 'expired_epoch',
                       outcome = 'rejected',
                       error_code = 'epoch_changed',
                       updated_at = ?
                 WHERE epoch != ? AND state IN ('received', 'awaiting_confirmation')
                """,
                (stamp, new_epoch),
            )
            return int(cur.rowcount)

    def _ensure_result_enqueued(
        self,
        *,
        job_id: str,
        attempt_id: str,
        now: datetime,
    ) -> bool:
        """Idempotently enqueue a terminal dispatch result into outbox and mark `result_enqueued=1`."""
        if self._replica is None or self._replica.is_revoked():
            return False
        ledger = self._require_ledger()
        record = ledger.get(job_id, attempt_id)
        if record is None or record["outcome"] is None:
            raise SyncConflictError("Dispatch result has no committed terminal job")
        epoch, outcome = record["epoch"], record["outcome"]
        req_id = "res_" + body_fingerprint([job_id, attempt_id, epoch, outcome])
        summary = (record["summary"] or "")[:16000]
        local_run_id = record["local_run_id"][:128] if record["local_run_id"] else None
        error_code = record["error_code"][:96] if record["error_code"] else None
        payload = {
            "job_id": job_id, "attempt_id": attempt_id, "epoch": epoch, "outcome": outcome,
            "summary": summary, "local_run_id": local_run_id, "error_code": error_code,
        }
        prior = self._replica.find_outbox_request(req_id)
        try:
            if prior is None:
                self._replica.enqueue_dispatch_result(
                    **payload, request_id=req_id, credential_generation=record["credential_generation"], now=now,
                )
        except sqlite3.IntegrityError:
            # 이미 큐에 있는 정확히 같은 요청만 성공으로 본다.
            prior = self._replica.find_outbox_request(req_id)
            if prior is None:
                raise
        if prior is not None and (prior["credential_generation"] != record["credential_generation"]
                                  or prior["payload"] != payload):
            raise SyncConflictError("Existing dispatch result differs from committed job")
        with ledger._conn(write=True) as conn:
            conn.execute(
                "UPDATE pc_dispatch_jobs SET result_enqueued = 1 WHERE job_id = ? AND attempt_id = ?",
                (job_id, attempt_id),
            )
        return True

    def attach_replica(self, replica: ReplicaStore) -> None:
        if self._replica is not None and self._replica.db_path.resolve() != replica.db_path.resolve():
            raise SyncForbiddenError("Dispatch is attached to a different replica")
        self._replica = replica

    def suspend_execution(self) -> None:
        self._active_epoch = None

    def bind_identity(self, tenant: str, device_id: str, credential_generation: Optional[int] = None) -> None:
        if not self._enabled:
            return
        ledger = self._require_ledger()
        binding = body_fingerprint([tenant, device_id])
        with ledger._conn(write=True) as conn:
            row = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'identity'").fetchone()
            if row is not None and row["value"] != binding:
                raise SyncForbiddenError("Dispatch ledger belongs to another device")
            if row is None and conn.execute("SELECT COUNT(*) FROM pc_dispatch_jobs").fetchone()[0]:
                raise SyncForbiddenError("Unbound dispatch history cannot be adopted")
            conn.execute("INSERT INTO pc_dispatch_meta VALUES ('identity', ?) ON CONFLICT(key) DO NOTHING", (binding,))
            if credential_generation is not None:
                current = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'credential_generation'").fetchone()
                if current is not None and int(current["value"]) > credential_generation:
                    raise SyncForbiddenError("Dispatch credential generation regressed")
                conn.execute(
                    """INSERT INTO pc_dispatch_meta VALUES ('credential_generation', ?)
                       ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                    (str(credential_generation),),
                )

    def receive_job(self, job: DispatchJob, *, current_epoch: str, now: Optional[datetime] = None,
                    verified: bool = True) -> dict[str, Any]:
        """Receive a cloud dispatch job into the local ledger without ever auto-executing it."""
        if not self._enabled:
            raise SyncDisabledError("PC dispatch is disabled")
        if self.is_revoked():
            raise DeviceRevokedError("Device has been revoked; refusing dispatch job")
        if job.epoch != current_epoch:
            raise EpochMismatchError("Refusing dispatch job from an outdated epoch", current_epoch=current_epoch)
        if self._replica is not None:
            self._replica.bind_identity(job.tenant, job.device_id)
        expected_hash = DispatchJob.compute_payload_hash(
            job_kind=job.job_kind,
            target_id=job.target_id,
            workspace_alias=job.workspace_alias,
            permission=job.permission,
            query=job.query,
            source_ref=job.source_ref,
        )
        if job.payload_hash != expected_hash:
            raise SyncInvalidError("Dispatch job payload_hash does not match job content")

        moment = now or self._clock()
        stamp = format_iso(moment)
        ledger = self._require_ledger()

        with ledger._conn(write=True) as conn:
            principal_binding = body_fingerprint([job.tenant, job.device_id])
            identity = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'identity'").fetchone()
            if identity is None:
                if conn.execute("SELECT COUNT(*) FROM pc_dispatch_jobs").fetchone()[0]:
                    raise SyncForbiddenError("Unbound dispatch history cannot be adopted")
                conn.execute("INSERT INTO pc_dispatch_meta VALUES ('identity', ?)", (principal_binding,))
            elif identity["value"] != principal_binding:
                raise SyncForbiddenError("Dispatch ledger belongs to another device")
            active = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'active_epoch'").fetchone()
            if active is not None and active["value"] != current_epoch:
                raise EpochMismatchError("Dispatch epoch was not verified", current_epoch=str(active["value"]))
            conn.execute(
                "INSERT INTO pc_dispatch_meta (key, value) VALUES ('active_epoch', ?) ON CONFLICT(key) DO NOTHING",
                (current_epoch,),
            )
            if verified:
                self._active_epoch = current_epoch
            existing = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (job.job_id, job.attempt_id),
            ).fetchone()
            generation = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'credential_generation'").fetchone()
            job_generation = int(generation["value"]) if generation else 1
            if existing is not None:
                if str(existing["payload_hash"]) != job.payload_hash:
                    raise SyncConflictError(
                        "Dispatch job_id/attempt_id was already received with a different body"
                    )
                if int(existing["credential_generation"]) != job_generation:
                    raise SyncForbiddenError("Dispatch attempt belongs to an earlier credential generation")
                return {**ledger._to_dict(existing), "duplicate": True}

            if conn.execute("SELECT COUNT(*) FROM pc_dispatch_jobs").fetchone()[0] >= 2000:
                raise SyncForbiddenError("Dispatch history capacity reached")
            exp = parse_iso(job.expires_at, field_name="expires_at")
            if exp <= moment:
                state, outcome, error_code, summary = "expired", "rejected", "job_expired", "Refused locally: job_expired"
            else:
                allowed, reason = self._policy.evaluate(job)
                if not allowed:
                    state, outcome, error_code, summary = "policy_rejected", "rejected", reason, f"Refused locally: {reason}"
                else:
                    state, outcome, error_code, summary = "awaiting_confirmation", None, None, None

            conn.execute(
                """
                INSERT INTO pc_dispatch_jobs
                    (job_id, attempt_id, epoch, payload_hash, credential_generation, job_json, state,
                     outcome, summary, error_code, result_enqueued, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    job.job_id,
                    job.attempt_id,
                    job.epoch,
                    job.payload_hash,
                    job_generation,
                    json.dumps(job.to_dict(), ensure_ascii=False),
                    state,
                    outcome,
                    summary,
                    error_code,
                    stamp,
                    stamp,
                ),
            )
            row = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (job.job_id, job.attempt_id),
            ).fetchone()
            assert row is not None
            record = ledger._to_dict(row)

        if record["state"] in ("policy_rejected", "expired"):
            self._ensure_result_enqueued(
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                now=moment,
            )
        return {**record, "duplicate": False}

    async def confirm_and_execute(
        self,
        confirmation: HumanConfirmation,
        *,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """격리 상태기의 승인 및 합성 실행 상태를 시험한다. 실제 run은 Phase A에서 불가하다.

        Fails closed if:
        - PC dispatch is disabled or device is revoked (persisted across restarts)
        - Active epoch is unverified or does not match the job's epoch
        - The exact built-in simulation port is not configured
        - A supported simulation verifier is missing or rejects `confirmation`
        - PC execution policy or resolved workspace containment denies the job
        - Platform spend gate check fails
        """
        if not self._enabled:
            raise SyncDisabledError("PC dispatch is disabled")
        if self.is_revoked():
            raise DeviceRevokedError("Device has been revoked; refusing execution")
        # Phase A에는 실제 실행을 여는 설정이 없다. 임의로 주입된 실행/승인
        # 콜백 또한 호출하지 않고, 정확히 내장 시뮬레이터인 경우만 상태기를 시험한다.
        if type(self._port) is not SimulationExecutionPort:
            raise SyncForbiddenError("Real execution is disabled in Phase A", code="phase_a_execution_disabled")
        if not confirmation.via_browser_session:
            raise SyncForbiddenError("Human confirmation must come from a local browser session")
        if self._session_verifier is None:
            raise SyncForbiddenError(
                "Browser-session verifier is not configured; refusing execution",
                code="session_verifier_missing",
            )
        if type(self._session_verifier) is AuthStoreSessionVerifier:
            verified = AuthStoreSessionVerifier.verify_browser_session(self._session_verifier, confirmation)
        elif type(self._session_verifier) is SimulationSessionVerifier:
            verified = SimulationSessionVerifier.verify_browser_session(self._session_verifier, confirmation)
        else:
            verified = False
        if not verified:
            raise SyncForbiddenError(
                "Human confirmation failed local browser-session verification",
                code="invalid_browser_session",
            )

        moment = now or self._clock()
        stamp = format_iso(moment)
        ledger = self._require_ledger()
        resolved_workspace: Optional[Path] = None

        with ledger._conn(write=True) as conn:
            # Re-check persisted revocation & active epoch inside the write lock
            rev_row = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'revoked'").fetchone()
            if rev_row is not None and str(rev_row["value"]) == "1":
                self._revoked = True
                raise DeviceRevokedError("Device has been revoked; refusing execution")

            epoch_row = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'active_epoch'").fetchone()
            verified_epoch = str(epoch_row["value"]) if epoch_row is not None else None
            if (verified_epoch is None or self._active_epoch != verified_epoch or
                    (self._replica is not None and self._replica.observed_epoch() not in (None, verified_epoch))):
                raise SyncConflictError(
                    "Active sync epoch is unverified; sync before confirming execution",
                    code="epoch_unverified",
                )

            row = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (confirmation.job_id, confirmation.attempt_id),
            ).fetchone()
            if row is None:
                raise SyncNotFoundError("Dispatch job not found in local ledger")
            generation = conn.execute("SELECT value FROM pc_dispatch_meta WHERE key = 'credential_generation'").fetchone()
            if generation is not None and int(row["credential_generation"]) != int(generation["value"]):
                raise SyncForbiddenError("Dispatch attempt belongs to an earlier credential generation")
            state = str(row["state"])
            if state == "expired_epoch":
                raise EpochMismatchError("Dispatch job belongs to an outdated epoch", current_epoch=verified_epoch)
            if state != "awaiting_confirmation":
                raise SyncConflictError(
                    f"Dispatch job cannot be confirmed from state '{state}'",
                    extra={"state": state},
                )
            if str(row["epoch"]) != verified_epoch:
                conn.execute(
                    """
                    UPDATE pc_dispatch_jobs
                       SET state = 'expired_epoch', outcome = 'rejected', error_code = 'epoch_changed', updated_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (stamp, confirmation.job_id, confirmation.attempt_id),
                )
                raise EpochMismatchError("Dispatch job belongs to an outdated epoch", current_epoch=verified_epoch)

            if str(row["payload_hash"]) != confirmation.payload_hash:
                raise SyncConflictError("Human confirmation payload_hash does not match stored dispatch job")

            job = DispatchJob.from_dict(json.loads(str(row["job_json"])))
            exp = parse_iso(job.expires_at, field_name="expires_at")
            if exp <= moment:
                conn.execute(
                    """
                    UPDATE pc_dispatch_jobs
                       SET state = 'expired', outcome = 'rejected', summary = 'Job expired before confirmation',
                           error_code = 'job_expired', updated_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (stamp, job.job_id, job.attempt_id),
                )
                raise SyncConflictError("Dispatch job expired before human confirmation", code="job_expired")

            if not confirmation.approved:
                conn.execute(
                    """
                    UPDATE pc_dispatch_jobs
                       SET state = 'human_rejected', outcome = 'rejected', summary = 'Rejected by PC owner',
                           error_code = 'human_rejected', confirmed_by = ?, confirmed_at = ?, updated_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (confirmation.confirmed_by, confirmation.confirmed_at, stamp, job.job_id, job.attempt_id),
                )
                rejected_row = conn.execute(
                    "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                    (job.job_id, job.attempt_id),
                ).fetchone()
                assert rejected_row is not None
                result = ledger._to_dict(rejected_row)
                rejected = True
            else:
                allowed, reason = self._policy.evaluate(job)
                if not allowed:
                    conn.execute(
                        """
                        UPDATE pc_dispatch_jobs
                           SET state = 'policy_rejected', outcome = 'rejected',
                               summary = ?, error_code = ?, updated_at = ?
                         WHERE job_id = ? AND attempt_id = ?
                        """,
                        (f"Refused locally: {reason}", reason, stamp, job.job_id, job.attempt_id),
                    )
                    raise SyncForbiddenError(f"PC execution policy denied job: {reason}", code=reason)

                resolved_workspace = self._policy.resolve_approved_workspace(job.workspace_alias)

                # Enforce platform spend gate BEFORE committing `starting`
                if type(self._spend_gate_check) is PlatformSpendGateVerifier:
                    PlatformSpendGateVerifier.__call__(self._spend_gate_check, job, confirmation)
                elif self._spend_gate_check is default_spend_gate_check:
                    default_spend_gate_check(job, confirmation)
                else:
                    raise SyncForbiddenError("Unsupported Phase A simulation cost verifier")

                # Write-ahead commit BEFORE invoking ExecutionPort
                conn.execute(
                    """
                    UPDATE pc_dispatch_jobs
                       SET state = 'starting',
                           confirmed_by = ?,
                           confirmed_at = ?,
                           updated_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (confirmation.confirmed_by, confirmation.confirmed_at, stamp, job.job_id, job.attempt_id),
                )
                rejected = False

        if rejected:
            self._ensure_result_enqueued(
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                now=moment,
            )
            return result

        origin = {
            "source": "personal_sync_dispatch",
            "tenant": job.tenant,
            "device_id": job.device_id,
            "job_id": job.job_id,
            "attempt_id": job.attempt_id,
            "confirmed_by": confirmation.confirmed_by,
        }
        ws_arg = str(resolved_workspace) if resolved_workspace is not None else None
        # 클래스 구현을 직접 호출한다. 주입 객체의 메서드로 디스패치하지 않는다.
        port = self._port
        assert type(port) is SimulationExecutionPort
        try:
            if job.job_kind == JOB_KIND_AGENT_RUN:
                run_id = await SimulationExecutionPort.start_agent(port,
                    agent_id=job.target_id,
                    query=job.query,
                    workspace=ws_arg,
                    permission=job.permission,
                    origin=origin,
                )
            else:
                run_id = await SimulationExecutionPort.start_team(port,
                    team_id=job.target_id,
                    query=job.query,
                    workspace=ws_arg,
                    permission=job.permission,
                    max_permission=self._policy.max_permission,
                    origin=origin,
                )
        except Exception as exc:
            fail_moment = self._clock()
            fail_stamp = format_iso(fail_moment)
            with ledger._conn(write=True) as conn:
                conn.execute(
                    """
                    UPDATE pc_dispatch_jobs
                       SET state = 'unknown',
                           outcome = 'unknown',
                           error_code = 'start_uncertain',
                           summary = ?,
                           updated_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (f"Execution start outcome uncertain: {type(exc).__name__}", fail_stamp, job.job_id, job.attempt_id),
                )
            self._ensure_result_enqueued(
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                now=fail_moment,
            )
            raise

        done_stamp = format_iso(self._clock())
        with ledger._conn(write=True) as conn:
            conn.execute(
                """
                UPDATE pc_dispatch_jobs
                   SET state = 'started',
                       local_run_id = ?,
                       updated_at = ?
                 WHERE job_id = ? AND attempt_id = ?
                """,
                (run_id, done_stamp, job.job_id, job.attempt_id),
            )
            started_row = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (job.job_id, job.attempt_id),
            ).fetchone()
            assert started_row is not None
            return ledger._to_dict(started_row)

    def finalize_job(
        self,
        *,
        job_id: str,
        attempt_id: str,
        outcome: str,
        summary: str = "",
        error_code: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Record completion/failure of a locally started job and queue its summary in outbox."""
        if not self._enabled:
            raise SyncDisabledError("PC dispatch is disabled")
        if self.is_revoked():
            raise DeviceRevokedError("Device has been revoked; refusing finalize_job")
        if outcome not in ("completed", "failed", "unknown"):
            raise SyncInvalidError("finalize_job outcome must be completed, failed or unknown")
        if not isinstance(summary, str) or (error_code is not None and not isinstance(error_code, str)):
            raise SyncInvalidError("Dispatch result must contain text")
        summary = summary[:16000]
        error_code = error_code[:96] if error_code else None
        ledger = self._require_ledger()
        moment = now or self._clock()
        stamp = format_iso(moment)
        with ledger._conn(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                (job_id, attempt_id),
            ).fetchone()
            if row is None:
                raise SyncNotFoundError("Dispatch job not found")
            if str(row["state"]) in _TERMINAL_LOCAL_STATES:
                record = ledger._to_dict(row)
            elif str(row["state"]) != "started":
                raise SyncConflictError(f"Cannot finalize job in state '{row['state']}'")
            else:
                conn.execute(
                    """
                    UPDATE pc_dispatch_jobs
                       SET state = ?, outcome = ?, summary = ?, error_code = ?, updated_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (outcome, outcome, summary, error_code, stamp, job_id, attempt_id),
                )
                updated = conn.execute(
                    "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                    (job_id, attempt_id),
                ).fetchone()
                assert updated is not None
                record = ledger._to_dict(updated)

        if not record["result_enqueued"] and record["outcome"] is not None:
            record["result_enqueued"] = self._ensure_result_enqueued(
                job_id=job_id,
                attempt_id=attempt_id,
                now=moment,
            )
        return record

    def recover_on_startup(self, *, now: Optional[datetime] = None) -> list[dict[str, Any]]:
        """Crash recovery:
        1. Transition any in-flight `starting` jobs to `unknown` (NEVER auto-retry).
        2. Reconcile `started` jobs via `ExecutionPort.view` without ever re-executing.
        3. Recover any already-terminal jobs whose result was NOT yet enqueued into
           the durable outbox (`result_enqueued = 0`) so crashes between terminal DB
           commit and outbox enqueue never lose results.
        """
        if not self._enabled:
            return []
        ledger = self._existing_ledger()
        if ledger is None:
            return []
        moment = now or self._clock()
        stamp = format_iso(moment)
        recovered: list[dict[str, Any]] = []

        # Refresh persisted revocation & active epoch into memory
        if self.is_revoked():
            return []
        self.active_epoch()

        with ledger._conn(write=True) as conn:
            stuck = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE state = 'starting' ORDER BY created_at ASC"
            ).fetchall()
            for row in stuck:
                conn.execute(
                    """
                    UPDATE pc_dispatch_jobs
                       SET state = 'unknown',
                           outcome = 'unknown',
                           error_code = 'crash_during_start',
                           summary = 'Process restarted while execution start was in progress; not auto-retried',
                           updated_at = ?
                     WHERE job_id = ? AND attempt_id = ?
                    """,
                    (stamp, row["job_id"], row["attempt_id"]),
                )
                updated = conn.execute(
                    "SELECT * FROM pc_dispatch_jobs WHERE job_id = ? AND attempt_id = ?",
                    (row["job_id"], row["attempt_id"]),
                ).fetchone()
                assert updated is not None
                recovered.append(ledger._to_dict(updated))

            in_flight = conn.execute(
                "SELECT * FROM pc_dispatch_jobs WHERE state = 'started' ORDER BY created_at ASC"
            ).fetchall()

        # Reconcile `started` jobs via `ExecutionPort.view` without ever re-executing
        for row in in_flight:
            run_id = row["local_run_id"]
            view_doc = SimulationExecutionPort.view(self._port, str(run_id)) if (type(self._port) is SimulationExecutionPort and run_id) else None
            if view_doc is None:
                rec = self.finalize_job(
                    job_id=str(row["job_id"]),
                    attempt_id=str(row["attempt_id"]),
                    outcome="unknown",
                    summary="Local run handle unavailable after restart; not auto-retried",
                    error_code="run_status_unknown",
                    now=moment,
                )
                recovered.append(rec)
            elif not view_doc.get("live"):
                status = str(view_doc.get("status") or "")
                outcome = (
                    "completed" if status == "completed"
                    else ("failed" if status in ("failed", "stopped", "timeout") else "unknown")
                )
                rec = self.finalize_job(
                    job_id=str(row["job_id"]),
                    attempt_id=str(row["attempt_id"]),
                    outcome=outcome,
                    summary=str(view_doc.get("summary") or f"Recovered run status: {status or outcome}"),
                    error_code=None if outcome == "completed" else (status or "unknown"),
                    now=moment,
                )
                recovered.append(rec)

        # Recover any terminal jobs that crashed between terminal state commit and outbox enqueue
        if not self.is_revoked():
            with ledger._conn(write=False) as conn:
                unenqueued = conn.execute(
                    """
                    SELECT * FROM pc_dispatch_jobs
                     WHERE result_enqueued = 0
                       AND outcome IS NOT NULL
                       AND state NOT IN ('expired_epoch', 'revoked')
                     ORDER BY created_at ASC
                    """
                ).fetchall()
            seen_keys = {(r["job_id"], r["attempt_id"]) for r in recovered}
            for row in unenqueued:
                rec = ledger._to_dict(row)
                enqueued = self._ensure_result_enqueued(
                    job_id=rec["job_id"],
                    attempt_id=rec["attempt_id"],
                    now=moment,
                )
                if enqueued and (rec["job_id"], rec["attempt_id"]) not in seen_keys:
                    rec["result_enqueued"] = True
                    recovered.append(rec)

        return recovered
