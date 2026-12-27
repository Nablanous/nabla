// 사무실 LAN 리스너(LAN 파일럿 LP1)가 요청을 받아들일지 정하는 순수 함수들. node 내장 모듈만 쓰는 ESM 이라 설정 파일과 시험이 그대로 부른다.
//
// 원칙은 하나다 - **클라이언트가 보낸 신원 · 전달 머리는 지우고 계속하지 않고 요청째 거절한다.** 통과한 요청에만 리스너가 자기 신호(표식 · XFF 하나 · proto)를 새로 붙인다.
// 백엔드(`backend/ingress.py`)가 같은 규칙을 한 번 더 건다 - 한쪽에 버그가 있어도 다른 쪽이 막는 두 층이다.
// tailnet 모드(LP2, D482)는 같은 원칙에 예외 하나를 둔다 - tailscaled 가 붙이도록 문서화된 머리 집합(`TAILSCALED_HEADERS`)만 정해진 수만큼 받고 백엔드로 넘기기 전에 지운다. 그 집합 밖은 LP1 처럼 거절이다.

import { BlockList, isIP } from 'node:net'

export const MARKER = 'x-nabla-ingress'

// 백엔드의 `http_guard.FORWARD_HEADERS` · `FORWARD_PREFIXES` 를 덮고 더 넓다(`x-nabla-` 와 `cf-` 전체). 목록이 갈라지면 시험이 빨개진다.
export const FORBIDDEN_NAMES = Object.freeze(['forwarded', 'x-real-ip', 'via'])
export const FORBIDDEN_PREFIXES = Object.freeze(['tailscale-', 'x-forwarded-', 'x-nabla-', 'cf-', 'ngrok-', 'x-original-'])

// 백엔드 문장(`ingress.FORWARD_REFUSED` · `ORIGIN_REFUSED`)과 같다. 화면 문자열이라 영어 고정이고 요청의 값을 되비추지 않는다.
export const DETAILS = Object.freeze({
  forwarded: 'Forwarded headers are not allowed',
  host: 'Host not allowed',
  origin: 'Origin not allowed on this network',
  path: 'Not Found',
  upgrade: 'Upgrade not allowed',
  address: 'Client address unavailable',        // 소켓이 상대 주소를 주지 못해 신호를 붙일 수 없는 요청(리스너 쪽 문장 - 백엔드에는 짝이 없다)
})
const STATUS = Object.freeze({ forwarded: 403, host: 403, origin: 403, path: 404, upgrade: 400, address: 400 })

export const refuse = (code) => ({ ok: false, reason: code, status: STATUS[code], detail: DETAILS[code] })

/** `req.rawHeaders`(이름 · 값 · 이름 · 값 …) 또는 {이름: 값 | [값…]} → [[소문자 이름, 값], …]. 같은 이름이 둘이면 둘 다 남는다 - 중복은 위조의 흔적이다. */
export function headerPairs(headers) {
  const pairs = []
  if (Array.isArray(headers)) {
    for (let at = 0; at + 1 < headers.length; at += 2) pairs.push([String(headers[at]).toLowerCase(), String(headers[at + 1])])
    return pairs
  }
  for (const [name, value] of Object.entries(headers ?? {})) {
    for (const item of Array.isArray(value) ? value : [value]) pairs.push([name.toLowerCase(), String(item)])
  }
  return pairs
}

const AUTHORITY = /^([a-z0-9](?:[a-z0-9.-]*[a-z0-9])?|\[[0-9a-f:.]+\])(?::([0-9]{1,5}))?$/i

function hostAllowed(value, hostnames, port) {
  const match = AUTHORITY.exec(value.trim())
  if (!match) return false
  if (port !== undefined && match[2] !== String(port)) return false      // 브라우저는 5173 을 늘 적는다
  return new Set(hostnames ?? []).has(match[1].toLowerCase())
}

/**
 * 요청 머리가 LAN 리스너가 받을 모양인가. `{ok: true}` 또는 `{ok: false, reason, status, detail}`.
 * - 금지 이름(`FORBIDDEN_NAMES` · `FORBIDDEN_PREFIXES`)이 하나라도 있으면 거절 - 표식 이름(`x-nabla-ingress`)을 클라이언트가 보내도 같다.
 * - Host 는 정확히 하나이고 `hostnames` 의 이름(+ `port`)이어야 한다(Vite 는 https 일 때 allowedHosts 를 건너뛰므로 여기가 DNS rebinding 의 문이다).
 * - Origin 은 없거나, 정확히 하나이고 `origins` 와 문자열이 같아야 한다(루프백 dev 출처 · `null` 포함 거절).
 */
