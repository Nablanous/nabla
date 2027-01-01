// 에이전트 상세 장착판의 Skills 묶음(D157 → D769) - 붙인 스킬마다 아이콘과 이름의 한 줄이다. 누르면 바로 아래에 Markdown 원문 전문이 열리고 고칠 수 있다(내장 에이전트는 읽기만).
// 다른 에이전트 · 팀이 그 스킬을 쓸 때만 그 이름 한 줄이 글 위에 선다. 설명은 툴팁이고, 도서관에 없는 스킬(missing)은 열 것이 없다.
// 스킬은 저장소의 파일이라 Save 는 바로 쓰지 않고 확인 창(RepositoryFileConfirm)을 거친다 - 고친 글은 그 스킬을 붙인 모든 에이전트 · 팀에 실린다.
// 저장은 열 때의 판(`version`)을 같이 보내고 그사이 다른 곳이 고쳤으면 409 다(skill_store.update). 저장이 끝나면 도서관을 다시 읽는다.
// 한 번 연 칸은 접어도 마운트해 둔다 - 접기만으로 고친 글이 말없이 사라지지 않고 떠남 보호에 남는다.
// 떼기(Detach)는 그 줄과 칸을 내리므로 저장하지 않은 글이 있으면 먼저 묻고 Discard 뒤에만 뗀다(칸마다의 표지는 `onDirty` 로 받아 부르는 쪽에도 그대로 넘긴다).
// 부르는 쪽이 `key={agentId}` 로 그려 에이전트가 바뀌면 열림도 걷힌다.
import { useRef, useState } from 'react'
import { api } from '../../api.js'
import { useAsk } from '../../components/AskBox.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { refreshSkills, useLiveSkills } from '../../lib/liveData.js'
import { Shown } from '../../lib/paneShown.js'
import { reasonText, skillByFile, skillLabel } from '../../lib/skills.js'
import { AddItem, EquipmentGroup, EquipmentItem } from './Equipment.jsx'
import TextFileEditor from './TextFileEditor.jsx'

// 스킬 상세(`GET /api/skills/{name}`) → 편집 칸의 글 한 편
const asDoc = (detail, readOnly, readOnlyTitle) => ({ ...detail, text: detail.content, editable: !readOnly, reason: readOnly ? readOnlyTitle : null })

// 이 에이전트 밖에서 이 스킬을 붙인 에이전트 · 팀
const othersOf = (usedBy, agentId) => [...(usedBy?.agents || []).filter((a) => a.id !== agentId), ...(usedBy?.teams || [])]

const othersNote = (n) => (n === 0 ? null : n === 1 ? '1 other agent or team uses this skill.' : `${n} other agents and teams use this skill.`)

function UsedBy({ users }) {
  if (!users.length) return null
  return (
    <div className="text-xs text-dim mb-1.5 break-words" data-testid="agent-skill-used-by">
      Also used by {users.map((u) => u.name || u.id).join(', ')}
    </div>
  )
}

// 이미 읽은 스킬 목록을 그대로 그리는 묶음(다른 컴퓨터의 상세는 이 PC 의 스킬 도서관을 읽지 않는다, D923)
export function SkillsEquipment({ items = [], max, busy = false, onAttach = null, onDetach = null, error = '' }) {
  const full = items.length >= max
  return (
    <EquipmentGroup title="Skills" testId="agent-skills" note={<StudioError error={error} className="equip-note" />}>
      {items.map((item) => (
        <div key={item.id} className="contents" data-testid="attached-skill" data-file={item.id}>
          <EquipmentItem item={{ key: `skill:${item.id}`, id: item.id, name: item.name || item.id, icon: 'skill' }}
            title={item.description || undefined} busy={busy}
            onRemove={onDetach ? () => onDetach(item.id) : null} removeLabel={`Detach ${item.name || item.id}`} />
        </div>
      ))}
      {onAttach && (
        <AddItem label="Add skill" onClick={onAttach} disabled={busy || full}
          title={full ? `At most ${max} skills` : 'Pick a skill from the library'} />
      )}
    </EquipmentGroup>
  )
}

export default function AgentSkills({ files = [], max, readOnly = false, readOnlyTitle = '', busy = false, onAttach, onDetach, onManage = null,
                                      agentId, agentName, onDirty = null, error = '' }) {
  const lib = useLiveSkills(true)
  const [open, setOpen] = useState({})       // 파일 → 열렸나. 한 번 연 파일은 열쇠가 남는다(접으면 거짓)
  const dirtyFiles = useRef({})              // 파일 → 그 칸에 저장하지 않은 글이 있나. 그리지 않고 떼기 앞에서만 읽는다
  const { askConfirm, askEl } = useAsk()
  const markDirty = (f, dirty) => { dirtyFiles.current[f] = dirty; onDirty?.(`skill:${f}`, dirty) }
  const detach = async (f) => {
    if (dirtyFiles.current[f] && !(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true }))) return
    onDetach(f)
  }
  const full = files.length >= max
  return (
    <EquipmentGroup title="Skills" onOpen={onManage} openTestId="agent-manage-skills" testId="agent-skills" note={<StudioError error={error} className="equip-note" />}>
      {files.map((f) => {
        const s = skillByFile(lib.skills, f)
        const label = skillLabel(s, f)
        const missing = lib.skills !== null && !s
        const expanded = !missing && open[f] === true
        const word = missing ? 'missing' : s?.draft ? 'draft' : ''
        const about = missing ? 'Not in the skill library — it is left out of the prompt'
          : s?.draft ? `Draft — still carried in prompts. ${reasonText(s.reasons[0])}` : s?.description
        return (
          <div key={f} className="contents" data-testid="attached-skill" data-file={f}>
            <EquipmentItem item={{ key: `skill:${f}`, id: f, name: label, icon: 'skill' }}
              word={word} title={about || undefined} busy={busy}
              {...(missing ? {} : { onClick: () => setOpen((cur) => ({ ...cur, [f]: !cur[f] })), 'aria-expanded': expanded, 'data-testid': 'agent-skill-toggle' })}
              onRemove={readOnly ? null : () => detach(f)} removeLabel={`Detach ${label}`} />
            {!missing && f in open && (
              <div className="equip-panel" hidden={!expanded}><Shown when={expanded}>
                <TextFileEditor testId="agent-skill" label={`Agent Hub · ${agentName} · Skill ${label}`} ariaLabel={`${label} file`}
                  load={() => api.skill(f).then((d) => asDoc(d, readOnly, readOnlyTitle))}
                  save={(text, baseVersion) => api.updateSkill(f, { content: text, base_version: baseVersion }).then((d) => asDoc(d, readOnly, readOnlyTitle))}
                  above={(doc) => <UsedBy users={othersOf(doc.used_by, agentId)} />}
                  confirm={(doc) => ({ body: `This edit will also modify the file for ${label} in the repository.`,
                                       note: othersNote(othersOf(doc.used_by, agentId).length) })}
                  onSaved={() => refreshSkills(true)} onDirty={(dirty) => markDirty(f, dirty)} />
              </Shown></div>
            )}
          </div>
        )
      })}
      <AddItem label="Add skill" onClick={onAttach} disabled={readOnly || busy || full}
        title={readOnly ? readOnlyTitle : full ? `At most ${max} skills` : 'Pick a skill from the library'} />
      {askEl}
    </EquipmentGroup>
  )
}
