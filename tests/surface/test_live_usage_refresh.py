"""사용량 저장소(`frontend/src/lib/liveData.js`)의 다시 읽기 — 서버가 바뀐 **뒤**의 읽기는 바뀌기 전에 시작한 읽기에 합쳐지지 않는다(D483 리뷰 P2).

Settings · Usage 는 계정 폴더를 저장한 직후 `refreshUsage(false, {full: true, afterChange: true})` 로 그 계정을 다시 읽는다. 도는 전체 읽기(Usage 탭의 주기 읽기 · Refresh)가 있을 때
옛 판은 그 약속을 그대로 돌려줘서, 새 폴더는 조회하지 않고 **저장 전의** 응답(`auth_expired`)으로 화면이 남았다.

실제 저장소 코드를 node 로 돌린다: 임시 폴더에 `liveData.js` 의 사본과 import 마다(react · api · projects · activityEvents · personalAgent · keepAwakeActivity · appRequests · startApproval 등, 목록은 `STUBS`)의 스텁만 둔다. 첫 서버 응답을 보류해
"읽기가 도는 중에 저장" 을 만들고, 늦게 도착하는 옛 응답이 새 결과를 덮지 못하는 것(요청 순번)까지 잰다. node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
스텁이 없는 상대 import 가 새로 생기면 node 의 `ERR_MODULE_NOT_FOUND` 대신 어느 import 인지 밝히며 실패한다(main 이 `personalAgent.js` import 를 더했을 때 병합 뒤에야 이 시험이 그렇게 깨졌다).

같은 틀로 채팅 엔진의 기다리는 요청 저장소(D651 3단계)도 잰다 - 멤버의 판에서 거름이 닫은 길(403)로 알아 둔 것이 같은 창에 주인이 들어와 거름이 바뀌면 잊혀야 한다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIVE_DATA = REPO_ROOT / "frontend" / "src" / "lib" / "liveData.js"

STUBS = {
    "react-stub.mjs": (
        "export const cleanups = []\n"
        "export let runEffects = false\n"
        "export const setRunEffects = (v) => { runEffects = v }\n"
        "export const listeners = []\n"
        "export const useEffect = (fn) => { if (runEffects) { const c = fn(); if (typeof c === 'function') cleanups.push(c) } }\n"
        "export const useMemo = (fn) => fn()\n"
        "let stateHook = null\n"
        "let refHook = null\n"
        "export const setStateHook = (fn) => { stateHook = fn }\n"
        "export const setRefHook = (fn) => { refHook = fn }\n"
        "export const useState = (init) => stateHook ? stateHook(init) : [typeof init === 'function' ? init() : init, () => {}]\n"
        "export const useCallback = (fn) => fn\n"
        "export const useRef = (init) => refHook ? refHook(init) : ({ current: init })\n"
        "export const useSyncExternalStore = (subscribe, getSnapshot) => { if (runEffects && typeof subscribe === 'function') cleanups.push(subscribe(() => listeners.push(Date.now()))); return getSnapshot() }\n"),
    "activityEvents-stub.mjs": "export const diffActivity = () => []\nexport const runName = () => ''\n",
    "personalAgent-stub.mjs": "export const personalRows = () => []\n",
    "projects-stub.mjs": "export const jobView = () => null\nexport const projectRows = () => []\n",
    "keepAwakeActivity-stub.mjs": "export const hasWorkingSessions = () => false\n",
    "appRequests-stub.mjs": "export const waitingRequestCount = () => 0\n",
    "handoffModel-stub.mjs": "export const waitingHandoffs = () => 0\n",
    "startApproval-stub.mjs": "export const approvalQueue = () => []\n",
    "agentPictures-stub.mjs": "export const publishAgentPictures = () => {}\n",
    "projectPictures-stub.mjs": "export const followProjectPictures = () => {}\n",
    # Inbox 를 열기 전에도 세는 결정(`useWaitingDecisions`)의 읽기와 셈 - 아래의 어느 시험도 그 훅을 켜지 않는다
    "visiblePoll-stub.mjs": "export const pageHidden = () => false\nexport const intervalWhileVisible = () => () => {}\n",
    "assistantWork-stub.mjs": (
        "export const needsPaste = (item) => item.state === 'waiting' && item.needs_paste === true && Boolean(item.paste_text)\n"
    ),
    "waitingDecisions-stub.mjs": "export const decisionCount = () => 0\n",
    "lastSeen-stub.mjs": "export const onForgetLastSeen = () => () => {}\n",
    # Activity 의 줄을 잇는 규칙(D927)은 React 도 api 도 부르지 않는 글이라 흉내 대신 진짜를 둔다
    "auditRows-stub.mjs": (LIVE_DATA.parent / "auditRows.js").read_text(encoding="utf-8"),
    # 거름(lib/routeGate.js)의 흉내 - 진짜처럼 바뀌면 구독한 쪽을 부른다
    "routeGate-stub.mjs": (
        "let gate = null\n"
        "const listeners = new Set()\n"
        "export function setRouteGate(next) { gate = next; for (const fn of listeners) fn() }\n"
        "export function subscribeRouteGate(fn) { listeners.add(fn); return () => listeners.delete(fn) }\n"),
    # 서버 흉내 - 첫 전체 읽기는 보류했다가 `releaseFirst()` 로 풀고(저장 전의 옛 응답), 그 뒤의 읽기는 바로 새 응답을 준다
    "api-stub.mjs": (
        "export const log = []\n"
        "const STALE = { providers: {}, accounts: [{ id: 'claude:agent-work', status: 'auth_expired' }] }\n"
        "const FRESH = { providers: {}, accounts: [{ id: 'claude:agent-work', status: 'ok' }] }\n"
        "let held = null\n"
        "export const releaseFirst = () => held()\n"
        "export const api = {\n"
        "  usage: (refresh) => {\n"
        "    log.push(refresh ? 'refresh' : 'full')\n"
        "    if (log.length === 1) return new Promise((resolve) => { held = () => resolve(STALE) })\n"
        "    return Promise.resolve(FRESH)\n"
        "  },\n"
        "  usageCached: () => { log.push('cached'); return Promise.resolve(FRESH) },\n"
        "  terminals: () => {\n"
        "    terminalLog.push('terminals')\n"
        "    return new Promise((resolve) => { terminalResolvers.push(resolve) })\n"
        "  },\n"
        "  activeRuns: () => new Promise(() => {}),\n"
        "  approvals: () => Promise.resolve([]),\n"
        "  unreadReports: () => Promise.resolve({ total: 0 }),\n"
        "  requestedTasks: () => Promise.resolve({ total: 0, tasks: [] }),\n"
        "  apps: { requests: () => Promise.resolve({ requests: [] }) },\n"
        "  handoffs: { list: () => Promise.resolve({ handoffs: [] }) },\n"
        "  setupRequests: () => Promise.resolve({ requests: [] }),\n"
        "  routineDecisions: () => Promise.resolve({ questions: [] }),\n"
        "  engine: {\n"
        "    openCards: () => Promise.resolve({ cards: [] }),\n"
        "    requests: () => {\n"
        "      engineLog.push(engineStatus)\n"
        "      if (engineStatus !== 200) { const e = new Error('closed'); e.status = engineStatus; return Promise.reject(e) }\n"
        "      return Promise.resolve({ requests: [{ threadId: 't-1', requestId: 'r-1' }] })\n"
        "    },\n"
        "  },\n"
        "}\n"
        "export const engineLog = []\n"
        "export const terminalLog = []\n"
        "export const terminalResolvers = []\n"
        "let engineStatus = 403\n"
        "export const setEngineStatus = (value) => { engineStatus = value }\n"),
}

DRIVER = r"""
globalThis.document = { visibilityState: 'visible', addEventListener() {} }
const { refreshUsage, useLiveUsage } = await import('./liveData.mjs')
const { log, releaseFirst } = await import('./api-stub.mjs')
const status = () => useLiveUsage({ full: true }).data?.accounts?.[0]?.status ?? null
const within = (promise, ms) => Promise.race([promise, new Promise((resolve) => setTimeout(() => resolve('timed out'), ms))])
const [force, options] = JSON.parse(process.argv[2])

