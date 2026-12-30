"""Del 이 만든 Routine(runner `agent`)의 분 틱 — 그 에이전트를 앱의 어댑터 공장으로, 사람 없이 조사 모드로 돌린다.

모두 밀폐다: `NABLA_MOCK` 앱이고 어댑터는 정해 둔 보고를 내는 `MockAdapter` 다. 지키는 것: 에이전트 Routine 은 Hermes 어댑터를 쓰지 않고
Hermes Routine 은 에이전트 길로 가지 않는다 · 이 판이 모르는 정의와 runner · 바인딩이 어긋난 정의는 몫도 일정도 쓰지 않고 한 번만
적는다 · 사람 없이 돌 수 없는 에이전트는 하루 몫을 쓰지 않는다 · 시작 문의 거절은 지금처럼 실패로 남는다 · 고른 프로젝트의 폴더에서 돈다 ·
이 PC 가 바쁘거나 그 저장소가 쓰이는 동안에는 이력을 채우지 않고 기다린다.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from _git_template import copy_repo
from backend import atomic_io, availability, filelock, projects, storage, system_load
from backend.automations import authoring, scheduler as scheduler_module, store
from backend.automations.scheduler import Scheduler
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app
from backend.run_manager import RunRefused

FIXED = datetime(2026, 10, 30, 3, tzinfo=timezone.utc)
DUE = FIXED + timedelta(minutes=15)
REPORT = {'report': {'title': 'Inbox digest', 'body': '세 통을 요약했다.', 'links': []}, 'state': {'seen': 3}}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path / 'nabla'))
    monkeypatch.setenv('NABLA_MOCK', '1')
    registry = tmp_path / 'nabla' / 'registry'
    # 읽기 전용을 거는 어댑터(claude 의 plan)로 판정받는 행 — 실행은 아래 공장의 MockAdapter 가 한다
    atomic_io.write_json(registry / 'models.json', [{'id': 'fixture-cli', 'provider': 'fixture', 'interface': 'cli',
                                                     'command': 'claude', 'available': True}])
    atomic_io.write_json(registry / 'roster' / 'worker.json', {'id': 'worker', 'name': 'Worker', 'runtime': 'cli',
                                                              'engine': {'model_id': 'fixture-cli'}, 'surface': 'headless'})
    application = create_app()
    calls = []

    def factory(entry):
        calls.append(entry['id'])
        return MockAdapter(entry, scripted={'agent': [json.dumps(REPORT)]})

    factory.spends_money = False
    application.state.adapter_factory = factory
    application.state.factory_calls = calls
    return application


@pytest.fixture
def hermes(monkeypatch):
    """Hermes 어댑터 자리의 대역 — 만들어질 때마다 적는다. 실제 Hermes CLI 는 어느 시험에서도 뜨지 않는다."""
    built = []

    class Recorded(MockAdapter):
        def __init__(self, entry, binding, limits):
            super().__init__(entry, scripted={'agent': [json.dumps(REPORT)]})
            built.append(binding['run']['home'])

    monkeypatch.setattr(scheduler_module, 'HermesRoutineAdapter', Recorded)
    return built


def agent_routine(ident='inbox-digest', **changes):
    doc, errors, _ = authoring.validate({'id': ident, 'name': 'Inbox digest', 'owner': {'agent_id': 'worker'},
                                         'trigger': {'cron': '*/15 * * * *', 'timezone': 'UTC'},
                                         'task': {'template': '받은 편지함을 요약한다.'}, **changes}, now=FIXED)
    assert errors == []
    authoring.create(doc, origin={'kind': 'del', 'chat_id': 'chat-1'}, now=FIXED)
    turn_on(ident)
    return ident


def turn_on(ident, **changes):
    atomic_io.write_json(store.path('definition', ident), {**store.definition(ident), 'enabled': True, **changes})


def imported_routine(ident='hermes-0123456789abcdef01234567', run=None):
    atomic_io.write_json(store.path('definition', ident), {
        'schema': 1, 'id': ident, 'kind': 'routine', 'name': 'Imported', 'owner': {'agent_id': 'worker'},
        'trigger': {'kind': 'schedule', 'timezone': 'UTC', 'missed': 'latest', 'cron': '*/15 * * * *'},
        'task': {'template': 'Hermes 작업'}, 'notify': {'when': 'changed', 'channels': ['nabla']},
        'limits': store.DEFAULT_LIMITS, 'enabled': True})
    run = {'profile': 'personal', 'home': '/fixture/hermes', 'host': 'native', 'distro': None, 'command': 'hermes'} if run is None else run
    atomic_io.write_json(store.path('binding', ident), {'source': run, 'run': run, 'shadow': True, 'paused_by_nabla': False,
                                                        'execution': {}})
    store.write_state(ident, {'state': {}, 'next_run': (FIXED + timedelta(minutes=15)).isoformat(), 'successes': 0, 'completion': None})
    return ident


async def settled(scheduler):
    for handle in list(scheduler.manager.handles.values()):
        await asyncio.wait_for(handle.done.wait(), 15)
    await asyncio.gather(*tuple(scheduler.pending))


def events(ident):
    return store.read(store.path('state', ident, 'events.json'), [])


async def test_an_agent_routine_runs_its_own_agent_unattended_in_research_mode(app, hermes):
    ident = agent_routine()
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    await scheduler.tick()
    await settled(scheduler)
    state = store.state(ident)
    assert state['last_result'] == 'completed' and state['successes'] == 1, state
    assert state['report'] == REPORT['report'] and state['state'] == REPORT['state']
    assert state['daily'] == {'date': DUE.date().isoformat(), 'count': 1}
    assert state['next_run'] == (DUE + timedelta(minutes=15)).isoformat()
    run = storage.get_run(state['last_run'])
    assert run['status'] == 'completed' and run['source'] == 'automation'
    # 실행의 화면은 프롬프트가 아니라 사람이 쓴 과제를 보인다
    assert run['origin'] == {'automation_id': ident, 'task': '받은 편지함을 요약한다.'} and run['query'].startswith('받은 편지함을 요약한다.\n\n')
    assert run['permission'] == 'research' and run['network'] is None
    assert app.state.factory_calls == ['fixture-cli'] and hermes == []        # 앱의 공장이 그 에이전트의 모델로 — Hermes 어댑터는 없다
    fired = next(e for e in events(ident) if e['event'] == 'automation.fired')
    assert fired['runner'] == 'agent' and 'shadow' not in fired


async def test_every_so_many_minutes_keeps_its_beat_and_wakes_the_scheduler_on_time(app, hermes):
    """간격은 앞의 때에서 센다 - 늦게 깨어난 만큼 밀리지 않는다. 틱은 다음 때까지만 쉰다(분마다 보면 최대 한 분이 늦는다)."""
    ident = agent_routine(trigger={'every_minutes': 20, 'timezone': 'UTC'})
    clock = [FIXED + timedelta(minutes=19, seconds=57)]
    scheduler = Scheduler(app.state.manager, now=lambda: clock[0])
    assert 3 <= await scheduler.tick() < 4
    clock[0] = FIXED + timedelta(minutes=20, seconds=7)
    wait = await scheduler.tick()
    await settled(scheduler)
    state = store.state(ident)
    assert state['last_result'] == 'completed' and state['next_run'] == (FIXED + timedelta(minutes=40)).isoformat()
    assert wait == scheduler_module.TICK_SECONDS                                  # 다음 때는 멀다 - 평소처럼 쉰다


async def test_a_run_that_is_still_going_is_not_reported_as_an_overlap_every_minute(app, hermes):
    ident = agent_routine(trigger={'every_minutes': 1, 'timezone': 'UTC'})
    clock = [FIXED + timedelta(minutes=1)]
    scheduler = Scheduler(app.state.manager, now=lambda: clock[0])
    with filelock.exclusive(store.path('state', ident, 'run.lock')):              # 도는 회차의 감시자가 쥔 것과 같다
        for _ in range(3):
            assert await scheduler.tick() == scheduler_module.TICK_SECONDS        # 밀린 때가 틱을 쉬지 않고 돌리지 않는다
            clock[0] += timedelta(minutes=1)
    assert [e['reason'] for e in events(ident) if e['event'] == 'automation.skipped'] == ['overlap']


async def test_a_routine_that_waited_for_the_one_before_it_did_not_miss_its_time(app, hermes):
    """같은 때에 여럿이 돌면 앞의 시작이 늦은 만큼 뒤가 늦는다 - 그것은 놓친 회차가 아니고, `skip` 이면 그 날을 잃는다."""
    ident = agent_routine(trigger={'cron': '*/15 * * * *', 'timezone': 'UTC', 'missed': 'skip'})
    seen = iter([DUE])
    scheduler = Scheduler(app.state.manager, now=lambda: next(seen, DUE + timedelta(seconds=90)))
    await scheduler.tick()
    await settled(scheduler)
    kinds = [e['event'] for e in events(ident)]
    assert 'automation.fired' in kinds and 'automation.missed' not in kinds


async def test_a_person_can_try_a_routine_before_turning_it_on(app, hermes):
    ident = agent_routine()
    turn_on(ident, enabled=False)
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    started = await scheduler.fire(ident)
    await settled(scheduler)
    assert started['status'] == 'running' and store.state(ident)['last_result'] == 'completed'
    assert store.definition(ident)['enabled'] is False
    await scheduler.tick()                                                        # 일정으로는 돌지 않는다
    assert len([e for e in events(ident) if e['event'] == 'automation.fired']) == 1


@pytest.mark.parametrize('change', [{'task': {'template': 'Something else.'}}, {'limits': {'daily_runs': 1, 'runtime_seconds': 86400, 'max_calls': 1}}])
async def test_run_now_starts_only_what_the_person_was_looking_at(app, hermes, change):
    ident = agent_routine()
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    seen = authoring.consent_mark(store.definition(ident))
    atomic_io.write_json(store.path('definition', ident), {**store.definition(ident), **change})
    with pytest.raises(ValueError, match='just changed, so read it again first'):
        await scheduler.fire(ident, seen=seen)
    assert 'automation.fired' not in [e['event'] for e in events(ident)]
    started = await scheduler.fire(ident, seen=authoring.consent_mark(store.definition(ident)))      # 거절이 잠금을 쥐고 있지 않다
    await settled(scheduler)
    assert started['status'] == 'running'


async def test_a_start_that_is_no_longer_allowed_stops_right_before_it(app, hermes):
    """본인의 다른 컴퓨터가 누른 실행(D886)은 준비를 마친 뒤 한 번 더 묻는다 - 그사이 승인이 거두어졌으면 모델을 부르지 않고, 다음 실행을 막지도 않는다."""
    ident = agent_routine()
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)

    def taken_back():
        raise PermissionError('taken back')
    with pytest.raises(PermissionError):
        await scheduler.fire(ident, recheck=taken_back)
    assert app.state.manager.handles == {} and storage.list_runs_page(10, 0)[0] == 0 and store.state(ident)['active'] is None
    assert 'automation.fired' not in [e['event'] for e in events(ident)]
    started = await scheduler.fire(ident, recheck=lambda: None)
    await settled(scheduler)
    assert started['status'] == 'running' and store.state(ident)['last_result'] == 'completed'


async def test_web_access_reaches_the_run_only_when_the_routine_asks_for_it(app, hermes):
    ident = agent_routine(network=True)
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    started = await scheduler.fire(ident)
    await settled(scheduler)
    assert storage.get_run(started['run_id'])['network'] is True


def shop(ident, tmp_path):
    """프로젝트로 더한 저장소와, 거기를 보는 Routine."""
    repo = copy_repo(tmp_path / 'shop', branch='main', files={'README.md': b'# Shop\n'}, message='Initial commit', author=('Test', 'test@example.test'))
    return repo, agent_routine(ident, project_id=projects.add_project(repo, name='Shop')['project_id'])


async def test_a_report_reads_the_folder_of_its_project(app, hermes, tmp_path, monkeypatch):
    """프로젝트를 고른 보고서는 그 폴더에서 돈다 - 고르지 않은 것은 빈 폴더다. 폴더가 사라졌으면 하루 몫을 쓰지 않고 그렇게 말한다."""
    repo, ident = shop('shop-review', tmp_path)
    start, folders = app.state.manager.start, []
    monkeypatch.setattr(app.state.manager, 'start', lambda *args, **launch: folders.append(launch['workspace']) or start(*args, **launch))
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    started = [await scheduler.fire(ident), await scheduler.fire(agent_routine())]
    await settled(scheduler)
    assert folders == [repo, None]
    run = storage.get_run(started[0]['run_id'])
    assert run['permission'] == 'research' and run['status'] == 'completed'

    repo.rename(tmp_path / 'moved')
    assert await scheduler.fire(ident) == {'status': 'skipped', 'reason': 'project_missing'}
    assert store.state(ident)['daily']['count'] == 1


async def test_a_round_waits_while_another_run_uses_its_repository(app, hermes, tmp_path):
    repo, ident = shop('shop-review', tmp_path)
    before = store.state(ident)
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    seat = app.state.manager.reserve(repo)
    try:
        assert await scheduler.fire(ident) == {'status': 'skipped', 'reason': 'project_busy'}
        assert await scheduler.tick() == pytest.approx(scheduler_module.HOLD_RETRY_SECONDS, abs=1)
        assert store.state(ident) == before
    finally:
        seat.release()
    await scheduler.tick()
    await settled(scheduler)
    assert store.state(ident)['last_result'] == 'completed' and store.state(ident)['daily']['count'] == 1


async def test_a_busy_computer_holds_a_round_back_and_says_so_once(app, hermes, monkeypatch):
    """이 PC 가 바쁜 동안(D568) 때가 된 회차는 기다린다 - 밤새 바빠도 이력은 한 줄이고, 몫도 다음 때도 그대로라 자리가 나면 바로 돈다."""
    load = {'can_start': 0, 'limited_by': ['cpu'], 'cpu': {'logical': 16, 'used_percent': 100.0}}
    monkeypatch.setattr(system_load.sampler, 'latest', lambda max_age=system_load.FRESH_S: load)
    ident = agent_routine()
    before, clock = store.state(ident), [DUE]
    skipped = lambda: [e['reason'] for e in events(ident) if e['event'] in ('automation.skipped', 'automation.missed')]
    scheduler = Scheduler(app.state.manager, now=lambda: clock[0])
    for seconds in (0, 5, 40):
        clock[0] = DUE + timedelta(seconds=seconds)
        await scheduler.tick()
    assert store.state(ident) == before and skipped() == []                       # 잠깐 바쁜 것은 적을 일이 아니다
    for minutes in range(1, 30):
        clock[0] = DUE + timedelta(minutes=minutes)
        await scheduler.tick()
    pressed = await scheduler.fire(ident)                                            # 사람이 눌러도 같은 까닭을 듣는다
    assert (pressed['status'], pressed['reason']) == ('skipped', 'busy') and pressed['detail'] == "This computer's CPU is at 100%, and an agent needs it under 92%."
    held = store.state(ident)
    assert skipped() == ['busy'] and held['completion']['reason'] == 'busy'
    assert held['next_run'] == before['next_run'] and 'daily' not in held and app.state.factory_calls == []

    load['can_start'] = 2
    await scheduler.tick()
    await settled(scheduler)
    state = store.state(ident)
    assert state['last_result'] == 'completed' and state['daily']['count'] == 1 and 'blocked' not in state


class Said(MockAdapter):
    """적어 둔 답을 차례로 내고, 누가 불렸는지 적는 대역."""
    spends_money, answers, asked = False, [], []

    async def call(self, *args, **kwargs):
        Said.asked.append(self.model_entry['id'])
        return Said.answers[len(Said.asked) - 1]


async def report_of(app, *answers, **changes):
    """답을 정해 두고 한 회차를 돌린다 -> 상태. 그 회차에 불린 모델은 `Said.asked` 에 남는다."""
    Said.answers, Said.asked = list(answers), []
    app.state.adapter_factory = Said
    ident = agent_routine(**changes)
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    await scheduler.tick()
    await settled(scheduler)
    return store.state(ident)


def said(text='', error=None):
    return AdapterResult(text=text, duration=0.0, ok=error is None, error=error)


async def test_an_answer_in_plain_words_is_the_report(app, hermes):
    """같은 일을 처음부터 다시 시키지 않는다 - 다시 부르면 호출 한도에 걸려 한 일이 통째로 사라졌다(`Call cap reached`)."""
    state = await report_of(app, said('Two tests fail.\n\nBoth wait for a server: https://example.test/run'))
    assert state['last_result'] == 'completed' and len(Said.asked) == 1
    assert state['report'] == {'title': 'Two tests fail.', 'body': 'Two tests fail.\n\nBoth wait for a server: https://example.test/run', 'links': ['https://example.test/run']}
    assert storage.get_run(state['last_run'])['final_output'].startswith('Two tests fail.')


async def test_the_next_model_writes_the_report_when_the_first_is_used_up(app, hermes, monkeypatch):
    # 깔리지 않은 모델은 이어받을 후보가 아니다 - 이 시험의 행은 저장소의 것이 아니라 봉인되지 않으므로, 이 기계에 `claude` 가 없으면 둘째가 불리지 않았다(Linux CI)
    monkeypatch.setattr(availability, '_check_cli', lambda entry, agent=None: (True, 'CLI available'))
    registry = storage.registry_dir()
    first = store.read(registry / 'models.json')[0]
    atomic_io.write_json(registry / 'models.json', [first, {**first, 'id': 'second-cli', 'provider': 'other'}])
    worker = store.read(registry / 'roster' / 'worker.json')
    atomic_io.write_json(registry / 'roster' / 'worker.json', {**worker, 'harness': {'fallback_models': [{'id': 'second-cli'}]}})
    state = await report_of(app, said(error="You've hit your weekly limit"), said(json.dumps(REPORT)))
    assert Said.asked == ['fixture-cli', 'second-cli'] and state['last_result'] == 'completed' and state['report'] == REPORT['report']


async def test_a_hermes_routine_keeps_the_hermes_adapter_and_plan_permission(app, hermes):
    ident = imported_routine()
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    started = await scheduler.fire(ident)
    await settled(scheduler)
    run = storage.get_run(started['run_id'])
    assert run['status'] == 'completed' and run['permission'] == 'plan'
    assert hermes == ['/fixture/hermes'] and app.state.factory_calls == []
    fired = next(e for e in events(ident) if e['event'] == 'automation.fired')
    assert fired['shadow'] is True and 'runner' not in fired


@pytest.mark.parametrize('changes', [{'runner': 'future_runner'}, {'schema': 2}])
async def test_a_definition_this_version_does_not_know_is_skipped_once_and_keeps_its_schedule(app, hermes, changes):
    ident = agent_routine()
    turn_on(ident, **changes)
    before = store.state(ident)
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    for _ in range(2):
        await scheduler.tick()
    state = store.state(ident)
    assert state['next_run'] == before['next_run'] and 'daily' not in state
    assert state['completion']['reason'] == 'unsupported'
    skipped = [e for e in events(ident) if e['event'] == 'automation.skipped']
    assert [e['reason'] for e in skipped] == ['unsupported']                      # 분마다 쌓이지 않는다
    assert app.state.factory_calls == [] and hermes == [] and app.state.manager.handles == {}


async def test_an_agent_routine_with_a_hermes_binding_is_skipped_until_the_binding_is_gone(app, hermes):
    ident = agent_routine()
    binding = {'run': {'home': '/fixture/hermes', 'command': 'hermes'}, 'shadow': True}
    atomic_io.write_json(store.path('binding', ident), binding)
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    for _ in range(2):
        assert await scheduler.fire(ident, scheduled=True) == {'status': 'skipped', 'reason': 'binding_mismatch'}
    assert [e['reason'] for e in events(ident) if e['event'] == 'automation.skipped'] == ['binding_mismatch']
    assert 'daily' not in store.state(ident) and hermes == []
    atomic_io.unlink(store.path('binding', ident))
    started = await scheduler.fire(ident, scheduled=True)
    await settled(scheduler)
    assert started['status'] == 'running' and store.state(ident)['last_result'] == 'completed'
    atomic_io.write_json(store.path('binding', ident), binding)                     # 다시 어긋났다 — 새 일이라 다시 한 번 적힌다
    assert await scheduler.fire(ident) == {'status': 'skipped', 'reason': 'binding_mismatch'}
    assert [e['reason'] for e in events(ident) if e['event'] == 'automation.skipped'] == ['binding_mismatch'] * 2


async def test_a_hermes_routine_without_a_runnable_binding_is_skipped_once(app, hermes):
    ident = imported_routine(run={'profile': 'personal', 'home': '/fixture/hermes', 'host': 'native', 'distro': None})
    before = store.state(ident)
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    for _ in range(2):
        await scheduler.tick()
    state = store.state(ident)
    assert state['next_run'] == before['next_run'] and 'daily' not in state
    assert [e['reason'] for e in events(ident) if e['event'] == 'automation.skipped'] == ['binding_mismatch']
    assert hermes == [] and app.state.factory_calls == []


async def test_an_agent_that_cannot_run_unattended_does_not_use_the_daily_count(app, hermes, tmp_path):
    ident = agent_routine()
    atomic_io.write_json(tmp_path / 'nabla' / 'registry' / 'roster' / 'worker.json',
                         {'id': 'worker', 'name': 'Worker', 'runtime': 'cli', 'engine': {}, 'surface': 'pty'})
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    assert await scheduler.fire(ident, scheduled=True) == {'status': 'skipped', 'reason': 'agent_unavailable'}
    state = store.state(ident)
    assert 'daily' not in state and state['completion']['reason'] == 'agent_unavailable'
    assert state['next_run'] == (DUE + timedelta(minutes=15)).isoformat()             # agent_missing 처럼 다음 일정으로 넘어간다
    assert [e['reason'] for e in events(ident) if e['event'] == 'automation.skipped'] == ['agent_unavailable']
    assert app.state.factory_calls == [] and app.state.manager.handles == {}


@pytest.mark.parametrize('manual', [False, True])
async def test_an_agent_whose_model_ended_is_told_with_the_date_and_uses_nothing(app, hermes, tmp_path, manual):
    """은퇴한 모델의 회차는 하루 몫 앞에서 멈춘다. 모델 이름 · 끝난 날 · 다른 모델을 고르라는 말이 상태 · 이력 · 답에 서고, 예약된 회차면 Inbox 에도 한 번 선다."""
    from backend import reports

    ident = agent_routine()
    atomic_io.write_json(tmp_path / 'nabla' / 'registry' / 'models.json', [
        {'id': 'fixture-cli', 'provider': 'fixture', 'interface': 'cli', 'command': 'claude', 'available': True, 'cli_model': 'old-model', 'submodels': [],
         'retire_after': {'old-model': '2026-07-23'}}])
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    out = await scheduler.fire(ident, scheduled=not manual)
    assert (out['status'], out['reason']) == ('skipped', 'model_ended')
    assert 'old-model, 2026-07-23' in out['detail'] and out['detail'].endswith('Choose another model')
    state = store.state(ident)
    assert 'daily' not in state and state['completion']['detail'] == out['detail']
    assert [(e['reason'], e['detail']) for e in events(ident) if e['event'] == 'automation.skipped'] == [('model_ended', out['detail'])]
    assert app.state.factory_calls == [] and app.state.manager.handles == {}
    told = [r['source'] for r in reports.list_reports()["reports"] if (r.get('source') or {}).get('kind') == 'routine']
    assert [t['detail'] for t in told] == ([] if manual else [out['detail']])


async def test_an_agent_that_cannot_hold_read_only_is_not_run(app, hermes, tmp_path):
    """사람 없이 도는 run 은 읽기 전용이어야 한다. Antigravity 는 늘 always-proceed 플래그로 돌아 Chat 의 Read-only 도 막힌다(`chat_permissions`) —
    저장한 뒤 그 에이전트의 모델이 그런 것으로 바뀌어도 실행 직전에 잰다. run 이 없고 하루 몫을 쓰지 않는다."""
    ident = agent_routine()
    registry = tmp_path / 'nabla' / 'registry'
    models = json.loads((registry / 'models.json').read_text(encoding='utf-8'))
    atomic_io.write_json(registry / 'models.json', [*models, {'id': 'agy-fixture', 'provider': 'fixture', 'interface': 'cli',
                                                             'command': 'agy', 'available': True}])
    atomic_io.write_json(registry / 'roster' / 'worker.json', {'id': 'worker', 'name': 'Worker', 'runtime': 'cli',
                                                               'engine': {'model_id': 'agy-fixture'}, 'surface': 'headless'})
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    assert await scheduler.fire(ident, scheduled=True) == {'status': 'skipped', 'reason': 'read_only_unenforced'}
    state = store.state(ident)
    assert 'daily' not in state and state['completion']['reason'] == 'read_only_unenforced'
    assert state['next_run'] == (DUE + timedelta(minutes=15)).isoformat()
    assert [e['reason'] for e in events(ident) if e['event'] == 'automation.skipped'] == ['read_only_unenforced']
    assert app.state.factory_calls == [] and app.state.manager.handles == {}


async def test_a_resumed_routine_run_is_held_to_read_only_again(app, hermes, tmp_path):
    """재개는 시작과 같은 판정을 다시 한다 — Routine 의 run 은 `chat_permission: unattended` 를 남기고 웹 · CLI 재개와 복구가 그것으로 다시 잰다
    (`chat_permissions.recheck`). 실패한 회차의 모델을 그 사이 always-proceed 로 바꾸면 재개는 400 이고 run 이 없다(PR #311 Codex 2차 리뷰 P1)."""
    from httpx import ASGITransport, AsyncClient

    ident = agent_routine()
    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={'agent'})
    app.state.adapter_factory.spends_money = False
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    await scheduler.fire(ident, scheduled=True)
    await settled(scheduler)
    failed = storage.get_run(store.state(ident)['last_run'])
    assert failed['status'] != 'completed' and failed['chat_permission'] == 'unattended', failed.get('status')
    registry = tmp_path / 'nabla' / 'registry'

    def model_command(command):
        atomic_io.write_json(registry / 'models.json', [{'id': 'fixture-cli', 'provider': 'fixture', 'interface': 'cli',
                                                         'command': command, 'available': True}])

    model_command('agy')
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        refused = await client.post(f"/api/runs/{failed['run_id']}/resume")
        assert refused.status_code == 400 and 'Antigravity runs here with --dangerously-skip-permissions' in refused.text, refused.text
        model_command('claude')
        resumed = await client.post(f"/api/runs/{failed['run_id']}/resume")
        assert resumed.status_code == 200, resumed.text
    await settled(scheduler)
    again = storage.get_run(resumed.json()['run_id'])
    assert again['chat_permission'] == 'unattended' and again['permission'] == 'research'      # 다음 재개도 같은 판정을 지난다


