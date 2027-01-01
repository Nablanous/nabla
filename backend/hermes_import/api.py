"""감지·확인·가져오기와 원본의 명시적 전환. 기존 API 인증·사람 확인을 공유한다."""
from __future__ import annotations

import asyncio
import logging
import subprocess
from typing import Annotated

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend import atomic_io, connect_hooks, filelock, hermes_connect
from backend._winexec import UnsafeShimError
from backend.api_auth import local_decision_session, require_human, require_session
from backend.automations import agent_authoring, authoring, conditions, proposals, store, team_routines, webhook
from backend.automations.authoring import agent_view
from backend.chat_engine import EngineError
from backend.executor.adapters.cli_common import clean_env, run_sync
from backend.hermes_import import discovery, service
from backend.run_manager import RunRefused

router = APIRouter()
log = logging.getLogger(__name__)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Preview(StrictBody):
    profile_ids: list[str] = Field(default_factory=list, max_length=100)
    limits: dict[str, dict] = Field(default_factory=dict)
    timezone: str | None = Field(default=None, max_length=80)
    run_profiles: dict[str, str] = Field(default_factory=dict, max_length=100)


class Import(StrictBody):
    preview_id: str = Field(pattern='^[a-f0-9]{32}$')
    job_ids: list[str] = Field(min_length=1, max_length=2000)
    create_disabled: bool = Field(default=True, strict=True)


class Seen(StrictBody):
    # 누른 사람이 본 줄의 `consent`(D823) - 그사이 하는 일이 바뀌었으면 거절한다
    seen: str | None = Field(default=None, max_length=64)


class Enabled(Seen):
    enabled: bool


class Original(StrictBody):
    action: str = Field(pattern='^(pause|resume)$')


class HermesConnectRequest(StrictBody):
    profile: str | None = Field(default=None, max_length=80)


def _local_server_origin(request: Request) -> str | None:
    server = request.scope.get('server')
    if not isinstance(server, (tuple, list)) or len(server) != 2 or not isinstance(server[1], int):
        return None
    host = str(server[0])
    if host not in ('127.0.0.1', 'localhost'):
        return None
    return f'http://{host}:{server[1]}'


def problem(exc):
    # 파일/파서 예외에는 사용자 경로와 원본 값이 있을 수 있어 그대로 되비추지 않는다.
    return HTTPException(409, str(exc) if isinstance(exc, ValueError) else 'The operation failed; refresh and try again')


@router.get('/hermes/connect/status')
async def hermes_connect_status(cached_only: bool = False):
    try:
        return await asyncio.to_thread(hermes_connect.connect_status, cached_only=cached_only)
    except (OSError, subprocess.TimeoutExpired, UnsafeShimError) as exc:
        raise problem(exc) from None


@router.post('/hermes/connect')
async def connect_hermes(request: Request, body: HermesConnectRequest | None = None):
    require_session(request, 'Use a signed-in Nabla browser session to connect Hermes')
    try:
        return await asyncio.to_thread(
            hermes_connect.connect_hermes,
            profile=body.profile if body else None,
            server_origin=_local_server_origin(request),
        )
    except hermes_connect.HermesConnectError as exc:
        return JSONResponse(exc.body(), status_code=exc.status)
    except (ValueError, OSError, subprocess.TimeoutExpired, UnsafeShimError) as exc:
        raise problem(exc) from None


@router.post('/hermes/disconnect')
async def disconnect_hermes(request: Request, body: HermesConnectRequest | None = None):
    require_session(request, 'Use a signed-in Nabla browser session to disconnect Hermes')
    try:
        return await asyncio.to_thread(
            hermes_connect.disconnect_hermes,
            profile=body.profile if body else None,
        )
    except hermes_connect.HermesConnectError as exc:
        return JSONResponse(exc.body(), status_code=exc.status)
    except (ValueError, OSError, subprocess.TimeoutExpired, UnsafeShimError) as exc:
        raise problem(exc) from None


@router.get('/hermes-import/detect')
def detect():
    try:
        data = discovery.detect()
    except (OSError, subprocess.TimeoutExpired, UnsafeShimError) as exc:
        raise problem(exc) from None
    return {'profiles': [discovery.public_profile(p) for p in data['profiles']], 'errors': data['errors']}


@router.post('/hermes-import/preview')
def preview(body: Preview):
    try:
        return service.preview(body.profile_ids, body.limits, body.timezone, body.run_profiles)
    except (ValueError, OSError, subprocess.TimeoutExpired, UnsafeShimError) as exc:
        raise problem(exc) from None


