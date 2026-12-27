// Add another account — Claude Code · Codex · Kimi Code 의 두 번째 계정을 들이는 작은 창(M1 · D187 · D173 → D699 · D721). 옛 `pc` 모양(이 PC 의 CLI 를 찾아 Install → Add → Sign in)은
// 걷었다 - 그 일은 Agent Hub › Providers 의 구독 줄이 한다(깔렸으면 Sign in 한 번이 들이기와 로그인, 없으면 줄 안의 Install).
// 줄은 두 번째 계정을 들일 수 있는 행(account_setup 이 있고 깔렸거나 들인 것)만이다. 주 동작 `Add & sign in` 은 묻지 않고 들인다 - 이름표 · 아이디 · 새 폴더는 서버가
// 고른다(`{auto: true}`). `Custom folder…` 가 그 행의 폼(AddAccountForm - 이름표 · 폴더를 고르거나 이미 로그인된 폴더를 잇는다)을 편다. 열린 폼에 쓰던 초안이 있으면
// 둘 다 그 폼을 닫기 전에 묻는다(D492).
// 들이기가 성공하면(이미 로그인된 폴더를 고른 것이 아니면) 그 자리에서 줄 안의 로그인 카드(SignInCard)를 연다 - 창을 띄우지 않는다(D640 → D699 1).
// 로그인 결과는 Agents 가 그 등록을 3초마다 서버 fresh 로 읽어 `statuses` 로 넘긴다(`onLoginStarted` · `onLoginExited`).
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { useAsk } from './AskBox.jsx'
import HarnessLogo from './HarnessLogo.jsx'
import PrivateText, { PrivateInline } from './PrivateText.jsx'
import Modal, { ModalActions, ModalHeader } from './Modal.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import { Button, Notice } from './ui/index.js'
import StudioError from './studio/StudioError.jsx'
import AddAccountForm from '../features/accounts/AddAccountForm.jsx'
import { accountEnvName } from '../features/accounts/accountDraft.js'
import AgentHealthCheck from '../features/agent-hub/AgentHealthCheck.jsx'
import SignInCard from '../features/agent-hub/connect/SignInCard.jsx'
import { addedAccount } from '../features/agent-hub/connect/connectModel.js'
import { agentOuterName } from '../lib/agentCard.js'
import { accountAdded, accountRows } from '../lib/addAgentView.js'
import { displayName } from '../lib/format.js'
import { studioError } from '../lib/studioError.js'

