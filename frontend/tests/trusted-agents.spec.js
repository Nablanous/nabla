// 같은 주인의 믿는 에이전트(D741) - Agent Hub 의 개인 에이전트 상세의 Recent(D813)는 Nabla network 의 메시지 하나를
// 흐린 글 한 줄로 그린다: `Sent message to [얼굴] Dots and [얼굴] Claude Duet` · `Message from [얼굴] Muse`. 카드 · 테두리 · 면 · 알약 · 꼬리표 · 주소가
// 없고, 얼굴은 16px 이며, 이름이 없는 받는 이는 주소가 아니라 수(`another agent` · `and 1 more`)로 센다.
// Settings › Agent access 의 스위치 하나(Message each other)는 정책(`/api/agent-trust`)을 읽고 쓴다 - 인계는 D750 로 늘 켜짐이라 스위치가 없다. 끄기는 바로 되고,
// 켜기를 서버가 브라우저 세션이 아니라고 거절하면 입구가 열리고 스위치는 그대로다. 저장이 실패하면 까닭이 서고 다음 저장이 걷는다. 정책 파일을 읽지 못하면
// 꺼진 채 메시지와 인계가 둘 다 주인을 기다린다고 말한다.
// 연결 사이의 진짜 배달 · 차례는 agent-messaging.spec.js(격리 mock 인스턴스)가 잰다. 스텁과 화면 열기는 trustedAgents.js 에 있다 - Agent Hub 를 여는 스펙이라
// 공용 test(nablaTest.js)를 쓴다.
import { test, expect } from './nablaTest.js'
import { CONNECTIONS } from './agentHubFixtures.js'
import { GROK_LINES, openAgentAccess, openGrokPage, openPage, stubTrust } from './trustedAgents.js'

test("Grok Bot's agent page draws each message as one calm line with small faces and names", async ({ page }) => {
  const { detail, urls } = await openGrokPage(page)
  const list = detail.getByTestId('personal-agent-recent')
  const lines = list.getByTestId('agent-message-line')
  await expect(lines).toHaveCount(GROK_LINES.length)
  expect(await lines.evaluateAll((els) => els.map((el) => el.title))).toEqual(GROK_LINES)
  expect(urls.length).toBeGreaterThan(0)
  expect(urls.every((u) => u.includes('connection=grok-bot'))).toBe(true)
  // 이름은 글로, 얼굴은 이름마다 하나(16px) - 셋을 넘는 받는 이와 이름 없는 받는 이는 수로만 센다
  await expect(lines.nth(0).getByTestId('agent-message-name')).toHaveText(['Dots', 'Claude Duet'])
  await expect(lines.nth(1).getByTestId('agent-message-name')).toHaveText(['Muse'])
  await expect(lines.nth(2).getByTestId('agent-message-name')).toHaveText(['Jason', 'Codex desk', 'Muse'])
  await expect(lines.nth(3).getByTestId('agent-message-name')).toHaveCount(0)
  for (const [i, faces] of [[0, 2], [1, 1], [2, 3], [3, 0]]) {
    const line = lines.nth(i)
    await expect(line.locator('.agent-face'), GROK_LINES[i]).toHaveCount(faces)
    for (const box of await line.locator('.agent-face').evaluateAll((els) => els.map((el) => el.getBoundingClientRect().toJSON()))) {
      expect([Math.round(box.width), Math.round(box.height)], GROK_LINES[i]).toEqual([16, 16])
    }
    expect((await line.boundingBox()).height, GROK_LINES[i]).toBeLessThanOrEqual(24)                 // 한 줄이다
  }
  // 주소 · id 가 화면 글에 없다
  const text = await list.evaluate((el) => el.textContent)
  for (const raw of ['pa:', 'msg_', 'thr_', 'grok-bot', 'claude-duet', 'codex-desk', 'old-bot', 'hermes-jason']) expect(text, raw).not.toContain(raw)
  // 흐린 글 한 줄 - 흐린 글 토큰(`text-dim`)의 색 · 12px 이고, 얼굴 밖의 어떤 칸에도 테두리 · 면 · 그림자가 없다(카드 · 알약 · 꼬리표가 없다).
  // 견줄 색은 같은 묶음에 잠깐 단 `text-dim` 표본에서 읽는다
  const look = await lines.first().evaluate((el) => ({ size: getComputedStyle(el).fontSize, color: getComputedStyle(el).color }))
  const dim = await list.evaluate((root) => {
    const probe = document.createElement('span')
    probe.className = 'text-dim'
    root.append(probe)
    const color = getComputedStyle(probe).color
    probe.remove()
    return color
  })
  expect(look).toEqual({ size: '12px', color: dim })
  const loud = await list.evaluate((root) => [...root.querySelectorAll('[data-testid="personal-recent-row"], [data-testid="personal-recent-row"] *')]
    .filter((el) => !el.closest('.agent-face'))
    .filter((el) => {
      const cs = getComputedStyle(el)
      const edge = ['Top', 'Right', 'Bottom', 'Left'].some((side) => parseFloat(cs[`border${side}Width`]) > 0 && cs[`border${side}Style`] !== 'none')
      return edge || cs.backgroundColor !== 'rgba(0, 0, 0, 0)' || cs.boxShadow !== 'none'
    })
    .map((el) => el.outerHTML.slice(0, 120)))
  expect(loud).toEqual([])
  // 사람이 누를 것이 없다 - 읽는 줄이다
  await expect(list.locator('button, a, [role="button"]')).toHaveCount(0)
})

