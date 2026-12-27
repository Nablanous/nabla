// 저장하지 않은 작업을 등록부(lib/dirtyState.js)에 적는 훅(D492). 편집기 · 폼 · 입력칸이 "지금 닫으면 잃는 것이 있나" 를 알려 주면, 웹에서는 새로고침 · 탭 닫기 전에
// 브라우저가 묻고 데스크톱 셸에서는 창 닫기 · 끝내기 · 새로고침 · 업데이트 설치 전에 Save / Discard / Cancel 로 묻는다. 컴포넌트가 사라지면 항목도 사라진다.
//
//   useDirtyGuard({ label: 'Studio · My team', dirty, save, discard })
//
// save · discard 는 늘 **최신 렌더의 함수**가 불린다(셸이 묻는 사이 상태가 바뀌어도 낡은 클로저로 저장하지 않는다). 함수가 있는지 없는지만 목록에 오른다 -
// 저장할 수 없는 때(예: 첨부 파일이 든 입력칸)는 save 를 넘기지 않는다. save 는 저장했으면 true, 못 했으면 false 를 돌려주거나 던진다.
//
// 범위(`DirtyScope`) - 화면 하나를 통째로 내리는 쪽(Studio 의 Close)이 "이 화면 안에 잃을 것이 있나" 를 물을 수 있게, 그 화면을 감싼 범위에도 같은 표시를 남긴다(D698).
// 범위가 없으면 등록부에만 적는다.
import { createContext, useContext, useEffect, useId, useRef } from 'react'
import { removeDirtyEntry, setDirtyEntry } from './dirtyState.js'

export const DirtyScope = createContext(null)

/** 범위 하나 - `dirty()` 는 그 안에서 지금 잃을 것이 있는 편집기가 있는가다. `parent` 를 주면 바깥 범위에도 함께 적는다 */
export function createDirtyScope(parent = null) {
  const marks = new Set()
  return {
    mark: (id, dirty) => { if (dirty) marks.add(id); else marks.delete(id); parent?.mark(id, dirty) },
    drop: (id) => { marks.delete(id); parent?.drop(id) },
    dirty: () => marks.size > 0,
  }
}

export function useDirtyGuard({ label, dirty, save, discard }) {
  const id = useId()
  const scope = useContext(DirtyScope)
  const latest = useRef({ save, discard })
  latest.current = { save, discard }
  const canSave = typeof save === 'function'
  const canDiscard = typeof discard === 'function'
  useEffect(() => {
    setDirtyEntry(id, {
      label,
      dirty: Boolean(dirty),
      save: canSave ? () => latest.current.save() : undefined,
      discard: canDiscard ? () => latest.current.discard() : undefined,
    })
    scope?.mark(id, Boolean(dirty))
  }, [id, label, dirty, canSave, canDiscard, scope])
  useEffect(() => () => { removeDirtyEntry(id); scope?.drop(id) }, [id, scope])
}
