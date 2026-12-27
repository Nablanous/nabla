// Agent · Del 상세의 `Nostr identity` 구역(D589) — npub 과 상태, 그 상태에서 줄 수 있는 단추.
//
// 구역을 여는 것이 "npub 이 처음 필요한 자리" 다: 한 줄 읽기(GET)는 신원이 없으면 서버가 그 자리에서 만든다(owner 결정 Q2 — 키링이 없는 PC 에서는 만들지
// 않고 그렇게 말한다). 비밀 열쇠(nsec)는 이 화면에 오지 않는다 — 꺼내는 길은 암호 백업(ncryptsec) 하나이고, 받는 칸은 nsec 를 보내기 전에 막는다.
// 쓰기는 서버가 브라우저 세션만 받고, 백업 · 되살리기는 이 PC 의 브라우저만 받는다. 이 구역이 닫힌 세션(계정 세션)에서는 구역을 그리지 않는다.
import { useCallback, useEffect, useState } from 'react'
import { api } from '../../api.js'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { backupFileName, identityActions, identityLine, passphraseProblem, restoreBody, restoreSummary, shortNpub, STRENGTHS } from '../../lib/agentIdentity.js'
import { humanizeId } from '../../lib/format.js'
import { studioError } from '../../lib/studioError.js'
import { storageName } from './connect/connectModel.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'

const LABEL = 'w-32 shrink-0 text-xs text-dim'
const LINE = 'flex gap-3 py-1.5 border-b border-line last:border-b-0'
const TONE = { ok: 'text-ink', warn: 'text-warn', mut: 'text-mut' }

const ACTION_LABELS = {
  create: 'Create identity', backup: 'Back up key…', restore: 'Restore from backup…', rotate: 'Replace key…',
  relink: 'Reconnect key', adopt: 'Use the previous identity', fresh: 'Create a new identity', delete: 'Delete key…',
}

export function copyText(text, done) {
  Promise.resolve().then(() => navigator.clipboard.writeText(text)).then(() => done('Copied'), () => done('Copy failed'))
}

export function downloadText(name, text, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([text], { type }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 0)
}

/** 되돌리기 어려운 동작(바꾸기 · 지우기)의 확인 창 — 그 에이전트의 id 를 똑같이 쳐야 단추가 켜진다. 서버도 같은 글을 다시 잰다. */
export function TypedConfirm({ title, hint, word, confirmLabel, onOk, onClose }) {
  const [text, setText] = useState('')
  return (
    <Modal onClose={onClose} label={title} size="sm" padded portal boxTestId="identity-typed-confirm">
      <ModalHeader title={title} onClose={onClose} />
      <p className="text-sm text-mut leading-relaxed">{hint}</p>
      <input className="input w-full mt-3 font-mono" aria-label={`Type ${word} to confirm`} placeholder={word} value={text} autoFocus
        onChange={(ev) => setText(ev.target.value)} onKeyDown={(ev) => { if (ev.key === 'Enter' && text === word) onOk(text) }}
        data-testid="identity-typed-confirm-input" spellCheck={false} />
      <ModalActions>
        <button className="btn-secondary" onClick={onClose}>Cancel</button>
        <button className="btn-danger" disabled={text !== word} onClick={() => onOk(text)} data-testid="identity-typed-confirm-ok">{confirmLabel}</button>
      </ModalActions>
    </Modal>
  )
}

/** `ask({title, hint, word, confirmLabel})` → 친 글(맞을 때만) 또는 null. `el` 을 한 번 그려 둔다. */
export function useTypedConfirm() {
  const [spec, setSpec] = useState(null)
  const ask = (next) => new Promise((resolve) => setSpec({ ...next, resolve }))
  const finish = (value) => { spec?.resolve(value); setSpec(null) }
  const el = spec ? <TypedConfirm {...spec} onOk={(value) => finish(value)} onClose={() => finish(null)} /> : null
  return { ask, el }
}

