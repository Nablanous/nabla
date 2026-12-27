"""Team Routine HTTP API 계약 시험 — 작성 · 프로젝트 필터 · 제안 승인(브라우저 세션 강제) · 이벤트 디스패치(D704)."""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, projects
from backend.automations import proposals, store
from backend.main import create_app

NOW = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path / 'nabla'))
    monkeypatch.setenv('NABLA_MOCK', '1')
    root = tmp_path / 'nabla'
    atomic_io.write_json(root / 'registry' / 'models.json', [
        {'id': 'claude-cli', 'provider': 'anthropic', 'interface': 'cli', 'command': 'claude', 'available': True},
    ])
    atomic_io.write_json(root / 'registry' / 'roster' / 'lead.json', {
        'id': 'lead', 'name': 'Lead', 'runtime': 'cli', 'engine': {'model_id': 'claude-cli'}, 'surface': 'headless',
    })
    atomic_io.write_json(root / 'structures' / 'ops-team.json', {
        'meta': {'id': 'ops-team', 'name': 'Ops Team', 'status': 'testing'},
        'graph': {
            'nodes': [{'id': 'lead', 'kind': 'agent', 'agent_ref': 'lead', 'role_prompt': 'Investigate.', 'transport': 'headless'}],
            'edges': [],
            'final_output': 'lead',
        },
        'policy': {'max_total_calls': 8},
    })
    gitconfig = tmp_path / 'gitconfig'
    gitconfig.write_text('', encoding='utf-8')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(gitconfig))
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('GIT_TERMINAL_PROMPT', '0')
    repo = tmp_path / 'repo'
    repo.mkdir()
    for args in (
        ['init', '--initial-branch', 'main'],
        ['-c', 'user.name=Test', '-c', 'user.email=test@example.test', '-c', 'commit.gpgsign=false', 'commit', '--allow-empty', '-m', 'init'],
    ):
        subprocess.run(['git', '-C', str(repo), '-c', 'core.fsmonitor=false', '-c', 'init.templateDir=', *args],
                       check=True, capture_output=True, text=True, timeout=30)
    proj = projects.add_project(repo, name='API Project')
    tc = TestClient(create_app())
    tc.project = proj  # type: ignore[attr-defined]
    return tc


def _login(client: TestClient) -> None:
    assert client.post('/api/auth/login', json={'token': os.environ['NABLA_API_TOKEN']}).status_code == 200
    client.headers.pop('authorization', None)


