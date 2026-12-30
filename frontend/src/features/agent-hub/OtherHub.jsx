// 본인의 다른 컴퓨터에 있는 카드(D888). 이 PC의 편집기와 메뉴에는 그 컴퓨터의 id를 넘기지 않는다.
import { useState } from 'react'
import AgentAvatar, { OtherPictures } from '../../components/AgentAvatar.jsx'
import StateWord from '../../components/StateWord.jsx'
import TeamIcon from '../../components/cards/TeamIcon.jsx'
import { IconSearch } from '../../components/icons.jsx'
import { Button, EmptyState, ErrorState, Modal, ModalActions, ModalHeader } from '../../components/ui/index.js'
import { friendlyModelLabel } from '../../lib/format.js'
import { activityOf } from '../../lib/useAgentActivity.js'
import { onThisAccount } from '../../lib/ownComputer.js'
import { useAskComputer, useAskTrouble } from './connect/askComputer.js'
import { HUB_FACE, HubCard, HubCardSkeletons, HubGrid, cardState } from './HubCards.jsx'

// 상대의 응답도 카드에 쓰는 사실만 읽는다. 중복 여부는 계정 id를 받지 않는다.
function cardStatus(status) {
  const facts = {}
  for (const key of ['installed', 'logged_in', 'uniqueness_verified']) {
    if (typeof status?.[key] === 'boolean') facts[key] = status[key]
  }
  if (status?.duplicate_of === true) facts.duplicate_of = true
  if (status?.key === 'missing') facts.key = 'missing'
  const source = status?.snapshot?.auth?.source
  if (['endpoint_key', 'harness_key'].includes(source)) facts.snapshot = { auth: { source } }
  const state = status?.readiness?.state
  if (['ready', 'offline', 'failing'].includes(state)) {
    facts.readiness = { state }
    const code = status.readiness.reason_code
    if (['model_disabled', 'model_ended', 'model_unavailable'].includes(code)) facts.readiness.reason_code = code
  }
  return facts
}

const readHub = async (computer) => {
  const hub = await computer.agentHub()
  if (!Array.isArray(hub?.agents) || !Array.isArray(hub.teams)) throw new Error('Update Nabla there')
  return { ...hub, agents: hub.agents.map((agent) => ({ ...agent, status: cardStatus(agent.status) })) }
}
const modelOf = (agent) => agent.model ? friendlyModelLabel(null, agent.model) : ''
const membersOf = (team, agents) => team.members.map((member) => agents.get(member.agent) || member)

function Group({ id, title, cards, whole }) {
  const [columns, setColumns] = useState(0)
  const [open, setOpen] = useState(false)
  if (!cards.length && whole) return null
  return (
    <section className="flex flex-col gap-1" aria-labelledby={id + '-title'}>
      <h2 className="section-title mb-0" id={id + '-title'}>{title}</h2>
      {cards.length ? (
        <HubGrid cards={cards} testId={id + '-list'} what={title.toLowerCase()} columns={columns} onColumns={setColumns} open={open} onOpen={setOpen} whole={whole} />
      ) : <p className="text-xs text-dim">{id === 'agent' ? 'No custom agents yet' : 'No teams yet'}</p>}
    </section>
  )
}

function Details({ host, item, state, agents, onOpenChat, close }) {
  const members = item.members && membersOf(item, agents)
  const twin = !members && [...agents.values()].some((other) => other.id !== item.id && other.name === item.name)
  const chat = !members && item.inChat && item.enabled && host.environmentId?.trim() && onOpenChat
  return (
    <Modal size="sm" padded label={item.name} onClose={close} className="max-h-full overflow-y-auto">
      <ModalHeader title={item.name} onClose={close} />
      {members ? (
        <ul className="flex flex-col gap-2">
          {members.map((member, i) => (
            <li className="flex items-center gap-2 text-sm" key={i}>
              <TeamIcon members={[member]} size={24} />
              <span className="min-w-0 break-words">{member.name}</span>
            </li>
          ))}
        </ul>
      ) : (
        <div className="flex items-center gap-3">
          <AgentAvatar agent={item} size={HUB_FACE} />
          <div className="min-w-0 break-words">
            {item.description && <p className="text-sm">{item.description}</p>}
            <p className="text-xs text-dim">{[modelOf(item), item.effort].filter(Boolean).join(' · ')}</p>
            {state && <p className="text-xs">{state}</p>}
            {twin && <p className="text-xs text-dim">{item.id}</p>}
          </div>
        </div>
      )}
      <ModalActions>
        <span className="mr-auto min-w-0 break-words text-xs text-mut">Change it on {host.label}</span>
        {chat && <Button variant="primary" size="lg" onClick={() => { close(); onOpenChat(item.id, { environmentId: host.environmentId }) }}>Chat</Button>}
      </ModalActions>
    </Modal>
  )
}

