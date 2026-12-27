// 연결한 비서가 코딩 스레드를 쓰게 하는 스위치(D761) - Settings › Agent access 의 `Coding threads`. 켤 때 무엇이 열리는지 한 번 묻고, 새 스레드의 물음은 비서가 제 대화에서
// 한다(D763 - Inbox 에는 아무것도 서지 않는다). 연결은 이 파일의 스텁이다(엔진 · 모델을 부르지 않는다) - 진짜 흐름은 tests/surface/test_assistant_threads.py 와
// test_assistant_threads_remote.py 가 잰다.
import { test, expect } from '@playwright/test'

test('Settings turns coding threads on for a connection after it says what that allows', async ({ page }) => {
  let conn = { id: 'claude-desktop', kind: 'local', service: 'claude', title: 'Claude Desktop', detail: 'Local · Claude', can: { delegate: true },
    allow: { agents: ['codex'], workspace_roots: [{ name: 'web', path: 'D:\\code\\web' }] } }
  const service = { ...conn, id: 'ci', kind: 'service', title: 'CI', detail: 'Service' }
  const saved = []
  await page.route((url) => url.pathname === '/api/connections', (route) => route.fulfill({ json: { connections: [conn, service] } }))
  await page.route((url) => /^\/api\/connections\/[^/]+\/key$/.test(url.pathname), (route) => route.fulfill({ json: { key: null } }))
  await page.route((url) => url.pathname === '/api/connections/claude-desktop', (route) => {
    if (route.request().method() === 'PUT') { saved.push(route.request().postDataJSON()); conn = { ...conn, ...saved.at(-1) } }
    return route.fulfill({ json: conn })
  })
  await page.goto('/#settings/agent-access')
  const row = page.locator('[data-connection="claude-desktop"]')
  await row.locator('summary').click()                                                             // 허락 스위치는 접힌 줄 안에 있다(D769)
  await expect(row.getByTestId('threads-scope-toggle')).toHaveAttribute('aria-checked', 'false')
  await expect(page.locator('[data-connection="ci"]').getByTestId('threads-scope-toggle')).toHaveCount(0)
  await row.getByTestId('threads-scope-toggle').click()
  const ask = page.getByRole('dialog', { name: 'Let Claude Desktop use your coding threads?' })
  await expect(ask).toContainText('It asks you in its own chat before it starts one or first writes in one.')
  await expect(ask).not.toContainText('Inbox')
  expect(saved).toEqual([])
  await ask.getByRole('button', { name: 'Allow threads' }).click()
  await expect(row.getByTestId('threads-scope-toggle')).toHaveAttribute('aria-checked', 'true')
  expect(saved.map((body) => [body.can.threads, body.can.delegate, body.allow.agents])).toEqual([[true, true, ['codex']]])
  await row.getByTestId('threads-scope-toggle').click()                                            // 끄는 것은 묻지 않는다
  await expect(row.getByTestId('threads-scope-toggle')).toHaveAttribute('aria-checked', 'false')
})
