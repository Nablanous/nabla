// 에이전트의 앱 창 › ⋯ › Custom MCP(MK4, agent-apps-gallery PRD §3.1 · §5.1 · §6.1) - 명령(stdio) 또는 원격 주소(HTTP) 서버를 직접 더한다.
// 창은 연 에이전트 하나에만 더한다(D517 결정 7 - 고르는 목록이 없다). 이 스펙이 지키는 핵심은 값이다:
// 비밀인지 고르는 칸이 없고 설정 값(명령 · 인자 · env 값 · URL · 머리 값)은 모두 가린 비제어 칸이다. 그 값은 직렬화한 DOM(속성 포함) · 두 저장소 · 주소 ·
// 다시 읽은 GET 응답 어디에도 없고, 제출 순간의 요청 본문 `custom.server` 로만 서버에 간다(서버가 정의 전체를 키링에 두고 기록에는 요약만 남긴다).
// 시험의 값은 토큰 무늬가 없는 불투명한 가짜이고 이름도 비밀처럼 보이지 않는다 - 무늬 판정이 아니라 칸의 꼴이 값을 지킨다는 것을 재려는 것이다.
// 서버는 apps-fixtures 의 스텁이라 키링에 아무것도 쓰지 않고, 정의에 모르는 칸(옛 `secret_env` 따위)이 오면 400 으로 거절한다.
import { test, expect } from './nablaTest.js'
import { AGENTS, SHELL_WARNING, conn, openAgentApps, pick, stubApps, writes } from './apps-fixtures.js'

const OPAQUE = {
  command: '/srv/opaque-cmd-3391/wiki-mcp',
  arg: '--profile=opaque-arg-9120',
  env: 'opaque-env-4408',
  url: 'https://hooks.example.test/mcp/opaque-path-5523?k=opaque-query-6617',
  session: 'zq9-opaque-session-7731',
  basic: 'Basic dGVzdDpzeW50aGV0aWM=',                // 합성 Basic 머리(`test:synthetic`)
}
// 찾는 바늘 - 값마다 고유한 조각이고 직렬화 · 주소에서 모양이 바뀌지 않는 글자만 든다
const NEEDLES = ['opaque-cmd-3391', 'opaque-arg-9120', 'opaque-env-4408', 'opaque-path-5523', 'opaque-query-6617', 'zq9-opaque-session-7731', 'dGVzdDpzeW50aGV0aWM']

const rowsOf = (form, kind) => form.getByTestId(`custom-${kind}-row`)
const transport = (form, name) => form.getByTestId('custom-transport').getByRole('radio', { name }).click()

const openCustom = (page) => pick(page, 'agent-apps-menu', 'agent-apps-custom')
async function openForm(page, agent = 'claude') {
  await openAgentApps(page, agent)
  await openCustom(page)
  const form = page.getByTestId('custom-mcp-form')
  await expect(form).toBeVisible()
  return form
}

// 값이 샐 수 있는 자리 넷: 직렬화한 DOM(칸의 value 속성 포함) · localStorage · sessionStorage · 주소. 찾은 것을 `자리: 바늘` 로 돌려준다 - 비어야 한다
async function leaks(page) {
  const places = await page.evaluate(() => ({
    dom: document.documentElement.outerHTML,
    local: JSON.stringify(Object.entries(localStorage)),
    session: JSON.stringify(Object.entries(sessionStorage)),
    url: location.href,
  }))
  return Object.entries(places).flatMap(([where, text]) => NEEDLES.filter((n) => text.includes(n)).map((n) => `${where}: ${n}`))
}

// 서버에서 다시 읽은 에이전트 목록의 원문(스텁이 답한다)
const reread = (page) => page.evaluate(async () => (await fetch('/api/apps/agents')).text())

