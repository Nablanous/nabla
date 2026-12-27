// Agent Hub › Providers › Local models(D768 → D769) - 이 PC 의 모델 서버(Ollama · LM Studio · llama.cpp · vLLM)와 Labs 가 가진 모델을 한 목록으로 세우고,
// 줄에서 바로 도구나 에이전트로 만든다. 그 모델로 만든 에이전트와 도구는 그 줄 아래에 제 얼굴과 아이콘으로 서고, 누르면 그 에이전트의 상세나 도구의 창이 열린다. 임베딩 모델은 Memory 의 검색에 쓴다.
// 틀은 다른 공급자의 상세와 같다(DetailFrame). 모델을 받고 가르치고 지우는 일은 여기 없다 - Ollama 와 Labs 화면(`onOpenLabs`, D810)의 일이다. 무엇이 어디에 드는지는 localModels.js 가 정한다.
import { useMemo, useState } from 'react'
import { api } from '../../../api.js'
import { errorText } from '../../../lib/errorText.js'
import { refreshRegistry, refreshStudioTools } from '../../../lib/liveData.js'
import AgentAvatar from '../../../components/AgentAvatar.jsx'
import DetailFrame from '../../../components/DetailFrame.jsx'
import EmptyState from '../../../components/EmptyState.jsx'
import IconButton from '../../../components/IconButton.jsx'
import MoreButton from '../../../components/layout/MoreButton.jsx'
import { SkeletonLines } from '../../../components/Skeleton.jsx'
import StateWord from '../../../components/StateWord.jsx'
import { IconPlus, IconRefresh, IconServer } from '../../../components/icons.jsx'
import { Button, ErrorState, useAsk } from '../../../components/ui/index.js'
import { EquipmentItem } from '../Equipment.jsx'
import { ConnectLogo, ProviderFacts, ProviderRow, ProviderSwitch } from './ConnectParts.jsx'
import LocalToolDialog from './LocalToolDialog.jsx'
import { canBeAgent, canBeMemory, canBeTool, isModelOf, memoryBody, modelFact, modelName, modelOrigin, refusedModels, serverNames, usedForMemory, usesOf } from './localModels.js'
import { useMemoryModel, useModelTools } from './useLocalModels.js'

const errorLine = (e, doing) => errorText(e, { doing }).line
const Done = ({ word, testId }) => <StateWord data-testid={testId}>{word}</StateWord>

/** `local` - `useLocalModels` 의 답 · `agents` - `localAgents` · `flip` - Chat 의 모델 목록에 넣는 스위치 · `problem` - 스위치가 실패한 줄 · `onMakeAgent(모델)` - New agent 창을 연다 ·
 *  `onOpenLabs(자리)` - Labs 화면(없는 판이면 null) · `onOpenAgent(id)` · `onChatSettings()` · `onToast(글)` · `onBack` · `backLabel` · `backTestId` - 상세의 띠에 설 Back */
