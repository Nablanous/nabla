// Studio › Tools 의 상세(D769) - 도구 하나가 무엇이고 누가 쓰는가, 그리고 그 자리에서 값을 넣어 보기. 틀은 에이전트 상세와 같다(DetailFrame + 장착판).
// 해 보기는 저장된 판을 부른다. Decision(D921)은 보낼 회사를 확인한 판으로 고정한다. MCP는 에이전트의 대화에서만 돈다.
import { useRef, useState } from 'react'
import { api } from '../../api.js'
import AgentLogo from '../../components/AgentLogo.jsx'
import DetailFrame from '../../components/DetailFrame.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import CopyPathButton from '../workspace/CopyPathButton.jsx'
import { IconPencil, IconPlay, IconTrash } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { spokenName } from '../../lib/format.js'
import { studioError } from '../../lib/studioError.js'
import { BoardRow, EquipmentGroup, EquipmentItem } from '../agent-hub/Equipment.jsx'
import { modelOrigin, nameOfRef } from '../agent-hub/connect/localModels.js'
import { useLocalModels } from '../agent-hub/connect/useLocalModels.js'
import { answerText } from './decision.js'
import { DecisionAction, useDecisionApis } from './DecisionFields.jsx'
import AgentHolders from './AgentHolders.jsx'
import { argumentsOf, choicesOf, fieldsOf, serverName, templateParts, testLine } from './library.js'

const FILE_MAX = 1_048_576                          // 서버의 script_tools.MAX_FILE

/** 글 파일을 받는 칸 - 코드 툴은 파일이 아니라 그 안의 글을 받는다 */
function FileField({ label, onRead }) {
  const picker = useRef(null)
  const [name, setName] = useState('')
  const read = async (file) => {
    if (!file) return
    if (file.size > FILE_MAX) onRead('', { line: 'Choose a file under 1 MB' })
    else onRead(await file.text())
    setName(file.name)
  }
  return (
    <span className="flex min-w-0 items-center gap-2">
      <Button size="sm" aria-label={`Choose file for ${label}`} onClick={() => picker.current.click()}>Choose file</Button>
      <span className="truncate text-ink" title={name}>{name}</span>
      <input ref={picker} type="file" hidden onChange={(event) => { read(event.target.files[0]); event.target.value = '' }} />
    </span>
  )
}

/** 값 하나 - 고를 것이 정해진 값은 목록, 파일은 고르기, 나머지는 글 칸이다. 무엇을 넣는지는 이름의 툴팁이 말한다 */
function TryField({ tool, input, value, onChange, onRead }) {
  const label = tool.operation === 'json_pointer' ? 'JSON' : spokenName(input.name)
  const choices = choicesOf(input)
  const Row = input.kind === 'file' ? 'div' : 'label'
  return (
    <Row className="tool-input">
      <span className="truncate" title={input.about || input.name}>{label}</span>
      {input.kind === 'file' ? <FileField label={label} onRead={onRead} /> : choices ? (
        <select className="input" value={value} onChange={(event) => onChange(event.target.value)}>
          <option value="">{input.required ? 'Choose' : 'Default'}</option>
          {choices.map(({ value: choice, label: word }) => <option key={choice} value={choice}>{word}</option>)}
        </select>
      ) : (
        <textarea rows={1} className="input" value={value} spellCheck={tool.operation === 'template'} onChange={(event) => onChange(event.target.value)} />
      )}
    </Row>
  )
}

function TryIt({ tool }) {
  const deciding = tool.operation === 'decision'
  const setup = useDecisionApis(deciding)
  const [values, setValues] = useState({})
  const [busy, setBusy] = useState(false)
  const [answer, setAnswer] = useState(null)      // { output } | { error }
  const run = async (event) => {
    event.preventDefault()
    if (busy || (deciding && !values.input?.trim())) return
    setBusy(true)
    try {
      const result = await api.studioTools.call(tool.id, argumentsOf(tool, values), deciding ? tool.version : undefined)
      setAnswer(deciding ? { output: answerText(result.output) } : result)
    }
    catch (err) {
      if (deciding) setup.retry()
      setAnswer({ error: studioError(err, { doing: 'run it' }) })
    }
    finally { setBusy(false) }
  }
  const set = (name, value) => setValues((now) => ({ ...now, [name]: value }))
  return (
    <BoardRow title="Try it" text testId="tool-try">
      <form className="flex flex-col gap-2" onSubmit={deciding ? (event) => event.preventDefault() : run}>
        {fieldsOf(tool).map((input) => (
          <TryField key={input.name} tool={tool} input={input} value={values[input.name] || ''} onChange={(value) => set(input.name, value)}
            onRead={(text, error = null) => { set(input.name, text); setAnswer(error && { error }) }} />
        ))}
        <div className="flex justify-end">
          {deciding ? <DecisionAction setup={setup} decision={tool.decision} busy={busy} onRun={run} label="Run" />
            : <Button type="submit" icon={IconPlay} busy={busy}>Run</Button>}
        </div>
      </form>
      <div role="status" className="empty:hidden">
        {answer?.error ? <StudioError error={answer.error} /> : answer && (
          <div className="tool-output" data-testid="tool-output">
            <CopyPathButton path={answer.output} label="Copy result" idleTitle="Copy result" />
            {answer.output || <span className="text-dim">Empty</span>}
          </div>
        )}
      </div>
    </BoardRow>
  )
}

