"""Nabla Connect 의 로그인 주소는 그 앱을 연 사람만 끝낸다(D684).

주소는 누구나 만들 수 있고 만든 쪽이 결과를 가져간다. 남이 보낸 주소를 연 사람의 계정이 그대로 넘어가지 않아야 한다."""
from __future__ import annotations

import hashlib
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from backend import connect_protocol as cp
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig

pytestmark = pytest.mark.no_api_auth

SUPABASE = "https://example.supabase.co"
VERIFIER = "v" * 64


@pytest.fixture
def relay(tmp_path):
    key, _ = cp.generate_dpop_keypair()

    def google(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/.well-known/jwks.json":
            return httpx.Response(200, json={"keys": [{**cp.dpop_public_jwk(key.public_key()), "alg": "ES256", "use": "sig", "kid": "k"}]})
        now = int(time.time())
        claims = {"iss": f"{SUPABASE}/auth/v1", "aud": "authenticated", "sub": "ana", "email": "ana@example.test", "email_verified": True, "iat": now, "exp": now + 3600}
        return httpx.Response(200, json={"access_token": jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k"}), "refresh_token": "ana-keeps-this", "expires_in": 3600})

    config = RelayConfig(public_url="http://testserver", auth_mode="supabase", data_dir=tmp_path, supabase_url=SUPABASE, supabase_publishable_key="sb_publishable_x")
    app = create_relay_app(config, http_transport=httpx.MockTransport(google))
    with TestClient(app):
        yield app


class App:
    """로그인을 시작하고 결과를 기다리는 Nabla 하나."""

    def __init__(self, relay, name="Studio PC"):
        self.http = TestClient(relay)
        self.login = self.http.post("/v1/auth/start", json={"code_challenge": cp.b64url_encode(hashlib.sha256(VERIFIER.encode()).digest()), "device_name": name}).json()
        self.link = self.login["authorize_url"]

    def poll(self):
        return self.http.post("/v1/auth/poll", json={"login_id": self.login["login_id"], "poll_token": self.login["poll_token"], "code_verifier": VERIFIER})


def test_opening_a_link_from_someone_else_does_not_give_them_the_account(relay):
    mallory, ana = App(relay), TestClient(relay)
    opened = ana.get(mallory.link, follow_redirects=False)
    # Google 에 이미 들어와 있으면 여기서 콜백까지 사람이 할 일이 없었다
    ana.get("/v1/auth/callback", params={"code": "ana-code"})
    waiting = mallory.poll()
    assert waiting.status_code == 202 and "ana-keeps-this" not in waiting.text
    assert opened.status_code == 200 and "location" not in opened.headers and "nabla_connect_oauth" not in opened.cookies
    assert "Studio PC" in opened.text and "Did someone send you this link?" in opened.text


def test_the_page_of_another_site_cannot_press_the_button(relay):
    """다른 사이트의 폼에는 이 페이지의 쿠키(Strict)가 실리지 않는다. 다른 주소의 쿠키로도 못 넘어간다."""
    mallory, other, ana = App(relay), App(relay), TestClient(relay)
    set_cookie = ana.get(other.link).headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=strict" in set_cookie and "path=/v1/auth/go" in set_cookie
    for browser in (TestClient(relay), ana):
        pressed = browser.post(mallory.link, follow_redirects=False)
        assert pressed.status_code == 403 and "location" not in pressed.headers and "set-cookie" not in pressed.headers
    assert mallory.poll().status_code == 202


def test_the_person_at_that_computer_signs_in(relay):
    mine, me = App(relay), TestClient(relay)
    assert me.get(mine.link).status_code == me.get(mine.link).status_code == 200          # 새로고침해도 주소는 그대로다
    went = me.post(mine.link, follow_redirects=False)
    assert went.status_code == 303 and went.headers["location"].startswith(f"{SUPABASE}/auth/v1/authorize?")
    assert me.get("/v1/auth/callback", params={"code": "ana-code"}).status_code == 200
    done = mine.poll()
    assert done.status_code == 200 and done.json()["account"]["email"] == "ana@example.test"
    assert me.get(mine.link).status_code == 400 and me.post(mine.link, follow_redirects=False).status_code == 400


def test_a_computer_name_cannot_speak_for_the_page(relay):
    """이름은 주소를 만든 쪽이 정한다. 글자로만 서고, 보이지 않는 글자와 긴 글은 빠진다."""
    named = App(relay, name="<b>Safe</b>\u202egnp.\u200b\n" + "x" * 90)
    page = TestClient(relay).get(named.link)
    assert "&lt;b&gt;Safe&lt;/b&gt;gnp." in page.text and "<b>" not in page.text and "\u202e" not in page.text and "x" * 60 not in page.text
    assert "script-src" not in page.headers["content-security-policy"] and "frame-ancestors 'none'" in page.headers["content-security-policy"]
