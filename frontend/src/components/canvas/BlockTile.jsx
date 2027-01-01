// 캔버스 노드 — 가로 에이전트 카드(ui-overhaul §8.1 → D552, D118 R5 에서 ExecutionView 에서 옮겼다). 카드 하나(AgentCard compact, 232×64)가
// 에이전트 · raw 모델 · 사람 · 함수 · 중첩 팀 · 옛 패턴 블록을 그린다. 패턴(kind 'method')은 2026-10-11 에 걷힌 종류라 옛 저장 팀 · 기록을
// 읽기 전용으로 그릴 때만 온다. 글 · 표지 · 상태가 전부 카드 안이라 출력이 생겨도 노드 사각형이 변하지 않는다(엣지 모양을 다시 짓지 않는다).
//
// 카드의 말(D552 — 참조 그림의 워크플로 캔버스): 왼쪽 회색 칸의 얼굴, 굵은 첫 줄은 **누가 도는가**(에이전트 이름 · 모델 · 사람 승인 · 함수 · 중첩 팀 이름),
// 둘째 줄은 **무슨 역할인가**(역할 제목, 없으면 id 를 사람 말로). 실행 상태는 둘째 줄의 오른쪽 끝(NodeState)과 테두리 한 채널이다: 도는 노드는 파란 테두리 +
// 도는 호. 사람이 봐야 하는 상태(대기 · 실패 · 사용량 · 멈춤 · 건너뜀 · 차례 대기)는 그 자리에 낱말이 선다. 완료와 최종 노드는 화면에 표지가
// 없다(참조 그림 그대로 — owner 결정, 2026-11-02) — 화면 읽기 프로그램에만 그 말(`Done` · `Final node`)이 남는다.
import { Handle, Position } from '@xyflow/react'
import { NODE_W, NODE_H } from '../../lib/graph.js'
import { friendlyModelLabel, humanizeId, shortModelLabel } from '../../lib/format.js'
import { IconCopy, IconLayers, IconDiamond, IconUser, IconAlertCircle, IconErrorFill, IconSearch, IconSigma, IconPlus,
  IconHistory, IconWrench } from '../icons.jsx'
import ModelLogo from '../ModelLogo.jsx'
import AgentCard, { FACE } from '../cards/AgentCard.jsx'
import { agentDisplayName, nodeIdName, sessionEnabled, showsApiPorts } from '../../lib/nodeFamily.js'
import { functionLine, isFunctionNode } from '../../lib/functions.js'
import { legacyToState } from '../../lib/liveState.js'
import RunningArc from '../RunningArc.jsx'
import IconButton from '../IconButton.jsx'
import { STATE_COLOR, stateTone } from '../../lib/statusStyle.js'
import { catalogEntry } from '../../lib/chatModel.js'
import { useLiveRegistry } from '../../lib/liveData.js'

// 테두리 — 실행 상태 한 채널(D552). 도는 중 = 파랑, 사람이 필요하다 · 사용량 = 기다림(warn), 실패류 = 빨강. 완료 · 차례 대기 · 멈춤 · 건너뜀 · 쉬는 노드는
// 기본 선이다. 색은 lib/statusStyle.js 의 STATE_COLOR 와 토큰뿐이다(D118).
const IDLE_BORDER = 'var(--color-line2)'
const ACTIVE_BORDER = 'var(--color-blue)'
const LOUD = new Set(['waiting', 'usage_limited', 'failed', 'timeout', 'parse_error', 'error', 'aborted_budget', 'verification_failed'])

const tileBorder = ({ st }) => (st === 'running' ? ACTIVE_BORDER : LOUD.has(st) ? STATE_COLOR[st] : IDLE_BORDER)

// 상태 → 카드 클래스. 사람을 기다리는 노드만 기다림 고리가 2초에 한 번 숨쉰다(index.css) — 도는 노드는 파란 테두리와 고리 점이 말하고 움직이는 것은 점 하나다.
// 멈춤은 카드의 Stopped 표지와 옅은 내용이다(index.css 에 규칙이 없다)
const stateClass = (state) => (
  state === 'waiting' ? ' node-waiting'
    : state === 'stopped' ? ' node-stopped'
      : ''
)

