"""Agent Team Routines 실행 엔진 통합 시험 — Phase 1 (Research), Phase 2 (Maintain + Worktree + Hard Stops + Guardrails), Phase 3 (Events + Proposals + Build Closed Loop)(D704)."""
from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from _git_template import copy_repo
from backend import atomic_io, chat_permissions, projects, worktrees
from backend.automations import authoring, proposals, scheduler, team_routines, store

FIXED = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ['git', '-C', str(repo), '-c', 'core.fsmonitor=false', '-c', 'init.templateDir=',
         '-c', 'user.name=Test', '-c', 'user.email=test@example.test', '-c', 'commit.gpgsign=false', *args],
        capture_output=True, text=True, check=True, timeout=30,
    )
    return res.stdout.strip()


def _init_repo(path: Path, files: dict[str, str]) -> Path:
    return copy_repo(
        path,
        branch="main",
        files={rel: content.encode("utf-8") for rel, content in files.items()},
        message="Initial commit",
        author=("Test", "test@example.test"),
    )


class FakeManager:
    """실제 RunManager.start 시그니처를 흉내 내는 결정적 가짜 실행기."""

    def __init__(self, handler):
        self.handler = handler
        self.handles = {}
        self.calls = []
        self.app = SimpleNamespace(state=SimpleNamespace(notifier=None))

    def start(self, structure, query, mode, *, run_id=None, source=None, origin=None, **launch):
        done = asyncio.Event()
        handle = SimpleNamespace(run_id=run_id, done=done, result=None)
        self.handles[run_id] = handle
        call = {'structure': structure, 'query': query, 'mode': mode, 'run_id': run_id,
                'source': source, 'origin': origin, 'launch': launch}
        self.calls.append(call)

        async def _finish():
            await asyncio.sleep(0)
            handle.result = self.handler(call)
            done.set()

        asyncio.create_task(_finish())
        return handle


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path / 'nabla'))
    monkeypatch.setenv('NABLA_MOCK', '1')
    gitconfig = tmp_path / 'gitconfig'
    gitconfig.write_text('', encoding='utf-8')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(gitconfig))
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('GIT_TERMINAL_PROMPT', '0')

    root = tmp_path / 'nabla'
    atomic_io.write_json(root / 'registry' / 'models.json', [
        {'id': 'claude-cli', 'provider': 'anthropic', 'interface': 'cli', 'command': 'claude', 'available': True},
    ])
    atomic_io.write_json(root / 'registry' / 'roster' / 'lead.json', {
        'id': 'lead', 'name': 'Lead', 'runtime': 'cli', 'engine': {'model_id': 'claude-cli'}, 'surface': 'headless',
    })
    atomic_io.write_json(root / 'registry' / 'roster' / 'critic.json', {
        'id': 'critic', 'name': 'Critic', 'runtime': 'cli', 'engine': {'model_id': 'claude-cli'}, 'surface': 'headless',
    })
    atomic_io.write_json(root / 'structures' / 'dev-team.json', {
        'meta': {'id': 'dev-team', 'name': 'Dev Team', 'status': 'testing'},
        'graph': {
            'nodes': [
                {'id': 'plan', 'kind': 'agent', 'agent_ref': 'lead', 'role_prompt': 'Plan.', 'transport': 'headless'},
                {'id': 'verify', 'kind': 'agent', 'agent_ref': 'critic', 'role_prompt': 'Verify.', 'transport': 'headless'},
            ],
            'edges': [{'from': 'plan', 'to': 'verify', 'transfer': {'mode': 'relay'}}],
            'final_output': 'verify',
        },
        'policy': {'max_total_calls': 12},
    })
    repo = _init_repo(tmp_path / 'demo-repo', {
        'README.md': '# Demo\n',
        'src/app.py': 'def greet():\n    return "hi"\n',
        'backend/hard_stops.py': '# marker so hard_stops recognizes nabla-style protected files too\n',
    })
    proj = projects.add_project(repo, name='Demo')
    return SimpleNamespace(root=root, repo=repo, project=proj)


def _create_enabled(ident, **over):
    doc = {
        'id': ident,
        'name': ident.replace('-', ' ').title(),
        'owner': {'team_id': 'dev-team'},
        'mode': 'research',
        'trigger': {'kind': 'schedule', 'cron': '0 9 * * *', 'timezone': 'UTC'},
        'task': {'template': 'Inspect the project and report.'},
        **over,
    }
    clean, errs, _ = authoring.validate(doc, now=FIXED)
    assert errs == [], errs
    saved = authoring.create(clean, origin={'kind': 'user'}, now=FIXED)
    saved['enabled'] = True
    atomic_io.write_json(store.path('definition', ident), saved)
    return saved


async def _drain(sched):
    if sched.pending:
        await asyncio.gather(*tuple(sched.pending))


def test_a_report_is_written_in_the_language_of_its_task(env):
    """지시문은 한국어라도 사람이 읽을 글은 과제의 말을 따른다 - 한 에이전트의 보고도 팀의 보고와 제안도 같은 한 줄을 듣는다."""
    assert team_routines.REPORT_LANGUAGE in scheduler.REPORT_PROMPT
    routine = {'task': {'template': 'Read the shop and tell me what a buyer would not understand.'}}
    assert team_routines.build_team_query(routine, {}).endswith(team_routines.REPORT_LANGUAGE)


@pytest.mark.parametrize('mode', ['research', 'maintain', 'build'])
async def test_a_team_with_an_ended_model_stops_before_the_count_the_proposal_and_the_worktree(env, monkeypatch, mode):
    monkeypatch.setattr(team_routines, 'check_project_gate', lambda routine: (env.project, None))
    monkeypatch.setattr(proposals, 'has_approved_proposal', lambda *a, **k: True)
    monkeypatch.setattr(proposals, 'claim_next_approved', lambda *a, **k: pytest.fail('a proposal was taken'))
    monkeypatch.setattr(team_routines, 'open_worktree', lambda *a, **k: pytest.fail('a worktree was opened'))
    monkeypatch.setattr(team_routines, 'team_problem', lambda *a, **k: None)
    _create_enabled('nightly', project_id=env.project['project_id'], mode=mode)
    atomic_io.write_json(env.root / 'registry' / 'models.json', [
        {'id': 'claude-cli', 'provider': 'anthropic', 'interface': 'cli', 'command': 'claude', 'available': True},
        {'id': 'old-cli', 'provider': 'anthropic', 'interface': 'cli', 'command': 'claude', 'available': True, 'cli_model': 'old-model', 'submodels': [],
         'retire_after': {'old-model': '2026-07-23'}}])
    atomic_io.write_json(env.root / 'registry' / 'roster' / 'critic.json', {
        'id': 'critic', 'name': 'Critic', 'runtime': 'cli', 'engine': {'model_id': 'old-cli'}, 'surface': 'headless'})
    mgr = FakeManager(lambda call: pytest.fail('a run was started'))
    out = await scheduler.Scheduler(mgr, now=lambda: FIXED).fire('nightly')
    assert (out['status'], out['reason'], mgr.calls) == ('skipped', 'model_ended', [])
    assert "Node 'verify'" in out['detail'] and 'old-model, 2026-07-23' in out['detail'] and out['detail'].endswith('Choose another model')
    state = store.state('nightly')
    assert 'daily' not in state and state['completion']['detail'] == out['detail']


