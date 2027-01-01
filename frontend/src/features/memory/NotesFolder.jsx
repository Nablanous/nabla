// Settings › Memory 의 노트 폴더 한 줄(D773) - 폴더를 고르면 사람이 직접 쓰는 대화의 에이전트가 기억을 찾을 때 그 안의 노트도 찾아 연다. Nabla 는 읽기만 한다.
// 폴더는 기억 설정의 칸 하나다(`PUT /api/settings/memory` 의 `notes_folder`). 설정을 못 읽는 서버(옛 판 · 계정 세션)에는 줄이 서지 않는다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import FolderPicker from '../../components/FolderPicker.jsx'
import { errorText } from '../../lib/errorText.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'

const POLL_MS = 2_000
const MEMORY_SETTINGS_KEY = 'settings:memory-settings'

function fact({ name, state, count }) {
  if (state === 'missing') return `Can't find ${name}`
  if (state === 'indexing') return `Reading ${name}…`
  return `${count ? count.toLocaleString('en-US') : 'No'} ${count === 1 ? 'note' : 'notes'} in ${name}`
}

export default function NotesFolder({ active = true, onReady = null }) {
  const [doc, setDoc] = useState(() => (lastSeen.has(MEMORY_SETTINGS_KEY) ? lastSeen.peek(MEMORY_SETTINGS_KEY) : null))
  const [picking, setPicking] = useState(false)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')
  const [unread, setUnread] = useState(false)      // 서버에 닿지 못했다 - 다시 묻는다
  const saves = useRef(0)                          // 저장하기 전이나 저장하는 동안 물은 답은 옛 설정이라 버린다
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady

  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setDoc(null)
  }), [])

  const load = useCallback((force = false) => {
    const asked = saves.current
    return lastSeen.read(MEMORY_SETTINGS_KEY, () => api.memorySettings(), { scopes: ['local'], force }).then((d) => {
      if (asked !== saves.current) return
      setDoc(d && typeof d === 'object' ? d : null)
      setUnread(false)
    }).catch((e) => setUnread(!(e?.status < 500))).finally(() => onReadyRef.current?.())
  }, [])
  useEffect(() => { if (active) void load(false) }, [active, load])
  const again = active && (unread || doc?.notes?.state === 'indexing')
  useEffect(() => {
    if (!again) return undefined
    const t = setInterval(() => { void load(true) }, POLL_MS)
    return () => clearInterval(t)
  }, [again, load])

  const save = async (folder) => {
    setPicking(false)
    setSaving(true)
    setErr('')
    saves.current += 1
    try {
      const saved = await api.saveMemorySettings({ notes_folder: folder })
      saves.current += 1
      if (saved && typeof saved === 'object') lastSeen.set(MEMORY_SETTINGS_KEY, saved, { scopes: ['local'] })
      setDoc(saved)
    } catch (e) {
      setErr(errorText(e, { doing: 'use that folder' }).line)
    } finally {
      setSaving(false)
    }
  }

  if (!doc || !('notes_folder' in doc)) return null
  const notes = doc.notes
  return (
    <>
      <div className="settings-row" data-testid="notes-folder">
        <span className="settings-row-text">
          <span className="settings-row-title">Your notes</span>
          {notes && <span className="settings-row-desc" title={doc.notes_folder} data-testid="notes-folder-fact">{fact(notes)}</span>}
          {err && <span role="alert" className="text-xs text-err" data-testid="notes-folder-error">{err}</span>}
        </span>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <button type="button" className="btn-secondary btn-sm" disabled={saving} data-testid="notes-folder-choose" onClick={() => setPicking(true)}>
            {notes ? 'Change' : 'Choose folder'}
          </button>
          {notes && <button type="button" className="btn-secondary btn-sm" disabled={saving} data-testid="notes-folder-remove" onClick={() => save(null)}>Remove</button>}
        </div>
      </div>
      {picking && (
        <FolderPicker value={doc.notes_folder || ''} title="Choose your notes folder" hint="Agents in your own chats can find and read these notes."
          requireGit={false} allowScratch={false} onSelect={save} onClose={() => setPicking(false)} />
      )}
    </>
  )
}
