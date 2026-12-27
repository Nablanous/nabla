// 계정은 로스터 선택의 한 편이다. 자격 값을 받는 입력란은 없다.
// Agent Hub › Providers › Advanced › Installed tools 의 계정 줄(D198 - 옛 Settings › Agents, D670) — 계정마다 로그인 상태(공식 `claude auth status` 의 메일 · 조직), 지금 쓸 수 있는 버킷의 사용량
// 막대, 로그인 전이면 Login(앱 안 작은 터미널 창의 공식 로그인, D474)을 보인다. 등록 직후의 Login 도 여기서 이어진다 — 예전에는 Agents 탭으로 가야 했다.
// 사용량이 막힌 계정은 이름(`Not connected` · `Login expired` · `Usage unavailable`)과 고치는 길을 같은 줄에 보인다(D483) - Sign in(만료면 Sign in again) ·
// Change folder(쓰던 로그인이 다른 폴더에 있을 때, 인라인 폼) · Retry. 낱말과 규칙은 Usage 탭 카드와 같다(`usageBar.accountProblem` · `accountFix.fixActions`).
import { useState } from 'react'
import { api } from '../../api.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import Switch from '../../components/Switch.jsx'
import { Notice } from '../../components/ui/index.js'
import StateWord from '../../components/StateWord.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import PrivateText, { PrivateInline } from '../../components/PrivateText.jsx'
import AccountDependencyDialog from './AccountDependencyDialog.jsx'
import AddAccountForm from './AddAccountForm.jsx'
import AccountFixButtons from './AccountFixButtons.jsx'
import ChangeFolderForm from './ChangeFolderForm.jsx'
import { accountEnvName } from './accountDraft.js'
import { fixActions } from './accountFix.js'
import { useAccountLogin } from './useAccountLogin.jsx'
import { refreshUsage, useLiveUsage } from '../../lib/liveData.js'
import { agentOuterName, cardUsage } from '../../lib/agentCard.js'
import { accountProblem, accountsOf } from '../../lib/usageBar.js'
import { ACCOUNT_CLEANUP_WARNING, duplicateSignInNotice } from '../../lib/signInCard.js'
import { UsageBar } from '../../components/UsageParts.jsx'

