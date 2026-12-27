// Inbox 카드가 결정에 쓰는 Task 상세의 보드 줄 revision(D609 A안) - 승인 · 거절 본문에 `base_revision` 으로 싣고, 서버가 "그 뒤에 바뀌었다"(409 +
// `revision` 칸)고 답하면 카드는 상세를 다시 읽고 이 문장을 보인다. 상세에 revision 이 없으면(옛 서버 · 연결 범위의 상세) 아무것도 싣지 않는다 - 오늘과 같다.
// 멈춤은 싣지 않는다(D609 의 가정).

export const STALE_LINE = 'This request changed since you opened it. It has been reloaded, so check it and try again.'

/** 상세의 revision 이 어떤 상태인가 - `ready`(실을 값이 있다) · `unsettled`(서버가 실었지만 읽는 동안 줄이 흔들려 `null` - 이 값으로 결정하지 않고 다시
 *  읽는다) · `absent`(상세에 그 칸이 없다 - 옛 서버, 오늘처럼 싣지 않는다). 상세를 아직 못 읽은 것은 부르는 쪽이 따로 가린다. */
export function revisionState(detail) {
  const board = detail?.board
  if (!board || typeof board !== 'object' || !Object.prototype.hasOwnProperty.call(board, 'revision')) return 'absent'
  return typeof board.revision === 'string' && /^[0-9a-f]{16}$/.test(board.revision) ? 'ready' : 'unsettled'
}

/** `body` 에 상세의 revision 을 얹은 새 본문(`ready` 가 아니면 그대로). */
export function withRevision(body, detail) {
  return revisionState(detail) === 'ready' ? { ...body, base_revision: detail.board.revision } : body
}

/** 서버의 CAS 거절인가 - 409 이고 본문에 `revision` 칸이 있다(값은 null 일 수 있다: 줄이 없어졌다). 다른 409(이미 정해졌다 · 비용 승인 먼저)는 아니다. */
export function isStale(err) {
  return err?.status === 409 && !!err.body && typeof err.body === 'object' && Object.prototype.hasOwnProperty.call(err.body, 'revision')
}
