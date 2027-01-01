// 이 PC 의 연결이 켜고 끄는 능력의 표와 판정 - 개인 에이전트의 `Tools` 창(PersonalTools)이 그린다. React · api.js 를 부르지 않는다.
// 한 줄은 이름과 스위치다. 풀이(확인된 원격 도구의 낱말 포함)는 이름의 툴팁이고, 상태 낱말은 스위치가 말하지 못하는 것(확인 안 됨 · 다시 연결 따위)만 선다. 켤 수 없는 능력은 줄이 없다.
import { messagesAvailable, messagesQuestion, resolveMessagesToggle } from '../../lib/networkMail.js'
import { AGENTS_DESCRIPTION, SCOPE_NAMES, agentsAvailable, agentsQuestion, resolveAgentsToggle,
  browserQuestion, chatsAvailable, chatsQuestion, devLoopAvailable, devLoopQuestion, enableQuestion, resolveBrowserToggle, resolveChatsToggle,
  resolveDevLoopToggle, resolveThreadsToggle, resolveToggle, terminalAvailable, threadsAvailable, threadsQuestion } from '../../lib/terminalScope.js'

export const CAPABILITY_ROWS = Object.freeze([
  { key: 'chat_operate', label: SCOPE_NAMES.chat_operate, desc: 'Start and reply in chats with coding agents', tools: 'chat_agents chat_start chat_send chat_get chat_list chat_settle', remote: true, confirm: 'Allow chats' },
  { key: 'agents', label: SCOPE_NAMES.agents, desc: AGENTS_DESCRIPTION, tools: 'workspace_overview agents_list agent_create agent_invoke pc_pair', remote: true, confirm: 'Allow agents' },
  { key: 'threads', label: SCOPE_NAMES.threads, desc: 'Use coding threads, manage projects, and read and add to-dos', tools: 'thread_agents thread_list thread_get thread_start thread_send thread_archive thread_stop project_manage project_status project_report project_todos project_todo_add', remote: true, confirm: 'Allow threads' },
  { key: 'messages', label: SCOPE_NAMES.messages, desc: 'Send and read messages between agents', tools: 'list_team send_message check_inbox message_status', remote: true, confirm: 'Allow messages' },
  { key: 'handoffs', label: 'Handoffs', desc: 'Hand off work to other agents and take it over', tools: 'get_handoff_pack submit_handoff respond_handoff', remote: true },
  { key: 'report', label: 'Reports and duties', desc: 'Check duties and send reports to Inbox', tools: 'get_duties submit_report get_updates introduce_yourself', remote: true },
  { key: 'team_drafts', label: 'Teams', desc: 'Draft teams and ask you to run them', tools: 'list_teams save_team request_team_run', remote: true },
  { key: 'memory_read', label: 'Read memory', desc: 'Search and read saved memory', tools: 'memory_search memory_read', remote: true },
  { key: 'memory_write', label: 'Write memory', desc: 'Save and update memory', tools: 'memory_write memory_forget', remote: true },
  { key: 'apps_request', label: 'App requests', desc: 'Ask you to connect apps', tools: 'request_app_connect', remote: true },
  { key: 'dev_loop', label: SCOPE_NAMES.dev_loop, desc: 'List projects and create working branches', tools: 'project_list project_get project_add worktree_create', remote: false, confirm: 'Allow projects' },
  { key: 'terminal', label: SCOPE_NAMES.terminal, desc: 'Open and use terminals on this computer', tools: 'terminal_open terminal_send terminal_read terminal_list', remote: false, shell: true, confirm: 'Allow terminals' },
  { key: 'browser', label: SCOPE_NAMES.browser, desc: 'Open and read web tabs on this computer', tools: 'browser_open browser_read browser_click browser_type', remote: false, shell: true, confirm: 'Allow web tabs' },
  { key: 'delegate', label: 'Direct task handoff', desc: 'Hand work directly to local agents', tools: 'delegate_task list_tasks', personalBlocked: true, remote: false },
])

