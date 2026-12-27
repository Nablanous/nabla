// Tasks 줄의 얼굴 칸(D600). 에이전트 · 모델이 맡은 줄은 지금 그대로의 얼굴 하나(SessionFace, 24px)이고 이름 줄이 없다. 보이는 목록에 팀 줄이 있으면(`wide`)
// 모든 줄의 칸이 72px 로 같아 제목이 위아래 줄과 맞고(에이전트 얼굴은 그 칸 가운데), 없으면 칸이 지금 그대로다. 칸은 D600 의 64px 였다가 묶은 Inter(D662 1)에서
// 넓혔다 - 11px 의 Inter 는 옛 Segoe UI Variable 보다 7% 가량 넓어 64px 에서는 `Review crew`(65.7px) 같은 짧은 이름도 잘렸다. 두 칸(얼굴 · 팀)은 늘 같은 폭이다.
// 팀이 맡은 줄은 그 팀에 등록된 멤버의 공식 얼굴(Agent Hub 팀 타일과 같은 길 - `teamFaces` → TeamIcon(D739) → AgentAvatar · 로고 정본 - 에이전트 얼굴과 같은
// 24px 상자에 실제 얼굴 둘까지 앉는다)과 바로 아래의 팀 이름이다. 그림을 새로 짓지 않는다. 실제 얼굴이 서는 멤버가 없으면(지워진 · 아직 안 읽은 팀 · 사람 노드뿐)
// 빈 얼굴 대신 팀 이름의 머리글자가 아이콘의 빈 자리에 선다.
// 저장한 팀이 없는 줄(스웜 · 에이전트 하나짜리 Routine)은 실제로 일한 에이전트들의 얼굴이고 이름 줄이 없다 - 그 이름은 바로 옆의 둘째 줄에 있다. 아직 아무도 일하지 않았으면 머리글자다.
// 멤버 그림을 못 읽으면 AgentLogo 가 그 얼굴만 중립 얼굴로 바꾼다(D549). 긴 이름은 말줄임이고 온 이름은 툴팁이다 - 칸은 줄 단추의 누름 덮개(`after:inset-0`) 위에
// 서서 툴팁에 손이 닿고, 누르면 그대로 줄 단추다(단추의 자식이다). 얼굴은 장식이고(aria-hidden) 이름 줄의 id(`nameId`)를 줄 단추가 설명(`aria-describedby`)으로 읽는다.
// 로고 그림은 제 칸보다 크게 그려져(D813) 투명한 가장자리가 이름 위까지 내려온다 - 이름은 `relative` 로 그 위에 선다. 아니면 온 이름의 툴팁에 손이 닿지 않는다.
import TeamIcon from '../cards/TeamIcon.jsx'
import SessionFace from '../SessionFace.jsx'
import { initials } from '../../lib/personalAgent.js'

const FACE = 24

const Initials = ({ name }) => <span data-testid="task-row-team-initials" className="text-2xs font-semibold leading-none">{initials(name)}</span>

export default function TaskFace({ face, teamName = '', nameId = undefined, wide = false }) {
  if (face?.kind !== 'team') {
    const faces = <SessionFace face={face} size={FACE} empty={<Initials name={teamName} />} />
    return wide ? <span className="flex w-18 shrink-0 justify-center" data-testid="task-row-face">{faces}</span> : faces
  }
  const name = (face.name || teamName || '').trim() || 'Team'
  const members = Array.isArray(face.members) ? face.members.filter(Boolean) : []
  // 실제 얼굴이 서는 멤버(등록된 에이전트 · 모델 - `stackFace` 가 문서 · 엔진을 준 것)만 앉힌다. 사람 · 중첩 팀 · 빈 자리는 이름만 든 중립 얼굴이라 세우지 않는다
  const shown = members.filter((m) => typeof m === 'object' && !!(m.id || m.harness_id || m.engine?.model_id))
  return (
    <span className="relative z-[1] flex w-18 shrink-0 flex-col items-center gap-0.5" data-testid="task-row-team" data-members={members.length} data-faces={shown.length}>
      <span className="flex h-6 items-center" aria-hidden="true">
        <TeamIcon members={shown} size={FACE} label empty={<Initials name={name} />} />
      </span>
      <span id={nameId} data-testid="task-row-team-name" title={name} className="relative block w-full truncate text-center text-2xs leading-3.5 text-mut">{name}</span>
    </span>
  )
}
