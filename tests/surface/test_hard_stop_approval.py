"""현재 판·이유·기한에 묶인 승인. 정책과 무관하게 세션만 허락한다."""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, atomic_io, connection_keys, hard_stop_approvals as approvals, tasks
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": "Bearer " + TOKEN}
SUBJECT = {"kind": "pr", "repository": "example/project", "number": 17, "head": "a" * 40}
ASSESSMENT = {"status": "approval_required", "reasons": [
    {"area": "auth", "code": "guard_removed", "path": "backend/example.py", "ranges": [[4, 1]]}]}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    wall = [1000.0]
    monkeypatch.setattr(approvals, "time", SimpleNamespace(time=lambda: wall[0]))
    return wall


@pytest.fixture
def client(store):
    with TestClient(create_app()) as c:
        yield c


def person(client):
    store = client.app.state.api_auth
    code, raw = store.login(TOKEN, "Hard-stop test")
    assert code == 200
    return {"Cookie": f"{store.cookie_name}={raw}"}


def request(subject=None, assessment=None, **kwargs):
    return approvals.request_approval(subject or SUBJECT, assessment or ASSESSMENT, **kwargs)


def test_identical_requests_are_idempotent_across_reload_and_competing_threads(store):
    first = request()
    with ThreadPoolExecutor(max_workers=4) as pool:
        copies = list(pool.map(lambda _: request(timeout_sec=8000), range(8)))
    assert all(item == first for item in copies)
    assert approvals.get_approval(first["id"]) == first
    assert approvals.pending_approvals() == [first]


def test_approval_is_bound_to_head_reasons_and_expiry(store):
    first = request(timeout_sec=10)
    assert not approvals.approved(SUBJECT, ASSESSMENT)
    approvals.decide(first["id"], binding=first["binding"], session="test-session")
    assert approvals.approved(SUBJECT, ASSESSMENT)
    assert not approvals.approved({**SUBJECT, "head": "b" * 40}, ASSESSMENT)
    changed = copy.deepcopy(ASSESSMENT)
    changed["reasons"][0]["code"] = "guard_context_changed"
    assert not approvals.approved(SUBJECT, changed)
    store[0] = 1010.0
    assert not approvals.approved(SUBJECT, ASSESSMENT)
    assert approvals.get_approval(first["id"])["state"] == "expired"
    with pytest.raises(approvals.ApprovalError, match="expired"):
        approvals.decide(first["id"], binding=first["binding"], session="test-session")
    assert request()["expires_at"] == 1010.0


@pytest.mark.parametrize("replacement", [
    {**SUBJECT, "head": "b" * 40},
    {"kind": "task", "task_id": "task_safety", "spec_hash": "b" * 64},
])
def test_changed_pr_head_or_task_spec_invalidates_previous_record(store, replacement):
    initial = SUBJECT if replacement["kind"] == "pr" else {**replacement, "spec_hash": "a" * 64}
    first = request(initial)
    approvals.decide(first["id"], binding=first["binding"], session="test-session")
    second = request(replacement)
    assert first["id"] != second["id"] and second["state"] == "pending"
    assert approvals.get_approval(first["id"])["state"] == "superseded"
    assert not approvals.approved(initial, ASSESSMENT)
    assert request(initial)["state"] == "superseded"
    with pytest.raises(approvals.ApprovalError, match="no longer matches"):
        approvals.decide(first["id"], binding=first["binding"], session="test-session")


def test_reasons_change_supersedes_and_reason_order_is_irrelevant(store):
    first = request()
    approvals.decide(first["id"], binding=first["binding"], session="test-session")
    changed = {"status": "approval_required", "reasons": ASSESSMENT["reasons"] + [
        {"area": "safety", "code": "protected_path", "path": "backend/permissions.py", "ranges": []}]}
    second = request(assessment=changed)
    assert not approvals.approved(SUBJECT, ASSESSMENT)
    assert request(assessment={**changed, "reasons": list(reversed(changed["reasons"]))}) == second
    assert approvals.get_approval(first["id"])["state"] == "superseded"


@pytest.mark.parametrize("field,value", [("area", "secrets"), ("ranges", [[8, 2]])])
def test_reason_area_and_line_ranges_are_bound_to_the_approval(store, field, value):
    first = request()
    approvals.decide(first["id"], binding=first["binding"], session="test-session")
    changed = copy.deepcopy(ASSESSMENT)
    changed["reasons"][0][field] = value
    assert not approvals.approved(SUBJECT, changed)
    replacement = request(assessment=changed)
    assert replacement["id"] != first["id"] and replacement["state"] == "pending"
    assert approvals.get_approval(first["id"])["state"] == "superseded"


def test_expiry_is_checked_after_acquiring_the_decision_lock(store, monkeypatch):
    from contextlib import contextmanager

    first = request(timeout_sec=1)
    real_lock = approvals.filelock.exclusive

    @contextmanager
    def delayed_lock(*args, **kwargs):
        with real_lock(*args, **kwargs):
            store[0] += 2
            yield

    monkeypatch.setattr(approvals.filelock, "exclusive", delayed_lock)
    with pytest.raises(approvals.ApprovalError, match="expired"):
        approvals.decide(first["id"], binding=first["binding"], session="test-session")
    assert not approvals.approved(SUBJECT, ASSESSMENT)