// 창 안의 입력 칸 - 태그 · type · 이름(aria-label, 이어진 label, 감싼 label 의 글) · value 속성 · 자동 완성 속성
const controls = (form) => form.evaluate((box) => [...box.querySelectorAll('input, textarea, select')].map((el) => ({
  tag: el.tagName.toLowerCase(),
  type: el.getAttribute('type') || 'text',
  name: el.getAttribute('aria-label') || (el.id && box.querySelector(`label[for="${CSS.escape(el.id)}"]`)?.textContent.trim()) || el.closest('label')?.textContent.trim() || '',
  value: el.getAttribute('value'),
  guard: [el.getAttribute('autocomplete'), el.getAttribute('spellcheck'), el.getAttribute('data-lpignore'), el.hasAttribute('data-1p-ignore')].join(' '),
})))

// 더하는 자리는 연 에이전트 하나라 고를 것이 없다 - `Add to <에이전트>` 를 누른다
const add = (form) => form.getByTestId('custom-confirm').click()

test('there is no secrecy chooser: every value field is a masked input, there is no text area, and typing never writes a value attribute', async ({ page }) => {
  await stubApps(page)
  const form = await openForm(page)
  await expect(form.getByRole('checkbox', { name: /secret/i, includeHidden: true })).toHaveCount(0)
  expect(await form.evaluate((box) => box.textContent)).not.toMatch(/secret/i)

  const typed = {
    Command: 'cmd-typed', 'Argument 1': 'arg-one', 'Argument 2': 'arg-two', 'Variable 1 value': 'env-one', 'Variable 2 value': 'env-two',
    URL: 'https://typed.example.test/mcp', 'Header 1 value': 'hdr-one', 'Header 2 value': 'hdr-two',
  }
  await form.getByRole('button', { name: 'Add argument' }).click()
  await form.getByRole('button', { name: 'Add variable' }).click()
  for (const label of ['Command', 'Argument 1', 'Argument 2', 'Variable 1 value', 'Variable 2 value']) await form.getByLabel(label, { exact: true }).fill(typed[label])
  await rowsOf(form, 'env').nth(0).getByLabel('Variable 1 name').fill('REGION')
  await transport(form, 'HTTP')
  await form.getByRole('button', { name: 'Add header' }).click()
  for (const label of ['URL', 'Header 1 value', 'Header 2 value']) await form.getByLabel(label, { exact: true }).fill(typed[label])
  await rowsOf(form, 'header').nth(0).getByLabel('Header 1 name').fill('X-Team')

  const all = await controls(form)
  expect(all.filter((c) => c.tag !== 'input')).toEqual([])                                   // 글 상자가 없다 - 인자도 칸 하나에 하나다
  const masked = all.filter((c) => c.type === 'password')
  expect(masked.map((c) => c.name).sort()).toEqual(Object.keys(typed).sort())
  // 보이는 칸은 앱 이름 · 설명 · env 이름 · 머리 이름뿐이다(나머지는 에이전트 고르기 상자)
  const plain = all.filter((c) => c.type !== 'password' && c.type !== 'checkbox').map((c) => c.name)
  expect(plain.filter((n) => !/^(?:Name|Description \(optional\)|Variable \d+ name|Header \d+ name)$/.test(n))).toEqual([])
  expect(all.filter((c) => c.type === 'checkbox' && /secret/i.test(c.name))).toEqual([])
  // 가린 칸은 쓴 뒤에도 value 속성이 없고, 자동 완성 · 비밀번호 관리자를 막는 속성을 단다
  expect(masked.filter((c) => c.value !== null).map((c) => c.name)).toEqual([])
  expect([...new Set(masked.map((c) => c.guard))]).toEqual(['new-password false true true'])
  for (const label of Object.keys(typed)) expect(await form.getByLabel(label, { exact: true }).getAttribute('value'), label).toBeNull()
})

