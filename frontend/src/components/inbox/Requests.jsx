// Inbox 의 `Needs you`(D900) - 사람의 답을 기다리는 것을 모두 읽어 목록의 줄로 세우고(`useRequests`), 고른 줄의 카드 하나만 오른쪽에 세운다(`RequestCard`).
// 줄의 말은 lib/needsYou.js 가, 카드와 결정은 종류마다의 파일이 맡는다. 세 확장(Del 의 계획 · 조직 메시지 · 잠근 기억)은 슬롯의 `inbox` 로 온다 -
// 없는 판(공개판)에는 줄도 읽기도 없다. 슬롯은 앱 수명 동안 그대로라 훅의 수가 바뀌지 않는다.
import { AccessOffer, useAccessOffer } from '../../features/agent-hub/AssistantAccess.jsx'
import InboxHandoffCards, { useInboxHandoffRows } from '../../features/agent-handoff/InboxHandoffCards.jsx'
import { AssistantPicture } from '../../features/agent-hub/PersonalLogo.jsx'
import { WorkItem } from '../../features/assistant-work/ThreadWork.jsx'
import { needsPaste } from '../../lib/assistantWork.js'
import BotChats from '../../features/bot-chats/BotChats.jsx'
import { needsApproval } from '../../features/bot-chats/botChats.js'
import { useBotChats } from '../../features/bot-chats/useBotChats.js'
import { InboxConnectCards, useInboxConnectRows } from '../../features/marketplace/connect/ConnectCards.jsx'
import { useAppsById } from '../../features/marketplace/useApps.js'
import { waitingRows } from '../../lib/agentsWaiting.js'
import { useAwayWaiting } from '../../lib/awayWaiting.js'
import { agentNameOf } from '../../lib/chatStatus.js'
import { extensionSlot } from '../../lib/extensions.js'
import { humanizeId } from '../../lib/format.js'
import { refreshAssistantWork, useAssistantWork, useLiveActivity, useLiveEngineRequests, useLiveHandoffTakeovers, useLiveHardStops, useLiveInboxCounts, useLiveOpenCards, useLiveRegistry, useLiveSetupRequests, useLiveSpend, useLiveVerificationBaselines,
  useRoutineDecisions, useStartApprovals, useWakeAlerts } from '../../lib/liveData.js'
import { NEEDS, needRows } from '../../lib/needsYou.js'
import { listAvatars } from '../../lib/operatedChat.js'
import { isStartApproval } from '../../lib/startApproval.js'
import { verificationBaselineRows } from '../../lib/verificationBaseline.js'
import { costBuckets, hardStopRows, openCardRows, routineSetupRows, wakeCardRows } from '../../lib/waitingDecisions.js'
import AgentQuestions from './AgentQuestions.jsx'
import AgentsWaiting from './AgentsWaiting.jsx'
import AwayChatCard from './AwayChatCard.jsx'
import CostApprovals, { CostBudgets } from './CostApprovals.jsx'
import HandoffTakeoverCards from './HandoffTakeoverCards.jsx'
import HardStopApprovals from './HardStopApprovals.jsx'
import OpenCards from './OpenCards.jsx'
import RequestedTask from './RequestedTask.jsx'
import RoutineRequests, { AwayRoutineRequests } from './RoutineRequests.jsx'
import RunRequestCard, { isRunRequest } from './RunRequestCard.jsx'
import RoutineQuestion from './RoutineQuestion.jsx'
import { StartApprovalCard } from './StartApproval.jsx'
import VerificationBaselineApprovals from './VerificationBaselineApprovals.jsx'
import WakeCards from './WakeCards.jsx'

const NONE = Object.freeze([])
const ABSENT = Object.freeze({ rows: NONE, loaded: true, error: null })
const absent = () => ABSENT
const { useRows: usePlans = absent, Section: Plans = null, need: plan } = extensionSlot('assistant')?.inbox || {}
const { useRows: useMessages = absent, Section: Messages = null, need: message } = extensionSlot('team').inbox || {}
const { useRows: useMemories = absent, Section: Memories = null, need: memory } = extensionSlot('people').inbox || {}
const access = { id: () => 'connected', row: () => ({ title: 'Give assistants full access?', who: 'Personal agents', act: 'Choose', face: { icon: 'guard' } }) }
const SPECS = { ...NEEDS, plan, message, memory, access }

