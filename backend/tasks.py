"""서버 쪽 Task — 바깥 대화 서비스가 Nabla 에 맡긴 일 한 건과, 그것을 부른 쪽 하나(Connection)의 범위(hub02-task-core).

상태의 정본은 run 이다(메모리 핸들 → run.json). Task 는 그것을 따라 적는 요약 캐시이자 승인 기록이다 — run.json 은 불변이라
(불변식 5) 상태가 바뀌는 이 기록을 거기 두지 않는다. 저장은 데이터 뿌리의 런타임 폴더 `inbox/` 다:

    inbox/connections/<id>.json   연결 — 맡길 수 있는 에이전트·팀, 이름 붙인 작업 폴더 뿌리, 권한 상한, 자동 수락 규칙, 철회
    inbox/tasks/<task_id>.json    Task — 맡을 쪽·지시·폴더(별칭 꼴 + 이 PC 의 절대 경로)·권한·출처, 승인, run 들, 결과 요약

작업 폴더는 별칭으로 오간다 — `<뿌리 이름>` 또는 `<뿌리 이름>/<상대 경로>`. 로컬 절대 경로는 실행에 쓰려고 Task 파일에만 있고
클라우드 모델(MCP 응답)과 나중의 호스티드 행에는 별칭만 나간다(D155 가 로컬 경로를 호스티드로 보내지 않는 것과 같은 뜻).

규칙(마스터 플랜 §3.7):

- 바깥(MCP 연결)에서 온 Task 와 후속은 연결·대상·폴더·권한 검사 뒤 **사람의 시작 승인을 기다린다**(D551 - D165 의 즉시 시작을 바꿨다). `start_approval: true`
  로 `requested` / `pending` 에 남고, 사람이 Nabla 앱의 승인 창에서 실행 조건(에이전트 · 모델 · 강도 · 권한)을 보고 브라우저 세션으로 승인해야만 run 이 생긴다.
  거절하면 `rejected`, 24시간 안에 결정하지 않으면 읽을 때 `withdrawn`(`approval.reason: expired`)으로 닫히고, 연결마다 기다리는 Task 는 5건까지다.
  사람이 앱 안에서 누른 위임(보고에서의 위임)은 그 누름이 승인이라 기다리지 않는다. 시험은 이 문을 기본으로 끄고 재는 시험만 켠다(`START_APPROVAL`).
  **실행 요청(run request, D472).** personal 연결이 `request_team_run` 으로 낸 요청(`source.kind: "run_request"`)은 비서가 제 대화에서 사람의 답을 받은
  때에만 곧바로 시작한다(D763). 답이 없는 요청은 승인 정책과 상관없이 `requested` / `pending` 으로 남아 사람이 Inbox 에서 브라우저 세션으로 승인해야만
  run 이 생긴다(전역 토큰 · tailnet 신원은 이 승인을 못 한다). 승인은 요청 때의 팀 판(`team_version`)에 붙고 run 을 만드는 바로 그 자리에서 판이 그대로인지 다시 잰다. 24시간 안에 승인하지
  않으면 읽을 때 닫히고(`approval.reason: expired`), 연결마다 기다리는 요청은 3건까지다.
  채팅 엔진의 에이전트도 같은 실행 요청을 낸다(D655, 계약 4.6) - 엔진 연결(능력 `chat_engine`)이 사람이 그 연결에 허락한 팀(`allow.teams`)를 청하고,
  요청자(엔진 스레드 · 에이전트)를 `requester` 칸에 싣는다(`engine_requester`). 그 밖의 규칙(승인 · 판 · 만료 · 상한 · 비용 문)은 위와 한 벌이다.
- 멱등 키는 연결 + `request_id` 다. 같은 키의 재시도는 run 을 더 만들지 않는다 — 지문이 같으면 원래 Task, 다르면 409.
- 승인은 그때의 지문에 붙는다. `full` · Del · 게이트 승인은 어떤 연결로도 안 된다.
- 로컬 API 는 토큰·세션 인증을 요구한다(D159). 연결 id 자체는 인증 경계가 아니라 범위와 기록의 이름이다.

run 을 띄우는 쪽은 주입받는다(`RunPort` — 서버는 `tasks_api` 가 `runs_api.Launchers` 로 만든다). 이 모듈은 FastAPI 를 모른다.
에이전트 하나에게 맡긴 Task 의 실행 자리는 요청 때 정한다(D651 3단계 - `runner` 칸, `backend/task_threads.py`): 엔진이 그 담당을 돌릴 수 있으면 엔진 스레드(Task 가족 하나에
스레드 하나 - 후속은 같은 스레드의 다음 메시지, 재시도는 같은 지시를 다시 보낸다), 아니면 Nabla 실행기의 노드 하나 run 이다. 자리는 시작 조건에 들고 조용히 바뀌지 않는다.
오류는 `TaskError` 의 하위(상태 코드를 든다)이고 문장은 영어이며 요청의 값 · 경로를 되비추지 않는다.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import weakref
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional, Protocol

from backend import atomic_io, connection_reach, filelock, pa_confirmation, pa_questions, read_scope, safepath, spend_gate, task_files, team_compat, storage
# 연구 연결의 봉투는 연결을 읽을 때마다 지난다 - 연결 능력 표만 부르는 코어 모듈이다(D663)
from backend import research_connection
from backend.textcut import cut_at_token

SCHEMA = 1
INBOX = "inbox"
_log = logging.getLogger("nabla.tasks")
_KNOWN_CONN_CAP = 4096
_KNOWN_CONN_LOCK = threading.Lock()
_KNOWN_CONN_OWNERS: OrderedDict[tuple[Path, str], tuple[Optional[str], Optional[str]]] = OrderedDict()


def _note_connection_owner(doc: Any) -> Any:
    if isinstance(doc, dict) and isinstance(doc.get("id"), str):
        key = (storage.root(), doc["id"])
        seat_of = doc.get("seat_of") if isinstance(doc.get("seat_of"), str) else None
        tenant = doc.get("tenant") if isinstance(doc.get("tenant"), str) else None
        with _KNOWN_CONN_LOCK:
            _KNOWN_CONN_OWNERS[key] = (seat_of, tenant)
            _KNOWN_CONN_OWNERS.move_to_end(key)
            while len(_KNOWN_CONN_OWNERS) > _KNOWN_CONN_CAP:
                _KNOWN_CONN_OWNERS.popitem(last=False)
    return doc


def _forget_connection_owner(conn_id: Any) -> None:
    if isinstance(conn_id, str):
        with _KNOWN_CONN_LOCK:
            _KNOWN_CONN_OWNERS.pop((storage.root(), conn_id), None)


def known_connection_owner(conn_id: Any) -> Optional[tuple[Optional[str], Optional[str]]]:
    """이 프로세스가 읽거나 쓴 적 있는 연결의 `(seat_of, tenant)` — 일시 파일 잠금 시 테넌트 귀속 판정에 쓴다. 모르면 None."""
    if not isinstance(conn_id, str):
        return None
    with _KNOWN_CONN_LOCK:
        return _KNOWN_CONN_OWNERS.get((storage.root(), conn_id))

KINDS = ("local", "service", "personal")
TRANSPORTS = ("stdio", "tunnel", "relay")   # `tunnel` · `relay` 는 구현 없는 자리 표시 값이다(검사 · 표시용 이름표일 뿐 값으로 갈라지는 코드가 없다) - 원격 길은 D553 게이트웨이가 맡는다
# 위임이 받는 권한 — `full` 은 어떤 연결도 받지 못한다(개인 MCP·훅이 승인 없이 도는 조합이다)
# 요청과 보통의 연결의 어휘다(D400 · D405) - 연구 연결의 봉투가 쥔 `research`(D424)는 일부러 여기 없다: 상한을 읽는 곳은 `connection_limit` 이고 견주는 것은
# `permissions.breadth` 다. `_RANK` 는 보고의 후속 권한 비교(`reports`)만 쓴다 - 새 비교를 이 표로 짓지 마라
PERMISSIONS = ("plan", "edits")
_RANK = {"plan": 0, "edits": 1}
# 연결의 기억 도구를 고르는 값(`nabla connections add|set --memory`, D175) - 두 능력(`memory_read` · `memory_write`)이 어떻게 켜지는지는 `memory_capabilities` 한 곳이 말한다
MEMORY_MODES = ("none", "read", "write")

# Task 상태 — 앞의 셋은 Task 의 것, 뒤의 다섯은 run 을 따라 적는다
STATUSES = ("requested", "rejected", "withdrawn", "running", "waiting", "completed", "failed", "stopped")
TERMINAL = ("completed", "failed", "stopped")          # run 이 끝났다 — 후속을 받는다
LIVE = ("running", "waiting")
APPROVAL_STATES = ("pending", "approved", "auto", "rejected", "withdrawn")
VERIFICATION = "not_independently_verified"

# 실행 요청(run request, D472) - personal 연결이 저장한 팀의 실행을 사람에게 청하는 Task. 새 상태 값은 더하지 않는다(`STATUSES` · `APPROVAL_STATES` 그대로) -
# 사람이 아닌 이유로 닫히는 것은 `approval.reason` 칸에 이름을 얹는다(D108 이 새 상태를 이름이 아니라 부가 필드로 얹은 것과 같은 결)
RUN_REQUEST = "run_request"                  # `source.kind`
AGENT_SESSION = "agent_session"              # `source.kind` — Nabla 가 띄운 에이전트 세션의 위임 제안(사람 승인 대기)
AGENT_SESSION_CONNECTION = "agent-session"
SOURCE_KINDS = ("chat", "report", RUN_REQUEST, "remote_mcp", AGENT_SESSION)    # 목록의 출처 거름
RUN_REQUEST_TTL = 24 * 60 * 60               # 초 - 승인 없이 이만큼 지나면 읽을 때 `withdrawn`(reason `expired`)으로 닫힌다
RUN_REQUESTS_PENDING_MAX = 3                 # 연결마다 동시에 기다릴 수 있는 요청 - 넘으면 429
REASON_EXPIRED = "expired"
REASON_TEAM_CHANGED = "team_changed"
REASON_CONDITIONS_CHANGED = "conditions_changed"
REASON_NOT_STARTED = "not_started"           # 사람이 비서의 대화에서 허락했는데 시작이 거절됐다(D763) - 까닭은 비서가 그 답에서 읽는다
APPROVAL_REASONS = (REASON_EXPIRED, REASON_TEAM_CHANGED, REASON_CONDITIONS_CHANGED, REASON_NOT_STARTED)
# 사람 승인 문의 거절 문장 - 같은 문장을 라우트(`tasks_api`)와 서비스가 쓴다. 값(연결 · 팀 id)을 싣지 않는다
RUN_REQUEST_SESSION_ONLY = ("A team run request from a personal connection can be approved only from a browser session in the "
                            "Nabla web app — an API token or tailnet identity cannot approve it")
RUN_REQUEST_EXPIRED = "This run request expired. Ask the agent to request it again"
RUN_REQUEST_TEAM_CHANGED = "This team changed after the run was requested. Ask the agent to request it again"
# 채팅 엔진의 실행 요청(D655) - 엔진의 에이전트가 사람이 엔진 연결에 허락한 팀(`allow.teams`)의 실행을 청한다. 같은 Task(`source.kind: run_request`)이고
# 요청한 쪽(엔진 스레드 · 에이전트)을 `requester` 칸에 싣는다(옛 Task 에는 칸이 없다 - `.get` 폴백). 승인은 D472 그대로 브라우저 세션만이다
ENGINE_REQUESTER = "engine"                  # `requester.kind`
ENGINE_PERMISSIONS = ("plan", "research", "edits")    # 엔진이 청할 수 있는 run 권한 - `full` 은 어떤 연결로도 안 된다(D200)
RUN_REQUEST_ENGINE_SESSION_ONLY = ("A team run request from the chat engine can be approved only from a browser session in the "
                                   "Nabla web app — an API token or tailnet identity cannot approve it")
# 위임 Task 의 재시도(TB5, D627) - 사람이 브라우저 세션에서 누른다. 끝난 run 중 실패 · 멈춤만 잇는다. 종량 대상은 새 비용 승인 길이 아직 없다(Inbox 의 비용 승인은 시작 전 Task 만 받는다)
RETRYABLE = ("failed", "stopped")
RETRY_SESSION_ONLY = ("A task can be retried only from a browser session in the Nabla web app "
                      "— an API token or tailnet identity cannot retry it")
RETRY_NOT_FINISHED = "Only a failed or stopped task can be retried"
RETRY_COMPLETED = "This task finished. Ask for a follow-up to continue it"
RETRY_PAID = ("This task uses a paid API, and retrying it would need a new cost approval, which Nabla can't ask for yet. "
              "Ask the agent for a follow-up instead - it waits for your cost approval in Inbox")
RETRY_NO_RUN = "This task has no run to retry"
# personal 연결의 에이전트가 직접 쓴 초안 팀(D472)은 어느 길로 시작하든 - 실행 요청의 승인이든 보고에서의 위임이든 - 사람의 동작이 브라우저 세션이어야 한다
AGENT_TEAM_SESSION_ONLY = ("A team that a personal agent wrote itself can be started only from a browser session in the Nabla web app "
                           "— an API token or tailnet identity cannot start it")
AGENT_TEAM_NO_FOLLOW_UP = ("A team that a personal agent wrote itself cannot be continued with a follow-up — a person starts each run. "
                           "Start it again from the report")
RUN_REQUESTS_FULL = (f"This connection already has {RUN_REQUESTS_PENDING_MAX} run requests waiting for a person. "
                     "Wait for them to be approved, rejected or to expire, then ask again")
# 요청이 말한 작업 폴더와 팀 초안의 `policy.workspace` 가 어긋나면 시작이 거절된다(`workspace.check_run_workspace`). 그 거절이 사람이 승인을 누르는 순간에야
# 나면 승인 카드가 막다른 길이 되므로 요청할 때 같은 두 규칙을 잰다(`check_workspace_policy`). 에이전트가 읽고 스스로 고치게 값을 싣지 않는 문장이다
RUN_REQUEST_WORKSPACE_NOT_USED = ("This team draft does not use a workspace (its policy.workspace is none). Ask without a workspace, "
                                  "or set policy.workspace to optional or required in the draft and save it again")
RUN_REQUEST_WORKSPACE_NEEDED = ("This team draft needs a workspace (its policy.workspace is required). Ask again with one of the "
                                "workspace names your owner enabled for this connection")
#: 바깥(MCP 연결)에서 맡긴 Task 의 시작 승인(D551) - 제품에서는 늘 켜져 있다. 끄는 설정 · 환경 변수는 없다. 시험만 바꿔 끼운다(`tests/conftest.py` 의
#: 봉인 - 재는 시험은 마커 `start_approval`). 승인 뒤 시작 배관을 재는 기존 시험은 꺼진 문으로 돈다(비용 문 `COST_DOOR` 와 같은 모양)
START_APPROVAL = True
START_APPROVAL_TTL = 24 * 60 * 60           # 초 - 결정 없이 이만큼 지나면 읽을 때 `withdrawn`(reason `expired`)으로 닫힌다
START_APPROVALS_PENDING_MAX = 5             # 연결마다 동시에 사람을 기다릴 수 있는 Task - 넘으면 429(승인 창이 스팸으로 덮이지 않게)
START_APPROVAL_SESSION_ONLY = ("A task that an MCP connection asked for can be approved only from a browser session in the Nabla web app "
                               "— an API token or tailnet identity cannot approve it")
START_APPROVAL_EXPIRED = "This task expired before a person approved it. Ask for it again with a new request_id"
START_CONDITIONS_CHANGED = "The settings of this task changed after it was requested, so it did not start. Ask for it again with a new request_id"
START_APPROVALS_FULL = (f"This connection already has {START_APPROVALS_PENDING_MAX} tasks waiting for a person to approve them. "
                        "Wait until they are approved, rejected or expire, then ask again")
#: 묻지 않고 시작하는 일("Don't ask", D763)도 같은 수까지만 벌여 둔다 - 사람이 하나씩 보지 않으므로 끝나지 않은 것을 센다(`_insert_unasked`)
UNASKED_TASKS_FULL = (f"This connection already has {START_APPROVALS_PENDING_MAX} unfinished tasks that it started without a question. "
                      "Wait for one to finish, then ask again")
UNASKED_RUNS_FULL = (f"This connection already has {RUN_REQUESTS_PENDING_MAX} unfinished team runs that it started without a question. "
                     "Wait for one to finish, then ask again")
ROLE_PROMPT_VIEW_CHARS = 2_000        # 승인 카드가 보이는 노드 역할 지시의 상한 - 사람이 승인하며 읽는 글이다
TEAM_NAME_VIEW_CHARS = 120            # 승인 카드가 보이는 팀 이름의 상한 - 바깥 에이전트가 지은 이름이다

# 글 상한(마스터 플랜 §3.5) — 넘치면 400. 결과 요약은 run 의 최종 출력 앞부분이다
TASK_CHARS = 16_000
CONTEXT_CHARS = 16_000
CRITERIA_MAX = 20
CRITERION_CHARS = 1_000
MESSAGE_CHARS = 16_000
COMMENT_CHARS = 2_000
REF_CHARS = 512
SUMMARY_CHARS = 16_000
PREVIOUS_QUERY_CHARS = 16_000
ROOT_CHARS = 1_024
LIST_MAX = 50              # 연결의 에이전트·팀 목록
ROOTS_MAX = 20
RULES_MAX = 20
TASK_LIST_DEFAULT = 50
TASK_LIST_MAX = 200

_CONN_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_TASK_ID = re.compile(r"^task_[0-9a-f]{32}$")
_SERVICE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_AGENT_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")    # 로스터 id 규칙(`roster._ID_RE`)과 같다
# 작업 폴더 뿌리의 별칭 — 클라우드 모델 · 호스티드 행에는 이 이름만 나간다(로컬 절대 경로는 이 PC 에만, D155 와 같은 뜻)
_ROOT_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
REF_SEGMENTS_MAX = 32
_WS_HINT = "workspace must be a workspace name enabled for this connection, or name/folder inside it"

_EMPTY_RESULT: dict[str, Any] = {"summary": "", "summary_truncated": False, "run_status": None, "outcome": {},
                                 "mock_run": None, "verification": VERIFICATION}
# 같은 요청의 재시도인데 그 사이 별칭이 다른 폴더로 풀리게 됐다 — 재시도 응답의 `note`(경로를 싣지 않는다)
WORKSPACE_MOVED_NOTE = ("This task's workspace name now points to a different folder than when the task was requested, "
                        "so it cannot be approved or continued there. Ask for a new task to work in the new folder")


class TaskError(Exception):
    """위임 판정의 실패 — `status` 가 HTTP 상태 코드다. 문장은 사람이 읽는 영어이고 요청의 값을 싣지 않는다. `extra` 는 문장 곁에 함께 가는 칸이다(D870 - `code` · `computer` …, `api_refusals.http`)."""
    status = 400
    extra: dict[str, Any] = {}

    @property
    def detail(self) -> str:
        """화면 · 비서 · 다른 도구에 그대로 내는 그 문장."""
        return str(self)


class Invalid(TaskError):
    status = 400


class Forbidden(TaskError):
    """연결의 범위 밖(허락 밖 에이전트·뿌리 밖 폴더·권한 상한 초과·철회된 연결·`full`·Del)."""
    status = 403


class SessionOnly(Forbidden):
    """세션만 켤 수 있는 능력(`SESSION_ONLY_CAPABILITIES`)을 브라우저 세션에서 오지 않은 저장이 켜려 했다 — 아무것도 쓰지 않았다.
    연결 저장 라우트(`tasks_api.put_connection`)가 `needs: "session"` 403 으로 옮긴다. 문장은 켜려던 능력의 것이다(`SESSION_ONLY_HINTS`)."""


class NotFound(TaskError):
    status = 404


class Conflict(TaskError):
    """같은 멱등 키의 다른 요청 · 승인 대기가 아닌 Task 의 승인 · 철회된 연결의 재사용."""
    status = 409


class ConnectionChanged(Conflict):
    """연결을 읽은 뒤 쓰기 전에 다른 저장이 끼었다(`put_connection(expect=…)`, D656) - 아무것도 쓰지 않았다. `edit_connection` 이 다시 읽어 다시 고친다."""


class StaleManagerRevision(Conflict):
    """관리 책임 전용 CAS 버전(`manager_revision`)이 어긋났다 — 실행 진행률 변화와 무관하게 관리자 동시 변경 충돌만 잡는다."""

    def __init__(self, current: Optional[str]):
        super().__init__(MANAGER_STALE)
        self.current = current


MANAGER_KINDS = ("personal_agent", "agent")
ASSIGNMENT_ROLES = ("manager", "assignee")
ASSIGNMENT_ACTIONS = ("assigned", "reassigned", "unassigned")
MANAGER_REASON_CHARS = 500
_MANAGER_REVISION = re.compile(r"^[0-9a-f]{16}$")
MANAGER_STALE = "This task's manager changed since you opened it. Reload it and try again."
MANAGER_RUNNING = "This task is running. Wait for the current run to finish before changing its manager"
# 담당 인계(D609)가 만든 자식의 request_id 머리 - 사슬이 "이 Task 는 넘겨졌다" 를 `handed_off_to` 가 없던 옛 기록에서도 읽는 표지다(D741 · 감사 B04)
HANDOFF_REQUEST_PREFIX = "handoff-"
# 이미 다른 담당에게 넘긴 Task 를 다시 넘기거나 잇지 않는다 - 한 사슬에 시작 승인을 기다리는 담당이 둘 남는다(D741 · 감사 B04). 사슬의 지금 Task 를 쓴다
ALREADY_HANDED_OFF = "This task was already handed to another agent. Hand off its newest task instead"
HANDED_OFF_NO_FOLLOW_UP = "This task was handed to another agent. Follow up on its newest task instead"


class TooManyRequests(TaskError):
    """연결마다 기다릴 수 있는 실행 요청의 수를 넘었다(429) - 사람이 기다리는 요청을 처리해야 새 요청을 받는다."""
    status = 429


class CostError(TaskError):
    """종량 비용 문의 거절(Nebula N1 design §6.4) - 닫힌 `code`(`cost_bound_unavailable` · `daily_cap_reached` · `estimate_grew` · `approval_replaced`)와 승인 카드가 보이는 칸을
    `payload` 로 든다. 서버의 예외 처리기가 `{detail, code, …}` 로 옮긴다 - 사유가 먼저이고 HTTP 상태는 그다음이다(CLI PRD §4.9). 문장은 영어이고 요청의 값 · 경로를 싣지 않는다."""

    def __init__(self, status: int, code: str, message: str, /, **payload: Any):
        super().__init__(message)
        self.status, self.code, self.payload = int(status), code, payload

    def body(self) -> dict[str, Any]:
        return {"detail": str(self), "code": self.code, **self.payload}


#: Task 의 비용 문 - 이 모듈의 Task 시작 길(`_submit` · `follow_up` · `request_run` · `delegate_from_report`)이 부른다. `None` 이면 문이 걸리지 않은 것이다
#: (`spend_gate.readiness()` 의 `tasks` 칸이 거짓이 된다). 시험이 바꿔 끼운다.
COST_DOOR: Any = spend_gate


class StartRefused(TaskError):
    """run 시작이 거절됐다 — 실행 배관의 상태 코드(400 · 409 · 429 …)와 문장을 그대로 든다."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = int(status)


class RunPort(Protocol):
    """run 을 띄우고 읽는 쪽 — 서버는 `tasks_api.ServerRuns`(같은 프로세스의 `RunManager`)다."""

    async def start_agent(self, *, agent_id: str, query: str, workspace: Optional[str], permission: str,
                          resume_token: Optional[str], origin: dict[str, Any],
                          execution: Optional[dict[str, Any]] = None) -> str: ...

    async def start_team(self, *, team_id: str, query: str, workspace: Optional[str], permission: str,
                         origin: dict[str, Any], max_permission: str, expected_version: Optional[str] = None, sealed: Any = None) -> str:
        """`max_permission` 은 이 시작을 허락한 연결의 권한 상한이다 — 시작하는 쪽이 준비된 노드에 다시 잰다(`cap_team_nodes`).

        실행 요청(D472)의 시작은 키워드 `expected_version`(승인한 팀의 판 - `repository_edit.version_of`)을 더 받는다 - **값이 있을 때만** 넘기므로 이 키워드를
        모르는 구현(시험의 가짜)도 다른 Task 에는 그대로 맞는다. 시작하는 쪽이 run 이 쓸 팀 문서를 읽은 바로 그 객체의 판을 재서 다르면 `StartRefused(409)` 로
        run 을 만들지 않는다."""
        ...

    async def resume(self, *, run_id: str, origin: dict[str, Any]) -> str:
        """위임 Task 의 재시도(TB5, D627) - 끝난 run 을 체크포인트에서 이은 새 run 의 id. `origin` 은 그 Task 의 출처 그대로다. 이것이 없는 구현(시험의 가짜)이면
        `TaskService.retry` 가 503 으로 거절한다."""
        ...

    def stop(self, run_id: str) -> bool:
        """이벤트 루프 스레드에서 부른다. 정지를 걸었으면 True, 이미 끝났거나 모르는 run 이면 False."""
        ...

    def view(self, run_id: str) -> Optional[dict[str, Any]]:
        """도는 run 은 `{"live": True, "waiting": bool}`, 끝난 run 은 run.json(또는 메모리 결과), 모르면 None. 스레드에서 불러도 된다."""
        ...

    def engine_view(self, entry: dict[str, Any]) -> Optional[dict[str, Any]]:
        """엔진 스레드에서 도는 Task 의 run 줄 하나(D651 3단계, `{engine: {...}}`)의 지금 모습(`task_threads.seen` 의 꼴), 모르면 None. 서버는 감시자의 표를 먼저 본다.
        이것이 없는 구현(시험의 가짜)이면 `refresh_task` 가 엔진에 바로 묻는다. 스레드에서 불러도 된다."""
        ...


# ── 경로 · 공통 ──────────────────────────────────────────────────────
def inbox_dir() -> Path:
    return storage.root() / INBOX


def connections_dir() -> Path:
    return inbox_dir() / "connections"


def tasks_dir() -> Path:
    return inbox_dir() / "tasks"


def _lock():
    """`inbox/` 한 벌의 잠금 — 읽고-고치고-쓰기가 짧아 Task · 연결이 같이 쓴다(sessions · platform_api 와 같은 꼴)."""
    return filelock.exclusive(inbox_dir() / ".lock")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_stamp(value: Any) -> Optional[datetime]:
    """`_now()` 꼴의 시각 글 → 시각(UTC). 글이 아니거나 읽을 수 없으면 None."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def _stamp_after(seconds: int) -> str:
    """지금(`_now()`)에서 `seconds` 초 뒤의 시각 글 - 시험이 `_now` 를 고정하면 이것도 그 시계를 따른다."""
    base = _parse_stamp(_now()) or datetime.now(timezone.utc)
    return (base + timedelta(seconds=seconds)).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _read_obj(path: Optional[Path]) -> Optional[dict[str, Any]]:
    if path is None or not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # 옛 `squad` 이름으로 저장된 문서(연결 · Task · 담당 업무 · 소유 기록)는 읽을 때 `team` 이름으로 바꿔 돌려준다 - 파일은 그대로고 다음에 쓸 때 새 이름이 된다(D501)
    return team_compat.upgrade_by_folder(path, doc) if isinstance(doc, dict) else None


def _read_obj_checked(path: Optional[Path]) -> tuple[Optional[dict[str, Any]], bool]:
    """`(읽은 문서 또는 None, 일시적 OSError 로 읽지 못했는가)`. 단 한 번의 `read_text` 로 부재 · 손상 JSON 과 파일 잠금 · 권한 오류를 가른다."""
    if path is None:
        return None, False
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, False
    except UnicodeDecodeError:
        return None, False
    except OSError as exc:
        try:
            if isinstance(exc, IsADirectoryError) or path.is_dir():
                return None, False
        except OSError:
            pass
        return None, True
    try:
        doc = json.loads(text)
    except ValueError:
        return None, False
    return (team_compat.upgrade_by_folder(path, doc) if isinstance(doc, dict) else None), False


def _text(value: Any, limit: int, *, what: str, required: bool = True) -> str:
    """사람·모델이 쓴 글 한 칸 — 문자열이고 상한 안이어야 한다. 비어도 되는 칸은 빈 글이 기본이다."""
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise Invalid(f"{what} must be text")
    if required and not value.strip():
        raise Invalid(f"{what} must not be empty")
    if len(value) > limit:
        raise Invalid(f"{what} is longer than {limit:,} characters")
    return value


# ── 연결(Connection) ─────────────────────────────────────────────────
_CONN_FIELDS = ("kind", "service", "transport", "can", "allow", "auto_accept", "tenant", "seat_of", "seat_app")
_CONN_REQUEST = ("create_only",)  # 저장하지 않는 쓰기 조건은 같은 잠금 안에서 판정한다
_CONN_STORED = ("schema", "id", "created_at", "updated_at", "revoked_at", "seat_consented", "assistant_access", "assistant_access_revision")   # GET 으로 받은 문서를 그대로 PUT 해도 된다
_CONN_FIELDS_HINT = "Connection fields are kind, service, transport, can, allow, auto_accept, tenant, seat_of and seat_app"
# 연결의 소유 구역(D550) - 한 설치를 여러 사람이 나눠 쓸 때 "이 연결은 누구의 것인가" 다. 칸이 없으면 지금까지와 같고(설치 주인의 것), 있으면 그 구역의 기억만 닿는다(`connection_memory_owner`).
_TENANT = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
_TENANT_HINT = "tenant is 1-48 lowercase letters, digits or hyphens, starting with a letter or digit"
_TENANT_KIND_HINT = "tenant applies to personal-agent connections only"
_TENANT_FIXED_HINT = "A connection's tenant is set when it is created and cannot change. Create a new connection with a different ID"
# 원격 OAuth 의 클라이언트 자리(D753) - 한 사람(그 사람의 연결)이 동의한 앱마다 따로 선 personal 연결이 그 사람의 연결 id 를 적는다. 같은 구역이고 만들 때만 정한다
_SEAT_HINT = "seat_of names the personal connection this OAuth client seat belongs to; it needs kind personal and a tenant and cannot name the connection itself"
_SEAT_FIXED_HINT = "A connection's seat_of and seat_app are set when it is created and cannot change. Create a new connection with a different ID"
_SEAT_APP_HINT = ("seat_app is the name of the app or agent a seat belongs to (1-80 characters, one line); "
                  "a seat (seat_of) needs it and other connections cannot have it")
SEAT_APP_CHARS = 80
# 능력을 그 종류가 켤 수 없을 때의 문장(등록표의 `kinds` 가 판정하고 문장은 여기서 고른다 — 요청의 값을 싣지 않는다)
_CAN_KIND_HINT = {
    "delegate": "A personal-agent connection reports to Nabla and cannot delegate tasks (can.delegate must be false)",
    "report": "Only a personal-agent connection (kind personal) can report (can.report must be false)",
    "orchestrate": "Only a local connection (kind local) can orchestrate (can.orchestrate must be false)",
    "team_drafts": "Only a local or personal-agent connection can draft teams (can.team_drafts must be false)",
    "research_scan": "Only a local connection (kind local) can be a research connection (can.research_scan must be false)",
    "terminal": "Only a local or personal-agent connection can use terminals (can.terminal must be false)",
    "browser": "Only a local or personal-agent connection can use web tabs (can.browser must be false)",
    "events": "Only a personal-agent connection (kind personal) can subscribe to MCP Events (can.events must be false)",
    "chat_operate": "Only a local or personal-agent connection can operate chats (can.chat_operate must be false)",
    "messages": "Only a local or personal-agent connection can use Nabla network (can.messages must be false)",
    "dev_loop": "Only a local or personal-agent connection can use the dev loop (can.dev_loop must be false)",
    "chat_engine": "Only a local connection (kind local) can be the chat engine's connection (can.chat_engine must be false)",
    "routines": "Only a local or personal-agent connection can manage routines (can.routines must be false)",
    "handoffs": "Only a local or personal-agent connection can use structured handoffs (can.handoffs must be false)",
    "agents": "Only a personal-agent connection can list, register and hand work to agents (can.agents must be false)",
    "threads": "Only a local or personal-agent connection can use coding threads (can.threads must be false)",
}
#: 켜는 것을 브라우저 세션에만 맡기는 능력(D499 · OQ-W29) — `events` 는 바깥 주소로 메타데이터를 보내는 구독의 문이다. 승인 정책이 Off 여도 토큰 · tailnet 은 켜지 못한다
#: (끄기는 누구든 된다). 판정은 `put_connection(session=False)` 가 쓰기와 **같은 잠금 안에서** 지금 파일과 견주어 `newly_enabled` 로 한다 — 연결 저장 라우트
#: (`tasks_api.put_connection`)가 세션이 아닌 저장에 그 값을 준다. 잠금 밖에서 먼저 읽은 문서로 재면 그 사이 사람이 끈 것을 낡은 본문이 다시 켠다
#: `chat_operate`(D587)도 같다 — 바깥 봇이 이 PC 의 에이전트와 대화를 열고 이어 시키는 문이라, 토큰을 쥔 봇이 스스로 켜지 못하게 한다(CLI 는 데이터 뿌리의 파일을 직접 쓰는 사람의 길이라 된다)
#: `messages`(D592)도 같다 — 다른 에이전트의 세션에 글을 넣는 문이다. 짝(`allow.message_peers`)을 **더하는** 저장도 같은 판정이다(`newly_paired`) - 짝은 그 연결이 닿는 범위를 넓힌다
#: `dev_loop`(D629)도 같다 — 이 PC 의 프로젝트 등록부에 폴더 · 클론을 더하고 그 체크아웃 옆에 worktree 를 만드는(준비 명령도 도는) 문이다
#: `threads`(D761)도 같다 — 주인이 Chat 에서 쓰는 코딩 스레드를 읽고, 열고, 메시지를 보내는 문이다
#: `chat_engine`(D655 2, PR #663 보안 검토 P2-1)도 같다 — 사람이 끈 엔진 연결은 꺼진 채로 남는 멈춤 스위치다. 토큰을 들고 부르는 저장은 다시 켜지 못한다
#: (실수 막이다 - 같은 OS 계정의 프로세스가 `POST /api/auth/login` 으로 토큰을 세션으로 바꾸는 길은 남는다, D655 의 2026-11-20 절의 남는 한계).
#: 켜는 사람의 길은 `nabla engine setup`(`chat_engine.setup` - 데이터 뿌리의 사람, 기본값 세션)과 데스크톱의 다시 열기(`POST /api/engine/setup` - 세션 · 루프백만)다.
#: 그 연결의 열쇠 발급 · 회전도 같은 규칙이다(`connection_keys.issue` · `rotate` 의 `session`)
SESSION_ONLY_CAPABILITIES = ("events", "chat_operate", "messages", "dev_loop", "chat_engine", "handoffs", "agents", "threads")
EVENTS_SESSION_ONLY = ("MCP Events can be turned on for a connection only from a browser session in the Nabla web app "
                       "(Settings › Agent access)")
CHAT_OPERATE_SESSION_ONLY = ("Chats can be turned on for a connection only from a browser session in the Nabla web app "
                             "(Settings › Agent access)")
#: 종류에 따라 세션 전용이 되는 능력(D595) - 원격 봇(personal 연결)의 터미널 · 웹 칸은 이 PC 에서 코드를 돌리고 로그인된 웹 프로필을 쓰는 문이라 토큰을 쥔 봇이 스스로 켜지 못하게 한다.
#: local 연결(이 PC 의 에이전트)은 지금 그대로다(토큰으로도 켠다)
SESSION_ONLY_BY_KIND = {"personal": ("terminal", "browser")}
TERMINAL_SESSION_ONLY = ("Terminals can be turned on for a personal-agent connection only from a browser session in the Nabla web app "
                         "(Settings › Agent access)")
BROWSER_SESSION_ONLY = ("Web tabs can be turned on for a personal-agent connection only from a browser session in the Nabla web app "
                        "(Settings › Agent access)")
MESSAGES_SESSION_ONLY = ("Messages can be turned on for a connection only from a browser session in the Nabla web app "
                         "(Settings › Agent access)")
MESSAGE_PEERS_SESSION_ONLY = ("Message peers can be added to a connection only from a browser session in the Nabla web app "
                              "(Settings › Agent access)")
DEV_LOOP_SESSION_ONLY = ("The dev loop can be turned on for a connection only from a browser session in the Nabla web app "
                         "(Settings › Agent access)")
HANDOFFS_SESSION_ONLY = ("Structured handoffs can be turned on for a connection only from a browser session in the Nabla web app "
                         "(Settings › Agent access)")
AGENTS_SESSION_ONLY = ("Agent tools can be turned on for a connection only by its owner, from a browser session in the Nabla web app "
                       "or with nabla connections set --agent-tools on")
THREADS_SESSION_ONLY = ("Coding threads can be turned on for a connection only from a browser session in the Nabla web app "
                        "(Settings › Agent access)")
CHAT_ENGINE_SESSION_ONLY = ("The chat engine can be turned on for a connection only from a browser session in the Nabla web app "
                            "(Chat › Turn the chat engine back on), or with nabla engine setup on this computer")
#: 엔진 연결의 열쇠 발급 · 회전(`connection_keys.issue` · `rotate`, D655 2) - 토큰 · tailnet 은 거절한다. 거두기는 누구든 된다
CHAT_ENGINE_KEY_SESSION_ONLY = ("A key for the chat engine's connection can be issued or rotated only from a browser session in the "
                                "Nabla web app, or with nabla engine setup on this computer")
#: 엔진 연결이 아닌데 `chat_engine` 을 켠 연결의 같은 거절 - `nabla engine setup` 은 엔진 연결 하나만 다루므로 사람의 길은 연결 열쇠 CLI 다
CHAT_ENGINE_BOUND_KEY_SESSION_ONLY = ("A key for a connection with the chat engine turned on can be issued or rotated only from a browser "
                                      "session in the Nabla web app, or with nabla connections key issue or nabla connections key rotate "
                                      "on this computer")
SESSION_ONLY_HINTS = {"events": EVENTS_SESSION_ONLY, "chat_operate": CHAT_OPERATE_SESSION_ONLY,
                      "terminal": TERMINAL_SESSION_ONLY, "browser": BROWSER_SESSION_ONLY, "messages": MESSAGES_SESSION_ONLY,
                      "dev_loop": DEV_LOOP_SESSION_ONLY, "chat_engine": CHAT_ENGINE_SESSION_ONLY,
                      "handoffs": HANDOFFS_SESSION_ONLY, "agents": AGENTS_SESSION_ONLY, "threads": THREADS_SESSION_ONLY}
#: 비서가 사람의 답 하나로 곧바로 시작하는 일의 능력(D763). 그 답은 Nabla 가 확인할 수 없으므로 토큰 저장은 연결을 이런 일을 하는 비서로 만들지도, 비서에게 이 능력을 켜지도, 그 일이
#: 닿는 범위(에이전트 · 팀 · 폴더 · 권한 상한)를 넓히지도 못한다(`widens_assistant`). 좁히기는 누구든 된다
ASSISTANT_WORK = ("delegate", "team_drafts", "chat_operate", "threads", "handoffs", "agents")
ASSISTANT_WORK_SESSION_ONLY = ("What an assistant can start may be widened only from a browser session in the Nabla web app "
                               "(Settings › Agent access)")
MESSAGE_PEERS_MAX = 20                       # 연결 하나의 짝(`allow.message_peers`, D592)
#: 기억 컨텍스트 열쇠를 **더하는** 저장(D719) - 그 연결의 MCP 클라이언트가 주인의 팀 · 프로젝트 기억을 읽게 되는 문이라 짝과 같이 토큰 · tailnet 은 못 한다(빼기는 누구든 된다)
MEMORY_CONTEXTS_SESSION_ONLY = ("Team and project memory can be added to a connection only from a browser session in the Nabla web app, "
                                "or with nabla connections set --memory-context on this computer")
_MEMORY_CONTEXTS_HINT = "allow.memory_contexts holds team:<team id> or project:<project id> keys (see nabla projects for project ids)"
_MEMORY_CONTEXTS_TENANT_HINT = "allow.memory_contexts applies to connections without a tenant - team and project memory belongs to this computer's owner"
EDIT_TRIES = 5                               # `edit_connection` 이 겹친 저장 뒤에 다시 읽고 다시 고치는 상한 - 넘으면 409(D656)
#: 셸 · 웹 프로필을 여는 능력 - 구역(`tenant`)이 있는 연결(공개 게이트웨이 · 여러 사람의 데이터가 사는 호스트)은 켤 수 없다(D595, PRD §17.1). 읽을 때도 닫는다(`_shut_shells`)
SHELL_CAPABILITIES = ("terminal", "browser")
_TENANT_SHELL_HINT = ("A connection with a tenant (the public gateway) cannot use terminals or web tabs "
                      "(can.terminal and can.browser must be false)")
_AGENTS_TENANT_HINT = ("Agent directory tools require a tenant-isolated personal-agent connection "
                       "(set tenant / --tenant <zone> when turning on can.agents)")


def newly_enabled(before: Optional[dict[str, Any]], body: Any, names: tuple[str, ...] = SESSION_ONLY_CAPABILITIES) -> list[str]:
    """저장하려는 본문이 지금 꺼진(또는 없는) 능력 가운데 `names` 를 켜는가 — 켜는 이름들. 본문이 객체가 아니면 빈 목록(검증은 `normalize_connection` 이 한다).

    "지금 켜짐" 은 `can` 의 칸이 참인 것만이 아니라 지금 문서의 종류로 그 능력이 실제로 살아 있는 것(`connection_capabilities.capability_on`)이다. 손으로 고친 파일이
    종류가 켤 수 없는 능력을 참으로 들고 있으면(service 연결의 `can.chat_engine`) 그 칸은 죽은 칸이라, 종류를 바꾸는 토큰 저장이 그것을 살리면 켜기다
    (2026-11-20, PR #663 보강의 적대적 검토 P3). 독점 능력에 눌린 칸도 같다. 엄하게 하기만 한다 - 옛 판정이 켜기로 본 것은 그대로 켜기다."""
    from backend import connection_capabilities

    can = body.get("can") if isinstance(body, dict) and isinstance(body.get("can"), dict) else {}
    was = before.get("can") if isinstance(before, dict) and isinstance(before.get("can"), dict) else {}
    kind = before.get("kind") if isinstance(before, dict) else None
    return [name for name in names if can.get(name) is True
            and not (was.get(name) is True and connection_capabilities.capability_on(was, kind, name))]


def widens_assistant(before: Optional[dict[str, Any]], doc: dict[str, Any]) -> bool:
    """저장하려는 문서가 비서로서 시작할 수 있는 일을 지금보다 넓히는가(`ASSISTANT_WORK`, D763). 비서가 아니던 연결을 비서로 만드는 것은 그 일 전부를 넓히는 것이다 - 그 연결의 일은
    그때까지 Nabla 에서 사람의 승인을 기다렸다."""
    from backend import connection_capabilities

    def works(conn: dict[str, Any]) -> set[str]:
        return {name for name in ASSISTANT_WORK if connection_capabilities.capability_on(conn.get("can"), conn.get("kind"), name)}

    def reach(conn: dict[str, Any]) -> set[tuple[str, ...]]:
        allow = connection_reach.allow(conn)                 # 모두 쓰는 연결의 목록을 좁히는 저장은 넓히기가 아니다
        roots = [root for root in allow.get("workspace_roots") or [] if isinstance(root, dict)]
        return {*([("all",)] if connection_reach.is_open(conn) else []),
                *(("agent", str(one)) for one in allow.get("agents") or []), *(("team", str(one)) for one in allow.get("teams") or []),
                *(("folder", str(root.get("name")), os.path.normcase(str(root.get("path")))) for root in roots)}

    def limit(conn: dict[str, Any]) -> int:
        return _RANK.get(str((conn.get("allow") or {}).get("max_permission")), -1)

    if not pa_confirmation.is_personal_assistant(doc) or not works(doc):
        return False
    was = before if before is not None and pa_confirmation.is_personal_assistant(before) else {}
    return bool(works(doc) - works(was) or reach(doc) - reach(was)) or limit(doc) > limit(was)


def message_peers(conn: Any) -> list[str]:
    """연결 문서의 짝(`allow.message_peers`, D592) — 없거나 꼴이 어긋나면 빈 목록."""
    allow = conn.get("allow") if isinstance(conn, dict) and isinstance(conn.get("allow"), dict) else {}
    peers = allow.get("message_peers")
    return [p for p in peers if isinstance(p, str)] if isinstance(peers, list) else []


def memory_contexts(conn: Any) -> list[str]:
    """연결 문서에 적힌 기억 컨텍스트 열쇠(`allow.memory_contexts`, D719) — 적힌 그대로의 글들. 없거나 꼴이 어긋나면 빈 목록. 집행되는 값은 `memory.contexts.of_connection` 이다."""
    allow = conn.get("allow") if isinstance(conn, dict) and isinstance(conn.get("allow"), dict) else {}
    from backend.memory import contexts

    keys = allow.get("memory_contexts")
    return [contexts.canonical(k) for k in keys if isinstance(k, str)] if isinstance(keys, list) else []


def newly_bound_contexts(before: Optional[dict[str, Any]], doc: Any) -> list[str]:
    """저장하려는 문서가 지금 없는 기억 컨텍스트 열쇠를 더하는가 — 더하는 열쇠들(D719). 빼기는 누구든 된다."""
    had = set(memory_contexts(before))
    return [k for k in memory_contexts(doc) if k not in had]


def _memory_context_list(raw: Any) -> list[str]:
    """`allow.memory_contexts` 의 검증 — 컨텍스트 열쇠의 꼴만 보고(그 팀 · 프로젝트가 지금 있는지는 묻지 않는다 - 지운 팀이 연결 저장을 막지 않게) 겹침은 접는다."""
    from backend.memory import contexts

    if raw is None:
        return []
    if not isinstance(raw, list) or not all(contexts.valid(k) for k in raw):
        raise Invalid(_MEMORY_CONTEXTS_HINT)
    keys = list(dict.fromkeys(contexts.canonical(k) for k in raw))
    if len(keys) > contexts.CONNECTION_MAX:
        raise Invalid(f"allow.memory_contexts holds at most {contexts.CONNECTION_MAX} keys")
    return keys


def newly_paired(before: Optional[dict[str, Any]], doc: Any) -> list[str]:
    """저장하려는 문서가 지금 없는 짝을 더하는가 — 더하는 연결 id 들. 빼기는 누구든 된다(일을 줄이는 쪽)."""
    had = set(message_peers(before))
    return [p for p in message_peers(doc) if p not in had]


def valid_connection_id(conn_id: Any) -> bool:
    """연결 id 규칙 — 소문자 · 숫자 · 하이픈, 그리고 Windows 장치 이름이 아닐 것(`nul.json` 은 파일이 아니라 장치다 — 쓰기가 오류
    없이 사라진다). 장치 이름 판정은 노드 id 와 같은 한 벌(`safepath.reserved_device_name`)이다."""
    return (isinstance(conn_id, str) and bool(_CONN_ID.fullmatch(conn_id))
            and not safepath.reserved_device_name(conn_id))


def valid_tenant(value: Any) -> bool:
    return isinstance(value, str) and _TENANT.fullmatch(value) is not None


def connection_memory_owner(conn: Any) -> Optional[str]:
    """이 연결이 기억의 개인 범위에서 쓰는 주인 열쇠(`memory_entries.owner_id`, D550) - None 은 이 설치의 로컬 주인이다(칸이 없을 때). 구역이 있으면 `tenant:<구역>` 이라
    같은 구역의 연결끼리만 서로의 기억을 읽고, 설치 주인의 기억과 Nabla 가 띄운 에이전트의 꾸러미에는 닿지 않는다. 손으로 고쳐 꼴이 틀린 칸은 넓게 읽지 않는다 - ValueError(부르는 쪽이 거절한다)."""
    tenant = conn.get("tenant") if isinstance(conn, dict) else None
    if tenant is None:
        return None
    if not valid_tenant(tenant):
        raise ValueError(_TENANT_HINT)
    return "tenant:" + tenant


def connection_path(conn_id: Any) -> Optional[Path]:
    """`inbox/connections/<id>.json` — id 가 규칙에 맞고 해석된 경로가 그 폴더 안일 때만(safepath)."""
    if not valid_connection_id(conn_id):
        return None
    return safepath.child(connections_dir(), conn_id, ".json")


def _shut_shells(doc: Any) -> Any:
    """구역(`tenant`)이 있는 연결은 터미널 · 웹 칸 능력이 손으로 고친 파일에서 참이어도 닫혀 읽힌다(D595) - 공개 게이트웨이 호스트에 셸이 열리지 않는 마지막 줄이다."""
    can = doc.get("can") if isinstance(doc, dict) else None
    limited = isinstance(doc, dict) and (doc.get("tenant") is not None or (
        doc.get("assistant_access") not in (None, pa_confirmation.ACCESS_KEEP)
        and pa_confirmation.assistant_access(doc) != pa_confirmation.ACCESS_FULL))
    if limited and isinstance(can, dict) and any(can.get(name) is True for name in SHELL_CAPABILITIES):
        return {**doc, "can": {**can, **{name: False for name in SHELL_CAPABILITIES}}}
    return doc


def get_connection(conn_id: Any) -> Optional[dict[str, Any]]:
    """연결 문서 — 서버가 **집행하는** 값이다. 문서 안의 `id` 가 파일 이름과 다르면 연결이 아니라 None 이다(손으로 고친 파일 - `list_connections` · `connection_keys` 와 같은 규칙).
    그래서 돌려주는 문서의 `id` 는 언제나 파일 이름이다. 연구 연결(id 가 `research-scan-` 으로 시작)은 문서에 적힌 `kind` · `can` · `allow` 가 아니라 코드의 봉투로 바꿔
    돌려준다(`research_connection.effective`, D420). 파일을 직접 읽는 코드는 이 보장을 잃는다 — 연결은 이 함수와 `list_connections` 로만 읽는다."""
    return _note_connection_owner(_shut_shells(research_connection.effective(conn_id, _read_obj(connection_path(conn_id)))))


def list_connections() -> list[dict[str, Any]]:
    """`get_connection(<파일 이름>)` 이 돌려줄 연결 전부 — 같은 규칙이다(연결 id 규칙에 맞는 파일 이름, 읽을 수 있는 객체, 문서 안의 `id` 가 파일 이름).
    읽기와 목록이 다른 답을 내면 한쪽이 위조된 `id` 를 믿게 된다(D420)."""
    d = connections_dir()
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        doc = _shut_shells(research_connection.effective(p.stem, _read_obj(p))) if valid_connection_id(p.stem) else None
        if doc is not None:
            _note_connection_owner(doc)
            out.append(doc)
    return out


_DEFAULT_GET_CONNECTION = get_connection
_DEFAULT_LIST_CONNECTIONS = list_connections


def get_connection_checked(conn_id: Any) -> tuple[Optional[dict[str, Any]], bool]:
    """`(get_connection 의 연결 문서, 일시적 OSError 로 읽지 못했는가)`. 한 번의 파일 읽기로 문서와 일시 읽기 실패를 함께 돌려준다.
    시험이 `tasks.get_connection` 을 대역으로 바꿔 끼운 경우에는 그 대역을 그대로 따른다."""
    if get_connection is not _DEFAULT_GET_CONNECTION:
        return _note_connection_owner(get_connection(conn_id)), False
    path = connection_path(conn_id)
    raw, unreadable = _read_obj_checked(path)
    if unreadable:
        _log.warning("Could not read connection file %s", conn_id)
        return None, True
    doc = _shut_shells(research_connection.effective(conn_id, raw))
    if doc is None and path is not None:
        _forget_connection_owner(conn_id)
    return _note_connection_owner(doc), False


def list_connections_checked() -> tuple[list[dict[str, Any]], set[str]]:
    """`(list_connections 의 연결 목록, 일시적 OSError 로 읽지 못한 유효 연결 id 집합)`. 폴더 자체를 열지 못하면 `{"*"}` 를 돌려준다.
    `Path.glob` 은 디렉터리 조회 `OSError` 를 삼키므로 `os.listdir` 를 직접 쓴다."""
    if list_connections is not _DEFAULT_LIST_CONNECTIONS:
        rows = list_connections()
        for r in rows:
            _note_connection_owner(r)
        return rows, set()
    d = connections_dir()
    try:
        names = sorted(name for name in os.listdir(d) if os.path.normcase(name).endswith(".json"))
    except FileNotFoundError:
        return [], set()
    except OSError:
        _log.warning("Could not list connections directory")
        return [], {"*"}
    out: list[dict[str, Any]] = []
    unreadable: set[str] = set()
    for name in names:
        stem = name[:-5]
        if not valid_connection_id(stem):
            continue
        raw, failed = _read_obj_checked(d / name)
        if failed:
            _log.warning("Could not read connection file %s", stem)
            unreadable.add(stem)
            continue
        doc = _shut_shells(research_connection.effective(stem, raw))
        if doc is not None:
            _note_connection_owner(doc)
            out.append(doc)
        else:
            _forget_connection_owner(stem)
    return out, unreadable


def connection_limit(conn: Any) -> Optional[str]:
    """연결의 권한 상한 — 위임 판정이 상한을 읽는 한 자리다. 연결의 권한 어휘(`PERMISSIONS` — plan · edits)이거나, **연구 연결이면** 봉투의 값(`research_connection.LIMIT` —
    조사 모드 `research`, D424)이다. 연구 연결은 문서의 칸이 무엇을 적었든 봉투가 이긴다(`research_connection.effective` 와 같은 규칙 — 읽기가 돌려준 문서의 `id` 는 파일 이름이다).
    그 밖(없거나 망가졌거나 손으로 적은 값 — `full` · 보통의 연결에 적힌 `research` 포함)은 None 이고, 부르는 쪽이 닫는다(`check_scope` 는 403, `team_drafts.permission_limit` 는 `plan`).
    넓이를 견주는 것은 `permissions.breadth` 가 한다 - 이 함수는 어느 값이 상한이 될 수 있는지만 말한다."""
    if research_connection.is_research(conn):
        return research_connection.LIMIT
    allow = conn.get("allow") if isinstance(conn, dict) and isinstance(conn.get("allow"), dict) else {}
    limit = allow.get("max_permission")
    return limit if limit in PERMISSIONS else None


def _root_path(raw: Any) -> str:
    """작업 폴더 뿌리 한 칸의 경로 → 해석한 절대 경로. UNC(목록만 읽어도 SMB 접속이 나간다)·드라이브 뿌리·홈 폴더 자체는 거절한다."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > ROOT_CHARS:
        raise Invalid("Workspace roots must be folder paths")
    if safepath.network_path(raw):
        raise Invalid("Workspace roots must be local folders")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise Invalid("Workspace roots must be absolute folder paths")
    try:
        p = p.resolve()
    except (OSError, RuntimeError, ValueError):
        raise Invalid("Workspace roots must be folder paths") from None
    if p == Path(p.anchor) or p == Path.home().resolve():
        raise Invalid("A drive root or your home folder cannot be a workspace root — choose a project folder")
    return str(p)


def _root_name_of(path: str) -> str:
    """이름을 안 준 뿌리 → 폴더 이름으로 지은 별칭(소문자 · 허용 밖 글자는 `-`). 못 지으면 400 — 이름을 직접 주라고 말한다."""
    name = re.sub(r"[^a-z0-9._-]+", "-", Path(path).name.lower())
    name = re.sub(r"^[^a-z0-9]+", "", name)[:64].rstrip("-._")
    if not _ROOT_NAME.fullmatch(name):
        raise Invalid("Name this workspace root yourself (name=path)")
    return name


def normalize_roots(value: Any) -> list[dict[str, str]]:
    """연결의 작업 폴더 뿌리 → `[{"name", "path"}]`. 한 칸은 경로 글자(이름은 폴더 이름으로 짓는다) 또는 `{name, path}` 다. 이름이
    겹치면 400 — 별칭이 모호해진다. 클라우드 모델과 나중의 호스티드 행은 이름만 본다(경로는 이 PC 밖으로 나가지 않는다)."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > ROOTS_MAX:
        raise Invalid(f"workspace_roots must be a list of up to {ROOTS_MAX} folders")
    out: list[dict[str, str]] = []
    for item in value:
        if isinstance(item, str):
            path = _root_path(item)
            name = _root_name_of(path)
        elif isinstance(item, dict) and "path" in item and not set(item) - {"name", "path"}:
            path = _root_path(item.get("path"))
            name = item.get("name")
            if name is None:
                name = _root_name_of(path)
            elif not isinstance(name, str) or not _ROOT_NAME.fullmatch(name):
                raise Invalid("Workspace root names are 1-64 lowercase letters, digits, dots, hyphens or underscores, "
                              "starting with a letter or digit")
        else:
            raise Invalid("A workspace root is a folder path or {name, path}")
        same = [r for r in out if r["name"] == name]
        if same and same[0]["path"] == path:
            continue                                   # 같은 칸을 두 번 적었다
        if same:
            raise Invalid("Two workspace roots have the same name — name them yourself (name=path)")
        out.append({"name": name, "path": path})
    return out


def parse_workspace_ref(value: Any) -> Optional[str]:
    """작업 폴더의 별칭 꼴 — `<뿌리 이름>` 또는 `<뿌리 이름>/<뿌리 안의 상대 경로>` → 정규화한 글(구분자는 `/`). 비었으면 None.
    절대 경로 · 드라이브 · UNC · `..` · `.` · 빈 조각 · 점이나 공백으로 끝나는 조각 · 제어 문자는 400 이다(무엇을 받는지만 말하고 값은
    되비추지 않는다). 이름이
    연결에 있는지와 실제로 뿌리 안인지는 `resolve_workspace` 가 연결을 보고 잰다."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > ROOT_CHARS or any(ord(c) < 32 for c in value):
        raise Invalid(_WS_HINT)
    text = value.replace("\\", "/")
    if text.startswith("/") or ":" in text:
        raise Invalid(_WS_HINT)
    name, _, rest = text.partition("/")
    segments = rest.rstrip("/").split("/") if rest.rstrip("/") else []
    if not _ROOT_NAME.fullmatch(name) or len(segments) > REF_SEGMENTS_MAX \
            or any(s in ("", ".", "..") for s in segments):
        raise Invalid(_WS_HINT)
    # Windows 는 조각 끝의 점 · 공백을 버린다 — `repo.` · `repo ` 가 `repo` 로 풀려 한 폴더에 별칭(과 지문)이 여럿 생긴다. 어느 OS 에서나
    # 거절한다. 대소문자는 그대로 둔다(적은 대로 지문이 된다)
    if any(s.endswith((".", " ")) for s in segments):
        raise Invalid("Folder names in workspace cannot end with a dot or a space")
    return "/".join([name, *segments])


def _uses_assistant_access(conn: Optional[Mapping[str, Any]], *, remote: bool = False) -> Optional[bool]:
    """이 연결의 접근을 Agent Hub › Access 로 고치는가(True), Settings › Agent access 로 고치는가(False), 연결을 모르는가(None)."""
    if not isinstance(conn, Mapping):
        return None
    kind = conn.get("kind")
    if not kind:
        return None
    if kind == "personal" and conn.get("personal_assistant") is not False and (remote or not conn.get("tenant")):
        return True
    return False


def access_where(
    conn: Optional[Mapping[str, Any]] = None,
    *,
    switch: Optional[str] = None,
    allow: str = "allow it",
    remote: bool = False,
) -> str:
    """거절 문장에 붙일 사람이 누를 자리 안내 한 문장 — 연결의 `kind` 로 고른다(D929)."""
    place = "in Nabla on that computer" if remote else "in Nabla"
    assistant = _uses_assistant_access(conn, remote=remote)
    if assistant is True:
        if pa_confirmation.assistant_access(conn):            # 이미 골랐다(D929) - 꺼 두었거나 없는 것이다
            return f"Ask the owner to turn it on or add it {place}"
        return f"Ask the owner to open this assistant {place} (Agent Hub › Access) and choose Full access or Ask first"
    if assistant is False:
        if switch:
            return f"Ask the owner to turn on {switch} for this connection {place} (Settings › Agent access)"
        return f"Ask the owner to {allow} for this connection {place} (Settings › Agent access)"
    if switch:
        return f"Ask the owner to turn on {switch} {place} (Agent Hub › Access or Settings › Agent access)"
    return f"Ask the owner to {allow} {place} (Agent Hub › Access or Settings › Agent access)"


def or_access_where(
    conn: Optional[Mapping[str, Any]] = None,
    *,
    switch: Optional[str] = None,
    allow: str = "allow it",
    remote: bool = False,
) -> str:
    """앞 절 뒤에 `or ask the owner …` 로 잇는 소문자 시작 안내."""
    text = access_where(conn, switch=switch, allow=allow, remote=remote)
    return text[0].lower() + text[1:]


def resolve_workspace(
    conn: dict[str, Any],
    ref: Optional[str],
    *,
    caller: Optional[Mapping[str, Any]] = None,
    remote: bool = False,
) -> Optional[str]:
    """별칭 → 실행에 쓸 절대 경로(스레드에서 — 해석이 파일 시스템을 읽는다). 연결에 없는 이름 · 뿌리 밖(링크로 빠져나가는 것
    포함)은 403. 없으면 None(기본 스크래치)."""
    if not ref:
        return None
    who = caller if caller is not None else conn
    name, _, rest = parse_workspace_ref(ref).partition("/")
    roots = connection_reach.folders(conn)
    root = next((r for r in roots if r.get("name") == name), None)
    if root is None:
        raise Forbidden(f"This workspace is not allowed for this connection. {access_where(who, remote=remote, allow='allow it')}")
    base = Path(root["path"])
    try:
        target = base.joinpath(*(rest.split("/") if rest else [])).resolve()
    except (OSError, RuntimeError, ValueError):
        raise Invalid(_WS_HINT) from None
    if not safepath.inside(base, target):
        raise Forbidden(f"This workspace is outside the folders allowed for this connection. {access_where(who, remote=remote, allow='allow that folder')}")
    return str(target)


def _id_list(value: Any, *, what: str, check) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > LIST_MAX:
        raise Invalid(f"{what} must be a list of up to {LIST_MAX} IDs")
    out: list[str] = []
    for item in value:
        check(item)
        if item not in out:
            out.append(item)
    return out


def _check_agent_id(value: Any) -> None:
    from backend.agent_ids import is_reserved   # 지연 import — CLI 의 `connections add` 만 이 길을 지난다

    if not isinstance(value, str) or not _AGENT_ID.fullmatch(value):
        raise Invalid("Agent IDs are lowercase letters, digits, underscores or hyphens")
    if is_reserved(value):
        raise Invalid("Del and other design assistants cannot take delegated tasks")


def _check_conn_id(value: Any) -> None:
    if not valid_connection_id(value):
        raise Invalid("Connection IDs are 1-64 lowercase letters, digits or hyphens, starting with a letter or digit")


def _check_team_id(value: Any) -> None:
    try:
        storage._check_sid(value if isinstance(value, str) else "")
    except ValueError:
        raise Invalid("Team IDs are letters, Hangul, digits, hyphens, underscores or dots") from None


def _inside_any(path: str, roots: list[str]) -> bool:
    return any(safepath.inside(Path(r), Path(path)) for r in roots)


def _root_paths(conn: dict[str, Any]) -> list[str]:
    return [root["path"] for root in connection_reach.folders(conn)]


_CONN_PA_FIELDS = ("personal_assistant", "pa_auto_mode")
_CONN_TIER_FIELDS = ("permission_tier", "full_access_expires_at", "full_access_scope")
_CONN_IDENTITY_FIELDS = ("account_email", "account_label")
_CONN_EXTRA_FIELDS = _CONN_PA_FIELDS + _CONN_TIER_FIELDS + _CONN_IDENTITY_FIELDS
_UNSET = object()
ACCOUNT_LABEL_CHARS = 60
ACCOUNT_EMAIL_CHARS = 254
PA_MODE_SESSION_ONLY = "Changing personal-assistant confirmation or automatic mode requires an active browser session in Nabla"
PA_AUTO_MODE_SESSION_ONLY = "Turning on personal-assistant automatic mode requires an active browser session in Nabla"
PA_EXEMPT_SESSION_ONLY = "Exempting a connection from personal-assistant confirmation requires an active browser session in Nabla"
PERMISSION_TIER_SESSION_ONLY = "Changing a connection's permission tier requires an active browser session in Nabla"


def _normalize_single_line(value: Any, *, what: str, limit: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise Invalid(f"{what} must be text")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > limit or any(ch < " " or ch == "\x7f" for ch in cleaned):
        raise Invalid(f"{what} must be a single line of at most {limit} characters")
    return cleaned


def _normalize_expires_at(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise Invalid("full_access_expires_at must be an ISO-8601 UTC timestamp")
    parsed = pa_confirmation._parse_iso(value.strip())
    if parsed is None:
        raise Invalid("full_access_expires_at must be a valid ISO-8601 timestamp")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _normalize_full_access_scope(value: Any) -> Optional[dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"agents", "workspaces", "work"} or value.get("work") not in (None, pa_confirmation.ALL_WORK):
        raise Invalid('full_access_scope holds agents and/or workspaces, and work "all"')
    out: dict[str, Any] = {"work": pa_confirmation.ALL_WORK} if value.get("work") is not None else {}
    if value.get("agents") is not None:
        agents = _id_list(value.get("agents"), what="full_access_scope.agents", check=_check_agent_id)
        if agents:
            out["agents"] = agents
    if value.get("workspaces") is not None:
        raw_ws = value.get("workspaces")
        if not isinstance(raw_ws, list) or len(raw_ws) > ROOTS_MAX:
            raise Invalid(f"full_access_scope.workspaces must be a list of up to {ROOTS_MAX} workspace names")
        ws_list: list[str] = []
        for item in raw_ws:
            ref = parse_workspace_ref(item)
            if ref is None:
                raise Invalid(_WS_HINT)
            if ref not in ws_list:
                ws_list.append(ref)
        if ws_list:
            out["workspaces"] = ws_list
    return out or None


def normalize_connection(conn_id: Any, body: Any, *, existing_tenant: Optional[str] = None) -> dict[str, Any]:
    """연결 본문 → 저장할 문서(시각 칸 제외). 모르는 칸 · 틀린 값은 400 이고 무엇을 받는지 말한다."""
    pa_fields: dict[str, Any] = {}
    identity_fields: dict[str, str] = {}
    core_body = body
    if isinstance(body, dict) and any(key in body for key in _CONN_EXTRA_FIELDS):
        core_body = {k: v for k, v in body.items() if k not in _CONN_EXTRA_FIELDS}
        for key in _CONN_PA_FIELDS:
            if key in body and body[key] is not None:
                if not isinstance(body[key], bool):
                    raise Invalid(f"{key} must be true or false")
                pa_fields[key] = body[key]
        if "permission_tier" in body and body["permission_tier"] is not None:
            tier = body["permission_tier"]
            if not pa_confirmation.valid_permission_tier(tier):
                raise Invalid("permission_tier must be one of " + ", ".join(pa_confirmation.PERMISSION_TIERS))
            pa_fields["permission_tier"] = pa_confirmation.stored_tier(tier)
        if "full_access_expires_at" in body:
            exp = _normalize_expires_at(body["full_access_expires_at"])
            if exp is not None:
                pa_fields["full_access_expires_at"] = exp
        if "full_access_scope" in body:
            scope = _normalize_full_access_scope(body["full_access_scope"])
            if scope is not None:
                pa_fields["full_access_scope"] = scope
        if "account_email" in body:
            email = _normalize_single_line(body["account_email"], what="account_email", limit=ACCOUNT_EMAIL_CHARS)
            if email is not None:
                identity_fields["account_email"] = email.lower()
        if "account_label" in body:
            label = _normalize_single_line(body["account_label"], what="account_label", limit=ACCOUNT_LABEL_CHARS)
            if label is not None:
                identity_fields["account_label"] = label
    doc = _normalize_connection(conn_id, core_body, existing_tenant=existing_tenant)
    if pa_fields and doc["can"].get(research_connection.CAPABILITY) is True:
        raise Invalid(research_connection.SHAPE_HINT)
    doc.update(pa_fields)
    doc.update(identity_fields)
    return doc


def _normalize_connection(conn_id: Any, body: Any, *, existing_tenant: Optional[str] = None) -> dict[str, Any]:
    """연결 본문 → 저장할 문서(시각 칸 제외). 모르는 칸 · 틀린 값은 400 이고 무엇을 받는지 말한다."""
    if safepath.reserved_device_name(conn_id):
        raise Invalid("That connection ID is a reserved Windows device name (con, nul, aux, prn, com1-9, lpt1-9) "
                      "— choose another")
    if not valid_connection_id(conn_id):
        raise Invalid("Connection IDs are 1-64 lowercase letters, digits or hyphens, starting with a letter or digit")
    if not isinstance(body, dict):
        raise Invalid("A connection must be a JSON object")
    body = team_compat.upgrade_connection(body)         # 옛 이름(can.squad_drafts · allow.squads)을 받는다(D501)
    if set(body) - set(_CONN_FIELDS) - set(_CONN_STORED) - set(_CONN_REQUEST):
        raise Invalid(_CONN_FIELDS_HINT)
    if not isinstance(body.get("create_only", False), bool):
        raise Invalid("create_only must be true or false")
    if "id" in body and body["id"] != conn_id:
        raise Invalid("The connection ID in the body does not match the path")
    kind = body.get("kind", "local")
    if kind not in KINDS:
        raise Invalid("kind must be local, service or personal")
    service = body.get("service", "other")
    if not isinstance(service, str) or not _SERVICE.fullmatch(service):
        raise Invalid("service must be a short lowercase name such as chatgpt, claude, gemini or other")
    transport = body.get("transport", "stdio")
    if transport not in TRANSPORTS:
        raise Invalid("transport must be stdio, tunnel or relay")
    tenant = body.get("tenant")
    if tenant is not None and not valid_tenant(tenant):
        raise Invalid(_TENANT_HINT)
    if tenant is not None and kind != "personal":
        raise Invalid(_TENANT_KIND_HINT)
    seat_of = body.get("seat_of")
    if seat_of is not None and (not valid_connection_id(seat_of) or seat_of == conn_id or kind != "personal" or tenant is None):
        raise Invalid(_SEAT_HINT)
    # 자리의 앱 이름(D753) - 자리를 찾는 열쇠다(`agent_seats.own_seat`). 자리에만 있고 자리에는 늘 있다 - 둘이 함께인지는 저장이 지금 문서와 합친 뒤에 잰다(`put_connection`)
    seat_app = body.get("seat_app")
    if seat_app is not None and (not isinstance(seat_app, str) or not seat_app.strip() or seat_app != seat_app.strip()
                                 or len(seat_app) > SEAT_APP_CHARS or any(ch < " " or ch == "\x7f" for ch in seat_app)
                                 or kind != "personal" or tenant is None):
        raise Invalid(_SEAT_APP_HINT)

    # 능력(`can`)의 키와 기본값은 코어 등록표(`backend/connection_capabilities.py`, D663)가 정한다 — stdio 다리 모듈(`task_server`)을 끌어오지 않는다.
    # 기본값과 켤 수 있는 연결 종류도 그 표의 것이다: `report` 는 `personal` 연결만, `delegate` 는 `personal` 연결이 못 켠다(hub08)
    from backend.connection_capabilities import capability_defaults, capability_kinds

    known = capability_defaults(kind)
    can_hint = "can holds " + ", ".join(known) + " (true or false)"
    can_in = body.get("can", {})
    if not isinstance(can_in, dict) or set(can_in) - set(known):
        raise Invalid(can_hint)
    can = {name: can_in.get(name, default) for name, default in known.items()}
    # 기억은 기본 켜짐이지만, (1) 독점 연구 연결은 명시적 켬이 없으면 자동으로 얹지 않고(명시적 True 는 아래에서 거절),
    # (2) memory_read 를 명시적으로 끄고 memory_write 를 생략했으면 쓰기도 함께 끈다(명시적 write:True 는 아래에서 거절).
    if can_in.get(research_connection.CAPABILITY) is True:
        if "memory_read" not in can_in:
            can["memory_read"] = False
        if "memory_write" not in can_in:
            can["memory_write"] = False
    if can_in.get("memory_read") is False and "memory_write" not in can_in:
        can["memory_write"] = False
    if not all(isinstance(v, bool) for v in can.values()):
        raise Invalid(can_hint)
    for name, kinds in capability_kinds().items():
        if can.get(name) is True and kinds is not None and kind not in kinds:
            raise Invalid(_CAN_KIND_HINT.get(name) or f"can.{name} is not available for {kind} connections")
    if tenant is not None and any(can.get(name) is True for name in SHELL_CAPABILITIES):
        raise Invalid(_TENANT_SHELL_HINT)
    if can.get("agents") is True and (tenant if tenant is not None else existing_tenant) is None:
        raise Invalid(_AGENTS_TENANT_HINT)
    if can.get("memory_write") is True and can.get("memory_read") is not True:
        raise Invalid("can.memory_write needs can.memory_read — a client that saves memories must also read them")
    research = can.get(research_connection.CAPABILITY) is True
    # 연구 연결인지는 id 가 정한다(D420) - 연구 능력은 연구 id 만 켜고, 연구 id 는 연구 연결만 쓴다. 문서의 표지를 지워 보통의 연결로 바꾸는 길이 없다
    if research and not research_connection.is_research_id(conn_id):
        raise Invalid(research_connection.BAD_ID)
    if not research and research_connection.is_research_id(conn_id):
        raise Invalid(research_connection.RESERVED_ID)
    if research:
        # 연구 연결은 독점 능력이다(D420) — 다른 능력이 하나라도 참이면 거절하고, 켜져 있다고 조용히 꺼 주지 않는다. 저장한 파일이 사실대로 읽히게
        others = [name for name, on in can.items() if on is True and name != research_connection.CAPABILITY]
        if others:
            raise Invalid("A research connection stands alone: turn off " + ", ".join("can." + name for name in others))

    allow_in = body.get("allow", {})
    if not isinstance(allow_in, dict) or set(allow_in) - {"all", "agents", "teams", "workspace_roots", "max_permission", "message_peers", "memory_contexts"}:
        raise Invalid("allow holds all, agents, teams, workspace_roots, max_permission, message_peers and memory_contexts")
    everything = allow_in.get("all", False)
    if not isinstance(everything, bool):
        raise Invalid("allow.all must be true or false")
    if everything and not connection_reach.may_open(conn_id, kind, tenant if tenant is not None else existing_tenant):
        raise Invalid(connection_reach.HINT)
    roots = normalize_roots(allow_in.get("workspace_roots"))
    # 연구 연결의 상한은 봉투의 값(`research_connection.LIMIT` — `research`)이고 그 값은 연결의 권한 어휘에 없어 연구 연결만 받는다(D424). 생략하면 그 값이다. 옛 판이 쓴 `plan` 은
    # 어휘 안이라 아래 검사를 지나 봉투 비교에서 400(SHAPE_HINT)이 된다 - 조용히 고쳐 쓰지 않는다. 디스크의 옛 문서는 읽기가 봉투로 바꿔 읽으므로 그대로 돈다
    max_permission = allow_in.get("max_permission", research_connection.LIMIT if research else "plan")
    if max_permission == "full":
        raise Invalid("max_permission must be plan or edits — full is never available through a connection")
    if max_permission not in PERMISSIONS and not (research and max_permission == research_connection.LIMIT):
        raise Invalid("max_permission must be plan or edits")
    allow = {"agents": _id_list(allow_in.get("agents"), what="allow.agents", check=_check_agent_id),
             "teams": _id_list(allow_in.get("teams"), what="allow.teams", check=_check_team_id),
             "workspace_roots": roots, "max_permission": max_permission}
    if everything:
        allow = connection_reach.widened(allow)
    elif "all" in allow_in and connection_reach.may_open(conn_id, kind, tenant if tenant is not None else existing_tenant):
        allow["all"] = False                                 # 사람이 고른 "모두 아님" - 앱이 시작할 때 다시 재지 않는다(`engine_grants.refresh_home`)
    # Nabla network 의 짝(D592) — 이 연결과 메시지를 주고받을 다른 연결. 한쪽에 적으면 두 방향이다. 비었으면 칸을 싣지 않는다(옛 연결의 문서 꼴은 그대로)
    peers = _id_list(allow_in.get("message_peers"), what="allow.message_peers", check=_check_conn_id)
    if conn_id in peers:
        raise Invalid("allow.message_peers cannot name the connection itself")
    if len(peers) > MESSAGE_PEERS_MAX:
        raise Invalid(f"allow.message_peers holds at most {MESSAGE_PEERS_MAX} connection IDs")
    if peers:
        allow["message_peers"] = peers
    # 기억 컨텍스트 열쇠(D719) — 이 연결의 MCP 클라이언트가 읽고 쓰는 팀 · 프로젝트 기억. 구역이 있는 연결은 받지 않는다. 비었으면 칸을 싣지 않는다
    bound = _memory_context_list(allow_in.get("memory_contexts"))
    if bound and tenant is not None:
        raise Invalid(_MEMORY_CONTEXTS_TENANT_HINT)
    if bound:
        allow["memory_contexts"] = bound

    rules_in = body.get("auto_accept", [])
    if not isinstance(rules_in, list) or len(rules_in) > RULES_MAX:
        raise Invalid(f"auto_accept must be a list of up to {RULES_MAX} rules")
    if research and (allow != research_connection.envelope_allow() or rules_in):
        # 서버는 어차피 봉투로 집행한다(`research_connection.effective`) — 저장은 그와 다른 문서를 받지 않아 파일이 집행되는 값과 같다
        raise Invalid(research_connection.SHAPE_HINT)
    if kind == "personal" and rules_in:
        # 규칙은 MCP 로 맡긴 Task 의 자동 수락이다 — Personal 연결은 위임하지 못하고 보고에서의 위임은 사람이 누른다(규칙이 안 쓰인다)
        raise Invalid("A personal-agent connection reports to Nabla and a person delegates from its reports, "
                      "so auto_accept rules do not apply")
    rules = []
    for rule in rules_in:
        if not isinstance(rule, dict) or set(rule) - {"permission", "agents", "workspace_roots"}:
            raise Invalid("An auto-accept rule holds permission, agents and workspace_roots")
        if rule.get("permission") != "plan":
            raise Invalid("Auto-accept rules take plan permission only — edits always needs a person")
        agents = _id_list(rule.get("agents"), what="auto_accept agents", check=_check_agent_id)
        # 사람 없이 시작하는 run 은 권한을 벤더 장치로 거는 에이전트만 — 집행하지 않는 에이전트(kimi · hermes · opencode …)의
        # plan 은 프롬프트의 부탁이라 읽기 전용이 아닐 수 있다. 로스터의 선언에 더해 도는 어댑터의 plan 단도 본다(agy 는 로스터가
        # enforced 인데 늘 권한 우회 플래그를 붙인다). 로스터에 없는 에이전트도 확인할 수 없으니 받지 않는다
        if any(not _auto_accept_enforced(a) for a in agents):
            raise Invalid("Auto-accept needs agents whose permissions are enforced (see Agents)")
        r_roots_in = rule.get("workspace_roots") or []
        if not isinstance(r_roots_in, list) or len(r_roots_in) > ROOTS_MAX:
            raise Invalid(f"auto_accept workspace_roots must be a list of up to {ROOTS_MAX} folders")
        r_roots: list[str] = []
        for raw in r_roots_in:
            # 규칙의 폴더도 별칭 꼴이다(`work` · `work/sandbox`) — 그 이름이 이 연결의 뿌리이고 해석이 뿌리 안이어야 한다
            try:
                ref = parse_workspace_ref(raw)
                if ref is None:
                    raise Invalid(_WS_HINT)
                resolve_workspace({"allow": {"workspace_roots": roots}}, ref)
            except TaskError:
                raise Invalid("Auto-accept workspace_roots are workspace names, or name/folder inside them") from None
            if ref not in r_roots:
                r_roots.append(ref)
        if not agents or not r_roots:
            raise Invalid("An auto-accept rule names at least one agent and one workspace root")
        if not everything and any(a not in allow["agents"] for a in agents):
            raise Invalid("Auto-accept agents must also be in allow.agents")
        rules.append({"permission": "plan", "agents": agents, "workspace_roots": r_roots})

    return {"schema": SCHEMA, "id": conn_id, "kind": kind, "service": service, "transport": transport,
            "can": can, "allow": allow, "auto_accept": rules, **({"tenant": tenant} if tenant is not None else {}),
            **({"seat_of": seat_of} if seat_of is not None else {}), **({"seat_app": seat_app} if seat_app is not None else {})}


def _retire_assistant_access(before: dict[str, Any], doc: dict[str, Any]) -> None:
    """옛 화면이나 CLI 에서 범위를 좁히면 새 Access 선택과 그때 열린 셸 권한을 거둔다."""
    if before.get("assistant_access") not in (pa_confirmation.ACCESS_ASK, pa_confirmation.ACCESS_FULL):
        return
    previous, current = before.get("allow") or {}, doc.get("allow") or {}
    if (any(doc.get(k) != before.get(k) for k in (*_CONN_TIER_FIELDS, "personal_assistant"))
            or (previous.get("max_permission") == "edits" and current.get("max_permission") != "edits")
            or (previous.get("all") is True and current.get("all") is not True)
            or any(on is True and doc["can"].get(k) is not True for k, on in (before.get("can") or {}).items())):
        doc["assistant_access"] = pa_confirmation.ACCESS_KEEP
        doc["can"].update(dict.fromkeys(SHELL_CAPABILITIES, False))


def put_connection(conn_id: Any, body: Any, *, create_only: bool = False, session: bool = True,
                   expect: Optional[dict[str, Any]] = None, said: str = "Connection saved",
                   unconsented_seat: bool = False) -> dict[str, Any]:
    """연결 만들기 · 고치기(`PUT /api/connections/{id}`, `nabla connections add`). 철회된 연결은 되살리지 않는다 — 같은 id 의 옛
    Task 와 멱등 키가 섞이지 않게 새 id 를 쓴다. `create_only` 면 이미 있는 id 를 거절한다(CLI 의 `add`).

    `session` 은 이 저장이 브라우저 세션에서 왔는가다. 거짓이면(라우트의 토큰 · tailnet 저장) 지금 꺼진(또는 없는) 세션 전용 능력을 켜는 본문을 `SessionOnly` 로
    거절한다 — 쓰지도 감사 줄을 남기지도 않는다. 판정이 쓰기와 같은 잠금 안에서 지금 파일과 견주므로, 그 사이 사람의 세션이 끈 것을 먼저 읽은 낡은 본문이 다시 켜지
    못한다. CLI 와 세션만 닿는 길(`pa_wake.set_events`)은 기본값(참)이다.

    `expect` 는 부르는 쪽이 본문을 짓기 전에 읽은 문서(`get_connection` 의 답)다(D656). 주면 잠금 안에서 지금 파일을 같은 읽기로 견주어 다르면 — 그 사이 다른 저장이
    끼었다 — `ConnectionChanged` 로 아무것도 쓰지 않는다. 읽고-고치고-쓰는 쪽(`edit_connection`)이 다시 읽어 다시 고친다. `said` 는 감사 줄의 글이다."""
    path = connection_path(conn_id)
    peek = _read_obj(path) if path is not None and isinstance(body, dict) and body.get("tenant") is None else None
    peek_tenant = peek.get("tenant") if isinstance(peek, dict) and valid_tenant(peek.get("tenant")) else None
    doc = (
        normalize_connection(conn_id, body, existing_tenant=peek_tenant)
        if peek_tenant is not None
        else normalize_connection(conn_id, body)
    )
    if path is None:
        raise Invalid("Connection IDs are 1-64 lowercase letters, digits or hyphens, starting with a letter or digit")
    with _lock():
        cur = _read_obj(path)
        if expect is not None and _shut_shells(research_connection.effective(conn_id, cur)) != expect:
            raise ConnectionChanged("The connection changed while Nabla was saving it. Try again")
        # 견주는 쪽은 `get_connection` 과 같은 읽기(봉투)다. 이 거절이 아래의 충돌(409)보다 먼저다
        only = SESSION_ONLY_CAPABILITIES + SESSION_ONLY_BY_KIND.get(doc["kind"], ())
        turned_on = newly_enabled(research_connection.effective(conn_id, cur), doc, only) if not session else []
        if turned_on:
            raise SessionOnly(SESSION_ONLY_HINTS.get(turned_on[0], EVENTS_SESSION_ONLY))
        if not session and newly_paired(research_connection.effective(conn_id, cur), doc):
            raise SessionOnly(MESSAGE_PEERS_SESSION_ONLY)
        if not session and newly_bound_contexts(research_connection.effective(conn_id, cur), doc):
            raise SessionOnly(MEMORY_CONTEXTS_SESSION_ONLY)
        if cur is not None and isinstance(body, dict):
            for pa_key in _CONN_PA_FIELDS:
                if body.get(pa_key) is None and isinstance(cur.get(pa_key), bool):
                    doc[pa_key] = cur[pa_key]
            if "permission_tier" not in body and isinstance(cur.get("permission_tier"), str):
                doc["permission_tier"] = pa_confirmation.stored_tier(cur["permission_tier"])
            if "full_access_expires_at" not in body and isinstance(cur.get("full_access_expires_at"), str):
                doc["full_access_expires_at"] = cur["full_access_expires_at"]
            if "full_access_scope" not in body and isinstance(cur.get("full_access_scope"), dict):
                doc["full_access_scope"] = cur["full_access_scope"]
            for id_key in _CONN_IDENTITY_FIELDS:
                if id_key not in body and isinstance(cur.get(id_key), str):
                    doc[id_key] = cur[id_key]
        if isinstance(body, dict) and isinstance(body.get("pa_auto_mode"), bool):
            # 읽은 문서를 통째로 돌려보내며 옛 스위치만 바꾼 저장이면 그 스위치가 정한다 - 아니면 새 칸이 정한다
            was = cur.get("permission_tier") if cur is not None else None
            only_switch = isinstance(was, str) and doc.get("permission_tier") == pa_confirmation.stored_tier(was) and body["pa_auto_mode"] is not cur.get("pa_auto_mode")
            if body.get("permission_tier") is None or only_switch:
                doc["permission_tier"] = _tier_of(body["pa_auto_mode"])
        if isinstance(doc.get("permission_tier"), str):
            # 두 칸은 한 뜻이다(D763) - 옛 이름 `pa_auto_mode` 는 "묻지 않음"의 다른 이름이다
            doc["pa_auto_mode"] = doc["permission_tier"] == pa_confirmation.DONT_ASK
            if not doc["pa_auto_mode"]:
                doc.pop("full_access_expires_at", None)
            elif session and (cur or {}).get("permission_tier") != pa_confirmation.DONT_ASK:
                doc["full_access_scope"] = {**(doc.get("full_access_scope") or {}), "work": pa_confirmation.ALL_WORK}      # 지금 고른 "묻지 않음"이다
        # D929. 일반 PUT 은 선택을 만들지 못한다. 옛 화면에서 단계를 바꾸면 새 허락은 거둔다.
        if cur and "assistant_access" in cur:
            doc["assistant_access"] = cur["assistant_access"]
            if "assistant_access_revision" in cur:
                doc["assistant_access_revision"] = cur["assistant_access_revision"]
            _retire_assistant_access(cur, doc)
        effective_cur = research_connection.effective(conn_id, cur) if cur is not None else None
        if not session:
            if doc.get("pa_auto_mode") is True and (effective_cur or {}).get("pa_auto_mode") is not True:
                raise SessionOnly(PA_AUTO_MODE_SESSION_ONLY)
            cur_tier = pa_confirmation.normalize_permission_tier(effective_cur) if effective_cur is not None else pa_confirmation.DEFAULT_PERMISSION_TIER
            next_tier = pa_confirmation.normalize_permission_tier(doc)
            if next_tier == pa_confirmation.DONT_ASK and cur_tier != pa_confirmation.DONT_ASK:
                raise SessionOnly(PERMISSION_TIER_SESSION_ONLY)
            if (
                doc.get("full_access_expires_at") != (effective_cur or {}).get("full_access_expires_at")
                or doc.get("full_access_scope") != (effective_cur or {}).get("full_access_scope")
            ) and next_tier == "full_access":
                raise SessionOnly(PERMISSION_TIER_SESSION_ONLY)
            was_pa = (
                pa_confirmation.is_personal_assistant(effective_cur)
                if effective_cur is not None
                else pa_confirmation.is_personal_assistant({k: v for k, v in doc.items() if k != "personal_assistant"})
            )
            now_pa = pa_confirmation.is_personal_assistant(doc)
            if (was_pa and not now_pa) or (
                doc.get("personal_assistant") is False and (effective_cur or {}).get("personal_assistant") is not False
            ):
                raise SessionOnly(PA_EXEMPT_SESSION_ONLY)
            # 에이전트가 미리 등록한 자리는 사람이 동의하기 전에는 아무 일도 하지 못한다(D753) - 그 동의가 세션이다
            if not unconsented_seat and widens_assistant(effective_cur, doc):
                raise SessionOnly(ASSISTANT_WORK_SESSION_ONLY)
        if path.exists() and cur is None:
            raise Conflict("The saved connection file is unreadable — fix or remove it first")
        if cur is not None and cur.get("revoked_at"):
            raise Conflict("This connection was revoked. Create a new connection with a different ID")
        if cur is not None and (cur.get("kind") == "personal") != (doc["kind"] == "personal"):
            # PUT 은 문서를 통째로 바꾼다 — `kind` 를 빼고 보내면 personal 연결이 local(위임 가능)로 바뀌어 그 Personal agent 의 다리에 위임 도구가
            # 열린다. personal 이냐 아니냐는 연결이 낼 수 있는 도구를 가르므로 만든 뒤에 넘나들지 못한다
            raise Conflict("A connection cannot become or stop being a personal-agent connection. "
                           "Create a new connection with a different ID")
        if cur is not None and (create_only or body.get("create_only") is True):
            raise Conflict("A connection with this ID already exists")
        if cur is not None:
            # 구역은 만들 때만 정한다(D550). 칸을 빠뜨린 PUT(화면의 저장 · 옛 클라이언트)이 격리를 조용히 풀지 못하게 지금 값을 이어 쓰고 다른 값은 거절한다. 구역 없는 연결에 나중에 붙이는 것도
            # 거절한다 - 그 연결이 이미 쓴 기억은 주인의 범위에 남아 계속 나눠 쓰이는데 격리된 줄 알게 되고, 그 연결만 옛 기억을 잃는다
            kept = cur.get("tenant")
            if doc.get("tenant", kept) != kept:
                raise Conflict(_TENANT_FIXED_HINT)
            if kept is not None:
                doc["tenant"] = kept
                if memory_contexts(doc):
                    # 칸을 빠뜨린 저장이 구역 있는 연결에 컨텍스트 열쇠를 싣지 못하게 - 검증(`normalize_connection`)은 본문의 구역만 본다
                    raise Invalid(_MEMORY_CONTEXTS_TENANT_HINT)
            # 자리 표지도 구역처럼 만들 때만 정한다(D753) - 칸을 빠뜨린 저장이 표지를 지워 그 앱의 OAuth 자격을 끊거나, 다른 사람의 자리로 옮기지 못한다
            seat, app = cur.get("seat_of"), cur.get("seat_app")
            if doc.get("seat_of", seat) != seat or doc.get("seat_app", app) != app:
                raise Conflict(_SEAT_FIXED_HINT)
            if seat is not None:
                doc["seat_of"] = seat
            if app is not None:
                doc["seat_app"] = app
            if cur.get("seat_consented") is False:
                doc["seat_consented"] = False
        if (doc.get("seat_of") is None) != (doc.get("seat_app") is None):
            raise Invalid(_SEAT_APP_HINT)
        if doc["can"].get("agents") is True and doc.get("tenant") is None:
            raise Invalid(_AGENTS_TENANT_HINT)
        if unconsented_seat and doc.get("seat_of") is not None:
            doc["seat_consented"] = False
        if cur is not None and "all" not in doc["allow"] and isinstance((cur.get("allow") or {}).get("all"), bool):
            doc["allow"]["all"] = False                      # 표지 없이 목록만 보낸 저장은 좁히는 말이다
        now = _now()
        doc["created_at"] = (cur or {}).get("created_at") or now
        doc["updated_at"] = now
        doc["revoked_at"] = None
        atomic_io.write_json(path, doc)
        _note_connection_owner(doc)
    from backend import audit

    audit.record("connection_saved", said, connection=conn_id, data_root=storage.root())
    return doc


def mark_seat_consented(conn_id: Any) -> None:
    """에이전트가 미리 등록한 자리(`seat_consented: False`)에 사람이 처음 명시 동의했을 때 미동의 표지를 걷는다."""
    path = connection_path(conn_id)
    if path is None:
        return
    with _lock():
        cur, unreadable = _read_obj_checked(path)
        if unreadable:
            raise OSError(f"Connection file {conn_id} is temporarily unreadable")
        if not isinstance(cur, dict) or cur.get("revoked_at") or not cur.get("seat_of"):
            return
        if cur.get("seat_consented") is not False:
            return
        cur.pop("seat_consented", None)
        cur["updated_at"] = _now()
        atomic_io.write_json(path, cur)
        _note_connection_owner(cur)


def edit_connection(conn_id: Any, change: Callable[[dict[str, Any]], Optional[dict[str, Any]]], *, session: bool = True,
                    said: str = "Connection saved") -> tuple[dict[str, Any], bool]:
    """이미 있는 연결 문서를 고쳐 쓴다(D656) - `change(지금 문서의 사본)` 이 돌려준 본문을 `put_connection` 으로 쓰므로 검증(`normalize_connection`) · 잠금 안의 판정
    (세션 전용 능력 · 철회 · 종류 · 구역) · 감사가 연결 저장(`PUT /api/connections/{id}`)과 같다 - 이 길로는 연결 저장이 받지 않는 문서를 쓸 수 없다. 고칠 것이 없으면
    `change` 가 None 을 돌려주고 아무것도 쓰지 않는다. 읽은 뒤 쓰기 전에 다른 저장이 끼면(`ConnectionChanged`) 다시 읽어 다시 고친다 - 겹친 두 저장의 한쪽이 조용히
    사라지지 않는다. 없는 연결은 404, 철회된 연결은 409 다. 돌려주는 값은 (지금 문서, 썼는가)다."""
    for _ in range(EDIT_TRIES):
        before = get_connection(conn_id)
        if before is None:
            raise NotFound("Connection not found")
        if before.get("revoked_at"):
            raise Conflict("This connection was revoked. Create a new connection with a different ID")
        body = change(json.loads(json.dumps(before)))
        if body is None:
            return before, False
        try:
            return put_connection(conn_id, body, session=session, expect=before, said=said), True
        except ConnectionChanged:
            continue
    raise Conflict("The connection kept changing while Nabla was saving it. Try again")


def _tier_of(auto_mode: bool) -> str:
    """옛 스위치 `pa_auto_mode` 의 뜻(D763) - 켜면 묻지 않고, 끄면 먼저 묻는다."""
    return pa_confirmation.DONT_ASK if auto_mode else pa_confirmation.ASK_FIRST


def set_connection_pa_mode(conn_id: Any, *, auto_mode: Optional[bool] = None, personal_assistant: Optional[bool] = None,
                           session: bool = True) -> tuple[dict[str, Any], bool]:
    """개인 비서 분류(`personal_assistant`)와 묻기 여부의 옛 스위치(`pa_auto_mode`)를 잠금 아래 고친다."""
    for name, value in (("auto_mode", auto_mode), ("personal_assistant", personal_assistant)):
        if value is not None and not isinstance(value, bool):
            raise Invalid(f"{name} must be true or false")

    def change(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
        updated = False
        if auto_mode is not None and (doc.get("pa_auto_mode") is not auto_mode or doc.get("permission_tier") != _tier_of(auto_mode)
                                      or (auto_mode and not pa_confirmation.covers_all_work(doc))):
            doc["pa_auto_mode"], doc["permission_tier"] = auto_mode, _tier_of(auto_mode)
            doc.pop("full_access_expires_at", None)
            if auto_mode:
                doc["full_access_scope"] = {**(doc.get("full_access_scope") or {}), "work": pa_confirmation.ALL_WORK}
            updated = True
        if personal_assistant is not None and doc.get("personal_assistant") is not personal_assistant:
            doc["personal_assistant"] = personal_assistant
            updated = True
        return doc if updated else None

    return edit_connection(conn_id, change, session=session, said="Updated personal-assistant settings")


def selectable_assistant(doc: Any) -> bool:
    """이 PC 의 주인이 고를 수 있는 개인 연결. 게이트웨이의 자리는 로그인에서만 고른다."""
    return (isinstance(doc, dict) and not doc.get("tenant") and doc.get("kind") == "personal"
            and doc.get("id") not in ("chat-engine", connection_reach.HOME)
            and not research_connection.is_research_id(doc.get("id")) and not doc.get("revoked_at")
            and pa_confirmation.is_personal_assistant(doc))


def set_assistant_access(conn_id: str, choice: str, *, expires: Optional[str] = None, consent: bool = False,
                         pending_only: bool = False) -> None:
    """D929. 이 PC 의 소유자 세션 또는 검증한 OAuth 동의에서만 부른다. 제안할 때와 같은 연결인지 잠금 안에서 다시 본다."""
    from backend import audit, connection_capabilities

    path = connection_path(conn_id)
    if path is None or choice not in ("full", "ask", "keep") or (choice == "keep" and not pending_only):
        raise Invalid("Choose Full access or Ask first")
    expires = _normalize_expires_at(expires)
    with _lock():
        doc, unreadable = _read_obj_checked(path)
        if unreadable:
            raise Conflict("This connection could not be read")
        if not doc or doc.get("revoked_at") or doc.get("kind") != "personal" or not pa_confirmation.is_personal_assistant(doc):
            raise NotFound("Assistant not found")
        if not consent and not selectable_assistant(doc):
            raise Forbidden("Manage this assistant where you signed it in")
        if pending_only and "assistant_access" in doc:
            return
        if choice == "keep":
            doc["assistant_access"] = choice
        else:
            for key, value in pa_confirmation.access_fields(choice, expires).items():
                if value is None:
                    doc.pop(key, None)
                else:
                    doc[key] = value
            doc["pa_auto_mode"] = choice == "full"
            if consent:
                # 같은 단계를 로그인에서 다시 골랐을 때도 이전 PC 선택과 구별한다. 서명에 실리는 비교용 번호다.
                doc["assistant_access_revision"] = secrets.token_hex(12)
            else:
                # 이 PC 에서만. 원격 앱은 OAuth 가 내준 범위와 PC Home 이 지원하는 도구 안에서만 쓴다.
                can = dict(doc.get("can") or {})
                for name, kinds in connection_capabilities.capability_kinds().items():
                    if name != "agents" and (not kinds or "personal" in kinds):
                        can[name] = choice == "full" or name not in SHELL_CAPABILITIES
                doc["can"] = can
                doc["allow"] = {**connection_reach.widened(doc.get("allow") or {}), "max_permission": "edits"}
        doc["updated_at"] = _now()
        atomic_io.write_json(path, doc)
    audit.record("connection_saved", f"Assistant access: {choice}", connection=conn_id, data_root=storage.root())


def set_connection_permission_tier(
    conn_id: Any,
    tier: Any,
    *,
    full_access_expires_at: Any = _UNSET,
    full_access_scope: Any = _UNSET,
    session: bool = True,
) -> tuple[dict[str, Any], bool]:
    """이 연결이 일을 시작하기 전에 묻는가(D763 - `supervised_strict` 는 먼저 묻고 `full_access` 는 묻지 않는다)와 묻지 않음의 기한 · 범위를 잠금 아래 고친다.
    옛 이름 `supervised_session` · `auto` 도 받고 "먼저 묻기"로 적는다. 여기서 고른 "묻지 않음"은 대화만이 아니라 일 전부다(`full_access_scope.work`)."""
    if not pa_confirmation.valid_permission_tier(tier):
        raise Invalid("permission_tier must be one of " + ", ".join(pa_confirmation.PERMISSION_TIERS))
    tier = pa_confirmation.stored_tier(tier)
    norm_exp = _UNSET if full_access_expires_at is _UNSET else _normalize_expires_at(full_access_expires_at)
    norm_scope = _UNSET if full_access_scope is _UNSET else _normalize_full_access_scope(full_access_scope)

    def change(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
        updated = False
        if doc.get("permission_tier") != tier:
            doc["permission_tier"] = tier
            updated = True
        want_auto = tier == pa_confirmation.DONT_ASK
        if doc.get("pa_auto_mode") is not want_auto:
            doc["pa_auto_mode"] = want_auto
            updated = True
        if tier != "full_access":
            if "full_access_expires_at" in doc:
                doc.pop("full_access_expires_at", None)
                updated = True
            if norm_scope is not _UNSET and norm_scope is None and "full_access_scope" in doc:
                doc.pop("full_access_scope", None)
                updated = True
        else:
            if norm_exp is not _UNSET:
                if norm_exp is None:
                    if "full_access_expires_at" in doc:
                        doc.pop("full_access_expires_at", None)
                        updated = True
                elif doc.get("full_access_expires_at") != norm_exp:
                    doc["full_access_expires_at"] = norm_exp
                    updated = True
            scope = {**((doc.get("full_access_scope") if norm_scope is _UNSET else norm_scope) or {}), "work": pa_confirmation.ALL_WORK}
            if doc.get("full_access_scope") != scope:
                doc["full_access_scope"] = scope
                updated = True
        return doc if updated else None

    return edit_connection(conn_id, change, session=session, said=f"Updated connection permission tier to {tier}")


def set_connection_identity(
    conn_id: Any,
    *,
    service: Any = _UNSET,
    account_label: Any = _UNSET,
    account_email: Any = _UNSET,
    session: bool = True,
) -> tuple[dict[str, Any], bool]:
    """연결의 봇 서비스 아이콘(`service`) · 계정 라벨(`account_label`) · 계정 메일(`account_email`)을 잠금 아래 고친다."""
    norm_service = _UNSET
    if service is not _UNSET:
        if not isinstance(service, str) or not _SERVICE.fullmatch(service):
            raise Invalid("service must be a short lowercase name such as claude-duet, cursor, grok-bot, dot or other")
        norm_service = service
    norm_label = _UNSET if account_label is _UNSET else _normalize_single_line(account_label, what="account_label", limit=ACCOUNT_LABEL_CHARS)
    norm_email = _UNSET if account_email is _UNSET else _normalize_single_line(account_email, what="account_email", limit=ACCOUNT_EMAIL_CHARS)
    if isinstance(norm_email, str):
        norm_email = norm_email.lower()

    def change(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
        updated = False
        if norm_service is not _UNSET and doc.get("service") != norm_service:
            doc["service"] = norm_service
            updated = True
        if norm_label is not _UNSET:
            if norm_label is None:
                if "account_label" in doc:
                    doc.pop("account_label", None)
                    updated = True
            elif doc.get("account_label") != norm_label:
                doc["account_label"] = norm_label
                updated = True
        if norm_email is not _UNSET:
            if norm_email is None:
                if "account_email" in doc:
                    doc.pop("account_email", None)
                    updated = True
            elif doc.get("account_email") != norm_email:
                doc["account_email"] = norm_email
                updated = True
        return doc if updated else None

    return edit_connection(conn_id, change, session=session, said="Updated connection identity")


def connection_activity(conn_id: Any, *, limit: int = 40) -> list[dict[str, Any]]:
    """연결별 최근 실행 기록 — 봇 대화 턴과 감사 원장을 합쳐 최신순으로 돌려준다(비밀 · 본문 원문 없음)."""
    from backend import chat_operate, sessions

    if not valid_connection_id(conn_id):
        raise NotFound("Connection not found")
    conn = get_connection(conn_id)
    if conn is None:
        raise NotFound("Connection not found")
    cap = max(1, min(int(limit or 40), 100))
    items: list[dict[str, Any]] = []
    for raw in sessions.list_operated_docs():
        doc = sessions.sanitize_doc(raw)
        op = doc.get("operator") if isinstance(doc.get("operator"), dict) else {}
        if op.get("id") != conn_id:
            continue
        sid = str(doc.get("id") or "")
        title = str(doc.get("title") or "Untitled chat")
        exec_info = pa_confirmation.resolve_chat_session_execution(doc)
        doc_tier = (
            (doc.get("pa_confirmation") or {}).get("permission_tier")
            or (doc.get("pa_confirmation") or {}).get("mode")
            or op.get("permission_tier")
            or pa_confirmation.normalize_permission_tier(conn)
        )
        answers_by_req = {
            m.get("reply_to"): m
            for m in doc.get("messages") or []
            if isinstance(m, dict) and m.get("role") == "assistant" and m.get("reply_to")
        }
        for m in doc.get("messages") or []:
            if not isinstance(m, dict) or m.get("role") != "user":
                continue
            ans = answers_by_req.get(m.get("id"))
            if not isinstance(ans, dict):
                continue
            status = str(ans.get("status") or "answered")
            at = str(ans.get("timestamp") or m.get("timestamp") or doc.get("updated_at") or "")
            items.append({
                "kind": "chat_turn",
                "at": at,
                "session_id": sid,
                "title": title,
                "agent": exec_info["agent"],
                "model": exec_info["model"],
                "effort": exec_info["effort"],
                "permission_tier": doc_tier,
                "status": status,
                "run_id": ans.get("run_id"),
                "by_owner": m.get("author") == sessions.OWNER_AUTHOR,
            })
        running = doc.get("running")
        if isinstance(running, dict):
            items.append({
                "kind": "chat_turn",
                "at": str(running.get("started_at") or running.get("at") or doc.get("updated_at") or ""),
                "session_id": sid,
                "title": title,
                "agent": exec_info["agent"],
                "model": exec_info["model"],
                "effort": exec_info["effort"],
                "permission_tier": doc_tier,
                "status": "running",
                "run_id": running.get("run_id"),
                "by_owner": running.get("author") == sessions.OWNER_AUTHOR,
            })
        for q in doc.get("queue") or []:
            if not isinstance(q, dict):
                continue
            items.append({
                "kind": "chat_turn",
                "at": str(q.get("at") or doc.get("updated_at") or ""),
                "session_id": sid,
                "title": title,
                "agent": exec_info["agent"],
                "model": exec_info["model"],
                "effort": exec_info["effort"],
                "permission_tier": doc_tier,
                "status": "queued" if q.get("approval") == "approved" else "pending_approval",
                "run_id": None,
                "by_owner": q.get("author") == sessions.OWNER_AUTHOR,
            })
    items.sort(key=lambda row: str(row.get("at") or ""), reverse=True)
    return items[:cap]


def memory_capabilities(mode: Any) -> dict[str, bool]:
    """`--memory none|read|write` → 기억 능력 두 칸(D175). read 는 `memory_search` · `memory_read` 만, write 는 거기에 `memory_write` · `memory_forget` 까지, none 은 둘 다
    끈다. 쓰기는 읽기와 함께만이라(`normalize_connection`) write 는 두 칸이 모두 참이다. `nabla connections add --memory` 와 `set --memory` 가 이 표 하나를 읽는다."""
    if mode not in MEMORY_MODES:
        raise Invalid("memory must be none, read or write")
    return {"memory_read": mode != "none", "memory_write": mode == "write"}


def set_connection_memory(conn_id: Any, mode: Any) -> tuple[dict[str, Any], bool]:
    """이미 있는 연결의 기억 능력을 바꾼다(`nabla connections set --memory`). 기억 권한을 줄이면 다른 도구를 끌 때와 같이 Access 선택도 거둔다.
    허용 목록 · 뿌리 · 에이전트 · 팀 · 자동 수락 규칙 · `created_at` 은 읽은 그대로 다시 쓴다. 연결 열쇠는 문서 밖의 저장소(`connection_keys`)라 건드리지 않는다.

    `put_connection` 으로 같은 일을 하지 않는 까닭: 그것은 문서를 통째로 다시 검증 · 정규화해서 쓴다. 손대지 않은 칸까지 다시 재면(뿌리 경로의 `resolve()`, 자동 수락 규칙의
    로스터 대조) 기억 한 칸을 바꾸다가 다른 칸이 달라지거나 기억과 상관없는 이유로 거절된다. 그래서 읽고-고치고-쓰기를 잠금 하나 안에서 하고 그 두 칸만 바꾼다.
    돌려주는 값은 (저장된 문서, 바뀌었는가)다 - 이미 그 값이면 파일도 감사 기록도 건드리지 않는다(`revoke_connection` 처럼 두 번 불러도 같다)."""
    wanted = memory_capabilities(mode)
    path = connection_path(conn_id)
    if path is None:
        raise NotFound("Connection not found")
    with _lock():
        cur, unreadable = _read_obj_checked(path)
        if unreadable:
            raise OSError(f"Connection file {conn_id} is temporarily unreadable")
        if cur is None:
            if path.exists():
                raise Conflict("The saved connection file is unreadable — fix or remove it first")
            raise NotFound("Connection not found")
        if cur.get("id") != conn_id:
            raise NotFound("Connection not found")        # 문서 안의 id 가 파일 이름과 다르면 연결이 아니다 - `get_connection` · `list_connections` 와 같은 규칙
        if cur.get("revoked_at"):
            raise Conflict("This connection was revoked. Create a new connection with a different ID")
        can = cur.get("can")
        if can is not None and not isinstance(can, dict):
            raise Conflict("The saved connection's capabilities are malformed — fix the file first")
        can = can or {}
        if research_connection.is_research_id(conn_id) or can.get(research_connection.CAPABILITY) is True:
            # 연구 연결은 독점 능력이라 다른 능력이 읽히지 않는다 - 기억을 켰다고 답하고 실제로는 꺼져 있게 두지 않는다
            raise Invalid("A research connection stands alone and has no memory tools to change")
        if all((can.get(name) is True) == on for name, on in wanted.items()):
            return cur, False
        updated = {**cur, "can": {**can, **wanted}, "updated_at": _now()}
        _retire_assistant_access(cur, updated)
        atomic_io.write_json(path, updated)
    from backend import audit

    audit.record("connection_saved", f"Connection memory set to {mode}", connection=conn_id, data_root=storage.root())
    return updated, True


def set_connection_access(conn_id: Any, *, chat_operate: Optional[bool] = None, add_agents: Any = (),
                          add_roots: Any = (), messages: Optional[bool] = None, add_peers: Any = (),
                          remove_peers: Any = (), dev_loop: Optional[bool] = None,
                          routines: Optional[bool] = None, handoffs: Optional[bool] = None, add_contexts: Any = (),
                          remove_contexts: Any = (), agent_tools: Optional[bool] = None,
                          threads: Optional[bool] = None,
                          everything: Optional[bool] = None,
                          pa_auto_mode: Optional[bool] = None,
                          personal_assistant: Optional[bool] = None,
                          permission_tier: Optional[str] = None,
                          account_label: Any = _UNSET) -> tuple[dict[str, Any], list[str]]:
    """이미 있는 연결의 봇 대화 능력(`can.chat_operate`, D587)을 켜고 끄거나 허용 에이전트(`allow.agents`) · 작업 폴더 뿌리(`allow.workspace_roots`)를 **더한다**
    (`nabla connections set --chat-operate · --agent · --workspace-root`). `set_connection_memory` 와 같은 읽고-고치고-쓰기이고 그 칸들과 `updated_at` 만 바꾼다(빼는 길은 없다 -
    빼기는 화면 · PUT 의 일이다). 뿌리는 `normalize_roots` 가 이미 있는 뿌리와 함께 다시 재므로 같은 이름 · 다른 폴더는 400 이다. 그 연결 종류가 켤 수 없으면 400 이고
    저장 검증과 같은 문장이다. CLI 는 데이터 뿌리의 파일을 직접 쓰는 사람의 길이라 세션 전용 능력도 켠다(`events` 와 같다). 돌려주는 값은 (저장된 문서, 바뀐 것의 말)이다.

    Nabla network(D592): `messages` 는 `can.messages` 를 켜고 끄고, `add_peers` · `remove_peers` 는 짝(`allow.message_peers`)을 더하고 뺀다(`--messages` · `--message-peer` ·
    `--remove-message-peer`). 짝으로 자기 자신은 받지 않고, 짝이 될 연결이 지금 있는지는 묻지 않는다(뒤에 만들 연결을 미리 적을 수 있다 — 받는 쪽 판정이 그때 다시 잰다).

    dev loop(D629): `dev_loop` 는 `can.dev_loop` 를 켜고 끈다(`--dev-loop`) — 프로젝트 목록 · 더하기 · worktree 만들기의 MCP 도구 넷.

    기억 컨텍스트(D719): `add_contexts` · `remove_contexts` 는 `allow.memory_contexts` 의 열쇠(`team:<id>` · `project:<id>`)를 더하고 뺀다
    (`--memory-context` · `--remove-memory-context`). 구역이 있는 연결은 더하지 못한다.

    에이전트 도구(D754): `agent_tools` 는 `can.agents` 를 켜고 끈다(`--agent-tools`) — 같은 사람의 에이전트 목록 · 등록 · 일 맡기기의 MCP 도구 셋. personal 연결만 켠다.

    코딩 스레드(D761): `threads` 는 `can.threads` 를 켜고 끈다(`--threads`) — 허락한 폴더의 Chat 스레드를 보고 열고 메시지를 보내는 MCP 도구 일곱.

    모두 쓰기(D813): `everything` 은 이 PC 의 에이전트 · 저장된 팀 · 등록된 프로젝트를 모두 쓰게 한다(`--allow-all`, `connection_reach`). 개인 에이전트의 연결만 켠다. 거짓이면 적힌
    목록만 쓴다고 적는다."""
    from backend.connection_capabilities import capability_kinds

    agents = _id_list(list(add_agents or ()), what="agents", check=_check_agent_id)
    asked_roots = normalize_roots(list(add_roots or ()))
    new_peers = _id_list(list(add_peers or ()), what="message peers", check=_check_conn_id)
    gone_peers = _id_list(list(remove_peers or ()), what="message peers", check=_check_conn_id)
    if conn_id in new_peers:
        raise Invalid("A connection cannot be its own message peer")
    new_contexts = _memory_context_list(list(add_contexts or ()))
    gone_contexts = _memory_context_list(list(remove_contexts or ()))
    path = connection_path(conn_id)
    if path is None:
        raise NotFound("Connection not found")
    with _lock():
        cur, unreadable = _read_obj_checked(path)
        if unreadable:
            raise OSError(f"Connection file {conn_id} is temporarily unreadable")
        if cur is None:
            if path.exists():
                raise Conflict("The saved connection file is unreadable — fix or remove it first")
            raise NotFound("Connection not found")
        if cur.get("id") != conn_id:
            raise NotFound("Connection not found")
        if cur.get("revoked_at"):
            raise Conflict("This connection was revoked. Create a new connection with a different ID")
        can, allow = cur.get("can"), cur.get("allow")
        if (can is not None and not isinstance(can, dict)) or (allow is not None and not isinstance(allow, dict)):
            raise Conflict("The saved connection is malformed — fix the file first")
        can, allow = dict(can or {}), dict(allow or {})
        if research_connection.is_research_id(conn_id) or can.get(research_connection.CAPABILITY) is True:
            raise Invalid("A research connection stands alone and its tools cannot change")
        kinds = capability_kinds().get("chat_operate") or ()
        if chat_operate is True and (cur.get("kind") or "local") not in kinds:
            raise Invalid(_CAN_KIND_HINT["chat_operate"])
        if messages is True and (cur.get("kind") or "local") not in (capability_kinds().get("messages") or ()):
            raise Invalid(_CAN_KIND_HINT["messages"])
        if dev_loop is True and (cur.get("kind") or "local") not in (capability_kinds().get("dev_loop") or ()):
            raise Invalid(_CAN_KIND_HINT["dev_loop"])
        if routines is True and (cur.get("kind") or "local") not in (capability_kinds().get("routines") or ()):
            raise Invalid(_CAN_KIND_HINT["routines"])
        if handoffs is True and (cur.get("kind") or "local") not in (capability_kinds().get("handoffs") or ()):
            raise Invalid(_CAN_KIND_HINT["handoffs"])
        if agent_tools is True and (cur.get("kind") or "local") not in (capability_kinds().get("agents") or ()):
            raise Invalid(_CAN_KIND_HINT["agents"])
        if agent_tools is True and not cur.get("tenant"):
            raise Invalid(_AGENTS_TENANT_HINT)
        if everything and not connection_reach.may_open(conn_id, cur.get("kind"), cur.get("tenant")):
            raise Invalid(connection_reach.HINT)
        if threads is True and (cur.get("kind") or "local") not in (capability_kinds().get("threads") or ()):
            raise Invalid(_CAN_KIND_HINT["threads"])
        said: list[str] = []
        if chat_operate is not None and (can.get("chat_operate") is True) != chat_operate:
            can["chat_operate"] = chat_operate
            said.append(f"chats {'on' if chat_operate else 'off'}")
        if messages is not None and (can.get("messages") is True) != messages:
            can["messages"] = messages
            said.append(f"messages {'on' if messages else 'off'}")
        if dev_loop is not None and (can.get("dev_loop") is True) != dev_loop:
            can["dev_loop"] = dev_loop
            said.append(f"dev loop {'on' if dev_loop else 'off'}")
        if routines is not None and (can.get("routines") is True) != routines:
            can["routines"] = routines
            said.append(f"routines {'on' if routines else 'off'}")
        if handoffs is not None and (can.get("handoffs") is True) != handoffs:
            can["handoffs"] = handoffs
            said.append(f"handoffs {'on' if handoffs else 'off'}")
        if agent_tools is not None and (can.get("agents") is True) != agent_tools:
            can["agents"] = agent_tools
            said.append(f"agent tools {'on' if agent_tools else 'off'}")
        if threads is not None and (can.get("threads") is True) != threads:
            can["threads"] = threads
            said.append(f"coding threads {'on' if threads else 'off'}")
        if everything and allow.get("all") is not True:
            allow = connection_reach.widened(allow)
            said.append("every agent, team and project allowed")
        elif everything is False and allow.get("all") is not False:
            allow["all"] = False
            said.append("only the listed agents, teams and folders allowed")
        old_peers = message_peers(cur)
        kept = [p for p in old_peers if p not in gone_peers]
        added = [p for p in new_peers if p not in kept]
        if len(kept) + len(added) > MESSAGE_PEERS_MAX:
            raise Invalid(f"A connection has at most {MESSAGE_PEERS_MAX} message peers")
        if added or len(kept) != len(old_peers):
            if kept + added:
                allow["message_peers"] = kept + added
            else:
                allow.pop("message_peers", None)
            if added:
                said.append("message peers " + ", ".join(added) + " added")
            if len(kept) != len(old_peers):
                said.append("message peers " + ", ".join(p for p in old_peers if p in gone_peers) + " removed")
        old_contexts = memory_contexts(cur)
        kept_contexts = [k for k in old_contexts if k not in gone_contexts]
        added_contexts = [k for k in new_contexts if k not in kept_contexts]
        if added_contexts and cur.get("tenant") is not None:
            raise Invalid(_MEMORY_CONTEXTS_TENANT_HINT)
        from backend.memory import contexts as memory_context_keys

        if len(kept_contexts) + len(added_contexts) > memory_context_keys.CONNECTION_MAX:
            raise Invalid(f"A connection has at most {memory_context_keys.CONNECTION_MAX} team and project memory keys")
        if added_contexts or len(kept_contexts) != len(old_contexts):
            if kept_contexts + added_contexts:
                allow["memory_contexts"] = kept_contexts + added_contexts
            else:
                allow.pop("memory_contexts", None)
            if added_contexts:
                said.append("memory " + ", ".join(added_contexts) + " added")
            if len(kept_contexts) != len(old_contexts):
                said.append("memory " + ", ".join(k for k in old_contexts if k in gone_contexts) + " removed")
        have = [a for a in allow.get("agents") or [] if isinstance(a, str)]
        new = [a for a in agents if a not in have]
        if len(have) + len(new) > LIST_MAX:
            raise Invalid(f"A connection allows at most {LIST_MAX} agents")
        if new:
            allow["agents"] = have + new
            said.append("agents " + ", ".join(new) + " added")
        old_roots = [r for r in allow.get("workspace_roots") or [] if isinstance(r, dict)]
        fresh = [r for r in asked_roots if r not in old_roots]
        if fresh:
            allow["workspace_roots"] = normalize_roots(old_roots + fresh)
            said.append("workspace roots " + ", ".join(r["name"] for r in fresh) + " added")
        before = cur.copy()
        if pa_auto_mode is not None:
            if not isinstance(pa_auto_mode, bool):
                raise Invalid("pa_auto_mode must be true or false")
            if (cur.get("pa_auto_mode") is True) != pa_auto_mode or cur.get("permission_tier") != _tier_of(pa_auto_mode):
                cur["pa_auto_mode"], cur["permission_tier"] = pa_auto_mode, _tier_of(pa_auto_mode)
                cur.pop("full_access_expires_at", None)
                said.append(f"pa auto mode {'on' if pa_auto_mode else 'off'}")
        if permission_tier is not None:
            if not pa_confirmation.valid_permission_tier(permission_tier):
                raise Invalid("permission_tier must be one of " + ", ".join(pa_confirmation.PERMISSION_TIERS))
            permission_tier = pa_confirmation.stored_tier(permission_tier)
            if cur.get("permission_tier") != permission_tier:
                cur["permission_tier"] = permission_tier
                cur["pa_auto_mode"] = permission_tier == pa_confirmation.DONT_ASK
                if permission_tier != pa_confirmation.DONT_ASK:
                    cur.pop("full_access_expires_at", None)
                said.append(f"permission tier {permission_tier}")
        if account_label is not _UNSET:
            norm_lbl = _normalize_single_line(account_label, what="account_label", limit=ACCOUNT_LABEL_CHARS)
            if norm_lbl is None:
                if "account_label" in cur:
                    cur.pop("account_label", None)
                    said.append("account label cleared")
            elif cur.get("account_label") != norm_lbl:
                cur["account_label"] = norm_lbl
                said.append(f"account label {norm_lbl}")
        if personal_assistant is not None:
            if not isinstance(personal_assistant, bool):
                raise Invalid("personal_assistant must be true or false")
            if cur.get("personal_assistant") is not personal_assistant:
                cur["personal_assistant"] = personal_assistant
                said.append(f"personal assistant {'on' if personal_assistant else 'off'}")
        if not said:
            return cur, []
        cur["can"], cur["allow"], cur["updated_at"] = can, allow, _now()
        _retire_assistant_access(before, cur)
        atomic_io.write_json(path, cur)
    from backend import audit

    audit.record("connection_saved", "Connection access changed: " + "; ".join(said), connection=conn_id, data_root=storage.root())
    return cur, said


def revoke_connection(conn_id: Any) -> dict[str, Any]:
    """연결 철회 — 그 뒤의 위임 · 후속 · 승인은 거절된다. 이미 승인된 run 은 사람이 따로 멈춘다(마스터 플랜 §3.7). 두 번 불러도 같다."""
    path = connection_path(conn_id)
    with _lock():
        cur = _read_obj(path)
        if cur is None:
            raise NotFound("Connection not found")
        if not cur.get("revoked_at"):
            cur["revoked_at"] = cur["updated_at"] = _now()
            atomic_io.write_json(path, cur)
    return cur


def _live_connection(conn_id: Any, parent: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """위임 · 후속에 쓸 수 있는 연결 — 없으면 404, 철회됐거나 위임을 못 하면 403. **새 위임**(`parent` 없음)은 Personal 연결이 못 한다(hub08 이전에
    저장된 `can.delegate` 가 참인 personal 파일도 거절한다 — 그 연결의 Task 는 사람이 보고에서 위임한 것뿐이다). **후속**은 부모 Task 를 받아
    `_can_run` 과 같은 판정이다 — Personal 연결도 보고에서 나온 Task 의 후속은 사람이 연다(그 승인은 사람이고 MCP 의 후속 도구는 Personal
    연결에 여전히 없다)."""
    conn = get_connection(conn_id)
    if conn is None:
        raise NotFound("Connection not found. Create it in Nabla first (nabla connections add)")
    if conn.get("revoked_at"):
        raise Forbidden("This connection was revoked in Nabla")
    allowed = _can_run(conn, parent) if parent is not None else (conn.get("kind") != "personal" and _delegates(conn))
    if not allowed:
        raise Forbidden("This connection cannot delegate tasks")
    return conn


def _delegates(conn: dict[str, Any]) -> bool:
    """MCP 로 Task 를 맡기는 연결인가 — 위임 능력(`can.delegate`)이 켜졌거나 연구 연결이다. 연구 연결은 `delegate` 가 꺼져 있지만 한 팀을 시작한다 —
    무엇을 맡길 수 있는지는 `research_connection.violation` 이 따로 잰다."""
    return bool((conn.get("can") or {}).get("delegate")) or research_connection.is_research(conn)


def _can_run(conn: Optional[dict[str, Any]], task: dict[str, Any]) -> bool:
    """이 연결이 이 Task 의 run 을 시작할 수 있는가(승인 · 시작 직전의 재확인). 철회됐거나 없으면 거짓이다. MCP 로 맡긴 Task 는 연결에
    위임 능력(`can.delegate`) 또는 연구 능력(`can.research_scan`)이 있어야 하고, Personal 연결은 위임 능력이 없으므로 **사람이 보고에서 위임한** Task(`source.kind ==
    "report"`)와 **사람이 승인할 실행 요청**(`source.kind == "run_request"`, D472)만 시작한다 — 그 누름이 승인이고 범위는 연결의 `allow` 다.
    실행 요청은 연결이 지금도 팀 초안 능력을 켜고 있을 때만이다(사람이 끄면 이미 기다리던 요청도 시작하지 못한다). 채팅 엔진의 실행 요청(D655)은 그 연결이
    지금도 엔진 능력(`chat_engine`)을 켜고 있을 때만이다 - 엔진 연결은 위임 능력이 없어도 사람이 승인한 그 요청만 시작한다."""
    if is_agent_session(task):
        return True
    if conn is None or conn.get("revoked_at"):
        return False
    if engine_requester(task) is not None:
        from backend import chat_engine
        from backend.connection_capabilities import capability_on

        return capability_on(conn.get("can"), conn.get("kind"), chat_engine.CAPABILITY)
    if conn.get("kind") == "personal":
        kind = source_of(task).get("kind")
        if kind == RUN_REQUEST:
            from backend.connection_capabilities import capability_on

            return capability_on(conn.get("can"), "personal", "team_drafts")
        return kind == "report"
    return _delegates(conn)


# ── Task ─────────────────────────────────────────────────────────────
_CREATE_FIELDS = ("connection", "request_id", "agent_id", "team_id", "plan_id", "member", "task", "context",
                  "completion_criteria", "workspace", "permission", "origin", "model", "effort", "manager")
_CREATE_HINT = ("Task fields are connection, request_id, agent_id, team_id or plan_id (with optional member), "
                "task, context, completion_criteria, workspace, permission, origin, manager, and model and effort for agent_id")
_PLAN_ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
# 고른 모델(서브모델 이름 - agy 처럼 띄어쓰기 · 괄호가 든 이름도 있다)과 강도의 꼴. 이 에이전트에서 되는 값인지는 `task_conditions.pick_problem` 이 잰다(D551)
_MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/()\[\]+-]{0,119}$")
_EFFORT_NAME = re.compile(r"^[a-z]{1,16}$")


def task_id_for(connection: str, request_id: str) -> str:
    """멱등 키(연결 + request_id) → Task id. 연결이 키에 들어가므로 다른 연결의 같은 request_id 는 다른 Task 다."""
    return "task_" + hashlib.sha256(f"{connection}\n{request_id}".encode("utf-8")).hexdigest()[:32]


def source_of(task: Any) -> dict[str, Any]:
    """Task 가 어디서 비롯됐는가 — `{"kind": "chat"}`(MCP 로 맡긴 것), `{"kind": "report", "report_id": …}`(사람이 보고에서
    위임한 것, hub08) 또는 `{"kind": "run_request"}`(personal 연결이 팀 실행을 사람에게 청한 것, D472). 옛 Task 에는 칸이 없어 `.get` 폴백으로
    chat 이다(불변식 5 와 같은 규칙)."""
    src = task.get("source") if isinstance(task, dict) else None
    if isinstance(src, dict) and src.get("kind") == "remote_mcp":
        return {key: src.get(key) for key in ("kind", "app", "client", "delegation")}
    if isinstance(src, dict) and src.get("kind") == "report" and isinstance(src.get("report_id"), str):
        return {"kind": "report", "report_id": src["report_id"]}
    if isinstance(src, dict) and src.get("kind") == RUN_REQUEST:
        return {"kind": RUN_REQUEST}
    if isinstance(src, dict) and src.get("kind") == AGENT_SESSION:
        return {key: src.get(key) for key in ("kind", "agent_id", "run_id", "session_id", "chat_id", "scope_id") if src.get(key) is not None}
    return {"kind": "chat"}


def is_run_request(task: Any) -> bool:
    return source_of(task)["kind"] == RUN_REQUEST


def is_agent_session(task: Any) -> bool:
    return source_of(task)["kind"] == AGENT_SESSION


def _agent_session_conn() -> dict[str, Any]:
    return {"id": AGENT_SESSION_CONNECTION, "kind": "local", "service": "nabla",
            "allow": {"agents": [], "teams": [], "workspace_roots": [], "max_permission": "edits"}}


def engine_requester(task: Any) -> Optional[dict[str, Any]]:
    """채팅 엔진이 낸 실행 요청(D655)이면 그 요청자 칸 `{kind: "engine", agent, agent_name, thread, instance}`, 아니면 None. 실행 요청이 아닌 Task 의 칸은 읽지 않는다 -
    `agent` 는 계약 4.4 의 호출자(Nabla 에이전트 id 또는 `basic:<instance>`)이고 `thread` 는 엔진 스레드 id 다."""
    if not is_run_request(task):
        return None
    req = task.get("requester")
    if not isinstance(req, dict) or req.get("kind") != ENGINE_REQUESTER:
        return None
    return req if isinstance(req.get("agent"), str) and isinstance(req.get("thread"), str) else None


def fingerprint_of(task: dict[str, Any]) -> str:
    """요청 내용의 지문 — 맡을 쪽 · 지시 · 폴더(별칭 꼴) · 권한 · 출처 · 부모의 정규 JSON sha256. 승인은 이 값에 붙는다. 폴더는
    요청이 보낸 별칭이다 — 그 별칭이 가리키는 절대 경로가 그 사이 바뀌었는지는 승인 직전에 다시 해석해 따로 잰다. 보고에서 온 Task 는
    그 보고(`source`)도 지문에 든다 — chat Task 의 지문은 `source` 칸이 생기기 전과 같다(옛 Task 의 승인이 깨지지 않는다).
    계획(`plan_id`) 위임은 라우트 캐시 해석 전후에도 지문이 같아야 하므로(`request_id` 멱등 재시도가 만료 뒤에도 먼저 작동하도록)
    `plan_id` · `member` · `plan_team_id` 로 지문을 계산한다. 실행 요청(D472)은 요청 때의 팀 판(`team_version`)도 지문에 든다 - 승인이 그 판에
    붙는다. 칸이 있을 때만 넣으므로 다른 Task 의 지문은 그대로다."""
    core = {key: task.get(key) for key in ("assignee", "brief", "workspace_ref", "permission", "origin", "parent_task")}
    core["assignee"] = team_compat.hash_assignee(core["assignee"])         # 지문은 옛 키 이름으로 계산한다 - 저장된 Task 의 지문과 같은 바이트(D501)
    if isinstance(task.get("plan_id"), str) and task.get("plan_id") and not task.get("parent_task"):
        core["assignee"] = {
            "plan_id": task.get("plan_id"),
            "member": task.get("member"),
            "team_id": task.get("plan_team_id"),
        }
    src = source_of(task)
    if src["kind"] != "chat":
        core["source"] = src
    if src["kind"] == RUN_REQUEST and isinstance(task.get("team_version"), str) and task["team_version"]:
        core["team_version"] = task["team_version"]
    engine = engine_requester(task)
    if engine is not None:
        # 채팅 엔진의 요청(D655) - 승인이 누가(에이전트) 어느 스레드에서 청했는지에도 붙는다. 보이는 이름(`agent_name`)은 들지 않는다(이름이 바뀌어도 같은 요청이다)
        core["requester"] = {key: engine.get(key) for key in ("kind", "agent", "thread")}
    if isinstance(task.get("pick"), dict) and task["pick"]:
        core["pick"] = task["pick"]                  # 고른 모델 · 강도(D551) - 같은 request_id 로 다른 모델을 청하면 다른 요청이다. 칸이 없으면 지문은 그대로다
    init_mgr = task.get("initial_manager")
    if not isinstance(init_mgr, dict) and isinstance(task.get("manager"), dict) and "initial_manager" not in task and not task.get("assignment_history"):
        init_mgr = task.get("manager")
    if isinstance(init_mgr, dict) and isinstance(init_mgr.get("kind"), str) and isinstance(init_mgr.get("id"), str):
        # 초기 관리자 지정은 멱등성 충돌 판정에 포함한다. 이후 set_manager 로 바뀌어도 initial_manager 는 불변이라 승인 지문이 깨지지 않는다.
        core["manager"] = {"kind": init_mgr["kind"], "id": init_mgr["id"]}
    data = json.dumps(core, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def task_path(task_id: Any) -> Optional[Path]:
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        return None
    return safepath.child(tasks_dir(), task_id, ".json")


def read_task(task_id: Any) -> Optional[dict[str, Any]]:
    return _read_obj(task_path(task_id))


def _write_task(task: dict[str, Any]) -> None:
    path = task_path(task.get("id"))
    if path is None:                                  # 이 모듈이 지은 id 뿐이라 오지 않는다 — 오면 쓰지 않는다
        raise Invalid("Invalid task ID")
    atomic_io.write_json(path, task)
    from backend import reports

    reports.index_task_update(task)


def _permission(value: Any) -> str:
    if value == "full":
        raise Forbidden("Full permission is never available through delegation — use plan or edits")
    if value not in PERMISSIONS:
        raise Invalid("permission must be plan or edits")
    return str(value)


def _origin(value: Any) -> Optional[dict[str, Any]]:
    """모델이 도구 인자로 보낸 출처 — 표시일 뿐 인증이 아니다(`claimed: true`)."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"service", "conversation_ref"}:
        raise Invalid("origin holds service and conversation_ref")
    out: dict[str, Any] = {}
    service = value.get("service")
    if service is not None:
        if not isinstance(service, str) or not _SERVICE.fullmatch(service):
            raise Invalid("origin.service must be a short lowercase name such as chatgpt, claude or gemini")
        out["service"] = service
    ref = value.get("conversation_ref")
    if ref is not None:
        if not isinstance(ref, str) or not ref.strip() or len(ref) > REF_CHARS or any(ord(c) < 32 for c in ref):
            raise Invalid(f"origin.conversation_ref must be one line of up to {REF_CHARS} characters")
        out["conversation_ref"] = ref
    if not out:
        return None
    out["claimed"] = True
    return out


def _pick(model: Any, effort: Any) -> dict[str, str]:
    """위임 요청이 고른 모델(서브모델 이름) · 강도의 꼴만 본다(D551). 이 에이전트에서 되는 값인지는 범위 검사 뒤 `task_conditions.pick_problem` 이 잰다."""
    out: dict[str, str] = {}
    if model is not None:
        if not isinstance(model, str) or not _MODEL_NAME.fullmatch(model.strip()):
            raise Invalid("model must be a model name from list_agents (up to 120 characters)")
        out["model"] = model.strip()
    if effort is not None:
        if not isinstance(effort, str) or not _EFFORT_NAME.fullmatch(effort.strip()):
            raise Invalid("effort must be an effort level from list_agents, such as low, medium, high or max")
        out["effort"] = effort.strip()
    return out


def _brief(task: Any, context: Any, criteria: Any) -> dict[str, Any]:
    out = {"task": _text(task, TASK_CHARS, what="task"),
           "context": _text(context, CONTEXT_CHARS, what="context", required=False),
           "completion_criteria": []}
    if criteria is not None:
        if not isinstance(criteria, list) or len(criteria) > CRITERIA_MAX:
            raise Invalid(f"completion_criteria must be a list of up to {CRITERIA_MAX} items")
        out["completion_criteria"] = [_text(c, CRITERION_CHARS, what="Each completion criterion") for c in criteria]
    return out


_AGENT_SESSION_FIELDS = ("request_id", "agent_id", "team_id", "model", "effort", "task", "context",
                         "completion_criteria", "permission", "use_current_workspace")
_AGENT_SESSION_HINT = ("Agent session delegation fields are request_id, agent_id or team_id, task, context, "
                       "completion_criteria, permission, use_current_workspace, and model and effort for agent_id")


def parse_agent_session_task(body: Any, *, source: dict[str, Any], workspace: Optional[str] = None) -> dict[str, Any]:
    """Nabla 가 띄운 에이전트 세션의 위임 제안(`POST /api/memory/session/tasks`) → 정규화한 초안.
    임의의 로컬 경로는 받지 않으며 `use_current_workspace=True` 일 때만 서버가 기억 열쇠에 묶어 둔 작업 폴더를 쓴다.
    권한은 `plan` · `edits` 만 허용하고 `full` 은 거절한다."""
    if not isinstance(body, dict):
        raise Invalid("A task request must be a JSON object")
    if set(body) - set(_AGENT_SESSION_FIELDS):
        raise Invalid(_AGENT_SESSION_HINT)
    request_id = body.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise Invalid("request_id must be 1-128 letters, digits, underscores or hyphens")
    agent_id, team_id = body.get("agent_id"), body.get("team_id")
    if (agent_id is None) == (team_id is None):
        raise Invalid("Give exactly one of agent_id or team_id")
    if agent_id is not None:
        if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
            raise Invalid("agent_id is not a valid agent ID")
        assignee: dict[str, str] = {"agent_id": agent_id}
    else:
        _check_team_id(team_id)
        assignee = {"team_id": str(team_id)}
    use_ws = body.get("use_current_workspace", False)
    if not isinstance(use_ws, bool):
        raise Invalid("use_current_workspace must be true or false")
    if use_ws and not workspace:
        raise Invalid("This session has no workspace bound — omit use_current_workspace to use a scratch folder")
    stable_origin = {"kind": AGENT_SESSION, **{k: v for k, v in source.items() if k in ("agent_id", "chat_id", "scope_id") and v}}
    stable_source = {"kind": AGENT_SESSION, **{k: v for k, v in source.items() if k in ("agent_id", "session_id", "chat_id", "scope_id") and v}}
    if not source.get("chat_id") and source.get("run_id"):
        stable_origin["run_id"] = source["run_id"]
        stable_source["run_id"] = source["run_id"]
    out: dict[str, Any] = {
        "connection": AGENT_SESSION_CONNECTION,
        "request_id": request_id,
        "assignee": assignee,
        "brief": _brief(body.get("task"), body.get("context"), body.get("completion_criteria")),
        "workspace_ref": "current-workspace" if use_ws else None,
        "workspace": workspace if use_ws else None,
        "permission": _permission("plan" if body.get("permission") is None else body.get("permission")),
        "origin": stable_origin,
        "source": stable_source,
        "parent_task": None,
    }
    pick = _pick(body.get("model"), body.get("effort"))
    if pick:
        if "agent_id" not in assignee:
            raise Invalid("model and effort apply to agent_id tasks only — a team sets them per node")
        out["pick"] = pick
    return out


def parse_create(body: Any) -> dict[str, Any]:
    """`POST /api/tasks` 본문 → 정규화한 초안. 형식만 본다(연결 · 범위 · 실재는 따로)."""
    if not isinstance(body, dict):
        raise Invalid("A task request must be a JSON object")
    body = team_compat.upgrade_id_key(body)           # 옛 이름 `squad_id` 를 받는다(D501)
    if set(body) - set(_CREATE_FIELDS):
        raise Invalid(_CREATE_HINT)
    conn_id = body.get("connection")
    if not valid_connection_id(conn_id):
        raise Invalid("connection must be a connection ID")
    request_id = body.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise Invalid("request_id must be 1-128 letters, digits, underscores or hyphens")
    agent_id, team_id = body.get("agent_id"), body.get("team_id")
    plan_id, member = body.get("plan_id"), body.get("member")
    plan_team_id: Optional[str] = None
    if plan_id is not None:
        if not isinstance(plan_id, str) or not _PLAN_ID.fullmatch(plan_id.strip()):
            raise Invalid("plan_id is not a valid plan ID")
        plan_id = plan_id.strip()
        if agent_id is not None:
            raise Invalid("Give either plan_id or agent_id, not both")
        if team_id is not None and member is not None:
            raise Invalid("Cannot specify both member and team_id with plan_id")
        if team_id is not None:
            _check_team_id(team_id)
            plan_team_id = str(team_id)
        if member is not None:
            if not isinstance(member, str) or not _PLAN_ID.fullmatch(member.strip()):
                raise Invalid("member is not a valid agent ID or member ID")
            member = member.strip()
        assignee: dict[str, str] = {}
    else:
        if member is not None:
            raise Invalid("member can only be used with plan_id")
        if (agent_id is None) == (team_id is None):
            raise Invalid("Give exactly one of agent_id, team_id or plan_id")
        if agent_id is not None:
            if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
                raise Invalid("agent_id is not a valid agent ID")
            assignee = {"agent_id": agent_id}
        else:
            _check_team_id(team_id)
            assignee = {"team_id": team_id}
    out = {
        "connection": conn_id,
        "request_id": request_id,
        "assignee": assignee,
        "brief": _brief(body.get("task"), body.get("context"), body.get("completion_criteria")),
        "workspace_ref": parse_workspace_ref(body.get("workspace")),
        # 권한을 안 주면 plan(읽기 전용) — 새 연결의 상한 기본도 plan 이라 생략한 첫 위임이 403 으로 튕기지 않는다
        "permission": _permission("plan" if body.get("permission") is None else body.get("permission")),
        "origin": _origin(body.get("origin")),
        "parent_task": None,
    }
    pick = _pick(body.get("model"), body.get("effort"))
    if pick:
        if "agent_id" not in assignee:
            raise Invalid("model and effort apply to agent_id tasks only — a team or route plan sets them per node")
        out["pick"] = pick
    if plan_id is not None:
        out["plan_id"] = plan_id
        out["member"] = member
        out["plan_team_id"] = plan_team_id
    if "manager" in body and body["manager"] is not None:
        out["manager"] = parse_manager_spec(body["manager"], allow_none=False)
    return out


def parse_manager_spec(value: Any, *, allow_none: bool = True) -> Optional[dict[str, str]]:
    """관리 책임자 입력 `{kind: "personal_agent" | "agent", id: <id>}` 또는 None 을 검증한다(값을 되비추지 않는다)."""
    if value is None:
        if allow_none:
            return None
        raise Invalid('manager must be {"kind": "personal_agent" | "agent", "id": <agent ID>}')
    if not isinstance(value, dict) or set(value) != {"kind", "id"}:
        raise Invalid('manager must be {"kind": "personal_agent" | "agent", "id": <agent ID>}')
    kind = value.get("kind")
    ident = value.get("id")
    if kind not in MANAGER_KINDS or not isinstance(ident, str) or not ident:
        raise Invalid('manager must be {"kind": "personal_agent" | "agent", "id": <agent ID>}')
    from backend.agent_ids import is_reserved

    if is_reserved(ident):
        raise Forbidden("Del and other design assistants cannot manage tasks")
    if kind == "personal_agent":
        if not valid_connection_id(ident):
            raise Invalid("manager.id is not a valid personal agent ID")
    else:
        if not _AGENT_ID.fullmatch(ident):
            raise Invalid("manager.id is not a valid agent ID")
    return {"kind": kind, "id": ident}


def resolve_manager(spec: Optional[dict[str, str]], *, conn: Optional[dict[str, Any]] = None) -> Optional[dict[str, str]]:
    """관리 책임자 실재 · 표시 이름 · 구역(tenant) 경계를 확인한다(스레드에서)."""
    if spec is None:
        return None
    kind, ident = spec["kind"], spec["id"]
    from backend.agent_ids import is_reserved

    if is_reserved(ident):
        raise Forbidden("Del and other design assistants cannot manage tasks")
    caller_tenant = conn.get("tenant") if isinstance(conn, dict) else None
    if kind == "personal_agent":
        from backend import reports

        doc = reports.get_agent(ident)
        if doc is None:
            raise NotFound("Personal agent not found")
        bound = get_connection(doc.get("connection"))
        bound_tenant = bound.get("tenant") if isinstance(bound, dict) else None
        if caller_tenant is not None:
            if bound is None or bound_tenant != caller_tenant:
                raise NotFound("Personal agent not found")
        elif bound_tenant is not None:
            raise NotFound("Personal agent not found")
        name = str(doc.get("name") or "").strip() or ident
        return {"kind": "personal_agent", "id": ident, "name": name}
    from backend import roster

    if caller_tenant is not None:
        allowed = (conn.get("allow") or {}).get("agents") or []
        if ident not in allowed:
            raise Forbidden(f"This agent is not allowed for this connection. {access_where(conn, allow='allow it')}")
    doc = roster.get_agent(ident)
    if doc is None:
        raise NotFound("Agent not found")
    name = str(doc.get("name") or "").strip() or ident
    return {"kind": "agent", "id": ident, "name": name}


def manager_of(task: Any) -> Optional[dict[str, str]]:
    """root Task 에 영속 저장된 현재 관리 책임자(증거가 없는 기존 Task 는 None — 요청자·실행자에서 추론하지 않는다)."""
    if not isinstance(task, dict):
        return None
    raw = task.get("manager")
    if not isinstance(raw, dict):
        return None
    kind, ident = raw.get("kind"), raw.get("id")
    if kind not in MANAGER_KINDS or not isinstance(ident, str) or not ident:
        return None
    name = raw.get("name")
    return {"kind": kind, "id": ident, "name": name.strip() if isinstance(name, str) and name.strip() else ident}


def manager_version_of(task: Any) -> int:
    """관리 책임 전용 단조 증가 버전(기존 Task 는 0)."""
    if not isinstance(task, dict):
        return 0
    raw = task.get("manager_version")
    return raw if type(raw) is int and raw >= 0 else 0


def manager_revision_of(task: Any) -> Optional[str]:
    """관리 책임 전용 CAS 표지(16진 16자) — root Task id · manager_version · manager 만으로 계산해 실행 진행률 변화에 흔들리지 않는다."""
    if not isinstance(task, dict) or not isinstance(task.get("id"), str) or not task["id"]:
        return None
    mgr = manager_of(task)
    # 표시 이름 변화가 아니라 (kind, id) 정체성과 단조 버전에만 묶는다
    ident = {"kind": mgr["kind"], "id": mgr["id"]} if mgr is not None else None
    seed = json.dumps([task["id"], manager_version_of(task), ident], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def assignment_history_of(task: Any) -> list[dict[str, Any]]:
    """root Task 의 추가 전용 담당·관리자 변경 이력(기존 Task 는 빈 목록)."""
    if not isinstance(task, dict):
        return []
    raw = task.get("assignment_history")
    if not isinstance(raw, list):
        return []
    return [dict(entry) for entry in raw if isinstance(entry, dict) and entry.get("role") in ASSIGNMENT_ROLES]


def _append_assignment_history(
    cur: dict[str, Any],
    *,
    role: str,
    action: str,
    prev: Optional[dict[str, Any]],
    nxt: Optional[dict[str, Any]],
    at: str,
    by: dict[str, Any],
    reason: Optional[str] = None,
    task_id: Optional[str] = None,
    handoff_id: Optional[str] = None,
) -> dict[str, Any]:
    """이력은 끝에 추가만 허용한다(기존 항목 수정·삭제 금지)."""
    existing = cur.get("assignment_history")
    history = [entry for entry in existing if isinstance(entry, dict)] if isinstance(existing, list) else []
    entry: dict[str, Any] = {
        "seq": len(history) + 1,
        "role": role,
        "action": action,
        "from": dict(prev) if isinstance(prev, dict) else None,
        "to": dict(nxt) if isinstance(nxt, dict) else None,
        "at": at,
        "by": dict(by),
    }
    if reason:
        entry["reason"] = reason
    if task_id:
        entry["task_id"] = task_id
    if handoff_id:
        entry["handoff_id"] = handoff_id
    cur["assignment_history"] = [*history, entry]
    return entry


_PARTICIPANT_FIELDS = ("participants", "shared_context_participants", "context_participants")


def _revoke_participant_entries(cur: dict[str, Any], target_mgr: Optional[dict[str, Any]], *, at: str, reason: str = "manager_transferred") -> None:
    """이전 관리자에게 부여돼 있던 추가 참여자 권한을 세 참여자 필드 전부에서 회수하되 항목 이력은 보존한다."""
    if not isinstance(target_mgr, dict):
        return
    from backend.memory import task_access

    target_ref = task_access.extract_agent_ref(target_mgr, default_kind="personal")
    if not target_ref:
        return
    for field in _PARTICIPANT_FIELDS:
        raw = cur.get(field)
        if not isinstance(raw, list):
            continue
        updated: list[Any] = []
        changed = False
        for item in raw:
            if isinstance(item, dict):
                ref = task_access.extract_agent_ref(item, default_kind="personal")
                if ref == target_ref and not item.get("revoked") and not item.get("revoked_at"):
                    updated.append({**item, "revoked": True, "revoked_at": at, "revoked_reason": reason})
                    changed = True
                    continue
                updated.append(item)
            elif isinstance(item, str):
                ref = task_access.extract_agent_ref(item, default_kind="personal")
                if ref == target_ref:
                    updated.append({"ref": ref, "access": "write", "revoked": True, "revoked_at": at, "revoked_reason": reason})
                    changed = True
                    continue
                updated.append(item)
            else:
                updated.append(item)
        if changed:
            cur[field] = updated


def grant_task_participant(
    task_id: str,
    agent_spec: dict[str, str],
    *,
    access: str = "read",
    handoff_id: Optional[str] = None,
    by: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """`share_context` 승인 시 root Task 에 명시적 참여자 권한(`read` | `write`)을 추가한다. 관리자·실행자는 건드리지 않는다."""
    if access not in ("read", "write"):
        raise Invalid("access must be read or write")
    spec = parse_manager_spec(agent_spec, allow_none=False)
    assert spec is not None
    if task_path(task_id) is None:
        raise NotFound("Task not found")
    root_id = root_task_id(task_id)
    root_doc = read_task(root_id)
    if root_doc is None:
        raise NotFound("Task not found")
    root_conn = get_connection(root_doc.get("connection"))
    resolved = resolve_manager(spec, conn=root_conn)
    assert resolved is not None
    from backend.memory import task_access

    target_ref = task_access.extract_agent_ref(resolved, default_kind="personal")
    stamp = _now()

    def apply(cur: dict[str, Any]) -> None:
        raw = cur.get("participants")
        items = list(raw) if isinstance(raw, list) else []
        kept: list[Any] = []
        for item in items:
            if isinstance(item, dict) and not item.get("revoked") and not item.get("revoked_at"):
                if task_access.extract_agent_ref(item, default_kind="personal") == target_ref:
                    # 기존 활성 항목은 이력으로 남기고 새 권한으로 대체한다
                    kept.append({**item, "revoked": True, "revoked_at": stamp, "revoked_reason": "superseded_grant"})
                    continue
            kept.append(item)
        entry: dict[str, Any] = {
            "kind": resolved["kind"],
            "id": resolved["id"],
            "name": resolved["name"],
            "access": access,
            "granted_at": stamp,
        }
        if handoff_id:
            entry["handoff_id"] = handoff_id
        if isinstance(by, dict):
            entry["granted_by"] = dict(by)
        kept.append(entry)
        cur["participants"] = kept

    return _patch(root_id, apply)


def root_task_id(task_id: str) -> str:
    """`parent_task` 사슬을 거슬러 올라 root Task id 를 찾는다. 사라진 부모와 고리에서 멈춘다."""
    cur_id = task_id
    seen = {cur_id}
    doc = read_task(cur_id)
    while doc is not None:
        parent = doc.get("parent_task")
        if not isinstance(parent, str) or parent in seen:
            break
        doc = read_task(parent)
        if doc is None:
            break
        seen.add(parent)
        cur_id = parent
    return cur_id


def _chain_tasks(root_id: str) -> list[dict[str, Any]]:
    """같은 root Task 에 매달린 사슬의 모든 Task(읽기 전용)."""
    all_tasks = {t["id"]: t for t in list_tasks() if isinstance(t.get("id"), str)}
    if root_id not in all_tasks:
        return []
    children: dict[str, list[str]] = {}
    for tid, doc in all_tasks.items():
        parent = doc.get("parent_task")
        if isinstance(parent, str):
            children.setdefault(parent, []).append(tid)
    out: list[dict[str, Any]] = []
    seen = set()
    pending = [root_id]
    while pending:
        tid = pending.pop()
        if tid in seen:
            continue
        seen.add(tid)
        out.append(all_tasks[tid])
        pending.extend(children.get(tid, ()))
    return out


def _assignee_ref(task: Mapping[str, Any]) -> Optional[dict[str, str]]:
    """Task 의 실행 대상(assignee)을 이력 기록용 `{kind, id, name}` 으로 풀어낸다."""
    doc = task.get("assignee") if isinstance(task.get("assignee"), dict) else {}
    if isinstance(doc.get("agent_id"), str) and doc["agent_id"]:
        from backend import roster

        aid = doc["agent_id"]
        found = roster.get_agent(aid)
        name = str((found or {}).get("name") or "").strip() or aid
        return {"kind": "agent", "id": aid, "name": name}
    if isinstance(doc.get("team_id"), str) and doc["team_id"]:
        sid = doc["team_id"]
        found = storage.get_structure(sid)
        meta = (found or {}).get("meta") if isinstance((found or {}).get("meta"), dict) else {}
        name = str(meta.get("name") or "").strip() or sid
        return {"kind": "team", "id": sid, "name": name}
    return None


def _record_initial_assignee(task: dict[str, Any], actor: dict[str, str]) -> None:
    assignee = _assignee_ref(task)
    if assignee is not None:
        _append_assignment_history(task, role="assignee", action="assigned", prev=None, nxt=assignee,
                                   at=task["created_at"], by=actor, task_id=task["id"])


_AUTH_METHOD_NAMES = frozenset({"session", "token", "tailnet", "human", "system", ""})


def actor_from_auth(auth: Optional[Mapping[str, Any]]) -> Optional[dict[str, str]]:
    """요청의 인증 컨텍스트(`request.state.nabla_auth`)에서 인증 방식 이름이 아닌 실제 행위자 식별자를 뽑는다."""
    if not isinstance(auth, Mapping):
        return None
    kind = auth.get("kind")
    if kind == "account":
        uid = str(auth.get("user_id") or "").strip()
        return {"kind": "member", "id": uid[:80]} if uid else None
    if kind in ("connection", "oauth"):
        cid = str(auth.get("connection") or "").strip()
        return {"kind": "connection", "id": cid[:64]} if cid else None
    tailnet = str((auth.get("login") if kind == "tailnet" else auth.get("tailnet")) or "").strip()
    if tailnet:
        return {"kind": "human", "id": tailnet[:80]}
    owner_ref = str(auth.get("owner_ref") or "").strip()
    if owner_ref:
        return {"kind": "human", "id": owner_ref[:80]}
    sess = str(auth.get("session") or "").strip()
    if sess and sess not in _AUTH_METHOD_NAMES:
        return {"kind": "human", "id": sess[:8]}
    if kind in ("token", "session", "tailnet"):
        return {"kind": "human", "id": "owner"}
    return None


def _history_actor(proof: Optional[Mapping[str, Any]] = None, *, auth: Optional[Mapping[str, Any]] = None,
                   conn_id: Optional[str] = None) -> dict[str, str]:
    """이력(`assignment_history[].by`)의 행위자 — 인증 방식(`session`/`token`) 대신 실제 행위자 식별자를 기록한다."""
    if isinstance(conn_id, str) and conn_id.strip():
        return {"kind": "connection", "id": conn_id.strip()[:64]}
    from_auth = actor_from_auth(auth)
    if from_auth is not None:
        return from_auth
    if isinstance(proof, Mapping):
        by = str(proof.get("by") or "").strip()
        if by == "policy":
            # 같은 주인의 믿는 에이전트 정책(D741)이 적용한 결정 - 사람도 연결도 아니다. 감사의 `audit.actor` 와 같은 `system` 으로 적는다
            pid = str(proof.get("id") or "").strip()
            return {"kind": "system", "id": (pid or "trust-policy")[:80]}
        if by == "member":
            uid = str(proof.get("id") or proof.get("user_id") or "").strip()
            if uid:
                return {"kind": "member", "id": uid[:80]}
        if by == "connection":
            cid = str(proof.get("connection") or proof.get("id") or "").strip()
            if cid:
                return {"kind": "connection", "id": cid[:64]}
        tailnet = str(proof.get("tailnet") or "").strip()
        if tailnet:
            return {"kind": "human", "id": tailnet[:80]}
        for key in ("actor_id", "user_id", "owner_ref", "id"):
            val = str(proof.get(key) or "").strip()
            if val and val not in _AUTH_METHOD_NAMES:
                return {"kind": "human", "id": val[:80]}
        sess = str(proof.get("session") or "").strip()
        if sess and sess not in _AUTH_METHOD_NAMES:
            return {"kind": "human", "id": sess[:8]}
        if by in ("session", "token", "tailnet", "human"):
            return {"kind": "human", "id": "owner"}
    from backend import audit

    cur = audit.current_actor()
    ctype = str(cur.get("type") or "")
    cid = str(cur.get("id") or "").strip()
    if ctype == "member" and cid:
        return {"kind": "member", "id": cid[:80]}
    if ctype == "connection" and cid:
        return {"kind": "connection", "id": cid[:64]}
    if cid and cid not in _AUTH_METHOD_NAMES and cid != "cli":
        return {"kind": "human", "id": cid[:80]}
    return {"kind": "human", "id": "owner"}


def _new_task(conn: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    task = {
        "schema": SCHEMA,
        "id": task_id_for(draft["connection"], draft["request_id"]),
        "connection": draft["connection"],
        "service": conn.get("service") or "other",        # run.json origin 의 service — 연결의 값이다(모델의 주장이 아니다)
        "request_id": draft["request_id"],
        "assignee": draft["assignee"],
        "brief": draft["brief"],
        "workspace_ref": draft.get("workspace_ref"),     # 별칭 꼴 — 지문 · MCP 응답 · 호스티드 행이 쓴다
        "workspace": None,                                # 실행에 쓸 절대 경로 — `_submit` 이 연결로 해석해 채운다(이 PC 에만 있다)
        "permission": draft["permission"],
        "origin": draft["origin"],
        "source": source_of(draft),                       # chat(MCP 로 맡김) 또는 report(사람이 보고에서 위임, hub08)
        "parent_task": draft.get("parent_task"),
        "approval": {"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None},
        "runs": [],
        "status": "requested",
        "result": dict(_EMPTY_RESULT),
        "created_at": now,
        "updated_at": now,
    }
    if isinstance(draft.get("manager"), dict):
        task["manager"] = dict(draft["manager"])
        task["initial_manager"] = {"kind": draft["manager"]["kind"], "id": draft["manager"]["id"]}
    if draft.get("plan_id") is not None:
        task["plan_id"] = draft["plan_id"]
        if draft.get("member") is not None:
            task["member"] = draft["member"]
        if draft.get("plan_team_id") is not None:
            task["plan_team_id"] = draft["plan_team_id"]
    if isinstance(draft.get("route"), dict):
        task["route"] = dict(draft["route"])
    if isinstance(draft.get("execution"), dict):
        task["execution"] = dict(draft["execution"])
    if isinstance(draft.get("runner"), dict):
        # 실행 자리(D651 3단계, `task_threads.placement`) - 후속은 부모의 자리와 그 엔진 스레드를 잇는다(`task_threads.inherited`). 새 위임은 `_submit` 이 범위 검사 뒤에 정한다
        task["runner"] = dict(draft["runner"])
    if isinstance(draft.get("pick"), dict) and draft["pick"]:
        # 고른 모델 · 강도는 계획 위임과 같은 실행 덮개로 run 에 실린다(`task_cost.agent_request_kwargs` - 비용 문 · 승인 창 · 시작이 같은 규칙을 읽는다)
        pick = dict(draft["pick"])
        task["pick"] = pick
        # `mode` 는 싣지 않는다 - 계획의 모드가 아니고, 실으면 후속의 세션 재개 판정(`resume_token_for`)이 fanout 기록을 요구해 재개를 놓친다
        task["execution"] = {"agent_id": draft["assignee"]["agent_id"],
                             **({"submodel": pick["model"]} if pick.get("model") else {}),
                             **({"effort": pick["effort"]} if pick.get("effort") else {})}
    if is_run_request(task):
        # 실행 요청(D472) - 요청 때의 팀 판 · 만료 · 결과 공유(Q-H: 기본 켬, 승인 때 사람이 바꾼다). 지문은 이 칸들 가운데 `team_version` 만 든다
        task["team_version"] = draft.get("team_version")
        task["expires_at"] = draft.get("expires_at")
        task["share_result"] = True
        if isinstance(draft.get("requester"), dict):
            task["requester"] = dict(draft["requester"])     # 채팅 엔진의 요청자(D655) - 엔진 스레드 · 에이전트
    task["fingerprint"] = fingerprint_of(task)
    return task


def _resolve_task_plan(conn: dict[str, Any], task: dict[str, Any]) -> None:
    """`plan_id` 로 요청된 새 Task 의 라우트 계획 검증 및 실행 설정 동결(스레드에서)."""
    plan_id = task.get("plan_id")
    if not isinstance(plan_id, str) or not plan_id or task.get("parent_task"):
        return
    from backend import assignment

    try:
        resolved = assignment.validate_plan_for_delegation(
            plan_id,
            member=task.get("member"),
            team_id=task.get("plan_team_id"),
            connection=conn,
            permission=task.get("permission"),
        )
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("route_stale:"):
            raise Conflict(msg) from None
        raise Invalid(msg) from None

    task["assignee"] = dict(resolved["assignee"])
    task["route"] = {
        "route_id": resolved["route_id"],
        "plan_id": resolved["plan_id"],
        "mode": resolved["mode"],
        "tier": resolved.get("tier"),
        "member": task.get("member"),
        "team_id": task.get("plan_team_id"),
    }
    if isinstance(resolved.get("execution"), dict):
        task["execution"] = dict(resolved["execution"])


def check_scope(conn: dict[str, Any], task: dict[str, Any]) -> None:
    """연결의 **지금** 범위 — 맡을 쪽 · 권한 상한 · 작업 폴더 뿌리. 밖이면 403(무엇이 밖인지는 말하되 값은 되비추지 않는다).

    사람이 허락한 팀(`allow.teams`)은 어느 노드도 연결의 상한을 넘는 권한을 명시하지 못한다(`check_team_nodes`) — 권한을 안 적은 노드는
    run 이 시작될 때 상한으로 채워진다(`cap_team_nodes`). 이 연결의 초안은 같은 판정을 `team_drafts.check_delegable` 이 한다.

    **실행 요청(D472)은 늘 자기 초안만이다** - 팀이 `allow.teams` 에도 들어 있어도 초안 판정(`check_delegable`)을 지난다. 사람이 만든 팀(Del · 게이트가 든 것
    포함)이 personal 연결의 요청 대상이 되지 않게 한다(열린 질문 Q2 의 기본 - 자기가 저장한 팀만)."""
    from backend.agent_ids import is_reserved

    if is_agent_session(task):
        assignee = task["assignee"]
        if "agent_id" in assignee:
            if is_reserved(assignee["agent_id"]):
                raise Forbidden("Del and other design assistants cannot take delegated tasks")
            from backend import roster

            doc = roster.get_agent(assignee["agent_id"])
            if doc is None:
                raise NotFound("Agent not found")
            if doc.get("enabled") is False:
                raise Forbidden("This agent is disabled in Nabla")
        else:
            _check_team(assignee["team_id"], max_permission="edits")
        if task.get("permission") not in PERMISSIONS:
            raise Forbidden("Agent session tasks allow plan or edits permission only")
        return

    allow = connection_reach.allow(conn)
    assignee = task["assignee"]
    # 채팅 엔진의 실행 요청(D655)은 사람이 그 연결에 허락한 팀(`allow.teams`)를 청한다 - 엔진에는 초안을 짓는 길이 없다
    own_only = is_run_request(task) and engine_requester(task) is None
    if "agent_id" in assignee:
        if is_reserved(assignee["agent_id"]):
            raise Forbidden("Del and other design assistants cannot take delegated tasks")
        if assignee["agent_id"] not in (allow.get("agents") or []):
            raise Forbidden(f"This agent is not allowed for this connection. {access_where(conn, allow='allow it')}")
    elif own_only or assignee.get("team_id") not in (allow.get("teams") or []):
        # 사람이 허락한 팀이 아니면 이 연결의 초안인지 본다(orchestration PRD §13) - 초안도 아니면 예전 문장 그대로 403 이다.
        # 초안 판정은 파일을 읽고 규칙을 다시 재므로 새 위임(`_submit`)은 스레드에서 부른다
        from backend import team_drafts

        team_drafts.check_delegable(conn, assignee.get("team_id"))
    from backend import permissions

    # 상한과 Task 권한은 `permissions.breadth` 한 곳으로 견준다(D405) - 연구 연결의 상한 `research` 는 두 단 `_RANK` 에 없다. 어휘 밖의 상한(`connection_limit` 이 None)과 모르는
    # Task 권한은 어느 쪽이든 닫는다 - 못 읽은 값이 넓히는 쪽으로 틀리지 않는다
    limit = connection_limit(conn)
    wanted = permissions.breadth(task["permission"])
    if limit is None or wanted is None or wanted > permissions.breadth(limit):
        if limit == research_connection.LIMIT:
            raise Forbidden("This research connection allows research permission only and cannot allow edits")
        if task.get("permission") == "full":
            raise Forbidden("Only plan or edits permission is available through a connection; full is never available")
        raise Forbidden(f"This connection allows plan permission only. {access_where(conn, allow='allow edits')}")
    ws = task.get("workspace")
    if ws is not None and not _inside_any(ws, _root_paths(conn)):
        raise Forbidden(f"This workspace is outside the folders allowed for this connection. {access_where(conn, allow='allow that folder')}")
    if "agent_id" not in assignee and not own_only and assignee.get("team_id") in (allow.get("teams") or []):
        # 사람이 허락한 팀만 여기서 잰다 — 이 연결의 초안은 위의 `check_delegable` 이 이미 쟀다. 팀 파일을 읽어 준비하는 판정이라 값싼 범위 검사를
        # 모두 지난 뒤 맨 끝에서 잰다
        from backend import team_drafts

        _check_team(assignee["team_id"], team_drafts.permission_limit(conn))


def check_engine_requester(conn: dict[str, Any], task: dict[str, Any]) -> None:
    """채팅 엔진의 실행 요청(D655)이면 그 요청을 낸 에이전트가 지금도 청할 수 있는가(스레드에서 - 로스터 · 팀을 읽는다, D657). 요청 뒤에 사람이 그 에이전트의 Use in chat 을
    끄거나 지웠거나 권한 상한을 낮췄으면 승인하지 않는다(409 와 까닭 - 요청은 기다린 채다). 판정은 요청 때와 같은 엔진 모듈의 함수다(`chat_engine_teams.approval_problem`)."""
    if engine_requester(task) is None:
        return
    from backend import chat_engine_teams

    problem = chat_engine_teams.approval_problem(conn, task)
    if problem:
        raise Conflict(problem)


def check_workspace_binding(conn: dict[str, Any], task: dict[str, Any]) -> None:
    """Task 의 별칭이 지금 연결에서도 같은 절대 경로로 풀리는가(스레드에서). 그 사이 뿌리가 다른 폴더를 가리키게 바뀌었으면 승인 ·
    시작하지 않는다(409) — 사람이 본 폴더와 돌 폴더가 달라진다. 이름이 빠졌으면 403."""
    if is_agent_session(task):
        return
    if resolve_workspace(conn, task.get("workspace_ref")) != task.get("workspace"):
        raise Conflict("The folder for this task changed in the connection — ask for a new task")


def _prepared_team(team_id: Any) -> dict[str, Any]:
    """팀을 러너와 같은 준비(검증 → 평탄화 — 중첩 팀 포함 → 재검증)로 편 구조. 없으면 404, 준비를 못 지나면 400."""
    from backend import run_prep

    team = storage.get_structure(team_id) if isinstance(team_id, str) else None
    if team is None:
        raise NotFound("Team not found")
    prep = run_prep.prepare_structure(team)
    if not prep.ok or not isinstance(prep.structure, dict):
        raise Invalid("This team does not validate — fix it in Studio first")
    return prep.structure


def _team_nodes(team_id: Any) -> list[dict[str, Any]]:
    """팀을 러너와 같은 준비로 편 노드들(`_prepared_team`). 없으면 404, 준비를 못 지나면 400."""
    return [n for n in (_prepared_team(team_id).get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]


_RANK_ALL = {"plan": 0, "edits": 1, "full": 2}


def check_team_nodes(nodes: list[dict[str, Any]], max_permission: Optional[str] = None) -> None:
    """팀의 노드가 위임의 문을 지나는가(403) — 어느 노드도 `full` 을 명시하지 않아야 하고, `max_permission`(연결의 상한)을 주면 에이전트를
    부르는 노드(`function` · `human` 제외)가 명시한 권한이 그 상한을 넘지 않아야 한다. 노드가 명시한 권한은 run 의 권한을 이긴다(D108) —
    `edits` Task 의 팀에 `full` 노드가 있으면 그 노드는 full 로 돈다. 러너의 그 규칙은 그대로 두고 위임의 문에서 막는다. 노드를 고치지
    않는다(안 적은 칸을 채우는 것은 `cap_team_nodes`). 문장은 노드 id 만 되비춘다."""
    if any(n.get("permission") == "full" for n in nodes):
        raise Forbidden("This team has a node with full permission — full is never available through a connection")
    if max_permission is None:
        return
    from backend import permissions, team_drafts

    for node in nodes:
        given = node.get("permission")
        # 조사 모드(`research`, D400)도 비교한다 — 읽기 전용이지만 plan 보다 넓다(`permissions` 의 넓이 순서). 연결의 plan 상한은 research 노드를 못 맡긴다
        if node.get("kind") in ("function", "human") or not isinstance(given, str) or given not in permissions.LEVELS:
            continue
        if permissions.breadth(given) > permissions.breadth(max_permission):
            raise Forbidden(f"Node '{team_drafts._clip(node.get('id'))}' in this team asks for {given} permission, more than this "
                            f"connection allows ({max_permission}). Ask a person to lower that node's permission in Nabla, "
                            f"or to allow {given} for this connection")


def cap_team_nodes(nodes: list[dict[str, Any]], max_permission: str) -> list[dict[str, Any]]:
    """권한을 안 적은 에이전트 노드에 연결의 상한을 채운다(제자리에서 고치고 같은 목록을 돌려준다). 초안을 저장할 때의 채움
    (`team_drafts._check_permission`)과 같은 규칙이다 — 명시 없는 노드는 다노드 plan run 에서 어댑터의 넓은 기본 권한(상속 `edits` · 격리
    `full`)을 받지만(`permissions.native`), 명시한 노드는 plan run 에서 네이티브 plan 을 받으므로(D119) 어느 Task 권한으로 맡겨도 어댑터
    권한이 Task 권한 이하다. 스폰 인스턴스는 템플릿 노드를 복사하고 풀 담당은 자리(템플릿)의 권한을 그대로 받으니(`TeamRunner._overlay_for`)
    준비된 노드를 채우면 된다. `function` · `human` · `org` 노드와 이미 적힌 값은 건드리지 않는다. 거절하지 않는다 — 상한을 넘는 명시는
    `check_team_nodes` 의 몫이다. 조사 모드(`research`)를 명시한 노드도 이미 적힌 값이다 — 덮어쓰면 상한이 edits 일 때 읽기 전용 노드가 쓰기로 넓어진다(D400)."""
    from backend import permissions

    for node in nodes:
        if not isinstance(node, dict) or node.get("kind") in ("function", "human", "org"):
            continue
        given = node.get("permission")
        if not isinstance(given, str) or given not in permissions.LEVELS:
            node["permission"] = max_permission
    return nodes


def _check_team(team_id: str, max_permission: Optional[str] = None) -> None:
    """팀을 러너와 같은 준비(검증 → 평탄화 → 재검증)로 편 노드가 위임의 문을 지나는가(403). `full` 노드가 없어야 하고(`check_team_nodes`),
    `max_permission`(연결의 상한)을 주면 명시한 권한이 그 상한을 넘지 않아야 한다. 그 위에 안 적은 칸을 상한으로 채운 노드(`cap_team_nodes` —
    채우기는 run 을 시작하는 쪽도 한다)를 러너와 같은 함수(`permissions.native`)로 다시 재어, 어느 Task 권한으로 맡겨도 어댑터에 넘길 권한이
    상한 이하임을 확인한다(채운 뒤라 방어선이다). 생성과 승인 직전 둘 다 부른다 — 그 사이 팀이 바뀔 수 있다."""
    nodes = _team_nodes(team_id)
    check_team_nodes(nodes, max_permission)
    if max_permission is None:
        return
    from backend import team_drafts

    over = team_drafts.adapter_permission_over(max_permission, cap_team_nodes(nodes, max_permission))
    if over is not None:
        nid, given = over
        raise Forbidden(f"Node '{team_drafts._clip(nid)}' in this team would run with {given} permission, more than this "
                        f"connection allows ({max_permission})")


AGENT_PERMISSION_NOTE = ("This agent does not enforce every permission level — plan or edits may be only asked for "
                         "in the prompt, so review its work like a full-permission run")
TEAM_PERMISSION_NOTE = ("On the nodes in unenforced_nodes the task's permission is not enforced — it may be only "
                        "asked for in the prompt")


def _agent_enforced(agent_id: Any) -> bool:
    from backend import roster

    return roster.permission_enforced(roster.get_agent(agent_id)) if isinstance(agent_id, str) else False


def _auto_accept_enforced(agent_id: Any) -> bool:
    """자동 수락의 더 좁은 판정 — 로스터가 권한 집행을 선언하고(`roster.permission_enforced`) **그리고** 그 에이전트가 도는 어댑터가
    plan 단을 스스로 건다(`adapters.permission_enforcement(entry, "plan") == "enforced"`). 로스터의 값은 세 단을 한 낱말로 적어
    거칠다 — agy 는 로스터가 enforced 인데 늘 권한 우회 플래그를 붙여 어댑터가 partial 이다. 모델 행을 못 찾거나 어댑터를 모르면
    거짓(사람을 기다린다). 표시(`permission_view` · `list_agents`)는 로스터만 본다."""
    from backend import roster
    from backend.executor.adapters import permission_enforcement

    doc = roster.get_agent(agent_id) if isinstance(agent_id, str) else None
    if not roster.permission_enforced(doc):
        return False
    entry = _agent_model_entry(doc)
    try:
        return entry is not None and permission_enforcement(entry, "plan") == "enforced"
    except Exception:  # noqa: BLE001 — 능력을 못 읽었으면 확인하지 못한 것이다 — 사람을 기다린다
        return False


def _agent_model_entry(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    """로스터 편이 도는 모델 행 — 검증기의 능력 판정(`_check_adapter_capabilities`)처럼 `engine.model_id`, 없으면 에이전트 id 의
    `models.json` 행이다. 그것도 없으면 launch 선언만으로 들인 pty 에이전트의 가상 행(`roster.virtual_model_entry`)."""
    from backend import roster

    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    return roster.model_row(engine.get("model_id") or doc.get("id")) or roster.virtual_model_entry(doc)


def _model_enforced(model_id: Any) -> bool:
    """로스터 없이 모델을 직접 쓰는 노드 — 그 모델의 어댑터가 권한 세 단을 모두 거는가(능력 선언의 `enforces_permission` 이
    `enforced` — 로스터의 `capabilities.permission` 과 같은 뜻). 프로브 없이 카탈로그만 읽는다. 모르면 거짓."""
    from backend import roster
    from backend.executor.adapters import adapter_capabilities

    entry = roster.model_row(model_id)
    caps = adapter_capabilities(entry) if entry else None
    return bool(caps) and caps.get("enforces_permission") == "enforced"


def unenforced_nodes(nodes: list[dict[str, Any]], permission: str, *, strict: bool = False) -> list[str]:
    """팀 Task 의 권한이 벤더 장치로 걸리지 않는 노드의 실행체(에이전트 id, 모델 직결 노드는 모델 id). 둘 중 하나면 든다 —
    (1) 그 에이전트가 권한을 집행하지 않는다(로스터 `capabilities.permission`), (2) 러너가 그 노드에 넘길 어댑터 권한이 Task 권한보다
    넓다(다노드 `plan` 의 명시 없는 노드 — D28 · D80 의 `[계획 모드]` 꼬리 규칙, `permissions.native`). 표시일 뿐 막지 않는다.
    `strict` 면 (1) 을 로스터의 선언만이 아니라 **도는 어댑터의 plan 단**까지 잰다(`_auto_accept_enforced`) - 로스터는 enforced 인데 어댑터가 늘 권한 우회
    플래그를 붙이는 에이전트(agy)도 든다. 연구 연결의 Task 가 쓴다(D421): 읽기 전용이 그 연결의 약속이라 선언만 믿지 않는다."""
    from backend import permissions

    single = len(nodes) == 1
    out: list[str] = []
    # Task 권한을 어댑터가 받는 단으로 내려 견준다 - 조사 모드(`research`, 연구 연결의 Task)는 어댑터에 `plan` 으로 가서 `_RANK_ALL` 에 없다(D424)
    task_level = _RANK_ALL[permissions.adapter_level(permission)]
    for node in nodes:
        if node.get("kind") in ("function", "human"):
            continue                                   # 에이전트가 돌지 않는 노드
        agents = [node["agent_ref"]] if isinstance(node.get("agent_ref"), str) else \
            [a for a in node.get("pool") or [] if isinstance(a, str)]
        model_id = (node.get("model") or {}).get("id") if isinstance(node.get("model"), dict) else None
        labels = agents or ([model_id] if isinstance(model_id, str) else [])
        broader = _RANK_ALL.get(permissions.native(node, permission, single_model=single), 2) > task_level
        if broader:
            weak = labels
        elif agents:
            weak = [a for a in agents if not (_auto_accept_enforced(a) if strict else _agent_enforced(a))]
        else:
            weak = [] if _model_enforced(model_id) else labels
        out.extend(a for a in weak if a not in out)
    return out


def permission_view(task: dict[str, Any]) -> dict[str, Any]:
    """Task 상세에 얹는 집행 표시(스레드에서 — 로스터 · 팀을 읽는다). 에이전트 Task 는 `permission_enforced`, 팀 Task 는
    `unenforced_nodes`(팀을 못 읽으면 None). 걸리지 않는 자리가 있으면 짧은 영어 안내(`permission_note`). 저장하지 않는다 — 지금의
    로스터 · 팀을 읽은 값이다. 팀 Task 의 권한을 안 적은 노드는 run 이 시작될 때 연결의 상한으로 채워지므로(`cap_team_nodes`) 채운 노드로
    잰다 — 남는 것은 권한을 집행하지 않는 에이전트뿐이다."""
    assignee = task.get("assignee") or {}
    if "agent_id" in assignee:
        ok = _agent_enforced(assignee.get("agent_id"))
        return {"permission_enforced": ok, **({} if ok else {"permission_note": AGENT_PERMISSION_NOTE})}
    from backend import team_drafts

    conn = _agent_session_conn() if is_agent_session(task) else (get_connection(task.get("connection")) or {})
    try:
        nodes = cap_team_nodes(_team_nodes(assignee.get("team_id")), team_drafts.permission_limit(conn))
        weak = unenforced_nodes(nodes, str(task.get("permission") or "plan"), strict=research_connection.is_research(conn))
    except TaskError:
        return {"unenforced_nodes": None}
    return {"unenforced_nodes": weak, **({"permission_note": TEAM_PERMISSION_NOTE} if weak else {})}


def check_runtime_assignee(runtime: Any, assignee: dict[str, Any]) -> None:
    """보고자 자신의 런타임과 그 런타임을 쓰는 팀으로 위임하지 않는다. 옛 Personal agent 는 칸이 없어 그대로 통과한다."""
    if not isinstance(runtime, str) or not runtime:
        return
    if assignee.get("agent_id") == runtime or (assignee.get("team_id") and
            any(n.get("agent_ref") == runtime or
                any(a == runtime for a in n.get("pool") or [] if isinstance(a, str))
                for n in _team_nodes(assignee["team_id"]))):
        raise Forbidden("A report cannot delegate to its personal agent's own runtime, including through a team")


def check_report_runtime(task: dict[str, Any]) -> None:
    """승인과 시작 직전에도 최신 Personal agent 의 런타임을 검사한다 — 대기 중 등록이나 팀이 바뀔 수 있다."""
    source = source_of(task)
    if source.get("kind") != "report":
        return
    from backend import reports
    report = reports.get_report(source.get("report_id"))
    agent = reports.get_agent((report or {}).get("personal_agent"))
    if report is None or agent is None:
        raise NotFound("The report or its personal agent no longer exists")
    check_runtime_assignee(agent.get("runtime_agent"), task["assignee"])


def check_pick(task: dict[str, Any]) -> None:
    """요청이 고른 모델 · 강도(D551)가 그 에이전트에서 되는가 - MCP 의 `list_agents` 가 내는 목록과 같은 규칙. 안 되면 고를 수 있는 값을 말하는 400."""
    pick = task.get("pick")
    agent_id = (task.get("assignee") or {}).get("agent_id")
    if not isinstance(pick, dict) or not pick or not isinstance(agent_id, str):
        return
    from backend import task_conditions

    why = task_conditions.pick_problem(agent_id, pick)
    if why:
        raise Invalid(why)


class ModelEnded(Invalid):
    """이 Task 가 부를 모델이 은퇴했다 - 문장에 모델 이름, 끝난 날, 다른 모델을 고르라는 말이 있다."""


def check_ended(task: dict[str, Any]) -> None:
    """Task 가 실제로 돌 노드(에이전트면 고른 모델까지) 가운데 은퇴한 모델이 있으면 400 이다(스레드에서). 비용 문보다 먼저 부른다 - 종량 모델이면 상한을 못 구한다는 거절이
    끝난 날을 가린다. 범위 검사 뒤에만 부른다 - 허락하지 않은 에이전트의 모델을 응답으로 흘리지 않게."""
    from backend import availability, task_cost

    ended = availability.ended_nodes({"graph": task_cost.graph_for(task)}, storage.read_model_rows())
    if ended:
        raise ModelEnded("This task can't start. " + "; ".join(ended))


def _room_for_start_approval(conn_id: str) -> None:
    """이 연결이 사람을 기다리게 할 자리가 있는가(D551) - 만료가 지난 대기는 읽으며 닫고 세지 않는다."""
    waiting = 0
    for other in list_tasks(connection=conn_id):
        if _expired(other):
            expire_due(other)
        elif _is_waiting_start(other):
            waiting += 1
    if waiting >= START_APPROVALS_PENDING_MAX:
        raise TooManyRequests(START_APPROVALS_FULL)


def check_target(task: dict[str, Any]) -> None:
    """맡을 쪽이 있는가(404) · 팀이면 `full` 노드가 없는가(403) · 은퇴한 모델이 없는가(400) · 작업 폴더가 git 레포인가(400). git 을 부르므로 스레드에서 부른다.
    범위 검사 **뒤에만** 부른다 — 뿌리 밖 경로의 존재 여부를 응답으로 흘리지 않게."""
    from backend import roster
    from backend.workspace import GitMissing, WorkspaceError, validate_workspace_path

    assignee = task["assignee"]
    check_report_runtime(task)
    if "agent_id" in assignee:
        if roster.get_agent(assignee["agent_id"]) is None:
            raise NotFound("Agent not found")
    else:
        _check_team(assignee["team_id"])
    check_ended(task)
    if task.get("workspace"):
        try:
            validate_workspace_path(task["workspace"])
        except GitMissing as exc:
            raise Invalid(str(exc)) from None            # 경로가 없는 고정 문장(`workspace.GIT_MISSING_REFUSAL`)
        except WorkspaceError:
            raise Invalid("The workspace must be an existing git repository (not your home folder or a drive root)") from None


def check_workspace_policy(task: dict[str, Any]) -> None:
    """팀 Task 의 작업 폴더가 팀의 `policy.workspace` 와 맞는가(400, 스레드에서) - 시작하는 쪽(`workspace.check_run_workspace`)과 같은 두 규칙을 **요청할 때** 잰다:
    폴더를 말했는데 정책이 `none`(기본)이면, 정책이 `required` 인데 폴더가 없으면 시작이 거절된다. 실행 요청(D472)은 사람이 승인을 누르는 순간에야 시작하므로, 안 재면
    사람이 막다른 길의 승인 카드를 받는다(에이전트는 `requested` 인 채로 만료까지 기다린다). 경로는 이미 풀려 있고(`resolve_workspace`) git 검사는 `check_target` 몫이다.
    에이전트 Task 와 로컬 연결의 위임은 이 검사를 받지 않는다 - 그쪽은 사람이 시작 승인(D551)을 누를 때 시작이 거절돼 그 거절이 Task 의 `start_error` 로 남는다."""
    team_id = (task.get("assignee") or {}).get("team_id")
    if not isinstance(team_id, str):
        return
    policy = (_prepared_team(team_id).get("policy") or {}).get("workspace", "none")
    if task.get("workspace") and policy == "none":
        raise Invalid(RUN_REQUEST_WORKSPACE_NOT_USED)
    if not task.get("workspace") and policy == "required":
        raise Invalid(RUN_REQUEST_WORKSPACE_NEEDED)


def recheck_connection(task: dict[str, Any]) -> dict[str, Any]:
    """run 을 띄우기 바로 전에 연결을 다시 읽는다(스레드에서) — 범위 검사와 시작 사이에는 git 검사가 있어 그동안 다른 프로세스가
    연결을 철회하거나 좁힐 수 있다. 철회 · 삭제 · 위임 꺼짐은 409, 범위 밖은 403. 팀 Task 면 팀의 `full` 노드도 다시 본다(403) —
    같은 틈에 팀이 바뀔 수 있고, 평탄화는 git 없이 메모리에서 한다. 사람이 허락한 팀의 권한 상한 판정은 `check_scope` 가 새로 읽은 연결로
    다시 재므로 여기서도 지난다. 쓸 수 있으면 그 연결을 돌려준다 — 호출자가 run 을 띄울 때 이 연결의 상한을 시작하는 쪽에 넘긴다."""
    if is_agent_session(task):
        conn = _agent_session_conn()
        check_scope(conn, task)
        check_target(task)
        return conn
    conn = get_connection(task.get("connection"))
    if not _can_run(conn, task):
        raise Conflict("The connection for this task was revoked or removed, so it cannot start")
    check_workspace_binding(conn, task)
    check_scope(conn, task)
    check_report_runtime(task)
    team_id = (task.get("assignee") or {}).get("team_id")
    if isinstance(team_id, str):
        _check_team(team_id)
    return conn


def _insert(task: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """잠금 아래 새 Task 를 쓴다 — 이미 있으면 (그것, False). 다른 프로세스와 겨뤄도 하나만 쓴다."""
    path = task_path(task["id"])
    with _lock():
        if path is not None and path.exists():
            cur = _read_obj(path)
            if cur is None:
                raise Conflict("The saved task record is unreadable — fix or remove it in Nabla's data folder")
            return cur, False
        _write_task(task)
    return task, True


def _patch(task_id: str, apply) -> dict[str, Any]:
    """잠금 아래 읽고-고치고-쓴다. `apply` 가 False 를 돌려주면 쓰지 않는다."""
    with _lock():
        cur = read_task(task_id)
        if cur is None:
            raise NotFound("Task not found")
        if apply(cur) is not False:
            cur["updated_at"] = _now()
            _write_task(cur)
    return cur


def list_tasks(*, connection: Optional[str] = None) -> list[dict[str, Any]]:
    out = []
    for path, raw in task_files.fresh(tasks_dir()):
        doc = team_compat.upgrade_by_folder(path, raw)
        if doc.get("id") != path.stem:
            continue
        if connection is not None and doc.get("connection") != connection:
            continue
        out.append(doc)
    out.sort(key=_created, reverse=True)
    return out


def _created(task: dict[str, Any]) -> str:
    return str(task.get("created_at") or "")


def _shared_row(stem: str, raw: dict[str, Any]) -> Optional[dict[str, Any]]:
    doc = team_compat.upgrade_task(raw)
    return doc if doc.get("id") == stem else None


def shared_tasks() -> list[dict[str, Any]]:
    """`list_tasks()` 와 같은 목록 - 화면이 몇 초마다 되풀이하는 읽기의 길이다(D827). 바뀌지 않은 파일은 지난번에 푼 문서 그대로이고, 함께 온 읽기는 훑기 한 번을 나눈다.
    **나눠 쓰는 문서라 고치지 않는다** - 칸을 얹을 쪽은 얕은 사본을 만들고, Task 를 바꿀 쪽은 `list_tasks` · `read_task` 로 읽는다."""
    folder = tasks_dir()
    return list(read_scope.together(("tasks.shared", str(folder)),
                                    lambda: sorted(task_files.standing(folder, _shared_row), key=_created, reverse=True)))


# ── 실행 요청(run request, D472) ─────────────────────────────────────
# personal 연결이 자기 초안 팀의 실행을 사람에게 청한다. 새 Task 모양을 짓지 않는다 - `source.kind: "run_request"` 인 Task 이고 기존 승인 상태기
# (`requested` / `pending` → 사람의 approve · reject · withdraw)를 그대로 쓴다. 자동 시작이 없다(local · service 의 위임도 사람의 시작 승인 뒤다 - D551).
_RUN_REQUEST_FIELDS = ("request_id", "task", "context", "completion_criteria", "workspace", "permission")
_RUN_REQUEST_HINT = "A run request holds request_id, task, context, completion_criteria, workspace and permission"
RUN_REQUEST_CLOSED = "This run request was closed while it was starting"


def parse_run_request(conn_id: Any, team_id: Any, body: Any) -> dict[str, Any]:
    """`POST /api/connections/{id}/teams/{team}/run-requests` 본문 → 정규화한 초안. 형식만 본다(연결 · 범위 · 팀 실재는 따로). 모르는 칸은 400 이다 - 에이전트를 직접
    고르는 `agent_id` · 계획을 쓰는 `plan_id` · 출처 표시 `origin` 은 없다(실행 요청은 자기 초안 팀 하나를 청할 뿐이다)."""
    if not isinstance(body, dict):
        raise Invalid("A run request must be a JSON object")
    if set(body) - set(_RUN_REQUEST_FIELDS):
        raise Invalid(_RUN_REQUEST_HINT)
    if not valid_connection_id(conn_id):
        raise Invalid("connection must be a connection ID")
    request_id = body.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise Invalid("request_id must be 1-128 letters, digits, underscores or hyphens")
    _check_team_id(team_id)
    return {
        "connection": conn_id, "request_id": request_id, "assignee": {"team_id": team_id},
        "brief": _brief(body.get("task"), body.get("context"), body.get("completion_criteria")),
        "workspace_ref": parse_workspace_ref(body.get("workspace")),
        "permission": _permission("plan" if body.get("permission") is None else body.get("permission")),
        "origin": None, "parent_task": None, "source": {"kind": RUN_REQUEST},
    }


def _requesting_connection(conn_id: Any) -> dict[str, Any]:
    """실행을 청할 수 있는 연결 - 없으면 404, 철회됐거나 팀 초안 능력이 꺼졌거나 personal 이 아니면 403(앞의 둘은 초안 라우트의 확인과 같은 문장이다). local 연결은
    `delegate_task` 로 맡기고 그 시작은 시작 승인(D551)이 막으므로 이 문을 쓰지 않는다."""
    from backend import team_drafts

    conn = team_drafts.connection_for(conn_id)
    if conn.get("kind") != "personal":
        raise Forbidden("Only a personal-agent connection asks a person to run a team — other connections delegate it directly")
    return conn


_ENGINE_RUN_FIELDS = ("task", "workspace", "permission")
# `thread_title` - 엔진 스레드의 제목(D657, 글 200자까지 또는 null). Inbox 카드의 한 줄이고 지문(`fingerprint_of`)에는 들지 않는다(보이는 이름 `agent_name` 과 같다)
_ENGINE_REQUESTER_FIELDS = ("kind", "agent", "agent_name", "thread", "instance", "thread_title")
_THREAD_TITLE_CHARS = 200


def parse_engine_run_request(conn_id: Any, team_id: Any, body: Any, requester: Any) -> dict[str, Any]:
    """채팅 엔진의 실행 요청(D655) → 정규화한 초안. 본문은 엔진 모듈(`chat_engine_teams.parse_request`)이 계약 4.6 의 몸에서 이미 고른 `{task, workspace, permission}`
    이다 - 폴더는 별칭 꼴, 권한은 `ENGINE_PERMISSIONS` 가운데 하나. 형식만 본다(연결 · 범위 · 팀 실재는 `request_run` 이 잰다). 엔진의 몸에는 멱등 키가 없으므로
    `request_id` 는 여기서 짓는다 - 같은 요청자의 같은 요청이 아직 기다리면 `request_run` 이 그 요청을 돌려준다(`_waiting_twin`)."""
    if not isinstance(body, dict) or set(body) - set(_ENGINE_RUN_FIELDS):
        raise Invalid("A chat engine run request holds task, workspace and permission")
    if not valid_connection_id(conn_id):
        raise Invalid("connection must be a connection ID")
    _check_team_id(team_id)
    permission = body.get("permission")
    if permission == "full":
        raise Forbidden("Full permission is never available through a connection — ask for plan, research or edits")
    if permission not in ENGINE_PERMISSIONS:
        raise Invalid("permission must be plan, research or edits")
    if (not isinstance(requester, dict) or requester.get("kind") != ENGINE_REQUESTER or set(requester) - set(_ENGINE_REQUESTER_FIELDS)
            or not isinstance(requester.get("agent"), str) or not requester["agent"] or not isinstance(requester.get("thread"), str)
            or not requester["thread"]):
        raise Invalid("A chat engine run request names the engine thread and agent that asked for it")
    title = requester.get("thread_title")
    if title is not None and (not isinstance(title, str) or len(title) > _THREAD_TITLE_CHARS):
        raise Invalid(f"A chat engine thread title is text of at most {_THREAD_TITLE_CHARS} characters")
    return {
        "connection": conn_id, "request_id": "engine-" + secrets.token_hex(16), "assignee": {"team_id": team_id},
        "brief": _brief(body.get("task"), None, None), "workspace_ref": parse_workspace_ref(body.get("workspace")),
        "permission": permission, "origin": None, "parent_task": None, "source": {"kind": RUN_REQUEST},
        "requester": {key: requester.get(key) for key in _ENGINE_REQUESTER_FIELDS},
    }


def _engine_requesting_connection(conn_id: Any) -> dict[str, Any]:
    """채팅 엔진의 실행 요청을 낼 수 있는 연결(D655) - 없으면 404, 철회됐거나 엔진 능력(`chat_engine`)이 꺼졌으면 403. 라우트(`chat_engine_api._connection`)가 루프백 ·
    그 연결의 열쇠와 함께 먼저 잰 것을 서비스가 한 번 더 잰다(서비스를 직접 부르는 길도 같은 문을 지나게)."""
    from backend import chat_engine
    from backend.connection_capabilities import capability_on

    conn = get_connection(conn_id)
    if conn is None:
        raise NotFound("Connection not found")
    if conn.get("revoked_at"):
        raise Forbidden("This connection was revoked in Nabla")
    if not capability_on(conn.get("can"), conn.get("kind"), chat_engine.CAPABILITY):
        raise Forbidden("This connection is not allowed to use the chat engine routes")
    return conn


def _waiting_twin(task: dict[str, Any]) -> Optional[dict[str, Any]]:
    """같은 연결에서 같은 요청자 · 같은 내용(지문 - 팀 판 · 지시 · 폴더 · 권한 · 요청한 스레드와 에이전트)으로 아직 사람을 기다리는 엔진의 실행 요청(D655). 엔진은 호출마다
    5초 상한이라 시간 초과 뒤 같은 요청을 다시 보낼 수 있다 - 그때 새 Task 를 만들지 않는다. 닫힌 요청(거절 · 만료 · 승인)은 짝이 아니다 - 다시 청하면 새 요청이다."""
    for other in list_tasks(connection=task["connection"]):
        if (other.get("id") != task["id"] and engine_requester(other) is not None and _is_waiting(other)
                and other.get("fingerprint") == task["fingerprint"]):
            return other
    return None


def awaits_person(task: Any) -> bool:
    """만들어질 때부터 사람의 결정을 기다리는 Task 인가 - 실행 요청(D472) 또는 바깥 연결이 맡긴 Task 의 시작 승인(D551). 결정됐는지는 따로 본다."""
    return is_run_request(task) or (isinstance(task, dict) and task.get("start_approval") is True)


def _pending(task: dict[str, Any]) -> bool:
    return task.get("status") == "requested" and (task.get("approval") or {}).get("state") == "pending"


#: 사람이 비서의 대화에서 이미 허락했는데 이 PC 가 바빠(D568) 시작하지 못한 Task 의 칸 `{"until": 시각}` - 자리가 나면 스스로 시작한다(`TaskService._wait_for_room`)
ROOM = "waiting_for_room"
QUEUED = "queued"                # 그 Task 를 목록에서 고르는 낱말(`status=queued`) - Task 의 상태는 `requested` 그대로다. `status=requested` 에는 들지 않는다(사람이 할 일이 없다)


#: 답을 받고 지금 시작하려고 쓴 Task 의 표지 - 시작하거나, 자리를 기다리거나, 닫히면 걷는다. 앱이 그 사이에 끝났으면 다음 기동이 닫는다(`TaskService.resume_room_waits`)
STARTS_NOW = "starts_now"


def waits_for_room(task: Any) -> bool:
    """사람의 허락은 받았고 이 PC 에 자리가 나기만 기다리는 Task 인가."""
    return isinstance(task, dict) and task.get("status") == "requested" and isinstance(task.get(ROOM), dict)


def _startable(task: dict[str, Any]) -> bool:
    """아직 시작하지 않았고 시작할 수 있는가 - 사람의 결정을 기다리거나, 허락을 받고 자리를 기다린다."""
    return _pending(task) or waits_for_room(task)


def _is_unasked(task: dict[str, Any], *, team_run: bool) -> bool:
    """사람에게 묻지 않고 시작했고(D763) 아직 끝나지 않은 일인가. 사람이 기록을 지운 실행(`run_missing`)은 끝을 알 수 없으므로 자리를 쥐지 않는다."""
    return (is_run_request(task) is team_run and (task.get("pa_confirmation") or {}).get("mode") == pa_confirmation.DONT_ASK
            and (_startable(task) or task.get("status") in LIVE) and (task.get("result") or {}).get("run_missing") is not True and not _expired(task))


def _is_waiting(task: dict[str, Any]) -> bool:
    """사람의 승인을 기다리는 실행 요청인가(만료가 지난 것은 기다리지 않는다 - 세지 않는다)."""
    return is_run_request(task) and _pending(task) and not _expired(task)


def _is_waiting_start(task: dict[str, Any]) -> bool:
    """사람의 시작 승인을 기다리는 바깥 연결의 Task 인가(D551) - 연결마다의 대기 상한을 센다. 만료가 지난 것은 세지 않는다."""
    return task.get("start_approval") is True and not is_run_request(task) and _pending(task) and not _expired(task)


def _expired(task: dict[str, Any]) -> bool:
    """사람을 기다리는 Task(실행 요청 · 시작 승인)가 만료 시각을 지났는가. 닫힌 채 실패한다 - 만료 시각을 읽을 수 없는 요청은 지난 것으로 본다(손으로 고친 파일이
    영원히 승인 가능하게 남지 않게). 사람을 기다리는 Task 가 아니거나 이미 결정된 Task 는 거짓이다."""
    if not awaits_person(task) or not _pending(task):
        return False
    due, now = _parse_stamp(task.get("expires_at")), _parse_stamp(_now())
    return due is None or now is None or now >= due


def _close(cur: dict[str, Any], reason: str, detail: Optional[str] = None) -> None:
    """실행 요청을 사람이 아닌 이유로 닫는다 - `withdrawn` 에 `approval.reason` 을 얹는다(새 상태를 짓지 않는다). 잠금 안의 `apply` 가 부른다. `detail` 은 사람과 비서가 그대로
    읽을 문장이다 - 아무도 답을 기다리지 않는 시작의 거절만 준다."""
    cur["approval"] = {"state": "withdrawn", "by": "system", "at": _now(), "comment": None,
                       "fingerprint": cur.get("fingerprint"), "reason": reason, **({"detail": detail} if detail else {})}
    cur["status"] = "withdrawn"
    cur.pop("start_error", None)
    cur.pop(ROOM, None)
    cur.pop(STARTS_NOW, None)


def _unmark_start(cur: dict[str, Any]) -> Optional[bool]:
    """시작 중 표지(`task_threads.STARTING`)를 걷는다 - 없으면 쓰지 않는다."""
    from backend import task_threads

    if task_threads.STARTING not in cur:
        return False
    cur.pop(task_threads.STARTING, None)
    return None


#: 기동의 고치기가 남기는 시작 거절 - 앞 프로세스가 엔진을 부르는 중에 끝났다(결과를 모른다)
RESTARTED_WHILE_STARTING = ("Nabla restarted while this task was starting in Chat, so it may already have started there. "
                            "Approve it again to resume the same start, or close it.")


def reconcile_engine_starts() -> list[str]:
    """기동 때 한 번(`main._lifespan`) - 앞 백엔드 프로세스가 엔진을 부르는 중에 죽어 걷지 못한 시작 중 표지(`task_threads.stale_start` - 세대가 다르고 그 시도의 임대를
    쥔 프로세스가 없다. 같은 데이터 뿌리에서 지금 시작 중인 다른 살아 있는 프로세스의 표지는 건드리지 않는다)를 고친다. 표지는 이미 아무것도
    허락하지 않지만(`task_threads.live_start`) 그대로 두면 승인 카드는 시작 중이 아닌 채 결과를 모르는 시작을 말하지 않는다. 승인을 기다리는 Task 면 결과를 모르는 시작 거절
    (`start_error.uncertain` - 시간 초과와 같다)로 바꾸고, 그 밖의 Task 는 표지만 걷는다. 고친 Task id 들."""
    from backend import task_threads

    fixed: list[str] = []
    for task in list_tasks():
        if not task_threads.stale_start(task):
            continue

        def apply(cur: dict[str, Any]) -> Optional[bool]:
            if not task_threads.stale_start(cur):
                return False
            cur.pop(task_threads.STARTING, None)
            if cur.get("status") == "requested":
                cur["start_error"] = {"at": _now(), "status": 503, "detail": RESTARTED_WHILE_STARTING, "uncertain": True}
            return None

        try:
            _patch(task["id"], apply)
        except NotFound:
            continue
        fixed.append(task["id"])
    task_threads.sweep_leases()                                   # 어느 표지도 가리키지 않는 임대 파일(쌓이지 않게)
    return fixed


def _start_attempted(task: Any) -> bool:
    """이 Task 의 시작이 엔진을 부른 적이 있는가 - 시작 거절(`start_error`)이나 시작 중 표지가 남았다. 없으면 엔진에 그 Task 의 것은 아무것도 없다."""
    from backend import task_threads

    return isinstance(task, dict) and (bool(task.get("start_error")) or isinstance(task.get(task_threads.STARTING), dict))


def _abandon_engine(task: Any, reason: str, *, attempted: Optional[bool] = None) -> None:
    """시작하지 않은 채 닫힌 엔진 자리 Task(거절 · 철회 · 만료 · 인계)가 엔진에 남겼을 수 있는 일을 거둔다(D651 3단계 - `task_threads.abandon`). 시작을 부른 흔적이
    있을 때만 엔진에 묻는다(`attempted` - 닫기가 `start_error` 를 걷는 길은 닫기 전에 잰 값을 준다). 실패해도 Task 의 닫힘은 그대로다 - 그 스레드에 늦게 오는 차례는
    비용 문이 닫힌 Task 로 거절한다."""
    if not isinstance(task, dict) or task.get("status") not in ("rejected", "withdrawn") or task.get("runs"):
        return
    if not (_start_attempted(task) if attempted is None else attempted):
        return
    from backend import task_threads

    try:
        task_threads.abandon(task, reason)
    except Exception:  # noqa: BLE001 - 엔진 정리의 실패가 Task 의 닫힘을 깨지 않는다
        pass


def _close_waiting(task_id: Any, reason: str, kind: str, detail: Optional[str] = None) -> dict[str, Any]:
    """시작 전의 Task(실행 요청 · 시작 승인)를 `reason` 으로 닫는다 - 잠금 아래에서 아직 기다리는지 다시 보고(동시에 다른 쪽이 먼저 결정했으면 건드리지 않는다),
    이 호출이 닫았을 때만 감사 `kind` 를 한 번 남긴다. 엔진 자리 Task 의 시작이 남긴 일은 거둔다(`_abandon_engine`)."""
    closed: list[bool] = []
    attempted: list[bool] = []

    def apply(cur: dict[str, Any]):
        if not awaits_person(cur) or not _startable(cur):
            return False
        attempted.append(_start_attempted(cur))         # `_close` 가 `start_error` 를 걷기 전에 잰다
        _close(cur, reason, detail)
        closed.append(True)

    result = _patch(task_id, apply)
    if closed:
        if is_run_request(result):
            _audit_task(kind, result, actor={"type": "system", "id": "run-request"}, decision="denied",
                        detail={"source": RUN_REQUEST, "reason": reason, "team_id": (result.get("assignee") or {}).get("team_id"),
                                "team_version": str(result.get("team_version") or "")[:12]})
        else:
            _audit_task(kind, result, actor={"type": "system", "id": "start-approval"}, decision="denied",
                        detail={"source": source_of(result), "reason": reason, "start_approval": True})
        _close_cost(result, "withdrawn", reason)     # 이 요청이 비용 승인을 갖고 있었으면 그것도 닫는다(예약이 있으면 먼저 푼다)
        _abandon_engine(result, reason, attempted=bool(attempted and attempted[-1]))
        # 비용 승인을 닫는 길은 Task 를 한 번 더 저장한다(`mirror`) - 읽는 쪽(보드의 줄 · revision)이 저장된 마지막 판을 보게 다시 읽는다(Codex D609 2차 2,
        # `_expire_cost_wait` 와 같다)
        result = read_task(task_id) or result
    return result


def _close_cost(task: dict[str, Any], state: str, reason: str) -> None:
    """Task 가 다른 길로 닫혔다 - 비용 승인을 닫는다. 비용 문이 없거나 이 Task 에 비용 칸이 없으면 아무것도 하지 않는다."""
    if COST_DOOR is None or not isinstance(task.get("cost"), dict):
        return
    from backend import task_cost

    task_cost.close_cost(task, state=state, reason=reason)


def withdraw_expired(task_id: str) -> dict[str, Any]:
    """기한이 지난 비용 승인을 기다리던 Task 를 닫는다(`withdrawn` + `approval.reason: expired`) - 승인 대기가 아니게 된 Task 는 건드리지 않는다."""
    attempted: list[bool] = []

    def apply(cur: dict[str, Any]):
        if cur.get("status") != "requested" or (cur.get("approval") or {}).get("state") != "pending":
            return False
        attempted.append(_start_attempted(cur))
        _close(cur, REASON_EXPIRED)

    result = _patch(task_id, apply)
    if attempted:
        _abandon_engine(result, REASON_EXPIRED, attempted=attempted[-1])
    return result


def expire_due(task: dict[str, Any]) -> dict[str, Any]:
    """읽을 때 닫는다(스케줄러를 새로 만들지 않는다) - 만료가 지난 실행 요청을 `withdrawn` + `approval.reason: expired` 로 적고 감사 `task_expired` 를 한 번 남긴다.
    다른 Task · 이미 결정된 요청은 그대로 돌려준다(I/O 가 없다). 아무도 읽지 않으면 파일에는 `requested` 로 남지만 승인 문(`_approve_locked`)이 같은 판정을 하므로
    만료된 요청이 run 이 되는 길은 없다."""
    if not _expired(task):
        if COST_DOOR is not None and isinstance(task.get("cost"), dict) and task.get("status") == "requested":
            return _expire_cost_wait(task)
        return task
    try:
        return _close_waiting(task["id"], REASON_EXPIRED, "task_expired")
    except NotFound:
        return task


def _expire_cost_wait(task: dict[str, Any]) -> dict[str, Any]:
    """비용 승인을 24시간 안에 누르지 않았다 - 읽을 때 승인을 `expired` 로 닫고 Task 를 철회한다(예약이 있었으면 풀린다). 아직 기한 안이면 그대로."""
    approval = spend_gate.read_approval((task.get("cost") or {}).get("approval_id"))
    if approval is None or approval.get("state") != "pending" or not spend_gate.is_expired(approval):
        return task
    intent = task.get("start_intent") if isinstance(task.get("start_intent"), dict) else None
    at = spend_gate.parse_stamp(intent.get("at")) if intent else None
    if at is not None and (spend_gate.spend_ledger.now() - at).total_seconds() < 120:
        return task                      # 지금 누르는 중이다 - 끊긴 커밋이면 훑기가 곧 닫는다
    spend_gate.close_approval(approval["approval_id"], state="expired", reason="expired")
    try:
        closed = withdraw_expired(task["id"])
    except NotFound:
        return task
    from backend import task_cost

    task_cost.mirror(task["id"], state="withdrawn")
    return read_task(task["id"]) or closed


def close_run_request(task_id: Any, reason: str) -> dict[str, Any]:
    """팀이 요청 뒤에 바뀌어 승인할 수 없게 된 요청을 닫는다(감사 `task_request_stale`). 이미 결정된 요청은 건드리지 않는다."""
    return _close_waiting(task_id, reason, "task_request_stale")


def team_changed_since(task: dict[str, Any]) -> bool:
    """요청 뒤에 팀이 바뀌었는가(스레드에서 - 파일을 읽는다). 팀이 없어졌거나 판을 못 읽어도 바뀐 것이고, 요청에 적힌 판이 없거나 글이 아니어도 바뀐 것이다 - 지금 판은 늘 해시 글이거나
    None 이라 적힌 판이 그게 아니면 같을 수 없다(닫힌 채 실패 - 판 없이 승인이 시작까지 가는 길이 없다). 판은 소유 기록이 쓰는 것과 같은 입력 - 저장된 문서 그대로 - 으로
    잰다(`team_drafts.current_version`)."""
    from backend import team_drafts

    now = team_drafts.current_version((task.get("assignee") or {}).get("team_id"))
    return now is None or now != task.get("team_version")


def agent_authored_team(conn: Any, assignee: Any) -> bool:
    """맡을 쪽이 personal 연결의 **에이전트가 직접 저장한 초안 팀**인가(스레드에서 - 소유 기록을 읽는다, D472). 그런 팀은 구조와 역할 지시를 사람이 아니라 바깥 에이전트가
    썼다. 이 팀을 시작하는 사람의 동작은 어느 길이든 - 실행 요청의 승인이든 보고에서의 위임이든 - 승인 정책과 상관없이 브라우저 세션이어야 한다(`session_required`).
    local · service 연결과 사람이 허락한 팀은 해당하지 않는다."""
    team_id = assignee.get("team_id") if isinstance(assignee, dict) else None
    if not isinstance(team_id, str) or not isinstance(conn, dict) or conn.get("kind") != "personal":
        return False
    from backend import team_drafts

    return team_drafts.ownership(conn.get("id"), team_id) == "draft"


def session_required(conn: Any, task: dict[str, Any]) -> Optional[str]:
    """이 Task 를 시작하게 하는 사람의 동작이 **브라우저 세션만**이어야 하면 그 거절 문장, 아니면 None(스레드에서). 실행 요청은 늘 그렇고(`RUN_REQUEST_SESSION_ONLY`), 에이전트가
    직접 쓴 초안 팀을 맡는 personal 연결의 Task 도 그렇다(`AGENT_TEAM_SESSION_ONLY` - 토큰을 쥔 에이전트가 자기가 쓴 팀을 보고 위임 라우트로 스스로 시작하는 길을 닫는다).
    전역 토큰 · tailnet 신원은 승인 정책이 Off 여도 이 동작을 못 한다. ⚠️ 세션은 토큰으로 로그인해 만들 수 있다 - 같은 OS 계정의 프로세스가 일부러 그렇게 하는 것은
    막지 못한다(D163 · D201 의 한계 그대로)."""
    if is_run_request(task):
        return RUN_REQUEST_ENGINE_SESSION_ONLY if engine_requester(task) is not None else RUN_REQUEST_SESSION_ONLY
    if task.get("start_approval") is True:
        return START_APPROVAL_SESSION_ONLY          # 바깥 연결이 맡긴 일의 시작(D551) - 그 연결이 쥔 토큰으로 스스로 승인하는 길을 닫는다
    return AGENT_TEAM_SESSION_ONLY if agent_authored_team(conn, task.get("assignee")) else None


def run_request_receipt(task: dict[str, Any]) -> dict[str, Any]:
    """`request_team_run` 라우트의 응답 - 요청한 쪽(바깥 에이전트)에게 나가도 되는 것만 담은 접수증이다. Task 문서를 그대로 돌려주지 않는다: 같은 `request_id` 의 재시도는 run 이
    끝난 뒤에도 같은 Task 를 돌려주므로 문서에는 결과 요약(사람이 공유를 껐을 수 있다) · 승인한 세션 · 반려 글 · run id · 시작 오류(절대 경로가 들 수 있다)가 있다.
    결정 · 진행 · 결과는 `get_updates` 가 사람이 승인 때 고른 공유 설정을 지켜 낸다."""
    approval = task.get("approval") if isinstance(task.get("approval"), dict) else {}
    out: dict[str, Any] = {
        "id": task.get("id"), "connection": task.get("connection"), "source": {"kind": RUN_REQUEST},
        "assignee": {"team_id": (task.get("assignee") or {}).get("team_id")}, "status": task.get("status"),
        "approval": {"state": approval.get("state"),
                     **({"reason": approval["reason"]} if approval.get("reason") in APPROVAL_REASONS else {}),
                     **({"detail": approval["detail"]} if approval.get("detail") else {})},
        "permission": task.get("permission"), "workspace_ref": task.get("workspace_ref"),
        "team_version": task.get("team_version"),
        "expires_at": task.get("expires_at"), "created_at": task.get("created_at"), "updated_at": task.get("updated_at")}
    if isinstance(task.get("note"), str):
        out["note"] = task["note"]
    conn = get_connection(task.get("connection"))
    if pa_confirmation.is_personal_assistant(conn):
        out = pa_confirmation.stamp_execution(out, task, caller=conn)
    return team_compat.task_response(out)


def _sweep_connection(conn_id: str) -> None:
    """새 요청이 들어올 때 이 연결의 기다리는 요청을 정리하고 자리가 있는지 먼저 본다(스레드에서). (1) 팀이 요청 뒤에 바뀐 요청은 어차피 승인할 수 없으니 닫는다(`team_changed`) -
    안 그러면 사람이 승인을 시도해 볼 때까지 24시간 자리를 차지하고 에이전트에게는 취소 도구가 없다. (2) 그래도 상한만큼 차 있으면 **비싼 검사(팀 준비 · git)보다 먼저** 429 로
    거절한다 - 가득 찬 연결이 요청을 퍼부어 Repository 잠금을 계속 잡게 하지 못한다. 권위 있는 판정은 쓰기 때 같은 잠금 아래에서 다시 한다(`_insert_run_request`)."""
    waiting = []
    for other in list_tasks(connection=conn_id):
        if not _is_waiting(other):
            continue
        if team_changed_since(other):
            close_run_request(other["id"], REASON_TEAM_CHANGED)
        else:
            waiting.append(other)
    if len(waiting) >= RUN_REQUESTS_PENDING_MAX:
        raise TooManyRequests(RUN_REQUESTS_FULL)


def _insert_run_request(task: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """`_insert` 와 같되 연결의 대기 상한을 **같은 잠금 안에서** 센다 - 두 요청이 동시에 상한 직전에 들어와도 둘 다 쓰이지 않는다. 같은 멱등 키가 이미 있으면
    상한과 상관없이 그 Task 를 돌려준다(재시도가 상한에 막히지 않는다)."""
    return _insert_capped(task, _is_waiting, RUN_REQUESTS_PENDING_MAX, RUN_REQUESTS_FULL)


def _insert_start_approval(task: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """시작 승인을 기다릴 Task 를 쓴다(D551) - 실행 요청과 같은 잠금 안의 상한(`START_APPROVALS_PENDING_MAX`)."""
    return _insert_capped(task, _is_waiting_start, START_APPROVALS_PENDING_MAX, START_APPROVALS_FULL)


def _insert_unasked(task: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """묻지 않고 시작할 Task 를 쓴다(D763) - 같은 잠금 안에서 그 연결이 묻지 않고 벌여 둔 일의 상한을 센다. 팀 실행은 따로 센다."""
    team_run = is_run_request(task)
    return _insert_capped(task, lambda other: _is_unasked(other, team_run=team_run), *(
        (RUN_REQUESTS_PENDING_MAX, UNASKED_RUNS_FULL) if team_run else (START_APPROVALS_PENDING_MAX, UNASKED_TASKS_FULL)))


def _insert_capped(task: dict[str, Any], waiting, limit: int, full: str) -> tuple[dict[str, Any], bool]:
    path = task_path(task["id"])
    with _lock():
        if path is not None and path.exists():
            cur = _read_obj(path)
            if cur is None:
                raise Conflict("The saved task record is unreadable — fix or remove it in Nabla's data folder")
            return cur, False
        if sum(1 for other in list_tasks(connection=task["connection"]) if waiting(other)) >= limit:
            raise TooManyRequests(full)
        _write_task(task)
    return task, True


def _agent_ceiling(agent_id: Any) -> Optional[str]:
    """그 에이전트의 권한 상한(D195 - 로스터 `harness.permission`). 러너(`TeamRunner._ceiling`)와 같은 읽기이고 정의를 못 읽으면 상한 없음이다."""
    from backend import roster

    try:
        return roster.permission_ceiling(roster.get_agent(str(agent_id)))
    except (KeyError, ValueError, OSError):
        return None


def _candidates(node: dict[str, Any]) -> list[Optional[str]]:
    """이 노드를 돌 수 있는 담당 전부 - 템플릿 자신(`agent_ref`, 없으면 직결 모델)과 풀의 모든 멤버로, 러너의 `_pool_candidates` 와 같은 집합이다(풀 템플릿은 자기 `agent_ref` 도 갖는다).
    값은 **로스터 에이전트 id** 이거나 None 이다: 직결 모델이 맡는 템플릿 자신은 로스터 에이전트가 아니라 상한이 없는 담당(None)이다 - 러너의 `_ceiling` 이 `agent_ref` 만 읽는 것과 같다.
    그래서 모델 id 가 로스터의 에이전트 id 와 겹쳐도(`codex` 는 둘 다에 있다) 그 에이전트의 상한을 물려받지 않는다. 풀 멤버는 러너가 로스터에서 찾아 입히므로(`_overlay_for`) id 로 읽는다."""
    own = node.get("agent_ref")
    model = node.get("model") if isinstance(node.get("model"), dict) else {}
    seats: list[Optional[str]] = []
    if isinstance(own, str) and own:
        seats.append(own)
    elif isinstance(model.get("id"), str) and model["id"]:
        seats.append(None)
    return seats + [a for a in node.get("pool") or [] if isinstance(a, str)]


def effective_node_permission(node: dict[str, Any], run_permission: str) -> Optional[str]:
    """run 이 이 노드에 **실제로 허락하는** 권한 - 노드가 적은 값(`node["permission"]`)이 아니다. 규칙은 러너와 같은 한 벌(`permissions.granted`)이다: plan run 은 천장이라 노드가
    `edits` 를 적었어도 plan 이고, 노드가 명시하면 edits 이상 run 에서는 그 값이 이기고, 그 노드를 돌 에이전트의 권한 상한(D195)이 마지막에 얹힌다. `function` · `human` 노드는
    에이전트가 돌지 않으니 None. 풀 노드는 누가 맡을지 run 이 시작된 뒤에야 정해지므로 **템플릿 자신과 풀 멤버 전부**의 상한 가운데 **가장 넓은 것**(상한이 없는 담당 - 직결 모델이 맡는 템플릿 자신 ·
    로스터에 없는 멤버 - 이 하나라도 있으면 상한 없음)을 쓴다 - 화면이 실제보다 좁게 말하는 쪽으로는 틀리지 않는다."""
    from backend import permissions

    if node.get("kind") in ("function", "human"):
        return None
    ceilings = [_agent_ceiling(seat) if seat is not None else None for seat in _candidates(node)]
    ceiling = None
    if ceilings and all(value is not None for value in ceilings):
        ceiling = max(ceilings, key=lambda value: _RANK_ALL.get(str(value), 2))
    return permissions.granted(node, run_permission, ceiling=ceiling)


def _team_name(team_id: Any) -> Optional[str]:
    """팀 문서의 `meta.name`(승인 카드가 팀을 알아보게 id 와 함께 보인다) - 바깥 에이전트가 지은 글이라 앞 `TEAM_NAME_VIEW_CHARS` 자만 싣고 없으면 None."""
    try:
        team = storage.get_structure(team_id) if isinstance(team_id, str) else None
    except (OSError, ValueError):
        return None
    meta = team.get("meta") if isinstance(team, dict) and isinstance(team.get("meta"), dict) else {}
    name = meta.get("name")
    return name.strip()[:TEAM_NAME_VIEW_CHARS] if isinstance(name, str) and name.strip() else None


def _question(task: dict[str, Any], execution: dict[str, Any], *, follow_up: bool = False) -> pa_questions.Words:
    """비서가 사람에게 물을 말(D763) - 이 Task 가 무슨 일이고 누가 어디에서 하며 무엇을 바꿀 수 있는가."""
    work, access, folder = (task.get("brief") or {}).get("task"), task.get("permission"), task.get("workspace_ref")
    team_id, agents = (task.get("assignee") or {}).get("team_id"), pa_questions.who(execution)
    if follow_up:
        return pa_questions.follow_up(agents, work, access)
    if isinstance(team_id, str):
        return pa_questions.team_run(_team_name(team_id) or team_id, folder, work, agents, access)
    return pa_questions.task(agents, folder, work, access)


def run_request_view(task: dict[str, Any]) -> dict[str, Any]:
    """승인 카드에 필요한 계산 칸(스레드에서 - 팀 · 연결을 읽는다). 저장하지 않는다 - 읽을 때 지금의 팀 · 연결로 잰다(`permission_view` 와 같은 방식). `nodes` 는 노드마다 run 이
    **실제로 허락하는** 권한(`permission` - 요청한 권한이 천장이고 에이전트의 상한이 얹힌다, `effective_node_permission`)과 노드가 적은 값(`declared` - 안 적은 노드는 연결의 상한으로
    채운 값)과 노드의 역할 지시(`role_prompt` - 사람이 승인하며 읽는 글이다. 바깥 에이전트가 쓴 데이터이고 앞 `ROLE_PROMPT_VIEW_CHARS` 자만)이고, 팀을 못 읽으면 None 이다.
    `team_name` 은 팀 이름(없으면 None)이다. 판이 승인의 근거이므로 사람이 실제로 돌 글을 볼 수 있어야 한다. `team_changed` 가 참이면 승인할 수 없다 - 승인 문이 같은 판정으로 닫는다."""
    from backend import permissions, team_drafts

    team_id = (task.get("assignee") or {}).get("team_id")
    conn = _agent_session_conn() if is_agent_session(task) else (get_connection(task.get("connection")) or {})
    # 조사 모드(`research`)도 그대로 보인다 - 채팅 엔진의 요청(D655)이 청할 수 있다. plan 으로 읽으면 화면이 실제보다 좁게 말한다
    run_permission = task.get("permission") if task.get("permission") in (*_RANK_ALL, permissions.RESEARCH) else "plan"

    def node_view(node: dict[str, Any]) -> dict[str, Any]:
        prompt = node.get("role_prompt") if isinstance(node.get("role_prompt"), str) else ""
        role = node.get("role") if isinstance(node.get("role"), dict) else {}
        runs_agent = node.get("kind") not in ("function", "human")
        return {"id": node.get("id"), "kind": node.get("kind", "agent"),
                "agent": node.get("agent_ref") if isinstance(node.get("agent_ref"), str) else None,
                "pool": [a for a in node.get("pool") or [] if isinstance(a, str)],
                "permission": effective_node_permission(node, run_permission),
                "declared": node.get("permission") if runs_agent else None,
                "role": role.get("title") if isinstance(role.get("title"), str) else None,
                "role_prompt": prompt[:ROLE_PROMPT_VIEW_CHARS], "role_prompt_truncated": len(prompt) > ROLE_PROMPT_VIEW_CHARS}

    try:
        nodes: Optional[list[dict[str, Any]]] = [
            node_view(node) for node in cap_team_nodes(_team_nodes(team_id), team_drafts.permission_limit(conn))]
    except TaskError:
        nodes = None
    now, recorded = team_drafts.current_version(team_id), task.get("team_version")
    return {"team_id": team_id, "team_name": _team_name(team_id), "nodes": nodes, "team_version": recorded, "team_version_now": now,
            "team_changed": now is None or now != recorded,
            "expires_at": task.get("expires_at"), "share_result": task.get("share_result", True) is True}


# ── 본문(모델에게 주는 작업 지시) ────────────────────────────────────
def compose_brief(brief: dict[str, Any]) -> str:
    """Task 의 지시 → run 의 질의. 형식은 Codex 초안 그대로다(관련 맥락 · 완료 조건)."""
    text = str(brief.get("task") or "")
    if brief.get("context"):
        text += "\n\n관련 맥락:\n" + str(brief["context"])
    criteria = [str(c) for c in (brief.get("completion_criteria") or [])]
    if criteria:
        text += "\n\n완료 조건:\n" + "\n".join(f"- {c}" for c in criteria)
    return text


def compose_follow_up(parent: Optional[dict[str, Any]], previous_run: Optional[dict[str, Any]], message: str) -> str:
    """재개 열쇠 없이 잇는 후속 — 이전 요청 · 상태 · 결과 일부를 실은 새 본문. 이전 요청은 부모 마지막 run 의 질의 한 겹이다
    (후속이 거듭돼도 겹겹이 쌓지 않게 앞 `PREVIOUS_QUERY_CHARS` 자만)."""
    parent = parent or {}
    query = previous_run.get("query") if isinstance(previous_run, dict) else None
    if not isinstance(query, str) or not query:
        query = compose_brief(parent.get("brief") or {})
    cut = len(query) > PREVIOUS_QUERY_CHARS
    result = parent.get("result") or {}
    summary = str(result.get("summary") or "")
    parts = [f"이전 작업의 요청{' (앞부분만)' if cut else ''}:\n{query[:PREVIOUS_QUERY_CHARS]}",
             f"이전 작업의 상태: {parent.get('status') or 'unknown'}",
             f"이전 작업의 결과(일부일 수 있음):\n{summary}" if summary else "이전 작업의 결과: (없음)",
             f"후속 요청:\n{message}"]
    return "\n\n".join(parts)


def compose_resumed(message: str) -> str:
    """재개 열쇠로 잇는 후속 — 에이전트가 자기 세션에 앞 작업을 들고 있으므로 후속 요청만 싣는다."""
    return f"앞 작업에 이어지는 후속 요청이다.\n\n{message}"


def session_token_of(run: Any) -> Optional[str]:
    """끝난 run → 다음 턴의 재개 열쇠. 웹 Chat · TUI 와 같은 규칙이다(`tui.model.resume_token_from` — 마지막 노드 기록의
    `session_token`). 시험이 둘을 같은 입력으로 대조한다."""
    execs = run.get("node_executions") if isinstance(run, dict) else None
    if not isinstance(execs, list) or not execs:
        return None
    tok = execs[-1].get("session_token") if isinstance(execs[-1], dict) else None
    return tok if isinstance(tok, str) and tok else None


def resume_token_for(task: dict[str, Any], previous_run: Any) -> Optional[str]:
    """후속을 자기 세션으로 이을 열쇠 — 에이전트 Task 이고, 부모 마지막 run 에 열쇠가 있고, 로스터가 `supports_session` 이며, 그 run 의
    노드가 지금 로스터와 같은 모델 · 하네스 모드로 돌았을 때만(다른 모델에게 앞 모델의 세션을 잇게 하지 않는다 — D535 이전 Chat 의
    `keepsResumeToken` 과 같은 뜻. Chat 은 이제 재개한 세션을 새 모델로 잇는 에이전트에서 모델이 바뀌어도 잇는다). 폴더는 후속이 부모의 것을 그대로 쓰므로 같다. 계획으로 팬아웃을 굳힌 Task 는 부모 마지막 실행이
    같은 갈래(끄는 계획은 `off` · `none`, `workflow` 계획은 `on`)로 연 세션일 때만 잇는다."""
    from backend import roster

    agent_id = (task.get("assignee") or {}).get("agent_id")
    token = session_token_of(previous_run)
    if not agent_id or not token:
        return None
    doc = roster.get_agent(agent_id)
    if not isinstance(doc, dict) or not (doc.get("capabilities") or {}).get("supports_session"):
        return None
    nodes = ((previous_run.get("structure") or {}).get("graph") or {}).get("nodes") or []
    node = nodes[0] if nodes and isinstance(nodes[0], dict) else {}
    overlay = roster.node_overlay(doc)
    if node.get("agent_ref") != agent_id or node.get("harness_mode") != overlay.get("harness_mode"):
        return None
    execution = task.get("execution") if isinstance(task.get("execution"), dict) else None
    if execution:
        overlay_model = overlay.get("model") if isinstance(overlay.get("model"), dict) else {}
        node_model = node.get("model") if isinstance(node.get("model"), dict) else {}
        expected_submodel = execution.get("submodel") or overlay_model.get("submodel")
        if expected_submodel and node_model.get("submodel") not in (expected_submodel, overlay_model.get("submodel")):
            return None
        if node_model.get("id") not in (execution.get("model"), overlay_model.get("id"), agent_id):
            return None
        execs = previous_run.get("node_executions") if isinstance(previous_run, dict) else None
        last_exec = execs[-1] if isinstance(execs, list) and execs and isinstance(execs[-1], dict) else {}
        prev_fanout = last_exec.get("fanout")
        want_workflow = execution.get("mode") == "workflow" or execution.get("dynamic_workflow") in ("on", True)
        if want_workflow:
            if prev_fanout != "on":
                return None
        elif execution.get("dynamic_workflow") == "off" or execution.get("mode") in ("single", "max", "swarm"):
            if prev_fanout not in ("off", "none"):
                return None
        return token
    if node.get("model") != overlay.get("model"):
        return None
    return token


# ── run 상태 따라 적기 ───────────────────────────────────────────────
def _outcome(value: Any) -> dict[str, Any]:
    """run.json `outcome` → 상한 있는 꼴. 미해결 목록은 개수로, 잘림 기록은 참거짓으로 줄인다(모델에게 가는 값이다)."""
    if not isinstance(value, dict):
        return {}
    out: dict[str, Any] = {}
    if "verifier_verdict" in value:
        v = value.get("verifier_verdict")
        out["verifier_verdict"] = cut_at_token(v, 200)[0] if isinstance(v, str) else None   # 반 토막 경로를 남기지 않는다
    if "unresolved" in value:
        u = value.get("unresolved")
        out["unresolved"] = len(u) if isinstance(u, list) else 0
    if "truncated" in value:
        out["truncated"] = bool(value.get("truncated"))
    for key in ("interrupted", "deadlocked", "stopped_by_user"):
        if key in value:
            out[key] = bool(value.get(key))
    return out


def derive(task: dict[str, Any], seen: Optional[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """마지막 run 의 모습 → (Task 상태, 결과). 실패는 실패로 남긴다 — `aborted_budget` · `verification_failed` 는 `failed`(원래 값은 `run_status`).

    Task 상태는 바깥 에이전트가 읽는 닫힌 어휘라 새 상태를 더하지 않는다(D413). 검증 미통과 run 의 결과 요약(`summary`)은 머리가 "검증되지 않았다" 이고
    `outcome.unresolved` 가 건수를 말한다."""
    if seen is None:
        # 메모리에도 디스크에도 없다(사람이 지운 run) — 마지막으로 안 상태를 그대로 두고 표시만 한다
        return str(task.get("status") or "running"), {**_EMPTY_RESULT, **(task.get("result") or {}), "run_missing": True}
    if seen.get("live"):
        return ("waiting" if seen.get("waiting") else "running"), {**_EMPTY_RESULT, "run_status": "running"}
    run_status = seen.get("status")
    if run_status == "completed":
        status = "completed"
    elif run_status == "stopped":
        status = "stopped"
    elif run_status is None or run_status in storage.DONE_RUN_STATUSES:
        status = "failed"
    else:
        status = "running"
    final = seen.get("final_output") if isinstance(seen.get("final_output"), str) else ""
    summary, truncated = cut_at_token(final, SUMMARY_CHARS)   # 잘린 끝에 반 토막 경로를 남기지 않는다(`textcut`)
    result: dict[str, Any] = {
        "summary": summary,
        "summary_truncated": truncated,
        "run_status": run_status if isinstance(run_status, str) else None,
        "outcome": _outcome(seen.get("outcome")),
        "mock_run": seen.get("mock_run") if isinstance(seen.get("mock_run"), bool) else None,
        "verification": VERIFICATION,
    }
    if isinstance(seen.get("error"), str) and seen["error"]:
        result["error"] = seen["error"][:500]
    elif status == "failed":
        # run 전체의 오류가 없으면 첫 실패 노드의 오류를 싣는다 - 벤더의 거절(구독 만료 · 403 같은 것)이 노드 기록에만 있어 맡긴 쪽이 "failed" 만 읽고 까닭을 몰랐다
        node_error = next((ex.get("error") or ex.get("parse_error") for ex in seen.get("node_executions") or []
                           if isinstance(ex, dict) and ex.get("status") not in ("ok", "skipped")
                           and isinstance(ex.get("error") or ex.get("parse_error"), str) and (ex.get("error") or ex.get("parse_error"))), None)
        if node_error:
            result["error"] = cut_at_token(node_error, 500)[0]
    return status, result


def refresh_task(task: dict[str, Any], view, engine: Optional[Callable[[dict[str, Any]], Any]] = None) -> dict[str, Any]:
    """Task 의 상태를 마지막 run 에 맞춘다(스레드에서). 바뀌었을 때만 쓰고, 끝난 상태는 다시 읽지 않는다(run.json 은 불변이다).
    마지막 줄이 엔진 스레드의 것(D651 3단계)이면 `engine(run 줄)` 이 엔진의 모습을 읽는다(서버는 감시자의 표를 쓰는 `ServerRuns.engine_view`) - 없으면 엔진에 바로 묻는다."""
    runs = task.get("runs") or []
    if not runs:
        return task
    if task.get("status") in TERMINAL and (task.get("result") or {}).get("run_status"):
        return task
    from backend import task_threads

    if task_threads.is_engine_entry(runs[-1]):
        return _refresh_engine(task, runs[-1], engine or task_threads.seen)
    last = runs[-1].get("run_id") if isinstance(runs[-1], dict) else None
    seen = view(last) if isinstance(last, str) else None
    status, result = derive(task, seen)
    if status == task.get("status") and result == task.get("result"):
        return task
    with _lock():
        cur = read_task(task.get("id"))
        if cur is None:
            return task
        cur_runs = cur.get("runs") or []
        if not cur_runs or not isinstance(cur_runs[-1], dict) or cur_runs[-1].get("run_id") != last:
            return cur                                 # 그 사이 새 run 이 붙었다 — 다음 조회가 그것을 따른다
        if (cur.get("status"), cur.get("result")) != (task.get("status"), task.get("result")):
            # 그 사이 다른 조회가 먼저 적었다 — 늦게 온 이 계산(도는 run 을 본 낡은 값일 수 있다)으로 덮지 않는다. 이미 끝났으면
            # 그대로 두고(run.json 은 불변이다), 아니면 잠금 안에서 다시 계산한다.
            if cur.get("status") in TERMINAL and (cur.get("result") or {}).get("run_status"):
                return cur
            status, result = derive(cur, view(last))
            if (status, result) == (cur.get("status"), cur.get("result")):
                return cur
        cur["status"], cur["result"] = status, result
        cur["updated_at"] = _now()
        _write_task(cur)
    if status in TERMINAL and isinstance(cur.get("cost"), dict) and cur["cost"].get("state") == "approved" and COST_DOOR is not None:
        from backend import task_cost

        try:
            task_cost.settle_cost(cur, seen)      # 요청 층 정산의 합을 final 로 적고 남은 예약을 돌려준다(실패해도 Task 의 상태는 바뀌지 않는다 - 훑기가 마저 한다)
        except Exception:  # noqa: BLE001
            pass
        cur = read_task(cur["id"]) or cur
    return cur


def _refresh_engine(task: dict[str, Any], entry: dict[str, Any], engine: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    """엔진 스레드에서 도는 Task(D651 3단계)의 상태를 엔진에 맞춘다 - `refresh_task` 의 엔진 판. 엔진에 묻는 것은 잠금 밖이고, 잠금 안에서는 그 사이 다른 쓰기(새 줄 ·
    다른 조회의 적기)가 끼었으면 덮지 않는다. 끝났으면 그 스레드의 기록을 닫는다(감시자가 더 읽지 않는다 - 후속 · 재시도의 걸음이 다시 연다). 엔진의 모델 호출은
    엔진의 비용 문(D649)이 재므로 Task 의 비용 정산이 없다."""
    from backend import task_threads

    status, result = task_threads.derive(task, engine(entry))
    if status == task.get("status") and result == task.get("result"):
        return task
    key = task_threads.entry_key(entry)
    with _lock():
        cur = read_task(task.get("id"))
        if cur is None:
            return task
        cur_runs = cur.get("runs") or []
        if not cur_runs or task_threads.entry_key(cur_runs[-1]) != key:
            return cur                                 # 그 사이 새 줄이 붙었다 — 다음 조회가 그것을 따른다
        if (cur.get("status"), cur.get("result")) != (task.get("status"), task.get("result")):
            return cur                                 # 그 사이 다른 조회가 먼저 적었다 - 늦게 온 이 계산으로 덮지 않는다
        cur["status"], cur["result"] = status, result
        if status in TERMINAL:
            cur_runs[-1]["engine"]["status"] = status      # 그 줄의 끝 상태 - 재시도 뒤에도 기록(Run history)이 그 시도의 끝을 말한다
        cur["updated_at"] = _now()
        _write_task(cur)
    try:
        from backend import task_checkpoints

        task_checkpoints.record_engine_step_checkpoint(cur, entry=entry, status=status, result=result)
    except Exception:  # noqa: BLE001 — 체크포인트 기록 실패가 엔진 Task 상태 갱신을 막아서는 안 된다
        pass
    if status in TERMINAL:
        task_threads.close(entry)
    return cur


def _audit_task(kind, task, *, summary=None, **kwargs):
    try:
        from backend import audit, tracking_kinds

        assignee = task.get("assignee") or {}
        if kind not in tracking_kinds.ALIASES and kind != "task.withdrawn":
            audit.record(kind, summary or kind.replace("_", " "), task_id=task["id"], connection=task.get("connection"),
                         agent=assignee.get("agent_id"), data_root=storage.root(), **kwargs)
            return
        payload = {"span_id": f"task:{task['id']}"}
        if kind == "task_created":
            payload.update(source_kind=source_of(task)["kind"], connection=task.get("connection"),
                           assignee_kind="agent" if assignee.get("agent_id") else "team",
                           permission=task.get("permission"), team_id=assignee.get("team_id"),
                           parent_task_id=task.get("parent_task"), started_at=task.get("created_at"))
        elif kind in {"task_started", "task_auto_started"}:
            payload["approval_state"] = (task.get("approval") or {}).get("state")
        elif kind == "task_start_refused":
            detail = kwargs.get("detail") or {}
            if isinstance(detail, dict):
                payload["status"] = str(detail["status"]) if detail.get("status") is not None else None
        run_id = kwargs.get("run_id")
        audit.emit(kind, summary or kind.replace("_", " "), task_id=task["id"], connection=task.get("connection"),
                   agent=assignee.get("agent_id"), agent_id=assignee.get("agent_id"), source="tasks",
                   project_key=task.get("project_key"), ref=f"run:{run_id}" if run_id else f"task:{task['id']}",
                   payload=payload, data_root=storage.root(), **kwargs)
    except Exception:  # noqa: BLE001 — 감사 emitter 가 고장 나도 Task 의 저장 · 승인 · 철회는 끝낸다
        pass


def _comment(body: Any) -> Optional[str]:
    if body is None:
        return None
    if not isinstance(body, dict) or set(body) - {"comment"}:
        raise Invalid("The body holds an optional comment")
    value = body.get("comment")
    if value is None or value == "":
        return None
    return _text(value, COMMENT_CHARS, what="comment")


def _cost_approval_body(body: Any) -> tuple[Optional[float], Optional[bool], Optional[str]]:
    """비용 승인 본문 - `approved_usd`(사람이 정한 최대 지출, 없으면 카드의 제안) · `share_result`(실행 요청만) · `comment`. 그 밖의 칸은 400."""
    if body is None:
        return None, None, None
    if not isinstance(body, dict) or set(body) - {"approved_usd", "share_result", "comment"}:
        raise Invalid("The body holds approved_usd, share_result and comment only")
    amount = body.get("approved_usd")
    if amount is not None and (isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount != amount or amount <= 0
                               or amount > 1000):
        raise Invalid("approved_usd must be a positive number of US dollars")
    share = body.get("share_result")
    if share is not None and not isinstance(share, bool):
        raise Invalid("share_result must be true or false")
    return (float(amount) if amount is not None else None), share, _comment(body.get("comment"))


def _approval_body(body: Any) -> tuple[Optional[str], Optional[bool]]:
    """승인 본문 → (comment, share_result). `share_result` 는 사람이 실행 요청을 승인하면서 고르는 결과 공유(Q-H)다 - 참이면 끝난 run 의 결과 요약이 `get_updates` 로 그
    요청의 에이전트에게 간다. 실행 요청이 아닌 Task 에 오면 `_approve_locked` 가 400 으로 거절한다. 칸이 없으면 None(= 요청 때 적은 기본값을 둔다)."""
    if body is None:
        return None, None
    if not isinstance(body, dict) or set(body) - {"comment", "share_result"}:
        raise Invalid("The body holds an optional comment and, for a team run request, share_result")
    share = body.get("share_result")
    if share is not None and not isinstance(share, bool):
        raise Invalid("share_result must be true or false")
    return _comment({key: value for key, value in body.items() if key == "comment"}), share


def _status_filter(value: Any) -> Optional[set[str]]:
    if value is None or value == "":
        return None
    wanted = {s.strip() for s in str(value).split(",") if s.strip()}
    if not wanted or wanted - {*STATUSES, QUEUED}:
        raise Invalid("status must be one or more of " + ", ".join((*STATUSES, QUEUED)))
    return wanted


# ── 서비스(비동기 흐름) ─────────────────────────────────────────────
def _no_room(exc: BaseException, task: dict[str, Any]) -> bool:
    """이 PC 가 바빠(D568) 거절된 시작인가. 부하 문은 Nabla 의 실행기에만 있다 - 엔진 스레드의 429 는 다른 까닭이라 기다리지 않는다."""
    from backend import task_threads

    return isinstance(exc, StartRefused) and exc.status == 429 and not task_threads.on_engine(task)


class TaskService:
    """Task 의 상태 전이 한 벌 — 같은 Task 의 변경은 Task 마다의 asyncio 잠금으로 줄을 세운다(승인 둘이 run 둘을 띄우지 않게).

    파일의 읽고-쓰기는 `inbox/.lock`(프로세스 사이)이 지킨다. 승인은 run 이 **시작된 뒤에** 적는다 — 시작이 거절되면 Task 는 승인
    대기 그대로이고(`start_error`), 적기가 실패하면 방금 띄운 run 을 멈춘다. 그 사이 서버가 죽으면 run 도 같이 죽고(서버 소유)
    다음 기동이 `stopped` 로 닫는다.
    """

    def __init__(self, port: RunPort):
        self.port = port
        self._locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = \
            weakref.WeakKeyDictionary()
        # root Task 사슬 단위 잠금 — 항상 개별 Task 잠금(`_lock_for`) 바깥에서 잡아 실행 시작(자식 포함)과 관리자 변경 경합을 직렬화한다.
        self._chain_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = \
            weakref.WeakKeyDictionary()
        self._room_waits: set[asyncio.Task] = set()        # 자리를 기다리는 시작들(`_wait_for_room`) - 도는 동안 붙들어 둔다

    def _lock_for(self, task_id: str) -> asyncio.Lock:
        # 잠금은 이벤트 루프에 묶인다 — 시험이 앱 하나를 여러 루프에서 부르면 루프마다 따로 둔다
        table = self._locks.setdefault(asyncio.get_running_loop(), {})
        lock = table.get(task_id)
        if lock is None:
            lock = table[task_id] = asyncio.Lock()
        return lock

    def _chain_lock_for(self, root_id: str) -> asyncio.Lock:
        table = self._chain_locks.setdefault(asyncio.get_running_loop(), {})
        lock = table.get(root_id)
        if lock is None:
            lock = table[root_id] = asyncio.Lock()
        return lock

    @property
    def engine_view(self) -> Optional[Callable[[dict[str, Any]], Any]]:
        """엔진 스레드의 run 줄을 읽는 쪽(D651 3단계) - 서버는 감시자의 표를 먼저 보는 `ServerRuns.engine_view` 다. 없는 구현(시험의 가짜)이면 엔진에 바로 묻는다."""
        found = getattr(self.port, "engine_view", None)
        return found if callable(found) else None

    def _refresh(self, task: dict[str, Any]) -> dict[str, Any]:
        return refresh_task(task, self.port.view, self.engine_view)

    # 읽기
    async def get(self, task_id: Any, *, connection: Any = None) -> dict[str, Any]:
        """Task 하나 — 마지막 run 을 따라 다시 적는다. `connection` 을 주면 그 연결의 Task 여야 하고, 아니면 404 다(남의 연결의
        Task 가 있다는 것도 드러내지 않는다). MCP 다리는 늘 자기 연결을 보낸다 — 화면은 주지 않는다."""
        task = await asyncio.to_thread(read_task, task_id)
        if task is None or (connection is not None and task.get("connection") != connection):
            raise NotFound("Task not found")
        task = await asyncio.to_thread(expire_due, task)           # 만료가 지난 실행 요청은 읽을 때 닫힌다(D472)
        return await asyncio.to_thread(self._refresh, task)

    async def detail(self, task_id: Any, *, connection: Any = None) -> dict[str, Any]:
        """`GET /api/tasks/{id}` — `get` 에 집행 표시(`permission_view` — 지금의 로스터 · 팀으로 계산, 저장하지 않는다)를 얹는다. 실행 요청에는 승인 카드가 쓰는
        계산 칸 `run_request_view`(노드 · 팀이 바뀌었는가 · 만료)도 얹는다."""
        task = await self.get(task_id, connection=connection)
        extra = await asyncio.to_thread(permission_view, task)
        if is_run_request(task):
            extra = {**extra, "run_request_view": await asyncio.to_thread(run_request_view, task)}
        if awaits_person(task) and _pending(task):
            from backend import task_conditions

            # 승인 창의 실행 조건(D551) - 지금 돌면 실제로 실릴 에이전트 · 모델 · 강도 · 권한. 저장하지 않는다
            extra = {**extra, "start_view": await asyncio.to_thread(task_conditions.view_for_person, task)}
        return {**task, **extra}

    async def list(self, *, status: Any = None, connection: Any = None, source: Any = None, limit: Any = TASK_LIST_DEFAULT,
                   select: Optional[Callable[[list[dict[str, Any]]], list[dict[str, Any]]]] = None) -> dict[str, Any]:
        """`source` 는 Task 의 출처(`chat` · `report` · `run_request`)로 거른다 - Inbox 가 기다리는 팀 실행 요청만 읽어, 같은 목록의 다른 시작 전 Task 가 200건 상한을 채워도 승인 카드가 밀려나지 않게 한다."""
        wanted = _status_filter(status)
        if connection is not None and not valid_connection_id(connection):
            raise Invalid("connection must be a connection ID")
        if source is not None and source not in SOURCE_KINDS:
            raise Invalid("source must be one of " + ", ".join(SOURCE_KINDS))
        try:
            limit = max(1, min(int(limit), TASK_LIST_MAX))
        except (TypeError, ValueError):
            raise Invalid("limit must be a number") from None
        def collect() -> dict[str, Any]:
            out = []
            for task in shared_tasks():
                if connection is not None and task.get("connection") != connection:
                    continue
                if _expired(task):                                              # 만료가 지난 실행 요청은 읽을 때 닫힌다(D472)
                    task = expire_due(task)
                if task.get("runs") and task.get("status") not in TERMINAL:     # 끝난 Task 는 다시 읽지 않는다(run.json 은 불변)
                    task = self._refresh(task)
                word = QUEUED if waits_for_room(task) else task.get("status")
                if (wanted is None or word in wanted) and (source is None or source_of(task)["kind"] == source):
                    out.append(dict(task))                                      # 부른 쪽이 칸(`board`)을 얹는다 - 나눠 쓰는 문서는 그대로 둔다
            if select is not None:
                out = select(out)
            # `run_requests` - 걸러진 Task 중 실행 요청(D472)의 개수다. 사이드바는 개수만 담은 작은 응답 하나로 "N team runs to approve" 를 따로 센다(요청을 더 보내지 않는다).
            return {"tasks": out[:limit], "total": len(out), "run_requests": sum(1 for task in out if is_run_request(task) and not waits_for_room(task))}

        return await asyncio.to_thread(collect)

    # 만들기
    async def create(self, body: Any, *, remote_mcp: dict | None = None) -> dict[str, Any]:
        pa_cid: Any = None
        pa_team_overrides: Optional[dict[str, Optional[str]]] = None
        pa_hash_args: Optional[dict[str, Any]] = None
        is_pa = False
        if remote_mcp is None and isinstance(body, dict) and valid_connection_id(body.get("connection")):
            conn_preview = await asyncio.to_thread(get_connection, body.get("connection"))
            is_pa = pa_confirmation.is_personal_assistant(conn_preview)
            if is_pa:
                pa_hc = body.get("human_confirmed")
                if pa_hc not in (None, True, False):
                    raise Invalid("human_confirmed must be true or false")
                pa_cid = body.get("confirmation_id")
                alias_agent = body.get("agent")
                if alias_agent is not None and (not isinstance(alias_agent, str) or not alias_agent.strip() or len(alias_agent) > 120):
                    raise Invalid("agent must be a valid agent ID")
                clean_alias = alias_agent.strip() if isinstance(alias_agent, str) else None
                if clean_alias and body.get("agent_id") is not None and clean_alias != body.get("agent_id"):
                    raise Invalid("agent and agent_id must match when both are given")
                has_team_or_plan = any(body.get(k) is not None for k in ("team_id", "squad_id", "plan_id"))
                body = {k: v for k, v in body.items() if k not in ("confirmation_id", "human_confirmed", "agent")}
                if clean_alias and not has_team_or_plan and "agent_id" not in body:
                    body["agent_id"] = clean_alias
                if has_team_or_plan and any(v is not None for v in (clean_alias, body.get("model"), body.get("effort"))):
                    for k in ("model", "effort"):
                        raw_v = body.get(k)
                        if raw_v is not None and (not isinstance(raw_v, str) or not raw_v.strip() or len(raw_v) > 120):
                            raise Invalid(f"{k} must be a non-empty string")
                    pa_team_overrides = {
                        "agent": clean_alias,
                        "model": body.pop("model", None),
                        "effort": body.pop("effort", None),
                    }
                pa_hash_args = dict(body)
        draft = parse_create(body)
        conn = await asyncio.to_thread(_live_connection, draft["connection"])
        if remote_mcp is not None:
            # 요청 본문과 분리한다. PC가 확인한 위임 정보는 승인 지문과 생성 감사에 같이 남긴다.
            if not START_APPROVAL or conn.get("kind") != "local":
                raise Forbidden("Remote tasks require a local connection and start approval.")
            draft["source"] = {**remote_mcp, "kind": "remote_mcp"}
        elif is_pa:
            draft["_pa_tool"] = "delegate_task"
            draft["_pa_confirmation_id"] = pa_cid
            draft["_pa_hash_args"] = pa_hash_args or {}
            if pa_team_overrides:
                draft["_pa_team_overrides"] = pa_team_overrides
        return await self._submit(conn, draft)

    async def _submit(self, conn: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
        if research_connection.is_research(conn):
            # 연구 연결(D420 · D421)은 `research-scan` 팀 하나만 작업 폴더 없이 읽기 전용으로 맡긴다 — 새 위임도 후속도 이 한 문을 지난다. 초안을
            # 만들기 전에 거절하고, 권한은 요청이 적은 값이 아니라 서버의 값으로 정한다(지문 · 멱등 키도 그 값으로 만든다)
            why = research_connection.violation(draft)
            if why:
                raise Forbidden(why)
            draft = research_connection.forced(draft)
        task = _new_task(conn, draft)
        chain_root = await asyncio.to_thread(root_task_id, draft["parent_task"]) if draft.get("parent_task") else task["id"]
        async with self._chain_lock_for(chain_root), self._lock_for(task["id"]):
            existing = await asyncio.to_thread(read_task, task["id"])
            if existing is not None:
                # 같은 요청의 재시도도 읽기다 - 기한이 지난 기다림은 여기서 닫아 기다린다고 답하지 않는다
                return await self._replay(await asyncio.to_thread(expire_due, existing), task, conn)
            await asyncio.to_thread(_resolve_task_plan, conn, task)
            # 별칭 → 이 PC 의 절대 경로(모르는 이름 · 뿌리 밖은 403). 후속은 부모가 돈 폴더와 같아야 한다 — 그 사이 뿌리가 바뀌었으면 409
            task["workspace"] = await asyncio.to_thread(resolve_workspace, conn, task.get("workspace_ref"))
            if draft.get("parent_workspace") is not None and task["workspace"] != draft["parent_workspace"]:
                raise Conflict("The folder of the original task changed in this connection — start a new task")
            await asyncio.to_thread(check_scope, conn, task)
            await asyncio.to_thread(check_target, task)
            await asyncio.to_thread(check_pick, task)
            creator_actor = _history_actor(conn_id=conn["id"])
            if not task.get("parent_task"):
                await asyncio.to_thread(_record_initial_assignee, task, creator_actor)
            if isinstance(task.get("manager"), dict):
                resolved_mgr = await asyncio.to_thread(resolve_manager, task["manager"], conn=conn)
                task["manager"] = resolved_mgr
                task["manager_version"] = 1
                _append_assignment_history(
                    task,
                    role="manager",
                    action="assigned",
                    prev=None,
                    nxt=resolved_mgr,
                    at=task["created_at"],
                    by=creator_actor,
                )
            await self._place(task)                 # 실행 자리(D651 3단계) - 승인이 붙는 조건(`seal`)보다 먼저 정한다
            pa_tool = draft.get("_pa_tool")
            if isinstance(pa_tool, str) and pa_confirmation.is_personal_assistant(conn):
                exec_info = await asyncio.to_thread(pa_confirmation.resolve_task_execution, task)
                team_overrides = draft.get("_pa_team_overrides")
                if isinstance(team_overrides, dict):
                    team_tid = (task.get("assignee") or {}).get("team_id")
                    mismatch = pa_confirmation.check_team_override_mismatch(
                        team_tid,
                        exec_info,
                        agent=team_overrides.get("agent"),
                        model=team_overrides.get("model"),
                        effort=team_overrides.get("effort"),
                    )
                    if mismatch:
                        raise Invalid(mismatch)
                fu_overrides = draft.get("_pa_followup_overrides")
                if isinstance(fu_overrides, dict):
                    ov_a, ov_m, ov_e = fu_overrides.get("agent"), fu_overrides.get("model"), fu_overrides.get("effort")
                    parent_agent = (task.get("assignee") or {}).get("agent_id")
                    if (
                        (ov_a and ov_a not in (exec_info.get("agent"), parent_agent))
                        or (ov_m and ov_m != exec_info.get("model"))
                        or (ov_e and ov_e != exec_info.get("effort"))
                    ):
                        raise Invalid(
                            "follow_up_task keeps the parent task's agent, model and effort; use delegate_task to change them"
                        )
                # 이미 답한 일의 후속은 다시 묻지 않는다(D763) - 에이전트 · 모델 · 강도가 사람이 읽은 그대로일 때만이다
                pa_conf = pa_confirmation.allowed_before(draft.get("_pa_parent"), exec_info) or await self._ask_first(
                    conn,
                    task,
                    tool=pa_tool,
                    args_for_hash=draft.get("_pa_hash_args") or {},
                    execution=exec_info,
                    confirmation_id=draft.get("_pa_confirmation_id"),
                    request_id=draft["request_id"],
                    question=await asyncio.to_thread(_question, task, exec_info, follow_up=pa_tool == "follow_up_task"),
                )
                if pa_conf is not None:
                    task["pa_confirmation"] = pa_conf
            agreed = pa_confirmation.answered(task.get("pa_confirmation"))      # 사람이 비서의 대화에서 이미 답했다(D763) - Nabla 에서 다시 묻지 않는다
            gated = START_APPROVAL
            if gated:
                if not agreed:
                    # 사람을 기다릴 자리가 있는지 비싼 비용 판정보다 먼저 본다 - 권위 있는 판정은 쓰기 때 같은 잠금 아래에서 다시 한다(`_insert_start_approval`)
                    await asyncio.to_thread(_room_for_start_approval, task["connection"])
                task["start_approval"] = True
                task["expires_at"] = _stamp_after(START_APPROVAL_TTL)
                from backend import team_drafts, task_conditions

                # 승인은 지금의 조건에 붙는다. 팀이면 그 판도 적어 run 을 만드는 자리가 다시 잰다(실행 요청과 같은 규칙)
                if isinstance((task.get("assignee") or {}).get("team_id"), str):
                    task["team_version"] = await asyncio.to_thread(team_drafts.current_version, task["assignee"]["team_id"])
                task["start_conditions"] = await asyncio.to_thread(task_conditions.seal, task)
            cost = await self._cost_gate(task)      # 종량 · 모름이면 Task 를 만들기 전에 상한을 구할 수 없는 대상을 거절하고, 아니면 승인 대기로 둔다(시작 0)
            if cost is not None:
                task["cost"] = cost
            stored, created = await (self._insert_agreed(task) if gated and agreed
                                     else asyncio.to_thread(_insert_start_approval if gated else _insert, task))
            if not created:
                return await self._replay(stored, task, conn)
            audit_detail: dict[str, Any] = {"source": source_of(stored)}
            if isinstance(stored.get("route"), dict):
                audit_detail["route_tier"] = stored["route"].get("tier")
                audit_detail["mode"] = stored["route"].get("mode")
            if gated:
                audit_detail["start_approval"] = True
            if isinstance(stored.get("pa_confirmation"), dict) and stored["pa_confirmation"].get("confirmation_id"):
                audit_detail["confirmation_id"] = stored["pa_confirmation"]["confirmation_id"]
            _audit_task("task_created", stored, actor={"type": "connection", "id": conn["id"]}, detail=audit_detail)
            if cost is not None or (gated and not agreed):
                # 사람의 시작 승인(D551)이나 비용 승인을 기다린다 - 어댑터 호출 0 · run 0. 종량이면 비용 승인 하나가 시작 승인을 겸한다(`approve_cost` → `_approve_locked`)
                return stored
            if gated:
                return await self._start_agreed(stored)
            try:
                # 시작 승인이 꺼진 시험 길(`START_APPROVAL` False)의 즉시 시작. git 검사 동안 연결이 철회되거나 좁아졌을 수 있어 시작 직전에 다시 읽는다 - 그 연결의 상한이 시작에 실린다.
                fresh = await asyncio.to_thread(recheck_connection, stored)
                return await self._start(stored, state="auto", by="connection", comment=None, conn=fresh)
            except TaskError as exc:
                await asyncio.to_thread(_patch, stored["id"], lambda cur: cur.update(
                    start_error={"at": _now(), "status": exc.status, "detail": str(exc)[:500]}))
                _audit_task("task_start_refused", stored, decision="denied", detail={"status": exc.status})
                raise

    @staticmethod
    async def _place(task: dict[str, Any]) -> None:
        """에이전트 담당 Task 의 실행 자리를 요청 때 정해 `runner` 칸에 적는다(D651 3단계 - 설계 §5.3 · §8 결정 2). 엔진이 그 담당을 돌릴 수 있으면 `engine`, 아니면 `nabla` 와
        까닭이다. 후속은 부모의 자리를 이미 실었다(`task_threads.inherited`). 팀 Task 는 칸이 없다(늘 Nabla 의 실행기)."""
        if "agent_id" not in (task.get("assignee") or {}) or isinstance(task.get("runner"), dict):
            return
        from backend import task_threads

        runner = await asyncio.to_thread(task_threads.placement, task)
        if runner is not None:
            task["runner"] = runner

    async def _cost_gate(self, task: dict[str, Any]) -> Optional[dict[str, Any]]:
        """새 Task 의 종량 비용 문(Nebula N1 design §6.4). 구독 · 로컬이면 None(비용 승인 없음 - 시작은 시작 승인 뒤다, D551). 종량 · 모름인데 상한을 구할 수 없으면 `CostError`(Task 를 만들기 전에,
        승인 기록 0 · 어댑터 호출 0). 상한을 구할 수 있으면 Task 에 실을 `cost` 칸(대기 승인 하나를 만들었다)."""
        if COST_DOOR is None or spend_gate.inert():
            return None
        from backend import task_cost

        return await asyncio.to_thread(task_cost.gate, task)

    async def _ask_first(self, conn: dict[str, Any], task: dict[str, Any], **gate: Any) -> Optional[dict[str, Any]]:
        """비서의 물음 하나(D763) - 답의 기록을 돌려주거나 `ConfirmationRequired` 로 묻는다. 사람이 Nabla 의 비용 카드에서 시작을 정할 일은 묻지 않는다(None): 같은 일을 두 번
        허락하게 하지 않는다. 상한을 구할 수 없어 돌 수 없는 일은 사람에게 묻기 전에 여기서 거절된다(`CostError`)."""
        try:
            return await asyncio.to_thread(pa_confirmation.enforce_pa_gate, conn, **gate)
        except pa_confirmation.ConfirmationRequired:
            from backend import task_cost

            if not await asyncio.to_thread(task_cost.needs_approval, task):
                raise
            return None

    async def approve_cost(self, approval_id: Any, body: Any, *, proof: dict[str, Any]) -> dict[str, Any]:
        """비용 승인 - 브라우저 세션이 누른다(`POST /api/spend/approvals/{id}/approve`). 그 Task 의 잠금 안에서 차례로: 승인이 `pending` 인가 → 지문이 그대로인가 → 지금 시각으로
        견적을 다시 낸다(승인 기준의 `1 + reapprove_growth_percent/100` 배를 넘으면 견적을 고쳐 적고 409 `estimate_grew`) → 쓰기 셋을 **정해진 차례로**: ① Task 에 먼저 시작 의도
        ② 장부 잠금 안에서 하루 합계 검사(넘으면 409 `daily_cap_reached`, 의도를 닫고 승인은 `pending` 그대로)와 승인 층 예약(최대 지출 전부, 승인 id 로 멱등) ③ 승인 파일 `approved`.
        그 뒤에 사람의 승인 몸 `_approve_locked` 를 부른다 - 몸은 ③ 이 내구로 적힌 뒤에만 불리므로 승인 파일이 아직 `pending` 이면 그 승인으로는 시작이 한 번도 없었다."""
        if COST_DOOR is None:
            raise NotFound("Approval not found")
        approval = await asyncio.to_thread(spend_gate.read_approval, approval_id)
        if approval is None or approval.get("scope") != "task":
            raise NotFound("Approval not found")
        amount, share_result, comment = _cost_approval_body(body)
        chain_root = await asyncio.to_thread(root_task_id, approval["task_id"])
        async with self._chain_lock_for(chain_root), self._lock_for(approval["task_id"]):
            return await self._approve_cost_locked(str(approval_id), amount, share_result, comment, proof)

    async def _approve_cost_locked(self, approval_id: str, amount: Optional[float], share_result: Optional[bool], comment: Optional[str],
                                   proof: dict[str, Any]) -> dict[str, Any]:
        from backend import task_cost

        approval = await asyncio.to_thread(spend_gate.read_approval, approval_id)
        task = await asyncio.to_thread(read_task, (approval or {}).get("task_id"))
        if approval is None or task is None:
            raise NotFound("Approval not found")
        cost = task.get("cost") if isinstance(task.get("cost"), dict) else {}
        if cost.get("approval_id") != approval_id or approval.get("state") != "pending":
            # 커밋이 끝난 승인(`approved`)의 누름은 시작이 없었어도 409 다 - 커밋 뒤 · 시작 전을 영수증 없이는 가를 수 없다(N1b-3 의 `resume_start` 가 잇는다). 닫힌 · 바뀐 승인도 같다
            raise Conflict("This approval is not waiting")
        if task.get("status") != "requested" or (task.get("approval") or {}).get("state") != "pending":
            raise Conflict("This task is not waiting for approval")
        run_request = is_run_request(task)
        if share_result is not None and not run_request:
            raise Invalid("share_result applies to team run requests only")
        if spend_gate.is_expired(approval):
            await asyncio.to_thread(_expire_cost_wait, task)
            raise Conflict("This approval expired. Ask for the task again")
        if fingerprint_of(task) != task.get("fingerprint"):
            raise Conflict("This task changed after it was requested. Ask for a new task")
        await self._refuse_changed_conditions(task)                 # 예약을 잡기 전에 잰다 - 시작하지 않을 일의 돈을 묶지 않는다
        await asyncio.to_thread(check_ended, task)                  # 기다리는 동안 모델이 끝났으면 견적을 다시 내기 전에 말한다
        since = spend_gate.since_day(approval) or None
        intent = task.get("start_intent") if isinstance(task.get("start_intent"), dict) and task["start_intent"].get("approval_id") == approval_id else None
        decider = spend_gate._decider(proof.get("session"))
        ledger = await asyncio.to_thread(spend_gate.spend_ledger.peek_status, approval_id, since=since)
        if intent is not None and ledger["state"] in ("depleted", "released"):
            # 끊긴 커밋의 예약이 이미 풀렸거나(상한 낮추기가 0 으로 덜었다) 닫혔다 - 이 id 로는 다시 몫을 얻을 수 없다. 커밋을 마저 하지 않고 되돌림으로 새 승인에 잇는다
            fresh = await asyncio.to_thread(task_cost.rollback, approval["task_id"], approval_id, task_cost.SHRUNK)
            raise CostError(409, "approval_replaced", "This approval no longer holds any budget. Approve the new cost request in Inbox",
                            approval_id=(fresh or {}).get("approval_id"))
        if intent is None:
            items = await asyncio.to_thread(task_cost.plan, task)
            if no := spend_gate.uncapped(items):
                raise CostError(422, spend_gate.COST_BOUND_UNAVAILABLE, no.pop("message"), **no)
            fresh_estimate = spend_gate.plan_estimate(items)
            basis = int((approval.get("estimate") or {}).get("usd_milli") or 0)
            growth = int(spend_gate.spend_ledger.load_policy()["reapprove_growth_percent"])
            if basis > 0 and fresh_estimate["usd_milli"] * 100 > basis * (100 + growth):
                # 20% 는 다시 승인하는 문턱이지 지출의 허용 초과가 아니다 - 새 견적을 카드에 적고 사람이 다시 누른다
                await asyncio.to_thread(spend_gate.patch_approval, approval_id, estimate=fresh_estimate)
                await asyncio.to_thread(task_cost.mirror, task["id"], estimate=fresh_estimate)
                raise CostError(409, spend_gate.ESTIMATE_GREW, "The estimate grew since this cost request was made. Review the new estimate and approve again",
                                approval_id=approval_id, estimate=fresh_estimate)
            day = await asyncio.to_thread(spend_gate.spend_ledger.today_summary)
            milli = (spend_gate.spend_ledger.milli_ceil(amount) if amount is not None
                     else min(spend_gate.default_max_milli(approval), max(1, day["remaining_usd_milli"])))
            if milli <= 0:
                raise Invalid("The approved maximum must be more than zero")
            share = (share_result if share_result is not None else bool(task.get("share_result", True))) if run_request else None

            def write_intent(cur: dict[str, Any]) -> Optional[bool]:
                cur["start_intent"] = {"at": _now(), "approval_id": approval_id, **({"share_result": share} if run_request else {})}
                if run_request:
                    cur["share_result"] = bool(share)      # 공유 선택은 run 이 생기기 전에 굳는다 - 몸이 이 값을 그대로 쓴다
                return None

            task = await asyncio.to_thread(_patch, task["id"], write_intent)                       # ① Task 에 먼저
            intent = task["start_intent"]
            await asyncio.to_thread(spend_gate.patch_approval, approval_id, approved_usd_milli=milli)
        else:
            milli = int(approval.get("approved_usd_milli") or 0) or min(spend_gate.default_max_milli(approval), max(1, (await asyncio.to_thread(
                spend_gate.spend_ledger.today_summary))["remaining_usd_milli"]))
        if ledger["state"] == "never_reserved":
            milli = int((await asyncio.to_thread(spend_gate.read_approval, approval_id) or {}).get("approved_usd_milli") or milli)
            # ② 상한 검사와 예약 - 위의 만료 확인은 장부 잠금 밖의 값이라 기한도 같은 잠금 안에서 다시 잰다. 닫는 쪽(철회 · 거절 · 기한 닫힘)은 승인 파일을 닫기 전에 장부에 표지를 적으므로
            # 확인과 예약 사이에 닫힘이 이기면 여기서 거절된다(PR #158 리뷰 3회차 P0 와 같은 부류)
            got = await asyncio.to_thread(spend_gate.spend_ledger.approve_reserve, approval_id, milli, since=since,
                                          deadline=spend_gate.parse_stamp(approval.get("expires_at")))
            if not got.get("ok"):
                def close_intent(cur: dict[str, Any]) -> Optional[bool]:
                    if isinstance(cur.get("start_intent"), dict) and cur["start_intent"].get("approval_id") == approval_id:
                        cur.pop("start_intent")
                        return None
                    return False

                await asyncio.to_thread(_patch, task["id"], close_intent)
                if got.get("code") == "approval_expired":
                    waiting = await asyncio.to_thread(read_task, task["id"])
                    if waiting is not None:
                        await asyncio.to_thread(_expire_cost_wait, waiting)                                         # 의도를 닫았으니 승인을 만료로 닫고 Task 를 철회한다
                    raise Conflict("This approval expired. Ask for the task again")
                if got.get("code") == "approval_closed":
                    raise Conflict("This approval is not waiting")
                raise CostError(409, spend_gate.DAILY_CAP_REACHED, "Today's spend cap does not have room for this approval", approval_id=approval_id,
                                daily=spend_gate.daily_view())
        else:
            milli = int((await asyncio.to_thread(spend_gate.read_approval, approval_id) or {}).get("approved_usd_milli") or milli)
        await asyncio.to_thread(spend_gate.set_state, approval_id, "approved", approved_usd_milli=milli, by=decider)     # ③ 승인 파일
        await asyncio.to_thread(task_cost.mirror, task["id"], state="approved", approved_usd=spend_gate.spend_ledger.usd_of(milli))
        from backend import audit

        audit.record("spend_approved", "A paid task was approved", actor=audit.actor(proof), task_id=task["id"], decision="allowed", data_root=storage.root(),
                     detail={"approval_id": approval_id, "approved_usd_milli": milli})
        try:
            return await self._approve_locked(task["id"], comment, proof, intent.get("share_result") if run_request else None)
        except TaskError:
            # 몸이 거절했거나 시작이 거절됐다 - 되돌림(ⓐ release → ⓑ 승인 withdrawn → ⓒ 새 승인 → ⓓ 의도 닫기). 풀린 승인은 다시 쓰지 않는다
            await asyncio.to_thread(task_cost.rollback, task["id"], approval_id, task_cost.START_REFUSED)
            raise

    async def _replay(self, existing: dict[str, Any], task: dict[str, Any], conn: dict[str, Any]) -> dict[str, Any]:
        """같은 멱등 키의 재시도 — 지문이 같으면 원래 Task(run 을 더 만들지 않는다), 다르면 409. 그 사이 별칭이 다른 폴더로 풀리게
        됐으면(뿌리가 옮겨졌거나 빠졌다) Task 는 그대로 돌려주고 응답의 `note` 로만 알린다 — 저장하지 않고, 승인 · 시작은 같은 검사를
        다시 지나며 거절된다."""
        if existing.get("connection") != task["connection"] or existing.get("fingerprint") != task["fingerprint"]:
            raise Conflict("This request_id was already used for a different task on this connection. Use a new request_id")
        out = await asyncio.to_thread(self._refresh, existing)
        if existing.get("workspace_ref"):
            try:
                await asyncio.to_thread(check_workspace_binding, conn, existing)
            except TaskError:
                return {**out, "note": WORKSPACE_MOVED_NOTE}
        return out

    async def request_run(self, conn_id: Any, team_id: Any, body: Any, *, requester: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """personal 연결이 자기 초안 팀을 돌린다(D472) - `source.kind: run_request` 인 Task 다. 비서가 제 대화에서 먼저 묻고(`ConfirmationRequired`), 사람이 답했으면 곧바로
        시작한다(D763). 답이 없는 요청(분류에서 뺀 연결 · 채팅 엔진 · 비용 승인)은 `requested` / `pending` 으로 두고 사람이 Inbox 에서 승인해야 run 이 생긴다(`approve`). `_submit` 의 앞 절반과 같은 검사를 지난다 - 연결(personal · 팀 초안 능력 · 철회 안 됨) → 자기 초안인가
        → (바뀐 팀의 옛 요청을 닫고 대기가 가득 찼으면 여기서 429 - `_sweep_connection`) → 폴더 별칭 → 권한 상한 · `allow.agents` · 어댑터 권한(`check_scope`) → 팀 준비(`check_target`)
        → 폴더와 팀의 `policy.workspace` 맞춤(`check_workspace_policy` - 시작이 거절할 요청을 사람이 승인하는 순간에야 알지 않게, 400)
        → 쓰기 때 같은 잠금 아래에서 대기 상한을 다시 잰다(연결마다 3, 429). 같은 `request_id` 의 재시도는
        그 Task 를 돌려준다(요청 때의 팀 판이 지문에 들므로 그 사이 팀이 바뀌었으면 409 - 새 `request_id` 로 다시 청한다). 감사는 `task_created`(actor 는 연결).

        **채팅 엔진의 요청(D655)** 은 `requester`(엔진 스레드 · 에이전트)를 준다. 본문은 엔진 모듈이 고른 `{task, workspace, permission}` 이고(`parse_engine_run_request`),
        연결은 엔진 능력을 켠 연결이며(`_engine_requesting_connection`), 팀은 사람이 그 연결에 허락한 것(`allow.teams` - `check_scope`)이다. 그 뒤의 검사 · 비용 문 · 대기 상한 ·
        사람의 승인(브라우저 세션만)은 위와 한 벌이다. 엔진의 몸에는 멱등 키가 없어 같은 요청자의 같은 요청이 아직 기다리면 그 요청을 돌려주고(`_waiting_twin`), 엔진의 요청은
        연결마다 한 줄로 선다(짝 찾기와 쓰기 사이에 같은 요청이 끼지 않게)."""
        pa_cid: Any = None
        pa_overrides: Optional[dict[str, Optional[str]]] = None
        if requester is None and isinstance(body, dict) and valid_connection_id(conn_id):
            conn_preview = await asyncio.to_thread(get_connection, conn_id)
            if pa_confirmation.is_personal_assistant(conn_preview):
                pa_hc = body.get("human_confirmed")
                if pa_hc not in (None, True, False):
                    raise Invalid("human_confirmed must be true or false")
                pa_cid = body.get("confirmation_id")
                for key in ("agent", "model", "effort"):
                    raw_val = body.get(key)
                    if raw_val is not None and (not isinstance(raw_val, str) or not raw_val.strip() or len(raw_val) > 120):
                        raise Invalid(f"{key} must be a non-empty string")
                pa_overrides = {
                    "agent": body["agent"].strip() if isinstance(body.get("agent"), str) else None,
                    "model": body["model"].strip() if isinstance(body.get("model"), str) else None,
                    "effort": body["effort"].strip() if isinstance(body.get("effort"), str) else None,
                }
                body = {
                    k: v for k, v in body.items()
                    if k not in ("confirmation_id", "human_confirmed", "agent", "model", "effort")
                }
        if requester is None:
            draft = parse_run_request(conn_id, team_id, body)
            conn = await asyncio.to_thread(_requesting_connection, conn_id)
        else:
            draft = parse_engine_run_request(conn_id, team_id, body, requester)
            conn = await asyncio.to_thread(_engine_requesting_connection, conn_id)
        from backend import team_drafts

        draft["team_version"] = await asyncio.to_thread(team_drafts.current_version, team_id)    # 자기 초안이 아니면 None - 아래 `check_scope` 가 403 으로 거절한다
        if requester is not None and draft["team_version"] is None:
            raise NotFound("Team not found")          # 판을 못 읽는 팀은 승인이 붙을 판이 없다 - 승인할 수 없는 카드를 만들지 않는다
        draft["expires_at"] = _stamp_after(RUN_REQUEST_TTL)
        task = _new_task(conn, draft)
        async with self._lock_for(task["id"] if requester is None else f"engine-run-requests:{conn_id}"):
            if requester is not None:
                twin = await asyncio.to_thread(_waiting_twin, task)
                if twin is not None:
                    return twin
            existing = await asyncio.to_thread(read_task, task["id"])
            if existing is not None:
                existing = await asyncio.to_thread(expire_due, existing)
                return await self._replay(existing, task, conn)
            await asyncio.to_thread(_sweep_connection, conn_id)     # 바뀐 팀의 옛 요청을 닫고, 가득 찼으면 비싼 검사 전에 429
            task["workspace"] = await asyncio.to_thread(resolve_workspace, conn, task.get("workspace_ref"))
            await asyncio.to_thread(check_scope, conn, task)
            await asyncio.to_thread(check_target, task)
            await asyncio.to_thread(check_workspace_policy, task)     # 폴더와 팀 정책이 어긋나면 사람이 승인을 누르기 전에 에이전트가 거절을 읽는다
            if requester is None and pa_confirmation.is_personal_assistant(conn):
                exec_info = await asyncio.to_thread(pa_confirmation.resolve_task_execution, task)
                if pa_overrides:
                    mismatch = pa_confirmation.check_team_override_mismatch(
                        team_id,
                        exec_info,
                        agent=pa_overrides.get("agent"),
                        model=pa_overrides.get("model"),
                        effort=pa_overrides.get("effort"),
                    )
                    if mismatch:
                        raise Invalid(mismatch)
                pa_conf = await self._ask_first(
                    conn,
                    task,
                    tool="request_team_run",
                    args_for_hash={
                        "team_id": team_id,
                        "team_version": task.get("team_version"),      # 답은 그때의 팀에만 붙는다 - 그 뒤에 고친 팀은 다시 묻는다
                        "task": task["brief"]["task"],
                        "context": task["brief"]["context"],
                        "completion_criteria": task["brief"]["completion_criteria"],
                        "workspace": task.get("workspace_ref"),
                        "permission": task.get("permission"),
                    },
                    execution=exec_info,
                    confirmation_id=pa_cid,
                    request_id=task["request_id"],
                    question=await asyncio.to_thread(_question, task, exec_info),
                )
                if pa_conf is not None:
                    task["pa_confirmation"] = pa_conf
            await asyncio.to_thread(_record_initial_assignee, task, _history_actor(conn_id=conn["id"]))
            cost = await self._cost_gate(task)       # 쓰기 전에 같은 비용 판정 - 상한을 구할 수 없으면 거절, 있으면 비용 승인도 함께 둔다(응답은 D472 의 접수증 그대로)
            if cost is not None:
                task["cost"] = cost
            stored, created = await (self._insert_agreed(task) if pa_confirmation.answered(task.get("pa_confirmation"))
                                     else asyncio.to_thread(_insert_run_request, task))
            if not created:
                return await self._replay(stored, task, conn)
            detail: dict[str, Any] = {"source": RUN_REQUEST, "team_id": team_id, "team_version": str(stored.get("team_version") or "")[:12]}
            if isinstance(stored.get("pa_confirmation"), dict) and stored["pa_confirmation"].get("confirmation_id"):
                detail["confirmation_id"] = stored["pa_confirmation"]["confirmation_id"]
            engine = engine_requester(stored)
            if engine is not None:
                detail["requester"] = {key: engine.get(key) for key in ("kind", "agent", "thread")}
            _audit_task("task_created", stored, actor={"type": "connection", "id": conn["id"]}, detail=detail)
            if cost is None and pa_confirmation.answered(stored.get("pa_confirmation")):
                return await self._start_agreed(stored)
            return stored

    async def _insert_agreed(self, task: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """사람이 이미 허락한 Task 를 쓴다(D763). 하나씩 답한 일은 그 답이 한도다. 묻지 않고 시작하는 일은 끝난 것을 먼저 따라 적고 남은 수를 센다."""
        if not isinstance(task.get("cost"), dict):
            task[STARTS_NOW] = True
        if task["pa_confirmation"]["mode"] != pa_confirmation.DONT_ASK:
            return await asyncio.to_thread(_insert, task)

        def insert() -> tuple[dict[str, Any], bool]:
            self._refresh_unasked(task["connection"], team_run=is_run_request(task))
            return _insert_unasked(task)

        return await asyncio.to_thread(insert)

    def _refresh_unasked(self, connection: str, *, team_run: bool) -> None:
        """묻지 않고 벌여 둔 일을 세기 전에 - 이미 끝난 것이 자리를 쥐고 있지 않게 도는 것을 따라 적는다."""
        for other in list_tasks(connection=connection):
            if other.get("status") in LIVE and _is_unasked(other, team_run=team_run):
                self._refresh(other)

    def refuse_unasked_hand_over(self, root_id: str) -> None:
        """묻지 않고 넘길 자리가 없으면 제안을 쓰기 전에 429 다(스레드에서) - 쓰고 나서 막히면 적용하지 못한 제안이 남아 다음 인계를 막는다. 권위 있는 판정은
        `hand_off` 가 잠금 안에서 다시 한다. 넘기면 철회될 이 사슬의 기다리는 Task 는 세지 않는다."""
        chain = {task["id"]: task for task in _chain_tasks(root_id)}
        if root_id not in chain:
            return
        connection = chain[root_id]["connection"]
        self._refresh_unasked(connection, team_run=False)
        if sum(1 for other in list_tasks(connection=connection) if _is_unasked(other, team_run=False)
               and not (other["id"] in chain and _startable(other))) >= START_APPROVALS_PENDING_MAX:
            raise TooManyRequests(UNASKED_TASKS_FULL)

    async def start_answered(self, task_id: Any) -> dict[str, Any]:
        """시작을 기다리는 Task 하나를 곧바로 시작한다 - 게이트웨이가 서명한 요청이 "사람이 비서의 대화에서 이미 답했다"고 말한 것만이다(D763, `engine_forward`). 비용 승인을
        기다리는 Task 는 그대로 돌려준다."""
        def note(cur: dict[str, Any]) -> None:
            if not _pending(cur):
                raise Conflict("This task is not waiting for approval")
            cur["pa_confirmation"] = {"mode": "confirmed", "confirmed_at": _now()}
            if not isinstance(cur.get("cost"), dict):
                cur[STARTS_NOW] = True

        async with self._lock_for(task_id):
            task = await asyncio.to_thread(_patch, task_id, note)
            return task if isinstance(task.get("cost"), dict) else await self._start_agreed(task)

    async def _start_agreed(self, task: dict[str, Any]) -> dict[str, Any]:
        """사람이 비서의 대화에서 이미 허락한 Task 를 곧바로 시작한다(D763). 검사와 시작은 사람의 승인과 한 몸(`_approve_locked`)이라 그 사이의 철회 · 범위 · 조건 변경을 그대로
        잰다. 이 PC 가 바빠 거절된 시작은 받은 허락과 함께 자리를 기다린다(`_wait_for_room`). 그 밖의 거절은 Task 를 닫는다 - 까닭은 비서가 지금 답으로 읽고, Nabla 에는
        승인할 카드를 남기지 않는다. 호출자가 그 Task 의 잠금을 쥐고 있다."""
        try:
            return await self._approve_locked(task["id"], None, agreed=True)
        except Exception as exc:  # noqa: BLE001 - 뜻밖의 실패도 닫는다. 답은 이미 쓰였으니 그대로 두면 Inbox 에 카드만 남는다
            if _no_room(exc, task):
                return await self._wait_for_room(task["id"])
            await self._close_unstarted(task)
            raise

    async def _close_unstarted(self, task: dict[str, Any], detail: Optional[str] = None) -> None:
        """시작하지 못한 Task 를 까닭과 함께 닫는다. 검사 도중에 팀이 저장됐으면 어느 검사가 거절했든 까닭은 바뀐 팀이다. 이미 닫힌 것은 그대로다."""
        changed = is_run_request(task) and await asyncio.to_thread(team_changed_since, task)
        await asyncio.to_thread(_close_waiting, task["id"], *((REASON_TEAM_CHANGED, "task_request_stale") if changed else (REASON_NOT_STARTED, "task_start_refused", detail)))

    async def _wait_for_room(self, task_id: str) -> dict[str, Any]:
        """이미 허락받은 Task 를 이 PC 에 자리가 날 때까지 둔다 - 봇 대화의 지시(`chat_operate._drive`)와 같은 규칙이다. 승인은 받은 것으로 적어 Inbox 에 서지 않는다."""
        from backend import system_load

        def hold(cur: dict[str, Any]) -> None:
            if not _pending(cur):
                raise Conflict("This task is not waiting for approval")
            cur["approval"] = {"state": "approved", "by": cur["pa_confirmation"]["mode"], "at": _now(), "comment": None, "fingerprint": cur.get("fingerprint")}
            cur[ROOM] = {"until": _stamp_after(int(system_load.ROOM_WAIT_S))}
            cur.pop("start_error", None)
            cur.pop(STARTS_NOW, None)

        held = await asyncio.to_thread(_patch, task_id, hold)
        self._start_later(task_id, system_load.ROOM_WAIT_S)
        return held

    def _start_later(self, task_id: str, seconds: float) -> None:
        job = asyncio.get_running_loop().create_task(self._start_when_room(task_id, seconds))
        self._room_waits.add(job)
        job.add_done_callback(self._room_waits.discard)

    async def _start_when_room(self, task_id: str, seconds: float) -> None:
        """자리가 나면 시작한다. 검사는 처음과 한 벌(`_approve_locked`)이라 그 사이의 철회 · 범위 · 팀 변경을 그대로 잰다. 끝내 자리가 없거나 거절되면 닫는다 - 까닭은 비서가
        `get_updates` 에서 읽는다."""
        from backend import system_load

        until = time.monotonic() + seconds
        while True:
            await system_load.wait_for_room(until, lambda: False)
            async with self._lock_for(task_id):
                task = await asyncio.to_thread(read_task, task_id)
                if not waits_for_room(task):
                    return                          # 그 사이 사람이 거뒀다
                try:
                    await self._approve_locked(task_id, None, agreed=True)
                    return
                except Exception as exc:  # noqa: BLE001 - 아무도 기다리지 않는 일이라 어떤 실패도 Task 에 남겨야 읽힌다
                    if _no_room(exc, task) and time.monotonic() < until:
                        continue
                    if not isinstance(exc, TaskError):
                        _log.warning("a task that waited for room could not start (%s: %s)", type(exc).__name__, exc)
                    await self._close_unstarted(task, str(exc) if isinstance(exc, ModelEnded) else None)
                    return

    async def resume_room_waits(self) -> None:
        """기동 때 한 번(`main._lifespan`) - 앞 프로세스에서 자리를 기다리던 Task 를 남은 시간만큼 이어 기다린다. 시간이 지났으면 한 번 시작해 보고 닫는다. 답을 받고 시작하기
        전에 앞 프로세스가 끝난 Task(`STARTS_NOW`)는 닫는다 - 두면 이미 답한 일이 Nabla 의 승인 카드로 다시 선다. Nabla 에서 사람을 기다리던 Task(D763 앞의 요청 · 시작하지 못한
        인계)는 그대로 기다린다."""
        for task in await asyncio.to_thread(list_tasks):
            if waits_for_room(task):
                until = _parse_stamp(task[ROOM].get("until"))
                left = (until - _parse_stamp(_now())).total_seconds() if until else 0.0
                self._start_later(task["id"], max(0.0, left))
            elif _pending(task) and task.get(STARTS_NOW):
                async with self._lock_for(task["id"]):
                    await self._close_unstarted(task)

    async def _start(self, task: dict[str, Any], *, state: str, by: str, comment: Optional[str], conn: dict[str, Any],
                     proof: Optional[dict] = None, expected_version: Optional[str] = None,
                     share_result: Optional[bool] = None, sealed: Any = None) -> dict[str, Any]:
        """`conn` 은 직전의 `recheck_connection` 이 돌려준 연결이다 — 팀 Task 의 run 은 그 권한 상한으로 노드의 안 적은 권한을 채운다
        (`runs_api.start_run` 의 `max_permission`). `expected_version` 은 실행 요청(D472)만 준다 - 승인한 팀의 판이고, 시작하는 쪽이 run 이 쓸 팀 문서를 읽은 바로 그
        자리에서 다시 재서 다르면 run 을 만들지 않는다. `share_result` 는 사람이 승인 때 고른 결과 공유(실행 요청만)다. `sealed` 는 시작 승인의 팀이 준다 - 준비를 마친 평탄한
        그래프가 사람이 승인한 그대로인지 재는 함수이고(`task_conditions.runs_as_sealed`), 중첩 팀까지 덮는다."""
        from backend import task_threads

        if task_threads.on_engine(task):
            return await self._start_engine(task, state=state, by=by, comment=comment, proof=proof)
        origin = {"task_id": task["id"], "connection": task["connection"], "service": task.get("service") or "other"}
        query, token = await asyncio.to_thread(self._compose, task)
        assignee = task["assignee"]
        try:
            if "agent_id" in assignee:
                try:
                    run_id = await self.port.start_agent(agent_id=assignee["agent_id"], query=query,
                                                         workspace=task.get("workspace"), permission=task["permission"],
                                                         resume_token=token, origin=origin,
                                                         execution=task.get("execution"))
                except TypeError:
                    run_id = await self.port.start_agent(agent_id=assignee["agent_id"], query=query,
                                                         workspace=task.get("workspace"), permission=task["permission"],
                                                         resume_token=token, origin=origin)
            else:
                from backend import team_drafts

                # 값이 있을 때만 넘긴다 - `RunPort` 를 흉내 내는 구현(시험의 가짜)이 모르는 키워드로 깨지지 않게
                guard = {"expected_version": expected_version} if expected_version is not None else {}
                if sealed is not None:
                    guard["sealed"] = sealed
                run_id = await self.port.start_team(team_id=assignee["team_id"], query=query,
                                                    workspace=task.get("workspace"), permission=task["permission"],
                                                    origin=origin, max_permission=team_drafts.permission_limit(conn), **guard)
        except StartRefused as exc:
            await asyncio.to_thread(_patch, task["id"], lambda cur: cur.update(
                start_error={"at": _now(), "status": exc.status, "detail": str(exc)[:500]}))
            raise
        entry = {"run_id": run_id, "kind": "follow_up" if task.get("parent_task") else "initial",
                 "resumed": bool(token), "started_at": _now()}
        approval = {"state": state, "by": by, "at": _now(), "comment": comment, "fingerprint": task["fingerprint"]}
        if by == "human":
            approval.update(proof=(proof or {}).get("proof"), session=(proof or {}).get("session"))

        def record(cur: dict[str, Any]) -> None:
            if not _startable(cur):
                # run 을 띄우는 동안 닫힌 요청에 승인을 덮어쓰지 않는다. 아래 `except` 가 방금 띄운 run 을 멈춘다.
                raise Conflict(RUN_REQUEST_CLOSED if is_run_request(cur) else "This task was closed while it was starting")
            cur["approval"] = approval
            cur["runs"] = [*(cur.get("runs") or []), entry]
            cur["status"] = "running"
            cur["result"] = dict(_EMPTY_RESULT)
            cur.pop("start_error", None)
            cur.pop(ROOM, None)
            cur.pop(STARTS_NOW, None)
            if share_result is not None and is_run_request(cur):
                cur["share_result"] = bool(share_result)

        try:
            result = await asyncio.to_thread(_patch, task["id"], record)
            from backend import audit

            who = audit.actor(proof) if proof else {"type": "system", "id": by}
            _audit_task("task_auto_started" if state == "auto" else "task_approved", result, actor=who,
                        summary=f"Task {state}: {by}", run_id=run_id, decision="allowed")
            _audit_task("task_started", result, actor=who, run_id=run_id)
            return result
        except BaseException:
            # 승인을 적지 못했다 — 승인 기록 없는 run 을 남기지 않는다
            try:
                self.port.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            raise

    async def _start_engine(self, task: dict[str, Any], *, state: str, by: str, comment: Optional[str],
                            proof: Optional[dict] = None) -> dict[str, Any]:
        """엔진 스레드에서의 시작(D651 3단계 - 설계 §5.3) - 첫 Task 는 새 스레드, 후속은 그 가족의 스레드의 다음 메시지다(`task_threads.start`). 자리는 요청 때 정해졌고
        조용히 바뀌지 않는다: 엔진이 닿지 않거나 거절하면 Nabla 의 실행기로 넘기지 않고 시작 거절(`start_error` - 503 "The chat engine isn't running…")이다. 같은 Task 의
        시작을 다시 부르면 같은 걸음을 다시 보낸다(엔진의 영수증 - 앞 시도가 시간 초과로 끝났어도 run 은 하나다). 승인 · 줄은 run 이 선 뒤에 적고, 적지 못하면 그
        스레드를 멈춘다(`_start` 와 같은 규칙).

        엔진을 부르는 동안만 Task 에 시작 중 표지(`task_threads.STARTING`)를 둔다 - 그동안만 그 Task 자신의 첫 걸음이 비용 문을 지난다(`engine_threads.grant`). 표지는 이
        프로세스의 살아 있는 시도에 묶여(`task_threads.begin_start` · `live_start`) 백엔드가 그 사이 죽으면 다시 뜬 뒤 아무것도 허락하지 않고, 기동이 그것을 결과를 모르는
        시작 거절로 고친다(`reconcile_engine_starts`). 시간 초과 ·
        엔진 실패로 결과를 모르면 `start_error.uncertain` 이다: 엔진이 이미 첫 차례를 시작했을 수 있고(연결의 알림이 그렇게 말한다), 그 Task 가 시작하지 않은 채 닫히면
        남은 일을 거둔다(`_abandon_engine`). 그 뒤에 늦게 온 첫 차례는 비용 문이 거절한다 - 그 뒤의 다시 승인은 같은 걸음을 다시 보내 그 거절된 run 을 따르므로 Task 는
        실패로 끝나고 재시도(D627)가 같은 스레드에 지시를 다시 보낸다."""
        from backend import task_threads

        # 표지는 이 프로세스의 살아 있는 시도에 묶인다(`task_threads.live_start`) - 어떻게 끝나든(죽지 않는 한) 여기서 내린다. 죽으면 다음 기동이 고친다
        marker = task_threads.begin_start()
        try:
            return await self._start_engine_attempt(task, marker, state=state, by=by, comment=comment, proof=proof)
        finally:
            task_threads.end_start(marker)

    async def _start_engine_attempt(self, task: dict[str, Any], marker: dict[str, Any], *, state: str, by: str, comment: Optional[str],
                                    proof: Optional[dict] = None) -> dict[str, Any]:
        from backend import task_threads
        from backend.chat_engine import EngineError

        def mark(cur: dict[str, Any]) -> None:
            if not _pending(cur):
                raise Conflict("This task is not waiting for approval")
            cur[task_threads.STARTING] = marker

        await asyncio.to_thread(_patch, task["id"], mark)
        try:
            started = await asyncio.to_thread(task_threads.start, task)
        except EngineError as exc:
            refused = StartRefused(exc.status, " ".join(part for part in (exc.message, exc.hint) if part)[:500])
            # 시간 초과 · 엔진 실패는 엔진이 그 걸음을 받았는지 모른다(닿지 않음 · 거절은 받지 않았다)
            uncertain = exc.status >= 500 and exc.code != "engine_unreachable"

            def failed(cur: dict[str, Any]) -> None:
                cur.pop(task_threads.STARTING, None)
                cur["start_error"] = {"at": _now(), "status": refused.status, "detail": str(refused), **({"uncertain": True} if uncertain else {})}

            await asyncio.to_thread(_patch, task["id"], failed)
            raise refused from None
        except BaseException:
            try:
                await asyncio.to_thread(_patch, task["id"], _unmark_start)
            except Exception:  # noqa: BLE001 - 표지 걷기의 실패가 처음의 오류를 가리지 않는다
                pass
            raise
        entry = {**started, "kind": "follow_up" if task.get("parent_task") else "initial", "resumed": False, "started_at": _now()}
        approval = {"state": state, "by": by, "at": _now(), "comment": comment, "fingerprint": task["fingerprint"]}
        if by == "human":
            approval.update(proof=(proof or {}).get("proof"), session=(proof or {}).get("session"))

        def record(cur: dict[str, Any]) -> None:
            if not _pending(cur):
                raise Conflict("This task was closed while it was starting")     # 아래 `except` 가 방금 연 스레드의 일을 멈춘다
            cur["approval"] = approval
            cur["runs"] = [*(cur.get("runs") or []), entry]
            cur["status"] = "running"
            cur["result"] = dict(_EMPTY_RESULT)
            cur.pop("start_error", None)
            cur.pop(task_threads.STARTING, None)
            cur.pop(STARTS_NOW, None)

        try:
            result = await asyncio.to_thread(_patch, task["id"], record)
        except BaseException:
            try:
                await asyncio.to_thread(task_threads.stop, task, entry)
            except Exception:  # noqa: BLE001 - 멈춤의 실패가 처음의 거절을 가리지 않는다
                pass
            try:
                await asyncio.to_thread(_patch, task["id"], _unmark_start)
            except Exception:  # noqa: BLE001
                pass
            if not (task.get("runner") or {}).get("thread_id"):
                await asyncio.to_thread(task_threads.close, entry, "task_closed")    # 그 Task 만의 스레드다 - 멈춤의 걸음이 다시 연 기록을 닫는다
            raise
        from backend import audit

        who = audit.actor(proof) if proof else {"type": "system", "id": by}
        detail = {"runner": task_threads.ENGINE, "thread_id": entry["engine"]["thread_id"]}
        _audit_task("task_auto_started" if state == "auto" else "task_approved", result, actor=who, summary=f"Task {state}: {by}",
                    decision="allowed", detail=detail)
        _audit_task("task_started", result, actor=who, detail=detail)
        return result

    def _compose(self, task: dict[str, Any]) -> tuple[str, Optional[str]]:
        """run 의 질의와 재개 열쇠(스레드에서). 첫 Task 는 지시 그대로, 후속은 재개 열쇠 또는 이전 결과를 실은 본문."""
        parent_id = task.get("parent_task")
        if not parent_id:
            return compose_brief(task["brief"]), None
        message = str(task["brief"].get("task") or "")
        parent = read_task(parent_id)
        runs = (parent or {}).get("runs") or []
        last = runs[-1].get("run_id") if runs and isinstance(runs[-1], dict) else None
        previous = storage.get_run(last) if isinstance(last, str) and storage.valid_run_id(last) else None
        token = resume_token_for(task, previous)
        if token:
            return compose_resumed(message), token
        return compose_follow_up(parent, previous, message), None

    # 사람의 결정
    async def approve(self, task_id: Any, body: Any = None, *, proof: Optional[dict] = None,
                      check: Optional[Callable[[], Awaitable[None]]] = None) -> dict[str, Any]:
        """`check` 는 보드 쓰기의 CAS(D609) - 그 Task 의 잠금을 쥔 뒤 다른 무엇보다 먼저 부른다(사람이 본 줄과 지금 줄이 다르면 거기서 멈춘다)."""
        comment, share_result = _approval_body(body)
        if task_path(task_id) is None:
            raise NotFound("Task not found")
        chain_root = await asyncio.to_thread(root_task_id, task_id)
        async with self._chain_lock_for(chain_root), self._lock_for(task_id):
            if check is not None:
                await check()
            return await self._approve_locked(task_id, comment, proof, share_result)

    async def _refuse_changed_conditions(self, task: dict[str, Any]) -> None:
        """시작 승인이 붙은 조건이 요청 뒤에 바뀌었으면 그 요청을 닫고 거절한다(D551) - 사람이 본 것과 다른 것을 돌리지 않는다. 실행 요청은 팀 판을 따로 잰다."""
        from backend import task_conditions

        if task.get("start_approval") is True and await asyncio.to_thread(task_conditions.changed, task):
            await asyncio.to_thread(close_run_request, task["id"], REASON_CONDITIONS_CHANGED)
            raise Conflict(START_CONDITIONS_CHANGED)

    async def _approve_locked(self, task_id: str, comment: Optional[str], proof: Optional[dict] = None,
                              share_result: Optional[bool] = None, *, agreed: bool = False) -> dict[str, Any]:
        """사람의 승인 몸 — 호출자가 그 Task 의 잠금(`_lock_for`)을 쥐고 있다(asyncio.Lock 은 재진입하지 않는다). 보고에서의 위임도
        같은 잠금 안에서 이것을 부른다 — 사람의 누름이 승인이고 검사는 하나도 줄지 않는다.

        `agreed` 는 사람이 비서의 대화에서 이미 답한 Task 다(D763 - `_start_agreed` · 인계만 준다, 라우트는 주지 않는다). 브라우저 세션을 묻지 않는 것만 다르다.

        **실행 요청(D472)은 여기서 네 가지가 더해진다.** (1) 승인은 브라우저 세션만이다 - 승인 정책이 Off 여도 전역 토큰 · tailnet 신원은 못 한다(라우트가 먼저
        `needs: "session"` 으로 거절하고, 서비스를 직접 부르는 길도 같은 규칙으로 막는다 - `session_required`. personal 연결의 에이전트가 직접 쓴 초안 팀을 맡는 Task 도 같다).
        (2) 만료가 지났으면 닫고 거절한다. (3) 요청 때의 팀 판이 지금과 다르면 요청을
        닫고 거절한다(`team_changed`) - 승인은 그 판에만 붙는다. (4) run 을 만드는 자리(`runs_api.start_run`)가 같은 판을 마지막으로 한 번 더 잰다(`expected_version`)."""
        task = await asyncio.to_thread(read_task, task_id)
        if task is None:
            raise NotFound("Task not found")
        run_request = is_run_request(task)
        conn = await asyncio.to_thread(get_connection, task.get("connection"))
        only_session = await asyncio.to_thread(session_required, conn, task)
        by = "human"
        if agreed and pa_confirmation.answered(task.get("pa_confirmation")):
            by, proof = task["pa_confirmation"]["mode"], {"by": "connection", "id": task["connection"]}
        elif only_session and (proof or {}).get("by") != "session":
            raise Forbidden(only_session)
        if share_result is not None and not run_request:
            raise Invalid("share_result applies to team run requests only")
        if not _startable(task):
            raise Conflict("This task is not waiting for approval")
        if COST_DOOR is not None and isinstance(task.get("cost"), dict) and task["cost"].get("approval_id"):
            # 비용 승인의 문은 하나다(Nebula N1 design §6.4 의 8) - 이 몸을 부르는 어느 길(사람의 승인 · 보고 위임의 재시도)도 비용 승인이 눌리기 전에는 시작하지 못한다. 비용 승인 길은
            # 승인을 먼저 적은 뒤에 이 몸을 부르므로 막히지 않는다
            held = await asyncio.to_thread(spend_gate.read_approval, task["cost"]["approval_id"])
            if held is None or held.get("state") != "approved":
                raise Conflict("This task uses a paid API and is waiting for a cost approval. Approve the cost in Inbox")
        if run_request:
            task = await asyncio.to_thread(expire_due, task)
            if not _startable(task):      # 방금 다른 쪽이 닫았다 - 닫은 이유를 말한다
                closed = (task.get("approval") or {}).get("reason")
                raise Conflict({REASON_EXPIRED: RUN_REQUEST_EXPIRED, REASON_TEAM_CHANGED: RUN_REQUEST_TEAM_CHANGED}.get(
                    closed, "This task is not waiting for approval"))
            if await asyncio.to_thread(team_changed_since, task):
                await asyncio.to_thread(close_run_request, task_id, REASON_TEAM_CHANGED)
                raise Conflict(RUN_REQUEST_TEAM_CHANGED)
        elif task.get("start_approval") is True:
            task = await asyncio.to_thread(expire_due, task)          # 결정 없이 기한이 지난 시작 승인(D551)은 승인 문에서도 닫힌다
            if not _startable(task):
                raise Conflict(START_APPROVAL_EXPIRED if (task.get("approval") or {}).get("reason") == REASON_EXPIRED
                               else "This task is not waiting for approval")
            await self._refuse_changed_conditions(task)
        if fingerprint_of(task) != task.get("fingerprint"):
            raise Conflict("This task changed after it was requested. Ask for a new task")
        if not _can_run(conn, task):
            raise Conflict("The connection for this task was revoked or removed, so it cannot be approved")
        await asyncio.to_thread(check_workspace_binding, conn, task)   # 별칭이 아직 같은 폴더를 가리키는가
        await asyncio.to_thread(check_scope, conn, task)       # 초안 팀 판정이 파일을 읽는다 — 루프 밖에서
        await asyncio.to_thread(check_target, task)
        await asyncio.to_thread(check_pick, task)              # 요청과 승인 사이에 카탈로그가 그 모델 · 강도를 뺐을 수 있다
        await asyncio.to_thread(check_engine_requester, conn, task)   # 채팅 엔진의 요청자가 아직 청할 수 있는가(D657)
        fresh = await asyncio.to_thread(recheck_connection, task)      # git 검사 동안의 철회 · 범위 변경 — 시작 직전에 한 번 더
        guard = {"expected_version": task.get("team_version"), "share_result": share_result} if run_request else {}
        if task.get("start_approval") is True and isinstance(task.get("team_version"), str):
            from backend import task_conditions

            guard = {"expected_version": task["team_version"], "sealed": lambda graph: task_conditions.runs_as_sealed(task, graph)}
        try:
            return await self._start(task, state="approved", by=by, comment=comment, conn=fresh, proof=proof, **guard)
        except StartRefused as exc:
            if guard.get("expected_version") and exc.status == 409 and str(exc) == RUN_REQUEST_TEAM_CHANGED:
                # 시작하는 자리가 본 팀 문서의 판이 승인한 판과 달랐다(승인 문의 확인과 시작 사이에 저장이 끼어들었다) - run 은 없고, 이 요청은 더 승인할 수 없으니 닫는다
                await asyncio.to_thread(close_run_request, task_id, REASON_TEAM_CHANGED)
            raise

    async def delegate_from_report(self, conn: dict[str, Any], draft: dict[str, Any], *, proof: Optional[dict] = None,
                                   auth: Optional[dict] = None) -> dict[str, Any]:
        """사람이 보고에서 누른 위임(hub08) — Task 를 만들고(그 누름이 승인이다) **한 동작으로** 시작한다. `conn` 은 그 보고를 보낸
        Personal 연결이고 `draft["source"]` 가 그 보고다. 범위 검사 · 팀의 full 노드 거절 · 폴더 해석 · 시작 직전의 연결 재확인은 MCP 로
        맡긴 Task 의 승인과 같은 함수를 그대로 지난다. 같은 요청(같은 `request_id` · 같은 지문)은 한 Task 다 — 다시 누르면 그 Task 를
        돌려주고, 앞의 누름이 시작을 거절당해 대기로 남았으면 같은 Task 로 시작을 다시 시도한다. 시작이 거절되면 Task 는 `requested` 로
        남고(`start_error`) 거절의 상태 코드가 그대로 나간다. 자동 수락 규칙은 이 길에 없다(사람이 눌렀다).

        **에이전트가 직접 쓴 초안 팀(D472)을 맡는 위임은 브라우저 세션만이다** - 승인 정책이 Off 여도 토큰 · tailnet 신원은 못 한다(`session_required`). 그렇지 않으면 personal
        연결의 에이전트가 팀을 쓰고 토큰으로 이 위임 길을 눌러 실행 요청의 사람 승인을 건너뛴다. Task 를 쓰기 전에 거절한다(대기 Task 를 남기지 않는다)."""
        if (proof or {}).get("by") != "session" and await asyncio.to_thread(agent_authored_team, conn, draft.get("assignee")):
            raise Forbidden(AGENT_TEAM_SESSION_ONLY)
        task = _new_task(conn, draft)
        async with self._chain_lock_for(task["id"]), self._lock_for(task["id"]):
            existing = await asyncio.to_thread(read_task, task["id"])
            if existing is not None:
                seen = await self._replay(existing, task, conn)
                if seen.get("status") == "requested" and (seen.get("approval") or {}).get("state") == "pending":
                    if isinstance(seen.get("cost"), dict) and seen["cost"].get("approval_id"):
                        held = await asyncio.to_thread(spend_gate.read_approval, seen["cost"]["approval_id"])
                        if held is None or held.get("state") != "approved":
                            return seen          # 비용 승인을 기다린다 - 다시 눌러도 시작하지 않는다
                    return await self._approve_locked(seen["id"], None, proof)
                return seen
            task["workspace"] = await asyncio.to_thread(resolve_workspace, conn, task.get("workspace_ref"))
            await asyncio.to_thread(check_scope, conn, task)
            await asyncio.to_thread(check_target, task)
            creator_actor = _history_actor(proof=proof, auth=auth)
            await asyncio.to_thread(_record_initial_assignee, task, creator_actor)
            if isinstance(task.get("manager"), dict):
                resolved_mgr = await asyncio.to_thread(resolve_manager, task["manager"], conn=conn)
                task["manager"] = resolved_mgr
                task["manager_version"] = 1
                _append_assignment_history(
                    task,
                    role="manager",
                    action="assigned",
                    prev=None,
                    nxt=resolved_mgr,
                    at=task["created_at"],
                    by=creator_actor,
                )
            await self._place(task)                 # 실행 자리(D651 3단계) - 사람의 누름이 그 자리에서의 시작이다
            cost = await self._cost_gate(task)
            if cost is not None:
                task["cost"] = cost
            stored, created = await asyncio.to_thread(_insert, task)
            if not created:
                return await self._replay(stored, task, conn)
            from backend import audit

            _audit_task("task_created", stored, actor=audit.actor(proof), detail={"source": source_of(stored)})
            if cost is not None:
                return stored                   # 사람의 누름은 실행의 승인이지만 종량이면 비용 승인을 따로 받는다 - 시작하지 않는다
            return await self._approve_locked(stored["id"], None, proof)

    async def submit_from_agent_session(self, body: Any, *, source: dict[str, Any], workspace: Optional[str] = None) -> dict[str, Any]:
        """Nabla 가 띄운 에이전트 세션이 다른 에이전트 · 팀에게 일을 제안한다 — 항상 사람의 시작 승인 대기(`start_approval: True`,
        브라우저 세션만 승인)로 Inbox 에 올라가며, 비용 문(`COST_DOOR`)과 조건 봉인(`task_conditions.seal`)을 그대로 지난다."""
        draft = parse_agent_session_task(body, source=source, workspace=workspace)
        conn = _agent_session_conn()
        task = _new_task(conn, draft)
        scope_id = str(source.get("scope_id") or source.get("run_id") or source.get("session_id") or "default")
        task["id"] = task_id_for(f"{AGENT_SESSION_CONNECTION}:{scope_id}", draft["request_id"])
        task["workspace"] = draft.get("workspace")
        async with self._chain_lock_for(task["id"]), self._lock_for(task["id"]):
            existing = await asyncio.to_thread(read_task, task["id"])
            if existing is not None:
                existing = await asyncio.to_thread(expire_due, existing)
                return await self._replay(existing, task, conn)
            await asyncio.to_thread(check_scope, conn, task)
            await asyncio.to_thread(check_target, task)
            await asyncio.to_thread(check_pick, task)
            await asyncio.to_thread(check_workspace_policy, task)
            await asyncio.to_thread(_room_for_start_approval, AGENT_SESSION_CONNECTION)
            await asyncio.to_thread(_record_initial_assignee, task, {"kind": "agent", "id": str(source.get("agent_id") or "agent")})
            await self._place(task)
            task["start_approval"] = True
            task["expires_at"] = _stamp_after(START_APPROVAL_TTL)
            from backend import task_conditions, team_drafts

            if isinstance((task.get("assignee") or {}).get("team_id"), str):
                task["team_version"] = await asyncio.to_thread(team_drafts.current_version, task["assignee"]["team_id"])
            task["start_conditions"] = await asyncio.to_thread(task_conditions.seal, task)
            cost = await self._cost_gate(task)
            if cost is not None:
                task["cost"] = cost
            stored, created = await asyncio.to_thread(_insert_start_approval, task)
            if not created:
                return await self._replay(stored, task, conn)
            _audit_task("task_created", stored,
                        actor={"type": "agent", "id": str(source.get("agent_id") or "agent")},
                        detail={"source": source_of(stored), "start_approval": True})
            return stored

    async def reject(self, task_id: Any, body: Any = None, *, check: Optional[Callable[[], Awaitable[None]]] = None) -> dict[str, Any]:
        """`check` 는 `approve` 와 같은 CAS(D609)다."""
        comment = _comment(body)
        if task_path(task_id) is None:
            raise NotFound("Task not found")
        async with self._lock_for(task_id):
            if check is not None:
                await check()

            def decide(cur: dict[str, Any]) -> None:
                if cur.get("status") != "requested" or (cur.get("approval") or {}).get("state") != "pending":
                    raise Conflict("This task is not waiting for approval")
                cur["approval"] = {"state": "rejected", "by": "human", "at": _now(), "comment": comment,
                                   "fingerprint": cur.get("fingerprint")}
                cur["status"] = "rejected"

            result = await asyncio.to_thread(_patch, task_id, decide)
            _audit_task("task_rejected", result, decision="denied")
            await asyncio.to_thread(_close_cost, result, "denied", "rejected")
            await asyncio.to_thread(_abandon_engine, result, "rejected")     # 결과를 모르는 엔진 시작이 남긴 일을 거둔다(D651 3단계)
            return result

    # 후속 · 정지
    async def follow_up(self, task_id: Any, body: Any, *, check: Optional[Callable[[], Awaitable[None]]] = None) -> dict[str, Any]:
        """`check` 는 보드 쓰기의 CAS(D609)다 - 다른 무엇보다 먼저 잰다. 후속은 부모의 잠금을 쥐지 않는다(자식을 만드는 `_submit` 이 자식의 잠금을 잡으므로
        부모 잠금을 쥐면 엇갈린 두 후속이 서로를 기다린다 - Codex D609 1차 1). 같은 줄의 CAS 쓰기끼리의 차례는 라우트의 CAS 잠금(`tasks_api`)이 정한다."""
        if check is not None:
            await check()
        pa_cid: Any = None
        pa_fu_overrides: Optional[dict[str, Optional[str]]] = None
        is_pa_fu = False
        if isinstance(body, dict) and valid_connection_id(body.get("connection")):
            conn_preview = await asyncio.to_thread(get_connection, body.get("connection"))
            # personal 연결은 이 길을 부르지 못한다(`delegate` 는 그 종류의 능력이 아니다) - 그 보고의 후속은 언제나 사람이 직접 시킨 것이라 묻지 않는다(D763)
            is_pa_fu = (conn_preview or {}).get("kind") != "personal" and pa_confirmation.is_personal_assistant(conn_preview)
            if is_pa_fu:
                pa_hc = body.get("human_confirmed")
                if pa_hc not in (None, True, False):
                    raise Invalid("human_confirmed must be true or false")
                pa_cid = body.get("confirmation_id")
                for key in ("agent", "model", "effort"):
                    raw_val = body.get(key)
                    if raw_val is not None and (not isinstance(raw_val, str) or not raw_val.strip() or len(raw_val) > 120):
                        raise Invalid(f"{key} must be a non-empty string")
                pa_fu_overrides = {
                    "agent": body["agent"].strip() if isinstance(body.get("agent"), str) else None,
                    "model": body["model"].strip() if isinstance(body.get("model"), str) else None,
                    "effort": body["effort"].strip() if isinstance(body.get("effort"), str) else None,
                }
                body = {
                    k: v for k, v in body.items()
                    if k not in ("confirmation_id", "human_confirmed", "agent", "model", "effort")
                }
        if not isinstance(body, dict) or set(body) - {"connection", "request_id", "message"}:
            raise Invalid("A follow-up holds connection, request_id and message")
        conn_id = body.get("connection")
        request_id = body.get("request_id")
        if not valid_connection_id(conn_id):
            raise Invalid("connection must be a connection ID")
        if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            raise Invalid("request_id must be 1-128 letters, digits, underscores or hyphens")
        message = _text(body.get("message"), MESSAGE_CHARS, what="message")
        parent = await self.get(task_id, connection=conn_id)     # 남의 연결의 Task 는 404 — 다시 적기 전에 가른다
        if is_run_request(parent):
            # 승인은 한 번의 run 에 한 번만 쓰이므로(D472) 실행 요청은 후속으로 이을 수 없다. 새 run 은 새 요청으로 청한다
            raise Forbidden("A team run request cannot be continued with a follow-up — a person approves each run. Ask for a new run instead")
        conn = await asyncio.to_thread(_live_connection, conn_id, parent)
        if research_connection.is_research(conn):
            raise Forbidden(research_connection.NO_FOLLOW_UP)    # 후속은 새 지시를 같은 팀에 더 얹는다 — 연구 연결은 새 스캔을 시작한다(D422)
        if await asyncio.to_thread(agent_authored_team, conn, parent.get("assignee")):
            # 보고에서 위임한 Task 라도 그 팀을 에이전트가 직접 썼고 그 뒤 고쳤을 수 있다 - 후속은 사람 승인 없이 지금 판으로 바로 시작하므로 막는다(D472)
            raise Forbidden(AGENT_TEAM_NO_FOLLOW_UP)
        if parent.get("status") not in TERMINAL:
            raise Conflict("Follow-ups need a finished task — this one has not finished a run")
        if parent.get("handed_off_to"):
            # 넘긴 Task 의 후속은 옛 담당의 일을 같은 사슬에 다시 세운다 - 새 담당의 자식과 함께 시작 승인이 둘 기다린다(D741 · 감사 B04)
            raise Conflict(HANDED_OFF_NO_FOLLOW_UP)
        draft = {"connection": conn_id, "request_id": request_id, "assignee": parent["assignee"],
                 "brief": {"task": message, "context": "", "completion_criteria": []},
                 "workspace_ref": parent.get("workspace_ref"), "parent_workspace": parent.get("workspace"),
                 "permission": parent["permission"], "origin": parent.get("origin"), "parent_task": parent["id"],
                 "route": parent.get("route"), "execution": parent.get("execution")}
        source = source_of(parent)
        if source["kind"] != "chat":                       # 보고에서 온 Task 의 후속은 같은 보고에서 온 것이다(chat 이면 칸을 비워 지문이 그대로다)
            draft["source"] = source
        from backend import task_threads

        runner = task_threads.inherited(parent)            # 후속은 부모의 자리를 잇는다(D651 3단계) - 엔진이면 같은 스레드의 다음 메시지다
        if runner is not None:
            draft["runner"] = runner
        if is_pa_fu:
            draft["_pa_tool"] = "follow_up_task"
            draft["_pa_confirmation_id"] = pa_cid
            draft["_pa_hash_args"] = {"task_id": parent["id"], "message": message}
            if pa_cid in (None, ""):
                draft["_pa_parent"] = parent
            if pa_fu_overrides:
                draft["_pa_followup_overrides"] = pa_fu_overrides
        return await self._submit(conn, draft)

    async def hand_off(self, task_id: Any, body: Any, *, check: Optional[Callable[[], Awaitable[None]]] = None,
                       proof: Optional[dict] = None, auth: Optional[dict] = None,
                       handoff_id: Optional[str] = None, answer: Optional[dict] = None) -> dict[str, Any]:
        """담당 인계(D609 패키지 2 둘째 조각) - 이 Task 의 일을 다른 에이전트에게 넘긴다. 담당을 제자리에서 바꾸지 않는다 - 원 Task 의 연결 · 폴더 · 권한 ·
        지시를 그대로 실은 **새 자식 Task** 를 만들고 그 시작은 다른 위임처럼 PC 주인의 시작 승인을 기다린다(D472 · D551, 여기서 run 0). 비서가 제 대화에서 물어 사람이
        답했으면(`answer`, D763) 곧바로 시작하고, 시작이 거절되면 일이 사라지지 않게 자식이 Nabla 에서 기다린다. 원 Task 가 시작
        승인을 기다리던 중이면 철회한다(같은 일이 두 담당에게 남지 않게). 도는 중이면 409 - 먼저 멈춘다. 새 에이전트는 그 연결의 범위(`check_scope`) 안이어야
        하고 실행 요청(D472, 승인은 그 팀 한 번에 붙는다) · 연구 연결(D422) · 같은 에이전트는 거절한다. 멱등 키는 (원 Task, 새 에이전트)에서 나온다 -
        다시 보내면 같은 자식이다. 자식 생성 · 원 Task 철회 · root Task `assignment_history` 기록은 단일 잠금 트랜잭션으로 커밋하며 중간 실패 시 원복한다."""
        if task_path(task_id) is None:
            raise NotFound("Task not found")
        root_id = await asyncio.to_thread(root_task_id, task_id)
        async with self._chain_lock_for(root_id):
            if check is not None:
                await check()
            return await self._hand_off_locked(task_id, root_id, body, _history_actor(proof=proof, auth=auth), handoff_id=handoff_id, answer=answer)

    async def _hand_off_locked(self, task_id: str, root_id: str, body: Any, handoff_actor: dict[str, str], *,
                               handoff_id: Optional[str] = None, answer: Optional[dict] = None) -> dict[str, Any]:
        if not isinstance(body, dict) or set(body) != {"assignee"}:
            raise Invalid("A handoff holds assignee")
        target = body["assignee"]
        if (not isinstance(target, dict) or set(target) != {"kind", "id"} or target.get("kind") != "agent"
                or not isinstance(target.get("id"), str) or not target["id"]):
            raise Invalid('assignee must be {"kind": "agent", "id": <agent ID>}')
        agent_id = target["id"]
        parent = await self.get(task_id)
        if is_run_request(parent):
            raise Forbidden("A team run request cannot be handed to an agent. Ask for a new run instead")
        if (parent.get("assignee") or {}).get("agent_id") == agent_id:
            raise Conflict("This agent already has this task")
        if parent.get("status") in LIVE:
            raise Conflict("This task is running. Stop it before handing it to another agent")
        request_id = HANDOFF_REQUEST_PREFIX + hashlib.sha256(f"{parent['id']}\n{agent_id}".encode("utf-8")).hexdigest()[:32]
        child_id = task_id_for(parent["connection"], request_id)
        is_replay = parent.get("handed_off_to") == child_id
        if parent.get("handed_off_to") and not is_replay:
            raise Conflict(ALREADY_HANDED_OFF)
        if not is_replay and parent.get("status") not in TERMINAL and not _pending(parent):
            raise Conflict("This task can no longer be handed off")
        conn = await asyncio.to_thread(_live_connection, parent.get("connection"), parent)
        if research_connection.is_research(conn):
            raise Forbidden(research_connection.NO_FOLLOW_UP)
        draft = {"connection": parent["connection"], "request_id": request_id, "assignee": {"agent_id": agent_id},
                 "brief": dict(parent.get("brief") or {}), "workspace_ref": parent.get("workspace_ref"),
                 "parent_workspace": parent.get("workspace"), "permission": parent["permission"],
                 "origin": parent.get("origin"), "parent_task": parent["id"]}
        source = source_of(parent)
        if source["kind"] != "chat":
            draft["source"] = source
        child_draft = _new_task(conn, draft)
        prev_assignee = await asyncio.to_thread(_assignee_ref, parent)
        next_assignee = await asyncio.to_thread(_assignee_ref, child_draft)

        async with self._lock_for(child_draft["id"]):
            existing_child = await asyncio.to_thread(read_task, child_draft["id"])
            gated, agreed = START_APPROVAL, pa_confirmation.answered(answer)
            unasked = agreed and (answer or {}).get("mode") == pa_confirmation.DONT_ASK
            if agreed:
                child_draft["pa_confirmation"] = dict(answer or {})
            if unasked and existing_child is None:
                await asyncio.to_thread(self._refresh_unasked, child_draft["connection"], team_run=False)
            cost: Optional[dict[str, Any]] = None
            if existing_child is None:
                child_draft["workspace"] = await asyncio.to_thread(resolve_workspace, conn, child_draft.get("workspace_ref"))
                if draft.get("parent_workspace") is not None and child_draft["workspace"] != draft["parent_workspace"]:
                    raise Conflict("The folder of the original task changed in this connection — start a new task")
                await asyncio.to_thread(check_scope, conn, child_draft)
                await asyncio.to_thread(check_target, child_draft)
                await asyncio.to_thread(check_pick, child_draft)
                await self._place(child_draft)
                if gated:
                    child_draft["start_approval"] = True
                    child_draft["expires_at"] = _stamp_after(START_APPROVAL_TTL)
                    from backend import task_conditions

                    child_draft["start_conditions"] = await asyncio.to_thread(task_conditions.seal, child_draft)
                cost = await self._cost_gate(child_draft)
                if cost is not None:
                    child_draft["cost"] = cost

            def commit_atomic() -> tuple[dict[str, Any], dict[str, Any], bool, bool]:
                c_path = task_path(child_draft["id"])
                p_path = task_path(parent["id"])
                r_path = task_path(root_id)
                if c_path is None or p_path is None or r_path is None:
                    raise Invalid("Invalid task ID")
                with _lock():
                    cur_parent = _read_obj(p_path)
                    cur_root = cur_parent if parent["id"] == root_id else _read_obj(r_path)
                    if cur_parent is None or cur_root is None:
                        raise NotFound("Task not found")
                    if cur_parent.get("status") in LIVE:
                        raise Conflict("This task is running. Stop it before handing it to another agent")
                    waiting = _startable(cur_parent)
                    replaying = cur_parent.get("handed_off_to") == child_id
                    if cur_parent.get("handed_off_to") and not replaying:
                        raise Conflict(ALREADY_HANDED_OFF)        # 잠금 밖에서 읽은 뒤 다른 인계가 먼저 끝났다
                    if not waiting and not replaying and cur_parent.get("status") not in TERMINAL:
                        raise Conflict("This task can no longer be handed off")
                    cur_child = _read_obj(c_path) if c_path.exists() else None
                    if c_path.exists() and cur_child is None:
                        raise Conflict("The saved task record is unreadable — fix or remove it in Nabla's data folder")
                    if cur_child is not None:
                        if cur_child.get("fingerprint") != child_draft.get("fingerprint"):
                            raise Conflict("This request_id was already used for a different task")
                        created_new = False
                        child_final = cur_child
                    else:
                        if gated and (unasked or not agreed):
                            pending_count = sum(
                                1 for other in list_tasks(connection=child_draft["connection"])
                                if (_is_unasked(other, team_run=False) if unasked else _is_waiting_start(other))
                                and not (waiting and other.get("id") == parent["id"])
                            )
                            if pending_count >= START_APPROVALS_PENDING_MAX:
                                raise TooManyRequests(UNASKED_TASKS_FULL if unasked else START_APPROVALS_FULL)
                        created_new = True
                        child_final = dict(child_draft)

                    now_stamp = _now()
                    same_doc = parent["id"] == root_id
                    next_root = dict(cur_root)
                    next_parent = next_root if same_doc else dict(cur_parent)
                    did_withdraw = False
                    parent_changed = False
                    root_changed = False

                    if waiting:
                        next_parent["approval"] = {"state": "withdrawn", "by": None, "at": now_stamp, "comment": None,
                                                   "fingerprint": next_parent.get("fingerprint")}
                        next_parent["status"] = "withdrawn"
                        next_parent.pop(ROOM, None)
                        next_parent["handed_off_to"] = child_final["id"]
                        next_parent["updated_at"] = now_stamp
                        did_withdraw = True
                        parent_changed = True
                        if same_doc:
                            root_changed = True
                    elif cur_parent.get("handed_off_to") != child_final["id"]:
                        # 끝난 Task 는 상태를 그대로 두되 넘긴 곳은 남긴다 - 없으면 사슬이 그 Task 를 지금 담당으로 다시 골라(같은 초의 뿌리 갱신 시각 ·
                        # 해시 id 동점) 두 번째 자식과 겹친 시작 승인을 만든다(D741 · 감사 B04). 같은 인계를 다시 보내면 옛 기록에도 이 칸이 채워진다
                        next_parent["handed_off_to"] = child_final["id"]
                        next_parent["updated_at"] = now_stamp
                        parent_changed = True
                        if same_doc:
                            root_changed = True

                    existing_history = next_root.get("assignment_history")
                    has_entry = isinstance(existing_history, list) and any(
                        isinstance(e, dict) and e.get("role") == "assignee" and e.get("task_id") == child_final["id"]
                        for e in existing_history
                    )
                    if not has_entry:
                        _append_assignment_history(
                            next_root,
                            role="assignee",
                            action="reassigned" if prev_assignee is not None else "assigned",
                            prev=prev_assignee,
                            nxt=next_assignee,
                            at=now_stamp,
                            by=handoff_actor,
                            task_id=child_final["id"],
                            handoff_id=handoff_id,
                        )
                        next_root["updated_at"] = now_stamp
                        root_changed = True

                    # 중간 쓰기 실패 시 모든 파일을 원래 상태로 복구한다
                    snap_child = c_path.read_bytes() if c_path.exists() else None
                    snap_parent = p_path.read_bytes() if p_path.exists() else None
                    snap_root = r_path.read_bytes() if r_path.exists() else None
                    try:
                        if created_new:
                            _write_task(child_final)
                        if parent_changed and not same_doc:
                            _write_task(next_parent)
                        if root_changed:
                            _write_task(next_root)
                    except BaseException:
                        if snap_root is not None:
                            atomic_io.write_text(r_path, snap_root.decode("utf-8"))
                        if not same_doc and snap_parent is not None:
                            atomic_io.write_text(p_path, snap_parent.decode("utf-8"))
                        if snap_child is None:
                            atomic_io.unlink(c_path, missing_ok=True)
                        else:
                            atomic_io.write_text(c_path, snap_child.decode("utf-8"))
                        raise
                    return child_final, next_parent, created_new, did_withdraw

            try:
                child, current_parent, created_new, did_withdraw = await asyncio.to_thread(commit_atomic)
            except Exception:
                if cost is not None:
                    await asyncio.to_thread(_close_cost, child_draft, "withdrawn", "handoff_failed")
                raise
            if created_new:
                audit_detail: dict[str, Any] = {"source": source_of(child)}
                if gated:
                    audit_detail["start_approval"] = True
                _audit_task("task_created", child, actor={"type": "connection", "id": conn["id"]}, detail=audit_detail)
            if did_withdraw:
                _audit_task("task.withdrawn", current_parent)      # 자식의 `task_created` 가 `parent_task_id` 로 인계를 잇는다
                await asyncio.to_thread(_close_cost, current_parent, "withdrawn", "withdrawn")
                await asyncio.to_thread(_abandon_engine, current_parent, "handed_off")
            if created_new and not gated and cost is None:
                fresh = await asyncio.to_thread(recheck_connection, child)
                child = await self._start(child, state="auto", by="connection", comment=None, conn=fresh)
            elif created_new and agreed and cost is None:
                try:
                    child = await self._approve_locked(child["id"], None, agreed=True)
                except TaskError as exc:
                    if _no_room(exc, child):
                        child = await self._wait_for_room(child["id"])
                    else:
                        child = await asyncio.to_thread(read_task, child["id"]) or child      # 일은 이미 넘어왔다 - 닫지 않고 까닭(`start_error`)과 함께 기다린다
            return {"task": child, "from": current_parent}

    def _task_is_live_readonly(self, task: dict[str, Any]) -> bool:
        """이 Task 에 현재 실행 중인 run 또는 엔진 스레드가 있는지 쓰기 없이 확인한다(자동 중단 금지)."""
        from backend import task_threads

        status = task.get("status")
        runs = task.get("runs") or []
        if status in LIVE:
            if not runs:
                return True
            last = runs[-1] if isinstance(runs[-1], dict) else {}
            if task_threads.is_engine_entry(last):
                seen = self.engine_view(last) if callable(getattr(self, "engine_view", None)) else None
                if isinstance(seen, dict) and not seen.get("live") and seen.get("status") in storage.DONE_RUN_STATUSES:
                    return False
                return True
            rid = last.get("run_id")
            if isinstance(rid, str) and storage.valid_run_id(rid):
                seen = self.port.view(rid)
                if isinstance(seen, dict) and not seen.get("live") and seen.get("status") in storage.DONE_RUN_STATUSES:
                    return False
            return True
        for entry in runs:
            if not isinstance(entry, dict):
                continue
            rid = entry.get("run_id")
            if isinstance(rid, str) and storage.valid_run_id(rid):
                seen = self.port.view(rid)
                if isinstance(seen, dict) and seen.get("live"):
                    return True
        return False

    async def set_manager(self, task_id: Any, body: Any, *, proof: Optional[dict] = None,
                          auth: Optional[dict] = None, handoff_id: Optional[str] = None) -> dict[str, Any]:
        """root Task 의 관리 책임자(`manager`)를 지정 · 변경 · 해제한다.

        - 기존 보드 `base_revision` 과 별도로 관리 책임 전용 CAS(`base_manager_revision`, 필수)를 사슬 잠금과 파일 잠금 안에서 검사한다.
        - 실행 중(`LIVE`)인 Task 사슬의 관리 책임 즉시 변경은 초기 정책상 409 로 거절하며 기존 실행을 절대 중단하지 않는다.
        - 최초 요청자(`requester`), 실행 대상(`assignee`), 과거 실행 기록(`runs[]` · `runs/` 파일)은 변경하지 않는다.
        - 변경 이력은 root Task 의 `assignment_history` 에 추가만 허용한다.
        """
        if not isinstance(body, dict) or "manager" not in body or set(body) - {"manager", "base_manager_revision", "reason"}:
            raise Invalid("A manager update holds manager, base_manager_revision and optional reason")
        spec = parse_manager_spec(body["manager"], allow_none=True)
        raw_rev = body.get("base_manager_revision")
        if not isinstance(raw_rev, str) or not _MANAGER_REVISION.fullmatch(raw_rev):
            raise Invalid("base_manager_revision is required and must be the manager_revision you read from the task board")
        base_rev = raw_rev
        reason = _text(body.get("reason"), MANAGER_REASON_CHARS, what="reason", required=False).strip() or None

        if task_path(task_id) is None:
            raise NotFound("Task not found")
        if await asyncio.to_thread(read_task, task_id) is None:
            raise NotFound("Task not found")
        root_id = await asyncio.to_thread(root_task_id, task_id)

        actor = _history_actor(proof=proof, auth=auth)
        prev_holder: list[Optional[dict[str, str]]] = []

        async with self._chain_lock_for(root_id), self._lock_for(root_id):
            root_doc = await asyncio.to_thread(read_task, root_id)
            if root_doc is None:
                raise NotFound("Task not found")
            root_conn = await asyncio.to_thread(get_connection, root_doc.get("connection"))
            resolved = await asyncio.to_thread(resolve_manager, spec, conn=root_conn)
            # 관리 책임 전용 CAS 먼저 확인(쓰기 없음)
            current_rev = manager_revision_of(root_doc)
            if current_rev != base_rev:
                raise StaleManagerRevision(current_rev)
            # 사슬에 실행 중인 Task 가 있으면 즉시 변경 거절(기존 실행 중단 금지, 파일 쓰기 없음)
            chain = await asyncio.to_thread(_chain_tasks, root_id)
            for member in chain:
                if await asyncio.to_thread(self._task_is_live_readonly, member):
                    raise Conflict(MANAGER_RUNNING)

            def apply(cur: dict[str, Any]) -> None:
                locked_rev = manager_revision_of(cur)
                if locked_rev != base_rev:
                    raise StaleManagerRevision(locked_rev)
                # 파일 잠금 안에서 사슬 전체 실행 상태를 다시 확인해 실행 시작과의 교차 프로세스 경합까지 차단한다
                for member in _chain_tasks(root_id):
                    if self._task_is_live_readonly(member):
                        raise Conflict(MANAGER_RUNNING)
                prev = manager_of(cur)
                prev_key = (prev["kind"], prev["id"]) if prev is not None else None
                next_key = (resolved["kind"], resolved["id"]) if resolved is not None else None
                if prev_key == next_key:
                    raise Conflict("This task already has no manager" if resolved is None else "This agent already manages this task")
                prev_holder.append(prev)
                if prev is None and resolved is not None:
                    action = "assigned"
                elif prev is not None and resolved is None:
                    action = "unassigned"
                else:
                    action = "reassigned"
                now_stamp = _now()
                cur["manager"] = dict(resolved) if resolved is not None else None
                cur["manager_version"] = manager_version_of(cur) + 1
                if prev is not None:
                    _revoke_participant_entries(cur, prev, at=now_stamp, reason="manager_transferred")
                _append_assignment_history(
                    cur,
                    role="manager",
                    action=action,
                    prev=prev,
                    nxt=resolved,
                    at=now_stamp,
                    by=actor,
                    reason=reason,
                    handoff_id=handoff_id,
                )

            updated = await asyncio.to_thread(_patch, root_id, apply)

        from backend import audit

        who = audit.actor(proof) if proof else {"type": "human", "id": actor["id"]}
        prev_mgr = prev_holder[-1] if prev_holder else None
        _audit_task(
            "task_manager_changed",
            updated,
            actor=who,
            summary="Task manager updated",
            decision="allowed",
            detail={
                "from": {"kind": prev_mgr["kind"], "id": prev_mgr["id"]} if prev_mgr else None,
                "to": {"kind": resolved["kind"], "id": resolved["id"]} if resolved else None,
                "manager_version": manager_version_of(updated),
            },
        )
        return {
            "ref": root_id,
            "task": updated,
            "manager": manager_of(updated),
            "previous_manager": prev_mgr,
            "manager_version": manager_version_of(updated),
            "manager_revision": manager_revision_of(updated),
            "assignment_history": assignment_history_of(updated),
        }

    async def retry(self, task_id: Any, *, proof: Optional[dict] = None, check: Optional[Callable[[], Awaitable[None]]] = None) -> dict[str, Any]:
        """사람의 재시도(TB5, D627) - 실패 · 멈춤으로 끝난 Task 의 마지막 run 을 체크포인트에서 이어(D19 의 재개 - 끝난 노드는 건너뛰고 루프는 이어서) 새 run 을
        **같은 Task** 의 `runs[]` 끝에 `kind: "retry"`(`retry_of` 는 이은 run)로 붙인다. 새 Task · 새 사슬 줄이 생기지 않고, 상태는 그 run 을 따라 다시 적힌다
        (`refresh_task`). 사람이 Runs 에서 그 run 을 재개하면 `origin` 을 잃어 Task 가 모르는 run 이 되던 틈(PRD §12)을 닫는다.

        브라우저 세션의 누름만 받는다(`proof.by == "session"`) - 그 누름이 이 run 의 승인이다. 토큰 · tailnet 신원 · 연결(MCP)은 못 한다 - 연결의 다시 돌리기는 사람의
        시작 승인을 다시 지나는 `follow_up` 이다. 연결의 지금 상태를 승인처럼 다시 잰다(철회 · 범위 · 대상 · 모델 고르기 · 시작 직전 재확인). 종량 대상(`cost` 가 있는
        Task)은 거절한다 - 이 Task 의 비용 승인은 첫 run 에 쓰였고 새 비용 승인을 여는 길은 시작 전 Task 만 받는다(아니어도 비용 문이 그 Task 범위로 재어 닫는다).
        `check` 는 보드 쓰기의 CAS(D609)다 - 그 Task 의 잠금을 쥔 뒤 먼저 부른다."""
        if (proof or {}).get("by") != "session":
            raise SessionOnly(RETRY_SESSION_ONLY)
        if task_path(task_id) is None:
            raise NotFound("Task not found")
        chain_root = await asyncio.to_thread(root_task_id, task_id)
        async with self._chain_lock_for(chain_root), self._lock_for(task_id):
            if check is not None:
                await check()
            task = await self.get(task_id)
            status = task.get("status")
            if status == "completed":
                raise Conflict(RETRY_COMPLETED)
            if status not in RETRYABLE:
                raise Conflict(RETRY_NOT_FINISHED)
            runs = task.get("runs") or []
            last = runs[-1].get("run_id") if runs and isinstance(runs[-1], dict) else None
            from backend import task_threads

            engine_entry = runs[-1] if runs and task_threads.is_engine_entry(runs[-1]) else None
            if engine_entry is None and not storage.valid_run_id(last):
                raise Conflict(RETRY_NO_RUN)
            if isinstance(task.get("cost"), dict):
                raise Conflict(RETRY_PAID)
            conn = await asyncio.to_thread(get_connection, task.get("connection"))
            if not _can_run(conn, task):
                raise Conflict("The connection for this task was revoked or removed, so it cannot be retried")
            await asyncio.to_thread(check_scope, conn, task)       # 그 사이 연결의 범위가 좁아졌으면 그 판정으로 거절한다
            await asyncio.to_thread(check_target, task)
            await asyncio.to_thread(check_pick, task)
            await asyncio.to_thread(recheck_connection, task)      # git 검사 동안의 철회 · 범위 변경 - 시작 직전에 한 번 더
            if engine_entry is not None:
                return await self._retry_engine(task, engine_entry, proof)
            origin = {"task_id": task["id"], "connection": task["connection"], "service": task.get("service") or "other"}
            resume = getattr(self.port, "resume", None)
            if resume is None:
                raise StartRefused(503, "Nabla's run service is not ready")
            run_id = await resume(run_id=last, origin=origin)
            entry = {"run_id": run_id, "kind": "retry", "retry_of": last, "resumed": True, "started_at": _now(), "by": "human"}

            def record(cur: dict[str, Any]) -> None:
                cur_runs = cur.get("runs") or []
                if cur.get("status") not in RETRYABLE or not cur_runs or not isinstance(cur_runs[-1], dict) or cur_runs[-1].get("run_id") != last:
                    raise Conflict("This task changed while it was being retried")     # 아래 `except` 가 방금 띄운 run 을 멈춘다
                cur["runs"] = [*cur_runs, entry]
                cur["status"] = "running"
                cur["result"] = dict(_EMPTY_RESULT)

            try:
                result = await asyncio.to_thread(_patch, task["id"], record)
            except BaseException:
                # 재시도를 적지 못했다 - Task 가 모르는 run 을 남기지 않는다
                try:
                    self.port.stop(run_id)
                except Exception:  # noqa: BLE001
                    pass
                raise
            from backend import audit

            _audit_task("task_retried", result, actor=audit.actor(proof), run_id=run_id, decision="allowed",
                        summary="Task retried by a person", detail={"retry_of": last})
            return result

    async def _retry_engine(self, task: dict[str, Any], entry: dict[str, Any], proof: Optional[dict]) -> dict[str, Any]:
        """엔진 스레드의 재시도(D651 3단계 - 설계 §5.3) - 마지막 지시를 같은 스레드에 다시 보낸다(`mode: queue`, 기록의 낱말 `retry`). 호출자는 그 Task 의 잠금을 쥐었다.

        Task 를 **먼저** 도는 상태로 적고 새 줄을 단 뒤에 보낸다 - 엔진의 비용 문은 그 걸음을 이 Task 의 허락(`engine_threads.grant` - 승인돼 도는 Task 만)으로 재므로,
        끝난 Task 로 보내면 그 차례가 거절된다. 엔진이 받지 않았거나(거절) 결과를 모르면(닿지 않음 · 시간 초과) 줄을 걷고 앞 상태로 되돌린 뒤 시작 거절이다 - 시도마다
        새 걸음(`retry_attempts`)이라 되돌린 시도가 엔진에 남았어도 다음 시도가 그 영수증에 걸리지 않는다."""
        from backend import audit, task_threads
        from backend.chat_engine import EngineError

        attempt = int(task.get("retry_attempts") or 0) + 1
        thread_id = entry["engine"]["thread_id"]
        retry_of = entry["engine"].get("run_id")
        pending = {"engine": {"thread_id": thread_id, "message_id": None, "run_id": None}, "kind": "retry", "retry_of": retry_of,
                   "resumed": True, "started_at": _now(), "by": "human"}
        before = {"status": task.get("status"), "result": task.get("result")}

        def begin(cur: dict[str, Any]) -> None:
            cur_runs = cur.get("runs") or []
            if cur.get("status") not in RETRYABLE or not cur_runs or task_threads.entry_key(cur_runs[-1]) != task_threads.entry_key(entry):
                raise Conflict("This task changed while it was being retried")
            cur["runs"] = [*cur_runs, pending]
            cur["status"] = "running"
            cur["result"] = dict(_EMPTY_RESULT)
            cur["retry_attempts"] = attempt

        def ours(cur: dict[str, Any]) -> bool:
            cur_runs = cur.get("runs") or []
            return bool(cur_runs) and task_threads.entry_key(cur_runs[-1]) == task_threads.entry_key(pending)

        await asyncio.to_thread(_patch, task["id"], begin)
        try:
            sent = await asyncio.to_thread(task_threads.retry, task, thread_id, attempt=attempt)
        except EngineError as exc:
            def undo(cur: dict[str, Any]) -> Optional[bool]:
                if not ours(cur):
                    return False
                cur["runs"] = (cur.get("runs") or [])[:-1]
                cur["status"], cur["result"] = before["status"], before["result"]
                return None

            await asyncio.to_thread(_patch, task["id"], undo)
            raise StartRefused(exc.status, " ".join(part for part in (exc.message, exc.hint) if part)[:500]) from None

        def fill(cur: dict[str, Any]) -> Optional[bool]:
            if not ours(cur):
                return False
            cur["runs"][-1]["engine"] = dict(sent["engine"])
            return None

        result = await asyncio.to_thread(_patch, task["id"], fill)
        _audit_task("task_retried", result, actor=audit.actor(proof), decision="allowed", summary="Task retried by a person",
                    detail={"retry_of": retry_of, "runner": task_threads.ENGINE, "thread_id": thread_id})
        return result

    async def _stop_engine(self, task: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
        """엔진 스레드의 멈춤(D651 3단계 - 설계 §4.9) - 엔진의 Stop 단추와 같다(`interrupt {stop: true}` - 도는 차례 · 대기열 · 위임한 일). 그 줄에 멈춤을 적어 둔다 - 줄 선
        run 은 붙잡혀 돌지 않으므로 그 Task 는 도는 run 이 끝나면 멈춘 것이다(`task_threads.seen`). 엔진이 닿지 않으면 멈춤을 걸지 못했다고 말한다."""
        from backend import task_threads
        from backend.chat_engine import EngineError

        try:
            await asyncio.to_thread(task_threads.stop, task, entry)
        except EngineError as exc:
            raise StartRefused(exc.status, " ".join(part for part in (exc.message, exc.hint) if part)[:500]) from None
        key = task_threads.entry_key(entry)

        def mark(cur: dict[str, Any]) -> Optional[bool]:
            cur_runs = cur.get("runs") or []
            if not cur_runs or task_threads.entry_key(cur_runs[-1]) != key:
                return False
            cur_runs[-1]["stop_requested_at"] = _now()
            return None

        done = await asyncio.to_thread(_patch, task["id"], mark)
        return {"task": done, "action": "stop_requested"}

    async def stop(self, task_id: Any, *, connection: Any = None) -> dict[str, Any]:
        """승인 전이면 철회(`withdrawn`), 도는 중이면 기존 run 정지 경로. 끝난 · 거절된 · 철회된 Task 는 그대로(`action: none`).
        `connection` 을 주면 그 연결의 Task 만(`get` 과 같다). 정지는 이벤트 루프 스레드에서 건다(러너의 Event · Task 를 건드린다)."""
        if task_path(task_id) is None:
            raise NotFound("Task not found")
        if connection is not None and research_connection.is_research(await asyncio.to_thread(get_connection, connection)):
            raise Forbidden(research_connection.NO_STOP)         # 연구 연결은 run 을 멈추지 못한다 — 사람이 Nabla 에서 멈춘다(D422)
        async with self._lock_for(task_id):
            task = await self.get(task_id, connection=connection)
            if _startable(task):
                changed = []

                def withdraw(cur: dict[str, Any]):
                    if cur.get("status") != "requested":
                        return False
                    cur["approval"] = {"state": "withdrawn", "by": None, "at": _now(), "comment": None,
                                       "fingerprint": cur.get("fingerprint")}
                    cur["status"] = "withdrawn"
                    cur.pop(ROOM, None)
                    changed.append(True)

                done = await asyncio.to_thread(_patch, task_id, withdraw)
                if changed:
                    _audit_task("task.withdrawn", done)
                if done.get("status") == "withdrawn":
                    await asyncio.to_thread(_close_cost, done, "withdrawn", "withdrawn")      # 비용 승인도 닫는다 - 예약이 있으면 먼저 푼다
                    if changed:
                        await asyncio.to_thread(_abandon_engine, done, "withdrawn")      # 결과를 모르는 엔진 시작이 남긴 일을 거둔다(D651 3단계)
                return {"task": done, "action": "withdrawn" if done.get("status") == "withdrawn" else "none"}
            runs = task.get("runs") or []
            if task.get("status") in LIVE and runs and isinstance(runs[-1], dict):
                from backend import task_threads

                if task_threads.is_engine_entry(runs[-1]):
                    return await self._stop_engine(task, runs[-1])
                if self.port.stop(str(runs[-1].get("run_id"))):
                    return {"task": task, "action": "stop_requested"}
            return {"task": task, "action": "none"}