const TOOL_LABEL = {
  workspace_overview: 'View workspace', agents_list: 'List agents and computers', agent_create: 'Create agents', agent_invoke: 'Give agents work', pc_pair: 'Switch computers, request pairing or sync memory',
  list_team: 'List agents', message_status: 'Check status', check_inbox: 'Read inbox', send_message: 'Send to paired agents',
  get_duties: 'Read duties', get_updates: 'Read updates', submit_report: 'Send reports', introduce_yourself: 'Say its name',
  chat_agents: 'List agents', chat_get: 'Read chats', chat_list: 'List chats', chat_start: 'Start chats', chat_send: 'Reply', chat_settle: 'Settle chats',
  list_teams: 'List teams', save_team: 'Save teams', request_team_run: 'Request runs',
  memory_search: 'Search memory', memory_read: 'Read memory', memory_write: 'Save memory',
  request_app_connect: 'Request connections',
  // Handoffs 줄(D741)의 도구 - 클라우드 연결에서도 도구 이름이 아니라 낱말로 선다
  get_handoff_pack: 'Read handoffs', submit_handoff: 'Hand off work', respond_handoff: 'Answer handoffs',
  // Coding threads 줄(D761 · D813)
  thread_agents: 'List agents', thread_list: 'List threads', thread_get: 'Read threads', thread_start: 'Start threads', thread_send: 'Send messages', thread_archive: 'Archive threads',
  project_manage: 'Manage projects', project_status: 'Check projects', project_report: 'Report on projects',
  project_todos: 'Read project to-dos', project_todo_add: 'Add project to-dos',
}

const READS = new Set(['list_team', 'message_status', 'check_inbox', 'get_duties', 'get_updates',
  'workspace_overview', 'agents_list', 'list_teams', 'chat_agents', 'chat_get', 'chat_list', 'memory_search', 'memory_read', 'get_handoff_pack',
  'thread_agents', 'thread_list', 'thread_get', 'project_status', 'project_todos'])

// 능력마다 켤 수 있는가 · 켜기 전의 물음 · 스위치 하나를 바꾼 문서 - 없는 것은 물음 없이 그 칸만 바꾼다
const RULES = {
  chat_operate: { can: chatsAvailable, ask: chatsQuestion, turn: resolveChatsToggle },
  agents: { can: agentsAvailable, ask: agentsQuestion, turn: resolveAgentsToggle },
  threads: { can: threadsAvailable, ask: threadsQuestion, turn: resolveThreadsToggle },
  messages: { can: messagesAvailable, ask: messagesQuestion, turn: resolveMessagesToggle },
  dev_loop: { can: devLoopAvailable, ask: devLoopQuestion, turn: resolveDevLoopToggle },
  terminal: { can: terminalAvailable, ask: enableQuestion, turn: resolveToggle },
  browser: { can: terminalAvailable, ask: browserQuestion, turn: resolveBrowserToggle },
}

/** 능력 한 줄의 상태 - `editable` 이 거짓이면 이 연결은 그 능력을 켤 수 없어 줄이 서지 않는다. `label` 은 스위치가 말하지 못하는 것만이다(켜짐 · 꺼짐은 빈 글) */
export function capabilityState(cap, connection, isCloud, access) {
  const never = { tone: 'unknown', label: '', desc: cap.desc, editable: false }
  if (!connection || connection.revoked_at) return never
  if (cap.personalBlocked && connection.kind === 'personal') return never
  if (RULES[cap.key] && !RULES[cap.key].can(connection)) return never
  if (isCloud && !cap.remote) return never
  const result = (label, desc = cap.desc, tone = 'unknown', tools = []) => ({ label, desc, tone, editable: true, tools })
  if (connection?.can?.[cap.key] !== true) return result(isCloud && connection?.can?.[cap.key] !== false ? 'Not verified' : '')
  const names = cap.tools.split(' ')
  if (!isCloud) return result('', cap.desc, 'ok', names)
  if (access?.reconnect) return result('Reconnect required')
  if (!Array.isArray(access?.tools)) return result('Not verified', 'Remote access could not be verified.')
  const tools = names.filter(name => access.tools.includes(name))
  if (!tools.length) return result('Unavailable', 'No tools available for this connection.')
  const desc = tools.map(name => TOOL_LABEL[name] || name).join(' · ')
  return result(tools.every(name => READS.has(name)) ? 'Read only' : '', desc, 'ok', tools)
}

/** 창에 설 줄 `[{...cap, state}]` - 이 연결이 켤 수 있는 것만 */
export const capabilitiesOf = (connection, isCloud, access) => CAPABILITY_ROWS.map((cap) => ({ ...cap, state: capabilityState(cap, connection, isCloud, access) })).filter((cap) => cap.state.editable)

/** 켜기 전의 물음 `{title, hint}` - 물을 것이 없으면 null */
export const enableAsk = (cap, name, connection) => RULES[cap.key]?.ask(name, connection) || null

/** 방금 읽은 문서에서 이 능력만 바꾼 것 `{skip, doc}` */
export const switched = (cap, fresh, on) => RULES[cap.key]?.turn(fresh, on) || { skip: false, doc: { ...fresh, can: { ...(fresh.can || {}), [cap.key]: on } } }
