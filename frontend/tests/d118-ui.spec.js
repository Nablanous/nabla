import { expectStudioSaved, openStudioTeam, saveState } from './studio.js'
// D118 — 프런트 감사(F-1·F-2·F-23)가 고친 것들이 다시 깨지지 않게. 실모델은 부르지 않는다: 채팅 실행은 route 로 가짜
// 응답을 주고, 팀은 API 로 만들고 `finally` 에서 지운다. 상주(:5173 → :8000)와 mock 인스턴스 어느 쪽에서도 돈다.
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { selectTeam, openAgentTeams } from './agentHub.js'
import { railItem } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

async function clearWorkspaces(page) {
  await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
}

// F-1 — Settings 를 열면 렌더가 ReferenceError 로 죽어 루트 전체(#root)가 비었다. 창이 뜨고, 앱이 남고, Esc 로 닫힌다.
test('Settings opens as a pane without blanking the app, and Esc closes it', async ({ page }) => {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await clearWorkspaces(page)
  await page.goto('/')
  await railItem(page, 'Settings').click()                          // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const dialog = page.getByRole('dialog', { name: 'Settings' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('heading', { name: 'Settings' })).toBeVisible()
  await expect(dialog.getByTestId('settings-nav-api-keys')).toHaveText('API keys')      // D670 - 절 칸의 줄
  // 앱 셸이 살아 있다 — 사이드바가 그대로(D197 부터 머리는 이름 글자가 아니라 공식 ∇ 마크 하나다 — `sidebar-logo`, 접근 이름 `Nabla`)
  await expect(page.getByTestId('sidebar-logo')).toHaveAccessibleName('Nabla')
  await expect(page.locator('aside')).not.toContainText('Nabla Platform')
  expect(await page.locator('#root').evaluate((el) => el.childElementCount)).toBeGreaterThan(0)
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(page.getByTestId('sidebar-logo')).toBeVisible()
  expect(errors).toEqual([])
})

// F-23 — 옛 Chat 머리의 `Nabla | Del` 세그먼트는 없다. D136 부터는 사이드바 토글도 없다 — 플랫폼은 Nabla 하나다. Chat 은 엔진 칸이다(D654)
test('there is no platform picker: Chat opens on the engine pane with no Nabla | Del switch', async ({ page }) => {
  await clearWorkspaces(page)
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
  await expect(page.getByTestId('platform-toggle')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Del', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Nabla', exact: true })).toHaveCount(0)
})

// F-2 — 도는 채팅 run 을 Chat 안의 Esc 로만 멈추던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654 - 엔진 채팅은 자기 멈춤을 쓴다)

test('a canvas node can be selected from the keyboard', async ({ page, request }) => {
  const id = 'd118_kbd_' + Math.random().toString(36).slice(2, 7)
  const team = { meta: { id, name: `D118 Keyboard ${id}`, version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'a', agent_ref: 'claude', role_prompt: 'answer', role: { title: 'Keyboarder' }, position: { x: 80, y: 120 } }],
      edges: [], parallel_groups: [], final_output: 'a' },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 } }
  expect((await request.post(`${API}/api/structures`, { data: team })).ok()).toBeTruthy()
  try {
    await clearWorkspaces(page)
    await page.goto('/')
    await openAgentTeams(page)
    await openStudioTeam(page, id)
    const tile = page.locator('.react-flow__node').filter({ hasText: 'Keyboarder' }).first()
    await expect(tile).toBeVisible({ timeout: 10000 })
    await expect(tile).toHaveAttribute('aria-label', /Keyboarder/)
    await tile.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('textbox', { name: 'Role title', exact: true })).toHaveValue('Keyboarder')
  } finally {
    await removeTeam(request, id)
  }
})

// F-23 — Build 의 팀 셀렉트는 Build 홈과 **같은** 숨김 규칙을 쓴다. 숨김은 내부 그룹(Internal) 하나다 — 옛 도메인 특화(Domain)
// 숨김은 그 이유였던 CAD 팀이 출하 프리셋과 함께 나가 걷혔다(2026-10-11). 그 그룹 이름의 팀은 이제 여느 팀처럼 보인다.
// Save 는 미저장 변경이 있을 때만 강조(btn-primary)된다.
test('the team selector hides the same groups as the Build home (Internal only); Save is emphasized only with unsaved changes', async ({ page, request }) => {
  const sfx = Math.random().toString(36).slice(2, 7)
  const visible = { meta: { id: `d118_open_${sfx}`, name: `D118 Open ${sfx}`, version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'a', agent_ref: 'claude', role_prompt: 'answer', role: { title: 'Answerer' }, position: { x: 80, y: 120 } }],
      edges: [], parallel_groups: [], final_output: 'a' },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 } }
  const domain = { ...visible, meta: { ...visible.meta, id: `d118_domain_${sfx}`, name: `D118 Domain ${sfx}`, group: 'Domain' } }
  const hidden = { ...visible, meta: { ...visible.meta, id: `d118_internal_${sfx}`, name: `D118 Internal ${sfx}`, group: 'Internal' } }
  for (const doc of [visible, domain, hidden]) expect((await request.post(`${API}/api/structures`, { data: doc })).ok()).toBeTruthy()
  try {
    await clearWorkspaces(page)
    await page.goto('/')
    await openAgentTeams(page)
    await expect(page.getByTestId('team-row').filter({ hasText: visible.meta.name })).toBeVisible({ timeout: 8000 })
    await expect(page.getByTestId('team-row').filter({ hasText: domain.meta.name })).toBeVisible()
    await expect(page.getByTestId('team-row').filter({ hasText: hidden.meta.name })).toHaveCount(0)
    // 열자마자는 바뀐 것이 없다 — 상태는 Saved 이고 Save 단추는 없다
    await selectTeam(page, visible.meta.id)
    await page.getByTestId('team-detail').getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()
    const save = page.getByTestId('studio-save')
    await expectStudioSaved(page)
    await expect(save).toHaveCount(0)
    // 바꾸면 상태가 Unsaved changes 로 바뀌고 Save 가 선다 — 보조 모양이다(주 동작은 Run 하나)
    await page.locator('.react-flow__node').filter({ hasText: 'Answerer' }).first().click()
    await page.getByRole('textbox', { name: 'Role title', exact: true }).fill('Answerer two')
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    await expect(saveState(page)).toHaveText('Unsaved changes')
    await expect(save).toHaveClass(/btn-secondary/)
    await expect(page.getByTestId('studio-run')).toHaveClass(/btn-primary/)
    // 저장하면 다시 가라앉는다
    const done = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST')
    await save.click()
    expect((await done).ok()).toBeTruthy()
    await expectStudioSaved(page)
    await expect(saveState(page)).toHaveText('Saved')
    await expect(save).toHaveCount(0)
  } finally {
    for (const doc of [visible, domain, hidden]) await removeTeam(request, doc.meta.id)
  }
})
