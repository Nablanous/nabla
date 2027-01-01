// Settings › Connections 의 순수 판정 — 화면(ConnectSettings · 세 창)은 그리기만 한다. React 도 document 도 부르지 않는다(노드 시험이 표로 잰다,
// frontend/tests/settings-connect-model.spec.js - Playwright 가 node 에서 이 모듈을 그대로 부른다).
//
// 사실의 출처는 서버의 기존 라우트다(새 라우트 없음 — backend/settings_connect.py 머리말):
//   구독      GET /api/agent-catalog(설치 · 등록 · `logins` = 공식 로그인 명령의 고정 표) + 로스터(`harness_id`) + GET /api/registry/roster/{id}/status
//   API 키    GET /api/settings/api-keys(출처 `keyring` · `file` · `env` 와 `secure_storage`) — 값은 오지 않는다
//   개인 에이전트 GET /api/connections(연결 문서와 `remote_mcp`) + GET /api/connections/{id}/key(발급 · 회전 시각뿐)
// 이 모듈이 짓는 것은 화면의 글과 단계뿐이다. 명령은 서버의 표에서 오고(실행도 서버의 표만 한다), 원격 MCP 주소는 서버가 설정에서 읽은 것만 쓴다 —
// 없으면 "설정 안 됨" 이고 주소를 짓지 않는다.
import { botService, oauthReady } from '../../../lib/botServices.js'
import { accountBlockProblem, isSpecialized, statusWord } from '../../../lib/agentCard.js'
import { IDLE_HINT, accountProblem, accountsOf, billingUrl, rowFor } from '../../../lib/usageBar.js'
import { terminalOnly } from '../../../lib/orchestration.js'
import { accountEnvName } from '../../accounts/accountDraft.js'
import { authTag, engineOnlyAgents, engineStateWord, enginesOf, isBaseProvider, teamsOnlyLine } from '../chatEngines.js'

const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

// ── 구독 ─────────────────────────────────────────────────────────────────
// 화면의 순서다. `harness` 는 하네스 카탈로그 id(로그인 명령은 서버 `logins[harness]`), `tool` 은 단계 글의 도구 이름, `signIn` 은 로그인 창에서 할 일 한 줄.
// 방식(`method`): browser — CLI 의 로그인이 브라우저를 연다 · cli — CLI 의 안내를 따른다 · unsupported — 공식으로 붙일 길이 없다(우회로를 짓지 않는다).
// `ready` 는 `Signed in` 대신 쓰는 낱말이다 - OpenCode 는 로그인 없이도 된다(제 컴퓨터의 모델, 환경 변수의 키). 그 확인은 쓸 모델이 있는가를 묻는다.
// `key` 는 로그인 대신 API 키로 도는 하네스의 키 이름이다(D880, 서버 `harness_acp`) - 그 키의 줄은 따로 서지 않고 이 줄 안에 든다. 키가 저장됐다는 것은 맞는 키라는 말이 아니다.
export const SUBSCRIPTIONS = Object.freeze([
  { id: 'claude', name: 'Claude', harness: 'claude', tool: 'Claude Code', method: 'browser',
    blurb: 'Your Claude plan through Claude Code',
    signIn: 'Your browser opens to sign in. If it shows a code, paste it into the sign-in window.' },
  { id: 'chatgpt', name: 'ChatGPT', harness: 'codex', tool: 'Codex', method: 'browser',
    blurb: 'Your ChatGPT plan through Codex',
    signIn: 'Your browser opens to sign in with your ChatGPT account.',
    deviceNote: 'Turn on device code sign-in in ChatGPT security settings first.' },
  { id: 'grok', name: 'Grok Build', harness: 'grok', tool: 'Grok Build', method: 'cli',
    blurb: 'Your Grok or Cursor plan',
    signIn: 'Follow the sign-in steps in the window.' },
  { id: 'copilot', name: 'GitHub Copilot', harness: 'copilot', tool: 'Copilot CLI', method: 'browser',
    blurb: 'Your Copilot plan through Copilot CLI',
    signIn: 'Your browser opens to sign in with your GitHub account.' },
  { id: 'kimi', name: 'Kimi Code', harness: 'kimi', tool: 'Kimi Code', method: 'browser',
    blurb: 'Your Kimi account through Kimi Code',
    signIn: 'Your browser opens to authorize your Kimi account.' },
  { id: 'deepseek', name: 'DeepSeek', harness: 'dsh', tool: 'DeepSeek Harness', method: 'key', key: 'DEEPSEEK_API_KEY',
    blurb: 'Your DeepSeek API key through DeepSeek Harness', ready: 'API key saved' },
  { id: 'muse', name: 'Muse', harness: null, tool: null, method: 'unsupported',
    blurb: 'No supported sign-in for a Muse plan',
    why: 'Nabla has no supported way to use a Muse plan. Connect Muse as a bot below.' },
  { id: 'cursor', name: 'Cursor', harness: 'cursor', tool: 'Cursor CLI', method: 'browser',
    blurb: 'Your Cursor plan through the Cursor CLI',
    signIn: 'Your browser opens to sign in to Cursor.' },
  { id: 'antigravity', name: 'Antigravity', harness: 'antigravity', tool: 'Antigravity', method: 'browser',
    blurb: 'Your Google account through Antigravity',
    signIn: 'Your browser opens to sign in with your Google account. Paste the code it shows into the sign-in window.' },
  { id: 'opencode', name: 'OpenCode', harness: 'opencode', tool: 'OpenCode', method: 'cli',
    blurb: 'The models you set up in OpenCode', ready: 'Ready to use',
    signIn: 'Pick a provider in the window and follow its sign-in. OpenCode keeps what it receives.' },
  { id: 'hermes', name: 'Hermes', harness: 'hermes', tool: 'Hermes', method: 'cli',
    blurb: 'Nous Portal and provider sign-ins kept by Hermes',
    signIn: 'Pick a provider in the window and follow its sign-in.' },
  // D699 6(명세 8.5 D14) - 서버의 공식 로그인 표(`agent_installers.LOGIN_COMMANDS`)에 `devin auth login` 이 있다(2026-10-29 문서 확인). Gemini 는 그 표에 명령이 없어 줄이 없다
  { id: 'devin', name: 'Devin', harness: 'devin', tool: 'Devin CLI', method: 'browser',
    blurb: 'Your Devin account through the Devin CLI',
    signIn: 'Your browser opens to sign in to Devin.' },
])

/** 로그인 없이도 되는 CLI 인가 - 쓸 수 있다는 답을 로그인됐다고 말하지 않는다 */
export const readyWithoutSignIn = (harness) => SUBSCRIPTIONS.some((s) => s.ready && s.harness === harness)

// 어디서 도는가(D862) - 값은 서버가 잰 것(`harness_catalog.works_in_table`)이고 여기는 그 낱말뿐이다. 루틴은 여기서 약속하지 않는다 - 벤더의 플랜이 막는 앱이 있다(D863 6)
const WORKS_IN = Object.freeze({ chat: 'Chat and teams', chat_only: 'Chat', teams: 'Teams', terminal: 'Teams, in a terminal' })
export const worksInText = (value) => own(WORKS_IN, value) || ''
/** Chat 에서 도는가 - 첫 설정이 먼저 권하는 것이다 */
export const worksInChat = (value) => value === 'chat' || value === 'chat_only'

const rosterRows = (roster) => (Array.isArray(roster) ? roster : (roster?.agents || []))
const wslOf = (a) => a?.engine?.wsl_distro || a?.wsl_distro || null
const isWslAgent = (a) => Boolean(wslOf(a))
const text = (value) => (typeof value === 'string' ? value : '')

// 같은 CLI 에 둘째 · 셋째 계정을 들일 수 있는 하네스(D173 · D721) - 서버 `accounts.store.ADVERTISED`(`ENV_NAMES`)와 같다. 계정은 이 PC 의 등록만이다(WSL 은 없다)
export const ACCOUNT_HARNESSES = Object.freeze(['claude', 'codex', 'kimi'])

// 서버의 WSL 검사 오류는 해당 배포판에만 해당한다. 다른 오류는 검사 범위를 알 수 없다.
export function catalogScopeChecked(catalog, distro = null) {
  const distros = Array.isArray(catalog?.distros) ? catalog.distros : []
  const errors = Array.isArray(catalog?.errors) ? catalog.errors : []
  return errors.every((error) => distros.some((name) => error === `Could not inspect WSL ${name}` && name !== distro))
}

/** 계정을 한 목록으로 보이는 공급자인가(D884) - 키로 도는 하네스는 키 하나가, Hermes 는 제 프로필이 그 자리를 대신한다 */
export const listsAccounts = (row) => Boolean(row?.supported && !row.key && row.harness !== 'hermes')
/** 목록의 한 줄에 서는 이름 - WSL 의 등록은 배포판이 이 PC 의 것과 가른다 */
export const accountTitle = ({ title, distro }) => (distro ? `${title} · WSL ${distro}` : title)
/** 앱 안의 로그인이 없는 PC 에서 터미널에 칠 공식 명령. 제 폴더를 가진 계정이면 그 폴더를 앞에 적는다 - 명령만 치면 첫 계정의 로그인을 갈아 끼운다(D884).
 *  그 폴더를 아직 모르면 명령만 돌려준다 */
