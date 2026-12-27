// 줄 안의 Hermes 개인 에이전트 연결 카드 — `SignInCard.jsx` · `InstallCard.jsx` 와 같은 `.inline-panel` 꼴이다.
// 클릭 몇 번으로 Hermes 를 Nabla 개인 에이전트로 잇고 검증한다(CLI · 설정 파일 편집 없음).
// 실패하면 짧은 비기술 안내와 재시도(Retry) · 복구 길을 보인다(docs/design-standard.md).
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import { Button, ErrorState } from '../../../components/ui/index.js'
import { askAnswer } from '../../../lib/lastAnswers.js'
import { keepHermesAnswer, withChatReady } from './hermesAnswer.js'
import { hermesConnectView, selectedProfileOf } from './hermesConnectModel.js'

/**
 * `inline` - Providers 줄 안의 `.inline-panel`(기본 참). 창 안이면 거짓.
 * `installEvidence` - 부모(ConnectSettings)의 공통 설치 근거(`hermesInstallEvidence`). 알 수 없음·확인 중·양성 충돌 시 미설치/Install CTA 를 숨긴다.
 * `onRecheck` - Check again 시 부모의 설치 표 조회도 함께 다시 읽는다.
 * `onConnected(status)` - 연결 검증이 끝났다(목록 새로고침 · 토스트).
 * `onDisconnected(status)` - 연결을 끊었다.
 * `onStatusChange(status)` - 상태 재확인 결과를 부모에 알린다.
 * `onClose` - 카드를 접는다.
 * `onInstall` - 설치 카드 열기(Hermes 미설치 확정 시).
 */
