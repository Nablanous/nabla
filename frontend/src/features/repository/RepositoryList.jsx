// Studio › Skills 의 사이드바 목록 칸(D769) - Skills · Evals · Bundles 가 같이 쓴다. 찾기와 꼬리표는 위에 붙박이고 목록만 구른다.
// 보기의 상태는 저마다의 화면에 있으므로 목록은 사이드바의 자리(`target` - Repository.jsx)로 옮겨 그린다. 자리가 아직 없거나 다른 보기의 차례면 그리지 않는다.
import { createPortal } from 'react-dom'
import SearchField from '../../components/SearchField.jsx'

/** `search` - `{ value, onChange, label, tags, tag, onTag, tagLabel }`(없으면 찾기 칸이 없다) */
export default function RepositoryList({ target, testId, search = null, children }) {
  if (!target) return null
  return createPortal(
    <div className="contents" data-testid={testId}>
      {search && (
        <div className="split-nav-search flex gap-1.5">
          <SearchField className="flex-1" label={search.label} value={search.value} onChange={search.onChange} />
          {search.tags.length > 0 && (
            <select className="input w-20 shrink-0" aria-label={search.tagLabel} title={search.tag || undefined} value={search.tag} onChange={(event) => search.onTag(event.target.value)}>
              <option value="">Tag</option>
              {search.tags.map((tag) => <option key={tag}>{tag}</option>)}
            </select>
          )}
        </div>
      )}
      <div className="split-nav-body">{children}</div>
    </div>,
    target,
  )
}

/** 찾기에 맞는 줄이 없을 때 */
export function NoMatches({ onClear }) {
  return (
    <div className="flex flex-col items-center gap-1 px-2.5 py-6 text-center text-sm text-dim">
      No matches
      <button type="button" className="btn-secondary btn-sm" onClick={onClear}>Clear</button>
    </div>
  )
}
