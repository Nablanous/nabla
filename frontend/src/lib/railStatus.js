// 레일 아래 묶음(RailFooter)의 순수 판정 - React 를 부르지 않는다(node 로 직접 읽는다: tests/surface/test_footer_status_logic.py).
// 화면(SidebarNeedsYou · SidebarUsage · UpdateBanner · AccountMenu)은 보이는 때 · 수 · 글 · 호 길이를 전부 여기서 받는다.
import { PROVIDERS, SEVERITY_WARN, displayedPercent, formatAge, formatResetDuration, percentText, resetMs, sidebarLines, summaryText } from './usageBar.js'

/* ── 고리 호 - 사용률 고리와 업데이트 진행 고리가 나눠 쓴다 ── */

/** 사용률 고리의 반지름 - 26px 칸 안 선 가운데 지름 22px(바깥 24.5px). */
export const USAGE_RING_R = 11
/** 업데이트 진행 고리의 반지름 - 24 viewBox 안 `IconArrowDownCircle` 의 원. */
export const UPDATE_RING_R = 9
/** 사용률 고리의 한쪽 여백(px) - 1% 도 눈금으로 보이고 99% 는 닫혀 보이지 않게 하는 폭. */
export const USAGE_RING_GAP = 2
/** 업데이트 진행 고리의 여백 - 2px 를 24 viewBox 단위로(20px 로 그려져 1.2배). */
export const UPDATE_RING_GAP = 2.4

/** 원둘레. */
export const ringLength = (radius) => 2 * Math.PI * radius

/** 퍼센트 하나를 호로 - `{ kind, length }`. 0 이하(와 숫자가 아닌 값)는 호를 그리지 않고(`none`), 100 이상은 대시 없는 닫힌 원이며(`full`),
 *  그 사이는 `clamp(v / 100 * C, gap, C - gap)` 이다(`arc`). 끝은 butt 라 점 · 이음매가 없고, round 끝은 길이 0 의 대시에 점을 찍어 97% 부터 닫혀 보이므로 쓰지 않는다. */
export function ringArc(percent, circumference, gap = USAGE_RING_GAP) {
  const v = typeof percent === 'number' && Number.isFinite(percent) ? percent : 0
  if (v <= 0) return { kind: 'none', length: 0 }
  if (v >= 100) return { kind: 'full', length: circumference }
  return { kind: 'arc', length: Math.min(Math.max((v / 100) * circumference, gap), circumference - gap) }
}

/** SVG `stroke-dasharray` 글 - 호 길이와 나머지(원둘레)를 둘째 자리까지. */
export const ringDash = (length, circumference) => `${length.toFixed(2)} ${circumference.toFixed(2)}`

/* ── 사용률 ── */

/** 계정 하나의 고리(`accountRows` 의 행 하나 - 펼친 계정 줄의 칸) -> `{ tone, percent, text }`. 줄이 없으면 빈 고리와 `—`.
 *  tone: `normal` · `warning` · `critical`(막힌 계정은 이미 critical) · `stale`(묵은 값은 dim, 값은 그대로) · `empty`. */
export function accountRing(row) {
  if (!row || !row.line) return { tone: 'empty', percent: null, text: '—' }
  const percent = displayedPercent(row.percent, 'used')
  const tone = row.stale ? 'stale' : row.severity === 'critical' ? 'critical' : row.severity === 'warning' ? 'warning' : 'normal'
  return { tone, percent, text: String(percent) }
}

const counted = (rows) => (rows || []).filter((r) => r && r.line)

/** 레일 고리(D576) - 줄이 있는 계정 전부의 used % 평균이다. 계정 하나가 다 차도 남은 계정이 있으면 숫자는 그 몫만큼만 오른다.
 *  색은 반올림 전 평균의 단계(70 / 90 - 계정 하나의 `severityOf` 와 같은 규칙)를 따르되 위험(빨강)은 줄이 있는 계정이 **모두** 위험일 때만이다 - 한 계정만 찼으면 남은 계정으로 일할 수 있다. 그래서 평균이
 *  90 을 넘어도 위험이 아닌 계정이 하나라도 있으면 경고에 머문다. 모두 묵은 값이면 dim, 줄이 없으면 빈 고리와 `—`. 계정마다의 색은 펼친 계정 줄(`accountRing`)이 말한다. */
