"""채팅 TUI 의 순수한 부분(`backend/tui/model.py`) — 명령 해석, 엔진 대상 목록, 새 대화의 본문, 엔진 스레드 읽기, Del 의 계획 카드 글, 옛 대화(읽기만),
이벤트 한 줄, 모델 · 강도 · 권한 고르기, 기억.

에이전트 대화는 채팅 엔진 스레드다(D651 3단계) — 본문의 꼴은 Nabla 의 주인 라우트(`backend/engine_threads_api.py`)가, 권한 · 모드의 낱말은 엔진 계약(`chat_engine`)이
정본이라 여기서 그 둘과 맞춰 잰다.
"""
from __future__ import annotations

import json
import re

import pytest

from backend import chat_engine, engine_threads_api, storage
from backend.tui import model as M

from _paths import REPO_ROOT
from _optional import needs

TEAM = {"meta": {"id": "research", "name": "Research"}, "policy": {"workspace": "required"},
        "graph": {"nodes": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}, "source": "user"}
#: `GET /api/engine/targets` 의 줄들(엔진 주인 라우트의 꼴)
ROWS = [
    {"id": "del", "kind": "assistant", "name": "Del", "agentId": "del", "rosterAgent": None, "driver": "claudeAgent", "model": "claude-sonnet-5-5",
     "effort": None, "runtimeModeCeiling": "approval-required", "refusal": None, "instanceId": "nabla-del", "available": True},
    {"id": "reviewer", "kind": "specialized", "name": "Reviewer", "agentId": "reviewer", "rosterAgent": "reviewer", "driver": "codex",
     "model": "gpt-5.5-codex", "effort": "high", "runtimeModeCeiling": "auto-accept-edits", "refusal": None, "instanceId": "nabla-reviewer",
     "available": True},
    {"id": "claude-work", "kind": "basic", "name": "Claude Code · Work", "agentId": None, "rosterAgent": "claude-work", "driver": "claudeAgent",
     "model": "claude-sonnet-5-5", "effort": None, "runtimeModeCeiling": None, "refusal": None, "instanceId": "claude-work", "available": True},
    {"id": "agy", "kind": "basic", "name": "Antigravity", "agentId": None, "rosterAgent": "agy", "driver": None, "model": None, "effort": None,
     "runtimeModeCeiling": None, "refusal": {"code": "unsupported_base", "message": "The chat engine runs Claude Code and Codex."},
     "instanceId": None, "available": False},
    "junk", {"kind": "basic"},
]
ROSTER = [{"id": "claude-work", "name": "Claude Code · Work", "runtime": "cli",
           "engine": {"model_id": "claude-code", "submodel": "claude-opus-5-5", "submodels": ["claude-opus-5-5", "claude-sonnet-5-5"]},
           "harness": {"effort": "high"}, "effective_harness_mode": "inherit"},
          {"id": "agy", "engine": {"model_id": "antigravity"}, "effective_harness_mode": "inherit"}]


# ── 명령 ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,expected", [
    ("/workflows", ("workflows", "")),
    ("/w", ("workflows", "")),
    ("/squads", ("workflows", "")),
    ("/resume", ("sessions", "")),
    ("/perm plan", ("permission", "plan")),
    ("/folder C:\\work\\my repo", ("folder", "C:\\work\\my repo")),
    ("/approve  looks good ", ("approve", "looks good")),
    ("/Q", ("exit", "")),
    ("/settings", None),                      # Del 의 Nabla 실행기 고정값(D581)은 엔진 위 Del 에 없다
    ("/nope", None),
    ("//etc/hosts is a path", None),          # 두 번 쓴 슬래시는 보통 메시지
    ("hello /w", None),
])
def test_parse_command(text, expected):
    assert M.parse_command(text) == expected


def test_match_commands_prefers_names_and_aliases():
    assert [c.name for c in M.match_commands("/")] == [c.name for c in M.COMMANDS]
    assert [c.name for c in M.match_commands("/w")] == ["workflows", "web"]
    assert [c.name for c in M.match_commands("/re")] == ["sessions", "reject"]     # resume 은 sessions 의 별칭
    assert [c.name for c in M.match_commands("/pe")] == ["permission"]
    assert [c.name for c in M.match_commands("/squad")] == ["workflows"]
    assert M.match_commands("/zz") == [] and M.match_commands("/w x") == []


def test_every_command_has_a_handler_on_the_app():
    from backend.tui.app import NablaChat

    missing = [c.name for c in M.COMMANDS if not callable(getattr(NablaChat, f"cmd_{c.name}", None))]
    assert not missing


def test_model_effort_and_permission_say_they_shape_a_new_conversation():
    by = {c.name: c for c in M.COMMANDS}
    assert (by["model"].args, by["effort"].args, by["permission"].args) == ("[name]", "[level]", "[level]")
    assert all("new conversation" in by[name].help for name in ("model", "effort", "permission"))
    assert "Chat tab" in by["attach"].help and "chat engine" in by["agents"].help
    assert M.parse_command("/model claude-opus-5-5") == ("model", "claude-opus-5-5")
    assert M.parse_command("/effort  high ") == ("effort", "high")


# ── 대상 ──────────────────────────────────────────────────────────────
def test_engine_targets_keep_the_servers_order_and_say_why_one_cannot_chat():
    got = M.targets_from(ROWS, ROSTER)
    assert [(t.id, t.role, t.platform, t.available) for t in got] == [
        ("del", "assistant", True, True), ("reviewer", "specialized", False, True), ("claude-work", "basic", False, True),
        ("agy", "basic", False, False)]
    dele, reviewer, work, agy = got
    assert (dele.detail, dele.bound_model, dele.ceiling, dele.locked) == ("design assistant", "claude-sonnet-5-5", "approval-required", True)
    assert (reviewer.detail, reviewer.bound_model, reviewer.bound_effort, reviewer.locked) == ("Codex · gpt-5.5-codex", "gpt-5.5-codex", "high", True)
    # 기본 에이전트는 로스터의 칸(카탈로그 열쇠 · 서브모델 목록 · 하네스)을 얹는다 - /model · /effort 가 그것으로 카탈로그를 읽는다
    assert (work.locked, work.model_key, work.engine_submodel, work.engine_submodels, work.harness_effort, work.harness_mode) == (
        False, "claude-code", "claude-opus-5-5", ("claude-opus-5-5", "claude-sonnet-5-5"), "high", "inherit")
    assert work.name == "Claude Code · Work" and work.detail == "Claude Code · claude-sonnet-5-5"
    assert (agy.available, agy.reason) == (False, "The chat engine runs Claude Code and Codex.")
    assert all(t.kind == M.AGENT and t.glyph == "∇" for t in got)
    assert M.targets_from(None, None) == [] and M.targets_from([{"id": "x", "kind": "weird"}], [])[0].role == "basic"
    # 팀의 줄은 리더의 모델 · 강도를 엔진이 묶는다 - TUI 가 고르지 않는다
    team = M.targets_from([{"id": "squad--team", "kind": "team", "name": "Team", "agentId": "squad--team", "rosterAgent": None,
                             "driver": "claudeAgent", "model": "claude-sonnet-5-5", "effort": None, "runtimeModeCeiling": None, "refusal": None}], [])[0]
    assert M.targets_from([{"id": "squad--team", "kind": "squad", "name": "Team"}], [])[0].role == "team"
    assert (team.role, team.locked, team.bound_model) == ("team", True, "claude-sonnet-5-5") and team.detail.startswith("team · ")


