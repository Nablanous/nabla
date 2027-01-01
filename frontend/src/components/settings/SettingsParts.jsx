// Settings 칸의 부품(D670) - 옛 설정 모달(components/SettingsModal.jsx)에서 절마다 쓰던 부품이 여기 남았다. 칸과 절의 배치는 SettingsPane.jsx 이고, 절의 목록은 sections.js 다.
// 옛 모달의 Usage accounts 는 Agent Hub 의 Providers 화면(features/agent-hub/connect/UsageAccounts.jsx), Members 는 조직 창, 멤버의 설정은 칸의 멤버 판으로 옮겼다.
// Design assistant 절과 Usage polling 의 설명 글은 설계 어시스턴트 확장의 슬롯(lib/extensions.js 의 `assistant`, 멤버 `settings`)이 낸다 - 이 파일은 그 확장을 이름으로 부르지 않는다(C1-33).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import { IconCheck } from '../icons.jsx'
import InfoTip from '../InfoTip.jsx'
import StateWord from '../StateWord.jsx'
import { useAsk } from '../AskBox.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import FoldRow from '../FoldRow.jsx'
import SegTabs from '../SegTabs.jsx'
import { SwitchRow } from '../Switch.jsx'
import ErrorState from '../ui/ErrorState.jsx'
import { THEMES, THEME_LABELS, applyTheme, useThemeChoice } from '../../lib/theme.js'
import { desktopActions, desktopInfo, updateLine, updateShown, useDesktopUpdate } from '../../lib/desktopBridge.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { extensionSlot } from '../../lib/extensions.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import { humanizeId } from '../../lib/format.js'
import { errorText } from '../../lib/errorText.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { agentDisplayName, agentLabels } from '../../lib/nodeFamily.js'
import { isConfigured } from '../../features/engine-chat/engineChat.js'
import { setEngineTeams, useEngineTeams, useEngineStatus } from '../../features/engine-chat/engineStatus.js'
import { LIMIT_CHOICES, accessOf, limitLabel, limitsHint, widensToEdits } from '../../features/agent-hub/engineTeams.js'
import { canBeMemory, memoryBody, modelName, modelsOf } from '../../features/agent-hub/connect/localModels.js'

// 판과 업데이트(D148) — 설치본 창에서만(셸의 브리지가 있을 때). 받기 · 설치는 업데이트 창이 하고 여기는 상태와 확인 단추만 둔다.
export function VersionAndUpdates({ onOpenUpdate }) {
  const update = useDesktopUpdate()
  const [checking, setChecking] = useState(false)
  const info = desktopInfo()
  if (!info) return null
  const busy = checking || !update || update.disabled || ['checking', 'downloading', 'downloaded'].includes(update.status)
  const check = async () => {
    setChecking(true)
    try { await desktopActions.check() } catch { /* 상태 줄이 사유를 말한다 */ }
    finally { setChecking(false) }
  }
  return (
    <div className="space-y-2" data-testid="version-updates">
      <h3 className="text-base font-medium text-ink">Version &amp; updates</h3>
      <div className="settings-group">
        <div className="settings-row text-sm text-mut">
          <span>
            App <span className="font-mono text-ink">{info.version || 'unknown'}</span>
            {' · '}Backend <span className="font-mono text-ink">{info.backendVersion || 'unknown'}</span>
          </span>
        </div>
        <div className="settings-row flex-wrap">
          <span className="min-w-0 text-sm text-dim" role="status">{updateLine(update)}</span>
          <div className="flex items-center gap-2">
            {updateShown(update) && onOpenUpdate && (
              <button className="btn-primary btn-sm" onClick={onOpenUpdate}>Open update</button>
            )}
            <button className="btn-secondary btn-sm" onClick={check} disabled={busy}>Check for updates</button>
          </div>
        </div>
      </div>
    </div>
  )
}

// 화면 테마 — Light(기본) · Dark · System. 고르면 바로 칠하고(lib/theme.js — 다음 첫 그림을 위해 브라우저 사본도 남긴다) 설정에
// 저장한다(GET/PUT /api/settings 의 `theme` 이 정본). 저장이 실패하면 앞의 판으로 되돌리고 사유를 보인다.
const THEME_TITLE = { light: 'Light theme', dark: 'Dark theme', system: "Follow the system's light or dark setting" }
function ThemeIcon({ theme }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {theme === 'light' && <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" /></>}
      {theme === 'dark' && <path d="M20.5 14.5A9 9 0 0 1 9.5 3.5a9 9 0 1 0 11 11Z" />}
      {theme === 'system' && <><rect x="2" y="4" width="20" height="14" rx="2" /><path d="M12 18v3m-4 0h8" /></>}
    </svg>
  )
}

