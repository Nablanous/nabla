// 사무실 LAN 리스너(LAN 파일럿 LP1)의 `vite preview` 접착 - 모든 요청의 문 하나와, 백엔드로 나가는 요청에 신호를 새로 붙이는 자리. vite 를 import 하지 않는다.
//
// 지키는 선 (설정 `vite.lan.config.js` 가 이 모듈 둘을 꽂는다):
// 1. 모든 HTTP 요청이 프록시 · 정적 파일보다 먼저 `httpGate` 를 지난다 - 금지 머리 · 낯선 Host · 낯선 Origin 은 403, `/api` 에 걸리는 대상이 `allowedPath` 밖이면 404.
// 2. WS 업그레이드는 connect 미들웨어를 지나지 않는다 - `httpServer` 의 'upgrade' 에 **맨 앞으로** 끼운 `upgradeGate` 가 같은 검사를 하고(업그레이드는 몸통 없는 GET 이어야 한다), 거절하면
//    소켓에 응답을 쓰고 닫은 뒤 `req.url` 을 프록시가 모르는 값으로 바꿔 Vite 의 업그레이드 처리기가 이 요청을 넘기지 못하게 한다(안 하면 거절한 요청이 백엔드로 간다).
// 3. 백엔드로 나가는 요청의 신호 셋(표식 · XFF 하나 · proto)은 위 두 문이 요청을 통과시킨 **그 자리에서** `req.headers` 에 쓴다 - http-proxy 의 `setupOutgoing` 이 이 객체를 그대로 복사해
//    나가는 요청의 머리로 삼는다. 프록시 이벤트(`proxyReq` · `proxyReqWs`)에 `setHeader` 로 거는 길은 쓰지 않는다: `Expect` 머리가 있으면 Node 가 머리 덩어리를 요청 생성자에서 이미 내보내서
//    HTTP 는 `proxyReq` 이벤트가 아예 나오지 않아 신호 없이 나가고, WS 는 `setHeader` 가 ERR_HTTP_HEADERS_SENT 를 던져 리스너 프로세스가 죽는다(D473 - 독립 리뷰 1회차가 HTTP 쪽을 짚었고 WS 쪽은 고치며 재현했다).
//    `stamp` 는 검사를 다시 통과한 요청에만 값을 주고, 못 받으면(상대 주소를 읽지 못함) 그 요청을 거절한다 - 신호 없이 나가는 요청은 없다.
// 4. host · port · HTTPS 가 설정과 다르면(명령줄이 설정을 덮은 경우) 소켓을 열기 전에 시작을 거절한다 - LAN 모드는 HTTPS 여야 하고 tailnet 모드는 평문이어야 한다.
//
// tailnet 모드(LP2, D482 - `settings.mode === 'tailnet'`)는 위 넷을 그대로 쓰고 셋만 다르다. 검사는 tailscaled 의 모양(`inspectTailnet`)이고, 신호는 `stampTailnet` 이 주며(표식 값 `tailnet`,
// XFF 는 tailscaled 가 준 tailnet 주소, 있으면 `X-Nabla-Tailnet-Login`), 문이 신호를 쓰기 전에 받아들인 tailscaled 머리(`TAILSCALED_HEADERS`)를 `req.headers` 에서 지운다 - 백엔드에는 리스너의
// 신호만 간다. 바인드는 `127.0.0.1:5443` 의 평문이다(TLS 는 tailscaled 가 443 에서 끝낸다).

import { readFileSync } from 'node:fs'
import { DETAILS, TAILSCALED_HEADERS, allowedPath, inspect, inspectTailnet, reachesApiProxy, refuse, stamp, stampTailnet } from './ingressHeaders.js'
import { BACKEND_PORT, LISTENER_SOURCE, LanConfigError } from './settings.js'

export const PROXY_CONTEXT = '/api'
// 'mpa' 는 SPA 폴백이 없다 - 이 리스너는 `/` 와 빌드된 자산만 내고, 그 밖의 `/api` 밖 경로(`/health` · `/mcp` · `/openapi.json` · `/docs` …)는 화면 HTML 이 아니라 진짜 404 다.
// 앱은 경로 라우팅이 없다(탭은 상태, 링크 토큰은 해시)라 폴백이 필요하지 않다. 설정과 시험 하네스가 같은 값을 쓴다.
export const APP_TYPE = 'mpa'
// 거절한 업그레이드 요청에 심는 대상 - Vite 의 프록시 context(`/api`)에 걸리지 않는다
const REFUSED_URL = '/__nabla_refused__'
const REASON = { 400: 'Bad Request', 403: 'Forbidden', 404: 'Not Found' }
const declaresBody = (headers) => headers['transfer-encoding'] !== undefined || Number(headers['content-length'] ?? 0) > 0

