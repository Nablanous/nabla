// 에이전트 상세의 Default model · Default effort(ux02-default-model) — 상속 데스크탑 에이전트가 안 고르면 카탈로그 기본이 돌고,
// `CLI's own setting` 을 고르면 로스터에 표지(`engine.model_source: "cli"`)를 적어 예전처럼 CLI 자기 설정으로 돈다. 저장본에는
// 파생 칸(`pty_carries` 등)이 새지 않고, Chat 칩이 그 설정을 따라온다.
//
// 격리 mock 인스턴스 전용 — 데이터 루트에 로스터 편 하나를 만들고 지운다(NABLA_MOCK_E2E=1). NABLA_ROOT 가 있으면 저장 파일도 읽어 본다.
import { test, expect } from './nablaTest.js'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { NEW_DOCUMENT_VERSION } from '../src/lib/repositoryMerge.js'
import { openAgentPage } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const ROOT = process.env.NABLA_ROOT || ''
const ID = 'ux02-default-copy'
const NAME = 'UX02 Default Copy'
// 저장이 서버에 닿기를 기다리는 한도 — 저장마다 가용성 캐시를 비워 다음 읽기가 CLI 탐지를 다시 돌므로, 갓 뜬 인스턴스(전량 실행의
// 첫 시험)에서는 한 번의 저장이 기본 5초를 넘긴다
const SAVED = { timeout: 20000 }
// 화면의 서브모델 이름 — lib/format.js `submodelLabel` 과 같은 규칙(발견이 얹은 표시명이 slug 와 대소문자만 다르면 slug)
const shownName = (entry, slug) => {
  const label = entry?.submodel_labels?.[slug]
  return typeof label === 'string' && label.toLowerCase() !== slug.toLowerCase() ? label : slug
}

const isInstalled = async (request, id) => (await (await request.get(`${API}/api/registry/roster/${id}/status`)).json()).installed === true

test.describe('agent default model', () => {
  test.skip(!MOCK, 'Writes a roster agent into the data root — needs the isolated NABLA_MOCK=1 instance.')

  test('Default model and effort save the right keys', async ({ page, request }) => {
    const claude = await (await request.get(`${API}/api/registry/roster/claude`)).json()
    const catalog = await (await request.get(`${API}/api/registry/models`)).json()
    const entry = catalog.find((m) => m.id === 'claude-code')
    expect(entry.default_submodel).toBeTruthy()
    const { harness_id, harness_name, effective_harness_mode, effective_transport, pty_carries, ...stored } = claude
    const engine = { ...(stored.engine || {}) }
    delete engine.submodel
    delete engine.model_source
    // 본문으로 만든 편은 기본이 격리다 - 이 시험은 사람의 하네스를 그대로 쓰는(inherit) 편의 기본 모델이라 그렇게 적는다
    const made = await request.post(`${API}/api/registry/roster`, { data: { ...stored, id: ID, name: NAME, engine, harness: {}, harness_mode: 'inherit', base_version: NEW_DOCUMENT_VERSION } })
    expect(made.ok(), await made.text()).toBeTruthy()
    const saved = async () => (await (await request.get(`${API}/api/registry/roster/${ID}`)).json())
    try {
      await page.goto('/')
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await openAgentPage(page, await saved())
      const modelSel = page.getByTestId('agent-default-model')
      const effortSel = page.getByTestId('agent-default-effort')
      await expect(modelSel).toHaveValue(entry.default_submodel)
      await expect(effortSel).toHaveValue(entry.default_effort)
      await expect(modelSel).not.toContainText("Nabla's choice")
      await expect(effortSel).not.toContainText("Nabla's choice")

      // CLI 자기 설정 — 표지만 적고 서브모델은 없다. 강도 기본도 안 실린다
      await modelSel.selectOption({ label: "CLI's own setting" })
      await expect.poll(async () => (await saved()).engine, SAVED).toMatchObject({ model_source: 'cli' })
      expect((await saved()).engine.submodel).toBeUndefined()
      await expect(effortSel.locator('option').first()).toHaveText("CLI's own setting")

      // 특정 모델 — 서브모델을 적고 표지는 지운다. 목록에는 계열마다 최신 하나만 있으므로 이름을 적어 두지 않고 거기서 고른다
      const listed = await modelSel.locator('option').evaluateAll((options) => options.map((option) => option.value))
      const other = listed.find((value) => value !== entry.default_submodel && value !== '__cli')
      await modelSel.selectOption(other)
      await expect.poll(async () => (await saved()).engine.submodel, SAVED).toBe(other)
      expect((await saved()).engine.model_source).toBeUndefined()
      await effortSel.selectOption('high')
      await expect.poll(async () => (await saved()).harness?.effort, SAVED).toBe('high')

      // 다시 기본 모델 — 기본 서브모델을 직접 고른다(강도는 기본 모델도 받으니 남는다)
      await modelSel.selectOption(entry.default_submodel)
      await expect.poll(async () => {
        const e = (await saved()).engine
        return [e.submodel ?? null, e.model_source ?? null]
      }, SAVED).toEqual([entry.default_submodel, null])
      expect((await saved()).harness?.effort).toBe('high')
      if (ROOT) {
        const file = JSON.parse(readFileSync(join(ROOT, 'registry', 'roster', `${ID}.json`), 'utf8'))
        for (const key of ['pty_carries', 'effective_transport', 'effective_harness_mode', 'harness_id', 'agent_class', 'specialized']) expect(file).not.toHaveProperty(key)
      }

      // Chat 의 모델 · 강도 알약이 이 기본을 따르던 단언은 Nabla 의 Chat 화면과 함께 걷었다(D654 - 엔진 채팅은 엔진의 모델 고르기를 쓴다)
    } finally {
      const gone = await request.delete(`${API}/api/registry/roster/${ID}`).catch(() => null)
      if (!gone || !(gone.ok() || gone.status() === 404)) console.warn(`[cleanup] could not delete roster/${ID}.json — remove it by hand`)
    }
  })

  test('a terminal agent says which defaults its launch does not take', async ({ page, request }) => {
    // 실측 표(`PTY_DIALS`)에 없는 다이얼은 터미널 노드에 안 실린다(평탄화가 뺀다, Design §18) — 상세 화면이 그렇게 말한다
    const claude = await (await request.get(`${API}/api/registry/roster/claude`)).json()
    test.skip(claude.effective_transport !== 'pty', 'claude does not run in a terminal on this instance')
    test.skip(!(await isInstalled(request, 'claude')), 'Claude Code is not installed on this computer, so Providers offers Install instead of its page')
    const misses = ['model', 'effort'].filter((d) => !(claude.pty_carries || []).includes(d))
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await openAgentPage(page, claude)                                          // 기본 에이전트라 Providers 의 그 줄로 연다(D769)
    await expect(page.getByTestId('agent-default-model')).toBeVisible()
    const note = page.getByTestId('agent-default-terminal-note')
    if (misses.length) await expect(note).toContainText(`starts with its own ${misses.join(' and ')}`)
    else await expect(note).toHaveCount(0)
  })
})
