// Providers 에서 고른 본인의 다른 컴퓨터(D883) - 그 컴퓨터에 들인 제공자와 계정을 이 PC 의 것과 같은 두 칸으로 보이고, 로그인을 여기서 끝낸다. 자격은 그 컴퓨터에만 남는다.
// 더하기 · 설치 · 켜고 끄기는 그 컴퓨터 앞에서 하는 일이라 없다. 어느 컴퓨터인지는 쪽 머리의 고르기와 상세의 상태 줄, 로그인 카드가 말한다.
import { useContext, useEffect, useRef, useState } from 'react'
import { computerApi } from '../../../api.js'
import Banner from '../../../components/Banner.jsx'
import DetailFrame from '../../../components/DetailFrame.jsx'
import StateWord from '../../../components/StateWord.jsx'
import { Notice, Toast, useAsk } from '../../../components/ui/index.js'
import { agentOuterName } from '../../../lib/agentCard.js'
import { PaneShown } from '../../../lib/paneShown.js'
import { confirmAgentLogin } from '../../engine-chat/placeOpener.js'
import { BoardRow } from '../Equipment.jsx'
import AwaySignInCard from './AwaySignInCard.jsx'
import { useAskComputer, useAskTrouble } from './askComputer.js'
import { ConnectLogo, ProviderRow } from './ConnectParts.jsx'
import ProviderPanes, { PROVIDER_FACE } from './ProviderPanes.jsx'
import { newAttempt, otherProviders } from './otherComputer.js'

const CHECKING_MS = 2_000
const CHECKS = 20                                        // 확인이 끝나지 않는 계정이 있어도 빠른 되읽기는 여기까지다
const accountsOf = (computer, opened) => computer.providerAccounts({ opened }).then((answer) => ({ ...answer, opened }))

/** 그 컴퓨터의 계정 목록 - `{ accounts, error, reading, load(opened) }` */
export function useOtherAccounts(deviceId, visible) {
  const { data, ...read } = useAskComputer(deviceId, visible, accountsOf, 'provider-accounts')
  const { load } = read
  const checks = useRef(0)
  useEffect(() => {
    if (data?.opened) checks.current = 0
    if (!visible || !data?.accounts.some((account) => account.status.checking) || checks.current >= CHECKS) return undefined
    const timer = setTimeout(() => { checks.current += 1; load(false) }, CHECKING_MS)
    return () => clearTimeout(timer)
  }, [data, visible, load])
  return { ...read, accounts: data?.accounts ?? null }
}

