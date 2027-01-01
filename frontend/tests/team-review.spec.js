// 팀 상세의 Last 7 days · Suggested changes 스펙(D914).
// REST `/api/structures/{id}/review` 를 흉내 내 두 묶음, 단추 넷(Remove · Add · Edit role · Open),
// 흐름 팀(Open in Studio), 빈 팀, 503 오류 · Retry, 390px 좁은 폭, 밝은/어두운 테마 사진을 잰다.
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from './nablaTest.js'
import { openAgentTeams, teamAction } from './agentHub.js'
import { PICTURES, READY, ROSTER, specialized, stubComputerName, stubPictures } from './agentHubFixtures.js'
import { stubAgentsTab } from './agentsTab.js'
import { drawn } from './pictures.js'
import { stubTeamData, UAV } from './teamDetailFixtures.js'

const AGENTS = [
  ...ROSTER.map((a) => ({ ...a, agent_class: 'base' })),
  specialized('lead_app', 'App lead', 'claude'),
  specialized('ui_dev', 'UI developer', 'codex'),
  specialized('copywriter', 'Copywriter', 'claude'),
  specialized('sec_rev', 'Security reviewer', 'codex'),
]
const AGENT_STATUSES = Object.fromEntries(AGENTS.map((a) => [a.id, READY]))
const AGENT_PICTURES = {
  ...PICTURES,
  lead_app: { icon: 'research', color: 'blue', head: 'antenna' },
  ui_dev: { icon: 'chart', color: 'teal', head: 'hexa' },
  copywriter: { icon: 'pen', color: 'amber', head: 'band' },
  sec_rev: { icon: 'review', color: 'violet', head: 'twin' },
}

const POOL_TEAM = {
  meta: { id: 'nabla_app', name: 'Nabla App', version: 1, status: 'saved', description: 'Build and maintain the Nabla app', stats: { runs: 0 } },
  graph: {
    nodes: [
      { id: 'lead-app', kind: 'agent', agent_ref: 'lead_app', role: { title: 'App lead' }, role_prompt: 'Coordinate app engineering' },
      { id: 'ui-dev', kind: 'agent', agent_ref: 'ui_dev', role: { title: 'UI developer' }, role_prompt: 'Build React views' },
      { id: 'copy', kind: 'agent', agent_ref: 'copywriter', role: { title: 'Copywriter' }, role_prompt: 'Write UI copy' },
    ],
    edges: [],
    parallel_groups: [],
    final_output: 'lead-app',
  },
  policy: { orchestration: { mode: 'dynamic', conductor: 'lead-app' } },
  base_version: 'fixture',
}

const TWO_MEMBER_TEAM = {
  ...POOL_TEAM,
  meta: { ...POOL_TEAM.meta, id: 'two_member', name: 'Two Member' },
  graph: { ...POOL_TEAM.graph, nodes: POOL_TEAM.graph.nodes.slice(0, 2) },
}

const SAMPLE_REVIEW = {
  team: { id: 'nabla_app', name: 'Nabla App' },
  period: { id: '7d', start: '2026-12-25', end: '2026-12-31' },
  now: {
    turns: 177,
    failed: 1,
    tokens: 1400000000,
    floor: false,
    hours: 27.4,
    pull_requests: 14,
    rounds: { started: 90, quiet: 45, overlapped: 3, failed: 0 },
    people: [
      { agent_id: 'lead_app', node_id: 'lead-app', name: 'App lead', part: 'lead', turns: 120, failed: 1, tokens: 1148000000, share: 0.82, hours: 15.7 },
      { agent_id: 'ui_dev', node_id: 'ui-dev', name: 'UI developer', part: 'member', turns: 42, failed: 0, tokens: 168000000, share: 0.12, hours: 8.2 },
      { agent_id: 'sec_rev', node_id: null, name: 'Security reviewer', part: 'helper', turns: 15, failed: 0, tokens: 84000000, share: 0.06, hours: 3.5 },
      { agent_id: 'copywriter', node_id: 'copy', name: 'Copywriter', part: 'member', turns: 0, failed: 0, tokens: 0, share: 0, hours: 0 },
    ],
  },
  before: {
    turns: 140,
    failed: 0,
    tokens: 1100000000,
    floor: false,
    hours: 31.0,
    pull_requests: 11,
    rounds: { started: 72, quiet: 20, overlapped: 1, failed: 0 },
    people: [],
  },
  changes: [
    { kind: 'stronger', title: 'UI developer could use more effort', fact: 'xhigh scores 17.7 points higher', target: { type: 'agent', id: 'ui_dev' } },
    { kind: 'quiet', title: 'Nabla App often finds nothing', fact: '45 of 90 rounds', target: { type: 'routine', id: 'rt_app' } },
    { kind: 'lead_alone', title: 'App lead does most of the work', fact: '82% of the tokens', target: { type: 'member', id: 'lead-app' } },
    { kind: 'helper', title: 'Security reviewer is not in this team', fact: 'Helped 15 times', target: { type: 'agent', id: 'sec_rev' } },
    { kind: 'unused', title: 'Copywriter was not used', fact: '0 of 177 turns', target: { type: 'member', id: 'copy' } },
  ],
}

