import { featureOn } from './features.js'

let asked = null
const listeners = new Set()

function show(next) {
  asked = next
  for (const listener of listeners) listener()
}

export const connectAppsWindow = {
  current: () => asked,
  subscribe(listener) {
    listeners.add(listener)
    return () => { listeners.delete(listener) }
  },
  close: () => show(null),
}

/**
 * Connect Apps 창을 연다. 열었으면 true 다.
 * `agentId` - 앱을 이을 에이전트(빼면 앱마다 고른다) · `appId` - 처음부터 열어 둘 앱
 */
export function openConnectApps({ agentId = null, appId = null } = {}) {
  if (!featureOn('mcp')) return false
  show({ agentId, appId })
  return true
}
