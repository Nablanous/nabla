"""원격 Chat(D667 · D685 M3) - 주인의 tailnet 기기가 연 Nabla 화면이 Chat 의 일회용 로그인 주소를 받는 길. 진짜 앱(`create_app()`)의 미들웨어 · D180 신뢰 ·
처리기를 지난다.

기본은 닫혀 있다: 허용 목록(`NABLA_ENGINE_REMOTE_LOGINS`)이 없으면 tailnet 브라우저 세션도 지금처럼 403 `loopback_only` 이고 가짜 엔진은 표를 내지 않는다.
켠 판에서는 D180 이 인증한 그 로그인의 브라우저 세션 · 허용 목록 · 브라우저 fetch 모양 · https 화면이 다 맞을 때만 `/api/runtime` 아래 주소를 낸다 - 그 화면의
네이티브 런타임이 같은 출처로 엔진에 닿는다(둘째 포트의 엔진 웹은 없다). 값은 모두 지어낸 것이다(호스트 `my-pc.my-tailnet.ts.net`, 로그인 `synthetic-*@example.com`, 표 `synthetic`). 실제 엔진 · tailscale 은 하나도 뜨지 않는다.
"""
from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import api_auth, audit, chat_engine, chat_engine_remote, http_guard
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import world

# 브라우저 fetch 의 Sec-Fetch 모양. _team_world 의 같은 이름 값과 같다 - 그 도우미는 pro_test 라 공개판에 없어 open 인 이 시험이 import 하지 않는다(D663)
SAME_ORIGIN_FETCH = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}

pytestmark = pytest.mark.no_api_auth

OWNER = "synthetic-owner@example.com"
OTHER = "synthetic-other@example.com"
STRANGER = "synthetic-stranger@example.com"
SHELL = "https://my-pc.my-tailnet.ts.net:8443"            # tailscale serve 가 Nabla 웹에 준 출처
# 옛 둘째 포트의 엔진 웹(D667) - 그 이름은 이제 아무것도 열지 않지만 켜려는 뜻으로는 센다(빈 D180 허용 목록의 기동 거절)
OLD_ENGINE_WEB = "https://my-pc.my-tailnet.ts.net:8444"
# Origin 이 엇갈리는 판을 재려고 허용 출처에 더 넣는 것 - BrowserGuard · `tailnet_ui_verdict` 는 지나고 원격 판정의 마지막 규칙이 거절한다
ELSEWHERE = ("http://my-pc.my-tailnet.ts.net:8443",)
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TAILNET = {"Tailscale-User-Login": OWNER, "X-Forwarded-For": "100.101.102.103", "X-Forwarded-Host": "my-pc.my-tailnet.ts.net:8443",
           "X-Forwarded-Proto": "https"}
BROWSER = {"Origin": SHELL, **SAME_ORIGIN_FETCH}
TICKET = "/#token=synthetic-one-time-ticket"
RUNTIME = "/api/runtime"


class FakeEngine:
    """가짜 엔진 서버 - 건강 답과 `POST /api/nabla/embed-ticket`. 비밀 머리가 맞았는지와 몸만 적는다(값은 적지 않는다)."""

    def __init__(self, secret: str):
        self.secret, self.tickets, self.bodies = secret, [], []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status: int, doc: dict) -> None:
                data = json.dumps(doc).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"ok": True, "product": "Nabla", "version": "0.1.10-test"} if self.path == chat_engine.HEALTH_PATH else {})

            def do_POST(self):
                if self.path != chat_engine.EMBED_TICKET_PATH:
                    self._send(404, {})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"null") if length else None
                matched = self.headers.get(chat_engine.EMBED_HEADER) == owner.secret
                owner.tickets.append(matched)
                owner.bodies.append(body)
                thread = body.get("threadId") if isinstance(body, dict) else None
                path = f"/env-synthetic/{thread}#token=synthetic-one-time-ticket" if thread else TICKET
                self._send(200 if matched else 403, {"path": path, "expiresAt": "2026-11-19T00:02:00Z"} if matched else {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = world(tmp_path, monkeypatch)
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, f"{OWNER},{OTHER}")
    for name in (chat_engine_remote.WEB_ORIGIN_ENV, chat_engine_remote.LOGINS_ENV, "NABLA_ACCOUNT_LOGIN"):
        monkeypatch.delenv(name, raising=False)
    origins = [*http_guard.ALLOWED_ORIGINS, SHELL, *ELSEWHERE]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", origins)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", origins)
    monkeypatch.setattr(chat_engine_remote, "_warned", set())
    return root


