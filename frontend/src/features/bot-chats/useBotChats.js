// 봇 대화 목록의 읽기(D654) - Inbox 의 Bot chats 구역이 쓴다. Nabla 의 Chat 화면이 있던 때 봇 대화는 그 대화 기록 판의 한 줄이었고, 그 판이 걷힌 뒤로는 이 읽기가 그 자리다.
// 대화 요약(`GET /api/chat/sessions`)은 보이는 Inbox 가 설 때 · 세션 상태(WP22, 공용 3초 주기)에서 기다리거나 도는 대화가 바뀔 때 · 보이는 동안 30초마다 읽는다
// (봇은 언제든 새 대화를 연다). 줄과 순서는 순수 모듈 botChats.js 가 짓는다. 요약 라우트가 이 사람에게 닫혀 있거나 없는 판(403 · 404)은 빈 목록이다.
import { useEffect, useMemo, useState } from 'react'
import { api } from '../../api.js'
import { refreshSessionState, useLiveSessionState } from '../../lib/liveData.js'
import { chatSessionKey } from '../session-state/index.js'
import { botChatRows, busySignature } from './botChats.js'

const REREAD_MS = 30_000
const BOT_CHATS_CHANGED_EVENT = 'nabla:bot-chats-changed'

export function announceBotChatsChanged() {
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(BOT_CHATS_CHANGED_EVENT))
}

/** 사람이 그 봇 대화를 봤다 - 세션 상태의 읽음 표지(`POST /api/session-state/seen`, WP22)를 남기고 상태를 곧바로 다시 읽어 줄의 굵은 글을 걷는다.
 *  봇 대화 창(BotChatDialog)이 열릴 때와 닫힐 때 부른다(열어 둔 사이 끝난 차례도 사람이 봤다). 실패는 조용히 둔다 - 표지는 다음에 열 때 다시 남긴다 */
export function markBotChatSeen(sid) {
  const key = chatSessionKey(sid)
  if (!key) return Promise.resolve()
  return api.markSessionSeen(key).then(() => refreshSessionState(true)).catch(() => {})
}

/** `{ rows, loaded, error, reload }` - `active` 가 거짓이면 읽지 않는다. `error` 는 마지막 읽기의 실패(서버 오류 · 연결)이고 그동안 앞의 줄을 그대로 든다 */
export function useBotChats(active = true) {
  const snapshot = useLiveSessionState(active)
  const [list, setList] = useState({ rows: null, error: null })
  const [tick, setTick] = useState(0)
  const busy = busySignature(snapshot.sessions)
  useEffect(() => {
    if (!active) return undefined
    let stale = false
    api.chatSessions().then(
      (rows) => { if (!stale) setList({ rows: Array.isArray(rows) ? rows : [], error: null }) },
      (e) => { if (!stale) setList((cur) => (e?.status === 403 || e?.status === 404 ? { rows: [], error: null } : { rows: cur.rows, error: e })) },
    )
    return () => { stale = true }
  }, [active, busy, tick])
  useEffect(() => {
    if (!active) return undefined
    const timer = setInterval(() => { if (document.visibilityState === 'visible') setTick((n) => n + 1) }, REREAD_MS)
    const onChanged = () => setTick((n) => n + 1)
    window.addEventListener(BOT_CHATS_CHANGED_EVENT, onChanged)
    return () => { clearInterval(timer); window.removeEventListener(BOT_CHATS_CHANGED_EVENT, onChanged) }
  }, [active])
  const rows = useMemo(() => botChatRows(list.rows || [], snapshot.sessions), [list.rows, snapshot.sessions])
  return { rows, loaded: list.rows !== null, error: list.error, reload: () => setTick((n) => n + 1) }
}
