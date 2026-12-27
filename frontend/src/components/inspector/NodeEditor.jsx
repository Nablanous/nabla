// 노드 편집기 — 에이전트·사람·조직·함수 노드의 인스펙터(D118 R2 — Inspector.jsx 에서 옮겼다).
// 옛 패턴 노드(kind 'method')는 2026-10-11 에 걷힌 종류다 — 옛 저장 팀을 열면 고칠 칸 없이 읽기 전용 안내와 지우기만 보인다.
//
// 순서(ui-overhaul §8.6 · ux07): 머리(얼굴 · 역할 제목 · 닫기) → Agent(Change · Edit agent) → Instructions → Role file → Role(프리셋) →
// Skills · Evals · Bundles → Talk to this agent → Advanced(접힘 — Output(최종 노드 지정) · Execution(감독자 토글 · 템플릿 · 에이전트 풀) · Model 셋과
// 맨 아래 Node ID, 머리에 기본값이 아닌 칸 수 `· 2 set`). 첫 화면에는 고르는 칸만 두고, 켜고 끄는 오케스트레이션 칸과 최종 노드 지정은 Advanced 안에 있다.
// 모델만 쓰는 노드는 Model 이 맨 앞이다. 설명은 칸 옆 ⓘ 하나다(문안은 lib/inspectorTips.js 한 표) — 눈에 남기는 글은 상태를 말하는 것(미측정 에이전트 ·
// 강도를 받지 않음 · 경고 상자)뿐이다. 저장 값(`pty` · `headless` · `worktree` …)과 칸의 모양은 그대로고 화면 글만 사람 말이다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { submodelLabel, defaultModelName, displayName, humanizeId, nameFromId } from '../../lib/format.js'
import { billingMark, connectedModels, dynamicWorkflowEffort, dynamicWorkflowLabel, effortOptionLabel, fanoutControls, fanoutMode, fanoutOptions, isReviewDisabled, recommendedBadge, setFanoutLimit, setFanoutMode } from '../../lib/models.js'
import { firstEffortLabel, firstModelLabel, nodeEfforts, nodeResolved } from '../../lib/chatModel.js'
import { roleTitle } from '../../lib/chatStatus.js'

const submodelOption = (entry, agentDoc, s, taskKind = 'frontier_model') => {
  const bill = billingMark(entry, s)
  const rec = !bill ? (recommendedBadge(agentDoc, s, taskKind || 'frontier_model', entry) || recommendedBadge(entry, s, taskKind || 'frontier_model', entry)) : null
  const suffix = bill ? ` · ${bill}` : rec ? ` · ${rec.badge}` : ''
  const title = rec?.tooltip ? `${s} · ${rec.tooltip}` : s
  return { value: s, label: submodelLabel(entry, s) + suffix, title }
}
import { ModelReviewDialog } from '../BundleReview.jsx'
import { effectiveTransport, familyOf, nodeIdName, sessionEnabled, submodelChoices } from '../../lib/nodeFamily.js'
import { isMethodKind, isNodeLinked, isUnassigned, orchestratorRoles } from '../../lib/graph.js'
import { ROLE_PRESETS, applyRolePreset } from '../../lib/roles.js'
import Notice from '../Notice.jsx'
import StudioError from '../studio/StudioError.jsx'
import { IconCheck } from '../icons.jsx'
import ExecRecord, { ExecRecords } from '../ExecRecord.jsx'
import MiniPreview from '../MiniPreview.jsx'
import AgentAvatar from '../AgentAvatar.jsx'
import NodeFace from '../canvas/NodeFace.jsx'
import InfoTip from '../InfoTip.jsx'
import { useAsk } from '../AskBox.jsx'
import { LiveSection, NodeTalk } from '../NodePanel.jsx'
import { clone } from '../../lib/clone.js'
import { offWhenOrchestrating, removeNodes, spawnLeaders } from '../../lib/graphEdit.js'
import { forgetMembers, isPool, isSwarm, renameMember, setSwarmSetting, specialistsOf } from '../../lib/orchestration.js'
import { pickBadge, pickReason } from '../../lib/agentPick.js'
import { agentRuns, runsLine } from '../../lib/agentRuns.js'
import { FUNCTIONS, functionSources, functionSpec, isFunctionNode, setFunctionArg, switchFunction } from '../../lib/functions.js'
import { Field, Text, Num, Area, Sel, Toggle, Details, Group, SubHead, PanelHeader, NodeHeader, MdAttachButton, modelOption } from './fields.jsx'
import Switch from '../Switch.jsx'
import { OutputFieldsEditor } from './OutputFields.jsx'
import { assignFinalOutput } from './finalOutput.js'
import { AttachedSkills, SkillPickerDialog } from '../../features/repository/SkillAttach.jsx'
import { RepositoryAttachments } from '../../features/repository/RepositoryAttach.jsx'
import { useLiveSkills } from '../../lib/liveData.js'
import { MAX_NODE_SKILLS, skillByFile, skillLabel } from '../../lib/skills.js'
import { rowsOf } from '../../lib/outputFields.js'
import { createServer } from '../../features/studio/servers.js'
import { splitCommand } from '../../features/studio/library.js'
import { studioError } from '../../lib/studioError.js'

// 역할 md 목록(S10) — `GET /api/registry/prompts`, 한 번. 실패는 빈 목록(픽커가 "None" 만 보인다).
// (컴포넌트들 위에 둔다 — tests/surface/test_frontend_hook_rules.py 의 정적 검사는 0칸 `function` 이 대문자로 시작할 때만
//  새 컴포넌트로 세므로, 소문자 훅 함수가 컴포넌트 아래 오면 그 컴포넌트의 조기 return 뒤 훅으로 읽힌다.)
function usePrompts() {
  const [prompts, setPrompts] = useState([])
  useEffect(() => {
    let alive = true
    api.prompts().then((p) => { if (alive) setPrompts(Array.isArray(p) ? p : []) }).catch(() => {})
    return () => { alive = false }
  }, [])
  return prompts
}

const FACE = 28       // 머리와 Agent 줄의 얼굴 크기 — 얼굴 자체는 캔버스 카드와 같은 부품(canvas/NodeFace)이다

// 스킬(D157) — 이 자리의 절차인 노드 스킬(셋까지)은 여기서 저장소의 편을 붙이고 뗀다. 에이전트가 가진 스킬은 에이전트 화면이
// 붙이므로 여기서는 읽기만 한다(평탄화가 노드의 agent_skills 로 옮긴다). 여기서 스킬을 만들지 않는다.
function NodeSkills({ node, agentDoc, setNode }) {
  const [picking, setPicking] = useState(false)
  const lib = useLiveSkills(true)
  const files = Array.isArray(node.skills) ? node.skills : []
  const fromAgent = Array.isArray(agentDoc?.harness?.skills) ? agentDoc.harness.skills : []
  return (
    <Field label="Skills">
      <AttachedSkills files={files} max={MAX_NODE_SKILLS} testId="node-skills"
        onAttach={() => setPicking(true)}
        onDetach={(f) => setNode((n) => {
          const next = (Array.isArray(n.skills) ? n.skills : []).filter((x) => x !== f)
          if (next.length) n.skills = next
          else delete n.skills
        })} />
      {fromAgent.length > 0 && (
        <div className="mt-1.5 text-xs text-dim" data-testid="node-agent-skills">
          From {agentDoc.name || agentDoc.id}: {fromAgent.map((f) => skillLabel(skillByFile(lib.skills, f), f)).join(', ')}
        </div>
      )}
      {picking && (
        <SkillPickerDialog attached={files} max={MAX_NODE_SKILLS} title="Attach a skill to this node"
          onClose={() => setPicking(false)}
          onPick={(f) => {
            setPicking(false)
            setNode((n) => {
              const cur = Array.isArray(n.skills) ? n.skills : []
              if (!cur.includes(f)) n.skills = [...cur, f]
            })
          }} />
      )}
    </Field>
  )
}

// 네이티브 팬아웃(D130) — 벤더 CLI 가 자기 안에서 띄우는 자식 에이전트의 세 단과 상한. 고를 것이 없는 모델
// (API·끄는 스위치도 켜는 모드도 없는 CLI)에는 아무것도 안 그린다. 상한은 어댑터가 걸 수 있는 것만 칸이 나온다.
const FANOUT_LIMIT_FIELDS = [
  { key: 'max_concurrent', label: 'Max concurrent', max: 256 },
  { key: 'max_depth', label: 'Max depth', max: 8 },
]
function FanoutFields({ node, entry, setNode }) {
  const options = fanoutOptions(entry)
  if (options.length < 2) return null
  const mode = fanoutMode(node)
  const limits = FANOUT_LIMIT_FIELDS.filter((f) => fanoutControls(entry).includes(f.key))
  return (
    <>
      <Field label="Sub-agents inside this agent" info="node.subagents">
        <Sel value={options.some((o) => o.value === mode) ? mode : 'default'} options={options}
          onChange={(v) => setNode((n) => setFanoutMode(n, v))} />
      </Field>
      {mode !== 'off' && limits.length > 0 && (
        <Field label="Sub-agent limits">
          <div className="flex gap-2">
            {limits.map((f) => (
              <Num key={f.key} value={node.fanout_limits?.[f.key]} min={1} max={f.max}
                placeholder={f.label} title={f.label} aria-label={f.label}
                onChange={(v) => setNode((n) => setFanoutLimit(n, f.key, v))} />
            ))}
          </div>
        </Field>
      )}
    </>
  )
}

