// Inbox 이어받기 카드(Persistent Agent v2 Phase 4 · Cross-Assistant Handoff) —
// 침묵 감지 이어받기 카드(SilenceTakeoverCard)와 구조화 인수인계 제안 카드(StructuredHandoffCard)의
// 디자인 규칙(공용 Button, 보조 버튼 테두리 없음, 파란색/아웃라인 버튼 금지, pill/badge 금지, 최소 문구),
// 카드 머리의 에이전트 얼굴 · 사람 이름(연결 id · 단계 slug · task id 같은 기계 문자열은 카드 글에 없다)과
// 상호작용(Take over · Dismiss · Accept · Decline)을 검증한다.
// `NABLA_HANDOFF_TAKEOVER_SCREENSHOTS=<출력 폴더>` 를 주면 라이트·다크 모드 스크린샷을 저장한다.
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { needRows, openInbox, openNeed } from './frame.js'
import { json, ownerStatus, stubApi } from './people.js'

const SHOT_DIR = process.env.NABLA_HANDOFF_TAKEOVER_SCREENSHOTS || ''
const TASK_SILENT = 'task_' + 'a'.repeat(32)
const TASK_HANDOFF = 'task_' + 'b'.repeat(32)
const HANDOFF_ID = 'hpk_' + 'c'.repeat(32)
const REV_1 = '1111111111111111'

const SILENT_ALERT = {
  alert_id: 'sil_0123456789abcdef01234567',
  ref: TASK_SILENT,
  root_task_id: TASK_SILENT,
  title: 'Migrate billing pipeline to WAL',
  status: 'running',
  assistant: { kind: 'personal_agent', id: 'dots', name: 'Dots' },
  manager: { kind: 'personal_agent', id: 'dots', name: 'Dots' },
  executor: { kind: 'agent', id: 'codex', name: 'Codex' },
  last_activity_at: '2026-12-12T08:00:00Z',
  silent_seconds: 1500,
  threshold_seconds: 900,
  latest_checkpoint: {
    checkpoint_id: 'chk_' + '1'.repeat(32),
    step: 'schema-audit',
    current_state: 'Paused before final cutover verification',
    completed: ['Audited alembic revisions', 'Verified foreign keys'],
    remaining: ['Run billing cutover check', 'Publish handoff summary'],
    blockers: ['Session disconnected after rate limit'],
    open_questions: ['Confirm 15m silence threshold'],
    at: '2026-12-12T08:00:00Z',
    model: 'gpt-5.4',
  },
  remaining_count: 2,
  blockers_count: 1,
  open_questions_count: 1,
  resume_summary: [
    `Task: Migrate billing pipeline to WAL (${TASK_SILENT})`,
    'Status: running | Manager: Dots (personal_agent:dots) | Executor: Codex (agent:codex)',
    'Latest checkpoint [schema-audit] (2026-12-12T08:00:00Z): Paused before final cutover verification',
    'Remaining: Run billing cutover check; Publish handoff summary',
    'Blockers: Session disconnected after rate limit',
  ].join('\n'),
}

const PROPOSED_HANDOFF = {
  handoff_id: HANDOFF_ID,
  handoff_type: 'transfer_manager',
  status: 'proposed',
  from_connection: 'dots-personal',
  to: 'hermes-personal',
  ref: TASK_HANDOFF,
  root_task_id: TASK_HANDOFF,
  title: 'Release verification manager transfer',
  goal: 'Transfer Task management from Dots to Hermes with verified shared context and checkpoints.',
  completed: ['Collected baseline latency numbers'],
  remaining: ['Complete release sign-off'],
  open_questions: ['Keep silence threshold at 15m?'],
  blockers: [],
  target_manager: { kind: 'personal_agent', id: 'hermes', name: 'Hermes' },
  current_manager: { kind: 'personal_agent', id: 'dots', name: 'Dots' },
  current_manager_revision: REV_1,
  expected_manager_revision: REV_1,
  created_at: '2026-12-12T08:15:00Z',
}