async def test_a_routine_run_saved_before_the_marker_is_rechecked_too(app, hermes, tmp_path, monkeypatch, capsys):
    """표지(`chat_permission`)를 남기기 전에 저장된 Routine 회차도 재개 · 복구에서 같은 판정을 지난다 — 기록이 `source: automation` · 실효 권한 research 면
    Routine 의 회차로 읽는다(`chat_permissions.recorded_mode`). 그 회차의 모델을 always-proceed 로 바꾸면 웹 재개는 400, CLI 재개는 종료 코드 2 이고, 되돌려
    재개한 run 은 표지를 단다(PR #311 Codex 3차 리뷰 P1)."""
    from types import SimpleNamespace

    from httpx import ASGITransport, AsyncClient

    from backend import chat_permissions, cli

    ident = agent_routine()
    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={'agent'})
    app.state.adapter_factory.spends_money = False
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    marker = chat_permissions.UNATTENDED
    monkeypatch.setattr(chat_permissions, 'UNATTENDED', None)                 # 표지를 남기지 않던 때의 스케줄러
    await scheduler.fire(ident, scheduled=True)
    await settled(scheduler)
    monkeypatch.setattr(chat_permissions, 'UNATTENDED', marker)
    old = storage.get_run(store.state(ident)['last_run'])
    assert old['status'] != 'completed' and 'chat_permission' not in old and old['source'] == 'automation'
    registry = tmp_path / 'nabla' / 'registry'

    def model_command(command):
        atomic_io.write_json(registry / 'models.json', [{'id': 'fixture-cli', 'provider': 'fixture', 'interface': 'cli',
                                                         'command': command, 'available': True}])

    model_command('agy')
    started = []

    async def fake_execute(struct, query, args, *, resume_from=None):
        started.append(resume_from['run_id'])
        return 0

    monkeypatch.setattr(cli, '_execute', fake_execute)
    # CLI 재개는 안에서 asyncio.run 을 부르므로 이 시험의 루프 밖(스레드)에서 부른다
    assert await asyncio.to_thread(cli._cmd_resume, SimpleNamespace(run_id=old['run_id'])) == 2 and started == []
    assert "Antigravity runs here with --dangerously-skip-permissions" in capsys.readouterr().err
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        refused = await client.post(f"/api/runs/{old['run_id']}/resume")
        assert refused.status_code == 400 and 'Antigravity runs here with --dangerously-skip-permissions' in refused.text, refused.text
        model_command('claude')
        resumed = await client.post(f"/api/runs/{old['run_id']}/resume")
        assert resumed.status_code == 200, resumed.text
    await settled(scheduler)
    assert storage.get_run(resumed.json()['run_id'])['chat_permission'] == 'unattended'


