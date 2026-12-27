// 이 브라우저 세션이 보낼 수 있는 길의 거름 - 문은 서버다(능력 표 `backend/route_capabilities.py` · 계정 문 `ApiAuth`). 이 모듈은 보내기 전에 거르기만 한다:
// 그 세션이 쓸 수 없다고 이미 아는 길(PC 주인의 몫)은 서버로 보내지 않아 앱의 주기 읽기가 403 을 쌓지 않게 하고, 그 자리의 화면은 서버의 공유 네트워크 문장 대신
// 이 세션에 맞는 문장을 받는다(`apiFetch` 가 거른 길에 서버의 403 과 같은 꼴의 답을 지어 준다).
// 거름은 사람 여럿 모드의 모듈(공개판에서 빠지는 폴더)이 입구(AccessGate)에서 꽂는다 - 이 모듈은 코어라 그 모듈을 가져오지 않는다. 꽂힌 것이 없으면(주인의 세션 ·
// 한 사람 모드의 자동 로그인 · 공개판) 모든 길이 열려 있고 서버의 문장도 그대로다.
// ⚠️ 아무것도 import 하지 않는다(React 도) - `api.js` 가 이것을 읽고, node 로 `api.js` 를 부르는 시험은 `npm ci` 전에 돈다(tests.yml 의 Run tests 가 Build frontend
// 보다 먼저다 · tests/surface/test_api_session_probe_logic.py). 화면이 다시 그리는 훅은 `useRouteOpen.js` 에 따로 있다 - 같은 시험이 `api.js` 가 패키지 없이 읽히는지 잰다.

let gate = null        // { refusal(method, path) → 문장 | null, explain(detail) → 문장 | null }
const listeners = new Set()

/** 거름을 꽂는다(`{ refusal, explain }`) - null 이면 걷는다. 바뀌면 구독한 화면(`useRouteOpen`)이 다시 그린다. */
export function setRouteGate(next) {
  const value = next && typeof next.refusal === 'function' ? next : null
  if (value === gate) return
  gate = value
  for (const fn of listeners) fn()
}

/** 거름이 바뀌면 부른다 - 해제 함수를 돌려준다(`useSyncExternalStore` 의 subscribe 꼴). */
export function subscribeRouteGate(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

/** 경로만 - 출처(WS 주소의 `ws://host`) · 쿼리 · 조각을 걷는다. */
export function routePath(url) {
  return String(url ?? '').replace(/^[a-z][a-z0-9+.-]*:\/\/[^/]*/i, '').split(/[?#]/, 1)[0]
}

/** 이 세션이 그 길을 보낼 수 없으면 화면에 보일 문장, 아니면 null 이다. WS 는 `method` 가 `'WS'` 다. */
export function routeRefusal(method, url) {
  if (!gate) return null
  return gate.refusal(String(method || 'GET').toUpperCase(), routePath(url)) || null
}

/** 그 길이 이 세션에 열려 있는가 - 지금의 거름으로 한 번 잰다(다시 그리는 화면은 `useRouteOpen`). */
export const routeOpen = (method, url) => !routeRefusal(method, url)

/** 서버의 거절 문장(`detail`)을 이 세션에 맞는 문장으로 바꾼다 - 바꿀 것이 없으면 그대로다. */
export function refusalText(detail) {
  if (!gate || typeof gate.explain !== 'function') return detail
  return gate.explain(detail) || detail
}