// Inbox 가 읽는 개인 에이전트 문서 - dot 은 캐릭터 사진, Hermes 는 하네스 마크 얼굴이다
const PERSONAL_AGENTS = [
  { id: 'dots', name: 'Dots', service: 'dot', connection: 'dots-personal', status: 'active' },
  { id: 'hermes', name: 'Hermes', service: 'hermes', connection: 'hermes-personal', status: 'active' },
]

// 카드 글(innerText)에 서면 안 되는 기계 문자열
const MACHINE_STRINGS = [
  'dots-personal', 'hermes-personal', 'schema-audit', 'personal_agent', 'agent:codex',
  TASK_SILENT, TASK_HANDOFF, HANDOFF_ID, '2026-12-12', 'gpt-5.4', 'remaining', 'blocker',
]

async function stubInboxWorld(page, { theme = 'light', alerts = [SILENT_ALERT], proposals = [PROPOSED_HANDOFF] } = {}) {
  const calls = { pack: [], dismiss: [], decide: [] }
  await stubApi(page, {
    'GET /api/auth/status': json(ownerStatus()),
    'GET /api/settings': json({ theme }),
    'GET /api/registry/roster': json([]),
    'GET /api/registry/models': json([]),
    'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
    'GET /api/projects': json([]),
    'GET /api/runs/active': json({ runs: [] }),
    'GET /api/approvals': json([]),
    'GET /api/inbox/reports': json({ reports: [], total: 0 }),
    'GET /api/inbox/overdue': json({ overdue: [] }),
    'GET /api/personal-agents': json({ personal_agents: PERSONAL_AGENTS }),
    'GET /api/reports': json({ reports: [], total: 0 }),
    'GET /api/tasks': json({ tasks: [], total: 0, run_requests: 0 }),
    'GET /api/terminals': json({ terminals: [] }),
    'GET /api/apps/requests': json({ requests: [] }),
    'GET /api/apps/connect-requests': json({ requests: [] }),
    'GET /api/spend/approvals': json({ requests: [], pending: [] }),
    'GET /api/spend/status': json({ requests: [], pending: [] }),
    'GET /api/guardrails/hard-stops': json({ requests: [], pending: [] }),
    'GET /api/hard-stops': json({ requests: [], pending: [] }),
    'GET /api/bot-chats': json({ chats: [] }),
    'GET /api/chat/bot-chats': json({ chats: [] }),
    'GET /api/chat/sessions': json({ sessions: [] }),
    'GET /api/personal-agents/wake': json({ alerts: [], hosts: [], webhooks: [] }),
    'GET /api/personal-agents/wake/alerts': json({ alerts: [] }),
    'GET /api/handoff-requests': json({ requests: [], items: [] }),
    'GET /api/agent-handoffs': json({ requests: [], items: [] }),
    'GET /api/chat/engine/inbox': json({ requests: [] }),
    'GET /api/chat/engine/requests': json({ requests: [] }),
    'GET /api/chat/engine/status': json({ available: false }),
    'GET /api/chat/engine/plans': json({ plans: [] }),
    'GET /api/org/messages': json({ messages: [] }),
    'GET /api/handoffs/silence': json({
      enabled: true,
      threshold_seconds: 900,
      alerts,
      checked_at: '2026-12-12T08:25:00Z',
    }),
    'GET /api/handoffs': json({ handoffs: proposals, total: proposals.length }),
    'GET /api/handoffs/pack': (request) => {
      calls.pack.push(new URL(request.url()).searchParams.get('ref'))
      return json({
        handoffs: [],
        total: 0,
        resume_summary: SILENT_ALERT.resume_summary,
        task_pack: {
          read_only: true,
          auto_executed: false,
          task: { title: 'Migrate billing pipeline to WAL', status: 'running' },
          manager: { name: 'Dots' },
          executor: { name: 'Codex' },
          latest_checkpoint: {
            ...SILENT_ALERT.latest_checkpoint,
            decisions: ['Keep SQLite WAL mode enabled'],
            artifacts: [{ title: 'Migration checklist', url: 'https://example.com/checklist' }],
          },
          blockers: SILENT_ALERT.latest_checkpoint.blockers,
          open_questions: SILENT_ALERT.latest_checkpoint.open_questions,
          shared_context: [{ body: 'Shared billing cutover plan' }],
          resume_summary: SILENT_ALERT.resume_summary,
        },
      })
    },
    'POST /api/handoffs/silence/:ref/dismiss': (_request, params) => {
      calls.dismiss.push(params.ref)
      return json({ root_task_id: params.ref, dismissed: true, last_activity_at: SILENT_ALERT.last_activity_at })
    },
    'POST /api/handoffs/:id/decide': (request) => {
      const body = request.postDataJSON()
      calls.decide.push(body)
      return json({
        handoff: { ...PROPOSED_HANDOFF, status: body.decision === 'accept' ? 'accepted' : 'declined' },
        effect: body.decision === 'accept' ? { root_task_id: TASK_HANDOFF } : {},
      })
    },
  })
  return calls
}

