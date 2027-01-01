"""Agents 탭의 `Personal agents` 구역이 읽는 개요 - `GET /api/personal-agents?view=overview`(`reports.agent_overview`).

기준은 personal 연결이고(Personal agent 는 연결이 있어야 등록된 것이다) 묶인 에이전트 문서가 이름 · 서비스를 더한다. 이 파일이 잠그는 것:

1. 응답은 화면이 쓰는 아홉 칸(`reports.OVERVIEW_FIELDS`)뿐이다 - 열쇠 원문 · 해시 · `nck_` 접두 · API 토큰 · 작업 폴더 경로 · 담당 업무의 지시 · 허용 목록이 어디에도 없다.
   (열쇠 저장소에 해시가 실제로 있는 상태에서 잰다 - 그렇지 않으면 "없다" 가 아무것도 증명하지 못한다.)
2. 읽기만 한다 - 불러도 `inbox/` · `config/` 의 어느 파일도 바뀌거나 생기지 않는다(색인을 만들지 않는다).
3. 상태(`active` · `reporting_off` · `revoked`) · 권한 상한 · 서비스 · 마지막 보고가 연결 · 에이전트 문서 · 보고 파일에서 맞게 읽힌다. 마지막 보고는 담당 업무 없이 보낸
   보고도 세고 남의 보고를 세지 않으며, 달 폴더를 새것부터 훑다가 모든 에이전트를 찾으면 멈춘다.
4. 손으로 고친 파일은 오류가 아니라 폴백으로 읽힌다(달력에 없는 보고 시각은 그 보고만 건너뛴다). 모르는 `view` · 틀린 `connection` 은 값을 되비추지 않는 400 이다.
6. 묶인 에이전트가 없는 철회된 연결은 싣지 않는다(D634 - 지운 Personal agent 의 연결이다). `registered` 는 에이전트 문서가 묶였는가, `runtime_agent` 는 그 문서의 로스터 id 다.
5. 선택자 없는 목록(다리의 `get_duties` 가 쓴다)은 그대로다. 열쇠로 부르는 쪽은 자기 연결 하나만 받는다(새 경로가 아니라 이미 열쇠 허용표에 있는 라우트라 표는 그대로다).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, audit, connection_contact, connection_keys, reports, tasks
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _optional import needs_seed_roster

A, B = "grok-bot", "hermes-jason"
T0 = datetime(2026, 10, 20, 9, 0, 0, tzinfo=timezone.utc)
SECRET_INSTRUCTION = "CONFIDENTIAL-DUTY-INSTRUCTION find five leads"
DUTY = {"id": "daily", "title": "Daily leads", "instructions": SECRET_INSTRUCTION, "cadence": "P1D"}


# ── 도우미 ───────────────────────────────────────────────────────────────
def human() -> dict:
    """사람이 하는 일의 자격 - 전역 토큰(conftest 가 환경에 두는 시험용 가짜)."""
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def connection(conn_id, *, service="grok-bot", max_permission="plan", can=None, roots=()):
    body = {"kind": "personal", "service": service,
            "allow": {"agents": ["codex"], "max_permission": max_permission, "workspace_roots": [str(r) for r in roots]}}
    if can is not None:
        body["can"] = can
    return tasks.put_connection(conn_id, body)


def agent(agent_id, conn_id, *, name="Grok Bot", service="grok-bot", duties=None):
    return reports.put_agent(agent_id, {"name": name, "service": service, "connection": conn_id,
                                        "duties": [] if duties is None else duties}, now=T0)


def report(conn_id, key, now, *, duty=None):
    body = {"connection": conn_id, "report_key": key, "title": "Title", "body": "Body", **({"duty": duty} if duty else {})}
    return reports.submit_report(body, now=now)[0]


def overview(client, **params):
    return client.get("/api/personal-agents", params={"view": "overview", **params})


def rows_by_connection(client, **params):
    response = overview(client, **params)
    assert response.status_code == 200, response.text
    return {row["connection"]: row for row in response.json()["personal_agents"]}


def snapshot(root):
    """`inbox/` 와 `config/` 아래 모든 파일의 (경로, 크기, 수정 시각) - 읽기가 아무것도 쓰지 않았음을 전후 비교로 잰다."""
    audit.flush()
    return sorted((p.relative_to(root).as_posix(), p.stat().st_size, p.stat().st_mtime_ns)
                  for top in ("inbox", "config") if (root / top).is_dir() for p in (root / top).rglob("*") if p.is_file())


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """registry 사본 · tmp 뿌리 · mock - run 은 하나도 뜨지 않는다(시작을 가로챈다)."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setattr(RunManager, "start", lambda self, *a, **k: pytest.fail("a read must never start a run"))
    return SimpleNamespace(root=tmp_path)