export default function LocalModelsConnect({ local, agents, flip = null, problem = null, onMakeAgent = null, onOpenLabs = null, onOpenAgent = null, onChatSettings = null, onToast = null, onBack = null, backLabel, backTestId }) {
  const { data, models, loading, error, load } = local
  const { cards, tools, load: readTools } = useModelTools()
  const loadTools = () => Promise.all([readTools(), refreshStudioTools(true).catch(() => {})])          // Studio 의 도서관도 같은 도구를 보인다
  const { config, setConfig } = useMemoryModel(models.some(canBeMemory))
  const [tool, setTool] = useState(null)               // 도구 창 - null | { model }(새 도구) | { tool }(고치기)
  const [saving, setSaving] = useState(null)           // Memory 로 옮기는 중인 모델의 이름표
  const [failed, setFailed] = useState(null)           // { key, text } - 그 모델 · 도구가 선 줄 아래의 한 줄
  const { askConfirm, askEl } = useAsk()
  const uses = useMemo(() => usesOf(models, tools, agents), [models, tools, agents])
  const refused = refusedModels(data)
  const servers = serverNames(data)
  // Labs 는 답했지만 목록을 읽지 못했다 - 떠 있지 않은 것(연결 거절)은 오류가 아니라 켜 둔 모델이 없는 것이다
  const labsError = data?.labs_error || null
  const orphans = uses.orphans.tools.length + uses.orphans.agents.length > 0
  const nothing = data !== null && !uses.rows.length && !orphans && !refused.length

  const moveMemory = async (model) => {
    setSaving(model.ref)
    setFailed(null)
    try {
      setConfig(await api.saveMemoryEmbeddings(memoryBody(model)))
      onToast?.(`Memory uses ${modelName(model)}`)
    } catch (e) {
      setFailed({ key: model.ref, text: errorLine(e, `use ${modelName(model)} for Memory`) })
    } finally {
      setSaving(null)
    }
  }
  const remove = async (row) => {
    if (!(await askConfirm(`Delete ${row.name}?`, { hint: 'Your agents can no longer use it.', confirmLabel: 'Delete', danger: true }))) return
    setFailed(null)
    try {
      // 도구를 붙이고 떼는 것도 판을 바꾼다 - 지우기로 정한 것은 이 도구이지 그 판이 아니다
      await api.studioTools.delete(row.id, (await api.studioTools.get(row.id)).version)
    } catch (e) {
      setFailed({ key: `tool:${row.id}`, text: errorLine(e, `delete ${row.name}`) })
    }
    await loadTools()
  }
  const addModel = (look) => <Button {...look} icon={IconPlus} onClick={() => onOpenLabs({ view: 'models', add: true })} data-testid="local-add-model">Add model</Button>

  /** 모델 하나로 만든 것들 - 에이전트는 얼굴, 도구는 아이콘이다. 실패한 줄도 여기 선다 */
  const made = (key, working, tooled) => (
    <>
      {working.length + tooled.length > 0 && (
        <div className="equip-list model-made">
          {working.map(({ id, name, agent }) => (
            <EquipmentItem key={`agent:${id}`} item={{ key: `agent:${id}`, name, face: <AgentAvatar agent={agent} size={20} /> }} onClick={onOpenAgent ? () => onOpenAgent(id) : null}
              aria-label={onOpenAgent ? `Open ${name}` : undefined} data-testid={`local-agent-${id}`} />
          ))}
          {tooled.map((row) => (
            <EquipmentItem key={`tool:${row.id}`} item={{ key: `tool:${row.id}`, name: row.name, icon: 'tool' }} title={row.description} onClick={() => setTool({ tool: row })} aria-label={`Edit ${row.name}`}
              onRemove={() => remove(row)} removeLabel={`Delete ${row.name}`} data-testid={`local-tool-${row.id}`} />
          ))}
        </div>
      )}
      {failed && [key, ...tooled.map((row) => `tool:${row.id}`)].includes(failed.key) && <div role="alert" className="provider-err">{failed.text}</div>}
    </>
  )
  const modelRow = ({ model, tools: tooled, agents: working }) => {
    const name = modelName(model)
    return (
      <ProviderRow key={model.ref} testId={`local-model-${model.ref}`} name={name} meta={modelFact(model)} logo={<ConnectLogo localModel={modelOrigin(model)} />}
        action={(
          <>
            {canBeTool(model) && (
              <Button variant="secondary" size="sm" onClick={() => setTool({ model })} aria-label={`Make a tool with ${name}`} data-testid={`local-make-tool-${model.ref}`}>Make tool</Button>
            )}
            {canBeAgent(model) && onMakeAgent && (
              <Button variant="secondary" size="sm" onClick={() => onMakeAgent(model)} aria-label={`Make an agent with ${name}`} data-testid={`local-make-agent-${model.ref}`}>Make agent</Button>
            )}
            {canBeMemory(model) && (usedForMemory(config, model) ? <Done word="Used for Memory" testId={`local-embed-active-${model.id}`} /> : (
              <Button variant="secondary" size="sm" onClick={() => moveMemory(model)} disabled={saving !== null} aria-label={`Use ${name} for Memory`}
                data-testid={`local-embed-enable-${model.id}`}>{saving === model.ref ? 'Saving…' : 'Use for Memory'}</Button>
            ))}
          </>
        )}>
        {made(model.ref, working, tooled)}
      </ProviderRow>
    )
  }

  return (
    <section className="h-full" data-testid="connect-local-models" aria-label="Local models">
      <DetailFrame testId="connect-local" titleAs="h2" mark="server" title="Local models" outerTitle="Local models" onBack={onBack} backLabel={backLabel} backTestId={backTestId}
        status={servers && <ProviderFacts tone="ok" lines={[servers]} testId="connect-local-meta" />}
        strip={error ? <ErrorState surface="strip" title={errorLine(error, 'look for models on this computer')} onRetry={load} testId="local-models-error" />
          : labsError && <ErrorState surface="strip" title="Couldn't read your models in Labs" detail={labsError} onRetry={load} testId="local-labs-error" />}
        actions={(
          <>
            {!nothing && onOpenLabs && addModel({ size: 'sm' })}
            {(!nothing || onOpenLabs) && !error && <IconButton label="Refresh" icon={IconRefresh} size="md" onClick={load} disabled={loading} aria-busy={loading || undefined} data-testid="local-models-refresh" />}
            {flip && <ProviderSwitch flip={flip} />}
            {onChatSettings && <MoreButton items={[{ id: 'chat-settings', label: 'Chat settings…', onSelect: onChatSettings }]} label="More actions for Local models" />}
          </>
        )}>
        {problem}
        {data === null && !error && <SkeletonLines label="Looking for models" className="py-3" />}
        {nothing && !labsError && (
          <EmptyState icon={IconServer} title={onOpenLabs ? 'No models yet' : 'Start Ollama or LM Studio'} testId="local-models-empty"
            action={onOpenLabs ? addModel({ variant: 'primary' }) : <Button onClick={load} disabled={loading} data-testid="local-models-refresh">Refresh</Button>} />
        )}
        {data !== null && !nothing && (
          <div className="settings-group">
            {uses.rows.map(modelRow)}
            {orphans && <ProviderRow testId="local-model-gone" name="Model unavailable" logo={<ConnectLogo icon={IconServer} />}>{made('gone', uses.orphans.agents, uses.orphans.tools)}</ProviderRow>}
            {refused.map(({ name, origin, why }, index) => (
              <ProviderRow key={`refused:${index}`} testId={`local-labs-refused-${index}`} name={name} meta={why} logo={<ConnectLogo localModel={origin} />}
                action={onOpenLabs && <Button variant="ghost" size="sm" onClick={() => onOpenLabs({ view: 'models' })}>Open Labs</Button>} />
            ))}
          </div>
        )}
      </DetailFrame>
      {tool && (
        <LocalToolDialog key={tool.tool?.id || tool.model.ref} models={models} tool={tool.tool} model={tool.model} taken={cards.map((card) => card.id)}
          onClose={() => setTool(null)}
          onSaved={(name) => { setTool(null); loadTools(); if (!tool.tool) onToast?.(`Your agents can use ${name}`) }} />
      )}
      {askEl}
    </section>
  )
}

