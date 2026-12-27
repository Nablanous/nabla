"""조사 모드(research, D400)와 네트워크 요청(D402)이 드러나는 표면 — CLI · REST · 재개 · 구조 스키마 · 검증기 · 위임 문.

`permissions.py` 가 규칙의 한 곳이고 여기서는 그 규칙이 입구마다 같은 값을 내는지 잠근다.
  ① CLI `--permission research`(`--plan` 은 그대로), 인자가 없으면 팀의 `policy.permission`, 호출자가 고르면 호출자가 이긴다
  ② REST 요청의 `permission`/`plan`/정책 기본 · 400
  ③ 재개 — CLI 와 REST 가 같은 함수(`of_run`)로 research 를 이어 받는다
  ④ 구조 스키마(노드 `permission: research` · `network` · `policy.permission` · `policy.network`)와 검증기 경고
  ⑤ 연결(Task · 팀 초안)의 권한 상한 — research 는 plan 보다 넓다
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import shutil
import types
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from backend import cli, storage, tasks, team_drafts
from backend.executor.adapters.mock import MockAdapter
from backend.main import _req_permission, create_app
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT
from _optional import needs_seed_roster

REGISTRY = REPO_ROOT / "registry"


def _struct(nodes=None, policy=None) -> dict[str, Any]:
    return {"meta": {"id": "rs", "name": "rs", "status": "draft"},
            "graph": {"nodes": nodes or [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r"}], "final_output": "a"},
            "policy": policy or {}}


# ── ① CLI ────────────────────────────────────────────────────────────
def _parse(argv):
    captured: dict[str, Any] = {}

    def fake(args):
        captured["args"] = args
        return 0

    original = cli._cmd_run
    cli._cmd_run = fake
    try:
        assert cli.main(argv) == 0
    finally:
        cli._cmd_run = original
    return captured["args"]


def test_cli_accepts_research_and_keeps_plan_as_it_was(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: REGISTRY)
    assert _parse(["run", "t", "q", "--permission", "research"]).permission == "research"
    plan = _parse(["run", "t", "q", "--plan"])
    assert plan.plan is True and plan.permission is None
    assert cli._args_permission(plan) == "plan"                              # 옛 --plan 의 뜻은 그대로


@pytest.mark.parametrize("argv, want", [([], None), (["--network"], True), (["--no-network"], False)])
def test_cli_network_choice(monkeypatch, argv, want):
    monkeypatch.setattr(storage, "registry_dir", lambda: REGISTRY)
    assert _parse(["run", "t", "q", *argv]).network is want


def test_cli_prints_the_enforcement_notices_as_warning_lines(capsys):
    """`⚠` 줄이다(동결된 `▸ ✓ ✗ ↺` 줄이 아니다) — 네트워크 요청과 조사 모드의 읽기 전용, 둘 다 걸지 못한 부분을 한 줄로 알린다(D403 · D406)."""
    cli._print_event("network_notice", {"node": "web", "requested": True, "note": "network is allowed only in the prompt — this agent has no switch for it"})
    cli._print_event("permission_notice", {"node": "web", "note": "read-only research is only partly enforced by this agent"})
    err = capsys.readouterr().err.splitlines()
    assert err == ["⚠ web network allowed — network is allowed only in the prompt — this agent has no switch for it",
                   "⚠ web read-only — read-only research is only partly enforced by this agent"]


def test_cli_help_lists_the_four_levels(capsys, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: REGISTRY)
    with pytest.raises(SystemExit) as caught:
        cli.main(["run", "--help"])
    out = capsys.readouterr().out
    assert caught.value.code == 0 and "{full,edits,plan,research}" in out and "--plan" in out


def test_cli_rejects_an_unknown_permission(capsys, monkeypatch):
    monkeypatch.setattr(storage, "registry_dir", lambda: REGISTRY)
    with pytest.raises(SystemExit) as caught:
        cli.main(["run", "t", "q", "--permission", "bypass"])
    assert caught.value.code == 2 and "research" in capsys.readouterr().err


@pytest.mark.parametrize("ns, policy, want", [
    (dict(permission=None, plan=False), {"permission": "research"}, "research"),     # 안 골랐으면 팀의 기본(D401)
    (dict(permission=None, plan=False), {}, "full"),
    (dict(permission=None, plan=True), {"permission": "research"}, "plan"),          # --plan 은 호출자가 고른 것이다
    (dict(permission="edits", plan=False), {"permission": "research"}, "edits"),     # 호출자가 정책을 이긴다
    (dict(permission="research", plan=False), {"permission": "full"}, "research"),
    (dict(permission="", plan=False), {"permission": "plan"}, "plan"),
])
def test_cli_permission_comes_from_the_caller_then_the_team_policy(ns, policy, want):
    assert cli._args_permission(types.SimpleNamespace(**ns), _struct(policy=policy)) == want


def test_cli_run_reaches_the_runner_as_research_without_a_flag_when_the_team_says_so(monkeypatch):
    """`_execute` 가 러너에 넘기는 권한 — 팀의 policy.permission 이 인자 없는 `nabla run` 의 기본이 된다."""
    seen: dict[str, Any] = {}

    class Stop(Exception):
        pass

    class FakeRunner:
        def __init__(self, struct, query, **kw):
            seen["permission"], seen["network"] = kw["permission"], kw["network"]
            raise Stop

    monkeypatch.setattr("backend.executor.team_runner.TeamRunner", FakeRunner)
    monkeypatch.setattr(cli.db, "index_run", lambda rid: None, raising=False)
    args = argparse.Namespace(mock=True, json=False, workspace=None, no_branch=True, permission=None, plan=False, auto_approve=False,
                              network=False)
    struct = _struct(policy={"permission": "research", "network": True})
    with pytest.raises(Stop):
        asyncio.run(cli._execute(struct, "q", args))
    assert seen == {"permission": "research", "network": False}       # run 단 선택은 러너가 정책 위에서 쓴다 — CLI 가 정책을 덮어쓰지 않는다


def test_cli_resume_keeps_research(monkeypatch):
    seen: dict[str, Any] = {}

    async def fake_execute(struct, query, args, routing=None, resume_from=None):
        seen["permission"], seen["network"] = args.permission, args.network
        return 0

    monkeypatch.setattr(cli, "_execute", fake_execute)
    monkeypatch.setattr(storage, "get_run", lambda rid: {
        "run_id": rid, "query": "q", "permission": "research", "plan_mode": False, "status": "stopped",
        "structure": {"meta": {"id": "s"}, "graph": {"nodes": [], "edges": []}, "policy": {"permission": "full"}}})
    assert cli._cmd_resume(argparse.Namespace(run_id="r1", mock=True, json=False)) == 0
    assert seen == {"permission": "research", "network": None}    # run 기록의 permission 이 정본 — 정책의 기본(full)이 아니다. 선택하지 않았으면 None

    monkeypatch.setattr(storage, "get_run", lambda rid: {
        "run_id": rid, "query": "q", "permission": "research", "network": True, "status": "stopped",
        "structure": {"meta": {"id": "s"}, "graph": {"nodes": [], "edges": []}}})
    assert cli._cmd_resume(argparse.Namespace(run_id="r1", mock=True, json=False)) == 0
    assert seen == {"permission": "research", "network": True}   # --network 로 시작한 run 의 선택도 이어 간다


# ── ② REST ───────────────────────────────────────────────────────────
def test_req_permission_follows_the_same_rules_and_refuses_garbage():
    from fastapi import HTTPException

    policy = _struct(policy={"permission": "research"})
    assert _req_permission(types.SimpleNamespace(plan=False, permission="research")) == "research"
    assert _req_permission(types.SimpleNamespace(plan=False, permission=None), policy) == "research"
    assert _req_permission(types.SimpleNamespace(plan=True, permission=None), policy) == "plan"
    assert _req_permission(types.SimpleNamespace(plan=False, permission="edits"), policy) == "edits"
    assert _req_permission(types.SimpleNamespace(plan=False, permission=None)) == "full"
    with pytest.raises(HTTPException) as e:
        _req_permission(types.SimpleNamespace(plan=False, permission="bypass"), policy)
    assert e.value.status_code == 400 and "research" in e.value.detail


@pytest.fixture
def app(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    a = create_app()
    a.state.adapter_factory = lambda entry: MockAdapter(entry)
    return a


async def _wait(c, run_id, timeout=15.0):
    for _ in range(int(timeout / 0.1)):
        r = (await c.get(f"/api/runs/{run_id}")).json()
        if r.get("status") in ("completed", "failed", "stopped", "timeout"):
            return r
        await asyncio.sleep(0.1)
    raise AssertionError("run 미완료")


def _team(policy=None, **node):
    return {"meta": {"id": "rs-api", "name": "rs api", "status": "draft"},
            "graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r", **node},
                                {"id": "b", "model": {"id": "codex"}, "role_prompt": "r", "network": True}],
                      "edges": [{"from": "a", "to": "b", "transfer": {"mode": "relay", "payload": "full"}}], "final_output": "b"},
            "policy": {"workspace": "none", **(policy or {})}}


async def test_post_runs_takes_research_and_records_it(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.post("/api/runs", json={"query": "q", "structure": _team(), "permission": "research"})
        assert resp.status_code == 200, resp.text
        run = await _wait(c, resp.json()["run_id"])
    assert run["status"] == "completed" and run["permission"] == "research" and run["plan_mode"] is False
    rows = {ne["node"]: ne for ne in run["node_executions"]}
    assert {r["permission"] for r in rows.values()} == {"research"} and {r["native_permission"] for r in rows.values()} == {"plan"}
    assert rows["a"]["network"]["requested"] is False and rows["a"]["network"]["source"] == "default"
    assert rows["b"]["network"]["requested"] is True and rows["b"]["network"]["source"] == "node"


async def test_post_runs_takes_a_run_level_network_choice_and_resume_keeps_it(app):
    team = _team(policy={"network": False})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.post("/api/runs", json={"query": "q", "structure": team, "permission": "research", "network": True})
        assert resp.status_code == 200, resp.text
        run = await _wait(c, resp.json()["run_id"])
        assert run["network"] is True
        rows = {ne["node"]: ne["network"] for ne in run["node_executions"]}
        assert rows["a"]["requested"] is True and rows["a"]["source"] == "run"           # 노드가 안 적은 노드는 호출자의 선택
        assert rows["b"]["requested"] is True and rows["b"]["source"] == "node"          # 노드가 적은 값이 이긴다
        for bad in ("maybe", "yes", 1, "true"):                                          # 엄격한 불린 — "yes"·1 을 허용으로 읽지 않는다(D406)
            refused = await c.post("/api/runs", json={"query": "q", "structure": team, "network": bad})
            assert refused.status_code == 422, bad                                       # 불린이 아니면 요청 모델이 거절한다
    team2 = _team()
    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={"a"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        first = (await c.post("/api/runs", json={"query": "q", "structure": team2, "permission": "research",
                                                 "network": False})).json()["run_id"]
        failed = await _wait(c, first)
        assert failed["status"] != "completed" and failed["network"] is False
        app.state.adapter_factory = lambda entry: MockAdapter(entry)
        run = await _wait(c, (await c.post(f"/api/runs/{first}/resume")).json()["run_id"])
    assert run["status"] == "completed" and run["network"] is False
    rows = {ne["node"]: ne["network"] for ne in run["node_executions"]}
    assert (rows["a"]["requested"], rows["a"]["source"]) == (False, "run")             # 다시 돈 노드가 호출자의 선택을 이어 받았다
    assert (rows["b"]["requested"], rows["b"]["source"]) == (True, "node")


@needs_seed_roster
async def test_the_standalone_node_chat_keeps_the_nodes_network_request(app, monkeypatch):
    """Build 의 노드에 미리 말을 거는 solo 호출("Ask with this role" - 노드 하나 run, `POST /api/runs` 의 `agent`) - 처음 판은 `network` 칸이 없어 노드의
    차단(거짓)을 버린 채 돌았고 조사 노드의 허용은 조사 모드의 기본 차단으로 바뀌었다(D406 - Codex 검토 2라운드). 거짓(차단)도 요청이고, 노드의 칸(`agent.network`)이다."""
    monkeypatch.setenv("NABLA_MOCK", "1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        async def solo(permission, **node):
            resp = await c.post("/api/runs", json={"query": "hello", "agent": {"id": "claude", **node}, "permission": permission})
            assert resp.status_code == 200, resp.text
            run = await _wait(c, resp.json()["run_id"])
            return {ne["node"]: ne for ne in run["node_executions"]}["agent"]["network"]

        deny = await solo("full", network=False)
        assert (deny["requested"], deny["source"]) == (False, "node")
        allow = await solo("research", network=True)
        assert (allow["requested"], allow["source"]) == (True, "node")
        default = await solo("research")
        assert (default["requested"], default["source"]) == (False, "default")
        assert (await solo("full"))["requested"] is None                                   # 요청이 없으면 종전 그대로
        for bad in ("yes", 1, "true"):                                                     # 엄격한 불린 - 허용으로 읽지 않는다
            refused = await c.post("/api/runs", json={"query": "q", "agent": {"id": "claude", "network": bad}})
            assert refused.status_code == 422, bad


async def test_the_raw_model_chat_keeps_the_callers_network_request(app, monkeypatch):
    """`POST /api/runs` 의 `model_id` 갈래(원시 단일 모델 - 채팅 턴의 원시 모델 갈래가 지었던 것과 같은 구조) - 노드를 서버가 즉석에서 지으니 호출자의 선택은
    run 수준으로 닿아야 한다. 처음엔 채팅 턴의 이 갈래만 `network` 를 버려 거짓(차단)이 사라지고 참(허용)이 조사 모드의 기본 차단으로 바뀌었다(D406 - Codex 검토 3라운드)."""
    monkeypatch.setenv("NABLA_MOCK", "1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        async def raw(**body):
            resp = await c.post("/api/runs", json={"query": "hello", "model_id": "claude-code", **body})
            assert resp.status_code == 200, resp.text
            run = await _wait(c, resp.json()["run_id"])
            (row,) = run["node_executions"]
            return run.get("network"), row["network"]

        run_net, deny = await raw(permission="full", network=False)
        assert run_net is False and (deny["requested"], deny["source"]) == (False, "run")
        run_net, allow = await raw(permission="research", network=True)
        assert run_net is True and (allow["requested"], allow["source"]) == (True, "run")
        run_net, default = await raw(permission="research")
        assert run_net is None and (default["requested"], default["source"]) == (False, "default")
        run_net, untouched = await raw(permission="full")                                   # 요청이 없으면 종전 그대로
        assert run_net is None and untouched["requested"] is None


def test_cli_replays_the_node_chat_warnings(capsys):
    cli._print_event("node_chat", {"node": "a", "mode": "context",
                                  "warnings": ["network denied — network is denied only in the prompt — this agent has no switch for it"]})
    cli._print_event("node_chat", {"node": "b", "mode": "resume"})                                  # 경고가 없으면 종전 한 줄뿐이다
    assert capsys.readouterr().err.splitlines() == [
        "↳ a chat · context",
        "⚠ a chat — network denied — network is denied only in the prompt — this agent has no switch for it",
        "↳ b chat · resume"]


def test_the_chat_tui_shows_the_network_and_read_only_notices():
    """`/workflows` 로 도는 조사 팀도 `nabla run` 과 같은 경고 줄을 본다 - TUI 의 이벤트 formatter 가 두 이벤트를 몰라 줄이 아예 없었다(D406, 독립 훑기)."""
    from backend.tui import model as tui

    assert tui.event_line({"event": "network_notice", "node": "a", "requested": False, "note": "x"}) == ("⚠", "a network denied — x", "warn")
    assert tui.event_line({"event": "network_notice", "node": "a", "requested": True, "note": "x"}) == ("⚠", "a network allowed — x", "warn")
    assert tui.event_line({"event": "permission_notice", "node": "a", "note": "y"}) == ("⚠", "a read-only — y", "warn")


async def test_post_runs_without_a_permission_follows_the_team_policy(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.post("/api/runs", json={"query": "q", "structure": _team(policy={"permission": "research"})})
        assert resp.status_code == 200, resp.text
        run = await _wait(c, resp.json()["run_id"])
        assert run["permission"] == "research"
        # 호출자가 고르면 팀의 기본을 이긴다 — plan 불린도 마찬가지다
        resp = await c.post("/api/runs", json={"query": "q", "structure": _team(policy={"permission": "research"}), "plan": True})
        assert (await _wait(c, resp.json()["run_id"]))["permission"] == "plan"
        resp = await c.post("/api/runs", json={"query": "q", "structure": _team(policy={"permission": "research"}), "permission": "edits"})
        assert (await _wait(c, resp.json()["run_id"]))["permission"] == "edits"


async def test_post_runs_refuses_an_unknown_permission(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.post("/api/runs", json={"query": "q", "structure": _team(), "permission": "bypass"})
    assert resp.status_code == 400 and "research" in resp.json()["detail"]


# ── ③ 재개 ───────────────────────────────────────────────────────────
async def test_rest_resume_keeps_research(app):
    """한 노드가 죽은 조사 run 을 재개하면 새 run 도 조사 모드다 — 안 이으면 기본 full 로 떨어져 읽기 전용이 사라진다."""
    team = _team()
    app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={"b"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        first = (await c.post("/api/runs", json={"query": "q", "structure": team, "permission": "research"})).json()["run_id"]
        failed = await _wait(c, first)
        assert failed["status"] != "completed" and failed["permission"] == "research"
        app.state.adapter_factory = lambda entry: MockAdapter(entry)
        resumed = await c.post(f"/api/runs/{first}/resume")
        assert resumed.status_code == 200, resumed.text
        run = await _wait(c, resumed.json()["run_id"])
    assert run["status"] == "completed" and run["permission"] == "research" and run["resumed_from"] == first
    assert {ne["native_permission"] for ne in run["node_executions"]} == {"plan"}


# ── ④ 구조 스키마 · 검증기 ───────────────────────────────────────────
def _check(nodes=None, policy=None):
    return validate_structure(_struct(nodes, policy), registry_dir=REGISTRY)


@pytest.mark.parametrize("node", [
    {"permission": "research"}, {"permission": "research", "network": True}, {"network": False},
])
def test_schema_accepts_research_and_a_boolean_network(node):
    res = _check([{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r", **node}])
    assert res.valid, res.errors


@pytest.mark.parametrize("node", [{"network": "true"}, {"network": 1}, {"network": None}, {"permission": "readonly"}])
def test_schema_refuses_a_network_that_is_not_a_boolean_and_unknown_permissions(node):
    assert not _check([{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r", **node}]).valid


@pytest.mark.parametrize("policy, ok", [
    ({"permission": "research"}, True), ({"permission": "plan", "network": True}, True), ({"network": False}, True),
    ({"permission": "bogus"}, False), ({"network": "yes"}, False), ({"permission": None}, False),
])
def test_schema_policy_defaults(policy, ok):
    assert _check(policy=policy).valid is ok


def _warn(node):
    res = _check([{"id": "a", "role_prompt": "r", **node}])
    assert res.valid, res.errors
    return [w for w in res.warnings if "network" in w]


def test_validator_warns_only_when_the_vendor_has_no_switch():
    assert any("only a request" in w and "'antigravity'" in w for w in _warn({"model": {"id": "antigravity"}, "network": True}))
    assert any("denied" in w for w in _warn({"model": {"id": "antigravity"}, "network": False}))
    for model in ("claude-code", "codex", "kimi", "grok-cli"):                      # 벤더 장치로 거는 어댑터
        assert _warn({"model": {"id": model}, "network": True}) == [], model
    assert _warn({"model": {"id": "deepseek-api"}, "network": True}) == []         # API — 걸 것이 없다
    assert any("hermes" in w for w in _warn({"model": {"id": "hermes"}, "network": True}))
    assert _warn({"model": {"id": "antigravity"}}) == []                           # 요청이 없으면 경고도 없다


def test_validator_treats_a_research_permission_like_plan_for_the_adapter_level():
    res = _check([{"id": "a", "role_prompt": "r", "model": {"id": "hermes"}, "permission": "research"}])
    assert any("permission 'research' is only a request" in w for w in res.warnings)
    res = _check([{"id": "a", "role_prompt": "r", "model": {"id": "claude-code"}, "permission": "research"}])
    assert not any("only a request" in w for w in res.warnings)


def test_network_is_an_error_on_a_human_node_and_on_a_function_node_even_when_false():
    """모델을 부르지 않는 노드의 `network` 는 값이 false 여도 뜻이 없다(D406) — 예전 거름은 False 를 비어 있는 값으로 건너뛰었다."""
    edge = [{"from": "a", "to": "h", "transfer": {"mode": "relay", "payload": "full"}}]
    base = {"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r"}

    def check(human):
        return validate_structure({"meta": {"id": "x", "name": "x", "status": "draft"},
                                   "graph": {"nodes": [base, human], "edges": edge, "final_output": "h"}, "policy": {}},
                                  registry_dir=REGISTRY)

    for value in (True, False):
        res = check({"id": "h", "kind": "human", "prompt": "ok?", "network": value})
        assert any("a human node runs no model — remove network" in e for e in res.errors), (value, res.errors)
    assert check({"id": "h", "kind": "human", "prompt": "ok?"}).valid


def test_an_organization_blocks_own_permission_and_network_are_warned_not_silently_dropped():
    """평탄화는 블록 노드를 지우므로 블록에 단 `permission` · `network` 는 하위 노드에 닿지 않는다 - 말없이 버리면 `permission: research` 를 단 사람이 하위 팀이 읽기 전용이라고 믿는다(D406, 독립 훑기).
    에러는 아니다(예전에 저장한 팀이 깨지지 않게) - `network: false` 도 요청이다."""
    child = {"meta": {"id": "child", "name": "child", "status": "draft"},
             "graph": {"nodes": [{"id": "w", "model": {"id": "claude-code"}, "role_prompt": "r"}], "final_output": "w"}, "policy": {}}

    def check(block):
        parent = {"meta": {"id": "parent", "name": "parent", "status": "draft"},
                  "graph": {"nodes": [{"id": "sub", "kind": "org", "org_ref": "child", **block}], "final_output": "sub"}, "policy": {}}
        res = validate_structure(parent, registry_dir=REGISTRY, structure_lookup=lambda ref: child if ref == "child" else None)
        assert res.valid, res.errors
        return [w for w in res.warnings if "organization block" in w.lower() and "ignored" in w]

    assert any("permission is ignored on an organization block" in w for w in check({"permission": "research"}))
    assert any("network is ignored on an organization block" in w for w in check({"network": False}))          # 거짓도 요청이다
    assert len(check({"permission": "plan", "network": True})) == 2
    assert check({}) == []


_PTY = {"transport": "pty", "harness_mode": "inherit"}


@needs_seed_roster
def test_a_terminal_node_cannot_be_a_research_node_and_a_research_default_team_is_warned():
    """터미널(PTY)은 어댑터 플래그를 못 싣는다 — 노드가 research 를 명시했으면 서로 모순이라 ERROR, 팀의 기본 권한이 research 면 WARNING 이다(D406)."""
    node = {"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r", **_PTY}
    res = _check([{**node, "permission": "research"}])
    assert not res.valid and any("terminal (pty) node cannot carry the read-only settings" in e for e in res.errors), res.errors
    res = _check([node], policy={"permission": "research"})
    assert res.valid, res.errors
    assert any("defaults to research mode, which cannot run a terminal (pty) node" in w for w in res.warnings), res.warnings
    # 그 밖은 조용하다 — plan 의 터미널은 종전 그대로, 헤드리스는 문제없다
    for permission in ("plan", "edits", "full"):
        res = _check([{**node, "permission": permission}])
        assert res.valid and not any("research" in w for w in res.warnings), (permission, res.errors, res.warnings)
    assert not any("research" in w for w in _check([node], policy={"permission": "edits"}).warnings)
    headless = {"id": "a", "model": {"id": "claude-code"}, "role_prompt": "r", "permission": "research", "transport": "headless"}
    res = _check([headless], policy={"permission": "research"})
    assert res.valid and not any("terminal" in w for w in res.warnings), res.warnings
    # 로스터의 기본 전송로가 터미널인 데스크탑 에이전트(`agent_ref`)도 같다 — 평탄화 뒤 재검증은 적은 값과 기본에서 온 값을 가리지 못하고, 어느 쪽이든 실행 전에 거절될 노드다
    desktop = {"id": "a", "agent_ref": "claude", "role_prompt": "r", "permission": "research"}
    res = _check([desktop])
    assert not res.valid and any("terminal (pty) node cannot carry the read-only settings" in e for e in res.errors), res.errors
    res = _check([{**desktop, "transport": "headless", "harness_mode": "isolated"}])
    assert res.valid and not any("terminal" in w for w in res.warnings), (res.errors, res.warnings)


@needs_seed_roster
def test_the_documented_research_team_resolves_to_headless_isolated_nodes():
    """`docs/guide/cli.md` 의 예제 팀 — 데스크탑 에이전트는 노드가 말하지 않으면 터미널(PTY)이라 조사 모드가 거절한다(D406). 예제가 그 길을 따르게 잠근다."""
    import json
    import re

    from backend import run_prep

    text = (REPO_ROOT / "docs" / "guide" / "cli.md").read_text(encoding="utf-8")
    block = re.search(r'```json\n(\{\n  "meta": \{"id": "research-scan".*?\n\})\n```', text, re.S)
    assert block, "예제 팀을 못 찾았다 — cli.md 의 Research runs 절"
    prep = run_prep.prepare_structure(json.loads(block.group(1)))
    assert prep.errors == [], prep.errors
    nodes = {n["id"]: n for n in prep.structure["graph"]["nodes"]}
    assert {n["transport"] for n in nodes.values()} == {"headless"}
    assert {n["harness_mode"] for n in nodes.values()} == {"isolated"}
    assert nodes["web_research"]["network"] is True and nodes["fact_check"]["network"] is True and "network" not in nodes["summarize"]
    assert prep.structure["policy"]["permission"] == "research"
    assert not any("terminal" in w for w in prep.warnings + prep.flatten_warnings)


def test_the_validator_says_a_research_job_cannot_be_denied_the_web():
    """Deep Research 모델은 웹 검색이 본체다 — 차단을 적은 노드는 저장할 때 알려 준다(D406). 허용은 켤 것이 없어 조용하다."""
    deny = _warn({"model": {"id": "openai-deep-research"}, "network": False})
    assert any("network denied is only a request to 'openai-deep-research' — it has no switch for it" in w for w in deny), deny
    assert _warn({"model": {"id": "openai-deep-research"}, "network": True}) == []


def test_a_nested_teams_permission_and_network_defaults_are_reported_as_overridden():
    """하위 팀의 `policy.permission`·`policy.network` 는 상위가 이긴다 — 조용히 사라지지 않고 경고한다(D406)."""
    from backend.composite import _merge_policy

    parent = {"policy": {"network": True}}
    warnings: list[str] = []
    _merge_policy(parent, {"policy": {"network": False, "permission": "research"}}, "blk", "sub", warnings)
    assert parent["policy"]["network"] is True and "permission" not in parent["policy"]
    assert any("sub policy.network=False is overridden by the parent policy" in w for w in warnings)
    assert any("sub policy.permission=research is overridden by the parent policy" in w for w in warnings)
    quiet: list[str] = []
    _merge_policy({"policy": {"network": False, "permission": "research"}},
                  {"policy": {"network": False, "permission": "research"}}, "blk", "sub", quiet)
    assert quiet == []                                       # 같은 값이면 조용하다


# ── ⑤ 연결 · 팀 초안 ─────────────────────────────────────────────────
def test_a_connection_that_caps_at_plan_cannot_hand_over_a_research_node():
    research = [{"id": "r", "permission": "research"}]
    with pytest.raises(tasks.Forbidden, match="research permission, more than this connection allows"):
        tasks.check_team_nodes(research, "plan")
    tasks.check_team_nodes(research, "edits")                                       # edits 상한은 읽기 전용 조사를 맡길 수 있다
    tasks.check_team_nodes([{"id": "p", "permission": "plan"}], "plan")


def test_filling_the_cap_never_overwrites_an_explicit_research_node():
    nodes = [{"id": "a"}, {"id": "r", "permission": "research"}, {"id": "p", "permission": "plan"}]
    out = tasks.cap_team_nodes(copy.deepcopy(nodes), "edits")
    assert [n["permission"] for n in out] == ["edits", "research", "plan"]          # 덮어쓰면 읽기 전용 노드가 쓰기로 넓어진다


def test_the_adapter_level_never_exceeds_the_cap_for_a_research_team():
    nodes = [{"id": "r", "permission": "research"}, {"id": "q"}]
    assert team_drafts.adapter_permission_over("plan", tasks.cap_team_nodes(nodes, "plan")) is None


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    (tmp_path / "structures").mkdir()
    return tmp_path


def _draft_team(**node):
    return {"meta": {"name": "Researcher"},
            "graph": {"nodes": [{"id": "writer", "agent_ref": "claude", "role_prompt": "Research it.", "output_contract": "prose", **node}],
                      "edges": [], "final_output": "writer"},
            "policy": {"max_total_calls": 5}}


def _conn(max_permission):
    return tasks.put_connection("pm", {"kind": "local", "service": "claude", "can": {"team_drafts": True},
                                       "allow": {"agents": ["claude"], "teams": [], "max_permission": max_permission}})


@needs_seed_roster
def test_a_team_draft_may_not_exceed_the_connection_with_research_and_may_not_set_network(root):
    result = team_drafts.evaluate(_conn("plan"), _draft_team(permission="research"))
    assert [e["code"] for e in result["errors"]] == ["permission_above_limit"]
    assert team_drafts.evaluate(_conn("edits"), _draft_team(permission="research"))["valid"]
    # 네트워크 칸은 연결이 만든 초안에 없다 — 사람이 Nabla 에서 더한다(fail-closed)
    blocked = team_drafts.evaluate(_conn("edits"), _draft_team(network=True))
    assert [e["code"] for e in blocked["errors"]] == ["field_not_allowed"]
    policy = _draft_team()
    policy["policy"]["network"] = True
    assert [e["code"] for e in team_drafts.evaluate(_conn("edits"), policy)["errors"]] == ["field_not_allowed"]
    policy["policy"] = {"max_total_calls": 5, "permission": "research"}
    assert [e["code"] for e in team_drafts.evaluate(_conn("edits"), policy)["errors"]] == ["field_not_allowed"]


# ── 강제로 끝난 run 의 복구 기록 ─────────────────────────────────────
def test_a_killed_run_keeps_its_permission_and_network_choice_in_the_recovery_record(tmp_path, monkeypatch):
    """프로세스가 죽어 run.json 이 없는 run 도 `stopped` 로 닫힐 때 조사 모드와 run 단 네트워크 선택을 잃지 않는다 — 재개가 거기서 읽는다."""
    from backend import run_recovery

    runner = types.SimpleNamespace(run_dir=tmp_path / "run_x", run_id="x", structure=_struct(policy={"permission": "full"}),
                                   query="q", mode="cli", permission="research", run_network=True, attachments=[],
                                   workspace=None, resumed_from=None)
    run_recovery.write_launch(runner, kind="cli")
    monkeypatch.setattr(run_recovery, "owner_alive", lambda run_dir: False)
    record = run_recovery.recover(runner.run_dir)
    assert record["permission"] == "research" and record["plan_mode"] is False and record["network"] is True
    from backend import permissions
    assert permissions.of_run(record) == "research" and permissions.run_network_of(record) is True
