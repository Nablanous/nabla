"""계정 폴더 다시 잇기의 승인 경계(D483) — 승인 정책과 무관하게 **브라우저 세션만** 연다.

다른 허락 쪽 라우트(`test_approval_human.py` 의 표)는 정책이 Off 이면 토큰 · tailnet 신원도 통과시킨다. 이 문은 어떤 로그인을 쓸지를 바꾸므로 에이전트가 읽을 수 있는 토큰이나
tailnet 신원으로는 열리지 않는다 - 정책이 `none` · `auto` · `all` 어느 쪽이어도 같다. 기본값(승인 Off)에서 일반 `require_human` 만 걸면 토큰이 통과하는 것을 이 시험이 잡는다.
등록 · 임시 폴더 없이 문만 잰다(없는 계정이라 통과한 요청은 400 으로 끝난다) - 실제 등록 · 저장은 `test_agent_accounts.py` 가 세션으로 잰다.
"""
import os

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, atomic_io
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
URL = "/api/agent-catalog/accounts/no-such-account/config_dir"
# 폴더의 모양을 계정보다 먼저 본다 - 시험이 도는 운영체제의 절대 경로라야 "없는 계정" 까지 간다
BODY = {"config_dir": "C:/profiles/anywhere" if os.name == "nt" else "/profiles/anywhere", "existing": True}
TAILNET = {"Authorization": "", "Tailscale-User-Login": "me@example.test", "X-Forwarded-For": "100.64.1.2"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_TRUST_TAILSCALE", "1")      # tailnet 신원 시험이 신뢰를 켠다(conftest 는 기본으로 지운다)
    return tmp_path


def policy(mode):
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def local(app):
    """루프백 상대 - tailnet 신원은 `tailscale serve` 가 루프백으로 넘긴 요청만 믿는다."""
    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_only_a_browser_session_may_change_an_account_folder(world, mode):
    policy(mode)
    with local(create_app()) as client:
        # 1. Bearer 토큰 - 에이전트가 토큰 파일을 읽을 수 있다
        token = client.put(URL, json=BODY, headers={"Authorization": "Bearer " + TOKEN})
        assert token.status_code == 403 and token.json()["needs"] == "session", token.text
        # 2. 켜 둔 tailnet 신원 - 토큰과 같은 자리다
        tail = client.put(URL, json=BODY, headers=TAILNET)
        assert tail.status_code == 403 and tail.json()["needs"] == "session", tail.text
        # 3. 인증 없음
        anonymous = client.put(URL, json=BODY, headers={"Authorization": ""})
        assert anonymous.status_code in (401, 403), anonymous.text
        # 4. 브라우저 세션 - 문을 지나 요청이 처리된다(없는 계정이라 400 으로 끝난다)
        assert client.post("/api/auth/login", json={"token": TOKEN}, headers={"Authorization": ""}).status_code == 200
        session = client.put(URL, json=BODY, headers={"Authorization": ""})
        assert session.status_code == 400 and "Unknown account registration" in session.json()["detail"], session.text


def test_the_refusal_does_not_blame_an_approval_policy_that_is_off(world):
    """정책이 Off 일 때의 403 은 "승인이 켜져 있다" 고 말하지 않는다 - 이 문이 세션을 요구하는 까닭을 말한다."""
    policy("none")
    with local(create_app()) as client:
        refused = client.put(URL, json=BODY, headers={"Authorization": "Bearer " + TOKEN})
    assert refused.status_code == 403
    detail = refused.json()["detail"]
    assert "Approvals are enabled" not in detail and "browser session" in detail and "folder" in detail


def test_a_token_cannot_slip_the_change_through_while_the_session_cookie_is_present(world):
    """Bearer 가 세션 쿠키와 함께 와도 토큰으로 친다(`require_human` 의 켠 정책과 같다) - 쿠키만 있는 요청이 사람이다."""
    policy("none")
    with local(create_app()) as client:
        assert client.post("/api/auth/login", json={"token": TOKEN}, headers={"Authorization": ""}).status_code == 200
        both = client.put(URL, json=BODY, headers={"Authorization": "Bearer " + TOKEN})
    assert both.status_code == 403 and both.json()["needs"] == "session", both.text
