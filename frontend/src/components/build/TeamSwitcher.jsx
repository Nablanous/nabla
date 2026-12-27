// 팀 고르기 - 지금 팀의 이름 단추와 고르기 팝오버(찾기 · 팀 목록 · New team). 옛 `select` 와 그 안의 가짜 칸(`All teams…` · `+ New team…`)을 대신한다
// (ui-overhaul B4). 홈으로 나가는 길은 `Done` 하나다.
//   · currentId · currentName - 캔버스에 열린 팀. 서버 목록에 없는 팀(아직 저장하지 않은 새 팀, 숨은 그룹의 팀)은 목록 맨 위에 한 줄 더 서고,
//     저장한 적이 없으면(unsaved) 이름 뒤에 `Unsaved` 가 붙는다. 단추의 글은 팀이 열려 있으면 `Teams` 다 — 이름은 캔버스 머리가 말하고(D552) 단추의
//     툴팁에 온전히 남는다. 열린 팀이 없으면 `Choose a team`.
//   · teams - 목록에 보일 팀(숨은 그룹은 부른 쪽이 이미 걸렀다 - Team 홈과 같은 규칙 isHiddenGroup).
//   · onPick(id) - 다른 팀을 골랐다. 지금 팀을 다시 고르면 부르지 않고 닫기만 한다(옛 select 는 같은 값을 골라도 change 가 없었다).
//   · onNew() - New team.
// 키보드: 열면 찾기 칸(있을 때) 아니면 지금 팀에 포커스, ↑ ↓ Home End 로 오가고 Enter 로 고르며 Esc 로 닫는다(포커스는 단추로 돌아온다). 옵션에서 글자를 치면
// 찾기 칸으로 간다. 찾기 칸은 팀이 SEARCH_ABOVE 개를 넘을 때만 선다.
import { useEffect, useState } from 'react'
import { IconChevronDown, IconCheck, IconPlus } from '../icons.jsx'
import { displayName } from '../../lib/format.js'
import { usePopover } from './ToolbarMenus.jsx'

export const SEARCH_ABOVE = 8

export function TeamSwitcher({ currentId = null, currentName = '', unsaved = false, teams = [], onPick, onNew }) {
  const { open, setOpen, close, triggerRef, panelRef } = usePopover(null)
  const [query, setQuery] = useState('')
  useEffect(() => { if (!open) setQuery('') }, [open])

  const rows = teams.map((s) => ({ id: s.meta.id, name: displayName(s.meta.name) || s.meta.id }))
  const withCurrent = currentId && !rows.some((r) => r.id === currentId)
    ? [{ id: currentId, name: displayName(currentName) || currentId, unsaved }, ...rows] : rows
  const needle = query.trim().toLowerCase()
  const shown = needle ? withCurrent.filter((r) => r.name.toLowerCase().includes(needle)) : withCurrent
  const searchable = withCurrent.length > SEARCH_ABOVE

  // 열 때의 첫 포커스 - 찾기 칸, 없으면 지금 팀, 그것도 없으면 첫 항목
  useEffect(() => {
    if (!open) return
    const panel = panelRef.current
    const target = panel?.querySelector('input') || panel?.querySelector('[role="option"][aria-selected="true"]')
      || panel?.querySelector('[role="option"]') || panel?.querySelector('[data-testid="team-switcher-new"]')
    target?.focus()
  }, [open])  // eslint-disable-line react-hooks/exhaustive-deps

  const choose = (id) => { close(); if (id !== currentId) onPick(id) }
  // 화살표가 오가는 자리 - 찾기 칸 · 항목들 · New team 이 위에서 아래로 한 줄이다(끝에서 돌지 않는다)
  const stops = () => [...(panelRef.current?.querySelectorAll('input, [role="option"], [data-testid="team-switcher-new"]') || [])]
  const onPanelKey = (e) => {
    if (e.key === 'Tab') { close(false); return }
    const list = stops()
    const at = list.indexOf(document.activeElement)
    const to = { ArrowDown: Math.min(list.length - 1, at + 1), ArrowUp: Math.max(0, at - 1) }[e.key]
    if (to != null && list.length) { e.preventDefault(); list[to].focus(); return }
    const options = list.filter((x) => x.getAttribute('role') === 'option')
    const onOption = options.includes(document.activeElement)
    if (onOption && e.key === 'Home') { e.preventDefault(); options[0].focus(); return }
    if (onOption && e.key === 'End') { e.preventDefault(); options[options.length - 1].focus(); return }
    if (onOption && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); choose(document.activeElement.getAttribute('data-team-id')); return }
    // 목록에서 글자를 치면 찾기 칸으로 - 같은 키 입력이 그 칸에 들어간다
    if (onOption && searchable && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) panelRef.current?.querySelector('input')?.focus()
  }
  const onSearchKey = (e) => {
    if (e.key === 'Enter' && shown[0]) { e.preventDefault(); choose(shown[0].id) }
  }
  const name = displayName(currentName)
  const label = currentId ? 'Teams' : 'Choose a team'

  return (
    <div className="relative min-w-0">
      <button ref={triggerRef} type="button" onClick={() => setOpen(!open)}
        onKeyDown={(e) => { if (e.key === 'ArrowDown' && !open) { e.preventDefault(); setOpen(true) } }}
        className="btn-ghost min-w-0 max-w-[16rem]" data-testid="team-switcher" data-team-id={currentId || ''}
        aria-haspopup="listbox" aria-expanded={open} title={name ? `Switch team — ${name}` : 'Switch team'}>
        <span className="truncate">{label}</span>
        <IconChevronDown size={14} className="shrink-0 text-dim" />
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-sticky" onClick={() => setOpen(false)} />
          <div ref={panelRef} onKeyDown={onPanelKey} className="menu absolute left-0 top-full mt-1 z-dropdown w-72 max-w-[90vw]">
            {searchable && (
              <input value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={onSearchKey}
                aria-label="Search teams" placeholder="Search teams" className="input mb-1.5" />
            )}
            <ul role="listbox" aria-label="Teams" className="max-h-72 overflow-y-auto">
              {shown.map((r) => (
                <li key={r.id} role="option" tabIndex={-1} aria-selected={r.id === currentId} data-team-id={r.id}
                  onClick={() => choose(r.id)}
                  className="menu-item">
                  {r.id === currentId ? <IconCheck size={14} className="shrink-0 text-ink" /> : <span className="w-3.5 shrink-0" />}
                  <span className="min-w-0 flex-1 truncate" title={r.name}>{r.name}</span>
                  {r.unsaved && <span className="shrink-0 text-xs text-dim">Unsaved</span>}
                </li>
              ))}
              {!shown.length && <li className="px-2 py-1.5 text-xs text-dim">No teams match</li>}
            </ul>
            <div role="separator" className="menu-sep" />
            <button type="button" data-testid="team-switcher-new" onClick={() => { close(); onNew() }} className="menu-item">
              <IconPlus size={14} className="shrink-0 text-dim" /> New team
            </button>
          </div>
        </>
      )}
    </div>
  )
}
