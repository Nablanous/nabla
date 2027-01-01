// 부족한 칸으로 초점을 옮기고 옛 꼴 Convert가 Save 전 파일을 바꾸지 않는지, 절이 없는 스킬이 머리 없이 본문만 보이는지 실제 API와 잰다.
import { test, expect } from '@playwright/test'
import { writeFileSync, readFileSync, mkdirSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { openSkills } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const SHOTS = process.env.NABLA_SKILL_SHOTS || ''
test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Needs the isolated mock root')

test('Convert preserves original text until Save and fixes a legacy skill', async ({ page, request }) => {
  const name = `e2e_legacy_${Math.random().toString(36).slice(2, 8)}`
  const file = join(process.env.NABLA_ROOT, 'registry', 'skills', `${name}.md`)
  const original = '# Skill: Old review\n\n## Steps\nCheck the answer.\n'
  mkdirSync(dirname(file), { recursive: true })
  writeFileSync(file, original, 'utf8')
  try {
    await page.goto('/')
    await openSkills(page)
    const tab = page.getByTestId('skills-tab')
    await tab.getByTestId(`skill-row-${name}`).click()
    const text = tab.getByTestId('skill-content')                                    // 세 절로 나눌 수 없는 옛 꼴은 파일의 글이 한 줄에 그대로 선다
    await expect(text.getByRole('heading', { name: 'Text', exact: true })).toBeVisible()
    await expect(text).toContainText('Check the answer.')
    await expect(tab.getByTestId('skill-part-task')).toHaveCount(0)
    await tab.getByTestId('skill-status').getByRole('button', { name: 'Convert', exact: true }).click()
    const editor = tab.getByTestId('skill-editor')
    const field = (label) => editor.getByRole('textbox', { name: label, exact: true })   // 칸을 감싼 줄도 같은 이름이라 역할로 찾는다
    await expect(field('Description')).toBeFocused()
    await expect(field('Procedure')).toHaveValue(/### Steps\nCheck the answer/)
    expect(readFileSync(file, 'utf8')).toBe(original)
    await expect(editor.getByTestId('skill-editor-advanced')).toHaveAttribute('open', '')   // 빈 Tools 가 초안의 까닭이라 접힌 Advanced 가 펴져 있다
    for (const [label, value] of Object.entries({ Description: 'Review an answer', 'When to use': 'Before sharing', Tools: 'None', Task: 'Review the answer', Checks: 'The answer is correct' }))
      await field(label).fill(value)
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(tab.getByTestId('skill-detail')).toHaveAttribute('data-skill', name)
    await expect(tab.getByTestId('skill-state')).toHaveCount(0)
    expect((await (await request.get(`${API}/api/skills/${name}`)).json()).draft).toBe(false)
  } finally { await request.delete(`${API}/api/skills/${name}`) }
})

test('Add checks opens the missing field with focus', async ({ page, request }) => {
  const name = `e2e_checks_${Math.random().toString(36).slice(2, 8)}`
  await request.post(`${API}/api/skills`, { data: { fields: { name, title: 'Needs checks', description: 'Review an answer', when_to_use: 'Before sharing', tools: 'None', task: 'Review', procedure: 'Read it', checks: '' } } })
  try {
    await page.goto('/')
    await openSkills(page)
    const tab = page.getByTestId('skills-tab')
    await tab.getByTestId(`skill-row-${name}`).click()
    await tab.getByTestId('skill-status').getByRole('button', { name: 'Add checks' }).click()
    await expect(tab.getByTestId('skill-editor').getByRole('textbox', { name: 'Checks', exact: true })).toBeFocused()
  } finally { await request.delete(`${API}/api/skills/${name}`) }
})

test('a studio_markdown skill shows only its body under Text without YAML settings, while Edit keeps the full file', async ({ page, request }) => {
  const name = `e2e_chat_skill_${Math.random().toString(36).slice(2, 8)}`
  const created = await request.post(`${API}/api/studio/skills`, {
    data: {
      id: name,
      name: 'Harbor tide check',
      description: 'Checks harbor tide and wind.',
      instructions: 'Step 1: check tide gauge.\n\n---\n\nStep 2: log wind speed.',
    },
  })
  expect(created.ok(), await created.text()).toBeTruthy()
  try {
    await page.goto('/')
    await openSkills(page)
    const tab = page.getByTestId('skills-tab')
    await tab.getByTestId(`skill-row-${name}`).click()
    const detail = tab.getByTestId('skill-detail')
    await expect(detail).toHaveAttribute('data-skill', name)
    await expect(detail.getByRole('heading', { name: 'Harbor tide check', exact: true })).toBeVisible()
    const text = detail.getByTestId('skill-content')
    await expect(text.getByRole('heading', { name: 'Text', exact: true })).toBeVisible()
    await expect(text).toContainText('Step 1: check tide gauge.')
    await expect(text).toContainText('Step 2: log wind speed.')
    await expect(text.locator('hr')).toHaveCount(1)
    await expect(detail).not.toContainText('skill_format')
    await expect(text).not.toContainText('visibility:')
    await expect(text).not.toContainText('display_name:')
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true })
      await page.screenshot({ path: join(SHOTS, 'studio-markdown-skill.png') })
    }
    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    const file = tab.getByTestId('skill-editor').getByLabel('Skill file')
    await expect(file).toHaveValue(/skill_format: studio_markdown/)
    await expect(file).toHaveValue(/Step 1: check tide gauge\./)
  } finally { await request.delete(`${API}/api/skills/${name}`) }
})
