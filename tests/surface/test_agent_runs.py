"""노드 하나 run(D651 3단계) — `POST /api/runs` 의 `agent` 갈래와 `start_run` 의 프로세스 안 키워드.

Nabla 의 채팅 턴이 걷히면 로스터 에이전트 하나를 돌리는 길은 이것 하나다 — Build 의 "Ask with this role", 엔진이 돌리지 못하는 위임 Task,
봇 대화(D587), 공유 세션(D582)이 같은 갈래를 부른다. 여기서 잠그는 것은 넷이다.

  1. 꼴 — 즉석 solo 구조(`_agent_solo_structure`)의 노드 하나가 요청한 칸만 싣는다. run 의 칸(권한 · run 의 네트워크 · 출처 · 작업 폴더)은 `RunRequest` 의 것이고
     모드를 고르지 않은 run 은 `chat`(로스터 에이전트와의 직접 대화 - 산출물 계약이 없다)이다.
  2. 검사 — 채팅 턴의 로스터 갈래와 같은 문이다: 없는 에이전트 404, 그 노드가 실제로 도는 모델이 못 받는 강도 400, 엄격한 권한(`chat_permissions.enforce` ·
     `enforce_own`), 프리플라이트. `agent` 와 함께 올 수 없는 칸은 400 이고, `agent` 가 받지 않는 칸은 버리지 않고 422 다(권한을 `agent` 안에 넣은 요청이 조용히
     full 로 돌지 않게).
  3. 프로세스 안 키워드 — `origin` · `max_permission` · `session_id` · `question` · `run_branch` 는 요청 본문으로 못 들어온다. 봇 대화 꼴의 run 은 `harness_mode: isolated` ·
     `source: chat` 을 기록한다.
  4. 비용 문 — 새 모델 호출 입구가 아니다. 팀 run 의 문(`_launch` 의 `run_admission`, 입구 대장의 `run.create`)을 그대로 지난다.

실행은 대부분 시작하지 않는다(`RunManager.start` 를 가로채 구조 · 인자만 잡는다). run 기록을 재는 시험만 mock 어댑터로 끝까지 돈다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from backend import availability, chat_replay, spend_gate, storage, workspace
from backend.main import RunManager, create_app
from backend.run_manager import RunRefused
from backend.runs_api import RunRequest

from _paths import REPO_ROOT
from _surface_helpers import client_for, make_surface_app, until_done
from _optional import needs, needs_seed_roster


# ── 고정물 ─────────────────────────────────────────────────────────────
@pytest.fixture
def started(tmp_path, monkeypatch):
    """registry 사본 · mock 인스턴스 · 시작 가로채기 — 러너에 넘어간 (구조, 질문, 모드, 인자)를 차례로 담는다(`test_chat_dials.py` 와 같은 꼴).
    자리는 바로 돌려준다(실행하지 않는다) - 슬롯 셈이 거절 뒤의 빈자리 검사를 흐리지 않게."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    seen: list[dict[str, Any]] = []

    def start(self, struct, query, mode, **kwargs):
        seen.append({"struct": struct, "query": query, "mode": mode, "kwargs": kwargs})
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    app = create_app()
    return SimpleNamespace(app=app, seen=seen, root=tmp_path, manager=app.state.manager)


async def _post(app, body: dict[str, Any]):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post("/api/runs", json={"query": "hello", **body})


def _node(world) -> dict[str, Any]:
    (node,) = world.seen[-1]["struct"]["graph"]["nodes"]
    return node


def _free(manager) -> bool:
    return manager._reserved == 0 and not manager._active_ws


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """작업 폴더 하나 - 진짜 git 을 띄우지 않는다. 확인 · 예약 키 · 열기(`_launch` 가 부르는 셋)를 가짜로 바꾸고 열기에 넘어간 `branch` 를 담는다."""
    path = tmp_path / "work"
    path.mkdir()
    opened: list[dict[str, Any]] = []

    def open_run_workspace(struct, ws_path, run_id, *, branch=True, resume=False):
        opened.append({"path": ws_path, "branch": branch, "resume": resume})
        return {"path": str(ws_path), "branch": f"nabla/run_{run_id}" if branch else None}

    monkeypatch.setattr(workspace, "check_run_workspace", lambda struct, arg: Path(arg) if arg else None)
    monkeypatch.setattr(workspace, "reservation_key", lambda ws_path: str(ws_path))
    monkeypatch.setattr(workspace, "open_run_workspace", open_run_workspace)
    return SimpleNamespace(path=path, opened=opened)