@pytest.fixture
def engine(root, monkeypatch):
    chat_engine.setup()
    fake = FakeEngine(chat_engine.read_embed_secret())
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, fake.origin)
    yield fake
    fake.close()


@pytest.fixture
def client(root):
    return TestClient(create_app(), **LOCAL)


def opt_in(monkeypatch, logins: str = OWNER) -> None:
    monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, logins)


def tailnet_session(client, headers=TAILNET) -> None:
    """D180 의 tailnet 브라우저 세션 - 화면의 자동 로그인과 같은 bootstrap 이 그 로그인에 묶인 쿠키를 낸다(쿠키는 클라이언트가 들고 다닌다)."""
    response = client.post("/api/auth/bootstrap", headers={**BROWSER, **headers})
    assert response.status_code == 200 and response.json() == {"ok": True}, response.text


def embed(client, headers=None, body=None):
    headers = {**TAILNET, **BROWSER} if headers is None else headers
    return client.post("/api/engine/embed", headers=headers, json=body) if body is not None else client.post("/api/engine/embed", headers=headers)


def refused(response) -> bool:
    return response.status_code == 403 and response.json().get("error", {}).get("code") == "loopback_only" and "url" not in response.json()


def reasons(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "nabla.engine" and r.getMessage().startswith("Remote Chat refused")]


def grants(root) -> list[dict]:
    audit.flush()
    rows = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("kind") == chat_engine_remote.GRANT_KIND]
    return rows


def detail(row: dict) -> dict:
    """감사 줄의 `detail` - 원장은 그것을 JSON 글로 싣는다."""
    value = row.get("detail")
    return json.loads(value) if isinstance(value, str) else value


# ── 기본은 닫혀 있다(R1) ──────────────────────────────────────────────────────
def test_default_closed_a_tailnet_browser_session_still_gets_loopback_only(client, engine):
    tailnet_session(client)
    assert refused(embed(client))
    assert engine.tickets == []                                                             # 엔진은 표를 내지 않았다


