"""데스크톱 셸의 웹 탭 경계(D188 · D189) — 소스를 잰다.

판정(주소 · 이동 · 새 창 · 권한 · 키 · 사각형 · 탭 파일 · 프로필 자리 · DACL)은 node 시험(`desktop/test/browser-policy.test.mjs`)이
잰다. 여기서는 electron 없이 시험할 수 없는 접착을 잠근다(PRD §7 BT1) — 셸이 웹 내용을 읽거나 넣는 API 를 부르지 않는다는 것(§6.3),
웹 내용의 렌더러 칸과 preload 없음, 웹 세션의 처리기 넷, 앱 전체의 `<webview>` 막기, `browser:*` 채널의 문, 판이 바뀐 첫 실행의 캐시
비우기가 앱 세션만 비운다는 것, 프로필이 데이터 뿌리 밖이고 백엔드로 가지 않는다는 것, 웹 칸의 로그에 주소 · 제목이 실리지 않는다는 것.
페이지 쪽에서 본 브리지 · Node 부재와 앱 API 의 거절은 시험판 스모크(`desktop/scripts/browser-smoke.mjs`, BT3)가 잰다.

BT3(D192)의 접착 — 마이크 · 카메라는 요청 처리기만 사람에게 묻고(확인 처리기는 늘 거짓) 60초면 거절한다, 페이지의 alert · confirm ·
prompt 는 셸이 Electron 의 기본 처리(앱 이름의 네이티브 창)를 걷고 받는다(칸은 화면의 띠, 자식 창은 출처를 제목으로 단 네이티브 창),
내려받기는 이름만 화면에 가고 끝난 것을 폴더에서 보일 뿐 열지 않는다, Clear browsing data 는 웹 세션의 `clearData()` 하나다, 되살리기
설정은 프로필의 파일이고 끄면 탭 파일을 지운다.

구획(D196)의 접착 — 화면이 Chat 영역을 구획으로 나눠 구획마다 고른 웹 칸을 보인다. 그래서 셸에는 고른 칸이 없다(`selected` · `select` ·
`browser:bounds` 가 사라졌다). 화면이 `browser:views` 로 보이는 칸들의 자리를 통째로 보내면(`placements`) 여러 칸이 한꺼번에 보이고,
키가 든 칸은 뷰 webContents 의 focus · blur 사건으로 안다(`focused`). 페이지가 연 새 칸 · Ctrl+T 칸은 연 칸(`opener`)을 알리고 상태를 민
뒤에 보이라고 알린다. 판정(`parseViews`)은 node 시험이, 여기서는 그 접착을 소스로 잠근다. 보이는 칸이 여럿이라 "보인다" 는 "쓰고 있다" 가
아니다 — 페이지의 대화상자가 키를 옮기는 것과 내려받기는 보이고 포커스된 칸(`isActive`)의 것이다(PR #108 리뷰의 P1 · P2).

웹 내용의 UA(D214)는 Chrome 의 것이다 — 가운데 토큰을 걷는 판정(`policy.webUserAgent`)은 node 시험이 재고, 앱 전체의 기본 UA 를 그것으로 바꾸는 곳은
`main.js` 하나(ready 전)다. 세션 단위 UA 는 Chromium 이 만드는 팝업 · 새 칸에 닿지 않기 때문이다. 앱 창은 백엔드가 UA 를 세션 이름표로 쓰므로 `boot()` 에서
원래 UA 를 돌려받는다. 로그인 팝업은 같은 세션의 창이고 웹 칸과 같은 격리를 받으며, 제목은 페이지가 단 글이 아니라 출처의 호스트다.
"""
from __future__ import annotations

import re

from _babel_scan import js_function as _function
from _paths import REPO_ROOT

SRC = REPO_ROOT / "desktop" / "src"
MAC = REPO_ROOT / "desktop" / "mac"          # 맥 앱에만 싣는 셸 파일(D832) - 같은 경계 안이다
BROWSER = SRC / "browser"
TABS = (BROWSER / "tabs.js").read_text(encoding="utf-8")
MAIN = (SRC / "main.js").read_text(encoding="utf-8")

# §6.3 — 웹 세션 · 웹 내용에 부르지 않는 것. 셸 전체에서 0 이다(앱 창에도 쓸 곳이 없다 — 주석에도 적지 않는다).
# (UA 를 바꾸는 이름 둘은 D214 으로 풀렸다 — `main.js` 한 곳에만 있고 아래 UA 시험이 잰다)
BANNED = ("executeJavaScript", "insertCSS", "capturePage", "debugger", "webRequest", "setProxy", "setCertificateVerifyProc",
          "sendInputEvent", "insertText", "loadExtension", "savePage", "printToPDF")
# 이름이 여럿인 것은 꼴로 — 프로토콜 처리 · 가로채기 · 등록, 쿠키의 읽기 · 쓰기 · 구독
BANNED_RE = (r"\bprotocol\.\w+\(", r"\bcookies\.(?:get|set|remove|on|once|addListener)\b")


def _sources() -> dict[str, str]:
    files = {p.relative_to(SRC).as_posix(): p for p in sorted(SRC.rglob("*.js"))} | {f"mac/{p.relative_to(MAC).as_posix()}": p for p in sorted(MAC.rglob("*.js"))}
    assert "main.js" in files and "mac/menu.js" in files
    return {name: p.read_text(encoding="utf-8") for name, p in files.items()}


def _browser_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(BROWSER.glob("*.js"))}


def test_the_shell_never_reads_or_injects_into_web_content():
    """D189 4 — 예외는 사람이 고른 지우기(`clearData`, BT3)와 값을 읽지 않는 디스크 쓰기(`cookies.flushStore`) 둘이다."""
    hits = [(name, word) for name, text in _sources().items() for word in BANNED if word in text]
    hits += [(name, rx) for name, text in _sources().items() for rx in BANNED_RE if re.search(rx, text)]
    assert not hits, hits
    used = set(re.findall(r"\bcookies\.(\w+)", "\n".join(_sources().values())))
    assert used == {"flushStore"}, used
    assert "BrowserView" not in "\n".join(_sources().values()), "WebContentsView 다 — BrowserView 는 대체됐다"
    assert "webviewTag: true" not in "\n".join(_sources().values())


def test_web_content_renderers_are_sandboxed_isolated_and_have_no_preload():
    """D189 2 — 칸 · 새 칸 · 자식 창이 같은 칸을 명시로 쓴다(상속에 기대지 않는다). preload 는 없다."""
    prefs = _function(TABS, "webPreferences")
    for line in ("session: browserSession,", "sandbox: true,", "contextIsolation: true,", "nodeIntegration: false,",
                 "nodeIntegrationInSubFrames: false,", "webSecurity: true,", "allowRunningInsecureContent: false,",
                 "experimentalFeatures: false,", "webviewTag: false,", "safeDialogs: true,"):
        assert line in prefs, line
    for name, text in _browser_sources().items():
        assert not re.search(r"\bpreload\s*:", text), f"{name} 에 preload 가 있다"
        assert "registerPreloadScript" not in text and "setPreloads" not in text, name
    # 뷰는 그 칸으로 만들거나, Chromium 이 이미 만든 새 창의 webContents(아래 덮어쓴 칸을 받은 것)를 받는다
    views = re.findall(r"new WebContentsView\(\{ (\w+):", TABS)
    assert views and set(views) == {"webPreferences", "webContents"}, views
    opened = _function(TABS, "openWindow")
    assert "overrideBrowserWindowOptions: { webPreferences: webPreferences() }," in opened       # 새 칸
    assert "webPreferences: webPreferences()" in _function(TABS, "popupOptions")                 # 자식 창
    assert "outlivesOpener: true," in opened, "새 칸은 연 칸의 렌더러가 바뀌어도 닫히지 않는다"