/** 이 PC 의 모델을 부르는 도구(D768) - 어느 모델이고 무엇을 시키는가. 지금 찾지 못한 모델은 점이 그렇다고 말한다 */
function ModelSource({ tool }) {
  const { data, models } = useLocalModels()
  const model = models.find((entry) => entry.ref === tool.model)
  return (
    <>
      <EquipmentGroup title="Model" testId="tool-source">
        <EquipmentItem item={{ key: tool.model, name: nameOfRef(tool.model, models) || 'Labs model', face: <AgentLogo localModel={model ? modelOrigin(model) : ''} size={16} /> }}
          word={data !== null && !model ? 'Unavailable' : ''} />
      </EquipmentGroup>
      {tool.expression && <BoardRow title="Instructions" text><pre className="tool-source">{tool.expression}</pre></BoardRow>}
    </>
  )
}

/** 코드로 만든 도구(D805) - 무엇으로 시험했는가가 이 도구를 믿을 까닭이라 먼저 서고, 코드는 고칠 사람만 읽으므로 접혀 있다 */
function CodeSource({ tool }) {
  const { changes, noticed } = tool.proof
  return (
    <>
      <BoardRow title="Tests" text testId="tool-tests" tip={changes > 0 && <InfoTip label="these tests" text={`Nabla broke the code in ${changes} small ways to see if the tests notice. They noticed ${noticed}.`} />}>
        <ul className="flex flex-col gap-1.5">
          {tool.tests.map((test, index) => (
            <li key={index} className="board-text">{test.about}<div className="tool-source">{testLine(test)}</div></li>
          ))}
        </ul>
      </BoardRow>
      <BoardRow title="Code" text testId="tool-source">
        <details>
          <summary className="cursor-pointer select-none text-sm text-mut hover:text-ink">Show code</summary>
          <pre className="tool-source">{tool.expression}</pre>
        </details>
      </BoardRow>
    </>
  )
}

/** 도구가 하는 일 - 글 템플릿은 입력 자리가 또렷하고, JSON 은 꺼내는 자리, MCP 툴은 그 서버, 모델 툴은 그 모델이다 */
function Source({ tool, servers, onOpenServer }) {
  if (tool.operation === 'decision') return (
    <>
      <BoardRow title="Question" text testId="tool-source"><p className="whitespace-pre-wrap wrap-anywhere">{tool.decision.question}</p></BoardRow>
      <BoardRow title="Sends to" text>
        <span className="flex items-center gap-2">
          <AgentLogo provider={tool.decision.provider} size={18} />
          <span className="min-w-0 wrap-anywhere">{tool.destination} · {tool.decision.model}</span>
        </span>
      </BoardRow>
    </>
  )
  if (tool.operation === 'model') return <ModelSource tool={tool} />
  if (tool.operation === 'script') return <CodeSource tool={tool} />
  if (tool.operation === 'mcp') {
    const server = servers.find((row) => row.id === tool.serverId) || { id: tool.serverId }
    const name = serverName(server)
    return (
      <EquipmentGroup title="Server" testId="tool-source">
        <EquipmentItem item={{ key: `mcp:${tool.serverId}`, id: tool.serverId, name, icon: 'mcp' }} title={`${name} - ${tool.toolName}`}
          onClick={onOpenServer && servers.includes(server) ? () => onOpenServer(tool.serverId) : null} />
      </EquipmentGroup>
    )
  }
  return (
    <BoardRow title={tool.operation === 'template' ? 'Template' : 'Reads'} text testId="tool-source">
      <pre className="tool-source">
        {tool.operation === 'template' ? templateParts(tool.expression).map((part, index) => (part.input ? <b key={index}>{part.text}</b> : part.text)) : <b>{tool.expression}</b>}
      </pre>
    </BoardRow>
  )
}

/** `tool` - 상세까지 읽은 문서 */
export default function ToolPage({ tool, roster, servers, onEquip, onEdit, onDelete, onOpenAgent, onOpenAgents, onOpenServer, onBack }) {
  const menu = [{ id: 'delete', label: 'Delete', icon: IconTrash, danger: true, testId: 'tool-delete', onSelect: onDelete }]
  return (
    <DetailFrame testId="studio-tool" data-tool={tool.id} titleAs="h2" title={tool.name} outerTitle={tool.name} blurb={tool.description} onBack={onBack} backLabel="Back to the list"
      mark="tool"
      actions={<><Button icon={IconPencil} onClick={onEdit} data-testid="tool-edit">Edit</Button><MoreButton items={menu} label="More tool actions" testId="tool-more" /></>}>
      <div className="settings-group">
        <AgentHolders roster={roster} holders={tool.attachedAgentIds} onChange={onEquip} onOpenAgent={onOpenAgent} onOpenAgents={onOpenAgents} />
        {tool.operation === 'decision' && <Source tool={tool} />}
        {tool.operation !== 'mcp' && <TryIt key={`${tool.id}@${tool.version}`} tool={tool} />}
        {tool.operation !== 'decision' && <Source tool={tool} servers={servers} onOpenServer={onOpenServer} />}
      </div>
    </DetailFrame>
  )
}
