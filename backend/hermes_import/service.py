"""확인된 preview만 가져온다. 원본 일정은 자동으로 바꾸지 않는다."""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from backend import atomic_io, audit, filelock, notifications, repository_edit, roster, storage
from backend.automations import chat_runs, schedule, store, webhook
from backend.hermes_import import discovery
from backend.hermes_import.probe import CONTEXT_WARNING, DRIFT_WARNING, name, routine_toolsets, safe_text

log = logging.getLogger(__name__)
PROFILE_FIELDS = ('profile', 'home', 'host', 'distro', 'command')


def now():
    return datetime.now(timezone.utc)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def source_digest(job, *, legacy=False):
    # 옛 탐침은 스냅숏 칸을 직렬화하지 않았다. 옛 장부의 지문은 그 꼴로 비교한다.
    return digest({k: v for k, v in job.items() if not legacy or k not in ('model_snapshot', 'provider_snapshot')})


def choose_run_profile(source, selected, profiles):
    run = profiles.get(source['id'] if selected is None else selected)
    if not run:
        raise ValueError('A selected run profile is no longer available')
    if (run.get('host'), run.get('distro')) != (source.get('host'), source.get('distro')):
        raise ValueError('Choose a run profile on the same host and WSL distribution as the source')
    return run


def profile_signature(profile):
    return {k: profile.get(k) for k in (*PROFILE_FIELDS, 'id', 'model', 'provider', 'memory', 'error')}


def execution_settings(job, *, separate, source=None):
    execution = {k: job.get(k) for k in ('model', 'provider', 'toolsets', 'workdir')}
    pinned, configured = [], []
    if separate:
        for axis in ('model', 'provider'):
            if not execution[axis] and job.get(axis + '_snapshot'):
                execution[axis] = job[axis + '_snapshot']
                pinned.append(axis)
            elif not execution[axis] and name((source or {}).get(axis)):
                execution[axis] = name(source[axis])
                configured.append(axis)
    return execution, pinned, configured


def agent_id(profile):
    return 'hermes-' + profile['id'][:24]


def same_imported_agent(existing, expected):
    # Probe 기록·표시 이름은 실행 정체성이 아니다. 출처와 실행 설정의 변경은 충돌로 남긴다.
    # 손으로 고친 로스터 편의 `engine` 이 객체가 아니면(목록 · null) 실행 설정이 없는 것이다 - 같지 않다(로스터 목록이 이 판정을 지난다)
    engine = existing.get('engine') if isinstance(existing.get('engine'), dict) else {}
    return (existing.get('source') == roster.USER_SOURCE and
            all(existing.get(k) == expected.get(k) for k in
                ('id', 'description', 'runtime', 'harness_mode', 'transport')) and
            all(engine.get(k) == expected['engine'].get(k) for k in
                ('command', 'args', 'env', 'output', 'plugins')))


def routine_id(profile, job):
    return 'hermes-' + digest([profile['id'], job['id']])[:24]


# ── 가져오기 장부(D172 §5.5 · D195) ─────────────────────────────────────────────
# 가져온 Hermes 프로필은 로스터 파일에 출처 칸이 없다. 기반 판정(`roster.agent_class`)의 근거는 가져오기만 쓰는 서버 파일 —
# 남은 Routine 의 정의 · 바인딩, 그리고 이 장부다. 장부는 로스터 파일 밖에 두므로 다시 가져오기와 Routine 삭제가 에이전트
# 파일의 바이트를 바꾸지 않는다. 쓰기는 `store.definitions_lock()` 안에서만 한다.
def ledger_path():
    return storage.root() / 'config' / 'hermes-import-agents.json'


def _ledger():
    try:
        doc = store.read(ledger_path(), {})
    except (OSError, ValueError):       # 깨진 장부는 근거가 없는 것과 같다 — 판정이 죽지 않게
        doc = {}
    agents = doc.get('agents') if isinstance(doc, dict) else None
    return agents if isinstance(agents, dict) else {}


def _record_agents(rows):
    """`{에이전트 id: 실행 프로필}` 을 장부에 더한다. 잠금 안에서 부른다."""
    agents = _ledger()
    agents.update({aid: {k: run.get(k) for k in PROFILE_FIELDS} for aid, run in rows.items()})
    atomic_io.write_json(ledger_path(), {'schema': 1, 'agents': agents})


