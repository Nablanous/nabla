// 외부 MCP 앱(Grok Bot · dot/ChatGPT · Muse · Claude Duet · 기타 OAuth 앱)을 열쇠 없이 OAuth 로 잇는 공용 블록.
// `mcpApps.js` 의 검증된 핸드오프 규칙만 쓰며, 외부 웹 링크는 `isSafeOpenLink` · 앱 링크는 `isSafeAppLink` 를 거친다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { IconCheck, IconChevronRight, IconCopy, IconLink } from '../icons.jsx'
import IconButton from '../IconButton.jsx'
import Notice from '../Notice.jsx'
import Button from '../ui/Button.jsx'
import { VERIFY_CONNECT_MESSAGE, hostedInviteNote, isSafeAppLink, isSafeOpenLink, mcpHandoffAction } from './mcpApps.js'

const COPY_FEEDBACK_MS = 1600

function CopyLine({ label, value, testId, copied, failed, onCopy }) {
  const done = copied === testId
  return (
    <>
      <div className="flex items-center gap-1.5 rounded-md border border-line bg-panel2 pl-2.5 pr-1 min-w-0">
        <code className="flex-1 min-w-0 break-all font-mono text-xs text-ink py-1.5 select-all" data-testid={testId}>{value}</code>
        <IconButton label={done ? 'Copied' : `Copy ${label}`} icon={done ? IconCheck : IconCopy} onClick={() => onCopy(value, testId)} />
      </div>
      {failed === testId && <p className="mt-1 text-xs text-err" role="alert">Could not copy. Try again, or select the text.</p>}
    </>
  )
}

function primaryLabel(app, action) {
  if (!action) return null
  if (action.kind === 'open') return action.label
  if (action.kind === 'copy-url') return action.label
  if (action.kind === 'copy-message') {
    return action.appLink || action.link ? `Copy message and open ${app.name}` : 'Copy message'
  }
  return action.label
}

/**
 * app - `mcpApps.js` 의 앱 항목(`quickAppForBot` 결과 등).
 * mcpUrl - `resolveMcpUrl(remote)` 가 확정한 안전한 https/loopback MCP 주소.
 * configured - 이 PC(게이트웨이 호스트)에 활성 OAuth 주소가 설정돼 있는가.
 * appLabel · steps · warn · unverified - 창에 맞춘 짧은 안내 문구(없으면 `app` 의 기본값을 쓴다).
 * inline - 창이 아니라 화면의 상세 칸 안에 선다(D760): 주 동작이 단계 글과 같은 왼쪽 선에서 시작하고 `Get …` 링크가 그 옆에 선다.
 * 데이터 출처 줄은 싣지 않는다 - 연결 창은 주 동작과 단계만 보이고, 출처는 Settings › Agent access 의 빠른 연결 패널(`McpQuickConnectApps`)이 말한다.
 */