/** 카드 글에 기계 문자열이 하나도 없다 - 접근 이름 · 복사 패키지는 innerText 가 아니라 따로 잰다 */
async function expectNoMachineStrings(locator) {
  const text = await locator.evaluate((el) => el.innerText)
  for (const raw of MACHINE_STRINGS) expect(text, `card text shows ${raw}`).not.toContain(raw)
}

/** 얼굴 그림이 다 불러와졌다(깨진 그림 · 대신 선 중립 칩이 아니다) */
async function expectFacesLoaded(section) {
  await expect.poll(() => section.locator('img').evaluateAll((imgs) => imgs.length > 0 && imgs.every((img) => img.complete && img.naturalWidth > 0)))
    .toBe(true)
  await expect(section.locator('[data-logo-lost]')).toHaveCount(0)
}

/** 클립보드 대역 - `ok` 면 쓴 글을 `window.__copied` 에 모으고, 아니면 거절한다(권한 없는 브라우저와 같다) */
async function stubClipboard(page, ok = true) {
  await page.addInitScript((allow) => {
    window.__copied = []
    const writeText = async (text) => {
      if (!allow) throw new DOMException('Write permission denied.', 'NotAllowedError')
      window.__copied.push(text)
    }
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  }, ok)
}

async function assertDesignRules(section) {
  // No pills or badges
  await expect(section.locator('.chip')).toHaveCount(0)
  // Secondary & ghost buttons must be borderless; primary rests with no face, in a neutral 600 label (D742 - not blue, not a black fill)
  const btnStats = await section.locator('button').evaluateAll((els) =>
    els.map((el) => {
      const st = getComputedStyle(el)
      return {
        text: el.textContent?.trim() || '',
        cls: el.className,
        bg: st.backgroundColor,
        color: st.color,
        weight: st.fontWeight,
        borderTopWidth: st.borderTopWidth,
        borderTopColor: st.borderTopColor,
      }
    }),
  )
  expect(btnStats.length).toBeGreaterThanOrEqual(2)
  for (const b of btnStats) {
    if (b.cls.includes('btn-secondary') || b.cls.includes('btn-ghost')) {
      expect(b.borderTopWidth === '0px' || b.borderTopColor === 'rgba(0, 0, 0, 0)').toBe(true)
    }
    if (b.cls.includes('btn-primary')) {
      // No face and no outline at rest - the label carries the weight
      expect(b.borderTopWidth === '0px' || b.borderTopColor === 'rgba(0, 0, 0, 0)').toBe(true)
      expect(b.bg).toBe('rgba(0, 0, 0, 0)')
      expect(b.weight).toBe('600')
      // Monochrome neutral label — R, G, B within 20 of each other (never saturated blue)
      const rgb = b.color.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/)
      if (rgb) {
        const [r, g, bl] = [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])]
        expect(Math.max(r, g, bl) - Math.min(r, g, bl)).toBeLessThanOrEqual(20)
      }
    }
  }
}