// 상태의 이름 — 점의 접근 이름 · 툴팁이고, WORD 에 든 상태는 둘째 줄 오른쪽 끝의 표지 글이기도 하다. 쉬는 노드(idle)에는 점도 표지도 없다
const STATE_NAME = {
  running: 'Running', waiting: 'Needs you', queued: 'Queued', done: 'Done', failed: 'Failed',
  stopped: 'Stopped', skipped: 'Skipped', usage_limited: 'Usage limit',
}
const WORD = new Set(['waiting', 'queued', 'failed', 'stopped', 'skipped', 'usage_limited'])

// raw 모델 노드의 모델명 — 레거시 tier 노드는 'tier:frontier' 대신 'auto-assigned'(인스펙터 표기와 동일).
// agent_ref 가 붙은 노드는 model 이 비어 있다(D95 — 평탄화가 실행 직전에 채운다) — 그 노드의 이름은 로스터 문서가 맡는다.
const modelLabel = (spec, entry) => {
  const m = spec.model || {}
  if (m.submodel) return shortModelLabel(entry, m.submodel)
  if (m.id) return m.id
  return m.tier ? 'auto-assigned' : ''
}

// 노드의 상태 — 둘째 줄의 오른쪽 끝 한 곳이다(D769). 도는 노드는 도는 호, 사람이 봐야 하는 상태는 낱말(실패는 붉다)이고, 끝난 노드는 화면 밖 글 하나다. 점은 없다.
// 스펙은 data-testid="node-status" 의 data-status 로 노드 상태를 읽는다(data-state 는 카드 틀 하나의 것이다 — 스펙이 `.react-flow__node [data-state=…]` 로 노드를 센다)
function NodeState({ st }) {
  const name = STATE_NAME[st]
  if (!name) return null
  if (st === 'running') return <span className="node-status" data-testid="node-status" data-status={st}><RunningArc label={name} /></span>
  if (!WORD.has(st)) return <span className="sr-only" data-testid="node-status" data-status={st}>{name}</span>
  return <span className="node-status" data-testid="node-status" data-status={st} data-tone={stateTone(st)}><span data-testid="node-state-word" data-word={st}>{name}</span></span>
}

// 검증 문제 표지(S10) — 오류 = 채운 원, 경고 = 윤곽 원(모양으로도 갈린다), err/warn 토큰
const IssueMark = ({ issue }) => {
  const Icon = issue === 'error' ? IconErrorFill : IconAlertCircle
  return (
    <span className="node-mark" style={{ color: issue === 'error' ? 'var(--color-err)' : 'var(--color-warn)' }}
      title={issue === 'error' ? 'Validation error — open the issues list' : 'Validation warning — open the issues list'}>
      <Icon size={12} strokeWidth={2.2} />
    </span>
  )
}
const Mark = ({ icon: Icon, color, title }) => (
  <span className="node-mark" style={{ color }} title={title}><Icon size={12} strokeWidth={2.2} /></span>
)

// orchestrator 표지(D194) — 감독자(dispatch) · 풀 리더 노드의 제목 줄 오른쪽 끝 낱말(판 · 테두리 없는 흐린 글, 옛 칩은 걷었다). 하는 일은 툴팁이 말한다.
// 판정은 lib/graph.js 의 orchestratorRoles 한 곳이다(buildLayout 이 data.orchestrator 로 싣는다).
const ORCHESTRATOR_HINT = {
  supervisor: 'Orchestrator — picks the next worker each round',
  pool_leader: 'Orchestrator — splits the work and assigns each part from the agent pool',
}
function OrchestratorMark({ role }) {
  return (
    <span className="text-2xs leading-none text-mut whitespace-nowrap" data-testid="orchestrator-badge" title={ORCHESTRATOR_HINT[role] || 'Orchestrator'}>Orchestrator</span>
  )
}

