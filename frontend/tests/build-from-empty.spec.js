// 빈 설치에서 Build 를 끝까지(출하 프리셋 · 패턴 없이, 2026-10-11) — 팀을 화면에서 만들고, 에이전트 노드 셋을 놓고, 손잡이를 끌어
// 엣지로 잇고, 엣지를 두 길(Delete 키 · 인스펙터의 휴지통)로 지우고, 저장 · 새로 고침 · Build 홈에서 다시 열기, 실행, Runs 에서 노드마다의
// 결과와 최종 산출물까지 본다. 최종 노드는 손으로 고르지 않는다 — 최종 노드에서 사슬을 이으면 최종이 사슬 끝으로 따라간다.
//
// 판 둘 — 표지가 없으면 skip 한다. 둘 다 주거나 URL 이 상주 포트(5173 · 8000)를 가리키면 global-setup.js 가 아무 요청 전에 멈춘다.
//   · mock — NABLA_MOCK_E2E=1. 격리 mock 인스턴스(preview.ps1 -Mock)에서 돈다. 모델 호출이 없고 노드의 답은 MockAdapter 의 글
//     (`[<모델 id>] <노드 id> prose answer (call#N).`)이라 노드마다의 결과를 글로 맞춘다. 도는 동안의 검사(타일 running · Stop)는
//     노드마다 NABLA_MOCK_DELAY 초(preview.ps1 은 0.4)를 자는 mock 에 기댄다 — 0 으로 띄우면 run 이 그 검사보다 먼저 끝날 수 있다.
//   · real — NABLA_E2E_REAL=1. 실제 에이전트를 부른다(구독 쿼터를 쓴다). 실어댑터 인스턴스를 임시 데이터 뿌리로 띄워 손으로만 돌린다 —
//     CI 에는 없다(playwright.config.js 가 이 판에서는 이 파일 하나만 돈다). 노드마다 화면에서 지시문을 짧게 바꾸고, 세부 모델 · 강도를
//     싼 것으로, 전송로를 Headless 로 고른다(데스크탑 에이전트의 기본 pty 는 신뢰 · 갱신 대화상자에서 멈출 수 있다). run 권한은 기본 Plan
//     (읽기 전용)이다. 답의 글은 보지 않고 구조만 본다 — 상태 · 노드 · 최종 노드 · 빈 답이 아님 · mock_run false.
//
// 돌리는 법 - mock: `python scripts/browser_tests.py build-from-empty.spec.js`.
// real — preview.ps1 에는 실어댑터 · 임시 뿌리 판이 없다. 워크트리의 registry/ · structures/ 를 임시 폴더에 복사하고(.env 는 복사하지
//   않는다 — 실 DB 에 색인되지 않게), 셸의 NABLA_* 를 비운 뒤 NABLA_ROOT=<그 폴더> · NABLA_CLI_HOME=<그 안> · NABLA_USAGE_POLL=0 ·
//   NABLA_ALLOWED_ORIGINS=<화면 출처> 로 워크트리에서 `python -m backend.serve --port <api> --nabla-names <그 이름들>` 를 띄운다
//   (serve 가 NABLA_API_BASE 를 자기 포트로 맞춘다). 화면은 NABLA_API_PROXY=http://127.0.0.1:<api> 로 띄운다. 그다음
//   NABLA_E2E_REAL=1 NABLA_BASE_URL=… NABLA_API_URL=… 로 같은 명령. 상속 모드라 이 기계의 CLI 설정 · 로그인(claude 는 서버가 물려받은
//   CLAUDE_CONFIG_DIR)이 그대로 쓰인다. 바꿀 수 있는 것:
//     NABLA_E2E_AGENTS          쓸 에이전트(우선순위 순, 기본 claude,codex,kimi) — 로스터에 있고(실모드는 모델이 가용한 것만) 고른다.
//                               셋보다 적으면 돌아가며 채운다(같은 에이전트의 둘째 노드 id 는 claude2).
//     NABLA_E2E_REAL_MODELS     세부 모델 · 강도, 예 claude=claude-sonnet-5-5:low,kimi=kimi-code/k3:low (아래 CHEAP 를 덮는다)
//     NABLA_E2E_REAL_PERMISSION run 권한 plan | edits | full (기본 plan — mock 판은 늘 plan)
// 로컬 API 토큰이 붙은 서버라면 두 판 모두 Playwright 쪽에도 그 인스턴스의 NABLA_ROOT(또는 NABLA_API_TOKEN)를 준다 — 인증 픽스처가
// 그 뿌리의 토큰을 읽는다. 상주의 토큰으로는 격리 인스턴스에 로그인되지 않는다.
//
// API 는 Playwright 의 request 픽스처로만 부른다(토큰 인증이 붙으면 config 의 extraHTTPHeaders 가 이 픽스처에 실린다 — Node 의 fetch 는
// 그것을 모른다). 만든 팀은 cleanup.js 로 걷는다. run 은 mock 에서 시험이 통과하면 지우고, 실패한 run 과 실모드의 run 은 멈추기만 하고
// 기록을 남긴다 — 실패는 원인을 Runs 에서 읽어야 하고, 실제 에이전트의 답은 다시 얻으려면 쿼터가 든다(임시 데이터 뿌리를 버리면 같이
// 사라진다). 남긴 run 의 id 는 콘솔에 적는다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { removeRun, removeTeam, stopRun } from './cleanup.js'
import { DEFAULT_ROLE_PROMPT } from '../src/lib/roles.js'
import { openAgentTeams, chooseNewWorkflow, teamAction } from './agentHub.js'
import { ONBOARDING_DONE } from './people.js'
import { UNTITLED_TEAM, answerTeamName, expectStudioSaved, expectStudioTeamId, nameStudioTeam, studioRoot, teamSwitcher, teamName } from './studio.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MODE = process.env.NABLA_E2E_REAL === '1' ? 'real' : process.env.NABLA_MOCK_E2E === '1' ? 'mock' : null
const REAL = MODE === 'real'
const AGENTS = (process.env.NABLA_E2E_AGENTS || 'claude,codex,kimi').split(',').map((s) => s.trim()).filter(Boolean)
// 실모드의 싼 조합 — 에이전트마다 후보를 앞에서부터 보고 인스펙터의 Model 칸에 있는 첫 후보를 고른다(세부 모델 목록은 카탈로그에
// 이 기계의 발견 결과가 얹힌 것이라 계정 · 날짜마다 다르다 — 2026-10-11 이 기계의 Claude 목록에는 haiku-4-5 가 없고 haiku-5-5 가 있었다).
// 후보는 작은 모델 · 낮은 강도뿐이고 과금 표시(billing_notes)가 붙은 세부 모델은 넣지 않는다. 후보가 하나도 없으면 비싼 모델로 넘어가지
// 않고 그 이름을 대며 멈춘다 — NABLA_E2E_REAL_MODELS 로 하나를 정해 준다.
const CHEAP = {
  claude: ['claude-haiku-5-5:low', 'claude-haiku-4-5:low'],
  codex: ['gpt-5.6-luna:low', 'gpt-5.6-terra:low'],
  kimi: ['kimi-code/k3:low'],
}
const REAL_PROMPT = 'Answer the task in one short sentence. Do not use tools and do not read or write files.'
// run 권한 — 두 판 모두 기본 Plan(읽기 전용)이다. 무인 시험이 쓰기 권한으로 돌 까닭이 없다. 승인 기본은 Off(track only)라 시작 카드를 누르지 않는다.
// auto/all 을 명시한 실모드에서만 allowNodeStarts 가 노드 시작 허락을 처리한다.
// 시트의 기본값(Full)은 바꾸기 전에 따로 확인한다.
const RUN_PERMISSION = (REAL && process.env.NABLA_E2E_REAL_PERMISSION) || 'plan'
const TASK = REAL ? 'Name one primary color.' : 'smoke: build from an empty canvas'
const RUN_TIMEOUT = REAL ? 15 * 60_000 : 60_000