test('Inbox handoff takeover cards obey UI rules and handle Take over, Dismiss, and Accept', async ({ page }) => {
  const calls = await stubInboxWorld(page, { theme: 'light' })
  await stubClipboard(page)
  await page.goto('/')
  await openInbox(page)

  const section = page.getByTestId('inbox-handoff-takeovers')
  await expect(section).toBeVisible()
  await expect(needRows(page)).toHaveText(['Migrate billing pipeline to WALDotsTake over', 'Release verification manager transferDotsAccept'])

  // 침묵 카드 - 머리는 조용해진 에이전트의 얼굴 · 이름과 조용한 시간, 본문은 Task 제목 한 줄이다
  const silenceCard = section.getByTestId('silence-takeover-card')
  await expect(silenceCard).toHaveCount(1)
  await expect(silenceCard).toHaveAttribute('aria-label', 'Dots · Silent 25m')
  const silentWho = silenceCard.getByTestId('silence-takeover-agent')
  await expect(silentWho).toHaveText('Dots')
  await expect(silentWho.locator('.agent-face')).toHaveCount(1)
  await expect(silentWho.locator('.agent-face')).toHaveAttribute('aria-hidden', 'true')
  await expect(silentWho.locator('img[data-logo="dot-avatar"]')).toHaveCount(1)
  await expect(silenceCard.getByTestId('silence-takeover-meta')).toHaveText('Silent 25m')
  await expect(silenceCard.getByTestId('silence-takeover-title')).toHaveText('Migrate billing pipeline to WAL')
  await expect(silenceCard.getByTestId('silence-takeover-progress')).toHaveCount(0)

  await expectFacesLoaded(section)
  await expectNoMachineStrings(section)
  await assertDesignRules(section)

  // 접힌 Details 는 사람 말 줄만 - 단계 slug · 시각 · 내부 id 없이
  await silenceCard.getByTestId('silence-takeover-details').locator('summary').click()
  const silenceRows = silenceCard.getByTestId('silence-takeover-details').locator('dl')
  await expect(silenceRows).toContainText('Last state')
  await expect(silenceRows).toContainText('Paused before final cutover verification')
  await expect(silenceRows).toContainText('Run billing cutover check; Publish handoff summary')
  await expect(silenceRows).toContainText('Session disconnected after rate limit')
  await expectNoMachineStrings(section)

  // Take over fetches the one-click resume pack, copies the full resume data (decisions, artifacts, no raw task ID)
  // and keeps that raw text folded in "Resume pack" - the card itself stays free of step slugs and timestamps
  await silenceCard.getByTestId('silence-takeover-resume').click()
  await expect(silenceCard.getByTestId('silence-takeover-resume')).toHaveText('Pack copied')
  const packDetails = silenceCard.getByTestId('silence-takeover-pack-details')
  await expect(packDetails.locator('summary')).toHaveText('Resume pack')
  expect(await packDetails.evaluate((el) => el.open)).toBe(false)
  const packPre = silenceCard.getByTestId('silence-takeover-pack')
  await expect(packPre).toBeHidden()
  await expect(packPre).toContainText('Paused before final cutover verification')
  await expect(packPre).toContainText('Decisions: Keep SQLite WAL mode enabled')
  await expect(packPre).toContainText('Artifacts: Migration checklist (https://example.com/checklist)')
  await expect(packPre).not.toContainText(TASK_SILENT)
  const copied = await page.evaluate(() => window.__copied)
  expect(copied).toHaveLength(1)
  expect(copied[0]).toContain('Decisions: Keep SQLite WAL mode enabled')
  expect(copied[0]).toContain('Latest checkpoint [schema-audit]')
  expect(copied[0]).not.toContain(TASK_SILENT)
  expect(calls.pack).toEqual([TASK_SILENT])
  await expectNoMachineStrings(silenceCard)

  // Dismiss sends POST and shows confirmation
  await silenceCard.getByTestId('silence-takeover-dismiss').click()
  await expect(silenceCard.getByTestId('silence-takeover-done')).toHaveText('Dismissed until new activity.')
  expect(calls.dismiss).toEqual([TASK_SILENT])

  // 제안 카드 - 넘기는 쪽 → 받는 쪽의 얼굴 · 이름, 본문은 제목 한 줄. 연결 id · 인계 종류 꼬리표 · 목표 중복 줄은 없다
  await openNeed(page, `proposal:${HANDOFF_ID}`)
  await expect(silenceCard).toHaveCount(0)
  const propCard = section.getByTestId('structured-handoff-card')
  await expect(propCard).toHaveCount(1)
  await expect(propCard).toHaveAttribute('aria-label', 'Transfer manager from Dots to Hermes')
  const from = propCard.getByTestId('structured-handoff-from')
  const to = propCard.getByTestId('structured-handoff-to')
  await expect(from).toHaveText('Dots')
  await expect(to).toHaveText('Hermes')
  await expect(from.locator('img[data-logo="dot-avatar"]')).toHaveCount(1)
  await expect(to.locator('.agent-face [data-logo="hermes"]').first()).toBeVisible()
  await expect(propCard.getByTestId('structured-handoff-route').locator('.agent-face')).toHaveCount(2)
  await expect(propCard.getByTestId('structured-handoff-title')).toHaveText('Release verification manager transfer')
  await expect(propCard.getByTestId('structured-handoff-meta')).toHaveCount(0)
  await expect(propCard.getByTestId('structured-handoff-goal')).toHaveCount(0)
  await propCard.getByTestId('structured-handoff-details').locator('summary').click()
  const proposalRows = propCard.getByTestId('structured-handoff-details').locator('dl')
  await expect(proposalRows).toContainText('Goal')
  await expect(proposalRows).toContainText('Transfer Task management from Dots to Hermes')
  await expect(proposalRows).toContainText('Complete release sign-off')
  await expectFacesLoaded(section)
  await expectNoMachineStrings(section)
  await assertDesignRules(section)

  // Accept sends decision + base_manager_revision CAS token
  await propCard.getByTestId('structured-handoff-accept').click()
  await expect(propCard.getByTestId('structured-handoff-done')).toHaveText('Accepted.')
  expect(calls.decide).toEqual([{ decision: 'accept', base_manager_revision: REV_1 }])
})

