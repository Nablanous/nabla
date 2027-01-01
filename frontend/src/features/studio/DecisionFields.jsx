import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import AgentLogo from '../../components/AgentLogo.jsx'
import { IconPlay, IconPlus, IconX } from '../../components/icons.jsx'
import { Button, ErrorState, IconButton } from '../../components/ui/index.js'
import SegTabs from '../../components/SegTabs.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import { useAccessStatus } from '../../lib/access/accessStatus.js'
import { decisionSettings, localDecisions, readDecisionApis } from '../../lib/decisionApis.js'
import { onApiKeysChanged } from '../../lib/liveData.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { Checked } from './EditorParts.jsx'
import { ANSWERS, answerWord, decisionBody, decisionProblems, example, optionsOf } from './decision.js'

export function useDecisionApis(enabled) {
  const { status } = useAccessStatus()
  const [read, setRead] = useState({})
  const [attempt, setAttempt] = useState(0)
  const retry = () => setAttempt((n) => n + 1)
  useEffect(() => {
    if (!enabled) return
    let current = true
    setRead({})
    const stop = onApiKeysChanged(retry)
    readDecisionApis().then(
      (data) => { if (current) setRead(data || { unavailable: true }) },
      () => { if (current) setRead({ failed: true }) },
    )
    return () => { current = false; stop() }
  }, [enabled, attempt])
  return { ...read, local: localDecisions(status), retry }
}

function SetupState({ setup }) {
  if (setup.failed) return <ErrorState title="Couldn't load Decision APIs" onRetry={setup.retry} />
  if (setup.unavailable || setup.providers?.length === 0) return <span className="text-sm text-mut">Unavailable on this server</span>
  return <SkeletonLines rows={1} />
}

export function DecisionAction({ setup, decision, busy, onRun, label }) {
  if (!setup.providers?.length) return <SetupState setup={setup} />
  if (!setup.local) return <span className="text-xs text-mut">Only on this computer</span>
  const to = setup.providers.find((p) => p.provider === decision.provider && p.model === decision.model)
  if (!to) return decision.provider ? <span className="text-xs text-mut">Provider unavailable</span> : null
  const budget = setup.budget
  const missing = !to.saved ? 'Add key' : !budget.limit_usd ? 'Set daily limit'
    : budget.spent_usd + budget.reserved_usd >= budget.limit_usd ? 'Daily limit reached' : ''
  if (missing) return <Button size="sm" onClick={decisionSettings}>{missing}</Button>
  return <Button size="sm" icon={IconPlay} busy={busy} onClick={onRun}>{label} (paid)</Button>
}

function Expected({ draft, index, value, change }) {
  const label = `Expected answer ${index + 1}`
  const options = optionsOf(draft)
  if (draft.type === 'score') return (
    <div className="flex items-center gap-1">
      {value !== null && <input className="input w-20" type="number" aria-label={label} min="0" max={Math.max(0, options.length - 1)} step="any"
        placeholder="Score" value={value ?? ''} onChange={(e) => change(e.target.value === '' ? undefined : Number(e.target.value))} />}
      <Button size="sm" aria-pressed={value === null} onClick={() => change(value === null ? undefined : null)}>Unsure</Button>
    </div>
  )
  const answers = [...(draft.type === 'predicate' ? [true, false] : options.filter(Boolean)), null]
  return (
    <select className="input w-28" aria-label={label} value={answers.indexOf(value)} onChange={(e) => change(answers[e.target.value])}>
      <option value="-1">Answer</option>
      {answers.map((answer, i) => <option key={i} value={i}>{answerWord(answer)}</option>)}
    </select>
  )
}

