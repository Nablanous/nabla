"""신고와 하루 요약을 받는 릴레이(D897)."""

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from backend import connect_protocol as cp
from backend.connect_relay import insights_store, reports
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig
from backend.connect_relay.insights_store import DAY, InsightsStore
from tests.test_connect_account_role import ADMIN, SUPABASE, USER, Supabase, relay, sign_in
from tests.test_connect_relay import _register_host

pytestmark = pytest.mark.no_api_auth

REPORTS = "/v1/share/reports"
DAYS = "/v1/share/days"
MINE = "/v1/share/mine"
NOW = int(datetime(2026, 12, 29, 23, 59, tzinfo=timezone.utc).timestamp())
INSTALL = "201f3022-8f40-4a83-9938-7ec4a88e3c00"
OTHER = "478f1047-8b6e-4acb-bb43-441606ea3e05"
KEY = cp.b64url_encode(bytes(range(32)))
HEADERS = {"X-Nabla-Install": f"{INSTALL}.{KEY}"}
EMPTY = {"reports": [], "days": []}
APP = dict(version="0.7.10", commit="b3f702b12", os="windows", os_version="10.0.26300",
           arch="x64", surface="desktop", lang="ko")
AGENT = dict(provider="future-provider", model="future-6.3-astra")


def report(n=1, **changes):
    return {"schema": 1, "id": f"rep_{n:026d}", "by": "agent", "kind": "bug", "area": "chat", "severity": "blocks",
            "title": "Window won't open", "happened": "  그대로\n\t보인다  ", "expected": "A window", "steps": ["Click"],
            "workaround": "Retry", "tool": "nabla_new_tool", "code": "future_error", "app": APP, "agent": AGENT,
            "excerpt": "private-excerpt", **changes}


def summary(**changes):
    return {"schema": 1, "day": "2026-12-29", "app": APP, "open": {"starts": 3, "minutes": 240, "start_ms": 2100},
            "have": dict(agents=4, teams=2, routines=3, projects=5, organizations=1, computers=2, apps=3),
            "turns": [dict(AGENT, done=41, failed=2, stopped=1, tokens_in=120000, tokens_out=18000, seconds=5400)],
            "runs": {name: dict(done=2, failed=0) for name in ("team", "routine", "swarm")},
            "used": ["future_feature"], "first": dict(agent_signed_in=True, answer=True),
            "problems": [dict(code="future_error", area="chat", count=3)], "update": {"from": "0.7.9", "ok": True}, **changes}


def check(response, status=200, detail=None):
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    if status in (429, 503):
        assert int(response.headers["retry-after"]) > 0
    body = response.json()
    if detail:
        assert body == {"detail": detail}
    return body


def database(tmp_path):
    return closing(sqlite3.connect(tmp_path / "relay" / "insights.db"))


@pytest.fixture
def clock():
    return SimpleNamespace(now=NOW)


def local(tmp_path, clock):
    config = RelayConfig(data_dir=tmp_path / "relay", shared_secret="s" * 32, insights=True)
    return create_relay_app(config, insights_clock=lambda: clock.now)


@pytest.fixture
def client(tmp_path, clock):
    with TestClient(local(tmp_path, clock), headers=HEADERS) as test:
        yield test


def test_only_an_explicit_setting_enables_sharing():
    assert not RelayConfig().insights
    assert not RelayConfig.from_env({}).insights
    assert not RelayConfig.from_env({"NABLA_CONNECT_INSIGHTS": "0"}).insights
    assert RelayConfig.from_env({"NABLA_CONNECT_INSIGHTS": "1"}).insights


def test_disabled_routes_are_closed_without_creating_store(tmp_path):
    with TestClient(relay(tmp_path, Supabase()), headers=HEADERS) as client:
        for method, path in [("POST", REPORTS), ("POST", DAYS), ("GET", MINE), ("DELETE", MINE)]:
            check(client.request(method, path), 404, "not_found")
        assert not list((tmp_path / "relay").glob("insights.db*"))


