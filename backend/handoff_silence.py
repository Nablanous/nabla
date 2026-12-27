"""어시스턴트 침묵 감지 및 Inbox 이어받기 이벤트(Persistent Agent v2 Phase 4 · Cross-Assistant Handoff).

실행 중이거나 관리/실행이 할당된 어시스턴트가 설정 가능한 임계 시간(`threshold_seconds`, 기본 900초) 동안
체크포인트·활동 없이 침묵할 때 이를 감지하고, 감사 이벤트(`handoff.silence_detected`)를 1회 기록하며
Inbox 이어받기 카드 데이터를 반환한다.

- **파일 정본(D114).** `<NABLA_ROOT>/config/handoff-silence.json` 에 임계값·해제(dismiss)·발행 워터마크를 저장한다.
- **외부 push 금지 · 자동 실행 금지.** 감지는 읽기·감사 기록만 수행하며, 어떤 실행이나 외부 알림도 자동으로 시작하지 않는다.

이 모듈은 코어(OSS)이며 FastAPI · MCP · Pro 모듈을 최상위에서 import 하지 않는다.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from backend import atomic_io, filelock, handoff_packs, storage, task_checkpoints, tasks

SCHEMA = 1
DEFAULT_THRESHOLD_SECONDS = 900
MIN_THRESHOLD_SECONDS = 30
MAX_THRESHOLD_SECONDS = 86400

_CONFIG_FIELDS = frozenset({"enabled", "threshold_seconds"})
_DONE_STATUSES = frozenset({"completed", "rejected", "withdrawn"})


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _config_path() -> Path:
    return storage.root() / "config" / "handoff-silence.json"


def _lock_path() -> Path:
    return storage.root() / "config" / "handoff-silence.lock"


@contextmanager
def _lock() -> Iterator[None]:
    lp = _lock_path()
    lp.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(lp):
        yield


def _load_state() -> dict[str, Any]:
    path = _config_path()
    base: dict[str, Any] = {
        "schema": SCHEMA,
        "enabled": True,
        "threshold_seconds": DEFAULT_THRESHOLD_SECONDS,
        "dismissals": {},
        "emitted": {},
    }
    if not path.is_file():
        return base
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return base
    if not isinstance(doc, dict):
        return base
    enabled = doc.get("enabled")
    threshold = doc.get("threshold_seconds")
    if isinstance(enabled, bool):
        base["enabled"] = enabled
    if type(threshold) is int and MIN_THRESHOLD_SECONDS <= threshold <= MAX_THRESHOLD_SECONDS:
        base["threshold_seconds"] = threshold
    if isinstance(doc.get("dismissals"), dict):
        base["dismissals"] = {
            k: v for k, v in doc["dismissals"].items()
            if isinstance(k, str) and isinstance(v, dict)
        }
    if isinstance(doc.get("emitted"), dict):
        base["emitted"] = {
            k: v for k, v in doc["emitted"].items()
            if isinstance(k, str) and isinstance(v, str)
        }
    return base


def _save_state(state: dict[str, Any]) -> None:
    atomic_io.write_json(_config_path(), state)


def set_config(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or not body or set(body) - _CONFIG_FIELDS:
        raise tasks.Invalid("Send enabled (boolean) and/or threshold_seconds (30 to 86400)")
    with _lock():
        state = _load_state()
        if "enabled" in body:
            if not isinstance(body["enabled"], bool):
                raise tasks.Invalid("enabled must be a boolean")
            state["enabled"] = body["enabled"]
        if "threshold_seconds" in body:
            val = body["threshold_seconds"]
            if type(val) is not int or not MIN_THRESHOLD_SECONDS <= val <= MAX_THRESHOLD_SECONDS:
                raise tasks.Invalid(f"threshold_seconds must be a whole number from {MIN_THRESHOLD_SECONDS} to {MAX_THRESHOLD_SECONDS}")
            state["threshold_seconds"] = val
        _save_state(state)
    from backend import audit

    audit.record(
        "handoff.silence_config_updated",
        "Handoff silence detection configuration updated",
        data_root=storage.root(),
        detail={"enabled": state["enabled"], "threshold_seconds": state["threshold_seconds"]},
    )
    return {
        "enabled": bool(state["enabled"]),
        "threshold_seconds": int(state["threshold_seconds"]),
        "min_threshold_seconds": MIN_THRESHOLD_SECONDS,
        "max_threshold_seconds": MAX_THRESHOLD_SECONDS,
    }


def _coerce_utc(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)) and value > 0:
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(value, str) and value:
        return task_checkpoints._parse_iso(value)
    return None


def _live_run_activity(task_doc: dict[str, Any], manager: Any) -> Optional[datetime]:
    if manager is None:
        return None
    handles = getattr(manager, "handles", None)
    if not isinstance(handles, dict):
        return None
    latest: Optional[datetime] = None
    for entry in reversed(task_doc.get("runs") or []):
        if not isinstance(entry, dict):
            continue
        rid = entry.get("run_id")
        if not isinstance(rid, str):
            continue
        handle = handles.get(rid)
        if handle is None:
            continue
        for attr in ("last_event_at", "updated_at"):
            dt = _coerce_utc(getattr(handle, attr, None))
            if dt is not None and (latest is None or dt > latest):
                latest = dt
        events = getattr(handle, "events", None)
        if isinstance(events, list) and events:
            # 최근 이벤트부터 역순으로 타임스탬프가 있는 마지막 라이브 활동을 찾는다.
            for ev in reversed(events[-32:]):
                if not isinstance(ev, dict):
                    continue
                for key in ("ts", "at", "timestamp"):
                    dt = _coerce_utc(ev.get(key))
                    if dt is not None:
                        if latest is None or dt > latest:
                            latest = dt
                        break
                if latest is not None:
                    break
    return latest


def _task_tenant(root_doc: dict[str, Any]) -> Optional[str]:
    from backend.memory import task_access

    owner_id, invalid = task_access.task_owner_id(root_doc)
    if invalid or not isinstance(owner_id, str) or not owner_id.startswith("tenant:"):
        return None
    return owner_id[len("tenant:"):]


#: 남은 일이 있다고 적은 체크포인트 - 이것으로도 후보가 아닌 Task 는 체크포인트 파일을 열 까닭이 없다
_WORK_LEFT: dict[str, Any] = {"remaining": ["work"]}


def _is_candidate(current: dict[str, Any], root_doc: dict[str, Any], latest_cp: Optional[dict[str, Any]]) -> bool:
    status = current.get("status")
    if status in _DONE_STATUSES or current.get("handed_off_to"):
        return False
    if status in tasks.LIVE:
        return True
    has_pending_work = bool(
        isinstance(latest_cp, dict) and (latest_cp.get("remaining") or latest_cp.get("blockers"))
    )
    has_manager = tasks.manager_of(root_doc) is not None
    if status in ("failed", "stopped") and (has_manager or has_pending_work):
        return True
    if status == "requested" and has_manager and has_pending_work:
        return True
    return False


def dismiss(ref: Any, *, manager: Any = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """해당 Task 의 침묵 경보를 현재 활동 워터마크 기준으로 숨긴다(새 활동 뒤 다시 침묵하면 재알림)."""
    from backend.memory import task_access

    if not task_access.is_delegated_task(ref):
        raise tasks.Invalid("ref must be a delegated task ID (task_...)")
    root_id = task_access.root_task_id(ref)
    if root_id is None:
        raise tasks.NotFound("Task not found")
    root_doc = tasks.read_task(root_id)
    if root_doc is None:
        raise tasks.NotFound("Task not found")
    chain = tasks._chain_tasks(root_id) or [root_doc]
    current = handoff_packs._current_task_in_chain(root_id, chain)
    tenant = _task_tenant(root_doc)
    live_ts = _live_run_activity(current, manager)
    last_dt = task_checkpoints.latest_activity_at(root_id, chain, tenant=tenant, live_ts=live_ts)
    moment = now if now is not None else _now_dt()
    watermark = _iso(last_dt) if last_dt is not None else _iso(moment)
    with _lock():
        state = _load_state()
        state["dismissals"][root_id] = {"dismissed_at": _iso(moment), "last_activity_at": watermark}
        _save_state(state)
    from backend import audit

    audit.record(
        "handoff.silence_dismissed",
        "Silence takeover alert dismissed",
        data_root=storage.root(),
        detail={"root_task_id": root_id, "last_activity_at": watermark},
    )
    return {"root_task_id": root_id, "dismissed": True, "last_activity_at": watermark}


def detect_silent_tasks(
    *,
    manager: Any = None,
    now: Optional[datetime] = None,
    record_events: bool = True,
) -> dict[str, Any]:
    """실행 중·할당된 어시스턴트의 침묵을 감지해 Inbox 이어받기 카드 목록을 반환한다."""
    moment = now if now is not None else _now_dt()
    with _lock():
        state = _load_state()
    enabled = bool(state["enabled"])
    threshold = int(state["threshold_seconds"])
    if not enabled:
        return {
            "enabled": False,
            "threshold_seconds": threshold,
            "alerts": [],
            "checked_at": _iso(moment),
        }

    all_tasks = tasks.shared_tasks()                     # 열어 둔 Inbox 가 3초마다 부른다(D827) - 읽기만 하고 고치지 않는다
    by_id = {t["id"]: t for t in all_tasks if isinstance(t, dict) and isinstance(t.get("id"), str)}
    chains: dict[str, list[dict[str, Any]]] = {}
    for tid, doc in by_id.items():
        # 로컬 맵에서 루트를 찾아 반복 디스크 읽기를 피한다
        cur = tid
        seen = {cur}
        while True:
            parent = by_id[cur].get("parent_task")
            if not isinstance(parent, str) or parent in seen or parent not in by_id:
                break
            seen.add(parent)
            cur = parent
        chains.setdefault(cur, []).append(doc)

    alerts: list[dict[str, Any]] = []
    newly_emitted: list[tuple[str, str, dict[str, Any]]] = []
    dismissals = state.get("dismissals") or {}
    emitted = state.get("emitted") or {}
    tenants: dict[str, Optional[str]] = {}               # 소유 구역은 이 세 칸이 정한다 - 같은 연결의 문서를 후보마다 다시 읽지 않는다

    for root_id, chain in chains.items():
        root_doc = by_id.get(root_id)
        if root_doc is None:
            continue
        current = handoff_packs._current_task_in_chain(root_id, chain)
        if not _is_candidate(current, root_doc, _WORK_LEFT):
            continue
        owner = repr([root_doc.get(key) for key in ("connection", "owner_id", "tenant")])
        if owner not in tenants:
            tenants[owner] = _task_tenant(root_doc)
        tenant = tenants[owner]
        latest_cp = task_checkpoints.latest_checkpoint_for_root(root_id, tenant=tenant)
        if not _is_candidate(current, root_doc, latest_cp):
            continue
        live_ts = _live_run_activity(current, manager)
        last_dt = task_checkpoints.latest_activity_at(root_id, chain, tenant=tenant, live_ts=live_ts)
        if last_dt is None:
            continue
        silent_seconds = int((moment - last_dt).total_seconds())
        if silent_seconds < threshold:
            continue
        last_iso = _iso(last_dt)
        dismissed = dismissals.get(root_id)
        if isinstance(dismissed, dict) and dismissed.get("last_activity_at") == last_iso:
            continue

        brief = root_doc.get("brief") if isinstance(root_doc.get("brief"), dict) else {}
        goal = str(brief.get("task") or "").strip()
        title = goal.splitlines()[0][:120] if goal else root_id
        mgr = tasks.manager_of(root_doc)
        exe = handoff_packs._executor_of_task(current)
        assistant = exe or mgr or {"kind": "connection", "id": str(root_doc.get("connection") or "assistant"), "name": str(root_doc.get("connection") or "Assistant")}

        remaining = list((latest_cp or {}).get("remaining") or [])
        blockers = list((latest_cp or {}).get("blockers") or [])
        open_questions = list((latest_cp or {}).get("open_questions") or [])

        summary_parts = [f"Task: {title}"]
        if latest_cp and latest_cp.get("current_state"):
            summary_parts.append(f"Last state: {latest_cp['current_state']}")
        if remaining:
            summary_parts.append("Remaining: " + "; ".join(remaining[:3]))
        if blockers:
            summary_parts.append("Blockers: " + "; ".join(blockers[:3]))

        alert_id = "sil_" + hashlib.sha256(f"{root_id}\n{last_iso}".encode("utf-8")).hexdigest()[:24]
        alert = {
            "alert_id": alert_id,
            "ref": current["id"],
            "root_task_id": root_id,
            "title": title,
            "status": current.get("status"),
            "assistant": assistant,
            "manager": mgr,
            "executor": exe,
            "last_activity_at": last_iso,
            "silent_seconds": silent_seconds,
            "threshold_seconds": threshold,
            "latest_checkpoint": latest_cp,
            "remaining_count": len(remaining),
            "blockers_count": len(blockers),
            "open_questions_count": len(open_questions),
            "resume_summary": "\n".join(summary_parts)[:1000],
        }
        alerts.append(alert)
        if record_events and emitted.get(root_id) != last_iso:
            newly_emitted.append((root_id, last_iso, alert))

    alerts.sort(key=lambda a: (a["silent_seconds"], a["root_task_id"]), reverse=True)

    if newly_emitted:
        from backend import audit

        with _lock():
            fresh = _load_state()
            fresh_emitted = fresh.setdefault("emitted", {})
            actually_new: list[tuple[str, str, dict[str, Any]]] = []
            for root_id, last_iso, alert in newly_emitted:
                if fresh_emitted.get(root_id) != last_iso:
                    fresh_emitted[root_id] = last_iso
                    actually_new.append((root_id, last_iso, alert))
            if actually_new:
                _save_state(fresh)
        for root_id, last_iso, alert in actually_new:
            audit.record(
                "handoff.silence_detected",
                "Assigned assistant silent past handoff threshold",
                data_root=storage.root(),
                detail={
                    "alert_id": alert["alert_id"],
                    "root_task_id": root_id,
                    "ref": alert["ref"],
                    "assistant": alert["assistant"],
                    "last_activity_at": last_iso,
                    "silent_seconds": alert["silent_seconds"],
                    "threshold_seconds": threshold,
                },
            )

    return {
        "enabled": True,
        "threshold_seconds": threshold,
        "alerts": alerts,
        "checked_at": _iso(moment),
    }