export function Appearance({ embedded = false } = {}) {
  const choice = useThemeChoice()
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  // 테마의 정본은 PC 주인의 설정 파일이다 - 그 길이 닫힌 세션(이 PC 에서 앱을 연 멤버)은 이 브라우저의 사본만 바꾼다
  const saves = useRouteOpen('PUT', '/api/settings')
  const pick = async (next) => {
    if (next === choice || busy) return
    const prev = choice
    setErr(null)
    applyTheme(next)
    if (!saves) return
    setBusy(true)
    try { await api.saveSettings({ theme: next }) }
    catch (e) { applyTheme(prev); setErr(errorText(e, { doing: 'save the theme' })) }
    finally { setBusy(false) }
  }
  return (
    <div className="space-y-2" data-testid="appearance">
      {!embedded && <h3 className="text-base font-medium text-ink">Appearance</h3>}
      <div className="settings-group">
        <div className="settings-row">
          <span className="settings-row-title">Theme</span>
          <div role="group" aria-label="Theme">
            <SegTabs value={choice} onChange={pick} label="Theme"
              options={THEMES.map((theme) => ({
                value: theme, title: THEME_TITLE[theme],
                label: <><ThemeIcon theme={theme} />{THEME_LABELS[theme]}</>,
              }))} />
          </div>
        </div>
      </div>
      {err && <ErrorState title={err.line} detail={err.detail} />}
    </div>
  )
}

// 사용량 폴링(S19) — 설치본 창에서만 그린다(부르는 쪽이 `desktopInfo()` 로 가른다). 웹(상주)에는 없다 — 상주의 토글은 추적 파일
// registry/settings.json 을 쓴다. 값은 GET /api/settings 의 `usage_poll`(없으면 켬 — 서버 기본이 켬이다) · `usage_poll_interval_s`(기본 60초)이고,
// 셸이 env 로 정한 판(시험판 · 개발 실행)은 `usage_poll_forced` · `usage_poll_interval_forced` 가 그 값으로 잠근다. 저장은 바꿀 때만 PUT 한 번 — 열 때는 쓰지 않는다.
const POLL_INTERVAL_OPTIONS = [30, 60, 120, 300, 600, 900, 1800, 3600]
function pollIntervalLabel(seconds) {
  if (seconds >= 60 && seconds % 60 === 0) {
    const mins = seconds / 60
    return mins === 1 ? '1 minute' : `${mins} minutes`
  }
  return `${seconds} seconds`
}

const APP_SETTINGS_KEY = 'settings:app-settings'
const parseUsagePoll = (s) => ({
  on: s?.usage_poll !== false,
  forced: typeof s?.usage_poll_forced === 'boolean' ? s.usage_poll_forced : null,
  interval: Number.isInteger(s?.usage_poll_interval_s) ? s.usage_poll_interval_s : 60,
  intervalForced: Number.isInteger(s?.usage_poll_interval_forced) ? s.usage_poll_interval_forced : null,
})

