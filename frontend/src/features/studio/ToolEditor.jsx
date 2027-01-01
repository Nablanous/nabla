// Studio › Tools 의 편집기(D769) - 상세와 같은 틀에서 고친다. 새 툴은 글 템플릿 · JSON 에서 꺼내기 · 등록한 MCP 서버의 툴 · 이 PC 의 모델(D768) · Decision(D921) 가운데 하나이고, 만든 뒤에는 종류가 바뀌지 않는다.
// 코드 툴(D805)은 대화의 에이전트가 지으므로 여기서는 고치기만 한다 - 코드나 시험을 고치면 서버가 시험을 다시 돌리고, 어긋나면 저장하지 않는다.
// 저장은 서버가 다시 잰다(studio_tools.save) - 여기 점검은 칸 바로 아래에 까닭을 세우려는 것이다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import DetailFrame from '../../components/DetailFrame.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { spokenName } from '../../lib/format.js'
import { refreshStudioTools } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import LocalModelSelect from '../agent-hub/connect/LocalModelSelect.jsx'
import { TOOL_LIMITS, canBeTool, nameOfRef, wordsOf } from '../agent-hub/connect/localModels.js'
import { useLocalModels } from '../agent-hub/connect/useLocalModels.js'
import { serverBlock } from '../agent-hub/toolChoices.js'
import DecisionFields, { useDecisionApis } from './DecisionFields.jsx'
import { decisionBody, decisionDraft, decisionProblems } from './decision.js'
import { Checked, HeadFields, SaveRow } from './EditorParts.jsx'
import { inputsOf, serverBody, serverName, testsOf, testsText, toolIdOf, toolProblems } from './library.js'

const KINDS = [{ value: 'template', label: 'Text' }, { value: 'json_pointer', label: 'JSON' }, { value: 'mcp', label: 'MCP' }, { value: 'model', label: 'Model' }, { value: 'decision', label: 'Decision' }]
const draftOf = (from) => ({
  name: from?.name || '', description: from?.description || '', icon: from?.icon || 'wrench', operation: from?.operation || 'template', expression: from?.expression || '', serverId: from?.serverId || '', toolName: from?.toolName || '',
  decision: decisionDraft(from?.decision),
  model: from?.model || '', tests: from?.tests ? testsText(from.tests) : '',
})

/** 고른 서버가 가진 툴 가운데 하나 - 서버를 한 번 띄워 목록을 받는다 */
function ServerTool({ server, value, problem, onPick }) {
  const [read, setRead] = useState(null)          // { tools } | { error }
  const [again, setAgain] = useState(0)
  useEffect(() => {
    let stale = false
    setRead(null)
    api.probeMcpServer(serverBody(server)).then(
      (res) => { if (!stale) setRead(res.ok ? { tools: res.tools } : { error: { line: "Couldn't read its tools", detail: res.error } }) },
      (err) => { if (!stale) setRead({ error: studioError(err, { doing: 'read its tools' }) }) })
    return () => { stale = true }
  }, [server.id, again])  // eslint-disable-line react-hooks/exhaustive-deps
  if (!read) return <ActivityIndicator label="Starting the server" className="text-sm text-dim" live />
  if (read.error) return <StudioError error={read.error} onRetry={() => setAgain(again + 1)} />
  return (
    <Checked problem={problem}>
      <select className="input" aria-label="Tool" value={value} onChange={(event) => onPick(read.tools.find((tool) => tool.name === event.target.value))}>
        <option value="">Choose a tool</option>
        {read.tools.map((tool) => <option key={tool.name} value={tool.name}>{spokenName(tool.name)}</option>)}
      </select>
    </Checked>
  )
}

