// 등록 직후의 CLI 점검(`GET /api/registry/roster/{id}/status?fresh=1`, 모델 호출 없음) → 사람이 읽을 한 줄과 그 상태를 푸는 동작. 순수 ESM 이다(React 없음).
//
// 판정은 서버가 한다(`roster_api.agent_status`). 여기는 그 칸을 위에서부터 읽어 가장 앞선 막힘 하나를 고른다 — 모델 꺼짐 · 끝남 → 실행 선언 없음 → 안 깔림 → 로그인 안 됨 → 키 없음 →
// 대화 실패 → 준비됨. 실행 선언이 없으면 `installed` 는 명령을 몰라 거짓이므로 먼저 본다(D526). `logged_in` 은 3상이다(D106 · D110): `null` 은 "모른다" 이지 "됐다" 가 아니다.
// 공식 상태 명령이 준비됐다고 하지 않았으면 Ready 라고 말하지 않는다. 서버의 까닭(`readiness.reason`)은 `detail` 이다 - 접힌 Details 에만 선다.

import { runsOnEndpointKey } from './agentCard.js'

// 실패의 출처(`readiness.source`) → 한 줄. 나머지는 마지막 대화의 실패다
const FAILED = { usage: 'Usage limit reached', probe: 'Its last test failed', engine: 'Not connected in Chat' }

/** `{ state, title, detail, action }` — state: `ready` · `blocked` · `unknown`, action: `login` · `install` · `key` · `open`(에이전트 화면에서 푼다) · `check`. `status` 가 null 이면 읽지 못했다. */
export function healthOf(status) {
  if (!status) return { state: 'unknown', title: "Couldn't check this agent", detail: '', action: 'check' }
  const { state, source, reason, reason_code: code } = status.readiness || {}
  const login = status.login_available ? 'login' : 'open'
  const stuck = (title, action = 'open', at = 'blocked') => ({ state: at, title, detail: reason || '', action })
  if (code === 'model_disabled') return stuck('Model disabled')
  if (code === 'model_ended') return stuck('Model ended')
  if (code === 'model_unavailable') return stuck('Model unavailable')
  if (status.model_missing) return stuck('Its setup is missing')
  if (status.installed === false) return stuck('Not installed on this computer', status.setup?.install ? 'install' : 'open')
  if (status.logged_in === false) return runsOnEndpointKey(status) ? stuck('API key missing') : stuck('Not signed in', login)
  if (status.key === 'missing') return stuck('API key missing', 'key')
  if (state === 'failing') return stuck(FAILED[source] || 'Its last chat failed')
  if (state === 'ready') return { state, title: 'Ready', detail: '', action: 'check' }
  return stuck('Sign-in not confirmed', login, 'unknown')
}
