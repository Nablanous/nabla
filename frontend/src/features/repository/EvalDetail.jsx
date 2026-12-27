// 평가 하나의 상세(D177 · D769) - 무엇을 재고 누가 쓰는가. 틀은 스킬 · 도구의 상세와 같다. 고치는 길이 닫힌 세션(이 PC 에서 앱을 연 멤버)에는 손잡이가 없다.
// 시험 문제인 평가(D806)는 돌릴 수 있다 - 누구를 시험할지는 대화에서 고르고(Test in Chat), 지난 결과가 여기 선다.
import { useState } from 'react'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import { useAssistedCreateAvailable } from '../../components/CreateWithAgentDialog.jsx'
import DetailFrame, { DetailStatus } from '../../components/DetailFrame.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { IconChat, IconPencil, IconTrash, IconUsers } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { bundleHolders } from '../../lib/bundleMembers.js'
import { EVAL_KINDS, evalRules } from '../../lib/evalRules.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { openAssistedCreateInChat } from '../chat/assistedCreateHandoff.js'
import Fact from '../studio/Fact.jsx'
import AttachmentTarget from './AttachmentTarget.jsx'
import EvalRules from './EvalRules.jsx'
import EvalTasks from './EvalTasks.jsx'
import EvalTests, { useEvalTests } from './EvalTests.jsx'
import Holders from './Holders.jsx'

/** `row` - 상세 응답(`definition` 은 그 정의 칸만) */
export default function EvalDetail({ row, roster, active = true, readOnly = false, problem = null, onEdit, onDelete, onBack = null }) {
  const [adding, setAdding] = useState(false)
  const [refused, setRefused] = useState(null)    // 대화를 열지 못한 까닭
  const runnable = row.kind === 'tasks'
  const readable = useRouteOpen('GET', '/api/evals/_/runs')
  const tests = useEvalTests(row.id, runnable && readable && active)
  const chat = useAssistedCreateAvailable()
  const name = row.display_name || row.id
  const rules = evalRules(row.definition)
  const holders = bundleHolders(row.references)
  const reasons = row.reasons || []
  const testInChat = async () => {
    const opened = await openAssistedCreateInChat('eval', '', { evalId: row.id, evalName: name })
    setRefused(opened.ok ? null : { line: opened.title })
  }
  const menu = [
    { id: 'team', label: 'Add to a team member…', icon: IconUsers, disabled: row.draft, title: row.draft ? 'Finish the draft first' : undefined, testId: 'eval-add-team', onSelect: () => setAdding(true) },
    { id: 'delete', label: 'Delete', icon: IconTrash, danger: true, testId: 'eval-delete', onSelect: onDelete },
  ]
  return (
    <DetailFrame testId="eval-detail" data-eval={row.id} titleAs="h2" title={name} outerTitle={name} blurb={row.description} onBack={onBack} backLabel="Back to the list"
      mark="eval"
      status={(
        <>
          {row.draft && <DetailStatus tone="warn" word="Draft" title={reasons.join('\n')} />}
          {row.draft && reasons[0] && <span>{reasons[0]}</span>}
          <span>{EVAL_KINDS[row.kind] || row.kind}</span>
          {row.visibility === 'internal' && <span title="People you share this Nabla with don't see it">Internal</span>}
        </>
      )}
      actions={!readOnly && (
        <>
          {tests.runs && chat && <Button icon={IconChat} disabled={row.draft} title={row.draft ? 'Finish the draft first' : undefined} onClick={testInChat}>Test in Chat</Button>}
          <Button icon={IconPencil} onClick={onEdit}>Edit</Button>
          <MoreButton items={menu} label="More actions for this eval" testId="eval-detail-more" />
        </>
      )}>
      <StudioError error={problem || refused} surface="card" />
      <div className="settings-group">
        <EvalTests runs={tests.runs} onChanged={tests.reload} />
        <Holders field="evals" value={row.id} roster={roster} agents={holders.agents} teams={holders.teams} block={row.draft && !readOnly ? 'Finish the draft to add it to an agent' : ''} readOnly={readOnly} />
        {runnable ? <EvalTasks doc={row.definition} /> : <BoardRow title={rules.title} text testId="eval-rules"><EvalRules rows={rules.rows} /></BoardRow>}
      </div>
      <CollapsibleGroup title="Advanced" testId="eval-advanced">
        <dl className="library-facts">
          <Fact name="Eval ID">{row.id}</Fact>
          <Fact name="Version" plain>{row.version}</Fact>
          {row.tags?.length > 0 && <Fact name="Tags" plain>{row.tags.join(', ')}</Fact>}
        </dl>
      </CollapsibleGroup>
      {adding && <AttachmentTarget field="evals" value={row.id} title={name} onClose={() => setAdding(false)} />}
    </DetailFrame>
  )
}
