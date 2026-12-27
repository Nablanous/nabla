// 한 노드의 결정은 한 번에 하나만 간다(D574) — 같은 대기의 승인 칸이 두 자리(승인 띠 · 인스펙터, 대화 보기 · 단계 창)에 함께 떠도
// 한쪽이 보내는 동안 다른 쪽이 같이 잠기고 요청은 한 번만 간다. 응답이 오면 풀린다 - 같은 노드에 이어 오는 질문(엣지 게이트)을 막지 않는다.
// 결정은 답하는 질문의 id(approval_required 의 ask_id)를 싣고, 서버가 이미 답을 받은 질문이라 거절하면 그 문구가 보낸 칸에 뜬다(D575).
// 팀 · run · 스트림은 전부 스텁이다(teamDetailFixtures · routeWebSocket).
import { test, expect } from '@playwright/test'
import { GATED, openTeam } from './teamDetailFixtures.js'
import { studioRoot } from './studio.js'

const RUN = 'run_gate_live'
const LIVE = { run_id: RUN, structure_id: 'release-gate', structure_name: 'Release gate', query: 'Ship 0.4.2', elapsed: 4 }
const PROMPT = 'Sign off on the release notes.'

// 대기에 선 run 을 스텁한다 — moveOn 은 열린 스트림 모두(팀 상세와 Studio 가 따로 붙는다)에 다음 이벤트를 보낸다
async function waitingRun(page) {
  const sockets = []
  await page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: [] } }))
  await page.routeWebSocket(new RegExp(`/api/runs/${RUN}/stream(\\?|$)`), (ws) => {
    sockets.push(ws)
    for (const ev of [
      { event: 'run_start', run_id: RUN, structure: GATED },
      { event: 'node_state', node: 'draft', state: 'done', iteration: 1 },
      { event: 'node_state', node: 'research', state: 'done', iteration: 1 },
      { event: 'node_state', node: 'tally', state: 'done', iteration: 1 },
      { event: 'node_state', node: 'signoff', state: 'waiting', reason: 'awaiting_input', iteration: 1 },
      { event: 'approval_required', node: 'signoff', prompt: PROMPT, iteration: 1, ask_id: 'ask-1' },
    ]) ws.send(JSON.stringify(ev))
  })
  return { moveOn: (ev) => { for (const ws of sockets) ws.send(JSON.stringify(ev)) } }
}

// 결정 요청을 센다 — hold 면 release() 전까지 응답이 없어 보내는 중이 화면에 남는다. refuse 면 서버처럼 409 와 그 문구로 거절한다(D575)
async function countDecisions(page, { hold = false, refuse = null } = {}) {
  const posts = []
  const bodies = []
  let release = () => {}
  const held = hold ? new Promise((resolve) => { release = resolve }) : Promise.resolve()
  await page.route(new RegExp(`/api/runs/${RUN}/nodes/signoff/(approve|reject)$`), async (route) => {
    posts.push(route.request().url().split('/').at(-1))
    bodies.push(route.request().postDataJSON())
    await held
    await (refuse ? route.fulfill({ status: 409, json: { detail: refuse } }) : route.fulfill({ json: { ok: true } }))
  })
  return { posts, bodies, release: () => release() }
}

