// WP21 화면 - 방의 Worktrees 칸에 선 지우기 단추(ProjectWorktrees.jsx)와 Activity 의 `worktree.removed` 문구(lib/auditCopy.js).
//
// 서버의 지우기(`DELETE /api/worktrees/{id}`, backend/worktrees.py 의 remove_worktree)는 tests/model/test_worktree_remove.py 와 tests/surface/test_worktrees_api_cli.py 가
// 실제 임시 레포로 잰다. 여기서는 화면만 잰다 - 단추가 서는 줄(Nabla 가 만든 worktree 만), 확인 창이 보이는 폴더 · 브랜치, 서버의 거절 문장이 창 안에 그대로 서는지,
// 지운 뒤 목록을 다시 읽는지, 창을 닫아도 끝을 알리는지. 그래서 `/api/*` 전부를 route 로 지어내고(workspace.spec.js 와 같은 꼴) 진짜 백엔드로는 아무것도 나가지 않는다.
// 거절 문장은 서버의 문장 그대로다(worktrees.py 의 WorktreeError) - 화면은 그것을 바꾸지 않고 보여야 한다.
import { test, expect } from '@playwright/test'
import { pickTab, railItem } from './frame.js'
import { json, openApp, quietRoom, stubApi as stubEvery } from './people.js'

const ID = 'aaaaaaaaaaaaaaaa'
const WT = 'C:\\Users\\fixture\\wt'
const PROJECT = {
  project_id: ID, project_key: 'github.com/octo/alpha', name: 'alpha', remote: 'https://github.com/octo/alpha.git',
  clones: [{ path: 'C:\\Users\\fixture\\src\\alpha', repo_id: 'eeeeeeeeeeeeeeee' }],
  default_branch: null, hidden: false, github_status: true, autonomy: { stage: 'N1', paused: false },
}
// `GET /api/projects/{id}/worktrees` 의 줄 - Nabla 가 만든 것(managed), 폴더가 사라진 것, 브랜치 없는 것(detached), 다른 도구가 만든 것(external_)
const ROWS = () => [
  { worktree_id: 'w1', path: `${WT}\\fix-retry`, branch: 'fix/retry', managed: true, missing: false, state: 'active' },
  { worktree_id: 'w2', path: `${WT}\\gone`, branch: 'old', managed: true, missing: true, state: 'active' },
  { worktree_id: 'w3', path: `${WT}\\scratch`, branch: null, detached: true, managed: true, missing: false, state: 'active' },
  { worktree_id: 'external_1', path: `${WT}\\zeta`, branch: 'zeta', managed: false, missing: false, state: 'external' },
]
// 서버의 거절 문장(backend/worktrees.py 의 `_removal_plan` · `remove_worktree`)
const DIRTY = 'Worktree has uncommitted changes or untracked files; commit, move or delete them first'
const UNPUSHED = 'Worktree has commits that are not on a remote (2); push them first'
const IN_USE = 'Worktree is in use by a run, setup or removal; try again when it has finished'

/** `/api/*` 를 지어낸다. `state.remove(id)` 가 DELETE 의 답 `{ status, json }` 을 정한다(약속을 기다려도 된다). `calls` 는 보낸 지우기 id 와 목록 읽기 횟수다. */
async function stubApi(page, over = {}) {
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname
    const json = path === '/api/auth/status' ? { authenticated: true, via: 'session' }
      : path === '/api/settings' ? { theme: 'light' }
        : path === '/api/chat/sessions' ? { sessions: [] }
          : path === '/api/tasks' ? { tasks: [], run_requests: 0 }
            : path === '/api/usage' ? {} : []
    return route.fulfill({ json })
  })
  await page.route('**/api/tenancy?view=summary', (route) => route.fulfill({ json: {
    tenancy: 'ready', organization: { id: `org_${'a'.repeat(32)}`, name: 'Personal' },
    team_space: { id: `ws_${'b'.repeat(32)}`, name: 'Default' }, data_classes: [],
  } }))
  await page.route((url) => url.pathname === '/api/session-state', (route) => route.fulfill({ json: { sessions: {}, worktrees: {}, projects: {} } }))
  const state = { rows: ROWS(), remove: () => ({ status: 200, json: {} }), ...over }
  const calls = { removes: [], lists: 0 }
  await page.route((url) => url.pathname === '/api/projects' || url.pathname.startsWith('/api/projects/'), (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/projects') return route.fulfill({ json: [PROJECT] })
    if (url.pathname === `/api/projects/${ID}/room`) return Promise.resolve(quietRoom()(req)).then((answer) => route.fulfill(answer))
    if (req.method() === 'GET' && url.pathname === `/api/projects/${ID}/worktrees`) {
      calls.lists += 1
      return route.fulfill({ json: { worktrees: state.rows } })
    }
    return route.fulfill({ status: 404, json: { detail: 'Not Found' } })
  })
  await page.route((url) => url.pathname.startsWith('/api/worktrees/'), async (route) => {
    const req = route.request()
    if (req.method() !== 'DELETE') return route.fulfill({ status: 404, json: { detail: 'Not Found' } })
    const id = decodeURIComponent(new URL(req.url()).pathname.split('/').pop())
    calls.removes.push(id)
    const answer = await state.remove(id)
    // 서버처럼 지운 worktree 는 다음 목록 읽기에서 빠진다
    if (answer.status === 200) state.rows = state.rows.filter((row) => row.worktree_id !== id)
    return route.fulfill(answer)
  })
  return { state, calls }
}

