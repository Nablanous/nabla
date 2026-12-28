// 이미 등록된 종량 에이전트의 출력 상한 측정(D526) — 채팅의 Measure cap 과 Settings › Spend 의 Output cap measurements 가 연다. 예전에는 측정 창이
// Create agent › API model 의 Test 에만 있어, 비용 문의 처방("Run the measurement for this model in Settings")을 따를 자리가 없었다(2026-10-29 채팅 점검의 DeepSeek).
// 이 창이 하는 일은 측정 창(ProbeCostWindow)을 그 에이전트의 실행 선언으로 여는 것까지다: 누름 없는 첫 호출은 서버가 모델을 부르지 않고 창의 자료만 돌려주고
// (`spend_diagnostic.door`), 돈이 나가는 시험은 사람이 그 창의 단추를 누를 때만 나간다. 서버가 잴 것이 없다고 한 에이전트면 첫 호출도 보내지 않는다(`measurable`).
// 상한이 증명되면 사람이 그 창의 Save 로 증거를 저장한다(D835) - 그 뒤부터 이 에이전트의 시작이 비용 승인까지 간다.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { errorText } from '../lib/errorText.js'
import { openMeasurement } from '../lib/measureCap.js'
import ProbeCostWindow from './ProbeCostWindow.jsx'
import ErrorLine from './ErrorLine.jsx'
import Modal, { ModalHeader, ModalActions } from './Modal.jsx'

// `model` 은 목록이 고른 모델이거나 거절된 채팅 턴의 비용 짝 모델이다(없으면 에이전트가 고른 서브모델) — 흐름과 그 검사는 lib/measureCap.js `openMeasurement`
export default function MeasureCap({ agentId, name = '', model = null, onClose }) {
  const [state, setState] = useState({ phase: 'loading' })
  const who = String(name || '').trim() || agentId
  useEffect(() => {
    let live = true
    openMeasurement({ api, agentId, model, alive: () => live })
      .then((next) => { if (live && next) setState(next) })
      .catch((e) => { if (live) setState({ phase: 'error', err: errorText(e, { doing: 'open the measurement' }) }) })
    return () => { live = false }
  }, [agentId, model])
  if (state.phase === 'window') return <ProbeCostWindow entry={state.entry} first={state.first} onClose={(res) => onClose(res || null)} />
  return <Modal label={`Measure ${who}`} onClose={() => onClose(null)} testId="measure-cap-backdrop" boxTestId="measure-cap"
    className="w-full max-w-md p-5 space-y-3">
    <ModalHeader title={`Measure ${who}'s output cap`} />
    {state.phase === 'loading' && <p className="text-sm text-dim" role="status">Opening the measurement…</p>}
    {state.phase === 'note' && <p className="text-sm text-ink" data-testid="measure-cap-note">{state.text}</p>}
    {state.phase === 'error' && <ErrorLine text={state.err.line} raw={state.err.detail} textTestId="measure-cap-error" />}
    <ModalActions>
      <button type="button" className="btn-secondary" data-testid="measure-cap-close" onClick={() => onClose(null)}>Close</button>
    </ModalActions>
  </Modal>
}
