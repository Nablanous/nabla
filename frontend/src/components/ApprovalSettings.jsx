// 승인 정책은 일반 settings 저장과 분리한다. 켜진 정책의 허락은 브라우저 세션을 지난다.
// 글은 사람 말이다(ui-overhaul S60) - 늘 보이는 것은 한 줄 상태뿐이고, 누가 허락하는가 · 어디서 묻는가 · 규칙의 한계는 ⓘ 에 둔다. 오류는 `errorText` 한 줄 + Details.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { errorText } from '../lib/errorText.js'
import { timeLimitText } from '../lib/routinesCopy.js'
import ErrorLine from './ErrorLine.jsx'
import IconButton from './IconButton.jsx'
import InfoTip from './InfoTip.jsx'
import { IconCheck, IconPlus, IconTrash } from './icons.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import Switch, { SwitchRow } from './Switch.jsx'
import SegTabs from './SegTabs.jsx'
import ErrorState from './ui/ErrorState.jsx'

const MODES = [ ['none', 'Off — track only'], ['auto', 'Ask for risky actions'], ['all', 'Ask for everything'] ]
const CATEGORIES = { delete: 'Deletion', external_send: 'External sending', payment: 'Payments', credential_use: 'Credential use' }
const WAITS = [900, 3600, 28800, 86400]            // 답을 기다리는 시간(초). 다른 값이 저장돼 있으면 그것도 고를 수 있게 함께 보인다
const split = (value) => value.split('\n').map((s) => s.trim()).filter(Boolean)

