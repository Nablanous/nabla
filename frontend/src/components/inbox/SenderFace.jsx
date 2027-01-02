// Inbox 의 보낸 이 얼굴 - 루틴으로 연락해 온 봇을 Agent Hub 의 Personal agents 줄과 같은 얼굴로 그린다(features/agent-hub/PersonalLogo.jsx 의 PersonalFace 판정): 제 그림을 보낸 봇은 그 그림(D873), 그림이 있는 서비스는 그 캐릭터,
// 벤더 마크가 분명한 서비스는 그 마크, 나머지는 이름의 머리글자다. 봇을 모르는 Task 는 맡은 에이전트 · 팀의 얼굴이고(`assignee`), 그것도 모르면 기본 얼굴(AgentAvatar 의
// 중립 아이콘)이다. 얼굴은 장식이다 - 이름은 옆의 글이 말한다.
import AgentAvatar, { OtherPictures } from '../AgentAvatar.jsx'
import SavedTeamIcon from '../cards/SavedTeamIcon.jsx'
import TeamIcon from '../cards/TeamIcon.jsx'
import PersonalLogo, { AssistantPicture, OwnPicture, PersonalHarnessFace, PersonalMonogram, hasPersonalLogo } from '../../features/agent-hub/PersonalLogo.jsx'
import { useFacesThere } from '../../features/workspace/facesThere.js'
import { useAgentPicture } from '../../lib/agentPictures.js'
import { useBotCaller, useBotPicture } from '../../lib/botPictures.js'
import { resolveRemoteTeam } from '../../lib/hubFaces.js'
import { senderName } from '../../lib/inboxNews.js'
import { useLivePersonalAgents, useWorkAssistant } from '../../lib/liveData.js'
import { serviceFace, serviceOfName } from '../../lib/personalAgent.js'
import { projectSource } from '../../lib/projectReport.js'

/** `agent` 개인 에이전트 문서(모르면 null) · `name` 보이는 이름 · `assignee` 봇을 모를 때 쓸 맡은 쪽(Task 의 `{ agent_id }` · `{ team_id }`). */
export default function SenderFace({ agent = null, name = '', assignee = null, rosterAgentId = null, size = 32 }) {
  const picture = useAgentPicture(rosterAgentId)
  const caller = useBotCaller(agent?.connection, name)
  const own = useBotPicture(caller ? null : agent?.service, name)
  if (picture) return <AgentAvatar agentRef={rosterAgentId} size={size} />
  if (caller) return <AssistantPicture assistant={caller} size={size} />
  return <OwnPicture url={own} size={size}><AppFace agent={agent} name={name} assignee={assignee} size={size} /></OwnPicture>
}

function AppFace({ agent, name, assignee, size }) {
  const logo = [agent?.service, agent?.connection].find(hasPersonalLogo)
  if (logo) return <PersonalLogo id={logo} size={size} className="rounded-full" />
  const mark = serviceFace(agent?.service)
  if (mark) return <PersonalHarnessFace agentRef={mark} size={size} className="rounded-full" />
  if (name) return <PersonalMonogram name={name} size={size} className="rounded-full" />
  if (assignee?.team_id) return <SavedTeamIcon teamId={assignee.team_id} size={size} />
  return <AgentAvatar agentRef={assignee?.agent_id || null} size={size} />
}

/** 비서의 얼굴(D909) - 맡긴 일의 주소를 먼저 보고, 그 밖에는 연결의 id 와 그 안의 봇 이름으로 찾는다. */
export function AssistantIconView({ address, name, size = 20 }) {
  const assistant = useWorkAssistant(address)
  const { rows } = useLivePersonalAgents(!assistant)
  if (assistant) return <AssistantPicture assistant={assistant} size={size} />
  const connection = address.startsWith('pa:') ? address.slice(3) : ''
  const known = connection && Array.isArray(rows) ? rows.find((row) => row.connection === connection) : null
  return <SenderFace agent={known || { connection, service: serviceOfName(name) }} name={name} size={size} />
}

/** 보고를 보낸 이의 얼굴(D900) - 로스터의 에이전트와 팀은 제 얼굴이고, 비서는 그 서비스의 얼굴이다. `agent` 는 그 비서의 문서(모르면 없다) */
export function ReportFace({ report, agent = null, size }) {
  const { sender } = report
  if (sender.agent_id || sender.team_id) return <SenderFace assignee={sender} rosterAgentId={sender.agent_id} size={size} />
  return <SenderFace agent={projectSource(report)?.sender || agent} name={senderName(report)} size={size} />
}

/** 본인의 다른 컴퓨터의 에이전트 · 팀 얼굴(facesThere.js, D888 · D919) - 이 PC 의 로스터 · 팀 · 사진은 보지 않는다. */
export function AwayFace({ deviceId, teamId = null, teamName = '', agentId = null, roster = null, size = 32, active = true }) {
  const there = useFacesThere(deviceId, active)
  const members = resolveRemoteTeam(there, { teamId, teamName })
  const showTeam = Boolean(teamId) || (!agentId && Boolean(members))
  const agent = agentId ? (there.agents.get(agentId) || roster?.find((one) => one?.id === agentId) || null) : null
  return (
    <OtherPictures.Provider value={there.pictures}>
      {showTeam ? <TeamIcon members={members || []} size={size} /> : <AgentAvatar agent={agent} agentRef={agentId} size={size} />}
    </OtherPictures.Provider>
  )
}
