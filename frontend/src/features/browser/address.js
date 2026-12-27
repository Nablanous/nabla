// 웹 모드에서만 쓰는 주소 해석 사본. 셸 policy.js와 같은 표로 검증한다.
const MAX_URL = 2048

function parseUrl(text) {
  try {
    return new URL(String(text))
  } catch {
    return null
  }
}

// 호스트의 비교 꼴 — URL 파서가 이미 소문자 · punycode 로 바꾼다. 끝의 점(`claude.ai.`)은 같은 이름이라 떼어 낸다.
function bareHost(hostname) {
  return String(hostname || '').toLowerCase().replace(/\.+$/, '')
}

// 이 PC 로 돌아오는 이름인가 — localhost 와 그 하위 이름(Chromium 은 *.localhost 를 루프백으로 푼다), 127/8, 0.0.0.0, [::1] · [::] ·
// IPv4 를 품은 IPv6(::ffff:7f00:1). IPv4 의 여러 꼴(127.1 · 0x7f.0.0.1 · 2130706433 · 끝의 점)은 URL 파서가 점 넷으로 바꾼다.
// DNS 로 루프백을 가리키는 바깥 이름(…nip.io 따위)은 여기서 못 가린다 — 그 요청은 백엔드의 Host 허용목록(D117)이 거절한다.
function isLoopbackHost(hostname) {
  const h = bareHost(hostname)
  if (h === 'localhost' || h.endsWith('.localhost')) return true
  if (h === '0.0.0.0' || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(h)) return true
  if (h.startsWith('[') && h.endsWith(']')) {
    const v6 = h.slice(1, -1)
    if (v6 === '::1' || v6 === '::') return true
    const mapped = /^::(?:ffff:)?([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(v6)
    if (mapped) {
      const high = parseInt(mapped[1], 16)
      return high >> 8 === 127 || (high === 0 && parseInt(mapped[2], 16) === 0)
    }
  }
  return false
}

function parseAddress(text) {
  const t = String(text ?? '').trim()
  if (!t) return { error: 'empty' }
  if (t.length > MAX_URL) return { error: 'address' }
  // `scheme:` 뒤가 `//` 이거나 숫자(포트)가 아니면 스킴이다 — `localhost:3000` · `example.com:8080/x` 는 호스트와 포트다
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(t)
  if (scheme) {
    const rest = t.slice(scheme[0].length)
    if (rest.startsWith('//') || !/^\d/.test(rest)) {
      const protocol = `${scheme[1].toLowerCase()}:`
      if (protocol !== 'https:' && protocol !== 'http:') return { error: 'scheme' }
      const u = parseUrl(t)
      return u && u.hostname && u.href.length <= MAX_URL ? { url: u.href } : { error: 'address' }
    }
  }
  if (/\s/.test(t)) return { error: 'address' }
  // 호스트 · 포트 · 사람 칸의 경계는 URL 파서에 맡긴다(IPv6 · 포트 · 여러 IPv4 꼴). 사람 칸(`user@host`)은 주소로 받지 않는다.
  const probe = parseUrl(`http://${t}`)
  if (!probe || !probe.hostname || probe.username || probe.password) return { error: 'address' }
  const host = bareHost(probe.hostname)
  if (!host.startsWith('[') && !(host.includes('.') || host === 'localhost' || host.endsWith('.localhost'))) return { error: 'address' }
  const u = isLoopbackHost(probe.hostname) ? probe : parseUrl(`https://${t}`)
  return u && u.hostname && u.href.length <= MAX_URL ? { url: u.href } : { error: 'address' }
}


export { isLoopbackHost, parseAddress }