@router.post('/hermes-import/import')
def import_jobs(body: Import, proof: dict = Depends(require_human)):
    try:
        return service.import_preview(body.preview_id, body.job_ids, create_disabled=body.create_disabled)
    except (ValueError, OSError, subprocess.TimeoutExpired, UnsafeShimError) as exc:
        raise problem(exc) from None


@router.get('/automations/routines')
def agent_routines(project_id: str | None = None, decisions: str | None = None):
    if decisions is not None:
        if not local_decision_session.get():
            raise HTTPException(403, 'Only the local owner can review a routine decision')
        try:
            return JSONResponse(conditions.inbox(decisions, authoring.clock()), headers={'Cache-Control': 'no-store'})
        except (ValueError, TimeoutError):
            raise HTTPException(409, 'This decision is no longer waiting') from None
    return {'routines': agent_authoring.with_who_turned_off([
        agent_view(row) for row in store.list_definitions()
        if authoring.is_managed_routine(row) and (project_id is None or row.get('project_id') == project_id)])}


@router.get('/hermes-import/status')
def status():
    return {'routines': [store.view(row['id'], row=row) for row in store.list_definitions()
                         if authoring.runner_of(row) == authoring.IMPORTED]}


def _validated_routine(body, *, now, saved=None):
    saved = saved or {}
    if 'condition' in saved and 'condition' not in body:
        body = {**body, 'condition': saved['condition']}
    # 화면에는 하루 몫의 칸이 없다 - 저장본의 값을 그대로 돌려보내므로, 일정을 바꾸면 새 일정의 몫을 다시 잰다
    doc, errors, _ = authoring.validate(authoring.refit_limits(body, saved), now=now, previous_trigger=saved.get('trigger'),
                                        previous_guards=saved.get('guards'))
    if errors:
        raise HTTPException(422, ' '.join(errors))
    return doc


def _connect(request):
    """계정 연동의 관리자 — webhook 의 주소와 서명 비밀의 저장소가 거기 있다. 저장소를 따로 열면 파일에 둔 로그인을 서로 덮어쓸 수 있어 하나만 쓴다."""
    from backend.connect_api import app_manager

    try:
        return from_thread.run(app_manager, request.app)
    except Exception as exc:  # noqa: BLE001
        log.warning('Remote access storage could not be opened (%s)', type(exc).__name__)
        raise HTTPException(503, 'Remote access is unavailable right now') from None


def _signed(trigger):
    return webhook.is_hook(trigger) and 'signature' in trigger


def _check_secret(request, before, after, secret):
    """저장하기 전에 본다 — 서명을 보는 주소에는 비밀이 있어야 하고, 그것을 둘 곳이 열려야 한다."""
    if not _signed(after):
        return
    vault = _connect(request).store
    if not secret and not (_signed(before) and vault.get_secret(webhook.secret_name(before))):
        raise HTTPException(422, 'Enter the signing secret of the service that sends the webhook')


def _keep_secret(request, before, after, secret):
    """서명 비밀을 저장본에 맞춘다 — 새것을 두고, 주소가 바뀌면 옮기고, 더는 쓰지 않는 것은 지운다."""
    names = [webhook.secret_name(trigger) if _signed(trigger) else None for trigger in (before, after)]
    if not any(names) or names[0] == names[1] and not secret:
        return
    vault = _connect(request).store
    if names[1] and (secret or names[0]):
        vault.put_secret(names[1], secret or vault.get_secret(names[0]) or '')
    if names[0] and names[0] != names[1]:
        vault.drop_secret(names[0])


@router.post('/automations/routines', status_code=201)
def create_agent_routine(body: dict, request: Request):
    require_session(request, 'Use a signed-in Nabla browser session to create an agent routine')
    now = authoring.clock()
    try:
        body, secret = webhook.split_secret(body)
        doc = _validated_routine(body, now=now)
        _check_secret(request, None, doc['trigger'], secret)
        saved = authoring.create(doc, origin={'kind': 'user'}, by='user', now=now)
        _keep_secret(request, None, saved['trigger'], secret)
        return agent_view(saved)
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


@router.get('/automations/routines/{ident}/events')
def events(ident: str):
    try:
        file = store.path('state', ident, 'events.json')
        if not store.definition(ident):
            if not file.is_file():
                file = store.deleted_events_path(ident) or file
            if not file.is_file():
                raise ValueError('Routine not found')
        return {'events': store.read(file, [])}
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


@router.delete('/automations/routines/{ident}')
def delete(ident: str, request: Request, proof: dict = Depends(require_human)):
    try:
        before = store.definition(ident).get('trigger')
        deleted = service.delete_routine(ident)
        _keep_secret(request, before, None, None)
        return deleted
    except (ValueError, OSError, TimeoutError) as exc:
        raise problem(exc) from None