/** `tool` - 고치기 시작한 때의 문서(없으면 새 툴). 저장은 그 판을 실어, 그 사이 다른 곳에서 바뀐 도구를 덮지 않는다 · `starter` - 시작 템플릿 · `taken` - 이미 쓰인 id · `servers` - 등록된 MCP 서버(`null` 이면 이 판에 MCP 가 없다) */
export default function ToolEditor({ tool = null, starter = null, taken = [], servers = null, onSaved, onCancel, onBack }) {
  const [draft, setDraft] = useState(() => draftOf(tool || starter))
  const first = useRef(draft).current
  const [tried, setTried] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const refused = useRef(null)
  useEffect(() => { if (error) refused.current?.scrollIntoView?.({ block: 'nearest' }) }, [error])      // 긴 코드 아래에 선 까닭이 화면 밖에 남지 않게
  const set = (patch) => setDraft((now) => ({ ...now, ...patch }))
  const dirty = JSON.stringify(draft) !== JSON.stringify(first)
  useDirtyGuard({ label: `Studio · ${draft.name.trim() || 'New tool'}`, dirty })

  const deciding = draft.operation === 'decision'
  const setup = useDecisionApis(deciding)
  const selected = setup.providers?.find((p) => p.provider === draft.decision.provider && p.model === draft.decision.model)
  const [running, setRunning] = useState(false)
  const problems = tried ? toolProblems(draft) : {}
  const usable = (servers || []).filter((server) => serverBlock(server) === null)
  const server = usable.find((row) => row.id === draft.serverId)
  const models = useLocalModels(!tool || tool.operation === 'model').models.filter(canBeTool)
  const kinds = KINDS.filter(({ value }) => (value === 'mcp' ? usable.length : value === 'model' ? models.length || draft.operation === 'model' : true))
  const inputs = draft.operation === 'template' ? inputsOf(draft.expression) : []
  const save = async () => {
    setTried(true)
    if (Object.keys(toolProblems(draft)).length || (deciding && (!selected || Object.keys(decisionProblems(draft.decision)).length))) return
    setBusy(true); setError('')
    const mcp = draft.operation === 'mcp'
    const fields = {
      name: draft.name.trim(), description: draft.description.trim(), icon: draft.icon, operation: draft.operation,
      expression: mcp ? '' : draft.expression, serverId: mcp ? draft.serverId : null, toolName: mcp ? draft.toolName : null,
      ...(deciding ? { decision: decisionBody(draft.decision) } : {}),
      ...(draft.operation === 'model' ? { model: draft.model } : {}),
      ...(draft.operation === 'script' ? { tests: testsOf(draft.tests) } : {}),
    }
    try {
      const saved = tool ? await api.studioTools.update(tool.id, { ...fields, baseVersion: tool.version })
        : await api.studioTools.create({ id: toolIdOf(fields.name, taken), ...fields })
      await refreshStudioTools(true).catch(() => {})
      onSaved(saved)
    } catch (err) {
      setError(studioError(err, { doing: 'save the tool' })); setBusy(false)
      refreshStudioTools(true).catch(() => {})          // 다른 곳에서 바뀌어 막혔으면 편집기를 나갔을 때 지금의 글이 서 있다
    }
  }
  const pickTool = (found) => set({
    toolName: found?.name || '', name: draft.name || spokenName(found?.name), description: draft.description || String(found?.description || '').split('\n')[0],
  })

  // Labs 의 모델에는 사람이 적은 이름 · 설명 · 지시문이 있다 - 빈 칸만 그 글로 채운다
  const pickModel = (ref) => {
    const words = wordsOf(models.find((model) => model.ref === ref), TOOL_LIMITS)
    set({ model: ref, name: draft.name || words.name, description: draft.description || words.description, expression: draft.expression || words.instructions })
  }

  return (
    <DetailFrame testId="tool-editor" outerTitle={draft.name || 'New tool'} onBack={onBack} backLabel="Back to the list"
      mark="tool"
      fields={<HeadFields nameLabel="Tool name" name={draft.name} about={draft.description} problems={problems} aboutMax={200} autoFocus={!tool}
        aboutPlaceholder="When should an agent use it?" onName={(name) => set({ name })} onAbout={(description) => set({ description })} />}>
      <div className="settings-group">
        {!tool && (
          <BoardRow title="Type" text>
            <SegTabs stackNarrow={kinds.length > 4} size="sm" label="Tool type" value={draft.operation} onChange={(operation) => set({ operation, expression: '', serverId: '', toolName: '', model: '' })}
              options={kinds} testId="tool-type" />
          </BoardRow>
        )}
        {deciding && <DecisionFields draft={draft.decision} onChange={(decision) => set({ decision })} setup={setup}
          selected={selected} tried={tried} running={running} setRunning={setRunning} />}
        {draft.operation === 'template' && (
          <BoardRow title="Template" text>
            <Checked problem={problems.expression}>
              <textarea className="input tool-template" aria-label="Template" placeholder={'Summary of {{topic}}\n\n{{points}}'} spellCheck={false}
                value={draft.expression} onChange={(event) => set({ expression: event.target.value })} />
            </Checked>
            <p className="text-xs text-dim" data-testid="tool-inputs">{inputs.length ? `The agent fills in ${inputs.map(spokenName).join(', ')}` : 'Write {{topic}} where the agent fills something in'}</p>
          </BoardRow>
        )}
        {draft.operation === 'json_pointer' && (
          <BoardRow title="Reads" text>
            <Checked problem={problems.expression}>
              <input className="input font-mono" aria-label="JSON pointer" placeholder="/items/0/name" spellCheck={false} value={draft.expression} onChange={(event) => set({ expression: event.target.value })} />
            </Checked>
          </BoardRow>
        )}
        {draft.operation === 'script' && (
          <>
            <BoardRow title="Code" text>
              <Checked problem={problems.expression}>
                <textarea className="input tool-template" aria-label="Code" spellCheck={false} value={draft.expression} onChange={(event) => set({ expression: event.target.value })} />
              </Checked>
            </BoardRow>
            <BoardRow title="Tests" text>
              <Checked problem={problems.tests}>
                <textarea className="input tool-template" aria-label="Tests" spellCheck={false} value={draft.tests} onChange={(event) => set({ tests: event.target.value })} />
              </Checked>
            </BoardRow>
          </>
        )}
        {draft.operation === 'model' && (
          <>
            <BoardRow title="Model" text>
              <Checked problem={problems.model}>
                <LocalModelSelect className="input" aria-label="Model" models={models} value={draft.model} missing={nameOfRef(draft.model, models)} onChange={pickModel} />
              </Checked>
            </BoardRow>
            <BoardRow title="Instructions" text>
              <Checked problem={problems.expression}>
                <textarea className="input tool-template" aria-label="Instructions" value={draft.expression} onChange={(event) => set({ expression: event.target.value })} />
              </Checked>
            </BoardRow>
          </>
        )}
        {draft.operation === 'mcp' && !tool && (
          <>
            <BoardRow title="Server" text>
              <Checked problem={problems.serverId}>
                <select className="input" aria-label="Server" value={draft.serverId} onChange={(event) => set({ serverId: event.target.value, toolName: '' })}>
                  <option value="">Choose a server</option>
                  {usable.map((row) => <option key={row.id} value={row.id}>{serverName(row)}</option>)}
                </select>
              </Checked>
            </BoardRow>
            {server && <BoardRow title="Tool" text><ServerTool server={server} value={draft.toolName} problem={problems.toolName} onPick={pickTool} /></BoardRow>}
          </>
        )}
      </div>
      <div ref={refused} className="scroll-mb-24 empty:hidden"><StudioError error={error} surface="card" /></div>
      <SaveRow busy={busy} disabled={running || (deciding && (!setup.local || !setup.providers?.length))} onCancel={onCancel} onSave={save} testId="tool-save" />
    </DetailFrame>
  )
}
