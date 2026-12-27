// 가로 에이전트 카드(232x64, ui-overhaul §6.3 · §8.1) - 캔버스 노드(canvas/BlockTile.jsx)와 조직도(agent-hub/OrgChart.jsx)가 함께 쓴다. Agent Hub 의 카드는 agent-hub/HubCards.jsx 다.
// 그리기만 한다 - 훅도 데이터도 없이 얼굴 · 글 · 표지를 prop 으로 받는다. 글은 한 줄로 자르고(전문은 툴팁) 상자는 내용 때문에 커지지 않으며 얼굴은 줄지 않는다.
//
//   agent · agentRef         AgentAvatar 로 간다. face 는 그 얼굴을 대신하는 노드(모델 로고 · 사람 · Σ · 중첩 팀)로 같은 크기의 칸 가운데에 선다. 얼굴에는 판도 틀도 없다(D769).
//   title · subtitle         한 줄씩. subtitle 은 노드이거나 { text, tone: dim | warn | err } 다. subtitle 도 badge 도 없으면 title 한 줄이 가운데에 선다.
//   marks · badge            제목 줄 · 부제 줄의 오른쪽 끝 - 줄 안에서 자리를 차지해 글이 그 밑으로 깔리지 않는다.
//   stacked · borderColor    중첩 팀의 두 번째 선 · 실행 상태 한 채널의 1px 테두리 색(CSS 색, 없으면 .card 의 선).
//   selected · dimmed        고른 카드 = 2px 파란 바깥 선(띄움 3px) · 불투명도 0..1.
//   나머지 data-* · aria-*    뿌리에 그대로 달린다.
import { isValidElement } from 'react'
import AgentAvatar from '../AgentAvatar.jsx'

export const FACE = 36
const TONE = { dim: 'text-dim', warn: 'text-warn', err: 'text-err' }
// 고른 카드의 바깥 선 - outline 은 border · box-shadow 와 독립이라 실행 상태 테두리 위에서도 산다
const SELECTED = 'outline-2 outline-offset-[3px] outline-blue'
// 중첩 팀의 두 번째 선 - 카드 뒤로 3px 어긋난 상자의 오른쪽 · 아래 가장자리만 보인다. 음수 z-index 의사 요소로는 못 그린다: 뿌리가 스태킹 컨텍스트(isolate ·
// opacity < 1)면 뿌리의 배경이 먼저 칠해지고 그 위에 음수 자식이 와서 카드 면을 덮는다. 그래서 뿌리의 그림자 둘이다 - 위의 면색 조각이 안쪽을, 아래의 line2 가
// 머리카락 선을 맡고, 카드 면에 가려지는 위 · 왼쪽 선은 보이지 않는다. 끝의 카드 그림자는 `.card` 가 원래 갖던 것이다(다크 판은 투명).
const STACKED = '3px 3px 0 calc(var(--hairline) * -1) var(--color-panel), 3px 3px 0 0 var(--color-line2), var(--shadow-card)'

const cx = (...parts) => parts.filter(Boolean).join(' ')

export default function AgentCard({
  agent = null, agentRef = null, face = null, title = '', subtitle = null, marks = null, badge = null,
  stacked = false, selected = false, borderColor = null, dimmed = null, className = '', ...rest
}) {
  const line = isValidElement(subtitle) || !subtitle ? { node: subtitle } : subtitle
  const css = {
    ...(typeof dimmed === 'number' && dimmed < 1 && { opacity: dimmed }),
    ...(borderColor && { borderColor, borderWidth: 1 }),
    ...(stacked && { boxShadow: STACKED }),
  }
  return (
    <div data-card-shape="compact" {...rest} style={css}
      className={cx('card relative w-[232px] h-16 shrink-0 px-3 flex items-center gap-2.5 min-w-0 hover:bg-panel2', selected && SELECTED, className)}>
      {/* 칸의 안은 장식이라 aria-hidden 이다(AgentAvatar 와 같다) */}
      {face == null ? <AgentAvatar agent={agent} agentRef={agentRef} size={FACE} />
        : <span className="inline-flex shrink-0 items-center justify-center" style={{ width: FACE, height: FACE }} aria-hidden="true">{face}</span>}
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 h-5 min-w-0">
          <div className="min-w-0 text-sm font-medium text-ink truncate" title={typeof title === 'string' ? title : undefined}>{title}</div>
          {marks && <span className="ml-auto shrink-0 inline-flex items-center gap-1">{marks}</span>}
        </div>
        {(line.node || line.text || badge) && (
          <div className="flex items-center gap-2 h-4.5 min-w-0">
            {(line.node || line.text) && <div className={cx('min-w-0 text-xs truncate', TONE[line.tone] || TONE.dim)} title={line.text}>{line.node || line.text}</div>}
            {badge && <span className="ml-auto shrink-0 inline-flex items-center">{badge}</span>}
          </div>
        )}
      </div>
    </div>
  )
}
