// 사무실 LAN 리스너(LAN 파일럿 LP1)와 그 tailnet 모드(LP2, D482)의 설정 읽기 - 환경에서 읽고 틀리면 **시작을 거절한다**(throw). vite 를 import 하지 않아 node 만으로 부를 수 있다.
//
// 값은 `serve-lan.ps1` 이 레포(또는 `NABLA_ROOT`) `.env` 에서 읽어 이 프로세스의 환경에 올린다. 모드는 `NABLA_LAN_MODE` 하나가 정하고 한 번에 한 모드만 뜬다.
// - LAN 모드(없거나 `lan` - LP1 그대로): NABLA_LAN_LISTENER · NABLA_LAN_BIND · NABLA_LAN_HOSTNAMES · NABLA_LAN_ORIGINS · NABLA_LAN_CERT · NABLA_LAN_KEY. 포트는 5173 하나로 고정이다(D206).
// - tailnet 모드(`tailnet`): NABLA_LAN_LISTENER · NABLA_PUBLIC_ORIGIN 둘뿐이다. 바인드 · 포트 · 평문은 고정이다(`127.0.0.1:5443` - TLS 는 tailscaled 가 끝낸다).
// 어느 모드든 바인드 · 포트를 설정으로 바꾸는 길이 없다.

import { statSync } from 'node:fs'
import { isAbsolute } from 'node:path'

export const LAN_PORT = 5173
// tailnet 모드의 고정 바인드 · 포트. `tailscale serve` 의 프록시 대상은 `http://127.0.0.1` 만 되므로(Tailscale KB 1242) 127.0.0.1 에 묶고, dev 서버의 5173 과 다른 포트를 쓴다.
export const TAILNET_BIND = '127.0.0.1'
export const TAILNET_PORT = 5443
export const BACKEND_PORT = 8000                 // 루프백 백엔드. 리스너의 프록시는 여기 하나만 가리킨다
// 리스너가 백엔드로 나올 때 묶는 출발 주소 - 백엔드가 TCP 상대로 LAN 요청을 알아본다(분류 입력의 하나). `backend/ingress.py` 의 `LISTENER_SOURCE` 와 같은 값(시험이 잰다).
export const LISTENER_SOURCE = '127.0.0.2'
// tailnet 모드에서 하나라도 차 있으면 "두 모드의 설정이 섞였다" 로 거절하는 LAN 모드의 설정 - 반쯤 바꾼 설정이 조용히 다른 길을 열지 않게.
export const LAN_ONLY_SETTINGS = Object.freeze(['NABLA_LAN_BIND', 'NABLA_LAN_HOSTNAMES', 'NABLA_LAN_ORIGINS', 'NABLA_LAN_CERT', 'NABLA_LAN_KEY'])

export class LanConfigError extends Error {
  constructor(message) {
    super(message)
    this.name = 'LanConfigError'
  }
}

const OCTET = '(?:25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)'
const IPV4 = new RegExp(`^${OCTET}(?:\\.${OCTET}){3}$`)
const LABEL = '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
const HOSTNAME = new RegExp(`^${LABEL}(?:\\.${LABEL})*$`)
// `tailscale serve` 의 이름은 `<기기>.<tailnet>.ts.net` 이다 - 라벨 둘 + ts.net, 포트 · 경로 · 사용자 정보 없음
const TAILNET_ORIGIN = new RegExp(`^https://(${LABEL}\\.${LABEL}\\.ts\\.net)$`)

/** `NABLA_LAN_MODE` - 없거나 빈 값이면 `lan`(LP1 그대로)이고 정확히 `lan` · `tailnet` 만 받는다. 그 밖의 값(대소문자 · 공백 포함)은 어느 모드로도 떨어지지 않고 거절한다. */
export function lanMode(value) {
  if (value === undefined || value === null || value === '') return 'lan'
  if (value === 'lan' || value === 'tailnet') return value
  throw new LanConfigError('NABLA_LAN_MODE must be exactly lan or tailnet (leave it out for the office LAN listener)')
}

