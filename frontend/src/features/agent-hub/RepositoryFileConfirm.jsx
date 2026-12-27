// 저장소 파일을 고치기 전에 묻는 창 — 확인 창(AskBox)과 같은 모양이다: 짧은 제목 · 한두 문장 · 오른쪽 아래 단추, 닫기 X 는 없다.
// 에이전트에 붙은 스킬 · Del 의 지시문 · Del 의 스킬이 같은 창을 쓰고, 부르는 쪽이 본문 문장(`body`)과 덧붙일 한 줄(`note`)을 준다.
// 공용 부품(Modal · ModalActions)만으로 짓는다 - 단추 겉모양은 공용 클래스 그대로라 그 클래스가 바뀌면 같이 따라간다.
// Esc · 배경 누름은 Cancel 과 같다. 열리면 Continue 에 포커스가 간다(AskBox 와 같다). Enter 는 여기서 끝낸다 - 닫힌 뒤 포커스가 돌아간 Save 가
// 같은 키로 다시 눌려 창이 또 뜨지 않게(AskBox 의 까닭과 같다). 파일 경로는 보이지 않는다(화면 문구 규칙 C10).
import { useEffect, useRef } from 'react'
import Modal, { ModalActions } from '../../components/Modal.jsx'

const TITLE = 'Modify the repository file?'

export default function RepositoryFileConfirm({ body, note = null, onCancel, onContinue }) {
  const continueRef = useRef(null)
  useEffect(() => { continueRef.current?.focus() }, [])
  return (
    <Modal onClose={onCancel} label={TITLE} size="sm" padded portal inertBackground boxTestId="skill-repo-confirm">
      <h2 className="text-base font-medium text-ink">{TITLE}</h2>
      <p className="text-sm text-mut mt-1.5">{body}</p>
      {note && <p className="text-sm text-mut mt-1">{note}</p>}
      <ModalActions>
        <button type="button" onClick={onCancel} className="btn-secondary">Cancel</button>
        <button type="button" ref={continueRef} onClick={onContinue} className="btn-primary btn-lg" data-testid="skill-repo-confirm-continue"
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); onContinue() } }}>
          Continue
        </button>
      </ModalActions>
    </Modal>
  )
}
