// 번들 하나의 오른쪽 칸(D611 · D769) - Bundles 보기의 상세이고, Skills · Evals 의 목록에서 폴더를 고르면 같은 칸이 선다(폴더 안의 파일을 고르면 그 구성원을 펼친 채).
// 목록의 판(`version`)이 바뀌면(놓기 · 옮기기 뒤) 상세도 다시 읽는다. 고치는 동안에는 읽지 않는다 - 편집기는 열 때의 판을 저장까지 쥔다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { DetailPending } from '../../components/DetailFrame.jsx'
import { refreshBundles } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import BundleDetail from './BundleDetail.jsx'
import BundleEditor from './BundleEditor.jsx'

/** `onEditing()` - 고치기 시작했다(부르는 쪽이 지금의 고름을 못 박는다) */
export default function BundlePane({ id, member = null, version = null, active = true, roster = [], resetNonce = 0, onEditing = null, onDeleted = null, onBack = null }) {
  const [read, setRead] = useState(null)          // { id, row } 또는 { id, error }
  const [retry, setRetry] = useState(0)
  const [editing, setEditing] = useState(false)
  useEffect(() => { setEditing(false) }, [id, member, resetNonce])
  useEffect(() => {
    if (!active || editing) return undefined
    let stale = false
    api.repositoryBundle(id)
      .then((row) => { if (!stale) setRead({ id, row }) })
      .catch((err) => { if (!stale) setRead({ id, error: studioError(err, { doing: 'open the bundle' }) }) })
    return () => { stale = true }
  }, [active, id, version, retry, editing])
  const reload = () => { setRetry((n) => n + 1); return refreshBundles(true).catch(() => {}) }
  const current = read?.id === id ? read : null
  if (!current?.row) return <DetailPending label="Loading bundle" error={current?.error} onRetry={reload} onBack={onBack} />
  if (editing) return <BundleEditor initial={current.row} onSaved={() => { setEditing(false); reload() }} onCancel={() => setEditing(false)} onBack={onBack} />
  return (
    <BundleDetail key={`${id}:${member || ''}`} row={current.row} roster={roster} openMember={member} onEdit={() => { onEditing?.(); setEditing(true) }} onChanged={reload}
      onDeleted={() => { onDeleted?.(id); refreshBundles(true).catch(() => {}) }} onBack={onBack} />
  )
}
