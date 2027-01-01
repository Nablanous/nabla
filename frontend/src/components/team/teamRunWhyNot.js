// 팀 카드와 상세가 공유하는 실행 가능 판정 순수 함수(D927 - Agent Hub 첫 묶음에서 TeamDetail 을 떼어 내기 위해 분리).
import { rosterById } from '../../lib/nodeFamily.js'
import { canConduct, conductorOf, conducts, poolMembers, SWARM, teamMode } from '../../lib/orchestration.js'
import { teamReadiness } from '../../features/agent-hub/teamCard.js'

export function teamRunWhyNot(doc, roster, teams) {
  const readiness = teamReadiness(doc.graph, {
    agents: roster ? rosterById(roster) : null,
    teams: teams ? Object.fromEntries(teams.map((team) => [team.meta.id, team.meta.name])) : null,
  })
  if (readiness.state !== 'ready') return readiness.reason
  const swarm = teamMode(doc) === SWARM
  if ((swarm || conducts(doc)) && !canConduct(poolMembers(doc).find((node) => node.id === conductorOf(doc, roster)), roster)) {
    return `Choose an agent that can ${swarm ? 'coordinate' : 'lead'}`
  }
  return ''
}
