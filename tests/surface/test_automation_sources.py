"""AU1의 읽기·귀속·가림 계약. 외부 프로그램과 실제 홈은 사용하지 않는다."""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import automation_sources as sources, atomic_io, storage
from backend.automations import store
from backend.automations.inventory.runner import CommandResult, TASK_QUERY, is_readonly
from backend.hermes_import import discovery

REAL_DETECT = discovery.detect
#: 작업 스케줄러와 WSL 은 Windows 에서만 읽는다(`automation_sources`)
windows = pytest.mark.skipif(os.name != 'nt', reason='the task scheduler and WSL are read only on Windows')
NOW = datetime(2026, 1, 2, 3, tzinfo=timezone.utc)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path))
    monkeypatch.setenv('NABLA_HERMES_ROOT', str(tmp_path / 'hermes'))
    monkeypatch.delenv('NABLA_MOCK', raising=False)
    monkeypatch.setattr(sources.roster, 'list_agents', lambda: [])
    monkeypatch.setattr(sources, 'model_declarations', lambda: [])
    monkeypatch.setattr(sources.reports, 'list_agents', lambda: [])
    calls = []
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return CommandResult(argv, 0, '[]' if argv[0] == 'powershell' or '--output=json' in argv else '', '')
    instance = sources.Inventory(run=run, now=lambda: NOW, detect=REAL_DETECT, startup=tmp_path / 'startup')
    return instance, calls, tmp_path


def job(root, profile='atlas', content=None):
    home = root / 'hermes/profiles' / profile
    atomic_io.write_json(home / 'cron/jobs.json', content if content is not None else {'jobs': [{
        'id': 'daily-check', 'name': 'Private prompt-derived name', 'prompt': 'PRIVATE-PROMPT-CANARY',
        'schedule': {'kind': 'cron', 'expr': '0 6 * * *'}, 'enabled': True,
        'next_run_at': '2026-01-03T06:00:00Z', 'last_run_at': '2026-01-02T06:00:00Z', 'last_status': 'ok'}]})
    return home


def test_hermes_jobs_are_read_per_profile_without_calling_hermes(machine):
    instance, calls, root = machine
    job(root, 'atlas'); job(root, 'beacon')
    data = instance.snapshot(show_system=True)
    rows = [r for r in data['items'] if r['source'] == 'hermes']
    assert len(rows) == 2 and rows[0]['next_run']
    text = json.dumps(data)
    assert 'PRIVATE-PROMPT-CANARY' not in text and 'Private prompt-derived name' not in text
    assert 'atlas' not in text and 'beacon' not in text
    assert all(c[0][0] != 'hermes' for c in calls)


def test_a_changed_hermes_job_format_fails_only_that_source(machine):
    instance, calls, root = machine
    job(root, 'atlas', {'jobs': 'new-format'})
    job(root, 'beacon')
    data = instance.snapshot()
    assert len([r for r in data['items'] if r['source'] == 'hermes']) == 1
    assert next(s for s in data['sources'] if s['source'] == 'hermes')['status'] == 'error'


@windows
def test_windows_tasks_skip_microsoft_and_hide_system_jobs_by_default(machine):
    instance, calls, root = machine
    tasks = [{'path': '\\Microsoft\\Windows\\', 'name': 'Maintenance'},
             {'path': '\\', 'name': 'Vendor Updater', 'state': 'Ready'},
             {'path': '\\', 'name': 'Daily Check', 'state': 'Ready'}]
    instance.run = lambda argv, **kwargs: CommandResult(argv, 0, json.dumps(tasks) if argv[0] == 'powershell' else '', '')
    assert [r['name'] for r in instance.snapshot()['items']] == ['\\Daily Check']
    assert len(instance.snapshot(show_system=True)['items']) == 2
    assert "Where-Object { $_.TaskPath -notlike '\\Microsoft\\*' }" in TASK_QUERY


def test_startup_items_show_as_at_sign_in(machine):
    instance, _, root = machine
    (root / 'startup').mkdir()
    (root / 'startup/fixture-worker.vbs').write_text('shell.Run "C:\\Fixture\\worker.exe --secret PRIVATE-CANARY", 0', encoding='utf-8')
    rows = instance.snapshot()['items']
    assert len(rows) == 1 and rows[0]['schedule'] == 'At sign-in'
    assert rows[0]['details']['target'] and 'PRIVATE-CANARY' not in json.dumps(rows)


