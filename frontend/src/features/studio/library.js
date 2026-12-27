// Studio 의 Tools · MCP 보기가 쓰는 순수 함수(D769) - 서버의 상태와 대상, 명령 한 줄 읽기, 툴의 입력 찾기와 점검, 코드 툴의 시험(D805), 시작 템플릿.
// node 시험이 표로 잰다(tests/surface/test_studio_library_logic.py). 규칙은 서버(backend/studio_tools.py · backend/mcp/registry.py)와 같고 문은 서버다.
import { freeId } from '../../lib/freeId.js'
import { outerLabel } from '../../lib/privateText.js'

export const serverName = (server) => outerLabel(server.name || server.id, server.id)
export const serverNotes = (server) => outerLabel(server.notes || '', '')

/** 이름 → 아직 쓰이지 않는 툴 id */
export const toolIdOf = (name, taken = []) => freeId(name, taken, { fallback: 'tool' })

/* ── 툴의 글 ── */

const INPUT = /\{\{([a-zA-Z][a-zA-Z0-9_]{0,63})(?:\|[a-z]+)?\}\}/g          // 대화의 카드가 지은 툴은 `{{name|upper}}` 도 쓴다 - 읽을 때만 안다
export const TEMPLATE_MAX = 8192
const CODE_MAX = 12_000
const tooLong = (most) => `Keep it under ${most.toLocaleString('en-US')} characters`
const INPUTS_MAX = 32

/** 템플릿 글을 `{ text, input }` 조각으로 가른다 - 입력 자리는 `input` 에 그 이름이 든다 */
export function templateParts(text) {
  const parts = []
  let at = 0
  for (const found of String(text || '').matchAll(INPUT)) {
    if (found.index > at) parts.push({ text: text.slice(at, found.index), input: null })
    parts.push({ text: found[0], input: found[1] })
    at = found.index + found[0].length
  }
  if (at < String(text || '').length) parts.push({ text: text.slice(at), input: null })
  return parts
}

export const inputsOf = (text) => [...new Set(templateParts(text).map((part) => part.input).filter(Boolean))]

function templateProblem(text) {
  if (!text.trim()) return 'Write the text first'
  if (text.length > TEMPLATE_MAX) return tooLong(TEMPLATE_MAX)
  if (/\{\{|\}\}/.test(templateParts(text).filter((part) => part.text !== `{{${part.input}}}`).map((part) => part.text).join(' '))) return 'Write each input like {{topic}}'
  return inputsOf(text).length > INPUTS_MAX ? `Use at most ${INPUTS_MAX} inputs` : ''
}

function pointerProblem(text) {
  if (!text.startsWith('/')) return 'Start with / like /items/0/name'
  return /~(?![01])/.test(text) ? 'Write ~ as ~0 and / as ~1' : ''
}

function codeProblem(text) {
  if (!text.trim()) return 'Write the code first'
  return text.length > CODE_MAX ? tooLong(CODE_MAX) : ''
}

/** 시험은 사람이 고칠 때만 JSON 글이다 - 칸마다의 꼴은 서버가 잰다 */
export const testsText = (tests = []) => JSON.stringify(tests, null, 2)
export function testsOf(text) {
  try {
    const tests = JSON.parse(text)
    return Array.isArray(tests) ? tests : null
  } catch { return null }
}

const EXPRESSION = { template: templateProblem, json_pointer: pointerProblem, model: (text) => (text.length > TEMPLATE_MAX ? tooLong(TEMPLATE_MAX) : ''), script: codeProblem }

/** 고치는 중인 툴에서 비었거나 틀린 칸 - `{ 칸: 까닭 }`, 없으면 빈 객체 */
export function toolProblems(draft) {
  const problems = {
    name: draft.name.trim() ? '' : 'Name the tool',
    description: draft.description.trim() ? '' : 'Say when an agent should use it',
    expression: EXPRESSION[draft.operation]?.(draft.expression) || '',
    tests: draft.operation === 'script' && !testsOf(draft.tests) ? 'Keep it a list in JSON' : '',
    model: draft.operation === 'model' && !draft.model ? 'Choose a model' : '',
    serverId: draft.operation === 'mcp' && !draft.serverId ? 'Pick a server' : '',
    toolName: draft.operation === 'mcp' && draft.serverId && !draft.toolName ? 'Pick a tool' : '',
  }
  return Object.fromEntries(Object.entries(problems).filter(([, problem]) => problem))
}