def test_the_web_session_has_its_four_permission_handlers():
    """D189 7 — 처리기가 없으면 Electron 은 요청을 허락한다. 판정은 policy.permissionVerdict 하나(허락은 보이고 포커스된 칸의 클립보드
    쓰기뿐 — node 시험). 앱 창의 허락 목록(D156)과 섞지 않는다."""
    install = _function(TABS, "installHandlers")
    for call in ("ses.setPermissionRequestHandler(", "ses.setPermissionCheckHandler(", "ses.setDevicePermissionHandler(() => false)",
                 "ses.setDisplayMediaRequestHandler((_request, callback) => callback({}))"):
        assert call in install, call
    # 요청 처리기는 묻기까지 판정하고(BT3), 확인 처리기는 동기 판정 그대로다 — media 는 확인에서 늘 거짓(남는 허락이 없다, Q5 (a))
    assert install.count("policy.permissionRequestAction(permission") == 1
    assert install.count("policy.permissionVerdict(permission") == 1
    session = _function(TABS, "ensureSession")
    assert "session.fromPath(profileDir)" in session and "installHandlers(ses)" in session
    assert session.index("installHandlers(ses)") < session.index("browserSession = ses"), "처리기를 건 뒤에야 세션을 쓴다"
    for name, text in _browser_sources().items():
        assert not re.search(r"session\.defaultSession", text), name
        assert "fromPartition" not in text, f"{name}: 프로필은 fromPath 하나다(persist: 파티션은 Roaming 이다)"
    assert TABS.count("session.fromPath(") == 1


def test_every_web_tab_verdict_knows_the_chat_engine_origin():
    """D659 — 채팅 엔진의 출처도 앱 출처처럼 어느 프레임에서도 열지 않는다(웹 칸은 다른 세션이라 짝짓기 화면만 보이고, 엔진의 한 번 쓰는 주소가
    탭 파일에 남는다). 판정이 받는 출처는 `nabla()` 하나가 지어 앱 출처만 넘기는 판정이 남지 않게 하고, 셸은 감독의 `engine.json` 을 읽은 값을 넘긴다.
    값의 판정은 node 시험(`browser-policy.test.mjs` · `browser-tabs.test.mjs`)."""
    assert "const nabla = () => ({ appOrigin: getAppOrigin(), engineOrigin: getEngineOrigin() })" in TABS
    code = "\n".join(line for line in TABS.splitlines() if not line.lstrip().startswith("//"))
    assert code.count("getAppOrigin()") == 1, "앱 출처만 넘기는 판정이 남았다 — 판정은 nabla() 로 두 출처를 받는다"
    assert code.count("nabla()") >= 7
    wiring = MAIN.split("browser = createBrowserTabs({", 1)[1].split("})", 1)[0]
    assert "getEngineOrigin: () => engine.origin()," in wiring
    assert "const engine = createEngineState({ root })" in MAIN


def test_navigation_guards_cover_main_frames_subframes_and_redirects():
    """D189 1 · 5 — 앱 출처는 어느 프레임에서도 열지 않는다. 판정은 policy 의 topLevelVerdict · subframeVerdict(node 시험)."""
    wire = _function(TABS, "wire")
    for hook in ("wc.setWindowOpenHandler(", "wc.on('will-navigate'", "wc.on('will-frame-navigate'", "wc.on('will-redirect'"):
        assert hook in wire, hook
    assert wire.count("event.preventDefault()") >= 4
    assert "policy.topLevelVerdict(" in wire and "policy.subframeVerdict(" in wire
    load = _function(TABS, "load")
    assert load.index("policy.topLevelVerdict(url") < load.index("loadURL("), "셸이 싣는 주소도 판정을 지난다"


def test_no_document_can_attach_a_webview():
    """D189 2 — 앱 전체의 `web-contents-created` 가드."""
    guard = MAIN.split("app.on('web-contents-created', (_event, contents) => {", 1)
    assert len(guard) == 2, "web-contents-created 가드가 없다"
    assert guard[1].lstrip().startswith("contents.on('will-attach-webview', (event) => event.preventDefault())")


def test_every_browser_channel_passes_the_app_sender_check():
    """D189 3 — 웹 내용에는 IPC 수단이 없고, `browser:*` 는 앱 창의 최상위 앱 문서에서 온 것만 받는다(D148 의 isAppSender)."""
    guarded = re.search(r"const guarded = \(fn\) => \(event, payload\) => \{\n(.*?)\n  \}\n", TABS, re.S)
    assert guarded and guarded.group(1).lstrip().startswith("if (!isAppSender(event)) throw new Error('not allowed')"), \
        "문은 다른 일보다 먼저다"
    handles = re.findall(r"ipcMain\.handle\(CHANNELS\.(\w+), (\w+)\(", TABS)
    assert handles and {wrapper for _, wrapper in handles} == {"guarded"}, handles
    assert TABS.count("ipcMain.handle(") == len(handles)
    wiring = MAIN.split("browser = createBrowserTabs({", 1)[1].split("})", 1)[0]
    assert "isAppSender," in wiring and "send: sendToWindow," in wiring


def test_the_new_version_cache_clear_touches_only_the_app_session():
    """D148 의 캐시 비우기는 앱 문서의 defaultSession 에만 남는다 — 웹 프로필(로그인 · 캐시)을 판마다 비우지 않는다."""
    body = _function(MAIN, "clearCacheOnNewVersion")
    assert "await session.defaultSession.clearCache()" in body
    assert body.count("session.") == 1 and "browser" not in body
    calls = [(name, target) for name, text in _sources().items() for target in re.findall(r"([\w.]+)\.clearCache\(", text)]
    assert calls == [("main.js", "session.defaultSession")], calls


def test_the_profile_lives_beside_the_data_root_and_never_reaches_the_backend():
    """D188 4 · D189 10 — `%LOCALAPPDATA%\\<데이터 폴더>\\browser`(데이터 뿌리 `…\\data` 의 형제). 백엔드 env · 백엔드 감독은 그 경로를
    모른다. 경로의 값은 node 시험이 잰다."""
    layout = (SRC / "layout.js").read_text(encoding="utf-8")
    assert "return path.join(localBase(platform), id.dataFolder, 'data')" in _function(layout, "dataRoot")
    assert "return path.join(localBase(platform), id.dataFolder, 'browser')" in _function(layout, "browserProfile")
    for name in ("env.js", "backend.js", "port.js", "updater.js"):
        text = (SRC / name).read_text(encoding="utf-8")
        assert "browserProfile" not in text and "profileDir" not in text, name
    assert MAIN.count("browserProfile(") == 1 and "profileDir: browserProfile(id)," in MAIN
    assert "ensurePrivateProfile(profileDir)" in _function(TABS, "ensureProfile")
    assert _function(TABS, "ensureSession").index("await ensureProfile()") < _function(TABS, "ensureSession").index("session.fromPath(")
    # 셸의 칸을 아는 백엔드는 없다. 브라우저로 연 웹의 칸은 자기 프로필을 쓰는 다른 엔진이다(`backend/web_engine`, D554)
    assert not (REPO_ROOT / "backend" / "browser").exists(), "backend/browser/ 는 일부러 없다(D188 7)"
    engine = (REPO_ROOT / "backend" / "web_engine" / "engine.py").read_text(encoding="utf-8")
    assert 'base / "Nabla" / "web-engine" /' in engine and "browserProfile" not in engine


