import { request } from '@playwright/test'
import { unlinkSync } from 'node:fs'
import { AUTH_STATE } from './auth.js'

export default async function globalTeardown() {
  // 시험 세션도 서버에서 거둔다. storageState 에는 HttpOnly 세션 자격이 있으므로 끝에 지운다.
  try {
    const client = await request.newContext({ storageState: AUTH_STATE })
    try { await client.post((process.env.NABLA_BASE_URL || 'http://localhost:5173') + '/api/auth/logout') }
    finally { await client.dispose() }
  } finally {
    try { unlinkSync(AUTH_STATE) } catch { /* setup 전에 실패했을 수 있다 */ }
  }
}