// 거절은 서버의 409 와 같은 꼴이다 - `detail` 이 `{ message, worktree_id }` 다(worktrees_api.py 의 `_answer`)
const refuse = (message, id = 'w1') => ({ status: 409, json: { detail: { message, worktree_id: id } } })
const removed = (id, extra = {}) => ({ status: 200, json: {
  worktree_id: id, path: `${WT}\\fix-retry`, project_id: ID, repo_id: 'eeeeeeeeeeeeeeee', branch: 'fix/retry', detached: false,
  removed: true, branch_deleted: true, warnings: [], ...extra,
} })

async function openWorktrees(page) {
  await page.goto('/')
  const workspace = railItem(page, 'Workspace')
  await expect(workspace).toBeVisible({ timeout: 20_000 })
  await workspace.click()
  const view = page.getByTestId('project-view')
  await view.getByTestId('project-more').click()                                // Worktrees 는 방 머리의 ⋯ 가 여는 옆 칸이다(D766)
  await page.getByTestId('project-open-worktrees').click()
  await expect(view.getByTestId('worktrees-panel').getByTestId('project-worktree-row')).toHaveCount(5)
  return view
}

const removeButton = (view, name) => view.getByRole('button', { name: `Remove ${name}`, exact: true })

test('Remove stands only on worktrees Nabla created, and its window names the folder and the branch', async ({ page }) => {
  const { calls } = await stubApi(page)
  const view = await openWorktrees(page)
  const rows = view.getByTestId('project-worktree-row')
  // 줄 순서: Main checkout, 그다음 브랜치(없으면 폴더) 이름 순 - fix/retry · old · scratch · zeta
  await expect(rows.nth(0)).toHaveAttribute('data-main', 'true')
  await expect(rows.nth(0).getByTestId('project-worktree-remove')).toHaveCount(0)        // 등록된 클론은 지우지 않는다
  await expect(rows.nth(4)).toContainText('zeta')
  await expect(rows.nth(4).getByTestId('project-worktree-remove')).toHaveCount(0)        // 다른 도구가 만든 worktree 도
  await expect(view.getByTestId('project-worktree-remove')).toHaveCount(3)
  await expect(removeButton(view, 'fix/retry')).toHaveAttribute('title', 'Remove worktree and branch')
  await expect(removeButton(view, 'scratch')).toHaveAttribute('title', 'Remove worktree')

  // 브랜치가 있는 worktree - 폴더 이름과 브랜치를 보이고, 지우는 것과 남는 것을 한 줄로 말한다. Cancel 은 아무것도 보내지 않는다
  await removeButton(view, 'fix/retry').click()
  const dialog = page.getByTestId('worktree-remove-dialog')
  await expect(dialog).toBeVisible()
  await expect(dialog).toHaveAccessibleName('Remove worktree')
  await expect(dialog.getByTestId('worktree-remove-folder')).toHaveText('fix-retry')
  await expect(dialog.getByTestId('worktree-remove-branch')).toHaveText('fix/retry')
  await expect(dialog).toContainText('Deletes the folder with its ignored files and the local branch. The remote branch stays.')
  await expect(dialog.getByTestId('worktree-remove-confirm')).toHaveText('Remove worktree and branch')
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(dialog).toHaveCount(0)

  // 폴더가 이미 없는 worktree 도 지울 수 있다(서버가 기록과 브랜치를 걷는다). Esc 로 닫는다
  await removeButton(view, 'old').click()
  await expect(dialog.getByTestId('worktree-remove-folder')).toHaveText('gone')
  await expect(dialog.getByTestId('worktree-remove-branch')).toHaveText('old')
  await expect(dialog).toContainText('The folder is already gone. Deletes the local branch; the remote branch stays.')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(view.getByTestId('worktrees-panel')).toBeVisible()                        // Esc 는 창만 닫고 그 뒤의 옆 칸은 그대로다

  // 브랜치 없는(detached) worktree 는 브랜치를 지우지 않는다고 말한다
  await removeButton(view, 'scratch').click()
  await expect(dialog.getByTestId('worktree-remove-branch')).toHaveText('None (detached)')
  await expect(dialog).toContainText('Deletes the folder with its ignored files.')
  await expect(dialog.getByTestId('worktree-remove-confirm')).toHaveText('Remove worktree')
  await dialog.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  expect(calls.removes).toEqual([])
})

