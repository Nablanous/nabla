"""로스터 에이전트의 시스템 프롬프트 라우트(`backend/agent_prompts.py`) — 읽기 · 자기 파일에만 쓰기(copy-on-write) · 지우기 · 낡은 판 409 ·
글의 거절 · 고칠 수 없는 편의 까닭.

`require_human` 의 정책 셋은 `test_approval_human.py` 의 표가 잰다(PUT 을 그 표에 넣었다). 세계는 Studio 시험의 것(`_agent_specs.make_world`)이다 —
임시 데이터 뿌리 하나에 기반 등록 넷(`claude` · `claude-work` · `codex` · `agy`)이 있고 soul 은 없다.
"""
from __future__ import annotations

import json
import re

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, roster
from backend.main import create_app

from _agent_specs import base_doc, body, make_world

URL = "/api/registry/roster/{}/system-prompt"


@pytest.fixture
def root(tmp_path, monkeypatch):
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    return make_world(tmp_path, monkeypatch)


@pytest.fixture
def client(root):
    with TestClient(create_app()) as c:
        yield c


def _souls(root):
    return root / "registry" / "souls"


def _get(client, aid):
    response = client.get(URL.format(aid))
    assert response.status_code == 200, response.text
    return response.json()


def _put(client, aid, text, base_version):
    return client.put(URL.format(aid), json={"text": text, "base_version": base_version})


def test_a_missing_agent_is_404_on_both_routes(client):
    assert client.get(URL.format("nobody")).status_code == 404
    assert _put(client, "nobody", "Hello", "0" * 64).status_code == 404


def test_an_agent_without_a_soul_reads_as_an_empty_editable_prompt(client):
    view = _get(client, "claude")
    assert re.fullmatch(r"[0-9a-f]{64}", view.pop("version"))
    assert view == {"agent_id": "claude", "editable": True, "reason": None, "file": None, "text": "", "limit": 8000}


def test_the_first_save_makes_the_agents_own_file_and_the_second_edits_it_in_place(client, root):
    first = _put(client, "claude", "You review physics.\r\nBe brief.\n\n", _get(client, "claude")["version"])
    assert first.status_code == 200, first.text
    assert (first.json()["file"], first.json()["text"]) == ("claude.md", "You review physics.\nBe brief.")
    assert (_souls(root) / "claude.md").read_bytes() == b"You review physics.\nBe brief.\n"
    assert roster.get_agent("claude")["harness"]["soul"] == "claude.md"
    assert _get(client, "claude") == first.json()

    second = _put(client, "claude", "You review chemistry.", first.json()["version"])
    assert second.status_code == 200, second.text
    assert second.json()["version"] != first.json()["version"]
    assert (_souls(root) / "claude.md").read_bytes() == b"You review chemistry.\n"
    assert sorted(p.name for p in _souls(root).iterdir()) == ["claude.md"]


def test_a_shared_soul_is_copied_on_write_and_never_modified(client, root):
    shared = _souls(root) / "shared.md"
    shared.write_bytes(b"You are a careful reviewer.\n")
    roster.save_agent({**roster.get_agent("codex"), "harness": {"soul": "shared.md"}})
    roster.save_agent({**roster.get_agent("agy"), "harness": {"soul": "shared.md"}})
    view = _get(client, "codex")
    assert (view["file"], view["text"], view["editable"]) == ("shared.md", "You are a careful reviewer.", True)

    saved = _put(client, "codex", "You are a careful reviewer of code.", view["version"])
    assert saved.status_code == 200, saved.text
    assert (saved.json()["file"], saved.json()["text"]) == ("codex.md", "You are a careful reviewer of code.")
    assert shared.read_bytes() == b"You are a careful reviewer.\n"
    assert roster.get_agent("codex")["harness"]["soul"] == "codex.md"
    assert roster.get_agent("agy")["harness"]["soul"] == "shared.md"


def test_an_empty_prompt_unpoints_the_agent_and_keeps_every_file(client, root):
    saved = _put(client, "claude", "You review physics.", _get(client, "claude")["version"]).json()
    cleared = _put(client, "claude", "  \n\t\n", saved["version"])
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()["file"], cleared.json()["text"]) == (None, "")
    assert "soul" not in roster.get_agent("claude")["harness"]
    assert (_souls(root) / "claude.md").read_bytes() == b"You review physics.\n"


def test_a_save_from_a_stale_copy_is_409_and_writes_nothing(client, root):
    opened = _get(client, "claude")["version"]
    assert _put(client, "claude", "Written elsewhere first.", opened).status_code == 200
    before = (roster.roster_dir() / "claude.json").read_bytes()
    stale = _put(client, "claude", "My older edit.", opened)
    assert stale.status_code == 409
    assert stale.json()["detail"] == "This prompt changed since you opened it. Reload it and try again."
    assert (_souls(root) / "claude.md").read_bytes() == b"Written elsewhere first.\n"
    assert (roster.roster_dir() / "claude.json").read_bytes() == before


def test_a_pointer_change_alone_makes_an_open_copy_stale(client, root):
    (_souls(root) / "shared.md").write_text("Same words.\n", encoding="utf-8")
    (_souls(root) / "other.md").write_text("Same words.\n", encoding="utf-8")
    roster.save_agent({**roster.get_agent("codex"), "harness": {"soul": "shared.md"}})
    opened = _get(client, "codex")["version"]
    roster.save_agent({**roster.get_agent("codex"), "harness": {"soul": "other.md"}})
    assert _put(client, "codex", "New words.", opened).status_code == 409


