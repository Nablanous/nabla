"""웹 모드 주소 해석은 셸의 정책과 같은 반례 표로 대조한다."""
import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT


def test_web_addresses_match_shell_policy():
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("Node is required for browser address tests")
    cases = [None, '', ' ', 'example.com', ' example.com/a?q=x ', 'https://EXAMPLE.COM/x',
             'http://localhost:3000/a', 'localhost:3000', 'localhost.', 'sub.localhost:3000',
             '127.0.0.1:3000', '127.1:3000', '0x7f.0.0.1:3000', '2130706433:3000',
             '[::1]:3000/a', '[::]:3000', '[::ffff:7f00:1]:3000', '[2001:db8::1]/a',
             'https://bücher.example/', 'claude.ai', 'x.claude.ai.', 'gemini.google.com/app',
             'find something', 'not-a-host', 'a.b with spaces', '//example.com',
             'javascript:alert(1)', 'file:///tmp/a', 'data:text/html,test', 'blob:https://example.com/a',
             'mailto:a@example.com', 'about:blank', 'chrome://settings', 'ftp://example.com',
             'user@example.com', 'user:pass@example.com', 'https://user:pass@example.com',
             'https://', 'http://[bad]', 'https://a.example:99999', 'a.example:8080/x',
             'https://example.com/' + 'x' * 2048, 'x' * 2049]
    source = r"""
import assert from 'node:assert/strict'
import {pathToFileURL} from 'node:url'
import {createRequire} from 'node:module'
const web = await import(pathToFileURL(process.argv[1]))
const shell = createRequire(import.meta.url)(process.argv[2])
const cases = JSON.parse(process.argv[3])
for (const text of cases) assert.deepEqual(web.parseAddress(text), shell.parseAddress(text), JSON.stringify(text))
assert.deepEqual(web.parseAddress('example.com'), {url:'https://example.com/'})
assert.deepEqual(web.parseAddress('localhost:3000'), {url:'http://localhost:3000/'})
assert.deepEqual(web.parseAddress('find something'), {error:'address'})
assert.deepEqual(web.parseAddress('javascript:alert(1)'), {error:'scheme'})
console.log(cases.length)
"""
    result = subprocess.run([node, '--input-type=module', '-e', source,
                             str(REPO_ROOT / 'frontend/src/features/browser/address.js'),
                             str(REPO_ROOT / 'desktop/src/browser/policy.js'), json.dumps(cases)],
                            capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stderr
    assert int(result.stdout) == len(cases)
