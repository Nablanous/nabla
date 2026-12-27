"""노드 카드(D765, `backend/node_card.py`) — 누른 노드가 누구이고, 무엇을 갖췄고, 그 세션에 말을 걸 수 있고, 안에서 무엇이 도는가. 스웜의 카드는 `test_swarm_cards.py` 다."""
from __future__ import annotations

from backend import node_card, roster

from _m2_helpers import edge, node, run, team


def test_an_ordinary_teams_nodes_have_cards_as_well(tmp_path):
    out, r = run(team([node("a", role={"title": "Writer", "scope": "drafts"}), node("b")], [edge("a", "b")], "b"), tmp_path)
    got = node_card.card(r.run_id, "a", out, run_dir=r.run_dir)
    assert (got["kind"], got["title"], got["swarm"], got["account"]) == ("agent", "Writer", None, None)
    assert got["agent"]["scope"] == "drafts" and got["agent"]["model"] and got["agent"]["specialist"] is False
    assert got["session"]["mode"] in ("resume", "context") and got["instances"] == {"total": 0, "shown": []}
    assert got["subagents"] == {"defined": [], "counts": None, "calls": [], "total": 0}


def test_a_node_that_never_ran_says_so(tmp_path):
    out, r = run(team([node("a"), node("b")], [edge("a", "b")], "b"), tmp_path)
    out["node_executions"] = [e for e in out["node_executions"] if e["node"] != "b"]
    assert node_card.card(r.run_id, "b", out, run_dir=r.run_dir)["session"] == {"mode": None, "reason": "This agent has not run"}


def test_the_agent_a_pool_picked_is_the_one_described(tmp_path, monkeypatch):
    monkeypatch.setattr(roster, "get_agent", lambda aid: {"id": aid, "name": aid.title(), "engine": {"model_id": "codex"}, "harness": {"mcp": ["files"]}})
    run_doc = {"structure": {"graph": {"nodes": [{"id": "w", "agent_ref": "one", "is_template": True, "model": {"id": "claude-code"}, "agent_skills": ["x.md"]}]}},
               "node_states": {"w#1": {"state": "done", "agent_id": "two"}},
               "node_executions": [{"node": "w#1", "agent_id": "two", "status": "ok", "model": "codex"}]}
    got = node_card.card("r1", "w#1", run_doc, run_dir=tmp_path)
    assert got["agent"]["name"] == "Two" and got["skills"] == [] and [t["id"] for t in got["tools"]] == ["files"]
    assert got["agent"]["model"].startswith("codex")


def test_the_subagents_an_agent_was_given_are_listed_without_their_prompts():
    doc = {"harness": {"subagents": [{"name": "checker", "description": "Runs the tests", "prompt": "secret plan"}, "broken"]}}
    assert node_card._defined(doc) == [{"name": "checker", "description": "Runs the tests", "model": None}] and node_card._defined(None) == []


def test_a_subagent_that_outlives_the_call_that_started_it_is_still_running():
    turn = {"node": "a", "iteration": 1}
    steps = [{"id": "s1", "kind": "tool", "category": "agent", "title": "Agent", "status": "ok", "desc": "Look"},
             {"id": "s2", "kind": "tool", "category": "read", "title": "Read", "status": "running", "parent": "s1"}]
    assert node_card._subagents(turn, steps)[0]["state"] == "running"
    steps[1]["status"] = "ok"
    assert node_card._subagents(turn, steps)[0]["state"] == "ok"
