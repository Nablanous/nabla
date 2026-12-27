// Workspace 의 Create project(D747) - 주 동작은 원클릭 관리형 프로젝트다: 설정 창 없이 `Untitled project` 를 만들고 그 화면의 작성칸으로 간다(Workspace.jsx 의 `createManaged`).
// 곁의 화살표 메뉴(`More ways to add a project`)가 Create project 창의 다른 길(새 Git 레포 · 로컬 폴더 · Git URL · GitHub)을 그 폼으로 바로 연다 - 기본 화면은 단추 하나로
// 단순하고, 길을 아는 사람은 한 번 더 눌러 옛 흐름 그대로 간다. 빈 화면이 쓰고, 방 목록 머리의 `+` · `⋯` 도 같은 두 동작이다(RoomNav).
import AgentsHeaderMenu from '../../components/AgentsHeaderMenu.jsx'
import { IconPlus } from '../../components/icons.jsx'
import { ADD_FROM } from './managedProject.js'

/** 다른 길 메뉴의 항목 - `testPrefix-<길 id>` 가 항목의 시험 이름이다 */
export const addFromItems = (onAddFrom, testPrefix) => ADD_FROM.map((s) => ({
  id: s.id, label: s.label, title: s.title, onSelect: () => onAddFrom(s.id), testId: `${testPrefix}-${s.id}`,
}))

export default function CreateProjectButton({ busy = false, onCreate, onAddFrom, testId, menuTestId }) {
  return (
    <div className="flex items-center gap-0.5">
      <button type="button" onClick={onCreate} disabled={busy} aria-busy={busy || undefined} className="btn-primary" data-testid={testId}
        title="Create an empty project and start it with a prompt">
        <IconPlus size={12} /> Create project
      </button>
      <AgentsHeaderMenu variant="caret" testId={menuTestId} label="More ways to add a project" items={addFromItems(onAddFrom, menuTestId)} />
    </div>
  )
}