# ── 켠 판 ─────────────────────────────────────────────────────────────────────
def test_opted_in_the_owners_tailnet_browser_gets_a_url_under_the_runtime_path(client, engine, root, monkeypatch, caplog):
    opt_in(monkeypatch)
    tailnet_session(client)
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        got = embed(client)
    assert got.status_code == 200, got.text
    assert got.json() == {"url": RUNTIME + TICKET}
    assert engine.tickets == [True] and engine.bodies == [None]
    assert chat_engine.read_embed_secret() not in got.text
    (row,) = grants(root)
    text = json.dumps(row)
    assert row["summary"] == chat_engine_remote.GRANT_SUMMARY and detail(row) == {"thread": False}
    assert OWNER not in text and "ts.net" not in text and "token" not in text and "synthetic-one-time" not in text
    assert all(OWNER not in r.getMessage() and "synthetic-one-time" not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("body", [{"engine": "codex"}, {"engine": "add"}])
def test_opted_in_a_tailnet_browser_still_cannot_open_an_engine_setup_page(client, engine, root, monkeypatch, body):
    """Agent Hub 의 엔진 설정 화면(`{engine}`, D672)은 이 PC 에서만이다 - 원격 Chat 을 켠 판의 주인 tailnet 세션도 403 `loopback_only` 이고 표는 없다."""
    opt_in(monkeypatch)
    tailnet_session(client)
    assert refused(embed(client, body=body))
    assert engine.tickets == [] and grants(root) == []


def test_opted_in_the_thread_id_rides_the_ticket_and_the_audit_says_only_that(client, engine, root, monkeypatch):
    opt_in(monkeypatch)
    tailnet_session(client)
    got = embed(client, body={"threadId": "t-1"})
    assert got.status_code == 200, got.text
    assert got.json()["url"] == RUNTIME + "/env-synthetic/t-1#token=synthetic-one-time-ticket"
    assert engine.bodies == [{"threadId": "t-1"}]
    assert [detail(row) for row in grants(root)] == [{"thread": True}]


def test_a_loopback_browser_with_remote_on_still_gets_the_loopback_url(client, engine, root, monkeypatch):
    opt_in(monkeypatch)
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200
    got = client.post("/api/engine/embed", headers={"Cookie": f"{store.cookie_name}={raw}"})
    assert got.status_code == 200 and got.json() == {"url": RUNTIME + TICKET}
    assert grants(root) == []                                                               # 이 PC 의 길은 원격 감사 줄을 남기지 않는다


# ── Settings 칸의 엔진 페이지(D670) - 원격 기기의 `{page}` 도 Chat 탭과 같은 판정을 지난다 ──────────────
def test_opted_in_a_framed_settings_page_gets_a_runtime_url_and_only_the_page_reaches_the_engine(client, engine, root, monkeypatch):
    opt_in(monkeypatch)
    tailnet_session(client)
    got = embed(client, body={"page": "threads"})
    assert got.status_code == 200, got.text
    assert got.json() == {"url": RUNTIME + TICKET}
    assert engine.tickets == [True] and engine.bodies == [{"page": "threads"}]
    # 페이지 발급은 스레드 없는 발급이고 어느 페이지의 표였는지 적힌다(D670 결정 11 - 세 번째 독립 검토 8). 로그인 · 주소는 싣지 않는다
    assert [detail(row) for row in grants(root)] == [{"thread": False, "page": "threads"}]


def test_default_closed_a_remote_framed_settings_page_is_loopback_only_without_an_engine_call(client, engine, root):
    tailnet_session(client)
    assert refused(embed(client, body={"page": "threads"}))
    assert engine.tickets == [] and grants(root) == []


@pytest.mark.parametrize("body", [{"page": "providers"}, {"page": "chat", "threadId": "t-1"}, {"page": "chat", "extra": True}])
def test_opted_in_a_bad_page_body_is_refused_before_the_engine_and_leaves_no_grant(client, engine, root, monkeypatch, body):
    opt_in(monkeypatch)
    tailnet_session(client)
    got = embed(client, body=body)
    assert got.status_code == 400 and got.json()["error"]["code"] == "invalid_request", got.text
    assert "url" not in got.json()
    assert engine.tickets == [] and grants(root) == []


# ── 누가 들어오는가(R3) ───────────────────────────────────────────────────────
def test_a_login_trusted_by_d180_but_not_listed_for_remote_chat_is_refused(client, engine, monkeypatch, caplog):
    opt_in(monkeypatch)
    other = {**TAILNET, "Tailscale-User-Login": OTHER}
    tailnet_session(client, other)
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert refused(embed(client, {**other, **BROWSER}))
    assert reasons(caplog) == ["Remote Chat refused (login_not_allowed)"]
    assert OTHER not in caplog.text and engine.tickets == []


def test_a_login_listed_for_remote_chat_but_not_trusted_by_d180_is_refused(client, engine, monkeypatch):
    opt_in(monkeypatch, logins=f"{OWNER},{STRANGER}")
    stranger = {**TAILNET, "Tailscale-User-Login": STRANGER}
    response = client.post("/api/auth/bootstrap", headers={**BROWSER, **stranger})
    assert response.json() != {"ok": True}                                                  # D180 이 그 로그인을 믿지 않아 세션이 없다
    assert embed(client, {**stranger, **BROWSER}).status_code in (401, 403)
    assert engine.tickets == []


def test_the_session_cookie_without_the_login_header_is_refused(client, engine, monkeypatch):
    opt_in(monkeypatch)
    tailnet_session(client)
    bare = {k: v for k, v in TAILNET.items() if k != "Tailscale-User-Login"}
    assert embed(client, {**bare, **BROWSER}).status_code in (401, 403)       # 쿠키는 그 로그인의 신뢰된 요청에서만 자격이다
    assert engine.tickets == []


def test_two_login_headers_are_refused(client, engine, monkeypatch):
    opt_in(monkeypatch)
    tailnet_session(client)
    headers = [(k, v) for k, v in {**TAILNET, **BROWSER}.items()] + [("Tailscale-User-Login", OWNER)]
    assert client.post("/api/engine/embed", headers=headers).status_code in (401, 403)
    assert engine.tickets == []


@pytest.mark.parametrize("marker", [{"Tailscale-Funnel-Request": "?1"}, {"X-Real-IP": "203.0.113.5"}, {"Via": "1.1 proxy"}])
def test_a_funnel_or_foreign_proxy_marker_is_refused(client, engine, monkeypatch, marker):
    opt_in(monkeypatch)
    tailnet_session(client)
    assert embed(client, {**TAILNET, **BROWSER, **marker}).status_code in (401, 403)
    assert engine.tickets == []


@pytest.mark.parametrize("logins", ["", " , ", ",,"])
def test_an_empty_allow_list_keeps_remote_chat_off(client, engine, monkeypatch, caplog, logins):
    opt_in(monkeypatch, logins=logins)
    tailnet_session(client)
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert refused(embed(client))
        assert refused(embed(client))
    assert reasons(caplog) == ["Remote Chat refused (remote_off)"] * 2 and engine.tickets == []


def test_the_old_engine_web_origin_alone_opens_nothing(client, engine, monkeypatch, caplog):
    """옛 둘째 포트의 이름(`NABLA_ENGINE_REMOTE_WEB_ORIGIN`)만 놓인 판 - 엔진 웹을 따로 열지 않으니(D685 M3) 그 이름은 원격 Chat 을 켜지 않는다."""
    monkeypatch.setenv(chat_engine_remote.WEB_ORIGIN_ENV, OLD_ENGINE_WEB)
    tailnet_session(client)
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert refused(embed(client))
    assert reasons(caplog) == ["Remote Chat refused (remote_off)"] and engine.tickets == []


def test_a_login_with_a_space_turns_the_whole_list_off(client, engine, monkeypatch):
    opt_in(monkeypatch, logins=f"{OWNER},synthetic other@example.com")
    tailnet_session(client)
    assert refused(embed(client)) and engine.tickets == []


# ── 브라우저의 모양과 출처(R6) ────────────────────────────────────────────────
@pytest.mark.parametrize("origin,reason", [(ELSEWHERE[0], "origin_mismatch"), (None, "browser_shape")])
def test_the_page_origin_must_be_an_allowed_https_origin(client, engine, monkeypatch, caplog, origin, reason):
    opt_in(monkeypatch)
    tailnet_session(client)
    headers = {**TAILNET, **SAME_ORIGIN_FETCH, **({"Origin": origin} if origin else {})}
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert refused(embed(client, headers))
    assert reasons(caplog) == [f"Remote Chat refused ({reason})"] and engine.tickets == []


@pytest.mark.parametrize("fetch", [{"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Mode": "navigate"}, {"Sec-Fetch-Dest": "iframe"}])
def test_only_the_browser_fetch_shape_of_the_d180_sign_in_qualifies(client, engine, monkeypatch, caplog, fetch):
    opt_in(monkeypatch)
    tailnet_session(client)
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert refused(embed(client, {**TAILNET, **BROWSER, **fetch}))
    assert reasons(caplog) == ["Remote Chat refused (browser_shape)"] and engine.tickets == []


# ── 자격의 종류 ───────────────────────────────────────────────────────────────
def test_a_token_login_session_that_is_not_bound_to_the_tailnet_login_is_refused(client, engine, monkeypatch, caplog):
    opt_in(monkeypatch)
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert refused(embed(client, {**TAILNET, **BROWSER, "Cookie": f"{store.cookie_name}={raw}"}))
    assert reasons(caplog) == ["Remote Chat refused (not_tailnet_session)"] and engine.tickets == []


def test_a_bearer_token_still_needs_a_session(client, engine, monkeypatch):
    opt_in(monkeypatch)
    got = embed(client, {**TAILNET, **BROWSER, "Authorization": "Bearer " + TEST_API_TOKEN})
    assert got.status_code == 403 and got.json()["needs"] == "session"
    assert engine.tickets == []


def test_tailnet_identity_alone_without_a_browser_session_needs_a_session(client, engine, monkeypatch):
    opt_in(monkeypatch)
    got = embed(client)
    assert got.status_code == 403 and got.json()["needs"] == "session" and engine.tickets == []


def test_a_lan_marker_is_refused(client, engine, monkeypatch):
    opt_in(monkeypatch)
    tailnet_session(client)
    assert embed(client, {**TAILNET, **BROWSER, "X-Nabla-Ingress": "lan"}).status_code in (401, 403)
    assert engine.tickets == []


def test_shared_mode_is_refused(client, engine, monkeypatch):
    opt_in(monkeypatch)
    tailnet_session(client)
    store = client.app.state.api_auth
    store.marker_path.parent.mkdir(parents=True, exist_ok=True)
    store.marker_path.write_text("{}", encoding="utf-8")
    assert embed(client).status_code == 403 and engine.tickets == []


def test_turning_tailnet_trust_off_closes_remote_chat(client, engine, monkeypatch):
    opt_in(monkeypatch)
    tailnet_session(client)
    monkeypatch.delenv(api_auth.TAILNET_ENV)
    assert embed(client).status_code in (401, 403) and engine.tickets == []


def test_managed_mode_never_hands_out_a_remote_url(client, engine, monkeypatch, caplog):
    opt_in(monkeypatch)
    tailnet_session(client)
    monkeypatch.setattr(chat_engine, "_managed", lambda: {"state": "running", "origin": engine.origin, "instance": "synthetic-instance"})
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert refused(embed(client))
    assert reasons(caplog) == ["Remote Chat refused (managed)"] and engine.tickets == []


def test_embed_url_refuses_a_remote_call_in_managed_mode_before_calling_the_engine(root, engine, monkeypatch):
    monkeypatch.setattr(chat_engine, "_managed", lambda: {"state": "running", "origin": engine.origin, "instance": "synthetic-instance"})
    with pytest.raises(chat_engine.EngineError) as caught:
        chat_engine.embed_url(None, remote=True)
    assert caught.value.status == 403 and caught.value.code == "loopback_only" and engine.tickets == []


def test_embed_url_is_always_under_the_runtime_path(root, engine):
    assert chat_engine.embed_url(None) == {"url": RUNTIME + TICKET}
    assert chat_engine.embed_url(None, remote=True) == {"url": RUNTIME + TICKET}


# ── D180 의 허용 목록이 빈 판(2026-11-19 핫픽스 P0) ───────────────────────────
# 그 판의 D180 은 tailnet 의 어느 로그인에게나 세션을 낸다 - 원격 Chat 의 이름을 놓은 기동은 멈추고, 요청마다도 꺼짐이다.
EMPTY_USERS = [None, "", " , "]


def _users(monkeypatch, users) -> None:
    if users is None:
        monkeypatch.delenv(api_auth.TAILNET_USERS_ENV, raising=False)
    else:
        monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, users)


