"""Traycer 에서 가져온 나머지(ux12-traycer-extras)의 순수 규칙 — `frontend/src/lib/` 의 모듈을 node 로 불러 잰다.

화면은 판정과 서식을 전부 이 모듈들에서 받는다. 눈으로는 안 보이는 경계를 표로 잠근다. 모듈마다 절이 있고, 항목 커밋이 자기 절을 더한다.

  · `activityEvents.js` — 활동 목록의 변화를 사건으로 읽는다(기준선 · 끝남 · 기다림 시작 · 이름 폴백).
  · `routineRows.js` — Routines 한 목록(WP24)의 대상 · 일정을 쥔 곳 · 조작 가능 여부 · 상태 · 시각 서식 · 거름 판정과 화면 글(`workflow` 낱말 0).
  · `cronText.js` — 다섯 칸 cron 과 한 번 실행을 사람 말로(Routines 의 Trigger 열 · Del 의 계획 · 초안 카드). 못 읽는 식은 '' 이고 화면은 서버 글로 물러난다.

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT
from backend.automations import schedule

LIB = REPO_ROOT / "frontend" / "src" / "lib"

# 인자에 JSON 으로 못 싣는 값(NaN · Infinity · undefined)을 문자열 표지로 받아 되살린다.
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const revive = (v) => {
  if (v === '__NaN__') return NaN
  if (v === '__Inf__') return Infinity
  if (v === '__undef__') return undefined
  if (Array.isArray(v)) return v.map(revive)
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, revive(x)]))
  return v
}
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...revive(args)) ?? null)))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, module: str, *calls):
    """`lib/<module>` 의 함수를 차례로 부른 결과 — calls 는 (함수 이름, [인자…])."""
    node = _node()
    runner = tmp_path / "extras.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(LIB / module), str(data)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_overlapping_permissions_keep_remaining_card_and_do_not_become_a_gate(tmp_path):
    """나중 요청부터 결정해도 앞 요청은 Build·노드 패널·Chat에 남아야 한다."""
    first = {"id": "a", "node": "worker", "state": "pending"}
    second = {"id": "b", "node": "worker", "state": "pending"}
    events = [{"event": "node_state", "node": "worker", "state": "waiting", "reason": "awaiting_permission"},
              {"event": "permission_required", "node": "worker", "approval": first},
              {"event": "permission_required", "node": "worker", "approval": second},
              {"event": "permission_resolved", "node": "worker", "approval": {**second, "state": "allowed"}},
              {"event": "node_state", "node": "worker", "state": "waiting", "reason": "awaiting_permission"}]
    waiting, folded, pending = _js(tmp_path, "liveState.js", ("waitingNodes", [events]),
                                  ("foldNodeLive", [events, None, "worker"]), ("pendingPermissions", [events]))
    assert waiting == [{"node": "worker", "approval": first}]
    assert folded["state"] == "waiting" and folded["permission"] == first
    assert pending == [first]
    events += [{"event": "permission_resolved", "node": "worker", "approval": {**first, "state": "denied"}},
               {"event": "node_state", "node": "worker", "state": "running"}]
    assert _js(tmp_path, "liveState.js", ("waitingNodes", [events]), ("pendingPermissions", [events])) == [[], []]


# ── terminalMatch.js — 노드 패널 · 대화 보기가 붙을 러너 터미널 ──────────────────────────────────

def _terminal(sid, **kw):
    return {"id": sid, "alive": True, **kw}


def _picked(tmp_path, terminals, *asks):
    rows = _js(tmp_path, "terminalMatch.js", *[("matchNodeTerminalSession", [terminals, ask]) for ask in asks])
    return [row and row["id"] for row in rows]


def test_a_node_never_attaches_to_a_person_shell_of_the_same_agent(tmp_path):
    """같은 에이전트의 셸을 사람이 열어 두었고 이 노드의 세션은 아직 없다 — 옛 폴백(`agent_id`)은 노드 패널을 그 셸에 붙였다."""
    terminals = [_terminal("person", agent_id="claude"),
                 _terminal("writer-1", agent_id="claude", run_id="r1", node_id="writer", node_ids=["writer"]),
                 _terminal("other-run", agent_id="claude", run_id="r0", node_id="reviewer", node_ids=["reviewer"])]
    assert _picked(tmp_path, terminals,
                   {"runId": "r1", "nodeId": "writer"},
                   {"runId": "r1", "nodeId": "reviewer"},
                   {"runId": "r1", "nodeId": "reviewer", "agentId": "claude"},
                   {"runId": None, "nodeId": "writer"},
                   {"runId": "r1", "nodeId": None}) == ["writer-1", None, None, None, None]


def test_a_shared_run_session_serves_every_node_bound_to_it_and_the_newest_live_one_wins(tmp_path):
    """`session_scope: run` 의 세션은 턴을 보낸 노드 모두의 것이다. 죽은 세션은 고르지 않고, `node_ids` 가 없는 옛 응답은 꼬리표로 읽는다."""
    terminals = [_terminal("closed", run_id="r1", node_id="writer", node_ids=["writer"], alive=False),
                 _terminal("shared", run_id="r1", node_id="writer", node_ids=["writer", "reviewer"]),
                 _terminal("fresh", run_id="r1", node_id="writer", node_ids=["writer"]),
                 _terminal("legacy", run_id="r1", node_id="judge")]
    assert _picked(tmp_path, terminals,
                   {"runId": "r1", "nodeId": "reviewer"},
                   {"runId": "r1", "nodeId": "writer"},
                   {"runId": "r1", "nodeId": "judge"},
                   {"runId": "r1", "nodeId": "summary"}) == ["shared", "fresh", "legacy", None]
    assert _picked(tmp_path, None, {"runId": "r1", "nodeId": "writer"}) == [None]


def test_an_exited_terminal_still_on_the_list_counts_only_when_asked(tmp_path):
    """스스로 끝난 TUI 는 러너가 닫을 때까지 대장에 `alive: false` 로 남는다 — 붙을 세션은 아니지만 기록 칸은 그 닫힘을 기다린다."""
    terminals = [_terminal("exited", run_id="r1", node_id="writer", node_ids=["writer"], alive=False),
                 _terminal("person", agent_id="claude", alive=False)]
    assert _picked(tmp_path, terminals,
                   {"runId": "r1", "nodeId": "writer"},
                   {"runId": "r1", "nodeId": "writer", "includeExited": True},
                   {"runId": "r1", "nodeId": "reviewer", "includeExited": True}) == [None, "exited", None]


# ── activityEvents.js ─────────────────────────────────────────────────────────

def _run(rid, name=None, query=None):
    row = {"run_id": rid}
    if name is not None:
        row["structure_name"] = name
    if query is not None:
        row["query"] = query
    return row


def _wait(rid, node, name="Team"):
    return {"run_id": rid, "node": node, "name": name}


def _diff(tmp_path, **kw):
    base = {"prevRuns": [], "prevWaiting": [], "nextRuns": [], "nextWaiting": [], "hadBaseline": True}
    base.update(kw)
    return _js(tmp_path, "activityEvents.js", ("diffActivity", [base]))[0]


def test_first_list_is_a_baseline_not_an_event(tmp_path):
    """페이지를 열었을 때 이미 도는 run · 이미 기다리는 노드는 사건이 아니다."""
    out = _diff(tmp_path, hadBaseline=False, prevRuns=[_run("a")], nextRuns=[], nextWaiting=[_wait("b", "n")])
    assert out == []


def test_a_run_that_leaves_the_list_ended_with_its_name(tmp_path):
    out = _diff(tmp_path, prevRuns=[_run("a", "Pipeline"), _run("b", "Other")], nextRuns=[_run("b", "Other")])
    assert out == [{"type": "ended", "run_id": "a", "name": "Pipeline"}]


def test_name_falls_back_to_the_query_then_the_id(tmp_path):
    out = _diff(tmp_path, prevRuns=[_run("a", None, "  fix the loop  "), _run("b"), _run("c", "  ", "")], nextRuns=[])
    assert [e["name"] for e in out] == ["fix the loop", "b", "c"]


def test_only_a_new_waiting_pair_is_an_event(tmp_path):
    prev = [_wait("a", "n1")]
    out = _diff(tmp_path, prevRuns=[_run("a")], nextRuns=[_run("a")], prevWaiting=prev,
                nextWaiting=[_wait("a", "n1"), _wait("a", "n2"), _wait("b", "n1")])
    assert out == [{"type": "waiting", "run_id": "a", "node": "n2", "name": "Team"},
                   {"type": "waiting", "run_id": "b", "node": "n1", "name": "Team"}]


def test_a_node_that_stops_waiting_is_no_event_and_junk_rows_are_ignored(tmp_path):
    out = _diff(tmp_path, prevRuns=[None, {"x": 1}, _run("a")], nextRuns=[_run("a")],
                prevWaiting=[_wait("a", "n1")], nextWaiting=[])
    assert out == []


# ── agentMeter.js ─────────────────────────────────────────────────────────────

def _pips(tmp_path, *cases):
    return _js(tmp_path, "agentMeter.js", *(("meterPips", [c]) for c in cases))


def test_agent_meter_pips(tmp_path):
    """점은 최대 넷, 기다림은 마지막 자리 하나, 넘치면 `+N`, 아무도 없으면 비어 있다."""
    out = _pips(tmp_path, {"busy": 0, "waiting": 0}, {"busy": 2, "waiting": 0}, {"busy": 2, "waiting": 1},
                {"busy": 6, "waiting": 0}, {"busy": 0, "waiting": 3}, {"busy": 5, "waiting": 1}, {"busy": 4, "waiting": 1})
    assert out[0] == {"pips": [], "more": 0, "label": ""}
    assert out[1] == {"pips": ["busy", "busy"], "more": 0, "label": "2 working"}
    assert out[2] == {"pips": ["busy", "busy", "waiting"], "more": 0, "label": "2 working, 1 waiting for you"}
    assert out[3] == {"pips": ["busy"] * 4, "more": 2, "label": "6 working"}
    assert out[4] == {"pips": ["waiting"], "more": 2, "label": "3 waiting for you"}
    assert out[5] == {"pips": ["busy", "busy", "busy", "waiting"], "more": 2, "label": "5 working, 1 waiting for you"}
    assert out[6] == {"pips": ["busy", "busy", "busy", "waiting"], "more": 1, "label": "4 working, 1 waiting for you"}


def test_agent_meter_ignores_junk_counts(tmp_path):
    out = _pips(tmp_path, {}, {"busy": "__NaN__", "waiting": -2}, {"busy": 1.9, "waiting": "x"}, {"busy": 3, "waiting": 0, "max": 2})
    assert out[0]["pips"] == [] and out[1]["pips"] == []
    assert out[2] == {"pips": ["busy"], "more": 0, "label": "1 working"}
    assert out[3] == {"pips": ["busy", "busy"], "more": 1, "label": "3 working"}


# 레일의 Agent Hub 항목이 옛 사이드바 `Agents` 줄의 미터를 이어받았다(app-frame AF2) - 셈은 `meterCounts`, 툴팁 둘째 줄 · 숨은 설명의 글은 `agentHubStatus` 다.
# 옛 `SidebarAgents` 의 node 시험이 잡던 빈 목록 · 부분 응답 · null 접근 몫이 여기 경우로 들어왔다. 활동은 `Set` 을 든 객체라 JSON 인자로 못 싣는다 - 스크립트 안에서 만든다.

METER_PRELUDE = """
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(%s).href)
const out = (v) => process.stdout.write(JSON.stringify(v))
"""


def _meter(tmp_path, body: str):
    node = _node()
    script = tmp_path / "meter.mjs"
    script.write_text(METER_PRELUDE % json.dumps((LIB / "agentMeter.js").as_posix()) + body, encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_meter_counts_takes_the_waiting_agents_out_of_the_working_ones(tmp_path):
    """기다리는 에이전트는 일하는 쪽에서 뺀다 - 한 에이전트가 한 노드에서 기다리고 다른 노드에서 일해도 기다림 하나다. 집합 대신 배열이 와도 같다."""
    out = _meter(tmp_path, """
out([
  m.meterCounts({ busyAgents: new Set(['a', 'b', 'c']), waitingAgents: new Set(['c']) }),
  m.meterCounts({ busyAgents: new Set(['x']), waitingAgents: new Set(['x']) }),
  m.meterCounts({ busyAgents: new Set(['a', 'b']), waitingAgents: new Set() }),
  m.meterCounts({ busyAgents: ['a', 'b', 'a'], waitingAgents: ['b'] }),
  m.meterCounts({ busyAgents: new Set(), waitingAgents: new Set(['w1', 'w2', 'w3']) }),
])
""")
    assert out == [{"busy": 2, "waiting": 1}, {"busy": 0, "waiting": 1}, {"busy": 2, "waiting": 0},
                   {"busy": 1, "waiting": 1}, {"busy": 0, "waiting": 3}]


def test_meter_counts_survives_empty_partial_and_null_activity(tmp_path):
    """활동이 아직 안 왔거나(null) 한쪽 칸만 오거나 칸이 엉뚱한 값이어도 0 을 센다 - 로스터가 비어 있어도 레일이 던지지 않는다."""
    out = _meter(tmp_path, """
out([null, undefined, {}, { busyAgents: undefined }, { waitingAgents: null }, { busyAgents: 'x', waitingAgents: 7 },
     { busyAgents: new Set(['only-busy']) }, { waitingAgents: new Set(['only-waiting']) }].map((a) => m.meterCounts(a)))
""")
    zero = {"busy": 0, "waiting": 0}
    assert out == [zero] * 6 + [{"busy": 1, "waiting": 0}, {"busy": 0, "waiting": 1}]


def test_agent_hub_status_joins_the_dot_sentence_and_the_meter_text(tmp_path):
    """툴팁 둘째 줄 · 숨은 설명 - 점의 뜻(기다림이 일하는 중을 이긴다) 뒤에 미터 글을 ` · ` 로 잇는다. 둘 다 없으면 빈 글(둘째 줄이 없다)."""
    out = _meter(tmp_path, """
