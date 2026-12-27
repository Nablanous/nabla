"""PTY 는 정확한 답 리더가 있는 상속 에이전트에만 기본이다 (D116, R-2).

실모델 run 82b3d2feaf65 에서 grok 은 리더가 없어 답이 잘린 TUI 화면 조각이었다. 리더가 없는 에이전트는 launch 행이
있어도 headless 가 기본이고, D110 의 "headless 가 없는 에이전트"(`surface: pty`, 측정된 headless argv 없음)만 예외로
pty 에 남는다 — headless 로 두면 validator 가 막는다.
"""
from __future__ import annotations

import json

import pytest

from backend import roster, storage


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from backend import harness_catalog as hc

    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True},
        {"id": "grok-cli", "interface": "cli", "command": "grok", "agentic": True},
    ]), encoding="utf-8")
    (d / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": [
        {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"], "inject": "argv"},
        {"id": "grok", "name": "Grok", "detect": "grok", "launch": ["grok"], "inject": "argv"},
    ]}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    return d


def _agent(aid: str, command: str, **over):
    doc = {"id": aid, "name": aid.title(), "runtime": "cli",
           "engine": {"model_id": "claude-code" if command == "claude" else "grok-cli", "command": command},
           "capabilities": {}, "auth": {}, "provenance": {"source": "harness-catalog"}}
    doc.update(over)
    return doc


def test_an_inherited_agent_with_an_exact_reader_defaults_to_pty(reg):
    assert roster.default_transport(_agent("claude", "claude")) == "pty"


def test_an_inherited_agent_without_a_reader_defaults_to_headless(reg):
    assert roster.default_transport(_agent("grok", "grok")) == "headless"
    assert roster.node_overlay(_agent("grok", "grok"))["transport"] == "headless"


def test_a_measured_null_reader_also_means_headless(reg):
    doc = _agent("claude", "claude", engine={"model_id": "claude-code", "command": "claude",
                                            "answer_source": None})
    assert roster.default_transport(doc) == "headless", "프로브가 리더를 부정했으면 스크랩 기본을 두지 않는다"


def test_an_agent_without_a_headless_argv_stays_pty(reg):
    """D110 — headless 가 없는 에이전트를 headless 로 두면 저장 시점 validator 가 막는다."""
    doc = _agent("grok", "grok", surface="pty")
    assert roster.default_transport(doc) == "pty"
    measured = _agent("grok", "grok", surface="pty",
                      engine={"model_id": "grok-cli", "command": "grok", "headless": {"args": ["-p", "{prompt}"]}})
    assert roster.default_transport(measured) == "headless"


def test_an_explicit_transport_still_wins(reg):
    assert roster.default_transport(_agent("grok", "grok", transport="pty")) == "pty"
