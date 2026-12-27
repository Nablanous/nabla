"""세션 상태 · 미읽음 표지와 worktree/project 롤업(WP22 · ADE3 · M2, D169).

우선순위 표(M2 §4.2, 첫 일치 행이 이긴다):
1. 승인 대기열(`ApprovalQueue.pending` 또는 Task 승인 대기) → `Waiting` (`evidence: "approval"`)
2. 실행/노드 `waiting`(`node_states` 의 `waiting`) → `Waiting` (`evidence: "run"`)
3. 사람이 연 대화형 터미널의 대화상자 화면(`scrape.looks_like_dialog` · `kimi_trust_prompt`) → `Waiting` (`evidence: "screen"`)
4. 실행 활성(`RunManager.handles` · `live.json` · 실행 중 Task) → `Running` (`evidence: "run"`)
5. 터미널 턴 훅(`claude` · `codex` 의 `turn == "working"`) → `Running` (`evidence: "hook"`)
6. 실행 `completed` 이고 `completed_at` 이후 아직 보지 않음 → `Done` + `unread: True` (`evidence: "run"`)
7. 실행 실패(`failed` · `timeout` · `aborted_budget` · `verification_failed` · `parse_error`) → `Failed` (`evidence: "run"`)
8. 실행 중지(`stopped`) → `Stopped` (`evidence: "run"`)
9. 그 외(증거 없음 · 이미 본 완료) → `None` (`evidence: "none"`, 호버 라벨 `Unknown`)

터미널 화면 추정은 결코 `Done` 을 만들지 않는다(D116). 읽음 시각과 수동 미읽음 표시는 호스트 데이터
`config/seen.json` 에 `atomic_io` + `filelock` 으로 기록한다.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import logging
import os
import re
import stat
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from backend import atomic_io, filelock, projects, run_record, run_notes, safepath, sessions, storage

_log = logging.getLogger("nabla.session_state")

STATES: tuple[str | None, ...] = ("Waiting", "Failed", "Running", "Done", "Stopped", None)
URGENCY: dict[str | None, int] = {
    "Waiting": 5,
    "Failed": 4,
    "Running": 3,
    "Done": 2,
    "Stopped": 1,
    None: 0,
}
EVIDENCE_SOURCES: tuple[str, ...] = ("approval", "run", "hook", "screen", "none")
FAILED_STATUSES: frozenset[str] = frozenset({
    "failed", "timeout", "aborted_budget", "verification_failed", "parse_error", "error",
})
COMPLETED_STATUSES: frozenset[str] = frozenset({"completed", "ok"})
SESSION_PREFIXES: tuple[str, ...] = ("chat:", "run:", "term:", "ext:")
# WP04 원장에서 접는 창 — 옛 읽기(일별 파일 7개)와 같은 기간이고, `tracking.recent` 한 번의 상한(500)이 그 안의 최근 사건만 남긴다
LEDGER_DAYS = 7
LEDGER_LIMIT = 500


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


_CONTROL = re.compile(r"[\x00-\x1f]")


def valid_session_key(key: Any) -> bool:
    """D169 세션 키(`chat:<id>` · `run:<id>[/<node>]` · `term:<id>` · `ext:<conn>/<key>`) 검증."""
    if not isinstance(key, str) or not (1 <= len(key) <= 256):
        return False
    if _CONTROL.search(key) or key != key.strip():
        return False
    for prefix in SESSION_PREFIXES:
        if key.startswith(prefix):
            rest = key[len(prefix):]
            if not rest or rest.startswith("/") or rest.endswith("/") or "//" in rest:
                return False
            if prefix == "ext:" and "/" not in rest:
                return False
            return True
    return False


def chat_key(session_id: str) -> str:
    return f"chat:{session_id}"


def run_key(run_id: str, node_id: str | None = None) -> str:
    return f"run:{run_id}/{node_id}" if node_id else f"run:{run_id}"


def term_key(terminal_id: str) -> str:
    return f"term:{terminal_id}"


def ext_key(connection: str, key: str) -> str:
    return f"ext:{connection}/{key}"


def parse_ts(value: Any) -> float | None:
    """ISO 타임스탬프 문자열 또는 epoch 숫자를 UTC 초(float)로 변환한다."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt.timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def _later_iso(a: str | None, b: str | None) -> str | None:
    if not a:
        return b
    if not b:
        return a
    ta, tb = parse_ts(a), parse_ts(b)
    if ta is not None and tb is not None:
        return a if ta >= tb else b
    return a if str(a) >= str(b) else b


def seen_since(seen_at: str | None, since: str | None, *, marked_unread: bool = False) -> bool:
    """`since` 시각 이후에 사용자가 세션을 확인했는가."""
    if marked_unread or not seen_at:
        return False
    if not since:
        return True
    if seen_at == since:
        return True
    ts_seen = parse_ts(seen_at)
    ts_since = parse_ts(since)
    if ts_seen is not None and ts_since is not None:
        return ts_seen >= ts_since
    return str(seen_at) >= str(since)


# 폴링(3초)마다 변하지 않은 터미널 버퍼에 pyte VT100 에뮬레이션을 반복하지 않는다.
# 테스트가 scrape 함수를 바꿔 끼우면 세대 비교와 락으로 캐시를 비워 동시 호출도 결과를 오염시키지 않는다.
_SCREEN_WAITING_MAX = 256
_screen_waiting_lock = threading.Lock()
_screen_waiting_cache: dict[tuple[int, int, int, bytes], bool] = {}
_screen_waiting_funcs: tuple[Any, Any, Any] | None = None


def terminal_screen_waiting(buffer_text: str, *, cols: int = 120, rows: int = 32) -> bool:
    """대화형 터미널 버퍼에 승인·신뢰 대화상자가 떠 있는가(D107 · D116).

    터미널 화면 추정은 `Waiting` 만 만들며 결코 `Done` 을 만들지 않는다.
    """
    global _screen_waiting_funcs
    if not buffer_text or not isinstance(buffer_text, str):
        return False
    from backend.terminal import scrape

    eff_cols = cols or scrape.DEFAULT_COLS
    eff_rows = rows or scrape.DEFAULT_ROWS
    tail = buffer_text[-65536:]
    render_fn = scrape.render
    kimi_fn = scrape.kimi_trust_prompt
    dialog_fn = scrape.looks_like_dialog
    funcs = (render_fn, kimi_fn, dialog_fn)
    digest = hashlib.blake2b(tail.encode("utf-8", "replace"), digest_size=16).digest()
    cache_key = (eff_cols, eff_rows, len(tail), digest)
    with _screen_waiting_lock:
        if funcs != _screen_waiting_funcs:
            _screen_waiting_cache.clear()
            _screen_waiting_funcs = funcs
        cached = _screen_waiting_cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        rendered = render_fn(tail, cols=eff_cols, rows=eff_rows)
    except Exception:  # noqa: BLE001
        return False
    result = True if kimi_fn(rendered) is not None else bool(dialog_fn("\n".join(rendered)))
    with _screen_waiting_lock:
        current_funcs = (scrape.render, scrape.kimi_trust_prompt, scrape.looks_like_dialog)
        if current_funcs == funcs and _screen_waiting_funcs == funcs:
            if len(_screen_waiting_cache) >= _SCREEN_WAITING_MAX:
                _screen_waiting_cache.clear()
            _screen_waiting_cache[cache_key] = result
    return result