export function UsagePolling() {
  const [cfg, setCfg] = useState(() => (lastSeen.has(APP_SETTINGS_KEY) ? parseUsagePoll(lastSeen.peek(APP_SETTINGS_KEY)) : null))
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setCfg(null)
  }), [])
  const load = (force = false) => {
    setErr(null)
    lastSeen.read(APP_SETTINGS_KEY, () => api.settings(), { scopes: ['local'], force })
      .then((s) => setCfg(parseUsagePoll(s)))
      .catch((e) => setErr(e.message))
  }
  useEffect(() => { load(false) }, [])
  // 바로 그리고(낙관), 저장이 실패하면 되돌린다
  const save = async (next) => {
    setBusy(true); setErr(null)
    setCfg((c) => ({ ...c, on: next }))
    try {
      await api.saveSettings({ usage_poll: next })
      lastSeen.patch(APP_SETTINGS_KEY, (s) => ({ ...(s || {}), usage_poll: next }), { scopes: ['local'] })
    }
    catch (e) { setCfg((c) => ({ ...c, on: !next })); setErr(e.message) }
    finally { setBusy(false) }
  }
  const saveInterval = async (next) => {
    if (!cfg || next === cfg.interval) return
    const prev = cfg.interval
    setBusy(true); setErr(null)
    setCfg((c) => ({ ...c, interval: next }))
    try {
      await api.saveSettings({ usage_poll_interval_s: next })
      lastSeen.patch(APP_SETTINGS_KEY, (s) => ({ ...(s || {}), usage_poll_interval_s: next }), { scopes: ['local'] })
    }
    catch (e) { setCfg((c) => ({ ...c, interval: prev })); setErr(e.message) }
    finally { setBusy(false) }
  }
  const forced = cfg ? cfg.forced : null
  const locked = forced !== null
  const effectiveOn = cfg ? (locked ? forced : cfg.on) : false
  const intervalForced = cfg ? cfg.intervalForced : null
  const intervalLocked = intervalForced !== null
  const effectiveInterval = cfg ? (intervalLocked ? intervalForced : cfg.interval) : 60
  const intervalOptions = POLL_INTERVAL_OPTIONS.includes(effectiveInterval)
    ? POLL_INTERVAL_OPTIONS
    : [...POLL_INTERVAL_OPTIONS, effectiveInterval].sort((a, b) => a - b)
  const UsagePollNote = extensionSlot('assistant')?.settings?.UsagePollNote || null
  return (
    <div className="space-y-2" data-testid="usage-poll">
      <h3 className="text-base font-medium text-ink">Usage polling</h3>
      {cfg === null && !err && <ActivityIndicator label="Loading" className="text-sm text-dim" />}
      {/* 끄면 설계 어시스턴트가 사용량을 언제 보는지는 그 확장이 말한다(슬롯의 `UsagePollNote`) - 없으면 앞 문장만 */}
      {cfg && (
        <div className="settings-group">
          <SwitchRow title="Check vendor usage every minute while Nabla is open" checked={effectiveOn} disabled={locked || busy}
            onChange={save} status={locked && <span className="text-xs text-mut">Set by this build</span>}
            tip={UsagePollNote ? <UsagePollNote /> : "Reads subscription quotas with each CLI's own sign-in."} />
          <div className="settings-row">
            <span className="settings-row-text">
              <label htmlFor="usage-poll-interval" className="settings-row-title">Check interval</label>
            </span>
            <div className="flex items-center gap-2 shrink-0">
              {intervalLocked && <span className="text-xs text-mut">Set by this build</span>}
              <select id="usage-poll-interval" className="input w-auto" value={String(effectiveInterval)}
                disabled={intervalLocked || busy || !effectiveOn}
                onChange={(e) => saveInterval(Number(e.target.value))} data-testid="usage-poll-interval">
                {intervalOptions.map((sec) => (
                  <option key={sec} value={String(sec)}>{pollIntervalLabel(sec)}</option>
                ))}
              </select>
            </div>
          </div>
        </div>
      )}
      {err && <div role="alert" className="text-sm text-err">{err}<button onClick={load} className="btn-secondary btn-sm ml-2">Retry</button></div>}
    </div>
  )
}

const parseSourcesRefresh = (s) => ({
  on: s?.refresh_sources_daily !== false,
  forced: typeof s?.refresh_sources_daily_forced === 'boolean' ? s.refresh_sources_daily_forced : null,
})

// 모델 · 벤치마크 일일 갱신(OR2) — 설치본 창에서만 그린다. 하루 한 번 백그라운드에서 공개 모델 목록과 벤치마크 데이터셋을 새로 받는다(모델 호출 0).
export function SourcesRefresh() {
  const [cfg, setCfg] = useState(() => (lastSeen.has(APP_SETTINGS_KEY) ? parseSourcesRefresh(lastSeen.peek(APP_SETTINGS_KEY)) : null))
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setCfg(null)
  }), [])
  const load = (force = false) => {
    setErr(null)
    lastSeen.read(APP_SETTINGS_KEY, () => api.settings(), { scopes: ['local'], force })
      .then((s) => setCfg(parseSourcesRefresh(s)))
      .catch((e) => setErr(e.message))
  }
  useEffect(() => { load(false) }, [])
  const save = async (next) => {
    setBusy(true); setErr(null)
    setCfg((c) => ({ ...c, on: next }))
    try {
      await api.saveSettings({ refresh_sources_daily: next })
      lastSeen.patch(APP_SETTINGS_KEY, (s) => ({ ...(s || {}), refresh_sources_daily: next }), { scopes: ['local'] })
    }
    catch (e) { setCfg((c) => ({ ...c, on: !next })); setErr(e.message) }
    finally { setBusy(false) }
  }
  const forced = cfg ? cfg.forced : null
  const locked = forced !== null
  return (
    <div className="space-y-2" data-testid="sources-refresh">
      <h3 className="text-base font-medium text-ink">Model &amp; benchmark data</h3>
      {cfg === null && !err && <ActivityIndicator label="Loading" className="text-sm text-dim" />}
      {cfg && (
        <div className="settings-group">
          <SwitchRow title="Refresh model and benchmark data daily" checked={locked ? forced : cfg.on} disabled={locked || busy}
            onChange={save} status={locked && <span className="text-xs text-mut">Set by this build</span>}
            tip="Updates public model lists and open benchmark data once a day, with no model calls." />
        </div>
      )}
      {err && <div role="alert" className="text-sm text-err">{err}<button onClick={load} className="btn-secondary btn-sm ml-2">Retry</button></div>}
    </div>
  )
}

