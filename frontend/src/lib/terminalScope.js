// 연결의 터미널 능력(D491) - Settings › Connection keys 의 토글이 읽고 쓰는 순수 함수.
//
// 능력의 이름 · 켤 수 있는 연결 종류는 서버의 등록표(`backend/mcp/groups.py` 의 `CAPABILITIES` · `CAPABILITY_KINDS`)가 정본이다. 여기 `TERMINAL_KINDS` 는 그 사본이라
// 서버가 바뀌면 같이 바꾼다 - 어긋나도 서버가 종류 밖의 켬을 400 으로 거절하므로 화면이 틀린 연결에 토글을 보일 뿐 열려 버리지는 않는다.

import { isPersonalAssistant } from './assistantStart.js'

export const TERMINAL_KINDS = ['local', 'personal']

/** 능력의 이름 - Settings 의 연결 줄과 Agent Hub 의 비서 화면이 같은 낱말을 쓴다. 켜짐 · 꺼짐은 스위치가 말한다 */
export const SCOPE_NAMES = Object.freeze({ messages: 'Messages', chat_operate: 'Chats', agents: 'Agents', threads: 'Coding threads', dev_loop: 'Projects', browser: 'Web tabs', terminal: 'Terminals' })

/** 이 연결이 터미널 능력을 켜 두었는가 - 기본은 꺼짐이다(손으로 `true` 를 적은 파일만 켜진 것이다). */
export const terminalOn = (conn) => conn?.can?.terminal === true

/** 사람이 이 연결의 터미널 능력을 켜고 끌 수 있는가 - 철회되지 않은 local · personal 연결(원격 봇도 켠다, D595). 구역(`tenant`)이 있는 연결(공개 게이트웨이)은 못 켠다. 연구 연결(`research_scan` 은 독점 능력)은 다른 능력을 못 켠다. */
export function terminalAvailable(conn) {
  if (!conn || conn.revoked_at) return false
  if (conn.tenant) return false
  if (!TERMINAL_KINDS.includes(conn.kind || 'local')) return false
  return conn.can?.research_scan !== true
}

/** 연결 문서를 그대로 두고 터미널 능력만 바꾼 문서 - 서버가 `GET` 으로 받은 문서를 `PUT` 으로 받는다(`_CONN_STORED`). */
export const withTerminal = (conn, on) => ({ ...conn, can: { ...(conn?.can || {}), terminal: !!on } })

/**
 * 저장 직전에 서버에서 다시 읽은 문서(`fresh`)로 토글의 결과를 정한다 - 서버의 `PUT` 은 문서 전체를 갈아 끼우고 판 검사가 없어서, 목록을 읽은 뒤 다른 곳(CLI · 다른 창)에서 바뀐
 * 다른 능력 · 허용 목록을 화면의 낡은 사본으로 되돌릴 수 있다. 그래서 낡은 행이 아니라 방금 읽은 문서에서 `can.terminal` 만 고친다.
 * 돌려주는 값: `{ skip: true }` 면 이미 원하는 상태라 저장할 것이 없고, `{ doc }` 면 그 문서를 `PUT` 한다. 그 사이 철회됐거나 켤 수 없는 연결이 됐으면 `Error` 다.
 */
export function resolveToggle(fresh, on) {
  if (!fresh || fresh.revoked_at) throw new Error('This connection was revoked')
  if (on && !terminalAvailable(fresh)) throw new Error('This connection can no longer use terminals')
  if (terminalOn(fresh) === !!on) return { skip: true, doc: fresh }
  return { skip: false, doc: withTerminal(fresh, on) }
}

// 원격 봇(personal 연결)에게만 덧붙는 말(D595). 터미널에는 묻는 문이 없고(개정 8, owner 결정 - 일반 에이전트처럼 제출한다), 웹 칸에서는 병합 · 삭제 · 결제 · 비밀만
// 봇이 제 대화에서 먼저 묻는다(D763)
const BOT_SHELL_TERMS = ' It never asks you before it runs something there.'
const BOT_WEB_TERMS = ' It asks you in its own chat before it merges, deletes, pays or types a secret.'
const outside = (conn, terms) => (conn?.kind === 'personal' ? terms : '')