export function usageRing(rows) {
  const lines = counted(rows)
  if (!lines.length) return { tone: 'empty', percent: null, text: '—' }
  const mean = lines.reduce((sum, r) => sum + Math.min(100, Math.max(0, r.percent)), 0) / lines.length
  const percent = displayedPercent(mean, 'used')
  const tone = lines.every((r) => r.stale) ? 'stale'
    : lines.every((r) => r.severity === 'critical') ? 'critical'
      : mean >= SEVERITY_WARN ? 'warning' : 'normal'
  return { tone, percent, text: String(percent) }
}

/** 트리거의 접근 이름 - 고리의 숫자가 이름에 든다(계정이 둘 이상이면 평균을 먼저 말한다). `Subscription usage: 24% used on average, Claude 34% used, Codex 13% used`. */
export function usageLabel(rows) {
  const tail = summaryText(rows, 'used')
  return counted(rows).length > 1 ? `Subscription usage: ${usageRing(rows).text}% used on average, ${tail}` : `Subscription usage: ${tail}`
}

/** 툴팁 둘째 줄 - 계정이 둘 이상이면 고리 숫자의 뜻(`Average 24%`)이 먼저, 그 뒤 계정마다 `Claude 34% · Codex 13%`, 줄에 못 오른 계정이 있으면 `· +N more`.
 *  줄이 없으면 빈 글. */
export function usageTip(rows) {
  const { lines, more } = sidebarLines(rows)
  if (!lines.length) return ''
  const parts = lines.map((r) => `${r.title || r.name} ${percentText(r.percent, 'used')}`)
  if (more > 0) parts.push(`+${more} more`)
  if (counted(rows).length > 1) parts.unshift(`Average ${usageRing(rows).text}%`)
  return parts.join(' · ')
}

/** 펼친 계정 줄의 한 칸이 말하는 글(툴팁 둘째 줄 · 숨은 이름의 꼬리) - 줄이 있으면 `34% used`(막혔으면 `All limits used`)에 리셋까지 남은 시간
 *  (`resets in 2h 10m` - 줄에 오른 창의 리셋, 막혔으면 다시 쓸 수 있는 때 `usable in 1h 5m`, D703)과 묵은 값의 나이를 잇고,
 *  줄이 없으면 그 사유(`Login expired` · `Unknown, last read 6m ago` · `No usage data yet`)다. 그 구독 계정을 에이전트 둘 이상이 함께 쓰면
 *  (`usageBar.subscriptionRows` 의 `agents`) 끝에 `Shared by Claude Code, Study Tutor` 를 잇는다 - 한 칸이 여러 에이전트의 몫이라는 것을 이름이 말한다.
 *  쟁반에 글자가 없으므로(D703) 계정 이름 · 퍼센트 · 리셋은 이 글과 툴팁이 말한다. `now` 는 리셋까지 남은 시간을 재는 지금(ms)이다. */
export function accountTip(row, now = Date.now()) {
  if (!row) return ''
  const shared = Array.isArray(row.agents) && row.agents.length > 1 ? `Shared by ${row.agents.join(', ')}` : ''
  const tail = (text) => (shared ? `${text} · ${shared}` : text)
  if (!row.line) return tail((row.state && row.state.label) || 'No usage data yet')
  const head = row.blocked ? 'All limits used' : `${percentText(row.percent, 'used')} used`
  const at = row.blocked ? row.usableAt : resetMs(row.shown)
  const reset = typeof at === 'number' && at > now ? `${row.blocked ? 'usable' : 'resets'} in ${formatResetDuration(at - now)}` : ''
  const note = row.fromLastOk ? (row.state && row.state.note) || 'Showing earlier data' : row.stale ? `Updated ${formatAge(row.ageSeconds)} ago` : ''
  return tail([head, reset, note].filter(Boolean).join(' · '))
}

// 벤더의 차례 - `PROVIDERS` 의 차례, 모르는 벤더는 그 뒤
const vendorRank = (vendor) => {
  const at = PROVIDERS.findIndex((p) => p.id === vendor)
  return at < 0 ? PROVIDERS.length : at
}

/** 펼친 계정 줄의 차례(D576) - 행은 최악순으로 오지만 칸의 자리는 사용량이 바뀌어도 움직이지 않아야 한다. 벤더 차례, 같은 벤더 안에서는 기본 계정이 먼저이고
 *  나머지는 id 차례다. 모르는 벤더끼리는 벤더 id 차례다. */