async def test_phase1_research_team_enforces_readonly_records_proposals_and_handles_prose(env):
    _create_enabled('nightly-research', project_id=env.project['project_id'], mode='research')

    outputs = iter([
        json.dumps({
            'report': {'title': 'Nightly audit', 'body': 'Found one improvement.', 'links': ['https://example.test/1']},
            'state': {'seen': 1},
            'proposals': [{'title': 'Add retry helper', 'summary': 'Wrap HTTP calls.', 'scope': 'small', 'spec': 'Add backoff.'}],
        }),
        'Plain markdown summary without JSON block.\nSee https://example.test/prose',
    ])

    mgr = FakeManager(lambda call: {'run_id': call['run_id'], 'status': 'completed', 'final_output': next(outputs)})
    sched = scheduler.Scheduler(mgr, now=lambda: FIXED)

    # 1. Structured output run
    res1 = await sched.fire('nightly-research')
    assert res1['status'] == 'running'
    await _drain(sched)
    assert mgr.calls[0]['launch']['permission'] == 'research'
    assert mgr.calls[0]['launch']['chat_permission'] == chat_permissions.UNVERIFIED
    assert mgr.calls[0]['launch']['network'] is False
    st1 = store.state('nightly-research')
    assert st1['last_result'] == 'completed' and st1['state'] == {'seen': 1}
    props = proposals.list_proposals('nightly-research')
    assert len(props) == 1 and props[0]['title'] == 'Add retry helper' and props[0]['status'] == 'pending'

    # 2. Natural-language fallback run (no parse_error!)
    res2 = await sched.fire('nightly-research')
    assert res2['status'] == 'running'
    await _drain(sched)
    st2 = store.state('nightly-research')
    assert st2['last_result'] == 'completed'
    assert 'Plain markdown summary' in st2['report']['body']
    assert st2['report']['links'] == ['https://example.test/prose']


async def test_the_next_round_knows_what_was_proposed_and_what_the_person_decided(env):
    """앞선 제안을 모르는 팀은 같은 것을 말만 바꿔 다시 낸다 - 글이 달라 지문으로는 못 거르고 사람의 목록에 둘 다 선다."""
    ident = 'weekly-ideas'
    _create_enabled(ident, project_id=env.project['project_id'], mode='research')
    mgr = FakeManager(lambda call: {'run_id': call['run_id'], 'status': 'completed', 'final_output': json.dumps({
        'report': {'title': 'Ideas', 'body': 'Two ideas.', 'links': []}, 'state': {},
        'proposals': [{'title': 'Say what shipping costs', 'summary': 'Under the list.'}, {'title': 'Show the sizes', 'summary': 'One line each.'}],
    })})
    sched = scheduler.Scheduler(mgr, now=lambda: FIXED)

    async def told():
        """이 회차의 팀이 들은 앞선 제안. 그 대목이 없으면 None."""
        assert (await sched.fire(ident))['status'] == 'running'
        await _drain(sched)
        _, found, rest = mgr.calls[-1]['query'].partition('앞서 낸 제안과 사람의 결정')
        return json.loads(rest.split('```json\n')[1].split('\n```')[0]) if found else None

    assert await told() is None
    ideas = [{'title': 'Show the sizes', 'decision': 'waiting', 'summary': 'One line each.'},
             {'title': 'Say what shipping costs', 'decision': 'waiting', 'summary': 'Under the list.'}]
    assert await told() == ideas

    sizes = next(row for row in proposals.list_proposals(ident) if row['title'] == 'Show the sizes')
    proposals.decide(ident, sizes['id'], decision='reject', note='The size is on the label.', now=FIXED)
    assert await told() == [{**ideas[0], 'decision': 'declined', 'note': 'The size is on the label.'}, ideas[1]]


