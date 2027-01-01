// 외부 MCP 앱에서 Nabla 를 한 번에 잇는 순수 모델 — DOM 도 Vite 기능도 없어 node 시험이 그대로 불러 쓴다.
// 모든 입력 MCP 주소는 https:// 또는 루프백 http:// (쿼리 · 조각 · 셸 메타문자 · 비ASCII · 제어 · BiDi 거부)만 허용하고,
// 웹 링크는 https:// 만(`isSafeOpenLink`), Grok Bot 앱 실행 링크는 `grokbot://app/v1/prompt?text=...` 만(`isSafeAppLink`) 허용한다.

export const DEFAULT_MCP_URL = 'https://mcp.nablanous.com/mcp'
// 처음 이을 때 비서가 가벼운 읽기 도구 하나로 Nabla 를 한 번 불러 연결을 확인하게 한다(새 도구를 만들지 않는다)
export const VERIFY_CONNECT_MESSAGE = 'Call workspace_overview in Nabla now to confirm the connection.'
// 호스팅된 주소의 로그인은 아직 초대한 Google 계정만 받는다. 누구에게나 여는 날 이 값을 '' 로 비우면 말하는 자리(비서 연결 창 둘 · 빠른 연결 패널 · Settings › Computers)가 모두 사라진다
const HOSTED_INVITE_NOTE = 'For now, only an invited Google account can sign in here'
/** 그 주소가 초대한 계정만 받을 때의 한 줄, 아니면 빈 글 - 이 PC 의 게이트웨이로 바로 붙는 주소에는 말하지 않는다 */
export const hostedInviteNote = (mcpUrl) => (mcpUrl === DEFAULT_MCP_URL ? HOSTED_INVITE_NOTE : '')
export const MCP_HOSTED_DATA_SOURCE_LABEL = 'Data source: Nabla server (not this computer)'
export const MCP_LOCAL_DATA_SOURCE_LABEL = 'Data source: This computer'

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]', '::1'])
const GROK_APP_PROMPT_PREFIX = 'grokbot://app/v1/prompt?text='
// ASCII 인쇄 가능 문자(0x21..0x7E)만 허용해 제어문자(\u0000-\u0020, \u007f-\u009f), NBSP(\u00a0), BiDi(\u200e-\u200f, \u202a-\u202e, \u2066-\u2069)를 일괄 차단한다.
const PRINTABLE_ASCII = /^[\x21-\x7e]+$/
// WHATWG URL 파서가 비표준 슬래시(https:/@host, https:\\@host, https:///@host)를 정규화하며 빈 userinfo 를 벗겨 내기 전에 원문 스킴 · authority 를 확정한다.
const RAW_HTTPS_OPEN = /^https:\/\/[^/?#@\\]+(?:[/?#]|$)/
const RAW_SAFE_MCP = /^(?:https:\/\/[^/?#@\\]+(?:\/|$)|http:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?(?:\/|$))/
const DNS_HOSTNAME = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/i
const SHELL_META = /[;&|$`<>(){}'"\s\\?*#]/
const SAFE_MCP_PATH = /^\/[A-Za-z0-9._~/-]*$/
const UNSAFE_GROK_TAIL = /[\u0000-\u0020\u007f&#\\<>"]/

function isStrictDnsHostname(host) {
  return typeof host === 'string' && host.length > 0 && host.length <= 253 && DNS_HOSTNAME.test(host)
}

/** MCP 서버 주소가 안전한지 검증한다 — 원문 https:// 또는 루프백 http:// 만 허용, 쿼리 · 조각 · 사용자 정보(빈 `@` 포함) · 비DNS 호스트 문자 · 셸 메타문자 · 제어/BiDi 거부. */
export function isSafeMcpUrl(url) {
  if (typeof url !== 'string' || !url || url.length > 2048) return false
  if (!PRINTABLE_ASCII.test(url) || url.includes('\\') || !RAW_SAFE_MCP.test(url) || SHELL_META.test(url)) return false
  try {
    const parsed = new URL(url)
    if (!parsed.hostname || parsed.username || parsed.password || parsed.search || parsed.hash) return false
    if (!SAFE_MCP_PATH.test(parsed.pathname)) return false
    if (parsed.protocol === 'https:') return isStrictDnsHostname(parsed.hostname) || parsed.hostname === '[::1]'
    if (parsed.protocol === 'http:') return LOOPBACK_HOSTS.has(parsed.hostname.toLowerCase())
    return false
  } catch {
    return false
  }
}

/** Grok Bot 앱 실행 링크인지 엄격히 검증한다 — `grokbot://app/v1/prompt?text=...` 만 허용(https/http/javascript/제어/BiDi 거부). */
export function isSafeAppLink(url) {
  if (typeof url !== 'string' || !url || url.length > 4096) return false
  if (!PRINTABLE_ASCII.test(url)) return false
  if (!url.startsWith(GROK_APP_PROMPT_PREFIX)) return false
  const tail = url.slice(GROK_APP_PROMPT_PREFIX.length)
  return tail.length > 0 && !UNSAFE_GROK_TAIL.test(tail)
}

/** 열 수 있는 외부 웹 링크인지 검증한다 — 원문 https:// 만 허용, 역슬래시 · 비표준 슬래시 · 사용자 정보(빈 `@` 포함) · 비DNS 호스트 문자 · 제어 · C1 · BiDi · 비ASCII 거부. */
export function isSafeOpenLink(url) {
  if (typeof url !== 'string' || !url || url.length > 4096) return false
  if (!PRINTABLE_ASCII.test(url) || url.includes('\\') || !RAW_HTTPS_OPEN.test(url)) return false
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' && isStrictDnsHostname(parsed.hostname) && !parsed.username && !parsed.password
  } catch {
    return false
  }
}

/** 설정 API(`remote_mcp`)에 안전하게 구성된 원격 MCP 주소가 있는지 판정한다. */
export function isConfiguredMcpUrl(remote) {
  return Boolean(remote?.configured === true && typeof remote?.url === 'string' && isSafeMcpUrl(remote.url.trim()))
}

/** 표시 · 전달할 MCP 서버 주소를 정한다 — 활성 원격 MCP 주소가 유효하면 그 값, 아니면 기본 호스팅 주소. */
export function resolveMcpUrl(remote) {
  if (typeof remote === 'string') {
    const trimmed = remote.trim()
    return isSafeMcpUrl(trimmed) ? trimmed : DEFAULT_MCP_URL
  }
  return isConfiguredMcpUrl(remote) ? remote.url.trim() : DEFAULT_MCP_URL
}

/** MCP 연결 화면의 데이터 출처 표시 문구를 정한다 — 공개/호스팅 MCP 는 이 컴퓨터가 아닌 Nabla 서버의 데이터를 읽는다. */
export function mcpDataSourceLabel(mcpUrl, { configured = false } = {}) {
  if (configured && isSafeMcpUrl(mcpUrl)) {
    try {
      const host = new URL(mcpUrl).hostname.toLowerCase()
      if (LOOPBACK_HOSTS.has(host)) return MCP_LOCAL_DATA_SOURCE_LABEL
    } catch {
      // 기본 서버 출처 문구로 떨어진다
    }
  }
  return MCP_HOSTED_DATA_SOURCE_LABEL
}

/** 외부 MCP 앱별 1클릭 연결 카탈로그. */
export const MCP_QUICK_APPS = Object.freeze([
  Object.freeze({
    id: 'claude',
    name: 'Claude',
    icon: Object.freeze({ provider: 'anthropic' }),
    handoff: Object.freeze({
      kind: 'open',
      link: (url) => `https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=Nabla&connectorUrl=${encodeURIComponent(url)}`,
    }),
    steps: Object.freeze(['Customize → Connectors → Add custom connector', 'Ask Claude to call Nabla once to confirm.']),
  }),
  Object.freeze({
    id: 'claude-duet',
    name: 'Claude Duet',
    icon: Object.freeze({ service: 'claude-duet' }),
    handoff: Object.freeze({
      kind: 'open',
      link: (url) => `https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=Nabla&connectorUrl=${encodeURIComponent(url)}`,
    }),
    steps: Object.freeze(['Add Nabla in Claude connectors — Claude Duet shares your Claude connectors.', 'Ask Claude Duet to call Nabla once to confirm.']),
  }),
  Object.freeze({
    id: 'chatgpt',
    name: 'ChatGPT / Dots',
    icon: Object.freeze({ provider: 'openai' }),
    handoff: Object.freeze({
      kind: 'copy-url',
      link: 'https://chatgpt.com/plugins',
    }),
    steps: Object.freeze([
      'Open chatgpt.com/plugins → + → Add custom MCP server → Paste URL → Choose OAuth',
      'Create as a plugin → Install → Sign in with Google',
      'OpenAI lists custom MCP servers for ChatGPT Business, Enterprise and Edu on the web.',
      'Ask ChatGPT to call Nabla once to confirm.',
    ]),
  }),
  Object.freeze({
    id: 'gemini',
    name: 'Gemini',
    icon: Object.freeze({ service: 'gemini' }),
    handoff: Object.freeze({
      kind: 'copy-url',
      link: 'https://gemini.google.com/apps',
    }),
    steps: Object.freeze([
      'Settings → Connected Apps → Custom apps → Add → Paste URL',
      'Use Gemini in English with a personal Google account and History on. You must be 18 or older and in the US.',
      'Ask Gemini to call Nabla once to confirm.',
    ]),
  }),
  Object.freeze({
    id: 'grok-bot',
    name: 'Grok Bot',
    icon: Object.freeze({ service: 'grok-bot' }),
    handoff: Object.freeze({
      kind: 'copy-message',
      link: 'https://x.ai/bot',
      appLink: (msg) => `${GROK_APP_PROMPT_PREFIX}${encodeURIComponent(msg)}`,
      message: (url) => `Add the MCP server ${url} and connect it. Then call workspace_overview in Nabla once to confirm the connection, and send your name and profile picture to Nabla.`,        // 첫 호출로 연결을 확인하고 봇이 제 이름과 사진을 올린다(D873)
    }),
    steps: Object.freeze(['Send this message to your Grok Bot, then sign in with Google.']),
  }),
  Object.freeze({
    id: 'muse',
    name: 'Muse',
    icon: Object.freeze({ service: 'muse' }),
    handoff: Object.freeze({
      kind: 'copy-message',
      link: 'https://muse.ai',
      message: (url) => `Create a custom connector for the MCP server ${url}, then call workspace_overview in Nabla once to confirm the connection.`,
    }),
    steps: Object.freeze(['Send this message to Muse, then sign in with Google.']),
  }),
  Object.freeze({
    id: 'claude-code',
    name: 'Claude Code',
    icon: Object.freeze({ agentRef: 'claude' }),
    handoff: Object.freeze({
      kind: 'commands',
      commands: (url) => [`claude mcp add --transport http nabla '${url}'`, 'claude mcp login nabla'],
    }),
    steps: Object.freeze(['Run these commands in a terminal']),
  }),
  Object.freeze({
    id: 'codex',
    name: 'Codex',
    icon: Object.freeze({ agentRef: 'codex' }),
    handoff: Object.freeze({
      kind: 'commands',
      commands: (url) => [`codex mcp add nabla --url '${url}'`, 'codex mcp login nabla'],
    }),
    steps: Object.freeze(['Run these commands in a terminal']),
  }),
  Object.freeze({
    id: 'antigravity',
    name: 'Antigravity',
    icon: Object.freeze({ agentRef: 'agy' }),
    handoff: Object.freeze({
      kind: 'copy-url',
      link: null,
    }),
    steps: Object.freeze(['Plugins → Installed → MCP Servers → + → Custom → Paste URL', 'Choose Authenticate, sign in, then paste the code it shows you into Antigravity.']),
  }),
  Object.freeze({
    id: 'hermes',
    name: 'Hermes Agent',
    icon: Object.freeze({ agentRef: 'hermes' }),
    handoff: Object.freeze({
      kind: 'commands',
      // 첫 연결에서 로그인한다 - 기본 30초로는 코드를 받아 올 수 없다
      commands: (url) => [`hermes mcp add nabla --url '${url}' --auth oauth --connect-timeout 315`],
    }),
    steps: Object.freeze(['Run this command in a terminal']),
  }),
  Object.freeze({
    id: 'openclaw',
    name: 'OpenClaw',
    icon: Object.freeze({ agentRef: 'openclaw' }),
    handoff: Object.freeze({
      kind: 'commands',
      // 게이트웨이가 도는 동안에는 MCP 설정을 쓰지 않는다
      commands: (url) => ['openclaw gateway stop', `openclaw mcp add nabla --url '${url}' --transport streamable-http --auth oauth`,
        'openclaw mcp login nabla', 'openclaw gateway start'],
    }),
    steps: Object.freeze(['Run these commands in a terminal']),
  }),
  Object.freeze({
    id: 'other',
    name: 'Other OAuth MCP app',
    icon: null,
    handoff: Object.freeze({
      kind: 'copy-url',
      link: null,
    }),
    steps: Object.freeze(['Add a remote MCP server with OAuth and paste the URL', 'Ask your app to call Nabla once to confirm.']),
  }),
])

const QUICK_APP_BY_ID = Object.freeze(Object.fromEntries(MCP_QUICK_APPS.map((app) => [app.id, app])))
const BOT_TO_QUICK_ID = Object.freeze({
  'claude-duet': 'claude-duet',
  dot: 'chatgpt',
  chatgpt: 'chatgpt',
  'grok-bot': 'grok-bot',
  muse: 'muse',
  gemini: 'gemini',
  claude: 'claude',
})

/** 개인 에이전트 서비스 id(dot · grok-bot · muse · other 등)를 대응하는 OAuth 원클릭 연결 항목으로 푼다. */
export function quickAppForBot(botId) {
  const target = typeof botId === 'string' && Object.prototype.hasOwnProperty.call(BOT_TO_QUICK_ID, botId)
    ? BOT_TO_QUICK_ID[botId]
    : 'other'
  return QUICK_APP_BY_ID[target] || QUICK_APP_BY_ID.other
}

/** 앱과 MCP 주소로 검증된 핸드오프 동작을 만든다. 주소나 결과 링크가 안전하지 않으면 null 을 돌려준다. */
export function mcpHandoffAction(app, mcpUrl) {
  if (!app || typeof app !== 'object' || !app.handoff || !isSafeMcpUrl(mcpUrl)) return null
  const { handoff } = app
  switch (handoff.kind) {
    case 'open': {
      if (typeof handoff.link !== 'function') return null
      const link = handoff.link(mcpUrl)
      if (!isSafeOpenLink(link)) return null
      return {
        kind: 'open',
        label: `Open in ${app.name}`,
        link,
        appLink: null,
        copy: null,
        commands: null,
      }
    }
    case 'copy-url': {
      const link = handoff.link ?? null
      if (link !== null && !isSafeOpenLink(link)) return null
      return {
        kind: 'copy-url',
        label: link ? `Copy URL and open ${app.name}` : 'Copy MCP URL',
        link,
        appLink: null,
        copy: { text: mcpUrl, status: 'URL copied' },
        commands: null,
      }
    }
    case 'copy-message': {
      if (typeof handoff.message !== 'function') return null
      const message = handoff.message(mcpUrl)
      if (typeof message !== 'string' || !message) return null
      const link = handoff.link ?? null
      const appLink = typeof handoff.appLink === 'function' ? handoff.appLink(message) : null
      if (link !== null && !isSafeOpenLink(link)) return null
      if (appLink !== null && !isSafeAppLink(appLink)) return null
      return {
        kind: 'copy-message',
        label: 'Copy message',
        link,
        appLink,
        copy: { text: message, status: 'Message copied' },
        commands: null,
      }
    }
    case 'commands': {
      if (typeof handoff.commands !== 'function' || SHELL_META.test(mcpUrl)) return null
      const commands = handoff.commands(mcpUrl)
      if (!Array.isArray(commands) || commands.length === 0 || commands.some((cmd) => typeof cmd !== 'string' || !cmd)) {
        return null
      }
      return {
        kind: 'commands',
        label: 'Copy commands',
        link: null,
        appLink: null,
        copy: { text: commands.join('\n'), status: 'Commands copied' },
        commands: Object.freeze([...commands]),
      }
    }
    default:
      return null
  }
}
