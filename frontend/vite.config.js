import { realpathSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { nablaRuntimeBuild } from '../runtime/apps/web/vite/nablaNative.ts'

// 원격 접속(tailnet)용 Host 허용 목록. Vite 는 모르는 Host 헤더를 막으므로
// (tailscale serve 가 Host: <pc> 로 프록시하면 "Blocked request" 가 뜬다)
// 접속할 호스트명을 넘겨야 한다. 비면 기본(localhost 전용) 유지. 상주(scripts/windows/serve-frontend.ps1)는 `.env` 의 그 줄을 읽어 넘긴다.
const allowedHosts = (process.env.NABLA_ALLOWED_HOSTS || '')
  .split(',').map((s) => s.trim()).filter(Boolean)

// `/api` 프록시 대상. 기본은 상주 backend(:8000). Playwright 의 팀 실행 시나리오(S2, 2026-09-04)는
// 실모델을 부르지 않으려고 `NABLA_MOCK=1` backend 를 **다른 포트**에 띄우고 두 번째 vite 를
// `NABLA_API_PROXY=http://localhost:8001 npm run dev -- --port 5174` 로 그쪽에 붙인다 — 상주 둘은 그대로 둔다.
const apiProxy = process.env.NABLA_API_PROXY || 'http://localhost:8000'
const frontendRoot = fileURLToPath(new URL('.', import.meta.url))
// 작업 브랜치가 node_modules를 junction으로 공유해도 원래 폰트 자산을 읽는다.
// 홈 전체 대신 의존성의 실제 디렉터리만 추가로 허용한다.
const dependenciesRoot = realpathSync(new URL('./node_modules', import.meta.url))
// 엔진 웹(`runtime/apps/web`)의 소스를 이 앱 묶음에 함께 굽는 조각이다(D685 M3) - 플러그인 · React Compiler 범위 · 별칭 · 상수 · dev 서버가 더 내주는 런타임 폴더.
// Vite · React 플러그인 · Tailwind 는 이 앱의 것 하나씩이고, React Compiler 는 런타임 소스에만 돈다(이 앱의 소스는 그대로 변환된다).
const runtime = nablaRuntimeBuild({ repoRoot: fileURLToPath(new URL('..', import.meta.url)) })

// 글꼴은 woff2 만 싣는다 - `@font-face` 의 `src` 에 woff2 가 있으면 woff · ttf 폴백을 지운다(fontsource · KaTeX). 앱이 뜨는 브라우저(Chromium · Safari · Firefox)는 모두 woff2 를 읽는다.
// 설정 파일 하나만 복사하는 시험(test_dev_server_fs.py)이 있어 플러그인은 여기에 둔다.
const woff2Only = {
  postcssPlugin: 'nabla-woff2-only',
  Once(root, { list }) {
    root.walkAtRules('font-face', (face) => {
      face.walkDecls('src', (decl) => {
        const sources = list.comma(decl.value)
        const woff2 = sources.filter((source) => /\.woff2\b|format\(\s*['"]?woff2/.test(source))
        if (woff2.length && woff2.length < sources.length) decl.value = woff2.join(', ')
      })
    })
  },
}

// 에이전트 로고 매니페스트(D503)의 정본은 출처 · 조건까지 든 파일이고 화면이 읽는 것은 그리는 칸뿐이다 - 빌드에서만 나머지를 덜어 낸다(원본 파일은 그대로다).
// 남기는 칸은 `lib/agentLogos.js` 의 `build` 가 읽는 것이다.
const LOGO_FIELDS = ['name', 'tone', 'color', 'tile', 'scale', 'fill', 'flip', 'app', 'files', 'glyph']
const slimLogoManifest = {
  name: 'nabla-slim-logo-manifest',
  apply: 'build',
  enforce: 'pre',
  transform(code, id) {
    if (!id.split('?')[0].replaceAll('\\', '/').endsWith('/assets/agent-logos/MANIFEST.json')) return null
    const { fallback, ids, logos } = JSON.parse(code)
    const pick = (logo) => Object.fromEntries(LOGO_FIELDS.filter((field) => field in logo).map((field) => [field, logo[field]]))
    const slim = Object.fromEntries(Object.entries(logos).map(([key, logo]) => [key, pick(logo)]))
    return { code: JSON.stringify({ fallback, ids, logos: slim }), map: null }
  },
}

// 첫 화면이 차례로 읽는 세 입구(진입점 → 앱 → Chat 의 런타임)와 그 묶음(D758). 입구에서 정적 import 로 닿는 모듈은 그 입구를 읽는 순간 모두 필요한데, 번들러는 그것을
// "어느 화면들이 함께 쓰는가" 마다 갈라 첫 화면이 작은 파일 400개를 하나씩 받았다. 입구마다 그 의존까지 한 덩어리로 묶는다(앞 입구의 것은 앞 덩어리에 든다) - 늦게 읽는
// 화면의 덩어리는 그대로 갈라져 있다. 번들러가 통 파일까지 따라가 lucide 의 아이콘이 모두 들어오지만(첫 화면 코드의 8%), 재 보면 골라 담은 묶음과 뜨는 시간이 같다.
// D927: 첫 그림에 바로 서는 `_chat` 경로(`ChatView`)까지 한 덩어리로 묶어 작은 파일들의 HTTP/1.1 줄서기를 없앤다.
const ENTRIES = {
  boot: './src/main.jsx',
  app: './src/App.jsx',
  chat: '../runtime/apps/web/src/nabla/native.tsx',
  'chat-view': '../runtime/apps/web/src/components/ThreadRouteView.tsx',
}
const entryPaths = new Map()             // 입구 → 실제 경로. 설정을 읽을 때가 아니라 처음 견줄 때 푼다(설정 파일만 복사하는 시험에는 그 파일들이 없다)
const comparable = (file) => (process.platform === 'win32' ? file.toLowerCase() : file)
const sameModule = (id, rel) => {
  if (!entryPaths.has(rel)) entryPaths.set(rel, comparable(realpathSync.native(new URL(rel, import.meta.url))))
  return comparable(path.normalize(id)) === entryPaths.get(rel)
}
const startupGroups = Object.entries(ENTRIES).map(([name, rel], index) => ({ name, test: (id) => sameModule(id, rel), priority: 40 - index * 10 }))

// 런타임의 effect 는 정의 수천 개마다 "어디서 정의됐나"를 스택으로 뜬다 - 묶음을 읽는 시간의 절반이고, 압축된 한 줄에서는 뜻이 없는 자리다. effect 는 `Error.stackTraceLimit` 이
// 0 이면 뜨지 않으므로 이 묶음을 평가하는 동안만 끈다(묶음의 평가는 마이크로태스크보다 먼저 끝난다 - 도중에 던져도 돌아온다). 부르는 자리의 스택은 그대로 남는다.
const QUIET_DEFINITIONS = 'typeof Error.stackTraceLimit=="number"&&(l=>{Error.stackTraceLimit=0;queueMicrotask(()=>{Error.stackTraceLimit=l})})(Error.stackTraceLimit);'

// 진입점(main.jsx)은 App 을 동적으로 읽는다(test_app_code_split.py) - 앱 덩어리를 진입 덩어리와 함께 받게 미리 알린다. 실행은 그대로 그 `import()` 가 한다.
const preloadApp = {
  name: 'nabla-preload-app',
  apply: 'build',
  transformIndexHtml: {
    order: 'post',
    handler(_html, ctx) {
      const app = Object.values(ctx.bundle || {}).find((chunk) => chunk.type === 'chunk' && chunk.moduleIds.some((id) => sameModule(id, ENTRIES.app)))
      return app ? [{ tag: 'link', attrs: { rel: 'modulepreload', crossorigin: true, href: `/${app.fileName}` }, injectTo: 'head' }] : []
    },
  },
}

// 빌드한 화면을 내는 서버(`vite preview`)의 규칙 - 백엔드의 `static_ui.py` 와 같다: 이름에 내용 해시가 든 묶음은 한 번 받으면 다시 묻지 않고, 없는 묶음은 404 다
// (`index.html` 로 답하면 그 HTML 이 그 이름으로 캐시에 굳는다). 이 PC 의 브라우저에는 압축하지 않는다 - 루프백에서는 압축하는 시간만 남는다. 앞에 선 프록시
// (`tailscale serve` 등)가 넘긴 요청은 그대로 압축한다.
const previewAssets = {
  name: 'nabla-preview-assets',
  configurePreviewServer(server) {
    const dist = path.resolve(server.config.root, server.config.build.outDir)
    server.middlewares.use('/assets', (req, res, next) => {
      let file = null
      try { file = path.join(dist, 'assets', decodeURIComponent(req.url.split('?')[0])) } catch { /* 깨진 주소 */ }
      if (!file?.startsWith(path.join(dist, 'assets') + path.sep) || !statSync(file, { throwIfNoEntry: false })?.isFile()) {
        res.writeHead(404, { 'Cache-Control': 'no-store', 'Content-Type': 'text/plain' }).end('Not found')
        return
      }
      res.setHeader('Cache-Control', 'public, max-age=31536000, immutable')
      if (!req.headers['x-forwarded-for']) delete req.headers['accept-encoding']
      next()
    })
  },
}

export default defineConfig({
  plugins: [slimLogoManifest, preloadApp, previewAssets, ...runtime.plugins, react({ compiler: runtime.reactCompiler }), tailwindcss()],
  css: { postcss: { plugins: [woff2Only, ...runtime.postcss] } },
  define: runtime.define,
  resolve: runtime.resolve,
  worker: runtime.worker,
  build: {
    // 작은 글꼴도 CSS 에 data URL 로 박지 않는다 - 박으면 그 글자를 안 쓰는 화면도 스타일시트와 함께 받는다.
    assetsInlineLimit: (file) => (/\.(woff2?|ttf)$/.test(file) ? false : undefined),
    rolldownOptions: {
      output: {
        // 압축이 꾸러미의 고지 주석(`@license` · `/*!`)을 지우지 않게 한다 - 예전 빌드(esbuild)처럼 React · xterm 의 고지가 묶음에 남는다.
        comments: { legal: true, annotation: false, jsdoc: false },
        // 파일 이름의 해시 글자 · 덩어리 이름은 런타임 조각이 정한다 - 빌드 끝의 재명명 검사(D224)가 묶음 전체를 잰다.
        ...runtime.output,
        codeSplitting: { groups: startupGroups },
        intro: (chunk) => (chunk.name === 'chat' || chunk.name === 'chat-view' ? QUIET_DEFINITIONS : ''),
      },
    },
  },
  // 의존성 스캔의 입구는 앱 하나다. 스캔이 동적 import 까지 다 찾으므로 첫 요청이 모듈 전체의 크롤을 기다릴 까닭이 없다(`holdUntilCrawlEnd`).
  optimizeDeps: { entries: ['index.html'], holdUntilCrawlEnd: false },
  server: {
    port: 5173,
    // 앱의 문서는 어떤 틀에도 들지 않는다 - 까닭은 `backend/front_door.py` 의 `NO_FRAMES` 에 있다. `vite preview` 도 이 값을 물려받는다.
    headers: { 'Content-Security-Policy': "frame-ancestors 'none'", 'X-Frame-Options': 'DENY' },
    // 서버가 뜨자마자 첫 화면의 모듈을 변환해 둔다 - 첫 요청이 수백 개 모듈의 변환을 기다리지 않는다.
    warmup: { clientFiles: ['./src/main.jsx', './src/App.jsx'] },
    // 허용 목록은 앱 뿌리와 의존성의 실제 폴더, 그리고 엔진 웹이 읽는 런타임 폴더(`runtime/apps/web` · `packages` · `assets` · 의존성)뿐이다. Vite 의 기본(`searchForWorkspaceRoot`)은
    // 윗 폴더에서 작업공간 표지(`pnpm-workspace.yaml` · `lerna.json` · `package.json` 의 `workspaces`)를 만나면 거기까지 넓어지고, 그러면 `/@fs/` 로 백엔드 · 설정 소스까지 내준다.
    fs: { allow: [frontendRoot, dependenciesRoot, ...runtime.fsAllow], deny: ['.env', '.env.*', '*.{crt,pem}', '**/.git/**'] },
    // Playwright 산출물의 변경으로 앱 화면을 다시 읽지 않는다.
    watch: {
      ignored: ['**/test-results/**', '**/playwright-report/**'],
    },
    ...(allowedHosts.length ? { allowedHosts } : {}),
    proxy: {
      '/api': { target: apiProxy, ws: true, changeOrigin: true },
    },
  },
})
