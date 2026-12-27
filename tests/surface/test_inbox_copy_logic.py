"""Inbox · 승인 카드의 글을 정하는 순수 판정 - `frontend/src/lib/inboxCopy.js` 를 node 로 불러 표로 잰다(UI8).

상태 낱말(보고 · Task) · 권한 낱말 · 담당자 · 폴더 · 노드 표 · 도구 승인 카드의 머리 문장 · 비용 승인의 짝 이름 · 결정 실패의 한 줄.
서버 문장은 고치지 않는다 - 화면이 사람 말로 바꾸고 날 원문(id · 해시 · 날 도구 이름)은 접힌 Technical details 에 남는다.

뒤 절은 같은 승인 카드 묶음의 시작 승인 판정(`frontend/src/lib/startApproval.js`)이다 - 어느 Task 가 승인 창에 서는가 · 그 차례 · 서버의 `start_view` 를
조건 블록의 글(에이전트 · 특화 에이전트의 기반 · 모델 · 강도 · 권한 · 폴더 · 요청한 쪽)로 읽기 · Del 의 handoff 카드의 조건.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "inboxCopy.js"
START = REPO_ROOT / "frontend" / "src" / "lib" / "startApproval.js"
EN_DASH = chr(0x2013)          # 이 저장소는 en dash 를 금지한다 - 부정 단언에서도 글자를 소스에 적지 않는다

# 함수면 부르고 상수면 값을 돌려준다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, args]) => {
  const value = mod[name]
  return (typeof value === 'function' ? value(...args) : value) ?? null
})))
"""

ROSTER = [{"id": "codex", "name": "Codex"}, {"id": "claude", "name": "Claude Code"}]
MODELS = [{"id": "claude-api", "submodel_labels": {"claude-sonnet-5": "Sonnet 5"}}]


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls, module=MODULE):
    runner = tmp_path / "inbox-copy.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(module), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_remote_delegation_is_distinct_from_the_local_connection(tmp_path):
    task = {"connection": "pc", "source": {"kind": "remote_mcp", "app": "client.example.test",
                                              "client": "registration", "delegation": "abc123"}}
    label = "Remote MCP · client.example.test · app registration · link abc123"
    assert _js(tmp_path, ("remoteRequester", [task]), ("connectionLabel", [task]),
               ("remoteRequester", [{"source": {"kind": "chat"}}])) == [label, label + " · pc", ""]


def _no_en_dash(value) -> None:
    assert EN_DASH not in json.dumps(value, ensure_ascii=False)


# ── 상태 낱말 ───────────────────────────────────────────────────────────────

def test_report_states_become_words_and_unknown_ones_are_spelled_out(tmp_path):
    out = _js(tmp_path, *[("reportStateWord", [s]) for s in ("unread", "read", "archived", "on_hold", None)])
    assert out == ["Unread", "Read", "Archived", "On Hold", ""]


def test_task_status_words_follow_the_servers_closed_vocabulary_without_new_states(tmp_path):
    cases = [
        ({"status": "requested"}, "Not started"),                                                       # 시작 전 - 거절된 시작이거나 옛 대기 기록
        ({"status": "requested", "source": {"kind": "run_request"}, "approval": {"state": "pending"}}, "Waiting for approval"),
        ({"status": "requested", "cost": {"state": "needs_cost_approval"}}, "Waiting for cost approval"),
        ({"status": "requested", "cost": {"state": "approved"}}, "Not started"),
        ({"status": "rejected"}, "Rejected"),
        ({"status": "withdrawn"}, "Withdrawn"),
        ({"status": "withdrawn", "approval": {"state": "withdrawn", "reason": "expired"}}, "Expired"),    # 기한이 지나 닫힌 요청
        ({"status": "withdrawn", "approval": {"state": "withdrawn", "reason": "team_changed"}}, "Withdrawn"),
        ({"status": "running"}, "Running"),
        ({"status": "waiting"}, "Waiting"),
        ({"status": "completed"}, "Done"),
        ({"status": "failed"}, "Failed"),
        ({"status": "stopped"}, "Stopped"),
        ({"status": "Unavailable"}, "Unavailable"),                                                     # 읽지 못한 Task 의 자리표시
        ({}, ""),
        (None, ""),
    ]
    out = _js(tmp_path, *[("taskStatusWord", [task]) for task, _ in cases])
    assert out == [word for _, word in cases]
    _no_en_dash(out)


# ── 권한 · 폴더 · 서비스 · 연결 ─────────────────────────────────────────────