// API 에이전트 카드의 기억 · 도구 수(S13 의 "포트 셋") — 노드 필드(memory + memory_window · mcp)의 **렌더링**일 뿐이라 노드 크기 · 핸들 ·
// 엣지 · 위상은 그대로다. 데스크탑 카드에는 그리지 않는다(요구 10).
function ApiPorts({ spec }) {
  const on = sessionEnabled(spec)   // 러너의 규칙(sessionEnabled 거울) — memory 를 안 적은 노드도 기본 켜짐이다
  const turns = spec.memory_window ?? 5
  const tools = (spec.mcp || []).length
  const memory = on ? `Remembers the last ${turns} turns` : "Doesn't remember earlier turns"
  const servers = `${tools} tool server${tools === 1 ? '' : 's'}`
  return (
    <span className="node-ports" data-testid="api-ports">
      <span className="inline-flex items-center gap-0.5" title={memory} aria-label={memory} role="img" data-port="memory">
        <IconHistory size={12} />{on ? turns : 0}
      </span>
      <span className="inline-flex items-center gap-0.5" title={servers} aria-label={servers} role="img" data-port="tools">
        <IconWrench size={12} />{tools}
      </span>
    </span>
  )
}

// 다음 노드 더하기 `+`(S10 · ui-overhaul §8.4) — 카드에 손이 오거나 고른 때만 보인다(index.css). 쉬는 캔버스에는 없다(D552 — 나가는 엣지가 없는 노드도).
// 누르면 Add node 메뉴가 열리고 고른 노드가 오른쪽에 relay 로 붙는다.
const AddFromHandle = ({ onClick }) => (
  <button type="button" data-testid="add-from-handle"
    className="add-from-handle nodrag nopan"
    title="Add a node after this one" aria-label="Add a node after this one"
    onClick={(e) => { e.stopPropagation(); onClick() }}><IconPlus size={12} strokeWidth={2.2} /></button>
)

// 굵은 첫 줄의 이름 — 누가 도는가. 노드가 에이전트의 기본과 다른 모델을 고르면 이름 뒤에 그 짧은 이름이 옅게 붙는다. API 가족은 모델이 곧 정체라
// `API · 모델`(노드가 고른 모델, 없으면 에이전트의 기본 — S13)이다
function runnerOf(spec, agent, { isOrg, isComp, isFn, isHuman, api, orgInfo, unassigned, entry }) {
  if (unassigned) return { text: 'Choose an agent', tone: 'warn' }
  if (isOrg) return { text: orgInfo?.name || humanizeId(spec.org_ref) || 'Nested team' }
  if (isComp) return { text: humanizeId(spec.method_id || spec.id) }
  if (isFn) return { text: functionLine(spec) }
  if (isHuman) return { text: 'Human approval' }
  if (spec.decision) return { text: spec.role?.title || humanizeId(spec.decision.tool) }
  if (api) return { text: 'API', model: friendlyModelLabel(null, spec.model?.submodel || agent?.engine?.submodel || agent?.engine?.model) }
  if (spec.agent_ref) return { text: agentDisplayName(agent, spec.agent_ref) || 'Agent', model: friendlyModelLabel(entry, spec.model?.submodel) }
  return { text: modelLabel(spec, entry) || 'Model' }
}

function Title({ runner, tip }) {
  return (
    <span className={runner.tone === 'warn' ? 'text-warn' : undefined} title={tip || undefined} data-testid="node-runner">
      {runner.text}
      {runner.model && <span className="font-normal text-dim"> · {runner.model}</span>}
    </span>
  )
}