def test_web_tab_logs_carry_ids_events_and_codes_only():
    """D189 4 — 셸 로그(데이터 뿌리 아래, 사람이 공유하기도 한다)에는 웹 칸에 대해 탭 id · 사건 이름 · 오류 코드만 적는다."""
    for name, text in _browser_sources().items():
        assert not re.search(r"\blog\.(?:info|warn|error|debug)\(", text), f"{name}: 웹 칸의 로그는 note() 하나로 적는다"
    assert TABS.count("log[level](") == 1 and "log[level](" in _function(TABS, "note")
    assert "for (const key of LOG_FIELDS)" in _function(TABS, "note")
    fields = re.search(r"const LOG_FIELDS = Object\.freeze\(\[([^\]]*)\]\)", TABS)
    assert fields and sorted(re.findall(r"'(\w+)'", fields.group(1))) == ["code", "count", "kind", "reason", "tab"]
    calls = re.findall(r"\bnote\('(?:info|warn|error)', ([^\n]*)", TABS)
    assert calls, "note 호출이 없다"
    for call in calls:
        assert call.startswith("'"), f"사건 이름은 고정 글이다 — 주소 · 제목을 끼워 넣지 못하게: {call}"
        assert not re.search(r"\b(?:url|title|text|href|name)\s*:", call), call


def test_certificate_errors_and_http_auth_keep_electron_defaults():
    """D189 5 — 처리기를 두지 않아 인증서 오류는 믿지 않고 HTTP 인증은 취소된다(넘어가는 단추가 없다). 블루투스 장치 고르기도 듣는
    쪽이 없으면 Electron 이 모두 취소한다. `login` 은 electron-updater 의 것 하나뿐이다."""
    src = _sources()
    assert not any("certificate-error" in text for text in src.values())
    assert not any("select-bluetooth-device" in text for text in src.values())
    logins = [(name, line.strip()) for name, text in src.items() for line in text.splitlines() if ".on('login'" in line]
    assert logins == [("updater.js", "autoUpdater.on('login', (_authInfo, callback) => {")], logins


def test_downloads_ask_where_to_save_and_only_people_open_outside():
    """D189 6 · 8 — 저장 자리를 코드로 정하지 않아 저장 창이 뜬다. 받은 파일을 열지 않는다. 바깥으로 보내는 길은 사람이 누른
    Open in browser 하나이고 http(s) 만이다."""
    for name, text in _browser_sources().items():
        for word in ("setSavePath", "setDownloadPath", "openPath"):
            assert word not in text, (name, word)
    assert TABS.count("shell.openExternal(") == 1
    outside = _function(TABS, "openOutside")
    assert outside.index("if (!/^https?:\\/\\//i.test(url || '')) return { error: 'scheme' }") < outside.index("shell.openExternal(")


