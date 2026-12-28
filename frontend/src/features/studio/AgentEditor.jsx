// Studio › Agents 의 폼(D769) - 하네스가 무엇이든 같은 틀이다: 머리의 얼굴과 이름, 지시, 설정(어디서 도는가 · 모델 · 권한), 장착한 것(앱 · 스킬 · 도구), 접힌 Advanced, 저장 줄.
// 하네스마다 다른 줄은 HarnessAgentForm.jsx(아홉 하네스)와 DshAgentForm.jsx(옛 DeepSeek harness 편)가 채운다.
import { useEffect, useRef, useState } from 'react'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame, { DETAIL_FACE } from '../../components/DetailFrame.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { useAgentPicture } from '../../lib/agentPictures.js'
import { refreshRegistry } from '../../lib/liveData.js'
import { NEW_DOCUMENT_VERSION } from '../../lib/repositoryMerge.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import AgentPicturePicker, { saveAgentPicture, useNewFace } from '../agent-hub/AgentPicturePicker.jsx'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { AppsRow, FileField, RunsOn, SkillsRow, TextField } from './AgentFormParts.jsx'
import { TEXT_MAX, agentIdOf } from './agentForm.js'
import { Checked, HeadFields, SaveRow } from './EditorParts.jsx'

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)
const draftOf = (agent, settings) => ({
  name: agent?.name || '', description: agent?.description || '', instructions: agent?.instructions || '', id: agent?.id ?? null,
  knowledge: { soul: agent?.knowledge?.soul || null, skills: agent?.knowledge?.skills || [], rubric: agent?.knowledge?.rubric || null }, settings,
})

/**
 * 폼의 값과 저장. `agent` - 고칠 편(`GET /api/registry/studio-harnesses/{id}` 의 답, 없으면 새 에이전트) · `settingsOf(저장된 설정)` - 폼의 설정 · `carry` - 하네스를 바꾸며 들고 온 글 ·
 * `problemsOf(값, 쓰인 id)` - 막는 까닭 · `send(본문, 설정)` - 저장하는 문 · `settle(설정)` - 저장된 뒤 남길 설정(한 번만 보내는 값을 비운다) · `onSaved(편, 얼굴을 저장하지 못한 까닭)`.
 * 저장한 뒤에도 폼은 그대로 서고, 다른 곳에서 바뀐 편은 고친 것이 없을 때만 새 값으로 갈아 끼운다(고친 것이 있으면 저장이 판 충돌로 막힌다)
 */
export function useAgentForm({ harness, agent, settingsOf, carry = null, taken, problemsOf, send, settle = (settings) => settings, onSaved }) {
  const [start, setStart] = useState(() => draftOf(agent, settingsOf(agent?.settings)))
  const [draft, setDraft] = useState(() => ({ ...start, ...carry }))
  const [tries, setTries] = useState(0)                      // 막힌 저장의 수 - 한 번이라도 눌렀으면 까닭이 칸 아래에 선다
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saves, setSaves] = useState(0)
  const version = useRef(agent?.base_version || NEW_DOCUMENT_VERSION)
  const used = taken.filter((id) => id !== agent?.id)
  const saved = useAgentPicture(agent?.id || '')
  const fresh = useNewFace(draft)
  const face = (agent && saved) || fresh.face
  const dirty = !same(draft, start) || Boolean(!agent && fresh.chosen)
  useDirtyGuard({ label: `Studio · ${draft.name.trim() || 'New agent'}`, dirty })

  const reset = () => {
    const next = draftOf(agent, settingsOf(agent.settings))
    version.current = agent.base_version
    setStart(next); setDraft(next); setTries(0); setError('')
  }
  useEffect(() => { if (agent && agent.base_version !== version.current && !dirty) reset() }, [agent])  // eslint-disable-line react-hooks/exhaustive-deps

  const problems = tries ? problemsOf(draft, used) : {}
  const save = async () => {
    setTries(tries + 1)
    if (Object.keys(problemsOf(draft, used)).length) return
    setBusy(true); setError('')
    const { settings, id, ...fields } = draft
    const body = {
      ...fields, name: draft.name.trim(), description: draft.description.trim(), instructions: draft.instructions.trim(),
      harness: harness.id, id: agent?.id || id || agentIdOf(draft.name, used), base_version: version.current,
    }
    try {
      const doc = await send(body, settings)
      version.current = doc.base_version
      const faceProblem = agent ? '' : await saveAgentPicture(doc.id, face).then(() => '', (err) => studioError(err, { doing: 'save the picture' }).line)
      if (agent) {
        // 저장하는 동안 더 친 것은 그대로 고친 것으로 남는다
        setStart({ ...draft, settings: settle(settings) })
        setDraft((now) => ({ ...now, settings: now.settings === settings ? settle(settings) : now.settings }))
        setSaves(saves + 1); setTries(0); setBusy(false)
      }
      await refreshRegistry(true).catch(() => {})
      onSaved({ ...doc, name: body.name }, faceProblem)
    } catch (err) { setError(studioError(err, { doing: 'save the agent' })); setBusy(false) }
  }
  return {
    draft, face, problems, tries, dirty, busy, error, saves, save, reset, taken: used,
    set: (patch) => setDraft((now) => ({ ...now, ...patch })),
    setSettings: (patch) => setDraft((now) => ({ ...now, settings: { ...now.settings, ...patch } })),
    pickFace: agent ? (next) => saveAgentPicture(agent.id, next) : fresh.pick,
    // 하네스를 바꿔도 남는 글
    carried: () => ({ name: draft.name, description: draft.description, instructions: draft.instructions, knowledge: draft.knowledge }),
  }
}

