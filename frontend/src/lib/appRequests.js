// Apps 연결 요청(agent-apps-gallery PRD §5.1)의 순수 판정 한 곳 - Inbox 탭의 수(lib/liveData.js)와 연결 카드(features/marketplace/connect)가 같은 말을 쓴다.
// React · api.js 를 부르지 않아 node 에서 그대로 돈다. 서버 문서는 어떤 칸이 빠져도 던지지 않게 읽는다.
const text = (v) => (typeof v === 'string' ? v : '')

/** 만료 시각이 지났는가. 시각을 읽을 수 없으면 지나지 않은 것으로 친다 - 사람이 볼 기회를 잃는 쪽으로 틀리지 않는다. */
export function requestExpired(raw, now = Date.now()) {
  const at = Date.parse(text(raw && raw.expires_at))
  return Number.isFinite(at) && at <= now
}

/**
 * 지금 사람의 결정을 기다리는 요청인가: 대기(`pending`)이고 만료되지 않았다. 사람이 Apps 탭에서 `+ Add` 한 기록(`origin.kind` 가 `apps_tab`)은
 * 요청 만들기와 승인이 한 동작이라 대기로 남지 않지만, 남아 있어도 세지 않는다 - 사람이 이미 한 일이다.
 */
export function requestWaiting(raw, now = Date.now()) {
  if (!raw || typeof raw !== 'object' || raw.state !== 'pending') return false
  if (raw.origin && raw.origin.kind === 'apps_tab') return false
  return !requestExpired(raw, now)
}

/** Inbox 탭의 수에 더하는 값 - 목록(`GET /api/apps/requests` 의 줄들)에서 대기 요청의 수. 배열이 아니면 0. */
export function waitingRequestCount(rows, now = Date.now()) {
  return Array.isArray(rows) ? rows.filter((raw) => requestWaiting(raw, now)).length : 0
}
