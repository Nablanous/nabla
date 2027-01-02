"""엔진 스레드 API(포크 계약 6a)의 Nabla 쪽 — 동기 클라이언트 · 기록 저장 · 대상 해석 · 호출자 허락(D651 3단계).

Nabla 는 자기 채팅 턴을 돌리지 않는다(D651 3단계). 사람(이 PC 주인)의 터미널 대화(TUI)와, 사람이 승인한 위임 Task 가운데 엔진이 돌릴 수 있는 일과, Chat 에서 도는
Routine(D823)은 엔진 스레드다. 이 모듈은 그 스레드를 엔진 서버의 `/api/nabla/threads*`(포크의 `NablaThreadApi`)로 만들고 · 보내고 · 읽고 · 멈추고 · 요청에 답한다. 주인 라우트는
`backend/engine_threads_api.py`, 묶음 상태를 읽는 감시자는 `backend/engine_watch.py`, 비용 문의 판정 줄은 `backend/spend_chat_engine.py`(결제 보호 경로)다.

- **인증.** embed 비밀(계약 6)을 다시 쓴다 - 부를 때마다 파일에서 읽어 `X-Nabla-Embed-Secret` 머리에만 싣고 어디에도 찍지 않는다. 엔진의 서버 출처를 직접 부르고
  리다이렉트를 따르지 않는다(`chat_engine._http`). 한 호출의 상한은 5초, 스레드 만들기 20초, 기다리기 25초다.
- **기록이 정본이다.** 보내기 **전에** `inbox/engine-threads/<sha256(스레드 id) 앞 32자>.json` 에 (스레드, 메시지, 호출자)를 원자적으로 적는다(`atomic_io`,
  파일 잠금 하나). 비용 문은 엔진이 실어 보내는 출처 낱말이 아니라 이 기록으로 "이 차례를 누가 시작했나" 를 정한다 - 스레드 · 메시지 id 는 Nabla 가 지은 무작위
  UUID 라 남이 미리 차지하거나 흉내 낼 수 없다. 보낸 뒤 엔진이 준 run id 를 채우고, 그 사이 Nabla 가 죽었으면 감시자가 `messageId` 로 run 을 찾아 채운다(`reconcile`).
- **멱등.** 쓰는 호출은 모두 `commandId` = `"nabla:" + sha256("<호출자 종류>:<호출자 열쇠>:<스레드 id>:<걸음 번호>")` 의 앞 40자다(`command_id` - 설계 §4.10
  의 식에 스레드 id 를 더했다). 걸음을 기록에 먼저 적고, 답을 잃으면 같은
  걸음(같은 id)을 다시 보낸다 - 엔진의 영수증이 같은 답을 돌려준다(`replayed`). 다시 보내기는 부르는 쪽이 정한다: Task 의 만들기는 그 Task 의 열린 기록이, 그 밖의
  걸음은 부르는 쪽이 준 `request_key` 가 같은 걸음을 가리킨다.
- **기록에 싣지 않는 것.** 비밀 · 홈 폴더 경로(대상의 `homePath` - D649 5) · 메시지 글 · 요청 글 · 대화 이름(첫 말에서 지은 것 - 기록은 중립 이름 `RECORD_NAMES`). 호출자 · 대상 · 작업 폴더 · 모드 · 걸음(id 와 시각)만이다.
  걸음은 마지막 500줄만 둔다.
- **호출자 허락(`grant`).** Task 의 스레드는 차례마다 그 Task 가 아직 승인된 채 돌고 · 연결이 살아 있고 · 담당이 연결의 허락 안이고 · 권한이 상한 안이고 · 폴더가
  같은 뿌리로 풀리는지 다시 잰다(`tasks.recheck_connection` 과 같은 함수들). TUI 의 스레드는 토큰을 쥔 이 PC 주인의 대화라 늘 선다(설계 §8 결정 4).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Optional
from urllib.parse import quote

from backend import agent_faces, atomic_io, chat_engine, chat_harness_agents, filelock, roster, safepath, storage, text_clean
from backend.chat_engine import EngineError

# ── 이름과 상한 ────────────────────────────────────────────────────────────────
SCHEMA = 1
RECORDS = "engine-threads"                        # `inbox/` 아래 - 뿌리 `.gitignore` 의 `/inbox/` 안이다
DISPATCH_KEEP = 500                               # 기록의 걸음은 마지막 500줄만
CALLERS = ("task", "tui", "routine")
SENDERS = ("person", "nabla")                     # 엔진 도장 - person 은 (user, server), nabla 는 (system, server)(설계 §4.3)
STRATEGIES = ("root", "worktree")
INTERACTIONS = ("default", "plan")
#: 보내기의 자리(계약 6a - `t3_thread_send` 와 같다): auto 는 도는 차례에 끼우고 아니면 시작 · 대기, queue 는 대기열, steer 는 도는 차례에 끼우기, restart 는 다시 시작
SEND_MODES = ("auto", "queue", "steer", "restart")
#: 사람 쪽 답(`runtime-request.respond`, 계약 6a 의 낱말) - 넓히는 답(accept · 글 답)과 일을 줄이는 답(decline · cancel)
WIDENING_DECISIONS = ("accept",)
NARROWING_DECISIONS = ("decline", "cancel")
FEEDBACK_MAX = 2_000                              # 거절에 붙이는 한마디(엔진의 상한) - 엔진은 decline 에만 받는다
CALL_TIMEOUT = 5.0
CREATE_TIMEOUT = 20.0                             # 프로젝트 · worktree 준비가 든다
WAIT_TIMEOUT = 25.0
WAIT_MAX_MS = 20_000
READ_LIMIT_MAX = 100                              # 한 번 읽기의 항목 수 상한(계약 6a - 엔진은 그 밖을 400 으로 거절한다)
ITEM_CHARS_MAX = 20_000                           # 항목 하나의 글 자르기 상한(계약 6a)
BATCH = 50                                        # 묶음 상태 · 대상 해석의 한 번 상한
REPLAY_WINDOW = 7 * 24 * 3600.0                   # 시작을 다시 보낼 때 같은 호출자의 열린 기록을 찾는 동안(파일 시각) - 그보다 늦은 다시 하기는 새 스레드다
TEXT_MAX = 120_000                                # 엔진이 에이전트의 프롬프트에 두는 상한과 같다(계약 6a) - 엔진처럼 UTF-16 단위로 잰다(`text_units`)
TITLE_MAX = 200
#: Workspace 프로젝트의 표시 이름 상한(계약 6a `NABLA_THREAD_PROJECT_TITLE_MAX`, 코드 포인트)
PROJECT_TITLE_MAX = 80
DEFAULT_TITLE = "New conversation"                # 엔진은 빈 제목을 받지 않는다
#: Nabla 의 기록이 싣는 이름(호출자 칸의 `label` · `title`) - 호출자 종류의 중립 이름뿐이다. 첫 말에서 지은 대화 이름은 엔진만 쥔다(`start`)
RECORD_NAMES = {"tui": "Terminal chat", "task": "Nabla task", "routine": "Routine"}
REQUEST_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
#: Nabla 가 짓는 스레드 · 메시지 id(UUID v4) - 주인 라우트의 경로는 이 꼴만 받는다(Nabla 의 스레드만)
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
_MESSAGE_RE = chat_engine._RUN_RE                 # 엔진 메시지 id - run id 와 같은 규칙(512자, `:` `%` 를 품을 수 있다)
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
#: 계약 6a `projectTitle`(포크의 `NABLA_UNSHOWN_CHARACTERS` 와 같은 집합) - C0 · C1 제어 문자와 양방향 표시/격리 문자
_UNSHOWN = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")

THREADS_PATH = "/api/nabla/threads"
TARGETS_PATH = "/api/nabla/targets"
STATUS_PATH = "/api/nabla/threads/status"
ACTIVE_PATH = "/api/nabla/threads/active"
REST_PATH = "/api/nabla/restart-pause"
OPEN_CARDS_PATH = "/api/nabla/open-cards"
OPEN_CARDS_DISMISS_PATH = "/api/nabla/open-cards/dismiss"
ATTACHMENTS_PATH = "/api/nabla/attachments"

#: Inbox 에 서는 계획 · 질문 카드의 상한(D912, 계약 6a 와 같은 수). 어느 도구의 카드가 답을 기다리는지는 엔진이 고르고 여기서는 이름의 꼴만 본다
_OPEN_CARD_TOOL_RE = re.compile(r"nabla_[a-z_]{1,48}")
OPEN_CARD_NAMES_MAX = 8
OPEN_CARD_NAME_CHARS = 80
OPEN_CARD_QUESTION_CHARS = 200
#: 부른 에이전트가 이름 대신 id 만 적을 수 있는 카드
_OPEN_CARDS_BY_ID = frozenset({"nabla_change_agents", "nabla_build_test"})

#: 엔진 run 의 낱말(설계 §4.7) - 도는 것 · 답은 끝났고 남긴 일(체크포인트 · 뒤에서 도는 명령)을 기다리는 것 · 끝난 것. 사람의 답을 기다리는지는 낱말이 아니라
#: 기다리는 요청의 수(`pendingRequestCount`)가 말한다
RUNNING = frozenset({"preparing", "queued", "starting", "running"})
WAITING = frozenset({"waiting"})
DONE = frozenset({"completed", "failed", "rolled_back", "interrupted", "cancelled"})

#: Task 의 상태(`tasks.STATUSES`) 가운데 그 스레드의 차례를 허락하는 것 - 승인돼 도는 Task 다
_LIVE_TASK = ("running", "waiting")
#: 엔진 run 의 끝 낱말 → Task 의 끝 상태(설계 §4.7). 이 어휘는 Nabla 안의 Task 상태에만 쓰인다 - 불변식 6 의 CLI 낱말 · 엔진 팀 요청(D655)의 낱말과 다르다
_TASK_ENDS = {"completed": "completed", "failed": "failed", "rolled_back": "failed", "interrupted": "stopped", "cancelled": "stopped"}


def task_word(status: Any, pending_requests: Any = 0) -> Optional[dict[str, Any]]:
    """엔진 run(또는 스레드)의 낱말 → `{status, needsYou}`(설계 §4.7). 도는 낱말은 running, 사람의 답을 기다리는 요청이 있으면 running 에 Needs you, 끝 낱말은
    Task 의 끝 상태(completed - 결과는 그 run 의 `finalText` · failed · stopped)다. 모르는 낱말(아직 run 이 없는 `idle` 포함)은 None - 부르는 쪽이 지금 상태를
    그대로 둔다."""
    asked = isinstance(pending_requests, int) and not isinstance(pending_requests, bool) and pending_requests > 0
    if status in _TASK_ENDS and not asked:
        return {"status": _TASK_ENDS[status], "needsYou": False}
    if status in RUNNING | WAITING or asked:
        return {"status": "running", "needsYou": asked}
    return None

ENGINE_DOWN = "The chat engine isn't running, so Nabla could not reach it."
ENGINE_DOWN_HINT = "Start the chat engine, then try again."
#: 데스크톱 앱(관리 모드, D659)에서는 사람이 엔진을 띄우지 않는다 - 감독이 띄우고, 까닭과 Retry · 다시 열기는 Chat 탭이 보인다
MANAGED_DOWN_HINT = "Open Chat to see why, then try again."
#: 대상 해석이 거절 없이 instance 를 말하지 않았다 - 그 대상은 돌릴 수 없는 것으로 읽는다(`resolve_targets`)
NO_INSTANCE = "The chat engine did not say which account would run this agent."
CALLER_CLOSED = "nabla_caller_closed"
#: 사람의 답 · 멈춤 · 대화 시작을 남기는 감사 종류 - 기본 Activity 에 보인다(사람의 동작이다). 요청 글 · 답 글은 싣지 않는다(설계 §4.8 의 5)
ENGINE_REQUEST = "engine.request"
ENGINE_THREAD = "engine.thread"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _invalid(message: str) -> EngineError:
    return EngineError(400, "invalid_request", message)


def _closed(message: str) -> dict[str, str]:
    return {"code": CALLER_CLOSED, "message": message}


def new_id() -> str:
    """스레드 · 메시지 id - 무작위 UUID v4(설계 §4.3: 남이 미리 차지하거나 흉내 낼 수 없다)."""
    return str(uuid.uuid4())


def is_nabla_thread_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_UUID_RE.fullmatch(value))


def command_id(caller_kind: str, caller_key: str, step: int, thread_id: str) -> str:
    """걸음 하나의 `commandId`(설계 §4.10) - 같은 호출자 · 같은 스레드의 같은 걸음은 늘 같은 값이다(엔진의 영수증이 다시 보내기를 알아본다).
    설계의 식(`<호출자 종류>:<호출자 열쇠>:<걸음 번호>`)에 스레드 id 를 더했다 - 같은 Task 가 새 스레드로 다시 시작할 때(앞 스레드의 기록이 닫혔거나 오래됐다)
    엔진이 앞 스레드의 영수증을 보고 `command_reused` 로 막지 않게. 값은 기록에 먼저 적고 다시 보내기는 기록의 값을 쓴다."""
    digest = hashlib.sha256(f"{caller_kind}:{caller_key}:{thread_id}:{step}".encode("utf-8")).hexdigest()
    return "nabla:" + digest[:40]


def modes_for(permission: Any) -> tuple[str, str]:
    """Nabla 권한 → (엔진 런타임 모드, 대화 모드)(계약 4.1 의 표 · 설계 §4.6). plan 은 Claude 의 plan 대화 모드를 같이 건다. 모르는 값은 400 이다."""
    if permission not in chat_engine.CEILING_MODES:
        raise _invalid("permission must be plan, research, edits or full")
    return chat_engine.CEILING_MODES[permission], ("plan" if permission == "plan" else "default")


def above(modes: tuple[str, str], limit: tuple[str, str]) -> bool:
    """엔진의 규칙과 같다 - 런타임 모드의 순위나 대화 모드가 상한보다 넓은가."""
    rank = chat_engine._MODE_RANK
    return rank.get(modes[0], len(rank)) > rank.get(limit[0], -1) or (modes[1] != "plan" and limit[1] == "plan")


# ── 기록(`inbox/engine-threads/`) ──────────────────────────────────────────────
def records_dir() -> Path:
    return storage.root() / "inbox" / RECORDS


def record_path(thread_id: str) -> Path:
    """기록 파일 - 이름은 스레드 id 의 sha256 앞 32자다(엔진 id 의 `:` `%` 가 파일 이름에 오지 않고, 이름만으로 스레드를 읽을 수 없다)."""
    return records_dir() / (hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:32] + ".json")


def _lock():
    return filelock.exclusive(records_dir() / ".lock")


def _valid_record(doc: Any, thread_id: Optional[str] = None) -> bool:
    """읽은 기록이 이 모듈이 쓰는 꼴인가 - 손으로 고쳤거나 깨진 기록은 아니다(비용 문은 그 스레드를 닫힌 쪽으로 읽는다)."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not is_nabla_thread_id(doc.get("thread_id")):
        return False
    if thread_id is not None and doc["thread_id"] != thread_id:
        return False
    caller = doc.get("caller")
    if not isinstance(caller, dict) or caller.get("kind") not in CALLERS or not isinstance(caller.get("key"), str) or not caller["key"]:
        return False
    dispatches = doc.get("dispatches")
    return isinstance(dispatches, list) and all(isinstance(row, dict) and isinstance(row.get("step"), int) for row in dispatches)


def _read(path: Path) -> tuple[str, Optional[dict[str, Any]]]:
    """("absent" | "ok" | "broken", 기록). Windows 에서는 다른 쓰기가 그 파일을 바꾸는 순간 열기가 잠깐 공유 위반으로 실패한다 - 짧게 다시 읽는다
    (`atomic_io` 의 쓰기와 같은 재시도). 엔진의 첫 차례의 문은 흔히 Nabla 가 그 기록에 run id 를 채우는 순간에 온다."""
    try:
        raw = atomic_io._retrying(path.read_bytes)
    except FileNotFoundError:
        return "absent", None
    except OSError:
        return "broken", None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        return "broken", None
    return ("ok", doc) if _valid_record(doc) else ("broken", None)


