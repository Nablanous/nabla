"""공개 Vite 서버의 파일 접근 경계를 해석된 설정과 실제 HTTP로 검사한다.

실제 vite.config.js를 임시 작업공간에 복사하고, 그 설정이 부르는 런타임 보조 모듈(`runtime/apps/web/vite/nablaNative.ts`)과
그 모듈이 상대 경로로 부르는 런타임 파일을 같은 자리에 옮긴 뒤 의존성만 링크한다. 그래서 잰 허용 목록은 엔진 웹 폴더까지 넓힌
진짜 목록이다(D685 M3). 임시 파일만 청하며, 상주 서버나 실제 설정 데이터는 읽지 않는다. 허용 목록을 넓히거나 거절 목록을 비운
대조 서버에서는 같은 파일이 나와야 한다. 앱의 문서가 남의 틀에 들지 않게 하는 머리도 같은 서버와 상주의 `vite preview` 에서 잰다.
도구가 없으면 CI에서는 실패한다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
RUNTIME = REPO_ROOT / "runtime"
HELPER = RUNTIME / "apps" / "web" / "vite" / "nablaNative.ts"
VITE_DEFAULT_DENY = [".env", ".env.*", "*.{crt,pem}", "**/.git/**"]
RELATIVE_IMPORT = re.compile(r"""^import\b[^'"]*?\bfrom\s+["'](\.[^"']+)["']""", re.M)

PROBE = r"""
import http from 'node:http'
import { realpathSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const [frontend, runtimeDependency] = process.argv.slice(2)
const vite = await import(pathToFileURL(createRequire(path.join(frontend, 'package.json')).resolve('vite')).href)
const { config } = await vite.loadConfigFromFile(
  { command: 'serve', mode: 'development' }, path.join(frontend, 'vite.config.js'), frontend)
const workspace = path.dirname(frontend)
const page = (server) => new Promise((resolve, reject) => {
  http.get(`http://127.0.0.1:${server.httpServer.address().port}/`, { agent: false, headers: { accept: 'text/html' } }, (response) => {
    response.resume()
    resolve({ status: response.statusCode, csp: response.headers['content-security-policy'], frame: response.headers['x-frame-options'] })
  }).on('error', reject)
})
const results = {}
for (const mode of ['as-is', 'wide-allow', 'no-deny']) {
  const fs = { ...config.server.fs }
  if (mode === 'wide-allow') fs.allow = [vite.searchForWorkspaceRoot(frontend), ...fs.allow]
  if (mode === 'no-deny') fs.deny = []
  const server = await vite.createServer({
    ...config, configFile: false, root: frontend, envDir: frontend,
    // 정적 파일 경계만 잰다. React 플러그인의 의존성 사전 빌드는 시작하지 않는다.
    plugins: [],
    cacheDir: path.join(workspace, `cache-${mode}`), logLevel: 'silent', clearScreen: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { ...config.server, host: '127.0.0.1', port: 0, strictPort: false, watch: null, hmr: false, fs },
  })
  try {
    await server.listen()
    const origin = `http://127.0.0.1:${server.httpServer.address().port}`
    const get = (url) => new Promise((resolve, reject) => {
      const request = http.get(origin + url, { agent: false }, (response) => {
        const chunks = []
        response.on('data', (chunk) => chunks.push(chunk))
        response.on('end', () => resolve({ status: response.statusCode, body: Buffer.concat(chunks).toString('utf8') }))
        response.on('error', reject)
      })
      request.setTimeout(10000, () => request.destroy(new Error('file-access request timed out')))
      request.on('error', reject)
    })
    const fsUrl = (file) => '/@fs/' + encodeURI(file.split(path.sep).join('/')).replace(/#/g, '%23').replace(/\?/g, '%3F')
    const deps = path.join(realpathSync(path.join(frontend, 'node_modules')),
      '@fontsource/jetbrains-mono/files/jetbrains-mono-latin-400-normal.woff2')
    const runtime = path.join(workspace, 'runtime')
    results[mode] = {
      allow: server.config.server.fs.allow, deny: server.config.server.fs.deny, strict: server.config.server.fs.strict,
      page: await page(server),
      public: await get('/public-marker.txt'), dependencies: await get(fsUrl(deps)),
      outside: await get(fsUrl(path.join(workspace, 'workspace-marker.txt'))),
      denied: await get('/private-marker.pem'), deniedFs: await get(fsUrl(path.join(frontend, 'private-marker.pem'))),
      runtimeWeb: await get(fsUrl(path.join(runtime, 'apps', 'web', 'web-marker.txt'))),
      runtimePackages: await get(fsUrl(path.join(runtime, 'packages', 'package-marker.txt'))),
      runtimeAssets: await get(fsUrl(path.join(runtime, 'assets', 'asset-marker.txt'))),
      runtimeRoot: await get(fsUrl(path.join(runtime, 'runtime-root-marker.txt'))),
      runtimeDenied: await get(fsUrl(path.join(runtime, 'apps', 'web', 'private-marker.pem'))),
      ...(runtimeDependency ? { runtimeDependency: await get(fsUrl(runtimeDependency)) } : {}),
    }
  } finally { await server.close() }
}
const built = await vite.preview({
  ...config, configFile: false, root: frontend, envDir: frontend, plugins: [], logLevel: 'silent', preview: { host: '127.0.0.1', port: 0 },
})
try { results.preview = { page: await page(built) } } finally { await built.close() }
console.log(JSON.stringify(results))
"""


def _code(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


def test_the_config_pins_the_app_allow_list_and_repeats_vites_default_deny():
    code = _code((FRONTEND / "vite.config.js").read_text(encoding="utf-8"))
    assert "searchForWorkspaceRoot(" not in code and "searchForWorkspaceRoot(" not in _code(HELPER.read_text(encoding="utf-8"))
    assert re.search(r"fs:\s*\{\s*allow:\s*\[frontendRoot,\s*dependenciesRoot,\s*\.\.\.runtime\.fsAllow\]", code)
    assert all(f"'{entry}'" in code for entry in VITE_DEFAULT_DENY)


def _copy_helper(workspace: Path) -> list[Path]:
    """보조 모듈과 그것이 상대 경로로 부르는 런타임 파일을 레포와 같은 자리에 옮긴다 - 복사한 설정이 그대로 풀린다."""
    copied, todo = [], [HELPER]
    while todo:
        source = todo.pop()
        if source in copied:
            continue
        copied.append(source)
        target = workspace / source.relative_to(REPO_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if source.suffix == ".ts":
            todo += [(source.parent / spec).resolve() for spec in RELATIVE_IMPORT.findall(source.read_text(encoding="utf-8"))]
    return copied


def _link(target: Path, link: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    node = shutil.which("node")
    if not node or not (FRONTEND / "node_modules" / "vite").is_dir():
        stop("node and frontend/node_modules are required for the Vite file-access checks")
    workspace = tmp_path_factory.mktemp("vite-fs-workspace").resolve()
    frontend = workspace / "frontend"
    frontend.mkdir()
    shutil.copyfile(FRONTEND / "vite.config.js", frontend / "vite.config.js")
    copied = _copy_helper(workspace)
    assert {HELPER, RUNTIME / "apps" / "web" / "package.json"} <= set(copied), "the helper reads the web app's manifest"
    (workspace / "package.json").write_text(json.dumps({"private": True, "workspaces": ["frontend"]}), encoding="utf-8")
    (frontend / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    runtime = workspace / "runtime"
    for target, marker in ((workspace / "workspace-marker.txt", "outside-app-marker"),
                           (frontend / "public-marker.txt", "public-app-marker"),
                           (frontend / "index.html", "<!doctype html><title>dev page</title>"),
                           (frontend / "dist" / "index.html", "<!doctype html><title>built page</title>"),
                           (frontend / "private-marker.pem", "denied-file-marker"),
                           (runtime / "apps" / "web" / "web-marker.txt", "runtime-web-marker"),
                           (runtime / "packages" / "package-marker.txt", "runtime-package-marker"),
                           (runtime / "assets" / "asset-marker.txt", "runtime-asset-marker"),
                           (runtime / "runtime-root-marker.txt", "runtime-folder-marker"),
                           (runtime / "apps" / "web" / "private-marker.pem", "runtime-denied-marker")):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(marker, encoding="utf-8")
    links = [[(FRONTEND / "node_modules").resolve(), frontend / "node_modules"]]
    # 런타임 의존성은 깔린 체크아웃에서만 잇는다(`pnpm -C runtime install`) - 없으면 보조 모듈이 그 폴더를 허용 목록에 싣지 않는다.
    dependency = RUNTIME / "apps" / "web" / "node_modules" / "react" / "package.json"
    if (RUNTIME / "node_modules").is_dir() and dependency.is_file():
        links.append([(RUNTIME / "node_modules").resolve(), runtime / "node_modules"])
    linked = []
    try:
        for target, link in links:
            _link(target, link)
            linked.append(link)
        args = [str(frontend)] + ([str(dependency.resolve())] if len(links) > 1 else [])
        result = subprocess.run(
            [node, "--input-type=module", "-", *args], input=PROBE, cwd=workspace,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        yield frontend, len(links) > 1, json.loads(result.stdout)
    finally:
        # 정션 자신만 지운다. 공유 의존성 폴더는 건드리지 않는다.
        for link in linked:
            os.rmdir(link) if os.name == "nt" else link.unlink()


def test_the_resolved_config_keeps_default_denials_and_only_the_app_its_dependencies_and_the_runtime_web(probe):
    frontend, runtime_linked, results = probe
    info = results["as-is"]
    runtime = frontend.parent / "runtime"
    expected = {frontend, (FRONTEND / "node_modules").resolve(),
                runtime / "apps" / "web", runtime / "packages", runtime / "assets"}
    if runtime_linked:
        expected.add((RUNTIME / "node_modules").resolve())
    assert info["strict"] is True
    assert set(VITE_DEFAULT_DENY) <= set(info["deny"])
    assert {Path(p).resolve() for p in info["allow"]} == expected
    assert info["public"] == {"status": 200, "body": "public-app-marker"}
    assert info["dependencies"]["status"] == 200 and len(info["dependencies"]["body"]) > 1000
    assert info["runtimeWeb"] == {"status": 200, "body": "runtime-web-marker"}
    assert info["runtimePackages"] == {"status": 200, "body": "runtime-package-marker"}
    assert info["runtimeAssets"] == {"status": 200, "body": "runtime-asset-marker"}
    if runtime_linked:
        assert info["runtimeDependency"]["status"] == 200 and '"name": "react"' in info["runtimeDependency"]["body"]


@pytest.mark.parametrize("request_key, marker", [("outside", "outside-app-marker"), ("runtimeRoot", "runtime-folder-marker")])
def test_a_workspace_marker_cannot_widen_file_access(probe, request_key, marker):
    """작업공간 표지(`package.json` 의 `workspaces`)가 허용을 넓히지 않는다 - 뿌리도, 엔진 웹이 쓰지 않는 런타임 폴더(`runtime/` 자신)도 403 이다."""
    frontend, _runtime_linked, results = probe
    blocked = results["as-is"][request_key]
    assert blocked["status"] == 403 and marker not in blocked["body"]
    control = results["wide-allow"]
    assert frontend.parent in {Path(p).resolve() for p in control["allow"]}
    assert control[request_key] == {"status": 200, "body": marker}


@pytest.mark.parametrize("request_key, marker", [("denied", "denied-file-marker"), ("deniedFs", "denied-file-marker"),
                                                 ("runtimeDenied", "runtime-denied-marker")])
def test_deny_blocks_a_file_inside_an_allowed_root(probe, request_key, marker):
    _frontend, _runtime_linked, results = probe
    blocked = results["as-is"][request_key]
    assert blocked["status"] == 403 and marker not in blocked["body"]
    assert results["no-deny"][request_key] == {"status": 200, "body": marker}


@pytest.mark.parametrize("server", ["as-is", "preview"])
def test_the_page_opens_inside_no_other_page(probe, server):
    """이 PC 의 다른 포트에서 연 페이지가 앱을 제 틀에 넣어 사람의 클릭을 가로채지 못한다 - 설치본(`backend/front_door.py` 의 `NO_FRAMES`)과 같은 값이다."""
    _frontend, _runtime_linked, results = probe
    assert results[server]["page"] == {"status": 200, "csp": "frame-ancestors 'none'", "frame": "DENY"}
