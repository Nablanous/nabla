// 앱이 열릴 때 이 PC 의 에이전트를 찾아 들이는 훅(D498 — D151 1 개정). 상태 기계는 `autoRegister.js` 에 있고 여기서는 진짜 `api` · 공용 저장소를 꽂는다.
//
// 앱 수명당 한 번이다: 저장소는 모듈 하나(`flow`)라 `useAutoRegister()` 를 몇 번 불러도, 탭을 몇 번 오가도, StrictMode 가 효과를 두 번 돌려도 POST 는 한 번이다.
// 예전에는 Agents 탭의 모듈 깃발(`adoptedThisSession`)이 그 일을 했다 - 이제 Agents 탭은 들어올 때 부르지 않고 `Rescan` 만 사람이 누르는 길로 남는다.
// 부르는 자리는 `AgentsFoundNotice`(App 의 `AppContent`)이고, 찾는 중인지(`looking`)는 Agent Hub 가 구독만 해서 읽는다.
// AccessGate 는 인증 만료에도 앱을 유지한다. 현재 인증을 확인한 owner 만 시작하고, 로컬 멤버는 HOST 등록을 시도하지 않는다.
// D510 의 자기 호스팅 원격 owner 도 `via: session` 이므로 이 PC 와 같은 길을 쓴다.
import { useEffect, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { readAgents, refreshRegistry } from '../../lib/liveData.js'
import { createAutoRegister } from './autoRegister.js'
import { registeredCount } from './notice.js'

// 이 창 세션(`sessionStorage` - 새로 고침은 같은 세션이다)에서 이미 확인했는가. 에이전트가 하나라도 등록된 것을 안 채 `adopt-all` 이 답한 뒤에만 적는다 - 뒤의 새로 고침은
// 이 PC 를 다시 훑지 않는다(진짜 호출은 몇 초다). 실패한 검색과 에이전트가 하나도 없는 뿌리는 적지 않아 새로 고침이 다시 찾는다. 새 창 · 앱 다시 열기는 다시 확인하고,
// 그 사이에 깐 CLI 는 Agents 의 `Rescan` 이 들인다.
const CHECKED_KEY = 'nabla.auto-register.checked'
const checkedThisSession = () => { try { return window.sessionStorage.getItem(CHECKED_KEY) === '1' } catch { return false } }
const markChecked = () => { try { window.sessionStorage.setItem(CHECKED_KEY, '1') } catch { /* 막힌 저장소 - 새로 고침이 다시 확인한다 */ } }
/** 이 창 세션이 앞서 확인했다 - 이번에는 찾지 않으므로 `firstRoot` 는 끝내 모름이다 */
export const CHECKED_BEFORE = checkedThisSession()
let registered = 0

const flow = createAutoRegister({
  // 도는 읽기가 있으면 합쳐진다(App 이 마운트에서 같은 읽기를 이미 띄웠다) - 등록 수는 이 응답의 로스터 길이다. 모델 목록까지 기다리면 첫 창이 몇 초 늦게 선다
  readRoster: () => readAgents().then((roster) => { registered = registeredCount(roster) || 0; return roster }),
  adopt: () => api.adoptAllAgents().then((out) => { if (registered > 0 || out?.added?.length) markChecked(); return out }),
  refresh: () => refreshRegistry(true),
  readStatus: (id) => api.agentStatus(id),
})

/** `{ looking, adopted, notice, dismissed, settledSeq, firstRoot }` - 구독만 한다(시작시키지 않는다). */
export function useAutoRegisterState() {
  return useSyncExternalStore(flow.subscribe, flow.getState, flow.getState)
}

/** 한 번 시작시키고 같은 상태를 돌려준다. 앱에서 한 곳(`AgentsFoundNotice`)만 부른다. */
export function useAutoRegister(enabled) {
  useEffect(() => { if (enabled && !checkedThisSession()) flow.start() }, [enabled])
  return useAutoRegisterState()
}

/** 안내를 닫는다 - 닫으면 다시 뜨지 않는다(같은 조건이 다시 서지 않는다: 들인 뒤에는 등록 수가 0 이 아니다). */
export function dismissAutoRegisterNotice() {
  flow.dismiss()
}
