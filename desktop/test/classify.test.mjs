// 업데이트 실패 분류(D148) — 조용히 다시 시도할 것과 사람에게 보일 것. `node --test desktop/test/*.test.mjs`.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { classify } = require('../src/update-core.js')

const err = (message, extra = {}) => Object.assign(new Error(message), extra)

test('a missing feed, a 404 and gateway errors are benign', () => {
  assert.equal(classify(err('HttpError: 404 Not Found', { statusCode: 404 })).kind, 'benign')
  assert.equal(classify(err('Cannot find latest.yml in the latest release artifacts (https://example/latest.yml): HttpError: 404')).kind, 'benign')
  assert.equal(classify(err('No published versions on GitHub')).kind, 'benign')
  for (const code of [502, 503, 504]) assert.equal(classify(err(`HttpError: ${code}`, { statusCode: code })).kind, 'benign')
})

test('network failures are benign', () => {
  for (const code of ['ENOTFOUND', 'ECONNREFUSED', 'ECONNRESET', 'ETIMEDOUT', 'EAI_AGAIN']) {
    assert.equal(classify(err(`request failed ${code}`, { code })).kind, 'benign', code)
  }
  assert.equal(classify(err('net::ERR_INTERNET_DISCONNECTED')).kind, 'benign')
  assert.equal(classify(err('net::ERR_CONNECTION_REFUSED')).kind, 'benign')
})

test('certificate and TLS failures are fatal — not quietly retried as offline', () => {
  for (const msg of ['net::ERR_CERT_DATE_INVALID', 'net::ERR_CERT_AUTHORITY_INVALID', 'net::ERR_SSL_PROTOCOL_ERROR',
    'self signed certificate in certificate chain SELF_SIGNED_CERT_IN_CHAIN', 'unable to verify the first certificate UNABLE_TO_VERIFY_LEAF_SIGNATURE']) {
    assert.equal(classify(err(msg)).kind, 'fatal', msg)
  }
  assert.equal(classify(err('net::ERR_INTERNET_DISCONNECTED')).kind, 'benign')
})

test('a checksum or signature problem is fatal even when a status code is also present', () => {
  assert.equal(classify(err('sha512 checksum mismatch, expected abc, got def')).kind, 'fatal')
  assert.equal(classify(err('ERR_UPDATER_INVALID_SIGNATURE: not signed by the application owner HttpError: 404')).kind, 'fatal')
})

test('install failures and anything unknown are fatal, with a one-line reason', () => {
  const out = classify(err('Installer exited with code 2\nstack line'))
  assert.deepEqual(out, { kind: 'fatal', reason: 'Installer exited with code 2' })
  assert.equal(classify(err('HttpError: 401 Unauthorized', { statusCode: 401 })).kind, 'fatal')
  assert.equal(classify('a plain string').kind, 'fatal')
  assert.equal(classify(null).reason, 'unknown error')
})