function reply(res, status, detail) {
  const body = JSON.stringify({ detail })
  res.statusCode = status
  res.setHeader('Content-Type', 'application/json')
  res.setHeader('Content-Length', Buffer.byteLength(body))
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('Connection', 'close')           // 읽지 않은 본문이 다음 요청으로 번지지 않게
  res.end(body)
}

function refuseSocket(socket, status, detail) {
  const body = JSON.stringify({ detail })
  socket.on('error', () => {})
  socket.end(`HTTP/1.1 ${status} ${REASON[status] ?? 'Forbidden'}\r\nContent-Type: application/json\r\nContent-Length: ${Buffer.byteLength(body)}\r\n`
    + `Cache-Control: no-store\r\nConnection: close\r\n\r\n${body}`)
}

/** 검사 · 신호 붙이기 · 거절의 함수 넷. `port` 는 LAN 모드의 Host 포트 검사에 쓴다(설정은 5173, 시험은 임시 포트). tailnet 모드의 Host 는 포트가 없거나 443 이다(tailscaled 가 원래 Host 를 넘긴다). */
export function createGuard(settings, { port = settings.port } = {}) {
  const tailnet = settings.mode === 'tailnet'
  const options = { hostnames: settings.hostnames, origins: settings.origins, port }
  const look = (req) => (tailnet ? inspectTailnet : inspect)(req.rawHeaders, options)

  const judge = (req) => {
    const seen = look(req)
    if (!seen.ok) return seen
    if (reachesApiProxy(req.url) && !allowedPath(req.url)) return { ok: false, status: 404, detail: DETAILS.path }
    return { ok: true }
  }

  const judgeUpgrade = (req) => {
    const seen = look(req)
    if (!seen.ok) return seen
    // WS 열기 핸드셰이크는 몸통 없는 GET 이다. 몸통을 선언한 업그레이드(Node 는 이것도 'upgrade' 로 넘긴다)는 프록시가 몸통 없이 백엔드로 보내 백엔드가 남은 바이트를 영원히 기다리게 되니 여기서 거절한다.
    if (req.method !== 'GET' || declaresBody(req.headers)) return refuse('upgrade')
    if (String(req.headers.upgrade ?? '').toLowerCase() !== 'websocket') return { ok: false, status: 400, detail: DETAILS.upgrade }
    if (!reachesApiProxy(req.url) || !allowedPath(req.url)) return { ok: false, status: 404, detail: DETAILS.path }
    return { ok: true }
  }

  // 통과한 요청에 신호 셋을 쓴다. 검사는 `rawHeaders`(들어온 그대로)로 하고 쓰는 것은 `headers`(프록시가 복사하는 객체)라 둘이 서로를 건드리지 않는다.
  // 클라이언트의 같은 이름 머리는 `inspect` 가 이미 거절했으므로 덮어쓸 것이 없다. 상대 주소를 못 읽으면 false - 호출한 문이 그 요청을 거절한다.
  // tailnet 모드는 받아들인 tailscaled 머리를 먼저 지운다(`TAILSCALED_HEADERS` - 그 밖의 전달 · 신원 머리는 `inspectTailnet` 이 이미 거절했다). 그 뒤 쓰는 XFF · proto 는 리스너의 값이다.
  const applyStamp = (req) => {
    const signals = tailnet ? stampTailnet(req.rawHeaders, options) : stamp(req.rawHeaders, req.socket?.remoteAddress, options)
    if (!signals) return false
    if (tailnet) for (const name of TAILSCALED_HEADERS) delete req.headers[name]
    Object.assign(req.headers, signals)
    return true
  }

  return {
    options,
    judge,
    judgeUpgrade,
    applyStamp,
    httpGate(req, res, next) {
      const verdict = judge(req)
      if (!verdict.ok) {
        reply(res, verdict.status, verdict.detail)
        return
      }
      if (!applyStamp(req)) {
        const failed = refuse('address')
        reply(res, failed.status, failed.detail)
        return
      }
      next()
    },
    upgradeGate(req, socket) {
      const verdict = judgeUpgrade(req)
      const final = verdict.ok && !applyStamp(req) ? refuse('address') : verdict
      if (final.ok) return
      req.url = REFUSED_URL
      refuseSocket(socket, final.status, final.detail)
    },
  }
}

