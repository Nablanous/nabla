// 번들이 담은 사본 하나를 화면이 읽는 꼴로(D769) - 번들의 상세 · 편집기와 가져오기 미리 보기가 같이 쓴다. 저장소의 정본 판정은 서버가 하고(skill_store · eval_store) 여기는 보일 글만 고른다. 순수 모듈.
import { memberTitle } from './bundleFolders.js'
import { evalRules } from './evalRules.js'

// 스킬 본문의 절 - 서버(skill_store.PART_TITLES)가 정한 제목 줄 셋만 절을 열고, 다른 `##` 제목과 코드 울타리 안의 줄은 그 절의 글이다(tests/surface/test_studio_library_logic.py 가 맞댄다)
const SECTIONS = { '## 수행할 업무': 'Task', '## 작업 절차': 'Procedure', '## 검증 기준': 'Checks' }
const FENCE = /^ {0,3}(`{3,}|~{3,})/

function headOf(text) {
  const found = text.match(/^---\r?\n([\s\S]*?)\r?\n---/)
  const values = {}
  for (const line of found ? found[1].split(/\r?\n/) : []) {
    const at = line.indexOf(':')
    if (at > 0) values[line.slice(0, at).trim()] = line.slice(at + 1).trim().replace(/^["']|["']$/g, '')
  }
  return { values, body: found ? text.slice(found[0].length) : text }
}

/** 본문 → `[{ label, body }]`. 첫 절보다 앞에 적은 글도 에이전트가 읽으므로 이름 없는 절로 남긴다 */
function sectionsOf(text) {
  const parts = [{ label: '', lines: [] }]
  let fence = ''
  for (const line of text.split(/\r\n|\r|\n/)) {
    const mark = FENCE.exec(line)
    if (fence) {
      if (mark && mark[1][0] === fence[0] && mark[1].length >= fence.length && !line.slice(mark[0].length).trim()) fence = ''
    } else if (mark) fence = mark[1]
    else if (SECTIONS[line]) { parts.push({ label: SECTIONS[line], lines: [] }); continue }
    else if (parts.length === 1 && line.startsWith('# Skill: ')) continue          // 제목은 타일의 이름이다
    parts.at(-1).lines.push(line)
  }
  return parts.map(({ label, lines }) => ({ label, body: lines.join('\n').trim() })).filter((part) => part.body)
}

function evalDoc(body) {
  if (body && typeof body === 'object') return body
  try { return JSON.parse(body) || {} } catch { return {} }
}

/** `skills/x.md` · `evals/x.json` 과 그 본문 → `{ path, kind, title, description, sections | doc + rules }` */
export function memberOf(path, body) {
  const clean = String(path || '').replace(/^\.\//, '')
  const title = memberTitle(clean, body)
  if (clean.startsWith('evals/')) {
    const doc = evalDoc(body)
    return { path: clean, kind: 'eval', title, description: doc.description || '', doc, rules: evalRules(doc) }
  }
  const { values, body: text } = headOf(String(body || ''))
  return { path: clean, kind: 'skill', title, description: values.description || '', sections: sectionsOf(text) }
}

/** 번들이 담은 것의 수 한 줄 - 새 번들이나 읽지 못한 번들처럼 아무것도 없으면 'Empty'. 무엇이 들었는지는 상세가 보인다 */
export function bundleSummary(manifest) {
  const count = (manifest?.skills?.length || 0) + (manifest?.evals?.length || 0) + Object.keys(manifest?.mcpServers || {}).length
  return count ? `${count} item${count === 1 ? '' : 's'}` : 'Empty'
}

/** 초안인 까닭 한 줄 - 서버는 구성원의 경로로 말하고(`skills/x.md: finish this skill (…)`) 화면은 그 구성원의 이름으로 말한다 */
export function bundleReason(reason, members = {}) {
  const [, path, why] = /^((?:skills|evals)\/\S+?): (.*)$/s.exec(String(reason || '')) || []
  if (!path) return String(reason || '')
  const title = memberTitle(path, members[path])
  return path.startsWith('skills/') ? `Finish ${title}` : `${title}: ${why.charAt(0).toLowerCase()}${why.slice(1)}`
}

/** 번들을 쓰는 곳(`references` - 줄의 목록이나 `{ agents, teams, nodes }`) → `{ agents: [id], teams: [{ id, nodeId? }] }` */
export function bundleHolders(references) {
  if (Array.isArray(references)) {
    return {
      agents: references.filter((row) => row.item_type === 'agent').map((row) => row.id),
      teams: references.filter((row) => row.item_type !== 'agent').map((row) => (row.item_type === 'node' ? { id: row.team_id, nodeId: row.id } : { id: row.id })),
    }
  }
  const idOf = (row) => (typeof row === 'string' ? row : row.team_id || row.id)
  return {
    agents: (references?.agents || []).map(idOf),
    teams: [...(references?.teams || []).map((row) => ({ id: idOf(row) })), ...(references?.nodes || []).map((row) => ({ id: row.team_id, nodeId: row.node_id || row.id }))],
  }
}