test('the scan is not blind: a value planted in each place is reported, and a controlled field would show up in the DOM', async ({ page }) => {
  await stubApps(page)
  const form = await openForm(page)
  expect(await leaks(page)).toEqual([])
  const needle = NEEDLES[0]
  await page.evaluate((s) => {
    const el = document.createElement('input')
    el.id = 'planted-leak'
    el.setAttribute('value', s)
    document.body.append(el)
    localStorage.setItem('planted-leak', s)
    sessionStorage.setItem('planted-leak', s)
    history.replaceState(history.state, '', `${location.pathname}${location.search}#${s}`)
  }, needle)
  expect(await leaks(page)).toEqual([`dom: ${needle}`, `local: ${needle}`, `session: ${needle}`, `url: ${needle}`])
  await page.evaluate(() => {
    document.getElementById('planted-leak').remove()
    localStorage.removeItem('planted-leak')
    sessionStorage.removeItem('planted-leak')
    history.replaceState(history.state, '', `${location.pathname}${location.search}`)
  })
  expect(await leaks(page)).toEqual([])

  // 제어 칸(앱 이름)에 쓴 글은 React 가 value 속성에도 맞춰 써서 DOM 에 보인다 - 값 칸이 제어 칸으로 돌아가면 이 스캔이 잡는다
  await form.getByLabel('Name', { exact: true }).fill(`Wiki ${needle}`)
  expect(await leaks(page)).toEqual([`dom: ${needle}`])
  // 같은 글을 가린 칸에 쓰면 DOM 에 없다
  await form.getByLabel('Name', { exact: true }).fill('Wiki')
  await form.getByLabel('Command', { exact: true }).fill(needle)
  expect(await leaks(page)).toEqual([])
})

test('a command server: an opaque command, argument and env value go only into the request body, never onto the page, storage, address or record', async ({ page }) => {
  const state = await stubApps(page)
  const form = await openForm(page)
  await form.getByLabel('Name', { exact: true }).fill('Wiki tools')
  await form.getByLabel('Description').fill('Team wiki search')
  await form.getByLabel('Command', { exact: true }).fill(OPAQUE.command)
  await form.getByLabel('Argument 1', { exact: true }).fill(OPAQUE.arg)
  // 비워 둔 인자는 본문에 실리지 않는다
  await form.getByRole('button', { name: 'Add argument' }).click()
  await form.getByRole('button', { name: 'Add argument' }).click()
  await form.getByLabel('Argument 3', { exact: true }).fill('serve')
  const env = rowsOf(form, 'env')
  await env.nth(0).getByLabel('Variable 1 name').fill('WIKI_REGION')
  await env.nth(0).getByLabel('Variable 1 value').fill(OPAQUE.env)
  expect(await leaks(page)).toEqual([])

  await add(form)
  await expect(form).toHaveCount(0)
  // 더한 뒤에는 이 에이전트의 Apps 목록 끝 `Custom` 구역에 선다 - 값은 어디에도 없다
  await expect(page.getByTestId('agent-apps-section-custom')).toContainText('Custom')
  const added = page.getByTestId('agent-apps-section-custom').getByTestId('installed-row-claude-custom-wiki-tools')
  await expect(added).toContainText('Wiki tools')
  await expect(added.getByTestId('installed-state')).toHaveText('Connected')

  const post = writes(state).find((c) => c.path === '/api/apps/connections')
  expect(post.body).toEqual({
    app: 'custom-wiki-tools', agents: ['claude'],
    custom: { name: 'Wiki tools', description: 'Team wiki search', server: { transport: 'stdio', command: OPAQUE.command, args: [OPAQUE.arg, 'serve'], env: { WIKI_REGION: OPAQUE.env } } },
  })
  expect(JSON.stringify(post.body)).not.toMatch(/secret/i)
  expect(await leaks(page)).toEqual([])
  const record = await reread(page)
  expect(record).toContain('"app":"custom-wiki-tools"')                                      // 다시 읽은 것이 비지 않았다
  expect(NEEDLES.filter((n) => record.includes(n))).toEqual([])
  // 기록에는 서버가 지은 요약만 있다 - 실행 파일 이름 · 개수(PRD §5.1)
  expect(JSON.parse(record).agents.find((a) => a.agent_id === 'claude').connections.find((c) => c.app === 'custom-wiki-tools').server)
    .toEqual({ transport: 'stdio', program: 'wiki-mcp', arg_count: 2, env_count: 1, may_download: false })
})

