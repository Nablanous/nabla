// Repository 의 번들 폴더(D611, owner t2064u) - Skills · Evals 의 왼쪽 목록에서 번들은 폴더(펼치기 · 접기 · 수), 스킬 · 평가는 파일이다.
// 라이브러리 파일을 폴더에 놓으면 사본이 더해지고(라이브러리 파일은 그대로), 폴더 사이에서는 옮긴다. 저장은 기존 번들 PUT(기준 판) 하나이고, 실패하면
// 화면이 서버의 상태로 돌아오며 까닭을 말한다. 끌기의 대체 길은 행의 폴더 단추다. Del 폴더는 읽기 전용이다.
//
// 도서관 · 번들을 심고 지우는 시험이라 격리 mock 인스턴스 전용이다(NABLA_MOCK_E2E=1). 그림은 NABLA_FOLDER_SHOTS=<폴더> 일 때만 찍는다(커밋하지 않는다).
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { authHeaders } from './auth.js'
import { removeSkill } from './cleanup.js'
import { openSkills } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const SHOTS = process.env.NABLA_FOLDER_SHOTS || ''
test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Writes skills, evals and bundles into the data root - needs the isolated NABLA_MOCK=1 instance.')

const uid = () => Math.random().toString(36).slice(2, 8)
const ok = async (response) => { expect(response.ok(), await response.text()).toBeTruthy(); return response.json() }
const evalDoc = (id) => ({ schema_version: 1, id, display_name: id, description: 'Checks the answer', version: 0, kind: 'assertion', applies_to: 'node_output',
  checks: [{ op: 'contains', target: 'output', expected: 'answer' }] })

async function makeSkill(request, name, title = 'Review an answer') {
  const fields = { name, title, description: 'Check facts and units', when_to_use: 'Before sharing an answer', tools: 'None',
    task: 'Review the answer.', procedure: '1. Check the facts.', checks: 'Facts agree with the evidence.' }
  await ok(await request.post(`${API}/api/skills`, { data: { fields }, headers: authHeaders() }))
  return (await ok(await request.get(`${API}/api/skills/${name}`, { headers: authHeaders() }))).content
}