const createdTeams = []
const createdRuns = []

// 탭은 언마운트되지 않고 숨는다 — 숨은 탭의 캔버스 · testid 가 DOM 에 남아 있으므로 보이는 것만 고른다
const vis = (loc) => loc.filter({ visible: true })
const esc = (s) => String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
// 엣지는 보이는 캔버스 안에서 찾는다 — 엣지 <g> 자체에 visible 거르기를 걸면 안 된다: 같은 높이의 두 노드를 잇는 수평 엣지는 SVG
// 상자의 높이가 0 이라 Playwright 가 "보이지 않음" 으로 친다(화면에는 선이 있다). 숨은 탭의 캔버스는 래퍼째 숨어서 걸러진다.
const canvas = (page) => vis(page.locator('.react-flow'))
const edges = (page) => canvas(page).locator('.react-flow__edge')
const edgeOf = (page, from, to) => canvas(page).locator(`.react-flow__edge[aria-label="Edge from ${from} to ${to}"]`)
// Node 메뉴가 새 노드에 넣는 전송로 — 로스터 기본이 pty 인 데스크톱 에이전트라도 headless argv 가 측정돼 있으면 headless 다
// (pty 는 처음 보는 작업 폴더의 신뢰 대화상자에서 멈춘다 — StructureEditor 의 seedTransport). 측정 전 에이전트는 키가 없다(로스터 기본).
const seededTransport = (agent) => (agent.effective_transport === 'pty' && agent.engine?.headless ? 'headless' : undefined)
// 최종 노드 — 카드에는 화면 표지가 없고(D552) 화면 읽기 프로그램용 글(`node-final`)이 남는다
const finalMark = (page, id) => vis(page.locator(`.react-flow__node[data-id="${id}"] [data-testid="node-final"]`))
const mockOut = (id) => `${id} prose answer`
// 역할 제목이 없는 노드의 화면 이름 - lib/format.js humanizeId 와 같은 규칙(`claude2` -> `Claude2`). 엣지 인스펙터의 머리는 날 id 가 아니라 이 이름이다
const humanTitle = (id) => String(id).split('.').pop().replace('#', ' ').replace(/[_-]+/g, ' ').trim().replace(/\b\w/g, (c) => c.toUpperCase())
// 노드 패널의 Advanced 를 열어 Node ID 칸을 돌려준다 - 패널은 노드를 고를 때마다 새로 서므로 접혀 있다
async function nodeIdBox(page) {
  const insp = page.locator(INSPECTOR)
  const header = insp.getByRole('button', { name: /^Advanced/ })
  if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click()
  return insp.getByRole('textbox', { name: 'Node ID', exact: true })
}

// 실모드의 세부 모델 · 강도 후보 — CHEAP 위에 NABLA_E2E_REAL_MODELS(`id=세부모델[:강도]`, 쉼표로 — 준 에이전트는 그 하나만)를 얹는다
function realPicks() {
  const table = Object.fromEntries(Object.entries(CHEAP).map(([id, list]) => [id, [...list]]))
  for (const part of (process.env.NABLA_E2E_REAL_MODELS || '').split(',').map((s) => s.trim()).filter(Boolean)) {
    const at = part.indexOf('=')
    if (at > 0) table[part.slice(0, at).trim()] = [part.slice(at + 1).trim()]
  }
  return Object.fromEntries(Object.entries(table).map(([id, list]) => [id, list.map((v) => {
    const [submodel, effort = ''] = v.split(':')
    return { submodel, effort }
  })]))
}