// 노드의 네트워크 요청(D402) — 파일 권한(Permission)과 별개다. 비우면 팀의 policy.network, 그것도 없으면 조사 모드(Research)는 차단이고 그 밖은 벤더 기본이다.
// 벤더가 걸 수 없는 부분은 걸었다고 하지 않는다(D403) — 검증기 경고와 run 기록(node_executions[].network)이 말한다.
function NetworkField({ node, setNode }) {
  const value = node.network === true ? 'allow' : node.network === false ? 'deny' : ''
  return (
    <Field label="Network" info="node.network">
      <Sel value={value}
        onChange={(v) => setNode((n) => { if (v === 'allow') n.network = true; else if (v === 'deny') n.network = false; else delete n.network })}
        options={[
          { value: '', label: 'Default' },
          { value: 'allow', label: 'Allow' },
          { value: 'deny', label: 'Deny' },
        ]} />
    </Field>
  )
}

// 결정론 노드(D132)의 인자 칸 — 그 함수가 읽는 인자만 그린다(읽지 않는 인자를 남기면 저장이 거절된다).
// 들어오는 엣지가 곧 입력이라 `pick` 의 판정자는 그 출발지들 가운데서 고른다. 노드 이름은 역할 제목으로 보인다(값은 노드 id 그대로).
// 칸마다의 뜻은 칸 아래 줄이 아니라 칸의 툴팁(title)이 말한다.
function FunctionFields({ node, sources, titleOf, setNode }) {
  const decl = node.function || {}
  const spec = functionSpec(decl.name)
  if (!spec) return null
  const has = (key) => spec.args.includes(key)
  const put = (key, value) => setNode((n) => setFunctionArg(n, key, value))
  const fieldTitle = decl.name === 'pick' ? "The judge's output key that names the choice"
    : decl.name === 'release' ? "The judge's output key to check"
    : decl.name === 'collect' ? 'The list key to gather' : 'The output key to count'
  return (
    <>
      {has('selector') && (
        <Field label="Judge">
          <Sel value={decl.selector || ''} aria-label="Judge" title="The incoming node whose choice is followed" onChange={(v) => put('selector', v)}
            options={[
              ...(decl.selector && !sources.includes(decl.selector)
                ? [{ value: decl.selector, label: `${titleOf(decl.selector)} (not connected)` }] : []),
              ...(!decl.selector ? [{ value: '', label: '(pick a node)' }] : []),
              ...sources.map((s) => ({ value: s, label: titleOf(s) })),
            ]} />
        </Field>
      )}
      {has('field') && (
        <Field label="Field">
          <Text value={decl.field} placeholder="answer" spellCheck={false} aria-label="Field" title={fieldTitle}
            onChange={(v) => put('field', v.trim())} />
        </Field>
      )}
      {has('equals') && (
        <Field label="Release when">
          <Text value={decl.equals} placeholder="pass" spellCheck={false} aria-label="Release when" title="The value that lets the output through"
            onChange={(v) => put('equals', v.trim())} />
        </Field>
      )}
      {has('quorum') && (
        <Field label="Quorum">
          <Num value={decl.quorum} min={1} max={256} placeholder="majority" onChange={(v) => put('quorum', v)} />
        </Field>
      )}
      {has('separator') && (
        <Field label="Separator">
          <Text value={decl.separator} placeholder="blank line" onChange={(v) => put('separator', v)} />
        </Field>
      )}
      {has('labels') && (
        <Toggle value={!!decl.labels} label="Put the node name above each part"
          onChange={(v) => put('labels', v ? true : undefined)} />
      )}
      {has('unique') && (
        <Toggle value={decl.unique !== false} label="Keep each item once"
          onChange={(v) => put('unique', v ? undefined : false)} />
      )}
      {has('limit') && (
        <Field label="Limit">
          <Num value={decl.limit} min={1} max={256} placeholder="no limit" onChange={(v) => put('limit', v)} />
        </Field>
      )}
    </>
  )
}

// 에이전트 풀(D138) — 워커 템플릿에서 리더가 인스턴스마다 고를 수 있는 에이전트. 비우면 모든 인스턴스가 이 노드의 에이전트로
// 돈다. 로스터 밖의 값(카탈로그 모델 id)은 저장된 그대로 보여 주고 끌 수만 있다.
// Assign workers(D194) — Leader picks(기본, D138 그대로) · Nabla picks(`assign: "auto"` — 리더가 비운 하위작업을 배정기가 풀과 이 노드의
// 에이전트 가운데 근거로 고른다). 행의 표지 · 까닭은 서버가 계산한 칸을 그리기만 한다(lib/agentPick.js) — 까닭이 있어도 고를 수 있다(N4).
// 풀이 처음 생기면 그 템플릿을 띄우는 리더가 orchestrator 가 되므로 `onPoolStart` 가 리더의 기본값을 맞춘다(graphEdit.offWhenOrchestrating).
// 두 방식의 뜻은 칸 아래 글이 아니라 Assign workers 옵션의 툴팁이 말한다. 풀은 템플릿 토글 바로 아래(Advanced › Execution)에 선다.
const ASSIGN_OPTIONS = [
  { value: 'leader', label: 'Leader picks', title: 'The leader assigns one per subtask' },
  { value: 'auto', label: 'Nabla picks', title: "Nabla picks for subtasks the leader leaves open, from the pool and this node's agent" },
]
function PoolPicker({ node, roster, setNode, seat = 'headless', onPoolStart = null }) {
  const picked = new Set(node.pool || [])
  const auto = node.assign === 'auto'
  const toggle = (id) => {
    const starting = !(node.pool || []).length
    setNode((n) => {
      const s = new Set(n.pool || [])
      s.has(id) ? s.delete(id) : s.add(id)
      if (s.size) n.pool = [...s]
      else { delete n.pool; delete n.assign; delete n.prefer }
    })
    if (starting && onPoolStart) onPoolStart()
  }
  const others = [...picked].filter((id) => !roster.some((a) => a.id === id))
  return (
    <Field label="Agent pool" info="node.pool">
      <div data-testid="agent-pool">
        {roster.length === 0 && others.length === 0 && <div className="text-xs text-dim">No agents yet</div>}
        {roster.map((a) => {
          const badge = pickBadge(a, { taskKind: node.task_kind })
          const reason = auto && picked.has(a.id) ? pickReason(a, { autoWorker: true, seat }) : null
          return (
            <div key={a.id} data-agent-id={a.id}>
              <label className="flex items-center gap-2 text-xs py-0.5 text-ink">
                <span className="flex-1 min-w-0">{a.name || a.id}</span>
                {badge && <span className="text-dim" title={badge.tooltip} data-testid="recommended-badge">{badge.badge}</span>}
                <Switch checked={picked.has(a.id)} disabled={a.enabled === false && !picked.has(a.id)} onChange={() => toggle(a.id)} />
              </label>
              {reason && <div className="pb-0.5 text-xs text-mut" title={reason.all.join(' · ')} data-testid="pick-reason">{reason.line}</div>}
            </div>
          )
        })}
        {/* 로스터 밖의 값은 종류 꼬리표(`model`) 없이 id 만 - 무엇인지는 줄의 툴팁이 말한다 */}
        {others.map((id) => (
          <label key={id} className="flex items-center gap-2 text-xs py-0.5 text-mut" title="A model ID outside the agent list">
            <span className="font-mono flex-1 min-w-0">{id}</span>
            <Switch checked onChange={() => toggle(id)} />
          </label>
        ))}
      </div>
      {picked.size > 0 && (
        <div className="mt-2" data-testid="assign-workers">
          <Sel value={auto ? 'auto' : 'leader'} aria-label="Assign workers"
            onChange={(v) => setNode((n) => { if (v === 'auto') n.assign = 'auto'; else { delete n.assign; delete n.prefer } })}
            options={ASSIGN_OPTIONS} />
        </div>
      )}
    </Field>
  )
}

/* ── 블록 편집기 ────────────────────────────────────────────────── */
// 역할 md 픽커(S10) — 저장된 md 를 노드 `role_file` 로. 저장돼 있는데 목록에 없으면 Missing 으로 남긴다.
function RoleFilePicker({ value, onChange, prompts }) {
  const known = prompts.some((p) => p.name === value)
  return (
    <Sel value={value || ''} onChange={(v) => onChange(v || null)} aria-label="Role file"
      options={[
        { value: '', label: 'None' },
        ...(value && !known ? [{ value, label: `${value} (missing)` }] : []),
        ...prompts.map((p) => ({ value: p.name, label: p.title ? `${p.name} — ${p.title}` : p.name })),
      ]} />
  )
}

// 모델 메뉴 첫 줄 이름 — `Agent default (이름)`. 이름을 모르면(터미널 시작이 모델을 안 싣는 벤더 등) 이름 없이 `Agent default`.
const defaultLabel = (entry, submodel) => (submodel ? `Agent default (${submodelLabel(entry, submodel)})` : 'Agent default')

