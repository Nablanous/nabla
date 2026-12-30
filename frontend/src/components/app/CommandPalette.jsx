// ⌘K 명령 팔레트 — 팀 · 탭 · 에이전트 · 동작을 한 칸에서 찾는다(D118 R4 에서 App.jsx 에서 옮겼고, ux12-traycer-extras 가 팀 검색 하나이던 것을 넓혔다).
// 항목 규칙(소스 넷 · 점수 · 그룹 · 최근)은 `lib/commandItems.js`(순수)에 있다. 탭 목록은 `App.jsx` 의 `TABS` 를 prop 으로 받는다 — id · 라벨을 여기에 적지 않는다.
// 겉(D197 · D698 - 채팅 엔진의 팔레트 꼴) — 불투명 `bg-scrim/60` · 12px 모서리의 중간 창(Modal `md`, 위에 붙음) 안에 44px 찾기 줄(16px 돋보기 · 15px 입력칸) · 줄
// (`.menu-item palette-row` - 16px 그림 · 13px 이름 · 12px 설명 · 끝의 단축키 `Kbd`, 왼쪽 막대 없음) · 묶음 이름(`.menu-label`) · 바닥 띠의 키 안내(`Kbd`:
// `↑` `↓` Navigate · `Enter` Select · `Esc` Close). 줄의 표지(Verified)는 칩이 아니라 점 + 낱말(`.status-text`)이다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { IconSearch } from '../icons.jsx'
import Kbd from '../Kbd.jsx'
import Modal from '../Modal.jsx'
import StateWord from '../StateWord.jsx'
import ErrorState from '../ui/ErrorState.jsx'
import { isInternalGroup } from '../../lib/groups.js'
import { arrange, buildItems, parseRecent, pushRecent } from '../../lib/commandItems.js'
import { readStored, writeStored } from '../../lib/storage.js'
import { displayName } from '../../lib/format.js'
import { errorText } from '../../lib/errorText.js'
import { api } from '../../api.js'

export const RECENT_KEY = 'nabla.palette.recent'

// props: onClose · onRun(item) · tabs([{id,label,desc,icon}]) · activeTab · roster · actions([{id,label,hint,keywords,shortcut,icon,run}]) ·
// withTeams(거짓이면 팀을 읽지도 내지도 않는다 - 이 PC 의 멤버는 팀을 열 화면이 없다)
export default function CommandPalette({ onClose, onRun, tabs = [], extraTab = null, activeTab = null, roster = [], actions = [], withTeams = true }) {
  const [structures, setStructures] = useState(null) // null=로딩, []=빈
  const [err, setErr] = useState(null)
  const [q, setQ] = useState('')
  const [cursor, setCursor] = useState(0)
  const inputRef = useRef(null)
  const cursorRef = useRef(null)
  const [recent] = useState(() => parseRecent(readStored(RECENT_KEY)))

  const load = () => {
    setErr(null)
    if (!withTeams) { setStructures([]); return }
    api.structures().then(setStructures).catch((e) => setErr(errorText(e, { doing: 'load the teams' })))
  }
  useEffect(() => { load() }, [])
  useEffect(() => { inputRef.current?.focus() }, [])

  // 이름은 엔티티를 풀어 보인다(displayName) — 옛 저장 팀의 '&amp;' 같은 원문이 그대로 뜨지 않게. 저장값은 그대로다
  const teams = useMemo(() => (structures || [])
    .filter((s) => !isInternalGroup(s.meta.group))
    .map((s) => ({ id: s.meta.id, name: displayName(s.meta.name), description: s.meta.description, verified: s.meta.status === 'verified' })), [structures])
  const items = useMemo(() => buildItems({ tabs: extraTab ? [...tabs, extraTab] : tabs, activeTab, roster, actions, teams }),
    [tabs, extraTab, activeTab, roster, actions, teams])
  const { rows, flat } = useMemo(() => arrange(items, q, recent), [items, q, recent])
  useEffect(() => { setCursor(0) }, [q])
  useEffect(() => { cursorRef.current?.scrollIntoView?.({ block: 'nearest' }) }, [cursor, rows])

  const pick = (item) => {
    if (!item) return
    writeStored(RECENT_KEY, JSON.stringify(pushRecent(recent, item.id)))
    onRun(item)
  }

  // 껍데기는 공용 Modal(Esc·포커스·Tab 가두기) — 항목은 버튼으로 둔다(스펙이 `getByRole('button')` 으로 고른다). 그룹 머리는 버튼이 아니다.
  let at = -1
  return (
    <Modal onClose={onClose} label="Search commands" align="top" size="md" boxTestId="palette" className="overflow-hidden">
      <div className="flex h-11 items-center gap-2.5 px-4">
        <IconSearch size={16} className="shrink-0 text-dim" />
        <input
          ref={inputRef}
          data-testid="palette-input"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') { e.preventDefault(); setCursor((c) => Math.min(c + 1, flat.length - 1)) }
            else if (e.key === 'ArrowUp') { e.preventDefault(); setCursor((c) => Math.max(c - 1, 0)) }
            else if (e.key === 'Enter') { e.preventDefault(); pick(flat[cursor]) }
          }}
          placeholder="Search…"
          aria-label="Search commands"
          className="flex-1 bg-transparent text-base text-ink outline-none placeholder:text-dim"
        />
      </div>
      <div className="max-h-[360px] overflow-y-auto p-1">
        {rows.map((row) => {
          if (row.type === 'header') {
            return (
              <div key={`h-${row.group}`} role="presentation" data-testid="palette-group" data-group={row.group}
                className="menu-label px-4 pt-2 pb-1">{row.label}</div>
            )
          }
          const item = row.item
          at += 1
          const i = at
          const Icon = item.icon
          return (
            <button key={`${row.group || ''}-${item.id}-${i}`} ref={i === cursor ? cursorRef : null} onClick={() => pick(item)} onMouseEnter={() => setCursor(i)}
              data-testid="palette-item" data-item-id={item.id} data-kind={item.kind}
              aria-current={i === cursor ? 'true' : undefined} data-active={i === cursor ? '' : undefined}
              className="menu-item palette-row gap-2.5 px-3 py-1.5">
              {Icon ? <Icon size={16} className="shrink-0 text-dim" /> : null}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm text-ink">{item.label}</span>
                {item.sub && <span className="block truncate text-xs text-dim">{item.sub}</span>}
              </span>
              {item.badge && <StateWord className="shrink-0">{item.badge}</StateWord>}
              {item.hint && <span className="shrink-0 text-xs text-dim">{item.hint}</span>}
              {item.shortcut && <Kbd className="shrink-0">{item.shortcut}</Kbd>}
            </button>
          )
        })}
        {err && <ErrorState className="px-3 py-1.5" title={err.line} detail={err.detail} onRetry={load} />}
        {!err && structures === null && flat.length === 0 && <div className="px-4 py-6 text-center text-sm text-dim">Loading…</div>}
        {!err && structures !== null && flat.length === 0 && (
          <div data-testid="palette-empty" className="px-4 py-6 text-center text-sm text-dim">No matches</div>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line px-4 py-2 text-xs text-mut" data-testid="palette-keys">
        <span className="flex items-center gap-1"><Kbd>↑</Kbd><Kbd>↓</Kbd>Navigate</span>
        <span className="flex items-center gap-1"><Kbd>Enter</Kbd>Select</span>
        <span className="flex items-center gap-1"><Kbd>Esc</Kbd>Close</span>
      </div>
    </Modal>
  )
}
