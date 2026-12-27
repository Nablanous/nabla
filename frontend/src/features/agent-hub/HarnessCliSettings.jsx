// 에이전트 상세의 CLI 설정(D695 → D724) - 그 CLI 의 사용자 범위 설정을 허용 목록으로 요약한 읽기 전용 줄들이다. 읽기는 한 번이고 보이는 자리가 둘이다:
// 훅과 권한 모드(읽기 실패도)는 본문(`CliStatusRows`), 나머지와 읽은 파일의 경로는 Advanced(`CliSettingsRows`)다. 보일 설정이 없는 CLI 에는 줄이 없다
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { errorText } from '../../lib/errorText.js'

const STATUS_KEYS = ['hooks', 'permissions.defaultMode', 'ui.permission_mode']
// Codex 의 권한 모드는 설정 둘이고, 뒤의 셋은 OpenCode · Droid · Grok Build 의 것이다
const MODE_KEYS = ['permissions.defaultMode', 'approval_policy', 'sandbox_mode', 'permission', 'autonomy', 'ui.permission_mode']
const MODES = {
  default: 'Ask first', acceptEdits: 'Accept edits', plan: 'Plan', auto: 'Auto', dontAsk: "Don't ask", bypassPermissions: 'Full access',
  untrusted: 'Ask first', 'on-request': 'Ask when needed', 'on-failure': 'Ask after a failure', never: "Don't ask",
  'read-only': 'Read-only', 'workspace-write': 'Edit project files', 'danger-full-access': 'Full access',
  ask: 'Ask first', allow: "Don't ask", deny: 'Deny', 'always-approve': 'Full access',
  off: 'Ask first', low: 'Low autonomy', medium: 'Medium autonomy', high: 'High autonomy',
}

/** 그 CLI 의 설정 `{ loading, error, items, source, retry }`. `agentId` 가 없으면(CLI 가 아닌 에이전트) 읽지 않는다 */
export function useCliSettings(agentId) {
  const [result, setResult] = useState(null)
  const [reads, setReads] = useState(0)
  useEffect(() => {
    if (!agentId) return undefined
    let stale = false
    api.agentSettings(agentId)
      .then((data) => { if (!stale) setResult({ agentId, reads, data }) })
      .catch((error) => { if (!stale) setResult({ agentId, reads, error }) })
    return () => { stale = true }
  }, [agentId, reads])
  const read = result?.agentId === agentId && result?.reads === reads ? result : null
  // 서버 답의 꼴은 여기서 한 번 고른다 - 줄 목록이 없는 답(옛 서버 · 다른 꼴)은 빈 목록이다
  const items = Array.isArray(read?.data?.items) ? read.data.items : []
  const failed = read?.error || read?.data?.error
  return {
    loading: Boolean(agentId) && !read,
    error: failed ? { line: "Couldn't load the CLI settings", detail: errorText(failed).detail } : null,
    items,
    source: items.length && read.data.exists === true ? read.data.source || null : null,
    retry: () => setReads((n) => n + 1),
  }
}

export function cliStatusItems({ items }) {
  const modes = items.filter((item) => MODE_KEYS.includes(item.key)).map((item) => MODES[item.value] || item.value)
  return [
    items.find((item) => item.key === 'hooks'),
    modes.length > 0 && { key: 'mode', label: 'Permission mode', value: modes.join(' · ') },
  ].filter(Boolean)
}

// 홈 폴더의 경로 · 설정 값에는 계정 메일이 들 수 있다(D703)
const ItemRow = ({ item }) => (
  <div className="settings-row">
    <span className="settings-row-title">{item.label}</span>
    <PrivateInline className={`min-w-0 break-words text-right text-sm text-mut${item.mono === true ? ' font-mono' : ''}`} text={item.value} />
  </div>
)

export const CliStatusRows = ({ settings }) => (settings.error
  ? <StudioError error={settings.error} onRetry={settings.retry} className="px-4 py-3" testId="agent-cli-error" />
  : cliStatusItems(settings).map((item) => <ItemRow key={item.key} item={item} />))

export function CliSettingsRows({ settings }) {
  if (settings.loading) return <div className="px-4 py-3"><ActivityIndicator label="Loading CLI settings" live className="text-xs text-dim" /></div>
  const { source } = settings
  return (
    <>
      {settings.items.filter((item) => !STATUS_KEYS.includes(item.key)).map((item) => <ItemRow key={item.key} item={item} />)}
      {source && (
        <div className="flex flex-wrap items-center gap-2 px-4 py-2 text-xs text-dim" data-testid="cli-settings-source">
          <PrivateInline className="min-w-0 font-mono break-all" text={source} />
          <button type="button" className="btn-ghost btn-sm" data-testid="cli-settings-copy-path"
            onClick={() => { try { navigator.clipboard?.writeText(source)?.catch?.(() => {}) } catch { /* 경로는 화면에 그대로 있다 */ } }}>Copy path</button>
        </div>
      )}
    </>
  )
}
