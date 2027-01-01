import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { useAccessStatus } from '../../lib/access/accessStatus.js'
import { decisionSettings, localDecisions } from '../../lib/decisionApis.js'
import { useRoutineDecisions } from '../../lib/liveData.js'
import { bodyFields, canDecide, decisionResult } from '../../lib/routineDecision.js'
import { SkeletonLines } from '../Skeleton.jsx'
import StateWord from '../StateWord.jsx'
import { Button, ErrorState } from '../ui/index.js'

export function useCanReviewDecision() {
  const { status } = useAccessStatus()
  const { missing } = useRoutineDecisions(false)
  return localDecisions(status) && !missing
}

function Fact({ label, children }) {
  return <div className="settings-row items-start">
    <dt className="settings-row-title w-24 shrink-0">{label}</dt>
    <dd className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm text-ink">{children}</dd>
  </div>
}

export function DecisionFacts({ definition, review = false }) {
  const canReview = useCanReviewDecision()
  const { condition, condition_display: tool } = definition
  if (!condition) return null
  const result = !review && decisionResult(definition, canReview)
  return <>
    <Fact label="Decision">{tool?.name || condition.tool}</Fact>
    <Fact label={condition.path ? 'Body field' : 'Text'}>{condition.path || condition.text}</Fact>
    <Fact label="Sends to">{tool?.destination || 'Unavailable'}</Fact>
    <Fact label="Run on">{condition.equals ?? 'Yes'}</Fact>
    {result && <Fact label="Answer">
      <StateWord tone={result.tone}>{result.label}</StateWord>
      {result.settings && <Button size="sm" onClick={decisionSettings}>API keys</Button>}
    </Fact>}
    {result?.onHost && <Fact label="Review">On the computer where this routine runs</Fact>}
  </>
}

async function latestFields(definition) {
  if (definition?.trigger?.kind !== 'webhook') return []
  const { requests } = await api.routineWebhook(definition.id)
  const latest = requests?.find(row => row.kept)
  return latest ? bodyFields(await api.routineWebhookRequest(definition.id, latest.id)) : []
}

function BodyField({ definition, path, change }) {
  const [paths, setPaths] = useState(null)
  const [custom, setCustom] = useState(false)
  useEffect(() => {
    let current = true
    latestFields(definition).then(rows => { if (current) setPaths(rows) }, () => { if (current) setPaths([]) })
    return () => { current = false }
  }, [definition])
  if (!paths) return <SkeletonLines rows={1} />
  return <label className="block min-w-0 text-sm text-ink">
    Body field
    {!custom && paths.length && (!path || paths.includes(path)) ? (
      <select className="input mt-1 block w-full" required value={path} onChange={event => {
        if (event.target.value === 'other') { setCustom(true); change('') }
        else change(event.target.value)
      }}>
        <option value="">Choose a field</option>
        {paths.map(name => <option key={name} value={name}>{name === 'body' ? 'Entire body' : name}</option>)}
        <option value="other">Other field</option>
      </select>
    ) : <input className="input mt-1 block w-full" value={path} required placeholder="body.issue.title"
      onChange={event => change(event.target.value)} />}
  </label>
}

function Answer({ condition, change }) {
  const [result, setResult] = useState(null)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let current = true
    api.studioTools.get(condition.tool).then(tool => {
      if (current) setResult(tool.version === condition.version ? tool.decision?.options || [] : [])
    }, () => { if (current) setResult([]) })
    return () => { current = false }
  }, [condition.tool, condition.version, retry])
  if (!result) return <SkeletonLines rows={1} />
  if (!result.length) return <ErrorState title="Answers unavailable" onRetry={() => { setResult(null); setRetry(retry + 1) }} />
  return <label className="block min-w-0 text-sm text-ink">Run on
    <select className="input mt-1 block w-full" required value={condition.equals} onChange={e => change(e.target.value)}>
      <option value="">Choose an answer</option>
      {result.map(answer => <option key={answer}>{answer}</option>)}
    </select>
  </label>
}

export default function RoutineDecision({ definition, condition, onChange, webhook, problem }) {
  const canReview = useCanReviewDecision()
  const [open, setOpen] = useState(Boolean(condition))
  const [tools, setTools] = useState(null)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (!open || !webhook) return
    let current = true
    api.studioTools.list().then(({ tools }) => {
      if (current) setTools((tools || []).filter(canDecide))
    }, () => { if (current) setTools(false) })
    return () => { current = false }
  }, [open, webhook, retry])
  const remove = () => { onChange(null); setOpen(false) }
  if (!webhook && !condition) return null
  if (!open) return <Button type="button" size="sm" onClick={() => setOpen(true)}>Add decision</Button>
  const selected = tools && tools.find(t => t.id === condition?.tool && t.version === condition.version)
  const fixed = condition && (!webhook || condition.text != null || (tools && !selected))
  return <div className="space-y-3" data-testid="routine-condition">
    <div className="flex items-center justify-between gap-2">
      <span className="text-sm font-medium text-head">Decision</span>
      <Button type="button" size="sm" onClick={remove}>{condition ? 'Remove decision' : 'Cancel'}</Button>
    </div>
    {fixed ? <dl><DecisionFacts definition={{ condition, condition_display: definition?.condition_display }} review /></dl>
      : tools === null ? <SkeletonLines rows={1} />
        : tools === false ? <ErrorState title="Couldn’t load tools" onRetry={() => { setTools(null); setRetry(retry + 1) }} />
          : !tools.length ? <p className="text-sm text-mut">No compatible Decision tools</p>
            : <>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block min-w-0 text-sm text-ink">Tool
                  <select className="input mt-1 block w-full" value={selected?.id || ''} onChange={event => {
                    const tool = tools.find(t => t.id === event.target.value)
                    onChange(tool ? { tool: tool.id, version: tool.version, path: condition?.path || '',
                      ...(tool.decision.type === 'choice' && { equals: '' }) } : null)
                  }}>
                    <option value="">Choose a tool</option>
                    {tools.map(tool => <option key={tool.id} value={tool.id}>{tool.name}</option>)}
                  </select>
                </label>
                {selected && <BodyField definition={definition} path={condition.path} change={path => onChange({ ...condition, path })} />}
                {selected?.decision.type === 'choice' && <Answer key={condition.tool} condition={condition}
                  change={equals => onChange({ ...condition, equals })} />}
              </div>
              {selected && <dl>
                <Fact label="Sends to">{selected.destination}</Fact>
                {condition.equals == null && <Fact label="Yes">Run</Fact>}
                <Fact label={condition.equals != null ? 'Other' : 'No'}>Skip</Fact>
                <Fact label="Unsure">{canReview ? 'Ask in Inbox' : 'Ask on the computer where this routine runs'}</Fact>
              </dl>}
            </>}
    {problem && !webhook && <p role="alert" className="text-sm text-err">{problem}</p>}
  </div>
}
