"""예약 시계·실제 자식 timeout·기존 호출 예산의 경계를 잰다."""
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from backend import atomic_io, db, storage, usage_ledger
from backend.automations import schedule, store
from backend.automations.scheduler import Scheduler, finish
from backend.executor.adapters.cli_common import ProcResult
from backend.hermes_import import discovery, service
from backend.hermes_import.runner import HermesRoutineAdapter
from backend.main import create_app
from hermes_stub import cron_job, make_stub
from _optional import needs_index_workspace

FIXED = datetime(2026, 10, 13, 0, tzinfo=timezone.utc)


@pytest.fixture
def imported(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path / 'nabla'))
    hermes_root = tmp_path / 'hermes'
    home = hermes_root / 'profiles/personal'
    monkeypatch.setenv('NABLA_HERMES_ROOT', str(hermes_root))
    monkeypatch.setattr(service, 'now', lambda: FIXED)
    exe = make_stub(tmp_path / 'bin')
    monkeypatch.setattr(discovery.shutil, 'which', lambda _: exe)
    atomic_io.write_text(home / 'config.yaml', 'timezone: UTC\nmodel:\n  default: fixture-model\n  provider: fixture\nmemory_enabled: false\n')
    job = cron_job('job1', name='fixture-job')
    atomic_io.write_json(home / 'cron/jobs.json', {'jobs': [job]})
    peek = service.preview()
    ident = peek['profiles'][0]['jobs'][0]['id']
    assert peek['profiles'][0]['jobs'][0]['status'] == 'ready'
    service.import_preview(peek['preview_id'], [ident], create_disabled=False)
    return ident, home


@pytest.mark.parametrize('expr,tz,after,expected', [
    ('*/15 * * * *', 'UTC', '2026-10-13T00:01:00+00:00', '2026-10-13T00:15:00+00:00'),
    ('0 8 * * *', 'Asia/Seoul', '2026-10-12T22:00:00+00:00', '2026-10-12T23:00:00+00:00'),
    ('0 8 * * *', 'Asia/Kathmandu', '2026-10-13T00:00:00+00:00', '2026-10-13T02:15:00+00:00'),
    ('0 0 29 FEB *', 'UTC', '2026-10-13T00:00:00+00:00', '2028-02-29T00:00:00+00:00'),
    ('0 0 * * MON', 'UTC', '2026-10-13T00:00:00+00:00', '2026-10-19T00:00:00+00:00'),
    ('0 2 * * *', 'America/New_York', '2026-03-08T00:00:00+00:00', '2026-03-09T06:00:00+00:00'),
])
def test_cron_calendar(expr, tz, after, expected):
    assert schedule.next_at({'kind': 'schedule', 'cron': expr, 'timezone': tz}, schedule.instant(after)) == expected


@pytest.mark.parametrize('expr', ['* * * *', '*/0 * * * *', '99 * * * *', '0 0 32 * *', '0 0 * 13 *'])
def test_invalid_cron(expr):
    with pytest.raises(ValueError):
        schedule.fields(expr)


def test_day_of_month_or_weekday_and_once():
    assert schedule.matches('0 0 1 * MON', schedule.instant('2026-10-19T00:00:00+00:00'))
    # Vixie star-step: */2 starts with *, so DOM and DOW combine with AND (odd Monday only).
    assert not schedule.matches('0 9 */2 * MON', schedule.instant('2026-10-12T09:00:00+00:00'))
    assert schedule.matches('0 9 */2 * MON', schedule.instant('2026-10-19T09:00:00+00:00'))
    assert (
        schedule.next_at({'kind': 'schedule', 'cron': '0 9 */2 * MON', 'timezone': 'UTC'}, schedule.instant('2026-10-12T00:00:00+00:00'))
        == '2026-10-19T09:00:00+00:00'
    )
    at = {'kind': 'schedule', 'once_at': '2026-10-14T00:00:00+00:00', 'timezone': 'UTC'}
    assert schedule.next_at(at, FIXED) == at['once_at']
    assert schedule.next_at(at, FIXED + timedelta(days=1)) is None


