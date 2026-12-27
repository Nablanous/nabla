// 외부 MCP 앱에서 Nabla 로 바로 연결하는 Settings 패널 부품.
// `mcpApps.js` 의 검증된 핸드오프 규칙만 사용하며, 링크 열기는 모두 `isSafeOpenLink` 와 `noopener,noreferrer` 를 거친다.
import { useEffect, useMemo, useRef, useState } from 'react'
import AgentLogo from '../AgentLogo.jsx'
import InfoTip from '../InfoTip.jsx'
import { IconCheck, IconCopy, IconPlug } from '../icons.jsx'
import {
  MCP_QUICK_APPS,
  hostedInviteNote,
  isConfiguredMcpUrl,
  isSafeAppLink,
  isSafeOpenLink,
  mcpDataSourceLabel,
  mcpHandoffAction,
  resolveMcpUrl,
} from './mcpApps.js'

const COPY_FEEDBACK_MS = 2500

function AppIcon({ app }) {
  return (
    <span className="flex size-6 shrink-0 items-center justify-center">
      {app.icon
        ? <AgentLogo provider={app.icon.provider || null} service={app.icon.service || null} agentRef={app.icon.agentRef || null} size={app.icon.service ? 24 : 20} />
        : <IconPlug size={18} className="text-mut" />}
    </span>
  )
}