@pytest.mark.parametrize("users", EMPTY_USERS)
@pytest.mark.parametrize("names", ["both", "origin", "logins"])
def test_remote_chat_names_over_an_empty_d180_allow_list_refuse_to_start(root, monkeypatch, caplog, users, names):
    if names in ("both", "origin"):
        monkeypatch.setenv(chat_engine_remote.WEB_ORIGIN_ENV, OLD_ENGINE_WEB)
    if names in ("both", "logins"):
        monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, OWNER)
    _users(monkeypatch, users)
    with caplog.at_level(logging.ERROR, logger="nabla.engine"):
        with pytest.raises(RuntimeError) as caught:
            with TestClient(create_app(), **LOCAL):
                pass                                                                        # lifespan 이 아무것도 열기 전에 멈춘다
    assert str(caught.value) == chat_engine_remote.OPEN_TRUST_PROBLEM
    assert api_auth.TAILNET_USERS_ENV in str(caught.value)
    # 운영자가 보는 것은 고칠 변수를 부르는 한 줄이다 - 로그인 · 출처 값은 그 줄에도 예외에도 없다(R7)
    assert [r.getMessage() for r in caplog.records if r.name == "nabla.engine" and r.levelno >= logging.ERROR] == [chat_engine_remote.OPEN_TRUST_PROBLEM]
    assert OWNER not in caplog.text and "ts.net" not in caplog.text and "ts.net" not in str(caught.value)


