"""연결 초안 팀 — 바깥 에이전트가 MCP 로 짓는 팀의 규칙 · 소유 기록 · 저장 · 위임 판정(orchestration PRD §13, AM1).

초안은 보통 팀과 같은 파일(`structures/<id>.json`)이고 같은 검증 · 실행 준비를 지난다. 그 위에 규칙(`_rules`)과 실행 준비 · 권한 판정
(`_prepare` — 준비된 노드마다 러너가 어댑터에 넘길 권한이 연결 상한 이하인가)이 연결의 범위를 넘지 못하게 잰다. 검증 · 저장(`evaluate`)과
위임(`_draft_fit`)이 같은 두 함수를 부른다 — 위임은 규칙이 채운 사본이 아니라 저장된 문서 그대로(러너가 읽을 문서)를 준비한다.
이 모듈은 FastAPI 를 모른다. 오류는
`tasks.TaskError` 의 하위(상태 코드를 든다)이고 문장은 영어이며 요청의 값을 되비추지 않는다(노드 id · 칸 이름 · 상한 숫자만).

소유 기록은 `inbox/team-drafts/<team_id>.json` 이다(데이터 뿌리의 런타임 폴더 — gitignore · 씨앗 밖). 팀 파일과 스키마에는 새 칸을 더하지
않는다. "이 연결의 초안" 은 넷이 모두 참일 때다 — 기록이 있다 · 그 기록의 연결이 이 연결이다 · 지금 파일의 판이 기록의 마지막 판과 같다 ·
`meta.status` 가 `draft` 다. 하나라도 거짓이면 그 연결은 고치지도 맡기지도 못한다(사람이 고친 팀은 사람의 팀이다).

잠금 순서: 읽고-고치고-쓰기는 `tasks._lock()`(`inbox/.lock`) 아래이고, 그 안에서 `storage.save_structure`(Repository 잠금)를 부른다.
반대 순서로 잡는 곳은 없다 — Repository 잠금을 쥔 채 `inbox/.lock` 을 잡지 마라. 두 잠금 모두 재진입하지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from itertools import islice
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, connection_reach, graph_util, permissions, repository_edit, safepath, single, team_compat, storage, tasks
# 연결 능력 표는 코어다(backend/connection_capabilities.py, D663) - MCP 처리 코드가 없는 설치(공개판)에서도 읽힌다
from backend import connection_capabilities as groups

# ── 상한(orchestration PRD §13.3) ───────────────────────────────────────────────────────────
MAX_NODES = 16
MAX_EDGES = 40
MAX_GROUPS = 8
MAX_SPAWN = 8
MAX_LOOP = 10
MAX_PARALLEL = 8
MAX_SWARM = {"max_workers": 60, "max_items": 60}      # 스웜(D765)에 적을 수 있는 수 — 안 적으면 엔진이 정하고(D850 · D852), 그때도 부르는 횟수는 `max_total_calls` 가 묶는다
MAX_RETRY = 2
MAX_TOTAL_CALLS = 60
DEFAULT_TOTAL_CALLS = 40
MAX_TIMEOUT = 3600
MAX_DRAFTS = 50
MAX_TEAM_BYTES = 256 * 1024
NAME_CHARS = 80
DESCRIPTION_CHARS = 1000
MAX_TAGS = 10
TAG_CHARS = 40
NAMED_AGENTS = 12                       # 고칠 방법에 이름을 적는 에이전트의 수
_MAX_ISSUES = 100                       # 한 번의 판정이 돌려주는 문제의 상한 — 거대한 입력이 거대한 응답이 되지 않게

SCHEMA = 1
FOLDER = "team-drafts"
PREVIEW_ID = "draft-preview"
CAPABILITY = "team_drafts"

# ── 받는 칸 ─────────────────────────────────────────────────────────────────────────────────
_TOP = ("meta", "graph", "policy")
_GRAPH_FIELDS = frozenset({"nodes", "edges", "parallel_groups", "final_output", "final_outputs"})
_META_FIELDS = frozenset({"name", "description", "task_tags"})
_META_NABLA = ("id", "status", "version", "created_at")          # Nabla 가 쓴다 — 왔으면 덮고 normalized 에 적는다
_AGENT_FIELDS = frozenset({
    "id", "kind", "agent_ref", "model", "role", "role_prompt", "effort", "output_contract", "output_schema", "display_field",
    "memory", "memory_window", "timeout_seconds", "is_template", "pool", "assign", "prefer", "dispatch", "router", "permission",
    "transport", "session_scope", "task_kind", "dynamic_workflow", "fanout_limits", "inputs", "position", "requires_workspace", "swarm"})
_FUNCTION_FIELDS = frozenset({"id", "kind", "function", "role", "inputs", "position", "display_field"})
_HUMAN_FIELDS = frozenset({"id", "kind", "prompt", "role", "inputs", "position", "timeout_seconds"})
_EDGE_FIELDS = frozenset({"from", "to", "condition", "label", "max_iterations", "fresh_context", "share_round", "transfer",
                          "spawn", "approval", "handoff"})
# `orchestration` — 동적 팀(D644)과 스웜(D765). 멤버마다의 예산(member_budget)은 스키마 상한이 MAX_LOOP 와 같고, 스웜의 크기는 MAX_SWARM 이, run 전체는
# max_total_calls 가 묶는다
_POLICY_FIELDS = frozenset({"workspace", "max_total_calls", "max_parallel", "on_node_failure", "retry_per_node", "orchestration"})

# ── 문장(영어 — 모델이 읽는 도구 결과다) ────────────────────────────────────────────────────
NEXT_SAVE = "Call save_team with this team and a new request_id"
NEXT_FIX = "Fix the problems and call validate_team again"
NEXT_DELEGATE = "Call delegate_task with team_id to run this draft"
NEXT_LIST = "Pass a team_id to delegate_task, call get_team to read one, or call validate_team and save_team to make a new draft"
# personal 연결(D472)에는 `delegate_task` 가 없다 - `request_team_run` 이 물음을 돌려주고, 비서가 제 대화에서 답을 받아 시작한다(D763). 안내는 연결 종류별이다(도구 설명은 종류와 상관없는 글이다)
NEXT_REQUEST_RUN = "Call request_team_run with team_id to run this draft. It first gives you a question for your person, and starts after they agree"
NEXT_LIST_PERSONAL = ("Pass a team_id to request_team_run (it first gives you a question for your person), call get_team to read one, "
                      "or call validate_team and save_team to make a new draft")
NEXT_REJECTED = "Fix the problems and call save_team again (validate_team checks a draft without saving it)"
REJECTED = "The team draft has problems. Fix them and call save_team again (validate_team shows the same list)"
BUSY = "This Repository is being edited. Try again"
CHANGED_BY_PERSON = ("A person changed this draft in Nabla, so this connection can no longer edit it. Save a new draft")
CHANGED_WHY = "A person changed this team in Nabla. Ask them to enable it for this connection, or save a new draft"
NOT_ENABLED = "This team is not enabled for this connection"
TEAM_NOT_FOUND = "Team not found"
STALE_DRAFT = "This draft changed since you read it. Call get_team and update the latest version"
REQUEST_REUSED = ("This request_id was already used for a different team. Use a new request_id, "
                  "or pass team_id and base_version to update your draft")
# personal 연결(D472)은 사람이 허락한 팀(`allow.teams`)을 읽을 수는 있어도 그 실행을 청하지는 못한다 - 목록의 `delegable` 이 거짓이어야 모델이 헛걸음을 하지 않는다
PERSONAL_OWN_DRAFTS_ONLY = "A personal connection can ask a person to run only the team drafts it saved itself"
DRAFT_LIMIT = (f"This connection already has {MAX_DRAFTS} team drafts. Update one with team_id, "
               "or ask a person to delete old drafts in Nabla's Agent Teams")

_FIX = {
    "agent_not_allowed": "Use {agents}, or ask a person to enable this agent for the connection",
    "missing_agent": "Set agent_ref to {agents}",
    "model_direct_node": "Give the node an agent_ref instead of a bare model id: {agents}",
    "model_not_in_agent": "Remove model.id or set it to this agent's model; change only model.submodel and effort",
    "field_not_allowed": "Remove this field; team drafts cannot set it (a person can add it in Nabla)",
    "full_permission": "Use plan or edits; full is never available through a connection",
    "permission_above_limit": "Remove permission to use the most this connection allows",
    "nested_team": "Copy the nodes you need into this draft instead of an org node",
    "transport_not_headless": "Remove transport or set it to headless",
    "fanout_on": ("Remove dynamic_workflow or set it to off, and use a normal effort; "
                  "the spawn edge already runs workers in parallel"),
    "loop_unbounded": f"Set max_iterations (up to {MAX_LOOP}) on this loop edge",
    "limit_exceeded": "Lower the value to the limit named in message",
    "schema": "Fix the node or edge named in message, then call validate_team again",
}

_BASE_VERSION = re.compile(r"^[0-9a-f]{64}$")
_SAVE_FIELDS = ("request_id", "team", "team_id", "base_version")


class DraftRejected(tasks.Invalid):
    """저장이 규칙에 걸렸다(400). `str()` 은 한 문장이고 `payload` 가 문제 목록이다 — API 는 이것을 문자열이 아니라 **객체** `detail` 로 낸다."""

    def __init__(self, errors: list[dict[str, Any]], warnings: Optional[list[str]] = None,
                 normalized: Optional[list[dict[str, Any]]] = None):
        super().__init__(REJECTED)
        self.payload: dict[str, Any] = {"message": REJECTED, "errors": errors, "warnings": list(warnings or []),
                                        "normalized": list(normalized or []), "next": NEXT_REJECTED}


# ── 판정에 쓰는 작은 도구들 ─────────────────────────────────────────────────────────────────
def _clip(value: Any, limit: int = 64) -> str:
    """사람이 쓴 이름(노드 id · 칸 이름)을 문장에 넣을 때 — 제어 문자를 걷고 자른다. 값이 아니라 이름만 싣는다."""
    text = "".join(ch for ch in str(value) if ch.isprintable())
    return text if len(text) <= limit else text[:limit] + "…"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _where(node: Any = None, edge: Any = None, field: Any = None) -> dict[str, str]:
    if node is not None:
        return {"node": node}
    if edge is not None:
        return {"edge": edge}
    if field is not None:
        return {"field": field}
    return {}


def permission_limit(conn: dict[str, Any]) -> str:
    """연결의 권한 상한 — `plan` · `edits`, 연구 연결이면 봉투의 `research`(D424)다. 그 밖(없거나 망가졌거나 손으로 적은 값)은 좁은 쪽 `plan` 이다.
    무엇이 상한이 될 수 있는지는 `tasks.connection_limit` 한 곳이 정한다 - 보통의 연결 문서에 적힌 `research` 는 상한이 아니다."""
    return tasks.connection_limit(conn) or "plan"


def adapter_permission_over(max_permission: str, nodes: list[Any]) -> Optional[tuple[str, str]]:
    """준비된(평탄화한) 노드마다 러너가 어댑터에 **실제로** 넘길 권한이 연결 상한을 넘는 첫 (노드 id, 권한). 없으면 None.

    러너와 같은 함수(`permissions.native` — `TeamRunner._node_permission`)와 같은 단일/다노드 판정(노드가 하나인가)으로 잰다. 이 연결이 보낼
    수 있는 Task 권한(상한 이하) 전부로 잰다 — 권한을 명시하지 않은 노드는 다노드 plan run 에서 상속 `edits` · 격리 `full` 을 받아(D28 · D80
    의 `[계획 모드]` 꼬리) plan Task 가 edits Task 보다 넓게 도는 자리가 있다. 스폰 인스턴스와 풀 담당은 템플릿(자리)의 권한 · 하네스 모드를
    그대로 받으므로(`TeamRunner._overlay_for`) 준비된 노드를 재면 된다. 에이전트를 부르지 않는 노드(`function` · `human`)는 건너뛴다.

    상한은 연결의 어휘(plan · research · edits)이고 견주는 쪽은 어댑터가 받는 단이다 — 조사 모드(`research`)는 어댑터에 `plan` 으로 내려가므로(`permissions.adapter_level`)
    `research` 상한의 연결에서 어댑터가 받을 수 있는 가장 넓은 단은 `plan` 이다. 넓이의 순서는 `permissions.breadth` 한 곳이다(D405)."""
    rank = permissions.breadth(max_permission)
    if rank is None or rank >= permissions.breadth("full"):
        raise ValueError("A connection's permission limit is plan, research or edits")   # `permission_limit` 이 늘 그 안의 값을 준다 - 밖의 값은 조용히 열지 않고 멈춘다
    # 좁은 단부터 - 어느 단에서든 첫 위반을 알리므로 종전(plan, edits)과 같은 순서를 지킨다. 보통의 연결에는 `research` 가 한 칸 끼지만 어댑터에 `plan` 으로 내려가 위반이 날 수 없다
    runs = sorted((p for p in permissions.LEVELS if p != "full" and permissions.breadth(p) <= rank), key=permissions.breadth)
    ceiling = tasks._RANK_ALL[permissions.adapter_level(max_permission)]
    graph_nodes = [n for n in nodes if isinstance(n, dict)]
    single = len(graph_nodes) == 1                     # 러너의 `single_model` 처럼 종류를 가리지 않고 센다
    for node in graph_nodes:
        if node.get("kind") in ("function", "human"):
            continue
        for run_permission in runs:
            given = permissions.native(node, run_permission, single_model=single)
            if tasks._RANK_ALL.get(given, tasks._RANK_ALL["full"]) > ceiling:
                return str(node.get("id")), given
    return None


class _Ctx:
    """한 번의 판정이 쥐는 것 — 연결의 범위, 모은 문제와 채운 칸(`normalized`), 로스터 · 모델 행 조회의 사본."""

    def __init__(self, conn: dict[str, Any]):
        self.agents = [a for a in connection_reach.allow(conn).get("agents") or [] if isinstance(a, str)]
        self.max_permission = permission_limit(conn)
        # 개인 연결에는 `list_agents` 가 없고 `chat_agents` 는 대화를 켠 연결에만 있다 - 도구 대신 이름을 적는다(이 연결에 허락한 에이전트라 새로 알려 주는 것이 없다)
        self.pick = ("one of the agents from list_agents" if conn.get("kind") != "personal"
                     else "one of: " + ", ".join(self.agents[:NAMED_AGENTS]) if self.agents else "an agent, after a person enables one for this connection")
        self.issues: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []
        self._agents: dict[str, tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]] = {}

    def issue(self, code: str, message: str, *, node: Any = None, edge: Any = None, field: Any = None,
              fix: Optional[str] = None) -> None:
        if len(self.issues) < _MAX_ISSUES:
            self.issues.append({"code": code, "where": _where(node, edge, field), "message": message,
                                "fix": (fix or _FIX[code]).replace("{agents}", self.pick)})

    def note(self, message: str, *, node: Any = None, edge: Any = None, field: Any = None) -> None:
        self.notes.append({"where": _where(node, edge, field), "message": message})

    def agent(self, ref: str) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
        """(로스터 편, 그 에이전트가 도는 모델 행). 없으면 (None, None) — 모델 행은 프로브 없이 카탈로그 파일만 읽는다."""
        if ref not in self._agents:
            from backend import roster

            doc = roster.get_agent(ref)
            doc = doc if isinstance(doc, dict) else None
            self._agents[ref] = (doc, tasks._agent_model_entry(doc) if doc else None)
        return self._agents[ref]

    def usable(self, ref: Any) -> Optional[str]:
        """이 연결이 쓸 수 없는 에이전트면 까닭 한 구절, 쓸 수 있으면 None — 노드의 `agent_ref` 와 풀 구성원이 같은 판정이다."""
        from backend.agent_ids import is_reserved

        if not isinstance(ref, str) or not tasks._AGENT_ID.fullmatch(ref) or is_reserved(ref) or ref not in self.agents:
            return "not an agent enabled for this connection"
        doc, _entry = self.agent(ref)
        if doc is None:
            return "not registered in Nabla"
        if doc.get("enabled") is False:
            return "turned off in Nabla"
        return None


def model_id_of(doc: dict[str, Any]) -> str:
    """로스터 편이 도는 모델 id — `roster.node_overlay` 가 노드의 `model.id` 로 채우는 값과 같은 규칙이다."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    return str(engine.get("model_id") or doc.get("id") or "")