# ── 1. 꼴 ──────────────────────────────────────────────────────────────
@needs_seed_roster
async def test_an_agent_run_is_one_node_that_carries_only_what_was_asked(started):
    response = await _post(started.app, {"agent": {"id": "claude", "role_prompt": "Review the change.", "harness_mode": "isolated",
                                                   "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}, "effort": "high",
                                                   "network": False}})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["agent_id"] == "claude" and body["run_id"] == started.seen[-1]["kwargs"]["run_id"] and body["warnings"] == []
    node = _node(started)
    assert (node["id"], node["agent_ref"], node["role_prompt"]) == ("agent", "claude", "Review the change.")
    assert node["harness_mode"] == "isolated" and node["transport"] == "headless" and node["network"] is False
    assert node["model"] == {"id": "claude-code", "submodel": "claude-sonnet-5-5"} and node["effort"] == "high"
    assert "permission" not in node                       # 요청이 권한을 명시하지 않았다 - 노드에 적지 않는다(D111)
    assert started.seen[-1]["struct"]["graph"]["final_output"] == "agent"
    run = started.seen[-1]
    # 모드를 고르지 않은 노드 하나 run 은 직접 대화다(러너의 `chat` - 산출물 계약이 없다). 출처는 요청의 것이다(여기서는 없다)
    assert run["mode"] == "chat" and run["query"] == "hello"
    kwargs = run["kwargs"]
    assert kwargs["permission"] == "full" and kwargs["source"] is None and kwargs["network"] is None
    for private in ("origin", "chat_session_id", "replay_chars", "chat_permission", "session_tokens"):
        assert private not in kwargs, private


@needs_seed_roster
async def test_the_run_fields_stay_on_the_run_and_an_explicit_permission_is_written_on_the_node(started):
    response = await _post(started.app, {"agent": {"id": "claude"}, "permission": "research", "network": True, "source": "chat", "mode": "manual"})
    assert response.status_code == 200, response.text
    run = started.seen[-1]
    assert run["mode"] == "manual"                       # 고른 모드는 그대로다
    assert (run["kwargs"]["permission"], run["kwargs"]["network"], run["kwargs"]["source"]) == ("research", True, "chat")
    node = _node(started)
    assert node["permission"] == "research" and "network" not in node      # run 의 네트워크 선택은 run 의 칸이다 - 노드가 안 적은 노드에 러너가 얹는다
    plan = await _post(started.app, {"agent": {"id": "claude"}, "plan": True})
    assert plan.status_code == 200 and started.seen[-1]["kwargs"]["permission"] == "plan" and "permission" not in _node(started)


@needs("backend.mcp")
@pytest.mark.human_api
async def test_the_agents_mcp_selection_is_checked_and_lands_on_the_node(started):
    refused = await _post(started.app, {"agent": {"id": "claude", "mcp": ["no-such-server"]}})
    assert refused.status_code == 400 and "no-such-server" in refused.json()["detail"]
    assert started.seen == []
    async with AsyncClient(transport=ASGITransport(app=started.app), base_url="http://test") as client:
        made = await client.post("/api/mcp/servers", json={"id": "files", "name": "Files", "transport": "stdio",
                                                           "command": sys.executable, "args": ["x"]})
        assert made.status_code == 200, made.text
    ok = await _post(started.app, {"agent": {"id": "claude", "mcp": ["files", "files"]}})
    assert ok.status_code == 200, ok.text
    assert _node(started)["mcp"] == ["files"]                               # 순서 유지 · 중복 제거
    empty = await _post(started.app, {"agent": {"id": "claude", "mcp": []}})
    assert empty.status_code == 200 and "mcp" not in _node(started)         # 빈 배열은 아무것도 켜지 않는다