test('an HTTP server: an opaque session header, a Basic header and a URL with a secret path and query go only into the request body', async ({ page }) => {
  const state = await stubApps(page)
  const form = await openForm(page)
  await form.getByLabel('Name', { exact: true }).fill('Docs hook')
  await transport(form, 'HTTP')
  await expect(form.getByTestId('custom-stdio')).toBeHidden()
  await form.getByLabel('URL', { exact: true }).fill(OPAQUE.url)
  const headers = rowsOf(form, 'header')
  await headers.nth(0).getByLabel('Header 1 name').fill('X-Session')
  await headers.nth(0).getByLabel('Header 1 value').fill(OPAQUE.session)
  await form.getByRole('button', { name: 'Add header' }).click()
  await headers.nth(1).getByLabel('Header 2 name').fill('Authorization')
  await headers.nth(1).getByLabel('Header 2 value').fill(OPAQUE.basic)
  // 이름이 비밀처럼 보이든 아니든 막는 문구가 없다 - 값은 모두 같은 길로 간다
  await expect(form.getByTestId('custom-http').getByRole('alert')).toHaveCount(0)
  expect(await leaks(page)).toEqual([])

  await add(form)
  await expect(form).toHaveCount(0)
  const added = page.getByTestId('installed-row-claude-custom-docs-hook')
  await expect(added).toContainText('Docs hook')

  const post = writes(state).find((c) => c.path === '/api/apps/connections')
  expect(post.body).toEqual({
    app: 'custom-docs-hook', agents: ['claude'],
    custom: { name: 'Docs hook', server: { transport: 'http', url: OPAQUE.url, headers: { 'X-Session': OPAQUE.session, Authorization: OPAQUE.basic } } },
  })
  expect(JSON.stringify(post.body)).not.toMatch(/secret/i)
  expect(await leaks(page)).toEqual([])
  const record = await reread(page)
  expect(record).toContain('"app":"custom-docs-hook"')
  expect(NEEDLES.filter((n) => record.includes(n))).toEqual([])
  expect(JSON.parse(record).agents.find((a) => a.agent_id === 'claude').connections.find((c) => c.app === 'custom-docs-hook').server)
    .toEqual({ transport: 'http', host: 'hooks.example.test', header_count: 2 })
})

test('Cancel and Esc drop every typed value: nothing stays on the page, in storage or in the address, and the form opens empty', async ({ page }) => {
  const state = await stubApps(page)
  const form = await openForm(page)
  await form.getByLabel('Name', { exact: true }).fill('Throwaway')
  await form.getByLabel('Command', { exact: true }).fill(OPAQUE.command)
  await form.getByLabel('Argument 1', { exact: true }).fill(OPAQUE.arg)
  await rowsOf(form, 'env').nth(0).getByLabel('Variable 1 name').fill('WIKI_REGION')
  await rowsOf(form, 'env').nth(0).getByLabel('Variable 1 value').fill(OPAQUE.env)
  await transport(form, 'HTTP')
  await form.getByLabel('URL', { exact: true }).fill(OPAQUE.url)
  await rowsOf(form, 'header').nth(0).getByLabel('Header 1 name').fill('X-Session')
  await rowsOf(form, 'header').nth(0).getByLabel('Header 1 value').fill(OPAQUE.session)
  expect(await leaks(page)).toEqual([])
  await form.getByRole('button', { name: 'Cancel' }).click()
  await expect(form).toHaveCount(0)
  expect(await leaks(page)).toEqual([])
  expect(writes(state)).toEqual([])

  await openCustom(page)
  const again = page.getByTestId('custom-mcp-form')
  await expect(again.getByTestId('custom-transport').getByRole('radio', { name: 'Command' })).toHaveAttribute('aria-checked', 'true')
  await expect(again.getByLabel('Name', { exact: true })).toHaveValue('')
  for (const label of ['Command', 'Argument 1', 'Variable 1 name', 'Variable 1 value', 'URL', 'Header 1 name', 'Header 1 value']) {
    await expect(again.getByLabel(label, { exact: true }), label).toHaveValue('')
  }
  // Esc 도 같은 길이다
  await again.getByLabel('Command', { exact: true }).fill(OPAQUE.command)
  await page.keyboard.press('Escape')
  await expect(again).toHaveCount(0)
  expect(await leaks(page)).toEqual([])
  await openCustom(page)
  await expect(page.getByTestId('custom-mcp-form').getByLabel('Command', { exact: true })).toHaveValue('')
})

