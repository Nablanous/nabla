"""handoff 카드의 옛 대화 옆 칸 판정과 등록 점검의 순수 판정(`frontend/src/features/agent-handoff/handoffModel.js` · `frontend/src/lib/agentHealth.js`) — node 로 불러 잰다.

handoff 카드의 자리는 Inbox 하나다(D654). 옛 대화 칸(side chat, D604)을 열고 글을 보내던 규칙(`lib/sideChat.js`)은 Nabla 의 Chat 화면과 함께, 서버의 칸 · 중계
(`backend/agent_relay.py`)는 D651 3단계에 걷었다 - 카드는 그 칸을 청한 옛 기록을 승인하지 않고, 이미 열렸던 칸은 끝난 것으로 읽는다. node 만 쓰므로
CI 에서는 `Run tests` 가 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 돌린다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODEL = (REPO_ROOT / "frontend" / "src" / "features" / "agent-handoff" / "handoffModel.js").as_uri()
HEALTH = (REPO_ROOT / "frontend" / "src" / "lib" / "agentHealth.js").as_uri()
RUNNER = """
import { readFileSync } from 'node:fs'
const [model, health, data] = process.argv.slice(2)
const a = await import(model)
const b = await import(health)
const calls = JSON.parse(readFileSync(data, 'utf-8'))
const out = calls.map(([fn, args]) => (fn === 'healthOf' ? b.healthOf(...args) : a[fn](...args)))
process.stdout.write(JSON.stringify(out))
"""


def js(tmp_path, *calls):
    node = shutil.which("node")
    if node is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    runner = tmp_path / "handoff-relay.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) for c in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), MODEL, HEALTH, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_only_a_side_chat_request_opens_a_side_chat(tmp_path):
    """대화 칸을 여는 요청(`surface: chat`)은 Inbox 가 승인하지 않는다 - 그 칸은 Chat 화면과 함께 걷었다(D654). 꼴이 틀린 줄은 터미널 쪽으로 읽는다."""
    rows = js(tmp_path, ("handoffRows", [[{"id": "a", "surface": "chat", "relay": {"messages": []}}, {"id": "b", "surface": "terminal"}, {"id": "c"}, {"surface": "chat"}, None]]))[0]
    assert [r["surface"] for r in rows] == ["chat", "terminal", "terminal"]
    assert all("relay" not in r for r in rows)                             # 중계 기록은 읽지 않는다 - 서버도 싣지 않는다
    assert js(tmp_path, *(("opensSideChat", [r]) for r in rows), ("opensSideChat", [None])) == [True, False, False, False]


def test_a_started_side_chat_reads_as_ended(tmp_path):
    """옛 대화 칸(side chat, D604)으로 넘긴 기록은 끝난 것이다 - 그 칸도 중계도 Nabla 에 없다(D651 3단계). 도는 것은 살아 있는 터미널뿐이다."""
    rows = js(tmp_path, ("handoffRows", [[{"id": "s", "surface": "chat", "state": "started", "side_chat": "c1"},
                                          {"id": "t", "state": "started", "terminal": {"id": "term", "alive": True}},
                                          {"id": "u", "state": "started", "terminal": {"id": "term", "alive": False}}]]))[0]
    assert js(tmp_path, *(("stageOf", [r]) for r in rows)) == ["ended", "running", "ended"]


def test_the_inbox_counts_every_waiting_request_whatever_asked_for_it(tmp_path):
    """Inbox 의 수는 run 이 청한 것(D568)과 대화가 청한 것을 함께 센다 - 대기이고 만료되지 않은 것만, 오래된 것이 위다."""
    future = "2999-01-01T00:00:00Z"
    raw = [
        {"id": "run-new", "state": "pending", "origin": {"kind": "run", "run_id": "r1"}, "expires_at": future, "created_at": "2026-11-02T00:00:00Z"},
        {"id": "chat-old", "state": "pending", "origin": {"kind": "chat", "chat_id": "c1"}, "expires_at": future, "created_at": "2026-11-01T00:00:00Z"},
        {"id": "gone", "state": "pending", "origin": {"kind": "chat"}, "expires_at": "2000-01-01T00:00:00Z", "created_at": "2026-10-01T00:00:00Z"},
        {"id": "done", "state": "cancelled", "origin": {"kind": "run"}, "created_at": "2026-10-02T00:00:00Z"},
    ]
    count, ordered = js(tmp_path, ("waitingHandoffs", [raw]), ("inboxRows", [js(tmp_path, ("handoffRows", [raw]))[0]]))
    assert count == 2
    assert [r["id"] for r in ordered] == ["gone", "done", "chat-old", "run-new"]


@pytest.mark.parametrize("status,state,title,action", [
    (None, "unknown", "Couldn't check this agent", "check"),
    ({"installed": True, "readiness": {"state": "offline", "reason_code": "model_disabled"}}, "blocked", "Model disabled", "open"),
    ({"installed": False, "setup": None, "model_missing": True}, "blocked", "Its setup is missing", "open"),        # 실행 선언이 없으면 명령을 몰라 `installed` 도 거짓이다
    ({"installed": False, "setup": {"harness_id": "kimi", "install": "npm i -g kimi"}}, "blocked", "Not installed on this computer", "install"),
    ({"installed": False, "setup": None}, "blocked", "Not installed on this computer", "open"),                      # 설치 문장이 없는 도구다
    ({"installed": True, "logged_in": False, "login_available": True}, "blocked", "Not signed in", "login"),
    ({"installed": True, "logged_in": False, "login_available": False}, "blocked", "Not signed in", "open"),
    ({"installed": True, "logged_in": False, "snapshot": {"auth": {"source": "endpoint_key"}}}, "blocked", "API key missing", "open"),   # 끝점의 키 변수가 비었다 - 로그인으로 풀리지 않는다
    ({"installed": True, "logged_in": True, "key": "missing"}, "blocked", "API key missing", "key"),
    ({"installed": True, "logged_in": True, "readiness": {"state": "failing", "source": "turn"}}, "blocked", "Its last chat failed", "open"),
    ({"installed": True, "logged_in": True, "readiness": {"state": "failing", "source": "probe"}}, "blocked", "Its last test failed", "open"),
    ({"installed": True, "logged_in": True, "readiness": {"state": "failing", "source": "usage"}}, "blocked", "Usage limit reached", "open"),
    ({"installed": True, "logged_in": True, "readiness": {"state": "ready"}}, "ready", "Ready", "check"),
    ({"installed": True, "logged_in": None, "login_available": True, "readiness": {"state": "offline"}}, "unknown", "Sign-in not confirmed", "login"),
])
def test_the_health_line_names_the_first_thing_in_the_way_and_what_fixes_it(tmp_path, status, state, title, action):
    got = js(tmp_path, ("healthOf", [status]))[0]
    assert (got["state"], got["title"], got["action"]) == (state, title, action)


def test_the_health_check_keeps_the_reason_of_a_failure_for_the_details(tmp_path):
    failed = {"installed": True, "readiness": {"state": "failing", "source": "turn", "reason": "Last chat turn failed: exit code 1 · 3m ago"}}
    ready = {"installed": True, "readiness": {"state": "ready", "source": "check", "reason": "Signed in as ada@example.com"}}
    assert [x["detail"] for x in js(tmp_path, ("healthOf", [failed]), ("healthOf", [ready]), ("healthOf", [None]))] == [failed["readiness"]["reason"], "", ""]