async function openReviewedTeam(page, {
  team = POOL_TEAM,
  reviewHandler,
  viewport = { width: 1280, height: 900 },
  theme = null,
} = {}) {
  let currentTeam = structuredClone(team)
  const savedDocs = []
  let reviewCalls = 0
  if (theme) await page.addInitScript((choice) => localStorage.setItem('nabla.theme', choice), theme)
  await page.setViewportSize(viewport)
  await stubComputerName(page)
  await stubPictures(page, AGENT_PICTURES)
  await stubAgentsTab(page, { roster: AGENTS, statuses: AGENT_STATUSES })
  await stubTeamData(page, { teams: [currentTeam], runs: [] })

  // 저장(POST /api/structures)을 가로채 바뀐 팀을 바로 돌려준다
  await page.route((url) => url.pathname === '/api/structures', async (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON()
      savedDocs.push(body)
      currentTeam = body
      return route.fulfill({ json: body })
    }
    return route.fulfill({ json: [currentTeam] })
  })
  await page.route((url) => url.pathname === `/api/structures/${team.meta.id}`, (route) => route.fulfill({ json: currentTeam }))
  await page.route((url) => url.pathname === `/api/structures/${team.meta.id}/review`, (route) => {
    reviewCalls += 1
    if (reviewHandler) return reviewHandler(route, reviewCalls)
    return route.fulfill({ json: SAMPLE_REVIEW })
  })

  await page.goto('/')
  await openAgentTeams(page)
  await teamAction(page, team.meta.name, 'Open')
  const detail = page.getByTestId('team-detail')
  await expect(detail.getByRole('heading', { name: team.meta.name, exact: true })).toBeVisible()
  return { detail, savedDocs, getReviewCalls: () => reviewCalls }
}