def test_mine_keeps_the_first_report_and_only_the_last_summary(client, tmp_path, clock):
    assert check(client.get(MINE)) == EMPTY
    doc = report()
    assert check(client.post(REPORTS, json=doc)) == {"id": doc["id"], "state": "new"}
    assert check(client.post(DAYS, json=summary())) == {"day": "2026-12-29"}
    check(client.post(DAYS, json=summary(day="2026-12-28")))
    check(client.post(DAYS, json=summary(used=["another_feature"])))
    with database(tmp_path) as db:
        db.execute("UPDATE reports SET state='needs_person'")
        db.commit()
        body, excerpt = db.execute("SELECT body, excerpt FROM reports").fetchone()
        assert json.loads(body) == {k: v for k, v in doc.items() if k != "excerpt"}
        assert excerpt == doc["excerpt"]
        assert json.loads(db.execute("SELECT body FROM days WHERE day='2026-12-29'").fetchone()[0]) == summary(used=["another_feature"])
    assert check(client.post(REPORTS, json=report(title="second"))) == {"id": doc["id"], "state": "new"}
    clock.now += 5
    check(client.post(REPORTS, json=report(2)))
    mine = {"reports": [dict(id=report(2)["id"], state="new", fixed_in=None, received_at="2026-12-29T23:59:05Z"),
                        dict(id=doc["id"], state="new", fixed_in=None, received_at="2026-12-29T23:59:00Z")],
            "days": ["2026-12-29", "2026-12-28"]}
    assert check(client.get(MINE)) == mine
    with database(tmp_path) as db:
        assert json.loads(db.execute("SELECT body FROM reports WHERE id=?", (doc["id"],)).fetchone()[0])["title"] == doc["title"]
        db.execute("UPDATE reports SET state='fixed', fixed_in='0.7.11', issue=42, triage='private' WHERE id=?", (doc["id"],))
        db.commit()
    mine["reports"][1].update(state="fixed", fixed_in="0.7.11")
    assert check(client.get(MINE)) == mine
    assert check(client.post(REPORTS, json=doc)) == {"id": doc["id"], "state": "fixed"}
    assert check(client.delete(MINE)) == {"reports": 2, "days": 2}
    assert check(client.delete(MINE)) == {"reports": 0, "days": 0}
    assert check(client.get(MINE)) == EMPTY


def test_wrong_key_cannot_read_erase_overwrite_or_probe_state(client, tmp_path):
    check(client.post(REPORTS, json=report()))
    check(client.post(DAYS, json=summary()))
    before = check(client.get(MINE))
    wrong = {"X-Nabla-Install": f"{INSTALL}.{cp.b64url_encode(b'z' * 32)}"}
    for method, path, body in [("GET", MINE, None), ("DELETE", MINE, None), ("POST", DAYS, summary(used=[])),
                               ("POST", REPORTS, report()), ("POST", REPORTS, report(2))]:
        check(client.request(method, path, headers=wrong, json=body), 403, "wrong_install_key")
    another = {"X-Nabla-Install": f"{OTHER}.{KEY}"}
    check(client.post(REPORTS, json=report(), headers=another), 409, "id_taken")
    assert check(client.get(MINE, headers=another)) == EMPTY
    assert check(client.delete(MINE, headers=another)) == {"reports": 0, "days": 0}
    assert check(client.get(MINE)) == before
    with database(tmp_path) as db:
        assert json.loads(db.execute("SELECT body FROM days").fetchone()[0]) == summary()
        assert db.execute("SELECT install, key_hash FROM installs").fetchall() == [(INSTALL, hashlib.sha256(bytes(range(32))).digest())]


def test_bad_or_missing_install(client):
    del client.headers["X-Nabla-Install"]
    check(client.get(MINE), 400, "bad_install")
    for bad in ("", KEY, INSTALL, f"{INSTALL}.{KEY[:-1]}", f"{INSTALL}.{KEY}!", f"{INSTALL}.{KEY[:-1]}x",
                f"{INSTALL.replace('4a83', '1a83')}.{KEY}", f"{INSTALL.replace('9938', '0938')}.{KEY}"):
        check(client.post(REPORTS, json=report(), headers={"X-Nabla-Install": bad}), 400, "bad_install")
    check(client.get(MINE, headers=list(HEADERS.items()) * 2), 400, "bad_install")


def test_invalid_values_and_unknown_fields_never_echo_input(client):
    for key, value in [("schema", True), ("schema", 2), ("schema", "1"), ("id", "rep_" + "8" * 26),
                       ("id", "rep_" + "I" * 26), ("kind", "oops"), ("severity", "high"), ("area", "bad"), ("by", "tool"),
                       ("title", "한" * 121), ("happened", "x" * 601), ("expected", "x" * 301), ("workaround", "x" * 301),
                       ("steps", ["x" * 161]), ("steps", ["x"] * 7), ("tool", "unsafe name"), ("code", "x" * 97),
                       ("excerpt", "한" * 5462), ("agent", dict(AGENT, email="private")), ("app", dict(APP, version=3)),
                       ("app", dict(APP, account="private")), ("agent", dict(AGENT, model="bad\nname")), ("private", "private")]:
        answer = check(client.post(REPORTS, json=report(**{key: value})), 422)
        assert answer == {"detail": "invalid", "fields": ["body" if key == "private" else key]}
    for text in ["\ud800", "\udfff", "\r", "\x00", "\x7f", "\x9f"]:
        answer = check(client.post(REPORTS, content=json.dumps(report(happened="private" + text))), 422)
        assert answer["detail"] == "invalid" and answer["fields"] and "private" not in str(answer)


