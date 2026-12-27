// Studio 캔버스의 툴바 - **한 줄**이다(ui-overhaul §8.5, B1). 꺾이지 않는다(flex-nowrap): 왼쪽은 줄어들 수 있는 자리(팀 이름은 자른다)이고 오른쪽은 늘 같은 순서의
// 고정 묶음이라(검증 표시 · 되돌리기 · Add · Run · `⋯`) 늦게 나타나는 칸(검증 표시는 ~0.5초 뒤)이 다른 단추를 밀지 않는다.
//
//   [Done]  Teams ▾   Unsaved changes  [Save]                    ⚠ 2   ↶ ↷   [+ Add]   [▶ Run]   ⋯
//
// 주 동작은 `Run` 하나다(P1) - 저장은 보조 단추이고, 바뀐 것이 있을 때(그리고 저장할 노드가 있을 때)만 선다. 도는 동안 Run 자리가 Stop 이 되고 상태 글은 실행 띠로 간다.
// 저장 상태 글은 바뀐 것이 있을 때만 보인다 - 쉬는 `Saved` 는 화면 읽기 프로그램에만 남는다(`save-state` 의 data-dirty 는 그대로다). 노드가 없는 팀은 그 자리가 비어
// 있다(빈 캔버스가 Add node 를 말하고 Run 의 툴팁이 까닭을 말한다).
// 줄이 COMPACT_BELOW 보다 좁으면 Add 와 되돌리기 묶음이 `⋯` 메뉴의 항목으로 접힌다(툴바는 어느 상태에서도 한 줄이다). 홈(working 없음)에서는 왼쪽만 그린다.
import { useLayoutEffect, useRef, useState } from 'react'
import { IconPlay, IconStop, IconUndo, IconRedo } from '../icons.jsx'
import IconButton from '../IconButton.jsx'
import { withShortcut } from '../../lib/shortcuts.js'
import { AddBlockMenu } from './AddBlockMenu.jsx'
import { IssuesMenu } from './IssuesMenu.jsx'
import { OverflowMenu } from './ToolbarMenus.jsx'
import { TeamSwitcher } from './TeamSwitcher.jsx'

// 이 폭(px) 아래면 접는다. 문턱은 창이 아니라 줄(툴바)의 폭에 걸려 있어 틀이 바뀌어도 그대로다 - 1024x768 창의 줄은 옛 사이드바(224px) 판에서 800px 였고(2026-10-23, 밝은
// 판에서 잰 값) 레일(48px) 판에서는 976px 라 접히지 않는다. 856 은 그 800px 줄이 접히는 쪽에 서도록 40px 여유를 둔 840 에 줄의 좌우 여백이 24px 로 늘어난 16px 를 더한 값이고, 아래 최악보다 넓어 레일 판에서도 안전하다.
// 접지 않은 툴바가 한 줄에 들어가려면 팀 이름이 가장 짧게 잘린 채 저장 상태 · Save · 검증 표시가 모두 선 최악의 경우에도 700px 가 못 된다.
export const COMPACT_BELOW = 856

function useCompact(ref) {
  const [compact, setCompact] = useState(false)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    const measure = () => setCompact(el.clientWidth < COMPACT_BELOW)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [ref])
  return compact
}

export default function BuilderToolbar({ team = null, teams = [], state, issues = null, addMenu, actions }) {
  const { dirty, nodeCount, saving, historyOpen, canUndo, canRedo, withRun, running, runWhyNot, exportWhyNot, saveWhyNot = '' } = state
  const rowRef = useRef(null)
  const moreRef = useRef(null)
  const compact = useCompact(rowRef)
  const editing = !!team && !historyOpen        // Run history 를 보는 동안은 캔버스 편집 단추를 감춘다 - 가려진 캔버스에 닿는 동작이 없게
  return (
    <div ref={rowRef} data-testid="studio-toolbar" data-compact={compact ? 'true' : 'false'}
      className="flex min-w-0 flex-nowrap items-center gap-2 px-5 py-2">
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <button type="button" onClick={actions.done} className="btn-secondary shrink-0" data-testid="studio-close" title="Close Studio">Done</button>
        <TeamSwitcher currentId={team?.id} currentName={team?.name} unsaved={team?.unsaved} teams={teams}
          onPick={actions.pickTeam} onNew={actions.newTeam} />
        {team && nodeCount > 0 && (
          <span data-testid="save-state" data-dirty={dirty ? 'true' : 'false'} className={dirty ? 'shrink-0 whitespace-nowrap text-sm text-dim' : 'sr-only'}>
            {dirty ? 'Unsaved changes' : 'Saved'}
          </span>
        )}
        {editing && dirty && nodeCount > 0 && (
          <button type="button" onClick={actions.save} disabled={saving || !!saveWhyNot} aria-busy={saving} className="btn-secondary shrink-0"
            data-testid="studio-save" data-dirty="true" title={saveWhyNot || withShortcut('Save', 'mod+s')}>Save</button>
        )}
      </div>
      {team && (
        <div className="flex shrink-0 items-center gap-2">
          {issues && <IssuesMenu errors={issues.errors} warnings={issues.warnings} />}
          {editing && !compact && (
            <div className="btn-group" role="group" aria-label="History">
              <IconButton label="Undo" title={withShortcut('Undo', 'mod+z')} icon={IconUndo} size="md" onClick={actions.undo} disabled={!canUndo} data-testid="studio-undo" />
              <IconButton label="Redo" title={withShortcut('Redo', 'mod+shift+z')} icon={IconRedo} size="md" onClick={actions.redo} disabled={!canRedo} data-testid="studio-redo" />
            </div>
          )}
          {editing && <AddBlockMenu {...addMenu} compact={compact} returnTo={moreRef} />}
          {withRun && (running ? (
            <button type="button" onClick={actions.stop} className="btn-danger" data-testid="studio-stop" title="Stop before the next model call">
              <IconStop size={14} /> Stop
            </button>
          ) : (
            <button type="button" onClick={actions.run} disabled={!!runWhyNot} className="btn-primary" data-testid="studio-run" title={runWhyNot || 'Run team'}>
              <IconPlay size={14} /> Run
            </button>
          ))}
          <OverflowMenu compact={compact && editing} canUndo={canUndo} canRedo={canRedo} withRun={withRun} exportWhyNot={exportWhyNot} buttonRef={moreRef}
            onAddNode={actions.addNode} onUndo={actions.undo} onRedo={actions.redo} onTeamSettings={actions.teamSettings} onRunHistory={actions.runHistory}
            onTidy={actions.tidy} onDuplicate={actions.duplicate} onSaveAs={actions.saveAs} onExport={actions.exportTeam} onShortcuts={actions.shortcuts} />
        </div>
      )}
    </div>
  )
}