def test_permission_words_are_plain_and_unknown_values_are_spelled_out(tmp_path):
    out = _js(tmp_path, *[("permissionWord", [v]) for v in ("plan", "edits", "full", "research", "x_y", None)])
    assert out == ["Read-only", "Can edit files", "Full access", "Read-only, delivers findings", "X Y", ""]


def test_folder_label_names_the_folder_and_keeps_the_full_path_for_the_tooltip(tmp_path):
    out = _js(
        tmp_path,
        ("folderLabel", ["proj", "C:\\somewhere\\else"]),                      # 별칭이 이긴다
        ("folderLabel", [None, "C:\\Users\\me\\repo\\"]),
        ("folderLabel", [None, "/home/me/work"]),
        ("folderLabel", [None, None]),
        ("folderLabel", ["", ""]),
    )
    assert out[0] == {"name": "proj", "title": ""}
    assert out[1] == {"name": "repo", "title": "C:\\Users\\me\\repo\\"}
    assert out[2] == {"name": "work", "title": "/home/me/work"}
    assert out[3] == out[4] == {"name": "Scratch folder", "title": ""}


def test_an_approval_card_names_the_folder_and_never_a_run_number(tmp_path):
    out = _js(
        tmp_path,
        ("askedFolder", ["<home>\\jobs\\shop"]),
        ("askedFolder", ["<scratch>\\0f1d83f227fb\\001_claude-code"]),
        ("askedFolder", [None]),
    )
    assert out == [{"name": "shop", "title": "<home>\\jobs\\shop"}, {"name": "a scratch folder", "title": ""}, None]


def test_service_and_connection_lines_drop_the_default_other_and_repeats(tmp_path):
    out = _js(
        tmp_path,
        ("serviceName", ["other"]), ("serviceName", [""]), ("serviceName", ["claude"]), ("serviceName", ["grok-bot"]), ("serviceName", ["my-svc"]),
        ("serviceName", ["constructor"]),                                                              # 상속 속성이 글 대신 함수로 읽히지 않는다
        ("connectionLabel", [{"connection": "desk", "service": "claude"}]),
        ("connectionLabel", [{"connection": "claude", "service": "claude"}]),
        ("connectionLabel", [{"connection": "desk", "service": "other"}]),
        ("connectionLabel", [{"connection": "", "service": "gemini"}]),
    )
    assert out[:6] == ["", "", "Claude", "Grok Bot", "My Svc", "Constructor"]
    assert out[6:] == ["desk · Claude", "claude", "desk", "Gemini"]


def test_a_chat_engine_run_request_names_the_engine_agent_that_asked(tmp_path):
    """채팅 엔진의 팀 실행 요청(D655) - 요청자 칸(`requester`)이 엔진의 것일 때만 `<이름> in Chat` 이다. 이름이 없으면 호출자 id 를 낱말로 풀고(`basic:` 은 뗀다),
    엔진의 요청이 아니면 빈 글이라 부르는 쪽이 개인 에이전트 · 연결 이름으로 넘어간다."""
    engine = {"kind": "engine", "agent": "reviewer", "agent_name": "Code reviewer", "thread": "t-1", "instance": "nabla-reviewer"}
    out = _js(
        tmp_path,
        ("engineRequester", [{"requester": engine}]),
        ("engineRequester", [{"requester": {**engine, "agent": "basic:claudeAgent", "agent_name": ""}}]),
        ("engineRequester", [{"requester": {"kind": "engine"}}]),
        ("engineRequester", [{"requester": {**engine, "kind": "personal"}}]),
        ("engineRequester", [{"connection": "conn-a"}]),
        ("engineRequester", [None]),
    )
    assert out == ["Code reviewer in Chat", "ClaudeAgent in Chat", "An agent in Chat", "", "", ""]
    _no_en_dash(out)