/** 첫 실행 창의 줄(D768) - 에이전트가 될 수 있는 모델과 `Connect` 하나뿐이다. 누르면 그 모델의 에이전트가 선다. Chat 에 켠
 *  공급자가 없으면 새 대화는 그 에이전트로 시작한다(runtime/docs/nabla/interface.md 12) - 고른 모델 하나면 되니 Chat 의 모델 목록(Local models 스위치)은 켜지 않는다 */
export function LocalModelsFirstRun({ models, agents, onToast = null, onChanged = null }) {
  const found = models.filter(canBeAgent)
  const [busy, setBusy] = useState(null)
  const [failed, setFailed] = useState(null)
  const connect = async (model) => {
    setBusy(model.ref)
    setFailed(null)
    try {
      await api.engine.createAgent({ localModel: model.ref, permissionCeiling: 'plan' })
      await refreshRegistry(true).catch(() => {})
      onChanged?.()
      onToast?.(`Connected ${modelName(model)}`)
    } catch (e) {
      setFailed({ key: model.ref, text: errorLine(e, `connect ${modelName(model)}`) })
    } finally {
      setBusy(null)
    }
  }
  if (!found.length) return null
  return (
    <section data-testid="connect-local-models" aria-label="Local models">
      <div className="settings-group">
        {found.map((model) => (
          <ProviderRow key={model.ref} testId={`local-model-${model.ref}`} name={modelName(model)} meta={modelFact(model)}
            logo={<ConnectLogo localModel={modelOrigin(model)} />}
            action={agents.some((agent) => isModelOf(model, agent)) ? <Done word="Added" testId={`local-connected-${model.ref}`} /> : (
              <Button variant="secondary" size="sm" onClick={() => connect(model)} disabled={busy !== null} aria-label={`Connect ${modelName(model)}`}
                data-testid={`local-connect-${model.ref}`}>{busy === model.ref ? 'Connecting…' : 'Connect'}</Button>
            )}>
            {failed?.key === model.ref && <div role="alert" className="provider-err">{failed.text}</div>}
          </ProviderRow>
        ))}
      </div>
    </section>
  )
}
