// 캔버스 머리(D552) — 캔버스 왼쪽 위에 뜨는 한 줄: 팀 아이콘(팀의 에이전트, D739 - 28px 라 둘까지 앉는다) · 팀 이름(UI 글꼴 600, D710) · 실행 상태 낱말(D786).
// 에이전트 수는 걷었다(얼굴이 이미 누가 있는지 말한다).
// 판(배경)이 없다 — 점 격자 위에 바로 놓이고 누름을 받지 않아 캔버스 옮기기 · 상자 고르기를 막지 않는다. 재료는 lib/canvasHeader.js 가 정한다.
// Studio 에서는 팀 이름과 run 상태가 여기에만 있다(툴바와 실행 띠에서 걷었다) — 상태 표지는 실행 띠의 옛 상태 글과 같은 `run-status` 표지 · 같은 낱말이다.
import TeamIcon from '../cards/TeamIcon.jsx'
import StateWord from '../StateWord.jsx'
import { displayName } from '../../lib/format.js'
import { headerFaces } from '../../lib/canvasHeader.js'

export default function CanvasHeader({ structure, roster = [], status = null }) {
  const agentBy = Object.fromEntries(roster.map((a) => [a.id, a]))
  const faces = headerFaces(structure, agentBy)
  const name = displayName(structure?.meta?.name) || structure?.meta?.id || ''
  return (
    <div className="canvas-header" data-testid="canvas-header">
      {faces.length > 0 && <TeamIcon members={faces} size={28} label />}
      <span className="canvas-header-name truncate" title={name} data-testid="canvas-header-name">{name}</span>
      {status && (
        <StateWord tone={status.tone} className="text-sm shrink-0" data-testid="run-status" data-status={status.key} role="status">{status.label}</StateWord>
      )}
    </div>
  )
}
