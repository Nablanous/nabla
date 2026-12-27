// Hermes 연결 상태의 마지막 답(D758) - Agent Hub 홈 · Providers · 연결 카드가 같은 자리에 두고 읽는다.
import { keepAnswer, lastAnswer } from '../../../lib/lastAnswers.js'

export const HERMES_ANSWER = 'hermes-status'

/** `cachedOnly` 로 물은 답에는 Chat 의 준비(`chat_ready`)가 없다 - 앞서 받은 값을 지킨다. */
export const withChatReady = (prev, next) => (next?.chat_ready === undefined && prev?.chat_ready !== undefined
  ? { ...next, chat_ready: prev.chat_ready } : next)

/** 답을 둔다. `asked` 는 요청을 보내기 전에 끊은 차례(`askAnswer`)다. `null` 은 그 자리를 비운다. */
export const keepHermesAnswer = (next, asked) => keepAnswer(HERMES_ANSWER, next && withChatReady(lastAnswer(HERMES_ANSWER), next), asked)