@pytest.fixture
def client(hub):
    with TestClient(create_app()) as c:
        yield c


# ── 무엇이 실리는가 ───────────────────────────────────────────────────────
def test_only_personal_connections_are_listed_and_the_row_is_exactly_the_allowlisted_fields(hub, client):
    tasks.put_connection("local-one", {"kind": "local", "service": "claude", "allow": {"agents": ["codex"]}})
    tasks.put_connection("service-one", {"kind": "service", "service": "chatgpt", "allow": {"agents": ["codex"]}})
    connection(A)
    agent("grok-bot-ops", A, name="Grok Bot")
    response = overview(client)
    assert response.status_code == 200
    assert list(response.json()) == ["personal_agents"]
    [row] = response.json()["personal_agents"]
    assert tuple(row) == reports.OVERVIEW_FIELDS                       # 칸의 이름과 순서가 계약이다 - 늘리려면 이 시험과 화면을 같이 고친다
    assert row == {"id": "grok-bot-ops", "name": "Grok Bot", "service": "grok-bot", "connection": A, "status": "active",
                   "max_permission": "plan", "last_report_at": None, "last_contact_at": None, "last_check_at": None,
                   "checks_every_seconds": None, "registered": True, "runtime_agent": None}


def test_a_connection_without_a_personal_agent_still_lists_with_its_id_as_the_name(hub, client):
    connection("lonely", service="chatgpt")                           # `connections add` 만 하고 `personal add` 는 아직이다
    assert rows_by_connection(client)["lonely"] == {"id": "lonely", "name": "lonely", "service": "chatgpt", "connection": "lonely",
                                                    "status": "active", "max_permission": "plan", "last_report_at": None,
                                                    "last_contact_at": None, "last_check_at": None, "checks_every_seconds": None,
                                                    "registered": False, "runtime_agent": None}


def test_the_agent_service_wins_over_the_connection_service_and_the_cap_is_the_connections(hub, client):
    connection(B, service="chatgpt", max_permission="edits")
    agent("jason", B, name="Jason", service="hermes")
    row = rows_by_connection(client)[B]
    assert (row["id"], row["name"], row["service"], row["max_permission"]) == ("jason", "Jason", "hermes", "edits")


def test_status_follows_the_connection_and_rows_sort_active_first_then_by_name(hub, client):
    connection("bravo"), agent("bravo-bot", "bravo", name="bravo")
    connection("alpha"), agent("alpha-bot", "alpha", name="Alpha")
    connection("quiet"), agent("quiet-bot", "quiet", name="Quiet")
    tasks.put_connection("quiet", {"kind": "personal", "service": "grok-bot", "can": {"report": False, "delegate": False},
                                   "allow": {"agents": ["codex"]}})     # 사람이 보고를 껐다
    connection("gone"), agent("gone-bot", "gone", name="Aardvark")
    tasks.revoke_connection("gone")
    rows = overview(client).json()["personal_agents"]
    assert [(r["connection"], r["status"]) for r in rows] == [("alpha", "active"), ("bravo", "active"),
                                                              ("quiet", "reporting_off"), ("gone", "revoked")]
    assert set(reports.OVERVIEW_STATUSES) == {r["status"] for r in rows}