@windows
def test_wsl_reads_running_distributions_only(machine):
    instance, calls, _ = machine
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        output = 'Ubuntu\n' if '--running' in argv else '0 6 * * * /usr/bin/fixture-check\n' if 'crontab' in argv else '[]'
        return CommandResult(argv, 0, output, '')
    instance.run = run
    data = instance.snapshot()
    assert any(r['source'] == 'wsl_crontab' for r in data['items'])
    assert all(argv[argv.index('-d') + 1] == 'Ubuntu' for argv, _ in calls if '-d' in argv)
    assert not any(argv[1:] == ['--list', '--quiet'] for argv, _ in calls)
    assert all(k['timeout'] <= 15 for _, k in calls)


def test_a_pc_without_wsl_reports_no_wsl_error(machine, monkeypatch):
    """배포판이 하나도 등록되지 않은 PC 의 WSL 은 읽기 실패가 아니라 없음이다. `wsl.exe` 도 띄우지 않는다."""
    instance, calls, _ = machine
    monkeypatch.setattr(sources.sys, 'platform', 'win32')
    monkeypatch.setattr(sources.hostpath, 'no_wsl_distro', lambda: True)
    data = instance.snapshot()
    assert next(s for s in data['sources'] if s['source'] == 'wsl')['status'] == 'not_detected'
    assert not any('wsl' in argv[0] for argv, _ in calls)


@pytest.mark.parametrize('bom', ['', '\ufeff'])
def test_wsl_utf16le_list_output_reaches_cron_and_systemd(machine, monkeypatch, bom):
    from backend.automations.inventory import runner
    instance, _, _ = machine
    monkeypatch.setattr(sources.sys, 'platform', 'win32')
    fixture = Path(__file__).parents[1] / 'fixtures' / 'wsl-running-utf16le.txt'
    # run_sync가 실제 UTF-16LE 바이트를 UTF-8 replace로 읽은 경로까지 재현한다.
    listing = bom + fixture.read_bytes().decode('utf-8', 'replace')
    calls = []

    def run_sync(argv, **kwargs):
        calls.append(argv)
        output = listing if '--running' in argv else '0 6 * * * /usr/bin/fixture-check\n' if 'crontab' in argv else '[]'
        return CommandResult(argv, 0, output, '')

    monkeypatch.setattr(runner, 'run_sync', run_sync)
    instance.run = runner.run_readonly
    data = instance.snapshot()
    assert any(r['source'] == 'wsl_crontab' for r in data['items'])
    assert next(s for s in data['sources'] if s['source'] == 'wsl')['status'] == 'ok'
    executed = [argv for argv in calls if '-d' in argv and any(command in argv for command in ('crontab', 'list-timers', 'list-units'))]
    assert executed and all(argv[argv.index('-d') + 1] == 'Ubuntu' for argv in executed)
    assert all('\x00' not in arg and '\ufeff' not in arg for argv in executed for arg in argv)
    assert any('crontab' in argv for argv in executed)
    assert any('list-timers' in argv for argv in executed)
    assert any('list-units' in argv for argv in executed)


def test_a_failing_source_does_not_hide_the_others(machine):
    instance, _, root = machine
    job(root)
    def fail():
        raise TimeoutError('SECRET-EXCEPTION-CANARY')
    instance.windows = fail
    data = instance.snapshot()
    assert data['items'] and next(s for s in data['sources'] if s['source'] == 'windows_task_scheduler')['status'] == 'error'
    assert 'SECRET-EXCEPTION-CANARY' not in json.dumps(data)


def test_command_lines_are_redacted(machine):
    instance, _, root = machine
    tasks = [{'path': '\\', 'name': 'Check', 'state': 'Ready', 'actions': [{
        'execute': str(root / 'bin/worker.exe'), 'arguments': '--token SHORT-CANARY password=OTHER-CANARY user=private@example.invalid'}]}]
    instance.run = lambda argv, **kwargs: CommandResult(argv, 0, json.dumps(tasks) if argv[0] == 'powershell' else '', '')
    text = json.dumps(instance.snapshot())
    assert 'SHORT-CANARY' not in text and 'OTHER-CANARY' not in text
    assert 'private@example.invalid' not in text and str(root) not in text