export default function McpQuickConnectApps({ remote = null }) {
  const mcpUrl = useMemo(() => resolveMcpUrl(remote), [remote])
  const configured = useMemo(() => isConfiguredMcpUrl(remote), [remote])
  const dataSource = useMemo(() => mcpDataSourceLabel(mcpUrl, { configured }), [mcpUrl, configured])
  const invite = hostedInviteNote(mcpUrl)
  const [selectedId, setSelectedId] = useState(MCP_QUICK_APPS[0].id)
  const [copiedKey, setCopiedKey] = useState(null)
  const [statusMsg, setStatusMsg] = useState('')
  const [copyFailed, setCopyFailed] = useState(false)
  const timerRef = useRef(null)

  useEffect(() => () => {
    if (timerRef.current) clearTimeout(timerRef.current)
  }, [])

  const selectedApp = useMemo(
    () => MCP_QUICK_APPS.find((app) => app.id === selectedId) || MCP_QUICK_APPS[0],
    [selectedId],
  )
  const action = useMemo(() => mcpHandoffAction(selectedApp, mcpUrl), [selectedApp, mcpUrl])

  const flashStatus = (key, message) => {
    if (timerRef.current) clearTimeout(timerRef.current)
    setCopiedKey(key)
    setStatusMsg(message)
    timerRef.current = setTimeout(() => {
      setCopiedKey(null)
      setStatusMsg('')
    }, COPY_FEEDBACK_MS)
  }

  const copyText = async (key, text, message) => {
    if (typeof text !== 'string' || !text) return false
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text)
        setCopyFailed(false)
        flashStatus(key, message)
        return true
      }
    } catch {
      // 클립보드 권한이 거부되면 아래 상태로 조용히 알린다
    }
    setCopyFailed(true)
    flashStatus(null, 'Clipboard unavailable')
    return false
  }

  const openExternal = (url) => {
    if (!isSafeOpenLink(url)) return
    if (typeof window !== 'undefined') window.open(url, '_blank', 'noopener,noreferrer')
  }

  const triggerApp = async (app) => {
    setSelectedId(app.id)
    setCopyFailed(false)
    const nextAction = mcpHandoffAction(app, mcpUrl)
    if (!nextAction) return
    if (nextAction.kind === 'open' && nextAction.link) {
      openExternal(nextAction.link)
      return
    }
    if (nextAction.kind === 'copy-url' && nextAction.copy) {
      const ok = await copyText(`app-${app.id}`, nextAction.copy.text, nextAction.copy.status)
      if (ok && nextAction.link) openExternal(nextAction.link)
      return
    }
    if (nextAction.kind === 'copy-message' && nextAction.copy) {
      await copyText(`app-${app.id}`, nextAction.copy.text, nextAction.copy.status)
    }
  }

  return (
    <div className="space-y-1.5" data-testid="mcp-quick-connect">
      {/* 데이터 출처는 늘 보이는 줄이 아니라 제목 옆 ⓘ 다(D752) - 이 패널 한 곳만 말한다(D742) */}
      <h3 className="text-base font-medium text-ink">
        Use Nabla in another app (MCP){' '}<InfoTip label="MCP data source" text={dataSource} />
      </h3>

      <div className="settings-group">
        <div className="settings-row">
          <div className="settings-row-text">
            <span className="settings-row-title">MCP server URL</span>
            <code className="block font-mono text-xs text-dim break-all select-all" data-testid="mcp-quick-url">
              {mcpUrl}
            </code>
            {invite && <span className="settings-row-desc" data-testid="mcp-quick-invite-note">{invite}</span>}
          </div>
          <button
            type="button"
            className="btn-secondary btn-sm shrink-0"
            onClick={() => copyText('url', mcpUrl, 'URL copied')}
            data-testid="mcp-copy-url"
          >
            {copiedKey === 'url' ? <IconCheck size={12} /> : <IconCopy size={12} />}
            {copiedKey === 'url' ? 'Copied' : 'Copy MCP URL'}
          </button>
        </div>

        <div className="py-3 space-y-3">
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-1">
            {MCP_QUICK_APPS.map((app) => {
              const active = app.id === selectedApp.id
              return (
                <button
                  key={app.id}
                  type="button"
                  aria-pressed={active}
                  data-testid={`mcp-app-${app.id}`}
                  onClick={() => triggerApp(app)}
                  className="mcp-app"
                >
                  <AppIcon app={app} />
                  <span className="min-w-0 flex-1 truncate">{app.name}</span>
                </button>
              )
            })}
          </div>

          {action && (
            <div className="space-y-2.5 px-2" data-testid="mcp-quick-detail">
              <div className="space-y-1">
                {selectedApp.steps.map((step) => (
                  <p key={step} className="text-sm text-mut">{step}</p>
                ))}
              </div>
              {statusMsg && (
                <span className={`chip ${copyFailed ? 'chip-warn' : ''}`} role="status" data-testid="mcp-quick-status">
                  {statusMsg}
                </span>
              )}

              {action.kind === 'open' && action.link && (
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    onClick={() => openExternal(action.link)}
                    data-testid="mcp-handoff-open"
                  >
                    {action.label}
                  </button>
                </div>
              )}

              {action.kind === 'copy-url' && action.copy && (
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className={action.link ? 'btn-primary btn-sm' : 'btn-secondary btn-sm'}
                    onClick={async () => {
                      const ok = await copyText(`detail-${selectedApp.id}`, action.copy.text, action.copy.status)
                      if (ok && action.link) openExternal(action.link)
                    }}
                    data-testid="mcp-handoff-copy-url"
                  >
                    {copiedKey === `detail-${selectedApp.id}` ? <IconCheck size={12} /> : <IconCopy size={12} />}
                    {action.label}
                  </button>
                  {copyFailed && action.link && isSafeOpenLink(action.link) && (
                    <a
                      href={action.link}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="btn-secondary btn-sm"
                      data-testid="mcp-handoff-open-fallback"
                    >
                      Open {selectedApp.name} ↗
                    </a>
                  )}
                </div>
              )}

              {action.kind === 'copy-message' && action.copy && (
                <div className="space-y-2.5">
                  <div className="rounded-lg bg-panel2 px-3 py-2 flex items-start justify-between gap-2">
                    <code className="font-mono text-xs text-ink break-all select-all" data-testid="mcp-grok-message">
                      {action.copy.text}
                    </code>
                    <button
                      type="button"
                      className="btn-secondary btn-sm shrink-0"
                      onClick={() => copyText('grok-msg', action.copy.text, action.copy.status)}
                      data-testid="mcp-copy-message"
                    >
                      {copiedKey === 'grok-msg' ? <IconCheck size={12} /> : <IconCopy size={12} />}
                      {copiedKey === 'grok-msg' ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {action.appLink && isSafeAppLink(action.appLink) && (
                      <a
                        href={action.appLink}
                        className="btn-primary btn-sm"
                        data-testid="mcp-grok-app-link"
                      >
                        Open {selectedApp.name} app
                      </a>
                    )}
                    {action.link && isSafeOpenLink(action.link) && (
                      <a
                        href={action.link}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={action.appLink ? 'btn-secondary btn-sm' : 'btn-primary btn-sm'}
                        data-testid="mcp-grok-web-link"
                      >
                        {selectedApp.id === 'grok-bot' ? 'Get Grok Bot (x.ai/bot)' : `Open ${selectedApp.name}`}
                      </a>
                    )}
                  </div>
                </div>
              )}

              {action.kind === 'commands' && action.commands && (
                <div className="space-y-2">
                  {action.commands.map((cmd, idx) => {
                    const key = `cmd-${selectedApp.id}-${idx}`
                    const done = copiedKey === key
                    return (
                      <div key={cmd} className="rounded-lg bg-panel2 px-3 py-2 flex items-center justify-between gap-2">
                        <code className="font-mono text-xs text-ink break-all select-all" data-testid={`mcp-cmd-${idx}`}>
                          {cmd}
                        </code>
                        <button
                          type="button"
                          className="btn-secondary btn-sm shrink-0"
                          onClick={() => copyText(key, cmd, 'Command copied')}
                          data-testid={`mcp-copy-cmd-${idx}`}
                        >
                          {done ? <IconCheck size={12} /> : <IconCopy size={12} />}
                          {done ? 'Copied' : 'Copy'}
                        </button>
                      </div>
                    )
                  })}
                  {action.commands.length > 1 && (
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      onClick={() => copyText(`cmd-all-${selectedApp.id}`, action.copy.text, action.copy.status)}
                      data-testid="mcp-copy-all-commands"
                    >
                      {copiedKey === `cmd-all-${selectedApp.id}` ? <IconCheck size={12} /> : <IconCopy size={12} />}
                      {copiedKey === `cmd-all-${selectedApp.id}` ? 'Copied' : 'Copy all commands'}
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