test('Take over keeps the resume pack open when the clipboard refuses the copy', async ({ page }) => {
  await stubInboxWorld(page, { theme: 'light', proposals: [] })
  await stubClipboard(page, false)
  await page.goto('/')
  await openInbox(page)
  const silenceCard = page.getByTestId('silence-takeover-card')
  await silenceCard.getByTestId('silence-takeover-resume').click()
  const packPre = silenceCard.getByTestId('silence-takeover-pack')
  await expect(packPre).toBeVisible()
  await expect(packPre).toContainText('Decisions: Keep SQLite WAL mode enabled')
  await expect(silenceCard.getByTestId('silence-takeover-resume')).toHaveText('Take over')
  await expect(silenceCard.getByTestId('silence-takeover-error')).toHaveCount(0)
})

test('a manager conflict reloads the proposal without accepting the new revision or showing handled proposals', async ({ page }) => {
  const calls = await stubInboxWorld(page, { alerts: [] })
  let changed = false
  let reloads = 0
  await page.route((url) => url.pathname === '/api/handoffs', (route) => {
    if (changed) reloads++
    return route.fulfill({ json: { handoffs: [
      { ...PROPOSED_HANDOFF, current_manager_revision: changed ? '2222222222222222' : REV_1 },
      ...['accepted', 'declined', 'superseded'].map((status) => ({ ...PROPOSED_HANDOFF, handoff_id: status, status })),
    ] } })
  })
  await page.route('**/api/handoffs/*/decide', (route) => {
    calls.decide.push(route.request().postDataJSON())
    changed = true
    return route.fulfill({ status: 409, json: { detail: 'The manager changed.', manager_revision: '2222222222222222' } })
  })
  await page.goto('/')
  await openInbox(page)
  const card = page.getByTestId('structured-handoff-card')
  await expect(card).toHaveCount(1)
  const accept = card.getByRole('button', { name: 'Accept' })
  await expect(accept).toHaveAccessibleDescription(/Hermes will replace Dots as manager.*lose participant access/)
  await accept.click()
  await expect(card.getByTestId('structured-handoff-effect')).toContainText('manager has changed')
  await expect(accept).toBeDisabled()
  expect(reloads).toBeGreaterThan(0)
  expect(calls.decide).toEqual([{ decision: 'accept', base_manager_revision: REV_1 }])
})

