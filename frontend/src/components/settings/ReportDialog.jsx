import { useMemo, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { reportCards, statusWord } from '../../features/chat/reportCards.js'
import { useAccessStatus } from '../../lib/access/accessStatus.js'
import Skeleton from '../Skeleton.jsx'
import Switch from '../Switch.jsx'
import { Button, ErrorState, Modal, ModalActions, ModalHeader } from '../ui/index.js'

const areas = {
  other: 'Other', chat: 'Chat', agents: 'Agents', teams: 'Teams', routines: 'Routines', workspace: 'Workspace',
  inbox: 'Inbox', studio: 'Studio', apps: 'Apps', browser: 'Browser', computer_use: 'Computer use', computers: 'Computers',
  memory: 'Memory', labs: 'Labs', settings: 'Settings', install: 'Installation', update: 'Updates',
}

function Draft({ created, onClose }) {
  const [text, setText] = useState('')
  const [area, setArea] = useState('other')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const happened = text.trim()
  async function create() {
    if (!happened || busy) return
    setBusy(true)
    setError('')
    try {
      const title = Array.from(happened.split('\n')[0]).slice(0, 120).join('')
      const result = await api.createReport({ kind: 'bug', severity: 'slows', area, title, happened, expected: '' })
      created(result.id)
    } catch (cause) {
      setError(cause.body?.detail === 'off' ? 'Problem reports are off' : "Couldn't create report")
      setBusy(false)
    }
  }
  return (
    <div className="space-y-4">
      <label className="block text-sm">
        What happened?
        <textarea className="input mt-1 block min-h-24 w-full resize-y" rows={4} maxLength={600} value={text}
          onChange={(event) => setText(event.target.value)} />
      </label>
      <label className="flex items-center justify-between gap-3 text-sm">
        Where?
        <select className="input w-44" value={area} onChange={(event) => setArea(event.target.value)}>
          {Object.entries(areas).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      {error && <ErrorState title={error} />}
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" size="lg" disabled={!happened} busy={busy} onClick={create}>Review</Button>
      </ModalActions>
    </div>
  )
}

function Review({ id }) {
  const { status: access } = useAccessStatus()
  const source = useMemo(() => reportCards.follow(id, null, access), [id, access])
  const view = useSyncExternalStore(source.subscribe, source.current)
  if (view === undefined) return <Skeleton className="h-32 w-full rounded-lg" />
  if (!view || view.status === 'failed') return <ErrorState title="Couldn't load report" onRetry={source.retry} />
  if (view.status === 'local') return <p>Send from the original computer</p>
  if (view.status !== 'waiting') return (
    <div role="status" className="flex items-center justify-between gap-3 text-sm">
      <bdi className="min-w-0 truncate">{view.title}</bdi>
      <span className="shrink-0 text-mut">{statusWord(view)}</span>
    </div>
  )
  const disabled = !!view.busy
  return (
    <div className="space-y-3 text-sm wrap-anywhere">
      <div className="space-y-2 rounded-lg bg-line2/40 p-3 whitespace-pre-wrap">
        <bdi className="block font-medium">{view.title}</bdi>
        {view.happened !== view.title && <bdi className="block">{view.happened}</bdi>}
        {view.expected && <bdi className="block">{view.expected}</bdi>}
        {view.steps.length > 0 && <ol className="list-decimal pl-5">
          {view.steps.map((step, i) => <li key={i}><bdi>{step}</bdi></li>)}
        </ol>}
        {view.workaround && <bdi className="block">{view.workaround}</bdi>}
        <bdi className="block text-xs text-mut">{view.system}</bdi>
        <details>
          <summary className="cursor-pointer text-xs">Details</summary>
          <pre className="mt-2 max-h-[22lh] overflow-auto text-xs whitespace-pre-wrap wrap-anywhere [unicode-bidi:plaintext]" tabIndex={0}>{view.outgoing}</pre>
        </details>
      </div>
      {view.writable && view.account && (
        <div className="flex items-center gap-2">
          From
          <bdi className="ml-auto min-w-0">{view.account}</bdi>
          <Switch aria-label="From" disabled={disabled} checked={view.withAccount} onChange={() => source.act(view, 'account')} />
        </div>
      )}
      {view.writable && view.available && <Switch label="Include recent messages" disabled={disabled}
        checked={view.excerpt !== null} onChange={() => source.act(view, 'excerpt')} />}
      {view.excerpt !== null && <bdi className="block max-h-48 overflow-auto rounded-lg bg-line2/40 p-3 whitespace-pre-wrap" tabIndex={0}>{view.excerpt}</bdi>}
      {view.error && <ErrorState title={view.error} />}
      {view.writable ? (
        <ModalActions>
          <Button disabled={disabled} onClick={() => source.act(view, 'dismiss')}>Don't send</Button>
          <Button variant="primary" size="lg" disabled={disabled} busy={view.busy === 'send'} onClick={(event) => {
            if (event.detail < 2) void source.act(view, 'send')
          }}>Send</Button>
        </ModalActions>
      ) : <p className="text-xs text-mut">Send from the original computer</p>}
    </div>
  )
}

export default function ReportDialog({ id, onClose }) {
  const [report, setReport] = useState(id)
  const title = report ? 'Report this to Nabla?' : 'Report a problem'
  return (
    <Modal label={title} size="md" padded portal inertBackground className="max-h-[90vh] overflow-auto" onClose={onClose}>
      <ModalHeader title={title} onClose={onClose} />
      {report ? <Review id={report} /> : <Draft onClose={onClose} created={setReport} />}
    </Modal>
  )
}
