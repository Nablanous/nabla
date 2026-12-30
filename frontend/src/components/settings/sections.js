// Settings 칸의 절(D670 - 플랫폼 설계 3.2) - 순수 모듈이다(React · DOM · api.js 를 부르지 않는다). 절 id 는 닫힌 목록이고 여는 길이 모두 이 목록으로 잰다:
// 계정 메뉴의 Settings · Ctrl+, · ⌘K 의 `Settings: <절>` · 해시 `#settings/<절>` · 셸의 문(`open-settings`) · 엔진의 `nabla:open`(포크 계약 6절의 목록과 같아야 한다).
// 별칭은 셋이다 - `memory` · `spend` 는 그 절 자신이고, `members` 는 Account 절이다(그 절의 People on this computer - 옛 조직 창은 걷었고 조직은 Workspace 에 있다, D674).
//
// 엔진이 써야 하는 값(엔진 출처의 클라이언트 설정 · 서버 settings.json · 단축키)은 그 절의 본문에 엔진의 포크 페이지(`/nabla/settings/<page>`)를 틀로 넣는다 -
// `engine` 이 그 페이지 이름이다(엔진의 `NABLA_SETTINGS_PAGES` · 백엔드 `chat_engine.SETTINGS_PAGES` 와 같은 목록). Chat 묶음은 엔진 페이지뿐이라 엔진이 구성되지
// 않은 판(공개판 포함)에는 묶음째 없다. 나머지 절의 틀은 엔진이 구성된 판에만 Nabla 의 줄 옆에 선다.

/** 묶음 - `label` 이 null 인 첫 묶음은 이름표 없이 선다 */
export const SETTINGS_GROUPS = Object.freeze([
  { id: 'general', label: null },
  { id: 'chat', label: 'Chat' },
  { id: 'agents', label: 'Agents and safety' },
  { id: 'computer', label: 'This computer' },
])

/**
 * 절 - `{ id, group, title, engine?, engineOnly?, mcpOnly?, ownHead? }`. `engine` 은 그 절이 틀에 넣는 엔진 페이지, `engineOnly` 는 엔진 페이지만 있는 절(엔진이 없으면 절이 없다),
 * `ownHead` 인 절은 제목을 스스로 그린다. 절 머리에 늘 보이는 설명은 두지 않는다(D752 - 제목이 이름이다). 차례가 곧 칸의 차례다.
 */
export const SETTINGS_SECTIONS = Object.freeze([
  { id: 'account', group: 'general', title: 'Account' },
  { id: 'appearance', group: 'general', title: 'Appearance' },
  { id: 'notifications', group: 'general', title: 'Notifications', engine: 'notifications' },
  { id: 'privacy', group: 'general', title: 'Privacy' },
  { id: 'chat', group: 'chat', title: 'Chat', engine: 'chat', engineOnly: true },
  { id: 'voice', group: 'chat', title: 'Voice', engine: 'voice', engineOnly: true },
  { id: 'new-threads', group: 'chat', title: 'New threads', engine: 'threads', engineOnly: true },
  { id: 'diffs', group: 'chat', title: 'Diffs & reviews', engine: 'diffs', engineOnly: true },
  { id: 'projects-git', group: 'chat', title: 'Projects & Git', engine: 'projects-git', engineOnly: true },
  { id: 'scheduled-prompts', group: 'chat', title: 'Scheduled prompts', engine: 'scheduled', engineOnly: true },
  { id: 'shortcuts', group: 'chat', title: 'Shortcuts', engine: 'keybindings' },
  { id: 'connect-apps', group: 'agents', title: 'Connect Apps', ownHead: true, mcpOnly: true },
  { id: 'approvals', group: 'agents', title: 'Approvals' },
  { id: 'spend', group: 'agents', title: 'Spend' },
  { id: 'api-keys', group: 'agents', title: 'API keys' },
  { id: 'agent-access', group: 'agents', title: 'Agent access' },
  { id: 'memory', group: 'agents', title: 'Memory' },
  { id: 'power', group: 'computer', title: 'Power' },
  { id: 'browser', group: 'computer', title: 'Browser', engine: 'browser' },
  { id: 'computer-use', group: 'computer', title: 'Computer use', engine: 'computer-use', engineOnly: true },
  { id: 'connect', group: 'computer', title: 'Computers', engine: 'connections' },
  { id: 'maintenance', group: 'computer', title: 'Maintenance', engine: 'maintenance' },
  { id: 'about', group: 'computer', title: 'About', engine: 'licenses' },
])

/** 절 id 의 닫힌 목록 - 포크 계약 6절의 `section` 목록과 같은 차례 · 같은 값이다 */
export const SECTION_IDS = Object.freeze(SETTINGS_SECTIONS.map((s) => s.id))

/** 엔진 페이지의 닫힌 목록 - 엔진의 `NABLA_SETTINGS_PAGES` 와 같다(`diagnostics` 는 Maintenance 틀 안에서 그 페이지가 연다) */
export const ENGINE_PAGES = Object.freeze(['notifications', 'chat', 'voice', 'threads', 'diffs', 'projects-git', 'scheduled', 'keybindings', 'browser',
  'computer-use', 'connections', 'maintenance', 'diagnostics', 'licenses'])

