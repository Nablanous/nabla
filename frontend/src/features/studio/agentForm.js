// Studio › Agents 의 폼이 읽는 표와 셈(D769) - 하네스마다 무엇을 고를 수 있고, 화면의 스위치 하나가 저장되는 설정의 어느 칸인가. 순수 모듈이다
// (tests/surface/test_studio_agent_form.py 가 서버의 표와 맞대 본다). 칸의 이름과 값은 서버(backend/studio_harness_builders.py)가 받는 그대로이고, 문은 서버다.
// 화면은 켜는 말만 한다 - 서버의 칸은 끄는 말(`disable_…` · `no_…`)이 많아 여기서 뒤집는다. 도구의 원래 이름은 툴팁에 남는다.
import { effortName } from '../../lib/chatStatus.js'
import { friendlyModelLabel, spokenName } from '../../lib/format.js'
import { freeId } from '../../lib/freeId.js'

export const TEXT_MAX = 8000
const ID = /^[a-z][a-z0-9_-]{0,31}$/
const MODEL = /^[A-Za-z0-9_./:@+-]{1,120}$/
const PROVIDER = /^[A-Za-z0-9_.-]{1,64}$/
const TOKEN = /^[A-Za-z0-9_*:+/-]{1,64}$/

/** 이름 → 아직 쓰이지 않는 에이전트 id. 서버의 id 는 글자로 시작하는 32자 안이다 - 뒤에 붙을 번호의 자리를 남긴다 */
export function agentIdOf(name, taken = []) {
  const id = freeId(name, [...taken, 'nabla', 'del', 'delp'], { fallback: 'agent', join: '-', max: 24 })
  return /^[a-z]/.test(id) ? id : agentIdOf(`agent ${name}`, taken)
}

/* ── 시작 값 ── 서버의 빈 칸 값은 하네스마다 달라서, 화면이 보이는 값을 늘 모두 보낸다 */

const START = {
  hermes: { source_profile: '', provider: '', model: '', effort: '', toolsets: null, max_turns: 20, connect_personal: false },
  claude: { model: '', effort: '', permission_mode: 'default', prompt_mode: 'append', allowed_tools: [], disallowed_tools: [], disable_slash_commands: false, strict_mcp: false, mcp: [] },
  codex: { model: '', effort: '', sandbox: 'workspace-write', web_search: 'default', prompt_mode: 'append', disable_subagents: false, max_concurrent_agents: null, max_depth: null, ignore_user_config: false },
  opencode: { mode: 'primary', model: '', variant: '', prompt_mode: 'append', permissions: {}, pure: false, disable_claude_code: false, mcp: [] },
  kimi: { model: '', effort: '', permission_mode: 'default', prompt_mode: 'append', allowed_tools: [], disallowed_tools: [], disable_fanout: false, max_swarm_concurrency: null },
  grok: { model: '', effort: '', permission_mode: 'acceptEdits', prompt_mode: 'append', allowed_tools: [], disallowed_tools: [], disable_web_search: false, disable_subagents: false, disable_memory: false, max_turns: null },
  gemini: { model: '', approval_mode: 'default', disable_extensions: false, extensions: [], allowed_mcp_servers: [] },
  pi: { provider: '', model: '', thinking: '', prompt_mode: 'append', no_builtin_tools: false, tools: [], exclude_tools: [], no_extensions: false, no_mcp: false, no_skills: false, no_context_files: false, offline: false },
  'prime-agent': { provider: '', model: '', thinking: '', prompt_mode: 'append', no_builtin_tools: false, tools: [], no_extensions: false, no_skills: false, no_context_files: false, offline: false, autonomous: false, autonomous_max_turns: null },
}

/** 숫자 칸 - `{ key, name, min, max }` */
const LIMITS = {
  hermes: [{ key: 'max_turns', name: 'Turn limit', min: 1, max: 100 }],
  codex: [{ key: 'max_concurrent_agents', name: 'Subagents at once', min: 1, max: 32 }, { key: 'max_depth', name: 'Subagent levels', min: 1, max: 8 }],
  kimi: [{ key: 'max_swarm_concurrency', name: 'Agents in a swarm', min: 1, max: 64 }],
  grok: [{ key: 'max_turns', name: 'Turn limit', min: 1, max: 100 }],
  'prime-agent': [{ key: 'autonomous_max_turns', name: 'Turns on its own', min: 1, max: 100, when: 'autonomous' }],
}
export const limitsOf = (harness, settings) => (LIMITS[harness] || []).filter((limit) => !limit.when || settings[limit.when])

