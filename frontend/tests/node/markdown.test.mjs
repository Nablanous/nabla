// 답의 수식과 링크(components/Markdown.jsx) - KaTeX 조각을 받는 동안과 받지 못한 판을 실제 부품과 나눠 담은 번들로 잰다.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const ORIGIN = 'http://harness.test'
const TEXT = 'Euler $e^{i\\pi} = -1$ and a price of $20.\n\n$$\n\\int_0^1 x\\,dx\n$$'

const files = new Map()
let browser = null

before(async () => {
  const entry = [
    "import React from 'react'",
    "import { createRoot } from 'react-dom/client'",
    `import Markdown from ${JSON.stringify(path.join(FRONTEND_DIR, 'src/components/Markdown.jsx'))}`,
    'window.__render = (text) => createRoot(document.getElementById("root")).render(React.createElement(Markdown, null, text))',
  ].join('\n')
  const built = await build({
    stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx', sourcefile: 'entry.jsx' },
    bundle: true, write: false, splitting: true, format: 'esm', outdir: 'out', platform: 'browser', jsx: 'automatic',
    loader: { '.css': 'empty' }, define: { 'process.env.NODE_ENV': '"production"' },
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
  })
  for (const file of built.outputFiles) files.set(`/${path.basename(file.path)}`, file.text)
  browser = await chromium.launch({ headless: true })
})

after(async () => { if (browser) await browser.close() })

/** 첫 조각들을 받은 뒤의 조각 청(KaTeX)은 `chunk` 가 정한다 */
async function open(t, chunk, text = TEXT) {
  const page = await browser.newPage()
  t.after(() => page.close())
  let first = true
  await page.route(`${ORIGIN}/**`, async (route) => {
    const name = new URL(route.request().url()).pathname
    if (name === '/') return route.fulfill({ contentType: 'text/html', body: '<!doctype html><div id="root"></div><script type="module" src="/stdin.js"></script>' })
    if (!first) await chunk.gate
    if (!first && chunk.fail) return route.abort('failed')
    return route.fulfill({ contentType: 'text/javascript', body: files.get(name) || '' })
  })
  await page.goto(`${ORIGIN}/`)
  await page.waitForFunction(() => typeof window.__render === 'function')
  first = false
  await page.evaluate((it) => window.__render(it), text)
  return page
}

test('emphasis closes before Korean particles without changing English or code', async (t) => {
  const page = await open(t, {}, [
    '**"네가 해"**라고만 하세요', '**“네가 해”**라고만', '**저장(Save)**을 누르세요',
    '**끝났습니다.**라고 나옵니다', '**`코드`**를 봅니다', '**[링크](https://a.b)**를', '*"기울임"*은',
    '**Save.**then', '```\n**저장(Save)**을\n```',
  ].join('\n\n'))
  await page.locator('pre').waitFor()
  assert.deepEqual(await page.locator('strong').allTextContents(), [
    '"네가 해"', '“네가 해”', '저장(Save)', '끝났습니다.', '코드', '링크',
  ])
  assert.equal(await page.locator('strong code').textContent(), '코드')
  assert.equal(await page.locator('strong a').getAttribute('href'), 'https://a.b')
  assert.equal(await page.locator('em').textContent(), '"기울임"')
  assert.equal(await page.locator('p').last().textContent(), '**Save.**then')
  assert.equal(await page.locator('pre').textContent(), '**저장(Save)**을\n')
})

describe('Markdown math while KaTeX loads', () => {
  test('a placeholder stands where the formula goes until KaTeX arrives', async (t) => {
    let release = null
    const page = await open(t, { gate: new Promise((resolve) => { release = resolve }) })
    await page.locator('.math-pending').first().waitFor()
    assert.equal(await page.locator('.math-pending').count(), 2)
    assert.equal(await page.locator('code, pre').count(), 0)
    assert.match(await page.locator('#root').textContent(), /a price of \$20\./)
    release()
    await page.locator('.katex').first().waitFor()
    assert.equal(await page.locator('.math-pending').count(), 0)
  })

  test('the source stays readable as code when KaTeX cannot be loaded', async (t) => {
    const page = await open(t, { gate: Promise.resolve(), fail: true })
    await page.locator('code.language-math').first().waitFor()
    assert.equal(await page.locator('code.language-math').count(), 2)
    assert.equal(await page.locator('.math-pending, .katex').count(), 0)
    assert.match(await page.locator('#root').textContent(), /e\^\{i\\pi\} = -1/)
  })
})

describe('Markdown links', () => {
  test('a web page opens apart and a file stays words, so no click takes Nabla away', async (t) => {
    const files = '[the page](file:///C:/shop/docs/faq.md), [its copy](C:/shop/faq.md), [the next one](docs/next.md)'
    const page = await open(t, {}, `See [the site](https://example.com/a), ${files} and [us](mailto:us@example.com).[^1]\n\n[^1]: A note.`)
    await page.locator('.markdown').waitFor()
    assert.match(await page.locator('.markdown').textContent(), /See the site, the page, its copy, the next one and us\./)
    const links = await page.locator('a').evaluateAll((all) => all.map((a) => [a.textContent, a.getAttribute('href'), a.target, a.rel]))
    assert.deepEqual(links, [
      ['the site', 'https://example.com/a', '_blank', 'noopener noreferrer'],
      ['us', 'mailto:us@example.com', '', ''],
      ['1', '#user-content-fn-1', '', ''],
      ['↩', '#user-content-fnref-1', '', ''],
    ])
  })
})

describe('Markdown pictures', () => {
  test('a picture on another site is fetched only after its button is pressed', async (t) => {
    const src = 'https://pictures.example.com/chart.png?said=secret'
    const asked = []
    const page = await open(t, {}, `![Sales](${src})\n\n![Dot](${ORIGIN}/dot.png)`)
    page.on('request', (request) => asked.push(request.url()))
    await page.route('https://pictures.example.com/**', (route) => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>' }))
    const load = page.getByRole('button', { name: 'Load picture from pictures.example.com' })
    await load.waitFor()
    assert.deepEqual(await page.locator('img').evaluateAll((all) => all.map((img) => img.alt)), ['Dot'])
    assert.equal(asked.includes(src), false)
    await load.click()
    await page.getByRole('img', { name: 'Sales' }).waitFor()
    assert.equal(asked.includes(src), true)
    assert.equal(await load.count(), 0)
  })
})
