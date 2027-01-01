"""D894. 에이전트가 청한 Routine 의 앞뒤 정의를 짓고, 사람이 본 한 벌만 커밋한다."""
from __future__ import annotations

from backend.api_auth import local_decision_session
from backend.automations import agent_authoring as agent, authoring, chat_runs, schedule, store, team_routines, webhook

_FULL = "Full access cannot be requested. Make this change yourself in Routines."
TIME_LIMITS = (900, 1800, 3600, 7200, 14400, 28800)


def valid_picks(picked):
    return (isinstance(picked, dict) and bool(picked) and picked.keys() <= {"permission", "runtime_seconds"}
            and ("permission" not in picked or picked["permission"] in chat_runs.SETUP_PERMISSIONS)
            and ("runtime_seconds" not in picked or type(picked["runtime_seconds"]) is int))


def choices(after):
    options = {"runtime_seconds": sorted({*TIME_LIMITS, after["limits"]["runtime_seconds"]})}
    if chat_runs.chat_of(after) is not None:
        options["permission"] = chat_runs.permission_choices(after["owner"])
    return options


def changes(after, picked):
    """청한 값과 같은 선택은 승인 지문과 이력에 차이를 만들지 않는다."""
    asked = {"permission": (chat_runs.chat_of(after) or {}).get("permission"),
             "runtime_seconds": after["limits"]["runtime_seconds"]}
    return {key: value for key, value in picked.items() if value != asked[key]}


def _uses_worktree(definition):
    """팀 실행기의 maintain 과 build 는 자체 worktree 를 쓴다."""
    chat = chat_runs.chat_of(definition)
    return chat["worktree"] if chat else team_routines.mode_of(definition) != "research"


def _raises(before, after):
    """새 Routine 은 담당과 일정에 맞는 기본값에서 넓어진 칸만 알린다."""
    previous = before or {}
    old_chat, chat = chat_runs.chat_of(previous), chat_runs.chat_of(after)
    old = (old_chat or {}).get("permission", "edits" if before is None else "plan")
    new = (chat or {}).get("permission", "plan")
    permissions, modes = tuple(chat_runs.PERMISSIONS), team_routines.MODES
    changes = []
    if after.get("condition") != previous.get("condition"):
        changes.append("condition")
    if (permissions.index(new) > permissions.index(old)
            or modes.index(team_routines.mode_of(after)) > modes.index(team_routines.mode_of(previous))):
        changes.append("permission")
    # 보고서의 웹 제한은 Chat 에 전달되지 않는다. Chat 은 담당의 도구를 쓴다.
    moves_to_chat = before is not None and old_chat is None and chat is not None
    if (after["network"] or moves_to_chat) and not previous.get("network"):
        changes.append("web")
    limits, old_limits = after["limits"], previous.get("limits", {})
    team = authoring.is_team_routine(after)
    defaults = team_routines.TEAM_DEFAULT_LIMITS if team else store.DEFAULT_LIMITS
    if limits["runtime_seconds"] > old_limits.get("runtime_seconds", store.RUNTIME_SECONDS):
        changes.append("time_limit")
    if "max_calls" in limits and limits["max_calls"] > old_limits.get("max_calls", defaults["max_calls"]):
        changes.append("max_calls")
    daily = old_limits.get("daily_runs") or authoring.daily_share(after["trigger"], team=team)
    if limits["daily_runs"] > daily:
        changes.append("daily_runs")
    if after.get("project_id"):
        # 앞뒤 어느 쪽이든 Chat 이면 카드에 작업 폴더 칸이 선다.
        if (old_chat or chat) and _uses_worktree(previous) and not _uses_worktree(after):
            changes.append("worktree")
        if after["project_id"] != previous.get("project_id"):
            changes.append("project")
    if before is not None and previous.get("owner") != after["owner"]:
        changes.append("owner")
    terms = webhook.terms(after["trigger"])
    if terms and terms != webhook.terms(previous.get("trigger")):
        changes.append("webhook")
    return changes