def no_headless(doc: dict[str, Any]) -> bool:
    """한 번 묻기(headless) argv 가 없는 터미널 전용 에이전트 — 검증기가 같은 조건으로 `transport: pty` 를 요구한다."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    return doc.get("surface") == "pty" and not engine.get("headless")


# ── 규칙 ────────────────────────────────────────────────────────────────────────────────────
def _rules(conn: dict[str, Any], team: Any) -> tuple[Optional[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """모양 · 칸 · 범위 규칙 — (정규화한 사본, 문제, 채운 칸). 입력은 고치지 않는다. 입력이 객체가 아니거나 너무 크면 사본이 None 이다."""
    ctx = _Ctx(conn)
    if not isinstance(team, dict):
        ctx.issue("schema", "The team must be a JSON object with meta, graph and policy")
        return None, ctx.issues, ctx.notes
    try:
        # 계산 칸(`base_version` 등)은 조용히 걷는다. 저장 쪽 사본과 같은 함수라 지문이 계산 칸에 흔들리지 않는다
        doc = repository_edit.clean_document(team, preserve_repository=True)
    except (TypeError, ValueError, RecursionError):
        ctx.issue("schema", "The team must be plain JSON (text keys, finite numbers)")
        return None, ctx.issues, ctx.notes
    doc.pop("source", None)
    if len(json.dumps(doc, ensure_ascii=False).encode("utf-8")) > MAX_TEAM_BYTES:
        ctx.issue("limit_exceeded", f"The team is larger than {MAX_TEAM_BYTES // 1024} KiB",
                  fix="Send a smaller team: fewer nodes or shorter role prompts")
        return None, ctx.issues, ctx.notes
    for key in doc:
        if key not in _TOP:
            ctx.issue("field_not_allowed", f"The field '{_clip(key)}' is not allowed at the top of a team draft", field=_clip(key))
    _check_meta(ctx, doc)
    _check_graph(ctx, doc)
    _check_policy(ctx, doc)
    return doc, ctx.issues, ctx.notes


def _check_meta(ctx: _Ctx, doc: dict[str, Any]) -> None:
    meta = doc.get("meta")
    if not isinstance(meta, dict):
        ctx.issue("schema", "meta must be an object with a name", field="meta")
        return
    for key in list(meta):
        if key in _META_NABLA:
            meta.pop(key)
            ctx.note(f"Nabla writes meta.{key} itself, so the value you sent was replaced", field=f"meta.{key}")
        elif key not in _META_FIELDS:
            ctx.issue("field_not_allowed", f"The field 'meta.{_clip(key)}' is not allowed in team drafts", field=f"meta.{_clip(key)}")
    name = meta.get("name")
    if not isinstance(name, str) or not name.strip():
        ctx.issue("schema", "meta.name is required: a short text name for the team", field="meta.name")
    elif len(name) > NAME_CHARS:
        ctx.issue("limit_exceeded", f"meta.name is longer than {NAME_CHARS} characters", field="meta.name")
    description = meta.get("description")
    if description is not None:
        if not isinstance(description, str):
            ctx.issue("schema", "meta.description must be text", field="meta.description")
        elif len(description) > DESCRIPTION_CHARS:
            ctx.issue("limit_exceeded", f"meta.description is longer than {DESCRIPTION_CHARS} characters", field="meta.description")
    tags = meta.get("task_tags")
    if tags is not None:
        if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
            ctx.issue("schema", "meta.task_tags must be a list of text", field="meta.task_tags")
        elif len(tags) > MAX_TAGS:
            ctx.issue("limit_exceeded", f"meta.task_tags has more than {MAX_TAGS} tags", field="meta.task_tags")
        elif any(len(t) > TAG_CHARS for t in tags):
            ctx.issue("limit_exceeded", f"A tag in meta.task_tags is longer than {TAG_CHARS} characters", field="meta.task_tags")


def _check_graph(ctx: _Ctx, doc: dict[str, Any]) -> None:
    graph = doc.get("graph")
    if not isinstance(graph, dict):
        ctx.issue("schema", "graph must be an object with nodes and final_output", field="graph")
        return
    for key in graph:
        if key not in _GRAPH_FIELDS:
            ctx.issue("field_not_allowed", f"The field 'graph.{_clip(key)}' is not allowed in team drafts", field=f"graph.{_clip(key)}")
    nodes = graph.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        ctx.issue("schema", "graph.nodes must be a list with at least one node", field="graph.nodes")
        nodes = []
    elif len(nodes) > MAX_NODES:
        ctx.issue("limit_exceeded", f"A team draft can have at most {MAX_NODES} nodes", field="graph.nodes")
    edges = graph.get("edges")
    if edges is None:
        edges = []
    elif not isinstance(edges, list):
        ctx.issue("schema", "graph.edges must be a list", field="graph.edges")
        edges = []
    elif len(edges) > MAX_EDGES:
        ctx.issue("limit_exceeded", f"A team draft can have at most {MAX_EDGES} edges", field="graph.edges")
    groups_ = graph.get("parallel_groups")
    if groups_ is not None:
        if not isinstance(groups_, list):
            ctx.issue("schema", "graph.parallel_groups must be a list", field="graph.parallel_groups")
        elif len(groups_) > MAX_GROUPS:
            ctx.issue("limit_exceeded", f"A team draft can have at most {MAX_GROUPS} parallel groups", field="graph.parallel_groups")
    for index, node in enumerate(nodes):
        _check_node(ctx, node, index)
    _check_edges(ctx, nodes, edges)


def _check_node(ctx: _Ctx, node: Any, index: int) -> None:
    if not isinstance(node, dict):
        ctx.issue("schema", "Each node must be an object", field=f"graph.nodes[{index}]")
        return
    nid = node.get("id")
    if not isinstance(nid, str) or not nid:
        ctx.issue("schema", "Each node needs a text id", field=f"graph.nodes[{index}].id")
        return
    label = _clip(nid)
    kind = node.get("kind", "agent")
    if kind == "org":
        ctx.issue("nested_team", f"Node '{label}' is an org node (a nested team), which team drafts cannot use", node=nid)
    elif kind == "agent":
        _check_agent_node(ctx, node, nid, label)
    elif kind == "function":
        _check_fields(ctx, node, nid, label, _FUNCTION_FIELDS)
    elif kind == "human":
        _check_fields(ctx, node, nid, label, _HUMAN_FIELDS)
        _check_timeout(ctx, node, nid, label)
    # 그 밖의 kind(옛 패턴 블록 · 모르는 값)는 검증기가 노드마다 거절한다


def _check_fields(ctx: _Ctx, node: dict[str, Any], nid: str, label: str, allowed: frozenset[str]) -> None:
    for key in node:
        if key not in allowed:
            ctx.issue("field_not_allowed", f"Node '{label}': the field '{_clip(key)}' is not allowed in team drafts", node=nid)


def _check_agent_node(ctx: _Ctx, node: dict[str, Any], nid: str, label: str) -> None:
    _check_fields(ctx, node, nid, label, _AGENT_FIELDS)
    if not isinstance(node.get("role_prompt"), str) or not node["role_prompt"].strip():
        ctx.issue("schema", f"Node '{label}': role_prompt is required - the instruction this node runs with", node=nid)
    doc: Optional[dict[str, Any]] = None
    entry: Optional[dict[str, Any]] = None
    ref = node.get("agent_ref")
    model = node.get("model")
    if ref is None:
        if isinstance(model, dict) and model.get("id"):
            ctx.issue("model_direct_node", f"Node '{label}' names a bare model instead of an agent", node=nid)
        else:
            ctx.issue("missing_agent", f"Node '{label}' has no agent_ref", node=nid)
    elif not isinstance(ref, str) or not tasks._AGENT_ID.fullmatch(ref):
        ctx.issue("missing_agent", f"Node '{label}': agent_ref must be the ID of an agent", node=nid)
    else:
        why = ctx.usable(ref)
        if why:
            ctx.issue("agent_not_allowed", f"Node '{label}': agent_ref is {why}", node=nid)
        else:
            doc, entry = ctx.agent(ref)
    _check_model(ctx, node, nid, label, model, doc)
    _check_permission(ctx, node, nid, label)
    _check_transport(ctx, node, nid, label, doc)
    _check_fanout(ctx, node, nid, label, entry)
    _check_timeout(ctx, node, nid, label)
    _check_pool(ctx, node, nid, label)
    _check_swarm(ctx, node.get("swarm"), f"Node '{label}': swarm", node=nid)


def _check_swarm(ctx: _Ctx, raw: Any, where: str, **at: Any) -> None:
    """스웜의 크기 — 모양은 스키마가 잰다."""
    for key, limit in MAX_SWARM.items() if isinstance(raw, dict) else ():
        if _is_int(raw.get(key)) and raw[key] > limit:
            ctx.issue("limit_exceeded", f"{where}.{key} is above the limit of {limit}", **at)
    items = raw.get("items") if isinstance(raw, dict) else None
    if isinstance(items, list) and len(items) > MAX_SWARM["max_items"]:
        ctx.issue("limit_exceeded", f"{where}.items has more than {MAX_SWARM['max_items']} pieces", **at)


def _check_model(ctx: _Ctx, node: dict[str, Any], nid: str, label: str, model: Any, doc: Optional[dict[str, Any]]) -> None:
    if model is None:
        return
    if not isinstance(model, dict):
        ctx.issue("schema", f"Node '{label}': model must be an object with id and submodel", node=nid)
        return
    for key in model:
        if key not in ("id", "submodel"):
            ctx.issue("field_not_allowed", f"Node '{label}': model.{_clip(key)} is not allowed in team drafts", node=nid)
    if doc is None:
        return                              # 견줄 에이전트가 없다 — 위에서 이미 문제로 적었다
    given = model.get("id")
    if given is None:
        # 평탄화는 최상위 키 단위 `setdefault` 라 `id` 없는 `model`(빈 객체 포함)은 로스터의 모델을 받지 못하고 실행기까지 모델 없이
        # 내려간다 — Nabla 가 채운다
        model["id"] = model_id_of(doc)
        ctx.note("Nabla set model.id to the model of this agent so that model.submodel takes effect", node=nid)
    elif given != model_id_of(doc):
        ctx.issue("model_not_in_agent", f"Node '{label}': model.id is not the model this agent runs", node=nid)


def _check_permission(ctx: _Ctx, node: dict[str, Any], nid: str, label: str) -> None:
    permission = node.get("permission")
    if permission is None:
        # 명시 없는 노드는 다노드 plan run 에서 상속 edits · 격리 full 로 돈다(`permissions.native`) — plan 상한 연결의 초안이 쓰기
        # 권한으로 돌았다(교차 검토 P1). 명시한 노드는 plan run 에서 네이티브 plan 을 받으므로(D119) 연결의 상한을 적어 두면 어느 Task
        # 권한으로 맡겨도 어댑터 권한이 그 Task 권한 이하다
        node["permission"] = ctx.max_permission
        ctx.note(f"Nabla set permission to {ctx.max_permission}, the most this connection allows", node=nid)
    elif permission == "full":
        ctx.issue("full_permission", f"Node '{label}' asks for full permission", node=nid)
    elif permission in ("plan", "edits", "research") and permissions.breadth(permission) > permissions.breadth(ctx.max_permission):
        # 조사 모드(`research`, D400)는 plan 보다 넓다 — plan 상한의 연결은 research 노드를 못 저장한다
        ctx.issue("permission_above_limit",
                  f"Node '{label}' asks for more permission than this connection allows ({ctx.max_permission})", node=nid)


def _check_transport(ctx: _Ctx, node: dict[str, Any], nid: str, label: str, doc: Optional[dict[str, Any]]) -> None:
    transport = node.get("transport")
    if transport == "pty":
        ctx.issue("transport_not_headless", f"Node '{label}' asks for a terminal (pty), but team drafts run headless only", node=nid)
        return
    if transport is None:
        node["transport"] = "headless"
        ctx.note("Nabla set transport to headless", node=nid)
    if doc is not None and no_headless(doc):
        ctx.issue("transport_not_headless", f"Node '{label}': this agent has no headless mode, and team drafts run headless only",
                  node=nid, fix="Use another agent: {agents}")


def _check_fanout(ctx: _Ctx, node: dict[str, Any], nid: str, label: str, entry: Optional[dict[str, Any]]) -> None:
    workflow = node.get("dynamic_workflow")
    effort = node.get("effort")
    declared = single.dynamic_workflow(entry) if entry else None
    if workflow is True or workflow == "on":
        ctx.issue("fanout_on", f"Node '{label}' turns on the model's own multi-agent workflow (dynamic_workflow)", node=nid)
    elif declared and isinstance(effort, str) and effort == declared["effort"]:
        ctx.issue("fanout_on", f"Node '{label}': this effort turns on the model's own multi-agent workflow", node=nid)


def _check_timeout(ctx: _Ctx, node: dict[str, Any], nid: str, label: str) -> None:
    if "timeout_seconds" not in node:
        return
    seconds = node["timeout_seconds"]
    if seconds is None:
        ctx.issue("limit_exceeded", f"Node '{label}': timeout_seconds cannot be null (no limit); the limit is {MAX_TIMEOUT}", node=nid)
    elif _is_number(seconds) and seconds > MAX_TIMEOUT:
        ctx.issue("limit_exceeded", f"Node '{label}': timeout_seconds is above the limit of {MAX_TIMEOUT}", node=nid)


def _check_pool(ctx: _Ctx, node: dict[str, Any], nid: str, label: str) -> None:
    pool = node.get("pool")
    if isinstance(pool, list) and any(ctx.usable(member) for member in pool):
        ctx.issue("agent_not_allowed", f"Node '{label}': the pool has an agent that is not enabled for this connection", node=nid)


def _check_edges(ctx: _Ctx, nodes: list[Any], edges: list[Any]) -> None:
    well_formed = True
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict) or not isinstance(edge.get("from"), str) or not isinstance(edge.get("to"), str):
            ctx.issue("schema", "Each edge needs text from and to", field=f"graph.edges[{index}]")
            well_formed = False
            continue
        label = f"{_clip(edge['from'])}->{_clip(edge['to'])}"
        for key in edge:
            if key not in _EDGE_FIELDS:
                ctx.issue("field_not_allowed", f"Edge {label}: the field '{_clip(key)}' is not allowed in team drafts", edge=label)
        transfer = edge.get("transfer")
        if transfer is None or (isinstance(transfer, dict) and "mode" not in transfer):
            # 스키마는 넘기는 방법을 꼭 적게 한다. 화면이 선을 그을 때와 같은 값을 채운다(`frontend/src/lib/graph.js`)
            edge["transfer"] = {"mode": "relay", "payload": "full", **(transfer or {})}
            ctx.note("Nabla set transfer so that the next step reads this step's answer", edge=label)
        elif not isinstance(transfer, dict):
            ctx.issue("schema", f"Edge {label}: transfer must be an object", edge=label, fix="Remove transfer; Nabla fills it in")
        spawn = edge.get("spawn")
        if isinstance(spawn, dict) and _is_int(spawn.get("max_instances")) and spawn["max_instances"] > MAX_SPAWN:
            ctx.issue("limit_exceeded", f"Edge {label}: spawn.max_instances is above the limit of {MAX_SPAWN}", edge=label)
    if not well_formed:
        return
    # 되돌림 엣지의 판정은 `graph_util` 한 곳이다(위상 판정을 여기서 다시 계산하지 않는다)
    node_ids = [n["id"] for n in nodes if isinstance(n, dict) and isinstance(n.get("id"), str)]
    for index in sorted(graph_util.loop_edge_indices(node_ids, edges)):
        edge = edges[index]
        label = f"{_clip(edge['from'])}->{_clip(edge['to'])}"
        cap = edge.get("max_iterations")
        if cap is None:
            ctx.issue("loop_unbounded", f"Edge {label} loops back without max_iterations", edge=label)
        elif _is_int(cap) and cap > MAX_LOOP:
            ctx.issue("limit_exceeded", f"Edge {label}: max_iterations is above the limit of {MAX_LOOP}", edge=label)


def _check_policy(ctx: _Ctx, doc: dict[str, Any]) -> None:
    policy = doc.get("policy")
    if policy is None:
        policy = doc["policy"] = {}
    elif not isinstance(policy, dict):
        ctx.issue("schema", "policy must be an object", field="policy")
        return
    for key in policy:
        if key not in _POLICY_FIELDS:
            ctx.issue("field_not_allowed", f"The field 'policy.{_clip(key)}' is not allowed in team drafts", field=f"policy.{_clip(key)}")
    if _is_int(policy.get("max_parallel")) and policy["max_parallel"] > MAX_PARALLEL:
        ctx.issue("limit_exceeded", f"policy.max_parallel is above the limit of {MAX_PARALLEL}", field="policy.max_parallel")
    if _is_int(policy.get("retry_per_node")) and policy["retry_per_node"] > MAX_RETRY:
        ctx.issue("limit_exceeded", f"policy.retry_per_node is above the limit of {MAX_RETRY}", field="policy.retry_per_node")
    orchestration = policy.get("orchestration")
    if isinstance(orchestration, dict):
        _check_swarm(ctx, orchestration.get("swarm"), "policy.orchestration.swarm", field="policy.orchestration.swarm")
    calls = policy.get("max_total_calls")
    if calls is None:
        policy["max_total_calls"] = DEFAULT_TOTAL_CALLS
        ctx.note(f"Nabla set policy.max_total_calls to {DEFAULT_TOTAL_CALLS}", field="policy.max_total_calls")
    elif _is_int(calls) and calls > MAX_TOTAL_CALLS:
        ctx.issue("limit_exceeded", f"policy.max_total_calls is above the limit of {MAX_TOTAL_CALLS}", field="policy.max_total_calls")


# ── 검증기 · 실행 준비 ──────────────────────────────────────────────────────────────────────
_NODE_PREFIX = re.compile(r"^(?:Node|Node id|Organization block) '([^']{1,80})'")
_EDGE_INDEX = re.compile(r"^edge\[(\d+)\]")
_LOOP_PREFIX = re.compile(r"^Loop (\S+?)->(\S+?):")
_SCHEMA_PREFIX = re.compile(r"^schema\[([^\]]*)\]")
_QUOTED = re.compile(r"'([^']{1,80})'")


def _issue_from_message(message: str, doc: dict[str, Any]) -> dict[str, Any]:
    """검증기 · 실행 준비의 문장(Nabla 가 쓴 영어 — 노드 id 를 머리에 단다)을 `schema` 문제 하나로. 머리에서 자리를 읽을 수 있으면 `where` 를 채운다."""
    where: dict[str, str] = {}
    if (m := _NODE_PREFIX.match(message)):
        where = {"node": m.group(1)}
    elif (m := _EDGE_INDEX.match(message)):
        edges = (doc.get("graph") or {}).get("edges") or []
        index = int(m.group(1))
        if index < len(edges) and isinstance(edges[index], dict):
            where = {"edge": f"{_clip(edges[index].get('from'))}->{_clip(edges[index].get('to'))}"}
    elif (m := _LOOP_PREFIX.match(message)):
        where = {"edge": f"{_clip(m.group(1))}->{_clip(m.group(2))}"}
    elif (m := _SCHEMA_PREFIX.match(message)):
        where = {"field": m.group(1).replace("/", ".")}
    return {"code": "schema", "where": where, "message": message[:600], "fix": _FIX["schema"]}


def _prepare(doc: dict[str, Any], max_permission: str) -> tuple[list[dict[str, Any]], list[str]]:
    """문서의 **사본**에 미리보기 id 와 `draft` 를 넣고 저장 때와 같은 검증 · 평탄화 · 재검증을 지난 뒤, 준비된 노드마다 러너가 어댑터에 넘길
    권한이 연결 상한 이하인지 잰다(`adapter_permission_over`) — (문제, 경고). 돌려줄 문서에는 미리보기 id 를 남기지 않는다(그 문서를 그대로
    `save_team` 에 보내도 "덮었다" 안내가 붙지 않게)."""
    from backend import run_prep

    preview = json.loads(json.dumps(doc, ensure_ascii=False))
    preview["meta"]["id"] = PREVIEW_ID
    preview["meta"]["status"] = "draft"
    prep = run_prep.prepare_structure(preview)
    if not prep.ok or not isinstance(prep.structure, dict):
        return [_issue_from_message(m, preview) for m in prep.errors], list(dict.fromkeys(prep.warnings))
    warnings = list(dict.fromkeys([*prep.warnings, *prep.flatten_warnings]))
    over = adapter_permission_over(max_permission, (prep.structure.get("graph") or {}).get("nodes") or [])
    if over is not None:
        nid, given = over
        return [{"code": "permission_above_limit", "where": {"node": nid},
                 "message": f"Node '{_clip(nid)}' would run with {given} permission, more than this connection allows ({max_permission})",
                 "fix": _FIX["permission_above_limit"]}], warnings
    return [], warnings


def _item(graph: Any, path: list[Any]) -> str:
    """스키마 오류의 자리를 규칙의 문장이 부르는 이름으로(`Node 'a'` · `a->b` · `nodes[2]`, 규칙은 같은 선을 `Edge a->b` 나 `Loop a->b` 라 부른다). 단계나 선 안이 아니면 빈 글이다."""
    if len(path) < 3 or path[0] != "graph" or path[1] not in ("nodes", "edges") or not isinstance(path[2], int):
        return ""
    entry = graph[path[1]][path[2]]
    if path[1] == "nodes" and isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
        return f"Node '{_clip(entry['id'])}'"
    if path[1] == "edges" and isinstance(entry, dict) and isinstance(entry.get("from"), str) and isinstance(entry.get("to"), str):
        return f"{_clip(entry['from'])}->{_clip(entry['to'])}"
    return f"{path[1]}[{path[2]}]"


def _shape_issues(doc: dict[str, Any], found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """규칙에 걸린 초안의 꼴 문제(D772) — 저장 때의 스키마로 함께 재서, 하나를 고쳐야 다음이 보이는 왕복을 줄인다. 규칙이 이미 말한 칸은 뺀다.
    초안의 글자만 본다. 로스터와 다른 팀을 읽는 검사(`_prepare`)는 규칙을 다 지난 뒤에만 한다 — 이 연결이 모르는 것을 문제 목록으로 알려 주지 않게."""
    from jsonschema import Draft202012Validator
    from backend.schema.validator import load_schema

    preview = json.loads(json.dumps(doc, ensure_ascii=False))
    if isinstance(preview.get("meta"), dict):
        preview["meta"].update(id=PREVIEW_ID, status="draft")
    nodes = preview["graph"].get("nodes") if isinstance(preview.get("graph"), dict) else None
    for node in nodes if isinstance(nodes, list) else ():
        if isinstance(node, dict) and node.get("kind", "agent") == "agent" and isinstance(node.get("model") or {}, dict):
            node["model"] = {"id": PREVIEW_ID, **(node.get("model") or {})}         # Nabla 가 에이전트에서 채우는 칸이다 — 채우지 못한 까닭(쓸 수 없는 에이전트)은 규칙이 말했다
    said = [" ".join([*issue["where"].values(), issue["message"]]) for issue in found]
    out = []
    for error in sorted(islice(Draft202012Validator(load_schema()).iter_errors(preview), _MAX_ISSUES), key=lambda e: [str(p) for p in e.path]):
        path = list(error.path)
        words = _QUOTED.findall(error.message) if error.validator in ("required", "additionalProperties") else [str(p) for p in path[-1:]]
        item = _item(preview.get("graph"), path)
        if not any(item in text and re.search(rf"\b{re.escape(word)}\b", text) for text in said for word in words):
            out.append(_issue_from_message(f"schema[{'/'.join(map(str, path)) or '(root)'}]: {error.message}", preview))
    return out


def evaluate(conn: dict[str, Any], team: Any) -> dict[str, Any]:
    """검증 · 저장이 **같은 함수**를 부른다. 입력을 고치지 않고 사본을 정규화해
    `{"valid", "team"(정규화한 사본 — 통과했을 때만), "errors", "warnings", "normalized"}` 를 돌려준다."""
    doc, issues, notes = _rules(conn, team)
    warnings: list[str] = []
    if doc is not None and issues:
        issues = [*issues, *_shape_issues(doc, issues)][:_MAX_ISSUES]
    elif doc is not None:
        issues, warnings = _prepare(doc, permission_limit(conn))
    return {"valid": not issues, "team": doc if not issues else None, "errors": issues, "warnings": warnings, "normalized": notes}


def next_step(valid: bool) -> str:
    return NEXT_SAVE if valid else NEXT_FIX


def validate_request(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """`POST …/teams/validate` — 저장하지 않는다. 규칙에 걸려도 200 이고 `valid: false` 와 문제 목록이 답이다."""
    body = team_compat.legacy_team_body(body)           # 옛 이름 `squad` 을 받는다(D501)
    if not isinstance(body, dict) or set(body) - {"team"}:
        raise tasks.Invalid("The body holds team")
    result = evaluate(conn, body.get("team"))
    return {**result, "next": next_step(result["valid"])}


# ── id · 지문 ───────────────────────────────────────────────────────────────────────────────
def draft_id_for(conn_id: str, request_id: str, name: Any) -> str:
    """새 초안의 id — `<이름의 짧은 ASCII 꼴>-<해시 여덟 자>`. 연결과 request_id 에서 결정론으로 짓는다(`tasks.task_id_for` 와 같은 뜻).
    `_` 를 쓰지 않아 예약 접두(`single_` · `method_` · `component_`)와 겹치지 않는다."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower() if isinstance(name, str) else "").strip("-")[:40].strip("-") or "team"
    return f"{slug}-" + hashlib.sha256(f"{conn_id}\n{request_id}".encode("utf-8")).hexdigest()[:8]