def test_corrupt_or_missing_records_never_authorize(store, tmp_path):
    first = request()
    path = tmp_path / "config" / "hard-stop-approvals" / (first["id"] + ".json")
    atomic_io.write_text(path, "{broken")
    assert not approvals.approved(SUBJECT, ASSESSMENT)
    with pytest.raises(approvals.ApprovalError, match="unavailable"):
        approvals.get_approval(first["id"])
    assert not approvals.approved({**SUBJECT, "head": "c" * 40}, ASSESSMENT)


@pytest.mark.parametrize("field,value", [("head", "b" * 40), ("area", "secrets"), ("expires_at", True),
                                       ("expires_at", float("inf")), ("decision", {"by": "token"})])
def test_tampered_records_never_authorize(store, tmp_path, field, value):
    first = request()
    doc = approvals.decide(first["id"], binding=first["binding"], session="test-session")
    path = tmp_path / "config" / "hard-stop-approvals" / (first["id"] + ".json")
    if field == "head":
        doc["subject"][field] = value
    elif field == "area":
        doc["reasons"][0][field] = value
    else:
        doc[field] = value
    atomic_io.write_json(path, doc)
    assert not approvals.approved(SUBJECT, ASSESSMENT)


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_only_browser_sessions_can_decide_in_all_policy_modes(client, mode, decision):
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    first = request()
    url = f"/api/hard-stop-approvals/{first['id']}/{decision}"
    body = {"binding": first["binding"]}
    assert client.post(url, json=body).status_code == 401
    token = client.post(url, json=body, headers=BEARER)
    assert token.status_code == 403 and token.json()["needs"] == "session"
    assert approvals.get_approval(first["id"])["state"] == "pending"
    ok = client.post(url, json=body, headers=person(client))
    assert ok.status_code == 200 and ok.json()["state"] == ("approved" if decision == "approve" else "rejected")
    assert approvals.approved(SUBJECT, ASSESSMENT) is (decision == "approve")


def test_connection_key_cannot_approve_or_reject(client):
    tasks.put_connection("test-bot", {"kind": "local", "service": "claude", "transport": "stdio",
                                    "allow": {"agents": [], "teams": [], "workspace_roots": [], "max_permission": "plan"}, "auto_accept": []})
    key = client.post("/api/connections/test-bot/key", headers=BEARER).json()["key"]
    first = request()
    for suffix in ("approve", "reject"):
        headers = {connection_keys.HEADER: key}
        denied = client.post(f"/api/hard-stop-approvals/{first['id']}/{suffix}",
                             headers=headers, json={"binding": first["binding"]})
        assert denied.status_code == 403
    assert approvals.get_approval(first["id"])["state"] == "pending"


def test_stale_client_binding_rejection_and_no_http_self_authored_requests(client):
    first = request()
    headers = person(client)
    url = f"/api/hard-stop-approvals/{first['id']}"
    assert client.get(url, headers=headers).json() == first
    assert client.get("/api/hard-stop-approvals", headers=headers).json() == [first]
    assert client.post(url + "/approve", headers=headers, json={"binding": "f" * 64}).status_code == 409
    assert client.post("/api/hard-stop-approvals", headers=BEARER,
                       json={"subject": SUBJECT, "assessment": ASSESSMENT}).status_code == 405
    denied = client.post(url + "/reject", headers=headers, json={"binding": first["binding"]})
    assert denied.status_code == 200 and denied.json()["state"] == "rejected"
    assert not approvals.approved(SUBJECT, ASSESSMENT)
    assert client.post(url + "/approve", headers=headers, json={"binding": first["binding"]}).status_code == 409


@pytest.mark.parametrize("extra", [{"subject": {**SUBJECT, "head": "b" * 40}},
                                   {"assessment": {"status": "clear", "reasons": []}},
                                   {"expires_at": 1000000}, {"state": "approved"}])
def test_http_decisions_cannot_rebind_or_extend_the_server_request(client, extra):
    first = request()
    denied = client.post(f"/api/hard-stop-approvals/{first['id']}/approve", headers=person(client),
                         json={"binding": first["binding"], **extra})
    assert denied.status_code == 422
    assert approvals.get_approval(first["id"]) == first
    assert not approvals.approved(SUBJECT, ASSESSMENT)


def test_tailnet_and_bearer_with_cookie_are_not_promoted_to_session(client, monkeypatch):
    from backend import api_auth

    first = request()
    monkeypatch.setattr(api_auth, "tailnet_login", lambda *args, **kwargs: "test@example.invalid")
    url = f"/api/hard-stop-approvals/{first['id']}/approve"
    tailnet = client.post(url, json={"binding": first["binding"]})
    assert tailnet.status_code == 403 and tailnet.json()["needs"] == "session"
    cookie = person(client)
    res = client.post(url, headers={**cookie, **BEARER}, json={"binding": first["binding"]})
    assert res.status_code == 403 and res.json()["needs"] == "session"


@pytest.mark.parametrize("subject,assessment", [
    ({**SUBJECT, "head": "main"}, ASSESSMENT),
    (SUBJECT, {"status": "clear", "reasons": []}),
    ({"kind": "task", "task_id": "task", "spec_hash": "unknown"}, ASSESSMENT),
])
def test_invalid_server_input_cannot_create_an_approval(store, subject, assessment):
    with pytest.raises(approvals.ApprovalError):
        request(subject, assessment)
