"""Team Routine 의 24/7 안정성 시험 — 감시자 사망 복구 · 실행 기한 · 이벤트 재전달 · 수정 범위 · 게시 결말 · worktree 회수 · PR 후속 수정(D704 · D714)."""
from __future__ import annotations

import asyncio
import os
import shutil
import stat
import subprocess
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from _git_template import copy_repo_with_remote
from backend import atomic_io, filelock, projects, worktrees
from backend.automations import authoring, events as automation_events, pr_followup, proposals, scheduler, team_routines, store
from tests.engine.test_team_routines import FIXED, FakeManager, _create_enabled, _git, env  # noqa: F401 - env 는 fixture

MAINTAIN_GUARDS = {'max_open_prs': 3, 'quota_reserve_pct': 0, 'scout': {'kind': 'none'}, 'create_draft_pr': True}
PR_URL = 'https://github.com/octo/demo/pull/7'


async def _settle(sched):
    """틱이 띄운 배경 일(PR 추적 · 재전달)과 그것이 시작한 실행까지 모두 끝나기를 기다린다."""
    while sched.pending:
        await asyncio.gather(*tuple(sched.pending))


class Clock:
    """시험이 앞으로 돌리는 시계."""

    def __init__(self):
        self.at = FIXED

    def __call__(self):
        return self.at

    def advance(self, **delta):
        self.at = self.at + timedelta(**delta)


def _edit(call, rel, text):
    path = Path(call['launch']['workspace']) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def _completed(call, output='Done'):
    return {'run_id': call['run_id'], 'status': 'completed', 'final_output': output}


def _maintain(env, ident='keeper', **over):
    pid = env.project['project_id']
    projects.update_project(pid, {'autonomy': {'stage': 'N2', 'paused': False}})
    return _create_enabled(ident, project_id=pid, mode='maintain', guards={**MAINTAIN_GUARDS, **over.pop('guards', {})}, **over)


_DEMO_FILES = {
    'README.md': '# Demo\n',
    'src/app.py': 'def greet():\n    return "hi"\n',
    'backend/hard_stops.py': '# marker so hard_stops recognizes nabla-style protected files too\n',
}


