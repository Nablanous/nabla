// 작은 창(D841)의 판단 - 진입점(main.jsx)과 그 화면(QuickApp.jsx)이 쓰고 node 시험이 잰다. 창을 띄우고 숨기는 일은 데스크톱 셸이 한다(`desktop/src/quick-window.js`).

/** 이 문서가 작은 창인가 - 셸이 `/?window=quick` 로 연다 */
export const isQuickWindow = (search) => new URLSearchParams(search).get('window') === 'quick'

/** 작은 창의 브리지(`desktop/src/quick-preload.js`) - 같은 주소를 브라우저로 열면 없다 */
export const quickShell = () => (typeof window !== 'undefined' && window.nabla && window.nabla.quick) || null

/** 이만큼 비웠다가 부르면 새 대화로 시작한다 */
export const FRESH_AFTER_MS = 10 * 60_000

/** 창이 다시 떴을 때 할 일 - 오래 비웠고 볼 새 답도 쓰다 만 글도 없으면 `new`(새 대화), 아니면 `focus`(보던 대화의 작성창).
 *  `chat` 은 지금 보이는 대화(`{running}`)이고 아직 보내지 않은 대화면 null, `leftRunning` 은 숨길 때 그 대화의 일이 돌고 있었는가,
 *  `unsent` 는 작성창에 보내지 않은 글이나 파일이 있는가다 */
export const onReturn = ({ awayMs, chat, leftRunning, unsent }) => (
  awayMs >= FRESH_AFTER_MS && chat && !chat.running && !leftRunning && !unsent ? 'new' : 'focus'
)

/** 고르지 못했거나 걸지 못한 키의 글 - 다른 앱이 쥐고 있을 때만 있다 */
export function heldKey(state) {
  const key = state?.refused || (state?.taken ? state.shortcut : null)
  return key ? state.choices.find((choice) => choice.value === key)?.label || key : ''
}
