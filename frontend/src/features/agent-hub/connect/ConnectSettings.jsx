// 연결 - 구독 · API 키 · 개인 에이전트 · 원격 MCP 를 줄마다 얼굴 · 이름 · 한 줄 설명 · 동작으로 잇는다. 판정은 connectModel.js 가 하고 여기는 읽고 잇기만 한다.
// D670 - 옛 Settings › Connections 의 네 묶음은 자리가 갈렸다(`parts`): 구독 · 개인 에이전트는 Agent Hub 의 Providers 화면(AgentHubSetup.jsx), API 키는 Providers
// 와 Settings › API keys 둘(한 부품 두 자리), 원격 MCP 는 Settings › Agent access 다. 부르는 쪽이 고른 묶음만 그리고 그 묶음의 읽기만 보낸다.
// D699 1 - 로그인 · 설치는 창을 띄우지 않고 그 줄 안에서 한다(SignInCard · InstallCard - `.inline-panel`). 깔렸지만 아직 들이지 않은 CLI 는 `Sign in` 한 번이 들이기
// (`PUT /api/agent-catalog/{id}/enabled`)와 로그인이다. API 키는 줄 안의 칸(ApiKeyConnect)이고, 개인 에이전트만 옛 창(BotConnect - 열쇠 · OAuth 길이 길다)이다.
// 줄의 ⋯ 와 오른쪽 누름은 같은 메뉴다(ListRow 와 같은 useContextMenu).
// D705 - Agent Hub 의 Agents 묶음은 Del 과 특화 에이전트만 싣는다. 기본 공급자의 관리는 여기다: 구독 줄의 ⋯ 에 `Chat settings…`(엔진 instance 가 있으면 늘 -
// 엔진의 설정 창 EngineSetupDialog)와 `Open agent page`(그 에이전트의 상세), 그리고 구독 줄이 대표하지 않는 기반 에이전트 · 엔진 전용 에이전트의 `Other providers` 묶음.
// 켜기 스위치 판 - 상태 칩(Connected · Unknown · Not installed · Not checked yet)을 걷었다. 들인 공급자는 줄 오른쪽의 스위치가 켜짐을 말하고(끄면 옛 Remove from Nabla,
// 켜면 옛 Reconnect - CLI 의 로그인은 그대로다), 할 일이 남은 줄만 단추 하나(Install · Sign in · Import)가 그 일을 말한다.
// 로그인이 확인되면 그 등록이 꺼져 있었더라도 켠다 - 로그인한 공급자가 꺼진 채 남지 않는다. 공식 로그아웃 명령이 있는 등록(Claude Code · Codex)은 ⋯ 의 `Sign out` 이 그 명령을 돌린다.
// D884 - 두 칸 화면에서 로그인하는 공급자의 계정은 한 목록이다(`accountsEntry`). CLI 의 기본 폴더를 쓰는 첫 계정도, 제 폴더를 가진 계정(D173)도, WSL 의 등록도 같은 줄 하나(`accountLine`)라 로그인 ·
// 다시 로그인 · 이름 바꾸기 · 켜기 · 떼기가 같고, 더하는 자리는 목록 끝의 `Add account` 하나다. 상세의 머리에는 공급자의 일(설치 · 갈아타기)만 남는다. 키로 도는 줄(DeepSeek)과 Hermes 는 계정의
// 목록이 없어 머리가 그 일을 하고, 첫 실행 창과 하나만 잇는 창은 공급자마다 줄 하나다.
// D760 → D769 - Providers 는 두 칸이다(ProviderPanes.jsx). 여기서는 구독 · 키 · 개인 에이전트 · 다른 공급자를 저마다 항목(`entry`) 하나로 짓고, 이어진 것은 왼쪽 목록에, 나머지는
// `Add provider` 의 타일에 세운다. 상세의 판(`board`)은 계정 · 사용량 · 그 공급자로 도는 에이전트다. 첫 실행 창(`detectedOnly`)과 Settings › API keys(`['keys']`)는 같은 항목을 줄(ProviderRow)로 그린다.
// Hermes 는 구독이자 개인 에이전트라 한 항목이고, API 에이전트는 제 키의 항목 안에 선다. 클라우드 봇의 상세는 이 PC 가 봇에게 열려 있는지(ThisComputer.jsx)를 먼저 말한다.
// D862 - Cursor 는 Grok Build 가 됐다: 옛 CLI 나 그 등록이 있는 PC 에만 Cursor 줄이 남고 상세 맨 위의 한 줄(`switchRow`)이 갈아타기 · 옮기기를 연다. 구독 표에 없는 코딩 에이전트도
// 빠짐없이 작은 타일로 서고(`moreEntry`), 타일은 어디서 도는지를 말한다.
// D880 - DeepSeek 은 로그인 대신 API 키로 도는 하네스다: 한 줄 안에서 설치 · 키 · 켜기가 차례로 이어지고(`keyStep`), 두 칸 화면에서는 그 키의 줄이 따로 서지 않는다(`coveredBy`).
//
// 읽기는 GET /api/agent-catalog(`logins` 포함) · 로스터 · 에이전트 상태 · GET /api/settings/api-keys · GET /api/connections(`remote_mcp` 포함) · 연결마다의 열쇠
// 상태 · 이 PC 를 쓴 원격 봇(GET /api/connect/pc-home/callers)이다. 계정의 켜기 · 들이기 · 이름은 계정 라우트 셋(`PUT …/accounts/{id}/enabled` · `POST …/{id}/accounts` · `PUT …/accounts/{id}/name`)이고, 로그아웃은
// `POST /api/registry/roster/{id}/logout` 이다. 이름과 로그아웃은 브라우저 세션만 받는다. 폴더 바꾸기(D483 - 브라우저 세션만)는 여기서 부르지 않는다(Advanced 의 계정 줄이 한다).
// Remote MCP 는 원격 게이트웨이의 OAuth 가 이 Nabla 에 켜져 있을 때만 서고, 있던 비상 라우트 둘(`POST /api/mcp-oauth/revoke-all` · `/disable`)을 부른다.
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../../api.js'
import { errorText } from '../../../lib/errorText.js'
import { displayName, relTime } from '../../../lib/format.js'
import { accountBlockProblem, agentOuterName, cardUsage, isSpecialized } from '../../../lib/agentCard.js'
import { accountsOf, billingUrl } from '../../../lib/usageBar.js'
import { cardName } from '../../../lib/agentRuns.js'
import { chatChangeFailedLine } from '../../../lib/agentsCopy.js'
import { openProviders } from '../../../lib/projectNav.js'
import { isReviewDisabled } from '../../../lib/models.js'
import { hasEmail } from '../../../lib/privateText.js'
import { askAnswer, keepAnswer } from '../../../lib/lastAnswers.js'
import { announceApiKeysChanged, refreshRegistry, useLiveRegistry, useLiveUsage } from '../../../lib/liveData.js'
import { mergeAgentLoginStatuses, statusRead, statusRequestMark, useAgentStatuses } from '../../../lib/useAgentStatus.js'
import { ACCOUNT_CLEANUP_WARNING, confirmsSignIn, duplicateSignInNotice } from '../../../lib/signInCard.js'
import { useLastAnswer } from '../../../lib/useLastAnswer.js'
import { useLoginWatch } from '../../../lib/useLoginPane.js'
import { PaneShown, Shown } from '../../../lib/paneShown.js'
import { useRouteOpen } from '../../../lib/useRouteOpen.js'
import { useDirtyGuard } from '../../../lib/useDirtyGuard.js'
import { useAsk } from '../../../components/AskBox.jsx'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import AgentAvatar from '../../../components/AgentAvatar.jsx'
import { BillingRow } from '../../../components/BillingAsk.jsx'
import InfoTip from '../../../components/InfoTip.jsx'
import { PrivateInline } from '../../../components/PrivateText.jsx'
import { UsageBar } from '../../../components/UsageParts.jsx'
import { IconChevronRight, IconKey, IconServer } from '../../../components/icons.jsx'
import McpQuickConnectApps from '../../../components/mcp/McpQuickConnectApps.jsx'
import MoreButton from '../../../components/layout/MoreButton.jsx'
import { Button, ErrorState, Notice } from '../../../components/ui/index.js'
import Toast from '../../../components/Toast.jsx'
import AccountDependencyDialog from '../../accounts/AccountDependencyDialog.jsx'
import { orphanNoticeTitle } from '../../accounts/accountDependencyModel.js'
import { useAccountOrphans } from '../../accounts/useAccountOrphans.js'
import AddAccountForm from '../../accounts/AddAccountForm.jsx'
import { openExternalBilling } from '../../accounts/AccountFixButtons.jsx'
import { LimitLines } from '../../usage/UsageLimits.jsx'
import { ConnectLogo, ConnectModal, CopyField, ProviderRow } from './ConnectParts.jsx'
import { useAccessStatus } from '../../../lib/access/accessStatus.js'
import { resolver } from '../../../lib/agentLogos.js'
import { localDecisions } from '../../../lib/decisionApis.js'
import DecisionLimit from './DecisionLimit.jsx'
import ApiKeyConnect from './ApiKeyConnect.jsx'
import ApiKeyNextStep from './ApiKeyNextStep.jsx'
import { classifyCheckResult, supportsAgentNextStep } from './keyNextStepModel.js'
import BotConnect, { BotLogo, BotOAuth } from './BotConnect.jsx'
import ProviderPanes, { ADD, ADVANCED, TileGroup } from './ProviderPanes.jsx'
import ThisComputer from './ThisComputer.jsx'
import HermesConnectCard from './HermesConnectCard.jsx'
import { HERMES_ANSWER, keepHermesAnswer, withChatReady } from './hermesAnswer.js'
import { hermesInstallEvidence } from './hermesConnectModel.js'
import SignInCard from './SignInCard.jsx'
import InstallCard from './InstallCard.jsx'
import { useCatalog } from './useCatalog.js'
import LocalModelsConnect, { LocalModelsFirstRun } from './LocalModelsConnect.jsx'
import { stepName } from './connectCard.js'
import { canBeAgent, isModelOf, localAgents, serverNames } from './localModels.js'
import { useLocalModels } from './useLocalModels.js'
import EngineSetupDialog from '../EngineSetupDialog.jsx'
import { AddItem, BoardRow, EquipmentGroup, EquipmentTile, TILE } from '../Equipment.jsx'
import { chatEngineOf, chatSetupProblem, engineLogoRef, engineOnlyAgents, engineSettling, enginesOf, startProblem, teamsOnlyLine, switchState } from '../chatEngines.js'
import { isConfigured } from '../../engine-chat/engineChat.js'
import { refreshChatEngines, setChatEngines, useChatEngines, useEngineSettling, useEngineStatus } from '../../engine-chat/engineStatus.js'
import { PersonalFace } from '../PersonalLogo.jsx'
import { latestContact } from '../../../lib/personalAgent.js'
import { contactWord, matchingCallerContact, pcHomeCallerEntries, personalAccountSubtitle } from '../personalServices.js'
import {
  ACCOUNT_HARNESSES, SUBSCRIPTIONS, accountCommand, accountState, accountTitle, addedAccount, apiKeyRows, botCanCall, botLinked, botPill, botRows, botWord, keySourceText, keyWord, listsAccounts, moreAgentRows, otherProviderFacts, otherProviderRows,
  otherProviderView, otherProviderWord, providerRowState, catalogScopeChecked, remoteAddress, rosterWithAdded, subscriptionFacts, subscriptionRows, subscriptionWord, switchLine, usageLines, worksInChat, worksInText,
} from './connectModel.js'

// 검토 전이라 꺼진 실행 선언(Agents 묶음의 `Review` 꼬리와 같은 뜻) - 기본 공급자는 그 묶음에 서지 않으므로 이 줄의 단추가 상세의 Review and enable 로 간다(D705)
const REVIEW_TITLE = 'Turned off until you review what it runs'
// 개인 에이전트 줄의 둘째 글 — Nabla 는 봇이 열쇠를 썼는지 볼 수 없어 연결된 줄은 열쇠를 만든 때를 보인다
function botDetail(row) {
  if (row.state === 'connected' && row.key) {
    return `Key ${row.key.rotated_at ? 'replaced' : 'created'} ${relTime(row.key.rotated_at || row.key.issued_at)}`
  }
  if (row.auth === 'oauth' && row.oauthReady) return 'Sign-in is set up on this computer'
  return null
}
// 스위치의 접근 이름 - 누르면 일어날 일이다(MCP & plugins 의 줄 스위치와 같은 말)
const switchLabel = (name, on) => `${on ? 'Turn off' : 'Turn on'} ${name}`

// 묶음 제목은 Settings 의 다른 묶음 제목과 같은 15px 다(D662 3, 플랫폼 N7). 제목이 없는 묶음은 그 절의 머리가 이름이다(Settings › API keys)
function Group({ title, testId, error, onRetry, children }) {
  return (
    <div className="space-y-1.5" data-testid={testId}>
      {title && <h3 className="text-base font-medium text-ink">{title}</h3>}
      {error && (
        <div role="alert" className="text-xs text-err">
          {error}{onRetry && <button type="button" className="btn-secondary btn-sm ml-2" onClick={onRetry}>Retry</button>}
        </div>
      )}
      <div className="settings-group">{children}</div>
    </div>
  )
}

// 원격 MCP 의 OAuth 비상 단추 둘 — 단추마다 무엇이 무효가 되는지 말하는 확인 창을 지난다. 일괄 철회는 grant(access · refresh) · 코드 · 대기 동의를 무효로 하고 OAuth 는 켜 둔다.
// 끄기는 OAuth 상태를 비워 등록까지 지운다 — 다시 켜는 길은 게이트웨이를 OAuth 옵션 둘(`--oauth-issuer` · `--oauth-user`)과 다시 띄우는 것뿐이다(docs/guide/remote-mcp.md).
// 연결 열쇠는 따로 잰다(`connection_keys.verify`) — 두 단추 모두 열쇠로 붙는 봇에는 닿지 않는다.
const OAUTH_ACTIONS = {
  revoke: {
    button: 'Revoke all OAuth grants', title: 'Revoke all OAuth grants?', go: 'Revoke all grants', doing: 'revoke the OAuth grants',
    lines: [
      'Every bot and app signed in with OAuth loses access right away.',
      'Their access and refresh tokens and any sign-in still waiting for consent stop working.',
      'OAuth stays on, so each person can sign in again from their bot.',
    ],
    done: 'All OAuth grants are revoked. Each person signs in again from their bot.',
  },
  disable: {
    button: 'Turn off OAuth', title: 'Turn off OAuth?', go: 'Turn off OAuth', doing: 'turn off OAuth',
    lines: [
      'Every OAuth grant stops working and every registered client is removed.',
      'Bots and apps that sign in with OAuth, like dots, can no longer reach Nabla.',
      'To turn it on again, restart the gateway with its two OAuth options.',
    ],
    done: 'OAuth is off. Restart the gateway with its two OAuth options to turn it on again.',
  },
}

// 절은 OAuth 가 켜졌을 때(`remote_mcp.source === 'oauth'`)만 서고, 끈 뒤에는 다시 켜는 길 한 줄만 남긴다. 두 라우트는 이 PC 주인의 브라우저 세션만 받는다(`require_session`,
// 능력 표 `host`) — 계정 세션에는 거름(`useRouteOpen`)이 그 길을 닫아 단추를 그리지 않는다. 그 밖의 거절(토큰 · tailnet)은 서버의 403 을 확인 창에 그대로 보인다.
function RemoteOAuth({ remote, onChanged }) {
  const revokeOpen = useRouteOpen('POST', '/api/mcp-oauth/revoke-all')
  const disableOpen = useRouteOpen('POST', '/api/mcp-oauth/disable')
  const [confirm, setConfirm] = useState(null)        // 'revoke' | 'disable'
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [done, setDone] = useState(null)              // 끝난 동작 — 끈 뒤에는 목록을 다시 읽어도 이 줄로 절이 남는다
  const on = remote?.configured === true && remote?.source === 'oauth'
  const { url } = remoteAddress(remote)
  const action = confirm ? OAUTH_ACTIONS[confirm] : null

  const ask = (kind) => { setErr(null); setConfirm(kind) }
  const close = () => { if (!busy) { setConfirm(null); setErr(null) } }
  const go = async () => {
    const kind = confirm
    setBusy(true)
    setErr(null)
    try {
      await (kind === 'revoke' ? api.revokeAllMcpOAuth() : api.disableMcpOAuth())
      setDone(kind)
      setConfirm(null)
      await onChanged?.()
    } catch (e) {
      setErr(errorText(e, { doing: OAUTH_ACTIONS[kind].doing }).line)
    } finally {
      setBusy(false)
    }
  }

  if (!(revokeOpen || disableOpen) || !(on || done)) return null
  return (
    <>
      <Group title="Remote MCP" testId="connect-remote-oauth">
        <div className="settings-row flex-wrap">
          <div className="settings-row-text">
            <div className="settings-row-title">
              OAuth sign-in{on && <>{' '}<InfoTip label="OAuth sign-in" text="For when a sign-in may have leaked. Bots that use a key keep working." /></>}
            </div>
            <div className="settings-row-desc break-all" data-testid="remote-oauth-state">
              {on ? (url ? `On for ${url}` : 'On for the remote gateway') : 'Off'}
            </div>
            {done && <p className="settings-row-desc" role="status" data-testid="remote-oauth-done">{OAUTH_ACTIONS[done].done}</p>}
          </div>
          {on && (
            <div className="flex flex-wrap gap-1">
              {revokeOpen && (
                <button type="button" className="btn-secondary btn-sm" onClick={() => ask('revoke')}
                  data-testid="remote-oauth-revoke">{OAUTH_ACTIONS.revoke.button}</button>
              )}
              {disableOpen && (
                <button type="button" className="btn-secondary btn-sm" onClick={() => ask('disable')}
                  data-testid="remote-oauth-disable">{OAUTH_ACTIONS.disable.button}</button>
              )}
            </div>
          )}
        </div>
      </Group>
      {action && (
        <ConnectModal testId="remote-oauth-confirm" title={action.title} onClose={close}
          footer={(
            <>
              <div className="flex-1" />
              <button type="button" className="btn-secondary" disabled={busy} onClick={close}>Cancel</button>
              <button type="button" className="btn-danger btn-lg" disabled={busy} aria-busy={busy || undefined} onClick={go}
                data-testid="remote-oauth-go">{action.go}</button>
            </>
          )}>
          <ul className="list-disc pl-5 space-y-1 text-sm text-ink">
            {action.lines.map((line) => <li key={line}>{line}</li>)}
          </ul>
          {err && <div role="alert" className="text-sm text-err" data-testid="remote-oauth-error">{err}</div>}
        </ConnectModal>
      )}
    </>
  )
}