def test_a_revoked_connection_without_an_agent_is_not_listed_but_a_revoked_agent_still_is(hub, client):
    """D634 - 지운 Personal agent 의 연결(등록 없음 · 철회됨)은 끊길 에이전트가 없어 구역에서 사라진다. 등록이 남은 철회는 `revoked` 로 그대로 선다."""
    connection("removed")                                              # 등록 없이 철회 - `remove_agent` 가 남기는 꼴
    tasks.revoke_connection("removed")
    connection("waiting")                                              # 등록 전이고 철회하지 않았다 - 계속 선다
    connection("gone"), agent("gone-bot", "gone", name="Gone")
    tasks.revoke_connection("gone")
    rows = rows_by_connection(client)
    assert sorted(rows) == ["gone", "waiting"]
    assert (rows["gone"]["status"], rows["gone"]["registered"]) == ("revoked", True)
    assert (rows["waiting"]["status"], rows["waiting"]["registered"]) == ("active", False)
    assert rows_by_connection(client, connection="removed") == {}
    assert tasks.get_connection("removed")["revoked_at"]               # 연결 자체는 남아 있다(Settings · CLI 가 보인다)


@needs_seed_roster
def test_the_runtime_agent_is_the_registered_roster_id(hub, client):
    connection(B), reports.put_agent("jason", {"name": "Jason", "service": "hermes", "connection": B, "runtime_agent": "hermes"}, now=T0)
    assert rows_by_connection(client)[B]["runtime_agent"] == "hermes"


# ── 마지막 보고 ───────────────────────────────────────────────────────────
def test_the_last_report_is_the_newest_of_that_agent_including_a_report_without_a_duty(hub, client):
    connection(A), agent("grok-bot-ops", A, duties=[DUTY])
    connection(B), agent("jason", B, name="Jason", service="hermes")
    report(A, "k1", T0, duty="daily")
    report(A, "k2", T0 + timedelta(hours=3))                           # 담당 업무 없이 보낸 보고도 센다 - 그게 A 의 가장 새 보고다
    report(B, "k3", T0 + timedelta(hours=5))                           # 더 새롭지만 남의 보고다
    rows = rows_by_connection(client)
    assert rows[A]["last_report_at"] == "2026-10-20T12:00:00Z"
    assert rows[B]["last_report_at"] == "2026-10-20T14:00:00Z"


def test_an_agent_that_never_reported_has_no_last_report(hub, client):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    report(B, "k", T0)
    rows = rows_by_connection(client)
    assert rows[A]["last_report_at"] is None and rows[B]["last_report_at"] == "2026-10-20T09:00:00Z"


def test_the_scan_stops_at_the_first_month_that_holds_every_agent_and_goes_on_when_one_is_missing(hub, client, monkeypatch):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    aug, oct_ = datetime(2026, 8, 31, 22, 0, 0, tzinfo=timezone.utc), datetime(2026, 10, 1, 1, 0, 0, tzinfo=timezone.utc)
    report(A, "old", aug)
    report(A, "new-a", oct_)
    report(B, "new-b", oct_ + timedelta(hours=1))
    read = []
    original = reports._read_obj

    def recording(path):
        read.append(getattr(getattr(path, "parent", None), "name", None))      # 어느 폴더의 파일을 열었나 - 달 폴더(`2026-08`)의 이름
        return original(path)

    monkeypatch.setattr(reports, "_read_obj", recording)
    rows = rows_by_connection(client)
    assert rows[A]["last_report_at"] == "2026-10-01T01:00:00Z" and rows[B]["last_report_at"] == "2026-10-01T02:00:00Z"
    assert "2026-08" not in read and "2026-10" in read                  # 둘 다 10월에서 찾았으니 8월 폴더는 열지 않았다
    read.clear()
    connection("late-comer"), agent("late-bot", "late-comer", name="Late")
    rows = rows_by_connection(client)
    assert "2026-08" in read and rows["late-comer"]["last_report_at"] is None   # 보고가 없는 에이전트가 있으면 끝까지 훑는다


