"""소유자 보기 프로필 읽기가 로그인 덮개를 열지 않는다 — `frontend/src/api.js` 를 node 로 불러 가짜 `fetch` 위에서 잰다.

`api.profiles()` 는 탭을 바꿀 때마다 도는 레지스트리 읽기(`liveData.refreshRegistry`)의 한 갈래이고 먼저 `audience=owner` 를 묻는다. 서버는 그것을 브라우저 세션에만
열고(`registry_api._check_profile_audience` → `require_session`) 토큰 · tailnet · 계정 세션에는 403 `needs: "session"` 을 준다. 화면은 그때 `audience=agent` 로 물러나는데,
그 403 이 `J` 를 지나면 `J` 가 로그인 덮개(`nabla:auth-required`)를 열어 탭마다 "Sign in to Nabla" 가 떴다. 끝의 대조 시험은 세션이 필요한 진짜 거절(승인 단추)이 여전히
덮개를 여는지 잰다 - 덮개를 통째로 끈 고침이 초록으로 지나가지 않게. node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "api.js"
OWNER, AGENT = "/api/registry/profiles?audience=owner", "/api/registry/profiles?audience=agent"
SESSION_403 = {"status": 403, "body": {"detail": "Approvals are enabled — allow this action in the Nabla web app using a browser session", "needs": "session"}}

RUNNER = r"""
import { pathToFileURL } from 'node:url'
const [modPath, scenariosJson] = process.argv.slice(2)
const scenarios = JSON.parse(scenariosJson)
const win = new EventTarget()
win.location = { origin: 'http://127.0.0.1:5173' }
globalThis.window = win
let events = 0
win.addEventListener('nabla:auth-required', () => { events += 1 })
let routes = {}
let asked = []
globalThis.fetch = async (url) => {
  asked.push(url)
  const r = routes[url]
  if (!r) return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 })
  return new Response(JSON.stringify(r.body), { status: r.status, headers: { 'content-type': 'application/json' } })
}
const { api } = await import(pathToFileURL(modPath).href)
const out = {}
for (const s of scenarios) {
  routes = s.routes; asked = []; events = 0
  let result
  try { result = { ok: await api[s.call](...s.args) } } catch (err) { result = { status: err.status ?? null } }
  out[s.id] = { ...result, asked, events }
}
process.stdout.write(JSON.stringify(out))
"""


def _node_or_skip() -> str:
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    node = shutil.which("node")
    if not node:
        stop("node 가 PATH 에 없다 — api.js 의 프로필 읽기 시험은 node 로 돈다")
    return node


def _run(tmp_path, scenarios: list[dict]) -> dict:
    node = _node_or_skip()
    (tmp_path / "run.mjs").write_text(RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(tmp_path / "run.mjs"), str(MODULE), json.dumps(scenarios)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(proc.stdout)


def _ok(doc):
    return {"status": 200, "body": doc}


OWNER_DOC, AGENT_DOC = {"audience": "owner", "agents": []}, {"audience": "agent", "agents": []}


def test_owner_profiles_refused_for_a_non_browser_session_fall_back_without_the_sign_in_cover(tmp_path):
    got = _run(tmp_path, [{"id": "fallback", "call": "profiles", "args": [], "routes": {OWNER: SESSION_403, AGENT: _ok(AGENT_DOC)}}])["fallback"]
    assert got == {"ok": AGENT_DOC, "asked": [OWNER, AGENT], "events": 0}


def test_owner_profiles_for_a_browser_session_read_once_and_other_owner_errors_still_throw(tmp_path):
    got = _run(tmp_path, [
        {"id": "owner", "call": "profiles", "args": [], "routes": {OWNER: _ok(OWNER_DOC), AGENT: _ok(AGENT_DOC)}},
        {"id": "server-error", "call": "profiles", "args": [], "routes": {OWNER: {"status": 500, "body": {"detail": "boom"}}, AGENT: _ok(AGENT_DOC)}},
        # 물러난 읽기의 실패는 숨기지 않는다 - 에이전트 보기까지 세션을 요구하면 그것은 진짜 거절이라 덮개가 열린다
        {"id": "fallback-refused", "call": "profiles", "args": [], "routes": {OWNER: SESSION_403, AGENT: SESSION_403}},
    ])
    assert got["owner"] == {"ok": OWNER_DOC, "asked": [OWNER], "events": 0}
    assert got["server-error"] == {"status": 500, "asked": [OWNER], "events": 0}
    assert got["fallback-refused"] == {"status": 403, "asked": [OWNER, AGENT], "events": 1}


def test_a_real_session_refusal_still_opens_the_sign_in_cover(tmp_path):
    got = _run(tmp_path, [{"id": "allow", "call": "allowAction", "args": ["ap_1"], "routes": {"/api/approvals/ap_1/allow": SESSION_403}}])["allow"]
    assert got == {"status": 403, "asked": ["/api/approvals/ap_1/allow"], "events": 1}


# 패키지 없이 읽힌다 - 전체 CI(tests.yml)는 Node 를 깐 뒤 `Run tests` 를 `Build frontend`(`npm ci`)보다 먼저 돌리므로, 위의 시험들은 frontend/node_modules 없이 `api.js`
# 를 부른다. `api.js` 가 따라 읽는 모듈 하나라도 패키지(`react` 등)를 가져오면 위 시험 전부가 본문에 닿기 전에 ERR_MODULE_NOT_FOUND 로 넘어진다(#406 Codex 교차
# 리뷰 P1 - 보내기 전의 거름 `lib/routeGate.js` 가 `useSyncExternalStore` 를 가져왔다). 로컬에는 보통 node_modules 가 있어 그 실패가 숨으므로, 모듈 해석 훅이
# 상대 경로 · `node:` 밖의 이름을 설치 여부와 상관없이 거절하게 해서 잰다. 대조로, React 를 가져오는 훅 모듈(`lib/useRouteOpen.js`)은 같은 훅에 걸린다.
NO_PACKAGES = r"""
export async function resolve(specifier, context, nextResolve) {
  if (!/^(?:\.{1,2}\/|\/|file:|node:|data:)/.test(specifier)) throw new Error(`package import ${specifier} from ${context.parentURL}`)
  return nextResolve(specifier, context)
}
"""
IMPORT_ONLY = r"""
import { register } from 'node:module'
import { pathToFileURL } from 'node:url'
const [hooks, target] = process.argv.slice(2)
register(pathToFileURL(hooks).href)
globalThis.window = Object.assign(new EventTarget(), { location: { origin: 'http://127.0.0.1:5173', protocol: 'http:', host: '127.0.0.1:5173' } })
try {
  await import(pathToFileURL(target).href)
  process.stdout.write(JSON.stringify({ ok: true }))
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, message: String(err && err.message) }))
}
"""


def _import_without_packages(tmp_path, target) -> dict:
    node = _node_or_skip()
    (tmp_path / "no-packages.mjs").write_text(NO_PACKAGES, encoding="utf-8")
    (tmp_path / "import-only.mjs").write_text(IMPORT_ONLY, encoding="utf-8")
    proc = subprocess.run([node, str(tmp_path / "import-only.mjs"), str(tmp_path / "no-packages.mjs"), str(target)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(proc.stdout)


def test_api_and_every_module_it_reads_load_without_any_installed_package(tmp_path):
    assert _import_without_packages(tmp_path, MODULE) == {"ok": True}
    hook = _import_without_packages(tmp_path, MODULE.parent / "lib" / "useRouteOpen.js")
    assert hook["ok"] is False and "package import react" in hook["message"], hook