for (const theme of ['light', 'dark']) {
  test(`handoff effects are visible and describe Accept in ${theme} mode`, async ({ page }) => {
    await page.setViewportSize({ width: 1360, height: 1080 })
    const target = { kind: 'agent', id: 'research', name: 'Research Agent' }
    const common = { status: 'proposed', from_connection: 'dots-personal', root_task_id: TASK_HANDOFF, ref: TASK_HANDOFF }
    const share = { ...common, handoff_type: 'share_context', target_agent: target }
    await stubInboxWorld(page, { theme, alerts: [], proposals: [
      { ...share, handoff_id: 'read', title: 'Review the release notes', access: 'read' },
      { ...share, handoff_id: 'write', title: 'Update the migration checklist', access: 'write' },
      PROPOSED_HANDOFF,
      { ...common, handoff_id: 'execute', title: 'Verify the release candidate', handoff_type: 'hand_off_execution', target_executor: target },
      { ...share, handoff_id: 'info', title: 'Share a project update', root_task_id: null, ref: null, access: 'write' },
    ] })
    await page.goto('/')
    await openInbox(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const section = page.getByTestId('inbox-handoff-takeovers')
    const card = section.getByTestId('structured-handoff-card')
    await expect(needRows(page, 'proposal')).toHaveCount(5)
    const effects = [['read', 'read-only access'], ['write', 'read and write access'], [HANDOFF_ID, 'replace Dots as manager'], ['execute', 'requires separate approval']]
    for (const [id, wording] of effects) {
      await openNeed(page, `proposal:${id}`)
      const effect = card.getByTestId('structured-handoff-effect')
      await expect(effect).toContainText(wording)
      await expect(card.getByRole('button', { name: 'Accept' })).toHaveAccessibleDescription(await effect.innerText())
      await expectFacesLoaded(section)
    }
    await openNeed(page, 'proposal:info')
    await expect(card.getByTestId('structured-handoff-title')).toHaveText('Share a project update')
    await expect(card.getByTestId('structured-handoff-effect')).toHaveCount(0)
    if (process.env.NABLA_BENCHMARK_SHOTS) {
      await page.evaluate(() => document.fonts.ready)
      await section.screenshot({ path: join(process.env.NABLA_BENCHMARK_SHOTS, `a1-${theme}-handoff-effects.png`), animations: 'disabled' })
    }
  })

  test(`Inbox handoff takeover cards render cleanly in ${theme} mode`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 })
    await stubInboxWorld(page, { theme })
    await page.goto('/')
    await openInbox(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const section = page.getByTestId('inbox-handoff-takeovers')
    await expect(section).toBeVisible()
    await expect(section.getByTestId('silence-takeover-agent')).toHaveText('Dots')
    await expectFacesLoaded(section)
    await assertDesignRules(section)
    await openNeed(page, `proposal:${HANDOFF_ID}`)
    await expect(section.getByTestId('structured-handoff-to')).toHaveText('Hermes')
    await expectFacesLoaded(section)
    await expectNoMachineStrings(section)
    await assertDesignRules(section)
    await page.evaluate(() => document.fonts.ready)

    if (SHOT_DIR) {
      mkdirSync(SHOT_DIR, { recursive: true })
      const box = await section.boundingBox()
      const clip = box
        ? {
            x: Math.max(0, box.x - 24),
            y: Math.max(0, box.y - 24),
            width: Math.min(1280 - Math.max(0, box.x - 24), box.width + 48),
            height: Math.min(800 - Math.max(0, box.y - 24), box.height + 48),
          }
        : undefined
      await page.screenshot({
        path: join(SHOT_DIR, `inbox-handoff-takeover-${theme}.png`),
        clip,
        animations: 'disabled',
      })
    }
  })
}