function BlockTile({ data, selected, kind }) {
  const { spec, live, isFinal, issue, orgInfo, onDrill, onAddFrom } = data
  // 상태 어휘 둘 — `state`(이벤트 v2, 8종)가 정본이고 옛 `status` 는 번역해서 쓴다
  const state = live?.state || legacyToState(live?.status) || null
  const isUsageLimited = !!(live?.usage_limit || live?.reason === 'usage_limited' || live?.status === 'usage_limited')
  const st = isUsageLimited ? 'usage_limited' : (state || live?.status)
  const isOrg = kind === 'org'
  const isComp = kind === 'method'
  // 조직 · 기법은 '안에 여러 블록이 들어있는' 같은 종류다 — 겹친 두 번째 선(stacked)을 공유한다
  const isBlock = isOrg || isComp
  // 결정론 노드(D132) — 모델이 없다. 얼굴은 시그마, 이름은 함수다
  const isFn = isFunctionNode(spec)
  const isHuman = spec.kind === 'human'
  // 에이전트 노드의 얼굴 · 이름은 로스터 문서에서 온다(부모가 `roster` 를 넘기면 병합 effect 가 `data.agent` 로 주입).
  // 없으면 얼굴(HarnessLogo)이 agent_ref 를 카탈로그 id 로 시도하고 이름은 agent_ref 다.
  const agent = data.agent || null
  const inner = live?.inner || null
  const innerDone = inner ? Object.values(inner).filter((s) => s === 'done').length : 0
  const innerTotal = inner ? Object.keys(inner).length : 0
  const missing = isOrg && orgInfo?.missing
  const working = state === 'running' || state === 'waiting'
  const api = showsApiPorts(spec, agent)
  const entry = catalogEntry(useLiveRegistry().models, agent || spec.model)     // 저장된 모델 이름의 지금 이름(D814)
  const runner = runnerOf(spec, agent, { isOrg, isComp, isFn, isHuman, api, orgInfo, unassigned: data.unassigned, entry })

  // 둘째 줄 — 역할. 역할 제목, 없으면 id 를 사람 말로(`debater_a` → "Debater A"). 날 id 는 보이지 않는다(툴팁에도 — id 는 인스펙터의 몫).
  // 중첩 팀에 역할 제목이 없으면 그 팀의 크기를, 걷힌 패턴은 그 사실을 말한다. 도는 동안의 마지막 출력은 이 줄의 툴팁이다
  const roleTitle = spec.role?.title
  let role
  if (spec.decision) role = { text: 'Decision' }
  else if (isComp) role = { text: 'Pattern blocks were removed', tone: 'err' }
  else if (isOrg && missing) role = { text: 'Team not found', tone: 'err' }
  else if (isOrg && !roleTitle) role = { text: orgInfo?.blocks != null ? `${orgInfo.blocks} agent${orgInfo.blocks === 1 ? '' : 's'}` : 'Nested team' }
  else role = { text: roleTitle || nodeIdName(isOrg ? spec.org_ref || spec.id : spec.id, agent) }
  const tail = working ? (live?.tail || '') : ''
  // 역할을 적지 않은 에이전트 노드는 이름 한 줄이다 — 같은 이름을 두 번 적지 않고, 마지막 출력의 툴팁은 그 이름이 받는다
  const echo = role.text === runner.text && !runner.model
  const subtitle = echo ? null : (
    <span className="node-role" title={tail || role.text}>
      <span className={`truncate${role.tone === 'err' ? ' text-err' : ''}`}>{role.text}</span>
    </span>
  )

  // 얼굴 — 에이전트는 벤더 로고(AgentCard 의 AgentAvatar), 그 밖은 종류의 아이콘. 종류의 아이콘은 그 종류를 한 문장으로 말하는 툴팁을 든다
  // (옛 타일의 모서리 글리프가 들던 글 그대로 — 스펙이 `[title^="Pattern node"]` 로 옛 패턴 노드를 찾는다)
  const kindFace = (Icon, tip) => <span className="inline-flex text-mut" title={tip}><Icon size={20} /></span>
  const face = isOrg ? kindFace(IconLayers, 'Nested team node — the whole referenced team runs as this one node')
    : isComp ? kindFace(IconDiamond, 'Pattern node — no longer supported. Delete it and rebuild this step with agent nodes')
      : isHuman ? kindFace(IconUser, 'Human node — the run pauses here until you approve')
        : isFn ? kindFace(IconSigma, 'Function node — code, not a model. It spends no call')
          : spec.agent_ref ? null
            : <ModelLogo modelId={spec.model?.id} submodel={spec.model?.submodel} size={FACE} title={modelLabel(spec, entry)} />

  // 첫 줄 오른쪽 끝 — 검증 문제 · 템플릿 · orchestrator. 진입 · 최종 노드는 화면 표지가 없다(D552) — 들어오는 선이 없는 왼쪽 끝 카드가 진입이고, 최종 노드는
  // 화면 밖 글(`node-final`)과 Team settings 의 Final output 이 말한다
  const marks = []
  if (issue) marks.push(<IssueMark key="issue" issue={issue} />)
  if (spec.is_template) marks.push(<Mark key="tmpl" icon={IconCopy} color="var(--color-dim)" title="Template — copied once per item when the work is split" />)
  if (data.orchestrator) marks.push(<OrchestratorMark key="orch" role={data.orchestrator} />)

  // 둘째 줄 오른쪽 끝 — 상태 낱말 · 인스턴스 수 · API 의 기억 · 도구 · 중첩 팀 들여다보기
  const badges = []
  // 화면에 보이지 않는 상태 낱말만 남은 한 줄 카드는 그것을 제목 줄에 둔다 — 빈 둘째 줄이 이름을 위로 밀지 않게
  const unseen = st && st !== 'running' && !WORD.has(st)
  if (st) (echo && unseen ? marks : badges).push(<NodeState key="state" st={st} />)
  if (api && !WORD.has(st)) badges.push(<ApiPorts key="ports" spec={spec} />)
  if (live?.instances > 0) badges.push(<span key="inst" className="node-count tabular-nums" title={`${live.instances} copies`}>×{live.instances}</span>)
  if (isBlock && onDrill && innerTotal > 0) {
    badges.push(
      <IconButton key="drill" bare label="Look inside" title={`Look inside — ${innerDone}/${innerTotal} done`}
        icon={IconSearch} iconProps={{ size: 12, strokeWidth: 2.2 }}
        className="node-look nodrag nopan" onClick={(e) => { e.stopPropagation(); onDrill() }} />,
    )
  }

  const showAdd = onAddFrom && !isBlock && !isHuman
  return (
    <div className="relative" style={{ width: NODE_W, height: NODE_H }} data-state={state || 'idle'}>
      <AgentCard
        className={`node-tile${stateClass(state)}${state === 'stopped' ? ' node-dim-content' : ''}`}
        agent={agent} agentRef={spec.agent_ref || null} face={face}
        title={<Title runner={runner} tip={echo && tail} />} subtitle={subtitle}
        marks={marks.length ? marks : null} badge={badges.length ? badges : null}
        borderColor={tileBorder({ st })} stacked={isBlock} selected={selected}
        dimmed={state === 'skipped' ? 0.5 : null} data-stacked={isBlock ? '' : undefined} />
      {/* 좌 = 입력 연결점, 우 = 출력 연결점 — 카드 틀(테두리 없는 이 상자)의 변 가운데. 쉴 때는 보이지 않고 손이 오면 선다(index.css) */}
      <Handle type="target" position={Position.Left} className="node-handle" />
      <Handle type="source" position={Position.Right} className="node-handle" />
      {isFinal && <span className="sr-only" data-testid="node-final">Final node</span>}
      {showAdd && <AddFromHandle onClick={onAddFrom} />}
    </div>
  )
}

const AgentNode = (p) => <BlockTile {...p} kind="agent" />
const OrgNode = (p) => <BlockTile {...p} kind="org" />
const MethodNode = (p) => <BlockTile {...p} kind="method" />

export const nodeTypes = { agentNode: AgentNode, orgNode: OrgNode, methodNode: MethodNode }
