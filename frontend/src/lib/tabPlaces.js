// 탭이 아닌 자리와 옛 탭 id(D224 · Workspace PRD §6.1, WP02 · D517) — 탭 정의는 App.jsx 의 TABS 하나이고, 여기는 "이 id 를 받으면 어디를 여나" 만 쥔다.
// 옛 Team 탭(`org`)은 Agent Hub 의 Agent Teams 구역이 됐고 옛 Memory 탭(`memory`)은 Settings › Memory 가 됐다. 옛 Apps 탭(`apps`)은 Agent Hub 의 에이전트 상세 › Apps 가 됐다 -
// 앱은 에이전트 하나에 잇는 것이라 이 자리는 에이전트 구역을 열고, 에이전트 상세가 열려 있으면 App 이 그 상세를 Apps 보기로 돌린다(`section: 'apps'`).
// ⌘K 의 최근 항목(`tab:org` · `tab:apps` · `tab:memory`)과 화면 안의 이동(`open('org')`)이 옛 id 를 들고 있어 그대로 받는다.
import { repositoryTabId } from './repository.js'

// 팔레트의 Go to 에 탭 뒤로 붙는 자리 — `{ id, label, desc }` 는 탭과 같은 꼴이고, `tab` · `section` 또는 `settings` 가 여는 곳이다
export const PLACES = [
  { id: 'org', label: 'Agent Teams', desc: 'In Agent Hub — view, manage and run your saved agent teams', tab: 'agents', section: 'teams' },
  { id: 'apps', label: 'Apps', desc: 'In Agent Hub — open an agent, then Apps, to connect official MCP apps to it', tab: 'agents', section: 'apps' },
  { id: 'memory', label: 'Memory', desc: 'In Settings — view, search and delete stored memories', settings: 'memory' },
]

/** 받은 id 가 여는 자리 — `{ tab, section, settings }`. 탭이면 `tab`(+ 그 안의 구역 `section`), Settings 의 절이면 `settings` 다. 모르는 id 는 탭 id 그대로다. */
export function tabPlace(raw) {
  const place = PLACES.find((p) => p.id === raw)
  if (place) return { tab: place.tab || null, section: place.section || null, settings: place.settings || null }
  return { tab: repositoryTabId(raw), section: null, settings: null }
}
