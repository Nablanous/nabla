// 붙은 봇의 제 그림을 든 저장소(D873) - 서비스와 이름만 아는 자리(Inbox 의 보낸 이 · 프로젝트를 맡은 비서 · 에이전트에게 온 말)가 그 봇의 그림을 찾는다.
// 그런 얼굴이 서면 읽고, 창이 포커스를 되찾으면 다시 읽는다. Agent Hub 는 제가 읽은 목록을 여기에도 놓아서(`publishBotPictures`) 거기서 바꾼 그림이 곧바로 다른 화면에도 선다.
import { useEffect, useSyncExternalStore } from 'react'
import { api } from '../api.js'
import { pictureUrl } from './botPicture.js'

const FRESH_MS = 30_000
const keyOf = (service, name) => (service && name ? `${service}\n${name}` : '')
const listeners = new Set()
let pictures = new Map()
let connections = new Map()
let readAt = 0

/** `callers` - 붙은 앱의 목록(`GET /api/connect/pc-home/callers`). 앱의 이름이 봇과 같으면 봇의 그림이다 */
export function publishBotPictures(callers) {
  readAt = Date.now()
  pictures = new Map()
  connections = new Map()
  for (const app of callers || []) {
    if (app.id) {
      const { service, name, picture } = app
      connections.set(app.id, { service, name, picture, bots: app.bots?.map(({ name, picture }) => ({ name, picture })) })
    }
    for (const { name, picture } of [...(app.bots || []), app]) {
      const key = keyOf(app.service, name)
      if (key && !pictures.has(key)) pictures.set(key, pictureUrl(picture))
    }
  }
  for (const fn of listeners) fn()
}

function read() {
  if (Date.now() - readAt < FRESH_MS) return
  readAt = Date.now()
  api.connect.pcHomeCallers().then((out) => publishBotPictures(out?.callers), () => {})      // 못 읽으면 앱의 얼굴이 선다
}

function subscribe(fn) {
  if (!listeners.size) window.addEventListener('focus', read)
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
    if (!listeners.size) window.removeEventListener('focus', read)
  }
}

/** 그 봇의 그림(data: URL), 없거나 모르면 '' */
export function useBotPicture(service, name) {
  const key = keyOf(service, name)
  const snapshot = () => pictures.get(key) || ''
  useEffect(() => { if (key) read() }, [key])
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}

/** 한 앱의 봇끼리 그림을 빌리지 않는다. 이름은 메시지의 본문이 아니라 연결이 붙인 이름이다. */
export function useBotCaller(id, name) {
  const snapshot = () => connections.get(id) || null
  useEffect(() => { if (id) read() }, [id])
  const app = useSyncExternalStore(subscribe, snapshot, snapshot)
  if (!app) return null
  const bot = app.bots?.find((one) => one.name === name)
  return { name, service: app.service, picture: bot ? bot.picture : app.name === name ? app.picture : null }
}