@windows
def test_inventory_runs_only_allow_listed_read_commands(machine):
    instance, calls, root = machine
    instance.snapshot(refresh=True)
    assert calls and all(is_readonly(argv) for argv, _ in calls)
    for argv in [['hermes', 'cron', 'list'], ['powershell', '-Command', 'Start-ScheduledTask'],
                 ['wsl', '-d', 'Ubuntu', '--exec', 'sh', '-c', 'crontab -l'],
                 ['wsl', '-d', 'Ubuntu', '--exec', 'systemctl', '--user', 'start', 'worker.service'],
                 ['C:/tmp/wsl.exe', '--list', '--running', '--quiet']]:
        assert not is_readonly(argv)
        with pytest.raises(PermissionError):
            instance.command()(argv)


def test_owner_attribution_is_exact_or_marked_inferred(machine, monkeypatch):
    instance, _, root = machine
    monkeypatch.setattr(sources.roster, 'list_agents', lambda: [{'id': 'worker', 'name': 'Worker', 'runtime': 'cli',
        'engine': {'model_id': 'hermes', 'headless': {'args': ['--profile', 'atlas']}}}])
    job(root)
    data = instance.snapshot()
    found = next(r for r in data['items'] if r['source'] == 'hermes')
    assert found['owner']['id'] == 'worker' and found['owner']['confidence'] == 'exact'
    atomic_io.write_json(root / 'config/automation-owners.json', {'inferred_owners': {found['id']: 'worker'}})
    monkeypatch.setattr(sources.roster, 'list_agents', lambda: [{'id': 'worker', 'name': 'Worker'}])
    assert instance.snapshot(refresh=True)['items'][0]['owner']['confidence'] == 'inferred'


@windows
def test_owned_cli_updater_is_visible_and_vendor_author_is_hidden(machine, monkeypatch):
    instance, _, _ = machine
    monkeypatch.setattr(sources.roster, 'list_agents', lambda: [{'id': 'fixture-cli', 'engine': {'command': 'C:/Fixture/agent.exe'}}])
    tasks = [{'path': '\\', 'name': 'Fixture CLI updater', 'state': 'Ready', 'actions': [{'execute': 'C:/Fixture/agent.exe'}]},
             {'path': '\\', 'name': 'Device helper', 'author': 'Intel Corporation', 'state': 'Ready'}]
    instance.run = lambda argv, **kwargs: CommandResult(argv, 0, json.dumps(tasks) if argv[0] == 'powershell' else '', '')
    rows = instance.snapshot()['items']
    assert len(rows) == 1 and rows[0]['owner']['id'] == 'fixture-cli'


def test_refresh_never_changes_an_external_schedule(machine):
    instance, _, root = machine
    home = job(root)
    atomic_io.write_json(home / 'gateway_state.json', {'pid': 2147483647})
    before = {p: p.read_bytes() for p in home.rglob('*') if p.is_file()}
    instance.snapshot(refresh=True)
    instance.snapshot(refresh=True)
    assert before == {p: p.read_bytes() for p in home.rglob('*') if p.is_file()}


@windows
def test_scan_stopped_is_explicit_and_does_not_change_the_next_refresh(machine):
    instance, calls, _ = machine
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return CommandResult(argv, 0, 'StoppedFixture\n' if argv[1:] == ['--list', '--quiet'] else '[]' if '--output=json' in argv or argv[0] == 'powershell' else '', '')
    instance.run = run
    instance.snapshot(scan_stopped=True)
    assert any('-d' in argv and 'StoppedFixture' in argv for argv, _ in calls)
    calls.clear()
    instance.snapshot(refresh=True)
    assert not any('-d' in argv for argv, _ in calls)


def test_import_pairs_use_source_not_run_profile(machine, monkeypatch):
    instance, _, root = machine
    home = job(root)
    ident = 'imported-fixture'
    atomic_io.write_json(root / 'config/automation-owners.json', {'hermes_profiles': {'atlas': 'fixture-runner', 'beacon': 'fixture-runner'}})
    atomic_io.write_json(store.path('definition', ident), {'id': ident, 'kind': 'routine', 'name': 'Imported fixture',
        'owner': {'agent_id': 'fixture-runner'}, 'trigger': {'kind': 'cron', 'expr': '0 6 * * *'}, 'enabled': False})
    atomic_io.write_json(store.path('binding', ident), {'source': {'host': 'native', 'distro': None, 'home': str(home), 'profile': 'atlas', 'job_id': 'daily-check'},
        'run': {'profile': 'beacon'}, 'shadow': True, 'paused_by_nabla': False})
    result = instance.snapshot()
    original = next(r for r in result['items'] if r['source'] == 'hermes')
    assert original['owner']['id'] == 'fixture-runner'
    assert original['details']['paired_automation'] == ident and original['details']['run_profile'] == 'beacon'