test('shows Last 7 days and Suggested changes right below Members and runs all four action buttons', async ({ page }) => {
  const { detail, savedDocs, getReviewCalls } = await openReviewedTeam(page)

  // Last 7 days 묶음 - 사실 셋(툴팁 포함)과 Work 몫, 토큰 줄은 없다
  const summary = detail.getByTestId('team-review-summary')
  await expect(summary).toBeVisible()
  await expect(summary.getByRole('heading', { name: 'Last 7 days' })).toBeVisible()
  await expect(summary.getByTestId('team-review-fact-pull_requests')).toContainText('14')
  await expect(summary.getByTestId('team-review-fact-pull_requests').locator('[title]')).toHaveAttribute('title', '11 in the 7 days before')
  await expect(summary.getByTestId('team-review-fact-hours')).toContainText('27 h')
  await expect(summary.getByTestId('team-review-fact-hours').locator('[title]')).toHaveAttribute('title', '31 h in the 7 days before')
  await expect(summary.getByTestId('team-review-fact-rounds')).toContainText('90, 45 found nothing')
  await expect(summary).not.toContainText('1,400')
  await expect(summary.getByTestId('team-review-share')).toHaveCount(3)
  await expect(summary.getByTestId('team-review-work')).toContainText('82%')

  // Members 바로 아래에 선다
  const membersBox = await detail.getByTestId('team-members').boundingBox()
  const summaryBox = await summary.boundingBox()
  const recentBox = await detail.getByTestId('team-recent-runs').boundingBox()
  expect(summaryBox.y).toBeGreaterThan(membersBox.y)
  expect(recentBox.y).toBeGreaterThan(summaryBox.y)

  const changes = detail.getByTestId('team-review-changes')
  await expect(changes.getByTestId('team-review-change')).toHaveCount(5)

  // 1) Edit role - 기존 역할 편집 창을 연다
  await changes.locator('[data-kind="lead_alone"]').getByRole('button', { name: 'Edit role', exact: true }).click()
  const roleDialog = page.getByRole('dialog', { name: 'Edit role' })
  await expect(roleDialog).toBeVisible()
  await roleDialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(roleDialog).toHaveCount(0)

  // 2) Add - 도우미 에이전트를 멤버로 더해 저장하고 점검을 다시 읽는다. 다시 읽는 동안 앞의 답이 서 있다
  const callsBeforeAdd = getReviewCalls()
  await page.evaluate(() => {
    window.__reviewGone = false
    const root = document.querySelector('[data-testid="team-review-changes"]').parentElement
    new MutationObserver(() => {
      if (!root.querySelector('[data-testid="team-review-changes"]')) window.__reviewGone = true
    }).observe(root, { childList: true, subtree: true })
  })
  await changes.locator('[data-kind="helper"]').getByRole('button', { name: 'Add', exact: true }).click()
  await expect.poll(() => savedDocs.length).toBe(1)
  expect(savedDocs[0].graph.nodes.some((n) => n.agent_ref === 'sec_rev')).toBe(true)
  await expect.poll(() => getReviewCalls()).toBeGreaterThan(callsBeforeAdd)
  await expect(changes.getByTestId('team-review-change')).toHaveCount(5)
  expect(await page.evaluate(() => window.__reviewGone)).toBe(false)

  // 3) Remove - 기존 확인 창을 지나 멤버를 지우고 저장한다
  await changes.locator('[data-kind="unused"]').getByRole('button', { name: 'Remove', exact: true }).click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Remove Copywriter?')
  await ask.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect.poll(() => savedDocs.length).toBe(2)
  expect(savedDocs[1].graph.nodes.some((n) => n.id === 'copy')).toBe(false)

  // 4) Open (routine) - nabla:open-routine 사건을 낸다
  await page.evaluate(() => {
    window.__openedRoutine = null
    window.addEventListener('nabla:open-routine', (e) => { window.__openedRoutine = e.detail?.id || null })
  })
  await changes.locator('[data-kind="quiet"]').getByRole('button', { name: 'Open', exact: true }).click()
  await expect.poll(() => page.evaluate(() => window.__openedRoutine)).toBe('rt_app')

  // 5) Open (agent) - 에이전트 상세를 연다
  await openAgentTeams(page)
  await teamAction(page, POOL_TEAM.meta.name, 'Open')
  await expect(detail).toBeVisible()
  await changes.locator('[data-kind="stronger"]').getByRole('button', { name: 'Open', exact: true }).click()
  await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'UI developer', exact: true })).toBeVisible()
})

test('disables Remove with the same reason on a two-agent team and uses Open in Studio on a workflow team', async ({ page }) => {
  const twoReview = {
    ...SAMPLE_REVIEW,
    team: { id: 'two_member', name: 'Two Member' },
    changes: [{ kind: 'unused', title: 'UI developer was not used', fact: '0 of 20 turns', target: { type: 'member', id: 'ui-dev' } }],
  }
  const { detail } = await openReviewedTeam(page, {
    team: TWO_MEMBER_TEAM,
    reviewHandler: (route) => route.fulfill({ json: twoReview }),
  })
  const removeBtn = detail.locator('[data-kind="unused"]').getByRole('button', { name: 'Remove', exact: true })
  await expect(removeBtn).toBeDisabled()
  await expect(removeBtn).toHaveAttribute('title', 'Keep at least two agents in the team')

  // 흐름 팀에서는 unused · helper · lead_alone 단추가 Open in Studio 다
  const flowReview = {
    ...SAMPLE_REVIEW,
    team: { id: UAV.meta.id, name: UAV.meta.name },
    changes: [
      { kind: 'unused', title: 'Reviewer was not used', fact: '0 of 30 turns', target: { type: 'member', id: 'reviewer' } },
      { kind: 'helper', title: 'Security reviewer is not in this team', fact: 'Helped 8 times', target: { type: 'agent', id: 'sec_rev' } },
      { kind: 'lead_alone', title: 'Planner does most of the work', fact: '80% of the tokens', target: { type: 'member', id: 'planner' } },
      { kind: 'stronger', title: 'CFD Agent could use more effort', fact: 'xhigh scores 12.0 points higher', target: { type: 'agent', id: 'codex' } },
    ],
  }
  const { detail: flowDetail } = await openReviewedTeam(page, {
    team: UAV,
    reviewHandler: (route) => route.fulfill({ json: flowReview }),
  })
  for (const kind of ['unused', 'helper', 'lead_alone']) {
    await expect(flowDetail.locator(`[data-kind="${kind}"]`).getByRole('button', { name: 'Open in Studio', exact: true })).toBeVisible()
  }
  await expect(flowDetail.locator('[data-kind="stronger"]').getByRole('button', { name: 'Open', exact: true })).toBeVisible()
})

