// Workspace multiplayer permission-loss & access-version contract for client hooks.
// Backend attaches `X-Nabla-Access-Version` on scoped responses and `X-Nabla-Access-Lost: 1`
// (plus `access_lost: true` in OrgRefusal JSON bodies) when a caller loses org/workspace/project
// access or has their role reduced. Hooks use these helpers to drop revoked cached data
// immediately instead of treating revocation as a transient refresh error.

export const ACCESS_LOST_EVENT = 'nabla:access-lost'
export const ACCESS_VERSION_EVENT = 'nabla:access-version'
export const ACCESS_VERSION_HEADER = 'x-nabla-access-version'
export const ACCESS_LOST_HEADER = 'x-nabla-access-lost'
export const ACCESS_LOST_CODE_HEADER = 'x-nabla-access-lost-code'

let lastAccessVersion = ''

export const currentAccessVersion = () => lastAccessVersion

export function resetAccessVersion() {
  lastAccessVersion = ''
}

/** Track the server's `X-Nabla-Access-Version` value; emits `ACCESS_VERSION_EVENT` on change. */
export function trackAccessVersion(version) {
  if (typeof version !== 'string' || !version) return lastAccessVersion
  const previous = lastAccessVersion
  lastAccessVersion = version
  if (previous && previous !== version && typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent(ACCESS_VERSION_EVENT, { detail: { previous, current: version } }))
  }
  return lastAccessVersion
}

/** Notify listeners that cached content for a workspace/project/org must be dropped. */
export function notifyAccessLost(detail = {}) {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent(ACCESS_LOST_EVENT, { detail }))
  }
}

/** True when an error explicitly signals lost authorization/membership or revoked session. */
export function isAccessLostError(err) {
  if (!err || typeof err !== 'object') return false
  if (err.accessLost === true || err.body?.access_lost === true) return true
  if (err.status === 401) return true
  if (err.code === 'access_lost' || err.code === 'viewer_only' || err.code === 'role_reduced') return true
  if (typeof err.body?.refused === 'string' && err.body.refused !== '') return true
  return false
}

/** True on scoped workspace/org/project endpoints when access is lost (including 403/404). */
export function isScopedAccessLost(err) {
  if (isAccessLostError(err)) return true
  return err?.status === 403 || err?.status === 404
}
