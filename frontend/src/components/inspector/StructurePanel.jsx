// 팀 설정 패널 — 이름·설명·최종 노드·병렬 그룹(D118 R2 — Inspector.jsx 에서 옮겼다). 툴바 `⋯ › Team settings…` 가 연다.
// 노드는 역할 제목으로 보인다(최종 노드 고르기 · 병렬 그룹 토글 — 값은 노드 id 그대로). 옛 저장 값 가운데 화면이 더는 고르게 하지 않는 것은 접힌 `Technical details` 에 남는다.
import { IconPlus, IconTrash } from '../icons.jsx'
import IconButton from '../IconButton.jsx'
import { clone } from '../../lib/clone.js'
import { useFeature } from '../../lib/features.js'
import { nodeTitles } from '../../lib/nodeTitles.js'
import { Field, Text, Num, Area, Sel, Toggle, Details, SubHead, PanelHeader } from './fields.jsx'
import { assignFinalOutput } from './finalOutput.js'
import { RepositoryAttachments } from '../../features/repository/RepositoryAttach.jsx'
import {
  DYNAMIC, SWARM, WORKFLOW, canConduct, conductorOf, effectiveFailureRule, poolMembers, setMode, setSwarmSetting, swarmSettings, teamMode, MAX_MEMBER_BUDGET,
} from '../../lib/orchestration.js'
import { memberName } from '../../lib/swarm.js'
import SwarmSettings from '../swarm/SwarmSettings.jsx'

// 작업 폴더 정책(policy.workspace) — Run 시트의 폴더 칩이 이 값을 본다. none 은 스키마 기본이라 키를 지운다(저장 표면 최소).
const WORKSPACE_OPTIONS = [
  { value: 'none', label: 'None' },
  { value: 'optional', label: 'Optional' },
  { value: 'required', label: 'Required' },
]
const FAILURE_RULES = ['abort', 'skip']
// 팀이 도는 방식 — 그린 그래프 그대로, 지휘자가 풀에서 회차마다 고르기(D644), 또는 큰 일을 나눠 한꺼번에(D765). workflow 는 칸을 지운다(`setMode`)
const MODE_OPTIONS = [
  { value: WORKFLOW, label: 'Workflow' },
  { value: DYNAMIC, label: 'Dynamic' },
  { value: SWARM, label: 'Swarm' },
]

/* ── 팀 설정 패널 — 툴바 메뉴 `Team settings…` 뒤(S1 node-edge-diet). 선택이 없다고 자동으로 뜨지 않는다 ──
   onPickFinal — 사람이 최종 노드를 직접 골랐다는 신호. Build 는 그 뒤로 최종 노드를 사슬 끝으로 옮기지 않는다.
   roster — 노드를 역할 제목으로 보이는 데 쓴다(제목이 없는 노드의 이름은 에이전트 이름으로 간다). */
