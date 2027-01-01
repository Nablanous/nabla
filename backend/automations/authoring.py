"""Routine 의 검증과 쓰기 — runner `agent`(D538) 및 runner `team`(D704) 정의를 쓰는 길은 이 모듈 하나다.

Hermes 가져오기(`hermes_import.service`)가 쓴 정의에는 `runner` 칸이 없다. 옛 파일은 다시 쓰지 않으므로 칸이 없으면
`hermes_import` 로 읽는다. 제안 문서는 정의에서 고칠 수 있는 칸만 담는다(`FIELDS`). 켜기는 사람이 승인한다.
직접 만들면 꺼진 채로 저장한다. 사람이 설정 요청을 승인하면 켜기까지 한 번에 쓴다(D894). 출처(`origin`)는 서버가 적는다.

지은 이는 부르는 쪽이 넘긴다 — 문구에 쓰는 표시 이름(`author`, Del 이면 `Del`)과 이력 줄의 id(`by`, Del 이면 `del`). 이 모듈은 어시스턴트의
이름을 모른다. 주지 않으면 문구는 그 이름을 뺀 문장이고 이력 줄에는 `by` 가 없다.

켜고 끄기(`turn`)도 여기 있다 — 사람의 문(`require_human`)만 부르고, 가져온 Routine 도 이 길로 켠다. 에이전트가 Routine 의 하는 일을 바꾸면
그 켬은 풀린다(`outgrows_consent`, D823) — 사람이 켤 때 본 것의 허락이었다. 웹도 없는 읽기 전용 보고서만 켜 둔 채다. 시간 제한을 늘리면 그 보고서도 풀린다.
그래서 화면은 누를 때 본 것의 지문(`consent_mark`)을 함께 보낸다 — 보고 있던 사이에 에이전트가 바꾼 것은 켜거나 돌리지 않는다(`still_seen`).

쓰기는 모두 `store.definitions_lock()` 안에서 한다(가져오기 · 켜기/끄기 · 삭제와 같은 잠금). 정의 파일 쓰기가 커밋이다 — 그 앞에
쓰는 다음 시각은 커밋이 실패하면 되돌리고, 이력 줄(`automation.changed`)은 커밋 뒤에 적는다. 그래서 실패한 저장은 Routine 을 없거나
그대로 둔다. 고치기와 되돌리기는 그 Routine 의 run.lock 도 쥔다: 일정이 바뀌면 `state.json` 의 다음 시각을 다시 재는데, 실행 중인
run 의 감시자도 끝날 때 그 파일을 쓴다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import available_timezones

from backend import agent_ids, atomic_io, chat_permissions, filelock, plan_terms, projects, roster, storage
from backend import team_compat
from backend.automations import chat_runs, conditions, events as automation_events, schedule, team_routines, store, webhook

log = logging.getLogger(__name__)

RUNNER = 'agent'
TEAM_RUNNER = 'team'
IMPORTED = 'hermes_import'
FIELDS = ('id', 'name', 'description', 'owner', 'trigger', 'task', 'notify', 'limits', 'network',
          'project_id', 'chat', 'mode', 'events', 'guards', 'condition')
# Del 이 짓지 않는 칸 — 팀의 것과 Chat 에서 도는 자리다
_NOT_DEL = {'condition', 'project_id', 'chat', 'mode', 'events', 'guards'}
# 사람이 켤 때 본 것 — 에이전트가 이 칸이나 웹 · 팀의 모드를 바꾸면 꺼진다(`outgrows_consent`)
_AGREED = ('owner', 'task', 'chat', 'project_id')
# 모델이 저장본을 옮겨 적으며 함께 따라오는 칸 — 서버가 정하는 값이라 말없이 버린다
_SERVER_SET = ('schema', 'limits_schema', 'kind', 'runner', 'setup_request_id', 'turned_off', 'edited')
NOTIFY = ('changed', 'every_run', 'never')
# 어시스턴트가 짓는 Routine 이 받는 상한 — 스케줄러가 에이전트 실행에 거는 셋이다(하루 몫 · 노드 시간 한도 · run 의 호출 상한). `steps_per_run` 은 Hermes 의 반복
# 상한(`--max-turns`)이라 에이전트 실행에는 거는 장치가 없다 — 받아 두고 무시하지 않는다
LIMITS = ('daily_runs', 'runtime_seconds', 'max_calls')
# 일정의 세 꼴 - 하나만 적는다. 초안의 개요와 승인 범위는 시간대까지 함께 견준다
SCHEDULES = ('cron', 'every_minutes', 'once_at')
SCHEDULE_KEYS = (*SCHEDULES, 'timezone')
NAME_MAX = 120
DESCRIPTION_MAX = 240
TASK_MAX = 4000
REST_MAX_HOURS = 24           # 한 번에 쉬는 가장 긴 시간(D907)
REST_LOCK_SECONDS = 2         # 스케줄러가 회차를 살피며 `run.lock` 을 쥐는 잠깐을 기다린다


def clock():
    return datetime.now(timezone.utc)


def runner_of(definition):
    runner = definition.get('runner') if isinstance(definition, dict) else None
    return TEAM_RUNNER if runner == 'squad' else runner or IMPORTED


def schema_of(definition):
    """정의의 형식 판 — Decision 조건이면 3, 나머지 중 `chat` 이나 webhook 이면 2 다. 이것을 모르는 앱이 읽기 전용 보고서로 돌리지 않고 모르는 형식이라고 말하게."""
    if 'condition' in definition:
        return 3
    return 2 if chat_runs.chat_of(definition) or webhook.is_hook(definition.get('trigger')) else 1


def is_agent_routine(definition):
    if runner_of(definition) != RUNNER or definition.get('kind') != 'routine':
        return False
    owner = definition.get('owner')
    return (isinstance(owner, dict) and set(owner) == {'agent_id'}
            and isinstance(owner['agent_id'], str) and bool(owner['agent_id'].strip()))


def is_team_routine(definition):
    definition = team_compat.upgrade_routine(definition)
    if runner_of(definition) != TEAM_RUNNER or definition.get('kind') != 'routine':
        return False
    owner = definition.get('owner')
    return (isinstance(owner, dict) and set(owner) == {'team_id'}
            and isinstance(owner['team_id'], str) and bool(owner['team_id'].strip()))


def is_managed_routine(definition):
    return is_agent_routine(definition) or is_team_routine(definition)


def id_problem(ident):
    """새 Routine id 로 쓸 수 없으면 그 까닭(영문 표시 문구, 주어는 id). 쓸 수 있으면 None. 이미 있는지는 보지 않는다(`exists`)."""
    if not isinstance(ident, str) or not store.ID.fullmatch(ident):
        return 'is not a valid routine id (lowercase letters, digits, - and _, starting with a letter, at most 64)'
    if ident.startswith('hermes-'):
        return 'starts with hermes-, which is kept for routines imported from Hermes'
    return None


def exists(ident):
    """그 id 의 정의 파일이 있는가 — 읽히지 않는 파일이어도 자리는 찼다."""
    try:
        return store.path('definition', ident).is_file()
    except ValueError:
        return False


def edit_problem(ident, *, author=None, allow_team=None):
    """이 Routine 을 고칠 수 없으면 그 까닭(주어는 Routine). Del(`author` 지정)은 기존 단일 에이전트 루틴만 고친다."""
    if allow_team is None:
        allow_team = author is None
    if not isinstance(ident, str) or not store.ID.fullmatch(ident):
        return 'is not a valid routine id'
    try:
        row = store.definition(ident)
    except (OSError, ValueError):
        return 'cannot be read'
    if not isinstance(row, dict):
        return 'cannot be read'
    if not row:
        return 'does not exist'
    if runner_of(row) == IMPORTED:
        return 'was imported from Hermes — change it in Hermes'
    chat = chat_runs.chat_of(row)
    if is_team_routine(row) and not allow_team:
        return 'is a team routine — change it in Routines'
    if chat and not allow_team:
        return 'runs in Chat — change it in Routines'
    if webhook.is_hook(row.get('trigger')) and not allow_team:
        return 'runs on a webhook — change it in Routines'
    if not is_managed_routine(row) or row.get('schema') != schema_of(row) or chat and not chat_runs.runnable(chat):
        return f'uses a format {author} cannot change' if author else 'uses a format that cannot be changed'
    return None


def agent_problem(agent_id):
    """이 에이전트에 Routine 을 맡길 수 없으면 그 까닭(주어는 에이전트). 꺼진 에이전트는 문제가 아니다 — 켜질 때까지 건너뛴다."""
    if agent_ids.is_reserved(agent_id):
        return 'is the design assistant; a routine runs on a registered agent'
    agent = roster.get_agent(agent_id) if isinstance(agent_id, str) else None
    if agent is None:
        return 'is not a registered agent'
    # 한 번 묻기 argv 가 없는 터미널 전용 편은 headless 노드로 못 돈다 — 실행 준비의 검증기가 같은 판정으로 거절한다
    if agent.get('surface') == 'pty' and not (agent.get('engine') or {}).get('headless'):
        return 'runs only in a terminal; a routine needs an agent that runs without one'
    terms = plan_terms.interactive_only(agent)
    if terms:
        return f"can't run a routine: {terms}"
    # 사람 없이 도는 run 은 읽기 전용이다 — 그 단을 벤더 장치로 못 거는 에이전트는 맡지 못한다. 실행 직전에 스케줄러가 같은 판정으로 다시 잰다
    rows = {str(m['id']): m for m in storage.list_models() if isinstance(m, dict) and m.get('id')}
    why = chat_permissions.unattended_refusal(agent, rows)
    if why:
        return f"can't be held to read-only, so it can't run a routine: {why}"
    return None


@lru_cache(maxsize=1)
def _zones():
    """정규 IANA 키의 집합. `ZoneInfo` 로 열어 보는 판정은 tzdata 의 폴더 이름(`America` — Windows 에서 PermissionError) · 끝 공백 ·
    백슬래시(Windows 파일 시스템이 풀어 준다)를 받아 그 글자 그대로 저장했다 — 화면(`Intl`)과 다른 OS 는 그 이름을 못 읽는다."""
    return frozenset(available_timezones())


def trigger_of(value, *, now=None, previous=None, allow_on_event=False, allow_webhook=False):
    """계획의 `routine.schedule` 이나 제안의 `trigger` → 저장할 trigger. 틀리면 ValueError(영문 표시 문구).

    `now` 를 주면 한 번 실행이 이미 지났는지도 본다. cron 은 여덟 해 안에 한 번은 와야 한다(`schedule.next_at`).
    cron 은 칸 사이 공백 하나로, 한 번 실행은 오프셋을 둔 ISO 꼴로 맞춘다 — 계획과 제안을 같은 글자로 견주기 위해서다.
    null 인 칸은 없는 칸이다(모델은 안 쓰는 칸을 null 로 채우곤 한다)."""
    if not isinstance(value, dict):
        raise ValueError('The schedule must be an object with cron, every_minutes or once_at and a timezone')
    on_hook = allow_webhook and webhook.is_hook(value)
    unknown = sorted(set(value) - {'kind', 'missed', *SCHEDULE_KEYS})
    if unknown and not on_hook:
        raise ValueError('Unknown schedule fields: ' + ', '.join(unknown))
    value = {k: v for k, v in value.items() if v is not None}
    kind = value.get('kind', 'schedule')
    zone = value.get('timezone')
    if not isinstance(zone, str) or zone not in _zones():
        raise ValueError('The schedule needs an IANA timezone such as Asia/Seoul')
    if on_hook:
        return webhook.validate(value, zone)
    given = [key for key in SCHEDULES if key in value]
    if kind == 'on_event':
        if not allow_on_event:
            raise ValueError('A routine runs on a schedule; the trigger kind must be "schedule"')
        if given:
            raise ValueError('An on_event trigger cannot include cron, every_minutes or once_at')
        return {'kind': 'on_event', 'timezone': zone}
    if kind != 'schedule':
        raise ValueError('A routine runs on a schedule; the trigger kind must be "schedule"')
    if len(given) != 1:
        raise ValueError('Give the schedule exactly one of cron, every_minutes or once_at')
    missed = value.get('missed', 'latest')
    if missed not in ('latest', 'skip'):
        raise ValueError('missed must be "latest" or "skip"')
    out = {'kind': 'schedule', 'timezone': zone, 'missed': missed}
    if 'cron' in value:
        if not isinstance(value['cron'], str):
            raise ValueError('cron must be a five-field cron string such as "0 9 * * 1-5"')
        out['cron'] = ' '.join(value['cron'].split())
        schedule.next_at(out, now or clock())
        return out
    if 'every_minutes' in value:
        out['every_minutes'] = value['every_minutes']
        schedule.validate(out)
        return out
    raw = value['once_at'].strip() if isinstance(value['once_at'], str) else None
    try:
        at = schedule.instant(raw) if raw else None
    except ValueError:
        at = None
    if at is None:
        raise ValueError('once_at must be an ISO time with a UTC offset, such as 2026-11-02T09:00:00+09:00')
    out['once_at'] = datetime.fromisoformat(raw.replace('Z', '+00:00')).isoformat()
    if now is not None and at <= now and out != previous:
        raise ValueError('The one-time run is in the past')
    return out


def daily_share(trigger=None, *, team=False):
    """하루 몫의 기본값 - 그 일정이 하루에 도는 만큼은 돈다(적어도 48, 팀은 24). 15분마다 도는 Routine 이 정오에 멎지 않게."""
    base = (team_routines.TEAM_DEFAULT_LIMITS if team else store.DEFAULT_LIMITS)['daily_runs']
    return max(base, schedule.runs_per_day(trigger)) if trigger else base


def refit_limits(doc, saved):
    """`saved` 를 고치는 문서가 기본값 그대로 들고 온 한도를 뺀다 - 일정이나 도는 자리를 바꾸면 `validate` 가 새것의 기본값을 적는다. 누가 따로 정한 값은 남는다."""
    limits = doc.get('limits')
    if not (saved and isinstance(limits, dict)):
        return doc
    stale, team = set(), 'team_id' in (saved.get('owner') or {})
    before, after = saved.get('trigger'), doc.get('trigger')
    if isinstance(before, dict) and isinstance(after, dict) and any(after.get(key) != before.get(key) for key in SCHEDULES):
        try:
            if limits.get('daily_runs') in (daily_share(team=team), daily_share(before, team=team)):
                stale.add('daily_runs')
        except (KeyError, TypeError, ValueError):       # 이 판이 모르는 앞 일정
            pass
    if (chat_runs.chat_of(saved) is not None) != (doc.get('chat') is not None):
        stale.add('max_calls')                          # Chat 의 차례에는 없는 한도다
    return {**doc, 'limits': {key: value for key, value in limits.items() if key not in stale}}


def validate(doc, *, author=None, now=None, previous_trigger=None, previous_guards=None, allow_team=None):
    """제안 문서 → (정규화한 문서, 오류, 경고). 오류가 있으면 첫 칸은 받은 문서의 사본이다(서버가 정하는 칸만 뺐다). `author` 는 문구의 지은 이다.
    고치기는 저장본의 가드레일(`previous_guards`)을 넘긴다 - 받은 문서가 뺀 경계 칸(`team_routines.STICKY_GUARDS`)은 저장본의 값을 잇는다."""
    if allow_team is None:
        allow_team = author is None
    now = now or clock()
    if not isinstance(doc, dict):
        return {}, ['A routine proposal document must be an object'], []
    doc = {k: copy.deepcopy(v) for k, v in doc.items() if k not in _SERVER_SET}
    errors, warnings, out = [], [], {}

    def given(key, default):
        return default if doc.get(key) is None else doc[key]

    if 'enabled' in doc:
        errors.append(f'{author} saves a routine turned off; the person turns it on in Routines' if author
                      else 'A routine is saved turned off; the person turns it on in Routines')
    if 'origin' in doc:
        errors.append('The server records where a routine came from; leave origin out')
    doc = team_compat.upgrade_routine(doc)
    allowed_fields = set(FIELDS) if allow_team else set(FIELDS) - _NOT_DEL
    unknown = sorted(set(doc) - allowed_fields - {'enabled', 'origin'})
    if unknown:
        errors.append('Unknown routine fields: ' + ', '.join(unknown))
    problem = id_problem(doc.get('id'))
    if problem:
        errors.append(f"Routine id '{doc.get('id')}' {problem}")
    else:
        out['id'] = doc['id']
    name = agent_ids.display_name(doc.get('name'))
    if isinstance(name, str) and 1 <= len(name.strip()) <= NAME_MAX:
        out['name'] = name.strip()
    else:
        errors.append(f'A routine needs a name of 1 to {NAME_MAX} characters')
    description = doc.get('description')
    if description is not None:
        summary = ' '.join(description.split()) if isinstance(description, str) else ''
        if 1 <= len(summary) <= DESCRIPTION_MAX:
            out['description'] = summary
        else:
            errors.append(f'Description must be a short summary of 1 to {DESCRIPTION_MAX} characters')

    owner = doc.get('owner')
    is_team = bool(allow_team and isinstance(owner, dict) and set(owner) == {'team_id'} and isinstance(owner.get('team_id'), str))
    agent_id = owner['agent_id'] if isinstance(owner, dict) and set(owner) == {'agent_id'} and isinstance(owner.get('agent_id'), str) else None
    team_id = owner['team_id'].strip() if is_team else None
    chat = doc.get('chat') if allow_team else None

    mode = 'research'
    if is_team and chat is None:
        raw_mode = given('mode', 'research')
        if raw_mode not in team_routines.MODES:
            errors.append('mode must be "research", "maintain" or "build"')
        else:
            mode = raw_mode
            out['mode'] = mode
    elif allow_team:
        # Chat 의 팀은 사람이 그 팀과 하는 대화다 - 제안, PR 추적, 가드레일은 팀 실행기의 것이다
        only = 'Only team routines outside Chat' if is_team else 'Only team routines'
        if doc.get('mode') not in (None, 'research'):
            errors.append(f'{only} support maintain or build modes')
        if doc.get('events') is not None:
            errors.append(f'{only} support event triggers')
        if doc.get('guards') is not None:
            errors.append(f'{only} support 24/7 guardrails')

    project_row = None
    raw_project = doc.get('project_id') if allow_team else None
    if raw_project is not None:
        if not isinstance(raw_project, str) or not raw_project.strip():
            errors.append('project_id must be a registered project ID')
        else:
            try:
                project_row = projects.get_project(raw_project.strip())
                out['project_id'] = project_row['project_id']
            except projects.ProjectError:
                errors.append(f"Project '{raw_project.strip()}' is not registered")
    if is_team and mode in ('maintain', 'build') and 'project_id' not in out:
        errors.append(f"A {mode} team routine requires a registered project_id")

    if project_row is not None and (is_team or chat is not None):
        autonomy = project_row.get('autonomy') if isinstance(project_row.get('autonomy'), dict) else {}
        if autonomy.get('paused') is True:
            warnings.append(f"Project '{project_row['name']}' is paused; the routine skips its runs until the project is resumed")
        stage = str(autonomy.get('stage') or 'N0')
        min_stage = team_routines.MODE_MIN_STAGE[mode]
        if is_team and team_routines.STAGE_ORDER.get(stage, 0) < team_routines.STAGE_ORDER[min_stage]:
            warnings.append(f"Project '{project_row['name']}' is at {stage}; raise autonomy to {min_stage} before enabling this routine")

    network_flag = given('network', False)
    owned = {'team_id': team_id} if team_id else {'agent_id': agent_id} if agent_id is not None else None
    if owned and chat is not None:
        folder = team_routines.clone_path_of(project_row)
        if project_row is not None and folder is None:
            errors.append(f"Project '{project_row['name']}' has no folder on this computer")
        else:
            block, problems, notes = chat_runs.validate(owned, chat, folder=folder)
            errors += problems
            warnings += notes
            if block is not None:
                out['owner'], out['chat'] = owned, block
    elif team_id:
        s_problem = team_routines.team_problem(team_id, mode=mode, network=(network_flag is True))
        if s_problem:
            errors.append(f"Team '{team_id}' {s_problem}")
        else:
            out['owner'] = owned
    elif owned:
        problem = agent_problem(agent_id)
        if problem:
            errors.append(f"Agent '{agent_id}' {problem}")
        else:
            out['owner'] = owned
    else:
        errors.append(
            'owner must be {"agent_id": "<registered agent id>"} or {"team_id": "<saved team id>"}'
            if allow_team else 'owner must be {"agent_id": "<registered agent id>"}'
        )
    if 'agent_id' in out.get('owner', {}) and (roster.get_agent(agent_id) or {}).get('enabled') is False:
        warnings.append(f"Agent '{agent_id}' is turned off; the routine skips its runs until the agent is turned on")

    event_cfg = None
    if is_team and chat is None and doc.get('events') is not None:
        try:
            event_cfg = automation_events.validate_config(doc.get('events'))
            if event_cfg is not None:
                out['events'] = event_cfg
        except ValueError as exc:
            errors.append(f'Routine events: {exc}')

    if is_team and chat is None:
        raw_guards = doc.get('guards')
        if isinstance(previous_guards, dict) and (raw_guards is None or isinstance(raw_guards, dict)):
            # 이 칸을 모르는 옛 화면 · 스크립트가 고칠 때 수정 범위가 조용히 "제한 없음" 으로 넓어지지 않게 한다. 지우려면 빈 값을 명시한다
            # null 도 뺀 것으로 읽는다(`validate_guards` 가 null 을 기본값으로 읽으므로, 그대로 두면 null 한 줄로 경계가 풀린다)
            kept = {key: copy.deepcopy(previous_guards[key]) for key in team_routines.STICKY_GUARDS
                    if key in previous_guards and (raw_guards or {}).get(key) is None}
            if kept:
                raw_guards = {**(raw_guards or {}), **kept}
        try:
            out['guards'] = team_routines.validate_guards(raw_guards, has_project='project_id' in out)
        except ValueError as exc:
            errors.append(f'Routine guards: {exc}')

    try:
        trig = trigger_of(doc.get('trigger'), now=now, previous=previous_trigger, allow_on_event=is_team and chat is None, allow_webhook=allow_team)
        if trig.get('kind') == 'on_event' and not event_cfg and mode != 'build':
            raise ValueError('An on_event trigger requires at least one subscribed event type or build mode')
        out['trigger'] = trig
    except ValueError as exc:
        errors.append(f'Routine schedule: {exc}')

    task = doc.get('task')
    text = task.get('template') if isinstance(task, dict) and set(task) == {'template'} else None
    if isinstance(text, str) and 1 <= len(text.strip()) <= TASK_MAX:
        out['task'] = {'template': text.strip()}
    else:
        errors.append(f'task must be {{"template": "<what the agent does on each run, 1 to {TASK_MAX} characters>"}}')

    notify = given('notify', {})
    if isinstance(notify, dict) and set(notify) <= {'when'} and notify.get('when', 'changed') in NOTIFY:
        out['notify'] = {'when': notify.get('when', 'changed')}
    else:
        errors.append('notify must be {"when": "changed" | "every_run" | "never"}')

    limits = given('limits', {})
    try:
        if not isinstance(limits, dict):
            raise ValueError('limits must be an object')
        if 'steps_per_run' in limits:
            raise ValueError('steps_per_run limits Hermes iterations, so it applies only to routines imported from Hermes; '
                             + (f'cap a {author} routine' if author else 'cap this routine') + ' with max_calls and runtime_seconds')
        if chat is not None and 'max_calls' in limits:
            raise ValueError('max_calls does not apply to a routine that runs in Chat; cap it with daily_runs and runtime_seconds')
        defaults = dict(team_routines.TEAM_DEFAULT_LIMITS) if is_team else {'runtime_seconds': store.RUNTIME_SECONDS}
        if 'trigger' in out:
            defaults['daily_runs'] = daily_share(out['trigger'], team=is_team)
        merged = {**defaults, **limits}
        out['limits'] = {k: v for k, v in store.limits(merged).items() if k in (LIMITS if chat is None else chat_runs.LIMITS)}
        asked = schedule.runs_per_day(out['trigger']) if 'trigger' in out else 0
        if out['limits']['daily_runs'] < asked:
            warnings.append(f"The schedule asks for up to {asked} runs a day, but the routine stops after {out['limits']['daily_runs']} (limits.daily_runs)")
    except ValueError as exc:
        errors.append(f'Routine limits: {exc}')

    network = given('network', False)
    if isinstance(network, bool):
        out['network'] = network and chat is None
        if network and chat is not None:
            warnings.append('network applies only to a routine that saves a report; in Chat the agent uses its own tools')
    else:
        errors.append('network must be true or false')
    if doc.get('condition') is not None:
        try:
            out['condition'] = conditions.validate(doc['condition'], out)
        except ValueError as exc:
            errors.append(str(exc))
    return (doc if errors else out), errors, warnings


def editable(definition):
    """저장된 정의 → 제안 문서. 켜짐 · 출처 · 형식 칸과 알림 경로는 빠진다 — 그래서 사람이 켜고 끈 것은 초안을 연 뒤에
    저장본이 바뀐 것으로 치지 않는다(`platform_api.saved_hash`)."""
    row = definition if isinstance(definition, dict) else {}
    out = {k: copy.deepcopy(row[k]) for k in FIELDS if k in row}
    if isinstance(out.get('notify'), dict):
        out['notify'] = {'when': out['notify'].get('when', 'changed')}
    if isinstance(out.get('limits'), dict):
        out['limits'] = {k: v for k, v in out['limits'].items() if k in LIMITS}
    if webhook.is_hook(out.get('trigger')):
        out['trigger'].pop('hook', None)            # 주소의 이름은 서버의 것이다
    out['network'] = row.get('network') is True
    return out


def outline(doc, *, now=None):
    """초안 카드와 도구 결과의 개요 — 다음 실행 시각까지. 모양이 틀린 칸은 비워 보인다."""
    doc = doc if isinstance(doc, dict) else {}

    def part(key):
        return doc.get(key) if isinstance(doc.get(key), dict) else {}

    trigger = part('trigger')
    try:
        next_run = schedule.next_at(trigger, (now or clock()))
    except (ValueError, KeyError, TypeError):
        next_run = None
    out = {'id': doc.get('id'), 'name': doc.get('name'), 'agent_id': part('owner').get('agent_id'),
           'schedule': {k: trigger[k] for k in SCHEDULE_KEYS if k in trigger},
           'next_run': next_run, 'notify': part('notify').get('when'), 'network': doc.get('network') is True,
           'limits': doc.get('limits'), 'task_chars': len(part('task').get('template') or '')}
    if part('owner').get('team_id'):
        out['team_id'] = part('owner').get('team_id')
        out['mode'] = doc.get('mode', 'research')
        if doc.get('project_id'):
            out['project_id'] = doc['project_id']
    return out


def _definition(doc, *, enabled, origin, hook=None):
    """저장할 정의. webhook 으로 돌면 주소의 이름을 붙인다 — 고친 것은 앞의 것(`hook`)을 잇는다."""
    doc = copy.deepcopy(doc)
    if webhook.is_hook(doc['trigger']):
        doc['trigger']['hook'] = hook or webhook.new_hook()
    is_team = isinstance(doc.get('owner'), dict) and 'team_id' in doc['owner']
    out = {'schema': schema_of(doc), 'id': doc['id'], 'kind': 'routine', 'name': doc['name'],
           'runner': TEAM_RUNNER if is_team else RUNNER,
           'owner': doc['owner'], 'trigger': doc['trigger'], 'task': doc['task'],
           'notify': {**doc['notify'], 'channels': ['nabla']}, 'limits': doc['limits'], 'limits_schema': store.LIMITS_SCHEMA,
           'network': doc['network'], 'enabled': enabled}
    for optional in ('description', 'project_id', 'chat', 'mode', 'events', 'guards', 'condition'):
        if optional in doc:
            out[optional] = doc[optional]
    if origin:
        out['origin'] = origin
    return out


@contextmanager
def _idle(ident):
    """그 Routine 의 run 이 돌지 않을 때만 — 실행의 감시자가 run.lock 을 쥔 채 끝날 때 `state.json` 을 쓴다(삭제와 같은 규칙)."""
    lease = filelock.exclusive(store.path('state', ident, 'run.lock'), timeout=0)
    try:
        lease.__enter__()
    except TimeoutError:
        raise ValueError('Wait for the routine run to finish before changing it') from None
    try:
        yield
    finally:
        lease.__exit__(None, None, None)


class RoutineNotFoundError(ValueError):
    """수정 대상 Routine 이 저장소에 없다 — HTTP 경로는 404 로, 기존 ValueError 처리기는 그대로 받는다."""


class RoutineConflictError(ValueError):
    """잠금 안에서 다시 읽은 Routine 정의가 호출자의 기준 판과 달라졌다 — HTTP 409."""


class RoutineForbiddenError(ValueError):
    """이 Routine 에 그 동작을 부를 자격이 없는 대화다 — HTTP 403."""


class RoutineValidationError(ValueError):
    """Routine 요청의 값이나 대상이 규칙에 맞지 않는다 — HTTP 422."""


def _current(ident, author):
    problem = edit_problem(ident, author=author)
    if problem:
        if problem == 'does not exist':
            raise RoutineNotFoundError(f"Routine '{ident}' {problem}")
        raise ValueError(f"Routine '{ident}' {problem}")
    return store.definition(ident)


def _change(what, by):
    """이력 줄의 바뀜 칸 — 지은 이의 id(`by`)는 받았을 때만 싣는다."""
    return {what: True, 'by': by} if by else {what: True}


def _record(ident, now, change, *, strict=False):
    """커밋 뒤의 이력 한 줄. 일반 작성은 실패 시 경고만, 이력까지 복구하는 복합 트랜잭션은 예외를 전파한다."""
    try:
        store.event(ident, now.isoformat(), 'automation.changed', **change)
    except OSError:
        if strict:
            raise
        log.warning('The Routine was saved, but its history could not be updated')


def _remember_enabled(ident, current):
    """끄기 직전에만 남긴다. 꺼진 동안의 편집은 이 사본을 덮지 않는다."""
    path = store.path('state', ident, 'last-enabled.json')
    try:
        atomic_io.write_json(path, current)
    except OSError:
        # 끄는 일은 계속하되 더 오래된 사본도 쓸 수 없게 한다.
        atomic_io.unlink(path, missing_ok=True)
        log.warning('Could not keep the last enabled settings for routine %s', ident)


def last_enabled(current):
    """켜기 검토용이다. 지금 켜져 있으면 저장본 자체가 가장 최근의 정의다."""
    if current.get('enabled') is True:
        return current
    ident = current['id']
    try:
        row = store.read(store.path('state', ident, 'last-enabled.json'))
        if (isinstance(row, dict) and row.get('id') == ident and row.get('enabled') is True
                and is_managed_routine(row) and row.get('schema') == schema_of(row)
                and isinstance(row.get('trigger'), dict) and isinstance(row.get('task'), dict)
                and isinstance(row.get('name'), str) and isinstance(row.get('limits'), dict) and _time_limit(row)
                and ('chat' not in row or chat_runs.runnable(row['chat']))):
            return {**row, 'enabled': False}
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass
    return None


def _settings_changed(before, after):
    """이름과 설명 말고 실행 설정이 달라졌는가."""
    return any(before.get(key) != after.get(key) for key in FIELDS if key not in ('name', 'description'))


def _carry_turn_off(current, definition):
    """승인 전에 보여 주는 정의와 저장할 정의에 같은 끔 표시를 남긴다."""
    if definition['enabled']:
        definition.pop('turned_off', None)
    elif current and not current.get('enabled'):
        # 꺼진 동안에는 되돌리기나 승인도 마지막으로 끈 사람을 바꾸지 않는다.
        definition.pop('turned_off', None)
        if 'turned_off' in current:
            off = current['turned_off']
            if isinstance(off, dict) and off.get('reason') and _settings_changed(current, definition):
                off = {**off, 'changed': True}
            definition['turned_off'] = off


def _resting(ident):
    """쉬고 있으면 그 기록(D907), 아니면 None. 상태가 읽히지 않아도 고치기는 막지 않는다."""
    try:
        return store.state(ident).get('rest')
    except (AttributeError, OSError, ValueError):
        return None


def _check_decision_activation(row, host_session):
    """켜기 전에 확인한다. 거절한 회차는 일정도 정의도 바꾸지 않는다."""
    if row.get('condition') and not host_session:
        raise ValueError('Turn on this routine on the computer where it runs.')


def _decision_consent(row, previous=None, *, locally_enabled=False):
    """이 PC 의 브라우저에서 켠 루틴 조건과 팀 도구의 동의 범위만 잇는다. 원격 켜기와 옛 정의는 기본 거절이다."""
    row.pop('decision_consent', None)
    row.pop('condition_epoch', None)
    team_tools = is_team_routine(row) and row.get('network') is True
    if not (row.get('enabled') is True and (row.get('condition') or team_tools)):
        return
    mark = consent_mark(row)
    if locally_enabled or (previous and previous.get('enabled') is True and previous.get('decision_consent') == mark):
        row['decision_consent'] = mark
        if row.get('condition'):
            row['condition_epoch'] = uuid.uuid4().hex if locally_enabled else previous.get('condition_epoch')


def _replace(ident, definition, current, now, change, *, strict_history=False, restart=False, end_rest=True, host_session=False):
    if restart:
        _check_decision_activation(definition, host_session)
    _decision_consent(definition, current, locally_enabled=restart and host_session)
    if current is None:
        # 삭제 뒤 정리가 끊겼어도 같은 id 의 옛 정의를 물려받지 않는다.
        atomic_io.unlink(store.path('state', ident, 'last-enabled.json'), missing_ok=True)
    elif current.get('enabled') is True and not definition['enabled']:
        _remember_enabled(ident, current)
    _carry_turn_off(current, definition)
    state = None
    retimed = current is None or restart or definition['trigger'] != current.get('trigger')
    rest = _resting(ident) if end_rest and not retimed else None
    if retimed or rest:
        next_run = schedule.upcoming(definition['trigger'], rest['regular'], now) if rest else schedule.next_at(definition['trigger'], now)
        if restart:
            check_start(definition['trigger'], next_run)
        path = store.path('state', ident, 'state.json')
        previous = atomic_io.read_bytes(path) if path.exists() else None
        if current is None:
            state = {'state': {}, 'next_run': next_run, 'successes': 0, 'completion': None}
        else:
            state = {**store.state(ident), 'next_run': next_run}
            state.pop('rest', None)
            if restart:
                state.pop('decision', None)
                state.pop('trouble', None)
        store.write_state(ident, state)
    try:
        atomic_io.write_json(store.path('definition', ident), definition)
    except BaseException:
        # 정의가 커밋이다. 앞서 적은 다음 때는 파일의 유무까지 되돌린다.
        if state is not None:
            if previous is None:
                atomic_io.unlink(path, missing_ok=True)
            else:
                atomic_io.write_bytes(path, previous)
        raise
    _record(ident, now, change, strict=strict_history)
    if current is not None and webhook_mark(definition) != webhook_mark(current):      # 새로 만든 것에는 기다리던 요청이 없다
        _drop_changed(ident, definition)
    if state is None:
        try:
            state = store.state(ident)
        except (OSError, ValueError):
            state = {}
    return state if isinstance(state, dict) else {}


def _reaches_out(row):
    """읽고 적기만 하는 보고서를 넘는가 — Chat 에서 돌거나, 웹이 열려 있거나, 팀이 프로젝트를 고친다(`maintain` · `build`)."""
    return chat_runs.chat_of(row) is not None or row.get('network') is True or team_routines.mode_of(row) != 'research'


def _agreed(row):
    fields = [*(row.get(key) for key in _AGREED), row.get('network') is True, team_routines.mode_of(row)]
    if 'condition' in row:  # 조건이 없는 기존 정의의 지문은 바꾸지 않는다
        trigger = {key: value for key, value in row['trigger'].items() if key != 'hook'}
        fields.extend([row['condition'], trigger, row.get('limits')])
    return fields


def webhook_mark(row):
    """받은 요청으로 할 일과 받는 조건의 지문. 회차의 시간 제한은 들어가지 않는다."""
    terms = webhook.terms(row.get('trigger'))
    if terms is None:
        return None
    said = [*_agreed(row), terms]
    if row.get('condition'):
        said.append(row.get('condition_epoch'))
    return hashlib.sha256(json.dumps(said, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _drop_changed(ident, definition):
    """다른 설정으로 받아 두고 기다리던 webhook 요청을 버린다."""
    try:
        webhook.drop_waiting(ident, 'changed', keep_mark=webhook_mark(definition))
    except Exception:
        # 정의는 이미 저장했다. 남은 요청은 시작할 때 지문을 다시 대조한다.
        log.warning('The Routine was saved, but its waiting webhook requests could not be cleared')


def _time_limit(row):
    """한 회차에 실제로 걸리는 시간 제한 — 스케줄러가 읽는 것과 같다. 읽을 수 없는 한도는 돌지 못하므로 0 이다."""
    try:
        return store.limits(row.get('limits'))['runtime_seconds']
    except (AttributeError, TypeError, ValueError):
        return 0


def consent_mark(row):
    """켜기와 지금 실행이 허락하는 것의 지문 — 에이전트가 바꾸면 켬이 풀리는 칸과 시간 제한이다. 조건이 있으면 일정과 한도도 묶는다."""
    said = [*_agreed(row), webhook.terms(row.get('trigger')), _time_limit(row)]
    return hashlib.sha256(json.dumps(said, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def agent_view(row, *, status_state=None):
    row = {**row, 'consent': consent_mark(row)}
    if row.get('condition'):
        row['condition_display'] = conditions.display(row['condition'])
    try:
        return store.view(row['id'], row=row, status_state=status_state)
    except (OSError, ValueError, TypeError, AttributeError):
        log.warning('Could not read run state for routine %s', row['id'])
        return {**row, 'status': {'unavailable': True}}


def still_seen(row, seen):
    """사람이 누른 것이 화면에서 본 그것인가 — 그사이 하는 일이 바뀌었으면 ValueError 다. 지문을 보내지 않은 부름은 그대로 받는다."""
    if seen is not None and seen != consent_mark(row):
        raise ValueError('It was just changed, so read it again first')


def outgrows_consent(before, after):
    """에이전트의 이 고침이 사람이 켤 때 본 것을 넘는가 — 바깥에서 부르는 문(webhook)이 생기거나 달라졌거나, 시간 제한이 길어졌거나, 보고서를 넘는(또는 넘게 된)
    Routine 의 하는 일이 달라졌다. 일정으로 도는, 웹도 없는 읽기 전용 보고서는 하는 일을 바꿔도 읽은 것을 내보내거나 무엇을 고칠 길이 없어 넘지 않는다(D538)."""
    if webhook.terms(before.get('trigger')) != webhook.terms(after.get('trigger')) or _time_limit(after) > _time_limit(before):
        return True
    return ('condition' in before or 'condition' in after or _reaches_out(before) or _reaches_out(after)) and _agreed(before) != _agreed(after)


def _mark_off(saved, by, reason, now):
    """정의에는 까닭이 없어도 null 을 두고, 이력은 D823 의 기존 꼴을 지킨다."""
    saved['turned_off'] = {'by': by, 'reason': reason, 'at': now.isoformat()}
    change = {'enabled': False, **({'by': by} if by else {})}
    if reason is not None:
        change['reason'] = reason
    return change


def _commit_update(ident, doc, current, *, by, now, strict_history=False, by_agent=False):
    before = current.get('trigger') or {}
    if doc['trigger'] != before:
        trigger_of(doc['trigger'], now=now, allow_on_event=isinstance(doc.get('owner'), dict) and 'team_id' in doc['owner'], allow_webhook=True)
    on = current.get('enabled') is True
    withdrawn = on and (by_agent or 'condition' in current or 'condition' in doc) and outgrows_consent(current, doc)
    saved = _definition(doc, enabled=on and not withdrawn, origin=current.get('origin'), hook=before.get('hook'))
    if 'setup_request_id' in current:
        saved['setup_request_id'] = current['setup_request_id']
    off = _mark_off(saved, by, None, now) if withdrawn else None
    if on and by_agent and not withdrawn and (current.get('edited') or _settings_changed(current, saved)):
        saved['edited'] = True      # 켠 사람이 아직 보지 못한 고침이다. 사람이 저장하거나 켜고 끄면 사라진다
    state = _replace(ident, saved, current, now, _change('updated', by), strict_history=strict_history)
    if off:
        _record(ident, now, off)
    if webhook.is_hook(before) and not webhook.is_hook(saved['trigger']):
        webhook.forget(ident)
    return saved, state


def _archive_previous(ident, now):
    # 지운 Routine 의 이력을 새 정의에 붙이지 않는다(가져오기와 같은 규칙)
    if store.path('state', ident, 'events.json').exists():
        store.archive_deleted_events(ident, now.isoformat(), now.strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8])


def create(doc, *, origin, by=None, now=None, start=False):
    """`validate` 를 지난 문서를 새 Routine 으로 꺼진 채 쓴다. 같은 id 의 정의가 있으면 ValueError — 덮어쓰지 않는다. `by` 는 이력 줄의 지은 이다."""
    now = now or clock()
    ident = doc['id']
    with store.definitions_lock():
        if store.path('definition', ident).exists():
            raise ValueError('A routine with this ID already exists. Choose a new routine ID or plan an update.')
        _archive_previous(ident, now)
        definition = _definition(doc, enabled=start, origin=origin)
        _replace(ident, definition, None, now, _change('created', by), restart=start)
    return definition


def update_with(ident, transform, *, by=None, author=None, now=None, by_agent=False, turn_off=None):
    """`store.definitions_lock()` 안에서 최신 저장본을 읽어 `transform(current, now)` 결과를 원자적으로 커밋한다. `by_agent` 는 에이전트가 고친 것이다 - 사람이
    켤 때 본 것을 넘으면 꺼진 채 저장한다(`outgrows_consent`).

    `transform(current, effective_now)` 는 검증을 통과한 `(doc, meta)` 를 돌려준다. 끄기만 할 때는 `doc` 이 None 이다.
    읽기 · 부분 병합 · 검증 · `next_run` 갱신 · 정의 쓰기를 한 잠금으로 직렬화해
    동시 수정 시 한쪽 변경이 사라지거나 `next_run` 이 저장 일정과 어긋나는 일을 막는다.
    → `(saved, state, meta)`.
    """
    with store.definitions_lock():
        current = _current(ident, author)
        effective_now = now or clock()
        doc, meta = transform(current, effective_now)
        if turn_off is not None:
            if not by_agent or doc is not None:
                raise ValueError('Turn off the routine separately from edits.')
            # 끄기만 하면 실행 중에도 일정과 상태 파일을 건드리지 않는다.
            if not current.get('enabled'):
                return current, store.state(ident), meta
            saved = {**current, 'enabled': False}
            edited = saved.pop('edited', False)
            off = _mark_off(saved, by, turn_off, effective_now)
            if edited:
                saved['turned_off']['changed'] = True      # 까닭이 앞서 고친 것을 가리지 않게 카드가 설정도 보인다
            return saved, _replace(ident, saved, current, effective_now, off, end_rest=False), meta
        if not isinstance(doc, dict) or doc.get('id') != ident:
            raise ValueError('The routine ID cannot be changed')
        with _idle(ident):
            saved, state = _commit_update(ident, doc, current, by=by, now=effective_now, by_agent=by_agent)
    return saved, state, meta


def update(doc, *, by=None, author=None, now=None, expected=None):
    """Nabla 가 관리하는 Routine 을 `validate` 를 지난 문서로 고친다. 켜짐과 출처는 저장본 그대로다. 저장한 정의를 돌려준다.

    `expected` 에 기준 수정 가능 문서(`editable(current)`)를 넘기면 잠금 안에서 최신 저장본과 대조하고,
    그사이 다른 쓰기가 있었으면 `RoutineConflictError` 를 낸다.
    """
    ident = doc['id']
    with store.definitions_lock():
        current = _current(ident, author)
        if expected is not None and editable(current) != expected:
            raise RoutineConflictError('This routine changed since you loaded it. Reload and try again.')
        effective_now = now or clock()
        with _idle(ident):
            saved, _ = _commit_update(ident, doc, current, by=by, now=effective_now)
    return saved


def check_start(trigger, next_run):
    """사람이 켜는 두 길의 공통 검사다(D823, D894)."""
    if next_run is None and trigger.get('once_at'):
        raise ValueError('The one-time run is in the past. Choose a new time before turning it on.')


def rest(ident, until, reason, *, thread_id, by=None, now=None):
    """되풀이하는 Chat Routine 을 `until` 까지 쉬게 한다(D907) → `(정의, 상태, 경고)`. 그 Routine 의 대화에서만 부른다. 도는 회차 안에서 부르므로 상태의 `next_run` 과 `rest` 만
    바꾼다. `regular` 는 쉬지 않았으면 돌았을 때다 - 쉬는 동안 거기서부터 들여다보고, 쉼이 먼저 끝나면 거기서부터 이어 간다."""
    now = (now or clock()).astimezone(timezone.utc)
    try:
        wake = schedule.instant(until)
    except (AttributeError, TypeError, ValueError):
        wake = now
    if wake <= now:
        raise RoutineValidationError('rest.until must be a future ISO time with a UTC offset, such as 2027-01-01T14:00:00+09:00.')
    with store.definitions_lock():
        current = _current(ident, None)
        trigger = current['trigger']
        if chat_runs.chat_of(current) is None or not (trigger.get('cron') or trigger.get('every_minutes')):
            raise RoutineValidationError('Only a recurring routine that runs in Chat can rest.')
        lease = filelock.exclusive(store.path('state', ident, 'run.lock'), timeout=REST_LOCK_SECONDS)
        try:
            lease.__enter__()
        except TimeoutError:
            raise ValueError('The routine is being updated. Try again in a moment.') from None
        try:
            state = store.state(ident)
            if not thread_id or thread_id not in [(state.get(key) or {}).get('thread_id') for key in ('active_chat', 'chat')]:
                raise RoutineForbiddenError("Only the routine's own chat can put it to rest.")
            if not current.get('enabled'):
                return current, state, ['This routine is turned off, so it was not put to rest.']
            before = state.pop('rest', None)
            regular = schedule.upcoming(trigger, before['regular'] if before else state['next_run'], now)
            if wake <= schedule.instant(regular):
                if before:
                    state['next_run'] = regular
                    store.write_state(ident, state)
                return current, state, ['The next scheduled run is already at or after that time, so the routine is not resting.']
            longest, warnings = now + timedelta(hours=REST_MAX_HOURS), []
            if wake > longest:
                wake, warnings = longest, ['Rest is capped at 24 hours, so it was shortened to 24 hours from now.']
            until = wake.isoformat()
            state.update(next_run=until, rest={'until': until, 'reason': reason, 'by': by, 'at': now.isoformat(), 'regular': regular})
            store.write_state(ident, state)
        finally:
            lease.__exit__(None, None, None)
        try:
            store.event(ident, now.isoformat(), 'automation.resting', until=until, reason=reason, **({'by': by} if by else {}))
        except (OSError, TimeoutError):
            log.warning('A routine is resting, but its history could not be updated')
    return current, state, warnings


def _start_from(ident, trigger, now):
    """다음 때를 지금부터 다시 잰다. 꺼 둔 동안 지나간 때는 놓친 회차가 아니다 - 그대로 두면 며칠 뒤에 켜자마자 돈다. 간격은 켠 때부터 센다. 앞서 알린 탈(`news`)과 쉼(`rest`)도 잊는다."""
    try:
        next_run = schedule.next_at(trigger, now)
    except (AttributeError, KeyError, TypeError, ValueError):
        return                                      # 이 판이 모르는 일정이다 - 스케줄러가 까닭을 적는다
    check_start(trigger, next_run)
    try:
        with filelock.exclusive(store.path('state', ident, 'run.lock'), timeout=1):
            kept = {key: value for key, value in store.state(ident).items() if key not in ('trouble', 'rest', 'decision')}
            store.write_state(ident, {**kept, 'next_run': next_run})
    except (TimeoutError, TypeError, ValueError):   # 도는 회차가 쥐고 있거나 읽히지 않는 상태다 - 스위치는 그래도 움직인다
        log.warning('Routine %s was turned on, but its next run could not be set', ident)


def turn(ident, on, *, now=None, seen=None, recheck=None, host_session=False):
    """켜거나 끈다 - 사람의 문만 부른다. 가져온 Routine 도 받는다. 켤 때 `seen` 은 그 사람이 본 것의 지문이다(`still_seen`). `recheck` 는 자물쇠 안, 쓰기 바로 앞에서 부른다. 저장한 정의를 돌려준다."""
    now = now or clock()
    with store.definitions_lock():
        row = store.definition(ident)
        if not row:
            raise RoutineNotFoundError('Routine not found')
        if recheck is not None:
            recheck()
        if row.get('enabled') is not on:
            if on:
                still_seen(row, seen)
                _check_decision_activation(row, host_session)
                _start_from(ident, row.get('trigger'), now)
            elif is_managed_routine(row):
                _remember_enabled(ident, row)
            row.pop('turned_off', None)
            row.pop('edited', None)
            row['enabled'] = on
            _decision_consent(row, locally_enabled=on and host_session)
            atomic_io.write_json(store.path('definition', ident), row)
            _record(ident, now, {'enabled': on})
    return row


def renew_address(ident, *, now=None):
    """webhook 의 주소를 새것으로 바꾼다 — 앞 주소는 그때부터 모르는 주소다. (앞의 trigger, 새 trigger)를 돌려준다. 사람의 문만 부른다."""
    now = now or clock()
    with store.definitions_lock():
        row = store.definition(ident)
        if not row:
            raise RoutineNotFoundError('Routine not found')
        before = row.get('trigger')
        if not webhook.is_hook(before):
            raise ValueError('This routine does not run on a webhook')
        row['trigger'] = {**before, 'hook': webhook.new_hook()}
        atomic_io.write_json(store.path('definition', ident), row)
        _record(ident, now, {'address': True})
    return before, row['trigger']


def restore(previous, *, author=None, now=None):
    """Undo — 고치기 전에 남긴 정의(`previous`)를 다시 쓴다. 켜짐은 지금 것을 둔다(사람만 켜고 끈다)."""
    ident = previous.get('id') if isinstance(previous, dict) else None
    allowed_runners = (RUNNER, TEAM_RUNNER) if author is None else (RUNNER,)
    if runner_of(previous) not in allowed_runners or id_problem(ident):
        raise ValueError('The copy made before this change cannot be read.')
    with store.definitions_lock():
        current = _current(ident, author)
        effective_now = now or clock()
        with _idle(ident):
            enabled = current.get('enabled') is True
            if ('condition' in current or 'condition' in previous) and outgrows_consent(current, previous):
                enabled = False
            saved = {**copy.deepcopy(previous), 'enabled': enabled}
            _replace(ident, saved, current, effective_now, {'restored': True})
    return saved