export default function AddAgentPanel({ scan, scanning, onScan, onImported, onClose, onOpen, statuses = {}, duplicateReceipts = [], onDismissDuplicate = null, onLoginStarted = null, onLoginExited = null }) {
  const [accountFor, setAccountFor] = useState(null)  // 지금 Add account 폼이 열린 하네스 id
  const [accountMsg, setAccountMsg] = useState(null)  // {id, agentId, name}
  const [signing, setSigning] = useState(null)        // 로그인 카드를 연 새 계정 {rowId, agentId, name}
  const [quick, setQuick] = useState(null)            // 한 번 누름으로 들이는 중인 하네스 id
  const [quickErr, setQuickErr] = useState(null)      // {id, problem}
  const quickRef = useRef(false)                      // 같은 일 - 다시 그리기 전의 두 번째 누름(미저장 확인을 기다리는 사이도)을 막는다
  const formDirty = useRef(false)                     // 열린 폼에 보내지 않은 초안이 있다(AddAccountForm 의 `onDirtyChange`)
  const { askConfirm, askEl } = useAsk()
  const rows = accountRows(scan)

  const startSignIn = (rowId, agentId, name) => {
    if (signing && signing.agentId !== agentId) onLoginExited?.(signing.agentId, false)
    onDismissDuplicate?.(agentId)
    setSigning({ rowId, agentId, name })
  }
  // 열린 폼을 닫거나 다른 줄의 폼으로 바꾸기 전 - 쓰던 초안이 있으면 묻는다(D492)
  const leaveForm = async () => {
    if (accountFor && formDirty.current && !(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true }))) return false
    formDirty.current = false
    return true
  }
  const openAgent = async () => { if (await leaveForm() && await onOpen(accountMsg.agentId)) onClose() }
  const toggleForm = async (r) => {
    if (!(await leaveForm())) return
    setAccountMsg(null); setQuickErr(null); setAccountFor(accountFor === r.id ? null : r.id)
  }
  const quickAdd = async (r) => {
    if (quickRef.current) return
    quickRef.current = true
    try {
      if (!(await leaveForm())) return
      setQuick(r.id); setQuickErr(null); setAccountMsg(null); setAccountFor(null)
      const made = addedAccount(await api.registerAccount(r.id, { auto: true }))
      if (!made) return
      const rawName = displayName(made.name) || r.name
      const name = agentOuterName(rawName, made.id)
      setAccountMsg({ id: r.id, agentId: made.id, name, rawName })
      onImported && onImported(made.id)
      if (r.account_setup?.login) startSignIn(r.id, made.id, name)
    } catch (e) {
      setQuickErr({ id: r.id, problem: studioError(e, { doing: `add ${r.name}` }) })
    } finally {
      quickRef.current = false
      setQuick(null)
    }
  }
  useEffect(() => {
    const received = new Set(duplicateReceipts.map((r) => r.agentId))
    setSigning((cur) => received.has(cur?.agentId) ? null : cur)
    setAccountMsg((cur) => received.has(cur?.agentId) ? null : cur)
  }, [duplicateReceipts])
  const renderRow = (r) => (
    <li key={r.id} data-testid={`catalog-row-${r.id}`} data-catalog-row={r.id}>
      <div className="settings-row">
        <div className="min-w-0 flex items-center gap-3 flex-1">
          <HarnessLogo agentRef={r.id} size={22} title={r.name} />
          <span className="text-sm text-ink truncate">{r.name}</span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button type="button" onClick={() => quickAdd(r)} disabled={Boolean(quick)} aria-busy={quick === r.id || undefined}
            className="btn-primary btn-sm" data-testid={`catalog-quick-add-${r.id}`} title={`Adds another ${r.name} sign-in in a new folder of its own`}>
            {quick === r.id ? 'Adding…' : 'Add & sign in'}
          </button>
          <button type="button" onClick={() => toggleForm(r)}
            aria-expanded={accountFor === r.id} className="btn-secondary btn-sm"
            data-testid={`catalog-add-account-${r.id}`} title="Choose the label and folder, or use a folder that is already signed in">
            Custom folder…
          </button>
        </div>
      </div>
      {quickErr?.id === r.id && <StudioError error={quickErr.problem} className="px-4 pb-2" />}
      {duplicateReceipts.some((receipt) => receipt.rowId === r.id) && (
        <div className="px-4 pb-2" data-testid={`catalog-account-duplicate-${r.id}`}>
          {duplicateReceipts.filter((receipt) => receipt.rowId === r.id).map(({ agentId, notice }) => (
            <Notice key={agentId} tone="warn" surface="plain" title={notice.title} onClose={() => onDismissDuplicate?.(agentId)}>{notice.detail}</Notice>
          ))}
        </div>
      )}
      {accountFor === r.id && (
        <div className="px-4 pb-3" data-testid={`catalog-account-form-${r.id}`}>
          <AddAccountForm vendor={r.id} vendorName={r.name} setup={r.account_setup} onCancel={() => setAccountFor(null)}
            onDirtyChange={(dirty) => { formDirty.current = dirty }}
            onSubmit={async (body) => {
              // 실패하면 여기서 던진다 - 폼이 까닭을 보이고 로그인 카드로 넘어가지 않는다
              await api.registerAccount(r.id, body)
              const rawName = `${r.name} · ${body.label.trim()}`
              const name = agentOuterName(rawName, r.name || body.id)
              setAccountMsg({ id: r.id, agentId: body.id, name, rawName })
              setAccountFor(null)
              onImported && onImported(body.id)
              // 새 폴더의 계정은 곧바로 로그인 카드다(D640) - 이미 로그인된 폴더를 고른 등록은 열지 않는다(상태 줄이 그 로그인을 말한다)
              if (r.account_setup?.login && body.existing !== true) startSignIn(r.id, body.id, name)
              return true
            }} />
        </div>
      )}
      {accountMsg?.id === r.id && (
        <div role="status" data-testid={`catalog-account-msg-${r.id}`} className="px-4 pb-2 text-xs text-ok flex items-center gap-2 flex-wrap">
          <span><PrivateInline text={accountAdded(accountMsg.rawName)} /></span>
          {statuses[accountMsg.agentId]?.logged_in === true ? (
            <span className="text-ok" data-testid={`catalog-account-signed-in-${r.id}`}>
              Signed in as {statuses[accountMsg.agentId].email ? <PrivateText value={statuses[accountMsg.agentId].email} /> : 'this account'}
              {/* 개인 계정의 조직 이름은 `<메일>'s Organization` 꼴이다 - 조직도 문장째 가린다(D703) */}
              {statuses[accountMsg.agentId].org ? <PrivateInline text={` (${statuses[accountMsg.agentId].org})`} /> : null}
            </span>
          ) : r.account_setup?.login ? (
            signing?.agentId !== accountMsg.agentId && (
              <Button size="sm" onClick={() => startSignIn(r.id, accountMsg.agentId, accountMsg.name)} data-testid={`catalog-account-login-${r.id}`}>Sign in</Button>
            )
          ) : (
            <span className="text-mut">Sign in from a terminal using this account&apos;s folder ({r.account_setup?.env || accountEnvName(r.id)}).</span>
          )}
        </div>
      )}
      {signing?.rowId === r.id && (
        <SignInCard key={`login:${signing.agentId}`} agentId={signing.agentId} name={signing.name} status={statuses[signing.agentId]}
          onStarted={() => onLoginStarted?.(signing.agentId, r.id)} onExited={() => onLoginExited?.(signing.agentId, true)}
          onDone={() => { const id = signing.agentId; setSigning(null); onLoginExited?.(id, false) }} />
      )}
      {accountMsg?.id === r.id && signing?.agentId !== accountMsg.agentId && statuses[accountMsg.agentId]?.logged_in === true && (
        <AgentHealthCheck key={accountMsg.agentId} agentId={accountMsg.agentId} name={accountMsg.name}
          onLogin={() => startSignIn(r.id, accountMsg.agentId, accountMsg.name)} onOpen={openAgent} />
      )}
    </li>
  )

  const close = async () => {
    if (!(await leaveForm())) return
    if (signing) onLoginExited?.(signing.agentId, false)
    onClose()
  }

  return (
    <Modal onClose={close} label="Add another account" size="sm" padded>
      <ModalHeader title="Add another account" onClose={close} />
      {scan === null && <ActivityIndicator label="Scanning" className="text-xs text-dim" live />}
      {scan !== null && (rows.length === 0
        ? <div className="text-sm text-dim" data-testid="catalog-account-empty">Install Claude Code, Codex or Kimi Code first</div>
        : <ul className="settings-group">{rows.map(renderRow)}</ul>)}
      <ModalActions>
        {onScan && (
          <button type="button" onClick={onScan} disabled={scanning} className="btn-secondary" data-testid="catalog-rescan">
            {scanning ? 'Scanning…' : 'Rescan'}
          </button>
        )}
        <button type="button" onClick={close} className="btn-primary btn-lg" data-testid="add-agent-done">Done</button>
      </ModalActions>
      {askEl}
    </Modal>
  )
}