def _rmtree_readonly(path: Path) -> None:
    def _clear(fn, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        fn(target)

    shutil.rmtree(path, onexc=_clear)


def _with_remote(env, tmp_path):
    """프로젝트 clone 에 로컬 bare 원격을 달고 `main` 을 올린다. 게시는 이 원격으로 실제 push 한다."""
    bare = tmp_path / 'remote.git'
    _rmtree_readonly(env.repo)
    copy_repo_with_remote(
        env.repo,
        bare,
        branch='main',
        files=_DEMO_FILES,
        message='Initial commit',
        author=('Test', 'test@example.test'),
    )
    projects.update_project(env.project['project_id'], {'default_branch': 'main'})
    return bare


def _publishing(monkeypatch, pr_url=PR_URL):
    """mock 환경에서도 push 를 실제로 하게 하고, GitHub 를 부르는 PR 열기만 흉내 낸다."""
    opened = []
    monkeypatch.setattr(team_routines, 'publish_remote_of', lambda project: 'origin')
    monkeypatch.setattr(team_routines, 'create_draft_pr',
                        lambda wt, project, branch, title, body: opened.append(branch) or pr_url)
    return opened


# ── 수정 범위(역할의 경계) ─────────────────────────────────────────────────────

@pytest.mark.parametrize('pattern,path,inside', [
    ('docs/**', 'docs/a.md', True),
    ('docs/**', 'docs/guide/deep/b.md', True),
    ('docs/**', 'docsx/a.md', False),
    ('docs/**', 'src/docs/a.md', False),
    ('tests/**/test_*.py', 'tests/test_a.py', True),
    ('tests/**/test_*.py', 'tests/engine/test_a.py', True),
    ('tests/**/test_*.py', 'tests/engine/helper.py', False),
    ('*.md', 'README.md', True),
    ('*.md', 'docs/README.md', False),
    ('**/*.md', 'docs/guide/x.md', True),
    ('src/app.py', 'src/app.py', True),
    ('src/app.py', 'src/app_py', False),
    ('src/?.py', 'src/a.py', True),
    ('src/?.py', 'src/ab.py', False),
    ('docs/**', 'DOCS/a.md', False),
])
def test_scope_patterns_match_repository_paths(pattern, path, inside):
    assert (team_routines.outside_scope([path], [pattern]) == []) is inside


def test_an_empty_scope_restricts_nothing():
    assert team_routines.outside_scope(['backend/main.py', 'x'], []) == []


@pytest.mark.parametrize('bad', ['/abs/path', '../up', 'a/../b', 'a//b', 'docs/', 'docs/**.md', 'a b', 'a\\b', '', 'x' * 201, 7])
def test_guards_refuse_unusable_scope_patterns(bad):
    with pytest.raises(ValueError, match='allowed_paths'):
        team_routines.validate_guards({'allowed_paths': [bad]})


def test_guards_bound_followups_and_pattern_count():
    assert team_routines.validate_guards({'max_followups': 0})['max_followups'] == 0
    with pytest.raises(ValueError, match='max_followups'):
        team_routines.validate_guards({'max_followups': 6})
    with pytest.raises(ValueError, match='at most 32'):
        team_routines.validate_guards({'allowed_paths': [f'd{i}/**' for i in range(33)]})
    assert team_routines.validate_guards({'allowed_paths': ['docs/**', 'docs/**']})['allowed_paths'] == ['docs/**']


def test_an_edit_that_omits_the_scope_keeps_it(env):
    saved = _maintain(env, guards={'allowed_paths': ['docs/**'], 'max_followups': 0})
    older_client = {key: value for key, value in authoring.editable(saved).items()}
    older_client['guards'] = {key: value for key, value in saved['guards'].items() if key not in team_routines.STICKY_GUARDS}
    clean, errors, _ = authoring.validate(older_client, now=FIXED, previous_trigger=saved['trigger'], previous_guards=saved['guards'])
    assert errors == []
    assert clean['guards']['allowed_paths'] == ['docs/**'] and clean['guards']['max_followups'] == 0

    explicit = {**older_client, 'guards': {**older_client['guards'], 'allowed_paths': []}}
    cleared, errors, _ = authoring.validate(explicit, now=FIXED, previous_trigger=saved['trigger'], previous_guards=saved['guards'])
    assert errors == [] and cleared['guards']['allowed_paths'] == []


async def test_changes_outside_the_scope_are_blocked_before_export(env, monkeypatch):
    _maintain(env, guards={'allowed_paths': ['docs/**']})
    published = []
    monkeypatch.setattr(team_routines, 'publish',
                        lambda *a, **k: published.append(a[3]) or {'outcome': 'pr_opened', 'pr_url': PR_URL})
    edits = iter([('src/app.py', 'def greet():\n    return "strayed"\n'), ('docs/notes.md', '# Notes\n')])

    def handler(call):
        assert 'docs/**' in call['query']
        _edit(call, *next(edits))
        return _completed(call)

    sched = scheduler.Scheduler(FakeManager(handler), now=lambda: FIXED)
    assert (await sched.fire('keeper'))['status'] == 'running'
    await _settle(sched)
    blocked = store.state('keeper')
    assert blocked['last_result'] == 'hard_stop_blocked' and published == []
    assert [r['code'] for r in blocked['last_worktree']['reasons']] == ['outside_scope']
    assert blocked['last_worktree']['reasons'][0]['path'] == 'src/app.py'
    escalation = proposals.list_proposals('keeper')[-1]
    assert escalation['kind'] == 'hard_stop' and 'allowed paths' in escalation['summary']
    # 막힌 checkout 은 사람이 볼 때까지 남는다
    assert worktrees.get_worktree(escalation['worktree_id'])['branch'] == escalation['branch']

    assert (await sched.fire('keeper'))['status'] == 'running'
    await _settle(sched)
    inside = store.state('keeper')
    assert inside['last_result'] == 'completed' and inside['last_worktree']['outcome'] == 'pr_opened'
    assert len(published) == 1


def test_a_node_with_its_own_worktree_cannot_join_a_write_routine(env):
    path = env.root / 'structures' / 'dev-team.json'
    team = store.read(path)
    team['graph']['nodes'][0]['workspace'] = {'mode': 'worktree'}
    atomic_io.write_json(path, team)
    problem = team_routines.team_problem('dev-team', mode='maintain')
    assert problem and 'its own worktree' in problem
    assert team_routines.team_problem('dev-team', mode='research') is None


# ── 감시자 사망 · 실행 기한 ────────────────────────────────────────────────────

async def test_a_dead_watcher_is_recovered_on_the_next_tick(env, monkeypatch):
    _maintain(env)

    def explode(*args, **kwargs):
        raise subprocess.TimeoutExpired('git', 30)

    monkeypatch.setattr(team_routines, 'finalize_worktree', explode)
    sched = scheduler.Scheduler(FakeManager(lambda call: _edit(call, 'src/app.py', 'x = 1\n') or _completed(call)), now=lambda: FIXED)
    fired = await sched.fire('keeper')
    await _settle(sched)
    stuck = store.state('keeper')
    assert stuck['active'] == fired['run_id'] and stuck['active_worktree']
    assert sched.watching == set()

    await sched.tick()
    await _settle(sched)
    after = store.state('keeper')
    assert after['active'] is None and 'active_worktree' not in after
    assert after['last_result'] == 'failed' and after['completion']['reason'] == 'unverified_recovery'
    assert after['failed_worktree']['run_id'] == fired['run_id']
    # 죽은 감시자가 쥐었던 임대가 풀려, 남은 checkout 을 버릴 수 있다
    team_routines.retire_failed_worktree(after, env.project)
    assert worktrees.list_worktrees(env.project['project_id']) == []
    with filelock.exclusive(store.path('state', 'keeper', 'run.lock'), timeout=0):
        pass


class StoppableManager(FakeManager):
    """끝나지 않는 run - `request_stop` 을 받아야(또는 그것도 무시하고) 끝난다."""

    def __init__(self, *, obeys_stop=True):
        super().__init__(lambda call: None)
        self.obeys_stop = obeys_stop
        self.stops = []

    def start(self, structure, query, mode, *, run_id=None, source=None, origin=None, **launch):
        done = asyncio.Event()
        handle = SimpleNamespace(run_id=run_id, done=done, result=None)

        def request_stop():
            self.stops.append(run_id)
            if self.obeys_stop:
                handle.result = {'run_id': run_id, 'status': 'stopped'}
                done.set()

        handle.runner = SimpleNamespace(request_stop=request_stop)
        self.handles[run_id] = handle
        self.calls.append({'run_id': run_id, 'launch': launch, 'query': query})
        return handle


async def test_a_team_run_past_its_runtime_limit_is_stopped(env):
    _create_enabled('slow-research', project_id=env.project['project_id'], mode='research',
                    limits={'daily_runs': 5, 'runtime_seconds': 1, 'max_calls': 2})
    mgr = StoppableManager()
    sched = scheduler.Scheduler(mgr, now=lambda: FIXED)
    fired = await sched.fire('slow-research')
    await _settle(sched)
    state = store.state('slow-research')
    assert mgr.stops == [fired['run_id']]
    assert state['active'] is None and state['last_result'] == 'failed'
    assert state['completion']['reason'] == 'runtime_exceeded'
    assert state['consecutive_failures'] == 1
    with filelock.exclusive(store.path('state', 'slow-research', 'run.lock'), timeout=0):
        pass


async def test_a_run_that_ignores_the_stop_is_not_exported(env, monkeypatch):
    _maintain(env, limits={'daily_runs': 5, 'runtime_seconds': 1, 'max_calls': 2})
    monkeypatch.setattr(team_routines, 'STOP_GRACE_SECONDS', 0.05)
    finalized = []
    monkeypatch.setattr(team_routines, 'finalize_worktree', lambda *a, **k: finalized.append(1) or {'outcome': 'pr_opened'})
    sched = scheduler.Scheduler(StoppableManager(obeys_stop=False), now=lambda: FIXED)
    fired = await sched.fire('keeper')
    await _settle(sched)
    state = store.state('keeper')
    assert finalized == []
    assert state['active'] is None and state['completion']['reason'] == 'runtime_exceeded'
    assert state['last_worktree']['outcome'] == 'runtime_exceeded'
    # 아직 쓰고 있을 수 있는 checkout 이다. 버릴 자리에 넣지 않고 임대도 놓지 않는다 - 다음 회차도 다른 run 도 건드리지 못한다
    assert 'failed_worktree' not in state
    with pytest.raises(worktrees.WorktreeError):
        worktrees.acquire(state['last_worktree']['worktree_id'], 'another-run')
    assert fired['run_id'] not in sched.watching


# ── 제안 반환 · 이벤트 재전달 ──────────────────────────────────────────────────

def _approved_build(env, ident='builder'):
    pid = env.project['project_id']
    projects.update_project(pid, {'autonomy': {'stage': 'N4', 'paused': False}})
    _create_enabled(ident, project_id=pid, mode='build', trigger={'kind': 'on_event', 'timezone': 'UTC'},
                    guards={**MAINTAIN_GUARDS, 'create_draft_pr': False})
    row = proposals.record_proposals(ident, [{'title': 'Task', 'summary': 'Do it'}], run_id='r0', project_id=pid, now=FIXED)[0]
    proposals.decide(ident, row['id'], decision='approve', expected_spec_hash=row['spec_hash'],
                     expected_target_routine_id=ident, expected_target_project_id=pid, now=FIXED)
    return pid, row['id']


def _status(ident, proposal_id):
    return next(row for row in proposals.list_proposals(ident) if row['id'] == proposal_id)['status']


async def test_a_claim_whose_run_never_started_returns_to_approved_and_runs_again(env, monkeypatch):
    pid, proposal_id = _approved_build(env)
    proposals.claim_next_approved('builder', run_id='aaaaaaaaaaaa', expected_project_id=pid, now=FIXED)
    state = store.state('builder')
    state.update({'active': 'aaaaaaaaaaaa', 'active_proposal_id': proposal_id})
    store.write_state('builder', state)
    monkeypatch.setattr(scheduler.storage, 'get_run', lambda rid: None)

    clock = Clock()
    mgr = FakeManager(lambda call: _edit(call, 'src/app.py', 'y = 2\n') or _completed(call))
    sched = scheduler.Scheduler(mgr, now=clock)
    await sched.tick()
    await _settle(sched)
    assert _status('builder', proposal_id) == 'approved'
    assert mgr.calls == []

    clock.advance(minutes=2)
    await sched.tick()
    await _settle(sched)
    assert len(mgr.calls) == 1 and _status('builder', proposal_id) == 'completed'
    assert automation_events.pending('builder', clock() + timedelta(hours=1)) == []


async def test_an_approval_that_meets_a_busy_routine_is_kept_and_delivered_later(env):
    pid, proposal_id = _approved_build(env)
    clock = Clock()
    mgr = FakeManager(lambda call: _edit(call, 'src/app.py', 'z = 3\n') or _completed(call))
    sched = scheduler.Scheduler(mgr, now=clock)
    event = {'type': 'proposal_approved', 'routine_id': 'builder', 'proposal_id': proposal_id, 'project_id': pid}

    with filelock.exclusive(store.path('state', 'builder', 'run.lock'), timeout=0):
        answer = await sched.dispatch_event(event, allow_internal=True)
    assert answer['skipped'] == [{'routine_id': 'builder', 'reason': 'overlap'}] and answer['queued'] == ['builder']
    assert mgr.calls == [] and _status('builder', proposal_id) == 'approved'

    await sched.tick()                      # 아직 다시 보낼 차례가 아니다
    await _settle(sched)
    assert mgr.calls == []
    clock.advance(minutes=2)
    await sched.tick()
    await _settle(sched)
    assert len(mgr.calls) == 1 and _status('builder', proposal_id) == 'completed'


async def test_a_person_s_event_is_answered_but_not_kept(env):
    _create_enabled('watcher', project_id=env.project['project_id'], mode='research',
                    trigger={'kind': 'on_event', 'timezone': 'UTC'}, events={'types': ['custom'], 'cooldown_seconds': 0})
    sched = scheduler.Scheduler(FakeManager(_completed), now=lambda: FIXED)
    event = {'type': 'custom', 'project_id': env.project['project_id'], 'dedupe_key': 'once'}
    with filelock.exclusive(store.path('state', 'watcher', 'run.lock'), timeout=0):
        answer = await sched.dispatch_event(event, allow_internal=False)
    assert answer['skipped'] == [{'routine_id': 'watcher', 'reason': 'overlap'}] and answer['queued'] == []
    assert automation_events.pending('watcher', FIXED + timedelta(hours=1)) == []


def test_the_event_inbox_backs_off_expires_and_ignores_duplicates(env):
    _create_enabled('watcher', mode='research', trigger={'kind': 'on_event', 'timezone': 'UTC'},
                    events={'types': ['custom'], 'cooldown_seconds': 0})
    event = {'type': 'custom', 'dedupe_key': 'k1'}
    assert automation_events.enqueue('watcher', event, FIXED) is True
    assert automation_events.enqueue('watcher', event, FIXED) is False
    assert automation_events.pending('watcher', FIXED) == []
    due = automation_events.pending('watcher', FIXED + timedelta(minutes=1))
    assert [row['key'] for row in due] == ['key:k1']

    automation_events.settle('watcher', 'key:k1', retry=True, now=FIXED + timedelta(minutes=1))
    assert automation_events.pending('watcher', FIXED + timedelta(minutes=2)) == []
    assert len(automation_events.pending('watcher', FIXED + timedelta(minutes=4))) == 1
    assert automation_events.pending('watcher', FIXED + timedelta(hours=25)) == []
    assert store.read(store.path('state', 'watcher', 'inbox.json')) == []


# ── 기준 커밋 · 게시 결말 · worktree 회수 ─────────────────────────────────────

def _advance_remote(tmp_path, bare, rel='upstream.txt'):
    other = tmp_path / 'other-clone'
    if not other.exists():
        subprocess.run(['git', 'clone', str(bare), str(other)], check=True, capture_output=True, timeout=60)
    (other / rel).write_text('upstream\n', encoding='utf-8', newline='\n')
    _git(other, 'add', '-A')
    _git(other, 'commit', '-m', 'Upstream change')
    _git(other, 'push', 'origin', 'main')
    return _git(other, 'rev-parse', 'HEAD')


async def test_runs_start_from_the_remote_tip_not_the_stale_local_branch(env, tmp_path, monkeypatch):
    bare = _with_remote(env, tmp_path)
    _maintain(env, guards={'scout': {'kind': 'git_changed'}})
    stale = _git(env.repo, 'rev-parse', 'main')
    tip = _advance_remote(tmp_path, bare)
    assert tip != stale
    # 사람은 다른 가지에 서 있다 - clone 의 HEAD 는 기본 브랜치의 끝이 아니다
    _git(env.repo, 'checkout', '-b', 'topic/elsewhere')

    assert team_routines.target_sha_of(projects.get_project(env.project['project_id'])) == tip
    bases = []
    monkeypatch.setattr(team_routines, 'publish', lambda *a, **k: {'outcome': 'branch_ready', 'pr_url': None})

    def handler(call):
        bases.append(_git(Path(call['launch']['workspace']), 'rev-parse', 'HEAD'))
        return _completed(call)

    sched = scheduler.Scheduler(FakeManager(handler), now=lambda: FIXED)
    assert (await sched.fire('keeper', scheduled=False, force=False))['status'] == 'running'
    await _settle(sched)
    assert bases == [tip]
    assert store.state('keeper')['cursor']['last_head_sha'] == tip

    # 원격이 그대로면 Scout 가 다음 예약 회차를 건너뛰고, 원격이 움직이면 다시 돈다
    state = store.state('keeper')
    should_run, why, seen = team_routines.run_scout(store.definition('keeper'), state, projects.get_project(env.project['project_id']))
    assert (should_run, why, seen) == (False, 'scout_unchanged', tip)
    newer = _advance_remote(tmp_path, bare, 'second.txt')
    assert team_routines.run_scout(store.definition('keeper'), state, projects.get_project(env.project['project_id'])) == (True, None, newer)


def test_the_pr_base_is_a_branch_name_not_a_tracking_ref():
    assert team_routines.default_branch_name({'default_branch': 'origin/dev'}) == 'dev'
    assert team_routines.default_branch_name({'default_branch': 'refs/heads/dev'}) == 'dev'
    assert team_routines.default_branch_name({'default_branch': 'upstream/dev', 'remote': 'upstream'}) == 'dev'
    assert team_routines.default_branch_name({'default_branch': '-x'}) is None
    assert team_routines.default_branch_name({}) is None


def test_only_the_push_carries_the_gh_credential_helper(env, monkeypatch):
    seen = []

    def record(argv, **kwargs):
        seen.append(list(argv))
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    monkeypatch.setattr(team_routines, 'run_sync', record)
    assert team_routines._push_commit(env.repo, 'origin', 'routine/keeper-x', 'a' * 40) is True
    team_routines._git_readonly(env.repo, 'rev-parse', 'HEAD')
    push, other = seen
    assert push[-4:] == ['push', '--no-verify', 'origin', 'a' * 40 + ':refs/heads/routine/keeper-x']
    helpers = [push[i + 1] for i, arg in enumerate(push[:-1]) if arg == '-c' and push[i + 1].startswith('credential.helper=')]
    assert helpers == ['credential.helper=', 'credential.helper=!gh auth git-credential']
    assert not any('credential' in arg for arg in other)
    assert '--force' not in push and '-f' not in push and not any(arg.startswith('+') for arg in push)


async def test_a_published_run_is_pushed_tracked_and_its_checkout_reaped(env, tmp_path, monkeypatch):
    bare = _with_remote(env, tmp_path)
    _maintain(env)
    opened = _publishing(monkeypatch)
    leases = []

    def handler(call):
        wt_id = store.state('keeper')['active_worktree']['worktree_id']
        with pytest.raises(worktrees.WorktreeError):
            worktrees.acquire(wt_id, 'another-run')         # 실행 중인 checkout 은 다른 run 이 잡지 못한다
        leases.append(wt_id)
        _edit(call, 'src/app.py', 'def greet():\n    return "hello"\n')
        return _completed(call)

    sched = scheduler.Scheduler(FakeManager(handler), now=lambda: FIXED)
    assert (await sched.fire('keeper'))['status'] == 'running'
    await _settle(sched)
    state = store.state('keeper')
    item = state['open_prs'][0]
    assert state['last_worktree']['outcome'] == 'pr_opened' and state['last_worktree']['removed'] is True
    assert item['pr_url'] == PR_URL and item['pushed'] is True and item['reaped'] is True and item['followups'] == 0
    assert opened == [item['branch']] and len(leases) == 1
    assert _git(bare, 'rev-parse', f"refs/heads/{item['branch']}") == item['commit']
    # 원격에 올라간 결과의 로컬 checkout 과 가지는 남지 않는다 - 프로젝트의 worktree 상한을 먹지 않는다
    assert worktrees.list_worktrees(env.project['project_id']) == []
    assert _git(env.repo, 'branch', '--list', item['branch']) == ''
    # 거둔 checkout 은 "사람이 지웠다" 가 아니다: 원격을 못 읽어도 이 PR 은 상한을 계속 차지한다
    assert team_routines.check_backpressure({**store.definition('keeper'), 'guards': {**MAINTAIN_GUARDS, 'max_open_prs': 1}},
                                             state, env.project) == 'backpressure_pr_cap'


async def test_a_push_without_a_pull_request_stays_pending_and_is_opened_later(env, tmp_path, monkeypatch):
    _with_remote(env, tmp_path)
    _maintain(env)
    monkeypatch.setattr(team_routines, 'publish_remote_of', lambda project: 'origin')
    attempts = []
    monkeypatch.setattr(team_routines, 'create_draft_pr',
                        lambda wt, project, branch, title, body: attempts.append(branch) or (PR_URL if len(attempts) > 1 else None))
    monkeypatch.setattr(pr_followup, 'find_pr', lambda branch, repo: None)
    monkeypatch.setattr(pr_followup, 'read_pr', lambda url, repo: {
        'number': 7, 'state': 'open', 'draft': True, 'head': store.state('keeper')['open_prs'][0]['commit'],
        'review': 'none', 'checks': 'pending', 'failing': []})
    clock = Clock()
    sched = scheduler.Scheduler(FakeManager(lambda call: _edit(call, 'src/app.py', 'v = 1\n') or _completed(call)), now=clock)
    await sched.fire('keeper')
    await _settle(sched)
    state = store.state('keeper')
    assert state['last_result'] == 'completed' and state['last_worktree']['outcome'] == 'pr_pending'
    assert state['open_prs'][0]['pr_url'] is None and state['open_prs'][0]['pushed'] is True

    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    item = store.state('keeper')['open_prs'][0]
    assert item['pr_url'] == PR_URL and 'pr_attempts' not in item and item['checks'] == 'pending'
    assert len(attempts) == 2


async def test_a_failed_push_is_a_failure_that_moves_nothing(env, tmp_path, monkeypatch):
    _with_remote(env, tmp_path)
    _maintain(env, guards={'max_open_prs': 1})
    monkeypatch.setattr(team_routines, 'publish_remote_of', lambda project: 'origin')
    monkeypatch.setattr(team_routines, '_push_commit', lambda wt, remote, branch, sha: False)
    sched = scheduler.Scheduler(FakeManager(lambda call: _edit(call, 'src/app.py', 'w = 1\n') or _completed(call)), now=lambda: FIXED)
    first = await sched.fire('keeper')
    await _settle(sched)
    state = store.state('keeper')
    assert state['last_result'] == 'failed' and state['completion']['reason'] == 'push_failed'
    assert state.get('open_prs') in (None, [])
    # 올라간 것이 없으니 로컬 가지도 옮기지 않는다. checkout 은 실행이 남긴 그대로이고 다음 회차가 버린다
    kept = worktrees.list_worktrees(env.project['project_id'])
    assert len(kept) == 1 and state['failed_worktree']['run_id'] == first['run_id']
    assert _git(Path(kept[0]['path']), 'rev-parse', 'HEAD') == _git(env.repo, 'rev-parse', 'origin/main')
    assert (Path(kept[0]['path']) / 'src' / 'app.py').read_text(encoding='utf-8') == 'w = 1\n'
    # 잠깐의 게시 장애가 PR 상한을 차지하지 않는다
    assert team_routines.check_backpressure(store.definition('keeper'), state, env.project) is None

    await sched.fire('keeper', force=True)
    await _settle(sched)
    assert [row['worktree_id'] for row in worktrees.list_worktrees(env.project['project_id'])] != [kept[0]['worktree_id']]


async def test_a_failed_run_s_checkout_lasts_until_the_next_run_starts(env):
    _maintain(env)
    outcomes = iter(['failed', 'failed', 'completed'])
    seen_at_start = []

    def handler(call):
        seen_at_start.append(len(worktrees.list_worktrees(env.project['project_id'])))
        status = next(outcomes)
        if status == 'failed':
            _edit(call, 'src/app.py', f"partial = '{call['run_id']}'\n")
        return {'run_id': call['run_id'], 'status': status, 'final_output': 'x'}

    sched = scheduler.Scheduler(FakeManager(handler), now=lambda: FIXED)
    pid = env.project['project_id']
    first = await sched.fire('keeper', force=True)
    await _settle(sched)
    assert store.state('keeper')['failed_worktree']['run_id'] == first['run_id']
    assert len(worktrees.list_worktrees(pid)) == 1

    second = await sched.fire('keeper', force=True)
    await _settle(sched)
    state = store.state('keeper')
    assert state['failed_worktree']['run_id'] == second['run_id']
    assert [row['branch'] for row in worktrees.list_worktrees(pid)] == [state['failed_worktree']['branch']]
    # 남겨 둔 실패 checkout 은 리뷰를 기다리는 PR 이 아니다
    assert team_routines.check_backpressure({**store.definition('keeper'), 'guards': {**MAINTAIN_GUARDS, 'max_open_prs': 1}},
                                             state, env.project) is None

    await sched.fire('keeper', force=True)
    await _settle(sched)
    assert 'failed_worktree' not in store.state('keeper') and worktrees.list_worktrees(pid) == []
    # 앞 회차의 것은 새 checkout 을 만들기 전에 버린다 - worktree 상한이 하나인 프로젝트도 다음 회차가 선다
    assert seen_at_start == [1, 1, 1]


async def test_a_failed_checkout_someone_edited_is_not_discarded(env):
    _maintain(env)
    outcomes = iter(['failed', 'completed'])

    def handler(call):
        if next(outcomes) == 'failed':
            _edit(call, 'src/app.py', 'partial = 1\n')
            return {'run_id': call['run_id'], 'status': 'failed', 'final_output': 'x'}
        return _completed(call)

    sched = scheduler.Scheduler(FakeManager(handler), now=lambda: FIXED)
    await sched.fire('keeper', force=True)
    await _settle(sched)
    kept = worktrees.list_worktrees(env.project['project_id'])[0]
    notes = Path(kept['path']) / 'debug-notes.txt'
    notes.write_text('what I found while looking at the failure\n', encoding='utf-8')

    await sched.fire('keeper', force=True)
    await _settle(sched)
    assert notes.read_text(encoding='utf-8').startswith('what I found')
    assert [row['worktree_id'] for row in worktrees.list_worktrees(env.project['project_id'])] == [kept['worktree_id']]
    assert 'failed_worktree' not in store.state('keeper')


async def test_a_start_that_fails_before_the_run_leaves_no_leased_checkout(env, monkeypatch):
    _maintain(env)
    real_write = store.write_state
    monkeypatch.setattr(store, 'write_state', lambda ident, data: (_ for _ in ()).throw(OSError('disk'))
                        if data.get('active') else real_write(ident, data))
    mgr = FakeManager(_completed)
    sched = scheduler.Scheduler(mgr, now=lambda: FIXED)
    with pytest.raises(OSError):
        await sched.fire('keeper', force=True)
    assert mgr.calls == [] and worktrees.list_worktrees(env.project['project_id']) == []
    with filelock.exclusive(store.path('state', 'keeper', 'run.lock'), timeout=0):
        pass


async def test_an_export_that_finished_before_its_record_is_tracked_on_recovery(env, tmp_path, monkeypatch):
    bare = _with_remote(env, tmp_path)
    _maintain(env)
    _publishing(monkeypatch)

    async def cannot_write(ident, data):
        raise OSError('disk')

    monkeypatch.setattr(scheduler.Scheduler, '_write_final', staticmethod(cannot_write))
    sched = scheduler.Scheduler(FakeManager(lambda call: _edit(call, 'src/app.py', 'pushed = 1\n') or _completed(call)), now=lambda: FIXED)
    fired = await sched.fire('keeper')
    await _settle(sched)
    stuck = store.state('keeper')
    assert stuck['active'] == fired['run_id'] and stuck.get('open_prs') in (None, [])
    pushed = stuck['active_worktree']['verified_commit']
    assert _git(bare, 'rev-parse', f"refs/heads/{stuck['active_worktree']['branch']}") == pushed

    await sched.tick()
    await _settle(sched)
    after = store.state('keeper')
    item = after['open_prs'][0]
    assert after['active'] is None and after['last_result'] == 'failed' and after['last_worktree']['recovered_export'] is True
    # 같은 틱의 PR 추적이 다시 찾은 가지의 PR 주소까지 채운다
    assert (item['commit'], item['pushed'], item['pr_url'], item['reaped']) == (pushed, True, PR_URL, True)
    assert 'failed_worktree' not in after
    # 다시 찾은 PR 은 상한을 차지한다
    assert team_routines.check_backpressure({**store.definition('keeper'), 'guards': {**MAINTAIN_GUARDS, 'max_open_prs': 1}},
                                             after, env.project) == 'backpressure_pr_cap'


# ── PR 추적과 후속 수정 ────────────────────────────────────────────────────────

def _reading(head, *, checks='failing', review='none', state='open'):
    return {'number': 7, 'state': state, 'draft': True, 'head': head, 'review': review, 'checks': checks,
            'failing': ['pytest (windows)'] if checks == 'failing' else []}


async def test_a_failing_pull_request_is_fixed_on_its_own_branch_up_to_the_cap(env, tmp_path, monkeypatch):
    bare = _with_remote(env, tmp_path)
    _maintain(env, guards={'max_followups': 1}, events={'types': ['ci_failed', 'pr_review'], 'cooldown_seconds': 0})
    _publishing(monkeypatch)
    readings = {}
    monkeypatch.setattr(pr_followup, 'read_pr', lambda url, repo: readings.get('now'))
    edits = iter(['first = 1\n', 'first = 2\n', 'first = 3\n'])
    queries = []

    def handler(call):
        queries.append(call['query'])
        _edit(call, 'src/app.py', next(edits))
        return _completed(call)

    clock = Clock()
    sched = scheduler.Scheduler(FakeManager(handler), now=clock)
    await sched.fire('keeper')
    await _settle(sched)
    opened = store.state('keeper')['open_prs'][0]
    first_commit, branch = opened['commit'], opened['branch']

    # CI 가 그 커밋에서 실패했다 -> 같은 가지에 고침을 얹는다
    readings['now'] = _reading(first_commit)
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    state = store.state('keeper')
    item = state['open_prs'][0]
    assert len(state['open_prs']) == 1 and state['last_worktree']['outcome'] == 'pr_updated'
    assert item['followups'] == 1 and item['commit'] != first_commit and item['checks'] == 'pending'
    assert _git(bare, 'rev-parse', f'refs/heads/{branch}') == item['commit']
    assert _git(bare, 'rev-parse', f"{item['commit']}^") == first_commit
    assert PR_URL in queries[1] and 'pytest (windows)' in queries[1]
    assert worktrees.list_worktrees(env.project['project_id']) == []

    # 고친 커밋도 실패한다 -> 상한(1)을 넘는 후속 수정은 하지 않는다
    readings['now'] = _reading(item['commit'])
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    after = store.state('keeper')
    assert len(queries) == 2 and after['open_prs'][0]['commit'] == item['commit']
    assert after['completion']['reason'] == 'followup_cap'
    assert automation_events.pending('keeper', clock() + timedelta(hours=1)) == []


async def test_a_branch_a_person_pushed_to_is_left_alone_and_a_merged_one_frees_the_cap(env, tmp_path, monkeypatch):
    _with_remote(env, tmp_path)
    _maintain(env, guards={'max_open_prs': 1}, events={'types': ['ci_failed'], 'cooldown_seconds': 0})
    _publishing(monkeypatch)
    readings = {}
    monkeypatch.setattr(pr_followup, 'read_pr', lambda url, repo: readings.get('now'))
    calls = []
    clock = Clock()
    sched = scheduler.Scheduler(FakeManager(lambda call: calls.append(1) or _edit(call, 'src/app.py', f'n = {len(calls)}\n') or _completed(call)),
                                now=clock)
    await sched.fire('keeper')
    await _settle(sched)

    readings['now'] = _reading('b' * 40)            # 사람이 그 가지에 커밋을 올렸다
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    item = store.state('keeper')['open_prs'][0]
    assert item['head_moved'] is True and item['checks'] == 'failing' and len(calls) == 1
    assert await sched.fire('keeper', force=True) == {'status': 'skipped', 'reason': 'backpressure_pr_cap'}

    readings['now'] = _reading('b' * 40, checks='passing', state='merged')
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    assert store.state('keeper')['open_prs'][0]['status'] == 'merged'
    assert (await sched.fire('keeper', force=True))['status'] == 'running'
    await _settle(sched)
    assert len(calls) == 2


async def test_a_follow_up_is_not_pushed_when_the_pull_request_changed_meanwhile(env, tmp_path, monkeypatch):
    bare = _with_remote(env, tmp_path)
    _maintain(env, events={'types': ['ci_failed'], 'cooldown_seconds': 0})
    _publishing(monkeypatch)
    readings = {}
    monkeypatch.setattr(pr_followup, 'read_pr', lambda url, repo: readings.get('now'))

    def handler(call):
        if PR_URL in call['query']:
            # 실행이 도는 사이 사람이 그 PR 을 닫고 가지를 지웠다
            readings['now'] = _reading(first_commit, state='closed')
        _edit(call, 'src/app.py', f"edit = '{call['run_id']}'\n")
        return _completed(call)

    clock = Clock()
    sched = scheduler.Scheduler(FakeManager(handler), now=clock)
    await sched.fire('keeper')
    await _settle(sched)
    opened = store.state('keeper')['open_prs'][0]
    first_commit, branch = opened['commit'], opened['branch']

    readings['now'] = _reading(first_commit)
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    state = store.state('keeper')
    assert state['last_worktree']['outcome'] == 'pr_head_moved' and state['last_result'] == 'failed'
    assert _git(bare, 'rev-parse', f'refs/heads/{branch}') == first_commit
    assert state['open_prs'][0]['commit'] == first_commit and state['open_prs'][0]['followups'] == 1


def test_a_follow_up_needs_the_same_head_and_in_build_mode_an_approved_proposal(env):
    routine = _maintain(env, events={'types': ['ci_failed'], 'cooldown_seconds': 0})
    item = {'branch': 'routine/keeper-x', 'pr_url': PR_URL, 'commit': 'a' * 40, 'status': 'open', 'followups': 0}
    state = {'open_prs': [item]}
    event = {'type': 'ci_failed', 'ref': PR_URL, 'head': 'a' * 40}

    assert team_routines.followup_target(routine, state, event) == (item, None)
    # 옛 head 의 실패가 늦게 닿았다 - 그 사이 올라간 새 커밋을 다시 고치지 않는다
    assert team_routines.followup_target(routine, state, {**event, 'head': 'b' * 40}) == (None, 'pr_head_changed')
    # Maintain 이던 때 연 PR 을 Build 로 바꾼 뒤에는 승인된 제안 없이 잇지 않는다
    build = {**routine, 'mode': 'build'}
    assert team_routines.followup_target(build, state, event) == (None, 'followup_unapproved')
    assert team_routines.followup_target(build, {'open_prs': [{**item, 'proposal_id': 'prop_1'}]}, event)[1] is None
    # 이 루틴의 PR 이 아닌 이벤트는 보통 실행으로 간다
    assert team_routines.followup_target(routine, state, {**event, 'ref': PR_URL + '0'}) == (None, None)


async def test_a_failure_seen_while_off_or_unsubscribed_is_delivered_once_the_routine_wants_it(env, tmp_path, monkeypatch):
    _with_remote(env, tmp_path)
    _maintain(env)                                   # ci_failed 를 구독하지 않는다
    _publishing(monkeypatch)
    readings = {}
    monkeypatch.setattr(pr_followup, 'read_pr', lambda url, repo: readings.get('now'))
    calls = []
    clock = Clock()
    sched = scheduler.Scheduler(FakeManager(lambda call: calls.append(call['query']) or _edit(call, 'src/app.py', f'n = {len(calls)}\n')
                                            or _completed(call)), now=clock)
    await sched.fire('keeper')
    await _settle(sched)
    commit = store.state('keeper')['open_prs'][0]['commit']

    readings['now'] = _reading(commit)
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    item = store.state('keeper')['open_prs'][0]
    assert item['checks'] == 'failing' and 'notified' not in item and len(calls) == 1

    definition = store.definition('keeper')
    definition['events'] = {'types': ['ci_failed'], 'cooldown_seconds': 0}
    atomic_io.write_json(store.path('definition', 'keeper'), definition)
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    assert len(calls) == 2 and PR_URL in calls[1]
    assert store.state('keeper')['last_worktree']['outcome'] == 'pr_updated'


async def test_pull_request_reads_do_not_hold_up_the_schedule(env, monkeypatch):
    _create_enabled('watcher', project_id=env.project['project_id'], mode='research')
    release = asyncio.Event()
    started = []

    async def slow_follow(row, now):
        started.append(row['id'])
        await release.wait()

    sched = scheduler.Scheduler(FakeManager(_completed), now=lambda: FIXED)
    monkeypatch.setattr(sched, 'follow_prs', slow_follow)
    await asyncio.wait_for(sched.tick(), timeout=5)        # 느린 PR 읽기를 기다리지 않고 돌아온다
    await asyncio.sleep(0)
    await asyncio.wait_for(sched.tick(), timeout=5)
    await asyncio.sleep(0)
    assert started == ['watcher']                          # 앞의 것이 도는 동안 또 띄우지 않는다
    release.set()
    await _settle(sched)


async def test_a_branch_whose_pull_request_never_opens_stops_holding_the_cap(env, tmp_path, monkeypatch):
    _with_remote(env, tmp_path)
    _maintain(env, guards={'max_open_prs': 1})
    monkeypatch.setattr(team_routines, 'publish_remote_of', lambda project: 'origin')
    attempts = []
    monkeypatch.setattr(team_routines, 'create_draft_pr', lambda *a: attempts.append(1) and None)
    monkeypatch.setattr(pr_followup, 'find_pr', lambda branch, repo: None)
    clock = Clock()
    sched = scheduler.Scheduler(FakeManager(lambda call: _edit(call, 'src/app.py', 'v = 1\n') or _completed(call)), now=clock)
    await sched.fire('keeper')
    await _settle(sched)
    assert store.state('keeper')['last_worktree']['outcome'] == 'pr_pending' and len(attempts) == 1

    for _ in range(scheduler.PR_OPEN_QUICK_ATTEMPTS):
        clock.advance(minutes=6)
        await sched.tick()
        await _settle(sched)
    quick = len(attempts)
    clock.advance(minutes=6)
    await sched.tick()
    await _settle(sched)
    assert len(attempts) == quick                          # 빠른 재시도를 다 쓴 뒤로는 한 시간에 한 번이다
    assert await sched.fire('keeper', force=True) == {'status': 'skipped', 'reason': 'backpressure_pr_cap'}

    for _ in range(scheduler.PR_OPEN_MAX_ATTEMPTS):
        clock.advance(hours=1, minutes=1)
        await sched.tick()
        await _settle(sched)
    assert store.state('keeper')['open_prs'][0]['status'] == 'abandoned'
    assert (await sched.fire('keeper', force=True))['status'] == 'running'
    await _settle(sched)


def test_boundary_fields_survive_null_and_count_after_deduplication(env):
    saved = _maintain(env, guards={'allowed_paths': ['docs/**'], 'max_followups': 0})
    edit = authoring.editable(saved)
    edit['guards'] = {**saved['guards'], 'allowed_paths': None, 'max_followups': None}
    clean, errors, _ = authoring.validate(edit, now=FIXED, previous_trigger=saved['trigger'], previous_guards=saved['guards'])
    assert errors == [] and clean['guards']['allowed_paths'] == ['docs/**'] and clean['guards']['max_followups'] == 0

    many = [f'd{i}/**' for i in range(32)]
    assert team_routines.validate_guards({'allowed_paths': [*many, 'd0/**']})['allowed_paths'] == many


def test_repeated_double_stars_match_like_one():
    deep = '/'.join(['**'] * 12) + '/x.md'
    assert team_routines.outside_scope(['a/b/c/x.md', 'x.md'], [deep]) == []
    assert team_routines.outside_scope(['a/' * 40 + 'y.md'], [deep]) == ['a/' * 40 + 'y.md']
