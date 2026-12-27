// 에이전트 상세의 `Servers and plugins` 묶음 — 그 에이전트의 하네스가 자기 설정에 들고 있는 MCP 서버와 플러그인(`backend/harness_inventory`).
//
// 각 CLI 에서 `/mcp` 를 쳐서 보던 것을 하네스마다 맞는 방식으로 읽어 한 화면에 모은다. 설정 층은 보기가 열려 있고 창이 보이는 동안 30초마다 다시 읽는다
// (서버를 띄우지 않는다). 연결 확인은 서버를 실제로 띄우므로(`npx` 서버는 내려받기까지 한다) `Check connections` 를 누를 때만 돈다 — 확인 수단이 없는 하네스에는
// 단추가 없다.
// 줄은 이름 · 짧은 전송/대상 · 스위치뿐이고, 연결을 확인했으면 그 결과가 스위치 앞에 낱말로 선다(D699 의 글 줄이기 · D786). 어떻게 읽었는가 · 스위치가 바꾸는 범위 · 어디서 들여온 서버인가(`from Claude Code`) ·
// 바꿀 수 없는 까닭은 화면에 늘어놓지 않는다 - 바꿀 수 없는 줄은 꺼진 스위치 대신 스위치가 없고, 그 까닭은 줄의 툴팁이다(`rowTip`).
// D693 - 스위치는 그 CLI 자기 설정(이 PC 의 그 CLI 전체, 터미널 포함)을 바꾼다. 저장하는 동안은 그 줄만 기다리고(초점은 스위치에 남는다), 실패했거나 바꾼 뒤 다시 읽어
// 확인하지 못했으면(`note`) 그 줄에 짧은 한 줄을 적는다. CLI 가 낸 까닭 · 서버의 오류 글은 접힌 `Details` 에만 있다.
// 하네스가 이 보기를 모르면(`supported: false`) 아무것도 그리지 않고 `onSupported(false)` 로 알린다 - 상세가 그 묶음째 걷는다. 플러그인 체계가 없는 하네스는 Plugins 묶음이 없다.
// D662 4 - MCP servers · Plugins 는 Apps 와 같은 도구 묶음(ToolGroup)이고 줄은 같은 `px-4 py-3` 줄이다. 읽는 동안은 줄 꼴의 뼈대다.
// 대상 · 오류 · 툴팁은 그 CLI 의 설정 폴더 경로를 실을 수 있다(`C:\Profiles\work@example.test\.claude.json`) - 글 속 주소만 가린 글로, 툴팁은 주소를 뺀 글로 단다(D703)
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { PrivateInline } from '../../components/PrivateText.jsx'
import StateWord from '../../components/StateWord.jsx'
import Switch from '../../components/Switch.jsx'
import { IconLayers, IconServer } from '../../components/icons.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button } from '../../components/ui/index.js'
import { outerLabel } from '../../lib/privateText.js'
import { studioError } from '../../lib/studioError.js'
import { canSwitch, needsFix, pluginLine, rowTip, serverLine, serverRows, statusOf, switchLabel } from './harnessView.js'
import ToolGroup, { ToolRowsSkeleton } from './ToolGroup.jsx'

const POLL_MS = 30000

// 제목 옆의 수 - 읽지 못했으면 0 이 아니라 모름이다(수를 달지 않는다)
const countOf = (items, error) => (items.length === 0 && error ? null : items.length)

// 줄의 스위치. 저장하는 동안은 끄지 않고(초점이 body 로 떨어진다) `aria-busy` 로 두고 누름만 막는다
function RowSwitch({ name, on, pending, onChange }) {
  return (
    <span className="shrink-0 flex items-center gap-2 pt-0.5">
      {pending && <span className="text-xs text-dim" data-testid="inventory-switch-pending">Saving…</span>}
      <Switch checked={on} onChange={onChange} onClick={(event) => { if (pending) event.preventDefault() }}
        aria-label={switchLabel(name, on)} aria-busy={pending || undefined} testId="inventory-switch" />
    </span>
  )
}

// 고칠 것이 있는 서버(실패 · 로그인 필요)의 상태 낱말 - 그 CLI 가 낸 까닭은 접어 둔다
function Problem({ tone, label, detail }) {
  const word = <StateWord tone={tone}>{label}</StateWord>
  if (!detail) return <p className="text-xs mt-0.5">{word}</p>
  return (
    <details className="text-xs text-mut mt-0.5">
      <summary className="cursor-pointer select-none">{word}</summary>
      <span className="break-words"><PrivateInline text={detail} /></span>
    </details>
  )
}

