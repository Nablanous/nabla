// Workspace 탭의 자리(place) - `Personal` 과 서버가 내준 조직들(organizations.design.md 「Workspace 탭(③)」 · workspace.prd.md §13).
// 이 전환은 보기 거름이지 데이터 범위가 아니다 - 문은 서버에 있다. 이 훅은 고른 값을 저장하지 않는다 - 조직을 아는 화면 모델(`team` 슬롯)이 이 브라우저에 기억한 값을 첫 값(`initial`)으로 준다.
// 답의 꼴이 곧 자격이다 - owner 의 조직 줄만 배정(`projects`)을 쥐고 계정 세션의 줄은 `workspace_member` 를 쥔다.
// 계정 세션은 등록부를 못 읽어(403) 지금 자리의 공유 행을 따로 읽는다. owner 는 배정이 답에 있어 그 라우트를 부르지 않는다.
// 403(Free) · 404(계정 로그인 설정 없음)는 자리가 없는 것이다 - `api.plan` 은 owner 만 읽으므로 등급을 먼저 묻지 않고 이 답을 따른다. 그 403 이 내는 `PRO_REQUIRED` 는 이미 잠긴 Free 의 창에만 닿는다.
// 계정 세션은 탭이 보이는 동안 `REREAD_MS` 마다 다시 읽는다 - 그 사람의 조직 · 배정은 주인이 다른 화면에서 바꾸므로, 한 번만 읽으면 Workspace 를 연 채로 기다리는
// 동료에게 새로 공유된 프로젝트가 새로 고치기 전까지 서지 않았다(mp-e2e-collab 2026-11-06). 주인의 답(`personal` 칸이 있다)과 403 · 404 는 다시 읽지 않는다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { readOrganizations } from '../../lib/organizations.js'

const REREAD_MS = 15_000           // 공유 세션 목록(useSharedSessions 의 LIST_MS)과 같은 주기
const NOWHERE = { id: '', name: '', workspace: '', holds: () => true }
const NO_PLACES = { places: [], shared: false, organizations: [], owner: false }
const UNREAD = { rows: null, error: '' }

const isOrganization = (row) => !!row && typeof row === 'object' && typeof row.id === 'string' && typeof row.name === 'string'
const organizationPlace = (row, holds) => ({ id: row.id, name: row.name, workspace: row.workspace?.name || row.name, holds })

function placesOf(doc) {
  const rows = (Array.isArray(doc?.organizations) ? doc.organizations : []).filter(isOrganization)
  // 주인의 답(`personal` 칸이 있다)인가와 읽은 조직 줄 그대로 - 조직을 아는 화면 모델(`team` 슬롯)이 같은 읽기에서 멤버 · 배정을 푼다(두 번 읽지 않는다)
  const owner = !!doc && typeof doc === 'object' && Object.hasOwn(doc, 'personal')
  const raw = { organizations: rows, owner }
  const owned = rows.filter((row) => Array.isArray(row.projects))
  if (owned.length) {
    const assigned = new Set(owned.flatMap((row) => row.projects))
    return {
      places: [{ id: 'personal', name: 'Personal', workspace: '', holds: (id) => !assigned.has(id) },
        ...owned.map((row) => organizationPlace(row, (id) => row.projects.includes(id)))],
      shared: false, ...raw,
    }
  }
  const joined = rows.filter((row) => row.workspace_member === true)
  return joined.length ? { places: joined.map((row) => organizationPlace(row, () => false)), shared: true, ...raw } : { ...NO_PLACES, ...raw }
}

const sharedRows = (doc) => (Array.isArray(doc?.projects) ? doc.projects : [])
  .filter((row) => !!row && typeof row.project_id === 'string' && typeof row.name === 'string')

/** `active` 가 참이 될 때 조직을 읽고, 계정 세션이면 보이는 동안 다시 읽는다. `place` 는 늘 있고, `shared` 는 공유 행을 읽는 세션일 때만 `{ rows, error, retry }` 다
 *  (`rows` null 은 아직 못 읽은 것). `settled` 는 첫 답이 왔는가다. */
