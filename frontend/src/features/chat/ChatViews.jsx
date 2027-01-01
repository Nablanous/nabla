// 런타임의 `/nabla/inbox` · `/nabla/tasks` · `/nabla/team/<id>` · `/nabla/channel/<id>` 페이지에 놓이는 Nabla 의 보기(D660 · D675 · D910 - 계약 6절 「Native host API」의 `views`).
// Nabla 의 React 트리 안이라 App 의 문맥(로그인 상태 · run 열기 · 터미널 칸)과 저장소(저장하지 않은 작업 · 열린 부탁 · 토스트)를 그대로 쓴다 - 옛 틀 안의
// 화면이 셸에 맡기던 동작은 없다. 고른 항목과 입구는 App 이 `ChatViewProps` 로 내려 준다 - 전체 화면 Inbox · Tasks 와 같은 상태다.
import { createContext, useContext, useSyncExternalStore } from 'react'
import AgentAvatar, { OtherPictures } from '../../components/AgentAvatar.jsx'
import SavedTeamIcon from '../../components/cards/SavedTeamIcon.jsx'
import TeamIcon from '../../components/cards/TeamIcon.jsx'
import ErrorBoundary from '../../components/ErrorBoundary.jsx'
import HarnessLogo from '../../components/HarnessLogo.jsx'
import { AssistantIconView } from '../../components/inbox/SenderFace.jsx'
import { extensionSlot } from '../../lib/extensions.js'
import { lazyComponent } from '../../lib/lazyComponent.jsx'
import { useLiveRegistry } from '../../lib/liveData.js'
import BotFace from '../../components/BotFace.jsx'
import { botChats } from './runtimeHost.js'
import { facedAgent } from './facedAgent.js'
import { SharedViewSlot } from './sharedViewPortal.jsx'

const Inbox = lazyComponent(() => import('../../tabs/Inbox.jsx'))
const Tasks = lazyComponent(() => import('../../tabs/Tasks.jsx'))
const BotChat = lazyComponent(() => import('../bot-chats/BotChat.jsx'))
const ThreadWork = lazyComponent(() => import('../assistant-work/ThreadWork.jsx'))
const TeamRun = lazyComponent(() => import('./TeamRunView.jsx'))

/** App 이 내려 주는 보기들의 props - `{ chatVisible, inbox: {selected, onSelect, …}, tasks: {…}, onOpenProject(id) }` */
export const ChatViewProps = createContext(null)

function InboxView({ shown }) {
  const props = useContext(ChatViewProps)
  if (!props) return null
  const active = shown && props.chatVisible
  return (
    <SharedViewSlot
      view="inbox"
      embedded
      active={active}
      fallback={(
        <ErrorBoundary label="Inbox">
          <Inbox embedded {...props.inbox} active={active} />
        </ErrorBoundary>
      )}
    />
  )
}

function TasksView({ shown }) {
  const props = useContext(ChatViewProps)
  if (!props) return null
  const active = shown && props.chatVisible
  return (
    <SharedViewSlot
      view="tasks"
      embedded
      active={active}
      fallback={(
        <ErrorBoundary label="Tasks">
          <Tasks embedded {...props.tasks} active={active} />
        </ErrorBoundary>
      )}
    />
  )
}

// chat: 주소는 대화 목록에서 이미 읽은 그 봇의 사진과 서비스로 그린다.
function ChatBotIcon({ address, name, size }) {
  const rows = useSyncExternalStore(botChats.subscribe, botChats.current, botChats.current)
  const row = rows.find((item) => item.id === address.slice(5))
  if (!row) return <AssistantIconView address={address} name={name} size={size} />
  return <BotFace face={{ name: row.botName, url: row.botAvatarSrc, service: row.botService, connectionId: row.connectionId }} size={size} />
}

function BotChatView({ sessionId }) {
  const props = useContext(ChatViewProps)
  return (
    <ErrorBoundary label="Bot chat">
      <BotChat sid={sessionId} embedded active={props ? props.chatVisible : true} profile={props?.profile || null} />
    </ErrorBoundary>
  )
}

const { ChannelView = null, ChannelHead = null } = extensionSlot('team')
function ChannelPane({ channelId }) {
  const props = useContext(ChatViewProps)
  return (
    <ErrorBoundary label="Channel">
      <ChannelView channelId={channelId} active={props ? props.chatVisible : true} />
    </ErrorBoundary>
  )
}
const ChannelHeadPane = ({ channelId }) => <ChannelHead channelId={channelId} onOpenProject={useContext(ChatViewProps)?.onOpenProject} />

function TeamRunPane(props) {
  return (
    <ErrorBoundary label="Team run">
      <TeamRun {...props} />
    </ErrorBoundary>
  )
}

