"""이 컴퓨터를 AI 앱에 여는 단추는 누가 누를 수 있는가(D870) - 이 컴퓨터 앞의 주인이 브라우저로 연 화면뿐이다.

진짜 앱(`create_app()`)의 인증과 가드를 지난다. 단추가 하는 일(`pc_home_here`)은 세기만 한다 - 그것은 `test_use_this_computer.py` 가 끝까지 잰다.
"""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend import api_auth, approval_policy, atomic_io, connection_keys, http_guard, pc_home_here, tasks
from backend.connect_client import ConnectManager
from backend.connect_errors import ConnectError
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth

HERE = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": f"Bearer {TEST_API_TOKEN}"}
SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
OWNER = "synthetic-owner@example.com"
AWAY = "https://my-pc.my-tailnet.ts.net:8443"
TAILNET = {"Tailscale-User-Login": OWNER, "X-Forwarded-For": "100.101.102.103", "X-Forwarded-Host": "my-pc.my-tailnet.ts.net:8443", "X-Forwarded-Proto": "https",
           "Origin": AWAY, **SAME_ORIGIN}
LINK, MAIN, NOTICE = "/api/connect/pc-home", "/api/connect/pc-home/main", "/api/connect/pc-home/notice"
APP = LINK + "/apps/dot-editor"
LINKED = {"status": "linked", "computers": [], "main": None, "asked_by": None}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_CONNECT_KEYRING", "off")
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, OWNER)
    origins = [*http_guard.ALLOWED_ORIGINS, AWAY]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", origins)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", origins)
    app = create_app()
    app.state.connect_manager = ConnectManager(connect_dir=tmp_path / "config" / "connect")
    yield app
    app.state.connect_manager.close()


@pytest.fixture
def pressed(monkeypatch):
    """단추가 정말로 눌린 기록."""
    done: list[str] = []

    def note(name, answer):
        async def act(_manager, *args, **kwargs):
            done.append(name if not args and not kwargs else f"{name} {[*args, *kwargs.values()][0]}")
            return dict(answer)
        monkeypatch.setattr(pc_home_here, name, act)

    note("connect", LINKED)
    note("make_main", LINKED)
    note("remove_app", {**LINKED, "apps": {"limit": 8, "rows": []}})
    note("look", {"status": "not_linked", "computers": [], "main": None, "asked_by": None, "notice": "connect"})
    note("quiet", {"notice": None})
    return done


def session(client) -> dict[str, str]:
    store = client.app.state.api_auth
    store.initialize()
    status, raw = store.login(TEST_API_TOKEN, "pytest owner")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def press(client, headers) -> list[int]:
    return [client.post(LINK, headers=headers).status_code, client.put(MAIN, headers=headers).status_code]


def test_the_owner_in_front_of_this_computer_presses(app, pressed):
    client = TestClient(app, **HERE)
    mine = session(client)
    assert client.post(LINK, headers=mine).json() == {**LINKED, "here": True} and client.put(MAIN, headers=mine).json()["here"] is True
    seen = client.get(LINK, headers=mine)
    assert seen.json()["here"] is True and seen.headers["cache-control"] == "no-store"
    assert client.get(LINK, params={"notice": 1}, headers=mine).json()["notice"] == "connect"
    assert client.put(NOTICE, headers=mine, json={"kind": "connect"}).status_code == 200
    assert pressed == ["connect", "make_main", "look False", "look True", "quiet connect"]
    removed = client.delete(APP, headers=mine)
    assert removed.json() == {**LINKED, "here": True, "apps": {"limit": 8, "rows": []}}
    assert pressed[-1] == "remove_app dot-editor"