def test_a_chat_engine_run_request_names_its_thread_by_title_not_by_id(tmp_path):
    """엔진의 요청이 나온 스레드는 백엔드가 요청자 칸에 적은 제목(`thread_title`, D657 - `tasks._ENGINE_REQUESTER_FIELDS`)으로 부른다 - 없으면(null · 옛 요청)
    `an engine thread` 이고 스레드 id 는 어디에도 쓰지 않는다(그 id 는 카드의 Technical details 몫이다). 엔진이 몸에 싣는 `threadTitle` 은 Task 에 그 이름으로 남지 않으므로
    읽지 않는다. `engineSource` 는 카드 · 승인 창의 출처 한 줄이다. 엔진의 요청이 아니면 둘 다 빈 글이다."""
    engine = {"kind": "engine", "agent": "basic:claudeAgent", "agent_name": "Claude", "thread": "6f1c2a9e-1b2c-4d3e-8f90-a1b2c3d4e5f6",
              "instance": "claudeAgent"}
    out = _js(
        tmp_path,
        ("engineThread", [{"requester": {**engine, "thread_title": "  Fix the login redirect  "}}]),
        ("engineThread", [{"requester": {**engine, "thread_title": None}}]),
        ("engineThread", [{"requester": engine}]),
        ("engineThread", [{"requester": {**engine, "thread_title": "   "}}]),
        ("engineThread", [{"requester": {**engine, "thread_title": 7}}]),
        ("engineThread", [{"requester": {**engine, "kind": "personal", "thread_title": "Hidden"}}]),
        ("engineThread", [None]),
        ("engineThread", [{"requester": {**engine, "threadTitle": "Body field name"}}]),
        ("engineSource", [{"requester": {**engine, "thread_title": "Fix the login redirect"}}]),
        ("engineSource", [{"requester": {**engine, "thread_title": None}}]),
        ("engineSource", [{"connection": "conn-a"}]),
    )
    assert out[:8] == ["“Fix the login redirect”", "an engine thread", "an engine thread", "an engine thread", "an engine thread", "", "",
                       "an engine thread"]
    assert out[8:] == ["Claude in Chat, in “Fix the login redirect”", "Claude in Chat, in an engine thread", ""]
    assert not any(engine["thread"] in text for text in out)
    _no_en_dash(out)


# ── 담당자 · 노드 ───────────────────────────────────────────────────────────

def test_assignee_names_the_agent_or_team_and_hands_the_raw_id_to_the_details(tmp_path):
    out = _js(
        tmp_path,
        ("assigneeLabel", [{"assignee": {"agent_id": "codex"}}, ROSTER]),
        ("assigneeLabel", [{"assignee": {"agent_id": "my_agent"}}, ROSTER]),                 # 로스터에 없으면 id 를 낱말로
        ("assigneeLabel", [{"assignee": {"team_id": "grok-leads-reviewer"}}, ROSTER, "Grok leads reviewer"]),
        ("assigneeLabel", [{"assignee": {"team_id": "grok-leads-reviewer"}}, ROSTER]),
        ("assigneeLabel", [{}, ROSTER]),
    )
    assert out[0] == {"text": "Codex", "id": "codex", "idLabel": "Agent ID"}
    assert out[1] == {"text": "My Agent", "id": "my_agent", "idLabel": "Agent ID"}
    assert out[2] == {"text": "Grok leads reviewer", "id": "grok-leads-reviewer", "idLabel": "Team ID"}
    assert out[3]["text"] == "Grok Leads Reviewer"
    assert out[4] == {"text": "Unknown", "id": "", "idLabel": ""}


def test_run_request_node_rows_use_the_role_title_and_agent_names(tmp_path):
    out = _js(
        tmp_path,
        ("nodeLabel", [{"id": "reviewer", "role": "Reviewer"}]),
        ("nodeLabel", [{"id": "blk.final_critic"}]),
        ("nodeLabel", [{"id": "worker#2"}]),
        ("nodeAgents", [{"agent": "codex"}, ROSTER]),
        ("nodeAgents", [{"pool": ["codex", "claude"]}, ROSTER]),
        ("nodeAgents", [{"kind": "human"}, ROSTER]),
        ("nodeAgents", [{}, ROSTER]),
    )
    assert out == ["Reviewer", "Final Critic", "Worker 2", "Codex", "Codex, Claude Code", "Person", "—"]


def test_the_servers_permission_note_loses_only_its_raw_key(tmp_path):
    note = "On the nodes in unenforced_nodes the task's permission is not enforced — it may be only asked for in the prompt"
    out = _js(tmp_path, ("plainPermissionNote", [note]), ("plainPermissionNote", ["Plain note about unenforced_nodes only"]), ("plainPermissionNote", [None]))
    assert out[0] == "On some nodes of this team the task's permission is not enforced — it may be only asked for in the prompt"
    assert "unenforced_nodes" not in out[1] and out[1].startswith("Plain note")
    assert out[2] == ""


def test_open_run_label_never_prints_a_run_id(tmp_path):
    out = _js(
        tmp_path,
        ("openRunLabel", [{"run_id": "run_abc123"}, 1]),
        ("openRunLabel", [{"run_id": "run_abc123"}, 3]),                                        # 여럿이어도 시작 시각을 모르면 그냥 Open run
        ("openRunLabel", [{"run_id": "run_abc123", "started_at": "2025-03-15T12:00:00"}, 2]),
    )
    assert out[0] == out[1] == "Open run"
    assert out[2] == "Open run · Mar 15, 2025"                                                  # 날짜는 사람 말(fmtWhen) - 시각이 없는 옛 날짜는 연도까지
    assert not any("run_abc123" in text for text in out)