def fingerprint(doc: dict[str, Any]) -> str:
    """정규화한 문서에서 Nabla 가 쓰는 머리 칸(`id` · `version` · `created_at` · `status`)을 뺀 정규 JSON 의 sha256."""
    body = json.loads(json.dumps(doc, ensure_ascii=False))
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    for key in _META_NABLA:
        meta.pop(key, None)
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ── 소유 기록 ───────────────────────────────────────────────────────────────────────────────
#: 옛 폴더 이름 - 이 이름으로 저장된 소유 기록도 읽는다(쓰기는 새 폴더, 다음에 쓸 때 옛 파일은 지운다, D501)
LEGACY_FOLDER = "squad-drafts"


def drafts_dir() -> Path:
    return tasks.inbox_dir() / FOLDER


def _legacy_dir() -> Path:
    return tasks.inbox_dir() / LEGACY_FOLDER


def _team_id_ok(team_id: Any) -> bool:
    if not isinstance(team_id, str) or safepath.reserved_device_name(team_id):
        return False
    try:
        storage._check_sid(team_id)
    except ValueError:
        return False
    return True


def _record_path(team_id: Any) -> Optional[Path]:
    return safepath.child(drafts_dir(), team_id, ".json") if _team_id_ok(team_id) else None


def _legacy_record_path(team_id: Any) -> Optional[Path]:
    return safepath.child(_legacy_dir(), team_id, ".json") if _team_id_ok(team_id) else None


