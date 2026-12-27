"""실행 준비 한 곳(`backend/run_prep.py`) — 서버와 CLI 가 같은 순서·같은 거절을 한다(감사 리팩터링 2).

예전 CLI 는 평탄 결과를 재검증하지 않았다: 평탄기가 잘못된 구조를 만들면 서버는 400 인데 CLI 는 실행을 시작해
중간에야 죽었다. 재개는 이미 평탄한 스냅샷이라 다시 평탄화하지 않는다(서버·CLI 같은 규칙).
"""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from starlette.testclient import TestClient

from backend import cli, composite, harness_catalog, run_prep, storage
from backend.executor.adapters.isolation import PTY_ISOLATED_ERROR
from backend.main import create_app
from backend.schema.validator import validate_structure

from _teams import pipeline


def _team() -> dict:
    """유효한 팀 하나 — 첫 노드(thinker)가 `model` 을 든다(`broken_flattener` 가 그것을 떨어뜨린다). 모델은 추적 registry 에 있는
    claude-code · codex 뿐이고 rubric · soul 은 없다 — run_prep 은 실 `registry/` 로 검증한다."""
    team = pipeline()
    assert "model" in team["graph"]["nodes"][0]
    return team


@pytest.fixture
def broken_flattener(monkeypatch):
    """평탄기 버그 흉내 — 평탄 결과에서 첫 노드의 모델을 떨어뜨린다(구조를 **바꿨으니** `flat is not struct`)."""
    def _flatten(struct, lookup):
        out = json.loads(json.dumps(struct))
        node = out["graph"]["nodes"][0]
        node.pop("model", None)
        node.pop("agent_ref", None)
        return out, []

    monkeypatch.setattr(composite, "flatten_structure", _flatten)


def test_the_flattened_result_is_revalidated(broken_flattener):
    prep = run_prep.prepare_structure(_team())
    assert prep.stage == run_prep.REVALIDATE and prep.detail().startswith("Flattened structure invalid: ")


