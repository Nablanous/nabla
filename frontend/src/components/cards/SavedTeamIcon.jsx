// 저장된 팀을 id 로 그리는 아이콘(D739 · D840 · D855) - 팀의 문서를 들고 있지 않은 자리가 쓴다: 대화 목록 · 모델 선택창 · Routines · Inbox. Agent Hub 타일과 같은 멤버 · 같은 차례다.
// 이런 자리는 늘 서 있으므로 팀 목록을 되풀이해 읽지 않는다. 모르는 팀을 만나면 한 번 읽고, 이 앱이 팀을 고칠 때의 `refreshTeams` 를 함께 받는다. 그래도 모르는 팀은 그 아이콘의 빈 자리(사람들 표지)다
import { useContext, useEffect, useMemo } from 'react'
import { iconMembers } from '../../features/agent-hub/teamCard.js'
import { refreshTeams, useLiveRegistry, useLiveTeams } from '../../lib/liveData.js'
import { rosterById } from '../../lib/nodeFamily.js'
import { OtherPictures } from '../AgentAvatar.jsx'
import TeamIcon from './TeamIcon.jsx'

export default function SavedTeamIcon({ teamId, size = 24 }) {
  const away = Boolean(useContext(OtherPictures))
  const { roster } = useLiveRegistry()
  const team = useLiveTeams(false).rows?.find((row) => row.meta?.id === teamId)
  const known = away || Boolean(team)
  useEffect(() => { if (!known) refreshTeams().catch(() => {}) }, [known, teamId])
  const members = useMemo(() => (away ? [] : iconMembers(team?.graph, rosterById(roster || []))), [away, team, roster])
  return <TeamIcon members={members} size={size} />
}