WEBHOOK_SESSION = 'Use a signed-in Nabla browser session to see the webhook of a routine'


def _hook_routine(ident):
    row = store.definition(ident)
    if not webhook.is_hook(row.get('trigger')):
        raise ValueError('This routine does not run on a webhook' if row else 'Routine not found')
    return row


def _hook_view(row, request):
    """주소와 지금 닿는지, 서명 비밀을 두었는지, 받은 요청들. 주소는 볼 때마다 이 컴퓨터의 열쇠에서 다시 짓는다."""
    manager, signed = _connect(request), _signed(row['trigger'])
    try:
        reach = manager.hook_reach()
        url = connect_hooks.address(reach['relay_url'], reach['device_id'], webhook.token_of(row, manager.hook_key()))
    except Exception as exc:  # noqa: BLE001 - 주소를 못 지어도 받은 요청은 보인다
        log.warning('A webhook address could not be made (%s)', type(exc).__name__)
        reach, url = {'state': 'unavailable'}, None
    return {'state': reach['state'], 'url': url, 'requests': webhook.requests(row['id']),
            'has_secret': bool(signed and manager.store.get_secret(webhook.secret_name(row['trigger'])))}


@router.get('/automations/routines/{ident}/webhook')
def routine_webhook(ident: str, request: Request):
    require_session(request, WEBHOOK_SESSION)
    try:
        return _hook_view(_hook_routine(ident), request)
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


@router.get('/automations/routines/{ident}/webhook/requests/{request_id}')
def webhook_request(ident: str, request_id: str, request: Request):
    require_session(request, WEBHOOK_SESSION)
    try:
        kept = webhook.read_request(_hook_routine(ident)['id'], request_id)
    except (ValueError, OSError) as exc:
        raise problem(exc) from None
    if kept is None:
        raise HTTPException(404, 'Nabla kept nothing of this request')
    return kept


@router.post('/automations/routines/{ident}/webhook/address')
def new_webhook_address(ident: str, request: Request):
    require_session(request, WEBHOOK_SESSION)
    try:
        _hook_routine(ident)
        before, after = authoring.renew_address(ident)
        _keep_secret(request, before, after, None)
        return _hook_view(store.definition(ident), request)
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


@router.put('/automations/routines/{ident}')
def update_agent_routine(ident: str, body: dict, request: Request):
    require_session(request, 'Use a signed-in Nabla browser session to edit a routine')
    if body.get('id') != ident:
        raise HTTPException(422, 'The routine ID cannot be changed')
    try:
        body, secret = webhook.split_secret(body)

        def _validate(current, effective_now):
            doc = _validated_routine(body, now=effective_now, saved=current)
            _check_secret(request, current.get('trigger'), doc['trigger'], secret)
            return doc, current.get('trigger')

        saved, state, before = authoring.update_with(ident, _validate, by='user')
        _keep_secret(request, before, saved['trigger'], secret)
        return agent_view(saved, status_state=state)
    except authoring.RoutineNotFoundError:
        raise problem(ValueError('Routine not found')) from None
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


@router.put('/automations/routines/{ident}/enabled')
def enabled(ident: str, body: Enabled, proof: dict = Depends(require_human)):
    try:
        row = authoring.turn(ident, body.enabled, seen=body.seen, host_session=local_decision_session.get())
        return agent_view(row) if authoring.is_managed_routine(row) else store.view(ident, row=row)
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


class DecisionAnswer(StrictBody):
    id: str = Field(pattern='^[0-9a-f]{32}$')
    run: bool = Field(strict=True)


@router.post('/automations/routines/{ident}/decision')
def answer_decision(ident: str, body: DecisionAnswer, request: Request):
    require_session(request, 'Use a signed-in browser session to answer a routine decision')
    if not local_decision_session.get():
        raise HTTPException(403, 'Only the local owner can answer a routine decision')
    try:
        result = conditions.answer(ident, body.id, body.run, authoring.clock())
    except (ValueError, TimeoutError):
        raise HTTPException(409, 'This decision is unavailable. Refresh and try again.') from None
    scheduler = getattr(request.app.state, 'routine_scheduler', None)
    if scheduler:
        scheduler.nudge()
    return {'decision': result}