export default function ApprovalSettings() {
  const [policy, setPolicy] = useState(null)
  const [err, setErr] = useState(null)             // `errorText` 의 { line, detail }
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState('')
  const load = () => api.approvalPolicy().then((p) => {
    if (!p || !['all', 'auto', 'none'].includes(p.mode) || !p.categories || !Array.isArray(p.rules)) throw new Error("Couldn't read approval settings")
    setPolicy(p)
  }).catch((e) => setErr(errorText(e)))
  useEffect(() => { load() }, [])
  const run = async (fn, message) => {
    setBusy(true); setErr(null); setSaved('')
    try { await fn(); setSaved(message); await load() }
    catch (e) { setErr(errorText(e, { doing: 'save the approval policy' })) }
    finally { setBusy(false) }
  }
  const updateRule = (id, patch) => setPolicy({ ...policy, rules: policy.rules.map((r) => r.id === id ? { ...r, ...patch } : r) })
  const addRule = () => setPolicy({
    ...policy,
    rules: [...policy.rules, { id: `r${Date.now()}_${Math.random().toString(36).slice(2, 10)}`, label: '', enabled: true, tools: [], commands: [], paths: [] }],
  })
  return <section className="space-y-4" data-testid="approvals-settings" aria-label="Approvals">
    <p className="text-sm text-mut">Off by default · actions are logged in Runs › Activity{' '}
      <InfoTip label="Approvals" text="Only you can allow actions in this app, not scripts. Terminal agents use their own prompts." /></p>
    {err && <ErrorLine text={err.line} raw={err.detail} onRetry={load} />}
    {!policy && !err && <ActivityIndicator label="Loading approvals" />}
    {policy && <>
      {policy.warning && <ErrorState title={policy.warning} />}
      <fieldset disabled={busy} className="min-w-0 space-y-5">
        <legend className="sr-only">Approval settings</legend>
        <div className="settings-group" data-testid="approval-mode-group">
          <div className="settings-row flex-wrap">
            <span className="settings-row-title">Mode</span>
            {/* 고르기는 공용 세그먼트(SegTabs - role="radio") 다(D670, D662 3 의 남은 몫 - 옛 네이티브 라디오) */}
            {/* 좁은 창(768px 아래)에서는 세 칸을 세로로 쌓는다 - 옆으로 밀어 셋째 칸이 잘리지 않게 */}
            <SegTabs value={policy.mode} onChange={(mode) => setPolicy({ ...policy, mode })} label="Approval mode" testId="approval-mode" stackNarrow
              options={MODES.map(([value, label]) => ({ value, label }))} />
          </div>
          <label className="settings-row" data-testid="approval-timeout">
            <span className="settings-row-title">Wait for an answer</span>
            <select className="input w-36 shrink-0" value={policy.timeout_sec} onChange={(e) => setPolicy({ ...policy, timeout_sec: Number(e.target.value) })}>
              {[...new Set([...WAITS, policy.timeout_sec])].sort((a, b) => a - b).map((seconds) => <option key={seconds} value={seconds}>{timeLimitText(seconds)}</option>)}
            </select>
          </label>
        </div>
        <div className="space-y-2">
          <h3 className="text-base font-medium text-ink">Risk categories</h3>
          <div className="settings-group" data-testid="approval-categories">
            {Object.entries(CATEGORIES).map(([key, label]) => (
              <SwitchRow key={key} title={label} checked={policy.categories[key]} disabled={busy}
                onChange={(on) => setPolicy({ ...policy, categories: { ...policy.categories, [key]: on } })} />
            ))}
          </div>
        </div>
        <div className="space-y-2">
          <div className="flex items-center gap-1.5">
            <h3 className="text-base font-medium text-ink">Custom rules</h3>
            <InfoTip label="Custom rules" text="Ask before matching tools, commands or paths. Rules can be bypassed. Permissions still limit access." />
          </div>
          <div className="settings-group" data-testid="approval-rules">
            {policy.rules.length === 0 && (
              <div className="settings-row flex-wrap">
                <p className="min-w-0 flex-1 text-sm text-mut">No custom rules</p>
                <button type="button" className="btn-secondary btn-sm shrink-0" onClick={addRule}><IconPlus />Add rule</button>
              </div>
            )}
            {policy.rules.map((rule, index) => (
              <div key={rule.id} className="settings-row block space-y-2.5" data-testid="approval-rule">
                <div className="flex gap-2 items-center">
                  <Switch label="Enabled" checked={rule.enabled} onChange={(on) => updateRule(rule.id, { enabled: on })} />
                  <div className="flex-1" />
                  <IconButton danger icon={IconTrash} label={`Remove rule ${index + 1}`} onClick={() => setPolicy({ ...policy, rules: policy.rules.filter((r) => r.id !== rule.id) })} />
                </div>
                <label className="block space-y-1 text-xs text-mut">
                  <span>Rule name</span>
                  <input className="input w-full" value={rule.label} onChange={(e) => updateRule(rule.id, { label: e.target.value })} maxLength={200} />
                </label>
                {['tools', 'commands', 'paths'].map((field) => (
                  <label key={field} className="block space-y-1 text-xs text-mut">
                    <span>{field === 'tools' ? 'Tool patterns' : field === 'commands' ? 'Command text' : 'Path patterns'} (one per line)</span>
                    <textarea className="input w-full" rows={2} value={rule[field].join('\n')} onChange={(e) => updateRule(rule.id, { [field]: e.target.value.split('\n') })} />
                  </label>
                ))}
              </div>
            ))}
            {policy.rules.length > 0 && (
              <div className="settings-row justify-end">
                <button type="button" className="btn-secondary btn-sm" onClick={addRule}><IconPlus />Add rule</button>
              </div>
            )}
          </div>
        </div>
        {/* 저장 줄은 카드 아래 오른쪽이고 저장됨은 그 왼쪽이다(D713 - Spend 와 같은 자리) */}
        <div className="settings-actions">
          {saved && <p role="status" className="text-xs text-ok">{saved}</p>}
          <button type="button" className="btn-primary" onClick={() => run(() => api.saveApprovalPolicy({ ...policy, rules: policy.rules.map((r) => ({ ...r, tools: split(r.tools.join('\n')), commands: split(r.commands.join('\n')), paths: split(r.paths.join('\n')) })) }), 'Approval policy saved')}><IconCheck />Save approvals</button>
        </div>
      </fieldset>
    </>}
  </section>
}