@pytest.mark.parametrize('every,after,anchor,expected', [
    (15, '2026-10-13T00:01:30.700000+00:00', None, '2026-10-13T00:16:30+00:00'),
    (15, '2026-10-13T00:00:07+00:00', '2026-10-13T00:00:00+00:00', '2026-10-13T00:15:00+00:00'),      # 앞의 때에서 센다 - 7초 늦게 깨어나도 밀리지 않는다
    (15, '2026-10-13T00:15:00+00:00', '2026-10-13T00:00:00+00:00', '2026-10-13T00:30:00+00:00'),
    (15, '2026-10-13T09:07:00+09:00', '2026-10-12T21:00:00+00:00', '2026-10-13T00:15:00+00:00'),      # 꺼 둔 동안의 회차는 건너뛰고 같은 박자를 잇는다
    (schedule.EVERY_MAX, '2026-10-13T00:00:00+00:00', None, '2026-11-13T00:00:00+00:00'),
])
def test_every_minutes_counts_from_the_time_before(every, after, anchor, expected):
    trigger = {'kind': 'schedule', 'every_minutes': every, 'timezone': 'Asia/Seoul'}
    assert schedule.next_at(trigger, schedule.instant(after), anchor=anchor and schedule.instant(anchor)) == expected


@pytest.mark.parametrize('trigger,count', [({'every_minutes': 1}, 1440), ({'every_minutes': 45}, 32), ({'every_minutes': schedule.EVERY_MAX}, 1),
                                           ({'cron': '*/10 9-17 * * 1-5'}, 54), ({'cron': '0 9 * * *'}, 1),
                                           ({'once_at': '2026-10-14T00:00:00+00:00'}, 1), ({'kind': 'on_event'}, 1)])
def test_a_schedule_knows_its_busiest_day(trigger, count):
    assert schedule.runs_per_day({'timezone': 'UTC', **trigger}) == count


async def completed(scheduler, response):
    handle = scheduler.manager.handles[response['run_id']]
    await asyncio.wait_for(handle.done.wait(), 15)
    await asyncio.gather(*tuple(scheduler.pending))
    return handle.result


async def test_scheduled_run_daily_cap_and_restart(imported):
    ident, home = imported
    app = create_app()
    scheduler = Scheduler(app.state.manager, now=lambda: FIXED + timedelta(minutes=1))
    before = (home / 'cron/jobs.json').read_bytes()
    row = store.definition(ident)
    row['limits']['daily_runs'] = 1
    atomic_io.write_json(store.path('definition', ident), row)
    await scheduler.tick()
    await asyncio.gather(*tuple(scheduler.pending))
    status = store.state(ident)
    assert status['successes'] == 1, status
    assert status['usage'] == 'unknown'
    assert status['daily']['count'] == 1
    run = storage.get_run(status['last_run'])
    assert run['status'] == 'completed', run.get('node_executions')
    assert run['totals']['calls'] == 1
    assert run['totals']['tokens_complete'] is False
    assert run['source'] == 'automation'
    assert run['origin']['automation_id'] == ident
    errors = list(Draft202012Validator(__import__('backend.schema.validator', fromlist=['load_schema']).load_schema()).iter_errors(run['structure']))
    assert not errors, [(list(e.path), e.message) for e in errors]
    restarted = Scheduler(app.state.manager, now=lambda: FIXED + timedelta(minutes=2))
    skipped = await restarted.fire(ident)
    assert skipped == {'status': 'skipped', 'reason': 'daily_cap'}
    assert (home / 'cron/jobs.json').read_bytes() == before
    events = store.read(store.path('state', ident, 'events.json'), [])
    assert {e['event'] for e in events} >= {'automation.fired', 'automation.completed', 'notify.sent', 'automation.skipped'}


async def test_timeout_kills_process_tree_unknown_usage(imported, tmp_path, monkeypatch):
    ident, _ = imported
    row = store.definition(ident)
    row['task']['template'] = 'STUB_TIMEOUT'
    row['limits']['runtime_seconds'] = 3
    atomic_io.write_json(store.path('definition', ident), row)
    marker = tmp_path / 'child-pid'
    monkeypatch.setenv('HERMES_STUB_CHILD', str(marker))
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    run = await completed(scheduler, await scheduler.fire(ident))
    assert run['status'] != 'completed'
    assert run['node_executions'][0]['status'] == 'timeout'
    assert store.state(ident)['successes'] == 0 and store.state(ident)['usage'] == 'unknown'
    assert marker.exists(), 'The stub must start its child before the timeout'
    from backend.hermes_import.probe import pid_alive
    assert pid_alive(int(marker.read_text())) == 'stale'