@router.post('/automations/routines/{ident}/run')
async def run(ident: str, request: Request, body: Seen | None = None, proof: dict = Depends(require_human)):
    try:
        return await request.app.state.routine_scheduler.fire(
            ident, seen=body.seen if body else None, host_session=local_decision_session.get())
    except RunRefused:
        raise                   # 비용 문의 답(승인을 기다린다 · 상한을 못 건다)은 앱의 처리기가 옮긴다 - 까닭을 "실패했다" 로 바꾸지 않는다
    except EngineError as exc:
        raise HTTPException(409, exc.message) from None
    except (ValueError, OSError, RuntimeError) as exc:
        raise problem(exc) from None


def change_original(ident, action):
    if action not in ("pause", "resume"):
        raise ValueError("Choose pause or resume")
    # 같은 Routine의 실행과 전환을 교차시키지 않는다. 성공 장부가 확정된 뒤에만 열린다. 정의를 쓰는 다른 길(켜기/끄기 · 삭제 · 가져오기)과도 같은 차례의 잠금으로 줄을 선다 -
    # 원본을 바꾸는 동안 들어온 켜기를 옛 사본으로 덮지 않는다.
    with store.definitions_lock(), filelock.exclusive(store.path('state', ident, 'run.lock'), timeout=0):
        state = store.state(ident)
        raw = store.read(store.path('binding', ident))
        bound = store.normalize_binding(raw)
        source = bound.get('source', {})
        legacy = 'source' not in raw
        row = store.definition(ident)
        if not row or state.get('successes', 0) < 1:
            raise ValueError('Complete at least one successful Nabla run before changing the original cron')
        if not discovery.is_named_profile(source):
            raise ValueError('A Hermes root cannot be a source profile; choose a named profile')
        if action == 'resume' and not bound.get('paused_by_nabla'):
            raise ValueError('Nabla has not paused this original cron')
        if action == 'pause' and bound.get('paused_by_nabla'):
            return store.view(ident)
        found = next((p for p in discovery.detect()['profiles'] if p.get('home') == source.get('home') and
                      p.get('host') == source.get('host') and p.get('distro') == source.get('distro')), None)
        job = next((j for j in (found or {}).get('jobs', []) if j['id'] == source.get('job_id')), None)
        if not job or service.source_digest(job, legacy=legacy) != source.get('fingerprint'):
            raise ValueError('The original cron changed; review it in Hermes before switching')
        if action == 'pause' and not job.get('enabled'):
            raise ValueError('The original cron is already paused; Nabla will not claim this pause')
        env = clean_env()
        for key in ('HERMES_YOLO_MODE', 'HERMES_ACCEPT_HOOKS'):
            env.pop(key, None)
        # 지금 깔린 Hermes 를 부른다 - 바인딩의 것은 가져올 때의 자리라 Hermes 를 새로 깔면 옛 경로다. 지금 못 찾으면 그 기억한 자리로 부른다.
        command = found.get('command') or source.get('command')
        if not command:
            raise ValueError('Hermes was not found on this computer; check its installation before switching')
        if not isinstance(job['id'], str) or not job['id'] or job['id'].startswith('-') or '\0' in job['id']:
            raise ValueError('Invalid Hermes cron id')
        env['HERMES_HOME'] = found['home']
        args = [command, 'cron', action, job['id']]
        if found['host'] == 'wsl':
            args = ['wsl.exe', '-d', found['distro'], '--exec', 'env', '-u', 'HERMES_YOLO_MODE',
                    '-u', 'HERMES_ACCEPT_HOOKS', 'HERMES_HOME=' + found['home'], *args]
        timed_out = False
        try:
            outcome = run_sync(args, timeout=15, env=env)
        except subprocess.TimeoutExpired:
            timed_out = True
        if not timed_out and outcome.returncode:
            raise ValueError('Hermes did not confirm the original cron change')
        # 바뀐 활성 상태를 다음 rollback의 충돌 비교에 반영한다. 원본 파일에 직접 쓰지 않는다.
        job['enabled'] = action != 'pause'
        after_profile = next((p for p in discovery.detect()['profiles'] if p.get('home') == source['home'] and
                              p.get('host') == source['host'] and p.get('distro') == source.get('distro')), None)
        after = next((j for j in (after_profile or {}).get('jobs', []) if j['id'] == source['job_id']), None)
        if not after or service.digest(after) != service.digest(job):
            if timed_out:
                observed = ('enabled' if after['enabled'] else 'paused') if after else 'unknown'
                raise ValueError('Hermes timed out; original state is ' + observed + '; refresh and review it in Hermes')
            raise ValueError('Hermes did not confirm the expected cron state; review it in Hermes')
        raw.update({'shadow': action != 'pause', 'paused_by_nabla': action == 'pause'})
        # 읽기로는 옛 파일을 승격하지 않는다. 명시적 전환도 그 파일의 지문 칸만 갱신한다.
        if legacy:
            raw['fingerprint'] = service.source_digest(job, legacy=True)
        else:
            raw['source']['fingerprint'] = service.source_digest(job)
        atomic_io.write_json(store.path('binding', ident), raw)
        if action == 'resume':
            row['enabled'] = False
            atomic_io.write_json(store.path('definition', ident), row)
        store.event(ident, service.now().isoformat(), 'automation.changed', original=action)
        result = store.view(ident)
        if timed_out:
            result['original_confirmation'] = 'State verified after CLI timeout'
        return result


