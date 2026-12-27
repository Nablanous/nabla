// 연결 편집기 — 전달·반복·분업 엣지의 인스펙터(D118 R2 — Inspector.jsx 에서 옮겼다).
// ⚠️ TEXT_COND_RE 리터럴은 tests/governance/test_condition_grammar_parity.py 가 이 파일에서 읽는다.
// 머리는 `{보내는 역할} → {받는 역할}` 이다(roleTitle — 날 id 는 보이지 않는다). 조건은 줄 편집기(ConditionEditor)가 짓고, 설명은 칸 옆 ⓘ 하나다(lib/inspectorTips.js).
import { useState } from 'react'
import { convertEdgeToLoop, loopEdgeIndices } from '../../lib/graph.js'
import { deleteEdgeAt, releaseTemplate } from '../../lib/graphEdit.js'
import { DEFAULT_FAILURES, reviewCheckLimit, sendsJson } from '../../lib/edgeSettings.js'
import { roleTitle } from '../../lib/chatStatus.js'
import Notice from '../Notice.jsx'
import { clone } from '../../lib/clone.js'
import { Field, Text, Num, Area, Sel, Toggle, Details, SubHead, PanelHeader } from './fields.jsx'
import { ConditionEditor } from './ConditionEditor.jsx'

/* ── 연결 편집기 ────────────────────────────────────────────────── */
/* 엣지 종류 세그먼트 — 전달/반복/분업. 반복은 위상(뒤로 가는 연결)으로 정의되므로
   정방향 엣지에서 '반복'을 고르면 반대 방향 루프 엣지를 만들어 선택한다. */