async def test_phase2_maintain_gates_worktree_commit_no_change_cleanup_and_hard_stop(env, monkeypatch):
    pid = env.project['project_id']
    _create_enabled('nightly-fix', project_id=pid, mode='maintain',
                    guards={'max_open_prs': 2, 'quota_reserve_pct': 0, 'scout': {'kind': 'none'}, 'create_draft_pr': True})

    mgr_calls = []

    def handler(call):
        mgr_calls.append(call)
        wt = Path(call['launch']['workspace'])
        mode = call['query']
        if 'SCENARIO_CLEAN' in mode:
            (wt / 'src' / 'app.py').write_text('def greet():\n    return "hello"\n', encoding='utf-8', newline='\n')
        elif 'SCENARIO_HARD_STOP' in mode:
            (wt / 'backend' / 'hard_stops.py').write_text('# tampered\n', encoding='utf-8', newline='\n')
        return {'run_id': call['run_id'], 'status': 'completed', 'final_output': 'Done'}

    mgr = FakeManager(handler)
    sched = scheduler.Scheduler(mgr, now=lambda: FIXED)

    # Project starts at N1 -> maintain skips with autonomy_insufficient (no daily charge)
    r_low = await sched.fire('nightly-fix')
    assert r_low == {'status': 'skipped', 'reason': 'autonomy_insufficient'}
    assert store.state('nightly-fix').get('daily') is None

    # Raise to N2 + paused -> skips with project_paused
    projects.update_project(pid, {'autonomy': {'stage': 'N2', 'paused': True}})
    assert await sched.fire('nightly-fix') == {'status': 'skipped', 'reason': 'project_paused'}

    # Unpause at N2 -> runs in isolated worktree
    projects.update_project(pid, {'autonomy': {'stage': 'N2', 'paused': False}})

    # Scenario A: no changes -> worktree automatically cleaned up!
    res_nc = await sched.fire('nightly-fix')
    assert res_nc['status'] == 'running'
    await _drain(sched)
    st_nc = store.state('nightly-fix')
    assert st_nc['last_result'] == 'completed'
    assert st_nc['consecutive_failures'] == 0
    assert st_nc['report']['body'] == 'Done'
    assert st_nc['sent_fingerprint']
    assert st_nc['last_worktree']['outcome'] == 'no_changes'
    assert st_nc['last_worktree']['removed'] is True
    assert worktrees.list_worktrees(pid) == []

    # Scenario B: clean edit -> committed on isolated branch + Draft PR URL captured; main repo untouched!
    defn = store.definition('nightly-fix')
    defn['task']['template'] = 'SCENARIO_CLEAN: Fix greet message.'
    atomic_io.write_json(store.path('definition', 'nightly-fix'), defn)
    monkeypatch.setattr(team_routines, 'publish', lambda routine, project, wt, branch, sha, title, body, **kw: {
        'outcome': 'pr_opened', 'pr_url': 'https://github.com/octo/demo/pull/42'})
    res_clean = await sched.fire('nightly-fix')
    assert res_clean['status'] == 'running'
    await _drain(sched)
    st_clean = store.state('nightly-fix')
    assert st_clean['last_result'] == 'completed'
    assert st_clean['last_worktree']['outcome'] == 'pr_opened'
    assert st_clean['last_worktree']['pr_url'] == 'https://github.com/octo/demo/pull/42'
    assert (env.repo / 'src' / 'app.py').read_text(encoding='utf-8') == 'def greet():\n    return "hi"\n'
    assert len(st_clean['open_prs']) == 1

    # Scenario C: hard-stop edit -> blocked before push/PR, creates hard_stop escalation proposal!
    pr_called = []
    monkeypatch.setattr(team_routines, 'publish',
                        lambda *a, **k: pr_called.append(1) or {'outcome': 'pr_opened', 'pr_url': 'https://should-not-happen'})
    defn['task']['template'] = 'SCENARIO_HARD_STOP: Touch protected file.'
    atomic_io.write_json(store.path('definition', 'nightly-fix'), defn)
    res_hs = await sched.fire('nightly-fix')
    assert res_hs['status'] == 'running'
    await _drain(sched)
    st_hs = store.state('nightly-fix')
    assert st_hs['last_result'] == 'hard_stop_blocked'
    assert st_hs['last_worktree']['outcome'] == 'hard_stop_blocked'
    assert pr_called == []
    escalations = [p for p in proposals.list_proposals('nightly-fix') if p['kind'] == 'hard_stop']
    assert len(escalations) == 1 and escalations[0]['hard_stop_reasons']
    assert st_hs['state'] == st_clean['state']
    assert st_hs['sent_fingerprint'] == st_clean['sent_fingerprint']
    assert st_hs['consecutive_failures'] == 1
    escalation = escalations[0]
    with pytest.raises(proposals.HardStopApprovalError, match='Inspect the worktree manually'):
        proposals.decide('nightly-fix', escalation['id'], decision='approve')
    worktree_id = escalation['worktree_id']
    path = Path(worktrees.get_worktree(worktree_id)['path'])
    assert (path / 'backend' / 'hard_stops.py').read_text(encoding='utf-8') == '# tampered\n'
    with pytest.raises(worktrees.WorktreeError, match='uncommitted changes'):
        worktrees.remove_worktree(worktree_id)
    initial_root = projects.get_project(pid).get('worktree_root')
    projects.update_project(pid, {'worktree_root': str(path.parent.with_name('another-routine-root'))})
    with pytest.raises(ValueError, match='Could not remove the worktree safely'):
        proposals.decide('nightly-fix', escalation['id'], decision='reject')
    assert path.is_dir()
    assert proposals.list_proposals('nightly-fix')[-1]['status'] == 'pending'
    projects.update_project(pid, {'worktree_root': initial_root})
    decided, forwarded = proposals.decide('nightly-fix', escalation['id'], decision='reject')
    assert decided['status'] == 'rejected' and forwarded is None
    assert not path.exists()
    assert worktree_id not in {row['worktree_id'] for row in worktrees.list_worktrees(pid)}
    assert escalation['branch'] not in _git(env.repo, 'branch', '--list', escalation['branch'])
    assert '# tampered' not in (env.repo / 'backend' / 'hard_stops.py').read_text(encoding='utf-8')


async def test_phase2_guardrails_scout_backpressure_quota_and_backoff(env, monkeypatch):
    pid = env.project['project_id']
    projects.update_project(pid, {'autonomy': {'stage': 'N2', 'paused': False}})
    _create_enabled('guard-test', project_id=pid, mode='maintain', guards={
        'max_open_prs': 1, 'quota_reserve_pct': 25, 'scout': {'kind': 'git_changed'}, 'backoff_max_failures': 2,
    })

    # Make due for scheduled runs
    def set_due(t):
        st = store.state('guard-test')
        st['next_run'] = (t - timedelta(seconds=5)).isoformat()
        store.write_state('guard-test', st)

    now = [FIXED]
    outcome = ['completed']
    mgr = FakeManager(lambda call: (
        {'run_id': call['run_id'], 'status': 'completed', 'final_output': 'ok'}
        if outcome[0] == 'completed'
        else outcome[0]
    ))
    sched = scheduler.Scheduler(mgr, now=lambda: now[0])

    # 1. Quota reserve blocks scheduled run when remaining < 25%
    monkeypatch.setattr(team_routines.usage, 'snapshot', lambda **kw: {
        'providers': {'claude': {'windows': [{'percent': 82}]}},
    })
    set_due(now[0])
    assert await sched.fire('guard-test', scheduled=True) == {'status': 'skipped', 'reason': 'quota_reserved'}
    assert len(mgr.calls) == 0

    # Raise remaining quota above reserve -> first scheduled run executes and records HEAD cursor
    monkeypatch.setattr(team_routines.usage, 'snapshot', lambda **kw: {
        'providers': {'claude': {'windows': [{'percent': 40}]}},
    })
    set_due(now[0])
    assert (await sched.fire('guard-test', scheduled=True))['status'] == 'running'
    await _drain(sched)
    assert len(mgr.calls) == 1
    state = store.state('guard-test')
    assert state['last_result'] == 'completed'
    assert state['cursor']['last_head_sha'] == _git(env.repo, 'rev-parse', 'HEAD').strip()
    assert state['consecutive_failures'] == 0

    # 2. Scout skips second scheduled run because git HEAD has not changed
    now[0] += timedelta(hours=1)
    set_due(now[0])
    assert await sched.fire('guard-test', scheduled=True) == {'status': 'skipped', 'reason': 'scout_unchanged'}
    assert len(mgr.calls) == 1

    # New commit on repo wakes up scout
    (env.repo / 'README.md').write_text('# Demo v2\n', encoding='utf-8')
    _git(env.repo, 'add', 'README.md')
    _git(env.repo, 'commit', '-m', 'Update README')

    # 3. Backpressure blocks when open_prs reaches max_open_prs=1
    st = store.state('guard-test')
    st['open_prs'] = [{'branch': 'routine/guard-test-existing', 'pr_url': 'https://github.com/octo/demo/pull/1', 'status': 'open'}]
    store.write_state('guard-test', st)
    now[0] += timedelta(hours=1)
    set_due(now[0])
    assert await sched.fire('guard-test', scheduled=True) == {'status': 'skipped', 'reason': 'backpressure_pr_cap'}

    # Clear open_prs
    st = store.state('guard-test')
    st['open_prs'] = []
    store.write_state('guard-test', st)

    # 4. Usage-limit failure sets backoff_until = resets_at!
    reset_iso = (now[0] + timedelta(hours=3)).isoformat()
    outcome[0] = {
        'run_id': 'r-ul', 'status': 'failed',
        'usage_limit': {'status': 'usage_limited', 'provider': 'claude', 'resets_at': reset_iso},
    }
    now[0] += timedelta(minutes=5)
    set_due(now[0])
    assert (await sched.fire('guard-test', scheduled=True))['status'] == 'running'
    await _drain(sched)
    st_ul = store.state('guard-test')
    assert st_ul['backoff_reason'] == 'usage_limited'
    assert st_ul['backoff_until'] == reset_iso

    # Scheduled run before resets_at skips with usage_limited
    now[0] += timedelta(hours=1)
    set_due(now[0])
    assert await sched.fire('guard-test', scheduled=True) == {'status': 'skipped', 'reason': 'usage_limited'}

    # After resets_at, 2 consecutive normal failures trigger exponential circuit_breaker
    now[0] += timedelta(hours=4)
    outcome[0] = {'run_id': 'r-fail', 'status': 'failed', 'error': 'boom'}
    set_due(now[0])
    assert (await sched.fire('guard-test', scheduled=True))['status'] == 'running'
    await _drain(sched)
    st_cb = store.state('guard-test')
    assert st_cb['backoff_reason'] == 'circuit_breaker' and st_cb.get('backoff_until')
    now[0] += timedelta(minutes=5)
    set_due(now[0])
    assert await sched.fire('guard-test', scheduled=True) == {'status': 'skipped', 'reason': 'circuit_breaker'}