export function accountCommand(row, account, command) {
  const env = accountEnvName(row?.harness)
  if (!command || !env || !account?.account || !account.folder) return command || ''
  const quoted = (escaped) => `'${account.folder.replaceAll("'", escaped)}'`
  return /^([a-z]:|\\\\)/i.test(account.folder) ? `$env:${env} = ${quoted("''")}; ${command}` : `${env}=${quoted("'\\''")} ${command}`
}

/**
 * 구독 줄 — 표의 순서 그대로. `catalog` 는 GET /api/agent-catalog 의 본문(못 읽었으면 null), `roster` 는 로스터 목록.
 *   agentId    — 상태 · 로그인을 대표하는 에이전트: 이 PC 의 등록 → WSL 의 등록 → 로스터에서 하네스가 같은 것(설치 표에 없는 Hermes) 순
 *   agentDistro — 그 등록의 WSL 배포판(이 PC 면 null). Remove from Nabla · Reconnect 가 이 등록을 고르는 값이다 - 배포판이 둘이면 첫 배포판이 아니다
 *   removed    — 그 등록을 Remove from Nabla 가 껐다(로스터 `enabled: false`). CLI 는 로그인된 채일 수 있어 상태만 보면 연결됨으로 읽힌다 - 로스터의 값이 앞이고
 *                (설치 표는 이 화면이 설 때와 바꾼 뒤에만 읽는다) 로스터에 그 편이 없으면 설치 표의 `enabled` 다
 *   installed  — 이 PC 에 깔렸는가. 설치 표에 없는 하네스는 null(모름 — 화면이 에이전트 상태의 `installed` 를 본다)
 *   wsl        — 깔린 WSL 배포판 이름들 · install — 공식 설치 명령이 있으면 {command, wsl}
 *   lines      — 이 CLI 의 계정들(D884) `[{ id, name, title, distro, scanIncomplete, enabled, removable, main, account, folder }]`: 대표 등록(`main`), 제 폴더(`folder`)를 가진 계정(`account` - `ACCOUNT_HARNESSES` 만),
 *                다른 배포판의 WSL 등록 차례다. 두 칸 화면은 이것을 한 목록으로 세우고, `title` 은 서버가 정한 이름(`accounts/names.py`)이다. `listsAccounts` 가 아닌 줄은 대표 하나뿐이다.
 *                같은 자리의 둘째 등록(손으로 지은 것)은 싣지 않는다 - 켜고 끄기가 그 자리의 등록 전부를 바꾸는 CLI 가 있어 줄마다의 스위치가 될 수 없다. Other providers 가 세운다
 *                계정은 대표가 되지 않는다: 대표는 계정이 아닌 등록(이 PC 의 것이 먼저)뿐이고, 없으면 대표가 없다(null). 설치 표가 Chat 기본으로 고른 계정이나
 *                켜진 계정을 대표로 올리면 켜고 끌 때마다 계정의 자리가 바뀌어 그 줄의 로그인 카드가 다시 선다(로그인이 다시 시작한다)
 *   hasAccounts — 그 CLI 에 계정 등록이 있다(로스터의 `account`, 또는 설치 표의 `agents[].account_explicit`) - 로스터보다 설치 표가 먼저 와도 계정을 안다
 *   accountsSupported · accountSetup — 이 PC 에 깔려 계정을 더할 수 있는가와 서버의 폼 힌트(`setup_hint`)
 *   worksIn    — 어디서 도는가(`worksInText`) · version — 이 PC 의 판(서버가 아는 것만 - 지금은 `grok`)
 *   successor  — 이 CLI 를 이어받은 하네스 `{id, name, docs, ready, agent_id}`(서버 `grok_build.annotate`). 그런 줄(Cursor)은 이 PC 에 있거나 이미 들인 때만 선다 - 새로 이으라고 권하지 않는다(D862)
 *   switchTo   — 이 PC 의 옛 판을 갈아타는 공식 명령 `{command, docs, note}`(없으면 null)
 */
export function subscriptionRows(catalog, roster = []) {
  const installed = Array.isArray(catalog?.installed) ? catalog.installed : []
  const available = Array.isArray(catalog?.available) ? catalog.available : []
  const logins = catalog?.logins && typeof catalog.logins === 'object' ? catalog.logins : {}
  const distros = Array.isArray(catalog?.distros) ? catalog.distros.filter((d) => typeof d === 'string' && d) : []
  const successors = catalog?.successors && typeof catalog.successors === 'object' ? catalog.successors : {}
  const agents = rosterRows(roster)
  return SUBSCRIPTIONS.map((s) => {
    if (!s.harness) {
      return { ...s, supported: false, login: null, agentId: null, agentInWsl: false, agentDistro: null, removed: false, installed: null, wsl: [], install: null,
        website: null, distros, lines: [], hasAccounts: false, accountsSupported: false, accountSetup: null }
    }
    const rows = installed.filter((r) => r.id === s.harness)
    const local = rows.find((r) => !r.distro) || null
    const wslRows = rows.filter((r) => r.distro)
    const offer = available.find((r) => r.id === s.harness) || null
    const multi = ACCOUNT_HARNESSES.includes(s.harness)
    // 계정 등록 - 로스터의 `account`, 또는 설치 표가 계정이라고 적은 등록(서버 `snapshot` 의 `account_explicit` - 계정 폴더를 고정한 등록도 든다).
    // 두 길이 같은 정의를 써야 설치 표가 로스터보다 먼저 와도 계정이 대표로 올라갔다 내려오지 않는다
    const known = rows.flatMap((r) => (Array.isArray(r.agents) ? r.agents : [])).filter((a) => typeof a?.id === 'string')
    const explicit = new Set(multi ? known.filter((a) => a.account_explicit === true).map((a) => a.id) : [])
    const isAccount = (id) => explicit.has(id) || agents.some((a) => a?.id === id && a?.account)
    // 특화 에이전트는 그 CLI 의 등록이 아니다 - 서버 `agent_catalog._agents_for` 가 `is_custom_spec` 을 빼는 것과 같다
    const fromRoster = agents.filter((a) => a?.harness_id === s.harness && !isAccount(a?.id) && !isSpecialized(a))
      .sort((a, b) => Number(isWslAgent(a)) - Number(isWslAgent(b)) || Number(a?.enabled === false) - Number(b?.enabled === false))
    const catalogRow = local?.agent_id ? local : wslRows.find((r) => r.agent_id) || null
    const viaCatalog = catalogRow
      ? { id: catalogRow.agent_id, wsl: catalogRow !== local, distro: catalogRow.distro || null, off: catalogRow.enabled === false } : null
    const viaRoster = fromRoster[0] ? { id: fromRoster[0].id, wsl: isWslAgent(fromRoster[0]),
      distro: wslOf(fromRoster[0]), off: fromRoster[0].enabled === false } : null
    const agent = !multi ? viaCatalog || viaRoster
      : (viaRoster && !viaRoster.wsl ? viaRoster : null) || (viaCatalog && !isAccount(viaCatalog.id) ? viaCatalog : null) || viaRoster
    const line = (id, { main = false, distro = null, off = false } = {}) => {
      const doc = agents.find((a) => a?.id === id)
      const listed = known.find((a) => a.id === id)
      const name = text(doc?.name) || text(listed?.name)
      // 설치 표가 아직 모르는 등록(방금 더한 계정)은 이름표에서, 없으면 `<도구> · <이름표>` 꼴의 이름에서 읽는다
      const own = text(doc?.account?.label) || (name.startsWith(`${s.tool} · `) ? name.slice(s.tool.length + 3) : name) || s.tool
      const folder = isAccount(id) ? text(doc?.account?.config_dir) || text(doc?.engine?.env?.[accountEnvName(s.harness)]) : ''
      return { id, name, title: text(listed?.title) || own, distro, scanIncomplete: !catalogScopeChecked(catalog, distro), main, account: isAccount(id), folder, enabled: doc ? doc.enabled !== false : !off,
        removable: doc ? doc.source !== 'builtin' && doc.schema !== 2 : listed?.removable !== false }
    }
    const places = new Set([agent?.wsl ? agent.distro : null])
    const lines = [
      ...(agent ? [line(agent.id, { main: true, distro: agent.wsl ? agent.distro : null, off: agent.off })] : []),
      ...(multi ? agents.filter((a) => a?.harness_id === s.harness && isAccount(a.id) && !isSpecialized(a) && !isWslAgent(a)).map((a) => line(a.id)) : []),
      ...(listsAccounts({ ...s, supported: true }) ? fromRoster.filter((a) => !places.has(wslOf(a)) && places.add(wslOf(a))).map((a) => line(a.id, { distro: wslOf(a) })) : []),
    ]
    const successor = own(successors, s.harness) || null
    if (successor && !agent && rows.length === 0) return null
    const knownInstaller = rows.length > 0 || Boolean(offer) || Boolean(successor)
    return {
      ...s, supported: true,
      login: own(logins, s.harness) || null,
      agentId: agent?.id || null,
      agentInWsl: Boolean(agent?.wsl),
      agentDistro: agent?.wsl ? agent.distro : null,
      removed: Boolean(agent) && !lines[0].enabled,
      installed: knownInstaller ? Boolean(local) : null,
      scanIncomplete: !catalogScopeChecked(catalog, offer?.wsl_install && !offer.install ? distros[0] : null),
      wsl: wslRows.map((r) => r.distro),
      install: offer && (offer.install || offer.wsl_install) ? { command: offer.install || offer.wsl_install, wsl: !offer.install } : null,
      website: local?.website || offer?.website || own(logins, s.harness)?.docs || null,
      distros,
      lines,
      hasAccounts: explicit.size > 0 || lines.some((one) => one.account),
      accountsSupported: multi && local?.accounts_supported === true,
      accountSetup: multi && local?.account_setup && typeof local.account_setup === 'object' ? local.account_setup : null,
      worksIn: (local || wslRows[0] || offer)?.works_in || null,
      version: typeof local?.version === 'string' ? local.version : '',
      successor,
      switchTo: local?.switch || null,
    }
  }).filter(Boolean)
}