// 데스크탑(상속) 노드의 Model 절 — Model · Reasoning effort · 에이전트 안의 하위 에이전트. **비운 칸은 키를 지운다**:
// 엔진(S8)이 노드가 안 정한 값을 그 에이전트의 자기 설정으로 돌린다. 세부 모델은 `{id, submodel}` 로 통째 쓴다 —
// `composite.resolve_agents` 가 키 단위 setdefault 라 `submodel` 만 쓰면 `id` 없는 `model` 이 실행기까지 내려간다.
// 첫 옵션(비운 칸)은 실제로 무엇으로 도는지의 이름이다 — 평탄화(`default_model.fill`)와 같은 답(`nodeResolved`).
function DesktopModel({ node, agentDoc, entry, setNode }) {
  const choices = submodelChoices(entry)
  const sm = node.model?.submodel || ''
  // 비운 칸이 실제로 도는 것 — 모델은 노드가 아무것도 안 적었을 때, 강도는 노드의 모델 그대로 강도만 비웠을 때(평탄화와 같은 답)
  const unpicked = nodeResolved({ ...node, model: undefined, effort: undefined }, agentDoc, entry)
  const noEffort = nodeResolved({ ...node, effort: undefined }, agentDoc, entry)
  const terminal = (node.transport || agentDoc?.effective_transport) === 'pty'
  // 터미널로 도는데 그 벤더의 터미널 시작이 모델을 안 싣는 노드 — 어느 모델로 도는지 알 수 없다는 상태를 말하는 글이라 숨기지 않는다(ux02)
  const modelHint = terminal && unpicked.modelFrom === 'none' ? "Terminal start uses the CLI's own model" : ''
  // 노드가 모델을 안 적었으면 에이전트의 설정이 돈다 — 서버 게이트와 같은 판정(`nodeEfforts`, D144 후속)
  const effList = nodeEfforts(entry, node, agentDoc)
  const effOpts = [
    { value: '', label: firstEffortLabel(entry, noEffort) },
    ...effList.map((e) => ({
      value: e, label: effortOptionLabel(entry, e),
      title: e === dynamicWorkflowEffort(entry) ? dynamicWorkflowLabel(entry) : undefined,
    })),
    ...(node.effort && !effList.includes(node.effort)
      ? [{ value: node.effort, label: `${node.effort} (not supported by this model)` }] : []),
  ]
  return (
    <>
      <Field label="Model" hint={modelHint}>
        {choices.length === 0
          ? <div className="text-xs text-dim py-1">{unpicked.submodel ? defaultLabel(entry, unpicked.submodel) : 'This agent picks its own model'}</div>
          : <Sel value={choices.includes(sm) ? sm : ''} aria-label="Model"
              onChange={(v) => setNode((n) => {
                if (v) n.model = { id: agentDoc.engine?.model_id || agentDoc.id, submodel: v }
                else delete n.model
              })}
              options={[
                { value: '', label: firstModelLabel(entry, unpicked) },
                ...(sm && !choices.includes(sm) ? [{ value: sm, label: `${sm} (not in the list)` }] : []),
                ...choices.map((s) => submodelOption(entry, agentDoc, s, node.task_kind)),
              ]} />}
      </Field>
      <Field label="Reasoning effort" info="node.effort" hint={effList.length ? '' : 'not supported by this model'}>
        <Sel value={node.effort || ''} aria-label="Reasoning effort" onChange={(v) => setNode((n) => { v ? (n.effort = v) : delete n.effort })}
          options={effOpts} />
      </Field>
      <FanoutFields node={node} entry={entry} setNode={setNode} />
    </>
  )
}

const emptyServer = () => ({ name: '', kind: 'command', command: '', url: '' })

// API 가족(S13)의 Model — 데이터는 노드 필드 그대로(model {id, submodel}) — 그래프 노드가 아니다. 첫 줄은 에이전트가 쓰는 모델의 이름이다.
function ApiModel({ node, agentDoc, entry, setNode }) {
  const choices = submodelChoices(entry)
  const sm = node.model?.submodel || ''
  const own = nodeResolved({ ...node, model: undefined, effort: undefined }, agentDoc, entry).submodel || entry?.api?.model || agentDoc?.engine?.model || ''
  return (
    <Field label="Model">
      <div data-testid="api-model">
        {/* 노드가 적은 모델은 목록에서 빠졌어도(은퇴 등) 지금 값으로 보인다 - 에이전트의 기본으로 바뀐 것처럼 보이지 않게 */}
        {choices.length === 0 && !sm
          ? <div className="text-xs text-dim py-1">{own ? defaultLabel(entry, own) : 'The agent uses its own model'}</div>
          : <Sel value={sm} aria-label="Model"
              onChange={(v) => setNode((n) => {
                if (v) n.model = { id: agentDoc.engine?.model_id || agentDoc.id, submodel: v }
                else delete n.model
              })}
              options={[
                { value: '', label: defaultLabel(entry, own) },
                ...(sm && !choices.includes(sm) ? [{ value: sm, label: `${sm} (not in the list)` }] : []),
                ...choices.map((s) => submodelOption(entry, agentDoc, s, node.task_kind)),
              ]} />}
      </div>
    </Field>
  )
}

// API 가족의 Memory — memory + memory_window. 셋 값(설계 회차 2): ''(키 없음 = 러너 기본 켜짐) · session · stateless. 배지(sessionEnabled)와 같은 말을 한다.
function ApiMemory({ node, setNode }) {
  return (
    <Field label="Memory" info="node.api_memory">
      <div className="grid grid-cols-2 gap-2">
        <div data-testid="api-memory">
          <Sel value={node.memory || ''} aria-label="Memory"
            onChange={(v) => setNode((n) => {
              if (v === 'session') n.memory = 'session'
              else if (v === 'stateless') { n.memory = 'stateless'; delete n.memory_window }
              else delete n.memory                       // 기본(켜짐)으로 되돌려도 사용자가 둔 창 값은 남긴다(설계 회차 3)
            })}
            options={[
              { value: '', label: 'Default' },
              { value: 'session', label: 'Remember recent turns' },
              { value: 'stateless', label: 'Start fresh each call' },
            ]} />
        </div>
        {sessionEnabled(node) && (
          <div data-testid="api-memory-window" title="How many recent turns to attach (1-50, default 5)">
            <Num value={node.memory_window} placeholder="5" min={1} max={50} aria-label="Turns to remember"
              onChange={(v) => setNode((n) => {
                if (v === undefined || !Number.isFinite(v)) delete n.memory_window
                else n.memory_window = Math.min(50, Math.max(1, Math.round(v)))
              })} />
          </div>
        )}
      </div>
    </Field>
  )
}

// API 가족의 Tools — 등록된 MCP 서버를 노드가 부를 수 있게 고른다. 서버는 보통 Repository 의 Bundle 을 붙여 들인다 — 여기서 직접 더하는 폼은 이름과
// 명령(또는 주소) 둘뿐이다. 서버의 id 는 이름에서 짓고 겹치면 접미를 붙이며(lib/serverId.js), 서버를 만드는 호출은 만들기 전용이라 남의 서버를 덮지 않는다.
// Tools 탭은 되살리지 않는다(D108 — 픽커는 인스펙터 안).
const SERVER_KINDS = [{ value: 'command', label: 'Local command' }, { value: 'url', label: 'Web address' }]
function ApiTools({ node, setNode }) {
  const [servers, setServers] = useState(null)
  const [adding, setAdding] = useState(false)
  const [draft, setDraft] = useState(emptyServer)
  const [err, setErr] = useState('')
  useEffect(() => {
    // 새로 저장한 목록을 이전 조회가 덮지 않게 하고, 연결을 확인 중인 동안만 다시 읽는다.
    if (servers && !servers.some((s) => s.checking)) return
    const request = new AbortController()
    const read = () => api.mcpServers(request.signal)
      .then((rows) => { if (!request.signal.aborted) setServers(rows) })
      .catch(() => { if (!request.signal.aborted && !servers) setServers([]) })
    const timer = servers ? setTimeout(read, 500) : null
    if (!servers) read()
    return () => { clearTimeout(timer); request.abort() }
  }, [servers])
  const picked = new Set(node.mcp || [])
  const toggle = (id) => setNode((n) => {
    const s = new Set(n.mcp || [])
    s.has(id) ? s.delete(id) : s.add(id)
    s.size ? (n.mcp = [...s]) : delete n.mcp
  })
  const web = draft.kind === 'url'
  const ready = !!draft.name.trim() && !!(web ? draft.url : draft.command).trim()
  const addServer = async () => {
    setErr('')
    try {
      const body = { name: draft.name.trim(), transport: web ? 'http' : 'stdio' }
      if (web) body.url = draft.url.trim()
      else [body.command, body.args] = splitCommand(draft.command)
      const { id, servers: rows } = await createServer(body, (servers || []).map((s) => s.id))
      setServers(rows ?? await api.mcpServers())
      setAdding(false); setDraft(emptyServer())
      if (!picked.has(id)) toggle(id)                  // 노드가 이미 가리키던(목록에서 사라진) 같은 id 면 체크가 풀리지 않게
    } catch (e) { setErr(e.status === 409 ? { line: 'That name is taken', detail: e.message } : studioError(e, { doing: 'add the server' })) }
  }
  return (
    <Field label="Tools" info="node.tools">
      <div data-testid="api-tools">
        {servers === null && <div className="text-xs text-dim">Loading…</div>}
        {servers !== null && servers.length === 0 && <div className="text-xs text-dim">No tool servers yet</div>}
        {/* 줄은 서버 이름과 스위치뿐이다 - 닿는 길(Web · Local)과 못 쓰는 까닭은 줄의 툴팁에 있다 */}
        {(servers || []).map((s) => (
          <label key={s.id} className={`flex items-center gap-2 text-xs py-0.5 ${s.connectable === false ? 'text-dim' : 'text-ink'}`}
            title={[s.transport === 'http' ? 'Web' : 'Local', s.reason].filter(Boolean).join(' · ')}>
            <span className="flex-1 min-w-0">{s.name || s.id}</span>
            <Switch checked={picked.has(s.id)} onChange={() => toggle(s.id)} />
          </label>
        ))}
        {!adding ? (
          <button onClick={() => setAdding(true)} className="btn-secondary btn-sm mt-1" data-testid="api-tools-add">Add server</button>
        ) : (
          <div className="mt-1.5 space-y-1.5" data-testid="api-tools-form">
            <input className="input" aria-label="Server name" placeholder="Server name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            <div role="radiogroup" aria-label="How to reach the server" className="flex gap-3 text-xs text-mut">
              {SERVER_KINDS.map((k) => (
                <label key={k.value} className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input type="radio" name="server-kind" checked={draft.kind === k.value} onChange={() => setDraft({ ...draft, kind: k.value })} />{k.label}
                </label>
              ))}
            </div>
            {/* 칸 아래 설명 줄은 두지 않는다 - 주소 칸은 자리표시가 꼴(https://)을, 명령 칸은 툴팁이 뜻을 말한다 */}
            {web
              ? <input className="input" aria-label="Web address" placeholder="https://" value={draft.url} onChange={(e) => setDraft({ ...draft, url: e.target.value })} />
              : <input className="input" aria-label="Command" placeholder="Command" title="The program that starts the server, with its options"
                  value={draft.command} onChange={(e) => setDraft({ ...draft, command: e.target.value })} />}
            <StudioError error={err} />
            <div className="flex gap-1.5">
              <button onClick={addServer} disabled={!ready} className="btn-primary btn-sm">Save server</button>
              <button onClick={() => { setAdding(false); setErr('') }} className="btn-secondary btn-sm">Cancel</button>
            </div>
          </div>
        )}
      </div>
    </Field>
  )
}