/** 이미 허락했고 자리가 나기를 기다리는 일(`requested` 인데 승인은 `approved`)은 사람이 할 일이 없다 */
const undecided = (task) => task.status === 'requested' && task.approval?.state !== 'approved'

/** `live` 는 `useLiveInbox` 의 값이다. `rows`(줄 - 사람이 할 일이 끝난 카드는 `open` 이 거짓이다) · `quiet`(답할 것이 아닌 줄) · `runs`(팀 실행 요청 가운데 읽은 수와 전체) ·
 *  `approvals`(승인 카드를 열 수 있는 Task 의 id) · `settled`(다 읽었고 실패가 없다) · `reload` · `read`(카드가 쓰는 읽기) */
export function useRequests(active, live) {
  const pendingAccess = useAccessOffer(active)
  const spend = useLiveSpend(active)
  const hardStops = useLiveHardStops(active)
  const baselines = useLiveVerificationBaselines(active)
  const setupRequests = useLiveSetupRequests(active)
  const decisions = useRoutineDecisions(active)
  const work = useAssistantWork(active)
  const openCards = useLiveOpenCards(active)
  const chats = useBotChats(active)
  const wake = useWakeAlerts(active)
  const { questions = NONE } = useLiveInboxCounts()
  const { waitingRuns, approvals } = useLiveActivity(active)
  const engine = useLiveEngineRequests(active)
  const takeovers = useLiveHandoffTakeovers(active)
  const plans = usePlans(active)
  const messages = useMessages(active)
  const memories = useMemories(active)
  const starts = useStartApprovals(active).filter(isStartApproval)
  const apps = useInboxConnectRows(active)
  const handoffs = useInboxHandoffRows(active)
  const { roster } = useLiveRegistry()
  const catalog = useAppsById(active && apps.length > 0)
  const away = useAwayWaiting({ active, enabled: true })

  const cost = costBuckets(spend.approvals)
  // 비용을 승인하면 시작도 승인된다(D551) - 비용의 답을 기다리는 일은 그 줄 하나로만 선다
  const priced = new Set(cost.pending.filter((doc) => doc.scope === 'task').map((doc) => doc.task_id))
  const unpriced = (task) => !priced.has(task.id)
  const runs = live.requested.filter(isRunRequest)
  const runTotal = Math.max(live.runRequestTotal, runs.length)
  const approvable = new Set([...runs, ...starts].map((task) => task.id))
  // 목록이 늦게 읽어 아직 시작 승인으로 적힌 일도 두 번 세우지 않는다
  const tasks = live.tasks.filter((task) => undecided(task) && !approvable.has(task.id) && !isStartApproval(task))
  const agent = (id) => agentNameOf(roster, id)
  const by = {
    agent,
    app: (id) => catalog.get(id)?.name || humanizeId(id),
    person: (connection) => live.agents.find((one) => one.connection === connection) || null,
    avatars: listAvatars(chats.rows.map((row) => row.doc)),
    lists: { personalAgents: live.agents, roster: roster || NONE },
  }
  const rows = needRows([
    ['cost', cost.pending],
    ['hardStop', hardStopRows(hardStops.rows)],
    ['access', pendingAccess.length ? [pendingAccess] : NONE],
    ['baseline', verificationBaselineRows(baselines.rows)],
    ['chat', chats.rows.filter(needsApproval)],
    ['wake', wakeCardRows(wake.alerts)],
    ['question', questions],
    ['agent', waitingRows({ waitingRuns, approvals, engineRequests: engine.rows })],
    ['awayRequest', away.requests],
    ['silence', takeovers.alerts],
    ['proposal', takeovers.proposals.filter((one) => one?.status === 'proposed')],
    ['memory', memories.rows],
    ['message', messages.rows],
    ['run', runs.filter(unpriced)],
    ['start', starts.filter(unpriced)],
    ['app', apps],
    ['handoff', handoffs],
    ['assistant', work.items.filter(needsPaste)],
    ['decision', decisions.rows],
    ['routine', routineSetupRows(setupRequests.rows)],
    ['awayRoutine', away.routines],
    ['card', openCardRows(openCards.rows)],
    ['awayCard', away.cards],
    ['plan', plans.rows],
    ['task', tasks.filter(unpriced)],
  ], SPECS, by)
  return {
    workError: work.error,
    decisionError: decisions.error,
    rows,
    awayNotes: away.notes,
    quiet: [
      { key: 'budgets', title: 'Active budgets', count: cost.waiting.length + cost.budgets.length },
      { key: 'changes', title: 'Recent design changes', count: plans.changes?.length || 0 },
    ],
    runs: { read: runs.length, total: runTotal },
    approvals: [...approvable],
    settled: work.loaded && !work.error && runTotal === runs.length && decisions.loaded && !decisions.error
      && [live, spend, hardStops, baselines, setupRequests, openCards, chats, wake, engine, takeovers, plans, messages, memories].every(({ loaded, error }) => loaded && !error),
    reload: () => { refreshAssistantWork(); wake.reload(true); chats.reload(); void away.refresh() },
    read: { spend, cost, hardStops, baselines, setupRequests, openCards, chats, avatars: by.avatars, wake, engine, takeovers, plans, messages, memories, away },
  }
}

