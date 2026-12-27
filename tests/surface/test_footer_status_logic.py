"""레일 아래 묶음(RailFooter)의 순수 판정 - `frontend/src/lib/railStatus.js` 와 사용량 창의 `usageAgents.js` 를 node 로 불러 잰다(app-frame AF2).

화면(`SidebarNeedsYou` · `SidebarUsage` · `UpdateBanner` · `AccountMenu`)은 보이는 때 · 수 · 글 · 호 길이를 전부 이 모듈들에서 받는다. 눈으로는 안 보이는 경계를 표로 잠근다:

  · `ringArc` - 사용률 고리와 업데이트 진행 고리가 나눠 쓰는 호 길이(0 은 호 없음 · 1% 도 눈금 · 99% 는 닫히지 않음 · 100 은 닫힌 원).
  · `usageRing` / `usageLabel` / `usageTip` / `usageNote` - 레일 고리(계정 전부의 평균 - 빨강은 모든 계정이 위험일 때만, D576)의 숫자와 색 단계, 트리거 이름,
    툴팁 둘째 줄, 이름에 없는 상태 글(리셋 뒤 모르는 계정은 `Unknown, last read 6m ago`).
  · `accountRing` / `accountTip` / `accountStrip` - 펼친 계정 줄의 칸 하나의 고리 · 글과 칸의 차례(사용량이 바뀌어도 움직이지 않는다). 칸은 구독 계정마다
    하나이고(`usageBar.subscriptionRows`) 함께 쓰는 에이전트가 둘 이상이면 칸의 글이 `Shared by …` 로 그 이름을 말한다.
  · `agentUse` / `agentLimit` / `agentRows`(usageAgents.js) - 사용량 창의 Agents 칸: 고른 기간에 Chat 과 실행으로 쓴 만큼,
    지금 시각으로 다시 잰 한도(리셋된 창은 걷고, 전부 리셋됐으면 `--`, 묵음은 읽은 뒤 지난 시간까지 더한 나이로) · 순서.
  · `needsYou` - 옛 `SidebarNeedsYou` 안의 셈(게이트 행 · 승인 행 · 수)을 그대로 옮긴 것.
  · `updateGlyph` / `updateStatusText` / `menuStatus` / `liveText`.
  · `accountShown`(features/profile/profile.js) - 묶음 끝의 계정 얼굴을 세우는가(D710 - 계정 신원이 있을 때만, 아무도 로그인하지 않았으면 얼굴 원이 없다).

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = (REPO_ROOT / "frontend" / "src" / "lib").as_posix()

USAGE_C = 2 * math.pi * 11
UPDATE_C = 2 * math.pi * 9

PRELUDE = f"""
import {{ pathToFileURL }} from 'node:url'
const lib = (name) => import(pathToFileURL({json.dumps(LIB)} + '/' + name).href)
const rail = await lib('railStatus.js')
const usage = await lib('usageBar.js')
const agents = await lib('usageAgents.js')
const update = await lib('updateStatus.js')
const NOW = Date.parse('2026-10-24T00:00:00Z')
const at = (ms) => new Date(NOW + ms).toISOString()
const MIN = 60000
const DAY = 24 * 60 * MIN
const win = (label, percent, resetsInMs, extra = {{}}) => ({{ id: label.toLowerCase().replace(/\\W+/g, '_'), label, percent, resets_at: at(resetsInMs), ...extra }})
const snapshot = (providers) => ({{ providers, agents: Object.keys(providers).map((id) => ({{ provider_id: id }})) }})
const rowsOf = (providers) => usage.accountRows(snapshot(providers), {{ now: NOW }})
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