def evaluate_session(
    *,
    approval_pending: bool = False,
    approval_reason: str | None = None,
    run_waiting: bool = False,
    run_waiting_reason: str | None = None,
    screen_waiting: bool = False,
    screen_reason: str | None = None,
    run_active: bool = False,
    hook_working: bool = False,
    run_status: str | None = None,
    run_reason: str | None = None,
    completed_at: str | None = None,
    since: str | None = None,
    seen_at: str | None = None,
    marked_unread: bool = False,
    has_completed_turn: bool = False,
    worktree_id: str | None = None,
) -> dict[str, Any]:
    """M2 우선순위 표(1~9행)로 단일 세션의 상태를 순수 계산한다."""
    status = (run_status or "").strip().lower() or None
    effective_since = since or completed_at
    completion_ref = completed_at or effective_since
    is_seen = seen_since(seen_at, completion_ref, marked_unread=marked_unread)

    # 1. 승인 대기열(ApprovalQueue pending / Task 승인 대기)
    if approval_pending:
        return {
            "state": "Waiting",
            "unread": bool(marked_unread),
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "approval",
            "reason": approval_reason or "awaiting_permission",
        }

    # 2. 실행/노드 waiting (`node_states` 의 waiting)
    if run_waiting or status == "waiting":
        return {
            "state": "Waiting",
            "unread": bool(marked_unread),
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "run",
            "reason": run_waiting_reason or run_reason or "waiting",
        }

    # 3. 대화형 터미널 화면의 대화상자 추정(결코 Done 을 만들지 않는다, D116)
    if screen_waiting:
        return {
            "state": "Waiting",
            "unread": bool(marked_unread),
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "screen",
            "reason": screen_reason or "terminal_prompt",
        }

    # 4. 실행 활성(`RunManager` 핸들 · `live.json` · 실행 중 Task)
    if run_active or status == "running":
        return {
            "state": "Running",
            "unread": bool(marked_unread),
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "run",
            "reason": run_reason,
        }

    # 5. 터미널 턴 훅(`claude` · `codex` 의 working)
    if hook_working:
        return {
            "state": "Running",
            "unread": bool(marked_unread),
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "hook",
            "reason": None,
        }

    # 6. 실행 완료(`completed`)이고 아직 보지 않았거나 수동 미읽음 표시됨
    if (status in COMPLETED_STATUSES or (status is None and has_completed_turn)) and not is_seen:
        return {
            "state": "Done",
            "unread": True,
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "run",
            "reason": None,
        }

    # 7. 실행 실패(새 실행이 시작될 때까지 `Failed` 유지, 읽음 여부는 `unread` 로 반영)
    if status in FAILED_STATUSES:
        return {
            "state": "Failed",
            "unread": bool(marked_unread or (completion_ref and not is_seen)),
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "run",
            "reason": run_reason or status,
        }

    # 8. 실행 중지(`stopped`)
    if status == "stopped":
        return {
            "state": "Stopped",
            "unread": bool(marked_unread),
            "since": effective_since,
            "worktree_id": worktree_id,
            "evidence": "run",
            "reason": run_reason,
        }

    # 9. 그 외(증거 없음 · 이미 확인한 완료)
    return {
        "state": None,
        "unread": bool(marked_unread),
        "since": effective_since,
        "worktree_id": worktree_id,
        "evidence": "none",
        "reason": None,
    }


def most_urgent_state(states: Iterable[str | None]) -> str | None:
    """롤업 우선순위(`Waiting > Failed > Running > Done > Stopped > None`)로 가장 긴급한 상태를 고른다."""
    best: str | None = None
    best_rank = 0
    for st in states:
        rank = URGENCY.get(st, 0)
        if rank > best_rank:
            best = st
            best_rank = rank
    return best