async def test_phase3_events_dedupe_cooldown_and_closed_loop_build_pipeline(env):
    pid = env.project['project_id']
    projects.update_project(pid, {'autonomy': {'stage': 'N4', 'paused': False}})

    # Research routine (emits proposals) + Event-driven Maintain routine + Event-driven Build routine (N4)
    _create_enabled('research-loop', project_id=pid, mode='research')
    _create_enabled(
        'ci-healer', project_id=pid, mode='maintain',
        trigger={'kind': 'on_event', 'timezone': 'UTC'},
        events={'types': ['ci_failed', 'issue_labeled'], 'labels': ['auto-fix'], 'cooldown_seconds': 300},
        guards={'max_open_prs': 3, 'quota_reserve_pct': 0, 'scout': {'kind': 'none'}},
    )
    _create_enabled(
        'feature-builder', project_id=pid, mode='build',
        trigger={'kind': 'on_event', 'timezone': 'UTC'},
        guards={'max_open_prs': 3, 'quota_reserve_pct': 0, 'scout': {'kind': 'none'}, 'create_draft_pr': False},
    )

    now = [FIXED]

    def handler(call):
        origin = call['origin']['automation_id']
        if origin == 'research-loop':
            return {
                'run_id': call['run_id'], 'status': 'completed',
                'final_output': json.dumps({
                    'report': {'title': 'Proposal batch', 'body': 'Found feature.', 'links': []},
                    'state': {},
                    'proposals': [{'title': 'Add health endpoint', 'summary': 'Expose /health', 'scope': 'small',
                                   'spec': 'Create src/health.py', 'target_routine_id': 'feature-builder'}],
                }),
            }
        if origin == 'feature-builder':
            wt = Path(call['launch']['workspace'])
            (wt / 'src' / 'health.py').write_text('OK = True\n', encoding='utf-8', newline='\n')
            return {'run_id': call['run_id'], 'status': 'completed', 'final_output': 'Implemented /health'}
        return {'run_id': call['run_id'], 'status': 'completed', 'final_output': 'Checked CI'}

    mgr = FakeManager(handler)
    sched = scheduler.Scheduler(mgr, now=lambda: now[0])

    # 1. Build routine refuses to run without human-approved proposal
    assert await sched.fire('feature-builder') == {'status': 'skipped', 'reason': 'no_approved_proposals'}

    # 2. Event label filtering, dedupe, and cooldown
    unmatched = await sched.dispatch_event({'type': 'issue_labeled', 'project_id': pid, 'labels': ['docs']})
    assert unmatched['matched'] == []
    d1 = await sched.dispatch_event({'type': 'ci_failed', 'project_id': pid, 'dedupe_key': 'run-101', 'title': 'Tests failed'})
    assert len(d1['fired']) == 1 and d1['fired'][0]['routine_id'] == 'ci-healer'
    await _drain(sched)

    # Same dedupe_key -> skipped with event_duplicate
    d_dup = await sched.dispatch_event({'type': 'ci_failed', 'project_id': pid, 'dedupe_key': 'run-101'})
    assert d_dup['skipped'] == [{'routine_id': 'ci-healer', 'reason': 'event_duplicate'}]

    # Different dedupe_key within cooldown -> skipped with event_cooldown
    d_cool = await sched.dispatch_event({'type': 'ci_failed', 'project_id': pid, 'dedupe_key': 'run-102'})
    assert d_cool['skipped'] == [{'routine_id': 'ci-healer', 'reason': 'event_cooldown'}]

    # 3. Closed-loop self-evolution: Research -> Proposal -> Human Approval -> Forward -> Build -> Completed!
    assert (await sched.fire('research-loop'))['status'] == 'running'
    await _drain(sched)
    r_props = proposals.list_proposals('research-loop')
    assert len(r_props) == 1 and r_props[0]['status'] == 'pending'

    decided, forwarded = proposals.decide(
        'research-loop', r_props[0]['id'], decision='approve', note='Looks great',
        expected_spec_hash=r_props[0]['spec_hash'],
        expected_target_routine_id='feature-builder',
        expected_target_project_id=pid,
        now=now[0],
    )
    assert decided['status'] == 'forwarded'
    assert not proposals.has_approved_proposal('research-loop')
    assert forwarded is not None and forwarded['routine_id'] == 'feature-builder' and forwarded['status'] == 'approved'

    # Public dispatch rejects internal proposal_approved event
    with pytest.raises(ValueError):
        await sched.dispatch_event({
            'type': 'proposal_approved', 'project_id': pid, 'routine_id': 'feature-builder', 'proposal_id': forwarded['id'],
        })

    # Internal dispatch wakes feature-builder, implements in isolated worktree, and marks BOTH proposals completed!
    d_build = await sched.dispatch_event({
        'type': 'proposal_approved', 'project_id': pid, 'routine_id': 'feature-builder', 'proposal_id': forwarded['id'],
    }, allow_internal=True)
    assert len(d_build['fired']) == 1 and d_build['fired'][0]['routine_id'] == 'feature-builder'
    await _drain(sched)

    build_query = next(call['query'] for call in mgr.calls if call['origin']['automation_id'] == 'feature-builder')
    assert '승인된 구현 제안' in build_query and '앞서 낸 제안' not in build_query  # 지을 것은 하나다
    b_state = store.state('feature-builder')
    assert b_state['last_result'] == 'completed'
    assert b_state['last_worktree']['outcome'] == 'branch_ready'
    assert not (env.repo / 'src' / 'health.py').exists()  # main checkout stays clean!
    assert proposals.list_proposals('feature-builder')[0]['status'] == 'completed'
    orig = proposals.list_proposals('research-loop')[0]
    assert orig['status'] == 'completed' and orig['branch'] == b_state['last_worktree']['branch']