// 줄 하나의 몸 - 이름 · 둘째 글(도구 수나 판), 그 아래 고칠 것(`problem`)과 스위치 뒤의 한 줄(`said` - 거절이거나, 바꿨지만 확인하지 못했다는 `unsure`).
// `word` 면 상태 낱말이 스위치 앞에 보이고, 아니면 읽어 주는 글로만 있다
function ItemRow({ testId, status, tone, label, word = false, name, line, problem = null, tip, said, children = null }) {
  return (
    <li className="flex items-start gap-3 px-4 py-3" data-testid={testId} data-status={status} title={outerLabel(tip) || undefined}>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className="text-sm text-ink truncate">{name}</span>
          {line && <span className="text-xs text-mut truncate"><PrivateInline text={line} /></span>}
          {!word && !problem && <span className="sr-only">{label}</span>}
        </div>
        {problem}
        {said === 'unsure'
          ? <p className="text-xs text-warn mt-0.5" role="status" data-testid="inventory-switch-note">Couldn&apos;t confirm the change</p>
          : <StudioError error={said} className="mt-0.5" testId="inventory-switch-error" />}
      </div>
      {word && <StateWord tone={tone} className="shrink-0 pt-0.5">{label}</StateWord>}
      {children}
    </li>
  )
}

function ServerRow({ row, pending, said, onSwitch }) {
  const status = statusOf(row.status)
  const fix = needsFix(row)
  return (
    <ItemRow testId="inventory-server" status={row.status} tone={status.tone} label={status.label} name={row.name} line={serverLine(row)}
      word={!fix && (row.checked || row.status === 'pending')} problem={fix && <Problem tone={status.tone} label={status.label} detail={row.detail} />} tip={rowTip(status.label, (fix ? '' : row.detail) || row.target, row)} said={said}>
      {canSwitch(row) && <RowSwitch name={row.name} on={row.on} pending={pending} onChange={(next) => onSwitch(row.name, next)} />}
    </ItemRow>
  )
}

function PluginRow({ plugin, pending, said, onSwitch }) {
  const state = plugin.enabled === false ? 'Disabled' : plugin.enabled ? 'Enabled' : 'Unknown'
  return (
    <ItemRow testId="inventory-plugin" label={state} name={plugin.name} line={pluginLine(plugin)}
      tip={rowTip(state, plugin.source, plugin)} said={said}>
      {canSwitch(plugin) && <RowSwitch name={plugin.name} on={plugin.enabled === true} pending={pending} onChange={(next) => onSwitch(plugin.id, next)} />}
    </ItemRow>
  )
}

