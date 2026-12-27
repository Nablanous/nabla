// 프로젝트의 사진을 든 저장소(D813) - `GET /api/projects/pictures` 의 `{image, chosen}` 이다. 사람이 올린 그림(`chosen`)이나 그 폴더가 가진 아이콘이고, 목록에 없는 프로젝트는
// 이름의 첫 글자로 그린다(components/ProjectFace.jsx). 등록부를 읽는 자리(liveData.js)가 줄을 넘기면 목록이 바뀌었거나 오래됐을 때만 다시 읽는다.
import { useSyncExternalStore } from 'react'
import { api } from '../api.js'

const AGAIN_MS = 10 * 60_000

let pictures = new Map()
let listed = ''
let readAt = 0
let turn = 0
const listeners = new Set()
const show = (next) => {
  pictures = next
  for (const fn of listeners) fn()
}

export function showProjectPicture(id, picture) {
  turn += 1                                  // 그 전에 떠난 읽기는 이 그림을 모른다
  show(new Map(picture ? [...pictures, [id, picture]] : [...pictures].filter(([key]) => key !== id)))
}

export function followProjectPictures(projects) {
  const ids = (projects || []).map((project) => project.project_id).join(' ')
  if (!ids || (ids === listed && Date.now() - readAt < AGAIN_MS)) return
  listed = ids
  readAt = Date.now()
  const mine = ++turn
  api.projectPictures().then((byId) => { if (mine === turn) show(new Map(Object.entries(byId || {}))) }, () => {})      // 못 읽으면 글자로 선다
}

const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }

export function useProjectPicture(id) {
  const snapshot = () => pictures.get(id) || null
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}
