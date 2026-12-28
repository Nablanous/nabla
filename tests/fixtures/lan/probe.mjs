// 시험용 하네스(tests/surface/test_lan_listener_e2e.py · test_lan_mcp_unreachable.py) - **실제 `vite preview`** 에 LAN 리스너 설정(frontend/lan/)을 꽂아 띄우고, 파이썬이 만든 원시
// 요청을 TLS 소켓으로 보낸 결과를 JSON 한 덩어리로 돌려준다. 판정은 파이썬이 한다. 인자: 명세 JSON 파일 경로 하나.
//
// 명세: { frontend, root, dist, cert, key, bind, port, backendPort, hostnames, origins, mode?, requests: [{id, raw, kind?}], override?, timeoutMs? }
//   - requests[].raw 는 요청 전문 문자열(CRLF 포함). kind 'plain' 은 TLS 없이 같은 포트에 보낸다(평문이 받아들여지지 않는지 본다).
//   - override 가 있으면 명령줄이 설정을 덮은 것처럼 preview 옵션에 합친다 - 시작이 거절되는지(`started: false`)를 잰다.
//   - mode 'tailnet'(LP2, D482)이면 리스너를 tailnet 모드로 띄운다 - 평문(인증서 없음)이고 `origins[0]` 이 공개 출처다. 요청은 tailscaled 처럼 kind 'plain' 으로 보내고, kind 'tls' 는
//     평문 리스너에 TLS 로 말을 걸어 본다(TLS 가 없다는 것을 잰다).
// 출력(stdout 한 줄): { started: true, results: { [id]: {status, statusLine, headers, body} | {error} | {timeout: true} } } 또는 { started: false, error }.
import { readFileSync } from 'node:fs'
import net from 'node:net'
import path from 'node:path'
import tls from 'node:tls'
import { pathToFileURL } from 'node:url'

const spec = JSON.parse(readFileSync(process.argv[2], 'utf8'))
const load = (relative) => import(pathToFileURL(path.join(spec.frontend, relative)).href)
const { createLogger, preview } = await load('node_modules/vite/dist/vite/node/index.js')
const { APP_TYPE, lanGuardPlugin, lanPreview } = await load('lan/previewGuard.js')

const emit = (value) => process.stdout.write(JSON.stringify(value) + '\n')

function dechunk(text) {
  let out = ''
  let at = 0
  while (at < text.length) {
    const lineEnd = text.indexOf('\r\n', at)
    if (lineEnd === -1) break
    const size = parseInt(text.slice(at, lineEnd), 16)
    if (!Number.isFinite(size) || size === 0) break
    out += text.slice(lineEnd + 2, lineEnd + 2 + size)
    at = lineEnd + 2 + size + 2
  }
  return out
}

// 최종 응답만 읽는다 - `Expect: 100-continue` 요청은 중간 응답(100 Continue · 102 · 103)을 먼저 받는다. 101(업그레이드 수락)은 최종 응답이다.
const INTERIM = /^HTTP\/1\.[01] (1\d\d)[^\r\n]*\r\n(?:[^\r\n]+\r\n)*\r\n/

function finalResponse(text) {
  for (;;) {
    const interim = INTERIM.exec(text)
    if (!interim || interim[1] === '101') return text
    text = text.slice(interim[0].length)
  }
}

function parse(buffer) {
  const text = finalResponse(buffer.toString('latin1'))
  const split = text.indexOf('\r\n\r\n')
  if (split === -1) return { status: null, raw: text.slice(0, 300) }
  const head = text.slice(0, split).split('\r\n')
  const headers = {}
  for (const line of head.slice(1)) {
    const colon = line.indexOf(':')
    if (colon === -1) continue
    const name = line.slice(0, colon).trim().toLowerCase()
    const value = line.slice(colon + 1).trim()
    headers[name] = name in headers ? [].concat(headers[name], value) : value
  }
  let body = text.slice(split + 4)
  if (/chunked/i.test(String(headers['transfer-encoding'] ?? ''))) body = dechunk(body)
  return { status: Number(/^HTTP\/1\.[01] (\d{3})/.exec(head[0])?.[1] ?? 0), statusLine: head[0], headers, body: Buffer.from(body, 'latin1').toString('utf8') }
}

function exchange({ raw, kind }) {
  return new Promise((resolve) => {
    const chunks = []
    let settled = false
    const timer = setTimeout(() => finish({ timeout: true }), spec.timeoutMs ?? 8000)
    const socket = kind === 'plain'
      ? net.connect({ host: spec.bind, port: spec.port })
      : tls.connect({ host: spec.bind, port: spec.port, ca: spec.cert ? readFileSync(spec.cert) : undefined, servername: 'lan-test.invalid' })
    function finish(extra) {
      if (settled) return
      settled = true
      clearTimeout(timer)
      socket.destroy()
      resolve(extra?.error || extra?.timeout ? { ...parse(Buffer.concat(chunks)), ...extra } : parse(Buffer.concat(chunks)))
    }
    socket.on(kind === 'plain' ? 'connect' : 'secureConnect', () => socket.write(raw))
    socket.on('data', (chunk) => {
      chunks.push(chunk)
      // 업그레이드가 받아들여지면(101) 연결이 열린 채 남는다 - 머리를 받은 시점에 끝낸다
      if (/^HTTP\/1\.1 101 /.test(Buffer.concat(chunks).toString('latin1')) && Buffer.concat(chunks).includes('\r\n\r\n')) finish()
    })
    socket.on('end', () => finish())
    socket.on('close', () => finish())
    socket.on('error', (err) => finish({ error: err.code ?? String(err.message) }))
  })
}

const settings = spec.mode === 'tailnet'
  ? { mode: 'tailnet', bind: spec.bind, port: spec.port, hostnames: spec.hostnames, origins: spec.origins, publicOrigin: spec.origins[0] }
  : { mode: 'lan', bind: spec.bind, port: spec.port, hostnames: spec.hostnames, origins: spec.origins, cert: spec.cert, key: spec.key }
const options = { ...lanPreview(settings, { port: spec.port, backendPort: spec.backendPort }), ...(spec.override ?? {}) }
let server
const logs = []
try {
  server = await preview({
    configFile: false, root: spec.root, logLevel: 'silent', appType: APP_TYPE, build: { outDir: spec.dist },
    customLogger: spec.captureLogs ? {
      ...createLogger('silent'),
      error(message, options) { logs.push({ message, options, errorMessage: options?.error?.message, errorStack: options?.error?.stack }) },
    } : undefined,
    plugins: [lanGuardPlugin(settings, { port: spec.port })], preview: options,
  })
} catch (error) {
  emit({ started: false, error: String(error?.message ?? error) })
  process.exit(0)
}
const results = {}
for (const request of spec.requests ?? []) results[request.id] = await exchange(request)
emit({ started: true, results, logs })
await server.close()
process.exit(0)
