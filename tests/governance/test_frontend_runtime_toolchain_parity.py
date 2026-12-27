"""프런트(`frontend/`)와 엔진 웹(`runtime/apps/web`)은 같은 빌드 도구 · 같은 React 로 굽는다(D685 M3 - 엔진 웹의 소스가 이 앱의 묶음에 들어온다).

- 판: 프런트의 잠금이 깐 Vite(Vite+ 코어 별칭) · React · React DOM · Tailwind · `@tailwindcss/vite` · `@vitejs/plugin-react` ·
  `oxc-transform-react` 는 엔진 웹이 잠근 판(`runtime/pnpm-lock.yaml` 의 `apps/web`)과 같고, `package.json` 은 그 판을 범위 없이 적는다.
- Node: `package.json` 의 `engines.node` 는 Vite+ 코어가 적은 범위 그대로다(빌드 도구 가운데 가장 좁다 - 22.12 ~ 22.17 은 plugin-react 는 받아도 코어가 안 받는다).
- 상수: 보조 모듈(`runtime/apps/web/vite/nablaNative.ts`)이 주는 `import.meta.env.*` 이름은 엔진 웹 자기 설정(`vite.config.ts`)의 이름과 같다.
- React Compiler: 프런트 설정의 React 플러그인 하나가 런타임 소스만 컴파일하고 이 앱의 소스는 그대로 둔다 - 복사한 실제 설정으로 변환해 잰다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
RUNTIME = REPO_ROOT / "runtime"
WEB = RUNTIME / "apps" / "web"
HELPER = WEB / "vite" / "nablaNative.ts"
TOOLCHAIN = ("vite", "react", "react-dom", "tailwindcss", "@tailwindcss/vite", "@vitejs/plugin-react", "oxc-transform-react")
ENV_KEY = re.compile(r'"import\.meta\.env\.(\w+)"')
RELATIVE_IMPORT = re.compile(r"""^import\b[^'"]*?\bfrom\s+["'](\.[^"']+)["']""", re.M)


def _runtime_web_versions() -> dict[str, str]:
    """엔진 웹이 잠근 판 - pnpm 의 판 글자에서 peer 꼬리(`(…)`)를 뗀다. 별칭은 `<진짜 이름>@<판>` 이다."""
    docs = yaml.safe_load_all((RUNTIME / "pnpm-lock.yaml").read_text(encoding="utf-8"))
    web = next(doc["importers"]["apps/web"] for doc in docs if doc and "apps/web" in (doc.get("importers") or {}))
    return {name: entry["version"].split("(", 1)[0]
            for group in ("dependencies", "devDependencies") for name, entry in (web.get(group) or {}).items()}


def _frontend_versions() -> dict[str, str]:
    packages = json.loads((FRONTEND / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    entries = {name: packages[f"node_modules/{name}"] for name in TOOLCHAIN}
    return {name: f"{entry['name']}@{entry['version']}" if entry.get("name") else entry["version"] for name, entry in entries.items()}


def test_the_frontend_installs_the_runtime_webs_toolchain_and_pins_it():
    runtime, frontend = _runtime_web_versions(), _frontend_versions()
    assert frontend == {name: runtime[name] for name in TOOLCHAIN}, "frontend/package-lock.json drifted from runtime/apps/web"
    manifest = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
    specs = {**manifest["dependencies"], **manifest["devDependencies"]}
    assert {name: specs[name] for name in TOOLCHAIN} == {name: f"npm:{v}" if name == "vite" else v for name, v in frontend.items()}, \
        "frontend/package.json must pin the exact versions (an npm alias for vite) so an install cannot drift"
    assert frontend["vite"].startswith("@voidzero-dev/vite-plus-core@"), "vite is the Vite+ core, as in the runtime's catalog"


def test_the_frontend_declares_the_node_range_of_the_vite_plus_core():
    packages = json.loads((FRONTEND / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    declared = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8")).get("engines", {}).get("node")
    core = packages["node_modules/vite"]["engines"]["node"]
    assert declared == core, f"frontend/package.json engines.node must be the Vite+ core's range {core!r}"
    assert packages[""].get("engines", {}).get("node") == core, "run npm install --package-lock-only so the lock records it"


def test_the_helper_defines_every_env_name_the_runtime_web_defines():
    own = set(ENV_KEY.findall((WEB / "vite.config.ts").read_text(encoding="utf-8")))
    helper = set(ENV_KEY.findall(HELPER.read_text(encoding="utf-8")))
    assert own and own == helper, f"only in vite.config.ts: {sorted(own - helper)}, only in the helper: {sorted(helper - own)}"


PROBE = r"""
import { createRequire } from 'node:module'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const [frontend] = process.argv.slice(2)
const vite = await import(pathToFileURL(createRequire(path.join(frontend, 'package.json')).resolve('vite')).href)
const { config } = await vite.loadConfigFromFile(
  { command: 'serve', mode: 'development' }, path.join(frontend, 'vite.config.js'), frontend)
const workspace = path.dirname(frontend)
const server = await vite.createServer({
  ...config, configFile: false, root: frontend, envDir: frontend, logLevel: 'silent', clearScreen: false,
  cacheDir: path.join(workspace, 'cache'), optimizeDeps: { noDiscovery: true, include: [] },
  server: { ...config.server, middlewareMode: true, watch: null, hmr: false },
})
try {
  const fsUrl = (file) => '/@fs/' + file.split(path.sep).join('/')
  // 컴파일된 모듈은 메모 캐시를 `react/compiler-runtime` 에서 들인다 - dev 서버는 그 import 를 사전 묶음(`react_compiler-runtime.js`)으로 바꿔 적는다.
  const compiled = async (url) => /compiler-runtime/.test((await server.transformRequest(url)).code)
  console.log(JSON.stringify({
    plugins: server.config.plugins.map((p) => p.name),
    web: await compiled(fsUrl(path.join(workspace, 'runtime', 'apps', 'web', 'src', 'nabla', 'Probe.tsx'))),
    packages: await compiled(fsUrl(path.join(workspace, 'runtime', 'packages', 'shared', 'src', 'Probe.tsx'))),
    app: await compiled('/src/Probe.jsx'),
  }))
} finally { await server.close() }
"""

COMPONENT = """import { useState } from 'react'
export function Probe({ items }) {
  const [n] = useState(0)
  return <ul>{items.map((x) => <li key={x}>{x + n}</li>)}</ul>
}
"""


@pytest.fixture(scope="module")
def compiled(tmp_path_factory):
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    node = shutil.which("node")
    if not node or not (FRONTEND / "node_modules" / "vite").is_dir():
        stop("node and frontend/node_modules are required for the React Compiler scope check")
    workspace = tmp_path_factory.mktemp("react-compiler-scope").resolve()
    frontend = workspace / "frontend"
    (frontend / "src").mkdir(parents=True)
    shutil.copyfile(FRONTEND / "vite.config.js", frontend / "vite.config.js")
    (frontend / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    todo, copied = [HELPER], set()
    while todo:
        source = todo.pop()
        if source in copied:
            continue
        copied.add(source)
        target = workspace / source.relative_to(REPO_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if source.suffix == ".ts":
            todo += [(source.parent / spec).resolve() for spec in RELATIVE_IMPORT.findall(source.read_text(encoding="utf-8"))]
    for probe in (workspace / "runtime" / "apps" / "web" / "src" / "nabla" / "Probe.tsx",
                  workspace / "runtime" / "packages" / "shared" / "src" / "Probe.tsx", frontend / "src" / "Probe.jsx"):
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text(COMPONENT, encoding="utf-8")
    link = frontend / "node_modules"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str((FRONTEND / "node_modules").resolve()), str(link))
    else:
        link.symlink_to((FRONTEND / "node_modules").resolve(), target_is_directory=True)
    try:
        result = subprocess.run(
            [node, "--input-type=module", "-", str(frontend)], input=PROBE, cwd=workspace,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        yield json.loads(result.stdout.strip().splitlines()[-1])
    finally:
        # 정션 자신만 지운다. 공유 의존성 폴더는 건드리지 않는다.
        os.rmdir(link) if os.name == "nt" else link.unlink()


def test_react_compiler_compiles_runtime_sources_and_leaves_the_apps_own_sources_alone(compiled):
    assert compiled["plugins"].count("vite:react-compiler") == 1, "one React plugin with the compiler, not one per app"
    assert compiled["web"] is True and compiled["packages"] is True, "runtime sources build the way the runtime's own build builds them"
    assert compiled["app"] is False, "Nabla's sources keep their transform: React Compiler would memoize code written without it"
