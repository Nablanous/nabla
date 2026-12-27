// 지금 도는 run 목록 — '이 에이전트가 작동 중인가'·'사람을 기다리는가'의 출처(M3-B, D108).
//
// 원천은 `GET /api/runs/active`(옛 /agents/activity 의 후신). 폴링은 lib/liveData.js 의 공용 저장소 한 벌이 한다 —
// 켜 둔 자리(App 사이드바 · Chat 픽커 · Agents 카드 · Runs 의 In progress)가 여럿이어도 3초에 한 번, 탭이 안 보이면
// 쉰다(D118 감사 F-13). 옛 판은 자리마다 따로 폴링해 같은 요청이 3초에 서너 번 나갔다.
export { useAgentActivity, activityOf } from './liveData.js'