const act = (busy, waiting) => ({ busyAgents: new Set(busy), waitingAgents: new Set(waiting) })
out([
  m.agentHubStatus({ dot: 'waiting', activity: act(['a', 'b', 'c'], ['c']) }),
  m.agentHubStatus({ dot: 'busy', activity: act(['m1', 'm2', 'm3', 'm4', 'm5', 'm6'], []) }),
  m.agentHubStatus({ dot: 'waiting', activity: act(['x'], ['x']) }),
  m.agentHubStatus({ dot: null, activity: act(['a', 'b'], []) }),
  m.agentHubStatus({ dot: 'waiting', activity: null }),
  m.agentHubStatus({ dot: 'busy' }),
  m.agentHubStatus({ dot: null, activity: act([], []) }),
  m.agentHubStatus({}),
  m.agentHubStatus(),
])
""")
    assert out == [
        "A run is waiting for your approval · 2 working, 1 waiting for you",
        "A run is in progress · 6 working",
        "A run is waiting for your approval · 1 waiting for you",       # 한 에이전트의 기다림은 하나
        "2 working",
        "A run is waiting for your approval",
        "A run is in progress",
        "", "", "",
    ]


# ── runNotify.js · notifySettings.js ──────────────────────────────────────────

def _decide(tmp_path, *cases):
    base = {"kind": "finished", "enabled": True, "permission": "granted", "visible": False, "focused": False,
            "key": "run:a", "now": 100_000, "recent": []}
    return _js(tmp_path, "runNotify.js", *(("decideNotice", [{**base, **c}]) for c in cases))


def test_run_notify_decision_order_and_focus(tmp_path):
    """꺼짐 → 권한 없음 → 보이고 포커스 있음 → 알릴 일 아님 → 쿨다운 순으로 첫 사유가 이유다. 창이 숨었거나 포커스가 없으면 보낸다."""
    out = _decide(tmp_path,
                  {}, {"enabled": False}, {"permission": "default"}, {"permission": "denied"}, {"permission": "unsupported"},
                  {"visible": True, "focused": True}, {"visible": True, "focused": False}, {"visible": False, "focused": True},
                  {"kind": None}, {"kind": None, "visible": True, "focused": True})
    assert [(o["send"], o["reason"]) for o in out] == [
        (True, "send"), (False, "disabled"), (False, "no-permission"), (False, "no-permission"), (False, "no-permission"),
        (False, "focused"), (True, "send"), (True, "send"), (False, "not-noteworthy"), (False, "focused")]
    assert out[0]["recent"] == [["run:a", 100_000]]
    assert out[1]["recent"] == []          # 보내지 않으면 기억도 안 한다


def test_run_notify_cooldown_is_per_key_and_five_seconds(tmp_path):
    recent = [["run:a", 100_000]]
    out = _decide(tmp_path, {"recent": recent, "now": 104_999}, {"recent": recent, "now": 105_000},
                  {"recent": recent, "now": 101_000, "key": "run:b"})
    assert [(o["send"], o["reason"]) for o in out] == [(False, "cooldown"), (True, "send"), (True, "send")]
    assert out[1]["recent"] == [["run:a", 105_000]]                      # 같은 키는 새 시각으로 갈아 끼운다
    assert out[2]["recent"] == [["run:b", 101_000], ["run:a", 100_000]]


def test_run_notify_remembers_at_most_fifty_keys(tmp_path):
    recent = [[f"k{i}", 1] for i in range(50)]
    out = _decide(tmp_path, {"recent": recent, "key": "new", "now": 99_999_999})[0]
    assert out["send"] is True and len(out["recent"]) == 50
    assert out["recent"][0] == ["new", 99_999_999] and ["k49", 1] not in out["recent"]


def test_run_notify_kinds_and_text(tmp_path):
    out = _js(tmp_path, "runNotify.js",
              ("endedKind", ["completed"]), ("endedKind", ["failed"]), ("endedKind", ["timeout"]), ("endedKind", ["aborted_budget"]),
              ("endedKind", ["error"]), ("endedKind", ["stopped"]), ("endedKind", ["running"]), ("endedKind", ["__undef__"]),
              ("noticeText", ["finished", "Pipeline"]), ("noticeText", ["failed", " Pipeline "]),
              ("noticeText", ["waiting", "Pipeline", "final_critic"]), ("noticeText", ["waiting", "Pipeline"]))
    assert out[:8] == ["finished", "failed", "failed", "failed", "failed", None, None, None]    # 사람이 멈춘 것은 알리지 않는다
    assert out[8] == {"title": "Run finished", "body": "Pipeline"}
    assert out[9] == {"title": "Run failed", "body": "Pipeline"}
    assert out[10] == {"title": "Needs you", "body": "Pipeline · Final Critic"}
    assert out[11] == {"title": "Needs you", "body": "Pipeline"}


def test_verification_failed_reads_as_a_failure_on_screen(tmp_path):
    """검증 미통과(D410)는 라벨 · 상태색 · 알림 어디서도 완료로 읽히지 않는다 — 기존 실패와 같은 스타일을 쓰고 날 이름을 보이지 않는다."""
    s = "verification_failed"
    out = _js(tmp_path, "format.js", ("statusLabel", [s]), ("statusLabel", ["failed"]))
    assert out == ["Verification failed", "Failed"], "날 상태 이름이 화면에 보이면 안 된다"
    style = _js(tmp_path, "statusStyle.js", ("stateTone", [s]), ("stateTone", ["failed"]), ("stateColor", [s]), ("stateColor", ["failed"]))
    assert style == ["err", "err", "var(--color-err)", "var(--color-err)"]
    assert _js(tmp_path, "runNotify.js", ("endedKind", [s]), ("endedKind", ["completed"])) == ["failed", "finished"], \
        "끝났어도 '완료' 알림이 아니라 '실패' 알림이다"


def test_a_recovered_429_does_not_turn_a_verification_failure_into_a_usage_limit_on_screen(tmp_path):
    """검증 미통과 run(D413)의 한도 초과는 백엔드가 이미 가렸다 — 최상위 `usage_limit` 이 없으면 앞 회차에 회복한 429 가 노드 기록에 남아 있어도 화면은
    검증 실패로 읽는다(독립 검토 P2: `extractUsageLimit` 이 `node_executions` 를 역순으로 다시 훑어 `Verification failed` 배지를 `Usage limited` 로 바꿨다)."""
    limit = {"status": "usage_limited", "reason": "429 Too Many Requests", "provider": "anthropic", "resets_at": None}
    recovered = {"node": "worker", "status": "failed", "error": "429 Too Many Requests",
                 "status_detail": "usage_limited", "usage_limit": limit}
    run = {"status": "verification_failed", "node_executions": [recovered, {"node": "worker", "status": "ok"}, {"node": "judge", "status": "ok"}]}
    marked = {**run, "status_detail": "usage_limited", "usage_limit": limit}      # 판정자의 마지막 호출이 막혀 백엔드가 가린 run
    out = _js(tmp_path, "format.js",
              ("extractUsageLimit", [run]), ("effectiveStatus", [run]),
              ("extractUsageLimit", [marked]), ("effectiveStatus", [marked]),
              ("effectiveStatus", [{**run, "status": "failed"}]))                  # 그 밖의 실패는 종전대로 노드 기록을 훑는다
    assert out[0] is None and out[1] == "verification_failed"
    assert out[2]["status"] == "usage_limited" and out[3] == "usage_limited"
    assert out[4] == "usage_limited"


def test_usage_limit_reads_as_one_english_phrase_and_never_the_server_korean_label(tmp_path):
    """사용량 한도(ui-overhaul S26 · C13) - 화면 글은 영어 한 벌 `Usage limit reached` 다. 서버가 `usage_limit` 에 실어 보내는 한국어 `label` 과 `label_en` 은
    옮겨 담지 않는다(백엔드는 그대로이고 화면이 자기 글을 그린다) - 화면이 읽는 값 어디에도 한글이 없다."""
    server = {"status": "usage_limited", "label": "연결된 계정 사용량 초과", "label_en": "Connected account usage limit exceeded",
              "provider": "claude", "kind": "five_hour_limit", "email": "limit-user@example.com", "resets_at": "2026-10-14T15:30:00+00:00"}
    inferred = {"status": "failed", "error": "429 Too Many Requests"}          # 서버가 라벨을 안 준 실패는 화면이 글로 알아본다
    out = _js(tmp_path, "format.js", ("statusLabel", ["usage_limited"]), ("extractUsageLimit", [{"usage_limit": server}]),
              ("extractUsageLimit", [inferred]), ("effectiveStatus", [{"usage_limit": server}]))
    assert out[0] == "Usage limit reached"
    assert out[1] == {"status": "usage_limited", "email": "limit-user@example.com", "resets_at": "2026-10-14T15:30:00+00:00",
                      "reason": None, "provider": "claude"}, "정규화한 값은 서버의 label · label_en 을 싣지 않는다"
    assert out[2]["status"] == "usage_limited" and out[2]["reason"] == "429 Too Many Requests"
    assert out[3] == "usage_limited"
    hangul = re.compile("[ᄀ-ᇿ㄰-㆏가-힯]")
    assert not hangul.search(json.dumps(out, ensure_ascii=False)), "영어 화면이 읽는 값에 한글이 있다"
    source = (LIB / "format.js").read_text(encoding="utf-8")
    assert "USAGE_LIMITED_LABEL_KO" not in source and "label_ko" not in source, "한국어 라벨 상수 · 칸을 되살리지 않는다"


def test_run_notify_chime_plays_two_notes_and_survives_a_broken_context(tmp_path):
    """`playChime(Ctor)` 는 주입한 가짜 컨텍스트에 두 음을 만들고, 컨텍스트가 없거나 던지면 조용히 false 다."""
    node = _node()
    script = tmp_path / "chime.mjs"
    script.write_text(r"""
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.argv[2]).href)
const made = { osc: 0, started: 0, resumed: 0 }
class Fake {
  constructor() { this.state = 'suspended'; this.currentTime = 0; this.destination = {} }
  resume() { made.resumed += 1 }
  createOscillator() { made.osc += 1; return { frequency: {}, connect() {}, start() { made.started += 1 }, stop() {} } }
  createGain() { return { gain: { setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {} } }
}
const ok = mod.playChime(Fake)
const none = mod.warmChime(null)
console.log(JSON.stringify({ ok, none, made, plan: mod.chimePlan().length }))
""", encoding="utf-8")
    proc = subprocess.run([node, str(script), str(LIB / "runNotify.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    got = json.loads(proc.stdout)
    assert got == {"ok": True, "none": False, "made": {"osc": 2, "started": 2, "resumed": 1}, "plan": 2}
    # 컨텍스트가 없으면 false — 새 프로세스로(모듈이 컨텍스트 하나를 들고 있다)
    script.write_text(r"""
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.argv[2]).href)
class Boom { constructor() { throw new Error('no audio') } }
console.log(JSON.stringify({ none: mod.warmChime(null), boom: mod.playChime(Boom) }))
""", encoding="utf-8")
    proc = subprocess.run([node, str(script), str(LIB / "runNotify.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout) == {"none": False, "boom": False}


def test_notify_settings_default_to_on_and_read_odd_values_as_default(tmp_path):
    out = _js(tmp_path, "notifyRules.js",
              ("parseSettings", [None, None, None]), ("parseSettings", ["off", "off", "1"]), ("parseSettings", ["on", "x", "0"]),
              ("parseSettings", ["", "", ""]))
    assert out[0] == {"on": True, "sound": True, "asked": False}
    assert out[1] == {"on": False, "sound": False, "asked": True}
    assert out[2] == {"on": True, "sound": True, "asked": False}
    assert out[3] == {"on": True, "sound": True, "asked": False}


# ── commandItems.js ───────────────────────────────────────────────────────────

TABS = [{"id": "t-one", "label": "Alpha", "desc": "First tab about widgets"}, {"id": "t-two", "label": "Beta Release", "desc": "Second tab"},
        {"id": "t-three", "label": "Usage", "desc": "Quota and limits"}]
ROSTER = [{"id": "a1", "name": "Claude Code", "description": "coding agent"}, {"id": "del", "name": "Del", "platform_agent": "del"},
          {"id": "a2", "name": "Codex"}]
ACTIONS = [{"id": "settings", "label": "Open Settings", "keywords": ["preferences"]},
           {"id": "find", "label": "Find in conversation", "shortcut": "Ctrl F"}]
TEAMS = [{"id": "p1", "name": "Pipeline", "description": "chain of steps", "verified": True}, {"id": "p2", "name": "Research", "description": ""}]


def _arrange(tmp_path, query, recent=(), **over):
    src = {"tabs": TABS, "activeTab": "t-two", "roster": ROSTER, "actions": ACTIONS, "teams": TEAMS}
    src.update(over)
    out = _js(tmp_path, "commandItems.js", ("buildItems", [src]))[0]
    arranged = _js(tmp_path, "commandItems.js", ("arrange", [out, query, list(recent)]))[0]
    return out, arranged


def _shape(arranged):
    return [("H:" + r["label"]) if r["type"] == "header" else r["item"]["id"] for r in arranged["rows"]]


def test_command_items_rank_and_group(tmp_path):
    """검색어가 없으면 Recent → Go to → Agents → Actions → Teams, 있으면 매치만 그룹별로 점수 순."""
    items, empty = _arrange(tmp_path, "")
    assert _shape(empty) == ["H:Go to", "tab:t-one", "tab:t-two", "tab:t-three", "H:Agents", "agent:a1", "agent:a2",
                             "H:Actions", "action:settings", "action:find", "H:Agent Teams", "team:p1", "team:p2"]
    ids = [i["id"] for i in items]
    assert "agent:del" not in ids                                       # Del 은 Chat 의 기본 상대라 Go to › Chat 이 곧 그것이다
    tab_two = next(i for i in items if i["id"] == "tab:t-two")
    assert tab_two["hint"] == "current" and next(i for i in items if i["id"] == "tab:t-one")["hint"] == ""
    assert next(i for i in items if i["id"] == "action:find")["shortcut"] == "Ctrl F"
    assert next(i for i in items if i["id"] == "team:p1")["badge"] == "Verified"
    # 점수 다섯 단계 — 정확(100) · 접두(80) · 단어 접두(60) · 부분(40) · 키워드(20)
    scores = _js(tmp_path, "commandItems.js", *(("score", [{"label": "Beta Release", "sub": "", "keywords": ["quota notes"]}, q])
                                              for q in ("beta release", "bet", "rel", "eleas", "quota", "zzz", "")))
    assert scores == [100, 80, 60, 40, 20, 0, 1]
    _, usage = _arrange(tmp_path, "usage")
    assert _shape(usage)[:2] == ["H:Go to", "tab:t-three"]              # 라벨 정확 일치가 맨 위
    _, rel = _arrange(tmp_path, "rel")
    assert _shape(rel) == ["H:Go to", "tab:t-two"]                      # 단어 접두 — 다른 항목은 제외
    _, none = _arrange(tmp_path, "nothing matches this")
    assert none == {"rows": [], "flat": []}


def test_command_items_groups_follow_the_best_score(tmp_path):
    """검색어에 가장 잘 맞는 그룹이 위로 온다 — 동점이면 기본 순서."""
    _, out = _arrange(tmp_path, "pipe")
    assert _shape(out) == ["H:Agent Teams", "team:p1"]
    _, out = _arrange(tmp_path, "co")                                   # `Chat with Claude Code` · `Chat with Codex` 는 단어 접두(60) 동점 — 원래 순서
    assert _shape(out)[0] == "H:Agents"
    assert [r["item"]["id"] for r in out["rows"] if r["type"] == "item"][:2] == ["agent:a1", "agent:a2"]


def test_command_items_recent_rules(tmp_path):
    """Recent 는 지금 있는 항목만 최대 6, 맨 앞, 중복 제거. 검색어가 있으면 Recent 는 안 보인다."""
    recent = ["team:p2", "tab:gone", "agent:a1", "team:p2"]
    _, out = _arrange(tmp_path, "", recent)
    assert _shape(out)[:4] == ["H:Recent", "team:p2", "agent:a1", "H:Go to"]
    _, many = _arrange(tmp_path, "", ["tab:t-one", "tab:t-two", "tab:t-three", "agent:a1", "agent:a2", "action:settings", "action:find"])
    assert _shape(many).index("H:Go to") == 7                           # 헤더 + 여섯
    _, typed = _arrange(tmp_path, "a", recent)
    assert "H:Recent" not in _shape(typed)
    kept = _js(tmp_path, "commandItems.js", ("pushRecent", [["a", "b", "c"], "b"]), ("pushRecent", [[], "x"]),
               ("pushRecent", [[str(i) for i in range(8)], "new"]), ("pushRecent", ["junk", "x"]),
               ("parseRecent", ['["a","b",3,"",null]']), ("parseRecent", ["not json"]), ("parseRecent", ['{"a":1}']),
               ("parseRecent", ["__undef__"]), ("parseRecent", [json.dumps([str(i) for i in range(20)])]))
    assert kept[0] == ["b", "a", "c"] and kept[1] == ["x"] and kept[2] == ["new"] + [str(i) for i in range(7)]
    assert kept[3] == ["x"]
    assert kept[4] == ["a", "b"] and kept[5] == [] and kept[6] == [] and kept[7] == []
    assert kept[8] == [str(i) for i in range(8)]


def test_command_items_cap_and_junk_sources(tmp_path):
    """항목은 최대 40개, 이상한 소스 항목은 건너뛴다."""
    many = [{"id": f"x{i}", "name": f"Team {i}", "description": ""} for i in range(60)]
    _, out = _arrange(tmp_path, "team", teams=many)
    assert len([r for r in out["rows"] if r["type"] == "item"]) == 40
    items, _ = _arrange(tmp_path, "", tabs=[None, {"label": "no id"}, TABS[0]], roster=[None, {"name": "no id"}],
                        actions=[None, {"label": "no id"}, {"id": "ok", "label": "Fine", "run": "__undef__"}], teams=[None, {"name": "no id"}])
    assert [i["id"] for i in items] == ["tab:t-one", "action:ok"]


def test_command_items_has_no_tab_id_literals():
    """팔레트가 탭 id · 라벨을 다시 적으면 `App.jsx` 의 `TABS` 와 갈라진다 — 모듈과 컴포넌트에 탭 id 따옴표 리터럴이 없다."""
    import re
    forbidden = re.compile(r"""['"](chat|org|agents|bench|runs|stats)['"]""")
    for rel in ("lib/commandItems.js", "components/app/CommandPalette.jsx"):
        text = (REPO_ROOT / "frontend" / "src" / rel).read_text(encoding="utf-8")
        assert not forbidden.search(text), f"{rel} 에 탭 id 리터럴이 있다 — App.jsx 의 TABS 를 prop 으로 받아라"
    app = (REPO_ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    # 이 PC 에서 앱을 연 멤버의 팔레트(#406 의 옵션 2)도 같은 표를 거른 것이다 - 탭 id · 라벨을 다시 적지 않는다
    assert "tabs={member ? MEMBER_PALETTE_TABS : appsOn ? PALETTE_TABS : PALETTE_NO_APPS}" in app and "PALETTE_TABS = TABS.map(" in app
    assert "PALETTE_NO_APPS = PALETTE_TABS.filter(" in app             # MCP 가 없는 설치(공개판)는 Apps 자리를 뺀 같은 표다(D663)
    assert "MEMBER_PALETTE_TABS = PALETTE_TABS.filter(" in app


# ── tabPlaces.js (WP02 · D224 · D517 — 탭이 아닌 자리와 옛 탭 id) ─────────────────────
# 옛 Team 탭(`org`)은 Agent Hub 의 Agent Teams 구역, 옛 Apps 탭(`apps`)은 Agent Hub 의 에이전트 상세 › Apps, 옛 Memory 탭(`memory`)은 Settings › Memory 가 됐다.
# ⌘K 최근 항목(`tab:org` · `tab:apps` · `tab:memory`)과 화면 안의 이동(`open('org')`)이 옛 id 를 들고 있어, 그 id 가 어디를 여는지는 이 모듈 하나가 정한다.
# App.jsx 가 탐색을 이 모듈로 풀고 팔레트의 Go to 에 자리를 붙이는지도 소스로 잰다.

APP_JSX = REPO_ROOT / "frontend" / "src" / "App.jsx"
# `test_tab_roles` 와 같은 자르기 — 탭 정의의 출처는 App.jsx 의 세 배열이다(D660 - Inbox · Tasks 가 레일을 떠나 `TABS_CHAT_VIEWS` 에 든다)
_TAB_RE = re.compile(r"\{\s*id:\s*'([^']+)'\s*,\s*label:\s*'([^']+)'")


def _tab_ids(src: str) -> set[str]:
    ids: set[str] = set()
    for name in ("TABS_NABLA", "TABS_CHAT_VIEWS", "TABS_STUDIO_VIEWS", "TABS_AUX"):
        i = src.index(f"const {name} = [")
        ids |= {tid for tid, _ in _TAB_RE.findall(src[i:src.index("\n]", i)])}
    return ids


def _places(tmp_path) -> list[dict]:
    """`PLACES` 는 함수가 아니라 `_js` 로 못 부른다 — 모듈을 직접 불러 값을 읽는다."""
    node = _node()
    script = tmp_path / "places.mjs"
    script.write_text("import { pathToFileURL } from 'node:url'\n"
                      "const mod = await import(pathToFileURL(process.argv[2]).href)\n"
                      "console.log(JSON.stringify(mod.PLACES))\n", encoding="utf-8")
    proc = subprocess.run([node, str(script), str(LIB / "tabPlaces.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _body(src: str, name: str) -> str:
    """컴포넌트 본문 최상위(2칸)의 `const <name> = (` 부터 다음 최상위 `const` 앞까지."""
    i = src.index(f"  const {name} = (")
    j = src.find("\n  const ", i + 1)
    return src[i:j if j != -1 else len(src)]


def test_old_tab_ids_open_their_places(tmp_path):
    org, apps, memory, repository, agents, unknown = _js(tmp_path, "tabPlaces.js", *(("tabPlace", [i]) for i in ("org", "apps", "memory", "repository", "agents", "no-such-tab")))
    assert org == {"tab": "agents", "section": "teams", "settings": None}
    assert apps == {"tab": "agents", "section": "apps", "settings": None}         # 옛 Apps 탭은 Agent Hub 의 에이전트(상세가 열려 있으면 그 Apps 보기)다
    assert memory == {"tab": None, "section": None, "settings": "memory"}
    assert repository == {"tab": "skills", "section": None, "settings": None}       # 옛 별칭(D177)은 그대로다
    assert agents == {"tab": "agents", "section": None, "settings": None}
    assert unknown == {"tab": "no-such-tab", "section": None, "settings": None}    # 모르는 id 는 탭 id 그대로 — 막는 것은 App 의 TABS 다


def test_places_are_the_three_old_tabs_and_point_at_real_tabs(tmp_path):
    places = _places(tmp_path)
    assert [p["id"] for p in places] == ["org", "apps", "memory"]
    assert [p["label"] for p in places] == ["Agent Teams", "Apps", "Memory"]
    assert all(isinstance(p.get("desc"), str) and p["desc"].strip() for p in places), places
    tabs = _tab_ids(APP_JSX.read_text(encoding="utf-8"))
    assert {"chat", "agents", "skills", "automations"} <= tabs, tabs              # 양성 대조 — 배열을 실제로 읽었다
    assert all(p["tab"] in tabs for p in places if p.get("tab")), places          # 구역이 든 탭이 실제 탭이다
    assert not {p["id"] for p in places} & tabs, tabs                              # 자리는 탭 배열에 다시 서지 않는다


def test_the_tab_parser_catches_a_place_that_comes_back_as_a_tab(tmp_path):
    """음성 대조 — 옛 Team 줄이 탭 배열에 되살아나면 위 시험의 겹침 검사가 잡는다."""
    stray = ("const TABS_NABLA = [\n  { id: 'chat', label: 'Chat', icon: IconChat },\n  { id: 'org', label: 'Team', icon: IconHammer },\n]\n"
             "const TABS_CHAT_VIEWS = [\n  { id: 'inbox', label: 'Inbox', icon: IconInbox },\n]\n"
             "const TABS_STUDIO_VIEWS = [\n  { id: 'skills', label: 'Skills', icon: IconBook },\n]\n"
             "const TABS_AUX = [\n  { id: 'runs', label: 'Runs', icon: IconActivity },\n]\n")
    tabs = _tab_ids(stray)
    assert tabs == {"chat", "org", "inbox", "skills", "runs"}
    assert {p["id"] for p in _places(tmp_path)} & tabs == {"org"}


def test_app_resolves_navigation_through_tab_place():
    app = APP_JSX.read_text(encoding="utf-8")
    assert re.search(r"^import \{[^}]*\btabPlace\b[^}]*\} from '\./lib/tabPlaces\.js'", app, re.M), "App.jsx 가 tabPlace 를 import 하지 않는다"
    for name in ("go", "goSidebar"):
        assert "tabPlace(" in _body(app, name), f"App.jsx 의 {name} 가 id 를 tabPlace 로 풀지 않는다"
    assert "repositoryTabId" not in app                                            # 별칭 풀이는 tabPlaces.js 한 곳이다
    start = app.index("PALETTE_TABS = TABS.map(")
    statement = app[start:app.index("\n\n", start)]
    assert ".concat(PLACES" in statement, statement                                # 팔레트의 Go to 는 탭 뒤에 자리를 붙인다


# ── chatFind.js (순환 · 개수 문구 - 터미널 찾기가 쓴다) ──────────────────────────────

def test_chat_find_step_and_label(tmp_path):
    out = _js(tmp_path, "chatFind.js",
              ("stepIndex", [0, 3, 1]), ("stepIndex", [2, 3, 1]), ("stepIndex", [0, 3, -1]), ("stepIndex", [-1, 3, 1]), ("stepIndex", [-1, 3, -1]),
              ("stepIndex", [0, 0, 1]), ("stepIndex", [5, 3, 1]),
              ("countLabel", [1, 5, "x"]), ("countLabel", [0, 0, "x"]), ("countLabel", [0, 0, "  "]), ("countLabel", [-1, 2, "x"]),
              ("countLabel", [0, 4, None]))
    assert out[:7] == [1, 0, 2, 0, 2, -1, 0]
    assert out[7:] == ["2/5", "No matches", "", "1/2", ""]


# ── findEngine.js (Traycer find-text 를 옮긴 것 — 터미널 찾기가 쓰는 글자 그대로 찾기) ─────────────
# 같이 옮겼던 화면 안 찾기 엔진(하이라이터 · `FindEngine` · `isFindEngineSupported`)은 쓰던 대화 안 찾기가 D654 에서 사라져 걷었다.

def test_find_engine_text(tmp_path):
    """글자 그대로 · 비중첩 일치, 오프셋은 원문 기준. 소문자화가 글자를 늘리는 글자(İ)도 원문 오프셋으로 돌려준다."""
    def m(text, query, case=False):
        return ("findTextMatches", [text, query, case])
    out = _js(tmp_path, "findEngine.js",
              m("aaaa", "aa"), m("Hello hello HELLO", "hello"), m("Hello hello HELLO", "hello", True), m("a.b axb a.b", "a.b"),
              m("재시도 루프 재시도", "재시도"), m("x 😀 y 😀", "😀"), m("anything", ""), m("", "x"), m("abc", "abcd"),
              m("İstanbul İ", "stanbul"), m("İİ", "i̇"), m(None, "x"), m("x", None))
    assert out[0] == [{"offset": 0, "length": 2}, {"offset": 2, "length": 2}]               # 비중첩
    assert [x["offset"] for x in out[1]] == [0, 6, 12] and [x["offset"] for x in out[2]] == [6]
    assert out[3] == [{"offset": 0, "length": 3}, {"offset": 8, "length": 3}]              # 정규식 문자는 글자 그대로
    assert [x["offset"] for x in out[4]] == [0, 7]
    assert [x["offset"] for x in out[5]] == [2, 7] and out[5][0]["length"] == 2             # 이모지는 UTF-16 쌍(길이 2)
    assert out[6] == [] and out[7] == [] and out[8] == []
    assert out[9] == [{"offset": 1, "length": 7}]                                           # İ 가 i+점으로 늘어도 원문 기준 오프셋
    assert len(out[10]) == 2 and out[10][1]["offset"] == 1                                  # 결합 점 글자도 원문 기준
    assert out[11] == [] and out[12] == []


# ── termFind.js ───────────────────────────────────────────────────────────────

def _line(row, text, wrapped=False, cells=None, ends=None):
    return {"row": row, "text": text, "isWrapped": wrapped, "cells": cells, "ends": ends}


def _find(tmp_path, lines, query, **opts):
    return _js(tmp_path, "termFind.js", ("findInLines", [lines, query, opts]))[0]


def test_term_find_lines_plain_wrapped_and_wide(tmp_path):
    """한 줄 · 줄바꿈으로 이어진 두 줄에 걸친 일치 · 한글(2칸) 뒤 일치의 칸 오프셋 · 대소문자 · 빈 검색어 · 일치 없음."""
    plain = [_line(0, "hello needle world"), _line(1, "nothing"), _line(2, "Needle again NEEDLE")]
    assert _find(tmp_path, plain, "needle") == [{"row": 0, "col": 6, "len": 6}, {"row": 2, "col": 0, "len": 6}, {"row": 2, "col": 13, "len": 6}]
    assert _find(tmp_path, plain, "needle", matchCase=True) == [{"row": 0, "col": 6, "len": 6}]
    assert _find(tmp_path, plain, "") == [] and _find(tmp_path, plain, "zzz") == [] and _find(tmp_path, [], "x") == []
    # 폭 10 에서 꺾인 한 논리 줄: "abcdefghij" + "klmnop" — `ijkl` 은 줄 끝 두 칸 + 다음 줄 두 칸
    wrapped = [_line(5, "abcdefghij"), _line(6, "klmnop", wrapped=True), _line(7, "ijkl elsewhere")]
    assert _find(tmp_path, wrapped, "ijkl", cols=10) == [{"row": 5, "col": 8, "len": 4}, {"row": 7, "col": 0, "len": 4}]
    # 세 줄에 걸치면 가운데 줄은 `cols` 칸을 통째로 센다
    three = [_line(0, "xx" + "a" * 8), _line(1, "b" * 10, wrapped=True), _line(2, "cc", wrapped=True)]
    got = _find(tmp_path, three, "a" + "b" * 10 + "c", cols=10)
    assert got == [{"row": 0, "col": 9, "len": 12}]                       # (10-9) + (2-0-1)*10 + 1
    # 한글은 2칸 — "한글abc" 는 문자 0..4 가 칸 0,2,4,5,6 에서 시작한다
    wide = [_line(0, "한글abc", cells=[0, 2, 4, 5, 6], ends=[2, 4, 5, 6, 7])]
    assert _find(tmp_path, wide, "abc") == [{"row": 0, "col": 4, "len": 3}]
    assert _find(tmp_path, wide, "글") == [{"row": 0, "col": 2, "len": 2}]
    assert _find(tmp_path, wide, "글a") == [{"row": 0, "col": 2, "len": 3}]
    # 지도가 없는 줄은 항등이다(ASCII 만)
    assert _find(tmp_path, [_line(3, "xxabc")], "abc") == [{"row": 3, "col": 2, "len": 3}]


def test_term_find_reads_a_buffer_without_cell_scans_for_ascii_rows(tmp_path):
    """`readBufferLines` — 이어지는 줄은 오른쪽 공백을 안 지우고, 마지막 줄만 지운다. 칸 지도는 ASCII 밖 글자가 든 줄에서만 만든다(getCell 호출 수로 잰다)."""
    node = _node()
    script = tmp_path / "buf.mjs"
    script.write_text(r"""
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.argv[2]).href)
let cellReads = 0
const cell = (chars, width) => ({ getChars: () => chars, getWidth: () => width })
const mk = (text, wrapped, cells) => ({
  isWrapped: wrapped, length: 12,
  translateToString: (trim) => (trim ? text.replace(/\s+$/, '') : text.padEnd(12, ' ')),
  getCell: (x) => { cellReads += 1; return cells[x] || cell('', 1) },
})
// 한글 두 글자(각 2칸 = 앞 칸 + 폭 0 뒤 칸) 다음에 abc
const korean = [cell('한', 2), cell('', 0), cell('글', 2), cell('', 0), cell('a', 1), cell('b', 1), cell('c', 1)]
const rows = [mk('plain ascii   ', false, []), mk('wrapped   ', false, []), mk('tail  ', true, []), mk('한글abc', false, korean)]
const buffer = { length: rows.length, getLine: (i) => rows[i] }
const lines = mod.readBufferLines(buffer)
console.log(JSON.stringify({
  texts: lines.map((l) => l.text), wrapped: lines.map((l) => l.isWrapped), rowsAre: lines.map((l) => l.row),
  mapped: lines.map((l) => l.cells !== null), cells: lines[3].cells, ends: lines[3].ends, cellReads,
  found: mod.findInLines(lines, 'abc', { cols: 12 }),
  across: mod.findInLines(lines, 'd     ta', { cols: 12 }),
}))
""", encoding="utf-8")
    proc = subprocess.run([node, str(script), str(LIB / "termFind.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    got = json.loads(proc.stdout)
    assert got["texts"] == ["plain ascii", "wrapped     ", "tail", "한글abc"]     # 다음 줄이 이어지는 줄(폭 12 로 채운 'wrapped     ')만 공백을 남긴다
    assert got["wrapped"] == [False, False, True, False] and got["rowsAre"] == [0, 1, 2, 3]
    assert got["mapped"] == [False, False, False, True]                         # 칸 지도는 ASCII 밖 글자가 든 줄에서만
    assert got["cells"][:5] == [0, 2, 4, 5, 6] and got["ends"][:5] == [2, 4, 5, 6, 7]    # 뒤는 빈 칸(각각 공백 한 글자) — 글자 수만큼만 쓰인다
    assert got["cellReads"] == 12                                               # 한 줄 12칸만 읽었다(ASCII 세 줄은 한 칸도 안 읽음)
    assert got["found"] == [{"row": 3, "col": 4, "len": 3}]
    assert got["across"] == [{"row": 1, "col": 6, "len": 8}]                    # 꺾인 두 줄에 걸친 일치: 첫 줄 끝 6칸 + 다음 줄 2칸


def test_term_find_scales_to_a_long_scrollback(tmp_path):
    """스크롤백 5,000줄 규모에서도 한 번 찾는 데 오래 걸리지 않는다(순수 부분만 — 시간 상한은 넉넉하게 5초)."""
    import time
    lines = [_line(i, f"line {i} some output text here", wrapped=False) for i in range(5000)]
    lines[4321]["text"] = "line 4321 the NEEDLE is here"
    t0 = time.time()
    out = _find(tmp_path, lines, "needle")
    assert out == [{"row": 4321, "col": 14, "len": 6}]
    assert time.time() - t0 < 5


def test_command_items_every_visible_item_is_reachable_by_keyboard(tmp_path):
    """검색어가 없으면 전부 그린다 — `flat`(키보드가 고르는 목록)은 `rows` 의 항목과 같은 수 · 같은 순서다(예전엔 `flat` 만 46개로 잘려 47번째 뒤 팀이 보이지만 닿지 않았다)."""
    many = [{"id": f"x{i}", "name": f"Team {i}", "description": ""} for i in range(120)]
    items, empty = _arrange(tmp_path, "", teams=many)
    visible = [r["item"]["id"] for r in empty["rows"] if r["type"] == "item"]
    assert len(visible) == len(items) and len(visible) > 100
    assert [i["id"] for i in empty["flat"]] == visible
    # 검색어가 있으면 40개로 자르되 보이는 것과 고를 수 있는 것이 같다
    _, typed = _arrange(tmp_path, "team", teams=many)
    shown = [r["item"]["id"] for r in typed["rows"] if r["type"] == "item"]
    assert len(shown) == 40 and [i["id"] for i in typed["flat"]] == shown


# ── terminalKeys.js ────────────────────────────────────────────────────────────
WIN, LINUX, MAC = "Win32", "Linux x86_64", "MacIntel"


def _keydown(key, key_code, **mods):
    return {"type": "keydown", "key": key, "keyCode": key_code,
            "ctrlKey": False, "shiftKey": False, "altKey": False, "metaKey": False, **mods}


TERMINAL_KEYS = [
    ("Ctrl+V on Windows", _keydown("v", 86, ctrlKey=True), WIN, "paste"),
    ("Ctrl+Shift+V on Windows", _keydown("V", 86, ctrlKey=True, shiftKey=True), WIN, "paste"),
    ("Ctrl+V on Linux", _keydown("v", 86, ctrlKey=True), LINUX, "paste"),
    ("Ctrl+V on another layout", _keydown("м", 86, ctrlKey=True), WIN, "paste"),
    ("Ctrl+V on a Mac stays ^V", _keydown("v", 86, ctrlKey=True), MAC, None),
    ("Cmd+V on a Mac", _keydown("v", 86, metaKey=True), MAC, None),
    ("Ctrl+Alt+V", _keydown("v", 86, ctrlKey=True, altKey=True), WIN, None),
    ("Ctrl+Meta+V", _keydown("v", 86, ctrlKey=True, metaKey=True), WIN, None),
    ("plain v", _keydown("v", 86), WIN, None),
    ("Ctrl+C stays ETX", _keydown("c", 67, ctrlKey=True), WIN, None),
    ("Ctrl+Shift+C", _keydown("C", 67, ctrlKey=True, shiftKey=True), WIN, None),
    ("Ctrl+Shift+F on Windows", _keydown("F", 70, ctrlKey=True, shiftKey=True), WIN, "find"),
    ("Ctrl+Shift+F on a Mac", _keydown("F", 70, ctrlKey=True, shiftKey=True), MAC, "find"),
    ("Ctrl+F stays the TUI's", _keydown("f", 70, ctrlKey=True), WIN, None),
    ("Cmd+F on a Mac", _keydown("f", 70, metaKey=True), MAC, "find"),
    ("Cmd+Shift+F on a Mac", _keydown("F", 70, metaKey=True, shiftKey=True), MAC, None),
    ("the Windows key and F", _keydown("f", 70, metaKey=True), WIN, None),
    ("keyup of Ctrl+V", {**_keydown("v", 86, ctrlKey=True), "type": "keyup"}, WIN, None),
]


def test_terminal_keys_take_only_paste_and_find_ahead_of_xterm(tmp_path):
    got = _js(tmp_path, "terminalKeys.js", *[("terminalKeyIntent", [event, platform]) for _, event, platform, _ in TERMINAL_KEYS])
    assert list(zip([name for name, *_ in TERMINAL_KEYS], got)) == [(name, want) for name, _, _, want in TERMINAL_KEYS]


def test_the_find_button_names_the_key_of_this_computer(tmp_path):
    got = _js(tmp_path, "terminalKeys.js", *[("findInTerminalLabel", [platform]) for platform in (WIN, LINUX, MAC)])
    assert got == ["Find in terminal (Ctrl+Shift+F)", "Find in terminal (Ctrl+Shift+F)", "Find in terminal (⌘F)"]


# Ctrl+C 는 고른 글이 있을 때만 복사다(D640) - 없으면 위 표처럼 CLI 의 ^C(ETX)다. 맥은 ⌘C 가 복사라 Ctrl+C 를 늘 CLI 에 둔다.
# 이 처리기는 모든 터미널 표면(로그인 창 · 에이전트 터미널 · 노드 패널 · 대화 보기 · Chat 옆 칸)의 TerminalView 하나다.
TERMINAL_COPY_KEYS = [
    ("Ctrl+C with a selection on Windows", _keydown("c", 67, ctrlKey=True), WIN, True, "copy"),
    ("Ctrl+C with a selection on Linux", _keydown("c", 67, ctrlKey=True), LINUX, True, "copy"),
    ("Ctrl+Shift+C with a selection", _keydown("C", 67, ctrlKey=True, shiftKey=True), WIN, True, "copy"),
    ("Ctrl+C with a selection on another layout", _keydown("с", 67, ctrlKey=True), WIN, True, "copy"),
    ("Ctrl+C without a selection stays ETX", _keydown("c", 67, ctrlKey=True), WIN, False, None),
    ("Ctrl+C with a selection on a Mac stays ETX", _keydown("c", 67, ctrlKey=True), MAC, True, None),
    ("Ctrl+Alt+C with a selection", _keydown("c", 67, ctrlKey=True, altKey=True), WIN, True, None),
    ("plain c with a selection", _keydown("c", 67), WIN, True, None),
    ("keyup of Ctrl+C with a selection", {**_keydown("c", 67, ctrlKey=True), "type": "keyup"}, WIN, True, None),
    ("Ctrl+V with a selection still pastes", _keydown("v", 86, ctrlKey=True), WIN, True, "paste"),
    ("a truthy but non-boolean selection is not a selection", _keydown("c", 67, ctrlKey=True), WIN, "yes", None),
]


def test_ctrl_c_copies_only_when_text_is_selected(tmp_path):
    got = _js(tmp_path, "terminalKeys.js", *[("terminalKeyIntent", [event, platform, {"selection": sel}])
                                            for _, event, platform, sel, _ in TERMINAL_COPY_KEYS])
    assert list(zip([name for name, *_ in TERMINAL_COPY_KEYS], got)) == [(name, want) for name, *_, want in TERMINAL_COPY_KEYS]


# ── routineRows.js (WP24 — Routines 한 목록) ──────────────────────────────────────
# 화면(`Automations.jsx` · `RoutineList.jsx` · `TeamDetail.jsx`)은 한 목록의 대상(Target) · 일정을 쥔 곳(Owner 열) · 조작 가능 여부 · 상태 ·
# 시각 서식 · 거름 판정을 전부 이 모듈에서 받는다. 옛 종류 `kind: "workflow"` 는 대상의 종류(팀)로만 읽고, 이 모듈이 내는 화면 글에는 그 낱말이 없다.

RT_NOW = 1_792_670_400_000                                   # 2026-10-22T12:00:00Z
RT_AT = {"now": RT_NOW, "timeZone": "UTC"}
RT_CTX = {"roster": [{"id": "claude", "name": "Claude Code"}, {"id": "codex", "name": "Codex"}],
          "teams": [{"meta": {"id": "weekly", "name": "Weekly refactor"}}]}


def _rt(tmp_path, *calls):
    return _js(tmp_path, "routineRows.js", *calls)


def _rt_owner(ident=None, name=None, kind="agent", confidence="exact"):
    """백엔드 `owner()` 의 모양 - id 가 없으면 kind 는 unknown 이고 이름은 `Unknown owner` 다."""
    return {"id": ident, "kind": kind if ident else "unknown", "name": (name or ident) if ident else "Unknown owner",
            "confidence": confidence if ident else "unknown"}


def _rt_row(source="nabla", kind="routine", **over):
    """인벤토리 한 줄(`GET /api/automations` - `backend/automation_sources.py` 의 `row()` 모양)."""
    row = {"id": f"{source}-{kind}", "name": "Fixture", "kind": kind, "owner": _rt_owner("claude", "Claude Code"), "source": source,
           "source_ref": "fixture", "schedule": "Every day at 06:00", "next_run": "2026-10-23T06:00:00Z",
           "last_result": {"status": "ok", "at": "2026-10-22T06:00:00Z"}, "enabled": True, "status": "enabled", "system": False,
           "read_only_reason": "Read-only source", "details": {}}
    row.update(over)
    return row


# 모든 소스 · 모든 종류(routine · workflow · service) · 모든 대상 종류를 한 번씩 - 화면 글 시험이 이 줄들을 훑는다
RT_ROWS = [
    _rt_row("nabla", "routine", id="n1", source_ref="daily-digest"),
    _rt_row("nabla", "workflow", id="n2", source_ref="weekly-refactor", owner=_rt_owner("weekly", kind="team")),     # 옛 종류
    _rt_row("nabla", "routine", id="n3", source_ref="orphan", owner=_rt_owner()),
    _rt_row("nabla", "routine", id="n4", source_ref="nabla-backend", system=True, read_only_reason="Nabla service",
            owner=_rt_owner("nabla", "Nabla", kind="system")),
    _rt_row("nabla", "routine", id="n5", source_ref="project_sweep", owner=_rt_owner("project_sweep", "Project sweep", kind="builtin")),
    _rt_row("hermes", "routine", id="h1", enabled=False, status="paused", details={"profile": "atlas", "timezone": "Asia/Seoul"},
            owner=_rt_owner("codex", "Codex", confidence="inferred")),
    _rt_row("hermes_gateway", "service", id="h2", enabled=None, status="running", schedule="Always on", next_run=None,
            last_result={"status": "unknown", "at": None}, owner=_rt_owner()),
    _rt_row("windows_task_scheduler", "routine", id="w1", last_result={"status": "error", "at": "2026-10-21T06:00:00Z", "code": 1}),
    _rt_row("startup", "routine", id="s1", schedule="At sign-in", next_run=None, last_result={"status": "never", "at": None}),
    _rt_row("wsl_crontab", "routine", id="c1", details={"distro": "Ubuntu"}, last_result={"status": "missed", "at": None}),
    _rt_row("wsl_systemd_timer", "routine", id="c2", details={"distro": "Ubuntu"}),
    _rt_row("wsl_systemd_service", "service", id="c3", enabled=None, status="stale", schedule="Always on", next_run=None),
    _rt_row("personal", "routine", id="p1", schedule="Reports every day at 09:00",
            last_result={"status": "received", "at": "2026-10-22T09:00:00Z"}),
]


def test_routine_target_kinds_and_names(tmp_path):
    """대상은 에이전트 · 팀 · Built-in · Nabla(시스템) · Unassigned. 이름은 로스터(에이전트) · 저장한 팀(팀)가 먼저, 그다음 owner 의 이름, 마지막이 id.
    옛 `kind: "workflow"` 줄은 owner 가 에이전트가 아니면 팀이고, owner 가 에이전트면 그쪽이 이긴다."""
    agent = {"kind": "agent", "id": "claude", "name": "Claude Code", "inferred": False}
    team = {"kind": "team", "id": "weekly", "name": "Weekly refactor", "inferred": False}
    builtin = {"kind": "builtin", "id": "project_sweep", "name": "Built-in", "inferred": False}
    system = {"kind": "system", "id": "nabla", "name": "Nabla", "inferred": False}
    unassigned = {"kind": "unassigned", "id": None, "name": "Unassigned", "inferred": False}
    no_owner = _rt_row()
    del no_owner["owner"]
    cases = [
        ("the roster name wins", _rt_row(owner=_rt_owner("claude", "owner-side name")), agent),
        ("the owner name when the roster has no entry", _rt_row(owner=_rt_owner("ghost", "Ghost Agent")), {**agent, "id": "ghost", "name": "Ghost Agent"}),
        ("the id when nothing names the agent", _rt_row(owner={"id": "ghost", "kind": "agent"}), {**agent, "id": "ghost", "name": "ghost"}),
        ("the saved team's name wins", _rt_row(owner=_rt_owner("weekly", "weekly", kind="team")), team),
        ("the owner name when no saved team has the id", _rt_row(owner=_rt_owner("lost", "Lost team", kind="team")), {**team, "id": "lost", "name": "Lost team"}),
        ("the id when nothing names the team", _rt_row(owner={"id": "lost", "kind": "team"}), {**team, "id": "lost", "name": "lost"}),
        ("an old workflow kind with a team owner is a team", _rt_row("nabla", "workflow", owner=_rt_owner("weekly", kind="team")), team),
        ("an old workflow kind with a foreign owner kind is a team", _rt_row("nabla", "workflow", owner={"id": "weekly", "kind": "group"}), team),
        ("an agent owner wins over the old workflow kind", _rt_row("nabla", "workflow", owner=_rt_owner("claude", "Claude Code")), agent),
        ("a foreign owner kind on a routine is an agent", _rt_row("nabla", "routine", owner={"id": "claude", "kind": "group"}), agent),
        ("built-in", _rt_row(owner=_rt_owner("project_sweep", "Project sweep", kind="builtin")), builtin),
        ("built-in is never inferred", _rt_row(owner=_rt_owner("project_sweep", kind="builtin", confidence="inferred")), builtin),
        ("a Nabla service keeps its own name", _rt_row(owner=_rt_owner("nabla", "Nabla", kind="system")), system),
        ("a system owner without a name is Nabla", _rt_row(owner={"id": "nabla", "kind": "system"}), system),
        ("a system owner is never inferred", _rt_row(owner=_rt_owner("nabla", "Nabla", kind="system", confidence="inferred")), system),
        ("no owner id", _rt_row(owner=_rt_owner()), unassigned),
        ("no owner at all", no_owner, unassigned),
        ("an inferred agent", _rt_row(owner=_rt_owner("claude", "Claude Code", confidence="inferred")), {**agent, "inferred": True}),
        ("an inferred team", _rt_row(owner=_rt_owner("weekly", kind="team", confidence="inferred")), {**team, "inferred": True}),
        ("a foreign confidence value is not inferred", _rt_row(owner=_rt_owner("claude", "Claude Code", confidence="guess")), agent),
    ]
    got = _rt(tmp_path, *(("targetOf", [row, RT_CTX]) for _, row, _ in cases))
    for (label, _r, want), have in zip(cases, got):
        assert have == want, label


def test_routine_target_without_a_context_falls_back_to_the_owner(tmp_path):
    """로스터 · 팀 목록이 없거나 이상해도 던지지 않고 owner 의 이름으로 읽는다."""
    row = _rt_row(owner=_rt_owner("claude", "Claude Code"))
    team = _rt_row("nabla", "workflow", owner=_rt_owner("weekly", "Weekly (owner)", kind="team"))
    got = _rt(tmp_path, ("targetOf", [row]), ("targetOf", [row, None]), ("targetOf", [row, {}]), ("targetOf", [row, "__undef__"]),
              ("targetOf", [row, {"roster": None, "teams": "x"}]),
              ("targetOf", [team, {"teams": [None, {"meta": None}, {"meta": {"id": "weekly"}}]}]))
    assert [g["name"] for g in got] == ["Claude Code"] * 5 + ["Weekly (owner)"]


def test_routine_keeper_names_the_place_that_holds_the_schedule(tmp_path):
    """Owner 열의 글 - 일정을 쥔 곳. distro · profile 이 비면 그 조각만 빠지고 띄어쓰기가 겹치지 않는다. 낯선 소스는 사람 말로 다듬어 보인다."""
    ubuntu = {"distro": "Ubuntu"}
    cases = [
        (_rt_row("nabla"), "Nabla"),
        (_rt_row("hermes", details={"profile": "atlas"}), "Hermes (atlas)"),
        (_rt_row("hermes", details={}), "Hermes"),
        (_rt_row("hermes_gateway", "service"), "Hermes gateway"),
        (_rt_row("windows_task_scheduler"), "Windows Task Scheduler"),
        (_rt_row("startup"), "Startup folder"),
        (_rt_row("personal"), "Bot"),
        (_rt_row("wsl_crontab", details=ubuntu), "WSL Ubuntu (crontab)"),
        (_rt_row("wsl_systemd_timer", details=ubuntu), "WSL Ubuntu (systemd timer)"),
        (_rt_row("wsl_systemd_service", details=ubuntu), "WSL Ubuntu (service)"),
        (_rt_row("wsl_crontab", details={}), "WSL (crontab)"),
        (_rt_row("wsl_systemd_timer", details={"distro": "  "}), "WSL (systemd timer)"),
        (_rt_row("wsl_systemd_service", details=None), "WSL (service)"),
        (_rt_row("some_new_source"), "Some new source"),
        (_rt_row("constructor"), "Constructor"),                      # 객체의 기본 속성 이름이 글로 새지 않는다
    ]
    got = _rt(tmp_path, *(("keeperOf", [row]) for row, _ in cases), ("keeperOf", [{}]))
    for (row, label), have in zip(cases, got):
        assert have == {"source": row["source"], "label": label}, row["source"]
        assert "  " not in have["label"]
    assert got[-1] == {"source": "", "label": "Unknown"}


def test_routine_controls_only_for_a_nabla_agent_routine(tmp_path):
    """On / Off 와 Run now 는 Nabla 의 에이전트 Routine 에만 있다 - `source_ref` 가 쓰기 라우트가 받는 id 꼴일 때. 그 밖은 누를 수 없는 까닭이 글이다."""
    def none(reason):
        return {"toggle": False, "run": False, "routineId": None, "reason": reason}
    builtin = _rt_owner("project_sweep", "Project sweep", kind="builtin")
    team = _rt_owner("weekly", kind="team")
    cases = [
        ("a Nabla agent routine can be switched and run", _rt_row(source_ref="daily-digest"),
         {"toggle": True, "run": True, "routineId": "daily-digest", "reason": ""}),
        ("the longest valid id", _rt_row(source_ref="a" * 64), {"toggle": True, "run": True, "routineId": "a" * 64, "reason": ""}),
        ("an id one character too long", _rt_row(source_ref="a" * 65), none("Read-only")),
        ("an id that starts with a digit", _rt_row(source_ref="1st-routine"), none("Read-only")),
        ("an id with capitals", _rt_row(source_ref="Daily-Digest"), none("Read-only")),
        ("a redacted source_ref", _rt_row(source_ref="<redacted>"), none("Read-only")),
        ("a path-like source_ref", _rt_row(source_ref="C:/Users/me/task"), none("Read-only")),
        ("an empty source_ref", _rt_row(source_ref=""), none("Read-only")),
        ("a missing source_ref", _rt_row(source_ref=None), none("Read-only")),
        ("an agent team target is not available yet", _rt_row("nabla", "workflow", source_ref="weekly-refactor", owner=team), none("Not available yet")),
        ("a team target by owner kind on a routine", _rt_row(source_ref="weekly-refactor", owner=team), none("Not available yet")),
        ("a Nabla routine nobody owns is read-only", _rt_row(owner=_rt_owner()), none("Read-only")),
        ("a Nabla routine with a system owner is read-only", _rt_row(owner=_rt_owner("nabla", "Nabla", kind="system")), none("Read-only")),
        ("a built-in job is set in project settings", _rt_row(owner=builtin), none("Set in project settings")),
        ("built-in wins over the personal source", _rt_row("personal", owner=builtin), none("Set in project settings")),
        ("a personal agent runs on its own service", _rt_row("personal"), none("Runs on its own service")),
        ("a Nabla system row keeps the backend's reason", _rt_row(system=True, read_only_reason="Nabla service", source_ref="daily-digest"), none("Nabla service")),
        ("another source keeps the backend's reason", _rt_row("windows_task_scheduler", read_only_reason="Nabla service"), none("Nabla service")),
        ("another source without a reason", _rt_row("hermes", read_only_reason=None), none("Read-only source")),
        ("another source with a blank reason", _rt_row("hermes", read_only_reason="  "), none("Read-only source")),
    ]
    got = _rt(tmp_path, *(("controlsOf", [row, RT_CTX]) for _, row, _ in cases))
    for (label, _r, want), have in zip(cases, got):
        assert have == want, label


def test_routine_state_reads_enabled_first_then_the_status(tmp_path):
    """On / Off 열 - `enabled` 를 알면 On · Off, 모르는 줄(서비스 · 바깥 작업)은 `status` 를 사람 말로 읽는다. 모르는 값은 `—`."""
    cases = [
        (True, "running", True, "On"), (False, "running", False, "Off"), (True, None, True, "On"),
        (None, "running", None, "Running"), (None, "active", None, "Running"), (None, "stale", None, "Stale"),
        (None, "stopped", None, "Stopped"), (None, "inactive", None, "Stopped"), (None, "dead", None, "Stopped"), (None, "failed", None, "Failed"),
        (None, "unknown", None, "—"), (None, "not detected", None, "—"), (None, "constructor", None, "—"), (None, None, None, "—"), (None, "", None, "—"),
        ("yes", "running", None, "Running"), (1, None, None, "—"),                      # 불리언이 아니면 모르는 값이다
    ]
    got = _rt(tmp_path, *(("stateOf", [_rt_row(enabled=enabled, status=status)]) for enabled, status, _, _ in cases), ("stateOf", [None]))
    for (enabled, status, on, label), have in zip(cases, got):
        assert have == {"on": on, "label": label}, (enabled, status)
    assert got[-1] == {"on": None, "label": "—"}


def test_routine_result_shows_words_not_raw_enum_values(tmp_path):
    """Last result 열 - 날 열거 값(`parse_error` · `aborted_budget`)을 그대로 그리지 않는다. 비었거나 모르면 `—`."""
    cases = [
        ("ok", "Done"), ("completed", "Done"), ("success", "Done"),
        ("error", "Failed"), ("failed", "Failed"), ("parse_error", "Failed"), ("launch_failed", "Failed"),
        ("verification_failed", "Verification failed"), ("skipped", "Skipped"), ("missed", "Missed"), ("running", "Running"),
        ("received", "Received"), ("never", "Never run"), ("unknown", "—"), ("", "—"), (None, "—"),
        ("aborted_budget", "Aborted budget"), ("usage_limited", "Usage limited"), ("timeout", "Timeout"), ("stopped", "Stopped"),
        ("TASK_FAILED", "Task failed"), ("constructor", "Constructor"),
    ]
    got = _rt(tmp_path, *(("resultOf", [_rt_row(last_result={"status": status, "at": None})]) for status, _ in cases))
    for (status, label), have in zip(cases, got):
        assert have["label"] == label, status
        assert "_" not in have["label"]
    full, bare, odd, missing, junk = _rt(tmp_path,
        ("resultOf", [_rt_row(last_result={"status": "ok", "at": "2026-10-22T06:00:00Z", "run_id": "r1", "code": 0})]),
        ("resultOf", [_rt_row(last_result={"status": "ok"})]),
        ("resultOf", [_rt_row(last_result={"status": "ok", "at": "", "run_id": 5})]),
        ("resultOf", [_rt_row(last_result=None)]),
        ("resultOf", [_rt_row(last_result="ok")]))
    assert full == {"label": "Done", "at": "2026-10-22T06:00:00Z", "runId": "r1"}
    assert bare == {"label": "Done", "at": None, "runId": None} and odd == bare
    assert missing == junk == {"label": "—", "at": None, "runId": None}


def test_routine_trigger_and_next_run(tmp_path):
    trigger_seoul, trigger_none, trigger_blank, next_ok, next_service, next_none, next_odd, next_off, next_unknown = _rt(
        tmp_path,
        ("triggerOf", [_rt_row(details={"timezone": "Asia/Seoul"})]), ("triggerOf", [_rt_row(schedule=None, details={})]),
        ("triggerOf", [_rt_row(schedule="  ", details={"timezone": " "})]),
        ("nextRunOf", [_rt_row(next_run="2026-10-22T14:02:00Z"), RT_AT]),
        ("nextRunOf", [_rt_row("hermes_gateway", "service", next_run="2026-10-22T14:02:00Z"), RT_AT]),
        ("nextRunOf", [_rt_row(next_run=None), RT_AT]), ("nextRunOf", [_rt_row(next_run="soon"), RT_AT]),
        ("nextRunOf", [_rt_row(enabled=False, next_run="2026-10-22T14:02:00Z"), RT_AT]),
        ("nextRunOf", [_rt_row(enabled=None, next_run="2026-10-22T14:02:00Z"), RT_AT]))
    assert trigger_seoul == {"label": "Every day at 06:00", "timezone": "Asia/Seoul"}
    assert trigger_none == trigger_blank == {"label": "Unknown", "timezone": None}
    assert next_ok == next_unknown == "Today 14:02"
    assert next_service == next_none == next_odd == "—"                      # 서비스(늘 켜진 것) · 없음 · 못 읽음
    assert next_off == "—"                                                   # 꺼진 잡의 next_run 은 멈추기 전 값이다


def test_routine_title_never_shows_a_masked_id_or_a_path(tmp_path):
    """줄 이름 - 서버가 가린 Hermes 잡 이름 · 시작 폴더 꼬리표 · Windows 작업 경로는 사람이 읽는 이름으로 물러난다."""
    hexid = "hermes-0123456789abcdef01234567"
    cases = [
        ("a masked Hermes job", _rt_row("hermes", name="job-abc123", source_ref="personal:abc123"), "Unnamed job"),
        ("a masked Hermes job without a profile tag", _rt_row("hermes", name="job-abc123", source_ref="abc123"), "Unnamed job"),
        ("a named Hermes job", _rt_row("hermes", name="Inbox cleanup", source_ref="personal:abc123"), "Inbox cleanup"),
        ("a Windows task is its last path segment", _rt_row("windows_task_scheduler", name="\\Vendor\\Updater"), "Updater"),
        ("a Windows task with forward slashes", _rt_row("windows_task_scheduler", name="C:/tools/sync.exe"), "sync.exe"),
        ("a Windows task without a name", _rt_row("windows_task_scheduler", name=""), "Scheduled task"),
        ("a Windows task that is only a separator", _rt_row("windows_task_scheduler", name="\\"), "Scheduled task"),
        ("an imported Nabla routine named by its id", _rt_row("nabla", name=hexid, source_ref=hexid), "Unnamed routine"),
        ("a Nabla routine the owner named", _rt_row("nabla", name="Morning digest", source_ref=hexid), "Morning digest"),
        ("a startup item is the file it launches", _rt_row("startup", name="startup-ab12", details={"target": "C:\\Users\\me\\Start\\app.lnk"}), "app.lnk"),
        ("a startup item whose path the server masked", _rt_row("startup", name="startup-ab12", details={"target": "<path>"}), "Startup item"),
        ("a startup item without a target", _rt_row("startup", name="startup-ab12", details={}), "Startup item"),
        ("a startup item with a real name", _rt_row("startup", name="Real name"), "Real name"),
        ("a padded name is trimmed", _rt_row("wsl_crontab", name="  crontab entry 3  "), "crontab entry 3"),
        ("a blank name", _rt_row("wsl_crontab", name="   "), "—"),
        ("no row", None, "—"),
    ]
    got = _rt(tmp_path, *(("routineTitle", [row]) for _, row, _ in cases))
    for (label, _r, want), have in zip(cases, got):
        assert have == want, label


def test_routine_when_label_compares_calendar_days_in_the_zone(tmp_path):
    """같은 날 `Today`, 하루 뒤 `Tomorrow`, 하루 앞 `Yesterday`, 같은 해 `Oct 21 06:00`, 다른 해 `Oct 21, 2025`. 24시간 두 자리 시각, 못 읽으면 ''."""
    def at(iso, **opts):
        return ("whenLabel", [iso, {**RT_AT, **opts}])
    cases = [
        (at("2026-10-22T14:02:00Z"), "Today 14:02"), (at("2026-10-22T00:00:00Z"), "Today 00:00"), (at("2026-10-22T23:59:00Z"), "Today 23:59"),
        (at("2026-10-23T06:00:00Z"), "Tomorrow 06:00"), (at("2026-10-21T06:00:00Z"), "Yesterday 06:00"),
        (at("2026-10-24T06:00:00Z"), "Oct 24 06:00"), (at("2026-10-20T06:00:00Z"), "Oct 20 06:00"), (at("2026-03-02T08:09:00Z"), "Mar 2 08:09"),
        (at("2025-10-21T06:00:00Z"), "Oct 21, 2025"), (at("2027-01-05T00:00:00Z"), "Jan 5, 2027"),
        (at("2026-10-22T23:30:00+09:00"), "Today 14:30"),                                      # 오프셋이 든 ISO
        # 같은 순간도 그 시간대의 달력으로 견준다
        (at("2026-10-22T20:00:00Z"), "Today 20:00"), (at("2026-10-22T20:00:00Z", timeZone="Asia/Seoul"), "Tomorrow 05:00"),
        (at("2026-10-22T14:30:00Z", timeZone="America/Los_Angeles"), "Today 07:30"),
        # 해가 바뀌어도 하루 뒤는 Tomorrow 다
        (("whenLabel", ["2027-01-01T05:00:00Z", {"now": 1_798_758_000_000, "timeZone": "UTC"}]), "Tomorrow 05:00"),
    ]
    got = _rt(tmp_path, *(call for call, _ in cases))
    for (call, want), have in zip(cases, got):
        assert have == want, call[1]
    unreadable = _rt(tmp_path, *(("whenLabel", [v, RT_AT]) for v in ["", "not a date", "2026-13-45T00:00:00Z", None, 12, {}, True, []]))
    assert unreadable == [""] * 8
    odd_zone, no_opts, bad_now = _rt(tmp_path, ("whenLabel", ["2026-10-22T14:02:00Z", {"now": RT_NOW, "timeZone": "Not/AZone"}]),
                                     ("whenLabel", ["2026-10-22T14:02:00Z"]), ("whenLabel", ["2026-10-22T14:02:00Z", {"now": 1e30}]))
    assert odd_zone and no_opts and bad_now == ""        # 모르는 시간대는 브라우저 시간대로 읽고, 말이 안 되는 `now` 는 던지지 않는다


def test_routine_run_notice_per_reason(tmp_path):
    def note(text, tone, run_id=None, thread_id=None):
        return {"text": text, "tone": tone, "runId": run_id, "threadId": thread_id}
    cases = [
        ({"status": "running", "run_id": "abc123"}, note("Started", "mut", "abc123")),
        # Chat 의 회차(D823) - run 대신 대화가 있고, 못 돌린 까닭은 서버의 문장이 먼저다
        ({"status": "running", "round": "r1", "thread_id": "nabla-one"}, note("Started", "mut", None, "nabla-one")),
        ({"status": "skipped", "reason": "engine_off"}, note("Chat isn't running", "err")),
        ({"status": "skipped", "reason": "agent_unavailable", "detail": "Codex is signed out."}, note("Codex is signed out", "err")),
        ({"status": "running"}, note("Started", "mut")),
        ({"status": "skipped", "reason": "overlap"}, note("Already running", "mut")),
        ({"status": "skipped", "reason": "daily_cap"}, note("Daily run limit reached", "err")),
        ({"status": "skipped", "reason": "agent_missing"}, note("Its agent is missing", "err")),
        ({"status": "skipped", "reason": "agent_disabled"}, note("Its agent is turned off", "err")),
        ({"status": "skipped", "reason": "busy"}, note("This computer is too busy", "err")),
        ({"status": "skipped", "reason": "project_busy"}, note("Another run is using its project", "err")),
        # 스케줄러가 쏘지 않은 까닭(runner 갈래) - 새 판의 정의 · 서로 다른 정의와 바인딩 · 사람 없이 못 도는 에이전트
        ({"status": "skipped", "reason": "unsupported"}, note("Needs a newer version of Nabla", "err")),
        ({"status": "skipped", "reason": "binding_mismatch"}, note("Its saved setup doesn't match", "err")),
        ({"status": "skipped", "reason": "model_ended", "detail": "model retired (o3, 2026-07-23 - 157d ago). Choose another model"},
         note("model retired (o3, 2026-07-23 - 157d ago). Choose another model", "err")),
        ({"status": "skipped", "reason": "agent_unavailable"}, note("Its agent can't run unattended", "err")),
        ({"status": "skipped", "reason": "read_only_unenforced"}, note("Its agent can't be held to read-only", "err")),
        ({"status": "skipped", "reason": "not_due"}, note("Skipped", "err")),
        ({"status": "skipped", "reason": "constructor"}, note("Skipped", "err")),
        ({"status": "skipped"}, note("Skipped", "err")),
        # 시작을 확인하지 못한 답이 성공으로 보이면 안 된다. D921의 거절은 누를 수 있는 컴퓨터를 알린다.
        ({"status": "failed", "reason": "decision_denied"}, note("Use Run now on the computer where this routine runs.", "err")),
        ({"status": "waiting"}, note("Waiting for a decision", "err")),
        ({"status": "failed", "reason": "unknown"}, note("The routine didn't start", "err")),
        (None, note("Couldn't confirm the start", "err")), ({}, note("Couldn't confirm the start", "err")),
        ("x", note("Couldn't confirm the start", "err")),
    ]
    got = _rt(tmp_path, *(("runNotice", [response]) for response, _ in cases))
    for (response, want), have in zip(cases, got):
        assert have == want, response


def test_routine_skip_words_name_each_scheduler_reason(tmp_path):
    reasons = ["overlap", "daily_cap", "agent_missing", "agent_disabled", "busy", "unsupported", "binding_mismatch", "agent_unavailable",
               "read_only_unenforced", "model_ended", "not_due", "constructor", "", None, 5]
    got = _rt(tmp_path, *(("skipWords", [r]) for r in reasons))
    assert got[:10] == ["Already running", "Daily run limit reached", "Its agent is missing", "Its agent is turned off", "This computer is too busy",
                       "Needs a newer version of Nabla", "Its saved setup doesn't match", "Its agent can't run unattended",
                       "Its agent can't be held to read-only", "Its model has ended"]
    assert got[10:] == [""] * 5                                                  # 모르는 까닭은 말을 지어내지 않는다


def test_the_history_joins_a_run_and_a_chat_round_and_says_why_one_ended(tmp_path):
    """회차의 번호는 run 이면 `run_id`, Chat 이면 `round` 다. Chat 의 줄은 대화를 열고, 건너뛰거나 실패한 줄은 까닭을 말한다(D823)."""
    at = lambda minute: f"2026-12-24T09:{minute:02d}:00Z"   # noqa: E731
    events = [
        {"event": "automation.changed", "at": at(0), "enabled": True},
        {"event": "automation.fired", "at": at(1), "run_id": "run-1"},
        {"event": "automation.completed", "at": at(2), "run_id": "run-1", "result": "completed", "reason": "recovered"},
        {"event": "automation.fired", "at": at(3), "round": "r1", "thread_id": "nabla-one"},
        {"event": "automation.completed", "at": at(8), "round": "r1", "thread_id": "nabla-one", "result": "failed", "reason": "runtime_exceeded"},
        {"event": "automation.skipped", "at": at(9), "reason": "engine_off"},
        {"event": "automation.completed", "at": at(10), "result": "launch_failed", "reason": "model_not_allowed", "detail": "Pick another model."},
        {"event": "automation.fired", "at": at(11), "round": "r2", "thread_id": "nabla-two"},
        {"event": "automation.completed", "at": at(12), "round": "r2", "result": "stopped", "reason": "chat_deleted"},
        {"event": "automation.fired", "at": at(13), "round": "r3", "thread_id": "nabla-three"},
    ]
    rows, *junk = _rt(tmp_path, ("routineRunHistory", [events]), *(("routineRunHistory", [j]) for j in (None, 5, [None, 3], {})))
    assert [(r["status"], r["id"] if "id" in r else None, r.get("threadId"), r.get("why"), r.get("duration")) for r in rows] == [
        ("running", "", "nabla-three", None, None),
        ("stopped", "", "", "Its thread was deleted", 60),                      # 없는 대화를 여는 단추는 서지 않는다
        ("launch_failed", "", "", "Pick another model", None),
        ("skipped", None, None, "Chat isn't running", None),
        ("failed", "", "nabla-one", "Stopped at its time limit", 300),
        ("completed", "run-1", "", "", 60)]
    assert junk == [[], [], [], []]
    [stopped] = _rt(tmp_path, ("routineOutcome", [_rt_row(last_result={"status": "stopped"})]))
    assert (stopped["label"], stopped["tone"]) == ("Stopped", "idle")           # 사람이 멈춘 것은 실패가 아니다


def test_routine_runner_reads_a_missing_runner_as_an_imported_routine(tmp_path):
    """`details.runner` 가 없는 줄(옛 정의 · 아직 칸을 싣지 않는 서버)은 Hermes 가져오기로 읽는다 - 옛 정의는 다시 쓰지 않는다."""
    rows = [_rt_row(details={"runner": "agent"}), _rt_row(details={"runner": " agent "}), _rt_row(details={"runner": "hermes_import"}),
            _rt_row(details={"runner": "team"}), _rt_row(details={}), _rt_row(details=None), _rt_row(details={"runner": 5}), None]
    assert _rt(tmp_path, *(("runnerOf", [r]) for r in rows)) == ["agent", "agent", "hermes_import", "team"] + ["hermes_import"] * 4


def test_routine_menu_is_on_switchable_rows_and_edit_is_only_for_del_routines(tmp_path):
    """조작 메뉴는 에이전트가 맡은 예약에 선다. 켜진 예약은 프런트에서 먼저 끈다."""
    del_routine = _rt_row(source_ref="daily-digest", details={"runner": "agent"})
    imported = _rt_row(source_ref="hermes-0123456789abcdef01234567", details={})
    team = _rt_owner("weekly", kind="team")
    cases = [
        ("a Del routine that is on", del_routine, {"routineId": "daily-digest", "edit": True, "removeWhy": ""}),
        ("a running routine", {**del_routine, "activeRun": "run-1"},
         {"routineId": "daily-digest", "edit": True, "removeWhy": "It's running now. Delete it after this run."}),
        ("a round that works in Chat holds nothing", {**del_routine, "activeRun": "round-1", "activeChat": {"thread_id": None}},
         {"routineId": "daily-digest", "edit": True, "removeWhy": ""}),
        ("a Del routine that is off", {**del_routine, "enabled": False}, {"routineId": "daily-digest", "edit": True, "removeWhy": ""}),
        ("an imported routine has no Edit with Del", {**imported, "enabled": False},
         {"routineId": "hermes-0123456789abcdef01234567", "edit": False, "removeWhy": ""}),
        # 서버(`service.delete_routine`)는 Nabla 가 원본 cron 을 멈춰 둔 가져온 Routine 을 지우지 않는다 - 원본을 먼저 되살린다
        ("an imported routine whose original cron Nabla paused", {**imported, "enabled": False, "details": {"paused_by_nabla": True}},
         {"routineId": "hermes-0123456789abcdef01234567", "edit": False, "removeWhy": "Resume the original cron in Hermes Import first"}),
        ("an explicit import runner", _rt_row(source_ref="r1", details={"runner": "hermes_import"}), {"routineId": "r1", "edit": False, "removeWhy": ""}),
        ("an agent team target", _rt_row("nabla", "workflow", source_ref="weekly-refactor", owner=team, details={"runner": "agent"}), None),
        ("a redacted source_ref", _rt_row(source_ref="<redacted>", details={"runner": "agent"}), None),
        ("a built-in job", _rt_row(owner=_rt_owner("project_sweep", kind="builtin")), None),
        ("a Nabla system row", _rt_row(system=True, source_ref="daily-digest"), None),
        ("another source", _rt_row("hermes", source_ref="daily-digest", details={"runner": "agent"}), None),
        ("a personal agent duty", _rt_row("personal"), None),
    ]
    got = _rt(tmp_path, *(("menuOf", [row, RT_CTX]) for _, row, _ in cases), *(("menuOf", [j, j]) for j in (None, 5, "x", [], {}, True)))
    for (label, _r, want), have in zip(cases, got):
        assert have == want, label
    assert got[len(cases):] == [None] * 6


def test_routine_target_options_are_deduped_sorted_and_keep_the_requested_one(tmp_path):
    rows = [_rt_row(id="1", owner=_rt_owner("zed", "zed agent")), _rt_row(id="2", owner=_rt_owner("claude", "x")),
            _rt_row(id="3", owner=_rt_owner("claude", "y")), _rt_row(id="4", owner=_rt_owner("codex", "x")),
            _rt_row("nabla", "workflow", id="5", owner=_rt_owner("weekly", kind="team")),
            _rt_row(id="6", owner=_rt_owner("banana-team", "Banana", kind="team")),
            _rt_row(id="7", owner=_rt_owner("apple-team", "apple", kind="team")),
            _rt_row(id="8", owner=_rt_owner("project_sweep", kind="builtin")), _rt_row(id="9", owner=_rt_owner()),
            _rt_row(id="10", owner=_rt_owner("nabla", "Nabla", kind="system"))]
    kinds = [{"value": "kind:agent", "label": "Any agent"}, {"value": "kind:team", "label": "Any agent team"},
             {"value": "kind:builtin", "label": "Built-in"}, {"value": "kind:unassigned", "label": "Unassigned"}]
    agents = [{"value": "agent:claude", "label": "Claude Code"}, {"value": "agent:codex", "label": "Codex"}, {"value": "agent:zed", "label": "zed agent"}]
    teams = [{"value": "team:apple-team", "label": "apple"}, {"value": "team:banana-team", "label": "Banana"},
             {"value": "team:weekly", "label": "Weekly refactor"}]
    with_ghost = {**RT_CTX, "roster": RT_CTX["roster"] + [{"id": "ghost", "name": "Ghost Agent"}]}
    plain, ghost, lost, present, junk, none = _rt(tmp_path,
        ("targetOptions", [rows, RT_CTX]), ("targetOptions", [rows, with_ghost, "agent:ghost"]), ("targetOptions", [rows, RT_CTX, "team:t9"]),
        ("targetOptions", [rows, RT_CTX, "agent:claude"]), ("targetOptions", [rows, RT_CTX, "kind:team"]), ("targetOptions", [[], RT_CTX, "x"]))
    # Built-in · Nabla · Unassigned 는 이름 목록에 서지 않는다(종류 칸으로 고른다) - 에이전트 · 팀만 이름으로 선다
    assert plain == {"kinds": kinds, "agents": agents, "teams": teams}
    assert ghost["agents"] == [*agents[:2], {"value": "agent:ghost", "label": "Ghost Agent"}, agents[2]] and ghost["teams"] == teams
    assert lost["teams"] == [teams[0], teams[1], {"value": "team:t9", "label": "t9"}, teams[2]] and lost["agents"] == agents
    assert present == plain and junk == plain
    assert none == {"kinds": kinds, "agents": [], "teams": []}


def test_routine_owner_options_are_the_sources_in_name_order(tmp_path):
    rows = [_rt_row(s) for s in ("nabla", "hermes", "wsl_crontab", "wsl_systemd_timer", "wsl_systemd_service", "nabla", "zzz_new")] + [_rt_row(source=None)]
    got, empty = _rt(tmp_path, ("ownerOptions", [rows]), ("ownerOptions", [[]]))
    assert got == [{"value": "hermes", "label": "Hermes"}, {"value": "nabla", "label": "Nabla"}, {"value": "wsl_crontab", "label": "WSL crontab"},
                   {"value": "wsl_systemd_service", "label": "WSL services"}, {"value": "wsl_systemd_timer", "label": "WSL timers"},
                   {"value": "zzz_new", "label": "Zzz new"}]
    assert empty == []


def test_routine_filters(tmp_path):
    """거름 넷(Target · Owner · Status · 시스템 작업)은 모두 지나야 하고, 비운 거름은 통과시킨다."""
    agent = _rt_row(id="a", owner=_rt_owner("claude", "Claude Code"))
    codex = _rt_row(id="b", owner=_rt_owner("codex", "Codex"), enabled=False)
    team = _rt_row("nabla", "workflow", id="t", owner=_rt_owner("weekly", kind="team"))
    builtin = _rt_row(id="x", owner=_rt_owner("project_sweep", kind="builtin"))
    nobody = _rt_row("hermes", id="n", owner=_rt_owner(), enabled=None)
    nabla_system = _rt_row(id="y", system=True, owner=_rt_owner("nabla", "Nabla", kind="system"))
    hidden = _rt_row("windows_task_scheduler", id="z", system=True)
    cases = [
        (agent, None, True), (agent, {}, True), (hidden, {}, False), (hidden, {"system": True}, True),
        (agent, {"owner": "nabla"}, True), (agent, {"owner": "hermes"}, False),
        (agent, {"status": "on"}, True), (agent, {"status": "off"}, False), (agent, {"status": "unknown"}, False),
        (codex, {"status": "off"}, True), (codex, {"status": "on"}, False), (codex, {"status": "unknown"}, False),
        (nobody, {"status": "unknown"}, True), (nobody, {"status": "on"}, False), (nobody, {"status": "off"}, False),
        (agent, {"target": "kind:agent"}, True), (team, {"target": "kind:agent"}, False),
        (team, {"target": "kind:team"}, True), (agent, {"target": "kind:team"}, False),
        (builtin, {"target": "kind:builtin"}, True), (agent, {"target": "kind:builtin"}, False),
        (nobody, {"target": "kind:unassigned"}, True), (agent, {"target": "kind:unassigned"}, False),
        (nabla_system, {"target": "kind:agent", "system": True}, False), (nabla_system, {"target": "kind:system", "system": True}, True),
        (agent, {"target": "agent:claude"}, True), (codex, {"target": "agent:claude"}, False),
        (team, {"target": "team:weekly"}, True), (team, {"target": "team:other"}, False),
        (team, {"target": "agent:weekly"}, False), (agent, {"target": "team:claude"}, False),          # 같은 id 라도 종류가 다르면 다른 대상이다
        (agent, {"target": "bogus"}, False), (agent, {"target": "agent:"}, False),
        (agent, {"target": "agent:claude", "owner": "nabla", "status": "on"}, True),
        (agent, {"target": "agent:claude", "owner": "nabla", "status": "off"}, False),
        (agent, {"target": "agent:claude", "owner": "hermes", "status": "on"}, False),
    ]
    got = _rt(tmp_path, *(("matches", [row, filters, RT_CTX]) for row, filters, _ in cases))
    for (row, filters, want), have in zip(cases, got):
        assert have is want, (row["id"], filters)


def test_routine_requested_target(tmp_path):
    """다른 화면이 연 요청(Agent Hub 의 에이전트 · Agent Team 상세)을 Target 거름 값으로 - 팀이 아니면 에이전트, 옛 `workflow` 도 팀이다."""
    cases = [({"id": "a1", "kind": "routine"}, "agent:a1"), ({"id": "a1"}, "agent:a1"), ({"id": "t1", "kind": "team"}, "team:t1"),
             ({"id": "t1", "kind": "workflow"}, "team:t1"), ({"id": "a1", "kind": "agent", "nonce": 3}, "agent:a1"),
             ({"kind": "team"}, ""), ({"id": ""}, ""), ({"id": 7, "kind": "team"}, ""), (None, ""), ("x", ""), ({}, "")]
    got = _rt(tmp_path, *(("requestedTarget", [request]) for request, _ in cases))
    for (request, want), have in zip(cases, got):
        assert have == want, request


def test_routine_functions_never_throw_on_junk(tmp_path):
    """null · 숫자 · 문자열 · 배열 · 빈 객체 · 불리언을 어느 자리에 받아도 던지지 않고 '아무것도 모르는 줄' 의 꼴을 낸다."""
    junk = [None, 5, "x", [], {}, True]
    calls = [call for j in junk for call in (
        ("targetOf", [j, j]), ("keeperOf", [j]), ("controlsOf", [j, j]), ("stateOf", [j]), ("resultOf", [j]), ("triggerOf", [j]), ("routineTitle", [j]),
        ("whenLabel", [j, j]), ("nextRunOf", [j, j]), ("runNotice", [j]), ("targetOptions", [j, j, j]), ("ownerOptions", [j]), ("matches", [j, j, j]),
        ("requestedTarget", [j]))]
    got = _rt(tmp_path, *calls)
    empty_options = {"kinds": [{"value": "kind:agent", "label": "Any agent"}, {"value": "kind:team", "label": "Any agent team"},
                               {"value": "kind:builtin", "label": "Built-in"}, {"value": "kind:unassigned", "label": "Unassigned"}],
                     "agents": [], "teams": []}
    want = [{"kind": "unassigned", "id": None, "name": "Unassigned", "inferred": False}, {"source": "", "label": "Unknown"},
            {"toggle": False, "run": False, "routineId": None, "reason": "Read-only source"}, {"on": None, "label": "—"},
            {"label": "—", "at": None, "runId": None}, {"label": "Unknown", "timezone": None}, "—", "", "—",
            {"text": "Couldn't confirm the start", "tone": "err", "runId": None, "threadId": None}, empty_options, [], True, ""]
    assert got == want * len(junk)


def _routine_consts(tmp_path) -> dict:
    """상수는 함수가 아니라 `_js` 로 못 부른다 - 모듈을 직접 불러 값을 읽는다."""
    script = tmp_path / "routine_consts.mjs"
    script.write_text("import { pathToFileURL } from 'node:url'\n"
                      "const mod = await import(pathToFileURL(process.argv[2]).href)\n"
                      "console.log(JSON.stringify({ id: mod.ROUTINE_ID.source, status: mod.STATUS_OPTIONS, sources: mod.SOURCE_NAMES }))\n",
                      encoding="utf-8")
    proc = subprocess.run([_node(), str(script), str(LIB / "routineRows.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_routine_constants(tmp_path):
    consts = _routine_consts(tmp_path)
    assert consts["id"] == "^[a-z][a-z0-9_-]{0,63}$"                 # 쓰기 라우트가 받는 Routine id 의 꼴(`backend/automations/store.py` 의 `ID`)
    assert consts["status"] == [{"value": "", "label": "All statuses"}, {"value": "on", "label": "On"}, {"value": "off", "label": "Off"},
                                {"value": "unknown", "label": "Unknown"}]
    assert consts["sources"] == {
        "nabla": "Nabla", "hermes": "Hermes", "hermes_gateway": "Hermes gateway", "windows_task_scheduler": "Windows Task Scheduler",
        "startup": "Startup folder", "personal": "Bot", "wsl": "WSL", "wsl_crontab": "WSL crontab", "wsl_systemd_timer": "WSL timers",
        "wsl_systemd_service": "WSL services", "owner_rules": "Owner rules", "owner_attribution": "Registered agents",
        "model_declarations": "Agent commands"}


def _workflow_words(texts):
    """화면 글 중 `workflow` 낱말(대소문자 무시)이 든 것."""
    return [t for t in texts if re.search(r"workflow", t, re.I)]


def test_the_workflow_word_scan_flags_the_word():
    """음성 대조 - 아래 화면 글 시험의 검사 함수는 `Workflows` 같은 글을 실제로 잡는다."""
    assert _workflow_words(["Any agent team", "Workflows", "no WORKFLOW here", "Built-in"]) == ["Workflows", "no WORKFLOW here"]
    assert _workflow_words(["Any agent team", "Built-in"]) == []


RT_RESULT_STATUSES = ["ok", "completed", "success", "error", "failed", "parse_error", "launch_failed", "verification_failed", "skipped", "missed",
                      "running", "received", "never", "unknown", "", "timeout", "aborted_budget", "usage_limited", "stopped"]
RT_STATE_STATUSES = ["running", "active", "stale", "stopped", "inactive", "dead", "failed", "unknown", "enabled", "paused", ""]
RT_RUN_RESPONSES = [{"status": "running", "run_id": "r1"}, *({"status": "skipped", "reason": r} for r in
                    ("overlap", "daily_cap", "agent_missing", "agent_disabled", "busy", "unsupported", "binding_mismatch", "agent_unavailable",
                     "read_only_unenforced", "not_due", None)), None]


def _routine_screen_texts(tmp_path) -> list[str]:
    """이 모듈이 화면에 내는 글 전부 - 픽스처의 모든 소스 · 종류에 대해 판정 함수가 내는 글, 열거 값마다의 글, 거름 칸 · 알림 · 시각 서식.
    에이전트 · 팀의 대상 이름은 사용자 자료라 뺀다(Built-in · Nabla · Unassigned 는 이 모듈이 정한 글이다)."""
    calls = []
    for row in RT_ROWS:
        calls += [("keeperOf", [row]), ("controlsOf", [row, RT_CTX]), ("stateOf", [row]), ("resultOf", [row]), ("triggerOf", [row]),
                  ("nextRunOf", [row, RT_AT]), ("targetOf", [row, RT_CTX])]
    calls += [("resultOf", [_rt_row(last_result={"status": s, "at": None})]) for s in RT_RESULT_STATUSES]
    calls += [("stateOf", [_rt_row(enabled=None, status=s)]) for s in RT_STATE_STATUSES]
    calls += [("runNotice", [r]) for r in RT_RUN_RESPONSES]
    calls += [("whenLabel", [iso, RT_AT]) for iso in ("2026-10-22T14:02:00Z", "2026-10-23T06:00:00Z", "2026-10-21T06:00:00Z", "2026-10-20T06:00:00Z",
                                                      "2025-10-21T06:00:00Z")]
    calls += [("targetOptions", [RT_ROWS, RT_CTX, "agent:ghost"]), ("ownerOptions", [RT_ROWS])]
    texts: list[str] = []
    for (fn, _args), out in zip(calls, _rt(tmp_path, *calls)):
        if fn in ("keeperOf", "stateOf", "resultOf", "triggerOf"):
            texts.append(out["label"])
        elif fn == "controlsOf":
            texts.append(out["reason"])
        elif fn in ("nextRunOf", "whenLabel"):
            texts.append(out)
        elif fn == "runNotice":
            texts.append(out["text"])
        elif fn == "targetOf" and out["kind"] in ("builtin", "system", "unassigned"):
            texts.append(out["name"])
        elif fn == "targetOptions":
            texts += [o["label"] for o in out["kinds"]]
        elif fn == "ownerOptions":
            texts += [o["label"] for o in out]
    consts = _routine_consts(tmp_path)
    texts += [o["label"] for o in consts["status"]] + list(consts["sources"].values())
    return [t for t in texts if t]


def test_routine_screen_text_never_says_workflow(tmp_path):
    """Routines 는 한 개념이라 화면 글에 `workflow` 낱말이 없다 - 옛 종류는 대상의 종류(팀)로만 읽는다."""
    assert {"routine", "workflow", "service"} <= {r["kind"] for r in RT_ROWS}, "픽스처에 옛 종류 workflow 줄이 있어야 이 시험이 그것을 덮는다"
    assert {r["source"] for r in RT_ROWS} >= {"nabla", "hermes", "hermes_gateway", "windows_task_scheduler", "startup", "wsl_crontab",
                                               "wsl_systemd_timer", "wsl_systemd_service", "personal"}
    texts = _routine_screen_texts(tmp_path)
    assert len(texts) > 80, "모은 글이 거의 없다 - 시험이 글을 못 모으고 있다"
    # 양성 대조 - 종류 칸 · 대상 이름 · 옛 workflow 줄의 조작 까닭이 모은 글에 실제로 들어 있다
    assert {"Any agent team", "Built-in", "Unassigned", "Nabla", "Not available yet", "Read-only", "Runs on its own service"} <= set(texts)
    assert _workflow_words(texts) == []


# ── cronText.js (Routines 의 일정을 사람 말로) ─────────────────────────────────────────────────
# 기대 글은 cron 의 뜻(`backend/automations/schedule.py` 의 Vixie 규칙)에서 손으로 정한 것이다. 말로 옮겨 뜻이 조금이라도 달라지는 식은 '' 이고
# 화면이 서버 글(또는 식 그대로)로 물러난다 - 틀린 말보다 식이 낫다.

CRON_NOW = 1_792_756_800_000                                 # 2026-10-23T12:00:00Z


def _cron(tmp_path, *calls):
    return _js(tmp_path, "cronText.js", *calls)


CRON_WORDS = [
    # 몇 분 · 몇 시간마다 - 매일의 달력에서만. 60(24)을 나누지 않는 걸음은 시의 경계에서 간격이 깨져 말하지 않는다
    ("* * * * *", "Every minute"), ("*/1 * * * *", "Every minute"), ("*/5 * * * *", "Every 5 minutes"),
    ("*/15 * * * *", "Every 15 minutes"), ("0,30 * * * *", "Every 30 minutes"), ("0-59/30 * * * *", "Every 30 minutes"),
    ("*/7 * * * *", ""), ("5/15 * * * *", ""), ("0,15,30 * * * *", ""), ("*/5 * * * 1-5", ""),
    ("15,45 * * * *", "Every hour at minutes 15 and 45"),
    ("15 3,7,11,15,19,23 * * *", "Every 4 hours from 03:15"),
    # 시간 범위는 실제 첫 실행과 마지막 실행을 쓴다
    ("*/5 9-17 * * *", "Every 5 minutes, 09:00 to 17:55"),
    ("0 8-23 * * *", "Every hour, 08:00 to 23:00"),
    ("15,45 8-23 * * *", "Every 30 minutes, 08:15 to 23:45"),
    ("*/30 8-22 * * *", "Every 30 minutes, 08:00 to 22:30"),
    ("0 8-20/4 * * *", "Every 4 hours, 08:00 to 20:00"),
    ("0 9-18 * * 1-5", "Weekdays, every hour, 09:00 to 18:00"),
    ("0 9-18 * * 6,0", "Weekends, every hour, 09:00 to 18:00"),
    ("0 9-18 * * 1", "Every Monday, every hour, 09:00 to 18:00"),
    ("0 8,9,13,20 * * *", ""), ("0 22,23,0,1 * * *", ""), ("*/7 8-23 * * *", ""),
    ("15,45 8-20/4 * * *", ""), ("15,40 8-23 * * *", ""), ("0 9-18 1 * *", ""),
    ("0 * * * *", "Every hour at minute 0"), ("15 * * * *", "Every hour at minute 15"), ("*/60 * * * *", "Every hour at minute 0"),
    ("15 * * * 1-5", ""),
    ("0 */2 * * *", "Every 2 hours at minute 0"), ("30 */6 * * *", "Every 6 hours at minute 30"), ("0 */5 * * *", ""),
    # 하루에 세 번까지는 시각을 늘어놓는다
    ("0 6 * * *", "Every day at 06:00"), ("30 18 * * *", "Every day at 18:30"), ("00 09 * * *", "Every day at 09:00"),
    ("5 9 * * 0-6", "Every day at 09:05"), ("5 9 * * 0-7", "Every day at 09:05"), ("0 9 * 1-12 *", "Every day at 09:00"),
    ("0 9,17 * * *", "Every day at 09:00 and 17:00"), ("0 8,12,18 * * *", "Every day at 08:00, 12:00 and 18:00"),
    ("0 */8 * * *", "Every day at 00:00, 08:00 and 16:00"), ("0 */12 * * *", "Every day at 00:00 and 12:00"), ("0 1,2,3,4 * * *", ""),
    ("0 0,8,16,20 * * *", ""),
    # 날짜 · 요일이 둘 다 좁혀졌으면 Vixie 는 OR 이다 - 날짜가 다 열려 있으면 매일이다
    ("0 9 1-31 * 1-5", "Every day at 09:00"),
    # 요일
    ("0 9 * * 1-5", "Weekdays at 09:00"), ("0 9 * * mon-fri", "Weekdays at 09:00"), ("0 9 * * MON-FRI", "Weekdays at 09:00"),
    ("0 9 * * 1,2,3,4,5", "Weekdays at 09:00"), (" 0  9  *  *  1-5 ", "Weekdays at 09:00"),
    ("0 10 * * 0,6", "Weekends at 10:00"), ("0 10 * * 6,0", "Weekends at 10:00"), ("0 10 * * 6-7", "Weekends at 10:00"),
    ("0 10 * * sat,sun", "Weekends at 10:00"),
    ("0 9 * * 1", "Every Monday at 09:00"), ("0 9 * * 0", "Every Sunday at 09:00"), ("0 9 * * 7", "Every Sunday at 09:00"),
    ("0 9 * * 1,3,5", "Mon, Wed and Fri at 09:00"), ("0 9 * * 5,1,3", "Mon, Wed and Fri at 09:00"), ("0 9 * * 0,1", "Mon and Sun at 09:00"),
    ("0 9 * * */2", "Tue, Thu, Sat and Sun at 09:00"), ("0 9,17 * * 1-5", "Weekdays at 09:00 and 17:00"),
    # 날짜 - 셋까지, 서수로. 날짜와 요일을 같이 좁히면(OR) · 달을 좁히면 말하지 않는다
    ("0 9 1 * *", "Monthly on the 1st at 09:00"), ("30 7 15 * *", "Monthly on the 15th at 07:30"), ("0 9 2 * *", "Monthly on the 2nd at 09:00"),
    ("0 9 3 * *", "Monthly on the 3rd at 09:00"), ("0 9 11 * *", "Monthly on the 11th at 09:00"), ("0 9 12 * *", "Monthly on the 12th at 09:00"),
    ("0 9 13 * *", "Monthly on the 13th at 09:00"), ("0 9 21 * *", "Monthly on the 21st at 09:00"), ("0 9 22 * *", "Monthly on the 22nd at 09:00"),
    ("0 9 23 * *", "Monthly on the 23rd at 09:00"), ("0 9 31 * *", "Monthly on the 31st at 09:00"),
    ("0 9 1,15 * *", "Monthly on the 1st and 15th at 09:00"), ("0 9 1-4 * *", ""), ("0 9 */2 * *", ""), ("0 9 1 * 1", ""),
    ("0 9 1 1 *", ""), ("0 9 1 jan *", ""), ("0 9 * jan-mar *", ""),
    # 매크로 - 서버의 표와 같은 식으로 풀어 읽는다(달을 좁히는 yearly 는 말하지 않는다)
    ("@daily", "Every day at 00:00"), ("@midnight", "Every day at 00:00"), ("@DAILY", "Every day at 00:00"), ("@hourly", "Every hour at minute 0"),
    ("@weekly", "Every Sunday at 00:00"), ("@monthly", "Monthly on the 1st at 00:00"), ("@yearly", ""), ("@reboot", ""),
    # 못 읽는 식 - 칸 수 · 범위 · 걸음 · 평가기가 모르는 글자
    ("", ""), ("   ", ""), ("0 9 * *", ""), ("0 0 9 * * *", ""), ("60 9 * * *", ""), ("0 24 * * *", ""), ("0 9 32 * *", ""),
    ("0 9 * * 8", ""), ("0 9 * * 1-", ""), ("a b c d e", ""), ("0 9 L * *", ""), ("0 9 ? * 1", ""), ("*/0 * * * *", ""),
    ("*/61 * * * *", ""), ("5-1 * * * *", ""), ("0 9 * * foo", ""), ("1.5 9 * * *", ""),
]


def test_cron_text_reads_the_common_schedules_and_refuses_the_rest(tmp_path):
    got = _cron(tmp_path, *(("cronText", [expr]) for expr, _ in CRON_WORDS))
    for (expr, want), have in zip(CRON_WORDS, got):
        assert have == want, expr


def test_cron_text_never_throws_on_junk(tmp_path):
    junk = [None, 5, True, [], {}, "__undef__", "__NaN__"]
    assert _cron(tmp_path, *(("cronText", [j]) for j in junk)) == [""] * len(junk)


def test_a_one_time_run_reads_as_a_date_and_time_in_its_zone(tmp_path):
    at = {"now": CRON_NOW}
    got = _cron(tmp_path,
                ("onceText", ["2026-11-01T09:00:00+09:00", {**at, "timeZone": "Asia/Seoul"}]),
                ("onceText", ["2026-11-01T09:00:00+09:00", {**at, "timeZone": "UTC"}]),
                ("onceText", ["2027-01-05T09:30:00Z", {**at, "timeZone": "UTC"}]),
                ("onceText", ["2026-12-31T23:30:00Z", {**at, "timeZone": "Asia/Seoul"}]),          # 그 시간대에서는 다음 해다
                ("onceText", ["2026-11-01T09:00:00+09:00", {**at, "timeZone": "Not/AZone"}]),      # 모르는 시간대로 짐작하지 않는다
                ("onceText", ["garbage", {**at, "timeZone": "UTC"}]), ("onceText", ["", at]), ("onceText", [None, at]),
                ("onceText", [5, None]), ("onceText", ["2026-11-01T11:00:00Z", at]))
    assert got[:6] == ["Once on Nov 1 at 09:00", "Once on Nov 1 at 00:00", "Once on Jan 5, 2027 at 09:30",
                       "Once on Jan 1, 2027 at 08:30", "", ""]
    assert got[6:9] == ["", "", ""]
    assert got[9].startswith("Once on Nov 1 at ")                             # 시간대가 없으면 이 기계의 시간대로 읽는다(그 순간은 거의 어디서나 11월 1일이다)


def test_schedule_text_gives_words_the_raw_expression_and_the_zone(tmp_path):
    at = {"now": CRON_NOW}
    seoul = {"once_at": "2026-11-01T09:00:00+09:00", "timezone": "Asia/Seoul"}
    got = _cron(tmp_path,
                ("scheduleText", [{"cron": "0 9 * * 1-5", "timezone": " Asia/Seoul "}, at]),
                ("scheduleText", [{"cron": "0 9 1 * 1", "timezone": "UTC"}, {**at, "fallback": "0 9 1 * 1"}]),    # 서버 글이 식이면 두 번 쓰지 않는다
                ("scheduleText", [{"cron": "0 9 1 * 1"}, {**at, "fallback": "Custom label"}]),
                ("scheduleText", [{"cron": "0 9 1 * 1"}, at]),
                ("scheduleText", [seoul, at]),
                ("scheduleText", [{**seoul, "cron": "0 9 * * *"}, at]),                                         # 스케줄러처럼 한 번 실행이 이긴다
                ("scheduleText", [{"once_at": "garbage"}, {**at, "fallback": "At 2026-11-01"}]),
                ("scheduleText", [{"once_at": "garbage"}, at]),
                ("scheduleText", [{}, {"fallback": "Unknown"}]), ("scheduleText", [{}, at]), ("scheduleText", [None, None]),
                ("scheduleText", ["0 9 * * *", at]))
    assert got[0] == {"words": "Weekdays at 09:00", "raw": "0 9 * * 1-5", "timezone": "Asia/Seoul"}
    assert got[1] == {"words": "0 9 1 * 1", "raw": "", "timezone": "UTC"}
    assert got[2] == {"words": "Custom label", "raw": "0 9 1 * 1", "timezone": ""}
    assert got[3] == {"words": "0 9 1 * 1", "raw": "", "timezone": ""}
    assert got[4] == got[5] == {"words": "Once on Nov 1 at 09:00", "raw": "", "timezone": "Asia/Seoul"}
    assert got[6] == {"words": "At 2026-11-01", "raw": "", "timezone": ""}
    assert got[7] == {"words": "garbage", "raw": "", "timezone": ""}
    assert got[8] == {"words": "Unknown", "raw": "", "timezone": ""}
    assert got[9] == got[10] == got[11] == {"words": "", "raw": "", "timezone": ""}


def test_an_interval_reads_the_same_on_the_screen_and_in_the_tools(tmp_path):
    minutes = [1, 5, 45, 60, 90, 120, 1440, 2880, schedule.EVERY_MAX]
    said = _cron(tmp_path, *(("intervalText", [n]) for n in minutes))
    assert said == [schedule.every_text(n) for n in minutes]
    assert said[2:7] == ["Every 45 minutes", "Every hour", "Every 90 minutes", "Every 2 hours", "Every day"]
    assert _cron(tmp_path, *(("intervalText", [bad]) for bad in (0, -5, 1.5, "15", None))) == [""] * 5
    # 때가 정해져 있지 않아 시간대를 붙이지 않는다
    assert _cron(tmp_path, ("scheduleText", [{"every_minutes": 45, "timezone": "Asia/Seoul"}, {}])) == [{"words": "Every 45 minutes", "raw": "", "timezone": ""}]


def test_cron_words_obey_the_copy_rules(tmp_path):
    """늘 보이는 글 100자 이하 · 날 열거 값 · 한글 · en dash 가 없다(C1 · C7 · C13)."""
    words = [w for w in _cron(tmp_path, *(("cronText", [expr]) for expr, _ in CRON_WORDS)) if w]
    assert len(words) > 50                                                    # 양성 대조: 말로 옮긴 식이 많다
    for text in words:
        assert len(text) <= 100 and chr(0x2013) not in text and not re.search(r"[!가-힣]|undefined|null|NaN", text), text


# ── projects.js (WP11 · D224 — Workspace 탭의 프로젝트 목록 · Add project 창 · Chat 프로젝트 칩) ─────────────────────
# 응답의 모양은 라우트(`backend/projects_api.py`)의 계약이다. 화면은 이 모듈의 판정만 읽는다:
# 서버가 안 준 값은 지어내지 않고(null · ''), 서버가 켠다고 한 길만 켜며, 자격이 든 주소는 보내기 전에 거절한다. 날짜 시험은 시차 없는 ISO 문자열을
# 양쪽에 넘겨 기계의 시간대와 무관하게 만든다(둘 다 지역 시각으로 읽힌다).

def _projects(tmp_path, *calls):
    return _js(tmp_path, "projects.js", *calls)


def _projects_probe(tmp_path, body: str):
    """모듈을 직접 불러 식을 읽는다 — 상수(`STAGE_NAMES` · `SOURCES`)나 지역 시각으로 만든 숫자 `now` 는 `_js` 로 못 부른다."""
    node = _node()
    script = tmp_path / "projects_probe.mjs"
    script.write_text("import { pathToFileURL } from 'node:url'\n"
                      "const mod = await import(pathToFileURL(process.argv[2]).href)\n" + body + "\n", encoding="utf-8")
    proc = subprocess.run([node, str(script), str(LIB / "projects.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_projects_constants_are_the_ones_the_screens_name(tmp_path):
    got = _projects_probe(tmp_path, "console.log(JSON.stringify({ stages: mod.STAGE_NAMES, sources: mod.SOURCES, reason: mod.VERSION_REASON }))")
    assert got["stages"] == {"N0": "Observe", "N1": "Assist", "N2": "Fix", "N3": "Improve", "N4": "Build"}
    assert got["sources"] == [{"id": "local", "label": "Open local folder"}, {"id": "github", "label": "Clone from GitHub"},
                              {"id": "url", "label": "Clone from URL"}, {"id": "new", "label": "Create new"}]
    assert got["reason"] == "Not available on this version"


def test_a_project_is_paused_only_when_the_server_says_so(tmp_path):
    paused = _projects(tmp_path, ("isPaused", [{"autonomy": {"stage": "N1", "paused": True}}]), ("isPaused", [{"autonomy": {"paused": False}}]),
                       ("isPaused", [{"autonomy": {"paused": "true"}}]), ("isPaused", [{"autonomy": {"paused": 1}}]),
                       ("isPaused", [{}]), ("isPaused", [None]))
    assert paused == [True, False, False, False, False, False]                   # 서버가 `true` 라고 말한 것만 멈춤이다


def test_project_rows_read_both_shapes_and_drop_junk_rows(tmp_path):
    good = {"project_id": "a1", "name": "alpha", "autonomy": {"stage": "N1"}}
    other = {"project_id": "b2", "name": "beta"}
    junk = [None, 5, "x", [], {}, {"project_id": "c3"}, {"name": "no id"}, {"project_id": "", "name": "empty id"},
            {"project_id": "d4", "name": "  "}, {"project_id": 7, "name": "numeric id"}, {"project_id": "e5", "name": 9}]
    plain, wrapped, mixed = _projects(tmp_path, ("projectRows", [[good, other]]), ("projectRows", [{"projects": [good, other]}]),
                                      ("projectRows", [{"projects": [*junk[:3], good, *junk[3:], other]}]))
    assert plain == wrapped == mixed == [good, other]
    # 모양을 모르면 null(읽기 실패로 다룬다) - 모양은 아는 빈 목록과 다르다
    unknown = _projects(tmp_path, *(("projectRows", [d]) for d in (None, {}, {"projects": "x"}, {"rows": []}, "text", 42)))
    assert unknown == [None] * 6
    assert _projects(tmp_path, ("projectRows", [[]]), ("projectRows", [{"projects": []}])) == [[], []]


def test_open_prs_and_clone_path_never_invent_values(tmp_path):
    prs = _projects(tmp_path, *(("openPrs", [{"open_prs": n}]) for n in (0, 3, -1, 1.5, "3", None, "__NaN__", True)),
                    ("openPrs", [{}]), ("openPrs", [None]))
    assert prs == [0, 3] + [None] * 8                                           # 0 이상의 정수만 - 음수 · 소수 · 문자열 · NaN · 불리언은 모름이다
    clones = [{"path": "C:\\Users\\me\\nabla", "repo_id": "r1"}, {"path": "D:\\other", "repo_id": "r2"}]
    paths = _projects(tmp_path, ("clonePath", [{"clones": clones}]), ("clonePath", [{"clones": []}]),
                      ("clonePath", [{"clones": [{"repo_id": "r"}, clones[1]]}]), ("clonePath", [{"clones": "x"}]),
                      ("clonePath", [{}]), ("clonePath", [None]))
    assert paths == ["C:\\Users\\me\\nabla"] + [""] * 5                         # 첫 클론의 경로만 - 첫 칸에 경로가 없으면 둘째 것을 대신 쓰지 않는다


def test_the_project_source_is_the_repository_or_the_folder_name_never_a_path(tmp_path):
    # t2067 - 이름 칸에 곁들일 출처. 원격 열쇠(서버 `normalize_remote` 의 꼴 `<호스트>[:<포트>]/<경로>` - 점 없는 호스트 · 포트도 원격이다)면 `<경로>`,
    # 로컬 열쇠면 첫 클론 폴더의 이름 하나(경로 전체는 그리지 않는다). `remote` 칸은 원격의 이름(`origin`)이라 쓰지 않는다.
    # 표: (프로젝트, 출처, 곁들임) - 곁들임은 이름이 출처의 마지막 이름을 낱말 그대로 담으면 ''(대소문자 무시), 낱말의 일부만 겹치면(`Build` 의 `ui`) 곁들인다
    cases = [
        ({"name": "ㅁ", "project_key": "c:\\users\\me\\src\\nabla", "remote": "origin", "clones": [{"path": "C:\\Users\\me\\src\\nabla"}]}, "nabla", "nabla"),
        ({"name": "Billing", "project_key": "github.com/octo/billing-service", "remote": "origin", "clones": [{"path": "D:\\work\\billing"}]},
         "octo/billing-service", "octo/billing-service"),
        ({"name": "api-server", "project_key": "github.com/octo/api-server"}, "octo/api-server", ""),
        ({"name": "x", "project_key": "/home/me/tools", "clones": []}, "tools", "tools"),
        ({"name": "Infra", "project_key": "gitlab.example.com/group/sub/infra.git"}, "group/sub/infra", ""),
        ({"name": "ㅁ", "project_key": "code.example:2222/acme/api", "clones": [{"path": "/srv/checkout"}]}, "acme/api", "acme/api"),
        ({"name": "Q", "project_key": "gitserver/acme/api", "clones": [{"path": "/srv/checkout"}]}, "acme/api", "acme/api"),
        ({"name": "Build tools", "project_key": "github.com/acme/ui"}, "acme/ui", "acme/ui"),
        ({"name": "Nabla platform", "project_key": "github.com/octo/nabla"}, "octo/nabla", ""),
        ({"name": "y", "project_key": "git@github.com:octo/site", "clones": [{"path": "/srv/site"}]}, "site", "site"),
        ({"name": "z", "project_key": "c:\\", "clones": []}, "", ""),
        ({"name": "X", "project_key": "/srv/repo:", "clones": [{"path": "/srv/repo:"}]}, "repo:", "repo:"),       # `:` 로 끝나는 폴더 이름은 드라이브가 아니다
        ({"name": "कु", "project_key": "/srv/कि", "clones": [{"path": "/srv/कि"}]}, "कि", "कि"),               # 결합 부호가 다른 이름은 다른 이름이다
        ({}, "", ""),
    ]
    got = _projects(tmp_path, *(("projectSource", [p]) for p, _, _ in cases), *(("projectSourceHint", [p]) for p, _, _ in cases))
    assert got[:len(cases)] == [source for _, source, _ in cases]
    assert got[len(cases):] == [hint for _, _, hint in cases]
    # 경로 · 드라이브 · 자격이 섞인 열쇠는 그리지 않는다 - 역슬래시도, 앞머리 `/` 도, 드라이브 앞머리(`c:`)도 없다
    assert all("\\" not in s and not s.startswith("/") and not (len(s) >= 2 and s[1] == ":" and s[0].isalpha()) for s in got)
    assert _projects(tmp_path, ("projectSource", [None]), ("projectSourceHint", [None])) == ["", ""]


def test_the_project_filter_matches_the_name_or_the_source_never_a_path_or_id(tmp_path):
    # t2067 - 거르기는 화면에 보이는 것(이름 · 출처)만 견준다. NFKC · 대소문자 · 앞뒤 공백 무시, 빈 글은 다 맞는다
    local = {"project_id": "aaaaaaaaaaaaaaaa", "name": "ㅁ", "project_key": "c:\\users\\me\\src\\nabla", "clones": [{"path": "C:\\Users\\me\\src\\nabla"}]}
    billing = {"project_id": "bbbbbbbbbbbbbbbb", "name": "Billing", "project_key": "github.com/octo/billing-service"}
    said = {"project_id": "cccccccccccccccc", "name": "api-server", "project_key": "github.com/octo/api-server"}   # 이름이 레포를 말해 출처 줄이 없다
    cases = [(local, "nabla", True), (local, "ㅁ", True), (local, "  NABLA ", True), (local, "users", False), (local, "aaaa", False),
             (billing, "BILL", True), (billing, "octo/", True), (billing, "ｂｉｌｌ", True), (billing, "nabla", False),
             (said, "api", True), (said, "octo", False),                                                       # 생략된 출처로는 맞지 않는다
             (billing, "", True), (billing, "   ", True), (None, "x", False), (None, "", True)]
    got = _projects(tmp_path, *(("projectMatches", [p, q]) for p, q, _ in cases))
    assert got == [want for _, _, want in cases]
    assert _projects_probe(tmp_path, "console.log(JSON.stringify(mod.FILTER_FROM))") == 6


NOW = "2026-10-22T15:00:00"


def test_activity_label_forms(tmp_path):
    """C12 - 같은 날 `Today HH:MM`(24시간) · 어제 `Yesterday` · 같은 해 `Oct 21` · 다른 해 `Oct 21, 2025` · 못 읽으면 `—`."""
    cases = [("2026-10-22T14:02:00", "Today 14:02"), ("2026-10-22T00:05:00", "Today 00:05"), ("2026-10-22T23:59:00", "Today 23:59"),
             ("2026-10-21T23:59:00", "Yesterday"), ("2026-10-21T00:00:00", "Yesterday"),
             ("2026-10-20T10:00:00", "Oct 20"), ("2026-01-05T10:00:00", "Jan 5"),
             ("2025-10-21T10:00:00", "Oct 21, 2025"), ("2025-12-31T23:59:00", "Dec 31, 2025")]
    assert _projects(tmp_path, *(("activityLabel", [iso, NOW]) for iso, _ in cases)) == [want for _, want in cases]
    # 해가 바뀌는 날 - 어제는 해가 달라도 어제다
    assert _projects(tmp_path, ("activityLabel", ["2025-12-31T20:00:00", "2026-01-01T09:00:00"]),
                     ("activityLabel", ["2025-12-30T20:00:00", "2026-01-01T09:00:00"])) == ["Yesterday", "Dec 30, 2025"]
    # 달 이름은 직접 가진 표다(로캘에 기대지 않는다)
    months = _projects(tmp_path, *(("activityLabel", [f"2026-{m:02d}-15T10:00:00", "2026-12-31T12:00:00"]) for m in range(1, 13)))
    assert months == [f"{n} 15" for n in ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")]


def test_activity_label_junk_is_a_dash_and_now_may_be_a_number(tmp_path):
    junk = _projects(tmp_path, ("activityLabel", ["not a date", NOW]), ("activityLabel", ["", NOW]), ("activityLabel", [None, NOW]),
                     ("activityLabel", [42, NOW]), ("activityLabel", ["__undef__", NOW]), ("activityLabel", [{"at": 1}, NOW]))
    assert junk == ["—"] * 6                                                     # 문자열이 아니면 못 읽은 값이다(숫자도 - 0 이 1970년이 되지 않는다)
    probe = _projects_probe(tmp_path, """
const at = '2026-10-22T14:02:00'
const sameDay = new Date(2026, 9, 22, 15, 0, 0).getTime()
const nextDay = new Date(2026, 9, 23, 15, 0, 0).getTime()
console.log(JSON.stringify([mod.activityLabel(at, sameDay), mod.activityLabel(at, '2026-10-22T15:00:00'), mod.activityLabel(at, nextDay),
  mod.activityLabel('2001-01-01T10:00:00')]))
""")
    assert probe == ["Today 14:02", "Today 14:02", "Yesterday", "Jan 1, 2001"]   # 숫자 now == 문자열 now · now 를 빼면 지금(해가 다르다)


OFF = {"available": False, "reason": "Not available on this version", "fromServer": False}
ON = {"available": True, "reason": "", "fromServer": False}
GH_REASON = "GitHub CLI is not authenticated or is unavailable"
# WP08(#192)의 `GET /api/projects/sources` 꼴 - 길 넷의 `{available, reason}` 과 최상위 `create_github`(새 레포를 GitHub 에도 만드는 능력)
SERVER_SOURCES = {
    "sources": {"local": {"available": True, "reason": None}, "github": {"available": False, "reason": GH_REASON},
                "url": {"available": True, "reason": None}, "new": {"available": True, "reason": None}},
    "create_github": {"available": False, "reason": GH_REASON, "requires_session": True, "default_visibility": "private"},
}


def test_add_sources_from_a_server_document(tmp_path):
    (got,) = _projects(tmp_path, ("addSources", [SERVER_SOURCES, False]))      # 서버의 문서가 있으면 목록 라우트 여부는 상관없다
    off_gh = {"available": False, "reason": GH_REASON, "fromServer": True}
    assert got == {"local": ON, "github": off_gh, "url": ON, "new": ON, "createGithub": off_gh, "privateByDefault": True}
    public = {**SERVER_SOURCES, "create_github": {"available": True, "reason": None, "requires_session": True, "default_visibility": "public"}}
    (open_doc,) = _projects(tmp_path, ("addSources", [public, True]))
    assert open_doc["createGithub"] == ON and open_doc["privateByDefault"] is False       # 서버가 public 이라고 할 때만 기본이 공개다


def test_add_sources_treat_anything_but_an_explicit_true_as_off(tmp_path):
    doc = {"sources": {"local": {"available": "true"}, "github": {"available": 1, "reason": "   "}, "url": {"reason": "No ssh here"},
                       "new": {"available": True}}, "create_github": {"available": "yes", "default_visibility": "PUBLIC"}}
    (got,) = _projects(tmp_path, ("addSources", [doc, True]))
    assert got["local"] == OFF and got["github"] == OFF                         # "true" · 1 은 켠다는 말이 아니다, 공백뿐인 까닭은 까닭이 아니다
    assert got["url"] == {"available": False, "reason": "No ssh here", "fromServer": True}
    assert got["new"] == ON
    assert got["createGithub"] == OFF and got["privateByDefault"] is True       # 낱말이 정확히 `public` 이 아니면 비공개가 기본이다
    (partial,) = _projects(tmp_path, ("addSources", [{"sources": {"local": {"available": True}}}, True]))
    assert partial == {"local": ON, "github": OFF, "url": OFF, "new": OFF, "createGithub": OFF, "privateByDefault": True}   # 빠진 길은 꺼짐


def test_add_sources_without_a_server_document_follow_the_list_route(tmp_path):
    """출처 라우트가 없으면(404) 목록 라우트가 답했을 때만 로컬을 켠다 - 둘 다 없으면 넷 다 꺼짐. `sources` 가 없는 이상한 응답도 같다."""
    with_list, without_list, odd_array, odd_sources = _projects(
        tmp_path, ("addSources", [None, True]), ("addSources", [None, False]), ("addSources", [[], True]), ("addSources", [{"sources": "x"}, True]))
    assert with_list == {"local": ON, "github": OFF, "url": OFF, "new": OFF, "createGithub": OFF, "privateByDefault": True}
    assert without_list == {"local": OFF, "github": OFF, "url": OFF, "new": OFF, "createGithub": OFF, "privateByDefault": True}
    assert odd_array == odd_sources == with_list


def test_first_available_follows_the_source_order(tmp_path):
    def cell(on):
        return {"available": on, "reason": "", "fromServer": False}

    def sources(local, github, url, new):
        return {"local": cell(local), "github": cell(github), "url": cell(url), "new": cell(new), "createGithub": cell(False), "privateByDefault": True}

    got = _projects(tmp_path, ("firstAvailable", [sources(True, True, True, True)]), ("firstAvailable", [sources(False, True, True, True)]),
                    ("firstAvailable", [sources(False, False, True, True)]), ("firstAvailable", [sources(False, False, False, True)]),
                    ("firstAvailable", [sources(False, False, False, False)]), ("firstAvailable", [None]), ("firstAvailable", [{}]),
                    ("firstAvailable", [{"local": {"available": "yes"}}]))
    assert got == ["local", "github", "url", "new", None, None, None, None]
    # 404 + 목록 라우트 있음 -> 로컬로 시작, 목록 라우트도 없음 -> 고를 길이 없다
    with_list, without_list = _projects(tmp_path, ("addSources", [None, True]), ("addSources", [None, False]))
    assert _projects(tmp_path, ("firstAvailable", [with_list]), ("firstAvailable", [without_list])) == ["local", None]


ENTER, CREDENTIALS, QUERY, OPTION, SCHEME = ("Enter a repository URL", "Remove the user name or token from the URL",
                                             "Remove the query or fragment from the URL", "A repository URL can't start with -",
                                             "Use an https, ssh or git URL")
URL_CASES = [
    ("", ENTER), ("   ", ENTER), ("https://", ENTER), (None, ENTER),
    ("https://github.com/owner/repo.git", ""), ("https://github.com/owner/repo", ""), ("  https://github.com/owner/repo  ", ""),
    ("HTTPS://GitHub.com/owner/repo", ""), ("http://git.example/owner/repo", ""), ("git://github.com/owner/repo", ""),
    ("ssh://git@github.com/owner/repo.git", ""), ("git+ssh://git@github.com/owner/repo.git", ""), ("git@github.com:owner/repo.git", ""),
    ("file:///C:/repos/demo", ""), ("C:\\repos\\demo", ""), ("C:/repos/demo", ""), ("/srv/git/demo.git", ""),   # 서버가 받는 꼴은 화면도 막지 않는다
    ("https://user:token@github.com/owner/repo.git", CREDENTIALS), ("https://token@github.com/owner/repo.git", CREDENTIALS),
    ("https://git@github.com/owner/repo.git", CREDENTIALS),                    # https 의 사용자 정보는 이름이 git 이어도 자격이다
    ("ssh://user@host.example/owner/repo.git", CREDENTIALS), ("ssh://git:secret@host.example/owner/repo.git", CREDENTIALS),
    ("https://github.com/owner/repo.git?x=1", QUERY), ("https://github.com/owner/repo#readme", QUERY), ("git@github.com:owner/repo.git?x=1", QUERY),
    ("https://user:token@github.com/owner/repo.git?x=1", CREDENTIALS),         # 둘이 같이 있으면 자격이 먼저다
    ("-uhttps://github.com/owner/repo", OPTION), ("--upload-pack=x", OPTION),
    ("ftp://host.example/owner/repo", SCHEME), ("ext::sh -c x", SCHEME), ("owner/repo", SCHEME), ("localhost:3000/x", SCHEME),
    ("user@host.example:owner/repo.git", SCHEME), ("\\\\server\\share\\repo", SCHEME), ("//server/share/repo", SCHEME),
]


def test_url_problem_table(tmp_path):
    """자격(https 의 사용자 정보 · 비밀번호 · ssh 의 `git` 밖의 사용자) · 질의 · 조각 · 옵션 꼴은 보내기 전에 거절하고, 서버가 받는 꼴(http · git · git+ssh ·
    file · 절대 로컬 경로)은 화면도 막지 않는다. 판정의 정본은 서버의 `_remote` 다."""
    got = _projects(tmp_path, *(("urlProblem", [text]) for text, _ in URL_CASES))
    assert got == [want for _, want in URL_CASES]
    assert {want for _, want in URL_CASES} == {"", ENTER, CREDENTIALS, QUERY, OPTION, SCHEME}     # 표가 다섯 문제와 통과를 다 덮는다


def test_name_from_url(tmp_path):
    cases = [("https://github.com/owner/repo.git", "repo"), ("https://github.com/owner/repo", "repo"), ("https://github.com/owner/repo/", "repo"),
             ("git@github.com:owner/repo.git", "repo"), ("git@github.com:repo.git", "repo"), ("ssh://git@github.com/owner/repo.git", "repo"),
             ("https://github.com/owner/repo.git?ref=main#readme", "repo"), ("https://github.com/owner/My.Repo.GIT", "My.Repo"),
             ("C:\\repos\\demo", "demo"), ("C:/repos/demo.git", "demo"), ("/srv/git/site.git/", "site"), ("file:///C:/repos/tool", "tool"),
             ("https://github.com", ""), ("https://github.com/", ""), ("https://github.com/owner/.git", ""), ("", ""),
             ("owner/repo", ""), ("https:/", ""), (None, ""), (42, "")]
    assert _projects(tmp_path, *(("nameFromUrl", [text]) for text, _ in cases)) == [want for _, want in cases]


def test_is_github_url_matches_the_exact_host(tmp_path):
    yes = ["https://github.com/o/r", "https://GitHub.com/o/r", "ssh://git@github.com/o/r", "ssh://git@github.com:22/o/r", "git@github.com:o/r.git",
           "https://user:token@github.com/o/r"]
    no = ["https://github.com.evil.example/o/r", "https://notgithub.com/o/r", "https://www.github.com/o/r", "https://gitlab.com/o/r",
          "http://github.com/o/r", "git@gitlab.com:o/r.git", "github.com/o/r", "", "junk", None, 42]       # 첫 둘은 이름만 비슷한 호스트다
    got = _projects(tmp_path, *(("isGithubUrl", [text]) for text in [*yes, *no]))
    assert got == [True] * len(yes) + [False] * len(no)


def test_folder_name_and_repository_problems(tmp_path):
    """받을 자리의 마지막 조각(Name)과 새 GitHub 레포 이름(owner/name)은 서버가 거절할 꼴을 먼저 알린다."""
    names = [("api-server", ""), ("  My Project  ", ""), ("v1.2", ""), ("", "Enter a name"), ("   ", "Enter a name"), (None, "Enter a name"),
             ("a/b", 'Use a name without \\ / : * ? " < > |'), ("a\\b", 'Use a name without \\ / : * ? " < > |'),
             ("c:", 'Use a name without \\ / : * ? " < > |'), ("what?", 'Use a name without \\ / : * ? " < > |'), (".", 'Use a name without \\ / : * ? " < > |'),
             ("..", 'Use a name without \\ / : * ? " < > |'), ("ends.", "A name can't end with a dot"),
             ("CON", "Windows reserves this name"), ("nul.txt", "Windows reserves this name"), ("com1", "Windows reserves this name"), ("console", "")]
    assert _projects(tmp_path, *(("folderNameProblem", [n]) for n, _ in names)) == [want for _, want in names]
    bad = "Use owner/name, for example octo/my-project"
    repos = [("octo/my-project", ""), ("Octo-Org/repo.name_2", ""), ("  octo/site  ", ""), ("", "Enter owner/name"), (None, "Enter owner/name"),
             ("octo", bad), ("octo/", bad), ("/repo", bad), ("-octo/repo", bad), ("octo/re po", bad), ("octo/a/b", bad), ("octo/.", bad), ("octo/..", bad),
             ("o" * 40 + "/r", bad), ("octo/" + "r" * 101, bad)]
    assert _projects(tmp_path, *(("repositoryProblem", [r]) for r, _ in repos)) == [want for _, want in repos]


def test_destination_path_follows_the_parent_separator(tmp_path):
    cases = [(["C:\\Users\\me\\src", "api"], "C:\\Users\\me\\src\\api"), (["C:\\Users\\me\\src\\", "api"], "C:\\Users\\me\\src\\api"),
             (["C:\\", "api"], "C:\\api"), (["C:/work", "api"], "C:/work\\api"), (["/home/me/src", "api"], "/home/me/src/api"),
             (["/home/me/src/", " api "], "/home/me/src/api"), (["", "api"], ""), (["C:\\src", "  "], ""), ([None, "api"], ""), (["C:\\src", None], "")]
    assert _projects(tmp_path, *(("destinationPath", args) for args, _ in cases)) == [want for _, want in cases]


def test_repo_rows_read_the_repositories_route(tmp_path):
    ok = {"available": True, "reason": None, "repositories": [
        {"repository": "octo/api-server", "description": "API", "private": True}, {"repository": "octo/site", "description": None, "private": False},
        {"repository": "", "private": True}, {"name": "octo/x"}, None, "octo/y"]}
    (got,) = _projects(tmp_path, ("repoRows", [ok]))
    assert got == {"available": True, "reason": "", "rows": [{"name": "octo/api-server", "description": "API", "private": True},
                                                            {"name": "octo/site", "description": "", "private": False}]}
    off, off_blank, junk, empty = _projects(tmp_path, ("repoRows", [{"available": False, "reason": GH_REASON, "repositories": []}]),
                                           ("repoRows", [{"available": False}]), ("repoRows", [None]), ("repoRows", [{"repositories": []}]))
    assert off == {"available": False, "reason": GH_REASON, "rows": []}
    assert off_blank == junk == {"available": False, "reason": "Could not list GitHub repositories", "rows": []}
    assert empty == {"available": True, "reason": "", "rows": []}


PROJECT = {"project_id": "0123456789abcdef", "name": "api-server", "project_key": "github.com/octo/api-server"}


def _job(state="running", step="", progress=None, project=None, error="", cleanup=""):
    return {"state": state, "step": step, "progress": progress, "project": project,
            "project_id": project["project_id"] if project else "", "error": error, "cleanup": cleanup}


def test_job_view_reads_the_wp08_job(tmp_path):
    """WP08(#192)의 일 - `status`(queued · running · completed · failed · cancelled) · `stage` · 0 ~ 100 의 `progress` · 끝난 일의 `project` 기록."""
    cases = [({"job_id": "j1", "status": "queued", "stage": "queued", "progress": 0}, _job(step="queued", progress=0)),
             ({"status": "running", "stage": "cloning", "progress": 42}, _job(step="cloning", progress=42)),
             ({"status": "completed", "stage": "completed", "progress": 100, "project": PROJECT}, _job("done", "completed", 100, PROJECT)),
             ({"status": "completed", "project": {"project_id": "x"}}, _job("done")),            # 이름 없는 기록은 기록이 아니다(목록이 따라온다)
             ({"status": "failed", "stage": "failed", "error": "  GitHub clone failed; check repository access and try again  ",
               "cleanup": "Job-created folder removed"},
              _job("failed", "failed", error="GitHub clone failed; check repository access and try again", cleanup="Job-created folder removed")),
             ({"status": "cancelled", "stage": "cancelled"}, _job("cancelled", "cancelled")),
             ({"status": "paused"}, _job()), ({"state": "done"}, _job()),          # 모르는 상태 · 옛 칸 이름은 도는 일이다(끝났다고 지어내지 않는다)
             ({"progress": 150}, _job(progress=100)), ({"progress": -3}, _job(progress=0)), ({"progress": "50"}, _job()),
             ({"progress": "__NaN__"}, _job()), ({"stage": 5, "error": 7, "cleanup": []}, _job()),
             (None, _job()), ("junk", _job()), ([], _job())]
    assert _projects(tmp_path, *(("jobView", [doc]) for doc, _ in cases)) == [want for _, want in cases]


def test_job_label(tmp_path):
    cases = [({"step": "cloning", "progress": 42}, "Downloading · 42%"), ({"step": "queued", "progress": 0}, "Starting"),
             ({"step": "initializing", "progress": 10}, "Setting up · 10%"), ({"step": "creating_github", "progress": 80}, "Creating on GitHub · 80%"),
             ({"step": "registering", "progress": 90}, "Registering · 90%"), ({"step": "registering", "progress": 100}, "Registering"),
             ({"step": "cloning", "progress": 42.6}, "Downloading · 43%"), ({"step": "cloning"}, "Downloading"),
             ({"step": "weird", "progress": 30}, "Working · 30%"), ({"step": ""}, "Working"), ({"step": "cloning", "progress": "40"}, "Downloading"),
             ({"state": "cancelling", "step": "cloning", "progress": 40}, "Stopping"), (None, "Working")]
    assert _projects(tmp_path, *(("jobLabel", [job]) for job, _ in cases)) == [want for _, want in cases]


def test_job_lines_name_the_way_in(tmp_path):
    got = _projects(tmp_path, ("jobLines", [{"source": "local", "name": "nabla"}]), ("jobLines", [{"source": "github", "name": "api-server"}]),
                    ("jobLines", [{"source": "url", "name": "site", "error": "  Git operation failed  "}]), ("jobLines", [{"source": "new", "name": "tool"}]),
                    ("jobLines", [{"source": "weird", "name": "x"}]), ("jobLines", [{"source": "local"}]), ("jobLines", [None]))
    assert got == [
        {"running": "Adding nabla", "stopped": "Stopped adding nabla", "failed": "Could not add nabla"},
        {"running": "Cloning api-server", "stopped": "Stopped cloning api-server", "failed": "Could not clone api-server"},
        {"running": "Cloning site", "stopped": "Stopped cloning site", "failed": "Could not clone site — Git operation failed"},
        {"running": "Creating tool", "stopped": "Stopped creating tool", "failed": "Could not create tool"},
        {"running": "Cloning x", "stopped": "Stopped cloning x", "failed": "Could not clone x"},                  # 모르는 길은 받기로 읽는다
        {"running": "Adding", "stopped": "Stopped adding", "failed": "Could not add"},
        {"running": "Cloning", "stopped": "Stopped cloning", "failed": "Could not clone"},
    ]


# ── 프로젝트 화면의 Chats · Worktrees(D536) — 체크아웃 · 대화 귀속 · 마지막 활동 · 설정 본문 ───────────────────────────────

REPO = "C:\\Users\\fixture\\src\\nabla"
WT_FIX = "C:\\Users\\fixture\\wt\\fix-retry"
PROJECT = {"project_id": "p1", "name": "nabla", "project_key": "github.com/octo/nabla",
           "clones": [{"path": REPO, "repo_id": "r1"}], "default_branch": None, "github_status": True}


def test_path_key_folds_separators_and_only_drive_letter_case(tmp_path):
    got = _projects(tmp_path, *(("pathKey", [p]) for p in (
        "C:\\Users\\Fixture\\Src\\", "c:/users/fixture/src", "C:\\", "C:\\\\Users\\\\x\\\\", "/home/Dev/Repo/", "/home/Dev/Repo", "/", "  ", None, 7)))
    assert got == ["c:/users/fixture/src", "c:/users/fixture/src", "c:/", "c:/users/x", "/home/Dev/Repo", "/home/Dev/Repo", "/", "", "", ""]


def test_project_checkouts_put_clones_first_then_worktrees_by_branch(tmp_path):
    trees = [
        {"worktree_id": "external_b", "path": "C:\\Users\\fixture\\wt\\zeta", "branch": "zeta", "managed": False, "missing": False, "state": "external"},
        {"worktree_id": "w1", "path": WT_FIX, "branch": "fix/retry", "managed": True, "missing": True, "state": "setup_failed"},
        {"worktree_id": "dup", "path": REPO + "\\", "branch": "main"},                 # 클론과 같은 경로 - 버린다
        {"worktree_id": "x", "path": ""}, None, "junk",
        {"worktree_id": "external_a", "path": "C:\\Users\\fixture\\wt\\detached-one", "branch": None},
    ]
    got = _projects(tmp_path, ("projectCheckouts", [PROJECT, trees]))[0]
    assert [(c["name"], c["branch"], c["main"]) for c in got] == [
        ("nabla", "", True), ("detached-one", "", False), ("fix-retry", "fix/retry", False), ("zeta", "zeta", False)]
    assert got[0]["worktreeId"] == "r1" and got[0]["key"] == "c:/users/fixture/src/nabla"           # 클론의 세션 상태 열쇠는 repo_id 다
    fix = got[2]
    assert (fix["managed"], fix["missing"], fix["state"], fix["worktreeId"], fix["path"]) == (True, True, "setup_failed", "w1", WT_FIX)
    assert _projects(tmp_path, ("projectCheckouts", [None, None]), ("projectCheckouts", [{"clones": "x"}, "x"])) == [[], []]


def test_checkout_for_takes_the_deepest_match_on_folder_boundaries(tmp_path):
    inner = "C:\\Users\\fixture\\src\\nabla\\.worktrees\\inner"
    checkouts = _projects(tmp_path, ("projectCheckouts", [PROJECT, [{"worktree_id": "w2", "path": inner, "branch": "inner"}]]))[0]
    paths = [REPO, REPO + "\\backend", "c:/users/FIXTURE/src/nabla/frontend/", inner + "\\src", REPO + "-wt\\other", "C:\\Users\\fixture\\src", "", None]
    got = _projects(tmp_path, *(("checkoutFor", [checkouts, p]) for p in paths))
    assert [c["name"] if c else None for c in got] == ["nabla", "nabla", "nabla", "inner", None, None, None, None]
    posix = _projects(tmp_path, ("projectCheckouts", [{"clones": [{"path": "/home/dev/Repo"}]}, []]))[0]
    assert [bool(c) for c in _projects(tmp_path, ("checkoutFor", [posix, "/home/dev/Repo/x"]), ("checkoutFor", [posix, "/home/dev/repo/x"]))] == [True, False]


def test_project_chats_belong_by_folder_or_by_session_state(tmp_path):
    checkouts = _projects(tmp_path, ("projectCheckouts", [PROJECT, [{"worktree_id": "external_1", "path": WT_FIX, "branch": "fix/retry"}]]))[0]
    chats = [
        {"id": "c-main", "title": " Fix the retry bug ", "agent": "codex", "workspace": REPO + "\\backend", "updated_at": "2026-10-29T10:00:00"},
        {"id": "c-wt", "title": "", "agent": "del", "workspace": WT_FIX, "updated_at": "2026-10-30T09:00:00"},
        {"id": "c-state", "title": "Docs", "workspace": None, "updated_at": "2026-10-28T08:00:00"},            # 폴더가 없지만 세션 상태가 이 프로젝트로 읽었다
        {"id": "c-other", "title": "Elsewhere", "workspace": "C:\\Users\\fixture\\src\\site", "updated_at": "2026-10-30T11:00:00"},
        {"id": "c-other-state", "title": "Other project", "workspace": None, "updated_at": "2026-10-30T12:00:00"},
        {"title": "no id", "workspace": REPO}, None,
    ]
    snapshot = {
        "sessions": {"chat:c-main": {"state": "Waiting", "unread": False, "worktree_id": "r1"},
                     "chat:c-state": {"state": None, "unread": True, "worktree_id": "w9"},
                     "chat:c-other-state": {"state": "Failed", "worktree_id": "w8"}},
        "worktrees": {"r1": {"project_id": "p1"}, "w9": {"project_id": "p1"}, "w8": {"project_id": "p2"}},
    }
    got = _projects(tmp_path, ("projectChats", [{"chats": chats, "checkouts": checkouts, "snapshot": snapshot, "projectId": "p1"}]))[0]
    assert [c["id"] for c in got] == ["c-wt", "c-main", "c-state"]                 # 최근 것이 먼저, 다른 프로젝트 · id 없는 줄은 빠진다
    assert [c["title"] for c in got] == ["", "Fix the retry bug", "Docs"]
    assert [c["checkout"]["branch"] if c["checkout"] else None for c in got] == ["fix/retry", "", None]
    assert [c["session"]["state"] if c["session"] else None for c in got] == [None, "Waiting", None]
    assert got[2]["session"] == snapshot["sessions"]["chat:c-state"]
    # Workspace 의 가운데가 그 대화를 이을지 · 어느 폴더로 이을지 정하는 칸(D632) - 작업 폴더와 팀, 없거나 빈 값은 ''
    assert [c["workspace"] for c in got] == [WT_FIX, REPO + "\\backend", ""]
    assert [c["structure"] for c in got] == ["", "", ""]
    team = _projects(tmp_path, ("projectChats", [{"chats": [{"id": "c-team", "structure": "release", "workspace": REPO}], "checkouts": checkouts,
                                                   "snapshot": None, "projectId": "p1"}]))[0]
    assert team[0]["structure"] == "release" and team[0]["agent"] == ""
    # 세션 상태가 없어도 폴더로는 귀속된다 - 프로젝트 id 가 없으면 세션 상태로는 귀속하지 않는다
    bare = _projects(tmp_path, ("projectChats", [{"chats": chats, "checkouts": checkouts, "snapshot": None, "projectId": ""}]),
                     ("projectChats", [{}]))
    assert [c["id"] for c in bare[0]] == ["c-wt", "c-main"] and bare[1] == []


def test_last_activity_is_the_latest_session_of_the_project(tmp_path):
    snapshot = {
        "sessions": {
            "chat:a": {"since": "2026-10-29T10:00:00", "worktree_id": "r1"},
            "run:b": {"since": "2026-10-30T07:30:00", "worktree_id": "w1"},
            "chat:c": {"since": "2026-10-30T23:00:00", "worktree_id": "w2"},          # 다른 프로젝트
            "chat:d": {"since": "not a time", "worktree_id": "r1"},
            "chat:e": {"since": None, "worktree_id": "r1"}, "chat:f": {"since": "2026-10-31T00:00:00"},
        },
        "worktrees": {"r1": {"project_id": "p1"}, "w1": {"project_id": "p1"}, "w2": {"project_id": "p2"}},
    }
    got = _projects(tmp_path, ("lastActivityAt", [snapshot, "p1"]), ("lastActivityAt", [snapshot, "p2"]), ("lastActivityAt", [snapshot, "p3"]),
                    ("lastActivityAt", [snapshot, ""]), ("lastActivityAt", [None, "p1"]), ("lastActivityAt", [{"sessions": {}}, "p1"]))
    assert got == ["2026-10-30T07:30:00", "2026-10-30T23:00:00", None, None, None, None]


def test_settings_changes_carry_only_what_changed(tmp_path):
    named = {**PROJECT, "default_branch": "main", "github_status": True}
    got = _projects(tmp_path,
                    ("settingsChanges", [PROJECT, {"name": "nabla", "branch": "", "githubStatus": True}]),
                    ("settingsChanges", [PROJECT, {"name": "  Nabla app ", "branch": " dev ", "githubStatus": False}]),
                    ("settingsChanges", [named, {"name": "nabla", "branch": "  ", "githubStatus": True}]),       # 비우면 자동(null)으로 되돌린다
                    ("settingsChanges", [PROJECT, {"name": "   ", "branch": ""}]),                              # 빈 이름은 보내지 않는다 - 창이 먼저 막는다
                    ("settingsChanges", [PROJECT, {"name": "nabla"}]),                                          # GitHub 칸이 없는 창은 그 값을 건드리지 않는다
                    ("settingsChanges", [None, None]))
    assert got == [{}, {"name": "Nabla app", "default_branch": "dev", "github_status": False}, {"default_branch": None}, {}, {}, {}]
    names = _projects(tmp_path, *(("projectNameProblem", [t]) for t in ("nabla", "  ", None, "x" * 200, "x" * 201, "a\tb")))
    assert names == ["", "Enter a name", "Enter a name", "", "Use at most 200 characters", "Remove the control characters"]
    gh = _projects(tmp_path, ("isGithubProject", [PROJECT]), ("isGithubProject", [{"project_key": "gitlab.com/octo/x"}]),
                   ("isGithubProject", [{"project_key": "c:/users/fixture/src/local"}]), ("isGithubProject", [None]))
    assert gh == [True, False, False, False]


# ── WP08 서버가 실제로 돌려준 문서 -> projects.js ─────────────────────────────────────────────────────────────────────
# 위 표들은 설계 메모 §3 의 꼴을 손으로 적은 것이다. WP11 화면이 먼저 main 에 들어오고 WP08 서버(#192)가 그 위로 합쳐졌으므로, 서버의 라우터가
# 실제로 낸 문서를 그대로 이 모듈의 판정에 넣어 두 쪽의 계약이 갈라지면 빨개지게 한다. gh 는 띄우지 않고(가용성과 목록만 합성) git 은 tmp 의
# 로컬 레포만 쓴다. 등록 본문은 Add project 창이 짓는 꼴 그대로다(빈 칸은 빠진다 - 설계 메모 §3.3).

async def test_projects_module_reads_the_documents_the_wp08_routes_return(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import httpx
    from fastapi import FastAPI

    from backend import project_add, projects_api

    _node()                                                                   # node 가 없으면 서버를 띄우기 전에 멈춘다
    data, gitconfig = tmp_path / "data", tmp_path / "gitconfig"
    data.mkdir()
    gitconfig.write_text("", encoding="utf-8")
    for key, value in (("NABLA_ROOT", str(data)), ("GIT_CONFIG_GLOBAL", str(gitconfig)), ("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_TERMINAL_PROMPT", "0")):
        monkeypatch.setenv(key, value)
    repo, plain = tmp_path / "tool", tmp_path / "not-a-repo"                 # 로컬 등록할 레포 · URL 클론이 실패할 출처
    repo.mkdir()
    plain.mkdir()
    for args in (["init", "--initial-branch", "main"],
                 ["-c", "user.name=Project test", "-c", "user.email=project@example.test", "-c", "commit.gpgsign=false",
                  "commit", "--allow-empty", "-m", "Initial"]):
        made = subprocess.run(["git", "-C", str(repo), "-c", "core.fsmonitor=false", "-c", "init.templateDir=", *args],
                              capture_output=True, text=True, timeout=30)
        assert made.returncode == 0, made.stderr

    gh = {"available": True, "reason": None}
    listing = json.dumps([{"nameWithOwner": "octo/tool", "description": "A tool", "isPrivate": True},
                          {"nameWithOwner": "octo/site", "description": None, "isPrivate": False}])
    real_run = project_add._run_command

    async def github_status():
        return dict(gh)

    async def local_git_or_listing(args, *, cwd, timeout=30, on_stderr_line=None):
        if args[:3] == ["gh", "repo", "list"]:
            return SimpleNamespace(returncode=0, stdout=listing, stderr="", timed_out=False)
        assert args[0] == "git", args                                         # 그 밖의 바깥 CLI 는 띄우지 않는다
        return await real_run(args, cwd=cwd, timeout=timeout, on_stderr_line=on_stderr_line)

    monkeypatch.setattr(project_add, "github_status", github_status)
    monkeypatch.setattr(project_add, "_run_command", local_git_or_listing)

    app = FastAPI()
    app.include_router(projects_api.router, prefix="/api")

    @app.middleware("http")
    async def browser_session(request, call_next):
        # 인증 경계는 test_approval_human · test_project_add_api 가 잰다. 여기서는 화면이 쓰는 브라우저 세션의 상태만 준다
        request.state.nabla_auth = {"kind": "session", "session": "synthetic-session"}
        return await call_next(request)

    manager = app.state.project_add_manager = project_add.ProjectAddManager()

    async def finished(client, job_id):
        async with asyncio.timeout(60):
            while True:
                job = (await client.get(f"/api/projects/jobs/{job_id}")).json()
                if job["status"] in {"completed", "failed", "cancelled"}:
                    return job
                await asyncio.sleep(0.01)

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            sources = (await client.get("/api/projects/sources")).json()
            repositories = (await client.get("/api/projects/github/repositories", params={"q": ""})).json()
            added = await client.post("/api/projects", json={"source": "local", "path": str(repo), "name": "Tool"})
            assert added.status_code == 202, added.text
            accepted = added.json()
            done = await finished(client, accepted["job_id"])
            listed = (await client.get("/api/projects")).json()
            cloned = await client.post("/api/projects", json={"source": "url", "url": str(plain), "path": str(tmp_path / "clone")})
            assert cloned.status_code == 202, cloned.text                    # 실패는 거절이 아니라 일의 결과다
            failed = await finished(client, cloned.json()["job_id"])
            gh.update(available=False, reason="GitHub CLI is not authenticated or is unavailable")
            signed_out = (await client.get("/api/projects/sources")).json()
    finally:
        await manager.close()

    project = done["project"]
    assert done["status"] == "completed" and project["name"] == "Tool", done
    assert failed["status"] == "failed" and not (tmp_path / "clone").exists(), failed
    (view_accepted, view_done, view_failed, rows, server_sources, server_signed_out, repos,
     paused, clone) = _projects(
        tmp_path, ("jobView", [accepted]), ("jobView", [done]), ("jobView", [failed]), ("projectRows", [listed]),
        ("addSources", [sources, True]), ("addSources", [signed_out, True]), ("repoRows", [repositories]),
        ("isPaused", [project]), ("clonePath", [project]))
    # 202 의 일은 도는 일이고, 끝난 일의 기록으로 화면이 그 프로젝트를 바로 연다
    assert view_accepted == _job(step="queued", progress=0)
    assert view_done == _job("done", "completed", 100, project)
    assert view_failed["state"] == "failed" and view_failed["error"] == failed["error"] and view_failed["cleanup"] == failed["cleanup"]
    assert view_failed["error"] and view_failed["cleanup"]                    # 실패 · 정리 문장은 서버의 말이 그대로 화면에 간다
    label, lines = _projects(tmp_path, ("jobLabel", [view_accepted]), ("jobLines", [{**view_failed, "source": "url", "name": "clone"}]))
    assert label == "Starting" and lines["failed"] == f"Could not clone clone — {failed['error']}"
    # 목록 · 프로젝트 화면 · Chat 칩이 읽는 칸
    assert rows == listed == [project]
    assert paused is False
    assert clone and os.path.normcase(clone) == os.path.normcase(str(repo.resolve()))
    # 출처 - gh 가 로그인돼 있으면 네 길과 GitHub 만들기가 켜지고(기본 비공개), 아니면 서버의 까닭이 그대로 보인다
    assert server_sources == {"local": ON, "github": ON, "url": ON, "new": ON, "createGithub": ON, "privateByDefault": True}
    off_gh = {"available": False, "reason": "GitHub CLI is not authenticated or is unavailable", "fromServer": True}
    assert server_signed_out == {"local": ON, "github": off_gh, "url": ON, "new": ON, "createGithub": off_gh, "privateByDefault": True}
    assert repos == {"available": True, "reason": "", "rows": [{"name": "octo/tool", "description": "A tool", "private": True},
                                                               {"name": "octo/site", "description": "", "private": False}]}


def test_projects_module_stays_pure():
    """node 가 그대로 불러야 하고(`import` 가 없다) 브라우저 전역을 만지지 않으며 달 이름은 직접 가진 표다(`toLocale*` 에 기대지 않는다)."""
    src = (LIB / "projects.js").read_text(encoding="utf-8")
    assert "export function projectRows" in src and "export function activityLabel" in src       # 양성 대조 - 모듈을 실제로 읽었다
    assert not re.search(r"^import ", src, re.M), "순수 모듈이 다른 모듈을 import 한다"
    for banned in ("window", "document", "localStorage", "navigator", "fetch(", "toLocale"):
        assert banned not in src, f"projects.js 가 {banned} 를 쓴다"
    # 음성 대조 - 위 검사는 실제로 어긴 소스를 잡는다
    bad = "import { api } from '../api.js'\nexport const w = window.innerWidth + new Date().toLocaleString()\n"
    assert re.search(r"^import ", bad, re.M) and all(token in bad for token in ("window", "toLocale"))