test('renders nothing for an empty team and shows StudioError with Retry when loading fails', async ({ page }) => {
  const emptyReview = {
    ...SAMPLE_REVIEW,
    now: { turns: 0, failed: 0, tokens: 0, floor: false, hours: 0, pull_requests: null, rounds: null, people: [] },
    before: null,
    changes: [],
  }
  const { detail: emptyDetail } = await openReviewedTeam(page, {
    reviewHandler: (route) => route.fulfill({ json: emptyReview }),
  })
  await expect(emptyDetail.getByTestId('team-review-summary')).toHaveCount(0)
  await expect(emptyDetail.getByTestId('team-review-changes')).toHaveCount(0)
  await expect(emptyDetail.getByTestId('team-review-error')).toHaveCount(0)

  let ok = false
  const { detail: errDetail } = await openReviewedTeam(page, {
    reviewHandler: (route) => (ok
      ? route.fulfill({ json: SAMPLE_REVIEW })
      : route.fulfill({ status: 503, json: { detail: 'Ledger busy' } })),
  })
  const errBox = errDetail.getByTestId('team-review-error')
  await expect(errBox).toBeVisible()
  ok = true
  await errBox.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(errDetail.getByTestId('team-review-summary')).toBeVisible()
  await expect(errDetail.getByTestId('team-review-error')).toHaveCount(0)
})

test('keeps buttons beside wrapped text at 390px without horizontal overflow', async ({ page }) => {
  const { detail } = await openReviewedTeam(page, { viewport: { width: 390, height: 844 } })
  const rows = detail.getByTestId('team-review-change')
  await expect(rows).toHaveCount(5)
  const layout = await rows.evaluateAll((els) => els.map((el) => {
    const text = el.querySelector('.settings-row-text').getBoundingClientRect()
    const btn = el.querySelector('button').getBoundingClientRect()
    return {
      textRight: text.right,
      textTop: text.top,
      textBottom: text.bottom,
      btnLeft: btn.left,
      btnRight: btn.right,
      btnTop: btn.top,
      btnBottom: btn.bottom,
      rowRight: el.getBoundingClientRect().right,
    }
  }))
  for (const row of layout) {
    expect(row.btnLeft).toBeGreaterThanOrEqual(row.textRight - 2)
    expect(row.btnTop).toBeLessThan(row.textBottom)
    expect(row.btnBottom).toBeGreaterThan(row.textTop)
    expect(row.btnRight).toBeLessThanOrEqual(row.rowRight + 1)
  }
  const overflow = await detail.evaluate((el) => el.scrollWidth - el.clientWidth)
  expect(overflow).toBeLessThanOrEqual(1)
})

test.describe('screenshots', () => {
  test.use({ reducedMotion: 'reduce' })
  for (const theme of ['light', 'dark']) {
    test(`capture team review (${theme} theme)`, async ({ page }) => {
      const output = process.env.NABLA_TEAM_REVIEW_SHOTS
      test.skip(!output, 'Opt-in screenshots when NABLA_TEAM_REVIEW_SHOTS is set')
      mkdirSync(output, { recursive: true })
      const { detail } = await openReviewedTeam(page, {
        viewport: { width: 1440, height: 1200 },
        theme,
      })
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
      await expect(detail.getByTestId('team-review-summary')).toBeVisible()
      await expect(detail.getByTestId('team-review-changes')).toBeVisible()
      await drawn(page)
      await page.mouse.move(0, 899)
      await page.screenshot({ path: join(output, `team-review-${theme}.png`), animations: 'disabled' })
    })
  }
})
