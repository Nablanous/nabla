// 프로젝트를 맡은 개인 에이전트(D813)의 순수 판정 - 누가 맡을 수 있는가, 맡기는 말, 주기와 때의 글, 상태 낱말.
// React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잰다 - tests/node/project-manager.test.mjs).

/** 맡기는 말 - 창은 없다. 사람이 제 비서에게 이렇게 말하면 비서가 목표와 주기를 적고 제 일정에 넣는다(`project_manage`) */
export const askText = (name) => `Manage ${name} in Nabla`

/** 이 줄(Agent Hub 의 개인 에이전트 하나, personalServices)이 프로젝트를 맡을 수 있는가 - `ready` 는 지금 맡을 수 있고, `off` 는 Coding threads 만 켜면 된다. 그 밖은 null 이다.
 *  PC Home 으로 온 비서는 늘 된다. 공개 게이트웨이의 연결(구역이 있다)은 이 PC 의 프로젝트를 쓰지 않는다 */
export function managing(entry, connections) {
  if (entry.pcCaller) return 'ready'
  const conn = connections?.[entry.key]
  if (!conn || conn.revoked_at || conn.kind !== 'personal' || conn.tenant || conn.can?.research_scan === true) return null
  return conn.can?.threads === true ? 'ready' : 'off'
}

/** 이 줄이 그 프로젝트를 맡은 비서인가 */
export const manages = ({ assistant }, entry) => assistant.kind === (entry.pcCaller ? 'caller' : 'connection') && assistant.id === (entry.pcCaller?.id || entry.key)
  && (assistant.bot || null) === (entry.bot?.id || null)

const CADENCE = /^P(?:T([1-9]\d*)H|([1-9]\d*)D)$/

/** `PT1H` → `Every hour`, `P1D` 와 `18:00` → `Every day at 18:00`. 읽지 못하면 '' */
export function cadenceText(cadence, at = null) {
  const found = CADENCE.exec(cadence || '')
  if (!found) return ''
  const n = Number(found[1] || found[2])
  const every = found[1] ? (n === 1 ? 'Every hour' : `Every ${n} hours`) : n === 1 ? 'Every day' : n === 7 ? 'Every week' : `Every ${n} days`
  return at ? `${every} at ${at}` : every
}

/** 앞으로 올 때 - `in 20m` · `in 3h` · `in 2d`. 이미 지났으면 `now`, 모르면 '' */
export function untilText(iso, now = Date.now()) {
  const minutes = Math.round((Date.parse(iso || '') - now) / 60_000)
  if (Number.isNaN(minutes)) return ''
  if (minutes < 1) return 'now'
  if (minutes < 60) return `in ${minutes}m`
  return minutes < 48 * 60 ? `in ${Math.round(minutes / 60)}h` : `in ${Math.round(minutes / 1440)}d`
}

/** 맡은 비서의 상태 낱말 - 잘 돌고 있으면 null */
export function managerState(manager) {
  if (!manager.assistant.connected) return { tone: 'warn', label: 'Not connected' }
  if (manager.paused) return { tone: 'idle', label: 'Paused' }
  return manager.report.late ? { tone: 'warn', label: 'Report late' } : null
}
