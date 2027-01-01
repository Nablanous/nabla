// 방마다 마지막으로 본 때(D766) - 안 본 일이 있는 방은 목록에서 이름이 굵고, 그 방에 들어가면 못 본 메시지 앞에 `New` 줄이 선다. 이 브라우저에 사람마다 남긴다(보는 사람의 편의 값이다).
// 본 때는 방에 들어갈 때와 나갈 때 적는다 - 나가기는 다른 방 · 다른 탭 · 가려진 창 · 닫은 창이다. 여러 창이 같은 기억을 쓰므로 적기 전에 저장된 것을 다시 읽는다. 본인의 다른 컴퓨터의
// 방(D885 - `hostKey`)은 저장된 것만 믿는다: 로그아웃해 지워진 것을 이 창이 되살리지 않는다.
// Workspace 의 방과 Chat 의 채널(D910)은 같은 곳이라 이 기억도 하나다 - 한쪽에서 보면 다른 쪽의 목록에서도 곧바로 본 것이다.
import { useEffect, useRef, useState } from 'react'
import { readStored, writeStored } from '../../lib/storage.js'
import { pageHidden } from '../../lib/visiblePoll.js'
import { isUnseen, seenAt, seenDoc } from './roomModel.js'

const keyOf = (person) => `nabla.workspace.seen.${person || 'owner'}`
const elsewhere = (roomId) => roomId.includes('.own:')
const screens = new Set()          // 이 기억을 읽는 이 창의 화면들
const inFront = new Set()          // 지금 사람 앞에 있는 방들
const place = (key, roomId) => `${key} ${roomId}`

/** `{news, isNew}` - `news` 는 지금 방(`roomId`)을 못 본 동안 `{since, until}`, `isNew(id, lastActivityAt)` 은 그 방에 안 본 일이 있는가다. `watching` 은 그 방이 사람 앞에 있는가다.
 *  목록만 그리는 화면은 방을 비운다 */
export function useSeen(person, roomId, watching) {
  const key = keyOf(person)
  const [doc, setDoc] = useState(() => seenDoc(readStored(key, '')))
  const [entered, setEntered] = useState(null)          // {id, since, until}
  const latest = useRef(doc)
  const read = useRef(key)                             // `doc` 이 누구의 것인가
  const came = useRef(null)                            // 지금 방에 들어올 때의 본 때 `{at, since}` - 같은 순간에 걷혔다 다시 선 화면은 방을 나간 것이 아니다
  useEffect(() => {
    const hear = (at, next) => { if (at === key) { latest.current = next; setDoc(next) } }
    if (read.current !== key) { read.current = key; hear(key, seenDoc(readStored(key, ''))) }
    screens.add(hear)
    return () => { screens.delete(hear) }
  }, [key])
  useEffect(() => {
    if (!roomId || !watching) return undefined
    const mark = (leaving = false) => {
      if (leaving) inFront.delete(place(key, roomId)); else inFront.add(place(key, roomId))
      const now = new Date().toISOString()
      const stored = seenDoc(readStored(key, ''), latest.current._since)
      const mine = Object.fromEntries(Object.entries(latest.current).filter(([id]) => !elsewhere(id)))
      const next = { ...mine, ...stored, ...(leaving && elsewhere(roomId) && !stored[roomId] ? {} : { [roomId]: now }) }
      writeStored(key, JSON.stringify(next))
      for (const hear of screens) hear(key, next)
      return now
    }
    const enter = () => {
      const here = place(key, roomId)
      if (came.current?.at !== here) came.current = { at: here, since: seenAt(latest.current, roomId) }
      setEntered({ id: roomId, since: came.current.since, until: mark() })
    }
    const onVisibility = () => { if (pageHidden()) { mark(true); came.current = null } else enter() }
    enter()
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      mark(true)
      const left = came.current
      queueMicrotask(() => { if (came.current === left) came.current = null })
    }
  }, [key, roomId, watching])
  return {
    news: entered && entered.id === roomId ? entered : null,
    isNew: (id, lastActivityAt) => !(watching && id === roomId) && !inFront.has(place(key, id)) && isUnseen(lastActivityAt, seenAt(doc, id)),
  }
}
