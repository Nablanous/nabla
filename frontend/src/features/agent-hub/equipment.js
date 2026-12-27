// 에이전트가 장착한 것(D769) - MCP 서버와 Studio 도구, 하네스가 처음부터 가진 내장 도구를 한 꼴의 목록으로 짓는다. 상세의 장착판이 쓴다(스킬 · 앱은 제 부품이 읽는다).
// 하나의 꼴: `{ key, kind, id, name, icon, title, blocked }` - kind 는 mcp | tool | builtin 이고, icon 은 components/ToolIcon.jsx 의 이름이다.
// 아는 앱의 MCP 서버는 앱 아이콘으로 선다 - icon 이 null 이고 `app` 에 앱 id 가 든다. 사람이 직접 더한 서버(Custom MCP)만 플러그(`mcp`)다.
// 순수 함수라 node 시험이 표로 잰다(tests/surface/test_equipment_logic.py). 이름 · 대상에 든 메일은 바깥 글(`outerLabel`)로 거른다(D703).
import { isStudioForm } from '../../lib/agentDetail.js'
import { API_RUNTIMES } from '../../lib/nodeFamily.js'
import { outerLabel } from '../../lib/privateText.js'

// 내장 도구의 무리 - 하네스마다 이름이 달라도 하는 일은 같다. 무리의 id 가 곧 아이콘의 이름이고, 원래 이름은 툴팁에 남는다
const GROUPS = {
  read: ['Read files', ['Read', 'Read files']],
  edit: ['Edit files', ['Edit', 'Edit files', 'Write', 'NotebookEdit', 'Apply patch']],
  shell: ['Terminal', ['Bash', 'PowerShell', 'Shell', 'Terminal']],
  search: ['Search files', ['Glob', 'Grep', 'Search', 'Search files']],
  web: ['Web', ['WebFetch', 'WebSearch', 'Web search']],
  browser: ['Browser', ['Browser']],
  agents: ['Subagents', ['Agent', 'Subagents']],
  workflow: ['Workflows', ['Workflow']],
  memory: ['Memory', ['Memory']],
}
const GROUP_OF = new Map(Object.entries(GROUPS).flatMap(([id, [, tools]]) => tools.map((tool) => [tool, id])))

const EDITOR = ['Read files', 'Edit files', 'Terminal', 'Browser', 'Web search', 'Subagents']
const CURSOR = ['Read', 'Edit', 'Terminal', 'Search', 'Web search']
const CODER = ['Read', 'Edit', 'Bash', 'Search']
export const BUILTIN_TOOLS = Object.freeze({
  claude: ['Read', 'Glob', 'Grep', 'Edit', 'Write', 'NotebookEdit', 'Bash', 'PowerShell', 'WebFetch', 'WebSearch', 'Agent', 'Workflow'],
  codex: ['Shell', 'Apply patch', 'Read files', 'Search files', 'Web search'],
  agy: EDITOR,
  antigravity: EDITOR,
  opencode: ['Read', 'Edit', 'Write', 'Bash', 'Glob', 'Grep', 'WebFetch'],
  cursor: CURSOR,
  'cursor-agent': CURSOR,
  grok: ['Read', 'Edit', 'Shell', 'Web search'],
  kimi: ['Read', 'Edit', 'Shell', 'Web search'],
  hermes: ['Read', 'Edit', 'Shell', 'Memory', 'Web search'],
  gemini: ['Read', 'Edit', 'Shell', 'WebFetch', 'WebSearch'],
  droid: ['Read', 'Edit', 'Shell', 'Search'],
  devin: ['Read', 'Edit', 'Shell', 'Browser'],
  pi: CODER,
  'prime-agent': CODER,
})

// 읽기 전용으로 만든 Claude 에이전트에 닿지 않는 도구
const CLAUDE_EDITS = ['Edit', 'MultiEdit', 'Write', 'NotebookEdit', 'Bash', 'PowerShell']
const MODEL_FAMILIES = [['claude', 'claude'], ['codex', 'codex'], ['antigravity', 'agy'], ['agy', 'agy'], ['opencode', 'opencode'], ['grok', 'grok'], ['kimi', 'kimi'], ['hermes', 'hermes'], ['gemini', 'gemini']]

/** 어느 하네스의 도구인가 - 모르거나 하네스 없이 모델을 바로 부르는 편(API · 이 PC 의 모델)이면 null */
export function harnessFamily(agent, harness = null) {
  if (API_RUNTIMES.has(agent?.runtime)) return null
  if (harness) return harness
  const id = String(agent?.harness_id || '').toLowerCase()
  if (BUILTIN_TOOLS[id]) return id
  const model = String(agent?.engine?.model_id || '').toLowerCase()
  return MODEL_FAMILIES.find(([word]) => model.includes(word))?.[1] || null
}

