// 팀 모양 그림(D769) - 팀원의 얼굴을 선으로 이어 누가 누구와 어떤 차례로 일하는지 한눈에 보인다. 자리와 선은 teamShape.js 가 짓고 이 파일은 그리기만 한다.
//   동적 팀     리더의 큰 얼굴 아래에 팀원이 나란히 선다. 이름은 에이전트, 둘째 줄은 맡은 역할이다
//   워크플로    단계가 왼쪽에서 오른쪽으로 선다. 이름은 하는 일, 둘째 줄은 맡은 에이전트다. 되돌아가는 선은 점선이고, 사람이 먼저 답하는 선에는 사람 표지가 선다
// 칸은 여는 단추 하나(`onOpen`)와 호버 · 포커스에만 서는 `⋯`(`items`)다. 에이전트가 아닌 단계(사람 승인 · 함수 · 중첩 팀)는 옅은 동그라미 안의 아이콘이다.
// 그림이 화면보다 넓으면 그림만 옆으로 구른다.
import { useMemo } from 'react'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import AgentPicture from '../../components/AgentPicture.jsx'
import IconButton from '../../components/IconButton.jsx'
import { StepFace } from '../../components/ToolIcon.jsx'
import { IconMore, IconUser } from '../../components/icons.jsx'
import { useContextMenu } from '../../lib/useContextMenu.js'
import { SHAPE, flowShape, teamFlow, treeShape } from './teamShape.js'

const STEPS = { org: 'team', human: 'person', function: 'function', method: 'method' }
const NOBODY = { icon: 'bot', color: 'white' }

function Face({ member, size }) {
  if (STEPS[member.kind]) return <StepFace name={STEPS[member.kind]} size={size} className={member.kind === 'method' ? 'opacity-50' : ''} />
  if (member.kind === 'unassigned') return <AgentPicture picture={NOBODY} size={size} className="opacity-40" />
  return <AgentAvatar agent={member.agent} agentRef={member.agentRef} size={size} />
}

function Cell({ member, at, cell, lead = false }) {
  const items = member.items?.length ? member.items : null
  const menu = useContextMenu(items)
  const openTitle = [member.name, member.title].filter((v, i, arr) => v && !arr.slice(i + 1).some((other) => other?.includes(v))).join(' · ')
  return (
    <li className="shape-cell" data-testid="team-member" data-node-id={member.id} data-lead={lead || undefined} data-tight={cell === SHAPE.tight || undefined}
      style={{ left: at.x, top: at.y, width: cell.w, paddingTop: cell.pad }} {...(items ? menu.rowProps(items) : {})}>
      {member.onOpen && <button type="button" className="shape-open" onClick={member.onOpen} title={openTitle} aria-label={member.sub ? `${member.name} (${member.sub})` : member.name} />}
      <span className="shape-face" style={{ height: cell.face }} aria-hidden="true"><Face member={member} size={cell.face} /></span>
      <span className="shape-name" title={member.name} dir="auto">{member.name}</span>
      {member.sub && <span className={`shape-sub${member.warn ? ' text-err' : ''}`} title={member.sub}>{member.sub}</span>}
      {items && <span className="shape-more"><IconButton label={member.menuLabel} icon={IconMore} {...menu.buttonProps(items, 'cell', { align: 'start' })} /></span>}
      {menu.element}
    </li>
  )
}

function Canvas({ width, height, label, tree = false, children }) {
  return (
    <div className="shape-scroll">
      <ul className="shape" data-tree={tree || undefined} style={{ width, height }} aria-label={label}>{children}</ul>
    </div>
  )
}

// 팀원의 둘째 줄은 맡은 역할이라 낱말 몇 개다 - 1024px 창에서도 그림이 구르지 않는 만큼 칸을 넓히고 두 줄까지 보인다
const TREE_ROOM = 564
const ROLE_LINE = 8
const memberCell = (count) => ({ ...SHAPE.cell, h: SHAPE.cell.h + ROLE_LINE, w: Math.max(SHAPE.cell.w, Math.min(184, Math.floor(TREE_ROOM / count) - SHAPE.treeGap)) })

/** 리더와 팀원 - `members` 의 첫째가 리더다 */
export function LeadShape({ members, label = 'Members' }) {
  const [lead, ...rest] = members
  const [cell, shape] = useMemo(() => {
    const size = memberCell(Math.max(rest.length, 1))
    return [size, treeShape(rest.length, { cell: size })]
  }, [rest.length])
  if (!lead) return null
  return (
    <Canvas width={shape.width} height={shape.height} label={label} tree>
      <svg className="shape-lines" width={shape.width} height={shape.height} aria-hidden="true"><path d={shape.path} /></svg>
      <Cell member={lead} at={shape.lead} cell={SHAPE.lead} lead />
      {rest.map((member, i) => <Cell key={member.id} member={member} at={shape.cells[i]} cell={cell} />)}
    </Canvas>
  )
}

/** 차례가 정해진 단계 - `graph` 의 노드마다 `members` 의 같은 id 가 선다 */
export function FlowShape({ graph, members, label = 'Steps' }) {
  const [cell, shape] = useMemo(() => {
    const flow = teamFlow(graph)
    const size = flow.rows > 2 ? SHAPE.tight : SHAPE.cell
    return [size, flow.places.length ? flowShape(flow.places, flow.links, { cell: size }) : null]
  }, [graph])
  if (!shape) return null
  const byId = new Map(members.map((member) => [member.id, member]))
  return (
    <Canvas width={shape.width} height={shape.height} label={label}>
      <svg className="shape-lines" width={shape.width} height={shape.height} aria-hidden="true">
        {shape.links.map((link) => (
          <g key={`${link.from}>${link.to}:${link.back}`} data-link={link.back ? 'back' : 'next'} data-from={link.from} data-to={link.to}>
            <path d={link.path} strokeDasharray={link.back ? '3 4' : undefined} />
            <path d={link.tip} />
          </g>
        ))}
      </svg>
      {shape.cells.map((at) => byId.has(at.id) && <Cell key={at.id} member={byId.get(at.id)} at={at} cell={cell} />)}
      {shape.links.filter((link) => link.note || link.approval).map((link) => (
        <li key={`note:${link.from}>${link.to}:${link.back}`} className="shape-note" style={{ left: link.at[0], top: link.at[1] }}>
          {link.approval && <span role="img" aria-label="Asks you first" title="Asks you first" data-testid="team-approval"><IconUser size={14} /></span>}
          {link.note && <span className="truncate" title={link.note}>{link.note}</span>}
        </li>
      ))}
    </Canvas>
  )
}
