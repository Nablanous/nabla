// 실제 인스펙터를 메모리에서 묶어 띄운다. 상주 서비스와 저장된 팀은 쓰지 않는다.
import assert from 'node:assert/strict'
import test, { after, before } from 'node:test'
import { build } from 'esbuild'
import { chromium } from 'playwright'
import { expect } from '@playwright/test'
import { loopEdgeIndices } from '../../src/lib/graph.js'
import { reviewCheckLimit } from '../../src/lib/edgeSettings.js'

const team = (edge = {}) => ({ graph: {
  nodes: [{ id: 'worker' }, { id: 'checker', output_contract: 'structured_json' }],
  edges: [{ from: 'worker', to: 'checker' }, { from: 'checker', to: 'worker', ...edge }],
} })
const retry = { condition: "output.verdict != 'pass'", escalation: { enabled: true }, max_iterations: 2 }

test('only a single active conditional retry has a new-run check limit', () => {
  function limit(doc, index = 1) {
    const { nodes, edges } = doc.graph
    return reviewCheckLimit(doc, index, loopEdgeIndices(nodes, edges))
  }
  assert.equal(limit(team(retry)), 3)
  for (const patch of [{ condition: undefined }, { max_iterations: undefined }, { max_iterations: 1.5 },
    { escalation: undefined }, { escalation: { enabled: false } }]) {
    assert.equal(limit(team({ ...retry, ...patch })), null)
  }
  const forward = team(retry)
  forward.graph.edges = [{ from: 'checker', to: 'worker', ...retry }]
  assert.equal(limit(forward, 0), null)
  const nested = team(retry)
  nested.graph.nodes.push({ id: 'outer' })
  nested.graph.edges.push({ from: 'checker', to: 'outer' }, { from: 'outer', to: 'worker', max_iterations: 2 })
  assert.equal(limit(nested), null)
  for (const [index, patch] of [[0, { dispatch: true }], [1, { is_template: true }], [1, { output_contract: 'prose' }]]) {
    const doc = team(retry)
    Object.assign(doc.graph.nodes[index], patch)
    assert.equal(limit(doc), null)
  }
  assert.equal(limit({ ...team(retry), policy: { orchestration: { mode: 'dynamic' } } }), null)
})

let browser, bundle
before(async () => {
  const built = await build({
    stdin: { resolveDir: import.meta.dirname, loader: 'jsx', contents: `
      import { createRoot } from 'react-dom/client'
      import { EdgeEditor } from '../../src/components/inspector/EdgeEditor.jsx'
      const root = createRoot(document.getElementById('root'))
      window.edits = 0
      window.openEdge = (working) => {
        window.doc = working
        root.render(<EdgeEditor working={working} edgeIndex={1} onDeselect={() => root.render(null)}
          onChange={(next) => { window.edits++; window.openEdge(next) }} />)
      }
    ` },
    bundle: true, write: false, jsx: 'automatic', format: 'iife', platform: 'browser',
  })
  bundle = built.outputFiles[0].text
  browser = await chromium.launch()
})
after(async () => { await browser?.close() })

async function open(t, doc) {
  const page = await browser.newPage()
  t.after(() => page.close())
  await page.setContent('<div id="root"></div>')
  await page.addScriptTag({ content: bundle })
  await page.evaluate((doc) => window.openEdge(doc), doc)
  await page.getByRole('button', { name: /^Advanced/ }).waitFor()
  return page
}

test('opening Advanced and closing a saved edge never materializes defaults or marks an edit', async (t) => {
  for (const value of [undefined, true, false]) {
    const doc = team(retry)
    if (value !== undefined) doc.graph.edges[1].transfer = {
      mode: 'relay', payload: 'full', visibility: { reasoning: value, source_identity: value },
    }
    const page = await open(t, doc)
    await expect(page.getByText(/Raw text can retain/)).toHaveCount(value === false ? 1 : 0)
    await page.getByRole('button', { name: /^Advanced/ }).click()
    for (const name of ['Include the reasoning too', "Show the sending node's name"]) {
      await expect(page.getByRole('switch', { name })).toHaveAttribute('aria-checked', String(value !== false))
    }
    await page.getByRole('button', { name: 'Close', exact: true }).click()
    await expect(page.locator('#root')).toBeEmpty()
    assert.deepEqual(await page.evaluate(() => [window.edits, window.doc]), [0, doc])
  }
})

test('visibility edits are independent and guide raw output users to structured delivery', async (t) => {
  const page = await open(t, team(retry))
  await page.getByRole('button', { name: /^Advanced/ }).click()
  const warning = page.getByText(/Raw text can retain/)
  const reasoning = page.getByRole('switch', { name: 'Include the reasoning too' })
  await reasoning.click()
  await expect(warning).toContainText('JSON fields only')
  assert.deepEqual(await page.evaluate(() => window.doc.graph.edges[1].transfer.visibility), { reasoning: false })
  await reasoning.click()
  await expect(warning).toHaveCount(0)
  await page.getByRole('switch', { name: "Show the sending node's name" }).click()
  await expect(warning).toBeVisible()
  await page.getByLabel('Payload', { exact: true }).selectOption('structured_json')
  await expect(warning).toHaveCount(0)
  await expect(reasoning).toHaveAttribute('aria-checked', 'true')
})

test('a handoff uses parsed JSON when available and a prose sender still needs guidance', async (t) => {
  for (const payload of ['full', 'handoff', 'structured_json']) {
    const doc = team({ ...retry, handoff: { goal: 'Check' },
      transfer: { mode: 'relay', payload, visibility: { reasoning: false } } })
    if (payload === 'structured_json') {
      doc.graph.nodes[1].output_contract = 'prose'
      doc.graph.edges[1].condition = "text contains 'retry'"
    }
    const page = await open(t, doc)
    await expect(page.getByText(/Raw text can retain/)).toHaveCount(payload === 'handoff' ? 0 : 1)
    await page.getByRole('button', { name: /^Advanced/ }).click()
    // 인계가 파싱한 JSON 을 쓴다는 말은 칸 아래 줄이 아니라 Payload 의 ⓘ 카드에 있다
    await expect(page.getByText(/Handoffs use parsed JSON/)).toHaveCount(0)
    await page.getByRole('button', { name: 'About Payload', exact: true }).click()
    await expect(page.getByTestId('info-tip-card')).toContainText('handoffs use parsed objects')
    await expect(page.getByLabel('Payload', { exact: true })).toHaveValue(payload)
    await expect(page.getByText(/not supported/)).toHaveCount(0)
    assert.deepEqual(await page.evaluate(() => [window.edits, window.doc]), [0, doc])
  }
})

test('the editor shows the exact review boundary before save and never raises the cap', async (t) => {
  const page = await open(t, team(retry))
  const failures = page.getByLabel('Failures before asking', { exact: true })
  const cap = page.getByLabel('Max iterations (safety cap)', { exact: true })
  const warning = page.getByText(/Inbox review is unreachable/)
  await expect(failures).toHaveValue('3')
  await expect(page.getByText(/Up to 3 checks per run/)).toBeVisible()
  await expect(warning).toHaveCount(0)
  await cap.fill('1')
  await expect(warning).toContainText('2 or less')
  await cap.fill('2')
  await failures.fill('4')
  await expect(warning).toContainText('3 or less')
  await expect(cap).toHaveValue('2')
  await cap.fill('3')
  await expect(warning).toHaveCount(0)
  await cap.fill('')
  await expect(page.getByText(/checks per run/)).toHaveCount(0)
  await expect(warning).toHaveCount(0)
})