@needs_seed_roster
async def test_a_resume_token_continues_the_agents_own_session(started):
    response = await _post(started.app, {"agent": {"id": "claude", "resume_token": "sess-claude"}})
    assert response.status_code == 200, response.text
    assert started.seen[-1]["kwargs"]["session_tokens"] == {"agent": "sess-claude"}
    node = _node(started)
    assert (node["memory"], node["session_scope"]) == ("session", "node")
    # 측정된 형태(dynamic_workflow off)로 이어 가려면 그 세션도 그 형태로 열렸어야 한다 - 증명하지 못하는 열쇠는 버리고 새 세션이다
    dropped = await _post(started.app, {"agent": {"id": "claude", "resume_token": "sess-unknown", "dynamic_workflow": "off"}})
    assert dropped.status_code == 200, dropped.text
    assert "session_tokens" not in started.seen[-1]["kwargs"] and "memory" not in _node(started)


# ── 2. 검사 ────────────────────────────────────────────────────────────
async def test_an_unknown_agent_is_404_and_nothing_starts(started):
    response = await _post(started.app, {"agent": {"id": "nope"}})
    assert response.status_code == 404 and response.json()["detail"] == "Agent not found: nope"
    assert started.seen == [] and _free(started.manager)


@needs_seed_roster
async def test_an_effort_the_running_model_cannot_take_is_400(started):
    response = await _post(started.app, {"agent": {"id": "claude", "model": {"id": "claude-code", "submodel": "claude-haiku-4-5"},
                                                   "effort": "ultracode"}})
    assert response.status_code == 400
    assert response.json()["detail"] == "Model 'claude-code' does not support effort 'ultracode' (this model takes no reasoning effort)"
    assert started.seen == [] and _free(started.manager)
    # 공백뿐인 강도는 고르지 않은 것이다 - 상속 claude 는 카탈로그 기본 짝(Opus 5.5 · medium)으로 돈다
    blank = await _post(started.app, {"agent": {"id": "claude", "effort": "   "}})
    assert blank.status_code == 200, blank.text
    assert _node(started)["effort"] == "medium"


@needs_seed_roster
async def test_a_task_run_with_a_dynamic_workflow_choice_skips_the_effort_gate_as_before(started):
    """채팅 턴의 로스터 갈래와 같은 예외 - 위임 Task(출처가 있는 부름)가 동적 워크플로를 고른 실행 설정을 실으면 강도를 그 노드의 목록으로 재지 않는다
    (`task_cost.agent_request_kwargs` 가 싣는 꼴). 출처가 없는 부름은 같은 칸으로도 400 이다."""
    launchers = started.manager.launchers
    agent = {"id": "claude", "model": {"id": "claude-code", "submodel": "claude-haiku-4-5"}, "effort": "ultracode", "dynamic_workflow": "off"}
    with pytest.raises(HTTPException) as raised:
        await launchers.team_run(RunRequest(query="q", agent=agent))
    assert raised.value.status_code == 400
    out = await launchers.team_run(RunRequest(query="q", agent=agent), origin={"task_id": "task_1", "connection": "conn-1", "service": "other"})
    assert out["agent_id"] == "claude" and started.seen[-1]["kwargs"]["origin"]["task_id"] == "task_1"


@needs_seed_roster
async def test_a_strict_permission_is_rechecked_on_the_node_that_runs(started):
    refused = await _post(started.app, {"agent": {"id": "hermes", "strict_permission": True}, "permission": "plan"})
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"].startswith("Permission 'plan' can't run on this agent: ")
    assert started.seen == [] and _free(started.manager)
    ok = await _post(started.app, {"agent": {"id": "claude", "strict_permission": True}, "permission": "plan"})
    assert ok.status_code == 200, ok.text
    assert (started.seen[-1]["kwargs"]["permission"], started.seen[-1]["kwargs"]["chat_permission"]) == ("plan", "plan")
    assert _node(started)["permission"] == "plan"
    # 권한 없이 엄격한 run 은 에이전트의 자기 설정 칸이다 - 어떤 칸이든 걸 수 있어야 돌고 run 이 그 칸을 기록한다(재개가 다시 잰다)
    own = await _post(started.app, {"agent": {"id": "claude", "strict_permission": True}})
    assert own.status_code == 200, own.text
    assert started.seen[-1]["kwargs"]["chat_permission"] == "agent" and started.seen[-1]["kwargs"]["permission"] == "full"
    # 엄격하지 않은 run 은 종전처럼 시작하고 칸을 남기지 않는다(실제로 받은 수준은 run 기록이 적는다)
    loose = await _post(started.app, {"agent": {"id": "hermes"}, "permission": "plan"})
    assert loose.status_code == 200, loose.text
    assert "chat_permission" not in started.seen[-1]["kwargs"]
    not_bool = await _post(started.app, {"agent": {"id": "claude", "strict_permission": "yes"}, "permission": "plan"})
    assert not_bool.status_code == 422                                     # 엄격한 불린 - "yes" 를 참으로 읽지 않는다


