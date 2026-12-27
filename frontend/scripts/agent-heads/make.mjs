// 특화 에이전트의 머리 그림을 짓는다(D856). 앱은 다 지은 그림만 싣는다 - 모양(shapes.js)이나 얼굴(src/lib/agentFaces.js)을 더하거나 고쳤을 때만 돌린다.
//   cd frontend && node scripts/agent-heads/make.mjs [--heads cube,cat] [--seats]
// 쓰는 것: src/assets/agent-heads/<모양>-<색>.webp 와 src/lib/agentHeads.js. `--seats` 는 그림은 두고 자리만 다시 잰다(얼굴만 더했을 때).
// WebGPU 가 되는 Chrome 이 있어야 한다. 머리 하나에 몇 초다.
import { createServer } from 'node:http'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, extname, join, normalize } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { chromium } from 'playwright-core'
import { FACES, FACE_COLORS, eyeFit } from '../../src/lib/agentFaces.js'

const ROOT = normalize(join(dirname(fileURLToPath(import.meta.url)), '../..'))
const PICTURES = join(ROOT, 'src/assets/agent-heads')
const SEATS = join(ROOT, 'src/lib/agentHeads.js')
const LARGEST = eyeFit(0)[1]                       // 가장 작은 얼굴에서 눈을 키우는 만큼 - 그보다 넉넉한 유리는 적지 않는다
const TYPES = { '.js': 'text/javascript', '.webp': 'image/webp' }
const COLORS = [...FACE_COLORS.keys()]
const flag = (name) => { const at = process.argv.indexOf(`--${name}`); return at < 0 ? null : process.argv[at + 1] }

const server = createServer((req, res) => {
  const { pathname } = new URL(req.url, 'http://localhost')
  if (pathname === '/') return res.writeHead(200, { 'content-type': 'text/html' }).end(`<script type="module" src="/scripts/agent-heads/studio.js?colors=${COLORS}"></script>`)
  const file = normalize(join(ROOT, pathname))
  if (!file.startsWith(ROOT) || !existsSync(file)) return res.writeHead(404).end()
  res.writeHead(200, { 'content-type': TYPES[extname(file)] || 'application/octet-stream' }).end(readFileSync(file))
})
await new Promise((ok) => server.listen(0, '127.0.0.1', ok))
const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--ignore-gpu-blocklist', '--force_high_performance_gpu', '--enable-unsafe-webgpu'] })
try {
  const page = await browser.newPage()
  page.on('pageerror', (error) => console.error(error.message.slice(0, 600)))
  await page.goto(`http://localhost:${server.address().port}/`)
  await page.waitForFunction(() => window.ready, null, { timeout: 15_000 })
  const shapes = await page.evaluate(() => window.studio.shapes)
  const asked = flag('heads')?.split(',') || shapes
  const seats = existsSync(SEATS) ? { ...(await import(pathToFileURL(SEATS).href)).HEAD_SEATS } : {}
  const faces = Object.fromEntries([...FACES].map(([id, { eyes }]) => [id, eyes]))
  mkdirSync(PICTURES, { recursive: true })
  for (const name of asked) {
    let bytes = 0
    if (name !== 'classic' && !process.argv.includes('--seats')) {
      await page.evaluate((one) => window.studio.take(one, { size: 640, spp: 768 }), name)
      for (const color of COLORS) {
        const data = Buffer.from(await page.evaluate(([one, tint]) => window.studio.picture(one, tint, 256, 0.9), [name, color]), 'base64')
        writeFileSync(join(PICTURES, `${name}-${color}.webp`), data)
        bytes += data.length
      }
    }
    await page.evaluate((one) => window.studio.take(one, { size: 256, spp: 16 }), name)
    const [x, y, size] = await page.evaluate((one) => window.studio.seat(one), name)
    const most = await page.evaluate(([one, all]) => window.studio.fits(one, all), [name, faces])
    seats[name] = { at: [x, y], size, tight: Object.fromEntries(Object.entries(most).filter(([, room]) => room < LARGEST * size).map(([id, room]) => [id, +room.toFixed(2)])) }
    console.log(name.padEnd(8), bytes ? `${Math.round(bytes / 1024)} KB` : '', `${Object.keys(seats[name].tight).length} of ${FACES.size} faces made smaller`)
  }
  const rows = shapes.filter((name) => seats[name]).map((name) => {
    const { at, size, tight } = seats[name]
    return `  ${name}: { at: [${at.join(', ')}], size: ${size}, tight: { ${Object.entries(tight).map(([id, room]) => `${id}: ${room}`).join(', ')} } },`.replace('{  }', '{}')
  })
  writeFileSync(SEATS, `// 머리마다 얼굴이 서는 자리(그림 너비의 %)와 크기, 그 유리에 다 들어가지 않아 줄일 얼굴(D856). scripts/agent-heads/make.mjs 가 짓는다 - 손으로 고치지 않는다.
export const HEAD_SEATS = {
${rows.join('\n')}
}
`)
} finally {
  await browser.close()
  server.close()
}