def _read_record(team_id: Any) -> Optional[dict[str, Any]]:
    rec = tasks._read_obj(_record_path(team_id)) or tasks._read_obj(_legacy_record_path(team_id))
    if rec is None or rec.get("team_id") != team_id or not isinstance(rec.get("connection"), str):
        return None
    return rec


def _records() -> list[dict[str, Any]]:
    """새 폴더의 기록과 아직 옮기지 않은 옛 폴더의 기록 - 같은 id 가 둘이면 새 폴더가 이긴다."""
    found: dict[str, dict[str, Any]] = {}
    for folder in (_legacy_dir(), drafts_dir()):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            rec = tasks._read_obj(path)
            if rec is not None and rec.get("team_id") == path.stem and isinstance(rec.get("connection"), str):
                found[path.stem] = rec
    return [found[key] for key in sorted(found)]


def _team_path(team_id: Any) -> Optional[Path]:
    """초안이 저장되는 자리 `structures/<id>.json`."""
    return safepath.child(storage.structures_dir(), team_id, ".json") if _team_id_ok(team_id) else None


def _occupied(team_id: Any) -> bool:
    """그 자리에 무엇이든 있다 — 초안으로 읽히는지도, 링크가 어디를 가리키는지도 묻지 않는다. 저장(`storage.save_structure`)이 덮어쓸 바로 그
    이름(같은 `_check_sid` 를 지났다)을 링크를 따라가지 않고 본다 — 폴더 밖이나 없는 곳을 가리키는 링크도 사람이 둔 것이다."""
    return _team_id_ok(team_id) and os.path.lexists(storage.structures_dir() / f"{team_id}.json")


