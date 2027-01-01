// Settings 의 찾기(D879) - 순수 모듈이다(React · api.js 를 부르지 않는다). 낱말로 절과 그 안의 설정 한 줄을 찾고, 고르면 그 절이 열리며 그 줄이 드러난다.
//
// Nabla 가 스스로 그리는 설정은 아래 표가 든다: `[절, 제목, 다른 말, 서는 조건]`. 제목은 화면의 줄이나 묶음 제목과 글자까지 같다 - 그 글로 줄을 찾는다
// (`settingsRow`). 그래서 줄마다 id 를 새로 달지 않는다. 화면의 제목이 바뀌면 tests/surface/test_settings_search.py 가 여기서 알려 준다.
// 엔진 페이지의 설정은 엔진이 제 표로 준다(`nablaSettingsSearch`, runtime/apps/web/src/nabla) - 그 줄에는 이미 id 가 있다.
import { SETTINGS_SECTIONS } from './sections.js'

/** 절마다 사람이 부를 만한 다른 말 */
const SECTION_TERMS = Object.freeze({
  account: 'profile sign in sign out login logout nabla account plan license people members invite',
  appearance: 'theme dark light look colors',
  notifications: 'alerts sound push slack discord webhook',
  privacy: 'sharing problem reports feedback',
  chat: 'composer messages conversation',
  voice: 'microphone dictation speech talk transcription',
  'new-threads': 'default model permission workspace worktree',
  diffs: 'changes code review pull requests',
  'projects-git': 'repository github gitlab branches worktrees commits pull requests source control',
  'scheduled-prompts': 'tasks cron timer automation repeat',
  shortcuts: 'keyboard hotkeys keys keybindings',
  'connect-apps': 'mcp servers integrations connectors plugins tools',
  approvals: 'ask permission allow deny safety',
  spend: 'budget cost money limit billing price',
  'api-keys': 'decision APIs daily limit token credentials openai anthropic google deepseek provider pay per use',
  'agent-access': 'mcp connect assistants remote bots tokens',
  memory: 'remember knowledge notes facts',
  power: 'sleep awake battery',
  browser: 'web tabs cookies search',
  'computer-use': 'mouse keyboard screen apps control',
  connect: 'devices remote phone laptop link pair relay nabla connect',
  maintenance: 'storage clean up disk logs diagnostics',
  about: 'version update help licenses',
})