def test_an_agent_on_a_local_model_shows_the_models_name_and_not_its_id():
    """Nabla Labs 의 모델 id 는 사람이 읽을 수 없다 - 이름표가 있으면 그것을 보이고, 없으면(Ollama 의 `qwen3:4b`) id 를 보인다."""
    row = {"kind": "specialized", "driver": "localModel", "effort": None, "refusal": None}
    sorter, writer = M.targets_from([
        {**row, "id": "sorter", "name": "Ticket helper", "model": "ep_0123456789abcdef", "modelLabel": "Ticket sorter"},
        {**row, "id": "writer", "name": "Writer", "model": "qwen3:4b", "modelLabel": None}], [])
    assert (sorter.detail, writer.detail) == ("Local model · Ticket sorter", "Local model · qwen3:4b")
    assert (sorter.bound_model, sorter.shown_model(sorter.bound_model)) == ("ep_0123456789abcdef", "Ticket sorter")
    assert sorter.shown_model("ep_fedcba9876543210") == "ep_fedcba9876543210"                   # 이제 돌지 않는 옛 모델은 제 id 그대로다
    assert (writer.shown_model("qwen3:4b"), writer.shown_model(None)) == ("qwen3:4b", "")


def test_roster_rows_carry_what_the_effort_rule_needs():
    """강도 목록의 기준은 서브모델 · engine.submodel · 하네스 모드 셋이다 — 로스터 줄에서 셋 다 읽는다(모드는 파생 칸)."""
    roster = [{"id": "ds", "engine": {"model_id": "deepseek-api", "submodel": "deepseek-flash",
                                      "submodels": ["deepseek-flash", "deepseek-v4-pro", 3]},
               "effective_harness_mode": "isolated"},
              {"id": "cc", "engine": {"model_id": "claude-code"}, "effective_harness_mode": "inherit"},
              {"id": "bare", "harness_mode": "bogus"},
              # 파생 칸이 없는 응답 — 서버 roster.default_harness_mode 와 같은 규칙(manifest 값, 없으면 출처)
              {"id": "scanned", "provenance": {"source": "harness-catalog"}},
              {"id": "declared", "harness_mode": "inherit", "provenance": {"source": "form"}},
              {"id": "off", "enabled": False}]
    ds, cc, bare, scanned, declared = M.agents_from([], roster)
    assert (ds.engine_submodel, ds.engine_submodels, ds.harness_mode) == (
        "deepseek-flash", ("deepseek-flash", "deepseek-v4-pro"), "isolated")
    assert (cc.engine_submodel, cc.engine_submodels, cc.harness_mode) == (None, (), "inherit")
    assert (bare.harness_mode, scanned.harness_mode, declared.harness_mode) == ("isolated", "inherit", "inherit")
    # 카탈로그 열쇠 — engine.model_id, 없으면 에이전트 id(서버·웹과 같은 순서). 설계 어시스턴트는 카탈로그 행이 없다
    assert (ds.model_key, bare.model_key) == ("deepseek-api", "bare")
    del_ = M.agents_from([{"id": "del", "name": "Del"}], [])[0]
    assert del_.platform and del_.model_key is None and del_.detail == "design assistant" and M.PLATFORM_IDS == ("del",)
    assert [t.id for t in M.agents_from([], roster, include_disabled=True)][-1] == "off"


def test_workflows_use_the_build_home_filter():
    # 숨김 그룹과 id 없는 줄은 빠진다. 출하 팀(패턴)은 없어져 `source` 로 거르던 규칙은 없다 — 그 판정은 아래 test_build_home_filter_matches_the_web 이 잰다
    hidden = {"meta": {"id": "h", "group": "Internal"}}
    got = M.workflows_from([TEAM, hidden, {"meta": {}}])
    assert [t.id for t in got] == ["research"]
    assert got[0].detail == "3 nodes" and got[0].nodes == 3 and got[0].workspace_policy == "required"
    assert got[0].glyph == "⧉"


def test_build_home_filter_matches_the_web():
    """Build 홈이 빼는 것은 숨김 그룹(내부 실행체)뿐이다 — 웹 `BuildHome.jsx` 의 `isHiddenGroup` 과 같은 판정."""
    rows = [
        {"meta": {"id": "mine"}, "source": "saved", "graph": {"nodes": [{}, {}]}},
        {"meta": {"id": "old-server-row"}, "source": "preset"},
        {"meta": {"id": "internal", "group": "Internal"}, "source": "saved"},
        {"meta": {"id": "internal-ko", "group": "내부 구조"}, "source": "saved"},
        {"meta": {"id": "legacy", "group": "도메인 특화"}, "source": "saved"},
        {"meta": {"id": "grouped", "group": "Research"}, "source": "saved"},
    ]
    assert [r["meta"]["id"] for r in M.build_home_teams(rows)] == ["mine", "old-server-row", "legacy", "grouped"]
    assert M.node_count(rows[0]) == 2 and M.node_count(rows[1]) == 0
    src = (REPO_ROOT / "frontend" / "src" / "lib" / "groups.js").read_text(encoding="utf-8")
    hidden_fn = re.search(r"export const isHiddenGroup = \(g\) =>([^\n]*)", src)
    assert hidden_fn, "groups.js 의 isHiddenGroup 이 없다 — 웹의 Build 홈 필터가 옮겨졌나"
    sets = re.findall(r"([A-Z_]+_GROUPS)\.has\(g\)", hidden_fn.group(1))
    assert sets, hidden_fn.group(0)
    js_hidden: set[str] = set()
    for name in sets:
        body = src.split(f"{name} = new Set([", 1)[1].split("])", 1)[0]
        js_hidden |= set(re.findall(r"'([^']*)'", body))
    assert js_hidden == set(storage._INTERNAL_GROUPS) == {"Internal", "내부 구조"}