def test_empty_fields_may_be_left_out(client):
    doc = report()
    for name in ("expected", "steps", "workaround", "tool", "code", "agent", "excerpt"):
        del doc[name]
    check(client.post(REPORTS, json=doc))


def test_summary_date_types_names_and_bounds(client):
    turns, runs = summary()["turns"], summary()["runs"]
    for key, value in [("day", "2026-11-28"), ("day", "2026-12-31"), ("day", "2026-11-31"), ("day", "20261229"),
                       ("open", dict(summary()["open"], starts=True)), ("have", dict(summary()["have"], teams=-1)),
                       ("turns", [dict(turns[0], tokens_out=10**12 + 1)]), ("turns", [dict(turns[0], done=1.0)]),
                       ("turns", [dict(turns[0], provider="an address")]), ("turns", turns * 33),
                       ("runs", dict(runs, team=dict(done=1, failed=0, prompt="private"))),
                       ("used", ["browser"] * 65), ("used", ["a/b"]), ("first", dict(answer=1, agent_signed_in=False)),
                       ("problems", summary()["problems"] * 65), ("problems", [dict(code="x", area="bad", count=1)]),
                       ("update", dict(summary()["update"], email="private"))]:
        assert check(client.post(DAYS, json=summary(**{key: value})), 422) == {"detail": "invalid", "fields": [key]}
    for day in ("2026-11-29", "2026-12-30"):
        assert check(client.post(DAYS, json=summary(day=day))) == {"day": day}


def test_size_is_measured_on_the_stream_and_excerpt_in_utf8(client):
    for path, limit, doc in [(DAYS, 8192, summary()), (REPORTS, 32768, report(excerpt="한" * 5461 + "a"))]:
        data = json.dumps(doc, ensure_ascii=False).encode().ljust(limit)
        assert len(data) == limit
        check(client.post(path, content=data))
        check(client.post(path, content=data + b" "), 413, "too_large")
        check(client.post(path, content=iter([data, b" "])), 413, "too_large")
    for data in [b"\xff", b"{", b"[" * 1024]:
        assert check(client.post(REPORTS, content=data), 422) == {"detail": "invalid", "fields": ["body"]}


def disk_bytes(folder):
    files = [path for path in folder.rglob("*") if path.is_file()]
    assert len(files) >= 3
    assert {"relay.sqlite", "insights.db", "relay_key.pem"} <= {path.name for path in files}
    return b"".join(path.read_bytes() for path in files)


def on_disk(folder, marker):
    # 실패 출력에도 검사한 파일의 내용은 싣지 않는다.
    return marker in disk_bytes(folder)


