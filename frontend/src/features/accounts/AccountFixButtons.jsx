// 막힌 계정의 조치 단추 - Open billing · Sign in(만료면 Sign in again) · Change folder · Retry.
// Settings 계정 줄과 Usage 카드가 같은 이름 · 같은 test id 로 쓴다. 데스크톱 앱에서는 셸 브리지(`desktopBilling`)로 시스템 브라우저를 연다.
import { useState } from 'react'
import { desktopBilling } from '../../lib/desktopBridge.js'

export function openExternalBilling(vendor, event) {
  const shell = vendor ? desktopBilling() : null
  if (!shell) return
  event.preventDefault()
  Promise.resolve().then(() => shell.open(vendor)).catch(() => {})
}

export default function AccountFixButtons({ id, vendor = null, actions, busy = false, changing = false, onLogin, onToggleChange, onRetry }) {
  const [retrying, setRetrying] = useState(false)
  const retry = async () => {
    setRetrying(true)
    try { await onRetry() } finally { setRetrying(false) }
  }
  return <>
    {actions.billing && actions.billingUrl && (
      <a href={actions.billingUrl} target="_blank" rel="noopener noreferrer"
        className="btn-secondary btn-sm" data-testid={`account-billing-${id}`}
        title="Open this provider's billing settings in your browser"
        onClick={(e) => openExternalBilling(vendor, e)}>Open billing</a>
    )}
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
