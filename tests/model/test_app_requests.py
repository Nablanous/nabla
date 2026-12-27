"""앱 연결 요청 기록(`backend/app_requests.py`, Apps — agent-apps-gallery PRD §5.1 · §5.3 · §6.1) — 꼴 · 합치기 · 상한 · 만료 · 상태 전이 · 끊기 뒤의 정리.

요청은 대기 기록 하나일 뿐이다. 여기서는 기록만 잰다 — 승인 · 로그인 · 라우트의 문은 `tests/surface/test_app_access_api.py` 가 잰다. 데이터 뿌리는 시험마다의 tmp 다.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from backend import app_requests, atomic_io, audit

NOW = datetime(2026, 10, 24, 9, 0, 0, tzinfo=timezone.utc)
CHAT = {"kind": "chat", "chat_id": "chat-1"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def make(root, *, agent="alpha", app="linear", by="agent:alpha", origin=CHAT, access="write", scopes=None, reason="Read the sprint board",
         now=NOW):
    return app_requests.create(agent_id=agent, app=app, origin=origin, requested_by=by, access=access, scopes=scopes, reason=reason,
                               root=root, now=now)


def audit_rows(root, kind=None):
    audit.flush()
    rows = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if kind is None or row["kind"] == kind]


# ── 만들기 ───────────────────────────────────────────────────────────────────

def test_a_request_is_one_pending_record_with_no_place_for_a_value(root):
    out = make(root)
    doc = out["request"]
    assert out["merged"] is False and doc["state"] == "pending" and doc["id"].startswith("apr_")
    assert set(doc) == {"schema", "id", "agent_id", "app", "scopes", "access", "reason", "origin", "requested_by", "state",
                        "created_at", "expires_at", "updated_at"}
    assert doc["created_at"] == "2026-10-24T09:00:00Z" and doc["expires_at"] == "2026-10-25T09:00:00Z"
    stored = json.loads((root / "config" / "apps" / "requests" / f"{doc['id']}.json").read_text(encoding="utf-8"))
    assert stored == doc
    request_audit = audit_rows(root, "apps.request")
    assert len(request_audit) == 1 and json.loads(request_audit[0]["detail"])["reason"] == "Read the sprint board"


def test_a_read_only_call_gets_the_read_scope_and_nothing_else(root):
    """읽기 호출이 낸 요청은 범위가 `["read"]` 로 고정된다 — 쓰기 범위를 적어도, 접근 수준을 모르는 값으로 적어도(§5.3)."""
    for index, access in enumerate(("read", None, "edit", "full", "", 1)):
        out = make(root, access=access, scopes=["read", "write"], by=f"agent:caller{index}")
        assert out["merged"] is False and out["request"]["access"] == "read" and out["request"]["scopes"] == ["read"], access


def test_a_write_request_takes_only_the_scopes_the_catalog_declares(root):
    assert make(root, scopes=["read", "write"])["request"]["scopes"] == ["read", "write"]
    assert make(root, app="slack", scopes=None)["request"]["scopes"] == ["search:read.public", "channels:history", "channels:read"]
    for bad in (["admin"], "read", [1], ["read"] * 101):
        with pytest.raises(app_requests.RequestError):
            make(root, app="notion", scopes=bad, by="agent:beta")


def test_only_catalog_apps_that_are_available_can_be_requested(root):
    with pytest.raises(app_requests.RequestError) as unknown:
        make(root, app="no-such-app")
    assert unknown.value.status == 404
    with pytest.raises(app_requests.RequestError) as blocked:
        make(root, app="vercel")
    assert blocked.value.status == 409 and "Vercel" in str(blocked.value)
    assert not (root / "config" / "apps" / "requests").exists() or not list((root / "config" / "apps" / "requests").glob("*.json"))


@pytest.mark.parametrize("origin, by", [
    ({"kind": "chat"}, "agent:alpha"),
    ({"kind": "chat", "chat_id": "../x"}, "agent:alpha"),
    ({"kind": "run", "run_id": "r1"}, "agent:alpha"),
    ({"kind": "run", "run_id": "r1", "node": "../n"}, "agent:alpha"),
    ({"kind": "connection", "connection_id": "dot"}, "connection:grok"),
    ({"kind": "connection", "connection_id": "dot"}, "agent:dot"),
    ({"kind": "apps_tab"}, "agent:alpha"),
    ({"kind": "chat", "chat_id": "c1", "extra": 1}, "agent:alpha"),
    ({"kind": "email"}, "agent:alpha"),
    (CHAT, "alpha"),
    (CHAT, "agent:Alpha"),
    (CHAT, "connection:dot"),
])
def test_an_origin_and_a_requester_must_have_their_exact_shape(root, origin, by):
    with pytest.raises(app_requests.RequestError):
        make(root, origin=origin, by=by)


def test_a_reason_is_plain_text_under_the_limit(root):
    assert make(root, reason=None)["request"]["reason"] == ""
    for bad in ("x" * 2001, "line\x00", "bell\x07", 7):
        with pytest.raises(app_requests.RequestError):
            make(root, reason=bad, by="agent:gamma")
    assert make(root, reason="two\nlines\tand a tab", by="agent:delta")["request"]["reason"] == "two\nlines\tand a tab"


# ── 합치기 · 상한 ───────────────────────────────────────────────────────────

def test_the_same_pending_request_is_merged_not_repeated(root):
    first = make(root)
    again = make(root, reason="Another reason")
    assert again["merged"] is True and again["request"]["id"] == first["request"]["id"]
    assert again["request"]["reason"] == "Read the sprint board"           # 있던 요청이 이긴다
    assert len(app_requests.list_requests(root=root, now=NOW)) == 1
    assert len(audit_rows(root, "apps.request")) == 1
    # 다른 앱 · 다른 대상 · 다른 요청자는 따로다
    make(root, app="notion")
    make(root, agent="beta")
    make(root, by="agent:beta")
    assert len(app_requests.list_requests(root=root, now=NOW)) == 4


def test_a_requester_can_have_five_requests_waiting_and_no_more(root):
    apps = ["github", "slack", "notion", "linear", "google-drive", "supabase"]
    for app in apps[:5]:
        make(root, app=app)
    with pytest.raises(app_requests.RequestError) as caught:
        make(root, app=apps[5])
    assert caught.value.status == 429
    assert make(root, app=apps[5], by="agent:beta")["merged"] is False      # 다른 요청자는 따로 센다
    assert make(root, app="github")["merged"] is True                        # 이미 기다리는 요청은 합쳐진다(상한과 무관)
    first = app_requests.list_requests(root=root, requested_by="agent:alpha", now=NOW)[-1]
    app_requests.deny(first["id"], by={"by": "session", "session": "abcdef0123"}, root=root, now=NOW)
    assert make(root, app=apps[5])["merged"] is False                        # 결정이 나면 자리가 빈다


def test_two_threads_asking_the_same_thing_make_one_record(root):
    """요청 폴더의 잠금이 합치기를 지킨다 — 서버와 다리(별도 프로세스)가 같은 잠금 파일을 쓴다."""
    results, start = [], threading.Barrier(8)

    def ask():
        start.wait()
        results.append(make(root)["request"]["id"])

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(results) == 8 and len(set(results)) == 1
    assert len(list((root / "config" / "apps" / "requests").glob("apr_*.json"))) == 1


# ── 만료 ─────────────────────────────────────────────────────────────────────

def test_a_pending_request_expires_after_a_day_when_it_is_read(root):
    doc = make(root)["request"]
    assert app_requests.get(doc["id"], root=root, now=NOW + timedelta(hours=23))["state"] == "pending"
    late = NOW + timedelta(hours=24, seconds=1)
    assert app_requests.get(doc["id"], root=root, now=late)["state"] == "expired"
    assert len(audit_rows(root, "apps.expire")) == 1
    with pytest.raises(app_requests.RequestError) as caught:
        app_requests.approve(doc["id"], session="s", root=root, now=late)
    assert caught.value.status == 409 and str(caught.value) == app_requests.EXPIRED_TEXT
    assert app_requests.pending_count(root=root, now=late) == 0
    assert make(root, now=late)["merged"] is False                            # 만료된 요청은 합치지 않는다


def test_an_approved_request_does_not_expire(root):
    doc = make(root)["request"]
    app_requests.approve(doc["id"], session="s", root=root, now=NOW)
    assert app_requests.get(doc["id"], root=root, now=NOW + timedelta(days=3))["state"] == "approved"


def test_records_written_by_the_apps_tab_are_read_too(root):
    """백엔드 바탕(`app_connections.add`)이 쓰는 요청 — `schema` · `access` 칸이 없고 기한은 `+00:00` 꼴이다. 같은 기록으로 읽는다(PRD §3.3)."""
    folder = root / "config" / "apps" / "requests"
    request_id = "apr_" + "1" * 32
    atomic_io.write_json(folder / f"{request_id}.json", {
        "id": request_id, "agent_id": "alpha", "app": "github", "scopes": [], "reason": "", "origin": {"kind": "apps_tab"},
        "requested_by": "session", "state": "approved", "created_at": "2026-10-24T08:00:00.123456Z",
        "expires_at": "2026-10-25T08:00:00.123456+00:00", "decided_by": "abcdef01"})
    doc = app_requests.get(request_id, root=root, now=NOW + timedelta(days=2))
    assert doc["state"] == "approved" and doc["requested_by"] == "session"
    assert [row["id"] for row in app_requests.list_requests(root=root, now=NOW)] == [request_id]
    assert app_requests.finish(request_id, "connected", root=root, now=NOW)["state"] == "connected"


def test_unreadable_or_misnamed_files_are_not_requests(root):
    folder = root / "config" / "apps" / "requests"
    folder.mkdir(parents=True)
    (folder / ("apr_" + "2" * 32 + ".json")).write_text("{not json", encoding="utf-8")
    atomic_io.write_json(folder / ("apr_" + "3" * 32 + ".json"), {"id": "apr_" + "4" * 32, "agent_id": "a", "app": "b", "state": "pending"})
    atomic_io.write_json(folder / ("apr_" + "5" * 32 + ".json"), {"id": "apr_" + "5" * 32, "agent_id": "a", "app": "b", "state": "unknown"})
    assert app_requests.list_requests(root=root, now=NOW) == []
    for bad in ("apr_x", "../config", "apr_" + "3" * 32, 7):
        assert app_requests.get(bad, root=root, now=NOW) is None


# ── 결정 ─────────────────────────────────────────────────────────────────────

def test_approve_deny_and_finish_move_only_from_the_states_they_take(root):
    doc = make(root)["request"]
    approved = app_requests.approve(doc["id"], session="0123456789abcdef", root=root, now=NOW)
    assert approved["state"] == "approved" and approved["decided_by"] == "01234567"
    assert app_requests.finish(doc["id"], "failed", code="token_rejected", root=root, now=NOW)["failure"] == "token_rejected"
    again = app_requests.approve(doc["id"], session="s2", root=root, now=NOW)             # Try again
    assert again["state"] == "approved" and "failure" not in again
    done = app_requests.finish(doc["id"], "connected", root=root, now=NOW)
    assert done["state"] == "connected"
    for step in (lambda: app_requests.approve(doc["id"], session="s", root=root, now=NOW),
                 lambda: app_requests.deny(doc["id"], by={"by": "token"}, root=root, now=NOW)):
        with pytest.raises(app_requests.RequestError) as caught:
            step()
        assert caught.value.status == 409 and str(caught.value) == app_requests.DECIDED
    assert app_requests.finish(doc["id"], "failed", root=root, now=NOW) is None              # 끝난 요청은 그대로다
    with pytest.raises(ValueError):
        app_requests.finish(doc["id"], "pending", root=root, now=NOW)
    kinds = [row["kind"] for row in audit_rows(root)]
    assert kinds.count("apps.request") == 1 and kinds.count("apps.approve") == 2


def test_a_denial_keeps_the_persons_note_as_text(root):
    doc = make(root)["request"]
    denied = app_requests.deny(doc["id"], by={"by": "session", "session": "fedcba9876"}, note="  Not this sprint  ", root=root, now=NOW)
    assert denied["state"] == "denied" and denied["note"] == "Not this sprint" and denied["decided_by"] == "fedcba98"
    assert len(audit_rows(root, "apps.deny")) == 1
    other = make(root, app="notion")["request"]
    for bad in ("x" * 501, "a\x00b", 3):
        with pytest.raises(app_requests.RequestError):
            app_requests.deny(other["id"], by={"by": "token"}, note=bad, root=root, now=NOW)
    with pytest.raises(app_requests.RequestError) as missing:
        app_requests.deny("apr_" + "9" * 32, by={"by": "token"}, root=root, now=NOW)
    assert missing.value.status == 404


def test_a_person_sign_in_is_a_request_and_an_approval_in_one(root):
    doc = app_requests.record_human(agent_id="alpha", app="github", scopes=[], session="abcdef0123", root=root, now=NOW)
    assert doc["state"] == "approved" and doc["origin"] == {"kind": "apps_tab"} and doc["requested_by"] == "session"
    assert doc["decided_by"] == "abcdef01"
    assert [row["kind"] for row in audit_rows(root)] == ["apps.request", "apps.approve"]


# ── 끊기 · 지우기 뒤의 정리 ───────────────────────────────────────────────────

def test_closing_a_connection_cancels_its_sign_ins_but_keeps_what_waits_for_a_person(root):
    waiting = make(root)["request"]
    signing = make(root, by="agent:beta")["request"]
    failed = make(root, by="agent:gamma")["request"]
    elsewhere = make(root, app="notion", by="agent:delta")["request"]
    for doc in (signing, failed, elsewhere):
        app_requests.approve(doc["id"], session="s", root=root, now=NOW)
    app_requests.finish(failed["id"], "failed", root=root, now=NOW)
    seen = []
    hook = app_requests.on_closed(lambda agent, app: seen.append((agent, app)))
    try:
        closed = app_requests.closed("alpha", "linear", root=root, now=NOW)
    finally:
        app_requests._ON_CLOSED.remove(hook)
    assert sorted(closed) == sorted([signing["id"], failed["id"]])
    assert seen == [("alpha", "linear")]
    state = {doc["id"]: doc["state"] for doc in app_requests.list_requests(root=root, now=NOW)}
    assert state[waiting["id"]] == "pending" and state[elsewhere["id"]] == "approved"
    assert state[signing["id"]] == state[failed["id"]] == "cancelled"
    cancelled = [json.loads(row["detail"]) for row in audit_rows(root, "apps.sign_in")]
    assert sorted(row["request"] for row in cancelled) == sorted(closed) and all(row["reason"] == "cancelled" for row in cancelled)
    assert app_requests.finish(signing["id"], "connected", root=root, now=NOW) is None      # 늦게 끝난 로그인이 닫힌 요청을 되살리지 못한다


def test_a_failing_hook_does_not_stop_the_cleanup(root):
    doc = make(root)["request"]
    app_requests.approve(doc["id"], session="s", root=root, now=NOW)

    def broken(agent, app):
        raise RuntimeError("hook failed")

    app_requests.on_closed(broken)
    try:
        assert app_requests.closed("alpha", "linear", root=root, now=NOW) == [doc["id"]]
    finally:
        app_requests._ON_CLOSED.remove(broken)


def test_old_closed_requests_are_swept_and_open_ones_stay(root):
    old = make(root, now=NOW - timedelta(days=40))["request"]
    app_requests.deny(old["id"], by={"by": "token"}, root=root, now=NOW - timedelta(days=40))
    signing = make(root, app="notion", now=NOW - timedelta(days=40))["request"]
    app_requests.approve(signing["id"], session="s", root=root, now=NOW - timedelta(days=40))
    make(root, app="github")
    ids = {doc["id"] for doc in app_requests.list_requests(root=root, now=NOW)}
    assert old["id"] not in ids and signing["id"] in ids


def test_listing_filters_and_orders_newest_first(root):
    first = make(root, now=NOW)["request"]
    second = make(root, app="notion", origin={"kind": "run", "run_id": "run1", "node": "lead#2"}, now=NOW + timedelta(minutes=1))["request"]
    third = make(root, app="github", by="connection:dot", origin={"kind": "connection", "connection_id": "dot"},
                 agent="beta", now=NOW + timedelta(minutes=2))["request"]
    rows = app_requests.list_requests(root=root, now=NOW)
    assert [row["id"] for row in rows] == [third["id"], second["id"], first["id"]]
    assert [row["id"] for row in app_requests.list_requests(origin_kind="run", root=root, now=NOW)] == [second["id"]]
    assert [row["id"] for row in app_requests.list_requests(run_id="run1", root=root, now=NOW)] == [second["id"]]
    assert [row["id"] for row in app_requests.list_requests(chat_id="chat-1", root=root, now=NOW)] == [first["id"]]
    assert [row["id"] for row in app_requests.list_requests(agent_id="beta", root=root, now=NOW)] == [third["id"]]
    assert [row["id"] for row in app_requests.list_requests(requested_by="connection:dot", root=root, now=NOW)] == [third["id"]]
    assert [row["id"] for row in app_requests.list_requests(states=["pending", "nonsense"], limit=2, root=root, now=NOW)] == [third["id"], second["id"]]
    assert app_requests.pending_count(root=root, now=NOW) == 3


# ── 확정의 잠금(리뷰 5017caeb 의 P1 — 사람의 Deny 와 키링 쓰기는 한 잠금 안이다) ─────────────

def _approved(root):
    doc = make(root)["request"]
    return app_requests.approve(doc["id"], session="sess1234", root=root, now=NOW)


def _stored_state(root, request_id):
    return json.loads((root / "config" / "apps" / "requests" / f"{request_id}.json").read_text(encoding="utf-8"))["state"]


def test_committing_closes_the_request_as_connected_before_the_body_runs(root):
    doc = _approved(root)
    with app_requests.committing(doc["id"], root=root, now=NOW) as inside:
        assert inside["state"] == "connected" and _stored_state(root, doc["id"]) == "connected"
    assert app_requests.get(doc["id"], root=root, now=NOW)["state"] == "connected"
    assert app_requests.finish(doc["id"], app_requests.CONNECTED, root=root, now=NOW) is None      # 이미 닫혔다
    with pytest.raises(app_requests.RequestError) as again:
        with app_requests.committing(doc["id"], root=root, now=NOW):
            pass
    assert str(again.value) == app_requests.DECIDED and again.value.status == 409


def test_a_failed_commit_puts_the_request_back_to_approved(root):
    doc = _approved(root)
    with pytest.raises(RuntimeError, match="keyring said no"):
        with app_requests.committing(doc["id"], root=root, now=NOW):
            raise RuntimeError("keyring said no")
    assert _stored_state(root, doc["id"]) == "approved"
    assert app_requests.finish(doc["id"], app_requests.FAILED, code="commit_failed", root=root, now=NOW)["state"] == "failed"


@pytest.mark.parametrize("decided", ["denied", "cancelled", "pending", "missing"])
def test_committing_does_not_enter_unless_the_request_is_still_approved(root, decided):
    doc = make(root)["request"]
    if decided != "pending":
        app_requests.approve(doc["id"], session="sess1234", root=root, now=NOW)
    if decided == "denied":
        app_requests.deny(doc["id"], by={"session": "sess5678"}, root=root, now=NOW)
    elif decided == "cancelled":
        app_requests.closed("alpha", "linear", root=root, now=NOW)
    request_id = "apr_" + "0" * 32 if decided == "missing" else doc["id"]
    entered = []
    with pytest.raises(app_requests.RequestError) as refused:
        with app_requests.committing(request_id, root=root, now=NOW):
            entered.append(True)
    assert entered == [] and refused.value.status == (404 if decided == "missing" else 409)
    if decided != "missing":
        assert _stored_state(root, doc["id"]) == decided


def test_a_deny_cannot_land_while_a_commit_holds_the_decision(root, monkeypatch):
    doc = _approved(root)
    monkeypatch.setattr(app_requests, "LOCK_TIMEOUT_SEC", 0.2)
    outcome = {}

    def deny():
        try:
            outcome["doc"] = app_requests.deny(doc["id"], by={"session": "sess5678"}, root=root, now=NOW)
        except app_requests.RequestError as exc:
            outcome["error"] = exc

    with app_requests.committing(doc["id"], root=root, now=NOW):
        worker = threading.Thread(target=deny)
        worker.start()
        worker.join(30)                                    # 확정이 잠금을 쥔 채 Deny 가 끝나기를 기다린다 — Deny 는 잠금을 못 잡는다
        assert not worker.is_alive()
    assert "doc" not in outcome and str(outcome["error"]) == app_requests.BUSY
    with pytest.raises(app_requests.RequestError, match="already decided"):
        app_requests.deny(doc["id"], by={"session": "sess5678"}, root=root, now=NOW)
    assert _stored_state(root, doc["id"]) == "connected" and audit_rows(root, "apps.deny") == []


# ── 승인의 결정(리뷰 e1296d9a 의 P1 — 사람의 Connect 와 연결 켜기는 한 잠금 안이다) ─────────────────────

def test_approving_writes_the_decision_before_the_body_runs_and_keeps_the_turned_on_mark(root):
    doc = make(root)["request"]
    with app_requests.approving(doc["id"], session="sess1234", turned_on=True, root=root, now=NOW) as inside:
        assert inside["state"] == "approved" and inside["turned_on"] is True and inside["decided_by"] == "sess1234"
        assert _stored_state(root, doc["id"]) == "approved"
        assert audit_rows(root, "apps.approve") == []                                  # 감사는 결정이 확정된 뒤다
    assert len(audit_rows(root, "apps.approve")) == 1
    app_requests.finish(doc["id"], app_requests.FAILED, code="token_rejected", root=root, now=NOW)
    again = app_requests.approve(doc["id"], session="sess5678", root=root, now=NOW)     # Try again 은 표지를 지우지 않는다
    assert again["state"] == "approved" and again["turned_on"] is True and "failure" not in again


def test_an_approval_with_nothing_to_sign_in_is_connected_in_the_same_lock(root):
    doc = make(root)["request"]
    with app_requests.approving(doc["id"], session="s", connected=True, turned_on=True, root=root, now=NOW) as inside:
        assert inside["state"] == "connected" and "turned_on" not in inside
    with pytest.raises(app_requests.RequestError, match="already decided"):
        app_requests.deny(doc["id"], by={"session": "sess5678"}, root=root, now=NOW)
    assert app_requests.finish(doc["id"], app_requests.CONNECTED, root=root, now=NOW) is None


def test_a_failed_approval_body_puts_the_request_back(root):
    doc = make(root)["request"]
    with pytest.raises(RuntimeError, match="record write failed"):
        with app_requests.approving(doc["id"], session="s", turned_on=True, root=root, now=NOW):
            raise RuntimeError("record write failed")
    stored = json.loads((root / "config" / "apps" / "requests" / f"{doc['id']}.json").read_text(encoding="utf-8"))
    assert stored == doc and audit_rows(root, "apps.approve") == []


@pytest.mark.parametrize("decided", ["denied", "connected", "expired", "missing"])
def test_approving_does_not_enter_once_the_request_is_decided(root, decided):
    doc = make(root)["request"]
    moment = NOW
    if decided == "denied":
        app_requests.deny(doc["id"], by={"session": "sess5678"}, root=root, now=NOW)
    elif decided == "connected":
        app_requests.approve(doc["id"], session="s", root=root, now=NOW)
        app_requests.finish(doc["id"], app_requests.CONNECTED, root=root, now=NOW)
    elif decided == "expired":
        moment = NOW + timedelta(hours=25)
    request_id = "apr_" + "0" * 32 if decided == "missing" else doc["id"]
    entered = []
    with pytest.raises(app_requests.RequestError) as refused:
        with app_requests.approving(request_id, session="s", root=root, now=moment):
            entered.append(True)
    assert entered == [] and refused.value.status == (404 if decided == "missing" else 409)
    if decided != "missing":
        assert _stored_state(root, doc["id"]) == decided


def test_a_deny_cannot_land_while_an_approval_holds_the_decision(root, monkeypatch):
    doc = make(root)["request"]
    monkeypatch.setattr(app_requests, "LOCK_TIMEOUT_SEC", 0.2)
    outcome = {}

    def deny():
        try:
            outcome["doc"] = app_requests.deny(doc["id"], by={"session": "sess5678"}, root=root, now=NOW)
        except app_requests.RequestError as exc:
            outcome["error"] = exc

    with app_requests.approving(doc["id"], session="sess1234", connected=True, root=root, now=NOW):
        worker = threading.Thread(target=deny)
        worker.start()
        worker.join(30)
        assert not worker.is_alive()
    assert "doc" not in outcome and str(outcome["error"]) == app_requests.BUSY
    assert _stored_state(root, doc["id"]) == "connected" and audit_rows(root, "apps.deny") == []


def test_a_person_sign_in_on_a_usable_connection_is_born_connected(root):
    usable = app_requests.record_human(agent_id="alpha", app="linear", scopes=["read"], session="s", connected=True, turned_on=True,
                                       root=root, now=NOW)
    assert usable["state"] == "connected" and "turned_on" not in usable
    signing = app_requests.record_human(agent_id="alpha", app="notion", scopes=[], session="s", turned_on=True, root=root, now=NOW)
    assert signing["state"] == "approved" and signing["turned_on"] is True


def test_a_bad_note_is_refused_before_anything_changes(root):
    for bad in ("x" * 501, "a\x00b", 3):
        with pytest.raises(app_requests.RequestError) as caught:
            app_requests.note_text(bad)
        assert caught.value.status == 400
    assert app_requests.note_text(None) == "" and app_requests.note_text("  Not now  ") == "  Not now  "