def test_default_target_order_skips_what_the_engine_cannot_run_and_never_falls_to_a_team():
    agents = M.targets_from(ROWS, ROSTER)
    teams = M.workflows_from([TEAM])
    state = M.CliState(target={"kind": "workflow", "id": "research"})
    assert M.default_target({"chat_defaults": {"agent": "reviewer"}}, state, agents, teams).id == "reviewer"
    assert M.default_target({}, state, agents, teams).id == "research"                       # 사람이 고른 팀은 그대로
    assert M.default_target({}, M.CliState(target={"kind": "agent", "id": "gone"}), agents, teams).id == "del"
    assert M.default_target({"chat_defaults": {"agent": "agy"}}, M.CliState(target={"kind": "agent", "id": "agy"}), agents, teams).id == "del"
    # D136 전 이름 — 설정과 config/cli.json 이 기억한 nabla 는 Del 이다
    assert M.default_target({"chat_defaults": {"agent": "nabla"}}, state, agents, teams).id == "del"
    assert M.default_target({}, M.CliState(target={"kind": "agent", "id": "nabla"}), agents, teams).id == "del"
    without_del = [t for t in agents if t.id != "del"]
    assert M.default_target({}, M.CliState(), without_del, teams).id == "reviewer"
    # 엔진이 꺼져 에이전트가 없으면 고르지 않은 팀로 떨어지지 않는다 - 치는 말이 팀를 돌리지 않게
    assert M.default_target({}, M.CliState(), [], teams) is None and M.default_target({}, M.CliState(), [], []) is None


# ── 권한 · 새 대화의 본문 ──────────────────────────────────────────────
def test_the_permission_words_are_the_engine_contracts():
    assert M.PERMISSION_MODES == chat_engine.CEILING_MODES and M.RUNTIME_MODES == chat_engine.RUNTIME_MODES
    assert M.DEFAULT_PERMISSION == engine_threads_api.DEFAULT_PERMISSION == "research"
    assert set(M.PERMISSION_NOTES) == set(M.PERMISSIONS)
    assert M.permissions_within(None) == ["plan", "research", "edits", "full"]
    assert M.permissions_within("approval-required") == ["plan", "research"]
    assert M.permissions_within("auto-accept-edits") == M.permissions_within("auto") == ["plan", "research", "edits"]
    assert M.permissions_within("full-access") == M.permissions_within("bogus") == ["plan", "research", "edits", "full"]


def test_a_new_conversation_body_matches_the_owner_route():
    dele, reviewer, work, _ = M.targets_from(ROWS, ROSTER)
    assert M.thread_body(dele, "hi", folder=None) == {"agent": "del", "workspace": {"scratch": True}, "text": "hi"}
    # 엔진이 모델 · 강도를 묶는 대상에는 싣지 않는다(실으면 엔진이 400 이다)
    assert M.thread_body(reviewer, "hi", folder="C:\\repo", permission="edits", model="x", effort="max") == {
        "agent": "reviewer", "workspace": {"path": "C:\\repo"}, "text": "hi", "permission": "edits"}
    assert M.thread_body(work, "hi", folder="  ", model="claude-opus-5-5", effort="high") == {
        "agent": "claude-work", "workspace": {"scratch": True}, "text": "hi", "model": "claude-opus-5-5", "effort": "high"}
    # 주인 라우트가 받는 칸 밖은 없다
    assert set(M.thread_body(work, "hi", folder="C:/r", permission="plan", model="m", effort="e")) <= engine_threads_api._CREATE_KEYS


# ── 엔진 스레드 읽기 ────────────────────────────────────────────────────
def _item(position, kind="assistant_message", status="completed", text="x", run="r1"):
    return {"position": position, "runId": run, "messageId": f"m{position}", "type": kind, "createdBy": "agent", "creationSource": "provider",
            "status": status, "text": text, "textTruncated": False}


def test_the_reader_moves_past_finished_items_only_and_rereads_a_live_answer():
    reader = M.ThreadReader()
    assert reader.cursor == -1
    assert reader.apply([_item(0, "user_message", text="q"), _item(1, status="running", text="Hel")])
    assert reader.cursor == 0 and reader.answer("r1") == "Hel"                                  # 도는 답은 다시 읽는다
    assert reader.activity("r1") == ""                                                           # 메시지는 진행 줄이 아니다
    assert reader.apply([_item(1, status="running", text="Hello"), _item(3, "reasoning", status="running", text="check   the\ntests")])
    assert reader.answer("r1") == "Hello" and reader.activity("r1") == "thinking  check the tests" and reader.cursor == 0
    assert not reader.apply([_item(1, status="running", text="Hello")])                          # 같은 글이면 바뀐 것이 없다
    reader.apply([_item(1, text="Hello there."), _item(3, "reasoning", text="done"), _item(5, "tool_call", status="running", text="npm test")])
    assert reader.cursor == 3 and reader.activity("r1") == "tool call  npm test"                 # 빈 자리 번호(2 · 4)는 건넌다
    reader.apply([_item(5, "tool_call", text="npm test"), _item(6, text="Second message.")])
    assert reader.cursor == 6 and reader.answer("r1") == "Hello there.\n\nSecond message." and reader.activity("r1") == ""
    assert [i["position"] for i in reader.messages()] == [0, 1, 6]
    assert reader.answer("other") == "" and reader.answer(None) == ""
    assert not reader.apply(["junk", {"position": True}, {"position": "1"}, None]) and not reader.apply(None)


