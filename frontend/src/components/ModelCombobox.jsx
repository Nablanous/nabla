// 검색 가능한 모델 픽커(D115) — 프로바이더 목록이 수백 종(OpenRouter)이어도 타이핑으로 좁혀 고른다.
// 값은 자유 문자열이다: 목록에서 고르든 직접 치든 `onChange(text)` 하나로 들어간다 — 목록에 없는
// 이름(방금 나온 모델, 프록시가 못 받은 목록)도 그대로 쓸 수 있게 하려는 것이다.
// 상태는 열림·커서뿐이고 값(value)과 목록(options)은 호출자가 준다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { IconChevronDown } from './icons.jsx'
import { useEscape } from '../lib/useEscape.js'

const MAX_ROWS = 200

function matches(option, needle) {
  if (!needle) return true
  const hay = option.toLowerCase()
  return needle.split(/\s+/).filter(Boolean).every((tok) => hay.includes(tok))
}

export default function ModelCombobox({ value, options, onChange, placeholder = 'model name', disabled = false,
                                        loading = false, testId = 'model-combobox', showToggle = true, allowCustom = true,
                                        inputId = undefined, ariaLabel = undefined, mono = true }) {
  const [open, setOpen] = useState(false)
  const [cursor, setCursor] = useState(0)
  const rootRef = useRef(null)
  const listRef = useRef(null)
  const needle = (value || '').trim().toLowerCase()
  const filtered = useMemo(() => {
    const all = options || []
    // 정확히 그 값이 목록에 있으면(고른 직후) 전체를 보여 준다 — 한 줄만 남으면 다른 걸 고를 길이 없다
    const exact = all.includes(value)
    const rows = exact ? all : all.filter((o) => matches(o, needle))
    return { rows: rows.slice(0, MAX_ROWS), total: rows.length, all: all.length }
  }, [options, value, needle])

  useEffect(() => { setCursor(0) }, [needle, options])
  // 열린 목록의 Esc 는 목록만 닫는다 — 모달 스택 맨 위에 선다(Add agent 창 안에서 쓰인다: 창의 Esc 가 먼저 받으면
  // 목록 대신 창이 통째로 닫혔다, D118 감사 중 발견)
  useEscape(() => setOpen(false), { enabled: open })
  useEffect(() => {
    if (!open) return
    const onDown = (e) => { if (!rootRef.current?.contains(e.target)) setOpen(false) }
    document.addEventListener('mousedown', onDown, true)
    return () => document.removeEventListener('mousedown', onDown, true)
  }, [open])
  useEffect(() => {
    if (!open) return
    const el = listRef.current?.children?.[cursor]
    el?.scrollIntoView?.({ block: 'nearest' })
  }, [cursor, open])

  const pick = (m) => { onChange(m); setOpen(false) }
  const hasList = (options || []).length > 0

  return (
    <div ref={rootRef} className="relative flex-1 min-w-0">
      <div className="relative flex items-center gap-1">
        <input
          id={inputId} aria-label={ariaLabel}
          className={`input ${mono ? 'font-mono ' : ''}flex-1 min-w-0${!showToggle && hasList ? ' pr-7' : ''}`}
          value={value || ''} placeholder={placeholder} disabled={disabled}
          data-testid={testId} role={hasList ? 'combobox' : undefined} aria-expanded={hasList ? open : undefined}
          aria-autocomplete={hasList ? 'list' : undefined} autoComplete="off" spellCheck="false"
          onFocus={() => { if (hasList) setOpen(true) }}
          onClick={() => { if (hasList) setOpen(true) }}
          onChange={(e) => { onChange(e.target.value); if (hasList) setOpen(true) }}
          onKeyDown={(e) => {
            if (!open && (e.key === 'ArrowDown' || e.key === 'ArrowUp') && hasList) { e.preventDefault(); setOpen(true); return }
            if (!open) return
            if (e.key === 'ArrowDown') { e.preventDefault(); setCursor((c) => Math.min(c + 1, Math.max(filtered.rows.length - 1, 0))) }
            else if (e.key === 'ArrowUp') { e.preventDefault(); setCursor((c) => Math.max(c - 1, 0)) }
            else if (e.key === 'Enter') { e.preventDefault(); const m = filtered.rows[cursor]; if (m) pick(m); else setOpen(false) }
          }} />
        {showToggle ? (
          <button type="button" disabled={disabled || !hasList} onClick={() => setOpen((o) => !o)} tabIndex={-1}
            title={hasList ? `${filtered.all} models — search by typing` : 'Load models to get a list'}
            aria-label={hasList ? `Show ${filtered.all} models` : 'No model list loaded'}
            className="chip-button shrink-0 tabular-nums" data-testid={`${testId}-toggle`}>
            {loading ? '…' : hasList ? filtered.all : null}<IconChevronDown size={11} />
          </button>
        ) : hasList ? (
          <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-mut" aria-hidden="true">
            <IconChevronDown size={12} />
          </span>
        ) : null}
      </div>
      {open && hasList && !disabled && (
        <div className="menu absolute z-dropdown left-0 right-0 mt-1" data-testid={`${testId}-list`}>
          {showToggle ? (
            <>
              <div className="menu-label tabular-nums">
                {filtered.total === filtered.all ? `${filtered.all} models` : `${filtered.total} of ${filtered.all} match`}
                {filtered.total > MAX_ROWS ? ` · first ${MAX_ROWS} shown — keep typing` : ''}
                {filtered.total === 0 ? (allowCustom ? ' — the typed name is used as-is' : ' — no matching models') : ''}
              </div>
              <div className="menu-sep" />
            </>
          ) : filtered.total === 0 ? (
            <div className="menu-label">{allowCustom ? 'No matches — your model name will be used' : 'No matching models'}</div>
          ) : null}
          <div ref={listRef} role="listbox" className="max-h-56 overflow-y-auto">
            {filtered.rows.map((m, i) => (
              <button key={m} type="button" role="option" aria-selected={m === value} data-active={i === cursor || undefined}
                onMouseDown={(e) => { e.preventDefault(); pick(m) }} onMouseEnter={() => setCursor(i)}
                className={`menu-item ${mono ? 'font-mono ' : ''}text-xs ${m === value ? 'font-medium text-head' : ''}`}>
                <span className="min-w-0 truncate">{m}</span>
              </button>
            ))}
          </div>
          {!showToggle && filtered.total > MAX_ROWS && (
            <div className="menu-label">Type to narrow the list</div>
          )}
        </div>
      )}
    </div>
  )
}
