// Settings › Agent identities(D589) — 이 PC 의 모든 에이전트 Nostr 신원을 한눈에: 이름 · 상태 · 공개 열쇠 복사, 그리고 앞당겨 만들기 · 모두 백업 · 되살리기.
// 목록은 만들지 않는다(서버의 목록 읽기는 기록만 본다) — 신원은 에이전트가 처음 필요할 때(상세 · 바깥 연결) 생기고, `Create identities for all agents` 는 그것을
// 앞당기는 선택이다. 지워진 에이전트의 신원(orphaned)은 여기에만 보이고 그 줄에서 백업하거나 지운다. 비밀 열쇠는 이 화면에 오지 않는다.
// 이 구역이 닫힌 세션(계정 세션 — 서버의 host 라우트)에서는 그리지 않는다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import IconButton from '../../components/IconButton.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import { IconCopy } from '../../components/icons.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { identityLine, missingCount } from '../../lib/agentIdentity.js'
import { humanizeId } from '../../lib/format.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { studioError } from '../../lib/studioError.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import { IdentityBackupDialog, IdentityRestoreDialog, copyText, useTypedConfirm } from './AgentIdentity.jsx'

const IDENTITIES_KEY = 'settings:agent-identities'

export default function AgentIdentities({ onReady = null }) {
  const open = useRouteOpen('GET', '/api/agent-identities')
  const { ask, el: confirmEl } = useTypedConfirm()
  const [doc, setDoc] = useState(() => (lastSeen.has(IDENTITIES_KEY) ? lastSeen.peek(IDENTITIES_KEY) : null))
  const [err, setErr] = useState(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [dialog, setDialog] = useState(null)        // { kind: 'backup' | 'restore', subject? }
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setDoc(null)
  }), [])
  const load = useCallback((force = false) => {
    setErr(null)
    return lastSeen.read(IDENTITIES_KEY, () => api.agentIdentities(), { scopes: ['local'], force })
      .then(setDoc)
      .catch((e) => setErr({ ...studioError(e, { doing: 'load the identities' }), retry: () => load(true) }))
      .finally(() => onReadyRef.current?.())
  }, [])
  useEffect(() => {
    if (open) {
      if (lastSeen.has(IDENTITIES_KEY)) onReadyRef.current?.()
      void load(false)
    } else onReadyRef.current?.()
  }, [open, load])
  if (!open) return null

  const createAll = async () => {
    setBusy(true); setErr(null); setNote('')
    try {
      const { results = [] } = await api.createMissingAgentIdentities()
      const failed = results.filter((r) => r.result !== 'created')
      setNote(results.length === 0 ? 'Every agent already has an identity' : `Created ${results.length - failed.length}${failed.length ? ` · ${failed.length} failed` : ''}`)
      await load()
    } catch (e) { setErr(studioError(e, { doing: 'create the identities' })) } finally { setBusy(false) }
  }
  // 지워진 에이전트의 신원 지우기 — 상세의 지우기와 같은 확인(그 id 를 친다). 서버가 같은 글을 다시 잰다
  const removeOrphan = async (row) => {
    const confirm = await ask({ title: `Delete ${humanizeId(row.id)}'s key?`, word: row.id, confirmLabel: 'Delete key',
      hint: `Back up the key first. Without a backup this can't be undone. Type ${row.id} to confirm.` })
    if (!confirm) return
    setBusy(true); setErr(null); setNote('')
    try { await api.deleteAgentIdentity(row.kind, row.id, confirm); await load() } catch (e) { setErr(studioError(e, { doing: 'delete the key' })) } finally { setBusy(false) }
  }

  const all = doc?.identities || []
  // 신원이 아직 없는 에이전트는 줄을 세우지 않는다 - 몇인지는 `Create identities for all agents` 가 말한다
  const rows = all.filter((row) => row.npub || !['none', 'unavailable'].includes(row.state))
  const keyed = all.some((row) => row.npub)
  const missing = missingCount(all)
  return (
    <section className="space-y-3" data-testid="agent-identities" aria-label="Agent identities">
      <div className="flex items-center gap-1.5">
        <h3 className="text-base font-medium text-ink">Agent identities</h3>
        <InfoTip label="Agent identities" text="Agents get a Nostr key when they need one. Secret keys stay on this computer." />
      </div>
      {doc && !doc.available && (
        <p className="text-sm text-err" data-testid="agent-identities-unavailable">Secure storage unavailable</p>
      )}
      <StudioError error={err} onRetry={err?.retry} />
      {!doc && !err && <ActivityIndicator label="Loading identities" className="text-sm text-dim" />}
      {rows.length > 0 && (
        <ul className="settings-group" data-testid="agent-identity-list">
          {rows.map((row) => {
            const line = identityLine(row)
            const orphan = row.state === 'orphaned' && !row.agent_exists
            return (
              <li key={`${row.kind}/${row.id}`} className="settings-row" data-testid="agent-identity-row" data-subject={`${row.kind}/${row.id}`} data-state={row.state}>
                <AgentAvatar agentRef={row.id} size={24} />
                <div className="settings-row-text">
                  <div className="settings-row-title truncate">{humanizeId(row.id)}</div>
                  {line.tone !== 'ok' && <div className="settings-row-desc truncate">{line.text}</div>}
                </div>
                {row.npub && <IconButton label="Copy public key" icon={IconCopy} size="md" onClick={() => copyText(row.npub, setNote)} />}
                {orphan && (
                  <>
                    <button className="btn-secondary btn-sm shrink-0" disabled={busy} data-testid="agent-identity-row-backup"
                      onClick={() => setDialog({ kind: 'backup', subject: { kind: row.kind, id: row.id } })}>Back up key…</button>
                    <button className="btn-danger btn-sm shrink-0" disabled={busy} data-testid="agent-identity-row-delete"
                      onClick={() => removeOrphan(row)}>Delete key…</button>
                  </>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {doc && (
        <div className="settings-buttons">
          {doc.available && missing > 0 && (
            <button className="btn-secondary btn-sm" disabled={busy} onClick={createAll} title={`${missing} ${missing === 1 ? 'agent has' : 'agents have'} none yet`} data-testid="agent-identities-create-all">
              Create identities for all agents
            </button>
          )}
          {keyed && (
            <button className="btn-secondary btn-sm" disabled={busy} onClick={() => setDialog({ kind: 'backup' })} data-testid="agent-identities-backup">
              Back up all identities…
            </button>
          )}
          {doc.available && (
            <button className="btn-secondary btn-sm" disabled={busy} onClick={() => setDialog({ kind: 'restore' })} data-testid="agent-identities-restore">
              Restore from backup…
            </button>
          )}
        </div>
      )}
      {note && <div className="text-xs text-dim" role="status">{note}</div>}
      {dialog?.kind === 'backup' && (
        <IdentityBackupDialog subject={dialog.subject || null} name={humanizeId(dialog.subject?.id)} onClose={() => setDialog(null)} onDone={load} />
      )}
      {dialog?.kind === 'restore' && <IdentityRestoreDialog onClose={() => setDialog(null)} onDone={load} />}
      {confirmEl}
    </section>
  )
}
