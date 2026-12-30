// Connect 의 실패에 접어 두는 까닭. Relay · Chat · 다른 컴퓨터가 오류에 실어 보낸 글에는 토큰이나 원격 진단 문구가 들 수 있어 화면에 싣지 않는다 - 여기 있는 고정 코드의 문장만 선다.
const REASONS = new Map(Object.entries({
  approval_denied: 'The other computer denied the request.',
  chat_not_ready: 'Chat did not load in time for device pairing.',
  chat_timeout: 'Chat did not respond in time.',
  clock_wrong: "This computer's clock is wrong. Turn on automatic date and time.",
  credential_expired: 'The pairing credential expired. Try again.',
  device_not_found: 'The other computer is no longer on your account.',
  direct_tls_required: 'The other computer needs an HTTPS address.',
  direct_unreachable: 'Both computers must be on the same network or Tailscale.',
  email_not_allowed: 'This relay does not accept your account.',
  engine_connect_unsupported: 'Update Nabla on this computer.',
  engine_unreachable: 'Chat is not running on this computer.',
  entitlement_required: 'Your plan does not include this relay.',
  host_offline: 'Open Nabla on the other computer, then try again.',
  invalid_host_response: 'The other computer could not accept the connection.',
  invalid_pairing_code: 'Copy it again from the other computer.',
  invalid_relay_url: 'Enter an address like https://relay.example.com.',
  invalid_shared_secret: 'The shared secret is wrong.',
  mint_timeout: 'The other computer did not answer.',
  not_signed_in: 'Sign in again.',
  oauth_not_enabled: 'This relay signs in with a shared secret. Enter it in Settings › Computers › Self-hosted relay (advanced).',
  pairing_busy: 'Another code is being checked.',
  pairing_cancelled: 'Device pairing was cancelled before Chat loaded.',
  pairing_code_not_found: 'Check the code, and that both computers use the same account.',
  pairing_code_rejected: 'It is wrong, expired or already used. Get a new one on the other computer.',
  rate_limited: 'Too many attempts. Wait a minute.',
  relay_unreachable: 'Nabla Connect did not answer.',
  shared_secret_disabled: 'This relay does not use a shared secret.',
  signed_out: 'Signed out before Chat answered.',
  wrong_environment: 'Chat paired a different computer than the one requested',
}))

/** `ErrorState` 의 `title` 과 `detail` - 모르는 코드는 제목만 남는다 */
export function connectError(title, err) {
  const code = err?.body?.error?.code
  if (code === 'this_computer_only') return { title: 'Open Nabla on this computer to do this' }
  return { title, detail: REASONS.get(code) }
}

/** Chat 짝짓기 실패의 상세 문구 - 알려진 고정 오류 코드에만 매핑하며 원격 오류 원문은 절대 화면에 내보내지 않는다 */
export function chatErrorReason(codeOrErr) {
  const code = typeof codeOrErr === 'string'
    ? codeOrErr
    : (codeOrErr?.localCode || codeOrErr?.body?.error?.code)
  return (typeof code === 'string' && REASONS.get(code)) || ''
}