def test_no_identity_leaks_and_deletion_scrubs_the_files(tmp_path, caplog, monkeypatch):
    source, private = "203.0.113.217", "private-report-canary"
    folder = tmp_path / "relay"
    app = relay(tmp_path, Supabase(), insights=True)
    with TestClient(app, headers=HEADERS, client=(source, 4321)) as client:
        app.state.insights.clock = lambda: NOW
        token = sign_in(client)["access_token"]
        caplog.set_level(logging.DEBUG)
        auth = {"Authorization": f"Bearer {token}"}
        verify = app.state.relay.auth.verify_bearer_token

        async def verified(raw, *, check_entitlement):
            assert check_entitlement is False
            return await verify(raw, check_entitlement=check_entitlement)

        monkeypatch.setattr(app.state.relay.auth, "verify_bearer_token", verified)
        check(client.post(REPORTS, headers=auth, json=report(title=private)))
        check(client.post(REPORTS, json=report(2)))
        check(client.post(REPORTS, headers=auth, json=report(2)))
        check(client.post(DAYS, headers=auth, json=summary()))
        check(client.post(DAYS, json=summary(day="2026-12-28")))
        assert check(client.post(REPORTS, json=report(title=private * 20)), 422) == {"detail": "invalid", "fields": ["title"]}
        with database(tmp_path) as db:
            assert db.execute("SELECT user_id FROM reports ORDER BY id").fetchall() == [(USER,), (None,)]
            assert db.execute("SELECT user_id FROM days ORDER BY day DESC").fetchall() == [(USER,), (None,)]
            assert [col[1] for col in db.execute("PRAGMA table_info(installs)")] == ["install", "key_hash"]
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert db.execute("PRAGMA auto_vacuum").fetchone() == (2,)
        if os.name == "posix":
            for path in folder.glob("insights.db*"):
                assert path.stat().st_mode & 0o777 == 0o600
        check(client.post(DAYS, json=summary()))
        with database(tmp_path) as db:
            assert db.execute("SELECT count(user_id) FROM days").fetchone() == (0,)
        before = disk_bytes(folder)
        assert private.encode() in before and b"private-excerpt" in before
        assert check(client.delete(MINE, headers=auth)) == {"reports": 2, "days": 2}
        after = disk_bytes(folder)
        with database(tmp_path) as db:
            for table in ("installs", "day_writes", "days", "reports"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        assert (folder / "insights.db-wal").stat().st_size == 0
        for value in (KEY, token, source):
            assert value not in caplog.text and value.encode() not in before + after
        # 메일은 계정을 함께 보낸 사람의 것만 있다. 로그에는 없고, 지우면 파일에서도 사라진다.
        assert ADMIN not in caplog.text and ADMIN.encode() in before and ADMIN.encode() not in after
        assert bytes(range(32)) not in before + after
        for value in (private, "private-excerpt", INSTALL, USER):
            assert value.encode() not in after
        assert hashlib.sha256(bytes(range(32))).digest() not in after
        assert private not in caplog.text and "private-excerpt" not in caplog.text


def test_invalid_expired_and_unavailable_login_never_becomes_anonymous(tmp_path):
    supabase = Supabase()
    expired = jwt.encode(dict(iss=f"{SUPABASE}/auth/v1", aud="authenticated", sub=USER, email_verified=True, iat=1, exp=2),
                         supabase.key, algorithm="ES256", headers={"kid": "k1"})
    with TestClient(relay(tmp_path, supabase, insights=True), headers=HEADERS) as client:
        for value in ["", "bad", "Bearer not-a-login", f"Bearer {expired}"]:
            check(client.post(REPORTS, headers={"Authorization": value}, json=report()), 401, "sign_in_again")
        check(client.get(MINE, headers={"Authorization": "bad"}), 401, "sign_in_again")
        check(client.delete(MINE, headers={"Authorization": "bad"}), 401, "sign_in_again")
        assert check(client.get(MINE)) == EMPTY

    def down(request):
        raise httpx.ConnectError("offline")

    with TestClient(relay(tmp_path, down, insights=True), headers=HEADERS) as client:
        token = supabase.tokens()["access_token"]
        check(client.post(REPORTS, headers={"Authorization": f"Bearer {token}"}, json=report()), 503, "busy")
        with database(tmp_path) as db:
            assert db.execute("SELECT count(*) FROM installs").fetchone() == (0,)
        assert check(client.get(MINE)) == EMPTY


def test_install_limits_survive_restart_and_retries_do_not_count(tmp_path, clock):
    with TestClient(local(tmp_path, clock), headers=HEADERS) as client:
        for _ in range(4):
            check(client.post(DAYS, json=summary()))
        for n in range(10):
            check(client.post(REPORTS, json=report(n)))
            check(client.post(REPORTS, json=report(n)))
    with TestClient(local(tmp_path, clock), headers=HEADERS) as client:
        check(client.post(DAYS, json=summary(day="2026-12-30")), 429, "rate_limited")
        check(client.post(REPORTS, json=report(10)), 429, "rate_limited")
        check(client.post(REPORTS, json=report()))
        for start in (10, 20):
            clock.now += 3600
            for n in range(start, start + 10):
                check(client.post(REPORTS, json=report(n)))
        clock.now = NOW + DAY - 1
        check(client.post(REPORTS, json=report(30)), 429, "rate_limited")
        check(client.post(DAYS, json=summary()), 429, "rate_limited")
        other = {"X-Nabla-Install": f"{OTHER}.{KEY}"}
        check(client.post(REPORTS, json=report(31), headers=other))
        check(client.post(DAYS, json=summary(), headers=other))
        clock.now += 1
        check(client.post(REPORTS, json=report(30)))
        check(client.post(DAYS, json=summary()))
        assert check(client.delete(MINE)) == {"reports": 31, "days": 1}
        assert check(client.get(MINE, headers=other))["reports"][0]["id"] == report(31)["id"]


def test_mine_has_only_the_newest_two_hundred(client, tmp_path):
    check(client.post(REPORTS, json=report(0)))
    with database(tmp_path) as db:
        db.executemany("INSERT INTO reports(id, install, received_at, body) VALUES (?, ?, ?, '{}')",
                       [(report(n)["id"], INSTALL, NOW + n) for n in range(1, 205)])
        db.commit()
    mine = check(client.get(MINE))
    assert [r["id"] for r in mine["reports"]] == [report(n)["id"] for n in range(204, 4, -1)]
    assert check(client.delete(MINE)) == {"reports": 205, "days": 0}


def test_source_windows_ipv6_and_capacity_are_independent_of_login(client, monkeypatch):
    monkeypatch.setattr(reports, "MAX_SOURCES", 2)
    source = "2001:db8::1"
    from starlette.requests import Request
    original = reports._source

    def address(request):
        return original(Request({**request.scope, "client": (source, 1234)}))

    monkeypatch.setattr(reports, "_source", address)
    for _ in range(30):
        check(client.get(MINE))
    source = "2001:db8::ffff"
    check(client.get(MINE), 429, "rate_limited")
    source = "2001:db8:0:1::1"
    check(client.post(REPORTS, json=report()))
    source = "192.0.2.22"
    check(client.post(REPORTS, json=report(2)))
    source = "::ffff:192.0.2.22"
    for _ in range(29):
        check(client.get(MINE))
    check(client.get(MINE), 429, "rate_limited")
    # 로그인과 공유의 횟수는 서로 영향을 주지 않는다.
    check_login = client.post("/v1/auth/shared-secret", json={"secret": "s" * 32})
    assert check_login.status_code == 200


def test_day_source_limit_expires_even_at_capacity():
    limits = reports._Sources()
    for minute in range(10):
        for _ in range(30):
            limits.take("one", NOW + minute * 60)
    with pytest.raises(insights_store.Refused) as exc:
        limits.take("one", NOW + DAY - 1)
    assert (exc.value.status, exc.value.detail) == (429, "rate_limited")
    limits.take("one", NOW + DAY)


def test_an_unused_address_is_forgotten_after_a_day():
    limits = reports._Sources()
    limits.take("one", NOW)
    limits.take("two", NOW + 1).clear()
    limits.take("three", NOW + DAY - 1)
    assert list(limits.hits) == ["one", "two", "three"]
    limits.take("four", NOW + DAY)
    assert list(limits.hits) == ["three", "four"]


def test_many_addresses_together_have_a_limit(monkeypatch):
    monkeypatch.setattr(reports, "MAX_PER_MINUTE", 3)
    limits = reports._Sources()
    for n in range(3):
        limits.take(f"192.0.2.{n}", NOW)
    with pytest.raises(insights_store.Refused) as exc:
        limits.take("192.0.2.9", NOW + 59)
    assert (exc.value.status, exc.value.detail) == (503, "busy")
    limits.take("192.0.2.9", NOW + 60)


def test_an_address_over_its_own_limit_leaves_the_shared_one_alone(monkeypatch):
    monkeypatch.setattr(reports, "MAX_PER_MINUTE", 31)
    limits = reports._Sources()
    for _ in range(30):
        limits.take("192.0.2.1", NOW)
    for _ in range(5):
        with pytest.raises(insights_store.Refused) as exc:
            limits.take("192.0.2.1", NOW)
        assert (exc.value.status, exc.value.detail) == (429, "rate_limited")
    limits.take("192.0.2.2", NOW)


def test_full_allows_listing_deletion_and_idempotent_replies(client, monkeypatch, tmp_path):
    check(client.post(REPORTS, json=report()))
    check(client.post(DAYS, json=summary()))
    before = check(client.get(MINE))
    with monkeypatch.context() as patch:
        patch.setattr(insights_store, "shutil", SimpleNamespace(disk_usage=lambda path: SimpleNamespace(free=insights_store.ROOM - 1)))
        check(client.post(REPORTS, json=report(2)), 503, "full")
        check(client.post(DAYS, json=summary()), 503, "full")
        check(client.post(REPORTS, json=report()))
        assert check(client.get(MINE)) == before
    with database(tmp_path) as db:
        pages, = db.execute("PRAGMA page_count").fetchone()
        size, = db.execute("PRAGMA page_size").fetchone()
    monkeypatch.setattr(insights_store, "ROOM", pages * size - 1)
    check(client.post(REPORTS, json=report(3)), 503, "full")
    assert check(client.get(MINE)) == before
    assert check(client.delete(MINE)) == {"reports": 1, "days": 1}


def test_stopped_worker_leaves_devices_and_tunnel_live(client, monkeypatch):
    token = client.post("/v1/auth/shared-secret", json={"secret": "s" * 32}).json()
    access = token["access_token"]
    response, private, _, device = _register_host(client, access, token["account"]["user_id"])
    assert response.status_code == 200
    entered, resume = threading.Event(), threading.Event()
    save = InsightsStore.save
    threads = []

    def stopped(*args, **kwargs):
        threads.append(threading.current_thread().name)
        entered.set()
        resume.wait()
        return save(*args, **kwargs)

    monkeypatch.setattr(InsightsStore, "save", stopped)
    monkeypatch.setattr(reports, "MAX_PENDING", 1)
    with client.websocket_connect("/v1/tunnel/host") as ws, ThreadPoolExecutor(1) as pool:
        nonce = ws.receive_json()["nonce"]
        ws.send_json({"type": "hello_auth", "device_id": device, "access_token": access,
                      "signature": cp.sign_host_hello(private, device_id=device, nonce=nonce)})
        assert ws.receive_json()["type"] == "hello_ok"
        pending = pool.submit(client.post, REPORTS, json=report())
        try:
            entered.wait()
            assert threads[0].startswith("insights")
            check(client.get(MINE), 503, "busy")
            devices = client.get("/v1/devices", headers={"Authorization": f"Bearer {access}"}).json()["devices"]
            assert len(devices) == 1 and devices[0]["online"]
            ws.send_json({"type": "heartbeat", "ts": NOW})
            assert ws.receive_json()["type"] == "heartbeat_ack"
            assert not pending.done()
        finally:
            resume.set()
        check(pending.result())


@pytest.mark.asyncio
async def test_body_slots_and_timeout_are_released(tmp_path, clock, monkeypatch):
    app = local(tmp_path, clock)
    first = httpx.ASGITransport(app=app, client=("2001:db8::1", 1))
    same = httpx.ASGITransport(app=app, client=("2001:db8::2", 1))
    other = httpx.ASGITransport(app=app, client=("192.0.2.21", 1))
    monkeypatch.setattr(reports, "MAX_BODIES", 2)
    monkeypatch.setattr(reports, "MAX_PER_SOURCE", 1)
    resume = asyncio.Event()

    async def slow(entered):
        yield b" "
        entered.set()
        await resume.wait()
        yield json.dumps(report()).encode()

    def api(transport):
        return httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=HEADERS)

    async with app.router.lifespan_context(app), api(first) as a, api(same) as b, api(other) as c:
        started, second = asyncio.Event(), asyncio.Event()
        one = asyncio.create_task(a.post(REPORTS, content=slow(started)))
        await started.wait()
        check(await b.post(DAYS, json=summary()), 503, "busy")
        two = asyncio.create_task(c.post(REPORTS, content=slow(second)))
        await second.wait()
        # 1곳의 상한만 올려도 전체 상한을 넘지는 못한다.
        monkeypatch.setattr(reports, "MAX_PER_SOURCE", 3)
        check(await b.post(REPORTS, json=report()), 503, "busy")
        resume.set()
        check(await one)
        check(await two)
        assert reports.BODY_TIMEOUT == 10
        with monkeypatch.context() as patch:
            patch.setattr(reports, "BODY_TIMEOUT", 0)
            resume.clear()
            check(await a.post(REPORTS, content=slow(started)), 408, "too_slow")
        check(await b.post(DAYS, json=summary()))


