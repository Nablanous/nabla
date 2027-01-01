// 본인의 다른 컴퓨터(D883)를 재는 스펙의 공용 가짜 - 스펙 파일이 아니다. 이 PC(`Office PC`)와 같은 계정의 `Laptop` 하나, 그리고 이 PC 의 백엔드가 그 컴퓨터에서 받아 온
// 답(`/api/computers/dev_laptop/api/**`)을 `page.route` 로 답한다.
import { stubAgentsTab } from './agentsTab.js'
import { CATALOG } from './settingsConnectFixtures.js'

const CODEX = { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', enabled: true, engine: { model_id: 'codex' }, agent_class: 'base' }
const HERE = { device_id: 'dev_self', name: 'Office PC', engine_environment_id: 'env-self', relay_online: true, host_enabled: true }
export const LAPTOP = { device_id: 'dev_laptop', name: 'Laptop', engine_environment_id: 'env-laptop', connected: true, online: true }
export const PAGE = 'https://auth.openai.com/codex/device'
export const account = (id, harness, extra = {}) => ({ id, harness, name: id, title: id, account: false, enabled: true, wsl: null, sign_in: { signs_out: harness === 'codex' },
  ...extra, status: { installed: true, logged_in: true, ...extra.status } })
export const ACCOUNTS = [
  account('claude', 'claude', { status: { email: 'demo@example.com' } }),
  account('codex', 'codex', { status: { logged_in: false } }),
  account('codex-work', 'codex', { account: true, name: 'Codex (Work)', title: 'Work' }),
  account('opencode', 'opencode', { sign_in: null, status: { logged_in: false } }),
  account('kimi', 'kimi', { enabled: false }),
]
// 그 컴퓨터가 카드와 New agent 창에 고르게 하는 것(`GET /new-agents`, D886) - 이 PC 의 목록(Codex 하나)과 다르다
export const OFFERED = {
  bases: [{ id: 'claude', name: 'Claude Code', runtime: 'cli', harness_id: 'claude', engine: { model_id: 'claude-code' } }],
  models: [{ id: 'claude-code', interface: 'cli', provider: 'anthropic', cli_model: 'claude-opus-5-5', submodels: ['claude-opus-5-5'] }],
  installed: [], connectable: [], keys: [], faces: {}, statuses: { claude: { installed: true, logged_in: true } },
}
const view = (extra = {}) => ({ attempt: 'x', agent_id: '', stage: 'starting', detail: '', url: null, code: null, paste: false, rejected: false, ...extra })

/** 이 PC 와 다른 컴퓨터 하나. `away.next` 는 로그인 물음에 줄 답, `away.saved` 는 그 컴퓨터에 이미 있는 에이전트를 물을 때 줄 답이고 `away.asked` 는 그 컴퓨터에 간 부탁이다 */
export async function twoComputers(page, { devices = [LAPTOP], accounts = ACCOUNTS, next = {}, offered = OFFERED } = {}) {
  const away = { accounts, next, offered, saved: null, asked: [], refuse: null }
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true } } })
  await page.route((url) => url.pathname === '/api/agent-catalog', (route) => route.fulfill({ json: CATALOG }))
  await page.route('**/api/connect/status', (route) => route.fulfill({ json: { signed_in: true, account: { email: 'demo@example.com' }, this_device: HERE } }))
  await page.route('**/api/connect/devices', (route) => route.fulfill({ json: { devices } }))
  await page.route('**/api/connect/devices/*/connect', (route) => route.fulfill({ json: { status: 'approval_required', verification_code: '4821', approval_id: 'a1' } }))
  await page.route('**/api/computers/dev_laptop/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.split('/api/').at(-1)
    if (path === 'chat-cards/waiting') return route.fulfill({ json: { cards: [], requests: [], routines: [], others: {} } })    // 앱이 Inbox 의 수를 스스로 센다(D919) - 화면이 한 부탁이 아니다
    away.asked.push([request.method(), path, request.postDataJSON()])
    const refuse = typeof away.refuse === 'function' ? away.refuse(request.method(), path) : away.refuse
    if (refuse) return route.fulfill({ status: refuse.status, json: { detail: refuse.detail, code: refuse.code } })
    if (path === 'provider-accounts') return route.fulfill({ json: { accounts: away.accounts } })
    if (path === 'new-agents' && request.method() === 'GET') return route.fulfill({ json: away.offered })
    if (path === 'new-agents/check') return route.fulfill(away.saved ? { json: away.saved } : { status: 404, json: { detail: 'Agent not found' } })
    if (path === 'new-agents') return route.fulfill({ status: 201, json: { agentId: request.postDataJSON().agent.id, instanceId: `nabla-${request.postDataJSON().agent.id}`, enabled: true, refusal: null } })
    if (request.method() === 'DELETE') return route.fulfill({ json: view({ stage: 'ended' }) })
    return route.fulfill({ json: view(away.next) })
  })
  return away
}

export const starts = (away) => away.asked.filter(([method, path]) => method === 'POST' && path === 'provider-sign-ins').map(([, , body]) => body)
export const newAgents = (away) => away.asked.filter(([method, path]) => method === 'POST' && path === 'new-agents').map(([, , body]) => body)
export const ends = (away) => away.asked.filter(([method]) => method === 'DELETE').map(([, path]) => path.split('/').at(-1))
export const pick = (other, id) => other.getByTestId(`connect-pick-${id}`).getByRole('button').first().click()
