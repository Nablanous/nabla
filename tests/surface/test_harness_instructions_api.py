"""에이전트의 CLI 가 읽는 지시 파일 라우트(`GET /api/registry/roster/{agent_id}/instructions`, D692) — 읽기 · 404 · 글을 남기지 않음.

사용자 홈은 임시 폴더이고 파일은 시험이 만든 것뿐이다. 계정 역할의 거절은 팀 모듈이 있는 판의 시험(`test_role_capabilities.py`)이 잰다.
"""
from __future__ import annotations

import logging

import pytest
from starlette.testclient import TestClient

from backend import roster
from backend.main import create_app

URL = "/api/registry/roster/{}/instructions"
CANARY = "synthetic-instruction-canary-7f3a"
DOCS = {
    "claude": {"id": "claude", "name": "Claude Code", "runtime": "cli", "provenance": {"source": "harness-catalog"},
               "engine": {"model_id": "claude-code", "command": "C:\\Users\\me\\.local\\bin\\claude.EXE"}},
    "deepseek": {"id": "deepseek", "name": "DeepSeek Flash", "runtime": "openai_compat", "engine": {"model_id": "deepseek-api"}, "harness": {}},
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "CLAUDE.md").write_bytes(f"Always cite sources. {CANARY}\n".encode("utf-8"))
    for name in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(roster, "get_agent", lambda aid: DOCS.get(aid))
    monkeypatch.setattr(roster, "list_agents", lambda: list(DOCS.values()))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    return home


@pytest.fixture
def client(home, tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "root"))
    with TestClient(create_app()) as c:
        yield c


def test_the_owner_reads_the_agents_instruction_file(client):
    response = client.get(URL.format("claude"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["agent_id"], body["name"], body["family"]) == ("claude", "Claude Code", "claude")
    first = body["files"][0]
    assert (first["label"], first["path"], first["exists"], first["text"]) == (
        "User instructions", "~/.claude/CLAUDE.md", True, f"Always cite sources. {CANARY}\n")


def test_an_api_agent_answers_with_its_note_and_a_missing_agent_is_404(client):
    assert client.get(URL.format("deepseek")).json()["note"] == (
        "This agent has no instruction file. Nabla sends it a short line saying it runs on Nabla, followed by Nabla's prompt below.")
    assert client.get(URL.format("nobody")).status_code == 404


def test_the_file_text_reaches_no_log_and_no_file_in_the_data_root(client, caplog, tmp_path):
    with caplog.at_level(logging.DEBUG):
        assert CANARY in client.get(URL.format("claude")).text
    assert CANARY not in caplog.text
    written = [p for p in (tmp_path / "root").rglob("*") if p.is_file() and CANARY.encode() in p.read_bytes()]
    assert written == []