async def test_a_routine_run_resumed_before_the_marker_is_found_through_its_lineage(app, hermes, tmp_path, monkeypatch, capsys):
    """표지를 남기기 전의 머리가 재개한 Routine 회차 — 웹 재개는 `source` · `permission` · `resumed_from` 은 잇지만 `origin` 은 잇지 않아 그 자식 기록에는
    `origin.automation_id` 도 표지도 없다. 서버가 적는 `resumed_from` 계보를 따라 올라가 Routine 의 회차를 알아본다(PR #311 Codex 5차 리뷰 P1)."""
    from types import SimpleNamespace

    from httpx import ASGITransport, AsyncClient

    from backend import chat_permissions, cli

    ident = agent_routine()
    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={'agent'})
    app.state.adapter_factory.spends_money = False
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    marker, reader = chat_permissions.UNATTENDED, chat_permissions.recorded_mode
    monkeypatch.setattr(chat_permissions, 'UNATTENDED', None)                 # 표지를 남기지 않던 때의 스케줄러
    await scheduler.fire(ident, scheduled=True)
    await settled(scheduler)
    monkeypatch.setattr(chat_permissions, 'UNATTENDED', marker)
    parent = storage.get_run(store.state(ident)['last_run'])
    monkeypatch.setattr(chat_permissions, 'recorded_mode', lambda run, **_: run.get('chat_permission'))    # 표지를 모르던 판의 재개
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        first = await client.post(f"/api/runs/{parent['run_id']}/resume")
        assert first.status_code == 200, first.text
        await settled(scheduler)
        monkeypatch.setattr(chat_permissions, 'recorded_mode', reader)
        child = storage.get_run(first.json()['run_id'])
        assert child['status'] != 'completed' and child['resumed_from'] == parent['run_id']
        assert 'chat_permission' not in child and 'origin' not in child
        atomic_io.write_json(tmp_path / 'nabla' / 'registry' / 'models.json', [{'id': 'fixture-cli', 'provider': 'fixture', 'interface': 'cli',
                                                                                'command': 'agy', 'available': True}])
        monkeypatch.setattr(cli, '_execute', lambda *_, **__: pytest.fail('the CLI resumed a routine run that cannot hold read-only'))
        assert await asyncio.to_thread(cli._cmd_resume, SimpleNamespace(run_id=child['run_id'])) == 2
        assert 'Antigravity runs here with --dangerously-skip-permissions' in capsys.readouterr().err
        refused = await client.post(f"/api/runs/{child['run_id']}/resume")
        assert refused.status_code == 400 and 'Antigravity runs here with --dangerously-skip-permissions' in refused.text, refused.text