@pytest.mark.parametrize(("text", "words"), [
    ("x" * 8001, "The system prompt is limited to 8,000 characters"),
    ("Review the numbers.\ntoken = sk-fixturefixturefixture1234", "System prompt line 2 looks like a secret"),
    ("Mail results to someone@nabla-people.com", "System prompt has an email address"),
])
def test_text_the_prompt_cannot_hold_is_refused_and_nothing_is_written(client, root, text, words):
    refused = _put(client, "claude", text, _get(client, "claude")["version"])
    assert refused.status_code == 400 and words in refused.json()["detail"]
    assert list(_souls(root).iterdir()) == []
    assert "soul" not in roster.get_agent("claude")["harness"]


def test_eight_thousand_characters_fit(client, root):
    saved = _put(client, "claude", "y" * 8000 + "\n", _get(client, "claude")["version"])
    assert saved.status_code == 200, saved.text
    assert len(saved.json()["text"]) == 8000


def _write_doc(doc):
    atomic_io.write_json(roster.roster_dir() / f"{doc['id']}.json", doc)


@pytest.mark.parametrize(("doc", "reason"), [
    (base_doc("builder", "claude-code", runtime="dsh", engine={"preset": "coder"}),
     "Its prompt is part of its build. Rebuild the agent in Studio to change it."),
    (base_doc("plain", "claude-code", harness={"raw": True}), "This agent sends messages as they are, so it has no system prompt"),
    (base_doc("shipped", "claude-code", source="builtin"), "Built-in agent — not editable here"),
])
def test_agents_this_page_cannot_change_say_why_and_refuse_a_save(client, root, doc, reason):
    _write_doc(doc)
    view = _get(client, doc["id"])
    assert (view["editable"], view["reason"]) == (False, reason)
    refused = _put(client, doc["id"], "New words.", view["version"])
    assert refused.status_code == 400 and refused.json()["detail"] == reason
    assert list(_souls(root).iterdir()) == []


def test_a_studio_agent_shows_its_persona_read_only(client, root):
    made = client.post("/api/registry/agent-specs", json=body(persona="You plan the week."))
    assert made.status_code == 200, made.text
    aid = made.json()["agent"]["id"]
    view = _get(client, aid)
    assert (view["editable"], view["reason"]) == (False, "Agents built in Studio can't be changed on this version")
    assert (view["file"], view["text"]) == (f"{aid}.md", "You plan the week.")
    assert _put(client, aid, "Changed.", view["version"]).status_code == 400
    assert (_souls(root) / f"{aid}.md").read_text(encoding="utf-8").strip() == "You plan the week."


def test_a_file_named_after_the_agent_that_a_team_uses_is_not_taken(client, root):
    (_souls(root) / "codex.md").write_bytes(b"A team's reviewer.\n")
    atomic_io.write_json(root / "structures" / "review.json", {
        "meta": {"id": "review", "name": "Review"},
        "graph": {"nodes": [{"id": "a", "model": {"id": "codex"}, "soul": "codex.md"}], "edges": [], "final_output": "a"}})
    refused = _put(client, "codex", "Mine now.", _get(client, "codex")["version"])
    assert refused.status_code == 400
    assert refused.json()["detail"] == "Another agent or team already uses a prompt file named after this agent"
    assert (_souls(root) / "codex.md").read_bytes() == b"A team's reviewer.\n"
    assert "soul" not in roster.get_agent("codex")["harness"]


def test_a_file_left_by_a_removed_agent_of_the_same_id_is_taken_over(client, root):
    (_souls(root) / "codex.md").write_bytes(b"Left behind.\n")
    saved = _put(client, "codex", "Mine now.", _get(client, "codex")["version"])
    assert saved.status_code == 200, saved.text
    assert (_souls(root) / "codex.md").read_bytes() == b"Mine now.\n"
    assert roster.get_agent("codex")["harness"]["soul"] == "codex.md"


def test_a_refused_agent_save_puts_the_prompt_file_back(client, root):
    broken = {**roster.get_agent("codex"), "capabilities": {"permission": "sometimes"}}
    _write_doc(broken)
    before = (roster.roster_dir() / "codex.json").read_bytes()
    refused = _put(client, "codex", "New words.", _get(client, "codex")["version"])
    assert refused.status_code == 400 and "capabilities.permission" in refused.json()["detail"]
    assert not (_souls(root) / "codex.md").exists()
    assert (roster.roster_dir() / "codex.json").read_bytes() == before

    (_souls(root) / "codex.md").write_bytes(b"Left behind.\n")
    assert _put(client, "codex", "New words.", _get(client, "codex")["version"]).status_code == 400
    assert (_souls(root) / "codex.md").read_bytes() == b"Left behind.\n"


def test_a_body_without_text_or_version_is_refused(client):
    assert client.put(URL.format("claude"), json={"text": "Hi"}).status_code == 400
    assert client.put(URL.format("claude"), json={"base_version": "0" * 64}).status_code == 400
    assert json.loads(client.put(URL.format("claude"), json={"text": 5, "base_version": "x"}).text)["detail"].startswith("Send the prompt")