def test_unreadable_report_files_are_skipped_not_fatal(hub, client):
    connection(A), agent("grok-bot-ops", A)
    report(A, "k", T0)
    month = hub.root / "inbox" / "reports" / "2026-10"
    month.mkdir(parents=True, exist_ok=True)
    (month / ("rpt_" + "0" * 32 + ".json")).write_text("{not json", encoding="utf-8")
    atomic_io.write_json(month / ("rpt_" + "1" * 32 + ".json"), {"id": "rpt_" + "2" * 32, "personal_agent": "grok-bot-ops",
                                                                 "received_at": "2099-01-01T00:00:00Z"})   # 파일 이름과 id 가 다르다 - 믿지 않는다
    atomic_io.write_json(month / ("rpt_" + "3" * 32 + ".json"), {"id": "rpt_" + "3" * 32, "personal_agent": ["x"], "received_at": 7})
    assert rows_by_connection(client)[A]["last_report_at"] == "2026-10-20T09:00:00Z"


# 꼴(`YYYY-MM-DDTHH:MM:SSZ`)은 맞지만 달력에 없는 시각 - 손으로 고친 보고 파일에서만 나온다. 꼴만 보는 정규식을 지나 `strptime` 에서 ValueError 가 난다
IMPOSSIBLE_DATES = ("2026-02-30T09:00:00Z", "2026-13-01T09:00:00Z", "2026-10-20T24:00:00Z", "2026-10-20T09:60:00Z",
                    "2026-10-20T09:00:61Z", "0000-01-01T00:00:00Z")


def stray_report(root, agent_id, received_at, *, digit):
    """이름과 id 가 맞는 보고 파일 하나를 손으로 만든다 - `received_at` 만 틀리다. 이 파일은 스캔이 열어 보는 달 폴더(2026-10)에 놓인다."""
    month = root / "inbox" / "reports" / "2026-10"
    month.mkdir(parents=True, exist_ok=True)
    name = "rpt_" + digit * 32
    atomic_io.write_json(month / f"{name}.json", {"id": name, "personal_agent": agent_id, "received_at": received_at})


@pytest.mark.parametrize("received_at", IMPOSSIBLE_DATES)
def test_an_impossible_date_on_the_agents_own_report_is_skipped_and_the_section_still_loads(hub, client, received_at):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    report(A, "k", T0)
    stray_report(hub.root, "grok-bot-ops", received_at, digit="4")        # 그 에이전트 자신의 보고다 - 거를 수 없고 읽다가 건너뛰어야 한다
    report(B, "k2", T0 + timedelta(hours=1))
    rows = rows_by_connection(client)                                     # 200 이다 - 이 한 건 때문에 구역 전체가 사라지지 않는다
    assert rows[A]["last_report_at"] == "2026-10-20T09:00:00Z"            # 건너뛰고 같은 에이전트의 진짜 마지막 보고를 읽는다
    assert rows[B]["last_report_at"] == "2026-10-20T10:00:00Z"


def test_an_agent_whose_only_report_has_an_impossible_date_reads_as_never_reported(hub, client):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    stray_report(hub.root, "grok-bot-ops", IMPOSSIBLE_DATES[0], digit="4")
    report(B, "k", T0)
    rows = rows_by_connection(client)
    assert (rows[A]["status"], rows[A]["last_report_at"]) == ("active", None)
    assert rows[B]["last_report_at"] == "2026-10-20T09:00:00Z"


@pytest.mark.parametrize("received_at", IMPOSSIBLE_DATES)
def test_an_impossible_date_on_an_unrelated_report_is_not_even_parsed(hub, client, monkeypatch, received_at):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    report(A, "k", T0)
    stray_report(hub.root, "jason", received_at, digit="5")               # 요청에 들지 않은 에이전트(연결 B)
    stray_report(hub.root, "ghost-agent", received_at, digit="6")         # 등록조차 안 된 id
    parsed = []
    original = reports.parse_stamp

    def recording(text):
        parsed.append(text)
        return original(text)

    monkeypatch.setattr(reports, "parse_stamp", recording)
    rows = rows_by_connection(client, connection=A)
    assert list(rows) == [A] and rows[A]["last_report_at"] == "2026-10-20T09:00:00Z"
    assert received_at not in parsed                                      # 터진 것을 잡아 넘기는 것과 별개로 - 남의 보고는 시각을 읽기 전에 거른다


