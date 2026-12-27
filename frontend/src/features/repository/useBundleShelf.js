// Skills · Evals 의 목록에 서는 번들 폴더(D611) - 읽기 · 거르기 · 고름의 기억 · 놓기를 두 보기가 같이 쓴다. 폴더를 그리는 것은 RepositoryTree, 여는 것은 BundlePane 이다.
// 번들은 PC 주인의 것이다 - 그 길이 닫힌 세션(이 PC 에서 앱을 연 멤버)은 폴더 없이 파일만 본다.
import { useEffect, useMemo, useState } from 'react'
import { bundleFolders, filterFolders } from '../../lib/bundleFolders.js'
import { refreshBundles, useLiveBundles } from '../../lib/liveData.js'
import { readStored, writeStored } from '../../lib/storage.js'
import { studioError } from '../../lib/studioError.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import { useBundlePlacement } from './useBundlePlacement.js'

const remembered = (key) => {
  try {
    const value = JSON.parse(readStored(key) || 'null')
    return value && typeof value.id === 'string' && value.id ? { id: value.id, path: typeof value.path === 'string' ? value.path : null } : null
  } catch { return null }
}

/** `blank` - 밖에서 연 항목이 있어 기억한 번들을 열지 않는다 · `onPlaced(글)` - 놓기가 끝났다 */
export function useBundleShelf({ kind, active, query, tag, blank = false, onPlaced }) {
  const storeKey = `nabla.repository.bundle.${kind}`
  const open = useRouteOpen('GET', '/api/repository-bundles')
  const canCreate = useRouteOpen('POST', '/api/repository-bundles')
  const canWrite = useRouteOpen('PUT', '/api/repository-bundles/_')
  const library = useLiveBundles(active && open)
  const [picked, setPicked] = useState(() => (blank ? null : remembered(storeKey)))   // `{ id, path }` - path 는 폴더 안의 파일
  const folders = useMemo(() => (open ? bundleFolders(library.rows, kind) : []), [open, library.rows, kind])
  const shown = useMemo(() => filterFolders(folders, query, tag), [folders, query, tag])
  const { place, pending, notice, clearNotice } = useBundlePlacement(kind, folders)
  const pick = (value, { remember = true } = {}) => {
    setPicked(value)
    if (remember) writeStored(storeKey, value ? JSON.stringify(value) : null)
  }
  useEffect(() => { if (notice?.tone === 'ok') { onPlaced(notice.text); clearNotice() } }, [notice])  // eslint-disable-line react-hooks/exhaustive-deps
  // 고른 번들이 목록에서 사라졌으면(지움 · 다른 곳에서 지움) 고름을 푼다 - 목록을 다 읽은 뒤에만
  useEffect(() => {
    if (picked && open && library.rows !== null && !folders.some((folder) => folder.id === picked.id)) pick(null)
  }, [picked, open, library.rows, folders])  // eslint-disable-line react-hooks/exhaustive-deps
  return {
    folders, shown, picked, pick, place, pending,
    canCreate: open && canCreate, canPlace: open && canWrite,
    version: picked ? (library.rows || []).find((row) => row.id === picked.id)?.base_version ?? null : null,
    selected: picked && (picked.path ? { type: 'member', bundle: picked.id, path: picked.path } : { type: 'bundle', id: picked.id }),
    error: open && library.error && !library.rows ? studioError(library.error, { doing: 'load the bundles' }) : null,
    retry: () => refreshBundles(true).catch(() => {}),
    problem: notice?.tone === 'err' ? { line: notice.text, detail: notice.detail } : null, clearProblem: clearNotice,
  }
}