/**
 * 구독 표에 없는 코딩 에이전트의 줄(D862) - 우리가 띄울 수 있는 것은 빠짐없이, 이름 차례로. 이미 들인 것은 Other providers 줄이 있고, 띄울 길이 없는 행(`works_in` 이 없다)은 싣지 않는다.
 *   id        — `more-<하네스>`. 상세 · 타일 · 열린 칸이 같이 쓴다(구독 줄의 id 와 겹치지 않는다)
 *   installed — 깔렸지만 아직 들이지 않았다 · distro — 그 자리의 WSL 배포판(이 PC 면 null)
 *   typed     — 이 PC 의 설치 명령은 없고 WSL 의 것만 있다: 첫 배포판의 셸에 쳐 둘 문장(설치 카드의 `typed`). 그 밖은 null 이고 카드가 서버의 표를 읽는다
 * `off` 를 주면 들였다가 꺼 둔 것도 싣는다 - Chat 의 연결 카드가 `Add` 로 다시 켠다(D880)
 */
export function moreAgentRows(catalog, roster = [], { off = false } = {}) {
  const installed = Array.isArray(catalog?.installed) ? catalog.installed : []
  const available = Array.isArray(catalog?.available) ? catalog.available : []
  const distros = Array.isArray(catalog?.distros) ? catalog.distros.filter((d) => typeof d === 'string' && d) : []
  const stands = (entry) => !(off && entry?.enabled === false)
  const elsewhere = new Set([...SUBSCRIPTIONS.map((s) => s.harness), ...installed.filter((r) => r.agent_id && stands(r)).map((r) => r.id),
    ...rosterRows(roster).filter((a) => !isSpecialized(a) && stands(a)).map((a) => a?.harness_id)])
  const row = (r, here) => ({
    id: `more-${r.id}`, harness: r.id, name: r.name, website: r.website || null, worksIn: r.works_in,
    installed: here, distro: (here && r.distro) || null,
    typed: !here && !r.install && r.wsl_install && distros[0] ? { command: r.wsl_install, installerId: r.id, distro: distros[0] } : null,
  })
  const seen = new Set()
  return [...[...installed].sort((a, b) => Boolean(a.distro) - Boolean(b.distro)).map((r) => row(r, true)), ...available.map((r) => row(r, false))]
    .filter((r) => worksInText(r.worksIn) && !elsewhere.has(r.harness) && !seen.has(r.id) && seen.add(r.id))
    .sort((a, b) => a.name.localeCompare(b.name, 'en', { sensitivity: 'base' }))
}

/**
 * 갈아타기의 한 줄 `{ title, detail, step, label, guide }` - 옛 Cursor 의 줄과 옛 `grok` 1.x 의 줄만 갖는다(그 밖은 null). `step` 은 단추가 하는 일이다:
 *   switch(공식 명령을 보이고 돌린다) · open(이어받은 공급자의 상세로 간다) · move(그것으로 도는 팀을 옮기는 창) · null(단추가 없다). `guide` 가 있으면 공식 안내의 링크다.
 * 갈아타기 전에는 옛 CLI 가 그대로 돌고, 갈아탄 뒤에도 사람이 누르기 전에는 아무것도 옮기지 않는다
 */
export function switchLine(row) {
  const line = (title, detail, step = null, label = '', guide = null) => ({ title, detail, step, label, guide })
  if (!row?.successor) {
    return row?.switchTo ? line(`A new ${row.name} is out`, `You have ${row.version}, which keeps working.`, 'switch', 'Switch') : null
  }
  const { name, docs, ready, agent_id: agentId } = row.successor
  const title = `${row.name} is now ${name}`
  const stays = `Teams on ${row.name} keep running until you move them.`
  if (row.switchTo) return line(title, stays, 'switch', `Switch to ${name}`)
  if (!ready) {
    return row.wsl.length ? line(title, 'To switch in WSL, follow the official guide.', null, '', docs)
      : line(title, `Set up ${name}, then move your teams to it.`, 'open', `Open ${name}`)
  }
  if (!agentId) return line(title, `${name} is on this computer. Sign in to use it.`, 'open', `Open ${name}`)
  return row.agentId ? line(title, stays, 'move', `Move to ${name}`) : line(title, `${name} is ready to use.`)
}

const REMOVED = 'Removed from Nabla'
const SIGN_IN = Object.freeze({ kind: 'signin', label: 'Sign in' })
const ADD_KEY = Object.freeze({ kind: 'key', label: 'Add key' })
const TURN_ON = Object.freeze({ kind: 'turn-on', label: 'Turn on' })

/**
 * Providers 의 구독 줄 하나(D699 - 명세 3.3 → 켜기 스위치 판) - `{ state, meta, on, action }`. 상태 칩(Connected · Unknown · Not installed · Not connected)은 없다 -
 * 들인 등록은 줄의 스위치가 켜짐을 말하고, 할 일이 남은 줄만 오른쪽 단추 하나가 그 일을 말한다.
 *   state  connected · signed-out · not-added(깔렸지만 아직 들이지 않았다 - Sign in 한 번이 들이기와 로그인이다) · removed(스위치로 끈 등록) ·
 *          not-installed · checking · unknown(확인할 수 없다) · hermes(Hermes 가져오기가 먼저) · unsupported ·
 *          accounts(기본 등록 없이 계정만 있다 - 계정 줄이 켜고 로그인한다)
 *   meta   둘째 글 - 로그인됐으면 `Signed in as …`(메일은 화면이 가린다), 아니면 그 구독의 한 줄 설명.
 *   on     켜기 스위치 - 들인 등록이면 그 켜짐(끈 등록은 거짓), 들이지 않았거나 깔리지 않았으면 null(스위치가 없다)
 *   action 오른쪽 단추 `{ kind: 'signin' | 'install' | 'import' | 'hermes-connect' | 'key' | 'turn-on', label }` 또는 null
 *   키로 도는 줄(`row.key`)은 로그인 자리에 키가 선다: 키가 없으면 Add key, 있으면(`facts.keySaved`) 들이기만 남아 Turn on 이다
 *
 * #911 통합 계약(공통 providerRowState · ConnectSettings):
 *   - `catalogPhase` (`'checking' | 'ready' | 'unknown'`) 와 `row.scanIncomplete` 를 공통 경로로 받는다.
 *   - Hermes 분기는 #911 의 안정적 존재/확인 중/알 수 없음 규칙과 같은 판정을 쓴다:
 *     카탈로그(로컬·WSL)나 상태의 양성 설치 근거는 음성 등록 상태(`status.installed === false`)로 덮어쓰지 않고,
 *     미설치(`Install`)는 확인된 부재(`catalogPhase === 'ready'` · `!row.scanIncomplete` · 양성 근거 없음)일 때만 보인다.
 *   - `kept`(마지막 답으로 다시 선 줄)의 확인 중은 글이 없다 - 줄은 제 설명을 지키고, 옛 답이 고른 단추(Install · Sign in · Connect)는 새 답이 온 뒤에 선다.
 */
export function providerRowState(row, status, facts = {}) {
  const view = rowState(row, status, facts)
  return facts.kept && view.action ? { ...view, action: null } : view
}

