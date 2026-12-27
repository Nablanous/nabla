'use strict'
// 창의 권한 요청(S18) — 앱 문서가 쓰는 것만 허락한다. 순수 함수 — electron 을 import 하지 않는다(node 로 바로 시험할 수 있게).
//
// 화면이 쓰는 브라우저 권한은 셋이다 — 클립보드 쓰기(`navigator.clipboard.writeText` — 복사 단추)와 알림(`Notification` — run 이 끝나거나
// 사람이 필요한데 창이 뒤에 있으면 띄운다, D156), 그리고 마이크(채팅 입력창의 음성 입력, D840). 카메라 · 위치 · MIDI · HID · 직렬 같은 나머지는
// Electron 이 처리기가 없으면 기본으로 허락하는 것도 있어 명시적으로 거절한다. 허락은 이 창의 앱 출처(http://127.0.0.1:<포트>)에서 온 요청만이다 —
// 기동 실패 창(data: URL)이나 다른 출처에는 아무것도 주지 않는다. Chat 은 앱 문서 안의 네이티브 런타임이라(D685 M3) 앱 출처의 요청이다 - 엔진 출처의
// 하위 프레임은 없다.
//
// 마이크는 조건이 더 좁다. Electron 은 카메라와 마이크를 `media` 하나로 묻는다 - 소리만 청할 때만 허락하고(카메라가 섞이면 거절), 앱 문서의 주 프레임만이다.
// 대화가 보여 주는 에이전트의 HTML 은 앱 출처의 주소를 쓰는 모래상자 프레임이라 주소만으로는 앱 문서와 갈리지 않는다.
const ALLOWED = new Set(['clipboard-sanitized-write', 'notifications'])

function originOf(url) {
  try {
    return new URL(url).origin
  } catch {
    return null
  }
}

// Electron 의 `media` 가 마이크 하나인가 - 요청 처리기는 `mediaTypes`(배열), 확인 처리기는 `mediaType`(한 값)으로 준다. 확인 처리기의 프레임은 늘 창의 주 프레임이라
// 하위 프레임의 요청은 `securityOrigin` 으로 가른다(모래상자 프레임은 빈 값이다).
function microphoneOnly(details, appOrigin) {
  if (!details || details.isMainFrame !== true) return false
  if (details.securityOrigin !== undefined && originOf(details.securityOrigin) !== appOrigin) return false
  const types = Array.isArray(details.mediaTypes) ? details.mediaTypes : [details.mediaType]
  return types.length > 0 && types.every((type) => type === 'audio')
}

/** `details` 는 Electron 처리기의 마지막 인자다 - `media` 만 본다. */
function permitted(permission, requestingUrl, appOrigin, details) {
  if (!appOrigin) return false
  const origin = originOf(requestingUrl)
  if (!origin || origin === 'null' || origin !== appOrigin) return false
  return permission === 'media' ? microphoneOnly(details, appOrigin) : ALLOWED.has(permission)
}

module.exports = { permitted, ALLOWED }