// 번들 하나 - `skills` 는 { 구성원 id: 본문 }, `evals` 는 평가 id 목록
async function makeBundle(request, name, { skills = {}, evals = [], displayName = '' } = {}) {
  const members = { ...Object.fromEntries(Object.entries(skills).map(([stem, body]) => [`skills/${stem}.md`, body])),
    ...Object.fromEntries(evals.map((id) => [`evals/${id}.json`, JSON.stringify(evalDoc(id))])) }
  const manifest = { schema_version: 1, name, ...(displayName ? { displayName } : {}), version: '1.0.0', revision: 0, description: 'Folder fixture - deleted by the spec',
    skills: Object.keys(skills).map((stem) => `./skills/${stem}.md`), evals: evals.map((id) => `./evals/${id}.json`) }
  return ok(await request.post(`${API}/api/repository-bundles`, { data: { manifest, members }, headers: authHeaders() }))
}
const bundleOf = async (request, name) => ok(await request.get(`${API}/api/repository-bundles/${name}`, { headers: authHeaders() }))
async function removeBundle(request, name) {
  const res = await request.get(`${API}/api/repository-bundles/${name}`, { headers: authHeaders() })
  if (!res.ok()) return
  const row = await res.json()
  await request.delete(`${API}/api/repository-bundles/${name}?base_version=${row.base_version}`, { headers: authHeaders() })
}
async function removeEval(request, id) {
  const res = await request.get(`${API}/api/evals/${id}`, { headers: authHeaders() })
  if (res.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await res.json()).base_version}`, { headers: authHeaders() })
}

async function openRepository(page, kind = 'Skills') {
  await page.goto('/')
  await openSkills(page)
  await page.getByTestId(`repository-view-${kind.toLowerCase()}`).click()            // 사이드바의 보기 줄(D698)
  // 고른 보기의 표지(`skills-tab` · `evals-tab`)는 사이드바의 목록과 캔버스를 함께 감싼다 - 그 안으로 좁힌다
  return page.getByTestId(kind === 'Evals' ? 'evals-tab' : 'skills-tab')
}
const folder = (scope, id) => scope.getByTestId(`bundle-folder-${id}`)
const countOf = (scope, id) => scope.getByTestId(`bundle-folder-${id}-count`)
const member = (scope, id, stem) => scope.getByTestId(`bundle-member-${id}-${stem}`)

// 진짜 끌기 - 줄이 끌 수 있게 선 뒤(번들 목록이 와야 한다) 누른 채 움직여 끌기가 서면(안내 줄) 폴더 위에서 놓는다
async function drag(page, scope, source, target) {
  await expect(source).toHaveAttribute('data-draggable', 'true')
  await source.hover()
  await page.mouse.down()
  const box = await source.boundingBox()
  await page.mouse.move(box.x + box.width / 2 + 12, box.y + box.height / 2 + 6, { steps: 5 })
  await expect(scope.getByTestId('repository-drop-hint')).toBeVisible()
  await target.hover()
  await page.mouse.move(...await centre(target), { steps: 3 })
  await page.mouse.up()
}
const centre = async (locator) => { const b = await locator.boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2] }

test.describe('Repository folders (t2064)', () => {
  test('bundles are folders with counts that start closed, remember what is open, and New bundle sits beside New skill', async ({ page, request }) => {
    const t = uid(), lib = `e2e_lib_${t}`, a = `e2e_a_${t}`, b = `e2e_b_${t}`, e = `e2e_eval_${t}`
    const one = `e2e-one-${t}`, evalsOnly = `e2e-evals-${t}`, long = `e2e-long-${t}`
    const body = await makeSkill(request, a)
    await makeSkill(request, lib, `Library ${t}`)
    try {
      await makeBundle(request, one, { skills: { [a]: body, [b]: body.replace(`name: ${a}`, `name: ${b}`) } })
      await makeBundle(request, evalsOnly, { evals: [e] })
      await makeBundle(request, long, { skills: { [a]: body }, displayName: `A bundle with a very long display name that keeps going ${t}`.padEnd(110, 'x') })
      const tab = await openRepository(page)
      await tab.getByTestId('skill-more').click()                                  // New bundle 은 사이드바 머리의 ⋯ 안이다(D698 - 만들기는 그 옆의 `+` 하나)
      await expect(page.getByTestId('skill-new-bundle')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(tab.getByTestId('repository-new')).toBeVisible()
      await expect(tab.getByTestId('repository-new')).toHaveAccessibleName('New skill')
      await expect(folder(tab, one)).toHaveAttribute('data-open', 'false')
      await expect(countOf(tab, one)).toHaveText('2')
      await expect(countOf(tab, evalsOnly)).toHaveText('0')
      await expect(member(tab, one, a)).toHaveCount(0)                                           // 접힌 폴더는 파일을 그리지 않는다
      await expect(tab.getByTestId(`skill-row-${lib}`)).toBeVisible()                            // 라이브러리 파일은 맨 아래 줄

      await tab.getByTestId(`bundle-folder-${one}-toggle`).click()
      await expect(folder(tab, one)).toHaveAttribute('data-open', 'true')
      await expect(member(tab, one, a)).toBeVisible()
      await expect(member(tab, one, b)).toBeVisible()
      await expect(member(tab, one, a)).toContainText('Review an answer')                          // 폴더 안의 파일도 라이브러리 줄처럼 제목으로 선다
      await expect(member(tab, one, a)).toHaveAttribute('title', 'Review an answer')
      await tab.getByTestId(`bundle-folder-${evalsOnly}-toggle`).click()
      await expect(tab.getByTestId(`bundle-folder-${evalsOnly}-empty`)).toHaveText('No skills in this bundle')

      // 긴 이름은 한 줄에서 말줄임 - 폴더 줄이 넓어지지 않는다
      const name = tab.getByTestId(`bundle-folder-${long}-name`).locator('.list-row-title')
      expect(await name.evaluate((el) => el.scrollWidth > el.clientWidth && getComputedStyle(el).textOverflow === 'ellipsis')).toBe(true)

      await page.reload()
      await openSkills(page)
      await expect(folder(tab, one)).toHaveAttribute('data-open', 'true')                       // 펼친 것을 이 브라우저가 기억한다
      await tab.getByTestId(`bundle-folder-${one}-toggle`).click()
      await page.reload()
      await openSkills(page)
      await expect(folder(tab, one)).toHaveAttribute('data-open', 'false')

      // 이름을 누르면 그 번들이 오른쪽에, 폴더 안의 파일을 누르면 같은 상세가 그 구성원을 펼친 채
      await tab.getByTestId(`bundle-folder-${one}-name`).click()
      await expect(tab.getByTestId('bundle-detail')).toBeVisible()
      await member(tab, one, b).click()
      const row = (stem) => tab.getByTestId('bundle-detail-member').and(tab.locator(`[data-member="skills/${stem}.md"]`))
      await expect(row(b)).toHaveAttribute('aria-expanded', 'true')                                // 구성원 줄 자체가 펼치는 단추다(D769)
      await expect(row(a)).toHaveAttribute('aria-expanded', 'false')
      await expect(tab.getByTestId('bundle-member-text')).toContainText('Facts agree with the evidence.')
      await expect(member(tab, one, b)).toHaveAttribute('aria-current', 'true')

      // New bundle 은 같은 화면에서 번들 편집기를 연다
      await tab.getByTestId('skill-more').click()
      await page.getByTestId('skill-new-bundle').click()
      await expect(tab.getByRole('button', { name: 'Cancel' }).first()).toBeVisible()
    } finally {
      for (const id of [one, evalsOnly, long]) await removeBundle(request, id)
      await removeSkill(request, lib); await removeSkill(request, a)
    }
  })

  test('dragging a library skill onto a bundle adds a copy that survives a reload, and dragging between bundles moves it', async ({ page, request }) => {
    const t = uid(), lib = `e2e_lib_${t}`, a = `e2e_a_${t}`, b = `e2e_b_${t}`, one = `e2e-one-${t}`, two = `e2e-two-${t}`
    const body = await makeSkill(request, a)
    await makeSkill(request, lib, `Library ${t}`)
    try {
      await makeBundle(request, one, { skills: { [a]: body } })
      await makeBundle(request, two, { skills: { [b]: body.replace(`name: ${a}`, `name: ${b}`) } })
      const tab = await openRepository(page)
      await drag(page, tab, tab.getByTestId(`skill-row-${lib}`), folder(tab, one))
      await expect(page.getByText(`Added a copy of Library ${t} to ${one}`)).toBeVisible()
      await expect(countOf(tab, one)).toHaveText('2')
      await expect(folder(tab, one)).toHaveAttribute('data-open', 'true')                       // 놓은 폴더는 펼쳐서 들어간 파일을 보인다
      await expect(member(tab, one, lib)).toBeVisible()
      await expect(tab.getByTestId(`skill-row-${lib}`)).toBeVisible()                            // 사본이다 - 라이브러리 파일은 그대로
      expect((await bundleOf(request, one)).manifest.skills).toContain(`./skills/${lib}.md`)

      await page.reload()
      await openSkills(page)
      await expect(member(tab, one, lib)).toBeVisible()

      await drag(page, tab, member(tab, one, lib), folder(tab, two))
      await expect(page.getByText(new RegExp(`^Moved (${lib}|Library ${t}) to ${two}$`))).toBeVisible()   // 폴더 안의 파일은 제목(읽기 전이면 파일 id)으로 선다
      await expect(countOf(tab, one)).toHaveText('1')
      await expect(countOf(tab, two)).toHaveText('2')
      const [first, second] = [await bundleOf(request, one), await bundleOf(request, two)]
      expect(first.manifest.skills).toEqual([`./skills/${a}.md`])
      expect(second.manifest.skills).toEqual([`./skills/${b}.md`, `./skills/${lib}.md`])
      expect(Object.keys(second.members)).toContain(`skills/${lib}.md`)

      // 마지막 구성원은 옮길 수 없다 - 고르기 창이 그 폴더를 끄고 까닭을 말한다
      await member(tab, one, a).hover()
      await tab.getByTestId(`place-bundle-member-${one}-${a}`).click()
      const picker = page.getByTestId('bundle-place-picker')
      await expect(picker.getByTestId(`bundle-place-${two}`)).toBeDisabled()
      await expect(picker).toContainText(new RegExp(`(${a}|Review an answer) is the last item in ${one}, and a bundle needs at least one`))
      await expect(picker.getByTestId(`bundle-place-${one}`)).toContainText('It is here now')
      await expect(picker.getByTestId(`bundle-place-${one}`)).toBeDisabled()
      await picker.getByRole('button', { name: 'Cancel' }).click()
    } finally {
      for (const id of [one, two]) await removeBundle(request, id)
      await removeSkill(request, lib); await removeSkill(request, a)
    }
  })

  test('a refused save leaves both bundles as the server has them and says why, and a failed move is undone', async ({ page, request }) => {
    const t = uid(), lib = `e2e_lib_${t}`, a = `e2e_a_${t}`, c = `e2e_c_${t}`, b = `e2e_b_${t}`, one = `e2e-one-${t}`, two = `e2e-two-${t}`
    const body = await makeSkill(request, a)
    await makeSkill(request, lib, `Library ${t}`)
    const rename = (stem) => body.replace(`name: ${a}`, `name: ${stem}`)
    try {
      await makeBundle(request, one, { skills: { [a]: body, [c]: rename(c) } })
      await makeBundle(request, two, { skills: { [b]: rename(b) } })
      const tab = await openRepository(page)
      await tab.getByTestId(`bundle-folder-${one}-toggle`).click()

      // 사본 더하기가 거절된다 - 화면은 그대로, 까닭은 서버의 문장
      let refuse = true
      await page.route(`**/api/repository-bundles/${one}`, (route) => (route.request().method() === 'PUT' && refuse
        ? route.fulfill({ status: 409, json: { detail: 'This Bundle changed. Reload it before saving' } }) : route.continue()))
      await drag(page, tab, tab.getByTestId(`skill-row-${lib}`), folder(tab, one))
      await expect(tab.getByTestId('bundle-place-error')).toContainText(`Couldn't add Library ${t}`)
      await expect(tab.getByTestId('bundle-place-error')).toContainText('this Bundle changed')
      await expect(countOf(tab, one)).toHaveText('2')
      expect((await bundleOf(request, one)).manifest.skills).toHaveLength(2)

      // 옮기기의 둘째 저장(원래 번들에서 빼기)이 거절된다 - 대상에 더한 것을 되돌린다
      await tab.getByTestId('bundle-place-error').getByRole('button', { name: 'Dismiss' }).click()
      await drag(page, tab, member(tab, one, c), folder(tab, two))
      await expect(tab.getByTestId('bundle-place-error')).toContainText(new RegExp(`Couldn't move (${c}|Review an answer)`))
      await expect(countOf(tab, two)).toHaveText('1')
      await expect(countOf(tab, one)).toHaveText('2')
      const [first, second] = [await bundleOf(request, one), await bundleOf(request, two)]
      expect(first.manifest.skills).toEqual([`./skills/${a}.md`, `./skills/${c}.md`])
      expect(second.manifest.skills).toEqual([`./skills/${b}.md`])                              // 되돌림 - 두 번들에 남지 않는다
      refuse = false
    } finally {
      await page.unrouteAll({ behavior: 'ignoreErrors' })
      for (const id of [one, two]) await removeBundle(request, id)
      await removeSkill(request, lib); await removeSkill(request, a)
    }
  })

  test('the folder button adds a copy and moves without dragging', async ({ page, request }) => {
    const t = uid(), lib = `e2e_lib_${t}`, a = `e2e_a_${t}`, one = `e2e-one-${t}`, two = `e2e-two-${t}`
    const body = await makeSkill(request, a)
    await makeSkill(request, lib, `Library ${t}`)
    try {
      await makeBundle(request, one, { skills: { [a]: body } })
      await makeBundle(request, two, { skills: { [`${a}_2`]: body.replace(`name: ${a}`, `name: ${a}_2`) } })
      const tab = await openRepository(page)
      // 키보드로 - 파일 줄의 폴더 단추에 포커스를 두고 고른다
      await tab.getByTestId(`place-skill-row-${lib}`).focus()
      await page.keyboard.press('Enter')
      const picker = page.getByTestId('bundle-place-picker')
      await expect(picker).toContainText(`Add a copy of Library ${t}`)
      await picker.getByTestId(`bundle-place-${one}`).click()
      await expect(page.getByText(`Added a copy of Library ${t} to ${one}`)).toBeVisible()
      await expect(member(tab, one, lib)).toBeVisible()

      await member(tab, one, lib).hover()
      await tab.getByTestId(`place-bundle-member-${one}-${lib}`).click()
      await expect(picker).toContainText(new RegExp(`Move (${lib}|Library ${t})`))
      await picker.getByTestId(`bundle-place-${two}`).click()
      await expect(page.getByText(new RegExp(`^Moved (${lib}|Library ${t}) to ${two}$`))).toBeVisible()
      await expect(countOf(tab, two)).toHaveText('2')
    } finally {
      for (const id of [one, two]) await removeBundle(request, id)
      await removeSkill(request, lib); await removeSkill(request, a)
    }
  })

  test('the Del folder takes one line until opened, and its files cannot be dragged or dropped on', async ({ page, request }) => {
    const profile = await request.get(`${API}/api/platform-agents/del/profile`, { headers: authHeaders() })
    test.skip(!Array.isArray((await profile.json()).skills), 'Del is off on this instance')
    const t = uid(), a = `e2e_a_${t}`, one = `e2e-one-${t}`
    const body = await makeSkill(request, a)
    try {
      await makeBundle(request, one, { skills: { [a]: body } })
      const tab = await openRepository(page)
      const del = tab.getByTestId('skill-group-del')
      const closedHeight = (await del.boundingBox()).height
      expect(closedHeight).toBe((await folder(tab, one).boundingBox()).height)                   // 접힌 Del 은 한 줄이다 - 접힌 번들 폴더와 같은 목록 줄(44px)
      expect(closedHeight).toBeLessThanOrEqual(44)
      await expect(tab.getByTestId('skill-group-del-name')).toHaveAttribute('title', /read only$/)      // 폴더 줄의 툴팁이 말하고(D769), 연 편의 상세에 Read only 가 선다
      await tab.getByTestId('skill-group-del-toggle').click()
      const rows = del.locator('[data-testid^="skill-row-del:"]')
      await expect(rows.first()).toBeVisible()
      expect((await del.boundingBox()).height).toBeGreaterThan(closedHeight + await rows.count() * 24)
      await expect(rows.first()).not.toHaveAttribute('data-draggable', 'true')
      await expect(del.locator('[data-testid^="place-"]')).toHaveCount(0)
    } finally {
      await removeBundle(request, one)
      await removeSkill(request, a)
    }
  })

  test('search opens the folders that match and folders take one line each until opened', async ({ page, request }) => {
    const t = uid(), a = `e2e_a_${t}`, needle = `e2e_needle_${t}`, one = `e2e-one-${t}`, two = `e2e-two-${t}`
    const body = await makeSkill(request, a)
    try {
      await makeBundle(request, one, { skills: { [a]: body, [needle]: body.replace(`name: ${a}`, `name: ${needle}`) } })
      await makeBundle(request, two, { skills: { [`${a}_x`]: body.replace(`name: ${a}`, `name: ${a}_x`) } })
      const tab = await openRepository(page)
      expect((await folder(tab, two).boundingBox()).height).toBeLessThanOrEqual(44)              // 접힌 폴더는 목록의 한 줄이다

      await tab.getByLabel('Search skills').fill(needle)
      await expect(folder(tab, one)).toHaveAttribute('data-open', 'true')                       // 맞는 파일이 든 폴더를 펼쳐 보인다
      await expect(member(tab, one, needle)).toBeVisible()
      await expect(member(tab, one, a)).toHaveCount(0)
      await expect(folder(tab, two)).toHaveCount(0)
      await tab.getByLabel('Search skills').fill('')
      await expect(folder(tab, one)).toHaveAttribute('data-open', 'false')                      // 기억한 접힘으로 돌아온다
      await expect(folder(tab, two)).toBeVisible()
    } finally {
      for (const id of [one, two]) await removeBundle(request, id)
      await removeSkill(request, a)
    }
  })

  test('Evals: the same folders, New bundle beside New eval, and dragging an eval adds a copy', async ({ page, request }) => {
    const t = uid(), e = `e2e_eval_${t}`, a = `e2e_a_${t}`, skillsOnly = `e2e-skills-${t}`
    const body = await makeSkill(request, a)
    await ok(await request.post(`${API}/api/evals`, { data: { definition: evalDoc(e) }, headers: authHeaders() }))
    try {
      await makeBundle(request, skillsOnly, { skills: { [a]: body } })
      const tab = await openRepository(page, 'Evals')
      await tab.getByTestId('eval-more').click()                                   // New bundle 은 사이드바 머리의 ⋯ 안이고, 만들기는 그 옆의 `+` 다
      await expect(page.getByTestId('eval-new-bundle')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(tab.getByTestId('repository-new')).toBeVisible()
      await expect(tab.getByTestId('repository-new')).toHaveAccessibleName('New eval')
      await expect(countOf(tab, skillsOnly)).toHaveText('0')
      await drag(page, tab, tab.getByTestId(`eval-row-${e}`), folder(tab, skillsOnly))
      await expect(page.getByText(`Added a copy of ${e} to ${skillsOnly}`)).toBeVisible()
      await expect(countOf(tab, skillsOnly)).toHaveText('1')
      await expect(member(tab, skillsOnly, e)).toBeVisible()
      const row = await bundleOf(request, skillsOnly)
      expect(row.manifest.evals).toEqual([`./evals/${e}.json`])
      expect(JSON.parse(row.members[`evals/${e}.json`]).id).toBe(e)
    } finally {
      await removeBundle(request, skillsOnly)
      await removeEval(request, e)
      await removeSkill(request, a)
    }
  })

  test('capture the folders (light, dark, narrow)', async ({ page, request }) => {
    test.skip(!SHOTS, 'Opt-in pictures - NABLA_FOLDER_SHOTS=<folder>')
    mkdirSync(SHOTS, { recursive: true })
    const t = uid(), lib = `writing_check_${t}`, a = `tone_${t}`, b = `facts_${t}`, e = `answer_cites_${t}`, one = `writing-${t}`, two = `review-${t}`
    const body = await makeSkill(request, a, 'Keep the tone')
    await makeSkill(request, lib, 'Check the writing')
    await ok(await request.post(`${API}/api/evals`, { data: { definition: { ...evalDoc(e), display_name: 'Answer cites a source' } }, headers: authHeaders() }))
    const second = () => makeBundle(request, two, { skills: { [`${b}_2`]: body.replace(`name: ${a}`, `name: ${b}_2`) }, displayName: 'Review' })
    try {
      await makeBundle(request, one, { skills: { [a]: body, [b]: body.replace(`name: ${a}`, `name: ${b}`) }, evals: [`${e}_x`], displayName: 'Writing' })
      await second()
      for (const theme of ['light', 'dark']) {
        await page.setViewportSize({ width: 1360, height: 860 })
        const tab = await openRepository(page)
        await page.evaluate((value) => document.documentElement.setAttribute('data-theme', value), theme)
        await tab.getByTestId(`bundle-folder-${one}-name`).click()                                // 이름을 누르면 (접혀 있으면 펼치고) 상세를 연다
        await expect(folder(tab, one)).toHaveAttribute('data-open', 'true')
        await expect(tab.getByTestId('bundle-detail')).toBeVisible()
        await expect(member(tab, one, a)).toContainText('Keep the tone')
        await page.mouse.move(5, 850)
        await page.screenshot({ path: join(SHOTS, `repository-folders-${theme}.png`), animations: 'disabled' })
        const source = tab.getByTestId(`skill-row-${lib}`)
        await expect(source).toHaveAttribute('data-draggable', 'true')
        await source.hover()
        await page.mouse.down()
        const box = await source.boundingBox()
        await page.mouse.move(box.x + 40, box.y + 8, { steps: 4 })
        await expect(tab.getByTestId('repository-drop-hint')).toBeVisible()
        await folder(tab, two).hover()
        await page.mouse.move(...await centre(tab.getByTestId(`bundle-folder-${two}-name`)), { steps: 3 })   // 끌기 중의 dragover 는 움직여야 이어진다
        await expect(folder(tab, two)).toHaveAttribute('data-drop', 'ok')                      // 받을 수 있는 폴더에 억양색 테두리
        await page.screenshot({ path: join(SHOTS, `repository-folders-drag-${theme}.png`), animations: 'disabled' })
        await page.mouse.up()
        await expect(page.getByText('Added a copy of Check the writing to Review')).toBeVisible()
        await removeBundle(request, two)
        await second()
      }
      await page.setViewportSize({ width: 820, height: 760 })
      const tab = await openRepository(page)
      await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
      await expect(folder(tab, one)).toBeVisible()
      await expect(tab.getByTestId('bundle-detail')).toBeVisible()                              // 고른 번들은 이 브라우저가 기억한다
      await page.mouse.move(5, 750)
      await page.screenshot({ path: join(SHOTS, 'repository-folders-narrow.png'), animations: 'disabled' })
      const evals = await openRepository(page, 'Evals')
      await expect(evals.getByTestId(`eval-row-${e}`)).toBeVisible()
      await evals.getByTestId(`bundle-folder-${one}-toggle`).click()
      await expect(member(evals, one, `${e}_x`)).toBeVisible()
      await page.mouse.move(5, 750)
      await page.screenshot({ path: join(SHOTS, 'repository-folders-evals.png'), animations: 'disabled' })
    } finally {
      for (const id of [one, two]) await removeBundle(request, id)
      await removeSkill(request, lib); await removeSkill(request, a); await removeEval(request, e)
    }
  })
})
