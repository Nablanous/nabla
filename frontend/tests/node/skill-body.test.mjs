// 절이 없는 스킬 본문(lib/skills.js 의 skillBody) - 머리가 있을 때만 첫 머리 하나를 빼고, 본문 안의 가로줄과 머리 없는 글은 그대로 둔다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { skillBody } from '../../src/lib/skills.js'

const STUDIO_MARKDOWN = [
  '---',
  'name: harbor_tide',
  'description: Checks harbor tide and wind.',
  'visibility: internal',
  'icon: book',
  'skill_format: studio_markdown',
  'display_name: Harbor tide check',
  '---',
  'Step 1: check tide gauge.',
  'Step 2: log wind speed.',
  '',
].join('\n')

test('strips the YAML frontmatter from a skill that has a header', () => {
  const body = skillBody({ content: STUDIO_MARKDOWN, reasons: [] })
  assert.equal(body, 'Step 1: check tide gauge.\nStep 2: log wind speed.')
  assert.doesNotMatch(body, /skill_format|visibility:|display_name:/)
})

test('keeps the full text when reasons includes no_head even if the text starts with ---', () => {
  const content = '---\nFirst note.\n---\nSecond note.\n'
  assert.equal(skillBody({ content, reasons: ['no_head'] }), '---\nFirst note.\n---\nSecond note.')
})

test('strips only the first header and keeps horizontal rules inside the body', () => {
  const content = [
    '---',
    'name: harbor_tide',
    'description: Checks harbor tide and wind.',
    'skill_format: studio_markdown',
    'display_name: Harbor tide check',
    '---',
    'Step 1: check tide gauge.',
    '',
    '---',
    '',
    'Step 2: log wind speed.',
    '',
    '---',
    'End.',
    '',
  ].join('\n')
  assert.equal(
    skillBody({ content, reasons: [] }),
    'Step 1: check tide gauge.\n\n---\n\nStep 2: log wind speed.\n\n---\nEnd.',
  )
})

test('returns an empty string when the body after the header is empty or whitespace only', () => {
  assert.equal(skillBody({ content: '---\nname: empty_skill\ndescription: Empty\n---\n', reasons: ['empty_body'] }), '')
  assert.equal(skillBody({ content: '---\nname: empty_skill\ndescription: Empty\n---\n\n   \t\n', reasons: ['empty_body'] }), '')
  assert.equal(skillBody({ content: '---\nname: empty_skill\ndescription: Empty\n---', reasons: ['empty_body'] }), '')
  assert.equal(skillBody({ content: '', reasons: ['no_head'] }), '')
  assert.equal(skillBody(null), '')
})

test('handles CRLF, leading BOM, unclosed dashes, and headerless content without stripping body text', () => {
  const crlf = '\ufeff---\r\nname: win_skill\r\ndescription: Windows lines\r\n---\r\n\r\nStep 1.\r\nStep 2.\r\n'
  assert.equal(skillBody({ content: crlf, reasons: [] }), 'Step 1.\nStep 2.')
  assert.equal(skillBody({ content: '---\nNot closed at all\nStill body\n', reasons: [] }), '---\nNot closed at all\nStill body')
  assert.equal(skillBody({ content: '# Heading\n\nBody text.\n', reasons: [] }), '# Heading\n\nBody text.')
})
