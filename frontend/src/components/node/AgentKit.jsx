// 에이전트 하나가 갖춘 것과 그 안에서 도는 것(D765) — 스킬 · 도구 서버 · 지금까지 쓴 도구, 그리고 하위 에이전트의 나무.
// 노드 카드(`GET /api/runs/{id}/nodes/{node}/card`, backend/node_card.py)를 그리기만 한다. 스웜 지도의 옆 칸과 노드 패널(NodePanel)이 같이 쓴다.
import { useMemo, useState } from 'react'
import ErrorLine from '../ErrorLine.jsx'
import { SkeletonLines } from '../Skeleton.jsx'
import StateWord from '../StateWord.jsx'
import { IconBook, IconBot, IconChevronRight, IconFile, IconGlobe, IconPencil, IconSearch, IconTerminal, IconWrench } from '../icons.jsx'
import { elapsedText } from '../../lib/chatStatus.js'
import { useSecond } from '../../lib/useSwarm.js'

const TOOL_ICON = { shell: IconTerminal, read: IconFile, write: IconPencil, edit: IconPencil, search: IconSearch, web: IconGlobe, fetch: IconGlobe, agent: IconBot }

export function KitSection({ title, count = null, right = null, children, testId }) {
  return (
    <section className="mt-4 first:mt-0" data-testid={testId}>
      <h3 className="group-label mb-1 flex items-center gap-1.5">
        <span>{title}</span>
        {count ? <span className="font-normal tabular-nums text-dim">{count}</span> : null}
        {right && <span className="ml-auto font-normal">{right}</span>}
      </h3>
      {children}
    </section>
  )
}

const Row = ({ icon: Icon, name, about = '', trail = null, testId }) => (
  <li className="flex min-w-0 items-start gap-2 py-1 text-sm" data-testid={testId}>
    <Icon size={14} className="mt-0.5 shrink-0 text-dim" />
    <span className="min-w-0 flex-1">
      <span className="block truncate text-ink" title={name}>{name}</span>
      {about && <span className="line-clamp-2 text-xs text-dim" title={about}>{about}</span>}
    </span>
    {trail && <span className="mt-0.5 shrink-0 text-xs text-dim tabular-nums">{trail}</span>}
  </li>
)

/** 스킬 · 도구 서버 · 쓴 도구 — 값이 있는 묶음만 그린다. `card` 가 아직 없으면 부르는 쪽이 뼈대를 그린다. */
export function KitList({ card }) {
  const { skills = [], tools = [], used = [] } = card || {}
  if (!skills.length && !tools.length && !used.length) return <p className="text-sm text-dim" data-testid="agent-kit">No skills or tools</p>
  return (
    <div data-testid="agent-kit">
      {skills.length > 0 && (
        <KitSection title="Skills" count={skills.length} testId="agent-kit-skills">
          <ul>{skills.map((s) => <Row key={s.id} icon={IconBook} name={s.title} about={s.about} testId="agent-kit-skill" />)}</ul>
        </KitSection>
      )}
      {tools.length > 0 && (
        <KitSection title="Tool servers" count={tools.length} testId="agent-kit-servers">
          <ul>{tools.map((t) => <Row key={t.id} icon={IconWrench} name={t.name} testId="agent-kit-server" />)}</ul>
        </KitSection>
      )}
      {used.length > 0 && (
        <KitSection title="Used in this run" count={used.length} testId="agent-kit-used">
          <ul>{used.map((u) => (
            <Row key={u.name} icon={TOOL_ICON[u.category] || IconWrench} name={u.name} testId="agent-kit-tool"
              trail={<>{u.failed > 0 && <span className="mr-2 text-err">{u.failed} failed</span>}{u.count}</>} />
          ))}</ul>
        </KitSection>
      )}
    </div>
  )
}

const secondsOf = (call, now) => {
  if (call.seconds != null) return call.seconds
  const from = Date.parse(call.started_at)
  return Number.isNaN(from) ? null : (now - from) / 1000
}