def test_runs_requests_and_meta_read_the_thread_view():
    view = {"thread": {}, "runs": [{"runId": "r2", "status": "running"}, {"runId": "r1", "status": "completed", "ordinal": 1}],
            "pendingRequests": [{"requestId": "q1", "answer": "approve"}, {"requestId": ""}, "junk"]}
    assert M.run_of(view, "r1")["status"] == "completed" and M.run_of(view, "zz") is None and M.run_of(view, None) is None
    assert M.run_of({}, "r1") is None and [r["requestId"] for r in M.pending_requests(view)] == ["q1"]
    assert M.pending_requests({"pendingRequests": None}) == [] and M.pending_requests(None) == []
    assert M.run_meta(M.run_of(view, "r1"), 4.25, "claude-sonnet-5-5") == "completed · 4.2s · claude-sonnet-5-5 · turn 1"
    assert M.run_meta(None) == "?" and M.run_meta({"status": "failed", "ordinal": True}) == "failed"
    assert {"completed", "failed", "interrupted", "cancelled", "rolled_back"} == M.RUN_DONE
    assert M.RUN_FAILED | M.RUN_STOPPED | {"completed"} == M.RUN_DONE
    assert M.thread_agent({"target": {"agentId": "del", "rosterAgent": None}}) == "del"
    assert M.thread_agent({"target": {"agentId": None, "rosterAgent": "claude"}}) == "claude"
    assert M.thread_agent({"target": {}}) is None and M.thread_agent(None) is None


@pytest.mark.parametrize("status,problem", [
    ({"configured": False, "reachable": False, "problems": ["  The embed   secret file is missing "]},
     ("The chat engine isn't set up on this computer (The embed secret file is missing), and agent chats run in it.", M.SETUP_HINT)),
    ({"configured": False, "problems": []}, ("The chat engine isn't set up on this computer, and agent chats run in it.", M.SETUP_HINT)),
    ({"configured": True, "reachable": False}, ("The chat engine isn't running, and agent chats run in it.", M.START_HINT)),
    ({"configured": True, "reachable": True, "problems": []}, None),
    ({}, None), (None, None),
])
def test_the_engine_problem_says_what_is_wrong_and_how_to_fix_it(status, problem):
    assert M.engine_problem(status) == problem


def _ps_params(script: str) -> set[str]:
    """스크립트 첫 `param(` 블록의 매개변수 이름(괄호의 짝으로 끝을 찾는다)"""
    text = (REPO_ROOT / "scripts" / "windows" / script).read_text(encoding="utf-8-sig")
    start = text.index("param(")
    depth, i = 0, start + len("param")
    while True:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            break
        i += 1
    return set(re.findall(r"\$([A-Za-z]+)\s*(?:=|,|\r?\n|\))", text[start:i + 1]))


def test_the_setup_hint_runs_its_launchers_as_written():
    """첫 화면의 준비 안내가 부르는 띄우개는 쓰인 그대로 돈다 - 스크립트가 있고, 넘기는 인자가 모두 그 스크립트의 param 에 있으며, 두 띄우개가 엔진을 띄우는
    스위치(`-Start`)를, 개발판이 필수 폴더 둘을 받는다. 웹 Chat 탭의 준비 안내는 D685 M3 에 걷혀 이 안내가 남은 하나다."""
    prefix = M.PS_FILE + ".\\scripts\\windows\\"
    commands = {}
    for name, line in (("resident", M.ENGINE_START), ("dev", M.ENGINE_START_DEV)):
        assert line.startswith(prefix), line
        script, _, rest = line[len(prefix):].partition(" ")
        args = re.findall(r"(?:^|\s)-([A-Za-z]+)", rest)
        assert (REPO_ROOT / "scripts" / "windows" / script).is_file(), f"{name}: {script} does not exist"
        missing = set(args) - _ps_params(script)
        assert not missing, f"{name}: {script} has no parameter {sorted(missing)}"
        commands[name] = (script, args)
    assert commands == {"resident": ("serve-engine.ps1", ["Start"]), "dev": ("serve-engine-dev.ps1", ["DataRoot", "EngineRepo", "Start"])}
    # 안내는 체크아웃 뿌리에서 도는 글이다 - 가리키는 엔진 폴더가 이 저장소 안에 있고 진짜 엔진이어야 한다(D685)
    engine = REPO_ROOT / re.search(r"-EngineRepo (\S+)", M.ENGINE_START_DEV)[1].replace("\\", "/")
    assert (engine / "package.json").is_file() and (engine / "apps" / "server").is_dir(), engine
    assert "`nabla engine setup`" in M.SETUP_HINT
    for hint in (M.SETUP_HINT, M.START_HINT):
        assert M.ENGINE_START + " " in hint and M.ENGINE_START_DEV + ")" in hint and "/workflows runs teams without it" in hint


# ── Del 의 계획 ─────────────────────────────────────────────────────────
def test_the_plan_row_is_this_conversations_and_carries_what_approval_binds_to():
    rows = [{"threadId": "t1", "plan": {"title": "a"}, "revision": 2, "planHash": "h"},
            {"threadId": "t2", "plan": {"title": "b"}, "revision": "2", "planHash": "h"},
            {"threadId": "t3", "plan": "x", "revision": 2, "planHash": "h"},
            {"threadId": "t4", "plan": {}, "revision": 2, "planHash": ""}, "junk"]
    assert M.plan_row_for(rows, "t1")["plan"] == {"title": "a"}
    assert all(M.plan_row_for(rows, tid) is None for tid in ("t2", "t3", "t4", "zz", None))
    assert M.plan_row_for(None, "t1") is None


def test_the_plan_card_reads_the_target_and_the_settings_like_the_web_card():
    assert M.plan_target({"target": {"mode": "update", "id": " r "}}) == {"mode": "update", "id": " r "}
    assert M.plan_target({"target": {"mode": "weird", "id": ""}}) == {"mode": "create", "id": None}
    assert M.plan_target(None) == {"mode": "create", "id": None}
    agent = {"kind": "agent", "steps": [{"id": "s1", "model_id": "claude-code"}]}
    assert M.harness_lines(agent) == M.HARNESS_LINES_NOT_IN_CHAT
    assert M.harness_lines({**agent, "steps": [{"model_id": "kimi-cli"}]}) == M.HARNESS_LINES
    assert M.harness_lines({**agent, "target": {"mode": "update", "id": "r"}}) == ()
    assert M.harness_lines({"kind": "team"}) == () and M.harness_lines({"kind": "agent", "steps": "x"}) == M.HARNESS_LINES
    assert M.listed(["a", " ", 3, True, None, 2.5]) == ["a", 3, 2.5] and M.listed("x") == []
    # Claude Code 기반만 Chat 에서 주인의 사용자 설정 없이 돈다 - 엔진이 싣는 기반(`chat_engine.DRIVERS`)이 늘면 그 기반의 말도 정한다
    assert set(chat_engine.DRIVERS) == {"claude", "codex"}