export function StructurePanel({ working, onChange, onClose = null, onPickFinal = null, roster = [] }) {
  const set = (fn) => { const c = clone(working); fn(c); onChange(c) }
  const nodeIds = working.graph.nodes.map((n) => n.id)
  const titles = nodeTitles(working.graph.nodes, roster)
  const groups = working.graph.parallel_groups || []
  // 값이 옵션에 없으면 React 는 첫 노드를 고른 것처럼 그려, 그 노드를 "다시" 골라도 onChange 가 안 났다(D118 감사 F-11).
  // 비었거나 사라진 최종은 자리표시 항목으로 드러낸다.
  const final = working.graph.final_output || ''
  const finalOptions = [
    ...(nodeIds.includes(final) ? [] : [{ value: final, label: final ? 'Missing node' : 'Choose the final node…', disabled: !final }]),
    ...nodeIds.map((id) => ({ value: id, label: titles.get(id) })),
  ]
  // 옛 저장 값 — 화면이 고르게 하지 않는 실패 규칙(미구현이라 실행은 skip 처럼 동작)은 접힌 Technical details 에서만 보인다
  const failure = working.policy.on_node_failure
  const legacyFailure = failure && !FAILURE_RULES.includes(failure) ? failure : ''
  // 동적 팀 · 스웜 — 최종 노드 · 병렬 그룹은 쓰지 않으므로 감춘다(값은 지우지 않는다 — Workflow 로 되돌리면 그대로 돈다)
  const mode = teamMode(working)
  const workflow = mode === WORKFLOW
  const swarm = mode === SWARM
  const swarmOn = useFeature('swarm') || swarm           // 스웜을 돌리는 엔진이 없는 판(D807)에서도 이미 스웜인 팀은 그 방식을 보인다
  const orch = working.policy?.orchestration || {}
  const members = poolMembers(working)
  // 지휘자는 늘 headless 로 돈다 — 그럴 수 없는 에이전트(WSL · 측정 전 터미널 전용)의 멤버는 고를 수 없다(서버 검증도 같다)
  const conductor = conductorOf(working, roster)
  const nameOf = (n) => (swarm ? memberName(n, roster) : titles.get(n.id))
  const conductorOptions = [
    ...(members.some((n) => n.id === conductor) ? [] : [{ value: conductor, label: conductor ? 'Missing node' : 'Add an agent first', disabled: true }]),
    ...members.map((n) => canConduct(n, roster)
      ? { value: n.id, label: nameOf(n) }
      : { value: n.id, label: `${nameOf(n)} (needs a terminal)`, disabled: true }),
  ]

  return (
    <div className="p-4">
      <PanelHeader title="Team settings" onClose={onClose} />

      <Field label="Name"><Text value={working.meta.name} aria-label="Team name" onChange={(v) => set((c) => (c.meta.name = v))} /></Field>
      <Field label="Description"><Area rows={6} value={working.meta.description} aria-label="Team description" onChange={(v) => set((c) => (c.meta.description = v))} /></Field>
      <Field label="How it runs" info="team.orchestration">
        <Sel value={mode} aria-label="How it runs" options={swarmOn ? MODE_OPTIONS : MODE_OPTIONS.filter((option) => option.value !== SWARM)}
          onChange={(v) => set((c) => setMode(c, v))} />
      </Field>
      {!workflow && (
        <div className={swarm ? '' : 'grid grid-cols-2 gap-2'}>
          <Field label={swarm ? 'Orchestrator' : 'Conductor'}>
            <Sel value={conductor} aria-label={swarm ? 'Orchestrator' : 'Conductor'} options={conductorOptions}
              onChange={(v) => v && set((c) => (c.policy.orchestration.conductor = v))} />
          </Field>
          {!swarm && <Field label="Calls per member">
            <Num value={orch.member_budget} placeholder="3" min={1} max={MAX_MEMBER_BUDGET} aria-label="Calls per member"
              onChange={(v) => set((c) => { v ? (c.policy.orchestration.member_budget = Math.min(MAX_MEMBER_BUDGET, Math.max(1, v))) : delete c.policy.orchestration.member_budget })} />
          </Field>}
        </div>
      )}
      {swarm && <SwarmSettings value={swarmSettings(working)} onChange={(key, value) => set((c) => setSwarmSetting(c, key, value))} />}
      <Field label="Bundles"><RepositoryAttachments kind="bundle" values={working.repository_bundles || []} onChange={(id, remove) => set((c) => { c.repository_bundles = remove ? (c.repository_bundles || []).filter((v) => v !== id) : [...new Set([...(c.repository_bundles || []), id])] })} /></Field>
      {workflow && (
        <Field label="Final output node">
          <Sel value={final} aria-label="Final output node" options={finalOptions}
            onChange={(v) => { if (v) { set((c) => assignFinalOutput(c, v)); onPickFinal && onPickFinal() } }} />
        </Field>
      )}
      <Field label="Working folder" info="team.working_folder">
        <Sel value={(working.policy || {}).workspace || 'none'} aria-label="Working folder" options={WORKSPACE_OPTIONS}
          onChange={(v) => set((c) => {
            c.policy = c.policy || {}
            if (v === 'none') delete c.policy.workspace
            else c.policy.workspace = v
          })} />
      </Field>

      {/* 그룹이 없으면 머리와 Add 만 선다(빈 목록에 `None` 줄을 달지 않는다) */}
      {workflow && (<>
      <div className="flex items-center justify-between mt-4 mb-2">
        <SubHead info="team.parallel_groups">Parallel groups</SubHead>
        <button className="btn-secondary btn-sm"
          onClick={() => set((c) => (c.graph.parallel_groups = [...groups, { id: 'group' + (groups.length + 1), nodes: [], rounds: 1 }]))}>
          <IconPlus size={12} /> Add
        </button>
      </div>
      {groups.map((g, i) => (
        <div key={i} className="card p-2.5 mb-2">
          <div className="flex gap-2 items-center mb-1.5">
            <input className="input" aria-label="Group name" value={g.id} onChange={(e) => set((c) => (c.graph.parallel_groups[i].id = e.target.value))} />
            <div className="w-24 shrink-0">
              <div className="text-xs text-dim mb-0.5">Rounds</div>
              <input type="number" className="input" title="Round count" aria-label="Rounds" value={g.rounds || 1}
                onChange={(e) => set((c) => (c.graph.parallel_groups[i].rounds = Number(e.target.value) || 1))} />
            </div>
            <IconButton label="Delete group" icon={IconTrash} size={13} danger className="shrink-0 self-end mb-1.5"
              onClick={() => set((c) => c.graph.parallel_groups.splice(i, 1))} />
          </div>
          <div>
            {nodeIds.map((nid) => (
              <Toggle key={nid} label={titles.get(nid)} value={g.nodes.includes(nid)}
                onChange={(on) => set((c) => {
                  const s2 = new Set(c.graph.parallel_groups[i].nodes)
                  on ? s2.add(nid) : s2.delete(nid)
                  c.graph.parallel_groups[i].nodes = [...s2]
                })} />
            ))}
          </div>
        </div>
      ))}
      </>)}

      <Details title="Advanced">
        <Field label="Total call cap">
          <Num value={working.policy.max_total_calls} placeholder="unlimited" aria-label="Total call cap"
            onChange={(v) => set((c) => { v ? (c.policy.max_total_calls = v) : delete c.policy.max_total_calls })} />
        </Field>
        {/* 스웜은 동시 실행 수 · 다시 하기 · 실패한 조각을 제 설정으로 다룬다 */}
        {!swarm && (<>
        <div className="grid grid-cols-2 gap-2">
          <Field label="Max parallel">
            <Num value={working.policy.max_parallel} placeholder="4" aria-label="Max parallel"
              onChange={(v) => set((c) => { v ? (c.policy.max_parallel = v) : delete c.policy.max_parallel })} />
          </Field>
          <Field label="Retries on failure">
            <Num value={working.policy.retry_per_node} placeholder="1" aria-label="Retries on failure"
              onChange={(v) => set((c) => { v == null ? delete c.policy.retry_per_node : (c.policy.retry_per_node = v) })} />
          </Field>
        </div>
        <Field label="On node failure">
          <Sel value={failure || effectiveFailureRule(working)} aria-label="On node failure" onChange={(v) => set((c) => (c.policy.on_node_failure = v))}
            options={[
              // 옛 값이 저장돼 있으면 select 가 첫 옵션으로 오표시되지 않게 자리를 지킨다 - 이유는 Technical details
              ...(legacyFailure ? [{ value: legacyFailure, label: 'Unsupported value', disabled: true }] : []),
              { value: 'abort', label: 'Abort everything' },
              { value: 'skip', label: 'Skip and continue' },
            ]} />
        </Field>
        </>)}
        <Field label="Tags">
          <Text value={(working.meta.task_tags || []).join(', ')} aria-label="Tags" placeholder="e.g. research, review"
            onChange={(v) => set((c) => (c.meta.task_tags = v.split(',').map((x) => x.trim()).filter(Boolean)))} />
        </Field>
        {legacyFailure && !swarm && (
          <Details title="Technical details" testId="team-technical-details">
            <div className="text-xs text-mut mb-2">
              This team stores the failure rule <span className="font-mono">{legacyFailure}</span>, which is not supported. A run treats it like Skip and continue.
            </div>
          </Details>
        )}
      </Details>
    </div>
  )
}