async def test_a_routine_child_whose_parent_is_gone_is_held_to_read_only(app, hermes, tmp_path, monkeypatch, capsys):
    """계보를 끝까지 확인하지 못하면 열지 않는다 — 5차의 자식 기록(표지 · origin 없음)의 앞 run 을 지우면 계보가 끊긴다. 그 run 은 `unverified` 로 읽혀 노드마다
    읽기 전용을 지나야 하고(agy 면 웹 400 · CLI 2), 다시 이은 기록은 그 표지를 단다(PR #311 Codex 6차 리뷰 P1)."""
    from types import SimpleNamespace

    from httpx import ASGITransport, AsyncClient

    from backend import chat_permissions, cli

    ident = agent_routine()
    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={'agent'})
    app.state.adapter_factory.spends_money = False
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    marker, reader = chat_permissions.UNATTENDED, chat_permissions.recorded_mode
    monkeypatch.setattr(chat_permissions, 'UNATTENDED', None)
    await scheduler.fire(ident, scheduled=True)
    await settled(scheduler)
    monkeypatch.setattr(chat_permissions, 'UNATTENDED', marker)
    parent = storage.get_run(store.state(ident)['last_run'])
    monkeypatch.setattr(chat_permissions, 'recorded_mode', lambda run, **_: run.get('chat_permission'))
    registry = tmp_path / 'nabla' / 'registry'

    def model_command(command):
        atomic_io.write_json(registry / 'models.json', [{'id': 'fixture-cli', 'provider': 'fixture', 'interface': 'cli',
                                                         'command': command, 'available': True}])

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        first = await client.post(f"/api/runs/{parent['run_id']}/resume")
        await settled(scheduler)
        monkeypatch.setattr(chat_permissions, 'recorded_mode', reader)
        orphan = storage.get_run(first.json()['run_id'])
        storage.delete_run(parent['run_id'])
        assert storage.get_run(parent['run_id']) is None and orphan['resumed_from'] == parent['run_id']
        model_command('agy')
        monkeypatch.setattr(cli, '_execute', lambda *_, **__: pytest.fail('the CLI resumed an unverified run that cannot hold read-only'))
        assert await asyncio.to_thread(cli._cmd_resume, SimpleNamespace(run_id=orphan['run_id'])) == 2
        assert "Node 'agent': Antigravity runs here with --dangerously-skip-permissions" in capsys.readouterr().err
        refused = await client.post(f"/api/runs/{orphan['run_id']}/resume")
        assert refused.status_code == 400 and "Node 'agent': Antigravity runs here" in refused.text, refused.text
        model_command('claude')
        again = await client.post(f"/api/runs/{orphan['run_id']}/resume")
        assert again.status_code == 200, again.text
    await settled(scheduler)
    assert storage.get_run(again.json()['run_id'])['chat_permission'] == chat_permissions.UNVERIFIED