def admission_record(thread_id: Any) -> tuple[str, Optional[dict[str, Any]]]:
    """비용 문이 읽는 기록 - ("absent" | "ok" | "broken", 기록). 파일 이름이 맞는데 안의 스레드가 다르거나 읽을 수 없으면 "broken" 이다 - 부르는 쪽이 닫는다
    (기록이 깨졌다고 판정표의 넓은 쪽으로 떨어지지 않는다)."""
    if not isinstance(thread_id, str) or not thread_id:
        return "absent", None
    found, doc = _read(record_path(thread_id))
    if found == "ok" and doc["thread_id"] != thread_id:
        return "broken", None
    return found, doc


# ── 위임한 일의 혈통(`inbox/engine-threads/lineage/`) ───────────────────────────
# Task 스레드의 에이전트가 낸 하위 에이전트 스레드(엔진이 짓는다 - Nabla 의 기록이 없다)를 비용 문이 처음 볼 때 그 스레드 → (뿌리 Task 스레드, 그 일을 낸 Task)를 적는다.
# 손주 스레드의 부모는 그 자식이라 기록이 없지만 혈통이 있다 - 몇 대를 내려가도 같은 뿌리 Task 의 허락으로 잰다(R2, 2026-11-20). 비용 문만 쓴다.
LINEAGE = "lineage"


def lineage_path(thread_id: str) -> Path:
    return records_dir() / LINEAGE / (hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:32] + ".json")


def _valid_lineage(doc: Any, thread_id: str) -> bool:
    return (isinstance(doc, dict) and doc.get("schema") == SCHEMA and doc.get("thread_id") == thread_id
            and is_nabla_thread_id(doc.get("root_thread_id")) and isinstance(doc.get("task_id"), str) and bool(doc["task_id"]))


def read_lineage(thread_id: Any) -> tuple[str, Optional[dict[str, Any]]]:
    """("absent" | "ok" | "broken", 혈통) - 꼴이 맞지 않거나 다른 스레드의 것이면 "broken"(부르는 쪽이 닫는다)."""
    if not isinstance(thread_id, str) or not thread_id:
        return "absent", None
    path = lineage_path(thread_id)
    try:
        raw = atomic_io._retrying(path.read_bytes)
    except FileNotFoundError:
        return "absent", None
    except OSError:
        return "broken", None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        return "broken", None
    return ("ok", doc) if _valid_lineage(doc, thread_id) else ("broken", None)


def write_lineage(thread_id: str, *, root_thread_id: str, task_id: str, parent_thread_id: Optional[str]) -> Optional[dict[str, Any]]:
    """혈통 한 줄을 적는다 - 먼저 적힌 것이 이긴다(이미 있으면 그것을 돌려준다). 깨진 혈통은 덮지 않는다(None - 부르는 쪽이 닫는다). 쓰지 못해도 None 이다."""
    doc = {"schema": SCHEMA, "thread_id": thread_id, "root_thread_id": root_thread_id, "task_id": task_id,
           "parent_thread_id": parent_thread_id, "at": _now()}
    try:
        with _lock():
            found, existing = read_lineage(thread_id)
            if found == "ok":
                return existing
            if found == "broken":
                return None
            lineage_path(thread_id).parent.mkdir(parents=True, exist_ok=True)
            atomic_io.write_json(lineage_path(thread_id), doc)
    except OSError:
        return None
    return doc


def read_record(thread_id: Any) -> Optional[dict[str, Any]]:
    """Nabla 의 스레드 기록(꼴이 맞는 것만) - 없거나 깨졌으면 None."""
    if not is_nabla_thread_id(thread_id):
        return None
    found, doc = admission_record(thread_id)
    return doc if found == "ok" else None


def list_records(caller_kind: Optional[str] = None, *, limit: Optional[int] = None, within: Optional[float] = None,
                 include: Any = ()) -> list[dict[str, Any]]:
    """기록(꼴이 맞는 것만) - 마지막 걸음이 새로운 것부터. 기록은 쌓이기만 하므로(끝난 Task 의 스레드도 남는다 - 설계 §8 결정 14) 읽기 전에 파일 시각으로 거른다:
    `within` 초보다 오래 쓰이지 않은 파일은 열지 않는다(`include` 의 스레드는 예외), `limit` 은 새로운 파일부터 그만큼만 연다."""
    folder = records_dir()
    if not folder.is_dir():
        return []
    keep = {record_path(thread_id).name for thread_id in include if isinstance(thread_id, str)}
    now = time.time()
    stamped = []
    for path in folder.glob("*.json"):
        try:
            stamped.append((path.stat().st_mtime, path))
        except OSError:
            continue
    stamped.sort(key=lambda pair: pair[0], reverse=True)
    out = []
    for mtime, path in stamped:
        if within is not None and now - mtime > within and path.name not in keep:
            continue
        found, doc = _read(path)
        if found != "ok" or path.name != record_path(doc["thread_id"]).name:
            continue
        if caller_kind is None or doc["caller"]["kind"] == caller_kind:
            out.append(doc)
            if limit is not None and len(out) >= limit:
                break
    out.sort(key=last_activity, reverse=True)
    return out


def last_activity(record: dict[str, Any]) -> str:
    rows = record.get("dispatches") or []
    return str((rows[-1].get("at") if rows else None) or record.get("created_at") or "")


def _write(record: dict[str, Any]) -> None:
    """잠금 안에서 부른다 - 걸음은 마지막 `DISPATCH_KEEP` 줄만 남긴다. 만들기 걸음(첫 줄)은 늘 남긴다 - Task 의 시작을 다시 보낼 때 그 걸음을 찾는다."""
    rows = list(record.get("dispatches") or [])
    if len(rows) > DISPATCH_KEEP:
        rows = (rows[:1] + rows[-(DISPATCH_KEEP - 1):]) if rows[0].get("kind") == "create" else rows[-DISPATCH_KEEP:]
    record["dispatches"] = rows
    folder = records_dir()
    folder.mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(record_path(record["thread_id"]), record)


def _update(thread_id: str, apply: Callable[[dict[str, Any]], Any]) -> Optional[dict[str, Any]]:
    """잠금 아래 읽고-고치고-쓴다. 기록이 없거나 깨졌으면 None(아무것도 쓰지 않는다). `apply` 가 False 를 돌려주면 쓰지 않는다."""
    with _lock():
        found, doc = admission_record(thread_id)
        if found != "ok":
            return None
        if apply(doc) is not False:
            _write(doc)
        return doc


def _next_step(record: dict[str, Any]) -> int:
    rows = record.get("dispatches") or []
    return (max(int(row["step"]) for row in rows) + 1) if rows else 1


#: 메시지를 싣는 걸음의 낱말 - 만들기와 `send` 의 셋(메시지 · Task 의 후속 · 재시도). 멈춤 · 답은 메시지가 없다
MESSAGE_STEPS = ("create", "message", "follow_up", "retry")


def step_of(record: dict[str, Any], message_id: Any) -> Optional[dict[str, Any]]:
    """이 메시지가 Nabla 가 보낸 걸음인가 - 그 걸음(만들기 · 메시지 · 후속 · 재시도)의 줄, 아니면 None. 메시지 id 만 본다(엔진의 출처 낱말은 보지 않는다).
    후속 Task 의 첫 메시지는 그 Task 가 아직 시작 중(`requested`)일 때 문에 오므로, 이 줄이 그 걸음을 알아봐야 그 Task 자신의 걸음으로 지난다(`grant`)."""
    if not isinstance(message_id, str) or not message_id:
        return None
    return next((row for row in reversed(record.get("dispatches") or [])
                 if row.get("message_id") == message_id and row.get("kind") in MESSAGE_STEPS), None)


def close(thread_id: str, reason: str = "closed") -> Optional[dict[str, Any]]:
    """기록을 닫는다(감시자가 더 읽지 않는다) - Task 가 끝났을 때(B1) · 시작하지 않은 채 닫혔을 때 · 엔진이 그 스레드를 모를 때 · 만들기가 거절됐을 때. 새 걸음이 다시
    연다. 닫았으면 감시자에게 알린다(`nudge` - 다음 박자에 기록을 다시 읽어 그 스레드와 Inbox 의 줄을 걷는다)."""
    closed: list[bool] = []

    def apply(doc: dict[str, Any]) -> Any:
        if doc.get("closed_at"):
            return False
        doc["closed_at"], doc["closed_reason"] = _now(), str(reason)[:64]
        closed.append(True)
        return None

    doc = _update(thread_id, apply)
    if closed:
        _notify(thread_id)
    return doc


def forget(thread_id: str) -> None:
    """기록을 지운다 - 회차마다 새 대화를 여는 Routine 의 끝난 스레드(D823)다. 대화는 Chat 에 남고, 그 뒤의 차례는 비용 문이 사람이 연 대화로 판다."""
    with _lock():
        path = record_path(thread_id)
        if not path.exists():
            return
        atomic_io._retrying(path.unlink)
    _notify(thread_id)


def reconcile(thread_id: str, view: Any) -> int:
    """run id 가 비어 있는 걸음을 엔진의 읽기(`ThreadView.runs[].userMessageId`)로 채운다(설계 §8.2 의 끝 줄) - 채운 걸음의 수."""
    runs = view.get("runs") if isinstance(view, dict) and isinstance(view.get("runs"), list) else []
    by_message = {run.get("userMessageId"): run.get("runId") for run in runs
                  if isinstance(run, dict) and isinstance(run.get("userMessageId"), str) and isinstance(run.get("runId"), str)}
    filled = 0

    def apply(doc: dict[str, Any]) -> Any:
        nonlocal filled
        for row in doc.get("dispatches") or []:
            run_id = by_message.get(row.get("message_id"))
            if row.get("run_id") is None and run_id and chat_engine._RUN_RE.fullmatch(run_id):
                row["run_id"] = run_id
                filled += 1
        return None if filled else False

    if by_message:
        _update(thread_id, apply)
    return filled


def summary(record: dict[str, Any]) -> dict[str, Any]:
    """주인 라우트 · CLI 가 보이는 기록 한 줄(camelCase). 홈 폴더 · 메시지 글은 기록에 없다."""
    target = record.get("target") if isinstance(record.get("target"), dict) else {}
    workspace = record.get("workspace") if isinstance(record.get("workspace"), dict) else {}
    rows = record.get("dispatches") or []
    latest = next((row.get("run_id") for row in reversed(rows) if row.get("run_id")), None)
    caller = record["caller"]
    from backend import agent_pictures
    return {**agent_pictures.profile(roster.get_agent(target.get("agent_id") or "")), "threadId": record["thread_id"], "caller": {"kind": caller["kind"], "key": caller["key"], "label": caller.get("label") or ""},
            "sender": record.get("sender"),
            "target": {"instanceId": target.get("instance_id"), "agentId": target.get("agent_id"), "rosterAgent": target.get("roster_agent"),
                       "driver": target.get("driver"), "name": target.get("name")},
            "workspace": {"path": workspace.get("path"), "alias": workspace.get("alias"), "strategy": workspace.get("strategy"),
                          "scratch": workspace.get("scratch") is True},
            "title": record.get("title") or "", "runtimeMode": record.get("runtime_mode"), "interactionMode": record.get("interaction_mode"),
            "createdAt": record.get("created_at"), "lastActivityAt": last_activity(record), "closedAt": record.get("closed_at"),
            "closedReason": record.get("closed_reason"), "steps": len(rows), "latestRunId": latest}


# ── 감시자에게 알리기 ──────────────────────────────────────────────────────────
_LISTENERS: list[Callable[[str], None]] = []


def subscribe(listener: Callable[[str], None]) -> None:
    """새 걸음이 나간 스레드를 듣는다(감시자의 `nudge`) - 같은 프로세스 안의 알림이다."""
    if listener not in _LISTENERS:
        _LISTENERS.append(listener)


def unsubscribe(listener: Callable[[str], None]) -> None:
    if listener in _LISTENERS:
        _LISTENERS.remove(listener)


def _notify(thread_id: str) -> None:
    for listener in list(_LISTENERS):
        try:
            listener(thread_id)
        except Exception:  # noqa: BLE001 - 듣는 쪽의 실패가 보내기를 깨지 않는다
            pass


