"""Chat 턴의 한 줄 진행 글과 답 꼬리 · 거절 힌트 — `frontend/src/lib/chatStatus.js` 의 순수한 부분을 node 로 불러 사건 → 글 표로 잰다.

Chat 은 대화다(ui-overhaul PRD §7). 턴 하나의 진행은 답 아래의 접힌 **한 줄 글**이 말하고(D639), 그 글의 낱말 표가 `chatStatus.js` 한 곳에 있다.
화면은 시계(초)만 쥐고 글은 이 표에서 나오므로, 경계(2초 / 3초)와 상태 결정 순서를 여기서 잠근다. 일반적인 `Thinking…` 은 없다(D639, 20:13 KST 지시).

1. 시작 — `Starting engine…` 은 3초부터 `Starting {이름}…`, 이름이 비면 그대로. 재개는 `Resuming…`.
2. 노드가 떴는데 보일 줄이 없으면 `Working…` — `Thinking` 낱말은 어디에도 없다.
3. 도구 — 이름을 붙여 쓴 소문자로 맞대는 표(대소문자 · `mcp__서버__도구` 접두 · 대상 없는 쓰기). 폴백도 날 도구 id 를 흘리지 않는다.
4. 상태 결정 순서 — 승인 대기 > 시작 전(starting · resuming) > 노드 둘 이상의 구조(team) > 마지막 출력이 도구 · 쓰기(tool) > working.
   접힌 줄(workLine)은 그 위에 지금 하는 일(activity — 도는 도구면 `Running` + 그 CLI 꼴의 줄)을 얹는다.
5. 날 id 0 — 노드 id(`n_7f3a`)나 `mcp__` 접두가 어떤 출력에도 새지 않는다.
6. 거절 힌트 · 꼬리 · Details 칸 · JSON 키 · 값 목록. 오류 한 줄(C6)은 UI1 의 공용 `lib/errorText.js` 가 내고 그 시험은 test_error_text_logic.py 에 있다.

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import re
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
CHAT_STATUS = LIB / "chatStatus.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args) ?? null)))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    """chatStatus.js 의 함수를 차례로 부른 결과 — calls 는 (함수 이름, [인자…])."""
    node = _node()
    runner = tmp_path / "chat-status.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(CHAT_STATUS), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


# ── 사건 모양(백엔드가 내는 그대로) ──────────────────────────────────────────────
def start(node, **extra):
    return {"event": "node_start", "node": node, **extra}


def end(node, status="ok"):
    return {"event": "node_end", "node": node, "status": status}


def out(node, kind, **extra):
    return {"event": "node_output", "node": node, "kind": kind, **extra}


def structure(*nodes):
    """노드 = id 또는 (id, 제목). 엣지는 판정에 쓰이지 않는다."""
    return {"graph": {"nodes": [{"id": n[0], "role": {"title": n[1]}} if isinstance(n, tuple) else {"id": n} for n in nodes]}}


def run_start(*nodes):
    return {"event": "run_start", "structure": structure(*nodes)}


def permission(node, approval_id="a1"):
    return {"event": "permission_required", "node": node, "approval": {"id": approval_id, "node": node, "state": "pending"}}


def status(events, **kw):
    return ("turnStatus", [{"events": events, **kw}])


# ── 1·2. 시작 · 재개 · 생각의 글과 경계 ─────────────────────────────────────────
STARTING = [
    # (에이전트 이름, 초, 글)
    ("Claude", 0, "Starting engine…"),
    ("Claude", 2, "Starting engine…"),
    ("Claude", 3, "Starting Claude engine…"),
    ("Claude", 90, "Starting Claude engine…"),
    ("", 9, "Starting engine…"),
    (None, 9, "Starting engine…"),
    ("   ", 9, "Starting engine…"),
]


def test_starting_text_switches_on_its_boundary_and_no_thinking_word_is_left(tmp_path):
    got = _js(tmp_path, *[("startingText", [name, secs]) for name, secs, _ in STARTING])
    assert got == [text for *_x, text in STARTING]
    # 일반적인 `Thinking…` · `Thinking · 12s` 는 없다(D639) — 그 글을 내던 함수 · 상수도 모듈에 없다. 주석은 뺀다(까닭을 적는 글에는 그 낱말이 나온다)
    code = re.sub(r"/\*.*?\*/", "", CHAT_STATUS.read_text(encoding="utf-8"), flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    assert "Thinking" not in code and "thinkingText" not in code and "CLOCK_AFTER_SECONDS" not in code


ELAPSED = [
    # (초, 기본, compact)
    (-5, "0s", "0s"),
    (0, "0s", "0s"),
    (59, "59s", "59s"),
    (59.9, "59s", "59s"),
    (60, "1m 0s", "1m"),
    (5 * 60 + 7, "5m 7s", "5m"),
    (59 * 60 + 59, "59m 59s", "59m"),
    (3600, "1h 0m", "1h 0m"),
    (3 * 3600 + 5 * 60 + 12, "3h 5m", "3h 5m"),
    (23 * 3600 + 59 * 60 + 59, "23h 59m", "23h 59m"),
    (24 * 3600, "1d 0h", "1d 0h"),
    (2 * 86400 + 3 * 3600, "2d 3h", "2d 3h"),
    (2 * 86400 + 3 * 3600 + 59 * 60 + 59, "2d 3h", "2d 3h"),
]


def test_elapsed_text_uses_hours_and_days_past_an_hour(tmp_path):
    """한 시간 아래는 지금과 같고, 한 시간부터는 시·분, 하루부터는 일·시다. compact 는 1분 이상 한 시간 아래에서 초를 뺀다."""
    calls = (
        [("elapsedText", [s]) for s, _, _ in ELAPSED]
        + [("elapsedText", [s, {"compact": True}]) for s, _, _ in ELAPSED]
        + [("elapsedText", [None]), ("elapsedText", ["bad"]), ("elapsedText", [5 * 60 + 7, 1])]
    )
    got = _js(tmp_path, *calls)
    n = len(ELAPSED)
    assert got[:n] == [plain for _, plain, _ in ELAPSED]
    assert got[n:2 * n] == [short for _, _, short in ELAPSED]
    assert got[2 * n:] == ["0s", "0s", "5m 7s"]


def test_the_status_line_walks_from_starting_to_thinking_to_a_tool(tmp_path):
    """한 턴의 바탕 줄: 보냄 → (3초) 이름이 붙는다 → 첫 노드(보일 줄 없음) → 도구 → 다시 생각(보일 줄 없음). 시계는 글에 붙지 않는다."""
    walk = [
        status([], agentName="Claude", seconds=0),
        status([], agentName="Claude", seconds=3),
        status([run_start("agent"), start("agent")], seconds=0),
        status([run_start("agent"), start("agent")], seconds=12),
        status([start("agent"), out("agent", "tool", tool="Bash", target="ls")], seconds=40),
        status([start("agent"), out("agent", "tool", tool="Bash"), out("agent", "think", text="hmm")], seconds=4),
    ]
    got = _js(tmp_path, *walk)
    assert got == [
        {"kind": "starting", "text": "Starting engine…"},
        {"kind": "starting", "text": "Starting Claude engine…"},
        {"kind": "working", "text": "Working…"},
        {"kind": "working", "text": "Working…"},
        {"kind": "tool", "text": "Running a command"},          # 바탕 표의 낱말 — 화면의 줄은 workLine 이 `Running` + 그 CLI 꼴의 줄로 덮는다
        {"kind": "working", "text": "Working…"},
    ]


def test_resuming_only_before_a_node_starts(tmp_path):
    got = _js(tmp_path,
              status([], pendingKind="resuming", agentName="Claude", seconds=30),
              status([start("agent")], pendingKind="resuming", seconds=30),
              status([], pendingKind="starting", agentName="Claude", seconds=1))
    assert got == [
        {"kind": "resuming", "text": "Resuming…"},          # 재개는 이름 · 초를 붙이지 않는다
        {"kind": "working", "text": "Working…"},            # 첫 노드가 시작하면 재개도 일하는 중이다
        {"kind": "starting", "text": "Starting engine…"},
    ]


# ── 3. 도구 한 줄 ────────────────────────────────────────────────────────────
TOOLS = [
    # (사건, 글) — 대소문자 · 접두 · 대상 없는 쓰기
    ({"kind": "tool", "tool": "Bash"}, "Running a command"),
    ({"kind": "tool", "tool": "bash"}, "Running a command"),
    ({"kind": "tool", "tool": "shell", "target": "ls -la"}, "Running a command"),
    ({"kind": "tool", "tool": "exec_command"}, "Running a command"),
    ({"kind": "tool", "tool": "ExecCommand"}, "Running a command"),
    ({"kind": "tool", "tool": "Read"}, "Reading files"),
    ({"kind": "tool", "tool": "read_file"}, "Reading files"),
    ({"kind": "tool", "tool": "ReadFile"}, "Reading files"),
    ({"kind": "tool", "tool": "Glob"}, "Reading files"),
    ({"kind": "tool", "tool": "GREP"}, "Reading files"),
    ({"kind": "tool", "tool": "list_files"}, "Reading files"),
    ({"kind": "tool", "tool": "search_files"}, "Reading files"),
    ({"kind": "tool", "tool": "read_9"}, "Reading files"),
    ({"kind": "tool", "tool": "WebSearch"}, "Searching the web"),
    ({"kind": "tool", "tool": "web_search"}, "Searching the web"),
    ({"kind": "tool", "tool": "WebFetch"}, "Searching the web"),
    ({"kind": "tool", "tool": "search_web"}, "Searching the web"),
    # 쓰기는 종류가 write 이거나 쓰기 계열 이름이다 — 폴더 없이 마지막 조각만
    ({"kind": "write", "tool": "Edit", "target": "C:\\work\\repo\\src\\app.py"}, "Editing app.py"),
    ({"kind": "write", "tool": "patch", "target": "/home/me/proj/README.md"}, "Editing README.md"),
    ({"kind": "tool", "tool": "Write", "target": "notes/todo.txt"}, "Editing todo.txt"),
    ({"kind": "tool", "tool": "MultiEdit", "target": "a/b/c.js"}, "Editing c.js"),
    ({"kind": "tool", "tool": "apply_patch", "target": "x/y.go"}, "Editing y.go"),
    ({"kind": "write", "tool": "Edit"}, "Editing files"),                       # 대상이 없다
    ({"kind": "write", "tool": "Edit", "target": ""}, "Editing files"),
    ({"kind": "write"}, "Editing files"),
    ({"kind": "write", "tool": "patch", "target": "a.py, b.py, c.py"}, "Editing 3 files"),   # 여러 파일은 개수
    ({"kind": "write", "tool": "Edit", "target": "Makefile"}, "Editing Makefile"),           # 종류가 write 면 확장자 없는 이름도 파일이다
    ({"kind": "tool", "tool": "Edit", "target": "Makefile"}, "Editing files"),               # 이름만 보고 쓰기로 고른 줄은 파일처럼 읽힐 때만 이름을 쓴다
    ({"kind": "tool", "tool": "write_stdin", "target": "echo hi"}, "Editing files"),         # 대상이 명령 · 글이면 말하지 않는다
    # 그 밖 — 사람 말 이름(MCP 접두는 마지막 조각만, 구분자는 공백)
    ({"kind": "tool", "tool": "mcp__nabla__memory_search"}, "Using memory search"),
    ({"kind": "tool", "tool": "platform__add_nodes"}, "Using add nodes"),
    ({"kind": "tool", "tool": "memory-search"}, "Using memory search"),
    ({"kind": "tool", "tool": "TodoWrite"}, "Using todo write"),
    ({"kind": "tool", "tool": "codex.server_tool"}, "Using server tool"),
    ({"kind": "tool", "tool": "Run echo hello world and then some more words"}, "Using a tool"),   # 문장 같은 ACP 제목은 이름으로 못 쓴다
    ({"kind": "tool", "tool": "x" * 60}, "Using a tool"),
    ({"kind": "tool", "tool": ""}, "Using a tool"),
    ({"kind": "tool"}, "Using a tool"),
]


def test_the_tool_table_is_case_prefix_and_target_proof(tmp_path):
    got = _js(tmp_path, *[("toolText", [event]) for event, _ in TOOLS])
    assert got == [text for _, text in TOOLS]


def test_the_edit_text_clips_a_long_file_name(tmp_path):
    (text,) = _js(tmp_path, ("toolText", [{"kind": "write", "target": "src/" + "n" * 120 + ".py"}]))
    assert text.startswith("Editing n") and text.endswith("…") and len(text) <= 60


# ── 4. 상태 결정 순서 ────────────────────────────────────────────────────────
TEAM = [run_start(("research", "Researcher"), ("write", "Writer"), ("check", "Checker"), ("final", "Editor"))]


def test_a_team_turn_names_the_latest_role_and_counts_distinct_nodes(tmp_path):
    two_of_four = TEAM + [start("research"), end("research"), start("write")]
    just_after = TEAM + [start("research"), end("research")]                  # 노드 사이의 빈틈 — 마지막 팀 글을 유지한다
    loop_back = TEAM + [start("research"), start("write"), start("check"), start("write"), start("check")]   # 다시 도는 노드는 한 번만
    instances = TEAM + [start("research#1"), start("research#2"), start("research#3")]   # 펼친 인스턴스는 원형 하나
    over = TEAM + [start("research"), start("write"), start("check"), start("final"), start("extra")]       # 구조에 없는 노드가 끼어도 total 을 넘지 않는다
    got = _js(tmp_path, *[status(e, seconds=99) for e in (two_of_four, just_after, loop_back, instances, over)])
    assert got == [
        {"kind": "team", "text": "Writer is working · 2 of 4"},
        {"kind": "team", "text": "Researcher is working · 1 of 4"},
        {"kind": "team", "text": "Checker is working · 3 of 4"},
        {"kind": "team", "text": "Researcher is working · 1 of 4"},
        {"kind": "team", "text": "Extra is working · 4 of 4"},
    ]


def test_the_team_structure_may_come_from_the_argument_or_the_run_start_event(tmp_path):
    events = [start("a"), start("b")]
    struct = structure(("a", "Alpha"), ("b", "Beta"), ("c", "Gamma"))
    got = _js(tmp_path, status(events, structure=struct), status([run_start(("a", "Alpha"), ("b", "Beta"), "c")] + events),
              status(events, structure=structure("only")))
    assert got[0] == {"kind": "team", "text": "Beta is working · 2 of 3"}
    assert got[1] == {"kind": "team", "text": "Beta is working · 2 of 3"}
    assert got[2]["kind"] == "working"            # 노드가 하나뿐인 구조는 혼자 도는 턴이다


def test_a_pending_approval_wins_over_everything_then_gives_the_line_back(tmp_path):
    asking = TEAM + [start("research"), out("research", "tool", tool="Bash"), permission("research")]
    answered = asking + [{"event": "permission_resolved", "node": "research", "approval": {"id": "a1", "state": "allowed"}}]
    got = _js(tmp_path, status(asking, seconds=500), status([permission("agent")], seconds=500, pendingKind="resuming"), status(answered))
    assert got[0] == {"kind": "approval", "text": "Waiting for your approval"}
    assert got[1] == {"kind": "approval", "text": "Waiting for your approval"}    # 시작 전이어도 승인이 먼저다
    assert got[2] == {"kind": "team", "text": "Researcher is working · 1 of 4"}   # 허락하면 원래 글로 돌아온다


def test_a_human_gate_also_reads_as_waiting_for_approval(tmp_path):
    gate = [start("agent"), {"event": "approval_required", "node": "agent", "prompt": "ok?"}]
    (got,) = _js(tmp_path, status(gate))
    assert got == {"kind": "approval", "text": "Waiting for your approval"}


def test_only_the_last_output_decides_tool_or_thinking(tmp_path):
    base = [start("agent")]
    got = _js(tmp_path,
              status(base + [out("agent", "tool", tool="Read")], seconds=30),
              status(base + [out("agent", "tool", tool="Read"), out("agent", "think", text="x")], seconds=30),
              status(base + [out("agent", "write", tool="Edit", target="a/b.py")], seconds=30),
              status(base + [{"event": "node_progress", "node": "agent", "kind": "tool", "tool": "Grep"}], seconds=30),   # 옛 서버의 이름
              status(base + [out("agent", "say", text="hi")], seconds=30))
    assert [g["text"] for g in got] == ["Reading files", "Working…", "Editing b.py", "Reading files", "Working…"]


# ── 4'. 접힌 작업 줄(D639) ───────────────────────────────────────────────────
def work(events=(), **kw):
    return ("workLine", [{"events": list(events), **kw}])


def test_terminal_outcomes_and_command_lifecycle_are_not_claimed_successful(tmp_path):
    cases = [work(done=True, outcome='completed', seconds=12), work(done=True, outcome='stopped', seconds=12),
             work(done=True, outcome='failed', seconds=12), work(done=True, outcome='timeout', seconds=None)]
    got = _js(tmp_path, *cases)
    assert [row['text'] for row in got] == ['Worked for 12s', 'Stopped after 12s', 'Failed after 12s', 'Timed out']
    base = [start('agent')]
    call = {'kind': 'tool', 'tool': 'shell', 'target': 'gh pr list', 'line': 'shell gh pr list'}
    got = _js(tmp_path, work(base, activity={**call, 'pending': True}),
              work(base, activity={**call, 'running': True}),
              work(base, activity={**call, 'outcome': 'completed'}),
              work(base, activity={**call, 'outcome': 'failed'}))
    assert [row['text'] for row in got] == ['Queued gh', 'Running gh', 'Ran gh', 'Failed gh']


def test_the_folded_work_line_shows_what_the_agent_actually_does(tmp_path):
    """모든 턴이 같은 줄이다(D639) — 도는 동안은 실제로 하는 일: 도는 도구는 `Running` + 그 CLI 꼴의 줄(activity), 그 밖에는 가장 최근 줄 자체, 글이 흐르면
    `Answering…`, 보일 줄이 없으면 `Working…`. 경과 초는 글이 아니라 meta 이고, 읽어 주는 글(spoken)은 머리표를 뺀다. 끝나면 `Worked for`."""
    base = [run_start("agent"), start("agent")]
    bash = {"running": True, "line": "● Bash(npm test)", "head": "● Bash(npm test)"}
    read = {"running": False, "line": "● Read(a.md)  ⎿ Read 3 lines", "head": "● Read(a.md)"}
    thought = {"running": False, "line": "✻ then run the check.", "head": ""}
    got = _js(tmp_path,
              work(agentName="Claude", stateSeconds=0, seconds=0),
              work(agentName="Claude", stateSeconds=3, seconds=3),
              work(base, stateSeconds=75, seconds=75),
              work(base + [out("agent", "tool", tool="Bash", target="npm test")], seconds=12, activity=bash),
              work(base + [out("agent", "result", text="a")], seconds=13, activity=read),
              work(base + [out("agent", "think", text="then run the check.")], seconds=13, activity=thought),
              work(base + [out("agent", "think", text="")], seconds=13),
              work(base + [out("agent", "say", text="Here is")], seconds=14, activity=read),
              work(base + [out("agent", "say", text="   ")], seconds=14),
              work(base + [out("agent", "tool", tool="Bash")], seconds=20),
              work(base + [out("agent", "say", text="Here is"), permission("agent")], seconds=30, activity=bash),
              work(TEAM + [start("research"), out("research", "say", text="Notes")], seconds=40),
              work(TEAM + [start("research"), out("research", "tool", tool="Bash")], seconds=41, activity=bash),
              work(done=True, seconds=9.2), work(done=True, seconds=0.3), work(done=True, seconds=125),
              work(done=True, seconds=None), work(done=True, seconds="soon"), work(done=True, seconds=-1))
    pick = [{k: g[k] for k in ("kind", "text", "detail", "meta", "spoken")} for g in got[:13]]
    assert pick == [
        {"kind": "starting", "text": "Starting engine…", "detail": "", "meta": "", "spoken": "Starting engine…"},
        {"kind": "starting", "text": "Starting Claude engine…", "detail": "", "meta": "3s", "spoken": "Starting Claude engine…"},
        {"kind": "working", "text": "Working…", "detail": "", "meta": "1m 15s", "spoken": "Working…"},
        {"kind": "running", "text": "Running", "detail": "Bash(npm test)", "meta": "12s", "spoken": "Running Bash(npm test)"},
        {"kind": "step", "text": "● Read(a.md)  ⎿ Read 3 lines", "detail": "", "meta": "13s", "spoken": "Read(a.md)  ⎿ Read 3 lines"},
        {"kind": "step", "text": "✻ then run the check.", "detail": "", "meta": "13s", "spoken": "then run the check."},
        {"kind": "working", "text": "Working…", "detail": "", "meta": "13s", "spoken": "Working…"},        # 글 없는 생각 표지 — 보일 줄이 없다
        {"kind": "answering", "text": "Answering…", "detail": "", "meta": "14s", "spoken": "Answering…"},
        {"kind": "working", "text": "Working…", "detail": "", "meta": "14s", "spoken": "Working…"},        # 빈 글은 답이 아니다
        {"kind": "working", "text": "Working…", "detail": "", "meta": "20s", "spoken": "Working…"},        # 지금 하는 일이 없는 도구(끝난 실행의 호출) — Running도 영어 동사도 아니다
        {"kind": "approval", "text": "Waiting for your approval", "detail": "", "meta": "30s", "spoken": "Waiting for your approval"},
        {"kind": "team", "text": "Researcher is working · 1 of 4", "detail": "", "meta": "40s", "spoken": "Researcher is working · 1 of 4"},
        {"kind": "team", "text": "Researcher is working · 1 of 4", "detail": "Running Bash(npm test)", "meta": "41s",
         "spoken": "Researcher is working · 1 of 4 · Running Bash(npm test)"},              # 팀도 고른 활동을 읽는다(4차)
    ]
    assert [g["text"] for g in got[13:]] == ["Worked for 9s", "Worked for 1s", "Worked for 2m 5s", "Thought process", "Thought process", "Thought process"]
    assert all(g["kind"] == "done" and g["meta"] == "" for g in got[13:])
    assert not any("Thinking" in g["text"] or "Thinking" in g["spoken"] or "Running a command" in g["text"] for g in got)


@pytest.mark.parametrize("target, expected", [
    ("gh pr list --repo example/private", "Running gh"),
    ('"C:\\Program Files\\Git\\bin\\git.exe" status', "Running git"),
    ("npm test -- --runInBand", "Running npm"),
    ("", "Running a command"),
])
def test_running_command_shows_the_executable_without_its_arguments(tmp_path, target, expected):
    activity = {"running": True, "kind": "tool", "tool": "Bash", "target": target,
                "line": "vendor-specific call line", "head": "vendor-specific call line"}
    [line] = _js(tmp_path, ("workLine", [{"events": [start("agent")], "activity": activity, "seconds": 5}]))
    assert line == {"kind": "running", "text": expected, "detail": "", "meta": "5s", "spoken": expected}
    assert "example/private" not in line["text"] and "runInBand" not in line["text"]


# ── 5. 날 id 0 ───────────────────────────────────────────────────────────────
def test_no_output_carries_a_raw_node_id_or_tool_prefix(tmp_path):
    """노드 id `n_7f3a` · `first`, 도구 `mcp__nabla__memory_search` 가 어떤 줄에도 그대로 새지 않는다(제목이 없는 노드는 에이전트 이름으로 간다)."""
    roster = [{"id": "claude", "name": "Claude Code"}]
    nodes = {"graph": {"nodes": [{"id": "n_7f3a", "agent_ref": "claude"}, {"id": "n_91bc", "agent_ref": "claude"}]}}
    events = [start("n_7f3a"), out("n_7f3a", "tool", tool="mcp__nabla__memory_search"), start("n_91bc")]
    got = _js(tmp_path,
              ("turnStatus", [{"events": events, "structure": nodes, "roster": roster, "seconds": 99}]),
              ("turnStatus", [{"events": events[:2], "seconds": 99}]),
              ("toolText", [events[1]]),
              ("roleTitle", [{"id": "n_7f3a", "agent_ref": "claude"}, roster]),
              ("roleTitle", [{"id": "n_7f3a"}, []]),
              ("roleTitle", [{"id": "first"}, []]),
              ("roleTitle", [{"id": "blk.final_critic", "role": {"title": "  "}}, []]),
              ("roleTitle", [{"id": "writer", "role": {"title": "Chief Writer"}}, []]))
    team, solo, tool, by_agent, no_agent, plain, nested, titled = got
    assert team == {"kind": "team", "text": "Claude Code is working · 2 of 2"}
    assert solo == {"kind": "tool", "text": "Using memory search"}
    assert tool == "Using memory search"
    assert by_agent == "Claude Code"
    assert no_agent == "Agent"                       # 자동 id 도 에이전트도 모르면 날 id 대신 일반 이름
    assert plain == "First"
    assert nested == "Final Critic"
    assert titled == "Chief Writer"
    for text in (team["text"], solo["text"], tool, by_agent, no_agent):
        assert "n_7f3a" not in text and "7f3a" not in text and "mcp__" not in text and "nabla" not in text


# ── 6. 거절 힌트 ──────────────────────────────────────────────────────────────


def test_refusal_hints_name_what_to_do_not_which_chip(tmp_path):
    cases = [("agents", False), ("agents", True), ("model", True), ("model", False), ("model", True, "Auto"), ("model", True, "Fixed · deepseek-flash"), ("effort", True), ("effort", False), ("", False), ("zzz", True), (None, True)]
    got = _js(tmp_path, *[("refusalHintText", list(c)) for c in cases])
    assert got == [
        "Open Agent Hub to register an agent or sign in", "Open Agent Hub to register an agent or sign in",
        "Pick Auto in the model menu", "Pick Auto in the model menu",
        "Pick Auto in the model menu", "Pick Fixed · deepseek-flash in the model menu",      # 메뉴 첫 줄의 지금 이름을 그대로 부른다
        "Pick Default in the model menu",                       # Del 의 강도 거절은 강도 쪽 첫 줄 Default 로 돌아간다
        "Choose another effort in the model menu",              # 로스터 에이전트는 다른 강도를 고른다
        "", "", "",
    ]


# ── 7. 멈춤 · 실패 · 꼬리 ─────────────────────────────────────────────────────
def test_failure_lines_use_conversation_words_not_run(tmp_path):
    statuses = ["stopped", "failed", "timeout", "aborted_budget", "verification_failed", "usage_limited", None]
    got = _js(tmp_path, *[("failureLine", [s]) for s in statuses])
    assert got[0] == {"label": "", "text": "Stopped", "quiet": True}
    assert got[1] == {"label": "", "text": "This turn did not finish", "quiet": False}
    assert got[2] == {"label": "Timed out", "text": "This turn did not finish", "quiet": False}
    assert got[3] == {"label": "Call cap reached", "text": "This turn did not finish", "quiet": False}
    assert got[4] == {"label": "", "text": "The answer is unverified", "quiet": False}
    for line in got:
        assert "run" not in (line["text"] + line["label"]).lower().split() and "Run " not in line["text"]


def test_effort_names_and_the_tail_line(tmp_path):
    efforts = ["low", "medium", "high", "xhigh", "max", "minimal", "none", "ultracode", "", None, "HIGH"]
    tails = [{"model": "Sonnet 5.5", "effort": "high", "seconds": 12}, {"model": "Opus 5.5", "effort": "xhigh", "seconds": 65.4},
             {"model": "", "effort": "", "seconds": 0.2}, {"model": "Sonnet 5.5"}, {"seconds": 7}, {}, {"effort": "max", "seconds": None}]
    got = _js(tmp_path, *[("effortName", [e]) for e in efforts], *[("tailText", [t]) for t in tails],
              ("tailSeconds", [12.4]), ("tailSeconds", [0]), ("tailSeconds", ["x"]), ("tailSeconds", [3599.6]))
    names = got[:len(efforts)]
    assert names == ["Low", "Medium", "High", "Extra high", "Max", "Minimal", "None", "Ultracode", "", "", "High"]
    assert got[len(efforts):len(efforts) + len(tails)] == [
        "Sonnet 5.5 · High · 12s", "Opus 5.5 · Extra high · 1m 5s", "1s", "Sonnet 5.5", "7s", "", "Max"]
    assert got[-4:] == ["12s", "1s", "", "1h 0m"]


# ── 8. Details 의 칸 ─────────────────────────────────────────────────────────
CATALOG = [
    {"id": "claude-code", "submodels": ["claude-opus-5-5", "claude-sonnet-5-5"], "submodel_labels": {"claude-opus-5-5": "Opus 5.5", "claude-sonnet-5-5": "Sonnet 5.5"}},
    {"id": "deepseek-api", "submodels": ["deepseek-v4-pro"], "effort_aliases": {"xhigh": "high"}},
]


def test_a_design_turn_reads_model_effort_and_reason_from_the_routing(tmp_path):
    routing = {"mode": "adaptive", "effort": "xhigh", "effort_source": "default", "note": "Chosen by score",
               "selected": {"agent_id": "deepseek", "model": {"id": "deepseek-api", "submodel": "deepseek-v4-pro"}, "effort_aliases": {"xhigh": "high"}}}
    detail = {"status": "completed", "totals": {"calls": 3, "seconds": 12.4, "tokens": {"total": 12345}, "tokens_complete": True}}
    (got,) = _js(tmp_path, ("turnFacts", [{"routing": routing, "detail": detail, "models": CATALOG}]))
    facts = got["facts"]
    assert got["tail"] == "deepseek-v4-pro · High · 12s"       # 카탈로그가 이름을 주지 않으면 원래 이름 그대로, 별칭 강도는 도는 단계로
    assert facts["mode"] == "adaptive" and facts["modeText"] == "Chosen by score for this turn" and facts["modeNote"] == "Chosen by score"
    assert facts["effort"] == "high"                           # data-effort 는 사람 말이 아니라 이 턴이 쓴 이름이다
    assert facts["effortText"] == "Del's default effort · xhigh runs as high"
    assert facts["model"] == "deepseek-v4-pro" and facts["totals"] == "3 calls · 12.4s · 12.3k tokens"
    assert facts["notes"] == [] and got["hasDetails"] is True


def test_a_del_turn_leaves_the_model_out_of_the_tail_and_the_details(tmp_path):
    """Chat 은 Del 의 실행체를 보이지 않는다(D585 - 입력창의 Del 에 모델 · 강도 알약이 없는 것과 같다). 같은 설계 턴을 `withModel: false` 로 읽으면 꼬리는
    걸린 시간만, Details 는 합계만 말한다 - 모델 · 강도 · 고른 까닭이 없다. 기본값(로스터 에이전트의 턴)은 그대로 말한다."""
    routing = {"mode": "pinned", "effort": "max", "effort_source": "pin",
               "selected": {"agent_id": "claude", "model": {"id": "claude-code", "submodel": "claude-opus-5-5"}}}
    detail = {"status": "completed", "totals": {"calls": 1, "seconds": 8, "tokens": {"total": 400}, "tokens_complete": True}}
    shown, hidden = _js(tmp_path, ("turnFacts", [{"routing": routing, "detail": detail, "models": CATALOG}]),
                        ("turnFacts", [{"routing": routing, "detail": detail, "models": CATALOG, "withModel": False}]))
    assert shown["tail"] == "Opus 5.5 · Max · 8s" and shown["facts"]["effortText"] == "Del's fixed effort"
    assert shown["facts"]["modeText"] == "Del's fixed model (Agent Hub › Providers)" and shown["facts"]["model"] == "Opus 5.5"
    assert hidden["tail"] == "8s"
    gone = ("mode", "modeText", "modeNote", "effort", "effortText", "model", "modelRaw")
    assert {k: hidden["facts"][k] for k in gone} == dict.fromkeys(gone, "")
    assert hidden["facts"]["totals"] == shown["facts"]["totals"] != ""
    assert hidden["hasDetails"] is True
    # 합계도 실패 해설도 없는 Del 턴에는 Details 가 설 칸이 없다 - 꼬리 한 줄도 비어 단추(Copy 등)만 남는다
    (bare,) = _js(tmp_path, ("turnFacts", [{"routing": routing, "detail": {"status": "completed"}, "models": CATALOG, "withModel": False}]))
    assert (bare["tail"], bare["hasDetails"]) == ("", False)
    # 별칭 강도(DeepSeek 의 xhigh 는 high 로 돈다)로 돈 턴도 같다 - 별칭 줄(`xhigh runs as high`)이 강도 줄을 되살리지 않는다(PR #391 Codex 1차 P2)
    alias = {"mode": "adaptive", "effort": "xhigh", "effort_source": "default",
             "selected": {"agent_id": "deepseek", "model": {"id": "deepseek-api", "submodel": "deepseek-v4-pro"}, "effort_aliases": {"xhigh": "high"}}}
    shown, hidden = _js(tmp_path, ("turnFacts", [{"routing": alias, "detail": detail, "models": CATALOG}]),
                        ("turnFacts", [{"routing": alias, "detail": detail, "models": CATALOG, "withModel": False}]))
    assert shown["facts"]["effortText"] == "Del's default effort · xhigh runs as high"
    assert (hidden["tail"], hidden["facts"]["model"], hidden["facts"]["effortText"]) == ("8s", "", "")


def test_a_roster_turn_reads_the_last_call_of_the_record(tmp_path):
    execs = [{"node": "claude-code", "status": "ok", "model": "claude-code", "model_ref": {"id": "claude-code", "submodel": "claude-opus-5-5"}, "effort": "high"}]
    detail = {"status": "completed", "node_executions": execs, "totals": {"calls": 1, "seconds": 4.2, "tokens": {"total": 950}}}
    old = {"status": "completed", "node_executions": [{"node": "solo", "status": "ok", "model": "claude-code", "effort": "max"}],
           "model_resolution": {"solo": "claude-code:claude-sonnet-5-5"}, "totals": {"calls": 1, "seconds": 75}}
    team = {"status": "completed", "totals": {"calls": 2, "seconds": 9},
            "node_executions": [{"node": "a", "status": "ok", "model": "claude-code", "effort": "high"}, {"node": "b", "status": "ok", "model": "deepseek-api"}]}
    no_record = {}
    got = _js(tmp_path, *[("turnFacts", [{"detail": d, "models": CATALOG}]) for d in (detail, old, team, no_record)],
              ("turnFacts", [{"detail": None, "routing": None, "models": None}]))
    assert got[0]["tail"] == "Opus 5.5 · High · 4s" and got[0]["facts"]["mode"] == "" and got[0]["facts"]["totals"] == "1 calls · 4.2s · 950 tokens"
    assert got[1]["tail"] == "Sonnet 5.5 · Max · 1m 15s"       # 옛 기록 — model_resolution 에서 서브모델을 읽는다
    assert got[2]["tail"] == "9s" and got[2]["facts"]["model"] == ""    # 노드가 여럿이면 모델이 갈려 꼬리가 말하지 않는다
    assert got[3]["tail"] == "" and got[3]["hasDetails"] is False
    assert got[4]["hasDetails"] is False


def test_failure_notes_explain_a_stopped_turn_only_in_details(tmp_path):
    nodes = [{"id": "writer", "role": {"title": "Writer"}}, {"id": "checker"}]
    detail = {"status": "failed", "totals": {"calls": 2, "seconds": 3},
              "node_executions": [{"node": "writer", "status": "ok"}, {"node": "checker", "status": "failed", "error": "boom\n  with   detail"},
                                  {"node": "checker", "status": "timeout", "error": "x" * 400}]}
    done = {**detail, "status": "completed"}
    got = _js(tmp_path, ("failureNotes", [detail, nodes, []]), ("failureNotes", [done, nodes, []]), ("failureNotes", [None, nodes, []]))
    assert got[0][0] == {"who": "Checker", "text": "boom with detail"}
    assert len(got[0]) == 2 and got[0][1]["text"].endswith("…") and len(got[0][1]["text"]) <= 280
    assert got[1] == [] and got[2] == []                        # 완료한 턴 · 기록 없음에는 해설이 없다


def test_step_titles_follow_the_structure_and_never_show_a_raw_id(tmp_path):
    nodes = [{"id": "worker", "role": {"title": "Researcher"}}, {"id": "blk.final_critic"}]
    got = _js(tmp_path, ("stepTitle", ["worker", nodes, []]), ("stepTitle", ["worker#2", nodes, []]), ("stepTitle", ["blk.final_critic", nodes, []]),
              ("stepTitle", ["ghost_node", nodes, []]), ("stepTitle", ["worker", [], []]),
              ("stepNode", ["worker#3", nodes]), ("stepNode", ["nope", nodes]))
    assert got[:5] == ["Researcher", "Researcher 2", "Final Critic", "Ghost Node", "Worker"]
    assert got[5]["instance"] == "3" and got[5]["node"]["id"] == "worker" and got[6]["node"] is None


def test_card_helpers_turn_ids_into_words_without_inventing_names(tmp_path):
    roster = [{"id": "claude", "name": "Claude Code"}]
    got = _js(tmp_path,
              ("agentNameOf", [roster, "claude"]), ("agentNameOf", [roster, "my_new_agent"]), ("agentNameOf", [None, ""]),
              ("modelLabelOf", [CATALOG, "claude-code", "claude-opus-5-5"]), ("modelLabelOf", [CATALOG, "claude-code", "unlabelled-model"]),
              ("modelLabelOf", [CATALOG, "claude-code", ""]), ("modelLabelOf", [None, "", ""]),
              ("toolLabels", [["web_search", "mcp__nabla__memory_search", "", "fetchUrl"]]), ("toolLabels", [None]))
    assert got == ["Claude Code", "My New Agent", "", "Opus 5.5", "unlabelled-model", "claude-code", "",
                   ["Web search", "Memory search", "Fetch url"], []]


def test_answer_speakers_read_as_names_never_as_raw_ids(tmp_path):
    """답 머리 줄의 이름(`speakerName`) — 로스터 이름, Del 은 목록이 오기 전에도 Del, TUI 팀의 답(`team:<id>`)은 팀 이름(목록을 모르면 id 를 푼 말), 지운 에이전트도 낱말이다."""
    roster = [{"id": "claude", "name": "Claude Code"}]
    got = _js(tmp_path, ("speakerName", ["claude", roster]), ("speakerName", ["del", []]), ("speakerName", ["first-deepseek-agent", roster]),
              ("speakerName", ["team:review-team", roster]), ("speakerName", ["team:", roster]))
    assert got == ["Claude Code", "Del", "First Deepseek Agent", "Review Team", "Team"]


# ── 9. 노드 출력의 키 · 값 목록 ───────────────────────────────────────────────
def test_json_outputs_become_key_value_rows_with_one_level_of_nesting(tmp_path):
    value = {
        "verdict": "pass", "failed_items": ["a", "b"], "ok": True, "bad": False, "score": 0.5, "none": None, "empty": [], "gone": {},
        "needsReview": {"reason": "too long", "deep": {"x": 1}},
        "items": [{"name": "one", "meta": {"k": "v"}}, {"name": "two"}],
        "long": "z" * 200, "lines": "a\nb\nc\nd",
    }
    (rows,) = _js(tmp_path, ("outputRows", [value]))
    by = {r["label"]: r["cell"] for r in rows}
    assert list(by) == ["Verdict", "Failed items", "Ok", "Bad", "Score", "None", "Empty", "Gone", "Needs review", "Items", "Long", "Lines"]
    assert by["Verdict"] == {"kind": "text", "text": "pass", "long": False}
    assert by["Failed items"] == {"kind": "list", "items": [{"kind": "text", "text": "a", "long": False}, {"kind": "text", "text": "b", "long": False}]}
    assert by["Ok"]["text"] == "Yes" and by["Bad"]["text"] == "No" and by["Score"]["text"] == "0.5"
    assert by["None"]["text"] == "None" and by["Empty"]["text"] == "None" and by["Gone"]["text"] == "None"
    nested = by["Needs review"]
    assert nested["kind"] == "rows" and nested["rows"][0] == {"label": "Reason", "cell": {"kind": "text", "text": "too long", "long": False}}
    assert nested["rows"][1]["label"] == "Deep" and nested["rows"][1]["cell"]["kind"] == "raw"      # 더 깊은 값은 접힌 원문
    assert json.loads(nested["rows"][1]["cell"]["text"]) == {"x": 1}
    items = by["Items"]
    assert items["kind"] == "list" and items["items"][0]["kind"] == "rows"                            # 목록 안의 객체는 한 단계 들여쓴 행
    assert items["items"][0]["rows"][1]["cell"]["kind"] == "raw"                                      # 그 안의 객체는 접힌 원문
    assert by["Long"]["long"] is True and by["Lines"]["long"] is True                                  # 긴 값 · 여러 줄 값은 말줄임 + 펼침


def test_key_labels_parse_json_text_and_ignore_everything_else(tmp_path):
    keys = ["failed_items", "failedItems", "kebab-case-key", "HTTPStatus", "x", "", None, "a__b"]
    texts = ['{"a": 1}', '```json\n{"a": 1}\n```', '  {"a": [1, 2]}  ', '[1, 2]', 'plain words', '{"cut": "of', '', None, '{"a": 1} and more', '"str"']
    got = _js(tmp_path, *[("keyLabel", [k]) for k in keys], *[("parseJsonObject", [t]) for t in texts], ("outputRows", [[1, 2]]), ("outputRows", [None]))
    assert got[:len(keys)] == ["Failed items", "Failed items", "Kebab case key", "Httpstatus", "X", "", "", "A b"]
    parsed = got[len(keys):len(keys) + len(texts)]
    assert parsed == [{"a": 1}, {"a": 1}, {"a": [1, 2]}, None, None, None, None, None, None, None]
    assert got[-2:] == [[], []]


# ── 가드 ─────────────────────────────────────────────────────────────────────
def test_the_tables_above_are_not_empty():
    """빈 입력으로 통과하지 않게 — 읽은 케이스 수의 하한."""
    assert len(STARTING) >= 7 and len(TOOLS) >= 30


def test_the_new_files_keep_the_repo_text_rules():
    """en dash(U+2013) 금지 · 줄 끝 LF — 이 묶음이 새로 쓴 파일이 지킨다. 소스를 훑는 시험이라 읽은 파일 수와 글자 수의 하한을 먼저 잰다."""
    # Chat 의 답 칸 부품(components/chat/*)은 Nabla 의 Chat 화면과 함께 걷었다(D654) - 공용 자리로 옮긴 오류 줄만 남는다
    files = [CHAT_STATUS, REPO_ROOT / "frontend" / "src" / "components" / "ErrorLine.jsx"]
    en_dash = chr(0x2013)
    total = 0
    for path in files:
        raw = path.read_bytes()
        total += len(raw)
        assert b"\r\n" not in raw, f"{path.name}: CRLF"
        assert en_dash not in raw.decode("utf-8"), f"{path.name}: en-dash"
    assert len(files) == 2 and total > 10_000
