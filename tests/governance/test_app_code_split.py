"""첫 묶음을 지킨다 - `App.jsx` 는 Chat 과 덮개 창 밖의 화면을 정적으로 import 하지 않는다. 한 줄이라도 돌아오면 그 화면의 모듈 나무가 전부 첫 로드에 실린다.

Chat 의 네이티브 런타임(`runtime/` 의 엔진 웹)으로 가는 import 는 구문 나무로 잰다(`tests/_babel_scan.py` - 프런트의 `@babel/parser` 가 있어야 돈다).
"""
import os
import re

import pytest

from _babel_scan import RUNTIME, babel_missing, scan
from _paths import REPO_ROOT
from _optional import withheld

APP = REPO_ROOT / "frontend" / "src" / "App.jsx"
# Benchmarks 화면은 D746 에서 앱에서 걷었다(모델 지표는 Del 의 모델 비교와 참고 가격이 서버에서 읽는다)
TABS = ("Inbox", "AgentHub", "Workspace", "BuilderStudio", "Automations", "Runs", "Stats", "Repository")
# 첫 실행 환영 창 · 둘러보기(OnboardingDialog · Tour)는 D698 D12 에서 걷었다
OVERLAYS = ("CommandPalette", "SettingsPane", "UpdateDialog", "AgentTerminalViewer")
# 조직의 창(Create · Join · Invite, D674)은 팀 확장의 것이라 Workspace 가 등록부 슬롯으로 읽는다 — 확장은 eager 글롭이라 그 정적 import 가 첫 묶음에 실린다
# (옛 조직 창 OrganizationDialog 는 걷었다)
EXTENSION_OVERLAYS = {"features/team/extension.js": ("TeamDialogs",)}
REGISTRY = REPO_ROOT / "frontend" / "src" / "lib" / "extensions.js"
STATIC = re.compile(r"^import (\w+) from '[^']+\.jsx'$", re.M)
# Chat 의 네이티브 런타임(D685 M3) - 앱의 첫 묶음 밖이고 읽는 곳은 호스트 하나다
NATIVE = "@nabla-engine/web/native"
NATIVE_HOST = REPO_ROOT / "frontend" / "src" / "features" / "chat" / "runtimeHost.js"
#: 번들러가 import 를 따라가는 소스 - 프런트는 `.js` · `.jsx` 만 쓰지만 다른 확장자로 들어온 import 도 놓치지 않게
MODULE_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}


def test_app_loads_every_other_screen_on_demand():
    app = APP.read_text(encoding="utf-8")
    assert not set(STATIC.findall(app)) & set(TABS)
    for name in TABS:
        assert re.search(rf"^const {name} = screen\(\(\) => import\('\./[^']*/{name}\.jsx'\)\)$", app, re.M), name


def test_the_entry_reads_the_app_on_demand_with_a_failure_screen():
    """진입점은 앱을 정적으로 import 하지 않는다 - 첫 페인트 전에는 떠남 보호 · 제목 줄 · 테마만 건다. 읽지 못하면 빈 창이 아니라 다시 읽기를 낸다."""
    main_jsx = (APP.parent / "main.jsx").read_text(encoding="utf-8")
    assert not re.search(r"^import [^\n]*'\./App\.jsx'", main_jsx, re.M)
    assert "import('./App.jsx')" in main_jsx and 'data-testid="app-failed"' in main_jsx
    assert main_jsx.index("installUnloadGuard()") < main_jsx.index("createRoot(document")


def test_chat_and_the_overlays_stay_in_the_first_bundle():
    """덮개 창은 여는 순간부터 키를 받아야 한다 - 늦게 읽으면 포커스가 Chat 입력칸에 남아 글자와 Enter 가 실행을 시작하고 Esc 가 도는 실행을 멈춘다."""
    assert {"Chat", *OVERLAYS} <= set(STATIC.findall(APP.read_text(encoding="utf-8")))
    assert "import.meta.glob('../features/*/extension.{js,jsx}', { eager: true })" in REGISTRY.read_text(encoding="utf-8")
    for extension, names in EXTENSION_OVERLAYS.items():
        if withheld(f"frontend/src/{extension}"):          # 팀 확장은 Pro 라 공개판에 없다 - 그 슬롯이 비고 덮개 창도 없다(D663)
            continue
        assert set(names) <= set(STATIC.findall((APP.parent / extension).read_text(encoding="utf-8"))), extension