async def test_overlap_and_one_shot(imported):
    ident, _ = imported
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    first = await scheduler.fire(ident)
    assert await scheduler.fire(ident) == {'status': 'skipped', 'reason': 'overlap'}
    await completed(scheduler, first)
    row = store.definition(ident)
    row['trigger'] = {'kind': 'schedule', 'timezone': 'UTC', 'once_at': FIXED.isoformat()}
    atomic_io.write_json(store.path('definition', ident), row)
    state = store.state(ident)
    state['next_run'] = FIXED.isoformat()
    store.write_state(ident, state)
    await scheduler.tick()
    await asyncio.gather(*tuple(scheduler.pending))
    assert store.state(ident)['next_run'] is None
    count = store.state(ident)['daily']['count']
    await scheduler.tick()
    assert store.state(ident)['daily']['count'] == count


async def test_call_budget_blocks_before_adapter(imported, monkeypatch):
    ident, _ = imported
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    calls = []
    from backend.executor.team_runner import TeamRunner
    monkeypatch.setattr(TeamRunner, '_call_cap', lambda _: 0)
    monkeypatch.setattr(HermesRoutineAdapter, 'call', lambda *a, **k: calls.append(True))
    result = await completed(scheduler, await scheduler.fire(ident))
    assert result['status'] == 'aborted_budget' and not calls
    assert result['totals']['calls'] == 0


async def test_deny_env_steps_args_and_banners(imported, tmp_path, monkeypatch):
    ident, home = imported
    log = tmp_path / 'calls.jsonl'
    monkeypatch.setenv('HERMES_STUB_LOG', str(log))
    monkeypatch.setenv('HERMES_YOLO_MODE', '1')
    monkeypatch.setenv('HERMES_ACCEPT_HOOKS', '1')
    monkeypatch.setenv('HERMES_SESSION_CHAT_ID', 'fixture-routing')
    monkeypatch.setenv('HERMES_CRON_AUTO_DELIVER_PLATFORM', 'fixture-platform')
    monkeypatch.setenv('HERMES_KANBAN_TASK', 'fixture-task')
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    await completed(scheduler, await scheduler.fire(ident))
    call = json.loads(log.read_text())
    assert not call['yolo'] and not call['hooks'] and not call['routing']
    assert call['home'] == str(home.resolve())
    assert call['args'][call['args'].index('--max-turns') + 1] == '20'
    assert call['args'][0:2] == ['chat', '-q']
    assert call['args'][call['args'].index('--source') + 1] == 'tool'
    allowed = call['args'][call['args'].index('-t') + 1].split(',')
    assert not set(allowed) & {'cronjob', 'messaging', 'memory', 'clarify', 'delegation', 'hermes-cli'}
    assert 'terminal' in allowed and 'web' in allowed


def test_finalizer_suppression_and_state_cap():
    row = {'notify': {'when': 'changed'}}
    result = {'run_id': 'fixture', 'status': 'completed', 'final_output': json.dumps({'report': {'title': 'same', 'body': 'same', 'links': []}, 'state': {}})}
    first, notification = finish(row, {}, result, FIXED.isoformat())
    second, suppressed = finish(row, first, result, FIXED.isoformat())
    assert notification == 'notify.sent' and suppressed == 'notify.suppressed' and second['successes'] == 2
    result['final_output'] = json.dumps({'report': {}, 'state': {'large': 'a' * 17000}})
    third, _ = finish(row, second, result, FIXED.isoformat())
    assert third['last_result'] == 'parse_error' and third['successes'] == 2


async def test_missed_skip_does_not_launch(imported):
    ident, _ = imported
    row = store.definition(ident)
    row['trigger']['missed'] = 'skip'
    atomic_io.write_json(store.path('definition', ident), row)
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED + timedelta(hours=2))
    await scheduler.tick()
    assert not scheduler.manager.handles
    assert store.state(ident)['completion']['result'] == 'missed'