async def test_worktree_squash_commit_blocks_branch_switch_reverted_secret_and_hooks(env, monkeypatch):
    """P1-2 & P1-3: 브랜치 전환 · 중간 커밋의 보호 파일 되돌리기 · 비ASCII 경로 · 실행 비트 · 로컬 훅 차단을 검증한다."""
    pid = env.project['project_id']
    projects.update_project(pid, {'autonomy': {'stage': 'N2', 'paused': False}})
    _create_enabled(
        'squash-maint', project_id=pid, mode='maintain',
        guards={'max_open_prs': 3, 'quota_reserve_pct': 0, 'scout': {'kind': 'none'}, 'create_draft_pr': True},
    )
    routine = store.definition('squash-maint')
    project = projects.get_project(pid)
    wt = team_routines.open_worktree(routine, project, 'run001', FIXED)
    wt_path = Path(wt['path'])

    # 팀이 다른 브랜치로 갈아타고 보호 파일을 커밋했다가 다음 커밋에서 되돌리고, 비ASCII 파일과 +x 스크립트를 남긴다
    _git(wt_path, 'checkout', '-b', 'decoy-branch')
    (wt_path / 'backend' / 'hard_stops.py').write_text('# leaked intermediate change\n', encoding='utf-8')
    _git(wt_path, 'add', 'backend/hard_stops.py')
    _git(wt_path, 'commit', '-m', 'intermediate secret commit')
    _git(wt_path, 'checkout', wt['base_commit'], '--', 'backend/hard_stops.py')
    _git(wt_path, 'commit', '-m', 'revert protected file')
    (wt_path / 'docs').mkdir(exist_ok=True)
    (wt_path / 'docs' / '한글-노트.md').write_text('# 한글 문서\n', encoding='utf-8')
    (wt_path / 'run.sh').write_text('#!/bin/sh\necho ok\n', encoding='utf-8')
    # Linux 에서는 스냅샷의 git add -A 가 디스크 권한을 다시 읽는다. 실제로 실행 가능한 스크립트를 남긴다.
    (wt_path / 'run.sh').chmod(0o755)
    _git(wt_path, 'add', 'run.sh')
    _git(wt_path, 'update-index', '--chmod=+x', 'run.sh')
    assert _git(wt_path, 'ls-files', '--stage', 'run.sh').startswith('100755 ')

    # 로컬 훅(pre-commit / pre-push) 심기 — finalize_worktree 가 절대 실행하면 안 된다
    hook_marker = env.repo / '.hook_ran'
    git_dir = Path(_git(wt_path, 'rev-parse', '--git-common-dir'))
    if not git_dir.is_absolute():
        git_dir = (wt_path / git_dir).resolve()
    hooks_dir = git_dir / 'hooks'
    hooks_dir.mkdir(parents=True, exist_ok=True)
    for name in ('pre-commit', 'pre-push'):
        hook_file = hooks_dir / name
        hook_file.write_text(f"#!/bin/sh\necho ran > '{hook_marker.as_posix()}'\nexit 1\n", encoding='utf-8')

    # 원격 푸시 호출 인자를 캡처해 정확한 SHA refspec 과 --no-verify 를 검증한다
    push_calls = []
    orig_run_sync = team_routines.run_sync

    def spy_run_sync(argv, **kw):
        if 'push' in argv:
            push_calls.append(list(argv))
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        return orig_run_sync(argv, **kw)

    monkeypatch.delenv('NABLA_MOCK', raising=False)
    monkeypatch.setattr(team_routines, 'run_sync', spy_run_sync)
    real_run = subprocess.run
    monkeypatch.setattr(
        team_routines.subprocess, 'run',
        lambda cmd, *a, **kw: (
            SimpleNamespace(returncode=0, stdout='https://github.com/octo/demo/pull/42\n', stderr='')
            if isinstance(cmd, list) and cmd and cmd[0] == 'gh'
            else real_run(cmd, *a, **kw)
        ),
    )
    gh_project = {**project, 'github_status': True, 'remote': 'origin', 'default_branch': 'main'}

    outcome = team_routines.finalize_worktree(
        routine, gh_project, wt, {'run_id': 'run001', 'status': 'completed'}, {'title': 'Safe note', 'body': 'ok'}, FIXED,
    )
    assert outcome['outcome'] == 'pr_opened', outcome
    commit_sha = outcome['commit']
    assert not hook_marker.exists()
    # 단일 스쿼시 커밋의 부모는 base_commit 하나뿐 — 중간 커밋 이력이 전혀 없다!
    parents = _git(wt_path, 'show', '-s', '--format=%P', commit_sha).split()
    assert parents == [wt['base_commit']]
    # 원래 브랜치가 검증된 commit_sha 를 가리키고, push 도 정확히 <commit_sha>:refs/heads/<branch> + --no-verify 로 나간다
    assert _git(wt_path, 'rev-parse', f"refs/heads/{wt['branch']}") == commit_sha
    assert len(push_calls) == 1
    assert '--no-verify' in push_calls[0]
    assert f"{commit_sha}:refs/heads/{wt['branch']}" in push_calls[0]

    # _collect_commit_changes 는 비ASCII 경로와 100755 실행 비트를 정확히 읽는다
    changes = team_routines._collect_commit_changes(wt_path, wt['base_commit'], commit_sha, project_kind='nabla')
    by_path = {c.path: c for c in changes}
    assert 'docs/한글-노트.md' in by_path
    assert by_path['run.sh'].new_mode == '100755'