def test_an_old_definition_owned_by_a_squad_id_reads_as_a_team_target(machine):
    """D501 - `registry/automations` 의 정의 파일은 고쳐 쓰지 않는다: 옛 `owner.squad_id` 도 새 `owner.team_id` 와 같은 팀 대상으로 읽는다."""
    instance, _, root = machine
    for ident, owner_key in (('old-weekly', 'squad_id'), ('new-weekly', 'team_id')):
        atomic_io.write_json(store.path('definition', ident), {'id': ident, 'kind': 'workflow', 'name': ident, 'owner': {owner_key: 'review-team'},
                                                                'trigger': {'kind': 'cron', 'expr': '0 6 * * 1'}, 'enabled': True})
    rows = {r['source_ref']: r for r in instance.snapshot()['items'] if r['source'] == 'nabla'}
    for ident in ('old-weekly', 'new-weekly'):
        assert rows[ident]['owner']['kind'] == 'team' and rows[ident]['owner']['id'] == 'review-team', rows[ident]['owner']


def test_unknown_is_visible_and_gateway_is_a_hidden_stale_service(machine):
    instance, _, root = machine
    home = job(root)
    atomic_io.write_json(home / 'gateway_state.json', {'pid': 2147483647})
    assert instance.snapshot()['items'][0]['owner']['name'] == 'Unknown owner'
    service = next(r for r in instance.snapshot(show_system=True)['items'] if r['kind'] == 'service')
    assert service['system'] and service['status'] == 'stale'


def test_invalid_owner_rules_do_not_hide_sources(machine):
    instance, _, root = machine
    job(root)
    atomic_io.write_json(root / 'config/automation-owners.json', {'hermes_profiles': []})
    result = instance.snapshot()
    assert result['items'] and next(s for s in result['sources'] if s['source'] == 'owner_rules')['status'] == 'error'


def test_runner_uses_pinned_executables_and_clean_env(monkeypatch):
    from backend.automations.inventory import runner
    calls = []
    monkeypatch.setattr(runner, 'run_sync', lambda argv, **kwargs: calls.append((argv, kwargs)) or CommandResult(argv, 0, '[]', ''))
    monkeypatch.setattr(runner, 'clean_env', lambda: {'INVENTORY_FIXTURE': 'safe'})
    runner.run_readonly(['powershell', '-NoProfile', '-NonInteractive', '-Command', TASK_QUERY])
    assert calls[0][0][0] == runner.pinned('powershell')
    assert calls[0][1]['env'] == {'INVENTORY_FIXTURE': 'safe'}


def test_source_deadline_refuses_later_commands(machine, monkeypatch):
    instance, calls, _ = machine
    ticks = iter([0, sources.SOURCE_SECONDS + 1])
    monkeypatch.setattr(sources, 'time', SimpleNamespace(monotonic=lambda: next(ticks)))
    run = instance.command()
    with pytest.raises(TimeoutError):
        run(['wsl', '--list', '--running', '--quiet'])
    assert not calls


def test_inventory_does_not_trigger_model_availability_probes(machine, monkeypatch):
    instance, _, _ = machine
    monkeypatch.setattr(storage, 'list_models', lambda: pytest.fail('Inventory requested a live model probe'))
    instance.snapshot()


def test_untrusted_schedule_labels_do_not_republish_private_text(machine):
    instance, _, root = machine
    job(root, content={'jobs': [{'id': 'private-label', 'prompt': 'PRIVATE-TEXT-CANARY',
        'schedule': {'kind': 'cron', 'expr': 'PRIVATE-TEXT-CANARY'}, 'schedule_display': 'PRIVATE-TEXT-CANARY'}]})
    data = instance.snapshot()
    assert data['items'][0]['schedule'] == 'Unknown schedule'
    assert 'PRIVATE-TEXT-CANARY' not in json.dumps(data)