function EdgeKindSeg({ options, value, onPick }) {
  return (
    <div className="seg-tabs flex mb-3">
      {options.map((o) => (
        <button key={o.value} disabled={o.disabled} title={o.title} aria-pressed={value === o.value}
          onClick={() => o.value !== value && onPick(o.value)}
          className={`seg-tab flex-1 px-2 h-6 text-sm font-medium transition ${
            value === o.value ? 'bg-panel text-head shadow-card'
              : o.disabled ? 'text-dim opacity-50 cursor-default' : 'text-mut hover:text-ink'
          }`}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

/* 텍스트 술어(S6) — `text [not] contains '<표지>'`. 백엔드 `safe_condition.is_text_condition`
   과 같은 문법을 본다. 이것이 참이면 조건은 파싱된 JSON 이 아니라 **원문 텍스트**를 보므로
   산문 노드에서도 판정이 된다(경고를 띄우면 안 된다). */
const TEXT_COND_RE = /^\s*text\s+(?:not\s+)?contains\s+(?:'[^']+'|"[^"]+")\s*$/
const isTextCondition = (c) => typeof c === 'string' && TEXT_COND_RE.test(c)

// 산문을 내는 노드에 JSON 칸을 보는 조건을 걸면 평가되지 않는다 - 줄 편집기는 이 경우를 Output 으로 고치게 하고, 식을 손으로 쓴 경우에도 같은 말을 한다.
function ProseWarning({ title, effect, children }) {
  return (
    <Notice tone="err" className="mt-1.5" title={`${title} answers in prose, so ${effect}`}>{children}</Notice>
  )
}

// onConditionProblem: 조건 줄에 못 짓는 초안이 있으면 그 까닭(없으면 '')을 올린다 - 저장된 조건은 그대로이고 Save · Run 은 부모가 기다리게 한다(ConditionEditor 머리).
export function EdgeEditor({ working, onChange, edgeIndex, onDeselect, onSelectEdge, onConditionProblem = null, roster = [] }) {
  const [kindErr, setKindErr] = useState('')   // 종류 전환 실패 사유 — alert 대신 세그먼트 아래 한 줄
  const e = (working.graph.edges || [])[edgeIndex]
  if (!e) return null
  const set = (fn) => { const c = clone(working); fn(c.graph.edges[edgeIndex], c); onChange(c) }
  const srcNode = working.graph.nodes.find((n) => n.id === e.from)
  const dstNode = working.graph.nodes.find((n) => n.id === e.to)
  // 사람이 읽는 이름 — 역할 제목(없으면 id 를 사람 말로). 날 id 는 화면에 쓰지 않는다
  const fromTitle = roleTitle(srcNode || { id: e.from }, roster)
  const toTitle = roleTitle(dstNode || { id: e.to }, roster)
  const route = `${fromTitle} → ${toTitle}`
  // 실제 루프(뒤로 돌아가는 연결) 판정 — 캔버스·실행기와 같은 정의
  const loops = loopEdgeIndices(working.graph.nodes, working.graph.edges || [])
  const isLoop = loops.has(edgeIndex)
  // 집계 루프(워커 템플릿 → 통합자): 펼칠 때마다 한 번 통합한다(D139 — 2 이상은 효과가 없다)
  const isAggregation = isLoop && !!srcNode?.is_template
  // 감독자로 돌아오는 엣지(D137) — 조건 없이 예산(max_iterations)만 갖는다. 다음 담당은 감독자가 고른다.
  const isReturn = isLoop && !isAggregation && !!dstNode?.dispatch

  // 지우기 — 캔버스의 Delete 키와 같은 한 벌(lib/graphEdit.deleteEdgeAt): 마지막 spawn 엣지면 대상의 워커 템플릿 표시도 거둔다
  const deleteEdge = () => {
    const c = clone(working)
    deleteEdgeAt(c.graph, edgeIndex)
    onChange(c)
    onDeselect()
  }

  const kind = isLoop ? 'loop' : e.spawn ? 'spawn' : 'relay'

  // 종류 전환 — 엔진 의미론(루프=back 엣지, 분업=spawn+템플릿)에 맞는 변환을 수행한다
  const pickKind = (k) => {
    setKindErr('')
    if (k === 'relay') {
      // 분업 해제 — 같은 타깃을 분업하는 다른 연결이 없으면 템플릿 표시도 해제하고,
      // 템플릿 해제로 고아가 되는 취합(back) 엣지도 정리(남으면 조건 없는 재시도 루프
      // 로 재해석되어 검증 오류·의미 변질 — 적대리뷰 2026-07-11). 조건이 달린 back
      // 엣지는 유효한 재시도 루프가 되므로 보존한다.
      const c = clone(working)
      const ed = c.graph.edges[edgeIndex]
      delete ed.spawn
      releaseTemplate(c.graph, ed.to, edgeIndex)   // 엣지 지우기와 같은 규칙(lib/graphEdit.js)
      onChange(c)
      const newIdx = c.graph.edges.indexOf(ed)
      if (newIdx !== edgeIndex && onSelectEdge) onSelectEdge(newIdx)
    } else if (k === 'spawn') {
      // 분업 켜기 — 타깃을 워커 템플릿으로 자동 표시(엔진 요구사항)
      set((ed, c) => {
        ed.spawn = ed.spawn || { from_field: 'subtasks', max_instances: 3 }
        const t = c.graph.nodes.find((n) => n.id === ed.to)
        if (t) t.is_template = true
      })
    } else if (k === 'loop') {
      // 반복은 '뒤로 돌아가는 연결'로 표현된다 — 반대 방향(B→A) 루프 엣지를 만들어 선택.
      // DFS 분류 검증·복구 포함(lib/graph.js convertEdgeToLoop).
      const c = clone(working)
      const r = convertEdgeToLoop(c.graph, edgeIndex)
      if (r.error) {
        setKindErr(r.error)
        return
      }
      // 기존 역방향 엣지를 선택만 한 경우(무변형)엔 onChange 생략
      if (c.graph.edges.length !== (working.graph.edges || []).length) onChange(c)
      onSelectEdge && onSelectEdge(r.selectIndex)
    }
  }

  const kindOptions = isLoop
    ? [
      { value: 'relay', label: 'Relay', disabled: true, title: 'An edge that points backwards is always a loop — to flip the direction, delete it and connect the other way' },
      { value: 'loop', label: 'Loop' },
      { value: 'spawn', label: 'Spawn', disabled: true, title: 'Spawn only works on forward edges' },
    ]
    : [
      { value: 'relay', label: 'Relay', title: 'Pass the output straight to the next node' },
      { value: 'loop', label: 'Loop', title: `Creates a loop edge back from ${toTitle} to ${fromTitle} — re-runs while the condition holds` },
      { value: 'spawn', label: 'Spawn', title: `Splits ${fromTitle}'s task list across several ${toTitle} workers (${toTitle} automatically becomes a template for split work)` },
    ]

  // 생략값은 읽을 때만 채운다. 열고 닫아도 기존 문서에 transfer나 visibility를 쓰지 않는다.
  const payload = e.transfer?.payload ?? 'full'
  const reasoning = e.transfer?.visibility?.reasoning !== false
  const showName = e.transfer?.visibility?.source_identity !== false
  const srcIsJson = sendsJson(srcNode)
  // 인계(handoff)가 Full output 에서도 파싱한 JSON 을 쓴다는 말은 칸 아래 줄이 아니라 Payload 의 ⓘ(edge.payload)가 한다.
  const transferDetails = (
    <>
      <Field label="Payload" info="edge.payload">
        <Sel value={payload} aria-label="Payload" onChange={(v) => set((ed) => ((ed.transfer = ed.transfer || { mode: 'relay' }).payload = v))}
          options={[
            { value: 'full', label: 'Full output' },
            { value: 'structured_json', label: 'JSON fields only' },
            ...(payload === 'handoff' ? [{ value: 'handoff', label: 'Handoff' }] : []),
            // 레거시 저장값 보존용 — 옵션에 없으면 select 가 빈 값으로 오표시됨
            ...(!['full', 'structured_json', 'handoff'].includes(payload)
              ? [{ value: payload, label: `${payload} (not supported)` }]
              : []),
          ]} />
      </Field>
      <div className="mb-2">
        <Toggle label="Include the reasoning too" info="edge.reasoning" infoLabel="Reasoning fields" value={reasoning}
          onChange={(v) => set((ed) => { ed.transfer = ed.transfer || { mode: 'relay' }; (ed.transfer.visibility = ed.transfer.visibility || {}).reasoning = v })} />
        <Toggle label="Show the sending node's name" info="edge.sender" infoLabel="Sender label" value={showName}
          onChange={(v) => set((ed) => { ed.transfer = ed.transfer || { mode: 'relay' }; (ed.transfer.visibility = ed.transfer.visibility || {}).source_identity = v })} />
      </div>
    </>
  )

  // 사람 승인 게이트(S1 이 필드를 굳히고 S4 edge-human-gate 가 엔진을 붙였다, D109). 인계가 바뀌면 다시 묻는다(D120).
  // spawn 엣지·집계 루프에는 두지 않는다 — validator 가 WARNING 을 낸다.
  const approvalField = (
    <div className="mb-2.5">
      <Toggle label="Requires human approval" info="edge.approval" infoLabel="Human approval" value={e.approval}
        onChange={(v) => set((ed) => { v ? (ed.approval = true) : delete ed.approval })} />
    </div>
  )
  // 인계 봉투(D108 handoff) — 받는 노드가 무엇을 이루어야 하는가. 비면 키를 지우고, 전부 비면 handoff 자체를 지운다.
  const setHandoff = (key, v) => set((ed) => {
    ed.handoff = ed.handoff || {}
    if (v === undefined || v === '' || v === false || (Array.isArray(v) && !v.length)) delete ed.handoff[key]
    else ed.handoff[key] = v
    if (!Object.keys(ed.handoff).length) delete ed.handoff
  })
  const handoffFields = (
    <>
      <SubHead info="edge.handoff">Handoff</SubHead>
      <Field label="Goal">
        <Text value={e.handoff?.goal || ''} aria-label="Goal" placeholder="e.g. implement the spec end to end"
          onChange={(v) => setHandoff('goal', v)} />
      </Field>
      <Field label="Done criteria">
        <Area rows={2} value={e.handoff?.done_criteria || ''} aria-label="Done criteria" onChange={(v) => setHandoff('done_criteria', v)} />
      </Field>
    </>
  )
  const handoffAdvanced = (
    <>
      <SubHead>Handoff</SubHead>
      <Field label="Inputs">
        <Text value={(e.handoff?.inputs || []).join(', ')} aria-label="Inputs" placeholder="e.g. spec, constraints"
          onChange={(v) => setHandoff('inputs', v.split(',').map((x) => x.trim()).filter(Boolean))} />
      </Field>
      <div className="mb-2">
        <Toggle label="Expects a reply (this loop edge is an answer thread)" value={e.handoff?.expects_reply}
          onChange={(v) => setHandoff('expects_reply', v)} />
      </div>
    </>
  )

  // 원문 주의는 Advanced를 닫아도 보인다. 봉투도 파싱한 객체나 배열이 없으면 원문을 쓴다.
  // extra — 그 종류만의 켜는 칸(루프의 두 토글 · 스폰의 차례 토글)이 Advanced 맨 위에 선다. 머리에는 안에 든 것의 목록을 달지 않는다.
  const withHandoff = !isAggregation && !isReturn
  // 접힌 머리의 `· N set` - 기본값이 아닌 칸 수(NodeEditor 의 setCount 와 같은 뜻). 루프 · 스폰 토글도 안에 있으므로 센다 - 켠 것이 접힌 머리에서 보여야 한다.
  const advancedSet = [
    withHandoff && isLoop && e.fresh_context, withHandoff && isLoop && e.share_round, kind === 'spawn' && e.spawn?.sequential,
    payload !== 'full', !reasoning, !showName,
    withHandoff && (e.handoff?.inputs || []).length > 0, withHandoff && e.handoff?.expects_reply,
  ].filter(Boolean).length
  const advanced = (extra = null) => (
    <>
      {(!reasoning || !showName) && (payload === 'full' || !srcIsJson) && (
        <Notice tone="warn" className="mb-2" title={payload === 'full'
          ? 'Raw text can retain names and reasoning. Use JSON fields only with a JSON sender.'
          : "Raw text can retain names and reasoning. Set the sender's output format to JSON."}>
          Only parsed JSON objects and lists can be filtered. Names may remain in text and file paths.
        </Notice>
      )}
      <Details title="Advanced" count={advancedSet}>
        {extra}{transferDetails}{withHandoff && handoffAdvanced}
      </Details>
    </>
  )

  if (isAggregation) {
    return (
      <div className="p-4">
        <PanelHeader title="Aggregate (collect and merge)" sub={route}
          onClose={onDeselect} onDelete={deleteEdge} deleteTitle="Delete edge" />

        {/* 펼칠 때마다 한 번 통합한다는 설명 줄은 걷었다 - 제목(Aggregate)이 같은 말을 한다 */}
        {/* 옛 값(2 이상)은 효과가 없다 — 지울 수 있게만 보인다(D139, validator WARNING) */}
        {(e.max_iterations || 1) > 1 && (
          <button className="btn-secondary btn-sm mb-2" onClick={() => set((ed) => { delete ed.max_iterations })}>
            Clear merge count {e.max_iterations} (no effect)
          </button>
        )}

        {advanced()}
      </div>
    )
  }

  if (isReturn) {
    return (
      <div className="p-4">
        <PanelHeader title="Return to manager" sub={route}
          onClose={onDeselect} onDelete={deleteEdge} deleteTitle="Delete edge" />
        <Field label="Budget (rounds)">
          <Num value={e.max_iterations} placeholder="e.g. 3" aria-label="Budget (rounds)"
            onChange={(v) => set((ed) => { v ? (ed.max_iterations = v) : delete ed.max_iterations })} />
        </Field>
        {e.condition && (
          <Notice tone="err" className="mb-2" title="A return takes no condition" action={{ label: 'Remove', onClick: () => set((ed) => { delete ed.condition }) }}>
            The manager decides what runs next.
          </Notice>
        )}
        {advanced()}
      </div>
    )
  }

  if (isLoop) {
    const threshold = e.escalation?.max_consecutive_failures ?? DEFAULT_FAILURES
    const checks = reviewCheckLimit(working, edgeIndex, loops)
    // 루프 토글(D139) — 켜는 칸 하나씩. 끄면 키를 지운다(기본값을 저장하지 않는다). 자주 바꾸지 않는 값이라 Advanced 맨 위에 선다.
    const loopToggles = (
      <div className="mb-2">
        <Toggle label="Fresh start each round" value={e.fresh_context}
          onChange={(v) => set((ed) => { v ? (ed.fresh_context = true) : delete ed.fresh_context })} />
        <Toggle label="Share outputs within the loop" value={e.share_round}
          onChange={(v) => set((ed) => { v ? (ed.share_round = true) : delete ed.share_round })} />
      </div>
    )
    return (
      <div className="p-4">
        <PanelHeader title="Loop" sub={route}
          onClose={onDeselect} onDelete={deleteEdge} deleteTitle="Delete edge" />

        <EdgeKindSeg options={kindOptions} value={kind} onPick={pickKind} />
        {kindErr && <div role="alert" className="text-xs text-err mb-2">{kindErr}</div>}

        {/* 반복 횟수가 조건보다 앞이다(S1) — 루프에서 제일 먼저 정하는 값 */}
        <Field label={e.condition ? 'Max iterations (safety cap)' : 'Iterations'}>
          <Num value={e.max_iterations} placeholder={e.condition ? 'unlimited' : 'e.g. 2'} aria-label={e.condition ? 'Max iterations (safety cap)' : 'Iterations'}
            onChange={(v) => set((ed) => { v ? (ed.max_iterations = v) : delete ed.max_iterations })} />
        </Field>

        {/* 산문 판정은 부분 문자열이라 표지를 설명 중에 흘리면 루프가 멈춘다 — 판정자는 표지를 마지막 줄에 단독으로 쓰는 관례를 따라야 한다(design §4.1). */}
        <Field label="Loop condition" info="edge.loop_condition">
          <ConditionEditor value={e.condition} srcNode={srcNode} onProblem={onConditionProblem}
            onChange={(v) => set((ed) => { v ? (ed.condition = v) : delete ed.condition })} />
          {e.condition && !srcIsJson && !isTextCondition(e.condition) && (
            <ProseWarning title={fromTitle} effect="this condition is never checked and the loop runs 0 times">
              Choose Output in the condition, or switch its output format to JSON under Advanced.
            </ProseWarning>
          )}
        </Field>

        {/* 사람 에스컬레이션 — 조건이 있는 루프에서만. 횟수 칸과 닿지 않는 값의 경고가 붙으므로 첫 화면에 둔다.
            루프 토글 둘(Fresh start · Share outputs, D139)은 Advanced 맨 위다(loopToggles). */}
        {e.condition && (
          <div className="mb-2">
            <Toggle label="Ask in Inbox after repeated failures" info="edge.escalation" infoLabel="Human escalation"
              value={!!e.escalation?.enabled}
              onChange={(v) => set((ed) => {
                if (v) ed.escalation = { enabled: true, max_consecutive_failures: threshold }
                else delete ed.escalation
              })} />
          </div>
        )}
        {e.condition && e.escalation?.enabled && (
          <Field label="Failures before asking"
            hint={checks != null && `Up to ${checks} checks per run`}>
            <Num value={threshold} min={1} max={100} placeholder={String(DEFAULT_FAILURES)} aria-label="Failures before asking"
              onChange={(v) => set((ed) => {
                ed.escalation = { enabled: true, max_consecutive_failures: Math.max(1, Math.min(100, v || DEFAULT_FAILURES)) }
              })} />
            {checks != null && threshold > checks && (
              <Notice tone="warn" className="mt-1.5" title={`Inbox review is unreachable. Set Failures before asking to ${checks} or less.`} />
            )}
          </Field>
        )}

        {/* 루프 엣지에는 승인 게이트를 못 세운다(D109) — validator 가 WARNING 을 내고 러너도 무시한다.
            spawn 과 같은 처리다: 켤 수 없는 컨트롤을 보여 주지 않는다. */}
        {handoffFields}

        {advanced(loopToggles)}
      </div>
    )
  }

  return (
    <div className="p-4">
      <PanelHeader title={kind === 'spawn' ? 'Spawn (fan-out)' : 'Edge'} sub={route}
        onClose={onDeselect} onDelete={deleteEdge} deleteTitle="Delete edge" />

      <EdgeKindSeg options={kindOptions} value={kind} onPick={pickKind} />
      {kindErr && <div role="alert" className="text-xs text-err mb-2">{kindErr}</div>}

      {kind === 'relay' && (
        <>
          <Field label="Branch label">
            <Text value={e.label || ''} placeholder="e.g. simple" aria-label="Branch label"
              onChange={(v) => set((ed) => { v ? (ed.label = v) : delete ed.label })} />
          </Field>
          <Field label="Branch condition" info="edge.branch_condition">
            <ConditionEditor value={e.condition} srcNode={srcNode} onProblem={onConditionProblem}
              onChange={(v) => set((ed) => { v ? (ed.condition = v) : delete ed.condition })} />
            {e.condition && !srcIsJson && !isTextCondition(e.condition) && (
              <ProseWarning title={fromTitle} effect="this condition cannot be checked and the branch is always skipped">
                Choose Output in the condition, or switch its output format to JSON under Advanced.
              </ProseWarning>
            )}
          </Field>
        </>
      )}

      {kind === 'spawn' && (
        <>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Task list field" info="edge.task_field">
              <Text value={e.spawn.from_field} aria-label="Task list field" onChange={(v) => set((ed) => (ed.spawn.from_field = v))} />
            </Field>
            <Field label="Max workers">
              <Num value={e.spawn.max_instances} aria-label="Max workers" onChange={(v) => set((ed) => (ed.spawn.max_instances = v))} />
            </Field>
          </div>
          {!srcIsJson && (
            <ProseWarning title={fromTitle} effect="the task list cannot be read">
              Switch its output format to JSON under Advanced and add a list field named {e.spawn.from_field || 'subtasks'}.
            </ProseWarning>
          )}
        </>
      )}

      {kind === 'relay' && approvalField}
      {handoffFields}

      {/* 하나씩 차례로(D139) — 뒤 워커가 앞 워커들의 결과를 받는다. 스폰의 켜는 칸이라 Advanced 맨 위에 선다 */}
      {advanced(kind === 'spawn' && (
        <div className="mb-2">
          <Toggle label="One at a time, passing results forward" value={e.spawn.sequential}
            onChange={(v) => set((ed) => { v ? (ed.spawn.sequential = true) : delete ed.spawn.sequential })} />
        </div>
      ))}
    </div>
  )
}