function rowState(
  row,
  status,
  { loaded = true, catalogPhase = 'ready', kept = false, hermesConnected = false, hermesProfile = null, hermesInstalled = null, keySaved = false } = {},
) {
  if (!row?.supported) return { state: 'unsupported', meta: row?.blurb || '', on: null, action: null }
  // 설치의 양성 근거는 등록 상태 조회의 음성 응답으로 지우지 않는다.
  const catalogInstalled = row.installed === true || row.wsl.length > 0
  const installed = catalogInstalled || status?.installed === true
  const absent = row.installed === false && !installed && !row.scanIncomplete && catalogPhase === 'ready'
  // 다른 CLI 로 이어진 것(Cursor)은 새로 깔지 않는다 - 갈 곳은 `switchLine` 이 말한다
  const notInstalled = { state: 'not-installed', meta: row.blurb, on: null, action: row.successor ? null : { kind: 'install', label: 'Install' } }
  const checking = { state: 'checking', meta: kept ? row.blurb : 'Checking installation', on: row.agentId ? !row.removed : null, action: null }
  const unknown = { state: 'unknown', meta: installed ? 'Installed · Status unavailable' : 'Installation unknown', on: row.agentId ? !row.removed : null, action: null }
  if (row.harness === 'hermes') {
    const hermesPositive = catalogInstalled || status?.installed === true || hermesInstalled === true
    const freshHermesPositive = (catalogInstalled && catalogPhase === 'ready')
      || status?.installed === true
      || hermesInstalled === true
    const hermesAbsent = !hermesPositive && !row.scanIncomplete && catalogPhase === 'ready'
      && (row.installed === false || hermesInstalled === false)
    const checking = { state: 'checking', meta: kept ? row.blurb : 'Checking installation', on: row.agentId ? !row.removed : null, action: null }
    const unknown = { state: 'unknown', meta: hermesPositive ? 'Installed · Status unavailable' : 'Installation unknown',
      on: row.agentId ? !row.removed : null, action: null }
    if (row.agentId && !loaded) return !hermesPositive && catalogPhase === 'checking' ? checking : { ...checking, meta: row.blurb }
    if (row.agentId && row.removed) {
      if (status?.installed === false && hermesAbsent) return notInstalled
      return { state: 'removed', meta: status?.installed === false ? (hermesPositive ? 'Installed · Status unavailable' : 'Installation unknown') : row.blurb,
        on: false, action: null }
    }
    if (status?.uniqueness_verified === false) return { state: 'unknown', meta: 'Checking sign-in', on: true, action: null }
    if (status?.duplicate_of) return { state: 'unknown', meta: 'Already connected', on: true, action: null }
    if (hermesConnected) {
      const profile = typeof hermesProfile === 'string' && hermesProfile.trim() ? hermesProfile.trim() : ''
      return { state: 'connected', meta: profile ? `Connected as personal agent · ${profile}` : 'Connected as personal agent',
        on: row.agentId ? true : null, action: null }
    }
    if (status?.installed === false) return hermesAbsent ? notInstalled : !hermesPositive && catalogPhase === 'checking' ? checking : unknown
    if (!row.agentId) {
      if (!hermesPositive) return hermesAbsent ? notInstalled : catalogPhase === 'checking' ? checking : unknown
      if (hermesInstalled === false || (catalogPhase === 'unknown' && !freshHermesPositive)) return unknown
      return { state: 'hermes', meta: row.blurb, on: null, action: { kind: 'hermes-connect', label: 'Connect' } }
    }
    if (!status || status.error === true) {
      if (!hermesPositive && catalogPhase === 'checking') return { ...unknown, meta: checking.meta }
      if (!hermesPositive && (catalogPhase === 'unknown' || row.scanIncomplete)) return unknown
      if (catalogPhase === 'unknown' && !freshHermesPositive) return unknown
      return { ...unknown, meta: row.blurb }
    }
    if (!hermesPositive) return hermesAbsent ? notInstalled : catalogPhase === 'checking' ? checking : unknown
    if (hermesInstalled === false || (catalogPhase === 'unknown' && !freshHermesPositive)) return unknown
    if (status.logged_in !== false) {
      return { state: 'ready', meta: row.blurb, on: true, action: { kind: 'hermes-connect', label: 'Connect' } }
    }
    return { state: 'signed-out', meta: row.blurb, on: true, action: SIGN_IN }
  }
  if (row.agentId && !loaded) return !installed && catalogPhase === 'checking' ? checking : { ...checking, meta: row.blurb }
  // 꺼 둔 등록은 설치가 없다고 확인됐을 때만 Install을 보인다.
  if (row.agentId && row.removed) {
    if (status?.installed === false && absent) return notInstalled
    return { state: 'removed', meta: status?.installed === false ? (installed ? 'Installed · Status unavailable' : 'Installation unknown') : row.blurb, on: false, action: null }
  }
  if (status?.uniqueness_verified === false) return { state: 'unknown', meta: 'Checking sign-in', on: true, action: null }
  if (status?.duplicate_of) return { state: 'unknown', meta: 'Already connected', on: true, action: null }
  // 프로그램이 사라졌다 - 키로 도는 줄은 키만 있으면 로그인된 것으로 읽혀, 이 줄이 먼저다
  if (status?.installed === false && absent) return notInstalled
  if (status?.logged_in === true) return { state: 'connected', meta: row.ready || signedInAs(status), on: true, action: null }
  if (!row.agentId) {
    if (!installed) return absent ? notInstalled : catalogPhase === 'checking' ? checking : unknown
    // 기본 등록을 지우고 계정만 남았다 - 계정 줄이 저마다 켜고 로그인한다. 이 줄의 Sign in(들이기 - 그 CLI 의 등록을 켠다)은 그 계정들을 켤 뿐 기본 등록을 만들지 않는다
    if (row.hasAccounts) return { state: 'accounts', meta: row.blurb, on: null, action: null }
    return { state: 'not-added', meta: row.blurb, on: null, action: !row.key ? SIGN_IN : keySaved ? TURN_ON : ADD_KEY }
  }
  if (status?.installed === false) return !installed && catalogPhase === 'checking' ? checking : unknown
  if (!status || status.error === true) {
    if (!installed && catalogPhase === 'checking') return { ...unknown, meta: checking.meta }
    if (!installed && (catalogPhase === 'unknown' || row.scanIncomplete)) return unknown
    return { ...unknown, meta: row.blurb }
  }
  if (status.checking === true) return { state: 'checking', meta: 'Checking sign-in', on: true, action: null }
  return { state: status.logged_in == null ? 'unknown' : 'signed-out', meta: row.blurb, on: true, action: row.key ? ADD_KEY : SIGN_IN }
}

/** 계정 추가(`POST …/accounts` - 한 번 누름의 `{ auto: true }` 도, 폼도)가 만든 계정 `{ id, name, label }` - 답은 설치 표(`GET /api/agent-catalog`)에 서버가 고른
 *  `account_id` 를 더한 것이고 이름 · 이름표는 그 표의 그 등록에서 읽는다(빠른 추가는 서버가 이름표를 골랐다). 아이디가 없는 답(옛 서버)은 null */
export function addedAccount(snapshot) {
  const id = typeof snapshot?.account_id === 'string' ? snapshot.account_id : ''
  if (!id) return null
  const rows = Array.isArray(snapshot.installed) ? snapshot.installed : []
  const agent = rows.flatMap((row) => (Array.isArray(row?.agents) ? row.agents : [])).find((a) => a?.id === id)
  return { id, name: typeof agent?.name === 'string' ? agent.name : '', label: typeof agent?.account?.label === 'string' ? agent.account.label : '' }
}

/** 들인 계정(`added` - `{ id, name, label, harness }` 의 목록)을 로스터를 다시 읽기 전에도 그 구독 줄 아래 계정 줄로 세우는 로스터 - 로스터에 그 아이디가 서면 로스터의
 *  것을 쓴다. 자리 문서는 `subscriptionRows` 가 계정 줄을 만드는 데 쓰는 칸만 든다 - 로스터 읽기가 늦거나 실패해도 새 줄과 그 줄 안의 로그인 카드가 선다 */
export function rosterWithAdded(roster, added) {
  const list = Array.isArray(roster) ? roster : []
  const missing = (Array.isArray(added) ? added : []).filter((m) => !list.some((a) => a?.id === m.id))
  return missing.length
    ? [...list, ...missing.map((m) => ({ id: m.id, name: m.name, harness_id: m.harness, runtime: 'cli', enabled: true, account: { label: m.label } }))]
    : list
}

/**
 * 계정 한 줄의 상태(D884) `{ state, on, said, meta, action }`. `account` 는 `row.lines` 의 한 편이다. 첫 계정이든 더한 계정이든 WSL 의 것이든 같은 규칙(`providerRowState`)을 제 등록으로 읽는다.
 *   on 켜기 스위치(깔리지 않아 켤 것이 없으면 null) · said 짧은 상태(`accountsWord` 가 모은다) · meta 줄의 둘째 글(로그인됐으면 누구인지) · action 남은 로그인(Sign in)이거나 null - 설치는 공급자의 일이다.
 *   꺼 둔 계정은 CLI 가 로그인된 채여도 이어진 것이 아니다 - `Signed in as` 없이 누구의 것인지만 말하고, 모르면 `Off` 다
 */
export function accountState(row, account, status, facts = {}, usageAccount = null, now = Date.now()) {
  const { distro } = account
  const as = { ...row, agentId: account.id, agentInWsl: Boolean(distro), agentDistro: distro, removed: !account.enabled,
    ...(distro ? { installed: row.installed === null ? null : row.wsl.includes(distro), wsl: [], scanIncomplete: account.scanIncomplete } : { wsl: [] }) }
  const own = { ...facts, loaded: status !== undefined }
  const { state, on, action } = providerRowState(as, status, own)
  const said = stateWord(as, status, own)
  const who = state === 'connected' ? row.ready || signedInAs(status) : state === 'removed' ? (signedInAs(status) || '').replace(/^Signed in(?: as )?/, '') : ''
  const out = state === 'removed' && status?.duplicate_of ? 'Already connected' : status?.logged_in === false && (state === 'signed-out' || state === 'removed') ? 'Signed out' : ''
  const meta = [...new Set([said.word === 'Model disabled' && said.word, who || out || said.word])].filter(Boolean).join(' · ')
  const block = state === 'connected' ? accountBlockProblem(usageAccount, now) : null
  if (block) {
    const vendor = usageAccount?.vendor || row.harness || row.id
    const billingHref = billingUrl(vendor)
    let blockAction = null
    if (block.kind === 'plan-inactive') {
      blockAction = billingHref ? { kind: 'billing', label: 'Open billing', url: billingHref, vendor } : null
    } else if (block.kind === 'refused') {
      blockAction = billingHref ? { kind: 'billing', label: 'Open billing', url: billingHref, vendor } : { kind: 'signin', label: 'Sign in again' }
    } else if (block.kind === 'login-expired') {
      blockAction = { kind: 'signin', label: 'Sign in again' }
    }
    return { state, on, said: brief(block.label, 'warn'), meta, action: blockAction, block }
  }
  return { state, on, said, meta, action: action?.kind === 'signin' ? action : null, block: null }
}