# ── 도구 승인 카드 ──────────────────────────────────────────────────────────

def test_describe_action_says_what_will_happen_in_plain_words(tmp_path):
    cases = [
        ({"tool": "Bash", "command": "ls"}, [], {"text": "Run a command", "via": ""}),
        ({"tool": "PowerShell"}, [], {"text": "Run a command", "via": ""}),
        ({"tool": "Write"}, [], {"text": "Edit files", "via": ""}),
        ({"tool": "MultiEdit"}, [], {"text": "Edit files", "via": ""}),
        ({"tool": "Read"}, [], {"text": "Read files", "via": ""}),
        ({"tool": "Grep"}, [], {"text": "Search files", "via": ""}),
        ({"tool": "WebFetch"}, [], {"text": "Open a web page", "via": ""}),
        ({"tool": "WebSearch"}, [], {"text": "Search the web", "via": ""}),
        # MCP 도구 - 서버가 있으면 도구 이름이 문장이 되고 서버는 읽을 수 있는 이름으로 따로 선다(내장 표를 거치지 않는다)
        ({"tool": "delete_file", "server": "mock-files", "source": "mcp"}, [], {"text": "Delete file", "via": "Mock Files"}),
        ({"tool": "read", "server": "notes"}, [], {"text": "Read", "via": "Notes"}),
        ({"tool": "publish_report", "source": "mcp"}, [], {"text": "Publish report", "via": ""}),
        ({"tool": "delete_file"}, [], {"text": "Delete file", "via": ""}),                        # 낱말로 풀면 읽히는 이름은 표를 거치지 않는다
        ({"tool": "write_file"}, [], {"text": "Write file", "via": ""}),
        ({"tool": "TodoWrite"}, [], {"text": "Todo write", "via": ""}),
        ({"tool": "Task", "source": "claude"}, [], {"text": "Start a subagent", "via": ""}),
        ({"tool": "Skill", "source": "claude"}, [], {"text": "Use a skill", "via": ""}),
        ({"tool": "mcp__github__create_issue"}, [], {"text": "Create issue", "via": "Github"}),
        ({"tool": "github.create_issue", "source": "codex"}, [], {"text": "Create issue", "via": "Github"}),
        # 이미 문장인 이름은 그대로(ACP 의 제목은 대상까지 말한다)
        ({"tool": "Delete file"}, [], {"text": "Delete file", "via": ""}),
        ({"tool": "Run `npm test`", "kind": "execute", "source": "acp"}, [], {"text": "Run `npm test`", "via": ""}),
        # 도구 이름이 비면 종류가 말한다
        ({"kind": "edit"}, [], {"text": "Edit files", "via": ""}),
        ({}, [], {"text": "Action", "via": ""}),
        # 노드 시작은 권한을 문장에 싣는다
        ({"source": "node", "tool": "Start node", "permission": "full"}, ["node_start"], {"text": "Start with full access", "via": ""}),
        ({"source": "node", "permission": "edits"}, [], {"text": "Start with permission to edit files", "via": ""}),
        ({"permission": "plan"}, ["node_start"], {"text": "Start in read-only mode", "via": ""}),
        ({"source": "node"}, [], {"text": "Start this agent", "via": ""}),
    ]
    out = _js(tmp_path, *[("describeAction", [action, cats]) for action, cats, _ in cases])
    assert out == [want for _, _, want in cases]
    _no_en_dash(out)


def test_an_approval_card_names_each_field_it_sends_in_words(tmp_path):
    rows = [["customer_email", "a@x.example"], ["calendarId", "work"], ["this_step", "Draw it"], ["…", "Too long to show in full"], ["empty", ""], "broken", None]
    out = _js(tmp_path, ("askedRows", [{"arguments": rows}]), ("askedRows", [{}]), ("askedRows", [None]), ("askedRows", [{"arguments": "x"}]))
    assert out == [[["Customer email", "a@x.example"], ["Calendar id", "work"], ["This step", "Draw it"], ["…", "Too long to show in full"]], [], [], []]


def test_action_facts_keep_the_raw_names_for_the_collapsed_details(tmp_path):
    out = _js(
        tmp_path,
        ("actionFacts", [{"tool": "delete_file", "server": "mock-files", "permission": "full", "kind": None, "source": "mcp"}, "Delete file"]),
        ("actionFacts", [{"tool": "Bash", "source": "claude"}, "Run a command"]),
        ("actionFacts", [{"tool": "Delete file"}, "Delete file"]),                              # 화면 글과 같으면 되풀이하지 않는다
        ("actionFacts", [{}, "Action"]),
    )
    assert out[0] == [["Tool", "delete_file"], ["Server", "mock-files"], ["Permission", "full"], ["Source", "mcp"]]
    assert out[1] == [["Tool", "Bash"], ["Source", "claude"]]
    assert out[2] == [] and out[3] == []


