// 프로젝트의 기록 칸(D669 · D766) - 방의 ⋯ 이 옆 칸에 연다. 이 프로젝트의 기록을 새로운 것부터 보인다. 재료는 둘이다: 서버의 기록(`GET /api/projects/{id}/activity` - 추적 원장에서
// 이 프로젝트의 열쇠를 단 행, Workspace 에서 한 일, 엔진 세션의 시작)과 공통 Tasks 계약의 이 프로젝트 일(만든 때 · 마지막으로 바뀐 때). 칸이 열린 동안만 읽는다.
// 거름은 종류가 늘 서고, 에이전트와 사람은 둘 이상일 때만 선다. 맨 위의 한 줄은 지난 7일의 쓰임이다(엔진이 세지 않았으면 서지 않는다).
import { useMemo, useState } from 'react'
import EmptyState from '../../components/EmptyState.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import { IconActivity } from '../../components/icons.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { relTime } from '../../lib/format.js'
import { ACTIVITY_KINDS, NONE, activityChoices, activityRows, filterActivity, spendLine, taskActivity } from '../../lib/projectSessions.js'

const EVERYTHING = [{ value: 'any', label: 'Everything' }, ...ACTIVITY_KINDS]
const named = (first, names) => [{ value: 'any', label: first }, ...names.map((name) => ({ value: name, label: name }))]

function Filter({ label, value, options, onChange, testId }) {
  return (
    <select aria-label={label} className="input w-auto text-sm" value={value} onChange={(e) => onChange(e.target.value)} data-testid={testId}>
      {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  )
}

/** `model` 은 Workspace 의 화면 모델이다 - 기록(`activity`)과 지난 7일의 쓰임(`overview`)을 이 칸이 읽는다 */
export default function ProjectActivity({ model, projectId, scope, active = true }) {
  const activity = model.activity(projectId, active, scope)
  const overview = model.overview(projectId, active && !scope?.child)
  const rows = useMemo(() => (activity.rows === null ? null : activityRows(activity.rows, taskActivity(activity.tasks))), [activity.rows, activity.tasks])
  const [filters, setFilters] = useState({ person: 'any', agent: 'any', kind: 'any' })
  const choices = useMemo(() => activityChoices(rows || []), [rows])
  const spend = overview.doc && !overview.doc.spendIncomplete ? spendLine(overview.doc.spend) : NONE
  const set = (key) => (value) => setFilters((f) => ({ ...f, [key]: value }))
  if (rows === null && !activity.error) return <SkeletonLines rows={5} label="Loading activity" testId="activity-loading" />
  if (rows === null) return <ErrorState title="Couldn't load activity" detail={activity.error} onRetry={activity.retry} testId="activity-error" />
  if (rows.length === 0) return <EmptyState icon={IconActivity} title="No activity yet" testId="activity-empty" />
  // 고른 이름이 새로 읽은 줄에서 사라졌으면 그 거름은 없는 것이다
  const now = { kind: filters.kind, agent: choices.agents.includes(filters.agent) ? filters.agent : 'any', person: choices.people.includes(filters.person) ? filters.person : 'any' }
  const shown = filterActivity(rows, now)
  return (
    <div className="space-y-3" data-testid="project-activity">
      {spend !== NONE && <p className="text-xs text-mut" data-testid="activity-spend">Last 7 days: <span className="tabular-nums text-ink">{spend}</span></p>}
      <div className="flex flex-wrap items-center gap-2">
        <Filter label="Kind" value={now.kind} options={EVERYTHING} onChange={set('kind')} testId="activity-kind" />
        {choices.agents.length > 1 && <Filter label="Agent" value={now.agent} options={named('Any agent', choices.agents)} onChange={set('agent')} testId="activity-agent" />}
        {choices.people.length > 1 && <Filter label="Person" value={now.person} options={named('Anyone', choices.people)} onChange={set('person')} testId="activity-person" />}
      </div>
      {activity.error && <ErrorState title="Couldn't refresh activity" detail={activity.error} onRetry={activity.retry} testId="activity-refresh-error" />}
      {shown.length === 0 ? <p role="status" className="py-6 text-center text-sm text-mut" data-testid="activity-filter-empty">Nothing matches</p> : (
        <ol className="divide-y divide-line" aria-label="Activity" data-testid="activity-list">
          {shown.map((row) => (
            <li key={row.id} className="py-2" data-testid="activity-row" data-kind={row.kind}>
              <p className="text-sm text-ink break-words">{row.text}</p>
              <p className="text-xs text-dim">
                {[row.person?.name, row.agent].filter(Boolean).map((name) => `${name} · `).join('')}<time dateTime={row.at} title={new Date(row.at).toLocaleString()}>{relTime(row.at) || NONE}</time>
              </p>
            </li>
          ))}
        </ol>
      )}
      {activity.truncated && <p role="status" className="text-xs text-dim" data-testid="activity-truncated">Older entries are not listed</p>}
    </div>
  )
}