// 쓸 에이전트 — 우선순위대로 로스터에 있는 것. 실모드는 모델이 가용한 것만(실행 전 점검과 같은 판정 — 모델 목록의 available)
async function chooseAgents(request) {
  const rosterRes = await request.get(`${API}/api/registry/roster`)
  expect(rosterRes.ok(), `GET /api/registry/roster — HTTP ${rosterRes.status()}`).toBeTruthy()
  const body = await rosterRes.json()
  const byId = Object.fromEntries((Array.isArray(body) ? body : (body?.agents || [])).map((a) => [a.id, a]))
  const models = REAL ? await (await request.get(`${API}/api/registry/models`)).json() : []
  const skipped = []
  const picked = AGENTS.filter((id) => {
    const agent = byId[id]
    if (!agent) { skipped.push(`${id}: not in the roster`); return false }
    if (!REAL) return true
    const model = models.find((m) => m.id === (agent.engine?.model_id || agent.id))
    if (!model || model.available === false) { skipped.push(`${id}: ${model?.availability_reason || 'model unavailable'}`); return false }
    return true
  }).map((id) => byId[id])
  return { picked, skipped }
}

// 캔버스를 맞춘다 — 노드를 더해도 화면은 다시 맞추지 않으므로(인스펙터가 열리고 닫힐 때만 맞춘다) 셋째 노드가 화면 밖에 있을 수 있다
async function fitView(page) {
  await vis(page.getByTestId('rf__controls')).getByRole('button', { name: 'Fit View', exact: true }).click()
}

// 상자가 멈출 때까지 — 인스펙터가 열리고 닫히면 ResizeObserver 가 다음 프레임에 화면을 다시 맞춘다
async function stableBox(loc) {
  let last = null
  for (let i = 0; i < 50; i++) {
    const box = await loc.boundingBox()
    if (box && last && ['x', 'y', 'width', 'height'].every((k) => Math.abs(box[k] - last[k]) < 0.5)) return box
    last = box
    await loc.page().waitForTimeout(100)
  }
  throw new Error(`the canvas did not settle around ${loc}`)
}

// 엣지를 잇는다 — 두 길이 따로 있다. 'drag' 는 출력 손잡이에서 입력 손잡이로 끄는 것(걸음을 나눈 마우스 이동 — 사용자가 잇는 주된 길)이고
// 반드시 끌기로 이어져야 한다: 한 번 다시 재고 끈 뒤에도 엣지가 없으면 실패한다(클릭으로 몰래 대신 이으면 끌기가 깨져도 시험이 초록이다).
// 'click' 은 두 손잡이를 차례로 누르는 것(connectOnClick — 키보드 · 정밀 입력 사용자의 길)이다.
async function connect(page, from, to, how = 'drag') {
  const edge = edgeOf(page, from, to)
  const src = vis(page.locator(`.react-flow__handle.source[data-nodeid="${from}"]`))
  const dst = vis(page.locator(`.react-flow__handle.target[data-nodeid="${to}"]`))
  if (how === 'click') {
    await fitView(page)
    await stableBox(src)
    await src.click()
    await dst.click()
    await expect(edge).toHaveCount(1)
  } else {
    for (let attempt = 1; ; attempt++) {
      await fitView(page)
      const a = await stableBox(src)
      const b = await stableBox(dst)
      const [sx, sy, tx, ty] = [a.x + a.width / 2, a.y + a.height / 2, b.x + b.width / 2, b.y + b.height / 2]
      await page.mouse.move(sx, sy)
      await page.mouse.down()
      await page.mouse.move(sx + 12, sy + 3, { steps: 3 })
      await page.mouse.move(tx, ty, { steps: 12 })
      await page.mouse.up()
      try {
        await expect(edge).toHaveCount(1, { timeout: 3000 })
        break
      } catch (e) {
        if (attempt >= 2) throw new Error(`dragging the handle of ${from} onto ${to} did not connect them (two tries)`, { cause: e })
      }
    }
  }
  test.info().annotations.push({ type: 'connect', description: `${from} → ${to} by ${how}` })
  // 끌어 이으면 새 엣지가 골라진 채 인스펙터에 뜬다. 클릭 잇기는 둘째 클릭이 대상 노드를 고르므로 인스펙터는 그 노드다
  if (how === 'drag') {
    const insp = page.locator(INSPECTOR)
    await expect(insp.getByRole('heading', { name: 'Edge', exact: true })).toBeVisible()
    await expect(insp).toContainText(`${humanTitle(from)} → ${humanTitle(to)}`)
  }
}

