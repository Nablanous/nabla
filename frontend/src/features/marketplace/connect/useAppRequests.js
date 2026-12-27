// 연결 카드의 데이터 - 요청 줄의 읽기, 사람의 결정(승인 · 거절 · 키 넣기), 끝난 카드가 화면에 남게 하는 규칙.
//
//   · 줄은 lib/liveData.js 의 공용 저장소 한 벌이다(Inbox 탭의 수 · Chat 의 카드 · Inbox 의 카드가 같은 읽기를 나눈다 - 카드마다 읽지 않는다). 이 파일은 그 줄을
//     카드가 쓰는 꼴(connectModel.connectRow)로 읽어 줄 뿐이다. MK4 의 `useApps.useAppRequests`(에이전트 상세의 `Requests from this agent` 목록용 지역 읽기)와 다른 훅이다.
//   · 결정이 서버에 닿으면(성공이든 실패든) 카드 · 레일 수 · Installed 가 모두 새 모습을 보게 다시 읽는다. 실패는 화면이 낡았다는 뜻일 수 있다(다른 창이 먼저 닫았다).
//   · 키는 이 파일의 함수를 한 번 지나 본문으로만 간다 - 어디에도 담아 두지 않는다.
import { useMemo, useRef } from 'react'
import { api } from '../../../api.js'
import { refreshInbox, useLiveAppRequests } from '../../../lib/liveData.js'
import { refreshAgents } from '../useApps.js'
import { clientBody, connectRows, denyBody, keyBody, stageOf } from './connectModel.js'

// 같은 줄 배열은 한 번만 읽는다 - 대화의 턴마다 이 훅을 쓰므로 파싱을 턴 수만큼 되풀이하지 않는다
let parsedFrom = null
let parsed = []
function parse(raw) {
  if (raw !== parsedFrom) { parsedFrom = raw; parsed = connectRows(raw) }
  return parsed
}

/** `{ rows, loaded, missing, error }` - 서버의 요청 줄들(카드 꼴). `missing` 은 이 판에 요청 라우트가 없다(404)는 뜻이다. */
export function useConnectRequests(active = true) {
  const snap = useLiveAppRequests(active)
  const rows = useMemo(() => parse(snap.rows), [snap.rows])
  return useMemo(() => ({ rows, loaded: snap.loaded, missing: snap.missing, error: snap.error }), [rows, snap.loaded, snap.missing, snap.error])
}

// ── 사람의 결정 ──────────────────────────────────────────────────────────────

// `wait` 가 거짓이면 다시 읽기를 기다리지 않고 응답을 바로 돌려준다 - 승인은 응답을 받자마자 제공자의 창을 열어야 한다(눌림에서 멀어질수록 팝업 차단기가 막는다)
async function settle(call, { wait = true } = {}) {
  try {
    return await call()
  } finally {
    const refreshed = Promise.allSettled([refreshInbox(true), refreshAgents(true)])
    if (wait) await refreshed
  }
}

/** 승인 - 서버가 브라우저 세션을 확인한 뒤 로그인을 시작할 방법을 돌려준다(`{ request, sign_in }` - 모양은 connectModel.signInStart). 세션이 없으면 403 `needs: "session"` 이다. */
export const approveRequest = (id) => settle(() => api.apps.approveRequest(id), { wait: false })

/** Installed · 앱 상세의 첫 `Sign in` - 요청 만들기와 승인이 한 동작이다. 이 화면이 이미 시작한 요청의 이어 가기는 `approveRequest`를 쓴다. */
export const signInFor = (agentId, appId) => settle(() => api.apps.signIn(agentId, appId), { wait: false })

/** 거절 - 사유(`note`, 있으면)는 에이전트에게 돌아간다. */
export const denyRequest = (id, note) => settle(() => api.apps.denyRequest(id, denyBody(note)))

/** 키 넣기 - 값은 본문으로만 간다. `requestId` 를 실어야 서버가 그 요청을 `connected` 로 닫는다. 서버가 키링에 쓰고 응답에는 되돌아오지 않는다. */
export const submitKey = (agentId, appId, value, requestId = '') => settle(() => api.apps.setKey(agentId, appId, keyBody(value, requestId)))

/** 사람이 만든 OAuth 앱의 client ID · secret 넣기(Slack · Google) - 같은 키 라우트다. 저장하면 앱마다 한 벌이고 로그인은 이어서 다시 시작한다. */
export const submitClient = (agentId, appId, clientId, clientSecret) => settle(() => api.apps.setKey(agentId, appId, clientBody(clientId, clientSecret)))

// ── 끝난 카드가 남는 규칙 ────────────────────────────────────────────────────

const TERMINAL = new Set(['connected', 'denied', 'expired', 'cancelled'])
const byAge = (a, b) => (a.createdAt < b.createdAt ? -1 : a.createdAt > b.createdAt ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0)

/**
 * 한 번 보인 카드는 이 화면이 열려 있는 동안 남는다 - 사람이 `Connect` 를 눌러 `Connected` 가 된 카드가 곧바로 사라지면 끝난 것을 확인할 수 없다.
 * `shouldShow(row)` 가 처음 참이 되는 순간부터 그 줄은 보이는 줄이고(모듈 수준의 안정된 함수를 넘긴다), 이후 서버의 줄이 있으면 그 모습을, 서버의 목록에서 사라졌으면
 * 끝난 상태(연결됨 · 거절 · 만료 · 취소)로 마지막에 본 모습을 그대로 든다. 대기나 로그인 중에 사라진 줄은 서버가 지운 것이라 함께 내린다. 오래된 것이 앞이다.
 * `resetKey` 가 바뀌면 기억을 비우고 다시 시작한다 - 사람이 그 화면을 떠났다 돌아오면 끝난 카드가 쌓여 있지 않게(Inbox 는 탭을 숨겨 둘 뿐 닫지 않는다).
 */
export function useShownRows(rows, shouldShow, resetKey = 0) {
  const shown = useRef({ key: resetKey, map: new Map() })     // map: id -> 마지막으로 본 줄
  return useMemo(() => {
    if (shown.current.key !== resetKey) shown.current = { key: resetKey, map: new Map() }
    const seen = shown.current.map
    const byId = new Map(rows.map((row) => [row.id, row]))
    for (const row of rows) if (shouldShow(row)) seen.set(row.id, row)
    const out = []
    for (const [id, last] of [...seen]) {
      const current = byId.get(id)
      if (current) { seen.set(id, current); out.push(current) }
      else if (TERMINAL.has(stageOf(last))) out.push(last)
      else seen.delete(id)
    }
    return out.sort(byAge)
  }, [rows, shouldShow, resetKey])
}
