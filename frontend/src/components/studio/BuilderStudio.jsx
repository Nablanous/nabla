// Studio 는 탭을 덮는 제작 표면이다(D532 · D698 · D769 - 옛 이름 Builder Studio, 파일 이름과 testid `builder-studio` 는 그대로다). 머리는 52px 한 줄이다 - `Studio`, 보기 전환, Close.
// Close 는 App 의 closeStudio 를 지나므로 캔버스 · 편집기의 미저장 작업본을 먼저 묻는다. 보기는 App 의 studio.mode 가 고른다:
//   workflows - 고정 흐름 팀의 목록과 캔버스(WorkflowsView)
//   agents · tools · skills · apps - 특화 에이전트와 그들이 쓰는 것들의 도서관(D769). 무엇이 있고 누가 쓰는지 보고, 만들고 고치고, 에이전트에 붙인다. MCP 서버는 앱이라 Apps 안에 있다
//     (직접 더한 것은 그 안의 Custom MCP). Apps 는 MCP 가 켜진 판에만 선다
// 보기는 한 번 연 뒤 숨겨 둔다 - 오가도 캔버스와 편집 작업본이 남는다.
// 떠남 확인은 보기마다 App 에 따로 건다(`registerGuard(view, fn)`) - 캔버스는 자기 확인 창을 쓰고, 도서관 편집기들의 것은 이 표면의 뿌리에 그린다(숨은 보기에 갇히지 않게).
import { useEffect, useState } from 'react'
import WorkflowsView from './WorkflowsView.jsx'
import StudioAgentsView from './StudioAgentsView.jsx'
import AppsView from '../../features/studio/AppsView.jsx'
import ToolsView from '../../features/studio/ToolsView.jsx'
import SegTabs from '../SegTabs.jsx'
import { useAsk } from '../AskBox.jsx'
import { useRegistry } from '../../lib/liveData.js'
import { useFeature } from '../../lib/features.js'
import { DirtyScope, createDirtyScope } from '../../lib/useDirtyGuard.js'
import { Shown } from '../../lib/paneShown.js'

const VIEWS = ['Workflows', 'Agents', 'Tools', 'Skills', 'Apps'].map((label) => ({ value: label.toLowerCase(), label, testId: `studio-view-${label.toLowerCase()}` }))

function Pane({ shown, children }) {
  return <div className={shown ? 'flex-1 min-h-0' : 'hidden'}><Shown when={shown}>{children}</Shown></div>
}

/** 도서관 보기 하나 - 그 안의 편집기들이 제 미저장 표시를 적는 범위를 갖는다. `children(confirmLeave)` 의 함수는 떠나도 되는가다(잃을 것이 있으면 묻는다) */
function LibraryPane({ view, shown, registerGuard, askConfirm, children }) {
  const [scope] = useState(createDirtyScope)
  const confirmLeave = async () => !scope.dirty() || askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true })
  useEffect(() => {
    registerGuard(view, confirmLeave)
    return () => registerGuard(view, null)
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  return <Pane shown={shown}><DirtyScope.Provider value={scope}>{children(confirmLeave)}</DirtyScope.Provider></Pane>
}

export default function BuilderStudio({ studio, onOpenStudio, onView, onClose, registerGuard, onSaved, onCurrentTeam, onOpenRuns, onOpenAgents,
  SkillsView, onNavigate, onFocusConsumed }) {
  const { registry, error, refresh } = useRegistry(studio.visible)
  const mcpOn = useFeature('mcp')
  const [seen, setSeen] = useState(() => ({ [studio.mode]: true }))
  const [workflowPane, setWorkflowPane] = useState(studio.workflow ? 'detail' : 'list')
  useEffect(() => { setSeen((s) => (s[studio.mode] ? s : { ...s, [studio.mode]: true })) }, [studio.mode])
  useEffect(() => { if (studio.workflow) setWorkflowPane('detail') }, [studio.workflow, studio.request])
  const { askConfirm, askEl } = useAsk()
  const shown = (mode) => studio.mode === mode
  const openAgent = (id) => (id && onNavigate ? onNavigate({ kind: 'agent', agentId: id }) : onOpenAgents?.())
  const views = mcpOn ? VIEWS : VIEWS.filter((view) => view.value !== 'apps')
  // 도서관 보기마다 같은 것 - 열려 있는가, 밖에서 열어 달라는 항목, 에이전트로 가는 길
  const library = (view) => ({
    active: studio.visible && shown(view), request: studio.focus?.[view] || null, onRequestConsumed: (asked) => onFocusConsumed(view, asked),
    roster: registry?.roster || [], onOpenAgent: openAgent, onOpenAgents: () => openAgent(null),
  })
  const pane = (view, children) => (seen[view]
    ? <LibraryPane view={view} shown={shown(view)} registerGuard={registerGuard} askConfirm={askConfirm}>{children}</LibraryPane> : null)
  // Studio 를 닫는 단추는 어느 자리에서든 하나다(`studio-close`) - 캔버스가 열린 Workflows 에서는 캔버스 툴바의 Done 이 그 단추라 머리에 Close 를 두지 않는다.
  // 다만 좁은 창(<900px)에서 목록으로 돌아간 동안은 캔버스의 Done 도 숨어 있으므로 머리 Close 를 좁은 창 전용으로 드러낸다
  const canvasOpen = studio.mode === 'workflows' && !!studio.workflow
  const narrowListClose = canvasOpen && workflowPane === 'list'
  return <section className="h-full flex flex-col" aria-label="Studio" data-testid="builder-studio" data-mode={studio.mode}>
    <header className="pane-header">
      <h1 className="pane-title studio-title">Studio</h1>
      <div className="studio-tabs"><SegTabs label="Studio views" value={studio.mode} onChange={onView} options={views} testId="studio-views" /></div>
      {(!canvasOpen || narrowListClose) && (
        <button type="button" className={narrowListClose ? 'btn-secondary shrink-0 min-[900px]:hidden' : 'btn-secondary shrink-0'}
          onClick={onClose} data-testid="studio-close">Close</button>
      )}
    </header>
    <div className="flex-1 min-h-0 flex flex-col">
      {seen.workflows && (
        <Pane shown={shown('workflows')}>
          <WorkflowsView workflow={studio.workflow} request={studio.request} active={studio.visible && shown('workflows')}
            pane={workflowPane} onPaneChange={setWorkflowPane}
            onOpen={(id) => onOpenStudio('workflows', id)} registry={registry} registryErr={error} refreshRegistry={refresh}
            onClose={onClose} registerClose={(fn) => registerGuard('workflows', fn)} onSaved={onSaved} onCurrentTeam={onCurrentTeam}
            onOpenRuns={onOpenRuns} onOpenAgent={openAgent} onOpenAgents={onOpenAgents} />
        </Pane>
      )}
      {pane('agents', (confirmLeave) => <StudioAgentsView {...library('agents')} registry={registry} registryError={error} confirmLeave={confirmLeave} onOpenStudio={onOpenStudio} />)}
      {pane('tools', (confirmLeave) => <ToolsView {...library('tools')} mcpOn={mcpOn} confirmLeave={confirmLeave} onOpenServer={(id) => onOpenStudio('apps', { kind: 'servers', id })} />)}
      {SkillsView && pane('skills', () => <SkillsView {...library('skills')} onNavigate={onNavigate} />)}
      {pane('apps', (confirmLeave) => <AppsView {...library('apps')} confirmLeave={confirmLeave} />)}
    </div>
    {askEl}
  </section>
}
