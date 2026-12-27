"""채팅 엔진(D648)의 팀 실행 요청(계약 4.6, D655) — 엔진의 에이전트가 사람이 엔진 연결에 허락한 팀의 실행을 청하고, 그 요청과 run 을 읽고 멈춘다.

라우트는 `backend/chat_engine_api.py`(엔진의 문 · 호출마다의 감사 줄)이고 이 모듈은 FastAPI 를 모른다. 요청은 D472 의 실행 요청 Task 그대로다(`tasks.TaskService.request_run` -
`source.kind: run_request` 에 요청자 칸 `requester`). Inbox 에 승인 카드로 서고 사람이 브라우저 세션으로 승인해야만 run 이 생긴다 - 이 모듈은 run 을 시작하지 않는다. 승인된 run 은
Nabla 의 보통 시작 문(`app.state.run_admission`)과 Task 의 비용 문(`tasks.COST_DOOR`)을 지난다(D320 그대로 - 엔진 턴의 D649 는 팀에 걸리지 않는다).

- **보이는 팀.** 사람이 엔진 연결에 허락한 팀(`allow.teams` - `nabla connections` · 연결 저장 `PUT /api/connections/{id}`)뿐이다. 허락 밖이거나 없는 팀 · 다른 길에서 온
  요청과 run 은 404 다(있는지도 말하지 않는다).
- **호출자.** 계약 4.4 의 `agentId`(특화 에이전트 id 또는 `basic:<instance>` - `chat_engine._caller_agent`)와 엔진 스레드다. 요청은 그 둘을 요청자로 적고, 읽기 · 멈춤은 같은 에이전트가
  낸 요청 · run 에만 닿는다(다른 에이전트의 것은 404). 거절된 특화 에이전트(꺼짐 · 격리 …)는 403 이다.
- **권한.** 청한 권한(plan · research · edits, 없으면 plan)은 그 에이전트의 상한, 엔진 연결의 상한(`allow.max_permission`), 팀 정책의 권한(`policy.permission` 이 plan · research ·
  edits 면 그 이하)을 넘지 못한다. `full` 은 어떤 연결로도 안 된다(D200). 노드가 적은 권한 · `full` 노드 · 폴더 정책(`policy.workspace`)은 D472 의 검사가 잰다(`tasks.check_scope` ·
  `check_target` · `check_workspace_policy`).
- **폴더.** 엔진은 절대 경로를 보낸다 - 엔진 연결의 작업 폴더 뿌리(`allow.workspace_roots`) 안이면 그 별칭(`<뿌리 이름>/<상대 경로>`)으로 바꿔 Task 에 싣고, 밖이면 403 이다.
- **상태 낱말.** run 은 불변식 6 의 어휘(`ok · failed · timeout · parse_error · stopped`)에 도는 중(`running`)을 더한 것만 쓴다. run 의 끝(`completed` · `aborted_budget` ·
  `verification_failed`)은 `ok` · `failed` 로 접고 까닭은 `problems` 에 싣는다(D108 처럼 이름을 늘리지 않고 곁에 얹는다). 결과(`output`)와 까닭의 글은 사람이 승인 때 공유를
  끄지 않았을 때만이고(결과는 8000자까지), 끈 run 의 `problems` 는 가렸다는 한 줄뿐이다 - 에이전트는 끝 낱말로 실패만 안다(D657).
- **사람의 허락(D656).** 엔진에 보일 팀과 상한은 사람이 Agent Hub › Agent Teams · `nabla engine teams` 로 정한다(`access_view` · `set_allowed` · `set_limits` - 주인 라우트
  `/api/engine/teams*` · `/api/engine/team-limits`). 새 저장소 없이 엔진 연결 문서의 `allow` 칸을 고치고, 쓰기는 연결 저장의 길 그대로다(`tasks.edit_connection` →
  `tasks.put_connection`) - 그래서 이 길로는 `full` · 드라이브 뿌리 · 능력 켜기처럼 연결 저장이 받지 않는 것을 받을 수 없다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import chat_engine, permissions, safepath, storage, swarm, swarm_view, tasks
from backend.chat_engine import EngineError
from backend.textcut import cut_at_token

APPROVE_IN = "Nabla Inbox"                        # 계약 4.6 - 승인할 자리
OUTPUT_CHARS = 8000                               # 계약 4.6 - 최종 답의 상한
PROBLEM_CHARS = 500
PROBLEMS_MAX = 10
PERMISSIONS = ("plan", "research", "edits", "full")
REQUEST_WORDS = ("pending_approval", "approved", "rejected", "expired")
RUN_WORDS = ("running", "ok", "failed", "timeout", "parse_error", "stopped")      # 불변식 6 의 노드 어휘 + 도는 중
_REQUEST_KEYS = frozenset({"threadId", "agentId", "instanceId", "query", "workspace", "permission", "threadTitle"})
THREAD_TITLE_CHARS = 200                          # 요청에 싣는 엔진 스레드의 제목(D657) - Inbox 카드의 한 줄, 다듬은 뒤 이 글자 수까지
_CALLER_KEYS = frozenset({"threadId", "agentId", "instanceId"})
_RUNS_LIST_KEYS = frozenset({"threadId", "agentId", "instanceId", "limit"})
RUNS_LIST_MAX = 30
# run 의 끝(`storage.DONE_RUN_STATUSES`) → 계약의 낱말. 그 밖의 끝은 실패다(`tasks.derive` 와 같은 접기)
_RUN_WORD = {"completed": "ok", "stopped": "stopped", "failed": "failed", "aborted_budget": "failed", "verification_failed": "failed"}
# 러너의 노드 상태(`TeamRunner.node_states`) → 낱말. 아직 돌지 않은 노드(idle · queued)와 건너뛴 노드는 싣지 않는다
_LIVE_NODE_WORD = {"running": "running", "waiting": "running", "done": "ok", "stopped": "stopped"}
# 사람이 아닌 까닭으로 닫힌 요청(`approval.reason`) - 엔진의 에이전트가 읽고 다음에 할 일을 아는 문장
_CLOSED = {
    tasks.REASON_EXPIRED: "Nobody approved this run request within 24 hours, so it closed. Ask again if the run is still needed.",
    tasks.REASON_TEAM_CHANGED: "The team changed after this run was requested, so the request closed. Ask again to run the new version.",
    tasks.REASON_CONDITIONS_CHANGED: "The settings changed after this run was requested, so the request closed. Ask again.",
    tasks.REASON_NOT_STARTED: "Nabla could not start this run, so the request closed. Ask again once the problem is fixed.",
}
_TASK_CODES = {400: "invalid_request", 403: "forbidden", 404: "not_found", 409: "conflict", 429: "rate_limited"}
# D472 의 폴더 정책 문장은 초안을 고쳐 저장하라고 말한다 - 엔진의 에이전트는 초안을 짓지 않으므로 엔진에 맞는 문장으로 바꾼다(검사는 그대로 `check_workspace_policy`)
_ENGINE_WORDING = {
    tasks.RUN_REQUEST_WORKSPACE_NOT_USED: ("workspace_not_used", "This team runs without a workspace. Ask again with workspace null."),
    tasks.RUN_REQUEST_WORKSPACE_NEEDED: ("workspace_required", "This team needs a workspace. Ask again with a folder inside one that "
                                                               "the owner enabled for the chat engine."),
}
NO_TEAM = "Nabla has no team with this id for the chat engine"
NO_REQUEST = "Nabla has no run request with this id for this agent"
NO_RUN = "Nabla has no run with this id for this agent"
# 사람이 승인 때 결과 공유를 끈 run 의 `problems` 한 줄 - 답과 오류 글을 모두 대신한다
NOT_SHARED = "The person who approved this run chose not to share its output or its errors with the agent."


def _invalid(message: str) -> EngineError:
    return EngineError(400, "invalid_request", message)


def _clip(text: Any, limit: int = PROBLEM_CHARS) -> str:
    return cut_at_token(" ".join(str(text).split()), limit)[0]


def engine_error(exc: Exception) -> EngineError:
    """Task 판정의 거절 → 계약 4 의 오류. 비용 문의 거절은 그 낱말(`cost_bound_unavailable` …)과 고치는 법을 싣는다. 문장은 영어이고 값을 되비추지 않는다(`tasks` 의 규칙)."""
    if isinstance(exc, tasks.CostError):
        fix = exc.payload.get("fix")
        return EngineError(exc.status, exc.code, str(exc), fix if isinstance(fix, str) and fix else None)
    status = int(getattr(exc, "status", 400) or 400)
    text = str(exc) or "The run request failed"
    if text in _ENGINE_WORDING:
        code, message = _ENGINE_WORDING[text]
        return EngineError(status, code, message)
    return EngineError(status, _TASK_CODES.get(status, "invalid_request"), text)


# ── 호출자(계약 4.4 의 `agentId`) ─────────────────────────────────────────────
@dataclass(frozen=True)
class Caller:
    """엔진에서 부른 쪽 - `who` 는 계약 4.4 의 호출자(Nabla 에이전트 id 또는 `basic:<instance>`), `item` 은 특화 에이전트면 그 목록 줄이다."""
    who: str
    thread: str
    instance: Optional[str]
    item: Any = None

    @property
    def name(self) -> str:
        """화면 · 문장에 쓰는 이름 - 특화 에이전트는 목록의 이름(Nabla 의 에이전트 이름), 기본 에이전트는 그 provider instance 의 제품 이름(`claudeAgent` → Claude,
        모르는 instance 는 그 id - `chat_engine.basic_name`, D657). Inbox 의 카드가 이 이름을 그대로 읽는다(`requester.agent_name`)."""
        if self.item is not None:
            return str(self.item.summary.get("name") or self.who)
        return chat_engine.basic_name(self.instance) or self.who


def caller(source: Any, keys: frozenset = _CALLER_KEYS) -> Caller:
    """본문 · 질의의 `threadId` · `agentId`(+ 옛 꼴의 `instanceId`) → 호출자. 둘 다 있어야 한다(400). 모르는 칸은 400 이다(`keys` 밖)."""
    source = chat_engine._object(source)
    if set(source) - keys:
        raise _invalid("This request holds " + ", ".join(sorted(keys)))
    thread = chat_engine._required_thread(source)
    if not isinstance(source.get("agentId"), str) or not source["agentId"]:
        raise _invalid("agentId must name the calling agent (a specialized agent id or basic:<instanceId>)")
    item, who, instance = chat_engine._caller_agent(source)
    return Caller(who=who, thread=thread, instance=instance, item=item)


# ── 팀 목록(GET /teams) ─────────────────────────────────────────────────
def allowed_teams(conn: dict[str, Any]) -> list[str]:
    """사람이 엔진 연결에 허락한 팀 id - 연결 문서의 `allow.teams` 순서 그대로. 손으로 고친 파일의 칸이 목록이 아니면(수 · 글 · 객체) 하나도 없다(닫힌 쪽)."""
    allow = conn.get("allow") if isinstance(conn.get("allow"), dict) else {}
    teams = allow.get("teams")
    return [team for team in teams if isinstance(team, str)] if isinstance(teams, list) else []


def _team_doc(team_id: Any) -> Optional[dict[str, Any]]:
    try:
        doc = storage.get_structure(team_id) if isinstance(team_id, str) else None
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _node_row(node: dict[str, Any]) -> dict[str, Any]:
    """팀 노드 하나의 모양 - 역할 지시 · 사람 노드의 글은 싣지 않는다(`team_drafts._shape` 와 같은 원칙). `agents` 는 그 노드를 돌 수 있는 에이전트(자리 + 풀)이고
    `permission` 은 노드가 적은 권한(안 적었으면 null - run 이 시작될 때 연결의 상한으로 채워진다)이다."""
    role = node.get("role") if isinstance(node.get("role"), dict) else {}
    agents = [a for a in (node.get("agent_ref"), *(node.get("pool") if isinstance(node.get("pool"), list) else [])) if isinstance(a, str) and a]
    given = node.get("permission")
    return {"id": node.get("id"), "kind": node.get("kind", "agent"), "role": role.get("title") if isinstance(role.get("title"), str) else None,
            "agents": list(dict.fromkeys(agents)), "permission": given if given in permissions.LEVELS else None}


def list_teams(conn: dict[str, Any]) -> dict[str, Any]:
    """계약 4.6 `GET /teams` - `{teams: [{id, name, description, agents, nodes}]}`. 허락됐어도 파일이 없거나 못 읽는 팀은 건너뛴다."""
    from backend import team_drafts

    out = []
    for team_id in allowed_teams(conn):
        doc = _team_doc(team_id)
        if doc is None:
            continue
        meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
        graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
        out.append({"id": team_id, "name": chat_engine._text(meta.get("name"), 120) or team_id,
                    "description": chat_engine._text(meta.get("description"), 300), "agents": team_drafts._agents_of(doc),
                    "nodes": [_node_row(node) for node in graph.get("nodes") or [] if isinstance(node, dict)]})
    return {"teams": out}


# ── 요청(POST /teams/{teamId}/run-requests) ─────────────────────────────────
def _permission(value: Any, who: Caller, conn: dict[str, Any], doc: dict[str, Any]) -> str:
    """청한 권한 → run 권한. 없으면 plan(D472 와 같다). `full` · 에이전트 상한 · 엔진 연결의 상한 · 팀 정책의 권한을 넘으면 403 이고 고치는 법을 말한다."""
    if value is None:
        value = "plan"
    if value not in PERMISSIONS:
        raise _invalid("permission must be plan, research, edits or full")
    if value == "full":
        raise EngineError(403, "permission_not_allowed", "Nabla never runs a team with full access for a chat agent",
                          "Ask for plan, research or edits")
    wanted = permissions.breadth(value)
    ceiling = getattr(who.item, "ceiling", None) if who.item is not None else None
    if ceiling in permissions.LEVELS and wanted > permissions.breadth(ceiling):
        raise EngineError(403, "permission_above_ceiling", f"{who.name} may ask for team runs with at most {ceiling} permission",
                          f"Ask for {ceiling} or less")
    limit = tasks.connection_limit(conn)
    if limit is None or wanted > permissions.breadth(limit):
        shown = limit or "plan"
        raise EngineError(403, "permission_above_connection", f"The chat engine connection allows team runs with at most {shown} permission",
                          f"Ask for {shown} or less, or ask the owner to allow more for the chat engine connection in Nabla")
    policy = (doc.get("policy") if isinstance(doc.get("policy"), dict) else {}).get("permission")
    if policy in tasks.ENGINE_PERMISSIONS and wanted > permissions.breadth(policy):
        raise EngineError(403, "permission_above_team", f"This team is set to run with {policy} permission", f"Ask for {policy} or less")
    return value


def workspace_ref(conn: dict[str, Any], raw: Any) -> Optional[str]:
    """엔진이 보낸 절대 경로 → 엔진 연결의 작업 폴더 별칭(`<뿌리 이름>` · `<뿌리 이름>/<상대 경로>`). null 이면 None(스크래치 폴더). 뿌리 밖이면 403 - 뿌리가 겹치면 가장 깊은
    뿌리다. 경로는 풀어서(링크 포함) 잰다 - 별칭이 다시 풀리는 자리(`tasks.resolve_workspace`)와 같은 판정(`safepath.inside`)이다."""
    if raw is None:
        return None
    if (not isinstance(raw, str) or not raw.strip() or len(raw) > tasks.ROOT_CHARS or any(ord(c) < 32 for c in raw)
            or safepath.network_path(raw)):
        raise _invalid("workspace must be an absolute folder path on this computer, or null")
    path = Path(raw)
    if not path.is_absolute():
        raise _invalid("workspace must be an absolute folder path on this computer, or null")
    try:
        target = path.resolve()
    except (OSError, RuntimeError, ValueError):
        raise _invalid("workspace must be an absolute folder path on this computer, or null") from None
    allow = conn.get("allow") if isinstance(conn.get("allow"), dict) else {}
    best: Optional[tuple[int, str, Path]] = None
    for root in allow.get("workspace_roots") or []:
        if not isinstance(root, dict) or not isinstance(root.get("name"), str) or not isinstance(root.get("path"), str):
            continue
        try:
            base = Path(root["path"]).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if safepath.inside(base, target) and (best is None or len(base.parts) > best[0]):
            best = (len(base.parts), root["name"], base)
    if best is None:
        raise EngineError(403, "workspace_not_allowed", "This folder is not inside a folder the owner enabled for the chat engine",
                          "Ask without a workspace, or ask the owner to add a workspace root to the chat engine connection in Nabla")
    _, name, base = best
    rel = target.relative_to(base).as_posix()
    try:
        return tasks.parse_workspace_ref(name if rel in ("", ".") else f"{name}/{rel}")
    except tasks.TaskError:
        raise _invalid("Nabla cannot name this folder for the team run (a folder name ends with a dot or a space, or it is nested too deep)") from None


def _thread_title(value: Any) -> Optional[str]:
    """엔진 스레드의 제목(`threadTitle`, D657) - 글 또는 null. 앞뒤 공백을 걷고 빈 글은 null 이다. 다듬은 뒤 `THREAD_TITLE_CHARS` 를 넘거나 글이 아니면 400 이다."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid("threadTitle must be the thread's title or null")
    title = value.strip()
    if len(title) > THREAD_TITLE_CHARS:
        raise _invalid(f"threadTitle is longer than {THREAD_TITLE_CHARS} characters")
    return title or None