async def test_proposals_security_single_claim_atomic_forward_and_retention(env, monkeypatch):
    """P1-4, P1-5, P2-5: 교차 프로젝트 차단 · spec_hash 묶음 · 단일 큐 실행 · 원자적 전달 재시도 · 활성 보관."""
    pid_a = env.project['project_id']
    repo_b = _init_repo(env.repo.parent / 'repo-b', {'README.md': '# B\n'})
    proj_b = projects.add_project(repo_b, name='Project B')
    pid_b = proj_b['project_id']

    _create_enabled('res-a', project_id=pid_a, mode='research')
    _create_enabled('build-a', project_id=pid_a, mode='build', trigger={'kind': 'on_event', 'timezone': 'UTC'})
    _create_enabled('build-b', project_id=pid_b, mode='build', trigger={'kind': 'on_event', 'timezone': 'UTC'})

    # 모델이 교차 프로젝트 target_routine_id(build-b) 를 출력해도 record_proposals 에서 벗겨진다
    created = proposals.record_proposals(
        'res-a',
        [{'title': 'Hidden target', 'summary': 'Short summary', 'spec': 'Full detailed spec body',
          'target_routine_id': 'build-b'}],
        run_id='r1', project_id=pid_a, now=FIXED,
    )
    assert created[0]['target_routine_id'] is None
    assert created[0]['spec_hash'] == proposals.spec_hash_of(created[0])

    # spec_hash · target_routine_id · target_project_id 누락 및 불일치 승인 거절
    with pytest.raises(ValueError, match='expected_spec_hash'):
        proposals.decide('res-a', created[0]['id'], decision='approve', now=FIXED)
    with pytest.raises(ValueError, match='specification changed'):
        proposals.decide(
            'res-a', created[0]['id'], decision='approve',
            expected_spec_hash='0000000000000000',
            expected_target_routine_id='res-a',
            expected_target_project_id=pid_a,
            now=FIXED,
        )
    with pytest.raises(ValueError, match='target project'):
        proposals.decide(
            'res-a', created[0]['id'], decision='approve', target_routine_id='build-a',
            expected_spec_hash=created[0]['spec_hash'],
            expected_target_routine_id='build-a',
            expected_target_project_id=pid_b,
            now=FIXED,
        )

    # 같은 프로젝트라도 non-build(res-a2) 로 전달 거절
    _create_enabled('res-a2', project_id=pid_a, mode='research')
    with pytest.raises(ValueError, match='build team routine'):
        proposals.decide(
            'res-a', created[0]['id'], decision='approve', target_routine_id='res-a2',
            expected_spec_hash=created[0]['spec_hash'],
            expected_target_routine_id='res-a2',
            expected_target_project_id=pid_a,
            now=FIXED,
        )

    # P1-A: 2단계(대상 A 쓰기) 성공 후 3단계(원본 forwarded 확정) 쓰기 실패 시:
    # 1) 원본은 forwarding 으로 대상 A에 고정되고 대상 B로 갈아탈 수 없으며
    # 2) 대상 A의 미확정 사본은 선점할 수 없고
    # 3) 대상 A로 재시도하면 중복 없이 확정되어 유일한 사본만 선점 가능해진다!
    real_write = proposals._write_locked
    source_writes = [0]

    def fail_third_phase(ident, rows):
        if ident == 'res-a':
            source_writes[0] += 1
            if source_writes[0] == 2:
                raise OSError('disk full on phase 3 commit')
        return real_write(ident, rows)

    monkeypatch.setattr(proposals, '_write_locked', fail_third_phase)
    with pytest.raises(OSError, match='phase 3'):
        proposals.decide(
            'res-a', created[0]['id'], decision='approve', target_routine_id='build-a',
            expected_spec_hash=created[0]['spec_hash'],
            expected_target_routine_id='build-a',
            expected_target_project_id=pid_a,
            now=FIXED,
        )
    assert proposals.list_proposals('res-a')[0]['status'] == 'forwarding'
    assert not proposals.has_approved_proposal('build-a', expected_project_id=pid_a)
    assert proposals.claim_next_approved('build-a', run_id='premature', expected_project_id=pid_a) is None

    # 다른 대상(build-b)으로 변경 시도 거절!
    monkeypatch.setattr(proposals, '_write_locked', real_write)
    with pytest.raises(ValueError, match="already forwarding to 'build-a'"):
        proposals.decide(
            'res-a', created[0]['id'], decision='approve', target_routine_id='build-b',
            expected_spec_hash=created[0]['spec_hash'],
            expected_target_routine_id='build-b',
            expected_target_project_id=pid_b,
            now=FIXED,
        )

    # 같은 대상(build-a)으로 재시도 성공: 원본은 forwarded, 대상 A에만 1건 approved
    # (2단계 직후 대상 루틴이 pid_b 로 옮겨졌다가 재승인되더라도 사본의 approved_project_id 가 함께 갱신되어 정합을 유지함을 검증한다)
    build_a_def = store.definition('build-a')
    build_a_def['project_id'] = pid_b
    atomic_io.write_json(store.path('definition', 'build-a'), build_a_def)
    decided, fwd = proposals.decide(
        'res-a', created[0]['id'], decision='approve', note='Updated retry note', target_routine_id='build-a',
        expected_spec_hash=created[0]['spec_hash'],
        expected_target_routine_id='build-a',
        expected_target_project_id=pid_b,
        now=FIXED,
    )
    assert decided['status'] == 'forwarded' and decided['approved_project_id'] == pid_b and decided['decision_note'] == 'Updated retry note'
    assert fwd is not None and fwd['status'] == 'approved' and fwd['approved_project_id'] == pid_b and fwd['decision_note'] == 'Updated retry note'
    assert len(proposals.list_proposals('build-a')) == 1
    assert proposals.claim_next_approved('res-a', run_id='wrong', expected_project_id=pid_a) is None

    # P1-1 (Round 3): 원본 큐에 다른 활성 항목이 200개를 넘어도 forwarded 확정 기록은 대상 사본 종료 전까지 보존된다
    src_rows = proposals._read_locked('res-a')
    for i in range(proposals.MAX_PROPOSALS + 5):
        src_rows.append({**created[0], 'id': f'prop_pend_{i:04d}', 'title': f'Pending {i}', 'status': 'pending', 'content_hash': f'p{i:04d}'})
    proposals._write_locked('res-a', src_rows)
    assert any(r['id'] == created[0]['id'] and r['status'] == 'forwarded' for r in proposals.list_proposals('res-a'))
    assert proposals.has_approved_proposal('build-a', expected_project_id=pid_b)
    # 이후 재동기화 검증을 위해 합성 pending 205건 중 1건만 남긴다
    proposals._write_locked('res-a', [r for r in proposals._read_locked('res-a') if r['id'] == created[0]['id']])

    # P1-B: 실행 시점에 루틴 프로젝트가 pid_a 로 되돌아가면 pid_b 용으로 승인된 제안을 선점할 수 없다!
    assert not proposals.has_approved_proposal('build-a', expected_project_id=pid_a)
    assert proposals.claim_next_approved('build-a', run_id='wrong-proj', expected_project_id=pid_a) is None

    # execution_run_id 불일치 및 비-running 상태 시 release_claim / complete_proposal 거부
    assert proposals.complete_proposal('build-a', fwd['id'], succeeded=True, expected_run_id='run-not-running', now=FIXED) is None
    claimed = proposals.claim_next_approved('build-a', run_id='run-live', expected_project_id=pid_b, now=FIXED)
    assert claimed is not None and claimed['id'] == fwd['id']
    assert proposals.release_claim('build-a', fwd['id'], run_id='run-stale', now=FIXED) is False
    assert proposals.complete_proposal('build-a', fwd['id'], succeeded=True, expected_run_id='run-stale', now=FIXED) is None
    assert proposals.complete_proposal('build-a', fwd['id'], succeeded=True, run_id=None, expected_run_id=None, now=FIXED) is None
    assert proposals.list_proposals('build-a')[0]['status'] == 'running'

    # P2 (Round 4 & 5): 대상 큐에 활성 항목이 200개를 넘어도 원본 동기화 완료 전까지는 종료 사본을 보존(source_sync_pending)하고,
    # recover_orphaned_running 이 원본을 completed 로 재동기화한 뒤에야 대상 사본의 표지를 해제한다
    dest_rows = proposals._read_locked('build-a')
    for i in range(proposals.MAX_PROPOSALS + 5):
        dest_rows.append({**fwd, 'id': f'prop_dest_pend_{i:04d}', 'title': f'Dest Pending {i}', 'status': 'pending', 'content_hash': f'dp{i:04d}'})
    proposals._write_locked('build-a', dest_rows)

    def fail_src_sync(ident, rows):
        if ident == 'res-a':
            raise OSError('source sync interrupted')
        return real_write(ident, rows)

    monkeypatch.setattr(proposals, '_write_locked', fail_src_sync)
    done = proposals.complete_proposal(
        'build-a', fwd['id'], succeeded=True, run_id='run-live', expected_run_id='run-live',
        pr_url='https://github.com/octo/demo/pull/77', branch='routine/build-a-77', now=FIXED,
    )
    assert done is not None and done['status'] == 'completed' and done.get('source_sync_pending') is True
    assert any(r['id'] == fwd['id'] and r.get('source_sync_pending') is True for r in proposals.list_proposals('build-a'))
    assert next(r for r in proposals.list_proposals('res-a') if r['id'] == created[0]['id'])['status'] == 'forwarded'

    monkeypatch.setattr(proposals, '_write_locked', real_write)
    # 일시적인 원본 읽기 실패 중에는 source_sync_pending 표지가 유지되어 종료 사본이 삭제되지 않는다
    real_read = proposals._read_locked
    monkeypatch.setattr(proposals, '_read_locked', lambda ident: (_ for _ in ()).throw(OSError('transient read err')) if ident == 'res-a' else real_read(ident))
    proposals.recover_orphaned_running('build-a', set(), now=FIXED)
    monkeypatch.setattr(proposals, '_read_locked', real_read)
    assert any(r['id'] == fwd['id'] and r.get('source_sync_pending') is True for r in proposals.list_proposals('build-a'))

    proposals.recover_orphaned_running('build-a', set(), now=FIXED)
    synced = next(r for r in proposals.list_proposals('res-a') if r['id'] == created[0]['id'])
    assert synced['status'] == 'completed' and synced['pr_url'] == 'https://github.com/octo/demo/pull/77'
    assert not any(r['id'] == fwd['id'] and r.get('source_sync_pending') is True for r in proposals.list_proposals('build-a'))

    # P3 (Round 5): 같은 프로젝트 · 같은 명세로 재승인하면서 메모와 승인 시각만 바꿔도 사본 메타데이터가 함께 갱신된다
    p_meta = proposals.record_proposals('res-a', [{'title': 'Meta sync', 'summary': 'Keep spec same'}], run_id='r2', project_id=pid_a, now=FIXED)[0]
    src_w2 = [0]

    def fail_p3_once(ident, rows):
        if ident == 'res-a':
            src_w2[0] += 1
            if src_w2[0] == 2:
                raise OSError('fail phase 3 once')
        return real_write(ident, rows)

    monkeypatch.setattr(proposals, '_write_locked', fail_p3_once)
    with pytest.raises(OSError, match='fail phase 3 once'):
        proposals.decide(
            'res-a', p_meta['id'], decision='approve', note='Initial note', target_routine_id='build-a',
            expected_spec_hash=p_meta['spec_hash'], expected_target_routine_id='build-a', expected_target_project_id=pid_b,
            now=FIXED,
        )
    monkeypatch.setattr(proposals, '_write_locked', real_write)
    later = FIXED + timedelta(minutes=5)
    dec_meta, fwd_meta = proposals.decide(
        'res-a', p_meta['id'], decision='approve', note='Revised note only', target_routine_id='build-a',
        expected_spec_hash=p_meta['spec_hash'], expected_target_routine_id='build-a', expected_target_project_id=pid_b,
        now=later,
    )
    assert dec_meta['decision_note'] == 'Revised note only' and dec_meta['decided_at'] == later.isoformat()
    assert fwd_meta is not None and fwd_meta['decision_note'] == 'Revised note only' and fwd_meta['decided_at'] == later.isoformat()

    # P2-5: 200개 상한 초과 시에도 pending/approved/running 활성 행은 절대 탈락하지 않는다
    active_p = proposals.record_proposals('build-b', [{'title': 'Keep active', 'summary': 'Must stay'}], run_id='r0', project_id=pid_b, now=FIXED)[0]
    rows = proposals._read_locked('build-b')
    for i in range(proposals.MAX_PROPOSALS + 25):
        rows.append({**active_p, 'id': f'prop_done_{i:04d}', 'title': f'Done {i}', 'status': 'completed', 'content_hash': f'h{i:04d}'})
    proposals._write_locked('build-b', rows)
    kept_ids = {r['id'] for r in proposals.list_proposals('build-b')}
    assert active_p['id'] in kept_ids
    assert len(kept_ids) == proposals.MAX_PROPOSALS