@needs("backend.del_assistant")
def test_after_approval_del_is_told_the_person_approved():
    """Del 의 엔진 지침은 사람이 승인했다고 하면 도구로 다시 확인한 뒤 짓는다고 정했다 - 그 말을 보낸다."""
    from backend import del_assistant

    assert "approved" in M.BUILD_REQUEST and "Build" in M.BUILD_REQUEST
    assert "사람이 승인했다고 하면 `request_plan_approval` 을 다시 불러" in del_assistant.ENGINE_NOTE


# ── 옛 대화(읽기만) ─────────────────────────────────────────────────────
def test_older_chats_are_the_owners_and_read_like_the_web_did():
    rows = [{"id": "a"}, {"id": "b", "operator": {"name": "Grok Bot"}}, {"id": ""}, "junk"]
    assert [r["id"] for r in M.old_chat_rows(rows)] == ["a"] and M.old_chat_rows(None) == []
    doc = {"agent": "nabla", "messages": [
        {"role": "user", "text": "q1", "timestamp": "t"}, {"role": "assistant", "text": "a1", "speaker": "nabla", "run_id": "r1"},
        {"role": "user", "text": "relayed", "speaker": "agent:codex"}, {"role": "assistant", "text": "a2"},
        {"role": "system", "text": "x"}, {"role": "user"}, "junk"]}
    assert M.old_chat(doc) == [
        {"role": "user", "text": "q1", "speaker": None, "run_id": None, "relayed": ""},
        {"role": "assistant", "text": "a1", "speaker": "del", "run_id": "r1", "relayed": ""},      # 옛 Nabla 어시스턴트는 Del 이다(D136)
        {"role": "user", "text": "relayed", "speaker": None, "run_id": None, "relayed": "codex"},
        {"role": "assistant", "text": "a2", "speaker": "del", "run_id": None, "relayed": ""}]
    team = {"structure": "research", "history": [["q", "a"], ["bad"]]}
    assert M.old_chat(team) == [{"role": "user", "text": "q", "speaker": None, "run_id": None, "relayed": ""},
                                 {"role": "assistant", "text": "a", "speaker": "team:research", "run_id": None, "relayed": ""}]
    assert M.old_chat(None) == [] and M.old_chat({"messages": "x"}) == []
    agents = M.targets_from(ROWS, ROSTER)
    assert M.speaker_name("squad:research", agents) == "research"
    assert M.speaker_name("del", agents) == "Del" and M.speaker_name("team:research", agents) == "research"
    assert M.speaker_name("ghost", agents) == "ghost" and M.speaker_name(None, agents) == "Agent"


# ── 이벤트 한 줄(팀 run) ──────────────────────────────────────────
def test_event_lines_and_node_tails():
    assert M.event_line({"event": "node_start", "node": "a", "model_label": "Claude"}) == ("▸", "a  Claude", "accent")
    assert M.event_line({"event": "node_end", "node": "a", "status": "ok", "seconds": 1.25}) == ("✓", "a ok  1.2s", "ok")
    assert M.event_line({"event": "loop", "edge": "c->a", "iteration": 2}) == ("↺", "loop c->a #2", "muted")
    assert M.event_line({"event": "approval_required", "node": "review"}) == ("⚠", "review is waiting for you", "warn")
    assert M.event_line({"event": "node_output", "kind": "text"}) is None
    assert M.node_end_tail({"status": "ok", "seconds": 2}) == "2.0s"
    assert M.node_end_tail({"status": "failed", "seconds": 3.04, "error": "boom\n  twice"}) == "failed  3.0s — boom twice"


def test_team_meta():
    run = {"run_id": "17379a13ffff", "status": "completed",
           "totals": {"calls": 3, "seconds": 4.25, "tokens": {"input": 10000, "output": 5100}}}
    assert M.team_meta(run) == "completed · 3 calls · 4.2s · 15.1k tokens · run 17379a13"
    assert M.team_meta({"status": "failed", "totals": {"calls": 1, "tokens": 12}}) == "failed · 1 call · 12 tokens"


# ── 모델·강도 고르기(기본 에이전트) ──────────────────────────────────────────────────
# 카탈로그 행은 `GET /api/registry/models` 의 모양(가용성·강도를 얹은 목록)이다
CLAUDE = {"id": "claude-code", "interface": "cli", "cli_model": "claude-fable-5-1",
          "submodels": ["claude-fable-5-1", "claude-opus-5-5", "claude-haiku-4-5", "claude-opus-5"],
          "efforts": ["low", "medium", "high", "xhigh", "max", "ultracode"],
          "submodel_efforts": {"claude-haiku-4-5": ["low", "medium", "high", "max"]},
          "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh"}, "retiring": {"claude-opus-5": -2}}
DEEPSEEK = {"id": "deepseek-api", "interface": "api", "api": {"model": "deepseek-flash"}, "cli_model": None,
            "submodels": ["deepseek-flash", "deepseek-v4-pro"],
            "efforts": ["none", "minimal", "low", "medium", "high", "xhigh", "max"],
            "effort_aliases": {"minimal": "low", "medium": "high", "xhigh": "high"}, "effort_vendor_default": "high",
            "submodel_labels": {"deepseek-flash": "DeepSeek Flash (V4.1)", "deepseek-v4-pro": "deepseek-V4-PRO"}}
AGY = {"id": "antigravity", "interface": "cli", "cli_model": "Gemini 3.6 Flash", "efforts": [],
       "submodels": ["Gemini 3.8 Flash", "Gemini 3.6 Flash"],
       "submodel_efforts": {"Gemini 3.8 Flash": ["high", "medium", "low"], "Gemini 3.6 Flash": ["high", "low"]}}
KIMI = {"id": "kimi", "cli_model": "kimi-code/kimi-for-coding", "efforts": ["low", "high", "max"],
        "submodels": ["kimi-code/kimi-for-coding", "kimi-code/kimi-for-coding-highspeed"],
        "submodel_efforts": {"kimi-code/kimi-for-coding-highspeed": []},
        "dynamic_workflow": {"effort": "swarm", "axis": "toggle"}}