test('switching Command, HTTP and back keeps what was typed, and only the chosen connection is checked and sent', async ({ page }) => {
  const state = await stubApps(page)
  const form = await openForm(page)
  await form.getByLabel('Name', { exact: true }).fill('Wiki')
  await form.getByLabel('Command', { exact: true }).fill('wiki-mcp')
  await form.getByLabel('Argument 1', { exact: true }).fill('serve')
  await form.getByRole('button', { name: 'Add argument' }).click()
  await form.getByLabel('Argument 2', { exact: true }).fill('drop-me')
  await form.getByRole('button', { name: 'Add argument' }).click()
  await form.getByLabel('Argument 3', { exact: true }).fill('--quiet')
  // 줄을 지우면 그 칸과 값이 같이 사라진다
  await form.getByRole('button', { name: 'Remove argument 2' }).click()
  await expect(rowsOf(form, 'arg')).toHaveCount(2)
  await rowsOf(form, 'env').nth(0).getByLabel('Variable 1 name').fill('LOG_LEVEL')
  await rowsOf(form, 'env').nth(0).getByLabel('Variable 1 value').fill('debug')

  await transport(form, 'HTTP')
  await expect(form.getByTestId('custom-stdio')).toBeHidden()
  // HTTP 쪽에 쓴 잘못된 글은 고르지 않은 쪽이 되면 점검도 전송도 하지 않는다
  await form.getByLabel('URL', { exact: true }).fill('not a url')
  await rowsOf(form, 'header').nth(0).getByLabel('Header 1 name').fill('Bad Name')
  await transport(form, 'Command')
  await expect(form.getByTestId('custom-http')).toBeHidden()
  await expect(form.getByLabel('URL', { exact: true })).toHaveValue('not a url')

  await add(form)
  await expect(form).toHaveCount(0)
  expect(writes(state)[0].body.custom.server).toEqual({ transport: 'stdio', command: 'wiki-mcp', args: ['serve', '--quiet'], env: { LOG_LEVEL: 'debug' } })
})

test('value problems show once Add is pressed: a name without a value, a value without a name, and the URL rules', async ({ page }) => {
  const state = await stubApps(page)
  const form = await openForm(page)
  await form.getByLabel('Name', { exact: true }).fill('Wiki')
  await form.getByLabel('Command', { exact: true }).fill('wiki-mcp')
  const env = rowsOf(form, 'env')
  await env.nth(0).getByLabel('Variable 1 name').fill('LOG_LEVEL')
  await form.getByRole('button', { name: 'Add variable' }).click()
  await env.nth(1).getByLabel('Variable 2 value').fill('orphan-value')
  await expect(env.nth(0)).not.toContainText('Enter a value')
  await expect(env.nth(1)).not.toContainText('Add a name')

  await add(form)
  await expect(env.nth(0)).toContainText('Enter a value')
  await expect(env.nth(1)).toContainText('Add a name')
  expect(writes(state)).toEqual([])
  // 가린 칸에 쓰는 것도 화면을 다시 그린다 - 고치면 문구가 바로 사라진다
  await env.nth(0).getByLabel('Variable 1 value').fill('debug')
  await expect(env.nth(0)).not.toContainText('Enter a value')
  await env.nth(1).getByLabel('Variable 2 name').fill('NOTE')
  await expect(env.nth(1)).not.toContainText('Add a name')

  await transport(form, 'HTTP')
  const http = form.getByTestId('custom-http')
  const url = form.getByLabel('URL', { exact: true })
  await expect(http).toContainText('Enter the server URL')
  for (const [text, message] of [
    ['http://wiki.example.test/mcp', 'Use an https:// URL'],
    ['https://user:pw@wiki.example.test/mcp', 'Remove the user name and password from the URL'],
    ['https://wiki.example.test/mcp#part', 'Remove the part after # from the URL'],
  ]) {
    await url.fill(text)
    await expect(http.getByRole('alert')).toHaveText(message)
  }
  // 경로와 쿼리는 받는다(웹훅처럼 열쇠를 주소에 싣는 서버가 있다)
  await url.fill('https://wiki.example.test/mcp/hook?key=value')
  await expect(http.getByRole('alert')).toHaveCount(0)
  await form.getByTestId('custom-confirm').click()
  await expect(form).toHaveCount(0)
  expect(writes(state)[0].body.custom.server).toEqual({ transport: 'http', url: 'https://wiki.example.test/mcp/hook?key=value' })
})