// 서는 조건 - `owner` 이 PC 의 주인(멤버 앱 · 계정 세션이 아니다) · `local` 이 PC 의 주인 창 · `people` 사람을 더하는 판 · `desktop` 데스크톱 앱 · `mcp` MCP 꾸러미가 있는 판
const ROWS = [
  ['account', 'Nabla Connect', 'account sign in email devices', 'owner'],
  ['account', 'People on this computer', 'members invite roles share team', 'owner people'],
  ['account', 'This browser', 'sign out log out lock'],
  ['appearance', 'Theme', 'dark light system mode colors'],
  ['notifications', 'Notification channels', 'alerts slack discord telegram webhook buzz'],
  ['privacy', 'Problem reports', 'ask first off sharing send'],
  ['privacy', 'Delete all', 'remove problem reports', 'local'],
  ['privacy', 'Privacy policy', 'data'],
  ['shortcuts', 'Open the command palette', 'ctrl k search'],
  ['shortcuts', 'Open quick chat', 'global hotkey window anywhere talk', 'owner desktop'],
  ['approvals', 'Mode', 'approval ask all auto none automatically'],
  ['approvals', 'Wait for an answer', 'approval timeout seconds how long expire'],
  ['approvals', 'Risk categories', 'deletion external sending payments credential use'],
  ['approvals', 'Custom rules', 'approval match tools commands paths'],
  ['spend', 'Daily cap for this data folder (USD)', 'budget limit money per day'],
  ['spend', 'Re-approve when the estimate grows by (%)', 'cost percent ask again'],
  ['spend', 'Approval expires after (hours)', 'cost time'],
  ['spend', 'Nabla session budget (USD)', 'limit cost money'],
  ['spend', 'Day boundary', 'reset time timezone'],
  ['spend', 'Billing declarations', 'subscription pay per use agent'],
  ['spend', 'Move on to the next plan at a limit', 'plans switch account usage limit fallback'],
  ['agent-access', 'Agents in Chat can run teams up to', 'team permission limit full access', 'owner'],
  ['agent-access', 'Message each other', 'agents talk trust assistants', 'owner'],
  ['agent-access', 'Remote MCP', 'claude chatgpt grok gemini muse dots connect address url', 'owner mcp'],
  ['agent-access', 'Connection keys', 'token mcp hermes revoke read write'],
  ['agent-access', 'Personal agent wake', 'webhook events notify hermes', 'owner mcp'],
  ['agent-access', 'Agent identities', 'names terminal agents list', 'owner'],
  ['memory', 'Saved memories', 'export delete database', 'owner'],
  ['memory', 'Search by meaning', 'embeddings model ollama api key semantic', 'owner'],
  ['memory', 'Automatic memory', 'save finished runs chats facts', 'owner'],
  ['memory', 'Save finished runs and chats', 'automatic memory record capture', 'owner'],
  ['memory', 'Pick out key facts', 'automatic memory curator agent decisions', 'owner'],
  ['memory', "Agents' notes", 'core blocks', 'owner'],
  ['power', 'Keep awake while agents work', 'sleep screen battery', 'desktop'],
  ['browser', 'Restore web tabs on start', 'reopen session', 'desktop'],
  ['browser', 'Browsing data', 'clear cookies cache sign-ins history'],
  ['connect', 'Account & relay', 'nabla connect sign in self-hosted', 'owner'],
  ['connect', 'Device name', 'rename computer', 'owner'],
  ['connect', 'Make this computer reachable', 'remote access tunnel online', 'owner'],
  ['connect', 'Allow Remote MCP apps', 'assistants claude chatgpt grok', 'owner'],
  ['connect', 'Require approval for new devices', 'allow deny security', 'owner'],
  ['connect', 'Allow Direct LAN / Tailscale', 'local network port', 'owner'],
  ['connect', 'Prefer direct connections', 'local network lan tailscale relay faster', 'owner'],
  ['connect', 'Your devices', 'phone laptop remove revoke', 'owner'],
  ['connect', 'Authorized remote devices', 'approved phone laptop browser revoke access', 'owner'],
  ['connect', 'Pair a device', 'qr code link phone laptop another computer', 'owner'],
  ['maintenance', 'Usage polling', 'check vendor usage every minute interval', 'desktop'],
  ['maintenance', 'Model & benchmark data', 'refresh daily scores prices', 'desktop'],
  ['about', 'Welcome', 'set up agents first run', 'owner'],
  ['about', 'Version & updates', 'update download release', 'desktop'],
  ['about', 'Guides', 'help documentation manual'],
  ['about', 'Privacy policy', 'data'],
  ['about', 'Terms of service', 'license'],
  ['about', 'Source code', 'github open source'],
  ['about', 'Report a problem', 'bug issue feedback support', 'local'],
  ['about', 'Public issues', 'github'],
].map(([section, title, terms, needs = '']) => Object.freeze({ section, title, terms, needs: needs ? needs.split(' ') : [] }))

/** Nabla 가 스스로 그리는 설정 - `[{ section, title, terms, needs }]` */
export const NABLA_SETTINGS = Object.freeze(ROWS)