def _run_profile(run):
    """바인딩 · 장부의 실행 프로필 칸에서 감지의 id 규칙으로 id 를 다시 지은 프로필."""
    fields = {k: run.get(k) for k in PROFILE_FIELDS}
    return {**fields, 'id': discovery.profile_id(fields)}


# 기록 하나를 읽다 깨지면 그 기록만 근거에서 빠진다 - 로스터 목록(D705)이 편마다 이 판정을 지나므로 기록 하나가 목록 전체를 죽이면 안 된다.
# 손으로 고친 바인딩(목록 · 글 · 숫자)은 `normalize_binding` 에서 `TypeError`, 짝 없는 surrogate 가 든 `home` 은 `profile_id` 의 utf-8 에서
# `UnicodeEncodeError`, 폴더가 된 바인딩 파일은 `OSError` 로 터진다.
_UNREADABLE_RECORD = (TypeError, ValueError, KeyError, AttributeError, UnicodeError, OSError)


def _profile_reaching(run, aid):
    profile = _run_profile(run) if isinstance(run, dict) else None
    return profile if profile and agent_id(profile) == aid else None


def import_record(aid):
    """이 에이전트 id 의 가져오기 기록 — 남은 Routine(정의의 `owner.agent_id` + 바인딩의 `run`)이나 장부. 실행 프로필(id 포함) 또는 None.

    `hermes-` 접두사 · 설명 · manifest 꼴은 근거가 아니다 — 기록의 실행 프로필이 `agent_id` 규칙으로 이 id 에 닿아야 한다.
    깨진 바인딩은 그 Routine 만 건너뛰고 장부로 넘어가며, 깨진 장부 편은 근거가 없는 것과 같다."""
    for row in store.list_definitions():
        owner = row.get('owner') if isinstance(row.get('owner'), dict) else {}     # 손으로 고친 정의의 틀린 꼴은 근거가 아니다
        if owner.get('agent_id') != aid:
            continue
        try:
            profile = _profile_reaching((store.binding(row['id']) or {}).get('run'), aid)
        except _UNREADABLE_RECORD:
            continue
        if profile:
            return profile
    try:
        return _profile_reaching(_ledger().get(aid), aid)
    except _UNREADABLE_RECORD:
        return None


def is_imported_agent(doc):
    """가져오기가 들인 기반 편인가 — 가져오기 기록과 실행 정체성(가져오기 자신의 `same_imported_agent`)이 함께 설 때만(D172 §5.5)."""
    aid = doc.get('id') if isinstance(doc, dict) else None
    profile = import_record(aid) if isinstance(aid, str) else None
    if profile is None:
        return False
    try:
        return same_imported_agent(doc, manifest(profile))
    except (KeyError, TypeError):
        return False


def _remember_binding(bound):
    """Routine 의 바인딩을 지우기 전에 근거를 다시 재고 장부에 적는다 — 실행 정체성이 서는 편만. 잠금 안에서 부른다."""
    run = (bound or {}).get('run')
    if not isinstance(run, dict):
        return
    profile = _run_profile(run)
    doc = roster.get_agent(agent_id(profile))
    try:
        same = bool(doc) and same_imported_agent(doc, manifest(profile))
    except (KeyError, TypeError):
        same = False
    if same:
        _record_agents({doc['id']: profile})


def trigger(job, profile=None, timezone_name=None):
    source = job.get('schedule')
    source = {'kind': 'cron', 'expr': source} if isinstance(source, str) else source or {}
    tz = job.get('timezone') or source.get('timezone') or (profile or {}).get('timezone') or timezone_name
    if not tz:
        if source.get('kind') == 'once':
            tz = 'UTC'
        else:
            raise ValueError('Choose an IANA schedule timezone for profiles without one')
    out = {'kind': 'schedule', 'timezone': tz, 'missed': 'latest'}
    if source.get('kind') == 'cron':
        out['cron'] = source.get('expr', '')
    elif source.get('kind') == 'once':
        out['once_at'] = source.get('run_at', '')
    else:
        raise ValueError('Only five-field cron and one-time schedules can be imported')
    try:
        schedule.validate(out)
    except (ValueError, KeyError):
        raise ValueError('The schedule needs a valid cron expression, UTC offset and IANA timezone') from None
    return out


def preview_path(ident):
    return store.path('state', 'preview-' + ident, 'preview.json')