// 엣지를 고른다 — 경로 가운데를 누른다. 그 점의 맨 위 요소가 이 엣지가 아니면(다른 선 · 노드가 덮었다) 엣지에 클릭 이벤트를 보내고
// 포커스를 준다(키보드로 엣지에 닿은 것과 같은 자리 — 뒤의 Delete 키가 입력칸이 아니라 캔버스에서 눌리게).
async function selectEdge(page, from, to) {
  const g = edgeOf(page, from, to)
  await fitView(page)
  // 화면 맞추기가 끝날 때까지 — 엣지 상자는 수평이면 비어 있어 재지 못하므로 두 끝 노드의 상자로 잰다
  for (const id of [from, to]) await stableBox(vis(page.locator(`.react-flow__node[data-id="${id}"]`)))
  await expect(g).toHaveCount(1)
  const hit = await g.locator('path.react-flow__edge-path').evaluate((p, label) => {
    const q = p.getPointAtLength(p.getTotalLength() / 2)
    const m = p.getScreenCTM()
    const x = q.x * m.a + q.y * m.c + m.e
    const y = q.x * m.b + q.y * m.d + m.f
    const top = document.elementFromPoint(x, y)
    return { x, y, ours: top?.closest('.react-flow__edge')?.getAttribute('aria-label') === label }
  }, `Edge from ${from} to ${to}`)
  if (hit.ours) await page.mouse.click(hit.x, hit.y)
  else { await g.dispatchEvent('click'); await g.focus() }
  test.info().annotations.push({ type: 'select edge', description: `${from} → ${to} by ${hit.ours ? 'click' : 'event'}` })
  const insp = page.locator(INSPECTOR)
  await expect(insp.getByRole('heading', { name: 'Edge', exact: true })).toBeVisible()
  await expect(insp).toContainText(`${humanTitle(from)} → ${humanTitle(to)}`)
}

// 기본 Off에서는 바로 실행한다. 정책이 켜진 실모드에서는 브라우저 세션으로 Allow를 누른다. PIN은 없다.
async function allowNodeStarts(page, status) {
  let allowed = 0
  const card = vis(page.getByTestId('permission-card')).first()
  while (await status() === 'running') {
    if (!(await card.isVisible().catch(() => false))) { await page.waitForTimeout(300); continue }
    const id = await card.getAttribute('data-approval-id')
    await card.getByRole('button', { name: 'Allow', exact: true }).click()
    await expect(page.locator(`[data-testid="permission-card"][data-approval-id="${id}"]`)).toHaveCount(0, { timeout: 15000 })
    allowed += 1
  }
  return allowed
}

// Node 메뉴에서 에이전트 하나를 놓는다. 방금 놓은 노드가 골라진 채 인스펙터에 뜨고, 그 id 는 Advanced › Node ID 가 말한다
// (에이전트 id 에서 딴다 — 겹치면 숫자를 붙인다: claude, claude2)
async function addAgentNode(page, agentId, openMenu) {
  await openMenu()
  const menu = page.getByRole('dialog', { name: 'Add node' })
  await expect(menu).toBeVisible()
  await expect(menu.getByText('Orchestration patterns')).toHaveCount(0)
  await menu.locator(`[data-agent-id="${agentId}"]`).click()
  await expect(menu).toBeHidden()
  const name = await nodeIdBox(page)
  await expect(name).toHaveValue(new RegExp(`^${esc(agentId.replace(/[^A-Za-z0-9가-힣_\-]/g, '_'))}\\d*$`))
  return name.inputValue()
}

// 실모드 — 고른 노드의 지시문 · 세부 모델 · 강도 · 전송로를 화면에서 바꾼다. 셀렉트에 접근 이름이 없어 고를 값이 든 셀렉트로 찾는다
// (세부 모델 이름 · 강도 값 · 'pty' 는 인스펙터의 셀렉트 하나씩에만 있다 — 접힌 Advanced 안의 Model 과 Execution 묶음)
// 고른 후보를 돌려준다(저장된 문서를 그것과 맞춘다).
async function configureForReal(page, agentId, candidates) {
  const insp = page.locator(INSPECTOR)
  const selectWith = (value) => insp.locator('select').filter({ has: page.locator(`option[value="${value}"]`) })
  await insp.getByRole('textbox', { name: 'Instructions', exact: true }).fill(REAL_PROMPT)
  await nodeIdBox(page)                                  // Advanced 를 연다
  await expect(insp.locator('select').first()).toBeVisible()
  let pick = null
  for (const c of candidates) if (await selectWith(c.submodel).count() === 1) { pick = c; break }
  expect(pick, `the inspector offers none of ${candidates.map((c) => c.submodel).join(', ')} for '${agentId}' — set NABLA_E2E_REAL_MODELS`).toBeTruthy()
  const model = selectWith(pick.submodel)
  await model.selectOption(pick.submodel)
  if (pick.effort) {
    const effort = selectWith(pick.effort)
    await expect(effort, `'${pick.submodel}' takes no '${pick.effort}' effort here — set NABLA_E2E_REAL_MODELS`).toHaveCount(1)
    await effort.selectOption(pick.effort)
  }
  await selectWith('pty').selectOption('headless')
  return pick
}

