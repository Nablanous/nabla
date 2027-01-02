"""서버 쪽 Task(hub02-task-core)의 경계 — 같은 요청의 run 둘, 검사 없는 run, 범위 밖 위임, 출처 혼동, 완료 오판을 막는다.

registry 사본 · tmp 데이터 뿌리 위에서 `/api/tasks*` · `/api/connections*` 를 부른다. run 시작은 `RunManager.start` 를 가로채
러너에 넘어간 (구조, 인자)만 담는다 — 모델 · CLI · TUI 는 하나도 뜨지 않는다. 작업 폴더는 tmp 의 진짜 git 레포다(실행 배관이
브랜치를 만든다). run 의 상태는 tmp `runs/` 에 쓴 run.json 과 메모리 핸들로 흉내 낸다.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.human_api
from httpx import ASGITransport, AsyncClient

from backend import runs_api, storage, tasks, textcut
from backend.main import RunManager, create_app
from backend.run_manager import RunHandle
from backend.tui import model as tui_model
from _git_template import copy_repo
from _paths import REPO_ROOT
from _structure_status import set_status
from _optional import needs_seed_roster
from _surface_helpers import copy_registry_tree

CONN = "claude-desktop"


def _busy_switch(monkeypatch):
    """시작 문(D568)이 읽는 부하를 켜고 끈다 — 켜면 이 PC 가 바빠 새 run 을 429 로 거절한다."""
    from backend import system_load

    state = {"busy": True}
    monkeypatch.setattr(system_load.sampler, "latest",
                        lambda max_age=system_load.FRESH_S: ({"state": "critical", "can_start": 0, "limited_by": ["memory"], "gpus": None, "memory": {"total_gb": 62.0, "available_gb": 2.1, "used_percent": 96.6}, "cpu": {"logical": 16, "used_percent": 30.0}}) if state["busy"] else None)
    return lambda on: state.__setitem__("busy", on)


@needs_seed_roster
async def test_tasks_start_immediately_and_audit_creation_and_start(hub, api):
    from backend import audit

    _connect()
    reply = await api.post("/api/tasks", json=_body(rid="audit-start"))
    assert reply.status_code == 200
    created = reply.json()
    assert created["status"] == "running" and len(hub.started) == 1
    assert created["approval"]["state"] == "auto" and created["approval"]["by"] == "connection"
    rows = audit.read(data_root=hub.root, limit=500)
    assert {r["kind"] for r in rows} >= {"connection_saved", "task_created", "task_auto_started", "task_started"}
    assert "task_approved" not in {r["kind"] for r in rows}
    started = next(r for r in rows if r["kind"] == "task_started")
    assert started["task_id"] == created["id"] and started["run_id"] == hub.started[0]["run_id"]


@needs_seed_roster
async def test_audit_redactor_failure_does_not_block_immediate_start(hub, api, monkeypatch):
    from backend import audit

    def fail(*args, **kwargs):
        raise ValueError("broken redactor")

    monkeypatch.setattr(audit, "audit_text", fail)
    _connect()
    created = (await api.post("/api/tasks", json=_body(rid="audit-failure"))).json()
    assert created["status"] == "running"
    assert len(hub.started) == 1


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """registry 사본 · tmp 뿌리 · mock · 시작 가로채기. 가로챈 시작은 예약을 돌려준다(그 run 이 곧 끝난 것처럼)."""
    copy_registry_tree(tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    started: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        started.append({"struct": struct, "query": query, "mode": mode, **kwargs})
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    return SimpleNamespace(root=tmp_path, started=started)


@pytest.fixture
async def api(hub):
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        client.app = app
        yield client


def _repo(path: Path) -> Path:
    copy_repo(path, files={"a.txt": "hi"}, message="init", author=("t", "t@t"), config=(("user.email", "t@t"), ("user.name", "t")))
    return path.resolve()


def _connect(conn_id=CONN, *, agents=("codex", "claude"), teams=(), roots=(), max_permission="edits",
             rules=(), service="claude"):
    return tasks.put_connection(conn_id, {
        "kind": "local", "service": service, "transport": "stdio",
        "allow": {"agents": list(agents), "teams": list(teams),
                  "workspace_roots": [r if isinstance(r, dict) else str(r) for r in roots],
                  "max_permission": max_permission},
        "auto_accept": [dict(r) for r in rules]})


def _body(rid="r-1", conn=CONN, **kw):
    body = {"connection": conn, "request_id": rid, "agent_id": "codex", "task": "Fix the failing test",
            "permission": "plan"}
    body.update(kw)
    return {k: v for k, v in body.items() if v is not None}


async def _legacy_request(api, *, json):
    """업데이트 전에 저장된 pending Task 를 심는다. 새 요청의 즉시 시작 경로와 옛 승인 API 를 따로 검증한다."""
    draft = tasks.parse_create(json)
    conn = tasks.get_connection(draft["connection"])
    task = tasks._new_task(conn, draft)
    task["workspace"] = tasks.resolve_workspace(conn, task.get("workspace_ref"))
    tasks.check_scope(conn, task)
    tasks.check_target(task)
    stored, _ = tasks._insert(task)
    return await api.get(f"/api/tasks/{stored['id']}")


def _write_run(root: Path, run_id: str, **doc) -> None:
    d = root / "runs" / "2026-10-10" / f"run_{run_id}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "run.json").write_text(json.dumps({"run_id": run_id, **doc}), encoding="utf-8")


def _task_files(root: Path) -> list[Path]:
    return sorted((root / "inbox" / "tasks").glob("task_*.json"))


# ── 멱등: 같은 연결 + request_id 는 한 Task · 한 run ───────────────────────────────────────
@needs_seed_roster
async def test_retries_restart_and_concurrency_make_one_task_and_one_run(hub, api, tmp_path):
    root = tmp_path / "work"
    repo = _repo(root / "sandbox" / "repo")
    _connect(roots=[root], rules=[{"permission": "plan", "agents": ["codex"], "workspace_roots": ["work/sandbox"]}])
    body = _body(workspace="work/sandbox/repo")
    first = (await api.post("/api/tasks", json=body)).json()
    assert first["status"] == "running" and first["approval"]["state"] == "auto" and first["approval"]["by"] == "connection"
    again = await api.post("/api/tasks", json=body)
    assert again.status_code == 200 and again.json()["id"] == first["id"]
    # 서버 재시작(새 앱 · 새 실행 관리자) 뒤의 재시도도 run 을 더 만들지 않는다
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as fresh:
        assert (await fresh.post("/api/tasks", json=body)).json()["id"] == first["id"]
    # 동시 재시도 — 다른 request_id 하나를 다섯이 같이 보낸다
    burst = _body(rid="r-burst", workspace="work/sandbox/repo")
    replies = await asyncio.gather(*(api.post("/api/tasks", json=burst) for _ in range(5)))
    assert {r.status_code for r in replies} == {200}
    assert len({r.json()["id"] for r in replies}) == 1
    assert len(hub.started) == 2                       # r-1 하나, r-burst 하나
    assert len(_task_files(hub.root)) == 2


@needs_seed_roster
async def test_request_ids_are_scoped_by_connection_and_bound_by_fingerprint(hub, api):
    _connect()
    _connect("chatgpt-web", service="chatgpt")
    a = (await api.post("/api/tasks", json=_body())).json()
    b = (await api.post("/api/tasks", json=_body(conn="chatgpt-web"))).json()
    assert a["id"] != b["id"] and a["id"] == tasks.task_id_for(CONN, "r-1")
    clash = await api.post("/api/tasks", json=_body(task="A different task"))
    assert clash.status_code == 409 and "request_id" in clash.json()["detail"]
    assert len(hub.started) == 2


# ── 즉시 시작 · 옛 pending 기록의 호환 경로 ─────────────────────────────────────────────
@needs_seed_roster
async def test_submission_starts_the_run_with_the_tasks_permission_folder_and_origin(hub, api, tmp_path):
    root = tmp_path / "work"
    repo = _repo(root / "repo")
    _connect(roots=[root])
    created = await api.post("/api/tasks", json=_body(
        permission="edits", workspace="work/repo",
        origin={"service": "chatgpt", "conversation_ref": "https://chatgpt.com/c/abc"}))
    task = created.json()
    assert created.status_code == 200 and task["status"] == "running" and task["approval"]["state"] == "auto"
    assert task["origin"] == {"service": "chatgpt", "conversation_ref": "https://chatgpt.com/c/abc", "claimed": True}
    done = task
    assert done["status"] == "running" and done["approval"]["state"] == "auto" and done["approval"]["by"] == "connection"
    assert done["approval"]["fingerprint"] == task["fingerprint"] == tasks.fingerprint_of(done)
    assert "proof" not in done["approval"]
    [run] = hub.started
    assert done["runs"] == [{"run_id": run["run_id"], "kind": "initial", "resumed": False,
                             "started_at": done["runs"][0]["started_at"]}]
    assert run["permission"] == "edits" and run["workspace"] == repo and run["source"] == "chat"
    assert run["struct"]["graph"]["nodes"][0]["permission"] == "edits"
    assert run["struct"]["graph"]["nodes"][0]["agent_ref"] == "codex"
    # run 의 출처는 연결의 service 다 — 모델이 주장한 origin.service(chatgpt)가 아니다
    assert run["origin"] == {"task_id": task["id"], "connection": CONN, "service": "claude"}
    assert run["query"] == "Fix the failing test"
    assert (await api.post(f"/api/tasks/{task['id']}/approve")).status_code == 409


@needs_seed_roster
async def test_an_agent_task_where_the_engine_is_not_set_up_runs_as_a_one_node_run(hub, api, monkeypatch):
    """D651 3단계 - 실행 자리는 요청 때 정한다(`runner`). 엔진이 구성되지 않은 설치(공개판 포함)의 에이전트 Task 는 Nabla 실행기의 노드 하나 run(`POST /api/runs` 의
    `agent` 칸)이다 - 엔진에 아무것도 묻지 않는다. Nabla 의 채팅 턴 문은 배관(`Launchers`)에서 걷혔다."""
    import dataclasses

    import httpx

    from backend import agent_status, chat_engine, roster, runs_api, task_threads
    from backend.accounts import store as accounts

    monkeypatch.setattr(chat_engine, "ENGINE_TRANSPORT", httpx.MockTransport(lambda request: pytest.fail("the engine was asked")))
    monkeypatch.setattr(agent_status, "installation", lambda doc, **kwargs: (True, None))
    monkeypatch.setattr(agent_status, "auth_status", lambda *args, **kwargs: agent_status.AuthEvidence(
        agent_status.AuthStatus("unknown", "none")))
    monkeypatch.setattr(accounts, "_probe_agent_identity", lambda doc, **kwargs: (
        frozenset({("email", f"{doc['id']}@example.test")}), True,
    ))
    codex_doc = roster.get_agent("codex")
    assert codex_doc is not None
    accounts.remember_verified_identity(codex_doc, frozenset({("email", "codex@example.test")}))
    assert {f.name for f in dataclasses.fields(runs_api.Launchers)} == {"team_run", "stop", "resume"}
    _connect()
    task = (await api.post("/api/tasks", json=_body(rid="one-node", permission="edits"))).json()
    assert task["runner"] == {"kind": "nabla", "reason": task_threads.NOT_SET_UP}
    assert task["status"] == "running" and "engine" not in task["runs"][0]
    [run] = hub.started
    assert run["struct"]["meta"]["id"] == "agent_codex" and run["mode"] == "chat" and run["source"] == "chat"
    assert run["origin"] == {"task_id": task["id"], "connection": CONN, "service": "claude"} and run["permission"] == "edits"
    # 팀 Task 는 늘 Nabla 의 실행기다 - 자리 칸이 없다
    assert task_threads.placement({"assignee": {"team_id": "review-crew"}, "permission": "plan"}) is None
    assert task_threads.runner_of({"assignee": {"team_id": "review-crew"}}) is None


@needs_seed_roster
async def test_two_approvals_at_once_start_one_run(hub, api):
    _connect()
    task = (await _legacy_request(api, json=_body())).json()
    replies = await asyncio.gather(*(api.post(f"/api/tasks/{task['id']}/approve") for _ in range(3)))
    assert sorted(r.status_code for r in replies) == [200, 409, 409]
    assert len(hub.started) == 1


@needs_seed_roster
async def test_rejected_and_withdrawn_tasks_never_run(hub, api):
    _connect()
    a = (await _legacy_request(api, json=_body(rid="a"))).json()
    rejected = await api.post(f"/api/tasks/{a['id']}/reject", json={"comment": "Not now"})
    assert rejected.json()["status"] == "rejected" and rejected.json()["approval"]["comment"] == "Not now"
    b = (await _legacy_request(api, json=_body(rid="b"))).json()
    stopped = (await api.post(f"/api/tasks/{b['id']}/stop")).json()
    assert stopped["action"] == "withdrawn" and stopped["task"]["status"] == "withdrawn"
    for tid in (a["id"], b["id"]):
        assert (await api.post(f"/api/tasks/{tid}/approve")).status_code == 409
        assert (await api.post(f"/api/tasks/{tid}/reject")).status_code == 409
        again = (await api.post(f"/api/tasks/{tid}/stop")).json()
        assert again["action"] == "none"
    assert hub.started == []


@needs_seed_roster
async def test_immediate_start_does_not_need_an_auto_accept_rule(hub, api, tmp_path):
    root = tmp_path / "work"
    inside = _repo(root / "sandbox" / "inside")
    outside = _repo(root / "other")
    _connect(roots=[root], teams=["team-alpha"],
             rules=[{"permission": "plan", "agents": ["codex"], "workspace_roots": ["work/sandbox"]}])
    cases = {
        "auto": _body(rid="auto", workspace="work/sandbox/inside"),
        "edits": _body(rid="edits", permission="edits", workspace="work/sandbox/inside"),
        "other-agent": _body(rid="other-agent", agent_id="claude", workspace="work/sandbox/inside"),
        "outside-rule": _body(rid="outside-rule", workspace="work/other"),
        "scratch": _body(rid="scratch"),
    }
    states = {}
    for name, body in cases.items():
        reply = await api.post("/api/tasks", json=body)
        assert reply.status_code == 200, (name, reply.text)
        states[name] = (reply.json()["status"], reply.json()["approval"]["state"])
    assert states == {name: ("running", "auto") for name in cases}
    assert len(hub.started) == len(cases)


@pytest.mark.parametrize("mode", ["all", "auto", "none"])
@needs_seed_roster
async def test_action_approval_mode_does_not_gate_task_submission(hub, api, tmp_path, mode):
    from backend import approval_policy

    root = tmp_path / "work"
    _repo(root / "sandbox" / "inside")
    rule = {"permission": "plan", "agents": ["codex"], "workspace_roots": ["work/sandbox"]}
    _connect(roots=[root], rules=[rule])
    approval_policy.save({**approval_policy.DEFAULT, "mode": mode}, {"at": 0, "session": "unit-test"})
    reply = await api.post("/api/tasks", json=_body(workspace="work/sandbox/inside"))
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "running"
    assert tasks.get_connection(CONN)["auto_accept"] == [rule]
    from backend import audit

    kinds = {r["kind"] for r in audit.read(data_root=hub.root)}
    assert "task_auto_started" in kinds and len(hub.started) == 1


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
@pytest.mark.parametrize("permission", ["plan", "edits"])
@needs_seed_roster
async def test_token_task_without_rules_starts_in_every_action_approval_mode(hub, api, mode, permission):
    from backend import api_auth, approval_policy

    _connect()
    approval_policy.save({**approval_policy.DEFAULT, "mode": mode}, {"at": 0, "session": "unit-test"})
    reply = await api.post("/api/tasks", json=_body(permission=permission), headers=api_auth.bearer_headers())
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "running" and reply.json()["approval"]["state"] == "auto"
    assert len(hub.started) == 1 and hub.started[0]["permission"] == permission
    assert tasks.get_connection(CONN)["auto_accept"] == []


@pytest.mark.parametrize("rules,allow", [
    ([{"permission": "edits", "agents": ["codex"], "workspace_roots": ["work"]}], {}),
    ([{"permission": "full", "agents": ["codex"], "workspace_roots": ["work"]}], {}),
    ([{"permission": "plan", "agents": ["kimi"], "workspace_roots": ["work"]}], {}),          # 허락 밖 에이전트
    ([{"permission": "plan", "agents": ["codex"], "workspace_roots": ["elsewhere"]}], {}),     # 없는 뿌리 이름
    ([{"permission": "plan", "agents": ["codex"], "workspace_roots": ["{root}"]}], {}),        # 이름이 아니라 경로
    ([{"permission": "plan", "agents": ["codex"], "workspace_roots": ["work/../elsewhere"]}], {}),
    ([{"permission": "plan", "agents": [], "workspace_roots": ["work"]}], {}),
    ([{"permission": "plan", "agents": ["codex"], "workspace_roots": []}], {}),
    ([], {"max_permission": "full"}),
    ([], {"agents": ["del"]}),
    ([], {"agents": ["delp"]}),
    ([], {"workspace_roots": ["relative/path"]}),
    ([], {"workspace_roots": ["\\\\server\\share"]}),
    ([], {"workspace_roots": [{"name": "Bad Name", "path": "{root}"}]}),
    ([], {"workspace_roots": ["{root}", {"name": "work", "path": "{elsewhere}"}]}),            # 이름이 겹친다
])
async def test_connection_rules_that_widen_scope_are_refused_on_save(hub, api, tmp_path, rules, allow):
    root, elsewhere = tmp_path / "work", tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()

    def fill(v):
        if isinstance(v, str):
            return v.format(root=root, elsewhere=elsewhere)
        if isinstance(v, dict):
            return {k: fill(x) for k, x in v.items()}
        return [fill(x) for x in v] if isinstance(v, list) else v

    body = {"allow": {"agents": ["codex"], "workspace_roots": [str(root)], "max_permission": "edits",
                      **{k: fill(v) for k, v in allow.items()}},
            "auto_accept": [fill(r) for r in rules]}
    reply = await api.put(f"/api/connections/{CONN}", json=body)
    assert reply.status_code == 400, reply.text
    assert str(root) not in reply.text and str(elsewhere) not in reply.text
    assert not (hub.root / "inbox" / "connections" / f"{CONN}.json").exists()


async def test_drive_roots_and_the_home_folder_are_not_workspace_roots(hub, api, tmp_path):
    for raw in (str(Path(tmp_path.anchor)), str(Path.home())):
        reply = await api.put(f"/api/connections/{CONN}", json={"allow": {"workspace_roots": [raw]}})
        assert reply.status_code == 400, raw


# ── 범위: full · Del · 허락 밖 · 뿌리 밖 · 철회 ─────────────────────────────────────────────
@needs_seed_roster
async def test_out_of_scope_delegations_are_refused_without_echoing_the_request(hub, api, tmp_path):
    root = tmp_path / "work"
    repo = _repo(root / "repo")
    secret_place = _repo(tmp_path / "private-place")
    plain = root / "plain"
    plain.mkdir()
    _connect(roots=[root])
    _connect("plan-only", max_permission="plan")
    _connect("revoked")
    tasks.revoke_connection("revoked")
    refusals = [
        (_body(rid="full", permission="full"), 403),
        (_body(rid="del", agent_id="del"), 403),
        (_body(rid="nabla", agent_id="nabla"), 403),
        (_body(rid="kimi", agent_id="kimi"), 403),                                    # 허락 밖
        (_body(rid="out", workspace="private-place"), 403),                           # 연결에 없는 뿌리 이름
        (_body(rid="abs", workspace=str(secret_place)), 400),                         # 절대 경로는 받지 않는다(별칭 꼴만)
        (_body(rid="dotdot", workspace="work/../private-place"), 400),                # 뿌리 밖으로 올라가기
        (_body(rid="edits", conn="plan-only", permission="edits"), 403),              # 상한 초과
        (_body(rid="rv", conn="revoked"), 403),
        (_body(rid="nope", conn="no-such-connection"), 404),
        (_body(rid="plain", workspace="work/plain"), 400),                            # 뿌리 안이지만 git 이 아니다
        (_body(rid="both", team_id="team-alpha"), 400),
        (_body(rid="bad-permission", permission="admin"), 400),
        (_body(rid="bad id with spaces"), 400),
        (_body(rid="long", task="x" * (tasks.TASK_CHARS + 1)), 400),
        (_body(rid="crit", completion_criteria=["ok"] * (tasks.CRITERIA_MAX + 1)), 400),
        ({**_body(rid="extra"), "secret_field": "classified-value"}, 400),
    ]
    for body, status in refusals:
        reply = await api.post("/api/tasks", json=body)
        assert reply.status_code == status, (body.get("request_id"), reply.text)
        text = reply.text
        assert str(secret_place) not in text and "private-place" not in text and "classified" not in text
        assert "secret_field" not in text and "xxxxxxxxxx" not in text
    assert hub.started == [] and _task_files(hub.root) == []
    # 허락된 에이전트가 로스터에 없으면 404(범위 검사 뒤)
    _connect("ghosts", agents=["ghost-agent"])
    assert (await api.post("/api/tasks", json=_body(rid="g", conn="ghosts", agent_id="ghost-agent"))).status_code == 404
    assert (await api.post("/api/tasks", json=_body(rid="ok", workspace="work/repo"))).status_code == 200


@needs_seed_roster
async def test_workspaces_are_named_roots_and_resolve_only_inside_them(hub, api, tmp_path):
    work = tmp_path / "Work Space"
    repo = _repo(work / "pkg" / "repo")
    other = tmp_path / "other"
    other.mkdir()
    named = _connect(roots=[{"name": "code", "path": str(work)}, str(other)])
    assert named["allow"]["workspace_roots"] == [{"name": "code", "path": str(work.resolve())},
                                                 {"name": "other", "path": str(other.resolve())}]
    task = (await api.post("/api/tasks", json=_body(workspace="code\\pkg\\repo/"))).json()   # 역슬래시 · 끝 슬래시도 받는다
    assert task["workspace_ref"] == "code/pkg/repo" and task["workspace"] == str(repo)
    for ref in ("code/../other", "code/./pkg", "code//pkg", "C:/x", "c:\\x", "//srv/share", "\\\\srv\\share",
                "/abs/path", "code/pkg\x00", "Code/pkg"):
        reply = await api.post("/api/tasks", json=_body(rid="esc", workspace=ref))
        assert reply.status_code == 400, (ref, reply.text)
        assert str(tmp_path) not in reply.text
    assert (await api.post("/api/tasks", json=_body(rid="nm", workspace="nope/repo"))).status_code == 403
    assert len(hub.started) == 1 and len(_task_files(hub.root)) == 1


async def test_a_link_out_of_a_root_is_refused(hub, api, tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    outside = _repo(tmp_path / "outside")
    link = root / "escape"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create a directory symlink")
    _connect(roots=[root])
    reply = await api.post("/api/tasks", json=_body(workspace="work/escape"))
    assert reply.status_code == 403 and str(outside) not in reply.text and hub.started == []


@needs_seed_roster
async def test_a_root_moved_after_the_request_blocks_approval(hub, api, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    _repo(first / "repo")
    _repo(second / "repo")
    _connect(roots=[{"name": "work", "path": str(first)}])
    task = (await _legacy_request(api, json=_body(workspace="work/repo"))).json()
    _connect(roots=[{"name": "work", "path": str(second)}])            # 같은 이름이 다른 폴더를 가리킨다
    reply = await api.post(f"/api/tasks/{task['id']}/approve")
    assert reply.status_code == 409 and "changed" in reply.json()["detail"] and hub.started == []


@needs_seed_roster
async def test_a_retry_after_the_folder_moved_returns_the_task_with_a_note(hub, api, tmp_path):
    """같은 요청의 재시도는 원래 Task 를 돌려준다 — 그 사이 별칭이 다른 폴더로 풀리게 됐으면 `note` 로만 알리고 기록은 그대로다."""
    first, second = tmp_path / "first", tmp_path / "second"
    repo = _repo(first / "repo")
    _repo(second / "repo")
    _connect(roots=[{"name": "work", "path": str(first)}])
    body = _body(workspace="work/repo")
    made = (await api.post("/api/tasks", json=body)).json()
    again = (await api.post("/api/tasks", json=body)).json()
    assert again["id"] == made["id"] and "note" not in made and "note" not in again
    _connect(roots=[{"name": "work", "path": str(second)}])            # 같은 이름이 다른 폴더를 가리킨다
    moved = await api.post("/api/tasks", json=body)
    assert moved.status_code == 200 and moved.json()["id"] == made["id"]
    assert moved.json()["note"] == tasks.WORKSPACE_MOVED_NOTE and str(tmp_path) not in moved.json()["note"]
    stored = tasks.read_task(made["id"])
    assert stored["workspace"] == str(repo) and "note" not in stored and len(hub.started) == 1
    _connect(roots=[{"name": "code", "path": str(first)}])              # 이름이 빠졌다 — 그것도 알린다
    assert (await api.post("/api/tasks", json=body)).json()["note"] == tasks.WORKSPACE_MOVED_NOTE


@pytest.mark.parametrize("ref", ["work/repo.", "work/repo ", "work/repo /", "work/repo. /x", "work/a./repo", "work/...",
                                 "work\\repo "])
async def test_folder_names_ending_in_a_dot_or_space_are_refused_on_every_os(hub, api, tmp_path, ref):
    """Windows 는 조각 끝의 점 · 공백을 버린다 — 한 폴더에 별칭이 여럿 생기지 않게 어느 OS 에서나 400 이다."""
    root = tmp_path / "work"
    _repo(root / "repo")
    _connect(roots=[root])
    reply = await api.post("/api/tasks", json=_body(workspace=ref))
    assert reply.status_code == 400 and "dot or a space" in reply.json()["detail"], reply.text
    assert hub.started == [] and _task_files(hub.root) == []
    assert tasks.parse_workspace_ref("work/Repo") == "work/Repo"      # 대소문자는 적은 대로 둔다


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
async def test_a_junction_out_of_a_root_is_refused(hub, api, tmp_path):
    """정션은 권한 없이 만들어진다(심볼릭 링크와 달리) — 뿌리 안의 정션으로 뿌리 밖 레포를 가리켜도 403."""
    import _winapi

    root = tmp_path / "work"
    root.mkdir()
    outside = _repo(tmp_path / "outside")
    link = root / "jx"
    _winapi.CreateJunction(str(outside), str(link))
    try:
        _connect(roots=[root])
        reply = await api.post("/api/tasks", json=_body(workspace="work/jx"))
        assert reply.status_code == 403, reply.text
        assert str(outside).lower() not in reply.text.lower() and hub.started == []
    finally:
        os.rmdir(link)                                   # 정션만 끊는다(비재귀) — 대상 폴더는 그대로
    assert (outside / "a.txt").is_file()


@needs_seed_roster
async def test_approval_rechecks_the_connection_and_its_current_scope(hub, api):
    _connect()
    a = (await _legacy_request(api, json=_body(rid="a"))).json()
    b = (await _legacy_request(api, json=_body(rid="b", agent_id="claude"))).json()
    _connect(agents=["codex"])                                     # claude 를 뺐다
    assert (await api.post(f"/api/tasks/{b['id']}/approve")).status_code == 403
    tasks.revoke_connection(CONN)
    assert (await api.post(f"/api/tasks/{a['id']}/approve")).status_code == 409
    assert hub.started == []


@needs_seed_roster
async def test_a_tampered_task_record_is_not_approved(hub, api):
    _connect()
    task = (await _legacy_request(api, json=_body())).json()
    path = hub.root / "inbox" / "tasks" / f"{task['id']}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["permission"] = "edits"                                    # 요청 뒤에 내용이 바뀌었다
    path.write_text(json.dumps(doc), encoding="utf-8")
    reply = await api.post(f"/api/tasks/{task['id']}/approve")
    assert reply.status_code == 409 and hub.started == []


@needs_seed_roster
async def test_a_connection_revoked_or_narrowed_during_the_checks_starts_nothing(hub, api, tmp_path, monkeypatch):
    root = tmp_path / "work"
    _repo(root / "repo")
    real = tasks.check_target
    for conn_id, status, action in [
        ("revoked", 409, lambda: tasks.revoke_connection("revoked")),
        ("narrowed", 403, lambda: _connect("narrowed", agents=["claude"], roots=[root])),
    ]:
        _connect(conn_id, roots=[root])
        def interrupt(task):
            real(task)
            action()
        monkeypatch.setattr(tasks, "check_target", interrupt)
        reply = await api.post("/api/tasks", json=_body(conn=conn_id, workspace="work/repo"))
        assert reply.status_code == status
        saved = tasks.read_task(tasks.task_id_for(conn_id, "r-1"))
        assert saved["runs"] == [] and saved["start_error"]["status"] == status
    assert hub.started == []


def test_a_late_refresh_does_not_overwrite_a_finished_task(hub):
    """조회 둘이 겹친다 — 도는 run 을 보고 계산한 낡은 값이 먼저 적힌 끝난 상태를 덮지 않는다."""
    _connect()
    task = tasks._new_task(tasks.get_connection(CONN), tasks.parse_create(_body()))
    tasks._insert(task)
    run_id = "abc123456789"
    tasks._patch(task["id"], lambda cur: cur.update(
        status="running", runs=[{"run_id": run_id, "kind": "initial", "resumed": False}]))
    stale = tasks.read_task(task["id"])                        # 첫 조회가 읽은 모습(running)
    _write_run(hub.root, run_id, status="completed", final_output="done")
    assert tasks.refresh_task(tasks.read_task(task["id"]), storage.get_run)["status"] == "completed"
    late = tasks.refresh_task(stale, lambda _rid: {"live": True, "waiting": False})   # 첫 조회가 늦게 적으려 한다
    assert late["status"] == "completed" and tasks.read_task(task["id"])["status"] == "completed"
    assert tasks.read_task(task["id"])["result"]["summary"] == "done"


@needs_seed_roster
async def test_a_refused_start_returns_an_error_and_keeps_a_record_without_a_run(hub, api, tmp_path, monkeypatch):
    from backend import audit

    root = tmp_path / "work"
    _repo(root / "repo")
    _connect(roots=[root])
    busy = _busy_switch(monkeypatch)                                                  # 이 PC 가 바쁘다 → 429(D568)
    busy(True)
    body = _body(workspace="work/repo")
    reply = await api.post("/api/tasks", json=body)
    assert reply.status_code == 429
    task = tasks.read_task(tasks.task_id_for(CONN, body["request_id"]))
    assert task["start_error"]["status"] == 429 and task["runs"] == [] and hub.started == []
    assert "task_start_refused" in {r["kind"] for r in audit.read(data_root=hub.root)}
    busy(False)
    replay = await api.post("/api/tasks", json=body)
    assert replay.status_code == 200 and replay.json()["runs"] == [] and hub.started == []
    from backend import api_auth

    stopped = await api.post(f"/api/tasks/{task['id']}/stop", headers=api_auth.bearer_headers())
    assert stopped.status_code == 200 and stopped.json()["action"] == "withdrawn"
    assert stopped.json()["task"]["status"] == "withdrawn" and stopped.json()["task"]["runs"] == []
    assert (await api.get("/api/tasks?status=requested&limit=1")).json()["total"] == 0
    assert hub.started == []
    ok = await api.post("/api/tasks", json={**body, "request_id": "retry-new"})
    assert ok.status_code == 200 and ok.json()["status"] == "running" and len(hub.started) == 1


# ── 상태는 run 을 따라간다 ───────────────────────────────────────────────────────────────
@needs_seed_roster
async def test_task_status_follows_the_run_and_keeps_failures(hub, api):
    _connect()
    task = (await api.post("/api/tasks", json=_body())).json()
    run_id = hub.started[-1]["run_id"]
    # 도는 중 — 메모리 핸들, 사람 게이트를 기다리면 waiting
    handle = RunHandle(run_id)
    handle.runner = SimpleNamespace(node_states={"agent": {"state": "waiting"}}, request_stop=lambda: None)
    api.app.state.manager.handles[run_id] = handle
    assert (await api.get(f"/api/tasks/{task['id']}")).json()["status"] == "waiting"
    handle.runner.node_states = {"agent": {"state": "running"}}
    assert (await api.get(f"/api/tasks/{task['id']}")).json()["status"] == "running"
    handle.done.set()
    _write_run(hub.root, run_id, status="aborted_budget", final_output="y" * (tasks.SUMMARY_CHARS + 5),
               mock_run=True, outcome={"verifier_verdict": "FAIL", "unresolved": [{"gap": "x"}, {"gap": "y"}],
                                       "truncated": [{"node": "a"}], "stopped_by_user": False},
               structure={"env": {"SECRET": "private-fixture"}})
    got = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert got["status"] == "failed" and got["result"]["run_status"] == "aborted_budget"
    # 공백 없는 긴 출력 — 끝의 미완 토큰은 `TAIL_MAX` 만큼만 뗀다(`textcut`)
    assert got["result"]["summary_truncated"] and len(got["result"]["summary"]) == tasks.SUMMARY_CHARS - textcut.TAIL_MAX
    assert got["result"]["outcome"] == {"verifier_verdict": "FAIL", "unresolved": 2, "truncated": True,
                                        "stopped_by_user": False}
    assert got["result"]["verification"] == "not_independently_verified" and got["result"]["mock_run"] is True
    assert "private-fixture" not in json.dumps(got)
    listed = (await api.get("/api/tasks", params={"status": "failed"})).json()
    assert [t["id"] for t in listed["tasks"]] == [task["id"]] and listed["total"] == 1


@pytest.mark.parametrize("run_status,task_status", [("completed", "completed"), ("failed", "failed"),
                                                    ("stopped", "stopped"), ("verification_failed", "failed")])
@needs_seed_roster
async def test_finished_runs_map_to_task_status(hub, api, run_status, task_status):
    _connect()
    task = (await api.post("/api/tasks", json=_body())).json()
    _write_run(hub.root, hub.started[-1]["run_id"], status=run_status, final_output="done")
    got = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert got["status"] == task_status and got["result"]["summary"] == "done"


@needs_seed_roster
async def test_a_deleted_run_leaves_the_last_known_status(hub, api):
    _connect()
    task = (await api.post("/api/tasks", json=_body())).json()
    got = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert got["status"] == "running" and got["result"]["run_missing"] is True


# ── 후속: 끝난 부모에만, 다시 승인, 재개 열쇠 또는 본문 합성 ─────────────────────────────────
def _codex_node(**over):
    return {"structure": {"graph": {"nodes": [{"id": "agent", "agent_ref": "codex", "model": {"id": "codex"},
                                               "harness_mode": "inherit", **over}]}}}


@needs_seed_roster
async def test_follow_up_starts_immediately_after_a_finished_parent(hub, api):
    _connect()
    _connect("chatgpt-web", service="chatgpt")
    parent = (await api.post("/api/tasks", json=_body())).json()
    early = await api.post(f"/api/tasks/{parent['id']}/follow-up",
                           json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"})
    assert early.status_code == 409                               # 아직 실행 중
    parent_run = hub.started[-1]["run_id"]
    _write_run(hub.root, parent_run, status="completed", final_output="Patched the parser", query="Fix the failing test",
               node_executions=[{"node": "agent", "session_token": "tok-1"}], **_codex_node())
    other = await api.post(f"/api/tasks/{parent['id']}/follow-up",
                           json={"connection": "chatgpt-web", "request_id": "f-1", "message": "x"})
    assert other.status_code == 404
    child = (await api.post(f"/api/tasks/{parent['id']}/follow-up",
                            json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"})).json()
    assert child["status"] == "running" and child["parent_task"] == parent["id"] and len(hub.started) == 2
    assert child["assignee"] == parent["assignee"] and child["permission"] == parent["permission"]
    repeat = (await api.post(f"/api/tasks/{parent['id']}/follow-up",
                             json={"connection": CONN, "request_id": "f-1", "message": "Also add a test"})).json()
    assert repeat["id"] == child["id"]
    approved = child
    assert len(hub.started) == 2
    run = hub.started[-1]
    # codex 는 세션을 지원하고 모델 · 하네스 모드가 그대로다 — 부모 run 의 열쇠로 잇는다
    assert run["session_tokens"] == {"agent": "tok-1"} and approved["runs"][0]["resumed"] is True
    assert approved["runs"][0]["kind"] == "follow_up" and run["query"].endswith("Also add a test")
    assert "Patched the parser" not in run["query"]
    assert run["struct"]["graph"]["nodes"][0]["memory"] == "session"
    assert run["origin"]["task_id"] == child["id"]


@pytest.mark.parametrize("parent_run", [
    {"node_executions": [{"node": "agent"}], **_codex_node()},                                 # 열쇠 없음
    {"node_executions": [{"session_token": "tok-1"}], **_codex_node(model={"id": "other-model"})},  # 모델이 바뀌었다
    {"node_executions": [{"session_token": "tok-1"}], **_codex_node(harness_mode="isolated")},
])
@needs_seed_roster
async def test_follow_up_without_a_usable_session_carries_the_previous_result(hub, api, parent_run):
    _connect()
    parent = (await api.post("/api/tasks", json=_body())).json()
    _write_run(hub.root, hub.started[-1]["run_id"], status="failed", final_output="Half done",
               query="Fix the failing test", **parent_run)
    child = (await api.post(f"/api/tasks/{parent['id']}/follow-up",
                            json={"connection": CONN, "request_id": "f-2", "message": "Finish it"})).json()
    approved = child
    run = hub.started[-1]
    assert run.get("session_tokens") is None and approved["runs"][0]["resumed"] is False
    assert "Fix the failing test" in run["query"] and "Half done" in run["query"] and "failed" in run["query"]
    assert run["query"].rstrip().endswith("Finish it")


@needs_seed_roster
async def test_follow_up_of_a_rejected_task_is_refused(hub, api):
    _connect()
    task = (await _legacy_request(api, json=_body())).json()
    await api.post(f"/api/tasks/{task['id']}/reject")
    reply = await api.post(f"/api/tasks/{task['id']}/follow-up",
                           json={"connection": CONN, "request_id": "f", "message": "again"})
    assert reply.status_code == 409


def test_the_session_token_rule_matches_the_chat_and_the_tui():
    samples = [None, {}, {"node_executions": []}, {"node_executions": [{"session_token": ""}]},
               {"node_executions": [{"session_token": "a"}, {"session_token": "b"}]},
               {"node_executions": [{"session_token": "a"}, {}]}, {"node_executions": "x"}]
    for sample in samples:
        assert tasks.session_token_of(sample) == tui_model.resume_token_from(sample or {}), sample


# ── 정지 ────────────────────────────────────────────────────────────────────────────────
@needs_seed_roster
async def test_stop_on_a_running_task_uses_the_run_stop(hub, api):
    _connect()
    task = (await api.post("/api/tasks", json=_body())).json()
    run_id = hub.started[-1]["run_id"]
    stops: list[str] = []
    handle = RunHandle(run_id)
    handle.runner = SimpleNamespace(node_states={}, request_stop=lambda: stops.append(run_id))
    api.app.state.manager.handles[run_id] = handle
    out = (await api.post(f"/api/tasks/{task['id']}/stop")).json()
    assert out["action"] == "stop_requested" and stops == [run_id]
    handle.done.set()
    _write_run(hub.root, run_id, status="stopped", final_output="")
    assert (await api.get(f"/api/tasks/{task['id']}")).json()["status"] == "stopped"
    assert (await api.post(f"/api/tasks/{task['id']}/stop")).json()["action"] == "none"


# ── 팀 위임은 `/api/runs` 배관을 지난다 ─────────────────────────────────────────────────
@needs_seed_roster
async def test_a_team_task_runs_through_the_team_pipeline(hub, api, tmp_path):
    from backend import roster

    team = runs_api._agent_solo_structure("codex", roster.get_agent("codex"))
    team["meta"].update(id="team-alpha", name="Team Alpha")
    storage.save_structure(team)
    root = tmp_path / "work"
    repo = _repo(root / "repo")
    # 팀도 연결 범위·권한 검사 뒤 즉시 시작한다.
    _connect(agents=["codex"], teams=["team-alpha"], roots=[root],
             rules=[{"permission": "plan", "agents": ["codex"], "workspace_roots": ["work"]}])
    task = (await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-alpha", workspace="work/repo"))).json()
    assert task["status"] == "running" and task["assignee"] == {"team_id": "team-alpha", "squad_id": "team-alpha"} and len(hub.started) == 1
    assert (await api.post("/api/tasks", json=_body(rid="other-team", agent_id=None, team_id="team-beta"))).status_code == 403
    [run] = hub.started
    assert run["mode"] == "manual" and run["permission"] == "plan" and run.get("source") is None
    assert run["struct"]["meta"]["id"] == "team-alpha" and run["workspace"] == repo
    assert run["origin"] == {"task_id": task["id"], "connection": CONN, "service": "claude"}


def _save_team(team_id: str, *, full: bool = False, nested: str | None = None) -> dict:
    from backend import roster

    team = runs_api._agent_solo_structure("codex", roster.get_agent("codex"))
    team["meta"].update(id=team_id, name=team_id)
    if full:
        team["graph"]["nodes"][0]["permission"] = "full"
    if nested:
        intro = copy.deepcopy(team["graph"]["nodes"][0])
        intro["id"] = "intro"
        team["graph"] = {"nodes": [intro, {"id": "T", "kind": "org", "org_ref": nested}],
                         "edges": [{"from": "intro", "to": "T", "transfer": {"mode": "relay", "payload": "full"}}],
                         "parallel_groups": [], "final_output": "T"}
    storage.save_structure(team)
    return team


@needs_seed_roster
async def test_a_team_with_a_full_node_is_refused_at_creation_and_at_approval(hub, api):
    """노드가 명시한 권한은 run 의 권한을 이긴다(D108) — full 노드가 있는 팀은 edits Task 로도 full 로 돈다. 위임의 문에서 막는다."""
    _save_team("team-full", full=True)
    _save_team("team-wrap", nested="team-full")                    # 중첩 팀 안의 full 노드도 평탄화하면 보인다
    _save_team("team-alpha")
    _connect(teams=["team-full", "team-wrap", "team-alpha"])
    for rid, team_id in (("f1", "team-full"), ("f2", "team-wrap")):
        reply = await api.post("/api/tasks", json=_body(rid=rid, agent_id=None, team_id=team_id, permission="edits"))
        assert reply.status_code == 403 and "full is never available" in reply.json()["detail"], reply.text
    task = (await _legacy_request(api, json=_body(agent_id=None, team_id="team-alpha", permission="edits"))).json()
    assert task["status"] == "requested"
    _save_team("team-alpha", full=True)                            # 요청 뒤에 팀이 바뀌었다
    reply = await api.post(f"/api/tasks/{task['id']}/approve")
    assert reply.status_code == 403 and "full" in reply.json()["detail"]
    assert hub.started == [] and len(_task_files(hub.root)) == 1


@needs_seed_roster
async def test_a_team_that_gains_a_full_node_during_the_git_check_does_not_start(hub, api, tmp_path, monkeypatch):
    root = tmp_path / "work"
    _repo(root / "repo")
    _save_team("team-ok")
    _connect(teams=["team-ok"], roots=[root])
    real = tasks.check_target
    def swap_after_the_checks(task):
        real(task)
        _save_team("team-ok", full=True)
    monkeypatch.setattr(tasks, "check_target", swap_after_the_checks)
    reply = await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-ok", workspace="work/repo", permission="edits"))
    assert reply.status_code == 403 and hub.started == []
    saved = tasks.read_task(tasks.task_id_for(CONN, "r-1"))
    assert saved["runs"] == [] and saved["start_error"]["status"] == 403


@needs_seed_roster
async def test_follow_ups_start_immediately_without_an_auto_accept_rule(hub, api, tmp_path):
    root = tmp_path / "work"
    repo = _repo(root / "repo")
    _connect(roots=[root], rules=[{"permission": "plan", "agents": ["codex"], "workspace_roots": ["work"]}])
    parent = (await api.post("/api/tasks", json=_body(workspace="work/repo"))).json()
    assert parent["approval"]["state"] == "auto"                  # 규칙이 맞는 첫 Task 는 자동이다
    _write_run(hub.root, hub.started[-1]["run_id"], status="completed", final_output="ok", query="q")
    child = (await api.post(f"/api/tasks/{parent['id']}/follow-up",
                            json={"connection": CONN, "request_id": "f-auto", "message": "more"})).json()
    assert child["status"] == "running" and child["approval"]["state"] == "auto" and len(hub.started) == 2


@needs_seed_roster
async def test_a_task_without_a_permission_is_a_plan_task_that_fits_a_default_connection(hub, api):
    tasks.put_connection(CONN, {"allow": {"agents": ["codex"]}})    # 상한 기본은 plan
    body = _body()
    body.pop("permission")
    reply = await api.post("/api/tasks", json=body)
    assert reply.status_code == 200 and reply.json()["status"] == "running" and reply.json()["permission"] == "plan"


@needs_seed_roster
async def test_auto_accept_is_only_for_agents_that_enforce_permissions(hub, api, tmp_path):
    """옛 자동 수락 규칙의 검증은 유지한다. Task 시작은 규칙과 분리되며 집행 여부는 상세에 표시한다."""
    root = tmp_path / "work"
    _repo(root / "repo")
    for agent in ("kimi", "ghost-agent"):                       # 집행하지 않는 에이전트 · 로스터에 없는 에이전트
        reply = await api.put(f"/api/connections/{CONN}", json={
            "allow": {"agents": ["codex", agent], "workspace_roots": [str(root)], "max_permission": "edits"},
            "auto_accept": [{"permission": "plan", "agents": [agent], "workspace_roots": ["work"]}]})
        assert reply.status_code == 400 and "enforced" in reply.json()["detail"], reply.text
    _connect(agents=["codex"], roots=[root], rules=[{"permission": "plan", "agents": ["codex"], "workspace_roots": ["work"]}])
    roster_file = hub.root / "registry" / "roster" / "codex.json"
    doc = json.loads(roster_file.read_text(encoding="utf-8"))
    doc["capabilities"]["permission"] = "unenforced"            # 규칙을 저장한 뒤 로스터가 바뀌었다
    roster_file.write_text(json.dumps(doc), encoding="utf-8")
    task = (await api.post("/api/tasks", json=_body(workspace="work/repo"))).json()
    assert task["status"] == "running" and task["approval"]["state"] == "auto" and len(hub.started) == 1


@needs_seed_roster
async def test_auto_accept_also_needs_the_agents_adapter_to_enforce_plan(hub, api, tmp_path, monkeypatch):
    """로스터는 enforced 인데 도는 어댑터가 plan 을 스스로 걸지 못하면(partial — agy 는 늘 권한 우회 플래그를 붙인다) 자동 수락에
    쓰지 않는다. 판정 때도 어댑터의 plan 단을 다시 본다. `list_agents` 의 표시(로스터)는 그대로다."""
    from backend import roster
    from backend.executor.adapters.codex_cli import CodexCLIAdapter

    root = tmp_path / "work"
    _repo(root / "repo")
    assert roster.permission_enforced(roster.get_agent("agy"))            # 로스터만 보면 맞는 에이전트다
    reply = await api.put(f"/api/connections/{CONN}", json={
        "allow": {"agents": ["codex", "agy"], "workspace_roots": [str(root)], "max_permission": "edits"},
        "auto_accept": [{"permission": "plan", "agents": ["agy"], "workspace_roots": ["work"]}]})
    assert reply.status_code == 400, reply.text
    assert reply.json()["detail"] == "Auto-accept needs agents whose permissions are enforced (see Agents)"
    _connect(agents=["codex"], roots=[root], rules=[{"permission": "plan", "agents": ["codex"], "workspace_roots": ["work"]}])
    # 규칙을 저장한 뒤 그 에이전트의 어댑터가 plan 을 스스로 걸지 못하게 됐다 — 권한 집행 표시는 유지하고 즉시 시작한다
    monkeypatch.setattr(CodexCLIAdapter, "permission_levels", {**CodexCLIAdapter.permission_levels, "plan": "partial"})
    task = (await api.post("/api/tasks", json=_body(workspace="work/repo"))).json()
    assert task["status"] == "running" and task["approval"]["state"] == "auto" and len(hub.started) == 1
    assert roster.permission_enforced(roster.get_agent("codex"))          # 로스터의 선언은 그대로다


def _save_pair_team(team_id: str, partner: str = "kimi", marks: dict[str, str] | None = None) -> None:
    """codex 노드(`draft`) → `partner` 노드(`review`, 기본 kimi) 두 칸짜리 팀. 기본은 둘 다 권한을 명시하지 않고, `marks` 가 노드 id 별로
    명시할 권한을 적는다."""
    from backend import roster

    first = runs_api._agent_solo_structure("codex", roster.get_agent("codex"))["graph"]["nodes"][0]
    second = runs_api._agent_solo_structure(partner, roster.get_agent(partner))["graph"]["nodes"][0]
    first["id"], second["id"] = "draft", "review"
    for node in (first, second):
        if node["id"] in (marks or {}):
            node["permission"] = marks[node["id"]]
    team = runs_api._agent_solo_structure("codex", roster.get_agent("codex"))
    team["meta"].update(id=team_id, name=team_id)
    team["graph"] = {"nodes": [first, second], "parallel_groups": [], "final_output": "review",
                     "edges": [{"from": "draft", "to": "review", "transfer": {"mode": "relay", "payload": "full"}}]}
    storage.save_structure(team)


@needs_seed_roster
async def test_task_detail_shows_where_the_permission_is_only_asked_for(hub, api):
    _save_pair_team("team-pair")
    _connect(agents=["codex", "kimi"], teams=["team-pair"])
    made = {}
    for rid, extra in (("a", {}), ("k", {"agent_id": "kimi"}),
                       ("tp", {"agent_id": None, "team_id": "team-pair"}),
                       ("te", {"agent_id": None, "team_id": "team-pair", "permission": "edits"})):
        reply = await api.post("/api/tasks", json=_body(rid=rid, **extra))
        assert reply.status_code == 200, reply.text
        made[rid] = reply.json()["id"]
    detail = {rid: (await api.get(f"/api/tasks/{tid}")).json() for rid, tid in made.items()}
    assert detail["a"]["permission_enforced"] is True and "permission_note" not in detail["a"]
    assert detail["k"]["permission_enforced"] is False and "prompt" in detail["k"]["permission_note"]
    # 다노드 plan — 명시 없는 노드는 시작할 때 연결의 상한으로 채워져(`cap_team_nodes`) 러너가 네이티브 plan 을 건다(codex 는 걸린다).
    # kimi 는 벤더 장치로 권한을 집행하지 않는 에이전트라 채운 뒤에도 표시에 남는다
    assert detail["tp"]["unenforced_nodes"] == ["kimi"] and "prompt" in detail["tp"]["permission_note"]
    assert detail["te"]["unenforced_nodes"] == ["kimi"]
    assert "permission_enforced" not in tasks.read_task(made["a"])            # 표시일 뿐 저장하지 않는다


# ── 사람이 허락한 팀(allow.teams)의 권한 상한 — 안 적은 노드는 시작할 때 연결의 상한으로 채우고, 상한을 넘게 명시한 노드는 거절한다 ──────────
def _team_nodes_of(started: dict) -> dict[str, str | None]:
    """가로챈 시작이 러너에 넘긴 구조의 노드별 권한(노드 id → 권한)."""
    return {n["id"]: n.get("permission") for n in started["struct"]["graph"]["nodes"]}


def _raw_nodes(root: Path, team_id: str) -> list[dict]:
    """디스크에 저장된 팀 파일의 노드 그대로 — 시작이 팀 파일을 쓰지 않는지 본다."""
    return json.loads((root / "structures" / f"{team_id}.json").read_text(encoding="utf-8"))["graph"]["nodes"]


@needs_seed_roster
async def test_a_blank_team_runs_with_the_connections_cap_and_its_file_is_never_written(hub, api):
    """plan 상한 연결이 맡긴 다노드 팀 — 권한을 안 적은 노드는 다노드 plan run 에서 상속 `edits` 를 받던 자리다(`permissions.native`)."""
    from backend import permissions

    _save_pair_team("team-blank", partner="claude")
    team_file = hub.root / "structures" / "team-blank.json"
    before = team_file.read_bytes()
    _connect(teams=["team-blank"], max_permission="plan")
    reply = await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-blank"))
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "running" and len(hub.started) == 1
    [started] = hub.started
    assert _team_nodes_of(started) == {"draft": "plan", "review": "plan"}
    # 러너가 어댑터에 넘길 권한도 plan 이다 — 채우지 않았다면 상속 노드가 edits 를 받는다
    assert {permissions.native(n, "plan", single_model=False) for n in started["struct"]["graph"]["nodes"]} == {"plan"}
    assert team_file.read_bytes() == before                                       # 팀 파일은 그대로다
    assert all("permission" not in n for n in _raw_nodes(hub.root, "team-blank"))


@pytest.mark.parametrize("task_permission", ["plan", "edits"])
@needs_seed_roster
async def test_an_edits_capped_connection_fills_edits_and_each_task_runs_the_nodes_at_its_own_permission(hub, api, task_permission):
    from backend import permissions

    _save_pair_team("team-blank", partner="claude")
    _connect(teams=["team-blank"], max_permission="edits")
    reply = await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-blank", permission=task_permission))
    assert reply.status_code == 200, reply.text
    [started] = hub.started
    assert _team_nodes_of(started) == {"draft": "edits", "review": "edits"}       # 채우는 값은 연결의 상한이다 — full 은 없다
    # 명시한 노드는 plan run 에서 네이티브 plan(D119), edits run 에서 edits 로 돈다 — 어느 쪽도 Task 권한을 넘지 않는다
    assert {permissions.native(n, task_permission, single_model=False) for n in started["struct"]["graph"]["nodes"]} == {task_permission}


@needs_seed_roster
async def test_a_node_marked_above_the_cap_is_refused_and_explicit_values_are_never_lowered(hub, api):
    _save_pair_team("team-marked", partner="claude", marks={"draft": "edits"})
    _save_pair_team("team-plan", partner="claude", marks={"draft": "plan"})
    _connect(teams=["team-marked", "team-plan"], max_permission="plan")
    refused = await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-marked"))
    detail = refused.json()["detail"]
    assert refused.status_code == 403 and "Node 'draft'" in detail, refused.text
    assert "more than this connection allows (plan)" in detail and "Ask a person" in detail
    assert hub.started == [] and _task_files(hub.root) == []
    _connect(teams=["team-marked", "team-plan"], max_permission="edits")           # 사람이 상한을 edits 로 올렸다
    ok = await api.post("/api/tasks", json=_body(rid="r-2", agent_id=None, team_id="team-marked"))
    assert ok.status_code == 200, ok.text
    assert _team_nodes_of(hub.started[0]) == {"draft": "edits", "review": "edits"}   # 적은 값은 그대로, 빈 칸은 상한
    lowered = await api.post("/api/tasks", json=_body(rid="r-3", agent_id=None, team_id="team-plan", permission="edits"))
    assert lowered.status_code == 200, lowered.text
    assert _team_nodes_of(hub.started[1]) == {"draft": "plan", "review": "edits"}    # 명시한 plan 을 상한으로 올리지 않는다


@needs_seed_roster
async def test_a_team_that_gains_a_node_above_the_cap_during_the_git_check_does_not_start(hub, api, tmp_path, monkeypatch):
    root = tmp_path / "work"
    _repo(root / "repo")
    _save_pair_team("team-ok", partner="claude")
    _connect(teams=["team-ok"], roots=[root], max_permission="plan")
    real = tasks.check_target

    def swap_after_the_checks(task):
        real(task)
        _save_pair_team("team-ok", partner="claude", marks={"review": "edits"})     # 위임 검사 뒤에 팀이 바뀌었다

    monkeypatch.setattr(tasks, "check_target", swap_after_the_checks)
    reply = await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-ok", workspace="work/repo"))
    assert reply.status_code == 403 and "more than this connection allows (plan)" in reply.json()["detail"], reply.text
    saved = tasks.read_task(tasks.task_id_for(CONN, "r-1"))
    assert saved["runs"] == [] and saved["start_error"]["status"] == 403 and hub.started == []


@pytest.mark.parametrize("marks,permission,detail", [
    ({}, "plan", None),                                                  # 새 상한(plan)이 시작에 실린다
    ({"review": "edits"}, "plan", "more than this connection allows (plan)"),     # 새 상한을 넘는 명시
    ({}, "edits", "This connection allows plan permission only. Ask the owner to allow edits for this connection in Nabla (Settings › Agent access)"),        # 새 상한을 넘는 Task 권한
], ids=["blank-nodes-get-the-new-cap", "marked-node-above-the-new-cap", "task-above-the-new-cap"])
@needs_seed_roster
async def test_a_cap_lowered_during_the_git_check_applies_to_the_run(hub, api, tmp_path, monkeypatch, marks, permission, detail):
    root = tmp_path / "work"
    _repo(root / "repo")
    _save_pair_team("team-ok", partner="claude", marks=marks)
    _connect(teams=["team-ok"], roots=[root], max_permission="edits")
    real = tasks.check_target

    def lower_after_the_checks(task):
        real(task)
        _connect(teams=["team-ok"], roots=[root], max_permission="plan")           # 같은 에이전트 · 팀 · 뿌리에 상한만 좁혔다

    monkeypatch.setattr(tasks, "check_target", lower_after_the_checks)
    reply = await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-ok", workspace="work/repo", permission=permission))
    if detail is None:
        assert reply.status_code == 200, reply.text
        assert _team_nodes_of(hub.started[0]) == {"draft": "plan", "review": "plan"}  # 시작 직전에 다시 읽은 연결의 상한이다
        return
    assert reply.status_code == 403 and detail in reply.json()["detail"], reply.text
    saved = tasks.read_task(tasks.task_id_for(CONN, "r-1"))
    assert saved["runs"] == [] and saved["start_error"]["status"] == 403 and hub.started == []


@needs_seed_roster
async def test_a_team_edited_after_the_last_recheck_is_refused_by_the_run_entry(hub, api, monkeypatch):
    """`recheck_connection` 과 `start_run` 이 팀 파일을 따로 읽는다 — 그 틈에 상한을 넘게 고쳐도 run 을 띄우는 쪽이 다시 잰다."""
    _save_pair_team("team-ok", partner="claude")
    _connect(teams=["team-ok"], max_permission="plan")
    real = tasks.recheck_connection

    def edit_after_the_recheck(task):
        conn = real(task)
        _save_pair_team("team-ok", partner="claude", marks={"review": "edits"})
        return conn

    monkeypatch.setattr(tasks, "recheck_connection", edit_after_the_recheck)
    reply = await api.post("/api/tasks", json=_body(agent_id=None, team_id="team-ok"))
    assert reply.status_code == 403 and "more than this connection allows (plan)" in reply.json()["detail"], reply.text
    saved = tasks.read_task(tasks.task_id_for(CONN, "r-1"))
    assert saved["runs"] == [] and saved["start_error"]["status"] == 403 and hub.started == []


@needs_seed_roster
async def test_approving_a_pending_team_task_caps_the_run_at_the_connections_current_limit(hub, api):
    """옛 승인 대기 Task 를 사람이 승인해도(`_approve_locked`) 시작에는 승인 직전에 다시 읽은 연결의 상한이 실린다."""
    _save_pair_team("team-blank", partner="claude")
    _connect(teams=["team-blank"], max_permission="edits")
    task = (await _legacy_request(api, json=_body(agent_id=None, team_id="team-blank"))).json()
    assert task["status"] == "requested" and hub.started == []
    _connect(teams=["team-blank"], max_permission="plan")                          # 기다리는 동안 사람이 상한을 좁혔다
    approved = await api.post(f"/api/tasks/{task['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "running" and approved.json()["approval"]["by"] == "human"
    assert _team_nodes_of(hub.started[0]) == {"draft": "plan", "review": "plan"}


@needs_seed_roster
async def test_a_person_running_an_allowed_team_directly_gets_no_cap(hub, api):
    """상한은 연결이 맡긴 Task 만 받는다 — 사람이 `POST /api/runs` 로 돌리는 팀은 예전 그대로다."""
    _save_pair_team("team-blank", partner="claude")
    _connect(teams=["team-blank"], max_permission="plan")
    reply = await api.post("/api/runs", json={"query": "q", "structure_id": "team-blank", "permission": "plan"})
    assert reply.status_code == 200, reply.text
    [started] = hub.started
    assert all("permission" not in n for n in started["struct"]["graph"]["nodes"])


def test_cap_team_nodes_fills_only_blank_agent_nodes_in_place():
    nodes = [{"id": "a", "kind": "agent"}, {"id": "b"}, {"id": "c", "permission": None}, {"id": "d", "permission": "plan"},
             {"id": "e", "permission": "edits"}, {"id": "f", "kind": "function"}, {"id": "g", "kind": "human"},
             {"id": "h", "kind": "org"}]
    out = tasks.cap_team_nodes(nodes, "edits")
    assert out is nodes                                                     # 같은 목록을 제자리에서 고친다
    assert [n.get("permission") for n in nodes] == ["edits", "edits", "edits", "plan", "edits", None, None, None]
    assert all("permission" not in n for n in nodes[5:])                    # 에이전트를 안 부르는 노드는 건드리지 않는다
    assert [n["permission"] for n in tasks.cap_team_nodes([{"id": "x"}, {"id": "y", "permission": "full"}], "plan")] == ["plan", "full"]


def test_check_team_nodes_refuses_full_and_anything_above_the_cap_without_touching_the_nodes():
    nodes = [{"id": "a"}, {"id": "gate", "kind": "human", "permission": "edits"}, {"id": "b", "permission": "plan"}]
    before = copy.deepcopy(nodes)
    tasks.check_team_nodes(nodes)                                           # 상한이 없으면 full 만 본다
    tasks.check_team_nodes(nodes, "plan")                                   # 사람 노드는 에이전트를 안 부른다 — 건너뛴다
    full = [{"id": "x", "permission": "full"}]
    for cap in (None, "plan", "edits"):
        with pytest.raises(tasks.Forbidden, match="full is never available"):
            tasks.check_team_nodes(full, cap)
    with pytest.raises(tasks.Forbidden) as caught:
        tasks.check_team_nodes([{"id": "ok", "permission": "plan"}, {"id": "e\x1b1", "permission": "edits"}], "plan")
    assert str(caught.value) == ("Node 'e1' in this team asks for edits permission, more than this connection allows (plan). "
                                 "Ask a person to lower that node's permission in Nabla, or to allow edits for this connection")
    tasks.check_team_nodes([{"id": "e1", "permission": "edits"}, {"id": "p", "permission": "plan"}], "edits")
    assert nodes == before


@needs_seed_roster
def test_the_runners_own_function_proves_that_filling_the_cap_closes_the_gap(hub, monkeypatch):
    from backend import team_drafts

    _save_pair_team("team-blank", partner="claude")
    _save_pair_team("team-marked", partner="claude", marks={"review": "edits"})
    nodes = tasks._team_nodes("team-blank")
    assert team_drafts.adapter_permission_over("plan", nodes) is not None    # 채우기 전 — 명시 없는 노드가 다노드 plan run 에서 edits 를 받는다
    assert team_drafts.adapter_permission_over("plan", tasks.cap_team_nodes(nodes, "plan")) is None
    assert team_drafts.adapter_permission_over("edits", tasks.cap_team_nodes(tasks._team_nodes("team-blank"), "edits")) is None
    tasks._check_team("team-blank", "plan")                                  # 채운 뒤라 지난다
    tasks._check_team("team-blank", "edits")
    tasks._check_team("team-marked", "edits")
    with pytest.raises(tasks.Forbidden, match=r"Node 'review' in this team asks for edits .*\(plan\)"):
        tasks._check_team("team-marked", "plan")
    # 채운 뒤에도 러너가 상한보다 넓은 권한을 넘기면 방어선이 거절한다 — 노드 id 만 되비춘다
    monkeypatch.setattr(team_drafts, "adapter_permission_over", lambda cap, nodes: ("re\x1bview", "full"))
    with pytest.raises(tasks.Forbidden) as caught:
        tasks._check_team("team-blank", "plan")
    assert str(caught.value) == "Node 'review' in this team would run with full permission, more than this connection allows (plan)"


# ── 연결 라우트 · 목록 ──────────────────────────────────────────────────────────────────
@needs_seed_roster
async def test_connection_routes_create_update_and_revoke(hub, api, tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    made = await api.put(f"/api/connections/{CONN}", json={"service": "claude", "allow": {
        "agents": ["codex"], "workspace_roots": [str(root)], "max_permission": "edits"}})
    assert made.status_code == 200, made.text
    doc = made.json()
    assert doc["kind"] == "local" and doc["transport"] == "stdio"
    assert doc["can"] == {
        "delegate": True, "report": False, "memory_read": True, "memory_write": True,
        "hermes_import": False, "library": False, "orchestrate": False, "team_drafts": False, "squad_drafts": False,
        "research_scan": False, "terminal": False, "browser": False, "events": False,
        "apps_request": False, "chat_operate": False, "messages": False, "dev_loop": False,
        "routines": False, "chat_engine": False, "handoffs": False, "agents": False, "threads": False,
    }
    assert doc["allow"]["workspace_roots"] == [{"name": "work", "path": str(root.resolve())}] and doc["revoked_at"] is None
    # GET 으로 받은 문서를 그대로 고쳐 다시 보낼 수 있다 — 만든 시각은 남는다
    listed = (await api.get("/api/connections")).json()["connections"]
    assert [c["id"] for c in listed] == [CONN]
    updated = await api.put(f"/api/connections/{CONN}", json={**listed[0], "auto_accept": [
        {"permission": "plan", "agents": ["codex"], "workspace_roots": ["work"]}]})
    assert updated.status_code == 200 and updated.json()["created_at"] == doc["created_at"]
    assert (await api.put(f"/api/connections/{CONN}", json={"id": "other"})).status_code == 400
    revoked = await api.post(f"/api/connections/{CONN}/revoke")
    assert revoked.status_code == 200 and revoked.json()["revoked_at"]
    assert (await api.post(f"/api/connections/{CONN}/revoke")).json()["revoked_at"] == revoked.json()["revoked_at"]
    assert (await api.put(f"/api/connections/{CONN}", json={})).status_code == 409
    assert (await api.post("/api/connections/nobody/revoke")).status_code == 404
    assert (await api.put("/api/connections/Bad_ID", json={})).status_code == 400
    assert (await api.put(f"/api/connections/{CONN}x", json={"secret": "classified-value"})).status_code == 400


@needs_seed_roster
async def test_non_object_bodies_are_refused_without_echoing_them(hub, api):
    _connect()
    task = (await _legacy_request(api, json=_body())).json()
    cases = [("POST", "/api/tasks", "x" * 3000), ("POST", "/api/tasks", ["x" * 30] * 100),
             ("PUT", f"/api/connections/{CONN}", ["x" * 30] * 100),
             ("POST", f"/api/tasks/{task['id']}/approve", "x" * 3000),
             ("POST", f"/api/tasks/{task['id']}/reject", 12345),
             ("POST", f"/api/tasks/{task['id']}/follow-up", "x" * 3000)]
    for method, path, body in cases:
        reply = await api.request(method, path, content=json.dumps(body), headers={"content-type": "application/json"})
        assert reply.status_code == 400, (method, path, reply.text)
        assert "xxxxxxxxxx" not in reply.text and "12345" not in reply.text and len(reply.text) < 400
    assert hub.started == [] and tasks.read_task(task["id"])["status"] == "requested"


@needs_seed_roster
async def test_reads_and_stops_given_a_connection_only_reach_that_connections_tasks(hub, api):
    _connect()
    _connect("other")
    task = (await _legacy_request(api, json=_body())).json()
    unknown = await api.get(f"/api/tasks/{tasks.task_id_for(CONN, 'never')}")
    for reply in (await api.get(f"/api/tasks/{task['id']}", params={"connection": "other"}),
                  await api.post(f"/api/tasks/{task['id']}/stop", params={"connection": "other"})):
        assert reply.status_code == 404 and reply.json() == unknown.json()     # 있다는 것도 드러내지 않는다
    assert tasks.read_task(task["id"])["status"] == "requested"
    assert (await api.get(f"/api/tasks/{task['id']}", params={"connection": CONN})).status_code == 200
    assert (await api.get(f"/api/tasks/{task['id']}")).status_code == 200      # 화면은 연결 없이 읽는다
    own = (await api.post(f"/api/tasks/{task['id']}/stop", params={"connection": CONN})).json()
    assert own["action"] == "withdrawn"


@pytest.mark.parametrize("conn_id", ["con", "nul", "aux", "prn", "com1", "com9", "lpt1", "lpt9", "NUL", "Con"])
async def test_windows_device_names_are_not_connection_ids(hub, api, conn_id):
    reply = await api.put(f"/api/connections/{conn_id}", json={"allow": {"agents": ["codex"]}})
    assert reply.status_code == 400
    assert not tasks.valid_connection_id(conn_id)
    assert not list((hub.root / "inbox" / "connections").glob("*")) if (hub.root / "inbox" / "connections").exists() else True


@needs_seed_roster
async def test_task_list_filters_by_connection_and_status(hub, api):
    _connect()
    _connect("chatgpt-web", service="chatgpt")
    a = (await _legacy_request(api, json=_body(rid="a"))).json()
    b = (await _legacy_request(api, json=_body(rid="b", conn="chatgpt-web"))).json()
    await api.post(f"/api/tasks/{b['id']}/reject")
    mine = (await api.get("/api/tasks", params={"connection": CONN})).json()
    assert [t["id"] for t in mine["tasks"]] == [a["id"]]
    waiting = (await api.get("/api/tasks", params={"status": "requested,rejected"})).json()
    assert {t["id"] for t in waiting["tasks"]} == {a["id"], b["id"]} and waiting["total"] == 2
    assert (await api.get("/api/tasks", params={"status": "nonsense"})).status_code == 400
    assert (await api.get("/api/tasks", params={"connection": "Bad ID"})).status_code == 400
    assert (await api.get("/api/tasks/task_not-an-id")).status_code == 404
    assert (await api.get(f"/api/tasks/{tasks.task_id_for(CONN, 'never')}")).status_code == 404


# ── OR5: 계획을 실행까지 잇기 (`plan_id` · 고정 실행 설정 · 팬아웃 갈래 재개 · 멱등 재생, O8) ────
def _mock_or5_availability(monkeypatch):
    from backend import availability

    monkeypatch.setattr(
        availability,
        "cached_entry_status",
        lambda entry, agent, **kw: {
            "available": agent.get("enabled") is not False and agent.get("surface") != "pty",
            "reason": "Connected",
            "installed": True,
            "signed_in": "yes",
        },
    )
    monkeypatch.setattr(
        availability,
        "cached_available",
        lambda entry, agent, **kw: (
            agent.get("enabled") is not False and agent.get("surface") != "pty",
            "Connected",
        ),
    )


@needs_seed_roster
async def test_or5_single_max_and_workflow_plans_freeze_execution_and_pinned_pty_claude_runs_headless_with_fanout_off(
    hub, api, monkeypatch, tmp_path
):
    from backend import assignment, roster
    from backend.executor.adapters import claude_cli
    from backend.executor.adapters.cli_common import ProcResult

    _mock_or5_availability(monkeypatch)
    _connect(agents=("claude", "codex"))

    # 로스터의 기본 claude 는 상속 데스크톱 에이전트라 기본 전송로가 pty 다
    claude_doc = roster.get_agent("claude")
    assert roster.default_transport(claude_doc) == "pty"

    # claude 를 coding 에 low 강도로 고정(pin)해 single 은 low, max 는 최고 강도로 갈리게 한다
    assignment.save_policy(
        {"pinned": {"coding": {"agent_id": "claude", "effort": "low"}}},
        proof="test",
    )
    route = assignment.recommend_route(task_kind="coding", fanout=4, audience="agent", connection=CONN)
    rid = route["route_id"]
    single_plan = route["modes"]["single"]
    max_plan = route["modes"]["max"]
    wf_plan = route["modes"]["workflow"]

    assert single_plan["feasible"] is True and single_plan["effort"] == "low"
    assert max_plan["feasible"] is True and max_plan["effort"] != "low"
    assert wf_plan["feasible"] is True and wf_plan["dynamic_workflow"] == "on"

    # 1. single 계획 제출 → headless + dynamic_workflow: "off" + effort: "low" 가 굳어 러너에 전달되고,
    #    ClaudeCLIAdapter 호출 시 --disallowedTools Agent,Workflow 와 CLAUDE_CODE_DISABLE_WORKFLOWS=1 이 실린다
    r_single = await api.post(
        "/api/tasks",
        json={"connection": CONN, "request_id": "or5-single", "plan_id": f"{rid}.single", "task": "Single task"},
    )
    assert r_single.status_code == 200, r_single.text
    t_single = r_single.json()
    assert t_single["execution"]["transport"] == "headless"
    assert t_single["execution"]["dynamic_workflow"] == "off"
    assert t_single["execution"]["effort"] == "low"
    node_single = hub.started[-1]["struct"]["graph"]["nodes"][0]
    assert node_single["transport"] == "headless"
    assert node_single["dynamic_workflow"] == "off"
    assert node_single["effort"] == "low"

    captured_cli: list[tuple[list[str], dict[str, str]]] = []

    async def fake_run_cli(args, *, cwd, env, **kw):
        captured_cli.append((list(args), dict(env)))
        return ProcResult(returncode=0, stdout=json.dumps({"type": "result", "result": "ok"}), stderr="", duration=0.1)

    monkeypatch.setattr(claude_cli, "run_cli", fake_run_cli)
    model_entry = next(m for m in storage.list_models() if m["id"] == "claude-code")
    adapter = claude_cli.ClaudeCLIAdapter(model_entry)
    ws_dir = tmp_path / "claude-ws"
    ws_dir.mkdir(exist_ok=True)
    await adapter.call("hello", node_single, ws_dir, permission="plan")
    assert len(captured_cli) == 1
    cli_args, cli_env = captured_cli[0]
    assert "--disallowedTools" in cli_args
    disallowed_idx = cli_args.index("--disallowedTools")
    assert cli_args[disallowed_idx + 1] == "Agent,Workflow"
    assert cli_env.get("CLAUDE_CODE_DISABLE_WORKFLOWS") == "1"

    # 2. max 계획 제출 → 최고 강도 + dynamic_workflow: "off"
    r_max = await api.post(
        "/api/tasks",
        json={"connection": CONN, "request_id": "or5-max", "plan_id": f"{rid}.max", "task": "Max task"},
    )
    assert r_max.status_code == 200, r_max.text
    t_max = r_max.json()
    assert t_max["execution"]["effort"] == max_plan["effort"]
    assert t_max["execution"]["dynamic_workflow"] == "off"
    node_max = hub.started[-1]["struct"]["graph"]["nodes"][0]
    assert node_max["effort"] == max_plan["effort"]
    assert node_max["dynamic_workflow"] == "off"

    # 3. workflow 계획 제출 → dynamic_workflow: "on" + fanout_limits 가 굳어 러너와 어댑터에 전달된다
    r_wf = await api.post(
        "/api/tasks",
        json={"connection": CONN, "request_id": "or5-wf", "plan_id": f"{rid}.workflow", "task": "Workflow task"},
    )
    assert r_wf.status_code == 200, r_wf.text
    t_wf = r_wf.json()
    assert t_wf["execution"]["dynamic_workflow"] == "on"
    assert t_wf["execution"]["fanout_limits"] == {"max_concurrent": 4, "max_depth": 1}
    node_wf = hub.started[-1]["struct"]["graph"]["nodes"][0]
    assert node_wf["dynamic_workflow"] == "on"
    assert node_wf["fanout_limits"] == {"max_concurrent": 4, "max_depth": 1}


@needs_seed_roster
async def test_or5_rejects_ordinary_plans_for_acp_and_external_cli_without_fanout_off(hub, api, monkeypatch):
    from backend import assignment, roster

    _mock_or5_availability(monkeypatch)
    # hermes 는 external CLI 어댑터(fanout_controls 없음), acp-test 는 ACP 어댑터(fanout_controls 없음)
    acp_entry = {
        "id": "acp-test",
        "name": "ACP Test Agent",
        "provider": "test",
        "interface": "cli",
        "adapter": "acp",
        "command": "kimi",
        "cli_model": "acp-v1",
        "submodels": ["acp-v1"],
        "acp": {
            "args": ["acp"],
            "permission_levels": {"full": "enforced", "edits": "enforced", "plan": "enforced"},
        },
    }
    models = storage.list_models()
    models.append(acp_entry)
    (storage.registry_dir() / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")
    roster.save_agent(roster.from_model_entry(acp_entry))

    _connect(agents=("hermes", "acp-test"))
    for aid in ("hermes", "acp-test"):
        route = assignment.recommend_route(task_kind="coding", agent_id=aid, audience="agent", connection=CONN)
        rid = route["route_id"]
        assert route["modes"]["single"]["feasible"] is False
        assert route["modes"]["single"]["reason"] == "capability_missing"
        assert route["modes"]["single"]["missing"] == "fanout_off"

        reply = await api.post(
            "/api/tasks",
            json={"connection": CONN, "request_id": f"req-{aid}", "plan_id": f"{rid}.single", "task": "Run"},
        )
        assert reply.status_code == 409
        assert "route_stale" in reply.json()["detail"]
    assert hub.started == []


@needs_seed_roster
async def test_or5_follow_up_resumes_only_matching_fanout_class_while_planless_followup_is_unchanged(
    hub, api, monkeypatch
):
    from backend import assignment

    _mock_or5_availability(monkeypatch)
    _connect(agents=("codex", "claude"))

    route = assignment.recommend_route(task_kind="coding", audience="agent", connection=CONN)
    rid = route["route_id"]

    # 1. 끄는 계획(single, dynamic_workflow="off"): 부모 마지막 실행의 fanout 이 "on" 이면 세션을 잇지 않는다
    t_off = (
        await api.post(
            "/api/tasks",
            json={"connection": CONN, "request_id": "fu-off-1", "plan_id": f"{rid}.single", "task": "Parent off"},
        )
    ).json()
    run_off_1 = hub.started[-1]["run_id"]
    struct_off_1 = hub.started[-1]["struct"]
    _write_run(
        hub.root,
        run_off_1,
        status="completed",
        final_output="done-1",
        structure=struct_off_1,
        node_executions=[{"node": "agent", "session_token": "tok-fanout-on", "fanout": "on"}],
    )
    assert tasks.resume_token_for(tasks.read_task(t_off["id"]), storage.get_run(run_off_1)) is None
    r_fu1 = await api.post(
        f"/api/tasks/{t_off['id']}/follow-up",
        json={"connection": CONN, "request_id": "fu-off-2", "message": "Continue off"},
    )
    assert r_fu1.status_code == 200
    assert hub.started[-1].get("session_tokens") is None
    assert hub.started[-1]["struct"]["graph"]["nodes"][0]["dynamic_workflow"] == "off"

    # 반면 부모 마지막 실행의 fanout 이 "off" 이면 세션을 그대로 잇는다
    run_off_2 = hub.started[-1]["run_id"]
    struct_off_2 = hub.started[-1]["struct"]
    _write_run(
        hub.root,
        run_off_2,
        status="completed",
        final_output="done-2",
        structure=struct_off_2,
        node_executions=[{"node": "agent", "session_token": "tok-fanout-off", "fanout": "off"}],
    )
    assert tasks.resume_token_for(tasks.read_task(r_fu1.json()["id"]), storage.get_run(run_off_2)) == "tok-fanout-off"
    r_fu2 = await api.post(
        f"/api/tasks/{r_fu1.json()['id']}/follow-up",
        json={"connection": CONN, "request_id": "fu-off-3", "message": "Continue off resumed"},
    )
    assert r_fu2.status_code == 200
    assert hub.started[-1].get("session_tokens") == {"agent": "tok-fanout-off"}

    # 2. workflow 계획(dynamic_workflow="on"): 부모 마지막 실행의 fanout 이 "off" 이면 세션을 잇지 않고, "on" 이면 잇는다
    t_wf = (
        await api.post(
            "/api/tasks",
            json={"connection": CONN, "request_id": "fu-wf-1", "plan_id": f"{rid}.workflow", "task": "Parent wf"},
        )
    ).json()
    run_wf_1 = hub.started[-1]["run_id"]
    struct_wf_1 = hub.started[-1]["struct"]
    _write_run(
        hub.root,
        run_wf_1,
        status="completed",
        final_output="wf-done-1",
        structure=struct_wf_1,
        node_executions=[{"node": "agent", "session_token": "tok-wf-off", "fanout": "off"}],
    )
    assert tasks.resume_token_for(tasks.read_task(t_wf["id"]), storage.get_run(run_wf_1)) is None
    r_wf_fu1 = await api.post(
        f"/api/tasks/{t_wf['id']}/follow-up",
        json={"connection": CONN, "request_id": "fu-wf-2", "message": "Continue wf"},
    )
    assert r_wf_fu1.status_code == 200
    assert hub.started[-1].get("session_tokens") is None
    assert hub.started[-1]["struct"]["graph"]["nodes"][0]["dynamic_workflow"] == "on"

    run_wf_2 = hub.started[-1]["run_id"]
    struct_wf_2 = hub.started[-1]["struct"]
    _write_run(
        hub.root,
        run_wf_2,
        status="completed",
        final_output="wf-done-2",
        structure=struct_wf_2,
        node_executions=[{"node": "agent", "session_token": "tok-wf-on", "fanout": "on"}],
    )
    assert tasks.resume_token_for(tasks.read_task(r_wf_fu1.json()["id"]), storage.get_run(run_wf_2)) == "tok-wf-on"

    # 3. 계획 없는(plan-less) 일반 Task 의 후속은 부모의 fanout 값과 무관하게 지금처럼 세션을 이어 간다
    t_plain = (
        await api.post(
            "/api/tasks",
            json={"connection": CONN, "request_id": "fu-plain-1", "agent_id": "codex", "task": "Plain task"},
        )
    ).json()
    run_plain = hub.started[-1]["run_id"]
    _write_run(
        hub.root,
        run_plain,
        status="completed",
        final_output="plain-done",
        node_executions=[{"node": "agent", "session_token": "tok-plain", "fanout": "on"}],
        **_codex_node(),
    )
    assert tasks.resume_token_for(tasks.read_task(t_plain["id"]), storage.get_run(run_plain)) == "tok-plain"


@needs_seed_roster
async def test_or5_plan_replay_survives_expiry_cache_deletion_and_policy_change_and_rejects_different_plan(
    hub, api, monkeypatch
):
    from backend import assignment

    _mock_or5_availability(monkeypatch)
    _connect(agents=("codex", "claude"))

    route = assignment.recommend_route(task_kind="coding", audience="agent", connection=CONN)
    rid = route["route_id"]
    single_plan_id = f"{rid}.single"
    max_plan_id = f"{rid}.max"

    first = await api.post(
        "/api/tasks",
        json={"connection": CONN, "request_id": "replay-plan-1", "plan_id": single_plan_id, "task": "Build"},
    )
    assert first.status_code == 200
    first_id = first.json()["id"]
    assert len(hub.started) == 1

    # 같은 request_id + 다른 plan_id 는 409 로 거절된다
    conflict = await api.post(
        "/api/tasks",
        json={"connection": CONN, "request_id": "replay-plan-1", "plan_id": max_plan_id, "task": "Build"},
    )
    assert conflict.status_code == 409
    assert len(hub.started) == 1

    # (1) 배정 캐시 문서를 과거 시각으로 만료시키고 (2) 정책에서 single 모드를 끄고 (3) 캐시 파일까지 삭제해도
    # 같은 (connection, request_id, plan_id) 재전송은 원래 Task 를 돌려주고 새 run 을 띄우지 않는다
    cache_file = assignment.routes_cache_dir() / f"{rid}.json"
    doc = json.loads(cache_file.read_text(encoding="utf-8"))
    doc["expires_at"] = "2020-01-01T00:00:00+00:00"
    cache_file.write_text(json.dumps(doc), encoding="utf-8")
    assignment.save_policy({"modes_enabled": {"single": False}}, proof="test")

    replay_expired = await api.post(
        "/api/tasks",
        json={"connection": CONN, "request_id": "replay-plan-1", "plan_id": single_plan_id, "task": "Build"},
    )
    assert replay_expired.status_code == 200 and replay_expired.json()["id"] == first_id
    assert len(hub.started) == 1

    cache_file.unlink()
    replay_deleted = await api.post(
        "/api/tasks",
        json={"connection": CONN, "request_id": "replay-plan-1", "plan_id": single_plan_id, "task": "Build"},
    )
    assert replay_deleted.status_code == 200 and replay_deleted.json()["id"] == first_id
    assert len(hub.started) == 1

    # 계획 밖 팀을 지정한 team 계획 제출은 409 route_stale 로 거절된다
    assignment.save_policy({"modes_enabled": {"single": True, "team": True}}, proof="test")
    route2 = assignment.recommend_route(task_kind="coding", audience="agent", connection=CONN)
    unlisted_team = await api.post(
        "/api/tasks",
        json={
            "connection": CONN,
            "request_id": "unlisted-team-req",
            "plan_id": f"{route2['route_id']}.team",
            "team_id": "not_in_plan_teams",
            "task": "Run team",
        },
    )
    assert unlisted_team.status_code == 409
    assert "route_stale" in unlisted_team.json()["detail"]


# ── 연결 초안 팀(orchestration PRD §13, AM1) — 위임의 범위 검사가 그 연결의 살아 있는 초안을 받는다 ──────────────────────────
def _draft_connection(conn_id=CONN, *, agents=("codex", "claude"), drafts=True):
    body = {"kind": "local", "service": "claude", "transport": "stdio",
            "allow": {"agents": list(agents), "teams": [], "max_permission": "edits"}}
    if drafts:
        body["can"] = {"team_drafts": True}
    return tasks.put_connection(conn_id, body)


def _draft_team():
    return {"meta": {"name": "Pair"},
            "graph": {"nodes": [{"id": "writer", "agent_ref": "claude", "role_prompt": "Write it."},
                                {"id": "reviewer", "agent_ref": "codex", "role_prompt": "Review it."}],
                      "edges": [{"from": "writer", "to": "reviewer", "transfer": {"mode": "relay"}}],
                      "final_output": "reviewer"},
            "policy": {}}


def _save_draft(conn_id=CONN, rid="save-1"):
    from backend import team_drafts

    return team_drafts.save(tasks.get_connection(conn_id), {"request_id": rid, "team": _draft_team()})


@needs_seed_roster
async def test_a_connection_runs_its_own_team_draft_without_allow_teams(hub, api):
    _draft_connection()
    draft = _save_draft()
    reply = await api.post("/api/tasks", json=_body(rid="draft-run", agent_id=None, team_id=draft["team_id"]))
    assert reply.status_code == 200, reply.text
    task = reply.json()
    assert task["status"] == "running" and task["assignee"] == {"team_id": draft["team_id"], "squad_id": draft["team_id"]}
    [started] = hub.started
    nodes = {n["id"]: n for n in started["struct"]["graph"]["nodes"]}
    assert set(nodes) == {"writer", "reviewer"} and {n["transport"] for n in nodes.values()} == {"headless"}
    detail = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert detail["unenforced_nodes"] is not None                     # 집행 표시는 보통 팀 Task 와 같다
    # 같은 요청의 재전송은 run 을 더 만들지 않는다
    again = await api.post("/api/tasks", json=_body(rid="draft-run", agent_id=None, team_id=draft["team_id"]))
    assert again.status_code == 200 and again.json()["id"] == task["id"] and len(hub.started) == 1


@needs_seed_roster
async def test_a_draft_stops_running_when_the_connection_loses_the_capability_or_an_agent(hub, api):
    _draft_connection()
    draft = _save_draft()
    _draft_connection(drafts=False)                                   # 사람이 team_drafts 를 껐다
    r = await api.post("/api/tasks", json=_body(rid="d1", agent_id=None, team_id=draft["team_id"]))
    assert r.status_code == 403 and "can no longer run its team drafts" in r.json()["detail"]
    _draft_connection(agents=("claude",))                             # 다시 켰지만 codex 를 뺐다
    r = await api.post("/api/tasks", json=_body(rid="d2", agent_id=None, team_id=draft["team_id"]))
    assert r.status_code == 403 and "no longer fits this connection (agent_not_allowed)" in r.json()["detail"]
    assert hub.started == []


@needs_seed_roster
async def test_another_connections_draft_and_a_draft_a_person_changed_are_refused(hub, api):
    _draft_connection()
    _draft_connection("other-bot")
    draft = _save_draft()
    r = await api.post("/api/tasks", json=_body(rid="o1", conn="other-bot", agent_id=None, team_id=draft["team_id"]))
    assert r.status_code == 403 and r.json()["detail"] == "This team is not enabled for this connection"
    set_status(draft["team_id"], "testing")                           # 사람이 팀의 상태를 바꿔 저장했다 — 사람의 팀이 됐다
    r = await api.post("/api/tasks", json=_body(rid="p1", agent_id=None, team_id=draft["team_id"]))
    assert r.status_code == 403 and "A person changed this team draft" in r.json()["detail"]
    assert hub.started == []


@needs_seed_roster
async def test_the_draft_is_checked_again_right_before_the_run_starts(hub, api, monkeypatch):
    _draft_connection()
    draft = _save_draft()
    real = tasks.check_target

    def narrow_after_the_check(task):
        real(task)
        _draft_connection(agents=("claude",))                         # 위임 검사와 시작 사이에 사람이 범위를 좁혔다

    monkeypatch.setattr(tasks, "check_target", narrow_after_the_check)
    r = await api.post("/api/tasks", json=_body(rid="race", agent_id=None, team_id=draft["team_id"]))
    assert r.status_code == 403 and "no longer fits" in r.json()["detail"]
    assert hub.started == []
    [stored] = [json.loads(p.read_text(encoding="utf-8")) for p in _task_files(hub.root)]
    assert stored["status"] == "requested" and stored["start_error"]["status"] == 403