test('names are checked as they are typed: allowed letters, each name once, and removing a row takes its value with it', async ({ page }) => {
  await stubApps(page)
  const form = await openForm(page)
  const env = rowsOf(form, 'env')
  await env.nth(0).getByLabel('Variable 1 name').fill('NOTE')
  await form.getByRole('button', { name: 'Add variable' }).click()
  await env.nth(1).getByLabel('Variable 2 name').fill('NOTE')
  await expect(env.nth(1)).toContainText('Each name can appear once')
  await env.nth(1).getByLabel('Variable 2 name').fill('1BAD')
  await expect(env.nth(1)).toContainText('Use letters, digits and underscores in the name')
  // 이름이 비밀처럼 보여도 막지 않는다 - 비밀인지 고르는 칸이 없다
  await env.nth(1).getByLabel('Variable 2 name').fill('API_TOKEN')
  await env.nth(1).getByLabel('Variable 2 value').fill('abc')
  await expect(env.nth(1).getByRole('alert')).toHaveCount(0)

  await transport(form, 'HTTP')
  const headers = rowsOf(form, 'header')
  await headers.nth(0).getByLabel('Header 1 name').fill('Bad Name')
  await expect(headers.nth(0)).toContainText('Use letters, digits and dashes in the name')
  await headers.nth(0).getByLabel('Header 1 name').fill('X-Team')
  await form.getByRole('button', { name: 'Add header' }).click()
  await headers.nth(1).getByLabel('Header 2 name').fill('x-team')
  await expect(headers.nth(1)).toContainText('Each name can appear once')
  await headers.nth(1).getByRole('button', { name: 'Remove header 2' }).click()
  await expect(headers).toHaveCount(1)
  // 하나뿐인 줄을 지우면 빈 줄 하나가 남는다 - 이름도 값도 비어 있다
  await headers.nth(0).getByLabel('Header 1 value').fill('core')
  await headers.nth(0).getByRole('button', { name: 'Remove header 1' }).click()
  await expect(headers).toHaveCount(1)
  await expect(headers.nth(0).getByLabel('Header 1 name')).toHaveValue('')
  await expect(headers.nth(0).getByLabel('Header 1 value')).toHaveValue('')
})

test('a command that can download software shows a warning, and a plain one does not', async ({ page }) => {
  await stubApps(page)
  const form = await openForm(page)
  const command = form.getByLabel('Command', { exact: true })
  const warning = form.getByTestId('custom-download-warning')
  await expect(warning).toHaveCount(0)
  for (const text of ['npx', 'uvx', 'docker', 'C:\\tools\\npx.cmd']) {
    await command.fill(text)
    await expect(warning, text).toHaveText('This command may download software when it runs')
  }
  for (const text of ['wiki-mcp', '']) {
    await command.fill(text)
    await expect(warning, text || 'empty').toHaveCount(0)
  }
})