function AccountRow({ agent, envName, busy, change, status: st, usageRow, account, onLogin, onRelinked, onReplace, onRemove }) {
  const [changing, setChanging] = useState(false)
  // 보내지 않은 Change folder 초안은 미저장 작업이다(D492) - Agent Hub 의 떠남 확인(Back · 다른 화면에서 돌아온 홈, D746)과 앱의 등록부가 묻는다
  const [relinkDraft, setRelinkDraft] = useState(false)
  useDirtyGuard({ label: 'Agent Hub · Change folder', dirty: changing && relinkDraft, discard: () => setChanging(false) })
  const u = cardUsage(usageRow)
  // 로그인 줄 - 메일은 가린 글이고(D703) 줄의 툴팁에는 싣지 않는다. 개인 계정의 조직 이름은 `<메일>'s Organization` 꼴이라 조직도 문장째 가린다
  const signedIn = st?.logged_in === true && st.uniqueness_verified !== false && !st.duplicate_of
  const org = signedIn && st.org ? <PrivateInline text={` (${st.org})`} /> : null
  const problem = accountProblem(account)
  const actions = fixActions({ problem, loggedIn: st?.logged_in ?? null, loginAvailable: !!st?.login_available,
    relinkable: agent.relinkable === true })
  const rawLabel = agent.account?.label || agent.name || agent.id
  const safeName = agentOuterName(agent.name || agent.account?.label, agent.id)
  const items = [
    !agent.default && { id: 'set-default', label: 'Set default', disabled: busy || !agent.enabled, onSelect: () => change(() => api.setCatalogDefault(agent.id)) },
    onReplace && { id: 'replace', label: 'Replace account…', disabled: busy, testId: `account-replace-${agent.id}`, onSelect: () => onReplace(agent, safeName) },
    agent.removable !== false && onRemove && { type: 'sep' },
    agent.removable !== false && onRemove && { id: 'remove', label: 'Remove account', danger: true, disabled: busy, testId: `account-remove-${agent.id}`, onSelect: () => onRemove(agent, safeName) },
  ].filter(Boolean)
  return <div data-testid={`account-${agent.id}`}>
    <div className="settings-row account-line">
      <div className="settings-row-text">
        <div className="settings-row-title truncate"><PrivateInline text={rawLabel} /></div>
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-dim" data-testid={`account-signin-${agent.id}`}>
          {signedIn && (st.email ? <span className="private-line"><span>Signed in as </span><PrivateText value={st.email} />{org}</span>
            : <span className="min-w-0 truncate">Signed in{org}</span>)}
          {st?.uniqueness_verified === false && <span>Checking sign-in</span>}
          {st?.duplicate_of && <span>Already connected</span>}
          {st?.logged_in === false && !st.duplicate_of && <span>Not signed in</span>}
          {problem && (
            <StateWord tone="waiting" data-testid={`account-problem-${agent.id}`} title={[problem.hint, problem.reason].filter(Boolean).join(' · ')}>{problem.label}</StateWord>
          )}
          {u && (
            <span className="flex shrink-0 items-center gap-1.5 tabular-nums" data-testid={`account-usage-${agent.id}`} title={u.title}>
              <UsageBar percent={u.percent} mode="used" severity={u.severity} track="bg-line" className="w-12" />
              <span className="text-mut">{u.text}</span>
              {u.suffix && <span>{u.suffix}</span>}
            </span>
          )}
        </div>
        {/* 폴더 경로에도 메일이 들 수 있다(`C:\Profiles\work@example.test`) - 경로 속 주소만 가린 글로(D703). 변수 이름은 가림 밖이다(`=` 는 atext 다) */}
        {agent.account_explicit === false ? <p className="text-xs text-dim">Uses the CLI's current profile</p> :
          agent.account?.config_dir && <p className="break-all font-mono text-xs text-dim" data-testid={`account-folder-${agent.id}`}>
            {envName}=<PrivateInline text={agent.account.config_dir} /></p>}
      </div>
      <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
        <AccountFixButtons id={agent.id} actions={actions} busy={busy} changing={changing}
          onLogin={onLogin} onToggleChange={() => setChanging(!changing)} onRetry={() => refreshUsage(true)} />
        {agent.default && <span className="status-text">Default</span>}
        <Switch checked={agent.enabled} disabled={busy} aria-label={`${safeName} account enabled`}
          onChange={(on) => change(() => api.setAccountEnabled(agent.id, on))} />
        <MoreButton label={`More actions for ${safeName}`} items={items} testId={`account-more-${agent.id}`} />
      </div>
    </div>
    {changing && actions.changeFolder && (
      <div className="account-form">
        <ChangeFolderForm id={agent.id} name={safeName} envName={envName} busy={busy}
          onCancel={() => setChanging(false)} onDirtyChange={setRelinkDraft}
          onSubmit={async (body) => {
            // 실패는 던져서 폼 안에 보인다(AgentCatalog 맨 위 배너로 보내지 않는다)
            await change(() => api.relinkAccount(agent.id, body), { throwError: true })
            setChanging(false)
            onRelinked()
          }} />
      </div>
    )}
  </div>
}

