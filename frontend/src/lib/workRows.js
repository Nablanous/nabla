// 한 일의 줄(D790) - 기록 항목(lib/cliTranscript.js)을 사람이 읽는 한 줄로 바꾼다: 그림 · 한 일 · 대상 · 오른쪽의 결과. 순수 ESM 이다(tests/node/work-rows.test.mjs 가 잰다).
// 화면은 components/session/WorkStream.jsx 가 그린다.
import { callDetail } from './cliTranscript.js'

const text = (v) => (typeof v === 'string' ? v.trim() : '')
const firstLine = (v) => text(v).split('\n')[0]
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

// 갈래 → [도는 동안, 끝난 뒤]. 없는 갈래(앱의 도구 · 그 밖)는 도구 이름이 한 일을 말한다
const VERB = {
  read: ['Reading', 'Read'], list: ['Listing', 'Listed'], search: ['Searching for', 'Searched for'], fetch: ['Opening', 'Opened'],
  web: ['Searching the web', 'Searched the web'], shell: ['Running', 'Ran'], edit: ['Editing', 'Edited'], write: ['Writing', 'Wrote'],
  todo: ['Updating the plan', 'Updated the plan'],
}
// 둘러보기만 하는 일 - 잇달아 하면 한 줄로 모은다. 세는 말이다
const LOOKED = {
  read: (n) => `read ${plural(n, 'file', 'files')}`, list: (n) => `listed ${plural(n, 'folder', 'folders')}`, search: (n) => `searched ${plural(n, 'time', 'times')}`,
  fetch: (n) => `opened ${plural(n, 'page', 'pages')}`, web: (n) => `searched the web${n > 1 ? ` ${n} times` : ''}`,
}
const FILES = new Set(['read', 'edit', 'write'])
const TIMED = new Set(['shell', 'agent', 'mcp', 'other'])           // 걸린 시간이 뜻이 있는 일

const spoken = (name) => { const s = text(name).replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_.-]+/g, ' ').trim(); return s && s[0].toUpperCase() + s.slice(1).toLowerCase() }

// 폴더를 떼면 어느 것인지 알 수 없는 이름은 폴더와 함께 적는다(Chat 의 nabla/nablaWork.logic.ts 와 같은 규칙)
const UNTELLING_FILE = /^(?:index|main|mod|page|route|layout|package|readme|__init__)\.\w+$/i
function fileText(target) {
  const files = target.split(',').map((f) => f.trim()).filter(Boolean)
  if (files.length > 1) return plural(files.length, 'file', 'files')
  const [name = target, folder = ''] = target.split(/[\\/]/).filter(Boolean).reverse()
  return folder && !folder.endsWith(':') && UNTELLING_FILE.test(name) ? `${folder}/${name}` : name
}
const targetText = (category, target) => (FILES.has(category) ? fileText(target) : category === 'fetch' ? target.replace(/^https?:\/\/(?:www\.)?/, '').replace(/\/$/, '') : target)

// 할 일 목록(✔ · □)의 진행 - `3 of 7`
function planText(output) {
  const marks = text(output).split('\n').map((line) => line[0]).filter((mark) => mark === '✔' || mark === '□')
  return marks.length ? `${marks.filter((mark) => mark === '✔').length} of ${marks.length}` : ''
}

function toolRow(entry, running) {
  const detail = callDetail(entry, { running })
  const { category } = entry
  const { state } = detail
  const live = state === 'running'
  const row = { kind: 'tool', icon: category, state, live, look: Object.hasOwn(LOOKED, category), verb: '', target: '', code: '', title: '', result: '',
    startedAt: entry.startedAt ?? null, seconds: TIMED.has(category) ? entry.seconds ?? null : null, detail, entry }
  if (category === 'agent') return { ...row, kind: 'agent', verb: spoken(entry.agent) || 'Subagent', target: entry.desc || firstLine(entry.task) || detail.summary, result: state === 'failed' ? 'Failed' : '' }
  const verb = VERB[category]?.[live ? 0 : 1]
  if (category === 'shell') Object.assign(row, { verb: entry.desc || verb, code: detail.summary === entry.desc ? '' : detail.summary })
  else if (!verb) Object.assign(row, { verb: spoken(entry.mcp ? entry.mcp.tool : entry.tool) || 'Tool', target: detail.summary, server: entry.mcp?.server || '' })
  else {
    const target = category === 'todo' ? '' : detail.summary
    Object.assign(row, { verb: target || category !== 'search' ? verb : verb.replace(/ for$/, ''), target: targetText(category, target), title: target })
  }
  const counts = entry.added != null || entry.removed != null ? [entry.added && `+${entry.added}`, entry.removed && `−${entry.removed}`].filter(Boolean).join(' ') : ''
  row.result = state === 'failed' ? 'Failed' : category === 'todo' ? planText(entry.result?.text) : counts
  return row
}

/** 기록 → 화면의 줄들. 보일 글이 없는 항목은 줄이 아니다. `live` 는 그 회차가 도는 중인가다 - 그때 결과가 없는 호출이 지금 하는 일이다(id 를 주지 않는 기록은 맨 끝의 호출만). */
export function workRows(entries, { live = false } = {}) {
  return entries.flatMap((entry, i) => {
    const key = entry.call || `${entry.kind}-${i}`
    if (entry.kind === 'tool') return [{ ...toolRow(entry, live && !entry.result && (!!entry.call || i === entries.length - 1)), key }]
    const body = text(entry.text)
    return body ? [{ kind: entry.kind, key, text: body }] : []
  })
}

const gathered = (row) => row?.look && !row.live && row.state !== 'failed'

/** 잇달아 둘러본 줄을 하나로 모은다 - `Read 5 files, searched 2 times`. 도는 일과 실패한 일은 모으지 않는다. */
export function workBlocks(rows) {
  const out = []
  for (const row of rows) {
    const last = out.at(-1)
    if (!gathered(row) || !(last?.kind === 'looks' || gathered(last))) out.push(row)
    else if (last.kind === 'looks') last.rows.push(row)
    else out[out.length - 1] = { kind: 'looks', key: `looks-${last.key}`, rows: [last, row] }
  }
  return out.map((block) => (block.kind === 'looks' ? { ...block, ...looksText(block.rows) } : block))
}

function looksText(rows) {
  const counts = new Map()
  for (const row of rows) counts.set(row.icon, (counts.get(row.icon) || 0) + 1)
  const said = [...counts].map(([category, n]) => LOOKED[category](n)).join(', ')
  return { icon: rows[0].icon, verb: said[0].toUpperCase() + said.slice(1) }
}

/** 줄 하나를 말로 - 목록의 둘째 줄과 낭독이 쓴다 */
export const rowText = (row) => (row.text != null ? firstLine(row.text) : [row.verb, row.target || row.code].filter(Boolean).join(row.kind === 'agent' ? ': ' : ' '))

/** 지금 하는 일 한 줄 - 도는 호출, 없으면 마지막에 한 말이다 */
export const nowText = (rows) => { const at = rows.findLast((row) => row.live) || rows.at(-1); return at ? rowText(at) : '' }
