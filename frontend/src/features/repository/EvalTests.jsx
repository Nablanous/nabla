// 이 평가로 치른 시험들(D806) - 접힌 줄은 누가 몇이나 맞혔는가, 펼치면 견준 설정들과 틀린 답, 나은 설정으로 바꾸는 단추다. 시작은 대화가 한다(EvalDetail 의 Test in Chat).
// 시험을 돌리는 엔진이 없는 판에서는 목록의 길이 404 라 이 묶음도 서지 않는다.
import { useCallback, useContext, useEffect, useState } from 'react'
import { api } from '../../api.js'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button } from '../../components/ui/index.js'
import { appliedLine, applyLabel, missedAnswers, testLines, testNote, testWords } from '../../lib/evalTests.js'
import { refreshRegistry, useLiveRegistry } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { onPageShown, pollWhileVisible } from '../../lib/visiblePoll.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { refreshEngineAgents } from '../engine-chat/engineStatus.js'
import EvalFold from './EvalFold.jsx'
import { RepositoryNavigation } from './navigation.js'

const EVERY = 4000                                  // 도는 시험을 다시 읽는 간격(ms)

/** 그 평가로 치른 시험들 `{ runs, reload }`. 모르거나 시험을 돌리지 못하는 판이면 `runs` 가 null 이다 */
export function useEvalTests(id, enabled) {
  const [read, setRead] = useState({ id: null, runs: null })
  const running = read.runs?.some((run) => run.running) ?? false
  const reload = useCallback(() => api.evalRuns(id).then(({ runs }) => setRead({ id, runs })).catch(() => {}), [id])
  useEffect(() => {
    if (!enabled) return undefined
    if (running) return pollWhileVisible(reload, EVERY)
    reload()
    return onPageShown(reload)
  }, [enabled, reload, running])
  return { runs: enabled && read.id === id ? read.runs : null, reload }
}

function Missed({ test }) {
  const missed = missedAnswers(test)
  if (!missed.length) return null
  return (
    <details data-testid="eval-missed">
      <summary className="w-fit cursor-pointer select-none text-xs text-mut hover:text-ink">Missed answers</summary>
      <ul className="mt-1.5 flex flex-col gap-2 text-xs text-mut">
        {missed.map(({ id, task, lines }) => (
          <li key={id} className="flex flex-col gap-1 break-words">
            <span className="text-ink">{task}</span>
            {lines.map(({ key, setup, word, notes }) => (
              <div key={key} className="pl-3">
                <div className="flex items-baseline gap-2">{setup}<span className="text-dim">{word}</span></div>
                {notes.map((note) => <div key={note} className="whitespace-pre-wrap text-dim">{note}</div>)}
              </div>
            ))}
          </li>
        ))}
      </ul>
    </details>
  )
}

function Result({ run, onChanged }) {
  const { id, run_id: runId, running } = run
  const { models } = useLiveRegistry()
  const navigate = useContext(RepositoryNavigation)
  const [test, setTest] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => api.evalRun(id).then((row) => { setTest(row.test); setError(null) })
    .catch((err) => setError(studioError(err, { doing: 'load this result' }))), [id])
  useEffect(() => {
    if (running) return pollWhileVisible(load, EVERY)
    load()
    return undefined
  }, [load, running])
  const apply = async () => {
    setBusy(true)
    try {
      await api.applyEvalRun(id)
      await Promise.allSettled([load(), refreshRegistry(true), refreshEngineAgents()])
      onChanged()
    } catch (err) { setError(studioError(err, { doing: 'set the agent up' })) }
    finally { setBusy(false) }
  }
  if (!test) return error ? <StudioError error={error} onRetry={load} /> : <SkeletonLines rows={2} label="Loading the result" />
  const label = applyLabel(test), applied = appliedLine(test, models)
  return (
    <>
      <ul className="flex flex-col gap-1">
        {testLines(test, models).map(({ key, title, runsOn, share, best }) => (
          <li key={key} className="flex items-baseline gap-4 text-xs text-dim">
            <span className="min-w-0 flex-1"><span className="text-sm text-ink">{title}</span> {runsOn}</span>
            {best && <span className="shrink-0 text-mut">Recommended</span>}
            <span className="shrink-0 tabular-nums">{share}</span>
          </li>
        ))}
      </ul>
      {testWords(test).map((text) => <p key={text} className="text-xs text-mut">{text}</p>)}
      <Missed test={test} />
      <StudioError error={error} />
      {applied && <p role="status" className="text-sm text-ink">{applied}</p>}
      <div className="eval-actions">
        {label && !applied && <Button size="sm" variant="primary" busy={busy} onClick={apply}>{label}</Button>}
        {applied && navigate && <Button size="sm" onClick={() => navigate({ kind: 'agent', agentId: test.used.agent })}>Open agent</Button>}
        {navigate && <Button size="sm" onClick={() => navigate({ kind: 'run', runId })}>Open run</Button>}
      </div>
    </>
  )
}

function Test({ run, onChanged }) {
  const [open, setOpen] = useState(false)
  return (
    <EvalFold title={run.agent.name} note={testNote(run)} data-test={run.id} onToggle={(event) => { if (event.target === event.currentTarget) setOpen(event.currentTarget.open) }}>
      {open && <Result run={run} onChanged={onChanged} />}
    </EvalFold>
  )
}

export default function EvalTests({ runs, onChanged }) {
  if (!runs?.length) return null
  return (
    <BoardRow title="Results" data-lines testId="eval-results">
      {runs.map((run) => <Test key={run.id} run={run} onChanged={onChanged} />)}
    </BoardRow>
  )
}