# ── 비밀이 없다 · 쓰지 않는다 ─────────────────────────────────────────────
def test_the_response_carries_no_key_material_token_path_or_duty_text(hub, client):
    workspace = hub.root / "secret-workspace-folder"
    workspace.mkdir()
    connection(A, roots=[workspace]), agent("grok-bot-ops", A, duties=[DUTY])
    raw = connection_keys.issue(A)["key"]
    digest = hashlib.sha256(raw.encode("ascii")).hexdigest()
    report(A, "k", T0, duty="daily")
    store = connection_keys.store_path().read_text(encoding="utf-8")
    assert digest in store and raw not in store                         # 해시는 디스크에 있다 - 아래의 "없다" 가 의미를 갖는 전제
    response = overview(client)
    assert response.status_code == 200
    for secret in (raw, digest, connection_keys.PREFIX, os.environ["NABLA_API_TOKEN"], str(workspace), workspace.name,
                   SECRET_INSTRUCTION, "instructions", "duties", "workspace_roots", "auto_accept", "sha256"):
        assert secret not in response.text, secret
    assert all(set(row) == set(reports.OVERVIEW_FIELDS) for row in response.json()["personal_agents"])
    assert "grok-bot-ops" in response.text                              # 반대편 대조 - 실리는 것은 실린다


def test_reading_the_overview_writes_nothing(hub, client):
    connection(A), agent("grok-bot-ops", A, duties=[DUTY])
    connection_keys.issue(A)
    report(A, "k", T0, duty="daily")
    (hub.root / "inbox" / "report-index" / f"recent-{A}.json").unlink(missing_ok=True)      # 색인이 없어도 읽기가 만들지 않는다
    before = snapshot(hub.root)
    assert before and overview(client).status_code == 200
    assert snapshot(hub.root) == before


# ── 입력 · 손으로 고친 파일 ───────────────────────────────────────────────
def test_an_unknown_view_or_a_malformed_connection_is_a_400_that_does_not_echo(hub, client):
    for params in ({"view": "everything-secret"}, {"view": ""}):
        response = client.get("/api/personal-agents", params=params)
        assert response.status_code == 400 and "everything-secret" not in response.text, params
    response = overview(client, connection="Bad_ID")
    assert response.status_code == 400 and "Bad_ID" not in response.text


def test_the_connection_filter_narrows_the_overview(hub, client):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    assert list(rows_by_connection(client)) == [A, B]
    assert list(rows_by_connection(client, connection=B)) == [B]
    assert rows_by_connection(client, connection="nobody") == {}


def test_hand_edited_files_fall_back_instead_of_failing(hub, client):
    connection(A), agent("grok-bot-ops", A)
    doc = json.loads(tasks.connection_path(A).read_text(encoding="utf-8"))
    doc.update(service="BAD SERVICE", can=["not", "a", "dict"], allow={"max_permission": 123})
    atomic_io.write_json(tasks.connection_path(A), doc)
    person = json.loads(reports.agent_path("grok-bot-ops").read_text(encoding="utf-8"))
    person.update(name=42, service=["list"], runtime_agent="NOT AN ID")
    atomic_io.write_json(reports.agent_path("grok-bot-ops"), person)
    assert rows_by_connection(client)[A] == {"id": "grok-bot-ops", "name": A, "service": "other", "connection": A,
                                             "status": "reporting_off", "max_permission": None, "last_report_at": None,
                                             "last_contact_at": None, "last_check_at": None, "checks_every_seconds": None,
                                             "registered": True, "runtime_agent": None}


def test_the_plain_listing_that_the_bridge_reads_is_unchanged(hub, client):
    connection(A), agent("grok-bot-ops", A, duties=[DUTY])
    [doc] = client.get("/api/personal-agents", params={"connection": A}).json()["personal_agents"]
    assert doc["id"] == "grok-bot-ops" and doc["duties"][0]["instructions"] == SECRET_INSTRUCTION
    assert "status" not in doc and "last_report_at" not in doc and "max_permission" not in doc