def test_server_and_cli_refuse_the_same_broken_flattening(broken_flattener, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    r = TestClient(create_app()).post("/api/runs", json={"query": "q", "structure": _team()})
    assert r.status_code == 400 and r.json()["detail"].startswith("Flattened structure invalid: ")

    p = tmp_path / "team.json"
    p.write_text(json.dumps(_team()), encoding="utf-8")
    code = cli.main(["run", str(p), "q", "--mock", "--json"])
    err = capsys.readouterr().err
    assert code == 2, err                                   # 실행 전 차단(종료 코드 계약 그대로)
    assert "✗ Flattened structure invalid: " in err
    assert not list((tmp_path / "runs").rglob("run.json")), "실행을 시작해 버렸다"


def test_a_resume_snapshot_is_not_flattened_again(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("재개 스냅샷을 다시 평탄화했다")

    monkeypatch.setattr(composite, "flatten_structure", _boom)
    prep = run_prep.prepare_structure(_team(), snapshot=True)
    assert prep.ok and prep.structure is not None


def test_validation_failures_keep_their_old_wording():
    bad = _team()
    bad["graph"]["final_output"] = "nope"
    prep = run_prep.prepare_structure(bad)
    assert prep.stage == run_prep.VALIDATE and prep.errors and prep.detail() == "; ".join(prep.errors)


def test_repository_lock_timeout_stops_server_and_cli_before_start(tmp_path, monkeypatch, capsys):
    from backend import repository_edit

    client = TestClient(create_app())
    @contextmanager
    def unavailable(**kwargs):
        raise TimeoutError("Repository lock timed out")
        yield
    monkeypatch.setattr(repository_edit, "transaction", unavailable)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    response = client.post("/api/runs", json={"query": "q", "structure": _team()})
    assert response.status_code == 400
    assert response.json()["detail"].startswith("Repository preparation failed: ")
    path = tmp_path / "team.json"
    path.write_text(json.dumps(_team()), encoding="utf-8", newline="\n")
    code = cli.main(["run", str(path), "q", "--mock", "--json"])
    captured = capsys.readouterr()
    assert code == 2 and "✗ Repository preparation failed: " in captured.err
    assert not list((tmp_path / "runs").rglob("run.json"))


def test_disabled_agent_can_be_validated_but_server_and_cli_refuse_execution(tmp_path, monkeypatch, capsys):
    doc = {"id": "disabled", "name": "Disabled", "runtime": "cli", "enabled": False,
           "engine": {"model_id": "claude-code"}, "harness": {}}
    registry = tmp_path / "registry"
    (registry / "roster").mkdir(parents=True)
    (registry / "models.json").write_bytes((storage.registry_dir() / "models.json").read_bytes())
    (registry / "roster" / "disabled.json").write_text(json.dumps(doc), encoding="utf-8", newline="\n")
    monkeypatch.setattr(storage, "registry_dir", lambda: registry)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    struct = {"meta": {"id": "disabled-team", "name": "Disabled team", "status": "draft"},
              "graph": {"nodes": [{"id": "worker", "agent_ref": "disabled", "role_prompt": "Answer the question."}],
                        "edges": [], "final_output": "worker"}, "policy": {}}
    result = validate_structure(struct, registry_dir=registry)
    assert result.valid, result.errors
    assert any("disabled" in warning for warning in result.warnings)
    prep = run_prep.prepare_structure(struct)
    assert not prep.ok and prep.stage == run_prep.FLATTEN and "disabled" in prep.detail()
    response = TestClient(create_app()).post("/api/runs", json={"query": "q", "structure": struct})
    assert response.status_code == 400 and "disabled" in response.json()["detail"]
    path = tmp_path / "team.json"
    path.write_text(json.dumps(struct), encoding="utf-8", newline="\n")
    assert cli.main(["run", str(path), "q", "--mock", "--json"]) == 2
    output = capsys.readouterr()
    assert "✗" in output.err and "disabled" in output.err
    assert "Traceback" not in output.err and not output.out
    assert not list((tmp_path / "runs").rglob("run.json"))


@pytest.mark.parametrize("transport", [None, "pty", "headless"])
def test_isolated_wsl_agent_returns_validation_errors_without_starting(tmp_path, monkeypatch, capsys, transport):
    registry = tmp_path / "registry"
    (registry / "roster").mkdir(parents=True)
    (registry / "models.json").write_text("[]", encoding="utf-8", newline="\n")
    row = {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"],
           "headless": None}
    (registry / "harnesses.json").write_text(json.dumps({"harnesses": [row]}), encoding="utf-8", newline="\n")
    doc = harness_catalog._pty_manifest(row, {"command": "claude", "path": "/nonexistent/claude"}, "claude-wsl")
    doc["engine"]["wsl_distro"] = "NablaTestMissingDistro"
    (registry / "roster" / "claude-wsl.json").write_text(json.dumps(doc), encoding="utf-8", newline="\n")
    monkeypatch.setattr(storage, "registry_dir", lambda: registry)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    node = {"id": "worker", "agent_ref": doc["id"], "harness_mode": "isolated",
            "role_prompt": "Answer the question."}
    if transport is not None:
        node["transport"] = transport
    struct = {"meta": {"id": "wsl-team", "name": "WSL team", "status": "draft"},
              "graph": {"nodes": [node], "edges": [], "final_output": "worker"}, "policy": {}}
    expected = PTY_ISOLATED_ERROR if transport == "pty" else "has not passed Test connection yet"
    result = validate_structure(struct, registry_dir=registry)
    assert not result.valid and any(expected in error for error in result.errors)
    prep = run_prep.prepare_structure(struct)
    assert not prep.ok and prep.stage == run_prep.VALIDATE and expected in prep.detail()
    client = TestClient(create_app())
    response = client.post("/api/structures/validate", json=struct)
    assert response.status_code == 200 and not response.json()["valid"]
    assert any(expected in error for error in response.json()["errors"])
    response = client.post("/api/runs", json={"query": "q", "structure": struct})
    assert response.status_code == 400 and expected in response.json()["detail"]
    path = tmp_path / "team.json"
    path.write_text(json.dumps(struct), encoding="utf-8", newline="\n")
    assert cli.main(["run", str(path), "q", "--mock", "--json"]) == 2
    output = capsys.readouterr()
    assert "✗" in output.err and expected in output.err
    assert "Traceback" not in output.err and not output.out
    assert not list((tmp_path / "runs").rglob("run.json"))
