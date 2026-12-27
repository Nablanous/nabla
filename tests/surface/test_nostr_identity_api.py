"""에이전트 Nostr 신원의 라우트(`backend/nostr_identity_api.py`, D589) — 문만 잰다. 동작 자체는 `test_nostr_identity.py` 가 잰다.

앱은 이 라우터 하나와 가짜 인증(요청마다 `request.state.nabla_auth` 를 시험이 정한 값으로)이다 — `create_app` 을 부르지 않는다(하드 스톱
장부의 새 소비자가 되지 않게). `HumanRequired` 는 진짜 앱과 같은 403 `{"detail", "needs"}` 로 바꾼다. 이 PC 의 전송 판정
(`http_guard.local_ui_verdict`)은 TestClient 가 루프백 상대가 아니라서 시험이 정한 답으로 바꿔 끼우고, 진짜 판정을 부르는지는 따로 잰다.
"""
from __future__ import annotations

import json
import re

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from backend import api_auth, app_secrets, http_guard, ingress, nostr_codec, nostr_identity, nostr_identity_api

RAW_NSEC = re.compile(r"(?i)\bnsec1[02-9ac-hj-np-z]{20,}")
PASSPHRASE = "a long enough passphrase"
FAST = 4

SESSION = {"kind": "session", "session": "s-local"}
TOKEN = {"kind": "token"}
CONNECTION = {"kind": "connection", "connection": "conn-a"}
ACCOUNT = {"kind": "account", "user_id": "usr_" + "a" * 32}
REMOTE_OWNER = {"kind": "session", "session": "s-remote", "remote": True}
TAILNET = {"kind": "session", "session": "s-tailnet", "tailnet": True}
REAL = object()          # 전송 판정을 바꿔 끼우지 않는다

WRITES = [("POST", "/api/agent-identities/create-missing"), ("POST", "/api/agent-identities/export"), ("POST", "/api/agent-identities/restore"),
          ("POST", "/api/agent-identities/roster/scout"), ("POST", "/api/agent-identities/roster/scout/rotate"),
          ("POST", "/api/agent-identities/roster/scout/export"), ("POST", "/api/agent-identities/roster/scout/relink"),
          ("POST", "/api/agent-identities/roster/scout/adopt"), ("DELETE", "/api/agent-identities/roster/scout")]


def _clean(response) -> bool:
    return RAW_NSEC.search(response.text) is None


