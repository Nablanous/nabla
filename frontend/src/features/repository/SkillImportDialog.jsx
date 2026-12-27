// 스킬 가져오기(D157 · D769) — 파일(.md 여럿) 또는 폴더를 골라 먼저 미리 보고(`dry_run`) 확인한 뒤 쓴다. 원본은 브라우저가 읽어 글로만 보낸다 —
// 서버는 원본 경로를 모르고 저장소에 사본을 쓴다(그 뒤로는 사본이 정본이다). md 가 아닌 파일은 이름만 보낸다(딸린 파일 목록용 —
// 옮기지 않는다). 키처럼 보이는 줄 · 절대 경로가 든 편은 확인 칸을 지나야 쓴다. 있는 이름은 덮지 않는다.
import { useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconFolder, IconUpload } from '../../components/icons.jsx'
import { Button, Modal, ModalActions, ModalHeader } from '../../components/ui/index.js'
import { reasonText } from '../../lib/skills.js'
import { studioError } from '../../lib/studioError.js'

// 새 편은 낱말 없이 선다 - 그것이 가져올 것이다
const STATUS = { new: '', imported: 'Imported', exists: 'Already in the library', duplicate: 'Same name twice', invalid: "Can't import" }
const WARNING = { secret: 'looks like a key', absolute_path: 'has a full path' }
const files = (n) => `${n} ${n === 1 ? 'file' : 'files'}`

async function readPicked(fileList) {
  return Promise.all(fileList.map(async (f) => ({
    path: f.webkitRelativePath || f.name,
    content: /\.md$/i.test(f.name) ? await f.text() : null,
  })))
}

/** 이 편을 가져오면 무엇이 달라지는가 - 줄 아래의 흐린 글들 */
function notesOf(item) {
  return [
    (item.status === 'invalid' || (item.draft && item.reasons.length > 0)) && reasonText(item.reasons[0]),
    item.converted && 'Rewritten into the skill format',
    item.warnings.length > 0 && `Check before importing — ${item.warnings.map((warning) => `line ${warning.line} ${WARNING[warning.kind] || warning.kind}`).join(', ')}`,
    item.supporting.length > 0 && `${files(item.supporting.length)} beside it not copied`,
  ].filter(Boolean)
}

export default function SkillImportDialog({ onClose, onImported }) {
  const fileRef = useRef(null)
  const folderRef = useRef(null)
  const [picked, setPicked] = useState(null)
  const [preview, setPreview] = useState(null)
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [done, setDone] = useState(null)

  const pick = async (e) => {
    const list = [...(e.target.files || [])]
    e.target.value = ''
    if (!list.length) return
    setErr(''); setBusy(true); setPreview(null); setConfirm(false); setDone(null)
    try {
      const read = await readPicked(list)
      setPicked(read)
      setPreview(await api.importSkills(read, { dryRun: true }))
    } catch (x) { setErr(studioError(x, { doing: 'read the skills' })); setPicked(null) }
    finally { setBusy(false) }
  }

  const run = async () => {
    setErr(''); setBusy(true)
    try {
      const out = await api.importSkills(picked, { confirm })
      setPreview(out); setDone(out.imported)
      if (out.imported.length) onImported(out.imported)
    } catch (x) { setErr(studioError(x, { doing: 'import the skills' })) }
    finally { setBusy(false) }
  }

  const items = preview?.items || []
  const fresh = items.filter((i) => i.status === 'new').length
  const choose = (
    <>
      <Button icon={IconUpload} onClick={() => fileRef.current?.click()} disabled={busy}>Choose files</Button>
      <Button icon={IconFolder} onClick={() => folderRef.current?.click()} disabled={busy}>Choose a folder</Button>
    </>
  )
  return (
    <Modal onClose={onClose} label="Import skills" align="top" boxTestId="skill-import" size="md" className="max-w-[94vw] max-h-[80vh] flex flex-col">
      <ModalHeader flush title="Import skills" onClose={onClose} />
      <input ref={fileRef} type="file" accept=".md,text/markdown" multiple hidden onChange={pick} data-testid="skill-import-files" />
      <input ref={folderRef} type="file" webkitdirectory="" directory="" hidden onChange={pick} data-testid="skill-import-folder" />
      <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4">
        <StudioError error={err} className="mb-3" />
        {!items.length && (
          <div className="flex flex-col items-center gap-4 py-8 text-center">
            <IconFolder size={28} strokeWidth={1.5} className="text-dim" />
            {busy ? <ActivityIndicator label="Reading the files" className="text-sm text-dim" live />
              : <p className="text-base font-medium text-ink">{preview ? 'No skill files there' : 'Bring in Markdown skill files'}</p>}
            <div className="flex flex-wrap justify-center gap-1">{choose}</div>
          </div>
        )}
        {items.length > 0 && (
          <ul className="-mx-2 flex flex-col" data-testid="skill-import-items">
            {items.map((item) => {
              const word = STATUS[item.status] ?? item.status
              const off = !['new', 'imported'].includes(item.status)
              return (
                <li key={item.source} className="flex gap-3 rounded-lg px-2 py-2" data-testid="skill-import-item" data-name={item.name} data-status={item.status}>
                  <ToolIcon name="skill" className={`mt-0.5 text-mut${off ? ' opacity-40' : ''}`} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline gap-3">
                      <span className={`min-w-0 flex-1 truncate text-sm ${off ? 'text-mut' : 'text-ink'}`} title={item.source}>{item.title || item.name}</span>
                      {(word || item.draft) && <span className={`shrink-0 text-xs ${item.status === 'invalid' ? 'text-err' : item.status === 'imported' ? 'text-ok' : 'text-dim'}`}>{[word, item.status !== 'invalid' && item.draft && 'Draft'].filter(Boolean).join(' · ')}</span>}
                    </div>
                    {notesOf(item).map((note) => <p key={note} className="text-xs text-dim">{note}</p>)}
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        {preview?.ignored > 0 && <p className="mt-2 text-xs text-dim">{files(preview.ignored)} skipped - not a skill</p>}
        {done && <p className="mt-3 text-sm text-mut" role="status">{done.length ? `Imported ${done.length} ${done.length === 1 ? 'skill' : 'skills'}` : 'Nothing new to import'}</p>}
      </div>
      {items.length > 0 && (
        <ModalActions className="mt-0! flex-wrap border-t border-line px-5 py-3">
          {done ? <Button size="lg" variant="primary" onClick={onClose}>Done</Button> : (
            <>
              {preview.needs_confirm ? (
                <label className="flex min-w-0 flex-1 basis-full items-center gap-2 text-sm text-mut">
                  <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
                  I checked the flagged lines
                </label>
              ) : <span className="flex-1" />}
              <Button size="lg" onClick={onClose}>Cancel</Button>
              <Button size="lg" variant="primary" onClick={run} busy={busy} disabled={!fresh || (preview.needs_confirm && !confirm)}>Import {fresh}</Button>
            </>
          )}
        </ModalActions>
      )}
    </Modal>
  )
}
