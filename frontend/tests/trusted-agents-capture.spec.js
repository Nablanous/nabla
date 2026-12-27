// 같은 주인의 에이전트끼리 오간 메시지 줄 · Settings › Agent access(D741)의 그림 찍기 전용 스펙 - `NABLA_SHOT_DIR=<폴더>` 를 줄 때만 돌고 기본 실행에서는 건너뛴다.
// 밝은 판 · 어두운 판마다 Grok Bot 상세의 Recent(`Sent message to Dots and Claude Duet` 줄)과 Settings 창의 Agent access 를 그 폴더에 PNG 로 남긴다.
// 데이터는 trustedAgents.js 의 가짜다(실제 연결 · 메일 · 이름이 그림에 오지 않는다). 동작은 trusted-agents.spec.js 가 잰다 - 여기서는 표지가 섰는지만 보고 찍는다.
import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { test, expect } from './nablaTest.js'
import { GROK_LINES, openAgentAccess, openGrokPage, stubTrust } from './trustedAgents.js'
import { drawn } from './pictures.js'

const SHOTS = process.env.NABLA_SHOT_DIR || ''
const THEMES = ['light', 'dark']

test.skip(!SHOTS, 'Set NABLA_SHOT_DIR=<folder> to capture the agent messaging screens')

async function useTheme(page, theme) {
  await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' })
  await page.addInitScript((choice) => { try { localStorage.setItem('nabla.theme', choice) } catch { /* 막힌 저장소 - 기본 판 */ } }, theme)
  // 테마의 정본은 서버 설정(`GET /api/settings` 의 theme)이라 로드 때 사본을 덮는다 - 그 읽기만 이 판으로 고정하고 저장은 서버에 보내지 않는다
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.fulfill({ json: { theme } })
    let base = {}
    try { base = await (await route.fetch()).json() } catch { base = {} }
    return route.fulfill({ json: { ...base, theme } })
  })
}

for (const theme of THEMES) {
  test(`agent messages ${theme}`, async ({ page }) => {
    mkdirSync(SHOTS, { recursive: true })
    await useTheme(page, theme)
    const { detail } = await openGrokPage(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const lines = detail.getByTestId('agent-message-line')
    await expect(lines).toHaveCount(GROK_LINES.length)
    await drawn(page)
    const group = detail.getByTestId('personal-agent-recent')
    await group.scrollIntoViewIfNeeded()
    await group.screenshot({ path: path.join(SHOTS, `agent-messages-${theme}.png`), animations: 'disabled' })
  })

  test(`agent access ${theme}`, async ({ page }) => {
    mkdirSync(SHOTS, { recursive: true })
    await useTheme(page, theme)
    await stubTrust(page)
    await page.setViewportSize({ width: 1400, height: 1000 })
    const group = await openAgentAccess(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(group.getByRole('switch', { name: 'Message each other', exact: true })).toHaveAttribute('aria-checked', 'true')
    const dialog = page.getByRole('dialog', { name: 'Settings' })
    await drawn(page, dialog)
    await dialog.screenshot({ path: path.join(SHOTS, `agent-access-${theme}.png`), animations: 'disabled' })
  })
}
