// 이 개인 에이전트가 맡은 프로젝트(D813) - 줄을 누르면 그 프로젝트의 방이 열린다. 맡은 것이 없으면 맡기는 말 한 줄이 그 자리에 선다(양식은 없다 - 사람이 비서에게 말한다).
// 맡을 수 없는 에이전트에 맡은 것도 없으면 서지 않는다. 이 길이 없는 판에서도 서지 않는다.
import ProjectFace from '../../components/ProjectFace.jsx'
import StateWord from '../../components/StateWord.jsx'
import { relTime } from '../../lib/format.js'
import { useLiveProjects } from '../../lib/liveData.js'
import { openProjectRoom } from '../../lib/projectNav.js'
import { CopyAsk } from '../workspace/ManagerPanel.jsx'
import { askText, managerState, manages, managing } from '../workspace/managerModel.js'
import { useProjectManagers } from '../workspace/useManagers.js'
import { BoardRow } from './Equipment.jsx'

function Project({ manager }) {
  const state = managerState(manager)
  return (
    <div className="equip-item">
      <button type="button" className="equip-line" onClick={() => openProjectRoom(manager.project_id)} data-testid="personal-project">
        <ProjectFace id={manager.project_id} name={manager.project} />
        <span className="min-w-0 flex-1 truncate">{manager.project}</span>
        {state ? <StateWord tone={state.tone} className="shrink-0">{state.label}</StateWord>
          : <span className="equip-word">{manager.last_check_at ? `Checked ${relTime(manager.last_check_at)}` : 'Not checked yet'}</span>}
      </button>
    </div>
  )
}

/** `entry` 는 Agent Hub 의 개인 에이전트 줄 하나(personalServices), `connections` 는 이 PC 의 연결 문서들(id → 문서)이다 */
export default function PersonalProjects({ entry, connections, active = true }) {
  const { managers } = useProjectManagers(active)
  const { projects } = useLiveProjects(active)
  const mine = (managers || []).filter((manager) => manages(manager, entry))
  // 정기적으로 Nabla 를 살피는 일은 사용자가 고른 비서 하나에게만 권한다 — 이미 맡은 비서가 있으면 다른 비서마다 권하지 않는다
  const someoneChosen = (managers || []).length > 0
  const first = !someoneChosen && managing(entry, connections) === 'ready' && projects?.[0]
  if (!managers || !(mine.length || first)) return null
  return (
    <div className="settings-group" data-testid="personal-agent-projects">
      <BoardRow title="Projects">
        {mine.map((manager) => <Project key={manager.project_id} manager={manager} />)}
        {!mine.length && (
          <div className="equip-line" data-testid="personal-project-ask">
            <span className="min-w-0 flex-1 truncate text-mut">{`Say “${askText(first.name)}”`}</span><CopyAsk name={first.name} />
          </div>
        )}
      </BoardRow>
    </div>
  )
}
