"""CLI 설정 요약의 HTTP 계약과 테스트용 비밀값의 미노출(D695)."""
from __future__ import annotations

import json
import logging

import pytest
from starlette.testclient import TestClient

from backend import roster
from backend.main import create_app

URL = "/api/registry/roster/{}/settings"
ENV_CANARY = "fixture-env-value-canary"
HELPER_CANARY = "fixture-helper-command-canary"
AUTH_CANARY = "fixture-auth-file-canary"
DOCS = {
    "claude": {"id": "claude", "name": "Claude Code", "runtime": "cli", "engine": {"command": "claude"}},
    "endpoint": {"id": "endpoint", "name": "Endpoint", "runtime": "openai_compat", "engine": {"model_id": "api"}},
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    home = tmp_path / "home"
    config = home / ".claude"
    config.mkdir(parents=True)
    (config / "settings.json").write_text(json.dumps({
        "model": "example-model", "env": {"PROVIDER_API_KEY": ENV_CANARY}, "apiKeyHelper": HELPER_CANARY,
    }), encoding="utf-8")
    (config / ".credentials.json").write_text(json.dumps({"token": AUTH_CANARY}), encoding="utf-8")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(roster, "get_agent", DOCS.get)
    monkeypatch.setattr(roster, "list_agents", lambda: list(DOCS.values()))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    with TestClient(create_app()) as c:
        yield c


def test_cli_settings_stay_in_the_response_without_secret_values(client, caplog, tmp_path):
    with caplog.at_level(logging.DEBUG):
        response = client.get(URL.format("claude"))
    assert response.status_code == 200
    body = response.json()
    assert (body["agent_id"], body["family"], body["supported"], body["exists"]) == ("claude", "claude", True, True)
    assert body["source"] == "~/.claude/settings.json"
    values = {item["key"]: item["value"] for item in body["items"]}
    assert values["model"] == "example-model"
    assert values["env"] == "PROVIDER_API_KEY"
    assert values["apiKeyHelper"] == "Set"
    for canary in (ENV_CANARY, HELPER_CANARY, AUTH_CANARY):
        assert canary not in response.text and canary not in caplog.text
    for path in (tmp_path / "data").rglob("*"):
        if path.is_file() and path.name != "api-token":
            content = path.read_bytes()
            assert all(canary.encode() not in content for canary in (ENV_CANARY, HELPER_CANARY, AUTH_CANARY))


def test_endpoint_agent_is_unsupported_and_missing_agent_is_404(client):
    response = client.get(URL.format("endpoint"))
    assert response.status_code == 200
    assert response.json()["supported"] is False and response.json()["items"] == []
    assert client.get(URL.format("absent")).status_code == 404


def test_specialized_agent_inherits_base_account_cli_settings_and_instructions(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work_dir = home / ".claude-work"
    work_dir.mkdir(parents=True)
    (work_dir / "settings.json").write_text(json.dumps({
        "model": "claude-work-model",
        "enabledPlugins": {"cad-plugin@local": True},
        "deniedMcpServers": [{"serverName": "blocked-srv"}],
    }), encoding="utf-8")
    (work_dir / "CLAUDE.md").write_text("Work account base rules.\n", encoding="utf-8")

    data_root = tmp_path / "data"
    cfg_dir = data_root / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "engine-agents.json").write_text(json.dumps({
        "schema": 1,
        "agents": {"cad-spec": {"enabled": True, "delegatable": False, "base_agent": "claude-work"}},
    }), encoding="utf-8")

    docs = {
        "claude-work": {
            "id": "claude-work", "name": "Claude Work", "runtime": "cli",
            "engine": {"command": "claude", "env": {"CLAUDE_CONFIG_DIR": str(work_dir)}},
        },
        "cad-spec": {
            "id": "cad-spec", "name": "CAD Spec", "runtime": "cli",
            "engine": {"command": "claude"},
            "provenance": {"made_as": "custom"},
        },
    }
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("NABLA_ROOT", str(data_root))
    monkeypatch.setattr(roster, "get_agent", docs.get)
    monkeypatch.setattr(roster, "list_agents", lambda: list(docs.values()))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)

    with TestClient(create_app()) as c:
        settings_res = c.get(URL.format("cad-spec"))
        assert settings_res.status_code == 200
        sbody = settings_res.json()
        assert sbody["inherited_from"] == {"id": "claude-work", "name": "Claude Work"}
        values = {item["key"]: item["value"] for item in sbody["items"]}
        assert values["model"] == "claude-work-model"
        # 특화 에이전트는 기반 계정의 플러그인 · MCP 서버를 물려받지 않는다 - 그 줄은 계정 자신의 요약에만 있다
        assert "enabledPlugins" not in values and "deniedMcpServers" not in values
        base = {item["key"]: item["value"] for item in c.get(URL.format("claude-work")).json()["items"]}
        assert (base["enabledPlugins"], base["deniedMcpServers"]) == ("cad-plugin@local", "blocked-srv")

        inst_res = c.get("/api/registry/roster/cad-spec/instructions")
        assert inst_res.status_code == 200
        ibody = inst_res.json()
        assert ibody["inherited_from"] == {"id": "claude-work", "name": "Claude Work"}
        assert any(f.get("exists") and "Work account base rules." in (f.get("text") or "") for f in ibody["files"])