// 에이전트 요약 한 줄 — Agent Hub 의 카드와 같은 글(모델, 없거나 이름과 같으면 도는 곳) · 강도. 권한이 이 에이전트에 닿지 않으면(`unenforced`) 꼬리로 말한다 — 상태를 말하는 글이라 숨기지 않는다.
function agentSummary(a, models) {
  return [runsLine(a, agentRuns(a, models)), a.harness?.effort && a.harness.effort + ' effort', a.capabilities?.permission === 'unenforced' && 'permission not enforced'].filter(Boolean).join(' · ')
}

// 이 노드의 Advanced 에서 기본값이 아닌 칸 수 — 접힌 머리의 `· N set` 이다(Output · Execution · Model 셋을 함께 센다). 가족에 없는 칸의 키는 세지 않는다.
// 감독자 토글(dispatch)과 에이전트 풀도 Advanced 안에 있으므로 센다 — 켜 둔 것이 접힌 머리에서 보여야 한다.
function setCount(node, family) {
  const has = (k) => node[k] !== undefined && node[k] !== null && node[k] !== ''
  return [
    node.output_contract === 'structured_json', has('display_field'),
    family === 'api' ? (has('memory') || has('memory_window')) : node.memory === 'session',
    has('timeout_seconds'), has('transport'), has('session_scope'), has('workspace'), has('permission'), has('network'), !!node.is_template,
    !!node.dispatch, !!node.is_template && (node.pool || []).length > 0,
    family === 'api' && (node.mcp || []).length > 0,
    family !== 'raw' && !!node.model?.submodel, has('effort'), has('dynamic_workflow'), Object.keys(node.fanout_limits || {}).length > 0,
  ].filter(Boolean).length
}

// 최종 노드 지정 — Advanced 안(에이전트 노드는 Output 묶음, 함수 · 중첩 팀 노드는 Node ID 위)의 조용한 한 줄. 이미 최종이면 단추 대신 그 상태를 흐린 글로 말한다.
// 구조 설정으로 안 가도 여기서 지정한다. 분기 팀(final_outputs 가 있는 팀)에서 직접 대입하면
// "final_output … missing from the final_outputs list" 로 저장이 막혔다 — 호출부가 assignFinalOutput 을 쓴다(D118 감사 F-4).
function FinalOutputRow({ isFinal, onPick }) {
  return isFinal ? (
    <div className="mb-2.5 text-xs text-dim">Final output node</div>
  ) : (
    <button type="button" onClick={onPick} className="btn-secondary btn-sm btn-solo mb-2.5">Set this node as the final output</button>
  )
}

// 노드 id — Advanced 맨 아래. Enter 가 확정하고 Esc 가 되돌린다. 포커스를 잃어도 이름은 바뀌지 않는다(치던 글은 그대로 두고 힌트가 말한다).
// 점과 우물정자는 펼친 인스턴스 id 의 표기라 칠 수 없다 — 잘못 친 뒤에만 오류 줄이 선다.
function NodeIdField({ nodeId, draft, setDraft, err, setErr, onCommit }) {
  const bad = /[.#]/.test(draft) ? "A node ID cannot contain '.' or '#'" : ''
  const pending = draft.trim() !== nodeId
  return (
    <Field label="Node ID">
      <input className="input font-mono" aria-label="Node ID" value={draft} spellCheck={false}
        onChange={(e) => { setDraft(e.target.value); if (err) setErr('') }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); if (!bad) onCommit() }
          else if (e.key === 'Escape') { e.preventDefault(); setDraft(nodeId); setErr('') }
        }} />
      {(bad || err) ? <div role="alert" className="text-xs text-err mt-1">{bad || err}</div>
        : pending ? <div className="text-xs text-dim mt-1">Press Enter to apply, Esc to cancel</div> : null}
    </Field>
  )
}