def test_the_system_browser_opens_only_from_the_web_tab_menu_and_the_sign_in_bridges():
    """D193 · D506 · D640 — 앱 문서(Nabla 화면)의 링크 · 새 창 · 리다이렉트는 시스템 브라우저가 아니라 웹 칸으로 연다. 셸 전체에서 시스템 브라우저를 여는 길은 이것이 전부다:
    웹 칸 도구 줄 메뉴의 Open in system browser(`browser:openOutside` — 앱 문서의 IPC 문을 지난다)와, 앱의 Google 단추가 부르는 `signin:openBrowser`(`signin.js` —
    보낸 쪽 확인 뒤, 허용 목록 `signInTarget` 이 다시 지은 Supabase authorize 주소만 연다 - 호스트는 백엔드가 검증해 셸의 토큰에 알려 준 인증 출처 하나다(D507). 판정은
    `desktop/test/signin.test.mjs`), 그리고 앱 안 로그인 카드가 부르는 `agent-login:openPage`(`agent-signin.js` — 보낸 쪽 확인 뒤, 벤더 승인 페이지 허용 목록
    `signInPage` 를 글자 그대로 지난 주소만 연다. 웹 칸으로 열면 승인 주소가 탭 파일에 남고 칸 보이기가 Settings 를 닫는다. 판정은 `desktop/test/agent-signin.test.mjs`),
    그리고 Connect Apps 의 앱 로그인이 부르는 `app-signin:openPage`(`app-signin.js`, D861 — 보낸 쪽 확인 뒤, 되돌림 주소가 이 앱의 콜백인 PKCE 로그인 주소만 받은 글자 그대로 연다.
    웹 칸은 로그인이 끝나고 돌아오는 그 콜백을 거절한다. 판정은 `desktop/test/app-signin.test.mjs`),
    그리고 Settings › Plan 의 Nabla 계정 로그인 `plan:openSignIn`(`plan-signin.js`, D664 — 보낸 쪽 확인 뒤, `planSignInTarget` 이 다시 지은 계정 프로젝트의 authorize 주소만 연다 -
    호스트는 백엔드가 셸의 토큰에 알려 준 계정 인증 출처(`/api/plan/account`) 하나다. 판정은 `desktop/test/plan-signin.test.mjs`),
    그리고 화면의 `Upgrade your plan` 이 부르는 `plan:openUpgrade`(`upgrade-link.js`, PR #729 — 보낸 쪽 확인 뒤, 인자가 하나라도 오면 거절하고
    고정 주소 `UPGRADE_URL` 하나만 연다. 화면은 주소를 넘기지 않는다. 판정은 `desktop/test/upgrade-link.test.mjs`).
    맥 앱에는 하나가 더 있다(D832) - 스스로 설치하지 못하는 동안 새 판의 `Download` 가 고정 주소 `RELEASE_PAGE` 하나를 연다(`desktop/mac/updates.js` - 업데이터의 채널이
    보낸 쪽을 확인하고, 화면도 피드도 주소를 넘기지 못한다. 판정은 `desktop/test/mac.test.mjs` · `update-flow.test.mjs`).
    창의 이동 처리기는 둘째부터의 길에 닿지 않는다."""
    calls = [(name, line.strip()) for name, text in _sources().items() for line in text.splitlines() if "openExternal(" in line]
    assert calls == [
        ("agent-signin.js", "await openExternal(target)"),
        ("app-signin.js", "await openExternal(target)"),
        ("billing-link.js", "await openExternal(target)"),
        ("browser/tabs.js", "shell.openExternal(url).catch(() => {})"),
        ("main.js", "...(MAC ? { openPage: releasePage(id, (url) => shell.openExternal(url)) } : {}),"),
        ("main.js", "openExternal: (url) => shell.openExternal(url), log })"),
        ("main.js", "openExternal: (url) => shell.openExternal(url), log })"),
        ("main.js", "createUpgradeLinkBridge({ ipcMain, isAppSender, openExternal: (url) => shell.openExternal(url), log })"),
        ("main.js", "createBillingLinkBridge({ ipcMain, isAppSender, openExternal: (url) => shell.openExternal(url), log })"),
        ("main.js", "createAgentSignInBridge({ ipcMain, isAppSender, openExternal: (url) => shell.openExternal(url), log })"),
        ("main.js", "createAppSignInBridge({ ipcMain, isAppSender, getAppOrigin: () => appOrigin, openExternal: (url) => shell.openExternal(url), log })"),
        ("plan-signin.js", "await openExternal(target)"),
        ("signin.js", "await openExternal(target)"),
        ("upgrade-link.js", "await openExternal(UPGRADE_URL)"),
        ("mac/updates.js", "return identity.updates === 'install' ? null : () => openExternal(RELEASE_PAGE)"),
    ], calls
    release = _sources()["mac/updates.js"]
    assert release.count("const RELEASE_PAGE = ") == 1 and "const RELEASE_PAGE = 'https://github.com/Nablanous/nabla-releases/releases/latest'" in release, \
        "맥 앱이 내려받으라고 여는 주소는 고정값 하나다"
    assert "openPage()" in (SRC / "updater.js").read_text(encoding="utf-8"), "업데이터는 주소를 넘기지 않는다"
    upgrade = (SRC / "upgrade-link.js").read_text(encoding="utf-8")
    upgrade_bridge = upgrade.split("function createUpgradeLinkBridge(", 1)[1]
    assert upgrade.count("const UPGRADE_URL = ") == 1 and "const UPGRADE_URL = 'https://nablanous.com/?upgrade=1'" in upgrade, \
        "셸이 여는 주소는 고정값 하나다 - 화면이 호스트 · 질의를 고를 수 없다"
    assert "if (!isAppSender(event)) throw new Error('not allowed')" in upgrade_bridge
    assert "ipcMain.handle(CHANNELS.open, guard(async (args) => {" in upgrade_bridge
    assert upgrade_bridge.index("if (args.length > 0) return { ok: false, error: 'payload' }") < upgrade_bridge.index("await openExternal(UPGRADE_URL)"), \
        "인자가 오면 열기 전에 거절한다"
    assert "require(" not in upgrade and "UPGRADE_URL" not in upgrade.split("log.warn(", 1)[1].split("\n", 1)[0], \
        "순수 모듈이고 로그에 주소를 싣지 않는다"
    assert MAIN.count("createUpgradeLinkBridge(") == 1 and "require('./upgrade-link')" in MAIN
    billing = (SRC / "billing-link.js").read_text(encoding="utf-8")
    billing_bridge = billing.split("function createBillingLinkBridge(", 1)[1]
    assert "claude: 'https://claude.ai/settings/billing'" in billing
    assert "if (!isAppSender(event)) throw new Error('not allowed')" in billing_bridge
    assert billing_bridge.index("const target = billingUrl(payload.vendor)") < billing_bridge.index("if (!target) return { ok: false, error: 'vendor' }") \
        < billing_bridge.index("await openExternal(target)")
    assert "require(" not in billing and "target" not in billing.split("log.warn(", 1)[1].split("\n", 1)[0]
    assert MAIN.count("createBillingLinkBridge(") == 1 and "require('./billing-link')" in MAIN
    plan = (SRC / "plan-signin.js").read_text(encoding="utf-8")
    plan_bridge = plan.split("function createPlanSignInBridge(", 1)[1]
    assert "if (!isAppSender(event)) throw new Error('not allowed')" in plan_bridge
    assert plan_bridge.index("const authOrigin = await Promise.resolve().then(() => getAuthOrigin()).catch(() => null)") \
        < plan_bridge.index("const target = planSignInTarget(payload.url, { appOrigin: getAppOrigin(), authOrigin })") \
        < plan_bridge.index("if (!target) return { ok: false, error: 'address' }") < plan_bridge.index("await openExternal(target)"), "허용 목록이 다시 지은 주소만 연다"
    assert "createPlanSignInBridge({ ipcMain, isAppSender, getAppOrigin: () => appOrigin, getAuthOrigin: () => (backend ? backend.planAuthOrigin() : null)," in MAIN, \
        "계정 인증 출처는 앱 문서가 아니라 백엔드가 준다(D664)"
    assert "require(" not in plan and MAIN.count("createPlanSignInBridge(") == 1 and "require('./plan-signin')" in MAIN
    agent = (SRC / "agent-signin.js").read_text(encoding="utf-8")
    agent_bridge = agent.split("function createAgentSignInBridge(", 1)[1]
    assert "if (!isAppSender(event)) throw new Error('not allowed')" in agent_bridge
    assert "ipcMain.handle(CHANNELS.open, guard(async (payload) => {" in agent_bridge
    assert agent_bridge.index("const target = signInPage(payload.url)") < agent_bridge.index("if (!target) return { ok: false, error: 'address' }") \
        < agent_bridge.index("await openExternal(target)"), "허용 목록을 지난 주소만 연다"
    assert "require(" not in agent and "log.warn(" in agent and "target)" not in agent.split("log.warn(", 1)[1].split("\n", 1)[0], \
        "순수 모듈이고 로그에 주소를 싣지 않는다"
    assert MAIN.count("createAgentSignInBridge(") == 1 and "require('./agent-signin')" in MAIN
    signin = (SRC / "signin.js").read_text(encoding="utf-8")
    bridge = signin.split("function createSignInBridge(", 1)[1]
    assert "if (!isAppSender(event)) throw new Error('not allowed')" in bridge
    assert "ipcMain.handle(CHANNELS.open, guard(async (payload) => {" in bridge
    assert bridge.index("const authOrigin = await Promise.resolve().then(() => getAuthOrigin()).catch(() => null)") \
        < bridge.index("const target = signInTarget(payload.url, { appOrigin: getAppOrigin(), authOrigin })") \
        < bridge.index("if (!target) return { ok: false, error: 'address' }") < bridge.index("await openExternal(target)"), "허용 목록이 다시 지은 주소만 연다"
    assert "createSignInBridge({ ipcMain, isAppSender, getAppOrigin: () => appOrigin, getAuthOrigin: () => (backend ? backend.authOrigin() : null)," in MAIN, \
        "인증 출처는 앱 문서가 아니라 백엔드가 준다(D507)"
    assert "require(" not in signin, "순수 모듈이다(electron 도 다른 모듈도 부르지 않는다) - node 시험이 그대로 부른다"
    assert MAIN.count("createSignInBridge(") == 1
    assert "sendOut" not in MAIN, "앱 창이 기본 브라우저로 보내던 길(D148)은 웹 칸으로 바뀌었다"
    # 앱 문서를 여는 창은 둘(앱 창 · 작은 창 D841)이고 같은 문(`guardAppWindow`)을 지난다 — 링크는 둘 다 앱 창의 웹 칸으로
    window = _function(MAIN, "guardAppWindow")
    assert window.count("openLink(url)") == 1, "새 창은 웹 칸으로"
    # 이동은 이동 문(`navigation.js`)이 웹 칸으로 — will-navigate · 주 프레임 리다이렉트
    assert window.count("guardAppNavigation(win.webContents, { isAppDocument, openInTab: openLink })") == 1
    assert MAIN.count("new BrowserWindow(") == MAIN.count("  guardAppWindow(win, ") == 2
    assert "guardAppWindow(win, openInTab)" in _function(MAIN, "createWindow")
    assert _function(MAIN, "openQuickWindow").count("openInTab(url)") == 1
    guard = _function((SRC / "navigation.js").read_text(encoding="utf-8"), "guardAppNavigation")
    assert guard.count("openInTab(event.url)") == 2, "will-navigate · 주 프레임 리다이렉트 둘 다 웹 칸으로"
    assert "browser.openFromApp(url)" in _function(MAIN, "openInTab")
    opened = _function(TABS, "openFromApp")
    assert "policy.appLinkAction(url, nabla()) !== 'tab'" in opened
    assert "send(CHANNELS.reveal, { id: tab.id })" in opened and "state: 'restored'" in opened
    assert "ipcMain.handle(CHANNELS.openOutside, guarded(withTab(openOutside)))" in TABS


def test_quitting_saves_the_tab_file_and_cookies_with_a_short_cap():
    """PRD §5.4 — 창 닫기와 업데이트 설치의 두 번째 단계 앞에서 `cookies.flushStore()` 를 짧은 상한(2초) 안에서 부른다."""
    assert "Promise.all([shutdownBackend(), browser ? browser.flush() : null]).finally(() => app.quit())" in MAIN
    assert "flushState: () => (browser ? browser.flush() : Promise.resolve())," in MAIN
    core = (SRC / "update-core.js").read_text(encoding="utf-8")
    assert core.index("deps.flushState()") < core.index("if (deps.beginQuit) deps.beginQuit()")
    flush = _function(TABS, "flush")
    assert "browserSession.cookies.flushStore()" in flush and "delay(FLUSH_CAP_MS)" in flush
    assert re.search(r"^const FLUSH_CAP_MS = 2000\b", TABS, re.M)


