// DeepSeek 을 처음 잇는 PC 의 가짜(스펙이 아니다) - Providers 화면(deepseek-harness.spec.js)과 Chat 의 연결 카드가 여는 창(connect-provider.spec.js)이 같이 쓴다.
import { expect } from './nablaTest.js'
import { CATALOG, KEYS, ROSTER, STATUSES, stubConnect } from './settingsConnectFixtures.js'
import { stubSetup } from './setup-terminal.js'

export const FAKE_KEY = 'sk-TEST-only-not-a-real-key-88d0'
export const INSTALL = 'npm install -g @deepseek-ai/dsh'
const SITE = 'https://github.com/deepseek-ai/deepseek-harness'
const DSH = { id: 'dsh', name: 'DeepSeek', location: 'Windows', distro: null, binary: 'dsh', path: 'C:/tools/dsh.cmd', agent_id: null, website: SITE,
  enabled: false, default: false, works_in: 'chat_only', agents: [] }
const AGENT = { id: 'deepseek', name: 'DeepSeek', harness_id: 'dsh', runtime: 'cli', enabled: true }
const keysWith = (configured) => ({ ...KEYS, keys: KEYS.keys.map((row) => (row.env === 'DEEPSEEK_API_KEY'
  ? { ...row, configured, source: configured ? 'keyring' : null, masked: null, models: ['deepseek-api'] } : row)) })

/** 이 PC 의 판 하나 - `installed` 를 바꾸면 다음 설치 표가 그것을 싣고, 켜기가 등록을 만든다. `accepts` 가 거짓이면 공급자가 그 키를 받지 않는다 */
export async function computer(page, { installed = false, keySaved = false, added = false, accepts = true } = {}) {
  const pc = { installed: installed || added, added, accepts, checks: 0 }
  const catalog = () => ({ ...CATALOG, installed: pc.installed ? [...CATALOG.installed, { ...DSH, agent_id: pc.added ? 'deepseek' : null, enabled: pc.added }] : CATALOG.installed,
    available: pc.installed ? CATALOG.available.filter((row) => row.id !== 'dsh') : CATALOG.available })
  const { writes, state } = await stubConnect(page, {
    keys: keysWith(keySaved),
    statuses: { ...STATUSES, deepseek: { id: 'deepseek', installed: true, logged_in: keySaved, login_available: false,
      snapshot: { auth: { status: keySaved ? 'authenticated' : 'unauthenticated', source: 'harness_key' } } } },
    onWrite: ({ method, path, body, state: s }) => {
      if (method === 'PUT' && path === '/api/settings/api-keys') {
        const [[name, value]] = Object.entries(body.keys)
        s.keys.keys = s.keys.keys.map((row) => (row.env === name ? { ...row, configured: Boolean(value), source: value ? 'keyring' : null } : row))
        const saved = Boolean(value)
        s.statuses.deepseek = { ...s.statuses.deepseek, logged_in: saved, snapshot: { auth: { status: saved ? 'authenticated' : 'unauthenticated', source: 'harness_key' } } }
        return { json: { ok: true, changed: [name], keys: s.keys.keys, secure_storage: s.keys.secure_storage } }
      }
      if (method === 'PUT' && path === '/api/agent-catalog/dsh/enabled') {
        pc.added = body.enabled
        return { json: catalog() }
      }
      return null
    },
  })
  await page.route(/\/api\/agent-catalog(\?.*)?$/, (route) => route.fulfill({ json: catalog() }))
  await page.route(/\/api\/registry\/roster(\?.*)?$/, (route) => route.fulfill({ json: pc.added ? [...ROSTER, AGENT] : ROSTER }))
  await page.route('**/api/registry/providers/deepseek/models*', (route) => {
    pc.checks += 1
    return route.fulfill({ json: pc.accepts ? { ok: true, models: ['deepseek-v4-pro'], error: null } : { ok: false, models: [], error: 'api 401' } })
  })
  const setup = await stubSetup(page, { offers: { dsh: { harness_id: 'dsh', name: 'DeepSeek', install: INSTALL } } })
  const turnedOn = () => writes.filter((w) => w.path === '/api/agent-catalog/dsh/enabled').map((w) => w.body)
  return { pc, setup, state, writes, turnedOn }
}

/** 엔진이 시작해 본 DeepSeek 이 실린 `GET /api/engine/engines` 의 답 - `instance` 가 그 결과이고(기본은 된다), `refusal` 은 Nabla 가 아는 까닭이다 */
export const inChat = (instance = {}, refusal = null) => ({ engine: { state: 'ready', code: null, message: null }, runningKnown: true, keepAwake: null, appliedRevision: 'r1',
  engines: [{ instanceId: 'hub-deepseek', driver: 'acpRegistry', account: 'harness', name: 'DeepSeek', useInChat: true, enabled: refusal === null, agents: ['deepseek'], engineOnly: false,
    ...(refusal ? { refusal } : {}), instance: { instanceId: 'hub-deepseek', driver: 'acpRegistry', kind: 'harness', displayName: 'DeepSeek', enabled: refusal === null, installed: true, version: '0.3.0',
      status: 'ready', message: null, auth: 'unknown', authEnded: false, authLabel: null, signInInChat: false, running: false, listed: true, pendingEnabled: null, ...instance } }],
  agents: { deepseek: { instanceId: 'hub-deepseek', driver: 'acpRegistry', account: 'harness', refusal, live: true, useInChat: true } } })

export async function install(box, { pc, setup }) {
  const card = box.getByTestId('install-card')
  await card.getByText('Command', { exact: true }).click()
  await expect(card.getByTestId('install-command')).toContainText(INSTALL)          // 누르기 전에 명령이 그대로 보인다
  expect(setup.opened).toEqual([])
  await card.getByTestId('install-run').click()
  await expect.poll(() => setup.opened.map((o) => [o.id, o.body.action])).toEqual([['dsh', 'install']])
  await expect.poll(() => Boolean(setup.ws)).toBe(true)
  pc.installed = true
  setup.versions.dsh = '0.3.0'
  setup.exit(0)
}

export async function saveKey(box, value = FAKE_KEY) {
  const input = box.getByTestId('key-input')
  await expect(input).toBeFocused()
  await input.fill(value)
  await box.getByTestId('key-save').click()
}