# ── 비용 승인 ───────────────────────────────────────────────────────────────

def test_cost_pair_label_names_the_agent_and_the_model_and_the_raw_pair_stays_for_the_details(tmp_path):
    out = _js(
        tmp_path,
        ("pairLabel", [{"agent_id": "codex", "harness": "claude-api", "model": "claude-sonnet-5", "effort": "xhigh"}, ROSTER, MODELS]),
        ("pairLabel", [{"agent_id": "codex", "harness": "codex", "model": "m-1", "effort": "high"}, ROSTER, MODELS]),
        ("pairLabel", [{"agent_id": "e2e-paid", "harness": "e2e-paid", "model": "paid-e2e-1", "effort": ""}, ROSTER, MODELS]),
        ("pairLabel", [{"agent_id": "codex", "harness": "codex", "model": "m-2", "effort": "*"}, ROSTER, MODELS]),
        ("pairLabel", [{}, ROSTER, MODELS]),
        ("pairRaw", [{"agent_id": "codex", "harness": "claude-api", "model": "claude-sonnet-5", "effort": "xhigh"}]),
        ("pairRaw", [{"agent_id": "a", "harness": "b", "model": "c", "effort": ""}]),
    )
    assert out[0] == "Codex · Sonnet 5 · Extra high"
    assert out[1] == "Codex · m-1 · High"
    assert out[2] == "E2e Paid · paid-e2e-1"                                                    # 로스터에 없는 에이전트는 id 를 낱말로
    assert out[3] == "Codex · m-2"                                                              # 강도가 없는 짝의 표지(`*`)는 말하지 않는다
    assert out[4] == "Paid model"
    assert out[5] == "codex / claude-api / claude-sonnet-5 / xhigh"                             # 승인이 묶인 정확한 짝(D320)
    assert out[6] == "a / b / c"


def test_cost_decision_error_adds_what_is_left_today_only_for_the_daily_cap(tmp_path):
    cap = {"message": "Today's spend cap does not have room for this approval", "status": 409, "code": "daily_cap_reached",
           "body": {"daily": {"remaining_usd": 0.2}}}
    expired = {"message": "This approval expired. Ask for the task again", "status": 409, "code": "expired", "body": {}}
    broken = {"message": "boom", "status": 500}
    nodaily = {"message": "Today's spend cap does not have room for this approval", "status": 409, "code": "daily_cap_reached", "body": {}}
    out = _js(tmp_path, *[("costDecisionError", [e]) for e in (cap, expired, broken, nodaily)])
    assert out[0]["line"] == "Today's spend cap does not have room for this approval ($0.20 left today)"
    assert out[0]["detail"].startswith("HTTP 409")                                              # 서버 원문은 접힌 Details 로
    assert out[1]["line"] == "This approval expired. Ask for the task again"                    # 서버 문장이 읽을 만하면 그대로
    assert out[2]["line"] == "The service had a problem" and out[2]["detail"] == "HTTP 500 · boom"
    assert out[3]["line"] == "Today's spend cap does not have room for this approval"          # 남은 몫을 모르면 덧붙이지 않는다
    assert all(len(row["line"]) <= 100 for row in out)


# ── 시작 승인(`startApproval.js`) ───────────────────────────────────────────

BASE = {"id": "claude", "name": "Claude Code", "engine": {"model_id": "claude-cli"}, "provenance": {"source": "harness-catalog"}}
CUSTOM = {"id": "wing-coder", "name": "Wing Coder", "engine": {"model_id": "claude-cli"}, "provenance": {"source": "form", "made_as": "custom"}}
LONE = {"id": "lone", "name": "Lone", "engine": {"model_id": "other-cli"}, "provenance": {"source": "form"}}
CODEX = {"id": "codex", "name": "Codex", "engine": {"model_id": "codex-cli"}, "provenance": {"source": "harness-catalog"}}
START_ROSTER = [BASE, CUSTOM, LONE, CODEX]
START_MODELS = [{"id": "claude-cli", "submodel_labels": {"claude-opus-5-5": "Opus 5.5"}}]
SHOWN = ("agent", "basedOn", "model", "effort", "permission", "askedModel", "askedEffort")


def _task(task_id, created, **over):
    return {"id": task_id, "status": "requested", "approval": {"state": "pending"}, "created_at": created, "updated_at": created, **over}


