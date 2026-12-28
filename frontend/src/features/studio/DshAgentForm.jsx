// Studio › Agents - DeepSeek harness(dsh)의 옛 폼(D96 · D187 → D769). 이 폼으로 지어 둔 편을 고칠 때만 선다: 이 편은 Chat 에서도 팀에서도 돌지 않아 새 에이전트는 다른 공급자처럼 New agent
// 창이 짓고(HarnessPicker.jsx, D880), 여기서는 `Make again` 이 적힌 글을 그 창으로 옮긴다. 고를 것은 이 PC 의 dsh 가 말한 것이다(`api.harnessCatalog()` 가 dsh 를 한 번 부르므로 몇 초 걸린다) - 목록을 화면에 적으면
// dsh 의 판이 오를 때마다 갈라진다. 셈은 dshForm.js, 문은 backend/harness.py 다. API 키의 값은 저장 요청에만 실리고 서버가 dsh 의 자격 파일로 보낸다(화면 · 에이전트 문서에는 이름만).
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import { DetailPending } from '../../components/DetailFrame.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button, Notice } from '../../components/ui/index.js'
import { studioError, testFailure } from '../../lib/studioError.js'
import AgentEditor, { useAgentForm } from './AgentEditor.jsx'
import { ChoiceField, Kit, KitRow, TextField } from './AgentFormParts.jsx'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { dshBody, dshProblems, dshSettings, keyNameOf, permissionChoices, pluginGroups, presetChoices } from './dshForm.js'

const OTHER = 'other:'

/** 모델 - dsh 의 후보에서 고르거나 제공자와 이름을 직접 적는다 */
function DshModel({ settings, options, problems, onChange }) {
  const known = options.model_presets.findIndex((one) => one.provider === settings.provider && one.model === settings.model)
  const [typing, setTyping] = useState(known < 0)
  return (
    <>
      {options.model_presets.length > 0 && (
        <ChoiceField title="Model" value={typing || known < 0 ? OTHER : String(known)} testId="agent-model"
          options={[...options.model_presets.map((one, at) => ({ value: String(at), label: one.label || one.model })), { value: OTHER, label: 'Other…' }]}
          onChange={(value) => {
            setTyping(value === OTHER)
            if (value !== OTHER) onChange({ provider: options.model_presets[value].provider, model: options.model_presets[value].model })
          }} />
      )}
      {(typing || known < 0) && (
        <>
          <TextField title="Provider" spellCheck={false} value={settings.provider} problem={problems.provider} onChange={(provider) => onChange({ provider })} testId="agent-provider" />
          <TextField title="Model name" spellCheck={false} value={settings.model} problem={problems.model} onChange={(model) => onChange({ model })} testId="agent-model-name" />
        </>
      )}
    </>
  )
}

/** API 키 - 이미 있으면 가린 값이 자리에 보이고, 비워 두면 그대로다. `saves` - 저장할 때마다 다시 읽는다 */
function KeyField({ name, saves, value, onChange }) {
  const [state, setState] = useState(null)
  useEffect(() => {
    let stale = false
    setState(null)
    api.credential('dsh', name).then((got) => { if (!stale) setState(got) }, () => {})
    return () => { stale = true }
  }, [name, saves])
  return (
    <TextField title="API key" type="password" className="input font-mono" spellCheck={false} value={value} onChange={onChange} testId="agent-key"
      placeholder={state?.configured ? state.masked : ''} hint={state?.configured ? 'Leave blank to keep the saved key' : undefined} />
  )
}

/** 저장한 에이전트를 한 번 띄워 짧은 답을 받는다 */
function useCheck(agentId) {
  const [state, setState] = useState({ busy: false, result: null, error: null })
  const run = async () => {
    setState({ busy: true, result: null, error: null })
    try {
      const result = await api.verifyHarnessAgent(agentId)
      setState({ busy: false, result: result.ok ? result : null, error: result.ok ? null : testFailure(result.reason) })
    } catch (err) { setState({ busy: false, result: null, error: testFailure(err) }) }
  }
  return { ...state, run, clear: () => setState({ busy: false, result: null, error: null }) }
}