def rollup_worktrees(
    session_map: dict[str, dict[str, Any]],
    *,
    registered_worktrees: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """세션 상태를 worktree 단위로 롤업한다."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    proj_of: dict[str, str | None] = {}
    for wt_id, meta in (registered_worktrees or {}).items():
        if not isinstance(wt_id, str) or not wt_id:
            continue
        grouped.setdefault(wt_id, [])
        if isinstance(meta, dict):
            proj_of[wt_id] = meta.get("project_id")

    for row in (session_map or {}).values():
        if not isinstance(row, dict):
            continue
        wt_id = row.get("worktree_id")
        if not isinstance(wt_id, str) or not wt_id:
            continue
        grouped.setdefault(wt_id, []).append(row)
        if wt_id not in proj_of and row.get("project_id"):
            proj_of[wt_id] = row.get("project_id")

    result: dict[str, dict[str, Any]] = {}
    for wt_id, items in grouped.items():
        result[wt_id] = {
            "state": most_urgent_state(item.get("state") for item in items),
            "unread": any(bool(item.get("unread")) for item in items),
            "project_id": proj_of.get(wt_id),
        }
    return result


def rollup_projects(
    worktree_map: dict[str, dict[str, Any]],
    *,
    registered_projects: Iterable[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """worktree 상태를 project 단위로 롤업한다."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for proj_id in (registered_projects or ()):
        if isinstance(proj_id, str) and proj_id:
            grouped.setdefault(proj_id, [])
    for wt in (worktree_map or {}).values():
        if not isinstance(wt, dict):
            continue
        proj_id = wt.get("project_id")
        if not isinstance(proj_id, str) or not proj_id:
            continue
        grouped.setdefault(proj_id, []).append(wt)

    result: dict[str, dict[str, Any]] = {}
    for proj_id, items in grouped.items():
        result[proj_id] = {
            "state": most_urgent_state(item.get("state") for item in items),
            "unread": any(bool(item.get("unread")) for item in items),
        }
    return result


# ── 경로 → worktree_id / project_id 해석 ──────────────────────────────


def _norm_path(raw: Any) -> str | None:
    if not isinstance(raw, (str, os.PathLike)):
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        resolved = os.path.abspath(os.path.expanduser(text))
    except (OSError, ValueError):
        resolved = text
    normed = os.path.normcase(os.path.normpath(resolved)).replace("\\", "/")
    if len(normed) > 1 and normed.endswith("/"):
        normed = normed.rstrip("/")
    return normed


def worktree_id_for_path(raw: Any) -> str | None:
    """경로 문자열에서 결정론적 16자리 `worktree_id` 해시를 계산한다(Git 서브프로세스 호출 없음)."""
    normed = _norm_path(raw)
    if not normed:
        return None
    return hashlib.sha256(normed.encode("utf-8")).hexdigest()[:16]


def _inside_norm(parent: str, child: str) -> bool:
    return child == parent or child.startswith(parent + "/")


def _load_topology(root: Path | None = None, *, shown: bool = False) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str, str | None]], set[str]]:
    """등록된 project·worktree 원장을 읽어 경로 매칭 표를 만든다(Git 호출 0). `shown` 은 화면이 되풀이하는 읽기다(`projects.shown_projects`)."""
    base = root or storage.root()
    registered_wts: dict[str, dict[str, Any]] = {}
    path_bindings: list[tuple[str, str, str | None]] = []  # (norm_path, worktree_id, project_id)
    registered_projects: set[str] = set()

    # 1. config/projects.json (WP05)
    proj_list: list[dict[str, Any]] = []
    if root is None:
        try:
            proj_list = list(projects.shown_projects() if shown else projects.list_projects(include_hidden=True))
        except Exception:  # noqa: BLE001
            proj_list = []
    proj_file = base / "config" / "projects.json"
    if not proj_list and proj_file.is_file():
        try:
            raw_proj = json.loads(proj_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            raw_proj = None
        if isinstance(raw_proj, dict):
            raw_items = raw_proj.get("projects")
            if isinstance(raw_items, dict):
                for pid, row in raw_items.items():
                    if isinstance(row, dict):
                        proj_list.append({**row, "project_id": row.get("project_id") or pid})
            elif isinstance(raw_items, list):
                proj_list.extend(r for r in raw_items if isinstance(r, dict))
    for proj in proj_list:
        if not isinstance(proj, dict):
            continue
        pid = proj.get("project_id")
        if not isinstance(pid, str) or not pid:
            try:
                pid = projects.project_id(proj.get("project_key"))
            except projects.ProjectError:
                pid = None
        if isinstance(pid, str) and pid:
            registered_projects.add(pid)
        for clone in proj.get("clones") or ():
            if not isinstance(clone, dict):
                continue
            cpath = _norm_path(clone.get("path"))
            if not cpath:
                continue
            wt_id = clone.get("repo_id") if isinstance(clone.get("repo_id"), str) and clone.get("repo_id") else worktree_id_for_path(cpath)
            if wt_id:
                registered_wts.setdefault(wt_id, {"project_id": pid, "path": clone.get("path")})
                path_bindings.append((cpath, wt_id, pid))

    # 2. config/worktrees.json (WP09 호환 — 파일이 있을 때만 읽는다)
    wt_file = base / "config" / "worktrees.json"
    if wt_file.is_file():
        try:
            wt_doc = json.loads(wt_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            wt_doc = None
        if isinstance(wt_doc, dict) and isinstance(wt_doc.get("worktrees"), dict):
            for wt_id, row in wt_doc["worktrees"].items():
                if not isinstance(wt_id, str) or not wt_id or not isinstance(row, dict):
                    continue
                pid = row.get("project_id") if isinstance(row.get("project_id"), str) else None
                if pid:
                    registered_projects.add(pid)
                registered_wts[wt_id] = {"project_id": pid, "path": row.get("path")}
                wpath = _norm_path(row.get("path"))
                if wpath:
                    path_bindings.append((wpath, wt_id, pid))

    # 가장 구체적인(긴) 경로가 먼저 매칭되도록 정렬
    path_bindings.sort(key=lambda item: len(item[0]), reverse=True)
    return registered_wts, path_bindings, registered_projects


def _resolve_workspace(
    raw_ws: Any,
    registered_wts: dict[str, dict[str, Any]],
    path_bindings: list[tuple[str, str, str | None]],
) -> tuple[str | None, str | None]:
    """세션의 작업 폴더(또는 `{path: ...}`)를 `(worktree_id, project_id)` 로 해석한다."""
    ws_str = raw_ws.get("path") if isinstance(raw_ws, dict) else raw_ws
    normed = _norm_path(ws_str)
    if not normed:
        return None, None
    for bound_path, wt_id, proj_id in path_bindings:
        if _inside_norm(bound_path, normed):
            # 등록된 worktree 경로 그 자체이거나 등록된 worktree 안이면 해당 worktree_id 사용
            if bound_path == normed or wt_id in registered_wts:
                return wt_id, proj_id
    wt_id = worktree_id_for_path(normed)
    if wt_id:
        registered_wts.setdefault(wt_id, {"project_id": None, "path": str(ws_str)})
    return wt_id, None


# ── config/seen.json 영속 저장소 ─────────────────────────────────────


def seen_path(root: Path | None = None) -> Path:
    return (root or storage.root()) / "config" / "seen.json"


def _seen_lock_path(root: Path | None = None) -> Path:
    return (root or storage.root()) / "config" / ".seen.lock"


def _sanitize_seen_doc(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict):
        return {"schema": 1, "seen": {}, "unread": {}}
    seen_raw = doc.get("seen")
    unread_raw = doc.get("unread")
    seen_clean = {
        k: v for k, v in (seen_raw.items() if isinstance(seen_raw, dict) else ())
        if valid_session_key(k) and isinstance(v, str) and v.strip()
    }
    unread_clean = {
        k: v for k, v in (unread_raw.items() if isinstance(unread_raw, dict) else ())
        if valid_session_key(k) and isinstance(v, str) and v.strip()
    }
    return {"schema": 1, "seen": seen_clean, "unread": unread_clean}


class SeenUnavailable(OSError):
    """기존 읽음 상태를 안전하게 갱신할 수 없다."""


def load_seen(root: Path | None = None, *, for_write: bool = False) -> dict[str, Any]:
    """`config/seen.json` 을 읽는다. 없거나 손상됐으면 빈 기본 구조를 돌려준다."""
    path = seen_path(root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if for_write and (not isinstance(raw, dict) or raw.get("schema", 1) != 1
                          or not isinstance(raw.get("seen"), dict) or not isinstance(raw.get("unread", {}), dict)):
            raise ValueError("Invalid seen state")
    except FileNotFoundError:
        return {"schema": 1, "seen": {}, "unread": {}}
    except (OSError, ValueError, RecursionError):
        if for_write:
            raise SeenUnavailable("The read state is temporarily unavailable.") from None
        _log.warning("config/seen.json is unreadable; treating as empty")
        return {"schema": 1, "seen": {}, "unread": {}}
    if for_write:
        raw.setdefault("unread", {})
        return raw
    return _sanitize_seen_doc(raw)


# ── WP04 단일 추적 원장(있을 때) 읽기 ────────────────────────────────


def _ledger_status(ev: dict[str, Any]) -> str | None:
    payload = ev.get("payload")
    status = payload.get("status") if isinstance(payload, dict) else None
    return status.strip().lower() if isinstance(status, str) and status.strip() else None


_ledger_folds: dict[Path, tuple[tuple[Any, ...], dict[str, dict[str, Any]]]] = {}      # 뿌리 → (접은 줄, 접은 결과)


def _collect_ledger_sessions(root: Path | None = None) -> dict[str, dict[str, Any]]:
    """WP04 원장의 `session.*` · `turn.*` 사건을 세션 열쇠별 보조 신호로 접는다.

    읽기는 원장의 읽기 모델 `tracking.recent` 하나다 — 행은 schema 2 정본 꼴(`session_id` · 정식 종류)로 펴져 온다. 팀 러너가
    지금도 쓰는 옛 종류 `node_start` · `node_end` 는 `turn.started` · `turn.completed` 가 되고, `session_id` 가 없던 옛 행은
    `run_id` + `node` 에서 `run:<run>/<node>` 를 얻는다(`tracking_kinds.normalize`). 상태 표의 run 줄은 `run:<run>` 하나라
    노드 세션은 그 run 으로 모은다. 채팅 run 의 노드들은 같은 `chat:<id>` · 같은 순번을 쓰므로 열린 턴은 노드까지 가려 센다.
    턴의 결과는 `turn.completed` 의 `payload.status` 이고(옛 행처럼 없으면 결과를 짓지 않는다), `session.ended` 는 그 세션의
    열린 턴을 닫는다. 원장의 작업 폴더는 가려 쓰이므로(`<workspace>`) 여기서 worktree 를 얻지 않는다. 3초마다 되풀이되므로 원장이
    그대로면 지난번의 결과다(D827) - 받은 쪽은 읽기만 한다.
    """
    base = root or storage.root()
    since = (datetime.now(timezone.utc) - timedelta(days=LEDGER_DAYS)).isoformat(timespec="seconds")
    try:
        from backend import tracking

        lines = tracking.recent_lines(kind="session,turn", since=since, limit=LEDGER_LIMIT, data_root=base)
        seen = _ledger_folds.get(base)
        if seen is not None and seen[0] is lines:       # 그사이 원장에 새 줄이 없다
            return seen[1]
        events = [line.row for line in lines]
    except Exception:  # noqa: BLE001 — 원장을 못 읽어도 나머지 근거로 상태를 낸다
        return {}
    by_key: dict[str, dict[str, Any]] = {}
    for ev in reversed(events):  # 최신순으로 오므로 시간순으로 접는다
        if not isinstance(ev, dict):
            continue
        kind, sid = ev.get("kind"), ev.get("session_id")
        if not isinstance(kind, str) or not valid_session_key(sid):
            continue
        key = run_key(sid[len("run:"):].split("/", 1)[0]) if sid.startswith("run:") else sid
        if not valid_session_key(key):
            continue
        entry = by_key.setdefault(key, {"open": set()})
        ts = ev.get("ts")
        if isinstance(ts, str) and ts:
            entry["since"] = _later_iso(entry.get("since"), ts)
        if kind == "session.ended":
            entry["open"] = {turn for turn in entry["open"] if turn[0] != sid}
            continue
        turn = (sid, ev.get("run_id"), ev.get("node"), ev.get("turn"))
        if kind == "turn.started":
            entry["open"].add(turn)
        elif kind == "turn.completed":
            entry["open"].discard(turn)
            status = _ledger_status(ev)
            if status in FAILED_STATUSES or status == "stopped":
                entry["run_status"] = status
            elif status:
                entry["run_status"] = "completed"
                entry["has_completed_turn"] = True
                if isinstance(ts, str) and ts:
                    entry["completed_at"] = _later_iso(entry.get("completed_at"), ts)
    for entry in by_key.values():
        entry["turn_active"] = bool(entry.pop("open"))
    if len(_ledger_folds) >= 8:
        _ledger_folds.clear()
    _ledger_folds[base] = (lines, by_key)
    return by_key


# ── 실행 · 채팅 · 터미널 · 승인 · Task 통합 스냅샷 ───────────────────


def _extract_run_waiting(node_states: Any) -> tuple[bool, str | None]:
    if not isinstance(node_states, dict):
        return False, None
    for st in node_states.values():
        if isinstance(st, dict) and st.get("state") == "waiting":
            return True, st.get("reason") or "waiting"
    return False, None


def _run_recency(run: dict[str, Any]) -> tuple[bool, float]:
    timestamp = parse_ts(run.get("timestamp"))
    return bool(run.get("active")), timestamp if timestamp is not None else float("-inf")


# 폴링(3초)마다 같은 문서를 다시 파싱하지 않는다 - (수정 시각, 크기) 가 같으면 앞의 결과를 다시 쓴다(`usage_ledger.record` 와 같은 꼴).
# 스냅숏이 읽는 칸만 들고 있어 run 출력 · 대화 본문이 메모리에 남지 않는다. 결과는 읽기만 한다.
_DOC_CACHE_MAX = 2048
_doc_cache: dict[str, tuple[int, int, Any]] = {}
_RUN_FIELDS = ("run_id", "status", "timestamp", "workspace", "node_states", "chat_session_id", "origin")
_CHAT_FIELDS = ("id", "workspace", "updated_at", "created_at", "turns")


def _run_view(doc: Any) -> Any:
    return {k: doc[k] for k in _RUN_FIELDS if k in doc} if isinstance(doc, dict) else doc


def _chat_view(doc: Any) -> Any:
    if not isinstance(doc, dict):
        return doc
    raw_messages = doc.get("messages")
    messages = [{"role": m.get("role"), "run_id": m.get("run_id"), "text": bool(m.get("text"))}
                for m in (raw_messages if isinstance(raw_messages, (list, tuple)) else ()) if isinstance(m, dict)]
    view = {**{k: doc[k] for k in _CHAT_FIELDS if k in doc}, "messages": messages}
    if doc.get("operator") is not None and doc.get("visibility") != sessions.SHARED:
        # 봇 대화(D587) — 사람의 승인을 기다리는 지시가 있는가 · 서버가 지금 차례를 돌리는가. 상태 점이 `Waiting`(evidence approval) · `Running` 을 말한다
        queue = doc.get("queue") if isinstance(doc.get("queue"), list) else []
        view["awaiting_approval"] = (not doc.get("closed")) and any(isinstance(q, dict) and q.get("approval") != "approved" for q in queue)
        # run 이 붙기 전(시작하는 중)만 이 칸이 말한다 - run 이 붙은 뒤로는 그 run 의 핸들 · 기록이 정본이다(재시작으로 끊긴 차례를 Running 으로 남기지 않는다)
        running = doc.get("running")
        view["operated_running"] = isinstance(running, dict) and not running.get("run_id")
    return view


def _read_view(path: Path, view: Callable[[Any], Any]) -> Any:
    st = path.stat()
    if not stat.S_ISREG(st.st_mode):
        raise IsADirectoryError(path)
    key = str(path)
    hit = _doc_cache.get(key)
    if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
        return hit[2]
    doc = view(run_record.read(path))
    if len(_doc_cache) >= _DOC_CACHE_MAX:
        _doc_cache.clear()
    _doc_cache[key] = (st.st_mtime_ns, st.st_size, doc)
    return doc


def _read_run(path: Path) -> Any:
    return _read_view(path, _run_view)


def _run_files(runs_dir: Path) -> Iterable[tuple[str, os.stat_result]]:
    """`runs/<날짜>/run_<id>/run.json` 과 그 stat - `storage.iter_run_json` 과 같은 훑기 · 같은 순서인데 파일마다 stat 을 한 번만 한다(D642).
    옛 길은 있는지 보고(`exists`) 정렬하며 다시 stat 해 3초 폴링마다 run 하나에 두 번이었다. 훑은 뒤 사라진 파일은 빠진다."""
    yield from storage.iter_run_stats(runs_dir)


# run.json 의 대화 칸(D642) - 읽음 표시(`mark_seen`)가 그 대화에서 돈 run 을 찾으려고 대화를 열 때마다 모든 run.json 을 통째로 다시 읽던 것을, (수정 시각 · 크기)가
# 같은 파일은 앞에 읽은 두 칸(run id · 대화 id)으로 답한다. 못 읽은 파일은 기억하지 않는다(다음에 다시 읽는다).
_RUN_CHAT_MAX = 50_000
_run_chat_cache: dict[str, tuple[int, int, Any, Any]] = {}


def _run_chat(path: str, st: os.stat_result) -> tuple[Any, Any]:
    hit = _run_chat_cache.get(path)
    if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
        return hit[2], hit[3]
    with run_notes.turn:
        hit = _run_chat_cache.get(path)
        if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
            return hit[2], hit[3]
        try:
            doc = run_notes.parse(path, st, mine=_take_run_chat)
        except (OSError, ValueError, UnicodeError):
            return None, None
        if not isinstance(doc, dict):
            return None, None
        _take_run_chat(path, st, doc)
        return doc.get("run_id"), doc.get("chat_session_id")


@run_notes.also
def _take_run_chat(path: str, st: os.stat_result, doc: dict[str, Any]) -> None:
    if len(_run_chat_cache) >= _RUN_CHAT_MAX:
        _run_chat_cache.clear()
    _run_chat_cache[path] = (st.st_mtime_ns, st.st_size, doc.get("run_id"), doc.get("chat_session_id"))


_RUN_RECHECK_SECONDS = 30.0
_index_lock = threading.Lock()


class _RunIndex:
    """최근 실행과 대화별 역참조를 한 뿌리 안에서 함께 갱신한다."""

    def __init__(self):
        self.lock = threading.Lock()
        self.next_scan = 0.0
        self.identity = None
        self.pending: set[Path] = set()
        self.recent: list[tuple[int, str]] = []
        self.by_chat: dict[str, set[str]] = {}
        self.links: dict[str, tuple[str, str]] = {}

    def _link(self, path: str, st: os.stat_result) -> None:
        previous = self.links.pop(path, None)
        if previous:
            sid, rid = previous
            self.by_chat[sid].discard(rid)
        rid, sid = _run_chat(path, st)
        if isinstance(rid, str) and isinstance(sid, str) and sid:
            self.links[path] = (sid, rid)
            self.by_chat.setdefault(sid, set()).add(rid)

    def read(self, directory: Path, sid: str | None) -> tuple[list[Path], tuple[str, ...]]:
        with self.lock:
            with _index_lock:
                pending, self.pending = self.pending, set()
            st = directory.stat()
            identity = (st.st_dev, st.st_ino, getattr(st, "st_birthtime_ns", None))
            if self.identity != identity or time.monotonic() >= self.next_scan:
                self.identity = identity
                self.by_chat.clear()
                self.links.clear()
                recent = []
                for path, st in _run_files(directory):
                    recent.append((st.st_mtime_ns, path))
                    self._link(path, st)
                self.recent = heapq.nlargest(200, recent)
                self.next_scan = time.monotonic() + _RUN_RECHECK_SECONDS
            elif pending:
                recent = {path: stamp for stamp, path in self.recent}
                for path in pending:
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    self._link(str(path), st)
                    recent[str(path)] = st.st_mtime_ns
                self.recent = heapq.nlargest(200, ((stamp, path) for path, stamp in recent.items()))
            return [Path(path) for _, path in self.recent], tuple(self.by_chat.get(sid, ())) if sid else ()


_indexes: OrderedDict[Path, _RunIndex] = OrderedDict()


def run_finished(folder: Path) -> None:
    """완료 훅은 디스크 읽기나 재검증을 기다리지 않고 다음 조회에 바뀐 경로만 넘긴다."""
    with _index_lock:
        index = _indexes.get(folder.parent.parent)
        if index is not None:
            index.pending.add(folder / "run.json")


def _indexed_runs(directory: Path, sid: str | None = None) -> tuple[list[Path], tuple[str, ...]]:
    with _index_lock:
        index = _indexes.get(directory)
        if index is None:
            index = _indexes[directory] = _RunIndex()
        _indexes.move_to_end(directory)
        while len(_indexes) > 8:
            _indexes.popitem(last=False)
    return index.read(directory, sid)


def _read_chat(path: Path) -> Any:
    return _read_view(path, _chat_view)


def snapshot(manager: Any = None, *, root: Path | None = None) -> dict[str, Any]:
    """모든 세션(`chat:` · `run:` · `term:` · `ext:`)의 상태·미읽음과 worktree/project 롤업을 계산한다."""
    base = root or storage.root()
    seen_doc = load_seen(base)
    seen_map: dict[str, str] = seen_doc["seen"]
    unread_map: dict[str, str] = seen_doc["unread"]
    registered_wts, path_bindings, registered_projects = _load_topology(root, shown=True)

    # 1. 승인 대기열(ApprovalQueue pending)
    approval_by_run: dict[str, str] = {}
    if manager is not None and getattr(manager, "approvals", None) is not None:
        try:
            for item in manager.approvals.pending():
                if isinstance(item, dict) and isinstance(item.get("run_id"), str):
                    rid = item["run_id"]
                    approval_by_run.setdefault(rid, item.get("category") or "awaiting_permission")
        except Exception:  # noqa: BLE001
            pass

    # 2. 실행 정보 수집(디스크 + 메모리 핸들 + CLI 하트비트)
    runs_by_id: dict[str, dict[str, Any]] = {}
    chat_to_runs: dict[str, list[str]] = {}
    run_to_chat: dict[str, str] = {}

    disk_runs: list[dict[str, Any]] = []
    runs_dir = base / "runs"
    if runs_dir.is_dir():
        try:
            run_files, _ = _indexed_runs(runs_dir)
        except OSError:
            run_files = []
        for rf in run_files:
            try:
                doc = _read_run(rf)
            except (OSError, ValueError, UnicodeError):
                continue
            if isinstance(doc, dict) and isinstance(doc.get("run_id"), str):
                disk_runs.append(doc)
    if not disk_runs and root is None and not runs_dir.is_dir():
        try:
            for summary in storage.list_runs()[:200]:
                if not isinstance(summary, dict) or not isinstance(summary.get("run_id"), str):
                    continue
                full = storage.get_run(summary["run_id"])
                disk_runs.append(full if isinstance(full, dict) else summary)
        except Exception:  # noqa: BLE001
            pass
    for r in reversed(disk_runs):
        if not isinstance(r, dict):
            continue
        rid = r.get("run_id")
        if not isinstance(rid, str) or not rid:
            continue
        runs_by_id[rid] = {
            "run_id": rid,
            "status": r.get("status"),
            "timestamp": r.get("timestamp"),
            "workspace": r.get("workspace"),
            "node_states": r.get("node_states"),
            "active": False,
            "chat_session_id": r.get("chat_session_id"),
            "origin": r.get("origin"),
        }
        csid = r.get("chat_session_id")
        if isinstance(csid, str) and csid:
            chat_to_runs.setdefault(csid, []).append(rid)
            run_to_chat[rid] = csid

    # 메모리 핸들(살아 있는 실행 + 방금 끝난 실행)
    live_ids: set[str] = set()
    if manager is not None and isinstance(getattr(manager, "handles", None), dict):
        for rid, h in list(manager.handles.items()):
            live_ids.add(rid)
            runner = getattr(h, "runner", None)
            is_done = bool(getattr(h, "done", None) and h.done.is_set())
            res = getattr(h, "result", None) if is_done else None
            csid = getattr(runner, "chat_session_id", None) or (res.get("chat_session_id") if isinstance(res, dict) else None)
            ws = getattr(runner, "workspace", None)
            if ws is None and isinstance(res, dict):
                ws = res.get("workspace")
            node_states = getattr(runner, "node_states", None)
            if not node_states and isinstance(res, dict):
                node_states = res.get("node_states")
            status = (res.get("status") if isinstance(res, dict) else None) or (
                getattr(runner, "status", None) if is_done else "running"
            )
            ts = (res.get("timestamp") if isinstance(res, dict) else None) or runs_by_id.get(rid, {}).get("timestamp") or utc_now()
            runs_by_id[rid] = {
                "run_id": rid,
                "status": status if is_done else "running",
                "timestamp": ts,
                "workspace": str(ws) if ws is not None and not isinstance(ws, dict) else ws,
                "node_states": node_states,
                "active": not is_done,
                "chat_session_id": csid,
                "origin": getattr(runner, "origin", None) or (res.get("origin") if isinstance(res, dict) else None),
            }
            if isinstance(csid, str) and csid:
                if rid not in chat_to_runs.get(csid, ()):
                    chat_to_runs.setdefault(csid, []).append(rid)
                run_to_chat[rid] = csid

    # 디스크 하트비트(CLI 실행)
    try:
        from backend.run_manager import _disk_live_runs

        for d in _disk_live_runs(live_ids):
            if not isinstance(d, dict) or not isinstance(d.get("run_id"), str):
                continue
            rid = d["run_id"]
            runs_by_id[rid] = {
                "run_id": rid,
                "status": "running",
                "timestamp": runs_by_id.get(rid, {}).get("timestamp") or utc_now(),
                "workspace": d.get("workspace") or runs_by_id.get(rid, {}).get("workspace"),
                "node_states": d.get("node_states") or d.get("nodes"),
                "active": True,
                "chat_session_id": runs_by_id.get(rid, {}).get("chat_session_id"),
                "origin": runs_by_id.get(rid, {}).get("origin"),
            }
    except Exception:  # noqa: BLE001
        pass

    # 3. 채팅 세션 수집(`runs/chat/sessions/*.json`) — `list_docs`(mtime 최근 200)와 파일명 끝 200의 합집합을 유지하되
    # 첫 목록에서 실제로 반영된 문서의 경로만 건너뛰어, 중간 예외가 나도 정상 문서를 폴백이 놓치지 않게 한다.
    chat_docs: dict[str, dict[str, Any]] = {}
    doc_paths: dict[int, str] = {}
    seen_chat_paths: set[str] = set()

    def _read_chat_tracking(path: Path) -> Any:
        doc = _read_chat(path)
        if isinstance(doc, dict):
            doc_paths[id(doc)] = os.path.normcase(os.path.abspath(path))
        return doc

    if root is None:
        try:
            for doc in sessions.list_docs(limit=200, read=_read_chat_tracking):
                if not isinstance(doc, dict) or not isinstance(doc.get("id"), str):
                    continue
                sid = doc["id"]
                msgs = doc.get("messages")
                if isinstance(msgs, (list, tuple)):
                    for msg in msgs:
                        if isinstance(msg, dict) and isinstance(msg.get("run_id"), str) and msg["run_id"]:
                            rid = msg["run_id"]
                            if rid not in chat_to_runs.get(sid, ()):
                                chat_to_runs.setdefault(sid, []).append(rid)
                            run_to_chat.setdefault(rid, sid)
                chat_docs[sid] = doc
                tracked = doc_paths.get(id(doc))
                if tracked is not None:
                    seen_chat_paths.add(tracked)
        except Exception:  # noqa: BLE001
            pass
    chat_dir = base / "runs" / "chat" / "sessions"
    if chat_dir.is_dir():
        try:
            with os.scandir(chat_dir) as it:
                paths = sorted(
                    Path(entry.path)
                    for entry in it
                    if Path(entry.name).match("*.json")
                )[-200:]
            for path in paths:
                if os.path.normcase(os.path.abspath(path)) in seen_chat_paths:
                    continue
                try:
                    doc = _read_chat(path)
                except (OSError, ValueError, UnicodeError):
                    continue
                if not isinstance(doc, dict) or not isinstance(doc.get("id"), str):
                    continue
                sid = doc["id"]
                chat_docs.setdefault(sid, doc)
                msgs = doc.get("messages")
                if isinstance(msgs, (list, tuple)):
                    for msg in msgs:
                        if isinstance(msg, dict) and isinstance(msg.get("run_id"), str) and msg["run_id"]:
                            rid = msg["run_id"]
                            if rid not in chat_to_runs.get(sid, ()):
                                chat_to_runs.setdefault(sid, []).append(rid)
                            run_to_chat.setdefault(rid, sid)
        except OSError:
            pass

    # 핸들이나 seen.json 에만 있는 chat 세션도 포함
    for sid in list(chat_to_runs.keys()):
        chat_docs.setdefault(sid, {"id": sid})
    for key in (*seen_map.keys(), *unread_map.keys()):
        if key.startswith("chat:"):
            sid = key[len("chat:"):]
            chat_docs.setdefault(sid, {"id": sid})

    ledger_by_key = _collect_ledger_sessions(base)
    for key in ledger_by_key:
        if key.startswith("chat:"):
            sid = key[len("chat:"):]
            chat_docs.setdefault(sid, {"id": sid})

    session_rows: dict[str, dict[str, Any]] = {}

    # 4. `chat:<session_id>` 평가
    for sid, doc in chat_docs.items():
        skey = chat_key(sid)
        if not valid_session_key(skey):
            continue
        linked_rids = chat_to_runs.get(sid, [])
        # 핸들·저장 메시지를 합친 순서는 시간순이 아니다. 활성 여부 뒤 실제 시각으로 고른다.
        chosen_run = max(
            (runs_by_id[rid] for rid in reversed(linked_rids) if rid in runs_by_id),
            key=_run_recency,
            default=None,
        )

        ws = doc.get("workspace") or (chosen_run.get("workspace") if chosen_run else None)
        wt_id, proj_id = _resolve_workspace(ws, registered_wts, path_bindings)
        # 원장은 보조 신호다 — 연결된 run(핸들 · run.json · 하트비트)이 있으면 그 기록이 정본이라 원장의 낡은 열린 턴이 끝난 run 을 덮지 않는다
        ledger = ledger_by_key.get(skey, {}) if chosen_run is None else {}

        rid = chosen_run["run_id"] if chosen_run else None
        rkey = run_key(rid) if rid else None
        app_pending = bool(rid and rid in approval_by_run)
        app_reason = approval_by_run.get(rid) if rid else None
        if not app_pending and doc.get("awaiting_approval") is True:
            # 봇 대화(D587)의 지시가 사람의 시작 승인을 기다린다 — run 이 아직 없어도 볼 일이 있다
            app_pending, app_reason = True, "start_approval"
        r_waiting, r_wait_reason = _extract_run_waiting(chosen_run.get("node_states") if chosen_run else None)
        r_active = bool((chosen_run and chosen_run.get("active")) or ledger.get("turn_active") or doc.get("operated_running") is True)
        r_status = (chosen_run.get("status") if chosen_run else None) or ledger.get("run_status")
        since = (
            (chosen_run.get("timestamp") if chosen_run else None)
            or ledger.get("completed_at")
            or ledger.get("since")
            or doc.get("updated_at")
            or doc.get("created_at")
        )
        completed_at = (
            (chosen_run.get("timestamp") if chosen_run and not r_active else None)
            or ledger.get("completed_at")
            or doc.get("updated_at")
        )
        # chat 세션 또는 그 마지막 run 에 대한 읽음·미읽음 표시 결합
        marked_unread = skey in unread_map or bool(rkey and rkey in unread_map and skey not in seen_map)
        eff_seen = seen_map.get(skey)
        if rkey and rkey in seen_map:
            eff_seen = _later_iso(eff_seen, seen_map[rkey])
        raw_messages = doc.get("messages")
        has_turn = bool(
            ledger.get("has_completed_turn")
            or any(isinstance(m, dict) and m.get("role") == "assistant" and m.get("text")
                   for m in (raw_messages if isinstance(raw_messages, (list, tuple)) else ()))
            or (doc.get("turns") or 0) > 0
        )

        row = evaluate_session(
            approval_pending=app_pending,
            approval_reason=app_reason,
            run_waiting=r_waiting,
            run_waiting_reason=r_wait_reason,
            run_active=r_active,
            run_status=r_status,
            completed_at=completed_at,
            since=since,
            seen_at=eff_seen,
            marked_unread=marked_unread,
            has_completed_turn=has_turn if (marked_unread or r_status in COMPLETED_STATUSES) else False,
            worktree_id=wt_id,
        )
        if proj_id:
            row["project_id"] = proj_id
        session_rows[skey] = row

    # 5. `run:<run_id>` 평가
    for key in (*seen_map.keys(), *unread_map.keys(), *ledger_by_key.keys()):
        if key.startswith("run:"):
            rid_part = key[len("run:"):].split("/", 1)[0]
            runs_by_id.setdefault(rid_part, {"run_id": rid_part, "status": None, "timestamp": None, "active": False})

    for rid, rinfo in runs_by_id.items():
        rkey = run_key(rid)
        if not valid_session_key(rkey):
            continue
        ws = rinfo.get("workspace")
        wt_id, proj_id = _resolve_workspace(ws, registered_wts, path_bindings)
        # 원장은 run 기록(run.json · 핸들 · 하트비트)이 상태를 말하지 않는 run 에만 쓴다 — 낡은 열린 턴이 끝난 run 을 Running 으로 덮지 않게
        ledger = ledger_by_key.get(rkey, {}) if not (rinfo.get("status") or rinfo.get("active")) else {}

        app_pending = rid in approval_by_run
        app_reason = approval_by_run.get(rid)
        r_waiting, r_wait_reason = _extract_run_waiting(rinfo.get("node_states"))
        r_active = bool(rinfo.get("active") or ledger.get("turn_active"))
        r_status = rinfo.get("status") or ledger.get("run_status")
        since = rinfo.get("timestamp") or ledger.get("completed_at") or ledger.get("since")
        completed_at = (rinfo.get("timestamp") if not r_active else None) or ledger.get("completed_at")

        csid = run_to_chat.get(rid)
        ckey = chat_key(csid) if csid else None
        marked_unread = rkey in unread_map or bool(ckey and ckey in unread_map and rkey not in seen_map)
        eff_seen = seen_map.get(rkey)
        if ckey and ckey in seen_map:
            eff_seen = _later_iso(eff_seen, seen_map[ckey])

        row = evaluate_session(
            approval_pending=app_pending,
            approval_reason=app_reason,
            run_waiting=r_waiting,
            run_waiting_reason=r_wait_reason,
            run_active=r_active,
            run_status=r_status,
            completed_at=completed_at,
            since=since,
            seen_at=eff_seen,
            marked_unread=marked_unread,
            has_completed_turn=bool(ledger.get("has_completed_turn")),
            worktree_id=wt_id,
        )
        if proj_id:
            row["project_id"] = proj_id
        session_rows[rkey] = row

    # 6. `term:<terminal_id>` 평가(대화형 터미널: `run_id is None`)
    try:
        from backend.terminal import registry as term_registry
        from backend.terminal.session import is_login

        term_items = list(getattr(term_registry, "_by_id", {}).values())
    except Exception:  # noqa: BLE001
        term_items = []

    seen_term_ids: set[str] = set()
    for s in term_items:
        if is_login(s):
            continue
        tid = getattr(s, "id", None)
        if not isinstance(tid, str) or not tid:
            continue
        # run 의 PTY 노드가 띄운 터미널은 해당 run 의 상태가 정본이나, 대화상자/훅 신호가 있으면 보조로도 평가
        tkey = term_key(tid)
        if not valid_session_key(tkey):
            continue
        seen_term_ids.add(tid)
        alive = bool(getattr(s, "alive", False))
        buf = s.buffer() if alive and hasattr(s, "buffer") else ""
        cols = getattr(s, "cols", 120)
        rows = getattr(s, "rows", 32)
        scr_waiting = alive and terminal_screen_waiting(buf, cols=cols, rows=rows)
        hk_working = alive and getattr(s, "turn", None) == "working"
        wt_id, proj_id = _resolve_workspace(getattr(s, "cwd", None), registered_wts, path_bindings)
        started = getattr(s, "started_at", None)
        since_iso = (
            datetime.fromtimestamp(float(started), tz=timezone.utc).isoformat()
            if isinstance(started, (int, float))
            else None
        )
        # 터미널 화면 추정은 결코 Done 을 만들지 않는다(D116)
        row = evaluate_session(
            screen_waiting=scr_waiting,
            hook_working=hk_working,
            since=since_iso,
            seen_at=seen_map.get(tkey),
            marked_unread=tkey in unread_map,
            worktree_id=wt_id,
        )
        if proj_id:
            row["project_id"] = proj_id
        session_rows[tkey] = row

        # run 에 속한 터미널이 대화상자 대기 중이면 해당 run 세션도 Waiting(screen) 반영 가능(상위 우선순위가 없을 때)
        trun_id = getattr(s, "run_id", None)
        if isinstance(trun_id, str) and trun_id and scr_waiting:
            rk = run_key(trun_id)
            existing = session_rows.get(rk)
            if existing and existing.get("state") not in ("Waiting",):
                updated = evaluate_session(
                    screen_waiting=True,
                    run_active=existing.get("state") == "Running",
                    since=existing.get("since"),
                    seen_at=seen_map.get(rk),
                    marked_unread=rk in unread_map,
                    worktree_id=existing.get("worktree_id"),
                )
                if existing.get("project_id"):
                    updated["project_id"] = existing["project_id"]
                session_rows[rk] = updated

    for key in (*seen_map.keys(), *unread_map.keys(), *ledger_by_key.keys()):
        if key.startswith("term:"):
            tid = key[len("term:"):]
            if tid not in seen_term_ids and valid_session_key(key):
                # 원장의 열린 턴(턴 시작 뒤 끝이 없음)은 터미널 훅 근거다. 살아 있는 터미널처럼 턴 끝으로 Done 을 만들지는 않는다
                ledger = ledger_by_key.get(key, {})
                session_rows[key] = evaluate_session(
                    hook_working=bool(ledger.get("turn_active")),
                    since=ledger.get("since"),
                    seen_at=seen_map.get(key),
                    marked_unread=key in unread_map,
                )

    # 7. `ext:<conn>/<key>` 평가(위임 Task 및 외부 세션)
    try:
        from backend import tasks

        task_list = tasks.shared_tasks()[:100]
    except Exception:  # noqa: BLE001
        task_list = []
    if isinstance(task_list, dict):
        task_rows = task_list.get("tasks") or []
    elif isinstance(task_list, list):
        task_rows = task_list
    else:
        task_rows = []

    for t in task_rows:
        if not isinstance(t, dict):
            continue
        tid = t.get("task_id") or t.get("id")
        conn = t.get("connection") or (t.get("source") or {}).get("connection") or "local"
        if not isinstance(tid, str) or not tid or not isinstance(conn, str) or not conn:
            continue
        ekey = ext_key(conn, tid)
        if not valid_session_key(ekey):
            continue
        tstatus = str(t.get("status") or "").strip().lower()
        wt_id, proj_id = _resolve_workspace(t.get("workspace"), registered_wts, path_bindings)
        app_pending = tstatus in ("pending", "requested", "needs_cost_approval", "awaiting_approval")
        r_active = tstatus == "running"
        r_status = (
            "completed" if tstatus in ("completed", "done")
            else "failed" if tstatus in ("failed", "error")
            else "stopped" if tstatus in ("stopped", "withdrawn", "cancelled")
            else None
        )
        since = t.get("completed_at") or t.get("updated_at") or t.get("created_at")
        completed_at = t.get("completed_at") or (t.get("updated_at") if r_status else None)
        row = evaluate_session(
            approval_pending=app_pending,
            approval_reason=tstatus if app_pending else None,
            run_waiting=tstatus == "waiting",
            run_waiting_reason="waiting" if tstatus == "waiting" else None,
            run_active=r_active,
            run_status=r_status,
            completed_at=completed_at,
            since=since,
            seen_at=seen_map.get(ekey),
            marked_unread=ekey in unread_map,
            worktree_id=wt_id,
        )
        if proj_id:
            row["project_id"] = proj_id
        session_rows[ekey] = row

    for key in (*seen_map.keys(), *unread_map.keys(), *ledger_by_key.keys()):
        if key.startswith("ext:") and key not in session_rows and valid_session_key(key):
            ledger = ledger_by_key.get(key, {})
            session_rows[key] = evaluate_session(
                run_active=bool(ledger.get("turn_active")),
                run_status=ledger.get("run_status"),
                completed_at=ledger.get("completed_at"),
                since=ledger.get("since"),
                seen_at=seen_map.get(key),
                marked_unread=key in unread_map,
                has_completed_turn=bool(ledger.get("has_completed_turn")),
            )

    # worktree / project 롤업 계산 후 세션 엔트리에서 내부 보조 키(`project_id`) 정리
    worktrees_rollup = rollup_worktrees(session_rows, registered_worktrees=registered_wts)
    projects_rollup = rollup_projects(worktrees_rollup, registered_projects=registered_projects)
    clean_sessions: dict[str, dict[str, Any]] = {}
    for key, row in session_rows.items():
        clean_sessions[key] = {
            "state": row.get("state"),
            "unread": bool(row.get("unread")),
            "since": row.get("since"),
            "worktree_id": row.get("worktree_id"),
            "evidence": row.get("evidence") or "none",
            "reason": row.get("reason"),
        }

    return {
        "sessions": clean_sessions,
        "worktrees": worktrees_rollup,
        "projects": projects_rollup,
    }


def _load_chat_doc(sid: str, base: Path, *, explicit_root: bool) -> dict[str, Any] | None:
    """채팅 보관 문서 한 편 — id 가 보관함의 세션 문법(`sessions.valid_sid`)이고 해석한 경로가 보관함 안일 때만 읽는다(D117).

    세션 열쇠 문법(`valid_session_key`)은 `chat:../x` 도 받으므로 id 를 경로에 넣기 전에 여기서 다시 거른다. 기본 뿌리는
    `sessions.load_doc` 이 같은 판정으로 읽고, 명시 뿌리와 그 폴백은 `safepath.child` 로 보관함 안인지 확인한다.
    """
    if not sessions.valid_sid(sid):
        return None
    doc = None if explicit_root else sessions.load_doc(sid)
    if doc is None:
        path = safepath.child(base / "runs" / "chat" / "sessions", sid, ".json")
        if path is None or not path.is_file():
            return None
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return None
    return doc if isinstance(doc, dict) else None


def mark_seen(
    key: str,
    *,
    unread: bool = False,
    since: str | None = None,
    manager: Any = None,
    now: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """세션을 읽음(`unread=False`) 또는 미읽음(`unread=True`)으로 기록하고 갱신된 상태를 돌려준다."""
    if not valid_session_key(key):
        raise ValueError("Invalid session key")
    if not isinstance(unread, bool):
        raise ValueError("unread must be true or false")

    base = root or storage.root()
    stamp = _later_iso(now or utc_now(), since) or utc_now()

    # chat:<sid> 를 읽음/미읽음 처리할 때 연결된 run:<rid> 와 어긋나지 않게 함께 정리
    linked_run_keys: list[str] = []
    if key.startswith("chat:"):
        sid = key[len("chat:"):]
        try:
            doc = _load_chat_doc(sid, base, explicit_root=root is not None)
            if isinstance(doc, dict):
                for msg in doc.get("messages") or ():
                    if isinstance(msg, dict) and isinstance(msg.get("run_id"), str) and msg["run_id"]:
                        linked_run_keys.append(run_key(msg["run_id"]))
        except Exception:  # noqa: BLE001
            pass
        runs_dir = base / "runs"
        if runs_dir.is_dir():
            try:
                _, linked = _indexed_runs(runs_dir, sid)
                linked_run_keys.extend(run_key(rid) for rid in linked)
            except FileNotFoundError:
                pass
        if manager is not None and isinstance(getattr(manager, "handles", None), dict):
            for rid, h in list(manager.handles.items()):
                runner = getattr(h, "runner", None)
                if getattr(runner, "chat_session_id", None) == sid:
                    linked_run_keys.append(run_key(rid))

    path = seen_path(base)
    lock = _seen_lock_path(base)
    with filelock.exclusive(lock):
        doc = load_seen(base, for_write=True)
        if unread:
            doc["seen"].pop(key, None)
            for rk in linked_run_keys:
                doc["seen"].pop(rk, None)
            doc["unread"][key] = stamp
        else:
            doc["unread"].pop(key, None)
            for rk in linked_run_keys:
                doc["unread"].pop(rk, None)
            doc["seen"][key] = stamp
        atomic_io.write_json(path, doc)

    updated_snap = snapshot(manager, root=base)
    session_state = updated_snap["sessions"].get(key) or {
        "state": None,
        "unread": bool(unread),
        "since": since,
        "worktree_id": None,
        "evidence": "none",
        "reason": None,
    }
    return {
        "ok": True,
        "key": key,
        "unread": bool(session_state["unread"]),
        "state": session_state["state"],
        "seen_at": None if unread else stamp,
        "session": session_state,
    }
