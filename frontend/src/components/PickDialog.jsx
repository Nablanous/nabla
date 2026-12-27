// 하나 고르기 창(D701 · D769) - 붙일 도구 · 스킬 · 평가 · 번들 · 에이전트를 고르는 창이 모두 이 모양이다: 위에 찾기, 아래에 얼굴이나 아이콘이 든 줄.
// 이미 붙은 줄은 체크가 서고, 고를 수 없는 줄은 흐린 채 까닭으로 남는다. 무엇이 붙었고 왜 막혔는지는 부르는 쪽이 안다.
import { useState } from 'react'
import ActivityIndicator from './ActivityIndicator.jsx'
import EmptyState from './EmptyState.jsx'
import Modal, { ModalHeader } from './Modal.jsx'
import StudioError from './studio/StudioError.jsx'
import SearchField from './SearchField.jsx'
import { IconCheck } from './icons.jsx'

/** 줄 하나 - `face` 는 얼굴이나 아이콘, `about` 은 아래의 흐린 한 줄이다. 막힌 줄은 `block` 이 그 자리에 선다 */
export function PickRow({ face, name, about = '', held = false, block = '', disabled = false, onClick, testId, title }) {
  const note = block || about
  return (
    <button type="button" className="pick-row" aria-label={name} disabled={disabled || held || !!block} aria-pressed={held || undefined} data-blocked={(block && !held) || undefined}
      onClick={onClick} title={title || note || undefined} data-testid={testId}>
      <span className="pick-face">{face}</span>
      <span className="min-w-0 flex-1">
        <span className="pick-name">{name}</span>
        {note && <span className="block truncate text-xs text-dim">{note}</span>}
      </span>
      {held && <IconCheck size={16} className="shrink-0 text-ink" />}
    </button>
  )
}

/**
 * `rows` - `{ key, face, name, about?, held?, block?, text, testId }`(아직 읽지 못했으면 null) · `noun` - `['skill', 'skills']` · `trail` - 제목 옆의 글(`2/3`) ·
 * `searchFrom` - 이만큼 있어야 찾기가 선다 · `emptyIcon` · `emptyTitle` · `emptyAction` - 고를 것이 하나도 없을 때
 */
export default function PickDialog({ title, noun, rows, error = null, onRetry = null, trail = '', searchFrom = 1, emptyIcon, emptyTitle, emptyAction = null, footer = null, onPick, onClose, testId }) {
  const [query, setQuery] = useState('')
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = (rows || []).filter((row) => words.every((word) => row.text.toLowerCase().includes(word)))
  const search = rows === null || rows.length >= searchFrom
  return (
    <Modal onClose={onClose} label={title} align="top" portal boxTestId={testId} size="md" className="max-w-[94vw] max-h-[76vh] flex flex-col">
      <div className="px-5 pt-4 pb-3">
        <ModalHeader title={title} onClose={onClose} className={search ? '' : 'mb-0!'}>
          {trail && <span className="shrink-0 text-xs text-dim tabular-nums">{trail}</span>}
        </ModalHeader>
        {search && (
          <SearchField autoFocus label={`Search ${noun[1]}`} placeholder={`Search ${noun[1]}`} value={query} onChange={setQuery} />
        )}
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto p-2">
        {rows === null && !error && <div className="flex justify-center py-10"><ActivityIndicator label={`Loading ${noun[1]}`} className="text-sm text-dim" live /></div>}
        <StudioError error={error} onRetry={onRetry} className="px-3 py-3" />
        {rows?.length === 0 && !error && <EmptyState icon={emptyIcon} title={emptyTitle} action={emptyAction} />}
        {rows?.length > 0 && !shown.length && <p className="px-3 py-6 text-center text-sm text-dim">No {noun[0]} matches “{query}”</p>}
        {shown.map((row) => <PickRow key={row.key} face={row.face} name={row.name} about={row.about} held={row.held} block={row.block} title={row.title} testId={row.testId} onClick={() => onPick(row)} />)}
      </div>
      {footer}
    </Modal>
  )
}