async def test_crash_recovery_non_export_build_and_orphaned_running(env, monkeypatch):
    """P1-6: worktree 검증 전 중단 복구 · 고아 running 제안 복구 · no_changes/commit_failed 빌드 실패 처리."""
    pid = env.project['project_id']
    projects.update_project(pid, {'autonomy': {'stage': 'N4', 'paused': False}})
    _create_enabled(
        'build-rec', project_id=pid, mode='build',
        trigger={'kind': 'on_event', 'timezone': 'UTC'},
        guards={'max_open_prs': 3, 'quota_reserve_pct': 0, 'scout': {'kind': 'none'}, 'create_draft_pr': False},
    )
    p1 = proposals.record_proposals('build-rec', [{'title': 'Task 1', 'summary': 'Do 1'}], run_id='r0', project_id=pid, now=FIXED)[0]
    proposals.decide(
        'build-rec', p1['id'], decision='approve',
        expected_spec_hash=p1['spec_hash'], expected_target_routine_id='build-rec', expected_target_project_id=pid, now=FIXED,
    )
    claimed = proposals.claim_next_approved('build-rec', run_id='run-crash', expected_project_id=pid, now=FIXED)
    assert claimed is not None

    # run 기록은 completed 이지만 active_worktree 를 검증하지 못한 채 서버가 종료된 상태를 만든다
    st = store.state('build-rec')
    st.update({
        'active': 'run-crash',
        'active_proposal_id': p1['id'],
        'active_worktree': {'worktree_id': 'wt_dead', 'branch': 'routine/build-rec-dead'},
    })
    store.write_state('build-rec', st)
    monkeypatch.setattr(scheduler.storage, 'get_run', lambda rid: {'run_id': rid, 'status': 'completed', 'final_output': 'done'} if rid == 'run-crash' else None)

    mgr = FakeManager(lambda call: {'run_id': call['run_id'], 'status': 'completed', 'final_output': 'no file changes'})
    sched = scheduler.Scheduler(mgr, now=lambda: FIXED)
    recovered = sched.recover(store.definition('build-rec'), FIXED)
    assert recovered is not None
    after = store.state('build-rec')
    assert after['last_result'] == 'failed'
    assert after['completion']['reason'] == 'unverified_recovery'
    assert after.get('successes', 0) == 0
    assert proposals.list_proposals('build-rec')[0]['status'] == 'failed'

    # P1-C: fire() 가 run.lock 을 쥐고 시작하는 동안 tick() 의 고아 복구는 정상 선점을 건드리지 않는다
    from backend import filelock
    p2 = proposals.record_proposals('build-rec', [{'title': 'Task 2', 'summary': 'Do 2'}], run_id='r0', project_id=pid, now=FIXED)[0]
    proposals.decide(
        'build-rec', p2['id'], decision='approve',
        expected_spec_hash=p2['spec_hash'], expected_target_routine_id='build-rec', expected_target_project_id=pid, now=FIXED,
    )
    proposals.claim_next_approved('build-rec', run_id='in-flight-start', expected_project_id=pid, now=FIXED)
    with filelock.exclusive(store.path('state', 'build-rec', 'run.lock'), timeout=0):
        assert sched.recover_orphaned_proposals(store.definition('build-rec'), FIXED) == []
    assert next(r for r in proposals.list_proposals('build-rec') if r['id'] == p2['id'])['status'] == 'running'

    # run.lock 이 풀린 진짜 크래시 상태에서는 tick() 이 approved 로 복구한다
    await sched.tick()
    assert next(r for r in proposals.list_proposals('build-rec') if r['id'] == p2['id'])['status'] == 'approved'

    # Build 실행이 파일을 하나도 바꾸지 않으면(no_changes) 제안과 실행 모두 failed 처리
    assert (await sched.fire('build-rec'))['status'] == 'running'
    await _drain(sched)
    assert store.state('build-rec')['last_result'] == 'failed'
    assert next(r for r in proposals.list_proposals('build-rec') if r['id'] == p2['id'])['status'] == 'failed'


