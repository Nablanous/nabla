// Settings › Memory 의 자동 기억 묶음 - 끝난 run 과 대화를 저절로 저장하는 스위치(D717, `capture`)와, 거기서 오래 남을 사실과 결정을 추리는 에이전트의 고르기
// 한 줄(D718 · D798, `curator` · `curator_agent`)이다. 고르는 즉시 저장한다(`PUT /api/settings/memory` - 준 칸만 바꾼다). 추리기는 run 을 시작하므로 에이전트를
// 고를 때마다 한 번 묻고, Off 는 묻지 않는다. 그 에이전트가 읽은 run 의 목록(`GET /api/memory/captures`)은 접혀 있고, 몇이 기다리고 끝나고 실패했는지만 보인다.
// 설정을 못 읽는 서버(옛 판 · 계정 세션)에는 묶음이 서지 않는다. 목록은 주인만 읽으므로 거절되면 그 줄만 숨긴다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { useAsk } from '../../components/AskBox.jsx'
import FoldRow from '../../components/FoldRow.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import { errorText } from '../../lib/errorText.js'
import { fmtWhen } from '../../lib/format.js'
import { fullWhen } from '../../lib/fullWhen.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { useRegistryView } from '../../lib/liveData.js'
import { canRetry, countsLine, curatorChoices, outcome, stateLabel, stateTone } from './captureModel.js'

const POLL_MS = 10_000
const MEMORY_SETTINGS_KEY = 'settings:memory-settings'
const MEMORY_CAPTURES_KEY = 'settings:memory-captures'

function ReadRuns({ active, on }) {
  const [data, setData] = useState(() => (lastSeen.has(MEMORY_CAPTURES_KEY) ? lastSeen.peek(MEMORY_CAPTURES_KEY) : null))
  const [hidden, setHidden] = useState(false)
  const [err, setErr] = useState('')
  const [retrying, setRetrying] = useState(null)
  const seq = useRef(0)
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setData(null)
  }), [])
  const load = useCallback(async (force = false) => {
    const mine = ++seq.current
    try {
      const d = await lastSeen.read(MEMORY_CAPTURES_KEY, () => api.memoryCaptures({ limit: 10 }), { scopes: ['local'], force })
      if (mine !== seq.current) return
      setData(d && typeof d === 'object' ? d : null)
      setErr('')
    } catch (e) {
      if (mine !== seq.current) return
      if (e?.status === 403 || e?.status === 404) setHidden(true)     // 주인이 아니거나 대기열이 없는 판
      else setErr(errorText(e, { doing: 'load the runs it read' }).line)
    }
  }, [])
  useEffect(() => {
    if (active) void load(false)
    return () => { seq.current += 1 }
  }, [active, load, on])
  // 켜 둔 동안은 끝나는 run 마다 줄이 늘고, 꺼도 읽던 run 하나는 마저 끝난다
  const moving = active && (on || Number(data?.counts?.running) > 0)
  useEffect(() => {
    if (!moving) return undefined
    const t = setInterval(() => { void load(true) }, POLL_MS)
    return () => clearInterval(t)
  }, [moving, load])

  const retry = async (row) => {
    setRetrying(row.id)
    setErr('')
    try {
      await api.retryMemoryCapture(row.id)
      await load(true)
    } catch (e) {
      setErr(errorText(e, { doing: 'try that run again' }).line)
    } finally {
      setRetrying(null)
    }
  }

  const rows = Array.isArray(data?.captures) ? data.captures : []
  if (hidden || (!rows.length && !err)) return null
  return (
    <div data-testid="memory-capture-queue">
      {rows.length > 0 && (
        <FoldRow title="Latest runs" note={<span data-testid="memory-capture-counts">{countsLine(data?.counts)}</span>}>
          {rows.map((row) => (
            <div key={row.id} className="settings-row text-xs" data-testid="memory-capture-row" data-capture-id={row.id} data-state={row.state}>
              <span className={`shrink-0 ${stateTone(row.state)}`}>{stateLabel(row.state)}</span>
              <span className="min-w-0 flex-1 truncate text-mut">{outcome(row)}</span>
              {row.updated_at && <span className="shrink-0 tabular-nums text-dim" title={fullWhen(row.updated_at)}>{fmtWhen(row.updated_at)}</span>}
              {canRetry(row) && (
                <button type="button" className="link-btn shrink-0" disabled={retrying === row.id} onClick={() => retry(row)} data-testid="memory-capture-retry">
                  {retrying === row.id ? 'Retrying…' : 'Retry'}
                </button>
              )}
            </div>
          ))}
        </FoldRow>
      )}
      {err && <p role="alert" className="settings-row text-xs text-err">{err}</p>}
    </div>
  )
}

