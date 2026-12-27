// 에이전트 상세의 판정(D522) — 순수 함수라 node 시험(tests/surface/test_agent_detail_logic.py)이 표로 잰다.
//   · signInState — Status 구역의 `Signed in` 줄의 값과 그 줄의 단추.
//   · removePlan — 지우기를 받는 문과 확인 창의 문장. 지울 수 없는 편은 막고 까닭을 말한다.
//   · promptHint — System prompt 칸 밑의 안내 한 줄(D662 4): soul 이 실제로 실리는 자리만 말한다.

/** `Signed in` 줄 `{ text, action }`. 상태를 아직 못 받았거나 로그인이 없는 에이전트(API)면 줄이 없다(text null).
 *  action 은 'official'(공식 로그인 창, D474 - 카드의 Login 과 같은 창이고 같은 조건: 서버가 그 CLI 의 고정 공식 명령을 안다고 하고 로그인이 확인되지
 *  않았다) | 'terminal'(공식 명령이 없을 때 로그아웃이 확인된 CLI 에만 그 에이전트의 터미널, 옛 상세의 Log in · S7) | null.
 *  official · terminal 은 부르는 쪽이 그 창을 열 수 있는가(단추를 줄 수 있는가)다. */
export function signInState(status, { official = false, terminal = false } = {}) {
  if (!status) return { text: null, action: null }
  const li = status.logged_in
  const text = li === true ? 'Yes' : li === false ? 'No' : status.login_available ? 'Unknown' : null
  let action = null
  if (official && status.login_available && li !== true) action = 'official'
  else if (terminal && li === false) action = 'terminal'
  return { text, action }
}

/** Studio 의 하네스 폼이 지은 편인가(D769) - 서버가 특화라고 하는데 분류는 기반인 편은 이것뿐이다. 고치는 곳은 Studio 다 */
export const isStudioForm = (agent) => agent?.specialized === true && agent.agent_class === 'base'

/** 지우기 `{ allowed, route, reason, note }`.
 *  route 는 'harness'(Del 이 만든 dsh 편 - 패치 · models.json 행 · 로스터가 같이 생겨서 같이 지운다) | 'spec'(Studio 가 지은 편, schema 2 - 정의 · 페르소나 ·
 *  바인딩을 같이 치우는 agent-specs 문, D195. 로스터 문은 이 편을 400 으로 거절한다) | 'studio'(Studio 의 하네스 폼이 지은 편, D769 - 설정 파일 · 모델 행까지 치우는
 *  그 폼의 문) | 'roster'.
 *  내장 편(source 가 user 가 아님)은 서버가 거절하므로 막고 `reason` 이 까닭이다. `note(name)` 은 확인 창의 한 문단이다 - 이 PC 에서 찾아 들인 CLI(하네스 카탈로그 출처)는
 *  다음 앱 열기의 자동 등록(D498)이 다시 들인다는 것까지 말한다. */
export function removePlan(agent) {
  if (!agent || agent.source !== 'user') {
    return { allowed: false, route: null, reason: 'Built-in agent — it cannot be removed', note: () => '' }
  }
  const route = agent.runtime === 'dsh' ? 'harness' : agent.schema === 2 ? 'spec' : isStudioForm(agent) ? 'studio' : 'roster'
  const found = agent.runtime === 'cli' && agent.provenance?.source === 'harness-catalog'
  const note = (name) => {
    const what = route === 'harness' ? `${name}, its harness file and its model entry are removed.`
      : route === 'spec' ? `${name} and its instructions are removed.`
      : route === 'studio' ? `${name}, its settings and its model entry are removed.`
        : `${name} is removed from Agent Hub.`
    const back = found ? ' If the CLI is still installed, Nabla adds it again the next time it opens.' : ''
    return `${what} Past runs and chats stay.${back}`
  }
  return { allowed: true, route, reason: '', note }
}

/** System prompt 칸의 안내(D662 4) - 그 글이 실리는 자리만 말한다. soul 은 Nabla 가 돌리는 팀 노드에 실리고, 엔진 Chat 에는 특화 에이전트(엔진 목록에 실린 편)의
 *  오버레이 지시문으로만 실린다 - 기본 에이전트는 엔진의 기본 instance 로 돌고 거기에는 Nabla 의 오버레이가 없다(`engine_threads` 의 대상은 드라이버 · 홈 경로뿐이다) */
export function promptHint(specialized = false) {
  return specialized ? null : "Added to this agent's prompt in agent teams. Chat runs this agent without it."
}
