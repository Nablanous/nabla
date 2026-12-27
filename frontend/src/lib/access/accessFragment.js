// 공급자 오류의 원문은 표시하지 않는다. 표준 메일 확인의 실패는 초대 없이 일반 로그인으로 폴백하지 않는다.
export function readSignInFragment(hash = '') {
  const params = new URLSearchParams(hash.replace(/^#/, '').split('#', 1)[0])
  const providerError = params.has('sb') && params.has('error_code')
  return {
    linkToken: providerError ? null : params.get('nabla-token'),
    loginError: providerError ? 'invite_email_failed' : params.get('login-error'),
    invite: providerError ? '' : params.has('invite') ? params.get('invite') : null,
    clear: params.has('sb') || params.has('access_token') || params.has('refresh_token')
      || params.has('nabla-token') || params.has('login-error') || params.has('invite'),
  }
}
