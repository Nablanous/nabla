"""Inbox 의 `Agents waiting for you`(TB4, D617)의 화면 판정(`frontend/src/lib/agentsWaiting.js`) - node 로 불러 잰다.

줄은 공용 활동 저장소의 기다리는 노드와 승인 대기열에서만 나오고, 권한 요청은 대기열의 줄 하나로만 센다(레일 Needs you 와 같은 규칙). Inbox 의 수에 더하는 수 ·
`Open in Tasks` 의 ref 가 여기서 정해진다(그 수의 뜻 글을 달던 레일 Inbox 항목은 D660 에서 엔진 사이드바의 줄이 됐다).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = (REPO_ROOT / "frontend" / "src" / "lib" / "agentsWaiting.js").as_uri()
RUNNER = """
import { readFileSync } from 'node:fs'
const [lib, data] = process.argv.slice(2)
const a = await import(lib)
const calls = JSON.parse(readFileSync(data, 'utf-8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => a[fn](...args))))
"""


def js(tmp_path, *calls):
    node = shutil.which("node")
    if node is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    runner = tmp_path / "agents-waiting.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) for c in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), LIB, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def ask(node: str, ask_id: str, kind: str = "question", **extra) -> dict:
    return {"node": node, "ask_id": ask_id, "iteration": 1, "kind": kind, "edge": "a->b" if kind == "review" else None, "role": None,
            "question": "Which database?", "handoff": "", "handoff_chars": 0, "handoff_truncated": False, **extra}


QUESTION = {"run_id": "r1", "node": "ask", "name": "Ask crew", "reason": "awaiting_input", "ask": ask("ask", "a1"), "task_id": "task_" + "0" * 32, "chat_session_id": None}
REVIEW = {"run_id": "r2", "node": "impl", "name": "Review crew", "reason": "awaiting_input", "ask": ask("impl", "b2", "review"), "task_id": None, "chat_session_id": None}
UNREAD = {"run_id": "r3", "node": "hold", "name": "Hold", "reason": "awaiting_input", "ask": None, "task_id": None, "chat_session_id": "s1"}
PERM_WAIT = {"run_id": "r4", "node": "coder", "name": "Coder", "reason": "awaiting_permission", "ask": None, "task_id": None, "chat_session_id": None}
APPROVAL = {"id": "apv_1", "run_id": "r4", "node": "coder", "agent": "codex", "action": {"tool": "Bash"}}
CLI_APPROVAL = {"id": "apv_2", "cli_run_id": "r9", "node": "n", "agent": "claude"}


def test_questions_and_reviews_come_first_then_permissions_then_waits_without_a_question(tmp_path):
    [rows] = js(tmp_path, ("waitingRows", [{"waitingRuns": [UNREAD, PERM_WAIT, REVIEW, QUESTION], "approvals": [APPROVAL]}]))
    assert [(r["kind"], r["run_id"], r["node"]) for r in rows] == [
        ("review", "r2", "impl"), ("question", "r1", "ask"), ("permission", "r4", "coder"), ("waiting", "r3", "hold")]
    assert len({r["key"] for r in rows}) == 4
    assert rows[1]["ask"]["ask_id"] == "a1" and rows[1]["task_id"] == QUESTION["task_id"]
    assert rows[2]["approval"]["id"] == "apv_1" and rows[2]["name"] == "codex"


def test_a_permission_wait_is_counted_once_from_the_queue_even_without_its_reason(tmp_path):
    no_reason = {**PERM_WAIT, "reason": None}     # 옛 서버 · 사건이 늦은 경우 - 같은 run · 노드의 대기열 줄이 있으면 그것이 정본이다
    rows, count, alone = js(tmp_path, ("waitingRows", [{"waitingRuns": [no_reason], "approvals": [APPROVAL]}]),
                            ("waitingCount", [{"waitingRuns": [no_reason, PERM_WAIT], "approvals": [APPROVAL]}]),
                            ("waitingRows", [{"waitingRuns": [PERM_WAIT], "approvals": []}]))
    assert [r["kind"] for r in rows] == ["permission"] and count == 1
    assert alone == []           # 대기열에 아직 없는 권한 기다림은 세지 않는다 - 다음 읽기에 대기열 줄로 선다


def test_empty_or_odd_inputs_give_no_rows(tmp_path):
    out = js(tmp_path, ("waitingRows", [{}]), ("waitingRows", [{"waitingRuns": None, "approvals": None}]),
             ("waitingRows", [{"waitingRuns": [None, {"run_id": "r"}, {"node": "n"}], "approvals": [None, {"run_id": "r"}]}]), ("waitingCount", [{}]))
    assert out == [[], [], [], 0]


def test_open_in_tasks_goes_to_the_task_or_the_run_the_board_resolves(tmp_path):
    out = js(tmp_path, ("boardRef", [QUESTION]), ("boardRef", [REVIEW]), ("boardRef", [{"cli_run_id": "r9"}]), ("boardRef", [{}]), ("boardRef", [None]))
    assert out == [QUESTION["task_id"], "run-r2", "run-r9", None, None]


def test_the_card_title_is_the_role_or_the_node(tmp_path):
    out = js(tmp_path, ("askTitle", [{"node": "pick_db", "ask": {"role": "Pick the database"}}]), ("askTitle", [{"node": "pick_db", "ask": None}]),
             ("askTitle", [{}]))
    assert out == ["Pick the database", "pick_db", "Agent"]


# ── 채팅 엔진의 기다리는 요청(D651 3단계 - 설계 §4.8) ─────────────────────────────────
# `GET /api/engine/requests` 의 줄 그대로 - Nabla 가 만든 엔진 스레드(위임 Task · 터미널 대화)에서 사람의 답을 기다리는 요청이다
THREAD = "0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90"
TUI_THREAD = "7a3f9c21-0b4e-4d6a-8c2f-5e1d9b7a3c60"
TASK_ID = "task_" + "a" * 32


def engine_request(request_id: str, **extra) -> dict:
    row = {"threadId": THREAD, "requestId": request_id, "runId": f"run:thread:{THREAD}:ordinal:1", "kind": "command", "title": "Run a command",
           "detail": "npm test", "createdAt": "2026-11-17T01:00:00Z", "answer": "approve",
           "caller": {"kind": "task", "key": TASK_ID, "label": "Fix the login redirect"},
           "agent": {"name": "Code reviewer", "agentId": "code_reviewer", "rosterAgent": "code_reviewer"}, "acceptNeedsSession": True}
    return {**row, **extra}


COMMAND = engine_request("req:command:1")
QUESTIONS = engine_request("req:ask:2", kind="user_input", title="", detail="Which branch should I use?", answer="questions",
                           threadId=TUI_THREAD, caller={"kind": "tui", "key": None, "label": "Terminal chat"},
                           agent={"name": "Claude Code", "agentId": None, "rosterAgent": "claude"}, acceptNeedsSession=False)
SIGN_IN = engine_request("req:auth:3", kind="auth_refresh", title="Sign in again", detail="", answer="none")


def test_engine_requests_become_rows_and_odd_ones_are_dropped(tmp_path):
    """줄 하나마다 엔진 줄 하나(`kind: engine`, 열쇠 `engine:<스레드>:<요청>`). 스레드 id · 요청 id 가 엔진 id 꼴이 아니거나 같은 열쇠가 또 오면 버린다.
    답 꼴은 approve · questions · none 셋뿐이고(모르면 none - Chat 에서 답한다), 엔진 run id 는 Nabla 의 run 이 아니라 `run_id` 에 싣지 않는다."""
    junk = [None, "x", {"threadId": "bad id", "requestId": "r1"}, {"threadId": THREAD, "requestId": ""}, {"threadId": THREAD},
            {"threadId": "-x", "requestId": "r2"}, {**COMMAND}, engine_request("req:odd:4", answer="whatever", kind=None, title=None, caller="x", agent=None)]
    [rows] = js(tmp_path, ("engineRequestRows", [[COMMAND, QUESTIONS, {**SIGN_IN, "status": "undelivered"}, *junk]]))
    assert [r["key"] for r in rows] == [f"engine:{THREAD}:req:command:1", f"engine:{TUI_THREAD}:req:ask:2", f"engine:{THREAD}:req:auth:3",
                                        f"engine:{THREAD}:req:odd:4"]
    assert [r["engine"]["undelivered"] for r in rows] == [False, False, True, False]
    command = rows[0]
    assert command["kind"] == "engine" and command["run_id"] is None and command["node"] is None
    assert command["name"] == "Code reviewer" and command["task_id"] == TASK_ID
    assert command["engine"] == {"threadId": THREAD, "requestId": "req:command:1", "kind": "command", "title": "Run a command", "appName": "", "detail": "npm test",
                                 "answer": "approve", "undelivered": False, "questions": [], "caller": {"kind": "task", "label": "Fix the login redirect"}}
    assert rows[1]["task_id"] is None and rows[1]["name"] == "Claude Code" and rows[1]["engine"]["answer"] == "questions"
    odd = rows[3]
    assert odd["engine"]["answer"] == "none" and odd["engine"]["kind"] == "" and odd["engine"]["title"] == ""
    assert odd["engine"]["caller"] == {"kind": None, "label": ""} and odd["name"] == "Agent" and odd["task_id"] is None
    assert js(tmp_path, ("engineRequestRows", [None]), ("engineRequestRows", [{"requests": [COMMAND]}]), ("engineRequestCount", [[COMMAND, QUESTIONS, None]]),
              ("engineRequestCount", [None])) == [[], [], 2, 0]


def test_engine_rows_sit_after_permissions_and_count_in_the_inbox_pill(tmp_path):
    """엔진 줄은 질문 · 검토와 권한 요청 뒤, 질문을 아직 못 읽은 기다림 앞에 선다(서버의 차례 - 오래된 것부터). 알약의 수(`waitingCount`)가 엔진 줄도 센다."""
    rows, count, alone = js(tmp_path, ("waitingRows", [{"waitingRuns": [UNREAD, QUESTION], "approvals": [APPROVAL], "engineRequests": [COMMAND, QUESTIONS]}]),
                            ("waitingCount", [{"waitingRuns": [QUESTION], "approvals": [], "engineRequests": [COMMAND, SIGN_IN]}]),
                            ("waitingRows", [{"engineRequests": [SIGN_IN]}]))
    assert [r["kind"] for r in rows] == ["question", "permission", "engine", "engine", "waiting"]
    assert count == 3
    assert [r["key"] for r in alone] == [f"engine:{THREAD}:req:auth:3"]


def test_an_engine_row_opens_its_task_and_says_where_it_came_from(tmp_path):
    """`Open in Tasks` 는 Task 의 스레드에만 선다(보드 ref 는 그 Task id). 카드의 둘째 줄은 어디서 온 요청인가 - Task · 터미널 대화와 그 이름."""
    named_tui = engine_request("req:tui:6", threadId=TUI_THREAD, caller={"kind": "tui", "key": None, "label": "Fix the flaky test"})
    rows = js(tmp_path, ("engineRequestRows", [[COMMAND, QUESTIONS, engine_request("req:x:5", caller={"kind": "task", "key": TASK_ID, "label": ""}), named_tui]]))[0]
    refs = js(tmp_path, *[("boardRef", [row]) for row in rows])
    lines = js(tmp_path, *[("engineCallerLine", [row["engine"]]) for row in rows], ("engineCallerLine", [{}]), ("engineCallerLine", [None]))
    assert refs == [TASK_ID, None, TASK_ID, None]
    # 이름이 머리말과 같으면(이름 없는 터미널 대화의 기본 제목) 한 번만 말한다
    assert lines == ["Task · Fix the login redirect", "Terminal chat", "Task", "Terminal chat · Fix the flaky test", "Chat", "Chat"]


def test_engine_request_words(tmp_path):
    """종류 낱말(엔진의 낱말 → 사람 말, 모르면 `Request`) · 답한 뒤의 한 줄."""
    kinds = ["command", "file-read", "file-change", "mcp-elicitation", "permission", "user_input", "dynamic_tool_call", "auth_refresh", "", "toString", None]
    out = js(tmp_path, *[("engineKindWord", [k]) for k in kinds], *[("engineDoneText", [d]) for d in ["accept", "decline", "gone", "x"]])
    assert out[:11] == ["Command", "File read", "File change", "Tool input", "Permission", "Question", "Tool call", "Sign-in", "Request", "Request", "Request"]
    assert out[11:] == ["Allowed. The agent goes on.", "Denied. The agent decides what to do next.",
                        "This was already answered.", ""]


def test_an_engine_approval_asks_as_the_card_in_chat_does(tmp_path):
    """Inbox 의 카드는 Chat 의 카드(`NablaApprovalCard.tsx`)와 같은 물음이다: 앱이나 도구면 그 이름, 웹 주소면 페이지, 나머지는 종류의 물음. Nabla 자신의 도구는 첫 줄이 하려는 일이다.
    승인이 아닌 요청은 엔진의 제목이나 종류의 낱말을 쓴다."""
    asks = [engine_request("r:1"), engine_request("r:2", detail="https://example.com/a?b=1\nReason: The task names it."), engine_request("r:3", kind="file-change", detail="src/login.js"),
            engine_request("r:4", kind="file-read", detail="C:/notes.txt"), engine_request("r:5", kind="permission", detail="nabla models", appName="web search"),
            engine_request("r:6", kind="mcp-elicitation", detail="Which project?"),
            engine_request("r:7", kind="permission", appName="Nabla", detail="Save a memory\nThe shop's tests run with npm test."),
            engine_request("r:8", kind="something-new", title="New approval"), QUESTIONS, SIGN_IN]
    rows = js(tmp_path, ("engineRequestRows", [asks]))[0]
    assert [(a["title"], a["detail"]) for a in js(tmp_path, *[("engineAsk", [row["engine"]]) for row in rows])] == [
        ("Run this?", "npm test"), ("Open this page?", "https://example.com/a?b=1\nReason: The task names it."), ("Edit files?", "src/login.js"), ("Read files?", "C:/notes.txt"),
        ("Use web search?", "nabla models"), ("Use this app?", "Which project?"), ("Save a memory?", "The shop's tests run with npm test."),
        ("New approval", "npm test"), ("Question", "Which branch should I use?"), ("Sign in again", "")]


def test_escalation_rows_and_copy_helpers(tmp_path):
    """에스컬레이션 ask 는 kind='escalation' 으로 분류되고 요약 · 완료 문구가 일관되다."""
    esc_ask = ask("verifier", "esc_1", "escalation", edge="verifier->fixer", role="Code Verifier",
                  escalation={"attempts": 3, "consecutive_failures": 3, "threshold": 3,
                              "last_verdict": "fail", "last_evaluation": "Tests still fail",
                              "unresolved_issues": ["test_retry failed"]})
    esc_wait = {"run_id": "r_esc", "node": "verifier", "name": "Fix & Verify", "reason": "awaiting_input",
                "ask": esc_ask, "task_id": None, "chat_session_id": None}
    rows, s1, s2, s3, d1, d2, d3, d4 = js(
        tmp_path,
        ("waitingRows", [{"waitingRuns": [esc_wait], "approvals": []}]),
        ("escalationSummaryLine", [{"consecutive_failures": 3, "attempts": 3}]),
        ("escalationSummaryLine", [{"consecutive_failures": 3, "attempts": 6}]),
        ("escalationSummaryLine", [{"consecutive_failures": 1, "attempts": 1}]),
        ("escalationDoneText", ["resume"]),
        ("escalationDoneText", ["redirect"]),
        ("escalationDoneText", ["stop"]),
        ("escalationDoneText", ["other"]),
    )
    assert len(rows) == 1 and rows[0]["kind"] == "escalation" and rows[0]["ask"]["escalation"]["attempts"] == 3
    assert s1 == "Failed 3 times in a row"
    assert s2 == "Failed 3 times in a row · 6 attempts"
    assert s3 == "Failed 1 time in a row"
    assert (d1, d2, d3, d4) == (
        "Resumed. The run continues.",
        "Direction sent. The run continues.",
        "Stopped. The run is closing.",
        "",
    )


DATABASE = {"id": "db", "header": "Database", "question": "Which database?", "multiSelect": False, "options": [
    {"value": "SQLite", "label": "SQLite", "description": "One file, no server"},
    {"value": "Postgres (Recommended)", "label": "Postgres (Recommended)", "description": "Postgres (Recommended)"},
    {"value": "MySQL", "label": "MySQL", "description": "MySQL"}]}
CHECKS = {"id": "checks", "header": "Checks", "question": "Which checks?", "multiSelect": True, "options": [
    {"value": "Lint", "label": "Lint", "description": "Lint"}, {"value": "타입 검사 (추천)", "label": "타입 검사 (추천)", "description": "tsc"}]}


def test_the_recommended_choice_comes_first_and_the_rest_keep_their_order(tmp_path):
    database, checks = js(tmp_path, ("engineChoices", [DATABASE]), ("engineChoices", [CHECKS]))
    assert database == [{"value": "Postgres (Recommended)", "label": "Postgres", "recommended": True, "note": ""},
                        {"value": "SQLite", "label": "SQLite", "recommended": False, "note": "One file, no server"},
                        {"value": "MySQL", "label": "MySQL", "recommended": False, "note": ""}]
    assert [(c["label"], c["recommended"]) for c in checks] == [("타입 검사", True), ("Lint", False)]


def test_the_card_says_what_was_answered(tmp_path):
    [text] = js(tmp_path, ("engineAnsweredText", [[DATABASE, CHECKS], {"db": "Postgres (Recommended)", "checks": ["Lint", "타입 검사 (추천)"]}]))
    assert text == "Answered: Postgres, 타입 검사, Lint"
