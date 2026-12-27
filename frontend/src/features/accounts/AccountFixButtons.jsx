// 막힌 계정의 조치 단추 - Sign in(만료면 Sign in again) · Change folder · Retry. Settings 계정 줄과 Usage 카드가 같은 이름 · 같은 test id 로 쓴다.
// 어떤 단추를 보일지는 `accountFix.fixActions` 가 정하고, 여기는 그리기만 한다. Change folder 가 여는 폼은 부른 쪽이 단추 아래에 둔다
// (`changing` 상태와 `ChangeFolderForm` 은 줄마다 부른 쪽이 든다).
import { useState } from 'react'

export default function AccountFixButtons({ id, actions, busy = false, changing = false, onLogin, onToggleChange, onRetry }) {
  const [retrying, setRetrying] = useState(false)
  const retry = async () => {
    setRetrying(true)
    try { await onRetry() } finally { setRetrying(false) }
  }
  return <>
    {actions.login && (
      <button className="btn-secondary btn-sm" disabled={busy} data-testid={`account-login-${id}`}
        title="Sign in with the official login command in a small terminal window here"
        onClick={onLogin}>{actions.loginLabel}</button>
    )}
    {actions.changeFolder && (
      <button className="btn-secondary btn-sm" disabled={busy} aria-expanded={changing} data-testid={`account-change-folder-${id}`}
        title="Point this account at a folder that is already signed in"
        onClick={onToggleChange}>Change folder</button>
    )}
    {actions.retry && (
      <button className="btn-secondary btn-sm" disabled={busy || retrying} data-testid={`account-retry-${id}`}
        title="Ask the provider for this account's usage again"
        onClick={retry}>{retrying ? 'Retrying…' : 'Retry'}</button>
    )}
  </>
}