test.describe('Build from an empty library — mock or real agents', () => {
  test.skip(!MODE, 'Presses Run — needs NABLA_MOCK_E2E=1 (isolated mock instance) or NABLA_E2E_REAL=1 (isolated real-agent instance).')

  test.afterEach(async ({ request }, testInfo) => {
    const passed = testInfo.status === testInfo.expectedStatus
    for (const id of createdRuns.splice(0)) {
      if (passed && !REAL) await removeRun(request, id)
      else {
        // 도는 중이면 여기서 멈춘다 — 시간 초과로 끝난 실모드 시험이 뒤에서 쿼터를 계속 쓰지 않게
        await stopRun(request, id)
        console.warn(`[cleanup] kept the run '${id}' (${passed ? 'real agents' : 'the test failed'}) — read it in Runs, then delete it there`)
      }
    }
    for (const id of createdTeams.splice(0)) await removeTeam(request, id)
    // 남은 허락 요청은 거절해 다음 스펙으로 새지 않게 한다(거절은 로그인한 누구나 할 수 있다)
    const pending = await (await request.get(`${API}/api/approvals`)).json().catch(() => [])
    for (const item of Array.isArray(pending) ? pending : []) await request.post(`${API}/api/approvals/${item.id}/deny`)
  })

  test('make a team on an empty canvas, wire three agents by dragging, save, reopen, run, and read every result in Runs', async ({ page, request }) => {
    test.setTimeout(REAL ? 25 * 60_000 : 180_000)
    test.info().annotations.push({ type: 'mode', description: MODE })

    await test.step('preflight: no presets or patterns, and the UI talks to the same backend', async () => {
      const rows = await (await request.get(`${API}/api/structures`)).json()
      expect(rows.filter((r) => r.source === 'preset').map((r) => r.meta.id)).toEqual([])
      expect((await request.get(`${API}/api/methods`)).status()).toBe(404)
      // 화면(vite 프록시)이 닿는 서버가 이 API 와 같은가 — 다르면(프록시가 상주로 붙었다) Run 이 엉뚱한 서버에서 돈다
      const viaUi = await (await request.get('/api/structures')).json()
      expect(viaUi.map((r) => r.meta.id).sort(), 'NABLA_BASE_URL proxies to a different backend than NABLA_API_URL')
        .toEqual(rows.map((r) => r.meta.id).sort())
    })

    const { picked, skipped } = await chooseAgents(request)
    if (skipped.length) test.info().annotations.push({ type: 'agents skipped', description: skipped.join('; ') })
    expect(picked.length, `no usable agent among ${AGENTS.join(', ')} — ${skipped.join('; ')}`).toBeGreaterThan(0)
    const slots = [0, 1, 2].map((i) => picked[i % picked.length])
    const picks = REAL ? realPicks() : {}
    if (REAL) {
      for (const agent of slots) {
        expect(picks[agent.id]?.length, `no cheap model is known for '${agent.id}' — set NABLA_E2E_REAL_MODELS (id=submodel:effort)`).toBeTruthy()
      }
    }
    const chosen = {}   // 실모드에서 노드마다 실제로 고른 세부 모델 · 강도(노드 id → {submodel, effort})

    const NAME = `E2E build ${Math.random().toString(36).slice(2, 8)}`
    let teamId
    await test.step('a new team opens a neutral empty canvas', async () => {
      await page.goto('/')
      await openAgentTeams(page)
      const home = page.getByTestId('team-list')
      await expect(home).toBeVisible()
      await expect(page.getByRole('button', { name: 'Templates' })).toHaveCount(0)
      // 머리줄 ⋯ 메뉴에서 팀을 가져오거나 Studio 를 연다
      await page.getByTestId('agents-more').click()
      await expect(page.getByRole('menuitem', { name: 'Import team…', exact: true })).toBeVisible()
      await page.keyboard.press('Escape')
      await chooseNewWorkflow(page)
      // 이름은 묻지 않는다(D532) - 첫 Save 가 묻는다
      await expect(page.getByTestId('ask-box')).toHaveCount(0)
      await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
      await teamSwitcher(page).click()                           // 아직 저장하지 않은 새 팀은 목록에서 `Unsaved` 가 붙는다
      await expect(studioRoot(page).locator('[role="option"][aria-selected="true"]')).toContainText('Unsaved')
      await page.keyboard.press('Escape')
      await expect(vis(page.getByTestId('empty-canvas'))).toContainText('Empty canvas')
      // 노드가 없으면 검증하지 않는다 — 빨간 오류도 툴바의 안내 글도 없고(빈 캔버스가 Add node 를 말한다), 저장할 것이 없으니 Save 는 서지 않고 Run 은 까닭을 단 채 꺼져 있다
      await expect(page.getByTestId('studio-toolbar')).not.toContainText('Add a node to start')
      await expect(page.getByTestId('issues-button')).toHaveCount(0)
      await expect(page.getByTestId('studio-save')).toHaveCount(0)
      const run = page.getByTestId('studio-run')
      await expect(run).toBeDisabled()
      await expect(run).toHaveAttribute('title', 'Add at least one node first')
    })

    const ids = []
    await test.step('three agent nodes from the Node menu (the first from the empty canvas)', async () => {
      for (const [i, agent] of slots.entries()) {
        const openMenu = i === 0
          ? () => vis(page.getByTestId('empty-canvas')).getByRole('button', { name: 'Add node', exact: true }).click()
          : () => page.getByTestId('studio-add').click()
        ids.push(await addAgentNode(page, agent.id, openMenu))
        if (i === 0) await expect(page.getByTestId('empty-canvas')).toHaveCount(0)
        if (REAL) chosen[ids[ids.length - 1]] = await configureForReal(page, agent.id, picks[agent.id])
      }
      if (REAL) {
        const line = ids.map((id) => `${id}=${chosen[id].submodel}:${chosen[id].effort}`).join(', ')
        test.info().annotations.push({ type: 'real picks', description: line })
        console.log(`[real picks] ${line}`)
      }
      expect(new Set(ids).size).toBe(3)
      await expect(vis(page.locator('.react-flow__node'))).toHaveCount(3)
      await expect(edges(page)).toHaveCount(0)
      // 처음 놓은 노드가 최종이다(빈 팀에 처음 놓은 노드의 규칙) — 아래에서 엣지를 이으면 사슬 끝으로 옮겨 간다
      await expect(finalMark(page, ids[0])).toHaveCount(1)
    })
    const [a, b, c] = ids

    await test.step('drag handles to connect a → b → c, click-connect a → c; the final node follows the chain', async () => {
      await connect(page, a, b)
      await expect(finalMark(page, b)).toHaveCount(1)
      await connect(page, b, c)
      await connect(page, a, c, 'click')
      await expect(edges(page)).toHaveCount(3)
      await expect(finalMark(page, c)).toHaveCount(1)
      for (const id of [a, b]) await expect(finalMark(page, id)).toHaveCount(0)
    })

    await test.step('delete a → c with the Delete key, undo, then delete it with the inspector button', async () => {
      const insp = page.locator(INSPECTOR)
      await selectEdge(page, a, c)
      await page.keyboard.press('Delete')
      await expect(edgeOf(page, a, c)).toHaveCount(0)
      await expect(edges(page)).toHaveCount(2)
      await expect(insp).toHaveCount(0)
      await page.getByRole('button', { name: 'Undo', exact: true }).click()
      await expect(edgeOf(page, a, c)).toHaveCount(1)
      await selectEdge(page, a, c)
      await insp.getByRole('button', { name: 'Delete edge', exact: true }).click()
      await expect(edgeOf(page, a, c)).toHaveCount(0)
      await expect(edges(page)).toHaveCount(2)
      await expect(insp).toHaveCount(0)
      await expect(finalMark(page, c)).toHaveCount(1)
      // a 는 여전히 진입이다 — 들어오는 선이 없다(캔버스의 진입 표지는 D552 에서 걷었다: 들어오는 선이 없는 왼쪽 끝 카드가 진입이다)
      await expect(canvas(page).locator(`.react-flow__edge[aria-label$=" to ${a}"]`)).toHaveCount(0)
      await expect(page.getByTestId('issues-button')).toHaveCount(0)        // 문제가 없으면 표시도 없다(옛 `No issues` 칸은 없어졌다)
    })

    await test.step('save, and the server holds what the canvas shows', async () => {
      const save = page.getByTestId('studio-save')
      await expect(save).toHaveAttribute('data-dirty', 'true')
      const posted = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST')
      await save.click()
      // 이름 없이 연 팀의 첫 Save 는 이름을 묻고, id 는 그 이름에서 나온다
      await answerTeamName(page, NAME)
      const res = await posted
      expect(res.ok(), await res.text()).toBeTruthy()
      teamId = (await res.json()).meta.id
      createdTeams.push(teamId)
      expect(teamId).toBe(NAME.toLowerCase().replace(/[^a-z0-9]+/g, '_'))
      await expectStudioTeamId(page, teamId)
      await expect(teamName(page)).toHaveText(NAME)
      await expectStudioSaved(page)
      const saved = await (await request.get(`${API}/api/structures/${teamId}`)).json()
      expect(saved.meta.name).toBe(NAME)
      expect(saved.graph.nodes.map((n) => n.id)).toEqual(ids)
      expect(saved.graph.nodes.map((n) => n.agent_ref)).toEqual(slots.map((s) => s.id))
      expect(saved.graph.edges.map((e) => `${e.from}>${e.to}`)).toEqual([`${a}>${b}`, `${b}>${c}`])
      expect(saved.graph.final_output).toBe(c)
      for (const [i, n] of saved.graph.nodes.entries()) {
        if (!REAL) {
          // 새 노드는 자리표시가 아니라 쓸모 있는 중립 지시문으로 시작하고, 측정된 데스크톱 에이전트는 headless 로 시작한다
          expect(n.role_prompt).toBe(DEFAULT_ROLE_PROMPT)
          expect(n.transport).toBe(seededTransport(slots[i]))
          continue
        }
        const pick = chosen[n.id]
        expect(n.role_prompt).toBe(REAL_PROMPT)
        expect(n.transport).toBe('headless')
        expect(n.model?.submodel).toBe(pick.submodel)
        if (pick.effort) expect(n.effort).toBe(pick.effort)
      }
      const listed = (await (await request.get(`${API}/api/structures`)).json()).find((r) => r.meta.id === teamId)
      expect(listed?.source).toBe('saved')
    })

    await test.step('reload the page and reopen the team from the Build home', async () => {
      // 저장한 뒤라 새로 고침이 묻지 않아야 한다 — 미저장 변경이 남았다면 브라우저의 떠나기 확인이 뜬다(그때도 멈추지 않게 받는다)
      const dialogs = []
      page.on('dialog', (d) => { dialogs.push(d.type()); d.accept().catch(() => {}) })
      await page.reload()
      expect(dialogs, 'reloading a saved team asked to leave — the save did not take everything').toEqual([])
      await openAgentTeams(page)
      const entry = page.getByTestId('team-list').getByTestId('team-row').filter({ hasText: NAME })
      await expect(entry).toHaveCount(1)
      await teamAction(page, NAME, 'Edit')
      await expectStudioTeamId(page, teamId)
      await expect(vis(page.locator('.react-flow__node'))).toHaveCount(3)
      await expect(edges(page)).toHaveCount(2)
      await expect(edgeOf(page, a, b)).toHaveCount(1)
      await expect(edgeOf(page, b, c)).toHaveCount(1)
      await expect(edgeOf(page, a, c)).toHaveCount(0)
      await expect(finalMark(page, c)).toHaveCount(1)
      await expectStudioSaved(page)
    })

    let runId
    await test.step('run the team and watch it finish on the canvas', async () => {
      const runButton = page.getByTestId('studio-run')
      await expect(runButton).toBeEnabled()
      await runButton.click()
      const sheet = page.getByTestId('run-sheet')
      await expect(sheet.getByRole('dialog', { name: 'Run team' })).toBeVisible()
      // policy.workspace 가 없는 새 팀은 임시 폴더에서 돈다 — 시트가 그렇게 말하고, Team settings 의 Working folder 로 가는 길은 그 옆 ⓘ 안에 있다
      await expect(sheet.getByText(/^Runs in a temporary folder/)).toBeVisible()
      await sheet.getByRole('textbox', { name: 'Task', exact: true }).fill(TASK)
      const permission = sheet.getByLabel('Permission', { exact: true })
      await expect(permission).toHaveValue('full')
      await permission.selectOption(RUN_PERMISSION)
      const created = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST', { timeout: 30000 })
      await sheet.getByRole('button', { name: 'Run', exact: true }).click()
      const res = await created
      const body = await res.json().catch(() => ({}))
      expect(res.ok(), `the run did not start: HTTP ${res.status()} ${JSON.stringify(body)}`).toBeTruthy()
      runId = body.run_id
      expect(runId).toBeTruthy()
      createdRuns.push(runId)
      await expect(sheet).toBeHidden()
      // 도는 동안 — 툴바의 Run 자리는 Stop 이고(시트가 닫히는 그 렌더에 선다), 첫 노드의 타일은 시작 허락을 기다리거나(waiting) 돈다(running)
      await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible()
      await expect(vis(page.locator('.react-flow__node [data-state="waiting"], .react-flow__node [data-state="running"]')).first())
        .toBeVisible({ timeout: 15000 })
      // 끝 — 허락 카드가 뜰 때마다 허락하며 서버 기록으로 기다린다(실모드는 분 단위). 실패하면 노드마다의 상태 · 오류를 말한다
      const status = async () => (await (await request.get(`${API}/api/runs/${runId}?since=100000000`)).json()).status
      const allowed = await allowNodeStarts(page, status)
      test.info().annotations.push({ type: 'node starts allowed', description: String(allowed) })
      await expect.poll(status, { timeout: RUN_TIMEOUT, intervals: [500, 1000, 2000, 5000] }).not.toBe('running')
      const done = await (await request.get(`${API}/api/runs/${runId}`)).json()
      const nodes = (done.node_executions || []).map((e) => ({ node: e.node, status: e.status, error: e.error || null }))
      expect(done.status, `the run ended ${done.status}: ${JSON.stringify(nodes)}`).toBe('completed')
      await expect(page.getByTestId('run-status')).toHaveText(/Completed/, { timeout: 30000 })
      await expect(runButton).toBeVisible()
      await expect(vis(page.locator('.react-flow__node [data-state="done"]'))).toHaveCount(3)
      await expect(page.getByTestId('build-progress')).toContainText('3/3 steps finished')
      await expect(page.getByText(/\d+ steps? done/)).toHaveCount(0)            // 끝난 요약은 띠의 단계 수 · 상태를 되풀이하지 않는다
      const finalCard = vis(page.getByTestId('run-final-output'))
      if (REAL) await expect(finalCard).toHaveText(/\S/)
      else await expect(finalCard).toContainText(mockOut(c))
      // 대화 보기 — 유효 전송로가 pty 인 노드가 있으면 Run 이 스스로 연다. Node 메뉴가 놓은 노드는 측정된 에이전트면 headless 라
      // (실모드는 화면에서도 Headless 를 고른다) 측정 전 에이전트가 섞였을 때만 열린다
      const views = vis(page.getByTestId('run-view'))
      const ptyDefault = !REAL && slots.some((s) => s.effective_transport === 'pty' && !seededTransport(s))
      await expect(views.getByTestId('run-view-sessions')).toHaveAttribute('aria-checked', ptyDefault ? 'true' : 'false')
      if (ptyDefault) {
        await views.getByTestId('run-view-canvas').click()
        await expect(vis(page.getByTestId('run-sessions'))).toHaveCount(0)
      }
      // 마지막 노드를 누르면 인스펙터 맨 위에 라이브 절 — 상태 칩은 Completed
      await vis(page.locator(`.react-flow__node[data-id="${c}"]`)).click()
      await expect(page.locator(INSPECTOR).getByTestId('live-section')).toContainText('Completed')
    })

    await test.step('open the run in Runs and read each node result and the final output', async () => {
      await vis(page.getByTestId('build-progress')).getByRole('button', { name: /Open in Runs/ }).click()
      const row = vis(page.locator(`[data-testid="run-row"][data-run-id="${runId}"]`))
      await expect(row.locator('.list-row')).toHaveAttribute('aria-current', 'true', { timeout: 15000 })
      await expect(row).toContainText(NAME)
      await expect(row).toContainText('Completed')
      // 팀 거름은 목록 머리의 ⋯(`Filter runs`) 안이다(D701) — 항목은 팀 이름이다
      await expect(page.getByTestId('builder-studio').getByTestId('team-switcher')).toHaveCount(1)
      await vis(page.getByTestId('runs-filter-menu')).click()
      await expect(page.getByTestId(`menu-team-${teamId}`)).toHaveText(NAME)
      await page.keyboard.press('Escape')
      await expect(vis(page.getByTestId('run-totals'))).toHaveAttribute('title', '3 calls')
      const timeline = vis(page.getByTestId('run-timeline'))
      const panel = vis(page.getByTestId('node-panel'))
      for (const id of ids) {
        await timeline.getByRole('button', { name: new RegExp(`^${esc(id)} · Completed`, 'i') }).click()
        const exec = panel.locator(`[data-testid="node-exec"][data-node-id="${id}"]`)
        await expect(exec).toHaveCount(1)
        const out = exec.getByTestId('node-exec-output')
        if (REAL) await expect(out).toHaveText(/\S/)
        else await expect(out).toContainText(mockOut(id))
      }
      const finalCard = vis(page.getByTestId('run-final-output'))
      if (REAL) await expect(finalCard).toHaveText(/\S/)
      else await expect(finalCard).toContainText(mockOut(c))
      await expect(vis(page.locator('.react-flow__node [data-state="done"]'))).toHaveCount(3)
    })

    await test.step('the server record agrees', async () => {
      const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
      expect(run.status).toBe('completed')
      expect(run.mock_run).toBe(!REAL)
      expect(run.query).toBe(TASK)
      expect(run.final_output_node).toBe(c)
      expect(run.structure.graph.edges.map((e) => `${e.from}>${e.to}`)).toEqual([`${a}>${b}`, `${b}>${c}`])
      const execs = run.node_executions || []
      expect(execs.map((e) => e.node).sort()).toEqual([...ids].sort())
      expect(execs.filter((e) => e.status !== 'ok').map((e) => `${e.node}: ${e.status} ${e.error || ''}`)).toEqual([])
      for (const e of execs) expect(String(e.output_raw || '').trim(), `${e.node} answered nothing`).not.toBe('')
      if (REAL) expect(String(run.final_output || '').trim()).not.toBe('')
      else expect(run.final_output).toContain(mockOut(c))
    })
  })
})