function SubagentRow({ call, kids, byParent, now }) {
  const [open, setOpen] = useState(false)
  const took = secondsOf(call, now)
  const steps = call.steps || []
  const hidden = (call.tools || 0) - steps.length
  return (
    <li className="min-w-0" data-testid="subagent" data-state={call.state}>
      <button type="button" aria-expanded={steps.length || call.result ? open : undefined} disabled={!steps.length && !call.result} onClick={() => setOpen((o) => !o)}
        className="flex w-full min-w-0 items-start gap-2 rounded-md px-1.5 py-1.5 text-left enabled:hover:bg-hover">
        <span className="min-w-0 flex-1">
          <span className="flex min-w-0 items-center gap-2">
            <span className="min-w-0 truncate text-sm font-medium text-ink">{call.name || 'Subagent'}</span>
            {call.state === 'running' || call.state === 'failed'
              ? <StateWord tone={call.state === 'failed' ? 'err' : 'live'} className="ml-auto shrink-0">{call.state === 'failed' ? 'Failed' : 'Working'}</StateWord>
              : <span className="sr-only">Done</span>}
            <span className={`${call.state === 'running' || call.state === 'failed' ? '' : 'ml-auto '}shrink-0 text-xs text-dim tabular-nums`}>{took == null ? '' : elapsedText(took)}</span>
          </span>
          {call.task && <span className={`text-xs text-mut ${open ? '' : 'line-clamp-2'}`}>{call.task}</span>}
        </span>
        <IconChevronRight size={12} className={`mt-1.5 shrink-0 text-dim transition-transform ${open ? 'rotate-90' : ''} ${steps.length || call.result ? '' : 'invisible'}`} />
      </button>
      {open && (
        <div className="mb-1.5 ml-2.5 border-l border-line pl-3">
          {hidden > 0 && <div className="py-0.5 text-2xs text-dim">{hidden} earlier</div>}
          {steps.map((s, i) => {
            const Icon = TOOL_ICON[s.category] || IconWrench
            return (
              <div key={i} className="flex min-w-0 items-center gap-2 py-0.5 text-xs" data-testid="subagent-step">
                <Icon size={12} className={`shrink-0 ${s.status === 'failed' ? 'text-err' : 'text-dim'}`} />
                <span className="shrink-0 text-ink">{s.title}</span>
                {s.detail && <span className="min-w-0 truncate font-mono text-2xs text-dim" title={s.detail}>{s.detail}</span>}
                <span className="ml-auto shrink-0 text-2xs text-dim tabular-nums">{s.status === 'running' ? 'now' : s.seconds != null ? elapsedText(s.seconds) : ''}</span>
              </div>
            )
          })}
          {call.result && <p className="py-1 text-xs text-mut">{call.result}</p>}
        </div>
      )}
      {kids.length > 0 && (
        <ul className="ml-2.5 border-l border-line pl-1.5">
          {kids.map((k) => <SubagentRow key={k.id} call={k} kids={byParent.get(k.id) || []} byParent={byParent} now={now} />)}
        </ul>
      )}
    </li>
  )
}

/** 하위 에이전트 — 이 에이전트가 안에서 부른 것들의 나무(누가 누구를 불렀나)와, 부를 수 있게 지어 둔 것들. */
export function SubagentList({ card }) {
  const { defined = [], calls = [], total = 0 } = card?.subagents || {}
  const running = calls.some((c) => c.state === 'running')
  const now = useSecond(running)
  const byParent = useMemo(() => {
    const out = new Map()
    const known = new Set(calls.map((c) => c.id))
    for (const c of calls) {
      const key = c.parent && known.has(c.parent) ? c.parent : null
      out.set(key, [...(out.get(key) || []), c])
    }
    return out
  }, [calls])
  if (!calls.length && !defined.length) return <p className="text-sm text-dim" data-testid="agent-subagents">No subagents</p>
  return (
    <div data-testid="agent-subagents">
      {calls.length > 0 && (
        <section>
          <ul className="-mx-1.5">{(byParent.get(null) || []).map((c) => <SubagentRow key={c.id} call={c} kids={byParent.get(c.id) || []} byParent={byParent} now={now} />)}</ul>
          {total > calls.length && <p className="mt-1 text-xs text-dim">Last {calls.length} of {total}</p>}
        </section>
      )}
      {defined.length > 0 && (
        <KitSection title="Can call" count={defined.length}>
          <ul>{defined.map((d) => <Row key={d.name} icon={IconBot} name={d.name} about={d.description} />)}</ul>
        </KitSection>
      )}
    </div>
  )
}

/** 카드가 아직 없거나 못 읽었을 때. */
export const NoCard = ({ error }) => (error ? <ErrorLine text="Couldn't load this agent" raw={error.message} /> : <SkeletonLines rows={5} label="Loading the agent" />)

/** 무엇을 하는 에이전트이고 무엇을 갖췄나 — 제 설명이 먼저 선다. 하위 에이전트는 `defined` 면 부를 수 있는 것을, `calls` 면 이 노드에서 부른 것까지 아래에 붙인다. */
export function AgentCard({ card, error, defined = false, calls = false }) {
  if (!card) return <NoCard error={error} />
  const about = card.agent?.description || card.agent?.scope
  const sub = card.subagents || {}
  return (
    <>
      {about && <p className="mb-4 whitespace-pre-wrap text-sm leading-relaxed text-mut">{about}</p>}
      <KitList card={card} />
      {calls && sub.calls?.length > 0 && <KitSection title="Subagents" count={sub.total}><SubagentList card={{ subagents: { calls: sub.calls, total: sub.total } }} /></KitSection>}
      {defined && sub.defined?.length > 0 && <div className="mt-4"><SubagentList card={{ subagents: { defined: sub.defined } }} /></div>}
    </>
  )
}
