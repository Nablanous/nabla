// 방이 엔진 밖에서 읽는 것(D766) - 옛 Nabla 대화와 봇 대화(`GET /api/chat/sessions`), 그리고 이 프로젝트의 worktree. 방의 첫 그림은 이것을 기다리지 않는다: 읽히는 대로 흐름에
// 더한다. 대화 요약은 이 PC 전체의 것 하나라 방을 오가는 동안(`CHATS_MS`) 나눠 쓴다. worktree 는 git 을 띄우는 읽기라, 바깥 worktree 에 속할 수 있는 대화가 있거나
// (`needsTrees`) Worktrees 칸을 열었을 때(`trees`)만 읽는다. 실패하면 마지막 값을 두고 문장을 단다. worktree 라우트가 없는 판(404)은 빈 목록이다.
import { useCallback, useEffect, useState } from 'react'
import { api } from '../../api.js'
import { checkoutFor, projectCheckouts } from '../../lib/projects.js'

const CHATS_MS = 30_000
const NONE = Object.freeze({ rows: null, error: '' })
let chatRead = { at: 0, rows: null, promise: null }

/** 다른 사람이 들어왔다 - 앞사람의 대화 요약을 버린다 */
export const forgetChats = () => { chatRead = { at: 0, rows: null, promise: null } }

function readChats(force) {
  if (!force && chatRead.rows && Date.now() - chatRead.at < CHATS_MS) return Promise.resolve(chatRead.rows)
  if (chatRead.promise) return chatRead.promise
  const mine = { ...chatRead }
  mine.promise = api.chatSessions().then((doc) => {
    const rows = Array.isArray(doc) ? doc : []
    if (chatRead === mine) chatRead = { at: Date.now(), rows, promise: null }
    return rows
  }).catch((e) => { if (chatRead === mine) chatRead = { ...mine, promise: null }; throw e })
  chatRead = mine
  return mine.promise
}

/** 등록된 클론 어디에도 들지 않는 대화가 있는가 - 바깥 worktree 의 것일 수 있어 worktree 목록을 봐야 한다 */
const needsTrees = (project, chats) => {
  const clones = projectCheckouts(project, [])
  return chats.some((c) => c && typeof c.workspace === 'string' && c.workspace && !checkoutFor(clones, c.workspace))
}

/** `{chats: {rows, error}, trees: {rows, error}, retry}` - rows 가 null 이면 아직 읽지 않았다 */
export function useProjectSources(project, active, trees = false) {
  const projectId = project.project_id
  const [chats, setChats] = useState(() => (chatRead.rows ? { rows: chatRead.rows, error: '' } : NONE))
  const [found, setFound] = useState(NONE)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!active) return undefined
    let stale = false
    readChats(attempt > 0).then((rows) => { if (!stale) setChats({ rows, error: '' }) })
      .catch((e) => { if (!stale) setChats((c) => ({ rows: c.rows, error: (e && e.message) || String(e) })) })
    return () => { stale = true }
  }, [active, attempt])
  const wanted = active && (trees || (chats.rows !== null && needsTrees(project, chats.rows)))
  useEffect(() => {
    if (!wanted) return undefined
    let stale = false
    api.projectWorktrees(projectId).then((rows) => { if (!stale) setFound({ rows, error: '' }) })
      .catch((e) => { if (!stale) setFound((t) => (e?.status === 404 ? { rows: [], error: '' } : { rows: t.rows, error: (e && e.message) || String(e) })) })
    return () => { stale = true }
  }, [wanted, projectId, attempt])
  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return { chats, trees: found, retry }
}
