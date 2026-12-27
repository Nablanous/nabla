// 이 프로젝트에서 일하는 Routine - 팀의 것(D704 · D766)과 Chat 에서 도는 것(D823) - 이 설정 칸의 아래에 선다. 줄을 누르면 Routines 탭의 그 Routine 이, `New team routine` 은 이 프로젝트를
// 고른 새 창이 열린다. Routines 를 열 수 없는 앱(멤버)과 읽지 못한 판에는 서지 않는다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import StateWord from '../../components/StateWord.jsx'

const MODE_NAMES = { research: 'Research', maintain: 'Maintain', build: 'Build' }

export default function ProjectRoutines({ projectId, onOpenAutomations }) {
  const [rows, setRows] = useState(null)
  useEffect(() => {
    if (!projectId || !onOpenAutomations) return undefined
    let stale = false
    api.routines(projectId)
      .then((doc) => { if (!stale) setRows((Array.isArray(doc?.routines) ? doc.routines : []).filter((item) => item && (item.runner === 'team' || item.chat))) })
      .catch(() => { if (!stale) setRows(null) })
    return () => { stale = true }
  }, [projectId, !!onOpenAutomations])  // eslint-disable-line react-hooks/exhaustive-deps
  if (!onOpenAutomations || rows === null) return null
  return (
    <section aria-label="Autonomous routines" className="space-y-2" data-testid="project-routines">
      <div className="flex items-center gap-2">
        <h3 className="flex-1 text-sm font-medium text-ink">Autonomous routines</h3>
        <button type="button" className="btn-ghost btn-sm" data-testid="project-routines-add" onClick={() => onOpenAutomations({ newTeamRoutine: true, projectId })}>New team routine</button>
      </div>
      {rows.length === 0 ? <p className="text-sm text-dim">No routines yet</p> : (
        <div className="settings-group">
          {rows.map((item) => {
            const running = Boolean(item.status?.active)
            const pending = Number(item.pending_proposals) || 0
            const state = running ? 'Running' : item.enabled ? 'On' : 'Off'
            return (
              <button key={item.id} type="button" className="settings-row w-full text-left hover:bg-hover" data-testid="project-routine-row" onClick={() => onOpenAutomations({ routineId: item.id })}>
                <span className="settings-row-text">
                  <span className="settings-row-title">{item.name || item.id}</span>
                  <span className="settings-row-desc">{[item.chat ? 'Chat' : MODE_NAMES[item.mode || 'research'] || item.mode, pending > 0 && `${pending} pending`].filter(Boolean).join(' · ')}</span>
                </span>
                <StateWord tone={running ? 'live' : 'idle'}>{state}</StateWord>
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}