@pytest.mark.asyncio
async def test_the_relay_starts_without_waiting_for_the_store(tmp_path, clock, monkeypatch):
    app = local(tmp_path, clock)
    resume = threading.Event()
    prune = InsightsStore.prune

    def slow(self, now):
        resume.wait(20)
        return prune(self, now)

    monkeypatch.setattr(InsightsStore, "prune", slow)
    life = app.router.lifespan_context(app)
    try:
        async with asyncio.timeout(5):
            await life.__aenter__()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=HEADERS) as client:
            assert (await client.get("/healthz")).status_code == 200
            waiting = asyncio.create_task(client.get(MINE))
            await asyncio.sleep(0)
            assert not waiting.done()
            resume.set()
            assert check(await waiting) == EMPTY
    finally:
        resume.set()
    await life.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_a_failed_cleanup_is_tried_again_soon(tmp_path, clock, monkeypatch):
    app = local(tmp_path, clock)
    sleeps, ticks = asyncio.Queue(), asyncio.Queue()
    failures = [sqlite3.OperationalError("database is locked"), OSError(), insights_store.Refused(503, "busy")]
    prune, create = InsightsStore.prune, InsightsStore.__init__

    async def sleep(seconds):
        sleeps.put_nowait(seconds)
        await ticks.get()

    def sometimes(self, now):
        if failures:
            raise failures.pop()
        return prune(self, now)

    def locked(self, folder):
        monkeypatch.setattr(InsightsStore, "__init__", create)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(reports, "sleep", sleep)
    monkeypatch.setattr(InsightsStore, "prune", sometimes)
    monkeypatch.setattr(InsightsStore, "__init__", locked)
    async with app.router.lifespan_context(app):
        # 열지 못한 것까지 네 번이다. 그사이 온 요청은 저장소를 다시 연다.
        assert await sleeps.get() == 60
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=HEADERS) as client:
            check(await client.post(REPORTS, json=report()))
        for expected in (60, 60, 60, 3600):
            ticks.put_nowait(None)
            assert await sleeps.get() == expected