def test_team_routine_crud_project_filter_and_proposals_session_gate(client):
    pid = client.project['project_id']
    body = {
        'id': 'nightly-ops',
        'name': 'Nightly ops',
        'description': 'Audit project health.',
        'owner': {'team_id': 'ops-team'},
        'mode': 'research',
        'project_id': pid,
        'trigger': {'kind': 'schedule', 'cron': '0 4 * * *', 'timezone': 'UTC'},
        'task': {'template': 'Review logs and submit proposals.'},
        'events': {'types': ['ci_failed'], 'cooldown_seconds': 60},
        'guards': {'max_open_prs': 2, 'quota_reserve_pct': 20, 'scout': {'kind': 'none'}},
    }

    # Creating requires browser session (bearer token rejected)
    assert client.post('/api/automations/routines', json=body).status_code == 403
    _login(client)

    created = client.post('/api/automations/routines', json=body)
    assert created.status_code == 201, created.text
    doc = created.json()
    assert doc['runner'] == 'team' and doc['mode'] == 'research' and doc['project_id'] == pid and doc['enabled'] is False

    # GET with project_id filter returns matching routine only
    assert [r['id'] for r in client.get(f'/api/automations/routines?project_id={pid}').json()['routines']] == ['nightly-ops']
    assert client.get('/api/automations/routines?project_id=0000000000000000').json()['routines'] == []

    # Record a pending proposal, verify list + pending_proposals count
    created_props = proposals.record_proposals(
        'nightly-ops', [{'title': 'Cache index', 'summary': 'Speed up reads.', 'scope': 'small'}],
        run_id='run_demo', project_id=pid, now=NOW,
    )
    prop_id = created_props[0]['id']
    rows = client.get(f'/api/automations/routines?project_id={pid}').json()['routines']
    assert rows[0]['pending_proposals'] == 1

    listed = client.get('/api/automations/routines/nightly-ops/proposals')
    assert listed.status_code == 200
    item = listed.json()['proposals'][0]
    assert item['id'] == prop_id
    assert item['spec_hash']
    assert item['effective_target_routine_id'] == 'nightly-ops'
    assert item['target_project_name'] == 'API Project'

    # Nobody builds an approved proposal without a build routine: the screen then starts it in Chat, in this project
    assert listed.json()['builders'] == []
    project = listed.json()['project']
    assert (project['id'], project['name']) == (pid, 'API Project') and Path(project['folder']).is_dir()
    atomic_io.write_json(store.path('definition', 'feature-builder'),
                         {**store.definition('nightly-ops'), 'id': 'feature-builder', 'name': 'Feature builder', 'mode': 'build'})
    assert client.get('/api/automations/routines/nightly-ops/proposals').json()['builders'] == [
        {'id': 'feature-builder', 'name': 'Feature builder', 'project_id': pid, 'project_name': 'API Project'}]
    store.path('definition', 'feature-builder').unlink()

    # Proposal approval requires browser session (not bare bearer token!)
    bare = TestClient(client.app)
    assert bare.post(
        f'/api/automations/routines/nightly-ops/proposals/{prop_id}/decide',
        json={'decision': 'approve'},
    ).status_code == 403

    # Omitting required binding fields or mismatching spec/target/project is rejected with 409
    assert client.post(
        f'/api/automations/routines/nightly-ops/proposals/{prop_id}/decide',
        json={'decision': 'approve'},
    ).status_code == 409
    assert client.post(
        f'/api/automations/routines/nightly-ops/proposals/{prop_id}/decide',
        json={
            'decision': 'approve',
            'expected_spec_hash': 'deadbeef00000000',
            'expected_target_routine_id': 'nightly-ops',
            'expected_target_project_id': pid,
        },
    ).status_code == 409
    assert client.post(
        f'/api/automations/routines/nightly-ops/proposals/{prop_id}/decide',
        json={
            'decision': 'approve',
            'expected_spec_hash': item['spec_hash'],
            'expected_target_routine_id': 'other-routine',
            'expected_target_project_id': pid,
        },
    ).status_code == 409
    assert client.post(
        f'/api/automations/routines/nightly-ops/proposals/{prop_id}/decide',
        json={
            'decision': 'approve',
            'expected_spec_hash': item['spec_hash'],
            'expected_target_routine_id': 'nightly-ops',
            'expected_target_project_id': '0000000000000000',
        },
    ).status_code == 409

    # Approve via browser session with matching spec_hash, target routine, and target project
    decided = client.post(
        f'/api/automations/routines/nightly-ops/proposals/{prop_id}/decide',
        json={
            'decision': 'approve',
            'note': 'Ship it',
            'expected_spec_hash': item['spec_hash'],
            'expected_target_routine_id': 'nightly-ops',
            'expected_target_project_id': pid,
            'auto_run': False,
        },
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()['proposal']['status'] == 'approved'
    assert decided.json()['proposal']['decision_note'] == 'Ship it'

    # Second decision on already-decided proposal -> 409 Conflict
    again = client.post(
        f'/api/automations/routines/nightly-ops/proposals/{prop_id}/decide',
        json={'decision': 'reject'},
    )
    assert again.status_code == 409

    # Delete disabled routine cleans up proposals.json too
    deleted = client.delete('/api/automations/routines/nightly-ops')
    assert deleted.status_code == 200 and deleted.json()['deleted'] is True
    assert not store.path('state', 'nightly-ops', 'proposals.json').exists()


def test_events_endpoint_validates_and_dispatches(client):
    pid = client.project['project_id']
    _login(client)
    body = {
        'id': 'ci-watch',
        'name': 'CI watch',
        'owner': {'team_id': 'ops-team'},
        'mode': 'research',
        'project_id': pid,
        'trigger': {'kind': 'on_event', 'timezone': 'UTC'},
        'events': {'types': ['ci_failed'], 'cooldown_seconds': 60},
        'task': {'template': 'Diagnose CI failure.'},
    }
    assert client.post('/api/automations/routines', json=body).status_code == 201

    # Invalid event type and internal-only proposal_approved -> 422
    assert client.post('/api/automations/events', json={'type': 'not_real'}).status_code == 422
    assert client.post('/api/automations/events', json={'type': 'proposal_approved', 'project_id': pid}).status_code == 422

    # While disabled -> matched is empty
    r0 = client.post('/api/automations/events', json={'type': 'ci_failed', 'project_id': pid})
    assert r0.status_code == 200 and r0.json()['matched'] == []

    # Enable and dispatch -> matched!
    assert client.put('/api/automations/routines/ci-watch/enabled', json={'enabled': True}).status_code == 200
    r1 = client.post('/api/automations/events', json={'type': 'ci_failed', 'project_id': pid, 'dedupe_key': 'gh-1'})
    assert r1.status_code == 200 and r1.json()['matched'] == ['ci-watch']
