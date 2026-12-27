"""PC-side outbound HTTPS pull client for personal sync & dispatch (NPP-9).

Connects outward only (HTTPS pull):
- Disabled by default (`NABLA_PERSONAL_SYNC=0`): makes ZERO network calls and
  creates ZERO local replica/storage files when disabled.
- Enforces `https://` for all transports, including in-process tests.
- Redacts device credentials in `repr`/`str`.
- Supports distinct per-permission device tokens (`sync_read_token`,
  `proposal_submit_token`, `job_receive_token`, `result_submit_token`).
- Advances global replica `epoch` / `last_sync_at` ONLY when every dataset in
  the sync cycle commits cleanly (`mark_sync_complete`).
- Flushes durable outbox entries using their original persisted `expires_at`
  and never extends expiry on retry.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urlsplit

import httpx

from backend.personal_sync import sync_enabled
from backend.personal_sync.dispatch import DispatchRunner
from backend.personal_sync.protocol import (
    DEFAULT_PAGE_SIZE,
    DEFAULT_POLL_INTERVAL_SECONDS,
    MAX_CLOCK_SKEW_SECONDS,
    MAX_REQUEST_BODY_BYTES,
    MAX_RESPONSE_BODY_BYTES,
    DispatchJob,
    DispatchResultSubmission,
    ProposalRequest,
    PullRequest,
    ReceiptSubmission,
    ReplicaIntegrityError,
    ReplicaAccessChangedError,
    SnapshotHeader,
    SnapshotPage,
    SyncInvalidError,
    SyncError,
    DeviceRevokedError,
    SyncForbiddenError,
    PROTOCOL_VERSION,
    body_fingerprint,
    validate_epoch,
    MAX_PAGE_SIZE,
    MAX_SNAPSHOT_ITEMS,
    format_iso,
    parse_iso,
    utc_now,
)
from backend.personal_sync.replica import ReplicaStore


@dataclass(frozen=True)
class DeviceCredentials:
    """Per-permission device tokens held locally on the PC (redacted in repr/str)."""

    sync_read_token: Optional[str] = field(default=None, repr=False)
    proposal_submit_token: Optional[str] = field(default=None, repr=False)
    job_receive_token: Optional[str] = field(default=None, repr=False)
    result_submit_token: Optional[str] = field(default=None, repr=False)
    credential_generation: int = 1

    def __post_init__(self) -> None:
        if (isinstance(self.credential_generation, bool) or not isinstance(self.credential_generation, int)
                or self.credential_generation < 1):
            raise SyncInvalidError("Credential generation must be a positive integer")

    def __repr__(self) -> str:
        def _flag(tok: Optional[str]) -> str:
            return "set" if tok else "unset"

        return (
            f"DeviceCredentials(generation={self.credential_generation}, "
            f"sync_read={_flag(self.sync_read_token)}, "
            f"proposal_submit={_flag(self.proposal_submit_token)}, "
            f"job_receive={_flag(self.job_receive_token)}, "
            f"result_submit={_flag(self.result_submit_token)})"
        )

    def __str__(self) -> str:
        return repr(self)

    @classmethod
    def single(cls, token: str, *, credential_generation: int = 1) -> DeviceCredentials:
        return cls(
            sync_read_token=token,
            proposal_submit_token=token,
            job_receive_token=token,
            result_submit_token=token,
            credential_generation=credential_generation,
        )


@dataclass
class SyncOutcome:
    status: str  # "disabled" | "revoked" | "ok" | "partial" | "offline"
    epoch: Optional[str] = None
    epoch_changed: bool = False
    updated_datasets: list[str] = field(default_factory=list)
    unchanged_datasets: list[str] = field(default_factory=list)
    failed_datasets: dict[str, str] = field(default_factory=dict)
    received_jobs: list[str] = field(default_factory=list)
    outbox_sent: list[str] = field(default_factory=list)
    outbox_conflicts: list[str] = field(default_factory=list)
    outbox_expired: list[str] = field(default_factory=list)
    outbox_pending: list[str] = field(default_factory=list)
    error: Optional[str] = None


class _OutboxPermissionDenied(ReplicaAccessChangedError):
    """서버가 거절한 특정 논리 요청을 cycle 폐기와 함께 종결해야 한다."""

    def __init__(self, outbox_id: str) -> None:
        super().__init__("Outbox request was forbidden")
        self.outbox_id = outbox_id


class PersonalSyncClient:
    """Outbound-only HTTPS pull client for PC Nabla."""

    def __init__(
        self,
        *,
        base_url: str,
        credentials: DeviceCredentials,
        enabled: Optional[bool] = None,
        replica: Optional[ReplicaStore] = None,
        replica_path: Optional[Path] = None,
        dispatch_runner: Optional[DispatchRunner] = None,
        datasets: Optional[Sequence[str]] = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        include_jobs: bool = True,
        request_ttl_seconds: int = 300,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        allow_insecure_test_transport: bool = False,
        max_response_body_bytes: int = MAX_RESPONSE_BODY_BYTES,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._enabled = sync_enabled() if enabled is None else bool(enabled)
        self._base_url = self._validate_base_url(
            base_url,
            transport=transport,
            allow_insecure_test_transport=allow_insecure_test_transport,
        )
        self._credentials = credentials
        self._replica = replica
        self._replica_path = Path(replica_path) if replica_path is not None else None
        self._dispatch = dispatch_runner
        self._datasets = tuple(datasets) if datasets is not None else None
        self._page_size = int(page_size)
        self._include_jobs = bool(include_jobs)
        self._request_ttl_seconds = int(request_ttl_seconds)
        self._transport = transport
        if type(max_response_body_bytes) is not int or not 1 <= max_response_body_bytes <= MAX_RESPONSE_BODY_BYTES:
            raise SyncInvalidError("Response byte limit is outside the supported range")
        self._max_response_body_bytes = max_response_body_bytes
        self._clock = clock
        self._revoked = False
        self._contexts: dict[str, dict[str, Any]] = {}
        self._cycle_lock = asyncio.Lock()

    @staticmethod
    def _validate_base_url(
        base_url: str,
        *,
        transport: Optional[httpx.AsyncBaseTransport],
        allow_insecure_test_transport: bool,
    ) -> str:
        parsed = urlsplit(base_url)
        if not parsed.netloc:
            raise SyncInvalidError("Personal sync base_url must include a host")
        if parsed.scheme == "https":
            return base_url.rstrip("/")
        raise SyncInvalidError("Personal sync base_url must use https://")

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def revoked(self) -> bool:
        if self._revoked:
            return True
        if self._dispatch is not None and self._dispatch.is_revoked():
            self._revoked = True
            return True
        return False

    def _get_replica(self) -> ReplicaStore:
        if self._replica is None:
            if self._replica_path is None:
                raise SyncInvalidError("Replica path or ReplicaStore must be provided when sync is enabled")
            self._replica = ReplicaStore(self._replica_path, clock=self._clock)
        return self._replica

    def _auth_header(self, token: Optional[str]) -> dict[str, str]:
        if not token:
            return {}
        headers = {"Authorization": f"Bearer {token}"}
        if token in self._contexts:
            headers["X-Personal-Sync-Context"] = self._contexts[token]["fingerprint"]
            headers["X-Personal-Sync-Registration"] = self._contexts[token]["device_binding"]
        return headers

    async def _request_bounded(self, http: httpx.AsyncClient, method: str, path: str, *,
                               headers: dict[str, str], **kwargs: Any) -> httpx.Response:
        """전체 body를 자동 수신하지 않고 실제 전송 바이트를 누적 상한 안에서만 읽는다."""
        limit = self._max_response_body_bytes
        if path not in ("/v1/personal-sync/pull",) and not path.startswith("/v1/personal-sync/snapshots/"):
            limit = min(limit, MAX_REQUEST_BODY_BYTES)
        denied_status: Optional[int] = None

        def reject(message: str) -> None:
            if denied_status is not None:
                raise ReplicaAccessChangedError("Device authorization was denied", extra={"http_status": denied_status})
            raise SyncError(message, status=413, code="response_too_large")

        try:
            async with asyncio.timeout(30):
                async with http.stream(method, path, headers={**headers, "Accept-Encoding": "identity"}, **kwargs) as response:
                    denied_status = response.status_code if response.status_code in (401, 403) else None
                    encoding = response.headers.get("content-encoding", "identity").lower().strip()
                    if encoding != "identity":
                        # 압축 해제 자체가 상한 전에 큰 메모리를 할당하지 않게 한다.
                        reject("Compressed sync responses are not supported")
                    declared = response.headers.get("content-length")
                    if declared is not None:
                        try:
                            length = int(declared)
                        except ValueError:
                            reject("Invalid sync response size")
                        if length < 0 or length > limit:
                            reject("Sync response exceeds byte limit")
                    body = bytearray()
                    if response.is_stream_consumed:
                        # 인프로세스 시험 transport의 미리 구성한 응답도 같은 상한을 검사한다.
                        if len(response.content) > limit:
                            reject("Sync response exceeds byte limit")
                        body.extend(response.content)
                    else:
                        async for chunk in response.aiter_raw():
                            if len(body) + len(chunk) > limit:
                                reject("Sync response exceeds byte limit")
                            body.extend(chunk)
                    return httpx.Response(response.status_code, headers=response.headers, content=bytes(body),
                                          request=response.request)
        except TimeoutError:
            if denied_status is not None:
                raise ReplicaAccessChangedError("Device authorization was denied", extra={"http_status": denied_status}) from None
            raise httpx.ReadTimeout("Sync response deadline exceeded") from None
        except httpx.HTTPError:
            if denied_status is not None:
                raise ReplicaAccessChangedError("Device authorization was denied", extra={"http_status": denied_status}) from None
            raise

    @staticmethod
    def _require_response_access(response: httpx.Response) -> None:
        if response.status_code in (401, 403):
            raise ReplicaAccessChangedError("Device authorization was denied")

    async def _request_outbox(self, http: httpx.AsyncClient, path: str, *, outbox_id: str,
                              headers: dict[str, str], **kwargs: Any) -> httpx.Response:
        try:
            return await self._request_bounded(http, "POST", path, headers=headers, **kwargs)
        except ReplicaAccessChangedError as exc:
            # 403의 body를 상한 때문에 읽지 못했어도 이미 확인된 거절은 처리한다.
            if exc.extra.get("http_status") == 403:
                raise _OutboxPermissionDenied(outbox_id) from None
            raise

    def _require_outbox_response_access(self, response: httpx.Response, outbox_id: str) -> None:
        if response.status_code == 403:
            raise _OutboxPermissionDenied(outbox_id)
        self._require_response_access(response)

    def _abort_invalidated_cycle(self, replica: ReplicaStore, outcome: SyncOutcome,
                                 access_revision: Optional[int],
                                 denied_outbox_id: Optional[str] = None) -> SyncOutcome:
        if replica.invalidate_access(expected_revision=access_revision, denied_outbox_id=denied_outbox_id, now=self._clock()):
            assert denied_outbox_id is not None
            outcome.outbox_conflicts.append(denied_outbox_id)
        if self._dispatch is not None:
            self._dispatch.suspend_execution()
        self._contexts.clear()
        outcome.updated_datasets.clear()
        outcome.unchanged_datasets.clear()
        outcome.received_jobs.clear()
        outcome.status = "partial"
        outcome.error = "sync_access_changed"
        return outcome

    async def _verify_credentials(self, http: httpx.AsyncClient, replica: ReplicaStore) -> tuple[dict[str, Any], int]:
        """각 자격의 서버 인증 주체를 확인하고 이후 요청도 그 컨텍스트에 결합한다."""
        self._contexts.clear()
        identity = None
        for token in (self._credentials.sync_read_token, self._credentials.job_receive_token,
                      self._credentials.proposal_submit_token, self._credentials.result_submit_token):
            if token is None or token in self._contexts:
                continue
            resp = await self._request_bounded(http, "GET", "/v1/personal-sync/identity", headers=self._auth_header(token))
            if self._is_revoked_response(resp):
                binding = resp.json().get("device_binding")
                known_binding = replica.registration_fingerprint()
                if identity is not None:
                    known_binding = body_fingerprint(list(identity))
                if not isinstance(binding, str) or (known_binding is not None and binding != known_binding):
                    raise SyncForbiddenError("Revocation does not belong to this device")
                raise DeviceRevokedError("Device access revoked")
            self._require_response_access(resp)
            if resp.status_code != 200:
                raise SyncForbiddenError("Device authorization unavailable")
            context = resp.json()
            if not isinstance(context, dict) or not isinstance(context.get("datasets"), dict):
                raise ReplicaIntegrityError("Invalid registration response")
            current = (context["tenant"], context["device_id"])
            if context.get("device_binding") != body_fingerprint(list(current)):
                raise SyncForbiddenError("Invalid device registration")
            if identity is not None and current != identity:
                raise SyncForbiddenError("Device credentials do not belong to the same device")
            if context["credential_generation"] != self._credentials.credential_generation:
                raise SyncForbiddenError("Device credential generation differs from local registration")
            identity = current
            self._contexts[token] = context
        if identity is None:
            raise SyncForbiddenError("No device credentials configured")
        read_context = self._contexts.get(self._credentials.sync_read_token or self._credentials.job_receive_token, {})
        scopes = read_context.get("datasets", {})
        if self._datasets is not None:
            scopes = {ds: fp for ds, fp in scopes.items() if ds in self._datasets}
        revision = replica.bind_identity(*identity, credential_generation=self._credentials.credential_generation, scopes=scopes)
        assert revision is not None
        if self._dispatch is not None:
            self._dispatch.attach_replica(replica)
            self._dispatch.bind_identity(*identity, credential_generation=self._credentials.credential_generation)
        return scopes, revision

    def _validated_pull(self, data: Any, token: Optional[str], expected: set[str]) -> tuple[str, dict[str, Any]]:
        if not isinstance(data, dict) or data.get("protocol_version") != PROTOCOL_VERSION:
            raise ReplicaIntegrityError("Invalid pull protocol envelope")
        if data.get("identity") != self._contexts.get(token):
            raise ReplicaIntegrityError("Pull identity changed")
        epoch = validate_epoch(data.get("epoch"))
        revision = data.get("epoch_revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ReplicaIntegrityError("Invalid epoch revision")
        datasets = data.get("datasets")
        if not isinstance(datasets, dict) or set(datasets) != expected:
            raise ReplicaIntegrityError("Pull did not include exactly the requested datasets")
        return epoch, datasets

    def _expires_at(self, now: datetime) -> str:
        return format_iso(now + timedelta(seconds=self._request_ttl_seconds))

    def _handle_revocation(self) -> SyncOutcome:
        self._revoked = True
        if self._dispatch is not None:
            self._dispatch.on_revocation(now=self._clock())
        if self._replica is not None:
            self._replica.wipe_on_revocation(remove_files=True)
        elif self._replica_path is not None:
            ReplicaStore(self._replica_path, clock=self._clock).wipe_on_revocation(remove_files=True)
        return SyncOutcome(status="revoked", error="device_revoked")

    @staticmethod
    def _is_revoked_response(resp: httpx.Response) -> bool:
        if resp.status_code != 403:
            return False
        try:
            body = resp.json()
        except (ValueError, RecursionError):
            return False
        return isinstance(body, dict) and body.get("code") == "device_revoked"

    async def sync_once(self) -> SyncOutcome:
        """Perform one outbound pull -> staged multi-page swap -> receipt -> outbox flush cycle."""
        async with self._cycle_lock:
            return await self._sync_once()

    async def _sync_once(self) -> SyncOutcome:
        if not self._enabled:
            return SyncOutcome(status="disabled")
        if self.revoked:
            return self._handle_revocation()

        replica = self._get_replica()
        if replica.is_revoked():
            self._revoked = True
            return SyncOutcome(status="revoked", error="device_revoked")

        now = self._clock()
        outcome = SyncOutcome(status="ok")
        if self._dispatch is not None:
            self._dispatch.suspend_execution()
        want_jobs = self._include_jobs and (
            self._credentials.job_receive_token is not None
            or (self._credentials.sync_read_token is not None and self._dispatch is not None)
        )
        pull_token = self._credentials.sync_read_token or self._credentials.job_receive_token
        separate_job_token = (
            want_jobs
            and self._credentials.job_receive_token is not None
            and self._credentials.job_receive_token != pull_token
        )

        client_kwargs: dict[str, Any] = {"base_url": self._base_url, "timeout": 30.0}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        access_revision = None

        try:
            async with httpx.AsyncClient(**client_kwargs) as http:
                scopes, access_revision = await self._verify_credentials(http, replica)
                if pull_token is None:
                    if await self._flush_outbox_http(http, replica, outcome, now=now, access_revision=access_revision):
                        return self._handle_revocation()
                    return outcome
                expected = set(scopes)
                if self._datasets is not None and expected != set(self._datasets):
                    # 권한이 줄면 허용된 데이터만 읽고 이전 자료는 제거한다.
                    outcome.status = "partial"
                    outcome.error = "dataset_access_changed"
                pull_req = PullRequest(
                    known_epoch=replica.current_epoch(),
                    known_generations=replica.known_generations(),
                    datasets=tuple(sorted(expected)),
                    page_size=self._page_size,
                    include_jobs=want_jobs and not separate_job_token,
                    include_first_pages=False,
                    response_byte_limit=self._max_response_body_bytes,
                )
                resp = await self._request_bounded(http, "POST",
                    "/v1/personal-sync/pull",
                    headers=self._auth_header(pull_token),
                    json=pull_req.to_dict(),
                )
                if self._is_revoked_response(resp):
                    return self._handle_revocation()
                self._require_response_access(resp)
                replica.require_access_revision(access_revision)
                if resp.status_code >= 400:
                    outcome.status = "offline"
                    outcome.error = f"pull_http_{resp.status_code}"
                    return outcome

                data = resp.json()
                epoch, datasets_map = self._validated_pull(data, pull_token, expected)
                replica.observe_epoch(epoch, data.get("epoch_revision"))
                replica.mark_sync_incomplete()
                epoch_changed = bool(data.get("epoch_changed")) or (
                    replica.current_epoch() is not None and replica.current_epoch() != epoch
                )
                outcome.epoch = epoch
                outcome.epoch_changed = epoch_changed

                if self._dispatch is not None:
                    if self._dispatch.active_epoch() != epoch:
                        self._dispatch.invalidate_old_epoch(epoch, now=now)
                    self._dispatch.suspend_execution()

                for ds_name, entry in datasets_map.items():
                    header = None
                    try:
                        replica.require_access_revision(access_revision)
                        if not isinstance(entry, dict) or not isinstance(entry.get("changed"), bool):
                            raise ReplicaIntegrityError("Invalid dataset envelope")
                        if not entry["changed"]:
                            prior = replica.dataset_state(ds_name)
                            keys = ("epoch", "generation", "snapshot_hash", "item_count")
                            if (entry.get("dataset") != ds_name or prior is None or entry.get("epoch") != epoch
                                    or any(prior.get(k) != entry.get(k) for k in keys)):
                                raise ReplicaIntegrityError("Unchanged dataset does not match committed replica")
                            replica.ensure_snapshot_receipt(
                                {key: entry[key] for key in ("dataset", "epoch", "generation", "snapshot_id", "snapshot_hash")},
                                credential_generation=self._credentials.credential_generation, now=now,
                                access_revision=access_revision,
                            )
                            outcome.unchanged_datasets.append(ds_name)
                            continue
                        header = SnapshotHeader.from_dict(entry["header"])
                        if (header.dataset != ds_name or header.epoch != epoch or header.page_size > MAX_PAGE_SIZE
                                or header.item_count > MAX_SNAPSHOT_ITEMS or header.page_count > MAX_SNAPSHOT_ITEMS):
                            raise ReplicaIntegrityError("Snapshot header does not match pull envelope")
                        replica.begin_staging(header, now=now, access_revision=access_revision)
                        for page_idx in range(header.page_count):
                            page_resp = await self._request_bounded(http, "GET",
                                f"/v1/personal-sync/snapshots/{header.snapshot_id}/pages/{page_idx}",
                                headers=self._auth_header(pull_token),
                            )
                            if self._is_revoked_response(page_resp):
                                replica.abort_staging(header.snapshot_id, access_revision=access_revision)
                                return self._handle_revocation()
                            self._require_response_access(page_resp)
                            replica.require_access_revision(access_revision)
                            if page_resp.status_code != 200:
                                raise ReplicaIntegrityError(f"Page fetch failed with HTTP {page_resp.status_code}")
                            page = SnapshotPage.from_dict(page_resp.json())
                            if page.page_index != page_idx:
                                raise ReplicaIntegrityError("Snapshot page index does not match request")
                            replica.stage_page(page, access_revision=access_revision)
                        replica.commit_staged_snapshot(header.snapshot_id, now=now,
                                                       receipt_generation=self._credentials.credential_generation,
                                                       access_revision=access_revision)
                        outcome.updated_datasets.append(ds_name)
                    except ReplicaAccessChangedError:
                        raise
                    except Exception as exc:  # noqa: BLE001 — abort staging & preserve prior replica
                        if header is not None:
                            replica.abort_staging(header.snapshot_id, access_revision=access_revision)
                        outcome.failed_datasets[ds_name] = type(exc).__name__
                        outcome.status = "partial"

                raw_jobs = list(data.get("pending_jobs") or [])
                if separate_job_token:
                    job_pull = PullRequest(
                        known_epoch=epoch,
                        known_generations={},
                        datasets=(),
                        page_size=self._page_size,
                        include_jobs=True,
                        include_first_pages=False,
                        response_byte_limit=self._max_response_body_bytes,
                    )
                    replica.require_access_revision(access_revision)
                    job_resp = await self._request_bounded(http, "POST",
                        "/v1/personal-sync/pull",
                        headers=self._auth_header(self._credentials.job_receive_token),
                        json=job_pull.to_dict(),
                    )
                    if self._is_revoked_response(job_resp):
                        return self._handle_revocation()
                    self._require_response_access(job_resp)
                    replica.require_access_revision(access_revision)
                    if job_resp.status_code != 200:
                        outcome.status = "partial"
                        outcome.error = "job_pull_failed"
                        raw_jobs = []
                    else:
                        job_data = job_resp.json()
                        job_epoch, _ = self._validated_pull(job_data, self._credentials.job_receive_token, set())
                        if job_epoch != epoch:
                            replica.observe_epoch(job_epoch, job_data.get("epoch_revision"))
                            if self._dispatch is not None:
                                self._dispatch.invalidate_old_epoch(job_epoch, now=now)
                                self._dispatch.suspend_execution()
                            outcome.status = "partial"
                            outcome.error = "job_epoch_changed"
                            return outcome
                        if job_data.get("epoch_revision") != data.get("epoch_revision"):
                            raise ReplicaIntegrityError("Job pull epoch revision differs")
                        raw_jobs = list(job_data.get("pending_jobs") or [])

                job_acks: list[dict[str, Any]] = []
                if raw_jobs and self._dispatch is not None and self._dispatch.enabled:
                    for raw_job in raw_jobs:
                        replica.require_access_revision(access_revision)
                        try:
                            job = DispatchJob.from_dict(raw_job)
                            if (job.tenant, job.device_id) != (data["identity"]["tenant"], data["identity"]["device_id"]):
                                raise ReplicaIntegrityError("Job does not belong to authenticated device")
                            self._dispatch.receive_job(job, current_epoch=epoch, now=now, verified=False)
                            outcome.received_jobs.append(job.job_id)
                            job_acks.append({
                                "job_id": job.job_id,
                                "attempt_id": job.attempt_id,
                                "epoch": job.epoch,
                            })
                        except Exception:  # noqa: BLE001 — invalid/conflicting job is not acked
                            outcome.status = "partial"
                            outcome.error = "job_validation_failed"
                            continue

                for ack in job_acks:
                    rec = ReceiptSubmission(
                        request_id=f"rcpt_{uuid.uuid4().hex}", expires_at=self._expires_at(now),
                        job_acks=(ack,),
                    )
                    replica.enqueue_receipt(rec, use_job_token=separate_job_token or not self._credentials.sync_read_token,
                                            credential_generation=self._credentials.credential_generation, now=now,
                                            access_revision=access_revision)

                revoked_during_flush = await self._flush_outbox_http(http, replica, outcome, now=now, access_revision=access_revision)
                if revoked_during_flush:
                    return self._handle_revocation()
                if outcome.status == "ok" and not outcome.failed_datasets:
                    replica.mark_sync_complete(epoch=epoch, unchanged_datasets=outcome.unchanged_datasets,
                                               expected_datasets=tuple(expected), now=now, access_revision=access_revision)
                    if self._dispatch is not None and want_jobs:
                        self._dispatch.record_verified_epoch(epoch)

        except DeviceRevokedError:
            return self._handle_revocation()
        except _OutboxPermissionDenied as exc:
            return self._abort_invalidated_cycle(replica, outcome, access_revision, exc.outbox_id)
        except ReplicaAccessChangedError:
            return self._abort_invalidated_cycle(replica, outcome, access_revision)
        except (SyncError, KeyError, TypeError, ValueError, OverflowError, RecursionError, AttributeError):
            replica.mark_sync_incomplete()
            outcome.status = "partial"
            outcome.error = "invalid_sync_response"
        except httpx.HTTPError as exc:
            outcome.status = "offline"
            outcome.error = f"transport_error: {type(exc).__name__}"
        return outcome

    async def flush_outbox(self) -> SyncOutcome:
        """Flush pending durable outbox entries without running a full snapshot pull."""
        async with self._cycle_lock:
            return await self._flush_outbox()

    async def _flush_outbox(self) -> SyncOutcome:
        if not self._enabled:
            return SyncOutcome(status="disabled")
        if self.revoked:
            return self._handle_revocation()
        replica = self._get_replica()
        if replica.is_revoked():
            self._revoked = True
            return SyncOutcome(status="revoked", error="device_revoked")

        now = self._clock()
        outcome = SyncOutcome(status="ok", epoch=replica.current_epoch())
        client_kwargs: dict[str, Any] = {"base_url": self._base_url, "timeout": 30.0}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        access_revision = None
        try:
            async with httpx.AsyncClient(**client_kwargs) as http:
                _, access_revision = await self._verify_credentials(http, replica)
                revoked = await self._flush_outbox_http(http, replica, outcome, now=now, access_revision=access_revision)
                if revoked:
                    return self._handle_revocation()
        except DeviceRevokedError:
            return self._handle_revocation()
        except _OutboxPermissionDenied as exc:
            return self._abort_invalidated_cycle(replica, outcome, access_revision, exc.outbox_id)
        except ReplicaAccessChangedError:
            return self._abort_invalidated_cycle(replica, outcome, access_revision)
        except (SyncError, KeyError, TypeError, ValueError, OverflowError, RecursionError, AttributeError):
            replica.mark_sync_incomplete()
            outcome.status = "partial"
            outcome.error = "invalid_sync_response"
        except httpx.HTTPError as exc:
            outcome.status = "offline"
            outcome.error = f"transport_error: {type(exc).__name__}"
        return outcome

    async def _flush_outbox_http(
        self,
        http: httpx.AsyncClient,
        replica: ReplicaStore,
        outcome: SyncOutcome,
        *,
        now: datetime,
        access_revision: int,
    ) -> bool:
        """Flush pending outbox using each entry's original persisted `expires_at`."""
        for entry in replica.pending_outbox():
            replica.require_access_revision(access_revision)
            outbox_id = entry["outbox_id"]
            persisted_exp = entry["expires_at"]
            exp_dt = parse_iso(persisted_exp, field_name="expires_at")
            if exp_dt <= now - timedelta(seconds=MAX_CLOCK_SKEW_SECONDS):
                replica.mark_outbox_expired(outbox_id, now=now)
                outcome.outbox_expired.append(outbox_id)
                if entry["entry_type"] == "receipt":
                    outcome.status = "partial"
                continue

            if entry["credential_generation"] != self._credentials.credential_generation:
                replica.mark_outbox_conflict(outbox_id, {"detail": "credential_generation_changed"}, now=now)
                outcome.outbox_conflicts.append(outbox_id)
                if entry["entry_type"] == "receipt":
                    outcome.status = "partial"
                continue

            if entry["entry_type"] == "receipt":
                token = (self._credentials.job_receive_token if entry["kind"] == "jobs"
                         else self._credentials.sync_read_token or self._credentials.job_receive_token)
                if not token:
                    outcome.status = "partial"
                    outcome.outbox_pending.append(outbox_id)
                    continue
                try:
                    resp = await self._request_outbox(http, "/v1/personal-sync/receipt", outbox_id=outbox_id, headers=self._auth_header(token),
                                           json=entry["payload"])
                except httpx.HTTPError:
                    outcome.status = "partial"
                    outcome.outbox_pending.append(outbox_id)
                    continue
                if self._is_revoked_response(resp):
                    return True
                self._require_outbox_response_access(resp, outbox_id)
                replica.require_access_revision(access_revision)
                if resp.status_code == 200:
                    response = resp.json()
                    expected_snapshots = {row["dataset"] for row in entry["payload"].get("snapshot_receipts", [])}
                    expected_jobs = {(row["job_id"], row["attempt_id"]) for row in entry["payload"].get("job_acks", [])}
                    if (response.get("request_id") != entry["request_id"]
                            or set(response.get("acked_snapshots", [])) != expected_snapshots
                            or {(row["job_id"], row["attempt_id"]) for row in response.get("acked_jobs", [])} != expected_jobs):
                        outcome.status = "partial"
                        outcome.outbox_pending.append(outbox_id)
                        continue
                    replica.mark_outbox_sent(outbox_id, response, now=now)
                elif resp.status_code in (400, 403, 404, 409):
                    outcome.status = "partial"
                    replica.mark_outbox_conflict(outbox_id, {"detail": f"receipt_http_{resp.status_code}"}, now=now)
                    outcome.outbox_conflicts.append(outbox_id)
                else:
                    outcome.status = "partial"
                    replica.record_outbox_retryable_error(outbox_id, f"http_{resp.status_code}", now=now)
                    outcome.outbox_pending.append(outbox_id)
                continue

            if entry["entry_type"] == "proposal":
                token = self._credentials.proposal_submit_token
                if not token:
                    outcome.outbox_pending.append(outbox_id)
                    continue
                req = ProposalRequest(
                    request_id=entry["request_id"],
                    expires_at=persisted_exp,
                    kind=entry["kind"],
                    payload=entry["payload"],
                )
                try:
                    resp = await self._request_outbox(http,
                        "/v1/personal-sync/submit",
                        outbox_id=outbox_id,
                        headers=self._auth_header(token),
                        json=req.to_dict(),
                    )
                except httpx.HTTPError as exc:
                    replica.record_outbox_retryable_error(outbox_id, type(exc).__name__, now=now)
                    outcome.outbox_pending.append(outbox_id)
                    continue
                if self._is_revoked_response(resp):
                    return True
                self._require_outbox_response_access(resp, outbox_id)
                replica.require_access_revision(access_revision)
                if resp.status_code == 200:
                    replica.mark_outbox_sent(outbox_id, resp.json(), now=now)
                    outcome.outbox_sent.append(outbox_id)
                elif resp.status_code == 409:
                    body = resp.json()
                    if body.get("code") == "request_expired":
                        replica.mark_outbox_expired(outbox_id, now=now)
                        outcome.outbox_expired.append(outbox_id)
                    else:
                        replica.mark_outbox_conflict(outbox_id, body, now=now)
                        outcome.outbox_conflicts.append(outbox_id)
                else:
                    replica.record_outbox_retryable_error(outbox_id, f"http_{resp.status_code}", now=now)
                    outcome.outbox_pending.append(outbox_id)

            elif entry["entry_type"] == "dispatch_result":
                token = self._credentials.result_submit_token
                if not token:
                    outcome.outbox_pending.append(outbox_id)
                    continue
                p = entry["payload"]
                sub = DispatchResultSubmission(
                    request_id=entry["request_id"],
                    expires_at=persisted_exp,
                    job_id=p["job_id"],
                    attempt_id=p["attempt_id"],
                    epoch=p["epoch"],
                    outcome=p["outcome"],
                    summary=p.get("summary") or "",
                    local_run_id=p.get("local_run_id"),
                    error_code=p.get("error_code"),
                )
                try:
                    resp = await self._request_outbox(http,
                        "/v1/personal-sync/dispatch/results",
                        outbox_id=outbox_id,
                        headers=self._auth_header(token),
                        json=sub.to_dict(),
                    )
                except httpx.HTTPError as exc:
                    replica.record_outbox_retryable_error(outbox_id, type(exc).__name__, now=now)
                    outcome.outbox_pending.append(outbox_id)
                    continue
                if self._is_revoked_response(resp):
                    return True
                self._require_outbox_response_access(resp, outbox_id)
                replica.require_access_revision(access_revision)
                if resp.status_code == 200:
                    replica.mark_outbox_sent(outbox_id, resp.json(), now=now)
                    outcome.outbox_sent.append(outbox_id)
                elif resp.status_code == 409:
                    body = resp.json()
                    if body.get("code") == "request_expired":
                        replica.mark_outbox_expired(outbox_id, now=now)
                        outcome.outbox_expired.append(outbox_id)
                    else:
                        replica.mark_outbox_conflict(outbox_id, body, now=now)
                        outcome.outbox_conflicts.append(outbox_id)
                else:
                    replica.record_outbox_retryable_error(outbox_id, f"http_{resp.status_code}", now=now)
                    outcome.outbox_pending.append(outbox_id)
        return False

    async def poll_loop(
        self,
        *,
        stop_event: asyncio.Event,
        reconnect_event: Optional[asyncio.Event] = None,
        interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        on_cycle: Optional[Callable[[SyncOutcome], None]] = None,
    ) -> None:
        """Periodic outbound pull loop with immediate wakeup on reconnect signal."""
        if not self._enabled:
            return
        while not stop_event.is_set() and not self.revoked:
            result = await self.sync_once()
            if on_cycle is not None:
                on_cycle(result)
            if self.revoked or stop_event.is_set():
                break
            waiters = [asyncio.create_task(stop_event.wait())]
            if reconnect_event is not None:
                waiters.append(asyncio.create_task(reconnect_event.wait()))
            try:
                _done, pending = await asyncio.wait(
                    waiters,
                    timeout=interval_seconds,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                if reconnect_event is not None and reconnect_event.is_set():
                    reconnect_event.clear()
            except asyncio.CancelledError:
                for task in waiters:
                    task.cancel()
                raise