/** `onSupported(bool)` - 처음 읽은 답이 이 하네스의 보기를 아는가(상세가 그 묶음을 걷는 근거) */
export default function AgentHarnessInventory({ agent, active = true, onSupported = null }) {
  const [state, setState] = useState({ id: null, data: null, error: null })
  const [checking, setChecking] = useState(false)
  const [checkFailed, setCheckFailed] = useState(null)        // 연결 확인 요청의 실패 - 목록을 다시 읽어도 남고 다음 확인이 걷는다
  // 저장 중인 줄 · 스위치 뒤의 한 줄(거절 `{line, detail}` 이거나 `unsure`). 열쇠는 `<종류>:<주소>` - 서버는 이름, 플러그인은 서버가 준 `id`
  // (다른 마켓의 같은 이름 플러그인을 가른다)
  const [pending, setPending] = useState(() => new Set())
  const [said, setSaid] = useState({})
  const current = useRef(agent.id)
  current.current = agent.id
  // 스위치가 끝날 때마다 하나씩 는다 - 그 전에 떠난 30초 읽기 · 연결 확인의 답(바꾸기 전 설정)이 늦게 와서 새 상태를 덮지 않게
  const switched = useRef(0)

  useEffect(() => { setPending(new Set()); setSaid({}); setCheckFailed(null) }, [agent.id])

  const flip = async (kind, ident, next) => {
    const id = agent.id
    const key = `${kind}:${ident}`
    const tell = (message) => setSaid((m) => { const n = { ...m }; if (message) n[key] = message; else delete n[key]; return n })
    setPending((s) => new Set(s).add(key))
    tell(null)
    try {
      const data = await api.setAgentInventoryItem(id, kind, ident, next)
      switched.current += 1
      if (current.current === id) {
        setState({ id, data, error: null })
        if (data.note) tell('unsure')
      }
    } catch (e) {
      if (current.current === id) tell({ line: "Couldn't save the change", detail: e.message })
    } finally {
      setPending((s) => { const n = new Set(s); n.delete(key); return n })
    }
  }

  const load = useCallback(async () => {
    const id = agent.id
    const seen = switched.current
    try {
      const data = await api.agentInventory(id)
      if (current.current === id && switched.current === seen) setState({ id, data, error: null })
    } catch (e) {
      if (current.current === id) setState((s) => ({ id, data: s.id === id ? s.data : null, error: studioError(e, { doing: 'load the MCP servers' }) }))
    }
  }, [agent.id])

  useEffect(() => {
    if (!active) return undefined
    load()
    const timer = setInterval(() => { if (document.visibilityState === 'visible') load() }, POLL_MS)
    return () => clearInterval(timer)
  }, [active, load])

  const check = async () => {
    const id = agent.id
    const seen = switched.current
    setChecking(true)
    setCheckFailed(null)
    try {
      const data = await api.checkAgentInventory(id)
      if (current.current !== id) return
      if (switched.current === seen) setState({ id, data, error: null })
      else load()           // 확인이 도는 동안 스위치가 끝났다 - 확인의 답은 바꾸기 전 설정일 수 있어 다시 읽는다
    } catch (e) {
      if (current.current === id) setCheckFailed(studioError(e, { doing: 'check the connections' }))
    } finally {
      setChecking(false)
    }
  }

  const data = state.id === agent.id ? state.data : null
  const error = state.id === agent.id ? state.error : null
  const supported = data ? data.supported !== false : null
  const reported = useRef(onSupported)
  reported.current = onSupported
  useEffect(() => { if (supported !== null) reported.current?.(supported) }, [supported, agent.id])

  if (!data) {
    return error
      ? <StudioError error={error} onRetry={load} testId="inventory-load-error" />
      : <div className="settings-group"><ToolRowsSkeleton rows={4} label="Loading MCP servers and plugins" /></div>
  }
  if (!supported) return null

  const rows = serverRows(data.mcp, data.live)
  const plugins = data.plugins?.items || []
  // 꺼진 플러그인도 접지 않는다 - 서버가 준 차례 그대로 점 · 스위치로 상태를 보인다(D750)
  const checkError = checkFailed || (data.live?.error && studioError(data.live.error, { doing: 'check the connections' }))
  return (
    <div className="space-y-6" data-testid="agent-inventory">
      {(data.isolated || error) && (
        <div className="space-y-1">
          {data.isolated && <p className="text-sm text-mut" data-testid="inventory-isolated">Isolated runs don’t load these servers. Use Apps instead.</p>}
          <StudioError error={error} onRetry={load} testId="inventory-error" />
        </div>
      )}

      <ToolGroup title="MCP servers" icon={IconServer} count={countOf(rows, data.mcp?.error)} testId="inventory-mcp"
        action={data.live && (
          <Button size="sm" onClick={check} disabled={checking} data-testid="inventory-check"
            title="Starts each server the way the agent’s tool does. Servers run with npx may download first.">
            {checking ? 'Checking…' : 'Check connections'}
          </Button>
        )}>
        <div className="divide-y divide-line">
          {rows.length > 0 && (
            <ul className="divide-y divide-line" data-testid="inventory-servers">
              {rows.map((row) => (
                <ServerRow key={row.name} row={row} pending={pending.has(`servers:${row.name}`)} said={said[`servers:${row.name}`]}
                  onSwitch={(name, next) => flip('servers', name, next)} />
              ))}
            </ul>
          )}
          {rows.length === 0 && !data.mcp?.error && <p className="text-sm text-mut px-4 py-3" data-testid="inventory-mcp-empty">No MCP servers</p>}
          {data.mcp?.error && <StudioError error={studioError(data.mcp.error, { doing: 'read the MCP servers' })} onRetry={load} className="px-4 py-3" testId="inventory-mcp-error" />}
          {!checking && <StudioError error={checkError} onRetry={check} className="px-4 py-3" testId="inventory-live-error" />}
        </div>
      </ToolGroup>

      {data.plugins && (
        <ToolGroup title="Plugins" icon={IconLayers} count={countOf(plugins, data.plugins.error)} testId="inventory-plugins-group">
          <div className="divide-y divide-line">
            {plugins.length > 0 && (
              <ul className="divide-y divide-line" data-testid="inventory-plugins">
                {plugins.map((p, i) => (
                  <PluginRow key={`${p.id}#${i}`} plugin={p} pending={pending.has(`plugins:${p.id}`)}
                    said={said[`plugins:${p.id}`]} onSwitch={(id, next) => flip('plugins', id, next)} />
                ))}
              </ul>
            )}
            {plugins.length === 0 && !data.plugins.error && <p className="text-sm text-mut px-4 py-3">No plugins installed</p>}
            {data.plugins.error && <StudioError error={studioError(data.plugins.error, { doing: 'read the plugins' })} onRetry={load} className="px-4 py-3" testId="inventory-plugins-error" />}
          </div>
        </ToolGroup>
      )}
    </div>
  )
}