function Form({ harness, options, files, agent, taken, onSaved, onRemake, actions = null, notice = null, ...rest }) {
  const form = useAgentForm({
    harness, agent, taken, onSaved, settingsOf: (saved) => dshSettings(saved, options), problemsOf: (draft, used) => dshProblems(draft, used, options),
    send: (body, settings) => api.saveHarnessAgent({ ...body, ...dshBody(settings, options) }), settle: (settings) => ({ ...settings, key: '' }),
  })
  const check = useCheck(agent.id)
  const { problems, setSettings: set } = form
  const s = form.draft.settings
  const keyName = keyNameOf(s, options)
  const { tools, groups } = pluginGroups(s, options)
  const settings = (
    <>
      {options.presets.length > 0 && <ChoiceField title="Start from" value={s.preset} options={presetChoices(options)} onChange={(preset) => set({ preset })} testId="agent-preset" />}
      <DshModel settings={s} options={options} problems={problems} onChange={set} />
      <ChoiceField title="Permission" value={s.permission} options={permissionChoices(options)} onChange={(permission) => set({ permission })} testId="agent-permission" />
      {keyName && <KeyField name={keyName} saves={form.saves} value={s.key} onChange={(key) => set({ key })} />}
    </>
  )
  return (
    <AgentEditor form={form} harness={harness} agent={agent} files={files} settings={settings} servers={options.mcp.supported ? options.mcp.servers : null} kit={<KitRow rows={tools} onChange={set} />}
      advancedProblem={Boolean(problems.keyName)} {...rest}
      actions={<>{!form.dirty && <Button onClick={check.run} busy={check.busy} title="Starts the agent and sends one short message" data-testid="agent-check">Check it runs</Button>}{actions}</>}
      strip={<>
        {notice || (!options.available && <StudioError error={{ line: 'Update dsh first', detail: options.reason }} surface="card" />)}
        <Notice tone="warn" title="Make it again to use it in Chat" action={{ label: 'Make again', onClick: onRemake, testId: 'agent-remake' }} testId="agent-old-form" />
        {/* 폼이 설정을 적기 전에 지은 편 - 화면의 값은 처음 값이고, 지금 도는 설정은 Advanced 의 dsh file 이 보인다 */}
        {!agent.settings && <Notice tone="warn" title="Saving replaces its dsh file" testId="agent-replaces" />}
        {check.result && <Notice title={`Works · ${check.result.seconds}s`} detail={check.result.answer} onClose={check.clear} testId="agent-check-result" />}
        <StudioError error={check.error} surface="card" />
      </>}
      advanced={<>
        <TextField title="Key name" className="input font-mono" spellCheck={false} value={keyName} problem={problems.keyName} onChange={(value) => set({ keyName: value.trim() })} testId="agent-key-name" />
        {agent.patch && <BoardRow title="dsh file" text><pre className="exact-text">{agent.patch}</pre></BoardRow>}
      </>}>
      {groups.length > 0 && (
        <CollapsibleGroup title="Plugins" testId="agent-plugins">
          {groups.map((group) => (
            <CollapsibleGroup key={group.key} title={<span title={group.hint}>{group.title}</span>} testId={`agent-plugins-${group.key}`}><div className="px-4 py-2"><Kit rows={group.rows} onChange={set} /></div></CollapsibleGroup>
          ))}
        </CollapsibleGroup>
      )}
    </AgentEditor>
  )
}

export default function DshAgentForm(props) {
  const [read, setRead] = useState(null)          // { options } | { error }
  const [again, setAgain] = useState(0)
  useEffect(() => {
    let stale = false
    setRead(null)
    api.harnessCatalog().then((options) => { if (!stale) setRead({ options }) }, (err) => { if (!stale) setRead({ error: studioError(err, { doing: 'load the options' }) }) })
    return () => { stale = true }
  }, [again])
  if (!read?.options) return <DetailPending label="Asking dsh what it offers" error={read?.error} onRetry={() => setAgain(again + 1)} onBack={props.onBack} />
  return <Form {...props} options={read.options} />
}
