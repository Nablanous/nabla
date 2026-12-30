// Settings 의 찾기(D879)의 순수 규칙 - 무엇을 찾고, 어떤 차례로 보이고, 없는 자리를 결과로 내지 않는가.
import assert from 'node:assert/strict'
import test from 'node:test'
import { SECTION_IDS, sectionById, visibleSections } from '../../src/components/settings/sections.js'
import { NABLA_SETTINGS, openFold, searchableSettings, searchSettings, settingsRow, strayRows } from '../../src/components/settings/settingsSearch.js'

const ENGINE = [
  { section: 'new-threads', id: 'default-model', title: 'Default model', terms: ['new thread provider model'] },
  { section: 'shortcuts', id: 'keybinding-terminal.toggle', title: 'Terminal: Toggle', terms: ['mod+j'], secondary: true },
  { section: 'voice', id: 'terminal-voice', title: 'Voice in the terminal', terms: [] },
]
const everything = searchableSettings({ sections: visibleSections({ engine: true }), have: ['owner', 'people', 'desktop', 'mcp', 'local'], engineRows: ENGINE })
const titles = (query, settings = everything) => searchSettings(query, settings).map((row) => row.title)

test('every section answers to its own name, first', () => {
  for (const id of SECTION_IDS) assert.equal(titles(sectionById(id).title)[0], sectionById(id).title)
})

test('every row of the table answers to its own title and stands in a real section', () => {
  assert.deepEqual(strayRows(), [])
  for (const row of NABLA_SETTINGS) assert.ok(searchSettings(row.title, everything).slice(0, 3).some((hit) => hit.title === row.title && hit.section === row.section), row.title)
  const keys = everything.map((row) => row.key)
  assert.equal(new Set(keys).size, keys.length)
})

test('people find a setting by the word they would use', () => {
  const finds = [['dark mode', 'Theme'], ['budget', 'Daily cap for this data folder (USD)'], ['sleep', 'Keep awake while agents work'], ['cookies', 'Browsing data'],
    ['chatgpt', 'Remote MCP'], ['qr', 'Pair a device'], ['bug', 'Report a problem'], ['hotkeys', 'Shortcuts'], ['embeddings', 'Search by meaning'], ['invite', 'People on this computer']]
  for (const [query, title] of finds) assert.ok(titles(query).slice(0, 3).includes(title), `${query}: ${titles(query).slice(0, 5).join(' | ')}`)
})

test('all words must match, in any order and case, and punctuation does not matter', () => {
  assert.equal(titles('MODEL  default')[0], 'Default model')
  assert.deepEqual(titles('version updates').slice(0, 1), ['Version & updates'])
  assert.deepEqual(titles('theme zebra'), [])
  assert.deepEqual(titles(''), [])
  assert.deepEqual(titles(' ?! '), [])
})

test('a keybinding ranks below the settings, whatever its title', () => {
  const found = titles('terminal')
  assert.equal(found.at(-1), 'Terminal: Toggle')
  assert.ok(found.length > 1)
})

test('a setting that this window does not have is not a result', () => {
  const member = searchableSettings({ sections: visibleSections({ member: true }), have: [], engineRows: ENGINE })
  assert.deepEqual([...new Set(member.map((row) => row.section))].sort(), ['about', 'account', 'appearance', 'memory'])
  assert.ok(!titles('report a problem', member).length)
  assert.ok(!titles('problem reports', member).length)
  assert.ok(!titles('nabla connect', member).includes('Nabla Connect'))
  const web = searchableSettings({ sections: visibleSections({ engine: false, mcp: false }), have: ['owner'] })
  for (const [query, title] of [['sleep', 'Keep awake while agents work'], ['remote mcp', 'Remote MCP'], ['invite', 'People on this computer'], ['voice', 'Voice']]) {
    assert.ok(!titles(query, web).includes(title), title)
  }
  assert.ok(titles('identities', web).includes('Agent identities'))
})

test('the row is found by its title, or by its id on a page of the engine', () => {
  const node = (tag, text, row = null, runtime = false) => ({ tag, textContent: text, closest: (selector) => (selector === '.settings-row' ? row : runtime || null) })
  const themeRow = { name: 'theme row' }
  const heads = [node('H3', 'Version & updates'), node('SPAN', 'Theme', { name: 'the engine row' }, true), node('SPAN', ' Theme ', themeRow), node('H3', 'Custom rules  more')]
  const byId = { 'voice-transcription': { name: 'group' } }
  const root = { querySelectorAll: () => heads, querySelector: (selector) => byId[/"(.*)"/.exec(selector)[1]] || null }
  assert.equal(settingsRow(root, { title: 'Theme' }), themeRow)
  assert.equal(settingsRow(root, { title: 'Version & updates' }), heads[0])
  assert.equal(settingsRow(root, { title: 'Custom rules' }), heads[3])
  assert.equal(settingsRow(root, { title: 'Version' }), heads[0])
  assert.equal(settingsRow(root, { title: 'Nothing like it' }), null)
  const late = { id: 'speech-models', near: 'voice-transcription', title: 'Transcription models' }
  assert.equal(settingsRow(root, late), null)
  assert.equal(settingsRow(root, late, { late: true }), byId['voice-transcription'])
  assert.equal(settingsRow(null, late), null)
  assert.equal(settingsRow(root, { title: 'Theme', page: true }), null)
})

test('a row in a closed Advanced fold has its fold opened, and nothing else is pressed', () => {
  const pressed = []
  const button = (text) => ({ textContent: text, click: () => pressed.push(text) })
  const group = { querySelectorAll: () => [button('Recent commits'), button(' Advanced ')] }
  const root = { querySelector: (selector) => (selector === '[id="text-generation"]' ? group : null) }
  const row = { id: 'thread-title-instructions', near: 'text-generation', folded: true }
  assert.equal(openFold(root, row), true)
  assert.deepEqual(pressed, [' Advanced '])
  assert.equal(openFold(root, { ...row, folded: undefined }), false)
  assert.equal(openFold(root, { ...row, near: 'elsewhere' }), false)
  assert.equal(openFold(null, row), false)
  assert.deepEqual(pressed, [' Advanced '])
})
