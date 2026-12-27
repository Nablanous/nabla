import assert from 'node:assert/strict'
import { test } from 'node:test'
import { outsideHost } from '../../src/lib/outsidePicture.js'

const PAGE = 'http://127.0.0.1:8000'

test('a picture on another host is asked about, with the name it would come from', () => {
  assert.equal(outsideHost('https://example.com/a.png?q=secret', PAGE), 'example.com')
  assert.equal(outsideHost('//cdn.example.com/a.png', PAGE), 'cdn.example.com')
  assert.equal(outsideHost('http://192.168.0.12:8080/a.png', PAGE), '192.168.0.12:8080')
})

test('what never leaves this computer is drawn at once', () => {
  for (const src of ['data:image/png;base64,AAAA', `${PAGE}/api/a.png`, 'http://localhost:3000/a.png', 'http://[::1]/a.png', 'chart.png', '', undefined]) {
    assert.equal(outsideHost(src, PAGE), null, String(src))
  }
})