/**
 * `settings` - `Runs on` 아래의 줄들 · `servers` - 붙일 수 있는 MCP 서버(없는 하네스면 null) · `kit` - 도구의 줄 · `children` - 하네스만의 묶음 · `advanced` - 접힌 줄들 ·
 * `advancedProblem` - 접힌 칸에 막는 까닭이 있다 · `files` - 지식 파일 `{ souls, rubrics }` · `strip` - 머리 아래의 알림 · `onOpenStudio(보기, 대상)`
 */
export default function AgentEditor({ form, harness, agent = null, settings, servers = null, kit = null, children = null, advanced = null, advancedProblem = false, files, strip = null, actions = null,
  onChangeHarness = null, onCancel, onBack = null, onOpenStudio, blocked = false }) {
  const { draft, set, setSettings, problems } = form
  const [open, setOpen] = useState(false)
  const setKnowledge = (patch) => set({ knowledge: { ...draft.knowledge, ...patch } })
  const stuck = advancedProblem || Boolean(problems.id)
  // 접힌 칸이 막으면 편다 - 사람이 다시 접어 두고 저장을 눌러도 편다
  useEffect(() => { if (stuck) setOpen(true) }, [stuck, form.tries])
  return (
    <DetailFrame testId="agent-editor" data-harness={harness.id} outerTitle={draft.name || 'New agent'} onBack={onBack} backLabel="Back to the list" actions={actions}
      face={<AgentPicturePicker agent={{ id: harness.id, harness_id: harness.id }} picture={form.face} size={DETAIL_FACE} onPick={form.pickFace} />}
      fields={<HeadFields nameLabel="Agent name" nameMax={80} name={draft.name} about={draft.description} problems={problems} aboutMax={300} aboutPlaceholder="What is it for?" autoFocus={!agent}
        onName={(name) => set({ name })} onAbout={(description) => set({ description })} />}>
      {strip}
      <div className="settings-group">
        <BoardRow title="Instructions" text>
          <Checked problem={problems.instructions}>
            <textarea className="input board-input" data-tall aria-label="Instructions" placeholder="How it works, what it checks, what it returns" maxLength={TEXT_MAX} value={draft.instructions}
              onChange={(event) => set({ instructions: event.target.value })} data-testid="agent-instructions" />
          </Checked>
        </BoardRow>
      </div>
      <div className="settings-group">
        <RunsOn harness={harness} onChange={onChangeHarness} />
        {settings}
      </div>
      <div className="settings-group">
        {servers && <AppsRow servers={servers} value={draft.settings.mcp} onChange={(mcp) => setSettings({ mcp })} onManage={() => onOpenStudio('apps', { kind: 'servers' })} />}
        <SkillsRow files={draft.knowledge.skills} onChange={(skills) => setKnowledge({ skills })} onOpenSkills={() => onOpenStudio('skills')} />
        {kit}
      </div>
      {children}
      <CollapsibleGroup title="Advanced" testId="agent-form-advanced" defaultOpen={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
        <TextField title="Agent ID" value={draft.id ?? (draft.name.trim() ? agentIdOf(draft.name, form.taken) : '')} readOnly={Boolean(agent)} problem={problems.id} testId="agent-id" className="input font-mono" spellCheck={false}
          onChange={(id) => set({ id: id.trim() || null })} />
        <FileField title="Persona" files={files.souls} value={draft.knowledge.soul} onChange={(soul) => setKnowledge({ soul })} testId="agent-soul" />
        <FileField title="Rubric" files={files.rubrics} value={draft.knowledge.rubric} onChange={(rubric) => setKnowledge({ rubric })} testId="agent-rubric" />
        {advanced}
      </CollapsibleGroup>
      <StudioError error={form.error} surface="card" />
      {(!agent || form.dirty) && (
        <SaveRow busy={form.busy} disabled={blocked} label={agent ? 'Save' : 'Create'} onCancel={agent ? form.reset : onCancel} onSave={form.save} testId="agent-save" />
      )}
    </DetailFrame>
  )
}