async def test_a_team_run_that_only_says_automation_resumes_as_before(app, hermes, monkeypatch):
    """Routine 의 회차라는 근거는 서버만 적는 `origin.automation_id` 다 — `source` 는 `POST /api/runs` 의 클라이언트가 정할 수 있다. `source: automation` ·
    `permission: research` 로 시작한 보통의 2노드 팀은 실패 뒤 웹 · CLI 재개가 예전처럼 된다(PR #311 Codex 4차 리뷰 P2 — 추론이 그 run 에 unattended 를
    얹어 한 노드 검사로 400 · 종료 코드 2 가 됐다)."""
    from types import SimpleNamespace

    from httpx import ASGITransport, AsyncClient

    from backend import cli

    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={'first'})
    app.state.adapter_factory.spends_money = False
    step = {'kind': 'agent', 'agent_ref': 'worker', 'memory': 'stateless', 'transport': 'headless'}
    team = {'meta': {'id': 'two-steps', 'name': 'Two steps', 'version': 1, 'status': 'testing'},
             'graph': {'nodes': [{**step, 'id': 'first', 'role_prompt': 'Collect the facts.'},
                                 {**step, 'id': 'second', 'role_prompt': 'Summarize the facts.'}],
                       'edges': [{'from': 'first', 'to': 'second', 'transfer': {'mode': 'relay'}}], 'final_output': 'second'},
             'policy': {'max_parallel': 1, 'on_node_failure': 'abort', 'retry_per_node': 0}}
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        posted = await client.post('/api/runs', json={'structure': team, 'query': 'q', 'source': 'automation', 'permission': 'research'})
        assert posted.status_code == 200, posted.text
        await settled(scheduler)
        rid = posted.json()['run_id']
        prev = storage.get_run(rid)
        assert prev['status'] != 'completed' and prev['source'] == 'automation' and 'origin' not in prev
        resumed = []

        async def record_resume(struct, query, args, *, resume_from=None):
            resumed.append(resume_from['run_id'])
            return 0

        monkeypatch.setattr(cli, '_execute', record_resume)
        assert await asyncio.to_thread(cli._cmd_resume, SimpleNamespace(run_id=rid)) == 0 and resumed == [rid]
        again = await client.post(f'/api/runs/{rid}/resume')
        assert again.status_code == 200, again.text
    await settled(scheduler)
    assert 'chat_permission' not in storage.get_run(again.json()['run_id'])


