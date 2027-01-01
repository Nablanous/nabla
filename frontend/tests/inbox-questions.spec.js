// 보고의 물음(D900)과 Inbox 의 한 번에 하나 - 왼쪽에는 기다리는 것이 줄로, 오른쪽에는 고른 것의 카드 하나만 선다. 답하면 다음 것이 그 자리에 선다.
import { test, expect } from './nablaTest.js'
import { expectWaiting, needRow, needRows, openInbox, openNeed, quietInbox } from './frame.js'

const TEXT = '**Choose** [here](https://example.invalid) <img src=x>'
const CHOICES = ['<b>One</b>', '[Two](https://example.invalid)']
const ask = (n, extra = {}) => ({ id: 'r' + n, revision: 'v' + n, text: 'Which ' + n + '?', choices: CHOICES, from: { id: 'agent:claude', name: 'Claude', agent_id: 'claude' },
  thread_id: 'chat-' + n, received_at: '2026-12-01T10:20:00Z', ...extra })

/** 물음의 라우트를 흉내 낸다 - 받은 답은 `sent` 에 쌓이고, 그 물음은 목록에서 빠진다. `answer(n)` 이 응답을 주면 n 째 답은 그 응답이다 */
async function stubQuestions(page, questions, answer = () => null) {
  const state = { questions, sent: [] }
  await quietInbox(page)
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0, questions: state.questions } }))
  await page.route('**/api/inbox/reports/*/*', async (route) => {
    const request = route.request()
    const [id, action] = new URL(request.url()).pathname.split('/').slice(-2)
    state.sent.push([id, action, request.headers()['if-match'], request.postDataJSON()])
    const refused = await answer(state.sent.length)
    if (refused) return route.fulfill(refused)
    state.questions = state.questions.filter((q) => q.id !== id)
    await route.fulfill({ json: { state: action === 'answer' ? 'answered' : 'dismissed' } })
  })
  await page.goto('/')
  await openInbox(page)
  return state
}

const card = (page) => page.getByTestId('agent-question')

test('a report question takes one answer, another answer or a dismissal', async ({ page }) => {
  let release
  const blocked = new Promise((done) => { release = done })
  const state = await stubQuestions(page, [ask(1, { text: TEXT }), ask(2, { choices: [] }), ask(3)],
    async (nth) => (nth === 1 ? blocked.then(() => ({ status: 503, json: { detail: "Chat isn't running" } })) : null))
  const rows = needRows(page, 'question')
  await expect(rows).toHaveText([`${TEXT}ClaudeAnswer`, 'Which 2?ClaudeAnswer', 'Which 3?ClaudeAnswer'])
  await expect(page.getByTestId('inbox-list').locator('a, strong, b, img[src="x"]')).toHaveCount(0)      // 물음은 글로만 그린다
  await expectWaiting(page, 3)
  await expect(card(page)).toHaveCount(1)
  await expect(card(page).getByRole('heading')).toHaveText(TEXT)
  await expect(card(page).locator('a, strong, b, img[src="x"]')).toHaveCount(0)
  await expect(card(page).getByRole('button', { name: 'Open chat' })).toBeVisible()
  const pick = card(page).getByRole('button', { name: CHOICES[1], exact: true })
  await pick.click()
  await expect(card(page).locator('button:enabled, input:enabled')).toHaveCount(0)
  release()
  await expect(card(page).getByText("Chat isn't running", { exact: true })).toBeVisible()
  await expect(rows).toHaveCount(3)
  await pick.click()
  await expect(rows).toHaveCount(2)
  await expectWaiting(page, 2)
  await expect(card(page).getByRole('heading')).toHaveText('Which 2?')
  await card(page).getByRole('textbox', { name: 'Other answer' }).click()
  await page.keyboard.type('My answer')
  await card(page).getByRole('button', { name: 'Send', exact: true }).click()
  await expect(rows).toHaveCount(1)
  await expectWaiting(page, 1)
  await card(page).getByRole('button', { name: 'Dismiss' }).click()
  await expect(rows).toHaveCount(0)
  await expect(page.getByTestId('inbox-empty-detail')).toHaveText(/Nothing needs you/)
  await expectWaiting(page, 0)
  expect(state.sent).toEqual([
    ['r1', 'answer', '"v1"', { choice: 2 }],
    ['r1', 'answer', '"v1"', { choice: 2 }],
    ['r2', 'answer', '"v2"', { text: 'My answer' }],
    ['r3', 'dismiss', '"v3"', null],
  ])
})

test('pressing the same spot again does not answer the request that comes up next', async ({ page }) => {
  const state = await stubQuestions(page, [ask(1), ask(2)])
  const choice = card(page).getByRole('button', { name: CHOICES[0], exact: true })
  const { x, y, width, height } = await choice.boundingBox()
  const press = () => page.mouse.click(x + width / 2, y + height / 2)
  await press()
  await expect(card(page).getByRole('heading')).toHaveText('Which 2?')
  await expect(page.getByTestId('inbox-request')).toHaveAttribute('inert')
  await press()
  await expect(page.getByTestId('inbox-request')).not.toHaveAttribute('inert')
  expect(state.sent).toHaveLength(1)
  await press()                                                                            // 잠깐 뒤에는 그 물음에 답한다
  await expect.poll(() => state.sent.map(([id]) => id)).toEqual(['r1', 'r2'])
})

test('what was typed stays with its request while another one is open, and a new request does not push the open one away', async ({ page }) => {
  const state = await stubQuestions(page, [ask(2), ask(3)])
  const box = card(page).getByRole('textbox', { name: 'Other answer' })
  await box.fill('Half of an answer')
  await openNeed(page, 'question:r3')
  await expect(needRow(page, 'question:r3')).toHaveAttribute('aria-current', 'true')
  await expect(box).toHaveValue('')
  state.questions = [ask(1), ...state.questions]
  await page.getByRole('button', { name: 'Refresh inbox' }).click()
  await expect(needRows(page)).toHaveCount(3)
  await expect(card(page).getByRole('heading')).toHaveText('Which 3?')
  await openNeed(page, 'question:r2')
  await expect(box).toHaveValue('Half of an answer')
  expect(state.sent).toEqual([])
})
