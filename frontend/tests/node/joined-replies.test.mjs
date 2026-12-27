// 내가 들어간 남의 팀(D780)의 답 - 그 PC 의 말이지 이 앱의 로그인 이야기가 아니다. 같은 403 이라도 이 PC 의 서버가 한 말만 입구를 연다.
import assert from 'node:assert/strict'
import { test } from 'node:test'

const heard = []
globalThis.window ??= { location: { origin: 'http://127.0.0.1', search: '' }, addEventListener() {}, dispatchEvent() {} }
globalThis.window.dispatchEvent = (event) => { heard.push(event.type); return true }
globalThis.location ??= globalThis.window.location
const { api, joinedApi } = await import('../../src/api.js')

const refuse = (t, body) => t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify(body), { status: 403 }))

test('a team I joined cannot lock my own app with a 403', async (t) => {
  heard.length = 0
  refuse(t, { detail: 'Open Nabla in your browser first', needs: 'session' })
  await assert.rejects(joinedApi('jn_acme').organizations(), { status: 403 })
  assert.deepEqual(heard, [])
})

test('the same answer from this computer still opens the sign-in', async (t) => {
  heard.length = 0
  refuse(t, { detail: 'Open Nabla in your browser first', needs: 'session' })
  await assert.rejects(api.organizations(), { status: 403 })
  assert.deepEqual(heard, ['nabla:auth-required'])
})
