"""webhook Routine 의 사람 쪽 문(D824) — 주소, 서명 비밀, 받은 요청. 비밀의 저장소는 진짜이고 릴레이에는 붙지 않는다.

지키는 것: 주소와 받은 요청은 브라우저 세션에만 보인다 · 서명 비밀은 정의에도 답에도 없다 · 새 주소를 만들면 비밀이 따라가고, 쓰지 않게 되면 지워진다.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from _chat_engine_world import world
from backend.automations import store, webhook
from backend.automations.scheduler import Scheduler
from backend.connect_hooks import HookRequest
from backend.connect_store import ConnectStore
from backend.main import create_app
from conftest import TEST_API_TOKEN, _human_headers

pytestmark = pytest.mark.no_api_auth

LOCAL = {'base_url': 'http://127.0.0.1:8100', 'client': ('127.0.0.1', 50000)}
KEY = b'k' * 32
SIGNATURE = {'header': 'x-hub-signature-256', 'encoding': 'hex', 'prefix': 'sha256='}
ROUTINE = {'id': 'triage', 'name': 'Triage', 'owner': {'agent_id': 'claude'}, 'task': {'template': 'Triage {{body.title}}'}, 'chat': {'permission': 'ask'}}
URL = '/api/automations/routines/triage'


@pytest.fixture
def client(tmp_path, monkeypatch):
    world(tmp_path, monkeypatch)
    monkeypatch.setattr(Scheduler, 'nudge', lambda self: None)                  # 받은 요청은 기다리게 둔다 - 회차가 시작되면 그 사이의 고치기는 409 이다
    with TestClient(create_app(), **LOCAL) as client:
        client.headers.update(_human_headers(client.app.state.api_auth))
        client.reach = {'state': 'ready', 'relay_url': 'https://connect.example.com', 'device_id': 'dev_a'}
        client.vault = ConnectStore(tmp_path / 'connect')
        client.app.state.connect_manager = SimpleNamespace(store=client.vault, hook_key=lambda: KEY, hook_reach=lambda: client.reach)
        yield client


def body(**trigger):
    return {**ROUTINE, 'trigger': {'kind': 'webhook', 'timezone': 'UTC', **trigger}}


def send(client, url, payload, secret=None):
    """릴레이가 건넨 것처럼 — 주소의 끝이 토큰이다."""
    raw = json.dumps(payload).encode()
    headers = {'x-hub-signature-256': 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()} if secret else {}
    request = HookRequest(token=url.rsplit('/', 1)[-1], method='POST', query='', headers=headers, body=raw, received_at=0.0)
    return asyncio.run(webhook.Door(client.app, client.vault).deliver(request, KEY))


def test_the_secret_follows_the_address_and_never_comes_back_out(client):
    refused = client.post('/api/automations/routines', json=body(signature=SIGNATURE))
    assert refused.status_code == 422 and refused.json()['detail'] == 'Enter the signing secret of the service that sends the webhook'
    assert store.definition('triage') == {}
    made = client.post('/api/automations/routines', json=body(signature={**SIGNATURE, 'secret': 'open sesame'}))
    assert made.status_code == 201, made.text
    assert client.put(URL + '/enabled', json={'enabled': True}).status_code == 200

    view = client.get(URL + '/webhook').json()
    assert (view['state'], view['has_secret'], view['requests']) == ('ready', True, [])
    assert view['url'].startswith('https://connect.example.com/v1/devices/dev_a/hooks/nhk_')
    assert send(client, view['url'], {'title': 'Login fails'}, 'open sesame') == 'accepted'
    assert send(client, view['url'], {'title': 'Login fails'}, 'guess') == 'signature'

    # 고칠 때 비밀은 비워 두면 그대로다. 새 주소에는 앞의 비밀이 따라간다
    assert client.put(URL, json=body(signature=SIGNATURE, filters=[{'path': 'body.title', 'op': 'exists'}])).status_code == 200
    renewed = client.post(URL + '/webhook/address').json()
    assert renewed['url'] != view['url'] and renewed['has_secret'] is True and len(renewed['requests']) == 2
    assert send(client, view['url'], {'title': 'Old'}, 'open sesame') == 'not_found'
    assert send(client, renewed['url'], {'title': 'New'}, 'open sesame') == 'accepted'
    assert client.put(URL, json=body(signature={**SIGNATURE, 'secret': 'second one'})).status_code == 200
    assert send(client, renewed['url'], {'title': 'New'}, 'open sesame') == 'signature'

    texts = [made.text, client.get('/api/automations/routines').text, client.get(URL + '/webhook').text, json.dumps(store.definition('triage'))]
    assert not any('sesame' in text or 'second one' in text for text in texts)
    held = webhook.secret_name(store.definition('triage')['trigger'])
    assert client.vault.get_secret(held) == 'second one'
    assert client.put(URL + '/enabled', json={'enabled': False}).status_code == 200
    assert client.put(URL, json=body()).status_code == 200                      # 서명을 보지 않기로 했다
    assert client.vault.get_secret(held) is None and client.get(URL + '/webhook').json()['has_secret'] is False

    assert client.put(URL, json=body(signature={**SIGNATURE, 'secret': 'again'})).status_code == 200
    held = webhook.secret_name(store.definition('triage')['trigger'])
    assert client.vault.get_secret(held) == 'again' and client.delete(URL).status_code == 200 and client.vault.get_secret(held) is None


def test_a_person_sees_what_came(client):
    assert client.post('/api/automations/routines', json=body(filters=[{'path': 'body.title', 'op': 'exists'}])).status_code == 201
    url = client.get(URL + '/webhook').json()['url']
    assert send(client, url, {'title': 'Login fails'}) == 'off'
    client.put(URL + '/enabled', json={'enabled': True})
    assert [send(client, url, payload) for payload in ({'title': 'Login fails'}, {'other': 1})] == ['accepted', 'filtered']
    rows = client.get(URL + '/webhook').json()['requests']
    assert 'mark' not in rows[1]
    assert [(row['outcome'], row['kept']) for row in rows] == [('filtered', True), ('waiting', True), ('off', False)]
    assert client.get(f"{URL}/webhook/requests/{rows[1]['id']}").json() == {'method': 'POST', 'query': '', 'headers': {}, 'body': '{"title": "Login fails"}'}
    for missing in (rows[2]['id'], '0' * 12, 'x'):
        assert client.get(f'{URL}/webhook/requests/{missing}').status_code == 404

    client.app.state.connect_manager.hook_reach = lambda: 1 / 0                 # 주소를 못 지어도 받은 요청은 보인다
    broken = client.get(URL + '/webhook').json()
    assert (broken['state'], broken['url'], len(broken['requests'])) == ('unavailable', None, 3)


def test_only_a_browser_session_sees_the_address(client):
    assert client.post('/api/automations/routines', json=body()).status_code == 201
    client.post('/api/automations/routines', json={**body(), 'id': 'daily', 'trigger': {'cron': '0 9 * * *', 'timezone': 'UTC'}})
    assert client.get('/api/automations/routines/daily/webhook').status_code == 409
    assert client.get('/api/automations/routines/nobody/webhook').status_code == 409
    token = {'Authorization': f'Bearer {TEST_API_TOKEN}', 'Cookie': ''}
    for method, path in (('GET', '/webhook'), ('GET', '/webhook/requests/' + '0' * 12), ('POST', '/webhook/address')):
        assert client.request(method, URL + path, headers=token).status_code == 403