@needs_seed_roster
async def test_preflight_blocks_a_model_this_computer_cannot_run(started, monkeypatch):
    from backend.executor.adapters import build_adapter

    started.app.state.adapter_factory = build_adapter          # 프리플라이트는 실제 어댑터 공장에서만 돈다(mock 은 건너뛴다)
    monkeypatch.setattr(availability, "unavailable_models_in", lambda struct, models: ["claude-code: sign in required"])
    response = await _post(started.app, {"agent": {"id": "claude"}})
    assert response.status_code == 400
    assert response.json()["detail"] == "Unavailable models in structure — blocked before run: claude-code: sign in required"
    assert started.seen == [] and _free(started.manager)


@needs_seed_roster
@pytest.mark.parametrize(("selected_signed_in", "disabled", "expected"), [
    (True, False, 200),
    (False, False, 400),
    (True, True, 400),
])
async def test_preflight_checks_the_selected_claude_account(started, monkeypatch, selected_signed_in, disabled, expected):
    from backend import harness_catalog, roster, usage
    from backend.accounts import identity, store
    from backend.executor.adapters import build_adapter

    source = roster.get_agent("claude")
    folder = started.root / "alternate-claude"
    folder.mkdir()
    account = {**source, "id": "alt-claude", "account": {
        "vendor": "claude", "label": "Alternate", "config_dir": str(folder),
        "credentials_ref": str(folder / ".credentials.json"),
    }}
    store.directory().mkdir(parents=True)
    store.path("alt-claude").write_text(json.dumps(account), encoding="utf-8")
    mid = source["engine"]["model_id"]
    path = storage.registry_dir() / "models.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    row = next(r for r in rows if r["id"] == mid)
    row.update(auth_file=str(started.root / "no-default-credentials"))
    if disabled:
        row.update(available=False, unavailable_reason="Review and enable")
    path.write_text(json.dumps(rows), encoding="utf-8")

    def official(vendor, exe, profile):
        signed_in = selected_signed_in if profile == folder else not selected_signed_in
        return subprocess.CompletedProcess([exe], 0 if signed_in else 1,
                                           json.dumps({"loggedIn": signed_in, "authMethod": "claude.ai", "email": "test@example.test"}), "")

    sealed = availability._check_cli
    monkeypatch.setattr(availability, "_check_cli", lambda entry, agent=None:
                        sealed.real(entry, agent) if entry.get("id") == mid else sealed(entry, agent))
    monkeypatch.setattr(usage, "_mock_sealed", lambda: False)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe")
    monkeypatch.setattr(identity, "_run_status", official)
    started.app.state.adapter_factory = build_adapter
    response = await _post(started.app, {"agent": {"id": "alt-claude"}})
    assert response.status_code == expected, response.text
    if expected == 200:
        assert _node(started)["agent_ref"] == "alt-claude"
    else:
        reason = "Review and enable" if disabled else "Auth required (not logged in)"
        assert reason in response.json()["detail"]
        assert started.seen == [] and _free(started.manager)