export function NodeEditor({ working, onChange, nodeId, registry, refreshRegistry, runDetail,
                             onDeselect, onRename, structures = [],
                             onOpenOrg = null,
                             // 사람이 최종 노드를 직접 골랐다는 신호 — Build 는 그 뒤로 최종 노드를 사슬 끝으로 옮기지 않는다
                             onPickFinal = null,
                             // `Edit agent` — Agent Hub 의 그 에이전트 상세를 연다(StructureEditor 가 탭 전환과 신호를 맡는다). 없으면 단추도 없다
                             onEditAgent = null,
                             // 실행 관전(수정 루프 2) — 실행이 있으면 편집 패널 **위**에 "현재 상황"이 먼저 선다
                             runEvents = [], runId = null, runLive = false }) {
  const node = working.graph.nodes.find((n) => n.id === nodeId)
  const [idDraft, setIdDraft] = useState(nodeId)
  const [idErr, setIdErr] = useState('')     // 이름 충돌 — alert 대신 칸 아래 한 줄
  // 이름을 바꿔도 이 패널은 다시 그려지지 않는다(부모의 key 가 같은 노드에 머문다) — Node ID 칸만 새 id 를 따라간다
  useEffect(() => { setIdDraft(nodeId); setIdErr('') }, [nodeId])
  const { askConfirm, askEl } = useAsk()      // 삭제 확인 — 브라우저 confirm 대신
  // 번들로 들어와 꺼진 모델의 검토 창(V2-S-5) — 조기 return 들보다 위에 둔다(훅 순서). 방금 켠 id 는 목록을 다시 읽기
  // 전에도 경고를 걷는다(목록 읽기는 가용성을 재느라 수 초 걸릴 수 있다).
  const [reviewModel, setReviewModel] = useState(null)
  const [justEnabled, setJustEnabled] = useState(null)
  const liveSection = (runEvents.length || runDetail?.node_states)
    ? <LiveSection nodeId={nodeId} events={runEvents} runDetail={runDetail} runId={runId} live={runLive} roster={registry?.roster || []} structure={working} />
    : null
  // 고른 에이전트가 실제로 무엇을 주는지 한 줄로 — 안 보이면 "왜 모델 칸이 사라졌나"가 된다.
  const agentDoc = (registry.roster || []).find((a) => a.id === node?.agent_ref) || null
  // orchestrator 자리(D194) — 감독자 · 풀 리더. 고르기 행의 표지와 자격 한 줄이 이 자리로 갈린다(판정은 lib/graph.js 한 곳)
  const orchRole = node ? (orchestratorRoles(working.graph.nodes || [], working.graph.edges || []).get(nodeId) || null) : null
  const slot = { orchestrator: orchRole, taskKind: node?.task_kind || null }
  const ownFit = orchRole && agentDoc ? pickReason(agentDoc, slot) : null
  // 프로브 전이라 한 번 묻기 argv 가 없는 편 — 터미널에서만 돈다(D110).
  const isUnmeasured = (aid) => {
    const a = (registry.roster || []).find((x) => x.id === aid)
    return !!a && a.surface === 'pty' && !a.engine?.headless
  }
  const unmeasuredAgent = isUnmeasured(node?.agent_ref)
  // 에이전트가 아직 없는 노드는 목록을 열어 둔다 — 빈 구조를 열었을 때 다음에 뭘 해야
  // 하는지가 화면에 있어야 한다("토글을 눌러야 뜬다"를 모르면 빈 칸으로 보인다).
  const [agentOpen, setAgentOpen] = useState(() => !node?.agent_ref && !node?.model?.id)
  const [customSm, setCustomSm] = useState(() => {
    const sm = node?.model?.submodel
    if (!sm) return false
    const ent = registry.models.find((m) => m.id === node?.model?.id)
    return !(ent?.submodels || []).includes(sm)
  })
  // ⚠️ 훅은 전부 조기 return(아래 `if (!node)`, kind 분기) **위**에 있어야 한다:
  // 같은 인스턴스가 다른 kind 로 전환될 때 훅 개수가 바뀌면 React 가 트리를 통째 언마운트한다.
  const prompts = usePrompts()                         // 역할 md 목록(S10) — 조기 return 위
  if (!node) return null

  // opts 는 그대로 부모(StructureEditor.applyChange)로 넘어간다 — 지금은 {revalidate} 하나.
  // 함수형 갱신이다 — await 뒤에 부르는 자리(MCP 서버 저장 뒤 체크, md 파일 읽기)가 렌더 때의 working 을 복제하면 그
  // 사이의 편집이 되돌아갔다(D118 감사 F-15). 노드는 index 가 아니라 id 로 찾는다. fn 은 복제본만 고치는 순수 함수여야
  // 한다(StrictMode 가 갱신 함수를 두 번 부른다).
  const set = (fn, opts) => onChange((w) => { const c = clone(w); fn(c); return c }, opts)
  const setNode = (fn) => set((c) => { const n = c.graph.nodes.find((x) => x.id === nodeId); if (n) fn(n) })
  // 이 노드를 최종으로 — 사람이 직접 고른 것이라 부모에 알린다(그 뒤로 최종이 사슬 끝을 따라가지 않는다)
  const pickFinal = () => { set((c) => assignFinalOutput(c, nodeId)); onPickFinal && onPickFinal() }
  const roster = registry.roster || []
  // 역할 제목 — 캔버스 카드와 같은 말(`role.title`, 없으면 id 를 사람 말로). 비우면 키를 지운다
  const setTitle = (title) => setNode((n) => {
    const r = { ...(n.role || {}) }
    if (title) r.title = title; else delete r.title
    if (Object.keys(r).length) n.role = r; else delete n.role
  })
  const titleProps = { title: node.role?.title, placeholder: nodeIdName(nodeId, roster.find((a) => a.id === node.agent_ref)), onTitle: setTitle }

  // 에이전트를 고르면 그 에이전트가 갖는 칸은 노드에서 비운다 — 남겨 두면 노드가 이겨서
  // 로스터를 고쳐도 이 노드만 안 따라온다(validator 가 경고한다, D95).
  const pickAgent = (aid) => setNode((n) => {
    if (!aid) {
      delete n.agent_ref
      if (!n.model) n.model = { id: 'claude-code' }
      return
    }
    n.agent_ref = aid
    delete n.model; delete n.fallback_models; delete n.soul
    delete n.effort; delete n.raw; delete n.mcp
    // 끄기(`"off"`)는 남긴다(D131) — 그 값은 에이전트의 능력이 아니라 **이 자리의 역할**(판정·취합은 그 안에서 또 팬아웃하지
    // 않는다)이다. 켜는 값은 모델마다 뜻이 달라 에이전트를 바꾸면 비운다.
    if (n.dynamic_workflow !== 'off') delete n.dynamic_workflow
    // 미측정 에이전트(자동 등록이 `surface: pty` 로 들인 편, D110)는 한 번 묻기 argv 가
    // 없다. 기본 전송로(headless)로 두면 validator 가 저장을 막으므로, 고르는 순간
    // 갈 수 있는 길로 세팅한다 — 사용자가 에러를 읽고 스스로 고치게 두지 않는다.
    if (isUnmeasured(aid)) n.transport = 'pty'
  })

  // 이름 바꾸기는 Enter 에서만 일어난다. 연결 · 그룹 · inputs · 최종 답변 · 판정 노드를 가리키는 곳을 모두 따라 쓴다.
  const commitRename = () => {
    const nid = idDraft.trim()
    if (!nid || nid === nodeId) { setIdDraft(nodeId); return }
    if (working.graph.nodes.some((n) => n.id === nid)) { setIdErr(`A node named '${nid}' already exists`); return }
    setIdErr('')
    set((c) => {
      const me = c.graph.nodes.find((x) => x.id === nodeId)
      if (!me) return
      me.id = nid
      for (const e of c.graph.edges || []) {
        if (e.from === nodeId) e.from = nid
        if (e.to === nodeId) e.to = nid
      }
      for (const g of c.graph.parallel_groups || []) g.nodes = g.nodes.map((x) => (x === nodeId ? nid : x))
      if (c.graph.final_output === nodeId) c.graph.final_output = nid
      if (Array.isArray(c.graph.final_outputs))
        c.graph.final_outputs = c.graph.final_outputs.map((x) => (x === nodeId ? nid : x))
      for (const n of c.graph.nodes) if (n.inputs) n.inputs = n.inputs.map((x) => (x === nodeId ? nid : x))
      // 결정론 노드(D132)의 `pick` 은 판정 노드를 이름으로 가리킨다 — 이름이 바뀌면 같이 바꾼다
      for (const n of c.graph.nodes) if (n.function?.selector === nodeId) n.function = { ...n.function, selector: nid }
      // 동적 팀(D644)의 지휘자 칸도 노드 id 로 멤버를 가리킨다
      renameMember(c, nodeId, nid)
    })
    onRename && onRename(nid)  // 부모 선택 상태 동기화(패널이 빈 화면 되는 것 방지)
  }
  const idField = <NodeIdField nodeId={nodeId} draft={idDraft} setDraft={setIdDraft} err={idErr} setErr={setIdErr} onCommit={commitRename} />

  const deleteNode = async () => {
    // 줄기에 안 붙은 블록은 지워도 남는 그래프가 그대로 — 확인창도 재검증도 걸지 않는다
    // (StructureEditor.deleteNodes 와 같은 규칙, lib/graph.isNodeLinked 가 단일 출처).
    const linked = isNodeLinked(working.graph, nodeId)
    if (linked && !(await askConfirm(`Delete node '${nodeId}'?`, { hint: 'Its edges go too.', confirmLabel: 'Delete', danger: true }))) return
    // 연결·그룹·inputs·최종답변 정리 — Build 의 다중 삭제와 같은 한 벌(lib/graphEdit.js, V2-F-16)
    set((c) => { removeNodes(c.graph, [nodeId]); forgetMembers(c, [nodeId]) }, { revalidate: linked })
    onDeselect()
  }

  /* ── 옛 패턴 노드 — 패턴(기법) 블록은 2026-10-11 에 걷혔다(백엔드가 저장 · 실행을 거절한다). 옛 저장 팀을 열면 고칠 칸 없이
     읽기 전용 안내와 머리의 지우기(휴지통)만 둔다 - 안내 상자에 같은 지우기 단추를 또 두지 않는다. 옛 이름 component 도 같이 받는다(isMethodKind) ── */
  if (isMethodKind(node.kind)) {
    return (
      <div className="p-4" data-testid="legacy-pattern-node">
        <PanelHeader title="Pattern node"
          onClose={onDeselect} onDelete={deleteNode} deleteTitle="Delete node (with edges)" />
        {askEl}
        {liveSection}
        <Notice tone="err" className="mb-3" title="Pattern nodes are no longer supported." />
      </div>
    )
  }

  /* ── 결정론 노드 전용 패널(D132) — 모델이 아니라 코드가 도는 자리. 고를 것은 함수와 그 인자뿐이다 ── */
  if (isFunctionNode(node)) {
    const fnSpec = functionSpec(node.function?.name)
    const sources = functionSources(working.graph, nodeId)
    const titleOf = (id) => roleTitle(working.graph.nodes.find((n) => n.id === id) || { id }, roster)
    return (
      <div className="p-4" data-testid="function-panel">
        <NodeHeader face={<NodeFace node={node} size={FACE} />} {...titleProps} caption="Function node" info="node.function_kind"
          onClose={onDeselect} onDelete={deleteNode} deleteTitle="Delete node (with edges)" />
        {askEl}
        {liveSection}

        <Field label={<>Function{fnSpec && <InfoTip label="Function" className="ml-1" text={`${fnSpec.detail} Output: ${fnSpec.output}.`} />}</>}>
          <Sel value={node.function?.name || ''} aria-label="Function"
            onChange={(v) => setNode((n) => switchFunction(n, v, sources))}
            options={[
              ...(node.function?.name && !fnSpec
                ? [{ value: node.function.name, label: `(unknown function) ${node.function.name}` }] : []),
              ...FUNCTIONS.map((f) => ({ value: f.name, label: `${f.label} — ${f.summary}` })),
            ]} />
        </Field>

        {fnSpec ? (
          <FunctionFields node={node} sources={sources} titleOf={titleOf} setNode={setNode} />
        ) : (
          <Notice tone="err" className="mb-2" title="Unknown function">Pick one from the list.</Notice>
        )}

        <SubHead>Reads</SubHead>
        {sources.length ? (
          <div className="text-xs text-mut leading-relaxed mb-2" data-testid="function-sources">
            {sources.map(titleOf).join(' · ')}
          </div>
        ) : (
          <Notice tone="warn" className="mb-2" title="Nothing is connected">Draw an edge from each node this function should read.</Notice>
        )}

        <Details title="Advanced">
          <FinalOutputRow isFinal={working.graph.final_output === nodeId} onPick={pickFinal} />
          {idField}
        </Details>
      </div>
    )
  }

  /* ── 조직 블록 전용 패널(D26) — 다른 조직 전체를 이 블록 하나로 실행 ── */
  if (node.kind === 'org') {
    const refStruct = structures.find((s) => s.meta.id === node.org_ref)
    return (
      <div className="p-4">
        <NodeHeader face={<NodeFace node={node} size={FACE} />} fixedTitle={refStruct ? displayName(refStruct.meta.name) : 'Nested team'}
          caption="Nested team node"
          onClose={onDeselect} onDelete={deleteNode} deleteTitle="Delete node (with edges)" />
        {askEl}
        {liveSection}

        <Field label="Referenced team">
          <Sel value={node.org_ref || ''} aria-label="Referenced team"
            onChange={(v) => setNode((n) => { n.org_ref = v })}
            options={[
              ...(node.org_ref && !refStruct
                ? [{ value: node.org_ref, label: `(missing reference) ${node.org_ref}`, disabled: false }] : []),
              ...structures
                .filter((s) => s.meta.id !== working.meta.id)
                .map((s) => ({ value: s.meta.id,
                               label: `${displayName(s.meta.name)} · ${(s.graph?.nodes || []).length} nodes` })),
            ]} />
        </Field>

        {/* 미리보기 아래 요약 줄(이름 · 노드 수 · 상태)은 걷었다 - 이름은 머리에, 노드 수는 위 메뉴의 항목에 있다 */}
        {refStruct ? (
          <>
            <MiniPreview graph={refStruct.graph} finalOutput={refStruct.graph?.final_output} />
            {onOpenOrg && (
              <button onClick={() => onOpenOrg(node.org_ref)}
                className="btn-secondary btn-solo w-full mt-1.5 mb-2">Open team</button>
            )}
          </>
        ) : (
          <Notice tone="err" className="mb-2" title="Referenced team is missing">Deleted, or not saved yet.</Notice>
        )}

        <Field label="Briefing">
          <Area value={node.role_prompt} rows={3} aria-label="Briefing"
            onChange={(v) => setNode((n) => { if (v) n.role_prompt = v; else delete n.role_prompt })} />
        </Field>

        <Details title="Advanced">
          <FinalOutputRow isFinal={working.graph.final_output === nodeId} onPick={pickFinal} />
          {idField}
        </Details>
      </div>
    )
  }

  // 모델/서브모델
  const modelVal = node.model?.id ? 'id:' + node.model.id : 'tier:' + node.model?.tier
  const entry = registry.models.find((m) => m.id === node.model?.id)
  const subOpts = entry?.submodels || []
  const smVal = node.model?.submodel || ''
  // submodel 미지정이면 **실제로 도는 모델**을 선택된 것처럼 표시 — '(기본)' 빈 옵션은 두지 않음.
  // subOpts[0] 을 쓰면 claude-api 노드가 목록 첫 항목(claude-fable-5-1)으로 보이는데 실행은 api.model(claude-sonnet-5)로 간다.
  const smEff = smVal || defaultModelName(entry)
  const smIsCustom = !!smVal && !subOpts.includes(smVal)
  // 비운 노드가 도는 기본 모델이 목록에 없으면(은퇴한 모델뿐인 행) 지금 값으로만 보인다 - 목록의 첫 항목이 고른 것처럼 보이지 않게
  const smUnlisted = !smVal && !!smEff && !subOpts.includes(smEff)
  // 모델 셀렉트는 구독(CLI)/키(API) optgroup 으로 그룹핑 — 별도 필터 탭 없이 한 목록에서 고름(세로 공간 절약).
  // 연결된 모델만 노출(+ 현재 선택값은 미가용이어도 유지) — lib/models.js 정책
  const pickable = connectedModels(registry.models, node.model?.id)
  const modelGroups = [
    { group: 'Subscription agents', options: pickable.filter((m) => (m.interface || 'cli') === 'cli').map(modelOption) },
    { group: 'API models', options: pickable.filter((m) => m.interface === 'api').map(modelOption) },
  ].filter((g) => g.options.length)
  // effort — 지원 값·이름이 모델(·submodel)마다 다름(registry efforts/submodel_efforts, D29 후속). 기준은 서버 게이트와 같은
  // 규칙이다(`nodeEfforts` — 격리면 카탈로그가 실제로 돌리는 기본이고, 표시용 smEff 처럼 목록의 첫 항목으로 떨어지지 않는다, D144 후속)
  const effList = nodeEfforts(entry, node, agentDoc)
  const effOpts = [
    // 비우면 강도를 안 보낸다 — raw · 격리 노드에는 카탈로그 기본 강도를 얹지 않는다(출하 프리셋의 raw 노드 행동이 바뀌지 않게)
    { value: '', label: firstEffortLabel(entry, { effort: '' }) },
    // 동적 워크플로 값은 ⚡ 로 구분 — 강도가 아니라 실행 방식이라 옆 값들과 성격이 다르다
    ...effList.map((e) => ({
      value: e, label: effortOptionLabel(entry, e),
      title: e === dynamicWorkflowEffort(entry) ? dynamicWorkflowLabel(entry) : undefined,
    })),
    ...(node.effort && !effList.includes(node.effort)
      ? [{ value: node.effort, label: `${node.effort} (not supported by this model)` }] : []),
  ]

  const execs = (runDetail?.node_executions || []).filter((e) => e.node === nodeId || e.node.split('#')[0] === nodeId)
  // 가족(S10) — 로스터 응답의 파생 칸(`effective_harness_mode`)으로 판정한다. 데스크탑(상속)은 드러내고 격리는 지금 화면.
  const family = familyOf(node, agentDoc)
  const agentEntry = agentDoc ? registry.models.find((m) => m.id === (agentDoc.engine?.model_id || agentDoc.id)) : null
  // 빈 슬롯(M3A) — 패턴을 펼쳐 놓고 아직 에이전트를 안 붙인 노드. 배정이 첫 일이다.
  const unassigned = isUnassigned(node)
  const isHuman = node.kind === 'human'
  // 검토 전이라 꺼진 모델 — 번들로 들어왔거나(V2-S-5) 하네스 카탈로그의 실측 argv 를 확인 없이 들였거나(로스터 가져오기, 2026-09-27).
  // 노드가 모델을 직접 가리키든 에이전트를 거쳐 가리키든. 이 노드가 그 이유로 돌지 못한다는 것과, 명령을 보고 켜는 길을 여기서 준다
  // (가져온 팀을 여는 사람이 가장 먼저 닿는 자리다). testid 는 옛 이름 그대로다 — 스펙이 그 이름으로 찾는다.
  const reviewEntry = [entry, agentEntry].find((m) => isReviewDisabled(m) && m.id !== justEnabled) || null
  const changedCount = setCount(node, family)
  const raw = family === 'raw'
  // Run mode 의 첫 옵션은 이 에이전트가 기본으로 도는 길의 이름이다 — 저장은 여전히 비운다(키 없음)
  const defaultMode = effectiveTransport({}, agentDoc) === 'pty' ? 'Terminal' : 'Background'
  const agentName = agentDoc ? (agentDoc.name || agentDoc.id) : node.agent_ref ? 'Missing agent' : unassigned ? 'Choose an agent' : 'Model only'
  const agentLine = agentDoc ? agentSummary(agentDoc, registry.models) : (!node.agent_ref && node.model?.id ? submodelLabel(entry, node.model.submodel) || nameFromId(node.model.id) : '')
  const fieldNames = rowsOf(node.output_schema).map((r) => r.name).filter(Boolean)       // 답으로 보일 칸의 선택지
  // 감독자 토글이 설 자리 — 조건 엣지가 나가는 노드(이미 켠 노드는 엣지가 바뀌어도 끌 수 있게 남는다). 워커 템플릿에는 없다
  // 풀로 도는 팀(동적 팀 · 스웜)은 누가 언제 일할지를 엔진이 정한다 — 최종 출력 · 감독자 · 워커 템플릿 칸은 뜻이 없다(이미 켜 둔 것은 끌 수 있게 남는다)
  const pool = isPool(working)
  const dispatchShown = !node.is_template && (!!node.dispatch || !pool
    && (working.graph.edges || []).some((ed) => ed.from === nodeId && ed.condition && !ed.spawn))

  const outputGroup = (
    <Group title="Output" testId="advanced-output">
      {!pool && <FinalOutputRow isFinal={working.graph.final_output === nodeId} onPick={pickFinal} />}
      <Field label="Output format" info="node.output_format">
        <Sel value={node.output_contract || 'prose'} aria-label="Output format" onChange={(v) => setNode((n) => (n.output_contract = v))}
          options={[{ value: 'prose', label: 'Prose' }, { value: 'structured_json', label: 'JSON' }]} />
      </Field>
      {node.output_contract === 'structured_json' && (
        <>
          <Field label="Output fields" info="node.output_fields">
            <OutputFieldsEditor schema={node.output_schema} onChange={(s) => setNode((n) => { n.output_schema = s })} />
          </Field>
          <Field label="Field to show as the answer" info="node.display_field">
            <Sel value={node.display_field || ''} aria-label="Field to show as the answer" onChange={(v) => setNode((n) => (n.display_field = v || null))}
              options={[
                { value: '', label: 'Automatic' },
                ...(node.display_field && !fieldNames.includes(node.display_field) ? [{ value: node.display_field, label: `${node.display_field} (not a field)` }] : []),
                ...fieldNames.map((name) => ({ value: name, label: name })),
              ]} />
          </Field>
        </>
      )}
    </Group>
  )

  const executionGroup = (
    // 칸은 한 줄에 하나다 — `Agent default (Terminal)` 같은 첫 옵션 이름이 두 칸 격자에서는 잘리고, 인스펙터 폭은 320 ~ 560px 로 끌어 바뀐다.
    <Group title="Execution" testId="advanced-execution">
      {/* API 가족은 아래 ApiMemory 가 같은 칸을 그린다(S13) — 두 자리면 갈라진다 */}
      {family !== 'api' && (
        <Field label="Conversation memory" info="node.memory">
          <Sel value={node.memory || 'stateless'} aria-label="Conversation memory" onChange={(v) => setNode((n) => (n.memory = v))}
            options={[{ value: 'stateless', label: 'Start fresh each call' }, { value: 'session', label: 'Remember across calls' }]} />
        </Field>
      )}
      {family === 'api' && <ApiMemory node={node} setNode={setNode} />}
      <Field label="Timeout (seconds)">
        <Num value={node.timeout_seconds} onChange={(v) => setNode((n) => (n.timeout_seconds = v))} placeholder="1800" aria-label="Timeout (seconds)" />
      </Field>
      {/* 실행 방식 · 세션 · 작업 폴더(M2 계약) — 기본값이면 키를 안 남긴다(스키마 표면 최소). 저장 값은 pty / headless 그대로다. */}
      <Field label="Run mode" info="node.run_mode" hint={unmeasuredAgent ? 'Unmeasured — runs in a terminal until you probe it' : ''}>
        <Sel value={node.transport || (node.agent_ref ? '' : 'headless')} aria-label="Run mode"
          // agent_ref 노드는 Background 를 골라도 키를 **남긴다**(S9) — 지우면 평탄화가 로스터 기본(데스크탑 에이전트는
          // 터미널)을 심어 사용자의 선택이 실행에서 뒤집힌다. raw 모델 노드만 "기본값이면 키를 안 남긴다".
          onChange={(v) => setNode((n) => {
            if (v === '') delete n.transport
            else if (v === 'headless' && !n.agent_ref) delete n.transport
            else n.transport = v
          })}
          options={[
            ...(node.agent_ref ? [{ value: '', label: `Agent default (${defaultMode})` }] : []),
            { value: 'headless', label: 'Background' },
            { value: 'pty', label: 'Terminal' },
          ]} />
      </Field>
      <Field label="Session" info="node.session">
        <Sel value={node.session_scope || 'node'} aria-label="Session"
          onChange={(v) => setNode((n) => { v === 'node' ? delete n.session_scope : (n.session_scope = v) })}
          options={[
            { value: 'node', label: 'Per node' },
            { value: 'run', label: 'Shared across the team' },
          ]} />
      </Field>
      <Field label="Folder" info="node.folder">
        <Sel value={node.workspace?.mode || 'shared'} aria-label="Folder"
          onChange={(v) => setNode((n) => { v === 'shared' ? delete n.workspace : (n.workspace = { mode: v }) })}
          options={[
            { value: 'shared', label: 'Shared folder' },
            { value: 'worktree', label: 'Separate copy of the folder' },
          ]} />
      </Field>
      {/* 노드별 권한(D108 수정 루프 1) — 비우면 run 의 권한을 따른다. 테스트를 돌리는 디버거 같은
          노드만 `full` 로 올리는 용도. 실측: `edits` 에서는 벤더에 따라 명령 실행이 막힌다. 상속(데스크탑) 가족은 첫 옵션이 에이전트 기본(Edits)의 이름이다. */}
      <Field label="Permission" info="node.permission">
        <Sel value={node.permission || ''} aria-label="Permission"
          onChange={(v) => setNode((n) => { v ? (n.permission = v) : delete n.permission })}
          options={[
            { value: '', label: family === 'desktop' ? 'Agent default (Edits)' : 'Same as the run' },
            { value: 'full', label: 'Full' },
            { value: 'edits', label: 'Edits' },
            { value: 'plan', label: 'Plan' },
            { value: 'research', label: 'Research' },
          ]} />
      </Field>
      <NetworkField node={node} setNode={setNode} />
      {family === 'api' && <ApiTools node={node} setNode={setNode} />}
      {/* 감독자 루프(D137) — 조건 엣지가 나가는 노드에서만 보인다. 켜면 담당이 돌아올 때마다 이 노드가 다시 고른다. */}
      {dispatchShown && (
        <div className="mb-2" data-testid="dispatch-toggle">
          <Toggle label="Picks the next worker each round" info="node.dispatch" infoLabel="Choosing the next worker" value={!!node.dispatch}
            onChange={(v) => set((c) => {
              const n = c.graph.nodes.find((x) => x.id === nodeId)
              if (!n) return
              if (v) n.dispatch = true
              else delete n.dispatch
              if (v) offWhenOrchestrating(c.graph, [nodeId])     // orchestrator 가 되면 벤더 안 팬아웃을 끈다(D194)
            })} />
        </div>
      )}
      {/* `is_template` 만 남는다: 자동 설계가 아니라 spawn 엣지의 짝이라 엣지 편집기가 켜고 끈다. */}
      {(!pool || node.is_template) && <div className="mb-2">
        <Toggle label="Template for split work" info="node.template" infoLabel="Split work template" value={node.is_template}
          onChange={(v) => setNode((n) => (n.is_template = v))} />
      </div>}
      {/* 에이전트 풀(D138) — 워커 템플릿에서만. 리더가 하위작업마다 이 중 하나를 고른다. */}
      {node.is_template && (
        <PoolPicker node={node} roster={roster} setNode={setNode}
          seat={node.transport || (node.agent_ref ? agentDoc?.effective_transport : null) || 'headless'}
          onPoolStart={() => set((c) => { offWhenOrchestrating(c.graph, spawnLeaders(c.graph, nodeId)) })} />
      )}
    </Group>
  )

  // Model 묶음 — 모델만 쓰는 노드는 모델 칸 셋(로스터에 없는 조합이 필요할 때만 여기서 내려간다, S1 에서 Advanced 로 옮겼다), 데스크탑은 세부 모델 · 강도 · 하위 에이전트,
  // API 는 모델 한 칸. 격리(dsh 제작) 에이전트는 로스터가 모델을 정하므로 이 묶음이 없다.
  const modelGroup = raw ? (
    <Group title="Model" testId="advanced-model">
      <Field label="Model">
        <Sel value={modelVal} aria-label="Model"
          onChange={(v) => {
            setCustomSm(false)
            setNode((n) => {
              n.model = v.startsWith('id:') ? { id: v.slice(3) } : { tier: v.slice(5) }
              // 모델을 고르면 그 모델의 첫 submodel(=실제 기본)을 구체 값으로 함께 세팅
              if (v.startsWith('id:')) {
                const def = defaultModelName(registry.models.find((m) => m.id === v.slice(3)))
                if (def) n.model.submodel = def
              }
            })
          }}
          options={[
            // 구체 모델만 노출. (레거시 tier 구조를 열었을 때만 현재 값 유지용 옵션 표시)
            ...(!node.model?.id && node.model?.tier
              ? [{ value: 'tier:' + node.model.tier, label: `(legacy) tier: ${node.model.tier} — auto-assigned` }]
              : []),
            ...modelGroups,
          ]} />
      </Field>

      {/* 실모델 선택. 'Advanced' 아코디언 안에 있었으나(기본 접힘) 그러면 눈에 보이는
          선택지가 계정 id 12개뿐이라 "범용 모델 이름밖에 안 뜬다"가 된다 — Chat 픽커와
          같은 층위로 올린다. */}
      {node.model?.id && (
        <Field label="Model version">
          <Sel value={customSm || smIsCustom ? '__custom' : smEff} aria-label="Model version"
            onChange={(v) => {
              if (v === '__custom') { setCustomSm(true); return }
              setCustomSm(false)
              setNode((n) => { v ? (n.model.submodel = v) : delete n.model.submodel })
            }}
            options={[
              ...(smUnlisted ? [{ value: smEff, label: `${smEff} (not in the list)` }] : subOpts.length ? [] : [{ value: '', label: '(no versions listed)', disabled: true }]),
              ...subOpts.map((s) => submodelOption(entry, agentDoc, s, node.task_kind)),
              { value: '__custom', label: 'Enter manually…' },
            ]} />
          {billingMark(entry, smEff) && (
            <Notice tone="warn" className="mt-1.5" testId="billing-mark" title="May bill usage credits instead of your plan quota" />
          )}
          {(customSm || smIsCustom) && (
            <div className="mt-1.5">
              <Text value={smVal} placeholder="Model name"
                onChange={(v) => setNode((n) => { v ? (n.model.submodel = v) : delete n.model.submodel })} />
            </div>
          )}
        </Field>
      )}

      {/* 추론 강도 — 실모델 바로 아래. 강도는 어느 모델을 쓰느냐만큼 자주 바꾸는 값이고(동적 워크플로 ⚡도 이 축에 실린다), 무엇보다 **실모델에
          종속**이라 바로 위 칸을 바꾸면 선택지가 함께 바뀐다 — 두 칸이 떨어져 있으면 그 인과가 안 보인다(예: codex 는 gpt-6.1-sol 처럼 ultra 를
          받는 모델을 골라야 ultra 가 나타난다). */}
      {node.model?.id && (
        <Field label="Reasoning effort" info="node.effort" hint={effList.length ? '' : 'not supported by this model'}>
          <Sel value={node.effort || ''} aria-label="Reasoning effort" onChange={(v) => setNode((n) => { v ? (n.effort = v) : delete n.effort })}
            options={effOpts} />
        </Field>
      )}

      {/* 네이티브 팬아웃(D130) — 끄기는 어댑터가 걸 수 있는 모델 전부, 켜기는 강도와 **독립인** 모델만 여기 뜬다
          (kimi swarm·grok workflow). claude ultracode·codex ultra 처럼 강도 축의 한 값인 모델은 위 effort 안에 ⚡로 있다. */}
      {node.model?.id && <FanoutFields node={node} entry={entry} setNode={setNode} />}
    </Group>
  ) : family === 'desktop' ? (
    <Group title="Model" testId="advanced-model">
      <DesktopModel node={node} agentDoc={agentDoc} entry={agentEntry} setNode={setNode} />
    </Group>
  ) : family === 'api' ? (
    <Group title="Model" testId="advanced-model">
      <ApiModel node={node} agentDoc={agentDoc} entry={agentEntry} setNode={setNode} />
    </Group>
  ) : null

  return (
    <div className="p-4">
      <NodeHeader face={<NodeFace node={node} agent={agentDoc} size={FACE} />} {...titleProps}
        onClose={onDeselect} onDelete={deleteNode} deleteTitle="Delete node (with edges)" />
      {askEl}
      {liveSection}

      {/* 빈 슬롯은 따로 경고 상자를 세우지 않는다 - 칸 이름(`Assign agent`) · 줄(`Choose an agent`) · 처음부터 열린 고르기 목록이 같은 말을 한다 */}
      {reviewEntry && (
        <Notice tone="warn" className="mb-3" testId="bundle-model-off" title="Model turned off"
          action={{ label: 'Review and enable', onClick: () => setReviewModel(reviewEntry) }} />
      )}
      {reviewModel && <ModelReviewDialog model={reviewModel} onClose={() => setReviewModel(null)}
        onEnabled={(m) => setJustEnabled(m.id)} />}

      {/* 에이전트(D94·D95) — 모델·성향·강도는 여기서 온다. Change 는 이 자리의 에이전트만 바꾸고(역할 · 지시는 노드의 것이라 그대로다), Edit agent 는 Agent Hub 의
          그 에이전트 상세를 연다 — 거기서 고친 것은 그 에이전트를 쓰는 모든 팀에 닿는다(이 말은 단추의 툴팁이다). 드롭다운이 아닌 이유: 에이전트는 모델·성향·권한이 붙은 물건이라 한 줄로는
          무엇을 고르는지 안 보인다. 로스터에 없는 조합이 필요할 때만 '모델만' 으로 내려간다(스키마는 인라인을 계속 허용한다 — D95). 사람 노드에는 에이전트가 없다. */}
      {!isHuman && (
        <Field label={unassigned ? 'Assign agent' : 'Agent'}>
          <div className={`flex items-center gap-2 rounded-md border px-2.5 py-2 ${node.agent_ref ? 'border-line' : 'border-line2'}`} data-testid="node-agent-row">
            <NodeFace node={node} agent={agentDoc} size={FACE} />
            <div className="min-w-0 flex-1">
              <div className={`text-sm truncate ${node.agent_ref || !unassigned ? 'text-ink' : 'text-dim'}`}>{agentName}</div>
              {agentLine && <div className="text-xs text-dim truncate" title={agentLine}>{agentLine}</div>}
            </div>
            <div className="flex items-center gap-1 shrink-0">
              <button type="button" onClick={() => setAgentOpen((o) => !o)} aria-expanded={agentOpen} className="btn-secondary btn-sm">Change</button>
              {onEditAgent && agentDoc && (
                <button type="button" onClick={() => onEditAgent(node.agent_ref)} className="btn-secondary btn-sm"
                  title="Changes apply to every team that uses it">Edit agent</button>
              )}
            </div>
          </div>
          {ownFit && (
            <div className="mt-1 text-xs text-warn" data-testid="orchestrator-fit" title={ownFit.all.join(' · ')}>{ownFit.line}</div>
          )}

          {agentOpen && (
            <div className="mt-1.5 border border-line rounded-md p-1 max-h-64 overflow-y-auto">
              {roster.length === 0 && (
                <div className="px-2 py-1.5 text-xs text-dim">No agents yet</div>
              )}
              {roster.map((a) => {
                const line = agentSummary(a, registry.models)
                const on = node.agent_ref === a.id
                const badge = pickBadge(a, slot)
                const reason = orchRole ? pickReason(a, slot) : null
                return (
                  <button key={a.id} type="button" data-agent-id={a.id} className="menu-item" data-active={on || undefined} aria-pressed={on}
                    disabled={a.enabled === false}
                    onClick={() => { pickAgent(a.id); setAgentOpen(false) }}>
                    {/* 하네스 로고 — 캔버스 타일과 같은 얼굴(S1 node-edge-diet). 접근성 이름에는 안 들어간다 */}
                    <AgentAvatar agent={a} size={24} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium truncate">{a.name || humanizeId(a.id)}</span>
                        {badge && <span className="ml-auto shrink-0 text-xs text-dim" title={badge.tooltip} data-testid="recommended-badge">{badge.badge}</span>}
                      </div>
                      {line && <div className="text-xs text-dim truncate">{line}</div>}
                      {/* 자격이 모자라도 고를 수 있다 — 까닭 한 줄만(N4, D194) */}
                      {reason && <div className="text-xs text-mut truncate" title={reason.all.join(' · ')} data-testid="pick-reason">{reason.line}</div>}
                    </div>
                    {on && <IconCheck size={14} />}
                  </button>
                )
              })}
              <div role="separator" className="menu-sep" />
              <button type="button" className="menu-item" onClick={() => { pickAgent(''); setAgentOpen(false) }}>Use a model without an agent</button>
            </div>
          )}
        </Field>
      )}

      {/* 지시문이 에이전트 바로 아래(S1 node-edge-diet) — "누가" 다음은 "무엇을" 이다. 저장 키는 role_prompt 그대로. */}
      <Field label={<span className="inline-flex items-center gap-1.5">Instructions <MdAttachButton onText={(t) => setNode((n) => (n.role_prompt = t))} /></span>}>
        <Area rows={8} value={node.role_prompt} aria-label="Instructions" placeholder="What this agent does in the team"
          onChange={(v) => setNode((n) => (n.role_prompt = v))} />
      </Field>
      {/* 역할 md 파일(S8 role_file, S10 픽커) — 저장된 md 를 그 호출에만 얹는다. 에이전트 노드에서만. */}
      {node.agent_ref && (
        <Field label="Role file" info="role.file">
          <RoleFilePicker value={node.role_file || ''} prompts={prompts}
            onChange={(v) => setNode((n) => { v ? (n.role_file = v) : delete n.role_file })} />
        </Field>
      )}

      {/* 역할 프리셋(M3A) — 제목·지시문·출력 형식을 한 번에 채운다(lib/roles.js). 역할 제목은 머리에서 고친다. Scope 한 줄은 S1 에서 걷어냈다 — 읽는 코드가 없었다. */}
      <Field label="Role" info="role.preset">
        <select className="input" value="" aria-label="Role preset"
          onChange={(e) => {
            const p = ROLE_PRESETS.find((x) => x.key === e.target.value)
            if (p) setNode((n) => applyRolePreset(n, p))
          }}>
          <option value="">Apply a preset…</option>
          {ROLE_PRESETS.map((p) => <option key={p.key} value={p.key} title={p.desc}>{p.label}</option>)}
        </select>
      </Field>

      {isSwarm(working) && (
        <div className="mb-2.5">
          <Toggle label="Only takes pieces that fit its role" value={specialistsOf(working).includes(nodeId)}
            onChange={(on) => set((c) => { const now = specialistsOf(c).filter((id) => id !== nodeId); setSwarmSetting(c, 'specialists', on ? [...now, nodeId] : now) })} />
        </div>
      )}

      {/* 감독자 토글(dispatch)과 에이전트 풀은 Advanced › Execution 안이다(executionGroup) */}
      <NodeSkills node={node} agentDoc={agentDoc} setNode={setNode} />
      {(node.kind || 'agent') === 'agent' && <>
      <Field label="Evals"><RepositoryAttachments kind="eval" values={node.evals || []} onChange={(id, remove) => setNode((n) => { n.evals = remove ? (n.evals || []).filter((v) => v !== id) : [...new Set([...(n.evals || []), id])] })} />
        {agentDoc?.harness?.evals?.length > 0 && <div className="text-xs text-dim mt-1">From {agentDoc.name || agentDoc.id}: {agentDoc.harness.evals.join(', ')}</div>}
      </Field>
      <Field label="Bundles"><RepositoryAttachments kind="bundle" values={node.repository_bundles || []} onChange={(id, remove) => setNode((n) => { n.repository_bundles = remove ? (n.repository_bundles || []).filter((v) => v !== id) : [...new Set([...(n.repository_bundles || []), id])] })} />
        {agentDoc?.harness?.repository_bundles?.length > 0 && <div className="text-xs text-dim mt-1">From {agentDoc.name || agentDoc.id}: {agentDoc.harness.repository_bundles.join(', ')}</div>}
      </Field>
      </>}

      {/* 실행 전 대화(S11) — 이 노드의 역할·모델을 실은 solo run. run 이 붙어 있으면 위 라이브 절의 NodeTalk 이 그 노드의 세션으로 잇는다. */}
      {node.agent_ref && !liveSection && (
        <Details title="Talk to this agent" info="node.talk">
          <NodeTalk runId={null} nodeId={nodeId} spec={node} agentRef={node.agent_ref} policy={working?.policy} />
        </Details>
      )}

      <Details title="Advanced" count={changedCount} testId="node-advanced">
        <div data-testid={family === 'api' ? 'api-sections' : undefined}>
          {/* Soul·Rubric 픽커는 M0(2026-09-03) 에서 걷어냈다 — 그 md 는 프리셋용으로 디스크에 남지만 편집 화면은 없다.
              옛 구조의 값은 저장·실행에서 그대로 읽힌다. 스킬은 D157 의 저장소에서 다시 붙인다(NodeSkills). */}
          {(node.soul || node.rubric) && (
            <div className="mb-2.5 text-xs text-dim">
              {[node.soul && `soul ${node.soul}`, node.rubric && `rubric ${node.rubric}`].filter(Boolean).join(' · ')}
            </div>
          )}
          {raw ? <>{modelGroup}{outputGroup}{executionGroup}</> : <>{outputGroup}{executionGroup}{modelGroup}</>}
          {idField}
        </div>
      </Details>

      {execs.length > 0 && (
        <div className="mt-4 pt-3 border-t border-line">
          <div className="group-label mb-2">Runs</div>
          <ExecRecords key={nodeId} execs={execs} row={(ex, last) => <ExecRecord ex={ex} runId={runDetail.run_id} last={last} compact />} />
        </div>
      )}
    </div>
  )
}