// 화면이 이미 로그인 전이라고 말하는 상태들
const SIGNED_OUT_STATES = new Set(['not-installed', 'not-added', 'signed-out', 'unsupported'])

/** 에이전트의 사용량 줄이 가리키는 계정 줄의 id. 계정을 여럿 두는 회사는 서버가 `account_id` 로 말한다. 하나만 두는 회사(Gemini · Grok · Cursor)는 그 칸이 비고
 *  회사의 한 줄이 곧 그 계정이다. 둘 다 아니면 null 이다(API 키 · WSL 의 로그인). */
function usageAccountId(agent) {
  if (typeof agent?.account_id === 'string' && agent.account_id) return agent.account_id
  return typeof agent?.provider_id === 'string' && !ACCOUNT_HARNESSES.includes(agent.provider_id) ? agent.provider_id : null
}

/** Providers 의 Usage 칸에 세울 계정 줄 목록 - 켜 둔 계정을 하나도 버리지 않는다(계정이 N 개면 답도 N 개).
 *  `accounts` - `[{ id, title, enabled, listed, state }]`. `listed` 는 Accounts 목록에 선 계정이다: 사용량에서 제 줄을 찾지 못해도(WSL 의 로그인 · 방금 더한 것) 모른다는
 *  낱말로 선다. `state` 는 그 줄의 상태(`accountState` · `providerRowState`)다: 모두 로그인 전이고 읽은 창도 없으면 빈 목록이다(화면이 이미 그렇게 말한다).
 *  빠지는 것은 꺼 둔 계정(`enabled === false`)과, 목록에 서지 않고 사용량의 줄도 없는 등록(API 키)뿐이다.
 *  판정은 사이드바(`usageBar.rowFor` · `accountProblem`) 하나를 그대로 쓴다. */
export function usageLines(accounts, snapshot, now = Date.now(), { at = null } = {}) {
  const list = Array.isArray(accounts) ? accounts : []
  if (!list.length || !snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) return []
  const agentById = new Map((Array.isArray(snapshot.agents) ? snapshot.agents : [])
    .filter((a) => a && typeof a === 'object' && typeof a.id === 'string')
    .map((a) => [a.id, a]))
  const accountById = new Map(accountsOf(snapshot).map((a) => [a.id, a]))
  const out = []
  let worth = false
  for (const item of list) {
    if (!item || typeof item.id !== 'string' || !item.id || item.enabled === false) continue
    const agentRow = agentById.get(item.id)
    const acct = accountById.get(usageAccountId(agentRow))
      || (item.listed ? { id: item.id, status: agentRow ? 'unknown' : 'no_data', windows: [], note: 'Nabla cannot read the usage of this sign-in' } : null)
    if (!acct) continue
    const row = rowFor(acct.id, acct, now, at, acct.vendor)
    const problem = accountProblem(acct, { now })
    if (row.windows.length || !(SIGNED_OUT_STATES.has(item.state) || problem?.kind === 'not-connected')) worth = true
    const tip = problem
      ? [problem.hint, problem.reason && problem.kind !== 'limit-reached' ? problem.reason : null].filter(Boolean).join(' · ')
      : row.expired
        ? row.state.note || null
        : acct.failure_kind === 'idle-token'
          ? IDLE_HINT
          : acct.status === 'unknown' && typeof acct.note === 'string' && acct.note
            ? acct.note
            : null
    out.push({
      id: item.id,
      accountId: acct.id,
      vendor: acct.vendor || null,
      title: item.title || item.id,
      windows: row.windows,
      stale: row.stale,
      fromLastOk: row.fromLastOk,
      expired: row.expired,
      state: row.state,
      problem,
      label: row.windows.length ? null : row.state.label,
      reason: row.state.reason || null,
      note: row.fromLastOk ? row.state.note : null,
      age: row.fromLastOk ? row.state.age || null : null,
      tip,
    })
  }
  return worth ? out : []
}

/** 연결된 줄의 둘째 글 — 공식 상태 명령이 알려 준 메일이 있으면 그것(D198 — 없으면 줄을 숨긴다). 혼자 쓰는 계정의 조직 이름(`<메일>'s Organization`)은 메일을 되풀이할 뿐이라 싣지 않는다. */
export function signedInAs(status) {
  if (status?.logged_in !== true || status.uniqueness_verified === false || status.duplicate_of) return null
  const who = typeof status.email === 'string' && status.email ? status.email : null
  const named = typeof status.org === 'string' && status.org && !(who && status.org.toLowerCase().includes(who.toLowerCase()))
  const org = named ? ` (${status.org})` : ''
  return who ? `Signed in as ${who}${org}` : 'Signed in'
}

// ── 다른 공급자(D705) ──────────────────────────────────────────────────────
// Agent Hub 의 Agents 묶음은 Del 과 특화 에이전트만 싣는다. 구독 줄이나 그 계정 목록에 서지 않는 기반 에이전트(API · 끝점 · 명령줄 …)와
// Chat 만 아는 엔진(Muse Code · fx · 레지스트리에서 더한 agent)은 Providers 의 Other providers 줄이 입구다 - 줄의 Open 이 그 상세를 연다.
export const CHAT_ONLY = 'Runs in Chat only'

// 설치 표가 구독 줄의 대표(`agent_id`)로 고를 수 있는 등록 - 서버 `agent_catalog._agents_for` 와 같은 조인(`harness_catalog.row_for`)이다: id 가 하네스 id 면 그
// 하네스, 아니면 명령의 하네스(로스터의 `harness_id` 가 그 조인이다). 계정 · 사람이 지은 id 도 든다 - 그 CLI 의 등록이 그것뿐이면 `snapshot` 이 그것을 고른다.
// 배포판 · 켜짐은 가리지 않는다 - 설치 표 전에는 어디에 깔렸는지 모르고, 꺼진 등록도 고른다
const mayRepresentSubscription = (a) => SUBSCRIPTIONS.some((s) => s.harness && (s.harness === a?.harness_id || s.harness === a?.id))

/** Other providers 줄 - `{ kind: 'agent', id, agent }`(로스터 차례) 다음 `{ kind: 'engine', id, engine }`(엔진 목록 차례). `subs` 는 `subscriptionRows` - 설치 표를
 *  아직 못 받았으면 null 이고, 그때는 구독 줄이 데려갈 수 있는 등록만 늦춘다(한 에이전트가 두 묶음에 서지 않게). 엔진 전용 줄과 다른 기반 등록은 바로 선다.
 *  구독 줄이 이미 세운 등록은 여기에 서지 않는다 - 대표와 계정이고, `oneList`(두 칸 화면의 계정 목록 - D884)면 WSL 의 등록까지 전부다.
 *  `engines` 는 `GET /api/engine/engines` 의 답(못 읽었으면 null - 엔진 전용 줄이 없다) */
export function otherProviderRows(roster, subs = [], engines = null, { oneList = false } = {}) {
  const shown = new Set((Array.isArray(subs) ? subs : []).flatMap((r) => r.lines).filter((one) => oneList || one.main || one.account).map((one) => one.id))
  const agents = rosterRows(roster).filter((a) => isBaseProvider(a) && typeof a.id === 'string' && !shown.has(a.id)
    && !(subs === null && mayRepresentSubscription(a)))
    .map((agent) => ({ kind: 'agent', id: agent.id, agent }))
  return [...agents, ...engineOnlyAgents(engines).map((engine) => ({ kind: 'engine', id: engine.instanceId, engine }))]
}

// Other providers 줄의 둘째 글에 싣는 상태 낱말 - 사람이 고칠 것이 있는 것만이다(`statusWord` · `engineStateWord` 의 낱말). 준비됐거나 모르거나 기다리는 줄
// (`Ready` · `Not checked yet` · `Checking…` · `Waiting` · `Off in Chat`)은 낱말이 없다
const NEEDS_YOU = new Set(['Not installed', "Can't connect", 'Key missing', 'Signed out', 'Model disabled', 'Model ended', 'Unknown', 'Needs attention', "Can't reach Chat"])

/** Other providers 줄 하나의 `{ meta, on, checking }` - 칩이 없다. 기반 에이전트의 둘째 글은 고칠 것의 낱말 · Chat 에 없다는 덧줄(`Runs in teams, not in Chat`) ·
 *  `Signed in as …` 차례이고(읽기 전이면 `checking`), 엔진 전용 줄은 엔진이 알린 계정 꼬리표와 Chat 의 켜기 스위치(`on` - `useInChat`)다 */
export function otherProviderView(row, status, engines = null) {
  if (row?.kind === 'engine') {
    // 엔진이 알린 계정 꼬리표는 메일이 섞이면 비운다(D703 `authTag` - Agents 묶음의 엔진 줄과 같은 규칙)
    const word = engineStateWord(row.engine, enginesOf(engines)).word
    const on = row.engine?.useInChat === true
    return { meta: [on && NEEDS_YOU.has(word) ? word : '', authTag(row.engine?.instance) || CHAT_ONLY].filter(Boolean).join(' · '), on, checking: false }
  }
  // 끈 등록은 CLI 가 로그인된 채여도 연결이 아니다(설치 표를 못 읽어 구독 줄 대신 이 묶음에 선 대표 등록도)
  if (row?.agent?.enabled === false) return { meta: REMOVED, on: null, checking: false }
  if (status === undefined) return { meta: '', on: null, checking: true }
  if (status?.uniqueness_verified === false) return { meta: 'Checking sign-in', on: null, checking: false }
  const word = statusWord(status).word
  const needs = NEEDS_YOU.has(word) ? word : ''
  return { meta: [needs, teamsOnlyLine(engines, row?.id, terminalOnly(row?.agent))?.text || (needs ? '' : signedInAs(status))].filter(Boolean).join(' · '), on: null, checking: false }
}