/**
 * `preview` 옵션 - 호스트 하나 · 고정 포트 · `/api` 프록시 하나. LAN 모드는 5173 의 HTTPS, tailnet 모드는 `127.0.0.1:5443` 의 평문이다(TLS 는 tailscaled 가 끝낸다 - 평문이면 Vite 자신의
 * `allowedHosts` 검사도 돌아 Host 의 두 번째 문이 된다). `backendPort` 는 시험용이고 설정 파일은 늘 8000 이다.
 */
export function lanPreview(settings, { port = settings.port, backendPort = BACKEND_PORT } = {}) {
  const tls = settings.mode === 'tailnet' ? {} : { https: { key: readFileSync(settings.key), cert: readFileSync(settings.cert) } }
  return {
    host: settings.bind,
    port,
    strictPort: true,                                // 고정 포트가 이미 쓰이면 다른 포트로 옮겨 뜨지 않고 멈춘다
    ...tls,
    allowedHosts: [...settings.hostnames],
    cors: false,                                     // 같은 출처만 쓴다 - 다른 페이지가 이 리스너의 응답을 읽게 하지 않는다
    // 같은 tailnet 의 다른 기기에서 연 페이지도 앱과 같은 사이트다 - 앱의 문서를 남의 틀에 넣지 못하게 한다(`backend/front_door.py` 의 `NO_FRAMES` 와 같은 값)
    headers: { 'Content-Security-Policy': "frame-ancestors 'none'", 'X-Frame-Options': 'DENY' },
    proxy: {
      [PROXY_CONTEXT]: {
        target: `http://127.0.0.1:${backendPort}`,
        changeOrigin: true,                          // Host 를 루프백 이름으로 바꾼다 - 백엔드의 Host 허용목록을 그대로 지난다
        ws: true,
        xfwd: false,                                 // http-proxy 가 자기 X-Forwarded-* 를 따로 붙이지 않는다 - 신호 셋은 문이 `stamp` 로 쓴다
        localAddress: LISTENER_SOURCE,               // 백엔드가 TCP 상대(127.0.0.2)로도 LAN 요청을 알아본다
        // `configure` 로 프록시 이벤트에 거는 코드를 두지 않는다(맨 위 3) - 신호는 문이 이미 `req.headers` 에 썼다
      },
    },
  }
}

/** 문을 거는 Vite 플러그인 - `configurePreviewServer` 는 Vite 가 프록시 · 정적 파일을 꽂기 전에 불린다. */
export function lanGuardPlugin(settings, { port = settings.port } = {}) {
  const guard = createGuard(settings, { port })
  return {
    name: 'nabla-lan-guard',
    configResolved(config) {
      // Vite 의 기본 프록시 오류는 요청 URL 과 오류 객체를 기록한다. 콜백의 code · state 등은 백엔드에 닿기 전 실패해도 로그로 나가지 않아야 한다.
      const error = config.logger.error.bind(config.logger)
      config.logger.error = (message, options) => {
        // ANSI 색상 접두의 마지막 `m` 도 단어 문자라 오류 앞의 단어 경계를 요구하면 가리기가 빠진다.
        if (/(?:http|ws) proxy(?: socket)? error:/.test(message)) {
          error('The listener could not reach the backend.', { timestamp: true })
          return
        }
        error(message, options)
      }
    },
    configurePreviewServer(server) {
      const preview = server.config.preview
      const differs = []
      if (preview.host !== settings.bind) differs.push('host')
      if (preview.port !== port) differs.push('port')
      if (preview.strictPort !== true) differs.push('strictPort')
      if (settings.mode === 'tailnet' ? Boolean(preview.https) : !preview.https) differs.push('https')     // LAN 은 HTTPS 만, tailnet 은 평문만(tailscaled 의 대상은 http://127.0.0.1)
      if (differs.length) {
        throw new LanConfigError(`The LAN listener refuses to start: ${differs.join(', ')} differ from vite.lan.config.js (do not override them on the command line)`)
      }
      server.middlewares.use(guard.httpGate)
      server.httpServer.prependListener('upgrade', guard.upgradeGate)
    },
  }
}
