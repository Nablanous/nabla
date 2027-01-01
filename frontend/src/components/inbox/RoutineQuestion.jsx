import { useCallback, useEffect, useState } from 'react'
import { api } from '../../api.js'
import { refreshAgentRoutines, refreshRoutineDecisions } from '../../lib/liveData.js'
import { SkeletonLines } from '../Skeleton.jsx'
import { Button, ErrorState } from '../ui/index.js'
import SenderFace from './SenderFace.jsx'

function Question({ item, onClose }) {
  const [input, setInput] = useState(null)
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    api.routineDecisions(item.id, controller.signal).then(doc => {
      if (controller.signal.aborted) return
      if (typeof doc.input === 'string' && doc.question) setInput(doc)
      else setError('Request unavailable')
    }, e => {
      if (controller.signal.aborted) return
      if (e.status === 409) onClose(item)
      else setError('Couldn’t load request')
    })
    return () => controller.abort()
  }, [item.id, item.name, retry, onClose])

  async function answer(run) {
    if (busy !== null || !input) return
    setBusy(run)
    setError('')
    try {
      await api.answerRoutineDecision(item.routine, item.id, run)
      onClose()
    } catch (e) {
      if (e.status === 409) onClose(item)
      else { setError('Couldn’t save answer'); setBusy(null) }
    }
  }

  return <article className="card space-y-3 p-4 text-sm wrap-anywhere" data-testid="routine-question">
    <div className="flex items-center gap-2">
      <SenderFace assignee={item.owner} size={20} />
      <h3 className="min-w-0 flex-1 font-medium text-head">{item.name}</h3>
      <span className="text-xs text-mut">Unsure</span>
    </div>
    {error && <ErrorState title={error} onRetry={!input ? () => { setError(''); setRetry(retry + 1) } : undefined} />}
    {!input && !error && <SkeletonLines rows={2} />}
    {input && <>
      <p className="text-xs text-mut">{item.tool}{item.equals && ' · Run on ' + item.equals}</p>
      <p className="whitespace-pre-wrap text-head">{input.question}</p>
      <blockquote dir="auto" className="max-h-[45vh] overflow-y-auto whitespace-pre-wrap border-l-2 border-line pl-3 text-ink" tabIndex={0}>{input.input}</blockquote>
      <div className="flex flex-wrap justify-end gap-2">
        <Button disabled={busy !== null} busy={busy === false} onClick={() => answer(false)}>Skip</Button>
        <Button variant="primary" disabled={busy !== null} busy={busy === true} onClick={() => answer(true)}>Run</Button>
      </div>
    </>}
  </article>
}

export default function RoutineQuestion({ item, error }) {
  const [closed, setClosed] = useState(null)
  const close = useCallback(stale => {
    setClosed(stale || null)
    refreshRoutineDecisions()
    refreshAgentRoutines(true)
  }, [])
  return <>
    {error && <ErrorState title="Couldn’t load routine questions" onRetry={refreshRoutineDecisions} />}
    {closed && <ErrorState title={closed.name + ' · No longer waiting'} action={{ label: 'Close', onClick: () => setClosed(null) }} />}
    {item && item.id !== closed?.id && <Question key={item.id} item={item} onClose={close} />}
  </>
}