@pytest.mark.asyncio
async def test_hourly_cleanup_without_requests(tmp_path, clock, monkeypatch):
    app = local(tmp_path, clock)
    sleeps, ticks = asyncio.Queue(), asyncio.Queue()

    async def sleep(seconds):
        sleeps.put_nowait(seconds)
        await ticks.get()

    async def advance(age):
        clock.now = NOW + age
        ticks.put_nowait(None)
        assert await sleeps.get() == 3600

    monkeypatch.setattr(reports, "sleep", sleep)
    folder = tmp_path / "relay"
    async with app.router.lifespan_context(app):
        assert await sleeps.get() == 3600
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=HEADERS) as client:
            check(await client.post(REPORTS, json=report(title="left-until-a-year")))
            check(await client.post(DAYS, json=summary()))
        await advance(30 * DAY - 1)
        assert on_disk(folder, b"private-excerpt")
        await advance(30 * DAY)
        assert not on_disk(folder, b"private-excerpt")
        await advance(365 * DAY - 1)
        with database(tmp_path) as db:
            assert db.execute("SELECT excerpt FROM reports").fetchall() == [(None,)]
            assert db.execute("SELECT count(*) FROM days").fetchone() == (1,)
            assert db.execute("SELECT count(*) FROM day_writes").fetchone() == (0,)
        assert on_disk(folder, b"left-until-a-year")
        await advance(365 * DAY)
        assert not on_disk(folder, b"left-until-a-year")
        with database(tmp_path) as db:
            for table in ("installs", "reports", "days"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_what_has_expired_is_not_listed_before_the_cleanup(client, tmp_path, clock):
    """정리는 한 시간마다 돌고, 저장소를 열지 못하면 더 늦는다."""
    check(client.post(REPORTS, json=report()))
    check(client.post(DAYS, json=summary()))
    clock.now += 365 * DAY - 1
    mine = check(client.get(MINE))
    assert len(mine["reports"]) == len(mine["days"]) == 1
    clock.now += 1
    assert check(client.get(MINE)) == EMPTY
    with database(tmp_path) as db:
        assert db.execute("SELECT (SELECT count(*) FROM reports), (SELECT count(*) FROM days)").fetchone() == (1, 1)


def test_startup_expiry(tmp_path, clock):
    folder = tmp_path / "relay"
    with TestClient(local(tmp_path, clock), headers=HEADERS) as client:
        # secure_delete 는 연결마다 설정한다. 미리 채울 때도 실제로 쓰는 일꾼을 거친다.
        for n in range(300):
            clock.now = NOW - (29 - n // 10) * DAY
            check(client.post(REPORTS, json=report(n)))
        check(client.post(DAYS, json=summary()))
        with database(tmp_path) as db:
            assert db.execute("SELECT count(*) FROM reports").fetchone() == (300,)
        assert on_disk(folder, b"private-excerpt")
    clock.now += 365 * DAY
    with TestClient(local(tmp_path, clock), headers=HEADERS) as client:
        assert check(client.get(MINE)) == EMPTY
        assert not on_disk(folder, b"private-excerpt")


def test_only_verified_retries_return_the_source_slot(client):
    check(client.post(REPORTS, json=report()))
    for _ in range(31):
        check(client.post(REPORTS, headers={"X-Nabla-Install": f"{INSTALL.upper()}.{KEY}="}, json=report()))
    wrong = {"X-Nabla-Install": f"{INSTALL}.{cp.b64url_encode(b'z' * 32)}"}
    for _ in range(28):
        check(client.post(REPORTS, headers=wrong, json=report()), 403, "wrong_install_key")
    check(client.post(REPORTS, json=report(2)))
    check(client.post(REPORTS, json=report(3)), 429, "rate_limited")


def test_login_with_an_email_as_subject_is_not_stored(client, tmp_path, monkeypatch):
    async def email_subject(*args, **kwargs):
        return SimpleNamespace(user_id=ADMIN)

    monkeypatch.setattr(client.app.state.relay.auth, "verify_bearer_token", email_subject)
    check(client.post(REPORTS, headers={"Authorization": "Bearer fake"}, json=report()), 401, "sign_in_again")
    assert check(client.get(MINE)) == EMPTY
    assert not on_disk(tmp_path / "relay", ADMIN.encode())


def test_filling_the_store_closes_it_only_until_the_next_day(client, clock, monkeypatch, caplog):
    """한 사람이 하루의 몫을 다 채워도 다음 날 0시(UTC)에 다시 받는다."""
    monkeypatch.setattr(insights_store, "ROOM", 60 * 64 * 1024)
    big = dict(excerpt="x" * 16000)
    n = 1
    while (response := client.post(REPORTS, json=report(n, **big))).status_code == 200:
        n += 1
    assert n > 3
    check(response, 503, "full")
    assert response.headers["retry-after"] == "3600"
    check(client.post(DAYS, json=summary()), 503, "full")
    assert caplog.messages.count("The report store is full") == 1
    clock.now += 60
    check(client.post(REPORTS, json=report(n, **big)))
    check(client.post(DAYS, json=summary()))


def test_reports_without_an_account_leave_half_of_the_day(tmp_path, monkeypatch):
    """주소 몇 개로 하루를 채워도 로그인한 사람의 신고는 들어간다. 로그인한 것도 하루의 몫은 있다."""
    monkeypatch.setattr(insights_store, "ROOM", 60 * 64 * 1024)
    store = InsightsStore(tmp_path)

    def fill(account):
        for n in range(200):
            name = f"{account or 'nobody'}-{n}"
            try:
                store.save(name, b"k" * 32, account and name, NOW, body="x" * 4000, report_id=name)
            except insights_store.Refused as refused:
                assert refused.detail == "full"
                return n
        raise AssertionError("never full")

    signed_out = fill(None)
    signed_in = fill("ada")
    assert signed_out > 3 and signed_in >= signed_out // 2
    # 이미 받은 것에는 그대로 답하고, 새것은 더 받지 않는다.
    assert (fill(None), fill("ada")) == (signed_out, signed_in)
    store.close()


def test_a_long_flood_without_accounts_does_not_close_the_store(tmp_path, monkeypatch):
    """하루의 몫을 날마다 채워도 로그인한 신고와 받아들인 신고는 남고, 새 신고를 받을 자리가 있다."""
    monkeypatch.setattr(insights_store, "ROOM", 2 * 1024 * 1024)
    store = InsightsStore(tmp_path)
    digest = b"k" * 32
    with store.db as db:
        db.execute("INSERT INTO installs VALUES (?, ?)", (INSTALL, digest))
        db.executemany("INSERT INTO reports(id, install, user_id, received_at, body, state) VALUES (?, ?, ?, ?, ?, ?)", [
            (f"{state}-{user}", INSTALL, user, NOW - 90 * DAY, "x" * 4000, state)
            for state in ("new", "needs_person", "planned", "fixed", "closed") for user in (None, "ada")])
        db.executemany("INSERT INTO reports(id, install, received_at, body) VALUES (?, ?, ?, ?)",
                       [(f"flood-{n}", INSTALL, NOW - 60 * DAY + n, "x" * 4000) for n in range(600)])
        db.executemany("INSERT INTO days VALUES (?, ?, ?, ?, ?)",
                       [(INSTALL, "early", None, NOW - 90 * DAY, "{}"), (INSTALL, "mine", "ada", NOW - 90 * DAY, "{}")])
    with pytest.raises(insights_store.Refused, match="full"):
        store.save(INSTALL, digest, None, NOW, body="{}", report_id="next")
    store.prune(NOW)
    left = [i for i, in store.db.execute("SELECT id FROM reports ORDER BY received_at, rowid")]
    assert left[:8] == ["new-ada", "needs_person-None", "needs_person-ada", "planned-None", "planned-ada",
                        "fixed-None", "fixed-ada", "closed-ada"]
    assert left[8:] == [f"flood-{n}" for n in range(600 - len(left[8:]), 600)] and len(left) > 50
    assert [d for d, in store.db.execute("SELECT day FROM days")] == ["mine"]
    assert store._used() <= insights_store.ROOM * 3 // 4
    store.save(INSTALL, digest, None, NOW, body="{}", report_id="next")
    store.prune(NOW)
    assert store.db.execute("SELECT count(*) FROM reports").fetchone() == (len(left) + 1,)
    store.close()


def test_one_account_has_one_share_of_reports_a_day(tmp_path):
    store = InsightsStore(tmp_path)

    def send(n, user, install=None, now=NOW):
        return store.save(install or f"pc-{n // 10}", b"k" * 32, user, now, body="{}", report_id=f"rep-{user}-{n}")

    for n in range(30):
        send(n, "ada")
    with pytest.raises(insights_store.Refused, match="rate_limited"):
        send(30, "ada", "another-pc")
    send(0, "ada", "pc-0")  # 이미 받은 것을 다시 보내면 같은 답이다.
    send(1, "bob", "another-pc")
    send(2, None, "another-pc")
    send(30, "ada", "another-pc", NOW + DAY)
    store.close()


def test_empty_pages_do_not_count_against_the_cap(client, monkeypatch, tmp_path):
    with database(tmp_path) as db:
        db.execute("CREATE TABLE scratch (body BLOB)")
        db.execute("INSERT INTO scratch VALUES (zeroblob(262144))")
        db.execute("DROP TABLE scratch")
        db.commit()
        pages, = db.execute("PRAGMA page_count").fetchone()
        size, = db.execute("PRAGMA page_size").fetchone()
        assert db.execute("PRAGMA freelist_count").fetchone()[0] > 1
    monkeypatch.setattr(insights_store, "ROOM", (pages - 1) * size)
    check(client.post(REPORTS, json=report()))
