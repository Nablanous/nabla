"""새 특화 에이전트는 빈 채로 시작하고, 특화 에이전트마다 도구가 따로 선다.

특화 에이전트(만든 길의 표지 `provenance.made_as: custom`)는 기반 계정의 사용자 범위 MCP 서버 · 플러그인 · 스킬을 물려받지 않는다. 전에는 에이전트 상세의
`MCP & plugins` · `Available tools` 와 네이티브 앱이 기반 계정 폴더의 설정을 그 에이전트의 것처럼 보이고, 스위치 · 앱 넣기가 그 계정 설정을 고쳐 같은 기반의
모든 특화 에이전트가 한 벌을 나눠 썼다. 지운 에이전트의 앱 연결은 같은 id 로 새로 만든 에이전트에 그대로 붙었다.

세계는 `_chat_engine_world.world` 다(임시 데이터 뿌리 · 닫힌 엔진 포트). 기반 계정 폴더는 데이터 뿌리 밖의 임시 폴더이고, 하네스 명령은 가짜다.
"""
from __future__ import annotations

import json
import subprocess

import pytest
from starlette.testclient import TestClient

from backend import agent_specs, app_connections, atomic_io, chat_engine, harness_inventory, native_apps, roster, storage
from backend.chat_engine import EngineError
from backend.harness_inventory import context, safe, switches
from backend.harness_inventory.write import SwitchError
from backend.main import create_app

from _chat_engine_world import account, skill, world

BASE_ONLY = "base-only-server"
APPS_SERVER = chat_engine.APPS_SERVER


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def commands(monkeypatch):
    """하네스 명령 기록 - `claude plugin list --json` 에만 답한다(기반 계정에 플러그인 하나). 다른 명령은 시험이 모르는 명령이다."""
    calls: list[tuple[str, ...]] = []
    plugins = [{"id": "shared-plugin@market", "version": "1.0.0", "scope": "user", "enabled": True}]

    def fake(argv, *, env, cwd, timeout):
        tail = (safe.exe_name(argv[0]), *argv[1:])
        calls.append(tail)
        if tail != ("claude", "plugin", "list", "--json"):
            raise AssertionError(f"unexpected harness command {argv!r}")
        return subprocess.CompletedProcess(argv, 0, json.dumps(plugins), "")

    monkeypatch.setattr(context, "run_command", fake)
    harness_inventory._reset_for_tests()
    return calls


