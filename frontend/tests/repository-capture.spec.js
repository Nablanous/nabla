// 가이드의 Repository 화면 두 판. 임시 표본 스킬만 쓰고 캡처 뒤 지운다.
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { openSkills } from './frame.js'
import { drawn } from './pictures.js'

const folder = process.env.NABLA_REPOSITORY_SCREENSHOTS
const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
test.skip(!folder || process.env.NABLA_MOCK_E2E !== '1', 'Only captures on the isolated mock preview')

for (const theme of ['light', 'dark']) test(`capture Repository ${theme}`, async ({ page, request }) => {
  const name = `sample_review_${theme}`
  const fields = { name, title: 'Review an answer', description: 'Check facts, units and assumptions', when_to_use: 'Before sharing an answer', tools: 'None', tags: 'writing, review', task: 'Review the answer for accuracy.', procedure: '1. Check the facts.\n2. Check the units.\n3. Explain any assumptions.', checks: 'Facts agree with the evidence and units match.' }
  const created = await request.post(`${API}/api/skills`, { data: { fields } })
  expect(created.ok()).toBeTruthy()
  try {
    const settings = await (await request.get(`${API}/api/settings`)).json()
    await page.route('**/api/settings', (route) => route.fulfill({ json: { ...settings, theme } }))
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId(`skill-row-${name}`).click()
    await expect(page.getByTestId('skill-detail')).toHaveAttribute('data-skill', name)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await drawn(page)
    mkdirSync(folder, { recursive: true })
    await page.screenshot({ path: join(folder, `web-skills-${theme}.png`) })
  } finally { await request.delete(`${API}/api/skills/${name}`) }
})

for (const theme of ['light', 'dark']) test(`capture mixed Bundle ${theme}`, async ({ page, request }) => {
  const name = `sample-quality-${theme}`
  const skill = await (await request.post(`${API}/api/skills/preview`, { data: { fields: { name: 'writing', title: 'Clear writing', description: 'Write a clear answer', when_to_use: '답변을 작성할 때', tools: 'None', task: '명료하게 쓴다.', procedure: '문장을 확인한다.', checks: '근거를 보존한다.' } } })).json()
  const evaluation = { schema_version: 1, id: 'answer_check', display_name: 'Answer check', description: 'Checks the answer', kind: 'assertion', applies_to: 'node_output', version: 0, checks: [{ op: 'contains', target: 'output', expected: 'answer' }] }
  const manifest = { schema_version: 1, name, displayName: 'Answer quality', version: '1.0.0', revision: 0, description: 'Clear writing and output checks, managed as one package', skills: ['./skills/writing.md'], evals: ['./evals/answer_check.json'], tags: ['writing', 'review'] }
  const created = await request.post(`${API}/api/repository-bundles`, { data: { manifest, members: { 'skills/writing.md': skill.content, 'evals/answer_check.json': JSON.stringify(evaluation) } } })
  expect(created.ok()).toBeTruthy()
  const row = await created.json()
  try {
    const settings = await (await request.get(`${API}/api/settings`)).json()
    await page.route('**/api/settings', (route) => route.fulfill({ json: { ...settings, theme } }))
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId('repository-view-bundles').click()
    await page.getByTestId(`repository-row-bundle-${name}`).click()
    await expect(page.getByTestId('bundle-detail')).toContainText('Answer check')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await drawn(page)
    mkdirSync(folder, { recursive: true })
    await page.screenshot({ path: join(folder, `web-repository-bundle-${theme}.png`) })
  } finally { await request.delete(`${API}/api/repository-bundles/${name}?base_version=${row.base_version}`) }
})
