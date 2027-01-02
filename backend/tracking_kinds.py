"""추적 종류의 동결 표와 옛 감사 행의 읽기 정규화(D169, WP04)."""
from __future__ import annotations

import hashlib
import math
from types import MappingProxyType

from backend.safepath import node_segment


ALIASES = MappingProxyType({
    "task_created": "task.created", "task_started": "task.started",
    "task_auto_started": "task.started", "task_start_refused": "task.start_refused",
    "task_rejected": "task.rejected", "task_approved": "task.approved", "task_end": "task.ended",
    "run_start": "run.started", "run_end": "run.ended", "node_start": "turn.started",
    "node_end": "turn.completed", "tool": "tool.call", "approval_decided": "approval.decided",
})

# 메시지·피드백의 본문은 목록에 없다. 후속 작성기는 메타데이터만 이 표에 맞춰 보낸다.
_PAYLOAD = {
    "task.created": "source_kind connection assignee_kind permission team_id squad_id parent_task_id",       # `squad_id`: 옛 이름(D501) - 옛 감사 행과 옛 자기보고 클라이언트
    "task.started": "approval_state", "task.start_refused": "status", "task.withdrawn": "",
    "task.rejected": "", "task.approved": "", "task.ended": "status reason",
    "run.started": "status reason", "run.ended": "status reason",
    "session.started": "session_kind transport harness_mode workspace branch_before head_before resumed platform_agent executor",
    "session.ended": "status",
    "turn.started": "transport permission mode coverage",
    "turn.completed": "status reason seconds",
    "tool.call": "tool categories decision target",
    "llm.started": "model transport",
    "llm.completed": "model transport tokens_in tokens_out tokens_total tokens_cached token_source",
    "tool.started": "model transport tool categories",
    "tool.completed": "model transport tool categories",
    "approval.decided": "categories decision",
    "checkpoint.created": "repo_key repo_name head_sha branch boundary fence covers exact_turn files_changed insertions deletions partial excluded ms",
    "checkpoint.skipped": "boundary reason",
    "rollback.suggested": "files conflicts what",
    "git.branch": "branch upstream remote ahead behind",
    "git.commit": "count commits",
    "pr.opened": "number draft base head_branch head_sha author_login url",
    "pr.updated": "head_sha draft", "pr.closed": "", "pr.reopened": "head_sha draft",
    "pr.merged": "merge_sha merged_by_login base",
    "pr.observed": "state draft head_sha head_branch opened_at",
    "review.posted": "state verdict submitted_at reviewer_login reviewer_is_bot reviewer_family cross_family attribution",
    "review.changed": "state verdict submitted_at reviewer_login reviewer_is_bot reviewer_family cross_family attribution previous_state previous_verdict",
    "ci.result": "name conclusion head_sha completed_at",
    "memory.saved": "scope status origin version", "memory.forgotten": "scope",
    "usage.sample": "model submodel tokens_in tokens_out tokens_total tokens_cached requests estimated token_source cost_usd seconds platform_agent"
                    # 채팅 엔진의 턴 보고(포크 계약 4.3b, D671 - `backend/engine_usage.py`). 토큰 수와 엔진의 id 만이고 글 · 경로는 없다
                    " transport usage_status floor has_subagents other_in other_out tokens_cache_creation tokens_reasoning"
                    " effort instance driver subagent completed_at thread_id parent_thread_id engine_run_id attempt_id project_id",
    # Project 탭 PRD §3: 종류의 등록만 하며 실행·메시지·게이트 작성기는 해당 WP가 맡는다.
    "review.requested": "review_id head_sha reviewer_agent_id state",
    "review.verdict": "review_id head_sha verdict p0 p1 status",
    "gate.evaluated": "gate_id head_sha verdict status reason",
    "gate.merged": "gate_id head_sha merge_sha status",
    "gate.paused": "gate_id status reason", "gate.resumed": "gate_id status",
    "commit.created": "commit head_sha tree files_changed", "commit.refused": "status reason",
    "loop.paused": "connection status reason", "loop.resumed": "connection status",
    "autonomy.stage_changed": "previous_stage stage status", "autonomy.killed": "stage status reason",
    "feedback.scored": "feedback_id score size status",
    "message.sent": "message_id thread_id size status",
    "message.delivered": "message_id thread_id size status", "message.read": "message_id thread_id size status",
    "watch.started": "watch_id target_kind target_id reason lease_minutes status",
    "watch.ended": "watch_id target_kind target_id reason status",
    # 개인 에이전트 깨우기(D499) — 메타데이터만(연결 · 사건 이름 · 길 · 호스트 · 분류 · 시도 수). 주소 · 본문 · 비밀은 없다. 시끄러운 종류라 Activity 에 뜨지 않는다
    "wake.delivered": "event_name mode host attempts",
    "wake.failed": "event_name mode host result reason attempts dropped",
    "wake.subscription_changed": "event_name host change",
    # Workspace 프로젝트 화면에서 주인이 엔진 세션에 한 일(D669) - 무엇을 · 어느 스레드 · 어느 에이전트. 메시지 글은 싣지 않는다
    "workspace.session_started": "thread_id agent_name status", "workspace.session_stopped": "thread_id agent_name status",
    "workspace.session_archived": "thread_id agent_name", "workspace.session_restored": "thread_id agent_name",
    "workspace.message_sent": "thread_id agent_name status",
    # 조직의 일(D676 - 멀티플레이 2.1). 메타데이터만 - 메시지 본문 · 메일 주소 · 프로젝트 밖의 경로 · 토큰은 싣지 않는다. 조직의 Activity(M1B)가 `org_id` 로 모은다
    "org.message_sent": "org_id project_id message_id from_kind to_kind hop size state",
    "org.message_decided": "org_id project_id message_id decision rule_id",
    "org.message_delivered": "org_id project_id message_id to_kind status",
    "org.allow_revoked": "org_id project_id rule_id",
    "org.claim_made": "org_id project_id claim_id task_ref path_count overlap",
    "org.claim_ended": "org_id project_id claim_id reason",
    "org.todo_added": "org_id project_id todo_id team link_count",
    "org.todo_started": "org_id project_id todo_id team link_count",
    "org.todo_done": "org_id project_id todo_id team link_count",
    "org.todo_removed": "org_id project_id todo_id team link_count",
    "org.settings_changed": "org_id member_sessions agent_messages claim_idle_minutes knowledge_base",
    "org.invite_sent": "org_id invite_id delivery code",
    # 팀 방에서 사람이 한 말(D780) - 글은 싣지 않는다. 말은 방에 있으므로 Activity 에는 뜨지 않는다
    "room.message_sent": "org_id project_id message_id size", "room.message_removed": "org_id project_id message_id",
}

