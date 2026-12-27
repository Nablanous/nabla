"""Tasks 보드(D590) — 사람이 에이전트 하나와 Agent Team 에 맡긴 일을 한곳에서 빠르게 보는 읽기 전용 묶음.

새로 저장하지 않는다. 이미 있는 기록 셋을 읽어 일 하나(`ref`)로 묶는다(불변식 5 — `runs/` 는 읽기만 한다):

    task_<32hex>   위임 Task(`inbox/tasks/<id>.json`, backend/tasks.py) — 후속 사슬(`parent_task`)의 뿌리. 후속은 같은 일의 run 기록에 선다.
                   엔진 스레드에서 도는 Task(D651 3단계)는 run.json 이 없다 - 그 기록 줄은 Task 의 run 줄(`engine`)로 서고 `links.thread_id` 가 Chat 에서 열 스레드다
    chat-<id>      로스터 에이전트 · 팀과의 Chat 대화(`runs/chat/sessions/<id>.json`) — 턴마다의 run(run.json 의 `chat_session_id`)이 기록이다
    run-<id>       사람이 돌린 run(Studio · Agent Hub · CLI · Routine) 의 재개 사슬(`resumed_from`)의 뿌리 — 재개가 같은 일의 재시도다

한 run 은 한 일에만 든다 — `origin.task_id` 가 있으면 그 Task, 아니면 `chat_session_id` 가 있으면 그 대화, 아니면 그 run 의 사슬이다. 빠지는 것: Del 의 설계 턴(`platform_agent` ·
Del 과의 대화), 공유 세션(D582 — `sessions.list_summaries` 가 이미 뺀다), 턴이 없는 빈 대화.

상태 낱말과 급한 차례는 세션 상태(D169)를 따른다(`waiting` 이 이긴다). 프로젝트 귀속은 세션 상태의 경로 규칙 그대로다(`session_state._load_topology` · `_resolve_workspace` —
등록 클론 · worktree 원장, git 호출 0) — 같은 규칙을 두 벌로 두지 않으려고 그 함수를 부른다. 위임 Task 는 `GET /api/tasks` 와 같은 읽기를 지난다(`tasks.expire_due` ·
`tasks.refresh_task` — 기한이 지난 기다림은 읽을 때 닫히는 D472 · D551 의 규칙 그대로).

이 모듈은 FastAPI 를 모른다. 라우트는 `backend/task_board_api.py`, CLI 는 `backend/task_board_cli.py` 다. 오류 문장은 영어이고 요청의 값을 되비추지 않는다.

**정본 계약(D597, `schema: nabla.task_board/1`).** 목록 · 상세의 한 줄은 사람의 화면 · CLI · MCP 의 연결 범위 읽기 · 다른 에이전트가 같이 읽는 꼴이다(PRD §15).
줄마다 안정 ref · 범위(`scope`) · 맡은 쪽 · 상태 낱말과 그 묶음(`phase` · `outcome`) · 막힘(`blocked`) · 도는 단계(`step`) · 의존(`depends_on`) · 시각 · 마지막 행위자 · 잇는 기록(`links`) ·
결과 · 변경 표지(`revision`)가 선다. 새 칸은 여기서 더하고 지우지 않는다 - 읽는 쪽은 모르는 칸을 건너뛴다.

**범위(scope).** 조직 · 조직 Workspace 의 프로젝트 배정(C3 · D547)은 팀 층만 안다. 코어는 비공개 모듈(`backend.tenancy*`)을 import 하지 않고 등록표(`register_scopes`) 하나를 둔다 -
팀 층(`backend/tenancy_task_scopes.py`, `tenancy_api` 가 읽는다)이 판정을 꽂는다. 꽂은 것이 없으면 Pro 가 아닌 설치(Free · 공개판)는 조직이 없으므로 모두 personal 이고, Pro 인데 판정이 없으면
프로젝트의 일은 `unresolved` 다 - 조직의 일을 개인 목록에 섞지 않는다.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import functools
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from backend import agent_ids, projects, run_record, run_notes, sessions, storage, swarm, task_threads, tasks
from backend.textcut import cut_at_token

SCHEMA = "nabla.task_board/1"
KINDS = ("all", "personal", "team")
SOURCES = ("delegated", "chat", "run")
# 상태 낱말 - 앞의 다섯은 세션 상태(D169)의 상태와 같은 차례다. 급한 것이 큰 값이다
STATUSES = ("waiting", "failed", "running", "not_started", "done", "stopped", "declined", "withdrawn")
URGENCY = {"waiting": 7, "failed": 6, "running": 5, "not_started": 4, "done": 3, "stopped": 2, "declined": 1, "withdrawn": 1}
LIVE = frozenset({"waiting", "running"})
IN_PROGRESS = frozenset({"waiting", "running", "not_started"})
WAITING_ON = ("approval", "cost_approval", "run_request", "permission", "review")
NO_PROJECT = "none"
# 묶음 - 앞이 `IN_PROGRESS`, 뒤가 나머지(끝난 일). 끝난 일의 `outcome` 이 성공과 실패 · 멈춤 · 거절 · 철회 · 만료를 가른다
PHASES = ("in_progress", "done")
OUTCOMES = {"done": "succeeded", "failed": "failed", "stopped": "stopped", "declined": "declined", "withdrawn": "withdrawn"}
SCOPE_FILTERS = ("all", "personal", "workspace")
SCOPE_KINDS = ("personal", "workspace", "unresolved")
BLOCKED_REASONS = (*WAITING_ON, "start_error")

# 범위(설계 기본값 - 잰 값이 아니다). 오래된 일은 Runs 탭이 맡는다
RUN_SCAN = 600            # 최근에 바뀐 run.json
CHAT_SCAN = 200           # 최근 대화
LIST_DEFAULT = 300
LIST_MAX = 500
CHAIN_MAX = 50            # 사슬을 따라 오르는 걸음의 상한(고리 · 손상 대비)
TITLE_CHARS = 160
PREVIEW_CHARS = 240
RESULT_CHARS = 16_000
OUTPUT_PREVIEW_CHARS = 1_200
ERROR_CHARS = 500
STEP_MAX = 64

FAILED_RUN = frozenset({"failed", "timeout", "aborted_budget", "verification_failed", "parse_error", "error"})
ROUTINE_SOURCES = frozenset({"automation", "routine"})
_CHAT_QUESTION = "[현재 질문]"
_REF = re.compile(r"^(task_[0-9a-f]{32}|chat-[A-Za-z0-9][A-Za-z0-9_.-]{0,127}|run-[A-Za-z0-9][A-Za-z0-9_-]{0,63})$")
_TEAM_ID = re.compile(r"^[A-Za-z0-9가-힣_\-.]{1,80}$")
_PROJECT_ID = re.compile(r"^[0-9a-f]{16}$")
_HEX = frozenset("0123456789abcdef")
_CURSOR_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
CURSOR_VERSION = 1
CURSOR_CHARS = 400        # 커서는 마지막으로 준 줄의 (정렬 값, ref) 하나다 - ref 가 상한(chat- + 128자)이어도 이 안에 든다


class BoardError(Exception):
    status = 400


class Invalid(BoardError):
    status = 400


class NotFound(BoardError):
    status = 404


def valid_ref(ref: Any) -> bool:
    return isinstance(ref, str) and bool(_REF.fullmatch(ref))


def valid_org_id(value: Any) -> bool:
    """`org_` + 소문자 16진 32자(`tenancy.valid_id` 와 같은 꼴 - 그 모듈은 비공개라 코어가 부르지 않는다)."""
    return isinstance(value, str) and len(value) == 36 and value.startswith("org_") and set(value[4:]) <= _HEX


# ── 작은 도움 ─────────────────────────────────────────────────────────
def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _epoch(value: Any) -> Optional[float]:
    """ISO(UTC `Z` · 시차 · 시차 없는 지역 시각) · epoch 초 → epoch 초. 원본마다 시각의 꼴이 다르다(Task 는 UTC, 대화 · run 은 지역 시각)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    text = _str(value)
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    try:
        # 시차 없는 값은 지역 시각으로 읽는다(`datetime.now().isoformat()` · `time.strftime`). Windows 는 그 바꿈을 OS 에 맡겨 1970 앞 · 아주 먼 시각에서
        # 예외를 낸다 - 모르는 시각이다(파일 하나의 시각이 보드 전체를 500 으로 만들거나 `since` 가 400 대신 500 이 되지 않게, Codex #427 7차 1)
        return moment.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _iso(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _first_line(text: Any, limit: int = TITLE_CHARS) -> str:
    raw = text if isinstance(text, str) else ""
    for line in raw.splitlines():
        line = line.strip()
        if line:
            return cut_at_token(line, limit)[0]
    return ""


def _question(query: Any) -> str:
    """run 의 질의 → 사람이 맡긴 글. 멀티턴 Chat 은 앞 대화를 실은 머리 뒤의 `[현재 질문]` 이 그 턴의 글이다(`storage.query_snippet` 과 같은 규칙)."""
    q = query if isinstance(query, str) else ""
    if _CHAT_QUESTION in q:
        q = q.split(_CHAT_QUESTION, 1)[1]
    return _first_line(q)


def _cut(text: Any, limit: int) -> tuple[str, bool]:
    if not isinstance(text, str) or not text:
        return "", False
    return cut_at_token(text, limit)


def _workspace_path(value: Any) -> Optional[str]:
    """run.json · 하트비트의 작업 폴더 - 시대별로 문자열이거나 `{path, …}` 다(불변식 5, `.get` 폴백)."""
    if isinstance(value, dict):
        value = value.get("path")
    text = _str(value)
    return text or None


def _folder_name(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    parts = [p for p in re.split(r"[\\/]+", path) if p]
    return parts[-1] if parts else path


# ── run 의 작은 보기 ────────────────────────────────────────────────────
# 폴링(4초)마다 같은 run.json 을 다시 파싱하지 않는다 - (수정 시각, 크기)가 같으면 앞의 보기를 다시 쓴다(`session_state._read_view` 와 같은 꼴). 보기는 목록이 읽는 칸만 들고
# 출력 전문 · 프롬프트는 들지 않는다. 결과는 읽기만 한다
_VIEW_CACHE_MAX = 4096
_view_cache: dict[str, tuple[int, int, dict[str, Any]]] = {}
_view_lock = threading.Lock()


def _nodes_of(structure: Any) -> list[dict[str, Any]]:
    graph = _obj(_obj(structure).get("graph"))
    out = []
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            continue
        role = _obj(node.get("role"))
        out.append({"id": node["id"], "agent": _str(node.get("agent_ref")) or None,
                    "role": _str(swarm.lead_title(role.get("title")) if swarm.is_swarm(node) else role.get("title")) or None, "kind": _str(node.get("kind")) or None,
                    "worktree": _obj(node.get("workspace")).get("mode") == "worktree"})
        if len(out) >= STEP_MAX:
            break
    return out


def _waiting_reason(node_states: Any) -> Optional[str]:
    """노드 상태 → 기다림의 종류. 권한 요청은 `permission`, 사람 노드의 입력 · 검토는 `review`, 그 밖의 기다림도 `review` 로 읽는다."""
    for state in _obj(node_states).values():
        if isinstance(state, dict) and state.get("state") == "waiting":
            return "permission" if state.get("reason") == "awaiting_permission" else "review"
    return None


def _execution_evidence(node_executions: Any, nodes: list[dict[str, Any]]) -> tuple[list[str], list[str], list[str]]:
    """실제 실행 기록(`node_executions[]`, skipped 제외)에서만 실행된 에이전트 · 모델 · 서브모델 증거를 추출한다.

    구조의 `nodes` 는 실행된 노드 id(`ex["node"]`)의 `agent_ref` 를 풀어내는 조회표로만 쓰며,
    모델 증거가 없는 사전 실패와 skipped 는 실행 주체로 세지 않는다.
    """
    node_agents: dict[str, str] = {}
    for n in nodes or []:
        if isinstance(n, dict) and isinstance(n.get("id"), str) and isinstance(n.get("agent"), str) and n["agent"]:
            node_agents[n["id"]] = n["agent"]
    executed_agents: list[str] = []
    executed_models: list[str] = []
    executed_submodels: list[str] = []
    for ex in node_executions or []:
        if not isinstance(ex, dict) or ex.get("status") == "skipped":
            continue
        mref = _obj(ex.get("model_ref"))
        mid = _str(ex.get("model")) or _str(mref.get("id")) or _str(ex.get("model_id"))
        sub = _str(mref.get("submodel")) or _str(ex.get("submodel"))
        if not mid and not sub:
            continue
        nid = _str(ex.get("node")) or _str(ex.get("node_id"))
        aid = _str(ex.get("agent_id")) or _str(ex.get("agent_ref")) or (node_agents.get(nid) if nid else "")
        if aid and aid not in executed_agents:
            executed_agents.append(aid)
        if mid and mid not in executed_models:
            executed_models.append(mid)
        if sub and sub not in executed_submodels:
            executed_submodels.append(sub)
    return executed_agents, executed_models, executed_submodels


def run_view(doc: Any) -> Optional[dict[str, Any]]:
    """run.json(또는 끝난 핸들의 결과) → 목록이 읽는 칸만. 객체가 아니거나 run id 가 없으면 None."""
    if not isinstance(doc, dict) or not storage.valid_run_id(doc.get("run_id")):
        return None
    structure = _obj(doc.get("structure"))
    meta = _obj(structure.get("meta"))
    nodes = _nodes_of(structure)
    origin = _obj(doc.get("origin"))
    outcome = _obj(doc.get("outcome"))
    final = doc.get("final_output") if isinstance(doc.get("final_output"), str) else ""
    preview, _ = _cut(final.strip(), PREVIEW_CHARS)
    artifacts = doc.get("artifacts") if isinstance(doc.get("artifacts"), list) else []
    unresolved = outcome.get("unresolved")
    resumed = doc.get("resumed_from")
    executed_agents, executed_models, executed_submodels = _execution_evidence(doc.get("node_executions"), nodes)
    return {
        "run_id": doc["run_id"],
        "timestamp": _epoch(doc.get("timestamp")),
        "status": _str(doc.get("status")) or None,
        "title": _question(doc.get("query")),
        "workspace": _workspace_path(doc.get("workspace")),
        "chat_session_id": doc.get("chat_session_id") if sessions.valid_sid(doc.get("chat_session_id")) else None,
        "task_id": origin.get("task_id") if isinstance(origin.get("task_id"), str) else None,
        "automation_id": origin.get("automation_id") if isinstance(origin.get("automation_id"), str) else None,
        "resumed_from": resumed if storage.valid_run_id(resumed) else None,
        "resumed_invalid": bool(resumed) and not storage.valid_run_id(resumed),
        "source": _str(doc.get("source")) or None,
        "platform_agent": _str(doc.get("platform_agent")) or None,
        "meta_id": _str(meta.get("id")) or None,
        "meta_name": _str(meta.get("name")) or None,
        "nodes": nodes,
        "executed_agents": executed_agents,
        "executed_models": executed_models,
        "executed_submodels": executed_submodels,
        "has_output": bool(final.strip()),
        "preview": preview,
        "artifacts": len(artifacts),
        "unresolved": len(unresolved) if isinstance(unresolved, list) else 0,
        "waiting": None,
        "live": False,
    }


def _view_of(doc: Any, st: os.stat_result) -> Optional[dict[str, Any]]:
    view = run_view(doc)
    if view is not None and view["timestamp"] is None:
        view["timestamp"] = st.st_mtime
    return view


def _parse_view(path: Path, st: os.stat_result) -> Optional[dict[str, Any]]:
    """run.json 하나를 파싱한 보기(캐시는 부르는 쪽 몫). 못 읽으면 None."""
    try:
        with run_notes.turn:
            doc = run_notes.parse(str(path), st, mine=_take_view)
    except (OSError, ValueError, UnicodeError):
        return None
    return _view_of(doc, st)


def _keep_view(key: str, st: os.stat_result, view: dict[str, Any]) -> None:
    with _view_lock:
        if len(_view_cache) >= _VIEW_CACHE_MAX:
            _view_cache.clear()
        _view_cache[key] = (st.st_mtime_ns, st.st_size, view)


@run_notes.also
def _take_view(key: str, st: os.stat_result, doc: dict[str, Any]) -> None:
    if len(_view_cache) >= _VIEW_CACHE_MAX:          # 보드의 창 밖 run 이 창 안의 보기를 밀어내지 않는다
        return
    view = _view_of(doc, st)
    if view is not None:
        _keep_view(key, st, view)


def _view_hit(key: str, st: os.stat_result) -> Optional[dict[str, Any]]:
    with _view_lock:
        hit = _view_cache.get(key)
    return hit[2] if hit and hit[:2] == (st.st_mtime_ns, st.st_size) else None


def _read_view(path: Path, st: Optional[os.stat_result] = None) -> Optional[dict[str, Any]]:
    """run 하나의 보기. `st` 는 훑으며 이미 잰 것(`_run_files`)이고 없으면 여기서 잰다."""
    try:
        st = st or path.stat()
    except OSError:
        return None
    key = str(path)
    view = _view_hit(key, st)
    if view is not None:
        return view
    with run_notes.turn:
        view = _view_hit(key, st)                    # 기다리는 사이 다른 읽기가 뽑아 두었을 수 있다
        if view is None:
            view = _parse_view(path, st)
            if view is not None:
                _keep_view(key, st, view)
        return view


def _outside_view(key: str, st: os.stat_result) -> Optional[dict[str, Any]]:
    """창 밖의 run 의 보기 - 위임 Task 의 실행 주체 · 재개 사슬이 읽는다. 기억에 자리가 있을 때만 남아(`_take_view`) 창 안의 보기를 밀어내지 않는다."""
    view = _view_hit(key, st)
    if view is not None:
        return view
    with run_notes.turn:
        view = _view_hit(key, st)
        if view is not None:
            return view
        try:
            doc = run_notes.parse(key, st)
        except (OSError, ValueError, UnicodeError):
            return None
    return _view_hit(key, st) or _view_of(doc, st)


def _chat_marked(view: Mapping[str, Any]) -> bool:
    """run 하나가 스스로 대화의 것이라고 말하는가 - 대화 차례 · Del 턴 · 옛 chat 출처 · 깨진 재개 참조. 계보 판정(`_chat_lineage`)의 한 걸음과 같은 표지다."""
    return bool(view.get("chat_session_id") or view.get("platform_agent") or view.get("source") == "chat" or view.get("resumed_invalid"))


# 동료 판의 run 창(D601 개정 1) - 그 사람에게 보일 수 있는 run 만 세려면 창 밖 run 의 폴더도 알아야 한다. 보기 전체가 아니라 (폴더, 대화의 표지)만 따로 기억한다
# (수정 시각 · 크기가 같으면 다시 파싱하지 않는다) - 창 밖의 run 이 보기 캐시(`_VIEW_CACHE_MAX`)를 밀어내 주인의 폴링이 다시 파싱하게 되지 않게
_KEY_CACHE_MAX = 65536
_MemberKey = tuple[str, Optional[str], bool, Optional[str]]
_key_cache: dict[str, tuple[int, int, Optional[_MemberKey]]] = {}


def _small_key(view: Mapping[str, Any]) -> _MemberKey:
    return view["run_id"], view.get("workspace"), _chat_marked(view), view.get("resumed_from")


def _member_key(path: Path) -> Optional[_MemberKey]:
    """run.json 하나의 (run id, 작업 폴더, 대화의 표지, 재개한 앞 run) - 동료의 창을 고르는 데만 쓴다. 못 읽으면 None."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = str(path)
    with _view_lock:
        hit = _view_cache.get(key)
        small = _key_cache.get(key)
    if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
        return _small_key(hit[2])
    if small and small[:2] == (st.st_mtime_ns, st.st_size):
        return small[2]
    view = _parse_view(path, st)
    found = None if view is None else _small_key(view)
    with _view_lock:
        if len(_key_cache) >= _KEY_CACHE_MAX:
            _key_cache.clear()
        _key_cache[key] = (st.st_mtime_ns, st.st_size, found)
    return found


def _run_files(root: Path) -> list[tuple[str, os.stat_result]]:
    """`runs/` 의 run.json 과 그 stat - 수정 시각의 새 순."""
    return sorted(storage.iter_run_stats(root / "runs"), key=lambda item: item[1].st_mtime, reverse=True)


def _scan_runs(root: Path, limit: int = RUN_SCAN, files: Optional[list[tuple[str, os.stat_result]]] = None) -> dict[str, dict[str, Any]]:
    """최근 `limit` 개의 보기. `files` 는 이미 훑은 것(`_run_files`)이고 없으면 여기서 훑는다."""
    out: dict[str, dict[str, Any]] = {}
    for path, st in (_run_files(root) if files is None else files)[:limit]:
        view = _read_view(Path(path), st)
        if view is not None:
            out[view["run_id"]] = view
    return out


def _walked_views(files: list[tuple[str, os.stat_result]]) -> Callable[[str], Optional[dict[str, Any]]]:
    """주인의 판이 창 밖의 run 을 id 로 읽는 길 - 이번에 훑은 파일과 그 stat 으로 찾는다. id 마다 `storage.get_run` 으로 물으면 폴링마다 run.json 수백 개를 통째로 풀고,
    지워진 run 하나마다 폴더 전체를 다시 훑는다(D827)."""
    index: dict[str, tuple[str, os.stat_result]] = {}

    def read(rid: str) -> Optional[dict[str, Any]]:
        if not index:
            for path, st in files:
                index.setdefault(path.rsplit(os.sep, 2)[-2].removeprefix("run_"), (path, st))
        found = index.get(rid)
        return _outside_view(*found) if found is not None else None
    return read


_live_began: dict[str, float] = {}


def _live_views(manager: Any) -> dict[str, dict[str, Any]]:
    """실행 관리자의 메모리 핸들 - 도는 run 은 아직 run.json 이 없다. 막 끝난 핸들은 결과(`result`)로 읽는다."""
    out: dict[str, dict[str, Any]] = {}
    handles = getattr(manager, "handles", None)
    if not isinstance(handles, dict):
        return out
    now = time.time()
    for rid, handle in list(handles.items()):
        if not storage.valid_run_id(rid):
            continue
        done = getattr(handle, "done", None)
        finished = bool(done is not None and done.is_set())
        if finished:
            view = run_view(getattr(handle, "result", None))
            if view is not None:
                if view["timestamp"] is None:
                    view["timestamp"] = now
                out[rid] = view
            continue
        runner = getattr(handle, "runner", None)
        if runner is None:
            continue
        structure = _obj(getattr(runner, "structure", None))
        meta = _obj(structure.get("meta"))
        origin = _obj(getattr(runner, "origin", None))
        started = getattr(handle, "started_at", None)
        # 벽시계의 시작 시각은 run 마다 한 번 정하고 기억한다 - 읽을 때마다 `time.time()` 과 단조 시계를 다른 순간에 읽으면 미세하게 흔들려 쪽 커서의 경계가 어긋난다
        began = _live_began.get(rid)
        if began is None:
            began = now - max(0.0, time.monotonic() - started) if isinstance(started, (int, float)) else now
            if len(_live_began) >= _VIEW_CACHE_MAX:
                _live_began.clear()
            _live_began[rid] = began
        chat = getattr(runner, "chat_session_id", None)
        resumed = getattr(runner, "resumed_from", None)
        ws = getattr(runner, "workspace", None)
        live_nodes = _nodes_of(structure)
        live_agents, live_models, live_submodels = _execution_evidence(getattr(runner, "node_executions", None), live_nodes)
        out[rid] = {
            # 시각은 시작 시각이다 - 읽을 때마다의 지금이면 쪽 커서의 정렬 값이 움직여 다음 쪽에서 빠진다(D597, Codex #427 2). 도는 줄은 `since` 가 늘 낸다
            "run_id": rid, "timestamp": began, "started": began, "status": "running",
            "title": _question(getattr(runner, "query", "")),
            "workspace": _workspace_path(str(ws) if ws is not None and not isinstance(ws, dict) else ws),
            "chat_session_id": chat if sessions.valid_sid(chat) else None,
            "task_id": origin.get("task_id") if isinstance(origin.get("task_id"), str) else None,
            "automation_id": origin.get("automation_id") if isinstance(origin.get("automation_id"), str) else None,
            "resumed_from": resumed if storage.valid_run_id(resumed) else None,
            "resumed_invalid": bool(resumed) and not storage.valid_run_id(resumed),
            "source": _str(getattr(runner, "source", None)) or None,
            "platform_agent": _str(getattr(runner, "platform_agent", None)) or None,
            "meta_id": _str(meta.get("id")) or None, "meta_name": _str(meta.get("name")) or None,
            "nodes": live_nodes, "executed_agents": live_agents, "executed_models": live_models,
            "executed_submodels": live_submodels,
            "has_output": False, "preview": "", "artifacts": 0, "unresolved": 0,
            "waiting": _waiting_reason(getattr(runner, "node_states", None)), "live": True,
            # 도는 run 의 노드 상태 - 상세의 Steps · Needs you 가 읽는다(run.json 이 아직 없다). 상태 칸만 옮긴다
            "node_states": _states_copy(getattr(runner, "node_states", None)),
        }
    return out


def _states_copy(node_states: Any) -> dict[str, dict[str, Any]]:
    return {str(k): {"state": v.get("state"), "reason": v.get("reason"), "iteration": v.get("iteration")}
            for k, v in list(_obj(node_states).items()) if isinstance(v, dict)}


def _heartbeat_views(seen: set[str]) -> dict[str, dict[str, Any]]:
    """다른 프로세스(`nabla run` CLI)가 돌리는 run - 디스크 하트비트(`live.json`)가 유일한 창이다. 세션 상태와 같은 읽기(`run_manager._disk_live_runs`)를 쓴다."""
    out: dict[str, dict[str, Any]] = {}
    try:
        from backend.run_manager import _disk_live_runs

        rows = _disk_live_runs(set(seen))
    except Exception:  # noqa: BLE001 — 하트비트를 못 읽어도 목록은 선다
        return out
    now = time.time()
    for row in rows:
        rid = row.get("run_id") if isinstance(row, dict) else None
        if not storage.valid_run_id(rid) or rid in seen:
            continue
        started = row.get("started_at")
        began = float(started) if isinstance(started, (int, float)) else now
        out[rid] = {
            # 하트비트에는 작업 폴더가 없다 - 프로젝트를 모르는 것이지 프로젝트 밖이 아니다(`workspace_unknown`, Codex #427 1). 시각은 시작 시각(커서가 움직이지 않게)
            "run_id": rid, "timestamp": began, "started": began, "workspace_unknown": True,
            "status": "running", "title": _first_line(row.get("query")), "workspace": None, "chat_session_id": None,
            "task_id": None, "automation_id": None, "resumed_from": None, "source": "cli", "platform_agent": None,
            "meta_id": _str(row.get("structure_id")) or None, "meta_name": _str(row.get("structure_name")) or None,
            "nodes": [], "has_output": False, "preview": "", "artifacts": 0, "unresolved": 0,
            "waiting": _waiting_reason(row.get("nodes")), "live": True, "node_states": _states_copy(row.get("nodes")),
        }
    return out


def _approvals_by_run(manager: Any) -> dict[str, list[dict[str, Any]]]:
    """실행 관리자의 승인 대기열(D520) - 노드의 권한 요청. run 마다 묶는다."""
    return _group_approvals(manager, "pending")


def _approval_views_by_run(manager: Any) -> dict[str, list[dict[str, Any]]]:
    """`_approvals_by_run` 과 같은 목록을 쓰기 없이 - 기한 지난 요청을 닫지 않는다(`pending_view`, D609). 그 읽기를 모르는 대기열이면 빈 목록이다(쓰기 없음을 지킨다)."""
    return _group_approvals(manager, "pending_view")


def _group_approvals(manager: Any, reader: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    queue = getattr(manager, "approvals", None)
    pending = getattr(queue, reader, None)
    if not callable(pending):
        return out
    try:
        items = pending()
    except Exception:  # noqa: BLE001
        return out
    for item in items or []:
        if isinstance(item, dict) and storage.valid_run_id(item.get("run_id")):
            out.setdefault(item["run_id"], []).append(item)
    return out


# ── 이름 · 귀속 ───────────────────────────────────────────────────────
_name_cache: dict[str, tuple[int, int, Optional[tuple[str, str]]]] = {}


def _names_in(folder: Path, pick: Callable[[dict[str, Any], Path], Optional[tuple[str, str]]]) -> dict[str, str]:
    """폴더의 JSON 문서마다 (id, 이름) 하나 - 파일마다 (수정 시각, 크기) 캐시. 목록이 읽는 이름만 들고 문서 전문은 들지 않는다."""
    out: dict[str, str] = {}
    try:
        paths = list(folder.glob("*.json"))
    except OSError:
        return out
    for path in paths:
        try:
            st = path.stat()
        except OSError:
            continue
        hit = _name_cache.get(str(path))
        if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
            pair = hit[2]
        else:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeError):
                doc = None
            pair = pick(doc, path) if isinstance(doc, dict) else None
            if len(_name_cache) >= _VIEW_CACHE_MAX:
                _name_cache.clear()
            _name_cache[str(path)] = (st.st_mtime_ns, st.st_size, pair)
        if pair:
            out[pair[0]] = pair[1]
    return out


def _agent_names() -> dict[str, str]:
    """로스터 에이전트의 표시 이름(`registry/roster/<id>.json` 의 `name`)."""
    from backend import roster

    return _names_in(roster.roster_dir(), lambda doc, path: (path.stem, _str(doc.get("name"))) if _str(doc.get("name")) else None)


def _team_names() -> dict[str, str]:
    """저장한 팀의 이름(`structures/<id>.json` 의 `meta`). `storage.list_structures` 는 팀마다의 전적을 내려고 run 을 모두 훑으므로 쓰지 않는다."""
    def pick(doc: dict[str, Any], _path: Path) -> Optional[tuple[str, str]]:
        meta = _obj(doc.get("meta"))
        return (meta["id"], _str(meta.get("name")) or meta["id"]) if isinstance(meta.get("id"), str) and meta["id"] else None

    return _names_in(storage.structures_dir(), pick)


def _requesters() -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, str]]:
    """연결 → `{service, kind}`, 연결 → 개인 에이전트 이름, 개인 에이전트 id → 이름."""
    conns: dict[str, dict[str, Any]] = {}
    names: dict[str, str] = {}
    by_id: dict[str, str] = {}
    try:
        for doc in tasks.list_connections():
            if isinstance(doc, dict) and isinstance(doc.get("id"), str):
                conns[doc["id"]] = {"service": _str(doc.get("service")) or None, "kind": _str(doc.get("kind")) or None}
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend import reports

        for doc in reports.list_agents():
            if not isinstance(doc, dict):
                continue
            name = _str(doc.get("name"))
            if isinstance(doc.get("id"), str) and name:
                by_id[doc["id"]] = name
            if isinstance(doc.get("connection"), str) and name:
                names.setdefault(doc["connection"], name)
    except Exception:  # noqa: BLE001
        pass
    return conns, names, by_id


def _worktree_ledger_ok(root: Optional[Path]) -> bool:
    """worktree 원장(`config/worktrees.json`)을 그 주인이 받는가 - 없으면 받는다(빈 원장). 이 프로세스의 데이터 뿌리면 주인의 판독기(`worktrees._read` -
    schema · 항목 · 경로까지)를 그대로 부르고, 다른 뿌리(시험의 `collect(root=…)`)면 같은 꼴의 판(schema 1 · 항목은 글자 id → 객체)만 본다(Codex #427 3차 1)."""
    from backend import worktrees

    here = storage.root()
    base = Path(root) if root is not None else here
    if os.path.normcase(os.path.abspath(base)) == os.path.normcase(os.path.abspath(here)):
        # 없는 원장(빈 원장)도 주인이 판정한다 - 파일이 아닌 것(폴더 · 링크)이 그 자리에 있으면 주인은 거절한다(Codex #427 6차 1)
        try:
            worktrees._read("worktrees.json", "worktrees")
        except Exception:  # noqa: BLE001 — 주인이 거절하는 원장(`WorktreeError`)이고, 그 밖의 실패도 모르는 것이다
            return False
        return True
    path = base / "config" / "worktrees.json"
    if not path.exists() and not path.is_symlink():
        return True
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return False
    if not isinstance(doc, dict):
        return False
    rows = doc.get("worktrees")
    return (type(doc.get("schema")) is int and doc["schema"] == 1 and isinstance(rows, dict)
            and all(isinstance(k, str) and k and isinstance(v, dict) for k, v in rows.items()))


# 동료 판의 범위 판(`member_fingerprint`)을 재는 소금 - 이 프로세스의 메모리에만 있다(파일 · 응답 · 로그에 싣지 않는다). 판은 경로 규칙(호스트의 절대 경로 ·
# 저장소 id)의 해시라, 소금 없이 재면 공개된 조직 · 프로젝트 정보와 후보 경로로 숨긴 사용자 이름 · 클론 위치를 맞혀 볼 수 있다(Codex #431 9차 2). 같은 규칙에는
# 같은 판이고, 서버를 다시 띄우면 판이 한 번 바뀐다(읽는 쪽이 목록을 다시 읽는다)
_VERSION_SALT = secrets.token_bytes(32)


class _Places:
    """작업 폴더 → 프로젝트. 세션 상태(D169)의 경로 규칙을 그대로 부른다(등록 클론 · worktree 원장, git 호출 0). `shown` 은 주인의 화면이 몇 초마다 되풀이하는
    읽기다(`projects.shown_projects`) - 동료에게 무엇을 보일지 가르는 판과 선점 · 채팅의 판정은 등록부를 매번 다시 본다."""

    def __init__(self, root: Optional[Path] = None, *, shown: bool = False):
        from backend import session_state

        self._resolve = session_state._resolve_workspace
        # 등록부 · 원장을 못 읽으면 폴더의 프로젝트를 모른다 - 프로젝트 밖으로 확정하지 않는다(`readable`, Codex #427 2차 1). 범위의 판정이 그 일을 unresolved 로 둔다
        self.readable = True
        try:
            self._wts, self._bindings, _ = session_state._load_topology(root, shown=shown)
        except Exception:  # noqa: BLE001
            self._wts, self._bindings = {}, []
            self.readable = False
        self.names: dict[str, str] = {}
        registry_ok = True
        try:
            for row in projects.shown_projects() if shown else projects.list_projects(include_hidden=True):
                if isinstance(row, dict) and isinstance(row.get("project_id"), str):
                    self.names[row["project_id"]] = _str(row.get("name")) or row["project_id"]
        except Exception:  # noqa: BLE001 — 주인(`projects._read`)이 등록부를 거절했다 - `_load_topology` 는 이때 원문을 다시 읽어 그 줄로 규칙을 만든다
            registry_ok = False
        # worktree 원장도 같다 - `_load_topology` 는 못 읽은 원장을 빈 것으로, 나쁜 항목은 건너뛰고 삼키지만 원장의 주인(`backend/worktrees.py`)은 같은 파일을 거절한다
        if not (registry_ok and _worktree_ledger_ok(root)):
            # 주인이 거절한 등록부 · 원장이 하나라도 있으면 경로 규칙을 하나도 쓰지 않는다(닫는 쪽). `_load_topology` 는 두 파일의 줄을 한 표로 섞고 거절된 파일의
            # 줄로도 규칙을 만든다 - 그 줄이 조직 프로젝트를 가리키면 그 자리의 개인 일이 Organization 으로 가고(Codex #427 4차 1), 출처를 id 로 가르면 id 가
            # 겹칠 때 거절된 줄이 살아남는다(5차 1). 폴더가 있는 일은 모두 모르는 곳(`unknown` - 조직이 있을 수 있는 판에서 unresolved)이 된다
            self.readable = False
            self._bindings, self._wts = [], {}
        # 경로 → 프로젝트 규칙의 지문 - 클론 · worktree 를 더하거나 빼면 옛 일의 프로젝트(곧 범위)가 시각 없이 바뀐다. 범위의 판(`facets.scopes.version`)에 든다
        seed = json.dumps([sorted(json.dumps(b, default=str) for b in self._bindings), sorted(str(k) for k in self._wts), self.readable], default=str)
        self.fingerprint = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
        self._memo: dict[str, Optional[str]] = {}

    def member_fingerprint(self, project_ids: frozenset[str]) -> str:
        """계정 세션(D601)의 판 - 그 사람의 조직 프로젝트에 걸린 경로 규칙과 그 경로 안쪽에 걸린 다른 규칙(더 구체적인 규칙이 그 조직의 옛 일을 가른다)만의 지문.
        바깥 · 다른 곳의 규칙 변화는 그 판에 비치지 않는다. 풀이 중에 늘어나는 worktree 표(`_wts`)는 보지 않는다 - 숨은 일의 폴더가 판을 흔들지 않게."""
        rules = [b for b in self._bindings if isinstance(b, (tuple, list)) and len(b) > 2 and isinstance(b[0], str)]
        mine = [b[0] for b in rules if b[2] in project_ids]
        kept = [json.dumps(list(b), default=str) for b in rules if b[2] in project_ids or any(b[0] == m or b[0].startswith(m + "/") for m in mine)]
        seed = json.dumps([sorted(kept), self.readable], default=str)
        return hmac.new(_VERSION_SALT, seed.encode("utf-8"), hashlib.sha256).hexdigest()[:16]

    def unknown(self, path: Optional[str]) -> Optional[str]:
        """폴더가 있는데 등록부 · worktree 원장을 못 읽어 프로젝트를 모르면 그 까닭(`projects_unreadable`), 아니면 None."""
        return "projects_unreadable" if path and not self.readable else None

    def project_of(self, path: Optional[str]) -> Optional[dict[str, str]]:
        if not path:
            return None
        if path not in self._memo:
            try:
                _, pid = self._resolve(path, self._wts, self._bindings)
            except Exception:  # noqa: BLE001
                pid = None
            self._memo[path] = pid if isinstance(pid, str) and pid else None
        pid = self._memo[path]
        if pid is None:
            return None
        return {"id": pid, "name": self.names.get(pid) or pid}


# ── 범위(scope) — 팀 층이 꽂는 판정 ─────────────────────────────────────
@dataclass(frozen=True)
class Scopes:
    """한 번의 읽기에서 정한 범위. `places` 는 프로젝트 id → `{"org": {id, name}, "workspace": {id, name}}`(그 조직 Workspace 에 배정된 프로젝트),
    `organizations` 는 이 설치의 조직 전부(일이 없는 조직도 - 화면의 고르기가 쓴다). `readable` 이 거짓이면 배정을 모르는 것이라 프로젝트의 일은 `unresolved` 다.
    `reason` 은 조직을 쓰지 못하는 까닭이다 - `none`(조직이 없는 판) · `pro_required`(좌석을 넘은 Free, D702) · `unavailable`(Pro 인데 팀 층의 판정이 없다) · `unreadable`(조직 파일이나 활성 멤버 수를 못 읽음)."""

    enabled: bool = False
    readable: bool = True
    reason: Optional[str] = "none"
    places: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    organizations: tuple[Mapping[str, Any], ...] = ()


_scope_source: Optional[Callable[[Path], Scopes]] = None


def register_scopes(source: Optional[Callable[[Path], Scopes]]) -> None:
    """팀 층이 범위 판정을 꽂는다(`backend/tenancy_task_scopes.py`). None 은 걷기다(시험)."""
    global _scope_source
    _scope_source = source


def _pro_without_source(root: Path) -> bool:
    """판정이 꽂히지 않은 판에서 이 설치가 Pro 인가 - 정체의 이음매로만 묻는다(코어는 라이선스 파일을 읽지 않는다, `memory.policy.shared_enabled` 와 같은 물음)."""
    try:
        from backend import owner_identity

        return bool(owner_identity.current().member_allowance(root).allowed)
    except Exception:  # noqa: BLE001 — 물을 수 없으면 Pro 로 보고 배정을 모르는 쪽(unresolved)으로 닫는다
        return True


def read_scopes(root: Path) -> Scopes:
    source = _scope_source
    if source is None:
        return Scopes(enabled=False, readable=False, reason="unavailable") if _pro_without_source(root) else Scopes()
    try:
        found = source(root)
    except Exception:  # noqa: BLE001 — 판정이 깨지면 배정을 모르는 것이다(개인 목록에 섞지 않는다)
        return Scopes(enabled=True, readable=False, reason="unreadable")
    return found if isinstance(found, Scopes) else Scopes(enabled=True, readable=False, reason="unreadable")


# ── 계정 세션(동료)의 범위 — 팀 층이 꽂는 판정(D601) ──────────────────────
# 보드는 PC 주인의 것이고 주인은 모든 일을 본다. 공유 모드의 계정 세션(`nabla_auth.kind == "account"`, 서버가 인증한 `usr_` id)은 그 사람이 지금 접근하는 조직의
# Workspace 멤버인 조직의 일(범위 `workspace`)만 본다 - 개인 범위 · 다른 조직 · 배정을 모르는 일은 없다(있다는 것도 말하지 않는다). 판정은 팀 층이 꽂는다
# (`backend/tenancy_task_scopes.py`, 조직 멤버십 · Pro 의 문 한 곳 - 코어는 팀 층을 import 하지 않는다). 꽂은 것이 없거나(공개판) 깨지면 빈 집합이다 - 아무것도
# 보이지 않는 쪽으로 닫는다. 화면이 보낸 owner · 역할 · 범위 값은 판정에 쓰지 않는다.
_member_source: Optional[Callable[[Path, str], Any]] = None
# 계정 세션에 서는 출처 - 맡긴 Task 와 run 뿐이다. 주인의 Chat 대화(`chat`)는 조직의 프로젝트에서 열었어도 넣지 않는다 - 대화는 지금도 계정 세션에 닫혀 있고
# (`/api/chat/sessions` 는 `host`) 사람에게 나누는 대화는 공유 세션(D582, `/api/shared-sessions`)의 몫이다. 보드가 기존 정책보다 넓게 읽히지 않는다
MEMBER_SOURCES = ("delegated", "run")
# 계정 세션의 판에서 주인이 맡긴 일 · 주인의 거절(`you` - 화면 · CLI)은 `owner` 다 - 그 판의 '나' 는 주인이 아니다
MEMBER_OWNER = {"kind": "owner", "name": "Owner"}
# 결과는 구조화된 추적 칸만이다(D601 개정 2) - 상세는 결과가 있는가 · 검증 · 산출물의 수, 줄은 결과가 있는가 · 그 종류. 결과 글(출력 앞부분 `preview` · 본문 `text`)과
# 산출물 이름은 싣지 않는다 - 아래의 가림은 휴리스틱이라 한 조각 경로 · 상대 경로 · 경로가 아닌 민감한 글을 놓친다. run · 대화 id 도 걷는다(그 라우트는 계정 세션에
# 닫혀 있다. 일은 보드의 ref 로 연다)
MEMBER_RESULT_KEYS = ("available", "verified", "artifact_count")
MEMBER_ROW_RESULT_KEYS = ("available", "kind")
# 계정 세션의 판에 나가는 글의 가림 - 호스트의 절대 경로는 `[path]`, 기억 id(`mem_` + 16진 32자)는 `[memory]` 다. 글 칸(`MEMBER_TEXT_KEYS` - 제목 · 이름 · 역할,
# 그리고 결과 글의 키 - 결과 글은 위처럼 싣지 않지만 같은 키가 다시 들어와도 가린다)은 둘 다(`member_text`), 그 밖의 글(id · 상태 값 …)은 경로만 가린다(`member_paths` - 인라인 구조의 id 에도 경로가 들 수 있다). 보드가 지은
# ref 는 그대로다(형식이 검사된 id 라 경로가 들 수 없고, 가리면 받은 ref 로 상세를 못 연다). 저장소 안의 상대 경로(`src/app.py`)는 그대로다.
# 경로의 시작은 드라이브(`C:\` · `C:/`) · 장치(`\\?\` · `\\.\`) · UNC(`\\server` · `//server/…`) · 환경 변수(`%USERPROFILE%\`) · 홈(`~/`) · `file:` URI · 조각이 둘 이상인
# 절대 경로(`/a/b…` - `/home` · `/Users` · `/work` · `/c/Users` …, 첫 조각이 대문자 낱말로 이어져도 - `/Shared Documents/…`) · 따옴표 바로 뒤의 `/`(`"/Alice's Documents/…"` -
# 그 따옴표만 경계다)다. 낱말 안의 아포스트로피(`Alice's`)는 경로의 글자다. 끝은 따옴표 안이면 같은 줄의 닫는 따옴표, 아니면 공백이다 - 공백 뒤의 낱말(`_PATH_WORDS` 개까지)이
# 처음과 같은 구분자에 닿으면 그 사이 낱말까지(`C:\Users\Alice van der Meer\…`), 구분자에 닿지 않으면 맨 앞부터 잇단 대문자 이름 조각까지(`C:\Users\Alice Smith` ·
# `…\Alice Smith/private/…`) 한 경로로 본다.
# 덜 가리기보다 더 가린다(`/home/a/x and src/b` 는 통째로, `C:\x\Report Final` 의 `Final` 도 가린다)
MEMBER_TEXT_KEYS = frozenset({"title", "name", "preview", "text", "role", "artifacts"})
_MEMBER_KEEP_KEYS = frozenset({"ref"})
_SEG = r"(?:[^\s\\/\"'<>|*?`]|(?<=\w)'(?=\w))"   # 경로 조각의 글자 - 낱말 안의 아포스트로피(`Alice's`)는 조각의 것이다
_PATH_START = re.compile(
    r"(?<![\w\\])(?:[A-Za-z]:[\\/]|\\\\[?.][\\/]|\\\\(?=[^\s\\/\"'<>|*?`])|%[A-Za-z_][A-Za-z0-9_]*%[\\/])"
    r"|(?<![\w:/])//(?=" + _SEG + r"+/)"
    r"|(?<=\")/(?=[^\"\r\n]*/)|(?<=`)/(?=[^`\r\n]*/)|(?<=')/(?=(?:[^'\r\n]|(?<=\w)'(?=\w))*/)"
    r"|(?<![\w.~/-])~[\\/]"
    r"|(?<![\w])file:/{1,3}"
    r"|(?<![\w.~/-])/(?=" + _SEG + r"+(?: [A-Z]" + _SEG + r"*){0,4}/[^\s\"'<>|*?`])")
_PATH_STOP = frozenset(" \t\r\n\"'<>|*?`")
_WORD_STOP = _PATH_STOP | frozenset("\\/,;")
_PATH_QUOTES = "\"'`"
_PATH_TAIL = ".,;:!)]}"
_PATH_WORDS = 5
_MEMBER_MEMORY = re.compile(r"(?<![A-Za-z0-9_])mem_[0-9a-f]{32}(?![0-9a-f])")
_ROOT_POSIX_URL = re.compile(r"https?://[^\s\"'<>`]+", re.IGNORECASE)
_ROOT_POSIX_QUOTED = re.compile(
    r"(?<=\")/(?=[^\"\r\n/]*[^\s\"\r\n/])[^\"\r\n/]+(?=\")"
    r"|(?<=`)/(?=[^`\r\n/]*[^\s`\r\n/])[^`\r\n/]+(?=`)"
    r"|(?<=')/(?=(?:[^'\r\n/]|(?<=\w)'(?=\w))*[^\s'\r\n/])(?:[^'\r\n/]|(?<=\w)'(?=\w))+(?=')"
)
_ROOT_POSIX_UNQUOTED = re.compile(
    r"(?<![\w.:~/\\)-])/(?:[^\s\\/\"'<>|*?`]|(?<=\w)'(?=\w))+"
)
# 계정 세션의 상세에 남는 칸 - 줄의 칸에 더해 단계(이름 · 역할 · 에이전트 · 상태)와 다음 단계 · 결과뿐이다. 호스트의 경로 · 명령 · 연결 설정(`code` · `task` ·
# `waiting` 의 승인 내용 · `failure` · `retry` · `history`)과 계정 세션에 닫힌 run · 대화 · Task 로 가는 연결은 걷는다
MEMBER_STEP_KEYS = ("node", "role", "agent", "status")
MEMBER_DETAIL_KEYS = ("steps", "next_step", "result", "schema", "generated_at")


def register_member_orgs(source: Optional[Callable[[Path, str], Any]]) -> None:
    """팀 층이 '이 사람(`usr_` id)이 Workspace 멤버인 조직' 판정을 꽂는다(`backend/tenancy_task_scopes.py`). None 은 걷기다(시험)."""
    global _member_source
    _member_source = source


def member_orgs(root: Path, user_id: Any) -> frozenset[str]:
    """계정 세션이 볼 수 있는 조직 id - 판정이 없거나 깨지거나 사람 id 가 없으면 빈 집합이다."""
    source = _member_source
    if source is None or not isinstance(user_id, str) or not user_id:
        return frozenset()
    try:
        found = source(root, user_id)
    except Exception:  # noqa: BLE001 — 판정이 깨지면 아무것도 보이지 않는다(열린 쪽으로 넘어지지 않는다)
        return frozenset()
    if not isinstance(found, (set, frozenset, tuple, list)):
        return frozenset()
    return frozenset(oid for oid in found if isinstance(oid, str) and oid)


# 계정 세션의 실행 문(D602)이 쓰는 한 단면 - 그 사람의 조직(Workspace 멤버)과 범위 판(프로젝트 → 조직)을 조직 파일 **한 번** 읽기에서 함께 낸다(팀 층이 꽂는다,
# `tenancy_task_scopes.member_scope`). 멤버십과 배정을 따로 읽으면 두 읽기 사이의 변경이 어느 순간에도 성립하지 않은 조합을 만든다(Codex D602 2차 2)
_member_scope_source: Optional[Callable[[Path, str, str], Any]] = None


def register_member_scope(source: Optional[Callable[[Path, str, str], Any]]) -> None:
    """팀 층이 한 단면 판정을 꽂는다(`backend/tenancy_task_scopes.py`). None 은 걷기다(시험)."""
    global _member_scope_source
    _member_scope_source = source


def member_scope(root: Path, user_id: Any, binding: Any) -> tuple[frozenset[str], Scopes]:
    """`(그 사람의 조직 id, 같은 읽기의 범위 판)` - `binding` 은 그 세션을 낸 Google 바인딩 참조다(단면의 그 사람이 이 계정일 때만 조직이 있다, Codex D602 4차 1).
    판정이 없거나(공개판) 깨지거나 꼴이 틀리거나 사람 id · 바인딩이 없으면 빈 조직이다(닫는 쪽)."""
    empty = (frozenset(), Scopes(enabled=False, readable=False, reason="unavailable"))
    source = _member_scope_source
    if source is None or not isinstance(user_id, str) or not user_id or not isinstance(binding, str) or not binding:
        return empty
    try:
        found = source(root, user_id, binding)
    except Exception:  # noqa: BLE001 — 판정이 깨지면 아무 조직도 없다(열린 쪽으로 넘어지지 않는다)
        return empty
    if not (isinstance(found, tuple) and len(found) == 2 and isinstance(found[0], (set, frozenset, tuple, list)) and isinstance(found[1], Scopes)):
        return empty
    return frozenset(oid for oid in found[0] if isinstance(oid, str) and oid), found[1]


def folder_orgs(root: Path, folders: Iterable[Any], *, scopes: Optional[Scopes] = None) -> list[Optional[str]]:
    """작업 폴더마다 그 폴더가 속한 조직 Workspace 의 조직 id - 보드의 범위 판정과 같은 길(`_Places.project_of` → `scope_of`)이다. 프로젝트 밖(personal) ·
    배정을 모름(unresolved - 등록부 · 원장 · 조직 파일을 못 읽음) · 폴더 없음은 None 이다. 한 번 읽은 경로 규칙과 범위 판으로 모두 잰다(재개 계보의 run 들이
    같은 단면을 쓴다). `scopes` 를 주면 그 판(멤버십과 같은 읽기의 것 - `member_scope`)을 쓴다. 계정 세션의 실행 문(`account_run_scope.require_shared_run`,
    D602)이 그 사람의 조직과 맞춘다 - 판정을 따로 두지 않는다.

    행동의 문이라 보드의 읽기보다 닫는다(Codex D602 1 · 2차). 폴더는 절대 경로의 문자열 · `{path, …}` · `PathLike`(살아 있는 러너) 만 받는다 - 다른 꼴 · 상대
    경로 · 앞뒤에 공백이 붙은 경로는 None 이다(`workspace: 42` · `"site"` 가 서버의 현재 폴더 아래로 풀리거나 `/srv/acme ` 가 공백을 걷혀 다른 폴더로 읽히지
    않게). Windows 의 확장 경로 접두사(드라이브 꼴과 UNC 꼴)는 글자만 걷는다(`safepath._resolved` 와 같은 두 꼴, 링크는 풀지 않는다). 그리고 경로 규칙이
    고른 프로젝트를 저장소 신원(`projects.key_for_path` - git common dir)으로 다시 재어 둘이 같을 때만 그 조직이다 - 등록 클론 안에 든 다른 저장소 · 다른
    저장소의 linked worktree 가 경로의 접두로 바깥 프로젝트에 붙지 않게."""
    places, judged = _Places(root), scopes if scopes is not None else read_scopes(root)
    memo: dict[str, Optional[str]] = {}
    found: list[Optional[str]] = []
    for value in folders:
        path = _absolute_folder(value)
        if path is not None and path not in memo:
            memo[path] = _folder_org(path, places, judged)
        found.append(memo[path] if path is not None else None)
    return found


def _absolute_folder(value: Any) -> Optional[str]:
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    raw = value.get("path") if isinstance(value, dict) else value
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        return None
    path = _plain_windows_path(raw)
    # 드라이브까지 있어야 절대 경로다 - Windows 의 `\work\acme` 는 `os.path.isabs` 로는 참이지만 서버의 현재 드라이브로 풀린다(Codex D602 3차 2)
    return path if Path(path).is_absolute() else None


def _plain_windows_path(path: str) -> str:
    if os.name != "nt":
        return path
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\") and path[5:6] == ":":
        return path[4:]
    return path


def _folder_org(path: str, places: _Places, scopes: Scopes) -> Optional[str]:
    project = places.project_of(path)
    if project is None:
        return None
    try:
        key = projects.key_for_path(path)
    except Exception:  # noqa: BLE001 — 저장소 신원을 잴 수 없으면 모르는 곳이다
        return None
    if key is None or projects.project_id(key) != project["id"]:
        return None
    scope = scope_of(project, scopes)
    oid = _obj(scope.get("org")).get("id") if scope.get("kind") == "workspace" else None
    return oid if isinstance(oid, str) and oid else None


def _member_sees(item: Mapping[str, Any], orgs: frozenset[str]) -> bool:
    sc = _obj(item.get("scope"))
    return (item.get("source") in MEMBER_SOURCES and not item.get("_chat_lineage")
            and sc.get("kind") == "workspace" and _obj(sc.get("org")).get("id") in orgs)


def _word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _inner_quote(text: str, k: int) -> bool:
    """`k` 의 아포스트로피가 낱말 안의 것인가(`Alice's`) - 따옴표가 아니라 조각의 글자다. 낱말 글자는 정규식의 `\\w` 와 같다(글자 · 숫자 · 밑줄)."""
    return text[k] == "'" and 0 < k < len(text) - 1 and _word_char(text[k - 1]) and _word_char(text[k + 1])


def _closing_quote(text: str, quote: str, body: int) -> int:
    """같은 줄에서 그 따옴표를 닫는 자리(없으면 -1) - 다른 종류의 따옴표와 낱말 안의 아포스트로피는 건너뛴다."""
    line = text.find("\n", body)
    k = body
    while True:
        close = text.find(quote, k)
        if close == -1 or (line != -1 and close > line):
            return -1
        if quote == "'" and _inner_quote(text, close):
            k = close + 1
            continue
        return close


def _path_seps(token: str) -> tuple[str, str]:
    """경로의 첫 구분자와 받는 구분자들 - Windows 꼴(드라이브 · UNC · 장치 · 환경 변수)은 역슬래시와 슬래시를 둘 다 받는다."""
    first = next((c for c in token if c in "\\/"), "/")
    windows = "\\" in token or token[1:2] == ":" or token.startswith(("//", "%"))
    return first, ("\\/" if windows else "/")


def _path_more(text: str, j: int, first_sep: str, seps: str) -> Optional[tuple[int, bool]]:
    """`j`(경로 조각 뒤의 공백)에서 낱말(`_PATH_WORDS` 개까지)을 본다. 그 안의 낱말이 처음과 같은 구분자에 닿거나 대문자로 시작하는 낱말이 받는 구분자에 닿으면
    (그 구분자 자리, True) - 그 사이 낱말(소문자여도 - `Alice van der Meer`)까지 경로가 이어진다. 구분자에 닿지 않으면 맨 앞부터 잇달아 대문자로 시작하는 낱말(이름 ·
    폴더 이름의 뒷부분)까지만 (그 끝, False). 아니면 None. 새 경로의 시작에서는 멈춘다."""
    n, k = len(text), j
    if k == 0 or k >= n or text[k] != " " or text[k - 1] in _PATH_TAIL:
        return None
    upper_end: Optional[int] = None
    capitals = True                         # 맨 앞부터 대문자 낱말이 잇달아 오는 동안
    for _ in range(_PATH_WORDS):
        if k >= n or text[k] != " ":
            break
        k += 1
        first = k
        if first >= n or _PATH_START.match(text, first):
            break                           # 다음 경로의 시작 - 그 경로는 따로 가린다
        while k < n and (text[k] not in _WORD_STOP or _inner_quote(text, k)):
            k += 1
        if k == first:
            break
        upper = text[first].isupper()
        if k < n and text[k] in seps and (text[k] == first_sep or upper):
            if _PATH_START.match(text, k):
                break
            return k, True
        capitals = capitals and upper
        if capitals:
            upper_end = k
        if text[k - 1] in _PATH_TAIL or (k < n and text[k] != " "):
            break                           # 문장 부호 · 다른 구분자 · 멈춤 문자 - 그 뒤는 경로가 아니다
    return (upper_end, False) if upper_end is not None else None


def _path_end(text: str, start: int, body: int, seps: tuple[str, str]) -> int:
    """`start` 에서 연 경로의 끝(배타) - 따옴표 바로 뒤에서 열었으면 같은 줄의 닫는 따옴표까지, 아니면 공백 앞까지(`_path_more` 가 잇는 낱말은 잇는다)."""
    quote = text[start - 1] if start > 0 and text[start - 1] in _PATH_QUOTES else ""
    if quote:
        close = _closing_quote(text, quote, body)
        if close != -1:
            return close
    n, j = len(text), body
    while True:
        while j < n and (text[j] not in _PATH_STOP or _inner_quote(text, j)):
            j += 1
        more = _path_more(text, j, *seps)
        if more is None:
            return j
        j, go_on = more
        if not go_on:
            return j


def _redact_root_posix_chunk(chunk: str) -> str:
    out = _ROOT_POSIX_QUOTED.sub("[path]", chunk)

    def _replace(match: re.Match[str]) -> str:
        body = match.group(0)
        kept = body.rstrip(_PATH_TAIL)
        return "[path]" + body[len(kept):] if len(kept) > 1 else body

    return _ROOT_POSIX_UNQUOTED.sub(_replace, out)


def _redact_root_posix_paths(text: str) -> str:
    """루트 직하의 단일 성분 POSIX 절대 경로(`/privatefile`, `"/Private File"`)를 `[path]` 로 가린다.
    URL(`https://...`), 분수·날짜(`1/2`, `(1)/(2)`, `2026/11`), 상대 경로(`src/app.py`, `./a`, `../b`)는 건드리지 않는다."""
    if "://" not in text:
        return _redact_root_posix_chunk(text)
    parts: list[str] = []
    pos = 0
    for found in _ROOT_POSIX_URL.finditer(text):
        if found.start() > pos:
            parts.append(_redact_root_posix_chunk(text[pos:found.start()]))
        parts.append(found.group(0))
        pos = found.end()
    if pos < len(text):
        parts.append(_redact_root_posix_chunk(text[pos:]))
    return "".join(parts)


def member_paths(text: str, *, include_root_posix: bool = False) -> str:
    """글 하나에서 호스트의 절대 경로만 `[path]` 로 가린다(뒤따르는 문장 부호는 남긴다)."""
    out: list[str] = []
    pos = 0
    while True:
        found = _PATH_START.search(text, pos)
        if found is None:
            break
        end = _path_end(text, found.start(), found.end(), _path_seps(found.group(0)))
        body = text[found.start():end]
        kept = body.rstrip(_PATH_TAIL)
        out += [text[pos:found.start()], "[path]", body[len(kept):]]
        pos = max(end, found.end())
    out.append(text[pos:])
    masked = "".join(out)
    return _redact_root_posix_paths(masked) if include_root_posix else masked


def member_text(text: str, *, include_root_posix: bool = False) -> str:
    """계정 세션의 판에 나가는 글 칸 하나의 가림 - 호스트의 절대 경로 → `[path]`, 기억 id → `[memory]`."""
    return _MEMBER_MEMORY.sub("[memory]", member_paths(text, include_root_posix=include_root_posix))


def _member_redact(value: Any, key: Optional[str] = None) -> Any:
    """계정 세션의 판 - 글 칸(`MEMBER_TEXT_KEYS`)은 경로와 기억 id 를, 그 밖의 글은 경로만 가린다. 보드의 ref 는 그대로다(목록 · facets · 상세가 같은 값을 본다)."""
    if isinstance(value, str):
        if key in MEMBER_TEXT_KEYS:
            return member_text(value)
        return value if key in _MEMBER_KEEP_KEYS else member_paths(value)
    if isinstance(value, dict):
        return {k: _member_redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_member_redact(v, key) for v in value]
    return value


def _member_scopes(scopes: Scopes, orgs: frozenset[str]) -> Scopes:
    """범위 수의 판 - 계정 세션에는 그 사람의 조직만 선다(일이 없는 다른 조직의 이름 · 배정도 싣지 않는다)."""
    return replace(scopes, organizations=tuple(o for o in scopes.organizations if _obj(o).get("id") in orgs),
                   places={pid: place for pid, place in scopes.places.items() if _obj(_obj(place).get("org")).get("id") in orgs})


def _member_assignment_history(rows: Any) -> list[dict[str, Any]]:
    """계정 세션에 나가는 담당 변경 이력 — 내부 task_id 는 걷고 사람 행위자는 `owner` 로 옮긴다."""
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        item = {k: v for k, v in entry.items() if k != "task_id"}
        by = _obj(item.get("by"))
        if by.get("kind") in ("you", "human", "owner"):
            item["by"] = dict(MEMBER_OWNER)
        if isinstance(item.get("reason"), str):
            item["reason"] = member_text(item["reason"])
        out.append(item)
    return out


def member_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """계정 세션의 줄 - 연결 중 팀만 남기고(run · 대화 · Task 의 라우트는 계정 세션에 닫혀 있다) 주인이 맡긴 쪽은 `owner` 로 적는다."""
    out = dict(row)
    out.pop("manager_revision", None)               # 관리 책임 변경 CAS 표지는 호스트 주인 쓰기 전용이다
    out["links"] = {"team_id": _obj(row.get("links")).get("team_id")}
    if isinstance(row.get("result"), dict):
        out["result"] = {k: row["result"][k] for k in MEMBER_ROW_RESULT_KEYS if k in row["result"]}
    if "assignment_history" in row:
        out["assignment_history"] = _member_assignment_history(row.get("assignment_history"))
    for key in ("requester", "last_actor"):
        if _obj(row.get(key)).get("kind") == "you":
            out[key] = dict(MEMBER_OWNER)
    if _obj(row.get("requester")).get("kind") == tasks.ENGINE_REQUESTER:
        # 채팅 엔진의 실행 요청(D657)이 나온 엔진 스레드의 제목은 주인의 대화다 - 주인의 대화는 계정 세션에 닫혀 있다(D601). 에이전트 이름은 연결 이름처럼 남는다
        out["requester"] = {**row["requester"], "thread_title": None}
    seen = _member_redact(out)
    # 판의 revision 은 그 판에 보이는 칸으로만 잰다 - 주인의 revision 은 숨긴 결과 글(`result.preview`) · 가리기 전의 제목까지 든 해시라, 후보 글을 넣어
    # 맞혀 볼 수 있다(Codex #431 8차 1). 보이는 칸이 바뀔 때만 바뀐다
    seen["revision"] = _revision_of(seen)
    return seen


def member_detail(detail: Mapping[str, Any], item: Mapping[str, Any]) -> dict[str, Any]:
    """계정 세션의 상세 - 줄의 칸 + `MEMBER_DETAIL_KEYS`. 단계는 `MEMBER_STEP_KEYS` 만(오류 문장 · worktree 폴더는 걷는다)."""
    row_keys = set(_public(dict(item)))
    out = member_row({k: v for k, v in detail.items() if k in row_keys})
    for key in MEMBER_DETAIL_KEYS:
        if key in detail:
            out[key] = detail[key]
    out["steps"] = [{k: _obj(step).get(k) for k in MEMBER_STEP_KEYS} for step in (detail.get("steps") or []) if isinstance(step, dict)]
    if isinstance(detail.get("result"), dict):
        found = detail["result"]
        names = found.get("artifacts")
        out["result"] = {"available": bool(found.get("available")), "verified": found.get("verified"),
                         "artifact_count": len(names) if isinstance(names, list) else 0}
    seen = _member_redact(out)
    seen["revision"] = member_row(_public(dict(item)))["revision"]      # 목록의 그 줄과 같은 값
    return seen


def scope_of(project: Optional[Mapping[str, Any]], scopes: Scopes, *, unknown: Optional[str] = None) -> dict[str, Any]:
    """일의 범위 - 프로젝트 밖의 일은 personal(조직은 프로젝트에만 걸린다, organizations.design.md 「남는 위험」), 배정을 모르면 unresolved.

    `unknown` 은 프로젝트가 없는 것이 아니라 모르는 일의 까닭이다 - `workspace_unknown`(다른 프로세스의 CLI run, 하트비트에 작업 폴더가 없다 - 끝나면 run.json 의 폴더로
    다시 정해진다) · `projects_unreadable`(등록부를 못 읽어 폴더의 프로젝트를 모른다). 조직이 있을 수 있는 판(Pro · 배정을 못 읽음)에서는 personal 로 확정하지 않고
    그 까닭의 `unresolved` 로 둔다. 조직이 없는 판(Free · 공개판)에서는 personal 이다."""
    pid = _str(_obj(project).get("id")) or None
    if pid is None:
        if unknown and (scopes.enabled or not scopes.readable):
            return {"kind": "unresolved", "reason": unknown}
        return {"kind": "personal"}
    if not scopes.readable:
        return {"kind": "unresolved", "reason": "organizations_unreadable"}
    place = scopes.places.get(pid)
    if place is None:
        return {"kind": "personal"}
    org, ws = _obj(place.get("org")), _obj(place.get("workspace"))
    return {"kind": "workspace", "org": {"id": org.get("id"), "name": org.get("name")},
            "workspace": {"id": ws.get("id"), "name": ws.get("name")}}


def _scan_member_runs(paths: Mapping[str, Path], places: _Places, scopes: Scopes, orgs: frozenset[str], limit: int = RUN_SCAN) -> dict[str, dict[str, Any]]:
    """동료(계정 세션, D601 개정 1)의 run 창 - 설치 전체의 최근 run 이 아니라 그 사람의 조직 Workspace 범위에 서고 대화의 표지가 없는 run 가운데 최근 `limit` 개.
    주인이 다른 일을 얼마나 돌렸는지가 그 판의 일 · 수를 바꾸지 않는다(주인의 창 `_scan_runs` 를 먼저 자르고 거르면 그 사람의 옛 일이 빠지고 그 빠짐이 다른 일의 양을
    말한다). 범위는 줄의 판정과 같은 길(`_Places.project_of` → `scope_of`)이고, 줄의 판정(`_member_sees` · 사슬의 대화 계보)이 끝에 다시 거른다."""
    out: dict[str, dict[str, Any]] = {}
    if not orgs:
        return out
    rows: list[tuple[Path, _MemberKey]] = []          # 새 순(`_member_run_paths` 의 차례) - id 하나에 파일 하나뿐인 것만
    children: dict[str, list[int]] = {}
    for rid, path in paths.items():
        found = _member_key(path)
        if found is None or found[0] != rid:          # 기록의 id 가 폴더와 다르면 뺀다(읽기 `_file_runs` 와 같은 규칙)
            continue
        if found[3]:
            children.setdefault(found[3], []).append(len(rows))
        rows.append((path, found))
    picked: list[int] = []
    for i, (_, (_, workspace, chat, _)) in enumerate(rows):
        if chat or not workspace:
            continue
        place = places.project_of(workspace)
        if place is None:
            continue
        scope = scope_of(place, scopes)
        if scope.get("kind") != "workspace" or _obj(scope.get("org")).get("id") not in orgs:
            continue
        picked.append(i)
        if len(picked) >= limit:
            break
    # 고른 run 을 재개한 뒤의 run 도 함께 담는다 - 일의 범위는 사슬의 마지막 폴더다(`_run_item`). 뒤의 run 이 빠지면 다른 조직 · 개인으로 넘어간 사슬이 앞 run 의
    # 범위로 보인다(Codex #431 8차 2). 뒤의 run 은 창의 수에 들지 않고, 줄의 판정이 사슬 전체로 다시 거른다
    seen: set[int] = set()
    frontier = list(picked)
    for _ in range(CHAIN_MAX + 1):
        nxt: list[int] = []
        for i in frontier:
            if i in seen:
                continue
            seen.add(i)
            nxt.extend(children.get(rows[i][1][0], ()))
        if not nxt:
            break
        frontier = nxt
    for i in sorted(seen):
        view = _read_view(rows[i][0])
        if view is not None:
            out[view["run_id"]] = view
    return out


# ── 모으기 ─────────────────────────────────────────────────────────────
class Snapshot:
    """한 번의 읽기에 모은 원본 - 목록 · 상세가 같은 것을 본다."""

    def __init__(self) -> None:
        self.tasks: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        # run 하나를 id 로 읽는 길 - 주인의 판은 `storage.get_run`, 동료의 판은 DB 색인을 거치지 않는 파일 읽기(`_file_runs`)다
        self.read_run: Callable[[str], Optional[dict[str, Any]]] = storage.get_run
        # 줄이 읽는 작은 보기만 id 로 읽는 길 - 정해 주지 않으면 전문을 읽어 뽑는다
        self.read_view: Callable[[str], Optional[dict[str, Any]]] = lambda rid: run_view(self.read_run(rid))
        self.approvals: dict[str, list[dict[str, Any]]] = {}
        self.chats: dict[str, dict[str, Any]] = {}
        self.agent_names: dict[str, str] = {}
        self.team_names: dict[str, str] = {}
        self.connections: dict[str, dict[str, Any]] = {}
        self.personal_names: dict[str, str] = {}
        self.personal_agent_names: dict[str, str] = {}
        self.places: Optional[_Places] = None
        self.scopes: Scopes = Scopes()
        self.now = time.time()


def _refresh_task(task: dict[str, Any], view: Optional[Callable[[str], Any]], engine: Optional[Callable[[dict[str, Any]], Any]] = None) -> dict[str, Any]:
    """`TaskService.list` 와 같은 읽기 - 기한이 지난 기다림은 닫고(D472 · D551), 끝나지 않은 Task 는 마지막 run 을 따라 다시 적는다. 엔진 스레드에서 도는 Task(D651 3단계)는
    `engine` 이 그 run 줄을 읽는다(서버는 감시자의 표 - `tasks_api.ServerRuns.engine_view`)."""
    try:
        if tasks.awaits_person(task) and task.get("status") == "requested":
            task = tasks.expire_due(task)
        if view is not None and task.get("runs") and task.get("status") not in tasks.TERMINAL:
            # 엔진 읽기는 있을 때만 넘긴다 - 없으면 `refresh_task` 가 엔진에 바로 묻는다(그 두 인자 꼴을 흉내 내는 시험의 가짜도 그대로 맞는다)
            task = tasks.refresh_task(task, view, engine) if engine is not None else tasks.refresh_task(task, view)
    except tasks.TaskError:
        pass
    return task


def ended_views() -> Callable[[str], Optional[dict[str, Any]]]:
    """Task 목록이 끝난 run 을 id 로 읽는 길(D827) - run 이 있는 줄이 하나라도 있을 때 한 번 훑는다. 줄마다 `storage.get_run` 으로 물으면 200줄에 100ms 다."""
    read: Optional[Callable[[str], Optional[dict[str, Any]]]] = None

    def ended(rid: str) -> Optional[dict[str, Any]]:
        nonlocal read
        if read is None:
            read = _walked_views(_run_files(storage.root()))
        return read(rid)
    return ended


def _file_runs(paths: Mapping[str, Path]) -> Callable[[str], Optional[dict[str, Any]]]:
    """동료(계정 세션)의 판이 run 하나를 id 로 읽는 길 - 그 판의 파일 목록(`_member_run_paths` - 창이 고른 것과 같은 목록)의 파일만 읽는다. `storage.get_run` 은
    선택형 DB 색인(D114)이 있으면 `db.available()` 을 먼저 묻고, 스키마는 있는데 이 Workspace 의 바인딩이 없으면 그 자리에서 첫 바인딩을 쓴다(Codex #431 12차) -
    동료의 읽기가 그 쓰기를 일으키지 않게 한다. 보드는 `storage.get_run` 이 얹는 사용량 한도 표지를 읽지 않으므로 같은 답이다. 기록의 id 가 폴더와 다르면 없는 것이다."""
    def read(rid: str) -> Optional[dict[str, Any]]:
        if not storage.valid_run_id(rid):
            return None
        path = paths.get(rid)
        if path is None:
            return None
        try:
            doc = run_record.read(path)
        except (OSError, ValueError):
            return None
        return doc if isinstance(doc, dict) and doc.get("run_id") == rid else None
    return read


def _file_views(paths: Mapping[str, Path]) -> Callable[[str], Optional[dict[str, Any]]]:
    """`_file_runs` 와 같은 파일 · 같은 규칙의 작은 보기 - 바뀌지 않은 파일은 다시 풀지 않는다."""
    def read(rid: str) -> Optional[dict[str, Any]]:
        path = paths.get(rid)
        if path is None:
            return None
        try:
            view = _outside_view(str(path), path.stat())
        except OSError:
            return None
        return view if view is not None and view["run_id"] == rid else None
    return read


def _member_run_paths(root: Path) -> dict[str, Path]:
    """동료의 판이 믿는 run 파일 - id 하나에 파일 하나뿐인 것만(`run_<id>/run.json`), 수정 시각의 새 순. 같은 id 의 파일이 둘 이상이면(복사 · 되살린 폴더) 어느
    쪽인지 정하지 않고 그 id 를 통째로 뺀다 - 창은 한 사본의 범위로 허용하고 상세는 다른 사본으로 채워 다른 범위의 일이 나가지 않게(Codex #431 13차 1). 닫는
    쪽이다. 한 번의 판에서 한 번 만들어 창(`_scan_member_runs`)과 읽기(`_file_runs`)가 같은 목록을 쓴다."""
    index: dict[str, Path] = {}
    dupes: set[str] = set()
    for path, _ in _run_files(root):
        rid = storage._run_id_of(path)
        if not rid:
            continue
        if rid in index:
            dupes.add(rid)
        index[rid] = Path(path)
    for rid in dupes:
        index.pop(rid, None)
    return index


def _member_run_view(manager: Any, read: Callable[[str], Optional[dict[str, Any]]]) -> Callable[[str], Optional[dict[str, Any]]]:
    """동료의 판의 위임 Task 가 따르는 run 보기 - `tasks_api.ServerRuns.view` 와 같은 순서(도는 메모리 핸들 → run 기록 → 끝난 핸들의 결과)에, run 기록만 DB 색인을
    거치지 않는 파일 읽기(`_file_runs`)다."""
    handles = getattr(manager, "handles", None)
    handles = handles if isinstance(handles, dict) else {}

    def view(run_id: str) -> Optional[dict[str, Any]]:
        handle = handles.get(run_id)
        done = getattr(handle, "done", None)
        if handle is not None and done is not None and not done.is_set():
            states = getattr(getattr(handle, "runner", None), "node_states", None) or {}
            waiting = any(isinstance(st, dict) and st.get("state") == "waiting" for st in list(states.values()))
            return {"live": True, "waiting": waiting}
        doc = read(run_id)
        if doc is None and handle is not None:
            doc = getattr(handle, "result", None)
        return doc if isinstance(doc, dict) else None
    return view


def _member_task(task: dict[str, Any], view: Optional[Callable[[str], Any]]) -> dict[str, Any]:
    """동료(계정 세션)의 판의 위임 Task - 마지막 run 을 따른 상태를 그 자리에서만 계산한다(`tasks.derive`, 쓰기 없음). 주인의 읽기(`_refresh_task`)는 읽을 때
    만료를 닫고 run 을 따라 적으며 비용 예약까지 정산하는데(`tasks.expire_due` · `tasks.refresh_task` - 파일 · 감사 · 비용 장부), 동료의 읽기가 주인의 Task 를
    고치지 않게 그 둘을 부르지 않는다(Codex #431 9차 1). 만료가 지난 기다림은 주인이 읽어 닫을 때까지 그대로 보인다.
    상태가 바뀌었으면 시각도 그 자리에서 옮긴다 - 끝난 run 의 기록 시각(run.json 은 끝날 때 한 번 쓴다)이 Task 의 시각보다 늦으면 그것이 `updated_at` 이다. 줄의 정렬 ·
    변경분(`since`)이 그 시각을 읽으므로, 쓰지 않아도 끝난 상태가 변경분에 든다(10차 3). 도는 run 은 시각과 무관하게 변경분에 늘 든다."""
    runs = task.get("runs") or []
    if view is None or not runs or task.get("status") in tasks.TERMINAL:
        return task
    last = runs[-1].get("run_id") if isinstance(runs[-1], dict) else None
    if not isinstance(last, str):
        return task
    try:
        seen = view(last)
        status, result = tasks.derive(task, seen)
    except tasks.TaskError:
        return task
    if (status, result) == (task.get("status"), task.get("result")):
        return task
    out = {**task, "status": status, "result": result}
    finished = None if not isinstance(seen, dict) or seen.get("live") else _epoch(seen.get("timestamp"))
    if finished and finished > (_epoch(task.get("updated_at")) or 0.0):
        out["updated_at"] = _iso(finished)
    return out


def collect(*, manager: Any = None, view: Optional[Callable[[str], Any]] = None, root: Optional[Path] = None,
            run_scan: int = RUN_SCAN, chat_scan: int = CHAT_SCAN, member_orgs: Optional[frozenset[str]] = None,
            refresh: bool = True, engine: Optional[Callable[[dict[str, Any]], Any]] = None) -> Snapshot:
    """원본을 한 번 모은다(스레드에서). `view` 는 위임 Task 의 run 을 따라 적는 읽기(`tasks.RunPort.view`), `manager` 는 실행 관리자(도는 run · 승인 대기열)다.
    `engine` 은 엔진 스레드에서 도는 Task(D651 3단계)의 run 줄을 읽는 쪽이다(주인의 판이 다시 적을 때만 쓴다).
    `member_orgs` 는 계정 세션의 조직(D601) - 주면 run 창을 그 사람에게 보일 수 있는 run 으로만 센다(`_scan_member_runs`). None 은 PC 주인의 판이다.
    `refresh=False` 는 주인의 판을 쓰기 없이 읽는다 - 위임 Task 의 만료 닫기 · run 따라 적기(`tasks.expire_due` · `tasks.refresh_task`)를 하지 않고 동료의 판과 같은
    자리 계산(`_member_task`)만 한다. Task 쓰기의 CAS(D609)가 409 를 내기 전에 아무것도 쓰지 않으려고 쓴다."""
    snap = Snapshot()
    base = root or storage.root()
    member_view, member_paths = None, {}
    if member_orgs is not None:
        member_paths = _member_run_paths(base)       # 창과 읽기가 같은 파일 목록을 쓴다(중복 id 는 뺀 채)
        snap.read_run = _file_runs(member_paths)      # 동료의 판은 run 을 파일에서만 읽는다(DB 색인의 첫 바인딩을 쓰지 않게)
        snap.read_view = _file_views(member_paths)
        member_view = _member_run_view(manager, snap.read_run) if view is not None else None
    elif not refresh:
        # 쓰기 없는 주인의 읽기(D609)도 run 을 파일에서만 읽는다 - `storage.get_run` 은 선택형 DB 색인의 첫 바인딩을 그 자리에서 쓸 수 있다(Codex D609 3차 1).
        # 동료의 판과 같은 파일 읽기 · 같은 run 보기 순서다(`_file_runs` · `_member_run_view`)
        paths = _member_run_paths(base)
        snap.read_run, snap.read_view = _file_runs(paths), _file_views(paths)
        view = _member_run_view(manager, snap.read_run) if view is not None else None
    for task in tasks.shared_tasks():
        if member_orgs is not None:
            task = _member_task(task, member_view)
        else:
            task = _refresh_task(task, view, engine) if refresh else _member_task(task, view)
        if isinstance(task.get("id"), str):
            snap.tasks[task["id"]] = task
    places, scopes = _Places(root, shown=member_orgs is None), read_scopes(base)
    if member_orgs is None:
        files = _run_files(base)
        runs = _scan_runs(base, run_scan, files)
        if refresh:
            snap.read_view = _walked_views(files)
    else:
        runs = _scan_member_runs(member_paths, places, scopes, member_orgs, run_scan)
    live = _live_views(manager)
    if member_orgs is not None:
        # 동료의 판에는 창에 없는 끝난 핸들을 더하지 않는다 - 서버 메모리에 남은 옛 핸들이 창을 넘기고, 주인의 다른 일이 그 핸들을 비울 때 판의 수가 흔들리면
        # 그 양이 드러난다(Codex #431 8차 3). 끝난 run 은 디스크의 기록으로 창이 고른다. 도는 run 은 늘 낸다(줄의 판정이 범위로 거른다)
        live = {rid: v for rid, v in live.items() if v.get("live") or rid in runs}
    runs.update(live)                 # 메모리 핸들이 디스크보다 새롭다
    if member_orgs is None:
        # 동료의 판은 아래 셋을 읽지 않는다 - 동료의 읽기가 주인의 기록을 고치지 않게(Codex #431 10차 1 · 2). 하트비트 읽기는 죽은 CLI run 을 복구하며
        # run.json · scratch · 색인을 쓰고(그 run 은 작업 폴더가 없어 동료의 판에 서지도 않는다), 승인 대기열의 `pending()` 은 기한 지난 노드 승인을 만료로
        # 닫으며 쓴다(동료의 상세는 승인 내용을 싣지 않는다). 동료의 판에는 대화도 서지 않는다
        # 쓰기 없는 읽기(`refresh=False`, D609)는 하트비트를 읽지 않는다 - 그 읽기는 죽은 CLI run 을 복구하며 쓴다. 하트비트가 더하는 것은 이 서버가 띄우지
        # 않은 run(다른 프로세스의 `nabla run`)뿐이라 위임 Task 의 줄(서버가 띄운 run)은 바뀌지 않는다
        if refresh:
            runs.update(_heartbeat_views(set(runs)))
    snap.runs = runs
    snap.approvals = (_approvals_by_run(manager) if refresh else _approval_views_by_run(manager)) if member_orgs is None else {}
    for rid, items in snap.approvals.items():
        if rid in snap.runs and snap.runs[rid].get("live"):
            snap.runs[rid] = {**snap.runs[rid], "waiting": "permission"}
    try:
        # 쓰기 없는 읽기는 대화 목록도 읽지 않는다 - 파일 모드의 목록은 대화 폴더를 만든다(Codex D609 3차 2). 위임 Task 의 줄은 대화를 보지 않는다
        rows = sessions.list_summaries()[:chat_scan] if (member_orgs is None and refresh) else []
    except Exception:  # noqa: BLE001
        rows = []
    for row in rows:
        if isinstance(row, dict) and sessions.valid_sid(row.get("id")):
            snap.chats[row["id"]] = row
    snap.agent_names = _agent_names()
    snap.team_names = _team_names()
    snap.connections, snap.personal_names, snap.personal_agent_names = _requesters()
    snap.places = places
    snap.scopes = scopes
    return snap


# ── 상태 ───────────────────────────────────────────────────────────────
def _last_entry(task: Mapping[str, Any]) -> dict[str, Any]:
    runs = task.get("runs") or []
    return runs[-1] if runs and isinstance(runs[-1], dict) else {}


def _run_entries(chain: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """사슬의 run 줄 - Nabla 실행기의 run(`run_id`)과 엔진 스레드의 줄(D651 3단계 - `engine`, run id 칸이 없다)."""
    return [e for task in chain for e in (task.get("runs") or [])
            if isinstance(e, dict) and (storage.valid_run_id(e.get("run_id")) or task_threads.is_engine_entry(e))]


def _thread_of(chain: Iterable[Mapping[str, Any]]) -> Optional[str]:
    """사슬이 쓴 엔진 스레드(마지막 엔진 줄의 것, D651 3단계) - Tasks 상세의 `Open in Chat` 이 연다. 없으면 None."""
    found = None
    for task in chain:
        found = task_threads.thread_of(task) or found
    return found


def task_status(task: dict[str, Any]) -> tuple[str, Optional[str]]:
    """위임 Task → (상태 낱말, 기다림의 종류). `tasks.STATUSES` 의 닫힌 어휘를 그대로 읽는다(새 상태를 짓지 않는다)."""
    status = task.get("status")
    approval = _obj(task.get("approval"))
    if status == "requested":
        if approval.get("state") == "pending" and not task.get("start_error"):
            if isinstance(task.get("cost"), dict) and task["cost"].get("approval_id") and task["cost"].get("state") not in ("approved",):
                return "waiting", "cost_approval"
            if tasks.is_run_request(task):
                return "waiting", "run_request"
            if task.get("start_approval") is True:
                return "waiting", "approval"
        return "not_started", None
    if status == "waiting":
        # 엔진 스레드에서 도는 Task(D651 3단계)의 기다림은 엔진의 승인 · 질문이다 - 사람이 Inbox 의 Agents waiting for you(또는 Chat)에서 답한다
        return "waiting", ("permission" if task_threads.is_engine_entry(_last_entry(task)) else "review")
    if status == "running":
        return "running", None
    if status == "completed":
        return "done", None
    if status == "failed":
        return "failed", None
    if status == "stopped":
        return "stopped", None
    if status == "rejected":
        return "declined", None
    if status == "withdrawn":
        return "withdrawn", None
    return "not_started", None


def run_status(view: dict[str, Any]) -> tuple[str, Optional[str]]:
    if view.get("live"):
        return ("waiting", view["waiting"]) if view.get("waiting") else ("running", None)
    status = view.get("status")
    if status in ("completed", "ok"):
        return "done", None
    if status == "stopped":
        return "stopped", None
    if status in FAILED_RUN or status is None:
        return "failed", None
    if status == "running":
        return "running", None
    return "failed", None


def _urgent(statuses: Iterable[str]) -> Optional[str]:
    best = None
    for s in statuses:
        if best is None or URGENCY.get(s, 0) > URGENCY.get(best, 0):
            best = s
    return best


# ── 일 하나 ────────────────────────────────────────────────────────────
def _personal_run(view: Mapping[str, Any]) -> bool:
    """즉석 단일 구조(`runs_api._agent_solo_structure` 의 `agent_<id>`)거나 노드가 하나인 run 은 개인 일이다."""
    meta_id = view.get("meta_id") or ""
    nodes = view.get("nodes") or []
    return meta_id.startswith("agent_") or (len(nodes) == 1 and not meta_id) or meta_id.startswith("model_")


def _run_assignee(view: dict[str, Any], snap: Snapshot) -> dict[str, Any]:
    nodes = view.get("nodes") or []
    if _personal_run(view):
        agent = next((n.get("agent") for n in nodes if n.get("agent")), None)
        if agent:
            return {"kind": "agent", "id": agent, "name": snap.agent_names.get(agent) or agent}
        name = view.get("meta_name") or "Model"
        return {"kind": "model", "id": view.get("meta_id"), "name": name.removeprefix("Agent · ")}
    sid = view.get("meta_id")
    return {"kind": "team", "id": sid, "name": snap.team_names.get(sid or "") or view.get("meta_name") or sid or "Team"}


def _team_link(assignee: Mapping[str, Any], snap: Snapshot) -> Optional[str]:
    """줄이 여는 팀 - 저장한 팀뿐이다. 스웜과 에이전트 하나짜리 Routine 의 run 은 팀의 꼴로 적히지만(`meta` 의 id 가 스웜이나 Routine 의 것이다) 열 팀이 없고, 지워진 팀도 그렇다."""
    return assignee["id"] if assignee["kind"] == "team" and assignee["id"] in snap.team_names else None


def _run_executor(view: Optional[Mapping[str, Any]], snap: Snapshot) -> Optional[dict[str, Any]]:
    """실제 실행 기록(`node_executions[]`, skipped 제외)에서만 실행 주체(`executor`)를 해석한다.

    증거가 없으면(실행 기록 비어 있음 · run.json 없음 · skipped 뿐) 선언된 노드나 assignee 로 추론하지 않고 None 을 유지한다.
    """
    if not isinstance(view, Mapping):
        return None
    executed_agents = [a for a in (view.get("executed_agents") or []) if isinstance(a, str) and a]
    executed_models = [m for m in (view.get("executed_models") or []) if isinstance(m, str) and m]
    executed_submodels = [s for s in (view.get("executed_submodels") or []) if isinstance(s, str) and s]
    if not executed_agents and not executed_models:
        return None
    if _personal_run(view):
        model_label = executed_submodels[0] if executed_submodels else (executed_models[0] if executed_models else None)
        if executed_agents:
            aid = executed_agents[0]
            out: dict[str, Any] = {"kind": "agent", "id": aid, "name": snap.agent_names.get(aid) or aid, "runner": "nabla"}
            if model_label:
                out["model"] = model_label
            return out
        mid = executed_models[0]
        name = snap.agent_names.get(mid) or (view.get("meta_name") or mid).removeprefix("Agent · ")
        out = {"kind": "model", "id": mid, "name": name, "runner": "nabla"}
        if executed_submodels:
            out["model"] = executed_submodels[0]
        return out
    sid = view.get("meta_id")
    agents = [{"id": a, "name": snap.agent_names.get(a) or a} for a in executed_agents]
    out = {
        "kind": "team",
        "id": sid,
        "name": snap.team_names.get(sid or "") or view.get("meta_name") or sid or "Team",
        "agents": agents,
        "runner": "nabla",
    }
    if executed_models and not agents:
        out["models"] = executed_models
    return out


def _engine_executor(task: Mapping[str, Any], snap: Snapshot) -> Optional[dict[str, Any]]:
    """채팅 엔진 스레드 실행 기록에서 실제 실행 에이전트를 해석한다(엔진 대상 증거가 없으면 assignee 로 추론하지 않고 None)."""
    runner = _obj(task.get("runner"))
    if runner.get("kind") != task_threads.ENGINE:
        return None
    target = _obj(runner.get("target"))
    aid = _str(target.get("roster_agent")) or _str(target.get("agent_id")) or _str(target.get("driver")) or None
    if not aid:
        return None
    name = snap.agent_names.get(aid) or _str(target.get("name")) or aid
    out: dict[str, Any] = {"kind": "agent", "id": aid, "name": name, "runner": "engine"}
    model = _str(runner.get("model"))
    if model:
        out["model"] = model
    return out


def _task_executor(chain: list[dict[str, Any]], snap: Snapshot) -> Optional[dict[str, Any]]:
    """위임 Task 사슬의 실제 실행 기록(마지막 run 또는 엔진 스레드 줄)에서 `executor` 를 해석한다. 실행 증거가 없으면 None."""
    last_pair: Optional[tuple[dict[str, Any], dict[str, Any]]] = None
    for task in chain:
        for entry in task.get("runs") or []:
            if isinstance(entry, dict) and (storage.valid_run_id(entry.get("run_id")) or task_threads.is_engine_entry(entry)):
                last_pair = (task, entry)
    if last_pair is None:
        return None
    owner_task, entry = last_pair
    if task_threads.is_engine_entry(entry):
        return _engine_executor(owner_task, snap)
    rid = entry.get("run_id")
    view = _run_reader(snap)(rid) if isinstance(rid, str) and storage.valid_run_id(rid) else None
    return _run_executor(view, snap)


def _manager_view(root: Mapping[str, Any], snap: Snapshot) -> Optional[dict[str, Any]]:
    """root Task 의 현재 관리 책임자 — 증거가 없는 기존 Task 는 None(Unassigned)을 유지한다."""
    mgr = tasks.manager_of(dict(root))
    if mgr is None:
        return None
    if mgr["kind"] == "personal_agent":
        name = snap.personal_agent_names.get(mgr["id"]) or mgr["name"]
    else:
        name = snap.agent_names.get(mgr["id"]) or mgr["name"]
    return {"kind": mgr["kind"], "id": mgr["id"], "name": name}


def _assignment_history_view(root: Mapping[str, Any], snap: Snapshot) -> list[dict[str, Any]]:
    """root Task 의 추가 전용 담당·관리자 변경 이력(과거 스냅샷 보존)."""
    rows = tasks.assignment_history_of(dict(root))
    out: list[dict[str, Any]] = []
    for entry in rows:
        item = dict(entry)
        for side in ("from", "to"):
            ref = item.get(side)
            if isinstance(ref, dict) and ref.get("id") and not ref.get("name"):
                ident = str(ref["id"])
                if ref.get("kind") == "personal_agent":
                    name = snap.personal_agent_names.get(ident) or ident
                elif ref.get("kind") == "team":
                    name = snap.team_names.get(ident) or ident
                else:
                    name = snap.agent_names.get(ident) or ident
                item[side] = {**ref, "name": name}
        out.append(item)
    return out


def _run_requester(view: dict[str, Any]) -> dict[str, Any]:
    if view.get("automation_id") or (view.get("source") or "") in ROUTINE_SOURCES:
        return {"kind": "routine", "id": view.get("automation_id"), "name": "Routine"}
    if view.get("source") == "cli":
        return {"kind": "you", "name": "CLI"}
    return {"kind": "you", "name": "You"}


def _chain_root(rid: str, runs: dict[str, dict[str, Any]], read: Callable[[str], Optional[dict[str, Any]]]) -> str:
    """재개 사슬의 뿌리 - `resumed_from` 을 따라 오른다. 훑은 범위 밖의 앞 run 은 한 번 더 읽는다(뿌리가 범위 밖으로 밀려도 ref 가 바뀌지 않게)."""
    seen = {rid}
    cur = rid
    for _ in range(CHAIN_MAX):
        view = runs.get(cur) or read(cur)
        parent = (view or {}).get("resumed_from")
        if not parent or parent in seen:
            return cur
        if (view or {}).get("chat_session_id") or (view or {}).get("task_id"):
            return cur
        seen.add(parent)
        cur = parent
    return cur


def _run_reader(snap: Snapshot) -> Callable[[str], Optional[dict[str, Any]]]:
    def read(rid: str) -> Optional[dict[str, Any]]:
        if rid in snap.runs:
            return snap.runs[rid]
        view = snap.read_view(rid) if storage.valid_run_id(rid) else None
        if view is not None:
            snap.runs[rid] = view
        return view
    return read


def ordered_chain(chain: Iterable[Mapping[str, Any]], lookup: Callable[[str], Any]) -> list[Mapping[str, Any]]:
    """후속 사슬의 차례 - 만든 시각 → 깊이(후속이 부모 뒤) → 갱신 시각 → id. 시각은 초 단위라 같은 초의 Task 가 겹친다 - 파일을 읽은 차례에 맡기면 같은 사슬의
    마지막 Task 가 읽을 때마다 달라진다(Codex #427 2차 2). 보드의 줄과 연결 범위의 판정(`task_contracts`)이 이 차례 하나를 쓴다."""
    def depth(task: Mapping[str, Any]) -> int:
        n, cur, seen = 0, task, {task.get("id")}
        while True:
            parent = cur.get("parent_task")
            if not isinstance(parent, str) or parent in seen:
                break
            found = lookup(parent)
            if not isinstance(found, Mapping):
                break
            seen.add(parent)
            cur, n = found, n + 1
        return n

    members = list(chain)
    if len(members) < 2:
        return members
    return sorted(members, key=lambda t: (_epoch(t.get("created_at")) or 0.0, depth(t), _epoch(t.get("updated_at")) or 0.0, str(t.get("id"))))


def _task_chain(snap: Snapshot) -> dict[str, list[dict[str, Any]]]:
    """위임 Task → 뿌리 id 마다 사슬(만든 차례). 부모가 없거나 고리면 그 Task 가 뿌리다."""
    roots: dict[str, list[dict[str, Any]]] = {}
    for tid, task in snap.tasks.items():
        root = _root_task_id(task, snap.tasks.get) or tid
        roots.setdefault(root, []).append(task)
    for root_id in list(roots):
        roots[root_id] = ordered_chain(roots[root_id], snap.tasks.get)
    return roots


def _assigned(root: dict[str, Any], chain: list[dict[str, Any]]) -> dict[str, Any]:
    """줄의 맡은 쪽을 적은 Task - 담당 인계(D609)는 새 담당의 자식 Task 를 같은 사슬에 붙이므로 맡은 쪽(`agent_id` · `team_id`)을 적은 마지막 Task 가
    지금 담당이다. 후속은 부모의 맡은 쪽을 그대로 실어 값이 같고, 사슬의 누구도 적지 않았으면(경로 계획) 뿌리다."""
    for task in reversed(chain):
        doc = _obj(task.get("assignee"))
        if doc.get("agent_id") or doc.get("team_id"):
            return task
    return root


def _engine_requester(conn: Optional[str], engine: Mapping[str, Any]) -> dict[str, Any]:
    """채팅 엔진의 실행 요청(D655)의 맡긴 쪽 - 엔진 연결이 아니라 요청한 엔진 에이전트와 그 스레드다(D657). 칸은 Inbox 카드 · 승인 창 · TaskFacts 가 Task 의 요청자 칸에서
    읽는 것(`agent` · `agent_name` · `thread_title`)과 같아 화면이 같은 한 줄(`inboxCopy.engineSource`)을 짓는다. 스레드 id · instance 는 싣지 않는다(카드의 Technical
    details 몫). `name` 은 요청 때 적은 이름이고 옛 요청이면 호출자 id(`basic:` 을 뗀다)다. Task 문서의 요청자 칸 - 연결이 읽는 꼴 - 은 그대로다."""
    agent = _str(engine.get("agent"))
    agent_name = _str(engine.get("agent_name")) or None
    return {"kind": tasks.ENGINE_REQUESTER, "id": conn, "name": agent_name or agent.removeprefix("basic:") or "An agent", "agent": agent or None,
            "agent_name": agent_name, "thread_title": _str(engine.get("thread_title")) or None}


def _task_item(root_id: str, chain: list[dict[str, Any]], snap: Snapshot) -> dict[str, Any]:
    root = snap.tasks[root_id]
    last = chain[-1]
    status, waiting_on = task_status(last)
    holder = _assigned(root, chain)
    assignee_doc = _obj(holder.get("assignee"))
    if assignee_doc.get("agent_id"):
        aid = assignee_doc["agent_id"]
        assignee = {"kind": "agent", "id": aid, "name": snap.agent_names.get(aid) or aid}
        kind = "personal"
    elif assignee_doc.get("team_id") or holder.get("plan_team_id"):
        sid = assignee_doc.get("team_id") or holder.get("plan_team_id")
        assignee = {"kind": "team", "id": sid, "name": snap.team_names.get(sid) or sid}
        kind = "team"
    else:
        aid = _str(_obj(holder.get("execution")).get("agent_id")) or _str(holder.get("member")) or None
        assignee = {"kind": "agent", "id": aid, "name": snap.agent_names.get(aid or "") or aid or "Route plan"}
        kind = "personal"
    conn = root.get("connection") if isinstance(root.get("connection"), str) else None
    engine = tasks.engine_requester(root)
    if engine is not None:
        requester = _engine_requester(conn, engine)
    else:
        requester = {"kind": "connection", "id": conn,
                     "name": snap.personal_names.get(conn or "") or conn or "Connection",
                     "service": (snap.connections.get(conn or "") or {}).get("service") or root.get("service")}
    entries = _run_entries(chain)
    runs = [entry for entry in entries if storage.valid_run_id(entry.get("run_id"))]
    updated = max([_epoch(t.get("updated_at")) or 0.0 for t in chain] + [0.0]) or None
    result = _obj(last.get("result"))
    summary = result.get("summary") if isinstance(result.get("summary"), str) else ""
    preview, _ = _cut(summary.strip(), PREVIEW_CHARS)
    live = status in LIVE and bool(entries)
    place = snap.places.project_of(root.get("workspace")) if snap.places else None
    latest = runs[-1]["run_id"] if runs and not task_threads.is_engine_entry(entries[-1]) else None
    links: dict[str, Any] = {"task_id": root_id, "chat_id": None, "team_id": _team_link(assignee, snap), "run_id": latest}
    thread = _thread_of(chain)
    if thread is not None:
        links["thread_id"] = thread                # 엔진 스레드(D651 3단계) - Tasks 상세 · 줄의 `Open in Chat` 이 그 스레드를 연다
    return {
        "ref": root_id, "source": "delegated", "kind": kind,
        "title": _first_line(_obj(root.get("brief")).get("task")) or "Task",
        "assignee": assignee, "requester": requester,
        "manager": _manager_view(root, snap),
        "manager_revision": tasks.manager_revision_of(root),
        "executor": _task_executor(chain, snap),
        "assignment_history": _assignment_history_view(root, snap),
        "status": status, "waiting_on": waiting_on,
        "updated_at": _iso(updated), "started_at": _iso(_epoch(root.get("created_at"))),
        "project": place, "folder": {"name": _str(root.get("workspace_ref")) or _folder_name(root.get("workspace")) or "Scratch folder"},
        "result": {"available": bool(summary.strip()), "kind": "text", "preview": preview},
        "runs": len(entries), "live": live,
        "team": {"id": assignee["id"], "name": assignee["name"]} if kind == "team" else None,
        "links": links,
        "_sort": updated or 0.0, "_latest": latest,
        "_expired": last.get("status") == "withdrawn" and _obj(last.get("approval")).get("reason") == "expired",
        "_start_error": bool(last.get("start_error")),
        "_project_unknown": snap.places.unknown(root.get("workspace")) if place is None and snap.places else None,
    }


def _is_platform(agent_id: Any) -> bool:
    """설계 어시스턴트와의 대화인가 — 코어 이름표의 예약 id 한 벌(`agent_ids.is_reserved`)로 잰다."""
    return agent_ids.is_reserved(agent_id)


def _chat_runs(sid: str, snap: Snapshot) -> list[dict[str, Any]]:
    rows = [v for v in snap.runs.values() if v.get("chat_session_id") == sid and not v.get("task_id")]
    rows.sort(key=lambda v: v.get("started") or v.get("timestamp") or 0.0)
    return rows


def _chat_item(sid: str, row: dict[str, Any], snap: Snapshot) -> Optional[dict[str, Any]]:
    agent = _str(row.get("agent")) or None
    structure = _str(row.get("structure")) or None
    if _is_platform(agent):
        return None
    turns = row.get("turns") if isinstance(row.get("turns"), int) else 0
    runs = _chat_runs(sid, snap)
    if turns <= 0 and not runs:
        return None
    if any(v.get("platform_agent") for v in runs):
        return None
    if agent:
        kind, assignee = "personal", {"kind": "agent", "id": agent, "name": snap.agent_names.get(agent) or agent}
    elif structure:
        kind, assignee = "team", {"kind": "team", "id": structure, "name": snap.team_names.get(structure) or structure}
    else:
        model = _obj(row.get("model"))
        name = _str(model.get("submodel")) or _str(model.get("id")) or "Model"
        kind, assignee = "personal", {"kind": "model", "id": _str(model.get("id")) or None, "name": name}
    if runs:
        status, waiting_on = run_status(runs[-1])
    else:
        status, waiting_on = "done", None
    updated = max([_epoch(row.get("updated_at")) or 0.0] + [v.get("timestamp") or 0.0 for v in runs]) or None
    started = _epoch(row.get("created_at")) or (runs[0].get("started") or runs[0].get("timestamp") if runs else None)
    preview, _ = _cut(_str(row.get("preview")), PREVIEW_CHARS)
    operator = _obj(row.get("operator"))
    requester = ({"kind": "connection", "id": _str(operator.get("id")) or None, "name": _str(operator.get("name")) or _str(operator.get("id")) or "Connection",
                  "service": _str(operator.get("service")) or None}
                 if operator else {"kind": "you", "name": "You"})
    place = snap.places.project_of(_str(row.get("workspace")) or None) if snap.places else None
    return {
        "ref": f"chat-{sid}", "source": "chat", "kind": kind,
        "title": _first_line(row.get("title")) or (_question(runs[0].get("title")) if runs else "") or "Chat",
        "assignee": assignee, "requester": requester,
        "manager": None, "manager_revision": None,
        "executor": _run_executor(runs[-1], snap) if runs else None,
        "assignment_history": [],
        "status": status, "waiting_on": waiting_on,
        "updated_at": _iso(updated), "started_at": _iso(started),
        "project": place, "folder": {"name": _folder_name(_str(row.get("workspace")) or None) or "Scratch folder"},
        "result": {"available": bool(preview), "kind": "chat", "preview": preview},
        "runs": len(runs) or turns, "live": status in LIVE,
        "team": {"id": assignee["id"], "name": assignee["name"]} if kind == "team" else None,
        "links": {"task_id": None, "chat_id": sid, "team_id": _team_link(assignee, snap),
                  "run_id": runs[-1]["run_id"] if runs else None},
        "_sort": updated or 0.0, "_latest": runs[-1]["run_id"] if runs else None,
        "_project_unknown": snap.places.unknown(_str(row.get("workspace")) or None) if place is None and snap.places else None,
    }


def _run_chains(snap: Snapshot) -> dict[str, list[dict[str, Any]]]:
    """대화 · 위임 Task 에 들지 않는 run → 재개 사슬의 뿌리마다(오래된 것부터)."""
    read = _run_reader(snap)
    chains: dict[str, list[dict[str, Any]]] = {}
    for rid, view in list(snap.runs.items()):
        if view.get("chat_session_id") or view.get("task_id") or view.get("platform_agent"):
            continue
        root = _chain_root(rid, snap.runs, read)
        chains.setdefault(root, []).append(view)
    for chain in chains.values():
        chain.sort(key=lambda v: v.get("started") or v.get("timestamp") or 0.0)
    return chains


def _chat_lineage(chain: list[dict[str, Any]], snap: Snapshot) -> bool:
    """사슬의 어느 run 이든 그 재개 계보에 대화 차례(`chat_session_id`) · Del 턴(`platform_agent`) · 옛 chat 출처(`source: chat`)가 있는가 - 계정 세션의 판(D601)이
    대화의 제목 · 결과를 run 으로 내보내지 않게 한다(옛 CLI 의 재개는 `resumed_from` 만 남긴다). 계보를 끝까지 읽지 못하면(지워진 원본 · 깨진 부모 참조 · 고리 · `CHAIN_MAX`)
    대화일 수 있는 것으로 본다 - 닫는 쪽이다. 주인의 판은 이 값을 보지 않는다."""
    read = _run_reader(snap)
    verified: set[str] = set()
    for view in chain:
        cur, walk = view, []
        while True:
            if _chat_marked(cur):
                return True
            parent = cur.get("resumed_from")
            if not parent or parent in verified:
                break
            if parent in walk or len(walk) >= CHAIN_MAX:
                return True
            found = read(parent)
            if found is None:
                return True
            walk.append(parent)
            cur = found
        verified.update(walk)
    return False


def _run_item(root: str, chain: list[dict[str, Any]], snap: Snapshot) -> dict[str, Any]:
    first, last = chain[0], chain[-1]
    status, waiting_on = run_status(last)
    assignee = _run_assignee(last, snap)
    kind = "team" if assignee["kind"] == "team" else "personal"
    updated = max(v.get("timestamp") or 0.0 for v in chain) or None
    has_result = bool(last.get("has_output") or last.get("artifacts"))
    workspace = next((v.get("workspace") for v in reversed(chain) if v.get("workspace")), None)
    place = snap.places.project_of(workspace) if snap.places else None
    return {
        "ref": f"run-{root}", "source": "run", "kind": kind,
        "title": first.get("title") or last.get("title") or assignee["name"],
        "assignee": assignee, "requester": _run_requester(first),
        "manager": None, "manager_revision": None,
        "executor": _run_executor(last, snap),
        "assignment_history": [],
        "status": status, "waiting_on": waiting_on,
        "updated_at": _iso(updated), "started_at": _iso(first.get("started") or first.get("timestamp")),
        "project": place, "folder": {"name": _folder_name(workspace) or "Scratch folder"},
        "result": {"available": has_result, "kind": "text", "preview": last.get("preview") or ""},
        "runs": len(chain), "live": status in LIVE,
        "team": {"id": assignee["id"], "name": assignee["name"]} if kind == "team" else None,
        "links": {"task_id": None, "chat_id": None, "team_id": _team_link(assignee, snap), "run_id": last["run_id"]},
        "_sort": updated or 0.0, "_latest": last["run_id"], "_chat_lineage": _chat_lineage(chain, snap),
        "_project_unknown": ("workspace_unknown" if workspace is None and any(v.get("workspace_unknown") for v in chain)
                             else snap.places.unknown(workspace) if place is None and snap.places else None),
    }


# ── 계약 칸(D597) ──────────────────────────────────────────────────────
def phase_of(status: Any) -> str:
    """묶음 - 기다림 · 도는 중 · 시작 전은 `in_progress`, 나머지는 `done`(D590 의 `IN_PROGRESS` 그대로)."""
    return "in_progress" if status in IN_PROGRESS else "done"


def outcome_of(status: Any, *, expired: bool = False) -> Optional[str]:
    """끝난 일의 결말 - 성공은 `succeeded` 하나뿐이다. 실패 · 멈춤 · 거절 · 철회 · 만료는 그 이름 그대로(Done 묶음에 들어도 성공이 아니다)."""
    if status in IN_PROGRESS:
        return None
    if status == "withdrawn" and expired:
        return "expired"
    return OUTCOMES.get(status, "failed")


def blocked_of(status: Any, waiting_on: Any, *, start_error: bool = False) -> Optional[dict[str, Any]]:
    """막힘 - 사람이 무엇을 해야 일이 움직이는가. 기다림은 그 종류, 시작하지 못한 위임 Task 는 `start_error`. 둘 다 사람의 몫이다(`needs: person`)."""
    if status == "waiting":
        return {"reason": waiting_on if waiting_on in WAITING_ON else "review", "needs": "person"}
    if status == "not_started" and start_error:
        return {"reason": "start_error", "needs": "person"}
    return None


def step_of(view: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """도는 run 의 지금 단계 - 노드 상태가 기다림인 노드가 먼저, 없으면 도는 노드(그래프의 차례). 끝난 run · 상태를 모르는 run 은 None."""
    if not view or not view.get("live"):
        return None
    states = _obj(view.get("node_states"))
    if not states:
        return None
    roles = {n.get("id"): n.get("role") for n in view.get("nodes") or [] if isinstance(n, dict)}
    order = [n.get("id") for n in view.get("nodes") or [] if isinstance(n, dict)] or list(states)
    order += [k for k in states if k not in order]
    for wanted in ("waiting", "running"):
        for nid in order:
            state = _obj(states.get(nid))
            if state.get("state") == wanted:
                return {"node": nid, "role": roles.get(nid), "state": wanted}
    return None


def _last_actor(item: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """마지막 행위자 - 기록 자체가 말해 주는 때만 낸다(감사 원장을 줄마다 읽지 않는다). 모르면 None 이고 상세가 run 기록으로 잇는다.

    시작 · 비용 승인 · 실행 요청을 기다리면 그것을 낸 쪽, 도는 중 · 노드의 기다림 · run 이 끝낸 결말(성공 · 실패)은 맡은 쪽, 거절은 사람, 만료는 Nabla 다.
    멈춤 · 철회 · 시작 전은 누가 했는지 기록에 없다."""
    status, waiting = item.get("status"), item.get("waiting_on")
    assignee, requester = _obj(item.get("assignee")), _obj(item.get("requester"))
    if status == "waiting" and waiting in ("approval", "cost_approval", "run_request"):
        return {k: requester.get(k) for k in ("kind", "id", "name") if requester.get(k) is not None} or None
    if status in ("running", "waiting", "done", "failed"):
        return {"kind": assignee.get("kind") or "agent", "id": assignee.get("id"), "name": assignee.get("name")}
    if status == "declined":
        return {"kind": "you", "name": "You"}
    if status == "withdrawn" and item.get("_expired"):
        return {"kind": "system", "name": "Nabla"}
    return None


_REVISION_KEYS = ("title", "scope", "project", "assignee", "requester", "manager", "manager_revision", "executor",
                   "assignment_history", "status", "waiting_on", "blocked", "step", "updated_at", "last_actor", "runs", "live", "result", "links")


def _revision_of(item: Mapping[str, Any]) -> str:
    """줄의 `revision` - 그 판에 보이는 칸(`_REVISION_KEYS`)의 해시. 동료의 판은 걷고 가린 뒤의 칸으로 다시 잰다(`member_row`)."""
    seed = json.dumps([item.get(k) for k in _REVISION_KEYS], ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _with_revision(item: dict[str, Any]) -> dict[str, Any]:
    """`build_items(…, revisions=False)` 의 줄에 `revision` 을 마저 얹는다 - 한 쪽을 내려고 모든 줄의 해시를 재지 않는다(D827)."""
    item["revision"] = _revision_of(item)
    return item


def _finish(item: dict[str, Any], snap: Snapshot, *, revision: bool = True) -> dict[str, Any]:
    """세 출처의 줄에 계약 칸을 얹는다 - 판정은 위의 함수들 한 벌이다(화면 · CLI · MCP 의 연결 범위 읽기가 같은 값을 본다)."""
    item["scope"] = scope_of(item.get("project"), snap.scopes, unknown=item.get("_project_unknown"))
    item["phase"] = phase_of(item["status"])
    item["outcome"] = outcome_of(item["status"], expired=bool(item.get("_expired")))
    item["blocked"] = blocked_of(item["status"], item.get("waiting_on"), start_error=bool(item.get("_start_error")))
    item["step"] = step_of(snap.runs.get(item.get("_latest") or ""))
    item["depends_on"] = []           # 일 사이의 의존은 아직 기록되지 않는다(분산 PRD §8.5) - 후속 · 재개는 같은 ref 안에 선다
    item["last_actor"] = _last_actor(item)
    return _with_revision(item) if revision else item


def build_items(snap: Snapshot, *, revisions: bool = True) -> list[dict[str, Any]]:
    """세 출처의 일을 한 목록으로 - 최근에 움직인 것부터(같은 시각이면 ref 순 - 쪽 커서가 기대는 전순서). `revisions=False` 는 내보낼 줄에만 `_with_revision` 을 부를 쪽이 쓴다."""
    out: list[dict[str, Any]] = []
    for root_id, chain in _task_chain(snap).items():
        out.append(_task_item(root_id, chain, snap))
    for sid, row in snap.chats.items():
        item = _chat_item(sid, row, snap)
        if item is not None:
            out.append(item)
    for root, chain in _run_chains(snap).items():
        out.append(_run_item(root, chain, snap))
    for item in out:
        _finish(item, snap, revision=revisions)
    out.sort(key=lambda it: (-it["_sort"], it["ref"]))
    return out


# ── 목록 ───────────────────────────────────────────────────────────────
def encode_cursor(sort: float, ref: str) -> str:
    """쪽 커서 - 마지막으로 준 줄의 (정렬 값, ref) 하나를 든 고정 크기 keyset(`updates_cursor` 와 같은 꼴). 다음 쪽은 그 뒤의 줄이다."""
    raw = json.dumps({"v": CURSOR_VERSION, "s": float(sort), "r": ref}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(text: Any) -> Optional[tuple[float, str]]:
    if text in (None, ""):
        return None
    if not isinstance(text, str) or len(text) > CURSOR_CHARS or not set(text) <= _CURSOR_CHARS:
        raise Invalid("cursor is not one this server gave")
    try:
        raw = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise Invalid("cursor is not one this server gave") from None
    if (not isinstance(raw, dict) or set(raw) != {"v", "s", "r"} or raw["v"] != CURSOR_VERSION or isinstance(raw["s"], bool)
            or not isinstance(raw["s"], (int, float)) or not valid_ref(raw["r"])):
        raise Invalid("cursor is not one this server gave")
    try:
        sort = float(raw["s"])               # 아주 큰 정수는 float 로 넘치고(OverflowError), `1e309` · `NaN` 은 유한수가 아니다 - 쪽의 경계가 처음으로 돌아가거나 빈다
    except (OverflowError, ValueError):
        raise Invalid("cursor is not one this server gave") from None
    if not math.isfinite(sort):
        raise Invalid("cursor is not one this server gave")
    return sort, raw["r"]


def _csv(value: Any, allowed: Iterable[str], what: str) -> Optional[frozenset[str]]:
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > 200:
        raise Invalid(f"{what} must be a comma-separated list")
    picked = frozenset(part.strip() for part in value.split(",") if part.strip())
    allowed = tuple(allowed)
    if not picked or not picked <= set(allowed):
        raise Invalid(f"{what} must be among: {', '.join(allowed)}")
    return picked


UNASSIGNED_MANAGER = "unassigned"
NO_EXECUTOR = "none"


def parse_query(kind: Any = None, team: Any = None, project: Any = None, limit: Any = None, *, scope: Any = None, org: Any = None,
                phase: Any = None, status: Any = None, assignee: Any = None, manager: Any = None, executor: Any = None,
                since: Any = None, cursor: Any = None) -> dict[str, Any]:
    """목록의 거름(D590 의 넷 + D597 의 일곱 + 관리/실행 거름). 모두 서버가 건다 - 화면 · CLI · MCP 의 읽기가 같은 결과를 본다."""
    kind = "all" if kind in (None, "") else kind
    if kind == "squad":
        kind = "team"
    if kind not in KINDS:
        raise Invalid("kind must be all, personal or team")
    if team in ("", None):
        team = None
    elif not isinstance(team, str) or not _TEAM_ID.fullmatch(team):
        raise Invalid("team must be a team ID")
    if project in ("", None):
        project = None
    elif project != NO_PROJECT and (not isinstance(project, str) or not _PROJECT_ID.fullmatch(project)):
        raise Invalid("project must be a project ID or none")
    if limit in (None, ""):
        limit = LIST_DEFAULT
    try:
        limit = max(1, min(int(limit), LIST_MAX))
    except (TypeError, ValueError):
        raise Invalid("limit must be a number") from None
    scope = "all" if scope in (None, "") else scope
    if scope not in SCOPE_FILTERS:
        raise Invalid("scope must be all, personal or workspace")
    if org in (None, ""):
        org = None
    elif not valid_org_id(org):
        raise Invalid("org must be an organization ID")
    elif scope != "workspace":
        raise Invalid("org needs scope=workspace")
    if phase in (None, ""):
        phase = None
    elif phase not in PHASES:
        raise Invalid("phase must be in_progress or done")
    statuses = _csv(status, STATUSES, "status")
    who = None
    if assignee not in (None, ""):
        kind_part, _, ident = assignee.partition(":") if isinstance(assignee, str) else ("", "", "")
        if kind_part == "agent" and _TEAM_ID.fullmatch(ident):         # 로스터 id 의 글자도 팀 id 의 글자 안에 든다
            who = ("agent", ident)
        elif kind_part in ("team", "squad") and _TEAM_ID.fullmatch(ident):
            who = ("team", ident)
        else:
            raise Invalid("assignee must be agent:<agent ID> or team:<team ID>")
    mgr = None
    if manager not in (None, ""):
        if manager == UNASSIGNED_MANAGER:
            mgr = (UNASSIGNED_MANAGER, None)
        else:
            kind_part, _, ident = manager.partition(":") if isinstance(manager, str) else ("", "", "")
            if kind_part == "personal_agent" and tasks.valid_connection_id(ident):
                mgr = ("personal_agent", ident)
            elif kind_part == "agent" and _TEAM_ID.fullmatch(ident):
                mgr = ("agent", ident)
            else:
                raise Invalid("manager must be personal_agent:<agent ID>, agent:<agent ID> or unassigned")
    exe = None
    if executor not in (None, ""):
        if executor == NO_EXECUTOR:
            exe = (NO_EXECUTOR, None)
        else:
            kind_part, _, ident = executor.partition(":") if isinstance(executor, str) else ("", "", "")
            if kind_part == "agent" and _TEAM_ID.fullmatch(ident):
                exe = ("agent", ident)
            elif kind_part in ("team", "squad") and _TEAM_ID.fullmatch(ident):
                exe = ("team", ident)
            elif kind_part == "model" and _TEAM_ID.fullmatch(ident):
                exe = ("model", ident)
            else:
                raise Invalid("executor must be agent:<agent ID>, team:<team ID>, model:<model ID> or none")
    after = None
    if since not in (None, ""):
        after = _epoch(since) if isinstance(since, str) and len(since) <= 40 else None
        if after is None:
            raise Invalid("since must be an ISO 8601 time")
    return {"kind": kind, "team": team, "project": project, "limit": limit, "scope": scope, "org": org, "phase": phase,
            "status": statuses, "assignee": who, "manager": mgr, "executor": exe, "since": after, "cursor": decode_cursor(cursor)}


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def matches_assignment(item: Mapping[str, Any], *, manager: Optional[tuple[str, Optional[str]]],
                       executor: Optional[tuple[str, Optional[str]]]) -> bool:
    """Tasks 보드와 연결의 목록에 같은 관리 책임 · 실행 주체 거름을 적용한다."""
    for ref, picked in ((item.get("manager"), manager), (item.get("executor"), executor)):
        if picked is None:
            continue
        if picked[1] is None:
            if ref is not None:
                return False
        elif (_obj(ref).get("kind"), _obj(ref).get("id")) != picked:
            return False
    return True


def _in_scope(item: Mapping[str, Any], scope: str, org: Optional[str]) -> bool:
    """범위 거름 - `all` 만 `unresolved` 를 낸다(배정을 모르는 일은 개인 목록에도 조직 목록에도 넣지 않는다)."""
    kind = _obj(item.get("scope")).get("kind")
    if scope == "all":
        return True
    if scope == "personal":
        return kind == "personal"
    return kind == "workspace" and (org is None or _obj(_obj(item.get("scope")).get("org")).get("id") == org)


def _scope_facets(items: list[dict[str, Any]], scopes: Scopes, places: str = "") -> dict[str, Any]:
    """범위마다의 수 - 화면의 Personal · Organization 과 조직 고르기가 요청을 더 보내지 않는다. 조직은 일이 없어도 선다(설치의 조직 전부)."""
    personal = {"total": 0, "in_progress": 0}
    orgs: dict[str, dict[str, Any]] = {}
    for org in scopes.organizations:
        oid = _str(_obj(org).get("id"))
        if oid:
            orgs[oid] = {"id": oid, "name": _str(org.get("name")) or oid, "workspace": dict(_obj(org.get("workspace"))) or None,
                         "total": 0, "in_progress": 0}
    unresolved = 0
    reasons: dict[str, int] = {}
    for item in items:
        sc = _obj(item.get("scope"))
        busy = item["phase"] == "in_progress"
        if sc.get("kind") == "personal":
            row = personal
        elif sc.get("kind") == "workspace":
            org = _obj(sc.get("org"))
            row = orgs.setdefault(org.get("id") or "", {"id": org.get("id"), "name": org.get("name") or org.get("id"),
                                                        "workspace": sc.get("workspace"), "total": 0, "in_progress": 0})
        else:
            unresolved += 1
            why = _str(sc.get("reason")) or "organizations_unreadable"
            reasons[why] = reasons.get(why, 0) + 1
            continue
        row["total"] += 1
        row["in_progress"] += 1 if busy else 0
    # 범위 판정의 판 - 프로젝트의 배정 · 조직 목록 · 경로 → 프로젝트 규칙(클론 · worktree)이 바뀌면 바뀐다. 그래도 옛 일의 시각은 그대로라 `since` 가 그 일을 내지 않으므로(Codex #427 3),
    # 읽는 쪽은 이 값이 달라지면 목록 전체를 다시 읽는다
    seed = json.dumps([scopes.enabled, scopes.readable, sorted((str(k), json.dumps(v, sort_keys=True, default=str)) for k, v in scopes.places.items()),
                       [json.dumps(o, sort_keys=True, default=str) for o in scopes.organizations], places], default=str)
    return {"enabled": scopes.enabled, "reason": None if scopes.enabled and scopes.readable else scopes.reason,
            "personal": personal, "organizations": list(orgs.values()), "unresolved": unresolved, "unresolved_reasons": reasons,
            "version": hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]}


def _facets(items: list[dict[str, Any]]) -> dict[str, Any]:
    projects_: dict[str, dict[str, Any]] = {}
    teams: dict[str, dict[str, Any]] = {}
    managers_: dict[tuple[str, Optional[str]], dict[str, Any]] = {}
    kinds = {"personal": 0, "team": 0}
    for item in items:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
        place = item.get("project") or {"id": NO_PROJECT, "name": "No project"}
        row = projects_.setdefault(place["id"], {"id": place["id"], "name": place["name"], "count": 0, "state": None, "_sort": 0.0})
        row["count"] += 1
        row["state"] = _urgent([s for s in (row["state"], item["status"]) if s])
        row["_sort"] = max(row["_sort"], item["_sort"])
        if item.get("team") and item["team"].get("id"):
            sq = teams.setdefault(item["team"]["id"], {"id": item["team"]["id"], "name": item["team"]["name"], "count": 0})
            sq["count"] += 1
        mgr = item.get("manager")
        if isinstance(mgr, dict) and mgr.get("kind") and mgr.get("id"):
            key = (str(mgr["kind"]), str(mgr["id"]))
            mrow = managers_.setdefault(key, {"kind": key[0], "id": key[1], "name": str(mgr.get("name") or key[1]), "count": 0})
            mrow["count"] += 1
        else:
            key = (UNASSIGNED_MANAGER, None)
            mrow = managers_.setdefault(key, {"kind": UNASSIGNED_MANAGER, "id": UNASSIGNED_MANAGER, "name": "Unassigned", "count": 0})
            mrow["count"] += 1
    ordered = sorted((r for r in projects_.values() if r["id"] != NO_PROJECT), key=lambda r: r["_sort"], reverse=True)
    if NO_PROJECT in projects_:
        ordered.append(projects_[NO_PROJECT])
    mgr_ordered = sorted((r for k, r in managers_.items() if k[0] != UNASSIGNED_MANAGER), key=lambda r: r["name"].lower())
    if (UNASSIGNED_MANAGER, None) in managers_:
        mgr_ordered.append(managers_[(UNASSIGNED_MANAGER, None)])
    return {"projects": [_public(r) for r in ordered], "teams": sorted(teams.values(), key=lambda r: r["name"].lower()),
            "managers": mgr_ordered, "kinds": kinds}


def list_view(snap: Snapshot, *, kind: str = "all", team: Optional[str] = None, project: Optional[str] = None,
              limit: int = LIST_DEFAULT, scope: str = "all", org: Optional[str] = None, phase: Optional[str] = None,
              status: Optional[frozenset[str]] = None, assignee: Optional[tuple[str, str]] = None,
              manager: Optional[tuple[str, Optional[str]]] = None, executor: Optional[tuple[str, Optional[str]]] = None,
              since: Optional[float] = None, cursor: Optional[tuple[float, str]] = None,
              member: Optional[frozenset[str]] = None) -> dict[str, Any]:
    """`GET /api/task-board` 의 몸(계약 `nabla.task_board/1`). `member` 는 계정 세션이 볼 수 있는 조직(D601) - 주면 그 조직의 일만으로 모든 수 · 쪽을 센다.

    거는 차례: 종류 → (범위 수 `facets.scopes`) → 범위 · 조직 → (프로젝트 · 팀 · 묶음 수 `facets`) → 팀 · 프로젝트 · 묶음 · 상태 · 맡은 쪽 · 관리자 · 실행자 · 변경분(`since`) → 쪽(`cursor`, `limit`).
    그래서 판의 프로젝트 목록과 탭의 수가 지금 범위를 센다. `since` 는 그 시각부터 움직인 줄만(같은 초는 다시 나갈 수 있다 - ref · revision 으로 거른다), 다음 물음의 기준은 `generated_at` 이다."""
    items = build_items(snap, revisions=False)
    if member is not None:
        items = [it for it in items if _member_sees(it, member)]
    if kind != "all":
        items = [it for it in items if it["kind"] == kind]
    if member is None:
        scope_facets = _scope_facets(items, snap.scopes, snap.places.fingerprint if snap.places else "")
    else:
        mine = _member_scopes(snap.scopes, member)
        scope_facets = _scope_facets(items, mine, snap.places.member_fingerprint(frozenset(mine.places)) if snap.places else "")
    items = [it for it in items if _in_scope(it, scope, org)]
    facets = _facets(items)
    facets["phases"] = {p: sum(1 for it in items if it["phase"] == p) for p in PHASES}
    facets["scopes"] = scope_facets
    if team is not None:
        items = [it for it in items if (it.get("team") or {}).get("id") == team]
    if project is not None:
        items = [it for it in items if ((it.get("project") or {}).get("id") or NO_PROJECT) == project]
    if phase is not None:
        items = [it for it in items if it["phase"] == phase]
    if status is not None:
        items = [it for it in items if it["status"] in status]
    if assignee is not None:
        items = [it for it in items if (_obj(it.get("assignee")).get("kind"), _obj(it.get("assignee")).get("id")) == assignee]
    if manager is not None or executor is not None:
        items = [it for it in items if matches_assignment(it, manager=manager, executor=executor)]
    if since is not None:
        # 도는 줄은 늘 낸다 - 단계가 바뀌어도 기록의 시각은 그대로다(시작 시각 · Task 문서의 시각). 같은 ref · revision 은 읽는 쪽이 거른다(Codex #427 3)
        items = [it for it in items if it["_sort"] >= since or it.get("live")]
    total = len(items)
    if cursor is not None:
        mark = (-cursor[0], cursor[1])
        items = [it for it in items if (-it["_sort"], it["ref"]) > mark]
    shown = items[:limit]
    more = len(items) > len(shown)
    rows = [_public(_with_revision(it)) for it in shown]
    return {"schema": SCHEMA, "items": rows if member is None else [member_row(r) for r in rows], "total": total, "truncated": more,
            "next_cursor": encode_cursor(shown[-1]["_sort"], shown[-1]["ref"]) if more and shown else None,
            "facets": facets if member is None else _member_redact(facets), "generated_at": _iso(snap.now)}


# ── 상세 ───────────────────────────────────────────────────────────────
def _find(snap: Snapshot, ref: str) -> Optional[dict[str, Any]]:
    for item in build_items(snap, revisions=False):
        if item["ref"] == ref:
            return _with_revision(item)
    return None


def resolve_ref(snap: Snapshot, ref: str) -> str:
    """후속 Task 의 id 는 그 사슬의 뿌리로 푼다 - Inbox 의 카드는 자기 Task id 로 상세를 열고, 보드의 일은 사슬 하나다(같은 상세).

    `run-<run id>` 는 그 run 을 품은 일로 푼다(TB4, D617) - 한 run 은 한 일에만 든다(위임 Task → 대화 → 재개 사슬의 차례, §5.2). Inbox 의
    `Agents waiting for you` 는 도는 run 의 id 만 알므로, 재개한 run · Task 나 대화의 run 이 기다려도 같은 상세가 열린다. 모르는 run 은 그대로다(404)."""
    if ref.startswith("task_") and ref in snap.tasks:
        for root, chain in _task_chain(snap).items():
            if any(t.get("id") == ref for t in chain):
                return root
    elif ref.startswith("run-"):
        rid = ref[len("run-"):]
        read = _run_reader(snap)
        view = read(rid) if storage.valid_run_id(rid) else None
        if view is None:
            return ref
        task_id = view.get("task_id")
        if isinstance(task_id, str) and task_id in snap.tasks:
            return resolve_ref(snap, task_id)
        if view.get("chat_session_id"):
            return f"chat-{view['chat_session_id']}"
        return f"run-{_chain_root(rid, snap.runs, read)}"
    return ref


def _error_line(text: Any) -> Optional[str]:
    if not isinstance(text, str) or not text.strip():
        return None
    return cut_at_token(" ".join(text.split()), ERROR_CHARS)[0]


#: 오류 글 없이 낱말만 남은 실패의 까닭 - 사람의 한 줄이다(D736)
_ENDED = {"timeout": "It ran out of time", "aborted_budget": "It reached its call limit", "verification_failed": "The checks did not pass",
          "permission_denied": "It did not get approval to start", "approval_hook_missing": "It could not ask for approval"}


def _steps(doc: dict[str, Any], live: Optional[dict[str, Any]], names: Mapping[str, str]) -> list[dict[str, Any]]:
    """노드(에이전트)마다 한 줄 - 마지막 실행의 상태 · 회차 · 오류 · 출력 앞부분. 아직 돌지 않은 노드는 `queued` · 건너뛴 노드는 `skipped`."""
    nodes = _nodes_of(doc.get("structure"))
    if not nodes and live:
        nodes = live.get("nodes") or []
    executions: dict[str, dict[str, Any]] = {}
    runs_per_node: dict[str, int] = {}
    for ex in doc.get("node_executions") or []:
        if isinstance(ex, dict) and isinstance(ex.get("node"), str):
            base = ex["node"].split("#", 1)[0]
            executions[ex["node"]] = ex
            runs_per_node[base] = runs_per_node.get(base, 0) + 1
    states = _obj(doc.get("node_states")) or _obj((live or {}).get("node_states"))
    skipped = set(doc.get("skipped_nodes") or []) if isinstance(doc.get("skipped_nodes"), list) else set()
    deadlocked = set(doc.get("deadlocked_nodes") or []) if isinstance(doc.get("deadlocked_nodes"), list) else set()
    worktrees = _obj(doc.get("worktrees"))
    wt_errors = _obj(doc.get("worktree_errors"))
    out = []
    for node in nodes[:STEP_MAX]:
        nid = node["id"]
        ex = executions.get(nid) or next((e for k, e in reversed(list(executions.items())) if k.split("#", 1)[0] == nid), None)
        state = _obj(states.get(nid))
        # 재개(D19)가 앞 run 의 출력을 복원한 노드 - 러너는 `skipped`(reason `resume`)로 적지만 사람에게는 "앞 run 에서 끝남" 이다
        earlier = ex is None and state.get("state") == "skipped" and state.get("reason") == "resume"
        if nid in deadlocked:
            status = "failed"
        elif earlier:
            status = "done"
        elif ex is not None:
            status = {"ok": "done", "stopped": "stopped", "skipped": "skipped"}.get(ex.get("status"), "failed")
        elif state.get("state") in ("waiting", "running", "queued", "done", "failed", "stopped", "skipped"):
            status = state["state"]
        elif nid in skipped:
            status = "skipped"
        else:
            status = "queued"
        ex = run_record.whole(doc.get("run_dir"), ex) if ex is not None else None       # 호출이 많은 run 의 기록은 앞부분뿐이다
        output, truncated = _cut((ex or {}).get("output_raw"), OUTPUT_PREVIEW_CHARS)
        agent = node.get("agent") or _str((ex or {}).get("agent_id")) or None
        error = _error_line((ex or {}).get("error") or (ex or {}).get("parse_error"))
        out.append({
            "node": nid, "role": node.get("role"), "agent": {"id": agent, "name": names.get(agent or "") or agent} if agent else None,
            "status": status, "iterations": runs_per_node.get(nid, 0), "earlier": earlier,
            "error": _ENDED.get(error or "", error) or ("Never ran — the team could not schedule it" if nid in deadlocked else None),
            "output": output, "output_truncated": truncated,
            "waiting": ("permission" if state.get("reason") == "awaiting_permission" else "review") if state.get("state") == "waiting" else None,
            "worktree": ({"name": _folder_name(worktrees.get(nid)), "error": None} if isinstance(worktrees.get(nid), str)
                         else {"name": None, "error": _error_line(wt_errors.get(nid))} if wt_errors.get(nid) else None),
        })
    return out


def why_failed(doc: dict[str, Any], steps: Optional[list[dict[str, Any]]] = None) -> Optional[str]:
    """실패한 run 의 까닭 한 줄 - 처음 실패한 노드의 오류, 없으면 run 의 오류. Runs 의 상세(`runs_api`)도 이 줄을 싣는다. 결말의 낱말보다 더 할 말이 없으면 None."""
    steps = _steps(doc, None, {}) if steps is None else steps
    return next((s["error"] for s in steps if s.get("status") == "failed" and s.get("error")), None) or _error_line(doc.get("error"))


def _code(doc: dict[str, Any], steps: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """코드 일의 두 칸 - (a) 에이전트마다의 작업(worktree 를 쓴 노드) · (b) 통합 · 검증(검사 판정 · 풀리지 않은 검사 · 교착 · 병합 · 시험 기록)."""
    outcome = _obj(doc.get("outcome"))
    per_agent = [{"node": s["node"], "role": s["role"], "agent": s["agent"], "status": s["status"], "folder": (s["worktree"] or {}).get("name"),
                  "fallback": (s["worktree"] or {}).get("error")} for s in steps if s.get("worktree")]
    unresolved = outcome.get("unresolved") if isinstance(outcome.get("unresolved"), list) else []
    verdict = outcome.get("verifier_verdict")
    integration = _obj(doc.get("integration"))          # 통합 기록(D619) - 러너가 run 끝에 `_integration_record` 로 쓴다. 잴 것이 없던 run · 옛 run 에는 없어 `.get` 으로 읽는다(불변식 5)
    checks = {
        "verdict": cut_at_token(verdict, 200)[0] if isinstance(verdict, str) and verdict else None,
        "unresolved": [{"checker": _str(_obj(u).get("checker")) or None, "reason": _error_line(_obj(u).get("reason") or _obj(u).get("verdict"))}
                       for u in unresolved[:20]],
        "verification_failed": doc.get("status") == "verification_failed",
        "deadlocked": sorted(doc.get("deadlocked_nodes") or [])[:20] if isinstance(doc.get("deadlocked_nodes"), list) else [],
        "merge": _obj(integration.get("merge")) or None,
        "tests": _obj(integration.get("tests")) or None,
        "final_node": _str(doc.get("final_output_node")) or None,
    }
    has_checks = bool(checks["verdict"] or checks["unresolved"] or checks["verification_failed"] or checks["deadlocked"] or checks["merge"] or checks["tests"])
    if not per_agent and not has_checks:
        return None
    return {"per_agent": per_agent, "integration": checks}


def _artifact_names(doc: dict[str, Any]) -> list[str]:
    out = []
    for row in doc.get("artifacts") or []:
        path = _obj(row).get("path") if isinstance(row, dict) else row
        name = _folder_name(path) if isinstance(path, str) else None
        if name and name not in out:
            out.append(name)
        if len(out) >= 50:
            break
    return out


#: Task 의 상태(엔진 줄에 적힌 끝 상태) → 보드의 낱말
_TASK_WORD = {"completed": "done", "failed": "failed", "stopped": "stopped", "running": "running", "waiting": "waiting"}


def _engine_row(entry: dict[str, Any], kind: str, item: Optional[Mapping[str, Any]],
                executor: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """엔진 스레드의 run 줄 하나(D651 3단계)의 기록 한 줄 - run.json 이 없으므로 Task 의 기록에서 짓는다. 사슬의 마지막 줄(`item` 을 준다)은 그 일의 지금 상태이고,
    앞 줄은 Task 가 끝날 때 적힌 끝 상태다(`tasks._refresh_engine`). `run_id` 는 엔진의 run id(없으면 None)이고 `thread_id` 가 Chat 에서 열 스레드다."""
    eng = _obj(entry.get("engine"))
    if item is not None:
        status = str(item.get("status") or "running")
    else:
        status = _TASK_WORD.get(_str(eng.get("status")), "done")
    return {"run_id": eng.get("run_id") if isinstance(eng.get("run_id"), str) else None, "kind": kind, "status": status,
            "raw_status": None, "at": _str(entry.get("started_at")) or None, "title": None, "live": item is not None and status in LIVE,
            "thread_id": eng.get("thread_id"), "executor": executor}


def _run_history(views: list[dict[str, Any]], kinds: dict[str, str], snap: Optional[Snapshot] = None) -> list[dict[str, Any]]:
    out = []
    for view in views:
        status, _ = run_status(view)
        out.append({"run_id": view["run_id"], "kind": kinds.get(view["run_id"], "run"), "status": status,
                    "raw_status": view.get("status"), "at": _iso(view.get("started") or view.get("timestamp")),
                    "title": view.get("title") or None, "live": bool(view.get("live")),
                    "executor": _run_executor(view, snap) if snap is not None else None})
    return out


def _waiting_detail(item: dict[str, Any], *, task: Optional[dict[str, Any]], live: Optional[dict[str, Any]], approvals: list[dict[str, Any]],
                    steps: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if item["status"] != "waiting":
        return None
    out: dict[str, Any] = {"on": item.get("waiting_on"), "nodes": [], "actions": []}
    if task is not None and task.get("status") == "waiting" and task_threads.is_engine_entry(_last_entry(task)):
        # 엔진 스레드의 요청(D651 3단계) - 승인류는 Inbox 의 Agents waiting for you 에서 답하고, 글 답은 Chat 의 그 스레드에서 한다(설계 §4.8)
        out["where"] = "engine"
        out["summary"] = "The agent is waiting for you. Answer it in Inbox, or open the conversation in Chat."
        return out
    if task is not None:
        out["where"] = "inbox"
        conditions = _obj(task.get("start_view"))
        out["summary"] = {"cost_approval": "Approve the cost of this task in Inbox",
                          "run_request": "Approve or decline this team run request in Inbox",
                          "approval": "Approve or decline starting this task in Inbox",
                          "review": "The run is waiting for a person"}.get(item.get("waiting_on") or "", "Waiting for a person")
        if conditions:
            out["conditions"] = {k: conditions.get(k) for k in ("agent", "model", "effort", "permission", "folder") if k in conditions}
        return out
    out["where"] = "chat" if item["source"] == "chat" else ("team" if item["kind"] == "team" else "runs")
    for step in steps:
        if step.get("waiting"):
            out["nodes"].append({"node": step["node"], "role": step["role"], "on": step["waiting"]})
    for row in approvals[:10]:
        action = _obj(row.get("action"))
        out["actions"].append({"node": _str(row.get("node")) or None, "tool": _str(action.get("tool")) or None,
                               "summary": _error_line(action.get("summary") or action.get("command") or action.get("path"))})
    out["summary"] = ("An agent asks for permission to go on" if item.get("waiting_on") == "permission"
                      else "A person needs to review or answer before the run goes on")
    return out


def detail_view(snap: Snapshot, ref: str, *, read_run: Callable[[str], Any] = storage.get_run, member: Optional[frozenset[str]] = None) -> dict[str, Any]:
    """`GET /api/task-board/{ref}` 의 몸 - 목록의 줄에 상세 칸(§5.5)을 더한다. `member` 를 주면(계정 세션, D601) 그 조직의 일만 열고 걷은 상세를 돌려준다 -
    다른 일은 없는 일과 같은 404 다."""
    if not valid_ref(ref):
        raise NotFound("Task not found")
    ref = resolve_ref(snap, ref)
    item = _find(snap, ref)
    if item is not None and member is not None and not _member_sees(item, member):
        item = None
    if item is None:
        raise NotFound("Task not found")
    views: list[dict[str, Any]] = []
    kinds: dict[str, str] = {}
    task: Optional[dict[str, Any]] = None
    chain_tasks: list[dict[str, Any]] = []
    history: list[Any] = []                 # 차례대로 - Nabla run 의 보기, 또는 엔진 스레드의 줄(D651 3단계, 이미 그린 줄)
    engine_last = False
    if item["source"] == "delegated":
        chain_tasks = _task_chain(snap).get(ref) or []
        task = chain_tasks[-1] if chain_tasks else None
        read = _run_reader(snap)
        entries = _run_entries(chain_tasks)
        last_entry = entries[-1] if entries else None
        engine_last = task_threads.is_engine_entry(last_entry)
        for t in chain_tasks:
            for entry in t.get("runs") or []:
                kind = "follow_up" if t.get("parent_task") else ("retry" if _obj(entry).get("kind") == "retry" else "initial")
                if task_threads.is_engine_entry(entry):
                    history.append(_engine_row(entry, kind, item if entry is last_entry else None, _engine_executor(t, snap)))
                    continue
                rid = _obj(entry).get("run_id")
                view = read(rid) if storage.valid_run_id(rid) else None
                if view is not None:
                    views.append(view)
                    history.append(view)
                    kinds[rid] = kind
    elif item["source"] == "chat":
        views = _chat_runs(ref[len("chat-"):], snap)
        kinds = {v["run_id"]: "turn" for v in views}
    else:
        views = _run_chains(snap).get(ref[len("run-"):]) or []
        kinds = {v["run_id"]: ("initial" if i == 0 else "retry") for i, v in enumerate(views)}
    # 사슬의 마지막 일이 엔진 스레드에 있으면(D651 3단계) Nabla 의 run 기록 · 단계 · 코드는 앞의 일의 것이라 싣지 않는다
    last_view = views[-1] if views and not engine_last else None
    doc: dict[str, Any] = {}
    if last_view is not None and not last_view.get("live"):
        full = read_run(last_view["run_id"])
        doc = full if isinstance(full, dict) else {}
    live = last_view if last_view is not None and last_view.get("live") else None
    steps = _steps(doc, live, snap.agent_names) if (doc or live) else []
    approvals = snap.approvals.get(last_view["run_id"], []) if last_view is not None else []
    out = _public(item)
    out["history"] = _run_history(views, kinds, snap) if item["source"] != "delegated" else [
        row if "thread_id" in row else _run_history([row], kinds, snap)[0] for row in history]
    out["steps"] = steps
    out["code"] = _code(doc, steps) if doc else None
    out["waiting"] = _waiting_detail(item, task=task, live=live, approvals=approvals, steps=steps)
    # 결과
    result: dict[str, Any] = {"available": False, "text": "", "truncated": False, "artifacts": [], "run_id": None, "verified": None}
    if task is not None:
        summary = _obj(task.get("result")).get("summary")
        text, cut = _cut(summary if isinstance(summary, str) else "", RESULT_CHARS)
        result.update(available=bool(text.strip()), text=text, truncated=cut, verified=False,
                      run_id=last_view["run_id"] if last_view else None)
        if engine_last:
            result["thread_id"] = _obj(item.get("links")).get("thread_id")     # 결과는 엔진 스레드의 마지막 답이다(D651 3단계) - Chat 에서 그 대화를 연다
        origin = _obj(task.get("origin"))
        out["task"] = {"id": task["id"], "permission": task.get("permission"), "connection": task.get("connection"),
                       "service": _str(task.get("service")) or None, "source": tasks.source_of(task)["kind"],
                       # 바깥 대화의 주소는 모델이 보낸 표시일 뿐이다(`claimed`) - 글로만 그린다
                       "conversation_ref": _str(origin.get("conversation_ref")) or None,
                       "share_result": task.get("share_result") if tasks.is_run_request(task) else None,
                       "start_error": _error_line(_obj(task.get("start_error")).get("detail")),
                       "approval": {k: _obj(task.get("approval")).get(k) for k in ("state", "by", "at", "reason")},
                       # 실행 자리(D651 3단계) - `Runs in Chat` · `Runs in Nabla` 와 까닭 한 줄(엔진이 돌리지 못한 까닭 - 계정 불일치 · 엔진이 꺼짐 …). 팀은 None
                       "runner": task_threads.condition(task)}
    elif doc:
        final = doc.get("final_output") if isinstance(doc.get("final_output"), str) else ""
        text, cut = _cut(final, RESULT_CHARS)
        result.update(available=bool(text.strip() or doc.get("artifacts")), text=text, truncated=cut,
                      artifacts=_artifact_names(doc), run_id=doc.get("run_id"))
    if item["source"] == "chat":
        result["chat_id"] = ref[len("chat-"):]
        if not result["available"] and item["result"]["preview"]:
            result.update(available=True, text=item["result"]["preview"])
    out["result"] = result
    if item["status"] == "failed":
        out["failure"] = why_failed(doc, steps) or _error_line(_obj(_obj(task).get("result")).get("error")) or _ENDED.get(doc.get("status") or "")
    # 다시 돌리기 - 사람이 돌린 run 사슬은 D19 의 재개, 위임 Task 는 같은 Task 에 붙는 재시도(TB5, D627)
    retry: dict[str, Any] = {"available": False, "run_id": None, "reason": None}
    if item["source"] == "run":
        if last_view is not None and not last_view.get("live") and item["status"] in ("failed", "stopped") and doc.get("structure"):
            retry.update(available=True, run_id=last_view["run_id"])
        elif item["status"] in ("failed", "stopped"):
            retry["reason"] = "This run can't be resumed — it has no saved team to pick up from"
    elif item["source"] == "chat" and item["status"] in ("failed", "stopped"):
        retry["reason"] = "Continue in the chat to try again"
    elif item["source"] == "delegated" and item["status"] in ("failed", "stopped"):
        # 위임 Task 의 재시도(TB5, D627) - 같은 Task 의 기록 끝에 `retry` run 이 선다(`POST /api/task-board/{ref}/retry` - 화면은 `via` 로 길을 고른다).
        # 판정의 정본은 서비스(`tasks.TaskService.retry` - 연결 · 범위를 다시 잰다)이고 여기는 단추를 세울지만 정한다. 엔진 스레드의 Task(D651 3단계)는 같은 지시를
        # 같은 스레드에 다시 보낸다 - 이을 Nabla run 이 없으므로 `run_id` 는 비고 그 스레드를 싣는다
        if isinstance(_obj(task).get("cost"), dict):
            retry["reason"] = tasks.RETRY_PAID
        elif engine_last:
            retry.update(available=True, via="task", thread_id=_obj(item.get("links")).get("thread_id"))
        elif last_view is not None and not last_view.get("live") and doc.get("structure"):
            retry.update(available=True, run_id=last_view["run_id"], via="task")
        else:
            retry["reason"] = "This task can't be retried — its run has no saved team to pick up from"
    out["retry"] = retry
    # 잇는 기록은 목록의 줄과 같은 꼴이다(`links`) - 마지막 run 은 상세가 실제로 읽은 run 으로 맞춘다
    out["links"] = {**_obj(item.get("links")), "run_id": last_view["run_id"] if last_view else _obj(item.get("links")).get("run_id")}
    # 다음 단계 - 팀의 아직 돌지 않은 첫 노드(그래프의 차례). 사람의 몫이면 `blocked` 가 먼저다
    upcoming = next((s for s in steps if s.get("status") == "queued"), None)
    out["next_step"] = {"node": upcoming["node"], "role": upcoming.get("role")} if upcoming else None
    out["schema"] = SCHEMA
    out["generated_at"] = _iso(snap.now)
    return out if member is None else member_detail(out, item)


# ── 연결 범위의 Task 하나(MCP `get_task` · `list_tasks`) ──────────────────
def _root_task_id(task: Mapping[str, Any], read: Callable[[str], Optional[dict[str, Any]]] = tasks.read_task) -> Optional[str]:
    """후속 사슬의 뿌리 - 보드의 ref 다. 사라진 부모와 고리에서 멈춘다."""
    cur = task
    seen = {task.get("id")}
    while True:
        parent = cur.get("parent_task")
        if not isinstance(parent, str) or parent in seen:
            break
        found = read(parent)
        if not isinstance(found, dict):
            break
        seen.add(parent)
        cur = found
    return cur.get("id") if isinstance(cur.get("id"), str) else None


def task_contracts(docs: Iterable[Mapping[str, Any]], manager: Any = None, *, view: Optional[Callable[[str], Any]] = None,
                   pool: Optional[Iterable[Mapping[str, Any]]] = None,
                   engine: Optional[Callable[[dict[str, Any]], Any]] = None,
                   ended: Optional[Callable[[str], Optional[dict[str, Any]]]] = None) -> dict[str, dict[str, Any]]:
    """위임 Task 들 → Task id 마다 보드 줄의 판정(상태 낱말 · 묶음 · 결말 · 막힘 · 지금 단계 · 마지막 run). 연결 범위의 읽기가 쓴다.

    같은 후속 사슬의 Task 는 모두 같은 칸을 낸다 - 줄의 상태는 사슬의 마지막 Task(만든 차례)와 사슬의 마지막 run 이다(보드의 `_task_item` 과 같다). 부모와 후속이 같은 ref 로
    다른 결말을 내면 ref 로 합치는 쪽이 실패를 성공으로 덮는다(Codex #427 4). `docs` 는 이 응답이 방금 다시 적은 판이고 그것이 이긴다. 사슬의 다른 Task 는 차례를 정하기
    전에 모두 `view`(Task 라우트와 같은 run 읽기)로 보드와 같은 읽기를 지난다. 범위 · 프로젝트 · 다른 일은 싣지 않는다 - 연결은 자기가 맡긴 Task 의 열람자다(최소 권한, D597 7).
    엔진 스레드에서 도는 Task(D651 3단계)는 `engine` 이 그 run 줄을 읽고, 마지막 run 칸(`run_id`)은 Nabla 실행기의 run 만이다 - 엔진의 id 는 연결에게 나가지 않는다.
    `ended` 는 실행 주체를 읽을 끝난 run 의 작은 보기다(`ended_views`) - 없으면 `view` 가 run 을 통째로 읽는다."""
    known: dict[str, dict[str, Any]] = {}
    for t in (pool if pool is not None else tasks.shared_tasks()):
        if isinstance(t, Mapping) and isinstance(t.get("id"), str):
            known[t["id"]] = dict(t)
    asked = [dict(d) for d in docs if isinstance(d, Mapping) and isinstance(d.get("id"), str)]
    settled = {d["id"] for d in asked}             # 이 응답이 방금 다시 적은 판 - 다시 읽지 않는다
    for d in asked:
        known[d["id"]] = d
    roots = {tid: _root_task_id(t, known.get) or tid for tid, t in known.items()}
    chains: dict[str, list[dict[str, Any]]] = {}
    for tid, root in roots.items():
        chains.setdefault(root, []).append(known[tid])
    live = _live_views(manager) if manager is not None else {}
    snap_names = Snapshot()
    snap_names.agent_names = _agent_names()
    snap_names.team_names = _team_names()
    _, _, snap_names.personal_agent_names = _requesters()
    out: dict[str, dict[str, Any]] = {}
    for d in asked:
        root = roots.get(d["id"]) or d["id"]
        members = chains.setdefault(root, [d])
        # 차례를 정하기 전에 사슬 전체를 보드(`collect`)와 같은 읽기로 다시 적는다 - 저장된 판의 상태 · 갱신 시각으로 고르면 run 이 이미 실패한 형제를 건너뛰고
        # 다른 형제의 성공을 낼 수 있다(Codex #427 3차 2)
        for i, member in enumerate(members):
            if member["id"] not in settled:
                members[i] = known[member["id"]] = _refresh_task(member, view, engine)
                settled.add(member["id"])
        chain = ordered_chain(members, known.get)
        last = chain[-1]
        root_doc = known.get(root) or chain[0]
        status, waiting = task_status(last)
        entries = _run_entries(chain)
        latest = entries[-1].get("run_id") if entries and not task_threads.is_engine_entry(entries[-1]) else None
        expired = last.get("status") == "withdrawn" and _obj(last.get("approval")).get("reason") == "expired"
        # 실제 실행 주체(executor) 해석 — 사슬의 마지막 실행 기록 기준
        contract_executor: Optional[dict[str, Any]] = None
        last_pair: Optional[tuple[Mapping[str, Any], dict[str, Any]]] = None
        for member in chain:
            for entry in member.get("runs") or []:
                if isinstance(entry, dict) and (storage.valid_run_id(entry.get("run_id")) or task_threads.is_engine_entry(entry)):
                    last_pair = (member, entry)
        if last_pair is not None:
            owner_task, last_entry = last_pair
            if task_threads.is_engine_entry(last_entry):
                contract_executor = _engine_executor(owner_task, snap_names)
            else:
                rid = last_entry.get("run_id")
                rv = live.get(rid) if isinstance(rid, str) else None
                if rv is None and isinstance(rid, str) and storage.valid_run_id(rid):
                    if ended is not None:
                        rv = ended(rid)
                    else:
                        seen_doc = view(rid) if callable(view) else storage.get_run(rid)
                        if isinstance(seen_doc, dict) and not seen_doc.get("live"):
                            rv = run_view(seen_doc)
                contract_executor = _run_executor(rv, snap_names)
        out[d["id"]] = {"schema": SCHEMA, "ref": root, "status": status, "waiting_on": waiting, "phase": phase_of(status),
                        "outcome": outcome_of(status, expired=expired),
                        "blocked": blocked_of(status, waiting, start_error=bool(last.get("start_error"))),
                        "step": step_of(live.get(latest)) if latest else None, "run_id": latest,
                        "manager": _manager_view(root_doc, snap_names),
                        "manager_revision": tasks.manager_revision_of(root_doc),
                        "executor": contract_executor,
                        "assignment_history": _assignment_history_view(root_doc, snap_names)}
    return out


# ── 서비스 ─────────────────────────────────────────────────────────────
class Board:
    """라우트 · CLI 가 같이 쓰는 비동기 문. `service` 는 위임 Task 의 상태를 따라 적는 `tasks.TaskService`(run 읽기 `port.view`), `manager` 는 실행 관리자다."""

    def __init__(self, service: Any = None, manager: Any = None, *, root: Optional[Path] = None):
        self.service = service
        self.manager = manager
        self.root = root

    def _view(self) -> Optional[Callable[[str], Any]]:
        port = getattr(self.service, "port", None)
        view = getattr(port, "view", None)
        return view if callable(view) else None

    def _engine(self) -> Optional[Callable[[dict[str, Any]], Any]]:
        """엔진 스레드에서 도는 Task(D651 3단계)의 run 줄을 읽는 쪽 - 서비스의 것(`TaskService.engine_view`)이다. 없으면 `tasks.refresh_task` 가 엔진에 바로 묻는다."""
        engine = getattr(self.service, "engine_view", None)
        return engine if callable(engine) else None

    async def revision(self, ref: Any) -> Optional[str]:
        """주인 판의 그 일의 지금 `revision`(목록 · 상세의 줄과 같은 값) - Task 쓰기의 CAS(D609)가 잰다. 후속 Task 의 id 는 그 사슬의 줄로 푼다(`resolve_ref`).
        **쓰기 없이** 읽는다(`refresh=False`) - 사람이 읽은 GET 이 이미 만료 · run 따라 적기를 저장했으므로 같은 값이 나오고, 그 뒤에 바뀐 것만 다르게 나온다.
        줄이 없으면 None. 동료의 판으로 재는 길은 아직 없다 - Task 쓰기 라우트가 주인 몫(`HOST` · `LOCAL_RUN`)이다."""
        if not valid_ref(ref):
            return None
        snap = await asyncio.to_thread(functools.partial(self.snapshot, None, refresh=False))
        try:
            item = await asyncio.to_thread(functools.partial(detail_view, snap, ref, read_run=snap.read_run))
        except NotFound:
            return None
        value = item.get("revision")
        return value if isinstance(value, str) else None

    async def current_task(self, ref: Any) -> Optional[str]:
        """보드의 일 하나(위임 Task 의 줄, 또는 그 후속 사슬의 Task id)의 지금 Task id - 줄과 같은 차례(`_task_chain`)의 사슬 마지막. 담당 인계(D609)가 원 Task 로
        삼는다 - 뿌리를 넘기면 이미 기다리는 후속과 새 담당의 자식이 한 줄에 둘 남는다. 위임 Task 의 줄이 아니면 None. `revision` 처럼 쓰기 없이 읽는다."""
        if not valid_ref(ref) or not ref.startswith("task_"):
            return None
        snap = await asyncio.to_thread(functools.partial(self.snapshot, None, refresh=False))
        chain = _task_chain(snap).get(resolve_ref(snap, ref))
        return chain[-1]["id"] if chain else None

    def snapshot(self, member_orgs: Optional[frozenset[str]] = None, *, refresh: bool = True) -> Snapshot:
        return collect(manager=self.manager, view=self._view(), root=self.root, member_orgs=member_orgs, refresh=refresh, engine=self._engine())

    async def list(self, *, kind: Any = None, team: Any = None, project: Any = None, limit: Any = None, scope: Any = None, org: Any = None,
                   phase: Any = None, status: Any = None, assignee: Any = None, manager: Any = None, executor: Any = None,
                   since: Any = None, cursor: Any = None, member: Optional[str] = None) -> dict[str, Any]:
        """`member` 는 계정 세션의 `usr_` id(서버가 인증한 신원, D601) - 주면 그 사람의 조직의 일만 센다. None 은 PC 주인이다."""
        query = parse_query(kind, team, project, limit, scope=scope, org=org, phase=phase, status=status, assignee=assignee,
                            manager=manager, executor=executor, since=since, cursor=cursor)
        orgs = None if member is None else await asyncio.to_thread(member_orgs, self.root or storage.root(), member)
        snap = await asyncio.to_thread(self.snapshot, orgs)
        return await asyncio.to_thread(functools.partial(list_view, snap, **query, member=orgs))

    async def detail(self, ref: Any, *, member: Optional[str] = None) -> dict[str, Any]:
        if not valid_ref(ref):
            raise NotFound("Task not found")
        orgs = None if member is None else await asyncio.to_thread(member_orgs, self.root or storage.root(), member)
        snap = await asyncio.to_thread(self.snapshot, orgs)
        return await asyncio.to_thread(functools.partial(detail_view, snap, ref, member=orgs, read_run=snap.read_run))
