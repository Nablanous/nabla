// The devices question of the first run (features/first-run/DevicesStep.jsx) with a played backend and a played Chat runtime:
// sign-in, letting this computer in, the code another computer enters, and the code entered here
import assert from 'node:assert/strict'
import path from 'node:path'
import { after, before, describe, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const src = (rel) => JSON.stringify(path.join(FRONTEND_DIR, 'src', rel))
const SENT = 'oauth_error:access_token=synthetic-4f9c21'      // what a relay may put in an error; no screen may show it

const RUNTIME = `
export function startNativeRuntime() {
  return { ready: () => Promise.resolve(), connectPair: async (request) => window.__CHAT__(request), connectUnpair: async () => ({ ok: true }) }
}
export const QRCodeSvg = ({ value }) => window.__T__.React.createElement('svg', { 'data-testid': 'pairing-qr', 'data-value': value })
`
const played = {
  name: 'played-runtime',
  setup(builder) {
    builder.onResolve({ filter: /^@nabla-engine\/web\/native$/ }, () => ({ path: 'native', namespace: 'played' }))
    builder.onLoad({ filter: /.*/, namespace: 'played' }, () => ({ contents: RUNTIME, loader: 'js' }))
  },
}

let code = ''
let browser = null

before(async () => {
  const entry = `
    import React from 'react'
    import { createRoot } from 'react-dom/client'
    import DevicesStep from ${src('features/first-run/DevicesStep.jsx')}
    import { useDeviceLink } from ${src('features/first-run/useDeviceLink.js')}
    function Host() {
      const link = useDeviceLink(true)
      const answered = React.useCallback((value) => { window.__ANSWERED__ = value }, [])
      return <DevicesStep link={link} onAnswered={answered} onComputer={(computer) => window.__COMPUTERS__.push(computer)} />
    }
    window.__T__ = { React, start: () => createRoot(document.getElementById('root')).render(<Host />) }
  `
  const built = await build({ stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' }, bundle: true, write: false, format: 'iife', platform: 'browser',
    jsx: 'automatic', nodePaths: [path.join(FRONTEND_DIR, 'node_modules')], plugins: [played] })
  code = built.outputFiles[0].text
  browser = await chromium.launch({ headless: true })
})
after(async () => { await browser?.close() })

const ACCOUNT = { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' }
const STUDIO = { status: 'connected', device_id: 'dev_studio', name: 'Studio Desktop', environment_id: 'env_studio', proxy_origin: 'http://127.0.0.1:49410',
  credential: 'cred_studio', transport: 'relay_e2ee' }

async function open({ signedIn = false, hostOn = false, redeem = [], chat = 'ok', statusFails = 0 } = {}) {
  const page = await browser.newPage()
  await page.setContent('<!doctype html><html><body><div id="root"></div></body></html>')
  await page.addScriptTag({ content: code })
  await page.evaluate(({ signedIn, hostOn, redeem, chat, statusFails, ACCOUNT, SENT }) => {
    const st = window.__STATE__ = { signedIn, hostOn, redeem, statusFails, polls: [], code: null, made: 0 }
    Object.assign(window, { __CALLS__: [], __OPENED__: [], __COMPUTERS__: [], __PAIRS__: [], __ANSWERED__: null })
    window.open = (url) => { window.__OPENED__.push(String(url)); return null }
    window.__CHAT__ = (request) => {
      window.__PAIRS__.push(request)
      return chat === 'ok' ? { ok: true, environmentId: request.environmentId } : { ok: false, error: SENT }
    }
    const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
    const status = () => ({ signed_in: st.signedIn, account: st.signedIn ? ACCOUNT : null, relay_url: 'https://connect.nablanous.com',
      this_device: { device_id: 'dev_here', name: 'Office PC', host_enabled: st.hostOn, engine_environment_id: 'env_here' } })
    window.fetch = async (url, options = {}) => {
      const method = (options.method || 'GET').toUpperCase()
      const { pathname } = new URL(String(url), 'http://127.0.0.1:5173')
      const body = options.body ? JSON.parse(options.body) : null
      window.__CALLS__.push(`${method} ${pathname}`)
      if (pathname === '/api/connect/status') return st.statusFails-- > 0 ? json({ detail: SENT }, 503) : json(status())
      if (pathname === '/api/connect/settings') { if (st.settingsFail) return json({ error: { code: 'relay_unreachable', message: SENT } }, 502); st.hostOn = body.host_enabled; return json(status()) }
      if (pathname === '/api/connect/auth/start') return json({ login_id: 'login_1', authorize_url: 'https://connect.nablanous.com/v1/auth/authorize?login_id=login_1', expires_in: 300 })
      if (pathname === '/api/connect/auth/poll') {
        const next = st.polls.shift() || { status: 'pending' }
        if (next.status === 'authenticated') st.signedIn = true
        return json(next, next.status === 'pending' ? 202 : 200)
      }
      if (pathname === '/api/connect/pairing-codes/redeem') {
        const next = st.redeem.shift()
        return next.error ? json({ error: { code: next.error, message: SENT }, detail: SENT }, 403) : json(next)
      }
      const expires_at = Math.floor(Date.now() / 1000) + 300
      if (pathname === '/api/connect/pairing-codes') {
        st.made += 1
        st.code = { status: 'waiting', reachable: true, device: null }
        return json({ id: `pair_${st.made}`, expires_at, ...st.code, code: `K7M4-QP2${st.made}`, link: `nabla-pair://relay/v1/dev_here/K7M4QP2${st.made}` })
      }
      if (pathname.startsWith('/api/connect/pairing-codes/')) return method === 'DELETE' ? json({ ok: true }) : json({ id: 'pair', expires_at, ...st.code })
      return json({ detail: `Unhandled ${method} ${pathname}` }, 404)
    }
    window.__T__.start()
  }, { signedIn, hostOn, redeem, chat, statusFails, ACCOUNT, SENT })
  return page
}
const calls = (page, line) => page.evaluate((l) => window.__CALLS__.filter((call) => call === l).length, line)
const focusInside = (page) => page.evaluate(() => document.querySelector('[data-testid="first-run-devices"]').contains(document.activeElement))
const text = (page) => page.getByTestId('first-run-devices').innerText()

describe('First run: devices', () => {
  test('No ends the question and can be changed', async () => {
    const page = await open()
    await page.getByText('Do you use another computer?').waitFor()
    assert.equal(await page.evaluate(() => window.__ANSWERED__), false)
    await page.getByTestId('first-run-devices-no').press('Enter')
    await page.getByText('Only this computer').waitFor()
    assert.equal(await page.evaluate(() => window.__ANSWERED__), true)
    assert.equal(await focusInside(page), true)
    await page.getByRole('button', { name: 'Change' }).click()
    await page.getByTestId('first-run-devices-ask').waitFor()
    assert.equal(await page.evaluate(() => window.__ANSWERED__), false)
    assert.deepEqual(await page.evaluate(() => window.__CALLS__), ['GET /api/connect/status'])
    await page.close()
  })

  test('Yes leads through sign-in, and a code then lets the other computer in', async () => {
    const page = await open()
    await page.getByTestId('first-run-devices-yes').press('Enter')
    await page.getByText('Sign in with the same account on both.').waitFor()
    assert.equal(await focusInside(page), true)
    assert.equal(await calls(page, 'POST /api/connect/auth/start'), 0)
    await page.getByTestId('first-run-signin').press('Enter')
    await page.getByText('Finish signing in in your browser.').waitFor()
    assert.deepEqual(await page.evaluate(() => window.__OPENED__), ['https://connect.nablanous.com/v1/auth/authorize?login_id=login_1'])
    assert.equal(await page.evaluate(() => window.__ANSWERED__), false)
    await page.evaluate(() => { window.__STATE__.polls = [{ status: 'authenticated' }] })

    await page.getByTestId('first-run-share-go').waitFor()
    assert.equal(await page.evaluate(() => window.__ANSWERED__), true)
    assert.equal(await calls(page, 'PUT /api/connect/settings'), 0, 'signing in alone lets nobody in')
    assert.ok(!(await text(page)).includes('owner@example.test'))

    await page.getByTestId('first-run-share-go').press('Enter')
    assert.equal(await page.getByTestId('pairing-code').textContent(), 'K7M4-QP21')
    assert.match(await text(page), /On the other computer, open Nabla and enter this code\./)
    assert.equal(await page.getByTestId('pairing-qr').count(), 0, 'the other side is a computer, which has nothing to scan with')
    assert.equal(await page.getByTestId('pairing-copy-link').count(), 1)
    assert.equal(await calls(page, 'PUT /api/connect/settings'), 1)
    await page.evaluate(() => { window.__STATE__.code = { status: 'paired', reachable: true, device: { client_jkt: 'jkt_1', label: 'Travel Laptop' } } })
    await page.getByText('Travel Laptop can now use this computer.').waitFor()
    assert.equal(await page.getByTestId('pairing-code').count(), 0)
    await page.getByTestId('first-run-share-go').waitFor()
    assert.equal(await page.evaluate(() => document.activeElement.dataset.testid), 'first-run-devices', 'the keyboard stays in the step when the code goes away')
    await page.close()
  })

  test('a code entered here connects this computer to the other one', async () => {
    const page = await open({ signedIn: true, redeem: [{ error: 'pairing_code_rejected' }, STUDIO] })
    await page.getByTestId('first-run-enter-go').press('Enter')
    const input = page.getByTestId('first-run-code')
    await input.waitFor()
    assert.equal(await input.evaluate((el) => el === document.activeElement), true)
    await input.fill('wrong-one')
    await input.press('Enter')
    await page.getByText("This code doesn't work").waitFor()
    assert.ok(!(await page.locator('body').innerHTML()).includes(SENT))
    // 칸은 글이 뜬 뒤의 effect 가 다시 잡는다 - 바쁜 PC 에서는 글이 먼저 보인다
    await page.waitForFunction(() => document.activeElement?.dataset.testid === 'first-run-code')
    await input.fill('K7M4-QP2X')
    await input.press('Enter')
    await page.getByText('Connected to Studio Desktop.').waitFor()
    assert.deepEqual(await page.evaluate(() => window.__COMPUTERS__), [{ environmentId: 'env_studio', label: 'Studio Desktop' }])
    assert.equal(await page.evaluate(() => window.__PAIRS__.length), 1)
    assert.equal(await input.count(), 0)
    await page.close()
  })

  test('failures stay one short line with a way on', async () => {
    const page = await open({ statusFails: 1 })
    await page.getByTestId('first-run-devices-yes').click()
    await page.getByText("Couldn't reach Nabla Connect").waitFor()
    await page.getByRole('button', { name: 'Retry' }).click()
    await page.getByText("Couldn't reach Nabla Connect").waitFor({ state: 'detached' })
    await page.getByTestId('first-run-signin').click()
    await page.getByText('Finish signing in in your browser.').waitFor()
    await page.evaluate(() => { window.__STATE__.polls = [{ status: 'expired' }] })
    await page.getByText("Couldn't sign in").waitFor()
    await page.evaluate(() => { window.__STATE__.polls = [{ status: 'authenticated' }]; window.__STATE__.settingsFail = true })
    await page.getByTestId('first-run-signin').click()
    await page.getByTestId('first-run-share-go').click()
    await page.getByText("Couldn't allow connections").waitFor()
    assert.ok(!(await page.locator('body').innerHTML()).includes(SENT))
    await page.evaluate(() => { window.__STATE__.settingsFail = false })
    await page.getByRole('button', { name: 'Retry' }).click()
    await page.getByTestId('pairing-code').waitFor()
    await page.close()
  })
})
