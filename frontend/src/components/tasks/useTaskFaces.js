// Task 카드 · 상세의 얼굴(D590) - 에이전트는 로스터의 그 에이전트, 팀은 Agent Hub 의 팀 카드와 같은 얼굴(`teamFaces`)이다.
// Tasks 본문과 팀 상세의 Tasks 보기가 같은 일을 같은 얼굴로 보이게 한 곳에서 잰다. 팀 목록은 팀 일이 있을 때만 읽는다.
import { useMemo } from 'react'
import { useLiveRegistry, useLiveTeams } from '../../lib/liveData.js'
import { teamFaces } from '../../features/agent-hub/teamCard.js'

const NO_ROSTER = []

export function useTaskFaces(active, items) {
  const { roster } = useLiveRegistry()
  const people = roster || NO_ROSTER
  const hasTeams = (items || []).some((it) => it.kind === 'team')
  const teamRows = useLiveTeams(active && hasTeams).rows
  const faces = useMemo(() => teamFaces(teamRows, people), [teamRows, people])
  return useMemo(() => ({
    agentOf: (id) => people.find((a) => a.id === id) || null,
    teamOf: (id) => faces.get(id) || null,
  }), [people, faces])
}