export function inspect(headers, { hostnames, origins, port } = {}) {
  const pairs = headerPairs(headers)
  for (const [name] of pairs) {
    if (FORBIDDEN_NAMES.includes(name) || FORBIDDEN_PREFIXES.some((prefix) => name.startsWith(prefix))) return refuse('forwarded')
  }
  const hosts = pairs.filter(([name]) => name === 'host')
  if (hosts.length !== 1 || !hostAllowed(hosts[0][1], hostnames, port)) return refuse('host')
  const origin = pairs.filter(([name]) => name === 'origin')
  if (origin.length > 1 || (origin.length === 1 && !new Set(origins ?? []).has(origin[0][1]))) return refuse('origin')
  return { ok: true }
}

/** 소켓이 본 상대 주소 → XFF 에 실을 주소 하나. IPv4-mapped 는 풀고 zone 은 떼며, 주소가 아니면 null. */
export function clientAddress(value) {
  if (typeof value !== 'string') return null
  let address = value.split('%', 1)[0].toLowerCase()
  if (address.startsWith('::ffff:') && isIP(address.slice(7)) === 4) address = address.slice(7)
  return isIP(address) ? address : null
}

/**
 * 검사를 통과한 요청에만 리스너의 신호 셋을 돌려준다 - 통과하지 못했거나 상대 주소를 모르면 null(아무것도 붙이지 않는다).
 * 클라이언트의 같은 이름 머리는 `inspect` 가 이미 거절했으므로 덮어쓸 것이 없다.
 */
export function stamp(headers, remoteAddress, options) {
  if (!inspect(headers, options).ok) return null
  const address = clientAddress(remoteAddress)
  if (!address) return null
  return { 'x-forwarded-for': address, 'x-forwarded-proto': 'https', [MARKER]: 'lan' }
}

// `/api/mcp/…` 는 MCP 끝점이 아니라 `registry/mcp.json` 을 다루는 호스트 설정 라우트다(MCP 서버 등록부) - LAN 에 둘 까닭이 없다. 대소문자는 가리지 않는다.
const DENIED_FIRST = new Set(['mcp'])

/**
 * 요청 대상(`req.url`)이 백엔드로 넘어갈 수 있는 `/api` 경로인가. `/api` 와 `/api/…` 아래만 참이다 - 그래서 `/health`(데이터 뿌리 · pid · 커밋) · `/openapi.json` · `/docs` ·
 * `/redoc` 과 loopback MCP 전송(`/mcp`, 별도 프로세스)은 LAN 에 서지 않는다. 퍼센트 인코딩으로 같은 경로를 돌려 쓰는 길을 막으려고 **들어온 그대로와 한 번 푼 것(uvicorn 이 푸는 만큼)
 * 둘 다** 본다: 점 조각(`.` · `..`) · 중간의 빈 조각(`//`) · 역슬래시 · NUL 이 있으면 거짓이고, 첫 조각이 `mcp` 면 거짓이다.
 */