@pytest.mark.parametrize("mode", ["none", "all"])
def test_nothing_but_a_person_at_this_computer_can_press(app, pressed, mode):
    """승인을 꺼 둔 컴퓨터(`none`)에서도 토큰은 사람이 아니다."""
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    client = TestClient(app, **HERE)
    mine = session(client)
    assert press(client, {}) == [401, 401]
    assert press(client, TOKEN) == [403, 403] and client.post(LINK, headers=TOKEN).json()["needs"] == "session"
    assert press(client, {**mine, **TOKEN}) == [403, 403]                         # 토큰에 세션 쿠키를 얹어도 토큰이다
    tasks.put_connection("helper", {"kind": "local", "service": "other", "can": {"chat_engine": True, "chat_operate": True}, "allow": {}}, create_only=True)
    key = {connection_keys.HEADER: connection_keys.issue("helper")["key"]}
    assert press(client, key) == [403, 403] and client.get(LINK, headers=key).status_code == 403
    assert client.delete(APP).status_code == 401
    for headers in (TOKEN, {**mine, **TOKEN}, key, {**mine, "Origin": "https://evil.example.test", "Sec-Fetch-Site": "cross-site"}):
        assert client.delete(APP, headers=headers).status_code == 403
    assert client.put(NOTICE, headers=key, json={"kind": "connect"}).status_code == 403
    assert press(client, {**mine, "Origin": "https://evil.example.test", "Sec-Fetch-Site": "cross-site"}) == [403, 403]      # 다른 사이트가 시킨 요청이다
    assert pressed == []


def test_the_owner_on_another_device_sees_it_but_cannot_press(app, pressed):
    """주인의 휴대폰에서 연 이 컴퓨터의 화면이다 - 세션은 주인의 것이지만 이 컴퓨터 앞이 아니다."""
    phone = TestClient(app, **HERE)
    assert phone.post("/api/auth/bootstrap", headers=TAILNET).json() == {"ok": True}
    for answer in (phone.post(LINK, headers=TAILNET), phone.put(MAIN, headers=TAILNET), phone.delete(APP, headers=TAILNET)):
        assert answer.status_code == 403 and "Open Nabla on this computer" in answer.text, answer.text
    assert phone.get(LINK, headers=TAILNET).json()["here"] is False
    assert phone.get(LINK, params={"notice": 1}, headers=TAILNET).json() == {"notice": None, "here": False}                    # 거기서는 알림도 뜨지 않는다
    assert pressed == ["look False"]


@pytest.mark.parametrize("client,trace", [(("192.168.10.23", 50000), {}), (("127.0.0.1", 50000), {"X-Forwarded-For": "203.0.113.9"}), (("127.0.0.1", 50000), {"Via": "1.1 proxy"}),
                                          (("127.0.0.1", 50000), {"X-Nabla-Ingress": "lan"})])
def test_a_session_that_did_not_come_from_this_computer_cannot_press(app, pressed, client, trace):
    mine = session(TestClient(app, **HERE))
    away = TestClient(app, base_url=HERE["base_url"], client=client)
    assert all(status in (401, 403, 421) for status in press(away, {**mine, **trace})) and pressed == []
    assert away.delete(APP, headers={**mine, **trace}).status_code in (401, 403, 421) and pressed == []


def test_a_refusal_says_why_and_what_to_do(app, monkeypatch):
    async def cannot(_manager):
        raise ConnectError(409, "not_reachable", "Nabla's server could not reach this computer.")

    monkeypatch.setattr(pc_home_here, "connect", cannot)
    client = TestClient(app, **HERE)
    answer = client.post(LINK, headers=session(client))
    assert answer.status_code == 409 and "not_reachable" in answer.text and "could not reach this computer" in answer.text


def test_a_computer_that_is_not_signed_in_stays_quiet(app):
    """꾸며 낸 것 없이 - 막 깐 Nabla 의 화면이다."""
    client = TestClient(app, **HERE)
    mine = session(client)
    assert client.get(LINK, headers=mine).json()["reason"] == "not_signed_in"
    assert client.get(LINK, headers=mine).json()["apps"] is None
    assert client.get(LINK, params={"notice": 1}, headers=mine).json().get("notice") is None
    assert client.post(LINK, headers=mine).status_code == 409
    assert client.put(NOTICE, headers=mine, json={"kind": "everything"}).status_code == 400
