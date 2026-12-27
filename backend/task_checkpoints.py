"""단계별 상시 체크포인트 저장소(Persistent Agent v2 Phase 4 · Cross-Assistant Handoff).

Task · 실행 진행 중 각 단계마다 구조화된 체크포인트(완료 항목, 현재 상태·산출물, 결정 사항,
남은 단계, 블로커, 미해결 질문, 시각, 행위자/모델)를 영속 기록·조회한다.

- **파일 정본(D114).** `<NABLA_ROOT>/inbox/task-checkpoints/<scope>/<key>.json` 에 원자적으로 저장하며
  별도 DB 마이그레이션 없이 동작한다.
- **계보 정규화 및 fail-closed 권한 검증.** 위임 Task(`task_<32hex>`)는 root Task ID 로 정규화해
  후속·인계 사슬 전체가 하나의 연속 체크포인트 타임라인을 공유한다. 연결/에이전트 호출자는
  Phase 2 `task_access.evaluate_task_access` 및 D550 테넌트 격리를 반드시 통과해야 한다.
- **runs/ 불변식 5 준수.** `runs/` 파일은 절대 수정하지 않으며, 필요 시 읽기 전용 보조 투영으로만 참조한다.

이 모듈은 코어(OSS)이며 FastAPI · MCP · Pro 모듈을 최상위에서 import 하지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from backend import atomic_io, filelock, safepath, storage, tasks, text_clean

SCHEMA = 1
STEP_MAX = 200
STATE_MAX = 4000
ITEM_MAX = 1000
ITEMS_MAX = 50
DECISIONS_MAX = 30
BLOCKERS_MAX = 30
QUESTIONS_MAX = 30
ARTIFACTS_MAX = 20
ARTIFACT_TITLE_MAX = 200
MODEL_MAX = 120
CHECKPOINTS_MAX = 200
LIST_DEFAULT = 20
LIST_MAX = 100

_CHECKPOINT_ID = re.compile(r"^chk_[0-9a-f]{32}$")
_REF_RE = re.compile(
    r"^(?:task_[0-9a-f]{32}|chat-[A-Za-z0-9][A-Za-z0-9_.-]{0,127}|run-[A-Za-z0-9][A-Za-z0-9_-]{0,63}|hpk_[0-9a-f]{32})$"
)
_ACTOR_KINDS = frozenset({"human", "personal_agent", "agent", "connection", "system"})
_CHECKPOINT_FIELDS = frozenset({
    "step", "completed", "current_state", "artifacts", "decisions",
    "remaining", "blockers", "open_questions", "actor", "model", "run_id", "request_id",
})


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def valid_ref(value: Any) -> bool:
    return isinstance(value, str) and bool(_REF_RE.fullmatch(value))


def _scope_segment(tenant: Optional[str]) -> str:
    if tenant is None:
        return "local"
    if not tasks.valid_tenant(tenant):
        raise tasks.Forbidden("This connection's tenant is malformed. Fix the connection in Nabla")
    return "tenant-" + tenant


def _scope_dir(tenant: Optional[str]) -> Path:
    base = tasks.inbox_dir() / "task-checkpoints"
    folder = safepath.child(base, _scope_segment(tenant))
    if folder is None:
        raise tasks.Forbidden("This connection's tenant is malformed. Fix the connection in Nabla")
    return folder


def _file_key(ref: str, root_id: Optional[str]) -> str:
    if root_id and tasks.task_path(root_id) is not None:
        return root_id
    return "ref_" + hashlib.sha256(ref.encode("utf-8")).hexdigest()[:32]


def _store_path(tenant: Optional[str], key: str) -> Path:
    folder = _scope_dir(tenant)
    path = safepath.child(folder, key, ".json")
    if path is None:
        raise tasks.Invalid("ref is not valid")
    return path


@contextmanager
def _lock(tenant: Optional[str]) -> Iterator[None]:
    folder = _scope_dir(tenant)
    folder.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(folder / ".lock"):
        yield


def _clean_text(value: Any, *, field: str, limit: int, required: bool = True, redact_text: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise tasks.Invalid(f"{field} must be text")
    text, _ = text_clean.strip(value)
    text = text.strip()
    if not text:
        if required:
            raise tasks.Invalid(f"{field} must not be empty")
        return ""
    if len(text) > limit:
        raise tasks.Invalid(f"{field} must be at most {limit} characters")
    if redact_text:
        from backend import redact

        return redact.audit_text(text, data_root=storage.root())
    return text


def _clean_list(value: Any, *, field: str, max_items: int, max_len: int = ITEM_MAX, redact_text: bool = True) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > max_items:
        raise tasks.Invalid(f"{field} must be a list of at most {max_items} text items")
    return [_clean_text(item, field=field, limit=max_len, required=True, redact_text=redact_text) for item in value]


def _clean_artifacts(value: Any, *, redact_text: bool = True) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > ARTIFACTS_MAX:
        raise tasks.Invalid(f"artifacts must be a list of at most {ARTIFACTS_MAX} items")
    from backend import handoff_packs

    out: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, str):
            title = _clean_text(item, field="artifacts", limit=ARTIFACT_TITLE_MAX, redact_text=redact_text)
            out.append({"title": title})
            continue
        if not isinstance(item, dict) or set(item) - {"title", "url", "kind", "ref"}:
            raise tasks.Invalid("Each artifact holds title and optional url, kind or ref")
        entry: dict[str, Any] = {}
        if item.get("url") not in (None, ""):
            clean_url, was_redacted = handoff_packs._validate_public_https_url(item["url"])
            entry["url"] = clean_url
            if was_redacted:
                entry["redacted"] = True
        if item.get("title") not in (None, ""):
            entry["title"] = _clean_text(item["title"], field="artifacts.title", limit=ARTIFACT_TITLE_MAX, redact_text=redact_text)
        if item.get("kind") not in (None, ""):
            entry["kind"] = _clean_text(item["kind"], field="artifacts.kind", limit=40, redact_text=redact_text)
        if item.get("ref") not in (None, ""):
            entry["ref"] = _clean_text(item["ref"], field="artifacts.ref", limit=ARTIFACT_TITLE_MAX, redact_text=redact_text)
        if not entry.get("title") and not entry.get("url") and not entry.get("ref"):
            raise tasks.Invalid("Each artifact must include a title, url or ref")
        out.append(entry)
    return out


def _authoritative_actor(caller: Any, default_actor: dict[str, Any]) -> dict[str, Any]:
    """인증된 `caller` 로부터 위조 불가능한 기본 행위자(kind, id)를 도출한다."""
    if caller is None or getattr(caller, "is_owner", False):
        return dict(default_actor)
    owner_agent = getattr(caller, "owner_agent_id", None)
    if isinstance(owner_agent, str) and ":" in owner_agent:
        prefix, ident = owner_agent.split(":", 1)
        if prefix == "personal" and ident:
            return {"kind": "personal_agent", "id": ident}
        if prefix == "roster" and ident:
            return {"kind": "agent", "id": ident}
    conn_id = getattr(caller, "connection", None)
    if isinstance(conn_id, str) and conn_id:
        return {"kind": "connection", "id": conn_id}
    agent_id = getattr(caller, "agent_id", None)
    if isinstance(agent_id, str) and agent_id:
        return {"kind": "agent", "id": agent_id}
    return dict(default_actor)


def _actor_identity(actor: Any) -> Optional[tuple[str, str]]:
    """멱등 비교용 정규 행위자 키 `(kind, id)` — 표시 이름(`name`) 변화와 무관하게 안정적이다."""
    if not isinstance(actor, dict):
        return None
    kind = actor.get("kind")
    ident = actor.get("id")
    if isinstance(kind, str) and kind and isinstance(ident, str) and ident:
        return (kind, ident)
    return None


def _clean_actor(value: Any, *, caller: Any = None, default_actor: dict[str, Any]) -> dict[str, Any]:
    auth_actor = _authoritative_actor(caller, default_actor)
    if value is None:
        return auth_actor
    if not isinstance(value, dict) or set(value) - {"kind", "id", "name"}:
        raise tasks.Invalid("actor must be an object with kind, id and optional name")
    kind = value.get("kind")
    ident = value.get("id")
    if kind not in _ACTOR_KINDS or not isinstance(ident, str) or not ident.strip() or len(ident.strip()) > 80:
        raise tasks.Invalid("actor must have a valid kind and id")
    clean_id = ident.strip()
    # 비소유자 호출자는 인증된 자기 행위자 `(kind, id)` 를 다른 행위자로 덮어쓸 수 없다.
    if caller is not None and not getattr(caller, "is_owner", False):
        if (kind, clean_id) != (auth_actor["kind"], auth_actor["id"]):
            raise tasks.Forbidden("actor does not match the authenticated caller")
    out: dict[str, Any] = {"kind": kind, "id": clean_id}
    if value.get("name") not in (None, ""):
        out["name"] = _clean_text(value["name"], field="actor.name", limit=120, redact_text=False)
    return out


def _valid_stored_entry(c: Any) -> bool:
    return (
        isinstance(c, dict)
        and bool(_CHECKPOINT_ID.fullmatch(str(c.get("checkpoint_id") or "")))
        and isinstance(c.get("current_state"), str)
    )


def _read_store(path: Path, *, strict: bool = True) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        if strict:
            raise tasks.StartRefused(503, "Checkpoint store could not be read safely") from None
        return []
    if not isinstance(doc, dict) or not isinstance(doc.get("checkpoints"), list):
        if strict:
            raise tasks.StartRefused(503, "Checkpoint store is malformed and cannot be overwritten safely")
        return []
    entries: list[dict[str, Any]] = []
    for c in doc["checkpoints"]:
        if not _valid_stored_entry(c):
            if strict:
                raise tasks.StartRefused(503, "Checkpoint store contains a malformed entry and cannot be overwritten safely")
            continue
        entries.append(c)
    return entries


def _write_store(path: Path, ref: str, root_id: Optional[str], checkpoints: list[dict[str, Any]]) -> None:
    atomic_io.write_json(path, {
        "schema": SCHEMA,
        "ref": ref,
        "root_task_id": root_id,
        "checkpoints": checkpoints[-CHECKPOINTS_MAX:],
    })


def _visible_to_connection(entry: dict[str, Any], conn_id: Optional[str]) -> bool:
    """비위임 참조(`chat-*`, `run-*`, `hpk_*`)에서 owner 전용 항목과 특정 수신자 지정 항목을 fail-closed 격리한다."""
    if entry.get("owner_only"):
        return False
    to = entry.get("to")
    if to:
        if not conn_id:
            return False
        return to == conn_id or entry.get("from_connection") == conn_id
    if not entry.get("from_connection") and not entry.get("shared_broadcast"):
        return False
    return True


def _resolve_task_scope(ref: str, *, caller: Any = None, require_write: bool = False) -> tuple[Optional[str], Optional[str]]:
    """ref → (root_task_id, tenant). 위임 Task 면 계보 · 테넌트 · 참여자 권한을, `hpk_*` 면 수신 범위를 fail-closed 검증한다."""
    from backend.memory import task_access

    if not task_access.is_delegated_task(ref):
        tenant = None
        if caller is not None and not caller.is_owner:
            owner_id = caller.owner_id
            if isinstance(owner_id, str) and owner_id.startswith("tenant:"):
                tenant = owner_id[len("tenant:"):]
            if ref.startswith("hpk_"):
                from backend import handoff_packs

                conn_id = getattr(caller, "connection", None)
                conn = tasks.get_connection(conn_id) if isinstance(conn_id, str) and conn_id else None
                if conn is None or conn.get("revoked_at"):
                    raise tasks.Forbidden("This caller cannot access checkpoints for this handoff")
                # 해당 연결이 실제로 볼 수 있는 인계 팩인지(테넌트 + 수신자 경계) fail-closed 확인한다.
                folder = handoff_packs._scope_dir(conn)
                pack_path = handoff_packs._pack_path(folder, ref)
                if pack_path is None or not pack_path.is_file():
                    raise tasks.Forbidden("This caller cannot access checkpoints for this handoff")
                doc = handoff_packs._DEFAULT_PROVIDER._read(pack_path)
                if not handoff_packs._valid_pack(doc, ref) or not handoff_packs._visible(doc, conn):
                    raise tasks.Forbidden("This caller cannot access checkpoints for this handoff")
        return None, tenant

    perms = task_access.task_permissions(ref)
    if perms is None or perms.tenant_invalid:
        raise tasks.NotFound("Task not found")

    if caller is not None:
        decision = task_access.evaluate_task_access(ref, caller)
        if require_write:
            if not decision.can_write:
                raise tasks.Forbidden("This caller cannot record checkpoints for this task")
        elif not decision.can_read:
            raise tasks.Forbidden("This caller cannot read checkpoints for this task")

    tenant: Optional[str] = None
    if isinstance(perms.owner_id, str) and perms.owner_id.startswith("tenant:"):
        tenant = perms.owner_id[len("tenant:"):]
    return perms.root_id, tenant


def caller_for_connection(conn: dict[str, Any]):
    """연결 문서 → Phase 2 `Caller` (테넌트 · 개인 에이전트 신원 · 요청 과제 바인딩)."""
    from backend import reports
    from backend.memory.models import Caller, normalize_agent_ref

    owner = tasks.connection_memory_owner(conn)
    agent = reports.agent_for_connection(conn["id"]) if conn.get("kind") == "personal" else None
    owner_agent = normalize_agent_ref((agent or {}).get("id"), kind="personal")
    return Caller(
        kind="agent",
        owner_id=owner,
        agent_id=(agent or {}).get("id") or conn["id"],
        owner_agent_id=owner_agent,
        connection=conn["id"],
        task_ids=frozenset(),
        session_id=f"connection:{conn['id']}",
    )


def _fingerprint(payload: dict[str, Any]) -> str:
    core = {
        k: payload[k]
        for k in ("step", "completed", "current_state", "artifacts", "decisions", "remaining", "blockers", "open_questions", "model", "run_id")
    }
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]


def prepare_checkpoint(
    ref: Any,
    body: Any,
    *,
    caller: Any = None,
    default_actor: Optional[dict[str, Any]] = None,
    redact_text: bool = True,
    from_connection: Optional[str] = None,
    to: Optional[str] = None,
    owner_only: Optional[bool] = None,
    shared_broadcast: bool = False,
    engine_key: Optional[str] = None,
) -> dict[str, Any]:
    """체크포인트 입력 · 권한 · 저장 경로를 디스크 쓰기 전에 모두 검증·정규화한다."""
    if not valid_ref(ref):
        raise tasks.Invalid("ref must be a valid task, chat, run or handoff ID")
    if not isinstance(body, dict):
        raise tasks.Invalid("checkpoint must be a JSON object")
    if set(body) - _CHECKPOINT_FIELDS:
        raise tasks.Invalid("Unexpected fields in checkpoint")

    root_id, tenant = _resolve_task_scope(ref, caller=caller, require_write=True)
    fallback_actor = default_actor or {"kind": "human", "id": "owner"}

    step = _clean_text(body.get("step"), field="step", limit=STEP_MAX, required=False, redact_text=redact_text) or None
    current_state = _clean_text(body.get("current_state"), field="current_state", limit=STATE_MAX, required=True, redact_text=redact_text)
    completed = _clean_list(body.get("completed"), field="completed", max_items=ITEMS_MAX, redact_text=redact_text)
    remaining = _clean_list(body.get("remaining"), field="remaining", max_items=ITEMS_MAX, redact_text=redact_text)
    decisions = _clean_list(body.get("decisions"), field="decisions", max_items=DECISIONS_MAX, redact_text=redact_text)
    blockers = _clean_list(body.get("blockers"), field="blockers", max_items=BLOCKERS_MAX, redact_text=redact_text)
    open_questions = _clean_list(body.get("open_questions"), field="open_questions", max_items=QUESTIONS_MAX, redact_text=redact_text)
    artifacts = _clean_artifacts(body.get("artifacts"), redact_text=redact_text)
    actor = _clean_actor(body.get("actor"), caller=caller, default_actor=fallback_actor)
    model = _clean_text(body.get("model"), field="model", limit=MODEL_MAX, required=False, redact_text=False) or None
    run_id = body.get("run_id")
    if run_id is not None:
        if not isinstance(run_id, str) or not storage.valid_run_id(run_id):
            raise tasks.Invalid("run_id must be a valid run ID")
    request_id = body.get("request_id")
    if request_id is not None:
        if not isinstance(request_id, str) or not tasks._REQUEST_ID.fullmatch(request_id):
            raise tasks.Invalid("request_id must be 1-128 letters, digits, hyphens or underscores")

    normalized = {
        "step": step,
        "completed": completed,
        "current_state": current_state,
        "artifacts": artifacts,
        "decisions": decisions,
        "remaining": remaining,
        "blockers": blockers,
        "open_questions": open_questions,
        "model": model,
        "run_id": run_id,
    }
    fp = _fingerprint(normalized)
    key = _file_key(ref, root_id)
    path = _store_path(tenant, key)
    if owner_only is None:
        owner_only = bool(
            root_id is None
            and (caller is None or getattr(caller, "is_owner", False))
            and not to
            and not from_connection
            and not shared_broadcast
        )
    return {
        "checkpoint_id": "chk_" + uuid.uuid4().hex,
        "ref": ref,
        "root_id": root_id,
        "tenant": tenant,
        "path": path,
        "normalized": normalized,
        "actor": actor,
        "request_id": request_id,
        "fingerprint": fp,
        "from_connection": from_connection,
        "to": to,
        "owner_only": bool(owner_only),
        "shared_broadcast": bool(shared_broadcast),
        "engine_key": engine_key,
    }


def commit_prepared_checkpoint(prepared: dict[str, Any], *, now: Optional[datetime] = None) -> tuple[dict[str, Any], bool]:
    """`prepare_checkpoint` 로 검증된 체크포인트를 원자적으로 기록한다. `(checkpoint, created)` 반환."""
    ref = prepared["ref"]
    root_id = prepared["root_id"]
    tenant = prepared["tenant"]
    path = prepared["path"]
    normalized = prepared["normalized"]
    actor = prepared["actor"]
    actor_id = _actor_identity(actor)
    request_id = prepared["request_id"]
    fp = prepared["fingerprint"]

    with _lock(tenant):
        moment = now if now is not None else _now_dt()
        existing = _read_store(path, strict=True)
        if request_id is not None:
            for prev in reversed(existing):
                if prev.get("request_id") == request_id and _actor_identity(prev.get("actor")) == actor_id:
                    if prev.get("fingerprint") != fp:
                        raise tasks.Conflict("This request_id was already used for a different checkpoint")
                    return _public_checkpoint(prev), False
        seq = (existing[-1].get("seq", len(existing)) + 1) if existing else 1
        entry: dict[str, Any] = {
            "checkpoint_id": prepared.get("checkpoint_id") or ("chk_" + uuid.uuid4().hex),
            "seq": seq,
            "ref": ref,
            "root_task_id": root_id,
            **normalized,
            "actor": actor,
            "at": _iso(moment),
            "request_id": request_id,
            "fingerprint": fp,
        }
        if prepared.get("from_connection"):
            entry["from_connection"] = prepared["from_connection"]
        if prepared.get("to"):
            entry["to"] = prepared["to"]
        if prepared.get("owner_only"):
            entry["owner_only"] = True
        if prepared.get("shared_broadcast"):
            entry["shared_broadcast"] = True
        if prepared.get("engine_key"):
            entry["engine_key"] = prepared["engine_key"]
        existing.append(entry)
        _write_store(path, ref, root_id, existing)

    from backend import audit

    audit.record(
        "handoff.checkpoint_recorded",
        "Task step checkpoint recorded",
        data_root=storage.root(),
        detail={
            "checkpoint_id": entry["checkpoint_id"],
            "ref": root_id or ref,
            "seq": seq,
            "step": normalized["step"],
            "actor": actor,
            "model": normalized["model"],
        },
    )
    return _public_checkpoint(entry), True


def record_checkpoint(
    ref: Any,
    body: Any,
    *,
    caller: Any = None,
    default_actor: Optional[dict[str, Any]] = None,
    now: Optional[datetime] = None,
    redact_text: bool = True,
    from_connection: Optional[str] = None,
    to: Optional[str] = None,
    owner_only: Optional[bool] = None,
    shared_broadcast: bool = False,
    engine_key: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    """단계별 체크포인트 하나를 원자적으로 기록한다. `(checkpoint, created)` 반환.

    같은 `(actor.kind, actor.id, request_id)` 재시도는 지문이 같으면 기존 체크포인트를 반환하고, 다르면 409 Conflict 다.
    """
    prepared = prepare_checkpoint(
        ref,
        body,
        caller=caller,
        default_actor=default_actor,
        redact_text=redact_text,
        from_connection=from_connection,
        to=to,
        owner_only=owner_only,
        shared_broadcast=shared_broadcast,
        engine_key=engine_key,
    )
    return commit_prepared_checkpoint(prepared, now=now)


def record_run_step_checkpoint(
    task_id: str,
    *,
    run_id: str,
    event: dict[str, Any],
    structure: Optional[dict[str, Any]] = None,
    now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """Task 에 연결된 실행의 `node_end` 마다 자동으로 단계별 체크포인트를 남긴다(`runs/` 는 건드리지 않는다)."""
    from backend.memory import task_access
    from backend.memory.models import Caller

    if not task_access.is_delegated_task(task_id) or not storage.valid_run_id(run_id):
        return None
    if not isinstance(event, dict):
        return None
    node = str(event.get("node") or "step").strip()[:STEP_MAX] or "step"
    status = str(event.get("status") or "ok").strip()
    iteration = event.get("iteration")
    it_tag = str(iteration) if isinstance(iteration, int) and iteration >= 0 else "0"
    preview = " ".join(str(event.get("output_preview") or "").split())[:600]
    reason = str(event.get("reason") or event.get("error") or "").strip()[:300]
    model = event.get("model_label") or event.get("model")
    model_str = str(model).strip()[:MODEL_MAX] if isinstance(model, str) and model.strip() else None

    state_parts = [f"Step {node} ended with status {status}"]
    if reason:
        state_parts.append(f"({reason})")
    if preview:
        state_parts.append(f": {preview}")
    current_state = " ".join(state_parts)[:STATE_MAX]

    completed = [f"Completed step {node}"] if status == "ok" else []
    blockers = [f"Step {node} ended with status {status}" + (f": {reason}" if reason else "")] if status != "ok" else []

    remaining: list[str] = []
    if isinstance(structure, dict):
        graph = structure.get("graph") if isinstance(structure.get("graph"), dict) else {}
        edges = graph.get("edges") if isinstance(graph.get("edges"), list) else []
        downstream = [str(e.get("to")) for e in edges if isinstance(e, dict) and e.get("from") == node and isinstance(e.get("to"), str)]
        for nxt in downstream[:10]:
            remaining.append(f"Run downstream step {nxt}")
    if status != "ok" and not remaining:
        remaining.append(f"Resume from step {node}")

    artifacts: list[dict[str, Any]] = []
    changed = event.get("changed_files")
    if isinstance(changed, list):
        for rel in changed[:ARTIFACTS_MAX]:
            if isinstance(rel, str) and rel.strip():
                artifacts.append({"title": rel.strip()[:ARTIFACT_TITLE_MAX], "kind": "file"})

    actor: dict[str, Any] = {"kind": "system", "id": "runner"}
    if isinstance(structure, dict):
        graph = structure.get("graph") if isinstance(structure.get("graph"), dict) else {}
        for nd in graph.get("nodes") or []:
            if isinstance(nd, dict) and nd.get("id") == node:
                aid = nd.get("agent_ref") or nd.get("agent_id")
                if isinstance(aid, str) and aid.strip():
                    actor = {"kind": "agent", "id": aid.strip()[:80]}
                break

    req_hash = hashlib.sha256(f"{run_id}\n{node}\n{it_tag}\n{status}".encode("utf-8")).hexdigest()[:24]
    body = {
        "step": node,
        "completed": completed,
        "current_state": current_state,
        "artifacts": artifacts,
        "decisions": [],
        "remaining": remaining,
        "blockers": blockers,
        "open_questions": [],
        "actor": actor,
        "model": model_str,
        "run_id": run_id,
        "request_id": f"runstep_{req_hash}",
    }
    saved, _ = record_checkpoint(task_id, body, caller=Caller(kind="human"), default_actor=actor, now=now)
    return saved


def _engine_model_of(task_doc: dict[str, Any]) -> Optional[str]:
    runner = task_doc.get("runner") if isinstance(task_doc.get("runner"), dict) else {}
    target = runner.get("target") if isinstance(runner.get("target"), dict) else {}
    for cand in (target.get("model"), runner.get("model"), (task_doc.get("execution") or {}).get("model") if isinstance(task_doc.get("execution"), dict) else None):
        if isinstance(cand, str) and cand.strip():
            return cand.strip()[:MODEL_MAX]
    return None


def _engine_attempt_key(entry: dict[str, Any]) -> str:
    eng = entry.get("engine") if isinstance(entry.get("engine"), dict) else {}
    for field in ("run_id", "message_id", "thread_id"):
        val = eng.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()[:120]
    return str(entry.get("started_at") or "engine")[:120]


def record_engine_step_checkpoint(
    task_doc: dict[str, Any],
    *,
    entry: dict[str, Any],
    status: str,
    result: Optional[dict[str, Any]] = None,
    now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """엔진 스레드 위임 Task 의 상태/결과 전이마다 단계별 체크포인트를 자동 기록한다."""
    from backend.memory import task_access
    from backend.memory.models import Caller

    task_id = task_doc.get("id") if isinstance(task_doc, dict) else None
    if not isinstance(task_id, str) or not task_access.is_delegated_task(task_id):
        return None
    if not isinstance(entry, dict) or not isinstance(entry.get("engine"), dict):
        return None

    eng_key = _engine_attempt_key(entry)
    kind = str(entry.get("kind") or "turn").strip() or "turn"
    step = f"engine:{kind}"[:STEP_MAX]
    res_obj = result if isinstance(result, dict) else {}
    summary = " ".join(str(res_obj.get("summary") or "").split())[:600]
    run_status = str(res_obj.get("run_status") or status or "unknown").strip()

    state_parts = [f"Engine turn ({kind}) status: {status}"]
    if summary:
        state_parts.append(f"— {summary}")
    current_state = " ".join(state_parts)[:STATE_MAX]

    completed = [f"Completed engine {kind}"] if status == "completed" else []
    blockers: list[str] = []
    remaining: list[str] = []
    if status in ("failed", "stopped"):
        blockers.append(f"Engine turn ended with status {run_status}" + (f": {summary[:200]}" if summary else ""))
        remaining.append(f"Resume or retry engine {kind}")
    elif status == "waiting":
        blockers.append("Waiting for human input in Chat thread")
        remaining.append("Answer pending request in Chat or take over")
    elif status != "completed":
        remaining.append(f"Continue engine {kind}")

    artifacts: list[dict[str, Any]] = []
    for raw_art in (res_obj.get("artifacts") or [])[:ARTIFACTS_MAX]:
        if isinstance(raw_art, dict):
            title = str(raw_art.get("title") or raw_art.get("path") or raw_art.get("url") or "").strip()
            if title:
                item: dict[str, Any] = {"title": title[:ARTIFACT_TITLE_MAX]}
                if isinstance(raw_art.get("url"), str) and raw_art["url"].startswith(("https://", "http://")):
                    item["url"] = raw_art["url"][:ARTIFACT_URL_MAX]
                if isinstance(raw_art.get("kind"), str) and raw_art["kind"].strip():
                    item["kind"] = raw_art["kind"].strip()[:40]
                artifacts.append(item)
        elif isinstance(raw_art, str) and raw_art.strip():
            artifacts.append({"title": raw_art.strip()[:ARTIFACT_TITLE_MAX]})

    assignee = tasks._assignee_ref(task_doc)
    actor: dict[str, Any] = assignee if isinstance(assignee, dict) else {"kind": "system", "id": "engine"}
    model_str = _engine_model_of(task_doc)

    req_hash = hashlib.sha256(f"{task_id}\n{eng_key}\n{status}\n{summary}".encode("utf-8")).hexdigest()[:24]
    body = {
        "step": step,
        "completed": completed,
        "current_state": current_state,
        "artifacts": artifacts,
        "decisions": [],
        "remaining": remaining,
        "blockers": blockers,
        "open_questions": [],
        "actor": actor,
        "model": model_str,
        "request_id": f"engstep_{req_hash}",
    }
    saved, _ = record_checkpoint(
        task_id,
        body,
        caller=Caller(kind="human"),
        default_actor=actor,
        now=now,
        engine_key=eng_key,
    )
    return saved


def _public_checkpoint(entry: dict[str, Any]) -> dict[str, Any]:
    out = {
        "checkpoint_id": entry["checkpoint_id"],
        "seq": entry.get("seq", 1),
        "ref": entry.get("ref"),
        "root_task_id": entry.get("root_task_id"),
        "step": entry.get("step"),
        "completed": list(entry.get("completed") or []),
        "current_state": entry.get("current_state") or "",
        "artifacts": list(entry.get("artifacts") or []),
        "decisions": list(entry.get("decisions") or []),
        "remaining": list(entry.get("remaining") or []),
        "blockers": list(entry.get("blockers") or []),
        "open_questions": list(entry.get("open_questions") or []),
        "at": entry.get("at"),
        "actor": dict(entry["actor"]) if isinstance(entry.get("actor"), dict) else None,
        "model": entry.get("model"),
    }
    if entry.get("run_id"):
        out["run_id"] = entry["run_id"]
    if entry.get("derived_from_run"):
        out["derived_from_run"] = True
    return out


def _project_run_checkpoints(root_id: str, existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """읽기 전용 보조 투영: 명시적 체크포인트가 빠진 개별 run 단계(`run.json`) 및 엔진 스레드 시도를 보완한다(불변식 5 준수)."""
    covered_steps = {(c.get("run_id"), c.get("step")) for c in existing if c.get("run_id") and c.get("step")}
    covered_runs_any = {c.get("run_id") for c in existing if c.get("run_id")}
    covered_engine_keys = {(c.get("ref"), c.get("engine_key")) for c in existing if c.get("engine_key")}
    chain = tasks._chain_tasks(root_id)
    projected: list[dict[str, Any]] = []
    base_seq = (existing[-1].get("seq", len(existing)) if existing else 0)
    for task_doc in chain:
        assignee = tasks._assignee_ref(task_doc) or {"kind": "system", "id": "runner"}
        summary = str((task_doc.get("result") or {}).get("summary") or "").strip()[:400]
        for run_entry in task_doc.get("runs") or []:
            if not isinstance(run_entry, dict):
                continue
            if isinstance(run_entry.get("engine"), dict):
                eng = run_entry["engine"]
                eng_key = _engine_attempt_key(run_entry)
                if (task_doc["id"], eng_key) in covered_engine_keys:
                    continue
                eng_status = str(eng.get("status") or task_doc.get("status") or "unknown")
                kind = str(run_entry.get("kind") or "turn").strip() or "turn"
                stamp = task_doc.get("updated_at") or run_entry.get("started_at") or task_doc.get("created_at")
                if not isinstance(stamp, str) or not stamp:
                    stamp = _iso(_now_dt())
                base_seq += 1
                state_line = f"Engine turn ({kind}) status: {eng_status}" + (f" — {summary}" if summary else "")
                projected.append({
                    "checkpoint_id": "chk_" + hashlib.sha256(f"engine:{task_doc['id']}:{eng_key}".encode("utf-8")).hexdigest()[:32],
                    "seq": base_seq,
                    "ref": task_doc["id"],
                    "root_task_id": root_id,
                    "step": f"engine:{kind}"[:STEP_MAX],
                    "completed": [f"Completed engine {kind}"] if eng_status == "completed" else [],
                    "current_state": state_line[:STATE_MAX],
                    "artifacts": [],
                    "decisions": [],
                    "remaining": ["Resume or retry interrupted engine turn" if eng_status in ("failed", "stopped") else "Review engine turn output"],
                    "blockers": [f"Engine turn ended with status {eng_status}"] if eng_status in ("failed", "stopped") else [],
                    "open_questions": [],
                    "at": stamp,
                    "actor": assignee,
                    "model": _engine_model_of(task_doc),
                    "derived_from_run": True,
                })
                continue

            rid = run_entry.get("run_id")
            if not isinstance(rid, str) or not storage.valid_run_id(rid):
                continue
            run_doc = storage.get_run(rid)
            if not isinstance(run_doc, dict):
                continue
            status = str(run_doc.get("status") or task_doc.get("status") or "unknown")
            run_stamp = run_doc.get("finished_at") or run_doc.get("timestamp") or run_entry.get("started_at") or task_doc.get("updated_at")
            if not isinstance(run_stamp, str) or not run_stamp:
                run_stamp = _iso(_now_dt())
            node_execs = [ne for ne in (run_doc.get("node_executions") or []) if isinstance(ne, dict)]
            if node_execs:
                for idx, ne in enumerate(node_execs):
                    nid = str(ne.get("node") or "step")
                    if (rid, nid) in covered_steps:
                        continue
                    st = str(ne.get("status") or status or "unknown")
                    node_model = ne.get("model") if isinstance(ne.get("model"), str) and ne["model"] else (
                        ne.get("model_ref") if isinstance(ne.get("model_ref"), str) and ne["model_ref"] else None
                    )
                    preview = " ".join(str(ne.get("output_preview") or ne.get("output") or "").split())[:400]
                    ne_stamp = ne.get("finished_at") or ne.get("timestamp") or run_stamp
                    if not isinstance(ne_stamp, str) or not ne_stamp:
                        ne_stamp = run_stamp
                    base_seq += 1
                    state_parts = [f"Step {nid} ended with status {st}"]
                    if preview:
                        state_parts.append(f": {preview}")
                    elif summary and idx == len(node_execs) - 1:
                        state_parts.append(f": {summary}")
                    projected.append({
                        "checkpoint_id": "chk_" + hashlib.sha256(f"run:{rid}:node:{nid}:{idx}".encode("utf-8")).hexdigest()[:32],
                        "seq": base_seq,
                        "ref": task_doc["id"],
                        "root_task_id": root_id,
                        "step": nid[:STEP_MAX],
                        "completed": [f"Completed node {nid}"] if st == "ok" else [],
                        "current_state": " ".join(state_parts)[:STATE_MAX],
                        "artifacts": [],
                        "decisions": [],
                        "remaining": ["Resume interrupted run" if st in ("failed", "stopped", "timeout", "parse_error") or status in ("failed", "stopped") else "Review run output"],
                        "blockers": [f"Node {nid} ended with status {st}"] if st in ("failed", "timeout", "parse_error", "stopped") else [],
                        "open_questions": [],
                        "at": ne_stamp,
                        "actor": assignee,
                        "model": node_model,
                        "run_id": rid,
                        "derived_from_run": True,
                    })
                continue

            if rid in covered_runs_any:
                continue
            base_seq += 1
            state_line = f"Run ended with status {status}" + (f": {summary}" if summary else "")
            projected.append({
                "checkpoint_id": "chk_" + hashlib.sha256(f"run:{rid}".encode("utf-8")).hexdigest()[:32],
                "seq": base_seq,
                "ref": task_doc["id"],
                "root_task_id": root_id,
                "step": f"run {rid}",
                "completed": [],
                "current_state": state_line[:STATE_MAX],
                "artifacts": [],
                "decisions": [],
                "remaining": ["Resume interrupted run" if status in ("failed", "stopped") else "Review run output"],
                "blockers": [f"Run ended with status {status}"] if status in ("failed", "stopped") else [],
                "open_questions": [],
                "at": run_stamp,
                "actor": assignee,
                "model": None,
                "run_id": rid,
                "derived_from_run": True,
            })
    return projected


def list_checkpoints(
    ref: Any,
    *,
    caller: Any = None,
    limit: int = LIST_DEFAULT,
    include_run_fallback: bool = True,
) -> dict[str, Any]:
    """ref(위임 Task 면 root Task 계보)의 단계별 체크포인트 타임라인을 조회한다."""
    if not valid_ref(ref):
        raise tasks.Invalid("ref must be a valid task, chat, run or handoff ID")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIST_MAX:
        raise tasks.Invalid(f"limit must be a whole number from 1 to {LIST_MAX}")

    root_id, tenant = _resolve_task_scope(ref, caller=caller, require_write=False)
    key = _file_key(ref, root_id)
    path = _store_path(tenant, key)
    with _lock(tenant):
        stored = _read_store(path, strict=True)
    if root_id is None and caller is not None and not getattr(caller, "is_owner", False):
        conn_id = getattr(caller, "connection", None)
        stored = [c for c in stored if _visible_to_connection(c, conn_id)]
    items = [_public_checkpoint(c) for c in stored]
    if include_run_fallback and root_id is not None:
        projected = _project_run_checkpoints(root_id, stored)
        if projected:
            items.extend(projected)
            items.sort(key=lambda c: (str(c.get("at") or ""), int(c.get("seq") or 0), str(c.get("checkpoint_id") or "")))
    latest = items[-1] if items else None
    window = items[-limit:]
    return {
        "ref": ref,
        "root_task_id": root_id,
        "checkpoints": window,
        "latest_checkpoint": latest,
        "total": len(items),
    }


def latest_checkpoint_for_root(root_id: str, *, tenant: Optional[str] = None) -> Optional[dict[str, Any]]:
    """내부용(침묵 감지 · 재개 패키지): root Task 의 최신 체크포인트 하나(없으면 None)."""
    path = _store_path(tenant, root_id)
    stored = _read_store(path, strict=False)
    if not stored:
        return None
    return _public_checkpoint(stored[-1])


def latest_activity_at(root_id: str, chain_docs: list[dict[str, Any]], *, tenant: Optional[str] = None,
                       live_ts: Optional[datetime] = None) -> Optional[datetime]:
    """root Task 사슬의 마지막 활동 시각(최신 체크포인트 · 실행 시작 · 라이브 run · Task 갱신 중 최댓값)."""
    candidates: list[datetime] = []
    if live_ts is not None:
        candidates.append(live_ts.astimezone(timezone.utc) if live_ts.tzinfo else live_ts.replace(tzinfo=timezone.utc))
    latest = latest_checkpoint_for_root(root_id, tenant=tenant)
    if latest and (parsed := _parse_iso(latest.get("at"))) is not None:
        candidates.append(parsed)
    for doc in chain_docs:
        for field in ("updated_at", "created_at"):
            if (parsed := _parse_iso(doc.get(field))) is not None:
                candidates.append(parsed)
        for run_entry in doc.get("runs") or []:
            if isinstance(run_entry, dict) and (parsed := _parse_iso(run_entry.get("started_at"))) is not None:
                candidates.append(parsed)
    return max(candidates) if candidates else None