const DEFAULT_EMBEDDING_SPECS = {
  ollama: { base_url: 'http://127.0.0.1:11434', model: 'nomic-embed-text' },
  openai: { base_url: 'https://api.openai.com/v1', model: 'text-embedding-3-small' },
}

const EMBEDDING_PROVIDER_OPTIONS = [
  { value: 'none', label: 'Off', title: 'Match words only' },
  { value: 'ollama', label: 'Ollama', title: 'Ollama on this computer' },
  { value: 'openai', label: 'OpenAI-compatible', title: 'An OpenAI-compatible server on this computer' },
]
const WAITING_POLL_MS = 5_000

function normalizeEmbeddingCfg(d) {
  if (!d || typeof d !== 'object' || Array.isArray(d)) {
    return {
      provider: 'none',
      base_url: '',
      model: '',
      api_key_configured: false,
      api_key_source: null,
      defaults: DEFAULT_EMBEDDING_SPECS,
      status: { provider: 'none', enabled: false },
    }
  }
  return {
    provider: d.provider || 'none',
    base_url: d.base_url || '',
    model: d.model || '',
    api_key_configured: !!d.api_key_configured,
    api_key_source: d.api_key_source || null,
    defaults: d.defaults || DEFAULT_EMBEDDING_SPECS,
    status: d.status || { provider: d.provider || 'none', enabled: false },
  }
}

const EMBEDDINGS_KEY = 'settings:memory-embeddings'
const LOCAL_EMBEDS_KEY = 'settings:local-embed-models'

