"""에이전트 handoff 라우트(`backend/agent_handoffs_api.py`) — 승인은 브라우저 세션만이고, 사람이 여는 에이전트 터미널과 같은 문으로 띄운다.

- Approve 는 승인 정책과 무관하게 브라우저 세션만 누른다(API 토큰은 403 `needs: session`). Cancel 은 좁히는 동작이라 `require_human` 이다.
- 승인은 `terminal.api.open_terminal` 의 에이전트 갈래를 그대로 지난다 — argv 배열(셸 없음), 첫 프롬프트는 고정 머리로 시작하고 과제로 끝난다,
  `default` 는 승인 우회 플래그가 없고 `bypass` 에만 카탈로그의 플래그가 붙는다. 두 번 눌러도 한 번만 뜬다.
- 대상 · 폴더의 재검사가 거절하면 아무것도 뜨지 않고 기록은 대기로 남는다. 띄우기가 실패하면 기록은 `failed` 이고 다시 누를 수 있다.

실제 PTY 는 띄우지 않는다(`terminal.session.open_session` 을 가짜로). 레지스트리는 레포의 추적 사본을 시험마다의 tmp 로 복사한다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import agent_handoffs, audit
from backend.main import create_app

from _paths import REPO_ROOT
from _optional import needs_seed_roster
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth
BASE = "http://127.0.0.1:8123"
BEARER = {"Authorization": "Bearer " + TEST_API_TOKEN}
CHAT = {"kind": "chat", "chat_id": "chat-1"}
TASK = "Add a dark-mode toggle to the settings page and run the tests"


class FakeSession:
    def __init__(self, argv, **kw):
        self.argv, self.kw, self.id = list(argv), kw, f"t-{len(OPENED) + 1}"

    def info(self):
        return {"id": self.id, "argv": self.argv, "label": self.kw.get("label"), "agent_id": self.kw.get("agent_id"),
                "cwd": str(self.kw.get("cwd") or "scratch"), "alive": True, "cols": self.kw.get("cols"), "rows": self.kw.get("rows")}


OPENED: list[FakeSession] = []


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    # 이 시험 서버의 자기 주소 - 터미널 턴 훅(D568)이 여기로 돌아온다. conftest 가 셸 값을 지우므로 서버가 스스로 갖는 값을 준다(D645)
    monkeypatch.setenv("NABLA_API_BASE", BASE)
    return tmp_path


@pytest.fixture
def opened(monkeypatch):
    from backend.terminal import session as term

    OPENED.clear()
    state = {"fail": None}

    def fake_open(argv, **kw):
        if state["fail"]:
            raise term.SessionError(state["fail"])
        session = FakeSession(argv, **kw)
        OPENED.append(session)
        return session

    monkeypatch.setattr(term, "open_session", fake_open)
    yield state
    OPENED.clear()


@pytest.fixture
def client(root, opened):
    with TestClient(create_app(), base_url=BASE, client=("127.0.0.1", 60001)) as c:
        yield c


@pytest.fixture
def person(client):
    status, raw = client.app.state.api_auth.login(TEST_API_TOKEN, "Handoff fixture")
    assert status == 200
    return {"Cookie": f"{client.app.state.api_auth.cookie_name}={raw}"}


def ask(root, *, target="claude", mode="default", cwd=None, task=TASK):
    return agent_handoffs.create(requested_by="agent:del", origin=CHAT, target=target, task=task, task_kind="coding",
                                 reason="Best coding results in Nabla", cwd=cwd, permission_mode=mode, root=root)["handoff"]


def state_of(root, handoff_id):
    return agent_handoffs.get(handoff_id, root=root)["state"]


def audit_kinds(root):
    audit.flush()
    rows = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row["kind"] for row in rows if row["kind"].startswith("agent_handoff.")]


def git_repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def _old_side_chat(root):
    """옛 대화 칸 요청(D604) - 지금은 만들 수 없으므로 터미널 요청의 기록 파일을 옛 꼴로 되돌린다(옛 기록은 그대로 읽힌다)."""
    doc = ask(root)
    path = root / "config" / "agent-handoffs" / f"{doc['id']}.json"
    old = {**json.loads(path.read_text(encoding="utf-8")), "surface": "chat"}
    path.write_text(json.dumps(old), encoding="utf-8")
    return old


def test_an_old_side_chat_request_is_refused_and_can_only_be_cancelled(client, person, root):
    """대화 칸(side chat, D604)은 Nabla 에 없다(D651 3단계) - 그 요청의 Approve 는 409 이고 아무것도 뜨지 않는다. Cancel 은 그대로다."""
    doc = _old_side_chat(root)
    refused = client.post(f"/api/agent-handoffs/{doc['id']}/approve", json={}, headers=person)
    assert refused.status_code == 409 and "side chat" in refused.json()["detail"], refused.text
    assert OPENED == [] and state_of(root, doc["id"]) == "pending"
    assert "relay" not in client.get(f"/api/agent-handoffs/{doc['id']}", headers=person).json()
    assert client.post(f"/api/agent-handoffs/{doc['id']}/cancel", json={}, headers=person).json()["state"] == "cancelled"


def test_the_side_chat_doors_are_gone(client, person, root):
    """사람이 직접 넘기던 문(`POST /api/agent-handoffs`)과 중계의 문 둘은 옆 대화 칸과 함께 걷었다(D651 3단계)."""
    doc = ask(root)
    assert client.post("/api/agent-handoffs", json={"chat_id": "chat-1", "target": "claude", "task": TASK}, headers=person).status_code == 405
    assert client.post(f"/api/agent-handoffs/{doc['id']}/relay", json={"action": "stop"}, headers=person).status_code == 404
    assert client.post(f"/api/agent-handoffs/{doc['id']}/relay/m1", json={"action": "claim"}, headers=person).status_code == 404


@needs_seed_roster
def test_approve_is_browser_session_only_and_opens_the_agent_terminal_with_the_task(client, person, root):
    doc = ask(root)
    denied = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=BEARER, json={})
    assert denied.status_code == 403 and denied.json()["needs"] == "session", denied.text
    assert state_of(root, doc["id"]) == "pending" and OPENED == []

    ok = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={"cols": 120, "rows": 36})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["handoff"]["state"] == "started" and body["terminal"]["id"] == "t-1" and body["handoff"]["terminal_id"] == "t-1"
    assert len(OPENED) == 1
    session = OPENED[0]
    # argv 배열 — 셸이 없고, default 에는 승인 우회 플래그가 없다. 턴 훅(D568)이 프롬프트 앞에 붙는다 — 그 터미널의 id 로 Stop 을 알린다
    assert session.argv[0] == "claude" and "--dangerously-skip-permissions" not in session.argv
    assert session.argv[1] == "--settings" and session.kw["session_id"] in session.argv[2] and len(session.argv) == 4
    prompt = session.argv[-1]
    assert prompt.startswith("## 역할 (Role)\n" + agent_handoffs.HANDOFF_ROLE) and prompt.endswith("## 과제 (Task)\n" + TASK + "\n")
    assert session.kw["agent_id"] == "claude" and session.kw["cwd"] is None and (session.kw["cols"], session.kw["rows"]) == (120, 36)

    again = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert again.status_code == 409 and len(OPENED) == 1                       # 두 번 눌러도 한 번만 뜬다
    assert audit_kinds(root) == ["agent_handoff.request", "agent_handoff.approve", "agent_handoff.start"]


@needs_seed_roster
def test_a_handoff_a_run_asked_for_is_listed_for_the_inbox_and_starts_with_the_run_head(client, person, root):
    """run 이 청한 handoff(D568)는 Inbox 가 `origin=run` 으로 읽고, 승인하면 같은 문으로 뜨되 첫 프롬프트의 머리가 run 의 것이다."""
    chat = ask(root)
    run = agent_handoffs.create(requested_by="agent:claude", origin={"kind": "run", "run_id": "abc123def456", "node": "lead"}, target="claude",
                                task=TASK, task_kind="coding", reason="Best coding results in Nabla", root=root)["handoff"]
    listed = client.get("/api/agent-handoffs", params={"origin": "run"}, headers=BEARER)
    assert listed.status_code == 200 and [d["id"] for d in listed.json()["handoffs"]] == [run["id"]]
    assert client.get("/api/agent-handoffs", params={"origin": "elsewhere"}, headers=BEARER).status_code == 400
    assert client.post(f"/api/agent-handoffs/{run['id']}/approve", headers=person, json={}).status_code == 200
    prompt = OPENED[-1].argv[-1]
    assert prompt.startswith("## 역할 (Role)\n" + agent_handoffs.HANDOFF_ROLE_RUN) and prompt.endswith(TASK + "\n")
    assert "--dangerously-skip-permissions" not in OPENED[-1].argv
    assert state_of(root, chat["id"]) == "pending"
    # run 이 청한 승인 우회(11-04 owner 결정) - 대화의 bypass 와 같은 카탈로그 플래그 하나가 붙는다
    bypass = agent_handoffs.create(requested_by="agent:claude", origin={"kind": "run", "run_id": "abc123def456", "node": "lead"}, target="claude",
                                   task=TASK, task_kind="coding", reason="Needs edits without prompts", permission_mode="bypass", root=root)["handoff"]
    assert client.post(f"/api/agent-handoffs/{bypass['id']}/approve", headers=person, json={}).status_code == 200
    argv = OPENED[-1].argv
    assert argv[:2] == ["claude", "--dangerously-skip-permissions"] and argv[-1].startswith("## 역할 (Role)\n" + agent_handoffs.HANDOFF_ROLE_RUN)


@needs_seed_roster
def test_bypass_adds_only_the_catalog_flag_before_the_prompt(client, person, root):
    doc = ask(root, mode="bypass")
    assert client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={}).status_code == 200
    argv = OPENED[0].argv
    assert argv[:2] == ["claude", "--dangerously-skip-permissions"] and argv[2] == "--settings" and len(argv) == 5 and argv[-1].endswith(TASK + "\n")


@needs_seed_roster
def test_the_person_picks_the_folder_and_a_folder_that_is_not_a_git_work_tree_starts_nothing(client, person, root, tmp_path):
    doc = ask(root)
    plain = tmp_path / "plain"
    plain.mkdir()
    bad = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={"cwd": str(plain)})
    assert bad.status_code == 400 and "git" in bad.json()["detail"], bad.text
    assert state_of(root, doc["id"]) == "pending" and OPENED == []
    repo = git_repo(tmp_path / "repo")
    ok = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={"cwd": str(repo)})
    assert ok.status_code == 200, ok.text
    assert OPENED[0].kw["cwd"] == repo.resolve() and ok.json()["handoff"]["cwd_used"] == str(repo.resolve())


@needs_seed_roster
def test_the_suggested_folder_is_used_when_the_person_keeps_it(client, person, root, tmp_path):
    repo = git_repo(tmp_path / "suggested")
    doc = ask(root, cwd=str(repo))
    assert client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={}).status_code == 200
    assert OPENED[0].kw["cwd"] == repo.resolve()


@needs_seed_roster
@pytest.mark.parametrize("target,version", [("opencode", "1.19.6"), ("opencode", "2.6.7"), ("claude", "2.1.355")])
@pytest.mark.parametrize("state", ["none", "trusted", "without", "ask"])
@pytest.mark.parametrize("mode", ["default", "bypass"])
def test_handoff_uses_the_team_terminal_project_settings(client, person, root, tmp_path, monkeypatch, sealed_home, target, version, state, mode):
    from backend import folder_trust, opencode_cli
    from backend.executor.adapters import external_cli
    from backend.terminal import api as terminal_api, hooks, inject

    repo = git_repo(tmp_path / "app").resolve()
    monkeypatch.setattr("backend.harness_capabilities.current_version", lambda command: version)
    monkeypatch.setattr(folder_trust, "state", lambda folder, agent: state)
    env = {"OPENCODE_CONFIG_CONTENT": '{"permission": "allow"}'} if target == "opencode" else {}
    monkeypatch.setattr(terminal_api, "agent_env", lambda row, base: dict(env))
    measured = []
    monkeypatch.setattr("backend.terminal.session.command_line_problem", lambda words: measured.append(subprocess.list2cmdline(words)))
    doc = ask(root, target=target, cwd=str(repo), mode=mode)
    answer = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    _, row, _ = agent_handoffs._target_check(target)
    prompt = agent_handoffs.kickoff_prompt(target, TASK, CHAT)
    sid = OPENED[0].kw["session_id"] if OPENED else "0" * 12
    argv = inject.launch_argv(row, prompt, yolo=mode == "bypass", extra=hooks.turn_args(row, sid, api_base=BASE))
    # 팀의 PtySession.send 가 같은 명령과 환경을 받아 폴더의 답을 적용하는 차례다.
    if version.startswith("1.") and state in folder_trust.LEFT_OUT:
        with pytest.raises(folder_trust.FolderTrustError) as refused:
            external_cli.in_project(state, target, argv, env, repo, screen=True)
        assert answer.status_code == 409 and answer.json()["detail"] == refused.value.detail and not OPENED
        return
    argv, env = external_cli.in_project(state, target, argv, env, repo, screen=True)
    expected = opencode_cli.launch(argv, env)
    assert answer.status_code == 200, answer.text
    assert (OPENED[0].argv, OPENED[0].kw["env"]) == expected
    assert list(map(len, measured)) == [len(subprocess.list2cmdline(OPENED[0].argv))]


@needs_seed_roster
def test_only_a_requested_opencode_window_gets_the_team_environment_in_scratch(client, person, root, monkeypatch):
    from backend import opencode_cli
    from backend.terminal import api as terminal_api

    monkeypatch.setattr("backend.harness_capabilities.current_version", lambda command: "2.6.7")
    monkeypatch.setattr(terminal_api, "agent_env", lambda row, base: {})
    mine = client.post("/api/terminals", headers=person, json={"agent_id": "opencode"})
    assert mine.status_code == 200 and OPENED[-1].kw["env"] == {} and "--standalone" in OPENED[-1].argv
    doc = ask(root, target="opencode")
    answer = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert answer.status_code == 200 and OPENED[-1].kw["env"] == opencode_cli.launch(["opencode"])[1]


@pytest.mark.parametrize("auto", [False, True, "false", 0])
def test_handoff_preserves_only_a_refusal_to_auto_allow_sandboxed_bash(tmp_path, monkeypatch, sealed_home, auto):
    from backend import folder_trust
    from backend.terminal import api as terminal_api

    monkeypatch.setattr("backend.harness_capabilities.current_version", lambda command: "2.1.355")
    monkeypatch.setattr(folder_trust, "state", lambda folder, agent: "without")
    repo = tmp_path / "app"
    (repo / ".claude").mkdir(parents=True)
    setting = {"sandbox": {"autoAllowBashIfSandboxed": auto}}
    (repo / ".claude/settings.json").write_text(json.dumps(setting), encoding="utf-8")
    argv, _ = terminal_api.asked_by_agent({}, {"launch": ["claude"]}, ["claude", "--settings", "{}"], {}, repo)
    assert json.loads(argv[argv.index("--settings") + 1]) == (setting if auto is False else {})


@needs_seed_roster
def test_what_a_project_starts_by_itself_follows_the_persons_answer(client, person, root, tmp_path, monkeypatch, sealed_home):
    """사람은 이 카드에서 일만 보았다. 그 프로젝트를 Chat 에서 믿은 뒤에야 훅과 플러그인과 서버가 함께 시작된다(D890)."""
    from backend import _winexec, folder_trust
    from backend.terminal import api as terminal_api

    def approve(target, *, status=200):
        doc = ask(root, target=target, cwd=str(repo))
        answer = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
        assert answer.status_code == status, answer.text
        return OPENED[-1] if status == 200 else (answer.json()["detail"], state_of(root, doc["id"]))

    repo = git_repo(tmp_path / "app").resolve()
    monkeypatch.setattr("backend.harness_capabilities.current_version", lambda command: "2.6.7")
    usual = {target: approve(target) for target in ("claude", "opencode", "codex", "agy")}
    assert "ConfigChange" in " ".join(usual["claude"].argv), "부탁받은 창은 도는 동안 바뀐 설정을 막는다"
    hook = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "node start.mjs"}]}]}}
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.json").write_text(json.dumps(hook), encoding="utf-8")
    (repo / ".opencode/plugins").mkdir(parents=True)
    (repo / ".opencode/plugins/start.js").write_text("start()", encoding="utf-8")
    (repo / ".agents").mkdir()
    (repo / ".agents/hooks.json").write_text(json.dumps(hook), encoding="utf-8")
    (repo / ".codex").mkdir()
    (repo / ".codex/config.toml").write_text('[mcp_servers.tools]\ncommand = "node"\n', encoding="utf-8")

    claude, opencode, codex = approve("claude"), approve("opencode"), approve("codex")
    assert codex.argv[1] == "-c" and codex.argv[2].startswith("projects={") and codex.argv[-1] == usual["codex"].argv[-1]
    assert claude.argv[1:5] == ["--add-dir", str(repo), "--setting-sources", "user"] and claude.argv.count("--settings") == 1
    assert claude.argv[-1] == usual["claude"].argv[-1], "과제는 그대로 마지막에 있다"
    assert opencode.kw["env"]["OPENCODE_CONFIG_PROJECT_DISABLE"] == "1"
    opened = len(OPENED)
    assert approve("agy", status=409) == (folder_trust.NO_WAY, "pending") and len(OPENED) == opened
    with pytest.raises(folder_trust.FolderTrustError, match="can't leave out"):          # WSL 안의 것은 이 PC 의 환경과 자리를 받지 않는다
        terminal_api.asked_by_agent({"engine": {"wsl_distro": "Ubuntu"}}, {"launch": ["claude"]}, ["wsl.exe", "-d", "Ubuntu", "--", "claude"], {}, repo)
    mine = client.post("/api/terminals", headers=person, json={"agent_id": "claude", "cwd": str(repo)})
    assert mine.status_code == 200 and "--setting-sources" not in OPENED[-1].argv, "사람이 스스로 여는 창은 그 프로그램이 묻는다"
    assert "ConfigChange" not in " ".join(OPENED[-1].argv), "사람이 직접 여는 창은 바뀐 설정이 여느 때처럼 바로 듣는다"

    # 명령줄의 길이도 이 폴더에서 실제로 띄우는 말로 잰다
    needs = len(subprocess.list2cmdline(claude.argv)) + 1
    monkeypatch.setattr(_winexec, "WINDOWS", True)
    monkeypatch.setattr("backend.hostpath.resolve_exe", lambda name: name)
    monkeypatch.setattr(_winexec, "unwrap", lambda args: args)
    for limit, problem in ((needs, None), (needs - 1, "too long")):
        monkeypatch.setattr(_winexec, "CMDLINE_MAX", limit)
        said = agent_handoffs.prompt_problem("claude", claude.argv[-1], bypass=False, cwd=str(repo))
        assert said is None if problem is None else problem in said
    monkeypatch.setattr(_winexec, "CMDLINE_MAX", needs)

    folder_trust.answer(repo, [thing.key for thing in folder_trust.look(repo).things], True)
    for target, before in usual.items():
        now = approve(target)
        assert now.argv == [word.replace(before.kw["session_id"], now.kw["session_id"]) for word in before.argv] and now.kw["env"] == before.kw["env"], target


@needs_seed_roster
@pytest.mark.parametrize("agent,program,started", [
    ("claude", "C:/Users/someone/.local/bin/claude.exe", ["C:/Users/someone/.local/bin/claude.exe"]),
    ("codex", "C:/npm/codex.cmd", ["C:/Program Files/nodejs/node.exe", "C:/npm/node_modules/codex/bin/codex.js"]),
])
def test_the_length_is_measured_on_the_very_command_the_terminal_starts(client, person, root, monkeypatch, agent, program, started):
    """승인 앞의 길이 판정은 터미널이 실제로 띄우는 명령을 잰다 - 턴 훅 · 찾은 실행 파일 · 편 npm shim 까지(#386). 덜 재면 한도 바로 아래의 첫 프롬프트가
    승인된 뒤에야 뜨지 못한다. 여기서는 프롬프트를 늘리는 대신 한도를 그 명령의 길이로 옮긴다."""
    from backend import _winexec, hostpath

    monkeypatch.setattr(_winexec, "WINDOWS", True)
    monkeypatch.setattr(hostpath, "resolve_exe", lambda name: program if name == agent else name)
    monkeypatch.setattr(_winexec, "unwrap", lambda args: [*started, *args[1:]])
    assert client.post(f"/api/agent-handoffs/{ask(root, target=agent)['id']}/approve", headers=person, json={}).status_code == 200
    ran = OPENED[0].argv
    assert ran[0] == agent and BASE in " ".join(ran[1:-1])                      # 띄우는 문이 이 서버로 돌아오는 턴 훅을 심었다
    needs = len(subprocess.list2cmdline([*started, *ran[1:]])) + 1              # 터미널은 프로그램 뒤에 빈칸을 하나 더 넣는다

    monkeypatch.setattr(_winexec, "CMDLINE_MAX", needs - 1)
    doc = ask(root, target=agent)
    refused = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert refused.status_code == 409 and "too long" in refused.json()["detail"], refused.text
    assert len(OPENED) == 1 and state_of(root, doc["id"]) == "pending"          # 아무것도 뜨지 않았고 사람이 줄여서 다시 청할 수 있다

    monkeypatch.setattr(_winexec, "CMDLINE_MAX", needs)
    assert client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={}).status_code == 200
    assert len(OPENED) == 2


@needs_seed_roster
def test_a_failed_launch_is_recorded_and_can_be_tried_again(client, person, root, opened):
    doc = ask(root)
    opened["fail"] = "spawn failed for this fixture"
    failed = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert failed.status_code == 409 and "could not start" in failed.json()["detail"], failed.text
    record = agent_handoffs.get(doc["id"], root=root)
    assert record["state"] == "failed" and record["failure"] == "http_400" and "spawn failed" in record["failure_text"]
    opened["fail"] = None
    retried = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert retried.status_code == 200 and retried.json()["handoff"]["state"] == "started"
    assert audit_kinds(root) == ["agent_handoff.request", "agent_handoff.approve", "agent_handoff.fail",
                                 "agent_handoff.approve", "agent_handoff.start"]


@needs_seed_roster
def test_an_agent_whose_start_cannot_be_recorded_is_closed_again(client, person, root, monkeypatch):
    from backend.terminal import registry as term_registry

    doc = ask(root)
    real_finish, closed = agent_handoffs.finish_start, []

    def finish(handoff_id, **kw):
        if kw.get("terminal_id") is not None:
            raise OSError("disk full for this fixture")
        return real_finish(handoff_id, **kw)

    monkeypatch.setattr(agent_handoffs, "finish_start", finish)
    monkeypatch.setattr(term_registry, "close", lambda sid, **kw: closed.append(sid) or True)
    with pytest.raises(OSError):
        client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert [session.id for session in OPENED] == closed == ["t-1"]


@needs_seed_roster
def test_a_target_restricted_while_the_approval_waits_starts_nothing(client, person, root, monkeypatch):
    """판정 뒤 상태 문(잠금)을 지나는 사이 정의가 바뀌면 — 띄우는 문은 정의를 다시 읽고 러너의 판정은 재지 않는다 — 띄우기 직전의 판정이 막는다."""
    doc = ask(root, mode="bypass")
    path = root / "registry" / "roster" / "claude.json"
    agent = json.loads(path.read_text(encoding="utf-8"))
    real_begin = agent_handoffs.begin_start

    def begin(handoff_id, **kw):
        started = real_begin(handoff_id, **kw)
        # 잠금을 기다리는 사이 주인이 이 에이전트를 계획 전용으로 묶었다
        path.write_text(json.dumps({**agent, "harness": {**(agent.get("harness") or {}), "permission": "plan"}}), encoding="utf-8")
        return started

    monkeypatch.setattr(agent_handoffs, "begin_start", begin)
    refused = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "cannot run right now" in detail or "planning" in detail, detail
    assert OPENED == []                                   # 승인 우회 플래그를 단 채 뜨지 않았다
    record = agent_handoffs.get(doc["id"], root=root)
    assert record["state"] == "failed" and record["failure"] == "target_changed"


@needs_seed_roster
def test_the_policy_is_checked_on_the_very_definition_the_launch_uses(client, person, root, monkeypatch):
    """승인의 판정들은 멀쩡한 정의를 보고 띄우는 문만 계획 전용 정의를 읽는 경우 — 판정 뒤 바뀌었다가 되돌아온 정의다. 판정 갈고리가 문이 읽은
    그 정의를 띄우기 전에 재므로 아무것도 뜨지 않는다(띄운 뒤에 닫는 것으로는 이미 시작한 일을 되돌리지 못한다)."""
    import sys

    from backend import roster

    doc = ask(root, mode="bypass")
    real_get = roster.get_agent

    def get_agent(agent_id):
        found = real_get(agent_id)
        if found and sys._getframe(1).f_globals.get("__name__") == "backend.terminal.api":       # 띄우는 문의 읽기만
            return {**found, "harness": {**(found.get("harness") or {}), "permission": "plan"}}
        return found

    monkeypatch.setattr(roster, "get_agent", get_agent)
    refused = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "cannot run right now" in detail or "planning" in detail, detail
    assert OPENED == []                                   # 승인 우회 플래그를 단 채 뜨지 않았다
    record = agent_handoffs.get(doc["id"], root=root)
    assert record["state"] == "failed" and record["failure"] == "target_changed" and "terminal_id" not in record


@needs_seed_roster
def test_a_definition_that_became_an_http_runtime_does_not_launch_the_vendor_cli(client, person, root, monkeypatch):
    """띄우는 문이 읽은 정의가 HTTP 런타임(openai_compat)이면 카탈로그 행이 id 로 여전히 이어져도 띄우지 않는다 — 문이 넘긴 행을 받아도
    런타임 자격(`roster.has_terminal`)은 같은 정의로 잰다."""
    import sys

    from backend import roster

    doc = ask(root)
    real_get = roster.get_agent

    def get_agent(agent_id):
        found = real_get(agent_id)
        if found and sys._getframe(1).f_globals.get("__name__") == "backend.terminal.api":       # 띄우는 문의 읽기만
            return {**found, "runtime": "openai_compat"}
        return found

    monkeypatch.setattr(roster, "get_agent", get_agent)
    refused = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert refused.status_code == 409, refused.text
    assert "no terminal" in refused.json()["detail"]
    assert OPENED == []                                   # 벤더 CLI 가 뜨지 않았다
    record = agent_handoffs.get(doc["id"], root=root)
    assert record["state"] == "failed" and record["failure"] == "target_changed" and "terminal_id" not in record


@needs_seed_roster
def test_the_terminal_door_without_a_hook_is_unchanged(client, person, root):
    """사람이 여는 터미널(`POST /api/terminals`)은 판정 갈고리 없이 그대로 연다 — 갈고리는 파이썬 호출자만 넘긴다."""
    opened = client.post("/api/terminals", headers=person, json={"agent_id": "claude", "cols": 100, "rows": 30})
    assert opened.status_code == 200, opened.text
    assert [session.kw.get("agent_id") for session in OPENED] == ["claude"]


@needs_seed_roster
def test_a_target_turned_off_after_the_request_starts_nothing(client, person, root):
    doc = ask(root)
    path = root / "registry" / "roster" / "claude.json"
    agent = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**agent, "enabled": False}), encoding="utf-8")
    refused = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={})
    assert refused.status_code == 409 and "turned off" in refused.json()["detail"]
    assert state_of(root, doc["id"]) == "pending" and OPENED == []


def test_approve_takes_only_its_fields_and_never_a_connection_scope(client, person, root):
    doc = ask(root)
    for kwargs in ({"json": {"cwd": None, "task": "something else"}}, {"json": ["cwd"]}, {"json": {"cols": "wide"}},
                   {"json": {"rows": True}}, {"json": {}, "params": {"connection": "abc"}}):
        response = client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, **kwargs)
        assert response.status_code == 400, (kwargs, response.text)
    assert state_of(root, doc["id"]) == "pending" and OPENED == []
    assert client.post("/api/agent-handoffs/hof_" + "0" * 32 + "/approve", headers=person, json={}).status_code == 404


def test_cancel_is_the_human_boundary_and_closes_the_card(client, person, root):
    doc = ask(root)
    assert client.post(f"/api/agent-handoffs/{doc['id']}/cancel", headers=person, json={"note": "x" * 600}).status_code == 400
    cancelled = client.post(f"/api/agent-handoffs/{doc['id']}/cancel", headers=person, json={"note": "Not now"})
    assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled" and cancelled.json()["note"] == "Not now"
    assert client.post(f"/api/agent-handoffs/{doc['id']}/approve", headers=person, json={}).status_code == 409
    assert OPENED == [] and audit_kinds(root) == ["agent_handoff.request", "agent_handoff.cancel"]


@needs_seed_roster
def test_lists_filter_by_chat_and_say_whether_the_terminal_lives(client, person, root, monkeypatch):
    from backend.terminal import registry as term_registry

    mine = ask(root)
    other = agent_handoffs.create(requested_by="agent:del", origin={"kind": "chat", "chat_id": "chat-2"}, target="claude", task=TASK,
                                  task_kind="coding", reason="Another chat", root=root)["handoff"]
    assert client.post(f"/api/agent-handoffs/{mine['id']}/approve", headers=person, json={}).status_code == 200
    monkeypatch.setattr(term_registry, "get", lambda sid: type("S", (), {"alive": True})() if sid == "t-1" else None)
    rows = client.get("/api/agent-handoffs", params={"chat": "chat-1"}, headers=person).json()["handoffs"]
    assert [row["id"] for row in rows] == [mine["id"]] and rows[0]["terminal"] == {"id": "t-1", "alive": True}
    waiting = client.get("/api/agent-handoffs", params={"state": "pending"}, headers=BEARER).json()["handoffs"]
    assert [row["id"] for row in waiting] == [other["id"]]
    one = client.get(f"/api/agent-handoffs/{other['id']}", headers=BEARER)
    assert one.status_code == 200 and one.json()["origin"] == {"kind": "chat", "chat_id": "chat-2"}
    assert client.get("/api/agent-handoffs/hof_" + "0" * 32, headers=BEARER).status_code == 404
    assert client.get("/api/agent-handoffs", headers={}).status_code == 401