def test_media_is_asked_once_per_request_and_refused_after_sixty_seconds():
    """PRD §6.6 · Q5 (a) — 보이고 포커스된 칸의 요청만 묻는다(판정은 node 시험). 묻기는 시간 상한과 함께 시작하고, callback 은 한 번만
    부르며, 칸이 닫히거나 다른 문서로 가거나 무너지면 거절로 닫는다. 답은 `browser:permission` 하나다."""
    ask = _function(TABS, "ask")
    assert "setTimeout(() => settle(prompt, false, 'timeout'), policy.PROMPT_TIMEOUT_MS)" in ask
    assert "policy.MAX_PROMPTS_PER_TAB" in ask and "policy.mediaDevices(" in ask and "policy.promptHost(" in ask
    settle = _function(TABS, "settle")
    assert settle.index("prompts.splice(at, 1)") < settle.index("prompt.callback(allow)"), "목록에서 먼저 빼야 두 번 부르지 않는다"
    assert "clearTimeout(prompt.timer)" in settle
    assert "settleTab(tab, 'closed')" in _function(TABS, "removeTab")
    wire = _function(TABS, "wire")
    assert "settleTab(tab, 'navigated')" in wire and "settleTab(tab, 'crashed')" in wire
    answer = TABS.split("ipcMain.handle(CHANNELS.permission, guarded(({ requestId, allow }) => {", 1)[1].split("}))", 1)[0]
    assert "policy.isPromptId(requestId)" in answer and "settle(prompt, allow === true, 'person')" in answer


def test_page_dialogs_are_taken_from_electron_and_shown_with_their_origin():
    """owner 결정(2026-10-16, D192) — 페이지의 alert · confirm · prompt 는 앱 이름이 아니라 사이트의 출처로 보인다. Electron 43 의 기본
    처리(내부 사건 `-run-dialog` → 앱 이름의 네이티브 창, 숨은 칸에서도 뜬다)를 웹 내용의 모든 webContents 에서 걷고 셸이 받는다. 칸의
    것은 화면의 띠(고른 칸만 그린다), 자식 창의 것은 출처를 제목으로 단 네이티브 창이다. 대화상자의 글은 로그에 싣지 않는다."""
    wire = _function(TABS, "wire")
    assert wire.index("takeDialogs(owner, wc)") < wire.index("wc.setWindowOpenHandler("), "다른 사건보다 먼저 걷는다"
    take = _function(TABS, "takeDialogs")
    assert take.index("wc.removeAllListeners('-run-dialog')") < take.index("wc.on('-run-dialog'")
    assert take.index("wc.removeAllListeners('-cancel-dialogs')") < take.index("wc.on('-cancel-dialogs'")
    assert TABS.count("removeAllListeners(") == 2, "걷는 것은 Electron 의 대화상자 처리 둘뿐이다"
    run = _function(TABS, "runDialog")
    assert "policy.dialogGate(counts, origin)" in run and "policy.dialogText(event.messageText)" in run
    assert "if (owner.kind === 'child') return void nativeDialog(owner, wc, entry)" in run
    native = _function(TABS, "nativeDialog")
    assert "title: entry.host || entry.page || 'This page'" in native, "네이티브 창의 제목은 출처다"
    assert "if (entry.type === 'prompt') return entry.reply(false)" in native
    # 글 · 출처는 화면으로만 간다 — note 는 탭 id · 종류만(아래 로그 시험의 고정 칸과 함께)
    assert "note('info', 'page dialog', { tab: tab.id, kind: type })" in run
    notes = [line for line in TABS.splitlines() if "note('" in line]
    assert notes and not [line for line in notes if re.search(r"message|entry\.host|defaultText|\.page\b", line)], notes
    assert "safeDialogs: true," in _function(TABS, "webPreferences"), "같은 출처의 거듭된 대화상자 막기는 그대로다"


def test_a_page_dialog_moves_the_keyboard_only_from_the_page_that_has_it():
    """D196 · PR #108 리뷰 P1 — 칸 여럿이 함께 보이므로 `shown` 은 사람이 그 페이지를 쓰고 있다는 뜻이 아니다. 페이지의 대화상자가 앱 문서로
    키를 옮기는 것은 보이고 키도 든 칸(`isActive`)일 때만이다 — 보이기만 하는 pane 의 prompt 가 키를 가져가면 사람이 채팅이나 다른 pane 의
    페이지에 쓰던 글(암호일 수 있다)이 그 사이트로 가고 Enter 가 보낸다. 화면의 띠가 초점 pane 일 때만 키를 받는 쪽은 Playwright
    (`chat-browser-panes.spec.js`)가 잰다. 답한 뒤 페이지로 키를 돌려주는 것은 사람이 그 띠에 답했기 때문이라 그대로다."""
    run = _function(TABS, "runDialog")
    assert "if (win && isActive(owner, wc)) win.webContents.focus()" in run
    assert run.count("webContents.focus()") == 1
    assert "shown(" not in run, "대화상자가 보이기만 하는 칸에서 키를 옮긴다"
    assert run.index("dialogs.push(entry)") < run.index("isActive(owner, wc)") < run.index("changed()")
    assert "if (shown(entry.tab)) entry.tab.wc.focus()" in _function(TABS, "answerDialog")


def test_a_download_comes_from_the_focused_page_or_from_an_address_a_person_just_opened():
    """D189 8 · D196 · PR #108 리뷰 P2 — 내려받기는 보이고 포커스된 칸 · 자식 창(`isActive`)의 것, 또는 사람이 막 연 주소(`asked`)의 것만 받는다
    (판정 `policy.downloadVerdict` 는 node 시험). `asked` 는 사람이 연 네 곳 — Nabla 의 주소 칸 · `Open`(글을 실은 `create`) · Nabla 의 링크, 그리고
    쓰는 페이지가 앞으로 연 새 칸(`target=_blank` 내려받기 링크) — 에서만 켜고, 되살린 칸 · 페이지의 이동 · 키는 켜지 않는다. 앞으로 연 칸은 키가
    연 페이지에 남으므로 연 페이지는 "다른 페이지" 가 아니다. 문서가 되면 · 덮개가 되면 · 실패하거나 멈추면 · 내려받기가 오면(한 번) 끈다.
    -3(ERR_ABORTED — 내려받기로 바뀐 이동도 이것이다)에서는 끄지 않는다. 보이기만 하는 pane 의 페이지가 스스로 시작한 내려받기는 다른 곳에 쓰는
    사람 앞에 저장 창을 띄우지 못한다."""
    down = _function(TABS, "onDownload")
    assert "policy.downloadVerdict({ active: isActive(owner, wc), asked, shown: shown(tab)," in down
    assert "otherPageFocused: focusedTab !== null && focusedTab !== tab.id && focusedTab !== tab.opener" in down
    assert "owner.kind === 'view' && tab.asked" in down, "자식 창(로그인 팝업)은 사람이 연 주소가 아니다"
    assert down.index("if (asked) tab.asked = false") < down.index("policy.downloadVerdict(")
    assert "isVisible()" not in down, "자식 창도 isActive(보이고 포커스된 창)로 본다"
    assert down.index("event.preventDefault()") < down.index("const row = {")
    sets = [line.strip() for line in TABS.splitlines() if re.search(r"\btab\.asked = (?:true|Boolean\(url\)|!background)", line)]
    assert len(sets) == 4, sets
    assert "tab.asked = true" in _function(TABS, "navigate")
    assert "tab.asked = Boolean(url)" in _function(TABS, "create")
    assert "tab.asked = true" in _function(TABS, "openFromApp")
    assert "tab.asked = !background" in _function(TABS, "adoptTab"), "뒤에 연 칸은 보이지 않아 어차피 받지 않는다"
    for name in ("load", "setViews", "newTabFromKey", "onKey", "reload", "back", "forward"):
        assert "asked = true" not in _function(TABS, name), name
    wire = _function(TABS, "wire")
    navigated = wire[wire.index("wc.on('did-navigate'"):wire.index("wc.on('did-navigate-in-page'")]
    assert "if (/^https?:/i.test(url)) tab.asked = false" in navigated
    failed = wire[wire.index("wc.on('did-fail-load'"):wire.index("wc.on('page-title-updated'")]
    assert "asked: false" in failed and failed.index("code === -3) return") < failed.index("asked: false")
    assert "tab.asked = false" in _function(TABS, "coverWith")
    stop = TABS.split("ipcMain.handle(CHANNELS.stop, guarded(withTab((tab) => {", 1)[1].split("})))", 1)[0]
    assert "tab.asked = false" in stop