function Section({ title, testId, error, onRetry, children }) {
  return (
    <section data-testid={testId} aria-label={title || undefined}>
      {title && <h3 className="section-title">{title}</h3>}
      {error && (
        <div role="alert" className="mb-2 text-xs text-err">
          {error}{onRetry && <button type="button" className="btn-secondary btn-sm ml-2" onClick={onRetry}>Retry</button>}
        </div>
      )}
      <div className="settings-group">{children}</div>
    </section>
  )
}

const NO_STATES = {}
const LOCAL_ENGINE = 'localModel'        // Chat 의 Local Models 엔진(instance id)

// Nabla 에 이미 들인 구독인가 - 기본 등록이거나 그 CLI 의 계정이 있다. 설치 표가 아니라 로스터가 안다
const isAdded = (row) => Boolean(row.agentId || row.hasAccounts)
// 줄 꼴의 항목 - 첫 실행 창과 Settings › API keys 가 쓴다(두 칸 화면은 ProviderPanes 의 상세다)
const entryRows = (entry) => [(
  <ProviderRow key={entry.id} testId={entry.testId} agentId={entry.agentId} name={entry.name} meta={entry.meta} metaPrefix={entry.metaPrefix} logo={entry.logo(28)} flip={entry.flip} action={entry.action}
    menu={entry.menu}>{entry.body}</ProviderRow>
), ...(entry.after || [])]
// 첫 실행의 줄에는 ⋯ 가 없다 - 계정 바꾸기 · 폴더 고르기는 Agent Hub 의 일이다
const firstRunRows = (entry) => entryRows({ ...entry, menu: null })
const ALL_PARTS = ['subscriptions', 'local', 'others', 'keys', 'bots', 'remote']

// 전용 키는 Decision의 회사, 벤치마크는 서버의 칸 이름으로 로고를 찾는다.
function ApiKeyLogo({ row, size }) {
  const id = row.decision?.provider || row.provider || row.env
  return <ConnectLogo provider={resolver.providerKey(id) === resolver.fallback ? null : id} icon={IconKey} size={size} />
}

/**
 * `parts` - 그릴 묶음 · `onImportHermes()` - Hermes 가져오기(Agent Hub) ·
 * `onOpenAgent(id)` · `onOpenEngine(instanceId)` · `onOpenPersonal(key)` - 그 에이전트 · 엔진 전용 에이전트 · 이 PC 를 쓰는 원격 봇의 상세를 Agent Hub 캔버스에 연다
 * (없으면 그 동작이 서지 않는다) · `onMakeAgent(모델)` - 이 PC 의 그 모델을 고른 New agent 창을 연다 · `onOpenLabs(자리)` - Labs 화면(없는 판이면 null) · `initialPane` - 처음 고를 줄의 id(`local`) · `onSummary({settled, checking, found, ready})` - 첫 실행 창이 읽는 찾기의 결과 ·
 * `advanced` - 두 칸 화면의 Advanced 에 설 내용 ·
 * `only` - 공급자 하나를 잇는 창(ConnectProviderWindow.jsx, D880) `{id: 하네스, step, command}`: 그 줄 하나만 세우고, 사람이 Chat 의 카드에서 이미 누른 걸음(`step` - 설치는 카드가 보인 `command` 그대로일 때)을
 * 곧바로 시작한다. `onReady(참 | 거짓)` - 이 창에서 할 일이 남지 않았는가(이어졌는지는 부르는 쪽이 서버에 묻는다) · `onInstalling(참 | 거짓)` - 지금 닫으면 도는 설치가 끊기는가
 */