/** 에이전트의 얼굴 - Agent Hub 와 같은 부품이라 어디서나 같은 그림이다(D769). 아직 저장하지 않은 에이전트는 카드가 든 얼굴(`profileIcon` · `profileColor` · `profileHead`)과 그것이 돌
 *  드라이버로 그린다. 28px 이상의 얼굴은 하네스 로고를 들고, 그보다 작거나 `harness={false}` 인 자리는 런타임이 이름 뒤에 로고를 세운다. 얼굴이 없으면 런타임이 넘긴 로고
 *  (`fallback`)를 그대로 세운다 - 한 목록의 로고는 모두 같은 그림, 같은 크기다(D843). `away` 는 본인의 다른 컴퓨터의 에이전트다 - 이 PC 에 같은 id 가 있어도 다른 에이전트라 찾지 않는다(D886) */
function AgentIconView({ agentId, picture = null, driver = null, profileIcon = null, profileColor = null, profileHead = null, size = 18, harness = true, away = false, fallback = null }) {
  const { roster } = useLiveRegistry()
  // 변경 카드의 얼굴은 지운 뒤 같은 id 를 다시 쓰더라도 영수증에서 읽는다.
  if (picture) {
    return (
      <OtherPictures.Provider value={new Map([[agentId, picture]])}>
        <AgentAvatar agent={{ id: agentId, harness_id: driver }} size={size} harness={harness} />
      </OtherPictures.Provider>
    )
  }
  const look = { agentId, driver, profileIcon, profileColor, profileHead }
  const saved = !away && Array.isArray(roster) ? roster.find((a) => a && a.id === agentId) || null : null
  const agent = facedAgent(saved, look)
  const face = <AgentAvatar agent={agent} agentRef={agent ? null : (driver || agentId)} size={size} harness={harness} fallback={fallback} />
  return away ? <OtherPictures.Provider value={picturesOf([look])}>{face}</OtherPictures.Provider> : face
}

/** 본인의 다른 컴퓨터가 보낸 얼굴들. 이 PC 에 같은 id 가 있어도 그 사진을 읽지 않게 `OtherPictures` 에 넣는다(D886) */
const picturesOf = (looks) => new Map(looks.filter((look) => look.profileIcon).map((look) => [look.agentId, { icon: look.profileIcon, color: look.profileColor, head: look.profileHead }]))

/** 팀의 그림 - 이 PC 의 팀은 id 로 찾고, 본인의 다른 컴퓨터의 팀은 그 컴퓨터가 목록에 실어 보낸 멤버의 얼굴(`faces`)로 그린다 */
function TeamIconView({ teamId, faces = null, size = 24 }) {
  if (!faces) return <SavedTeamIcon teamId={teamId} size={size} />
  return (
    <OtherPictures.Provider value={picturesOf(faces)}>
      <TeamIcon members={faces.map((look) => facedAgent(null, look) || look.driver || look.agentId)} size={size} />
    </OtherPictures.Provider>
  )
}

/** 내 모델로 도는 에이전트의 이름 뒤에 서는 로고 - 그 모델을 만든 곳의 것이다(D811). 어느 모델인지는 로스터가 안다. 다른 에이전트의 로고는 런타임이 스스로 그린다 */
function AgentMarkView({ agentId, driver, size }) {
  const { roster } = useLiveRegistry()
  const agent = (Array.isArray(roster) && roster.find((a) => a && a.id === agentId)) || null
  return <HarnessLogo agent={agent} agentRef={agent ? null : driver} size={size} />
}

const { Thread: ThreadRequests = null } = extensionSlot('people').inbox || {}
/** 지금 보는 대화에 대해 사람에게 묻는 것 - 입력칸 위에 선다. 지금은 잠근 기억의 읽기 요청 하나다(D788) */
const ThreadRequestsView = (props) => <ErrorBoundary label="Requests"><ThreadRequests {...props} /></ErrorBoundary>

/** 런타임에 놓을 보기들 - 동료 세션과 채널(팀 확장), 대화의 요청(사람 여럿 확장)은 Pro 의 것이고, 없는 판(공개판)은 null 이다 */
export const RUNTIME_VIEWS = Object.freeze({
  inbox: InboxView,
  tasks: TasksView,
  team: extensionSlot('team').TeamSessionView,
  botChat: BotChatView,
  channel: ChannelView && ChannelPane,
  channelHead: ChannelHead && ChannelHeadPane,
  agentIcon: AgentIconView,
  agentMark: AgentMarkView,
  assistantIcon: (props) => props.address.startsWith('chat:') ? <ChatBotIcon {...props} /> : <AssistantIconView {...props} />,
  teamIcon: TeamIconView,
  teamRun: TeamRunPane,
  assistantWork: (props) => <ErrorBoundary label="Assistants"><ThreadWork {...props} /></ErrorBoundary>,
  threadRequests: ThreadRequests && ThreadRequestsView,
})