export default function HermesConnectCard({
  inline = true,
  initialStatus = null,
  installEvidence = null,
  onRecheck = null,
  onConnected = null,
  onDisconnected = null,
  onStatusChange = null,
  onClose = null,
  onInstall = null,
  testId = 'hermes-connect-card',
}) {
  const [status, setStatus] = useState(initialStatus)
  const [profile, setProfile] = useState(() => selectedProfileOf(initialStatus, '', { preferStatus: true }))
  const [busy, setBusy] = useState(false)
  const [disconnecting, setDisconnecting] = useState(false)
  const [error, setError] = useState(null)
  const [errorOp, setErrorOp] = useState(null)
  const userPicked = useRef(false)

  useEffect(() => {
    if (!initialStatus || busy || disconnecting) return
    setStatus(initialStatus)
    setProfile((cur) => selectedProfileOf(initialStatus, cur, { preferStatus: !userPicked.current }))
  }, [initialStatus, busy, disconnecting])

  const checkStatus = useCallback(async ({ includeParent = false } = {}) => {
    setError(null)
    setErrorOp(null)
    if (includeParent && onRecheck) Promise.resolve(onRecheck()).catch(() => {})
    const asked = askAnswer()
    try {
      const next = await api.hermesConnectStatus({ cachedOnly: includeParent && Boolean(onRecheck) })
      keepHermesAnswer(next, asked)
      userPicked.current = false
      setStatus((prev) => withChatReady(prev, next))
      setProfile(selectedProfileOf(next, '', { preferStatus: true }))
      onStatusChange?.(next)
    } catch (e) {
      setError(e)
      setErrorOp('status')
    }
  }, [onStatusChange, onRecheck])

  // 부모가 상태를 모른 채 열었으면 한 번 묻는다 - 부모가 다시 그려질 때마다(콜백이 새로 선다) 다시 묻지 않는다
  useEffect(() => {
    if (!initialStatus) checkStatus()
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps

  const connect = async () => {
    if (busy || disconnecting) return
    setBusy(true)
    setError(null)
    setErrorOp(null)
    const asked = askAnswer()
    try {
      const next = await api.connectHermes(profile ? { profile } : {})
      keepHermesAnswer(next, asked)
      userPicked.current = false
      setStatus(next)
      setProfile((cur) => selectedProfileOf(next, cur, { preferStatus: true }))
      onConnected?.(next)
    } catch (e) {
      setError(e)
      setErrorOp('connect')
    } finally {
      setBusy(false)
    }
  }

  const disconnect = async () => {
    if (busy || disconnecting) return
    setDisconnecting(true)
    setError(null)
    setErrorOp(null)
    const asked = askAnswer()
    try {
      const next = await api.disconnectHermes(profile ? { profile } : {})
      keepHermesAnswer(next, asked)
      userPicked.current = false
      setStatus(next)
      setProfile((cur) => selectedProfileOf(next, cur, { preferStatus: true }))
      onDisconnected?.(next)
    } catch (e) {
      setError(e)
      setErrorOp('disconnect')
    } finally {
      setDisconnecting(false)
    }
  }

  const view = hermesConnectView(status, { busy, disconnecting, error, errorOp, installEvidence })
  const profiles = Array.isArray(status?.profiles) ? status.profiles : []
  const profileOptions = profile && !profiles.some((p) => p?.name === profile)
    ? [{ id: `selected:${profile}`, name: profile, active: false }, ...profiles]
    : profiles
  const showProfiles = profileOptions.length > 1 && (view.stage === 'ready' || view.stage === 'connected')
  const recheckAll = () => checkStatus({ includeParent: true })
  const retryFailed = view.retryOp === 'disconnect' ? disconnect
    : view.retryOp === 'status' ? recheckAll : connect

  return (
    <div className={inline ? 'inline-panel' : 'space-y-3'} data-testid={testId} data-stage={view.stage}>
      {view.stage === 'failed' ? (
        <div className="space-y-2.5" data-testid="hermes-connect-error" data-retry-op={view.retryOp || undefined}>
          <ErrorState
            surface="plain"
            title={view.title}
            detail={view.rawDetail}
            onRetry={retryFailed}
          />
          <p className="text-xs text-mut">{view.detail}</p>
          <div className="flex items-center gap-2 flex-wrap">
            {view.action === 'install' && onInstall && (
              <Button variant="primary" size="sm" onClick={onInstall} data-testid="hermes-connect-install">Install Hermes</Button>
            )}
            {view.retryOp !== 'status' && (
              <Button variant="secondary" size="sm" onClick={recheckAll} data-testid="hermes-connect-recheck">Check again</Button>
            )}
            {onClose && <Button variant="ghost" size="sm" onClick={onClose} data-testid="hermes-connect-close">Close</Button>}
          </div>
        </div>
      ) : (
        <>
          <div className="flex items-start gap-2 min-w-0">
            {(view.stage === 'checking' || view.stage === 'connecting' || view.stage === 'disconnecting') && (
              <ActivityIndicator className="text-dim mt-0.5" live label="" />
            )}
            <div className="min-w-0">
              <div className="text-sm font-medium text-ink" role="status" data-testid="hermes-connect-step">
                {view.title}
              </div>
              {view.detail && (
                <div className="text-xs text-dim mt-0.5" data-testid="hermes-connect-detail">
                  {view.detail}
                </div>
              )}
            </div>
          </div>

          {showProfiles && (
            <label className="flex items-center gap-2 text-xs text-mut">
              <span>Profile</span>
              <select
                className="input w-auto"
                value={profile}
                disabled={busy || disconnecting}
                aria-label="Hermes profile"
                data-testid="hermes-connect-profile"
                onChange={(e) => { userPicked.current = true; setProfile(e.target.value) }}
              >
                {profileOptions.map((p) => (
                  <option key={p.id || p.name} value={p.name}>
                    {p.name}{p.active ? ' (active)' : ''}
                  </option>
                ))}
              </select>
            </label>
          )}

          <div className="flex items-center gap-2 flex-wrap">
            {view.stage === 'ready' && (
              <Button variant="primary" size="sm" busy={busy} onClick={connect} data-testid="hermes-connect-go">
                {view.primaryLabel}
              </Button>
            )}
            {view.stage === 'connected' && (
              <Button variant="secondary" size="sm" busy={busy} onClick={connect} data-testid="hermes-connect-reconnect">
                {view.primaryLabel}
              </Button>
            )}
            {view.stage === 'not-installed' && onInstall && (
              <Button variant="primary" size="sm" onClick={onInstall} data-testid="hermes-connect-install">
                Install Hermes
              </Button>
            )}
            {(view.stage === 'not-installed' || view.stage === 'setup-needed' || view.stage === 'unknown') && (
              <Button variant="secondary" size="sm" onClick={recheckAll} data-testid="hermes-connect-recheck">
                Check again
              </Button>
            )}
            {view.canDisconnect && (
              <Button variant="danger" size="sm" busy={disconnecting} onClick={disconnect} data-testid="hermes-connect-disconnect">
                Disconnect
              </Button>
            )}
            {onClose && (
              <Button variant="ghost" size="sm" disabled={busy || disconnecting} onClick={onClose} data-testid="hermes-connect-close">
                {view.stage === 'connected' ? 'Done' : 'Cancel'}
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  )
}