export default function DecisionFields({ draft, onChange, setup, selected, tried, running, setRunning }) {
  const [tested, setTested] = useState(null)
  const [checked, setChecked] = useState(false)
  const report = tested?.draft === draft ? tested : null
  const problems = tried || checked ? decisionProblems(draft) : {}
  const update = (patch) => onChange({ ...draft, ...patch })
  const change = (index, patch) => update({ examples: draft.examples.map((row, i) => i === index ? { ...row, ...patch } : row) })
  const run = async () => {
    setChecked(true)
    if (running || Object.keys(decisionProblems(draft)).length) return
    setRunning(true)
    setTested(null)
    try {
      const result = await api.studioTools.try({ operation: 'decision', decision: decisionBody(draft), arguments: {}, runExamples: true })
      setTested({ draft, result })
    } catch (error) {
      setTested({ draft, failed: true })
      if (['key_required', 'decision_limit_required', 'decision_daily_limit_reached'].includes(error.body?.detail?.code || error.code)) setup.retry()
    } finally { setRunning(false) }
  }
  if (!setup.providers?.length) return <BoardRow title="Decision APIs" text><SetupState setup={setup} /></BoardRow>
  return (
    <>
      <BoardRow title="Question" text>
        <Checked problem={problems.question}>
          <textarea aria-label="Question" rows={2} maxLength={4096} className="input w-full field-sizing-content min-h-12 max-h-48 resize-none" placeholder="Is this a bug report?"
            value={draft.question} onChange={(e) => update({ question: e.target.value })} />
        </Checked>
      </BoardRow>
      <BoardRow title="Answer" text>
        <SegTabs size="sm" label="Answer" options={ANSWERS} value={draft.type} onChange={(type) => {
          if (type !== draft.type) update({ type, examples: draft.examples.map(({ input }) => ({ input, expect: undefined })) })
        }} />
      </BoardRow>
      {draft.type !== 'predicate' && (
        <BoardRow title={draft.type === 'score' ? 'Levels from 0' : 'Options'} text>
          <Checked problem={problems.options}>
            <textarea className="input w-full" rows={3} aria-label="Options" placeholder="One per line" value={draft.options}
              onChange={(e) => update({ options: e.target.value })} />
          </Checked>
        </BoardRow>
      )}
      <BoardRow title="Below" text>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <Checked problem={problems.percent}>
            <input className="input w-20" type="number" min="0" max="100" step="any" aria-label="Confidence threshold in percent"
              value={draft.percent} onChange={(e) => update({ percent: e.target.value })} />
          </Checked>
          <span>% sure</span><span className="text-mut">→ Ask me</span>
        </div>
      </BoardRow>
      <BoardRow title="Sends to" text>
        <div className="flex items-center gap-2">
          {selected && <AgentLogo provider={selected.provider} size={18} />}
          <div className="min-w-0 flex-1">
            <Checked problem={(!selected && draft.provider) ? 'Choose an available provider' : problems.provider}>
              <select className="input w-full" aria-label="Sends to" value={selected?.provider || ''} onChange={(e) => {
                const provider = e.target.value
                update({ provider, model: setup.providers.find((p) => p.provider === provider)?.model || '' })
              }}>
                <option value="">Choose a provider</option>
                {setup.providers.map((p) => <option key={p.provider} value={p.provider}>{p.destination} · {p.model}</option>)}
              </select>
            </Checked>
          </div>
        </div>
      </BoardRow>
      <BoardRow title="Examples" text>
        <div className="flex flex-col gap-2">
          {draft.examples.map(({ input, expect }, index) => {
            const result = report?.result?.results[index]
            return (
              <div key={index} className="flex flex-wrap items-center gap-1.5" data-testid="decision-example">
                <textarea className="input min-w-32 flex-1 field-sizing-content max-h-48 resize-none max-sm:basis-full" rows={1} maxLength={8192} aria-label={`Example ${index + 1}`} placeholder="Input"
                  value={input} onChange={(e) => change(index, { input: e.target.value })} />
                <Expected draft={draft} index={index} value={expect} change={(value) => change(index, { expect: value })} />
                <IconButton icon={IconX} label={`Remove example ${index + 1}`} disabled={draft.examples.length === 1}
                  onClick={() => update({ examples: draft.examples.filter((_, i) => i !== index) })} />
                {result && <span className={`wrap-anywhere text-xs ${result.matched ? 'text-ok' : 'text-err'}`}>
                  {result.matched ? 'Match' : `Got ${answerWord(result.output.value)}`}
                </span>}
              </div>
            )
          })}
          {problems.examples && <p className="text-xs text-err" role="alert">{problems.examples}</p>}
          <div className="flex flex-wrap items-center justify-between gap-1">
            <Button size="sm" icon={IconPlus} disabled={draft.examples.length >= 20} onClick={() => update({ examples: [...draft.examples, example()] })}>Add example</Button>
            {report?.result && <span role="status" className={`text-xs ${report.result.matched === report.result.total ? 'text-ok' : 'text-mut'}`}>
              {report.result.matched} of {report.result.total} match
            </span>}
            <DecisionAction setup={setup} decision={draft} busy={running} label="Run examples" onRun={run} />
          </div>
          {report?.failed && <ErrorState title="Couldn't run examples" />}
        </div>
      </BoardRow>
    </>
  )
}