/** 쉼표로 적는 이름 목록 칸 */
const LISTS = {
  gemini: [{ key: 'extensions', name: 'Only these extensions' }, { key: 'allowed_mcp_servers', name: 'Only these MCP servers' }],
  pi: [{ key: 'tools', name: 'Only these tools' }, { key: 'exclude_tools', name: 'Never these tools' }],
  'prime-agent': [{ key: 'tools', name: 'Only these tools' }],
}
export const listsOf = (harness) => LISTS[harness] || []

/** 저장된 설정(새 에이전트면 없다) → 폼의 값. 숫자와 목록은 사람이 치는 글이다 */
export function formSettings(harness, saved, options = {}) {
  const now = { ...START[harness], ...(harness === 'hermes' && { toolsets: options.default_toolsets || [] }), ...saved }
  for (const { key } of LIMITS[harness] || []) now[key] = now[key] == null ? '' : String(now[key])
  for (const { key } of listsOf(harness)) now[key] = (now[key] || []).join(', ')
  return now
}

const names = (text) => [...new Set(text.split(/[\s,]+/).filter(Boolean))]

/** 폼의 값 → 서버가 받는 설정 */
export function savedSettings(harness, form) {
  const out = { ...form }
  for (const { key, when } of LIMITS[harness] || []) out[key] = String(form[key]).trim() === '' || (when && !form[when]) ? START[harness][key] : Number(form[key])
  for (const { key } of listsOf(harness)) out[key] = names(form[key])
  for (const key of ['model', 'provider']) if (typeof out[key] === 'string') out[key] = out[key].trim()
  return out
}

/* ── 모델 · 강도 · 권한 ── */

const EFFORTS = {
  hermes: ['effort', 'efforts'], claude: ['effort', 'efforts'], codex: ['effort', 'efforts'], kimi: ['effort', 'efforts'], grok: ['effort', 'efforts'],
  opencode: ['variant', 'variants'], pi: ['thinking', 'thinking'], 'prime-agent': ['thinking', 'thinking'],
}
const MODES = {
  claude: ['permission_mode', 'permissions'], kimi: ['permission_mode', 'permissions'], grok: ['permission_mode', 'permissions'], codex: ['sandbox', 'sandboxes'], gemini: ['approval_mode', 'approval_modes'],
}
// 좁은 것부터 넓은 것으로 - `dontAsk` 는 미리 허락한 도구만 쓰고 나머지는 묻지 않고 거절한다
const MODE_WORDS = new Map([
  ['default', 'Default'], ['read-only', 'Read-only'], ['plan', 'Plan'], ['dontAsk', 'Allowed tools only'], ['workspace-write', 'Edit files'], ['acceptEdits', 'Auto-edit'],
  ['auto_edit', 'Auto-edit'], ['auto', 'Auto'], ['yolo', 'Full access'], ['bypassPermissions', 'Full access'], ['danger-full-access', 'Full access'],
])
const RUNS_AS = [{ value: 'primary', label: 'Main agent' }, { value: 'subagent', label: 'Subagent' }, { value: 'all', label: 'Main agent or subagent' }]

export const usesProvider = (harness) => 'provider' in START[harness]
export const modelLabel = (name) => friendlyModelLabel(null, name)

/** 강도 칸 `{ key, options }` - 그 하네스에 강도가 없으면 null */
export function effortChoice(harness, options) {
  const [key, list] = EFFORTS[harness] || []
  return key ? { key, options: options[list].map((value) => ({ value, label: value ? effortName(value) : 'Default' })) } : null
}

/** 권한 칸 `{ key, options }` - 좁은 것부터 */
export function modeChoice(harness, options) {
  const [key, list] = MODES[harness] || []
  if (!key) return null
  const order = [...MODE_WORDS.keys()]
  return { key, options: [...options[list]].sort((a, b) => order.indexOf(a) - order.indexOf(b)).map((value) => ({ value, label: MODE_WORDS.get(value) || spokenName(value) })) }
}

/* ── 도구 ── `[아이콘, 화면 이름, 하네스들이 부르는 이름들]` - 보이는 차례 그대로다. dsh 의 플러그인 id 는 앞의 `tool-` 을 뗀 이름이다(dshForm.js) */

