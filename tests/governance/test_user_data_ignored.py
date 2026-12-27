"""Builder Studio 에이전트를 만든 뒤에도 개발 체크아웃의 `git status --porcelain` 이 빈 채다(D195 · D172 §5.4 · §5.6 의 5).

정의(`registry/roster/<id>.json`) · 페르소나(`registry/souls/<id>.md`)의 새 파일은 무시되고 이미 추적되는 파일은 그대로 추적된다.
바인딩(`config/agent-bindings/`)과 판 기록(`config/agent_revisions/`)은 `/config/` 아래다. 임시 레포에 이 레포의 `.gitignore` 를 그대로
두고, 저장소가 실제로 쓰는 자리에 쓰게 한 뒤 재본다 — 경로를 손으로 적은 목록과 비교하지 않는다.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from backend import agent_specs, atomic_io, harness_catalog, repository_edit, roster

from _agent_specs import base_doc, body, make_world
from _paths import REPO_ROOT


def _git(repo, *args) -> str:
    out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=True)
    return out.stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    world = make_world(tmp_path, monkeypatch)              # 데이터 뿌리 = 임시 레포 자리
    shutil.copyfile(REPO_ROOT / ".gitignore", world / ".gitignore")
    _git(world, "init", "-q")
    _git(world, "config", "user.email", "fixture@example.invalid")
    _git(world, "config", "user.name", "fixture")
    _git(world, "config", "core.autocrlf", "false")
    # 이미 추적되는 기본 등록, 카탈로그와 페르소나
    catalog = world / "registry" / "harnesses.json"
    atomic_io.write_json(catalog, {"harnesses": [{"id": "claude", "headless": None, "measured": False}]})
    (world / "registry" / "souls" / "explorer.md").write_text("Shared soul.\n", encoding="utf-8")
    _git(world, "add", "-f", ".gitignore", "registry/roster/claude.json", "registry/souls/explorer.md")
    _git(world, "add", "-A")
    _git(world, "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "-m", "fixture")
    return world


def test_machine_updates_leave_tracked_definitions_clean(repo):
    current = roster.get_agent("claude")
    probe = {"ok": True, "warnings": []}
    headless = {"args": ["-p", "{prompt}"], "measured_on": "2026-12-02"}
    roster.save_agent({**current, "enabled": False, "last_probe": probe,
                       "engine": {**current["engine"], "headless": headless}})
    harness_catalog.record_headless("claude", ["claude", "-p", "{prompt}"], when="2026-12-02")
    assert _git(repo, "status", "--porcelain") == ""
    assert _git(repo, "ls-files", "config/agent-state") == ""
    state = json.loads(roster.state_path("claude").read_bytes())
    assert state == {"enabled": False, "last_probe": probe, "headless": headless}
    saved = next(doc for doc in roster.list_agents() if doc["id"] == "claude")
    assert saved == roster.get_agent("claude")
    assert saved["enabled"] is False and saved["last_probe"] == probe
    assert saved["engine"]["headless"] == headless
    assert harness_catalog.get("claude")["measured_on"] == "2026-12-02"


def test_legacy_machine_state_is_read_then_split_and_can_be_cleared(repo):
    path = roster.agent_path("claude")
    legacy = {**roster.get_agent("claude"), "enabled": False, "last_probe": {"ok": False}}
    atomic_io.write_json(path, legacy)
    assert roster.get_agent("claude") == legacy
    atomic_io.write_json(roster.state_path("claude"), {"enabled": True})
    legacy["enabled"] = True
    assert roster.get_agent("claude") == legacy
    roster.save_agent(legacy)
    assert roster.get_agent("claude") == legacy
    assert "last_probe" not in json.loads(path.read_bytes())
    assert _git(repo, "status", "--porcelain") == ""
    legacy.pop("last_probe")
    roster.save_agent(legacy)
    assert "last_probe" not in roster.get_agent("claude")


def test_deleting_and_recreating_an_agent_drops_its_state(repo):
    doc = base_doc("local-agent", "claude-code", engine={"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(repo / "local-profile")}})
    roster.save_agent({**doc, "enabled": False})
    roster.delete_agent(doc["id"])
    assert not roster.state_path(doc["id"]).exists()
    roster.save_agent(doc)
    assert "enabled" not in roster.get_agent(doc["id"])


def test_new_studio_agents_leave_the_checkout_clean(repo):
    made = agent_specs.create(body(harness={"effort": "high"}))
    aid = made["agent"]["id"]
    agent_specs.update(aid, {**body(persona="Changed."), "base_revision": 1})
    assert (repo / "config" / "agent-bindings" / f"{aid}.json").is_file()
    assert (repo / "config" / "agent_revisions" / aid / "r1.json").is_file()
    assert (repo / "registry" / "souls" / f"{aid}.md").is_file()
    assert _git(repo, "status", "--porcelain") == ""


def test_tracked_roster_and_soul_files_stay_tracked(repo):
    current = roster.get_agent("claude")
    roster.save_agent({**current, "name": "Claude Code (renamed)"}, base_version=repository_edit.version_of(current))
    (repo / "registry" / "souls" / "explorer.md").write_text("Shared soul, edited.\n", encoding="utf-8")
    assert sorted(_git(repo, "status", "--porcelain").splitlines()) == [" M registry/roster/claude.json",
                                                                       " M registry/souls/explorer.md"]
    roster.save_agent(base_doc("brand-new-base", "claude-code", engine={"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(repo / "new-base-profile")}}))              # 새 등록도 사용자 데이터다
    assert "brand-new-base" not in _git(repo, "status", "--porcelain")