def parse_request(conn: dict[str, Any], team_id: Any, body: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """계약 4.6 의 요청 몸 `{threadId, agentId, query, workspace, permission, threadTitle?}` → (`tasks.TaskService.request_run` 의 몸 `{task, workspace, permission}`, 요청자 칸).
    차례: 몸의 꼴 · 호출자(400 · 403) → 허락된 팀인가(404) → 지시(400) → 권한(403) → 폴더(400 · 403). 스레드에서 부른다(로스터 · 팀 · 폴더를 읽는다).
    스레드의 제목은 요청자 칸(`thread_title`)에 실려 Inbox 의 카드가 스레드 id 대신 보인다 - 지문(같은 요청의 판정)에는 들지 않는다."""
    body = chat_engine._object(body)
    who = caller(body, _REQUEST_KEYS)
    title = _thread_title(body.get("threadTitle"))
    doc = _team_doc(team_id) if team_id in allowed_teams(conn) else None
    if doc is None:
        raise EngineError(404, "not_found", NO_TEAM)
    query = body.get("query")
    if not isinstance(query, str) or not query.strip():
        raise _invalid("query must say what the team should do")
    if len(query) > tasks.TASK_CHARS:
        raise _invalid(f"query is longer than {tasks.TASK_CHARS:,} characters")
    permission = _permission(body.get("permission"), who, conn, doc)
    ref = workspace_ref(conn, body.get("workspace"))
    requester = {"kind": tasks.ENGINE_REQUESTER, "agent": who.who, "agent_name": chat_engine._text(who.name, 120) or who.who,
                 "thread": who.thread, "instance": who.instance, "thread_title": title}
    return {"task": query, "workspace": ref, "permission": permission}, requester


REQUESTER_GONE = "The chat agent that asked for this run is gone from Nabla, so the request can't be approved. Reject it instead."


def approval_problem(conn: dict[str, Any], task: dict[str, Any]) -> Optional[str]:
    """사람이 엔진의 실행 요청을 승인하기 직전에 요청을 낸 에이전트를 다시 잰다(D657) - 승인할 수 없으면 사람에게 보일 영어 문장, 되면 None. 엔진의 요청이 아니면 None 이다.

    요청 때와 같은 판정이다: 그 에이전트가 아직 있고 거절이 없는가(`chat_engine._caller_agent` - 꺼짐 · 격리 · 기반 …, 요청 때의 instance 그대로인가), 청한 권한이 그
    에이전트의 상한 · 엔진 연결의 상한 · 팀 정책 안인가(`_permission`). 연결의 상한 · 허락 목록은 `tasks.check_scope` 가, 팀의 판은 `tasks.team_changed_since` 가 이미
    잰다 - 여기서 새로 막히는 것은 에이전트 쪽(Use in chat 을 껐다 · 지웠다 · 상한을 낮췄다)이다. 기본 에이전트(`basic:<instance>`)는 잴 에이전트가 없다."""
    requester = tasks.engine_requester(task)
    if requester is None:
        return None
    instance = requester.get("instance") if isinstance(requester.get("instance"), str) else None
    name = chat_engine._text(requester.get("agent_name"), 120) or str(requester.get("agent"))

    def refused(why: str) -> str:
        return f"{name} asked for this run but can't ask for it now: {why.rstrip('.')}. Reject the request, or fix that and approve it again."

    try:
        item, who, inst = chat_engine._caller_agent({"agentId": requester.get("agent"), **({"instanceId": instance} if instance else {})})
    except EngineError as exc:
        return REQUESTER_GONE if exc.code == "unknown_agent" else refused(exc.message)
    doc = _team_doc((task.get("assignee") or {}).get("team_id")) or {}
    try:
        _permission(task.get("permission"), Caller(who=who, thread=str(requester.get("thread")), instance=inst, item=item), conn, doc)
    except EngineError as exc:
        return refused(exc.message)
    return None


def receipt(task: dict[str, Any]) -> dict[str, Any]:
    """`POST …/run-requests` 의 답 - `{requestId, status, approveIn}`. 새 요청과 아직 기다리는 같은 요청(엔진의 재시도)은 `pending_approval` 이다."""
    return {"requestId": task["id"], "status": request_status(task)["status"], "approveIn": APPROVE_IN}


# ── 읽기(GET /run-requests/{requestId} · GET /runs/{runId}) ───────────────────
def _runs(task: dict[str, Any]) -> list[dict[str, Any]]:
    return [run for run in task.get("runs") or [] if isinstance(run, dict) and isinstance(run.get("run_id"), str)]


def latest_run_id(task: dict[str, Any]) -> Optional[str]:
    """그 요청의 마지막 run - 멈춤은 이 run 에만 건다(사람의 재시도가 붙었으면 앞의 run 은 이미 끝났다)."""
    runs = _runs(task)
    return runs[-1]["run_id"] if runs else None


def find_request(conn_id: str, request_id: Any, who: str) -> dict[str, Any]:
    """그 호출자가 낸 엔진의 실행 요청 - Task id 꼴이 아니거나, 이 연결의 엔진 요청이 아니거나, 다른 에이전트의 요청이면 404(있는지도 말하지 않는다)."""
    task = tasks.read_task(request_id) if isinstance(request_id, str) and tasks._TASK_ID.fullmatch(request_id) else None
    requester = tasks.engine_requester(task) if task is not None else None
    if task is None or task.get("connection") != conn_id or requester is None or requester.get("agent") != who:
        raise EngineError(404, "not_found", NO_REQUEST)
    return task


def find_run(conn_id: str, run_id: Any, who: str) -> dict[str, Any]:
    """그 run 을 만든 엔진의 실행 요청 Task - 그 호출자가 낸 요청의 run 만이다. 사람이 Runs · Chat 에서 시작한 run, 다른 연결 · 다른 에이전트의 run 은 404 다."""
    if not storage.valid_run_id(run_id):
        raise EngineError(404, "not_found", NO_RUN)
    for task in tasks.list_tasks(connection=conn_id):
        requester = tasks.engine_requester(task)
        if requester is None or requester.get("agent") != who:
            continue
        if any(run["run_id"] == run_id for run in _runs(task)):
            return task
    raise EngineError(404, "not_found", NO_RUN)


def chat_run(record: dict[str, Any]) -> dict[str, Any]:
    """대화의 카드에서 사람이 시작한 스웜 · 시험(D808)의 기록을 `run_view` 가 읽는 꼴로. 청한 Task 가 없어 `id` 가 없고, 그 대화에서 시작했으므로 결과를 가리지 않는다."""
    return {"assignee": {"team_id": swarm.AD_HOC}, "share_result": True, "runs": [{"run_id": record["run_id"], "started_at": record.get("started_at")}]}


def list_runs(conn_id: str, params: Any) -> dict[str, Any]:
    """호출자가 엔진에서 낸 최근 팀 실행 요청 · run 목록(최신순, 다른 에이전트의 요청은 싣지 않는다)."""
    params = chat_engine._object(params)
    who = caller(params, _RUNS_LIST_KEYS)
    limit = chat_engine._query_int(params, "limit", 10, RUNS_LIST_MAX)
    mine: list[dict[str, Any]] = []
    for task in tasks.list_tasks(connection=conn_id):
        requester = tasks.engine_requester(task)
        if requester is None or requester.get("agent") != who.who:
            continue
        mine.append(task)
    mine.sort(key=lambda t: str(t.get("created_at") or t.get("updated_at") or ""), reverse=True)
    out = []
    for task in mine[:limit]:
        st = request_status(task)
        out.append({
            **st,
            "createdAt": _utc(task.get("created_at")),
            "queryPreview": _clip(chat_engine.redact_secrets(task.get("task") or ""), 160),
        })
    return {"requests": out}


def request_status(task: dict[str, Any]) -> dict[str, Any]:
    """계약 4.6 `GET /run-requests/{requestId}` - `{requestId, teamId, status, runId, reason}`. `runId` 는 승인된 요청의 마지막 run(사람의 재시도가 붙으면 그 run), 아니면 null.
    `reason` 은 닫힌 까닭의 한 문장(반려면 사람이 쓴 글을 함께), 아니면 null. 승인한 사람 · 세션은 싣지 않는다(에이전트에게는 "a person" 이다)."""
    approval = task.get("approval") if isinstance(task.get("approval"), dict) else {}
    runs = _runs(task)
    status, reason = "pending_approval", None
    if task.get("status") == "requested" and approval.get("state") == "pending":
        pass
    elif runs or approval.get("state") in ("approved", "auto"):
        status = "approved"
    elif task.get("status") == "rejected":
        status = "rejected"
        comment = approval.get("comment")
        note = (
            cut_at_token(chat_engine.redact_secrets(comment), tasks.COMMENT_CHARS)[0]
            if isinstance(comment, str) and comment.strip()
            else ""
        )
        reason = "A person rejected this run request." + (f" Their note: {note}" if note else "")
    elif task.get("status") == "withdrawn":
        code = approval.get("reason")
        status, reason = ("expired", _CLOSED[code]) if code in _CLOSED else ("rejected", "A person withdrew this run request.")
    return {"requestId": task["id"], "teamId": (task.get("assignee") or {}).get("team_id"), "status": status,
            "runId": runs[-1]["run_id"] if status == "approved" and runs else None, "reason": reason}


def live_nodes(handles: Any, run_id: str) -> Optional[dict[str, Any]]:
    """도는 run 의 노드 상태(`TeamRunner.node_states` 의 사본) - 돌지 않거나 모르는 run 이면 None. 러너의 상태를 읽으므로 **이벤트 루프 스레드에서** 부른다(`runs_api` 의
    `/runs/active` 와 같은 읽기)."""
    handle = handles.get(run_id) if hasattr(handles, "get") else None
    if handle is None or handle.done.is_set():
        return None
    return json.loads(json.dumps(getattr(handle.runner, "node_states", None) or {}, default=str))


def _utc(stamp: Any) -> Optional[str]:
    """시각 글 → UTC 의 `…Z`. 러너의 `timestamp` 는 이 PC 의 시각이고 시간대가 없다 - 이 PC 의 시간대로 읽는다. 못 읽으면 None."""
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _live_word(state: Any) -> Optional[str]:
    state = state if isinstance(state, dict) else {}
    word = _LIVE_NODE_WORD.get(state.get("state"))
    if word is None and state.get("state") == "failed":
        word = state.get("reason") if state.get("reason") in ("timeout", "parse_error") else "failed"
    return word


def _done_nodes(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """끝난 run 의 노드마다 마지막 실행의 낱말(`node_executions[].status` - 불변식 6 의 어휘 그대로). 처음 돈 차례로 선다."""
    last: dict[str, str] = {}
    for execution in doc.get("node_executions") or []:
        if isinstance(execution, dict) and isinstance(execution.get("node"), str) and execution.get("status") in RUN_WORDS:
            last[execution["node"]] = execution["status"]
    return [{"id": node, "status": word} for node, word in last.items()]


def _done_problems(doc: dict[str, Any], made: tuple[str, ...] = ()) -> list[str]:
    """끝난 run 이 남긴 까닭 - run 의 오류 · 끝의 이름(예산 · 검증) · 실패한 노드의 오류 · 끝내 돌지 못한 노드. 문장마다 앞 500자다."""
    out: list[str] = []
    raw = doc.get("status")
    if raw == "aborted_budget":
        out.append("The run stopped at its call budget (policy.max_total_calls).")
    elif raw == "verification_failed":
        unresolved = (doc.get("outcome") or {}).get("unresolved") if isinstance(doc.get("outcome"), dict) else None
        count = len(unresolved) if isinstance(unresolved, list) else 0
        out.append("The run finished, but its verification did not pass" + (f" ({count} unresolved)." if count else "."))
    if isinstance(doc.get("error"), str) and doc["error"].strip():
        out.append("Run error: " + _clip(doc["error"]))
    for execution in doc.get("node_executions") or []:
        if not isinstance(execution, dict) or execution.get("status") in ("ok", "stopped", None) or str(execution.get("node")).startswith(made):
            continue
        why = execution.get("error") or execution.get("parse_error")
        if isinstance(why, str) and why.strip():
            out.append(f"Node {_clip(execution.get('node'), 64)} {execution.get('status')}: {_clip(why)}")
    stuck = [str(node) for node in doc.get("deadlocked_nodes") or [] if isinstance(node, str)]
    if stuck:
        out.append("These nodes never ran: " + _clip(", ".join(stuck)))
    return out


def _swarm_row(doc: dict[str, Any], *, shared: bool) -> dict[str, Any]:
    """스웜 장부 → 계약의 진척 칸 `{node, phase, round, paused, counts, goalMet?, goalTotal?, goal?, pieces?, piecesNotShown?}`. 공유를 끈 승인에는 조각의 제목 · 까닭이 없다."""
    row = swarm_view.brief(doc, shared=shared)
    for ours, theirs in (("pieces_not_shown", "piecesNotShown"), ("goal_met", "goalMet"), ("goal_total", "goalTotal")):
        if (value := row.pop(ours, None)) is not None:
            row[theirs] = value
    for piece in row.get("pieces") or ():
        if (above := piece.pop("part_of", None)) is not None:
            piece["partOf"] = above
    return row


def run_view(task: dict[str, Any], run_id: str, *, live: Optional[dict[str, Any]] = None, doc: Optional[dict[str, Any]] = None,
             swarms: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """계약 4.6 `GET /runs/{runId}` - `{runId, teamId, status, startedAt, finishedAt, nodes, output, problems}`. `live` 는 도는 run 의 노드 상태(`live_nodes`), `doc` 은 끝난
    run 의 run.json 이다. 둘 다 없으면 Nabla 가 그 run 의 기록을 잃은 것이다(사람이 지웠다) - Task 가 마지막으로 안 상태로 답하고 그 사실을 `problems` 에 싣는다.
    스웜(D765)이 있으면 조각별 진척이 `swarms` 에 선다 - 그 안의 호출은 수백 개일 수 있어 `nodes` · `problems` 에는 싣지 않는다."""
    entry = next((run for run in _runs(task) if run["run_id"] == run_id), {})
    shared = task.get("share_result", True) is True
    out: dict[str, Any] = {"runId": run_id, "teamId": (task.get("assignee") or {}).get("team_id"), "status": "running",
                           "startedAt": _utc(entry.get("started_at")), "finishedAt": None, "nodes": [], "output": "", "problems": []}
    docs = list(swarms)
    if docs:
        out["swarms"] = [_swarm_row(d, shared=shared) for d in docs]
    made = tuple(head for d in docs for head in swarm_view.made_calls(d))
    if live is not None:
        out["nodes"] = [{"id": node, "status": word} for node, state in live.items() if not node.startswith(made) and (word := _live_word(state)) is not None]
        return out
    if doc is None:
        last = {"completed": "ok", "stopped": "stopped", "failed": "failed"}.get(str(task.get("status") or ""))
        out["status"] = last or "failed"
        out["problems"] = ["Nabla has no record of this run any more."]
        return out
    raw = doc.get("status")
    out["status"] = _RUN_WORD.get(raw, "failed" if raw is None else "running")
    out["nodes"] = [node for node in _done_nodes(doc) if not node["id"].startswith(made)]
    if out["status"] == "running":
        return out
    out["finishedAt"] = _utc(doc.get("timestamp"))
    problems = _done_problems(doc, made)
    final = doc.get("final_output") if isinstance(doc.get("final_output"), str) else ""
    if shared:
        out["output"] = cut_at_token(final, OUTPUT_CHARS)[0]
    elif final or problems:
        # 공유를 끈 승인은 오류 글도 가린다 - run · 노드의 오류 글은 답의 일부(읽은 파일 · 찍은 값)를 되비출 수 있다. 에이전트는 끝 낱말 · 노드 낱말로 실패만 안다
        problems = [NOT_SHARED]
    out["problems"] = problems[:PROBLEMS_MAX]
    return out


# ── 사람의 허락(D656) - Agent Hub › Agent Teams · `nabla engine teams` ─────────────────────
# 엔진 연결의 `allow.teams`(엔진에 보일 팀) · `allow.max_permission`(청할 수 있는 가장 넓은 권한) · `allow.workspace_roots`(엔진이 보낸 폴더가 들어야 할 뿌리)를 사람이 고친다.
# 읽기는 이 PC 주인의 자격(토큰 · 브라우저 세션 · D180 tailnet), 쓰기는 사람 확인 문(`require_human`)이고 라우트가 잰다. 쓰기는 연결 저장의 검증 · 잠금 · 감사를 그대로 지난다
# (`tasks.edit_connection`) - 이 함수들은 `allow` 의 그 칸만 바꿔 본문을 짓고, 능력(`can`) · 종류 · 구역 · 자동 수락 규칙은 읽은 그대로 돌려보낸다.
NO_ENGINE = "The chat engine is not set up on this computer. Run nabla engine setup first."
NO_SAVED_TEAM = "Nabla has no saved team with this id"
LIMIT_KEYS = frozenset({"max_permission", "workspace_roots"})


def _engine_connection() -> dict[str, Any]:
    """사람이 고칠 엔진 연결 - 없거나(`nabla engine setup` 전) 철회됐거나 `allow` 가 객체가 아니면(손으로 고친 파일) 409 이고 고치는 법을 말한다."""
    conn = tasks.get_connection(chat_engine.CONNECTION_ID)
    if conn is None:
        raise EngineError(409, "engine_not_configured", NO_ENGINE, "Run nabla engine setup")
    if conn.get("revoked_at"):
        raise EngineError(409, "conflict", "The chat engine connection was revoked in Nabla",
                          f"Remove inbox/connections/{chat_engine.CONNECTION_ID}.json, then run nabla engine setup again")
    if "allow" in conn and not isinstance(conn.get("allow"), dict):
        raise EngineError(409, "conflict", "The chat engine connection's allow list is malformed. Fix the connection file first")
    return conn


def _roots(conn: dict[str, Any]) -> list[dict[str, str]]:
    allow = conn.get("allow") if isinstance(conn.get("allow"), dict) else {}
    return [{"name": root["name"], "path": root["path"]} for root in allow.get("workspace_roots") or []
            if isinstance(root, dict) and isinstance(root.get("name"), str) and isinstance(root.get("path"), str)]


def access_view(conn: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`GET /api/engine/teams` - `{connection, teams: [{id, name, allowed, saved}], max_permission, workspace_roots: [{name, path}]}`. `teams` 는 저장된 팀 전부
    (`storage.list_structures` - 숨은 그룹은 빼고 이름 차례)이고, 허락됐는데 그 목록에 없는 팀(숨은 그룹 · 지워진 파일)도 `allowed: true` 로 뒤에 싣는다 - 사람이
    엔진이 보는 것을 다 보고 거둘 수 있게. `saved` 는 그 id 의 팀 파일이 있는가다(없으면 엔진의 목록에도 서지 않는다). `max_permission` 은 엔진 연결의 상한
    (`tasks.connection_limit` - 손으로 망가뜨렸으면 null 이고 엔진의 요청은 모두 거절된다)이다."""
    conn = conn if conn is not None else _engine_connection()
    allowed = allowed_teams(conn)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in storage.list_structures():
        meta = item.get("meta") if isinstance(item, dict) and isinstance(item.get("meta"), dict) else {}
        team_id = meta.get("id")
        if not isinstance(team_id, str) or team_id in seen:
            continue
        seen.add(team_id)
        rows.append({"id": team_id, "name": chat_engine._text(meta.get("name"), 120) or team_id, "allowed": team_id in allowed, "saved": True})
    for team_id in allowed:
        if team_id in seen:
            continue
        seen.add(team_id)
        doc = _team_doc(team_id)
        meta = doc.get("meta") if doc is not None and isinstance(doc.get("meta"), dict) else {}
        rows.append({"id": team_id, "name": chat_engine._text(meta.get("name"), 120) or team_id, "allowed": True, "saved": doc is not None})
    return {"connection": chat_engine.CONNECTION_ID, "teams": rows, "max_permission": tasks.connection_limit(conn), "workspace_roots": _roots(conn)}


def _save(change: Any, *, session: bool, said: str) -> dict[str, Any]:
    """엔진 연결의 `allow` 를 고쳐 쓴다 - `change(allow 의 사본)` 이 고친 `allow` 를 돌려주거나 고칠 것이 없으면 None. 연결 저장의 길(`tasks.edit_connection`)이 검증하고
    (`full` · 모르는 칸 · 드라이브 뿌리 · 홈 폴더 · 상대 경로 · 많은 목록은 400) 잠금 안에서 겹친 저장을 다시 읽어 다시 고친다. 세션 전용의 거절(`tasks.SessionOnly`)은 라우트가
    `needs: session` 403 으로 옮기도록 그대로 올린다. 돌려주는 값은 저장 뒤의 `access_view` 다."""
    _engine_connection()

    def edit(conn: dict[str, Any]) -> Optional[dict[str, Any]]:
        if "allow" in conn and not isinstance(conn.get("allow"), dict):
            raise EngineError(409, "conflict", "The chat engine connection's allow list is malformed. Fix the connection file first")
        allow = dict(conn.get("allow") or {})
        changed = change(dict(allow))
        return None if changed is None or changed == allow else {**conn, "allow": changed}

    try:
        doc, _ = tasks.edit_connection(chat_engine.CONNECTION_ID, edit, session=session, said=said)
    except tasks.SessionOnly:
        raise
    except tasks.TaskError as exc:
        raise engine_error(exc) from None
    except TimeoutError:
        raise EngineError(409, "busy", "Nabla is busy saving another change to its connections. Try again") from None
    return access_view(doc)


def set_allowed(team_id: Any, body: Any, *, session: bool) -> dict[str, Any]:
    """`PUT /api/engine/teams/{teamId}` `{allowed}` - 엔진 연결의 `allow.teams` 에 그 팀을 더하거나 뺀다(목록 끝에 더하고, 뺄 때는 차례를 지킨다). 더하기는 저장된
    팀만 받는다(404 - 파일이 없는 id 를 미리 허락해 두지 않는다). 빼기는 파일이 없는 id 도 받는다(지워진 팀의 허락을 거둔다). 이미 그렇다면 쓰지 않는다."""
    body = chat_engine._object(body)
    if set(body) != {"allowed"} or not isinstance(body.get("allowed"), bool):
        raise _invalid("Send allowed as true or false")
    allowed = body["allowed"]
    if allowed and _team_doc(team_id) is None:
        raise EngineError(404, "not_found", NO_SAVED_TEAM)

    def change(allow: dict[str, Any]) -> Optional[dict[str, Any]]:
        teams = list(allow.get("teams") or [])
        if (team_id in teams) == allowed:
            return None
        return {**allow, "teams": [*teams, team_id] if allowed else [s for s in teams if s != team_id]}

    said = f"Chat engine team access changed: {team_id} " + ("allowed" if allowed else "no longer allowed")
    return _save(change, session=session, said=said)


def set_limits(body: Any, *, session: bool) -> dict[str, Any]:
    """`PUT /api/engine/team-limits` `{max_permission?, workspace_roots?}` - 엔진 연결의 상한과 작업 폴더 뿌리. 준 칸만 바꾼다. `max_permission` 은 연결의 어휘(plan ·
    edits)이고 `full` 은 없다(D200), `workspace_roots` 는 연결 저장과 같은 꼴(폴더 경로 또는 `{name, path}`)의 목록이며 지금 목록을 통째로 바꾼다 - 검증은 연결 저장의 것이다."""
    body = chat_engine._object(body)
    if not body or set(body) - LIMIT_KEYS:
        raise _invalid("Send max_permission (plan or edits) and/or workspace_roots (a list of folders)")
    if "workspace_roots" in body and not isinstance(body["workspace_roots"], list):
        raise _invalid("workspace_roots must be a list of folders")

    def change(allow: dict[str, Any]) -> dict[str, Any]:
        return {**allow, **{key: body[key] for key in LIMIT_KEYS if key in body}}

    said = "Chat engine team limits changed: " + "; ".join(
        ([f"max permission {body['max_permission']}"] if isinstance(body.get("max_permission"), str) else [])
        + ([f"{len(body['workspace_roots'])} workspace roots"] if "workspace_roots" in body else []))
    return _save(change, session=session, said=said)
