// 답에 든 바깥 그림은 눌러야 불러온다(D876). 읽은 글에 속은 에이전트가 아는 것을 그림의 주소에 적어 두면, 그림을 그리는 것만으로 그 주소로 나간다.
// Chat 의 화면은 같은 규칙을 `runtime/apps/web/src/nabla/outsideMedia.logic.ts` 로 지킨다.
const HERE = /^(?:localhost|127(?:\.\d+){3}|\[::1\])$/i

/** 그 그림을 받으려고 바깥에 묻게 되는 이름. 이 컴퓨터 안에서 그려지는 것(`data:` · 앱 자신 · 이 PC 의 다른 포트 · 상대 경로)은 null 이다. */
export function outsideHost(src, pageOrigin) {
  let url
  try { url = new URL(String(src || '').startsWith('//') ? `https:${src}` : src) } catch { return null }
  if (!/^https?:$/.test(url.protocol) || url.origin === pageOrigin || HERE.test(url.hostname)) return null
  return url.host
}
