// 명령 팔레트(⌘K)의 항목 · 순위 · 그룹 · 최근 항목 규칙(ux12-traycer-extras) — 순수 모듈이라 노드로 잰다.
//
// 항목은 네 소스에서 온다: 탭(`App.jsx` 의 `TABS` 와 탭이 아닌 자리 `lib/tabPlaces.js` 의 `PLACES` 를 prop 으로 받는다 — **탭 id · 라벨을 여기에
// 다시 적지 않는다**) · 에이전트(로스터) · 동작(`App` 이 만든 배열) · 에이전트 팀(`GET /api/structures`). 동작은 Traycer 의 명령 팔레트(`lib/commands/{types,grouping}.ts`)를
// 참고했다 — 항목 모델(`id` · `label` · `keywords` · `group` · `shortcut`), 그룹 머리, 최근 8개를 맨 앞으로. 코드는 옮기지 않았고 점수 함수와
// 소스는 Nabla 의 데이터에 맞춰 새로 짰다(`cmdk` 를 쓰지 않는다).

export const GROUPS = [
  { id: 'recent', label: 'Recent' },
  { id: 'go', label: 'Go to' },
  { id: 'agent', label: 'Agents' },
  { id: 'action', label: 'Actions' },
  { id: 'team', label: 'Agent Teams' },
]
const GROUP_ORDER = ['go', 'agent', 'action', 'team']   // 검색어가 없을 때 Recent 다음 순서(동점일 때도 이 순서)
export const MAX_RECENT = 8
export const MAX_RECENT_SHOWN = 6
export const MAX_ROWS = 40

const str = (v) => (typeof v === 'string' ? v : '')
const norm = (v) => str(v).normalize('NFC').toLowerCase().trim()

// 제작 진입도 동작이다(D532 · D698). Studio는 탭 id를 만들지 않고 App의 콜백으로 연다 — New agent 는 에이전트 만들기, New team 는 Agent Hub 의 팀 만들기 창,
// New workflow 는 Studio 빈 캔버스, New swarm 은 Runs 의 새 스웜 창(D765 - 스웜을 돌리는 엔진이 없는 판에는 없다, D807), Open Studio 는 Studio(숨겨 둔 Studio 가 있으면 그 자리), Open tools · Open custom MCP 는 Studio 의 그 도서관(D769 - MCP 가 꺼진 판이면 뒤의
// 것은 없다)이고, Open Labs 는 내 모델의 화면(D810 - 그 화면이 있는 판만)이다. Studio 의 Skills 는 Go to 의 탭 줄(`Skills`)이 연다. 옛 이름 `new agent team`(D532) ·
// `create agent` · `builder studio`(D532)는 낱말로 남겨 그대로 찾힌다. ⌘K 의 기존 팀 항목은 parseRecent 에서 새 id 로 읽는다
export function creationActions({ onNewAgent, onNewTeam, onNewWorkflow, onNewSwarm = null, onOpenStudio, onOpenTools = null, onOpenServers = null, onOpenLabs = null }) {
  return [
    { id: 'new-agent', label: 'New agent', keywords: ['create agent', 'add agent', 'studio'], run: onNewAgent },
    { id: 'new-team', label: 'New team', keywords: ['create', 'studio', 'builder studio', 'new agent team'], run: onNewTeam },
    { id: 'new-workflow', label: 'New workflow', keywords: ['create', 'studio', 'canvas', 'agentic workflow'], run: onNewWorkflow },
    ...(onNewSwarm ? [{ id: 'new-swarm', label: 'New swarm', keywords: ['create', 'many agents', 'parallel', 'split', 'run'], run: onNewSwarm }] : []),
    { id: 'studio', label: 'Open Studio', keywords: ['builder studio', 'create', 'agent', 'agentic workflow', 'team', 'workflows', 'skills'], run: onOpenStudio },
    ...(onOpenTools ? [{ id: 'studio-tools', label: 'Open tools', keywords: ['studio', 'new tool', 'create tool', 'template'], run: onOpenTools }] : []),
    ...(onOpenServers ? [{ id: 'studio-mcp', label: 'Open custom MCP', keywords: ['studio', 'apps', 'mcp server', 'mcp servers', 'add server', 'connector'], run: onOpenServers }] : []),
    ...(onOpenLabs ? [{ id: 'labs', label: 'Open Labs', keywords: ['models', 'my models', 'local model', 'add model', 'hugging face', 'download', 'train', 'fine-tune', 'computers', 'gpu', 'vm', 'server', 'ssh', 'rent'], run: () => onOpenLabs() }] : []),
  ]
}

/** 네 소스를 한 목록으로 — 각 항목 `{ id, kind, group, label, sub, hint, badge, shortcut, keywords, ref, run, icon }`. id 는 `tab:` · `agent:` · `action:` · `team:` 접두.
 *  `icon` 은 받은 탭 · 동작의 아이콘 컴포넌트(없으면 null)다 - 팔레트 줄의 16px 그림이다 */
