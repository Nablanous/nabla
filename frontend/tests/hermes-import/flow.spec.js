import { test, expect } from '@playwright/test'

test('detect, preview, import, scheduled run, limits and timeline with a fake Hermes', async ({ page, request }) => {
  test.setTimeout(90_000) // 실제 대역을 두 번 띄우고, 서로 다른 두 폴링 주기에서 응답을 붙잡는다.
  const token = process.env.NABLA_API_TOKEN
  const headers = { Authorization: `Bearer ${token}` }
  const identity = await request.get('/api/hermes-import/detect', { headers })
  expect(identity.ok()).toBeTruthy()
  const profiles = (await identity.json()).profiles
  expect(profiles[0].profile).toBe('personal')
  const worker = profiles.find((p) => p.profile === 'worker')
  // 빈 시험 뿌리의 첫 실행 창은 별도 스펙이 맡는다.
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: { state: 'completed', auto_open: false } }))
  await page.goto('/')
  await page.request.post('/api/auth/login', { data: { token } })
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await page.getByTestId('agents-more').click()
  await page.getByTestId('agents-import-hermes').click()
  // 세 단계(찾기 · 고르기 · 가져오기)가 늘 보이고 지금 단계를 가리킨다 - 긴 설명 문단 대신이다
  await expect(page.getByRole('heading', { name: 'Import from Hermes', exact: true })).toBeVisible()
  await expect(page.getByTestId('hermes-steps')).toHaveText(/1\. Find Hermes\s*2\. Choose jobs\s*3\. Import/)
  await expect(page.getByTestId('hermes-step-1')).toHaveAttribute('aria-current', 'step')
  await page.getByRole('button', { name: 'Detect Hermes', exact: true }).click()
  await expect(page.getByTestId(`profile-${profiles[0].id}`)).toContainText('Fixture Model')
  await expect(page.getByTestId('hermes-step-2')).toHaveAttribute('aria-current', 'step')
  await expect(page.getByTestId(`profile-${worker.id}`)).toContainText('worker on this computer')            // `native` 대신 사람 말
  await page.getByLabel('Run as profile for personal').selectOption(worker.id)
  await page.getByRole('button', { name: 'Preview import', exact: true }).click()
  await expect(page.getByText('Shadow runs repeat the task', { exact: false })).toBeVisible()
  await expect(page.getByText('script cannot be preserved by chat -q')).toBeVisible()
  await expect(page.getByText('model, provider pinned from the source snapshot', { exact: false })).toBeVisible()
  await expect(page.getByText('Source: personal · Run as profile: worker', { exact: false })).toContainText('auxiliary.background_review.enabled: off')
  await expect(page.locator('[data-testid^="preview-"] input[type="checkbox"]:checked')).toHaveCount(0)
  await expect(page.getByTestId('hermes-step-2')).toHaveAttribute('aria-current', 'step')             // 고른 작업이 없으면 아직 고르는 단계
  // 긴 문단이던 안전 사실은 ⓘ 로 옮겼다. 라벨 이름은 그대로라 체크박스를 이름으로 찾는다
  await expect(page.getByRole('button', { name: 'About Create disabled', exact: true })).toBeVisible()
  await expect(page.getByLabel('Create disabled', { exact: true })).toBeChecked()
  await expect(page.getByRole('button', { name: 'Import selected in shadow mode' })).toBeDisabled()
  await page.getByRole('button', { name: 'About Shadow mode', exact: true }).hover()
  await expect(page.getByTestId('info-tip-card')).toContainText('keeps the original Hermes cron enabled')
  await page.mouse.move(0, 0)
  await page.getByLabel('Daily runs', { exact: true }).fill('1')
  await page.getByLabel('Max runtime (seconds)', { exact: true }).fill('20')
  await expect(page.getByRole('button', { name: 'Import selected in shadow mode' })).toBeDisabled()
  await page.getByRole('button', { name: 'Rebuild preview', exact: true }).click()
  await expect(page.locator('[data-testid^="preview-"] input[type="checkbox"]:checked')).toHaveCount(0)
  await page.locator('[data-testid^="preview-"]').filter({ hasText: 'model, provider pinned from the source snapshot' }).getByRole('checkbox').check()
  await expect(page.getByTestId('hermes-step-3')).toHaveAttribute('aria-current', 'step')
  await page.getByRole('button', { name: 'Import selected in shadow mode' }).click()
  const routine = page.locator('[data-testid^="routine-hermes-"]')
  await expect(routine).toHaveCount(1)
  await expect(routine).toContainText('Source profile: personal · Run as profile: worker')
  await expect(routine).toContainText('Disabled')
  await expect(routine.getByRole('button', { name: 'Delete Routine', exact: true })).toBeEnabled()
  await expect(routine.getByRole('button', { name: 'Pause original cron' })).toBeDisabled()
  await routine.getByRole('button', { name: 'Enable Routine', exact: true }).click()
  // 켜기 요청과 목록 새로고침이 끝난 뒤 tick을 보낸다.
  await expect(routine.getByRole('button', { name: 'Disable Routine', exact: true })).toBeEnabled()
  await expect(routine.getByRole('button', { name: 'Delete Routine', exact: true })).toBeDisabled()
  // 서버 픽스처는 초기 tick의 시각을 주입한다. 실제 cron과 벽시계 변경은 없다.
  const tick = await request.post('/api/__fixture/tick', { headers })
  expect(tick.ok()).toBeTruthy()
  await expect(routine).toContainText('Last: completed', { timeout: 30000 })
  await expect(routine).not.toContainText('Usage: unknown')
  await expect(routine.getByRole('button', { name: 'Pause original cron' })).toBeEnabled()
  await routine.getByRole('button', { name: 'Run now', exact: true }).click()
  await routine.getByRole('button', { name: 'Logs', exact: true }).click()
  const logs = page.getByTestId('routine-logs')
  // 눈에 보이는 기록은 사람 말이고, 사건 이름 · 사유 코드는 접힌 Technical details 의 표에 그대로 남는다
  await expect(logs.getByTestId('routine-logs-plain')).toContainText('Run finished')
  await expect(logs.getByTestId('routine-logs-plain')).toContainText('Daily run limit reached')
  await expect(logs.getByTestId('routine-logs-plain')).not.toContainText('automation.')
  await logs.getByText('Technical details', { exact: true }).click()
  await expect(logs.getByTestId('routine-logs-technical')).toContainText('automation.completed')
  await expect(logs.getByTestId('routine-logs-technical')).toContainText('daily_cap')
  const status = await request.get('/api/hermes-import/status', { headers })
  const imported = (await status.json()).routines[0]
  const run = await request.get(`/api/runs/${imported.status.last_run}`, { headers })
  expect((await run.json()).source).toBe('automation')
  expect(imported.status.daily.count).toBe(1)
  expect(imported.status.usage).toBe('unknown')
  expect(imported.source.shadow).toBe(true)
  await page.screenshot({ path: 'test-results/hermes-import.png', fullPage: true })
  await routine.getByRole('button', { name: 'Open in Runs' }).click()
  await expect(page.getByText('Fixture report', { exact: false }).filter({ visible: true }).first()).toBeVisible()
  // timeout도 같은 실제 stub binary로, 픽스처 전용 변경 경로를 통해 준비한다.
  await request.post('/api/__fixture/timeout', { headers })
  const timeout = await request.post(`/api/automations/routines/${imported.id}/run`, { headers })
  expect(timeout.ok()).toBeTruthy()
  await expect.poll(async () => {
    const next = await request.get('/api/hermes-import/status', { headers })
    return (await next.json()).routines[0].status.last_result
  }, { timeout: 15000 }).not.toBe('completed')
  const last = (await (await request.get('/api/hermes-import/status', { headers })).json()).routines[0]
  expect(last.status.usage).toBe('unknown')
  const final = await request.get(`/api/runs/${last.status.last_run}`, { headers })
  expect((await final.json()).node_executions[0].status).toBe('timeout')
  // 삭제는 꺼진 Routine만 가능하며 이전 run과 이벤트는 계속 읽힌다.
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await routine.getByRole('button', { name: 'Disable Routine', exact: true }).click()
  await expect(routine.getByRole('button', { name: 'Delete Routine', exact: true })).toBeEnabled()
  await routine.getByRole('button', { name: 'Delete Routine', exact: true }).click()
  await expect(routine).toHaveCount(1)
  await routine.getByRole('button', { name: 'Keep', exact: true }).click()
  await expect(routine.getByRole('button', { name: 'Delete Routine', exact: true })).toBeVisible()
  // 응답 본문이 브라우저에 도착한 뒤 파싱만 늦어진 경우를 만든다. 이때는 abort만으로 결과 적용을 막지 못한다.
  await page.evaluate(() => {
    const fetch = window.fetch
    window.holdNextStatus = () => {
      window.heldStatus = null
      window.fetch = async (url, options) => {
        if (url !== '/api/hermes-import/status' || !options?.signal) return fetch(url, options)
        window.fetch = fetch
        const response = await fetch(url, options)
        const data = await response.json()
        response.json = () => new Promise((resolve) => {
          window.heldStatus = { signal: options?.signal, release: () => resolve(data) }
        })
        return response
      }
    }
    window.holdNextStatus()
  })
  await page.waitForFunction(() => !!window.heldStatus)
  await routine.getByRole('button', { name: 'Delete Routine', exact: true }).click()
  await routine.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(routine).toHaveCount(0)
  expect(await page.evaluate(async () => {
    window.heldStatus.release()
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))
    return window.heldStatus.signal?.aborted
  })).toBe(true)
  await expect(routine).toHaveCount(0)
  await page.evaluate(() => window.holdNextStatus())
  await page.waitForFunction(() => !!window.heldStatus)
  await page.getByTestId('hermes-import-back').click()
  await page.waitForFunction(() => window.heldStatus.signal?.aborted)
  await page.evaluate(() => window.heldStatus.release())
  await expect(page.getByTestId('hermes-import')).not.toBeVisible()
  expect((await request.get(`/api/runs/${last.status.last_run}`, { headers })).ok()).toBeTruthy()
  const retained = await request.get(`/api/automations/routines/${imported.id}/events`, { headers })
  expect((await retained.json()).events.at(-1).deleted).toBe(true)
})
