// 알림 설정의 순수 규칙(ux12-traycer-extras) — 저장 키와 저장된 글 읽기. react 를 부르지 않아 노드 테스트가 npm ci 전에도 읽는다(`notifySettings.js` 가 저장소를 얹는다).

export const NOTIFY_KEYS = { on: 'nabla.notify', sound: 'nabla.notify.sound', asked: 'nabla.notify.asked' }

/** 저장된 글 셋 → `{ on, sound, asked }`. 키가 없거나 이상한 값이면 기본(켜짐 · 켜짐 · 안 물음). */
export function parseSettings(rawOn, rawSound, rawAsked) {
  return { on: rawOn !== 'off', sound: rawSound !== 'off', asked: rawAsked === '1' }
}