def _load_team(team_id: Any) -> Optional[dict[str, Any]]:
    """`structures/<id>.json` 한 편 — 초안은 늘 그 이름으로 저장되므로 전량을 읽는 `storage.get_structure` 를 돌지 않는다. 연결은 그 자리에 일반
    파일만 쓰므로 링크(폴더 안을 가리켜도, WSL 이 만든 것도)는 따라 읽지 않는다 — 그 초안은 사람의 것이다(`_occupied`)."""
    path = _team_path(team_id)
    if path is None or os.path.islink(path) or not os.path.isfile(path):
        return None
    doc = storage._structure_file(path)
    return doc if doc is not None and doc["meta"]["id"] == team_id else None


def _classify(rec: dict[str, Any], conn_id: Any) -> tuple[str, Optional[dict[str, Any]]]:
    """(소유 판정, 지금 팀 문서). 판정은 `ownership` 의 넷이다 — 문서는 읽은 김에 같이 돌려준다. 자리에 파일이 있는데 초안으로 읽히지 않으면
    (사람이 고치다 JSON 이나 meta 를 깨뜨렸다 — 연결은 그런 파일을 쓰지 않는다) 문서 없이 `changed_by_person` 이다."""
    if rec.get("connection") != conn_id:
        return "other", None
    doc = _load_team(rec["team_id"])
    if doc is None:
        return ("changed_by_person" if _occupied(rec["team_id"]) else "none"), None
    if (doc.get("meta") or {}).get("status") != "draft" or repository_edit.version_of(doc) != rec.get("version"):
        return "changed_by_person", doc
    return "draft", doc


