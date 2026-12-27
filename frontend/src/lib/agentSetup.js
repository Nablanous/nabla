// 설치 · 갱신 · 갈아타기 창의 순수 판정(D519, D862) — 무엇을 보이고, 끝난 뒤 무엇이라 말하는가. React import 없음 - 노드 시험이 부른다(tests/surface/test_agent_health_view_logic.py).
// 문장은 서버의 고정 표(`agent_installers`)가 준 것(`offer`)을 그대로 보인다 - 여기서 짓거나 고치지 않는다.

export const SETUP_ACTIONS = ['install', 'update', 'switch']

/** 이 동작의 문장 - 표에 없으면 null(창은 공식 문서 링크만 보인다) */
export function commandOf(offer, action) {
  if (!offer || !SETUP_ACTIONS.includes(action)) return null
  const text = offer[action]
  return typeof text === 'string' && text.trim() ? text : null
}

/** 창 제목 - `Install Codex` · `Update Codex` · `Switch to Grok Build` */
export function setupTitle(action, name) {
  const who = String(name || '').trim() || 'this agent'
  return `${{ update: 'Update', switch: 'Switch to' }[action] || 'Install'} ${who}`
}

const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)

/**
 * 끝난 뒤의 짧은 한 줄 - {tone: ok | err | mut, text}. 실패(err)는 0 이 아닌 종료 코드다(셸이 문장 하나만 돌고 그 결과로 끝난다). 코드 숫자는 줄에 안 넣는다.
 * 성공(ok)은 결과를 확인했을 때뿐이다 — 갱신은 실행 전후의 `--version` 이 바뀌었을 때, 설치는 다시 읽어 그 CLI 를 찾았을 때(`after` 또는
 * `installed`). 0 으로 끝났어도 판이 그대로면 이미 최신이었는지 · 사람이 건너뛰었는지(Kimi 의 skip) · 손으로 갱신하라는 안내만 냈는지 가를 근거가 없어
 * 중립(mut)으로 "그대로다" 만 말한다(PR #284 리뷰). 갈아타기의 `before` · `after` 는 옮겨 갈 CLI 의 판이다. 종료 코드를 모르면(null - 세션을 잃었다) 판만으로 정한다. 더 알아볼 것은 카드의 접힌 터미널 출력에 있다.
 */
export function setupOutcome({ action = 'install', exitCode = null, before = null, after = null, installed = null, name = '' } = {}) {
  const named = String(name || '').trim()
  const who = named || 'The agent'
  const whom = named || 'the agent'
  const code = num(exitCode)
  const unsure = { tone: 'mut', text: `Couldn't confirm the ${action}` }
  const absent = { tone: 'mut', text: `Nabla can't find ${whom} yet` }
  if (code) return { tone: 'err', text: `Couldn't ${action === 'switch' ? 'switch to' : action} ${whom}` }
  if (action === 'switch') {
    if (!after) return installed === false ? absent : unsure
    return after === before ? { tone: 'mut', text: `${who} is still ${after}` } : { tone: 'ok', text: `${who} ${after} is ready` }
  }
  if (action === 'update') {
    if (before && after && before !== after) return { tone: 'ok', text: `Updated ${who}: ${before} → ${after}` }
    return after ? { tone: 'mut', text: before ? `${who} is still ${after}` : `${who} is ${after}` } : unsure
  }
  if (after) return { tone: 'ok', text: `${who} ${after} is installed` }
  if (installed === true) return { tone: 'ok', text: `${who} is installed` }
  return installed === false ? absent : unsure
}
