// 스킬 붙이기(D157) — 에이전트 상세 · 새 에이전트 창 · Studio 캔버스의 노드가 같이 쓰는 두 부품. 저장소에 **이미 있는** 편만 고른다 — 여기서 만들지 않는다.
//   · AttachedSkills — 붙은 편의 줄과 `Add skill` 단추.
//   · SkillPickerDialog — 저장소에서 하나 고르기(PickDialog). 이미 붙은 편은 체크가 서고, 초안 · 가득 참은 눌리지 않고 까닭이 흐린 글로 선다. Studio 도구의 파일은 고를 것이 아니다.
// 저장은 부르는 쪽이 한다(에이전트는 로스터 저장 — 서버가 새로 붙인 이름을 다시 잰다, 노드는 팀 편집).
// 이미 붙은 초안은 그대로 실린다(K1a-D6) — 표지만 단다.
import PickDialog from '../../components/PickDialog.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { IconBook, IconPlus } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { refreshSkills, useLiveSkills } from '../../lib/liveData.js'
import { attachBlock, onlySkills, reasonText, skillByFile, skillLabel } from '../../lib/skills.js'
import { studioError } from '../../lib/studioError.js'
import AttachedRow from './AttachedRow.jsx'

/** 이미 읽은 후보 목록에서 하나 고르기 - 다른 컴퓨터의 스킬을 고를 때 이 PC 의 저장소를 읽지 않는다(D923) */
export function SkillChoicesDialog({ choices = [], attached = [], max, title = 'Add skill', onPick, onClose, footer = null }) {
  const full = attached.length >= max
  const rows = choices.map((skill) => {
    const held = attached.includes(skill.id)
    const block = held ? '' : full ? `At most ${max} skills` : ''
    return {
      key: skill.id, name: skill.name || skill.id, about: skill.description, held, block, title: block || skill.description,
      face: <ToolIcon name="skill" />, testId: `pick-skill-${skill.id}`,
      text: [skill.id, skill.name, skill.description].filter(Boolean).join(' '),
    }
  })
  return (
    <PickDialog title={title} noun={['skill', 'skills']} testId="skill-picker" trail={`${attached.length}/${max}`} rows={rows}
      emptyIcon={IconBook} emptyTitle="No skills in the library" footer={footer}
      onPick={(row) => onPick(row.key)} onClose={onClose} />
  )
}

export function SkillPickerDialog({ attached = [], max, title = 'Add skill', onPick, onClose, onOpenSkills = null }) {
  const lib = useLiveSkills(true)
  const rows = onlySkills(lib.skills)?.map((skill) => {
    const held = attached.includes(skill.file)
    const block = held ? '' : attachBlock(skill, { attached, max })
    return {
      key: skill.file, name: skill.title || skill.name, about: skill.description, held, block: block.split(' — ')[0], title: block || skill.description,
      face: <ToolIcon name="skill" />, testId: `pick-skill-${skill.name}`,
      text: [skill.name, skill.title, skill.description, skill.when_to_use, skill.tools, ...(skill.tags || [])].join(' '),
    }
  }) ?? null
  const failed = !lib.skills && lib.error
  return (
    <PickDialog title={title} noun={['skill', 'skills']} testId="skill-picker" trail={`${attached.length}/${max}`} rows={rows}
      error={failed ? studioError(failed, { doing: 'load the skills' }) : null} onRetry={() => refreshSkills(true).catch(() => {})}
      emptyIcon={IconBook} emptyTitle="No skills in the library" emptyAction={onOpenSkills && <Button variant="primary" onClick={() => { onClose(); onOpenSkills() }}>Open Skills</Button>}
      onPick={(row) => onPick(row.key)} onClose={onClose} />
  )
}

// `readOnly` 는 고칠 수 없는 자리(출하 에이전트 — 떼기 단추가 없다), `busy` 는 저장 중(단추는 그대로, 눌리지 않는다)
export function AttachedSkills({ files = [], max, readOnly = false, readOnlyTitle = '', busy = false, onAttach, onDetach, testId }) {
  const lib = useLiveSkills(true)
  const full = files.length >= max
  return (
    <div data-testid={testId}>
      {files.map((file) => {
        const skill = skillByFile(lib.skills, file)
        const missing = lib.skills !== null && !skill
        return (
          <AttachedRow key={file} icon="skill" name={skillLabel(skill, file)} word={missing ? 'missing' : skill?.draft ? 'draft' : ''}
            title={missing ? 'Not in the skill library — it is left out of the prompt' : skill?.draft ? `Draft — still carried in prompts. ${reasonText(skill.reasons[0])}` : skill?.description}
            busy={busy} onRemove={readOnly ? null : () => onDetach(file)} data-testid="attached-skill" data-file={file} />
        )
      })}
      <Button size="sm" icon={IconPlus} className="-ml-1.5" onClick={onAttach} disabled={readOnly || busy || full}
        title={readOnly ? readOnlyTitle : full ? `At most ${max} skills` : 'Pick a skill from the library'}>Add skill</Button>
    </div>
  )
}