// 뜻으로 찾기(D798 · D927) - 로컬 모델 탐색을 기다리지 않고 바로 선다. 행 높이를 고정해 탐색 결과가 늦게 와도 화면이 뛰지 않는다.
export function MemoryEmbeddingSettings({ active = true, onReady = null }) {
  const initCfg = lastSeen.has(EMBEDDINGS_KEY) ? normalizeEmbeddingCfg(lastSeen.peek(EMBEDDINGS_KEY)) : null
  const initSpec = initCfg ? (initCfg.defaults?.[initCfg.provider] || DEFAULT_EMBEDDING_SPECS[initCfg.provider]) : null
  const [cfg, setCfg] = useState(() => initCfg)
  const [waiting, setWaiting] = useState(0)      // 켰지만 아직 뜻으로 찾지 못하는 기억의 수 - 서버가 뒤에서 채운다
  const [provider, setProvider] = useState(() => initCfg?.provider || 'none')
  const [baseUrl, setBaseUrl] = useState(() => initCfg?.base_url || initSpec?.base_url || '')
  const [model, setModel] = useState(() => initCfg?.model || initSpec?.model || '')
  const [apiKey, setApiKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [saved, setSaved] = useState(false)
  const [localEmbeds, setLocalEmbeds] = useState(() => (lastSeen.has(LOCAL_EMBEDS_KEY) ? lastSeen.peek(LOCAL_EMBEDS_KEY) : []))
  const { askConfirm, askEl } = useAsk()
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  // 기억한 답으로 세운 칸을 새 답이 오기 전에 사람이 고쳤으면 그 글을 덮지 않는다
  const typed = useRef('')
  typed.current = [provider, baseUrl, model, apiKey].join('\0')
  const [shown] = useState(() => typed.current)

  const syncFrom = (raw) => {
    const next = normalizeEmbeddingCfg(raw)
    setCfg(next)
    setProvider(next.provider)
    const spec = next.defaults?.[next.provider] || DEFAULT_EMBEDDING_SPECS[next.provider]
    setBaseUrl(next.base_url || spec?.base_url || '')
    setModel(next.model || spec?.model || '')
    setApiKey('')
  }

  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) {
      setCfg(null)
      setLocalEmbeds([])
    }
  }), [])

  useEffect(() => {
    let live = true
    if (lastSeen.has(EMBEDDINGS_KEY)) onReadyRef.current?.()
    lastSeen.read(EMBEDDINGS_KEY, () => api.memoryEmbeddings(), { scopes: ['local'], force: false })
      .then((d) => { if (live) { if (typed.current === shown) syncFrom(d); else setCfg(normalizeEmbeddingCfg(d)) } })
      .catch((e) => { if (live) setErr(errorText(e, { doing: 'load search by meaning' })) })
      .finally(() => { if (live) onReadyRef.current?.() })
    // 이 컴퓨터의 로컬 모델 탐색은 뒤에서만 돌리고 섹션 준비(onReady)를 막지 않는다(D927)
    lastSeen.read(LOCAL_EMBEDS_KEY, () => api.discoverLocalModels().then((d) => modelsOf(d).filter(canBeMemory)), { scopes: ['local'], force: false })
      .then((list) => { if (live && Array.isArray(list)) setLocalEmbeds(list) })
      .catch(() => {})
    return () => { live = false }
  }, [])
  const on = cfg?.status?.enabled === true
  useEffect(() => {
    setWaiting(0)
    if (!active || !on) return undefined
    let live = true
    let timer = null
    const read = async () => {
      const left = await api.memoryStatus().then((d) => Number(d?.vectors_pending) || 0, () => 0)
      if (!live) return
      setWaiting(left)
      if (left) timer = setTimeout(read, WAITING_POLL_MS)
    }
    read()
    return () => { live = false; clearTimeout(timer) }
  }, [active, on, cfg?.base_url, cfg?.model])

  const selectProvider = (nextProv) => {
    setSaved(false)
    setErr(null)
    setProvider(nextProv)
    if (nextProv === 'none') {
      setBaseUrl('')
      setModel('')
      setApiKey('')
      return
    }
    // 저장해 둔 것 → 이 PC 에서 찾은 모델 → 기본값의 차례로 칸을 채운다
    const defs = cfg?.defaults?.[nextProv] || DEFAULT_EMBEDDING_SPECS[nextProv] || { base_url: '', model: '' }
    const start = cfg?.provider === nextProv ? cfg : localEmbeds.map(memoryBody).find((body) => body.provider === nextProv)
    setBaseUrl(start?.base_url || defs.base_url)
    setModel(start?.model || defs.model)
  }

  const dirty = cfg !== null && (
    provider !== cfg.provider
    || (provider !== 'none' && (baseUrl.trim() !== (cfg.base_url || '') || model.trim() !== (cfg.model || '')))
    || (provider === 'openai' && apiKey.trim() !== '')
  )

  const save = async () => {
    setBusy(true); setErr(null); setSaved(false)
    try {
      const payload = {
        provider,
        ...(provider !== 'none' ? { base_url: baseUrl.trim(), model: model.trim() } : {}),
        ...(provider === 'openai' && apiKey.trim() ? { api_key: apiKey.trim() } : {}),
      }
      const res = await api.saveMemoryEmbeddings(payload)
      lastSeen.set(EMBEDDINGS_KEY, res, { scopes: ['local'] })
      syncFrom(res)
      setSaved(true)
      return true
    } catch (e) {
      setErr(errorText(e, { doing: 'save search by meaning' }))
      return false
    } finally {
      setBusy(false)
    }
  }
  // 키만 지운다 - 저장해 둔 제공자 · 주소 · 모델을 그대로 보내고 고치던 칸은 건드리지 않는다. 셸에서 온 키(`env`)는 여기서 지울 수 없어 단추가 서지 않는다
  const removeKey = async () => {
    if (!(await askConfirm('Remove the saved key?', { hint: 'If the server needs a key, search by meaning stops until you paste one again.', confirmLabel: 'Remove key', danger: true }))) return
    setBusy(true); setErr(null); setSaved(false)
    try {
      const res = await api.saveMemoryEmbeddings({ provider: cfg.provider, base_url: cfg.base_url, model: cfg.model, clear_api_key: true })
      lastSeen.set(EMBEDDINGS_KEY, res, { scopes: ['local'] })
      setCfg(normalizeEmbeddingCfg(res))
    } catch (e) {
      setErr(errorText(e, { doing: 'remove the key' }))
    } finally {
      setBusy(false)
    }
  }
  // 저장하지 않은 설정(D492) - 저장했으면 true. 키 칸을 쓰는 중이어도 같은 저장이다.
  useDirtyGuard({ label: 'Settings · Search by meaning', dirty, save: busy ? undefined : () => save() })

  const defaults = cfg?.defaults?.[provider] || DEFAULT_EMBEDDING_SPECS[provider] || { base_url: '', model: '' }
  const found = localEmbeds.find((m) => m.server_kind === 'ollama') || localEmbeds[0] || null
  const status = cfg?.status

  const turnOn = async (item) => {
    setBusy(true); setErr(null); setSaved(false)
    try {
      const res = await api.saveMemoryEmbeddings(memoryBody(item))
      lastSeen.set(EMBEDDINGS_KEY, res, { scopes: ['local'] })
      syncFrom(res)
      setSaved(true)
    } catch (e) {
      setErr(errorText(e, { doing: 'turn on search by meaning' }))
    } finally {
      setBusy(false)
    }
  }
  const field = (label, value, set, extra) => (
    <label className="settings-row settings-field">
      <span className="settings-row-title">{label}</span>
      <input type="text" value={value} disabled={busy} onChange={(e) => { setSaved(false); set(e.target.value) }} className="inp font-mono text-xs" {...extra} />
    </label>
  )

  return (
    <div className="settings-group" data-testid="memory-embeddings-settings">
      <div className="settings-row min-h-[4.25rem] flex-wrap">
        <span className="settings-row-text">
          <span className="settings-row-title">
            Search by meaning{' '}<InfoTip label="Search by meaning" text="Also finds memories that say it in other words. Off matches words only." />
            {status?.paused && <>{' '}<StateWord tone="waiting" data-testid="memory-embeddings-paused-chip">Paused</StateWord></>}
          </span>
          {status?.paused && status.reason && <span className="settings-row-desc" role="status" data-testid="memory-embeddings-paused">{status.reason}</span>}
          {waiting > 0 && <span className="settings-row-desc" data-testid="memory-meaning-waiting">{waiting} {waiting === 1 ? 'memory' : 'memories'} still to read</span>}
          {found && cfg?.provider === 'none' && provider === 'none' && (
            <button type="button" className="link-btn self-start text-xs" disabled={busy} onClick={() => turnOn(found)} data-testid="memory-embeddings-quick-enable">
              {busy ? 'Turning on…' : `Use ${modelName(found)} on this computer`}
            </button>
          )}
        </span>
        <div role="group" aria-label="Search by meaning">
          <SegTabs value={provider} onChange={selectProvider} options={EMBEDDING_PROVIDER_OPTIONS} />
        </div>
      </div>

      {provider !== 'none' && <>
        {field('Server address', baseUrl, setBaseUrl, { placeholder: defaults.base_url, 'data-testid': 'memory-embeddings-base-url' })}
        {field('Model', model, setModel, { placeholder: defaults.model, 'data-testid': 'memory-embeddings-model' })}
        {localEmbeds.length > 0 && (
          <div className="settings-row justify-start flex-wrap gap-y-1.5">
            <span className="settings-row-desc">On this computer</span>
            <div className="flex items-center gap-1.5 flex-wrap">
              {localEmbeds.map((item) => (
                <button key={`${item.server_kind}:${item.id}`} type="button" className="chip-button" disabled={busy}
                  onClick={() => { const body = memoryBody(item); setSaved(false); setProvider(body.provider); setBaseUrl(body.base_url); setModel(body.model) }}>
                  {modelName(item)}
                </button>
              ))}
            </div>
          </div>
        )}
        {provider === 'openai' && (
          <div className="settings-row settings-field">
            <span className="settings-row-text">
              <label htmlFor="memory-embeddings-api-key" className="settings-row-title">API key</label>
              <span className="settings-row-desc">
                {!cfg?.api_key_configured ? 'Not needed for a server on this computer' : cfg.api_key_source === 'env' ? 'Set outside Nabla' : <>
                  Saved on this computer · <button type="button" className="link-btn" disabled={busy} onClick={removeKey}>Remove key</button>
                </>}
              </span>
            </span>
            <input id="memory-embeddings-api-key" type="password" data-testid="memory-embeddings-api-key" autoComplete="off" value={apiKey} disabled={busy}
              onChange={(e) => { setSaved(false); setApiKey(e.target.value) }} placeholder={cfg?.api_key_configured ? 'New key' : 'Paste a key'}
              className="inp font-mono text-xs" />
          </div>
        )}
        {cfg?.provider === provider && !status?.enabled && !status?.paused && status?.reason && (
          <div className="settings-row settings-row-desc" data-testid="memory-embeddings-why">{status.reason}</div>
        )}
      </>}

      {(dirty || saved) && (
        <div className="settings-row justify-end">
          {dirty
            ? <button type="button" className="btn-primary" disabled={busy} onClick={() => save()}><IconCheck />Save</button>
            : <span className="text-xs text-ok flex items-center gap-1" role="status"><IconCheck size={12} /> Saved</span>}
        </div>
      )}
      {err && <ErrorState className="py-2" title={err.line} detail={err.detail} />}
      {askEl}
    </div>
  )
}

