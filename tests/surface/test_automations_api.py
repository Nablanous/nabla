"""인벤토리 라우트·인증·출처 보호. OS 소스는 공용 봉인으로 막힌다."""
import pytest
from starlette.testclient import TestClient

from backend import api_auth, automation_sources
from backend.main import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('NABLA_ROOT', str(tmp_path))
    app = create_app()
    with TestClient(app) as client:
        yield client


def test_inventory_routes_and_kind_validation(client):
    data = client.get('/api/automations?kind=routine').json()
    assert set(data) >= {'items', 'sources', 'as_of'}
    assert client.get('/api/automations?kind=invalid').status_code == 422
    assert client.get('/api/automations?kind=workflow').status_code == 200
    assert client.post('/api/automations/refresh').status_code == 200
    assert client.post('/api/automations/scan-stopped-distributions').json()['scanned_stopped_distributions'] is True


def test_inventory_rejects_foreign_origin_writes(client):
    for route in ('refresh', 'scan-stopped-distributions'):
        assert client.post('/api/automations/' + route, headers={'Origin': 'https://foreign.invalid'}).status_code == 403


@pytest.mark.no_api_auth
def test_all_inventory_routes_require_authentication(client):
    assert client.get('/api/automations').status_code == 401
    for route in ('refresh', 'scan-stopped-distributions'):
        assert client.post('/api/automations/' + route).status_code == 401


def test_kind_owner_and_system_filters_are_independent(client, monkeypatch):
    inventory = client.app.state.automation_inventory
    def build(**kwargs):
        return {'as_of': '2026-01-01T00:00:00Z', 'sources': [], 'items': [
            {**automation_sources.row('nabla', 'one', name='One'), 'owner': automation_sources.owner('first')},
            {**automation_sources.row('nabla', 'two', name='Two', kind='workflow'), 'owner': automation_sources.owner('team', kind='team')},
            automation_sources.row('nabla', 'system', name='System', system=True)]}
    monkeypatch.setattr(inventory, 'build', build)
    assert len(client.get('/api/automations').json()['items']) == 2
    assert len(client.get('/api/automations?show_system=true').json()['items']) == 3
    assert client.get('/api/automations?kind=workflow&owner=team').json()['items'][0]['name'] == 'Two'