/** 백업 창 — 암호 둘과 강도를 받아 서버가 만든 ncryptsec(하나) 또는 모두 백업(JSON)을 보이고 복사 · 내려받기를 준다. `subject` 가 없으면 모두 백업이다. */
export function IdentityBackupDialog({ subject = null, name = '', onClose, onDone = null }) {
  const [pass, setPass] = useState('')
  const [again, setAgain] = useState('')
  const [strength, setStrength] = useState(STRENGTHS[0].value)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [out, setOut] = useState(null)        // 만든 백업 글
  const [note, setNote] = useState('')
  const problem = passphraseProblem(pass, again)
  const make = async () => {
    setBusy(true); setErr(null)
    try {
      const doc = subject ? await api.backupAgentIdentity(subject.kind, subject.id, pass, strength) : await api.backupAllAgentIdentities(pass, strength)
      const text = subject ? doc.ncryptsec : JSON.stringify(doc, null, 2)
      setOut({ text, skipped: subject ? [] : doc.skipped || [], count: subject ? 1 : (doc.identities || []).length })
      setPass(''); setAgain('')
      onDone?.()
    } catch (e) { setErr(studioError(e, { doing: 'create the backup' })) } finally { setBusy(false) }
  }
  const title = subject ? `Back up ${name || subject.id}'s key` : 'Back up all identities'
  return (
    <Modal onClose={onClose} label={title} testId="identity-backup-dialog" padded className="w-[520px] max-w-[92vw]">
      <ModalHeader title={title} onClose={onClose} />
      {!out ? (
        <div className="space-y-3">
          <p className="text-sm text-mut">
            {subject ? 'Encrypted with your passphrase. Anyone with the backup and the passphrase can act as this agent.'
              : 'Encrypted with your passphrase. Anyone with the file and the passphrase can act as these agents.'}
          </p>
          {/* NIP-49 의 두 경고 — 릴레이에 올리지 말 것(오프라인 대입), 암호를 잊으면 되찾을 길이 없다 */}
          <p className="text-xs text-warn" data-testid="identity-backup-warnings">
            Don&apos;t post this backup on Nostr relays. If you forget the passphrase, the backup can&apos;t be opened.
          </p>
          <input type="password" className="input w-full" aria-label="Passphrase" placeholder="Passphrase" autoComplete="new-password"
            value={pass} onChange={(ev) => setPass(ev.target.value)} data-testid="identity-passphrase" />
          <input type="password" className="input w-full" aria-label="Repeat passphrase" placeholder="Repeat passphrase" autoComplete="new-password"
            value={again} onChange={(ev) => setAgain(ev.target.value)} data-testid="identity-passphrase-again" />
          <select className="input w-full" aria-label="Backup strength" value={strength} onChange={(ev) => setStrength(Number(ev.target.value))}>
            {STRENGTHS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </select>
          {pass && problem && <div className="text-xs text-err" role="status" data-testid="identity-passphrase-problem">{problem}</div>}
          <StudioError error={err} />
          <ModalActions>
            <button className="btn-secondary" onClick={onClose}>Cancel</button>
            <button className="btn-primary" disabled={busy || Boolean(problem)} onClick={make} data-testid="identity-backup-create">
              {busy ? 'Encrypting…' : 'Create backup'}
            </button>
          </ModalActions>
        </div>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-mut" data-testid="identity-backup-ready">
            {subject ? 'Keep this backup and its passphrase in separate safe places.' : `${out.count} identities in one encrypted file. Download it and keep the passphrase apart.`}
          </p>
          {/* 한 에이전트의 백업은 글 한 줄(ncryptsec)이라 보이고 고를 수 있게 둔다. 모두 백업은 파일이라 그리지 않는다(복사 · 내려받기만) */}
          {subject && <textarea className="input w-full font-mono text-xs h-28" readOnly value={out.text} aria-label="Encrypted backup" data-testid="identity-backup-text" />}
          <StudioError testId="identity-backup-skipped" error={out.skipped.length > 0 && {
            line: `Couldn't back up ${out.skipped.map((s) => humanizeId(s.id)).join(', ')}`, detail: out.skipped.map((s) => `${s.id}: ${s.reason}`).join('\n') }} />
          {note && <div className="text-xs text-dim" role="status">{note}</div>}
          <ModalActions>
            <button className="btn-secondary" onClick={() => copyText(out.text, setNote)}>Copy</button>
            <button className="btn-secondary" data-testid="identity-backup-download"
              onClick={() => downloadText(backupFileName(subject), out.text, subject ? 'text/plain' : 'application/json')}>Download</button>
            <button className="btn-primary" onClick={onClose}>Done</button>
          </ModalActions>
        </div>
      )}
    </Modal>
  )
}

/** 되살리기 창 — 붙인 백업(ncryptsec 하나 또는 모두 백업 JSON)과 암호. `subject` 가 있으면 한 줄짜리 백업의 대상이다. */
export function IdentityRestoreDialog({ subject = null, onClose, onDone = null }) {
  const [text, setText] = useState('')
  const [pass, setPass] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [summary, setSummary] = useState(null)
  const readFile = (file) => { if (file) file.text().then(setText).catch((e) => setErr(studioError(e, { doing: 'read the file' }))) }
  const restore = async () => {
    const plan = restoreBody(text, pass, subject)
    if (plan.error) { setErr({ line: plan.error }); return }
    setBusy(true); setErr(null)
    try {
      const doc = await api.restoreAgentIdentities(plan.body)
      const result = restoreSummary(doc.results)
      // 한 에이전트의 백업이 안 열리면(틀린 암호 · 다른 에이전트의 백업) 창에 남아 다시 해 보게 한다 — 상태는 그대로다
      if (subject && result.failures.length && result.failures.length === (doc.results || []).length) {
        setErr(studioError(doc.results[0]?.reason, { doing: 'restore the key' }))
        return
      }
      setSummary(result)
      setText(''); setPass('')
      onDone?.()
    } catch (e) { setErr(studioError(e, { doing: 'restore the key' })) } finally { setBusy(false) }
  }
  return (
    <Modal onClose={onClose} label="Restore from backup" testId="identity-restore-dialog" padded className="w-[520px] max-w-[92vw]">
      <ModalHeader title="Restore from backup" onClose={onClose} />
      {!summary ? (
        <div className="space-y-3">
          <textarea className="input w-full font-mono text-xs h-28" value={text} onChange={(ev) => setText(ev.target.value)}
            aria-label="Encrypted backup" placeholder="ncryptsec1…" data-testid="identity-restore-text" spellCheck={false} />
          <input type="file" accept=".txt,.json,text/plain,application/json" className="text-xs text-mut" aria-label="Backup file"
            onChange={(ev) => readFile(ev.target.files?.[0])} />
          <input type="password" className="input w-full" aria-label="Passphrase" placeholder="Passphrase" autoComplete="current-password"
            value={pass} onChange={(ev) => setPass(ev.target.value)} data-testid="identity-restore-passphrase" />
          <StudioError error={err} testId="identity-restore-error" />
          <ModalActions>
            <button className="btn-secondary" onClick={onClose}>Cancel</button>
            <button className="btn-primary" disabled={busy || !text.trim() || !pass} onClick={restore} data-testid="identity-restore-submit">
              {busy ? 'Restoring…' : 'Restore'}
            </button>
          </ModalActions>
        </div>
      ) : (
        <div className="space-y-2">
          {summary.failures.length
            ? <StudioError error={{ line: summary.text, detail: summary.failures.join('\n') }} testId="identity-restore-summary" />
            : <div className="text-sm text-ink" role="status" data-testid="identity-restore-summary">{summary.text}</div>}
          <ModalActions><button className="btn-primary" onClick={onClose}>Done</button></ModalActions>
        </div>
      )}
    </Modal>
  )
}

export default function AgentIdentity({ kind, subjectId, name = '' }) {
  const open = useRouteOpen('GET', `/api/agent-identities/${kind}/${subjectId}`)
  const { ask, el: confirmEl } = useTypedConfirm()
  const [view, setView] = useState(null)
  const [err, setErr] = useState(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [dialog, setDialog] = useState(null)        // 'backup' | 'restore'
  const subject = { kind, id: subjectId }
  const label = name || humanizeId(subjectId)

  const load = useCallback(() => {
    setErr(null)
    return api.agentIdentity(kind, subjectId).then(setView).catch((e) => setErr({ ...studioError(e, { doing: 'load the identity' }), retry: load }))
  }, [kind, subjectId])
  useEffect(() => { if (open) load() }, [open, load])

  if (!open) return null

  const run = async (call) => {
    setBusy(true); setErr(null); setNote('')
    try { const next = await call(); if (next) setView(next) } catch (e) { setErr(studioError(e, { doing: 'change the identity' })) } finally { setBusy(false) }
  }
  // 되돌리기 어려운 둘(바꾸기 · 지우기)은 에이전트 id 를 쳐야 단추가 켜진다 — 서버도 같은 글을 다시 잰다
  const typed = (title, hint, confirmLabel) => ask({ title, hint: `${hint} Type ${subjectId} to confirm.`, word: subjectId, confirmLabel })
  const act = async (action) => {
    if (action === 'backup') return setDialog('backup')
    if (action === 'restore') return setDialog('restore')
    if (action === 'create') return run(() => api.createAgentIdentity(kind, subjectId))
    if (action === 'relink') return run(() => api.relinkAgentIdentity(kind, subjectId))
    if (action === 'adopt') return run(() => api.adoptAgentIdentity(kind, subjectId))
    if (action === 'rotate') {
      const confirm = await typed(`Replace ${label}'s key?`, 'Nostr has no standard key migration, so other apps see a new identity.', 'Replace key')
      if (confirm) return run(() => api.rotateAgentIdentity(kind, subjectId, confirm))
      return undefined
    }
    if (action === 'delete' || action === 'fresh') {
      const confirm = await typed(`Delete ${label}'s key?`, "Back up the key first. Without a backup this can't be undone.", 'Delete key')
      if (!confirm) return undefined
      return run(async () => {
        const gone = await api.deleteAgentIdentity(kind, subjectId, confirm)
        return action === 'fresh' ? api.createAgentIdentity(kind, subjectId) : gone
      })
    }
    return undefined
  }

  const line = identityLine(view)
  const backup = view?.backup?.at ? `Backed up ${String(view.backup.at).slice(0, 10)}` : view?.npub ? 'Not backed up' : null
  return (
    <div data-testid="agent-identity" data-state={view?.state || ''}>
      {view?.npub && (
        <div className={`${LINE} items-center`} data-testid="agent-identity-npub">
          <div className={LABEL}>Nostr</div>
          <div className="text-xs font-mono min-w-0 flex-1 truncate text-ink" title={view.npub} aria-label={view.npub}>{shortNpub(view.npub)}</div>
          <button className="btn-secondary btn-sm" onClick={() => copyText(view.npub, setNote)} data-testid="agent-identity-copy">Copy</button>
        </div>
      )}
      <div className={LINE}>
        <div className={LABEL}>Status</div>
        <div className={`text-xs min-w-0 flex-1 ${TONE[line.tone]}`} data-testid="agent-identity-state">{line.text}</div>
      </div>
      {backup && (
        <div className={LINE}>
          <div className={LABEL}>Backup</div>
          <div className={`text-xs min-w-0 flex-1 ${view?.backup?.at ? 'text-ink' : 'text-warn'}`} data-testid="agent-identity-backup">{backup}</div>
        </div>
      )}
      {identityActions(view).length > 0 && (
        <div className="flex flex-wrap gap-1.5 py-2" data-testid="agent-identity-actions">
          {identityActions(view).map((action) => (
            <button key={action} className="btn-secondary btn-sm" disabled={busy} onClick={() => act(action)} data-testid={`agent-identity-action-${action}`}>
              {ACTION_LABELS[action]}
            </button>
          ))}
        </div>
      )}
      {note && <div className="text-xs text-dim pb-1" role="status">{note}</div>}
      <StudioError error={err} onRetry={err?.retry} className="pb-1" testId="agent-identity-error" />
      {/* 기술 정보(접힘) — 16진 공개 키 · 열쇠 차례 · 만든 때 · 키링 이름 · 이력. 비밀은 여기에도 없다 */}
      {view?.pubkey && (
        <details className="py-1" data-testid="agent-identity-technical">
          <summary className="cursor-pointer select-none py-1 text-xs text-mut hover:text-ink">Technical details</summary>
          <div className={LINE}><div className={LABEL}>Public key (hex)</div><div className="text-xs font-mono min-w-0 flex-1 break-all text-ink" data-testid="agent-identity-hex">{view.pubkey}</div></div>
          <div className={LINE}><div className={LABEL}>Key number</div><div className="text-xs min-w-0 flex-1 text-ink" data-testid="agent-identity-seq">{view.seq}</div></div>
          <div className={LINE}><div className={LABEL}>Created</div><div className="text-xs min-w-0 flex-1 text-ink">{String(view.created_at || '').replace('T', ' ').slice(0, 16)}</div></div>
          <div className={LINE}><div className={LABEL}>Stored in</div><div className="text-xs min-w-0 flex-1 text-ink" data-testid="agent-identity-store">{storageName(view.store)}</div></div>
          {(view.history || []).length > 0 && (
            <div className={LINE}>
              <div className={LABEL}>Earlier keys</div>
              <div className="text-xs font-mono min-w-0 flex-1 text-mut space-y-0.5" data-testid="agent-identity-history">
                {view.history.map((item) => <div key={`${item.pubkey}-${item.retired_at}`} title={item.npub || ''}>{shortNpub(item.npub)} · {item.reason}</div>)}
              </div>
            </div>
          )}
        </details>
      )}
      {dialog === 'backup' && <IdentityBackupDialog subject={subject} name={label} onClose={() => setDialog(null)} onDone={load} />}
      {dialog === 'restore' && <IdentityRestoreDialog subject={subject} onClose={() => setDialog(null)} onDone={load} />}
      {confirmEl}
    </div>
  )
}
