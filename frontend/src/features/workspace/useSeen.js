// 방마다 마지막으로 본 때(D766) - 안 본 일이 있는 방은 목록에서 이름이 굵고, 그 방에 들어가면 못 본 메시지 앞에 `New` 줄이 선다. 이 브라우저에 사람마다 남긴다(보는 사람의 편의 값이다).
// 본 때는 방에 들어갈 때와 나갈 때 적는다 - 나가기는 다른 방 · 다른 탭 · 가려진 창 · 닫은 창이다. 여러 창이 같은 기억을 쓰므로 적기 전에 저장된 것을 다시 읽는다. 본인의 다른 컴퓨터의
// 방(D885 - `hostKey`)은 저장된 것만 믿는다: 로그아웃해 지워진 것을 이 창이 되살리지 않는다.
import { useEffect, useRef, useState } from 'react'
import { readStored, writeStored } from '../../lib/storage.js'
import { pageHidden } from '../../lib/visiblePoll.js'
import { isUnseen, seenAt, seenDoc } from './roomModel.js'

const keyOf = (person) => `nabla.workspace.seen.${person || 'owner'}`
const elsewhere = (roomId) => roomId.includes('.own:')

/** `{news, isNew}` - `news` 는 지금 방(`roomId`)을 못 본 동안 `{since, until}`, `isNew(id, lastActivityAt)` 은 그 방에 안 본 일이 있는가다. `watching` 은 그 방이 사람 앞에 있는가다 */
export function useSeen(person, roomId, watching) {
  const key = keyOf(person)
  const [doc, setDoc] = useState(() => seenDoc(readStored(key, '')))
  const [entered, setEntered] = useState(null)          // {id, since, until}
  const latest = useRef(doc)
  useEffect(() => {
    if (!roomId || !watching) return undefined
    const mark = (leaving = false) => {
      const now = new Date().toISOString()
      const stored = seenDoc(readStored(key, ''), latest.current._since)
      const mine = Object.fromEntries(Object.entries(latest.current).filter(([id]) => !elsewhere(id)))
      const next = { ...mine, ...stored, ...(leaving && elsewhere(roomId) && !stored[roomId] ? {} : { [roomId]: now }) }
      latest.current = next
      writeStored(key, JSON.stringify(next))
      setDoc(next)
      return now
    }
    const enter = () => { const since = seenAt(latest.current, roomId); setEntered({ id: roomId, since, until: mark() }) }
    const onVisibility = () => { if (pageHidden()) mark(true); else enter() }
    enter()
    document.addEventListener('visibilitychange', onVisibility)
    return () => { document.removeEventListener('visibilitychange', onVisibility); mark(true) }
  }, [key, roomId, watching])
  return {
    news: entered && entered.id === roomId ? entered : null,
    isNew: (id, lastActivityAt) => !(watching && id === roomId) && isUnseen(lastActivityAt, seenAt(doc, id)),
  }
}