// 설치 직후처럼 로스터가 비었을 때 — Node 메뉴의 빈 Agents 절이 Agents 탭으로 가는 주 동작을 준다. 로스터는 이 페이지에서만 비우고,
// Agents 의 첫 방문이 부르는 자동 등록(adopt-all)도 가짜가 받는다 — 어느 인스턴스로 돌려도 그 데이터 뿌리를 바꾸지 않는다(팀도 저장하지
// 않는다). 그래서 표지 없이(상주에서도) 돈다. 온보딩 기록도 끝낸 사람으로 답한다 - 빈 로스터에서는 첫 실행 창(D740)이 캔버스를 가린다.
test('with no agents yet, the Node menu offers Open Agent Hub and it goes to Agent Hub', async ({ page }) => {
  await page.route('**/api/registry/roster', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: [] }) : route.continue()))
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({ json: { added: [], skipped: [], disabled_models: [], errors: [] } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  await page.goto('/')
  await openAgentTeams(page)
  await chooseNewWorkflow(page)
  await vis(page.getByTestId('empty-canvas')).getByRole('button', { name: 'Add node', exact: true }).click()
  const menu = page.getByRole('dialog', { name: 'Add node' })
  const none = menu.getByTestId('node-menu-no-agents')
  await expect(none).toContainText('No agents yet')
  await expect(menu.locator('[data-agent-id]')).toHaveCount(0)
  await none.getByRole('button', { name: 'Open Agent Hub', exact: true }).click()
  await expect(menu).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Agent Hub', exact: true })).toHaveAttribute('aria-current', 'page')
})

