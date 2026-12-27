"""Team Routine 작성 · 검증 · 수정 · 되돌리기 단위 시험(D704)."""
from __future__ import annotations

from datetime import datetime, timezone
import subprocess
import threading

import pytest

from _optional import needs
from backend import atomic_io, plan_terms, projects
from backend.automations import agent_authoring, authoring, schedule, store

NOW = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)


def _init_git(path):
    path.mkdir(parents=True, exist_ok=True)
    for args in (
        ['init', '--initial-branch', 'main'],
        ['-c', 'user.name=Test', '-c', 'user.email=test@example.test', '-c', 'commit.gpgsign=false', 'commit', '--allow-empty', '-m', 'init'],
    ):
        subprocess.run(['git', '-C', str(path), '-c', 'core.fsmonitor=false', '-c', 'init.templateDir=', *args],
                       check=True, capture_output=True, text=True, timeout=30)


def _setup_env(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path))
    gitconfig = tmp_path / 'gitconfig'
    gitconfig.write_text('', encoding='utf-8')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(gitconfig))
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('GIT_TERMINAL_PROMPT', '0')
    atomic_io.write_json(tmp_path / 'registry' / 'models.json', [
        {'id': 'claude-cli', 'provider': 'anthropic', 'interface': 'cli', 'command': 'claude', 'available': True},
        {'id': 'agy-cli', 'provider': 'google', 'interface': 'cli', 'command': 'agy', 'cli_type': 'antigravity', 'available': True},
    ])
    atomic_io.write_json(tmp_path / 'registry' / 'roster' / 'researcher.json', {
        'id': 'researcher', 'name': 'Researcher', 'runtime': 'cli', 'engine': {'model_id': 'claude-cli'}, 'surface': 'headless',
    })
    atomic_io.write_json(tmp_path / 'registry' / 'roster' / 'reviewer.json', {
        'id': 'reviewer', 'name': 'Reviewer', 'runtime': 'cli', 'engine': {'model_id': 'claude-cli'}, 'surface': 'headless',
    })
    atomic_io.write_json(tmp_path / 'registry' / 'roster' / 'unsafe.json', {
        'id': 'unsafe', 'name': 'Unsafe', 'runtime': 'cli', 'engine': {'model_id': 'agy-cli'}, 'surface': 'headless',
    })
    atomic_io.write_json(tmp_path / 'registry' / 'roster' / 'terminal-only.json', {
        'id': 'terminal-only', 'name': 'Terminal Only', 'runtime': 'cli', 'engine': {'model_id': 'claude-cli'}, 'surface': 'pty',
    })
    # 안전한 2노드 리서치/유지보수 팀
    atomic_io.write_json(tmp_path / 'structures' / 'nightly-team.json', {
        'meta': {'id': 'nightly-team', 'name': 'Nightly Team', 'status': 'testing'},
        'graph': {
            'nodes': [
                {'id': 'lead', 'kind': 'agent', 'agent_ref': 'researcher', 'role_prompt': 'Investigate and propose.', 'transport': 'headless'},
                {'id': 'check', 'kind': 'agent', 'agent_ref': 'reviewer', 'role_prompt': 'Verify findings.', 'transport': 'headless'},
            ],
            'edges': [{'from': 'lead', 'to': 'check', 'transfer': {'mode': 'relay'}}],
            'final_output': 'check',
        },
        'policy': {'max_total_calls': 10},
    })
    # 읽기 전용을 강제할 수 없는 노드가 섞인 팀
    atomic_io.write_json(tmp_path / 'structures' / 'unsafe-team.json', {
        'meta': {'id': 'unsafe-team', 'name': 'Unsafe Team', 'status': 'testing'},
        'graph': {
            'nodes': [
                {'id': 'lead', 'kind': 'agent', 'agent_ref': 'researcher', 'role_prompt': 'Lead.', 'transport': 'headless'},
                {'id': 'writer', 'kind': 'agent', 'agent_ref': 'unsafe', 'role_prompt': 'Run.', 'transport': 'headless'},
            ],
            'edges': [{'from': 'lead', 'to': 'writer', 'transfer': {'mode': 'relay'}}],
            'final_output': 'writer',
        },
        'policy': {'max_total_calls': 8},
    })
    # PTY 전용 노드가 섞인 팀
    atomic_io.write_json(tmp_path / 'structures' / 'pty-team.json', {
        'meta': {'id': 'pty-team', 'name': 'PTY Team', 'status': 'testing'},
        'graph': {
            'nodes': [
                {'id': 'lead', 'kind': 'agent', 'agent_ref': 'terminal-only', 'role_prompt': 'Lead.', 'transport': 'pty', 'harness_mode': 'inherit'},
            ],
            'edges': [],
            'final_output': 'lead',
        },
        'policy': {'max_total_calls': 4},
    })
    repo = tmp_path / 'repo'
    _init_git(repo)
    proj = projects.add_project(repo, name='Demo Project')
    return proj


