"""Hermes 개인 에이전트 연결(P1-A · P2 · P3) 백엔드 · 프런트 순수 판정 시험."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from backend import automation_sources, hermes_connect, reports, roster, storage, tasks

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_profile(root: Path, name: str = "personal", initial_yaml: str = "model:\n  default: claude-sonnet-5-5\n") -> Path:
    home = root / "profiles" / name
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(initial_yaml, encoding="utf-8")
    (root / "active_profile").write_text(name + "\n", encoding="utf-8")
    return home


def test_cached_only_hermes_status_skips_chat_account_verification(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend import chat_engines
    from backend.hermes_import.api import router

    calls = []

    def owner_listing():
        calls.append("owner_listing")
        return {"engines": [{"driver": "hermes"}]}

    monkeypatch.setattr(chat_engines, "owner_listing", owner_listing)
    monkeypatch.setattr(hermes_connect, "_hermes_bin", lambda which: None)
    monkeypatch.setattr(hermes_connect, "_active_hermes_connection", lambda: None)
    monkeypatch.setattr(hermes_connect, "_hermes_roster_agent", lambda: None)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    with TestClient(app) as client:
        path = "/api/hermes/connect/status"
        cached = client.get(path, params={"cached_only": "1"})
        assert cached.status_code == 200
        assert cached.json()["installed"] is False
        assert "chat_ready" not in cached.json()
        assert not calls
        assert client.get(path).json()["chat_ready"] is True
    assert calls == ["owner_listing"]


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    data_root = tmp_path / "nabla-root"
    (data_root / "registry" / "roster").mkdir(parents=True, exist_ok=True)
    (data_root / "config").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NABLA_ROOT", str(data_root))
    hermes_root = tmp_path / "hermes-root"
    home = _make_profile(hermes_root)
    monkeypatch.setenv("NABLA_HERMES_ROOT", str(hermes_root))
    # 코딩 에이전트 하나와 Hermes 로스터 하나를 미리 둔다
    roster.save_agent({
        "id": "claude",
        "name": "Claude Code",
        "runtime": "cli",
        "engine": {"command": "claude", "args": ["-p", "{prompt}"]},
        "harness": {},
        "capabilities": {},
        "auth": {},
        "source": "user",
    })
    roster.save_agent({
        "id": "hermes",
        "name": "Hermes · personal",
        "runtime": "cli",
        "engine": {"command": "hermes", "args": ["--profile", "personal", "-z", "{prompt}"]},
        "harness": {},
        "capabilities": {},
        "auth": {},
        "source": "user",
    })
    return data_root, home


def _fake_which(available: dict[str, str]):
    return lambda name: available.get(name)


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["hermes"], returncode=returncode, stdout=stdout, stderr=stderr)


def test_hermes_mcp_add_exit_zero_cancelled_is_rejected_and_rolls_back(tmp_path, monkeypatch):
    """hermes mcp add 는 Cancelled 로 아무것도 안 써도 exit 0 이다 — 절대 성공으로 보지 않는다."""
    _, home = _setup_env(tmp_path, monkeypatch)
    before = (home / "config.yaml").read_bytes()

    def runner(argv, **kwargs):
        return _completed(0, stdout="  Connecting to 'nabla'...\n  Enable all 1 tools? [Y/n/select]:\n  Cancelled.\n")

    with pytest.raises(hermes_connect.HermesConnectError) as exc:
        hermes_connect.connect_hermes(
            which=_fake_which({"hermes": "C:/bin/hermes.exe", "nabla": "C:/bin/nabla.exe"}),
            runner=runner,
        )
    assert exc.value.code == "mcp_register_failed"
    assert (home / "config.yaml").read_bytes() == before
    assert reports.get_agent("hermes") is None


def test_hermes_mcp_add_exit_zero_failed_save_anyway_is_rejected_and_rolls_back(tmp_path, monkeypatch):
    """hermes mcp add 가 ✗ Failed to connect 뒤 Save config anyway 로 망가진 항목을 써도 실패시키고 원본 config.yaml 을 복원한다."""
    _, home = _setup_env(tmp_path, monkeypatch)
    before = (home / "config.yaml").read_bytes()

    def runner(argv, **kwargs):
        # 깨진 항목을 일부러 덮어쓴다
        (home / "config.yaml").write_text(
            "mcp_servers:\n  nabla:\n    command: nabla\n    args:\n      - mcp\n      - --connection\n      - hermes\n    enabled: true\n",
            encoding="utf-8",
        )
        return _completed(
            0,
            stdout="  Connecting to 'nabla'...\n  ✗ Failed to connect: refused\n  Save config anyway (you can test later)? [y/N]:\n  ✓ Saved 'nabla'\n",
        )

    with pytest.raises(hermes_connect.HermesConnectError) as exc:
        hermes_connect.connect_hermes(
            which=_fake_which({"hermes": "C:/bin/hermes.exe", "nabla": "C:/bin/nabla.exe"}),
            runner=runner,
        )
    assert exc.value.code == "mcp_register_failed"
    assert (home / "config.yaml").read_bytes() == before
    assert reports.get_agent("hermes") is None


def test_hermes_mcp_add_exit_zero_without_config_entry_is_rejected(tmp_path, monkeypatch):
    """출력에 ✓ Saved 가 있어도 실제 config.yaml 에 항목이 없으면 실패다."""
    _, home = _setup_env(tmp_path, monkeypatch)

    def runner(argv, **kwargs):
        return _completed(0, stdout="  ✓ Connected! Found 3 tool(s)\n  ✓ Saved 'nabla' to config.yaml\n")

    with pytest.raises(hermes_connect.HermesConnectError) as exc:
        hermes_connect.connect_hermes(
            which=_fake_which({"hermes": "C:/bin/hermes.exe", "nabla": "C:/bin/nabla.exe"}),
            runner=runner,
        )
    assert exc.value.code == "mcp_register_failed"


def test_hermes_connect_succeeds_only_with_verified_config_and_disconnect_cleans_up(tmp_path, monkeypatch):
    _, home = _setup_env(tmp_path, monkeypatch)

    def runner(argv, **kwargs):
        if argv[1:3] == ["mcp", "add"]:
            idx = argv.index("--args")
            cmd = argv[argv.index("--command") + 1]
            args = argv[idx + 1:]
            doc = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
            doc.setdefault("mcp_servers", {})["nabla"] = {"command": cmd, "args": args, "enabled": True}
            (home / "config.yaml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
            return _completed(0, stdout="  ✓ Connected! Found 8 tool(s)\n  ✓ Saved 'nabla' to config.yaml\n")
        if argv[1:3] == ["mcp", "remove"]:
            doc = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
            (doc.get("mcp_servers") or {}).pop("nabla", None)
            (home / "config.yaml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
            return _completed(0, stdout="  ✓ Removed 'nabla'\n")
        return _completed(0)

    which = _fake_which({"hermes": "C:/bin/hermes.exe", "nabla": "C:/bin/nabla.exe"})
    before = hermes_connect.connect_status(which=which)
    assert before["installed"] is True
    assert before["connected"] is False
    assert before["state"] == "not_connected"

    after = hermes_connect.connect_hermes(which=which, runner=runner)
    assert after["connected"] is True
    assert after["state"] == "connected"
    assert after["mcp_configured"] is True
    assert after["connection_id"] == "hermes"
    assert "claude" in after["allowed_agents"]
    assert "hermes" not in after["allowed_agents"]

    conn = tasks.get_connection("hermes")
    assert conn is not None and conn["kind"] == "personal" and conn["service"] == "hermes"
    assert conn["can"]["chat_operate"] is True and conn["can"]["report"] is True
    assert reports.get_agent("hermes") is not None

    # 해제 뒤에는 다시 연결해도 새 연결 id 로 복구된다
    gone = hermes_connect.disconnect_hermes(which=which, runner=runner)
    assert gone["connected"] is False
    assert gone["mcp_configured"] is False

    again = hermes_connect.connect_hermes(which=which, runner=runner)
    assert again["connected"] is True
    assert again["connection_id"] == "hermes-2"


def test_hermes_connect_not_installed_returns_clear_guidance(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    with pytest.raises(hermes_connect.HermesConnectError) as exc:
        hermes_connect.connect_hermes(which=_fake_which({}))
    assert exc.value.code == "not_installed"
    assert exc.value.action == "install"


def test_interval_schedule_label_produces_readable_schedules():
    assert automation_sources.interval_schedule_label({"kind": "interval", "minutes": 30}) == "Every 30 minutes"
    assert automation_sources.interval_schedule_label({"kind": "every", "every_seconds": 3600}) == "Every hour"
    assert automation_sources.interval_schedule_label({"kind": "interval", "hours": 2}) == "Every 2 hours"
    assert automation_sources.interval_schedule_label({"kind": "cron", "expr": "0 9 * * *"}) is None


def test_frontend_pure_models_cover_hermes_connect_dedupe_labels_and_routines():
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node not on PATH")
    script = """