/** 이 PC 에서 앱을 연 멤버의 절 - 그 사람의 몫만 선다(옛 `MemberSettings`) */
export const MEMBER_SECTION_IDS = Object.freeze(['account', 'appearance', 'memory', 'about'])

export const isSettingsSection = (value) => typeof value === 'string' && SECTION_IDS.includes(value)
export const sectionById = (id) => SETTINGS_SECTIONS.find((s) => s.id === id) || null

/**
 * 받은 값이 여는 곳 - `{ section }`(그 절 - 별칭 `members` 는 Account) · null(모르는 값 - 아무것도 열지 않는다).
 * 빈 값(undefined · null · '')은 `{ section: null }` - 칸이 지난번 자리에서 열린다.
 */
export function settingsTarget(raw) {
  if (raw === undefined || raw === null || raw === '') return { section: null }
  if (raw === 'members') return { section: 'account' }
  return isSettingsSection(raw) ? { section: raw } : null
}

/**
 * 이 판에서 서는 절 - `member`(이 PC 의 멤버 앱) · `engine`(엔진 몫을 그리는가, `engineShown`). 묶음은 서는 절이 하나라도 있을 때만 선다.
 * Agent access 는 MCP 꾸러미가 없는 판(공개판, lib/features.js)에도 선다 - 연결 열쇠 · 에이전트 신원은 Chat 엔진을 둔 공개판 주인이 연결을 보고 거둘 유일한
 * 자리다. MCP 몫(개인 에이전트 깨우기 · 원격 MCP)만 그 절 안에서 숨는다(SettingsPane, D670 - 세 번째 독립 검토 3).
 */
export function visibleSections({ member = false, engine = false, mcp = true, account = false } = {}) {
  if (member) return SETTINGS_SECTIONS.filter((s) => MEMBER_SECTION_IDS.includes(s.id))
  return SETTINGS_SECTIONS.filter((s) => (!account || s.id !== 'privacy') && (!s.engineOnly || engine) && (!s.mcpOnly || mcp))
}

/**
 * 엔진 몫(Chat 묶음 · 절 안의 엔진 틀)을 그리는가. 멤버 앱과 계정 세션(공유 모드의 동료)은 아니다 - `GET /api/engine/status` 가 이 PC 주인만의 길이라 그들에게는
 * 거절(403)이 온다. 모르는 동안(idle · loading)은 있다고 본다(Chat 묶음이 번쩍이지 않게). 읽기에 실패했거나 구성되지 않았다고 답하면 없다.
 */
export function engineShown({ member = false, account = false, phase = 'idle', configured = false } = {}) {
  if (member || account) return false
  if (phase === 'idle' || phase === 'loading') return true
  return phase === 'ready' && configured === true
}

/**
 * 서는 절을 묶음으로 - `[{ id, label, sections }]`, 빈 묶음은 뺀다. 엔진이 없는 판(공개판 · 엔진을 아직 갖추지 않은 설치)에는 Chat 묶음에 Shortcuts 하나만 남는다 -
 * 그때는 `Chat` 이름표를 세우지 않고 Shortcuts 를 이름표 없는 첫 묶음의 Privacy 뒤에 둔다(플랫폼 N7 - 줄 하나를 위한 묶음 이름은 읽는 사람에게 Chat 이 있다고 말한다).
 */
export function groupedSections(sections) {
  const groups = SETTINGS_GROUPS.map((g) => ({ ...g, sections: sections.filter((s) => s.group === g.id) }))
  const chat = groups.find((g) => g.id === 'chat')
  const general = groups.find((g) => g.label === null)
  if (chat.sections.length && chat.sections.every((s) => s.id === 'shortcuts') && general.sections.length) {
    general.sections = [...general.sections, ...chat.sections]
    chat.sections = []
  }
  return groups.filter((g) => g.sections.length)
}

/** 열 절 - 청한 절이 이 판에 서면 그것, 아니면 지난번 절, 그것도 없으면 첫 절 */
export function pickSection(requested, last, sections) {
  const ids = sections.map((s) => s.id)
  if (requested && ids.includes(requested)) return requested
  if (last && ids.includes(last)) return last
  return ids[0] || null
}

/** 해시 깊은 연결 `#settings/<절>` → 절 id 또는 별칭 `members`(빈 절은 ''), 그 꼴이 아니면 null. 모르는 절은 null 이다 - 여는 쪽이 settingsTarget 으로 푼다 */
export function settingsHashSection(hash) {
  if (typeof hash !== 'string') return null
  const m = /^#settings(?:\/([a-z-]{1,32}))?$/.exec(hash)
  if (!m) return null
  if (!m[1]) return ''
  return settingsTarget(m[1]) ? m[1] : null
}

/** ⌘K 의 `Settings: <절>` 항목 - `{ id, label, keywords, section }`. 멤버는 그 사람의 절만, 엔진이 없는 판에는 Chat 묶음이 없다 */
export function paletteSectionItems(opts = {}) {
  return visibleSections(opts).map((s) => ({ id: `settings:${s.id}`, label: `Settings: ${s.title}`, keywords: ['settings', 'preferences', s.id.replace('-', ' ')],
    section: s.id }))
}