async def test_p2_event_targeting_backpressure_recheck_and_account_quota(env, monkeypatch):
    """P2-1, P2-2, P2-3, P2-4: 정확한 proposal_id 선점 · stale 정의 재확인 · 닫힌 PR 해제 · 다중노드 Research 재개 · account.windows 쿼터."""
    pid = env.project['project_id']
    projects.update_project(pid, {'autonomy': {'stage': 'N4', 'paused': False}})
    _create_enabled(
        'build-exact', project_id=pid, mode='build',
        trigger={'kind': 'on_event', 'timezone': 'UTC'},
        guards={'max_open_prs': 1, 'quota_reserve_pct': 25, 'scout': {'kind': 'none'}, 'create_draft_pr': False},
    )
    _create_enabled('research-multi', project_id=pid, mode='research')

    # P2-3: 다중 노드 Research 는 chat_permission=UNVERIFIED 로 저장되어 chat_permissions.recheck 를 통과한다
    mgr = FakeManager(lambda call: {'run_id': call['run_id'], 'status': 'completed', 'final_output': 'brief'})
    sched = scheduler.Scheduler(mgr, now=lambda: FIXED)
    assert (await sched.fire('research-multi'))['status'] == 'running'
    await _drain(sched)
    launch = mgr.calls[-1]['launch']
    assert launch['chat_permission'] == chat_permissions.UNVERIFIED
    assert launch['network'] is False
    recheck_run = {'permission': 'research', 'chat_permission': launch['chat_permission']}
    assert chat_permissions.recheck(recheck_run, mgr.calls[-1]['structure'], launch['models']) == []

    # P2-1: 승인 제안 2개 중 이벤트가 지정한 두 번째 proposal_id 만 정확히 선점한다
    p1 = proposals.record_proposals('build-exact', [{'title': 'First', 'summary': 'One'}], run_id='r1', project_id=pid, now=FIXED)[0]
    p2 = proposals.record_proposals('build-exact', [{'title': 'Second', 'summary': 'Two'}], run_id='r2', project_id=pid, now=FIXED)[0]
    proposals.decide(
        'build-exact', p1['id'], decision='approve',
        expected_spec_hash=p1['spec_hash'], expected_target_routine_id='build-exact', expected_target_project_id=pid, now=FIXED,
    )
    proposals.decide(
        'build-exact', p2['id'], decision='approve',
        expected_spec_hash=p2['spec_hash'], expected_target_routine_id='build-exact', expected_target_project_id=pid, now=FIXED,
    )

    def write_handler(call):
        wt = Path(call['launch']['workspace'])
        (wt / 'src' / 'second.py').write_text('X = 2\n', encoding='utf-8')
        return {'run_id': call['run_id'], 'status': 'completed', 'final_output': 'done'}

    mgr.handler = write_handler
    d = await sched.dispatch_event(
        {'type': 'proposal_approved', 'project_id': pid, 'routine_id': 'build-exact', 'proposal_id': p2['id']},
        allow_internal=True,
    )
    assert len(d['fired']) == 1
    await _drain(sched)
    by_id = {r['id']: r for r in proposals.list_proposals('build-exact')}
    assert by_id[p2['id']]['status'] == 'completed'
    assert by_id[p1['id']]['status'] == 'approved'

    # fire() 가 run.lock 안에서 정의를 다시 읽어 이벤트 불일치 시 event_unmatched 로 건너뛴다
    res_unmatched = await sched.fire('research-multi', trigger_event={'type': 'ci_failed', 'project_id': pid})
    assert res_unmatched == {'status': 'skipped', 'reason': 'event_unmatched'}

    # P2-2: 원격 PR 이 닫혔으면(pr_state_fn -> False) 한도에서 해제되고, 하드 스톱 차단 브랜치는 PR 한도를 점유하지 않는다
    routine_def = store.definition('build-exact')
    proj = projects.get_project(pid)
    bp_state = {
        'open_prs': [{'branch': 'routine/build-exact-1', 'pr_url': 'https://github.com/octo/demo/pull/9', 'status': 'open'}],
        'hard_stop_branches': ['routine/build-exact-blocked'],
    }
    assert team_routines.check_backpressure(
        routine_def, bp_state, proj,
        list_worktrees_fn=lambda _: [{'worktree_id': 'wt_hs', 'branch': 'routine/build-exact-blocked'}],
        pr_state_fn=lambda url, repo: False,
    ) is None
    assert bp_state['open_prs'][0]['status'] == 'closed'

    # P2-4: Kimi account.windows 와 모델 범위(scope_model) 쿼터 유보선 검증
    kimi_models = [{'id': 'kimi-cli', 'provider': 'moonshot', 'interface': 'cli', 'command': 'kimi', 'available': True}]
    kimi_struct = {'graph': {'nodes': [{'id': 'n1', 'model': {'id': 'kimi-cli', 'submodel': 'k2'}}]}}
    assert team_routines.check_quota_reserve(
        kimi_struct, kimi_models, {'quota_reserve_pct': 25},
        snapshot_fn=lambda: {
            'providers': {'kimi': {'status': 'ok', 'windows': [], 'account': {'status': 'ok', 'windows': [
                {'percent': 85, 'scope_model': 'k2'},
            ]}}},
        },
        now=FIXED,
    ) == 'quota_reserved'
    # 다른 서브모델 창은 이 노드를 막지 않는다
    assert team_routines.check_quota_reserve(
        kimi_struct, kimi_models, {'quota_reserve_pct': 25},
        snapshot_fn=lambda: {
            'providers': {'kimi': {'status': 'ok', 'windows': [], 'account': {'status': 'ok', 'windows': [
                {'percent': 95, 'scope_model': 'other-model'},
            ]}}},
        },
        now=FIXED,
    ) is None