def test_downloads_show_names_only_and_open_nothing():
    """PRD §6.7 — 저장 자리는 사람이 저장 창에서 고른다(코드가 정하지 않는다). 화면에는 이름 · 상태 · 받은 양만 가고 경로는 셸이 쥔다.
    끝난 것은 폴더에서 보일 뿐(`showItemInFolder`) 열지 않는다."""
    public = _function(TABS, "publicDownload")
    assert "item" not in public and "SavePath" not in public, "경로 · DownloadItem 은 화면에 가지 않는다"
    action = _function(TABS, "downloadAction")
    assert "if (action === 'show' && row.state === 'completed') {" in action
    assert TABS.count("shell.showItemInFolder(") == 1 and "shell.showItemInFolder(" in action
    for name, text in _browser_sources().items():
        assert "openPath" not in text and "setSavePath" not in text, name


def test_clear_browsing_data_touches_only_the_web_profile():
    """PRD §5.4 — 사람이 확인한 지우기는 웹 세션의 `clearData()` 하나다(앱 창의 defaultSession 이 아니다). 칸을 먼저 거두고 지운 뒤
    디스크에 적고 탭 파일을 지운다."""
    clear = _function(TABS, "clearBrowsingData")
    assert clear.index("removeTab(tab, { force: true })") < clear.index("await ses.clearData()") < clear.index("await ses.cookies.flushStore()")
    assert "const ses = await ensureSession()" in clear and "await dropTabFile()" in clear
    calls = [(name, line.strip()) for name, text in _sources().items() for line in text.splitlines() if ".clearData(" in line]
    assert calls == [("browser/tabs.js", "await ses.clearData()")], calls


def test_the_restore_setting_lives_in_the_profile_and_off_forgets_the_tab_file():
    """Q4 — Settings › Browser 의 Restore web tabs on start. 설정은 셸이 프로필의 `settings.json` 에 쥐고(백엔드는 모른다), 끄면 탭
    파일을 지우고 다시 쓰지 않으며 다음 실행은 되살리지 않는다."""
    assert re.search(r"^const SETTINGS_FILE = 'settings\.json'$", TABS, re.M)
    change = _function(TABS, "changeSettings")
    assert "await ensureProfile()" in change and "policy.serializeSettings(" in change and "else await dropTabFile()" in change
    assert "if (!settings.restoreTabs) return" in _function(TABS, "writeTabs")
    restore = _function(TABS, "restore")
    assert restore.index("readSettings()") < restore.index("if (!settings.restoreTabs) return") < restore.index("fs.readFileSync(file")
    drop = _function(TABS, "dropTabFile")
    assert "if (!plainProfile()) return" in drop, "링크 · 정션인 프로필 자리로는 지우지 않는다"


# ---- 구획(D196) — 화면이 구획마다 고른 웹 칸을 한꺼번에 보인다


def test_views_replace_select_and_bounds_and_stay_behind_the_sender_check():
    """D196 — 채널은 `browser:views` 하나(보이는 칸들의 자리를 통째로)이고 옛 `browser:select` · `browser:bounds` 는 셸 어디에도 없다.
    새 채널도 `guarded` 의 문을 지난다(모든 `ipcMain.handle` 이 guarded 인지는 위 시험이 센다 — 여기서는 그 줄이 있다는 것까지)."""
    channels = re.search(r"const CHANNELS = Object\.freeze\(\{(.*?)\}\)", TABS, re.S)
    assert channels, "CHANNELS 표가 없다"
    names = dict(re.findall(r"(\w+): '(browser:\w+)'", channels.group(1)))
    assert names["views"] == "browser:views"
    assert "select" not in names and "bounds" not in names, names
    assert "ipcMain.handle(CHANNELS.views, guarded((p) => setViews(p)))" in TABS
    assert not re.search(r"\bfunction (?:select|setBounds)\(", TABS), "고른 칸 · 단일 사각형을 받는 길이 남았다"
    for name, text in _sources().items():
        assert "browser:select" not in text and "browser:bounds" not in text, name


def test_set_views_validates_the_whole_list_and_loads_restored_tabs_that_became_visible():
    """D196 — 목록이 틀리면 아무것도 바꾸지 않는다. 자리(CSS px)는 앱 창의 확대 비율을 곱해 DIP 로 바뀌고, 낱개 사각형의 변환은 셸에 남지 않는다.
    되살린 칸은 고르는 때가 아니라 자리를 받은 때(보이게 된 때) 싣는다 — 실패하면 칸의 한 줄(profile)이다. 세션을 기다리는 사이 다시 오는
    views 가 같은 칸을 두 번 싣지 않게 한 번 시작한 칸은 건너뛴다(`opening`) — 자리에서 빠지면 비운다."""
    views = _function(TABS, "setViews")
    assert "policy.parseViews(views, win ? win.webContents.getZoomFactor() : 1)" in views
    assert "policy.toViewBounds(" not in TABS, "단일 사각형의 변환은 parseViews 안에만 있다"
    for step in ("if (!next) return { error: 'bounds' }", "placements = next", "load(tab, tab.url)", "layout()"):
        assert step in views, step
    assert views.index("if (!next) return { error: 'bounds' }") < views.index("placements = next"), "틀린 목록은 아무것도 바꾸지 않는다"
    assert views.index("placements = next") < views.index("load(tab, tab.url)") < views.index("layout()")
    assert "tab.state !== 'restored'" in views, "싣지 않은 되살린 칸만 싣는다"
    assert "note('warn', 'could not open', { tab: tab.id, code: err && err.code })" in views
    assert "setNotice(tab, { kind: 'profile' })" in views
    assert "opening.has(id)" in views and "opening.add(id)" in views and "opening.delete(id)" in views
    report = TABS[TABS.index("async function loadOrReport"):TABS.index("async function create(")]
    assert "Object.assign(tab, { url," in report and "state: 'restored'" in report, "프로필 실패에도 사람이 연 주소를 칸에 남긴다"
    assert "setNotice(tab, { kind: 'profile' })" in report
    assert "return { ok: true }" in views


