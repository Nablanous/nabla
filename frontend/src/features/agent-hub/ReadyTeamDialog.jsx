// 준비된 팀 살피기 창(D812 · D927) - 누를 때만 읽어 Agent Hub 첫 묶음에서 뺀다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button } from '../../components/ui/index.js'
import { featureOn } from '../../lib/features.js'
import { refreshRegistry, refreshTeams } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { modelForAgent } from '../../lib/teamDoc.js'
import { appConnections } from '../connect-apps/appConnections.js'
import { refreshEngineAgents } from '../engine-chat/engineStatus.js'
import AppLogo from '../marketplace/AppLogo.jsx'

const NONE = []
const faceOf = (member) => ({ name: member.name, profileIcon: member.icon, profileColor: member.color, profileHead: member.head })

function MemberRow({ member, roster, models, lead }) {
  const own = member.agent && roster.find((agent) => agent.id === member.agent)
  const base = roster.find((agent) => agent.id === member.base)
  const agent = own || { ...base, ...faceOf(member), id: undefined }
  return (
    <li className="settings-row" data-testid="ready-team-member" data-member={member.id}>
      <AgentAvatar agent={agent} size={36} />
      <span className="settings-row-text">
        <span className="settings-row-title">{member.name}{lead && !member.name.endsWith('Lead') && <span className="text-dim"> · Lead</span>}</span>
        <span className="settings-row-desc">{member.line}</span>
      </span>
      <span className="shrink-0 text-xs text-dim">{modelForAgent(own || base, models, { submodel: member.model })}</span>
    </li>
  )
}

function AppRow({ app, checked, onChange }) {
  return (
    <div className="settings-row" data-testid="ready-team-app" data-app={app.id}>
      <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-4">
        <AppLogo id={app.id} name={app.name} size={28} />
        <span className="settings-row-text">
          <span className="settings-row-title">{app.name}</span>
          <span className="settings-row-desc">{app.line}</span>
        </span>
        <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      </label>
      {app.install && <InfoTip label={`About ${app.name}`} text={`Run ${app.install} once in a terminal first`} />}
    </div>
  )
}

export default function ReadyTeamDialog({ ready, roster, models, onAdded, onProviders, onClose }) {
  const [found, setFound] = useState(null)
  const [problem, setProblem] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const [apps, setApps] = useState(NONE)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let stale = false
    api.readyTeam(ready.id).then((answer) => { if (!stale) { setFound(answer); setProblem(null) } },
      (error) => { if (!stale) setProblem(studioError(error, { doing: 'open the team' })) })
    return () => { stale = true }
  }, [ready.id, attempt])

  const team = found || ready
  const offered = featureOn('mcp') ? team.apps : NONE
  const choose = (id, on) => setApps((was) => (on ? [...was, id] : was.filter((each) => each !== id)))
  const add = async () => {
    setBusy(true)
    setProblem(null)
    let added
    try {
      added = await api.addReadyTeam(ready.id)
    } catch (error) {
      setProblem(studioError(error, { doing: 'add the team' }))
      setBusy(false)
      return
    }
    await Promise.all([refreshRegistry(true).catch(() => {}), refreshTeams(true).catch(() => {}), refreshEngineAgents()])
    onAdded(added.team, ready.name)
    if (added.already || !apps.length) return
    const agentOf = new Map(team.members.map((member, i) => [member.id, added.agents[i]]))
    appConnections.connect(team.apps.filter((app) => apps.includes(app.id))
      .flatMap((app) => app.members.map((member) => ({ appId: app.id, agentId: agentOf.get(member) }))))
  }

  return (
    <Modal label={ready.name} onClose={busy ? () => {} : onClose} size="md" padded className="flex max-h-[90vh] flex-col" boxTestId="ready-team-dialog">
      <ModalHeader title={ready.name} onClose={busy ? undefined : onClose} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        <p className="mb-4 text-sm text-mut">{ready.line}</p>
        <ul className="settings-group" aria-label="Agents">
          {team.members.map((member, i) => <MemberRow key={member.id} member={member} roster={roster} models={models} lead={i === 0} />)}
        </ul>
        {team.note && <p className="mt-2 text-xs text-dim">{team.note}</p>}
        {offered.length > 0 && (
          <section className="mt-4" aria-labelledby="ready-team-apps">
            <h3 id="ready-team-apps" className="mb-2 text-sm font-medium text-ink">Apps <span className="font-normal text-dim">(optional)</span></h3>
            <div className="settings-group">
              {offered.map((app) => <AppRow key={app.id} app={app} checked={apps.includes(app.id)} onChange={(on) => choose(app.id, on)} />)}
            </div>
          </section>
        )}
      </div>
      {team.problem && <p className="mt-3 text-sm text-mut" role="status">{team.problem}</p>}
      <StudioError error={problem} onRetry={found ? undefined : () => setAttempt((n) => n + 1)} className="mt-3" />
      <ModalActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        {team.problem
          ? <Button variant="primary" size="lg" onClick={onProviders}>Providers</Button>
          : <Button variant="primary" size="lg" onClick={add} busy={busy} data-testid="ready-team-add">{busy ? 'Adding…' : 'Add team'}</Button>}
      </ModalActions>
    </Modal>
  )
}