def _base_team(ident='nightly-research', **over):
    doc = {
        'id': ident,
        'name': 'Nightly research',
        'description': 'Scan issues and synthesize findings.',
        'owner': {'team_id': 'nightly-team'},
        'mode': 'research',
        'trigger': {'kind': 'schedule', 'cron': '0 2 * * *', 'timezone': 'UTC'},
        'task': {'template': 'Review recent commits and write a research brief.'},
    }
    doc.update(over)
    return doc


def test_research_team_validates_and_rejects_unenforced_readonly_nodes(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    clean, errors, warnings = authoring.validate(_base_team(), now=NOW)
    assert errors == [] and warnings == []
    assert clean['owner'] == {'team_id': 'nightly-team'}
    assert clean['mode'] == 'research'
    assert clean['guards']['max_open_prs'] == 3
    assert clean['guards']['quota_reserve_pct'] == 25

    _, bad_errors, _ = authoring.validate(_base_team('bad-ro', owner={'team_id': 'unsafe-team'}), now=NOW)
    assert any("read-only" in e for e in bad_errors), bad_errors

    _, missing_errors, _ = authoring.validate(_base_team('missing-sq', owner={'team_id': 'does-not-exist'}), now=NOW)
    assert any('does not exist' in e for e in missing_errors), missing_errors


def test_maintain_and_build_teams_require_project_and_warn_on_autonomy(tmp_path, monkeypatch):
    proj = _setup_env(tmp_path, monkeypatch)
    pid = proj['project_id']

    # maintain without project -> error
    _, errs, _ = authoring.validate(_base_team('maint-no-proj', mode='maintain'), now=NOW)
    assert any('requires a registered project_id' in e for e in errs), errs

    # maintain with N1 project -> valid with autonomy warning
    clean, errs, warns = authoring.validate(
        _base_team('maint-ok', mode='maintain', project_id=pid,
                    guards={'max_open_prs': 2, 'quota_reserve_pct': 30, 'scout': {'kind': 'git_changed'}}),
        now=NOW,
    )
    assert errs == []
    assert clean['project_id'] == pid
    assert clean['guards']['scout'] == {'kind': 'git_changed'}
    assert any('N2' in w for w in warns), warns

    # paused project emits paused warning
    projects.update_project(pid, {'autonomy': {'stage': 'N2', 'paused': True}})
    _, errs2, warns2 = authoring.validate(_base_team('maint-paused', mode='maintain', project_id=pid), now=NOW)
    assert errs2 == []
    assert any('paused' in w for w in warns2), warns2

    # build team with on_event trigger (no cron) -> valid, warns when stage < N4
    projects.update_project(pid, {'autonomy': {'stage': 'N3', 'paused': False}})
    build_doc, b_errs, b_warns = authoring.validate(_base_team(
        'auto-builder', mode='build', project_id=pid,
        trigger={'kind': 'on_event', 'timezone': 'Asia/Seoul'},
    ), now=NOW)
    assert b_errs == []
    assert build_doc['trigger'] == {'kind': 'on_event', 'timezone': 'Asia/Seoul'}
    assert any('N4' in w for w in b_warns), b_warns

    # pty-only team rejected even in maintain mode
    _, pty_errs, _ = authoring.validate(
        _base_team('pty-maint', owner={'team_id': 'pty-team'}, mode='maintain', project_id=pid), now=NOW,
    )
    assert any('terminal' in e for e in pty_errs), pty_errs


def test_events_and_guards_validation_and_agent_isolation(tmp_path, monkeypatch):
    proj = _setup_env(tmp_path, monkeypatch)
    pid = proj['project_id']

    # git_changed scout without project -> error
    _, errs, _ = authoring.validate(_base_team('bad-scout', guards={'scout': {'kind': 'git_changed'}}), now=NOW)
    assert any('git_changed' in e for e in errs), errs

    # on_event without events in research mode -> error
    _, errs, _ = authoring.validate(
        _base_team('ev-missing', trigger={'kind': 'on_event', 'timezone': 'UTC'}), now=NOW,
    )
    assert any('on_event' in e for e in errs), errs

    # on_event WITH events in research mode -> ok
    ev_doc, errs, _ = authoring.validate(_base_team(
        'ev-research',
        project_id=pid,
        trigger={'kind': 'on_event', 'timezone': 'UTC'},
        events={'types': ['ci_failed', 'issue_labeled'], 'labels': ['auto-fix'], 'cooldown_seconds': 600},
    ), now=NOW)
    assert errs == []
    assert ev_doc['events'] == {'types': ['ci_failed', 'issue_labeled'], 'labels': ['auto-fix'], 'cooldown_seconds': 600}

    # Agent routine cannot use maintain mode, events, guards, or on_event trigger
    agent_base = {
        'id': 'single-agent', 'name': 'Single', 'owner': {'agent_id': 'researcher'},
        'trigger': {'kind': 'schedule', 'cron': '0 9 * * *', 'timezone': 'UTC'},
        'task': {'template': 'Check status.'},
    }
    _, a_errs, _ = authoring.validate({**agent_base, 'mode': 'maintain'}, now=NOW)
    assert any('Only team routines' in e for e in a_errs)
    _, a_errs, _ = authoring.validate({**agent_base, 'events': {'types': ['ci_failed']}}, now=NOW)
    assert any('Only team routines' in e for e in a_errs)
    _, a_errs, _ = authoring.validate({**agent_base, 'guards': {'max_open_prs': 2}}, now=NOW)
    assert any('Only team routines' in e for e in a_errs)
    _, a_errs, _ = authoring.validate({**agent_base, 'trigger': {'kind': 'on_event', 'timezone': 'UTC'}}, now=NOW)
    assert any('schedule' in e for e in a_errs)


def test_team_routine_create_update_restore_preserves_enabled_and_origin(tmp_path, monkeypatch):
    proj = _setup_env(tmp_path, monkeypatch)
    pid = proj['project_id']
    doc, errs, _ = authoring.validate(_base_team('sq-life', mode='maintain', project_id=pid), now=NOW)
    assert errs == []
    created = authoring.create(doc, origin={'kind': 'user'}, now=NOW)
    assert created['runner'] == 'team'
    assert created['enabled'] is False
    assert authoring.is_team_routine(created) and authoring.is_managed_routine(created)
    assert not authoring.is_agent_routine(created)
    assert authoring.outline(created, now=NOW)['team_id'] == 'nightly-team'

    # Flip enabled on disk, then update -> enabled and origin preserved
    created['enabled'] = True
    atomic_io.write_json(store.path('definition', 'sq-life'), created)
    edited_in = {**authoring.editable(created), 'name': 'Nightly maintain v2'}
    clean_edit, errs, _ = authoring.validate(edited_in, now=NOW)
    assert errs == []
    updated = authoring.update(clean_edit, now=NOW)
    assert updated['enabled'] is True
    assert updated['name'] == 'Nightly maintain v2'
    assert updated['origin'] == {'kind': 'user'}

    # Restore previous version -> enabled still True
    restored = authoring.restore(created, now=NOW)
    assert restored['name'] == 'Nightly research'
    assert restored['enabled'] is True


def test_maintain_and_build_enforce_verifiable_write_isolation(tmp_path, monkeypatch):
    proj = _setup_env(tmp_path, monkeypatch)
    pid = proj['project_id']
    # 추가 모델: codex, kimi, external, acp
    models = [
        {'id': 'claude-cli', 'provider': 'anthropic', 'interface': 'cli', 'command': 'claude', 'available': True},
        {'id': 'codex-cli', 'provider': 'openai', 'interface': 'cli', 'command': 'codex', 'available': True},
        {'id': 'kimi-cli', 'provider': 'moonshot', 'interface': 'cli', 'command': 'kimi', 'available': True},
        {'id': 'ext-cli', 'provider': 'custom', 'interface': 'cli', 'adapter': 'external', 'command': 'mybot', 'available': True},
        {'id': 'agy-cli', 'provider': 'google', 'interface': 'cli', 'command': 'agy', 'cli_type': 'antigravity', 'available': True},
    ]
    atomic_io.write_json(tmp_path / 'registry' / 'models.json', models)
    for aid, mid, extra in (
        ('codex-dev', 'codex-cli', {}),
        ('kimi-dev', 'kimi-cli', {}),
        ('ext-dev', 'ext-cli', {}),
        ('inherit-dev', 'claude-cli', {'harness_mode': 'inherit'}),
        ('mcp-dev', 'claude-cli', {'harness': {'mcp': ['github']}}),
    ):
        atomic_io.write_json(tmp_path / 'registry' / 'roster' / f'{aid}.json', {
            'id': aid, 'name': aid, 'runtime': 'cli', 'engine': {'model_id': mid}, 'surface': 'headless', **extra,
        })
        atomic_io.write_json(tmp_path / 'structures' / f'sq-{aid}.json', {
            'meta': {'id': f'sq-{aid}', 'name': f'SQ {aid}', 'status': 'testing'},
            'graph': {
                'nodes': [{'id': 'work', 'kind': 'agent', 'agent_ref': aid, 'role_prompt': 'Fix.', 'transport': 'headless'}],
                'edges': [], 'final_output': 'work',
            },
            'policy': {'max_total_calls': 6},
        })
    # 노드 레벨 permission=full 또는 network=true 를 여는 팀
    atomic_io.write_json(tmp_path / 'structures' / 'sq-full-node.json', {
        'meta': {'id': 'sq-full-node', 'name': 'Full Node', 'status': 'testing'},
        'graph': {
            'nodes': [{'id': 'work', 'kind': 'agent', 'agent_ref': 'researcher', 'permission': 'full', 'role_prompt': 'Fix.', 'transport': 'headless'}],
            'edges': [], 'final_output': 'work',
        },
        'policy': {'max_total_calls': 6},
    })
    atomic_io.write_json(tmp_path / 'structures' / 'sq-net-node.json', {
        'meta': {'id': 'sq-net-node', 'name': 'Net Node', 'status': 'testing'},
        'graph': {
            'nodes': [{'id': 'work', 'kind': 'agent', 'agent_ref': 'researcher', 'network': True, 'role_prompt': 'Fix.', 'transport': 'headless'}],
            'edges': [], 'final_output': 'work',
        },
        'policy': {'max_total_calls': 6},
    })

    # kimi, external, agy, inherit, mcp, permission=full, network=true(routine network=false) 모두 거절
    kimi = _base_team('m-sq-kimi-dev', owner={'team_id': 'sq-kimi-dev'}, mode='maintain', project_id=pid)
    assert any('interactive use only' in e for e in authoring.validate(kimi, now=NOW)[1])              # 요금제의 조건(D863)이 먼저다. 격리의 판정은 아래에서 그것 없이 잰다
    monkeypatch.setattr(plan_terms, 'INTERACTIVE_ONLY', {})
    for bad_sq in ('unsafe-team', 'sq-kimi-dev', 'sq-ext-dev', 'sq-inherit-dev', 'sq-mcp-dev', 'sq-full-node', 'sq-net-node'):
        _, errs, _ = authoring.validate(
            _base_team(f'm-{bad_sq}', owner={'team_id': bad_sq}, mode='maintain', project_id=pid), now=NOW,
        )
        assert any('write isolation' in e for e in errs), (bad_sq, errs)

    # Windows Codex(edits=partial / danger-full-access) 는 거절, POSIX Codex(edits=enforced) 는 허용
    from backend.executor.adapters.codex_cli import CodexCLIAdapter
    monkeypatch.setitem(CodexCLIAdapter.permission_levels, 'edits', 'partial')
    _, win_errs, _ = authoring.validate(
        _base_team('m-codex-win', owner={'team_id': 'sq-codex-dev'}, mode='maintain', project_id=pid), now=NOW,
    )
    assert any('write isolation' in e for e in win_errs), win_errs

    monkeypatch.setitem(CodexCLIAdapter.permission_levels, 'edits', 'enforced')
    _, posix_errs, _ = authoring.validate(
        _base_team('m-codex-posix', owner={'team_id': 'sq-codex-dev'}, mode='maintain', project_id=pid), now=NOW,
    )
    assert posix_errs == [], posix_errs


@needs("backend.platform_tools")
def test_del_routine_contract_keeps_team_routines_isolated(tmp_path, monkeypatch):
    proj = _setup_env(tmp_path, monkeypatch)
    pid = proj['project_id']
    # 팀 루틴과 단일 에이전트 루틴 둘 다 생성
    sq_doc, errs, _ = authoring.validate(_base_team('sq-only', mode='maintain', project_id=pid), now=NOW)
    assert errs == []
    sq_saved = authoring.create(sq_doc, origin={'kind': 'user'}, now=NOW)

    ag_doc, errs, _ = authoring.validate({
        'id': 'ag-only', 'name': 'Agent routine', 'owner': {'agent_id': 'researcher'},
        'trigger': {'kind': 'schedule', 'cron': '0 9 * * *', 'timezone': 'UTC'},
        'task': {'template': 'Check inbox.'},
    }, now=NOW)
    assert errs == []
    authoring.create(ag_doc, origin={'kind': 'del'}, now=NOW)

    # Del 진입점(author='Del')은 팀 루틴 작성·수정·복원을 거절한다
    _, del_errs, _ = authoring.validate(_base_team('del-sq', mode='research'), author='Del', now=NOW)
    assert del_errs, 'Del should not validate team routine definitions'
    assert authoring.edit_problem('sq-only', author='Del') == 'is a team routine — change it in Routines'
    assert authoring.edit_problem('sq-only') is None
    with pytest.raises(ValueError):
        authoring.restore(sq_saved, author='Del', now=NOW)

    # Del list_routines 는 단일 에이전트·가져온 루틴만 반환한다(팀 루틴이 import/editable 로 섞이지 않음)
    from backend import platform_tools
    listed_ids = [r['id'] for r in platform_tools._routine_rows()]
    assert 'ag-only' in listed_ids
    assert 'sq-only' not in listed_ids


def test_concurrent_partial_updates_preserve_team_guards_and_next_run(tmp_path, monkeypatch):
    proj = _setup_env(tmp_path, monkeypatch)
    pid = proj['project_id']
    doc, errs, _ = authoring.validate(
        _base_team(
            'sq-concurrent',
            mode='maintain',
            project_id=pid,
            events={'types': ['ci_failed'], 'cooldown_seconds': 600},
            guards={'max_open_prs': 2, 'quota_reserve_pct': 30, 'allowed_paths': ['backend/**'], 'max_followups': 2},
        ),
        now=NOW,
    )
    assert errs == []
    authoring.create(doc, origin={'kind': 'user'}, now=NOW)

    real_build = agent_authoring.build_update_proposal
    first_entered = threading.Event()
    second_done = threading.Event()
    calls = {'count': 0}
    calls_lock = threading.Lock()

    def interleaved(current, patch):
        with calls_lock:
            calls['count'] += 1
            idx = calls['count']
        out = real_build(current, patch)
        if idx == 1:
            first_entered.set()
            second_done.wait(timeout=0.25)
        return out

    monkeypatch.setattr(agent_authoring, 'build_update_proposal', interleaved)

    errors: dict[str, BaseException] = {}

    def first():
        try:
            agent_authoring.update_routine('sq-concurrent', {'description': 'Tightened nightly audit'}, by='a1', now=NOW)
        except BaseException as exc:  # noqa: BLE001
            errors['first'] = exc

    def second():
        assert first_entered.wait(timeout=2.0)
        try:
            agent_authoring.update_routine('sq-concurrent', {'cron': '30 5 * * *', 'timezone': 'Asia/Seoul'}, by='a2', now=NOW)
        except BaseException as exc:  # noqa: BLE001
            errors['second'] = exc
        finally:
            second_done.set()

    t1, t2 = threading.Thread(target=first), threading.Thread(target=second)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not errors, errors

    final = store.definition('sq-concurrent')
    assert final['description'] == 'Tightened nightly audit'
    assert final['trigger']['cron'] == '30 5 * * *'
    assert final['trigger']['timezone'] == 'Asia/Seoul'
    assert final['guards']['allowed_paths'] == ['backend/**']
    assert final['guards']['max_followups'] == 2
    assert final['events'] == {'types': ['ci_failed'], 'cooldown_seconds': 600}
    assert store.state('sq-concurrent')['next_run'] == schedule.next_at(final['trigger'], NOW)


def test_an_agent_that_lets_a_team_edit_or_use_the_web_turns_its_routine_off(tmp_path, monkeypatch):
    """사람이 켠 것은 읽기만 하는 조사였다. 에이전트가 프로젝트를 고치는 일이나 웹이 열린 일로 바꾸면 사람이 다시 켤 때까지 돌지 않는다."""
    works = {'mode': 'maintain', 'project_id': _setup_env(tmp_path, monkeypatch)['project_id']}

    def changed(ident, start, patch):
        doc, errors, _ = authoring.validate(_base_team(ident, **start), now=NOW)
        assert errors == []
        authoring.create(doc, origin={'kind': 'user'}, now=NOW)
        authoring.turn(ident, True, now=NOW)
        saved, warnings = agent_authoring.update_routine(ident, patch, by='a1', now=NOW)
        assert (agent_authoring.TURNED_OFF in warnings) is (saved['enabled'] is False)
        return saved['enabled']

    assert changed('opens-edits', {}, works) is False
    assert changed('opens-web', {}, {'network': True}) is False
    assert changed('new-work', works, {'task': 'Delete the old files.'}) is False
    assert changed('new-web-work', {'network': True}, {'task': 'Look for something else.'}) is False
    assert changed('only-reads', {}, {'task': 'Review the open issues.'}) is True
    assert changed('later', works, {'cron': '30 5 * * *', 'name': 'Later', 'mode': 'maintain'}) is True
