// 스킬 저장소(D157)의 화면 글 — 서버가 주는 까닭 · 노트 코드(backend/skill_store.parse)를 사람이 읽는 영어 한 줄로. 순수 모듈.
//
// 초안(draft)은 꼴이 어긋난 편이다 — 읽고 고칠 수 있지만 새로 붙일 수 없다. 이미 붙은 초안은 그대로 실린다(K1a-D6).

// 붙이는 자리의 상한 — 에이전트는 backend/roster.MAX_AGENT_SKILLS, 노드는 structure.schema.json 의 node.skills.maxItems
export const MAX_AGENT_SKILLS = 3
export const MAX_NODE_SKILLS = 3

// 폼의 칸 — 서버의 skill_store.FIELD_KEYS 와 같은 키(글은 서버가 짓는다)
export const EMPTY_FIELDS = Object.freeze({
  name: '', description: '', when_to_use: '', tools: '', tags: '', visibility: 'public', title: '', task: '', procedure: '', checks: '',
})

const FIELD = { name: 'name', description: 'description', when_to_use: 'when-to-use line', tools: 'tools line', tags: 'tags' }
const PART = { task: 'Task', procedure: 'Procedure', checks: 'Checks' }
const HEAD = {
  nested_value: 'The header has an indented or list line',
  bad_line: 'The header has a line that is not “key: value”',
  bad_key: 'The header has a key that is not lowercase letters, digits and _',
  unsupported_escape: 'The header has a backslash inside double quotes',
  value_too_long: 'A header value is too long',
  duplicate_key: 'The header names a key twice',
}

/** 초안의 까닭 하나 → 한 줄. 모르는 코드는 그대로 보인다. */
export function reasonText(code) {
  const [kind, arg = ''] = String(code).split(/:(.*)/s)
  switch (kind) {
    case 'no_head': return 'No header — an older format'
    case 'head': return HEAD[arg] || 'The header has a line that is not a field'
    case 'missing': return arg ? `No ${FIELD[arg] || arg} in the header` : 'Not in the library'
    case 'empty': return `The ${FIELD[arg] || arg} is empty`
    case 'too_long': return `The ${FIELD[arg] || arg} is too long`
    case 'bad_name': return 'The file name is not lowercase letters, digits and _'
    case 'name_mismatch': return 'The name in the header differs from the file name'
    case 'no_title': return 'No “# Skill:” title line'
    case 'missing_part': return `No ${PART[arg] || arg} section`
    case 'empty_part': return `The ${PART[arg] || arg} section is empty`
    case 'duplicate_part': return `The ${PART[arg] || arg} section appears twice`
    case 'part_order': return 'The sections are out of order'
    case 'too_large': return 'Larger than 256 KB — not read'
    case 'reserved_name': return 'Its name is one Windows reserves'
    default: return String(code)
  }
}

/** 초안이 아닌 편의 정규형 밖 노트 → 한 줄(null 이면 보이지 않는 노트). */
export function noteText(code) {
  const [kind, arg = ''] = String(code).split(/:(.*)/s)
  switch (kind) {
    case 'bad_visibility': return 'The visibility value is invalid; kept internal'
    case 'unknown_key': return `Keeps a header key this screen does not show: ${arg}`
    case 'too_long': return arg === 'tags' ? 'The tags line is longer than 200 characters' : null
    case 'extra_h2': return `Has an extra section “${arg}” inside another`
    case 'text_before_task': return 'Has text before the Task section'
    case 'over_prompt_cap': return 'Longer than a prompt carries — the end is cut off when it runs'
    default: return null
  }
}

/** 첫 문제의 짧은 상태와 고칠 칸. 알 수 없는 코드는 원문을 표시하지 않는다. */
export function statusLine(skill) {
  const [kind, arg = ''] = String(skill?.reasons?.[0] || '').split(/:(.*)/s)
  if (kind === 'no_head') return { label: 'Older format', action: 'Convert', focus: 'description' }
  if (['missing_part', 'empty_part'].includes(kind)) {
    const actions = { checks: 'Add checks', task: 'Add task', procedure: 'Add steps' }
    return { label: `No ${PART[arg] ? arg : 'section'}`, action: actions[arg] || 'Fix', focus: PART[arg] ? arg : 'markdown' }
  }
  if (['missing', 'empty'].includes(kind)) return { label: `No ${{ when_to_use: 'when-to-use', tools: 'tools line' }[arg] || (arg in EMPTY_FIELDS ? arg : 'field')}`, action: 'Fill in', focus: arg in EMPTY_FIELDS ? arg : 'markdown' }
  if (kind === 'too_long') return { label: `${arg in EMPTY_FIELDS ? arg : 'Field'} too long`, action: 'Shorten', focus: arg in EMPTY_FIELDS ? arg : 'markdown' }
  const labels = { head: "Header can't be read", bad_name: 'Invalid file name', name_mismatch: 'Name differs from file', no_title: 'No title line', duplicate_part: 'Duplicate section', part_order: 'Sections out of order', too_large: 'File too large', reserved_name: 'Reserved file name' }
  return { label: labels[kind] || 'Needs a fix', action: 'Fix', focus: kind === 'no_title' ? 'title' : 'markdown' }
}