const first = refreshUsage(false, { full: true })                 // 전체 읽기가 도는 중(응답은 보류)
const second = refreshUsage(force, options)                       // 폴더를 저장한 직후의 다시 읽기(또는 Retry)
const same = first === second
const answered = await within(second, 300)
const afterSecond = status()
releaseFirst()                                                     // 저장 전에 시작한 옛 응답이 이제 도착한다
await within(first, 300)
console.log(JSON.stringify({ calls: log, same, answered: answered === 'timed out' ? answered : 'data', afterSecond, afterFirst: status() }))
process.exit(0)
"""

# 채팅 엔진의 기다리는 요청(D651 3단계) - 멤버의 판에서 거름이 닫은 길(403)은 알아 둔 뒤 묻지 않고, 같은 창에 주인이 들어와 거름이 걷히면 다시 묻는다
ENGINE_DRIVER = r"""
globalThis.document = { visibilityState: 'visible', addEventListener() {} }
const { refreshEngineRequests, useLiveEngineRequests } = await import('./liveData.mjs')
const { engineLog, setEngineStatus } = await import('./api-stub.mjs')
const { setRouteGate } = await import('./routeGate-stub.mjs')
const snap = () => useLiveEngineRequests(true)
setRouteGate({ refusal: () => 'closed' })             // 멤버가 들어왔다 - 거름이 주인의 길을 닫는다(apiFetch 가 403 을 지어 준다)
await refreshEngineRequests()
const latched = snap().missing
await refreshEngineRequests()                         // 다음 주기 - 닫힌 길은 더 묻지 않는다
const whileMember = engineLog.length
setEngineStatus(200)
setRouteGate(null)                                    // 멤버가 나가고 같은 창에 주인이 들어왔다
await refreshEngineRequests()
console.log(JSON.stringify({ latched, whileMember, calls: engineLog, rows: snap().rows.length, missing: snap().missing }))
process.exit(0)
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


LIVE_DATA_IMPORTS = (
    ("from 'react'", "from './react-stub.mjs'"),
    ("from '../api.js'", "from './api-stub.mjs'"),
    ("from './activityEvents.js'", "from './activityEvents-stub.mjs'"),
    ("from './personalAgent.js'", "from './personalAgent-stub.mjs'"),
    ("from './projects.js'", "from './projects-stub.mjs'"),
    ("from './keepAwakeActivity.js'", "from './keepAwakeActivity-stub.mjs'"),
    ("from './appRequests.js'", "from './appRequests-stub.mjs'"),
    ("from '../features/agent-handoff/handoffModel.js'", "from './handoffModel-stub.mjs'"),
    ("from './startApproval.js'", "from './startApproval-stub.mjs'"),
    ("from './routeGate.js'", "from './routeGate-stub.mjs'"),
    ("from './agentPictures.js'", "from './agentPictures-stub.mjs'"),
    ("from './projectPictures.js'", "from './projectPictures-stub.mjs'"),
    ("from './visiblePoll.js'", "from './visiblePoll-stub.mjs'"),
    ("from './assistantWork.js'", "from './assistantWork-stub.mjs'"),
    ("from './waitingDecisions.js'", "from './waitingDecisions-stub.mjs'"),
    ("from './lastSeen.js'", "from './lastSeen-stub.mjs'"),
    ("from './auditRows.js'", "from './auditRows-stub.mjs'"),
)


def _rewrite_live_data() -> str:
    source = LIVE_DATA.read_text(encoding="utf-8")
    for old, new in LIVE_DATA_IMPORTS:
        assert source.count(old) == 1, f"liveData.js no longer imports {old} once - update the stubs"
        source = source.replace(old, new)
    unstubbed = [spec for spec in re.findall(r"""from\s+['"](\.{1,2}/[^'"]+)['"]""", source) if not spec.endswith("-stub.mjs")]
    assert not unstubbed, f"liveData.js imports {unstubbed}, which this test has no stub for - add one to STUBS"
    return source