const CORE_BLOCKS_KEY = 'settings:memory-core-blocks'

// 에이전트가 세션마다 곁에 두는 짧은 노트(core 블록, D546 · D927)
export function AgentNotes({ active = true, onReady = null }) {
  const [blocks, setBlocks] = useState(() => (lastSeen.has(CORE_BLOCKS_KEY) ? lastSeen.peek(CORE_BLOCKS_KEY) : null))
  const [err, setErr] = useState(null)
  const [deleting, setDeleting] = useState(null)
  const [places, setPlaces] = useState({})      // `ws_` → 조직 이름 - 같은 이름의 노트가 어느 Workspace 의 것인지 가른다. Workspace 노트가 있을 때만 읽는다(Free 에는 없다)
  const { askConfirm, askEl } = useAsk()
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setBlocks(null)
  }), [])
  // 주인의 이름은 서버가 준 것(Chat 의 에이전트 · 개인 에이전트, D798) → 이미 읽어 둔 로스터 → id 를 사람 말로 푼 것(`humanizeId`)이다(D742). 이름이 같은 다른
  // 에이전트가 있으면 뒤에 id 를 붙인다 - 두 줄이 화면에서도 지우기 단추의 접근성 이름에서도 같아져 엉뚱한 주인의 노트(와 그 이력)를 지우지 않게
  const roster = useLiveRegistry().roster
  const owners = useMemo(() => agentLabels([
    ...(blocks || []).filter((b) => b.agent_name).map((b) => ({ id: b.agent_id, name: b.agent_name })),
    ...(roster || []).map((a) => ({ id: a.id, name: agentDisplayName(a, humanizeId(a.id)) })),
    ...(blocks || []).map((b) => ({ id: b.agent_id, name: humanizeId(b.agent_id) })),
  ]), [roster, blocks])
  const ownerName = (id) => owners.get(id)?.label || humanizeId(id)
  const load = useCallback((force = false) => {
    lastSeen.read(CORE_BLOCKS_KEY, () => api.memoryCoreBlocks().then((d) => (Array.isArray(d?.blocks) ? d.blocks : [])), { scopes: ['local'], force })
      .then((list) => { setBlocks(list); setErr(null) })
      .catch((e) => setErr(errorText(e, { doing: "load your agents' notes" })))
      .finally(() => onReadyRef.current?.())
  }, [])
  useEffect(() => { if (active) { if (lastSeen.has(CORE_BLOCKS_KEY)) onReadyRef.current?.(); load(false) } }, [active, load])
  const placed = !!blocks?.some((b) => b.workspace_id)
  useEffect(() => {
    if (!placed) return undefined
    let live = true
    api.organizations()
      .then((d) => { if (live) setPlaces(Object.fromEntries((d?.organizations || []).map((o) => [o.workspace?.id, o.name]))) })
      .catch(() => {})
    return () => { live = false }
  }, [placed])
  const remove = async (id, target) => {
    if (!(await askConfirm(`Delete the note ${target}?`, { hint: 'The agent forgets it and its earlier versions.', confirmLabel: 'Delete', danger: true }))) return
    setErr(null)
    setDeleting(id)
    api.deleteMemoryCoreBlock(id)
      .then(() => load(true))
      .catch((e) => setErr(errorText(e, { doing: 'delete the note' })))
      .finally(() => setDeleting(null))
  }
  if (!err && (!blocks || blocks.length === 0)) return null
  return (
    <div className="space-y-2" data-testid="agent-notes">
      <h3 className="text-base font-medium text-ink">Agents' notes</h3>
      {err && <ErrorState title={err.line} detail={err.detail} onRetry={load} />}
      <ul className="settings-group" data-testid="memory-core-blocks">
        {(blocks || []).map((b) => {
          const owner = ownerName(b.agent_id)
          const place = b.workspace_id ? places[b.workspace_id] || 'Workspace' : ''
          // 단추의 접근성 이름과 확인 창은 어느 노트인가(이름표 · 주인 · Workspace)까지 말한다 - 줄마다 같은 `Delete` 이면 고른 줄을 귀로 가를 수 없다
          const target = `${b.label} of ${owner}${place ? ` in ${place}` : ''}`
          return (
            <li key={b.id} data-testid="memory-core-block">
              <FoldRow titleTestId="memory-core-owner" title={owner}
                note={<>{b.label}{place && <> · <span data-testid="memory-core-place">{place}</span></>}{b.mutability === 'human_locked' && ' · Locked'}</>}>
                <p className="settings-row text-sm text-ink whitespace-pre-wrap break-words">{b.body}</p>
                <div className="settings-buttons">
                  <button type="button" className="btn-danger btn-sm" disabled={deleting === b.id} aria-label={`Delete the note ${target}`} onClick={() => remove(b.id, target)}>
                    {deleting === b.id ? 'Deleting…' : 'Delete'}
                  </button>
                </div>
              </FoldRow>
            </li>
          )
        })}
      </ul>
      {askEl}
    </div>
  )
}

