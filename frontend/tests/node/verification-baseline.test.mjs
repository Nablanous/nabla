// 검증 기준선 승인 카드의 순수 도우미 단위 시험(node --test).
import test from 'node:test'
import assert from 'node:assert/strict'
import { categoryLabel, changeDetail, shortHash, statusLabel, subjectContext, verificationBaselineRows, versionLabel } from '../../src/lib/verificationBaseline.js'

const H1 = '1'.repeat(64)
const H2 = '2'.repeat(64)
const B1 = 'a'.repeat(64)

test('verificationBaselineRows filters only valid pending rows with binding and both hashes', () => {
  const valid = { id: 'vba_' + B1, binding: B1, state: 'pending', old_baseline_hash: H1, new_baseline_hash: H2 }
  const rows = [
    valid,
    { ...valid, state: 'approved' },
    { ...valid, state: 'rejected' },
    { ...valid, binding: '' },
    { ...valid, old_baseline_hash: '' },
    { ...valid, new_baseline_hash: '' },
    null,
  ]
  assert.deepEqual(verificationBaselineRows(rows), [valid])
  assert.deepEqual(verificationBaselineRows(null), [])
})

test('versionLabel and subjectContext format human-readable target and version without raw hashes', () => {
  assert.equal(versionLabel({ old_baseline_version: 1 }), 'Version 1 → 2')
  assert.equal(versionLabel({ old_baseline_version: 3 }), 'Version 3 → 4')
  assert.equal(versionLabel({ old_baseline_version: 0 }), 'Version 1 → 2')
  assert.equal(versionLabel(null), 'Version 1 → 2')
  assert.equal(subjectContext({ subject: { team_id: 'verify_team', run_id: 'run_42' } }), 'verify_team · run_42')
  assert.equal(subjectContext({ subject: { team_id: 'team', root_run_id: 'run_root' } }), 'run_root')
  assert.equal(subjectContext({ subject: { squad_id: 'legacy_team', run_id: 'run_9' } }), 'legacy_team · run_9')
  assert.equal(subjectContext(null), '')
})

test('shortHash, categoryLabel, statusLabel and changeDetail format metadata cleanly', () => {
  assert.equal(shortHash(H1), '111111111111')
  assert.equal(shortHash('absent'), 'absent')
  assert.equal(shortHash(''), '—')
  assert.equal(categoryLabel('fixture'), 'Fixture')
  assert.equal(categoryLabel('config'), 'Config')
  assert.equal(categoryLabel('verification_file'), 'Test')
  assert.equal(categoryLabel('unknown'), 'Baseline')
  assert.equal(statusLabel('modified'), 'Modified')
  assert.equal(statusLabel('added'), 'Added')
  assert.equal(statusLabel('deleted'), 'Removed')
  assert.equal(changeDetail({ old_lines: 20, new_lines: 12 }), '-8 lines')
  assert.equal(changeDetail({ old_version: 1, new_version: 2, changed_fields: ['checks'] }), 'v1 to v2 · checks')
  assert.equal(changeDetail({ new_lines: 15 }), '+15 lines')
})
