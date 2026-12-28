// 브라우저 저장소 — 화면 설정(플랫폼·보기·작업 폴더·권한)을 창을 넘겨 기억한다.
//
// `localStorage` 는 접근 자체가 예외를 던질 수 있다(사이트 데이터 차단·일부 사생활 모드). 몇 자리만 try 로 감싸고
// 나머지는 맨몸이라, 저장소가 막힌 브라우저에서는 첫 렌더가 SecurityError 로 흰 화면이 됐다(D118 감사 F-21).
// 읽기·쓰기를 이 파일 한 자리에서 감싼다.
import { useCallback, useEffect, useState } from 'react'

export function readStored(key, fallback = null) {
  try {
    const v = localStorage.getItem(key)
    return v == null ? fallback : v
  } catch { return fallback }
}

export function writeStored(key, value) {
  try {
    if (value == null) localStorage.removeItem(key)
    else localStorage.setItem(key, String(value))
  } catch { /* 저장소가 막혀 있으면 이번 창에서만 기억한다 */ }
}

/** `prefix` 로 시작하는 것들 `{키: 값}` - 한 기능이 남긴 것을 한꺼번에 살필 때다. 저장소가 막혀 있으면 빈 표다 */
export function storedUnder(prefix) {
  try {
    return Object.fromEntries(Object.keys(localStorage).filter((key) => key.startsWith(prefix)).map((key) => [key, localStorage.getItem(key)]))
  } catch { return {} }
}

// 같은 키를 여러 화면이 state 로 들고 있을 때 서로 맞춘다 — 창 안의 구독자 목록(같은 키의 두 인스턴스, 예: 두 창의 같은 보기).
const listeners = new Map()   // key → Set<setter>

// 작업 폴더는 화면마다 키가 따로다(V2-F-4) — Chat 은 `nabla.chat.workspace`, Build 의 Run 시트는 `nabla.run.workspace`.
// 한때 둘이 `nabla.workspace` 하나를 실시간으로 나눠 썼더니, 옛 채팅 세션을 여는 일이 Build 의 실행 폴더를 조용히 바꿨다
// (`policy.workspace: optional` 인 팀이 기본 권한 full 로 그 레포에서 돌았다). 옛 키는 새 키가 없을 때 씨앗으로만 읽는다.
export const WORKSPACE_KEYS = { chat: 'nabla.chat.workspace', run: 'nabla.run.workspace', legacy: 'nabla.workspace' }

/**
 * 저장소에 묶인 문자열 state. `allowed` 를 주면 그 밖의 값(옛 버전이 남긴 값)은 fallback 으로 읽는다.
 * `seedFrom` 을 주면 자기 키가 **없을 때 한 번** 그 키의 값을 가져와 자기 키에 적는다 — 옛 공유 키에서 옮겨 올 때.
 */
export function useStoredString(key, fallback = '', allowed = null, { seedFrom = null } = {}) {
  const read = () => {
    let v = readStored(key, null)
    if (v == null && seedFrom) {
      const seed = readStored(seedFrom, null)
      if (seed != null) { writeStored(key, seed); v = seed }
    }
    if (v == null) v = fallback
    return allowed && !allowed.includes(v) ? fallback : v
  }
  const [value, setValue] = useState(read)
  useEffect(() => {
    let set = listeners.get(key)
    if (!set) { set = new Set(); listeners.set(key, set) }
    set.add(setValue)
    return () => { set.delete(setValue) }
  }, [key])
  const update = useCallback((next) => {
    writeStored(key, next)
    for (const fn of listeners.get(key) || []) fn(next)
  }, [key])
  return [value, update]
}