# ── 대상 해석(설계 §4.4) ───────────────────────────────────────────────────────
@dataclass(frozen=True)
class Target:
    """엔진이 돌릴 상대 하나. `body` 가 엔진에 보내는 대상(`{agentId}` 또는 `{driver, homePath}`)이고 나머지는 Nabla 의 기록 · 화면 몫이다(홈 폴더는 `body` 에만)."""
    body: dict[str, Any]
    kind: str                                     # specialized | assistant | team | basic
    name: str
    driver: Optional[str]
    agent_id: Optional[str] = None                # 특화 에이전트 · Del 의 id
    roster_agent: Optional[str] = None            # 로스터의 에이전트 id(Del 은 없다)
    model: Optional[str] = None
    effort: Optional[str] = None
    ceiling: Optional[str] = None                 # 엔진 런타임 모드의 상한(`runtimeModeCeiling`)

    account_version: Optional[str] = None

    def pick(self, model: Optional[str], effort: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        """고른 것이 없으면 에이전트의 모델과 강도다. 다른 모델을 고르면 에이전트의 강도는 그 모델의 것이 아닐 수 있어 그 모델의 기본으로 둔다."""
        model = model or self.model
        return model, effort or (self.effort if model == self.model else None)

    def record(self, instance_id: Optional[str] = None) -> dict[str, Any]:
        return {"instance_id": instance_id, "agent_id": self.agent_id, "roster_agent": self.roster_agent, "driver": self.driver, "name": self.name}


def _listed_kind(item: Any) -> str:
    """목록 줄의 종류 - Del · 팀(리더와 대화한다 - 로스터 에이전트가 아니다) · 특화 에이전트."""
    return "assistant" if item.assistant is not None else "team" if item.team is not None else "specialized"


def target_for(agent_id: Any) -> tuple[Optional[Target], Optional[dict[str, str]]]:
    """로스터 에이전트(또는 Del) → 엔진 대상과 거절(설계 §4.4). 특화 에이전트 · Del 은 엔진의 `nabla-<id>` instance(`{agentId}`), 기본 에이전트는 Claude Code ·
    Codex 의 기본 instance 와 그 계정 폴더(`{driver, homePath}`, `chat_engine.basic_target`)다. 엔진에서 돌 수 없으면 (None, 거절) - 거절 문장은 화면에 그대로 뜬다."""
    if not chat_engine.is_listed_id(agent_id):
        return None, {"code": "unknown_agent", "message": "Nabla has no agent with this id."}
    item = chat_engine.find(agent_id)
    if item is not None:
        if (refused := item.refusal or chat_harness_agents.only_person(item.summary)) is not None:
            return None, dict(refused)
        summary_row = item.summary
        kind = _listed_kind(item)
        return Target(body={"agentId": item.agent_id}, kind=kind, name=summary_row["name"],
                      driver=summary_row["baseDriver"], agent_id=item.agent_id, roster_agent=item.agent_id if kind == "specialized" else None,
                      model=summary_row["model"], effort=summary_row["effort"], ceiling=summary_row["runtimeModeCeiling"],
                      account_version=summary_row["accountVersion"]), None
    doc = roster.get_agent(agent_id)
    if doc is None:
        return None, {"code": "unknown_agent", "message": "Nabla has no agent with this id."}
    info = chat_engine.basic_target(doc)
    if info["refusal"] is not None:
        return None, dict(info["refusal"])
    return Target(body=dict(info["target"]), kind="basic", name=info["name"], driver=info["driver"], roster_agent=agent_id,
                  model=info["model"], effort=info["effort"],
                  account_version=chat_engine.account_version(agent_id, info["driver"], agent_id, info["target"]["homePath"])), None


def candidates() -> list[dict[str, Any]]:
    """TUI 의 상대 후보(`GET /api/engine/targets` 의 Nabla 쪽) - Del · 특화 에이전트 · 기본 에이전트마다 한 줄, 엔진에서 돌 수 없는 줄은 까닭과 함께.
    줄의 `_target` 은 엔진에 물을 대상이다(라우트가 걷어 낸다 - 홈 폴더가 든다)."""
    rows: list[dict[str, Any]] = []
    for item in chat_engine.engine_agents():
        kind = _listed_kind(item)
        refused = item.refusal or chat_harness_agents.only_person(item.summary)
        rows.append({**{k: item.summary[k] for k in agent_faces.PROFILE if k in item.summary},
                     "id": item.agent_id, "kind": kind, "name": item.summary["name"],
                     **({"teamId": item.team["teamId"], "leadName": item.summary.get("leadName")} if item.team else {}),
                     "providerName": chat_harness_agents.provider_name(item.summary) or None,
                     "accountName": item.account_name or item.summary["name"], "accountVersion": item.summary["accountVersion"],
                     "agentId": item.agent_id, "rosterAgent": item.agent_id if kind == "specialized" else None, "driver": item.summary["baseDriver"],
                     "model": item.summary["model"], "modelLabel": item.summary["modelLabel"], "effort": item.summary["effort"],
                     "runtimeModeCeiling": item.summary["runtimeModeCeiling"],
                     "refusal": dict(refused) if refused else None, "_target": None if refused else {"agentId": item.agent_id}})
    for doc in roster.list_agents():
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or roster.agent_class(doc) != roster.BASE:
            continue
        info = chat_engine.basic_target(doc)
        rows.append({"id": doc["id"], "kind": "basic", "name": info["name"] or doc["id"], "agentId": None, "rosterAgent": doc["id"],
                     "providerName": chat_engine.BASIC_NAMES.get(info["driver"], info["driver"]), "accountName": chat_engine.account_label(doc),
                     "accountVersion": chat_engine.account_version(doc["id"], info["driver"], doc["id"], info["target"]["homePath"]) if info["target"] else None,
                     "driver": info["driver"], "model": info["model"], "modelLabel": None, "effort": info["effort"], "runtimeModeCeiling": None,
                     "refusal": dict(info["refusal"]) if info["refusal"] else None, "_target": info["target"]})
    return rows


# ── 엔진 서버 호출(계약 6a) ────────────────────────────────────────────────────
def configured() -> bool:
    """엔진에 보낼 자리와 `nabla engine setup` 이 만든 것이 있는가 - 엔진을 부르지 않는다. 데스크톱 앱(관리 모드, D659)의 자리는 감독의 엔진이라 설정의
    출처(`NABLA_ENGINE_*_ORIGIN`)를 세지 않는다(계약 6a) - 그 엔진이 지금 도는지는 부를 때 잰다(`_origin_and_secret`)."""
    if chat_engine._managed() is None:
        _, server, problems = chat_engine.origins()
        if problems or not server:
            return False
    return not chat_engine.setup_problems()


def _origin_and_secret() -> tuple[str, str, Optional[str]]:
    """(엔진의 서버 출처, embed 비밀, 관리 모드면 감독이 그 엔진에 준 instance - 아니면 None). 구성되지 않았으면 409 `engine_not_configured` 이고 아무것도
    보내지 않고 아무것도 적지 않는다.

    데스크톱 앱(관리 모드, D659)은 embed 와 같은 규칙이다(계약 6a, `chat_engine._embed_origins`): 자리는 감독의 엔진 하나이고 `NABLA_ENGINE_*_ORIGIN` 은 세지
    않으며, 그 엔진이 준비돼 지금 살아 있지 않으면 503 `engine_unreachable` 이다 - 엔진이 죽은 사이 그 포트를 잡은 남에게도, 상주 · 개발 엔진의 포트에도 데스크톱의
    embed 비밀이 가지 않는다. 비밀을 싣기 전의 instance 확인은 `_call` 이 한다."""
    try:
        _, server, instance = chat_engine._embed_origins()
    except EngineError as exc:
        if exc.code != "engine_unreachable":
            raise
        raise EngineError(503, "engine_unreachable", ENGINE_DOWN, MANAGED_DOWN_HINT) from None
    secret = chat_engine.read_embed_secret()
    if secret is None:
        raise EngineError(409, "engine_not_configured", "The chat engine is not set up on this computer", "Run nabla engine setup")
    return server, secret, instance


def _clean(text: Any, limit: int) -> Optional[str]:
    return _CONTROL.sub(" ", text.strip())[:limit] if isinstance(text, str) and text.strip() else None


#: 엔진의 `no_matching_instance` 문장은 Nabla 가 보낸 계정 폴더 경로를 그대로 되비춘다(계약 6a) - Nabla 는 제 문장으로 바꾼다
NO_MATCHING_INSTANCE = "No chat instance runs this driver with this account folder."
#: 계정 폴더 없이(드라이버의 기본 instance) 맞는 instance 가 없다 - Agent Hub 가 그 엔진을 Chat 에 켜지 않았다(D672, 계약 8a)
NO_INSTANCE_ON = "Chat has this agent turned off. Turn on Use in Chat for it in Agent Hub."
_ACCOUNT_FOLDER = "the agent's account folder"
_WORKSPACE_FOLDER = "the workspace folder"


def _scrubbed(text: Optional[str], paths: dict[str, str]) -> Optional[str]:
    """엔진의 문장에서 Nabla 가 보낸 폴더 경로(계정 폴더 · 작업 폴더)를 걷는다. 엔진은 거절 문장에 받은 경로를 되비추는데(`no_matching_instance` ·
    `workspace_unusable`), 그 문장은 TUI · Task 의 시작 거절(연결이 읽는다) · 실행 자리의 까닭으로 간다 - 홈 폴더는 대상 몸 밖에 싣지 않는다(D649 5)."""
    if not isinstance(text, str):
        return text
    for raw in sorted(paths, key=len, reverse=True):
        for variant in dict.fromkeys((raw, raw.strip(), raw.replace("/", "\\"), raw.replace("\\", "/"))):
            if variant:
                text = text.replace(variant, paths[raw])
    return text


def _private(exc: EngineError, *, home: Any = None, workspace: Any = None) -> EngineError:
    """엔진의 거절을 경로 없이 - 계정 폴더가 맞지 않음은 Nabla 의 문장, 그 밖은 보낸 경로를 걷은 같은 낱말이다."""
    if exc.code == "no_matching_instance":
        return EngineError(exc.status, exc.code, NO_MATCHING_INSTANCE if isinstance(home, str) and home.strip() else NO_INSTANCE_ON)
    paths = {path: word for path, word in ((home, _ACCOUNT_FOLDER), (workspace, _WORKSPACE_FOLDER)) if isinstance(path, str) and path.strip()}
    message, hint = _scrubbed(exc.message, paths), _scrubbed(exc.hint, paths)
    return exc if (message, hint) == (exc.message, exc.hint) else EngineError(exc.status, exc.code, message, hint)


def _refusal(status: int, doc: Any) -> EngineError:
    """엔진의 거절(계약 4절의 오류 꼴) → 같은 낱말 · 문장의 `EngineError`. 4xx 는 그 상태 그대로, 그 밖은 502 다."""
    error = doc.get("error") if isinstance(doc, dict) and isinstance(doc.get("error"), dict) else {}
    code = error.get("code") if isinstance(error.get("code"), str) and _CODE_RE.fullmatch(error.get("code")) else None
    message = _clean(error.get("message"), 500) or f"The chat engine refused the request ({status})"
    hint = _clean(error.get("hint"), 300)
    if 400 <= status < 500:
        return EngineError(status, code or "engine_refused", message, hint)
    return EngineError(502, code or "engine_failed", message, hint)


def _call(method: str, path: str, *, body: Any = None, params: Optional[dict[str, Any]] = None, timeout: float = CALL_TIMEOUT,
          files: Any = None) -> dict[str, Any]:
    """엔진 스레드 API 한 번 - 비밀 머리를 싣고 서버 출처를 직접 부른다. 닿지 않으면 503 `engine_unreachable`, 시간이 넘으면 504 `engine_timeout`,
    엔진의 거절은 그 낱말 그대로, 답이 JSON 객체가 아니면 502 `engine_bad_answer` 다. 비밀 · 몸은 오류 문장에 싣지 않는다. 관리 모드(D659)는 건강부터 물어
    감독이 그 엔진에 준 instance 가 답할 때만 비밀을 싣는다(계약 6a - embed 와 같은 규칙) - 다른 instance 나 instance 가 없는 답은 그 포트를 잡은 남이라
    아무것도 보내지 않은 닿지 않음이다."""
    import httpx

    server, secret, instance = _origin_and_secret()
    headers = {chat_engine.EMBED_HEADER: secret, "Accept": "application/json"}
    query = {key: value for key, value in (params or {}).items() if value is not None}
    try:
        with chat_engine.secret_client(timeout) as client:
            if instance is not None:
                seen = chat_engine._read_health(client, server)
                if seen is None or seen.instance != instance:
                    raise EngineError(503, "engine_unreachable", ENGINE_DOWN, MANAGED_DOWN_HINT)
            answer = client.request(method, server + path, headers=headers, params=query or None,
                                    **({"files": files} if files is not None else {"json": body} if body is not None else {}))
    except chat_engine.PeerNotVerified:
        raise EngineError(503, "engine_unverified", chat_engine.PEER_UNVERIFIED, chat_engine.PEER_UNVERIFIED_HINT) from None
    except httpx.TimeoutException:
        raise EngineError(504, "engine_timeout", "The chat engine did not answer in time.", "Try again in a moment.") from None
    except (httpx.HTTPError, OSError):
        raise EngineError(503, "engine_unreachable", ENGINE_DOWN, ENGINE_DOWN_HINT) from None
    try:
        doc = answer.json()
    except ValueError:
        doc = None
    if answer.status_code >= 300:
        raise _refusal(answer.status_code, doc)
    if not isinstance(doc, dict):
        raise EngineError(502, "engine_bad_answer", "The chat engine answered in a shape Nabla does not read.")
    return doc


def _post_turn(path: str, body: dict[str, Any], *, timeout: float = CALL_TIMEOUT) -> dict[str, Any]:
    chat_engine.refresh_stand_ins()
    return _call("POST", path, body=body, timeout=timeout)


def _bad(what: str) -> EngineError:
    return EngineError(502, "engine_bad_answer", f"The chat engine answered without {what}.")


def _opt_text(doc: dict[str, Any], key: str, pattern: Optional[re.Pattern] = None) -> Optional[str]:
    value = doc.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or (pattern is not None and not pattern.fullmatch(value)):
        raise _bad(key)
    return value


def resolve_targets(bodies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`POST /api/nabla/targets` - 대상마다 `{target, instanceId, model, runtimeModeCeiling, refusal}`(부작용 없음). 50 개씩 묶어 묻는다."""
    out: list[dict[str, Any]] = []
    for start in range(0, len(bodies), BATCH):
        part = bodies[start:start + BATCH]
        doc = _call("POST", TARGETS_PATH, body={"targets": part})
        rows = doc.get("targets")
        if not isinstance(rows, list) or len(rows) != len(part) or not all(isinstance(row, dict) for row in rows):
            raise _bad("one answer per target")
        for sent, row in zip(part, rows):
            refusal = row.get("refusal")
            if refusal is not None and not (isinstance(refusal, dict) and isinstance(refusal.get("code"), str)):
                raise _bad("a readable refusal")
            if refusal:
                # 엔진의 문장이 그 대상의 계정 폴더를 되비출 수 있다 - 경로 없이 싣는다(`_private`)
                why = _private(EngineError(409, refusal["code"], _clean(refusal.get("message"), 500) or refusal["code"]), home=sent.get("homePath"))
                refusal = {"code": why.code, "message": why.message}
            instance = _opt_text(row, "instanceId", chat_engine._INSTANCE_RE)
            # 거절이 없는 답은 그 대상을 돌릴 instance 를 말해야 한다(계약 6a) - 말하지 않으면 Task 의 실행 자리 · 비용 문이 instance(계정)를 묶지 못하므로 그 대상은
            # 돌릴 수 없는 것으로 읽는다(#663 재검토 R6-B 4)
            if not refusal and instance is None:
                refusal = {"code": "engine_bad_answer", "message": NO_INSTANCE}
            out.append({"instanceId": instance, "model": _opt_text(row, "model"),
                        "runtimeModeCeiling": _opt_text(row, "runtimeModeCeiling"), "refusal": refusal or None})
    return out


def readiness(*, probe: Optional[Callable[[str], tuple[bool, Optional[str]]]] = None) -> dict[str, Any]:
    """엔진에 일을 보낼 수 있는가 - `{ready, problem}`. 구성(`chat_engine.status` 의 `configured`)과 생존 확인(2초)을 같이 본다."""
    state = chat_engine.status(probe=probe)
    if not state["configured"]:
        return {"ready": False, "problem": (state["problems"] or ["The chat engine is not set up."])[0]}
    if not state["reachable"]:
        return {"ready": False, "problem": ENGINE_DOWN}
    return {"ready": True, "problem": None}


def placement(agent_id: Any, *, probe: Optional[Callable[[str], tuple[bool, Optional[str]]]] = None) -> dict[str, Any]:
    """위임 Task 의 실행 자리(설계 §5.3) - `{runner: "engine" | "nabla", reason, target}`. 엔진이 구성되고 닿고 대상이 풀리면 engine, 아니면 nabla 와 그 까닭(사람이
    읽는 영어 한 문장)이다. 자리는 요청 때 정해 시작 조건에 넣는다 - 엔진이 승인과 시작 사이에 꺼지면 조용히 Nabla 로 넘기지 않는다(그 판정은 부르는 쪽의 몫)."""
    target, refusal = target_for(agent_id)
    if target is None:
        return {"runner": "nabla", "reason": (refusal or {}).get("message"), "target": None}
    ready = readiness(probe=probe)
    if not ready["ready"]:
        return {"runner": "nabla", "reason": ready["problem"], "target": None}
    try:
        verdict = resolve_targets([target.body])[0]
    except EngineError as exc:
        return {"runner": "nabla", "reason": exc.message, "target": None}
    if verdict["refusal"] is not None:
        return {"runner": "nabla", "reason": verdict["refusal"]["message"], "target": None}
    return {"runner": "engine", "reason": None, "target": target}


def _workspace_body(workspace: dict[str, Any]) -> dict[str, Any]:
    return {"scratch": True} if workspace.get("scratch") else {"path": workspace["path"]}


def check_workspace(workspace: Any) -> dict[str, Any]:
    """작업 폴더 `{path}` · `{scratch: true}` → 기록의 꼴 `{path, alias, strategy, scratch}`. 경로는 이미 있는 절대 폴더여야 한다(UNC 는 아니다 - 목록만 읽어도 SMB 가
    나간다). 별칭(`alias`)은 Task 가 준 연결 뿌리의 이름이고 TUI 는 없다. 400 은 경로를 되비추지 않는다."""
    if not isinstance(workspace, dict):
        raise _invalid("workspace must be {path} or {scratch: true}")
    strategy = workspace.get("strategy", "root")
    if strategy not in STRATEGIES:
        raise _invalid("workspace strategy must be root or worktree")
    if workspace.get("scratch") is True:
        if workspace.get("path") is not None:
            raise _invalid("workspace is either a path or the scratch folder")
        return {"path": None, "alias": None, "strategy": "root", "scratch": True}
    raw = workspace.get("path")
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 1024 or "\0" in raw:
        raise _invalid("workspace path must be an absolute folder path")
    if safepath.network_path(raw):
        raise _invalid("workspace path must be a folder on this computer")
    path = Path(raw)
    if not path.is_absolute():
        raise _invalid("workspace path must be an absolute folder path")
    if sys.platform == "win32":
        from backend.accounts import store as accounts

        if accounts.leads_to_network(path):
            raise _invalid("workspace path must be a folder on this computer")
    try:
        resolved = path.resolve()
        usable = resolved.is_dir()
    except (OSError, RuntimeError, ValueError):
        usable = False
    if not usable:
        raise EngineError(422, "workspace_unusable", "The workspace folder does not exist on this computer.")
    alias = workspace.get("alias")
    if alias is not None and (not isinstance(alias, str) or len(alias) > 256):
        raise _invalid("workspace alias must be the connection's folder name")
    return {"path": resolved.as_posix(), "alias": alias, "strategy": strategy, "scratch": False}


def _text_digest(text: Optional[str]) -> Optional[str]:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] if isinstance(text, str) else None


def _create_fingerprint(*, target: Target, workspace: dict[str, Any], runtime_mode: str, interaction_mode: str, title: str,
                        model: Optional[str], effort: Optional[str], text: Optional[str], attachments: tuple) -> str:
    """만들기 명령 전체의 지문(R2, 2026-11-20) - 같은 `request_key` 의 다시 하기가 같은 명령인지 잰다. 대상(엔진에 보내는 몸 전체 - 홈 폴더 경로는 해시 안에만 든다) ·
    작업 폴더 · 모드 · 이름 · 모델 · 강도 · 글 · 첨부다. 기록에는 해시만 남는다."""
    doc = {"target": target.body, "kind": target.kind, "workspace": workspace, "runtimeMode": runtime_mode, "interactionMode": interaction_mode,
           "title": title, "model": model, "effort": effort, "text": _text_digest(text), "attachments": list(attachments)}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]


def text_units(text: str) -> int:
    """엔진이 글 길이를 재는 단위(JS 문자열의 `length` - UTF-16 코드 단위). 메시지 글 · 거절 한마디의 상한이 이 단위라 BMP 밖의 글자(이모지 등)는 둘로 센다 -
    파이썬의 `len`(코드 포인트)으로 재면 상한 가까운 글이 Nabla 를 지나 엔진의 400 을 받는다. 제목은 엔진도 코드 포인트로 잰다."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _check_text(text: Any, *, required: bool) -> Optional[str]:
    if text is None and not required:
        return None
    if not isinstance(text, str) or (required and not text.strip()) or text_units(text) > TEXT_MAX:
        raise _invalid(f"text must be the message, at most {TEXT_MAX:,} characters")
    return text


def _check_request_key(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not REQUEST_KEY_RE.fullmatch(value):
        raise _invalid("requestKey must be 1-128 letters, digits, dots, underscores, colons or hyphens")
    return value


def _created(doc: dict[str, Any], thread_id: str) -> dict[str, Any]:
    """`POST /api/nabla/threads` 의 답 - 그 스레드의 것이어야 한다."""
    if doc.get("threadId") != thread_id:
        raise _bad("the thread Nabla asked for")
    return {"threadId": thread_id, "projectId": _opt_text(doc, "projectId"), "instanceId": _opt_text(doc, "instanceId", chat_engine._INSTANCE_RE),
            "model": _opt_text(doc, "model"), "runtimeMode": _opt_text(doc, "runtimeMode"), "interactionMode": _opt_text(doc, "interactionMode"),
            "runId": _opt_text(doc, "runId", chat_engine._RUN_RE), "status": _opt_text(doc, "status"), "replayed": doc.get("replayed") is True}


def _acknowledge(thread_id: str, step: int, run_id: Optional[str], **target: Any) -> None:
    """보낸 걸음의 run id(와 만들기면 엔진이 고른 instance · 프로젝트)를 기록에 채운다."""
    def apply(doc: dict[str, Any]) -> Any:
        for row in doc.get("dispatches") or []:
            if row.get("step") == step and run_id and not row.get("run_id"):
                row["run_id"] = run_id
        if target.get("instance_id") and isinstance(doc.get("target"), dict):
            doc["target"]["instance_id"] = target["instance_id"]
        if target.get("project_id"):
            doc["project_id"] = target["project_id"]
        return None

    _update(thread_id, apply)


def _refused(thread_id: str, step: int, code: str) -> None:
    """엔진이 받지 않은 걸음에 그 거절 낱말을 적는다 - 감시자가 그 걸음의 run id 를 더 찾지 않는다(그 메시지로 서는 run 은 없다)."""
    def apply(doc: dict[str, Any]) -> Any:
        for row in doc.get("dispatches") or []:
            if row.get("step") == step:
                row["refused"] = str(code)[:64]
        return None

    _update(thread_id, apply)


def definitive(exc: EngineError) -> bool:
    """엔진이 그 걸음을 받지 않았다고 말한 거절인가 - 4xx 의 거절(시간 초과 · 닿지 않음 · 엔진 실패는 결과를 모르므로 아니다)."""
    return 400 <= exc.status < 500 and exc.code not in ("engine_not_configured",)


def sanitize_project_title(value: Any) -> Optional[str]:
    """Workspace 프로젝트 표시 이름 → `POST /api/nabla/threads` 의 `projectTitle`(계약 6a).
    줄바꿈 · 탭은 빈칸으로 바꾸고 C0/C1 제어 문자와 양방향 문자를 걷은 뒤 앞뒤 빈칸을 다듬어 80자(코드 포인트)까지 자른다. 비면 None."""
    if not isinstance(value, str):
        return None
    flat = value.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    cleaned = _UNSHOWN.sub("", flat).strip()
    if not cleaned:
        return None
    return cleaned[:PROJECT_TITLE_MAX].rstrip() or None


def _path_key(raw: str) -> str:
    text = raw.replace("\\", "/").rstrip("/")
    return str(PureWindowsPath(text)).lower() if len(text) > 1 and text[1] == ":" else text


def _project_title_for(workspace: dict[str, Any], explicit: Any = None) -> Optional[str]:
    """작업 폴더의 Workspace 프로젝트 표시 이름(계약 6a `projectTitle`) - Scratch 는 보내지 않는다(None). 호출자가 이름을 주면 그대로 다듬고,
    없으면 등록부(`config/projects.json`)에서 그 폴더(또는 linked worktree)가 속한 프로젝트의 이름을 찾는다. 찾기 실패는 스레드 만들기를 막지 않는다."""
    if workspace.get("scratch"):
        return None
    if explicit is not None:
        return sanitize_project_title(explicit)
    folder = workspace.get("path")
    if not isinstance(folder, str) or not folder.strip():
        return None
    try:
        from backend import projects

        listed = projects.list_projects(include_hidden=True)
        if not listed:
            return None
        want = _path_key(folder)
        for proj in listed:
            if any(isinstance(c, dict) and isinstance(c.get("path"), str) and _path_key(c["path"]) == want
                   for c in proj.get("clones") or ()):
                return sanitize_project_title(proj.get("name"))
        key = projects.key_for_path(folder)
        if key is not None:
            for proj in listed:
                if proj.get("project_key") == key:
                    return sanitize_project_title(proj.get("name"))
    except Exception:  # noqa: BLE001 - 프로젝트 이름 찾기의 실패가 스레드 만들기를 막지 않는다
        return None
    return None


def start(*, caller_kind: str, caller_key: Optional[str], sender: str, target: Target, workspace: dict[str, Any],
          runtime_mode: str, interaction_mode: str, title: str, model: Optional[str] = None, effort: Optional[str] = None,
          text: Optional[str] = None, attachments: tuple = (), request_key: Optional[str] = None,
          project_title: Optional[str] = None) -> dict[str, Any]:
    """스레드 하나를 만든다(`POST /api/nabla/threads`) - 기록과 첫 걸음을 **먼저** 적고 보낸다. 답 `{threadId, messageId, runId, status, replayed, …}`.

    - `caller_kind` task 는 `caller_key` 가 Task id 이고, 그 Task 의 열린 기록이 있으면 같은 스레드 · 같은 걸음을 다시 보낸다(시작의 다시 하기).
    - `caller_kind` tui 는 열쇠가 그 스레드 id 다(`caller_key` 는 None). `request_key` 가 같은 TUI 기록이 있으면 그 걸음을 다시 보낸다 - 명령 전체의 지문
      (`_create_fingerprint`)이 같을 때만이고, 다르거나 지문이 없는 옛 기록이면 409 `request_key_reused` 다.
    - `caller_kind` routine 은 `caller_key` 가 Routine id, `request_key` 가 회차다(D823). 다시 보내기는 tui 와 같고, 말에는 그 Routine 이 보냈다는 표지가 붙는다.
    - `workspace` 는 `check_workspace` 의 꼴이다. `text` 가 None 이면 빈 스레드다.
    - `title` 은 엔진에만 간다(엔진의 대화 이름 - 흔히 첫 말에서 지은 것이다). Nabla 의 기록에는 호출자 종류의 중립 이름(`RECORD_NAMES`)만 적는다 - 기록은 메시지 글을
      싣지 않는 메타데이터이고 그 목록이 주인 라우트로 나가므로, 첫 말의 앞머리가 두 번째 저장소에 남지 않게(R2, 2026-11-20).
    - 엔진이 거절(4xx)하면 그 기록을 닫는다 - 다음 시도는 새 스레드다. 닿지 않음 · 시간 초과는 기록을 연 채로 두고(결과를 모른다) 같은 id 로 다시 보낼 수 있다."""
    if caller_kind not in CALLERS or sender not in SENDERS:
        raise _invalid("caller kind must be task, tui or routine and sender person or nabla")
    if caller_kind == "task" and not (isinstance(caller_key, str) and caller_key):
        raise _invalid("A task thread needs its task id")
    if caller_kind == "routine" and not (isinstance(caller_key, str) and caller_key and request_key and sender == "person"):
        raise _invalid("A Routine's thread needs its Routine, its round and the person as the sender")
    if runtime_mode not in chat_engine.RUNTIME_MODES or interaction_mode not in INTERACTIONS:
        raise _invalid("runtimeMode or interactionMode is not one the chat engine knows")
    text = _check_text(text, required=False)
    if text is not None and not text.strip() and not attachments:
        text = None                                               # 빈 첫 말은 빈 스레드다(엔진은 글도 첨부도 없는 메시지를 받지 않는다)
    request_key = _check_request_key(request_key)
    title = (_clean((title or "").replace("\n", " "), TITLE_MAX) or DEFAULT_TITLE)
    fingerprint = _create_fingerprint(target=target, workspace=workspace, runtime_mode=runtime_mode, interaction_mode=interaction_mode,
                                      title=title, model=model, effort=effort, text=text, attachments=attachments)
    _origin_and_secret()                                          # 엔진이 구성되지 않았으면 아무것도 적지 않는다
    with _lock():
        record = None
        for doc in list_records(caller_kind, within=REPLAY_WINDOW):
            first = (doc.get("dispatches") or [{}])[0]
            if doc.get("closed_at") or first.get("kind") != "create":
                continue
            if (caller_kind == "tui" or first.get("caller") == caller_key) and (
                    caller_kind == "task" or (request_key is not None and first.get("request_key") == request_key)):
                record = doc
                break
        if record is not None:
            step = record["dispatches"][0]
            # 열쇠로 하는 다시 하기(TUI · Routine)는 같은 명령이어야 한다 - 글이 같아도 폴더 · 권한 · 상대 · 모델이 다르면 앞 시도의 설정을 조용히 쓰지 않고 409 다. 지문이 없는 옛 걸음
            # (지문이 생기기 전의 기록)은 모델 · 강도 · 이름 · 첨부를 적지 않아 명령 전체가 같은지 알 수 없다 - 그 열쇠는 다시 하지 않고 409 다(#663 재검토 R6-A A7 -
            # 예전에는 넘겨받은 지문을 제 자신과 견줘 바뀐 설정의 다시 하기가 앞 기록의 폴더 · 모드와 섞여 나갔다)
            if caller_kind != "task" and (step.get("fingerprint") != fingerprint or step.get("text_digest") != _text_digest(text)):
                raise EngineError(409, "request_key_reused", "This requestKey already started a different conversation.")
        else:
            thread_id = new_id()
            key = thread_id if caller_kind == "tui" else caller_key
            step = {"step": 1, "command_id": command_id(caller_kind, key, 1, thread_id), "message_id": new_id() if text is not None else None,
                    "kind": "create", "at": _now(), "run_id": None, "caller": key, "sender": sender, "text_digest": _text_digest(text),
                    "fingerprint": fingerprint, **({"request_key": request_key} if request_key else {})}
            record = {"schema": SCHEMA, "thread_id": thread_id, "caller": {"kind": caller_kind, "key": key, "label": RECORD_NAMES[caller_kind]},
                      "sender": sender, "target": target.record(), "workspace": dict(workspace), "title": RECORD_NAMES[caller_kind],
                      "runtime_mode": runtime_mode, "interaction_mode": interaction_mode, "created_at": _now(), "dispatches": [step],
                      "closed_at": None}
            _write(record)
    thread_id = record["thread_id"]
    resolved_project_title = _project_title_for(record["workspace"], project_title)
    body = {"commandId": step["command_id"], "threadId": thread_id, "sender": sender, "target": target.body,
            "workspace": _workspace_body(record["workspace"]), "workspaceStrategy": record["workspace"].get("strategy") or "root",
            "title": title, "runtimeMode": record["runtime_mode"], "interactionMode": record["interaction_mode"],
            "model": model, "effort": effort,
            "message": {"messageId": step["message_id"], "text": text, "attachments": list(attachments),
                        **({"routine": {"id": caller_key}} if caller_kind == "routine" else {})} if step.get("message_id") else None,
            **({"projectTitle": resolved_project_title} if resolved_project_title else {})}
    _notify(thread_id)
    try:
        answer = _created(_post_turn(THREADS_PATH, body, timeout=CREATE_TIMEOUT), thread_id)
    except EngineError as exc:
        if definitive(exc):
            close(thread_id, reason=exc.code)
        # 엔진의 문장은 보낸 계정 폴더 · 작업 폴더를 되비출 수 있다 - 그 문장은 Task 의 시작 거절로 연결에까지 간다
        raise _private(exc, home=target.body.get("homePath"), workspace=body["workspace"].get("path")) from None
    _acknowledge(thread_id, step["step"], answer["runId"], instance_id=answer["instanceId"], project_id=answer["projectId"])
    _notify(thread_id)
    return {**answer, "messageId": step.get("message_id")}


def started_by(task_id: Any) -> Optional[dict[str, Any]]:
    """그 Task 가 만든 열린 스레드의 기록(만들기 걸음의 호출자가 그 Task) - 없으면 None. 시작의 다시 하기(`start`)와 같은 창(`REPLAY_WINDOW`)에서 찾는다.
    결과를 모르는 시작이 남긴 스레드를 그 Task 가 시작하지 않은 채 닫힐 때 거두는 데 쓴다(`task_threads.abandon`)."""
    if not isinstance(task_id, str) or not task_id:
        return None
    for doc in list_records("task", within=REPLAY_WINDOW):
        first = (doc.get("dispatches") or [{}])[0]
        if not doc.get("closed_at") and first.get("kind") == "create" and first.get("caller") == task_id:
            return doc
    return None


def routine_step(routine_id: str, request_key: str) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    """그 Routine 의 그 회차가 보낸 (기록, 걸음) - 없으면 None. 보낸 뒤 답을 잃었거나 그 사이 Nabla 가 죽었을 때 어느 대화였는지 여기서 찾는다(D823)."""
    for doc in list_records("routine", within=REPLAY_WINDOW):
        if doc["caller"]["key"] == routine_id:
            step = next((row for row in doc["dispatches"] if row.get("request_key") == request_key and row.get("kind") in MESSAGE_STEPS), None)
            if step is not None:
                return doc, step
    return None


def _nabla_thread(thread_id: Any) -> None:
    """엔진의 경로에 싣는 스레드 id 는 Nabla 가 지은 UUID 뿐이다 - 아니면 404(엔진에 묻지 않는다)."""
    if not is_nabla_thread_id(thread_id):
        raise EngineError(404, "thread_not_found", "Nabla did not start this conversation.")


def _record_or_404(thread_id: str) -> dict[str, Any]:
    found, doc = admission_record(thread_id) if is_nabla_thread_id(thread_id) else ("absent", None)
    if found != "ok":
        raise EngineError(404, "thread_not_found", "Nabla did not start this conversation.")
    return doc


#: 같은 `request_key` 가 다른 명령으로 돌아왔을 때의 409 문장
STEP_KEY_REUSED = "This requestKey was already used for a different step."


def _step_fingerprint(**command: Any) -> str:
    """메시지 · 멈춤 · 답 걸음의 명령 지문(census 39 · 50) - 글의 해시 밖에서 엔진에 가는 칸(보내기의 자리 · 도장 · 첨부, 멈춤의 대상, 답의 글)이다. 기록에는 해시만 남는다."""
    return hashlib.sha256(json.dumps(command, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]


def _new_step(thread_id: str, *, caller_key: Optional[str], kind: str, sender: Optional[str], request_key: Optional[str],
              message: bool, text: Optional[str] = None, extra: Optional[dict[str, Any]] = None,
              fingerprint: Optional[str] = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """걸음 하나를 기록에 먼저 적는다 - (기록, 걸음). `request_key` 가 같은 걸음이 있으면 그 걸음을 그대로 돌려준다(다시 보내기) - 같은 명령일 때만이다: 낱말 · 글의 해시 ·
    명령 지문(`fingerprint` - `_step_fingerprint`)이 다르면 409 `request_key_reused`(`STEP_KEY_REUSED`)다. 지문이 없는 옛 걸음은 낱말과 글만 잰다(만들기의 규칙과 같다).
    답(`answer`)은 지문을 열쇠에 넣어 다른 답이 늘 새 걸음이다 - 그 열쇠는 Nabla 가 짓는다.
    Task 의 후속(다른 Task id)이 같은 스레드에 걸음을 내면 기록의 호출자가 그 Task 로 바뀐다 - 이어가기의 허락은 지금의 Task 로 잰다. 새 걸음은 닫힌 기록을 다시 연다."""
    with _lock():
        record = _record_or_404(thread_id)
        caller = record["caller"]
        key = caller_key or caller["key"]
        if caller["kind"] != "task" and key != caller["key"]:
            raise _invalid("This conversation has one caller")
        if request_key is not None:
            same = next((row for row in record["dispatches"] if row.get("request_key") == request_key and row.get("caller") == key), None)
            if same is not None:
                if (same.get("kind") != kind or same.get("text_digest") != _text_digest(text)
                        or same.get("fingerprint", fingerprint) != fingerprint):
                    raise EngineError(409, "request_key_reused", STEP_KEY_REUSED)
                return record, same
        number = _next_step(record)
        step = {"step": number, "command_id": command_id(caller["kind"], key, number, thread_id), "message_id": new_id() if message else None,
                "kind": kind, "at": _now(), "run_id": None, "caller": key, "text_digest": _text_digest(text),
                **({"sender": sender} if sender else {}), **({"request_key": request_key} if request_key else {}),
                **({"fingerprint": fingerprint} if fingerprint else {}), **(extra or {})}
        record["dispatches"].append(step)
        if caller["kind"] == "task" and key != caller["key"]:
            record["caller"] = {**caller, "key": key}
        record["closed_at"], record["closed_reason"] = None, None
        _write(record)
    return record, step


def send(thread_id: str, *, text: str, sender: str, caller_key: Optional[str] = None, mode: str = "queue", attachments: tuple = (),
         kind: str = "message", request_key: Optional[str] = None, fresh: bool = False) -> dict[str, Any]:
    """그 스레드의 다음 메시지(`POST /api/nabla/threads/{id}/messages`) - 걸음을 먼저 적고 보낸다. 답 `{messageId, runId, status, delivery, replayed}`.
    `caller_key` 는 Task 스레드에서 그 걸음을 낸 Task(후속 · 재시도)이고 TUI 는 None 이다. `kind` 는 기록의 낱말이다(message · follow_up · retry).
    Routine 의 스레드에는 그 Routine 이 보냈다는 표지가 붙고, `fresh` 면 앞의 차례들을 모르는 새 세션으로 시작한다(D823)."""
    if sender not in SENDERS or mode not in SEND_MODES:
        raise _invalid("sender must be person or nabla and mode auto, queue, steer or restart")
    if kind not in ("message", "follow_up", "retry"):
        raise _invalid("kind must be message, follow_up or retry")
    text = _check_text(text, required=True)
    request_key = _check_request_key(request_key)
    if fresh and _record_or_404(thread_id)["caller"]["kind"] != "routine":
        raise _invalid("Only a Routine's message can start a new session")
    _origin_and_secret()
    # 같은 열쇠의 다시 하기는 같은 명령이어야 한다 - 자리(queue · steer …) · 도장 · 첨부가 다르면 앞 걸음을 조용히 쓰지 않고 409 다(census 39 · 50)
    record, step = _new_step(thread_id, caller_key=caller_key, kind=kind, sender=sender, request_key=request_key, message=True, text=text,
                             fingerprint=_step_fingerprint(mode=mode, sender=sender, attachments=list(attachments), **({"fresh": True} if fresh else {})))
    caller = record["caller"]
    body = {"commandId": step["command_id"], "messageId": step["message_id"], "sender": sender, "text": text,
            "attachments": list(attachments), "mode": mode,
            **({"routine": {"id": caller["key"], **({"freshSession": True} if fresh else {})}} if caller["kind"] == "routine" else {})}
    _notify(thread_id)
    try:
        doc = _post_turn(f"{THREADS_PATH}/{thread_id}/messages", body)
    except EngineError as exc:
        if definitive(exc):
            _refused(thread_id, step["step"], exc.code)
        # 지워진 worktree 를 다시 짓지 못한 거절(`workspace_unusable`)은 작업 폴더를 되비출 수 있다
        raise _private(exc, workspace=(record.get("workspace") or {}).get("path")) from None
    if doc.get("messageId") not in (None, step["message_id"]):
        raise _bad("the message Nabla sent")
    run_id = _opt_text(doc, "runId", chat_engine._RUN_RE)
    _acknowledge(thread_id, step["step"], run_id)
    _notify(thread_id)
    return {"messageId": step["message_id"], "runId": run_id, "status": _opt_text(doc, "status"), "delivery": _opt_text(doc, "delivery"),
            "replayed": doc.get("replayed") is True}


def interrupt(thread_id: str, *, caller_key: Optional[str] = None, run_id: Optional[str] = None, stop: bool = False,
              reason: Optional[str] = None, request_key: Optional[str] = None) -> dict[str, Any]:
    """멈춤(`POST …/interrupt`, 설계 §4.9) - `run_id` 는 그 차례만(TUI 의 Esc), `stop` 은 Stop 단추와 같다(도는 차례 · 대기열 · 위임한 일). 끝난 run 은 끝 낱말을
    돌려준다(멱등). 답 `{runId, status}`."""
    if run_id is not None and (not isinstance(run_id, str) or not chat_engine._RUN_RE.fullmatch(run_id)):
        raise _invalid("runId must be the engine run id")
    if run_id is None and not stop:
        raise _invalid("Say which run to interrupt, or stop the conversation")
    request_key = _check_request_key(request_key)
    _origin_and_secret()
    _, step = _new_step(thread_id, caller_key=caller_key, kind="stop", sender=None, request_key=request_key, message=False,
                        fingerprint=_step_fingerprint(runId=run_id, stop=bool(stop)))
    body = {"commandId": step["command_id"], **({"runId": run_id} if run_id else {}), **({"stop": True} if stop else {}),
            **({"reason": _clean(reason, 500)} if _clean(reason, 500) else {})}
    doc = _call("POST", f"{THREADS_PATH}/{thread_id}/interrupt", body=body)
    _notify(thread_id)
    return {"runId": _opt_text(doc, "runId", chat_engine._RUN_RE), "status": _opt_text(doc, "status")}


def settle(thread_id: str, *, caller_key: Optional[str] = None, request_key: Optional[str] = None) -> dict[str, Any]:
    """치우기(`POST …/settle`) - 쉬는 대화를 치운다(사람이 쓰는 대화 · 이미 치운 대화 · 보관된 대화면 `settled: False` 로 그대로 둔다). 답 `{threadId, settled, replayed}`."""
    request_key = _check_request_key(request_key)
    _origin_and_secret()
    _, step = _new_step(thread_id, caller_key=caller_key, kind="settle", sender=None, request_key=request_key, message=False,
                        fingerprint=_step_fingerprint(kind="settle"))
    doc = _call("POST", f"{THREADS_PATH}/{thread_id}/settle", body={"commandId": step["command_id"]})
    if doc.get("threadId") not in (None, thread_id) or not isinstance(doc.get("settled"), bool):
        raise _bad("the settle state")
    _notify(thread_id)
    return {"threadId": thread_id, "settled": doc["settled"], "replayed": doc.get("replayed") is True}


def answer(thread_id: str, request_id: str, *, caller_key: Optional[str] = None, decision: Optional[str] = None,
           feedback: Optional[str] = None, answers: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """요청 하나에 답한다(`POST …/requests/{requestId}` - `runtime-request.respond`). 같은 요청의 같은 답(낱말 · 한마디 · 답 글)은 같은 걸음이다(다시 보내면
    엔진이 같은 답을 돌려준다). 다른 답은 새 걸음이다. 기다리는 요청이 아니면 엔진의 409 `request_not_pending` 그대로다. 답 `{requestId, status}`. 요청 글 · 답 글은 기록에 없다."""
    if not isinstance(request_id, str) or not chat_engine._RUN_RE.fullmatch(request_id):
        raise _invalid("requestId must be the engine request id")
    if decision is not None and decision not in WIDENING_DECISIONS + NARROWING_DECISIONS:
        raise _invalid("decision must be accept, decline or cancel")
    if answers is not None and (not isinstance(answers, dict) or len(json.dumps(answers, default=str)) > TEXT_MAX):
        raise _invalid("answers must be an object of answers")
    if (decision is None) == (answers is None):
        raise _invalid("Send a decision for an approval, or answers for a question")
    if feedback is not None and (not isinstance(feedback, str) or text_units(feedback) > FEEDBACK_MAX):
        raise _invalid(f"feedback must be text of at most {FEEDBACK_MAX:,} characters")
    _origin_and_secret()
    # 같은 요청 · 같은 답(낱말 · 한마디 · 답 글)은 같은 걸음이다(다시 보내기). 다른 답은 열쇠에 그 지문이 들어 새 걸음(새 commandId)이라 엔진이 가른다: 앞 답이
    # 닿았으면 먼저 온 답이 이겨 409 `request_not_pending`, 닿지 않았으면(닿지 않음 · 시간 초과) 새 답이 받아진다. 열쇠는 Nabla 가 짓고 사람은 고를 수 없으므로
    # 같은 열쇠의 다른 답을 409 로 막으면 엔진이 받지 못한 답 뒤에 그 요청에 다시 답할 길이 없다(census 39 · 50 의 재검토). 앞 답을 조용히 다시 보내지도 않는다
    fingerprint = _step_fingerprint(feedback=_text_digest(feedback),
                                    answers=_text_digest(json.dumps(answers, sort_keys=True, default=str)) if answers is not None else None)
    _, step = _new_step(thread_id, caller_key=caller_key, kind="answer", sender=None,
                        request_key=f"answer:{request_id}:{decision or 'answers'}:{fingerprint}",
                        message=False, extra={"request_id": request_id}, fingerprint=fingerprint)
    body = {"commandId": step["command_id"], **({"decision": decision} if decision else {}), **({"feedback": feedback} if feedback else {}),
            **({"answers": answers} if answers is not None else {})}
    # 요청 id 는 엔진의 id 규칙(`:` · `%` 를 품을 수 있다)이라 경로의 한 조각으로 퍼센트 부호화한다 - 스레드 id 는 Nabla 의 UUID 다
    doc = _call("POST", f"{THREADS_PATH}/{thread_id}/requests/{quote(request_id, safe='')}", body=body)
    _notify(thread_id)
    return {"requestId": request_id, "status": _opt_text(doc, "status")}


def read(thread_id: str, *, after_position: Optional[int] = None, limit: Optional[int] = None,
         max_chars: Optional[int] = None) -> dict[str, Any]:
    """`GET /api/nabla/threads/{id}` - 엔진의 `ThreadView`(스레드 · run · 항목 · 기다리는 요청). 꼴만 재고 내용은 그대로 돌려준다."""
    params = {"afterPosition": after_position, "limit": limit, "maxCharsPerItem": max_chars}
    # 엔진의 범위(계약 6a) - 자리는 -1(처음부터) 위, 개수는 1 ~ 100, 글자 수는 1 ~ 20,000. 그 밖은 엔진이 400 으로 거절하므로 보내기 전에 같은 낱말로 막는다
    bounds = {"afterPosition": (-1, None), "limit": (1, READ_LIMIT_MAX), "maxCharsPerItem": (1, ITEM_CHARS_MAX)}
    for key, value in params.items():
        least, most = bounds[key]
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < least
                                  or (most is not None and value > most)):
            raise _invalid(f"{key} must be a whole number from {least}" + (f" to {most:,}" if most is not None else " up"))
    _nabla_thread(thread_id)
    doc = _call("GET", f"{THREADS_PATH}/{thread_id}", params=params)
    if not isinstance(doc.get("thread"), dict) or not all(isinstance(doc.get(key), list) for key in ("runs", "items", "pendingRequests")):
        raise _bad("the conversation")
    return doc


def statuses(thread_ids: list[str]) -> dict[str, Any]:
    """`POST /api/nabla/threads/status` - 50 개씩 묶어 묻는다. 답 `{threads: {threadId: row}, missing: [threadId], duplicates: [threadId]}` -
    `duplicates` 는 한 답에 줄이 둘 이상 온 id 다(`threads` 에는 마지막 줄만 남으므로, 모으기 전에 센다 - R7-A F4)."""
    rows: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    duplicates: list[str] = []
    for start_at in range(0, len(thread_ids), BATCH):
        part = thread_ids[start_at:start_at + BATCH]
        doc = _call("POST", STATUS_PATH, body={"threadIds": part})
        listed, gone = doc.get("threads"), doc.get("missing", [])
        if not isinstance(listed, list) or not isinstance(gone, list):
            raise _bad("the thread states")
        for row in listed:
            if isinstance(row, dict) and row.get("threadId") in part:
                if row["threadId"] in rows and row["threadId"] not in duplicates:
                    duplicates.append(row["threadId"])
                rows[row["threadId"]] = row
        missing += [tid for tid in gone if tid in part]
    return {"threads": rows, "missing": missing, "duplicates": duplicates}


def turn_in_flight(row: Any) -> bool:
    """엔진의 상태 줄 하나가 지금 도는 차례를 말하는가 - 도는 run(`activeRunId`) · 도는 낱말 · 남긴 일을 기다리는 낱말. 엔진을 끝내면 이 차례는 끊긴다."""
    return isinstance(row, dict) and (bool(row.get("activeRunId")) or row.get("status") in RUNNING | WAITING)


#: 끝내기 · 업데이트 앞의 물음의 `engine` 낱말 - 관리 밖의 엔진(데스크톱이 끝내지 않는다)이 답하지 않았다. 끊을 차례가 없으므로 목록은 비고 `unchecked` 는 0 이다
UNOWNED = "unowned"
#: 끝내기 · 업데이트 앞의 물음(`active_threads`)이 엔진에 묻는 스레드의 상한 - 묶음 하나다(한 번 `CALL_TIMEOUT` 5초 안 - 셸은 8초를 기다린다)
ACTIVE_MAX = BATCH
#: 걸음을 막 보낸 기록(파일 시각) - 엔진이 그 차례를 아직 비용 문에 묻지 않았을 수 있다(대기열 · 준비 중). 감시자의 `UNACKED_WINDOW` 와 같은 10분이다
ACTIVE_RECENT = 600.0
#: 이 백엔드가 기억하는 허락받은 차례의 스레드 수 상한 - 넘으면 그 엔진 프로세스 동안은 "다 세지 못했다" 로 남는다
ADMITTED_MAX = 1_000

_admitted_lock = threading.Lock()
#: 비용 문이 지금 엔진 프로세스에 허락한 `turn.start` 의 스레드(허락한 순서) - {instance, threads: {스레드: None}, overflow}. 메모리에만 있다
_admitted: dict[str, Any] = {"instance": None, "threads": {}, "overflow": False}


def _process_instance() -> Optional[str]:
    from backend import chat_engine_supervisor

    return chat_engine_supervisor.engine_process_instance()


#: 차례가 시작되거나 끝났음을 듣는 곳(`on_turn`) - 보고 있는 방(`project_room`)이 다음 읽기 간격을 기다리지 않고 다시 읽는다
_TURN_LISTENERS: list[Callable[[], None]] = []


def on_turn(listener: Callable[[], None]) -> None:
    if listener not in _TURN_LISTENERS:
        _TURN_LISTENERS.append(listener)


def turn_moved() -> None:
    """차례 하나가 시작됐거나(허락한 `turn.start`) 끝났다(적힌 사용량 보고). 두 자리 모두 연결 열쇠와 능력을 확인한 뒤이고, 듣는 쪽의 실패는 그 답을 깨지 않는다."""
    for listener in _TURN_LISTENERS:
        try:
            listener()
        except Exception:  # noqa: BLE001 - 알림일 뿐이다. 놓쳐도 방의 감시가 제 간격으로 다시 읽는다
            pass


def note_admitted_turn(thread_id: Any) -> None:
    """비용 문이 허락한 차례의 시작(`turn.start`)을 기억한다(`chat_engine_api.engine_admit` 이 판정 뒤에 부른다 - 판정은 바꾸지 않는다). 엔진의 모델 호출은
    모두 시작 전에 비용 문을 지나고(D649), 관리 모드(D659)의 엔진 프로세스는 이 백엔드보다 오래 살지 않는다 - 그래서 지금 엔진 프로세스에서 도는 차례는
    모두 여기 있다. 엔진 화면에서 사람이 직접 연 대화(Nabla 의 기록이 없는 스레드)도 그렇다. 엔진 프로세스가 바뀌면(다시 띄움) 처음부터 센다."""
    if not isinstance(thread_id, str) or not thread_id:
        return
    instance = _process_instance()
    with _admitted_lock:
        if _admitted["instance"] != instance:
            _admitted.update(instance=instance, threads={}, overflow=False)
        threads = _admitted["threads"]
        threads.pop(thread_id, None)
        threads[thread_id] = None
        while len(threads) > ADMITTED_MAX:
            threads.pop(next(iter(threads)))
            _admitted["overflow"] = True
    turn_moved()


def admitted_turns() -> tuple[list[str], bool]:
    """지금 엔진 프로세스에서 허락받은 차례의 스레드(새로운 것부터)와, 상한을 넘어 잊은 것이 있는가."""
    instance = _process_instance()
    with _admitted_lock:
        if _admitted["instance"] != instance:
            return [], False
        return list(reversed(_admitted["threads"])), bool(_admitted["overflow"])


def _active_row(row: Any) -> bool:
    """`GET /api/nabla/threads/active` 한 줄(계약 6a `NablaActiveThread`)이 읽을 수 있는 꼴인가."""
    if not isinstance(row, dict) or "activeRunId" not in row:
        return False
    tid = row.get("threadId")
    run_id = row["activeRunId"]
    count = row.get("pendingRequestCount")
    return (isinstance(tid, str) and bool(tid.strip()) and len(tid) <= 512
            and isinstance(row.get("status"), str) and row["status"] in THREAD_STATUSES
            and (run_id is None or (isinstance(run_id, str) and bool(run_id.strip())))
            and isinstance(count, int) and not isinstance(count, bool) and count >= 0
            and isinstance(row.get("resumes", False), bool))


def _unrecorded(thread_id: str) -> dict[str, Any]:
    """Nabla 의 기록이 없는 엔진 스레드(Chat 탭에서 연 대화 · 하위 에이전트)의 최소 껍데기 - `summary` 와 `?active=1` 답의 꼴을 맞춘다."""
    return {"thread_id": thread_id, "caller": {"kind": "chat", "key": thread_id, "label": "Chat"},
            "sender": None, "target": {}, "workspace": {}, "title": "Chat",
            "runtime_mode": None, "interaction_mode": None, "created_at": None, "dispatches": [],
            "closed_at": None, "closed_reason": None}


def _active_from_engine(managed: Optional[dict[str, Any]]) -> dict[str, Any]:
    """`GET /api/nabla/threads/active`(계약 6a, 포크 3파) - 그 엔진의 모든 도는 스레드(Chat 탭 대화 · 하위 에이전트 포함)를 embed 비밀로 한 번에 읽는다.
    관리 모드면 답의 `instanceId` 가 감독의 instance 와 같아야 한다(다르면 502). `truncated` 가 참이면 `unchecked` 는 1 이다."""
    doc = _call("GET", ACTIVE_PATH)
    instance_id = doc.get("instanceId")
    if instance_id is not None and not isinstance(instance_id, str):
        raise _bad("instanceId")
    expected = managed.get("instance") if isinstance(managed, dict) else None
    if expected is not None and instance_id != expected:
        raise _bad("this engine's instance")
    truncated = doc.get("truncated")
    if not isinstance(truncated, bool):
        raise _bad("truncated")
    listed = doc.get("threads")
    if not isinstance(listed, list):
        raise _bad("the active threads")
    seen_ids: set[str] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in listed:
        if not _active_row(row) or row["threadId"] in seen_ids:
            raise _bad("readable active threads")
        seen_ids.add(row["threadId"])
        record = read_record(row["threadId"])
        pairs.append((record if record is not None else _unrecorded(row["threadId"]), row))
    return {"engine": "on", "threads": pairs, "unchecked": 1 if truncated else 0}


def _active_threads_fallback(watched: Any, managed: Optional[dict[str, Any]]) -> dict[str, Any]:
    """`GET /api/nabla/threads/active` 가 없는 옛 엔진(404/405/501)용 폴백 - `POST /api/nabla/threads/status` 묶음 하나와 허락 기억(`admitted_turns`)으로 잰다."""
    admitted, forgot = admitted_turns()
    # 묻는 것은 묶음 하나뿐이다 - 상한 밖의 허락받은 스레드는 열지 않고 확인하지 못한 것으로 센다
    admitted, beyond = admitted[:ACTIVE_MAX], len(admitted[ACTIVE_MAX:])
    watched = [thread_id for thread_id in (watched or ()) if isinstance(thread_id, str)][:ACTIVE_MAX]
    # 허락받은 차례의 스레드는 기록이 닫혔어도 묻는다(사람이 끝난 Task 의 스레드를 Chat 에서 이어 갔다)
    fresh = set(admitted)
    by_id = {record["thread_id"]: record for record in list_records(within=ACTIVE_RECENT, include=[*watched, *admitted])
             if not record.get("closed_at") or record["thread_id"] in fresh}
    order = list(dict.fromkeys([*watched, *admitted, *by_id]))
    wanted = [thread_id for thread_id in order if thread_id in by_id]
    asked = wanted[:ACTIVE_MAX]
    unrecorded = [thread_id for thread_id in admitted if thread_id not in by_id] if managed is not None else []
    unchecked = len(unrecorded) + len(wanted) - len(asked) + (beyond + (1 if forgot else 0) if managed is not None else 0)
    if not asked:
        return {"engine": "on", "threads": [], "unchecked": unchecked}
    try:
        answer = statuses(asked)
    except EngineError as exc:
        if managed is None and exc.code == "engine_not_configured":
            return {"engine": "off", "threads": [], "unchecked": 0}
        # 관리 밖의 엔진(상주판 등 - 데스크톱이 띄우지도 끝내지도 않는다)이 답하지 않으면 끝내기 · 업데이트가 끊을 차례가 아니다 - 모름(503 · 504 · 502)으로
        # 올리면 그 엔진이 꺼져 있는 동안 모든 업데이트가 막히고 사람이 풀 길이 없었다(#663 재검토 R6-C 5). 관리 모드의 산 엔진은 그대로 모름이다(닫힌 쪽)
        if managed is None:
            return {"engine": UNOWNED, "threads": [], "unchecked": 0}
        raise
    rows, gone, doubled = answer["threads"], set(answer["missing"]), set(answer.get("duplicates") or ())
    # 물은 id 마다 읽을 수 있는 상태 줄 **하나**가 있거나, 어느 줄도 반대하지 않는 `missing` 이어야 한다 - 200 이 일부만 답하거나 읽지 못할 꼴의 줄 ·
    # 계약 밖의 낱말 · 한 id 에 두 줄 · 줄과 `missing` 을 함께 주면 그 id 는 쉼이 아니라 확인하지 못한 차례다(#663 재검토 R6-A A5, R7-A F4)
    def is_settled(thread_id: str) -> bool:
        if thread_id in doubled:
            return False
        if thread_id in rows:
            return _status_row(rows[thread_id]) and thread_id not in gone
        return thread_id in gone

    settled = {thread_id for thread_id in asked if is_settled(thread_id)}
    return {"engine": "on", "unchecked": unchecked + len(asked) - len(settled),
            "threads": [(by_id[thread_id], rows[thread_id]) for thread_id in asked
                        if thread_id in settled and thread_id in rows and turn_in_flight(rows[thread_id])]}


def active_threads(watched: Any = ()) -> dict[str, Any]:
    """끝내기 · 업데이트 앞의 물음(D148 · D659) - 지금 엔진에서 차례가 도는 스레드와, 이 백엔드가 확인하지 못한 차례의 수. 답
    `{engine: "on" | "off" | "unowned", threads: [(기록, 상태 줄)], unchecked: n}`.

    - **엔진이 없다(`off`).** 관리 모드(D659)에서 감독의 엔진 프로세스가 살아 있지 않거나, 관리 모드 밖에서 엔진이 구성되지 않았다 - 끊길 차례가 없다.
    - **엔진 직접 조회(`GET /api/nabla/threads/active`, 계약 6a · 포크 3파).** embed 비밀로 엔진의 모든 도는 스레드(Nabla 가 만들지 않은 Chat 탭 대화 · 하위 에이전트
      포함)를 한 번에 묻는다. Nabla 기록이 없는 스레드는 최소 껍데기(`_unrecorded`)로 싣고, `unchecked` 는 `truncated` 일 때만 1 이다.
    - **폴백.** 엔진이 404/405/501(이 라우트가 없는 옛 엔진)로 답하면 이전 방식(`_active_threads_fallback` - `POST /api/nabla/threads/status` 묶음 하나와 허락 기억
      `admitted_turns`)으로 물러난다.
    - **묻지 못했다.** 관리 모드의 산 엔진이 준비 전 · 건강 상실 · 응답 실패 · instance 불일치면 그 `EngineError`(503 · 504 · 502)를 그대로 던진다(모름).
      관리 밖의 엔진이 답하지 않으면 `engine: unowned` 와 빈 목록이다(`UNOWNED`)."""
    from backend import chat_engine_supervisor

    managed = chat_engine_supervisor.view()
    if managed is not None and not chat_engine_supervisor.engine_process_alive():
        return {"engine": "off", "threads": [], "unchecked": 0}
    try:
        return _active_from_engine(managed)
    except EngineError as exc:
        if exc.status in (404, 405, 501):
            return _active_threads_fallback(watched, managed)
        if managed is None and exc.code == "engine_not_configured":
            return {"engine": "off", "threads": [], "unchecked": 0}
        if managed is None:
            return {"engine": UNOWNED, "threads": [], "unchecked": 0}
        raise


#: 업데이트 앞의 쉼(D903) - 쉬지 않는다 · 하던 걸음이 끝나기를 기다린다 · 다 쉬었거나 기다릴 만큼 기다렸다
REST_STATES = ("off", "resting", "rested")
REST_SECONDS = (5, 300)


def rest(method: str, seconds: Optional[int] = None) -> dict[str, Any]:
    """앱이 다시 뜨기 앞에 도는 대화를 걸음 사이에서 쉬게 한다(D903 결정 4) - `POST` 는 쉬기 시작(`seconds` 까지 기다린다), `GET` 은 지금, `DELETE` 는 그만 쉬고
    잇기다. 답 `{state, waiting, paused, until}` 의 `waiting` 은 아직 걸음(명령 · 도구) 가운데 있는 대화, `paused` 는 쉬는 대화의 수다.

    감독의 엔진이 없으면 끊길 대화가 없고, 감독하지 않는 엔진(상주판)은 앱이 다시 떠도 끝나지 않는다 - 둘 다 묻지 않고 `off` 다."""
    from backend import chat_engine_supervisor

    if chat_engine_supervisor.view() is None or not chat_engine_supervisor.engine_process_alive():
        return {"state": "off", "waiting": 0, "paused": 0, "until": None}
    doc = _call(method, REST_PATH, body=({} if seconds is None else {"seconds": seconds}) if method == "POST" else None)
    if doc.get("state") not in REST_STATES:
        raise _bad("whether the chats rest")
    for key in ("waiting", "paused"):
        if not isinstance(doc.get(key), int) or isinstance(doc[key], bool) or doc[key] < 0:
            raise _bad(key)
    return {"state": doc["state"], "waiting": doc["waiting"], "paused": doc["paused"], "until": _opt_text(doc, "until")}


#: 스레드 상태 줄의 낱말 - run 의 낱말에 run 이 없는 스레드의 `idle` 을 더한 닫힌 목록이다(포크 계약 6a 의 Status words). 그 밖의 낱말은 쉼이 아니다
THREAD_STATUSES = RUNNING | WAITING | DONE | frozenset({"idle"})


def _status_row(row: Any) -> bool:
    """엔진의 상태 줄을 읽을 수 있는가 - 낱말(`status`)이 계약의 닫힌 목록(`THREAD_STATUSES`) 안이고 run 칸이 비었거나 글이다(계약 6a 의
    `NablaThreadStatus`). 모르는 낱말 · 빈 낱말 · 앞으로 생길 도는 낱말은 쉼으로 읽지 않는다(R7-A F4)."""
    return (isinstance(row, dict) and isinstance(row.get("status"), str) and row["status"] in THREAD_STATUSES
            and all(row.get(key) is None or isinstance(row.get(key), str) for key in ("activeRunId", "latestRunId")))


def wait(thread_id: str, *, run_id: Optional[str] = None, timeout_ms: int = WAIT_MAX_MS) -> dict[str, Any]:
    """`GET …/wait` - run 이 끝나거나 시간이 다 될 때까지(20초까지, 계약 6a). 사람의 답을 기다리는 run 은 끝나지 않았으므로 시간이 다 되고(`timedOut`),
    `pendingRequestCount` 가 그 사실을 말한다. run 이 없는 스레드는 곧바로 `idle` 이다. 답 `{threadId, runId, status, timedOut, pendingRequestCount}`."""
    if not isinstance(timeout_ms, int) or isinstance(timeout_ms, bool) or not 1 <= timeout_ms <= WAIT_MAX_MS:
        raise _invalid(f"timeoutMs must be 1-{WAIT_MAX_MS}")
    if run_id is not None and (not isinstance(run_id, str) or not chat_engine._RUN_RE.fullmatch(run_id)):
        raise _invalid("runId must be the engine run id")
    _nabla_thread(thread_id)
    return _call("GET", f"{THREADS_PATH}/{thread_id}/wait", params={"runId": run_id, "timeoutMs": timeout_ms}, timeout=WAIT_TIMEOUT)


def upload_attachment(name: str, data: bytes, content_type: str) -> dict[str, Any]:
    """`POST /api/nabla/attachments` - 파일 하나를 엔진의 첨부로 올리고 그 `{attachment}` 를 돌려준다(다음 메시지의 `attachments` 에 싣는다)."""
    if not isinstance(name, str) or not name or len(name) > 255 or not isinstance(data, (bytes, bytearray)):
        raise _invalid("An attachment is one named file")
    doc = _call("POST", ATTACHMENTS_PATH, files={"file": (name, bytes(data), content_type or "application/octet-stream")})
    if not isinstance(doc.get("attachment"), dict):
        raise _bad("the attachment")
    return doc["attachment"]


# ── 호출자 허락(설계 §5.2) ─────────────────────────────────────────────────────
_STEADY_DELAYS = (0.05, 0.1, 0.2, 0.4)              # 합쳐 0.75초 - 엔진의 문 한 번의 상한(5초) 안이다


def _steady(read: Callable[[], Optional[dict[str, Any]]], path: Optional[Path]) -> Optional[dict[str, Any]]:
    """파일이 있는데 못 읽었으면(다른 쓰기가 그 순간 파일을 바꿨다 - Windows 의 공유 위반) 짧게 다시 읽는다. 파일이 정말 없으면 바로 None 이다.
    Task 의 시작 길은 Task 를 `running` 으로 적는 순간과 엔진의 첫 차례의 문이 겹친다 - 한 번의 읽기 실패가 Task 를 없는 것으로 읽어 그 차례를 닫지 않게."""
    doc = read()
    for delay in _STEADY_DELAYS:
        if doc is not None or path is None or not path.exists():
            return doc
        time.sleep(delay)
        doc = read()
    return doc


def grant(record: dict[str, Any], step: Optional[dict[str, Any]] = None, *, seen: Optional[dict[str, Any]] = None,
          turn: Optional[dict[str, Any]] = None, delegated: bool = False) -> Optional[dict[str, str]]:
    """이 스레드의 호출자가 지금도 이 차례를 허락하는가 - 서면 None, 아니면 `nabla_caller_closed` 거절 `{code, message}`(비용 문이 그대로 싣는다).

    - `tui` - 늘 선다(이 PC 주인의 대화, 설계 §8 결정 4). `routine` 도 그렇다 - 켜거나 누른 것이 사람이고, 이어 쓰는 것도 사람이다(D823).
    - `task` - 걸음(`step`)이 있으면 그 걸음을 낸 Task, 없으면(엔진의 이어가기 · 메시지 없는 입구) 기록의 지금 호출자 Task 다. 그 Task 가 있고 승인돼 돌고(`running` ·
      `waiting`) 연결이 그 Task 를 돌릴 수 있고(`tasks._can_run` - 철회 · 위임 꺼짐) 연결의 지금 범위(담당 · 권한 상한 · 폴더 뿌리와 별칭 - `tasks.recheck_connection`)
      안이어야 한다. 그 Task 가 시작되는 중(`requested`)에는 그 Task 자신이 낸 걸음만, 그것도 시작 승인 길이 엔진을 부르는 동안(Task 의 `engine_start` 표지 -
      `TaskService._start_engine` 이 보내기 전에 적고 어떻게 끝나든 걷는다)만, 그 표지가 이 백엔드 프로세스의 살아 있는 시도일 때만(`task_threads.live_start` - 죽은
      프로세스가 걷지 못한 표지는 다시 뜬 백엔드에서 아무것도 허락하지 않는다) 지난다. 결과를 모르는 시작(시간 초과 · 엔진 실패)이 끝난 뒤 늦게 온 차례는 사람이
      시작되지 않았다고 본 일이라 거절이다 - 진짜 엔진은 만들기의 답을 낸 뒤 준비를 마치고 차례를 시작한다.
    `turn` 을 주면(비용 문의 요청) 그 모델 호출이 그 Task 의 승인 카드가 보인 실행 자리(담당 · instance · 모델 · 런타임 모드) 안이어야 한다(`task_threads.turn_outside`).
    `delegated` 면 그 차례는 그 Task 에서 나온 위임한 일(하위 에이전트 스레드)의 것이라 런타임 모드만 잰다(`task_threads.delegated_outside` - 하위 에이전트는 제 모델로 돈다).
    `seen` 을 주면 감사 줄의 Task id · 연결 id 를 적는다."""
    from backend import task_threads, tasks

    caller = record.get("caller") or {}
    if caller.get("kind") in ("tui", "routine"):
        return None
    if caller.get("kind") != "task":
        return _closed("Nabla does not know who started this conversation.")
    task_id = (step or {}).get("caller") or caller.get("key")
    task = _steady(lambda: tasks.read_task(task_id), tasks.task_path(task_id))
    if seen is not None:
        seen.update(taskId=task_id, taskConnection=(task or {}).get("connection"))
    if task is None or task.get("id") != task_id:
        return _closed("This task is gone from Nabla.")
    status = task.get("status")
    starting = (step is not None and status == "requested" and step.get("caller") == task_id
                and task_threads.live_start(task))
    if status not in _LIVE_TASK and not starting:
        message = {"stopped": "This task was stopped in Nabla.", "completed": "This task already finished in Nabla.",
                   "failed": "This task already finished in Nabla.", "requested": "This task is waiting for approval in Nabla."}
        return _closed(message.get(str(status), "This task is not running in Nabla."))
    runs = task.get("runs") or []
    if runs and isinstance(runs[-1], dict) and runs[-1].get("stop_requested_at"):
        # Nabla 의 Stop 은 그 줄에 멈춤만 적고 Task 의 상태는 읽을 때 고친다(`refresh_task`) - 그 사이 오는 이어가기도 멈춘 Task 의 것이다. 재시도는 새 줄이다
        return _closed("This task was stopped in Nabla.")
    conn = _steady(lambda: tasks.get_connection(task.get("connection")), tasks.connection_path(task.get("connection")))
    if not tasks._can_run(conn, task):
        return _closed("The connection for this task was revoked.")
    try:
        tasks.recheck_connection(task)
    except tasks.TaskError as exc:
        return _closed(exc.detail or "This task is outside what its connection allows now.")
    if turn is not None:
        outside = (task_threads.delegated_outside if delegated else task_threads.turn_outside)(task, turn)
        if outside is not None:
            return _closed(outside)
    return None


def task_of(record: dict[str, Any]) -> dict[str, Any]:
    """감사 줄의 Task id · 그 연결 id(Task 스레드만, 지금의 호출자) - 열쇠 · 연결 문서는 싣지 않는다."""
    from backend import tasks

    caller = record.get("caller") or {}
    if caller.get("kind") != "task":
        return {}
    task = tasks.read_task(caller.get("key"))
    return {"taskId": caller.get("key"), "taskConnection": (task or {}).get("connection")}


def valid_message_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_MESSAGE_RE.fullmatch(value))


# ── 프로젝트 폴더의 스레드(Workspace 의 Sessions, D669 - 계약 6a 「A project folder's threads」) ──────────
# 사람이 Chat 에서 연 스레드는 Nabla 의 기록이 없다. Workspace 는 그 폴더의 스레드를 껍데기로 읽고(글은 읽지 않는다), 주인이 누른 Stop · Archive · Restore ·
# Message 와 New session 을 엔진에 보낸다. 기록이 없으니 비용 문은 판정표 그대로(D649 - 사람이 만든 스레드에 사람의 `(user, server)` 말)이고,
# Nabla 가 만든 스레드(TUI · Task)의 보내기 · 멈춤은 부르는 쪽(`project_sessions`)이 기록을 남기는 `send` · `interrupt` 로 보낸다.
FOLDER_LIMIT_MAX = 200
FOLDER_READ_TIMEOUT = 5.0
_ROW_TEXT_KEYS = ("projectId", "title", "workspacePath", "projectPath", "instanceId", "driver", "agentId", "model", "status", "latestRunId",
                  "activeRunId", "createdBy", "creationSource", "createdAt", "lastActivityAt")


def workspace_command_id(project_id: str, thread_id: str, action: str, key: str) -> str:
    """Workspace 에서 한 일의 명령 id - 계약의 꼴(`nabla:` + 40 hex)이다. 같은 요청 열쇠(화면이 누를 때마다 짓는다)는 같은 id 라 답을 잃고 다시 보내면 엔진이
    되풀이한다(`replayed`). 다른 일 · 다른 스레드는 다른 id 다."""
    return "nabla:" + hashlib.sha256(f"workspace:{project_id}:{thread_id}:{action}:{key}".encode("utf-8")).hexdigest()[:40]


def derived_uuid(seed: str) -> str:
    """seed 에서 정해지는 UUID v4 꼴의 id - 같은 요청을 다시 보내면 같은 스레드 · 메시지 id 다(계약 - Nabla 가 지은 id 는 소문자 UUID v4)."""
    raw = bytearray(hashlib.sha256(seed.encode("utf-8")).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(raw)))


def engine_id(value: Any) -> str:
    """엔진 스레드 id 의 꼴(계약 6a - 1 ~ 512자, run id 와 같은 규칙). 아니면 400 이고 엔진에 묻지 않는다."""
    if not isinstance(value, str) or not _MESSAGE_RE.fullmatch(value):
        raise _invalid("threadId must be the engine thread id")
    return value


def _merged_pull_requests(items: Any) -> list[dict[str, str]]:
    result = []
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        host, repo = item.get("host"), item.get("repository")
        number, at = item.get("number"), item.get("mergedAt")
        if not isinstance(host, str) or host.lower() != "github.com":
            continue
        if not isinstance(repo, str) or not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?/(?!\.\.?$)[a-z0-9_.-]{1,100}", repo, re.ASCII | re.IGNORECASE
        ):
            continue
        if type(number) is not int or not 0 < number < 2**53:
            continue
        if not isinstance(at, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", at, re.ASCII
        ):
            continue
        try:
            datetime.fromisoformat(at.replace("Z", "+00:00"))
        except ValueError:
            continue
        result.append({"url": f"https://github.com/{repo.lower()}/pull/{number}", "mergedAt": at})
    return result


def _shell_row(row: Any) -> Optional[dict[str, Any]]:
    """껍데기 한 줄 - 계약의 칸만, 꼴이 틀린 줄은 버린다(화면에 지어낸 값이 서지 않게)."""
    if not isinstance(row, dict) or not isinstance(row.get("threadId"), str) or not _MESSAGE_RE.fullmatch(row["threadId"]):
        return None
    out: dict[str, Any] = {"threadId": row["threadId"]}
    for key in _ROW_TEXT_KEYS:
        value = row.get(key)
        out[key] = value if isinstance(value, str) else None
    for key in agent_faces.PROFILE:
        value = row.get(key)
        if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,31}", value):
            out[key] = value
    out["title"] = _clean(out["title"] or "", TITLE_MAX) or DEFAULT_TITLE
    out["pendingRequest"] = row.get("pendingRequest") is True
    out["archived"] = row.get("archived") is True
    out["mergedPullRequests"] = _merged_pull_requests(row.get("mergedPullRequests"))
    return out


def folder_threads(root: str, *, limit: int = 100) -> dict[str, Any]:
    """`GET /api/nabla/threads?workspaceRoot=` - 그 폴더의 스레드 껍데기. `root` 는 Nabla 가 등록부에 적은 폴더 글자 그대로다(계약 - 대소문자를 고치지 않는다).
    답 `{projectId, threads, archivedThreads, truncated}`. 엔진이 모르는 폴더는 빈 두 목록이다."""
    if not isinstance(root, str) or not root.strip() or len(root) > 4096 or safepath.network_path(root):
        raise _invalid("workspaceRoot must be an absolute folder on this computer")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= FOLDER_LIMIT_MAX:
        raise _invalid(f"limit must be 1-{FOLDER_LIMIT_MAX}")
    doc = _call("GET", THREADS_PATH, params={"workspaceRoot": root, "limit": limit}, timeout=FOLDER_READ_TIMEOUT)
    threads, archived = doc.get("threads"), doc.get("archivedThreads")
    if not isinstance(threads, list) or not isinstance(archived, list):
        raise _bad("the folder's threads")
    return {"projectId": _opt_text(doc, "projectId"),
            "threads": [row for row in map(_shell_row, threads) if row is not None],
            "archivedThreads": [row for row in map(_shell_row, archived) if row is not None],
            # 엔진이 목록이 온전하다고 **분명히**(불린 false) 말했을 때만 온전하다 - 없거나 불린이 아니면 잘린 것으로 읽는다(닫힌 쪽, Codex 17회차 P2).
            # 클레임 만료는 잘린 목록에 없는 스레드를 지워졌다고 보지 않는다(people_claims._engine_state)
            "truncated": doc.get("truncated") is not False}


def folder_counts(groups: list[list[str]]) -> list[dict[str, Any]]:
    """프로젝트별 클론의 합집합을 엔진에서 센다. 응답 순서는 요청과 같다."""
    doc = _call("POST", f"{THREADS_PATH}/counts", body={"groups": groups}, timeout=FOLDER_READ_TIMEOUT)
    rows = doc.get("counts")
    if not isinstance(rows, list) or len(rows) != len(groups):
        raise _bad("the folder counts")
    for row in rows:
        if (not isinstance(row, dict) or any(type(row.get(k)) is not int or row[k] < 0 for k in ("total", "working", "waiting"))
                or row["working"] + row["waiting"] > row["total"]
                or (row.get("lastActivityAt") is not None and not isinstance(row["lastActivityAt"], str))):
            raise _bad("the folder counts")
    return rows


def folder_thread(roots: list[str], thread_id: str) -> Optional[dict[str, Any]]:
    """엔진이 프로젝트 소속까지 확인한 한 줄만 받는다. 목록의 페이지 제한과 무관하다."""
    if not roots:
        return None
    path = f"{THREADS_PATH}/{quote(engine_id(thread_id), safe='')}/lookup"
    doc = _call("GET", path, params={"workspaceRoot": roots}, timeout=FOLDER_READ_TIMEOUT)
    if "thread" in doc and doc["thread"] is None:
        return None
    row = _shell_row(doc.get("thread"))
    if row is None or row["threadId"] != thread_id:
        raise _bad("the folder thread")
    return row


def peek(thread_id: str, *, runs: int = 3) -> dict[str, Any]:
    """서랍의 `Latest` - 그 스레드의 마지막 run 몇 개(`finalText` 는 화면이 자른다)와 기다리는 요청. 항목 글은 읽지 않는다(한 항목 · 한 글자)."""
    thread_id = engine_id(thread_id)
    doc = _call("GET", f"{THREADS_PATH}/{quote(thread_id, safe='')}", params={"limit": 1, "maxCharsPerItem": 1, "runLimit": runs})
    if not isinstance(doc.get("thread"), dict) or not isinstance(doc.get("runs"), list):
        raise _bad("the conversation")
    return doc


def messages_page(thread_id: str, *, after: int = -1, limit: int = READ_LIMIT_MAX, max_chars: int = 1) -> dict[str, Any]:
    """그 스레드의 글(사람과 에이전트의 말) 한 쪽 - 자리 `after` 뒤부터 앞에서 뒤로. `peek` 처럼 Nabla 의 기록이 없는 스레드도 읽는다."""
    thread_id = engine_id(thread_id)
    doc = _call("GET", f"{THREADS_PATH}/{quote(thread_id, safe='')}",
                params={"view": "messages", "afterPosition": after, "limit": limit, "maxCharsPerItem": max_chars, "runLimit": 1})
    if not isinstance(doc.get("items"), list):
        raise _bad("the conversation")
    return doc


def messages(thread_id: str, *, after: int, limit: int, runs: int = 3) -> dict[str, Any]:
    """어느 스레드든 그 말(사람 · 에이전트의 글) 한 쪽 - `after` 자리 다음부터이고 -1 은 처음부터다. `peek` 과 같은 답에 `items` · `nextPosition` · `hasMore` 가 찬다."""
    thread_id = engine_id(thread_id)
    doc = _call("GET", f"{THREADS_PATH}/{quote(thread_id, safe='')}",
                params={"afterPosition": after, "limit": limit, "maxCharsPerItem": ITEM_CHARS_MAX, "runLimit": runs})
    if not isinstance(doc.get("thread"), dict) or not all(isinstance(doc.get(key), list) for key in ("runs", "items", "pendingRequests")):
        raise _bad("the conversation")
    return doc


def archive_thread(thread_id: str, *, archived: bool, command: str) -> dict[str, Any]:
    """`POST …/archive {commandId, archived}` - 답 `{threadId, archived, replayed}`. 도는 스레드는 부르는 쪽이 먼저 멈춘다(계약 - 도는 차례에 무엇을 하는지 재지 않았다)."""
    thread_id = engine_id(thread_id)
    if not isinstance(archived, bool):
        raise _invalid("archived must be true or false")
    doc = _call("POST", f"{THREADS_PATH}/{quote(thread_id, safe='')}/archive", body={"commandId": command, "archived": archived})
    if doc.get("threadId") not in (None, thread_id) or not isinstance(doc.get("archived"), bool):
        raise _bad("the archive state")
    return {"threadId": thread_id, "archived": doc["archived"], "replayed": doc.get("replayed") is True}


def stop_thread(thread_id: str, *, command: str, reason: str, run_id: Optional[str] = None) -> dict[str, Any]:
    """기록이 없는 스레드의 Stop(`interrupt` 의 `stop: true` - 도는 차례 · 대기열 · 위임한 일). 답 `{runId, status}`. `run_id` 를 주면 그 차례가 아직
    도는 차례일 때만 멈춘다 - 그사이 다른 차례가 시작했으면 엔진이 409 `thread_not_interruptible` 로 거절한다."""
    thread_id = engine_id(thread_id)
    note = _clean(reason, 500)
    body = {"commandId": command, "stop": True, **({"runId": engine_id(run_id)} if run_id is not None else {}), **({"reason": note} if note else {})}
    doc = _call("POST", f"{THREADS_PATH}/{quote(thread_id, safe='')}/interrupt", body=body)
    return {"runId": _opt_text(doc, "runId", chat_engine._RUN_RE), "status": _opt_text(doc, "status")}


def person_message(thread_id: str, *, text: str, command: str, message_id: str, mode: str = "queue") -> dict[str, Any]:
    """기록이 없는 스레드에 주인의 말 한 줄(`sender: person` - 엔진 도장 `(user, server)`). 답 `{messageId, runId, status, delivery, replayed}`."""
    thread_id = engine_id(thread_id)
    if mode not in SEND_MODES:
        raise _invalid("mode must be auto, queue, steer or restart")
    text = _check_text(text, required=True)
    body = {"commandId": command, "messageId": message_id, "sender": "person", "text": text, "attachments": [], "mode": mode}
    doc = _post_turn(f"{THREADS_PATH}/{quote(thread_id, safe='')}/messages", body)
    return {"messageId": message_id, "runId": _opt_text(doc, "runId", chat_engine._RUN_RE), "status": _opt_text(doc, "status"),
            "delivery": _opt_text(doc, "delivery"), "replayed": doc.get("replayed") is True}


# ── 다른 에이전트가 메시지를 보낼 수 있는 스레드(Nabla network, D759 - 계약 6a 「Threads other agents may message」) ──────────
def open_threads(*, limit: int = FOLDER_LIMIT_MAX, timeout: float = FOLDER_READ_TIMEOUT) -> dict[str, Any]:
    """`GET /api/nabla/threads/open` - 모든 프로젝트의 열린 스레드 껍데기(최근에 움직인 것부터, 보관 · 하위 에이전트 · Task 스레드는 없다). 줄마다 그 스레드의
    `runtimeMode` · `interactionMode` 가 붙는다. 답 `{threads, truncated}` - 꼴이 틀린 줄은 버리고, 엔진이 온전하다고 분명히 말하지 않으면 잘린 것으로 읽는다."""
    doc = _call("GET", f"{THREADS_PATH}/open", params={"limit": limit}, timeout=timeout)
    rows = doc.get("threads")
    if not isinstance(rows, list):
        raise _bad("the open threads")
    out = []
    for raw in rows:
        row = _shell_row(raw)
        if row is not None and raw.get("runtimeMode") in chat_engine.RUNTIME_MODES and raw.get("interactionMode") in INTERACTIONS:
            out.append({**row, "runtimeMode": raw["runtimeMode"], "interactionMode": raw["interactionMode"]})
    return {"threads": out, "truncated": doc.get("truncated") is not False}


def network_message_id(mail_id: str) -> str:
    """메일 하나가 엔진에서 갖는 메시지 id - 메일 id 에서 정해지므로 다시 보내도 같은 메시지다."""
    return derived_uuid(f"network:{mail_id}:message")


def agent_message(thread_id: str, *, text: str, source: dict[str, Any], mail_id: str, reply_to: Optional[str] = None,
                  answer: bool = False) -> dict[str, Any]:
    """다른 에이전트의 말을 그 스레드에 넣는다(`sender: agent` - 엔진 도장 `(agent, mcp)`). 쉬는 스레드는 차례를 시작하고 도는 스레드는 지금 차례에서 읽거나 다음 차례로
    기다린다(`auto` - `engine_thread_send` 와 같다). `source` 는 보낸 스레드 `{threadId}` 이거나 엔진에 스레드가 없는 에이전트의 `{address, name, runtimeMode,
    interactionMode}` 이고, 엔진은 받는 스레드의 권한이 보낸 쪽보다 넓으면 거절한다(`thread_above_sender` - 받는 쪽이 물은 것의 첫 답(`answer`)은 지난다).
    명령 id 가 메일 id 에서 정해져 답을 잃고 다시 보내도 한 번만 들어간다. 답 `{messageId, runId, status, delivery, replayed}`."""
    thread_id = engine_id(thread_id)
    text = _check_text(text, required=True)
    message_id = network_message_id(mail_id)
    body = {"commandId": "nabla:" + hashlib.sha256(f"network:{mail_id}".encode("utf-8")).hexdigest()[:40], "messageId": message_id,
            "sender": "agent", "from": source, "networkMessageId": mail_id, "text": text, "mode": "auto",
            **({"inReplyTo": reply_to} if reply_to else {}), **({"answer": True} if answer else {})}
    doc = _post_turn(f"{THREADS_PATH}/{quote(thread_id, safe='')}/messages", body)
    return {"messageId": message_id, "runId": _opt_text(doc, "runId", chat_engine._RUN_RE), "status": _opt_text(doc, "status"),
            "delivery": _opt_text(doc, "delivery"), "replayed": doc.get("replayed") is True}


RUN_OUTCOMES = ("completed", "failed", "cancelled")
SUMMARY_MAX = 300


def run_message(thread_id: str, *, text: str, outcome: str, summary: str, run_id: str) -> dict[str, Any]:
    """그 대화에서 시작한 run 의 결과를 그 대화에 넣는다(D808, `sender: run` - 엔진 도장 `(agent, server)`). 쉬는 대화는 차례를 시작하고 도는 대화는 다음 차례로 기다린다. 사람의
    대화에는 `summary` 한 줄로 서고 `text` 는 에이전트가 읽는다. 명령 id 가 run id 에서 정해져 답을 잃고 다시 보내도 한 번만 들어간다.
    답 `{messageId, runId, status, delivery, replayed}`."""
    thread_id = engine_id(thread_id)
    if outcome not in RUN_OUTCOMES:
        raise _invalid("outcome must be completed, failed or cancelled")
    summary = _clean(" ".join(summary.split()), SUMMARY_MAX) or "A run finished"
    message_id = derived_uuid(f"run:{thread_id}:{run_id}:message")
    body = {"commandId": "nabla:" + hashlib.sha256(f"run:{thread_id}:{run_id}".encode("utf-8")).hexdigest()[:40], "messageId": message_id, "sender": "run",
            "text": _check_text(text, required=True), "notice": {"outcome": outcome, "summary": summary}}
    doc = _post_turn(f"{THREADS_PATH}/{quote(thread_id, safe='')}/messages", body)
    return {"messageId": message_id, "runId": _opt_text(doc, "runId", chat_engine._RUN_RE), "status": _opt_text(doc, "status"),
            "delivery": _opt_text(doc, "delivery"), "replayed": doc.get("replayed") is True}


def agent_opening(*, text: str, source: dict[str, Any], mail_id: str) -> dict[str, Any]:
    """다른 에이전트가 여는 스레드의 첫 말(`person_thread` 의 `opening`) - `source` 는 `agent_message` 의 `{address, name, runtimeMode, interactionMode}` 다. 새
    worktree 의 첫 차례는 체크아웃이 선 뒤에 돌아야 하므로 만들기에 함께 싣는다. 따로 보낸 말은 그 전에 원래 폴더에서 돈다."""
    return {"messageId": network_message_id(mail_id), "from": source, "networkMessageId": mail_id, "words": _check_text(text, required=True)}


def person_thread(*, thread_id: str, command: str, message_id: Optional[str], target: Target, workspace: dict[str, Any], title: str,
                  runtime_mode: str, interaction_mode: str, text: Optional[str], project_title: Optional[str] = None,
                  model: Optional[str] = None, effort: Optional[str] = None, opening: Optional[dict[str, Any]] = None,
                  keep_title: bool = False) -> dict[str, Any]:
    """주인이 Workspace 에서 연 새 세션(`POST /api/nabla/threads`, `sender: person`) - Nabla 의 기록을 남기지 않는다. Chat 의 composer 로 연 스레드처럼 사람의
    것이고, 비용 문은 판정표 그대로 판다(사람이 만든 스레드 · 사람의 말). `workspace` 는 `check_workspace` 의 꼴이다. 연결한 비서가 여는 스레드(D761)도 이
    길이다 - 주인의 스레드로 서고, 첫 말(`opening`)만 그 비서의 말이다. 제목은 엔진이 첫 말로 새로 짓는다(`keep_title` 이면 준 제목 그대로다)."""
    if runtime_mode not in chat_engine.RUNTIME_MODES or interaction_mode not in INTERACTIONS:
        raise _invalid("runtimeMode or interactionMode is not one the chat engine knows")
    text = _check_text(text, required=False)
    if text is not None and not text.strip():
        text = None
    title = _clean((title or "").replace("\n", " "), TITLE_MAX) or DEFAULT_TITLE
    first = opening or ({"messageId": message_id, "text": text, "attachments": []} if text is not None and message_id else None)
    resolved_project_title = _project_title_for(workspace, project_title)
    # 구 엔진이 모르는 검증 필드를 버리고 실행할 수 없도록 대상 자체를 구분한다.
    bound = {"destination": target.body, "rosterId": target.agent_id or target.roster_agent, "accountVersion": target.account_version}
    body = {"commandId": command, "threadId": thread_id, "sender": "person", "target": bound,
            "workspace": _workspace_body(workspace), "workspaceStrategy": workspace.get("strategy") or "root", "title": title,
            "generateTitle": first is not None and not keep_title, "runtimeMode": runtime_mode, "interactionMode": interaction_mode,
            "model": model, "effort": effort, "message": first,
            **({"projectTitle": resolved_project_title} if resolved_project_title else {})}
    try:
        return _created(_post_turn(THREADS_PATH, body, timeout=CREATE_TIMEOUT), thread_id)
    except EngineError as exc:
        raise _private(exc, home=target.body.get("homePath"), workspace=workspace.get("path")) from None


# ── 대화에 묻힌 계획 · 질문 카드(D912, 계약 6a 「Waiting plan and question cards」) ──────────
def _open_card_text(value: Any, limit: int) -> str:
    """엔진이 넘긴 카드의 글(제목 · 이름 · 질문) - 보이지 않는 글자를 걷고, 자르기 전에 비밀 꼴을 가린다."""
    if not isinstance(value, str):
        return ""
    stripped, _ = text_clean.strip(value)
    collapsed = " ".join(stripped.split())
    if not collapsed:
        return ""
    return chat_engine.redact_secrets(collapsed)[:limit].rstrip()


def _open_card_row(row: Any) -> Optional[dict[str, Any]]:
    if not isinstance(row, dict):
        return None
    item_id, thread_id, tool, shown_at = row.get("itemId"), row.get("threadId"), row.get("tool"), row.get("shownAt")
    if (not isinstance(item_id, str) or not _MESSAGE_RE.fullmatch(item_id)
            or not isinstance(thread_id, str) or not _MESSAGE_RE.fullmatch(thread_id)
            or not isinstance(tool, str) or not _OPEN_CARD_TOOL_RE.fullmatch(tool) or not isinstance(shown_at, str) or not shown_at.strip()):
        return None
    instance_id = row.get("instanceId")
    clean_instance = instance_id if isinstance(instance_id, str) and chat_engine._INSTANCE_RE.fullmatch(instance_id) else None
    raw_names = row.get("names")
    names = [cleaned for raw in (raw_names if isinstance(raw_names, list) else [])[:OPEN_CARD_NAMES_MAX]
             if (cleaned := _open_card_text(raw, OPEN_CARD_NAME_CHARS))]
    raw_count = row.get("count")
    count = raw_count if type(raw_count) is int and raw_count >= 0 else len(names)
    question = _open_card_text(row.get("question"), OPEN_CARD_QUESTION_CHARS) if tool == "nabla_build_ask" else ""
    return {
        "itemId": item_id,
        "threadId": thread_id,
        "threadTitle": _open_card_text(row.get("threadTitle"), TITLE_MAX),
        "instanceId": clean_instance,
        "tool": tool,
        "names": names,
        "count": count,
        "question": question or None,
        "shownAt": shown_at.strip()[:64],
        "wroteAfter": row.get("wroteAfter") is True,
    }


def open_cards() -> list[dict[str, Any]]:
    """`GET /api/nabla/open-cards` - 5분 넘게 답을 받지 못한 Chat 의 계획 · 질문 카드와 보낸 이(`sender`). 엔진이 꺼졌거나 옛 판(404)이면 빈 목록이 아니라 오류를 던진다."""
    try:
        doc = _call("GET", OPEN_CARDS_PATH)
    except EngineError as exc:
        if exc.status in (404, 405, 501):
            raise EngineError(503, "engine_outdated", "Chat needs an update to list waiting cards.") from None
        raise
    rows = doc.get("cards")
    if not isinstance(rows, list):
        raise _bad("the waiting cards")
    cards = [card for row in rows if (card := _open_card_row(row)) is not None]
    if not cards:
        return []
    from backend import inbox_senders

    senders = inbox_senders.Senders()
    for card in cards:
        if card["tool"] in _OPEN_CARDS_BY_ID:
            card["names"] = [senders.called(name) for name in card["names"]]
        card["sender"] = senders.for_instance(card["instanceId"])
    return cards


def dismiss_open_card(item_id: Any) -> dict[str, Any]:
    """`POST /api/nabla/open-cards/dismiss` - Inbox 에서만 카드를 내린다(에이전트를 깨우지 않는다)."""
    if not isinstance(item_id, str) or not _MESSAGE_RE.fullmatch(item_id):
        raise _invalid("itemId must be the card item id")
    try:
        doc = _call("POST", OPEN_CARDS_DISMISS_PATH, body={"itemId": item_id})
    except EngineError as exc:
        if exc.status in (404, 405, 501):
            raise EngineError(503, "engine_outdated", "Chat needs an update to dismiss waiting cards.") from None
        raise
    return {"ok": True, "dismissed": doc.get("dismissed") is True}
