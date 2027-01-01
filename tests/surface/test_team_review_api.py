"""팀 점검 REST(`GET /api/structures/{id}/review`)와 CLI(`nabla teams review`) 표면 시험(D914)."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from _surface_helpers import isolate_storage
from backend import api_auth, atomic_io, cli, engine_usage, route_capabilities, team_review
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth

DAY_NOW = "2026-12-30"
DAY_BEFORE = "2026-12-20"
TODAY = date(2026, 12, 31)


@pytest.fixture(autouse=True)
def _reset_engine_ledger() -> None:
    engine_usage._reset_for_tests()
    yield
    engine_usage._reset_for_tests()


def _seed_team_and_activity(root: Path) -> None:
    (root / "registry" / "roster").mkdir(parents=True, exist_ok=True)
    (root / "structures").mkdir(parents=True, exist_ok=True)
    (root / "audit").mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(root / "registry" / "roster" / "lead_app.json", {
        "id": "lead_app",
        "name": "App lead",
        "version": 1,
        "source": "user",
        "enabled": True,
        "runtime": "cli",
        "engine": {"model_id": "claude", "submodel": "claude-opus-5-6"},
        "harness": {"effort": "max"},
    })
    atomic_io.write_json(root / "registry" / "roster" / "ui_dev.json", {
        "id": "ui_dev",
        "name": "UI developer",
        "version": 1,
        "source": "user",
        "enabled": True,
        "runtime": "cli",
        "engine": {"model_id": "codex", "submodel": "gpt-5-4"},
        "harness": {"effort": "high"},
    })
    atomic_io.write_json(root / "registry" / "roster" / "copywriter.json", {
        "id": "copywriter",
        "name": "Copywriter",
        "version": 1,
        "source": "user",
        "enabled": True,
        "runtime": "cli",
        "engine": {"model_id": "claude", "submodel": "claude-opus-5-6"},
        "harness": {"effort": "medium"},
    })
    atomic_io.write_json(root / "structures" / "nabla_app.json", {
        "meta": {"id": "nabla_app", "name": "Nabla App", "version": 1, "status": "saved", "description": "App team"},
        "graph": {
            "nodes": [
                {"id": "lead-app", "kind": "agent", "agent_ref": "lead_app", "role": {"title": "App lead"}},
                {"id": "ui-dev", "kind": "agent", "agent_ref": "ui_dev", "role": {"title": "UI developer"}},
                {"id": "copy", "kind": "agent", "agent_ref": "copywriter", "role": {"title": "Copywriter"}},
            ],
            "edges": [],
            "parallel_groups": [],
            "final_output": "lead-app",
        },
        "policy": {"orchestration": {"mode": "dynamic", "conductor": "lead-app"}},
    })
    for i in range(12):
        atomic_io.append_jsonl(root / "audit" / f"{DAY_NOW}.jsonl", {
            "ts": f"{DAY_NOW}T10:{i:02d}:00Z",
            "kind": "usage.sample",
            "session_id": "chat:t-lead",
            "connection": "chat-engine",
            "agent_id": "squad--nabla_app",
            "payload": {
                "transport": "engine",
                "span_id": f"{engine_usage.SPAN_PREFIX}lead{i:028x}",
                "instance": "claudeAgent",
                "driver": "claudeAgent",
                "model": "claude-opus-5-6",
                "status": "completed",
                "tokens_total": 1000,
                "seconds": 3600.0,
                "thread_id": "t-lead",
            },
        })
    for i in range(8):
        atomic_io.append_jsonl(root / "audit" / f"{DAY_NOW}.jsonl", {
            "ts": f"{DAY_NOW}T11:{i:02d}:00Z",
            "kind": "usage.sample",
            "session_id": f"chat:t-ui-{i}",
            "connection": "chat-engine",
            "agent_id": "ui_dev",
            "payload": {
                "transport": "engine",
                "span_id": f"{engine_usage.SPAN_PREFIX}uidev{i:027x}",
                "instance": "codex",
                "driver": "codex",
                "model": "gpt-5-4",
                "status": "completed",
                "tokens_total": 500,
                "seconds": 1800.0,
                "thread_id": f"t-ui-{i}",
                "parent_thread_id": "t-lead",
                "subagent": True,
            },
        })
    atomic_io.append_jsonl(root / "audit" / f"{DAY_BEFORE}.jsonl", {
        "ts": f"{DAY_BEFORE}T10:00:00Z",
        "kind": "usage.sample",
        "session_id": "chat:t-lead",
        "connection": "chat-engine",
        "agent_id": "squad--nabla_app",
        "payload": {
            "transport": "engine",
            "span_id": f"{engine_usage.SPAN_PREFIX}before{0:026x}",
            "instance": "claudeAgent",
            "driver": "claudeAgent",
            "model": "claude-opus-5-6",
            "status": "completed",
            "tokens_total": 1000,
            "seconds": 7200.0,
            "thread_id": "t-lead",
        },
    })


def test_team_review_rest_and_cli_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """REST 200/404/422 와 서버 없는 CLI(`id` · 이름 · `--json` · 글 출력 · 없는 팀 종료 2)를 확인한다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    isolate_storage(tmp_path, monkeypatch, copy_registry=True, set_root=True)
    _seed_team_and_activity(tmp_path)
    token = api_auth.ensure_token(tmp_path)
    monkeypatch.setattr("backend.team_review._selection_changes", lambda *a, **kw: ([], [], []))
    real_review = team_review.review
    monkeypatch.setattr(
        team_review,
        "review",
        lambda team_id, period="7d", **kw: real_review(team_id, period=period, today=TODAY, **kw),
    )

    # 1) CLI --json (id 와 이름 모두) - 서버 없이 돈다
    assert cli.main(["teams", "review", "nabla_app", "--json"]) == 0
    cli_by_id = json.loads(capsys.readouterr().out)
    assert cli.main(["teams", "review", "Nabla App", "--json"]) == 0
    cli_by_name = json.loads(capsys.readouterr().out)
    assert cli_by_id == cli_by_name

    # 2) CLI 사람용 글 출력
    assert cli.main(["teams", "review", "nabla app"]) == 0
    text = capsys.readouterr().out
    assert "Nabla App, last 7 days" in text
    assert "Time worked" in text and "16.0 h (2.0 h before)" in text
    assert "Work" in text and "App lead 75%" in text and "UI developer 25%" in text
    assert "Suggested changes" in text and "Copywriter was not used: 0 of 20 turns" in text

    # 3) 없는 팀은 종료 2
    assert cli.main(["teams", "review", "no_such_team"]) == 2
    assert "team not found" in capsys.readouterr().err

    # 4) REST 200 · 404 · 422 및 CLI --json 과 일치
    app = create_app()
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}
        ok = client.get("/api/structures/nabla_app/review", params={"period": "7d"}, headers=headers)
        assert ok.status_code == 200, ok.text
        assert ok.json() == cli_by_id

        ok30 = client.get("/api/structures/nabla_app/review", params={"period": "30d"}, headers=headers)
        assert ok30.status_code == 200 and ok30.json()["period"]["id"] == "30d"

        missing = client.get("/api/structures/no_such_team/review", headers=headers)
        assert missing.status_code == 404 and missing.json()["detail"] == "Structure not found"

        bad = client.get("/api/structures/nabla_app/review", params={"period": "14d"}, headers=headers)
        assert bad.status_code == 422


def test_team_review_route_is_host_only_in_capabilities() -> None:
    """팀 점검 라우트는 Usage 와 마찬가지로 HOST 전용이다."""
    assert route_capabilities.ROUTE_CAPABILITIES[("GET", "/api/structures/{structure_id}/review")] == route_capabilities.HOST
