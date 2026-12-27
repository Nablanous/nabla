// Studio 의 도서관 보기의 틀(D769) - 왼쪽은 아이콘이 든 목록, 오른쪽은 고른 항목의 상세나 편집기다. Tools 와 MCP 가 같이 쓴다(Skills 는 번들 폴더가 있어 제 목록을 그린다 - features/repository).
// 넓은 창에서는 첫 항목이 열려 있고 좁은 창에서는 한 칸씩 보인다. 아무것도 없으면 목록 칸 없이 시작 화면(`empty`)만 선다.
import { useContext, useEffect, useRef, useState } from 'react'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import ListRow, { moveListFocus } from '../../components/layout/ListRow.jsx'
import SearchField from '../../components/SearchField.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import SplitNavHeader from '../../components/layout/SplitNavHeader.jsx'
import SplitView from '../../components/layout/SplitView.jsx'
import { IconPlus } from '../../components/icons.jsx'
import { readStored, writeStored } from '../../lib/storage.js'
import { DirtyScope } from '../../lib/useDirtyGuard.js'

// 이보다 적으면 찾기 칸이 서지 않는다 - 한눈에 보이는 목록이다
const SEARCH_FROM = 8

/**
 * 고른 항목과 칸. `rows` - 목록(아직 읽지 못했으면 null) · `request` - 밖에서 열어 달라는 `{ id, nonce }` · `leave()` - 떠나도 되는가(편집 중이면 묻는다).
 * 고른 것이 없거나 사라졌으면 첫 항목이 고른 것이고, 한번 열린 항목은 앞에 새 항목이 서도 그대로다. 저장하지 않은 글이 있으면 그 항목이 다른 곳에서 지워져도 붙잡는다 - 남의 편집기로 바뀌며 글이 사라지지 않는다
 */
export function useLibraryPick({ storeKey, rows, request, onRequestConsumed, leave }) {
  const scope = useContext(DirtyScope)
  const [picked, setPicked] = useState(() => readStored(storeKey))
  const last = useRef(null)
  const [pane, setPane] = useState('list')
  const pick = (id) => { setPicked(id); writeStored(storeKey, id); setPane('detail') }
  const choose = async (id) => { if (await leave()) pick(id) }
  const chooseRef = useRef(choose)
  chooseRef.current = choose
  useEffect(() => {
    if (!request) return
    if (request.id) chooseRef.current(request.id)
    onRequestConsumed?.(request)
  }, [request])  // eslint-disable-line react-hooks/exhaustive-deps
  const held = last.current?.id === picked && scope?.dirty() ? last.current : null
  const current = rows?.find((row) => row.id === picked) || held || rows?.[0] || null
  last.current = current
  useEffect(() => { if (current) setPicked(current.id) }, [current?.id])  // eslint-disable-line react-hooks/exhaustive-deps
  return { current, choose, pick, pane, setPane }
}

/** `rows` 의 줄 - `{ id, name, meta, face, text, off }`. `face` 는 얼굴이 있는 것(에이전트 · 팀 · 앱)의 얼굴이고 없으면 `icon` 이 선다 · `text` 는 찾기가 읽는 글, `off` 면 줄이 흐리다 */
export default function LibraryView({ title, icon, make, onNew = null, rows, error, onRetry, loadingLabel, current, onChoose, pane, empty, testId, children }) {
  const [query, setQuery] = useState('')
  if (rows === null) {
    return (
      <div className="flex h-full items-center justify-center" data-testid={testId}>
        {error ? <StudioError error={error} onRetry={onRetry} page /> : <ActivityIndicator label={loadingLabel} className="text-sm text-dim" live />}
      </div>
    )
  }
  if (!rows.length) return <div className="h-full" data-testid={testId}>{empty}</div>
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = rows.filter((row) => words.every((word) => row.text.includes(word)))
  const nav = (
    <>
      <SplitNavHeader title={title} actions={onNew ? [{ id: 'new', label: make, icon: IconPlus, onClick: onNew, testId: `${testId}-new` }] : []} />
      {rows.length >= SEARCH_FROM && (
        <div className="split-nav-search"><SearchField label={`Search ${title.toLowerCase()}`} value={query} onChange={setQuery} /></div>
      )}
      <div className="split-nav-body" onKeyDown={moveListFocus} data-testid={`${testId}-list`}>
        {shown.map((row) => (
          <ListRow key={row.id} title={row.name} meta={row.meta} current={row.id === current} onClick={() => onChoose(row.id)} testId={`${testId}-row`} data-id={row.id}
            face={row.face || <ToolIcon name={icon} className={row.off ? 'opacity-40' : ''} />} />
        ))}
        {!shown.length && <p className="px-2.5 py-6 text-center text-sm text-dim">No matches</p>}
      </div>
    </>
  )
  return <SplitView underHead nav={nav} navLabel={title} pane={pane} testId={testId}>{children}</SplitView>
}