def review(request, now):
    """지금의 저장본에 처음 받은 값과 사람의 선택을 얹는다. 자동으로 지은 id 와 webhook 이름은 다시 짓지 않는다."""
    target, payload = request["target"], request["payload"]
    if not isinstance(payload, dict):
        raise ValueError("The routine settings must be a JSON object.")
    if payload.get("permission") == "full":
        raise ValueError(_FULL)
    before = None
    if request["change"] == "create":
        if target:
            payload = {**payload, "id": target}
        proposed = agent.build_create_proposal(payload, caller_agent=request["by"], for_review=True)
        if authoring.exists(proposed["id"]):
            raise authoring.RoutineConflictError("A routine with this ID already exists.")
    else:
        before = authoring._current(target, None)
        if (chat_runs.chat_of(before) or {}).get("permission") == "full":
            raise ValueError(_FULL)
        # 켜기만 청한 경우에도 지금의 정의 전체를 검토하고 승인 때 다시 대조한다.
        if request["turn_on"] and not payload:
            proposed = authoring.editable(before)
        else:
            proposed = agent.build_update_proposal(before, payload, for_review=True)

    # 두 표기의 시간 제한을 한 칸으로 합친 뒤에만 선택을 얹는다. 원문은 지문에 그대로 쓴다.
    picked = request.get("picked", {})
    if "permission" in picked:
        proposed["chat"] = {**proposed["chat"], "permission": picked["permission"]}
    if "runtime_seconds" in picked:
        proposed["limits"] = {**(proposed.get("limits") or {}), "runtime_seconds": picked["runtime_seconds"]}

    previous = before or {}
    trigger = previous.get("trigger") or {}
    doc, errors, warnings = authoring.validate(proposed, now=now, previous_trigger=trigger, previous_guards=previous.get("guards"))
    if errors:
        raise ValueError(" ".join(errors))
    if target is not None and doc["id"] != target:
        raise ValueError("The routine ID cannot be changed")
    if request["turn_on"]:
        authoring.check_start(doc["trigger"], schedule.next_at(doc["trigger"], now))
    # 켜기를 청하지 않은 고침에는 기존 동의 범위(D823)를 그대로 쓴다.
    keep = previous.get("enabled") is True and not authoring.outgrows_consent(previous, doc)
    # 원래 주소가 없을 때만 쓸 새 이름이다. 그사이 없어진 주소를 되살리지 않는다.
    if webhook.is_hook(doc["trigger"]) and "hook" not in request:
        request["hook"] = webhook.new_hook()
    after = authoring._definition(doc, enabled=request["turn_on"] or keep,
                                  origin=previous.get("origin") if before else request["origin"],
                                  hook=trigger.get("hook") or request.get("hook"))
    authoring._carry_turn_off(before, after)
    after["setup_request_id"] = request["id"]
    # 실행 중 바뀌는 상태는 승인 대상에 넣지 않는다. 화면에는 Routines 와 같은 꼴의 줄을 준다.
    baseline = authoring.last_enabled(before) if before and request["turn_on"] else before
    shown = baseline or before
    raises = _raises(baseline, after)
    if baseline and baseline is not before:
        # 카드의 앞쪽은 마지막으로 켜져 있던 값이다. 꺼진 동안 사람이 좁힌 칸을 되돌리는 청은 앞뒤가 같아 보인다
        raises += [key for key in _raises(before, after) if key not in raises]
    card = {"before": authoring.agent_view(shown, status_state={}) if shown else None,
            "after": authoring.agent_view(after, status_state={}), "raises": raises,
            "warnings": warnings}
    if target is None:
        request["target"] = after["id"]
    return card, (before, after)


def _history(request):
    return {"created" if request["change"] == "create" else "updated": True,
            "by": request["by"], "approved_by": "human", "request_id": request["id"],
            **({"picked": sorted(request["picked"])} if request.get("picked") else {}),
            "enabled": request["review"]["after"]["enabled"]}


def _cleanup_webhook(ident, definition):
    """승인과 중단 복구가 함께 쓴다. 그사이 다시 붙인 webhook 의 기록은 지우지 않는다."""
    if webhook.is_hook(definition.get("trigger")):
        authoring._drop_changed(ident, definition)      # 이력을 적다 끊긴 승인은 여기까지 오지 못했다
    else:
        webhook.forget(ident)


def applied(request, now):
    """정의와 요청 사이에서 끊긴 경우다. 이력까지 남았으면 그 줄도 다시 쓰지 않는다."""
    ident = request["target"]
    try:
        current = store.definition(ident)
    except ValueError:
        # 깨진 정의는 검토할 때 막는다. 다른 요청의 조회나 이 요청의 거절까지 막지 않는다.
        current = None
    if not isinstance(current, dict) or current.get("setup_request_id") != request["id"]:
        return store.request_recorded(ident, request["id"])
    with store.events_lock(ident):
        if not store.request_recorded(ident, request["id"]):
            authoring._record(ident, now, _history(request), strict=True)
    _cleanup_webhook(ident, current)
    return True


def lock_target(target):
    """정의 잠금 다음에 run.lock 을 쥔다. 도는 중이면 요청에도 쓰지 않는다."""
    return authoring._idle(target)


def apply(request, definitions, now):
    """두 잠금 안에서, 방금 다시 지어 대조한 정의를 한 번 쓴다."""
    ident = request["target"]
    before, after = definitions
    if before is None:
        authoring._archive_previous(ident, now)
    authoring._replace(ident, after, before, now, _history(request), restart=request["turn_on"], strict_history=True,
                       host_session=local_decision_session.get())
    _cleanup_webhook(ident, after)
