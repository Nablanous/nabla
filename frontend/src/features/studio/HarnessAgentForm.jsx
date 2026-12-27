// Studio › Agents - 명령줄 하네스 아홉(Hermes · Claude Code · Codex · OpenCode · Kimi · Grok · Gemini · Pi · Prime Agent)의 폼(D769). 무엇을 고를 수 있고 어느 칸에 저장되는지는
// agentForm.js 의 표가 정하고, 문은 서버(backend/studio_harness_builders.py)다.
import { api } from '../../api.js'
import { useLiveSkills } from '../../lib/liveData.js'
import AgentEditor, { useAgentForm } from './AgentEditor.jsx'
import { ChoiceField, KitRow, ModelField, SwitchRows, TextField } from './AgentFormParts.jsx'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { PROMPT_WORDS, advancedRows, agentProblems, choosesPrompt, effortChoice, formSettings, inAdvanced, kitRows, limitsOf, listsOf, modeChoice, runsAs, savedSettings, takesApps, usesProvider } from './agentForm.js'

/** `catalog` - `api.studioHarnessCatalog()` 의 답 · 나머지는 AgentEditor 와 같다 */
export default function HarnessAgentForm({ harness, catalog, agent = null, carry = null, taken, onSaved, onChangeHarness = null, notice = null, ...rest }) {
  useLiveSkills(true)
  const id = harness.id
  const options = catalog.options[id]
  const form = useAgentForm({
    harness, agent, carry, taken, onSaved, settingsOf: (saved) => formSettings(id, saved, options), problemsOf: (draft, used) => agentProblems(id, draft, used),
    send: (body, settings) => api.saveStudioHarnessAgent({ ...body, settings: savedSettings(id, settings) }),
  })
  const { problems, setSettings: set } = form
  const s = form.draft.settings
  const effort = effortChoice(id, options)
  const mode = modeChoice(id, options)
  const switches = advancedRows(id, s)
  // 붙인 지식까지 합친 전문 - 적은 지시와 같으면 보일 것이 없다
  const prompt = agent?.artifact_preview?.trim()

  const settings = (
    <>
      {usesProvider(id) && <TextField title="Provider" placeholder="Default" spellCheck={false} value={s.provider} problem={problems.provider} onChange={(provider) => set({ provider })} testId="agent-provider" />}
      <ModelField value={s.model} models={harness.models} problem={problems.model} onChange={(model) => set({ model })} />
      {effort && <ChoiceField title="Effort" value={s[effort.key]} options={effort.options} onChange={(value) => set({ [effort.key]: value })} testId="agent-effort" />}
      {mode && <ChoiceField title="Permission" value={s[mode.key]} options={mode.options} onChange={(value) => set({ [mode.key]: value })} testId="agent-permission" />}
      {id === 'hermes' && !agent && options.profiles.length > 0 && (
        <ChoiceField title="Copy from" value={s.source_profile} onChange={(source_profile) => set({ source_profile })} testId="agent-profile"
          options={[{ value: '', label: 'Nothing' }, ...options.profiles.map((profile) => ({ value: profile.name, label: profile.name }))]} />
      )}
      {id === 'hermes' && (
        <SwitchRows rows={[{ key: 'connect_personal', name: 'Add to Personal agents', on: s.connect_personal, turn: (connect_personal) => ({ connect_personal }) }]} onChange={set} />
      )}
    </>
  )
  const advanced = (
    <>
      {choosesPrompt(id) && <ChoiceField title={`${harness.name}'s own prompt`} value={s.prompt_mode} options={PROMPT_WORDS} onChange={(prompt_mode) => set({ prompt_mode })} testId="agent-prompt-mode" />}
      {runsAs(id) && <ChoiceField title="Runs as" value={s.mode} options={runsAs(id)} onChange={(next) => set({ mode: next })} testId="agent-runs-as" />}
      {limitsOf(id, s).map(({ key, name }) => <TextField key={key} title={name} inputMode="numeric" placeholder="Default" value={s[key]} problem={problems[key]} onChange={(value) => set({ [key]: value })} testId={`agent-${key}`} />)}
      {listsOf(id).map(({ key, name }) => <TextField key={key} title={name} placeholder="All" className="input font-mono" spellCheck={false} value={s[key]} problem={problems[key]} onChange={(value) => set({ [key]: value })} testId={`agent-${key}`} />)}
      <SwitchRows rows={switches} onChange={set} />
      {prompt && prompt !== agent.instructions.trim() && <BoardRow title="Full prompt" text><pre className="exact-text">{prompt}</pre></BoardRow>}
    </>
  )
  return (
    <AgentEditor form={form} harness={harness} agent={agent} files={catalog.knowledge} settings={settings} servers={takesApps(id) ? catalog.mcp : null} kit={<KitRow rows={kitRows(id, s, options)} onChange={set} />}
      strip={notice} advanced={advanced} advancedProblem={inAdvanced(id, problems)} onChangeHarness={onChangeHarness && (() => onChangeHarness(form.carried()))} {...rest} />
  )
}
