"""공개 Task의 호환 승인 사유가 Inbox에서 같은 닫힘 설명으로 보이는지 실제 마크업으로 잰다."""
import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT


SCRIPT = r"""
const esbuild = require('esbuild')
const React = require('react')
const { renderToStaticMarkup } = require('react-dom/server')
const Module = require('module')
const path = require('path')
;(async () => {
  const result = await esbuild.build({
    entryPoints: ['src/components/inbox/TaskFacts.jsx'], bundle: true, write: false,
    platform: 'node', format: 'cjs', jsx: 'automatic', external: ['react', 'react-dom'],
    plugins: [{ name: 'registry-fixture', setup(build) {
      build.onResolve({ filter: /\/liveData\.js$/ }, () => ({ path: 'registry', namespace: 'fixture' }))
      build.onLoad({ filter: /.*/, namespace: 'fixture' }, () => ({
        contents: 'export const useLiveRegistry = () => ({ roster: [] })', loader: 'js',
      }))
    } }],
  })
  const filename = path.resolve('task-facts-test.cjs')
  const compiled = new Module(filename)
  compiled.paths = Module._nodeModulePaths(process.cwd())
  compiled._compile(result.outputFiles[0].text, filename)
  const TaskFacts = compiled.exports.default
  const approvals = [
    { reason: 'team_changed' },
    { reason: 'team_changed', reason_code: 'team_changed' },
    { reason: 'expired' },
  ]
  const task = { source: { kind: 'run_request' }, assignee: { team_id: 'reviewer' }, permission: 'plan' }
  process.stdout.write(JSON.stringify(approvals.map(approval => renderToStaticMarkup(
    React.createElement(TaskFacts, { task: { ...task, approval } }),
  ))))
})().catch(error => { console.error(error); process.exitCode = 1 })
"""


def test_legacy_and_new_closed_reasons_render_the_same_explanation():
    frontend = REPO_ROOT / "frontend"
    if not shutil.which("node") or not (frontend / "node_modules" / "esbuild").exists():
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("frontend tools are not installed")
    rendered = subprocess.run(["node", "-"], input=SCRIPT, cwd=frontend, capture_output=True,
                              encoding="utf-8", timeout=30)
    assert rendered.returncode == 0, rendered.stderr
    canonical, compatible, expired = json.loads(rendered.stdout)
    assert canonical == compatible
    assert 'data-testid="closed-reason"' in compatible
    assert "The team changed after this was requested, so the request was closed." in compatible
    assert "This request expired before anyone approved it." in expired