@pytest.fixture
def api(tmp_path, monkeypatch, fake_keyring):
    data = tmp_path / "root"
    (data / "registry" / "roster").mkdir(parents=True)
    for agent_id in ("scout", "critic"):
        doc = {"id": agent_id, "name": agent_id.title(), "runtime": "cli", "source": "user"}
        (data / "registry" / "roster" / f"{agent_id}.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("NABLA_ROOT", str(data))
    monkeypatch.setattr(nostr_identity, "LOG_N_CHOICES", (FAST, 16, 18))
    state = {"auth": dict(SESSION), "transport": None}
    real_verdict = http_guard.local_ui_verdict

    def verdict(scope, headers, **kwargs):
        return real_verdict(scope, headers, **kwargs) if state["transport"] == REAL else state["transport"]

    monkeypatch.setattr(http_guard, "local_ui_verdict", verdict)
    app = FastAPI()

    @app.middleware("http")
    async def fake_auth(request: Request, call_next):
        request.state.nabla_auth = dict(state["auth"])
        return await call_next(request)

    @app.exception_handler(api_auth.HumanRequired)
    async def human_required(request, exc):
        return JSONResponse({"detail": exc.detail, "needs": exc.needs}, status_code=exc.status)

    app.include_router(nostr_identity_api.router, prefix="/api")
    client = TestClient(app)
    client.state = state
    client.data = data
    return client


def as_(api, auth):
    api.state["auth"] = dict(auth)
    return api


def test_reading_one_identity_makes_it_on_first_need_and_the_list_makes_none(api):
    listing = api.get("/api/agent-identities")
    assert listing.status_code == 200 and listing.headers["cache-control"] == "no-store"
    assert {row["state"] for row in listing.json()["identities"]} == {"none"} and not (api.data / "config" / "agent-identity").exists()
    first = as_(api, TOKEN).get("/api/agent-identities/roster/scout")              # 읽기는 토큰도 연다 — 만드는 것은 서버다
    assert first.status_code == 200 and first.headers["cache-control"] == "no-store" and first.json()["state"] == "ready"
    npub = first.json()["npub"]
    assert npub.startswith("npub1") and _clean(first)
    assert api.get("/api/agent-identities/roster/scout", params={"check": "false"}).json()["npub"] == npub
    rows = {row["id"]: row for row in api.get("/api/agent-identities").json()["identities"]}
    assert rows["scout"]["npub"] == npub and rows["critic"]["state"] == "none"


@pytest.mark.parametrize("auth", [TOKEN, CONNECTION, ACCOUNT], ids=["token", "connection", "account"])
def test_every_write_needs_a_browser_session(api, auth):
    as_(api, auth)
    for method, path in WRITES:
        refused = api.request(method, path, json={"passphrase": PASSPHRASE, "confirm": "scout"} if method == "POST" else None)
        assert refused.status_code == 403 and refused.json()["needs"] == "session", (method, path)
        assert refused.json()["detail"] == nostr_identity_api.SESSION_NEEDED
    assert not (api.data / "config" / "agent-identity").exists()


def test_a_connection_reads_roster_agents_only(api):
    as_(api, CONNECTION)
    assert api.get("/api/agent-identities/platform/del").status_code == 404
    assert api.get("/api/agent-identities/roster/scout").json()["state"] == "ready"


@pytest.mark.parametrize("path", ["/api/agent-identities/node/scout", "/api/agent-identities/roster/Bad%20Id",
                                  "/api/agent-identities/roster/ghost", "/api/agent-identities/platform/zed"])
def test_unknown_subjects_are_404(api, path):
    response = api.get(path)
    assert response.status_code == 404 and response.json() == {"detail": nostr_identity.NOT_FOUND}


@pytest.mark.parametrize("who, header, transport", [
    (REMOTE_OWNER, None, None), (TAILNET, None, None), (SESSION, (ingress.MARKER, "1"), None), (SESSION, None, "Local UI Origin required"),
], ids=["remote-owner", "tailnet", "lan", "not-this-browser"])
def test_backup_and_restore_open_only_in_a_browser_on_this_computer(api, who, header, transport):
    api.get("/api/agent-identities/roster/scout")
    as_(api, who)
    api.state["transport"] = transport
    headers = dict([header]) if header else {}
    for path, body in (("/api/agent-identities/roster/scout/export", {"passphrase": PASSPHRASE, "log_n": FAST}),
                       ("/api/agent-identities/export", {"passphrase": PASSPHRASE, "log_n": FAST}),
                       ("/api/agent-identities/restore", {"backup": "ncryptsec1qqqq", "passphrase": PASSPHRASE, "kind": "roster", "subject_id": "scout"})):
        refused = api.post(path, json=body, headers=headers)
        assert refused.status_code == 403 and refused.json() == {"detail": nostr_identity_api.THIS_PC_ONLY}, path


def test_the_remote_owner_may_still_replace_a_key_but_not_take_it_out(api):
    api.get("/api/agent-identities/roster/scout")
    as_(api, REMOTE_OWNER)
    rotated = api.post("/api/agent-identities/roster/scout/rotate", json={"confirm": "scout"})
    assert rotated.status_code == 200 and rotated.json()["seq"] == 2 and _clean(rotated)


def test_backup_and_restore_round_trip_from_this_computer_without_a_raw_secret_in_any_answer(api):
    made = api.get("/api/agent-identities/roster/scout").json()
    out = api.post("/api/agent-identities/roster/scout/export", json={"passphrase": PASSPHRASE, "log_n": FAST})
    assert out.status_code == 200 and out.headers["cache-control"] == "no-store" and _clean(out)
    backup = out.json()["ncryptsec"]
    everything = api.post("/api/agent-identities/export", json={"passphrase": PASSPHRASE, "log_n": FAST})
    assert everything.status_code == 200 and _clean(everything) and len(everything.json()["identities"]) == 1
    gone = api.request("DELETE", "/api/agent-identities/roster/scout", params={"confirm": "scout"})
    assert gone.status_code == 200 and gone.json()["state"] == "deleted" and gone.json()["npub"] is None
    back = api.post("/api/agent-identities/restore", json={"backup": backup, "passphrase": PASSPHRASE, "kind": "roster", "subject_id": "scout"})
    assert back.status_code == 200 and back.json()["results"][0]["result"] == "imported" and _clean(back)
    assert api.get("/api/agent-identities/roster/scout").json()["npub"] == made["npub"]
    for method, path, body in (("POST", "/api/agent-identities/roster/scout/relink", None), ("POST", "/api/agent-identities/roster/scout/adopt", None),
                               ("POST", "/api/agent-identities/roster/scout", None)):
        assert api.request(method, path, json=body).status_code == 409, path
    wrong = api.post("/api/agent-identities/restore", json={"backup": backup, "passphrase": "not the passphrase", "kind": "roster", "subject_id": "scout"})
    assert wrong.status_code == 400 and wrong.json() == {"detail": "The passphrase does not open this backup"}
    for state in ("none", "ready"):                                      # 신원 없는 에이전트에도 · 제 신원이 있는 에이전트에도 남의 백업은 들지 않는다
        if state == "ready":
            assert api.get("/api/agent-identities/roster/critic").json()["state"] == "ready"
        crossed = api.post("/api/agent-identities/restore", json={"backup": backup, "passphrase": PASSPHRASE, "kind": "roster", "subject_id": "critic"})
        assert crossed.status_code == 400 and crossed.json() == {"detail": nostr_identity.WRONG_AGENT}, state


def test_bodies_are_checked_without_echoing_them(api):
    api.get("/api/agent-identities/roster/scout")
    marker = "do-not-echo-this-passphrase"
    for body in (["x"], {"passphrase": marker, "extra": 1}, "plain", 7):
        refused = api.post("/api/agent-identities/roster/scout/export", json=body)
        assert refused.status_code == 400 and refused.json() == {"detail": nostr_identity_api.BAD_BODY} and marker not in refused.text
    broken = api.post("/api/agent-identities/roster/scout/export", content=b'{"passphrase": "' + marker.encode() + b'"',
                      headers={"content-type": "application/json"})
    assert broken.status_code in (400, 422) and marker not in broken.text
    raw = nostr_codec.nsec_encode(nostr_codec.new_secret())
    pasted = api.post("/api/agent-identities/restore", json={"backup": raw, "passphrase": PASSPHRASE, "kind": "roster", "subject_id": "scout"})
    assert pasted.status_code == 400 and pasted.json() == {"detail": nostr_identity.RAW_SECRET} and _clean(pasted)
    short = api.post("/api/agent-identities/roster/scout/export", json={"passphrase": "short"})
    assert short.status_code == 400 and short.json() == {"detail": nostr_identity.SHORT_PASSPHRASE}


def test_a_removed_agents_identity_can_still_be_backed_up_and_deleted_but_not_remade(api):
    """Settings › Agent identities 의 지워진 에이전트 줄 — 로스터 편이 없어도 기록이 있으면 백업 · 지우기가 닿는다. 기록도 없는 id 는 404 이고, 만들기 ·
    바꾸기는 에이전트가 있어야 한다(지워진 에이전트에 새 신원을 만들지 않는다)."""
    made = api.get("/api/agent-identities/roster/scout").json()
    (api.data / "registry" / "roster" / "scout.json").unlink()                 # 에이전트를 지운 것과 같다(기록은 남는다)
    out = api.post("/api/agent-identities/roster/scout/export", json={"passphrase": PASSPHRASE, "log_n": FAST})
    assert out.status_code == 200 and out.json()["npub"] == made["npub"] and _clean(out)
    for method, path in (("POST", "/api/agent-identities/roster/scout"), ("POST", "/api/agent-identities/roster/scout/rotate")):
        assert api.request(method, path, json={"confirm": "scout"}).status_code == 404, path
    gone = api.request("DELETE", "/api/agent-identities/roster/scout", params={"confirm": "scout"})
    assert gone.status_code == 200 and gone.json()["state"] == "deleted"
    for method, path in (("POST", "/api/agent-identities/roster/ghost/export"), ("DELETE", "/api/agent-identities/roster/ghost")):
        refused = api.request(method, path, json={"passphrase": PASSPHRASE} if method == "POST" else None, params={"confirm": "ghost"} if method == "DELETE" else None)
        assert refused.status_code == 404 and refused.json() == {"detail": nostr_identity.NOT_FOUND}, path


def test_delete_needs_the_typed_agent_id(api):
    api.get("/api/agent-identities/roster/scout")
    for confirm in (None, "Scout", "critic"):
        refused = api.request("DELETE", "/api/agent-identities/roster/scout", params={"confirm": confirm} if confirm else None)
        assert refused.status_code == 400 and refused.json() == {"detail": nostr_identity.CONFIRM}
    assert api.get("/api/agent-identities/roster/scout").json()["state"] == "ready"


def test_without_secure_storage_reads_say_unavailable_and_writes_say_503(api, monkeypatch):
    def no_keyring():
        raise app_secrets.SecureStorageUnavailable()

    monkeypatch.setattr(app_secrets, "_load_backend", no_keyring)
    read = api.get("/api/agent-identities/roster/scout")
    assert read.status_code == 200 and (read.json()["state"], read.json()["npub"], read.json()["store"]) == ("unavailable", None, None)
    assert api.get("/api/agent-identities").json()["available"] is False
    created = api.post("/api/agent-identities/roster/scout")
    assert created.status_code == 503 and created.json() == {"detail": nostr_identity.UNAVAILABLE}


def test_the_this_computer_check_uses_the_real_local_ui_transport_verdict(api):
    """바꿔 끼우지 않은 판정 — TestClient 의 상대(`testclient`)는 루프백이 아니라서, Host · Origin 을 루프백으로 적은 브라우저 세션이어도 백업 · 되살리기
    문을 지나지 못한다(Host 이름이 아니라 전송으로 잰다). 같은 요청이 다른 쓰기(바꾸기)는 지난다 — 판정은 꺼내기 · 들이기에만 걸린다."""
    api.get("/api/agent-identities/roster/scout")
    api.state["transport"] = REAL
    headers = {"host": "127.0.0.1:8000", "origin": "http://127.0.0.1:8000"}
    for path, body in (("/api/agent-identities/roster/scout/export", {"passphrase": PASSPHRASE, "log_n": FAST}),
                       ("/api/agent-identities/restore", {"backup": "ncryptsec1qqqq", "passphrase": PASSPHRASE, "kind": "roster", "subject_id": "scout"})):
        refused = api.post(path, json=body, headers=headers)
        assert refused.status_code == 403 and refused.json() == {"detail": nostr_identity_api.THIS_PC_ONLY}, path
    assert api.post("/api/agent-identities/roster/scout/rotate", json={"confirm": "scout"}, headers=headers).status_code == 200