def _shown(node):
    return tuple(node[key] for key in SHOWN)


def test_the_window_queue_holds_waiting_start_approvals_and_run_requests_oldest_first(tmp_path):
    tasks = [
        _task("task_c", "2026-11-01T10:05:00Z", start_approval=True),
        _task("task_b", "2026-11-01T09:00:00Z", source={"kind": "run_request"}),
        _task("task_a", "2026-11-01T10:05:00Z", start_approval=True),                                   # 같은 시각이면 id 순
        _task("task_d", "2026-11-01T08:00:00Z", start_approval=True, approval={"state": "approved"}),  # 이미 정했다
        _task("task_e", "2026-11-01T08:00:00Z", start_approval=True, status="running"),
        _task("task_f", "2026-11-01T08:00:00Z"),                                                        # 시작 승인이 아닌 시작 전 Task(거절된 시작 · 비용 대기)
        _task("task_g", "2026-11-01T08:00:00Z", source={"kind": "run_request"}, status="rejected", approval={"state": "rejected"}),
    ]
    out = _js(tmp_path, ("approvalQueue", [tasks]), ("approvalQueue", [None]), ("approvalQueue", [{"tasks": tasks}]), module=START)
    assert [t["id"] for t in out[0]] == ["task_b", "task_a", "task_c"]
    assert out[1] == [] and out[2] == []                                                               # 목록이 아닌 응답(옛 서버 · 픽스처의 빈 배열 꼴)은 빈 차례


def test_only_start_approvals_get_the_inbox_card_and_run_requests_keep_their_own(tmp_path):
    start = _task("t1", "x", start_approval=True)
    run = _task("t2", "x", source={"kind": "run_request"})
    both = _task("t3", "x", source={"kind": "run_request"}, start_approval=True)
    loose = _task("t4", "x", start_approval="true")                                                    # 표지는 불리언 참일 때만
    out = _js(tmp_path, *[(name, [t]) for name in ("isStartApproval", "awaitsStart") for t in (start, run, both, loose)], module=START)
    assert out[:4] == [True, False, False, False]
    assert out[4:] == [True, True, True, False]


def test_an_agent_task_reads_as_agent_base_model_effort_permission_folder_and_requester(tmp_path):
    view = {"target": {"kind": "agent", "id": "wing-coder", "name": "Wing Coder"},
            "nodes": [{"id": "solo", "agent_id": "wing-coder", "agent_name": "Wing Coder", "specialized": True, "base_name": "Claude Code",
                       "model": "claude-opus-5-5", "effort": "xhigh", "permission": "edits"}],
            "requested": {"model": "claude-opus-5-5", "effort": "xhigh"}, "workspace": "nabla",
            "requester": {"connection": "codex-desk", "service": "chatgpt", "kind": "local"}}
    defaults = {**view, "nodes": [{**view["nodes"][0], "model": None, "effort": None, "specialized": False}],
                "requested": {"model": "claude-opus-5-5", "effort": "max"}, "workspace": None, "requester": {}}
    nested = {**view, "workspace": "nabla/docs/site"}
    bare = {"target": {"kind": "agent", "id": "my_agent"}, "nodes": [{"id": "solo", "agent_id": "my_agent", "model": "m-9"}]}
    out = _js(tmp_path, *[("startConditions", [v, {"roster": START_ROSTER, "models": START_MODELS}]) for v in (view, defaults, nested, bare)],
              module=START)
    assert (out[0]["kind"], out[0]["name"], out[0]["folder"], out[0]["requester"]) == ("agent", "Wing Coder", {"name": "nabla", "title": ""}, "codex-desk · ChatGPT")
    assert [_shown(n) for n in out[0]["nodes"]] == [("Wing Coder", "Claude Code", "Opus 5.5", "Extra high", "Can edit files", "", "")]
    # 넘기지 않은 모델 · 강도는 그 CLI 의 기본이고, 요청한 쪽이 청한 것과 다르면 청한 것을 같이 말한다
    assert _shown(out[1]["nodes"][0]) == ("Wing Coder", "", "CLI default", "CLI default", "Can edit files", "Opus 5.5", "Max")
    assert out[1]["folder"] == {"name": "Scratch folder", "title": ""} and out[1]["requester"] == ""
    assert out[2]["folder"] == {"name": "nabla/docs/site", "title": ""}                               # 별칭 아래의 하위 폴더도 별칭 꼴 그대로 - 서버는 절대 경로를 싣지 않는다
    # 이름이 없으면 로스터 · id 로 풀고, 모델 행을 모르는 모델은 받은 이름 그대로, 권한이 없으면 그 줄이 없다
    assert (out[3]["name"], _shown(out[3]["nodes"][0])) == ("My Agent", ("My Agent", "", "m-9", "CLI default", "", "", ""))
    _no_en_dash(out)


