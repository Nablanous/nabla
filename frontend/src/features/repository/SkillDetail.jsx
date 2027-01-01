// 스킬 한 편의 상세(D157 · D769) - 무엇을 하는 스킬이고 누가 쓰는가. 틀은 에이전트 · 도구의 상세와 같다(DetailFrame + 장착판).
// 세 절이 없는 편은 머리를 뺀 본문을 그린다. 읽기 전용 묶음의 편(`read_only` - 확장의 묶음 제공자가 읽은 편, dev 판에서는 Del 의 스킬 D557, Skills.jsx 의
// `repositoryGroups()`)과 고치는 길이 닫힌 세션(이 PC 에서 앱을 연 멤버, D504)에는 손잡이가 없다.
import { useState } from 'react'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame from '../../components/DetailFrame.jsx'
import Markdown from '../../components/Markdown.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { IconPencil, IconTrash, IconUsers } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { noteText, skillBody } from '../../lib/skills.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import Fact from '../studio/Fact.jsx'
import AttachmentTarget from './AttachmentTarget.jsx'
import Holders from './Holders.jsx'
import SkillStatus from './SkillStatus.jsx'

const PARTS = [['task', 'Task'], ['procedure', 'Procedure'], ['checks', 'Checks']]
// 도구가 필요 없다는 뜻의 머리 값 - 그리지 않는다
const NOTHING = /^(none|없음|-)?$/i

export default function SkillDetail({ skill, roster, problem = null, onEdit, onFix, onDelete, onBack = null }) {
  const [adding, setAdding] = useState(false)
  const editable = useRouteOpen('PUT', `/api/skills/${encodeURIComponent(skill.name)}`)
  const inGroup = !!skill.read_only
  const readOnly = inGroup || !editable
  const name = skill.title || skill.name
  const parts = skill.parts || {}
  const whole = (skill.reasons || []).includes('no_head') || !PARTS.some(([key]) => parts[key])
  const body = whole ? skillBody(skill) : ''
  const needs = NOTHING.test((skill.tools || '').trim()) ? '' : skill.tools
  const notes = (skill.notes || []).map(noteText).filter(Boolean)
  const used = skill.used_by || {}
  const stuck = skill.draft || skill.too_large
  const status = [
    skill.draft && <SkillStatus key="draft" skill={skill} onFix={readOnly ? null : onFix} />,
    inGroup && <span key="group">{skill.group}</span>,
    inGroup && <span key="read-only">Read only</span>,
    skill.visibility === 'internal' && <span key="internal" title="People you share this Nabla with don't see it">Internal</span>,
  ].filter(Boolean)
  const menu = [
    { id: 'team', label: 'Add to a team member…', icon: IconUsers, disabled: stuck, title: stuck ? 'Finish the draft first' : undefined, testId: 'skill-add-team', onSelect: () => setAdding(true) },
    { id: 'delete', label: 'Delete', icon: IconTrash, danger: true, testId: 'skill-delete', onSelect: onDelete },
  ]
  return (
    <DetailFrame testId="skill-detail" data-skill={skill.name} titleAs="h2" title={name} outerTitle={name} blurb={skill.description} status={status.length ? status : null}
      onBack={onBack} backLabel="Back to the list" mark="skill"
      actions={!readOnly && (
        <>
          <Button icon={IconPencil} onClick={onEdit} disabled={skill.too_large} title={skill.too_large ? 'Larger than 256 KB - edit the file outside Nabla' : undefined}>Edit</Button>
          <MoreButton items={menu} label="More actions for this skill" testId="skill-detail-more" />
        </>
      )}>
      <StudioError error={problem} surface="card" />
      <div className="settings-group">
        {!inGroup && (
          <Holders field="skills" value={skill.file} roster={roster} agents={(used.agents || []).map((agent) => agent.id)} teams={used.teams || []}
            block={stuck && !readOnly ? 'Finish the draft to add it to an agent' : ''} readOnly={readOnly} />
        )}
        {skill.when_to_use && <BoardRow title="When to use" text><p className="board-text">{skill.when_to_use}</p></BoardRow>}
        {needs && <BoardRow title="Needs" text><p className="board-text">{needs}</p></BoardRow>}
        {whole
          ? body && <BoardRow title="Text" text testId="skill-content"><Markdown>{body}</Markdown></BoardRow>
          : PARTS.filter(([key]) => parts[key]).map(([key, label]) => <BoardRow key={key} title={label} text testId={`skill-part-${key}`}><Markdown>{parts[key]}</Markdown></BoardRow>)}
      </div>
      <CollapsibleGroup title="Advanced" testId="skill-advanced">
        <dl className="library-facts">
          <Fact name="Skill ID">{skill.name}</Fact>
          {skill.tags?.length > 0 && <Fact name="Tags" plain>{skill.tags.join(', ')}</Fact>}
          {skill.chars > 0 && <Fact name="Size" plain>{skill.chars.toLocaleString('en-US')} characters</Fact>}
          {inGroup && <Fact name="Source">{skill.path}</Fact>}
          {notes.map((note, index) => <Fact key={note} name={index ? '' : 'Notes'} plain>{note}</Fact>)}
        </dl>
      </CollapsibleGroup>
      {adding && <AttachmentTarget field="skills" value={skill.file} title={name} onClose={() => setAdding(false)} />}
    </DetailFrame>
  )
}
