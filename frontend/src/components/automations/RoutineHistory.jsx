import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { openInChat } from '../../features/engine-chat/engineStatus.js'
import { errorText } from '../../lib/errorText.js'
import { routineOutcome, routineRunHistory } from '../../lib/routineRows.js'
import { whenOr } from '../../lib/routinesCopy.js'
import { durationText } from '../../lib/traceFormat.js'
import ActivityIndicator from '../ActivityIndicator.jsx'
import ErrorLine from '../ErrorLine.jsx'
import Modal, { ModalHeader } from '../Modal.jsx'
import StateWord from '../StateWord.jsx'

export default function RoutineHistory({ routineId, name, onOpenRun, onClose }) {
  const [state, setState] = useState({ runs: null, error: null })
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let live = true
    api.routineEvents(routineId)
      .then((data) => { if (live) setState({ runs: routineRunHistory(data?.events), error: null }) })
      .catch((e) => { if (live) setState({ runs: null, error: errorText(e, { doing: 'load the history' }) }) })
    return () => { live = false }
  }, [routineId, retry])
  const title = `${name} history`
  return <Modal onClose={onClose} label={title} size="lg" padded boxTestId="routine-history-dialog">
    <ModalHeader title={title} onClose={onClose} />
    {state.error ? <div className="space-y-2">
      <ErrorLine text={state.error.line} raw={state.error.detail} />
      <button type="button" className="btn-secondary btn-sm" onClick={() => {
        setState({ runs: null, error: null }); setRetry((value) => value + 1)
      }}>Retry</button>
    </div> : !state.runs ? <ActivityIndicator label="Loading history" live />
      : !state.runs.length ? <p className="text-sm text-dim">No runs yet</p>
        : <ol className="settings-group max-h-96 overflow-y-auto" data-testid="routine-history-lines">
          {state.runs.map((run) => {
            const outcome = routineOutcome({ last_result: { status: run.status } })
            return <li key={run.key} className="settings-row flex-wrap text-sm" data-testid="routine-history-line">
              <StateWord tone={outcome.tone} className="flex-1" title={run.why || undefined}>{run.why ? `${outcome.label} · ${run.why}` : outcome.label}</StateWord>
              <time className="text-dim text-xs tabular-nums" dateTime={run.start}>{whenOr(run.start, '—')}</time>
              <span className="text-dim text-xs tabular-nums">{durationText(run.duration)}</span>
              {run.id && onOpenRun && <button type="button" className="link-btn" onClick={() => { onClose(); onOpenRun(run.id) }}>Open run</button>}
              {run.threadId && <button type="button" className="link-btn" onClick={() => { onClose(); openInChat(run.threadId) }}>Open in Chat</button>}
            </li>
          })}
        </ol>}
  </Modal>
}