/** 토글을 켜기 전에 사람에게 묻는 확인 상자의 글 - 무엇이 열리는지, 어디서 보고 닫는지만 말한다(짧은 문장 둘셋, docs/design-standard.md). */
export const enableQuestion = (id, conn = null) => ({
  title: `Let ${id} use terminals?`,
  hint: 'It can open shells on this computer and run commands as you. You can watch and close them under Terminals.'
    + outside(conn, BOT_SHELL_TERMS),
})

/** 웹 칸 능력(D554) - 터미널과 같은 연결(`terminalAvailable`)에서 켠다. 저장은 같은 까닭으로 방금 읽은 문서의 그 칸만 고친다. */
export const browserOn = (conn) => conn?.can?.browser === true

export function resolveBrowserToggle(fresh, on) {
  if (!fresh || fresh.revoked_at) throw new Error('This connection was revoked')
  if (on && !terminalAvailable(fresh)) throw new Error('This connection can no longer use web tabs')
  if (browserOn(fresh) === !!on) return { skip: true, doc: fresh }
  return { skip: false, doc: { ...fresh, can: { ...(fresh.can || {}), browser: !!on } } }
}

export const browserQuestion = (id, conn = null) => ({
  title: `Let ${id} use web tabs?`,
  hint: 'It can open web tabs, click and type as you, also on sites where you are signed in. You can watch and close them in Chat.'
    + outside(conn, BOT_WEB_TERMS),
})

/** 봇 대화 능력(D587, `chat_operate`) - local · personal 연결이 켠다(서버의 `CAPABILITY_KINDS` 사본). 켜는 것은 브라우저 세션만이고(서버가 판정) 이 화면은 브라우저 세션이다. */
export const CHAT_KINDS = ['local', 'personal']

export const chatsOn = (conn) => conn?.can?.chat_operate === true

/** 사람이 이 연결의 Chats 를 켜고 끌 수 있는가 - 철회되지 않은 local · personal 연결. 연구 연결(독점 능력)은 못 켠다. */
export function chatsAvailable(conn) {
  if (!conn || conn.revoked_at) return false
  if (!CHAT_KINDS.includes(conn.kind || 'local')) return false
  return conn.can?.research_scan !== true
}

export function resolveChatsToggle(fresh, on) {
  if (!fresh || fresh.revoked_at) throw new Error('This connection was revoked')
  if (on && !chatsAvailable(fresh)) throw new Error('This connection can no longer run chats')
  if (chatsOn(fresh) === !!on) return { skip: true, doc: fresh }
  return { skip: false, doc: { ...fresh, can: { ...(fresh.can || {}), chat_operate: !!on } } }
}

/** 비서는 제 대화에서 묻고(D763), 비서가 아닌 이 PC 의 앱은 지시마다 Inbox 에서 기다린다(D587) */
export const chatsQuestion = (id, conn = null) => ({
  title: `Let ${id} start and run chats?`,
  hint: `It can start chats with your agents. ${isPersonalAssistant(conn, true)
    ? 'It asks you in its own chat before each new one.' : 'Each instruction waits for you in Inbox.'}`,
})

/** 원격 비서의 에이전트 도구는 구역이 있는 개인 연결에서만 켠다. */
export const agentsOn = (conn) => conn?.can?.agents === true

export function agentsAvailable(conn) {
  return conn?.kind === 'personal' && !!conn.tenant && !conn.revoked_at && conn.can?.research_scan !== true
}

export function resolveAgentsToggle(fresh, on) {
  if (!fresh || fresh.revoked_at) throw new Error('This connection was revoked')
  if (on && !agentsAvailable(fresh)) throw new Error('This connection can no longer use agents')
  if (agentsOn(fresh) === !!on) return { skip: true, doc: fresh }
  return { skip: false, doc: { ...fresh, can: { ...fresh.can, agents: !!on } } }
}

export const AGENTS_DESCRIPTION = 'See your agents and computers, create agents and give them work'