export default function Accounts({ row, busy, change, providerLogin = null, accountStatuses = null }) {
  const [adding, setAdding] = useState(false)
  // 보내지 않은 Add account 초안도 미저장 작업이다(D492) - Connect agents 의 구독 줄 계정 폼(ConnectSettings)과 같은 이름으로 등록부 · 떠남 확인에 오른다(D746)
  const [addDraft, setAddDraft] = useState(false)
  useDirtyGuard({ label: 'Agent Hub · Add account', dirty: adding && addDraft, discard: () => setAdding(false) })
  const [dupMsgs, setDupMsgs] = useState([])
  const [depDialog, setDepDialog] = useState(null)
  const envName = row.account_setup?.env || accountEnvName(row.id)
  const agents = row.agents || []
  const duplicateMessages = providerLogin ? providerLogin.receipts
    .filter((r) => r.context?.surface === 'advanced' && r.context.providerId === row.id)
    .map((r) => ({ agentId: r.agentId, ...duplicateSignInNotice(r.outcome) })) : []
  const notices = [...dupMsgs, ...duplicateMessages]
  const dismiss = (id) => {
    providerLogin?.dismiss(id)
    setDupMsgs((cur) => cur.filter((n) => n.agentId !== id))
  }
  const onDuplicate = async (id, outcome) => {
    if (!providerLogin) setDupMsgs((cur) => [...cur.filter((n) => n.agentId !== id), { agentId: id, ...duplicateSignInNotice(outcome) }])
    await change(() => api.agentCatalog(true))
  }
  const onRemove = (agent, name) => {
    setDepDialog({
      mode: 'remove',
      accountId: agent.id,
      accountName: name,
      onConfirmRemove: (deleteOpts) => change(async () => {
        const result = await api.deleteRosterAgent(agent.id, deleteOpts)
        login.stopWatching(agent.id)
        providerLogin?.dismiss(agent.id)
        setDupMsgs((cur) => [...cur.filter((n) => n.agentId !== agent.id),
          ...(result?.cleanup_pending ? [{ agentId: agent.id, title: ACCOUNT_CLEANUP_WARNING }] : [])])
        return api.agentCatalog(true)
      }, { throwError: true }),
    })
  }
  const onReplace = (agent, name) => {
    setDepDialog({ mode: 'replace', accountId: agent.id, accountName: name })
  }
  // 로그인 카드(D474) — 열린 카드와, 결과를 기다리며 그 계정을 서버 fresh 로 3초마다 읽는 일. 카드가 끝나면 사용량도 한 번 다시 읽는다(만료가 풀렸는지)
  const login = useAccountLogin(agents, { onFinished: () => refreshUsage(true), onDuplicate,
    providerLogin, providerId: row.id, cachedOnly: true, accountStatuses })
  const usage = useLiveUsage({ full: false })
  const usageById = new Map((usage.data?.agents || []).map((r) => [r.id, r]))
  const accountById = new Map(accountsOf(usage.data).map((a) => [a.id, a]))
  return <div className="account-lines" data-testid={`accounts-${row.id}`}>
    {agents.map(agent => {
      const usageRow = usageById.get(agent.id)
      return <AccountRow key={agent.id} agent={agent} envName={envName} busy={busy} change={change}
        status={login.statuses[agent.id]} usageRow={usageRow}
        account={usage.loaded ? accountById.get(usageRow?.account_id) : null}
        onLogin={() => { dismiss(agent.id); login.login(agent.id) }}
        onReplace={onReplace}
        onRemove={onRemove}
        onRelinked={() => {
          // 새 폴더의 로그인 상태와 사용량을 바로 읽는다 - 서버가 이 계정의 사용량 캐시만 비웠으니 그 칸만 새로 조회된다
          login.refresh(agent.id, { fresh: true })
          refreshUsage(false, { full: true, afterChange: true })
        }} />
    })}
    {notices.length > 0 && <div className="account-form" data-testid={`accounts-duplicate-${row.id}`}>
      {notices.map((n) => <Notice key={n.agentId} tone="warn" surface="plain" title={n.title}
        onClose={() => dismiss(n.agentId)}>{n.detail}</Notice>)}
    </div>}
    <div className="account-form"><button className="btn-secondary btn-sm" disabled={busy} onClick={() => setAdding(!adding)}>{adding ? 'Cancel' : 'Add account'}</button></div>
    {adding && (
      <div className="account-form"><AddAccountForm
        vendor={row.id}
        vendorName={row.name}
        setup={row.account_setup || null}
        busy={busy}
        onDirtyChange={setAddDraft}
        onSubmit={async (body) => {
          // 거절은 던져서 폼 안에 보인다(폴더 바꾸기와 같다) - 폼이 그 까닭으로 Advanced 를 펴고 폴더 · 아이디 칸을 보인다. 맨 위 배너로 삼키면 폼은 실패를 모른다(D640)
          const saved = await change(() => api.registerAccount(row.id, body), { throwError: true })
          if (saved) {
            setAdding(false)
            // 새 폴더의 계정은 곧바로 로그인 카드다(D640) - 이미 로그인된 폴더를 고른 등록 · 실패한 등록은 열지 않는다
            if (row.account_setup?.login && body.existing !== true) login.login(body.id, agentOuterName(`${row.name} · ${body.label}`, row.name || body.id))
          }
          return saved
        }}
      /></div>
    )}
    {login.pane}
    {depDialog && (
      <AccountDependencyDialog
        mode={depDialog.mode}
        accountId={depDialog.accountId}
        accountName={depDialog.accountName}
        onClose={() => setDepDialog(null)}
        onConfirmRemove={depDialog.onConfirmRemove}
        onCompleted={({ removed }) => {
          if (!removed) change(() => api.agentCatalog(true))
        }}
      />
    )}
  </div>
}
