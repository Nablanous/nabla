"""이전 squad 호출과 저장 문서의 호환 경계.

문서마다 정해진 칸만 사본에서 바꾼다. 사용자가 쓴 내용과 run 기록은 그대로 둔다.
외부 호출 별칭은 모든 클라이언트 전환 후 별도 결정으로 걷는다. 저장 자료 읽기에는 만료일이 없다.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping, Optional

# RFC 9745, 2026-12-13 UTC
DEPRECATION_HEADER = "@1797120000"

log = logging.getLogger("nabla.deprecation")
_warned: set[str] = set()

# 원격 OAuth도 새 이름과 옛 별칭에 같은 권한을 적용한다. 제거할 옛 철자는 이 잎 모듈에 모은다(D501).
MCP_TOOL_ALIASES = {"list_squads": "list_teams", "get_squad": "get_team", "validate_squad": "validate_team",
                    "save_squad": "save_team", "request_squad_run": "request_team_run"}
REST_ROUTE_ALIASES = {
    "/api/engine/squads": "/api/engine/teams",
    "/api/engine/squads/{squad_id}": "/api/engine/teams/{team_id}",
    "/api/engine/squad-limits": "/api/engine/team-limits",
    "/api/connections/{conn_id}/engine/squads": "/api/connections/{conn_id}/engine/teams",
    "/api/connections/{conn_id}/engine/squads/{squad_id}/run-requests": "/api/connections/{conn_id}/engine/teams/{team_id}/run-requests",
    "/api/connections/{conn_id}/squads": "/api/connections/{conn_id}/teams",
    "/api/connections/{conn_id}/squads/{squad_id}": "/api/connections/{conn_id}/teams/{team_id}",
    "/api/connections/{conn_id}/squads/validate": "/api/connections/{conn_id}/teams/validate",
    "/api/connections/{conn_id}/squads/{squad_id}/run-requests": "/api/connections/{conn_id}/teams/{team_id}/run-requests",
}


def warn_once(old: str, new: str) -> None:
    """옛 이름이 쓰였다는 경고 - 이름마다 프로세스당 한 번(로그가 폴링으로 넘치지 않게). 시험은 `_warned` 를 비워 다시 본다."""
    if old in _warned:
        return
    _warned.add(old)
    log.warning("%s is deprecated - use %s", old, new)


def deprecation_headers(successor: Optional[str] = None) -> dict[str, str]:
    """옛 라우트의 응답에 얹는 머리 - `Deprecation`(RFC 9745) 과, 새 주소가 있으면 `Link: <새 주소>; rel="successor-version"`."""
    headers = {"Deprecation": DEPRECATION_HEADER}
    if successor:
        headers["Link"] = f'<{successor}>; rel="successor-version"'
    return headers


def _moved(doc: Mapping[str, Any], old: str, new: str) -> dict[str, Any]:
    """얕은 사본에서 `old` 키를 `new` 로 옮긴다. 둘 다 있으면 새 키가 이긴다(옛 키는 버린다)."""
    out = dict(doc)
    if old in out:
        value = out.pop(old)
        out.setdefault(new, value)
    return out


# ── 저장된 문서 읽기(옛 키 → 새 키) ───────────────────────────────────────────────────────────
def upgrade_assignee(assignee: Any) -> Any:
    """Task 의 맡을 쪽 `{agent_id}` / `{squad_id}` → `{team_id}`."""
    return _moved(assignee, "squad_id", "team_id") if isinstance(assignee, dict) else assignee


def canonical_reason(reason: Any) -> Any:
    """공개 응답의 옛 승인 사유도 내부에서는 새 코드로 판정한다."""
    return "team_changed" if reason == "squad_changed" else reason


def upgrade_task(task: Any) -> Any:
    """`inbox/tasks/*.json` 한 편 - 맡을 쪽 · 계획의 팀 · 실행 요청의 판 · 승인이 닫힌 까닭 · 경로 캐시와 실행 설정의 팀 id."""
    if not isinstance(task, dict):
        return task
    out = dict(task)
    if "assignee" in out:
        out["assignee"] = upgrade_assignee(out["assignee"])
    out = _moved(out, "plan_squad_id", "plan_team_id")
    out = _moved(out, "squad_version", "team_version")
    for key in ("route", "execution"):
        if isinstance(out.get(key), dict):
            out[key] = upgrade_id_key(out[key])
            if out[key].get("mode") == "squad":
                out[key]["mode"] = "team"
    if isinstance(out.get("approval"), dict) and out["approval"].get("reason") == "squad_changed":
        out["approval"] = {**out["approval"], "reason": canonical_reason(out["approval"]["reason"])}
    return out


def upgrade_connection(conn: Any) -> Any:
    """`inbox/connections/*.json` 한 편(또는 연결 만들기 · 고치기 본문) - 능력 `can.squad_drafts` · 허락한 팀 `allow.squads`."""
    if not isinstance(conn, dict):
        return conn
    out = dict(conn)
    if isinstance(out.get("can"), dict):
        out["can"] = _moved(out["can"], "squad_drafts", "team_drafts")
    if isinstance(out.get("allow"), dict):
        out["allow"] = _moved(out["allow"], "squads", "teams")
    return out


def connection_response(conn: dict[str, Any]) -> dict[str, Any]:
    """연결 권한을 판정하거나 저장한 뒤 공개 응답에만 옛 이름을 병기한다."""
    out = dict(conn)
    for field, key, alias in (("can", "team_drafts", "squad_drafts"), ("allow", "teams", "squads")):
        section = conn.get(field)
        if isinstance(section, dict) and key in section:
            out[field] = {**section, alias: section[key]}
    return out


def upgrade_id_key(doc: Any) -> Any:
    """`squad_id` 한 칸을 가진 작은 문서 - 담당 업무의 `follow_up` · Task 만들기 본문 · 보고에서 위임 본문 `{agent_id|squad_id}` → `team_id`."""
    return _moved(doc, "squad_id", "team_id") if isinstance(doc, dict) else doc


def upgrade_personal_agent(agent: Any) -> Any:
    """`inbox/personal/*.json` - 담당 업무(`duties[]`)의 `follow_up`."""
    if not isinstance(agent, dict) or not isinstance(agent.get("duties"), list):
        return agent
    out = dict(agent)
    out["duties"] = [{**duty, "follow_up": upgrade_id_key(duty.get("follow_up"))}
                     if isinstance(duty, dict) and isinstance(duty.get("follow_up"), dict) else duty
                     for duty in agent["duties"]]
    return out


def upgrade_draft_record(rec: Any) -> Any:
    """`inbox/squad-drafts/<id>.json`(옛 폴더) 소유 기록 → `team_id`."""
    return _moved(rec, "squad_id", "team_id") if isinstance(rec, dict) else rec


_BY_FOLDER = {"connections": upgrade_connection, "tasks": upgrade_task, "personal": upgrade_personal_agent,
              "team-drafts": upgrade_draft_record, "squad-drafts": upgrade_draft_record}


def upgrade_by_folder(path: Path, doc: Any) -> Any:
    """`inbox/<폴더>/*.json` 을 읽는 한 자리(`tasks._read_obj`)가 폴더 이름으로 문서를 새 이름으로 바꾼다 - 그 폴더를 읽는 모든 코드가 같은 값을 본다."""
    fn = _BY_FOLDER.get(path.parent.name)
    return fn(doc) if fn is not None else doc


# ── 해시 · 지문 입력 ─────────────────────────────────────────────────────────────────────────
def hash_assignee(assignee: Any) -> Any:
    """D501 전후 모두 저장 지문은 team_id 를 썼다. 지문 입력에는 별칭을 싣지 않는다."""
    return upgrade_assignee(assignee)


# ── 옛 이름으로 오는 요청 · 옛 이름으로 가는 응답(옛 라우트 · 옛 MCP 도구) ─────────────────────────
def legacy_team_body(body: Any) -> Any:
    """옛 라우트 · 도구의 본문 **최상위** 키 `squad` / `squad_id` → `team` / `team_id`(둘 다 오면 새 이름이 이긴다). 안쪽 문서는 건드리지 않는다."""
    if not isinstance(body, dict):
        return body
    return _moved(_moved(body, "squad", "team"), "squad_id", "team_id")


#: 옛 라우트 · 도구의 응답에서 최상위(와 목록 행 · 맡을 쪽)에 되살리는 옛 키
_RESPONSE_KEYS = {"team_id": "squad_id", "teams": "squads", "team": "squad", "team_version": "squad_version",
                  "team_changed": "squad_changed", "team_name": "squad_name", "team_version_now": "squad_version_now",
                  "plan_team_id": "plan_squad_id"}


def response_aliases(obj: Any, *, nested: tuple[str, ...] = ()) -> Any:
    """공개 응답의 알려진 칸에만 옛 키를 더한다. 새 값이 이기며 사용자 글·팀 문서 안쪽은 건드리지 않는다(D501)."""
    if not isinstance(obj, dict):
        return obj
    out = dict(obj)
    for key in nested:
        if isinstance(out.get(key), dict):
            out[key] = response_aliases(out[key])
    for canonical, legacy in _RESPONSE_KEYS.items():
        if canonical in out:
            out[legacy] = out[canonical]
    # 값 하나에 두 철자를 담을 수 없다. 옛 소비자가 읽던 reason은 유지하고 새 코드는 별도 칸으로 낸다.
    if out.get("reason") in ("squad_changed", "team_changed"):
        out["reason"] = "team_changed"
        out["reason_code"] = "team_changed"
    return out


def task_response(obj: Any) -> Any:
    """Task 문서와 Task를 담는 공개 봉투만 투영한다. 파일·지문·실행 판정은 계속 새 키의 내부 문서를 쓴다."""
    out = response_aliases(obj, nested=("assignee", "approval", "route", "execution", "run_request_view"))
    if not isinstance(out, dict):
        return out
    if isinstance(out.get("task"), dict):
        out["task"] = task_response(out["task"])
    if isinstance(out.get("tasks"), list):
        out["tasks"] = [task_response(task) for task in out["tasks"]]
    return out


def route_response(obj: dict[str, Any]) -> dict[str, Any]:
    """추천 캐시는 정본 모양으로 두고 응답에 modes.squad과 그 계획의 옛 키·접미사를 함께 낸다."""
    out = dict(obj)
    if isinstance(out.get("plan"), dict):
        out["plan"] = response_aliases(out["plan"])
    if isinstance(out.get("modes"), dict) and isinstance(out["modes"].get("team"), dict):
        canonical = response_aliases(out["modes"]["team"])
        legacy = {**canonical, "mode": "squad"}
        if isinstance(legacy.get("plan_id"), str) and legacy["plan_id"].endswith(".team"):
            legacy["plan_id"] = legacy["plan_id"][:-len("team")] + "squad"
        out["modes"] = {**out["modes"], "team": canonical, "squad": legacy}
    return out


def legacy_response(obj: Any, *, rows: tuple[str, ...] = ("teams",), nested: tuple[str, ...] = ("assignee",)) -> Any:
    """옛 라우트 · 도구가 돌려줄 응답 - **최상위와 목록 행 · 맡을 쪽의 키만** 옛 이름으로 되돌린다. 안쪽 문서(팀 JSON)와 사용자 글은 건드리지 않는다.
    값의 글(`next` 안내 · 거절 문장)은 새 이름 그대로다 - 옛 도구 이름으로 부른 쪽도 새 이름이 같이 있는 목록을 본다."""
    if not isinstance(obj, dict):
        return obj
    out: dict[str, Any] = {}
    for key, value in obj.items():
        if key in rows and isinstance(value, list):
            value = [legacy_response(item, rows=(), nested=nested) if isinstance(item, dict) else item for item in value]
        elif key in nested and isinstance(value, dict):
            value = legacy_response(value, rows=(), nested=())
        legacy_key = _RESPONSE_KEYS.get(key, key)
        if legacy_key != key and legacy_key in obj:
            out[key] = value                   # 이미 두 키를 내는 Task 접수증은 옛 도구에서도 두 키를 유지한다
        out[legacy_key] = value
    return out


# ── 평탄화된 노드의 저장소 번들 칸 (옛 run 스냅샷 · 저장된 팀) ───────────────────────────────
#: 노드가 팀에서 물려받은 번들 이름 칸의 옛 이름 - 새 평탄화는 `team_repository_bundles` 만 쓰고, 읽는 쪽은 둘 다 본다
LEGACY_NODE_BUNDLES = "squad_repository_bundles"


def node_team_bundles(node: Any) -> list:
    """노드가 팀에서 물려받은 Repository Bundle 이름 - 새 칸이 있으면 그것, 없으면 옛 칸(옛 run 스냅샷을 재개할 때)."""
    if not isinstance(node, dict):
        return []
    return node.get("team_repository_bundles", node.get(LEGACY_NODE_BUNDLES)) or []


def scope_team_id(source: Any) -> Optional[str]:
    """`repository_bundle_scopes[]` 항목이 가리키는 팀 id - 새 칸 `team_id`, 없으면 옛 칸 `squad_id`."""
    if not isinstance(source, dict):
        return None
    return source.get("team_id", source.get("squad_id"))


# ── 설계 어시스턴트(Del)의 플랫폼 도구 ─────────────────────────────────────────────────────────
#: 옛 도구 이름 → 새 이름. 모델에게 내놓는 목록(`tool_specs`)에는 싣지 않고, 부르면 받는다 - 옛 이름이 든 대화 기록을 이어 받은 모델이나 옛 목록을 쥔 클라이언트가 부르는 경우다
PLATFORM_TOOL_ALIASES = {"list_squads": "list_teams", "get_squad": "get_team", "start_squad": "start_team",
                         "set_squad": "set_team", "validate_squad": "validate_team", "save_squad": "save_team"}


def legacy_platform_args(args: Any) -> Any:
    """옛 도구 호출의 인자 이름 `squad_id` · `from_squad` · `squad` → `team_id` · `from_team` · `team`(최상위만, 둘 다 오면 새 이름이 이긴다)."""
    if not isinstance(args, dict):
        return args
    return _moved(_moved(_moved(args, "squad_id", "team_id"), "from_squad", "from_team"), "squad", "team")


# ── 설계 어시스턴트(Del)의 제안 · 계획 · 상태 ─────────────────────────────────────────────────
#: 옛 제안 꼬리표 - 이미 저장된 대화(와 옛 지침을 쥔 실행 중 세션)가 낸 ```nabla-squad 블록도 팀 제안으로 읽는다
LEGACY_FENCE = "nabla-squad"


def upgrade_proposal(proposal: Any) -> Any:
    """제안 · 계획의 최상위 `kind: "squad"` → `"team"`. 안쪽 문서는 건드리지 않는다."""
    return {**proposal, "kind": "team"} if isinstance(proposal, dict) and proposal.get("kind") == "squad" else proposal


def upgrade_design_doc(doc: Any) -> Any:
    """설계 상태(`config/platform_designs`)와 초안 파일 - 계획 · 저장 결과(`plan` · `built`)의 `kind`, 초안의 `kind` · `kind_default` 가 `squad` 이면 `team` 로 읽는다.
    저장된 승인 해시(`plan_hash` · `approved_hash`)는 저장된 값을 그대로 견주므로 다시 계산하지 않는다 - 읽기만 바꾼다."""
    if not isinstance(doc, dict):
        return doc
    out = dict(doc)
    for key in ("plan", "built"):
        out[key] = upgrade_proposal(out.get(key)) if key in out else None
        if out[key] is None:
            out.pop(key)
    for key in ("kind", "kind_default"):
        if out.get(key) == "squad":
            out[key] = "team"
    return out


def upgrade_routine(doc: Any) -> Any:
    """저장된 Routine과 작성 요청의 실행 주체만 바꾼다. task, guards, 이벤트 본문은 그대로 둔다."""
    if not isinstance(doc, dict):
        return doc
    out = dict(doc)
    if out.get("runner") == "squad":
        out["runner"] = "team"
    if "owner" in out:
        out["owner"] = upgrade_id_key(out["owner"])
    return out


def upgrade_structure(doc: Any) -> Any:
    """구조의 실행 방식만 정규화한다. 팀을 가리키는 kind, id, 역할, 사용자 정의 JSON은 대상이 아니다."""
    if not isinstance(doc, dict):
        return doc
    policy = doc.get("policy")
    settings = policy.get("orchestration") if isinstance(policy, dict) else None
    if isinstance(settings, dict):
        mode = settings.get("mode")
        if mode in ("team", "fixed"):
            settings = {**settings, "mode": "dynamic" if mode == "team" else "workflow"}
            return {**doc, "policy": {**policy, "orchestration": settings}}
    return doc


def _engine_row(row: Any) -> Any:
    """고정판 엔진이 해석하는 닫힌 kind 값과 필수 squadId를 제어 평면 응답에만 적용한다."""
    if not isinstance(row, dict):
        return row
    out = dict(row)
    if "teamId" in row:
        out["squadId"] = row["teamId"]
    if row.get("kind") == "team":
        out["kind"] = "squad"
    if row.get("runner") == "team":
        out["runner"] = "squad"
    return out


def engine_response(route: str, answer: Any) -> Any:
    """고정판 엔진과 공유하는 주소의 계약을 지킨다. 도구 인자, 사용자 글, 임의 JSON은 순회하지 않는다."""
    if not isinstance(answer, dict):
        return answer
    rows = {"agents": "agents", "routines.list": "routines", "runs.list": "requests"}.get(route)
    if rows and isinstance(answer.get(rows), list):
        return {**answer, rows: [_engine_row(row) for row in answer[rows]]}
    if route.startswith("routines.") and isinstance(answer.get("routine"), dict):
        return {**answer, "routine": _engine_row(answer["routine"])}
    if route == "tasks.list":
        items = []
        for row in answer["items"]:
            item = _engine_row(row)
            for key in ("manager", "executor"):
                if key in item:
                    item[key] = _engine_row(item[key])
            if "assignmentHistory" in item:
                item["assignmentHistory"] = [
                    {**event, "from": _engine_row(event.get("from")), "to": _engine_row(event.get("to"))}
                    for event in item["assignmentHistory"]
                ]
            items.append(item)
        return {**answer, "items": items}
    if route in ("run_requests.read", "runs.read", "runs.cancel"):
        return _engine_row(answer)
    return answer
