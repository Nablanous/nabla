// Node fetch 와 Playwright 가 같은 자격을 읽는다. 값은 로그나 추적 파일에 남기지 않는다.
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const identity = createHash('sha256').update(REPO + (process.env.NABLA_BASE_URL || '')).digest('hex').slice(0, 12)
export const AUTH_STATE = join(tmpdir(), `nabla-playwright-auth-${identity}.json`)

export function readToken() {
  let token = process.env.NABLA_API_TOKEN
  if (!token) {
    const candidates = [process.env.NABLA_ROOT && join(process.env.NABLA_ROOT, 'config', 'api-token'), join(REPO, 'config', 'api-token')].filter(Boolean)
    for (const file of candidates) {
      try { token = readFileSync(file, 'utf8').trim(); break } catch { /* 다음 후보 */ }
    }
  }
  if (!token) throw new Error('No Nabla API token — start the server once or set NABLA_API_TOKEN')
  if (token.length < 24) throw new Error('Nabla API token must contain at least 24 characters')
  return token
}

export const authHeaders = () => ({ Authorization: 'Bearer ' + readToken() })

export async function withApprovalAdmin(callback) {
  // 별도 브라우저 세션에서 정책을 준비·복구하고 종료한다. PIN 확인은 없다.
  const { request } = await import('@playwright/test')
  const admin = await request.newContext({ baseURL: process.env.NABLA_BASE_URL || 'http://localhost:5173' })
  try {
    const login = await admin.post('/api/auth/login', { data: { token: readToken() } })
    if (!login.ok()) throw new Error(`Could not authenticate the approval fixture — HTTP ${login.status()}`)
    return await callback(admin)
  } finally {
    try { await admin.post('/api/auth/logout') } catch { /* 서버가 내려가도 세션 객체는 닫는다 */ }
    await admin.dispose()
  }
}

export function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers)
  if (new URL(url).pathname.startsWith('/api/')) headers.set('Authorization', authHeaders().Authorization)
  return fetch(url, { ...options, headers })
}