/**
 * 구독 창의 번호 단계 — `[{id, title, state, ...}]`. state: done · current · todo. 첫 미완료 단계가 current 다.
 *   install — 깔렸으면 done. 공식 설치 명령이 있으면 `action: 'install'`(셸에 명령을 채워 두고 Enter 는 사람이 누른다).
 *   add     — 등록됐으면 done. 깔린 CLI 를 Nabla 에 들이는 것(`action: 'add'`, 기존 Settings › Agents 의 Enabled 와 같은 일).
 *   signin  — 로그인됐으면 done. 앱 안 로그인 창(`action: 'login'`)이 되면 그것, 아니면 터미널에서 칠 공식 명령(`command`)을 보인다.
 */
export function subscriptionSteps(row, status) {
  if (!row?.supported) return []
  const installedKnown = row.installed === true || (row.installed == null && status?.installed === true) || row.wsl.length > 0
  const registered = Boolean(row.agentId)
  const signedIn = status?.logged_in === true && status.uniqueness_verified !== false && !status.duplicate_of
  const steps = []
  // 설치 — 공식 명령이 있으면 셸에 채워 둔다(Windows 명령, 없으면 WSL 의 첫 배포판에서 unix 명령). WSL 이 없으면 공식 안내의 링크만
  const wslInstall = Boolean(row.install?.wsl)
  steps.push({
    id: 'install', title: `Install ${row.tool}`, done: installedKnown,
    doneText: row.installed === true || status?.installed === true ? `${row.tool} is installed` : `${row.tool} is installed in WSL ${row.wsl.join(', ')}`,
    action: !installedKnown && row.install && (!wslInstall || row.distros.length) ? 'install' : null,
    command: !installedKnown && row.install ? row.install.command : null,
    distro: !installedKnown && wslInstall ? row.distros[0] || null : null,
    website: row.website,
  })
  const hermesImport = !registered && row.harness === 'hermes'
  steps.push({
    id: 'add', title: 'Add it to Nabla', done: registered,
    doneText: `${row.tool} is in your agents`,
    action: !registered && !hermesImport && installedKnown ? 'add' : null,
    distro: !registered && row.installed !== true && row.wsl.length ? row.wsl[0] : null,
    note: hermesImport ? 'Import Hermes from Agent Hub, then come back to sign in.' : null,
  })
  const inApp = status?.login_available === true
  const command = row.login?.command || null
  steps.push({
    id: 'signin', title: 'Sign in', done: signedIn,
    doneText: signedInAs(status) || 'Signed in',
    action: registered && inApp ? 'login' : null,
    command: registered && !inApp ? command : null,
    where: row.agentInWsl ? `in WSL ${row.wsl[0] || ''}`.trim() : 'in a terminal on this computer',
    text: row.signIn,
    device: row.login?.device ? { ...row.login.device, note: row.deviceNote || null } : null,
    docs: row.login?.docs || row.website || null,
  })
  let current = false
  return steps.map((s) => {
    const state = s.done ? 'done' : current ? 'todo' : 'current'
    if (!s.done) current = true
    return { ...s, state }
  })
}

/** 창 아래의 상태 줄 — `{tone, text}` 또는 null. 로그인을 기다리는 동안 · 확인할 수 없는 CLI · 연결됨. */
export function subscriptionStatusLine(row, status, { watching = false } = {}) {
  if (!row?.supported || !row.agentId) return null
  if (status?.uniqueness_verified === false || status?.checking === true) return { tone: 'live', text: 'Checking sign-in' }
  if (status?.duplicate_of) return { tone: 'unknown', text: 'Already connected' }
  if (status?.logged_in === true) return { tone: 'ok', text: signedInAs(status) }
  if (watching) return { tone: 'live', text: 'Waiting for you to finish signing in' }
  if (status && status.logged_in == null) return { tone: 'unknown', text: "Nabla can't check this tool's sign-in. A chat turn will show whether it works." }
  return null
}

// ── API 키 ───────────────────────────────────────────────────────────────
// 한 줄 설명은 제공자(models.json 의 `provider`)마다. 모르는 제공자는 서버의 `purpose` 나 쓰는 모델 이름으로 적는다.
export const PROVIDER_BLURB = Object.freeze({
  anthropic: 'Claude models on the Anthropic API',
  openai: 'OpenAI models on the OpenAI API',
  google: 'Gemini models on the Gemini API',
  xai: 'Grok models on the xAI API',
  deepseek: 'DeepSeek models on the DeepSeek API',
  moonshot: 'Kimi models on the Moonshot API',
  sakana: 'Sakana models on the Sakana API',
  openrouter: 'Models from many providers through OpenRouter',
})
export const PROVIDER_ORDER = ['anthropic', 'openai', 'google', 'xai', 'deepseek', 'moonshot', 'sakana', 'openrouter']

/** API 키 줄 — 제공자 표의 순서가 앞, 모델이 있는 다른 키, 그다음 모델이 없는 키(벤치마크 · MCP · Bundle). `providerOnly` 면 모델 제공자 키(`PROVIDER_ORDER`)만 남긴다. 값 · 마스킹은 싣지 않는다. */
export function apiKeyRows(keys, { providerOnly = false } = {}) {
  const list = Array.isArray(keys) ? keys : []
  const rank = (k) => {
    const i = PROVIDER_ORDER.indexOf(k.provider)
    return i >= 0 ? i : (Array.isArray(k.models) && k.models.length ? 100 : 200)
  }
  return list
    .filter((k) => k && typeof k.env === 'string' && k.env && (!providerOnly || PROVIDER_ORDER.includes(k.provider)))
    .map((k, i) => ({
      env: k.env,
      label: typeof k.label === 'string' && k.label ? k.label : k.env,
      provider: typeof k.provider === 'string' ? k.provider : null,
      blurb: own(PROVIDER_BLURB, k.provider) || (typeof k.purpose === 'string' && k.purpose)
        || (Array.isArray(k.models) && k.models.length ? `Used by ${k.models.slice(0, 3).join(', ')}` : 'Used by a registered tool'),
      docsUrl: typeof k.docs_url === 'string' && /^https:\/\//.test(k.docs_url) ? k.docs_url : null,
      models: Array.isArray(k.models) ? k.models.filter((m) => typeof m === 'string') : [],
      configured: k.configured === true,
      ...(k.decision ? { decision: k.decision, decisionConfigured: k.decisionConfigured === true } : {}),
      source: ['keyring', 'file', 'env'].includes(k.source) ? k.source : null,
      shadowed: k.shadowed === true,
      // 칸의 이름은 비었고 같은 키의 다른 이름이 셸 · .env 에 있다(서버의 `via_alias`) — 이 화면이 지울 수 있는 값이 아니다
      viaAlias: k.via_alias === true,
      // MCP 서버만 받는 토큰 — 키링에 두되 Nabla 의 환경에는 올리지 않고, 서버를 띄울 때 그 프로세스에만 넘긴다(서버의 `mcp_only`)
      mcpOnly: k.mcp_only === true,
      // MCP 서버가 받는 이름(모델 키와 겹쳐도) — 출력에서 가릴 수 있게 8자 이상만 받는다(서버의 `mcp`, `keyProblem`)
      mcp: k.mcp === true,
      order: i,
    }))
    .sort((a, b) => rank(a) - rank(b) || a.order - b.order)
}

/** OS 키링의 이름 — 서버 `secure_storage.backend` 에서. */
export function storageName(backend) {
  return own({ windows: 'Windows Credential Manager', macos: 'macOS Keychain', secret_service: 'your system keyring' }, backend) || 'secure storage'
}

/** 키의 자리 한 줄. `file` 은 옛 자리(평문)라 옮기라고 말한다. `short` 는 목록 줄의 짧은 꼴이다. */
export function keySourceText(row, backend, { short = false } = {}) {
  if (!row?.configured) return null
  if (row.viaAlias) return short ? 'Set outside Settings' : 'Set outside Settings, in the .env file or your shell'
  if (row.source === 'keyring') {
    if (row.shadowed) return short ? "Your shell's value is in use" : 'Your shell sets this key too, and its value is the one in use'
    return `Stored in ${storageName(backend)}`
  }
  if (row.source === 'file') return short ? 'Plain text in .env, save it again to secure it' : 'Stored as plain text in the .env file. Save it again to move it to secure storage.'
  if (row.source === 'env') return 'Set in your shell environment'
  return null
}

/** 붙여 넣은 키의 모양 — 서버와 같은 규칙(앞뒤 공백은 걷고, 사이에 공백 · 줄바꿈이 없어야 한다). 값은 돌려주지 않는다. */
// MCP 서버에 넘기는 값의 하한 — 서버의 `mcp.registry.REDACT_MIN` 과 같다(이보다 짧은 값은 출력에서 가릴 수 없어 서버가 넣기 · 넘기기를 거절한다)
export const MCP_TOKEN_MIN = 8