def _run(tmp_path, body: str):
    """PRELUDE 뒤에 `body` 를 돌리고 마지막에 `out(값)` 으로 낸 JSON 을 돌려준다."""
    script = tmp_path / "case.mjs"
    script.write_text(PRELUDE + "const out = (v) => process.stdout.write(JSON.stringify(v))\n" + body, encoding="utf-8")
    proc = subprocess.run([_node(), str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


# ── ringArc ──────────────────────────────────────────────────────────────────

def test_ring_arc_has_no_arc_at_zero_and_a_closed_circle_at_a_hundred(tmp_path):
    """0 은 호를 안 그리고(트랙만) 100 은 대시 없는 닫힌 원이다. 숫자가 아닌 값은 0 으로 읽는다."""
    out = _run(tmp_path, f"""
const c = {USAGE_C}
out([0, -5, null, undefined, NaN, Infinity, 100, 150].map((v) => rail.ringArc(v, c)))
""")
    assert [o["kind"] for o in out] == ["none"] * 6 + ["full", "full"]          # 유한하지 않은 값(NaN · Infinity)도 숫자가 아니라 0 이다
    assert out[0]["length"] == 0
    assert out[6]["length"] == pytest.approx(USAGE_C) and out[7]["length"] == pytest.approx(USAGE_C)


def test_ring_arc_clamps_to_a_visible_tick_and_never_closes_before_a_hundred(tmp_path):
    """1% 도 2 단위 눈금으로 보이고 99% 는 2 단위 틈이 남는다 - 사이는 비례한다. 업데이트 고리는 같은 함수에 여백 2.4 와 원둘레 56.5 를 준다."""
    out = _run(tmp_path, f"""
const c = {USAGE_C}
const u = {UPDATE_C}
out({{
  usage: [1, 3, 34, 50, 71, 97, 99].map((v) => rail.ringArc(v, c)),
  update: [0, 1, 42, 99, 100].map((v) => rail.ringArc(v, u, rail.UPDATE_RING_GAP)),
}})
""")
    usage = out["usage"]
    assert all(o["kind"] == "arc" for o in usage)
    assert usage[0]["length"] == pytest.approx(2)                                   # 1% -> 0.69 가 아니라 눈금 2
    assert usage[1]["length"] == pytest.approx(2.0734, abs=1e-3)                    # 3% -> 2.07 (이미 눈금보다 길다)
    assert usage[2]["length"] == pytest.approx(0.34 * USAGE_C)
    assert usage[3]["length"] == pytest.approx(0.5 * USAGE_C)
    assert usage[4]["length"] == pytest.approx(0.71 * USAGE_C)
    assert usage[5]["length"] == pytest.approx(0.97 * USAGE_C)
    assert usage[6]["length"] == pytest.approx(USAGE_C - 2)                         # 99% -> 닫히지 않는다
    update = out["update"]
    assert [o["kind"] for o in update] == ["none", "arc", "arc", "arc", "full"]
    assert update[1]["length"] == pytest.approx(2.4)
    assert update[2]["length"] == pytest.approx(0.42 * UPDATE_C)
    assert update[3]["length"] == pytest.approx(UPDATE_C - 2.4)
    assert update[4]["length"] == pytest.approx(UPDATE_C)


def test_ring_constants_and_dash_text(tmp_path):
    out = _run(tmp_path, """
out({ usageR: rail.USAGE_RING_R, updateR: rail.UPDATE_RING_R, gap: rail.USAGE_RING_GAP, ugap: rail.UPDATE_RING_GAP,
      dash: rail.ringDash(23.4991, rail.ringLength(11)), len: rail.ringLength(11) })
""")
    assert (out["usageR"], out["updateR"], out["gap"], out["ugap"]) == (11, 9, 2, 2.4)
    assert out["dash"] == "23.50 69.12"
    assert out["len"] == pytest.approx(USAGE_C)


# ── usageRing · usageTip · usageNote ─────────────────────────────────────────

def test_account_ring_reads_one_line_as_a_number_and_a_tone(tmp_path):
    """계정 칸의 고리 - 숫자는 보이는 used % 의 정수(`%` 없이), 색 단계는 심각도, 묵은 값은 stale(값은 그대로), 줄이 없으면 빈 고리와 `—`."""
    out = _run(tmp_path, """
const line = (percent, severity, stale = false) => ({ line: true, percent, severity, stale })
out({
  empty: [null, undefined, { line: false }].map((r) => rail.accountRing(r)),
  tones: [line(34, 'normal'), line(75, 'warning'), line(95, 'critical'), line(34, 'normal', true), line(100, 'critical')].map((r) => rail.accountRing(r)),
  rounding: [line(0, 'normal'), line(33.4, 'normal'), line(33.5, 'normal'), line(99.6, 'warning')].map((r) => rail.accountRing(r)),
})
""")
    assert all(o == {"tone": "empty", "percent": None, "text": "—"} for o in out["empty"])
    assert out["tones"] == [
        {"tone": "normal", "percent": 34, "text": "34"}, {"tone": "warning", "percent": 75, "text": "75"},
        {"tone": "critical", "percent": 95, "text": "95"}, {"tone": "stale", "percent": 34, "text": "34"},
        {"tone": "critical", "percent": 100, "text": "100"}]
    assert [o["text"] for o in out["rounding"]] == ["0", "33", "34", "100"]


def test_account_ring_follows_a_real_row_of_the_usage_rows(tmp_path):
    """`accountRows` 의 실제 행으로: 가장 빡빡한 계정의 칸은 서버 심각도가 없으면 70 / 90 으로 단계가 갈리고, 묵은 값은 stale 이다."""
    out = _run(tmp_path, """
const lines = (providers) => usage.sidebarLines(rowsOf(providers)).lines
const worst = (providers) => rail.accountRing(lines(providers)[0])
out({
  normal: worst({ claude: { status: 'ok', windows: [win('Weekly (all)', 10, DAY)] } }),
  warning: worst({ codex: { status: 'ok', windows: [win('Weekly', 75, DAY)] }, claude: { status: 'ok', windows: [win('Weekly (all)', 10, DAY)] } }),
  critical: worst({ antigravity: { status: 'ok', windows: [win('Gemini', 95, DAY)] }, codex: { status: 'ok', windows: [win('Weekly', 75, DAY)] } }),
  server: worst({ kimi: { status: 'ok', windows: [], account: { status: 'ok', windows: [win('Weekly', 20, DAY, { severity: 'critical' })] } } }),
  stale: worst({ claude: { status: 'ok', cache_age_seconds: 900, windows: [win('Weekly (all)', 34, DAY)] } }),
  blocked: worst({ claude: { status: 'ok', windows: [win('Session (5h)', 100, 3 * 60 * MIN), win('Weekly (all)', 35, DAY)] } }),
  none: rail.accountRing(lines({ grok: { status: 'ok', windows: [] } })[0]),
})
""")
    assert out["normal"] == {"tone": "normal", "percent": 10, "text": "10"}
    assert out["warning"]["tone"] == "warning" and out["warning"]["text"] == "75"
    assert out["critical"]["tone"] == "critical" and out["critical"]["text"] == "95"
    assert out["server"]["tone"] == "critical" and out["server"]["text"] == "20"           # 서버 값이 우선
    assert out["stale"] == {"tone": "stale", "percent": 34, "text": "34"}
    assert out["blocked"] == {"tone": "critical", "percent": 100, "text": "100"}            # 공통 창이 다 차면 100 한 줄
    assert out["none"]["tone"] == "empty"                                                   # 계정 한도가 없는 계정은 줄이 아니다


def test_usage_tip_lists_every_line_worst_first_with_a_plus_n_tail(tmp_path):
    out = _run(tmp_path, """
const providers = {
  claude: { status: 'ok', windows: [win('Weekly (all)', 34, DAY)] },
  codex: { status: 'ok', windows: [win('Weekly', 13, DAY)] },
  kimi: { status: 'ok', windows: [], account: { status: 'ok', windows: [win('Weekly', 71, DAY)] } },
  grok: { status: 'ok', windows: [] },
}
const five = {
  ...providers,
  antigravity: { status: 'ok', windows: [win('Gemini', 10, DAY)] },
  mystery: { status: 'ok', windows: [win('Weekly', 5, DAY)] },
}
out({
  three: rail.usageTip(rowsOf(providers)),
  five: rail.usageTip(rowsOf(five)),
  none: rail.usageTip(rowsOf({ grok: { status: 'ok', windows: [] } })),
  nothing: [rail.usageTip(null), rail.usageTip([]), rail.usageTip(undefined)],
})
""")
    assert out["three"] == "Average 39% · Kimi 71% · Claude 34% · Codex 13%"                # 계정 한도가 없는 grok 은 줄이 아니다 · 평균은 (71+34+13)/3
    assert out["five"] == "Average 27% · Kimi 71% · Claude 34% · Codex 13% · Antigravity 10% · +1 more"   # 줄은 최대 넷, 평균은 넘친 줄까지 다섯
    assert out["none"] == "" and out["nothing"] == ["", "", ""]


def test_usage_tip_names_the_account_when_a_vendor_has_two(tmp_path):
    out = _run(tmp_path, """
const accounts = [
  { id: 'claude', vendor: 'claude', default: true, email: 'ada@example.com', status: 'ok', windows: [win('Weekly (all)', 34, DAY)] },
  { id: 'claude:work', vendor: 'claude', default: false, label: 'Work', status: 'ok', windows: [win('Weekly (all)', 61, DAY)] },
]
out(rail.usageTip(usage.accountRows({ accounts, agents: [{ provider_id: 'claude' }] }, { now: NOW })))
""")
    assert out == "Average 48% · Claude (Work) 61% · Claude (default) 34%"               # (61+34)/2 = 47.5 는 반올림해 48. 꼬리는 메일 앞부분이 아니다(D703)


def test_the_rail_ring_is_the_average_and_turns_red_only_when_every_account_is_critical(tmp_path):
    """레일 고리(D576) - 줄이 있는 계정 전부의 used % 평균이다. 한 계정만 다 차면 빨갛지 않고 평균의 단계(70 이상이면 경고)를 따른다.
    빨강은 줄이 있는 계정이 모두 위험일 때만이다. 모두 묵은 값이면 stale, 줄이 없으면 빈 고리다."""
    out = _run(tmp_path, """
const line = (percent, severity, stale = false) => ({ line: true, percent, severity, stale })
out({
  empty: [null, undefined, [], [{ line: false, percent: null }]].map((rows) => rail.usageRing(rows)),
  oneFull: rail.usageRing([line(100, 'critical'), line(13, 'normal')]),
  oneFullHigh: rail.usageRing([line(100, 'critical'), line(80, 'warning')]),
  allCritical: rail.usageRing([line(95, 'critical'), line(92, 'critical')]),
  single: rail.usageRing([line(100, 'critical')]),
  warn: rail.usageRing([line(75, 'warning'), line(70, 'warning')]),
  justUnder: rail.usageRing([line(69, 'normal'), line(70, 'warning')]),
  skipsNoLine: rail.usageRing([line(40, 'normal'), { line: false, percent: null }]),
  allStale: rail.usageRing([line(30, 'normal', true), line(50, 'normal', true)]),
  someStale: rail.usageRing([line(30, 'normal', true), line(50, 'normal')]),
  clamped: rail.usageRing([line(150, 'critical'), line(-10, 'normal')]),
})
""")
    assert all(o == {"tone": "empty", "percent": None, "text": "—"} for o in out["empty"])
    assert out["oneFull"] == {"tone": "normal", "percent": 57, "text": "57"}          # 한 계정이 다 차도 빨갛지 않다 - (100+13)/2
    assert out["oneFullHigh"] == {"tone": "warning", "percent": 90, "text": "90"}     # 평균이 90 이어도 위험이 아닌 계정이 있으면 경고에 머문다
    assert out["allCritical"] == {"tone": "critical", "percent": 94, "text": "94"}    # 모두 위험이면 빨강
    assert out["single"] == {"tone": "critical", "percent": 100, "text": "100"}       # 계정이 하나면 그 계정이 전부다
    assert out["warn"] == {"tone": "warning", "percent": 73, "text": "73"}            # 72.5 는 반올림해 73
    assert out["justUnder"] == {"tone": "normal", "percent": 70, "text": "70"}       # 단계는 반올림 전 평균(69.5)으로 잰다 - 계정 하나의 규칙과 같다
    assert out["skipsNoLine"] == {"tone": "normal", "percent": 40, "text": "40"}      # 사용량을 모르는 계정은 평균에 들지 않는다
    assert out["allStale"]["tone"] == "stale" and out["someStale"]["tone"] == "normal"
    assert out["clamped"] == {"tone": "normal", "percent": 50, "text": "50"}          # 0 ~ 100 으로 가둔 뒤 평균


def test_the_rail_ring_on_real_rows_keeps_one_exhausted_account_from_painting_it_red(tmp_path):
    """`accountRows` 의 실제 행으로: Claude 의 공통 창이 다 차 막혀도(칸은 100 · 위험) Codex 가 남아 있으면 레일 고리는 평균이고 빨갛지 않다."""
    out = _run(tmp_path, """
const providers = {
  claude: { status: 'ok', windows: [win('Session (5h)', 100, 3 * 60 * MIN), win('Weekly (all)', 35, DAY)] },
  codex: { status: 'ok', windows: [win('Weekly', 13, DAY)] },
}
const rows = rowsOf(providers)
out({ ring: rail.usageRing(rows), cells: rows.map((r) => [r.id, rail.accountRing(r).tone]), label: rail.usageLabel(rows), alone: rail.usageLabel(rowsOf({ claude: providers.claude })) })
""")
    assert out["ring"] == {"tone": "normal", "percent": 57, "text": "57"}
    assert out["cells"] == [["claude", "critical"], ["codex", "normal"]]               # 빨강은 그 계정의 칸이 말한다
    assert out["label"] == "Subscription usage: 57% used on average, Claude 100% used, Codex 13% used"
    assert out["alone"] == "Subscription usage: Claude 100% used"                      # 계정이 하나면 평균을 따로 말하지 않는다


def test_the_trigger_name_carries_the_number_the_ring_shows(tmp_path):
    out = _run(tmp_path, """
const providers = { claude: { status: 'ok', windows: [win('Weekly (all)', 34, DAY)] }, codex: { status: 'ok', windows: [win('Weekly', 13, DAY)] } }
out([rail.usageLabel(rowsOf(providers)), rail.usageLabel(rowsOf({ claude: providers.claude })), rail.usageLabel([]), rail.usageLabel(null)])
""")
    assert out == ["Subscription usage: 24% used on average, Claude 34% used, Codex 13% used",   # 23.5 는 반올림해 24
                   "Subscription usage: Claude 34% used", "Subscription usage: no usage data yet", "Subscription usage: no usage data yet"]


def test_the_account_strip_keeps_vendor_order_and_each_cell_says_its_own_usage(tmp_path):
    """펼친 계정 줄(D576) - 칸의 차례는 벤더 차례(PROVIDERS) · 기본 계정 먼저 · id 차례이고 모르는 벤더는 뒤다. 행의 최악순과 상관없다.
    칸의 글은 그 계정의 사용량(`34% used`, 막혔으면 `All limits used`)과 리셋까지 남은 시간(D703 - 막혔으면 다시 쓸 수 있는 때), 묵었으면 나이이고
    줄이 없으면 그 사유다."""
    out = _run(tmp_path, """
const accounts = [
  { id: 'zeta', vendor: 'zeta', default: true, status: 'ok', cache_age_seconds: 900, windows: [win('Weekly', 20, DAY)] },
  { id: 'codex', vendor: 'codex', default: true, status: 'ok', windows: [win('Weekly', 90, DAY)] },
  { id: 'claude:work', vendor: 'claude', default: false, label: 'Work', status: 'ok', windows: [win('Weekly (all)', 61, DAY)] },
  { id: 'kimi', vendor: 'kimi', default: true, status: 'no_auth', windows: [] },
  { id: 'claude', vendor: 'claude', default: true, status: 'ok', windows: [win('Session (5h)', 100, 3 * 60 * MIN), win('Weekly (all)', 35, DAY)] },
]
const rows = usage.accountRows({ accounts, agents: ['zeta', 'codex', 'claude', 'kimi'].map((id) => ({ provider_id: id })) }, { now: NOW })
const strip = rail.accountStrip(rows)
out({
  worstFirst: rows.map((r) => r.id),
  ids: strip.map((r) => r.id),
  tips: strip.map((r) => rail.accountTip(r, NOW)),
  tones: strip.map((r) => rail.accountRing(r).tone),
  odd: [rail.accountStrip(null), rail.accountStrip([null, { vendor: 'x' }]), rail.accountTip(null, NOW)],
})
""")
    assert out["worstFirst"][0] == "claude"                                           # 행은 최악순으로 온다
    assert out["ids"] == ["claude", "claude:work", "codex", "kimi", "zeta"]
    assert out["tips"] == ["All limits used · usable in 3h", "61% used · resets in 1d", "90% used · resets in 1d", "Not connected",
                           "20% used · resets in 1d · Updated 15m ago"]
    assert out["tones"] == ["critical", "normal", "critical", "empty", "stale"]
    assert out["odd"] == [[], [], ""]


def test_a_subscription_shared_by_two_agents_is_one_cell_that_names_them(tmp_path):
    """레일은 구독 계정마다 한 칸이다(2026-11-06) - 같은 구독에 로그인한 두 폴더(기본 홈 · `agent-claude-2`)는 한 칸이고 그 칸의 글은
    함께 쓰는 에이전트를 `Shared by …` 로 말한다(에이전트가 하나면 붙지 않는다). 평균 고리도 그 구독을 한 번만 센다."""
    out = _run(tmp_path, """
const accounts = [
  { id: 'claude', vendor: 'claude', default: true, email: 'owner@example.com', status: 'ok', windows: [win('Weekly (all)', 40, DAY)] },
  { id: 'claude:agent-claude-2', vendor: 'claude', default: false, label: 'Claude 2', email: 'owner@example.com', status: 'ok', windows: [win('Weekly (all)', 40, DAY)] },
  { id: 'codex', vendor: 'codex', default: true, email: 'a@x.io', status: 'ok', windows: [win('Weekly', 20, DAY)] },
]
const snap = { accounts, agents: [
  { id: 'claude', name: 'Claude Code', provider_id: 'claude', account_id: 'claude' },
  { id: 'claude-2', name: 'Claude Two', provider_id: 'claude', account_id: 'claude:agent-claude-2' },
  { id: 'codex', name: 'Codex', provider_id: 'codex', account_id: 'codex' },
] }
const folders = usage.accountRows(snap, { now: NOW })
const rows = usage.subscriptionRows(folders, snap)
out({
  folders: rail.accountStrip(folders).map((r) => r.id),
  ids: rail.accountStrip(rows).map((r) => r.id),
  tips: rail.accountStrip(rows).map((r) => rail.accountTip(r, NOW)),
  label: rail.usageLabel(rows),
  folderLabel: rail.usageLabel(folders),
  lone: rail.accountTip({ line: true, percent: 12, agents: ['Only One'] }, NOW),
  emptyShared: rail.accountTip({ line: false, state: { label: 'Login expired' }, agents: ['A', 'B'] }, NOW),
})
""")
    assert out["folders"] == ["claude", "claude:agent-claude-2", "codex"]                     # 폴더마다 - 같은 구독이 두 칸이던 것
    assert out["ids"] == ["claude", "codex"]
    assert out["tips"] == ["40% used · resets in 1d · Shared by Claude Code, Claude Two", "20% used · resets in 1d"]
    assert out["label"] == "Subscription usage: 30% used on average, Claude 40% used, Codex 20% used"   # (40 + 20) / 2 - 구독을 한 번만 센다
    assert out["folderLabel"].startswith("Subscription usage: 33% used on average")                # 묶기 전은 같은 구독을 두 번 셌다
    assert out["lone"] == "12% used" and out["emptyShared"] == "Login expired · Shared by A, B"


def test_the_cell_text_carries_the_reset_and_drops_it_once_it_has_passed(tmp_path):
    """D703 - 쟁반에 글자가 없으므로 리셋 시각은 칸의 툴팁 · 접근 이름이 말한다. 줄에 오른 창(가장 빡빡한 창)의 리셋까지 남은 시간이고, 막혔으면 다시 쓸 수 있는
    때다. 리셋을 모르거나 이미 지났으면 붙지 않는다. 마지막 성공값으로 보이는 칸은 리셋 뒤에 그 글이 선다."""
    out = _run(tmp_path, """
const providers = {
  claude: { status: 'ok', windows: [win('Session (5h)', 12, 2 * 60 * MIN + 10 * MIN), win('Weekly (all)', 34, 3 * DAY)] },
  codex: { status: 'ok', windows: [{ id: 'weekly', label: 'Weekly', percent: 20 }] },
  cursor: { status: 'ok', windows: [win('Included', 100, 5 * 60 * MIN), win('API', 100, 65 * MIN)] },
  kimi: { status: 'error', failure_kind: 'network', windows: [], last_ok: { windows: [win('Weekly', 40, 30 * 60 * MIN)], as_of: at(-12 * MIN) } },
}
const by = Object.fromEntries(rowsOf(providers).map((r) => [r.id, r]))
out({
  claude: rail.accountTip(by.claude, NOW),
  later: rail.accountTip(by.claude, NOW + 4 * DAY),
  codex: rail.accountTip(by.codex, NOW),
  cursor: rail.accountTip(by.cursor, NOW),
  kimi: rail.accountTip(by.kimi, NOW),
})
""")
    assert out["claude"] == "34% used · resets in 3d"                         # 줄에 오른 창은 가장 빡빡한 주간 창이다
    assert out["later"] == "34% used"                                         # 리셋이 지났으면 남은 시간을 말하지 않는다
    assert out["codex"] == "20% used"                                         # 리셋을 모르는 창
    assert out["cursor"] == "All limits used · usable in 5h"                  # 공통 창이 모두 차면 둘 다 풀리는 때
    assert out["kimi"] == "40% used · resets in 1d 6h · Showing data from 12m ago"


def test_usage_note_says_only_what_the_name_does_not(tmp_path):
    """이름이 말하는 퍼센트는 싣지 않는다: 줄이 없으면 사유, 묵은 값이면 나이(마지막 성공값이면 그 글), 싱싱하면 빈 글. 계정이 여럿이면 이름을 앞에 붙인다."""
    out = _run(tmp_path, """
const stale = { claude: { status: 'ok', cache_age_seconds: 900, windows: [win('Weekly (all)', 34, DAY)] } }
const lastOk = { kimi: { status: 'error', failure_kind: 'rate-limited', retry_at: at(12 * MIN), windows: [],
  last_ok: { windows: [win('Weekly', 71, 30 * 60 * MIN)], as_of: at(-12 * MIN), plan: 'Kimi Code' } } }
out({
  fresh: rail.usageNote(rowsOf({ claude: { status: 'ok', windows: [win('Weekly (all)', 34, DAY)] } }), 'No usage data yet'),
  empty: rail.usageNote(rowsOf({ grok: { status: 'ok', windows: [] } }), 'No usage data yet'),
  emptyDefault: rail.usageNote([]),
  stale: rail.usageNote(rowsOf(stale), 'x'),
  lastOk: rail.usageNote(rowsOf(lastOk), 'x'),
  both: rail.usageNote(rowsOf({ ...stale, ...lastOk }), 'x'),
})
""")
    assert out["fresh"] == ""
    assert out["empty"] == "No usage data yet"
    assert out["emptyDefault"] == ""
    assert out["stale"] == "Updated 15m ago"
    assert out["lastOk"] == "Showing data from 12m ago"
    assert out["both"] == "Kimi: Showing data from 12m ago · Claude: Updated 15m ago"


# ── needsYou ─────────────────────────────────────────────────────────────────

def test_needs_you_rows_skip_permission_waits_that_the_approval_list_already_shows(tmp_path):
    """게이트 행 = 권한 요청이 아닌 기다림 중 승인 목록에 없는 것. 승인 행은 그 뒤에 온다(이름은 에이전트, 없으면 `Agent`)."""
    out = _run(tmp_path, """
const waitingRuns = [
  { run_id: 'r1', node: 'a', name: 'Team' },
  { run_id: 'r1', node: 'b', name: 'Team', reason: 'awaiting_permission' },
  { run_id: 'r2', node: 'c', name: 'Other' },
  { run_id: 'r3', node: 'd', name: 'Third' },
]
const approvals = [
  { id: 'ap1', run_id: 'r2', node: 'c', agent: 'codex' },
  { id: 'ap2', cli_run_id: 'cli1', node: 'w' },
  { id: 'ap3', cli_run_id: 'r3', node: 'd', agent: 'kimi' },
]
const n = rail.needsYou({ waitingRuns, approvals })
out({ rows: n.rows.map((r) => [r.run_id ?? null, r.node, r.name, r.approval ? r.approval.id : null]), count: n.count })
""")
    assert out["rows"] == [
        ["r1", "a", "Team", None],               # 게이트 - 권한 요청(r1:b)과 승인이 이미 가린 기다림(r2:c · r3:d)은 뺀다
        ["r2", "c", "codex", "ap1"],
        [None, "w", "Agent", "ap2"],             # 에이전트 이름이 없으면 `Agent`
        [None, "d", "kimi", "ap3"],              # cli_run_id 로 맺힌 승인도 같은 기다림을 가린다
    ]
    assert out["count"] == 4


def test_needs_you_counts_rows_reports_and_tasks_and_splits_team_runs_out(tmp_path):
    out = _run(tmp_path, """
const waiting = [{ run_id: 'r1', node: 'a', name: 'T' }, { run_id: 'r2', node: 'b', name: 'U' }]
const cases = [
  {},
  { waitingRuns: waiting },
  { waitingRuns: waiting, unreadReports: 2, requestedTasks: 3 },
  { unreadReports: 2, requestedTasks: 3, runRequests: 2 },
  { requestedTasks: 3, runRequests: 5 },
  { requestedTasks: 3, runRequests: -4 },
  { unreadReports: 0, requestedTasks: 0, runRequests: 2 },
]
out(cases.map((c) => { const n = rail.needsYou(c); return [n.rows.length, n.inboxCount, n.unreadReports, n.teamRuns, n.plainTasks, n.count] }))
""")
    assert out == [
        [0, 0, 0, 0, 0, 0],      # 아무것도 없다
        [2, 0, 0, 0, 0, 2],      # 기다리는 run 둘
        [2, 5, 2, 0, 3, 7],      # 수 = 행 + 보고 + 시작 전 Task
        [0, 5, 2, 2, 1, 5],      # 팀 실행 요청은 시작 전 Task 안에서 따로 센다 - 일반 Task 는 나머지(수 = 보고 2 + Task 3)
        [0, 3, 0, 3, 0, 3],      # 요청이 Task 보다 많아도 Task 수를 넘지 않는다
        [0, 3, 0, 0, 3, 3],      # 음수는 0
        [0, 0, 0, 0, 0, 0],      # Task 가 없으면 요청도 없다
    ]


def test_needs_you_counts_design_plans_that_wait_for_approval(tmp_path):
    """채팅 엔진의 Del 이 승인을 청한 계획(D652)은 Inbox 의 Design plans 구역에 서므로 Needs you 의 수에도 든다 - 따로 센다(`designPlans`)."""
    out = _run(tmp_path, """
const waiting = [{ run_id: 'r1', node: 'a', name: 'T' }]
const cases = [{ designPlans: 2 }, { waitingRuns: waiting, unreadReports: 1, requestedTasks: 2, runRequests: 1, designPlans: 1 },
               { designPlans: -3 }, { designPlans: 'two' }, { designPlans: 1.5 }]
out(cases.map((c) => { const n = rail.needsYou(c); return [n.designPlans, n.count] }))
""")
    assert out == [
        [2, 2],                  # 계획 둘만
        [1, 5],                  # 행 1 + 보고 1 + Task 2 + 계획 1
        [0, 0],                  # 음수 · 숫자가 아닌 값 · 소수는 세지 않는다
        [0, 0],
        [0, 0],
    ]


def test_needs_you_counts_chat_engine_requests_that_wait_for_an_answer(tmp_path):
    """Nabla 가 만든 엔진 스레드에서 사람의 답을 기다리는 요청(D651 3단계 - 설계 §4.8)은 Inbox 의 `Agents waiting for you` 에 엔진 줄로 서므로 Needs you 의 수에도 든다 -
    따로 센다(`engineRequests`, Inbox 를 여는 한 줄). 0 이상의 정수만 센다."""
    out = _run(tmp_path, """
const waiting = [{ run_id: 'r1', node: 'a', name: 'T' }]
const cases = [{ engineRequests: 2 }, { waitingRuns: waiting, unreadReports: 1, requestedTasks: 2, runRequests: 1, designPlans: 1, engineRequests: 3 },
               { engineRequests: -1 }, { engineRequests: '2' }, { engineRequests: 0.5 }, {}]
out(cases.map((c) => { const n = rail.needsYou(c); return [n.engineRequests, n.count] }))
""")
    assert out == [
        [2, 2],                  # 엔진 요청 둘만
        [3, 8],                  # 행 1 + 보고 1 + Task 2 + 계획 1 + 엔진 요청 3
        [0, 0],                  # 음수 · 숫자가 아닌 값 · 소수는 세지 않는다
        [0, 0],
        [0, 0],
        [0, 0],
    ]


def test_needs_you_counts_requests_to_read_a_locked_memory(tmp_path):
    """에이전트가 잠근 기억을 읽게 해 달라고 청한 것(D785 - Inbox 의 Locked memory)도 Needs you 의 수에 든다. 0 이상의 정수만 센다."""
    out = _run(tmp_path, """
const cases = [{ memoryRequests: 2 }, { unreadReports: 1, engineRequests: 3, botChats: 1, memoryRequests: 2 }, { memoryRequests: -1 }, { memoryRequests: '2' }, { memoryRequests: 0.5 }, {}]
out(cases.map((c) => { const n = rail.needsYou(c); return [n.memoryRequests, n.count] }))
""")
    assert out == [[2, 2], [2, 7], [0, 0], [0, 0], [0, 0], [0, 0]]


def test_needs_you_counts_bot_chats_waiting_for_start_approval(tmp_path):
    """지시가 사람의 시작 승인을 기다리는 봇 대화(D587 - Inbox 의 Bot chats)도 Needs you 의 수에 든다(D660 6). 레일의 Inbox 항목이 걷혀 엔진이 꺼진 동안 셸에서 그
    승인을 세는 자리가 여기뿐이라서다. App 이 넘기는 값 그대로 - 세션 상태(WP22)를 `waitingBotChats` 로 센 수 - 를 재고, run 이 아직 없는 기다림이라 게이트 ·
    승인 행과 겹치지 않는다. 0 이상의 정수만 센다."""
    bot_chats = (REPO_ROOT / "frontend" / "src" / "features" / "bot-chats" / "botChats.js").as_posix()
    out = _run(tmp_path, f"""
const bots = await import(pathToFileURL({json.dumps(bot_chats)}).href)
const sessions = {{
  'chat:a': {{ state: 'Waiting', reason: 'start_approval' }},
  'chat:b': {{ state: 'Waiting', reason: 'start_approval' }},
  'chat:c': {{ state: 'Waiting', reason: 'awaiting_permission' }},   // 권한 요청은 Agents waiting for you 가 센다
  'chat:d': {{ state: 'Running', reason: 'start_approval' }},
  'run:e': {{ state: 'Waiting', reason: 'start_approval' }},          // 봇 대화가 아니다
}}
const waiting = [{{ run_id: 'r1', node: 'a', name: 'T' }}]
const counted = bots.waitingBotChats(sessions)
const cases = [{{ botChats: counted }}, {{ waitingRuns: waiting, unreadReports: 1, requestedTasks: 2, runRequests: 1, designPlans: 1, engineRequests: 3, botChats: counted }},
               {{ botChats: -1 }}, {{ botChats: '2' }}, {{ botChats: 0.5 }}, {{}}]
out({{ counted, cases: cases.map((c) => {{ const n = rail.needsYou(c); return [n.botChats, n.count] }}) }})
""")
    assert out["counted"] == 2                   # 시작 승인을 기다리는 봇 대화 둘(chat:a · chat:b)
    assert out["cases"] == [
        [2, 2],                  # 봇 대화 둘만
        [2, 10],                 # 행 1 + 보고 1 + Task 2 + 계획 1 + 엔진 요청 3 + 봇 대화 2
        [0, 0],                  # 음수 · 숫자가 아닌 값 · 소수는 세지 않는다
        [0, 0],
        [0, 0],
        [0, 0],
    ]


def test_needs_you_tolerates_missing_and_junk_lists(tmp_path):
    out = _run(tmp_path, """
out([rail.needsYou(), rail.needsYou({ waitingRuns: null, approvals: null }), rail.needsYou({ waitingRuns: 'x', approvals: {} })].map((n) => [n.rows.length, n.count]))
""")
    assert out == [[0, 0], [0, 0], [0, 0]]


def test_needs_you_status_names_the_count_only_when_there_is_one(tmp_path):
    out = _run(tmp_path, "out([0, -1, 1, 7].map((n) => rail.needsYouStatus(n)))")
    assert out == ["", "", "1 waiting for you", "7 waiting for you"]


def test_an_unread_report_is_named_and_does_not_count_as_waiting(tmp_path):
    out = _run(tmp_path, "out([[0, 0], [1, 1], [3, 3], [5, 2], [2, 1]].map(([count, unread]) => rail.needsYouStatus(count, unread)))")
    assert out == ["", "1 unread report", "3 unread reports", "3 waiting for you, 2 unread reports", "1 waiting for you, 1 unread report"]


# ── 업데이트 · Menu · 숨은 알림 ───────────────────────────────────────────────

def test_update_glyph_shows_a_ring_while_downloading_and_a_toned_icon_otherwise(tmp_path):
    """받는 동안은 아이콘의 원이 진행 고리이고, 설치하러 닫는 중은 닫힌 고리다. 그 밖에는 아이콘이고 톤(info · warn · err)이 색을 정한다(D769 - 점이 없다). 보류된 설치는 warn."""
    out = _run(tmp_path, """
const s = (over) => ({ status: 'idle', current: '0.3.0', offered: '0.4.0', progress: null, error: null, disabled: false, restart: false, held: null, ...over })
const glyph = (over) => rail.updateGlyph(update.updateBanner(s(over)))
out({
  available: glyph({ status: 'available' }),
  checking: glyph({ status: 'checking' }),
  downloading: glyph({ status: 'downloading', progress: 42 }),
  zero: glyph({ status: 'downloading', progress: 0 }),
  downloadingRestart: glyph({ status: 'downloading', progress: 37, restart: true }),
  ready: glyph({ status: 'downloaded', progress: 100 }),
  restarting: glyph({ status: 'downloaded', progress: 100, restart: true }),
  held: glyph({ status: 'downloaded', progress: 100, held: { runs: 1, terminals: 0 } }),
  failed: glyph({ status: 'error', error: 'The download stalled.' }),
  hidden: rail.updateGlyph(update.updateBanner(s({ status: 'not-available', offered: null }))),
  nullView: rail.updateGlyph(null),
})
""")
    assert out["available"] == {"mode": "idle", "progress": None, "tone": "info"}
    assert out["checking"]["tone"] == "info"                                    # 앞에서 본 판이 아직 유효하다
    assert out["downloading"] == {"mode": "progress", "progress": 42, "tone": None}
    assert out["zero"] == {"mode": "progress", "progress": 0, "tone": None}
    assert out["downloadingRestart"]["mode"] == "progress"
    assert out["ready"] == {"mode": "idle", "progress": None, "tone": "info"}
    assert out["restarting"] == {"mode": "restarting", "progress": None, "tone": None}
    assert out["held"] == {"mode": "idle", "progress": None, "tone": "warn"}
    assert out["failed"] == {"mode": "idle", "progress": None, "tone": "err"}
    assert out["hidden"] is None and out["nullView"] is None


def test_update_status_text_carries_the_percent_only_while_downloading(tmp_path):
    out = _run(tmp_path, """
const s = (over) => ({ status: 'idle', current: '0.3.0', offered: '0.4.0', progress: null, error: null, disabled: false, restart: false, held: null, ...over })
const text = (over) => rail.updateStatusText(update.updateBanner(s(over)))
out({
  available: text({ status: 'available' }),
  downloading: text({ status: 'downloading', progress: 42 }),
  restart: text({ status: 'downloading', progress: 37, restart: true }),
  restarting: text({ status: 'downloaded', restart: true }),
  none: [rail.updateStatusText(null), rail.updateStatusText(undefined)],
})
""")
    assert out["available"] == "Nabla 0.4.0 · you have 0.3.0."
    assert out["downloading"] == "42% · You can keep working."
    assert out["restart"] == "37% · Nabla restarts when the download finishes."
    assert out["restarting"] == "Closing to install Nabla 0.4.0…"
    assert out["none"] == ["", ""]


def test_menu_status_puts_the_open_tab_before_the_update_notice(tmp_path):
    out = _run(tmp_path, """
const runs = { id: 'runs', label: 'Runs' }
out([[null, ''], [runs, ''], [null, 'dot'], [runs, 'dot'], [runs, 'item'], [null, 'item'], [{ id: 'x' }, 'dot'], [undefined, undefined]]
  .map(([aux, mark]) => rail.menuStatus(aux, mark)))
""")
    assert out == ["", "Runs is open", "Update waiting", "Runs is open · Update waiting", "Runs is open", "", "Update waiting", ""]


def test_live_text_joins_what_moved_out_of_the_old_live_regions(tmp_path):
    out = _run(tmp_path, """
out([{}, { needsCount: 2 }, { awake: true }, { needsCount: 1, awake: true }, { needsCount: 1, unread: 1 }, undefined].map((a) => rail.liveText(a)))
""")
    assert out == ["", "2 waiting for you", "Keeping PC awake", "1 waiting for you. Keeping PC awake", "1 unread report", ""]


# ── 계정 항목을 세우는가(D710, features/profile/profile.js 의 accountShown) ─────────────────────

PROFILE = (REPO_ROOT / "frontend" / "src" / "features" / "profile" / "profile.js").as_posix()

ACCOUNT_CASES = r"""
const profile = await import(pathToFileURL(PROFILE_PATH).href)
const shown = (status, me = null, connect = null) => profile.accountShown(profile.profileOf(status, me, connect))
const solo = { authenticated: true, via: 'session' }
const picture = 'https://lh3.googleusercontent.com/a/p'
out({
  solo: shown(solo),
  solo_google_gate: shown({ ...solo, sign_in: ['google'] }),
  solo_connect_unknown: shown(solo, null, undefined),
  solo_connect_unread: shown(solo, null, null),
  solo_connect_out: shown(solo, null, { signedIn: false, email: '', tier: '' }),
  solo_connect_in: shown(solo, null, { signedIn: true, email: 'owner@example.com', tier: 'pro' }),
  solo_connect_in_without_mail: shown(solo, null, { signedIn: true, email: '', tier: 'pro' }),
  owner_default_name: shown({ ...solo, sign_in: ['google'], person: { id: 'usr_owner', name: 'Owner', access_role: 'owner' } }),
  owner_google: shown({ ...solo, person: { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner', picture } }),
  picture_only: shown({ ...solo, person: { id: 'usr_owner', access_role: 'owner', picture } }),
  unsafe_picture_only: shown({ ...solo, person: { id: 'usr_owner', access_role: 'owner', picture: 'http://192.168.0.1/a.png' } }),
  mail_only: shown({ ...solo, person: { id: 'usr_owner', access_role: 'owner', email: 'owner@example.com' } }),
  person_without_identity: shown({ ...solo, person: { id: 'usr_owner', access_role: 'owner' } }),
  member: shown({ authenticated: true, via: 'account' }),
  member_named: shown({ authenticated: true, via: 'account', remote: true, person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor' } }),
  member_ignores_the_owner_account: shown({ authenticated: true, via: 'account' }, null, { signedIn: false }),
  signed_out: shown({ authenticated: false, via: null }),
  no_status: shown(null),
  no_profile: profile.accountShown(null),
})
"""


def test_the_account_item_stands_only_for_someone_signed_in(tmp_path):
    """D710 - 아무도 로그인하지 않았으면 레일에 얼굴 원이 없다(owner 요청). 레일 바닥(RailFooter 의 AccountSlot)은 `accountShown(profileOf(상태, null, Nabla Account))` 로 정한다:
    프로필에 계정 신원이 하나라도 있으면 선다 - 계정 세션(`via: account`), 서버가 말한 이름(이름을 모르는 주인에게 서버는 `Owner` 를 싣는다), 안전한 Google 사진, 메일(사람
    정보의 것 · 주인이 로그인한 Nabla Account 의 것). 옛 사람 모양 아이콘의 경우는 서지 않는다: 한 사람 모드의 자동 로그인과 Google 로그인을 두지 않은 설치의 주인 세션(상태에
    `person` 이 없다 - Google 문이 열려 있다는 `sign_in` 만으로는 로그인이 아니다), 아직 읽지 못한 · 못 읽은 · 로그아웃한 Nabla Account, 메일 없는 relay 로그인(비밀 값 로그인은
    사람이 아니다), 안전하지 않아 버린 사진, 신원 없는 `person`."""
    out = _run(tmp_path, ACCOUNT_CASES.replace("PROFILE_PATH", json.dumps(PROFILE)))
    signed_in = {"solo_connect_in", "owner_default_name", "owner_google", "picture_only", "mail_only", "member", "member_named",
                 "member_ignores_the_owner_account"}
    assert {name for name, shown in out.items() if shown} == signed_in, out
    assert len(out) == 19                                                               # 표가 실제로 다 돌았다


# ── 사용량 창의 Agents 칸(usageAgents.js) ─────────────────────────────────────

def test_an_agent_s_use_counts_its_runs_and_its_chat_turns(tmp_path):
    """`agentUse` - 고른 기간의 요약(`breakdown.agent`)에서 그 에이전트의 줄과, 그 계정으로 Chat 에서 바로 쓴 줄(`agent_id`)을 더한다. 쓴 적이 없으면 null 이고, 토큰을 하나도
    모르면 0 이 아니라 null 이다. 줄의 글은 `usageModel.usedLine` 이다."""
    out = _run(tmp_path, """
const { usedLine } = await import(pathToFileURL(USAGE_MODEL).href)
const rows = [
  { id: 'basic:codex', kind: 'chat', agent_id: 'codex', turns: 66, tokens: 640000, unknown_token_turns: 1, floor_turns: 2 },
  { id: 'codex', kind: 'agent', turns: 3, tokens: 1234, unknown_token_turns: 0, floor_turns: 0 },
  { id: 'basic:work', kind: 'chat', turns: 5, tokens: 900 },
  { id: 'silent', kind: 'agent', turns: 4, tokens: null, unknown_token_turns: 4 },
  { id: 'relay', kind: 'agent', turns: 0, tokens: null },
  null,
]
const use = (id) => agents.agentUse(rows, id)
out({
  codex: use('codex'), silent: use('silent'), none: ['work', 'relay', 'claude'].map(use), odd: [undefined, null, {}, 'x'].map((r) => agents.agentUse(r, 'codex')),
  lines: ['codex', 'silent', 'claude'].map((id) => usedLine(use(id))),
  one: [usedLine({ turns: 1, tokens: null }).text, usedLine({ turns: 1, tokens: 0 }).text],
})
""".replace("USAGE_MODEL", json.dumps((REPO_ROOT / "frontend" / "src" / "features" / "usage" / "usageModel.js").as_posix())))
    assert out["codex"] == {"turns": 69, "tokens": 641234, "unknown_token_turns": 1, "floor_turns": 2}
    assert out["silent"] == {"turns": 4, "tokens": None, "unknown_token_turns": 4, "floor_turns": 0}
    assert out["none"] == [None] * 3 and out["odd"] == [None] * 4
    assert out["lines"] == [
        {"text": "641k tokens", "tip": "641,234 tokens. 1 turn reported no tokens. Some turns did not report every token, so this is a lower bound."},
        {"text": "4 turns", "tip": "These turns reported no token counts."},
        {"text": "Not used"}]
    assert out["one"] == ["1 turn", "0 tokens"]


def test_agent_rows_take_the_card_limit_mark_it_stale_and_put_the_busiest_first(tmp_path):
    """`agentRows` - 응답의 `agents[]` 를 창의 행으로: 한도는 Agent Hub 카드와 같은 `cardUsage`(그 모델에 걸리는 창 중 지금 쓸 수 있는 버킷, 걸리는 창이
    하나라도 다 차면 막힘 - critical · 100%), 서버가 신선하지 않다고 한 쿼터는 `stale`, 쿼터를 모르면 null 이다. 순서는 고른 기간의 토큰이 많은 것부터이고, 토큰을 모르는 것,
    쓰지 않은 것이 그 뒤에 응답 순서로 선다. 이름이 없으면 id, 툴팁은 모델이다(플랫폼 하네스는 그 말 - 메일은 싣지 않는다, D703)."""
    out = _run(tmp_path, """
const quota = (percent, extra = {}, w = {}) => ({ known: true, fresh: true, windows: [win('Weekly (all)', percent, 3 * DAY, w)], ...extra })
const snap = { agents: [
  { id: 'idle', runtime: 'api', model_id: 'deepseek-api', quota: { known: false, windows: [] } },
  { id: 'busy', name: 'Claude Code', runtime: 'cli', model_id: 'claude-code', provider_id: 'claude', email: 'ada@example.com', quota: quota(34) },
  { id: 'stale', name: 'Codex', runtime: 'cli', model_id: 'codex', provider_id: 'codex', quota: quota(75, { fresh: false }) },
  { id: 'blocked', name: 'Session', runtime: 'cli', model_id: 'claude-code', provider_id: 'claude',
    quota: { known: true, fresh: true, windows: [win('Session (5h)', 100, 2 * 60 * MIN)] } },
  { id: 'del', name: 'Del', runtime: 'platform', quota: { known: false } },
  { id: 'plain', name: 'Plain', runtime: 'cli', quota: null },
] }
const used = [{ id: 'busy', turns: 4, tokens: 12345 }, { id: 'basic:codex', agent_id: 'stale', turns: 9, tokens: 900 }, { id: 'del', turns: 3, tokens: null }, { id: 'plain', turns: 3, tokens: 99999 }]
const rows = agents.agentRows(snap, { now: NOW, used })
out({ order: rows.map((r) => r.id), rows: Object.fromEntries(rows.map((r) => [r.id, r])), before: agents.agentRows(snap, { now: NOW }).map((r) => r.id) })
""")
    assert out["order"] == ["plain", "busy", "stale", "del", "idle", "blocked"]
    assert out["before"] == ["idle", "busy", "stale", "blocked", "del", "plain"]          # 요약을 읽기 전에는 응답 순서다
    rows = out["rows"]
    busy = rows["busy"]
    assert {k: busy[k] for k in ("name", "runtime", "vendor", "model", "detail")} == {
        "name": "Claude Code", "runtime": "cli", "vendor": "claude", "model": "claude-code", "detail": "claude-code"}
    assert busy["use"]["tokens"] == 12345 and rows["stale"]["use"]["turns"] == 9
    assert "@" not in json.dumps(rows)                                                   # 창의 행은 바깥 표면이다 - 응답의 메일을 싣지 않는다(D703)
    assert {k: busy["limit"][k] for k in ("text", "severity", "stale", "blocked", "suffix")} == {
        "text": "34%", "severity": "normal", "stale": False, "blocked": False, "suffix": "3d"}
    assert busy["limit"]["title"] == "Weekly (all) · 34% used · resets in 3d"
    assert rows["stale"]["limit"]["stale"] is True and rows["stale"]["limit"]["severity"] == "warning"   # 묵은 값 - 값은 그대로
    blocked = rows["blocked"]["limit"]
    assert (blocked["text"], blocked["severity"], blocked["blocked"]) == ("100%", "critical", True)
    assert blocked["title"] == "Session (5h) used up — usable again in 2h"
    assert rows["idle"]["limit"] is None and rows["idle"]["name"] == "idle" and rows["idle"]["detail"] == "deepseek-api"
    assert rows["idle"]["use"] is None and rows["idle"]["vendor"] is None
    assert rows["del"]["limit"] is None and rows["del"]["detail"] == "Platform harness · uses the selected agent"
    assert rows["plain"]["limit"] is None and rows["plain"]["detail"] == ""


def test_agent_rows_ignore_odd_responses_and_rows(tmp_path):
    """이상한 응답(없음 · 배열 · 글 · `agents` 가 배열이 아님)과 이상한 행(없음 · 숫자 · 글 · 배열 · id 없음 · 빈 id)은 [] 이거나 건너뛴다 - 던지지 않는다."""
    out = _run(tmp_path, """
const ok = { id: 'a' }
out({
  odd: [undefined, null, [], 'x', {}, { agents: 'x' }, { agents: {} }].map((s) => agents.agentRows(s, { now: NOW })),
  rows: agents.agentRows({ agents: [null, 3, 'x', [], {}, { id: '' }, { id: 5 }, ok, { id: 'b', name: 7, quota: 'x' }] }, { now: NOW, used: 'x' })
    .map((r) => [r.id, r.name, r.limit, r.use]),
})
""")
    assert out["odd"] == [[]] * 7
    assert out["rows"] == [["a", "a", None, None], ["b", "b", None, None]]


# ── 읽은 뒤에 지난 시간 - 리셋된 한도와 묵음(사용량 창 · 고리의 설명) ─────────────────────────

def test_an_agent_limit_that_reset_after_the_last_read_is_unknown_not_the_old_value(tmp_path):
    """리뷰가 잡은 경우 그대로: 100% 막힌 창(1분 뒤 리셋)을 읽은 뒤 읽기가 계속 실패하고 6분이 지났다. 옛 값(`blocked` · 빨간 100%)이 아니라 모름 -
    `--` 와 `Unknown, last read 6m ago` 이고, 리셋 전(30초 뒤)에는 아직 막힌 100% 다. 걸리는 창 중 일부만 리셋됐으면 남은 창으로 고르고, 나이가 5분을 넘었으니 묵음이다."""
    out = _run(tmp_path, """
const quota = (windows, extra = {}) => ({ known: true, fresh: true, stale_seconds: 0, as_of: at(0), windows, ...extra })
const session = win('Session (5h)', 100, 60 * 1000)
const weekly = win('Weekly (all)', 34, 3 * DAY)
const pick = (o) => o && { text: o.text, unknown: o.unknown, blocked: o.blocked, severity: o.severity, stale: o.stale, note: o.note, title: o.title }
out({
  before: pick(agents.agentLimit({ quota: quota([session]) }, { now: NOW + 30 * 1000, at: NOW })),
  after: pick(agents.agentLimit({ quota: quota([session]) }, { now: NOW + 6 * MIN, at: NOW })),
  partly: pick(agents.agentLimit({ quota: quota([session, weekly]) }, { now: NOW + 6 * MIN, at: NOW })),
  rows: agents.agentRows({ agents: [{ id: 'cc', quota: quota([session]) }] }, { now: NOW + 6 * MIN, at: NOW }).map((r) => pick(r.limit)),
})
""")
    before = out["before"]
    assert (before["text"], before["unknown"], before["blocked"], before["severity"], before["stale"], before["note"]) == ("100%", False, True, "critical", False, None)
    assert before["title"].startswith("Session (5h) used up")
    after = out["after"]
    assert (after["text"], after["unknown"], after["blocked"], after["severity"], after["stale"]) == ("--", True, False, None, True)
    assert after["note"] == "Unknown, last read 6m ago"
    assert after["title"] == "The limit reset after the last read 6m ago; usage is unknown until the next read"
    partly = out["partly"]
    assert (partly["text"], partly["unknown"], partly["blocked"], partly["severity"], partly["stale"]) == ("34%", False, False, "normal", True)
    assert partly["title"] == "Weekly (all) · 34% used · resets in 2d 23h · last read 6m ago"      # 리셋까지는 지금 시각에서 잰다
    assert out["rows"] == [after]                                                                   # 창의 행도 같은 값이다


def test_agent_limit_freshness_counts_the_time_since_the_last_read(tmp_path):
    """묵음은 서버가 그때 낸 `fresh` 만이 아니다 - 그때의 나이(`stale_seconds`, 없으면 `as_of`)에 마지막으로 읽은 뒤 지난 시간을 더해 5분(`STALE_AFTER_S`)을
    넘으면 묵음이다. 서버가 이미 신선하지 않다고 했으면 방금 읽었어도 묵음이다. 쿼터를 모르거나 창이 없으면 한도가 없다(모름 표시도 아니다)."""
    out = _run(tmp_path, """
const weekly = win('Weekly (all)', 34, 3 * DAY)
const q = (extra) => ({ quota: { known: true, fresh: true, windows: [weekly], ...extra } })
const stale = (agent, opts) => { const l = agents.agentLimit(agent, opts); return l && l.stale }
out({
  fresh: stale(q({ stale_seconds: 10 }), { now: NOW + 2 * MIN, at: NOW }),
  edge: stale(q({ stale_seconds: 0 }), { now: NOW + 5 * MIN, at: NOW }),
  old: stale(q({ stale_seconds: 0 }), { now: NOW + 5 * MIN + 1000, at: NOW }),
  serverOld: stale(q({ stale_seconds: 290 }), { now: NOW + 20 * 1000, at: NOW }),
  serverSaid: stale(q({ fresh: false, stale_seconds: 5 }), { now: NOW, at: NOW }),
  asOfOnly: stale(q({ as_of: at(-10 * MIN) }), { now: NOW }),
  noAge: stale(q({}), { now: NOW + 60 * MIN }),
  ages: [agents.quotaAge({ stale_seconds: 30 }, { now: NOW + 60 * 1000, at: NOW }), agents.quotaAge({ as_of: at(-90 * 1000) }, { now: NOW }),
         agents.quotaAge({}, { now: NOW }), agents.quotaAge(null, { now: NOW })],
  none: [agents.agentLimit({ quota: { known: false, windows: [weekly] } }, { now: NOW }), agents.agentLimit({ quota: { known: true, windows: [] } }, { now: NOW }),
         agents.agentLimit({}, { now: NOW }), agents.agentLimit(null, { now: NOW })],
})
""")
    assert out["fresh"] is False and out["edge"] is False and out["old"] is True                 # 5분까지는 신선, 넘으면 묵음
    assert out["serverOld"] is True                                                               # 290초 + 20초 - 서버가 잰 그때의 나이가 쌓인다
    assert out["serverSaid"] is True
    assert out["asOfOnly"] is True                                                                # `stale_seconds` 가 없으면 `as_of` 에서 잰다
    assert out["noAge"] is False                                                                  # 나이를 모르면 서버의 `fresh` 를 따른다
    assert out["ages"] == [90, 90, None, None]
    assert out["none"] == [None, None, None, None]


def test_an_account_whose_windows_all_reset_since_the_read_is_unknown_and_says_so(tmp_path):
    """계정 줄도 같은 규칙이다: 마지막 읽기의 창이 전부 그 뒤에 리셋됐으면 줄이 아니고(고리에 오르지 않는다) `No account quota` 도 아니다 - 상태가 `expired`
    (`Unknown, last read 6m ago`)이고 실패 사유가 있으면 그것이 덧붙는다. 마지막 성공값(`last_ok`)만 남은 계정은 그 시각에서 나이를 잰다. 일부만 리셋됐으면
    남은 창이 줄이다. 줄이 하나도 없을 때 고리의 설명(`usageNote`)은 빈 사유 대신 그 글이다 - 계정이 여럿이면 이름을 붙인다."""
    out = _run(tmp_path, """
const snap = (providers) => ({ providers, agents: Object.keys(providers).map((id) => ({ provider_id: id })) })
const rows = (providers, now) => usage.accountRows(snap(providers), { now, at: NOW })
const session = win('Session (5h)', 100, 60 * 1000)
const weekly = win('Weekly (all)', 34, 3 * DAY)
const pick = (r) => ({ id: r.id, line: r.line, expired: r.expired, kind: r.state.kind, label: r.state.label, note: r.state.note })
const later = NOW + 6 * MIN
const reset = rows({ claude: { status: 'ok', windows: [session] } }, later)
const failing = rows({ kimi: { status: 'error', failure_kind: 'server', windows: [],
  last_ok: { windows: [win('Weekly', 71, 2 * MIN)], as_of: at(-10 * MIN) } } }, later)
const partly = rows({ claude: { status: 'ok', windows: [session, weekly] } }, later)
const two = rows({ claude: { status: 'ok', windows: [session] }, codex: { status: 'ok', windows: [win('Weekly', 90, 2 * MIN)] } }, later)
out({
  reset: reset.map(pick), failing: failing.map(pick), partly: partly.map(pick).concat(partly.map((r) => r.percent)),
  fresh: rows({ claude: { status: 'ok', windows: [session] } }, NOW + 30 * 1000).map(pick),
  notes: [rail.usageNote(reset, 'No usage data yet'), rail.usageNote(two, 'No usage data yet'),
          rail.usageNote(rows({ grok: { status: 'ok', windows: [] } }, later), 'No usage data yet')],
  ring: rail.usageRing(usage.sidebarLines(reset).lines[0]),
  tip: rail.usageTip(reset),
  unknown: usage.UNKNOWN_TEXT, since: [usage.unknownSince(360), usage.unknownSince(null)],
})
""")
    assert out["reset"] == [{"id": "claude", "line": False, "expired": True, "kind": "expired", "label": "Unknown, last read 6m ago", "note": None}]
    assert out["failing"] == [{"id": "kimi", "line": False, "expired": True, "kind": "expired", "label": "Unknown, last read 16m ago",
                               "note": "Server error"}]                                          # 마지막 성공값의 시각(10분 전 + 6분)
    assert out["partly"] == [{"id": "claude", "line": True, "expired": False, "kind": "usage", "label": None, "note": None}, 34]
    assert out["fresh"] == [{"id": "claude", "line": True, "expired": False, "kind": "usage", "label": None, "note": None}]   # 리셋 전에는 그대로 100%
    assert out["notes"] == ["Unknown, last read 6m ago", "Claude: Unknown, last read 6m ago · Codex: Unknown, last read 6m ago", "No usage data yet"]
    assert out["ring"] == {"tone": "empty", "percent": None, "text": "—"} and out["tip"] == ""       # 고리는 빈 고리 - 옛 100 이 아니다
    assert out["unknown"] == "--" and out["since"] == ["Unknown, last read 6m ago", "Unknown, not read since the reset"]