test('with nothing done yet there is no Recent, and one read that fails does not take the others with it', async ({ page }) => {
  const { detail } = await openGrokPage(page, { network: null })
  await expect(detail.getByTestId('personal-agent-settings')).toBeVisible()
  await expect(detail.getByTestId('personal-agent-recent')).toHaveCount(0)
  await expect(detail.getByRole('alert')).toHaveCount(0)
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [{ id: 'rep_0000000000000009', connection: 'grok-bot', title: 'Weekly summary', received_at: new Date(Date.now() - 3 * 3_600_000).toISOString() }] } }))
  await detail.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  await openPage(page)
  await expect(detail.getByTestId('personal-recent-row')).toHaveText(['Weekly summary3h ago'])
})

// 최근에 한 일은 종류를 가르지 않고 한 목록이다 - 도는 것만 낱말을 달고 나머지는 때다. 처음에는 여덟 줄이고 나머지는 펴야 보인다
test('chats, tasks, reports and messages stand in one list by time, eight at first', async ({ page }) => {
  const at = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString()
  const { detail } = await openGrokPage(page)
  await page.route((url) => url.pathname === '/api/chat/sessions', (route) => route.fulfill({ json: { sessions: [
    { id: 'chat_run', title: 'Compare the hosting plans', updated_at: at(1), agent: 'codex', operator: { kind: 'connection', id: 'grok-bot' } },
    { id: 'chat_old', title: 'Draft the launch post', updated_at: at(90), agent: 'codex', operator: { kind: 'connection', id: 'grok-bot' } },
    { id: 'chat_other', title: 'Not from this bot', updated_at: at(2), agent: 'codex', operator: { kind: 'connection', id: 'muse' } }] } }))
  await page.route('**/api/session-state', (route) => route.fulfill({ json: { sessions: { 'chat:chat_run': { state: 'Running' } } } }))
  await page.route('**/api/chat/sessions/*', (route) => route.fulfill({ json: { id: 'chat_run', messages: [] } }))
  await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [{ id: 't1', connection: 'grok-bot', title: 'Collect the invoices', status: 'done', updated_at: at(60) }] } }))
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [40, 50, 70].map((minutes, i) => ({ id: `rep_000000000000000${i}`, connection: 'grok-bot', title: `Report ${i + 1}`, received_at: at(minutes) })) } }))
  await detail.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  await openPage(page)
  const rows = detail.getByTestId('personal-recent-row')
  await expect(rows).toHaveCount(8)
  expect(await rows.evaluateAll((all) => all.map((row) => row.dataset.kind))).toEqual(['chat', 'network', 'network', 'network', 'network', 'report', 'report', 'task'])
  await expect(rows.first()).toHaveText('Compare the hosting plansRunning')
  await detail.getByRole('button', { name: 'Show 2 more' }).click()
  await expect(rows.last()).toHaveText('Draft the launch post1h ago')
  await expect(detail).not.toContainText('Not from this bot')
})