def test_a_tab_is_shown_when_the_screen_placed_it_and_several_can_be_shown_at_once():
    """D196 — `shown` 은 "고른 칸" 이 아니라 "화면이 자리를 보낸 칸" 이다. `layout` 은 모든 칸을 돌며 자리가 있는 칸을 각자의 자리에 놓는다
    (한 번에 하나만 보이게 막는 길이 없다). 키가 든 뷰를 숨기면 앱 문서로 포커스를 돌리는 규칙은 그대로다."""
    shown = _function(TABS, "shown")
    assert "placements.has(tab.id)" in shown and "selected" not in shown and "bounds" not in shown
    for rest in ("!tab.cover", "!overlay", "tab.state === 'live'", "live(tab)", "Boolean(getWindow())"):
        assert rest in shown, rest
    layout = _function(TABS, "layout")
    assert "for (const tab of tabs) {" in layout
    assert "tab.view.setBounds(placements.get(tab.id))" in layout
    assert layout.index("tab.view.setBounds(") < layout.index("tab.view.setVisible(visible)")
    assert "win.webContents.focus()" in layout and "tab.wc.isFocused()" in layout
    assert re.search(r"^  let placements = new Map\(\)", TABS, re.M)
    assert not re.search(r"\blet (?:selected|bounds)\b|\bselected = ", TABS), "셸에 고른 칸이 다시 생겼다"
    assert "const opening = new Set()" in TABS


def test_the_pushed_state_names_the_focused_tab_and_each_tabs_opener_but_no_selection():
    """D196 — `snapshot()` 은 `focused`(키가 든 칸의 id 또는 null)를 싣고 `selected` 는 없다. 칸의 `opener` 는 화면이 새 칸을 연 칸 곁에 놓는 데만
    쓰는 메모리 값이라 탭 파일에는 가지 않는다."""
    snap = _function(TABS, "snapshot")
    assert "focused: focusedTab," in snap and "selected" not in snap
    assert "opener: tab.opener || null," in _function(TABS, "publicTab")
    # (`newTab` 의 매개변수에는 `newId()` 가 있어 `_function` 이 몸을 잘못 자른다 — 머리와 반환 줄을 그대로 본다)
    assert "function newTab({ id = newId(), url = '', title = '', state = 'empty', opener = null } = {}) {" in TABS
    assert "child: null, opener,\n      asked: false }" in TABS
    assert "opener" not in _function(TABS, "persistRows"), "탭 파일에는 id · 주소 · 제목만 간다"
    policy = (BROWSER / "policy.js").read_text(encoding="utf-8")
    assert "opener" not in policy.split("function serializeTabFile", 1)[1].split("function parseTabFile", 1)[0]


def test_the_focused_tab_is_followed_from_the_views_focus_and_blur_events_only():
    """D196 — 뷰 webContents 의 focus · blur 사건으로 키가 든 칸을 안다. 자식 창(로그인 팝업)에는 걸지 않는다(`wire` 의 뷰 전용 구역).
    blur 는 자기 칸일 때만 지운다 — 칸에서 칸으로 포커스가 갈 때 blur · focus 의 순서가 어느 쪽이어도 마지막 칸이 남는다."""
    wire = _function(TABS, "wire")
    assert TABS.count("wc.on('focus'") == 1 and TABS.count("wc.on('blur'") == 1
    gate = wire.index("if (!asView) return")
    assert wire.index("wc.on('focus'") > gate and wire.index("wc.on('blur'") > gate, "자식 창에는 걸지 않는다"
    focus = wire[wire.index("wc.on('focus'"):wire.index("wc.on('blur'")]
    assert "focusedTab = tab.id" in focus and "changed()" in focus
    blur = wire[wire.index("wc.on('blur'"):]
    blur = blur[:blur.index("wc.on('did-start-loading'")]
    assert "if (focusedTab === tab.id) {" in blur and "focusedTab = null" in blur and "changed()" in blur


def test_a_tab_opened_by_a_page_or_by_ctrl_t_is_announced_after_the_state_that_holds_it():
    """D196 — 페이지가 앞으로 연 새 칸과 페이지에서 누른 Ctrl+T 칸은 상태를 민 뒤(`changed` → `setImmediate`)에 보이라고 알린다 — 화면이 칸을
    안 다음에 놓고 골라야 한다. 둘 다 연 칸(`opener`)을 알리고 그 바로 뒤에 둔다. 주소 칸으로 가는 알림은 늘 칸의 id 를 싣는다."""
    adopt = _function(TABS, "adoptTab")
    assert "opener: opener.id" in adopt and "selected" not in adopt
    assert "if (!background) setImmediate(() => send(CHANNELS.reveal, { id: tab.id }))" in adopt
    assert "changed(true)" in adopt and adopt.index("changed(true)") < adopt.index("setImmediate("), "상태를 먼저 밀고 그 뒤에 알린다"
    assert "tabs.splice(at < 0 ? tabs.length : at + 1, 0, tab)" in adopt
    key = _function(TABS, "newTabFromKey")
    assert "const tab = newTab({ opener: owner.tab.id })" in key
    assert "tabs.indexOf(owner.tab)" in key and "tabs.splice(" in key and "tabs.push(" not in key, "누른 칸 바로 뒤에 둔다"
    for step in ("changed()", "win.webContents.focus()", "setImmediate("):
        assert step in key, f"newTabFromKey 에 {step} 이 없다"
    assert key.index("changed()") < key.index("win.webContents.focus()") < key.index("setImmediate(")
    later = key[key.index("setImmediate("):]
    assert later.index("send(CHANNELS.reveal, { id: tab.id })") < later.index("send(CHANNELS.focusAddress, { id: tab.id })")
    assert "newTabFromKey(owner)" in _function(TABS, "onKey")
    assert TABS.count("send(CHANNELS.focusAddress") == 2
    assert TABS.count("send(CHANNELS.focusAddress, { id: tab.id })") == 2, "주소 칸 알림이 칸의 id 를 싣지 않는다"


def test_closing_a_tab_keeps_no_selection_and_forgets_the_tabs_place_and_focus():
    """D196 — 닫은 뒤 어느 칸이 보일지는 화면이 구획마다 정한다. 셸의 `removeTab` 에는 이웃을 고르거나 싣는 길이 없고, 그 칸의 자리 · 열기 표시 ·
    키가 든 표시를 거둔다. 앱 문서가 바뀌거나 지우기를 하면 자리가 모두 비워진다(새 앱 문서가 `views` 를 다시 보낸다)."""
    remove = _function(TABS, "removeTab")
    assert "find(next)" not in remove and "neighbour" not in remove
    assert "placements.delete(tab.id)" in remove and "opening.delete(tab.id)" in remove
    assert "if (focusedTab === tab.id) focusedTab = null" in remove
    assert "settleTab(tab, 'closed')" in remove and "closeTabDialogs(tab)" in remove
    for name, text in _sources().items():
        assert "selectAfterClose" not in text, name
    hide = _function(TABS, "hideAll")
    assert "if (!restored) return" in hide
    assert "placements = new Map()" in hide and "layout()" in hide and "overlay = false" in hide and "opening.clear()" in hide
    assert hide.index("placements = new Map()") < hide.index("layout()")
    assert "placements = new Map()" in _function(TABS, "clearBrowsingData")


# ---- 웹 내용의 UA · 로그인 팝업(D214)


