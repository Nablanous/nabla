// 에이전트 handoff 카드의 순수 판정 한 곳 — 서버 기록(`GET /api/agent-handoffs` 의 줄) → 카드가 그리는 꼴 · 단계 · 제목 · 근거 칩 · 승인 본문.
// React · api.js 를 부르지 않아 node 에서 그대로 돈다(tests/surface/test_handoff_relay_logic.py). 카드 화면은 frontend/tests/inbox-run-handoff.spec.js 가 브라우저로 재고,
// tests/surface/test_live_usage_refresh.py 는 이 모듈을 가짜로 바꿔 끼운다. 서버 문서는 어떤 칸이 빠져도 던지지 않게 읽는다.
// 카드의 자리는 Inbox 하나다(D654) - run 이 청한 것(D568)과 대화가 청한 것(Nabla 의 Chat 화면이 있던 때의 Del, TUI 의 Del)이 같은 구역에 선다.
// 대화 옆 칸(side chat, D604)과 그 중계는 서버에서도 걷었다(D651 3단계) - 그 칸을 청한 옛 기록은 까닭과 Cancel 만, 이미 열렸던 칸은 끝난 것으로 읽는다.
// 화면 글은 영어다(UI 문구 규칙 C13) — 사용자의 언어로 쓴 것은 요청자(Del)의 사유 · 과제이고 카드는 그것을 데이터로 그린다.
const text = (v) => (typeof v === 'string' ? v : '')
const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const plain = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : null)

/** 서버 기록 → 카드의 줄. 모르는 권한 모드는 `default` 로 읽는다(넓은 쪽으로 틀리지 않는다 — 경고 글은 `bypass` 일 때만이다). */
export function handoffRow(raw) {
  const doc = plain(raw) || {}
  const term = plain(doc.terminal)
  return {
    id: text(doc.id), target: text(doc.target), task: text(doc.task), taskKind: text(doc.task_kind), reason: text(doc.reason),
    cwd: text(doc.cwd), cwdUsed: text(doc.cwd_used), mode: doc.permission_mode === 'bypass' ? 'bypass' : 'default',
    state: text(doc.state), createdAt: text(doc.created_at), expiresAt: text(doc.expires_at), failure: text(doc.failure_text),
    note: text(doc.note), chatId: text(plain(doc.origin)?.chat_id), requestedBy: text(doc.requested_by),
    originKind: plain(doc.origin)?.kind === 'run' ? 'run' : 'chat', runId: text(plain(doc.origin)?.run_id),
    terminal: term && text(term.id) ? { id: term.id, alive: term.alive === true } : null,
    route: plain(doc.route) || {},
    surface: doc.surface === 'chat' ? 'chat' : 'terminal', sideChat: text(doc.side_chat),
  }
}

export const handoffRows = (raw) => (Array.isArray(raw) ? raw.map(handoffRow).filter((row) => row.id) : [])

/** 카드의 단계 — 서버 상태에 터미널이 살아 있는지와 만료 시각(읽은 뒤에 지났을 수 있다)을 얹는다. 실패한 기록도 다시 승인되므로 대기 기록과 같은 시각에 만료된다(서버의 `_settle` 과 같다).
 *  도는 것은 살아 있는 터미널뿐이다 - 옛 대화 옆 칸(D604)으로 넘긴 기록은 그 칸이 없어졌으므로 끝난 것이다. */
export function stageOf(row, now = Date.now()) {
  if (row.state === 'pending' || row.state === 'failed') {
    const at = Date.parse(row.expiresAt)
    return Number.isFinite(at) && at <= now ? 'expired' : row.state
  }
  if (row.state === 'started') return row.terminal?.alive ? 'running' : 'ended'
  return ['starting', 'failed', 'cancelled', 'expired'].includes(row.state) ? row.state : 'unknown'
}

/** 사람이 아직 할 일이 있는 단계 — 대기 · 띄우는 중 · 실패(Try again). */
export const isOpenStage = (stage) => stage === 'pending' || stage === 'starting' || stage === 'failed'

const TITLES = {
  pending: (name) => `Continue this task with ${name}?`,
  starting: (name) => `Starting ${name}`,
  running: (name) => `${name} is working on this task`,
  ended: (name) => `${name} has stopped`,
  failed: (name) => `${name} could not start`,
  cancelled: (name) => `You cancelled the handoff to ${name}`,
  expired: (name) => `The handoff to ${name} expired`,
  unknown: (name) => `Handoff to ${name}`,
}
export const titleOf = (stage, name) => (TITLES[stage] || TITLES.unknown)(name || 'this agent')