def preview(profile_ids=None, overrides=None, timezone_name=None, run_profiles=None):
    detected = discovery.detect()
    profiles = [p for p in detected['profiles'] if not profile_ids or p['id'] in profile_ids]
    if profile_ids and set(profile_ids) - {p['id'] for p in profiles}:
        raise ValueError('A selected profile is no longer available')
    run_profiles = run_profiles or {}
    if set(run_profiles) - {p['id'] for p in profiles}:
        raise ValueError('Run profiles name a source outside this preview')
    available = {p['id']: p for p in detected['profiles']}
    overrides = overrides or {}
    entries, public, warnings = [], [], []
    for profile in profiles:
        run_profile = choose_run_profile(profile, run_profiles.get(profile['id']), available)
        warning = CONTEXT_WARNING + ' Run as profile: ' + safe_text(run_profile['profile'], 120) + '.'
        if warning not in warnings:
            warnings.append(warning)
        jobs = []
        for job in profile.get('jobs') or []:
            rid = routine_id(profile, job)
            problems = list(job.get('problems') or [])
            separate = run_profile['id'] != profile['id']
            execution, pinned, configured = execution_settings(job, separate=separate, source=profile)
            if separate and all(execution[k] for k in ('model', 'provider')):
                problems = [p for p in problems if p != DRIFT_WARNING]
            if separate and not all(execution[k] for k in ('model', 'provider')):
                problems.append('The source model and provider must resolve to safe names before importing into another profile')
            if not discovery.is_named_profile(profile):
                problems.append('A Hermes root cannot be a source profile; choose a named profile')
            if not discovery.is_named_profile(run_profile):
                problems.append('A Hermes root cannot be a run profile; choose a named profile')
            if run_profile.get('error'):
                problems.append('The run profile cannot be read safely')
            if not run_profile.get('command'):
                problems.append('Hermes is not on PATH for this host')
            try:
                sch = trigger(job, profile, timezone_name)
                if sch.get('once_at') and schedule.instant(sch['once_at']) <= now():
                    problems.append('The one-time reminder is in the past')
                elif not sch.get('once_at'):
                    schedule.next_at(sch, now())
            except (ValueError, KeyError) as exc:
                sch = {}
                problems.append(safe_text(str(exc), 200))
            cap = store.limits(overrides.get(rid))
            aid = agent_id(run_profile)
            existing = roster.get_agent(aid)
            expected = manifest(run_profile)
            if existing and not same_imported_agent(existing, expected):
                problems.append('The imported agent ID already belongs to a different agent')
            old = store.definition(rid)
            if old:
                problems.append('This job already has a Routine; keep or disable it in Automations')
            entry = {'id': rid, 'agent_id': aid, 'job': job, 'profile': profile, 'run_profile': profile_signature(run_profile),
                     'execution': execution, 'trigger': sch,
                     'limits': cap, 'problems': sorted(set(problems)), 'fingerprint': digest(job)}
            entries.append(entry)
            jobs.append({'id': rid, 'job_id': job['id'], 'name': job['name'], 'status': "can't import" if problems else 'ready',
                         'reasons': entry['problems'], 'trigger': sch, 'limits': cap, 'original_enabled': job.get('enabled'),
                         'original_delivery': job.get('delivery'), 'delivery': 'Nabla only', 'shadow': True,
                         'execution': {k: execution[k] for k in ('model', 'provider')},
                         'pinned_from_source_snapshot': pinned, 'pinned_from_source_config': configured})
        public.append({**discovery.public_profile(profile), 'agent_id': agent_id(run_profile),
                       'run_profile': discovery.public_profile(run_profile), 'jobs': jobs})
    if set(overrides) - {entry['id'] for entry in entries}:
        raise ValueError('Limits name a job outside this preview')
    ident = uuid.uuid4().hex
    expires = (now() + timedelta(minutes=15)).isoformat()
    atomic_io.write_json(preview_path(ident), {'id': ident, 'expires': expires, 'entries': entries})
    return {'preview_id': ident, 'expires': expires, 'profiles': public, 'errors': detected['errors'],
            'warnings': warnings}


