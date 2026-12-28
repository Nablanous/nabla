"""Workspace 의 세션 판정(`frontend/src/lib/projectSessions.js`, D669 · D766) — node 로 불러 잰다.

엔진의 상태 낱말(포크 계약 6a 「Status words」)을 여섯으로 접는 표, 비용 칸(달러가 있으면 달러 · 토큰만이면 토큰 - 요금 종류는 원장이 말할 때만 · 없으면
`Not counted yet`), 줄의 동작(모델의 `actions`), 활동 줄의 차례와 거름을 잰다. 방의 흐름은 `test_project_room_logic.py` 다. 서버 쪽(`backend/project_sessions.py`)이 내는 껍데기 줄의 꼴을 그대로 넣는다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = (REPO_ROOT / "frontend" / "src" / "lib" / "projectSessions.js").as_uri()
RUNNER = """
import { readFileSync } from 'node:fs'
const [module, data] = process.argv.slice(2)
const m = await import(module)
const calls = JSON.parse(readFileSync(data, 'utf-8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => m[fn](...args))))
"""


def js(tmp_path, *calls):
    node = shutil.which("node")
    if node is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required")
        pytest.skip("node is not installed")
    runner = tmp_path / "runner.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps(list(calls)), encoding="utf-8")
    done = subprocess.run([node, str(runner), MODULE, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def shell(thread_id="t1", **over):
    row = {"threadId": thread_id, "title": "Fix login", "status": "completed", "pendingRequest": False, "archived": False, "agentName": "Claude",
           "driver": "claudeAgent", "instanceId": "claudeAgent", "agentId": None, "createdAt": "2026-11-19T01:00:00Z",
           "lastActivityAt": "2026-11-19T02:00:00Z", "madeBy": None, "usage": None, "workspacePath": "C:\\work\\web"}
    row.update(over)
    return row


def test_engine_words_fold_into_the_six_states(tmp_path):
    """`waiting` 은 답 뒤를 마무리하는 중이라 도는 것이다 - 사람을 기다리는지는 기다리는 요청만 말한다(계약 6a)."""
    words = ["preparing", "queued", "starting", "running", "waiting", "completed", "failed", "rolled_back", "interrupted", "cancelled", "idle", None]
    out = js(tmp_path, *[("stateOf", [w]) for w in words], ("stateOf", ["running", True]))
    assert out == ["working", "working", "working", "working", "working", "done", "failed", "failed", "stopped", "stopped", "idle", "idle", "waiting"]


def test_only_an_answer_that_says_what_happened_ends_the_doubt_about_a_request(tmp_path):
    """답이 없거나 서버 안에서 무너진 부탁은 됐는지 모른다 - 같은 이름으로 다시 보낸다. 거절은 안다. 저 컴퓨터가 받지도 못한 부탁은 하지 않은 것이지만, 앞서 보낸 것을 모르고 있었다면 여전히 모른다."""
    lost = [{}, {"status": 408}, {"status": 500}, {"status": 502, "code": "connection_lost"}, {"status": 504, "code": "computer_slow"}, {"status": 502, "code": "computer_failed"}]
    refused = [{"status": 400}, {"status": 403}, {"status": 404}, {"status": 409, "code": "claimed"}, {"status": 429}]
    never = [{"status": 503, "code": "computer_offline"}, {"status": 502, "code": "unreachable"}, {"status": 409, "code": "not_connected"}, {"status": 409, "code": "update_needed"},
             {"status": 403, "code": "remote_access_needed"}, {"status": 403, "code": "client_not_approved"}, {"status": 429, "code": "busy"}]
    out = js(tmp_path, *[("uncertainDelivery", [error, before]) for error in (*lost, *refused, *never) for before in (False, True)])
    pairs = [out[at:at + 2] for at in range(0, len(out), 2)]
    assert pairs == [[True, True]] * len(lost) + [[False, False]] * len(refused) + [[False, True]] * len(never)


def test_cost_is_tokens_without_a_guessed_billing_dollars_when_metered_and_not_counted_otherwise(tmp_path):
    """엔진의 보고는 비용 · 요금 종류를 싣지 않는다 - 토큰만 있는 차례를 `Subscription` 이라 부르지 않는다(원장이 말할 때만)."""
    out = js(tmp_path, ("costCell", [{"tokens": 41_200, "usd": None, "billing": None}]), ("costCell", [{"tokens": 30_000, "usd": 0.32}]),
             ("costCell", [None]), ("costCell", [{"tokens": None, "usd": None}]), ("tokenText", [1_250_000]),
             ("costCell", [{"tokens": 41_200, "usd": None, "billing": "subscription"}]))
    assert out == [{"text": "41k tokens", "title": "41k tokens", "billing": None}, {"text": "$0.32", "title": "30k tokens · Metered", "billing": "Metered"},
                   {"text": "—", "title": "Not counted yet", "billing": None}, {"text": "—", "title": "Not counted yet", "billing": None}, "1.3M",
                   {"text": "41k tokens", "title": "41k tokens · Subscription", "billing": "Subscription"}]


def test_row_actions_follow_the_state_the_caller_and_the_archive(tmp_path):
    out = js(tmp_path, ("engineSession", [shell(status="running")]), ("engineSession", [shell(status="completed")]),
             ("engineSession", [shell(status="running", madeBy="task")]), ("engineSession", [shell(archived=True)]),
             ("engineSession", [shell(archived=True, madeBy="task")]))
    # Task 의 스레드는 Message · Archive · Restore 가 없다 - 엔진에서만 보관하면 그 Task 의 다음 걸음이 409 로 깨진다(Chat 에서 잇는다)
    assert [row["actions"] for row in out] == [["open", "stop", "message", "archive"], ["open", "message", "archive"],
                                              ["open", "stop"], ["open", "restore"], ["open"]]
    assert out[0]["state"] == "working" and out[2]["source"] == "task" and out[0]["person"] is None


def test_a_worktree_goes_by_its_branch_and_never_by_a_name_the_machine_made(tmp_path):
    """엔진의 폴더는 `<가지>-<16자리>` 다. 사람이 지은 가지만 이름이 되고, 가지 곁에는 가지가 말하지 않은 폴더 이름만 선다."""
    mark = "daa96c85ad0b8a32"
    folders = (f"nabla-engine-7cd53ef7-{mark}", f"nabla-engine-7cd53ef7-{mark}-2", f"t3code-7cd53ef7-{mark}", f"fix-login-{mark}", "web-app-vitest", None)
    beside = ((f"nabla-engine-7cd53ef7-{mark}", "models/new-prices"), (f"models-2026-12-27-deep-{mark}", "models/2026-12-27-deep-research-ended"),
              ("coordinator", "nabla/150d4717d0b8/coordinator"), ("zeta", "zeta"), ("detached", ""), ("web-app-vitest", "fix/login"))
    out = js(tmp_path, *[("worktreeLabel", [folder]) for folder in folders], *[("folderBeside", list(pair)) for pair in beside])
    assert out[:6] == ["Worktree", "Worktree", "Worktree", "fix-login", "web-app-vitest", ""]
    assert out[6:] == ["", "", "", "", "", "web-app-vitest"]


def test_a_saved_teams_session_carries_the_team(tmp_path):
    team, alone = js(tmp_path, ("engineSession", [shell(agentId="team--shop_check", teamId="shop_check", agentName="Shop Check")]), ("engineSession", [shell(teamId=None)]))
    assert (team["agent"]["name"], team["agent"]["teamId"]) == ("Shop Check", "shop_check") and "teamId" not in alone["agent"]


def test_the_table_merges_sources_newest_first_and_keeps_archived_apart(tmp_path):
    # 엔진 줄은 모델이 Session 으로 옮겨 넘긴다(동작은 모델의 판정) - 표는 그 Session 을 그대로 섞는다
    engine, archived = js(tmp_path, ("engineSessions", [[shell("old", lastActivityAt="2026-11-18T00:00:00Z"), shell("new", lastActivityAt="2026-11-19T05:00:00Z"),
                                                          {"title": "no id"}]]), ("engineSessions", [[shell("gone", archived=True)]]))
    assert len(engine) == 2
    doc = {"engine": engine, "archived": archived,
           "chats": [{"id": "c1", "title": "Older chat", "agent": "codex", "updatedAt": "2026-11-19T03:00:00Z", "session": {"state": "Waiting"}}]}
    out = js(tmp_path, ("sessionTable", [doc]))[0]
    assert [row["id"] for row in out["rows"]] == ["new", "c1", "old"]
    assert out["rows"][1]["state"] == "waiting" and out["rows"][1]["source"] == "legacy"
    assert [row["id"] for row in out["archived"]] == ["gone"]


def test_why_chat_is_out_is_said_only_when_the_engine_itself_is_out(tmp_path):
    """엔진이 없거나 멈춘 때만 까닭을 말한다 - 되는 때와 한 번 못 읽은 때(`error` 는 화면이 다시 읽기를 준다)는 빈 글이다."""
    out = js(tmp_path, *(("engineOut", [state]) for state in ("off", "unreachable", "ok", "error", None)))
    assert out == ["Chat is not set up on this computer", "Chat isn't running", "", "", ""]


def test_the_sent_line_uses_the_receipt_even_when_the_session_state_has_changed(tmp_path):
    out = js(tmp_path, ("sentLine", [{"delivery": "queued"}]), ("sentLine", [{"delivery": "started"}]),
             ("sentLine", [{"delivery": "queued", "replayed": True}]), ("sentLine", [{"status": "running"}]))
    assert out == ["Queued for the next turn.", "Turn started.", "Already sent. No duplicate message.", "Sent."]


def test_activity_merges_task_changes_newest_first_and_filters(tmp_path):
    server = [{"id": "e1", "at": "2026-11-19T05:00:00Z", "kind": "session", "text": "Session stopped from Workspace", "agent": "Claude", "person": {"name": "You"}}]
    tasks = [{"ref": "task:1", "title": "Ship it", "status": "running", "created_at": "2026-11-19T01:00:00Z", "updated_at": "2026-11-19T06:00:00Z",
              "assignee": {"name": "Codex"}}]
    merged = js(tmp_path, ("taskActivity", [tasks]))[0]
    rows = js(tmp_path, ("activityRows", [server, merged]))[0]
    assert [row["text"] for row in rows] == ["Task running: Ship it", "Session stopped from Workspace", "Task created: Ship it"]
    picked = js(tmp_path, ("filterActivity", [rows, {"kind": "task"}]), ("filterActivity", [rows, {"agent": "Claude"}]), ("activityChoices", [rows]))
    assert len(picked[0]) == 2 and [r["id"] for r in picked[1]] == ["e1"] and picked[2] == {"agents": ["Claude", "Codex"], "people": ["You"]}


def test_the_session_panel_leaves_the_web_tabs_alone_and_rests_while_hidden():
    """방의 옆 칸은 Workspace 안의 칸이라 `overlay: false` 로 Esc 를 등록해 Chat 의 데스크톱 웹 탭을 가리지 않는다. 숨은 동안(`active` 가 거짓)에는 Esc 도 세션 읽기도 멈춘다."""
    folder = REPO_ROOT / "frontend" / "src" / "features" / "workspace"
    room, panel, frame = ((folder / name).read_text(encoding="utf-8") for name in ("Room.jsx", "SessionPanel.jsx", "RoomPanel.jsx"))
    opened = room[room.index("<SessionPanel "):]
    assert "active={active}" in opened[:opened.index("/>")]
    assert "<RoomPanel " in panel and "active={active}" in panel[panel.index("<RoomPanel "):][:300]
    assert "useEscape(onClose, { enabled: active, overlay: false, when: mine })" in frame
    assert "useSessionDetail(projectId, row.id, active, " in panel
    reading = panel[panel.index("function useSessionDetail"):panel.index("export default function SessionPanel")]
    assert reading.index("if (!active) return undefined") < reading.index("host.projectSession(")          # 읽기보다 먼저 물러난다


def test_the_spend_line_says_a_dash_when_nothing_is_counted(tmp_path):
    out = js(tmp_path, ("spendLine", [{"tokens": 83_200, "usd": 0.32}]), ("spendLine", [{"tokens": None, "usd": None}]))
    assert out == ["$0.32 · 83k tokens", "—"]
