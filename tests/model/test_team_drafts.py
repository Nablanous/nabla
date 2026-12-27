"""연결 초안 팀(orchestration PRD §13, AM1)의 서버 모듈 `backend.team_drafts` — 규칙과 그 고칠 방법, Nabla 가 채우는 칸, 소유 기록, 저장의
멱등 · 판 · 상한, 사람이 고친 초안, 위임 판정.

registry 사본 · tmp 데이터 뿌리 위에서 모듈 함수를 직접 부른다. 모델 · CLI · 네트워크는 쓰지 않는다.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil

import pytest

from backend import repository_edit, storage, tasks, team_drafts
from _paths import REPO_ROOT
from _structure_status import set_status
from _optional import needs, needs_seed_roster

CONN = "pm"


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    (tmp_path / "structures").mkdir()
    return tmp_path


def _conn(conn_id=CONN, *, agents=("claude", "codex"), teams=(), max_permission="edits", drafts=True):
    body = {"kind": "local", "service": "claude",
            "allow": {"agents": list(agents), "teams": list(teams), "max_permission": max_permission}}
    if drafts:
        body["can"] = {"team_drafts": True}
    return tasks.put_connection(conn_id, body)


def _team(name="Writer and reviewer"):
    return {"meta": {"name": name},
            "graph": {"nodes": [
                {"id": "writer", "agent_ref": "claude", "role_prompt": "Write it.", "output_contract": "prose"},
                {"id": "reviewer", "agent_ref": "codex", "role_prompt": "Review it.", "output_contract": "structured_json",
                 "output_schema": {"verdict": "pass|fail", "feedback": "str"}}],
                "edges": [{"from": "writer", "to": "reviewer", "transfer": {"mode": "relay", "payload": "full"}},
                          {"from": "reviewer", "to": "writer", "transfer": {"mode": "relay", "payload": "structured_json"},
                           "condition": "output.verdict != 'pass'", "max_iterations": 3}],
                "final_output": "writer"},
            "policy": {"max_total_calls": 20}}


def _node(team, nid):
    return next(n for n in team["graph"]["nodes"] if n["id"] == nid)


def _codes(result):
    return [e["code"] for e in result["errors"]]


# ── 규칙 ─────────────────────────────────────────────────────────────────────────────────────
@needs_seed_roster
def test_a_valid_draft_passes_and_says_what_nabla_filled_without_touching_the_input(root):
    conn = _conn()
    team = _team()
    before = copy.deepcopy(team)
    result = team_drafts.evaluate(conn, team)
    assert result["valid"] and result["errors"] == [], result["errors"]
    assert team == before                                                     # 입력은 고치지 않는다
    out = result["team"]
    assert {n["transport"] for n in out["graph"]["nodes"]} == {"headless"}
    assert "id" not in out["meta"] and "status" not in out["meta"]           # 미리보기 id 를 돌려주지 않는다
    assert out["policy"]["max_total_calls"] == 20
    notes = [n["message"] for n in result["normalized"]]
    assert notes.count("Nabla set transport to headless") == 2
    # 돌려준 문서를 그대로 다시 재면 채울 것이 없다 — 저장하면 되는 정규형이다
    again = team_drafts.evaluate(conn, out)
    assert again["valid"] and again["normalized"] == []


def _drop_agent(team):
    del _node(team, "writer")["agent_ref"]


def _bare_model(team):
    w = _node(team, "writer")
    del w["agent_ref"]
    w["model"] = {"id": "claude-code"}


def _org(team):
    team["graph"]["nodes"].append({"id": "inner", "kind": "org", "org_ref": "someone-elses-team"})


def _unbounded(team):
    del team["graph"]["edges"][1]["max_iterations"]


def _spawn(n):
    def apply(team):
        team["graph"]["nodes"].append({"id": "worker", "agent_ref": "claude", "role_prompt": "Do one part.",
                                       "is_template": True})
        _node(team, "writer").update(output_contract="structured_json", output_schema={"parts": "list"})
        team["graph"]["edges"].append({"from": "writer", "to": "worker", "transfer": {"mode": "relay", "payload": "structured_json"},
                                       "spawn": {"from_field": "parts", "max_instances": n}})
    return apply


def _swarm(team, **settings):
    team["graph"]["edges"] = []
    team["policy"]["orchestration"] = {"mode": "swarm", "swarm": settings}


def _many_nodes(team):
    for i in range(team_drafts.MAX_NODES):
        team["graph"]["nodes"].append({"id": f"n{i}", "agent_ref": "claude", "role_prompt": "x"})


CASES = [
    ("agent_not_allowed", lambda t: _node(t, "writer").update(agent_ref="kimi"), {"node": "writer"}),
    ("agent_not_allowed", lambda t: _node(t, "writer").update(pool=["kimi"]), {"node": "writer"}),
    ("missing_agent", _drop_agent, {"node": "writer"}),
    ("model_direct_node", _bare_model, {"node": "writer"}),
    ("model_not_in_agent", lambda t: _node(t, "writer").update(model={"id": "codex"}), {"node": "writer"}),
    ("field_not_allowed", lambda t: _node(t, "writer").update(mcp=["github"]), {"node": "writer"}),
    ("field_not_allowed", lambda t: _node(t, "writer").update(skills=["any-skill"]), {"node": "writer"}),
    ("field_not_allowed", lambda t: _node(t, "writer").update(harness_mode="inherit"), {"node": "writer"}),
    ("field_not_allowed", lambda t: _node(t, "writer").update(soul="someone"), {"node": "writer"}),
    ("field_not_allowed", lambda t: _node(t, "writer").update(fallback_models=[{"id": "codex"}]), {"node": "writer"}),
    ("field_not_allowed", lambda t: t["meta"].update(group="Internal"), {"field": "meta.group"}),
    ("field_not_allowed", lambda t: t.update(repository_bundles=["bundle"]), {"field": "repository_bundles"}),
    ("full_permission", lambda t: _node(t, "writer").update(permission="full"), {"node": "writer"}),
    ("nested_team", _org, {"node": "inner"}),
    ("transport_not_headless", lambda t: _node(t, "writer").update(transport="pty"), {"node": "writer"}),
    ("fanout_on", lambda t: _node(t, "writer").update(dynamic_workflow="on"), {"node": "writer"}),
    ("fanout_on", lambda t: _node(t, "writer").update(effort="ultracode"), {"node": "writer"}),
    ("fanout_on", lambda t: _node(t, "reviewer").update(effort="ultra"), {"node": "reviewer"}),
    ("loop_unbounded", _unbounded, {"edge": "reviewer->writer"}),
    ("limit_exceeded", lambda t: _swarm(t, max_workers=team_drafts.MAX_SWARM["max_workers"] + 1), {"field": "policy.orchestration.swarm"}),
    ("limit_exceeded", lambda t: _swarm(t, items=["part"] * (team_drafts.MAX_SWARM["max_items"] + 1)), {"field": "policy.orchestration.swarm"}),
    ("limit_exceeded", lambda t: t["graph"]["edges"][1].update(max_iterations=team_drafts.MAX_LOOP + 1), {"edge": "reviewer->writer"}),
    ("limit_exceeded", _spawn(team_drafts.MAX_SPAWN + 1), {"edge": "writer->worker"}),
    ("limit_exceeded", lambda t: t["policy"].update(max_total_calls=team_drafts.MAX_TOTAL_CALLS + 1),
     {"field": "policy.max_total_calls"}),
    ("limit_exceeded", lambda t: t["policy"].update(max_parallel=team_drafts.MAX_PARALLEL + 1), {"field": "policy.max_parallel"}),
    ("limit_exceeded", lambda t: t["policy"].update(retry_per_node=team_drafts.MAX_RETRY + 1), {"field": "policy.retry_per_node"}),
    ("limit_exceeded", lambda t: _node(t, "writer").update(timeout_seconds=team_drafts.MAX_TIMEOUT + 1), {"node": "writer"}),
    ("limit_exceeded", _many_nodes, {"field": "graph.nodes"}),
    ("limit_exceeded", lambda t: t["meta"].update(name="n" * (team_drafts.NAME_CHARS + 1)), {"field": "meta.name"}),
    ("schema", lambda t: t["meta"].pop("name"), {"field": "meta.name"}),
]


#: 씨앗 에이전트(`claude`)의 모델 · 강도 목록으로만 서는 규칙 셋 - 공개판(씨앗 로스터 없음, Q-54)에서는 그 셋만 skip 이다(D663). 차례가 밀리면 이름 대조가 빨갛다
SEED_CASES = {4: "model_not_in_agent", 16: "fanout_on", 17: "fanout_on"}
assert {i: CASES[i][0] for i in SEED_CASES} == SEED_CASES


@pytest.mark.parametrize("code,mutate,where", [pytest.param(*c, marks=needs_seed_roster) if i in SEED_CASES else c for i, c in enumerate(CASES)],
                         ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_each_rule_names_the_place_and_how_to_fix_it(root, code, mutate, where):
    conn = _conn()
    team = _team()
    mutate(team)
    result = team_drafts.evaluate(conn, team)
    assert not result["valid"] and result["team"] is None
    hits = [e for e in result["errors"] if e["code"] == code]
    assert hits, result["errors"]
    assert any(e["where"] == where for e in hits), hits
    for issue in result["errors"]:
        assert set(issue) == {"code", "where", "message", "fix"}
        assert issue["fix"] and issue["message"]


@needs_seed_roster
def test_a_draft_cannot_ask_for_more_than_the_connections_permission_limit(root):
    team = _team()
    _node(team, "writer")["permission"] = "edits"
    result = team_drafts.evaluate(_conn(max_permission="plan"), team)
    assert _codes(result) == ["permission_above_limit"]
    assert team_drafts.evaluate(_conn("wide", max_permission="edits"), team)["valid"]


@needs_seed_roster
def test_the_validator_runs_after_the_rules_and_its_problems_come_back_as_schema(root):
    team = _team()
    team["graph"]["edges"].append({"from": "writer", "to": "ghost", "transfer": {"mode": "relay"}})
    result = team_drafts.evaluate(_conn(), team)
    assert not result["valid"] and set(_codes(result)) == {"schema"}
    assert all(e["fix"] == team_drafts._FIX["schema"] for e in result["errors"])


@needs_seed_roster
def test_steps_joined_as_the_tool_list_says_pass_without_saying_how_the_answer_travels(root):
    """도구 목록은 선에 `from` 과 `to` 만 적으라고 한다(D772). 넘기는 방법은 Nabla 가 화면이 그을 때와 같은 값으로 채운다."""
    team = _team()
    for edge, transfer in zip(team["graph"]["edges"], (None, {"payload": "structured_json"})):
        edge.pop("transfer")
        if transfer:
            edge["transfer"] = transfer
    result = team_drafts.evaluate(_conn(), team)
    assert result["valid"], result["errors"]
    assert [e["transfer"] for e in result["team"]["graph"]["edges"]] == [{"mode": "relay", "payload": "full"}, {"mode": "relay", "payload": "structured_json"}]
    assert [n["where"] for n in result["normalized"] if "transfer" in n["message"]] == [{"edge": "writer->reviewer"}, {"edge": "reviewer->writer"}]
    team["graph"]["edges"][0]["transfer"] = "full"
    odd = team_drafts.evaluate(_conn(), team)["errors"]
    assert [(e["where"], e["message"]) for e in odd] == [({"edge": "writer->reviewer"}, "Edge writer->reviewer: transfer must be an object")]


@needs_seed_roster
def test_one_answer_holds_the_broken_rules_and_the_wrong_shapes_once_each(root):
    """하나를 고쳐야 다음 문제가 보이는 왕복이 없다(D772). 로스터를 읽는 검사는 규칙을 다 지난 뒤에만 해서 모르는 에이전트를 알려 주지 않는다."""
    team = _team()
    _node(team, "writer").update(agent_ref="gemini-cli", effort=3, model={"submodel": "gemini-3-pro"})
    _node(team, "reviewer").pop("role_prompt")
    del team["graph"]["final_output"]
    team["policy"]["workspace"] = "sometimes"
    errors = team_drafts.evaluate(_conn(), team)["errors"]
    assert [(e["code"], next(iter(e["where"].values()))) for e in errors] == [
        ("agent_not_allowed", "writer"), ("schema", "reviewer"),                 # 규칙
        ("schema", "graph"), ("schema", "graph.nodes.0.effort"), ("schema", "policy.workspace")]
    said = " ".join(e["message"] for e in errors)
    assert said.count("role_prompt") == 1 and "final_output" in said and "'model'" not in said and "registered" not in said


@needs_seed_roster
@pytest.mark.parametrize("kind, agents, named", [
    ("local", ("claude",), "Set agent_ref to one of the agents from list_agents"),
    ("personal", ("claude", "codex"), "Set agent_ref to one of: claude, codex"),                         # 개인 연결에는 `list_agents` 가 없다
    ("personal", (), "Set agent_ref to an agent, after a person enables one for this connection"),
])
def test_the_fix_names_agents_the_connection_can_really_look_up(root, kind, agents, named):
    team = _team()
    _node(team, "writer").pop("agent_ref")
    errors = team_drafts.evaluate({**_conn(agents=agents), "kind": kind}, team)["errors"]
    assert next(e["fix"] for e in errors if e["code"] == "missing_agent") == named
    assert all("{" not in e["fix"] and (kind == "local" or "list_agents" not in e["fix"] + e["message"]) for e in errors)


@needs_seed_roster
def test_model_id_is_filled_from_the_agent_so_the_submodel_takes_effect(root):
    team = _team()
    _node(team, "writer")["model"] = {"submodel": "claude-sonnet-5-5"}
    _node(team, "reviewer")["model"] = {}
    result = team_drafts.evaluate(_conn(), team)
    assert result["valid"], result["errors"]
    assert _node(result["team"], "writer")["model"] == {"id": "claude-code", "submodel": "claude-sonnet-5-5"}
    assert _node(result["team"], "reviewer")["model"] == {"id": "codex"}
    assert sum("model.id" in n["message"] for n in result["normalized"]) == 2


@needs_seed_roster
def test_fields_nabla_writes_are_replaced_and_the_call_limit_is_filled(root):
    team = _team()
    team["meta"].update(id="mine", status="verified", version=9, created_at="yesterday")
    del team["policy"]["max_total_calls"]
    result = team_drafts.evaluate(_conn(), team)
    assert result["valid"], result["errors"]
    fields = {n["where"].get("field") for n in result["normalized"]}
    assert {"meta.id", "meta.status", "meta.version", "meta.created_at", "policy.max_total_calls"} <= fields
    assert result["team"]["policy"]["max_total_calls"] == team_drafts.DEFAULT_TOTAL_CALLS
    assert set(result["team"]["meta"]) == {"name"}


@needs_seed_roster
def test_an_agent_without_a_headless_mode_cannot_be_used(root):
    roster = root / "registry" / "roster"
    doc = json.loads((roster / "claude.json").read_text(encoding="utf-8"))
    doc.update(id="termonly", surface="pty")
    doc["engine"] = {"model_id": "claude-code"}
    (roster / "termonly.json").write_text(json.dumps(doc), encoding="utf-8")
    team = _team()
    _node(team, "writer")["agent_ref"] = "termonly"
    result = team_drafts.evaluate(_conn(agents=("termonly", "codex")), team)
    assert "transport_not_headless" in _codes(result)


@needs_seed_roster
def test_a_reserved_or_unregistered_agent_is_not_usable_even_if_listed(root):
    team = _team()
    _node(team, "writer")["agent_ref"] = "ghost-agent"
    result = team_drafts.evaluate(_conn(agents=("ghost-agent", "codex")), team)
    assert _codes(result) == ["agent_not_allowed"]
    assert "not registered" in result["errors"][0]["message"]


def test_bad_shapes_are_problems_not_crashes(root):
    conn = _conn()
    for bad in (None, [], "team", {"meta": "x", "graph": [], "policy": 3}):
        result = team_drafts.evaluate(conn, bad)
        assert not result["valid"] and result["errors"]
    huge = _team()
    _node(huge, "writer")["role_prompt"] = "x" * (team_drafts.MAX_TEAM_BYTES + 1)
    assert _codes(team_drafts.evaluate(conn, huge)) == ["limit_exceeded"]


# ── 저장 · 소유 ──────────────────────────────────────────────────────────────────────────────
def _save(conn, rid, team=None, **kw):
    return team_drafts.save(conn, {"request_id": rid, "team": team if team is not None else _team(), **kw})


@needs_seed_roster
def test_saving_writes_a_draft_and_its_ownership_record(root):
    conn = _conn()
    out = _save(conn, "save-1")
    team_id = out["team_id"]
    assert out["saved"] and out["created"] and out["status"] == "draft"
    assert team_id == team_drafts.draft_id_for(CONN, "save-1", "Writer and reviewer")
    assert team_id.startswith("writer-and-reviewer-") and "_" not in team_id
    doc = storage.get_structure(team_id)
    assert doc["meta"]["status"] == "draft" and doc["meta"]["version"] == 1 and doc["meta"]["id"] == team_id
    assert out["base_version"] == repository_edit.version_of(doc)
    rec = json.loads((root / "inbox" / "team-drafts" / f"{team_id}.json").read_text(encoding="utf-8"))
    assert rec["connection"] == CONN and rec["created_request_id"] == "save-1" and rec["version"] == out["base_version"]
    assert team_drafts.ownership(CONN, team_id) == "draft"
    assert out["next"] == team_drafts.NEXT_DELEGATE


@needs_seed_roster
def test_the_same_save_twice_is_one_draft_and_a_different_team_under_the_same_request_id_is_refused(root):
    conn = _conn()
    first = _save(conn, "save-1")
    again = _save(conn, "save-1")
    assert again["created"] is False and again["team_id"] == first["team_id"] and again["base_version"] == first["base_version"]
    assert len(list((root / "structures").glob("*.json"))) == 1
    with pytest.raises(tasks.Conflict, match="request_id was already used"):
        _save(conn, "save-1", _team("Another name"))
    other = _team()
    _node(other, "writer")["role_prompt"] = "Write it twice."
    with pytest.raises(tasks.Conflict):
        _save(conn, "save-1", other)


@needs_seed_roster
def test_updating_a_draft_needs_the_latest_base_version(root):
    conn = _conn()
    first = _save(conn, "save-1")
    changed = _team("Writer and reviewer, v2")
    with pytest.raises(tasks.Invalid, match="base_version is required"):
        _save(conn, "save-2", changed, team_id=first["team_id"])
    second = _save(conn, "save-2", changed, team_id=first["team_id"], base_version=first["base_version"])
    assert second["created"] is False and second["team_id"] == first["team_id"]
    assert second["base_version"] != first["base_version"]
    doc = storage.get_structure(first["team_id"])
    assert doc["meta"]["name"] == "Writer and reviewer, v2" and doc["meta"]["version"] == 2
    assert team_drafts.ownership(CONN, first["team_id"]) == "draft"
    # 같은 고치기의 재시도는 쓰지 않는다
    replay = _save(conn, "save-2", changed, team_id=first["team_id"], base_version=first["base_version"])
    assert replay["base_version"] == second["base_version"]
    with pytest.raises(tasks.Conflict, match="changed since you read it"):
        _save(conn, "save-3", _team("v3"), team_id=first["team_id"], base_version=first["base_version"])


@needs_seed_roster
def test_a_rejected_save_carries_the_same_problem_list_as_validate(root):
    conn = _conn()
    team = _team()
    _node(team, "writer")["permission"] = "full"
    with pytest.raises(team_drafts.DraftRejected) as caught:
        _save(conn, "save-bad", team)
    payload = caught.value.payload
    assert caught.value.status == 400 and payload["message"] == team_drafts.REJECTED
    assert [e["code"] for e in payload["errors"]] == ["full_permission"] and payload["next"]
    assert list((root / "structures").glob("*.json")) == []
    assert not (root / "inbox" / "team-drafts").exists() or list((root / "inbox" / "team-drafts").glob("*.json")) == []


@needs_seed_roster
def test_each_connection_has_a_draft_limit(root, monkeypatch):
    monkeypatch.setattr(team_drafts, "MAX_DRAFTS", 2)
    conn = _conn()
    _save(conn, "a")
    _save(conn, "b")
    with pytest.raises(tasks.Conflict, match="team drafts"):
        _save(conn, "c")
    assert team_drafts.list_for(conn)["drafts"] == {"count": 2, "max": 2}


@needs_seed_roster
def test_other_connections_cannot_see_or_touch_a_draft(root):
    mine = _save(_conn(), "save-1")
    other = _conn("other")
    assert team_drafts.ownership("other", mine["team_id"]) == "other"
    with pytest.raises(tasks.NotFound):
        team_drafts.get_for(other, mine["team_id"])
    with pytest.raises(tasks.NotFound):
        _save(other, "x", _team(), team_id=mine["team_id"], base_version=mine["base_version"])
    with pytest.raises(tasks.Forbidden, match="not enabled"):
        team_drafts.check_delegable(other, mine["team_id"])
    assert [r["team_id"] for r in team_drafts.list_for(other)["teams"]] == []


@pytest.mark.parametrize("change", ["edit", "status"])
@needs_seed_roster
def test_a_draft_a_person_changed_belongs_to_the_person(root, change):
    conn = _conn()
    out = _save(conn, "save-1")
    doc = storage.get_structure(out["team_id"])
    if change == "edit":
        _node(doc, "writer")["role_prompt"] = "A person rewrote this."
        storage.save_structure(doc, base_version=out["base_version"])
    else:
        set_status(out["team_id"], "testing")
    assert team_drafts.ownership(CONN, out["team_id"]) == "changed_by_person"
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        _save(conn, "save-2", _team(), team_id=out["team_id"], base_version=repository_edit.version_of(
            storage.get_structure(out["team_id"])))
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        team_drafts.check_delegable(conn, out["team_id"])
    [row] = team_drafts.list_for(conn)["teams"]
    assert row["source"] == "changed_by_person" and row["delegable"] is False and row["why"] == team_drafts.CHANGED_WHY
    seen = team_drafts.get_for(conn, out["team_id"])
    assert seen["source"] == "changed_by_person" and "role_prompt" not in json.dumps(seen["team"])
    # 사람이 이 연결에 허락하면 사람의 팀으로 맡길 수 있다
    widened = _conn(teams=(out["team_id"],))
    [row] = team_drafts.list_for(widened)["teams"]
    assert row["source"] == "allowed" and row["delegable"] is True


@pytest.mark.parametrize("damage", ["no_graph", "nameless_node"])
@needs_seed_roster
def test_a_person_edit_that_breaks_the_graph_still_belongs_to_the_person(root, damage):
    """사람이 고치다 그래프를 깨뜨린 초안도 사람의 것이다 — 읽은 파일이 어긋났다고 없는 파일로 치면, 연결이 같은 request_id 로 다시 저장할 때
    소유 기록을 지우고 사람의 파일을 덮어쓴다."""
    conn = _conn()
    out = _save(conn, "save-1")
    path = root / "structures" / f"{out['team_id']}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    if damage == "no_graph":
        del doc["graph"]
    else:
        del doc["graph"]["nodes"][0]["id"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        _save(conn, "save-1")
    assert json.loads(path.read_text(encoding="utf-8")) == doc


@pytest.mark.parametrize("damage", ["broken_json", "not_an_object", "no_meta", "renamed"])
@needs_seed_roster
def test_a_person_edit_that_breaks_the_file_still_belongs_to_the_person(root, damage):
    """사람이 고치다 JSON 을 깨뜨렸거나 meta 를 지우거나 바꾼 초안 파일도 사람의 것이다 — 연결은 그런 파일을 쓰지 않으므로 초안으로 읽히지 않는
    파일은 없는 파일이 아니다. 같은 request_id 로 다시 저장하는 연결은 거절되고 파일은 한 바이트도 바뀌지 않으며, 소유 기록이 남아 목록에 사람이
    고친 초안으로 보인다. 기록이 이미 없어도 그 자리의 파일을 덮어쓰지 않는다."""
    conn = _conn()
    out = _save(conn, "save-1")
    path = root / "structures" / f"{out['team_id']}.json"
    raw = path.read_bytes()
    doc = json.loads(raw)
    damaged = {"broken_json": raw[: len(raw) // 2],
               "not_an_object": json.dumps([doc]).encode("utf-8"),
               "no_meta": json.dumps({key: value for key, value in doc.items() if key != "meta"}).encode("utf-8"),
               "renamed": json.dumps({**doc, "meta": {**doc["meta"], "id": "renamed-by-hand"}}).encode("utf-8")}[damage]
    path.write_bytes(damaged)
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        _save(conn, "save-1")
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        _save(conn, "save-2", _team(), team_id=out["team_id"], base_version=out["base_version"])
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        team_drafts.check_delegable(conn, out["team_id"])
    assert path.read_bytes() == damaged
    [row] = team_drafts.list_for(conn)["teams"]
    assert row["source"] == "changed_by_person" and row["delegable"] is False
    seen = team_drafts.get_for(conn, out["team_id"])
    assert seen["source"] == "changed_by_person" and seen["delegable"] is False and seen["team"]["graph"]["nodes"] == []
    for record in (root / "inbox" / "team-drafts").glob("*.json"):
        record.unlink()
    with pytest.raises(tasks.Conflict, match="already exists"):
        _save(conn, "save-1")
    assert path.read_bytes() == damaged


@pytest.mark.parametrize("target", ["outside_file", "outside_draft", "missing", "inside_copy"])
@needs_seed_roster
def test_a_link_a_person_put_in_the_draft_slot_belongs_to_the_person(root, tmp_path_factory, target):
    """연결은 초안 자리에 일반 파일만 쓴다 — 그 자리의 심볼릭 링크는 폴더 밖이나 없는 곳을 가리키든, 폴더 안의 바뀌지 않은 사본을 가리키든 사람이
    둔 것이다. 같은 request_id 로 다시 저장하기 · 고치기 · 위임은 거절되고 링크는 그대로이며 소유 기록이 남는다. 읽기는 링크를 따라가지 않고 빈
    모양으로 답한다. 기록이 이미 없어도 그 자리를 새 초안 파일로 바꾸지 않는다."""
    conn = _conn()
    out = _save(conn, "save-1")
    slot = root / "structures" / f"{out['team_id']}.json"
    kept = root / "structures" / "kept-copy.json" if target == "inside_copy" else tmp_path_factory.mktemp("outside") / "kept.json"
    if target == "outside_file":
        kept.write_text('{"kept": true}', encoding="utf-8")
    elif target in ("outside_draft", "inside_copy"):
        kept.write_bytes(slot.read_bytes())                                     # 초안을 옮기거나 베끼고 그 자리에 링크를 남겼다
    slot.unlink()
    try:
        os.symlink(kept, slot)
    except OSError:
        pytest.skip("Creating symlinks is unavailable on this host")
    link = os.readlink(slot)
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        _save(conn, "save-1")
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        _save(conn, "save-2", _team(), team_id=out["team_id"], base_version=out["base_version"])
    with pytest.raises(tasks.Forbidden, match="A person changed"):
        team_drafts.check_delegable(conn, out["team_id"])
    assert slot.is_symlink() and os.readlink(slot) == link
    [row] = team_drafts.list_for(conn)["teams"]
    assert row["source"] == "changed_by_person" and row["delegable"] is False
    seen = team_drafts.get_for(conn, out["team_id"])
    assert seen["source"] == "changed_by_person" and seen["team"]["graph"]["nodes"] == []
    for record in (root / "inbox" / "team-drafts").glob("*.json"):
        record.unlink()
    with pytest.raises(tasks.Conflict, match="already exists"):
        _save(conn, "save-1")
    assert slot.is_symlink() and os.readlink(slot) == link


@needs_seed_roster
def test_a_draft_a_person_deleted_drops_out_of_the_list_and_its_record(root):
    conn = _conn()
    out = _save(conn, "save-1")
    storage.delete_structure(out["team_id"])
    assert team_drafts.list_for(conn)["teams"] == []
    assert list((root / "inbox" / "team-drafts").glob("*.json")) == []
    assert _save(conn, "save-1")["created"] is True                         # 같은 request_id 를 새 저장으로 받는다


# ── 읽기 ─────────────────────────────────────────────────────────────────────────────────────
def _person_team(team_id="people-team", **marks):
    """사람이 올린 팀 — `marks`(노드 id=권한)는 사람이 노드에 명시한 권한이다(적지 않은 노드는 비어 있다)."""
    doc = _team("People team")
    doc["meta"].update(id=team_id, status="testing", version=1)
    _node(doc, "writer")["role_prompt"] = "PRIVATE-INSTRUCTION"
    for node_id, permission in marks.items():
        _node(doc, node_id)["permission"] = permission
    storage.save_structure(doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    return doc


@needs_seed_roster
def test_a_persons_team_shows_its_shape_and_never_its_instructions(root):
    _person_team()
    conn = _conn(teams=("people-team",))
    out = team_drafts.get_for(conn, "people-team")
    assert out["source"] == "allowed" and out["delegable"] is True and "base_version" not in out
    text = json.dumps(out)
    assert "PRIVATE-INSTRUCTION" not in text and "role_prompt" not in text
    writer = _node(out["team"], "writer")
    assert writer["agent_ref"] == "claude" and writer["kind"] == "agent"
    assert {"from": "reviewer", "to": "writer", "condition": "output.verdict != 'pass'", "max_iterations": 3} \
        in out["team"]["graph"]["edges"]
    with pytest.raises(tasks.NotFound):
        team_drafts.get_for(_conn("stranger"), "people-team")


@needs_seed_roster
def test_the_list_puts_allowed_teams_first_then_this_connections_drafts(root):
    _person_team()
    conn = _conn(teams=("people-team", "missing-team"))
    draft = _save(conn, "save-1")
    rows = team_drafts.list_for(conn)["teams"]
    assert [(r["team_id"], r["source"], r["delegable"]) for r in rows] == [
        ("people-team", "allowed", True), (draft["team_id"], "draft", True)]
    assert rows[1]["base_version"] == draft["base_version"] and rows[1]["agents"] == ["claude", "codex"]
    mine = team_drafts.get_for(conn, draft["team_id"])
    assert mine["source"] == "draft" and mine["base_version"] == draft["base_version"]
    assert _node(mine["team"], "writer")["role_prompt"] == "Write it."


# ── 위임 판정 ─────────────────────────────────────────────────────────────────────────────────
@needs_seed_roster
def test_a_live_draft_is_delegable_and_stops_being_so_when_the_scope_narrows(root):
    conn = _conn()
    out = _save(conn, "save-1")
    team_drafts.check_delegable(conn, out["team_id"])                      # 지나간다
    off = tasks.put_connection(CONN, {**{k: conn[k] for k in ("kind", "service")}, "can": {"team_drafts": False},
                                      "allow": conn["allow"]})
    with pytest.raises(tasks.Forbidden, match="can no longer run its team drafts"):
        team_drafts.check_delegable(off, out["team_id"])
    narrow = _conn(agents=("claude",))
    with pytest.raises(tasks.Forbidden, match=r"no longer fits this connection \(agent_not_allowed\)"):
        team_drafts.check_delegable(narrow, out["team_id"])
    assert team_drafts.list_for(narrow)["teams"][0]["delegable"] is False


@needs_seed_roster
def test_a_team_that_is_neither_allowed_nor_a_draft_keeps_the_old_refusal(root):
    _person_team()
    with pytest.raises(tasks.Forbidden, match="^This team is not enabled for this connection$"):
        team_drafts.check_delegable(_conn(), "people-team")


def test_connection_checks_refuse_unknown_revoked_and_switched_off_connections(root):
    with pytest.raises(tasks.NotFound):
        team_drafts.connection_for("nobody")
    _conn("off", drafts=False)
    with pytest.raises(tasks.Forbidden, match="cannot draft teams"):
        team_drafts.connection_for("off")
    _conn("gone")
    tasks.revoke_connection("gone")
    with pytest.raises(tasks.Forbidden, match="revoked"):
        team_drafts.connection_for("gone")
    with pytest.raises(tasks.Invalid, match="draft teams"):
        tasks.put_connection("svc", {"kind": "service", "can": {"team_drafts": True}, "allow": {"agents": ["claude"]}})
    _conn()
    assert team_drafts.connection_for(CONN)["id"] == CONN


# ── 권한 상한 — 러너가 어댑터에 실제로 넘기는 권한(교차 검토 P1) ──────────────────────────────────
def _isolated_agent(root, agent_id="codex-isolated"):
    """격리 하네스로 도는 에이전트(로스터 사본) — 명시 없는 노드가 다노드 plan run 에서 `full` 을 받던 자리다."""
    roster = root / "registry" / "roster"
    doc = json.loads((roster / "codex.json").read_text(encoding="utf-8"))
    doc.update(id=agent_id, harness_mode="isolated")
    (roster / f"{agent_id}.json").write_text(json.dumps(doc), encoding="utf-8")
    return agent_id


def _three(iso):
    """claude · codex(상속) 와 격리 에이전트 하나 — 어느 노드도 permission 을 적지 않았다."""
    team = _team()
    team["graph"]["nodes"].append({"id": "checker", "agent_ref": iso, "role_prompt": "Check it."})
    team["graph"]["edges"].append({"from": "writer", "to": "checker", "transfer": {"mode": "relay"}})
    return team


def _prepared(team):
    """저장 · 실행과 같은 준비(검증 → 평탄화 → 재검증)를 지난 노드 — 러너가 도는 모양이다."""
    from backend import run_prep

    doc = copy.deepcopy(team)
    doc["meta"].update(id="probe", status="draft")
    prep = run_prep.prepare_structure(doc)
    assert prep.ok, prep.errors
    return prep.structure["graph"]["nodes"]


def _adapter_permissions(team, run_permission):
    """러너가 노드마다 어댑터에 넘길 권한 — 러너와 같은 함수(`permissions.native`)와 같은 단일/다노드 판정이다."""
    from backend import permissions

    nodes = _prepared(team)
    return {n["id"]: permissions.native(n, run_permission, single_model=len(nodes) == 1) for n in nodes}


def _without_permissions(team):
    out = copy.deepcopy(team)
    for node in out["graph"]["nodes"]:
        node.pop("permission", None)
    return out


@needs_seed_roster
def test_a_plan_connection_fills_plan_so_no_node_of_its_draft_runs_with_edits_or_full(root):
    iso = _isolated_agent(root)
    conn = _conn(agents=("claude", "codex", iso), max_permission="plan")
    result = team_drafts.evaluate(conn, _three(iso))
    assert result["valid"], result["errors"]
    out = result["team"]
    assert {n["id"]: n["permission"] for n in out["graph"]["nodes"]} == {"writer": "plan", "reviewer": "plan", "checker": "plan"}
    filled = [n for n in result["normalized"] if n["message"] == "Nabla set permission to plan, the most this connection allows"]
    assert [n["where"] for n in filled] == [{"node": "writer"}, {"node": "reviewer"}, {"node": "checker"}]
    assert _adapter_permissions(out, "plan") == {"writer": "plan", "reviewer": "plan", "checker": "plan"}
    # 채우기 전의 모양이면 러너는 상속 노드(claude · codex)에 edits, 격리 노드에 full 을 넘긴다 — plan 만 허락한 연결인데도
    assert _adapter_permissions(_without_permissions(out), "plan") == {"writer": "edits", "reviewer": "edits", "checker": "full"}


@needs_seed_roster
def test_an_edits_connection_fills_edits_and_each_task_runs_its_nodes_at_the_tasks_permission(root):
    iso = _isolated_agent(root)
    result = team_drafts.evaluate(_conn(agents=("claude", "codex", iso), max_permission="edits"), _three(iso))
    assert result["valid"], result["errors"]
    out = result["team"]
    assert {n["permission"] for n in out["graph"]["nodes"]} == {"edits"}
    assert set(_adapter_permissions(out, "plan").values()) == {"plan"}           # 명시한 노드는 plan run 에서 네이티브 plan(D119)
    assert set(_adapter_permissions(out, "edits").values()) == {"edits"}
    # 사람이 고르지 않은 권한은 채우지 않는다 — 적은 값은 그대로 둔다
    team = _three(iso)
    _node(team, "reviewer")["permission"] = "plan"
    kept = team_drafts.evaluate(_conn(agents=("claude", "codex", iso), max_permission="edits"), team)
    assert _node(kept["team"], "reviewer")["permission"] == "plan"
    assert [n["where"] for n in kept["normalized"] if "permission" in n["message"]] == [{"node": "writer"}, {"node": "checker"}]


@needs_seed_roster
def test_the_adapter_permission_check_follows_the_runners_rule(root):
    iso = _isolated_agent(root)
    out = team_drafts.evaluate(_conn(agents=("claude", "codex", iso)), _three(iso))["team"]
    nodes = _prepared(_without_permissions(out))
    assert team_drafts.adapter_permission_over("plan", nodes) == ("writer", "edits")
    assert team_drafts.adapter_permission_over("edits", nodes) == ("checker", "full")       # plan Task 의 격리 노드가 full 이다
    assert team_drafts.adapter_permission_over("plan", nodes[:1]) is None                  # 노드 하나면 plan 은 네이티브다(D28 · D80)
    assert team_drafts.adapter_permission_over("plan", [{"id": "gate", "kind": "human"},
                                                        {"id": "fn", "kind": "function"}]) is None
    assert team_drafts.adapter_permission_over("plan", _prepared(out)) is None


def _store_without_permissions(conn, iso):
    """권한 칸이 빈 채 저장된 초안(이 검사 전에 저장된 모양) — 파일을 고치고 소유 기록의 판을 맞춰 이 연결의 초안으로 둔다."""
    out = _save(conn, "save-1", _three(iso))
    doc = _without_permissions(storage.get_structure(out["team_id"]))
    saved = storage.save_structure(doc, base_version=out["base_version"])
    rec = team_drafts._read_record(out["team_id"])
    rec["version"] = repository_edit.version_of(saved)
    team_drafts._write_record(rec)
    assert team_drafts.ownership(CONN, out["team_id"]) == "draft"
    return out["team_id"]


@pytest.mark.parametrize("limit", ["plan", "edits"])
@needs_seed_roster
def test_a_stored_draft_whose_nodes_would_run_above_the_limit_is_refused_until_it_is_saved_again(root, limit):
    iso = _isolated_agent(root)
    conn = _conn(agents=("claude", "codex", iso), max_permission=limit)
    team_id = _store_without_permissions(conn, iso)
    with pytest.raises(tasks.Forbidden, match=r"no longer fits this connection \(permission_above_limit\)"):
        team_drafts.check_delegable(conn, team_id)
    seen = team_drafts.get_for(conn, team_id)
    assert seen["delegable"] is False and "permission_above_limit" in seen["why"]
    # 읽은 문서를 그대로 다시 저장하면 Nabla 가 권한을 채우고, 그러면 맡길 수 있다
    again = _save(conn, "save-2", seen["team"], team_id=team_id, base_version=seen["base_version"])
    assert {n["permission"] for n in storage.get_structure(team_id)["graph"]["nodes"]} == {limit}
    assert again["saved"] and team_drafts.get_for(conn, team_id)["delegable"] is True
    team_drafts.check_delegable(conn, team_id)


# ── 사람이 허락한 팀(allow.teams)의 권한 상한 — 목록 · 읽기가 위임과 같은 판정을 보인다 ─────────────────────────────────
@needs_seed_roster
def test_an_allowed_team_with_a_node_above_the_cap_is_not_delegable_until_the_cap_allows_it(root):
    _person_team("marked-team", reviewer="edits")
    plan = _conn(teams=("marked-team",), max_permission="plan")
    [row] = team_drafts.list_for(plan)["teams"]
    assert row["source"] == "allowed" and row["delegable"] is False
    assert "Node 'reviewer'" in row["why"] and "more than this connection allows (plan)" in row["why"]
    seen = team_drafts.get_for(plan, "marked-team")
    assert seen["source"] == "allowed" and seen["delegable"] is False
    assert "Node 'reviewer'" in seen["why"] and "more than this connection allows (plan)" in seen["why"]
    with pytest.raises(tasks.Forbidden, match=r"more than this connection allows \(plan\)"):
        tasks.check_scope(plan, {"assignee": {"team_id": "marked-team"}, "permission": "plan"})
    wide = _conn(teams=("marked-team",), max_permission="edits")                   # 사람이 상한을 올리면 같은 팀을 맡길 수 있다
    [row] = team_drafts.list_for(wide)["teams"]
    assert row["delegable"] is True and "why" not in row
    seen = team_drafts.get_for(wide, "marked-team")
    assert seen["delegable"] is True and "why" not in seen
    tasks.check_scope(wide, {"assignee": {"team_id": "marked-team"}, "permission": "edits"})


@needs("backend.executor.swarm_engine")
@needs_seed_roster
def test_a_connection_can_draft_a_swarm_and_the_shape_it_reads_back_leaves_out_the_written_pieces(root):
    team = _team()
    _swarm(team, max_workers=4, items=["Read chapter one", "Read chapter two"])
    result = team_drafts.evaluate(_conn(), team)
    assert result["valid"], result["errors"]
    assert result["team"]["policy"]["orchestration"]["swarm"]["max_workers"] == 4
    shape = team_drafts._shape(result["team"])
    assert shape["policy"]["orchestration"] == {"mode": "swarm", "swarm": {"max_workers": 4}}
    assert "items" in result["team"]["policy"]["orchestration"]["swarm"]             # 저장본은 그대로다


@needs("backend.executor.swarm_engine")
@needs_seed_roster
def test_the_guides_swarm_example_can_be_saved_and_the_words_it_teaches_are_the_engines(root):
    """안내서(`refs/swarm.md`)의 예시가 지금의 초안 규칙을 지나고, 이름을 대는 설정 · 단계 · 조각 상태가 엔진의 것과 같다."""
    from backend import swarm, swarm_ledger

    text = (REPO_ROOT / "backend" / "guides" / "orchestration" / "refs" / "swarm.md").read_text(encoding="utf-8")
    [block] = re.findall(r"```json\n(.*?)```", text, flags=re.S)
    result = team_drafts.evaluate(_conn(), json.loads(block))
    assert result["valid"], result["errors"]
    assert result["team"]["policy"]["orchestration"]["mode"] == "swarm"
    for word in {*swarm.DEFAULTS, "merge", "items", "specialists", *swarm.MERGES, *swarm_ledger.STATES, "measuring", "planning", "working", "merging", "stopped"}:
        assert word in text, word


@pytest.mark.parametrize("limit", ["plan", "edits"])
@needs_seed_roster
def test_an_allowed_teams_shape_shows_the_permission_it_runs_with_and_the_file_is_unchanged(root, limit):
    _person_team("shaped-team", writer="plan")                                      # writer 는 명시했고 reviewer 는 비어 있다
    path = root / "structures" / "shaped-team.json"
    before = path.read_bytes()
    seen = team_drafts.get_for(_conn(teams=("shaped-team",), max_permission=limit), "shaped-team")
    assert seen["delegable"] is True
    assert {n["id"]: n["permission"] for n in seen["team"]["graph"]["nodes"]} == {"writer": "plan", "reviewer": limit}
    assert path.read_bytes() == before                                              # 보이는 값일 뿐 팀 파일은 그대로다
    assert "permission" not in _node(storage.get_structure("shaped-team"), "reviewer")
    # 사람이 고쳐 허락을 잃은 초안은 채우지 않고 있는 그대로 보인다
    out = _save(_conn(), "save-1")
    set_status(out["team_id"], "testing")
    gone = team_drafts.get_for(_conn(max_permission="plan"), out["team_id"])
    assert gone["source"] == "changed_by_person" and gone["delegable"] is False and gone["why"] == team_drafts.CHANGED_WHY


def _wrapper_team(team_id, inner):
    """사람이 올린 팀 — 에이전트 노드 `intro` 다음에 다른 팀 `inner` 를 중첩 팀 노드 `T` 로 부른다(평탄화하면 `inner` 의 노드가 펴진다)."""
    doc = {"meta": {"id": team_id, "name": "Wrapper", "status": "testing", "version": 1},
           "graph": {"nodes": [{"id": "intro", "agent_ref": "claude", "role_prompt": "Open it."},
                               {"id": "T", "kind": "org", "org_ref": inner}],
                     "edges": [{"from": "intro", "to": "T", "transfer": {"mode": "relay", "payload": "full"}}],
                     "final_output": "T"},
           "policy": {"max_total_calls": 20}}
    storage.save_structure(doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)


@needs_seed_roster
def test_a_nested_teams_inner_node_above_the_cap_is_caught_at_delegation_but_not_by_the_quick_list_check(root):
    _person_team("inner-team", reviewer="edits")
    _wrapper_team("outer-team", "inner-team")
    plan = _conn(teams=("outer-team",), max_permission="plan")
    [row] = team_drafts.list_for(plan)["teams"]
    # 목록은 저장된 파일의 최상위 노드만 본다(알려진 한계) — 중첩 팀 안의 노드는 위임 때 평탄화해서 잰다
    assert row["team_id"] == "outer-team" and row["delegable"] is True and "why" not in row
    seen = team_drafts.get_for(plan, "outer-team")
    assert seen["delegable"] is False                                               # 평탄화한 노드 `T.reviewer` 가 걸린다
    assert "Node 'T.reviewer'" in seen["why"] and "more than this connection allows (plan)" in seen["why"]
    with pytest.raises(tasks.Forbidden, match=r"Node 'T\.reviewer' .* more than this connection allows \(plan\)"):
        tasks.check_scope(plan, {"assignee": {"team_id": "outer-team"}, "permission": "plan"})
    wide = _conn(teams=("outer-team",), max_permission="edits")
    assert team_drafts.get_for(wide, "outer-team")["delegable"] is True
    tasks.check_scope(wide, {"assignee": {"team_id": "outer-team"}, "permission": "edits"})


@needs_seed_roster
def test_a_dynamic_pool_draft_is_valid_without_edges(root):
    """동적 팀(D644) — 연결이 낸 초안도 풀로 저장할 수 있다. 멤버마다의 예산은 스키마 상한(MAX_LOOP)이 묶는다."""
    team = _team()
    team["graph"]["edges"] = []
    team["policy"]["orchestration"] = {"mode": "dynamic", "conductor": "reviewer"}
    result = team_drafts.evaluate(_conn(), team)
    assert result["valid"], result["errors"]
    assert result["team"]["policy"]["orchestration"] == {"mode": "dynamic", "conductor": "reviewer"}
    team["policy"]["orchestration"]["member_budget"] = team_drafts.MAX_LOOP + 1
    assert not team_drafts.evaluate(_conn(), team)["valid"]
