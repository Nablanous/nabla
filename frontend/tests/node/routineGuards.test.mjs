// 팀 루틴 경로 범위 · 후속 수정 한도 · 열린 PR 목록 판정(src/lib/routineGuards.js) 단위 시험.
import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import {
  clampMaxFollowups,
  formatAllowedPaths,
  openPrRows,
  parseAllowedPaths,
  scopeSummary,
  teamWriteGuards,
} from '../../src/lib/routineGuards.js'

describe('parseAllowedPaths & formatAllowedPaths', () => {
  test('formats stored path arrays and normalizes editor lines', () => {
    assert.equal(formatAllowedPaths(['docs/**', 'tests/**/test_*.py']), 'docs/**\ntests/**/test_*.py')
    assert.equal(formatAllowedPaths(null), '')
    assert.equal(formatAllowedPaths([]), '')

    assert.deepEqual(parseAllowedPaths(''), [])
    assert.deepEqual(parseAllowedPaths('   \n\r\n  '), [])
    assert.deepEqual(
      parseAllowedPaths('  docs/** \r\n\ntests/**/test_*.py\ndocs/**\n changelog.d/*.md \nsrc/a?b+c@1_2-3.js\nfoo..bar/baz.txt'),
      ['docs/**', 'tests/**/test_*.py', 'changelog.d/*.md', 'src/a?b+c@1_2-3.js', 'foo..bar/baz.txt'],
    )
  })

  test('enforces the 32-pattern count and 200-char length limits', () => {
    const thirtyTwo = Array.from({ length: 32 }, (_, i) => `docs/file-${i}.md`)
    assert.equal(parseAllowedPaths([...thirtyTwo, 'docs/file-0.md'].join('\n')).length, 32)
    assert.throws(
      () => parseAllowedPaths([...thirtyTwo, 'docs/file-32.md'].join('\n')),
      /at most 32/i,
    )

    const exact200 = 'a'.repeat(200)
    assert.deepEqual(parseAllowedPaths(exact200), [exact200])
    assert.throws(() => parseAllowedPaths('a'.repeat(201)), /200 characters/i)
  })

  test('rejects disallowed characters, leading slash, .. segments, and invalid **', () => {
    for (const bad of [
      '/docs/**',
      '../secret.txt',
      'docs/../README.md',
      '..',
      './docs/**',
      'docs//a.md',
      'docs/',
      'docs/my file.md',
      'docs\\a.md',
      'docs/$HOME',
      'docs/**.md',
      'a/foo**',
    ]) {
      assert.throws(() => parseAllowedPaths(bad), Error, `expected rejection for ${bad}`)
    }
  })
})

describe('clampMaxFollowups & teamWriteGuards', () => {
  test('clamps max_followups to 0..5 while preserving explicit 0', () => {
    assert.equal(clampMaxFollowups(0), 0)
    assert.equal(clampMaxFollowups('0'), 0)
    assert.equal(clampMaxFollowups(3), 3)
    assert.equal(clampMaxFollowups(5), 5)
    assert.equal(clampMaxFollowups(-2), 0)
    assert.equal(clampMaxFollowups(9), 5)
    assert.equal(clampMaxFollowups(3.9), 3)
    assert.equal(clampMaxFollowups(''), 2)
    assert.equal(clampMaxFollowups(undefined), 2)
    assert.equal(clampMaxFollowups(null), 2)
    assert.equal(clampMaxFollowups(NaN), 2)
    assert.equal(clampMaxFollowups('   '), 2)
    assert.equal(clampMaxFollowups('\t'), 2)
  })

  test('sends no boundary fields in research mode and validates them in maintain/build modes', () => {
    // 입력이 숨은 모드에서 기본값을 보내면 저장된 경계가 조용히 풀린다 - 빼면 서버가 저장본을 잇는다
    assert.deepEqual(teamWriteGuards('research', '/invalid/path', 5), {})
    assert.deepEqual(teamWriteGuards('maintain', 'docs/**\nchangelog.d/*.md', 0), {
      allowed_paths: ['docs/**', 'changelog.d/*.md'],
      max_followups: 0,
    })
    assert.deepEqual(teamWriteGuards('build', 'tests/**', 9), {
      allowed_paths: ['tests/**'],
      max_followups: 5,
    })
    assert.throws(() => teamWriteGuards('maintain', '../escape', 2), Error)
  })
})