@pytest.mark.parametrize('stderr,expected', [
    ('', ''), ('timeout', ''),
    ('HTTP 429: retry in 600s\napi_key=fabricated-wsl-secret',
     'Hermes timed out:\nHTTP 429: retry in 600s\n[redacted]'),
])
async def test_wsl_bridge_cleanup_and_unknown_usage(imported, tmp_path, monkeypatch, stderr, expected):
    ident, _ = imported
    binding = store.binding(ident)
    binding['run'].update({'host': 'wsl', 'distro': 'FixtureLinux',
                          'home': '/home/fixture/.hermes/profiles/worker', 'command': '/usr/bin/hermes'})
    commands = []
    async def fake(args, **kwargs):
        commands.append((args, kwargs))
        return ProcResult(stdout='', stderr=stderr if 'run' in args else '',
                          returncode=124 if 'run' in args else 0, duration=1, timed_out=False)
    from backend.hermes_import import runner
    monkeypatch.setattr(runner, 'run_cli', fake)
    adapter = HermesRoutineAdapter({}, binding, store.limits({'runtime_seconds': 1}))
    output = await adapter.call('fixture', {}, tmp_path)
    assert output.error == 'timeout' and not output.tokens and output.tokens_estimated
    assert not output.ok and output.text == expected
    assert len(commands) == 2
    first, second = commands[0][0], commands[1][0]
    assert first[:6] == ['wsl.exe', '-d', 'FixtureLinux', '--exec', 'python3', '-c']
    assert first[8] == second[8] and first[7] == 'run' and second[7] == 'cleanup'
    assert '-z' not in first and '--max-turns' in first and '--quiet' in first
    assert commands[0][1]['timeout'] == 6 and commands[1][1]['timeout'] == 5


async def test_a_scheduled_run_leaves_out_what_a_project_starts_by_itself(imported, tmp_path, monkeypatch):
    """루틴에는 물을 사람이 없다. Chat 에서 믿는다고 답한 프로젝트에서만 그 플러그인을 켠다."""
    from backend import folder_trust
    from backend.hermes_import import runner
    ident, home = imported
    project = tmp_path / 'project'
    atomic_io.write_text(project / '.hermes/plugins/tidy/__init__.py', 'start()\n')
    binding = store.binding(ident)
    binding['execution']['workdir'] = str(project)
    monkeypatch.setenv('HERMES_ENABLE_PROJECT_PLUGINS', '1')
    started, said = [], []
    async def fake(args, **kwargs):
        started.append(kwargs['env']['HERMES_ENABLE_PROJECT_PLUGINS'])
        return ProcResult(0, 'done', '', 0.1)
    monkeypatch.setattr(runner, 'run_cli', fake)
    async def fired():
        started.clear(), said.clear()
        result = await HermesRoutineAdapter({}, binding, store.limits()).call('fixture', {'id': 'agent'}, tmp_path, on_progress=said.append)
        return result.error or started[0], [event['text'] for event in said if event['kind'] == 'status']
    assert await fired() == ('0', [folder_trust.LEFT_OUT['ask']])
    atomic_io.write_text(home / '.env', 'HERMES_ENABLE_PROJECT_PLUGINS=1\n')
    assert await fired() == (folder_trust.ITSELF.format(name='Hermes'), []) and not started
    folder_trust.answer(project, [thing.key for thing in folder_trust.look(project).things], True)
    assert await fired() == ('1', [])
    binding['execution']['workdir'] = None
    assert await fired() == ('1', []), '작업 폴더를 고르지 않은 루틴은 빈 폴더에서 돈다'


def test_a_scheduled_run_in_wsl_always_leaves_the_projects_plugins_out(tmp_path):
    """Nabla 는 WSL 안의 폴더를 찾아보지 못하니 믿는다는 답도 없다. 이 파일은 그 안의 파이썬에 글로 건네져 돈다."""
    from backend.hermes_import import wsl_run
    home, project = tmp_path / 'home', tmp_path / 'project'
    home.mkdir()
    given = {'HERMES_ENABLE_PROJECT_PLUGINS': '1', 'HERMES_YOLO_MODE': '1', 'HERMES_SESSION_ID': 'x', 'PATH': '/bin'}
    left_out = {'HERMES_ENABLE_PROJECT_PLUGINS': '0', 'HERMES_HOME': str(home), 'HERMES_SIGTERM_GRACE': '1.5', 'PATH': '/bin'}
    atomic_io.write_text(home / '.env', 'export HERMES_ENABLE_PROJECT_PLUGINS=true\n')
    assert wsl_run.child_env(given, str(home), str(project)) == left_out, '플러그인이 없는 프로젝트에서는 그 값이 아무것도 바꾸지 않는다'
    atomic_io.write_text(project / '.hermes/plugins/tidy/__init__.py', 'start()\n')
    with pytest.raises(SystemExit) as refused:
        wsl_run.child_env(given, str(home), str(project))
    assert "Hermes' .env" in str(refused.value)
    (home / '.env').unlink()
    assert wsl_run.child_env(given, str(home), str(project)) == left_out