export default function McpOAuthConnect({
  app,
  mcpUrl,
  configured = false,
  appLabel = null,
  steps = null,
  warn = null,
  unverified = null,
  inline = false,
  verifyMessage = VERIFY_CONNECT_MESSAGE,
  onStart = null,
  urlFieldTestId = 'connect-url-field',
  urlTestId = 'connect-url',
  stepsTestId = 'connect-steps',
  warnTestId = 'connect-warn',
  unverifiedTestId = 'connect-unverified',
  actionTestId = 'connect-primary-action',
  messageTestId = 'connect-message',
  verifyTestId = 'connect-verify-message',
}) {
  const action = useMemo(() => mcpHandoffAction(app, mcpUrl), [app, mcpUrl])
  const [copied, setCopied] = useState('')
  const [failed, setFailed] = useState('')
  const [byHand, setByHand] = useState(false)          // 손으로 복사하는 칸이 펴져 있다 - 복사가 막히면 저절로 펴지고 접는 것은 사람이다
  const timerRef = useRef(null)

  useEffect(() => () => {
    if (timerRef.current) clearTimeout(timerRef.current)
  }, [])

  const copy = async (value, slot) => {
    if (typeof value !== 'string' || !value) return false
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value)
        setFailed((now) => (now === slot ? '' : now))
        setCopied(slot)
        onStart?.()
        if (timerRef.current) clearTimeout(timerRef.current)
        timerRef.current = setTimeout(() => setCopied((now) => (now === slot ? '' : now)), COPY_FEEDBACK_MS)
        return true
      }
    } catch {
      // 클립보드 권한이 거부되면 아래에 재시도 안내를 남긴다
    }
    setFailed(slot)
    setByHand(true)
    return false
  }

  const openExternal = (url) => {
    if (!isSafeOpenLink(url)) return
    if (typeof window !== 'undefined') window.open(url, '_blank', 'noopener,noreferrer')
  }

  const openApp = (url) => {
    if (!isSafeAppLink(url) || typeof document === 'undefined') return
    const link = document.createElement('a')
    link.href = url
    link.rel = 'noopener noreferrer'
    link.click()
  }

  const handlePrimary = async () => {
    if (!action) return
    if (action.kind === 'open' && action.link) {
      onStart?.()
      openExternal(action.link)
      return
    }
    if (action.kind === 'copy-url' && action.copy) {
      const ok = await copy(action.copy.text, 'primary')
      if (ok && action.link) openExternal(action.link)
      return
    }
    if (action.kind === 'copy-message' && action.copy) {
      const ok = await copy(action.copy.text, 'primary')
      if (action.appLink) {
        onStart?.()
        openApp(action.appLink)
      } else if (ok && action.link) openExternal(action.link)
    }
  }

  const shownSteps = Array.isArray(steps) && steps.length ? steps : (app?.steps || [])
  const label = primaryLabel(app, action)
  const webFallback = action?.kind === 'copy-message' && action.appLink && action.link && isSafeOpenLink(action.link)
    ? action.link
    : null

  const [warnTitle, warnWhy] = (warn || '').split(/(?<=\.) (.*)/)          // 첫 문장이 제목이고 나머지는 흐린 까닭이다
  // 홀로 선 주 동작은 앞 아이콘을 든다(D742 2) - 복사하는 동작은 복사, 여는 것만 하는 동작은 링크, 복사한 뒤 잠깐은 확인 표시다
  const actionIcon = copied === 'primary' ? IconCheck : action?.kind === 'open' ? IconLink : IconCopy
  const invite = hostedInviteNote(mcpUrl)
  return (
    <div className="space-y-4">
      {invite && <p className="text-xs text-dim" data-testid="connect-invite-note">{invite}</p>}
      {action && label && (
        <div className={inline ? 'flex flex-wrap items-center gap-x-3 gap-y-1' : 'space-y-2'}>
          <Button
            variant="primary"
            solo
            icon={actionIcon}
            className={inline ? '-ml-3' : 'w-full justify-center'}
            onClick={handlePrimary}
            data-testid={actionTestId}
            data-app-link={action.appLink || undefined}
          >
            {copied === 'primary' ? 'Copied' : label}
          </Button>
          {failed === 'primary' && (
            <p className={`text-xs text-err ${inline ? 'order-last w-full' : ''}`} role="alert">
              Could not copy automatically. Copy the text below instead.
              {action.link && isSafeOpenLink(action.link) && (
                <>
                  {' '}
                  <a href={action.link} target="_blank" rel="noopener noreferrer" className="underline">
                    Open {app.name} ↗
                  </a>
                </>
              )}
            </p>
          )}
          {webFallback && (
            <a href={webFallback} target="_blank" rel="noopener noreferrer" className={`link-btn text-xs ${inline ? '' : 'block text-right'}`} data-testid={`${actionTestId}-web`}>
              Get {app.name} ↗
            </a>
          )}
        </div>
      )}

      {shownSteps.length > 0 && (
        <div className="space-y-1.5" data-testid={stepsTestId}>
          <div className="group-label">{appLabel ? `In ${appLabel}` : 'How to connect'}</div>
          <ol className="list-decimal space-y-1 pl-4 text-sm text-ink marker:text-dim">
            {shownSteps.map((text) => <li key={text}>{text}</li>)}
          </ol>
          {warn && <Notice tone="warn" surface="plain" title={warnTitle} testId={warnTestId}>{warnWhy}</Notice>}
          {unverified && <p className="text-xs text-dim" data-testid={unverifiedTestId}>{unverified}</p>}
        </div>
      )}

      {verifyMessage && action?.kind !== 'copy-message' && (
        <div className="space-y-1.5" data-testid={`${verifyTestId}-field`}>
          <div className="group-label">{`Confirm in ${appLabel || app?.name || 'your bot'}`}</div>
          <CopyLine label="confirmation message" value={verifyMessage} testId={verifyTestId} copied={copied} failed={failed} onCopy={copy} />
        </div>
      )}

      {/* 손으로 복사하는 길은 위 주 동작의 대안이라 테두리 상자가 아니라 홀로 선 보조 동작의 꼴(흐린 글자 + 꺾쇠)로 접혀 있다(D742 2) */}
      <details className="group/by-hand" open={byHand || undefined} onToggle={(e) => setByHand(e.currentTarget.open)} data-testid={urlFieldTestId}>
        <summary className={`btn-secondary btn-solo list-none select-none [&::-webkit-details-marker]:hidden ${inline ? '-ml-3' : ''}`}>
          Copy by hand
          <IconChevronRight className="group-open/by-hand:rotate-90" />
        </summary>
        <div className="mt-2 space-y-3">
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="group-label">MCP URL</span>
              <span className="chip">{configured ? 'Active' : 'Hosted URL'}</span>
            </div>
            <CopyLine label="MCP URL" value={mcpUrl} testId={urlTestId} copied={copied} failed={failed} onCopy={copy} />
          </div>
          {action?.kind === 'copy-message' && action.copy?.text && (
            <div className="space-y-1.5" data-testid={`${messageTestId}-field`}>
              <div className="group-label">Message</div>
              <CopyLine label="message" value={action.copy.text} testId={messageTestId} copied={copied} failed={failed} onCopy={copy} />
            </div>
          )}
        </div>
      </details>
    </div>
  )
}
