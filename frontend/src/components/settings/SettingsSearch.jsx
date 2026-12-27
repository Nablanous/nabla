// Settings 의 찾기 칸과 결과(D879). 칸은 절 목록 맨 위에 서고, 글을 적는 동안 결과가 절 목록의 자리에 선다. 고르면 그 절이 열리고 그 설정이 가운데로 와 잠깐 물든다.
// 키보드 - Ctrl+F(맥은 ⌘F)로 칸에 서고, ↑↓ 로 고르고, Enter 로 간다. Esc 는 적은 글을 먼저 지우고, 빈 칸에서는 Settings 를 닫는다.
// 엔진 페이지의 설정은 런타임 묶음이 제 표를 준다 - 칸에 처음 섰을 때 읽는다(Chat 을 연 적이 있으면 이미 와 있다). 읽지 못하면 Nabla 의 설정만 찾는다.
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import SearchField from '../SearchField.jsx'
import { loadRuntime } from '../../features/chat/runtimeHost.js'
import { useEscape } from '../../lib/useEscape.js'
import { openFold, searchableSettings, searchSettings, settingsRow } from './settingsSearch.js'

const WAIT_MS = 6000        // 그 절의 묶음이 오고 엔진의 페이지가 이어지는 동안 줄을 기다린다
const LATE_MS = 1500        // 이만큼 지나도 없는 줄은 지금 서지 않는 줄로 보고 그 묶음을 대신 보인다
const FOLD_MS = 260         // 접힌 묶음이 다 펼쳐지는 시간(엔진의 200ms 에 한 박자)
const GLOW_MS = 1800

/**
 * 찾기의 상태 - `{ query, setQuery, results, at, setAt, load }`. `have` 는 갖춘 조건의 목록, `engine` 은 엔진 몫을 그리는가(sections.js 의 engineShown)
 */
export function useSettingsSearch({ sections, have, engine }) {
  const [query, setQueryText] = useState('')
  const [at, setAt] = useState(0)
  const [engineRows, setEngineRows] = useState(null)
  const wanted = useRef(false)
  const load = useCallback(() => {
    if (!engine || wanted.current) return
    wanted.current = true
    loadRuntime().then((native) => setEngineRows(native.nablaSettingsSearch?.() || []), () => { wanted.current = false })
  }, [engine])
  const key = `${sections.map((s) => s.id).join()} ${have.join()}`
  const settings = useMemo(() => searchableSettings({ sections, have, engineRows: (engine && engineRows) || [] }),
    [key, engine, engineRows])  // eslint-disable-line react-hooks/exhaustive-deps
  const results = useMemo(() => searchSettings(query, settings), [query, settings])
  const setQuery = (text) => { setQueryText(text); setAt(0) }
  return { query, setQuery, results, at: Math.min(at, Math.max(results.length - 1, 0)), setAt, load }
}

/** 고른 줄을 드러낸다 - 그 절의 본문이 올 때까지 기다렸다가 가운데로 밀고 잠깐 물들인다. 접힌 묶음 안의 줄이면 먼저 펼친다. 돌려주는 함수는 그만두기다 */
export function revealSetting(getRoot, row) {
  if (row.page) return () => {}
  const started = Date.now()
  let timer = null
  let settle = null
  let opened = false
  let lit = null
  const off = () => { lit?.removeAttribute('data-settings-found'); lit = null }
  const look = () => {
    const waited = Date.now() - started
    const found = settingsRow(getRoot(), row, { late: waited > LATE_MS })
    if (!found) {
      if (!opened) opened = openFold(getRoot(), row)
      if (waited < WAIT_MS) timer = setTimeout(look, 80)
      return
    }
    found.scrollIntoView({ block: 'center' })
    if (opened) settle = setTimeout(() => found.scrollIntoView({ block: 'center' }), FOLD_MS)
    found.setAttribute('data-settings-found', '')
    lit = found
    // 읽는 프로그램과 키보드가 그 줄에서 이어 간다 - 값을 바꾸는 칸이 아니라 줄에 선다(스위치에 서면 Space 한 번이 값을 바꾼다)
    if (!found.hasAttribute('tabindex')) found.setAttribute('tabindex', '-1')
    found.focus({ preventScroll: true })
    timer = setTimeout(off, GLOW_MS)
  }
  timer = setTimeout(look, 0)          // 결과가 걷히고 절이 다시 선 뒤에 찾는다
  return () => { clearTimeout(timer); clearTimeout(settle); off() }
}

/** 칸과 결과 - `children` 은 찾지 않을 때 서는 절 목록, `onPick(row)` 은 고른 설정, `icons` 는 절의 그림 */
export default function SettingsSearch({ search, onPick, icons, className = '', children }) {
  const { query, setQuery, results, at, setAt, load } = search
  const input = useRef(null)
  const list = useRef(null)
  const listId = useId()
  const searching = query.trim() !== ''
  const picked = searching ? results[at] : null
  useEscape(() => { setQuery(''); input.current?.focus() }, { enabled: searching, overlay: false })
  useEffect(() => {
    const onKey = (event) => {
      if (event.key.toLowerCase() !== 'f' || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.isComposing) return
      if (event.target instanceof Element && event.target.closest('[aria-modal="true"], [data-keybinding-capture]')) return
      event.preventDefault()
      event.stopPropagation()
      input.current?.focus()
      input.current?.select()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [])
  useEffect(() => { if (picked) list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' }) }, [picked])

  const pick = (row) => { setQuery(''); onPick(row) }
  const onKeyDown = (event) => {
    if (event.nativeEvent.isComposing || !results.length) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setAt((at + (event.key === 'ArrowDown' ? 1 : results.length - 1)) % results.length)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      pick(results[at])
    }
  }
  return (
    <>
      <div className={`settings-search ${className}`.trim()}>
        <SearchField inputRef={input} value={query} onChange={setQuery} label="Search settings" placeholder="Search settings" onFocus={load} onKeyDown={onKeyDown}
          role="combobox" aria-autocomplete="list" aria-expanded={searching && results.length > 0} aria-controls={picked ? listId : undefined}
          aria-activedescendant={picked ? `${listId}-${at}` : undefined} data-testid="settings-search" />
      </div>
      {!searching && children}
      {searching && results.length === 0 && <p role="status" className="px-2.5 py-2 text-sm text-dim" data-testid="settings-search-none">No settings found</p>}
      {picked && (
        <div ref={list} id={listId} role="listbox" aria-label="Settings found" className="flex flex-col gap-0.5" data-testid="settings-search-results">
          {results.map((row, index) => {
            const Icon = icons[row.section]
            return (
              <button key={row.key} id={`${listId}-${index}`} type="button" role="option" tabIndex={-1} aria-selected={index === at} className="nav-row settings-result"
                onClick={() => pick(row)} onPointerMove={() => { if (index !== at) setAt(index) }}>
                <Icon />
                <span className="flex min-w-0 flex-1 flex-col">
                  <span>{row.title}</span>
                  {!row.page && <span className="truncate text-xs text-dim">{row.place}</span>}
                </span>
              </button>
            )
          })}
        </div>
      )}
    </>
  )
}
