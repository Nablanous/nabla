// 눈에 보이지 않는 글자를 `\u200b` 꼴로 드러낸다(D769) - 승인하기 전에 읽는 글(스킬 본문 · 평가 정의)에 숨은 지시를 감출 수 없게 한다.
// 드러내는 것: 줄바꿈 · 탭 밖의 제어 글자, 너비 없는 글자와 방향 바꾸기, 꼬리표 글자(U+E0000-E007F), 변이 선택자 보충(U+E0100-E01EF). 순수 모듈.
const HIDDEN = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e\u2060-\u206f\u3164\ufeff\uffa0\ufff0-\ufffb]|[\u{e0000}-\u{e007f}\u{e0100}-\u{e01ef}]/gu

const code = (char) => {
  const hex = char.codePointAt(0).toString(16)
  return hex.length > 4 ? `\\u{${hex}}` : `\\u${hex.padStart(4, '0')}`
}

export const showHidden = (text) => String(text ?? '').replace(/\r\n/g, '\n').replace(HIDDEN, code)