/** `host` - Connect 의 그 컴퓨터 · `read` - `useOtherAccounts` 의 답 · `asked` - Chat 이 로그인을 청한 계정 `{ agentId }`(그 제공자를 열고 단추에 초점을 둔다. 같은 계정을 다시 청하면 새 객체다) */
export default function OtherComputer({ host, read, asked = null }) {
  const visible = useContext(PaneShown)
  const { askConfirm, askEl } = useAsk()
  const [picked, setPicked] = useState(null)
  const [view, setView] = useState(asked ? 'detail' : 'list')
  const [signing, setSigning] = useState(null)          // 로그인 카드가 열린 계정과 그 로그인의 번호 `{ account, attempt }` - 다른 계정의 것을 열면 앞의 것은 끝난다
  const [toast, setToast] = useState(null)
  const root = useRef(null)
  const calls = computerApi(host.deviceId)
  const { accounts, load } = read
  const trouble = useAskTrouble(host, read)
  // 카드가 열린 계정은 새로 읽은 목록에 없어도 남는다 - 방금 로그인한 것이 이미 이어진 계정이면 그 컴퓨터가 등록을 거두고, 카드가 그 까닭을 말한다
  const gone = signing && !accounts?.some((account) => account.id === signing.account.id)
  const providers = otherProviders([...(accounts || []), ...(gone ? [signing.account] : [])], host.label)
  const holds = (id) => providers.find((provider) => provider.lines.some((line) => line.id === id))?.id
  const current = providers.find((provider) => provider.id === picked)?.id ?? holds(asked?.agentId) ?? providers[0]?.id ?? null

  // 청한 계정의 제공자를 열고, 그것이 서면 그 단추로 간다 - 시작은 사람이 그 컴퓨터의 이름을 보고 누른다
  const reached = useRef(null)
  useEffect(() => {
    const goal = asked && reached.current !== asked && holds(asked.agentId)
    if (!goal) return
    if (current !== goal || view !== 'detail') { setPicked(null); setView('detail'); return }
    reached.current = asked
    const rows = [...(root.current?.querySelectorAll('[data-agent-id]') ?? [])]
    rows.find((el) => el.dataset.agentId === asked.agentId)?.querySelector('button')?.focus()
  }, [asked, accounts, current, view])  // eslint-disable-line react-hooks/exhaustive-deps

  const begin = async (provider, line) => {
    if (line.signsOut && !(await askConfirm(`${line.menu} to ${provider.name} on ${host.label}?`, { hint: 'This signs the account out there first.', confirmLabel: line.menu }))) return
    setSigning({ account: accounts.find((account) => account.id === line.id), attempt: newAttempt() })
  }

  const over = (provider, line, stage) => {
    load()
    if (stage !== 'signed_in') return
    confirmAgentLogin(line.id, host.environmentId)
    setToast(`Signed in to ${provider.name} on ${host.label}`)
  }

  const row = (provider, line) => {
    const open = signing?.account.id === line.id
    const name = agentOuterName(line.title, line.id)     // 단추가 읽는 이름 - 이름표에 적은 메일은 걷는다. 줄의 글은 가린 글이다(`title`)
    return (
      <ProviderRow key={line.id} testId={`other-account-${line.id}`} agentId={line.id} name={name} title={line.title} meta={line.meta}
        action={line.button && (
          <button type="button" className="btn-secondary btn-sm" disabled={open} onClick={() => begin(provider, line)}
            aria-label={`Sign in to ${name} on ${host.label}`} data-testid={`other-account-${line.id}-sign-in`}>{line.button}</button>
        )}
        menu={line.menu && [{ id: 'signin', label: line.menu, disabled: open, onSelect: () => begin(provider, line) }]}>
        {open && (
          <AwaySignInCard key={signing.attempt} attempt={signing.attempt} calls={calls} computer={host.label} agentId={line.id} harness={provider.harness} name={provider.name}
            onOver={(stage) => over(provider, line, stage)} onRetry={() => setSigning({ ...signing, attempt: newAttempt() })} onDone={() => setSigning(null)} />
        )}
      </ProviderRow>
    )
  }
  const entries = providers.map((provider) => ({
    id: provider.id, group: 'subs', listed: true, name: provider.name, brief: provider.brief, off: provider.off,
    logo: (size) => <ConnectLogo harness={provider.harness} size={size} />,
    pane: (back) => (
      <DetailFrame testId="other-provider" titleAs="h2" title={provider.name} outerTitle={provider.name} face={<ConnectLogo harness={provider.harness} size={PROVIDER_FACE} />} {...back}
        status={<StateWord data-testid="other-provider-computer">On {host.label}</StateWord>}>
        <div className="settings-group"><BoardRow title="Accounts" data-lines>{provider.lines.map((line) => row(provider, line))}</BoardRow></div>
      </DetailFrame>
    ),
  }))

  const again = trouble && { ...trouble.action, testId: 'other-computer-again' }
  if (trouble && !accounts) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center p-8" data-testid="other-computer" data-computer={host.id}>
        <Notice tone="err" surface="plain" title={trouble.line} action={again} testId="other-computer-error" />
      </div>
    )
  }
  return (
    <div ref={root} className="flex min-h-0 flex-1 flex-col" data-testid="other-computer" data-computer={host.id}>
      {trouble && <Banner tone="warn" testId="other-computer-stale" action={again}>{trouble.line}</Banner>}
      <ProviderPanes adds={false} entries={entries} ready={accounts !== null} current={current} keep={signing ? [holds(signing.account.id)] : []} view={view}
        onPick={(id) => { setPicked(id); setView('detail') }} onBack={() => setView('list')} />
      {accounts?.length === 0 && <p className="p-8 text-center text-sm text-dim" data-testid="other-computer-empty">No providers on {host.label} yet</p>}
      {askEl}
      <Toast message={visible ? toast : null} onClose={() => setToast(null)} />
    </div>
  )
}
