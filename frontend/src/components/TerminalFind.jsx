// 터미널 출력 안 찾기 막대(ux12-traycer-extras) — `TerminalPane` 머리 줄 아래 한 줄. xterm 의 버퍼(스크롤백 포함)를 읽어(`lib/termFind.js` — addon 없이 코어로) 일치를
// 찾고 현재 일치 하나를 `term.select` 로 고르고 `term.scrollToLine` 으로 보인다. `Enter` 다음 · `Shift+Enter` 이전(순환) · `Esc` 닫기(포커스는 터미널로).
// 열쇠는 단추와 `Ctrl+Shift+F` 뿐이다 — `Ctrl F` 는 readline · vim 의 키라 TUI 에게 둔다(TerminalView 의 `onFindKey`).
import { useEffect, useRef, useState } from 'react'
import { IconX } from './icons.jsx'
import IconButton from './IconButton.jsx'
import { findInLines, readBufferLines } from '../lib/termFind.js'
import { countLabel, stepIndex } from '../lib/chatFind.js'
import { useEscape } from '../lib/useEscape.js'

const DEBOUNCE_MS = 150   // 스크롤백 5,000줄을 입력마다 읽지 않게

const Chevron = ({ up, size = 12 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={up ? 'M6 15l6-6 6 6' : 'M6 9l6 6 6-6'} />
  </svg>
)
const ChevronUp = (p) => <Chevron up {...p} />
const ChevronDown = (p) => <Chevron {...p} />

// props: term(xterm Terminal) · onClose
export default function TerminalFind({ term, onClose }) {
  const [query, setQuery] = useState('')
  const [matchCase, setMatchCase] = useState(false)
  const [matches, setMatches] = useState([])
  const [current, setCurrent] = useState(-1)
  const [selected, setSelected] = useState('')   // 지금 고른 글 — 스펙이 선택이 맞는 자리에 갔는지 읽는다(`data-selected`)
  const inputRef = useRef(null)

  useEscape(onClose)   // 창의 Esc(터미널 밖일 때 창 닫기)보다 먼저 이 막대를 닫는다
  useEffect(() => { inputRef.current?.focus() }, [])

  // 버퍼를 읽어 일치를 구한다 — 입력이 멎은 뒤에
  useEffect(() => {
    if (!term) return undefined
    const timer = setTimeout(() => {
      const found = query ? findInLines(readBufferLines(term.buffer.active), query, { matchCase, cols: term.cols }) : []
      setMatches(found)
      setCurrent(found.length ? 0 : -1)
    }, DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [term, query, matchCase])

  // 현재 일치를 고르고 보인다
  useEffect(() => {
    if (!term) return
    if (current < 0 || !matches[current]) { try { term.clearSelection() } catch { /* 이미 정리됨 */ } setSelected(''); return }
    const m = matches[current]
    try {
      term.select(m.col, m.row, m.len)
      term.scrollToLine(Math.max(0, m.row - Math.floor(term.rows / 2)))
      setSelected(term.getSelection())
    } catch { /* 터미널이 사라지는 중 */ }
  }, [term, matches, current])

  const close = () => {
    try { term && term.clearSelection() } catch { /* 이미 정리됨 */ }
    onClose()
    try { term && term.focus() } catch { /* 이미 정리됨 */ }
  }
  const step = (dir) => setCurrent((c) => stepIndex(c, matches.length, dir))

  return (
    <div data-testid="terminal-find" data-selected={selected} role="search" aria-label="Find in terminal" className="px-4 py-1.5 bg-panel flex items-center gap-1.5">
      <input ref={inputRef} data-testid="terminal-find-input" value={query} onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); step(e.shiftKey ? -1 : 1) } }}
        placeholder="Find in terminal" aria-label="Find in terminal" className="input w-56 py-1 text-xs" />
      <span data-testid="terminal-find-count" role="status" aria-live="polite" className="min-w-[3.5rem] text-center text-xs tabular-nums text-mut">
        {countLabel(current, matches.length, query)}
      </span>
      <IconButton label="Previous match" title="Previous match (Shift+Enter)" data-testid="terminal-find-prev" onClick={() => step(-1)} icon={ChevronUp} size={12}
        className="p-1 rounded text-dim hover:text-ink" />
      <IconButton label="Next match" title="Next match (Enter)" data-testid="terminal-find-next" onClick={() => step(1)} icon={ChevronDown} size={12}
        className="p-1 rounded text-dim hover:text-ink" />
      <button type="button" aria-pressed={matchCase} aria-label="Match case" title="Match case" data-testid="terminal-find-case" onClick={() => setMatchCase((v) => !v)}
        className={`px-1.5 py-0.5 rounded text-xs font-medium ${matchCase ? 'bg-hover text-ink' : 'text-dim hover:text-ink'}`}>Aa</button>
      <IconButton label="Close find" title="Close (Esc)" data-testid="terminal-find-close" onClick={close} icon={IconX} size={12} className="p-1 rounded text-dim hover:text-ink" />
    </div>
  )
}
