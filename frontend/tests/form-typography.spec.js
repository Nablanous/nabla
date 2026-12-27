// 폼 칸의 글꼴(D653 뒤) - 채팅 엔진은 입력칸 · 글 칸 · 셀렉트를 UI 글꼴(sans)로 그린다. Nabla 도 같은 글꼴로 그리고, 코드를 담는 칸(경로 · JSON · 명령 · id ·
// 주소 · 열쇠)만 명시한 클래스(`font-mono`)로 고정폭을 지킨다. 사람의 글(이름 · 설명 · System prompt · 스킬 글 · 모델 고르기)은 코드가 아니다.
// 화면 셋의 칸에서 계산된 글꼴을 잰다: 에이전트 상세(Default model · Default effort · System prompt), New specialized agent 창, Repository 의 스킬 편집기(폼 · Markdown).
// 로스터 · 엔진 라우트는 agentsTab.js · engineFixture.js 가 가짜로 답하고, 스킬 편집기는 격리 인스턴스의 저장소를 읽기만 한다(저장하지 않는다).
// NABLA_TYPOGRAPHY_SCREENSHOTS=<폴더> 면 재기 전에 칸이 든 화면을 찍는다(`NABLA_TYPOGRAPHY_TAG` 가 파일 이름 앞에 붙는다 - 고치기 전과 뒤를 견주는 그림).
import { test, expect } from './nablaTest.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { engineRow, engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { openSkills } from './frame.js'

const SHOTS = process.env.NABLA_TYPOGRAPHY_SCREENSHOTS || ''
const TAG = process.env.NABLA_TYPOGRAPHY_TAG || 'shot'

const BASE = { id: 'claude-code', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude', model_id: 'claude-code' },
  effective_harness_mode: 'inherit', provenance: { source: 'harness-catalog', made_as: 'base' } }
const REVIEWER = { id: 'code_reviewer', name: 'Code reviewer', harness_id: 'claude', runtime: 'cli', engine: { model_id: 'claude-code' },
  harness: { soul: 'code_reviewer.md' }, effective_harness_mode: 'inherit', source: 'user', provenance: { source: 'form', made_as: 'custom' } }
const MODELS = [{ id: 'claude-code', interface: 'cli', available: true, submodels: ['model-a', 'model-b'],
  submodel_labels: { 'model-a': 'Model A', 'model-b': 'Model B' }, efforts: ['low', 'high'], retiring: {} }]

// 칸의 글꼴 - 본문과 같은 UI 글꼴이면 'ui', 고정폭(`--font-mono` 의 첫 이름)이면 'mono', 그 밖이면 계산된 값 그대로
async function fontOf(locator) {
  return locator.evaluate((el) => {
    const family = getComputedStyle(el).fontFamily
    const body = getComputedStyle(document.body).fontFamily
    const mono = getComputedStyle(document.documentElement).getPropertyValue('--font-mono').split(',')[0].trim().replace(/['"]/g, '')
    return family === body ? 'ui' : family.replace(/['"]/g, '').startsWith(mono) ? 'mono' : family
  })
}

async function shoot(page, name, target) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.mouse.move(0, 0)
  await page.evaluate(() => document.fonts.ready)
  await target.screenshot({ path: join(SHOTS, `${TAG}-${name}.png`), animations: 'disabled' })
}

async function openHub(page) {
  await page.setViewportSize({ width: 1280, height: 1000 })
  await stubAgentsTab(page, { roster: [BASE, REVIEWER], models: MODELS })
  await stubEngineChat(page, { statuses: [engineStatus()] })
  await stubEngineAgents(page, { agents: [engineRow('code_reviewer', 'Code reviewer', { enabled: true })] })
  await openAgents(page)
}

test.use({ reducedMotion: 'reduce' })

test('the agent detail picks the model and writes the system prompt in the UI font', async ({ page }) => {
  await openHub(page)
  await page.locator('.agent-card[data-agent-id="code_reviewer"]').getByRole('button', { name: 'Code reviewer' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Code reviewer', exact: true })).toBeVisible()
  const prompt = page.getByTestId('agent-system-prompt-input')
  const model = page.getByTestId('agent-default-model')
  await prompt.fill('You review pull requests.\nSay what breaks and why.')
  await expect(model).toBeVisible()
  await shoot(page, 'agent-detail', page.getByTestId('agent-system-prompt'))
  await shoot(page, 'agent-model', page.getByTestId('agent-model-card'))
  expect(await fontOf(prompt)).toBe('ui')
  expect(await fontOf(model)).toBe('ui')
  expect(await fontOf(page.getByTestId('agent-default-effort'))).toBe('ui')
})

test('New specialized agent writes every field in the UI font', async ({ page }) => {
  await openHub(page)
  await page.getByTestId('agents-add').click()                                            // New agent 는 메뉴가 아니라 만들기 창을 바로 연다(#1015)
  await page.getByTestId('assisted-create-dialog').getByTestId('assisted-create-manual').click()
  const form = page.getByTestId('specialized-agent-form')
  await form.getByTestId('specialized-more').locator('summary').click()                   // 설명은 접힌 칸들과 함께 있다
  await form.getByTestId('specialized-name').fill('Release notes')
  await form.getByTestId('specialized-description').fill('Writes release notes from merged changes')
  await form.getByTestId('specialized-soul').fill('You write short release notes.\nGroup them by area.')
  await shoot(page, 'specialized-form', form)
  for (const id of ['specialized-name', 'specialized-description', 'specialized-base', 'specialized-model', 'specialized-soul']) {
    expect(await fontOf(form.getByTestId(id)), id).toBe('ui')
  }
})

test('the skill editor writes the skill in the UI font and keeps its id in monospace', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1100 })
  await page.goto('/')
  await openSkills(page)
  const tab = page.getByTestId('skills-tab')
  await tab.getByTestId('repository-new').click()
  const editor = tab.getByTestId('skill-editor')
  const field = (name) => editor.getByRole('textbox', { name, exact: true })             // 칸을 감싼 줄도 같은 이름이라 역할로 찾는다
  await editor.getByTestId('skill-editor-advanced').locator('summary').click()
  await field('Title').fill('Unit check')
  await field('Name').fill('unit_check')
  await field('Task').fill('Check every quantity in the answer for a unit.')
  await shoot(page, 'skill-form', editor)
  for (const name of ['Title', 'Description', 'When to use', 'Task', 'Procedure', 'Checks', 'Tools', 'Tags']) expect(await fontOf(field(name)), name).toBe('ui')
  expect(await fontOf(field('Name'))).toBe('mono')                                       // 파일 이름이 되는 id 다

  await editor.getByRole('radio', { name: 'Edit as Markdown' }).click()
  const file = field('Skill file')
  await expect(file).toBeVisible()
  await shoot(page, 'skill-markdown', editor)
  expect(await fontOf(file)).toBe('ui')
})