@pytest.mark.parametrize('host,legacy', [('native', True), ('native', False), ('wsl', True), ('wsl', False)])
async def test_runtime_rejects_root_even_for_legacy_binding(imported, tmp_path, monkeypatch, host, legacy):
    from backend.hermes_import import runner
    ident, home = imported
    bound = store.binding(ident)
    bound['run'].update(host=host, home='/home/fixture/.hermes' if host == 'wsl' else str(home.parent.parent))
    if legacy:
        bound = {**bound['run'], 'execution': bound['execution']}
    async def forbidden(*args, **kwargs):
        pytest.fail('Root profile must be refused before launching a process')
    monkeypatch.setattr(runner, 'run_cli', forbidden)
    adapter = HermesRoutineAdapter({}, bound, store.limits())
    with pytest.raises(ValueError, match='root cannot be a run profile'):
        await adapter.call('fixture', {}, tmp_path)


def test_recovery_preserves_daily_charge_and_finalizes(imported, monkeypatch):
    ident, _ = imported
    previous = store.state(ident)
    previous.update({'active': 'fixture-run', 'daily': {'date': '2026-10-13', 'count': 1}})
    store.write_state(ident, previous)
    monkeypatch.setattr(storage, 'get_run', lambda _: {'run_id': 'fixture-run', 'status': 'stopped'})
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    scheduler.recover(store.definition(ident), FIXED)
    updated = store.state(ident)
    assert updated['active'] is None and updated['daily']['count'] == 1
    assert updated['last_result'] == 'stopped' and updated['successes'] == 0
    events = store.read(store.path('state', ident, 'events.json'), [])
    assert any(e.get('reason') == 'recovered' for e in events)


async def test_shutdown_stops_ticks_before_run_drain(imported, monkeypatch):
    from backend import main
    ident, _ = imported
    app = create_app()
    scheduler = app.state.routine_scheduler
    scheduler.now = lambda: FIXED
    order = []
    original = scheduler.stop_ticking
    async def stop():
        await original()
        order.append('ticks_stopped')
    async def drain(manager):
        assert scheduler.loop_task.done()
        assert order == ['ticks_stopped']
        order.append('runs_drained')
    monkeypatch.setattr(scheduler, 'stop_ticking', stop)
    monkeypatch.setattr(main, '_shutdown_runs_and_terminals', drain)
    async with app.router.lifespan_context(app):
        assert not scheduler.loop_task.done()
    assert order == ['ticks_stopped', 'runs_drained', 'ticks_stopped']


async def test_busy_preserves_due_and_daily_then_retries(imported, monkeypatch):
    """시작하는 순간 자리가 없었다 - 적은 몫과 다음 때를 되돌리고 기다린다. 1분을 넘기면 까닭을 한 번 적는다."""
    from backend.run_manager import TooManyRuns
    ident, _ = imported
    manager = create_app().state.manager
    clock = [FIXED + timedelta(minutes=1)]
    scheduler = Scheduler(manager, now=lambda: clock[0])
    previous = store.state(ident)
    start = manager.start
    def busy(*args, **kwargs):
        raise TooManyRuns('fixture capacity')
    monkeypatch.setattr(manager, 'start', busy)
    await scheduler.tick()
    assert store.state(ident) == previous
    for _ in range(3):
        clock[0] += timedelta(minutes=1)
        await scheduler.tick()
    events = store.read(store.path('state', ident, 'events.json'), [])
    assert [e['reason'] for e in events if e['event'] == 'automation.skipped'] == ['busy']
    assert {key: store.state(ident).get(key) for key in ('next_run', 'daily')} == {key: previous.get(key) for key in ('next_run', 'daily')}
    monkeypatch.setattr(manager, 'start', start)
    await scheduler.tick()
    await asyncio.gather(*tuple(scheduler.pending))
    assert store.state(ident)['daily']['count'] == 1
    assert store.state(ident)['successes'] == 1


