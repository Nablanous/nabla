"""채팅 엔진과 외부 MCP 연결이 Nabla Routine 을 만들고 고칠 때 함께 쓰는 정규화 · 저장 길.

실제 검증과 원자적 파일 쓰기는 `backend.automations.authoring` 한 곳만 쓴다.
- 새 Access 를 고른 개인 비서의 일반 Routine 만 시작 전에 확인하고 켠다. 그 밖의 제안은 꺼진 채로 저장한다(D929).
- 고치기는 기존 `origin` 을 그대로 두고, 넘긴 칸만 부분 병합한다. Chat 의 `turnOff` 는 바로 끈다. 하는 일을 바꾼 것도 꺼진다 -
  웹도 없는 읽기 전용 보고서만 켜 둔 채다. 시간 제한을 늘리면 그 보고서도 꺼진다(D823, `authoring.outgrows_consent`).
- 이 모듈은 FastAPI 와 MCP 전송을 모른다.
"""
from __future__ import annotations

import os
import re
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Optional
from zoneinfo import available_timezones

from backend import agent_ids, roster, text_clean
from backend.automations import authoring, chat_runs, proposals, schedule, team_routines, store, webhook

# Windows 표준 시간대 이름 · 약어 → IANA 이름. `zoneinfo.available_timezones()` 로 한 번 더 확인한다.
_WINDOWS_TZ_MAP: dict[str, str] = {
    "Korea Standard Time": "Asia/Seoul",
    "KST": "Asia/Seoul",
    "대한민국 표준시": "Asia/Seoul",
    "Tokyo Standard Time": "Asia/Tokyo",
    "JST": "Asia/Tokyo",
    "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore",
    "Taipei Standard Time": "Asia/Taipei",
    "India Standard Time": "Asia/Kolkata",
    "Pacific Standard Time": "America/Los_Angeles",
    "Pacific Daylight Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "Mountain Daylight Time": "America/Denver",
    "Central Standard Time": "America/Chicago",
    "Central Daylight Time": "America/Chicago",
    "Eastern Standard Time": "America/New_York",
    "Eastern Daylight Time": "America/New_York",
    "GMT Standard Time": "Europe/London",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "UTC": "UTC",
    "Coordinated Universal Time": "UTC",
}

# 엔진 기본 provider instance id → 로스터 기본 에이전트 id
_ENGINE_DRIVER_TO_ROSTER: dict[str, str] = {
    "claudeAgent": "claude",
    "codex": "codex",
    "cursor": "cursor",
    "opencode": "opencode",
    "grok": "grok",
    "hermes": "hermes",
    "kimi": "kimi",
    "devin": "devin",
}

_PREFERRED_AGENTS: tuple[str, ...] = ("claude", "codex")
_SLUG_STRIP = re.compile(r"[^a-z0-9_-]+")
_MULTI_DASH = re.compile(r"-{2,}")

_CREATE_FIELDS = frozenset({
    "id", "name", "description", "task", "cron", "everyMinutes", "every_minutes", "onceAt", "once_at", "triggerKind", "trigger_kind",
    "timezone", "missed", "agentId", "agent_id", "teamId", "team_id", "squadId", "squad_id", "mode", "projectId", "project_id",
    "notify", "network", "condition", "limits", "runsIn", "runs_in", "webhook", *chat_runs.FIELDS,
})
_UPDATE_FIELDS = (_CREATE_FIELDS - {"id"}) | {"remove_condition"}
_LIMIT_KEY_MAP = {
    "dailyRuns": "daily_runs",
    "daily_runs": "daily_runs",
    "runtimeSeconds": "runtime_seconds",
    "runtime_seconds": "runtime_seconds",
    "maxCalls": "max_calls",
    "max_calls": "max_calls",
}


RUNS_IN = ("report", "chat")
TURN_OFF_SEPARATELY = "Send turnOff alone in a routine update. Make any edits in a separate call."
REST_SEPARATELY = "Send rest alone in a routine update. Make any edits in a separate call."
TURNED_OFF = "This changes what the routine does, what runs it or how long it may run, so it is now turned off. The user turns it back on in Nabla Routines."


