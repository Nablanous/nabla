// Studio › Apps › Custom MCP 의 편집기(D769) - 이름, 닿는 길(명령이나 주소), 환경 변수. 등록 파일은 저장소에 남으므로 비밀 값은 거기 적지 않는다: 자물쇠를 건 변수는 이름만 등록하고
// 값은 저장한 뒤 이 PC 의 키링에 넣는다(`api.saveSecureKey` - Providers 의 MCP 토큰과 같은 칸). 비밀 칸은 비제어라 값이 화면 상태에 오르지 않는다.
import { useRef, useState } from 'react'
import { api } from '../../api.js'
import DetailFrame from '../../components/DetailFrame.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import Switch from '../../components/Switch.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconPlus, IconX } from '../../components/icons.jsx'
import { Button, IconButton } from '../../components/ui/index.js'
import MaskedInput from '../marketplace/MaskedInput.jsx'
import { keyProblem } from '../agent-hub/connect/connectModel.js'
import { refreshMcpServers } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { Checked, HeadFields, SaveRow } from './EditorParts.jsx'
import { serverFace } from './serverFace.jsx'
import { createServer } from './servers.js'
import { commandLine, serverBody, serverProblems, splitCommand } from './library.js'

const WAYS = [{ value: 'stdio', label: 'Command' }, { value: 'http', label: 'Web address' }]
const SECRET_NAME = /KEY|TOKEN|SECRET|PASSW/
let rowSeq = 0
const variable = (name = '', value = '', secret = false, saved = false) => ({ id: ++rowSeq, name, value, secret, saved })

const draftOf = (server) => ({
  name: server?.name || '', notes: server?.notes || '', transport: server?.transport === 'http' ? 'http' : 'stdio',
  command: server ? commandLine(server) : '', cwd: server?.cwd || '', url: server?.url || '',
  variables: [
    ...Object.entries(server?.env || {}).map(([name, value]) => variable(name, value)),
    ...(server?.secret_env || []).map((name) => variable(name, '', true, (server.secrets || []).some((row) => row.env === name && row.configured))),
  ],
})

/** 변수 줄 - 이름, 값, 비밀 여부. 이름이 열쇠처럼 보이면 비밀이 저절로 켜진다 */
function Variables({ rows, problems, onChange, secretInput }) {
  const patch = (id, next) => onChange(rows.map((row) => (row.id === id ? { ...row, ...next } : row)))
  const rename = (row, text) => {
    const name = text.toUpperCase().replace(/[^A-Z0-9_]/g, '_')
    patch(row.id, { name, ...(row.name === '' || !SECRET_NAME.test(row.name) ? (SECRET_NAME.test(name) ? { secret: true, value: '' } : {}) : {}) })
  }
  return (
    <div className="flex flex-col gap-2" data-testid="server-variables">
      {rows.map((row, index) => (
        <div key={row.id}>
          <div className="server-variable">
            <input className="input font-mono" placeholder="NAME" aria-label={`Variable ${index + 1} name`} autoComplete="off" spellCheck={false}
              aria-invalid={!!problems?.[row.id] || undefined} value={row.name} onChange={(event) => rename(row, event.target.value)} />
            {row.secret
              ? <MaskedInput inputRef={secretInput(row.id)} label={`Variable ${index + 1} value`} placeholder={row.saved ? 'Saved' : 'Paste the key'} />
              : <input className="input" placeholder="Value" aria-label={`Variable ${index + 1} value`} autoComplete="off" spellCheck={false} value={row.value} onChange={(event) => patch(row.id, { value: event.target.value })} />}
            <Switch label="Secret" checked={row.secret} onChange={(secret) => patch(row.id, { secret, value: '' })} className="shrink-0 gap-2!" />
            <IconButton label={`Remove variable ${index + 1}`} icon={IconX} onClick={() => onChange(rows.filter((other) => other.id !== row.id))} />
          </div>
          {problems?.[row.id] && <p role="alert" className="mt-1 text-xs text-err">{problems[row.id]}</p>}
        </div>
      ))}
      <div><Button icon={IconPlus} size="sm" className="-ml-1.5" onClick={() => onChange([...rows, variable()])}>Add variable</Button></div>
    </div>
  )
}