/** 요청자 한 줄 — `agent:del` 은 Del, 그 밖의 에이전트는 이름 풀이(`agentName`)를 지난다. */
export function requesterName(row, agentName = (id) => id) {
  const [kind, ident] = text(row.requestedBy).split(':')
  if (kind !== 'agent' || !ident) return ''     // `person` — 사람이 직접 넘겼다. 요청자 줄이 없다
  return ident === 'del' || ident === 'nabla' ? 'Del' : agentName(ident)
}

const skillName = (skill) => text(skill).replace(/\.md$/, '')

/**
 * 근거 줄의 항목 — 라우터가 낸 근거(벤치마크 · Nabla 실측 결과 · 순위)와 전문성 카드(자기 지침 · 공개 스킬). 못 잰 것은 항목이 없다 — 0 이 아니다.
 * 수치의 출처 · 시점 · 그 점수를 낸 모델은 항목의 툴팁(`title`)이 말한다.
 */
export function evidenceChips(route) {
  const r = plain(route) || {}
  const chips = []
  const bench = plain(r.benchmark)
  if (bench && num(bench.score) !== null && text(bench.metric)) {
    const title = [`Benchmark ${bench.metric}: ${bench.score}`, text(bench.source) && `source ${bench.source}`,
      text(bench.as_of) && `as of ${bench.as_of}`, text(r.model) && `model ${r.model}`].filter(Boolean).join(' · ')
    chips.push({ kind: 'benchmark', text: `${bench.metric} ${bench.score}`, title })
  }
  const seen = plain(r.outcomes)
  if (seen && num(seen.n) > 0) {
    const clean = num(seen.first_review_clean)
    chips.push({ kind: 'outcomes', text: clean === null ? `${seen.n} runs in Nabla` : `${seen.n} runs in Nabla · ${Math.round(clean * 100)}% clean`,
      title: 'Results of this agent in Nabla for this kind of task' })
  }
  if (num(r.rank) !== null && num(r.ranked) > 0) {
    chips.push({ kind: 'rank', text: `#${r.rank} of ${r.ranked} for ${text(r.task_kind) || 'this task'}`, title: 'Order in the route ranking' })
  }
  const spec = plain(r.specialty)
  if (spec?.instructions) chips.push({ kind: 'instructions', text: 'Own instructions', title: 'This agent carries its own instructions' })
  for (const skill of (Array.isArray(spec?.skills) ? spec.skills : []).slice(0, 3)) {
    if (skillName(skill)) chips.push({ kind: 'skill', text: skillName(skill), title: `Skill ${skillName(skill)}` })
  }
  if (text(r.unranked)) chips.push({ kind: 'unranked', text: 'Not ranked', title: r.unranked })
  return chips
}

export const folderWord = (cwd) => text(cwd) || 'A new scratch folder'

/** 승인 본문 — 사람이 고른 폴더(비면 null — 스크래치)와 처음 크기(있을 때만). */
export function approveBody(cwd, size = {}) {
  const body = { cwd: text(cwd).trim() || null }
  if (Number.isInteger(size.cols) && size.cols > 0) body.cols = size.cols
  if (Number.isInteger(size.rows) && size.rows > 0) body.rows = size.rows
  return body
}

const byAge = (a, b) => (a.createdAt < b.createdAt ? -1 : a.createdAt > b.createdAt ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0)

/** Inbox 의 카드 줄 — run 이 청한 것(D568)과 대화가 청한 것 모두, 오래된 것이 위(먼저 온 요청부터 결정한다). */
export const inboxRows = (rows) => [...rows].sort(byAge)

/** Inbox 탭의 수에 더하는 값 — 서버 줄들에서 사람의 결정을 기다리는(대기이고 만료되지 않은) 요청 수. 앱 연결 요청과 같은 셈이다. */
export const waitingHandoffs = (raw, now = Date.now()) => handoffRows(raw).filter((row) => stageOf(row, now) === 'pending').length

/** 대화 칸(`surface: chat`)의 요청인가 - Approve 가 옆 대화 칸(side chat)을 여는 요청이었다. 그 칸은 Nabla 의 Chat 화면과 함께(D654), 서버의 칸 · 중계는
 *  D651 3단계에 걷었으므로 Inbox 는 이 요청을 승인하지 않고 까닭과 Cancel 만 낸다(서버도 Approve 를 409 로 거절한다) */
export const opensSideChat = (row) => row?.surface === 'chat'
