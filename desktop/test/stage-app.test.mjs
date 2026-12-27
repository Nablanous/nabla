// stage-app 이 엔진 웹의 꾸러미를 까는 pnpm 인자(lib.mjs 의 RUNTIME_WEB_INSTALL)
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { RUNTIME_WEB_INSTALL } from '../scripts/lib.mjs'

test('stage-app installs the engine web packages from the lockfile, without install scripts, as copies', () => {
  assert.equal(RUNTIME_WEB_INSTALL[0], 'install')
  for (const flag of ['--frozen-lockfile', '--ignore-scripts', '--config.package-import-method=copy']) {
    assert.ok(RUNTIME_WEB_INSTALL.includes(flag), flag)
  }
})
