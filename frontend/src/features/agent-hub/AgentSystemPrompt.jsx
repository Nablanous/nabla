// 에이전트 상세의 Instructions 칸 - 그 에이전트의 soul 전문을 늘 고칠 수 있는 칸에 두고 저장한다(backend/agent_prompts.py).
// CLI 가 스스로 읽는 지시 파일(읽기 전용, AgentInstructionFiles.jsx · D692)은 Advanced 에 있다(D724).
// 글은 Nabla 가 돌리는 자리(팀 노드 · handoff 의 역할 자산 · 단일 run - runs_api._agent_solo_structure 가 로스터의 soul 을 얹는다)에 실린다. 엔진 Chat 에는
// 특화 에이전트일 때만 실린다(오버레이의 지시문, chat_engine `_instructions`) - 기본 에이전트는 엔진의 기본 instance 로 돌고 거기에는 Nabla 의 오버레이가 없다(D662 4).
// 그래서 Chat 에 실리지 않는 에이전트에만 제목 옆에 ⓘ 가 선다(`promptHint` - `specialized` 는 엔진 목록에 실렸거나 Studio 의 폼이 지은 편인가, AgentDetail 이 넘긴다).
// 제목의 title 로만 두면 마우스로만 보인다 - ⓘ 는 키보드 포커스 · 탭으로도 열린다.
// 싣지 않는 턴은 Del 턴 · raw 에이전트의 단일 노드 턴 · 모델만 고른 단일 모드(single.py 의 raw)다.
// 저장은 그 에이전트 자기 파일에만 쓰고(공용 soul 은 copy-on-write) 판이 낡으면 409 다. Studio 가 지은 편(폼에 적은 글이 온다) · dsh · raw · 내장 편은 서버가 까닭과 함께 읽기 전용으로 준다.
// 저장이 끝나면 `onChanged` 로 로스터를 다시 읽는다(harness.soul 이 바뀌었을 수 있다). 부르는 쪽이 `key={agent.id}` 로 그린다.
import { api } from '../../api.js'
import TextFileEditor from './TextFileEditor.jsx'
import { promptHint } from '../../lib/agentDetail.js'
import InfoTip from '../../components/InfoTip.jsx'
import { BoardRow } from './Equipment.jsx'

export default function AgentSystemPrompt({ agentId, agentName, specialized = false, onChanged = null, onDirty = null, onReady = null,
                                            load = null, save = null, syncDoc = null, saveNote = null, showReload = true }) {
  return (
    <BoardRow title="Instructions" tip={promptHint(specialized) && <InfoTip label="Instructions" text={promptHint(specialized)} />} text>
      <TextFileEditor testId="agent-system-prompt" label={`Agent Hub · ${agentName} · System prompt`} ariaLabel="System prompt"
        load={load || (() => api.agentSystemPrompt(agentId))}
        save={save || ((text, baseVersion) => api.saveAgentSystemPrompt(agentId, { text, base_version: baseVersion }))}
        syncDoc={syncDoc} saveNote={saveNote} showReload={showReload}
        placeholder="Add instructions for this agent" showCount
        onSaved={() => onChanged?.()} onDirty={onDirty} onReady={onReady} />
    </BoardRow>
  )
}