export function accountStrip(rows) {
  return (rows || []).filter((r) => r && typeof r.id === 'string').slice().sort((a, b) =>
    (vendorRank(a.vendor) - vendorRank(b.vendor))
    || String(a.vendor || '').localeCompare(String(b.vendor || ''))
    || (Number(b.isDefault !== false) - Number(a.isDefault !== false))
    || a.id.localeCompare(b.id))
}

/** 이름에 없는 상태 - 줄이 없으면 그 사유(`emptyText`), 묵은 값이 있으면 나이(`Updated 15m ago`, 마지막 성공값이면 그 글). 계정이 여럿이면 이름을 앞에 붙인다.
 *  색(dim)만으로 묵음을 말하지 않게 하는 글이다. 줄이 없는데 마지막 읽기 뒤에 한도가 리셋된 계정(`state.kind === 'expired'` - 사용량을 모른다)이 있으면
 *  `emptyText` 대신 그 계정의 글(`Unknown, last read 6m ago`)이다 - 고리가 `—` 인 까닭이 "자료 없음" 이 아니라 "리셋 뒤 아직 못 읽음" 이라서다. */
export function usageNote(rows, emptyText = '') {
  const { lines } = sidebarLines(rows)
  if (!lines.length) {
    const unknown = (rows || []).filter((r) => r && r.state && r.state.kind === 'expired')
    if (!unknown.length) return emptyText
    return unknown.map((r) => (unknown.length > 1 ? `${r.title || r.name}: ${r.state.label}` : r.state.label)).join(' · ')
  }
  const named = lines.length > 1
  const notes = []
  for (const r of lines) {
    const note = r.fromLastOk ? (r.state && r.state.note) || 'Showing earlier data' : r.stale ? `Updated ${formatAge(r.ageSeconds)} ago` : ''
    if (note) notes.push(named ? `${r.title || r.name}: ${note}` : note)
  }
  return notes.join(' · ')
}

/* ── Needs you ── */

/** 사람을 기다리는 일의 목록과 수. 게이트 행(권한 요청이 아닌 기다림 + 이미 승인 목록에 있는 것은 뺀다) 뒤에 승인 행이 오고, 수는 행 + 보고 + 시작 전 Task + 계획 +
 *  엔진 요청 + 봇 대화 + 기억 요청 + 조직 메시지 + 그 밖의 결정이다 - 행을 빼면 Inbox 의 수(App 의 `inboxCount`)가 세는 것과 같다. 팀 실행 요청(D472)은 시작 전 Task 안에 들어 있으므로 따로 센다(`teamRuns`) - 나머지만 `plainTasks`. 채팅 엔진의 Del 이 승인을 청한 계획(D652, Inbox 의
 *  Design plans)은 `designPlans`, Nabla 가 만든 엔진 스레드에서 사람의 답을 기다리는 요청(D651 3단계, Inbox 의 Agents waiting for you 의 엔진 줄)은 `engineRequests`,
 *  지시가 사람의 시작 승인을 기다리는 봇 대화(D587, Inbox 의 Bot chats - `features/bot-chats/botChats.js` 의 `waitingBotChats`)는 `botChats`, 잠근 기억을 읽게 해 달라는 요청(D785,
 *  Inbox 의 Locked memory)은 `memoryRequests`, 받는 주인의 허락을 기다리는 조직 메시지(D676, Inbox 의 Messages to allow)는 `orgMessages`, Inbox 의 다섯 카드(하드 스톱 · 검증 기준선 ·
 *  Task 가 아닌 비용 승인 · 깨우기 · 이어받기 - `lib/waitingDecisions.js`)는 `decisions` 다 - 모두 0 이상의 정수만 센다.
 *  봇 대화는 레일의 Inbox 항목이 걷힌 뒤(D660 6) 엔진이 꺼진 동안 셸에서 그 승인을 세는 유일한 자리다 - run 이 아직 없어 게이트 · 승인 행에 들지 않으므로 두 번 세지 않는다. */