class RoutineAuthoringError(Exception):
    """에이전트 루틴 만들기 · 고치기 · 읽기 거절 — HTTP 상태 · 코드 · 영문 문장 · 힌트."""

    def __init__(self, status: int, code: str, message: str, hint: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint


def default_timezone() -> str:
    """이 컴퓨터의 IANA 시간대(찾지 못하면 UTC). `authoring._zones()` 안의 정규 이름만 돌려준다."""
    zones = available_timezones()
    env_tz = (os.environ.get("TZ") or "").strip()
    if env_tz in zones:
        return env_tz
    try:
        import tzlocal  # type: ignore[import-not-found]

        local_name = str(tzlocal.get_localzone_name() or "").strip()
        if local_name in zones:
            return local_name
    except Exception:  # noqa: BLE001 - 선택 의존성
        pass
    local_tz = datetime.now().astimezone().tzinfo
    key = getattr(local_tz, "key", None)
    if isinstance(key, str) and key in zones:
        return key
    for candidate in (getattr(local_tz, "tzname", lambda _: None)(datetime.now().astimezone()), *(time.tzname or ())):
        if not isinstance(candidate, str):
            continue
        cleaned = candidate.strip()
        if cleaned in zones:
            return cleaned
        mapped = _WINDOWS_TZ_MAP.get(cleaned)
        if mapped and mapped in zones:
            return mapped
    return "UTC"


def slugify_id(name: str) -> str:
    """사람이 지은 Routine 이름 → 겹치지 않는 정규 Routine id."""
    raw = _SLUG_STRIP.sub("-", (name or "").strip().lower())
    raw = _MULTI_DASH.sub("-", raw).strip("-_")
    if not raw or not raw[0].isalpha():
        raw = ("routine-" + raw) if raw else ("routine-" + uuid.uuid4().hex[:8])
    if raw.startswith("hermes-"):
        raw = "r-" + raw
    base = raw[:56].rstrip("-_") or ("routine-" + uuid.uuid4().hex[:8])
    if not authoring.exists(base):
        return base
    for n in range(2, 100):
        candidate = f"{base[:58]}-{n}"
        if not authoring.exists(candidate):
            return candidate
    return f"{base[:55]}-{uuid.uuid4().hex[:8]}"


def _agent_problem(agent_id: Any, chat: bool) -> tuple[Optional[str], Optional[str]]:
    """그 자리의 Routine 을 맡길 수 없는 까닭과, 지금만 안 되는 까닭(`chat_runs.agent_problem`)."""
    return chat_runs.agent_problem(agent_id) if chat else (authoring.agent_problem(agent_id), None)


def eligible_agents(*, chat: bool = False) -> list[str]:
    """Routine 을 맡을 수 있는 로스터 에이전트 id 목록 - 보고서를 내는 것이면 읽기 전용을 거는 편, `chat` 이면 Chat 에서 도는 편이다. 지금 돌 수 있는 편이 앞이다."""
    enabled: list[str] = []
    disabled: list[str] = []
    for agent in roster.list_agents():
        if not isinstance(agent, dict) or not isinstance(agent.get("id"), str):
            continue
        aid = agent["id"]
        never, for_now = _agent_problem(aid, chat)
        if never is not None:
            continue
        if agent.get("enabled") is False or for_now is not None:
            disabled.append(aid)
        else:
            enabled.append(aid)

    def rank(aid: str) -> tuple[int, str]:
        return (_PREFERRED_AGENTS.index(aid) if aid in _PREFERRED_AGENTS else len(_PREFERRED_AGENTS), aid)

    return sorted(enabled, key=rank) + sorted(disabled, key=rank)


def roster_id(instance: str) -> str:
    """기본 에이전트의 엔진 instance(`claudeAgent`, 호출자의 꼴은 `basic:claudeAgent`) → 로스터의 id. 표에 없는 것은 그대로다."""
    driver = instance.removeprefix("basic:")
    return _ENGINE_DRIVER_TO_ROSTER.get(driver, driver)


def caller_names() -> Callable[[Any], str]:
    """부른 에이전트의 id(`by`)를 사람이 아는 이름으로 푸는 함수. 둘째 계정, 팀 리드, 바깥 앱은 그 id 로 로스터에 없어 화면이 풀지 못한다. 모르면 빈 글이다.
    이름은 덤이라, 로스터를 읽지 못해도 목록과 승인을 막지 않는다."""
    from backend.memory import names

    known = names.namer()

    def name_of(by: Any) -> str:
        if not isinstance(by, str):
            return ""
        try:
            agent = roster.get_agent(roster_id(by))
        except (KeyError, ValueError, OSError):
            agent = None
        return str(agent.get("name") or "") if agent else known(by)

    return name_of


def with_who_turned_off(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """목록과 카드에 실을 정의의 `turned_off` 에 끈 에이전트의 이름(`name`)을 더한다. 저장본에는 적지 않는다."""
    name_of, out = caller_names(), []
    for row in rows:
        off = row.get("turned_off")
        name = name_of(off.get("by")) if isinstance(off, dict) else ""
        out.append({**row, "turned_off": {**off, "name": name}} if name else row)
    return out


def resolve_default_owner(caller_agent: Optional[str] = None, *, chat: bool = False) -> dict[str, str]:
    """호출자를 바탕으로 기본 Routine 실행 에이전트를 고른다."""
    if isinstance(caller_agent, str) and caller_agent.strip():
        who = caller_agent.strip()
        if who.startswith("basic:"):
            who = roster_id(who)
        if _agent_problem(who, chat)[0] is None:
            return {"agent_id": who}
    candidates = eligible_agents(chat=chat)
    if candidates:
        return {"agent_id": candidates[0]}
    raise RoutineAuthoringError(
        422,
        "invalid_request",
        "No registered agent on this Nabla can run a routine in Chat." if chat
        else "No registered agent on this Nabla can run an unattended read-only routine.",
        "Specify teamId for a team routine, or register an eligible agent such as claude or codex.",
    )


def _pick(data: dict[str, Any], *keys: str) -> tuple[bool, Any]:
    """별칭 키(camelCase · snake_case) 가운데 주어진 첫 값을 돌려준다. 둘 다 주면 400."""
    present = [k for k in keys if k in data]
    if len(present) > 1:
        raise RoutineAuthoringError(400, "invalid_request", f"Give only one of {', '.join(keys)}")
    if not present:
        return False, None
    return True, data[present[0]]


def _schedule_given(data: dict[str, Any]) -> dict[str, Any]:
    """입력에 적힌 일정 칸(`authoring.SCHEDULES`)만 저장본의 이름으로. null 은 없는 칸이다."""
    given = {"cron": data.get("cron"), "every_minutes": _pick(data, "everyMinutes", "every_minutes")[1],
             "once_at": _pick(data, "onceAt", "once_at")[1]}
    return {key: value for key, value in given.items() if value is not None}


def _webhook_terms(data: dict[str, Any]) -> dict[str, Any]:
    """에이전트가 정하는 webhook 의 조건 셋 → 저장본의 칸. null 은 그 칸을 비운다. 서명은 여기 없다 — 비밀이 대화에 남지 않게 사람이 Routines 에서만 건다."""
    given = data.get("webhook")
    if given is None:
        return {}
    if not isinstance(given, dict) or set(given) - {"filters", "dedupeKey", "dedupe_key", "combine"}:
        raise RoutineAuthoringError(400, "invalid_request", "webhook holds filters, dedupe_key and combine. The user sets the signature in Nabla Routines")
    has_key, dedupe_key = _pick(given, "dedupeKey", "dedupe_key")
    return {**{key: given[key] for key in ("filters", "combine") if key in given}, **({"dedupe_key": dedupe_key} if has_key else {})}


def _chat_block(data: dict[str, Any], saved: Optional[dict[str, Any]] = None, *, for_review: bool = False) -> Optional[dict[str, Any]]:
    """도는 자리의 칸들(`runs_in` 과 Chat 의 다섯) → 제안 문서의 `chat`. 보고서를 내는 Routine 이면 None 이다. 고칠 때는 준 칸만 바꾸고 null 이나 빈 글은 그 칸을 비운다."""
    place = _pick(data, "runsIn", "runs_in")[1]
    if place not in (None, *RUNS_IN):
        raise RoutineAuthoringError(400, "invalid_request", "runs_in must be report or chat")
    given = {key: None if data[key] == "" else data[key] for key in chat_runs.FIELDS if key in data}
    if (place or ("chat" if saved else "report")) == "report":
        if any(value is not None for value in given.values()):
            raise RoutineAuthoringError(400, "invalid_request", ", ".join(chat_runs.FIELDS) + " are for a routine that runs in Chat. Send runs_in: chat with them")
        return None
    saved = saved or {}
    permission = given.get("permission")
    # D894. 별도 요청을 검토할 때만 auto 를 제안한다. 두 즉시 저장 경로에는 이 선택을 받는 칸이 없다.
    allowed = (*chat_runs.AGENT_PERMISSIONS, "auto") if for_review else chat_runs.AGENT_PERMISSIONS
    if permission != saved.get("permission") and permission in tuple(chat_runs.PERMISSIONS) and permission not in allowed:
        raise RoutineAuthoringError(422, "invalid_request", "An agent can give a routine plan, ask or edits. The user gives auto or full access in Nabla Routines")
    return {key: value for key, value in {**saved, **given}.items() if value is not None}


def _normalize_limits(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise RoutineAuthoringError(400, "invalid_request", "limits must be an object")
    out: dict[str, Any] = {}
    for key, value in raw.items():
        mapped = _LIMIT_KEY_MAP.get(key)
        if mapped is None:
            raise RoutineAuthoringError(400, "invalid_request", f"Unknown limit field: {key}")
        if value is not None:
            out[mapped] = value
    return out


def _normalize_notify(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        return {"when": raw}
    if isinstance(raw, dict):
        return raw
    raise RoutineAuthoringError(400, "invalid_request", 'notify must be "changed", "every_run" or "never"')


def _normalize_task(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        return {"template": raw}
    if isinstance(raw, dict):
        return raw
    raise RoutineAuthoringError(400, "invalid_request", "task must be a non-empty instruction string")


def _check_agent_text(fields: dict[str, Any]) -> None:
    """저장본과 합치기 전에 받은 칸만 본다. 이름의 HTML 문자는 다른 칸만 고쳐도 한 겹씩 더 풀리므로(`authoring.validate`) 끝까지 풀어 본다."""
    for field, raw in fields.items():
        if field == "name" and isinstance(raw, str):
            shown = agent_ids.display_name(raw)
            while shown != raw and len(shown.strip()) <= authoring.NAME_MAX:    # 더 긴 이름은 저장이 거절한다
                raw, shown = shown, agent_ids.display_name(shown)
            raw = shown
        pending = [raw]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, str) and field != "task" and value and value.splitlines() != [value]:
                raise RoutineAuthoringError(422, "invalid_request", f"Remove line breaks from {field} and try again.")
            elif isinstance(value, str) and text_clean.strip_unseen(value)[1]:
                raise RoutineAuthoringError(
                    422, "invalid_request",
                    f"Remove invisible or bidirectional control characters from {field} and try again.",
                )


def build_create_proposal(payload: dict[str, Any], *, caller_agent: Optional[str] = None, for_review: bool = False) -> dict[str, Any]:
    """에이전트 입력(camelCase 또는 snake_case) → `authoring.validate` 제안 문서."""
    if not isinstance(payload, dict):
        raise RoutineAuthoringError(400, "invalid_request", "Routine payload must be a JSON object")
    if "enabled" in payload:
        raise RoutineAuthoringError(
            422,
            "invalid_request",
            "Omit enabled. Nabla follows the access chosen by your user.",
        )
    unknown = sorted(set(payload) - _CREATE_FIELDS)
    if unknown:
        raise RoutineAuthoringError(400, "invalid_request", "Unknown routine fields: " + ", ".join(unknown))

    _check_agent_text(payload)
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RoutineAuthoringError(400, "invalid_request", "name must be a non-empty string")
    raw_id = payload.get("id")
    ident = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else slugify_id(name)

    has_agent, agent_id = _pick(payload, "agentId", "agent_id")
    has_team, team_id = _pick(payload, "teamId", "team_id", "squadId", "squad_id")
    agent_val = agent_id.strip() if isinstance(agent_id, str) and agent_id.strip() else None
    team_val = team_id.strip() if isinstance(team_id, str) and team_id.strip() else None
    if has_agent and agent_id is not None and agent_val is None:
        raise RoutineAuthoringError(400, "invalid_request", "agentId must be a non-empty registered agent id")
    if has_team and team_id is not None and team_val is None:
        raise RoutineAuthoringError(400, "invalid_request", "teamId must be a non-empty team id")
    if agent_val and team_val:
        raise RoutineAuthoringError(400, "invalid_request", "Give either agentId or teamId, not both")
    chat = _chat_block(payload, for_review=for_review)
    if team_val:
        owner: dict[str, str] = {"team_id": team_val}
    elif agent_val:
        owner = {"agent_id": agent_val}
    else:
        owner = resolve_default_owner(caller_agent, chat=chat is not None)

    _, trigger_kind = _pick(payload, "triggerKind", "trigger_kind")
    tz = payload.get("timezone")
    tz_val = tz.strip() if isinstance(tz, str) and tz.strip() else default_timezone()
    terms = _webhook_terms(payload)
    trigger: dict[str, Any] = {"kind": trigger_kind or (webhook.KIND if terms else "schedule"), "timezone": tz_val, **terms}
    if trigger["kind"] not in schedule.UNTIMED:
        if payload.get("missed") is not None:
            trigger["missed"] = payload["missed"]
        trigger.update(_schedule_given(payload))

    doc: dict[str, Any] = {
        "id": ident,
        "name": name,
        "owner": owner,
        "trigger": trigger,
        "task": _normalize_task(payload.get("task")),
        **({"chat": chat} if chat is not None else {}),
    }
    if payload.get("description") is not None:
        doc["description"] = payload["description"]
    if payload.get("notify") is not None:
        doc["notify"] = _normalize_notify(payload["notify"])
    if "condition" in payload:
        doc["condition"] = payload["condition"]
    if payload.get("network") is not None:
        doc["network"] = payload["network"]
    if payload.get("limits") is not None:
        doc["limits"] = _normalize_limits(payload["limits"])
    if payload.get("mode") is not None:
        doc["mode"] = payload["mode"]
    has_proj, project_id = _pick(payload, "projectId", "project_id")
    if has_proj and project_id is not None:
        doc["project_id"] = project_id
    return doc


def build_update_proposal(current: dict[str, Any], patch: dict[str, Any], *, for_review: bool = False) -> dict[str, Any]:
    """부분 수정 본문 → 기존 저장본에 병합한 `authoring.validate` 제안 문서."""
    if not isinstance(patch, dict):
        raise RoutineAuthoringError(400, "invalid_request", "Routine update payload must be a JSON object")
    if "enabled" in patch:
        raise RoutineAuthoringError(
            422,
            "invalid_request",
            "Agents cannot set enabled. In Chat, use turnOff with a reason to turn a routine off. Only the user can turn it on.",
        )
    unknown = sorted(set(patch) - _UPDATE_FIELDS)
    if unknown:
        raise RoutineAuthoringError(400, "invalid_request", "Unknown routine fields: " + ", ".join(unknown))
    if not patch:
        raise RoutineAuthoringError(400, "invalid_request", "Give at least one field to update")

    _check_agent_text(patch)
    doc = authoring.editable(current)
    if "name" in patch and patch["name"] is not None:
        doc["name"] = patch["name"]
    if "description" in patch:
        if patch["description"] in (None, ""):
            doc.pop("description", None)
        else:
            doc["description"] = patch["description"]
    if "task" in patch and patch["task"] is not None:
        doc["task"] = _normalize_task(patch["task"])

    has_agent, agent_id = _pick(patch, "agentId", "agent_id")
    has_team, team_id = _pick(patch, "teamId", "team_id", "squadId", "squad_id")
    if (has_agent and agent_id) and (has_team and team_id):
        raise RoutineAuthoringError(400, "invalid_request", "Give either agentId or teamId, not both")
    if has_team and team_id is not None:
        if not isinstance(team_id, str) or not team_id.strip():
            raise RoutineAuthoringError(400, "invalid_request", "teamId must be a non-empty team id")
        doc["owner"] = {"team_id": team_id.strip()}
    elif has_agent and agent_id is not None:
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise RoutineAuthoringError(400, "invalid_request", "agentId must be a non-empty registered agent id")
        doc["owner"] = {"agent_id": agent_id.strip()}
    chat = _chat_block(patch, doc.pop("chat", None), for_review=for_review)
    if chat is not None or "team_id" not in (doc.get("owner") or {}):   # 팀 실행기의 칸이다
        for key in ("mode", "events", "guards"):
            doc.pop(key, None)
    if chat is not None:
        if doc.get("owner") != current.get("owner"):        # 모델과 강도는 앞 에이전트의 것이다
            chat = {key: value for key, value in chat.items() if key in patch or key not in ("model", "effort")}
        doc["chat"] = chat

    has_kind, trigger_kind = _pick(patch, "triggerKind", "trigger_kind")
    given = _schedule_given(patch)
    if len(given) > 1:
        raise RoutineAuthoringError(400, "invalid_request", "Give only one of cron, every_minutes and once_at")
    if has_kind and trigger_kind in schedule.UNTIMED and given:
        raise RoutineAuthoringError(400, "invalid_request", f"A {trigger_kind} trigger cannot include cron, every_minutes or once_at")
    terms = _webhook_terms(patch)
    trigger = dict(doc.get("trigger") or {"kind": "schedule", "timezone": default_timezone(), "missed": "latest"})
    kind = trigger_kind or ("schedule" if given else webhook.KIND if terms else trigger.get("kind"))
    if kind != trigger.get("kind"):                         # 앞의 꼴이 쓰던 칸은 남기지 않는다
        trigger = {"kind": kind, "timezone": trigger.get("timezone")}
    if "timezone" in patch and patch["timezone"] is not None:
        trigger["timezone"] = patch["timezone"]
    if given:
        trigger = {key: value for key, value in trigger.items() if key not in authoring.SCHEDULES}
    trigger.update(given)
    trigger.update(terms)
    if kind == "schedule":
        trigger["missed"] = patch.get("missed") or trigger.get("missed") or "latest"
    doc["trigger"] = trigger

    if "notify" in patch and patch["notify"] is not None:
        doc["notify"] = _normalize_notify(patch["notify"])
    if "remove_condition" in patch and type(patch["remove_condition"]) is not bool:
        raise RoutineAuthoringError(422, "invalid_request", "Use true or false for remove_condition")
    if patch.get("remove_condition"):
        if "condition" in patch:
            raise RoutineAuthoringError(422, "invalid_request", "Remove or replace the condition separately")
        doc.pop("condition", None)
    if "condition" in patch:
        doc["condition"] = patch["condition"]
    if "network" in patch and patch["network"] is not None:
        doc["network"] = patch["network"]
    limits = _normalize_limits(patch["limits"]) if patch.get("limits") is not None else {}
    doc = authoring.refit_limits(doc, current)
    if limits:
        doc["limits"] = {**(doc.get("limits") or {}), **limits}
    if "mode" in patch and patch["mode"] is not None:
        doc["mode"] = patch["mode"]
    has_proj, project_id = _pick(patch, "projectId", "project_id")
    if has_proj:
        if project_id in (None, ""):
            doc.pop("project_id", None)
        else:
            doc["project_id"] = project_id
    return doc


def create_routine(
    payload: dict[str, Any],
    *,
    origin: dict[str, Any],
    by: str,
    caller_agent: Optional[str] = None,
    now: Optional[datetime] = None,
    before_start: Optional[Callable[[dict[str, Any]], bool]] = None,
) -> tuple[dict[str, Any], list[str]]:
    """제안을 검증하고, 시작할 때만 확인을 거쳐 저장한다 → (저장된 정의, 경고 목록)."""
    now = now or authoring.clock()
    proposal = build_create_proposal(payload, caller_agent=caller_agent)
    doc, errors, warnings = authoring.validate(proposal, now=now)
    if errors:
        hint = None
        if any("not a registered agent" in e or "read-only" in e or "can't run in Chat" in e for e in errors):
            agents = eligible_agents(chat="chat" in proposal)
            if agents:
                hint = "Eligible agents: " + ", ".join(agents[:12])
        raise RoutineAuthoringError(422, "invalid_request", " ".join(errors), hint=hint)
    try:
        start = before_start is not None and before_start(doc)
        saved = authoring.create(doc, origin=origin, by=by, now=now, start=start)
    except ValueError as exc:
        msg = str(exc)
        status = 409 if "already exists" in msg else 422
        code = "conflict" if status == 409 else "invalid_request"
        raise RoutineAuthoringError(status, code, msg) from None
    except OSError:
        raise RoutineAuthoringError(503, "unavailable", "Nabla could not save this routine right now") from None
    return saved, warnings


def _updated(current: dict[str, Any], patch: dict[str, Any], now: datetime) -> tuple[dict[str, Any], list[str]]:
    """저장본에 고칠 칸을 합쳐 검증한다 → (저장할 문서, 경고 목록)."""
    doc, errors, warnings = authoring.validate(
        build_update_proposal(current, patch),
        now=now,
        previous_trigger=current.get("trigger"),
        previous_guards=current.get("guards"),
    )
    if errors:
        raise RoutineAuthoringError(422, "invalid_request", " ".join(errors))
    return doc, warnings


def check_update(routine_id: Any, patch: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """이 고침을 저장할 수 있는지만 본다 → (저장본, 고친 문서). 사람에게 묻는 문은 묻기 전에 부른다 - 될 수 없는 고침에 사람의 "그래" 를 쓰지 않는다."""
    current = read_routine_definition(routine_id)
    problem = authoring.edit_problem(routine_id)
    if problem:
        raise RoutineAuthoringError(409, "conflict", f"Routine '{routine_id}' {problem}")
    return current, _updated(current, patch, authoring.clock())[0]


def update_routine_with_state(
    routine_id: Any,
    patch: dict[str, Any],
    *,
    by: str,
    turn_off: str | None = None,
    rest: dict[str, Any] | None = None,
    thread_id: str | None = None,
    now: Optional[datetime] = None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Nabla 가 관리하는 Routine 하나를 잠금 안에서 원자적으로 부분 수정한다 → (저장된 정의, 상태 스냅샷, 경고 목록)."""
    if not isinstance(routine_id, str) or not store.ID.fullmatch(routine_id):
        raise RoutineAuthoringError(400, "invalid_request", "routineId must be a valid routine id")
    if rest is not None:
        if patch or turn_off is not None:
            raise RoutineAuthoringError(422, "invalid_request", REST_SEPARATELY)
        try:
            return authoring.rest(routine_id, rest["until"], rest["reason"], thread_id=thread_id, by=by, now=now)
        except authoring.RoutineNotFoundError as exc:
            raise RoutineAuthoringError(404, "not_found", str(exc)) from None
        except authoring.RoutineForbiddenError as exc:
            raise RoutineAuthoringError(403, "denied", str(exc)) from None
        except authoring.RoutineValidationError as exc:
            raise RoutineAuthoringError(422, "invalid_request", str(exc)) from None
        except ValueError as exc:
            raise RoutineAuthoringError(409, "conflict", str(exc)) from None
        except OSError:
            raise RoutineAuthoringError(503, "unavailable", "Nabla could not update this routine right now") from None

    def change(current: dict[str, Any], at: datetime) -> tuple[dict[str, Any] | None, tuple[list[str], bool]]:
        on = current.get("enabled") is True
        if turn_off is not None:
            if patch:
                raise RoutineAuthoringError(422, "invalid_request", TURN_OFF_SEPARATELY)
            return None, ([], on)
        doc, warnings = _updated(current, patch, at)
        return doc, (warnings, on)

    try:
        saved, state, (warnings, was_on) = authoring.update_with(
            routine_id, change, by=by, now=now, by_agent=True, turn_off=turn_off)
    except RoutineAuthoringError:
        raise
    except authoring.RoutineNotFoundError as exc:
        raise RoutineAuthoringError(404, "not_found", str(exc)) from None
    except ValueError as exc:
        raise RoutineAuthoringError(409, "conflict", str(exc)) from None
    except OSError:
        raise RoutineAuthoringError(503, "unavailable", "Nabla could not update this routine right now") from None
    if turn_off is not None:
        if not was_on:
            warnings.append("This routine was already off. The reason was not saved.")
        return saved, state, warnings
    return saved, state, [*warnings, TURNED_OFF] if was_on and saved["enabled"] is False else warnings


def update_routine(
    routine_id: Any,
    patch: dict[str, Any],
    *,
    by: str,
    now: Optional[datetime] = None,
) -> tuple[dict[str, Any], list[str]]:
    """Nabla 가 관리하는 Routine 하나를 부분 수정한다 → (저장된 정의, 경고 목록)."""
    saved, _, warnings = update_routine_with_state(routine_id, patch, by=by, now=now)
    return saved, warnings


def read_routine_definition(routine_id: Any) -> dict[str, Any]:
    """등록된 Routine 정의 하나를 읽는다(없으면 404)."""
    if not isinstance(routine_id, str) or not store.ID.fullmatch(routine_id):
        raise RoutineAuthoringError(400, "invalid_request", "routineId must be a valid routine id")
    row = store.definition(routine_id)
    if not isinstance(row, dict) or not row:
        raise RoutineAuthoringError(404, "not_found", f"Routine '{routine_id}' does not exist")
    return row


def schedule_display(trigger: Any) -> str:
    if not isinstance(trigger, dict):
        return ""
    kind = trigger.get("kind")
    if kind in schedule.UNTIMED:
        return str(kind)
    cron = trigger.get("cron")
    if isinstance(cron, str) and cron.strip():
        return schedule.cron_display(cron)
    if type(trigger.get("every_minutes")) is int:
        return schedule.every_text(trigger["every_minutes"])
    once_at = trigger.get("once_at")
    if isinstance(once_at, str) and once_at.strip():
        return f"once {once_at.strip()[:40]}"
    return str(kind) if isinstance(kind, str) else ""


def state_summary(st: dict[str, Any]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """`state.json` → (마지막 결과, 마지막 실행 시각, 다음 때). 실행 중이면 `active`(run id), 사전 거절이면 `blocked`(까닭), 그 밖에는 `completion.result` · `last_result` 순이다."""
    completion = st.get("completion") if isinstance(st.get("completion"), dict) else {}
    if isinstance(st.get("active"), str) and st["active"]:
        status: Any = "running"
    elif (st.get("decision") or {}).get("status") == "waiting":
        status = "waiting"
    elif isinstance(st.get("blocked"), str) and st["blocked"]:
        status = "blocked"
    else:
        status = completion.get("result") or st.get("last_result")
    return (
        str(status)[:40] if isinstance(status, str) and status else None,
        str(completion["at"])[:40] if isinstance(completion.get("at"), str) and completion["at"] else None,
        str(st["next_run"])[:40] if isinstance(st.get("next_run"), str) and st["next_run"] else None,
    )


def format_detail(
    row: dict[str, Any],
    *,
    redact: Callable[[Any, int], str],
    camel: bool = True,
    state: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Routine 저장 정의 + 상태 → 엔진(camelCase) 또는 외부 MCP(snake_case) 상세 응답."""
    ident = str(row["id"])
    runner = authoring.runner_of(row)
    is_team = runner == authoring.TEAM_RUNNER
    owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
    agent_id = owner.get("agent_id") if isinstance(owner.get("agent_id"), str) and owner["agent_id"] else None
    team_id = owner.get("team_id") if isinstance(owner.get("team_id"), str) and owner["team_id"] else None
    trigger = row.get("trigger") if isinstance(row.get("trigger"), dict) else {}
    task = row.get("task") if isinstance(row.get("task"), dict) else {}
    notify = row.get("notify") if isinstance(row.get("notify"), dict) else {}
    limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
    chat = chat_runs.chat_of(row)
    st = store.state(ident) if state is None else state
    st = st if isinstance(st, dict) else {}
    last_status, last_run_at, next_run_at = state_summary(st)
    rest = st.get("rest") if row.get("enabled") is True else None
    seat = st.get("active_chat") if isinstance(st.get("active_chat"), dict) else {}
    limit = {key: limits[key] if isinstance(limits.get(key), int) else None for key in authoring.LIMITS}
    detail = {
        "id": ident,
        "name": redact(row.get("name"), 120) or ident,
        "description": redact(row.get("description"), 300),
        "runner": runner,
        "mode": team_routines.mode_of(row) if is_team and not chat else None,
        "enabled": row.get("enabled") is True,
        "schedule": schedule_display(trigger),
        "trigger": {
            "kind": str(trigger.get("kind") or "schedule"),
            "cron": trigger.get("cron") if isinstance(trigger.get("cron"), str) else None,
            "every_minutes": trigger.get("every_minutes"),
            "once_at": trigger.get("once_at") if isinstance(trigger.get("once_at"), str) else None,
            "timezone": str(trigger.get("timezone") or "UTC"),
            "missed": str(trigger.get("missed") or "latest"),
            "webhook": webhook.shown_terms(trigger) if webhook.is_hook(trigger) else None,
        },
        "owner": f"team:{team_id}" if team_id else f"agent:{agent_id}" if agent_id else None,
        "agent_id": agent_id,
        "team_id": team_id,
        "project_id": row.get("project_id") if isinstance(row.get("project_id"), str) else None,
        "runs_in": "chat" if chat else "report",
        **{key: (chat or {}).get(key) for key in chat_runs.FIELDS},
        "task": redact(task.get("template"), authoring.TASK_MAX),
        "notify": str(notify.get("when") or "changed"),
        "network": row.get("network") is True,
        **({"condition": row["condition"]} if row.get("condition") else {}),
        "limits": limit if camel else {key: value for key, value in limit.items() if value is not None},
        "last_status": last_status,
        "last_run_at": last_run_at,
        "last_thread_id": seat.get("thread_id") or st.get("last_thread"),
        "next_run_at": next_run_at,
        "rest": {"until": rest["until"], "reason": redact(rest["reason"], 200)} if rest else None,
        "pending_proposals": proposals.pending_count(ident) if is_team else 0,
    }
    return _camel(detail) if camel else detail


def _camel(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    return {re.sub(r"_([a-z])", lambda found: found[1].upper(), key): _camel(item) for key, item in value.items()}