/** LAN 주소 하나. 이름 · IPv6 · 와일드카드(0.0.0.0) · 멀티캐스트 · dev 서버의 주소(127.0.0.1)는 거절한다. 127.0.0.2 같은 다른 루프백 주소는 LAN 에 닿지 않으므로 받는다(시험용). */
export function lanBind(value) {
  const text = String(value ?? '').trim()
  if (!IPV4.test(text)) {
    throw new LanConfigError('NABLA_LAN_BIND must be one IPv4 address of this computer, for example 192.168.10.23 (names, IPv6 and 0.0.0.0 are refused)')
  }
  const first = Number(text.split('.')[0])
  if (first === 0 || first >= 224) throw new LanConfigError('NABLA_LAN_BIND must not be a wildcard, multicast or broadcast address')
  if (text === '127.0.0.1') throw new LanConfigError('NABLA_LAN_BIND must not be 127.0.0.1: that address is the dev server')
  return text
}

/** 리스너가 받는 Host 이름들. 소문자 이름 · 점 이름만, 와일드카드 · 루프백 이름 · 비어 있는 목록은 거절한다. */
export function lanHostnames(value) {
  const names = String(value ?? '').split(',').map((item) => item.trim().toLowerCase()).filter(Boolean)
  if (names.length === 0) throw new LanConfigError('NABLA_LAN_HOSTNAMES must list the host names colleagues use, for example pc-name,pc-name.office.example')
  for (const name of names) {
    if (!HOSTNAME.test(name)) throw new LanConfigError('NABLA_LAN_HOSTNAMES holds a value that is not a plain host name')
    if (name === 'localhost' || name.startsWith('127.') || name === '0.0.0.0') {
      throw new LanConfigError('NABLA_LAN_HOSTNAMES must not hold a loopback name')
    }
  }
  return Object.freeze([...new Set(names)])
}

/** 리스너가 받는 Origin 들 - `https://<Host 이름>:5173` 꼴만, 그 이름은 `hostnames` 안에 있어야 한다. 백엔드의 `NABLA_ALLOWED_ORIGINS` 에 같은 값이 덧붙는다. */
export function lanOrigins(value, hostnames) {
  const origins = String(value ?? '').split(',').map((item) => item.trim().replace(/\/+$/, '').toLowerCase()).filter(Boolean)
  if (origins.length === 0) throw new LanConfigError(`NABLA_LAN_ORIGINS must list https://<host name>:${LAN_PORT}`)
  for (const origin of origins) {
    const match = new RegExp(`^https://([^/:@?#]+):${LAN_PORT}$`).exec(origin)
    if (!match || !hostnames.includes(match[1])) {
      throw new LanConfigError(`NABLA_LAN_ORIGINS entries must be https://<a name from NABLA_LAN_HOSTNAMES>:${LAN_PORT}`)
    }
  }
  return Object.freeze([...new Set(origins)])
}

/**
 * `NABLA_PUBLIC_ORIGIN` → `https://<기기>.<tailnet>.ts.net` 하나. 앞뒤 공백 · 끝의 `/` 를 걷고 소문자로 접는 것은 백엔드의 `ingress.public_origin` 과 같다(그래야 둘이 같은 글자를 쓴다).
 * 접은 뒤 ts.net 의 이름 꼴이 아니면(포트 · 경로 · 질의 · 사용자 정보 · http · 다른 도메인) 거절한다. 오류 문장은 값을 되비추지 않는다.
 */
export function publicOrigin(value) {
  const text = String(value ?? '').trim().replace(/\/+$/, '').toLowerCase()
  if (!text) throw new LanConfigError('NABLA_PUBLIC_ORIGIN is required in tailnet mode: the shared address colleagues open, https://<pc>.<tailnet>.ts.net')
  if (!TAILNET_ORIGIN.test(text)) {
    throw new LanConfigError('NABLA_PUBLIC_ORIGIN must be https://<pc>.<tailnet>.ts.net (no port, no path): the name tailscale serve gives this computer')
  }
  return text
}