def test_a_team_reads_one_row_per_node_with_role_titles_and_never_an_asked_line(tmp_path):
    view = {"target": {"kind": "team", "id": "grok-leads", "name": "Grok leads reviewer"},
            "nodes": [{"id": "writer", "agent_id": "codex", "agent_name": "Codex", "specialized": False, "base_name": None,
                       "model": None, "effort": "high", "permission": "edits"},
                      {"id": "reviewer", "agent_id": "wing-coder", "agent_name": "Wing Coder", "specialized": True, "base_name": "Claude Code",
                       "model": "claude-opus-5-5", "effort": None, "permission": "plan"}],
            "requested": {"model": "something-else", "effort": "max"}, "workspace": "nabla",
            "requester": {"connection": "grok-bot-test", "service": "grok-bot", "kind": "personal"}}
    out = _js(tmp_path, ("startConditions", [view, {"roster": START_ROSTER, "models": START_MODELS, "labels": {"reviewer": "Reviewer"}}]),
              module=START)[0]
    assert (out["kind"], out["name"], out["requester"]) == ("team", "Grok leads reviewer", "grok-bot-test · Grok Bot")
    assert [(n["label"], *_shown(n)) for n in out["nodes"]] == [
        ("Writer", "Codex", "", "CLI default", "High", "Can edit files", "", ""),
        ("Reviewer", "Wing Coder", "Claude Code", "Opus 5.5", "CLI default", "Read-only", "", ""),
    ]


def test_a_node_that_may_hand_off_names_who_can_take_it(tmp_path):
    """리더가 실행 중에 다른 에이전트에게 넘길 수 있는 노드 - 승인 창이 그 이름을 보인다. 모르는 id 는 낱말로 푼다."""
    view = {"target": {"kind": "team", "id": "grok-leads", "name": "Grok leads reviewer"},
            "nodes": [{"id": "writer", "agent_id": "codex", "agent_name": "Codex", "pool": ["codex", "unknown-agent"], "permission": "plan"},
                      {"id": "reviewer", "agent_id": "codex", "agent_name": "Codex", "permission": "plan"}]}
    out = _js(tmp_path, ("startConditions", [view, {"roster": START_ROSTER, "models": START_MODELS}]), module=START)[0]
    assert [n["pool"] for n in out["nodes"]] == ["Codex, Unknown Agent", ""]


def test_a_view_that_cannot_be_read_gives_no_conditions(tmp_path):
    node = {"id": "solo", "agent_id": "codex"}
    views = [None, {}, {"target": {"kind": "agent"}}, {"target": {"kind": "robot"}, "nodes": [node]},
             {"target": {"kind": "agent"}, "nodes": []}, {"target": {"kind": "team"}, "nodes": "solo"},
             {"target": {"kind": "agent"}, "nodes": [None, "x"]}]
    out = _js(tmp_path, *[("startConditions", [v, {}]) for v in views], module=START)
    assert out == [None] * len(views)


def test_a_specialized_agent_names_the_installed_agent_it_runs_on(tmp_path):
    out = _js(tmp_path, *[("baseAgentName", [a, START_ROSTER]) for a in (CUSTOM, BASE, LONE, {"id": "bare", "name": "Bare"}, None)], module=START)
    assert out == ["Claude Code", "", "", "", ""]                                                       # 기반 자신 · 기반이 없는 등록 · 엔진이 없는 등록은 말하지 않는다


def test_a_handoff_opens_the_cli_with_its_own_default_model_and_effort(tmp_path):
    out = _js(tmp_path, ("handoffConditions", ["Wing Coder", CUSTOM, START_ROSTER]), ("handoffConditions", ["Codex", CODEX, START_ROSTER]),
              module=START)
    assert (out[0]["kind"], out[0]["folder"], out[0]["requester"]) == ("agent", None, "")                 # 폴더 · 승인 줄은 카드가 스스로 그린다
    assert _shown(out[0]["nodes"][0]) == ("Wing Coder", "Claude Code", "CLI default", "CLI default", "", "", "")
    assert _shown(out[1]["nodes"][0]) == ("Codex", "", "CLI default", "CLI default", "", "", "")