export const agentsQuestion = (id) => ({
  title: `Let ${id} use your agents?`,
  hint: 'It can see your agents and computers, create agents and give them work. '
    + 'It can switch between linked computers and ask you to link a new one. '
    + 'If it can read and write memory, it can also sync your personal memories between the computer or server running Nabla and a linked computer. '
    + 'Seeing your email address requires separate permission.',
})

/** 코딩 스레드 능력(D761, `threads`) - local · personal 연결이 켠다(서버의 `CAPABILITY_KINDS` 사본). 주인이 Chat 에서 쓰는 스레드를 보고, 열고, 메시지를 보낸다.
 * 켜는 것은 브라우저 세션만이고(서버가 판정) 이 화면은 브라우저 세션이다. */
export const THREAD_KINDS = ['local', 'personal']

export const threadsOn = (conn) => conn?.can?.threads === true

/** 사람이 이 연결의 Coding threads 를 켜고 끌 수 있는가 - 철회되지 않은 local · personal 연결. 연구 연결(독점 능력)은 못 켠다. */
export function threadsAvailable(conn) {
  if (!conn || conn.revoked_at) return false
  if (!THREAD_KINDS.includes(conn.kind || 'local')) return false
  return conn.can?.research_scan !== true
}

export function resolveThreadsToggle(fresh, on) {
  if (!fresh || fresh.revoked_at) throw new Error('This connection was revoked')
  if (on && !threadsAvailable(fresh)) throw new Error('This connection can no longer use coding threads')
  if (threadsOn(fresh) === !!on) return { skip: true, doc: fresh }
  return { skip: false, doc: { ...fresh, can: { ...(fresh.can || {}), threads: !!on } } }
}

/** 스레드에는 Nabla 의 승인 자리가 없어 비서가 아닌 앱도 제 대화에서 묻는다(D763) */
export const threadsQuestion = (id) => ({
  title: `Let ${id} use your coding threads?`,
  hint: 'It can read the threads in your projects, start new ones and send them messages. '
    + 'It asks you in its own chat before it starts one or first writes in one. '
    + 'In organizations you use alone, it can read to-dos, and asks before it adds one. A team routine may start work on it.',
})

/** dev loop 능력(D629, `dev_loop`) - local · personal 연결이 켠다(서버의 `CAPABILITY_KINDS` 사본). 프로젝트 목록 · 더하기 · worktree 만들기의 MCP 도구 넷.
 * 켜는 것은 브라우저 세션만이고(서버가 판정) 이 화면은 브라우저 세션이다. */
export const DEV_LOOP_KINDS = ['local', 'personal']

export const devLoopOn = (conn) => conn?.can?.dev_loop === true

/** 사람이 이 연결의 Dev loop 를 켜고 끌 수 있는가 - 철회되지 않은 local · personal 연결. 연구 연결(독점 능력)은 못 켠다. */
export function devLoopAvailable(conn) {
  if (!conn || conn.revoked_at) return false
  if (!DEV_LOOP_KINDS.includes(conn.kind || 'local')) return false
  return conn.can?.research_scan !== true
}

export function resolveDevLoopToggle(fresh, on) {
  if (!fresh || fresh.revoked_at) throw new Error('This connection was revoked')
  if (on && !devLoopAvailable(fresh)) throw new Error('This connection can no longer use the dev loop')
  if (devLoopOn(fresh) === !!on) return { skip: true, doc: fresh }
  return { skip: false, doc: { ...fresh, can: { ...(fresh.can || {}), dev_loop: !!on } } }
}

export const devLoopQuestion = (id) => ({
  title: `Let ${id} work on your projects?`,
  hint: 'It can list your projects, add a folder or clone a repository, and create worktrees with new branches. '
    + "A new worktree runs the project's setup commands.",
})

/** 열쇠 상태(`GET /api/connections/<id>/key` 의 `key`)를 한 줄로 - 시각은 날짜까지만 보인다. */
export function keyText(status) {
  if (!status) return 'No key'
  const at = status.rotated_at || status.issued_at
  const day = typeof at === 'string' ? at.slice(0, 10) : ''
  return day ? `${status.rotated_at ? 'Key rotated' : 'Key issued'} ${day}` : 'Key issued'
}