def test_nabla_routines_display_real_cron_and_once_at_triggers_with_legacy_fallback(machine):
    from backend.hermes_import import service

    instance, _, _ = machine
    cron_trigger = service.trigger({'schedule': {'kind': 'cron', 'expr': '0 6 * * *'}}, timezone_name='UTC')
    once_trigger = service.trigger({'schedule': {'kind': 'once', 'run_at': '2026-10-14T00:00:00+00:00'}})
    for ident, trig in [
        ('real-cron', cron_trigger),
        ('real-once', once_trigger),
        ('legacy-expr', {'kind': 'cron', 'expr': '15 * * * *'}),
        ('legacy-at', {'kind': 'once', 'at': '2026-10-15T12:00:00+00:00'}),
        ('every', {'kind': 'schedule', 'every_minutes': 90, 'timezone': 'UTC'}),
    ]:
        atomic_io.write_json(store.path('definition', ident), {
            'id': ident, 'kind': 'routine', 'name': ident,
            'owner': {'agent_id': 'fixture-runner'}, 'trigger': trig, 'enabled': True,
        })
    items = {r['source_ref']: r for r in instance.snapshot()['items'] if r['source'] == 'nabla'}
    assert items['real-cron']['schedule'] == 'Every day at 06:00'
    assert items['real-cron']['details']['schedule_raw'] == '0 6 * * *'
    assert items['real-once']['schedule'] == '2026-10-14T00:00:00+00:00'
    assert items['real-once']['details']['schedule_raw'] == '2026-10-14T00:00:00+00:00'
    assert items['legacy-expr']['schedule'] == 'Every hour at minute 15'
    assert items['legacy-expr']['details']['schedule_raw'] == '15 * * * *'
    assert items['legacy-at']['schedule'] == '2026-10-15T12:00:00+00:00'
    assert items['legacy-at']['details']['schedule_raw'] == '2026-10-15T12:00:00+00:00'
    assert items['every']['schedule'] == 'Every 90 minutes' and items['every']['details']['schedule_raw'] == ''


def test_nabla_rows_carry_the_routine_id_that_the_write_routes_take(machine):
    """Routines 한 목록(WP24)의 On / Off · Run now 는 Nabla 행의 `source_ref` 를 `/api/automations/routines/{id}/…` 의 id 로 넘긴다.
    가져오기가 짓는 id 꼴(`hermes-` + 16진 24자)이 출구의 가림(`safe`)을 지나도 그대로여야 하고, 팀 대상 정의(옛 `kind: workflow`)는
    owner kind 가 team 이어야 화면이 그 줄을 Agent Team 대상으로 읽는다."""
    from backend.hermes_import import service

    instance, _, _ = machine
    trigger = service.trigger({'schedule': {'kind': 'cron', 'expr': '0 6 * * *'}}, timezone_name='UTC')
    routine = service.routine_id({'id': 'profile-fixture'}, {'id': 'job-fixture'})
    assert re.fullmatch(r'hermes-[0-9a-f]{24}', routine)                      # 양성 대조 — 가져오기의 실제 id 꼴을 쓴다
    atomic_io.write_json(store.path('definition', routine), {
        'id': routine, 'kind': 'routine', 'name': 'Daily brief',
        'owner': {'agent_id': 'fixture-runner'}, 'trigger': trigger, 'enabled': True,
    })
    atomic_io.write_json(store.path('definition', 'team-nightly'), {
        'id': 'team-nightly', 'kind': 'workflow', 'name': 'Nightly review',
        'owner': {'team_id': 'fixture-team'}, 'trigger': trigger, 'enabled': False,
    })
    rows = {r['source_ref']: r for r in instance.snapshot()['items'] if r['source'] == 'nabla'}
    assert set(rows) == {routine, 'team-nightly'}
    for ident, row in rows.items():
        assert store.ID.fullmatch(row['source_ref'])
        assert row['id'] != ident                                               # 행 id 는 인벤토리의 해시다 — 쓰기 라우트의 id 가 아니다
    assert rows[routine]['kind'] == 'routine' and rows[routine]['enabled'] is True
    assert rows[routine]['owner'] == {'id': 'fixture-runner', 'kind': 'agent', 'name': 'fixture-runner', 'confidence': 'exact'}
    assert rows['team-nightly']['kind'] == 'workflow' and rows['team-nightly']['enabled'] is False
    assert (rows['team-nightly']['owner']['id'], rows['team-nightly']['owner']['kind']) == ('fixture-team', 'team')