export default function OtherHub({ host, visible, needle, onOpenChat }) {
  const own = onThisAccount(host)
  const reply = useAskComputer(own ? host.deviceId : null, visible, readHub)
  const trouble = useAskTrouble(host, reply)
  if (!own) return <ErrorState title="Connect through your Nabla account" page />
  if (trouble) {
    const title = reply.error.code === 'update_needed' ? 'Update Nabla there' : trouble.line
    return <ErrorState title={title} action={trouble.action} page testId="other-hub-error" />
  }
  if (!reply.data) return <HubCardSkeletons count={8} />
  return <Cards hub={reply.data} host={host} visible={visible} needle={needle} onOpenChat={onOpenChat} />
}

function Cards({ hub, host, visible, needle, onOpenChat }) {
  const [picked, setPicked] = useState(null)
  const agents = new Map(hub.agents.map((agent) => [agent.id, agent]))
  // 사진은 이 컴퓨터가 읽는 웹 주소가 될 수 없다. 서버가 검사한 그림 자체만 그린다.
  const pictures = new Map()
  const activity = { busyAgents: new Set(), waitingAgents: new Set() }
  for (const { id, picture, busy, waiting } of hub.agents) {
    if (busy === true) activity.busyAgents.add(id)
    if (waiting === true) activity.waitingAgents.add(id)
    if (!picture?.image || /^data:image\/(png|jpeg|webp);base64,/.test(picture.image)) pictures.set(id, picture)
  }
  const stateOf = (agent) => agent.enabled
    ? cardState(agent.id, agent.status, activityOf(activity, agent.id))?.el
    : <StateWord>Off</StateWord>
  const matches = (item) => !needle || item.name.toLowerCase().includes(needle) || item.id?.includes(needle)
  const agentCards = hub.agents.filter(matches).map((agent) => (
    <HubCard key={agent.id} className="agent-card" testId={`agent-row-${agent.id}`} buttonTestId={`agent-open-${agent.id}`}
      face={<AgentAvatar agent={agent} size={HUB_FACE} />} title={agent.name} subtitle={modelOf(agent)} state={stateOf(agent)}
      onClick={() => setPicked({ id: agent.id })} />
  ))
  const teamCards = hub.teams.map((team, index) => matches(team) && (
    <HubCard key={index} testId="team-row" buttonTestId="team-open" title={team.name}
      face={<TeamIcon members={membersOf(team, agents)} size={HUB_FACE} />} onClick={() => setPicked({ index, name: team.name })} />
  )).filter(Boolean)
  if (needle && !agentCards.length && !teamCards.length) return <EmptyState icon={IconSearch} title="No matches" testId="agent-hub-no-matches" />
  const team = hub.teams[picked?.index]
  const detail = picked?.id ? agents.get(picked.id) : team?.name === picked?.name ? team : null
  return (
    <OtherPictures.Provider value={pictures}>
      <div className="flex w-full max-w-[1600px] flex-col gap-6">
        <Group id="agent" title="Agents" cards={agentCards} whole={Boolean(needle)} />
        <Group id="team" title="Agent Teams" cards={teamCards} whole={Boolean(needle)} />
      </div>
      {detail && visible && <Details host={host} item={detail} state={picked.id ? stateOf(detail) : null} agents={agents} onOpenChat={onOpenChat} close={() => setPicked(null)} />}
    </OtherPictures.Provider>
  )
}