def _run(tmp_path, force=None, options=None, *, driver: str = DRIVER):
    (tmp_path / "liveData.mjs").write_text(_rewrite_live_data(), encoding="utf-8")
    for name, text in STUBS.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / "drive.mjs").write_text(driver, encoding="utf-8")
    proc = subprocess.run([_node(), "drive.mjs", json.dumps([force, options])], cwd=tmp_path, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_a_read_after_a_change_starts_a_new_request_and_the_late_old_answer_is_dropped(tmp_path):
    out = _run(tmp_path, False, {"full": True, "afterChange": True})
    assert out["calls"] == ["full", "full"] and out["same"] is False        # 도는 읽기에 합쳐지지 않았다
    assert out["answered"] == "data" and out["afterSecond"] == "ok"          # 새 폴더의 응답으로 화면이 바뀐다
    assert out["afterFirst"] == "ok"                                         # 늦게 온 저장 전의 응답은 순번으로 버려진다


def test_a_plain_full_read_still_joins_the_one_in_flight(tmp_path):
    """기본 동작은 그대로다 - 쓰기가 없는 읽기는 도는 요청에 합쳐 서버 호출을 늘리지 않는다."""
    out = _run(tmp_path, False, {"full": True})
    assert out["calls"] == ["full"] and out["same"] is True
    assert out["answered"] == "timed out"                                    # 보류된 첫 응답을 같이 기다린다
    assert out["afterFirst"] == "auth_expired"


def test_a_forced_read_never_joins_either(tmp_path):
    """Retry · 로그인을 마친 뒤의 읽기(`force`)는 늘 새 요청이다 - 이 동작은 그대로다."""
    out = _run(tmp_path, True, {})
    assert out["calls"] == ["full", "refresh"] and out["same"] is False


def test_engine_requests_closed_to_a_member_are_asked_again_when_the_owner_signs_in(tmp_path):
    """멤버의 판에서 거름이 닫은 `GET /api/engine/requests`(403)는 한 번 알아낸 뒤 묻지 않는다. 같은 창에 주인이 들어와 거름이 바뀌면 그 앎을 잊고 다시 묻는다 -
    아니면 주인의 Inbox 엔진 줄 · 레일 수가 새로 고칠 때까지 0 으로 남아 위임 Task 가 사람을 기다린다."""
    out = _run(tmp_path, driver=ENGINE_DRIVER)
    assert out["latched"] is True and out["whileMember"] == 1
    assert out["calls"] == [403, 200] and out["rows"] == 1 and out["missing"] is False


AUDIT_HIDDEN_DRIVER = r"""
let now = 100000
Date.now = () => now
let nextId = 1
const timers = new Map()
globalThis.setTimeout = (fn, ms = 0) => {
  const id = nextId++
  timers.set(id, { id, fn, at: now + Math.max(0, ms), delay: ms })
  return id
}
globalThis.clearTimeout = (id) => { timers.delete(id) }
globalThis.setInterval = (fn, ms = 0) => {
  const id = nextId++
  const step = Math.max(1, ms)
  const entry = { id, fn: null, at: now + step, delay: step, interval: true }
  entry.fn = () => {
    if (!entry.cleared) {
      entry.at = now + step
      timers.set(id, entry)
      fn()
    }
  }
  timers.set(id, entry)
  return id
}
globalThis.clearInterval = (id) => {
  const entry = timers.get(id)
  if (entry) entry.cleared = true
  timers.delete(id)
}

async function flushMicrotasks() {
  for (let i = 0; i < 12; i += 1) await Promise.resolve()
}
async function advanceTo(target) {
  while (true) {
    let soonest = null
    for (const t of timers.values()) {
      if (t.at <= target && (!soonest || t.at < soonest.at || (t.at === soonest.at && t.id < soonest.id))) soonest = t
    }
    if (!soonest) { now = target; await flushMicrotasks(); return }
    timers.delete(soonest.id)
    now = soonest.at
    soonest.fn()
    await flushMicrotasks()
  }
}

const visListeners = new Set()
globalThis.document = {
  visibilityState: 'hidden',
  addEventListener(ev, fn) { if (ev === 'visibilitychange') visListeners.add(fn) },
  removeEventListener(ev, fn) { if (ev === 'visibilitychange') visListeners.delete(fn) },
}
const reactStub = await import('./react-stub.mjs')
const apiStub = await import('./api-stub.mjs')
const live = await import('./liveData.mjs')
reactStub.setRunEffects(true)

let auditCalls = 0
apiStub.api.audit = () => { auditCalls += 1; return Promise.resolve({ items: [{ id: 'a1' }] }) }
let routineCalls = 0
apiStub.api.routines = () => { routineCalls += 1; return Promise.resolve({ routines: [{ id: 'r1', name: 'Daily', runner: 'agent' }] }) }
let hermesRoutineCalls = 0
apiStub.api.hermesRoutines = () => { hermesRoutineCalls += 1; return Promise.resolve({ routines: [{ id: 'h1', name: 'Hourly' }] }) }
// Hermes 원본 cron 인벤토리(`GET /api/automations?source=hermes`) - Routines 주기는 이것을 부르지 않는다(D745)
let inventoryCalls = 0
apiStub.api.automations = () => { inventoryCalls += 1; return Promise.resolve({ items: [{ id: 'hermes:job-1', source: 'hermes', kind: 'routine' }] }) }
let teamCalls = 0
apiStub.api.structures = () => { teamCalls += 1; return Promise.resolve([{ id: 's1', name: 'Core' }]) }

// 1. Hidden audit tab schedules zero timers and performs zero fetches until visible
live.useLiveAudit({ kind: 'all' }, true)
await flushMicrotasks()
await advanceTo(now + 15000)
const auditCallsHidden = auditCalls
const auditTimersHidden = timers.size

globalThis.document.visibilityState = 'visible'
for (const fn of visListeners) fn()
await flushMicrotasks()
const auditCallsAfterVisible = auditCalls

// 2. Identical routines & teams responses emit zero duplicate notifications
live.useLiveAgentRoutines(true)
live.useLiveTeams(true)
await flushMicrotasks()
const beforeDup = reactStub.listeners.length
await live.refreshAgentRoutines(true)
await live.refreshTeams(true)
const dupNotifications = reactStub.listeners.length - beforeDup

while (reactStub.cleanups.length) reactStub.cleanups.pop()()
console.log(JSON.stringify({
  auditCallsHidden, auditTimersHidden, auditCallsAfterVisible, routineCalls, hermesRoutineCalls, inventoryCalls, teamCalls,
  dupNotifications,
}))
process.exit(0)
"""


def test_hidden_audit_stops_polling_and_routines_teams_dedupe_identical_snapshots(tmp_path):
    """숨은 감사 탭은 타이머를 멈추고, Routines · Teams 는 동일 응답에서 중복 알림을 내지 않는다.
    Routines 주기는 Nabla 가 쥔 정의 둘(에이전트 · 팀, 가져온 Routine)만 읽고 Hermes 원본 cron 인벤토리는 읽지 않는다(D745)."""
    out = _run(tmp_path, driver=AUDIT_HIDDEN_DRIVER)
    assert out["auditCallsHidden"] == 0
    assert out["auditTimersHidden"] == 0
    assert out["auditCallsAfterVisible"] == 1
    assert out["routineCalls"] >= 2
    assert out["hermesRoutineCalls"] >= 2
    assert out["inventoryCalls"] == 0
    assert out["teamCalls"] >= 2
    assert out["dupNotifications"] == 0


ACTIVITY_GUARD_DRIVER = r"""
let now = 100000
Date.now = () => now
const timers = new Map()
let timerId = 0
globalThis.setTimeout = (fn, ms) => { const id = ++timerId; timers.set(id, { id, fn, at: now + (ms || 0) }); return id }
globalThis.clearTimeout = (id) => timers.delete(id)
const flush = async () => { for (let i = 0; i < 40; i += 1) await Promise.resolve() }
async function advance(ms) {
  const target = now + ms
  while (true) {
    const next = [...timers.values()].filter((t) => t.at <= target).sort((a, b) => a.at - b.at || a.id - b.id)[0]
    if (!next) break
    timers.delete(next.id)
    now = next.at
    next.fn()
    await flush()
  }
  now = target
  await flush()
}
globalThis.document = { visibilityState: 'visible', addEventListener() {} }
const reactStub = await import('./react-stub.mjs')
const { api } = await import('./api-stub.mjs')
const live = await import('./liveData.mjs')
reactStub.setRunEffects(true)
const count = { runs: 0, unread: 0, approvals: 0, aborted: 0 }
api.activeRuns = () => { count.runs += 1; return Promise.resolve([]) }
api.approvals = () => { count.approvals += 1; return Promise.resolve([]) }
api.unreadReports = () => { count.unread += 1; return new Promise(() => {}) }          // 끝나지 않는 곁 읽기

live.useLiveActivity(true)
await flush()
await advance(40000)
const withHungAside = { ...count }

// 승인 읽기가 멈춘다 - 상한이 지나면 끊고 run 읽기는 이어진다
api.approvals = ({ signal } = {}) => {
  count.approvals += 1
  return new Promise((_, reject) => signal.addEventListener('abort', () => { count.aborted += 1; reject(new Error('aborted')) }))
}
const beforeHung = { ...count }
await advance(60000)
const withHungApprovals = { runs: count.runs - beforeHung.runs, aborted: count.aborted - beforeHung.aborted }

// 가려진 창을 깨워 두면(알림) run · 승인은 읽고 Inbox 는 읽지 않는다
api.approvals = () => { count.approvals += 1; return Promise.resolve([]) }
await advance(20000)
live.keepActivityAwake()
globalThis.document.visibilityState = 'hidden'
api.unreadReports = () => { count.unread += 1; return Promise.resolve({ total: 0 }) }
const beforeHidden = { ...count }
await advance(30000)
const hidden = { runs: count.runs - beforeHidden.runs, unread: count.unread - beforeHidden.unread }
console.log(JSON.stringify({ withHungAside, withHungApprovals, hidden }))
process.exit(0)
"""


def test_a_hung_read_does_not_stop_activity_and_a_hidden_window_skips_the_inbox(tmp_path):
    """곁 읽기 하나가 끝나지 않아도 run · 승인 주기는 이어지고(그 읽기는 겹쳐 떠나지 않는다), 멈춘 승인 읽기는 상한에서 끊긴다. 가려진 창은 Inbox 를 읽지 않는다."""
    out = _run(tmp_path, driver=ACTIVITY_GUARD_DRIVER)
    assert out["withHungAside"]["runs"] >= 5
    assert out["withHungAside"]["unread"] == 1
    assert out["withHungApprovals"]["runs"] >= 2
    assert out["withHungApprovals"]["aborted"] >= 2
    assert out["hidden"]["runs"] >= 8
    assert out["hidden"]["unread"] == 0


ONE_SIDE_DRIVER = ACTIVITY_GUARD_DRIVER.split("const count = ")[0] + r"""
const members = () => live.useLiveActivity(true)
const snapshot = () => ({ approvals: members().approvals.map((a) => a.id), runs: live.useLiveRuns(true).map((r) => r.run_id) })
// run 읽기가 멈춰 상한에서 끊긴다 - 성공한 승인 응답은 반영한다
api.activeRuns = ({ signal } = {}) => new Promise((_, reject) => signal.addEventListener('abort', () => reject(new Error('aborted'))))
api.approvals = () => Promise.resolve([{ id: 'p1' }])
live.useLiveActivity(true)
await flush()
await advance(16000)
const runsHung = snapshot()
// 승인 읽기만 실패한다 - run 은 새 값, 승인은 마지막 값
api.activeRuns = () => Promise.resolve([{ run_id: 'r1', nodes: {} }])
api.approvals = () => Promise.reject(new Error('down'))
await advance(20000)   // 앞서 떠난 읽기가 상한에 닿고 다음 주기가 돈다
const approvalsDown = snapshot()
// run 읽기만 실패한다 - 승인은 새 값, run 은 마지막 값
api.activeRuns = () => Promise.reject(new Error('down'))
api.approvals = () => Promise.resolve([{ id: 'p2' }])
await advance(20000)   // 앞서 떠난 읽기가 상한에 닿고 다음 주기가 돈다
const runsDown = snapshot()
console.log(JSON.stringify({ runsHung, approvalsDown, runsDown }))
process.exit(0)
"""


def test_activity_applies_runs_and_approvals_independently(tmp_path):
    """run 과 승인 읽기는 따로 반영한다 - 한쪽이 실패하거나 멈춰도 성공한 쪽은 새 값이 되고 실패한 쪽만 마지막 값을 쥔다."""
    out = _run(tmp_path, driver=ONE_SIDE_DRIVER)
    assert out["runsHung"] == {"approvals": ["p1"], "runs": []}
    assert out["approvalsDown"] == {"approvals": ["p1"], "runs": ["r1"]}
    assert out["runsDown"] == {"approvals": ["p2"], "runs": ["r1"]}


FORCED_SIDE_DRIVER = ACTIVITY_GUARD_DRIVER.split("const count = ")[0] + r"""
let unread = 0
api.activeRuns = () => Promise.resolve([])
api.approvals = () => Promise.resolve([])
api.unreadReports = () => { unread += 1; return unread === 1 ? new Promise(() => {}) : Promise.resolve({ total: 0 }) }   // 첫 읽기만 끝나지 않는다
live.useLiveActivity(true)
await flush()
await advance(12000)
const stalled = unread
await live.refreshInbox(true).catch(() => {})          // 사람이 새로 고쳤고 이번에는 답이 온다
const forced = unread
await advance(12000)
console.log(JSON.stringify({ stalled, forced, after: unread }))
process.exit(0)
"""


def test_a_forced_inbox_refresh_lets_the_activity_poll_resume_after_a_stalled_read(tmp_path):
    """첫 Inbox 읽기가 멈춘 동안 주기는 겹쳐 떠나지 않고, 강제 새로 고침이 답을 받으면 다음 주기부터 다시 읽는다."""
    out = _run(tmp_path, driver=FORCED_SIDE_DRIVER)
    assert out["stalled"] == 1 and out["forced"] == 2
    assert out["after"] >= 5


TERMINAL_DEDUPE_DRIVER = r"""
globalThis.document = { visibilityState: 'hidden', addEventListener() {} }
const reactStub = await import('./react-stub.mjs')
const live = await import('./liveData.mjs')
const { terminalLog, terminalResolvers } = await import('./api-stub.mjs')
reactStub.setRunEffects(true)

// 1. Hidden window without keep-awake: neither mount nor manual refresh calls /api/terminals
live.useLiveTerminals(true)
const hiddenRefresh = await live.refreshLiveTerminals()
const callsWhileHidden = terminalLog.length
while (reactStub.cleanups.length) reactStub.cleanups.pop()()

// 2. Visible window: both useKeepAwakeActivity and useLiveTerminals share ONE in-flight request
globalThis.document.visibilityState = 'visible'
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true)
const callsWhenBothMounted = terminalLog.length

// 3. Stale poll superseded by manual refresh cannot overwrite newer rows
const manualPromise = live.refreshLiveTerminals()
const callsAfterManual = terminalLog.length
// Resolve newer manual call first with waiting terminal (idle_for: 10), then resolve stale poll with working terminal
terminalResolvers[1]([{ id: 't1', opened_by: 'conn', alive: true, idle_for: 10 }])
await manualPromise
terminalResolvers[0]([{ id: 't1', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }])
await Promise.resolve()
await Promise.resolve()
const afterStale = live.useLiveTerminals(true)

// 4. Incrementing idle_for emits ZERO notifications even on full subscribers
const notifyBeforeIdle = reactStub.listeners.length
const third = live.refreshLiveTerminals()
terminalResolvers[2]([{ id: 't1', opened_by: 'conn', alive: true, idle_for: 25 }])
await third
const extraNotificationsOnIdleForTick = reactStub.listeners.length - notifyBeforeIdle

// 5. Agent-only subscriber emits ZERO notifications when non-agent consoles are added or resized
while (reactStub.cleanups.length) reactStub.cleanups.pop()()
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
const notifyBeforeConsole = reactStub.listeners.length
const fourth = live.refreshLiveTerminals()
terminalResolvers.at(-1)([
  { id: 't1', opened_by: 'conn', alive: true, idle_for: 40 },
  { id: 'console1', opened_by: null, alive: true, cols: 140, rows: 40, idle_for: 10 },
])
await fourth
const fifth = live.refreshLiveTerminals()
terminalResolvers.at(-1)([
  { id: 't1', opened_by: 'conn', alive: true, idle_for: 55 },
  { id: 'console1', opened_by: null, alive: true, cols: 200, rows: 50, idle_for: 25 },
])
await fifth
const agentNotificationsOnConsoleChanges = reactStub.listeners.length - notifyBeforeConsole

while (reactStub.cleanups.length) reactStub.cleanups.pop()()
console.log(JSON.stringify({
  hiddenRefresh, callsWhileHidden, callsWhenBothMounted, callsAfterManual,
  turnAfterStale: afterStale.rows[0]?.turn ?? null,
  idleAfterStale: afterStale.rows[0]?.idle_for ?? null,
  extraNotificationsOnIdleForTick,
  agentNotificationsOnConsoleChanges,
}))
process.exit(0)
"""


def test_live_terminals_dedupes_coalesces_ignores_stale_and_idle_for_ticks(tmp_path):
    """공용 터미널 저장소는 숨은 창 비호출 · 구독자 중복 제거 · 늦은 응답 차단 · `idle_for` · 비에이전트 콘솔 무시로 불필요한 리렌더를 막는다."""
    out = _run(tmp_path, driver=TERMINAL_DEDUPE_DRIVER)
    assert out["hiddenRefresh"] is None
    assert out["callsWhileHidden"] == 0
    assert out["callsWhenBothMounted"] == 1
    assert out["callsAfterManual"] == 2
    assert out["turnAfterStale"] is None
    assert out["idleAfterStale"] == 10
    assert out["extraNotificationsOnIdleForTick"] == 0
    assert out["agentNotificationsOnConsoleChanges"] == 0


HANDOFF_AND_VISIBILITY_DRIVER = r"""
let now = 100000
Date.now = () => now
let nextId = 1
const timers = new Map()
globalThis.setTimeout = (fn, ms = 0) => {
  const id = nextId++
  timers.set(id, { id, fn, at: now + Math.max(0, ms), delay: ms })
  return id
}
globalThis.clearTimeout = (id) => { timers.delete(id) }
globalThis.setInterval = (fn, ms = 0) => {
  const id = nextId++
  const step = Math.max(1, ms)
  const entry = { id, fn: null, at: now + step, delay: step, interval: true }
  entry.fn = () => {
    if (!entry.cleared) {
      entry.at = now + step
      timers.set(id, entry)
      fn()
    }
  }
  timers.set(id, entry)
  return id
}
globalThis.clearInterval = (id) => {
  const entry = timers.get(id)
  if (entry) entry.cleared = true
  timers.delete(id)
}

async function flushMicrotasks() {
  for (let i = 0; i < 12; i += 1) await Promise.resolve()
}

const visListeners = new Set()
globalThis.document = {
  visibilityState: 'hidden',
  addEventListener(ev, fn) { if (ev === 'visibilitychange') visListeners.add(fn) },
  removeEventListener(ev, fn) { if (ev === 'visibilitychange') visListeners.delete(fn) },
}
const reactStub = await import('./react-stub.mjs')
const apiStub = await import('./api-stub.mjs')
const live = await import('./liveData.mjs')
const termSessions = await import('./useTerminalSessions.mjs')
reactStub.setRunEffects(true)
function readWorking() {
  reactStub.setRunEffects(false)
  const v = live.useKeepAwakeActivity(true)
  reactStub.setRunEffects(true)
  return v
}
function readAgentIds() {
  reactStub.setRunEffects(false)
  const ids = live.useLiveTerminals(true, { agentOnly: true }).rows.map((r) => r.id)
  reactStub.setRunEffects(true)
  return ids
}

// 1. Visibility return supersedes a stalled hidden background /api/terminals request
let activeRunsList = []
apiStub.api.activeRuns = () => Promise.resolve(activeRunsList)
apiStub.api.engine.requests = () => Promise.resolve({ requests: [] })

live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
const callsBeforeVisible = apiStub.terminalLog.length // 1 (hidden keep-awake poll, still unresolved)
now += 1100
globalThis.document.visibilityState = 'visible'
for (const fn of visListeners) fn()
const callsAfterVisible = apiStub.terminalLog.length // >= 2 (fresh fetch superseding hidden slow fetch)
apiStub.terminalResolvers.at(-1)([{ id: 't-short', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }])
await flushMicrotasks()
const seenAfterVisible = readAgentIds()
// Late resolution of stalled hidden fetch #0 must not overwrite t-short
apiStub.terminalResolvers[0]([])
await flushMicrotasks()
const seenAfterStaleHidden = readAgentIds()
while (reactStub.cleanups.length) reactStub.cleanups.pop()()

// 2. Visibility return preserves an already-inflight foreground fetch instead of discarding it
now += 3000
globalThis.document.visibilityState = 'visible'
live.useLiveTerminals(true, { agentOnly: true })
const fgCallsBefore = apiStub.terminalLog.length
const fgFetchIdx = apiStub.terminalResolvers.length - 1
globalThis.document.visibilityState = 'hidden'
for (const fn of visListeners) fn()
globalThis.document.visibilityState = 'visible'
for (const fn of visListeners) fn()
const fgCallsAfterReturn = apiStub.terminalLog.length
apiStub.terminalResolvers[fgFetchIdx]([{ id: 't-fg', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }])
await flushMicrotasks()
const seenAfterFgReturn = readAgentIds()
while (reactStub.cleanups.length) reactStub.cleanups.pop()()

// 3. Atomic keep-awake across run->terminal handoff, terminal->run handoff, End terminal refresh, failed activeRuns, and stalled Inbox
globalThis.document.visibilityState = 'hidden'
const runResolvers = []
apiStub.api.activeRuns = () => new Promise((resolve, reject) => runResolvers.push({ resolve, reject }))
const kaStart = reactStub.cleanups.length
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
// Tick 1: run active, terminals idle -> working=true
runResolvers.at(-1).resolve([{ run_id: 'r1', nodes: { n1: { state: 'running', agent_id: 'a1' } } }])
apiStub.terminalResolvers.at(-1)([])
await flushMicrotasks()
const initialWorking = readWorking()

// Tick 2: run->terminal handoff where End terminal returns [] BEFORE delayed paired [working] -> act.working stays true!
now += 3000
live.refreshActivity()
const pairedTermIdx = apiStub.terminalResolvers.length - 1
runResolvers.at(-1).resolve([])
const workingBeforeTermResolves = readWorking()
// End terminal refresh returns [] FIRST (superseding UI termStore.seq)
const endRefresh = live.refreshLiveTerminals()
apiStub.terminalResolvers.at(-1)([])
await endRefresh
// Paired terminal poll resolves later with [working] -> UI keeps [] (anti-stale), keep-awake keeps true (paired rawRows)!
apiStub.terminalResolvers[pairedTermIdx]([{ id: 't-hand', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }])
await flushMicrotasks()
const workingAfterRunToTerm = readWorking()
const uiRowsAfterEndRefresh = readAgentIds()

// Tick 3: activeRuns fails during terminal->run handoff -> working stays true!
now += 3000
live.refreshActivity()
apiStub.terminalResolvers.at(-1)([])
runResolvers.at(-1).reject(new Error('net'))
await flushMicrotasks()
const workingAfterFailedRunRead = readWorking()

// Tick 4: Inbox stalls while both activeRuns and terminals return [] -> working drops immediately to false!
now += 3000
let releaseInbox = null
apiStub.api.unreadReports = () => new Promise((resolve) => { releaseInbox = () => resolve({ total: 0 }) })
live.refreshActivity()
runResolvers.at(-1).resolve([])
apiStub.terminalResolvers.at(-1)([])
await flushMicrotasks()
const workingWhileInboxStalled = readWorking()
if (releaseInbox) releaseInbox()
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
await flushMicrotasks()
while (reactStub.cleanups.length > kaStart) reactStub.cleanups.pop()()

// 4. Steady-state 20s poll with 20ms terminal + 250ms Inbox makes 1 /api/terminals call per cycle (not 2)
async function advanceTo(target) {
  while (true) {
    let soonest = null
    for (const t of timers.values()) {
      if (t.at <= target && (!soonest || t.at < soonest.at || (t.at === soonest.at && t.id < soonest.id))) soonest = t
    }
    if (!soonest) { now = target; await flushMicrotasks(); return }
    timers.delete(soonest.id)
    now = soonest.at
    soonest.fn()
    await flushMicrotasks()
  }
}
globalThis.document.visibilityState = 'visible'
apiStub.api.activeRuns = () => new Promise((r) => setTimeout(() => r([]), 20))
apiStub.api.unreadReports = () => new Promise((r) => setTimeout(() => r({ total: 0 }), 250))
apiStub.api.terminals = () => new Promise((r) => {
  apiStub.terminalLog.push('steady')
  setTimeout(() => r([]), 20)
})
now += 4000
const steadyStartCalls = apiStub.terminalLog.length
const steadyCleanups = reactStub.cleanups.length
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
await advanceTo(now + 20000)
const steadyCallsIn20s = apiStub.terminalLog.length - steadyStartCalls
while (reactStub.cleanups.length > steadyCleanups) reactStub.cleanups.pop()()
await advanceTo(now + 500)

// 5. Return to visible with keep-awake OFF refreshes immediately even when cache is < 3s old
globalThis.document.visibilityState = 'visible'
const retCleanups = reactStub.cleanups.length
let retTermVal = []
apiStub.api.terminals = () => { apiStub.terminalLog.push('ret'); return Promise.resolve(retTermVal) }
now += 4000
live.useLiveTerminals(true, { agentOnly: true })
await flushMicrotasks()
const retBeforeHide = apiStub.terminalLog.length
globalThis.document.visibilityState = 'hidden'
for (const fn of visListeners) fn()
now += 1000
retTermVal = [{ id: 't-ret', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]
globalThis.document.visibilityState = 'visible'
for (const fn of visListeners) fn()
await flushMicrotasks()
const retAfterShow = apiStub.terminalLog.length
const seenOnImmediateReturn = readAgentIds()
while (reactStub.cleanups.length > retCleanups) reactStub.cleanups.pop()()

// 6. Slow 2900ms Inbox does NOT stretch terminal polling past ~3s; hung terminal request is replaced after 3s
globalThis.document.visibilityState = 'visible'
const slowCleanups = reactStub.cleanups.length
apiStub.api.activeRuns = () => new Promise((r) => setTimeout(() => r([]), 20))
apiStub.api.unreadReports = () => new Promise((r) => setTimeout(() => r({ total: 0 }), 2900))
let slowTermCount = 0
let releaseSlowHang = null
apiStub.api.terminals = () => {
  slowTermCount += 1
  if (slowTermCount === 2) return new Promise((r) => { releaseSlowHang = r }) // hang 2nd request past 3s watchdog
  return new Promise((r) => setTimeout(() => r(slowTermCount >= 3 ? [{ id: 't-recovered', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }] : []), 20))
}
now += 4000
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
await advanceTo(now + 7000)
const recoveredIdsAfterHungAndSlowInbox = readAgentIds()
while (reactStub.cleanups.length > slowCleanups) reactStub.cleanups.pop()()
if (releaseSlowHang) releaseSlowHang([])
await advanceTo(now + 4000)

// 7. Hung request started by terminal watchdog itself (keep-awake OFF) is still replaced after 3s
globalThis.document.visibilityState = 'visible'
const selfHangCleanups = reactStub.cleanups.length
let selfHangCount = 0
let releaseSelfHang = null
apiStub.api.terminals = () => {
  selfHangCount += 1
  if (selfHangCount === 2) return new Promise((r) => { releaseSelfHang = r }) // watchdog's own 2nd fetch hangs past 3s
  return new Promise((r) => setTimeout(() => r(selfHangCount >= 3 ? [{ id: 't-self-recovered', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }] : []), 20))
}
now += 4000
live.useLiveTerminals(true, { agentOnly: true })
await advanceTo(now + 7000)
const recoveredIdsWhenWatchdogSelfHangs = readAgentIds()
while (reactStub.cleanups.length > selfHangCleanups) reactStub.cleanups.pop()()
if (releaseSelfHang) releaseSelfHang([])
await flushMicrotasks()

// 8. Handoff 50ms after foreground watchdog starts + visibility return keeps working=true
globalThis.document.visibilityState = 'visible'
const h50Cleanups = reactStub.cleanups.length
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
let h50RunPhase = 0
apiStub.api.activeRuns = () => Promise.resolve(
  h50RunPhase === 0 ? [{ run_id: 'r-h50', nodes: { n1: { state: 'running', agent_id: 'a1' } } }] : []
)
let h50TermCall = 0
let resolveH50Watchdog = null
apiStub.api.terminals = () => {
  h50TermCall += 1
  if (h50TermCall === 1) return Promise.resolve([])
  if (h50TermCall === 2) return new Promise((r) => { resolveH50Watchdog = r })
  return Promise.resolve([{ id: 't-h50', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }])
}
now += 4000
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
await flushMicrotasks()
// Foreground terminal fetch #2 starts while run is still active (act.inflight is false)
const h50Watchdog = live.refreshLiveTerminals()
// 50ms later: run finishes and hands off to a working terminal, and window returns to visible
now += 50
h50RunPhase = 1
globalThis.document.visibilityState = 'visible'
for (const fn of visListeners) fn()
await flushMicrotasks()
if (resolveH50Watchdog) resolveH50Watchdog([])
await h50Watchdog
await flushMicrotasks()
const workingAfter50msHandoffReturn = readWorking()
while (reactStub.cleanups.length > h50Cleanups) reactStub.cleanups.pop()()

// 9. Slow 3.2s normal /api/terminals responses are NOT starved by 3s watchdog retry; manual refresh still blocks stale responses
globalThis.document.visibilityState = 'visible'
const slow32Cleanups = reactStub.cleanups.length
let slow32Seq = 0
apiStub.api.terminals = () => {
  const id = `t-slow-${++slow32Seq}`
  return new Promise((r) => setTimeout(() => r([{ id, opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]), 3200))
}
now += 4000
live.useLiveTerminals(true, { agentOnly: true })
await advanceTo(now + 4000)
const seenAfter3200ms = readAgentIds()
while (reactStub.cleanups.length > slow32Cleanups) reactStub.cleanups.pop()()
await advanceTo(now + 4000)

// 10. Same-millisecond (0ms elapsed) handoff after foreground watchdog starts keeps working=true
globalThis.document.visibilityState = 'visible'
const h0Cleanups = reactStub.cleanups.length
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
let h0RunPhase = 0
apiStub.api.activeRuns = () => Promise.resolve(
  h0RunPhase === 0 ? [{ run_id: 'r-h0', nodes: { n1: { state: 'running', agent_id: 'a1' } } }] : []
)
let h0TermCall = 0
let resolveH0Watchdog = null
apiStub.api.terminals = () => {
  h0TermCall += 1
  if (h0TermCall === 1) return Promise.resolve([])
  if (h0TermCall === 2) return new Promise((r) => { resolveH0Watchdog = r })
  return Promise.resolve([{ id: 't-h0', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }])
}
now += 4000
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
await flushMicrotasks()
const h0Watchdog = live.refreshLiveTerminals()
// Exact SAME Date.now() millisecond (0ms elapsed): run ends, terminal starts working, visibility returns
h0RunPhase = 1
globalThis.document.visibilityState = 'visible'
for (const fn of visListeners) fn()
await flushMicrotasks()
if (resolveH0Watchdog) resolveH0Watchdog([])
await h0Watchdog
await flushMicrotasks()
const workingAfterSameMsHandoff = readWorking()
while (reactStub.cleanups.length > h0Cleanups) reactStub.cleanups.pop()()

// 11. Hung initial /api/terminals started by tickActivity() recovers BOTH terminal list AND tickActivity() (runs polled again, working=true < 10s)
globalThis.document.visibilityState = 'visible'
const actHangCleanups = reactStub.cleanups.length
let actHangRunCalls = 0
apiStub.api.activeRuns = () => { actHangRunCalls += 1; return Promise.resolve([]) }
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
let actHangTermCalls = 0
apiStub.api.terminals = () => {
  actHangTermCalls += 1
  if (actHangTermCalls === 1) return new Promise(() => {}) // hang 1st request started by tickActivity() forever
  return new Promise((r) => setTimeout(() => r([{ id: 't-act-rec', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]), 20))
}
now += 4000
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
await advanceTo(now + 9500)
const recoveredWorkingAfterActHang = readWorking()
const recoveredUiAfterActHang = readAgentIds()
while (reactStub.cleanups.length > actHangCleanups) reactStub.cleanups.pop()()

// 12. 6-socket HTTP/1.1 pool: 15s /api/terminals hang aborts stalled fetches, never starves /api/approvals, and recovers after 16s
globalThis.document.visibilityState = 'visible'
const poolCleanups = reactStub.cleanups.length
now += 4000
const poolT0 = now
let activeSockets = 0
let peakSockets = 0
let peakTermSockets = 0
let activeTermSockets = 0
let queuedSocketRequests = 0
let approvalsCompletedDuringHang = 0
let approvalsCompletedAfterRecovery = 0
const socketWaiters = []
function withSocket(isTerm, signal, work) {
  return new Promise((resolve, reject) => {
    const start = () => {
      if (signal?.aborted) { reject(Object.assign(new Error('Aborted'), { name: 'AbortError' })); return }
      activeSockets += 1
      if (activeSockets > peakSockets) peakSockets = activeSockets
      if (isTerm) {
        activeTermSockets += 1
        if (activeTermSockets > peakTermSockets) peakTermSockets = activeTermSockets
      }
      let settled = false
      const release = () => {
        if (settled) return
        settled = true
        activeSockets -= 1
        if (isTerm) activeTermSockets -= 1
        while (activeSockets < 6 && socketWaiters.length) socketWaiters.shift()()
      }
      const onAbort = () => { release(); reject(Object.assign(new Error('Aborted'), { name: 'AbortError' })) }
      if (signal) signal.addEventListener('abort', onAbort, { once: true })
      work((val) => {
        if (signal) signal.removeEventListener('abort', onAbort)
        if (!settled) { release(); resolve(val) }
      })
    }
    if (activeSockets < 6) start()
    else { queuedSocketRequests += 1; socketWaiters.push(start) }
  })
}
apiStub.api.activeRuns = () => withSocket(false, null, (done) => setTimeout(() => done([]), 20))
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
apiStub.api.approvals = () => withSocket(false, null, (done) => setTimeout(() => {
  if (now - poolT0 < 16000) approvalsCompletedDuringHang += 1
  else approvalsCompletedAfterRecovery += 1
  done([])
}, 20))
apiStub.api.terminals = (opts) => withSocket(true, opts?.signal, (done) => {
  if (now - poolT0 < 16000) return // hang until aborted
  setTimeout(() => done([{ id: 't-pool-rec', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]), 20)
})
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
termSessions.useTerminalSessions({ enabled: true, poll: true })
await advanceTo(poolT0 + 22000)
const recoveredWorkingAfter15sHang = readWorking()
const recoveredUiAfter15sHang = readAgentIds()
while (reactStub.cleanups.length > poolCleanups) reactStub.cleanups.pop()()
await advanceTo(now + 1000)

// 13. 600ms Inbox + 20ms terminal over 20s stays deduplicated (<= 7 calls, ~50% fewer than origin/dev's 13)
globalThis.document.visibilityState = 'visible'
const i600Cleanups = reactStub.cleanups.length
let callsWith600msInbox = 0
apiStub.api.activeRuns = () => new Promise((r) => setTimeout(() => r([]), 20))
apiStub.api.approvals = () => new Promise((r) => setTimeout(() => r([]), 20))
apiStub.api.unreadReports = () => new Promise((r) => setTimeout(() => r({ total: 0 }), 600))
apiStub.api.terminals = () => {
  callsWith600msInbox += 1
  return new Promise((r) => setTimeout(() => r([]), 20))
}
now += 4000
live.useKeepAwakeActivity(true)
live.useLiveTerminals(true, { agentOnly: true })
await advanceTo(now + 20000)
while (reactStub.cleanups.length > i600Cleanups) reactStub.cleanups.pop()()
await advanceTo(now + 1000)

// 14. Mounting useLiveTerminals FIRST then useKeepAwakeActivity in same ms with 3.2s responses still loads at 3.2s (no abort loop)
globalThis.document.visibilityState = 'visible'
const simCleanups = reactStub.cleanups.length
let simSeq = 0
apiStub.api.activeRuns = () => Promise.resolve([])
apiStub.api.approvals = () => Promise.resolve([])
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
  const id = `t-sim-${++simSeq}`
  const timer = setTimeout(() => resolve([{ id, opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]), 3200)
  opts?.signal?.addEventListener('abort', () => {
    clearTimeout(timer)
    reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }))
  }, { once: true })
})
now += 4000
live.useLiveTerminals(true, { agentOnly: true })
live.useKeepAwakeActivity(true)
await advanceTo(now + 3500)
const seenAfterSim3200ms = readAgentIds()
const workingAfterSim3200ms = readWorking()
while (reactStub.cleanups.length > simCleanups) reactStub.cleanups.pop()()
await advanceTo(now + 1000)

// 15. Unmounting last useLiveTerminals and immediately remounting in same tick fetches immediately (20ms, not 3020ms)
globalThis.document.visibilityState = 'visible'
const remountCleanups = reactStub.cleanups.length
let remountCalls = 0
apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
  remountCalls += 1
  if (remountCalls === 1) {
    opts?.signal?.addEventListener('abort', () => reject(Object.assign(new Error('Aborted'), { name: 'AbortError' })), { once: true })
    return
  }
  setTimeout(() => resolve([{ id: 't-remount', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]), 20)
})
now += 4000
live.useLiveTerminals(true, { agentOnly: true })
// Immediately unmount last subscriber (aborting call #1) and remount in the exact same tick
while (reactStub.cleanups.length > remountCleanups) reactStub.cleanups.pop()()
live.useLiveTerminals(true, { agentOnly: true })
await advanceTo(now + 100)
const seenAfterImmediateRemount = readAgentIds()
while (reactStub.cleanups.length > remountCleanups) reactStub.cleanups.pop()()
await advanceTo(now + 100)

// 16. Two useTerminalSessions subscribers (A poll:true, B poll:false): explicit refetch() on A delivers replacement response to BOTH A and B in 40ms (<= 1 socket)
let sessSockets = 0
let peakSessSockets = 0
let sessCalls = 0
let sessReconnectedIds = []
let sessOneShotIds = []
apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
  sessCalls += 1
  const callNum = sessCalls
  sessSockets += 1
  if (sessSockets > peakSessSockets) peakSessSockets = sessSockets
  let done = false
  const finish = () => { if (!done) { done = true; sessSockets -= 1 } }
  const timer = setTimeout(() => {
    finish()
    resolve(callNum === 1 ? [] : [{ id: 't-reconn', opened_by: 'conn', alive: true }])
  }, callNum === 1 ? 500 : 40)
  opts?.signal?.addEventListener('abort', () => {
    clearTimeout(timer)
    finish()
    reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }))
  }, { once: true })
})
const subA = { state: [null, null, 0], ref: { current: 0 }, cleanup: null, poll: true }
const subB = { state: [null, null, 0], ref: { current: 0 }, cleanup: null, poll: false }
function renderSess(slot, isInitial) {
  let sIdx = 0
  reactStub.setStateHook((init) => {
    const idx = sIdx++
    if (isInitial) slot.state[idx] = typeof init === 'function' ? init() : init
    return [slot.state[idx], (v) => {
      slot.state[idx] = typeof v === 'function' ? v(slot.state[idx]) : v
      if (idx === 0 && slot === subA) sessReconnectedIds = (slot.state[0] || []).map((t) => t.id)
      if (idx === 0 && slot === subB) sessOneShotIds = (slot.state[0] || []).map((t) => t.id)
      if (idx === 2) {
        if (slot.cleanup) { slot.cleanup(); slot.cleanup = null }
        renderSess(slot, false)
      }
    }]
  })
  reactStub.setRefHook((init) => slot.ref)
  const before = reactStub.cleanups.length
  const ret = termSessions.useTerminalSessions({ enabled: true, poll: slot.poll })
  if (reactStub.cleanups.length > before) slot.cleanup = reactStub.cleanups.pop()
  return ret
}
const hA = renderSess(subA, true)
renderSess(subB, true)
// Trigger explicit Reconnect (refetch) on subscriber A while call #1 (500ms) is still in flight
hA.refetch()
await advanceTo(now + 60)
if (subA.cleanup) subA.cleanup()
if (subB.cleanup) subB.cleanup()
reactStub.setStateHook(null)
reactStub.setRefHook(null)

// 17a. One-shot poll:false subscriber alone completes a slow 5.2s response without 5s abort
let soloOneShotIds = []
apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => resolve([{ id: 't-solo-52', opened_by: 'conn', alive: true }]), 5200)
  opts?.signal?.addEventListener('abort', () => {
    clearTimeout(timer)
    reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }))
  }, { once: true })
})
const soloB = { state: [null, null, 0], ref: { current: 0 }, cleanup: null, poll: false }
function renderCustomSess(slot, isInitial, onList) {
  let sIdx = 0
  reactStub.setStateHook((init) => {
    const idx = sIdx++
    if (isInitial) slot.state[idx] = typeof init === 'function' ? init() : init
    return [slot.state[idx], (v) => {
      slot.state[idx] = typeof v === 'function' ? v(slot.state[idx]) : v
      if (idx === 0) onList((slot.state[0] || []).map((t) => t.id))
    }]
  })
  reactStub.setRefHook(() => slot.ref)
  const before = reactStub.cleanups.length
  const ret = termSessions.useTerminalSessions({ enabled: true, poll: slot.poll })
  if (reactStub.cleanups.length > before) slot.cleanup = reactStub.cleanups.pop()
  return ret
}
renderCustomSess(soloB, true, (ids) => { soloOneShotIds = ids })
await advanceTo(now + 5500)
if (soloB.cleanup) soloB.cleanup()

// 17b. Shared poll:true A + poll:false B: after 6s socket abort, A's retry delivers session to BOTH A and B; slow 5.2s shared response also succeeds on first try; long hang attaches <= 1 callback per subscriber
let shared52A = []
let shared52B = []
apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => resolve([{ id: 't-shared-52', opened_by: 'conn', alive: true }]), 5200)
  opts?.signal?.addEventListener('abort', () => {
    clearTimeout(timer)
    reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }))
  }, { once: true })
})
const s52A = { state: [null, null, 0], ref: { current: 0 }, cleanup: null, poll: true }
const s52B = { state: [null, null, 0], ref: { current: 0 }, cleanup: null, poll: false }
renderCustomSess(s52A, true, (ids) => { shared52A = ids })
renderCustomSess(s52B, true, (ids) => { shared52B = ids })
await advanceTo(now + 5500)
if (s52A.cleanup) s52A.cleanup()
if (s52B.cleanup) s52B.cleanup()

let sharedTimeoutCall = 0
let sharedAfterTimeoutA = []
let sharedAfterTimeoutB = []
let setTerminalCallsOnLongHang = 0
apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
  sharedTimeoutCall += 1
  if (sharedTimeoutCall <= 2) {
    opts?.signal?.addEventListener('abort', () => reject(Object.assign(new Error('Aborted'), { name: 'AbortError' })), { once: true })
    return
  }
  setTimeout(() => resolve([{ id: 't-after-5s', opened_by: 'conn', alive: true }]), 40)
})
const toA = { state: [null, null, 0], ref: { current: 0 }, cleanup: null, poll: true }
const toB = { state: [null, null, 0], ref: { current: 0 }, cleanup: null, poll: false }
renderCustomSess(toA, true, (ids) => { sharedAfterTimeoutA = ids; setTerminalCallsOnLongHang += 1 })
renderCustomSess(toB, true, (ids) => { sharedAfterTimeoutB = ids })
await advanceTo(now + 18500)
if (toA.cleanup) toA.cleanup()
if (toB.cleanup) toB.cleanup()
reactStub.setStateHook(null)
reactStub.setRefHook(null)

// 18. Slow 5.2s normal /api/terminals responses load sidebar AND enable keep-awake at 5.2s without 5s abort
globalThis.document.visibilityState = 'visible'
const slow52Cleanups = reactStub.cleanups.length
apiStub.api.activeRuns = () => Promise.resolve([])
apiStub.api.approvals = () => Promise.resolve([])
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => resolve([{ id: 't-live-52', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]), 5200)
  opts?.signal?.addEventListener('abort', () => {
    clearTimeout(timer)
    reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }))
  }, { once: true })
})
now += 4000
live.useLiveTerminals(true, { agentOnly: true })
live.useKeepAwakeActivity(true)
await advanceTo(now + 5500)
const sidebarIdsAfter5200ms = readAgentIds()
const workingAfter5200ms = readWorking()
while (reactStub.cleanups.length > slow52Cleanups) reactStub.cleanups.pop()()
await advanceTo(now + 1000)

// 19. Slow 6.2s normal /api/terminals responses recover BOTH sidebar and keep-awake via backoff in BOTH mount orders
function runSlow62Scenario(sidebarFirst) {
  globalThis.document.visibilityState = 'visible'
  const c0 = reactStub.cleanups.length
  apiStub.api.activeRuns = () => Promise.resolve([])
  apiStub.api.approvals = () => Promise.resolve([])
  apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
  apiStub.api.terminals = (opts) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => resolve([{ id: sidebarFirst ? 't-62-sb' : 't-62-ka', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }]), 6200)
    opts?.signal?.addEventListener('abort', () => {
      clearTimeout(timer)
      reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }))
    }, { once: true })
  })
  now += 4000
  if (sidebarFirst) {
    live.useLiveTerminals(true, { agentOnly: true })
    live.useKeepAwakeActivity(true)
  } else {
    live.useKeepAwakeActivity(true)
    live.useLiveTerminals(true, { agentOnly: true })
  }
  return c0
}
const c62Sb = runSlow62Scenario(true)
await advanceTo(now + 18000)
const sidebarIds62SbFirst = readAgentIds()
const working62SbFirst = readWorking()
while (reactStub.cleanups.length > c62Sb) reactStub.cleanups.pop()()
await advanceTo(now + 1000)

const c62Ka = runSlow62Scenario(false)
await advanceTo(now + 18000)
const sidebarIds62KaFirst = readAgentIds()
const working62KaFirst = readWorking()
while (reactStub.cleanups.length > c62Ka) reactStub.cleanups.pop()()
await advanceTo(now + 1000)

// 20. Toggling keep-awake OFF then back ON discards any pre-disable slow keep-awake terminal response so it cannot re-enable working
globalThis.document.visibilityState = 'visible'
const togCleanups = reactStub.cleanups.length
apiStub.api.activeRuns = () => Promise.resolve([])
apiStub.api.approvals = () => Promise.resolve([])
apiStub.api.unreadReports = () => Promise.resolve({ total: 0 })
let togCall = 0
let kaReenabled = false
let resolveStalePreDisable = null
let resolvePostEnable = null
apiStub.api.terminals = () => {
  togCall += 1
  if (togCall === 2) return new Promise((r) => { resolveStalePreDisable = r }) // keep-awake pre-disable fetch (times out at 3s)
  if (kaReenabled && !resolvePostEnable) return new Promise((r) => { resolvePostEnable = r }) // post-reenable keep-awake fetch (still pending when pre-disable fetch resolves)
  return Promise.resolve([]) // sidebar initial fetch (#1) and pre-disable sidebar watchdog (#3) settle immediately
}
now += 4000
live.useLiveTerminals(true, { agentOnly: true })
const kaBeforeToggle = reactStub.cleanups.length
live.useKeepAwakeActivity(true)
await advanceTo(now + 3100) // keep-awake call #2 timed out at 3s while still pending
// Turn keep-awake OFF while sidebar stays mounted, then turn keep-awake back ON
while (reactStub.cleanups.length > kaBeforeToggle) reactStub.cleanups.pop()()
kaReenabled = true
live.useKeepAwakeActivity(true)
await flushMicrotasks()
if (!resolveStalePreDisable || !resolvePostEnable) {
  throw new Error(`Scenario 20 setup mismatch: togCall=${togCall}, stale=${Boolean(resolveStalePreDisable)}, post=${Boolean(resolvePostEnable)}`)
}
// Now the stale pre-disable keep-awake fetch #2 resolves with [working] BEFORE post-reenable fetch resolves -> must NOT enable working!
resolveStalePreDisable([{ id: 't-stale-toggle', opened_by: 'conn', alive: true, turn: 'working', idle_for: 0 }])
await flushMicrotasks()
const workingAfterStalePreDisable = readWorking()
resolvePostEnable([])
await flushMicrotasks()
while (reactStub.cleanups.length > togCleanups) reactStub.cleanups.pop()()

console.log(JSON.stringify({
  callsBeforeVisible, callsAfterVisible, seenAfterVisible, seenAfterStaleHidden,
  fgCallsBefore, fgCallsAfterReturn, seenAfterFgReturn,
  initialWorking, workingBeforeTermResolves, workingAfterRunToTerm, uiRowsAfterEndRefresh,
  workingAfterFailedRunRead, workingWhileInboxStalled, steadyCallsIn20s,
  retBeforeHide, retAfterShow, seenOnImmediateReturn, recoveredIdsAfterHungAndSlowInbox,
  recoveredIdsWhenWatchdogSelfHangs, workingAfter50msHandoffReturn,
  seenAfter3200ms, workingAfterSameMsHandoff, actHangRunCalls, recoveredWorkingAfterActHang, recoveredUiAfterActHang,
  peakSockets, peakTermSockets, queuedSocketRequests, approvalsCompletedDuringHang, approvalsCompletedAfterRecovery,
  recoveredWorkingAfter15sHang, recoveredUiAfter15sHang, callsWith600msInbox,
  seenAfterSim3200ms, workingAfterSim3200ms, seenAfterImmediateRemount,
  sessReconnectedIds, sessOneShotIds, peakSessSockets,
  soloOneShotIds, shared52A, shared52B, sharedAfterTimeoutA, sharedAfterTimeoutB, setTerminalCallsOnLongHang,
  sidebarIdsAfter5200ms, workingAfter5200ms,
  sidebarIds62SbFirst, working62SbFirst, sidebarIds62KaFirst, working62KaFirst,
  workingAfterStalePreDisable,
}))
process.exit(0)
"""


def test_visibility_return_supersedes_slow_hidden_poll_and_handoff_keeps_awake(tmp_path):
    """화면 복귀 시 숨은 창 지연 요청만 교체(포그라운드 유지)하고, 원자적 절전 방지 판정과 중복 폴링 제거를 검증한다."""
    (tmp_path / "liveData.mjs").write_text(_rewrite_live_data(), encoding="utf-8")
    sess_source = (REPO_ROOT / "frontend" / "src" / "components" / "console" / "useTerminalSessions.js").read_text(encoding="utf-8")
    sess_source = (
        sess_source
        .replace("from 'react'", "from './react-stub.mjs'")
        .replace("from '../../api.js'", "from './api-stub.mjs'")
        .replace("from '../../lib/terminalMatch.js'", "from './terminalMatch-stub.mjs'")
        .replace("from '../../lib/visiblePoll.js'", "from './visiblePoll.mjs'")
    )
    (tmp_path / "useTerminalSessions.mjs").write_text(sess_source, encoding="utf-8")
    (tmp_path / "visiblePoll.mjs").write_text((REPO_ROOT / "frontend" / "src" / "lib" / "visiblePoll.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "terminalMatch-stub.mjs").write_text("export const matchNodeTerminalSession = () => null\n", encoding="utf-8")
    for name, text in STUBS.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / "keepAwakeActivity-stub.mjs").write_text(
        "export const hasWorkingSessions = (members, rows) => Boolean(members?.anyLive || (rows || []).some((t) => t?.turn === 'working'))\n",
        encoding="utf-8",
    )
    (tmp_path / "drive.mjs").write_text(HANDOFF_AND_VISIBILITY_DRIVER, encoding="utf-8")
    proc = subprocess.run([_node(), "drive.mjs"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["callsBeforeVisible"] == 1
    assert out["callsAfterVisible"] >= 2
    assert out["seenAfterVisible"] == ["t-short"]
    assert out["seenAfterStaleHidden"] == ["t-short"]
    assert out["fgCallsAfterReturn"] == out["fgCallsBefore"]
    assert out["seenAfterFgReturn"] == ["t-fg"]
    assert out["initialWorking"] is True
    assert out["workingBeforeTermResolves"] is True
    assert out["workingAfterRunToTerm"] is True
    assert out["uiRowsAfterEndRefresh"] == []
    assert out["workingAfterFailedRunRead"] is True
    assert out["workingWhileInboxStalled"] is False
    assert out["steadyCallsIn20s"] <= 8
    assert out["retAfterShow"] == out["retBeforeHide"] + 1
    assert out["seenOnImmediateReturn"] == ["t-ret"]
    assert out["recoveredIdsAfterHungAndSlowInbox"] == ["t-recovered"]
    assert out["recoveredIdsWhenWatchdogSelfHangs"] == ["t-self-recovered"]
    assert out["workingAfter50msHandoffReturn"] is True
    assert out["seenAfter3200ms"] == ["t-slow-1"]
    assert out["workingAfterSameMsHandoff"] is True
    assert out["actHangRunCalls"] >= 2
    assert out["recoveredWorkingAfterActHang"] is True
    assert out["recoveredUiAfterActHang"] == ["t-act-rec"]
    assert out["peakTermSockets"] <= 4
    assert out["peakSockets"] <= 6
    assert out["queuedSocketRequests"] == 0
    assert out["approvalsCompletedDuringHang"] >= 2
    assert out["approvalsCompletedAfterRecovery"] >= 1
    assert out["recoveredWorkingAfter15sHang"] is True
    assert out["recoveredUiAfter15sHang"] == ["t-pool-rec"]
    assert out["callsWith600msInbox"] <= 7
    assert out["seenAfterSim3200ms"] == ["t-sim-1"]
    assert out["workingAfterSim3200ms"] is True
    assert out["seenAfterImmediateRemount"] == ["t-remount"]
    assert out["sessReconnectedIds"] == ["t-reconn"]
    assert out["sessOneShotIds"] == ["t-reconn"]
    assert out["peakSessSockets"] <= 1
    assert out["soloOneShotIds"] == ["t-solo-52"]
    assert out["shared52A"] == ["t-shared-52"]
    assert out["shared52B"] == ["t-shared-52"]
    assert out["sharedAfterTimeoutA"] == ["t-after-5s"]
    assert out["sharedAfterTimeoutB"] == ["t-after-5s"]
    assert out["setTerminalCallsOnLongHang"] == 1
    assert out["sidebarIdsAfter5200ms"] == ["t-live-52"]
    assert out["workingAfter5200ms"] is True
    assert out["sidebarIds62SbFirst"] == ["t-62-sb"]
    assert out["working62SbFirst"] is True
    assert out["sidebarIds62KaFirst"] == ["t-62-ka"]
    assert out["working62KaFirst"] is True
    assert out["workingAfterStalePreDisable"] is False