@pytest.mark.parametrize("users", EMPTY_USERS)
@pytest.mark.parametrize("names", ["both", "origin", "logins"])
def test_the_app_factory_refuses_before_any_lifespan(root, monkeypatch, caplog, users, names):
    # lifespan 을 돌리지 않는 ASGI 실행기(uvicorn `--lifespan off` 등)도 앱을 지어야 서빙한다 - 거절은 공장이 설정을 읽은 바로 뒤다(R5 P1)
    if names in ("both", "origin"):
        monkeypatch.setenv(chat_engine_remote.WEB_ORIGIN_ENV, OLD_ENGINE_WEB)
    if names in ("both", "logins"):
        monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, OWNER)
    _users(monkeypatch, users)
    with caplog.at_level(logging.ERROR, logger="nabla.engine"):
        with pytest.raises(RuntimeError) as caught:
            create_app()
    assert str(caught.value) == chat_engine_remote.OPEN_TRUST_PROBLEM
    assert [r.getMessage() for r in caplog.records if r.name == "nabla.engine" and r.levelno >= logging.ERROR] == [chat_engine_remote.OPEN_TRUST_PROBLEM]
    assert OWNER not in caplog.text and "ts.net" not in caplog.text


@pytest.mark.parametrize("users", EMPTY_USERS)
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_without_remote_chat_names_an_empty_d180_allow_list_starts_as_today(root, monkeypatch, users, blank):
    if blank is not None:                                                                   # 빈칸뿐인 값은 놓지 않은 것이다 - 원격 Chat 을 켤 수 없다
        monkeypatch.setenv(chat_engine_remote.WEB_ORIGIN_ENV, blank)
        monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, blank)
    _users(monkeypatch, users)
    assert chat_engine_remote.startup_problem() is None                                     # R1 - D180 자체의 뜻은 바꾸지 않는다
    with TestClient(create_app(), **LOCAL) as client:
        assert client.get("/health").status_code == 200


