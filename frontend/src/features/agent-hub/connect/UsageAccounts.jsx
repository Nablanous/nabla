// Agent Hub › Providers 의 Usage accounts(D670 - 옛 Settings 모달의 절을 옮겼다) - 벤더마다 이 기계의 CLI 로그인(기본 계정)은 늘 보이고, 여기서는 다른 계정의 자격 경로를 더한다.
import { useEffect, useState } from 'react'
import { api } from '../../../api.js'
import { IconCheck, IconTrash } from '../../../components/icons.jsx'
import IconButton from '../../../components/IconButton.jsx'
import InfoTip from '../../../components/InfoTip.jsx'
import PrivateText, { PrivateInline, PrivateInput } from '../../../components/PrivateText.jsx'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import { errorText } from '../../../lib/errorText.js'
import { refreshUsage } from '../../../lib/liveData.js'
import { useDirtyGuard } from '../../../lib/useDirtyGuard.js'

// 사용량의 추가 계정 — 벤더마다 이 기계의 CLI 로그인(기본 계정)은 늘 보이고, 여기서는 다른 계정의 자격 경로를 더한다: Claude 는
// 설정 폴더(CLAUDE_CONFIG_DIR) 또는 그 .credentials.json, Codex 는 CODEX_HOME, Kimi 는 kimi 홈 또는 kimi-code.json. 경로는 이 기계의
// 것이라 git 밖(config/)에 저장되고 서버가 검증한다 — 틀리면 그 사유를 그대로 보이고 아무것도 안 쓴다. 저장은 목록 통째 PUT 한 번이고,
// 새 계정의 숫자는 다음 읽기에 실린다(여기서 벤더 조회를 늘리지 않는다).
const PATH_HINT = {
  claude: 'Claude config folder (CLAUDE_CONFIG_DIR) or its .credentials.json',
  codex: 'Codex home folder (CODEX_HOME)',
  kimi: 'Kimi home folder (KIMI_CODE_HOME) or its kimi-code.json',
}
const MAX_EXTRA_ACCOUNTS = 12
let accountRowSeq = 0
// 이름표 · 경로 칸은 PrivateInput 이다 - 값에 메일이 들면 사람이 고치는 동안만 원래 글을 들고, 자리가 숨거나 묶음이 접히면 가린 글로 선다(D703)
const editableRows = (accounts) => (accounts || []).map((a) => ({ ...a, path: '', label: a.label || '',
  savedVendor: a.vendor, savedEmail: a.email, savedConfigured: a.configured, key: `a${++accountRowSeq}` }))
const savedRows = (rows) => rows.map((r) => ({ id: r.id || null, vendor: r.vendor,
  ...(r.path.trim() || !r.configured ? { path: r.path.trim() } : {}), label: r.label.trim() || null }))

export default function UsageAccounts() {
  const [cfg, setCfg] = useState(null)   // {accounts, vendors} — null 이면 읽는 중
  const [rows, setRows] = useState([])
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)
  const load = () => {
    setErr(null)
    api.usageAccounts()
      .then((c) => { setCfg(c); setRows(editableRows(c?.accounts)) })
      .catch((e) => setErr(errorText(e, { doing: 'load the accounts' }).line))
  }
  useEffect(() => { load() }, [])
  const vendors = cfg?.vendors || []
  const dirty = cfg !== null && JSON.stringify(savedRows(rows)) !== JSON.stringify(savedRows(editableRows(cfg.accounts)))
  const edit = (key, patch) => { setSaved(false); setRows((list) => list.map((r) => (r.key === key ? { ...r, ...patch } : r))) }
  const add = () => {
    setSaved(false)
    setRows((list) => [...list, { id: null, vendor: vendors[0]?.id || 'claude', path: '', label: '', key: `a${++accountRowSeq}` }])
  }
  const remove = (key) => { setSaved(false); setRows((list) => list.filter((r) => r.key !== key)) }
  // 저장했으면 true - 떠남 보호(D492)의 Save 가 이 값을 쓴다
  const save = async () => {
    setBusy(true); setErr(null)
    try {
      const r = await api.saveUsageAccounts(savedRows(rows))
      setCfg(r); setRows(editableRows(r.accounts)); setSaved(true)
      refreshUsage().catch(() => {})
      return true
    } catch (e) { setErr(errorText(e, { doing: 'save the accounts' }).line); return false }
    finally { setBusy(false) }
  }
  useDirtyGuard({ label: 'Agent Hub · Usage accounts', dirty, save: busy ? undefined : save })
  return (
    <section aria-label="Usage accounts" data-testid="usage-accounts-settings">
      <h3 className="section-title">Usage accounts <InfoTip label="Usage accounts" text="Adds another account's limits to the Usage page. Signed-in accounts are always there." /></h3>
      {cfg === null && !err && <ActivityIndicator label="Loading" className="text-sm text-dim" />}
      <div className="settings-group">
        {rows.map((r, i) => (
          <div key={r.key} className="flex flex-col gap-2 px-4 py-3" data-testid="usage-account-row">
            <div className="flex items-center gap-2">
              <select aria-label={`Account ${i + 1} vendor`} className="input w-32" value={r.vendor} disabled={busy}
                onChange={(e) => edit(r.key, { vendor: e.target.value, path: '',
                  configured: e.target.value === r.savedVendor && r.savedConfigured,
                  email: e.target.value === r.savedVendor ? r.savedEmail : null })}>
                {vendors.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
              </select>
              <PrivateInput aria-label={`Account ${i + 1} label`} className="input min-w-0 flex-1" placeholder="Label (optional)" maxLength={40}
                value={r.label} disabled={busy} editLabel={`Rename account ${i + 1}`} testId="usage-account-label"
                onChange={(e) => edit(r.key, { label: e.target.value })} />
              <IconButton label={`Remove account ${i + 1}`} icon={IconTrash} size="md" disabled={busy} onClick={() => remove(r.key)} />
            </div>
            <PrivateInput aria-label={`Account ${i + 1} path`} className="input w-full font-mono text-xs" spellCheck={false} mono
              placeholder={r.configured ? 'Saved. Enter a path to replace it' : PATH_HINT[r.vendor] || 'Absolute path'} value={r.path} disabled={busy}
              editLabel={`Edit the path of account ${i + 1}`} testId="usage-account-path" onChange={(e) => edit(r.key, { path: e.target.value })} />
            {r.email && <div className="text-xs text-dim"><PrivateText value={r.email} /></div>}
          </div>
        ))}
        {cfg !== null && (
          <div className="flex items-center gap-2 px-4 py-2.5">
            <button className="btn-secondary btn-sm" onClick={add} disabled={busy || rows.length >= MAX_EXTRA_ACCOUNTS}>Add account</button>
            <div className="flex-1" />
            {saved && !dirty && <span role="status" className="status-text"><IconCheck size={12} />Saved</span>}
            {dirty && <button className="btn-secondary btn-sm" disabled={busy} onClick={() => { setErr(null); setRows(editableRows(cfg.accounts)) }}>Cancel</button>}
            {dirty && <button className="btn-primary btn-sm" disabled={busy} onClick={save}>Save accounts</button>}
          </div>
        )}
      </div>
      {err && (
        <div role="alert" className="mt-2 text-sm text-err">
          <PrivateInline text={err} />
          {cfg === null && <button onClick={load} className="btn-secondary btn-sm ml-2">Retry</button>}
        </div>
      )}
    </section>
  )
}
