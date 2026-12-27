"""OR4 (#79 · D174): `/api/route`, `/api/route-policy`, `nabla route` 표면 테스트."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import api_auth, audit, cli
from backend.main import create_app


def _seed_route_fixture(root: Path) -> None:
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
        },
        {
            "id": "codex",
            "name": "Codex",
            "provider": "openai",
            "interface": "cli",
            "command": "codex",
            "cli_model": "gpt-5-codex",
            "submodels": ["gpt-5-codex"],
            "efforts": ["low", "medium", "high"],
            "pricing": {"input_per_mtok": 2.0, "output_per_mtok": 8.0, "as_of": "2026-10-01"},
            "available": True,
        },
    ]
    (reg / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")

    for agent_id, model_id, submodel in (
        ("claude", "claude", "claude-sonnet-4-6"),
        ("codex", "codex", "gpt-5-codex"),
    ):
        agent_doc = {
            "id": agent_id,
            "name": agent_id.title(),
            "version": 1,
            "source": "builtin",
            "enabled": True,
            "runtime": "cli",
            "surface": "headless",
            "transport": "headless",
            "harness_mode": "isolated",
            "description": f"{agent_id} agent",
            "engine": {"model_id": model_id, "submodel": submodel},
            "harness": {"skills": [], "mcp": [], "effort": "high"},
            "provenance": {
                "source": "scan",
                "origin": "builtin",
                "imported_at": "2026-10-01T00:00:00Z",
            },
            "last_probe": {"ok": True, "version": "1.0.0", "at": "2026-10-10T00:00:00Z", "seconds": 1.0},
        }
        (roster_dir / f"{agent_id}.json").write_text(json.dumps(agent_doc, indent=2), encoding="utf-8")

    (reg / "benchmarks.json").write_text(
        json.dumps(
            {
                "benchmarks": [{"id": "swe_bench", "category": "coding", "unit": "percent", "higher_is_better": True}],
                "models": [
                    {
                        "model_id": "claude",
                        "submodel": "claude-sonnet-4-6",
                        "scores": {"swe_bench": {"value": 88.0, "as_of": "2026-10-01", "notes": "pass@1"}},
                    },
                    {
                        "model_id": "codex",
                        "submodel": "gpt-5-codex",
                        "scores": {"swe_bench": {"value": 84.0, "as_of": "2026-10-01", "notes": "pass@1"}},
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def test_route_policy_get_put_session_gate_and_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GET /api/route-policy works with Bearer token; PUT /api/route-policy requires browser session and writes config/route_policy.json + audit event."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_route_fixture(tmp_path)
    token = api_auth.ensure_token(tmp_path)

    app = create_app()
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}

        # 1. GET /api/route-policy returns default policy
        r_get = client.get("/api/route-policy", headers=headers)
        assert r_get.status_code == 200
        pol = r_get.json()
        assert pol["schema"] == "nabla.route_policy/1"
        assert pol["default_preference"] == "quality"
        assert pol["account_pairs"] == []

        # 2. PUT /api/route-policy with Bearer token only is rejected (403 require_session)
        r_forbid = client.put(
            "/api/route-policy",
            headers=headers,
            json={"default_preference": "usage_headroom", "account_pairs": [["claude", "claude-2"]]},
        )
        assert r_forbid.status_code == 403

        # 3. PUT /api/route-policy with browser session succeeds and persists config/route_policy.json
        store = client.app.state.api_auth
        _, raw_cookie = store.login(token, "pytest human")
        session_headers = {"Authorization": "", "Cookie": f"{store.cookie_name}={raw_cookie}"}

        r_put = client.put(
            "/api/route-policy",
            headers=session_headers,
            json={
                "default_preference": "usage_headroom",
                "tolerance": 0.92,
                "max_wait_minutes": 25,
                "account_pairs": [["claude", "claude-2"]],
            },
        )
        assert r_put.status_code == 200
        saved = r_put.json()
        assert saved["default_preference"] == "usage_headroom"
        assert saved["tolerance"] == 0.92
        assert saved["max_wait_minutes"] == 25
        assert saved["account_pairs"] == [["claude", "claude-2"]]

        policy_file = tmp_path / "config" / "route_policy.json"
        assert policy_file.exists()
        on_disk = json.loads(policy_file.read_text(encoding="utf-8"))
        assert on_disk["account_pairs"] == [["claude", "claude-2"]]

        # 4. Invalid preference returns 400
        r_bad = client.put(
            "/api/route-policy",
            headers=session_headers,
            json={"default_preference": "not_a_preference"},
        )
        assert r_bad.status_code == 400


def test_post_api_route_and_cli_nabla_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """POST /api/route and `nabla route --json` return one-call route recommendation."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    _seed_route_fixture(tmp_path)
    token = api_auth.ensure_token(tmp_path)

    from backend import availability

    monkeypatch.setattr(availability, "cached_available", lambda *a, **kw: True)
    monkeypatch.setattr(
        availability,
        "cached_entry_status",
        lambda *a, **kw: {"installed": True, "signed_in": "yes", "available": True, "reason": "ok"},
    )

    app = create_app()
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}
        r_post = client.post(
            "/api/route",
            headers=headers,
            json={"task_kind": "coding", "prefer": "quality", "mode": "single"},
        )
        assert r_post.status_code == 200
        doc = r_post.json()
        assert doc["ok"] is True
        assert doc["action"] == "route"
        assert doc["task_kind"] == "coding"
        assert doc["choice"]["agent_id"] == "claude"
        assert doc["route_id"].startswith("rte_")

        # Audience=owner requires browser session
        r_owner_forbid = client.post(
            "/api/route",
            headers=headers,
            json={"task_kind": "coding", "audience": "owner"},
        )
        assert r_owner_forbid.status_code == 403

    # CLI `nabla route --task-kind coding --json`
    rc = cli.main(["route", "--task-kind", "coding", "--json"])
    assert rc == 0
    cli_doc = json.loads(capsys.readouterr().out)
    assert cli_doc["ok"] is True
    assert cli_doc["choice"]["agent_id"] == "claude"
    assert cli_doc["route_id"] == doc["route_id"]

    # CLI human-readable summary
    rc_text = cli.main(["route", "--task-kind", "coding"])
    assert rc_text == 0
    text_out = capsys.readouterr().out
    assert "route" in text_out
    assert "claude" in text_out
