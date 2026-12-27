// 조직 블록 드릴다운(D26) — 참조 조직의 내부 그래프를 읽기 전용 모달로.
// 캔버스 인라인 전개는 루프 레일·드래그 상태를 흔들어 기각 — 모달 1겹 + prefix 이벤트 박리.
// 중첩 조직은 모달 안에서 다시 드릴다운(스택).
// 옛 패턴 블록(kind 'method')의 드릴다운은 패턴 빌더와 함께 걷었다(2026-10-11) — 그 블록은 들여다볼 저장 구조가 없다.
import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import ExecutionView, { EMPTY_ROSTER } from './ExecutionView.jsx'
import Modal, { ModalHeader } from './Modal.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'

// roster: 로스터 문서 목록 — 안쪽 캔버스의 타일 얼굴·캡션(S1 carry, S3 에서 전달). 기본은 모듈 상수(identity 규약).
export default function OrgDrilldown({ blockId, orgRef, events = [], runDetail = null, onClose, roster = EMPTY_ROSTER }) {
  const [child, setChild] = useState(null)
  const [err, setErr] = useState(null)
  const [nested, setNested] = useState(null) // {blockId, orgRef} — 중첩 드릴다운

  useEffect(() => {
    let stale = false
    api.structure(orgRef)
      .then((s) => { if (!stale) setChild(s) })
      .catch((e) => { if (!stale) setErr(e.message) })
    return () => { stale = true }
  }, [orgRef])

  // Escape = 닫기 — 공용 Modal 의 스택(useEscape)이 맨 위 하나만 닫는다: 중첩 드릴다운은 나중에 마운트돼 먼저 닫힌다.
  // window 리스너였을 때는 같은 Esc 가 Chat 의 "Esc = 실행 중지" 까지 흘렀다(D118 감사 F-2).

  // 이벤트 박리: '블록id.' prefix 를 벗겨 하위 그래프의 노드 id 로 되돌린다.
  // spawn 이벤트는 node 대신 template/source 를 쓰므로 그 필드들도 함께 박리(적대리뷰).
  const prefix = blockId + '.'
  const strip = (v) => (typeof v === 'string' && v.startsWith(prefix) ? v.slice(prefix.length) : null)
  const childEvents = useMemo(
    () => events
      .filter((ev) => strip(ev.node) !== null || strip(ev.template) !== null)
      .map((ev) => ({
        ...ev,
        ...(ev.event === 'spawn' && strip(ev.template) !== null ? {
          raw_template: ev.raw_template || ev.template,
          ...(ev.source ? { raw_source: ev.raw_source || ev.source } : {}),
          block_prefix: (ev.block_prefix || '') + prefix,
        } : {}),
        ...(strip(ev.node) !== null ? { node: strip(ev.node) } : {}),
        ...(strip(ev.template) !== null ? { template: strip(ev.template) } : {}),
        ...(strip(ev.source) !== null ? { source: strip(ev.source) } : {}),
      })),
    [events, prefix],  // eslint-disable-line react-hooks/exhaustive-deps
  )
  // stable 콜백 — ExecutionView 병합 effect identity 규약(무한 갱신 이력)
  const handleDrill = useCallback((bid, ref) => setNested({ blockId: bid, orgRef: ref }), [])

  const childDetail = useMemo(() => {
    if (!runDetail) return null
    const ex = Array.isArray(runDetail.node_executions)
      ? runDetail.node_executions
        .filter((e) => typeof e.node === 'string' && e.node.startsWith(prefix))
        .map((e) => ({ ...e, node: e.node.slice(prefix.length) }))
      : null
    let states = null
    if (runDetail.node_states && typeof runDetail.node_states === 'object') {
      const stripped = {}
      for (const [nid, rec] of Object.entries(runDetail.node_states)) {
        if (nid.startsWith(prefix)) stripped[nid.slice(prefix.length)] = rec
      }
      if (Object.keys(stripped).length) states = stripped
    }
    const skipped = Array.isArray(runDetail.skipped_nodes)
      ? runDetail.skipped_nodes
        .filter((nid) => typeof nid === 'string' && nid.startsWith(prefix))
        .map((nid) => nid.slice(prefix.length))
      : null
    if (!ex?.length && !states && !skipped?.length) return null
    const childNext = Number.isInteger(runDetail.next)
      ? events.slice(0, runDetail.next).filter((ev) => strip(ev.node) !== null || strip(ev.template) !== null).length
      : undefined
    return {
      ...runDetail,
      ...(ex ? { node_executions: ex } : {}),
      node_states: states || {},
      ...(skipped ? { skipped_nodes: skipped } : {}),
      ...(childNext !== undefined ? { next: childNext } : {}),
    }
  }, [runDetail, events, prefix]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <>
    <Modal onClose={onClose} label={`Organization ${blockId}`}
      className="w-[78vw] h-[72vh] overflow-hidden flex flex-col">
      <ModalHeader flush title={blockId} onClose={onClose}>
        <span className="chip font-mono">{orgRef}</span>
        <span className="text-xs text-dim">Organization · Read-only</span>
      </ModalHeader>
      <div className="flex-1 min-h-0">
        {err && (
          <div role="alert" className="p-8 text-center text-sm text-err">
            Could not load the referenced organization — {err}
            <div className="text-dim text-sm mt-1.5">The organization may have been deleted ({orgRef})</div>
          </div>
        )}
        {!err && !child && (
          <div className="p-8 flex justify-center text-sm text-dim"><ActivityIndicator label="Loading" live /></div>
        )}
        {child && (
          <ExecutionView
            structure={child}
            roster={roster}
            events={childEvents}
            runDetail={childDetail}
            onDrill={handleDrill}
            legend={false}
          />
        )}
      </div>
    </Modal>
    {/* 중첩 드릴다운은 형제로 — 나중에 마운트돼 스택 맨 위에 선다(Esc 는 그쪽부터) */}
    {nested && (
      <OrgDrilldown blockId={prefix + nested.blockId} orgRef={nested.orgRef} roster={roster}
        events={events} runDetail={runDetail} onClose={() => setNested(null)} />
    )}
    </>
  )
}
