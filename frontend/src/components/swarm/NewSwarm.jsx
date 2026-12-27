// 새 스웜(D765) — 할 일을 적고 일꾼을 고르면 코디네이터가 나눠 맡긴다. 팀을 짓지 않고 바로 시작하는 길이고, 요청은 여느 실행과 같은 `POST /api/runs` 의 `swarm` 칸이다.
//
// 처음에는 지금 일할 수 있는 에이전트가 켜져 있다(서버의 판정 — `GET /api/swarm/workers` 의 `default`). 특화 에이전트(Specialist)는 켜 두어도 제 일에 맞는 조각만 맡는다. 못 도는 에이전트는 까닭과 함께 접혀 있다.
//
// 적은 일에 맞는 모델 · 강도와 코디네이터(D803)는 서버가 고르고(`POST /api/swarm/suggest`) 줄마다 보인다 — 시작하면 그대로 돈다. 까닭은 툴팁이다. 코디네이터를 사람이 고르면 그것을 지킨다.
import { useEffect, useMemo, useRef, useState } from 'react'
import AgentAvatar from '../AgentAvatar.jsx'
import BillingAsk from '../BillingAsk.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import ErrorLine from '../ErrorLine.jsx'
import FolderPicker, { folderName } from '../FolderPicker.jsx'
import Modal, { ModalActions, ModalHeader } from '../Modal.jsx'
import SegTabs from '../SegTabs.jsx'
import SwarmSettings from './SwarmSettings.jsx'
import { SkeletonLines } from '../Skeleton.jsx'
import { UsageBar } from '../UsageParts.jsx'
import { Details } from '../inspector/fields.jsx'
import OpenInboxLink from '../inbox/OpenInboxLink.jsx'
import { IconFolder } from '../icons.jsx'
import { api } from '../../api.js'
import { MODES } from '../../lib/chatPermission.js'
import { isCostApprovalText } from '../../lib/spend.js'
import { useStoredString, WORKSPACE_KEYS } from '../../lib/storage.js'
import { studioError } from '../../lib/studioError.js'
import { billingAsks, defaultWorkers, keepWorkers, quotaOf, suggestRequest, swarmRequest } from '../../lib/swarm.js'
import { ranLabel } from '../../lib/swarmLabels.js'

const PERMISSIONS = ['full', 'edits', 'plan', 'research']
const TYPING_MS = 800                    // 글을 멈춘 뒤 이만큼 기다렸다 묻는다
const linesOf = (text) => text.split('\n').map((l) => l.trim()).filter(Boolean)
/** 추천 한 줄 → `ranLabel` 이 읽는 꼴. 서버는 모델 이름만 준다(`gpt-6.3-astra`). */
const ranOf = (pick) => (pick ? { submodel: pick.model, effort: pick.effort } : null)

/** 고른 것이 바뀔 때마다 서버에 누가 무엇으로 돌지 묻는다 — 처음 한 번은 바로, 그 뒤로는 글이 멈추면. 늦게 온 옛 답은 버리고, 거절이면 비운다(까닭은 시작 단추가 말한다). */
function useSuggestion(body) {
  const [plan, setPlan] = useState(null)
  const asked = useRef(false)
  const key = body ? JSON.stringify(body) : ''
  useEffect(() => {
    if (!key) { setPlan(null); return undefined }
    let alive = true
    const timer = setTimeout(() => {
      asked.current = true
      api.swarmSuggest(JSON.parse(key)).then((got) => { if (alive) setPlan(got) }).catch(() => { if (alive) setPlan(null) })
    }, asked.current ? TYPING_MS : 0)
    return () => { alive = false; clearTimeout(timer) }
  }, [key])
  return plan
}