@pytest.fixture
def base(root, monkeypatch):
    """기반 계정 하나 - 계정 폴더의 `.claude.json` 에 사용자 범위 MCP 서버가, 로스터 편에 스킬 · MCP 가 있다. 새 특화 에이전트는 이 어느 것도 물려받지 않아야 한다."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    folder = account("claude-acct", root)
    (folder / ".claude.json").write_text(json.dumps({"mcpServers": {BASE_ONLY: {"command": "node", "args": ["server.js"]}}}), encoding="utf-8")
    path = storage.root() / "config" / "agent-accounts" / "claude-acct.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["harness"] = {"skills": [skill("base_skill", title="Base only skill")], "mcp": ["cad_local"]}
    atomic_io.write_json(path, doc)
    (storage.registry_dir() / "mcp.json").write_text(json.dumps([
        {"id": "cad_local", "name": "CAD Local", "transport": "stdio", "enabled": True, "command": "uv", "args": ["run", "cad"], "env": {},
         "secret_env": []},
    ]), encoding="utf-8")
    return folder


def _overlay(aid: str) -> dict:
    """라우트가 부르는 꼴 - 앱 중계를 실을 연결 id 와 이 Nabla 의 루프백 주소가 실린다."""
    return chat_engine.overlay({"agentId": aid, "revision": 1, "threadId": "t-1", "instanceId": chat_engine.instance_id(aid), "model": None,
                                "runtimeMode": "approval-required", "cwd": "C:/work/repo"},
                               conn_id=chat_engine.CONNECTION_ID, control_plane="http://127.0.0.1:8000")


def _create(name: str, **extra) -> str:
    return chat_engine.create_agent({"name": name, "baseAgent": "claude-acct", "permissionCeiling": "edits", **extra})["agentId"]


def test_a_new_specialized_agent_starts_with_no_skills_mcp_or_apps_from_its_base(root, base, commands):
    aid = _create("Fresh one", instructions="You review diffs.")
    doc = roster.get_agent(aid)
    assert doc["harness"] == {"soul": f"{aid}.md"}                              # 기반 편의 스킬 · MCP 를 복사하지 않는다
    got = _overlay(aid)
    assert got["refusal"] is None and got["mcpServers"] == {} and got["allowedTools"] == []
    assert "Base only skill" not in got["instructions"] and "에이전트 스킬" not in got["instructions"]
    assert chat_engine.find(aid).apps == []
    assert commands == []                                                       # Chat 의 목록 · 오버레이는 기반 계정 설정을 읽지 않는다


def test_the_detail_views_never_show_or_switch_the_base_accounts_mcp_servers_and_plugins(root, base, commands):
    aid = _create("Fresh one")
    before = (base / ".claude.json").read_bytes()
    with TestClient(create_app()) as client:
        body = client.get(f"/api/registry/roster/{aid}/inventory").json()
        assert (body["supported"], body["reason"], body["mcp"], body["plugins"]) == (False, harness_inventory.SPECIALIZED, None, None)
        assert BASE_ONLY not in json.dumps(body) and "shared-plugin" not in json.dumps(body)
        assert client.post(f"/api/registry/roster/{aid}/inventory/check").status_code == 400
        assert commands == []                                                   # 기반 계정 폴더를 읽는 명령이 하나도 돌지 않았다
        # 대조 - 같은 계정 폴더를 기반 에이전트로 읽으면 그 서버 · 플러그인이 있다(시험 세계가 비어서 초록인 것이 아니다)
        shared = client.get("/api/registry/roster/claude-acct/inventory").json()
        assert shared["supported"] is True and BASE_ONLY in {s["name"] for s in shared["mcp"]["items"]}
        assert "shared-plugin" in {p["name"] for p in shared["plugins"]["items"]}
    for kind, ident in (("mcp", BASE_ONLY), ("plugins", "shared-plugin@market")):
        with pytest.raises(SwitchError) as refused:
            switches.set_enabled(aid, kind, ident, False)
        assert refused.value.status == 409 and str(refused.value) == harness_inventory.SPECIALIZED
    assert (base / ".claude.json").read_bytes() == before
    assert not (base / "settings.json").exists()                                # 스위치가 기반 계정의 `deniedMcpServers` 를 쓰지 않았다


def test_native_apps_never_write_the_base_accounts_cli_config_for_a_specialized_agent(root, base, commands):
    aid = _create("Fresh one")
    view = native_apps.view(aid)
    assert view["supported"] is False and view["reason"] == harness_inventory.SPECIALIZED
    for call in (lambda: native_apps.add(aid, "filesystem"), lambda: native_apps.remove(aid, "filesystem"),
                 lambda: native_apps.sign_in(aid, "filesystem")):
        with pytest.raises(native_apps.NativeError) as refused:
            call()
        assert refused.value.status == 400 and str(refused.value) == harness_inventory.SPECIALIZED
    assert commands == []


def test_two_specialized_agents_on_one_base_keep_their_own_skills_mcp_and_apps(root, base, commands):
    first_skill, second_skill = skill("diff_review", title="Diff review"), skill("tests_first", title="Tests first")
    first = _create("First", skills=["diff_review"], mcp=["cad_local"])
    second = _create("Second", skills=["tests_first"])
    app_connections.add({"app": "filesystem", "agents": [first]})
    one, two = _overlay(first), _overlay(second)
    assert roster.get_agent(first)["harness"] == {"skills": [first_skill], "mcp": ["cad_local"]}
    assert roster.get_agent(second)["harness"] == {"skills": [second_skill]}
    assert set(one["mcpServers"]) == {"cad_local", APPS_SERVER} and two["mcpServers"] == {}
    assert "Diff review" in one["instructions"] and "Tests first" not in one["instructions"]
    assert "Tests first" in two["instructions"] and "Diff review" not in two["instructions"]
    assert chat_engine.find(first).apps and chat_engine.find(second).apps == []
    assert commands == []


def test_a_new_agent_never_takes_over_the_app_connections_of_a_removed_agent_with_the_same_id(root, base, commands):
    aid = _create("Reviewer")
    assert aid == "reviewer"
    app_connections.add({"app": "filesystem", "agents": [aid]})
    roster.delete_agent(aid)
    assert roster.get_agent(aid) is None and app_connections.has_record(aid)    # 지우기는 앱 기록을 남긴다
    assert agent_specs._free_id("Reviewer") == "reviewer-2"                     # Studio 의 만들기도 같은 판정이다
    again = _create("Reviewer")
    assert again == "reviewer-2" and chat_engine.find(again).apps == []
    assert APPS_SERVER not in _overlay(again)["mcpServers"]
    with pytest.raises(EngineError) as refused:
        _create("Reviewer", id="reviewer")
    assert refused.value.status == 409 and "app connections" in refused.value.message
    assert roster.get_agent("reviewer") is None