const TOOLS = [
  ['read', 'Read files', ['Read', 'read', 'read_file']],
  ['read', 'Files', ['file', 'fs']],
  ['read', 'List folders', ['list_dir']],
  ['search', 'Find files', ['Glob', 'glob']],
  ['search', 'Search files', ['Grep', 'grep', 'fs-search']],
  ['edit', 'Edit files', ['Edit', 'edit', 'search_replace']],
  ['edit', 'Write files', ['Write', 'write']],
  ['edit', 'Notebooks', ['NotebookEdit']],
  ['shell', 'Terminal', ['Bash', 'bash', 'run_terminal_command', 'terminal']],
  ['shell', 'PowerShell', ['pwsh']],
  ['code', 'Run code', ['code_execution']],
  ['check', 'Code checks', ['lsp']],
  ['web', 'Web', ['web']],
  ['web', 'Web search', ['WebSearch', 'websearch', 'web_search']],
  ['web', 'Web pages', ['WebFetch', 'webfetch', 'web_fetch', 'FetchURL']],
  ['browser', 'Browser', ['browser']],
  ['screen', 'Computer', ['computer_use']],
  ['image', 'See images', ['vision', 'ReadMediaFile']],
  ['image', 'Make images', ['image_gen']],
  ['voice', 'Voice', ['tts']],
  ['agents', 'Subagents', ['Agent', 'task', 'delegation', 'subagent']],
  ['agents', 'Agent swarm', ['AgentSwarm']],
  ['workflow', 'Workflows', ['Workflow']],
  ['skill', 'Skills', ['skill', 'skills']],
  ['todo', 'To-dos', ['TodoWrite', 'TodoList', 'todowrite', 'todo']],
  ['todo', 'Goals', ['goal']],
  ['chat', 'Questions', ['clarify', 'ask-user']],
  ['memory', 'Memory', ['memory']],
  ['history', 'Past chats', ['session_search']],
  ['clock', 'Routines', ['cronjob']],
]
const PLACE = new Map(TOOLS.flatMap(([icon, name, raws], place) => raws.map((raw) => [raw, { icon, name, place }])))

/** 하네스가 부르는 이름 하나 → `{ icon, name, place }`. 표에 없는 이름은 그 글을 읽는 대로 적고 맨 뒤에 선다 */
export const toolFace = (raw) => PLACE.get(raw) || { icon: 'tool', name: spokenName(raw), place: TOOLS.length }
/** 줄들을 보이는 차례로 - 자리의 번호(`place`)는 떼어 낸다 */
export const inToolOrder = (lines) => [...lines].sort((a, b) => a.place - b.place).map(({ place, ...line }) => line)
/** 하네스의 도구 이름들 → 줄의 앞부분 `{ key, icon, name, title }` */
const toolLines = (raws) => inToolOrder(raws.map((raw) => ({ key: raw, title: raw, ...toolFace(raw) })))

const without = (list, name) => list.filter((one) => one !== name)
const withName = (list, name) => (list.includes(name) ? list : [...list, name])

// 켜고 끄는 도구(Kimi · Grok) - `allowed_tools` 가 비지 않으면 거기 든 것만 쓰고, `disallowed_tools` 는 언제나 빠진다
const reaches = (s, name) => (!s.allowed_tools.length || s.allowed_tools.includes(name)) && !s.disallowed_tools.includes(name)
function turnTool(s, all, name, on) {
  if (on) return { allowed_tools: s.allowed_tools.length ? withName(s.allowed_tools, name) : [], disallowed_tools: without(s.disallowed_tools, name) }
  if (!s.allowed_tools.length) return { disallowed_tools: withName(s.disallowed_tools, name) }
  const left = without(s.allowed_tools, name)
  // 남은 것이 없는 목록은 "모두" 로 읽힌다 - 그때는 모두 막은 목록으로 바꾼다
  return left.length ? { allowed_tools: left, disallowed_tools: without(s.disallowed_tools, name) } : { allowed_tools: [], disallowed_tools: [...all] }
}