function WorkerRow({ row, agent, models, pick = null, on, onToggle }) {
  const quota = quotaOf(row)
  const stops = row.why || row.held
  return (
    <label className={`flex min-w-0 items-center gap-2.5 px-3 py-2 ${row.usable ? 'cursor-pointer hover:bg-hover' : 'opacity-60'}`} data-testid="swarm-worker" data-agent={row.id} data-usable={row.usable ? '1' : '0'}>
      <input type="checkbox" className="shrink-0" checked={on} disabled={!row.usable} onChange={onToggle} aria-label={row.name} />
      <AgentAvatar agent={agent} agentRef={row.id} size={24} />
      <span className="min-w-0 flex-1">
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="min-w-0 truncate text-sm text-ink">{row.name}</span>
          {row.specialist && <span className="shrink-0 text-2xs text-mut">Specialist</span>}
          {pick && !pick.good_enough && <span className="shrink-0 text-2xs text-mut">Easier pieces</span>}
        </span>
        <span className="block truncate text-xs text-dim" title={stops || pick?.why.join('\n') || row.description || undefined} data-testid="swarm-worker-model">{stops || ranLabel(row, ranOf(pick), models)}</span>
      </span>
      {row.usable && (
        <span className="flex w-28 shrink-0 items-center justify-end gap-2 text-xs text-dim tabular-nums">
          {quota.percent !== null && <UsageBar percent={100 - quota.percent} mode="left" severity={quota.percent <= 10 ? 'critical' : 'normal'} className="w-10" height="h-1" />}
          <span className="truncate">{quota.text}</span>
        </span>
      )}
    </label>
  )
}

function Workers({ survey, picked, onPick, onBilled, roster, models, picks }) {
  const asks = billingAsks(survey.workers)
  const able = survey.workers.filter((r) => r.usable)
  const unable = survey.workers.filter((r) => !r.usable && !asks.some((ask) => ask.agent_id === r.id))
  const agentOf = (id) => (roster || []).find((a) => a.id === id) || null
  const toggle = (id) => onPick(picked.includes(id) ? picked.filter((x) => x !== id) : [...picked, id])
  const rows = (list) => list.map((r) => <WorkerRow key={r.id} row={r} agent={agentOf(r.id)} models={models} pick={picked.includes(r.id) ? picks.find((p) => p.agent === r.id) : null} on={picked.includes(r.id)} onToggle={() => toggle(r.id)} />)
  if (!able.length && !asks.length) return <p className="text-sm text-mut">No agent can work right now</p>
  return (
    <>
      <div className="card max-h-60 divide-y divide-line overflow-y-auto" data-testid="swarm-workers">
        {rows(able.filter((r) => !r.specialist))}
        {asks.map((ask) => <BillingAsk key={ask.agent_id} ask={ask} agent={agentOf(ask.agent_id)} lead={<input type="checkbox" className="shrink-0" disabled aria-hidden="true" />} onAnswered={onBilled} />)}
        {rows(able.filter((r) => r.specialist))}
      </div>
      {unable.length > 0 && (
        <details className="mt-1.5 text-xs">
          <summary className="cursor-pointer select-none text-dim hover:text-ink">{unable.length} can&apos;t work right now</summary>
          <div className="card mt-1.5 max-h-40 divide-y divide-line overflow-y-auto">
            {unable.map((r) => <WorkerRow key={r.id} row={r} agent={agentOf(r.id)} models={models} on={false} onToggle={() => {}} />)}
          </div>
        </details>
      )}
    </>
  )
}