def test_remote_chat_names_over_a_listed_d180_allow_list_start(root, monkeypatch):
    opt_in(monkeypatch)
    assert chat_engine_remote.startup_problem() is None
    with TestClient(create_app(), **LOCAL) as client:
        assert client.get("/health").status_code == 200


def test_remote_chat_names_without_d180_trust_start(root, monkeypatch):
    opt_in(monkeypatch)
    monkeypatch.delenv(api_auth.TAILNET_ENV)
    monkeypatch.delenv(api_auth.TAILNET_USERS_ENV)
    assert chat_engine_remote.startup_problem() is None                                     # D180 이 꺼져 있으면 원격 Chat 도 닿지 않는다


@pytest.mark.parametrize("users", EMPTY_USERS)
@pytest.mark.parametrize("who", [OWNER, STRANGER])
def test_an_empty_d180_allow_list_keeps_remote_chat_off_per_request(client, engine, monkeypatch, caplog, users, who):
    opt_in(monkeypatch, logins=f"{OWNER},{STRANGER}")                                       # 두 로그인 다 원격 Chat 의 목록에 있다 - 꺼짐은 D180 목록 탓뿐이다
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, f"{OWNER},{STRANGER}")
    person = {**TAILNET, "Tailscale-User-Login": who}
    tailnet_session(client, person)                                                         # 목록이 있을 때 연 세션
    _users(monkeypatch, users)                                                              # 공장 · lifespan 의 기동 거절을 지나친 판(앱은 이미 지었다)
    # 그 판의 D180 은 아무 로그인도 믿지 않는다(R5 P1) - 열린 세션도 새 세션도 없다
    scope = {"client": ("127.0.0.1", 50000), "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in person.items()]}
    assert api_auth.tailnet_login(scope) is None
    assert client.get("/api/auth/status", headers=person).json().get("authenticated") is False
    response = client.post("/api/auth/bootstrap", headers={**BROWSER, **{**person, "Tailscale-User-Login": OTHER}})
    assert response.status_code == 403 and "set-cookie" not in response.headers
    # 세션 문(`require_session`)이 먼저 막는다 - 그 판에는 tailnet 로그인이 없으니 세션도 없다(census R5 - 전에는 401 · 403 둘 다 받아 어느 문이 막는지 몰랐다)
    refused = embed(client, {**person, **BROWSER})
    assert (refused.status_code, refused.json()) == (401, {"detail": "Authentication required"})
    # 원격 Chat 자신의 요청마다 꺼짐도 그대로다 - 같은 조건이면 `remote_off` 이고 고칠 변수를 부르는 경고 한 번
    request = SimpleNamespace(scope=scope, state=SimpleNamespace(nabla_auth={"kind": "session", "tailnet": who}))
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert chat_engine_remote.remote_embed_origin(request) == (None, "remote_off")
        assert chat_engine_remote.remote_embed_origin(request) == (None, "remote_off")
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == "nabla.engine"]
    assert warnings == [f"Remote Chat is off: {api_auth.TAILNET_USERS_ENV} is empty"]
    assert engine.tickets == [] and who not in caplog.text