# 조직의 추적 종류(D676) - 단위마다 같은 이름을 쓴다(M2 메시지 · M3 클레임 · M5 초대 메일 · M1 설정)
ORG_KINDS = frozenset(kind for kind in _PAYLOAD if kind.startswith("org."))

TODO_SUMMARIES = {
    "org.todo_added": "To-do added",
    "org.todo_started": "To-do started",
    "org.todo_done": "To-do completed",
    "org.todo_removed": "To-do removed",
}

SPAN_KEYS = frozenset({"span_id", "parent_span_id", "started_at", "seconds", "status", "error_kind"})
COMMON_PAYLOAD_KEYS = SPAN_KEYS | {"observed_for"}
KINDS = frozenset(_PAYLOAD)
PAYLOAD_KEYS = MappingProxyType({
    kind: frozenset(keys.split()) | COMMON_PAYLOAD_KEYS
    | ({"dedupe", "state", "draft", "head_sha"} if kind.startswith("pr.") else set())
    | ({"dedupe"} if kind.startswith(("review.", "ci.")) else set())
    for kind, keys in _PAYLOAD.items()
})
ACTIVITY_KINDS = frozenset({
    "task.created", "task.started", "task.start_refused", "task.withdrawn", "task.rejected", "task.approved", "task.ended",
    "run.started", "run.ended", "tool.call", "approval.decided", "rollback.suggested",
    "pr.opened", "pr.closed", "pr.reopened", "pr.merged", "review.posted", "review.changed",
    "memory.saved", "memory.forgotten",
    "workspace.session_started", "workspace.session_stopped", "workspace.session_archived", "workspace.session_restored",
    "workspace.message_sent",
}) | ORG_KINDS
NOISY_KINDS = KINDS - ACTIVITY_KINDS
# 연결의 MCP 도구 호출 한 번(D594, `backend/mcp/call_audit.py`) - 옛 꼴(schema 1)의 행이라 작업 종류가 아니다. 봇이 읽기를 몇 초마다 부르므로 기본 Activity 에서는 조용하고
# `?kind=mcp` · `nabla events --kind mcp` · `nabla chat audit` 로 본다
MCP_CALL = "mcp.call"
# 채팅 엔진(D648 · D649)의 호출 한 번(되풀이되는 목록 읽기는 한 시간에 한 줄, D797) · 비용 문의 판정 한 번 - 턴마다 판정을 받으므로 MCP 호출처럼 기본 Activity 에서는 조용하고
# `?kind=engine` · `nabla events --kind engine` 으로 본다(`backend/chat_engine.py` 의 `ENGINE_CALL` · `ENGINE_ADMISSION` 과 같은 글이다)
ENGINE_CALL = "engine.call"
ENGINE_ADMISSION = "engine.admission"
QUIET_KINDS = frozenset({MCP_CALL, ENGINE_CALL, ENGINE_ADMISSION})
MANAGEMENT_KINDS = frozenset({
    "login", "logout", "token_rotated", "policy_saved", "policy_warning", "connection_saved",
    "personal_agent_saved", "personal_agent_removed", "tracking_settings_saved", "pa_wake_saved",
})
SOURCES = frozenset({"runner", "tasks", "chat", "terminal", "checkpoint", "github", "memory", "self_report", "reconcile"})
CONFIDENCES = frozenset({"exact", "inferred", "claimed"})