@needs_seed_roster
async def test_preflight_the_cost_door_and_the_start_read_the_catalog_once(started, monkeypatch):
    """실제 어댑터 공장에서도 모델 목록은 한 번만 읽는다 - 프리플라이트 · 비용 문 · 시작이 같은 목록을 본다(따로 읽으면 그 사이에 바뀐 카탈로그로 판정이 갈린다)."""
    from backend.executor.adapters import build_adapter

    started.app.state.adapter_factory = build_adapter
    monkeypatch.setattr(availability, "unavailable_models_in", lambda struct, models: [])
    reads: list[int] = []
    real = storage.list_models

    def counted():
        reads.append(1)
        return real()

    monkeypatch.setattr(storage, "list_models", counted)
    seen_models: list[Any] = []
    started.app.state.run_admission = lambda **kw: seen_models.append(kw["models"])
    response = await _post(started.app, {"agent": {"id": "claude"}})
    assert response.status_code == 200, response.text
    assert len(reads) == 1 and seen_models and seen_models[0] is started.seen[-1]["kwargs"]["models"]


@pytest.mark.parametrize("extra,detail", [
    ({"structure_id": "solo"}, "Send agent on its own, without structure, structure_id, model_id or swarm."),
    ({"structure": {"meta": {"id": "x"}}}, "Send agent on its own, without structure, structure_id, model_id or swarm."),
    ({"model_id": "claude-code"}, "Send agent on its own, without structure, structure_id, model_id or swarm."),
    ({"swarm": {}}, "Send agent on its own, without structure, structure_id, model_id or swarm."),
    ({"effort": "high"}, "Put model, effort, dynamic_workflow and mcp inside agent."),
    ({"submodel": "claude-sonnet-5-5"}, "Put model, effort, dynamic_workflow and mcp inside agent."),
    ({"dynamic_workflow": "on"}, "Put model, effort, dynamic_workflow and mcp inside agent."),
    ({"mcp": ["fs"]}, "Put model, effort, dynamic_workflow and mcp inside agent."),
    ({"attachments": ["uploads/a.png"]}, "An agent run can't carry attachments."),
])
async def test_fields_that_belong_to_another_kind_of_run_are_400(started, extra, detail):
    response = await _post(started.app, {"agent": {"id": "claude"}, **extra})
    assert response.status_code == 400 and response.json()["detail"] == detail, response.text
    assert started.seen == []


@pytest.mark.parametrize("stray", [{"permission": "plan"}, {"origin": {"task_id": "task_1"}}, {"session_id": "s-1"},
                                   {"question": "hi"}, {"run_branch": False}, {"approval": "all"}, {"cli_command": True}])
async def test_a_field_the_agent_does_not_take_is_422_not_dropped(started, stray):
    """`agent` 안의 모르는 칸은 버리지 않는다 - 권한을 `agent` 안에 넣은 요청이 조용히 run 의 기본(full)으로 돌거나, 채팅 턴만의 칸(Approve everything · `/` 명령)이
    아무 일도 하지 않은 채 받아들여지면 안 된다."""
    response = await _post(started.app, {"agent": {"id": "claude", **stray}})
    assert response.status_code == 422, response.text
    assert started.seen == []


# ── 3. 프로세스 안 키워드 ───────────────────────────────────────────────
@needs_seed_roster
async def test_in_process_keywords_cannot_come_from_the_request_body(started, folder):
    body = {"agent": {"id": "claude"}, "workspace": str(folder.path), "origin": {"task_id": "task_1", "connection": "conn-1"},
            "max_permission": "plan", "session_id": "s-body", "question": "hello", "run_branch": False,
            "chat_session_id": "s-body", "replay_chars": 3, "expected_version": "v1"}
    response = await _post(started.app, body)
    assert response.status_code == 200, response.text
    kwargs = started.seen[-1]["kwargs"]
    for private in ("origin", "chat_session_id", "replay_chars"):
        assert private not in kwargs, private
    assert folder.opened[-1]["branch"] is True                           # 본문의 `run_branch` 는 브랜치를 끄지 못한다
    assert "permission" not in _node(started)                           # 본문의 `max_permission` 은 노드에 상한을 채우지 못한다