const plain = (text) => String(text || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()

/**
 * 찾을 수 있는 것 - 서는 절(`sections`)과 그 안의 줄. `have` 는 갖춘 조건(`owner` · `local` · `people` · `desktop` · `mcp`)이고, `engineRows` 는 엔진이 준 줄(`{ section, id, title, terms, near?, secondary? }`)이다.
 * 절에 없는 줄, 조건이 모자란 줄은 뺀다 - 눌러도 갈 곳이 없는 결과를 보이지 않는다.
 */
export function searchableSettings({ sections, have = [], engineRows = [] }) {
  const titles = new Map(sections.map((s) => [s.id, s.title]))
  const rows = [
    ...sections.map((s) => ({ key: s.id, section: s.id, title: s.title, terms: SECTION_TERMS[s.id] || '', page: true })),
    ...ROWS.filter((row) => row.needs.every((need) => have.includes(need))).map((row) => ({ ...row, key: `${row.section}:${row.title}` })),
    ...engineRows.map((row) => ({ ...row, key: `${row.section}#${row.id}` })),
  ].filter((row) => titles.has(row.section))
  return rows.map((row) => {
    const place = titles.get(row.section)
    const terms = Array.isArray(row.terms) ? row.terms.join(' ') : row.terms
    return { ...row, place, words: { title: plain(row.title), place: plain(place), terms: plain(terms) } }
  })
}

/** 낱말이 모두 든 설정을 가까운 차례로 - 제목이 같은 것, 제목이 그 글로 시작하는 것, 제목에 든 것, 나머지. 같은 자리에서는 절이 먼저다 */
export function searchSettings(query, settings) {
  const text = plain(query)
  if (!text) return []
  const tokens = text.split(' ')
  const found = []
  settings.forEach((row, index) => {
    const { title, place, terms } = row.words
    if (!tokens.every((token) => title.includes(token) || place.includes(token) || terms.includes(token))) return
    const rank = title === text ? 5
      : title.startsWith(text) ? 4
        : ` ${title}`.includes(` ${text}`) ? 3
          : tokens.every((token) => title.includes(token)) ? 2
            : ` ${terms}`.includes(` ${text}`) ? 1 : 0
    found.push({ row, index, rank })
  })
  return found
    .sort((a, b) => Number(!!a.row.secondary) - Number(!!b.row.secondary) || b.rank - a.rank || Number(!!b.row.page) - Number(!!a.row.page) || a.index - b.index)
    .map(({ row }) => row)
}

const clean = (text) => String(text || '').replace(/\s+/g, ' ').trim()

/**
 * 고른 설정이 서 있는 자리 - 엔진의 줄은 id(없으면 `near`), Nabla 의 줄은 제목 글로 찾는다. 줄이면 그 줄 전체, 묶음 제목이면 그 제목이다. 아직 없으면 null.
 * `near` 는 `late` 일 때만 쓴다 - 지금 서지 않는 줄(컴퓨터를 고르기 전의 받아쓰기 모델처럼)은 그 줄이 설 묶음을 대신 보인다.
 */
export function settingsRow(root, row, { late = false } = {}) {
  if (!root || row.page) return null
  if (row.id) {
    const at = (id) => (id ? root.querySelector(`[id="${id}"]`) : null)
    return at(row.id) || (late ? at(row.near) : null)
  }
  const wanted = clean(row.title)
  const heads = [...root.querySelectorAll('.settings-row-title, h2, h3')].filter((el) => !el.closest('[data-nabla-runtime]'))
  const head = heads.find((el) => clean(el.textContent) === wanted) || heads.find((el) => clean(el.textContent).startsWith(`${wanted} `))
  return head ? head.closest('.settings-row') || head : null
}

/** 그 줄이 엔진 묶음(`near`)의 접힌 "Advanced" 안에 있으면 펼친다 - 펼쳤으면 true. 엔진의 찾기가 제 화면에서 하는 일과 같다(AdvancedSettings.tsx) */
export function openFold(root, row) {
  const group = row.folded && root ? root.querySelector(`[id="${row.near}"]`) : null
  const fold = group && [...group.querySelectorAll('button[aria-expanded="false"]')].find((el) => clean(el.textContent) === 'Advanced')
  fold?.click()
  return Boolean(fold)
}

/** 설정의 표가 가리키는 절이 모두 실제 절인가 - 시험이 부른다 */
export const strayRows = () => ROWS.filter((row) => !SETTINGS_SECTIONS.some((s) => s.id === row.section))