test('the server reason for a refusal stays in the window word for word, and a removal that goes through drops the row', async ({ page }) => {
  const answers = [refuse(DIRTY), refuse(UNPUSHED), refuse(IN_USE),
    removed('w1', { warnings: ['Kept the branch fix/retry: another checkout has it checked out'], branch_deleted: false })]
  const { calls } = await stubApi(page, { remove: () => answers.shift() })
  const view = await openWorktrees(page)
  const listsBefore = calls.lists
  await removeButton(view, 'fix/retry').click()
  const dialog = page.getByTestId('worktree-remove-dialog')
  const confirm = dialog.getByTestId('worktree-remove-confirm')
  const reason = dialog.getByTestId('worktree-remove-error')
  // 잃을 것이 있으면 서버가 거절하고 아무것도 바꾸지 않는다 - 창은 떠 있고 그 까닭을 그대로 보인다(변경 있음 · 밀지 않은 커밋 · 쓰는 중)
  for (const [n, text] of [[1, DIRTY], [2, UNPUSHED], [3, IN_USE]]) {
    await confirm.click()
    await expect(reason).toHaveText(text)
    await expect(reason).toHaveAttribute('role', 'alert')
    await expect(confirm).toBeEnabled()
    expect(calls.removes).toHaveLength(n)
  }
  await expect(view.getByTestId('project-worktree-row')).toHaveCount(5)
  expect(calls.lists).toBe(listsBefore)                                                  // 거절은 목록을 다시 읽지 않는다

  // 지울 수 있게 됐다 - 창이 닫히고 목록을 다시 읽어 그 줄이 빠지며, 서버의 경고(남긴 브랜치)를 목록 위 한 줄이 알린다
  await confirm.click()
  await expect(dialog).toHaveCount(0)
  await expect(view.getByTestId('project-worktree-row')).toHaveCount(4)
  await expect(removeButton(view, 'fix/retry')).toHaveCount(0)
  await expect(view.getByTestId('project-worktrees-notice'))
    .toHaveText('Removed fix/retry — Kept the branch fix/retry: another checkout has it checked out')
  await expect(view.getByTestId('project-worktrees-notice')).toHaveAttribute('role', 'status')
  expect(calls.removes).toEqual(['w1', 'w1', 'w1', 'w1'])
  expect(calls.lists).toBeGreaterThan(listsBefore)
})

test('a removal keeps going after its window is closed, and the list says how it ended', async ({ page }) => {
  let answer = null
  const held = new Promise((resolve) => { answer = resolve })
  const { calls } = await stubApi(page, { remove: () => held })
  const view = await openWorktrees(page)
  await removeButton(view, 'fix/retry').click()
  const dialog = page.getByTestId('worktree-remove-dialog')
  const confirm = dialog.getByTestId('worktree-remove-confirm')
  await confirm.click()
  // 큰 무시 폴더를 지우는 동안 - 단추는 기다리고 같은 줄의 단추도 다시 누를 수 없다
  await expect(confirm).toHaveText('Removing…')
  await expect(confirm).toBeDisabled()
  await expect(removeButton(view, 'fix/retry')).toBeDisabled()
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await expect(removeButton(view, 'fix/retry')).toBeDisabled()
  await expect(removeButton(view, 'fix/retry')).toHaveAttribute('title', 'Removing…')
  // 창을 닫은 뒤 서버가 거절했다 - 그 까닭은 목록 위의 한 줄이 서버의 문장 그대로 알리고, 줄은 남아 다시 지울 수 있다
  answer(refuse(DIRTY))
  const notice = view.getByTestId('project-worktrees-notice')
  await expect(notice).toHaveText(`Could not remove fix/retry — ${DIRTY}`)
  await expect(notice).toHaveAttribute('role', 'alert')
  await expect(removeButton(view, 'fix/retry')).toBeEnabled()
  await expect(view.getByTestId('project-worktree-row')).toHaveCount(5)
  expect(calls.removes).toEqual(['w1'])
})

// Activity 는 audit-activity.spec.js 의 가짜 꼴(people.js - 지어 둔 줄만 답하고 나머지는 404)로 연다. 감사 행의 `detail` 은 서버가 JSON 글로 바꿔 싣는다(audit.py 의 `_prepare_record`)
test('Activity names a worktree removal in words', async ({ page }) => {
  const items = [{ ts: new Date(Date.now() - 60_000).toISOString(), kind: 'worktree.removed', summary: 'Removed a project worktree',
    actor: { type: 'session', id: '3fa9c2d1' },
    detail: JSON.stringify({ worktree_id: 'w1', project_id: ID, detached: false, branch_deleted: true }) }]
  await stubEvery(page, { 'GET /api/auth/status': json({ authenticated: true, via: 'session' }), 'GET /api/audit': json({ items }),
    'GET /api/registry/roster': json([]), 'GET /api/registry/models': json([]) })
  await openApp(page)
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 사람이 없는 세션이라 계정 메뉴가 없다(D710)
  await page.getByRole('button', { name: 'Activity', exact: true }).click()
  const row = page.getByTestId('audit-activity').getByTestId('audit-row')
  await expect(row).toHaveCount(1)
  await expect(row).toHaveAttribute('data-kind', 'worktree.removed')                  // 서버의 열쇠는 그대로
  await expect(row).toContainText('Worktree removed')
})