def test_model_info_reads_the_new_keys_and_old_rows_alike():
    ds = M.model_info(DEEPSEEK)
    assert ds.running_default == "deepseek-flash"                      # api 는 api.model
    assert ds.aliases == {"minimal": "low", "medium": "high", "xhigh": "high"} and ds.vendor_default == "high"
    assert ds.label("deepseek-flash") == "DeepSeek Flash (V4.1)" and ds.label("deepseek-v4-pro") == "deepseek-v4-pro"
    cc = M.model_info(CLAUDE)
    assert cc.running_default == "claude-fable-5-1" and cc.retired == ("claude-opus-5",)
    assert cc.dynamic_effort == "ultracode" and M.model_info(KIMI).dynamic_effort == ""   # 켜고 끄는 축은 강도가 아니다
    # 옛 서버의 행 — 새 키가 없다
    old = M.model_info({k: v for k, v in DEEPSEEK.items() if k not in ("effort_aliases", "effort_vendor_default")})
    assert old.aliases == {} and old.vendor_default == "" and len(old.efforts) == 7
    assert M.model_info(None) is None and M.model_info({"efforts": []}) is None


@pytest.mark.parametrize("entry,picked,engine_sub,mode,basis,allowed", [
    # 고른 서브모델이 이긴다 — 그 서브모델의 목록(열쇠가 있으면)
    (CLAUDE, "claude-haiku-4-5", "claude-opus-5-5", "inherit", "claude-haiku-4-5", ["low", "medium", "high", "max"]),
    # 다음은 에이전트의 engine.submodel
    (DEEPSEEK, None, "deepseek-v4-pro", "isolated", "deepseek-v4-pro", DEEPSEEK["efforts"]),
    # 격리 모드는 카탈로그가 실제로 돌리는 기본(cli_model · api.model)으로 읽는다
    (AGY, None, None, "isolated", "Gemini 3.6 Flash", ["high", "low"]),
    (DEEPSEEK, None, None, "isolated", "deepseek-flash", DEEPSEEK["efforts"]),
    # 상속 모드는 서브모델을 안 적으면 벤더 자기 설정으로 돈다 — 기본을 짐작하지 않고 행 전체의 목록(agy 는 빈 목록).
    # 모드를 모를 때도 짐작하지 않는다(로스터 줄을 읽을 때 이미 정해 두므로 여기 오지 않는다)
    (AGY, None, None, "inherit", "", []),
    (AGY, None, None, None, "", []),
    (CLAUDE, None, None, "inherit", "", CLAUDE["efforts"]),
    # 열쇠가 있으면 빈 목록이라도 그것이다(행의 efforts 로 떨어지지 않는다)
    (KIMI, "kimi-code/kimi-for-coding-highspeed", None, "inherit", "kimi-code/kimi-for-coding-highspeed", []),
    # 목록의 첫 서브모델로 떨어지지 않는다 — 실행 기본이 없으면 행 전체의 목록
    ({"id": "x", "submodels": ["a", "b"], "submodel_efforts": {"a": ["low"]}, "efforts": ["high"]},
     None, None, "isolated", "", ["high"]),
])
def test_the_effort_basis_is_one_rule(entry, picked, engine_sub, mode, basis, allowed):
    info = M.model_info(entry)
    got = M.effort_basis(info, picked, engine_submodel=engine_sub, harness_mode=mode)
    assert got == basis and M.allowed_efforts(info, got) == allowed
    assert M.allowed_efforts(None, "a") == []
    # 서버의 같은 규칙(실행 게이트가 쓰는 것)과 같은 답 — 서버는 engine.submodel 을 부르는 쪽이 합쳐 넘긴다
    from backend import single

    assert single.allowed_efforts(entry, picked or engine_sub, harness_mode=mode) == allowed


def test_submodel_choices_prefer_the_roster_list_and_drop_retired_and_agent_default():
    cc = M.model_info(CLAUDE)
    assert M.submodel_choices(cc) == ["claude-fable-5-1", "claude-opus-5-5", "claude-haiku-4-5"]   # 은퇴한 opus-5 는 뺀다
    assert M.submodel_choices(M.model_info(DEEPSEEK), ("deepseek-v4-pro",)) == ["deepseek-v4-pro"]
    assert M.submodel_choices(M.model_info({"id": "oc", "submodels": ["agent-default"]})) == []
    assert M.submodel_choices(None) == [] and M.submodel_choices(None, ("a", "a", "b")) == ["a", "b"]


def test_visible_efforts_hide_aliases_unless_they_are_the_current_value():
    levels, aliases = DEEPSEEK["efforts"], DEEPSEEK["effort_aliases"]
    assert M.visible_efforts(levels, aliases) == ["none", "low", "high", "max"]
    assert M.visible_efforts(levels, aliases, "medium") == ["none", "low", "medium", "high", "max"]
    assert M.visible_efforts(["low", "high"], {}) == ["low", "high"]


CHOICES = [M.Choice("0", "Codex · gpt-5.6-terra", "gpt-5.6-terra", "codex"),
           M.Choice("1", "Reviewer · gpt-5.6-terra", "gpt-5.6-terra", "research_reviewer_demo"),
           M.Choice("2", "Claude Code · claude-sonnet-5", "claude-sonnet-5", "claude"),
           M.Choice("3", "Kimi · kimi-code/k3", "kimi-code/k3", "kimi", disabled=True, reason="not signed in")]


@pytest.mark.parametrize("query,hit,ambiguous,clear", [
    ("codex:gpt-5.6-terra", "0", (), False),                 # agent:submodel — 같은 짝이 두 에이전트에 있을 때 가른다
    ("  CODEX:GPT-5.6-TERRA ", "0", (), False),              # 대소문자·앞뒤 빈칸
    ("gpt-5.6-terra", None, ("0", "1"), False),              # 정확히 둘 — 고르지 않고 후보를 돌려준다
    ("gpt", None, ("0", "1"), False),                        # 머리가 둘
    ("claude", "2", (), False),                              # 머리가 맞는 것이 한 줄뿐
    ("sonnet", "2", (), False),                              # 부분
    ("k3", "3", (), False),                                  # 막힌 줄만 맞았다 — 돌려주고(이유를 말하게) 고르지는 부르는 쪽이 막는다
    ("default", None, (), True), ("Auto", None, (), True), ("own", None, (), True),
    ("zzz", None, (), False), ("", None, (), False),
])
def test_match_choice_exact_then_prefix_then_substring(query, hit, ambiguous, clear):
    m = M.match_choice(query, CHOICES)
    assert (m.hit.key if m.hit else None, tuple(c.key for c in m.ambiguous), m.clear) == (hit, ambiguous, clear)


