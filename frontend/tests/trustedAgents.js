// 같은 주인의 에이전트끼리 오간 메시지 · 믿는 에이전트 정책(D741)의 스텁과 화면 열기 - trusted-agents.spec.js(동작)와 trusted-agents-capture.spec.js(그림)가 같이 쓴다.
// 개요 · 연결 · 활동 · 정책 모두 page.route 의 가짜다 - 실제 연결 · 메일함 · 정책 파일은 건드리지 않는다.
import { expect } from '@playwright/test'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, ROSTER, STATUSES, stubTeams } from './agentHubFixtures.js'
import { railItem } from './frame.js'

const MINUTE = 60_000
const ago = (ms) => new Date(Date.now() - ms).toISOString()
const agent = (connection, name, service = connection) => ({ address: `pa:${connection}`, kind: 'agent', connection, name, service })

export const GROK = { id: 'grok-bot', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', max_permission: 'plan',
  last_report_at: null, registered: true }

/** Grok Bot 이 보내고 받은 메시지 - 서버의 `GET /api/network/activity?connection=grok-bot` 꼴(최근 것부터). 넷째 줄의 받는 이는 이름이 없다(지워진 연결) */
export function grokActivity() {
  return { connection: 'grok-bot', total: 4, items: [
    { kind: 'sent', id: 'msg_two', at: ago(2 * MINUTE), thread_id: 'thr_launch', text: 'Can one of you check the launch copy?',
      to: [{ ...agent('dot', 'Dots'), state: 'delivered' }, { ...agent('claude-duet', 'Claude Duet'), state: 'read' }] },
    { kind: 'received', id: 'msg_muse', at: ago(5 * MINUTE), text: 'The draft is ready', state: 'read', from: agent('muse', 'Muse') },
    { kind: 'sent', id: 'msg_four', at: ago(9 * MINUTE), thread_id: 'thr_sync', text: 'Sync at noon',
      to: [agent('hermes-jason', 'Jason', 'hermes'), agent('codex-desk', 'Codex desk', null), agent('muse', 'Muse'), agent('dot', 'Dots')]
        .map((who) => ({ ...who, state: 'delivered' })) },
    { kind: 'sent', id: 'msg_gone', at: ago(12 * MINUTE), thread_id: null, text: '',
      to: [{ address: 'pa:old-bot', kind: 'agent', connection: 'old-bot', name: '', service: null, state: 'expired' }] },
  ] }
}

/** grokActivity 의 줄 글(최근 것부터) */
export const GROK_LINES = ['Sent message to Dots and Claude Duet', 'Message from Muse', 'Sent message to Jason, Codex desk, Muse and 1 more',
  'Sent message to another agent']

/** 활동 묶음의 다른 읽기는 비운다(이 인스턴스의 대화 · Task 가 줄 수를 흔들지 않게). `network` 가 null 이면 활동 읽기가 500 이다. 부른 활동 URL 을 돌려준다 */
export async function stubActivity(page, { network = grokActivity() } = {}) {
  const urls = []
  await page.route('**/api/network/activity*', (r) => {
    const url = new URL(r.request().url())
    urls.push(url.pathname + url.search)
    return network ? r.fulfill({ json: network }) : r.fulfill({ status: 500, json: { detail: 'down' } })
  })
  await page.route((url) => url.pathname === '/api/chat/sessions', (r) => r.fulfill({ json: { sessions: [] } }))
  await page.route('**/api/tasks?*', (r) => r.fulfill({ json: { tasks: [] } }))
  await page.route('**/api/inbox/reports?*', (r) => r.fulfill({ json: { reports: [] } }))
  await page.route('**/api/session-state', (r) => r.fulfill({ json: { sessions: {} } }))
  return urls
}

/** Agent Hub 의 홈에서 Grok Bot 카드의 ⋯ › Open agent page - 클라우드 카드를 누르면 연결 창이 열리고, 상세는 이 메뉴가 연다 */
export async function openPage(page) {
  const card = page.locator('[data-testid="personal-agent-card"][data-personal-agent="grok-bot"]')
  await expect(card).toBeVisible({ timeout: 30_000 })
  await card.hover()
  await card.getByRole('button', { name: 'More actions', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Open agent page', exact: true }).click()
  const detail = page.getByTestId('personal-agent-detail')
  await expect(detail.getByRole('heading', { name: 'Grok Bot', level: 1 })).toBeVisible()
  return detail
}

/** 스텁을 걸고 Grok Bot 의 상세를 연다. `connections` 는 연결 API 의 가짜 꼴이다 */
export async function openGrokPage(page, { network, connections = CONNECTIONS } = {}) {
  await page.setViewportSize({ width: 1400, height: 1000 })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, personalAgents: [GROK], connections })
  await stubTeams(page, [])
  const urls = await stubActivity(page, { network })
  await openAgents(page)
  return { detail: await openPage(page), urls }
}

/** 믿는 에이전트 정책의 가짜 - `refuseOn` 이면 켜는 저장을 서버처럼 403 `needs: "session"` 으로 거절하고, `failFirst`(fulfill 답)가 있으면 첫 저장만 그 답으로
 * 실패시킨다. 저장 본문은 `state.puts` 에 남는다 */
export async function stubTrust(page, { doc = { auto_handoffs: true, open_messages: true, scope: 'owner', updated_at: null }, refuseOn = false, failFirst = null } = {}) {
  const state = { doc, puts: [] }
  let failing = failFirst
  await page.route('**/api/agent-trust', async (route) => {
    const request = route.request()
    if (request.method() === 'GET') return route.fulfill({ json: state.doc })
    const body = request.postDataJSON()
    state.puts.push(body)
    if (failing) {
      const answer = failing
      failing = null
      return route.fulfill(answer)
    }
    if (refuseOn && Object.values(body).includes(true)) {
      return route.fulfill({ status: 403, json: { detail: "Turning this on needs this PC's browser", needs: 'session' } })
    }
    const { unreadable: _gone, ...kept } = state.doc
    state.doc = { ...kept, ...body, updated_at: new Date().toISOString() }
    return route.fulfill({ json: state.doc })
  })
  return state
}

/** Settings › Agent access 를 열고 믿는 에이전트 묶음을 돌려준다 */
export async function openAgentAccess(page) {
  await page.goto('/')
  await railItem(page, 'Settings').click()
  await page.getByTestId('settings-nav-agent-access').click()
  const dialog = page.getByRole('dialog', { name: 'Settings' })
  const group = dialog.getByTestId('settings-agent-trust')
  await expect(group).toBeVisible()
  return group
}