function existingFile(variable, value) {
  const path = String(value ?? '').trim()
  if (!path) throw new LanConfigError(`${variable} is required: the LAN listener serves HTTPS only and will not start without a certificate`)
  // 이 프로세스의 작업 폴더는 frontend/ 라 상대 경로는 엉뚱한 곳을 가리킨다 - `serve-lan.ps1` 이 `.env` 의 상대 경로를 데이터 폴더 기준 절대 경로로 풀어 넘긴다.
  if (!isAbsolute(path)) throw new LanConfigError(`${variable} must be an absolute path`)
  let isFile = false
  try {
    isFile = statSync(path).isFile()
  } catch {
    isFile = false
  }
  if (!isFile) throw new LanConfigError(`${variable} does not point to a file`)
  return path
}

/**
 * tailnet 모드의 설정 - 공개 출처 하나에서 Host 이름 · Origin 을 짓는다. LAN 모드의 설정이 하나라도 차 있으면 섞인 설정으로 거절한다(이름만 말하고 값은 말하지 않는다).
 * 바인드 · 포트는 상수이고 HTTPS 는 없다 - tailscaled 가 443 에서 TLS 를 끝내고 이 리스너에는 루프백 평문으로 온다.
 */
export function readTailnetSettings(env = process.env) {
  if (env.NABLA_LAN_LISTENER !== '1') throw new LanConfigError('The LAN listener is off: set NABLA_LAN_LISTENER=1 to start it')
  const mixed = LAN_ONLY_SETTINGS.filter((name) => String(env[name] ?? '').trim() !== '')
  if (mixed.length > 0) {
    throw new LanConfigError(`NABLA_LAN_MODE=tailnet does not use ${mixed.join(', ')}: the settings of the two listener modes are mixed. `
      + 'Remove those lines, or set NABLA_LAN_MODE=lan for the office LAN listener')
  }
  const origin = publicOrigin(env.NABLA_PUBLIC_ORIGIN)
  const host = TAILNET_ORIGIN.exec(origin)[1]
  return Object.freeze({ mode: 'tailnet', bind: TAILNET_BIND, port: TAILNET_PORT, hostnames: Object.freeze([host]), origins: Object.freeze([origin]), publicOrigin: origin })
}

/**
 * 환경 → 검증된 설정. 켜는 스위치(`NABLA_LAN_LISTENER`)가 정확히 `1` 이 아니면 거절하고, `NABLA_LAN_MODE` 가 고른 모드의 설정을 읽는다.
 * LAN 모드는 인증서 · 키 경로가 없거나 파일이 아니면 거절한다 - HTTPS 만 뜬다. 키 파일은 여기서 읽지 않는다(경로만) - 값이 오류 문장에도 로그에도 실리지 않는다.
 */
export function readLanSettings(env = process.env) {
  if (env.NABLA_LAN_LISTENER !== '1') throw new LanConfigError('The LAN listener is off: set NABLA_LAN_LISTENER=1 to start it')
  if (lanMode(env.NABLA_LAN_MODE) === 'tailnet') return readTailnetSettings(env)
  const bind = lanBind(env.NABLA_LAN_BIND)
  const hostnames = lanHostnames(env.NABLA_LAN_HOSTNAMES)
  const origins = lanOrigins(env.NABLA_LAN_ORIGINS, hostnames)
  const cert = existingFile('NABLA_LAN_CERT', env.NABLA_LAN_CERT)
  const key = existingFile('NABLA_LAN_KEY', env.NABLA_LAN_KEY)
  return Object.freeze({ mode: 'lan', bind, port: LAN_PORT, hostnames, origins, cert, key })
}