def manifest(profile):
    command = 'wsl.exe' if profile.get('host') == 'wsl' else profile.get('command')
    # 로스터는 프로필 참조다. 예약 실행의 환경·시간 제한은 전용 어댑터가 담당한다.
    args = ['chat', '-q', '{prompt}', '--max-turns', '20', '--source', 'tool',
            '-t', ','.join(routine_toolsets())]
    env = {'HERMES_HOME': profile['home']}
    if profile.get('host') == 'wsl':
        args = ['-d', profile['distro'], '--exec', 'env', '-u', 'HERMES_YOLO_MODE', '-u', 'HERMES_ACCEPT_HOOKS',
                'HERMES_HOME=' + profile['home'], profile['command'], *args]
        env = {}
    return {'id': agent_id(profile), 'name': roster.hermes_display_name(profile['profile']), 'description': 'Imported Hermes profile',
            'runtime': 'cli', 'engine': {'command': command, 'args': args, 'env': env, 'output': 'text'},
            'harness_mode': 'inherit', 'transport': 'headless', 'surface': 'headless',
            'capabilities': {'agentic': True, 'supports_session': False, 'permission': 'unenforced'}}


@repository_edit.serialized
def import_preview(preview_id, job_ids, *, create_disabled=True):
    if not isinstance(preview_id, str) or len(preview_id) != 32 or any(c not in '0123456789abcdef' for c in preview_id):
        raise ValueError('Invalid preview ID')
    if not job_ids or len(set(job_ids)) != len(job_ids):
        raise ValueError('Select at least one job, without duplicates')
    saved = store.read(preview_path(preview_id))
    if not saved or schedule.instant(saved['expires']) <= now():
        raise ValueError('Preview expired; preview again')
    selected = [e for e in saved['entries'] if e['id'] in job_ids]
    if len(selected) != len(job_ids) or any(e['problems'] for e in selected):
        raise ValueError("A selected job can't import; preview again")
    current = {p['id']: p for p in discovery.detect()['profiles']}
    for entry in selected:
        profile = current.get(entry['profile']['id'])
        job = next((j for j in (profile or {}).get('jobs', []) if j['id'] == entry['job']['id']), None)
        if not job or digest(job) != entry['fingerprint'] or profile.get('command') != entry['profile']['command']:
            raise ValueError('Hermes changed since preview; preview again')
        run_profile = choose_run_profile(profile, entry.get('run_profile', entry['profile'])['id'], current)
        if not discovery.is_named_profile(profile):
            raise ValueError('A Hermes root cannot be a source profile; choose a named profile')
        if not discovery.is_named_profile(run_profile):
            raise ValueError('A Hermes root cannot be a run profile; choose a named profile')
        if (profile_signature(run_profile) != profile_signature(entry.get('run_profile', entry['profile'])) or
                profile_signature(profile) != profile_signature(entry['profile'])):
            raise ValueError('Hermes changed since preview; preview again')
    created, agents = [], []
    with store.definitions_lock():
        # 전부 검증한 뒤 쓴다. 뒤 항목의 ID 충돌로 앞 항목만 들이지 않는다.
        for entry in selected:
            if store.definition(entry['id']):
                raise ValueError('Routine already exists; preview again')
            doc = manifest(entry.get('run_profile', entry['profile']))
            old = roster.get_agent(doc['id'])
            if old and not same_imported_agent(old, doc):
                raise ValueError('Imported agent ID conflicts; preview again')
            if roster.validate_agent(doc):
                raise ValueError('The Hermes agent manifest is invalid')
        try:
            for entry in selected:
                rid, profile, job = entry['id'], entry['profile'], entry['job']
                run_profile = entry.get('run_profile', profile)
                doc = manifest(run_profile)
                # 삭제 중 이력 이동이 실패했어도 이전 생애의 로그를 새 정의에 붙이지 않는다.
                if store.path('state', rid, 'events.json').exists():
                    at = now()
                    store.archive_deleted_events(rid, at.isoformat(), at.strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8])
                if not roster.get_agent(doc['id']):
                    roster.save_agent(doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
                    agents.append(doc['id'])
                binding = {'source': {k: profile.get(k) for k in PROFILE_FIELDS} |
                                     {'job_id': job['id'], 'fingerprint': entry['fingerprint']},
                           'run': {k: run_profile.get(k) for k in PROFILE_FIELDS}, 'shadow': True,
                           'paused_by_nabla': False,
                           'execution': entry.get('execution', execution_settings(job, separate=False)[0])}
                created.append(rid)
                atomic_io.write_json(store.path('binding', rid), binding)
                first = entry['trigger'].get('once_at') or schedule.next_at(entry['trigger'], now())
                store.write_state(rid, {'state': {}, 'next_run': first, 'successes': 0, 'completion': None})
                atomic_io.write_json(store.path('definition', rid), {'schema': 1, 'id': rid, 'kind': 'routine',
                    'owner': {'agent_id': doc['id']}, 'trigger': entry['trigger'], 'task': {'template': job['task']},
                    'notify': {'when': 'changed', 'channels': ['nabla']}, 'limits': entry['limits'],
                    'enabled': False if create_disabled else job.get('enabled', True), 'name': job['name']})
            # 기반 판정의 근거 — 만들었거나 같은 에이전트로 받아들인 편을 장부에 적는다(위 검증이 정체성을 쟀다)
            _record_agents({manifest(e.get('run_profile', e['profile']))['id']: e.get('run_profile', e['profile'])
                            for e in selected})
        except Exception:
            # 이 호출이 만든 정의만 되돌린다. 기존 agent는 지우지 않는다.
            for rid in created:
                for file in (store.path('definition', rid), store.path('binding', rid), store.path('state', rid, 'state.json')):
                    atomic_io.unlink(file, missing_ok=True)
            for aid in agents:
                atomic_io.unlink(roster.agent_path(aid), missing_ok=True)
            raise
    return {'routines': [store.view(e['id']) for e in selected], 'agent_ids': sorted({e['agent_id'] for e in selected}),
            'originals_changed': False}


def delete_routine(ident):
    """꺼진 정의만 지운다. 잠금·이벤트·run·감사와 공유하는 에이전트는 보존한다."""
    with store.definitions_lock():
        lease = filelock.exclusive(store.path('state', ident, 'run.lock'), timeout=0)
        try:
            lease.__enter__()
        except TimeoutError:
            raise ValueError('Wait for the Routine run or original cron change to finish before deleting it') from None
        try:
            row, bound = store.definition(ident), store.binding(ident)
            if not row and not bound and not store.state(ident) and not store.deleted_events_path(ident):
                raise ValueError('Routine not found')
            if row and row.get('enabled') is not False:
                raise ValueError('Disable the Routine before deleting it')
            if bound and bound.get('paused_by_nabla') is not False:
                raise ValueError('Resume the original cron before deleting this Routine')
            state = store.state(ident)
            if state.get('active') and not state.get('active_chat'):
                raise ValueError('Wait for the active run to finish before deleting this Routine')
            # 에이전트는 남는다(D178) — 바인딩이 사라져도 기반 판정의 근거가 남게 지우기 전에 장부에 적는다(D172 §5.5)
            _remember_binding(bound)
            at = now()
            if row and row.get('setup_request_id'):
                store.preserve_setup_request(ident, row['setup_request_id'], at.isoformat())
            # 정의부터 지운다. 남은 바인딩·상태는 같은 DELETE로 재시도할 수 있다.
            atomic_io.unlink(store.path('definition', ident), missing_ok=True)
            if store.archive_deleted_events(ident, at.isoformat(), at.strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8],
                                          new_lifetime=bool(row)):
                audit.record('automation_deleted', 'Routine deleted', detail={'automation_id': ident})
            # 다시 보낼 이벤트 보관함도 걷는다 - 같은 id 로 다시 만든 Routine 이 지운 것의 이벤트로 깨지 않게
            for file in (store.path('binding', ident), store.path('state', ident, 'state.json'),
                         store.path('state', ident, 'last-enabled.json'),
                         store.path('state', ident, 'proposals.json'), store.path('state', ident, 'inbox.json')):
                atomic_io.unlink(file, missing_ok=True)
            webhook.forget(ident)
        finally:
            lease.__exit__(None, None, None)
    # Chat 에서 돌던 회차와 이어 가던 대화는 사람의 것으로 남는다(D823)
    for seat in (state.get('active_chat'), state.get('chat')):
        try:
            chat_runs.release(seat)
        except (OSError, TimeoutError):
            log.warning('A deleted Routine left the record of its chat behind')
    # 지운 Routine 의 알림 구독(D182)도 걷는다 — 같은 id 로 다시 가져와도 예전 구독이 몰래 살아나지 않게. 실패해도 삭제는 끝났다
    try:
        notifications.forget_target('routine', ident)
    except (OSError, ValueError, TimeoutError):
        log.warning('Routine alert subscription could not be removed')
    return {'id': ident, 'deleted': True}