/** 붙이는 픽커가 막는 까닭 — 없음 · 초안 · 이미 붙음 · 가득 참. 붙일 수 있으면 ''. */
export function attachBlock(skill, { attached = [], max = MAX_AGENT_SKILLS } = {}) {
  if (!skill) return 'Not in the library'
  if (attached.includes(skill.file)) return 'Already attached'
  if (skill.draft) return `Draft — ${reasonText((skill.reasons || [])[0] || 'no_head')}`
  if (attached.length >= max) return `At most ${max} skills`
  return ''
}

/** 목록 찾기 — 서버 `GET /api/skills?q=` 와 같은 규칙(skill_store._matches): 낱말마다 이름 · 제목 · 머리 · 꼬리표 어딘가에. 꼬리표는 정확히. */
export function matchesSkill(skill, q = '', tag = '') {
  if (tag && !(skill.tags || []).includes(tag.trim().toLowerCase())) return false
  const words = String(q).toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return true
  const hay = [skill.name, skill.title, skill.description, skill.when_to_use, skill.tools, ...(skill.tags || [])]
    .join(' ').toLowerCase()
  return words.every((w) => hay.includes(w))
}

/** Repository 목록의 읽기 전용 묶음 열쇠 `<묶음 id>:<이름>`(예: `del:x`) → `{group, name}`. 저장소 스킬 이름에는 `:` 가 올 수 없으니(skill_store.NAME_RE) 그 밖은 null.
 *  묶음과 그 상세 읽기는 확장의 제공자가 낸다(`repositoryGroups()`, features/repository/Skills.jsx · C1-34) - 이 함수는 열쇠의 꼴만 가른다. */
export function groupSkillRef(key) {
  const [, group, name] = /^([^:]+):([^:]+)$/.exec(key ?? '') || []
  return group ? { group, name } : null
}

/** `x.md` → 저장소 요약(없으면 null). */
export const skillByFile = (skills, file) => (skills || []).find((s) => s.file === file) || null

/** 붙인 이름 하나의 표시 — 제목이 있으면 제목, 없으면 줄기. */
export const skillLabel = (skill, file) => (skill && (skill.title || skill.name)) || String(file || '').replace(/\.md$/, '')

/** Studio 도구의 파일인가 — 도구도 스킬 폴더의 파일이지만(builder_library.PREFIX · TAG) 화면에서는 Tools 의 것이라 스킬 목록과 고르기 창에 서지 않는다. */
export const isToolFile = (skill) => String(skill?.name || '').startsWith('studio_tool_') && (skill.tags || []).includes('studio-tool')

/** 스킬 목록 — 도구의 파일을 뺀 도서관. 아직 읽지 못했으면 null 그대로다. */
export const onlySkills = (skills) => skills && skills.filter((skill) => !isToolFile(skill))

// backend/frontmatter.py 의 MAX_HEAD_LINES 와 같다 — 첫 줄 `---` 뒤 64줄 안에 닫는 `---` 가 있어야 머리다
const MAX_HEAD_LINES = 64

/** 세 절이 없는 스킬 상세의 본문(Markdown) — 파일 머리가 있을 때만 첫 머리 하나를 빼고, 본문이 비면 '' 을 돌려준다.
 *  `no_head` 까닭이 있으면 첫 `---` 도 본문의 가로줄이므로 그대로 둔다. 편집기와 서버 응답은 원문 전체를 그대로 쓴다. */
export function skillBody(skill) {
  const raw = typeof skill?.content === 'string' ? skill.content : ''
  const text = raw.replace(/^\ufeff/, '').replace(/\r\n?/g, '\n')
  if (!text.trim()) return ''
  if ((skill?.reasons || []).includes('no_head')) return text.replace(/^(?:[ \t]*\n)+/, '').trimEnd()
  const lines = text.split('\n')
  if (lines[0] === '---') {
    const limit = Math.min(lines.length, MAX_HEAD_LINES + 2)
    for (let i = 1; i < limit; i++) {
      if (lines[i] === '---') return lines.slice(i + 1).join('\n').replace(/^(?:[ \t]*\n)+/, '').trimEnd()
    }
  }
  return text.replace(/^(?:[ \t]*\n)+/, '').trimEnd()
}