@router.post('/automations/routines/{ident}/original')
def original(ident: str, body: Original, proof: dict = Depends(require_human)):
    try:
        return change_original(ident, body.action)
    except (ValueError, OSError, TimeoutError, subprocess.TimeoutExpired, UnsafeShimError) as exc:
        raise problem(exc) from None


class ProposalDecision(StrictBody):
    decision: str = Field(pattern='^(approve|reject)$')
    note: str | None = Field(default=None, max_length=1000)
    target_routine_id: str | None = Field(default=None, max_length=64)
    expected_spec_hash: str | None = Field(default=None, max_length=64)
    expected_target_routine_id: str | None = Field(default=None, max_length=64)
    expected_target_project_id: str | None = Field(default=None, max_length=64)
    auto_run: bool = Field(default=True, strict=True)


@router.get('/automations/routines/{ident}/proposals')
def routine_proposals(ident: str, status: str | None = None):
    """제안과, 승인한 것을 지을 Routine(`builders`), 짓는 이가 없을 때 사람이 Chat 에서 시작할 프로젝트."""
    try:
        definition = store.definition(ident)
        if not definition and not store.path('state', ident, 'proposals.json').is_file():
            raise ValueError('Routine not found')
        project = team_routines.project_of(definition or {})
        folder = team_routines.clone_path_of(project)
        return {'proposals': proposals.list_proposals(ident, status=status, enrich=True), 'builders': proposals.builders(),
                'project': project and {'id': project.get('project_id'), 'name': project.get('name'), 'folder': str(folder) if folder else None}}
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


@router.post('/automations/routines/{ident}/proposals/{proposal_id}/decide')
async def decide_proposal(ident: str, proposal_id: str, body: ProposalDecision, request: Request):
    require_session(request, 'Use a signed-in Nabla browser session to decide a routine proposal')
    now = authoring.clock()
    try:
        if not await asyncio.to_thread(store.definition, ident):
            raise ValueError('Routine not found')
        expected_project = (
            body.expected_target_project_id
            if 'expected_target_project_id' in body.model_fields_set
            else proposals._UNSET
        )
        decided, forwarded = await asyncio.to_thread(
            proposals.decide, ident, proposal_id, decision=body.decision,
            note=body.note, target_routine_id=body.target_routine_id,
            expected_spec_hash=body.expected_spec_hash,
            expected_target_routine_id=body.expected_target_routine_id,
            expected_target_project_id=expected_project,
            now=now,
        )
        try:
            await asyncio.to_thread(
                store.event, ident, now.isoformat(), 'automation.proposal_decided',
                proposal_id=proposal_id, decision=body.decision,
                target_routine_id=decided.get('target_routine_id'),
            )
        except OSError:
            log.warning('Proposal decided, but routine history could not be updated')
        dispatched = None
        if body.decision == 'approve' and body.auto_run and decided.get('kind') == 'proposal':
            target_id = decided.get('target_routine_id') or ident
            target_def = await asyncio.to_thread(store.definition, target_id)
            if target_def and target_def.get('enabled') is True and target_def.get('runner') == authoring.TEAM_RUNNER:
                ev: dict = {'type': 'proposal_approved', 'routine_id': target_id, 'proposal_id': (forwarded or decided)['id']}
                if target_def.get('project_id'):
                    ev['project_id'] = target_def['project_id']
                dispatched = await request.app.state.routine_scheduler.dispatch_event(ev, allow_internal=True)
        return {'proposal': decided, 'forwarded': forwarded, 'dispatched': dispatched}
    except proposals.HardStopApprovalError as exc:
        raise HTTPException(400, str(exc)) from None
    except (ValueError, OSError) as exc:
        raise problem(exc) from None


@router.post('/automations/events')
async def dispatch_automation_event(body: dict, request: Request, proof: dict = Depends(require_human)):
    try:
        return await request.app.state.routine_scheduler.dispatch_event(body, allow_internal=False)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (OSError, RuntimeError) as exc:
        raise problem(exc) from None