/** 이 에이전트에 막힌 도구 이름 - 엔진이 막은 것과, 읽기 전용이라 닿지 않는 것 */
function blockedTools(family, engineRow) {
  const readOnly = family === 'claude' && ['plan', 'research'].includes(engineRow?.permissionCeiling)
  return new Set([...(Array.isArray(engineRow?.disallowedTools) ? engineRow.disallowedTools : []), ...(readOnly ? CLAUDE_EDITS : [])])
}

/** 하네스의 내장 도구 - 무리마다 하나. 무리의 도구가 모두 막혔을 때만 막힌 것이다. Studio 의 폼이 지은 편은 무엇을 막았는지 그 폼만 알아 비운다(막은 도구를 가진 것처럼 말하지 않는다) */
export function builtinKit(agent, { engineRow = null, harness = null } = {}) {
  if (isStudioForm(agent)) return []
  const family = harnessFamily(agent, harness)
  const blocked = blockedTools(family, engineRow)
  const groups = new Map()
  for (const tool of BUILTIN_TOOLS[family] || []) {
    const id = GROUP_OF.get(tool)
    if (!groups.has(id)) groups.set(id, [])
    groups.get(id).push(tool)
  }
  return [...groups].map(([id, tools]) => {
    const [name] = GROUPS[id]
    const off = tools.every((tool) => blocked.has(tool))
    const names = tools.filter((tool) => off || !blocked.has(tool)).join(', ')
    return { key: `builtin:${id}`, kind: 'builtin', id, name, icon: id, blocked: off, title: off ? `${name} - blocked by this agent’s permission limit` : names === name ? name : `${name} (${names})` }
  })
}

/** 사람이 도구 · 서버 · 스킬을 붙이고 뗄 수 있는 에이전트인가 - 이 PC 에서 만든 특화 에이전트다(서버의 `studio_library.target` 과 같은 뜻) */
export const canEquip = (agent) => agent?.agent_class === 'custom' && agent.source === 'user' && !agent.account

const TOOL_FILE = /^studio_tool_([a-z0-9_-]+)\.md$/
const PRESET_KEY = /^mcp_[0-9a-f]{24}$/          // 하이픈이 든 서버 id 의 파일용 열쇠 - 그 도구는 도서관의 붙은 에이전트 목록으로 온다
const strings = (list) => (Array.isArray(list) ? list.filter((value) => typeof value === 'string' && value) : [])
const tooltip = (name, more) => (more ? `${name} - ${more}` : name)
const asIs = (id, name) => ({ app: null, name })

/** MCP 서버 하나 - 아는 앱의 것이면 그 앱으로, 아니면 Custom MCP 로 선다. `serverApp` 은 로고 지도의 규칙이다(lib/agentLogoMap.js) */
export function serverItem(key, id, given, serverApp, more = 'MCP server') {
  const { app, name } = serverApp(id, given)
  return { key, kind: 'mcp', id, app, name, icon: app ? null : 'mcp', blocked: false, title: tooltip(name === given ? name : `${name} (${given})`, more) }
}

/** 사람이 더한 Studio 도구 - 에이전트의 문서가 말하는 것과, 도서관이 그 에이전트에 붙어 있다고 말하는 것 */
export function agentTools(agent, tools = null) {
  const library = new Map((tools || []).map((tool) => [tool.id, tool]))
  const files = strings(agent?.harness?.skills).map((file) => file.match(TOOL_FILE)?.[1]).filter(Boolean)
  const ids = new Set([
    ...[...files, ...strings(agent?.studioToolIds)].filter((id) => library.has(id) || !(tools && PRESET_KEY.test(id))),
    ...(tools || []).filter((tool) => strings(tool.attachedAgentIds).includes(agent?.id)).map((tool) => tool.id),
  ])
  return [...ids].map((id) => {
    const tool = library.get(id)
    const name = tool?.name || id
    return { key: `tool:${id}`, kind: 'tool', id, name, icon: 'tool', blocked: false, title: tooltip(name, tool?.description) }
  })
}

/** 사람이 더한 MCP 서버(`attached` 는 Studio 의 폼에서 붙인 것). 빌더의 도구는 Chat 에서 `studio_<id>` 서버로 돈다 - 도구로 한 번만 센다 */
export function agentServers(agent, { engineRow = null, tools = null, servers = null, attached = null, serverApp = asIs } = {}) {
  const held = new Set(agentTools(agent, tools).map((tool) => tool.id))
  return [...new Set([...strings(agent?.harness?.mcp), ...strings(attached), ...strings(engineRow?.mcpServers)])]
    .filter((id) => !held.has(id) && !(id.startsWith('studio_') && held.has(id.slice(7))))
    .map((id) => {
      const server = (servers || []).find((row) => row.id === id)
      return serverItem(`mcp:${id}`, id, outerLabel(server?.name || id, id), serverApp)
    })
}