@needs_seed_roster
async def test_in_process_keywords_shape_the_run(started, folder):
    launchers = started.manager.launchers
    history = chat_replay.HEADER + "\n사용자: hi\nAgent: hello there"
    query = history + chat_replay.QUESTION + "and now?"
    origin = {"task_id": "task_1", "connection": "conn-1", "service": "other"}
    out = await launchers.team_run(RunRequest(query=query, agent={"id": "claude"}, workspace=str(folder.path), permission="edits"),
                                    origin=origin, session_id="20261117-120000-ab12", question="and now?", run_branch=False,
                                    max_permission="edits")
    assert out["agent_id"] == "claude"
    kwargs = started.seen[-1]["kwargs"]
    assert kwargs["origin"] == origin and kwargs["chat_session_id"] == "20261117-120000-ab12"
    assert kwargs["replay_chars"] == len(history)
    assert folder.opened[-1]["branch"] is False                          # 사용자 저장소에 run 브랜치를 만들지 않는다
    assert _node(started)["permission"] == "edits"
    # 앞 대화 없이 보낸 질문은 글자 수가 없다 - 재개 열쇠를 실은 run 도 앞 대화를 싣지 않으므로 세지 않는다
    await launchers.team_run(RunRequest(query="plain", agent={"id": "claude"}), question="plain")
    assert "replay_chars" not in started.seen[-1]["kwargs"]
    await launchers.team_run(RunRequest(query=query, agent={"id": "claude", "resume_token": "sess-claude"}), question="and now?")
    assert "replay_chars" not in started.seen[-1]["kwargs"]
    with pytest.raises(HTTPException) as raised:
        await launchers.team_run(RunRequest(query="q", agent={"id": "claude"}), session_id="../outside")
    assert raised.value.status_code == 400 and raised.value.detail == "Invalid session id"


@needs_seed_roster
async def test_a_connections_permission_cap_holds_the_agent_node(started):
    """위임 Task 의 상한(`max_permission`) - 팀 run 과 같은 문(`tasks.check_team_nodes` · `cap_team_nodes`)이다. 상한을 넘는 명시는 403 이고 run 이 없다."""
    launchers = started.manager.launchers
    origin = {"task_id": "task_1", "connection": "conn-1", "service": "other"}
    # 명시한 권한은 그대로이고, 안 적은 노드에는 상한을 채운다(plan run 은 그래도 천장이다 - D119)
    await launchers.team_run(RunRequest(query="q", agent={"id": "claude"}, permission="plan"), origin=origin, max_permission="edits")
    assert _node(started)["permission"] == "plan" and started.seen[-1]["kwargs"]["permission"] == "plan"
    await launchers.team_run(RunRequest(query="q", agent={"id": "claude"}, plan=True), origin=origin, max_permission="edits")
    assert _node(started)["permission"] == "edits" and started.seen[-1]["kwargs"]["permission"] == "plan"
    count = len(started.seen)
    for wide in ("edits", "full"):
        with pytest.raises(HTTPException) as raised:
            await launchers.team_run(RunRequest(query="q", agent={"id": "claude"}, permission=wide), origin=origin, max_permission="plan")
        assert raised.value.status_code == 403, wide
    assert len(started.seen) == count and _free(started.manager)


async def test_team_only_guards_and_agent_only_keywords_do_not_cross(started):
    """팀 문서를 지키는 키워드(`expected_version` · `sealed`, D472 · D551)는 노드 하나 run 에 문서가 없어 받지 않고, 노드 하나 run 의 키워드는 팀 run 이 받지
    않는다 - 조용히 버려지는 키워드가 없다(프로세스 안의 잘못이라 시작 전에 크게 실패한다)."""
    launchers = started.manager.launchers
    with pytest.raises(ValueError):
        await launchers.team_run(RunRequest(query="q", agent={"id": "claude"}), expected_version="v1")
    with pytest.raises(ValueError):
        await launchers.team_run(RunRequest(query="q", model_id="claude-code"), session_id="20261117-120000-ab12")
    with pytest.raises(ValueError):
        await launchers.team_run(RunRequest(query="q", model_id="claude-code"), run_branch=False)
    assert started.seen == [] and _free(started.manager)


