"""HTTP API tests for Account Dependency Inspector & Rebinding."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import (
    agent_bindings,
    approval_policy,
    chat_engines,
    filelock,
    roster,
    storage,
)
from backend.automations import store as routine_store
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth

LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}


def _write_json(path: Path, doc: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _session(client: TestClient) -> dict[str, str]:
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


@pytest.fixture
def env_client(tmp_path, monkeypatch):
    root = tmp_path / "root"
    reg = root / "registry"
    (reg / "roster").mkdir(parents=True)
    (reg / "automations").mkdir(parents=True)
    (root / "structures").mkdir(parents=True)
    (root / "config" / "agent-accounts").mkdir(parents=True)
    (root / "config" / "agent-bindings").mkdir(parents=True)

    _write_json(reg / "models.json", [
        {
            "id": "claude-code",
            "name": "Claude Code",
            "interface": "cli",
            "cli_type": "claude",
            "command": "claude",
            "agentic": True,
            "available": True,
            "submodels": ["claude-sonnet-4-5"],
            "default_submodel": "claude-sonnet-4-5",
            "cli": {"args": ["-p", "{prompt}"], "output": "text"},
        },
    ])

    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "isolated"))
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    monkeypatch.setattr(storage, "structures_dir", lambda: root / "structures")
    monkeypatch.setattr(chat_engines, "setup_refusal", lambda doc: None)
    # Explicitly test with approval policy Off (mode="none") to prove require_session is policy-independent.
    monkeypatch.setattr(approval_policy, "load", lambda: {**approval_policy.DEFAULT, "mode": "none"})

    dir_a = tmp_path / "dir-a"
    dir_b = tmp_path / "dir-b"
    dir_a.mkdir()
    dir_b.mkdir()

    from backend.accounts import store as accounts

    _write_json(root / "config" / "agent-accounts" / "claude-a.json", {
        "id": "claude-a",
        "name": "Claude Code · Work",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(dir_a)}},
        "account": {"vendor": "claude", "label": "Work", "config_dir": str(dir_a),
                    "credentials_ref": accounts.credential_ref("claude", str(dir_a))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })
    _write_json(root / "config" / "agent-accounts" / "claude-b.json", {
        "id": "claude-b",
        "name": "Claude Code · Personal",
        "runtime": "cli",
        "surface": "headless",
        "enabled": True,
        "source": "user",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(dir_b)}},
        "account": {"vendor": "claude", "label": "Personal", "config_dir": str(dir_b),
                    "credentials_ref": accounts.credential_ref("claude", str(dir_b))},
        "provenance": {"source": "harness-catalog", "made_as": "base"},
    })

    _write_json(reg / "roster" / "reviewer.json", {
        "schema": roster.SPEC_VERSION,
        "revision": 1,
        "id": "reviewer",
        "name": "PR Reviewer",
        "runtime": "cli",
        "engine": {"model_id": "claude-code"},
        "harness": {"base_layer": "clean"},
        "source": "user",
        "provenance": {"source": "form", "origin": roster.STUDIO_ORIGIN, "made_as": "custom"},
    })
    agent_bindings.write("reviewer", "claude-a")
    storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": "claude-a"}})

    return root, TestClient(create_app(), **LOCAL)


def test_rebind_requires_browser_session_even_when_approval_policy_is_off(env_client):
    """P1-5: Bearer token is rejected with 403 even with approval policy Off; browser session succeeds."""
    _, client = env_client
    payload = {
        "source_account_id": "claude-a",
        "decisions": [
            {"ref_id": "studio_agent:reviewer", "action": "rebind", "target_account_id": "claude-b"},
        ],
    }

    # Bearer token alone MUST be rejected (403) even when approval policy mode is "none".
    denied = client.post("/api/account-dependencies/rebind", headers=TOKEN, json=payload)
    assert denied.status_code == 403, denied.text
    assert denied.json().get("needs") == "session"
    assert agent_bindings.get("reviewer")["base_agent"] == "claude-a"

    # Browser session succeeds.
    sess = _session(client)
    ok = client.post("/api/account-dependencies/rebind", headers=sess, json=payload)
    assert ok.status_code == 200, ok.text
    assert agent_bindings.get("reviewer")["base_agent"] == "claude-b"


def test_inspect_rebind_and_delete_recheck_prevents_silent_new_orphans(env_client):
    """P2-11: delete-time recheck blocks deletion with 409 if a new dependent appeared after rebinding."""
    root, client = env_client
    sess = _session(client)

    r = client.get("/api/account-dependencies/claude-a", headers=sess)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    assert {d["ref_id"] for d in body["dependencies"]} == {"studio_agent:reviewer", "chat_default:agent"}
    assert [a["id"] for a in body["replacement_accounts"]] == ["claude-b"]

    # Missing target_account_id is rejected (no auto-switch)
    bad = client.post("/api/account-dependencies/rebind", headers=sess, json={
        "source_account_id": "claude-a",
        "decisions": [{"ref_id": "studio_agent:reviewer", "action": "rebind"}],
    })
    assert bad.status_code == 400
    assert agent_bindings.get("reviewer")["base_agent"] == "claude-a"

    # Rebind reviewer and leave chat_default unbound
    ok = client.post("/api/account-dependencies/rebind", headers=sess, json={
        "source_account_id": "claude-a",
        "decisions": [
            {"ref_id": "studio_agent:reviewer", "action": "rebind", "target_account_id": "claude-b"},
            {"ref_id": "chat_default:agent", "action": "leave_unbound"},
        ],
    })
    assert ok.status_code == 200, ok.text
    assert ok.json()["rebound_count"] == 1
    assert ok.json()["left_unbound_count"] == 1

    # Simulate a brand-new Studio agent bound to claude-a right before delete
    _write_json(root / "registry" / "roster" / "late-agent.json", {
        "schema": roster.SPEC_VERSION,
        "revision": 1,
        "id": "late-agent",
        "name": "Late Agent",
        "runtime": "cli",
        "engine": {"model_id": "claude-code"},
        "harness": {"base_layer": "clean"},
        "source": "user",
        "provenance": {"source": "form", "origin": roster.STUDIO_ORIGIN, "made_as": "custom"},
    })
    agent_bindings.write("late-agent", "claude-a")

    # Delete with check_dependents=true MUST refuse with 409 and NOT delete claude-a.
    blocked = client.delete("/api/registry/roster/claude-a?check_dependents=true", headers=sess)
    assert blocked.status_code == 409, blocked.text
    assert roster.get_agent("claude-a") is not None

    # After rebinding late-agent, delete with check_dependents=true succeeds.
    rebind_late = client.post("/api/account-dependencies/rebind", headers=sess, json={
        "source_account_id": "claude-a",
        "decisions": [{"ref_id": "studio_agent:late-agent", "action": "rebind", "target_account_id": "claude-b"}],
    })
    assert rebind_late.status_code == 200, rebind_late.text

    deleted = client.delete("/api/registry/roster/claude-a?check_dependents=true", headers=sess)
    assert deleted.status_code == 200, deleted.text
    assert roster.get_agent("claude-a") is None

    # Only the intentionally left-unbound chat_default remains discoverable as unbound.
    orphans = client.get("/api/account-dependencies/orphans", headers=sess).json()
    assert [d["ref_id"] for d in orphans["dependencies"]] == ["chat_default:agent"]
    assert orphans["dependencies"][0]["status"] == "unbound"


def test_rebind_returns_409_on_concurrent_change_and_running_routine(env_client):
    """P1-3 & P1-4 over HTTP."""
    root, client = env_client
    sess = _session(client)

    # Add a routine pointing at claude-a
    _write_json(root / "registry" / "automations" / "watch-prs.json", {
        "schema": 1,
        "kind": "routine",
        "runner": "agent",
        "id": "watch-prs",
        "name": "Watch PRs",
        "enabled": True,
        "origin": {"kind": "user"},
        "owner": {"agent_id": "claude-a"},
        "trigger": {"kind": "schedule", "cron": "0 9 * * *", "timezone": "UTC", "missed": "latest"},
        "task": {"template": "Check PRs."},
        "notify": {"when": "changed"},
        "limits": {"daily_runs": 5, "runtime_seconds": 300, "max_calls": 1},
        "network": False,
    })

    # 1. Running routine -> 409 and reviewer NOT mutated
    lock_path = routine_store.path("state", "watch-prs", "run.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(lock_path, timeout=1):
        busy = client.post("/api/account-dependencies/rebind", headers=sess, json={
            "source_account_id": "claude-a",
            "decisions": [
                {"ref_id": "studio_agent:reviewer", "action": "rebind", "target_account_id": "claude-b"},
                {"ref_id": "routine:watch-prs", "action": "rebind", "target_account_id": "claude-b"},
            ],
        })
        assert busy.status_code == 409, busy.text
    assert agent_bindings.get("reviewer")["base_agent"] == "claude-a"

    # 2. Concurrent change -> 409 and nothing overwritten
    agent_bindings.write("reviewer", "claude-b")
    stale = client.post("/api/account-dependencies/rebind", headers=sess, json={
        "decisions": [
            {
                "ref_id": "studio_agent:reviewer",
                "action": "leave_unbound",
                "expected_account_id": "claude-a",
                "expected_status": "bound",
            },
        ],
    })
    assert stale.status_code == 409, stale.text
    assert agent_bindings.get("reviewer")["base_agent"] == "claude-b"


def test_orphans_route_surfaces_preexisting_deleted_account_refs(env_client):
    _, client = env_client
    sess = _session(client)

    deleted = client.delete("/api/registry/roster/claude-a", headers=sess)
    assert deleted.status_code == 200, deleted.text

    orphans = client.get("/api/account-dependencies/orphans", headers=sess)
    assert orphans.status_code == 200
    data = orphans.json()
    assert {d["ref_id"] for d in data["dependencies"]} == {"studio_agent:reviewer", "chat_default:agent"}

    fixed = client.post("/api/account-dependencies/rebind", headers=sess, json={
        "decisions": [
            {"ref_id": "studio_agent:reviewer", "action": "rebind", "target_account_id": "claude-b", "expected_account_id": "claude-a"},
            {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-b", "expected_account_id": None},
        ],
    })
    assert fixed.status_code == 200, fixed.text
    assert client.get("/api/account-dependencies/orphans", headers=sess).json()["total"] == 0


def test_delete_recheck_serializes_with_concurrent_settings_writer(env_client, monkeypatch):
    """P2-a (re-review #3): delete-time dependency recheck + deletion hold storage._SETTINGS_LOCK."""
    import threading

    _, client = env_client
    sess = _session(client)

    # Rebind both existing dependents so claude-a is ready to delete.
    res = client.post("/api/account-dependencies/rebind", headers=sess, json={
        "source_account_id": "claude-a",
        "decisions": [
            {"ref_id": "studio_agent:reviewer", "action": "rebind", "target_account_id": "claude-b"},
            {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-b"},
        ],
    })
    assert res.status_code == 200, res.text

    writer_started = threading.Event()
    writer_finished = threading.Event()
    writer_ran_during_delete = {"value": False}
    thread_ref: dict[str, threading.Thread] = {}
    real_delete = roster.delete_agent

    def _spy_delete(agent_id, *args, **kwargs):
        def _writer():
            writer_started.set()
            storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": "claude-a"}})
            writer_finished.set()

        t = threading.Thread(target=_writer)
        thread_ref["t"] = t
        t.start()
        assert writer_started.wait(timeout=2)
        # Because remove_roster_agent holds storage._SETTINGS_LOCK around check + delete,
        # save_app_settings MUST block until delete_agent finishes.
        writer_ran_during_delete["value"] = writer_finished.wait(timeout=0.15)
        return real_delete(agent_id, *args, **kwargs)

    monkeypatch.setattr(roster, "delete_agent", _spy_delete)

    deleted = client.delete("/api/registry/roster/claude-a?check_dependents=true", headers=sess)
    assert deleted.status_code == 200, deleted.text
    assert writer_ran_during_delete["value"] is False
    thread_ref["t"].join(timeout=5)
    assert writer_finished.is_set()


def test_rebind_and_delete_return_409_on_lock_timeout(env_client, monkeypatch):
    """P2-b (re-review #3): TimeoutError from repository or routine locks maps to 409 Conflict, not 500."""
    from contextlib import contextmanager
    from backend import repository_edit

    _, client = env_client
    sess = _session(client)

    @contextmanager
    def _timeout_lock(*args, **kwargs):
        raise TimeoutError("Store lock busy")
        yield

    monkeypatch.setattr(repository_edit, "transaction", _timeout_lock)

    r_rebind = client.post("/api/account-dependencies/rebind", headers=sess, json={
        "source_account_id": "claude-a",
        "decisions": [
            {"ref_id": "studio_agent:reviewer", "action": "rebind", "target_account_id": "claude-b"},
        ],
    })
    assert r_rebind.status_code == 409, r_rebind.text

    r_del = client.delete("/api/registry/roster/claude-a?check_dependents=true", headers=sess)
    assert r_del.status_code == 409, r_del.text


def test_real_settings_and_definition_lock_contention_returns_409(env_client, monkeypatch):
    _, client = env_client
    sess = _session(client)
    monkeypatch.setattr(filelock, "_TIMEOUT_SEC", 0.15)
    with storage._SETTINGS_LOCK:
        response = client.post("/api/account-dependencies/rebind", headers=sess, json={
            "source_account_id": "claude-a", "decisions": [
                {"ref_id": "chat_default:agent", "action": "rebind", "target_account_id": "claude-b"},
            ],
        })
        assert response.status_code == 409, response.text
        response = client.delete("/api/registry/roster/claude-a?check_dependents=true", headers=sess)
        assert response.status_code == 409, response.text
    with routine_store.definitions_lock():
        response = client.delete("/api/registry/roster/claude-a?check_dependents=true", headers=sess)
        assert response.status_code == 409, response.text
    assert storage.app_settings()["chat_defaults"]["agent"] == "claude-a"
    assert roster.get_agent("claude-a") is not None
