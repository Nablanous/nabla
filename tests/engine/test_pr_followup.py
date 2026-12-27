"""팀 루틴의 PR 조회와 후속 이벤트를 가짜 GitHub CLI로 검증한다."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from backend.automations import pr_followup

URL = 'https://github.com/example/sample.repo/pull/42'
BRANCH = 'routine/example-build'
HEAD = 'a' * 40
NEW_HEAD = 'b' * 40
NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def _check(conclusion='', status='COMPLETED', name='build'):
    return {'__typename': 'CheckRun', 'name': name, 'status': status, 'conclusion': conclusion}


def _context(state, context='preview'):
    return {'__typename': 'StatusContext', 'context': context, 'state': state}


@pytest.mark.parametrize(('rollup', 'expected'), [
    ([_context('PENDING'), _check('FAILURE')], ('failing', ['build'])),
    ([_check('TIMED_OUT')], ('failing', ['build'])),
    ([_check('ACTION_REQUIRED')], ('failing', ['build'])),
    ([_check('STARTUP_FAILURE')], ('failing', ['build'])),
    ([_context('FAILURE'), _context('ERROR', 'deploy')], ('failing', ['preview', 'deploy'])),
    ([_context('SUCCESS'), _check(status='IN_PROGRESS')], ('pending', [])),
    ([_check('SUCCESS'), _context('PENDING')], ('pending', [])),
    ([_context('EXPECTED')], ('pending', [])),
    ([_check('NEUTRAL')], ('passing', [])),
    ([_check('SKIPPED')], ('passing', [])),
    ([_context('SUCCESS')], ('passing', [])),
    ([_check('CANCELLED'), _check('STALE', name='lint')], ('none', [])),
    ([_check('FAILURE'), _check('CANCELLED')], ('none', [])),
    ([_check('CANCELLED', name='lint'), _check('SUCCESS')], ('passing', [])),
    ([_check('FAILURE'), _check('SUCCESS')], ('passing', [])),
    ([_context('SUCCESS'), _context('ERROR')], ('failing', ['preview'])),
    ([_check('FAILURE'), _context('SUCCESS', 'build')], ('failing', ['build'])),
    ([{**_check('FAILURE', name='lint'), 'workflowName': 'ci'}, {**_check('SUCCESS', name='lint'), 'workflowName': 'docs'}],
     ('failing', ['lint'])),
    ([{**_check('SUCCESS'), 'completedAt': '2026-12-01T11:00:00Z'}, {**_check('FAILURE'), 'completedAt': '2026-12-01T10:00:00Z'}],
     ('passing', [])),
    ([{**_check('SUCCESS'), 'completedAt': '2026-12-01T10:00:00Z'}, {**_check('FAILURE'), 'completedAt': '2026-12-01T11:00:00Z'}],
     ('failing', ['build'])),
    ([], ('none', [])),
    ({'status': 'COMPLETED'}, ('none', [])),
    ([None, 'failure', {}, _check('UNKNOWN'), _context('UNKNOWN')], ('none', [])),
])
def test_summarize_checks(rollup, expected):
    assert pr_followup.summarize_checks(rollup) == expected


def test_failure_names_are_unique_and_bounded():
    prefix = 'x' * 120
    checks = [_check('FAILURE', name=f'{prefix}{i}') for i in range(12)]
    checks += [_check('FAILURE', name=f'check-{i}') for i in range(12)]
    assert pr_followup.summarize_checks(checks) == ('failing', [prefix, *(f'check-{i}' for i in range(9))])


@pytest.fixture
def fake_gh(monkeypatch):
    monkeypatch.delenv('NABLA_MOCK', raising=False)
    calls = []

    def install(stdout='', returncode=0, error=None):
        def run(args, **kwargs):
            calls.append((args, kwargs))
            if error is not None:
                raise error
            return subprocess.CompletedProcess(args, returncode, stdout=stdout)

        monkeypatch.setattr(pr_followup, 'run_sync', run)
        return calls

    return install


def test_github_reads_are_disabled_in_mock_mode(monkeypatch, fake_gh):
    calls = fake_gh()
    monkeypatch.setenv('NABLA_MOCK', '1')
    assert pr_followup.read_pr(URL, None) is None
    assert pr_followup.find_pr(BRANCH, None) is None
    assert not calls


@pytest.mark.parametrize('url', [
    'http://github.com/example/repo/pull/1', 'https://github.com.evil.test/example/repo/pull/1',
    'https://github.com/example/repo/issues/1', 'https://github.com/example/../pull/1',
    f'{URL}?tab=checks', f'{URL}\n', '--help', '',
])
def test_read_pr_rejects_bad_urls(fake_gh, url):
    calls = fake_gh()
    assert pr_followup.read_pr(url, None) is None
    assert not calls


@pytest.mark.parametrize(('stdout', 'returncode'), [
    ('{"number": 42, "state": "OPEN"}', 1), ('invalid json', 0), ('[]', 0),
    ('{"number": 42, "state": "UNKNOWN"}', 0), ('{"number": true, "state": "OPEN"}', 0),
])
def test_read_pr_treats_failed_or_unknown_responses_as_unreadable(fake_gh, stdout, returncode):
    calls = fake_gh(stdout, returncode)
    assert pr_followup.read_pr(URL, None) is None
    assert len(calls) == 1


@pytest.mark.parametrize('error', [OSError(), ValueError(), subprocess.TimeoutExpired('gh', 15)])
def test_github_cli_exceptions_return_none(fake_gh, error):
    fake_gh(error=error)
    assert pr_followup.read_pr(URL, None) is None
    assert pr_followup.find_pr(BRANCH, None) is None


def test_read_pr_uses_read_only_command_and_normalizes_response(fake_gh, monkeypatch, tmp_path):
    monkeypatch.setattr(pr_followup, 'clean_env', lambda: {'TEST_MARKER': '1'})
    calls = fake_gh(json.dumps({
        'number': 42, 'state': 'OPEN', 'isDraft': True, 'headRefOid': HEAD.upper(),
        'reviewDecision': 'CHANGES_REQUESTED', 'statusCheckRollup': [_check('FAILURE')],
    }))
    assert pr_followup.read_pr(URL, tmp_path) == {
        'number': 42, 'state': 'open', 'draft': True, 'head': HEAD,
        'review': 'changes_requested', 'checks': 'failing', 'failing': ['build'],
    }
    assert calls == [(
        ['gh', 'pr', 'view', URL, '--json', 'number,state,isDraft,headRefOid,reviewDecision,statusCheckRollup'],
        {'timeout': 15, 'env': {'TEST_MARKER': '1', 'GIT_TERMINAL_PROMPT': '0'}, 'cwd': tmp_path},
    )]


@pytest.mark.parametrize(('state', 'review', 'expected_review'), [
    ('MERGED', 'APPROVED', 'approved'), ('CLOSED', 'REVIEW_REQUIRED', 'review_required'),
    ('OPEN', 'UNKNOWN', 'none'),
])
def test_read_pr_handles_terminal_states_and_missing_metadata(fake_gh, tmp_path, state, review, expected_review):
    calls = fake_gh(json.dumps({'number': 42, 'state': state, 'reviewDecision': review, 'headRefOid': 'z' * 40}))
    assert pr_followup.read_pr(URL, tmp_path / 'missing') == {
        'number': 42, 'state': state.lower(), 'draft': False, 'head': None,
        'review': expected_review, 'checks': 'none', 'failing': [],
    }
    assert calls[0][1]['cwd'] is None


@pytest.mark.parametrize('branch', ['--help', 'main', 'routine/', 'routine/Upper', 'routine/a/b', 'routine/a\n',
                                   'routine/' + 'a' * 65])
def test_find_pr_rejects_invalid_branch(fake_gh, branch):
    calls = fake_gh()
    assert pr_followup.find_pr(branch, None) is None
    assert not calls


def test_find_pr_can_find_a_merged_pr(fake_gh, tmp_path):
    calls = fake_gh(json.dumps([{'url': URL, 'state': 'MERGED'}]))
    assert pr_followup.find_pr(BRANCH, tmp_path) == URL
    assert calls[0][0] == ['gh', 'pr', 'list', '--head', BRANCH, '--state', 'all', '--json', 'url,state', '--limit', '1']
    assert calls[0][1]['cwd'] == tmp_path


@pytest.mark.parametrize(('stdout', 'returncode'), [
    ('[]', 0), ('{"url": "unexpected"}', 0), ('[{"url": "https://example.org"}]', 0),
    ('invalid json', 0), ('[]', 1),
])
def test_find_pr_treats_missing_or_unreadable_pr_as_unknown(fake_gh, stdout, returncode):
    fake_gh(stdout, returncode)
    assert pr_followup.find_pr(BRANCH, None) is None


@pytest.mark.parametrize(('last', 'expected'), [
    (None, True), ('invalid time', True), ('2026-12-01T11:55:00', True),
    ('2026-12-01T20:55:00+09:00', True), ('2026-12-01T11:55:01Z', False), ('2026-12-01T12:05:00Z', False),
])
def test_due_requires_an_open_pr_and_respects_poll_interval(last, expected):
    state = {'open_prs': [{'status': 'closed'}, {'status': 'merged'}], 'pr_followup_at': last}
    assert not pr_followup.due(state, NOW)
    state['open_prs'].append({'branch': BRANCH})
    assert pr_followup.due(state, NOW) is expected


def test_targets_are_bounded_and_return_independent_oldest_first_copies():
    checked = [{'branch': f'routine/{i}', 'checked_at': (NOW + timedelta(minutes=i)).isoformat()}
               for i in reversed(range(12))]
    never_checked = {'branch': BRANCH, 'notified': ['ci:existing']}
    invalid_time = {'branch': 'routine/invalid', 'checked_at': 'invalid'}
    state = {'open_prs': [*checked, {'status': 'closed'}, never_checked, invalid_time, {'status': 'merged'}, None]}

    targets = pr_followup.targets(state)

    assert len(targets) == 10
    assert targets == [never_checked, invalid_time, *checked[::-1][:8]]
    targets[0]['notified'].append('review:existing')
    assert never_checked['notified'] == ['ci:existing']
    assert state['open_prs'][:12] == checked


def _reading(**overrides):
    return {
        'number': 42, 'state': 'open', 'draft': True, 'head': HEAD,
        'review': 'none', 'checks': 'failing', 'failing': ['build', 'lint'], **overrides,
    }


def _item(**overrides):
    return {'branch': BRANCH, 'pr_url': URL, 'commit': HEAD, **overrides}


def test_reconcile_records_terminal_states_and_excludes_them_from_later_polls():
    merged = _item(branch='routine/merged')
    closed = _item(branch='routine/closed')
    state = {'open_prs': [merged, closed]}

    assert pr_followup.reconcile(state, {
        'routine/merged': _reading(state='merged', review='changes_requested'),
        'routine/closed': _reading(state='closed'),
    }, NOW) == (True, [])
    assert merged == {
        **_item(branch='routine/merged'), 'status': 'merged', 'checks': 'failing', 'failing': ['build', 'lint'],
        'review': 'changes_requested', 'head': HEAD, 'head_moved': False, 'checked_at': NOW.isoformat(),
        'tried_at': NOW.isoformat(),
    }
    assert closed['status'] == 'closed'
    assert pr_followup.targets(state) == []
    assert not pr_followup.due(state, NOW + timedelta(days=1))
    assert pr_followup.reconcile(state, {'routine/closed': _reading()}, NOW) == (False, [])
    assert closed['status'] == 'closed'


def test_reconcile_emits_ci_and_review_only_once_for_each_pushed_head():
    item = _item()
    state = {'open_prs': [item]}
    reading = _reading(review='changes_requested')
    readings = {BRANCH: reading}

    changed, events = pr_followup.reconcile(state, readings, NOW)

    assert changed
    assert events == [
        {'type': 'ci_failed', 'dedupe_key': f'pr-42-{HEAD[:12]}-ci', 'title': f'CI failed on {URL}',
         'summary': 'build, lint', 'ref': URL, 'branch': BRANCH, 'head': HEAD},
        {'type': 'pr_review', 'dedupe_key': f'pr-42-{HEAD[:12]}-review', 'title': f'Changes requested on {URL}',
         'summary': 'A reviewer requested changes.', 'ref': URL, 'branch': BRANCH, 'head': HEAD},
    ]
    assert pr_followup.reconcile(state, readings, NOW) == (False, [])
    assert pr_followup.reconcile(state, readings, NOW + timedelta(minutes=5)) == (True, [])
    assert item['notified'] == [f'ci:{HEAD[:12]}', f'review:{HEAD[:12]}']

    item['commit'] = NEW_HEAD
    changed, events = pr_followup.reconcile(state, {BRANCH: {**reading, 'head': NEW_HEAD}}, NOW)
    assert changed
    assert [event['dedupe_key'] for event in events] == [f'pr-42-{NEW_HEAD[:12]}-ci', f'pr-42-{NEW_HEAD[:12]}-review']


@pytest.mark.parametrize('head', [NEW_HEAD, None])
def test_reconcile_suppresses_events_for_a_different_or_unknown_head(head):
    item = _item()
    state = {'open_prs': [item]}

    assert pr_followup.reconcile(state, {BRANCH: _reading(head=head, review='changes_requested')}, NOW) == (True, [])
    assert item['head'] == head
    assert item['head_moved'] is True
    assert 'notified' not in item


def test_reconcile_caps_notification_history_and_ci_summary():
    history = [f'ci:{i:012x}' for i in range(20)]
    item = _item(notified=history)
    reading = _reading(failing=[str(i) * 120 for i in range(10)])

    _, events = pr_followup.reconcile({'open_prs': [item]}, {BRANCH: reading}, NOW)

    assert item['notified'] == [*history[1:], f'ci:{HEAD[:12]}']
    assert events[0]['summary'] == ', '.join(reading['failing'])[:1000]


def test_reconcile_updates_poll_time_even_if_every_pr_is_unreadable():
    unreadable = _item(checked_at='2026-12-01T11:00:00Z', checks='passing')
    unpolled = _item(branch='routine/unpolled', pr_url=None)
    state = {'open_prs': [unreadable, unpolled]}
    original = [dict(unreadable), dict(unpolled)]

    assert pr_followup.reconcile(state, {BRANCH: None}, NOW.astimezone(timezone(timedelta(hours=9)))) == (False, [])
    # 읽지 못한 항목은 내용이 그대로이고 시도한 시각만 남는다. 묻지 않은 항목은 건드리지 않는다
    original[0]['tried_at'] = NOW.isoformat()
    assert state == {'open_prs': original, 'pr_followup_at': NOW.isoformat()}


def test_unreadable_prs_do_not_starve_the_ones_behind_them():
    state = {'open_prs': [_item(branch=f'routine/pr-{index:02d}') for index in range(pr_followup.MAX_READS + 2)]}
    first = [item['branch'] for item in pr_followup.targets(state)]
    pr_followup.reconcile(state, {branch: None for branch in first}, NOW)

    second = [item['branch'] for item in pr_followup.targets(state)]
    assert second[:2] == ['routine/pr-10', 'routine/pr-11'] and len(second) == pr_followup.MAX_READS


def test_reconcile_keeps_a_failure_for_later_when_its_event_is_not_wanted_now():
    item = _item()
    state = {'open_prs': [item]}
    readings = {BRANCH: _reading(review='changes_requested')}

    assert pr_followup.reconcile(state, readings, NOW, emit=frozenset())[1] == []
    assert item['checks'] == 'failing' and 'notified' not in item
    only_ci = pr_followup.reconcile(state, readings, NOW, emit=frozenset({'ci_failed'}))[1]
    assert [event['type'] for event in only_ci] == ['ci_failed'] and item['notified'] == [f'ci:{HEAD[:12]}']
    later = pr_followup.reconcile(state, readings, NOW)[1]
    assert [event['type'] for event in later] == ['pr_review']
