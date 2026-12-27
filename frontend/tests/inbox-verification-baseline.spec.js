// 팀 검증 기준선 승인 카드(Inbox) E2E 시험.
// 한 줄 제목("Verification baseline changed") · View changes · Approve · Reject 와 공용 무테두리 단추 규칙을 검증한다.
import { test, expect } from '@playwright/test'
import { openInbox as openInboxView, quietBotChats } from './frame.js'

const BINDING = 'a'.repeat(64)
const OLD_HASH = '1'.repeat(64)
const NEW_HASH = '2'.repeat(64)

const section = (page) => page.getByTestId('inbox-verification-baselines')
const card = (page) => section(page).getByTestId('verification-baseline-card')

function baselineRecord(extra = {}) {
  const now = Date.now() / 1000
  return {
    schema: 1,
    id: 'vba_' + BINDING,
    kind: 'verification_baseline',
    subject: { kind: 'verification_baseline', root_run_id: 'run_root_01', run_id: 'run_root_01', team_id: 'verify_team' },
    binding: BINDING,
    old_baseline_hash: OLD_HASH,
    old_baseline_version: 1,
    new_baseline_hash: NEW_HASH,
    changes: [
      { kind: 'workspace_file', category: 'verification_file', path: 'tests/test_app.py', worktree_node: 'coder', status: 'modified', old_hash: '3'.repeat(64), new_hash: '4'.repeat(64), old_lines: 20, new_lines: 12 },
      { kind: 'workspace_file', category: 'fixture', path: 'tests/fixtures/cases.json', status: 'modified', old_hash: '5'.repeat(64), new_hash: '6'.repeat(64), old_lines: 10, new_lines: 6 },
      { kind: 'workspace_file', category: 'config', path: 'pytest.ini', status: 'modified', old_hash: '7'.repeat(64), new_hash: '8'.repeat(64), old_lines: 4, new_lines: 5 },
    ],
    changes_hash: '9'.repeat(64),
    state: 'pending',
    created_at: now - 30,
    expires_at: now + 3600,
    ...extra,
  }
}

async function stubBaselineApprovals(page, rows, { answer = null, hold = null } = {}) {
  const calls = { listed: 0, approve: [], reject: [] }
  const state = { rows }
  await page.route(/\/api\/verification-baseline-approvals(?:[/?]|$)/, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/verification-baseline-approvals') {
      calls.listed += 1
      return route.fulfill({ json: state.rows })
    }
    const hit = url.pathname.match(/^\/api\/verification-baseline-approvals\/([^/]+)\/(approve|reject)$/)
    if (!hit || req.method() !== 'POST') return route.fulfill({ status: 404, json: { detail: { reason: 'not_found', message: 'Verification baseline approval not found' } } })
    const [, id, action] = hit
    calls[action].push({ id: decodeURIComponent(id), body: req.postDataJSON() })
    if (hold) await hold
    if (answer) return route.fulfill(answer(action))
    const doc = state.rows.find((row) => row.id === id)
    state.rows = state.rows.filter((row) => row.id !== id)
    return route.fulfill({
      json: { ...doc, state: action === 'approve' ? 'approved' : 'rejected', decision: { by: 'session', session: 'sess0001', at: Date.now() / 1000 } },
    })
  })
  return calls
}

async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)
}

test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })
test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test('renders minimal Verification baseline changed card with View changes, Approve and Reject and borderless buttons', async ({ page }) => {
  let release
  const hold = new Promise((resolve) => { release = resolve })
  const calls = await stubBaselineApprovals(page, [baselineRecord()], { hold })
  await openInbox(page)

  await expect(card(page)).toHaveCount(1)
  await expect(card(page).getByTestId('verification-baseline-title')).toHaveText('Verification baseline changed')
  await expect(card(page).locator('.chip')).toHaveCount(0)
  await expect(card(page).getByTestId('verification-baseline-changes')).toHaveCount(0)

  // View changes 를 누르면 사람이 읽는 버전 표시와 변경 파일 · 범주가 펼쳐진다(원시 해시 문자열은 노출하지 않는다)
  const viewBtn = card(page).getByTestId('verification-baseline-view-changes')
  await expect(viewBtn).toHaveText('View changes')
  await viewBtn.click()
  await expect(viewBtn).toHaveText('Hide changes')
  const panel = card(page).getByTestId('verification-baseline-changes')
  await expect(panel).toBeVisible()
  await expect(panel.getByTestId('verification-baseline-context')).toHaveText('verify_team · run_root_01')
  await expect(panel.getByTestId('verification-baseline-version')).toHaveText('Version 1 → 2')
  await expect(panel).not.toContainText('111111111111')
  await expect(panel).not.toContainText('222222222222')
  await expect(card(page).getByTestId('verification-baseline-change-item')).toHaveCount(3)
  await expect(card(page).getByTestId('verification-baseline-change-node').first()).toHaveText('coder')
  await expect(card(page).getByTestId('verification-baseline-change-path').nth(0)).toHaveText('tests/test_app.py')
  await expect(card(page).getByTestId('verification-baseline-change-path').nth(1)).toHaveText('tests/fixtures/cases.json')
  await expect(card(page).getByTestId('verification-baseline-change-path').nth(2)).toHaveText('pytest.ini')

  // Approve · Reject · View changes 모두 테두리 없는 공용 단추다(투명 테두리 또는 채움 면과 같은 색)
  for (const tid of ['verification-baseline-approve', 'verification-baseline-reject', 'verification-baseline-view-changes']) {
    const style = await card(page).getByTestId(tid).evaluate((el) => {
      const cs = getComputedStyle(el)
      return { borderColor: cs.borderTopColor, backgroundColor: cs.backgroundColor, borderWidth: cs.borderTopWidth }
    })
    expect(style.borderWidth === '0px' || style.borderColor === 'rgba(0, 0, 0, 0)' || style.borderColor === style.backgroundColor).toBeTruthy()
  }

  // Approve 전송 및 이중 클릭 잠금
  await card(page).getByTestId('verification-baseline-approve').dblclick()
  await expect(card(page).getByTestId('verification-baseline-approve')).toHaveText('Approving…')
  await expect(card(page).getByTestId('verification-baseline-approve')).toBeDisabled()
  await expect(card(page).getByTestId('verification-baseline-reject')).toBeDisabled()
  release()
  await expect(card(page)).toHaveCount(0)
  expect(calls.approve).toEqual([{ id: 'vba_' + BINDING, body: { binding: BINDING } }])
  expect(calls.reject).toEqual([])
})

test('Reject sends binding and surfaces stale server error without hiding card', async ({ page }) => {
  const calls = await stubBaselineApprovals(page, [baselineRecord()], {
    answer: () => ({ status: 409, json: { detail: { reason: 'stale', message: 'The verification baseline approval no longer matches the current request' } } }),
  })
  await openInbox(page)

  await card(page).getByTestId('verification-baseline-reject').click()
  await expect(card(page).getByTestId('verification-baseline-error')).toContainText('no longer matches')
  await expect(card(page)).toHaveCount(1)
  expect(calls.reject).toEqual([{ id: 'vba_' + BINDING, body: { binding: BINDING } }])
})