export function buildItems({ tabs = [], activeTab = null, roster = [], actions = [], teams = [] } = {}) {
  const items = []
  for (const t of tabs || []) {
    if (!t || !t.id) continue
    items.push({ id: `tab:${t.id}`, kind: 'tab', group: 'go', label: str(t.label) || String(t.id), sub: str(t.desc), hint: t.id === activeTab ? 'current' : '',
      badge: '', shortcut: '', keywords: [str(t.desc)], ref: t.id, run: null, icon: typeof t.icon === 'function' ? t.icon : null })
  }
  for (const a of roster || []) {
    if (!a || !a.id || a.platform_agent) continue          // Del 은 Agent Hub 의 내장 카드라 에이전트 줄이 아니다
    const name = str(a.name) || String(a.id)
    // 고르면 Agent Hub 의 그 에이전트를 연다(D654 - 채팅 엔진은 상대를 미리 고를 길이 없다)
    items.push({ id: `agent:${a.id}`, kind: 'agent', group: 'agent', label: `Open ${name}`, sub: str(a.description), hint: '', badge: '',
      shortcut: '', keywords: [String(a.id), name], ref: a.id, run: null, icon: null })
  }
  for (const x of actions || []) {
    if (!x || !x.id) continue
    items.push({ id: `action:${x.id}`, kind: 'action', group: 'action', label: str(x.label), sub: '', hint: str(x.hint), badge: '',
      shortcut: str(x.shortcut), keywords: Array.isArray(x.keywords) ? x.keywords.map(str) : [], ref: x.id, run: typeof x.run === 'function' ? x.run : null,
      icon: typeof x.icon === 'function' ? x.icon : null })
  }
  for (const s of teams || []) {
    if (!s || !s.id) continue
    items.push({ id: `team:${s.id}`, kind: 'team', group: 'team', label: str(s.name) || String(s.id), sub: str(s.description) || String(s.id), hint: '',
      badge: s.verified ? 'Verified' : '', shortcut: '', keywords: [str(s.description), String(s.id)], ref: s.id, run: null, icon: null })
  }
  return items
}

/** 한 항목의 점수 — 라벨 정확 100 · 접두 80 · 단어 접두 60 · 부분 40 · 키워드 부분 20 · 그 밖은 0(제외). 빈 검색어는 1(전부 포함). */
export function score(item, query) {
  const q = norm(query)
  if (!q) return 1
  const label = norm(item.label)
  if (label === q) return 100
  if (label.startsWith(q)) return 80
  if (label.split(/[\s\-_/·:]+/).some((w) => w && w.startsWith(q))) return 60
  if (label.includes(q)) return 40
  if ((item.keywords || []).some((k) => norm(k).includes(q)) || norm(item.sub).includes(q)) return 20
  return 0
}

/** 최근 id 목록 보관 — 맨 앞으로, 중복 제거, 최대 `MAX_RECENT`. */
export function pushRecent(list, id, max = MAX_RECENT) {
  const keep = Array.isArray(list) ? list.filter((x) => typeof x === 'string') : []
  return [id, ...keep.filter((x) => x !== id)].slice(0, max)
}

/** 저장된 글 → 최근 id 배열. 깨진 JSON · 배열 아님 · 문자열 아님은 버린다. */
export function parseRecent(raw) {
  try {
    const v = JSON.parse(raw)
    if (!Array.isArray(v)) return []
    return v.filter((x) => typeof x === 'string' && x).slice(0, MAX_RECENT)
      .map((id) => id === 'action:new-squad' ? 'action:new-team' : id.replace(/^squad:/, 'team:'))
  } catch { return [] }
}

/** 보일 행과 평평한 항목 목록(`flat` 은 `rows` 의 항목과 같은 순서 · 같은 수다) — `{ rows, flat }`. `rows` 는 `{ type: 'header', group, label }` | `{ type: 'item', item }`.
 *  검색어가 없으면 Recent(지금 있는 항목만 최대 6) → Go to → Agents → Actions → Agent Teams. 있으면 매치만 그룹별로, 그룹은 가장 높은 점수 순
 *  (동점이면 기본 순서), 그룹 안은 점수 → 원래 순서. 최대 `MAX_ROWS` 항목. */
export function arrange(items, query, recent = []) {
  const all = Array.isArray(items) ? items : []
  const q = norm(query)
  const rows = []
  const flat = []
  const push = (group, label, list) => {
    if (!list.length) return
    rows.push({ type: 'header', group, label })
    for (const item of list) { rows.push({ type: 'item', item }); flat.push(item) }
  }
  if (!q) {
    const byId = new Map(all.map((i) => [i.id, i]))
    const recents = []
    for (const id of Array.isArray(recent) ? recent : []) {
      const hit = byId.get(id)
      if (hit && !recents.includes(hit)) recents.push(hit)
      if (recents.length >= MAX_RECENT_SHOWN) break
    }
    push('recent', 'Recent', recents)
    for (const gid of GROUP_ORDER) push(gid, GROUPS.find((g) => g.id === gid).label, all.filter((i) => i.group === gid))
    // 검색어가 없으면 전부 그린다(팀은 스크롤) — 보이는 항목과 키보드로 고를 수 있는 항목이 같은 목록이어야 한다(`flat` 을 자르지 않는다)
    return { rows, flat }
  }
  const scored = all.map((item, index) => ({ item, index, s: score(item, q) })).filter((x) => x.s > 0)
  const groups = GROUP_ORDER.map((gid) => {
    const list = scored.filter((x) => x.item.group === gid).sort((a, b) => b.s - a.s || a.index - b.index)
    return { gid, list, best: list.length ? list[0].s : 0 }
  }).filter((g) => g.list.length)
  groups.sort((a, b) => b.best - a.best || GROUP_ORDER.indexOf(a.gid) - GROUP_ORDER.indexOf(b.gid))
  let left = MAX_ROWS
  for (const g of groups) {
    if (left <= 0) break
    const part = g.list.slice(0, left).map((x) => x.item)
    left -= part.length
    push(g.gid, GROUPS.find((x) => x.id === g.gid).label, part)
  }
  return { rows, flat }
}