import assert from 'node:assert/strict'
import { friendlyModelLabel } from './frontend/src/lib/format.js'
import { dedupeHermesBaseAgents } from './frontend/src/lib/agentCard.js'
import { providerRowState, subscriptionRows } from './frontend/src/features/agent-hub/connect/connectModel.js'
import { hermesConnectView, hermesErrorView } from './frontend/src/features/agent-hub/connect/hermesConnectModel.js'
import { agentRoutineRows, routineWhen } from './frontend/src/lib/routinesCopy.js'
import { cronText } from './frontend/src/lib/cronText.js'
import { keeperOf, triggerOf } from './frontend/src/lib/routineRows.js'

// 1. Raw model IDs become human-readable labels
assert.equal(friendlyModelLabel(null, 'claude-sonnet-4-6'), 'Claude Sonnet 4.6')
assert.equal(friendlyModelLabel(null, 'anthropic/claude-sonnet-5-5'), 'Claude Sonnet 5.5')
assert.equal(friendlyModelLabel(null, 'agent-default'), 'Default model')

// 2. Duplicate "Hermes · personal" base cards collapse to one
const dupes = [
  { id: 'hermes-0123456789abcdef01234567', name: 'Hermes · personal', harness_id: 'hermes', enabled: true },
  { id: 'hermes', name: 'Hermes · personal', harness_id: 'hermes', enabled: true },
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', enabled: true },
]
const kept = dedupeHermesBaseAgents(dupes)
assert.deepEqual(kept.map((a) => a.id), ['hermes', 'claude'])