test('the window adds to the agent it was opened from and to no other: there is no agent list, and the request names that agent alone', async ({ page }) => {
  const state = await stubApps(page)
  let form = await openForm(page)
  const confirm = form.getByTestId('custom-confirm')
  // Claude Code 의 Apps 에서 열었다 - 그 에이전트 한 줄과 그 경고뿐이고, 다른 에이전트로 바꾸거나 여럿을 고를 칸이 없다
  await expect(form.getByTestId('custom-agent-row')).toHaveAttribute('data-agent', 'claude')
  await expect(form.getByTestId('custom-agent-row')).toHaveAttribute('data-status', 'ready')
  await expect(form.getByTestId('custom-agent-row')).toContainText('Claude Code')
  await expect(form.getByRole('checkbox')).toHaveCount(0)
  await expect(form.locator('[data-testid^="agent-choice-"]')).toHaveCount(0)
  await expect(form.getByTestId('custom-agent-warnings')).toContainText(SHELL_WARNING)
  await expect(confirm).toHaveText('Add to Claude Code')
  // 이름이 없으면 보내지 않는다 - 시도한 뒤에 이유가 보인다
  await confirm.click()
  await expect(form).toContainText('Enter a name')
  await expect(form).toContainText('Enter the command')
  expect(writes(state)).toEqual([])
  await form.getByLabel('Name', { exact: true }).fill('Wiki')
  await form.getByLabel('Command', { exact: true }).fill('wiki-mcp')
  await confirm.click()
  await expect(form).toHaveCount(0)
  expect(writes(state).map((c) => c.body.agents)).toEqual([['claude']])

  // Codex 의 Apps 에서 열면 더하는 자리는 Codex 하나다
  form = await openForm(page, 'codex')
  await expect(form.getByTestId('custom-agent-row')).toHaveAttribute('data-agent', 'codex')
  await expect(form.getByTestId('custom-confirm')).toHaveText('Add to Codex')
  await form.getByLabel('Name', { exact: true }).fill('Notes')
  await form.getByLabel('Command', { exact: true }).fill('notes-mcp')
  await add(form)
  await expect(form).toHaveCount(0)
  expect(writes(state).map((c) => c.body.agents)).toEqual([['claude'], ['codex']])
})

test('a name that is already an app id on this agent says so with its state, and Add stays off', async ({ page }) => {
  await stubApps(page, { agents: [{ ...AGENTS[0], connections: [conn('custom-wiki', { source: 'custom', name: 'wiki' })] }, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a)) })
  const form = await openForm(page)
  const target = form.getByTestId('custom-agent-row')
  await expect(target).toHaveAttribute('data-status', 'ready')
  await form.getByLabel('Name', { exact: true }).fill('wiki')
  await expect(target).toHaveAttribute('data-status', 'added')
  await expect(target.getByTestId('custom-agent-state')).toHaveText('Connected')
  await expect(form.getByTestId('custom-agent-added')).toHaveText('An app with this name is already on Claude Code')
  await expect(form.getByTestId('custom-confirm')).toBeDisabled()
  await form.getByLabel('Name', { exact: true }).fill('wiki two')
  await expect(target).toHaveAttribute('data-status', 'ready')
  await expect(form.getByTestId('custom-confirm')).toBeEnabled()
})

test('a refused add keeps the form and what was typed, with one line for 400, 409 and 503', async ({ page }) => {
  const state = await stubApps(page)
  const form = await openForm(page)
  await form.getByLabel('Name', { exact: true }).fill('Wiki')
  await form.getByLabel('Command', { exact: true }).fill('wiki-mcp')
  for (const [status, detail, line] of [
    [400, 'Invalid Custom MCP fields', "Couldn't add Wiki — invalid Custom MCP fields"],
    [409, 'This app is already added to an agent', "Couldn't add Wiki — this app is already added to an agent"],
    // 키링을 못 쓰면 저장 자체를 거절한다 - 서버가 사람에게 쓴 503 문장은 그대로 보인다(PRD §6.2)
    [503, 'Secure storage is not available on this computer', "Couldn't add Wiki — secure storage is not available on this computer"],
  ]) {
    state.fail('POST', '^/api/apps/connections$', status, detail)
    await form.getByTestId('custom-confirm').click()
    await expect(form.getByTestId('custom-error'), String(status)).toHaveText(line)
    await expect(form.getByLabel('Name', { exact: true })).toHaveValue('Wiki')
    await expect(form.getByLabel('Command', { exact: true })).toHaveValue('wiki-mcp')
  }
  await form.getByTestId('custom-confirm').click()
  await expect(form).toHaveCount(0)
  expect(writes(state)).toHaveLength(4)
})
