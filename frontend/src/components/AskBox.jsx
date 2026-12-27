// 작은 질문 상자 — 이름 입력과 확인. 브라우저 기본 다이얼로그(prompt·confirm·alert) 대신 쓴다(수정 루프 2).
//
// 네이티브 다이얼로그는 에이전트 브라우저·headless 에서 블로킹이고 Esc 로 안 닫히는 모달과
// 겹치면 조작 불가 지점이 된다. 이 상자는 화면 안의 요소라 스냅샷에 잡히고 Esc/Enter 가 통한다.
//   · initial 이 문자열이면 입력 상자(prompt 대체), null 이면 확인 상자(confirm 대체).
//   · cancelLabel 이 null 이면 OK 하나뿐인 알림(alert 대체).
// 호출 쪽은 `useAsk()` 로 Promise 를 받는 편이 짧다: `if (!(await askConfirm('…'))) return`.
import { useEffect, useRef, useState } from 'react'
import Modal, { ModalActions, ModalHeader } from './Modal.jsx'

// `useAsk` 를 컴포넌트 앞에 둔다 — 정적 훅 검사(test_frontend_hook_rules)가 소문자 훅 함수를
// 앞 컴포넌트 영역으로 합쳐 읽어 "조기 return 뒤의 훅" 으로 오인한다. 선언 함수라 호이스팅된다.
/** Promise 로 묻는다. 돌려주는 `askEl` 을 컴포넌트 JSX 어딘가에 한 번 그려 둔다. `dismiss()` 는 떠 있는 질문을 취소(Cancel · X · Esc 와 같다)로 닫는다 - 상자를 든 자리가
 *  숨어 상자가 보이지 않게 된 때 쓴다(안 닫으면 보이지 않는 채 `aria-modal` · 웹 뷰 덮개 · Esc 겹으로 남는다). 떠 있는 질문이 없으면 아무 일도 없다.
 *  질문은 한 번에 하나다 - 새 질문이 오면 떠 있던 질문은 취소로 끝난다(옛 판은 앞 Promise 를 풀지 않아, 그것을 기다리던 저장이 영영 멈췄다). */
export function useAsk() {
  const [ask, setAsk] = useState(null)
  const cancelRef = useRef(null)   // 떠 있는 질문을 취소 값으로 끝내는 함수
  const seq = useRef(0)            // 상자의 key - 질문이 바뀌면 상자를 새로 세워 앞 질문에 친 글이 남지 않게
  const dismiss = () => { cancelRef.current?.() }
  // cancelValue 는 그 질문의 취소 값이다 - 이름 null · 확인 false · 알림 true
  const open = (spec, cancelValue) => new Promise((resolve) => {
    cancelRef.current?.()
    let entry = null
    const finish = (value) => {
      if (cancelRef.current === cancel) cancelRef.current = null
      setAsk((cur) => (cur === entry ? null : cur))
      resolve(value)
    }
    const cancel = () => finish(cancelValue)
    entry = { ...spec, seq: ++seq.current, onOk: finish, onClose: cancel }
    cancelRef.current = cancel
    setAsk(entry)
  })
  const askText = (title, opts = {}) => open({ ...opts, title, initial: opts.initial ?? '' }, null)
  const askConfirm = (title, opts = {}) => open({ ...opts, title, initial: null }, false)
  const notify = (title, opts = {}) => open({ ...opts, title, initial: null, cancelLabel: null }, true)
  const askEl = ask ? <AskBox key={ask.seq} {...ask} /> : null
  return { askText, askConfirm, notify, askEl, dismiss }
}

export default function AskBox({ title, hint, initial = '', confirmLabel = 'OK', cancelLabel = 'Cancel',
                                 danger = false, onOk, onClose }) {
  const [v, setV] = useState(initial ?? '')
  const ref = useRef(null)
  const hasInput = initial !== null
  const startOnCancel = danger && !hasInput && cancelLabel !== null
  useEffect(() => { ref.current?.focus(); ref.current?.select?.() }, [])
  const ok = () => { if (hasInput && !v.trim()) return; onOk(hasInput ? v.trim() : true) }
  // 껍데기는 공용 Modal(body 포털) — 숨은 보기(display: none)나 좁은 창 목록 뒤에도 가려지지 않고 z-dialog 위로 뜬다. 스펙이 배경을 `ask-box` 로 찾는다.
  // 겉은 창의 규칙(D701 · 설계 2.4)이다 - 폭 sm(420px), 제목이 곧 질문, 그 아래 13px 보조 글, 오른쪽 정렬 단추(보조 → 주, 위험한 확인은 `btn-danger btn-lg`)
  return (
    <Modal portal onClose={onClose} label={title} z="z-dialog" testId="ask-box" size="sm" padded className="max-w-[92vw]">
      <ModalHeader title={title} onClose={onClose} className="mb-2" />
      {hint && <div className="text-sm text-mut whitespace-pre-wrap">{hint}</div>}
      {hasInput && (
        <input ref={ref} className="input mt-3" value={v} aria-label={title}
          onChange={(e) => setV(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); ok() } }} />
      )}
      <ModalActions>
        {cancelLabel !== null && <button ref={startOnCancel ? ref : null} onClick={onClose} className="btn-secondary">{cancelLabel}</button>}
        {/* Enter 는 여기서 끝낸다(preventDefault) — 기본 동작(버튼 클릭)까지 가면 ok 가 두 번 불리고,
            닫힌 뒤 포커스가 돌아간 버튼이 같은 키로 눌린다 */}
        <button ref={hasInput || startOnCancel ? null : ref} onClick={ok}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); ok() } }}
          className={danger ? 'btn-danger btn-lg' : 'btn-primary btn-lg'}>
          {confirmLabel}
        </button>
      </ModalActions>
    </Modal>
  )
}