# ── 설정 읽기(B2) ─────────────────────────────────────────────────────────────
def test_the_settings_reader_is_silent_when_unset(root, caplog):
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert chat_engine_remote.remote_logins() == frozenset()
    assert caplog.records == []


@pytest.mark.parametrize("logins", ["", "   ", " \t "])
def test_a_blank_switch_reads_as_unset_everywhere(root, monkeypatch, caplog, logins):
    """census R5 - 빈칸뿐인 로그인 값은 놓지 않은 것이다: 켜려는 뜻(`api_auth.remote_chat_named`)도, 허용 목록도, 기동 거절도 없고 조용하다."""
    monkeypatch.delenv(chat_engine_remote.WEB_ORIGIN_ENV, raising=False)
    monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, logins)
    assert api_auth.remote_chat_named() is False
    with caplog.at_level(logging.INFO, logger="nabla.engine"):
        assert chat_engine_remote.remote_logins() == frozenset() and chat_engine_remote.startup_problem() is None
    assert caplog.records == []


def test_the_login_list_is_exact(root, monkeypatch):
    monkeypatch.setenv(chat_engine_remote.LOGINS_ENV, f" {OWNER} , {OTHER} ,")
    assert chat_engine_remote.remote_logins() == frozenset({OWNER, OTHER})
    assert "Synthetic-Owner@example.com" not in chat_engine_remote.remote_logins()