/** 붙여 넣은 키의 문제(표시 문장) — 없으면 null. `row.mcp`(MCP 서버가 받는 이름)면 `MCP_TOKEN_MIN` 자 이상이어야 한다. */
export function keyProblem(value, row = null) {
  const text = typeof value === 'string' ? value.trim() : ''
  if (!text) return 'Paste a key first'
  if (/\s/.test(text) || text.length > 8192) return 'Paste the key on one line, without spaces'
  if (row?.mcp === true && text.length < MCP_TOKEN_MIN) return `MCP tokens need at least ${MCP_TOKEN_MIN} characters`
  return null
}

// ── 개인 에이전트 ─────────────────────────────────────────────────────────
// 클라우드에서 도는 개인 에이전트는 공개 HTTPS 원격 MCP 주소(`https://mcp.nablanous.com/mcp` 등)에 OAuth 2.1 로 연결한다 — 별도 연결 열쇠가 필요 없다.
// id · connection · service · auth 는 Agent Hub 의 클라우드 셋(personalServices.js 의 `CLOUD_SERVICES`)과 함께 기대는 값이라 lib/botServices.js 한 벌을 펼친다.
//   auth  — oauth: 별도 열쇠 없이 OAuth 로 붙는다(Grok Bot · Muse · dot · Another bot 기본) · key: 이미 이 PC 에 있는 사용자 지정 정적 열쇠 연결(`conn:<id>`).
//   app   — 단계를 하는 곳(창의 `In <app>` 이름표) · steps — 그 봇 쪽에서 할 일, 두세 줄.
//   warn  — 연결 조건이나 보안 주의 사항 · unverified — 제작사의 공개 문서로 확인하지 못한 단계라는 표시(그대로 보인다).
export const BOTS = Object.freeze([
  { ...botService('grok-bot'), name: 'Grok Bot', app: 'Grok',
    blurb: "xAI's personal bot · connects with OAuth",
    steps: ['Send the connect message to your Grok Bot.', 'Sign in with Google — no API key needed.', 'Let Grok Bot call Nabla once to confirm.'],
    warn: 'Do not add it to a shared Team Bot. Anyone on that team could reach Nabla through it.' },
  { ...botService('muse'), name: 'Muse', app: 'Muse',
    blurb: "Meta's personal bot · connects with OAuth",
    steps: ['Send the connect message to Muse.', 'Sign in with Google — no API key needed.', 'Let Muse call Nabla once to confirm.'] },
  { ...botService('claude-duet'), name: 'Duet', app: 'Duet',
    blurb: "Anthropic's personal agent · connects with OAuth",
    steps: ['Open Claude connectors and add Nabla.', 'Sign in with Google — no API key needed.', 'Ask Duet to call Nabla once to confirm.'] },
  { ...botService('dot'), name: 'Dots', app: 'ChatGPT',
    blurb: 'ChatGPT custom connector · connects with OAuth',
    steps: ['Add a custom MCP server with the URL and OAuth.', 'Create it as a plugin, install it and sign in with Google.', 'Ask Dots to call Nabla once to confirm.'],
    warn: 'OpenAI lists custom MCP servers for ChatGPT Business, Enterprise and Edu on the web.' },
  { ...botService('gemini'), name: 'Gemini', app: 'Gemini',
    blurb: "Google's assistant · connects with OAuth",
    steps: ['In Gemini’s web settings, add the URL under Connected Apps.', 'Sign in with Google — no API key needed.', 'Ask Gemini to call Nabla once to confirm.'],
    warn: 'Use Gemini in English with a personal Google account and History on. You must be 18 or older and in the US.' },
])
export const OTHER_BOT = Object.freeze({
  id: 'other', name: 'Another bot', connection: null, service: 'other', auth: 'oauth', app: 'your bot',
  blurb: 'Any remote MCP app · connects with OAuth',
  steps: ['Add a remote MCP server with OAuth.', 'Paste the MCP URL and sign in with Google.', 'Ask your bot to call Nabla once to confirm.'],
})
const BOT_BY_CONNECTION = Object.freeze(Object.fromEntries(BOTS.map((b) => [b.connection, b])))

/** 연결 id 꼴(서버 `tasks.valid_connection_id` · `valid_tenant` 공통 1~48자 규칙) — 연구 연결의 접두와 이미 표에 있는 에이전트의 id 는 받지 않는다. */
export function botIdProblem(id) {
  const text = typeof id === 'string' ? id.trim() : ''
  if (!text) return 'Give the bot a short name'
  if (!/^[a-z0-9][a-z0-9-]{0,47}$/.test(text)) return 'Use 1-48 lowercase letters, digits or hyphens'
  if (text.startsWith('research-scan-')) return 'That name is reserved'
  if (own(BOT_BY_CONNECTION, text)) return `Pick ${own(BOT_BY_CONNECTION, text).name} under Personal agents instead`
  if (['con', 'nul', 'aux', 'prn'].includes(text) || /^(com|lpt)[1-9]$/.test(text)) return 'That name is reserved by Windows'
  return null
}

/** 이름 칸의 글 → 연결 id · tenant 제안(소문자 · 하이픈, 최대 48자). */
export const botIdFrom = (name) => (typeof name === 'string' ? name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48).replace(/-+$/, '') : '')

const live = (conn) => Boolean(conn && conn.kind === 'personal' && !conn.revoked_at)

/**
 * 새로 만들 연결 id 가 이미 있는 연결과 겹치는가 — 겹치면 `{id, live, text}`, 아니면 null. `PUT /api/connections/{id}` 는 문서를 통째로 바꾸므로(능력 · 허용
 * 에이전트 · 권한 상한 · 전송이 기본값으로 돌아간다) 겹치는 이름으로는 만들지 않는다. 살아 있는 personal 연결이면 그 줄을 열어 관리하게 한다(`live`).
 *   connections — GET /api/connections 의 `connections`(모든 종류 · 철회된 것 포함) 또는 GET /api/connections/{id} 의 문서 하나를 담은 배열
 */
export function connectionClash(id, connections) {
  const conn = (Array.isArray(connections) ? connections : []).find((c) => c?.id === id)
  if (!conn) return null
  if (live(conn)) return { id, live: true, text: `${id} is already connected. Open it to manage its key.` }
  if (conn.revoked_at) return { id, live: false, text: `A revoked connection used the name ${id}. Use another name.` }
  return { id, live: false, text: `A connection that isn't a bot uses the name ${id}. Use another name.` }
}

/**
 * 개인 에이전트 줄 — 표의 셋, 그다음 이미 있는 다른 personal 연결(이름은 연결 id), 끝에 Another bot.
 *   connections — GET /api/connections 의 `connections`(못 읽었으면 null), keys — {연결 id: 열쇠 상태 | null}
 *   remote      — GET /api/connections 의 `remote_mcp`
 * 줄마다 `state`: connected(살아 있는 연결 + 열쇠) · connect · unknown(목록을 못 읽었다). OAuth 로 붙는 dot 은 Nabla 가 그 로그인이 끝났는지 볼 수
 * 없어 늘 connect 이고(`oauthReady` 는 이 PC 에 그 연결로 OAuth 가 설정됐다는 뜻뿐이다), 열쇠로 붙는 봇도 열쇠를 실제로 썼는지는 모른다 —
 * 그래서 connected 줄은 열쇠를 만든 때를 같이 보인다(`detail`). 열쇠로 붙는 봇의 id 를 personal 이 아닌 연결이나 철회된 연결이 쓰고 있으면 `clash` 다
 * (그 연결에 열쇠를 내주지 않는다 — 다른 종류의 연결은 다른 도구를 연다).
 */
export function botRows(connections, keys = {}, remote = null) {
  const known = Array.isArray(connections)
  const byId = new Map((known ? connections : []).map((c) => [c?.id, c]))
  const rowFor = (bot, conn) => {
    const key = conn ? keys?.[conn.id] : null
    let state = 'connect'
    if (!known) state = 'unknown'
    else if (bot.auth === 'key' && live(conn) && key?.issued_at) state = 'connected'
    const clash = bot.auth === 'key' && conn && !live(conn) ? connectionClash(bot.connection, [conn]) : null
    return { ...bot, conn: conn || null, key: key || null, state, oauthReady: oauthReady(bot, remote), clash }
  }
  const rows = BOTS.map((bot) => rowFor(bot, byId.get(bot.connection)))
  for (const conn of known ? connections : []) {
    if (!live(conn) || own(BOT_BY_CONNECTION, conn.id) || String(conn.id).startsWith('research-scan-')) continue
    rows.push(rowFor({ ...OTHER_BOT, id: `conn:${conn.id}`, name: conn.id, connection: conn.id, service: conn.service || 'other', auth: 'key',
      blurb: 'Bot connection on this computer' }, conn))
  }
  rows.push({ ...OTHER_BOT, conn: null, key: null, state: known ? 'connect' : 'unknown', oauthReady: false, clash: null })
  return rows
}

export const botPill = (row) => (row?.state === 'connected' ? { kind: 'connected', label: 'Connected' }
  : row?.state === 'unknown' ? { kind: 'checking', label: 'Checking' } : { kind: 'connect', label: 'Connect' })

/** 원격 주소의 상태 — `{configured, url}`. 서버가 설정에서 읽은 https 주소만 받는다(화면에서 짓지 않는다). */
export function remoteAddress(remote) {
  const url = remote?.configured === true && typeof remote.url === 'string' && /^https:\/\/[^\s/]+\/mcp$/.test(remote.url) ? remote.url : null
  return { configured: Boolean(url), url }
}

