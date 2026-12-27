// Agent Hub › Agent Teams 의 채팅 엔진 칸(D656) - 엔진의 에이전트가 실행을 청할 수 있는 팀과 그 상한을 사람이 정한다.
//   · EngineTeamSwitch - 조직도 창(OrgChartDialog)의 `Chat agents can request runs`(팀 하나, `PUT /api/engine/teams/{id}`).
//   · EngineTeamLimits - 구역 머리(tabs/Team.jsx)의 `Chat engine team limits` - 가장 넓은 권한 Plan · Auto-edit(`PUT /api/engine/team-limits`). Auto-edit 로 넓히는
//     고르기는 먼저 묻는다(좁히기는 묻지 않는다). 작업 폴더 뿌리는 이 칸의 설명(`title`)이 이름만 말한다 - 고치는 길은 CLI · 연결 설정이다.
// 둘 다 엔진이 구성된 판에서만 선다(공용 상태 저장소 `useEngineStatus` 의 `configured`) - 아니면 아무것도 그리지도 읽지도 않는다(지금 화면 그대로). 저장은 누르는 즉시라
// 미저장 칸이 없다(D492 의 막음이 필요 없다). 쓰기의 답(목록과 같은 꼴)을 공용 저장소에 놓아(`setEngineTeams`) 두 칸이 같은 값을 본다. 청한 run 은 언제나 Inbox 에서
// 사람의 승인을 기다린다(D472 · D655) - 이 칸들은 청할 수 있는 범위만 바꾼다.
import { useState } from 'react'
import { api } from '../../api.js'
import { useAsk } from '../../components/AskBox.jsx'
import { errorText } from '../../lib/errorText.js'
import { isConfigured } from '../engine-chat/engineChat.js'
import { setEngineTeams, useEngineTeams, useEngineStatus } from '../engine-chat/engineStatus.js'
import { LIMIT_CHOICES, accessOf, limitLabel, limitsHint, teamAccessOf, widensToEdits } from './engineTeams.js'

/** 엔진이 구성된 판에서만 목록을 읽는다 - `{on, access}`(access 는 `accessOf` 의 꼴 또는 null) */
function useEngineTeamAccess(enabled) {
  const engine = useEngineStatus(enabled)
  const on = enabled && isConfigured(engine.status)
  const teams = useEngineTeams(on)
  return { on, access: on ? accessOf(teams.data) : null }
}

/** 상세 메뉴의 한 줄. 엔진이 구성되지 않았거나 목록에 없는 팀에는 항목을 만들지 않는다. */
export function useEngineTeamToggle(teamId, active) {
  const { access } = useEngineTeamAccess(active)
  const [pending, setPending] = useState(null)   // 저장 중인 값 - 그동안 스위치는 고른 값을 보이고 멈춘다
  const [error, setError] = useState(null)
  const row = teamAccessOf(access, teamId)
  const save = async (next) => {
    if (pending !== null) return
    setPending(next)
    setError(null)
    try {
      setEngineTeams(await api.engine.setTeam(teamId, next))
    } catch (e) {
      setError(errorText(e, { doing: 'save this setting' }))
    } finally {
      setPending(null)
    }
  }
  return { error, item: row && {
    id: 'team-engine-allowed', testId: 'team-engine-allowed', label: 'Agents in Chat can run this team',
    title: 'Each run waits for your approval in Inbox.',
    checked: pending ?? row.allowed, disabled: pending !== null, onSelect: () => save(!row.allowed),
  } }
}

/** 구역 머리의 상한 칸 - 엔진이 구성된 판에서 목록을 읽은 뒤에만 선다. `active` 가 거짓이면(탭을 떠났다) 읽지 않는다 */
export function EngineTeamLimits({ active = true }) {
  const { access } = useEngineTeamAccess(active)
  const { askConfirm, askEl } = useAsk()
  const [pending, setPending] = useState(null)
  const [err, setErr] = useState('')
  if (!access) return null
  const value = pending ?? access.maxPermission ?? ''
  const choose = async (next) => {
    if (pending !== null || next === value || !LIMIT_CHOICES.includes(next)) return
    if (widensToEdits(value, next) && !(await askConfirm('Let chat agents ask for team runs that edit files?', {
      hint: 'Each run still waits for your approval in Inbox.', confirmLabel: 'Allow Auto-edit' }))) return
    setPending(next)
    setErr('')
    try {
      setEngineTeams(await api.engine.setTeamLimits({ max_permission: next }))
    } catch (e) {
      setErr(errorText(e, { doing: 'save the limit' }).line)
    } finally {
      setPending(null)
    }
  }
  return (
    <div className="ml-auto flex items-center gap-2 min-w-0" role="group" aria-label="Chat engine team limits" title={limitsHint(access)}
      data-testid="engine-team-limits">
      <span className="text-xs text-dim whitespace-nowrap">Chat engine team limits</span>
      <select className="input w-auto text-sm" aria-label="Highest permission chat agents can ask for" value={value} disabled={pending !== null}
        onChange={(e) => choose(e.target.value)} data-testid="engine-team-max-permission">
        {!value && <option value="" disabled>{limitLabel(null)}</option>}
        {LIMIT_CHOICES.map((choice) => <option key={choice} value={choice}>{limitLabel(choice)}</option>)}
      </select>
      {err && <span role="alert" className="text-xs text-err truncate" title={err}>{err}</span>}
      {askEl}
    </div>
  )
}
