// `Requests from this agent` - 에이전트(또는 개인 연결)가 낸 요청의 목록. **낸 쪽**으로 거른다(대상이 아니다 - catalogView 의 requestsFromAgent · requestsFromConnection):
// 개인 에이전트(dot 따위)는 다른 에이전트를 위해 요청하므로 줄은 `<앱> for <대상>` 으로 대상을 말한다(자기 자신을 위한 요청은 대상을 말하지 않는다).
// 닿지 않는 에이전트의 Apps 보기(AgentApps), 개인 에이전트의 상세(PersonalAgentDetail - `board` 라 장착판의 한 줄로 선다)와 MCP 봇 창(PersonalConnect)이 같이 쓴다.
// `quiet` 면 읽는 동안에도 뼈대를 그리지 않는다 - 봇 창과 개인 에이전트의 상세는 요청이 있을 때만 이 목록을 세운다(D634).
// 읽는 중이면 뼈대, 읽지 못했으면 오류 한 줄과 `Try again`(읽지 못한 것을 "요청이 없다" 로 말하지 않는다 - 다시 읽는 동안 그 단추는 바쁨 표시로 남는다), 라우트가 없는 판(404)은 빈 목록이다.
// 빈 목록은 구역 자체를 그리지 않는다(닿지 않는 에이전트의 보기는 이유 한 줄만 남는다).
// 앱 이름(`byApp`)과 에이전트 이름(`agentRows`)은 부르는 쪽이 이미 읽은 것을 받는다 - 모르는 id 는 id 그대로 보인다.
// 시험용 id: `<testId>` 구역 · `<testId>-row` 줄(안에 `-title` · `-state`) · `<testId>-loading` · `<testId>-error` · `<testId>-retry`.
import { useMemo } from 'react'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import AppLogo from './AppLogo.jsx'
import { appsErrorLine, requestTarget, requestsFromAgent, requestsFromConnection } from './catalogView.js'
import { useAppRequests } from './useApps.js'

export default function RequestsFrom({ from, byApp, agentRows, active = true, quiet = false, board = false, testId = 'agent-apps-requests' }) {
  const requests = useAppRequests(active)
  const mine = useMemo(
    () => (from.kind === 'connection' ? requestsFromConnection(requests.rows, from.id) : requestsFromAgent(requests.rows, from.id)),
    [requests.rows, from.kind, from.id])
  const nameOf = (id) => agentRows.find((a) => a.id === id)?.name || id

  if (!requests.loaded) return quiet ? null : <SkeletonLines rows={2} label="Loading requests" testId={`${testId}-loading`} />
  if (!mine.length && !requests.error) return null
  const failed = requests.error && (
    <div className={`flex items-start gap-3${board ? ' equip-note' : ' mb-2'}`} role="alert" data-testid={`${testId}-error`}>
      <p className="min-w-0 flex-1 text-sm text-err">{appsErrorLine(requests.error, 'load the requests')}</p>
      <button type="button" className="btn-secondary btn-sm shrink-0" aria-busy={requests.busy} onClick={requests.retry} data-testid={`${testId}-retry`}>Try again</button>
    </div>
  )
  const lines = mine.map((r) => {
    const target = requestTarget(r, nameOf)
    const app = byApp.get(r.app)?.name || r.app
    return (
      <li key={r.id} className="equip-line" data-testid={`${testId}-row`} data-request={r.id}>
        <AppLogo id={r.app} name={app} size={20} className="shrink-0" />
        <span className="min-w-0 flex-1 truncate" title={target ? `${app} for ${target}` : app} data-testid={`${testId}-title`}>
          {app}
          {target && <span className="text-mut"> for {target}</span>}
        </span>
        <span className="equip-word" data-testid={`${testId}-state`}>{r.label}</span>
      </li>
    )
  })
  if (board) return <div className="settings-group" data-testid={testId}><BoardRow title="App requests">{failed}<ul>{lines}</ul></BoardRow></div>
  return (
    <section data-testid={testId}>
      <h3 className="mb-1 text-xs font-medium text-mut">Requests from this agent</h3>
      {failed}
      {lines.length > 0 && <ul className="-mx-2">{lines}</ul>}
    </section>
  )
}
