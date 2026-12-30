import assert from 'node:assert/strict'
import test from 'node:test'
import { reportsOf, statusWord } from '../../src/features/chat/reportCards.js'

const session = { authenticated: true, via: 'session' }
const id = 'rep_' + '0'.repeat(26)
const body = { schema: 1, id, title: 'Routine failed', happened: 'Error', expected: 'Saved', steps: [], workaround: 'Save it without a limit.', app: { os: 'windows', version: '0.7.9' } }

function fixture(access = session) {
  const sends = []
  const detail = { id, thread_id: 'chat', status: 'waiting', title: 'Ignored', digest: 'first',
    excerpt: { available: true, on: false }, with_account: true, outgoing: JSON.stringify(body) }
  const signedIn = { email: 'reviewer@example.invalid' }
  // 서버와 같다: 신고의 답은 계정과 함께 보낼 때만 메일을 싣고, 설정의 답은 언제나 지금의 계정이다.
  const answer = () => ({ ...detail, account: detail.with_account ? signedIn.email : null })
  const client = {
    report: async () => answer(),
    share: async () => ({ account: signedIn.email }),
    editReport: async (_, patch) => {
      if ('with_account' in patch) detail.with_account = patch.with_account
      if ('excerpt' in patch) detail.excerpt.on = patch.excerpt
      detail.outgoing = JSON.stringify({ ...body, excerpt: detail.excerpt.on ? 'Last message' : undefined })
      detail.digest += 'x'
      return answer()
    },
    sendReport: async (_, digest) => { sends.push(digest); return { id, status: 'queued' } },
    dismissReport: async () => ({ id, status: 'not_sent' }),
  }
  const reports = reportsOf(client)
  reports.setAccess(access)
  return { detail, client, sends, reports, signedIn, card: reports.follow(id, 'chat') }
}

test('review is the server text and each switch replaces the consent the user can send', async () => {
  const { card, sends, detail } = fixture()
  await card.retry()
  const first = card.current()
  assert.equal(first.title, body.title)
  assert.equal(first.workaround, body.workaround)
  assert.equal(first.excerpt, null)
  assert.equal(first.account, 'reviewer@example.invalid')
  await card.act(first, 'account')
  assert.equal(card.current().withAccount, false)
  assert.equal(card.current().account, 'reviewer@example.invalid')
  await card.act(card.current(), 'excerpt')
  const shown = card.current()
  assert.equal(shown.outgoing, detail.outgoing)
  assert.equal(shown.excerpt, 'Last message')
  await card.act(first, 'send')
  assert.deepEqual(sends, [])
  await Promise.all([card.act(shown, 'send'), card.act(shown, 'send')])
  assert.deepEqual(sends, ['firstxx'])
  assert.equal(statusWord(card.current()), 'Sending')
})

test('the sender on the card is the one its consent was made for', async () => {
  const { card, client } = fixture()
  client.share = async () => ({ account: 'someone-else@example.invalid' })
  await card.retry()
  assert.equal(card.current().account, 'reviewer@example.invalid')
})

test('a changed digest refreshes the review without resending, including after an account change', async () => {
  const { card, sends, detail, client, signedIn } = fixture()
  await card.retry()
  const send = client.sendReport
  client.sendReport = async (_, digest) => {
    sends.push(digest)
    detail.outgoing = JSON.stringify({ ...body, title: 'New title' })
    detail.digest = 'new'
    signedIn.email = null
    throw Object.assign(new Error(), { status: 409, body: { detail: 'changed' } })
  }
  await card.act(card.current(), 'send')
  assert.deepEqual(sends, ['first'])
  assert.equal(card.current().title, 'New title')
  assert.equal(card.current().account, null)
  assert.ok(card.current().error)
  client.sendReport = send
  await card.act(card.current(), 'send')
  assert.deepEqual(sends, ['first', 'new'])
})

test('other chats, members, remote sessions and malformed text never acquire consent', async () => {
  for (const access of [session, { ...session, remote: true }, { ...session, via: 'account' }]) {
    const { card, detail, sends } = fixture(access)
    if (access === session) detail.thread_id = 'other'
    await card.retry()
    await card.act(card.current(), 'send')
    assert.deepEqual(sends, [])
  }
  const { card, detail, sends } = fixture()
  detail.outgoing = '<script>'
  await card.retry()
  assert.equal(card.current().status, 'failed')
  await card.act(card.current(), 'send')
  assert.deepEqual(sends, [])
})

test('turning reports off removes the old text and invalidates the waiting decision', async () => {
  const { card, detail, sends } = fixture()
  await card.retry()
  const initial = card.current()
  Object.assign(detail, { status: 'not_sent', thread_id: null, outgoing: '' })
  await card.retry()
  assert.deepEqual(card.current(), { status: 'not_sent', title: 'Problem report' })
  await card.act(initial, 'send')
  assert.deepEqual(sends, [])
})

test('a report without a thread can be dismissed from Settings only', async () => {
  const { card, detail, reports, sends } = fixture()
  detail.thread_id = null
  await card.retry()
  assert.equal(card.current().status, 'local')
  const dialog = reports.follow(id, null, session)
  await dialog.retry()
  await dialog.act(dialog.current(), 'dismiss')
  assert.equal(statusWord(dialog.current()), 'Not sent')
  assert.deepEqual(sends, [])
})
