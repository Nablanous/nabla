// 엔진 설정 창(D672, 계약 6c) - Agent Hub 가 런타임의 엔진 설정 페이지(`/nabla/engines/<id>` · `/nabla/engines/add`)를 Nabla 의 React 트리 안에 그린다(RuntimePage).
// 그 페이지가 로그인 · Runtime(실행 파일 · 홈 · 실행 인자) · Environment · Models · Reset · Remove from Chat 을 맡고, 켜고 끄는 스위치는 Agent Hub 의 것이라 이 창의 위에 선다.
// 세션 · 연결은 Chat 과 하나다. 닫으면 엔진 목록을 다시 읽는다 - 추가한 agent · 지운 agent · 로그인이 카드에 바로 선다.
import { useState } from 'react'
import { api } from '../../api.js'
import Modal, { ModalHeader } from '../../components/Modal.jsx'
import StateWord from '../../components/StateWord.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import { errorText } from '../../lib/errorText.js'
import { lazyComponent } from '../../lib/lazyComponent.jsx'
import { refreshChatEngines, setChatEngines } from '../engine-chat/engineStatus.js'
import { chatSetupProblem, engineStateWord } from './chatEngines.js'

// 런타임 묶음과 그 페이지는 이 창을 열 때 읽는다
const RuntimePage = lazyComponent(() => import('../chat/RuntimePage.jsx'))

/** Agent Hub 의 `Use in Chat` 한 줄 - 저장 중에는 고른 값을 보이고 멈춘다. 답은 목록 한 벌이라 그대로 놓는다. 아래 줄은 막힌 까닭(`why`)이 있을 때만 선다 */
export function UseInChatSwitch({ engine, locked = false, why = '', testId = 'chat-engine-use' }) {
  const [pending, setPending] = useState(null)
  const [err, setErr] = useState('')
  const checked = pending !== null ? pending : engine?.useInChat === true
  const save = async (next) => {
    if (pending !== null || !engine) return
    setPending(next)
    setErr('')
    try {
      setChatEngines(await api.engine.setEngine(engine.instanceId, next))
    } catch (e) {
      setErr(errorText(e, { doing: 'save this setting' }).line)
    } finally {
      setPending(null)
    }
  }
  return (
    <>
      <SwitchRow title="Use in Chat" checked={checked} disabled={pending !== null || (locked && !checked)} onChange={save} testId={testId}>
        {why || null}
      </SwitchRow>
      {err && <div role="alert" className="text-xs text-err px-4 py-3">{err}</div>}
    </>
  )
}

export function EngineStateRow({ engine, listing, refusal, onSetup, testId = 'chat-engine-state' }) {
  const word = engineStateWord(engine, listing, refusal)
  const label = chatSetupProblem(engine, refusal)?.action
  return (
    <div className="settings-row" data-testid={testId} data-word={word.word}>
      <div className="settings-row-text">
        <span className="settings-row-title">Status</span>
        {label && <div className="settings-row-desc">{word.title}</div>}
      </div>
      <StateWord tone={word.tone} title={word.title || undefined}>{word.word}</StateWord>
      {label && onSetup && <button type="button" className="link-btn text-sm" onClick={onSetup} data-testid="chat-engine-setup-action">{label}</button>}
    </div>
  )
}

/** 엔진의 설정 페이지(D672) - 창(EngineSetupDialog)과 엔진 전용 에이전트 상세의 `Chat settings` 묶음(D699 - 명세 3.6)이 같이 쓴다. `className` 은 칸의 높이다 */
export function EnginePage({ instanceId, title, className = 'h-[60vh] min-h-[320px]' }) {
  return (
    <div className={`relative flex flex-col rounded-md border border-line overflow-hidden bg-bg ${className}`}>
      <RuntimePage key={instanceId} path={`/nabla/engines/${encodeURIComponent(instanceId)}`} name="engine" title={title} className="flex-1 min-h-0" />
    </div>
  )
}

// 창은 `Add from agent registry…`(`/nabla/engines/add`)와 설치된 에이전트 상세의 `Chat settings…` 가 연다(D699 - 엔진 전용 에이전트는 상세 안의 묶음이다)
export default function EngineSetupDialog({ instanceId, title, engine = null, listing = null, locked = false, why = '', refusal, onSetup, onClose }) {
  const close = () => { refreshChatEngines(); onClose() }
  return (
    <Modal onClose={close} label={title} size={engine ? 'lg' : 'md'} padded boxTestId="engine-setup">
      <ModalHeader title={title} onClose={close} />
      {engine && (
        <div className="settings-group mb-3">
          <UseInChatSwitch engine={engine} locked={locked} why={why} />
          <EngineStateRow engine={engine} listing={listing} refusal={refusal} onSetup={onSetup} />
        </div>
      )}
      <EnginePage instanceId={instanceId} title={title} />
    </Modal>
  )
}