const FANOUT = ['Agent', 'AgentSwarm']
const pick = (line, value, options, turn) => ({ ...line, value, options, turn })
const flip = (line, on, turn, more = {}) => ({ ...line, on, turn, ...more })
/** 끄는 말로 저장되는 스위치 - 켜짐이 `false` 다 */
const unless = (settings, key, icon, name, title = name) => flip({ key, icon, name, title }, !settings[key], (on) => ({ [key]: !on }))

const CLAUDE_RULES = [{ value: '', label: 'Default' }, { value: 'allow', label: 'Allow' }, { value: 'deny', label: 'Block' }]
const OPENCODE_RULES = [{ value: '', label: 'Default' }, { value: 'allow', label: 'Allow' }, { value: 'ask', label: 'Ask' }, { value: 'deny', label: 'Block' }]
const CODEX_WEB = [{ value: 'default', label: 'Default' }, { value: 'disabled', label: 'Off' }, { value: 'cached', label: 'Cached' }, { value: 'live', label: 'Live' }]

const KITS = {
  hermes: (s, options) => toolLines(options.toolsets).map((line) => {
    const on = s.toolsets.includes(line.key)
    // 빈 목록은 서버가 처음 값으로 되돌린다 - 마지막 하나는 끄지 못한다
    return flip(line, on, (next) => ({ toolsets: next ? withName(s.toolsets, line.key) : without(s.toolsets, line.key) }), on && s.toolsets.length === 1 ? { locked: 'Keep at least one tool' } : {})
  }),
  claude: (s, options) => toolLines(options.tools).map((line) => {
    const value = s.disallowed_tools.includes(line.key) ? 'deny' : s.allowed_tools.includes(line.key) ? 'allow' : ''
    return pick(line, value, CLAUDE_RULES, (next) => ({
      allowed_tools: next === 'allow' ? withName(s.allowed_tools, line.key) : without(s.allowed_tools, line.key),
      disallowed_tools: next === 'deny' ? withName(s.disallowed_tools, line.key) : without(s.disallowed_tools, line.key),
    }))
  }),
  codex: (s) => [
    pick({ key: 'web_search', icon: 'web', name: 'Web search', title: 'web_search' }, s.web_search, CODEX_WEB, (web_search) => ({ web_search })),
    unless(s, 'disable_subagents', 'agents', 'Subagents'),
  ],
  opencode: (s, options) => toolLines(options.tools).map((line) => pick(line, s.permissions[line.key] || '', OPENCODE_RULES, (next) => {
    const { [line.key]: _, ...others } = s.permissions
    return { permissions: next ? { ...others, [line.key]: next } : others }
  })),
  kimi: (s, options) => toolLines(options.tools).map((line) => {
    const fan = FANOUT.includes(line.key)
    return flip(line, reaches(s, line.key) && !(fan && s.disable_fanout), (on) => {
      // `disable_fanout` 은 두 도구를 한 번에 막은 것이다 - 하나를 만지면 도구마다의 목록으로 편다
      const now = fan && s.disable_fanout ? { ...s, disable_fanout: false, disallowed_tools: [...new Set([...s.disallowed_tools, ...FANOUT])] } : s
      return { disable_fanout: now.disable_fanout, disallowed_tools: now.disallowed_tools, ...turnTool(now, options.tools, line.key, on) }
    })
  }),
  grok: (s, options) => [
    ...toolLines(options.tools).map((line) => (line.key === 'web_search'
      ? flip(line, reaches(s, line.key) && !s.disable_web_search, (on) => (on ? { disable_web_search: false, ...turnTool(s, options.tools, line.key, true) } : { disable_web_search: true }))
      : flip(line, reaches(s, line.key), (on) => turnTool(s, options.tools, line.key, on)))),
    unless(s, 'disable_subagents', 'agents', 'Subagents'),
    unless(s, 'disable_memory', 'memory', 'Memory'),
  ],
  gemini: (s) => [unless(s, 'disable_extensions', 'plugin', 'Extensions')],
  pi: (s) => [
    unless(s, 'no_builtin_tools', 'tool', 'Built-in tools'), unless(s, 'no_skills', 'skill', 'Skills'), unless(s, 'no_extensions', 'plugin', 'Extensions'),
    unless(s, 'no_mcp', 'mcp', 'MCP servers'), unless(s, 'no_context_files', 'read', 'Project notes', 'AGENTS.md and CLAUDE.md'),
  ],
  'prime-agent': (s) => [
    unless(s, 'no_builtin_tools', 'tool', 'Built-in tools'), unless(s, 'no_skills', 'skill', 'Skills'), unless(s, 'no_extensions', 'plugin', 'Extensions'),
    unless(s, 'no_context_files', 'read', 'Project notes', 'AGENTS.md and CLAUDE.md'),
  ],
}

