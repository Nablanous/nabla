// 블록 복사/붙여넣기용 인앱 클립보드 — 그래프 조각(노드+내부 엣지)을 담는다.
// 시스템 클립보드가 아니라 앱 전용: 구조 전환·컴포넌트 리마운트에도 남게 모듈 변수 +
// localStorage 이중화(브라우저 새로고침에도 유지). 텍스트가 아니라 JSON 서브그래프라 앱 전용이 맞다.
const KEY = 'nabla.block_clip'
let _clip = null // { nodes:[…], edges:[…], parallel_groups:[…] }

export function setClip(v) {
  _clip = v
  try { localStorage.setItem(KEY, JSON.stringify(v)) } catch { /* 용량/프라이빗 모드 무시 */ }
}

export function getClip() {
  if (_clip) return _clip
  try {
    const s = localStorage.getItem(KEY)
    _clip = s ? JSON.parse(s) : null
  } catch { _clip = null }
  return _clip
}