export default function MemoryAutomation({ active = true, onReady = null }) {
  const [doc, setDoc] = useState(() => (lastSeen.has(MEMORY_SETTINGS_KEY) ? lastSeen.peek(MEMORY_SETTINGS_KEY) : null))
  const [missing, setMissing] = useState(false)
  const [saving, setSaving] = useState('')          // 저장 중인 칸 - 그동안 그 칸만 잠근다
  const [err, setErr] = useState('')
  const { askConfirm, askEl } = useAsk()
  const { registry } = useRegistryView(active)
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady

  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setDoc(null)
  }), [])

  useEffect(() => {
    if (!active) return undefined
    let live = true
    lastSeen.read(MEMORY_SETTINGS_KEY, () => api.memorySettings(), { scopes: ['local'], force: false })
      .then((d) => { if (live) { setDoc(d && typeof d === 'object' ? d : null); setMissing(false) } })
      .catch(() => { if (live && !lastSeen.has(MEMORY_SETTINGS_KEY)) setMissing(true) })
      .finally(() => { if (live) onReadyRef.current?.() })
    return () => { live = false }
  }, [active])

  const save = async (field, patch) => {
    setSaving(field)
    setErr('')
    try {
      const out = await api.saveMemorySettings(patch)
      const join = (cur) => ({ ...(cur || {}), ...(out || {}) })
      lastSeen.patch(MEMORY_SETTINGS_KEY, join, { scopes: ['local'] })
      setDoc(join)
    } catch (e) {
      setErr(errorText(e, { doing: 'save the memory settings' }).line)
    } finally {
      setSaving('')
    }
  }

  if (missing || !doc || typeof doc.capture !== 'boolean') return null
  const on = doc.curator === true && typeof doc.curator_agent === 'string'
  const agent = on ? doc.curator_agent : ''
  const choices = curatorChoices(registry?.roster, agent)
  const choose = async (id) => {
    if (!id) { save('curator', { curator: false }); return }
    if (!(await askConfirm(`Let ${choices.find((c) => c.id === id)?.name || id} pick out key facts?`, {
      hint: 'Each finished run starts a short run of this agent. Pay-per-use agents ask for cost approval first.',
      confirmLabel: 'Turn on',
    }))) return
    save('curator', { curator_agent: id, curator: true })
  }

  return (
    <div className="space-y-2" data-testid="memory-automation">
      <h3 className="text-base font-medium text-ink">Automatic memory</h3>
      <div className="settings-group">
        <SwitchRow title="Save finished runs and chats" checked={doc.capture} disabled={saving === 'capture'} testId="memory-capture-switch"
          onChange={(next) => save('capture', { capture: next })} />
        <div className="settings-row">
          <span className="settings-row-title">
            <label htmlFor="memory-curator-agent">Pick out key facts</label>{' '}
            <InfoTip label="Pick out key facts" text="An agent reads each finished run and keeps the facts and decisions that last." />
          </span>
          <select id="memory-curator-agent" className="input w-auto max-w-[60%] shrink-0" value={agent} disabled={saving === 'curator'}
            onChange={(e) => choose(e.target.value)} data-testid="memory-curator-agent">
            <option value="">Off</option>
            {choices.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </div>
        <ReadRuns active={active} on={on} />
      </div>
      {err && <p role="alert" className="text-xs text-err" data-testid="memory-automation-error">{err}</p>}
      {askEl}
    </div>
  )
}
