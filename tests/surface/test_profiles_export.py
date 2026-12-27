"""통합 프로필 CLI(`nabla agents profile|export`) 및 REST(`/api/registry/profiles`) 표면 테스트 (OR1 · R3)."""
from __future__ import annotations
from _optional import needs_seed_roster

import io
import json
import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import agent_profiles, api_auth, cli
from backend.main import create_app


def _seed_surface_fixture(root: Path) -> None:
    reg = root / "registry"
    roster_dir = reg / "roster"
    roster_dir.mkdir(parents=True, exist_ok=True)
    (reg / "souls").mkdir(parents=True, exist_ok=True)
    (root / "runs" / "cache").mkdir(parents=True, exist_ok=True)

    models = [
        {
            "id": "claude",
            "name": "Claude Code",
            "provider": "anthropic",
            "interface": "cli",
            "command": "claude",
            "cli_model": "claude-sonnet-4-6",
            "submodels": ["claude-sonnet-4-6"],
            "efforts": ["low", "medium", "high"],
            "pricing": {"input_per_mtok": 3.0, "output_per_mtok": 15.0, "as_of": "2026-10-01"},
            "available": True,
        }
    ]
    (reg / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")

    agent_doc = {
        "id": "claude",
        "name": "Claude Code",
        "version": 1,
        "source": "builtin",
        "enabled": True,
        "runtime": "cli",
        "surface": "headless",
        "transport": "headless",
        "harness_mode": "isolated",
        "description": "Claude agent (C:\\Users\\alice\\.claude\\settings.json) user@example.com",
        "engine": {"model_id": "claude", "submodel": "claude-sonnet-4-6"},
        "harness": {"soul": "claude.md", "skills": [], "mcp": ["filesystem"], "effort": "medium"},
        "provenance": {
            "source": "scan",
            "origin": "C:\\Users\\alice\\.claude\\settings.json",
            "imported_at": "2026-10-01T00:00:00Z",
        },
        "last_probe": {"ok": True, "version": "1.0.0", "at": "2026-10-10T00:00:00Z", "seconds": 1.0},
    }
    (roster_dir / "claude.json").write_text(json.dumps(agent_doc, indent=2), encoding="utf-8")
    (reg / "souls" / "claude.md").write_text("Owner-only soul text", encoding="utf-8")
    (reg / "mcp.json").write_text(
        json.dumps([{"id": "filesystem", "name": "Filesystem", "enabled": True}], indent=2),
        encoding="utf-8",
    )
    (reg / "benchmarks.json").write_text(
        json.dumps({
            "benchmarks": [{"id": "synth_eval", "category": "coding", "unit": "percent", "higher_is_better": True}],
            "models": [{
                "model_id": "claude",
                "submodel": "claude-sonnet-4-6",
                "scores": {"synth_eval": {"value": 80.0, "as_of": "2026-10-01", "notes": "pass@1"}},
            }],
        }, indent=2),
        encoding="utf-8",
    )


def test_cli_export_and_rest_profiles_parity_and_zero_leak_invariant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R3: `nabla agents export --json` 과 `GET /api/registry/profiles` 가 스키마·필드에서 일치하고 `@` 및 로컬 경로가 0건이다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_surface_fixture(tmp_path)
    token = api_auth.ensure_token(tmp_path)

    # 1. Run CLI `nabla agents export --json`
    rc = cli.main(["agents", "export", "--json"])
    assert rc == 0
    cli_raw = capsys.readouterr().out
    assert "@" not in cli_raw
    assert "C:\\" not in cli_raw and "/Users/" not in cli_raw and "/home/" not in cli_raw
    cli_doc = json.loads(cli_raw)

    assert cli_doc["schema"] == "nabla.agent_profiles/1"
    assert cli_doc["audience"] == "agent"
    assert isinstance(cli_doc["sources"], list)
    # 'aa' and 'openrouter' are not in agent-audience export sources
    assert all(s["id"] not in ("aa", "openrouter") for s in cli_doc["sources"])
    assert len(cli_doc["agents"]) == 1

    exported_agent = cli_doc["agents"][0]
    assert exported_agent["agent_id"] == "claude"
    assert "host_only" in exported_agent
    for host_sec in agent_profiles.HOST_SECTIONS:
        assert host_sec not in exported_agent
        assert host_sec in exported_agent["host_only"]

    # 2. Call REST `GET /api/registry/profiles`
    app = create_app()
    with TestClient(app) as client:
        resp = client.get("/api/registry/profiles", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200
        rest_doc = resp.json()

    assert rest_doc["schema"] == cli_doc["schema"]
    assert rest_doc["audience"] == cli_doc["audience"]
    assert [s["id"] for s in rest_doc["sources"]] == [s["id"] for s in cli_doc["sources"]]
    assert len(rest_doc["agents"]) == len(cli_doc["agents"])
    assert set(rest_doc["agents"][0].keys()) == set(cli_doc["agents"][0].keys())
    assert set(rest_doc["agents"][0]["host_only"].keys()) == set(cli_doc["agents"][0]["host_only"].keys())


def test_cli_profile_and_non_interactive_owner_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R3: `nabla agents profile <id>` 정상/미존재 처리와 비대화형 `--audience owner` 차단(exit 2)."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_surface_fixture(tmp_path)

    # Valid agent JSON
    monkeypatch.setattr(cli, "_interactive", lambda: False)
    assert cli.main(["agents", "profile", "claude", "--json"]) == 0
    prof_doc = json.loads(capsys.readouterr().out)
    assert prof_doc["agent_id"] == "claude"
    assert "soul_text" not in prof_doc["persona"]

    # Valid agent text summary
    assert cli.main(["agents", "profile", "claude"]) == 0
    text_out = capsys.readouterr().out
    assert "claude  Claude Code" in text_out

    # Unknown agent -> exit 2
    assert cli.main(["agents", "profile", "nonexistent-agent", "--json"]) == 2
    capsys.readouterr()

    # Non-interactive --audience owner -> exit 2 on both profile and export
    assert cli.main(["agents", "profile", "claude", "--json", "--audience", "owner"]) == 2
    err_prof = capsys.readouterr().err
    assert "--audience owner requires an interactive terminal" in err_prof

    assert cli.main(["agents", "export", "--json", "--audience", "owner"]) == 2
    err_exp = capsys.readouterr().err
    assert "--audience owner requires an interactive terminal" in err_exp

    # Interactive terminal allows --audience owner (soul_text omitted by default per PRD §3.9, owner fields present)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    assert cli.main(["agents", "profile", "claude", "--json", "--audience", "owner"]) == 0
    owner_prof = json.loads(capsys.readouterr().out)
    assert "soul_text" not in owner_prof["persona"]
    assert "servers" in owner_prof["mcp"]["agent_config"]


def test_rest_owner_audience_requires_human_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """R3: `?audience=owner` 는 Bearer 토큰만으로는 403 이며 브라우저 세션(`require_session`)에서만 200 을 돌려준다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_surface_fixture(tmp_path)
    token = api_auth.ensure_token(tmp_path)

    app = create_app()
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Default audience=agent works with Bearer token
        r_agent = client.get("/api/registry/roster/claude/profile", headers=headers)
        assert r_agent.status_code == 200
        assert "soul_text" not in r_agent.json()["persona"]
        assert "servers" not in r_agent.json()["mcp"]["agent_config"]

        # 2. Unknown agent -> 404, invalid audience -> 400
        assert client.get("/api/registry/roster/no-such-agent/profile", headers=headers).status_code == 404
        assert client.get("/api/registry/roster/claude/profile?audience=invalid", headers=headers).status_code == 400
        assert client.get("/api/registry/profiles?audience=invalid", headers=headers).status_code == 400

        # 3. audience=owner with only Bearer token -> 403
        r_forbid_1 = client.get("/api/registry/profiles?audience=owner", headers=headers)
        assert r_forbid_1.status_code == 403
        r_forbid_2 = client.get("/api/registry/roster/claude/profile?audience=owner", headers=headers)
        assert r_forbid_2.status_code == 403

        # 4. Unlock browser session via api_auth.login, then audience=owner succeeds (200)
        store = client.app.state.api_auth
        _, raw_cookie = store.login(token, "pytest human")
        session_headers = {"Authorization": "", "Cookie": f"{store.cookie_name}={raw_cookie}"}

        r_owner_list = client.get("/api/registry/profiles?audience=owner", headers=session_headers)
        assert r_owner_list.status_code == 200
        assert r_owner_list.json()["audience"] == "owner"

        r_owner_one = client.get("/api/registry/roster/claude/profile?audience=owner", headers=session_headers)
        assert r_owner_one.status_code == 200
        assert "soul_text" not in r_owner_one.json()["persona"]
        assert "servers" in r_owner_one.json()["mcp"]["agent_config"]


@needs_seed_roster
def test_cli_export_real_registry_no_pii_or_paths(capsys: pytest.CaptureFixture[str]) -> None:
    """실제 레지스트리를 대상으로 `nabla agents export --json` 실행 시 0 종료, 유효 JSON, `@` 및 로컬 경로 0건."""
    code = cli.main(["agents", "export", "--json"])
    assert code == 0
    raw = capsys.readouterr().out
    doc = json.loads(raw)
    assert doc["schema"] == "nabla.agent_profiles/1"
    assert doc["audience"] == "agent"
    assert len(doc["agents"]) > 0
    assert "@" not in raw
    assert not re.search(r"(?<![a-zA-Z])[A-Za-z]:[\\/]", raw)
    assert not re.search(r"(?:/Users/|/home/|\\\\)", raw)