def test_match_choice_prefers_the_live_row_and_a_real_name_over_a_clear_word():
    live = [M.Choice("a", "A · m1", "m1", "a", disabled=True, reason="x"), M.Choice("b", "B · m1", "m1", "b")]
    assert M.match_choice("m1", live).hit.key == "b"                 # 가용한 것이 하나뿐이면 그것
    named = [M.Choice("auto", "auto", "auto"), M.Choice("low", "low", "low")]
    assert M.match_choice("auto", named).hit.key == "auto"          # 정확한 이름이 지우는 말보다 먼저다


@pytest.mark.parametrize("query,hit,ambiguous,clear", [
    ("high", "high", (), False), ("HI", "high", (), False), ("ma", "max", (), False),
    ("medium", "medium", (), False),                          # 별칭도 받는다(보이지는 않는다)
    ("none", "none", (), False),                              # none 은 진짜 강도다(생각을 끈다)
    ("m", None, ("minimal", "medium", "max"), False),         # 별칭까지 모두에서 유일해야 한다
    ("default", None, (), True), ("auto", None, (), True), ("own", None, (), True),
    ("ultra", None, (), False), ("", None, (), False),
])
def test_match_effort_over_every_accepted_name(query, hit, ambiguous, clear):
    m = M.match_effort(query, DEEPSEEK["efforts"], DEEPSEEK["effort_aliases"])
    assert (m.hit, m.ambiguous, m.clear) == (hit, ambiguous, clear)
    assert M.match_effort("auto", ["auto", "low"]).hit == "auto"


def test_a_remembered_roster_pick_is_fitted_to_the_catalog():
    """새 대화를 열기 전에 기억한 선택을 지금 카탈로그에 맞춘다 — 지금 고를 수 없는 서브모델, 그 뒤의 기준이 받지 않는 강도를 이번 본문에서 빼고 무엇을
    뺐는지 말한다(엔진은 낡은 값을 400 으로 거절한다). 카탈로그 행이 없으면 판정할 근거가 없어 그대로 둔다."""
    cc = M.model_info(CLAUDE)
    claude = M.agents_from([], [{"id": "claude", "name": "Claude Code", "engine": {"model_id": "claude-code"},
                                 "effective_harness_mode": "inherit"}])[0]
    haiku = {"id": "claude-code", "submodel": "claude-haiku-4-5"}
    # 옛 CLI 는 모델을 바꿔도 강도를 남겼다 — haiku 는 xhigh 가 없다
    assert M.reconcile_pick(cc, claude, {"model": haiku, "effort": "xhigh"}) == (
        {"model": haiku, "effort": None}, ["effort xhigh not sent: claude-haiku-4-5 has no xhigh"])
    # 은퇴한 서브모델은 버리고, 강도는 그 뒤의 기준(상속 · 서브모델 없음 = 행 전체의 목록)으로 다시 본다
    assert M.reconcile_pick(cc, claude, {"model": {"id": "claude-code", "submodel": "claude-opus-5"},
                                         "effort": "max"}) == (
        {"model": None, "effort": "max"}, ["model claude-opus-5 dropped: no longer offered"])
    # 동적 워크플로 이름(ultracode)은 Nabla 실행기의 실행 방식이다 - 엔진 대화에는 싣지 않는다(엔진은 400 `effort_not_allowed`)
    assert M.reconcile_pick(cc, claude, {"effort": "ultracode"}) == ({"effort": None}, ["effort ultracode not sent: this model has no ultracode"])
    # 지금 목록에만 없는 서브모델(발견이 아직 못 읽었거나 새 모델에 가렸다)은 이 턴에만 빼고 그렇게 말한다
    assert M.reconcile_pick(cc, claude, {"model": {"id": "claude-code", "submodel": "claude-opus-5-6"}}) == (
        {"model": None}, ["model claude-opus-5-6 not sent: not in the current list"])
    # 로스터가 적은 목록 밖이면 카탈로그에 있어도 고를 수 없다(격리 에이전트의 기준은 engine.submodel)
    ds = M.agents_from([], [{"id": "ds", "engine": {"model_id": "deepseek-api", "submodel": "deepseek-flash",
                                                    "submodels": ["deepseek-flash"]},
                             "effective_harness_mode": "isolated"}])[0]
    pro = {"id": "deepseek-api", "submodel": "deepseek-v4-pro"}
    assert M.reconcile_pick(M.model_info(DEEPSEEK), ds, {"model": pro, "effort": "max"}) == (
        {"model": None, "effort": "max"}, ["model deepseek-v4-pro dropped: no longer offered"])
    # 강도를 받지 않는 기준에 남은 강도(agy 상속 · 서브모델 없음 — 빈 목록)
    agy = M.agents_from([], [{"id": "agy-desk", "engine": {"model_id": "antigravity"},
                              "effective_harness_mode": "inherit"}])[0]
    assert M.reconcile_pick(M.model_info(AGY), agy, {"effort": "high"}) == (
        {"effort": None}, ["effort high not sent: this model takes no reasoning effort"])
    # 맞는 선택은 그대로 · 카탈로그 행이 없으면 그대로(서버도 모르는 모델의 강도는 통과시킨다)
    fine = {"model": haiku, "effort": "max"}
    assert M.reconcile_pick(cc, claude, fine) == (fine, [])
    assert M.reconcile_pick(None, claude, {"effort": "turbo"}) == ({"effort": "turbo"}, [])


def test_only_a_pick_that_cannot_come_back_leaves_the_saved_choice():
    """기억(config/cli.json)에서 지우는 것은 다시 올 수 없는 서브모델뿐이다 — 은퇴했거나 로스터가 적은 목록 밖. 카탈로그
    목록은 발견에 따라 늘고 줄어서, 지금 목록에 없는 서브모델과 받지 않는 강도는 이 턴에서만 빼고 기억은 그대로 둔다."""
    cc = M.model_info(CLAUDE)
    claude = M.agents_from([], [{"id": "claude", "engine": {"model_id": "claude-code"},
                                 "effective_harness_mode": "inherit"}])[0]
    retired = {"model": {"id": "claude-code", "submodel": "claude-opus-5"}, "effort": "xhigh"}
    assert M.lasting_pick(cc, claude, retired) == {"model": None, "effort": "xhigh"}
    for kept in ({"model": {"id": "claude-code", "submodel": "claude-opus-5-6"}, "effort": "high"},     # 목록에만 없다
                 {"model": {"id": "claude-code", "submodel": "claude-haiku-4-5"}, "effort": "xhigh"},  # 강도는 남긴다
                 {"effort": "turbo"}):
        assert M.lasting_pick(cc, claude, kept) == kept
    assert M.lasting_pick(None, claude, retired) == retired                  # 목록이 없으면 판정하지 않는다
    ds = M.agents_from([], [{"id": "ds", "engine": {"model_id": "deepseek-api", "submodels": ["deepseek-flash"]},
                             "effective_harness_mode": "isolated"}])[0]
    outside = {"model": {"id": "deepseek-api", "submodel": "deepseek-v4-pro"}}
    assert M.lasting_pick(M.model_info(DEEPSEEK), ds, outside) == {"model": None}