// 원격 MCP 가 연 도구로 클라우드 연결의 능력 줄을 그리는 판 - 인계 도구도 도구 이름이 아니라 낱말로 서고(줄 이름의 툴팁), 읽기 하나만 열렸으면 Read only 다. 다 되면 스위치뿐이다
for (const [tools, label, words, absent] of [
  [['get_handoff_pack', 'submit_handoff', 'respond_handoff'], '', 'Read handoffs · Hand off work · Answer handoffs', []],
  [['get_handoff_pack'], 'Read only', 'Read handoffs', ['Hand off work', 'Answer handoffs']],
]) {
  test(`a cloud assistant's Handoffs row names its remote tools in words (${label || 'all of them'})`, async ({ page }) => {
    const [grok, ...rest] = CONNECTIONS.connections
    const connections = { ...CONNECTIONS, connections: [{ ...grok, can: { ...grok.can, handoffs: true } }, ...rest],
      remote: { configured: true, oauth_connections: ['grok-bot'], access: { 'grok-bot': { tools } } } }
    const { detail } = await openGrokPage(page, { connections })
    await detail.getByTestId('agent-detail-more').click()
    await page.getByRole('menuitem', { name: 'Connection details…' }).click()
    const row = page.getByTestId('personal-cap-handoffs')
    await expect(row).toHaveText(`Handoffs${label}`)
    await expect(row.getByText('Handoffs', { exact: true })).toHaveAttribute('title', words)       // 낱말 목록 그대로 - 없는 낱말 · 도구 이름이 끼지 않는다
    for (const text of [...absent, 'get_handoff_pack', 'submit_handoff', 'respond_handoff']) await expect(row).not.toContainText(text)
  })
}

test('Settings › Agent access has one switch for trusted messages, and an on that needs the browser opens the sign-in gate', async ({ page }) => {
  const trust = await stubTrust(page, { refuseOn: true })
  const group = await openAgentAccess(page)
  const messages = group.getByRole('switch', { name: 'Message each other', exact: true })
  await expect(messages).toHaveAttribute('aria-checked', 'true')                                      // 기본은 켜짐이다
  // 인계는 D750 로 늘 켜짐이라 스위치도 그 설명도 없다
  await expect(group.getByRole('switch')).toHaveCount(1)
  // 설명은 이름 옆 ⓘ 뒤다(D752 - 늘 보이는 설정 설명을 두지 않는다)
  await expect(group).not.toContainText('without pairing')
  await group.getByRole('button', { name: 'About Message each other' }).click()
  await expect(page.getByTestId('info-tip-card')).toHaveText('Your assistants and agents message each other without pairing. A message starts the turn of a coding agent in Chat.')
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('info-tip-card')).toHaveCount(0)
  await expect(group).not.toContainText('Hand off without asking')
  await messages.click()
  await expect(messages).toHaveAttribute('aria-checked', 'false')
  expect(trust.puts).toEqual([{ open_messages: false }])
  // 서버가 켜기를 거절한다(403 `needs: "session"`) - 다른 세션 거절과 같이 입구가 열리고, 덮개 아래의 줄은 꺼진 채 까닭을 단다.
  // 덮개 아래의 앱은 inert 라 역할로는 안 보인다 - 같은 줄을 test id 로 읽는다(inbox-hard-stop 의 같은 거절과 같은 꼴)
  await messages.click()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  await expect(page.getByTestId('settings-agent-trust')).toContainText("Couldn't save this setting — sign in to Nabla in the browser to do this")
  await expect(page.getByTestId('agent-trust-messages')).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByTestId('agent-trust-handoffs')).toHaveCount(0)
  expect(trust.puts).toEqual([{ open_messages: false }, { open_messages: true }])
})

test('a save that fails keeps the switch where it was and says so, and the next save clears the line', async ({ page }) => {
  const trust = await stubTrust(page, { failFirst: { status: 500, json: { detail: 'Internal Server Error' } } })
  const group = await openAgentAccess(page)
  const messages = group.getByRole('switch', { name: 'Message each other', exact: true })
  await expect(messages).toHaveAttribute('aria-checked', 'true')
  await messages.click()
  await expect(group.getByRole('alert')).toHaveText("Couldn't save this setting")
  await expect(messages).toHaveAttribute('aria-checked', 'true')
  await expect(messages).toBeEnabled()
  await messages.click()
  await expect(messages).toHaveAttribute('aria-checked', 'false')
  await expect(group.getByRole('alert')).toHaveCount(0)                                               // 다음 저장이 되면 까닭은 걷힌다
  expect(trust.puts).toEqual([{ open_messages: false }, { open_messages: false }])
})

test('when the saved trust settings cannot be read, the switch shows off and says handoffs wait too until it is changed', async ({ page }) => {
  await stubTrust(page, { doc: { auto_handoffs: false, open_messages: false, updated_at: null, unreadable: true } })
  const group = await openAgentAccess(page)
  const note = "Couldn't read the saved settings, so messages and handoffs wait for you until you change this."
  const messages = group.getByRole('switch', { name: 'Message each other', exact: true })
  await expect(group).toContainText(note)
  await expect(messages).toHaveAttribute('aria-checked', 'false')
  await messages.click()
  await expect(messages).toHaveAttribute('aria-checked', 'true')
  await expect(group).not.toContainText(note)
})