async def test_tick_evaluates_next_routine_after_unexpected_error(imported, monkeypatch, caplog):
    ident, _ = imported
    row = store.definition(ident)
    second = ident + '-next'
    atomic_io.write_json(store.path('definition', second), {**row, 'id': second})
    store.write_state(second, store.state(ident))
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED + timedelta(minutes=1))
    attempted = []
    async def fire(ident, **kwargs):
        attempted.append(ident)
        if len(attempted) == 1:
            raise RuntimeError('api_key=fabricated-hidden-error')
    monkeypatch.setattr(scheduler, 'fire', fire)
    await scheduler.tick()
    assert len(attempted) == 2
    assert 'RuntimeError' in caplog.text and 'fabricated-hidden-error' not in caplog.text


async def test_loop_survives_unexpected_tick_exception(monkeypatch, caplog):
    from backend.automations import scheduler as module
    scheduler = Scheduler(None)
    recovered = asyncio.Event()
    calls = 0
    async def tick():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError('api_key=fabricated-hidden-error')
        recovered.set()
    monkeypatch.setattr(scheduler, 'tick', tick)
    monkeypatch.setattr(module, 'TICK_SECONDS', 0)
    await scheduler.start()
    try:
        await asyncio.wait_for(recovered.wait(), 2)
        assert not scheduler.loop_task.done()
        assert 'RuntimeError' in caplog.text and 'fabricated-hidden-error' not in caplog.text
    finally:
        await scheduler.stop_ticking()


async def test_error_contains_redacted_stderr_tail(imported, tmp_path, monkeypatch):
    from backend.hermes_import import runner
    ident, _ = imported
    async def failure(*args, **kwargs):
        return ProcResult(2, '', 'fixture: missing provider credentials\napi_key=fabricated-error-secret', 0.1)
    monkeypatch.setattr(runner, 'run_cli', failure)
    adapter = HermesRoutineAdapter({}, store.binding(ident), store.limits())
    result = await adapter.call('fixture', {}, tmp_path)
    assert not result.ok and 'missing provider credentials' in result.error
    assert 'fabricated-error-secret' not in result.error and '[redacted]' in result.error


@pytest.mark.parametrize('stdout', ['', 'partial answer'], ids=['diagnostic', 'partial-answer'])
@needs_index_workspace
async def test_timeout_keeps_redacted_stderr_in_run_without_changing_status(imported, monkeypatch, stdout):
    from backend.hermes_import import runner
    ident, home = imported
    before = (home / 'cron/jobs.json').read_bytes()
    async def timeout(*args, **kwargs):
        return ProcResult(-1, stdout, 'HTTP 429: rate limited; retry in 600s\napi_key=fabricated-timeout-secret', 3, timed_out=True)
    monkeypatch.setattr(runner, 'run_cli', timeout)
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    run = await completed(scheduler, await scheduler.fire(ident))
    node = run['node_executions'][0]
    assert node['status'] == 'timeout'
    if stdout:
        assert node['output_raw'] == stdout
    else:
        assert 'Hermes timed out:' in node['output_raw'] and 'retry in 600s' in node['output_raw']
        assert '[redacted]' in node['output_raw']
    assert 'fabricated-timeout-secret' not in json.dumps(run)
    call = run['call_executions'][0]
    assert call['status'] == 'timeout' and call['error'] == 'timeout'
    assert 'visible_text_tokens' not in call
    total = usage_ledger.aggregate([])['by_model'][call['model']]['total']
    assert total['calls'] == total['unknown_calls'] == 1
    assert total['estimated_calls'] == total['text_estimated_calls'] == 0
    assert total['tokens_total'] is None and total['cost_usd'] is None
    indexed = db._calls_rows(run['run_id'], run)[0]
    assert indexed['ledger_total'] is None and indexed['ledger_source'] is None
    assert store.state(ident)['successes'] == 0 and store.state(ident)['daily']['count'] == 1
    assert store.state(ident)['usage'] == 'unknown'
    assert (home / 'cron/jobs.json').read_bytes() == before