async def test_a_pool_team_resumes_on_a_verified_lineage_but_not_on_an_unverified_one(app, hermes, tmp_path, monkeypatch, capsys):
    """풀(D138)이 있는 워커 템플릿은 러너가 하위작업마다 풀 담당의 모델 · 폴백 · MCP 를 갈아 입힌다 — 템플릿이 claude 여도 agy 담당이 돌 수 있다. 확인 못
    한 계보의 재개는 그 노드를 거절하고(PR #311 Codex 7차 리뷰 P1), 계보가 확인된 보통 run 은 4차처럼 판정 없이 잇는다."""
    from types import SimpleNamespace

    from httpx import ASGITransport, AsyncClient

    from backend import cli

    registry = tmp_path / 'nabla' / 'registry'
    rows = json.loads((registry / 'models.json').read_text(encoding='utf-8'))
    atomic_io.write_json(registry / 'models.json', [*rows, {'id': 'fixture-agy', 'provider': 'fixture', 'interface': 'cli',
                                                            'command': 'agy', 'available': True}])
    atomic_io.write_json(registry / 'roster' / 'gravity.json', {'id': 'gravity', 'name': 'Gravity', 'runtime': 'cli',
                                                               'engine': {'model_id': 'fixture-agy'}, 'surface': 'headless'})
    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={'lead'})
    app.state.adapter_factory.spends_money = False
    step = {'kind': 'agent', 'agent_ref': 'worker', 'memory': 'stateless', 'transport': 'headless'}
    team = {'meta': {'id': 'pool-steps', 'name': 'Pool steps', 'version': 1, 'status': 'testing'},
             'graph': {'nodes': [{**step, 'id': 'lead', 'role_prompt': 'Split the work.', 'output_contract': 'structured_json',
                                  'output_schema': {'tasks': 'list', 'final_answer': 'str'}},
                                 {**step, 'id': 'workers', 'role_prompt': 'Do one task.', 'is_template': True, 'pool': ['gravity']}],
                       'edges': [{'from': 'lead', 'to': 'workers', 'transfer': {'mode': 'relay'},
                                  'spawn': {'from_field': 'tasks', 'max_instances': 2}},
                                 {'from': 'workers', 'to': 'lead', 'transfer': {'mode': 'relay'}, 'max_iterations': 1}],
                       'final_output': 'lead'},
             'policy': {'max_parallel': 1, 'on_node_failure': 'abort', 'retry_per_node': 0}}
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    resumed = []

    async def record_resume(struct, query, args, *, resume_from=None):
        resumed.append(resume_from['run_id'])
        return 0

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        posted = await client.post('/api/runs', json={'structure': team, 'query': 'q', 'permission': 'research'})
        assert posted.status_code == 200, posted.text
        await settled(scheduler)
        parent = posted.json()['run_id']
        first = await client.post(f'/api/runs/{parent}/resume')
        assert first.status_code == 200, first.text
        await settled(scheduler)
        child = storage.get_run(first.json()['run_id'])
        assert child['status'] != 'completed' and child['resumed_from'] == parent and 'chat_permission' not in child
        monkeypatch.setattr(cli, '_execute', record_resume)
        assert await asyncio.to_thread(cli._cmd_resume, SimpleNamespace(run_id=child['run_id'])) == 0 and resumed == [child['run_id']]
        storage.delete_run(parent)
        assert await asyncio.to_thread(cli._cmd_resume, SimpleNamespace(run_id=child['run_id'])) == 2 and resumed == [child['run_id']]
        assert "Node 'workers': This node picks an agent from its pool" in capsys.readouterr().err
        refused = await client.post(f"/api/runs/{child['run_id']}/resume")
        assert refused.status_code == 400 and "Node 'workers': This node picks an agent from its pool" in refused.text, refused.text


async def test_a_refused_start_fails_the_agent_run_like_any_routine(app, hermes):
    ident = agent_routine()

    def refuse(**_):
        raise RunRefused('Approve the cost first', code='needs_cost_approval', status=402)

    app.state.run_admission = refuse
    scheduler = Scheduler(app.state.manager, now=lambda: DUE)
    with pytest.raises(RunRefused):
        await scheduler.fire(ident, scheduled=True)
    state = store.state(ident)
    assert state['active'] is None and state['last_result'] == 'failed'
    # 비용 문의 까닭이 줄 상세 · History 까지 간다 — 종량 에이전트의 회차가 까닭 없는 Failed 로 남지 않게
    assert state['completion']['result'] == 'failed' and state['completion']['reason'] == 'needs_cost_approval'
    assert events(ident)[-1]['event'] == 'automation.completed' and events(ident)[-1]['result'] == 'launch_failed'
    assert events(ident)[-1]['reason'] == 'needs_cost_approval'
    assert app.state.factory_calls == []