// ── 두 칸 화면(D760 → D769) ───────────────────────────────────────────────
// Providers 의 공급자 하나는 짧은 상태 `{ word, tone, calm }` 하나를 갖는다. 메일 · 계정 이름은 싣지 않고(D703 - 바깥 표면이다), `tone` 은 점의 모양이며 `warn` 은 사람이 할 일이
// 남았을 때만이다. `calm` 은 별일이 없다는 낱말이라 왼쪽 줄에 그리지 않는다(툴팁과 읽기 이름에는 있다). 확인하지 못한 것을 됐다고 말하지 않는다 - 로그인을 알 수 없는 CLI(Grok 따위)는 `Installed` 다.
const brief = (word, tone = 'unknown') => ({ word, tone, calm: false })
const calm = (word, tone = 'unknown') => ({ word, tone, calm: true })

// 둘 이상 켜 둔 계정 중 하나만 막혔을 때 `Account <상태>` 꼴로 줄이는 낱말들
const ACCOUNT_WARN_PREFIX = new Set(['Signed out', 'Plan inactive', 'Access refused', 'Limit reached', 'Login expired'])

/** 계정들의 한 낱말 - 켜 둔 것 가운데 사람이 고칠 것이 먼저다. 되는 계정이 따로 있으면 막힌 계정은 `Account <상태>` 꼴이다. `accounts` - `[{ on, said }]`(`accountState` 의 꼴) */
export function accountsWord(accounts) {
  const used = accounts.filter(({ on }) => on !== false)
  if (!used.length) return brief('Off')
  const wrong = used.find(({ said }) => said.tone === 'warn')
  const fine = used.find(({ said }) => said.tone === 'ok')
  if (wrong && fine && ACCOUNT_WARN_PREFIX.has(wrong.said.word)) {
    return brief(`Account ${wrong.said.word.toLowerCase()}`, 'warn')
  }
  return (wrong || fine || used[0]).said
}

/**
 * 구독 줄의 짧은 상태. `row` · `status` · `facts` 는 `providerRowState` 에 넘긴 값 그대로이고(마지막 답으로 다시 선 줄도 옛 답이 고른 단추를 근거로 읽는다), 나머지는 화면이 아는 사정이다:
 *   signingIn(이 줄의 로그인 카드가 열려 있다) · review(검토 전이라 꺼졌다) · duplicate(이미 이어진 계정으로 로그인했다) · accounts(계정 목록의 상태들 - 있으면 그것들을 모은 낱말이다)
 */
export function subscriptionWord(row, status, facts = {}, { accounts = [], ...extra } = {}) {
  const said = pressing(extra) || (accounts.length ? accountsWord(accounts) : stateWord(row, status, facts))
  // 이어진 CLI(Cursor)의 줄은 사람이 고칠 것 · 꺼짐 · 확인 중이 아니면 어디로 이어졌는지를 말한다
  return row.successor && said.tone !== 'warn' && !/^(Off|Checking|Signing in)/.test(said.word) ? brief(`Now ${row.successor.name}`) : said
}

const pressing = ({ signingIn, review, duplicate }) => (signingIn ? brief('Signing in') : review ? brief('Needs review', 'warn') : duplicate ? brief('Already connected', 'warn') : null)

function stateWord(row, status, facts) {
  const view = rowState(row, status, facts)
  if (view.on !== false && status?.readiness?.reason_code === 'model_disabled') return brief('Model disabled', 'warn')
  // 들인 뒤의 `Installed` 는 로그인을 확인할 수 없다는 것뿐이고, 들이기 전의 것은 아직 쓰지 않는다는 말이다
  const installed = row.agentId || row.hasAccounts ? calm('Installed') : brief('Installed')
  // 키만 넣어 둔 줄 - 쓰려면 남은 일이 있다
  const waiting = row.key && facts.keySaved
  switch (view.state) {
    case 'connected': return calm(row.harness === 'hermes' ? 'Connected' : row.ready || 'Signed in', 'ok')
    case 'signed-out': return brief(row.key ? 'Key missing' : 'Signed out', 'warn')
    case 'removed': return brief('Off')
    case 'not-installed': return brief('Not installed', waiting ? 'warn' : 'unknown')
    case 'not-added': return waiting ? brief('Not turned on', 'warn') : installed
    case 'checking': return calm('Checking')
    case 'unknown':
      if (view.meta === 'Already connected') return brief(view.meta, 'warn')
      if (view.meta === 'Installation unknown') return brief(view.meta)
      if (view.meta === 'Checking sign-in') return calm(view.meta)
      if (view.meta === 'Checking installation') return calm('Checking')
      return view.action ? installed : brief('Status unavailable')
    default: return installed
  }
}

/** 구독 상세의 상태 줄 `{ tone, lines }` - 로그인을 확인했으면 낱말 대신 누구인지(`Signed in as …`)가 서고, 할 일이 남았으면 그 낱말이 앞이다. 계정 목록이 선 상세에는 쓰지 않는다 - 계정마다 제 줄이 말한다 */
export function subscriptionFacts(row, status, facts = {}, extra = {}) {
  const own = pressing(extra) || stateWord(row, status, facts)
  const view = rowState(row, status, facts)
  const who = view.state === 'connected' ? view.meta : ''
  return { tone: own.tone, lines: (own.tone === 'ok' && who ? [who] : [own.word, who]).filter(Boolean) }
}

/** Other providers 줄의 짧은 상태 - 엔진 전용 줄은 Chat 의 켜짐, 기반 에이전트는 상태 낱말이다 */
export function otherProviderWord(row, status, engines = null) {
  if (row?.kind === 'engine') {
    if (row.engine?.useInChat !== true) return brief('Off')
    const { word, tone } = engineStateWord(row.engine, enginesOf(engines))
    return NEEDS_YOU.has(word) ? brief(word, 'warn') : calm('Chat only', tone === 'ok' || tone === 'live' ? 'ok' : 'unknown')
  }
  if (row?.agent?.enabled === false) return brief('Off')
  if (status == null) return calm('Checking')
  const { word, tone } = statusWord(status)
  if (word === 'Unknown') return brief('Status unavailable')
  if (NEEDS_YOU.has(word) || word === 'Already connected') return brief(word, 'warn')
  return signedInAs(status) ? calm('Signed in', 'ok') : calm(word, tone === 'ok' ? 'ok' : 'unknown')
}

/** 다른 공급자 상세의 상태 줄 `{ tone, lines }` - 구독의 것(`subscriptionFacts`)과 같은 규칙이고, Chat 이나 팀에서만 도는 것은 그 말이 뒤에 선다 */
export function otherProviderFacts(row, status, engines = null) {
  const { word, tone } = otherProviderWord(row, status, engines)
  if (row?.kind === 'engine') return { tone, lines: [word === 'Chat only' ? '' : word, authTag(row.engine?.instance) || CHAT_ONLY].filter(Boolean) }
  const teams = row?.agent?.enabled !== false && status != null ? teamsOnlyLine(engines, row?.id, terminalOnly(row.agent))?.text : ''
  return { tone, lines: [(word === 'Signed in' && signedInAs(status)) || word, teams].filter(Boolean) }
}

/** 이 PC 의 연결로 지금 부를 수 있는 봇인가 - 철회했거나 로그인할 길이 없는 연결의 옛 연락은 `Connected` 의 근거가 아니다 */
export const botCanCall = (row) => Boolean(live(row?.conn) && (row.auth !== 'oauth' || row.oauthReady || row.key?.issued_at))

/** 개인 에이전트 줄의 짧은 상태 - Nabla 는 봇이 열쇠를 쓰거나 로그인을 마쳤는지 볼 수 없어 이 PC 에 있는 것만 말한다 */
export function botWord(row) {
  if (row?.state === 'unknown') return calm('Checking')
  if (row?.key?.issued_at) return calm('Connection key')
  return row?.oauthReady ? calm('Ready to sign in') : brief('No key yet')
}

/** 저장한 키의 짧은 상태 */
export const keyWord = () => calm('API key')

/** 이 PC 에 이어진 것으로 보고 왼쪽 목록에 세울 개인 에이전트인가 - 열쇠가 있거나 OAuth 가 설정된 봇, 사람이 만든 연결(`conn:`) */
export const botLinked = (row) => Boolean(row && (row.key?.issued_at || row.oauthReady || String(row.id).startsWith('conn:')))

/**
 * 클라우드의 봇이 이 PC 에 닿는가(`GET /api/connect/status`): 'linked'(이미 이어졌다) · 'ready'(봇에 로그인할 때 이 PC 를 고를 수 있다) · 'waiting'(켰지만 아직 온라인이 아니다) ·
 * 'off'(먼저 켤 것이 있다) · null(모른다). 봇의 로그인 화면은 그때 온라인인 이 PC 만 보여 주므로(D756), 화면은 연결 단추보다 먼저 이것을 말한다
 */
export function pcReach(status) {
  const pc = status?.this_device
  if (!pc || typeof pc !== 'object') return null
  if (status.signed_in !== true || pc.host_enabled !== true || pc.allow_remote_mcp === false) return 'off'
  if (pc.tunnel_connected !== true || pc.relay_online === false) return 'waiting'
  return pc.pc_home?.paired === true ? 'linked' : 'ready'
}