export function useWorkspacePlaces(active, onGone, initial = '') {
  const [read, setRead] = useState({ ...NO_PLACES, settled: false, status: 0, error: '' })
  const [chosen, setChosen] = useState(initial)
  const [reloads, setReloads] = useState(0)
  const [loaded, setLoaded] = useState({ id: '', ...UNREAD })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!active) return undefined
    let stale = false
    let inflight = false
    let follow = false              // 마지막 답이 계정 세션의 것이었다
    let timer = 0
    const load = () => {
      clearTimeout(timer)
      if (stale || inflight) return
      inflight = true
      readOrganizations().then(
        ({ status, doc }) => {
          if (stale) return
          if (status !== 200) { follow = false; setRead({ ...NO_PLACES, settled: true, status, error: '' }); return }
          // 주인의 답은 테넌시를 못 읽어도 `personal` 칸을 싣는다(값이 null 일 뿐) - 값이 아니라 칸의 있음으로 가른다(Codex 1회차 P2)
          follow = !(doc && typeof doc === 'object' && Object.hasOwn(doc, 'personal'))
          setRead({ ...placesOf(doc), settled: true, status: 200, error: '' })
        },
        (e) => {
          if (stale) return
          // 그 밖의 실패(500 · 네트워크)는 답을 모르는 것이다 - 마지막으로 안 자리와 상태는 그대로 두고 까닭만 남긴다(화면이 한 줄과 Retry 를 세운다)
          setRead((current) => ({ ...current, settled: true, error: (e && e.message) || String(e) }))
        },
      ).finally(() => {
        inflight = false
        if (!stale && follow) timer = setTimeout(again, REREAD_MS)
      })
    }
    const again = () => { if (follow && document.visibilityState === 'visible') load() }
    load()
    document.addEventListener('visibilitychange', again)
    return () => { stale = true; clearTimeout(timer); document.removeEventListener('visibilitychange', again) }
  }, [active, reloads])

  const place = read.places.find((p) => p.id === chosen) || read.places[0] || NOWHERE

  const lastShown = useRef(place)
  useEffect(() => {
    const previous = lastShown.current
    lastShown.current = place
    const organizationGone = previous.workspace && !read.places.some((p) => p.id === previous.id)
    if (!organizationGone) return
    setChosen('')
    onGone(previous.name)
  }, [place])

  const dropPlace = (id) => setRead((current) => {
    const places = current.places.filter((p) => p.id !== id)
    return { ...current, places, shared: places.length > 0 }
  })

  // 쓰기의 답(그 조직의 새 줄)을 다시 읽기 전에 그대로 세운다 - 방금 만든 조직 · 방금 옮긴 프로젝트로 곧바로 갈 수 있다. 프로젝트는 한 조직에만 든다
  const put = (row) => setRead((current) => {
    const taken = new Set(row.projects)
    const others = current.organizations.map((o) => (o.id === row.id ? row : { ...o, projects: (o.projects || []).filter((id) => !taken.has(id)) }))
    return { ...current, ...placesOf({ personal: null, organizations: others.includes(row) ? others : [...others, row] }) }
  })

  const sharedId = read.shared ? place.id : ''
  useEffect(() => {
    if (!sharedId) return undefined
    let stale = false
    api.organizationProjects(sharedId).then(
      (doc) => { if (!stale) setLoaded({ id: sharedId, rows: sharedRows(doc), error: '' }) },
      (e) => {
        if (stale) return
        if (e?.status === 404) dropPlace(sharedId)
        else setLoaded((last) => ({ id: sharedId, rows: last.id === sharedId ? last.rows : null, error: (e && e.message) || String(e) }))
      },
    )
    return () => { stale = true }
  }, [read, sharedId, attempt])

  const shared = !sharedId ? null : { ...(loaded.id === sharedId ? loaded : UNREAD), retry: () => setAttempt((n) => n + 1) }
  // `organizations` · `owner` · `status`(마지막 답의 HTTP 상태 - 200 · 403 · 404, 아직이면 0) · `error`(마지막 읽기가 답 없이 실패했으면 그 까닭, 아니면 '')와
  // `reload` · `put` 은 조직을 아는 화면 모델의 재료다(코어는 쓰지 않는다)
  return { places: read.places, place, settled: read.settled, shared, choose: setChosen,
    organizations: read.organizations, owner: read.owner, status: read.status, error: read.error, reload: () => setReloads((n) => n + 1), put }
}