# ── 열쇠로 부르는 쪽 ──────────────────────────────────────────────────────
@pytest.mark.no_api_auth
def test_a_connection_key_gets_only_its_own_row_and_only_while_reporting_is_on(hub):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    with TestClient(create_app()) as client:
        key = client.post(f"/api/connections/{A}/key", headers=human()).json()["key"]
        sent = {connection_keys.HEADER: key}
        own = client.get("/api/personal-agents", params={"view": "overview", "connection": A}, headers=sent)
        assert own.status_code == 200 and [r["connection"] for r in own.json()["personal_agents"]] == [A]
        assert key not in own.text
        for params in ({"view": "overview", "connection": B}, {"view": "overview"}):              # 남의 연결 · 연결을 안 밝힌 요청
            refused = client.get("/api/personal-agents", params=params, headers=sent)
            assert refused.status_code == 403 and refused.json()["detail"] == connection_keys.WRONG_CONNECTION, params
        tasks.put_connection(A, {"kind": "personal", "service": "grok-bot", "can": {"report": False}, "allow": {"agents": ["codex"]}})
        off = client.get("/api/personal-agents", params={"view": "overview", "connection": A}, headers=sent)
        assert off.status_code == 403 and off.json()["detail"] == connection_keys.NOT_ENABLED       # 보고를 끄면 다음 요청부터 닫힌다


@pytest.mark.no_api_auth
def test_the_overview_needs_a_credential(hub):
    connection(A), agent("grok-bot-ops", A)
    with TestClient(create_app()) as client:
        assert client.get("/api/personal-agents", params={"view": "overview"}).status_code == 401


# ── 마지막 연락(`last_contact_at` · `GET /api/connections` `contacts`) ─────
def test_last_contact_tracks_any_tool_call_and_throttles_writes_to_once_per_minute(hub, client):
    connection(A), agent("grok-bot-ops", A)
    assert rows_by_connection(client)[A]["last_contact_at"] is None
    assert client.get("/api/connections").json()["contacts"] == {}

    assert connection_contact.touch(A, now=T0) is True
    store = connection_contact.store_path(hub.root)
    assert json.loads(store.read_text(encoding="utf-8")) == {"schema": 1, "contacts": {A: "2026-10-20T09:00:00Z"}}
    # 1분 안의 반복 호출은 디스크를 다시 쓰지 않는다
    assert connection_contact.touch(A, now=T0 + timedelta(seconds=30)) is False
    assert json.loads(store.read_text(encoding="utf-8"))["contacts"][A] == "2026-10-20T09:00:00Z"
    # 1분이 지나면 새 시각을 덮어쓴다. 더 오래된 시각은 되돌리지 않는다
    assert connection_contact.touch(A, now=T0 + timedelta(seconds=60)) is True
    assert connection_contact.touch(A, now=T0) is False
    assert json.loads(store.read_text(encoding="utf-8"))["contacts"][A] == "2026-10-20T09:01:00Z"

    row = rows_by_connection(client)[A]
    assert row["last_report_at"] is None
    assert row["last_contact_at"] == "2026-10-20T09:01:00Z"

    listed = client.get("/api/connections").json()
    assert listed["contacts"] == {A: "2026-10-20T09:01:00Z"}
    assert "last_contact_at" not in listed["connections"][0]          # 연결 문서 자체는 바꾸지 않아 PUT 왕복이 깨지지 않는다