/** `current` 는 고른 줄이나 고른 `quiet` 줄이다. 읽기의 실패 · 답한 뒤의 한 줄 · 열어 둔 창을 쥐는 부품은 고른 것이 바뀌어도 그대로 서 있다 */
export function RequestCard({ requests, current, active, agents, onOpenRun, onOpenTeam, onOpenChat }) {
  const { spend, cost, hardStops, baselines, setupRequests, openCards, chats, avatars, wake, engine, takeovers, plans, messages, memories } = requests.read
  const only = (kind) => (current?.kind === kind ? [current.item] : NONE)
  const [work] = only('assistant')
  const [run] = only('run')
  const [start] = only('start')
  const [task] = only('task')
  const [app, handoff] = [only('app'), only('handoff')]
  const sender = (connection) => agents.find((one) => one.connection === connection)
  return (
    <>
      <AccessOffer pending={only('access')[0]} />
      {work && (
        <section key={work.id} className="space-y-3 p-3">
          <div className="flex items-center gap-2">
            <AssistantPicture assistant={work} size={28} />
            <div className="min-w-0 [overflow-wrap:anywhere]">
              <div className="text-sm font-medium">{work.name}</div>
              <div className="text-xs text-mut">{current.requester}</div>
            </div>
          </div>
          <WorkItem item={work} />
        </section>
      )}
      <CostApprovals docs={only('cost')} daily={spend.daily} error={spend.error} agents={agents} active={active} />
      <HardStopApprovals rows={only('hardStop')} error={hardStops.error} active={active} />
      <VerificationBaselineApprovals rows={only('baseline')} error={baselines.error} />
      {active && <RoutineQuestion item={only('decision')[0]} error={requests.decisionError} />}
      <RoutineRequests rows={only('routine')} error={setupRequests.error} active={active} />
      <AwayRoutineRequests rows={only('awayRoutine')} active={active} />
      <OpenCards rows={only('card')} error={openCards.error} active={active} onOpenChat={onOpenChat} />
      <AwayChatCard row={current} active={active} />
      <BotChats rows={only('chat')} avatars={avatars} error={chats.error} onChanged={chats.reload} />
      <WakeCards alerts={only('wake')} error={wake.error} onChanged={wake.reload} />
      <AgentQuestions cards={only('question')} />
      <AgentsWaiting rows={only('agent')} onOpenRun={onOpenRun} engineError={engine.error} />
      <HandoffTakeoverCards alerts={only('silence')} proposals={only('proposal')} agents={agents} error={takeovers.error} />
      {Memories && <Memories rows={only('memory')} error={memories.error} onOpenRun={onOpenRun} />}
      {Messages && <Messages rows={only('message')} error={messages.error} />}
      {Plans && <Plans rows={only('plan')} error={plans.error} recent={current?.key === 'changes'} />}
      {run && <RunRequestCard key={run.id} task={run} agent={sender(run.connection)} active={active} onOpenTeam={onOpenTeam} />}
      {start && <StartApprovalCard key={start.id} task={start} active={active} />}
      {app.length > 0 && <InboxConnectCards rows={app} agents={agents} />}
      {handoff.length > 0 && <InboxHandoffCards rows={handoff} onOpenRun={onOpenRun} onOpenChat={onOpenChat} />}
      {task && <RequestedTask key={task.id} task={task} sender={sender(task.connection)} active={active} />}
      {current?.key === 'budgets' && <CostBudgets waiting={cost.waiting} budgets={cost.budgets} agents={agents} active={active} />}
    </>
  )
}
