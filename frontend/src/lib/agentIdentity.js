// 에이전트 Nostr 신원(D589)의 화면 판정 — 순수 함수라 node 시험(tests/surface/test_agent_detail_logic.py)이 표로 잰다.
//   · identityLine — 상태 여덟(+ 읽을 수 없는 기록)의 한 줄과 색조. 문장은 PRD §4.4 · 서버의 고정 문장과 같다(키링 없음 = app_secrets.UNAVAILABLE_MESSAGE).
//   · identityActions — 그 상태에서 줄 수 있는 단추(차례대로). 비밀 열쇠를 다루는 단추는 이 PC 의 브라우저 세션에서만 서버가 받는다.
//   · shortNpub · passphraseProblem · restoreBody · restoreSummary · backupFileName — 창의 작은 판정.
// 화면은 비밀 열쇠(nsec)를 보이지도 받지도 않는다. 꺼내는 길은 암호 백업(ncryptsec) 하나이고, 받는 칸에 nsec 를 붙이면 보내기 전에 막는다.

export const PASSPHRASE_MIN = 12
export const STRENGTHS = [
  { value: 16, label: 'Standard — opens in most Nostr apps' },
  { value: 18, label: 'Stronger — slower to open' },
]
export const RAW_SECRET = "This is a secret key. Nabla never asks for one."

const LINES = {
  ready: { text: "Ready. The secret key stays in this computer's secure storage", tone: 'ok' },
  none: { text: 'No identity yet', tone: 'mut' },
  unavailable: { text: 'Secure storage is not available on this computer', tone: 'warn' },
  key_missing: { text: "This computer doesn't have this agent's key.", tone: 'warn' },
  mismatch: { text: "The key on this computer doesn't match this identity", tone: 'warn' },
  moved: { text: 'The data folder moved. Reconnect the key', tone: 'warn' },
  deleted: { text: 'Deleted. Restore it from a backup or create a new identity', tone: 'mut' },
  unreadable: { text: "The identity record can't be read", tone: 'warn' },
}

/** 상태 줄 `{ text, tone }` — tone 은 'ok' | 'warn' | 'mut'. 지워진 에이전트의 신원(orphaned)은 에이전트가 다시 있는지에 따라 말이 다르다. */
export function identityLine(view) {
  if (!view) return { text: 'Checking…', tone: 'mut' }
  if (view.state === 'orphaned') {
    return view.agent_exists
      ? { text: 'An earlier agent with this ID had this identity', tone: 'warn' }
      : { text: 'The agent was removed. The key is kept until you delete it', tone: 'warn' }
  }
  return LINES[view.state] || { text: String(view.state || 'Unknown'), tone: 'mut' }
}

/** 그 상태의 단추들(차례대로) — 'create' | 'backup' | 'restore' | 'rotate' | 'relink' | 'adopt' | 'fresh' | 'delete'.
 *  `fresh` 는 orphaned 신원을 두고 새 신원으로 시작하는 길이다(앞 신원을 지운 뒤 새로 만든다 — 확인을 거친다). */
export function identityActions(view) {
  switch (view?.state) {
    case 'ready': return ['backup', 'rotate', 'delete']
    case 'none': case 'unavailable': return ['create']
    case 'deleted': return ['restore', 'create']        // 지운 신원은 다음 읽기가 다시 만들지 않는다 — 사람이 고른다
    case 'key_missing': case 'mismatch': return ['restore', 'rotate', 'delete']
    case 'moved': return ['relink', 'restore', 'delete']
    case 'orphaned': return view.agent_exists ? ['adopt', 'fresh'] : ['backup', 'delete']   // 지워진 에이전트의 신원은 Settings 에만 보인다
    default: return []
  }
}

/** npub 의 짧은 꼴 — 앞 12자 · 끝 6자. 온전한 글은 복사 단추와 title 이 준다. */
export function shortNpub(npub) {
  const text = String(npub || '')
  return text.length > 24 ? `${text.slice(0, 12)}…${text.slice(-6)}` : text
}

/** 백업 암호의 문제(없으면 '') — 서버와 같은 하한(공백만은 안 된다)과 다시 친 글의 일치. */
export function passphraseProblem(passphrase, again) {
  const text = String(passphrase || '')
  if (text.trim().length < PASSPHRASE_MIN) return `Use a passphrase of at least ${PASSPHRASE_MIN} characters`
  if (text !== String(again || '')) return "The passphrases don't match"
  return ''
}

/** 되살리기 요청의 본문 `{ body } | { error }`. 붙인 글이 `{` 로 시작하면 "모두 백업" 파일(JSON)이고, 아니면 한 에이전트의 ncryptsec 이다(그때 `subject` 가 대상).
 *  nsec 는 보내지 않는다 — 서버도 거절하지만 그 글이 요청에 실리기 전에 여기서 막는다. */
export function restoreBody(text, passphrase, subject = null) {
  const pasted = String(text || '').trim()
  if (!pasted) return { error: 'Paste a backup first' }
  if (/^nsec1/i.test(pasted)) return { error: RAW_SECRET }
  if (!passphrase) return { error: 'Enter the backup passphrase' }
  if (pasted.startsWith('{')) {
    let doc = null
    try { doc = JSON.parse(pasted) } catch { return { error: "That isn't a Nabla identity backup" } }
    // 파일의 줄마다 — 암호 백업 자리에 날 nsec 가 들어 있으면 그 파일은 보내지 않는다
    const entries = Array.isArray(doc?.identities) ? doc.identities : []
    if (entries.some((entry) => /^\s*nsec1/i.test(String(entry?.ncryptsec ?? '')))) return { error: RAW_SECRET }
    return { body: { backup: doc, passphrase } }
  }
  if (!subject) return { error: 'Restore this backup from the agent it belongs to' }
  return { body: { backup: pasted, passphrase, kind: subject.kind, subject_id: subject.id } }
}

/** 되살리기 결과 한 줄 — "Restored 2 · 1 failed" 와 실패한 줄들의 까닭. */
export function restoreSummary(results) {
  const rows = Array.isArray(results) ? results : []
  const ok = rows.filter((r) => r.result === 'restored' || r.result === 'imported').length
  const failed = rows.filter((r) => r.result === 'failed')
  const head = failed.length ? `Restored ${ok} · ${failed.length} failed` : `Restored ${ok}`
  return { text: head, failures: failed.map((r) => `${r.id}: ${r.reason || 'failed'}`) }
}

/** 내려받는 파일 이름 — 한 에이전트는 ncryptsec 글 파일, 모두 백업은 JSON. */
/** 신원 없는 대상의 수 — Settings 의 `Create identities for all agents` 단추 옆 수. 지워진 에이전트의 기록은 세지 않는다. */
export function missingCount(rows) {
  return (Array.isArray(rows) ? rows : []).filter((row) => row.state === 'none' || (row.state === 'deleted' && row.agent_exists !== false)).length
}

export function backupFileName(subject = null, date = new Date()) {
  const day = date.toISOString().slice(0, 10)
  if (!subject) return `nabla-agent-identities-${day}.json`
  const slug = String(subject.id || 'agent').toLowerCase().replace(/[^a-z0-9_-]+/g, '-')
  return `nabla-${subject.kind === 'platform' ? 'del' : slug}-nostr-key-${day}.txt`
}
