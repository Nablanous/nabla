"""Standalone ASGI FastAPI service factory for AWS personal sync & dispatch (NPP-9).

Disabled by default (`NABLA_PERSONAL_SYNC=0`) and NOT wired into `backend/main.py`
routers or startup. When disabled, every operational endpoint returns 503 and
zero sidecar storage files are created.

Security invariants enforced on every request:
- Device authentication is injectable (`DeviceAuthenticator` protocol); tokens are
  never logged or echoed.
- Tenant, device_id, credential_generation, allowed connections, allowed core agents,
  allowed message connections, allowed datasets, and permission classes are derived
  EXCLUSIVELY from the authenticated `DevicePrincipal` (never from request bodies).
- Separate permission classes: `sync:read`, `proposal:submit`, `job:receive`,
  `result:submit`. Reading the `dispatch` dataset requires `job:receive`.
- Frozen snapshot page fetches enforce the current principal's scope fingerprint
  and credential generation.
- Explicit request body size limits (`MAX_REQUEST_BODY_BYTES`).
- Replay protection via `SyncStore` idempotency ledger enforcing original expiry,
  payload fingerprint, and cross-generation idempotency.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Protocol, runtime_checkable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.personal_sync import sync_enabled
from backend.personal_sync.protocol import (
    ALL_DATASETS_SET,
    DATASET_DISPATCH,
    MAX_REQUEST_BODY_BYTES,
    MAX_RESPONSE_BODY_BYTES,
    PERM_JOB_RECEIVE,
    PERM_PROPOSAL_SUBMIT,
    PERM_RESULT_SUBMIT,
    PERM_SYNC_READ,
    PROTOCOL_VERSION,
    DevicePrincipal,
    DeviceRevokedError,
    DispatchResultSubmission,
    MutationSink,
    ProposalRequest,
    PullRequest,
    ReceiptSubmission,
    SyncDisabledError,
    SyncError,
    SyncForbiddenError,
    SyncInvalidError,
    SyncUnauthorizedError,
    utc_now,
    validate_snapshot_id,
    body_fingerprint,
)
from backend.personal_sync.sources import MemoryMutationSink, SourceRegistry, effective_principal, source_bounds
from backend.personal_sync.store import SyncStore


@runtime_checkable
class DeviceAuthenticator(Protocol):
    """Verifies device credentials and returns the server-side `DevicePrincipal`."""

    def authenticate(self, authorization: Optional[str], headers: Mapping[str, str]) -> DevicePrincipal: ...


class StaticDeviceAuthenticator:
    """In-memory bearer-token device authenticator for isolated testing & composition.

    Stores SHA-256 hashes of tokens and compares with `hmac.compare_digest`.
    Supports multiple credentials per device with distinct permission sets
    (e.g., separate tokens for `sync:read`, `proposal:submit`, `job:receive`, `result:submit`).
    """

    def __init__(self, tokens: Optional[Mapping[str, DevicePrincipal]] = None) -> None:
        self._by_digest: dict[str, DevicePrincipal] = {}
        self._lock = threading.RLock()
        for token, principal in (tokens or {}).items():
            self.register(token, principal)

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def register(self, token: str, principal: DevicePrincipal) -> None:
        if not token or len(token) < 16:
            raise SyncInvalidError("Device credential token must be at least 16 characters")
        with self._lock:
            self._by_digest[self._digest(token)] = principal

    def revoke_token(self, token: str) -> None:
        with self._lock:
            self._by_digest.pop(self._digest(token), None)

    def authenticate(self, authorization: Optional[str], headers: Mapping[str, str]) -> DevicePrincipal:
        if not authorization or not authorization.startswith("Bearer "):
            raise SyncUnauthorizedError("Missing or invalid device credential")
        token = authorization[len("Bearer "):].strip()
        if not token:
            raise SyncUnauthorizedError("Missing or invalid device credential")
        candidate = self._digest(token)
        matched: Optional[DevicePrincipal] = None
        with self._lock:
            for stored_digest, principal in self._by_digest.items():
                if hmac.compare_digest(stored_digest, candidate):
                    matched = principal
        if matched is None:
            raise SyncUnauthorizedError("Device credential was not recognized")
        return matched


def create_sync_app(
    *,
    enabled: Optional[bool] = None,
    store: Optional[SyncStore] = None,
    store_path: Optional[Path] = None,
    authenticator: Optional[DeviceAuthenticator] = None,
    sources: Optional[SourceRegistry] = None,
    mutation_sink: Optional[MutationSink] = None,
    clock: Callable[[], datetime] = utc_now,
    max_request_body_bytes: int = MAX_REQUEST_BODY_BYTES,
) -> FastAPI:
    """Build a standalone ASGI FastAPI app for personal sync & dispatch.

    When `enabled` is False (the default unless `NABLA_PERSONAL_SYNC=1`), no
    storage is created or opened and all operational endpoints return 503.
    """
    is_enabled = sync_enabled() if enabled is None else bool(enabled)
    app = FastAPI(title="Nabla Personal Sync Service", docs_url=None, redoc_url=None, openapi_url=None)

    active_store: Optional[SyncStore] = store
    if is_enabled and active_store is None and store_path is not None:
        active_store = SyncStore(store_path, clock=clock)

    app.state.personal_sync_enabled = is_enabled
    app.state.personal_sync_store = active_store

    def _require_enabled() -> SyncStore:
        if not is_enabled:
            raise SyncDisabledError("Personal sync is disabled")
        if active_store is None:
            raise SyncDisabledError("Personal sync store is not configured")
        return active_store

    def _authenticate(request: Request, sync_store: SyncStore) -> DevicePrincipal:
        if authenticator is None:
            raise SyncUnauthorizedError("Device authenticator is not configured")
        principal = authenticator.authenticate(request.headers.get("authorization"), request.headers)
        binding = body_fingerprint([principal.tenant, principal.device_id])
        expected_binding = request.headers.get("x-personal-sync-registration")
        if expected_binding is not None and expected_binding != binding:
            raise SyncForbiddenError("Device registration changed")
        if principal.revoked or sync_store.is_revoked(principal.device_id, principal.tenant):
            raise DeviceRevokedError("Device access has been revoked", extra={"device_binding": binding})
        min_gen = sync_store.min_credential_generation(principal.device_id, principal.tenant)
        if principal.credential_generation < min_gen:
            raise SyncUnauthorizedError("Device credential generation has been superseded")
        principal = effective_principal(principal)
        expected = request.headers.get("x-personal-sync-context")
        if expected is not None and expected != _context(principal)["fingerprint"]:
            raise SyncForbiddenError("Device authorization context changed")
        return principal

    def _context(principal: DevicePrincipal) -> dict[str, Any]:
        data = {
            "tenant": principal.tenant,
            "device_id": principal.device_id,
            "credential_generation": principal.credential_generation,
            "device_binding": body_fingerprint([principal.tenant, principal.device_id]),
            "permissions": sorted(principal.permissions),
            "datasets": {
                ds: principal.access_scope_fingerprint(ds)
                for ds in sorted(principal.allowed_datasets)
                if principal.has_permission(PERM_JOB_RECEIVE if ds == DATASET_DISPATCH else PERM_SYNC_READ)
            },
        }
        return {**data, "fingerprint": body_fingerprint(data)}

    @app.get("/v1/personal-sync/identity")
    async def identity(request: Request) -> dict[str, Any]:
        return _context(_authenticate(request, _require_enabled()))

    async def _read_json_body(request: Request, *, allow_empty: bool = False) -> Any:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > max_request_body_bytes:
                raise SyncError("Request body exceeds maximum allowed size", status=413, code="payload_too_large")
            raw.extend(chunk)
        if not raw:
            if allow_empty:
                return {}
            raise SyncInvalidError("Request body must be a JSON object")
        def reject_constant(_value: str):
            raise ValueError("Non-finite JSON number")
        try:
            parsed = json.loads(raw.decode("utf-8"), parse_constant=reject_constant)
            json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode("utf-8")
            return parsed
        except (UnicodeError, ValueError, RecursionError):
            raise SyncInvalidError("Request body must be valid UTF-8 JSON") from None

    @app.exception_handler(SyncError)
    async def _handle_sync_error(_request: Request, exc: SyncError) -> JSONResponse:
        return JSONResponse(exc.body(), status_code=exc.status)

    @app.get("/v1/personal-sync/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok" if is_enabled else "disabled",
            "protocol_version": PROTOCOL_VERSION,
        }

    def _bounded_snapshot_response(document: dict[str, Any], limit: int) -> JSONResponse:
        response = JSONResponse(document)
        if len(response.body) > limit:
            raise SyncError("Sync response exceeds byte limit; request headers without inline pages",
                            status=413, code="response_too_large")
        return response

    @app.post("/v1/personal-sync/pull")
    async def pull(request: Request) -> JSONResponse:
        sync_store = _require_enabled()
        principal = _authenticate(request, sync_store)
        body = await _read_json_body(request, allow_empty=True)
        if _authenticate(request, sync_store) != principal:
            raise SyncForbiddenError("Device authorization context changed")
        req = PullRequest.from_dict(body)
        with sync_store.transaction():
            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            now = clock()
            epoch = sync_store.current_epoch()
            epoch_changed = req.known_epoch is not None and req.known_epoch != epoch

            # Enforce consistent permission separation across datasets and jobs
            if req.datasets is None:
                if principal.has_permission(PERM_SYNC_READ):
                    requested_datasets = sorted(
                        ds for ds in principal.allowed_datasets
                        if ds != DATASET_DISPATCH or principal.has_permission(PERM_JOB_RECEIVE)
                    )
                else:
                    requested_datasets = []
            else:
                requested_datasets = list(req.datasets)
                for ds in requested_datasets:
                    if ds not in ALL_DATASETS_SET or ds not in principal.allowed_datasets:
                        raise SyncForbiddenError(f"This device is not permitted to read dataset: {ds}")
                    if ds == DATASET_DISPATCH:
                        principal.require_permission(PERM_JOB_RECEIVE)
                    else:
                        principal.require_permission(PERM_SYNC_READ)

            if req.include_jobs:
                principal.require_permission(PERM_JOB_RECEIVE)
            if not requested_datasets and not req.include_jobs:
                if not (principal.has_permission(PERM_SYNC_READ) or principal.has_permission(PERM_JOB_RECEIVE)):
                    raise SyncForbiddenError("This device credential lacks pull permission")

            dataset_results: dict[str, Any] = {}
            registry = sources or SourceRegistry()
            for ds in requested_datasets:
                provider = registry.get(ds)
                if provider is None:
                    raise SyncDisabledError("Requested snapshot source is not configured")
                scope = principal.to_read_scope(ds)
                known_gen = None if epoch_changed else req.known_generations.get(ds)
                with source_bounds(sync_store.max_snapshot_items, sync_store.max_snapshot_bytes):
                    items = provider.read(scope)
                    changed, header, first_page = sync_store.prepare_snapshot(
                        principal=principal,
                        dataset=ds,
                        items=items,
                        known_epoch=req.known_epoch,
                        known_generation=known_gen,
                        page_size=req.page_size,
                        max_page_bytes=req.response_byte_limit,
                        now=now,
                    )
                if not changed:
                    dataset_results[ds] = {
                        "dataset": ds,
                        "changed": False,
                        "epoch": header.epoch,
                        "generation": header.generation,
                        "snapshot_id": header.snapshot_id,
                        "snapshot_hash": header.snapshot_hash,
                        "item_count": header.item_count,
                    }
                else:
                    assert first_page is not None
                    dataset_results[ds] = {
                        "dataset": ds,
                        "changed": True,
                        "header": header.to_dict(),
                    }
                    if req.include_first_pages:
                        dataset_results[ds]["first_page"] = first_page.to_dict()

            pending_jobs: list[dict[str, Any]] = []
            if req.include_jobs:
                pending_jobs = [
                    j.to_dict()
                    for j in sync_store.list_pending_jobs(
                        tenant=principal.tenant,
                        device_id=principal.device_id,
                        now=now,
                    )
                ]

            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            return _bounded_snapshot_response({
                "protocol_version": PROTOCOL_VERSION,
                "epoch": epoch,
                "epoch_revision": sync_store.epoch_revision(),
                "epoch_changed": epoch_changed,
                "identity": _context(principal),
                "datasets": dataset_results,
                "pending_jobs": pending_jobs,
            }, req.response_byte_limit)

    @app.get("/v1/personal-sync/snapshots/{snapshot_id}/pages/{page_index}")
    async def snapshot_page(request: Request, snapshot_id: str, page_index: int) -> JSONResponse:
        sync_store = _require_enabled()
        principal = _authenticate(request, sync_store)
        if not (principal.has_permission(PERM_SYNC_READ) or principal.has_permission(PERM_JOB_RECEIVE)):
            raise SyncForbiddenError("This device credential lacks snapshot read permission")
        with sync_store.transaction():
            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            sid = validate_snapshot_id(snapshot_id)
            page = sync_store.get_snapshot_page(
                principal=principal,
                snapshot_id=sid,
                page_index=page_index,
            )
            if page.dataset != DATASET_DISPATCH:
                principal.require_permission(PERM_SYNC_READ)
            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            return _bounded_snapshot_response(page.to_dict(), MAX_RESPONSE_BODY_BYTES)

    @app.post("/v1/personal-sync/submit")
    async def submit_proposal(request: Request) -> JSONResponse:
        sync_store = _require_enabled()
        principal = _authenticate(request, sync_store)
        principal.require_permission(PERM_PROPOSAL_SUBMIT)
        body = await _read_json_body(request)
        if _authenticate(request, sync_store) != principal:
            raise SyncForbiddenError("Device authorization context changed")
        proposal = ProposalRequest.from_dict(body)
        now = clock()
        fp = proposal.fingerprint()

        if mutation_sink is None:
            raise SyncDisabledError("Proposal mutation sink is not configured")
        with sync_store.transaction():
            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            cached = sync_store.check_idempotency(
                principal=principal,
                endpoint="submit",
                request_id=proposal.request_id,
                body_hash=fp,
                expires_at=proposal.expires_at,
                now=now,
                resume_unconfirmed=type(mutation_sink) is MemoryMutationSink,
            )
            if cached is not None:
                status_code, payload = cached
                return JSONResponse({**payload, "idempotent": True}, status_code=status_code)

        with sync_store.transaction():
            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            if type(mutation_sink) is MemoryMutationSink:
                cached = sync_store.check_idempotency(
                    principal=principal, endpoint="submit", request_id=proposal.request_id,
                    body_hash=fp, expires_at=proposal.expires_at, now=clock(), resume_unconfirmed=True,
                )
                if cached is not None:
                    status_code, payload = cached
                    return JSONResponse({**payload, "idempotent": True}, status_code=status_code)
            try:
                result = mutation_sink.apply(principal, proposal.request_id, proposal)
            except SyncError as exc:
                # 일시적인 저장소 장애는 확정 응답이 아니다. 원래 예약을 보존한다.
                # 정본 멱등 sink만 같은 요청을 복구 이후 안전하게 재개할 수 있다.
                if exc.status >= 500 or exc.status == 429:
                    return JSONResponse(exc.body(), status_code=exc.status)
                sync_store.record_idempotency(
                    principal=principal, endpoint="submit", request_id=proposal.request_id,
                    body_hash=fp, status_code=exc.status, response=exc.body(),
                    expires_at=proposal.expires_at, now=now,
                )
                return JSONResponse(exc.body(), status_code=exc.status)
            response_doc = {
                "protocol_version": PROTOCOL_VERSION,
                "request_id": proposal.request_id,
                "kind": proposal.kind,
                "result": result,
                "idempotent": False,
            }
            sync_store.record_idempotency(
                principal=principal,
                endpoint="submit",
                request_id=proposal.request_id,
                body_hash=fp,
                status_code=200,
                response=response_doc,
                expires_at=proposal.expires_at,
                now=now,
            )
            return JSONResponse(response_doc, status_code=200)

    @app.post("/v1/personal-sync/receipt")
    async def receipt(request: Request) -> JSONResponse:
        sync_store = _require_enabled()
        principal = _authenticate(request, sync_store)
        if not (principal.has_permission(PERM_SYNC_READ) or principal.has_permission(PERM_JOB_RECEIVE)):
            raise SyncForbiddenError("This device credential lacks receipt permission")
        body = await _read_json_body(request)
        if _authenticate(request, sync_store) != principal:
            raise SyncForbiddenError("Device authorization context changed")
        sub = ReceiptSubmission.from_dict(body)
        if sub.snapshot_receipts:
            for snap in sub.snapshot_receipts:
                if snap["dataset"] not in principal.allowed_datasets:
                    raise SyncForbiddenError("Dataset is not allowed")
                if snap["dataset"] == DATASET_DISPATCH:
                    principal.require_permission(PERM_JOB_RECEIVE)
                else:
                    principal.require_permission(PERM_SYNC_READ)
        if sub.job_acks:
            principal.require_permission(PERM_JOB_RECEIVE)

        with sync_store.transaction():
            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            now = clock()
            fp = sub.fingerprint()
            cached = sync_store.check_idempotency(
                principal=principal,
                endpoint="receipt",
                request_id=sub.request_id,
                body_hash=fp,
                expires_at=sub.expires_at,
                now=now,
            )
            if cached is not None:
                status_code, payload = cached
                return JSONResponse({**payload, "idempotent": True}, status_code=status_code)

            acked_snapshots: list[str] = []
            for snap in sub.snapshot_receipts:
                sync_store.get_snapshot_page(principal=principal, snapshot_id=snap["snapshot_id"], page_index=0)
                sync_store.record_snapshot_receipt(
                    tenant=principal.tenant,
                    device_id=principal.device_id,
                    dataset=snap["dataset"],
                    epoch=snap["epoch"],
                    generation=snap["generation"],
                    snapshot_id=snap["snapshot_id"],
                    snapshot_hash=snap["snapshot_hash"],
                    now=now,
                )
                acked_snapshots.append(snap["dataset"])

            acked_jobs: list[dict[str, Any]] = []
            for ack in sub.job_acks:
                res = sync_store.ack_job(
                    tenant=principal.tenant,
                    device_id=principal.device_id,
                    job_id=ack["job_id"],
                    attempt_id=ack["attempt_id"],
                    epoch=ack["epoch"],
                    now=now,
                )
                acked_jobs.append(res)

            response_doc = {
                "protocol_version": PROTOCOL_VERSION,
                "request_id": sub.request_id,
                "acked_snapshots": acked_snapshots,
                "acked_jobs": acked_jobs,
                "idempotent": False,
            }
            sync_store.record_idempotency(
                principal=principal,
                endpoint="receipt",
                request_id=sub.request_id,
                body_hash=fp,
                status_code=200,
                response=response_doc,
                expires_at=sub.expires_at,
                now=now,
            )
            return JSONResponse(response_doc, status_code=200)

    @app.post("/v1/personal-sync/dispatch/results")
    async def submit_dispatch_result(request: Request) -> JSONResponse:
        sync_store = _require_enabled()
        principal = _authenticate(request, sync_store)
        principal.require_permission(PERM_RESULT_SUBMIT)
        body = await _read_json_body(request)
        if _authenticate(request, sync_store) != principal:
            raise SyncForbiddenError("Device authorization context changed")
        sub = DispatchResultSubmission.from_dict(body)
        with sync_store.transaction():
            if _authenticate(request, sync_store) != principal:
                raise SyncForbiddenError("Device authorization context changed")
            now = clock()
            fp = sub.fingerprint()

            cached = sync_store.check_idempotency(
                principal=principal,
                endpoint="dispatch_result",
                request_id=sub.request_id,
                body_hash=fp,
                expires_at=sub.expires_at,
                now=now,
            )
            if cached is not None:
                status_code, payload = cached
                return JSONResponse({**payload, "idempotent": True}, status_code=status_code)

            recorded = sync_store.record_result(
                tenant=principal.tenant,
                device_id=principal.device_id,
                submission=sub,
                now=now,
            )
            response_doc = {
                "protocol_version": PROTOCOL_VERSION,
                "request_id": sub.request_id,
                "result": recorded,
                "idempotent": False,
            }
            sync_store.record_idempotency(
                principal=principal,
                endpoint="dispatch_result",
                request_id=sub.request_id,
                body_hash=fp,
                status_code=200,
                response=response_doc,
                expires_at=sub.expires_at,
                now=now,
            )
            return JSONResponse(response_doc, status_code=200)

    return app