/** 하네스가 처음부터 가진 도구의 줄들 `{ key, icon, name, title }` - 스위치면 `on`(못 끄는 까닭은 `locked`), 고르기면 `value` 와 `options` 가 함께 온다.
 *  `turn(새 값)` 은 설정에 얹을 조각이다 */
export const kitRows = (harness, settings, options) => KITS[harness](settings, options)

/* ── 접힌 Advanced ── */

/** 드물게 만지는 스위치들 - 꼴은 도구의 줄과 같다. OpenCode 에는 없다 - 그 에이전트는 격리로 돌아 사람의 설정도 Claude Code 파일도 읽지 않는다(D721) */
export function advancedRows(harness, settings) {
  const s = settings
  const plain = (key, name, title = name) => flip({ key, name, title }, Boolean(s[key]), (on) => ({ [key]: on }))
  const rows = {
    claude: () => [
      unless(s, 'disable_slash_commands', '', 'Slash commands'),
      // 서버를 하나라도 붙이면 Claude Code 는 붙인 것만 본다
      s.mcp.length ? flip({ key: 'strict_mcp', name: "Claude Code's own MCP servers", title: '' }, false, () => ({}), { locked: 'Off while this agent has its own apps' })
        : unless(s, 'strict_mcp', '', "Claude Code's own MCP servers"),
    ],
    codex: () => [unless(s, 'ignore_user_config', '', 'Your Codex settings')],
    pi: () => [plain('offline', 'Offline')],
    'prime-agent': () => [plain('offline', 'Offline'), plain('autonomous', 'Keep going on its own')],
  }
  return rows[harness]?.() || []
}

/** 지시가 하네스의 기본 지시에 더해지는가 갈음하는가 - 고를 수 없는 하네스(Hermes · Gemini)에는 없다 */
export const PROMPT_WORDS = [{ value: 'append', label: 'Keep' }, { value: 'replace', label: 'Replace' }]
export const choosesPrompt = (harness) => 'prompt_mode' in START[harness]
export const runsAs = (harness) => (harness === 'opencode' ? RUNS_AS : null)
export const takesApps = (harness) => 'mcp' in START[harness]

/* ── 점검 ── */

/** 하네스가 무엇이든 같은 칸들의 점검 */
export const commonProblems = (draft, taken = []) => ({
  name: draft.name.trim() ? '' : 'Name the agent',
  instructions: draft.instructions.length > TEXT_MAX ? `Keep it under ${TEXT_MAX.toLocaleString('en-US')} characters` : '',
  id: draft.id === null ? '' : !ID.test(draft.id) ? 'Start with a letter, then letters, digits, - or _' : taken.includes(draft.id) ? 'Already in use' : '',
  model: draft.settings.model.trim() && !MODEL.test(draft.settings.model.trim()) ? 'Not a model name' : '',
  provider: draft.settings.provider?.trim() && !PROVIDER.test(draft.settings.provider.trim()) ? 'Not a provider name' : '',
})
export const onlyProblems = (problems) => Object.fromEntries(Object.entries(problems).filter(([, problem]) => problem))

/** 저장하기 전에 비었거나 틀린 칸 `{ 칸: 까닭 }`. 없으면 빈 객체다 */
export function agentProblems(harness, draft, taken = []) {
  const s = draft.settings
  const problems = commonProblems(draft, taken)
  for (const { key, min, max } of limitsOf(harness, s)) {
    const text = String(s[key]).trim()
    if (text && !(/^\d+$/.test(text) && Number(text) >= min && Number(text) <= max)) problems[key] = `From ${min} to ${max}`
  }
  for (const { key } of listsOf(harness)) if (names(s[key]).some((name) => !TOKEN.test(name))) problems[key] = 'Names separated by commas'
  return onlyProblems(problems)
}

/** 접힌 Advanced 안에 있는 칸 - 여기 걸리면 펴서 보인다 */
export const inAdvanced = (harness, problems) => ['id', ...(LIMITS[harness] || []).map((one) => one.key), ...listsOf(harness).map((one) => one.key)].some((key) => problems[key])