export default function ConnectSettings({ onKeysChanged, parts = ALL_PARTS, providerKeysOnly = false, title = 'Connections', description = 'Sign in to your plans, add API keys and link your personal agents.',
  testId = 'settings-connect', onImportHermes = null, onCatalogChanged = null, onOpenAgent = null, onOpenEngine = null, onOpenPersonal = null, providerLogin = null,
  onMakeAgent = null, onOpenLabs = null, initialPane = null, catalogRead = null, onStatusPresent = null, onAccountStatuses = null, detectedOnly = false, onSummary = null, advanced = null, only = null, onReady = null, onInstalling = null }) {
  const has = (part) => parts.includes(part)
  const visible = useContext(PaneShown)
  // 두 칸 화면(D760) - 구독을 다 싣는 자리는 Providers 하나다. `pane.id` 가 null 이면 목록의 첫 줄이고, `view` 는 좁은 창에서 보일 칸이다
  const panes = has('subscriptions') && !detectedOnly && !only
  const oneList = (row) => panes && listsAccounts(row)     // 계정이 한 목록으로 서는 공급자(D884)
  const [pane, setPane] = useState({ id: initialPane, view: initialPane && 'detail' })
  const show = (id) => setPane({ id, view: 'detail' })
  useEffect(() => { if (initialPane) show(initialPane) }, [initialPane])      // 이미 열린 화면에 다른 화면이 고를 줄을 보냈다
  const ownCatalog = useCatalog(!catalogRead && has('subscriptions'), visible)
  const { catalog, kept, phase, error: catalogError, load: loadCatalog, beginWrite, lastRefresh, refreshStarted } = catalogRead || ownCatalog
  // 카드가 방금 읽은 표로 열린 창(`only`)은 그 표를 믿는다 - 다시 훑는 동안 누른 걸음이 기다리지 않는다
  const keptCatalog = kept && !only
  const catalogPhase = kept && only ? 'ready' : phase
  const catalogErr = catalogError ? errorText(catalogError, { doing: 'check the installed tools' }) : null
  const local = useLocalModels(has('local'))
  const [depDialog, setDepDialog] = useState(null)
  const orphans = useAccountOrphans(panes)
  // 다시 연 화면은 마지막 답으로 곧바로 서고 새 답이 오면 갈아 끼운다(useLastAnswer.js) - 열쇠 값은 어느 답에도 없다
  const { value: keys, show: showKeys, drop: dropKeys } = useLastAnswer('api-keys')              // {keys, secure_storage}
  const [keysErr, setKeysErr] = useState(null)
  const { value: links, show: showLinks, drop: dropLinks } = useLastAnswer('connections')        // {body: {connections, remote_mcp}, keyStates, callers}
  const conns = links?.body ?? null
  const keyStates = links?.keyStates ?? NO_STATES     // 연결 id → 열쇠 상태 {issued_at, rotated_at} | null
  const [connsErr, setConnsErr] = useState(null)
  const { value: hermesStatus, kept: hermesKept, show: showHermes, drop: dropHermes } = useLastAnswer(HERMES_ANSWER)   // GET /api/hermes/connect/status
  const [hermesStatusPhase, setHermesStatusPhase] = useState('checking') // 'checking' | 'ready' | 'unknown'
  const hermesSeq = useRef(0)
  const [bot, setBot] = useState(null)                // 연 개인 에이전트 줄 id(BotConnect 창)
  // 줄 · 상세 안의 칸 - 하나만 연다: `{kind: 'signin' | 'install' | 'switch' | 'command' | 'key' | 'account', id, mode?, agentId?, name?}`. `agentId` 는 로그인할 계정이다(없으면 대표 등록).
  // 같은 줄의 다른 칸을 열면 앞 칸(도는 로그인 · 설치)은 끝난다
  const [panel, setPanel] = useState(null)
  const [moreAgentsOpen, setMoreAgentsOpen] = useState(false)
  const [offering, setOffering] = useState(false)     // 첫 실행이 Chat 에서 되는 것을 하나도 못 찾아 설치 줄을 펴 두었다 - 하나를 깐 뒤에도 그 줄들은 제자리에 있다
  const [adding, setAdding] = useState(null)          // 들이는 중인 구독 줄 id - 들인 뒤 그 등록이 목록에 서면 로그인 칸을 연다
  const addedAt = useRef(null)                        // 그 등록의 자리 - WSL 배포판, 이 PC 면 null
  const [addingAccount, setAddingAccount] = useState(null)   // 한 번 누름으로 계정을 더하는 중인 구독 줄 id
  const addingRef = useRef(false)                     // 같은 일 - 다시 그리기 전의 두 번째 누름(미저장 확인을 기다리는 사이도)을 막는다
  const [added, setAdded] = useState([])              // 들였지만 로스터에 아직 없는 계정 `{ id, name, label, harness }`(`rosterWithAdded`)
  const [switching, setSwitching] = useState(() => new Set())   // 켜고 끄는 중인 스위치(구독 줄 id · `account:<id>`) - 끝날 때까지 그 스위치만 기다린다
  const [rowErr, setRowErr] = useState(null)          // {id, text}
  const [toast, setToast] = useState(null)
  const [chatSettings, setChatSettings] = useState(null)   // Chat settings… 창 - `{agentId | instanceId, title}`. 엔진 칸은 그릴 때마다 지금 목록에서 읽는다
  const { roster, models, error: rosterErr } = useLiveRegistry()
  const reviewModels = useMemo(() => new Set((models || []).filter(isReviewDisabled).map((m) => m.id)), [models])
  const needsReview = (agentId) => Boolean(agentId && reviewModels.has((roster || []).find((a) => a.id === agentId)?.engine?.model_id))
  // 엔진의 목록(D672) - 구독 줄의 Chat settings… 와 Other providers 의 엔진 전용 줄이 읽는다. 엔진이 구성된 판에서만 읽는다
  const wantsEngines = has('subscriptions') || has('others')
  const engineOn = isConfigured(useEngineStatus(wantsEngines).status)
  const chatEngines = useChatEngines(wantsEngines && engineOn)
  const enginesData = engineOn && chatEngines.phase !== 'failed' ? chatEngines.data : null
  const chatOf = (agentId) => (agentId && enginesData ? chatEngineOf(enginesData, agentId) : null)
  const chatChecking = useEngineSettling(enginesOf(enginesData).engines)
  // 구독 한도 - 서버가 이미 읽어 둔 캐시만 받는다(두 칸 화면의 Usage · 줄 꼴의 막힘 표시가 같이 읽는다)
  const usage = useLiveUsage({ full: false, enabled: has('subscriptions') })
  const usageOf = (agentId) => (agentId ? (usage.data?.agents || []).find((entry) => entry.id === agentId) || null : null)
  const usageAccountById = useMemo(() => new Map(accountsOf(usage.data).map((acct) => [acct.id, acct])), [usage.data])
  const usageAccountOf = (agentId) => {
    const aid = usageOf(agentId)?.account_id
    return aid ? usageAccountById.get(aid) || null : null
  }
  const localLogin = useLoginWatch({ onConfirmed: () => { if (engineOn) refreshChatEngines() } })
  const loginUi = providerLogin || localLogin
  const notices = useMemo(() => loginUi.receipts.filter((r) => r.context?.surface === 'connect').map((r) => {
    const notice = duplicateSignInNotice(r.outcome)
    return { id: r.context.providerId, agentId: r.agentId, ...notice,
      toast: { tone: 'warn', text: [notice.title, notice.detail].filter(Boolean).join(' ') } }
  }), [loginUi.receipts])
  const dupNotices = notices.filter((n) => n.id)
  const duplicateToasts = notices.filter((n) => !n.id)
  const seenReceipts = useRef(new WeakSet())
  const { askConfirm, askText, askEl } = useAsk()
  // 열린 칸(키 칸 · 계정 폼)에 보내지 않은 글이 있다 - 다른 칸으로 옮기기 전에 묻는다(D492)
  const panelDirty = useRef(false)
  const notePanelDirty = useCallback((dirty) => { panelDirty.current = dirty }, [])
  // 계정 폼의 초안은 이 화면 밖으로 가는 길(Open agent page · 다른 줄 · 탭 · 앱 닫기)도 묻는다 - Agent Hub 캔버스의 떠남 확인과 앱의 등록부(D492)에 오른다
  const [accountDraft, setAccountDraft] = useState(false)
  const noteAccountDirty = useCallback((dirty) => { panelDirty.current = dirty; setAccountDraft(dirty) }, [])
  useDirtyGuard({ label: 'Agent Hub · Add account', dirty: accountDraft,
    discard: () => { panelDirty.current = false; setAccountDraft(false); setPanel((cur) => (cur?.kind === 'account' ? null : cur)) } })
  const samePanel = (a, b) => Boolean(a && b && a.kind === b.kind && a.id === b.id && a.mode === b.mode && a.agentId === b.agentId && a.token === b.token)
  // 계정 폼 칸 - 열 때마다 새 번호(`token`)이고 폼은 그 번호로 새로 선다. 이미 열린 그 줄의 폼이면 그 칸 그대로다(쓰던 초안을 새 폼으로 갈지 않는다)
  const formSeq = useRef(0)
  const accountPanel = (row) => (panel?.kind === 'account' && panel.id === row.id ? panel : { kind: 'account', id: row.id, token: ++formSeq.current })
  const openPanel = async (next) => {
    if (panel && !samePanel(panel, next)) {
      if (panelDirty.current && !(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true }))) return false
      panelDirty.current = false
      if (panel.kind === 'signin' && loginUi.watchIds.includes(panel.agentId)) {
        loginUi.settle(panel.agentId)
        loginUi.refresh(panel.agentId, { fresh: true })
      }
    }
    if (next?.kind === 'install') {
      // 설치를 시작한 배포판과 명령은 설치 표가 새로 와도 그대로 둔다.
      const row = subs.find((entry) => entry.id === next.id) || more.find((entry) => entry.id === next.id)
      const typed = row?.typed || (row?.install?.wsl ? { command: row.install.command, installerId: row.harness, distro: row.distros[0] || null } : null)
      next = { ...next, typed, website: row?.website }
    }
    setPanel(next)
    if (panes && next) show(ownerOf(next))             // 연 칸이 선 상세를 보인다 - 목록의 오른쪽 누름 메뉴로 열었을 때도
    return true
  }

  const loadKeys = async () => {
    setKeysErr(null)
    const asked = askAnswer()
    try {
      const body = await api.apiKeys()
      keepAnswer('api-keys', body, asked)
      showKeys(body)
    } catch (e) {
      keepAnswer('api-keys', null, asked)
      dropKeys()
      setKeysErr(errorText(e, { doing: 'read the API keys' }).line)
    }
  }
  const loadConns = async () => {
    setConnsErr(null)
    const asked = askAnswer()
    try {
      const [body, home] = await Promise.all([api.connections(), panes ? api.connect.pcHomeCallers().catch(() => null) : null])
      const callers = Array.isArray(home?.callers) ? home.callers : []
      const live = (body?.connections || []).filter((c) => c?.kind === 'personal' && !c?.revoked_at)
      const pairs = await Promise.all(live.map((c) => api.connectionKey(c.id).then((r) => [c.id, r?.key || null]).catch(() => [c.id, undefined])))
      const answer = { body, keyStates: Object.fromEntries(pairs), callers }
      keepAnswer('connections', answer, asked)
      showLinks(answer)
    } catch (e) {
      keepAnswer('connections', null, asked)
      dropLinks()
      setConnsErr(errorText(e, { doing: 'read the bot connections' }).line)
    }
  }
  const showHermesStatus = (next) => {
    showHermes((prev) => withChatReady(prev, next))
    setHermesStatusPhase('ready')
  }
  // 연결 카드가 받은 답 - 다음에 열 화면의 몫은 카드가 제 손으로 둔다
  const applyHermesStatus = (next) => {
    hermesSeq.current += 1
    showHermesStatus(next)
  }
  // `cachedOnly` - 이 화면은 Chat 의 목록(`chat_ready`)을 보이지 않는다. 그 값까지 물으면 서버가 엔진 목록을 한 벌 더 짓느라 다른 줄의 답도 늦어진다
  const loadHermesStatus = async () => {
    const mark = ++hermesSeq.current
    const asked = askAnswer()
    setHermesStatusPhase('checking')
    try {
      const next = await api.hermesConnectStatus({ cachedOnly: true })
      keepHermesAnswer(next, asked)
      if (mark !== hermesSeq.current) return false
      showHermesStatus(next)
      return true
    } catch {
      keepHermesAnswer(null, asked)
      if (mark !== hermesSeq.current) return false
      // 일시적 조회 실패는 이 화면이 확인한 양성 설치/연결 상태를 지우지 않고 unknown 단계만 기록한다(#911 정렬).
      dropHermes()
      setHermesStatusPhase('unknown')
      return false
    }
  }
  useEffect(() => {
    if (has('keys') || has('subscriptions')) loadKeys()           // 키로 도는 줄(DeepSeek)은 첫 설정에서도 키가 있는지를 본다
    if (has('bots') || has('remote')) loadConns()
    if (has('subscriptions') || has('bots')) loadHermesStatus()
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps

  const rosterShown = useMemo(() => rosterWithAdded(roster, added), [roster, added])
  // 로스터가 그 계정을 실으면 자리 문서를 걷는다 - 나중에 지운 계정이 자리 문서로 되살아나지 않게
  useEffect(() => {
    if (roster && added.some((m) => roster.some((a) => a?.id === m.id))) setAdded((cur) => cur.filter((m) => !roster.some((a) => a?.id === m.id)))
  }, [roster])  // eslint-disable-line react-hooks/exhaustive-deps
  const inScope = useCallback((harness) => !only || harness === only.id, [only?.id])  // eslint-disable-line react-hooks/exhaustive-deps
  const subs = useMemo(() => subscriptionRows(catalog, rosterShown).filter((r) => r.supported && inScope(r.harness)), [catalog, rosterShown, inScope])
  const more = useMemo(() => (has('subscriptions') && catalog !== null ? moreAgentRows(catalog, rosterShown, { off: Boolean(only) }).filter((r) => inScope(r.harness)) : []), [catalog, rosterShown, inScope])  // eslint-disable-line react-hooks/exhaustive-deps
  // 구독 줄을 읽기 전에는 구독 줄이 데려갈 수 있는 등록(계정 포함)만 늦춘다 - 대표 에이전트가 두 묶음에 한 번씩 서지 않고, 선 줄이 Coding agents 로 옮겨 가며 쥔 초점을
  // 잃지 않게. 엔진 전용 줄과 다른 기반 등록은 설치 표를 기다리지 않는다. 설치 표를 못 읽어 구독 줄이 서지 않으면 로스터의 기반 에이전트를 모두 싣는다 - 기본 공급자는
  // Agents 묶음에 서지 않으므로 그 상세로 가는 줄이 이 묶음뿐이다(D705)
  // 두 칸 화면은 표가 없어도(첫 답을 기다리거나 못 읽었다) 이미 들인 구독을 로스터와 제 상태로 세운다(D760). Hermes 는 제 상태(GET /api/hermes/connect/status)가
  // 따로 있어, 표를 못 읽은 판에는 들이지 않았어도 선다
  const showOthers = has('others')
  // 이 PC 의 모델은 어디서 왔든 Local models 한 항목이다(D768) - 그 모델로 도는 에이전트와 엔진 전용 Local Models 는 거기에 서고 다른 공급자에 되풀이하지 않는다
  const madeLocally = useMemo(() => localAgents(roster, models, local.data), [roster, models, local.data])
  const subsHere = useMemo(() => (!has('subscriptions') ? [] : catalog !== null ? subs : !panes ? []
    : subs.filter((row) => isAdded(row) || (row.harness === 'hermes' && catalogPhase === 'unknown' && hermesStatus !== null))),
  [subs, catalog, catalogPhase, panes, hermesStatus])  // eslint-disable-line react-hooks/exhaustive-deps
  const othersWait = has('subscriptions') && catalog === null && catalogPhase === 'checking'
  const others = useMemo(() => (showOthers ? otherProviderRows(roster || [], othersWait ? null : subsHere, enginesData, { oneList: panes }) : [])
    .filter((row) => (row.kind === 'engine' ? row.id !== LOCAL_ENGINE && !only : inScope(row.agent.harness_id) && !madeLocally.some((agent) => agent.id === row.id))),
    [showOthers, othersWait, roster, subsHere, enginesData, madeLocally, inScope, panes])  // eslint-disable-line react-hooks/exhaustive-deps
  const agentIds = useMemo(() => [...new Set([...subs.flatMap((r) => r.lines.map((account) => account.id)), ...others.filter((r) => r.kind === 'agent').map((r) => r.id)])], [subs, others])
  // 처음 화면을 읽을 때만 기존 로그인 상태 조회를 쓴다. 재검색에서 새로 찾은 등록은 여기에 추가하지 않는다. 마지막 설치 표로 다시 선 화면(`keptCatalog`)은 그 표의 등록을
  // 곧바로 읽고, 첫 새 표가 오면 그 표의 등록으로 한 번 갈아 끼운다 - 그사이 들어온 등록도 첫 조회를 받는다(이미 읽은 답은 다시 묻지 않는다).
  // 두 칸 화면이 첫 표를 기다리는 동안 로스터로 읽는 상태도 같다
  const provisional = keptCatalog || (panes && catalog === null && catalogPhase === 'checking')
  const entryCandidates = !refreshStarted && roster !== null && (catalogPhase !== 'checking' || provisional) ? agentIds : null
  const [entry, setEntry] = useState({ ids: entryCandidates, provisional })
  const entryIds = entry.ids
  useEffect(() => {
    if (entryIds !== null && !(entry.provisional && !provisional)) return
    if (refreshStarted) setEntry({ ids: entryIds ?? [], provisional: false })
    else if (entryCandidates) setEntry({ ids: entryCandidates, provisional })
  }, [entry, entryIds, provisional, refreshStarted, entryCandidates])
  const { statuses: entryStatuses } = useAgentStatuses(entryIds, Boolean(entryIds?.length))
  const { statuses: screenStatuses, loginResults, refresh } = useAgentStatuses(agentIds, agentIds.length > 0, 0, null,
    { refreshOnFocus: true, cachedOnly: true, retainLoginResults: true })
  const statuses = useMemo(() => {
    const auth = mergeAgentLoginStatuses(entryStatuses, loginResults, screenStatuses, loginUi.statuses)
    for (const id of entryIds ?? entryCandidates ?? []) {
      if (!Object.hasOwn(entryStatuses, id) && !statusRead(auth[id])?.fresh) delete auth[id]
    }
    return auth
  }, [entryIds, entryCandidates, entryStatuses, loginResults, screenStatuses, loginUi.statuses])
  useEffect(() => { onAccountStatuses?.(statuses) }, [onAccountStatuses, statuses])
  const hermesSubRow = has('subscriptions') ? (subs.find((r) => r.harness === 'hermes') || null) : null
  // 등록 상태는 앞선 WSL 검사의 캐시를 싣기도 한다. 방금 검사한 배포판의 설치 결과만 바꾸고 로그인 근거는 그대로 쓴다.
  const installedFor = (id, harness, distro) => {
    const found = catalog?.installed
    const available = catalog?.available
    const checked = distro && catalogPhase === 'ready' && catalog?.distros?.includes(distro)
      && Array.isArray(found) && Array.isArray(available) && catalogScopeChecked(catalog, distro)
      && (found.some((entry) => entry.id === harness) || available.some((entry) => entry.id === harness))
    return checked ? found.some((entry) => entry.id === harness && entry.distro === distro)
      : screenStatuses[id]?.installed ?? statuses[id]?.installed
  }
  const installationStatusFor = (id, harness, distro) => {
    const status = statuses[id]
    if (!status) return status
    const installed = installedFor(id, harness, distro)
    return installed === status.installed ? status : { ...status, installed }
  }
  const hermesSubStatus = installationStatusFor(hermesSubRow?.agentId, 'hermes', hermesSubRow?.agentDistro)
  // 이미 읽은 CLI 상태만 Advanced 설치 표에 보낸다.
  const statusPresent = [...new Set([
    ...(hermesStatus?.installed === true && !hermesKept ? ['hermes'] : []),
    ...subs.filter((r) => r.lines.some((account) => installedFor(account.id, r.harness, account.distro) === true)).map((r) => r.harness),
    ...others.filter((r) => r.kind === 'agent' && r.agent.runtime === 'cli'
      && installedFor(r.id, r.agent.harness_id || r.id, r.agent.engine?.wsl_distro || r.agent.wsl_distro) === true)
      .map((r) => r.agent.harness_id || r.id),
  ])].sort().join(',')
  useEffect(() => { onStatusPresent?.(statusPresent ? statusPresent.split(',') : []) }, [statusPresent, onStatusPresent])
  useEffect(() => {
    if (!lastRefresh) return
    if (has('subscriptions') || has('bots')) loadHermesStatus()
    // 봇에서 로그인을 마치고 돌아온 사람에게 새 줄을 보인다
    if (panes && has('bots')) loadConns()
    if (lastRefresh.source !== 'focus') refresh()
  }, [lastRefresh])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    for (const receipt of loginUi.receipts) {
      if (receipt.context?.surface !== 'connect' || seenReceipts.current.has(receipt)) continue
      seenReceipts.current.add(receipt)
      handleDuplicateSignIn(receipt.context.providerId, receipt.agentId)
    }
  }, [loginUi.receipts])  // eslint-disable-line react-hooks/exhaustive-deps

  const keyRows = useMemo(() => apiKeyRows(keys?.keys, { providerOnly: providerKeysOnly }), [keys, providerKeysOnly])
  const storage = keys?.secure_storage || null
  const bots = useMemo(() => botRows(conns ? conns.connections : null, keyStates, conns?.remote_mcp), [conns, keyStates])
  const remote = remoteAddress(conns?.remote_mcp)
  // Coding agents · Personal agents · Hermes 연결 패널이 같은 설치 근거 어휘를 공유한다.
  const hermesEvidenceInputs = {
    hermesStatus,
    hermesStatusPhase,
    subRow: hermesSubRow,
    subStatus: hermesSubStatus,
    catalogPhase: has('subscriptions') ? catalogPhase : 'ready',
  }
  const hermesEvidence = hermesInstallEvidence(hermesEvidenceInputs)

  // 바꾼 뒤의 다시 읽기 — 키가 바뀌면 모델 가용성과 설계 어시스턴트의 후보가 달라진다(옛 API 키 절과 같은 일)
  const keysChanged = async () => {
    await loadKeys()
    onKeysChanged?.()
    announceApiKeysChanged()
  }
  const catalogChanged = async ({ installation = false } = {}) => {
    if (installation) return loadCatalog(true, { source: 'install' })
    await loadCatalog(true)
    await refreshRegistry(true).catch(() => {})
    refresh(undefined, { fresh: true })
    // 등록을 들이거나 끄면 Chat 의 그 instance 도 켜지거나 꺼진다(`chat_engines._rows` - 엔진은 그 목록을 스스로 다시 읽는다). 이 화면의 Chat settings… 가 지금 값을 보게 다시 읽는다
    if (engineOn) refreshChatEngines()
    onCatalogChanged?.()
  }

  // 들인 등록이 목록에 섰다 - 그 줄의 로그인 칸을 연다(한 번 누름이 들이기 → 로그인으로 잇는다). 그사이 다른 행에 키를 입력 중이면 미저장 확인을 지난다
  useEffect(() => {
    if (!adding) return
    const row = subs.find((r) => r.id === adding)
    const made = row?.lines.find((account) => !account.account && account.distro === addedAt.current)
    const status = made && statuses[made.id]
    if (status === undefined) return
    setAdding(null)
    if (row.key) {
      if (status?.logged_in === false) openKeyPanel(row.key, 'edit')
      return
    }
    if (status?.logged_in !== true) openSubscriptionSignIn(row, oneList(row) ? made : null)
  }, [subs, adding, statuses])  // eslint-disable-line react-hooks/exhaustive-deps

  // `account` 는 제 줄이 있는 계정이다. 줄이 공급자에 하나뿐인 화면에서는 대표 등록이라 주지 않는다
  const openSubscriptionSignIn = async (row, account = null) => {
    const agentId = account?.id || row.agentId
    const name = account ? accountName(row, account) : row.name
    const inApp = statuses[agentId]?.login_available === true
    if (!inApp && chatOf(agentId)?.engine?.instance?.signInInChat === true) {
      if (await openPanel(null)) setChatSettings({ agentId, title: name })
      return
    }
    return openPanel({ kind: inApp ? 'signin' : 'command', id: row.id, agentId: account?.id || (inApp ? agentId : undefined), name: account ? name : undefined })
  }

  const signIn = async (row) => {
    setRowErr(null)
    return row.agentId ? openSubscriptionSignIn(row) : addHere(row)
  }
  // 깔린 CLI 의 등록을 들인다 - 이미 로그인돼 있으면 그대로 서고, 아니면 로그인 칸이 뒤를 잇는다(위)
  const addHere = async (row) => {
    setRowErr(null)
    // 다 깔린 카드는 들이는 동안 제자리에 둔다 - 그 자리에 로그인 카드가 선다
    if (!(installing(row) && panel.done) && !(await openPanel(null))) return
    addedAt.current = row.installed === true ? null : row.wsl[0] || null
    setAdding(row.id)
    try {
      await api.setCatalogEnabled(row.harness, addedAt.current, true)
      await catalogChanged()
    } catch (e) {
      setAdding(null)
      setRowErr({ id: oneList(row) ? `${row.id}:add-account` : row.id, text: errorText(e, { doing: `add ${row.tool}` }).line })
    }
  }
  const signInTo = (row, account) => { setRowErr(null); loginUi.dismiss(account.id); return openSubscriptionSignIn(row, account) }
  // Chat 이 제 로그인을 따로 받는 공급자 - 이어진 계정에 그 로그인이 남았으면 그 걸음이다
  const chatSignIn = (agentId, title) => {
    const engine = chatOf(agentId)?.engine
    const instance = engine?.instance
    if (!engine?.useInChat || !instance?.signInInChat || instance.auth === 'authenticated' || (chatChecking && engineSettling(engine))) return null
    return { kind: 'signin', chat: true, label: instance.installed ? 'Sign in to Chat' : 'Connect in Chat', run: () => setChatSettings({ agentId, title }) }
  }

  // 구독 표에 없는 에이전트를 들인다 - 로그인은 그 CLI 가 제 화면에서 한다. 들인 뒤에는 Other providers 의 그 줄이 잇는다
  const addMore = async (row) => {
    setRowErr(null)
    if (!(await openPanel(null))) return
    setAdding(row.id)
    try {
      const table = await api.setCatalogEnabled(row.harness, row.distro, true)
      const made = table?.installed?.find((entry) => entry.id === row.harness && (entry.distro || null) === row.distro)?.agent_id
      await catalogChanged()
      setToast(`Added ${row.name}`)
      if (panes && made) show(`other-agent-${made}`)
    } catch (e) {
      setRowErr({ id: row.id, text: errorText(e, { doing: `add ${row.name}` }).line })
    } finally {
      setAdding(null)
    }
  }
  // 갈아타기 줄의 단추(D862) - 공식 명령을 보이는 카드 · 이어받은 공급자의 상세 · 옮기는 창. `was` 는 옮겨 갈 CLI 의 지금 판이다(끝난 뒤의 판과 견준다)
  const takeSwitchStep = (row, step) => {
    const to = row.successor
    if (step === 'switch') return openPanel({ kind: 'switch', id: row.id, known: row.switchTo, was: (to ? subs.find((entry) => entry.harness === to.id) : row)?.version || null })
    if (step === 'open') return pick(`sub-${subs.find((entry) => entry.harness === to.id)?.id}`)
    return setDepDialog({ mode: 'move', accountId: row.agentId, accountName: row.name, target: { id: to.agent_id, name: to.name } })
  }

  // 켜기 스위치 하나 - 끝날 때까지 그 스위치만 기다리고(aria-busy), 실패하면 그 줄에 까닭을 적는다. 됐는지를 돌려준다
  const flip = async (key, errId, doing, request) => {
    setRowErr(null)
    setSwitching((s) => new Set(s).add(key))
    try {
      await request()
      await catalogChanged()
      return true
    } catch (e) {
      setRowErr({ id: errId, text: errorText(e, { doing }).line })
      return false
    } finally {
      setSwitching((s) => { const n = new Set(s); n.delete(key); return n })
    }
  }
  // 등록의 스위치. 계정을 여럿 둘 수 있는 CLI(Claude Code · Codex · Kimi Code)의 이 PC 등록은 그 하나만 켜고 끈다(계정 라우트는 첫 계정도 받는다). 그 밖은 그 자리에 깔린 그 CLI 의
  // 등록이다(옛 Remove from Nabla · Reconnect 의 길, 그 등록의 WSL 배포판을 그대로 보낸다)
  const enable = (row, { id, distro }, next) => (ACCOUNT_HARNESSES.includes(row.harness) && !distro ? api.setAccountEnabled(id, next) : api.setCatalogEnabled(row.harness, distro, next))
  const setProviderOn = (row, next) => flip(row.id, row.id, `${next ? 'turn on' : 'turn off'} ${row.tool}`, () => enable(row, row.lines[0], next))
  // 단추 · 스위치 · 창이 부르는 계정의 이름(D703). 메일이 든 이름에서 메일만 걷으면 첫 계정과 같은 이름이 남아 어느 계정인지 모른다 - 그때는 계정 id 로 부른다
  const spoken = (name, id) => (hasEmail(name) ? id : name)
  const accountName = (row, account) => [spoken(displayName(account.name) || `${row.tool} · ${account.title}`, account.id), account.distro && `WSL ${account.distro}`].filter(Boolean).join(' · ')
  const setAccountOn = (row, account, next) => flip(`account:${account.id}`, `account:${account.id}`, `${next ? 'turn on' : 'turn off'} ${accountName(row, account)}`, () => enable(row, account, next))
  // 이름은 목록과 Chat 과 사용량이 함께 쓴다. 로그인과 그 계정을 쓰는 대화는 그대로다. 이름에 적힌 메일은 가린 글이라 칸에 미리 채우지 않는다(D703)
  const renameAccount = async (row, account) => {
    const title = await askText('Rename account', { initial: hasEmail(account.title) ? '' : account.title, confirmLabel: 'Rename' })
    if (!title || title === account.title) return
    setRowErr(null)
    const applySnapshot = beginWrite()
    try {
      applySnapshot(await api.renameAccount(account.id, title))
      await catalogChanged()
    } catch (e) {
      setRowErr({ id: `account:${account.id}`, text: errorText(e, { doing: `rename ${accountName(row, account)}` }).line })
      if (panes) show(`sub-${row.id}`)
    }
  }
  // 폴더를 고르는 계정 들이기(D173) - 폼이 실패를 받아 그 안에 보인다(던진다). 새 폴더의 계정은 곧바로 그 계정의 로그인 카드다(D640) - 이미 로그인된 폴더를 고른 등록은 열지 않는다.
  // 늦게 끝난 등록은 보낸 그 폼(`token`)이 아직 열린 칸일 때만 넘어간다 - 그사이 연 다른 칸(키 · 다른 로그인)도, 닫았다 새로 연 같은 줄의 폼(새 초안)도 덮지 않는다
  // 들인 계정을 곧바로 그린다 - 등록의 답이 곧 설치 표이고, 로스터를 다시 읽기 전(늦거나 실패해도)에는 자리 문서가 새 계정 줄을 세운다. 그래야 그 줄 안의 로그인 카드가 설 자리가 있다
  const showAdded = (row, snapshot, applySnapshot) => {
    const made = addedAccount(snapshot)
    if (Array.isArray(snapshot?.installed)) applySnapshot(snapshot)
    if (made) setAdded((cur) => [...cur.filter((m) => m.id !== made.id), { ...made, harness: row.harness }])
    return made
  }
  const registerAccount = async (row, body, token) => {
    const applySnapshot = beginWrite()
    showAdded(row, await api.registerAccount(row.harness, body), applySnapshot)
    const name = spoken(`${row.tool} · ${body.label.trim()}`, body.id)
    setToast(`Added ${name}`)
    const next = row.accountSetup?.login && body.existing !== true ? { kind: 'signin', id: row.id, agentId: body.id, name } : null
    setPanel((cur) => (cur?.kind === 'account' && cur.id === row.id && cur.token === token ? next : cur))
    await catalogChanged()
    return true
  }
  // 한 번 누른 계정 추가 - 서버가 이름표 · 아이디 · 새 폴더를 고르고(`{auto: true}`) 그 아이디를 돌려준다. 새 폴더는 로그인 전이라 곧바로 새 계정 줄의 로그인 카드다.
  // 열린 칸(⋯ 의 폼 따위)에 쓰던 글이 있으면 미저장 확인을 지나고, 도는 동안의 다시 누름은 받지 않는다
  const quickAddAccount = async (row) => {
    if (addingRef.current) return
    addingRef.current = true
    try {
      if (!(await openPanel(null))) return
      setRowErr(null)
      setAddingAccount(row.id)
      const applySnapshot = beginWrite()
      const made = showAdded(row, await api.registerAccount(row.harness, { auto: true }), applySnapshot)
      if (made) {
        const name = spoken(displayName(made.name) || row.tool, made.id)
        setToast(`Added ${name}`)
        if (row.accountSetup?.login) setPanel((cur) => (cur ? cur : { kind: 'signin', id: row.id, agentId: made.id, name }))
      }
      await catalogChanged()
    } catch (e) {
      setRowErr({ id: `${row.id}:add-account`, text: errorText(e, { doing: 'add the account' }).line })
    } finally {
      addingRef.current = false
      setAddingAccount(null)
    }
  }
  // 중복 계정 로그인 차단 - 백엔드가 이미 고유성을 집행했다(신규 대기 슬롯은 제거, 기존 확정 계정은 보존). 화면은 목록을 다시 읽고 짧은 안내만 남긴다
  const handleDuplicateSignIn = async (providerId, agentId) => {
    armed.current.delete(agentId)
    // 늦게 도착한 영수증이 그사이 사람이 연 다른 칸을 닫지 않는다.
    setPanel((cur) => cur?.kind === 'signin' && cur.agentId === agentId && (!providerId || cur.id === providerId) ? null : cur)
    setRowErr(null)
    setToast(null)
    setAdded((cur) => cur.filter((m) => m.id !== agentId))
    await catalogChanged().catch(() => {})
  }
  // 계정 제거 - 삭제 전 의존성을 먼저 확인하고(필요하면 명시적으로 재바인딩하거나 바인딩 해제) Nabla 등록과 관리 설정만 지운다
  const performRemoveAccount = async (row, account, name, deleteOpts = null) => {
    setRowErr(null)
    try {
      if (panelAccount(row)?.id === account.id) closePanel()
      armed.current.delete(account.id)
      const result = await api.deleteRosterAgent(account.id, deleteOpts)
      loginUi.stopWatching(account.id)
      loginUi.dismiss(account.id)
      setAdded((cur) => cur.filter((m) => m.id !== account.id))
      if (result?.cleanup_pending) setToast(ACCOUNT_CLEANUP_WARNING)
      await catalogChanged().catch(() => setToast(result?.cleanup_pending ? ACCOUNT_CLEANUP_WARNING : 'Account removed. Refresh the list.'))
    } catch (e) {
      if (e?.status !== 409) {
        setRowErr({ id: `account:${account.id}`, text: errorText(e, { doing: `remove ${name}` }).line })
      }
      throw e
    }
  }
  const removeAccount = (row, account, name) => {
    setDepDialog({
      mode: 'remove',
      accountId: account.id,
      accountName: name,
      onConfirmRemove: (deleteOpts) => performRemoveAccount(row, account, name, deleteOpts),
    })
  }
  const replaceAccount = (accountId, name) => {
    setDepDialog({ mode: 'replace', accountId, accountName: name })
  }
  // 앱 안 Sign out - 서버가 그 등록의 공식 로그아웃 명령을 돌린다. 끝나면(실패해도) 그 줄을 fresh 로 다시 읽어 Sign in 이 선다
  const signOutAgent = async (agentId, name, errId) => {
    if (!(await askConfirm(`Sign out of ${name}?`, { confirmLabel: 'Sign out', danger: true }))) return
    setRowErr(null)
    try {
      await api.logoutAgent(agentId)
      setToast(`Signed out of ${name}`)
    } catch (e) {
      setRowErr({ id: errId, text: errorText(e, { doing: `sign out of ${name}` }).line })
    } finally {
      await catalogChanged()
    }
  }
  const closePanel = () => { panelDirty.current = false; setPanel(null) }
  // 카드의 명령이 도는가(false) · 끝났는가(true)
  const noteRun = (row, done) => setPanel((cur) => (['install', 'switch'].includes(cur?.kind) && cur.id === row.id ? { ...cur, done } : cur))
  // 그 공급자의 명령이 도는 동안 계정 목록은 다른 칸을 여는 것을 내린다 - 칸을 갈면 도는 명령이 끊긴다
  const commandRuns = (row) => ['install', 'switch'].includes(panel?.kind) && panel.id === row.id && panel.done === false

  // 꺼 둔 등록 · 계정에 로그인하면 그것을 켠다 - 이번 시도가 시작된 뒤에 보낸 서버 fresh 조회가 로그인을 확인했을 때만이다(종료 코드 0 만으로는 켜지 않는다,
  // `confirmsSignIn`). 시도가 시작된 뒤 사람이 그 스위치를 눌렀으면 사람의 고름이 이긴다(켜지 않는다)
  const flips = useRef(new Map())            // agentId → 사람이 그 스위치를 누른 횟수
  const armed = useRef(new Map())            // agentId → { mark, flips, enable }
  const noteFlip = (agentId) => flips.current.set(agentId, (flips.current.get(agentId) || 0) + 1)
  useEffect(() => {
    for (const [agentId, pending] of [...armed.current]) {
      if ((flips.current.get(agentId) || 0) !== pending.flips) armed.current.delete(agentId)
      else if (confirmsSignIn(statusRead(loginUi.statuses[agentId]), pending.mark)) {
        armed.current.delete(agentId)
        pending.enable()
      }
    }
  }, [loginUi.statuses])  // eslint-disable-line react-hooks/exhaustive-deps

  // 줄 안의 로그인 카드 - 계정 줄 · 구독 줄 · Other providers 의 에이전트 줄이 같이 쓴다(D699 1 - 창을 띄우지 않는다). `enable` 은 로그인이 확인된 뒤 켤 때다(위)
  const signInCard = (agentId, name, signedInName, enable = null, duplicateProviderId = null) => (
    <SignInCard key={`signin:${agentId}`} agentId={agentId} name={name} status={loginUi.statuses[agentId] ?? statuses[agentId]}
      onStarted={() => {
        loginUi.begin(agentId, { context: { surface: 'connect', providerId: duplicateProviderId }, signedInAtStart: statuses[agentId]?.logged_in === true })
        if (enable) armed.current.set(agentId, { mark: statusRequestMark(), flips: flips.current.get(agentId) || 0, enable })
      }}
      onExited={() => { loginUi.refresh(agentId, { fresh: true }); loginUi.settle(agentId, { exited: true }) }}
      onSignedIn={() => setToast(`Signed in to ${signedInName}`)}
      onDone={() => { closePanel(); loginUi.refresh(agentId, { fresh: true }); loginUi.settle(agentId) }} />
  )

  const installCard = (row, name, next = null) => (
    <InstallCard key={`install:${row.id}`} harnessId={row.harness} name={name} typed={panel.typed} website={panel.website} next={next} begin={only?.command} unfolded={Boolean(only)} onRunning={onInstalling}
      onStarted={() => noteRun(row, false)} onDone={() => { noteRun(row, true); return catalogChanged({ installation: true }) }} onClose={closePanel} />
  )

  // 로그인 칸이 서는 계정의 줄. 카드는 한 자리에서만 선다(옮기면 로그인이 다시 시작한다). 목록이 없는 화면에서 대표 등록의 자리는 공급자의 줄이다(null)
  const panelAccount = (row) => {
    if (panel?.id !== row.id || !['signin', 'command'].includes(panel.kind)) return null
    const account = row.lines.find((one) => (panel.agentId ? one.id === panel.agentId : one.main))
    return account && (account.account || oneList(row)) ? account : null
  }
  const subscriptionPanel = (row, next = null) => {
    if (panel?.id !== row.id) return null
    if (panel.kind === 'signin') {
      const account = panelAccount(row)
      // 꺼 둔 계정 · 등록에 로그인하면 그것을 켠다(`signInCard` 의 `enable`)
      if (account) {
        const name = accountName(row, account)
        return signInCard(account.id, name, name, account.enabled ? null : () => setAccountOn(row, account, true), row.id)
      }
      const agentId = panel.agentId || row.agentId
      if (!agentId) return null
      return signInCard(agentId, panel.name || row.tool || row.name, panel.name || row.name, row.removed ? () => setProviderOn(row, true) : null,
        row.accountsSupported ? row.id : null)
    }
    if (panel.kind === 'account') {
      return (
        <div className="inline-panel" data-testid={`connect-sub-${row.id}-account-form`}>
          <AddAccountForm key={panel.token} vendor={row.harness} vendorName={row.tool} setup={row.accountSetup} onCancel={closePanel}
            onSubmit={(body) => registerAccount(row, body, panel.token)} onDirtyChange={noteAccountDirty} />
        </div>
      )
    }
    if (panel.kind === 'hermes-connect') {
      return (
        <HermesConnectCard
          initialStatus={hermesKept ? null : hermesStatus}
          installEvidence={hermesEvidence}
          onRecheck={has('subscriptions') ? () => loadCatalog(true) : null}
          onInstall={() => openPanel({ kind: 'install', id: row.id })}
          onConnected={async (next) => {
            applyHermesStatus(next)
            setToast('Connected Hermes')
            await Promise.all([catalogChanged(), has('bots') ? loadConns() : Promise.resolve()])
          }}
          onDisconnected={async (next) => {
            applyHermesStatus(next)
            setToast('Disconnected Hermes')
            await Promise.all([catalogChanged(), has('bots') ? loadConns() : Promise.resolve()])
          }}
          onStatusChange={applyHermesStatus}
          onClose={closePanel}
        />
      )
    }
    if (panel.kind === 'install') return installCard(row, row.tool, next)
    if (panel.kind === 'switch') {
      const to = row.successor
      return (
        <InstallCard key={`switch:${row.id}`} action="switch" harnessId={row.harness} name={to?.name || row.tool} heading={to ? '' : `Switch to the new ${row.tool}`}
          known={panel.known} was={panel.was} checkId={to?.id || row.harness}
          onStarted={() => noteRun(row, false)} onDone={() => { noteRun(row, true); return catalogChanged({ installation: true }) }} onClose={closePanel} />
      )
    }
    if (panel.kind === 'command') {
      const account = panelAccount(row)
      const command = accountCommand(row, account, row.login?.command)
      const distro = account ? account.distro : row.agentDistro
      return (
        <div className="inline-panel" data-testid="sign-in-command-panel">
          <div className="text-sm font-medium text-ink">Sign in from a terminal</div>
          <div className="text-xs text-dim">
            {account?.account && !account.folder ? 'Use a terminal configured for this account’s folder.' : distro ? `Use a terminal in WSL (${distro}).` : 'Use a terminal on this computer.'} {command ? row.signIn : 'Follow the provider’s sign-in instructions.'}
          </div>
          {command && <CopyField text={command} label="sign-in command" testId="sign-in-command" />}
          {!command && row.website && <a href={row.website} target="_blank" rel="noreferrer" className="link-btn text-xs">Sign-in instructions</a>}
          {row.login?.device && (
            <details className="text-xs text-dim" data-testid="device-code">
              <summary className="cursor-pointer text-mut">No browser on this computer?</summary>
              <div className="mt-2 space-y-2">
                <p>Sign in with a device code instead. The tool shows a code to enter on another device.</p>
                {row.deviceNote && <p>{row.deviceNote}</p>}
                <CopyField text={accountCommand(row, account, row.login.device.command)} label="device code command" testId="device-code-command" />
              </div>
            </details>
          )}
          <div><button type="button" className="btn-ghost btn-sm" onClick={closePanel}>Close</button></div>
        </div>
      )
    }
    return null
  }

  // 계정의 목록이 없는 상세(DeepSeek · Hermes · 다른 공급자)의 끝에 서는 길 둘 - 등록됐으면 늘 선다. 계정 줄에서는 ⋯ 안에 있다(`accountMenu`)
  const settingsLinks = (agentId, title, testId) => [
    agentId && chatOf(agentId)?.engine && { id: 'chat-settings', label: 'Chat settings', testId: `${testId}-chat-settings`, onSelect: () => setChatSettings({ agentId, title }) },
    agentId && onOpenAgent && { id: 'agent-page', label: 'Agent page', testId: `${testId}-open`, onSelect: () => onOpenAgent(agentId) },
  ].filter(Boolean)
  // 계정의 목록이 없는 공급자(DeepSeek · Hermes)의 메뉴 - 상세의 머리에 선다. 켜고 끄기는 스위치다(옛 Remove from Nabla · Reconnect)
  const subscriptionMenu = (row, view) => {
    if (!row.agentId) return null
    const connected = view.state === 'connected'
    const status = statuses[row.agentId]
    const primary = [
      connected && status?.login_available && { id: 'signin-again', label: 'Sign in again', onSelect: () => openPanel({ kind: 'signin', id: row.id, agentId: row.agentId }) },
      // 로그인이 남은 Hermes 는 단추가 Sign in 이라, 개인 에이전트로 잇는 카드는 메뉴가 연다
      row.harness === 'hermes' && subscriptionStep(row, view)?.kind !== 'hermes-connect'
        && { id: 'hermes-connect', label: hermesStatus?.connected ? 'Manage connection' : 'Connect as personal agent', onSelect: () => openPanel({ kind: 'hermes-connect', id: row.id }) },
      !row.key && { id: 'replace-account', label: 'Replace account…', testId: `connect-sub-${row.id}-replace`, onSelect: () => replaceAccount(row.agentId, row.name) },
      connected && !status?.logout_available && row.login?.docs && { id: 'signout-help', label: 'Sign-out help ↗',
        onSelect: () => window.open(row.login.docs, '_blank', 'noopener,noreferrer') },
    ].filter(Boolean)
    const signOut = connected && status?.logout_available && { id: 'sign-out', label: 'Sign out', danger: true, testId: `connect-sub-${row.id}-sign-out`,
      onSelect: () => signOutAgent(row.agentId, row.name, row.id) }
    return signOut ? [...primary, ...(primary.length ? [{ type: 'sep' }] : []), signOut] : primary
  }
  // 계정 줄의 메뉴 - 첫 계정도 더한 계정도 WSL 의 등록도 같다(D884). 사람이 들인 것이 아닌 등록만 이름을 바꾸거나 떼지 않는다
  const accountMenu = (row, account, status, name) => {
    const testId = `connect-account-${account.id}`
    const signedIn = status?.logged_in === true || status?.snapshot?.auth?.status === 'authenticated'
    const primary = [
      status?.login_available && !commandRuns(row) && { id: 'signin', label: !signedIn ? 'Sign in' : row.ready ? 'Sign in to a provider' : 'Sign in again', onSelect: () => signInTo(row, account) },
      account.removable && { id: 'rename', label: 'Rename…', testId: `${testId}-rename`, onSelect: () => renameAccount(row, account) },
      chatOf(account.id)?.engine && { id: 'chat-settings', label: 'Chat settings…', testId: `${testId}-chat-settings`, onSelect: () => setChatSettings({ agentId: account.id, title: name }) },
      onOpenAgent && { id: 'agent-page', label: 'Open agent page', testId: `${testId}-open`, onSelect: () => onOpenAgent(account.id) },
      { id: 'replace-account', label: 'Replace account…', testId: `${testId}-replace`, onSelect: () => replaceAccount(account.id, name) },
      signedIn && !status?.logout_available && row.login?.docs && { id: 'signout-help', label: 'Sign-out help ↗', testId: `${testId}-signout-help`,
        onSelect: () => window.open(row.login.docs, '_blank', 'noopener,noreferrer') },
    ].filter(Boolean)
    const danger = [
      signedIn && status?.logout_available && { id: 'sign-out', label: 'Sign out', danger: true, testId: `${testId}-sign-out`, onSelect: () => signOutAgent(account.id, name, `account:${account.id}`) },
      account.removable && { id: 'remove-account', label: 'Remove account', danger: true, testId: `${testId}-remove`, onSelect: () => removeAccount(row, account, name) },
    ].filter(Boolean)
    return danger.length ? [...primary, { type: 'sep' }, ...danger] : primary
  }

  // Other providers 의 메뉴 - 에이전트의 로그인과, 줄 꼴일 때의 Chat settings… 다(Chat 의 켜기 · 끄기는 줄의 스위치). 지우기 · 시험 · 기본 모델은 그 상세(Agent page)에 있다
  const otherPanelId = (row) => `other:${row.kind}:${row.id}`
  // 서버 문장의 주소는 걷는다(D703 - Agents 묶음의 엔진 줄이 토스트로 하던 것과 같은 글이다)
  const toggleEngine = (row, next) => api.engine.setEngine(row.id, next).then(setChatEngines)
    .catch((e) => { setRowErr({ id: otherPanelId(row), text: chatChangeFailedLine(e?.message) }); if (panes) show(row.id === LOCAL_ENGINE ? 'local' : `other-${row.kind}-${row.id}`) })
  const otherMenu = (row, name, links) => {
    const status = row.kind === 'agent' ? statuses[row.id] : null
    return [
      status?.login_available && { id: 'signin', label: status.logged_in === true ? 'Sign in again' : 'Sign in',
        onSelect: () => openPanel({ kind: 'signin', id: otherPanelId(row), agentId: row.id }) },
      ...links.filter((link) => link.id === 'chat-settings').map((link) => ({ ...link, label: 'Chat settings…' })),
    ].filter(Boolean)
  }

  // 그 줄에 남은 일 하나. Hermes 는 두 칸 화면에서 한 항목이라, 이어진 뒤에도(또는 상태를 못 읽었을 때도) 같은 자리의 단추가 연결 카드를 연다
  const subscriptionStep = (row, view) => {
    // 하나만 잇는 창에는 스위치가 없다 - 꺼 둔 등록과 Chat 에서 꺼 둔 공급자를 켜는 일이 단추로 선다
    if (only && !view.action && (view.on === false || (view.state === 'connected' && chatOf(row.agentId)?.engine?.useInChat === false))) return { kind: 'turn-on', label: 'Turn on' }
    if (view.action || !panes || row.harness !== 'hermes') return view.action
    if (hermesStatus?.connected) return { kind: 'hermes-connect', label: 'Manage' }
    return view.state === 'unknown' && !keptCatalog && !hermesKept ? { kind: 'hermes-connect', label: 'Connect' } : null
  }
  const turnOn = async (row) => {
    if (row.removed && !(await setProviderOn(row, true))) return
    const engine = chatOf(row.agentId)?.engine
    if (engine?.useInChat === false) await flip(row.id, row.id, `turn on ${row.name} in Chat`, async () => setChatEngines(await api.engine.setEngine(engine.instanceId, true)))
  }
  // 그 일을 하는 길까지 - Chat 이 제 로그인을 따로 받는 공급자는 그 로그인이 남은 일이다(`chat`)
  const subscriptionNext = (row, view) => {
    const inChat = view.state === 'connected' && chatSignIn(row.agentId, row.name)
    if (inChat) return inChat
    const step = subscriptionStep(row, view)
    if (!step || (step.kind === 'import' && !onImportHermes)) return null
    return { ...step, run: step.kind === 'install' || step.kind === 'hermes-connect' ? () => openPanel({ kind: step.kind, id: row.id })
      : step.kind === 'key' ? () => openKeyPanel(row.key, 'edit')
        : step.kind === 'import' ? () => onImportHermes?.()
          : step.kind === 'turn-on' && row.agentId ? () => turnOn(row) : () => signIn(row) }
  }
  const subscriptionAction = (row, step) => step && (step.chat ? (
    <Button variant={panes ? 'primary' : 'secondary'} size="sm" onClick={step.run} data-testid={`connect-sub-${row.id}-chat-action`}>{step.label}</Button>
  ) : stepButton(row, `connect-sub-${row.id}`, step, step.run))
  const stepButton = (row, testId, step, onClick) => {
    const busy = adding === row.id
    const openHere = panel?.id === row.id || Boolean(row.key && panel?.kind === 'key' && panel.id === row.key)
    // 상세 안에 그 일의 칸이 이미 열려 있다. 끝난 설치 카드와 돌고 있지 않은 갈아타기 카드(로그인이 먼저라고 말한다)만은 다음 할 일(Sign in · Connect · Add)의 단추와 함께 선다 -
    // 도는 명령은 카드를 바꾸면 끊기므로 그동안은 세우지 않는다
    const beside = panel?.kind === 'switch' ? panes && panel.done !== false : panel?.kind === 'install' && panel.done && step.kind !== 'install'
    if (panes && openHere && !beside) return null
    // 상세와 끝난 카드의 다음 할 일은 주 단추다. 이미 이어진 것을 돌보는 `Manage` 는 아니다
    const main = panes ? step.label !== 'Manage' : openHere && beside
    return (
      <Button variant={main ? 'primary' : 'secondary'} size="sm" onClick={onClick} disabled={busy || (openHere && !beside)} busy={busy} data-testid={`${testId}-action`}>
        {busy ? 'Adding…' : step.label}
      </Button>
    )
  }
  // 갈아타기의 한 줄(D862) - 상세의 맨 위에 선다. 누르면 그 자리에 카드가 선다. 로그인처럼 먼저 할 일이 머리에 있으면 이 단추는 주 단추가 아니다
  const switchRow = (row, view) => {
    if (panel?.kind === 'switch' && panel.id === row.id) return subscriptionPanel(row)
    const line = switchLine(row)
    return line && (
      <div className="settings-group">
        <div className="settings-row flex-wrap" data-testid={`connect-sub-${row.id}-now`}>
          <div className="settings-row-text">
            <div className="settings-row-title">{line.title}</div>
            <div className="settings-row-desc">{line.detail}</div>
          </div>
          {line.step && <Button variant={row.successor && !view.action ? 'primary' : 'secondary'} size="sm" onClick={() => takeSwitchStep(row, line.step)} data-testid={`connect-sub-${row.id}-switch-to`}>{line.label}</Button>}
          {line.guide && <a href={line.guide} target="_blank" rel="noreferrer" className="btn-secondary btn-sm" data-testid={`connect-sub-${row.id}-switch-guide`}>Official guide ↗</a>}
        </div>
      </div>
    )
  }

  const openKeyPanel = (env, mode, extra = null) => openPanel({ kind: 'key', id: env, mode, ...(extra || {}), token: ++formSeq.current })
  const closeKeyPanel = (env, token) => {
    setPanel((cur) => {
      if (cur?.kind !== 'key' || cur.id !== env || cur.token !== token) return cur
      panelDirty.current = false
      return null
    })
  }
  const keyMenu = (row, unused = false) => {
    if (!row.configured) return null
    return [
      supportsAgentNextStep(row) && !unused && { id: 'make-agent', label: 'Make agent', testId: 'key-make-agent-menu',
        onSelect: () => openKeyPanel(row.env, 'next', { justSaved: false }) },
      { id: 'replace', label: 'Replace key', testId: 'key-replace', onSelect: () => openKeyPanel(row.env, 'edit') },
      row.docsUrl && { id: 'get', label: 'Get a key ↗', onSelect: () => window.open(row.docsUrl, '_blank', 'noopener,noreferrer') },
      { type: 'sep' },
      { id: 'remove', label: 'Remove key', danger: true, testId: 'key-disconnect', onSelect: () => openKeyPanel(row.env, 'remove') },
    ].filter(Boolean)
  }

  // 키로 도는 줄(`row.key`)의 키 - 두 칸 화면에서는 그 키의 줄이 따로 서지 않고 이 줄 안에 든다
  const keyOfRow = (row) => (row.key ? keyRows.find((key) => key.env === row.key) || null : null)
  const coveredBy = (env) => (panes ? subsHere.find((row) => row.key === env) || null : null)
  // 키를 저장한 뒤의 두 걸음(D880) - 공급자에게 그 키가 맞는지 묻고(`check` - 모델 목록만 읽어 값이 들지 않는다), 틀리지 않았으면(`saved`) 남은 일로 곧바로 잇는다: 안 깔렸으면 설치
  // 카드, 깔렸으면 켜기다. 그사이 사람이 다른 칸을 열거나 닫았으면 거기서 멈춘다. 설치 표를 아직 읽는 중이면 다 읽고 나서 잇는다
  const keyStep = panel?.kind === 'key' && ['check', 'saved'].includes(panel.mode) ? panel : null
  const begun = useRef(new Set())            // 하나만 잇는 창(`only`)이 스스로 시작한 걸음 - 실패한 일을 되풀이하지 않게 저마다 한 번이다
  useEffect(() => {
    const key = keyStep?.mode === 'check' ? keyRows.find((row) => row.env === keyStep.id) : null
    if (!key) return undefined
    let live = true
    api.providerModels(key.provider, { role: 'agent', verify_key: true }).catch((e) => e).then((answer) => {
      const wrong = classifyCheckResult(key, answer, models || [], { justSaved: true }).status === 'invalid-key'
      if (live) setPanel((cur) => (cur === keyStep ? { ...cur, mode: wrong ? 'wrong' : 'saved' } : cur))
    })
    return () => { live = false }
  }, [keyStep])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (keyStep?.mode !== 'saved' || (catalog === null && catalogPhase === 'checking')) return
    const row = subs.find((entry) => entry.key === keyStep.id)
    if (row && !row.agentId) {
      begun.current.add('turn-on')
      if (row.installed === true) signIn(row)
      else openPanel({ kind: 'install', id: row.id })
      return
    }
    setPanel(null)
    refresh(undefined, { fresh: true })
    setToast(`Saved the ${keyRows.find((entry) => entry.env === keyStep.id)?.label || 'API'} key`)
  }, [keyStep, catalog, catalogPhase])  // eslint-disable-line react-hooks/exhaustive-deps
  const keyPanel = (row, sub = null) => {
    if (!row || panel?.kind !== 'key' || panel.id !== row.env) return null
    const { token, mode } = panel
    const close = () => closeKeyPanel(row.env, token)
    if (mode === 'check' || mode === 'saved') {
      return <div className="inline-panel" data-testid="connect-key-check"><ActivityIndicator label="Checking your key…" className="text-sm text-dim" /></div>
    }
    if (mode === 'wrong') {
      return (
        <div className="inline-panel" data-testid="connect-key-wrong">
          <Notice tone="err" surface="plain" title={`${row.label} didn't accept this key`} testId="key-check-status" />
          <div className="flex items-center gap-2 flex-wrap">
            <Button variant="primary" size="sm" onClick={() => openKeyPanel(row.env, 'edit')} data-testid="key-replace-again">Replace key</Button>
            <Button variant="ghost" size="sm" onClick={close} data-testid="key-done">Close</Button>
          </div>
        </div>
      )
    }
    if (mode === 'next') {
      const harness = panes || !sub ? null : sub
      return (
        <ApiKeyNextStep
          key={`${row.env}:next:${token || 0}`}
          row={row}
          registryModels={models || []}
          justSaved={panel.justSaved !== false}
          oldCopyWarning={panel.oldCopyWarning || null}
          onUseInChat={harness ? () => openProviders(`sub-${harness.id}`) : null}
          onReplace={() => openKeyPanel(row.env, 'edit')}
          onClose={close}
        />
      )
    }
    return (
      <ApiKeyConnect
        key={`${row.env}:${mode}:${token || 0}`}
        row={row}
        storage={storage}
        mode={mode}
        onClose={close}
        onChanged={keysChanged}
        onDirtyChange={notePanelDirty}
        onSaved={({ oldCopyWarning = null } = {}) => {
          if (sub && has('subscriptions') && !oldCopyWarning) {
            setPanel({ kind: 'key', id: row.env, mode: 'check', token: ++formSeq.current })
            return true
          }
          if (!(decisions && row.decision) && supportsAgentNextStep(row) && !(sub && has('subscriptions'))) {
            setPanel((cur) => {
              if (cur?.kind !== 'key' || cur.id !== row.env || cur.token !== token) return cur
              panelDirty.current = false
              return { kind: 'key', id: row.env, mode: 'next', justSaved: true, oldCopyWarning, token: ++formSeq.current }
            })
            return true
          }
          if (!oldCopyWarning) setToast(`Saved the ${row.label} key`)
          return false
        }}
      />
    )
  }

  const errLine = (id) => (rowErr?.id === id ? <div role="alert" className="provider-err"><PrivateInline text={rowErr.text} /></div> : null)

  const openBot = bots.find((r) => r.id === bot) || null
  // 열린 Chat settings… 의 엔진 칸 - 스위치를 바꾸면 목록이 새로 서므로 창은 늘 지금 값을 그린다. 그 칸이 목록에 없으면 창을 그리지 않는다
  const chatTarget = !chatSettings ? null : chatSettings.agentId ? chatOf(chatSettings.agentId)
    : { agent: null, engine: enginesOf(enginesData).engines.find((e) => e.instanceId === chatSettings.instanceId) || null }
  const chatSwitch = chatTarget?.agent?.driver ? switchState(chatTarget) : null
  const chatRefusal = chatTarget?.agent ? chatTarget.agent.refusal ?? null : chatTarget?.engine?.refusal
  const chatProblem = chatSetupProblem(chatTarget?.engine, chatRefusal)
  const setupId = chatSettings?.agentId
  const setupRow = setupId && chatProblem
    ? subs.find((row) => row.lines.some((account) => account.id === setupId))
    : null
  // 엔진의 로그인은 창 아래의 런타임 페이지가 맡는다.
  const signInInEngine = chatProblem?.action === 'Sign in' && chatTarget?.engine?.instance?.signInInChat
    && statuses[setupId]?.login_available !== true
  const canOpenChatSetup = setupId && chatProblem && !signInInEngine && (setupRow || onOpenAgent)
  const openChatSetup = async () => {
    if (!setupRow) {
      setChatSettings(null)
      onOpenAgent(setupId)
      return
    }
    const opened = chatProblem.action === 'Install' ? await openPanel({ kind: 'install', id: setupRow.id })
      : setupRow.key ? await openKeyPanel(setupRow.key, 'edit')
        : await openSubscriptionSignIn(setupRow, setupRow.lines.find((account) => account.id === setupId && (account.account || oneList(setupRow))))
    if (opened) setChatSettings(null)
  }
  const subViews = subsHere.map((found) => {
    // 기본 등록 없이 계정만 있는 CLI - 그 계정의 상태가 깔렸다고 하면, 설치 표가 못 찾았어도 깔린 것이다
    const row = !found.agentId && found.lines.some((account) => statuses[account.id]?.installed === true) ? { ...found, installed: true } : found
    const status = installationStatusFor(row.agentId, row.harness, row.agentDistro)
    const hermesInstalled = row.harness === 'hermes'
      ? (hermesStatus?.installed === true ? true : hermesStatusPhase === 'ready' ? (hermesStatus?.installed ?? null) : null)
      : null
    const facts = {
      loaded: !row.agentId || status !== undefined,
      catalogPhase,
      kept: keptCatalog || (row.harness === 'hermes' && hermesKept),
      hermesConnected: row.harness === 'hermes' && hermesStatus?.connected === true,
      hermesProfile: row.harness === 'hermes' ? (hermesStatus?.selected_profile || null) : null,
      hermesInstalled,
      keySaved: keyOfRow(row)?.configured === true,
    }
    const listed = oneList(row)
    const accounts = row.lines.filter((account) => listed || account.account).map((account) => {
      const own = installationStatusFor(account.id, row.harness, account.distro)
      return { account, status: own, st: accountState(row, account, own, facts, usageAccountOf(account.id)) }
    })
    // 계정이 한 목록으로 서면 켜기와 로그인은 저마다의 줄이 말하고, 공급자에 남는 것은 모두 깔려 있지 않을 때의 설치뿐이다
    const own = providerRowState(row, status, facts)
    const view = listed && accounts.some(({ st }) => st.state !== 'not-installed') ? { state: 'accounts', meta: row.blurb, on: null, action: null } : own
    const extra = {
      signingIn: panel?.kind === 'signin' && panel.id === row.id,
      review: listed ? accounts.some(({ account }) => needsReview(account.id)) : needsReview(row.agentId),
      duplicate: dupNotices.some((n) => n.id === row.id),
    }
    const brief = subscriptionWord(row, status, facts, { ...extra, accounts: listed ? accounts.map(({ st }) => st) : [] })
    const state = subscriptionFacts(row, status, facts, { ...extra, signingIn: extra.signingIn && !panelAccount(row) })
    const detected = row.installed === true || row.wsl.length > 0 || status?.installed === true
      || hermesInstalled === true || own.state === 'connected' || accounts.some(({ st }) => st.state === 'connected')
    const wasAbsent = !detected && !row.scanIncomplete && (row.installed === false || hermesInstalled === false)
    return { row, status, view, brief, state, detected, wasAbsent, accounts }
  })
  const installing = (row) => panel?.kind === 'install' && panel.id === row.id
  // 줄 꼴에서 다 깔린 줄의 다음 할 일은 설치 카드가 `Run install` 이 섰던 자리에 세운다. 표를 다시 읽는 동안은 빈칸이다 - `Done` 이 손 아래에서 다른 단추로 바뀌지 않게
  const inCard = (row, installed, step) => (panes || !installing(row) || !panel.done ? null : (installed && step) || (catalogPhase === 'checking' ? <></> : null))
  // 첫 실행에서는 확인된 도구만 찾은 목록에 둔다. 재검색 중에도 이전 미설치 줄과 열린 설치 카드는 제자리에 둔다.
  const inInstallGroup = ({ row, view, wasAbsent }) => !row.successor && (view.state === 'not-installed' || wasAbsent || installing(row))
  const foundSubs = subViews.filter((v) => v.detected && !inInstallGroup(v))
  // 엔진만 아는 에이전트도 이 PC 에 깔린 것만 찾은 것이다. 구독 줄이 이미 선 것(Antigravity)은 거기에 서고 되풀이하지 않는다
  const othersHere = !detectedOnly ? others : others.filter((row) => row.kind !== 'engine'
    || (row.engine.instance?.installed === true && !foundSubs.some((v) => v.row.harness === row.engine.driver)))
  const localRead = !has('local') || local.data !== null || !local.loading
  const localModels = local.models.filter(canBeAgent)
  const scanned = catalog !== null && localRead
  // 구독 표에 없는 에이전트 - 깔린 것은 찾은 목록에, 설치 카드를 연 것은 설치 줄에, 나머지는 작은 타일이다
  const moreFound = more.filter((row) => row.installed && !installing(row))
  const moreTiles = more.filter((row) => !row.installed && !installing(row))
  const nothingFound = scanned && foundSubs.length === 0 && othersHere.length === 0 && moreFound.length === 0 && !localModels.length
  // Chat 에서 되는 것을 하나도 못 찾은 PC 에는 그것들을 설치 단추와 함께 편다 - 없으면 첫 대화를 시작할 수 없다. 나머지는 접어 둔다
  const noneForChat = detectedOnly && scanned && !localModels.length && !foundSubs.some((v) => worksInChat(v.row.worksIn)) && !othersHere.some((row) => row.kind === 'engine')
  useEffect(() => { if (noneForChat) setOffering(true) }, [noneForChat])
  const offered = (v) => (offering || noneForChat) && worksInChat(v.row.worksIn) && !v.row.successor
  const listed = detectedOnly ? [...foundSubs.filter((v) => !offered(v)), ...subViews.filter(offered)] : subViews
  const installable = detectedOnly ? subViews.filter((v) => inInstallGroup(v) && !offered(v)) : []
  const nothingToShow = nothingFound && listed.length === 0
  const installingBelow = panel?.kind === 'install' && !listed.some((v) => v.row.id === panel.id)
  // 첫 실행의 머리와 다음 칸이 읽는다 - 다 찾아봤는가(못 읽은 표도 끝난 것이다), 로그인을 아직 확인하는 줄이 있는가, 찾은 수, 쓸 수 있는 수(로그인했거나 에이전트로 만든 로컬 모델)
  const settled = scanned || catalogPhase === 'unknown'
  const checkingLogin = foundSubs.some(({ row, status }) => row.agentId && (status === undefined || status?.uniqueness_verified === false || status?.checking === true))
  const foundCount = foundSubs.length + othersHere.length + moreFound.length + localModels.length
  const readyCount = foundSubs.filter(({ view }) => view.state === 'connected').length
    + localModels.filter((model) => madeLocally.some((agent) => isModelOf(model, agent))).length
  useEffect(() => { onSummary?.({ settled, checking: checkingLogin, found: foundCount, ready: readyCount }) },
    [onSummary, settled, checkingLogin, foundCount, readyCount])
  // 그 공급자로 도는 에이전트의 타일 - 누르면 그 에이전트의 상세다. `problem` - 고칠 것이 남은 에이전트의 낱말(이름 아래에 선다)
  const agentTile = (agent, { name = cardName(agent), problem = '', testId } = {}) => (
    <EquipmentTile key={agent.id} item={{ key: agent.id, name, face: <AgentAvatar agent={agent} size={TILE} harness={false} /> }} problem={problem ? { tone: 'warn', word: problem } : null}
      onClick={onOpenAgent ? () => onOpenAgent(agent.id) : null} data-testid={testId} />
  )
  const specialized = (match) => (roster || []).filter((agent) => isSpecialized(agent) && match(agent)).map((agent) => agentTile(agent, { testId: `connect-agent-${agent.id}` }))
  const agentsRow = (tiles) => tiles.length > 0 && <EquipmentGroup key="agents" faces title="Agents" testId="connect-agents">{tiles}</EquipmentGroup>
  // `accounts` - `usageLines` 가 받는 꼴. 켜 둔 계정은 하나도 버리지 않는다. 계정이 여럿이면(꺼 둔 것도 센다) 저마다의 이름이 선다
  const usageRow = (accounts) => {
    const lines = usageLines(accounts, usage.data, Date.now(), { at: usage.at || null })
    return lines.length > 0 && (
      <BoardRow key="usage" title="Usage" testId="connect-usage">
        {lines.map(({ id, title, windows, stale, fromLastOk, label, reason, note, problem, tip }) => (
          <div key={id} className="equip-limits" data-agent-id={id} data-testid={`connect-usage-${id}`}>
            {accounts.length > 1 && <h3 className="text-xs text-mut"><PrivateInline text={title} /></h3>}
            {windows.length > 0 ? (
              <>
                <LimitLines windows={windows} stale={stale} />
                {fromLastOk && note && (
                  <div className="text-xs text-dim" title={tip || undefined} data-testid={`connect-usage-age-${id}`}>{note}</div>
                )}
              </>
            ) : (
              <div className="flex flex-wrap items-baseline gap-x-2 text-xs" data-testid={`connect-usage-state-${id}`}>
                <span className={problem && problem.kind !== 'unavailable' ? 'font-medium text-warn' : problem ? 'text-err' : 'text-dim'}
                  title={tip || undefined}>{label}</span>
                {problem?.kind === 'limit-reached' && reason && <span className="tabular-nums text-dim">{reason}</span>}
              </div>
            )}
          </div>
        ))}
      </BoardRow>
    )
  }
  // 이 PC 의 모델(D768) - 스위치는 Chat 의 모델 목록에 이 PC 의 모델을 넣고 뺀다. 이 모델로 만든 에이전트 · 도구는 꺼져도 돈다
  const localEngine = engineOnlyAgents(enginesData).find((engine) => engine.instanceId === LOCAL_ENGINE) || null
  const localEntry = () => {
    const row = localEngine && { kind: 'engine', id: LOCAL_ENGINE, engine: localEngine }
    const servers = serverNames(local.data)
    const on = localEngine?.useInChat === true
    const flip = row && { on, label: `${on ? 'Turn off' : 'Turn on'} local models in Chat`, testId: 'connect-local-switch', set: (next) => toggleEngine(row, next) }
    return {
      id: 'local', group: 'local', listed: ready && Boolean(servers || madeLocally.length || on), name: 'Local models', blurb: 'Ollama, LM Studio, llama.cpp and vLLM',
      logo: (size) => <ConnectLogo icon={IconServer} size={size} />, brief: { word: servers || (local.data === null && local.loading ? 'Checking' : onOpenLabs ? 'No models yet' : 'Not running'), tone: servers ? 'ok' : null, calm: true }, flip,
      pane: (back) => (
        <LocalModelsConnect local={local} agents={madeLocally} flip={flip} problem={row && errLine(otherPanelId(row))} onMakeAgent={onMakeAgent} onOpenLabs={onOpenLabs} onOpenAgent={onOpenAgent} onToast={setToast}
          onChatSettings={row && (() => setChatSettings({ instanceId: LOCAL_ENGINE, title: 'Local models' }))} {...back} />
      ),
    }
  }
  const subscriptionEntry = (found) => {
    if (oneList(found.row)) return accountsEntry(found)
    const { row, status, view, brief, state, detected, accounts } = found
    // 엔진의 드라이버가 없는 CLI(Kimi · Copilot …)는 이어져도 Chat 의 공급자 탭에 없다 - 그 까닭을 둘째 글이 말한다(D705 전에는 Chat 의 Agents 탭이 말했다)
    const teamsOnly = view.state === 'connected' ? teamsOnlyLine(enginesData, row.agentId, row.worksIn === 'terminal') : null
    const modelDisabled = status?.readiness?.reason_code === 'model_disabled'
    const review = needsReview(row.agentId)
    const id = `sub-${row.id}`
    const testId = `connect-${id}`
    // 키로 도는 줄 - 키의 자리와 메뉴, 그 키로 도는 에이전트가 이 상세에 든다. 깔렸고 키도 있는데 시작할 수 없으면(맞는 Node 가 없다, 엔진이 해 보니 시작하지 못했다 …) 그 까닭이 선다.
    // 하나만 잇는 창에서는 창이 말한다
    const key = keyOfRow(row)
    const stuck = (row.key && row.agentId && view.on !== false && !only && chatOf(row.agentId)) || null
    const problem = ['cannot_start', 'engine_outdated'].includes(stuck?.agent.refusal?.code) ? stuck.agent.refusal.message : startProblem(stuck || {})
    const keySource = key?.configured ? keySourceText(key, storage?.backend, { short: true }) : ''
    // 줄 꼴(첫 실행)에는 갈아타기의 상세가 없어 그 한 줄이 둘째 글이고, 단추는 다른 할 일이 없을 때 그 줄의 것이다
    const moved = !panes && row.successor ? switchLine(row) : null
    // 들인 등록의 로그인을 아직 읽는 동안에도 누른 단추는 도는 채로 서 있다 - 로그인 카드가 그 뒤를 잇는다
    const left = subscriptionNext(row, view)
    const step = subscriptionAction(row, left) || (moved?.step === 'switch' && stepButton(row, `${testId}-switch-to`, moved, () => takeSwitchStep(row, 'switch')))
      || (!panes && adding === row.id && stepButton(row, testId, { kind: 'signin', label: 'Sign in' })) || null
    const next = inCard(row, view.state !== 'not-installed', step)
    const acctUsage = view.state === 'connected' ? usageAccountOf(row.agentId) : null
    const block = acctUsage ? accountBlockProblem(acctUsage) : null
    const blockTip = block ? [block.hint, block.reason].filter(Boolean).join(' · ') : ''
    const blockVendor = acctUsage?.vendor || row.harness || row.id
    const blockBillingHref = block && (block.kind === 'plan-inactive' || block.kind === 'refused') ? billingUrl(blockVendor) : null
    const blockAction = !block ? null : blockBillingHref ? (
      <a href={blockBillingHref} target="_blank" rel="noopener noreferrer"
        className={panes ? 'btn-primary btn-sm' : 'btn-secondary btn-sm'}
        title="Open this provider's billing settings in your browser"
        data-testid={`${testId}-action`}
        onClick={(e) => openExternalBilling(blockVendor, e)}>Open billing</a>
    ) : (block.kind === 'login-expired' || block.kind === 'refused') && !commandRuns(row) ? (
      <Button variant={panes ? 'primary' : 'secondary'} size="sm" onClick={() => signIn(row)} data-testid={`${testId}-action`}>Sign in again</Button>
    ) : null
    return {
      id, group: 'subs', testId, listed: Boolean(row.successor) || (detected && view.state !== 'not-installed') || key?.configured === true, agentId: row.agentId, name: row.name, blurb: row.blurb, where: worksInText(row.worksIn),
      brief: problem ? { word: "Can't start", tone: 'warn', calm: false } : block ? { word: block.label, tone: 'warn', calm: false } : brief, off: view.on === false,
      logo: (size) => <ConnectLogo harness={row.harness} service={row.id} size={size} />,
      metaPrefix: !moved && block ? { text: block.label, tone: 'warn', title: blockTip } : null,
      meta: moved?.title || [modelDisabled ? 'Model disabled' : '', view.meta, teamsOnly?.text, !panes && view.state === 'not-installed' && row.worksIn !== 'chat' && worksInText(row.worksIn)].filter(Boolean).join(' · '),
      about: view.state === 'connected' ? '' : row.blurb,
      state: { tone: problem || block ? 'warn' : state.tone, lines: [...(problem ? ["Can't start"] : block ? [block.label] : []), ...state.lines, panes && keySource, teamsOnly?.text].filter(Boolean) },
      flip: view.on === null ? null : { on: view.on, busy: switching.has(row.id), label: switchLabel(row.name, view.on), testId: `${testId}-switch`,
        set: (next) => { noteFlip(row.agentId); setProviderOn(row, next).then((ok) => { if (!ok && panes) show(id) }) } },
      action: review && onOpenAgent ? (
        <Button variant={panes ? 'primary' : 'secondary'} size="sm" onClick={() => onOpenAgent(row.agentId)} title={REVIEW_TITLE} data-testid={`${testId}-review`}>Review</Button>
      ) : next ? null : step || blockAction,
      menu: panes ? [...(subscriptionMenu(row, view) || []), ...((key && keyMenu(key)) || [])] : null,
      links: settingsLinks(row.agentId, row.name, testId),
      left, reading: view.state === 'checking' || Boolean(row.key && keys === null),
      start: view.action?.kind === 'install' ? () => openPanel({ kind: 'install', id: row.id }) : null,
      body: (
        <>
          {errLine(row.id)}
          {problem && <Notice tone="warn" surface="plain" title={problem} testId={`${testId}-problem`}
            action={{ label: 'Check again', testId: `${testId}-check`, onClick: () => api.agentStatus(row.agentId, true).catch(() => {}).then(refreshChatEngines) }} />}
          {panes && switchRow(row, view)}
          {keyPanel(key, row)}
          {panel?.kind !== 'account' && !(panes && panel?.kind === 'switch') && (!panel?.agentId || panel.agentId === row.agentId) && subscriptionPanel(row, next)}
          {panes && view.state === 'connected' && <BillingRow agentId={row.agentId} />}
        </>
      ),
      ...(panes ? { board: [usageRow(row.agentId ? [{ id: row.agentId, title: row.name, enabled: !row.removed, state: view.state }] : []), agentsRow([...(key ? keyAgentTiles(key) : []), ...specialized((agent) => agent.harness_id === row.harness)])] }
        : { after: [...accounts.map((one) => accountLine(row, one)), accountsEnd(row, view)] }),
    }
  }
  // 계정이 한 목록으로 서는 공급자의 상세(D884) - 머리에는 공급자의 일(설치 · 갈아타기)만 있고, 로그인 · 켜기 · ⋯ 는 계정 줄의 것이다. 계정이 하나면 왼쪽 줄의 오른쪽 누름도 그 계정의 메뉴다
  const accountsEntry = ({ row, view, brief, state, detected, accounts }) => {
    const id = `sub-${row.id}`
    const testId = `connect-${id}`
    const linked = accounts.find(({ st }) => st.state === 'connected')
    const teamsOnly = linked ? teamsOnlyLine(enginesData, linked.account.id, row.worksIn === 'terminal') : null
    const lines = accounts.map((one) => accountLine(row, one, accounts.length === 1))
    const end = accountsEnd(row, view, accounts.length)
    return {
      id, group: 'subs', testId, listed: Boolean(row.successor) || (detected && view.state !== 'not-installed'), agentId: row.agentId, name: row.name, blurb: row.blurb, where: worksInText(row.worksIn),
      brief, off: accounts.length > 0 && accounts.every(({ st }) => st.on === false),
      logo: (size) => <ConnectLogo harness={row.harness} service={row.id} size={size} />,
      about: linked ? '' : row.blurb,
      state: { tone: accounts.length ? null : state.tone, lines: [...(accounts.length ? [] : state.lines), teamsOnly?.text].filter(Boolean) },
      action: view.action?.kind === 'install' ? stepButton(row, testId, view.action, () => openPanel({ kind: 'install', id: row.id })) : null,
      quick: accounts.length === 1 ? accountParts(row, accounts[0]) : null,
      start: view.action?.kind === 'install' ? () => openPanel({ kind: 'install', id: row.id }) : null,
      body: <>{errLine(row.id)}{switchRow(row, view)}{panel?.kind === 'install' && subscriptionPanel(row)}</>,
      board: [
        (lines.length > 0 || end) && <BoardRow key="accounts" title="Accounts" data-lines>{lines}{end}</BoardRow>,
        usageRow(accounts.map(({ account, st }) => ({ id: account.id, title: accountTitle(account), enabled: account.enabled, listed: true, state: st.state }))),
        agentsRow(specialized((agent) => agent.harness_id === row.harness)),
      ],
    }
  }
  const accountParts = (row, { account, status, st }) => {
    const key = `account:${account.id}`
    const name = accountName(row, account)
    return {
      name,
      flip: st.on === null ? null : { on: st.on, busy: switching.has(key), label: switchLabel(name, st.on), testId: `connect-account-${account.id}-switch`,
        set: (next) => { noteFlip(account.id); setAccountOn(row, account, next).then((ok) => { if (!ok && panes) show(`sub-${row.id}`) }) } },
      menu: accountMenu(row, account, status, name),
    }
  }
  // 계정 줄 하나 - 단추는 남은 일 하나다. `alone` - 두 칸 화면의 하나뿐인 계정이라 그 단추가 주 단추다. 쓴 만큼은 두 칸 화면이면 아래의 Usage 가, 줄 꼴이면 이 줄이 말한다
  const accountLine = (row, one, alone = false) => {
    const { account, status, st } = one
    const { name, flip, menu } = accountParts(row, one)
    const testId = `connect-account-${account.id}`
    const open = panelAccount(row)?.id === account.id
    const variant = alone && !row.successor ? 'primary' : 'secondary'
    const inChat = st.state === 'connected' && chatSignIn(account.id, name)
    const used = !panes && cardUsage(usageOf(account.id))
    const blockTip = st.block ? [st.block.hint, st.block.reason].filter(Boolean).join(' · ') : ''
    const metaPrefix = (panes || st.action) && st.block ? { text: st.block.label, tone: 'warn', title: blockTip } : null
    return (
      <ProviderRow key={`account:${account.id}`} indent={!panes} testId={testId} agentId={account.id} name={name} title={panes ? accountTitle(account) : name} meta={st.meta} metaPrefix={metaPrefix} flip={flip} menu={menu}
        action={needsReview(account.id) && onOpenAgent ? (
          <Button variant={variant} size="sm" onClick={() => onOpenAgent(account.id)} title={REVIEW_TITLE} data-testid={`${testId}-review`}>Review</Button>
        ) : inChat ? (
          <Button variant={variant} size="sm" onClick={inChat.run} data-testid={`${testId}-chat-action`}>{inChat.label}</Button>
        ) : st.action?.kind === 'billing' ? (
          <a href={st.action.url} target="_blank" rel="noopener noreferrer"
            className={variant === 'primary' ? 'btn-primary btn-sm' : 'btn-secondary btn-sm'}
            title="Open this provider's billing settings in your browser"
            data-testid={`${testId}-action`}
            onClick={(e) => openExternalBilling(st.action.vendor, e)}>{st.action.label}</a>
        ) : st.action ? !commandRuns(row) && (
          <Button variant={variant} size="sm" disabled={open} onClick={() => signInTo(row, account)} data-testid={`${testId}-action`}>{st.action.label}</Button>
        ) : used ? (
          <span className="flex items-center gap-1.5 text-xs tabular-nums text-mut" title={used.title} data-testid={`${testId}-usage`}>
            <UsageBar percent={used.percent} severity={used.severity} track="bg-line" className="w-14 max-sm:hidden" />{used.text}
          </span>
        ) : !panes && st.block && (
          <span className="text-xs font-medium text-warn" title={blockTip || undefined} data-testid={`${testId}-usage`}>{st.block.label}</span>
        )}>
        {errLine(`account:${account.id}`)}
        {open && subscriptionPanel(row)}
        {panes && st.state === 'connected' && <BillingRow agentId={account.id} framed={false} />}
      </ProviderRow>
    )
  }
  // 목록의 끝 - 계정을 더하는 한 곳이다. 이 PC 에 깔린 CLI 의 등록이 하나도 없으면 그것을 들이고, 있으면 제 폴더를 가진 계정을 하나 더 만든다(D173 - 이름 · 폴더는 서버가 고른다).
  // 어느 쪽이든 새 계정의 줄 안에서 로그인 카드가 뒤를 잇는다. ⋯ 는 폴더를 고르거나 이미 로그인된 폴더를 잇는 폼이고, 그 폼과 이미 이어진 계정이라는 안내도 이 자리다
  const accountsEnd = (row, view, count = 0) => {
    const here = row.hasAccounts || row.lines.some((account) => !account.distro)
    const first = !here && !keptCatalog && (row.installed === true || view.state === 'not-added')
    const busy = adding === row.id || addingAccount === row.id
    const stands = panes && (first || busy || row.accountsSupported)
    const notes = dupNotices.filter((n) => n.id === row.id)
    const failure = errLine(`${row.id}:add-account`)
    const form = panel?.kind === 'account' && panel.id === row.id && subscriptionPanel(row)
    if (!stands && !notes.length && !failure && !form) return null
    const add = { onClick: () => (first ? addHere(row) : quickAddAccount(row)), disabled: Boolean(adding || addingAccount || commandRuns(row)), 'aria-busy': busy || undefined, 'data-testid': `connect-sub-${row.id}-add-account` }
    const word = busy ? 'Adding…' : 'Add account'
    const label = busy ? `Adding a ${row.name} account…` : `Add a ${row.name} account`
    return (
      <div key={`${row.id}:add-account`} data-testid={`connect-sub-${row.id}-accounts`}>
        {stands && (
          <div className="flex items-center justify-between gap-2">
            {count || row.successor ? <div className="equip-list flex-1"><AddItem label={label} word={word} {...add} /></div>
              : <Button variant="primary" size="sm" aria-label={label} {...add}>{word}</Button>}
            {row.accountsSupported && !commandRuns(row) && <MoreButton label={`More ways to add a ${row.name} account`} testId={`connect-sub-${row.id}-add-more`}
              items={[{ id: 'add-account-folder', label: 'Add account with a custom folder…', testId: `connect-sub-${row.id}-add-account-folder`, onSelect: () => openPanel(accountPanel(row)) }]} />}
          </div>
        )}
        {notes.length > 0 && (
          <div className={panes ? 'px-2 pb-2' : 'px-4 pb-2.5 pl-[3.75rem]'} data-testid={`connect-sub-${row.id}-duplicate`}>
            {notes.map((n) => <Notice key={n.agentId} tone="warn" surface="plain" title={n.title} onClose={() => loginUi.dismiss(n.agentId)}>{n.detail}</Notice>)}
          </div>
        )}
        {failure}
        {form}
      </div>
    )
  }

  // 구독 표에 없는 코딩 에이전트(D862) - 깔린 것은 들일 줄이고 나머지는 타일이다. 타일을 고르면 곧바로 설치 카드가 열린다
  const moreEntry = (row) => {
    const testId = `connect-${row.id}`
    const where = worksInText(row.worksIn)
    const install = () => openPanel({ kind: 'install', id: row.id })
    const left = row.installed ? { kind: 'add', label: 'Add', run: () => addMore(row) } : { kind: 'install', label: 'Install', run: install }
    const step = stepButton(row, testId, left, left.run)
    const next = inCard(row, row.installed, step)
    return {
      id: row.id, group: row.installed ? 'others' : 'more', testId, listed: row.installed, name: row.name, where, meta: where,
      brief: { word: row.installed ? 'Installed' : 'Not installed', tone: null, calm: false },
      logo: (size) => <ConnectLogo harness={row.harness} size={size} />,
      state: { tone: null, lines: [row.installed ? 'Installed' : 'Not installed', where] },
      action: next ? null : step,
      menu: null,
      left,
      start: row.installed ? null : install,
      body: <>{errLine(row.id)}{installing(row) && installCard(row, row.name, next)}</>,
    }
  }

  // 구독의 항목이 있는 하네스 - 그 하네스로 도는 특화 에이전트는 거기에 선다(배포판이 다른 둘째 등록의 상세에 되풀이하지 않는다)
  const subHarnesses = new Set(subViews.map(({ row }) => row.harness))
  // API 에이전트는 제 키의 항목 안에 선다(두 칸 화면) - 키가 없으면 쓸 수 없는 에이전트가 목록을 채우지 않는다. 그 밖의 에이전트 · 엔진은 저마다 항목이다
  const keyOf = (row) => (panes && row.kind === 'agent' ? keyRows.find((key) => key.models.includes(row.agent.engine?.model_id))?.env || null : null)
  const otherEntry = (row) => {
    const status = row.kind === 'agent' ? statuses[row.id] : undefined
    const view = otherProviderView(row, status, enginesData)
    // 줄 이름은 바깥 표면이다 - 메일뿐인 이름은 id 로 선다(D703 `agentOuterName`, Agents 묶음의 줄과 같은 규칙)
    const name = row.kind === 'agent' ? agentOuterName(displayName(row.agent.name), row.id) : agentOuterName(row.engine.name, row.id)
    const testId = `connect-other-${row.kind}-${row.id}`
    const brief = otherProviderWord(row, status, enginesData)
    const links = row.kind === 'agent' ? settingsLinks(row.id, name, testId) : [
      { id: 'chat-settings', label: 'Chat settings', testId: `${testId}-chat-settings`, onSelect: () => setChatSettings({ instanceId: row.id, title: name }) },
      onOpenEngine && { id: 'agent-page', label: 'Agent page', testId: `${testId}-open`, onSelect: () => onOpenEngine(row.id) },
    ].filter(Boolean)
    return {
      id: `other-${row.kind}-${row.id}`, group: 'others', testId, listed: true, agentId: row.kind === 'agent' ? row.id : null, name, brief,
      off: view.on === false || row.agent?.enabled === false,
      logo: (size) => (row.kind === 'agent' ? <AgentAvatar agent={row.agent} size={size} /> : <AgentAvatar agentRef={engineLogoRef(row.engine)} size={size} />),
      meta: view.meta,
      state: otherProviderFacts(row, status, enginesData),
      flip: view.on === null ? null : { on: view.on, label: `${view.on ? 'Turn off' : 'Turn on'} ${name} in Chat`, testId: `${testId}-switch`, set: (next) => toggleEngine(row, next) },
      action: row.kind === 'agent' && needsReview(row.id) && onOpenAgent ? (
        <Button variant={panes ? 'primary' : 'secondary'} size="sm" onClick={() => onOpenAgent(row.id)} title={REVIEW_TITLE} data-testid={`${testId}-review`}>Review</Button>
      ) : null,
      menu: otherMenu(row, name, panes ? [] : links),
      board: panes && row.kind === 'agent' ? [usageRow([{ id: row.id, title: name, enabled: row.agent.enabled !== false, state: status?.logged_in === false ? 'signed-out' : null }]), agentsRow(specialized((agent) => row.agent.harness_id && agent.harness_id === row.agent.harness_id && !subHarnesses.has(agent.harness_id)))] : null,
      links,
      body: (
        <>
          {errLine(otherPanelId(row))}
          {panel?.kind === 'signin' && panel.id === otherPanelId(row) && signInCard(row.id, name, name)}
        </>
      ),
    }
  }

  // 그 키로 도는 에이전트 - 키의 모델을 쓰는 기반 에이전트가 앞이고, 그 모델로 지은 특화 에이전트가 뒤다
  const keyAgents = (row) => others.filter((other) => keyOf(other) === row.env).map((other) => ({ ...otherEntry(other), agent: other.agent }))
  const keyAgentTiles = (row, agents = keyAgents(row)) => [
    ...agents.map((entry) => agentTile(entry.agent, { name: entry.name, testId: `${entry.testId}-open`,
      problem: needsReview(entry.agentId) ? 'Needs review' : entry.brief.tone === 'warn' || entry.off ? entry.brief.word : '' })),
    ...specialized((agent) => row.models.includes(agent.engine?.model_id)),
  ]
  const keyEntry = (row) => {
    const open = panel?.kind === 'key' && panel.id === row.env
    const agents = keyAgents(row)
    const trouble = agents.find((entry) => entry.brief.tone === 'warn')
    // 저장했지만 쓰는 에이전트가 없는 키 - 남은 일이 에이전트 만들기 하나라 ⋯ 에서 꺼내 상세의 단추로 세운다
    const unused = panes && row.configured && agents.length === 0 && roster !== null && supportsAgentNextStep(row)
    const source = row.configured ? keySourceText(row, storage?.backend, { short: true }) : ''
    return {
      id: `key-${row.env}`, group: 'keys', testId: `connect-key-${row.env}`, listed: row.configured, name: row.label, blurb: row.blurb,
      brief: trouble ? trouble.brief : keyWord(),
      logo: (size) => <ApiKeyLogo row={row} size={size} />,
      meta: source || row.blurb,
      about: row.configured ? '' : row.blurb,
      state: { tone: null, lines: [source].filter(Boolean) },
      action: !row.configured && !open ? (
        <Button variant={panes ? 'primary' : 'secondary'} size="sm" onClick={() => openKeyPanel(row.env, 'edit')} data-testid={`connect-key-${row.env}-pill`}>Add key</Button>
      ) : unused && !open ? (
        <Button variant="primary" size="sm" onClick={() => openKeyPanel(row.env, 'next', { justSaved: false })} data-testid={`connect-key-${row.env}-make-agent`}>Make agent</Button>
      ) : null,
      menu: keyMenu(row, unused),
      start: () => openKeyPanel(row.env, 'edit'),
      body: keyPanel(row, SUBSCRIPTIONS.find((sub) => sub.key === row.env)),
      ...(panes ? { board: [agentsRow(keyAgentTiles(row, agents))] } : { after: agents.flatMap(entryRows) }),
    }
  }

  // 클라우드 봇의 상세 - 이 PC 가 열려 있는가, 봇에게 넘기는 단추와 단계, 열쇠. 이 PC 가 게이트웨이의 호스트면(원격 주소가 이 PC 의 것) 봇은 이 PC 로 바로 오므로 첫 줄이 없다
  const botEntry = (row) => {
    const testId = `connect-bot-${row.id}`
    const oauth = row.auth === 'oauth'
    const pill = botPill(row)
    const keyed = Boolean(row.key?.issued_at)
    const contactAt = latestContact(
      botCanCall(row) ? conns?.contacts?.[row.connection] : null,
      row.id !== 'other' && !String(row.id).startsWith('conn:') ? matchingCallerContact(row.id, links?.callers) : null,
    )
    const checking = <span className="status-text">Checking</span>
    const detailLines = [botDetail(row), contactAt ? contactWord(contactAt) : (!oauth && row.state === 'connected' ? contactWord(null) : null)].filter(Boolean)
    return {
      id: `bot-${row.id}`, group: 'bots', testId, listed: botLinked(row), name: row.name, blurb: row.blurb, logo: (size) => <BotLogo row={row} size={size} />, brief: botWord(row),
      about: botLinked(row) ? '' : row.blurb,
      state: { tone: contactAt ? 'ok' : null, lines: detailLines },
      action: oauth ? null : pill.kind === 'checking' ? checking : (
        <Button variant="secondary" size="sm" onClick={() => setBot(row.id)} aria-label={`${pill.kind === 'connected' ? 'Manage' : 'Connect'} ${row.name}`}
          data-testid={`${testId}-pill`}>{pill.kind === 'connected' ? 'Manage' : 'Connect'}</Button>
      ),
      // 연결 목록을 읽기 전에는 원격 주소가 이 PC 의 것인지 모른다 - 옛 주소를 복사하게 두지 않는다
      board: !oauth ? null : pill.kind === 'checking' ? [<div key="checking" className="px-4 py-3">{checking}</div>] : [
        !remote.configured && <ThisComputer key="computer" />,
        <div key="oauth" className="provider-steps"><BotOAuth row={row} remote={conns?.remote_mcp} contactAt={contactAt} onCheck={loadConns} /></div>,
        // 새 열쇠는 이 PC 가 게이트웨이일 때만 만들 수 있다 - 그 밖의 PC 에는 눌러도 막히는 줄을 세우지 않는다
        (keyed || (row.id === 'other' && remote.configured)) && (
          <div key="key" className="settings-row">
            <div className="settings-row-text">
              <div className="settings-row-title">Connection key</div>
              <div className="settings-row-desc">{keyed ? botDetail({ ...row, state: 'connected' }) : "For apps that can't sign in with OAuth"}</div>
            </div>
            <Button variant="secondary" size="sm" onClick={() => setBot(row.id)} aria-label={keyed ? `Manage the ${row.name} key` : 'Create a connection key'}
              data-testid={`${testId}-pill`}>{keyed ? 'Manage' : 'Create key'}</Button>
          </div>
        ),
      ],
    }
  }
  // 이 PC 를 쓴 원격 봇(PC Home, D754) - 권한 · 폴더 · 활동은 Agent Hub 의 그 페이지에 있다
  const callers = has('bots') ? pcHomeCallerEntries(links?.callers) : []
  const callerEntry = (entry) => {
    const { id, name, logo } = { id: entry.pcCaller.id, name: entry.card.name, logo: entry.card.logo }
    const seen = entry.pcCaller.last_seen_at
    const word = contactWord(seen)
    const tone = seen ? 'ok' : 'idle'
    return {
      id: `caller-${id}`, group: 'bots', testId: `connect-caller-${id}`, listed: true, name, logo: (size) => (entry.card.picture ? <PersonalFace entry={entry} size={size} /> : <ConnectLogo service={logo} size={size} />),
      brief: { word, tone, calm: Boolean(seen) },
      state: { tone, lines: ['Works on this computer', personalAccountSubtitle(entry, null, callers), word].filter(Boolean) },
      links: onOpenPersonal ? [{ id: 'agent-page', label: 'Permissions and activity', testId: `connect-caller-${id}-open`, onSelect: () => onOpenPersonal(entry.key) }] : [],
    }
  }

  // 하나만 잇는 창(`only`)의 줄 - 구독 표에 없는 것은 들인 뒤 Other providers 의 줄이 잇는다. 카드에서 누른 걸음은 창이 곧바로 시작하고, 그 뒤로는 키 칸 · 켜기 · 들이기까지만 스스로 잇는다 -
  // 설치와 로그인은 늘 사람이 누른 것만 한다(D699 1). 다 읽고도 세울 줄이 없으면 여기서 할 일도 없다 - 빈 창으로 두지 않고 서버에 묻게 한다
  const solo = !only ? null : subViews.length ? subscriptionEntry(subViews[0]) : more.length ? moreEntry(more[0]) : others.length ? otherEntry(others[0]) : null
  const soloWaits = (solo ? solo.reading : catalog === null) || roster === null || adding !== null || switching.size > 0 || (panel !== null && !(panel.kind === 'install' && panel.done))
  const soloLeft = soloWaits ? null : solo?.left
  const soloReady = !soloWaits && !soloLeft
  useEffect(() => { onReady?.(soloReady) }, [soloReady])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const kind = soloLeft && stepName(soloLeft.kind)
    if (!kind || !(kind === only.step || ['key', 'turn-on', 'add'].includes(kind)) || begun.current.has(kind)) return
    begun.current.add(kind)
    soloLeft.run()
  }, [solo?.id, soloLeft?.kind])  // eslint-disable-line react-hooks/exhaustive-deps

  const { status } = useAccessStatus()
  const canManageDecisions = localDecisions(status)
  const decisions = !panes && has('keys') && parts.length === 1
  const keyEntries = has('keys') ? keyRows.filter((row) => !coveredBy(row.env) && !(decisions && row.decision)).map(keyEntry) : []
  const decisionRows = decisions ? keyRows.filter((row) => row.decision).sort((a, b) => a.order - b.order) : []
  // 왼쪽 목록의 묶음 - [읽었는가, 항목들]. 아직 읽지 못한 묶음의 앞까지만 세워, 읽는 동안 줄이 늘 아래로만 는다. 못 읽은 묶음은 위의 오류가 말하고 목록은 이어진다.
  // 이미 들인 구독은 설치 표를 기다리지 않는다(잠든 WSL 배포판까지 훑는 표는 몇 초가 걸린다) - 그 등록의 상태가 깔렸는지를 말한다. 표를 읽으면 깔려만 있는 것이 그 아래에 선다
  const tableRead = catalog !== null || catalogPhase === 'unknown'
  const addedRead = tableRead || (roster !== null && subViews.every(({ row }) => (row.agentId ? row.lines.slice(0, 1) : row.lines).every(({ id }) => statuses[id] !== undefined)))
  const groups = !panes ? [] : [
    [addedRead, subViews.filter(({ row }) => isAdded(row)).map(subscriptionEntry)],
    [tableRead, subViews.filter(({ row }) => !isAdded(row)).map(subscriptionEntry)],
    [!has('keys') || keys !== null || Boolean(keysErr), keyEntries],
    [!has('bots') || conns !== null || Boolean(connsErr), has('bots')
      ? [...bots.filter((row) => !(row.id.startsWith('conn:') && row.service === 'hermes')).map(botEntry), ...callers.map(callerEntry)] : []],
    [!showOthers || (!othersWait && localRead && (roster !== null || Boolean(rosterErr))), others.filter((row) => !keyOf(row)).map(otherEntry)],
    [tableRead, more.map(moreEntry)],
  ]
  const unread = groups.findIndex(([read]) => !read)
  const ready = unread < 0
  const entries = (ready ? groups : groups.slice(0, unread)).flatMap(([, list]) => list)
  if (panes && has('local')) entries.push(localEntry())
  // 제 줄이 없는 키(`coveredBy`)를 고른 화면은 그 키가 든 줄을 본다
  const covering = pane.id?.startsWith?.('key-') ? coveredBy(pane.id.slice(4)) : null
  const wanted = covering ? `sub-${covering.id}` : pane.id
  const current = wanted === ADD || wanted === ADVANCED || entries.some((entry) => entry.id === wanted) ? wanted : entries.find((entry) => entry.listed)?.id ?? (ready ? ADD : null)
  // 열린 칸의 상세 - 다른 것을 보는 동안에도 숨긴 채 남아, 도는 로그인 · 설치와 쓰던 키를 잃지 않는다
  const ownerOf = (open) => {
    if (!open) return null
    if (open.kind === 'key') return coveredBy(open.id) ? `sub-${coveredBy(open.id).id}` : `key-${open.id}`
    if (open.id.startsWith('more-')) return open.id
    const other = others.find((row) => otherPanelId(row) === open.id)
    if (!other) return `sub-${open.id}`
    return keyOf(other) ? ownerOf({ kind: 'key', id: keyOf(other) }) : `other-${other.kind}-${other.id}`
  }
  // 타일을 고르면 첫 단계가 곧바로 열린다. 다른 상세에 쓰던 글을 지키기로 했으면(미저장 확인의 취소) 그 상세로 돌아간다
  const pick = async (id) => {
    const from = ownerOf(panel)
    show(id)
    const entry = entries.find((item) => item.id === id)
    if (entry?.start && !entry.listed && from !== id && !(await entry.start()) && from) show(from)
  }
  const failed = (id, line, detail, onRetry) => (
    <ErrorState key={id} title={line} detail={detail && <PrivateInline text={detail} />} onRetry={onRetry} surface={panes ? 'strip' : 'plain'} testId={`connect-${id}-error`} />
  )
  const catalogFailed = catalogErr && failed('catalog', catalogErr.line, catalogErr.detail, () => loadCatalog(true))
  // 못 읽은 것이 하나면 그 까닭 그대로, 둘 이상이면 한 줄로 모으고 Retry 하나가 모두 다시 읽는다(서버가 잠깐 멈추면 함께 실패한다)
  const failures = [
    catalogErr && { id: 'catalog', line: catalogErr.line, detail: catalogErr.detail, retry: () => loadCatalog(true) },
    keysErr && { id: 'keys', line: keysErr, detail: '', retry: loadKeys },
    connsErr && { id: 'bots', line: connsErr, detail: '', retry: loadConns },
  ].filter(Boolean)
  return (
    <section className={detectedOnly || only ? 'flex flex-col gap-2' : panes ? 'flex min-h-0 flex-1 flex-col' : 'flex flex-col gap-7'} data-testid={testId} aria-label={title || undefined}>
      {title && (
        <div className="space-y-0.5">
          <h2 className="section-title">{title}</h2>
          {description && <p className="text-xs text-dim">{description}</p>}
        </div>
      )}

      {panes && orphans.total > 0 && (
        <Notice
          tone="warn"
          surface="strip"
          title={orphanNoticeTitle(orphans.counts, orphans.total)}
          testId="connect-orphan-notice"
          action={{ label: 'Review', onClick: () => setDepDialog({ mode: 'orphans' }), testId: 'connect-orphan-review' }}
        >
          Reassign items that point to a removed account.
        </Notice>
      )}
      {panes && (
        <>
          {failures.length > 1 ? (
            <ErrorState surface="strip" title="Some providers couldn't be loaded" detail={failures.map((failure) => failure.line).join('\n')} testId="connect-load-error"
              onRetry={() => failures.forEach((failure) => failure.retry())} />
          ) : failures.map((failure) => failed(failure.id, failure.line, failure.detail, failure.retry))}
          <ProviderPanes entries={entries} advanced={advanced} ready={ready} current={current} keep={[ownerOf(panel)]} onPick={pick}
            view={pane.view || (entries.some((entry) => entry.listed) || !ready ? 'list' : 'detail')} onBack={() => setPane({ id: current, view: 'list' })} />
        </>
      )}

      {only && (
        <Section testId="connect-only">
          {catalogFailed}
          {solo ? entryRows({ ...solo, menu: null, flip: null, after: null }) : catalogPhase === 'checking' && (
            <div className="px-4 py-3"><ActivityIndicator label="Checking this computer" live className="text-sm text-dim" /></div>
          )}
        </Section>
      )}

      {detectedOnly && (
        <>
          {(catalog === null || catalogErr || listed.length > 0) && (
            <Section testId="connect-subscriptions">
              {catalogFailed}
              {catalog === null && catalogPhase === 'checking' && (
                <div className="px-4 py-3"><ActivityIndicator label="Looking for agents" live className="text-sm text-dim" /></div>
              )}
              {listed.map(subscriptionEntry).flatMap(firstRunRows)}
            </Section>
          )}
          {othersHere.length + moreFound.length > 0 && !othersWait && <Section testId="connect-others">{[...othersHere.map(otherEntry), ...moreFound.map(moreEntry)].flatMap(firstRunRows)}</Section>}
          {has('local') && <LocalModelsFirstRun models={local.models} agents={madeLocally} onToast={setToast} onChanged={onCatalogChanged} />}
          {nothingToShow && <p className="py-1.5 text-sm text-dim" data-testid={`${testId}-empty`}>No agents found on this computer.</p>}
          {scanned && installable.length + more.length > moreFound.length && (
            <details className="group/more" data-testid="connect-install"
              open={nothingToShow || installingBelow || moreAgentsOpen}
              onToggle={(e) => { if (!nothingToShow && !installingBelow) setMoreAgentsOpen(e.currentTarget.open) }}>
              <Shown when={!nothingToShow}>
                <summary className={nothingToShow ? 'hidden' : 'section-title cursor-pointer select-none list-none [&::-webkit-details-marker]:hidden'}>
                  {!nothingToShow && <><IconChevronRight size={14} className="text-mut transition-transform group-open/more:rotate-90" />More agents</>}
                </summary>
              </Shown>
              <div className="settings-group">{[...installable.map(subscriptionEntry), ...more.filter(installing).map(moreEntry)].flatMap(firstRunRows)}</div>
              {moreTiles.length > 0 && <TileGroup inRows id="more" entries={moreTiles.map(moreEntry)} onPick={(id) => openPanel({ kind: 'install', id })} />}
            </details>
          )}
        </>
      )}

      {decisions && keys && !keysErr && (
        <Section title="Decision APIs" testId="decision-apis">
          {decisionRows.map((row) => {
            const { decision, decisionConfigured } = row
            const name = decision.destination
            const open = panel?.kind === 'key' && panel.id === row.env
            const saved = <span className="text-xs text-mut">{decisionConfigured ? 'Key saved' : 'No key'}</span>
            return (
              <ProviderRow key={row.env} name={name} testId={`connect-key-${row.env}`}
                logo={<ApiKeyLogo row={row} size={28} />}
                menu={canManageDecisions && decisionConfigured ? keyMenu(row) : null}
                action={decisionConfigured || !canManageDecisions ? saved : !open && (
                  <Button size="sm" onClick={() => openKeyPanel(row.env, 'edit')} data-testid={`connect-key-${row.env}-pill`}>Add key</Button>
                )}>
                {canManageDecisions && keyPanel({ ...row, label: name })}
              </ProviderRow>
            )
          })}
          {decisionRows.length ? <DecisionLimit local={canManageDecisions} /> : <div className="settings-row text-sm text-mut">Unavailable on this server</div>}
        </Section>
      )}

      {/* API 키만 그리는 자리(Settings › API keys)는 절 머리가 같은 이름이라 묶음 제목을 되풀이하지 않는다 */}
      {!panes && has('keys') && (
        <Section title={parts.length === 1 ? null : 'API keys'} testId="connect-api-keys" error={keysErr} onRetry={loadKeys}>
          {keys === null && !keysErr && <div className="px-4 py-3"><ActivityIndicator label="Loading" className="text-sm text-dim" /></div>}
          {keyEntries.flatMap(entryRows)}
          {keys !== null && keyRows.length === 0 && <div className="px-4 py-3 text-sm text-dim">No API keys are used by your models</div>}
        </Section>
      )}

      {has('remote') && <RemoteOAuth remote={conns?.remote_mcp} onChanged={loadConns} />}
      {has('remote') && <McpQuickConnectApps remote={conns?.remote_mcp} />}

      {openBot && (
        <BotConnect key={openBot.id} row={openBot} remote={conns?.remote_mcp || remote} connections={conns?.connections || []} onClose={() => setBot(null)}
          onChanged={loadConns} onOpenRow={(id) => { setBot(id); show(`bot-${id}`) }} />
      )}
      {chatTarget?.engine && (
        <EngineSetupDialog instanceId={chatTarget.engine.instanceId} title={chatSettings.title} engine={chatTarget.engine} listing={enginesOf(enginesData)}
          locked={chatSwitch?.locked} why={chatSwitch?.locked ? chatSwitch.why : ''} refusal={chatRefusal}
          onSetup={canOpenChatSetup ? openChatSetup : null} onClose={() => setChatSettings(null)} />
      )}
      {depDialog && (
        <AccountDependencyDialog
          mode={depDialog.mode}
          accountId={depDialog.accountId}
          accountName={depDialog.accountName}
          target={depDialog.target}
          onClose={() => setDepDialog(null)}
          onConfirmRemove={depDialog.onConfirmRemove}
          onCompleted={({ rebound, removed }) => {
            if (!removed) {
              setToast(depDialog.target ? `Moved ${rebound} ${rebound === 1 ? 'item' : 'items'} to ${depDialog.target.name}` : 'Account assignments updated')
              catalogChanged().catch(() => {})
            }
          }}
        />
      )}
      <Toast message={duplicateToasts.length ? (visible ? duplicateToasts[0].toast : null) : toast}
        onClose={() => duplicateToasts.length ? loginUi.dismiss(duplicateToasts[0].agentId) : setToast(null)} />
      {askEl}
    </section>
  )
}