test('approving in the Studio approvals bar locks the inspector approve box until the answer comes back', async ({ page }) => {
  const run = await waitingRun(page)
  const { detail } = await openTeam(page, 'Release gate', { active: [LIVE] })
  const { posts, bodies, release } = await countDecisions(page, { hold: true })
  await detail.getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()
  const studio = studioRoot(page)
  await expect(studio).toBeVisible()

  const bar = studio.getByTestId('approvals-bar')
  await expect(bar).toContainText('needs your approval', { timeout: 15000 })
  await studio.locator('.react-flow__node').filter({ hasText: 'Sign-off' }).first().click()
  const box = studio.getByTestId('inspector').getByTestId('approve-box')
  await expect(box).toContainText(PROMPT)
  await expect(box.getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()

  await bar.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(box.getByRole('button', { name: 'Approving…', exact: true }), 'the inspector shows the decision on its way').toBeDisabled()
  await expect(box.getByRole('button', { name: 'Reject', exact: true })).toBeDisabled()
  await expect(box.getByRole('textbox'), 'the inspector note is locked too').toBeDisabled()
  await expect(bar.getByRole('button', { name: 'Approving…', exact: true })).toBeDisabled()
  await box.getByRole('button', { name: 'Approving…', exact: true }).click({ force: true })
  await box.getByRole('button', { name: 'Reject', exact: true }).click({ force: true })
  expect(posts, 'a click on the locked inspector sends nothing').toEqual(['approve'])
  expect(bodies[0], 'the bar names the question it answers').toEqual({ text: '', ask_id: 'ask-1' })

  release()
  await expect(box.getByRole('button', { name: 'Approve', exact: true }), 'the lock lasts only until the answer comes back').toBeEnabled()
  expect(posts).toEqual(['approve'])
  run.moveOn({ event: 'node_state', node: 'signoff', state: 'running', iteration: 1 })
  await expect(studio.getByTestId('approvals-bar')).toHaveCount(0)
  await expect(studio.getByTestId('approve-box')).toHaveCount(0)
})

// 팀 화면의 도는 실행은 대화 보기다(D790) - 사람을 기다리는 단계의 대화가 저절로 열리고 물음은 그 안에 선다
const askedIn = (detail) => detail.getByTestId('session').getByTestId('approve-box')

test('rejecting in the step window locks the same question in its conversation until the answer comes back', async ({ page }) => {
  const run = await waitingRun(page)
  const { detail } = await openTeam(page, 'Release gate', { active: [LIVE] })
  const { posts, bodies, release } = await countDecisions(page, { hold: true })

  const asked = askedIn(detail)
  await expect(asked).toContainText(PROMPT, { timeout: 15000 })
  await detail.getByTestId('review-next-task').click()
  const box = page.getByTestId('progress-detail').getByTestId('approve-box')
  await expect(box).toContainText(PROMPT)

  await box.getByRole('button', { name: 'Reject', exact: true }).click()
  await expect(asked.getByText('Rejecting…', { exact: true }), 'the conversation shows the decision on its way').toBeDisabled()
  await expect(asked.getByText('Approve', { exact: true })).toBeDisabled()
  await expect(asked.getByPlaceholder('Add a note (optional)')).toBeDisabled()
  expect(posts).toEqual(['reject'])
  expect(bodies[0].ask_id, 'the step window names the question it answers').toBe('ask-1')

  release()
  await expect(asked.getByText('Reject', { exact: true }), 'the lock lasts only until the answer comes back').toBeEnabled()
  expect(posts).toEqual(['reject'])
  run.moveOn({ event: 'node_state', node: 'signoff', state: 'running', iteration: 1 })
  await expect(page.getByTestId('approve-box')).toHaveCount(0)
})

test('a second question to the same node can be answered after the first one', async ({ page }) => {
  const run = await waitingRun(page)
  const { detail } = await openTeam(page, 'Release gate', { active: [LIVE] })
  const { posts, bodies } = await countDecisions(page)

  const box = askedIn(detail)
  await expect(box).toContainText(PROMPT, { timeout: 15000 })
  await box.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect.poll(() => posts.length, 'the first question is answered once').toBe(1)
  // 엣지 게이트처럼 같은 노드 · 같은 회차로 다음 질문이 온다 - 노드는 그사이 계속 기다리고, 질문의 id 는 새것이다(D575)
  run.moveOn({ event: 'approval_required', node: 'signoff', prompt: 'Sign off on the changelog too.', iteration: 1, ask_id: 'ask-2' })
  await expect(box).toContainText('Sign off on the changelog too.')
  await expect(box.getByRole('button', { name: 'Approve', exact: true }), 'the next question is not locked by the first answer').toBeEnabled()
  await box.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect.poll(() => posts.length, 'the second question gets its own answer').toBe(2)
  expect(bodies.map((b) => b.ask_id), 'each answer names its own question').toEqual(['ask-1', 'ask-2'])
})

test('an answer the server refuses because the question was already answered says why and unlocks', async ({ page }) => {
  await waitingRun(page)
  const { detail } = await openTeam(page, 'Release gate', { active: [LIVE] })
  const { posts } = await countDecisions(page, { refuse: "Node 'signoff' was already answered (approved)" })

  const box = askedIn(detail)
  await expect(box).toContainText(PROMPT, { timeout: 15000 })
  await box.getByRole('button', { name: 'Reject', exact: true }).click()
  await expect.poll(() => posts.length).toBe(1)
  await expect(box.getByRole('alert'), 'the refusal is shown where it was sent').toContainText("Node 'signoff' was already answered (approved)")
  await expect(box.getByRole('button', { name: 'Reject', exact: true }), 'the refusal does not leave the row locked').toBeEnabled()
  expect(posts, 'nothing is sent again by itself').toEqual(['reject'])
})