describe('scopeSummary & openPrRows', () => {
  test('formats guardrails scope summary text', () => {
    assert.equal(scopeSummary(null), '')
    assert.equal(scopeSummary([]), '')
    assert.equal(scopeSummary(['docs/**']), 'Scoped to 1 path')
    assert.equal(scopeSummary(['docs/**', 'tests/**']), 'Scoped to 2 paths')
  })

  test('filters open PRs, orders newest first, caps at 5, and maps status fields', () => {
    assert.deepEqual(openPrRows(null), [])
    assert.deepEqual(openPrRows([]), [])

    const items = [
      { branch: 'routine/b1', pr_url: 'https://github.com/org/repo/pull/1', status: 'merged' },
      { branch: 'routine/b2', pr_url: 'https://github.com/org/repo/pull/2', status: 'closed' },
      { branch: 'routine/b3', pr_url: 'https://github.com/org/repo/pull/3', checks: 'passing' },
      { branch: 'routine/b4', pr_url: 'https://github.com/org/repo/pull/4', status: 'open', checks: 'pending' },
      { branch: 'routine/b5', status: 'open', checks: 'none' },
      { branch: 'routine/b6', pr_url: 'https://github.com/org/repo/pull/6', status: 'open', review: 'changes_requested' },
      { branch: 'routine/b7', pr_url: 'https://github.com/org/repo/pull/7', status: 'open', head_moved: true },
      {
        branch: 'routine/b8',
        pr_url: 'https://github.com/org/repo/pull/8',
        status: 'open',
        checks: 'failing',
        failing: ['pytest', 'lint'],
        review: 'changes_requested',
        head_moved: false,
      },
    ]

    const rows = openPrRows(items)
    assert.equal(rows.length, 5)
    assert.deepEqual(rows.map((r) => r.branch), ['routine/b8', 'routine/b7', 'routine/b6', 'routine/b5', 'routine/b4'])

    assert.deepEqual(rows[0], {
      branch: 'routine/b8',
      url: 'https://github.com/org/repo/pull/8',
      label: 'PR #8',
      prPending: false,
      checks: 'failing',
      checksLabel: 'Checks failing',
      failingTitle: 'pytest, lint',
      changesRequested: true,
      headMoved: false,
    })
    assert.equal(rows[1].headMoved, true)
    assert.equal(rows[2].changesRequested, true)
    assert.equal(rows[3].url, '')
    assert.equal(rows[3].branch, 'routine/b5')
    assert.equal(rows[3].checksLabel, '')
    assert.equal(rows[4].checksLabel, 'Checks pending')
  })

  test('orders by timestamp descending when timestamps are present and ignores unsafe URLs', () => {
    const rows = openPrRows([
      { branch: 'routine/newer', pr_url: 'https://github.com/org/repo/pull/10', created_at: '2026-12-01T10:00:00Z' },
      { branch: 'routine/older', pr_url: 'javascript:alert(1)', created_at: '2026-12-01T09:00:00Z' },
    ])
    assert.deepEqual(rows.map((r) => r.branch), ['routine/newer', 'routine/older'])
    assert.equal(rows[0].label, 'PR #10')
    assert.equal(rows[1].url, '')
  })

  test('keeps the newest dated item first when some items carry no time', () => {
    const rows = openPrRows([
      { branch: 'routine/noon', created_at: '2026-12-01T12:00:00Z' },
      { branch: 'routine/undated' },
      { branch: 'routine/ten', created_at: '2026-12-01T10:00:00Z' },
    ])
    assert.deepEqual(rows.map((r) => r.branch), ['routine/noon', 'routine/ten', 'routine/undated'])
  })

  test('calls a branch pending only when it was pushed and has no pull request yet', () => {
    const rows = openPrRows([
      { branch: 'routine/local', pr_url: null, pushed: false },
      { branch: 'routine/legacy', pr_url: null },
      { branch: 'routine/pushed', pr_url: null, pushed: true },
    ])
    assert.deepEqual(rows.map((r) => [r.branch, r.prPending]),
      [['routine/pushed', true], ['routine/legacy', false], ['routine/local', false]])
  })
})