def ownership(conn_id: Any, team_id: Any) -> str:
    """`draft`(이 연결의 초안) · `changed_by_person`(사람이 고쳐 더는 이 연결의 것이 아니다) · `other`(다른 연결의 초안) · `none`
    (기록이 없거나 팀 파일이 없다)."""
    rec = _read_record(team_id)
    return "none" if rec is None else _classify(rec, conn_id)[0]


def current_version(team_id: Any) -> Optional[str]:
    """저장된 팀 문서의 **지금** 판(`repository_edit.version_of`) - 소유 기록의 `version` 을 적을 때와 같은 입력(저장된 문서 그대로)으로 잰다. 팀 파일이 없으면 None.
    실행 요청(D472)은 요청 때 이 값을 적고 승인 때 · run 을 만드는 자리에서 다시 견준다 - 평탄화 · 준비를 지난 문서로 재면 늘 달라지므로 그 문서로는 재지 않는다."""
    doc = _load_team(team_id)
    return repository_edit.version_of(doc) if doc is not None else None


def _write_record(rec: dict[str, Any]) -> None:
    path = _record_path(rec["team_id"])
    if path is None:                        # 이 모듈이 지은 id 뿐이라 오지 않는다 — 오면 쓰지 않는다
        raise tasks.Invalid("Invalid team ID")
    atomic_io.write_json(path, rec)


def _drop_stale(team_ids: list[str]) -> None:
    """팀 파일이 사라진 기록을 지운다 — **`inbox/.lock` 을 쥔 채** 부른다. 지우기 직전에 한 번 더 확인한다(그 사이 저장이 끝났을 수 있다)."""
    for team_id in team_ids:
        if not _occupied(team_id):
            for path in (_record_path(team_id), _legacy_record_path(team_id)):
                if path is not None:
                    atomic_io.unlink(path, missing_ok=True)


def _mine(conn_id: str, *, locked: bool = False) -> list[tuple[dict[str, Any], str, Optional[dict[str, Any]]]]:
    """이 연결의 소유 기록과 그 판정 · 팀 문서 — 만든 시각 순. 팀 파일이 사라진 기록은 걷고 건너뛴다. 잠금을 쥔 호출자(`save`)는
    `locked=True` 로 부른다 — 잠금은 재진입하지 않는다."""
    rows = [(rec, *_classify(rec, conn_id)) for rec in _records() if rec.get("connection") == conn_id]
    stale = [rec["team_id"] for rec, state, _doc in rows if state == "none"]
    if stale and locked:
        _drop_stale(stale)
    elif stale:
        with tasks._lock():
            _drop_stale(stale)
    rows = [row for row in rows if row[1] != "none"]
    rows.sort(key=lambda row: (str(row[0].get("created_at") or ""), row[0]["team_id"]))
    return rows


# ── 연결 확인 ───────────────────────────────────────────────────────────────────────────────
def connection_for(conn_id: Any) -> dict[str, Any]:
    """초안 라우트가 먼저 거는 확인 — 없으면 404, 철회됐으면 403, 그 연결 종류가 켤 수 없거나(`local` · `personal` 만, D472) `can.team_drafts` 가 꺼졌으면 403.
    다리의 확인과 별개로 서버도 같은 것을 다시 잰다(연결을 껐을 때 화면 밖의 호출도 바로 멈추게)."""
    conn = tasks.get_connection(conn_id)
    if conn is None:
        raise tasks.NotFound("Connection not found. Create it in Nabla first (nabla connections add)")
    if conn.get("revoked_at"):
        raise tasks.Forbidden("This connection was revoked in Nabla")
    if not groups.capability_on(conn.get("can"), conn.get("kind"), CAPABILITY):
        raise tasks.Forbidden("This connection cannot draft teams. A person can turn it on in Nabla (nabla connections add --team-drafts)")
    return conn