/** `server` - 고칠 서버(없으면 새 서버) · `taken` - 이미 쓰인 id */
export default function ServerEditor({ server = null, taken = [], onSaved, onCancel, onBack }) {
  const [draft, setDraft] = useState(() => draftOf(server))
  const first = useRef(draft).current
  const [typed, setTyped] = useState(false)           // 비밀 칸은 비제어라 값 대신 "무언가 쳤다" 만 안다
  const [tried, setTried] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const secrets = useRef(new Map())
  const set = (patch) => setDraft((now) => ({ ...now, ...patch }))
  useDirtyGuard({ label: `Studio · ${draft.name.trim() || 'New server'}`, dirty: typed || JSON.stringify(draft) !== JSON.stringify(first) })

  const secretInput = (id) => (element) => { if (element) { secrets.current.set(id, element); element.oninput = () => setTyped(true) } else secrets.current.delete(id) }
  const problems = tried ? serverProblems(draft) : {}
  const { name: _named, ...face } = serverFace(server?.id || draft.name, draft.name)
  const save = async () => {
    setTried(true)
    if (Object.keys(serverProblems(draft)).length) return
    const named = draft.variables.filter((row) => row.name.trim())
    const values = named.filter((row) => row.secret).map((row) => [row.name, secrets.current.get(row.id)?.value.trim() || '']).filter(([, value]) => value)
    const short = values.map(([name, value]) => [name, keyProblem(value, { mcp: true })]).find(([, why]) => why)
    if (short) { setError({ line: `${short[0]}: ${short[1]}`, detail: '' }); return }
    const [command, args] = splitCommand(draft.command)
    const body = serverBody({
      ...server, name: draft.name.trim(), notes: draft.notes.trim(), transport: draft.transport, command, args, cwd: draft.cwd.trim() || null, url: draft.url.trim(),
      env: Object.fromEntries(named.filter((row) => !row.secret).map((row) => [row.name, row.value])), secret_env: named.filter((row) => row.secret).map((row) => row.name),
    })
    setBusy(true); setError('')
    let id = server?.id
    try {
      if (server) await api.saveMcpServer(body)
      else id = (await createServer(body, taken)).id
    } catch (err) { setError(studioError(err, { doing: 'save the server' })); setBusy(false); return }
    // 값의 칸은 서버가 그 이름을 등록한 뒤에 생긴다 - 값이 들어가지 않았으면 상세의 Keys 가 빠진 이름을 말한다
    const kept = await Promise.allSettled(values.map(([name, value]) => api.saveSecureKey(name, value)))
    await refreshMcpServers(true).catch(() => {})
    onSaved({ id, name: draft.name.trim(), keyMissed: kept.some((result) => result.status === 'rejected') })
  }
  return (
    <DetailFrame testId="server-editor" outerTitle={draft.name || 'New server'} onBack={onBack} backLabel="Back to the list"
      {...face}
      fields={<HeadFields nameLabel="Server name" name={draft.name} about={draft.notes} problems={problems} aboutMax={200} autoFocus={!server}
        aboutPlaceholder="What is it for? (optional)" onName={(name) => set({ name })} onAbout={(notes) => set({ notes })} />}>
      <div className="settings-group">
        <BoardRow title="Connection" text>
          <SegTabs label="How to reach the server" value={draft.transport} onChange={(transport) => set({ transport })} options={WAYS} testId="server-way" />
          {draft.transport === 'http' ? (
            <Checked problem={problems.url}>
              <input className="input font-mono" aria-label="Web address" placeholder="https://" spellCheck={false} value={draft.url} onChange={(event) => set({ url: event.target.value })} />
            </Checked>
          ) : (
            <>
              <Checked problem={problems.command}>
                <input className="input font-mono" aria-label="Command" placeholder="node server.js" spellCheck={false} value={draft.command} onChange={(event) => set({ command: event.target.value })} />
              </Checked>
              <input className="input font-mono" aria-label="Folder" placeholder="Folder to start in (optional)" spellCheck={false} value={draft.cwd} onChange={(event) => set({ cwd: event.target.value })} />
            </>
          )}
        </BoardRow>
        <BoardRow title="Variables" text>
          <Variables rows={draft.variables} problems={problems.variables} onChange={(variables) => set({ variables })} secretInput={secretInput} />
        </BoardRow>
      </div>
      <StudioError error={error} surface="card" />
      <SaveRow busy={busy} onCancel={onCancel} onSave={save} testId="server-save" />
    </DetailFrame>
  )
}
