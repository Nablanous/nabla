"""격리라고 선언한 PTY는 실제 터미널을 띄우기 전에 거부한다."""
import json

import pytest

from backend import composite, harness_catalog
from backend.executor import team_runner
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, events_of, make_runner, node, team

ERROR = "PTY transport does not support isolated harnesses. Choose headless transport or inherit mode."


@pytest.mark.parametrize("mode", [None, "isolated"])
def test_validator_blocks_explicit_pty_in_isolated_mode(mode):
    n = node("worker", transport="pty")
    if mode:
        n["harness_mode"] = mode
    result = validate_structure(team([n], [], "worker"), registry_dir=REGISTRY)
    assert not result.valid and any(ERROR in error for error in result.errors)


async def test_direct_runner_cannot_bypass_the_pty_isolation_guard(tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("An isolated PTY must not inspect or launch a real terminal")
    monkeypatch.setattr(team_runner, "harness_row_for", forbidden)
    monkeypatch.setattr(team_runner, "PtySession", forbidden)
    r = make_runner(team([node("worker", transport="pty", harness_mode="isolated")], [], "worker"), tmp_path)
    result = await r.run()
    assert result["status"] == "failed"
    assert result["totals"]["calls"] == 0 and not result["call_executions"]
    assert any(ERROR in event.get("error", "") for event in events_of(r) if event["event"] == "run_error")


@pytest.mark.parametrize("headless_available", [True, False])
def test_isolated_override_selects_headless_or_fails_preflight(tmp_path, monkeypatch, headless_available):
    monkeypatch.setattr(harness_catalog, "row_for", lambda *_: {"launch": ["fixture"]})
    doc = {"id": "desktop", "runtime": "cli", "engine": {"model_id": "claude-code"},
           "provenance": {"source": "harness-catalog"}}
    if not headless_available:
        doc["surface"] = "pty"
    registry = tmp_path / "registry"
    (registry / "roster").mkdir(parents=True)
    (registry / "roster" / "desktop.json").write_text(json.dumps(doc), encoding="utf-8")
    (registry / "models.json").write_text(json.dumps([{"id": "claude-code"}]), encoding="utf-8")
    struct = team([node("worker", agent_ref="desktop", harness_mode="isolated")], [], "worker")
    flat = composite.resolve_agents(struct, agent_lookup=lambda _: doc)
    assert flat["graph"]["nodes"][0]["transport"] == "headless"
    before = validate_structure(struct, registry_dir=registry)
    after = validate_structure(flat, registry_dir=registry)
    assert before.valid == after.valid == headless_available
    if not headless_available:
        assert any("has not passed Test connection yet" in error for error in after.errors)


def test_agent_default_cannot_hide_an_invalid_explicit_pty_choice(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_catalog, "row_for", lambda *_: {"launch": ["fixture"]})
    doc = {"id": "desktop", "runtime": "cli", "engine": {"model_id": "claude-code"},
           "provenance": {"source": "harness-catalog"}}
    registry = tmp_path / "registry"
    (registry / "roster").mkdir(parents=True)
    (registry / "roster" / "desktop.json").write_text(json.dumps(doc), encoding="utf-8")
    (registry / "models.json").write_text(json.dumps([{"id": "claude-code"}]), encoding="utf-8")
    struct = team([node("worker", agent_ref="desktop", harness_mode="isolated", transport="pty")], [], "worker")
    flat = composite.resolve_agents(struct, agent_lookup=lambda _: doc)
    assert flat["graph"]["nodes"][0]["transport"] == "pty"
    result = validate_structure(flat, registry_dir=registry)
    assert not result.valid and any(ERROR in error for error in result.errors)