export default function NewSwarm({ roster = [], models = [], onStarted, onClose }) {
  const [survey, setSurvey] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [nonce, setNonce] = useState(0)
  const [query, setQuery] = useState('')
  const [split, setSplit] = useState('auto')              // auto = 코디네이터가 나눈다, list = 한 줄에 하나씩 적은 것을 그대로
  const [list, setList] = useState('')
  const [picked, setPicked] = useState([])
  const [chosenLead, setChosenLead] = useState('')        // 사람이 고른 코디네이터 — 비었으면 서버가 고른 것을 보인다
  const [settings, setSettings] = useState({})
  const [workspace, setWorkspace] = useStoredString(WORKSPACE_KEYS.run, '')
  const [permission, setPermission] = useStoredString('nabla.run.permission', 'full', PERMISSIONS)
  const [picking, setPicking] = useState(false)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState(null)
  const task = useRef(null)
  useEffect(() => { task.current?.focus() }, [])
  useEffect(() => {
    let alive = true
    setLoadError(null)
    api.swarmWorkers().then((got) => {
      if (!alive) return
      setSurvey(got); setPicked(defaultWorkers(got.workers))
    }).catch((e) => { if (alive) setLoadError(e) })
    return () => { alive = false }
  }, [nonce])

  // 과금을 답하면 그 에이전트가 낄 수 있는지 다시 읽는다 — 이미 고른 것은 그대로다
  const reread = () => api.swarmWorkers().then((got) => { setPicked((ids) => keepWorkers(ids, survey.workers, got.workers)); setSurvey(got) }, setLoadError)

  const base = survey?.defaults || {}
  const leads = useMemo(() => (survey?.workers || []).filter((r) => r.usable && r.coordinator), [survey])
  const items = split === 'list' ? linesOf(list) : []
  const plan = useSuggestion(survey && picked.length ? suggestRequest({ task: query, agents: picked, coordinator: chosenLead, items, models: settings.models }) : null)
  const fitted = settings.models === 'own' ? null : plan?.models
  const lead = chosenLead || plan?.coordinator || survey?.coordinator || ''
  const leadPick = fitted?.coordinator?.agent === lead ? fitted.coordinator : null
  const changed = Object.entries(settings).filter(([k, v]) => v !== undefined && v !== '' && v !== base[k]).length
  const whyNot = !survey ? 'Checking your agents' : !query.trim() ? 'Describe the work first' : !picked.length ? 'Pick at least one agent' : split === 'list' && !items.length ? 'List the pieces' : ''

  const start = async () => {
    if (whyNot || starting) return
    setStarting(true); setError(null)
    try {
      const made = await api.createRun({ query: query.trim(), permission, ...(workspace ? { workspace } : {}),
        swarm: { ...swarmRequest({ agents: picked, coordinator: chosenLead, settings }, survey), ...(items.length ? { items } : {}) } })
      onStarted(made.run_id)
    } catch (e) { setError(e); setStarting(false) }
  }
  const message = error?.message || ''
  const failure = error && !isCostApprovalText(message) ? studioError(error, { doing: 'start the swarm' }) : null

  return (
    <>
      <Modal onClose={onClose} label="New swarm" size="md" boxTestId="new-swarm" closeOnBackdrop={!query.trim()} className="flex max-h-[88vh] flex-col">
        <ModalHeader title="New swarm" onClose={onClose} flush />
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <textarea ref={task} value={query} onChange={(e) => setQuery(e.target.value)} rows={4} className="input w-full resize-y leading-relaxed" aria-label="Work" data-testid="new-swarm-task"
            placeholder="Describe the work"
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); start() } }} />
          <div>
            <SegTabs size="sm" label="How the work is split" value={split} onChange={setSplit}
              options={[{ value: 'auto', label: 'Split it for me', testId: 'new-swarm-auto' }, { value: 'list', label: 'I have a list', testId: 'new-swarm-list' }]} />
            {split === 'list' && (
              <textarea value={list} onChange={(e) => setList(e.target.value)} rows={5} className="input mt-2 w-full resize-y text-sm" aria-label="Pieces, one per line" data-testid="new-swarm-items"
                placeholder="One piece per line" />
            )}
          </div>
          <section>
            <div className="mb-1.5 flex items-center text-xs text-mut"><span>Agents</span>{survey && <span className="ml-auto tabular-nums text-dim" data-testid="swarm-picked">{picked.length} picked</span>}</div>
            {loadError ? <ErrorLine text="Couldn't check your agents" raw={loadError.message} onRetry={() => setNonce((n) => n + 1)} />
              : !survey ? <SkeletonLines rows={4} label="Checking your agents" /> : <Workers survey={survey} picked={picked} onPick={setPicked} onBilled={reread} roster={roster} models={models} picks={fitted?.workers || []} />}
          </section>
          <div className="grid grid-cols-2 gap-3">
            <label className="block text-xs text-mut">Orchestrator
              <select className="input mt-1 w-full" value={lead} onChange={(e) => setChosenLead(e.target.value)} disabled={!leads.length} data-testid="new-swarm-lead">
                {!leads.some((r) => r.id === lead) && <option value={lead}>{lead || 'None available'}</option>}
                {leads.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              {leadPick && <span className="mt-1 block truncate text-dim" title={leadPick.why.join('\n') || undefined} data-testid="new-swarm-lead-model">{ranLabel(survey.workers.find((r) => r.id === lead), ranOf(leadPick), models)}</span>}
            </label>
            <label className="block text-xs text-mut">Permission
              <select className="input mt-1 w-full" value={permission} onChange={(e) => setPermission(e.target.value)}>
                {MODES.filter((m) => PERMISSIONS.includes(m.value)).map((m) => <option key={m.value} value={m.value} title={m.hint}>{m.label}</option>)}
              </select>
            </label>
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs text-mut">
            <span>Working folder</span>
            <button type="button" onClick={() => setPicking(true)} className={`chip-button max-w-[280px] gap-1.5 ${workspace ? 'text-ink' : ''}`} title={workspace || undefined}>
              <IconFolder size={12} className="shrink-0" /><span className="truncate">{workspace ? folderName(workspace) : 'Temporary folder'}</span>
            </button>
            {workspace && <button type="button" className="link-btn-quiet" onClick={() => setWorkspace('')}>Clear</button>}
          </div>
          {plan?.programs?.length > 0 && (
            <div className="flex min-w-0 items-baseline gap-2 text-xs text-mut" title={`${plan.programs.join(', ')}\nPrograms on this computer and free libraries that fit this work`} data-testid="new-swarm-programs">
              <span className="shrink-0">Tools</span><span className="min-w-0 truncate text-ink">{plan.programs.join(', ')}</span>
            </div>
          )}
          {plan?.missing?.length > 0 && (
            <div className="flex min-w-0 flex-wrap items-baseline gap-2 text-xs text-mut" data-testid="new-swarm-missing">
              <span title="Not on this computer yet">Would help</span>
              {plan.missing.map((tool) => <a key={tool.name} className="link-btn" href={tool.link} target="_blank" rel="noreferrer" title={`${tool.does}\n${tool.cost}\n${tool.get}`}>{tool.name} ↗</a>)}
            </div>
          )}
          {survey && (
            <Details title="Settings" count={changed} testId="new-swarm-settings">
              <SwarmSettings value={settings} defaults={base} limits={survey.limits} listed={split === 'list'} fits={(survey.models || []).includes('fit')}
                onChange={(key, value) => setSettings((s) => ({ ...s, [key]: value }))} />
            </Details>
          )}
        </div>
        {/* 시작하지 못한 까닭은 구르는 칸 밖에 선다 - 단추 바로 위라 늘 보인다 */}
        {error && <div className="border-t border-line px-5 pt-3">{failure ? <ErrorLine testId="new-swarm-error" text={failure.line} raw={failure.detail} /> : <ErrorLine testId="new-swarm-error" text={message} extra={<OpenInboxLink className="ml-2" />} />}</div>}
        <ModalActions className={`mt-0 px-5 py-3 ${error ? '' : 'border-t border-line'}`}>
          {starting && <ActivityIndicator label="Starting" className="mr-auto text-xs text-dim" live />}
          <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          <button type="button" className="btn-primary btn-lg" disabled={!!whyNot || starting} aria-busy={starting} title={whyNot || undefined} onClick={start} data-testid="new-swarm-start">Start swarm</button>
        </ModalActions>
      </Modal>
      {picking && <FolderPicker value={workspace} onSelect={(p) => { setWorkspace(p); setPicking(false) }} onClose={() => setPicking(false)} />}
    </>
  )
}