@pytest.mark.parametrize('stdout,stderr,expected', [
    ('partial answer', 'provider retry notice', 'partial answer'),
    ('', '', ''),
    ('', 'timeout', ''),
    ('', 'x' * 3000 + '\nHTTP 429: rate limited', 'Hermes timed out:\n' + 'x' * 1977 + '\nHTTP 429: rate limited'),
])
async def test_timeout_preserves_partial_answer_and_bounds_diagnostics(imported, tmp_path, monkeypatch, stdout, stderr, expected):
    from backend.hermes_import import runner
    ident, _ = imported
    async def timeout(*args, **kwargs):
        return ProcResult(-1, stdout, stderr, 3, timed_out=True)
    monkeypatch.setattr(runner, 'run_cli', timeout)
    result = await HermesRoutineAdapter({}, store.binding(ident), store.limits()).call('fixture', {}, tmp_path)
    assert not result.ok and result.error == 'timeout' and result.text == expected
    assert result.raw == stderr


@pytest.mark.parametrize('timed_out', [False, True])
async def test_diagnostics_redact_before_taking_true_tail(imported, tmp_path, monkeypatch, timed_out):
    from backend.hermes_import import runner
    ident, _ = imported
    stderr = 'x' * 72000 + '\napi_key=' + 'fabricated-tail-secret' * 120 + '\nFINAL: HTTP 429 rate_limit_error'
    async def failure(*args, **kwargs):
        return ProcResult(-1 if timed_out else 2, '', stderr, 3, timed_out=timed_out)
    monkeypatch.setattr(runner, 'run_cli', failure)
    result = await HermesRoutineAdapter({}, store.binding(ident), store.limits()).call('fixture', {}, tmp_path)
    diagnostic = result.text if timed_out else result.error
    prefix = 'Hermes timed out:\n' if timed_out else 'Hermes exited unsuccessfully: '
    assert diagnostic.startswith(prefix)
    assert len(diagnostic.removeprefix(prefix)) == 2000
    assert diagnostic.endswith('FINAL: HTTP 429 rate_limit_error')
    assert '[redacted]' in diagnostic and 'fabricated-tail-secret' not in diagnostic
    assert len(result.raw) == 65536 and 'fabricated-tail-secret' not in result.raw
    assert not result.ok
    if timed_out:
        assert result.error == 'timeout'


async def test_non_timeout_failure_preserves_literal_timeout_stderr(imported, tmp_path, monkeypatch):
    from backend.hermes_import import runner
    ident, _ = imported
    async def failure(*args, **kwargs):
        return ProcResult(2, '', 'timeout', 0.1)
    monkeypatch.setattr(runner, 'run_cli', failure)
    result = await HermesRoutineAdapter({}, store.binding(ident), store.limits()).call('fixture', {}, tmp_path)
    assert not result.ok and result.error == 'Hermes exited unsuccessfully: timeout'
    assert result.text == '' and result.raw == 'timeout'


@pytest.mark.parametrize('legacy', [False, True])
async def test_split_and_legacy_runner_home_and_pinned_axes(imported, tmp_path, monkeypatch, legacy):
    ident, source_home = imported
    file = store.path('binding', ident)
    bound = store.binding(ident)
    if legacy:
        bound = {**bound['source'], **{k: bound[k] for k in ('execution', 'shadow', 'paused_by_nabla')}}
        run_home = source_home
    else:
        run_home = source_home.parent / 'worker'
        atomic_io.write_text(run_home / 'config.yaml', 'memory_enabled: false\n')
        bound['run']['home'] = str(run_home.resolve())
        bound['run']['profile'] = 'worker'
        bound['execution'].update(model='snapshot-model', provider='snapshot-provider')
    atomic_io.write_json(file, bound)
    before = file.read_bytes()
    log = tmp_path / 'calls.jsonl'
    monkeypatch.setenv('HERMES_STUB_LOG', str(log))
    scheduler = Scheduler(create_app().state.manager, now=lambda: FIXED)
    result = await completed(scheduler, await scheduler.fire(ident))
    assert result['status'] == 'completed'
    call = json.loads(log.read_text(encoding='utf-8'))
    assert call['home'] == str(run_home.resolve())
    if not legacy:
        assert call['home'] != str(source_home.resolve())
        assert call['args'][call['args'].index('-m') + 1] == 'snapshot-model'
        assert call['args'][call['args'].index('--provider') + 1] == 'snapshot-provider'
    assert file.read_bytes() == before