def canonical(kind: str) -> str:
    """모르는 종류는 버리거나 바꾸지 않는다. schema 2의 옛 이름에도 같은 표를 쓴다."""
    return ALIASES.get(kind, kind) if isinstance(kind, str) else kind


def is_work_kind(kind: str) -> bool:
    return isinstance(kind, str) and canonical(kind) in KINDS


is_work = is_work_kind


def activity_visible(kind: str) -> bool:
    """옛 종류 전부는 남기고 새 시끄러운 종류와 MCP 호출 한 줄(`QUIET_KINDS`)만 기본 Activity에서 숨긴다."""
    return isinstance(kind, str) and (kind in ALIASES or canonical(kind) not in NOISY_KINDS | QUIET_KINDS)


def matches(kind: str, query: str | None, *, exact_legacy: bool = False) -> bool:
    """정식 이름·목록·무리를 거른다. 감사 조회는 exact_legacy로 옛 이름을 정확히 구분한다."""
    if not query:
        return True
    value = canonical(kind)
    if not isinstance(value, str):
        return False
    return any(kind == part if exact_legacy and part in ALIASES else
               (part == "all" or part == "work" and is_work_kind(kind)
                or value == canonical(part) or "." not in part and value.startswith(part + "."))
               for part in (piece.strip() for piece in query.split(",")) if part)


#: 하위 에이전트 없는 차례의 글은 하나가 쓴다 - 잰 573개 차례에서 가장 빠른 것이 1초에 166토큰이라, 이 위는 그 차례가 쓴 글이 아니다
ONE_WRITER_TOKENS_PER_SECOND = 400
#: 길이가 0.004초처럼 적힌 진짜 차례가 있다 - 이보다 짧으면 속도로 가르지 않는다
MEASURED_SECONDS = 1


def _count(value) -> int | float:
    try:
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0 else 0
    except OverflowError:                                               # float 를 넘는 정수는 잰 값이 아니다
        return 0


def read_usage(payload: dict) -> dict:
    """`usage.sample` 의 칸을 더하기 전에 지나는 판정. 이어받은 Claude 세션(2.1.277 부터)의 앞선 합계가 딸린 몫(`other_in` · `other_out`)으로
    적힌 줄이면 주 에이전트의 몫만 하한(`floor`)으로 읽은 사본을, 아니면 받은 것을 그대로 준다. 원장의 줄은 고치지 않는다."""
    other_out, seconds = _count(payload.get("other_out")), _count(payload.get("seconds"))
    if (payload.get("driver") != "claudeAgent" or payload.get("has_subagents") is not False or not other_out or seconds < MEASURED_SECONDS
            or _count(payload.get("tokens_out")) / seconds <= ONE_WRITER_TOKENS_PER_SECOND):
        return payload
    other_in = _count(payload.get("other_in"))
    shares = {"tokens_in": other_in, "tokens_out": other_out, "tokens_total": other_in + other_out}
    return {**payload, "floor": True,
            **{key: max(0, payload[key] - share) for key, share in shares.items() if _count(payload.get(key))}}


def normalize(row: dict, *, filename: str, offset: int) -> dict:
    """파일은 건드리지 않고 읽을 때만 같은 모양으로 편다. offset은 UTF-8 바이트 위치다."""
    doc = dict(row)
    raw = doc.get("raw_kind")
    if not isinstance(raw, str) or not raw:
        raw = doc.get("kind") if isinstance(doc.get("kind"), str) else ""
    doc["raw_kind"] = raw
    doc["kind"] = canonical(raw) if isinstance(raw, str) else raw
    doc.setdefault("schema", 1)
    if not doc.get("event_id"):
        digest = hashlib.sha256(f"{filename}:{offset}".encode("utf-8")).hexdigest()[:24]
        doc["event_id"] = "evt_l_" + digest
    doc.setdefault("source", "legacy")
    if doc.get("schema") != 2 and not doc.get("agent_id") and doc.get("agent"):
        doc["agent_id"] = doc["agent"]
    run = doc.get("run_id")
    if not doc.get("session_id") and run and doc.get("node"):
        doc["session_id"] = f"run:{run}/{node_segment(doc['node'])}"
    if doc.get("turn") is None and isinstance(doc.get("iteration"), int) and not isinstance(doc["iteration"], bool):
        doc["turn"] = doc["iteration"]
    if not doc.get("task_id"):
        session = doc.get("session_id") if isinstance(doc.get("session_id"), str) else ""
        if session.startswith(("chat:", "term:")):
            doc["task_id"] = session
        elif run or session.startswith("run:"):
            doc["task_id"] = "run:" + str(run or session[4:].split("/", 1)[0])
    doc.setdefault("payload", {})
    return doc
