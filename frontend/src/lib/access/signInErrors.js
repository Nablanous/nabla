// Google 로그인과 과거 메일 확인에서 돌아오는 오류의 문장(LP2 · D482). 서버·클라이언트가 정하는 닫힌 코드만 읽고, 모르는 코드는 failed 로 읽는다 -
// 주소 조각은 누구나 쓸 수 있으니 그 글을 화면에 그대로 옮기지 않는다.
export const SIGN_IN_ERRORS = {
  not_invited: 'This Google account is not invited to this Nabla. Ask its owner to invite you.',
  needs_pro: 'This Nabla needs a Pro license before members can sign in. Ask its owner.',
  no_seat: 'All member seats on this Nabla are in use. Ask its owner for a seat.',
  email_unverified: "This Google account's email address is not verified. Verify it with Google, then try again.",
  expired: 'The sign-in took too long or was already used. Try again.',
  unavailable: 'Sign-in is unavailable right now. Try again later.',
  failed: 'Sign-in failed. Try again.',
  invite_email_failed: 'Email confirmation failed or expired. Ask the owner for a new invite link.',
}

// 이 브라우저의 계정 세션을 Free 설치가 요청마다 거절한다(D548) - 상태의 `refused: "needs_pro"`. 로그아웃 단추가 그 쿠키를 거두고, owner 는 같은 화면에서 다시 들어온다.
export const PRO_REFUSED = 'This Nabla needs a Pro license before members can use it.'

// 다른 기기의 로그인이 꺼져 있다 - 한 사람 모드의 원격 요청, 또는 다른 기기의 로그인이 닫힌 사람 여럿 모드.
export const SIGN_IN_OFF = 'Sign-in from other devices is off on this computer.'

// 이 PC 의 화면인데 Google 로그인도 자동 로그인도 없다(D507) - 토큰을 붙여 넣는 입구는 없으므로 갈 수 있는 곳을 말한다.
export const NO_SIGN_IN = "Nabla can't sign you in at this address. Open it at this computer's own address or in the desktop app, or set up Google sign-in."

export const signInErrorMessage = (code) => (Object.hasOwn(SIGN_IN_ERRORS, code) ? SIGN_IN_ERRORS[code] : SIGN_IN_ERRORS.failed)