/* ── 코드로 만든 툴(D805) ── */

/** 해 보기의 칸들 - 코드 툴은 서버가 함수에서 읽은 것이고, 나머지는 글 칸이다 */
export const fieldsOf = (tool) => tool.inputs || tool.parameters.map((name) => ({ name, kind: 'text', required: true, about: '' }))
const YES_NO = [{ value: 'true', label: 'Yes' }, { value: 'false', label: 'No' }]
export const choicesOf = (input) => (input.kind === 'boolean' ? YES_NO : input.choices?.map((value) => ({ value, label: value })) || null)

/** 부를 때 보낼 값 - 코드 툴에서 비운 칸은 보내지 않아야 함수의 기본값이 선다 */
export function argumentsOf(tool, values) {
  const fields = fieldsOf(tool)
  return Object.fromEntries((tool.inputs ? fields.filter(({ name }) => values[name]) : fields).map(({ name }) => [name, values[name] || '']))
}

const BRIEF = 80
const brief = (value) => {
  const text = JSON.stringify(value) ?? ''
  return text.length > BRIEF ? `${text.slice(0, BRIEF)}…` : text
}

/** 시험 하나가 넣는 값과 나와야 할 답 */
export function testLine({ arguments: given, expect, contains, error }) {
  const answer = error != null ? `refuses with ${brief(error)}` : contains != null ? `has ${brief(contains)}` : brief(expect)
  return `${Object.entries(given).map(([name, value]) => `${name}: ${brief(value)}`).join(', ')} → ${answer}`
}

/** 빈 도서관과 새 툴이 여는 시작 템플릿 */
export const STARTERS = Object.freeze([
  { id: 'email', name: 'Email draft', description: 'A short email with a sign-off', icon: 'mail', operation: 'template',
    expression: 'Subject: {{subject}}\n\nHi {{name}},\n\n{{message}}\n\nThanks,\n{{sender}}' },
  { id: 'meeting', name: 'Meeting notes', description: 'Decisions and next steps', icon: 'clipboard', operation: 'template',
    expression: '# {{title}}\n\n{{date}}\n\n## Decisions\n{{decisions}}\n\n## Next steps\n{{next_steps}}' },
  { id: 'bug', name: 'Bug report', description: 'Steps, expected and actual', icon: 'wrench', operation: 'template',
    expression: '## {{summary}}\n\n**Steps**\n{{steps}}\n\n**Expected**\n{{expected}}\n\n**Actual**\n{{actual}}' },
  { id: 'release', name: 'Release notes', description: "What's new and what's fixed", icon: 'megaphone', operation: 'template',
    expression: '## {{version}}\n\n### New\n{{added}}\n\n### Fixed\n{{fixed}}' },
  { id: 'image', name: 'Image prompt', description: 'One style for a set of images', icon: 'palette', operation: 'template',
    expression: 'A picture of {{subject}} in {{style}} style, {{lighting}} lighting, {{mood}} mood' },
  { id: 'json', name: 'JSON value', description: 'One value out of a JSON answer', icon: 'code', operation: 'json_pointer', expression: '/items/0/name' },
])

/* ── MCP 서버 ── */