// 3. Usable Hermes never shows "Sign in" on Providers
const subs = subscriptionRows(
  { installed: [{ id: 'hermes', name: 'Hermes', agent_id: 'hermes', enabled: true, website: 'https://hermes-agent.nousresearch.com' }], available: [], logins: {}, distros: [] },
  [{ id: 'hermes', name: 'Hermes · personal', harness_id: 'hermes', runtime: 'cli', enabled: true }],
)
const hermesRow = subs.find((r) => r.id === 'hermes')
const usableView = providerRowState(hermesRow, { installed: true, logged_in: null }, { loaded: true })
assert.notEqual(usableView.action?.label, 'Sign in')
assert.equal(usableView.action?.kind, 'hermes-connect')
const connectedView = providerRowState(hermesRow, { installed: true, logged_in: null }, { loaded: true, hermesConnected: true })
assert.equal(connectedView.state, 'connected')
assert.equal(connectedView.action, null)

// 4. Hermes connect view covers ready, connected, and failure recovery
assert.equal(hermesConnectView({ installed: true, connected: false, profiles: [{ name: 'personal' }] }).stage, 'ready')
assert.equal(hermesConnectView({ installed: true, connected: true, selected_profile: 'personal', profiles: [{ name: 'personal' }], allowed_agents: ['claude'] }).stage, 'connected')
const err = hermesErrorView({ error: { title: "Couldn't finish connecting Hermes", guidance: 'Try again.', action: 'retry' } })
assert.equal(err.title, "Couldn't finish connecting Hermes")

// 5. Routine schedules read as words and never say Unknown. Routines lists only Nabla's own routines (D745):
//    a Hermes cron job shows up there once Hermes Import has brought it into Nabla.
const imported = agentRoutineRows([
  { id: 'morning-digest', name: 'Morning digest', kind: 'routine', enabled: true, owner: { agent_id: 'hermes' }, source: { job_id: 'p:1' }, run: { profile: 'personal' }, trigger: { kind: 'schedule', cron: '30 7,18 * * *', timezone: 'Asia/Seoul' } },
  { id: 'hermes-live', name: 'Not imported', kind: 'routine', source: 'hermes', schedule: '0 9 * * *', enabled: true, owner: { agent_id: 'hermes' }, details: { schedule_raw: '0 9 * * *' } },
])
assert.deepEqual(imported.map((row) => row.id), ['morning-digest'])
assert.equal(imported[0].owner.id, 'hermes')
assert.equal(routineWhen(imported[0]), 'Every day at 07:30 and 18:30')
assert.equal(cronText('30 7,18 * * *'), 'Every day at 07:30 and 18:30')
assert.equal(triggerOf({ schedule: '', details: { schedule_raw: '0 9 * * *' } }).label, '0 9 * * *')
assert.equal(keeperOf({ source: 'hermes', details: { profile: 'profile-5d5b2574' } }).label, 'Hermes')
assert.equal(keeperOf({ source: 'hermes', details: { profile: 'atlas' } }).label, 'Hermes (atlas)')
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