@needs_seed_roster
async def test_a_bot_chat_style_run_records_isolation_and_the_chat_source(tmp_path, monkeypatch):
    """봇 대화(D587)의 차례가 부를 꼴 그대로 끝까지 돈다(mock 어댑터) - run 기록에 격리 노드 · `source: chat` · 대화 id · 출처 · 고른 칸 · 앞 대화 글자 수가 남는다.
    옛 소비자(Runs · 재개 · 대화 예산 · 계정 범위)가 읽는 run 모양이 채팅 턴의 것과 같다."""
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    app = make_surface_app(tmp_path, monkeypatch, headless_default=True)
    sid = "20261117-120000-ab12"
    history = chat_replay.HEADER + "\n사용자: hi\nAgent: hello there"
    query = history + chat_replay.QUESTION + "and now?"
    origin = {"kind": "chat", "chat_id": sid, "connection": "conn-1", "service": "other", "via": "mcp"}
    req = RunRequest(query=query, agent={"id": "claude", "harness_mode": "isolated", "transport": "headless", "mcp": [], "strict_permission": True},
                     permission="plan", source="chat")
    out = await app.state.manager.launchers.team_run(req, origin=origin, session_id=sid, question="and now?", run_branch=False)
    async with client_for(app) as c:
        run = await until_done(c, out["run_id"], tries=1500)
    assert run["status"] == "completed", run
    assert (run["source"], run["mode"], run["chat_session_id"], run["origin"]) == ("chat", "chat", sid, origin)
    assert (run["permission"], run["chat_permission"], run["replay_chars"]) == ("plan", "plan", len(history))
    (node,) = run["structure"]["graph"]["nodes"]
    assert (node["agent_ref"], node["harness_mode"], node["transport"]) == ("claude", "isolated", "headless")
    assert run["node_executions"][0]["node"] == "agent"


# ── 4. 비용 문 ──────────────────────────────────────────────────────────
@needs_seed_roster
async def test_an_agent_run_passes_the_team_run_cost_door_and_is_not_a_new_entrance(started):
    """노드 하나 run 은 새 모델 호출 입구가 아니다 - 팀 run 의 문(`_launch` 의 `app.state.run_admission`)을 작업 공간 예약 앞에서 지나고, 입구 대장의
    `run.create` 줄이 그 자리를 덮는다. 문이 거절하면 run · 자리 · 브랜치가 남지 않는다."""
    manager = started.manager
    calls: list[dict[str, Any]] = []

    def door(**kw):
        calls.append(kw)
        return None

    started.app.state.run_admission = door
    ok = await _post(started.app, {"agent": {"id": "claude"}, "permission": "plan"})
    assert ok.status_code == 200, ok.text
    (check,) = calls
    assert check["phase"] == "check" and check["run_id"] == ok.json()["run_id"]
    assert (check["source"], check["permission"], check["origin"], check["chat_session_id"]) == (None, "plan", None, None)
    assert check["structure"]["graph"]["nodes"][0]["agent_ref"] == "claude" and check["mode"] == "chat"
    # 봇 대화 · 위임 Task 의 run 은 그 범위로 잰다 - 출처와 대화 id 가 문에 닿는다(대화 예산 · Task 의 승인)
    origin = {"task_id": "task_1", "connection": "conn-1", "service": "other"}
    await manager.launchers.team_run(RunRequest(query="q", agent={"id": "claude"}, source="chat"), origin=origin,
                                      session_id="20261117-120000-ab12")
    assert (calls[-1]["origin"], calls[-1]["chat_session_id"], calls[-1]["source"]) == (origin, "20261117-120000-ab12", "chat")
    count = len(started.seen)

    def refuse(**kw):
        raise RunRefused("This run needs a cost approval.", code="needs_cost_approval", status=202, payload={"approval_id": "spa_test"})

    started.app.state.run_admission = refuse
    refused = await _post(started.app, {"agent": {"id": "claude"}})
    assert refused.status_code == 202 and refused.json()["code"] == "needs_cost_approval" and refused.json()["approval_id"] == "spa_test"
    assert len(started.seen) == count and _free(manager)
    # 대장 - 팀 run 의 줄이 `_launch` 하나를 가리키고, 노드 하나 run 은 그 자리를 지난다(새 줄이 없다)
    assert spend_gate.ENTRANCES["run.create"].sites == (("backend/runs_api.py", "_launch"), ("backend/run_manager.py", "__init__"))
    assert spend_gate.ENTRANCES["run.create"].probe == ("app.state", "run_admission")