// 명령 한 줄과 인자들은 서로의 역이다 - 이름만 고친 저장도 이 길을 지나므로 인자가 한 글자라도 달라지면 멀쩡하던 서버가 깨진다. 역슬래시는 `"` 바로 앞에서만 뜻이 있어(Windows 의 규칙)
// 경로가 그대로 남는다: 짝수 개면 그 반이 글자이고 따옴표가 열리거나 닫히며, 홀수 개면 따옴표도 글자다
const quoted = (word) => (word && !/[\s"']/.test(word) ? word : `"${word.replace(/(\\*)("|$)/g, (_, slashes, quote) => slashes + slashes + (quote && '\\"'))}"`)

/** 서버의 명령 한 줄 - 비었거나 빈칸 · 따옴표가 든 인자는 따옴표로 싼다 */
export const commandLine = (server) => [...(server.command ? [server.command] : []), ...(server.args || [])].map(quoted).join(' ')

/** 명령 한 줄 → `[명령, 인자들]`. 짝이 없는 작은따옴표는 글자다(`it's`) */
export function splitCommand(line) {
  const words = []
  let word = null                       // 아직 시작하지 않은 낱말 - `""` 는 시작했고 비어 있다
  let open = false
  let rest = String(line || '')
  const take = (text, length) => { word = (word ?? '') + text; rest = rest.slice(length) }
  while (rest) {
    const quote = /^(\\*)"/.exec(rest)
    const single = !open && /^'([^']*)'/.exec(rest)
    if (quote) {
      const slashes = quote[1].length
      if (slashes % 2 === 0) open = !open
      take('\\'.repeat(slashes >> 1) + (slashes % 2 ? '"' : ''), quote[0].length)
    } else if (single) take(single[1], single[0].length)
    else if (open || !/\s/.test(rest[0])) take(rest[0], 1)
    else {
      if (word !== null) words.push(word)
      word = null
      rest = rest.trimStart()
    }
  }
  if (word !== null) words.push(word)
  return [words[0] || '', words.slice(1)]
}

/** 목록 줄의 둘째 글 - 원격은 호스트, 로컬은 명령이다. 메일이 든 글은 싣지 않는다 */
export function serverTarget(server) {
  if (server.transport !== 'http') return outerLabel(commandLine(server), '')
  try { return new URL(server.url).host } catch { return '' }
}

/** 지금 이 서버가 되는가 - `{ tone, word, why }`. tone 은 상태 점의 이름(ok · off · err)이다 */
export function serverState(server) {
  if (server.enabled === false) return { tone: 'off', word: 'Off', why: '' }
  if (server.checking) return { tone: 'off', word: 'Checking', why: '' }
  if (server.connectable) return { tone: 'ok', word: 'Ready', why: '' }
  const missing = (server.secrets || []).filter((secret) => !secret.configured).map((secret) => secret.env)
  return missing.length ? { tone: 'err', word: missing.length === 1 ? 'Needs a key' : 'Needs keys', why: missing.join(', ') } : { tone: 'err', word: "Can't connect", why: server.reason || '' }
}

/** 저장 라우트가 받는 칸만 - 목록이 붙인 계산 값(connectable · secrets …)은 보내지 않는다 */
export function serverBody(server) {
  const http = server.transport === 'http'
  return {
    id: server.id, name: server.name || server.id, transport: http ? 'http' : 'stdio', enabled: server.enabled !== false, notes: server.notes || '',
    env: server.env || {}, secret_env: server.secret_env || [],
    ...(http ? { url: server.url || '', headers: server.headers || {} } : { command: server.command || '', args: server.args || [], cwd: server.cwd || null }),
  }
}

const ENV_NAME = /^[A-Z][A-Z0-9_]{0,63}$/

/** 고치는 중인 서버에서 비었거나 틀린 칸. `variables` 의 까닭은 줄의 id 가 열쇠다 */
export function serverProblems(draft) {
  const problems = {}
  if (!draft.name.trim()) problems.name = 'Name the server'
  if (draft.transport === 'http') {
    let url = null
    try { url = new URL(draft.url.trim()) } catch { /* 아래에서 말한다 */ }
    if (!url || !['http:', 'https:'].includes(url.protocol)) problems.url = 'Start with https://'
  } else if (!splitCommand(draft.command)[0]) problems.command = 'Write the command that starts it'
  const seen = new Set()
  const variables = {}
  for (const row of draft.variables) {
    const name = row.name.trim()
    if (!name && !row.value) continue
    if (!ENV_NAME.test(name)) variables[row.id] = 'Use capital letters, digits and _'
    else if (seen.has(name)) variables[row.id] = 'This name is already used'
    seen.add(name)
  }
  if (Object.keys(variables).length) problems.variables = variables
  return problems
}
