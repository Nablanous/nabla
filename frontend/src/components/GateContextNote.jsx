// 게이트 인계의 전문 보기(V2-F-1). `approval_required` 는 앞 2,000자(`context_preview`)만 싣고 전문 크기(`context_chars`)를
// 함께 보낸다. 잘렸으면 "Showing the first 2,000 of N characters" 와 전문 보기 버튼을 붙이고, 누르는 그때 서버의
// `gates/<node>-<회차>.md` 를 받아 창으로 보여 준다(`GET /api/runs/{id}/gates/{node}/{iteration}`). 잘리지 않았으면 아무것도
// 그리지 않는다 — 승인하는 사람이 머리만 보고 승인하던 사고(E-21)를 웹에서도 막는다.
//
// 네 자리가 쓴다: Build 승인 띠(ApprovalsBar) · 대화 보기 · 노드 패널의 받은 인계 · 업무 상세(ProgressDetail).
// 창은 portal 로 연다 — 업무 상세(창) 안의 노드 패널에서도 열리므로 바깥 창의 Tab 가두기와 겹치지 않게.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import Modal, { ModalHeader } from './Modal.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import ErrorState from './ui/ErrorState.jsx'

const num = (x) => Number(x).toLocaleString('en-US')

export default function GateContextNote({ runId, node, iteration, shown, total, className = '' }) {
  const [open, setOpen] = useState(false)
  if (!(total > shown) || !runId || !node || !(iteration >= 1)) return null
  return (
    <div className={`flex items-center gap-2 flex-wrap text-xs text-dim ${className}`} data-testid="gate-context-note">
      <span>Showing the first {num(shown)} of {num(total)} characters</span>
      <button type="button" onClick={() => setOpen(true)} className="link-btn">
        View full context
      </button>
      {open && <GateContextViewer runId={runId} node={node} iteration={iteration} onClose={() => setOpen(false)} />}
    </div>
  )
}

function GateContextViewer({ runId, node, iteration, onClose }) {
  const [state, setState] = useState({ loading: true, err: null, doc: null })
  useEffect(() => {
    let alive = true
    api.gateContext(runId, node, iteration)
      .then((doc) => { if (alive) setState({ loading: false, err: null, doc }) })
      .catch((e) => { if (alive) setState({ loading: false, err: e.message, doc: null }) })
    return () => { alive = false }
  }, [runId, node, iteration])
  const doc = state.doc
  return (
    <Modal onClose={onClose} label={`Full handoff for ${node}`} portal z="z-dialog" boxTestId="gate-context"
      className="w-[760px] max-w-[94vw] max-h-[85vh] flex flex-col overflow-hidden">
      <ModalHeader flush title={<>Full handoff · <span className="font-mono">{node}</span></>} onClose={onClose} closeLabel="Close full handoff">
        {iteration > 1 && <span className="text-sm text-dim shrink-0">iteration {iteration}</span>}
      </ModalHeader>
      <div className="flex-1 min-h-0 overflow-y-auto p-4">
        {state.loading && <ActivityIndicator label="Loading the full handoff…" />}
        {state.err && <ErrorState title="Couldn't load the full handoff" detail={state.err} />}
        {doc && (
          <>
            {doc.truncated && (
              <div className="mb-2 text-xs text-warn">
                Showing the first {num(doc.chars)} characters — the file ({num(doc.bytes)} bytes) is larger than the viewer limit.
              </div>
            )}
            <pre className="whitespace-pre-wrap break-words text-sm text-mut font-mono" data-testid="gate-context-text">{doc.text}</pre>
          </>
        )}
      </div>
    </Modal>
  )
}
