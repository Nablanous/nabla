// Agent Teams 의 채팅 엔진 칸(D656) - 순수 판정 모듈이다(React · api.js 를 부르지 않는다).
//   · 조직도 창의 `Chat agents can request runs` - 엔진에 허락할 팀의 목록(`GET /api/engine/teams`)에서 그 팀의 줄을 찾는다.
//   · 구역 머리의 `Chat engine team limits` - 엔진 연결의 가장 넓은 권한(Plan · Auto-edit)과, 넓히는 고르기인가.
// 어느 팀이 엔진에 보이는가 · 그 권한을 받는가는 서버(`backend/chat_engine_teams.py`)가 정하고 여기서 다시 짓지 않는다. 엔진의 에이전트가 청한 run 은 언제나
// Inbox 에서 사람의 승인을 기다린다(D472 · D655) - 이 칸들은 청할 수 있는 범위만 바꾼다.
import { permissionLabel } from '../../lib/chatPermission.js'

// 엔진 연결이 받는 권한 상한 - 연결의 어휘(서버 `tasks.PERMISSIONS`)이고 가장 좁은 것부터다. `full` 은 어떤 연결에도 없다(D200)
export const LIMIT_CHOICES = ['plan', 'edits']

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v) => (typeof v === 'string' ? v : '')

/**
 * 목록의 답 → `{teams: [{id, name, allowed, saved}], maxPermission, roots: [{name, path}]}`. 꼴이 틀린 답은 null 이다(칸을 그리지 않는다).
 * `maxPermission` 은 연결의 상한이거나 null(손으로 망가뜨린 연결 - 서버는 그때 엔진의 요청을 모두 거절한다).
 */
export function accessOf(view) {
  if (!isObj(view) || !Array.isArray(view.teams)) return null
  const teams = view.teams.filter((row) => isObj(row) && typeof row.id === 'string' && row.id)
    .map((row) => ({ id: row.id, name: text(row.name) || row.id, allowed: row.allowed === true, saved: row.saved !== false }))
  const roots = (Array.isArray(view.workspace_roots) ? view.workspace_roots : [])
    .filter((root) => isObj(root) && typeof root.name === 'string').map((root) => ({ name: root.name, path: text(root.path) }))
  return { teams, maxPermission: LIMIT_CHOICES.includes(view.max_permission) ? view.max_permission : null, roots }
}

/** 그 팀의 줄 - 목록을 아직 못 읽었거나 그 팀이 목록에 없으면 null(스위치를 그리지 않는다) */
export const teamAccessOf = (access, id) => (access ? access.teams.find((row) => row.id === id) || null : null)

/** 상한 칸의 이름 - Chat 입력창의 권한 칸과 같은 이름이다(Plan · Auto-edit) */
export const limitLabel = (value) => permissionLabel(value) || value || 'Not set'

/** 파일을 고치는 run 까지 청하게 넓히는 고르기인가(→ Auto-edit) - 이것만 먼저 묻는다. 좁히기(→ Plan)는 묻지 않는다 */
export const widensToEdits = (from, to) => to === 'edits' && from !== 'edits'

/** 상한 칸의 설명 - 작업 폴더 뿌리의 이름까지(경로는 싣지 않는다). 구역 머리의 칸이 `title` 로 보인다 */
export function limitsHint(access) {
  const names = (access?.roots || []).map((root) => root.name)
  const folders = names.length ? `Workspace roots: ${names.join(', ')}.` : 'No workspace roots, so chat agents can ask only for runs without a folder.'
  return `The highest permission chat agents can ask for when they request a team run. Each run still waits for your approval in Inbox. ${folders}`
}
