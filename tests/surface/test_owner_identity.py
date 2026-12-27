"""코어가 묻는 주인 · 사람의 정체(`backend/owner_identity.py`, 리팩터 A1) - 팀 구현이 붙는 길과, 팀 모듈이 없을 때의 한 사람 기본값.

이 파일은 두 길로 돈다. 보통 스위트에서는 팀 모듈이 있으니 `single_owner` 픽스처가 기본값을 바꿔 끼워 같은 물음을 재고, tests.yml 의 `core-alone` 잡
(`-p tests._core_alone` - `tests._core_alone.BLOCKED` 의 팀 모듈을 import 할 수 없게 막는다)에서는 바꿔 끼우지 않아도 기본값이 붙는다 - 공개판 흉내다. 이 파일은 비공개 모듈을 import 하지 않는다
(`scripts/check_import_boundaries.py` - 팀 구현은 이름으로만 본다).
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import account_login, api_auth, audit, owner_identity
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": "Bearer " + TOKEN}
LOOPBACK = ("127.0.0.1", 50000)
TEAM_PRESENT = importlib.util.find_spec(owner_identity.TEAM_MODULE) is not None
CORE_ALONE = "tests._core_alone" in sys.modules                 # `-p tests._core_alone` 로 도는 실행(공개판 흉내)
PRIVATE = ("backend.people", "backend.people_api", "backend.presence", "backend.tenancy", "backend.tenancy_api")
MEMBER = "usr_" + "1" * 32
REF = "f" * 32
ACCOUNT_ENV = {account_login.URL_ENV: "https://abcdefghijklmnopqrst.supabase.co", account_login.KEY_ENV: "sb_publishable_" + "synthetic_fixture_key",
               owner_identity.OWNER_EMAIL_ENV: "owner@example.test"}
CLOSED = "Account sign-in is unavailable: this edition of Nabla does not include it"


@pytest.fixture
def single_owner(monkeypatch):
    """한 사람 기본값을 붙인다 - 팀 모듈이 있는 보통 스위트에서도 공개판의 답을 잰다. 팀 구현이 먼저 붙게 해 두어(`current`) 시험 뒤에 그것으로 되돌아간다."""
    owner_identity.current()
    monkeypatch.setattr(owner_identity, "_impl", owner_identity.SINGLE_OWNER)
    return owner_identity.SINGLE_OWNER


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_ALLOWED_HOSTS", "testserver,127.0.0.1")
    for name in (*account_login.CONFIG_ENVS, api_auth.ACCOUNT_LOGIN_ENV):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


@pytest.fixture
def client(root, single_owner):
    with TestClient(create_app()) as test_client:
        yield test_client


# ── 구현 고르기 ──────────────────────────────────────────────────────────────────────────────────
def test_the_team_implementation_is_picked_by_name_only_when_its_modules_exist(tmp_path):
    identity = owner_identity.current()
    assert identity.accounts is TEAM_PRESENT
    if TEAM_PRESENT:
        assert type(identity).__name__ == "TeamIdentity" and sys.modules[owner_identity.TEAM_MODULE].TEAM is identity
        assert identity.routers() and type(identity.directory(tmp_path)).__name__ == "PeopleStore"
    else:
        assert identity is owner_identity.SINGLE_OWNER


def test_a_missing_team_module_means_the_single_owner(monkeypatch):
    monkeypatch.setattr(owner_identity, "_impl", None)
    monkeypatch.setattr(owner_identity, "TEAM_MODULE", "backend.no_such_team_module")
    monkeypatch.setattr(owner_identity, "TEAM_MODULES", owner_identity.TEAM_MODULES | {"backend.no_such_team_module"})
    assert owner_identity.current() is owner_identity.SINGLE_OWNER
    assert owner_identity.current() is owner_identity.SINGLE_OWNER          # 한 번 고른 것을 그대로 쓴다


def test_an_unrelated_import_failure_inside_the_team_module_is_not_hidden(monkeypatch):
    def broken(name):
        raise ModuleNotFoundError("No module named 'some_dependency'", name="some_dependency")

    monkeypatch.setattr(owner_identity, "_impl", None)
    monkeypatch.setattr(owner_identity, "importlib", SimpleNamespace(import_module=broken))
    with pytest.raises(ModuleNotFoundError, match="some_dependency"):
        owner_identity.current()
    assert owner_identity._impl is None                                       # 기본값으로 굳히지 않는다 - 고치면 다음 물음이 다시 부른다


@pytest.mark.skipif(not TEAM_PRESENT, reason="the team modules are blocked in this run")
def test_a_team_module_imported_earlier_is_found_again_when_the_choice_is_reset(monkeypatch):
    team = owner_identity.current()
    monkeypatch.setattr(owner_identity, "_impl", None)                         # 이미 import 된 모듈은 다시 돌지 않아 스스로 붙지 못한다
    assert owner_identity.current() is team


# ── 한 사람 기본값 ────────────────────────────────────────────────────────────────────────────────
def test_the_single_owner_knows_nobody_and_writes_nothing(tmp_path):
    identity = owner_identity.SINGLE_OWNER
    directory, book = identity.directory(tmp_path), identity.presence(tmp_path)
    assert identity.owner() is None and identity.accounts is False and identity.routers() == ()
    assert directory.exists() is False and directory.person(MEMBER, None) is None and directory.display_name(MEMBER, None) is None
    assert directory.owner_summary(None) == {"id": "", "email": "", "name": "Owner"}
    assert directory.owner_summary(("usr_" + "0" * 32, "owner@example.test"))["name"] == "Owner"
    assert directory.sync_owner("owner@example.test") is False and directory.remove_everyone() == []
    with pytest.raises(owner_identity.Refused, match="not_invited"):
        directory.admit(iss="https://issuer.example.test", google_sub="1234", supabase_user_id="0" * 32, email="guest@example.test", name="Guest",
                        owner=("usr_" + "0" * 32, "owner@example.test"), tailnet=None)
    book.forget(MEMBER)
    assert book.clear() == 0
    assert identity.server_info()["id"] == "" and identity.server_info()["host"] == ""
    with pytest.raises(Exception) as off:
        identity.leave_team_mode(SimpleNamespace())
    assert getattr(off.value, "status_code", None) == 404
    assert list(tmp_path.iterdir()) == []


def test_single_user_sign_in_works_and_the_team_routes_are_absent(client):
    assert client.get("/api/auth/status").json() == {"authenticated": False, "via": None}
    assert client.get("/api/auth/status", headers=BEARER).json() == {"authenticated": True, "via": "token"}
    assert client.post("/api/auth/login", json={"token": TOKEN}).status_code == 200
    assert client.get("/api/auth/status").json() == {"authenticated": True, "via": "session"}
    for method, path in (("GET", "/api/people"), ("POST", "/api/people"), ("GET", "/api/people/invites"), ("PATCH", f"/api/people/{MEMBER}"),
                         ("GET", "/api/presence")):
        assert client.request(method, path, json={} if method != "GET" else None).status_code == 404, (method, path)
    assert client.post("/api/auth/team-mode/leave").status_code == 404           # 끝낼 공유가 없다
    assert client.get("/api/auth/me").status_code == 404                         # 계정 세션이 없다
    assert client.get("/api/runs/active").status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/status").json() == {"authenticated": False, "via": None}


def test_with_account_settings_this_computer_is_told_sign_in_is_not_in_this_edition(root, single_owner, monkeypatch):
    for name, value in ACCOUNT_ENV.items():
        monkeypatch.setenv(name, value)
    app = create_app()
    store = app.state.api_auth
    assert account_login.availability(store, where=account_login.LOCAL) == (None, CLOSED)
    monkeypatch.setenv(api_auth.ACCOUNT_LOGIN_ENV, "google")
    store.initialize()                                                            # 표지를 쓴다 - 사람 여럿 모드에서도 다른 기기의 로그인은 닫힌 채다
    config, reason = account_login.availability(store, where=account_login.REMOTE)
    assert config is None and account_login.public_reason(reason) == account_login.PUBLIC_REASON
    monkeypatch.delenv(api_auth.ACCOUNT_LOGIN_ENV)
    with TestClient(app, client=LOOPBACK) as test_client:
        status = test_client.get("/api/auth/status", headers=BEARER).json()
    assert status["team"]["sign_in"] == [] and "person" not in status and "server" not in status
    assert store.leave_team_mode() == {"sessions": 0, "people": 0} and not store.team_mode()


def test_account_and_google_owner_session_records_are_not_credentials_without_people(root, single_owner):
    store = api_auth.AuthStore(root)
    store._prepare_write()
    account, _ = store._new_session("x", via="google", account={"user_id": MEMBER, "remote": False, "binding_ref": REF})
    owner, _ = store._new_session("y", via="google", owner_ref=REF)
    for raw in (account, owner):
        assert store.credentials({"cookie": f"{store.cookie_name}={raw}"}, local=True) is None
    with pytest.raises(owner_identity.Refused, match="removed"):
        store.issue_account_session({"id": MEMBER, "binding_ref": REF}, remote=False, tailnet=None, label="x")
    with pytest.raises(owner_identity.Refused, match="not_owner"):
        store.issue_owner_session({"id": MEMBER, "access_role": "owner", "binding_ref": REF}, label="x")
    assert store._owner_ref_live(REF) is False


def test_the_audit_list_shows_member_rows_without_names(client, root):
    audit.record("logout", "Account session closed", actor=audit.member_actor(MEMBER), data_root=root)
    audit.flush()
    rows = client.get("/api/audit?kind=logout", headers=BEARER).json()["items"]
    assert [row["actor"] for row in rows] == [{"type": "member", "id": MEMBER, "via": "google"}]


@pytest.mark.skipif(not CORE_ALONE, reason="only the core-alone run blocks the team modules")
def test_in_the_core_alone_run_the_team_modules_cannot_be_imported(root):
    for name in PRIVATE:
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(name)
    assert owner_identity.current() is owner_identity.SINGLE_OWNER
    with TestClient(create_app()) as test_client:
        assert test_client.get("/health").json()["tenancy"] is None
        assert test_client.get("/api/tenancy", headers=BEARER).status_code == 404
        assert test_client.get("/api/people", headers=BEARER).status_code == 404
