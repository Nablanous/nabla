// 준비된 팀(D812 · D927) - Agent Teams 아래의 선반. 살피기 창(`ReadyTeamDialog.jsx`)은 누를 때만 읽도록 분리했다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import TeamIcon from '../../components/cards/TeamIcon.jsx'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { HUB_FACE, HubCard } from './HubCards.jsx'

const NONE = []
const READY_TEAMS_KEY = 'hub:ready-teams'
const faceOf = (member) => ({ name: member.name, profileIcon: member.icon, profileColor: member.color, profileHead: member.head })

/** 아직 더하지 않은 팀 `{ rows, loaded }`. 기억한 답을 먼저 내고 팀 목록이 바뀌면 뒤에서 다시 읽는다(D927) */
export function useReadyTeams(active, teams) {
  const [state, setState] = useState(() => (
    lastSeen.has(READY_TEAMS_KEY) ? { rows: lastSeen.peek(READY_TEAMS_KEY), loaded: true } : { rows: NONE, loaded: false }
  ))
  const known = teams?.map((team) => team.meta.id).join(' ')
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setState({ rows: NONE, loaded: false })
  }), [])
  useEffect(() => {
    if (!active || known == null) return undefined
    let stale = false
    lastSeen.read(READY_TEAMS_KEY, () => api.readyTeams().then(({ teams: found = NONE }) => found.filter((team) => !team.team)), { scopes: ['local'], force: true })
      .then(
        (rows) => { if (!stale) setState({ rows, loaded: true }) },
        () => { if (!stale) setState((prev) => ({ ...prev, loaded: true })) },
      )
    return () => { stale = true }
  }, [active, known])
  return state
}

/** 선반의 카드 - Agent Hub 의 다른 카드와 같은 모양이다 */
export const readyTeamCards = (rows, onOpen) => rows.map((team) => (
  <HubCard key={team.id} testId="ready-team" buttonTestId="ready-team-open" data-ready-team={team.id} title={team.name} titleAttr={team.line}
    face={<TeamIcon members={team.members.map(faceOf)} size={HUB_FACE} />} onClick={() => onOpen(team)} />
))
