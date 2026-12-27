// 봇의 그림 하나(D593, D873) - 서버가 실은 data: URL 만 그림으로 받는다. 사진(PNG · JPEG · WebP)은 바탕이 있을 수 있어 원으로 자르고, 앱의 캐릭터(SVG)는 서버가 이름에서 그린 것이라
// 자르지 않는다(`backend/bot_marks.py` - 봇이 보낸 SVG 는 서버가 받지 않는다).
const PICTURE = /^data:image\/(png|jpeg|webp|svg\+xml);base64,/

/** 그릴 수 있는 그림이면 그 주소, 아니면 '' */
export const pictureUrl = (value) => (typeof value === 'string' && PICTURE.test(value) ? value : '')

/** 자르지 않는 그림인가 */
export const isCharacter = (url) => url.startsWith('data:image/svg+xml;')
