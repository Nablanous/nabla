// 렌더 오류 울타리 — 한 화면(탭 pane·모달)에서 난 예외가 앱 루트 전체를 언마운트하지 않게 한다.
//
// React 는 잡히지 않은 렌더 오류가 나면 트리를 통째로 지운다. 이 저장소는 그 병을 두 번 겪었다
// (2026-07-31 훅 개수 회귀, 2026-09-25 설정 모달의 미선언 식별자 — D118 감사 F-1). 울타리는 탭마다·모달마다
// 하나씩 두어, 고장 난 자리만 오류 안내로 바꾸고 나머지 탭(저장 안 한 Build 편집·채팅 입력)은 살려 둔다.
//
// 모달 자리(`overlay` — ⌘K 팔레트·설정)의 안내는 공용 Modal 위에 뜬다(V2-F-13): role=dialog·이름·Esc·포커스 가두기와
// 되돌리기. Esc 는 Dismiss(있으면)와 같고, 없으면 Try again 이다.
//
// 보이는 것은 한 줄과 다음 동작이다(D723 · D736) — 원문과 컴포넌트 스택은 접힌 Details 안에서 복사해 버그 보고에 붙인다.
// Try again 은 화면을 새로 읽는 것이 아니라 오류 상태만 걷어 다시 그린다.
import { Component } from 'react'
import Modal from './Modal.jsx'
import Notice from './Notice.jsx'

const CALM = { error: null, stack: '' }

/** 버그 보고에 붙일 글 — 어느 화면인지 · 오류 원문 · (알면) 컴포넌트 스택 */
function reportOf(error, label, stack) {
  const message = String(error?.message || error)
  return [label ? `${label}: ${message}` : message, stack.trim()].filter(Boolean).join('\n\n')
}

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = CALM
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    const stack = info?.componentStack || ''
    console.error(`[${this.props.label || 'view'}] render failed`, error, stack)
    this.setState({ stack })
  }

  render() {
    const { error, stack } = this.state
    if (!error) return this.props.children
    const { label, overlay, onClose } = this.props
    const reset = () => this.setState(CALM)
    const close = onClose ? () => { reset(); onClose() } : null
    const title = `Couldn't show ${label || 'this screen'}`
    const line = (
      <Notice tone="err" surface="plain" title={title} detail={reportOf(error, label, stack)} detailsTestId="error-boundary-details" onClose={close}
        action={error?.reloadPage ? { label: 'Reload', onClick: () => window.location.reload() } : { label: 'Try again', onClick: reset }} />
    )
    if (overlay) {
      return <Modal onClose={close || reset} label={title} boxTestId="error-boundary" closeOnBackdrop={false} className="max-w-lg p-5">{line}</Modal>
    }
    return <div className="flex h-full items-center justify-center p-8"><div className="min-w-[min(20rem,100%)] max-w-md" data-testid="error-boundary">{line}</div></div>
  }
}