def test_a_side_chat_handoff_shows_what_its_first_turn_runs_on(tmp_path):
    picked = {"submodel": "claude-opus-5-5", "effort": "xhigh"}
    out = _js(tmp_path, ("handoffConditions", ["Wing Coder", CUSTOM, START_ROSTER, picked, START_MODELS]),
              ("handoffConditions", ["Wing Coder", CUSTOM, START_ROSTER, {"submodel": "", "effort": ""}, START_MODELS]), module=START)
    assert _shown(out[0]["nodes"][0]) == ("Wing Coder", "Claude Code", "Opus 5.5", "Extra high", "", "", "")
    assert _shown(out[1]["nodes"][0]) == ("Wing Coder", "Claude Code", "CLI default", "CLI default", "", "", "")   # 모델을 안 보내는 칸은 터미널과 같다


FOCUS_HOLD = REPO_ROOT / "frontend" / "src" / "lib" / "focusHold.js"

# 가짜 대상(addEventListener · removeEventListener)과 가짜 시계로 쥐기 · 넘겨받기의 경우를 하나씩 돌린다
HOLD_RUNNER = r"""
import { pathToFileURL } from 'node:url'
const { createFocusHold } = await import(pathToFileURL(process.argv[2]).href)
function rig() {
  const listeners = []
  const timers = new Map()
  let next = 1
  const target = {
    addEventListener: (type, fn, opts) => listeners.push({ type, fn, capture: !!(opts && opts.capture) }),
    removeEventListener: (type, fn) => { const i = listeners.findIndex((l) => l.type === type && l.fn === fn); if (i >= 0) listeners.splice(i, 1) },
  }
  const hold = createFocusHold({ target, ms: 10000,
    setTimer: (fn, ms) => { const id = next++; timers.set(id, { fn, ms }); return id },
    clearTimer: (id) => { timers.delete(id) } })
  const fire = (type, event) => { for (const l of [...listeners]) if (l.type === type) l.fn(event) }
  const tick = () => { for (const [id, t] of [...timers]) { timers.delete(id); t.fn() } }
  const state = () => ({ listeners: listeners.map((l) => `${l.type}:${l.capture ? 'capture' : 'bubble'}`).sort(), timers: [...timers.values()].map((t) => t.ms) })
  return { hold, fire, tick, state }
}
const out = {}
{ const r = rig(); r.hold.hold('row'); out.held = r.state(); out.claimed = r.hold.claim(); out.afterClaim = r.state(); out.again = r.hold.claim() }
{ const r = rig(); r.hold.hold('row'); r.fire('keydown', { repeat: false }); out.afterKey = [r.hold.claim(), r.state()] }
{ const r = rig(); r.hold.hold('row'); r.fire('keydown', { repeat: true }); out.afterRepeat = [r.hold.claim(), r.state()] }
{ const r = rig(); r.hold.hold('row'); r.fire('pointerdown', {}); out.afterPointer = [r.hold.claim(), r.state()] }
{ const r = rig(); r.hold.hold('row'); r.tick(); out.afterTimeout = [r.hold.claim(), r.state()] }
{ const r = rig(); r.hold.hold('a'); r.hold.hold('b'); out.replaced = [r.state(), r.hold.claim(), r.state()] }
{ const r = rig(); out.empty = r.hold.claim() }
process.stdout.write(JSON.stringify(out))
"""


def test_a_held_focus_spot_waits_for_a_late_list_and_goes_on_the_next_press(tmp_path):
    """Inbox 보고 목록의 포커스 쥐기(`frontend/src/lib/focusHold.js`, #400 · #402) - 받을 목록이 늦게 서면 자리를 쥐고, 사람의 다음 키 · 누르기나 시간이 다하면 버린다.
    꾹 누른 키의 자동 반복은 새 동작이 아니라 버리지 않는다. 사건과 시계를 가짜로 주므로 시간 창에 기대지 않는다 - 버리는 듣기를 걷으면 이 시험이 반드시 빨갛다."""
    runner = tmp_path / "focus-hold.mjs"
    runner.write_text(HOLD_RUNNER, encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(FOCUS_HOLD)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    holding = {"listeners": ["keydown:capture", "pointerdown:capture"], "timers": [10000]}
    idle = {"listeners": [], "timers": []}
    assert out["held"] == holding                                                     # window 의 capture 단계에서 듣고 10초 시계를 건다
    assert out["claimed"] == "row" and out["afterClaim"] == idle and out["again"] is None   # 받은 쪽이 가져가면 듣기 · 시계를 걷는다
    assert out["afterKey"] == [None, idle]                                            # 다음 키는 새로 고른 포커스다
    assert out["afterRepeat"] == ["row", idle]                                        # 자동 반복은 버리지 않는다
    assert out["afterPointer"] == [None, idle]
    assert out["afterTimeout"] == [None, idle]
    assert out["replaced"] == [holding, "b", idle]                                     # 새 자리가 옛 듣기를 걷는다
    assert out["empty"] is None