# ── 읽기 ────────────────────────────────────────────────────────────────────────────────────
def _agents_of(doc: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for node in (doc.get("graph") or {}).get("nodes") or []:
        if not isinstance(node, dict):
            continue
        members = node.get("pool") if isinstance(node.get("pool"), list) else []
        for agent in (node.get("agent_ref"), *members):
            if isinstance(agent, str) and agent not in out:
                out.append(agent)
    return out


def _shape(doc: dict[str, Any], max_permission: Optional[str] = None) -> dict[str, Any]:
    """사람의 팀을 바깥 에이전트에게 보이는 **모양** — 역할 지시 · 사람 노드의 글 · 페르소나 · 루브릭 · 스킬 이름은 싣지 않는다.
    `max_permission`(연결의 권한 상한)을 주면 권한을 안 적은 에이전트 노드에 그 값이 보인다 — 이 연결로 맡기면 그 권한으로 돈다
    (`tasks.cap_team_nodes` 가 run 을 시작할 때 채운다. 팀 파일은 그대로다)."""
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    nodes = []
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        item: dict[str, Any] = {"id": node.get("id"), "kind": node.get("kind", "agent")}
        for key in ("agent_ref", "effort", "permission", "transport", "is_template", "pool"):
            if key in node:
                item[key] = node[key]
        given = node.get("permission")
        if max_permission is not None and item["kind"] == "agent" and (not isinstance(given, str) or given not in permissions.LEVELS):
            item["permission"] = max_permission
        if isinstance(node.get("role"), dict) and "title" in node["role"]:
            item["role"] = {"title": node["role"]["title"]}
        if isinstance(node.get("model"), dict) and "submodel" in node["model"]:
            item["model"] = {"submodel": node["model"]["submodel"]}
        if isinstance(node.get("swarm"), dict):
            item["swarm"] = _swarm_shape(node["swarm"])
        nodes.append(item)
    edges = [{key: edge[key] for key in ("from", "to", "condition", "spawn", "max_iterations") if key in edge}
             for edge in graph.get("edges") or [] if isinstance(edge, dict)]
    out_graph: dict[str, Any] = {"nodes": nodes, "edges": edges}
    if "final_output" in graph:
        out_graph["final_output"] = graph["final_output"]
    policy = dict(doc["policy"]) if isinstance(doc.get("policy"), dict) else {}
    orchestration = policy.get("orchestration")
    if isinstance(orchestration, dict) and isinstance(orchestration.get("swarm"), dict):
        policy["orchestration"] = {**orchestration, "swarm": _swarm_shape(orchestration["swarm"])}
    return {"meta": {key: meta[key] for key in ("id", "name", "description", "status") if key in meta},
            "graph": out_graph, "policy": policy}


def _swarm_shape(raw: dict[str, Any]) -> dict[str, Any]:
    """스웜의 모양 — 사람이 적어 둔 조각의 글은 싣지 않는다."""
    return {k: v for k, v in raw.items() if k != "items"}


def _draft_fit(conn: dict[str, Any], doc: dict[str, Any], *, full: bool) -> Optional[str]:
    """이 초안이 지금도 이 연결에 맞는가 — 맞으면 None, 아니면 까닭 문장. 규칙(범위 · 칸)은 늘 잰다. `full` 이면 **저장된 문서 그대로**(러너가
    읽을 문서 — 규칙이 채우는 칸을 채운 사본이 아니다) 검증 · 실행 준비를 지나고 노드마다 실제 어댑터 권한이 연결 상한 이하인지 잰다. 권한
    칸이 빈 채 저장된 초안은 여기서 걸린다. `full` 이 아니면 규칙만 잰다(검증기 · 실행 준비를 돌지 않는다)."""
    _doc, issues, _notes = _rules(conn, doc)
    if not issues and full:
        issues, _warnings = _prepare(doc, permission_limit(conn))
    if not issues:
        return None
    return f"This team draft no longer fits this connection ({issues[0]['code']}). Fix it and save it again with save_team"


def _allowed_why(conn: dict[str, Any], team_id: str, doc: dict[str, Any], *, full: bool) -> Optional[str]:
    """사람이 허락한 팀(`allow.teams`)을 이 연결이 지금 맡길 수 있는가 — 맡길 수 있으면 None, 아니면 거절 문장(`tasks.TaskError` 의 글).
    위임(`tasks.check_scope`)과 같은 판정이다. `full` 이면 위임처럼 팀을 준비해(중첩 팀 포함) 노드마다 재고, 아니면 저장된 파일의 최상위
    노드만 상한과 견준다(목록용 빠른 판정 — 중첩 팀 안의 노드는 위임 때 잰다). personal 연결은 위임하지 못하고 자기 초안의 실행만 청하므로(D472)
    범위 안이어도 늘 거절 문장이다(`PERSONAL_OWN_DRAFTS_ONLY`)."""
    limit = permission_limit(conn)
    try:
        if full:
            tasks._check_team(team_id, limit)
        else:
            tasks.check_team_nodes([n for n in (doc.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)], limit)
    except tasks.TaskError as exc:
        return str(exc)
    return PERSONAL_OWN_DRAFTS_ONLY if conn.get("kind") == "personal" else None


def _row(team_id: str, doc: dict[str, Any], source: str, delegable: bool, why: Optional[str] = None,
         base_version: Optional[str] = None) -> dict[str, Any]:
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    row: dict[str, Any] = {
        "team_id": team_id, "name": meta.get("name") or team_id, "description": meta.get("description") or "",
        "status": meta.get("status"), "source": source, "delegable": delegable,
        "nodes": len([n for n in (doc.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]),
        "agents": _agents_of(doc)}
    if why:
        row["why"] = why
    if base_version:
        row["base_version"] = base_version
    return row


def list_for(conn: dict[str, Any]) -> dict[str, Any]:
    """`GET …/teams` — 맡길 수 있는 팀. 순서는 사람이 허락한 팀(`allow.teams` 순) → 이 연결의 초안(만든 시각 순) → 사람이 고친 초안. 없거나
    못 읽는 허락된 팀은 건너뛰고, 사람이 깨뜨려 못 읽는 초안은 사람이 고친 초안으로 보인다(이름 대신 id). 초안의 `delegable` 은 규칙만 잰 값이다(위임 때는 검증기 · 실행 준비까지 다시 잰다). 사람이 허락한 팀의 `delegable`
    도 같은 뜻이다 — 저장된 파일의 최상위 노드가 명시한 권한만 연결의 상한과 견주고(중첩 팀 안의 노드는 위임 때 잰다), 넘으면 `why` 가 말한다."""
    conn_id = conn.get("id")
    allowed_ids = [t for t in (conn.get("allow") or {}).get("teams") or [] if isinstance(t, str)]
    mine = _mine(conn_id) if isinstance(conn_id, str) else []
    drafts = [(rec, doc) for rec, state, doc in mine if state == "draft"]
    draft_ids = {rec["team_id"] for rec, _doc in drafts}
    rows: list[dict[str, Any]] = []
    for team_id in allowed_ids:
        if team_id in draft_ids:
            continue                         # 이 연결의 초안이면 초안으로 한 번만 보인다
        doc = storage.get_structure(team_id)
        if doc is not None:
            why = _allowed_why(conn, team_id, doc, full=False)
            rows.append(_row(team_id, doc, "allowed", why is None, why))
    for rec, doc in drafts:
        why = _draft_fit(conn, doc, full=False)
        rows.append(_row(rec["team_id"], doc, "draft", why is None, why, repository_edit.version_of(doc)))
    for rec, state, doc in mine:
        if state == "changed_by_person" and rec["team_id"] not in allowed_ids:
            rows.append(_row(rec["team_id"], doc or {}, "changed_by_person", False, CHANGED_WHY))
    return {"teams": rows, "drafts": {"count": len(drafts), "max": MAX_DRAFTS},
            "next": NEXT_LIST_PERSONAL if conn.get("kind") == "personal" else NEXT_LIST}


def get_for(conn: dict[str, Any], team_id: Any) -> dict[str, Any]:
    """`GET …/teams/{team_id}` — 이 연결의 초안은 저장한 문서 그대로(`base_version` 과 함께), 사람이 허락했거나 사람이 고친 팀은 **모양**만.
    사람이 허락한 팀의 `delegable` 은 위임과 같은 판정(권한 상한 포함 — `tasks.check_scope`)이고 안 되면 `why` 가 까닭을 말한다. 그 팀의 노드에
    권한이 비어 있으면 이 연결의 상한이 보인다(맡기면 그 권한으로 돈다). 그 연결의 초안도 아니고 `allow.teams` 에도 없는 팀(다른 연결의
    초안 포함)과 파일이 없는 팀은 404 다."""
    conn_id = conn.get("id")
    state = ownership(conn_id, team_id)
    if state == "draft":
        doc = _load_team(team_id)
        if doc is not None:
            clean = repository_edit.clean_document(doc)
            why = _draft_fit(conn, clean, full=True)
            out = {"team_id": team_id, "source": "draft", "delegable": why is None,
                   "base_version": repository_edit.version_of(doc), "team": clean}
            if why:
                out["why"] = why
            return out
    allowed = team_id in ((conn.get("allow") or {}).get("teams") or [])
    if allowed or state == "changed_by_person":
        # 사람이 고친 초안은 소유 판정이 본 그 자리만 읽는다 — 링크를 따라가거나 같은 id 의 다른 파일을 읽지 않고, 초안으로 읽히지 않으면 목록의
        # 줄처럼 빈 모양으로 답한다
        if allowed:
            doc = storage.get_structure(team_id) if _team_id_ok(team_id) else None
        else:
            doc = _load_team(team_id) or {}
        if doc is not None:
            why = _allowed_why(conn, team_id, doc, full=True) if allowed else CHANGED_WHY
            out = {"team_id": team_id, "source": "allowed" if allowed else "changed_by_person", "delegable": allowed and why is None,
                   "team": _shape(doc, max_permission=permission_limit(conn) if allowed else None)}
            if why:
                out["why"] = why
            return out
    raise tasks.NotFound(TEAM_NOT_FOUND)


# ── 위임 ────────────────────────────────────────────────────────────────────────────────────
def check_delegable(conn: dict[str, Any], team_id: Any) -> None:
    """`tasks.check_scope` 의 팀 갈래 — `allow.teams` 밖인 팀이 이 연결의 살아 있는 초안이면 통과시키고 아니면 403. 초안이면 능력이 지금도 켜져
    있어야 하고 규칙을 다시 잰다(저장 뒤 사람이 `allow.agents` 를 좁혔을 수 있다). 저장된 문서 그대로 준비해 노드마다 러너가 넘길 어댑터 권한이
    연결 상한 이하인지도 잰다 — 위임과 시작 직전(`recheck_connection`)이 모두 여기를 지난다. 초안도 아닌 팀의 문장은 예전 그대로다."""
    conn_id = conn.get("id")
    state = ownership(conn_id, team_id) if isinstance(conn_id, str) else "none"
    if state == "changed_by_person":
        raise tasks.Forbidden("A person changed this team draft in Nabla, so this connection cannot run it until a person "
                              "enables it for the connection")
    doc = _load_team(team_id) if state == "draft" else None
    if doc is None:
        raise tasks.Forbidden(NOT_ENABLED)
    if not groups.capability_on(conn.get("can"), conn.get("kind"), CAPABILITY):
        raise tasks.Forbidden("This connection can no longer run its team drafts. A person can turn team drafts on in Nabla")
    why = _draft_fit(conn, doc, full=True)
    if why:
        raise tasks.Forbidden(why)


# ── 저장 ────────────────────────────────────────────────────────────────────────────────────
def _parse_save(body: Any) -> dict[str, Any]:
    body = team_compat.legacy_team_body(body)           # 옛 이름 `squad` · `squad_id` 를 받는다(D501)
    if not isinstance(body, dict) or set(body) - set(_SAVE_FIELDS):
        raise tasks.Invalid("The body holds request_id, team, team_id and base_version")
    request_id = body.get("request_id")
    if not isinstance(request_id, str) or not tasks._REQUEST_ID.fullmatch(request_id):
        raise tasks.Invalid("request_id must be 1-128 letters, digits, underscores or hyphens")
    team_id = body.get("team_id")
    if team_id is not None and not _team_id_ok(team_id):
        raise tasks.Invalid("Team IDs are letters, Hangul, digits, hyphens, underscores or dots")
    base_version = body.get("base_version")
    if base_version is not None and (not isinstance(base_version, str) or not _BASE_VERSION.fullmatch(base_version)):
        raise tasks.Invalid("base_version must be the 64-character value from get_team")
    if team_id is not None and base_version is None:
        raise tasks.Invalid("base_version is required to update a draft")
    if team_id is None and base_version is not None:
        raise tasks.Invalid("base_version goes with team_id - give both to update a draft, or neither to save a new one")
    return {"request_id": request_id, "team": body.get("team"), "team_id": team_id, "base_version": base_version}


def _rejected_by_storage(exc: ValueError) -> DraftRejected:
    """`storage.save_structure` 의 거절(검증기 · 예약 접두 · Repository 부착 검사)은 `schema` 문제 하나로 — 문장은 Nabla 가 쓴 영어다."""
    return DraftRejected([{"code": "schema", "where": {}, "message": str(exc)[:600], "fix": _FIX["schema"]}])


def _saved_body(conn: dict[str, Any], team_id: str, doc: dict[str, Any], *, created: bool, normalized: list[dict[str, Any]],
                warnings: list[str]) -> dict[str, Any]:
    """`next` 는 연결 종류별이다 - local 은 `delegate_task` 로 바로 돌리고, personal 은 사람에게 물은 뒤 `request_team_run` 으로 청한다(D472)."""
    return {"saved": True, "created": created, "team_id": team_id, "base_version": repository_edit.version_of(doc),
            "status": "draft", "name": doc["meta"].get("name"), "normalized": normalized, "warnings": warnings,
            "next": NEXT_REQUEST_RUN if conn.get("kind") == "personal" else NEXT_DELEGATE}


def _replay(conn: dict[str, Any], rec: dict[str, Any], doc: dict[str, Any], team: Any) -> dict[str, Any]:
    """같은 요청의 재시도 — 쓰지 않고 지금 저장본으로 처음 응답과 같은 꼴을 돌려준다(`created: false`). 채운 칸과 경고는 지금의 규칙으로 다시
    잰다(저장본이 바뀌지 않았으므로 처음과 같다. 그 사이 범위가 좁아져 통과하지 못해도 이미 저장된 요청의 재시도는 거절하지 않는다)."""
    result = evaluate(conn, team)
    return _saved_body(conn, rec["team_id"], doc, created=False, normalized=result["normalized"], warnings=result["warnings"])


def _audit(conn_id: str, team_id: str, *, created: bool) -> None:
    from backend import audit

    audit.record("team_draft_saved", "Team draft saved" if created else "Team draft updated", connection=conn_id,
                 detail={"team_id": team_id}, data_root=storage.root())


def save(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """`POST …/teams` — 새 초안 만들기(`team_id` 없음)와 고치기(`team_id` + `base_version`). 읽고-고치고-쓰기는 `inbox/.lock` 아래다."""
    req = _parse_save(body)
    with tasks._lock():
        return _create(conn, req) if req["team_id"] is None else _update(conn, req)


def _count_drafts(conn_id: str) -> int:
    """이 연결이 지금 고칠 수 있는 초안의 수 — 사람이 고친 초안은 사람의 팀이라 세지 않는다. `inbox/.lock` 을 쥔 채 부른다."""
    return sum(1 for _rec, state, _doc in _mine(conn_id, locked=True) if state == "draft")


def _normalized_fingerprint(conn: dict[str, Any], team: Any) -> Optional[str]:
    """요청의 팀을 정규화한 사본의 지문 — 규칙에 걸려도 사본이 있으면 지문이 있다(같은 요청의 재시도를 규칙 변화와 가르기 위해)."""
    doc, _issues, _notes = _rules(conn, team)
    return fingerprint(doc) if doc is not None else None


def _create(conn: dict[str, Any], req: dict[str, Any]) -> dict[str, Any]:
    conn_id, request_id = conn["id"], req["request_id"]
    prior = next((r for r in _records() if r.get("connection") == conn_id and r.get("created_request_id") == request_id), None)
    if prior is not None:
        state, current = _classify(prior, conn_id)
        if state == "changed_by_person":
            raise tasks.Forbidden(CHANGED_BY_PERSON)
        if state == "draft":
            if _normalized_fingerprint(conn, req["team"]) != prior.get("fingerprint"):
                raise tasks.Conflict(REQUEST_REUSED)
            return _replay(conn, prior, current, req["team"])
        _drop_stale([prior["team_id"]])         # 사람이 지운 초안의 기록 — 걷고 이 요청을 새 저장으로 받는다
    if _count_drafts(conn_id) >= MAX_DRAFTS:
        raise tasks.Conflict(DRAFT_LIMIT)
    meta = req["team"].get("meta") if isinstance(req["team"], dict) else None
    team_id = draft_id_for(conn_id, request_id, meta.get("name") if isinstance(meta, dict) else None)    # 이름이 틀려도 id 는 지을 수 있다
    if _occupied(team_id) or storage.get_structure(team_id) is not None:
        raise tasks.Conflict("A team with this ID already exists. Use a new request_id")
    result = evaluate(conn, req["team"])
    if not result["valid"]:
        raise DraftRejected(result["errors"], result["warnings"], result["normalized"])
    doc = result["team"]
    now = tasks._now()
    doc["meta"].update(id=team_id, status="draft", version=1, created_at=now)
    try:
        saved = storage.save_structure(doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    except repository_edit.DocumentConflict:
        raise tasks.Conflict("A team with this ID already exists. Use a new request_id") from None
    except ValueError as exc:
        raise _rejected_by_storage(exc) from None
    _write_record({"schema": SCHEMA, "team_id": team_id, "connection": conn_id, "created_request_id": request_id,
                   "last_request_id": request_id, "fingerprint": fingerprint(doc),
                   "version": repository_edit.version_of(saved), "created_at": now, "updated_at": now})
    _audit(conn_id, team_id, created=True)
    return _saved_body(conn, team_id, saved, created=True, normalized=result["normalized"], warnings=result["warnings"])


def _update(conn: dict[str, Any], req: dict[str, Any]) -> dict[str, Any]:
    conn_id, team_id = conn["id"], req["team_id"]
    rec = _read_record(team_id)
    state, current = _classify(rec, conn_id) if rec is not None else ("none", None)
    if state == "changed_by_person":
        raise tasks.Forbidden(CHANGED_BY_PERSON)
    if state != "draft":
        raise tasks.NotFound(TEAM_NOT_FOUND)             # 다른 연결의 초안 · 기록 없음 · 파일 없음 — 있다는 것도 드러내지 않는다
    if rec.get("last_request_id") == req["request_id"] and _normalized_fingerprint(conn, req["team"]) == rec.get("fingerprint"):
        return _replay(conn, rec, current, req["team"])
    if req["base_version"] != repository_edit.version_of(current):
        raise tasks.Conflict(STALE_DRAFT)
    result = evaluate(conn, req["team"])
    if not result["valid"]:
        raise DraftRejected(result["errors"], result["warnings"], result["normalized"])
    doc = result["team"]
    now = tasks._now()
    old_meta = current.get("meta") or {}
    version = old_meta.get("version")
    doc["meta"].update(id=team_id, status="draft", version=(version if _is_int(version) else 1) + 1,
                       created_at=old_meta.get("created_at") or rec.get("created_at") or now)
    try:
        saved = storage.save_structure(doc, base_version=req["base_version"])
    except repository_edit.DocumentConflict:
        raise tasks.Conflict(STALE_DRAFT) from None
    except ValueError as exc:
        raise _rejected_by_storage(exc) from None
    rec.update(last_request_id=req["request_id"], fingerprint=fingerprint(doc),
               version=repository_edit.version_of(saved), updated_at=now)
    _write_record(rec)
    _audit(conn_id, team_id, created=False)
    return _saved_body(conn, team_id, saved, created=False, normalized=result["normalized"], warnings=result["warnings"])