export function needsYou({ waitingRuns, approvals, unreadReports = 0, requestedTasks = 0, runRequests = 0, designPlans = 0, engineRequests = 0, botChats = 0, memoryRequests = 0,
  orgMessages = 0, decisions = 0 } = {}) {
  const pending = Array.isArray(approvals) ? approvals : []
  const gates = (Array.isArray(waitingRuns) ? waitingRuns : []).filter((row) =>
    row.reason !== 'awaiting_permission'
    && !pending.some((a) => (a.run_id || a.cli_run_id) === row.run_id && a.node === row.node))
  const rows = [...gates, ...pending.map((a) => ({ run_id: a.run_id, node: a.node, name: a.agent || 'Agent', approval: a }))]
  const inboxCount = unreadReports + requestedTasks
  const teamRuns = Math.min(Math.max(0, runRequests), requestedTasks)     // 시작 전 Task 안에 든 팀 실행 요청 - 합이 어긋나도 음수가 되지 않게
  const counted = (n) => (Number.isInteger(n) && n > 0 ? n : 0)
  const plans = counted(designPlans)
  const engine = counted(engineRequests)
  const bots = counted(botChats)
  const memory = counted(memoryRequests)
  const messages = counted(orgMessages)
  const others = counted(decisions)
  return { rows, inboxCount, unreadReports, teamRuns, plainTasks: requestedTasks - teamRuns, designPlans: plans, engineRequests: engine, botChats: bots, memoryRequests: memory,
    orgMessages: messages, decisions: others, count: rows.length + inboxCount + plans + engine + bots + memory + messages + others }
}

/** 읽지 않은 보고의 수를 말로 - 무엇이 안 읽혔는지까지 말한다. */
export const unreadText = (count) => (count > 0 ? `${count} unread ${count === 1 ? 'report' : 'reports'}` : '')

/** Needs you 항목의 상태 글(툴팁 둘째 줄 · 숨은 설명) - 수는 표지에 있으나 표지는 이름에 섞지 않는다. 읽지 않은 보고(`unread`)는 답을 기다리는 일이 아니라 따로 말한다.
 *  기다리는 것이 없으면 빈 글. */
export const needsYouStatus = (count, unread = 0) => [count > unread ? `${count - unread} waiting for you` : '', unreadText(unread)].filter(Boolean).join(', ')

/* ── 업데이트 ── */

/** `updateBanner(state)` 의 한 판 -> 항목의 그림. 받는 동안은 아이콘의 원 자체가 진행 고리(`progress`)이고, 설치하러 닫는 중(`restarting`)은 닫힌 고리다.
 *  그 밖에는 아이콘이고 `tone`(info · warn · err)이 그 색을 정한다 - 실패만 붉다(D769 - 아이콘에 점을 얹지 않는다). */
export function updateGlyph(view) {
  if (!view) return null
  if (typeof view.progress === 'number') return { mode: 'progress', progress: Math.min(100, Math.max(0, view.progress)), tone: null }
  if (view.restarting) return { mode: 'restarting', progress: null, tone: null }
  return { mode: 'idle', progress: null, tone: ['warn', 'err'].includes(view.tone) ? view.tone : 'info' }
}

/** 업데이트 항목의 상태 글 - 카드의 본문이고, 받는 중이면 고리의 퍼센트를 글로도 싣는다. */
export function updateStatusText(view) {
  if (!view) return ''
  const detail = view.detail || ''
  return typeof view.progress === 'number' ? `${view.progress}% · ${detail}` : detail
}

/* ── 계정 메뉴 ── */

/** 계정 항목의 상태 글(옛 Menu 트리거의 것) - 보조 탭이 열려 있으면 `Runs is open`(지속 상태가 먼저), 받을 판이 있으면 `Update waiting`(알림이 뒤). */
export function menuStatus(aux, updateMark) {
  return [aux && aux.label ? `${aux.label} is open` : '', updateMark === 'dot' ? 'Update waiting' : ''].filter(Boolean).join(' · ')
}

/* ── 숨은 알림 ── */

/** 화면 읽기 프로그램에 알리는 한 줄 - 옛 `Needs you` 수의 `aria-live` 와 절전 방지 표시의 `role="status"` 가 이 한 곳으로 이사했다. 둘 다 없으면 빈 글. */
export function liveText({ needsCount = 0, unread = 0, awake = false } = {}) {
  return [needsYouStatus(needsCount, unread), awake ? 'Keeping PC awake' : ''].filter(Boolean).join('. ')
}