// 이름을 바꾼 직후 친 지시문이 저장 · 새로 고침 · 다시 열기를 지나도 그 노드에 남는가 — UI 시험(2026-10-11)에서 이름을 바꾸고 곧바로
// 지시문을 눌러 쳤더니 저장 · 새로 고침 뒤 서버에 새 이름과 옛 지시문이 남은 적이 있다(그때는 포커스를 잃는 순간 이름이 확정되며
// 인스펙터가 통째로 다시 그려졌다). 지금은 Advanced › Node ID 에서 Enter 가 이름을 확정한다. fill 이 아니라 사람처럼 눌러서 치고,
// 저장한 문서와 다시 연 화면 둘 다에서 본다. 팀 하나를 저장하고 끝에 지운다. Run 은 누르지 않으므로 표지 없이 돈다.
test('instructions typed right after renaming a node survive save, reload and reopen', async ({ page, request }) => {
  const NAME = `E2E rename ${Math.random().toString(36).slice(2, 8)}`
  const PROMPT = 'Write the first draft, then list what you are unsure about.'
  let teamId
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await chooseNewWorkflow(page)
    await nameStudioTeam(page, NAME)          // 이름을 먼저 지었으니 첫 Save 는 묻지 않는다 - id 는 그 Save 가 이름에서 짓는다
    await vis(page.getByTestId('empty-canvas')).getByRole('button', { name: 'Add node', exact: true }).click()
    await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude"]').click()
    const insp = page.locator(INSPECTOR)
    const nameBox = await nodeIdBox(page)
    await expect(nameBox).toHaveValue('claude')
    await nameBox.click()
    await page.keyboard.press('Control+A')
    await page.keyboard.type('writer')
    await page.keyboard.press('Enter')        // Enter 가 이름을 확정한다 - 포커스를 잃는 것만으로는 바뀌지 않는다
    const prompt = insp.getByRole('textbox', { name: 'Instructions', exact: true })
    await prompt.click()
    await page.keyboard.press('Control+A')
    await page.keyboard.type(PROMPT)
    await expect(vis(page.locator('.react-flow__node[data-id="writer"]'))).toHaveCount(1)
    await expect(prompt).toHaveValue(PROMPT)

    const posted = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST')
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    const res = await posted
    expect(res.ok(), await res.text()).toBeTruthy()
    teamId = (await res.json()).meta.id
    await expect(page.getByTestId('ask-box')).toHaveCount(0)
    const saved = await (await request.get(`${API}/api/structures/${teamId}`)).json()
    expect(saved.graph.nodes.map((n) => [n.id, n.role_prompt])).toEqual([['writer', PROMPT]])

    await page.reload()
    await openAgentTeams(page)
    await teamAction(page, NAME, 'Edit')
    await vis(page.locator('.react-flow__node[data-id="writer"]')).click()
    await expect(await nodeIdBox(page)).toHaveValue('writer')
    await expect(insp.getByRole('textbox', { name: 'Instructions', exact: true })).toHaveValue(PROMPT)
  } finally {
    if (teamId) await removeTeam(request, teamId)
  }
})