// Settings › Agent access 의 팀 상한(D701 · 설계 D15 - 옛 자리는 Agent Hub › Agent Teams 구역 머리). Chat 의 에이전트가 청할 수 있는 팀 run 의 가장 넓은 권한
// (Plan · Auto-edit, `PUT /api/engine/team-limits`)이다. 엔진이 구성된 판에서 목록을 읽은 뒤에만 선다. Auto-edit 로 넓히는 고르기는 먼저 묻고(좁히기는 묻지 않는다), 저장은
// 고르는 즉시라 미저장 칸이 없다. 값 · 문구 · 확인은 features/agent-hub/engineTeams.js 의 같은 판정이고 쓰기의 답은 공용 저장소(`setEngineTeams`)로 같은 값을 나눈다
export function EngineTeamLimitRow({ active = true, onReady = null }) {
  const engine = useEngineStatus(active)
  const on = active && isConfigured(engine.status)
  const teams = useEngineTeams(on)
  const access = on ? accessOf(teams.data) : null
  const { askConfirm, askEl } = useAsk()
  const [pending, setPending] = useState(null)
  const [err, setErr] = useState('')
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  const engineSettled = engine.phase === 'ready' || engine.phase === 'failed'
  const teamsSettled = !on || teams.phase === 'ready' || teams.phase === 'failed'
  useEffect(() => {
    if (!active || (engineSettled && teamsSettled)) onReadyRef.current?.()
  }, [active, engineSettled, teamsSettled])
  if (!access) return null
  const value = pending ?? access.maxPermission ?? ''
  const choose = async (next) => {
    if (pending !== null || next === value || !LIMIT_CHOICES.includes(next)) return
    if (widensToEdits(value, next) && !(await askConfirm('Let chat agents ask for team runs that edit files?', {
      hint: 'Each run still waits for your approval in Inbox.', confirmLabel: 'Allow Auto-edit' }))) return
    setPending(next)
    setErr('')
    try {
      setEngineTeams(await api.engine.setTeamLimits({ max_permission: next }))
    } catch (e) {
      setErr(errorText(e, { doing: 'save the limit' }).line)
    } finally {
      setPending(null)
    }
  }
  return (
    <div className="settings-group" data-testid="settings-team-limits">
      <div className="settings-row" title={limitsHint(access)}>
        <span className="settings-row-text">
          <span className="settings-row-title">
            <label htmlFor="settings-team-max-permission">Agents in Chat can run teams up to</label>{' '}
            <InfoTip label="Team runs from Chat" text="Each run still waits for your approval in Inbox." />
          </span>
          {err && <span role="alert" className="text-xs text-err">{err}</span>}
        </span>
        <select id="settings-team-max-permission" className="input w-auto" value={value} disabled={pending !== null}
          onChange={(e) => choose(e.target.value)} data-testid="settings-team-max-permission">
          {!value && <option value="" disabled>{limitLabel(null)}</option>}
          {LIMIT_CHOICES.map((choice) => <option key={choice} value={choice}>{limitLabel(choice)}</option>)}
        </select>
      </div>
      {askEl}
    </div>
  )
}
