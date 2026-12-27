// Add account 폼의 제안값 — 라벨에서 아이디 · 폴더를 짓는다. 서버(`roster._ID_RE`)가 최종 판정이고 여기는 미리 채움일 뿐이다.
// 계정 폴더 환경변수 이름은 서버 `accounts.store.ENV_NAMES` 와 같은 표다(D173 · D721).
export const ACCOUNT_ENV_NAMES = Object.freeze({
  claude: 'CLAUDE_CONFIG_DIR',
  codex: 'CODEX_HOME',
  kimi: 'KIMI_CODE_HOME',
})
export function accountEnvName(vendor) {
  return Object.prototype.hasOwnProperty.call(ACCOUNT_ENV_NAMES, vendor) ? ACCOUNT_ENV_NAMES[vendor] : ''
}
export const ACCOUNT_ID_RE = /^[a-z][a-z0-9_-]{0,31}$/
export function slugifyLabel(label) {
  return String(label || '').normalize('NFKD').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 20).replace(/-+$/, '')
}
export function suggestAccountId(vendor, label, taken = []) {
  const used = new Set(taken)
  const base = `${vendor}-${slugifyLabel(label) || 'account'}`.slice(0, 28).replace(/-+$/, '')
  if (!used.has(base)) return base
  for (let i = 2; i < 100; i++) if (!used.has(`${base}-${i}`)) return `${base}-${i}`
  return base
}
export function suggestConfigDir(prefix, label) {
  return prefix ? prefix + (slugifyLabel(label) || 'account') : ''
}
