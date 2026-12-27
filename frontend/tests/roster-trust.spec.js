// 로스터 가져오기의 신뢰 검토(2026-09-27) — 번들 가져오기(V2-S-5)와 같은 규칙의 화면 몫.
// 자동 등록(사람 없이 돈다)이 하네스 카탈로그의 실측 argv 로 새 모델을 만들면 그 모델은 꺼 둔다. 켜는 길은 에이전트 화면의 Review and enable 이다.
// 사람이 창에서 하나씩 들이던 길(Add agent › Find on this PC)은 그 창과 함께 걷혔다(D699).
//
// 격리 mock 인스턴스 전용 — NABLA_MOCK_E2E=1 과 **그 인스턴스의 NABLA_ROOT** 가 있어야 돈다(없으면 skip). 카탈로그 행을 더하는
// API 가 없어서 스펙이 그 루트의 registry/harnesses.json 에 행 하나를 더했다가 끝에 되돌린다 — 상주 인스턴스의 데이터에는 쓰지 않는다.
// 행의 argv 는 **없는 경로**라 어떤 경우에도 이 기계에서 무엇도 뜨지 않는다. `detect` 는 node — 스펙을 돌리는 기계에 반드시 있어서
// 스캔이 "설치됨·실측됨" 으로 보게 하려는 것뿐이다(models.json·로스터에 node 를 가리키는 편이 없으니 새 실행 선언이 된다).
import { test, expect } from './nablaTest.js'

import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { removeModel } from './cleanup.js'
import { openBaseAgent } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const ROOT = process.env.NABLA_ROOT || ''
const FAKE = 'C:/nabla-roster-not-a-real-tool/fake-agent.exe'

// 카탈로그에 실측된 행 하나를 더한다 — 되돌리는 함수를 돌려준다(파일을 통째로 원래 바이트로)
function addCatalogRow(id) {
  const p = join(ROOT, 'registry', 'harnesses.json')
  const before = readFileSync(p, 'utf-8')
  const doc = JSON.parse(before)
  doc.harnesses.push({
    id, name: `Roster trust ${id}`, detect: 'node', launch: [], inject: 'argv', orca_hosted: false,
    headless: [FAKE, '--prompt', '{prompt}', '--quiet'], measured: true, measured_on: '2026-09-27', source: 'local',
  })
  writeFileSync(p, JSON.stringify(doc, null, 2) + '\n')
  return () => writeFileSync(p, before)
}

const modelRow = async (request, id) => (await (await request.get(`${API}/api/registry/models`)).json()).find((m) => m.id === id)
const named = (id) => new RegExp(id.replaceAll('-', ' '), 'i')          // 화면은 id 를 낱말로 푼 이름을 보인다
const suffix = () => Math.random().toString(36).slice(2, 8)

test.describe('roster import trust review (mock backend)', () => {
  test.skip(!MOCK || !ROOT, 'Writes a harness catalog row into the data root — needs the isolated NABLA_MOCK=1 instance and its NABLA_ROOT.')

  test('auto-register brings a new catalog command in off, says so, and the agent page enables it', async ({ page, request }) => {
    const id = `rtrust-${suffix()}`
    const restore = addCatalogRow(id)                                       // 앱을 열기 **전에** — 앱이 열릴 때의 자동 등록이 집어 간다(D498)
    try {
      const adopted = page.waitForResponse((r) => r.url().endsWith('/api/registry/roster/adopt-all'))
      await page.goto('/')
      const out = await (await adopted).json()
      expect(out.disabled_models).toContain(id)
      // 토스트는 앱 수준이라 어느 탭에서든 서고 6초 뒤 닫힌다 — Agents 를 열기 전에, 응답 바로 뒤에 본다
      await expect(page.getByTestId('toast')).toContainText(/needs? review/)           // `Added {이름} · 1 needs review` (여럿이면 `2 need review`)
      const off = await modelRow(request, id)
      expect(off.available).toBe(false)
      expect(off.unavailable_reason).toMatch(/^Added from the harness catalog/)
      // 자동 등록이 들인 것은 기본 공급자라 홈에 카드가 없다(D769) - Providers 의 제 줄이 상세를 연다
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await openBaseAgent(page, id)
      // 상세 화면이 등록될 명령을 보여 주고, 사람이 그것을 본 뒤에 켠다
      const box = page.getByTestId('agent-model-off')
      await expect(box).toContainText('Turned off')
      await box.getByRole('button', { name: 'Review and enable', exact: true }).click()
      const review = page.getByRole('dialog', { name: named(`Review ${id}`) })
      await expect(review.getByTestId('model-declaration')).toContainText(FAKE)
      await expect(review.getByTestId('model-declaration')).toContainText('--prompt {prompt} --quiet')
      await review.getByRole('button', { name: 'Enable', exact: true }).click()
      await expect(review).toHaveCount(0)
      await expect(box).toHaveCount(0)
      const on = await modelRow(request, id)
      expect(on.unavailable_reason).toBeUndefined()
      expect(String(on.availability_reason || '')).not.toMatch(/^Added from the harness catalog/)
    } finally {
      restore()
      await removeModel(request, id)
    }
  })
})