export function allowedPath(target) {
  if (typeof target !== 'string' || target.length === 0 || target.length > 2048) return false
  if (target[0] !== '/' || target[1] === '/') return false                  // origin-form 만 - 절대 URI · '//' 시작은 거절
  const cut = target.search(/[?#]/)
  const raw = cut === -1 ? target : target.slice(0, cut)
  if (!/^[\x21-\x7e]+$/.test(raw)) return false                              // 공백 · 제어 문자 · ASCII 밖은 인코딩 없이 들어올 수 없다
  let decoded
  try {
    decoded = decodeURIComponent(raw)
  } catch {
    return false
  }
  for (const candidate of new Set([raw, decoded])) {
    if (candidate.includes('\\') || candidate.includes('\0')) return false
    const segments = candidate.split('/').slice(1)
    if (segments[0] !== 'api') return false
    const rest = segments.slice(1)
    for (let at = 0; at < rest.length; at += 1) {
      const part = rest[at]
      if (part === '.' || part === '..') return false
      if (part === '' && at !== rest.length - 1) return false                // 끝의 '/' 하나만 허용
    }
    if (DENIED_FIRST.has((rest[0] ?? '').toLowerCase())) return false
  }
  return true
}

/** Vite 의 `/api` 프록시 context(`url.startsWith('/api')`)에 걸리는 대상인가 - `/apix` 도 걸린다. 걸린 것은 반드시 `allowedPath` 를 통과해야 한다. */
export const reachesApiProxy = (target) => typeof target === 'string' && target.startsWith('/api')

// ── tailnet 모드(LP2, D482) ─────────────────────────────────────────────────────────────────────
// tailscaled(`tailscale serve`)가 리스너로 넘기는 전달 · 신원 머리 - Tailscale 소스 `ipn/ipnlocal/serve.go` 가 쓰는 집합 그대로다(설계 §3.2). 클라이언트가 보낸 같은 이름은 tailscaled 가
// 먼저 지우고 자기 값을 쓴다. 전달 셋은 각각 정확히 하나, 신원 넷은 각각 많아야 하나(태그 기기에는 없다)다. `Tailscale-Funnel-Request`(Funnel 은 쓰지 않는다)와
// `Tailscale-App-Capabilities` 를 포함한 그 밖의 `Tailscale-*` 는 이 집합 밖이라 LP1 의 금지 목록대로 거절된다.
export const TAILSCALED_FORWARDING = Object.freeze(['x-forwarded-host', 'x-forwarded-proto', 'x-forwarded-for'])
export const TAILSCALED_IDENTITY = Object.freeze(['tailscale-user-login', 'tailscale-user-name', 'tailscale-user-profile-pic', 'tailscale-headers-info'])
export const TAILSCALED_HEADERS = Object.freeze([...TAILSCALED_FORWARDING, ...TAILSCALED_IDENTITY])
// 리스너가 `Tailscale-User-Login` 을 옮겨 싣는 머리와 그 길이 상한 - 백엔드의 `ingress.TAILNET_LOGIN` · `TAILNET_LOGIN_MAX` 와 같다(시험이 잰다). 보조 신호일 뿐 인증 · 거절에 쓰지 않는다.
export const TAILNET_LOGIN = 'x-nabla-tailnet-login'
export const TAILNET_LOGIN_MAX = 320
// tailnet 주소 - 백엔드의 `api_auth._TAILNET_NETS` 와 같은 둘(시험이 잰다). 가족마다 따로 둔다 - IPv4-mapped IPv6 가 IPv4 대역에 걸리지 않게(백엔드도 걸지 않는다).
export const TAILNET_NETWORKS = Object.freeze([Object.freeze(['100.64.0.0', 10, 'ipv4']), Object.freeze(['fd7a:115c:a1e0::', 48, 'ipv6'])])
const TAILNET_RANGES = { ipv4: new BlockList(), ipv6: new BlockList() }
for (const [network, prefix, family] of TAILNET_NETWORKS) TAILNET_RANGES[family].addSubnet(network, prefix, family)
const TAILSCALED = new Set(TAILSCALED_HEADERS)

/** tailscaled 가 X-Forwarded-For 에 쓴 값 → tailnet 주소 하나(소문자), 아니면 null. 쉼표 목록 · 공백 · zone · 대역 밖 주소는 tailscaled 의 꼴이 아니다. */
export function tailnetAddress(value) {
  if (typeof value !== 'string' || value.includes('%')) return null
  const address = value.toLowerCase()
  const family = isIP(address)
  if (family === 4) return TAILNET_RANGES.ipv4.check(address, 'ipv4') ? address : null
  if (family === 6) return TAILNET_RANGES.ipv6.check(address, 'ipv6') ? address : null
  return null
}

/** `X-Nabla-Tailnet-Login` 으로 옮겨 실을 수 있는 값인가 - 출력 가능한 ASCII 1 ~ 320자. 백엔드 `ingress._login_shape` 와 같은 규칙이다. 아니면 싣지 않을 뿐 요청은 거절하지 않는다. */
export const tailnetLoginShape = (value) => typeof value === 'string' && value.length > 0 && value.length <= TAILNET_LOGIN_MAX && /^[\x20-\x7e]+$/.test(value)

// 공개 호스트는 글자 그대로 본다(설정은 소문자로 접혀 있고 브라우저도 소문자로 보낸다) - 평문인 이 모드에서는 Vite 의 `allowedHosts` 검사(대소문자를 가린다)도 도는데, 두 층이 같은 요청을 거절해야
// 거절 문장이 하나(이 문의 JSON)로 남는다.
function publicHost(value, hostnames) {
  const match = AUTHORITY.exec(value.trim())
  if (!match || (match[2] !== undefined && match[2] !== '443')) return false   // 브라우저는 https 의 443 을 적지 않는다 - 적었다면 443 이어야 한다
  return new Set(hostnames ?? []).has(match[1])
}

/**
 * 요청 머리가 tailnet 모드 리스너가 받을 모양(tailscaled 가 넘긴 모양)인가. `{ok: true}` 또는 `{ok: false, reason, status, detail}`.
 * - tailscaled 의 집합(`TAILSCALED_HEADERS`) 밖의 금지 이름(LP1 의 `FORBIDDEN_NAMES` · `FORBIDDEN_PREFIXES`)이 하나라도 있으면 거절한다.
 * - Host 는 정확히 하나이고 공개 호스트(포트 없음 또는 `:443`)여야 한다 - tailscaled 는 원래 Host 를 그대로 넘긴다.
 * - `X-Forwarded-Host` 는 정확히 하나이고 Host 와 글자가 같아야 한다. `X-Forwarded-Proto` 는 정확히 하나 `https`, `X-Forwarded-For` 는 정확히 하나의 tailnet 주소다.
 * - `Tailscale-User-Login` · `-Name` · `-Profile-Pic` · `Tailscale-Headers-Info` 는 각각 많아야 하나다. 값은 보지 않는다(빈 값도 tailscaled 가 쓴다).
 * - Origin 은 없거나, 정확히 하나이고 공개 출처와 문자열이 같아야 한다.
 */
export function inspectTailnet(headers, { hostnames, origins } = {}) {
  const pairs = headerPairs(headers)
  for (const [name] of pairs) {
    if (TAILSCALED.has(name)) continue
    if (FORBIDDEN_NAMES.includes(name) || FORBIDDEN_PREFIXES.some((prefix) => name.startsWith(prefix))) return refuse('forwarded')
  }
  const values = (name) => pairs.filter(([key]) => key === name).map(([, value]) => value)
  const hosts = values('host')
  if (hosts.length !== 1 || !publicHost(hosts[0], hostnames)) return refuse('host')
  const forwardedHost = values('x-forwarded-host')
  if (forwardedHost.length !== 1 || forwardedHost[0] !== hosts[0]) return refuse('forwarded')
  const proto = values('x-forwarded-proto')
  if (proto.length !== 1 || proto[0] !== 'https') return refuse('forwarded')
  const forwardedFor = values('x-forwarded-for')
  if (forwardedFor.length !== 1 || !tailnetAddress(forwardedFor[0])) return refuse('forwarded')
  if (TAILSCALED_IDENTITY.some((name) => values(name).length > 1)) return refuse('forwarded')
  const origin = values('origin')
  if (origin.length > 1 || (origin.length === 1 && !new Set(origins ?? []).has(origin[0]))) return refuse('origin')
  return { ok: true }
}

/**
 * 검사를 통과한 tailnet 요청에만 리스너의 신호를 돌려준다 - 표식(`tailnet`, 백엔드는 값을 판정에 쓰지 않는다), XFF(tailscaled 가 준 tailnet 주소), proto, 그리고 `Tailscale-User-Login` 이
 * 출력 가능한 ASCII 1 ~ 320자일 때만 `X-Nabla-Tailnet-Login`(같은 값). 통과하지 못했으면 null. 받아들인 tailscaled 머리를 지우는 일은 이 값을 `req.headers` 에 쓰는 문이 한다.
 */
export function stampTailnet(headers, options) {
  if (!inspectTailnet(headers, options).ok) return null
  const pairs = headerPairs(headers)
  const value = (name) => pairs.find(([key]) => key === name)?.[1]
  const signals = { 'x-forwarded-for': tailnetAddress(value('x-forwarded-for')), 'x-forwarded-proto': 'https', [MARKER]: 'tailnet' }
  const login = value('tailscale-user-login')
  if (tailnetLoginShape(login)) signals[TAILNET_LOGIN] = login
  return signals
}