def test_the_web_user_agent_is_set_in_one_place_before_ready_and_the_app_window_keeps_its_own():
    """D214 — 웹 내용(탭 · 탭이 연 팝업과 새 칸)은 Chrome 의 UA 를 내보낸다. 세션 단위 UA 는 Chromium 이 만드는 창(팝업 · 새 칸)에 닿지 않아
    (Electron 43.7.7 실측) 앱 전체의 기본값을 `main.js` 가 ready 전에 한 번 바꾸고, 앱 창은 백엔드가 UA 를 세션 이름표로 쓰므로 `boot()` 에서
    원래 UA 를 돌려받는다. 바꾸는 판정은 `policy.webUserAgent` 하나(node 시험)다. 호스트마다 다른 신원 · Chromium 스위치 · `loadURL` 의 UA 옵션 ·
    CDP 는 어디에도 없다(스위치는 D783 의 속도 스위치 한 문장만 예외다)."""
    sources = _sources()
    # UA 를 읽고 쓰는 곳은 main.js 하나다 — 웹 칸 모듈은 UA 를 만지지 않는다
    for name, text in sources.items():
        if name != "main.js":
            for word in ("setUserAgent", "userAgentFallback", "getUserAgent"):
                assert word not in text, (name, word)
    # 호스트별 신원 · Chromium 스위치 · loadURL 의 UA 옵션 · CDP 는 셸 전체에 없다. 시스템 브라우저로 여는 승인 페이지 표(D640)의 Google 줄은 신원이 아니다
    sources["agent-signin.js"] = sources["agent-signin.js"].replace("['accounts.google.com', '/o/oauth2/auth']", "")
    # 스위치의 예외는 이 문장 하나다(D783) — 화면 코드의 저장된 컴파일 결과를 쓰게 하는 속도 스위치이고 신원 · 격리 · 권한을 만지지 않는다. 글자 그대로
    # `main.js` 에 한 번만 있고, 다른 스위치나 다른 값은 아래에서 그대로 걸린다
    speed = "app.commandLine.appendSwitch('enable-features', 'BackgroundResourceFetch:background-script-response-processor/false')"
    assert sources["main.js"].count(speed) == 1
    sources["main.js"] = sources["main.js"].replace(speed, "")
    for name, text in sources.items():
        for word in ("Firefox", "Emulation.", "userAgentMetadata", "appendSwitch(", "'user-agent'", '"user-agent"', "userAgent:", "accounts.google"):
            assert word not in text, (name, word)
    # main.js 의 앱 전체 기본값 바꾸기는 두 문장뿐이다(원래 값을 쥐고, 바꾼 값을 건다) — 세션 쪽 호출은 앱 창에 원래 값을 돌려주는 하나
    fallback = [line.strip() for line in MAIN.splitlines() if "userAgentFallback" in line]
    assert fallback == ["const APP_USER_AGENT = app.userAgentFallback", "app.userAgentFallback = webUserAgent(APP_USER_AGENT)"], fallback
    calls = [(name, line.strip()) for name, text in sources.items() for line in text.splitlines() if "setUserAgent(" in line]
    assert calls == [("main.js", "session.defaultSession.setUserAgent(APP_USER_AGENT)")], calls
    # 순서 — 기본값은 ready 전(최상위, 단일 인스턴스 락 앞)에 바꾸고, 앱 창에 원래 값을 돌려주는 호출은 창을 만들기 전이다
    change = MAIN.index("\napp.userAgentFallback = webUserAgent(APP_USER_AGENT)\n")
    assert change < MAIN.index("app.requestSingleInstanceLock()") and change < MAIN.index("app.whenReady()")
    assert change < MAIN.index("async function boot()"), "최상위에서 바꾼다 — boot 안이 아니다"
    boot = _function(MAIN, "boot")
    restore = boot.index("session.defaultSession.setUserAgent(APP_USER_AGENT)")
    assert boot.index("installPermissionHandlers()") < restore < boot.index("mainWindow = createWindow()")
    # 판정은 policy 의 순수 함수 하나이고 부르는 곳은 main.js 하나다
    assert "const { webUserAgent } = require('./browser/policy')" in MAIN
    policy = (BROWSER / "policy.js").read_text(encoding="utf-8")
    assert "function webUserAgent(" in policy and re.search(r"^  webUserAgent,$", policy, re.M), "정의하고 내보낸다"
    uses = [(name, line.strip()) for name, text in sources.items() for line in text.splitlines()
            if "webUserAgent(" in line and "function webUserAgent(" not in line]
    assert uses == [("main.js", "app.userAgentFallback = webUserAgent(APP_USER_AGENT)")], uses


def test_sign_in_pop_ups_are_windows_of_the_same_session_with_the_same_isolation():
    """D214 — 로그인 팝업(크기를 정한 `window.open`)은 연 칸과 같은 세션(같은 프로필 · 같은 UA)의 자식 창이고, 웹 칸과 같은 격리 칸 · 같은 이동
    규칙 · 같은 창 열기 규칙 · 같은 대화상자 처리를 받는다. 권한 처리기는 세션에만 걸려 창마다 다른 길이 없고, 팝업은 연 칸과 같이 닫힌다. 자식 창에는
    Nabla 의 주소 칸이 없어 제목은 페이지가 단 글이 아니라 출처의 호스트다."""
    # 같은 세션 — 팝업의 창 옵션은 웹 칸과 같은 webPreferences() 이고 그 안의 session 은 탭의 프로필 세션이다. 파티션으로 가르는 길이 없다
    opened = _function(TABS, "openWindow")
    popup = opened.split("if (verdict.action === 'popup') {", 1)[1].split("\n    }\n", 1)[0]
    assert "return { action: 'allow', overrideBrowserWindowOptions: popupOptions(details.features) }" in popup
    assert "webPreferences: webPreferences()" in _function(TABS, "popupOptions")
    assert "session: browserSession," in _function(TABS, "webPreferences")
    assert not re.search(r"\bpartition\b", TABS), "팝업을 다른 파티션에 두는 길이 없다"
    # 팝업은 연 칸과 같이 닫힌다 — outlivesOpener 는 새 칸의 갈래 하나에만 있다
    assert "outlivesOpener:" not in popup
    assert TABS.count("outlivesOpener: true") == 1 and opened.index("popupOptions(details.features)") < opened.index("outlivesOpener: true,")
    # 같은 이동 규칙 · 창 열기 규칙 · 대화상자 처리 — 자식 창도 뷰와 같은 wire() 를 지난다(뷰만의 일은 최상위 `if (!asView) return` 뒤에 있다)
    wire = _function(TABS, "wire")
    assert "wc.on('did-create-window', (child) => adoptChild(tab, child))" in wire
    adopt = _function(TABS, "adoptChild")
    assert "const owner = { tab, kind: 'child', window: child }" in adopt
    assert adopt.index("owners.set(child.webContents, owner)") < adopt.index("wire(owner, child.webContents)")
    gate = wire.index("\n    if (!asView) return\n")
    for hook in ("takeDialogs(owner, wc)", "wc.setWindowOpenHandler(", "wc.on('will-navigate'", "wc.on('will-frame-navigate'", "wc.on('will-redirect'"):
        assert wire.index(hook) < gate, f"{hook} 는 자식 창에도 걸려야 한다"
    # 권한 처리기는 세션에만 걸린다 — webContents · 창마다 따로 거는 길이 없어 팝업도 웹 칸과 같은 판정을 받는다
    install = _function(TABS, "installHandlers")
    for call in ("setPermissionRequestHandler(", "setPermissionCheckHandler("):
        assert TABS.count(call) == 1 and call in install, call
    assert len(re.findall(r"\binstallHandlers\(", TABS)) == 2, "정의 하나와 ensureSession 의 호출 하나"
    assert "installHandlers(ses)" in _function(TABS, "ensureSession")
    # 제목은 출처의 호스트다 — 페이지가 바꾸지 못하고, 이동이 끝날 때마다 맞춘다. 호스트는 로그에 싣지 않는다
    assert "child.on('page-title-updated', (event) => event.preventDefault())" in adopt
    assert "child.webContents.on('did-navigate', showHost)" in adopt
    assert "if (!child.isDestroyed()) child.setTitle(policy.promptHost(child.webContents.getURL()) || '')" in adopt
    assert "\n    showHost()\n" in adopt, "처음 한 번은 바로 맞춘다"
    title = adopt[adopt.index("child.on('page-title-updated'"):adopt.index("child.on('closed'")]
    assert "note(" not in title