def test_last_contact_combines_pc_home_pa_wake_audit_and_reports(hub, client):
    connection(A), agent("grok-bot-ops", A)
    connection(B), agent("jason", B, name="Jason")
    connection("wake-only"), agent("wake-bot", "wake-only", name="Wake Bot")
    connection("audit-bot"), agent("audit-agent", "audit-bot", name="Audit Bot")
    connection("pc-home"), agent("home-bot", "pc-home", name="PC Home")

    # 1) PC Home callers.json — 호출자 id 와 pc-home 연결 모두에 반영된다
    callers_path = hub.root / "config" / "pc-home" / "callers.json"
    callers_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(callers_path, {
        A: {"id": A, "gateway_name": "Grok Bot", "last_seen_at": "2026-10-20T10:00:00Z"},
    })

    # 2) pa-wake state.json — woke_at 만 있으면 연락이 아니고 answered_at 만 센다
    wake_path = hub.root / "config" / "pa-wake" / "state.json"
    wake_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(wake_path, {
        "schema": 1,
        "webhooks": {},
        "subscriptions": {},
        "hosts": {},
        "verified": {},
        "activity": {
            "wake-only": {"woke_at": "2026-10-20T11:00:00Z"},
            B: {"woke_at": "2026-10-20T11:00:00Z", "answered_at": "2026-10-20T11:05:00Z"},
        },
    })

    # 3) audit mcp.call — ok=true 만 연락으로 세고 거절(ok=false)은 세지 않는다
    audit_day = hub.root / "audit" / "2026-10-20.jsonl"
    audit_day.parent.mkdir(parents=True, exist_ok=True)
    audit_day.write_text(
        "\n".join([
            json.dumps({"ts": "2026-10-20T12:00:00.250Z", "kind": "mcp.call", "connection": "wake-only",
                        "detail": json.dumps({"tool": "workspace_overview", "ok": False})}),
            json.dumps({"ts": "2026-10-20T12:10:00.500Z", "kind": "mcp.call", "connection": "audit-bot",
                        "detail": json.dumps({"tool": "workspace_overview", "ok": True})}),
        ]) + "\n",
        encoding="utf-8",
    )

    # 4) 보고가 더 늦으면 agent_overview 가 보고 시각을 취한다
    report(A, "k1", datetime(2026, 10, 20, 13, 0, 0, tzinfo=timezone.utc))

    # 손상된 connection-contact.json 이 있어도 나머지가 그대로 읽힌다
    store = connection_contact.store_path(hub.root)
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("{corrupt", encoding="utf-8")

    rows = rows_by_connection(client)
    assert rows[A]["last_contact_at"] == "2026-10-20T13:00:00Z"
    assert rows[B]["last_contact_at"] == "2026-10-20T11:05:00Z"
    assert rows["wake-only"]["last_contact_at"] is None
    assert rows["audit-bot"]["last_contact_at"] == "2026-10-20T12:10:00Z"
    assert rows["pc-home"]["last_contact_at"] == "2026-10-20T10:00:00Z"


def test_the_audit_history_is_scanned_once_per_process(hub, client, monkeypatch):
    """한 번도 부른 적 없는 비서가 있어도 화면이 읽을 때마다 감사 파일을 다시 훑지 않는다. 훑은 뒤의 부름은 `touch` 가 적은 것으로 보인다."""
    connection(A), agent("grok-bot-ops", A)
    connection("never"), agent("never-bot", "never", name="Never")
    audit_dir = hub.root / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)

    def call(ts, ok):
        return json.dumps({"ts": ts, "kind": "mcp.call", "connection": A, "detail": json.dumps({"tool": "check_inbox", "ok": ok})})

    (audit_dir / "2026-10-18.jsonl").write_text(call("2026-10-18T08:00:00.000Z", True) + "\n", encoding="utf-8")
    (audit_dir / "2026-10-19.jsonl").write_text(
        "\n".join([call("2026-10-19T08:00:00.000Z", True), call("2026-10-19T09:00:00.000Z", True), call("2026-10-19T10:00:00.000Z", False)]) + "\n",
        encoding="utf-8")
    scans = []
    scan = connection_contact._scan_audit
    monkeypatch.setattr(connection_contact, "_scan_audit", lambda root: scans.append(root) or scan(root))
    connection_contact.clear_cache()

    for _ in range(3):
        rows = rows_by_connection(client)
        assert rows[A]["last_contact_at"] == "2026-10-19T09:00:00Z"        # 거절된 마지막 부름이 아니라 성공한 마지막 부름
        assert rows["never"]["last_contact_at"] is None
    assert len(scans) == 1

    assert connection_contact.touch(A, now=T0) is True
    assert rows_by_connection(client)[A]["last_contact_at"] == "2026-10-20T09:00:00Z"
    assert len(scans) == 1