def test_the_engine_effort_list_leaves_out_the_runners_dynamic_workflow():
    cc = M.model_info(CLAUDE)
    assert M.allowed_efforts(cc, "") == CLAUDE["efforts"]
    assert M.engine_efforts(cc, "") == ["low", "medium", "high", "xhigh", "max"]
    assert M.engine_efforts(cc, "claude-haiku-4-5") == ["low", "medium", "high", "max"]
    assert M.engine_efforts(M.model_info(KIMI), "") == ["low", "high", "max"]          # 켜고 끄는 축은 강도 목록에 없었다
    assert M.engine_efforts(None, "x") == []


def test_a_vendors_own_level_stays_in_the_engine_list_and_in_a_remembered_pick():
    """Codex 의 ultra 는 벤더의 추론 단계 그대로다(`dynamic_workflow.native`) - 엔진도 받는 단계라 `/effort` 목록과 기억한 선택의 복원에 남는다
    (2026-12-13 감사 P2: 목록에서 빠지고 저장한 ultra 가 "not sent" 로 버려졌다). Nabla 실행기의 실행 방식인 이름(claude 의 ultracode)은 전과 같이 뺀다."""
    from _models import load_models
    from backend import single

    real = single.apply_dynamic_workflow(next(row for row in load_models() if row["id"] == "codex"))
    assert real["dynamic_workflow"]["effort"] == "ultra" and real["dynamic_workflow"]["native"] is True
    info = M.model_info(real)
    assert info.dynamic_effort == ""
    top = info.running_default
    assert top == "gpt-6.3-astra" and M.allowed_efforts(info, top)[-2:] == ["ultra", "persistent"]
    assert M.engine_efforts(info, top) == M.allowed_efforts(info, top)            # 엔진 목록에서 아무것도 빠지지 않는다
    assert "ultra" in M.engine_efforts(info, "gpt-6.2-sol") and "ultra" not in M.engine_efforts(info, "gpt-6-luna")
    codex = M.agents_from([], [{"id": "codex", "name": "Codex", "engine": {"model_id": "codex"}, "effective_harness_mode": "inherit"}])[0]
    kept = {"model": {"id": "codex", "submodel": top}, "effort": "ultra"}
    assert M.reconcile_pick(info, codex, kept) == (kept, []) and M.lasting_pick(info, codex, kept) == kept
    luna = {"model": {"id": "codex", "submodel": "gpt-6-luna"}, "effort": "ultra"}   # 그 모델이 받지 않는 단계는 전과 같이 이번 턴에서 뺀다
    assert M.reconcile_pick(info, codex, luna) == ({**luna, "effort": None}, ["effort ultra not sent: GPT-6 Luna has no ultra"])
    # 같은 선언에서 `native` 만 떼면(실행기의 실행 방식) 엔진 목록에서 빠진다 - 가르는 것은 그 표지 하나다
    borrowed = M.model_info({**real, "dynamic_workflow": {k: v for k, v in real["dynamic_workflow"].items() if k != "native"}})
    assert borrowed.dynamic_effort == "ultra" and "ultra" not in M.engine_efforts(borrowed, top)
    assert M.model_info(CLAUDE).dynamic_effort == "ultracode"


def test_resume_tokens_still_read_like_the_task_runner():
    """TUI 는 엔진 대화라 재개 열쇠를 더 쓰지 않는다 - Nabla 실행기에 남은 위임 Task 가 같은 규칙을 쓴다(`tasks.session_token_of`)."""
    assert M.resume_token_from({"node_executions": [{"session_token": "a"}, {"session_token": "b"}]}) == "b"
    assert M.resume_token_from({"node_executions": [{"session_token": "a"}, {}]}) is None
    assert M.resume_token_from(None) is None and M.resume_token_from({"node_executions": "x"}) is None


# ── 기억 ──────────────────────────────────────────────────────────────
def test_cli_state_never_keeps_a_del_pick(tmp_path):
    """Del 은 엔진이 모델 · 강도를 묶는다 — config/cli.json 에는 기본 에이전트의 것만(옛 파일에 Del 의 선택이 있어도 읽지 않는다)."""
    p = tmp_path / "cli.json"
    p.write_text(json.dumps({"models": {"del": {"effort": "high"}, "nabla": {"effort": "low"},
                                        "ds": {"effort": "max"}}}), encoding="utf-8")
    st = M.CliState.load(p)
    assert st.models == {"ds": {"effort": "max"}}
    st.models["del"] = {"effort": "high"}
    st.save(p)
    assert json.loads(p.read_text(encoding="utf-8"))["models"] == {"ds": {"effort": "max"}}


def test_cli_state_round_trip_and_bad_files(tmp_path):
    p = tmp_path / "config" / "cli.json"
    st = M.CliState(folder="C:/repo", models={"ds": {"effort": "high"}})
    for tid in ("a", "b", "a", "c", "d", "e", "f", "g", "h", "i"):
        st.remember(M.Target(M.AGENT, tid, tid))
    assert st.target == {"kind": "agent", "id": "i"} and len(st.recent) == 8
    assert [r["id"] for r in st.recent][:3] == ["i", "h", "g"] and [r["id"] for r in st.recent].count("a") == 1
    st.save(p)
    back = M.CliState.load(p)
    assert (back.target, back.folder, back.models, back.recent) == (st.target, st.folder, st.models, st.recent)
    p.write_text("[1, 2]", encoding="utf-8")
    assert M.CliState.load(p) == M.CliState()
    p.write_text(json.dumps({"target": {"kind": "bogus", "id": "x"}, "folder": 3}), encoding="utf-8")
    assert M.CliState.load(p) == M.CliState()
    assert M.CliState.load(tmp_path / "missing.json") == M.CliState()