def test_first_bundle_excludes_heavy_canvas_and_markdown_styles():
    """첫 번들에 캔버스 레이아웃 엔진(`graph.js`)과 미사용 전역 스타일(`@xyflow/react` · `katex` · 한글 모노),
    그리고 eager 확장의 무거운 화면(SharedLobby · TeamMemory · MembersSettings)이 다시 딸려 들어오지 않게 지킨다."""
    node_family = (APP.parent / "lib" / "nodeFamily.js").read_text(encoding="utf-8")
    assert "from './graph.js'" not in node_family
    index_css = re.sub(r"/\*.*?\*/", "", (APP.parent / "index.css").read_text(encoding="utf-8"), flags=re.S)
    for heavy in ("@xyflow/react/dist/style.css", "katex/dist/katex.min.css", "@fontsource/nanum-gothic-coding"):
        assert heavy not in index_css, f"{heavy} should load lazily, not in global index.css"
    # React Flow 스타일이 지연 청크로 뒤에 붙어도 컨트롤 · Space 팬 커서 덮어쓰기 우선순위가 유지돼야 한다
    assert ".react-flow .react-flow__controls-button" in index_css
    assert ".canvas-panning .react-flow .react-flow__node" in index_css
    # 한글 코드 글꼴은 AppContent 가 아니라 진입점(main.jsx)에서 동적 import 로 유휴 로드한다
    main_jsx = (APP.parent / "main.jsx").read_text(encoding="utf-8")
    for font_css in ("@fontsource/nanum-gothic-coding/korean-400.css", "@fontsource/nanum-gothic-coding/korean-700.css"):
        assert re.search(rf"import\(\s*['\"]{re.escape(font_css)}['\"]\s*\)", main_jsx), font_css
        assert not re.search(rf"^\s*import\s+['\"]{re.escape(font_css)}['\"]", main_jsx, re.M), font_css
    # eager people 확장이 SharedLobby · TeamMemory · MembersSettings 를 정적으로 가져오면 Markdown/KaTeX 가 첫 번들에 다시 실린다
    if not withheld("frontend/src/features/people/extension.js"):
        people_ext = (APP.parent / "features" / "people" / "extension.js").read_text(encoding="utf-8")
        static_people = set(STATIC.findall(people_ext))
        for lazy_name in ("SharedLobby", "TeamMemory", "MembersSettings"):
            assert lazy_name not in static_people, f"{lazy_name} must stay lazy in eager people extension"
            assert re.search(rf"const {lazy_name} = lazyComponent\(\(\) => import\('\./{lazy_name}\.jsx'\)", people_ext), lazy_name


def _babel():
    missing = babel_missing()
    if missing:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop(missing)


def _runtime_reads(workdir, files):
    return scan(workdir, "imports", files, runtimeRoot=RUNTIME.as_posix(), nativeSpecifier=NATIVE)


def test_the_native_runtime_loads_on_demand_from_its_host_only(tmp_path):
    """Chat 의 런타임 묶음(엔진 웹 전체)은 첫 로드에 싣지 않는다 - 정적 import · 다시 내보내기 · require 가 하나라도 `runtime/` 이나
    `@nabla-engine/*` 를 가리키면 그 나무가 전부 첫 묶음에 들고, 호스트 밖에서 따로 읽으면 런타임이 문서마다 하나라는 약속(같은 세션 ·
    WebSocket 하나)이 호스트의 손을 벗어난다."""
    _babel()
    files = {path.as_posix(): path.read_text(encoding="utf-8") for path in sorted(APP.parent.rglob("*"))
             if path.suffix in MODULE_SUFFIXES and path.is_file()}
    assert len(files) > 100                                      # 빈 입력으로 초록이 되지 않게
    found = _runtime_reads(tmp_path, files)
    assert found["static"] == [] and found["violations"] == []
    assert sorted({read["file"] for read in found["dynamic"]}) == [NATIVE_HOST.as_posix()]


def test_the_runtime_import_reading_catches_every_static_form(tmp_path):
    """여러 줄 import · 다시 내보내기 · 이름 붙인 다시 내보내기 · 상대 경로로 `runtime/` 에 닿는 것 · require 는 어느 확장자에서든 잡고(TS 의 type import ·
    `import x = require()` 까지), 동적 import 만 둔다"""
    _babel()
    src = APP.parent.as_posix()
    files = {
        f"{src}/a.js": "import {\n  startNativeRuntime,\n  RuntimeView,\n} from '@nabla-engine/web/native'\n",
        f"{src}/b.js": "export * from '@nabla-engine/web/native'\n",
        f"{src}/c.js": "export { RuntimeView as View } from '@nabla-engine/web/native'\n",
        f"{src}/d/e.js": "export { setNablaLook } from '../../../runtime/apps/web/src/nabla/nablaLook.ts'\n",
        f"{src}/f.js": "const native = require('@nabla-engine/web/native')\n",
        f"{src}/h.ts": "import type { NativeRuntimeHandle } from '@nabla-engine/web/native'\nexport let runtime: NativeRuntimeHandle | null = null\n",
        f"{src}/i.tsx": "export { RuntimeView } from '../../runtime/apps/web/src/nabla/native'\nexport const Box = () => <div />\n",
        f"{src}/j.mjs": "export * from '@nabla-engine/web/native'\n",
        f"{src}/k.cjs": "module.exports = require('@nabla-engine/web/native')\n",
        f"{src}/l.ts": "import native = require('@nabla-engine/web/native')\nexport = native\n",
        f"{src}/g.js": "export const load = () => import('@nabla-engine/web/native')\n",
        f"{src}/m.ts": "export const load = (): Promise<unknown> => import('@nabla-engine/web/native')\n",
    }
    dynamic = {f"{src}/g.js", f"{src}/m.ts"}
    found = _runtime_reads(tmp_path, files)
    assert sorted(read["file"] for read in found["static"]) == sorted(set(files) - dynamic)
    assert sorted(read["file"] for read in found["dynamic"]) == sorted(dynamic) and found["violations"] == []
