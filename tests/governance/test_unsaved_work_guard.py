"""저장하지 않은 작업의 떠남 보호(D492) — 소스를 잰다.

판정과 순서는 node 시험이 잰다: 셸 쪽 `desktop/test/unsaved-core.test.mjs`(Save / Discard / Cancel 의 순서 · 화면이 답하지 않을 때의 정책) ·
`unsaved-glue.test.mjs`(IPC 의 문 · 최소화된 창 · beforeunload 중재) · `updater.test.mjs` / `update-flow.test.mjs`(설치 순서 안의 자리), 화면 쪽
`unsaved-registry.test.mjs`(등록부 · beforeunload 를 거는 때), 화면 연결은 Playwright `frontend/tests/unsaved-work-guard.spec.js`. Chat 입력칸의 쓰던 글(`chatDraft.js` ·
`chat-draft.test.mjs`)은 Nabla 의 Chat 화면과 함께 걷었다(D654).
여기서는 시험이 못 보는 접착의 모양을 잠근다 — 막음을 거는 곳이 한 곳이라는 것, 어느 편집기가 등록부에 오르는가, 셸의 물음이 되돌릴 수 없는 단계보다 앞이라는 것,
`will-prevent-unload` 처리기가 늘 있다는 것(없으면 Electron 은 닫기 · 설치를 말없이 멈춘다), preload 가 전과 같은 격리 아래 작은 문 하나만 내놓는다는 것.
"""
from __future__ import annotations

import re

from _paths import REPO_ROOT
from _optional import withheld

DESKTOP = REPO_ROOT / "desktop" / "src"
SRC = REPO_ROOT / "frontend" / "src"
MAIN = (DESKTOP / "main.js").read_text(encoding="utf-8")
PRELOAD = (DESKTOP / "preload.js").read_text(encoding="utf-8")
CORE = (DESKTOP / "unsaved-core.js").read_text(encoding="utf-8")
GLUE = (DESKTOP / "unsaved.js").read_text(encoding="utf-8")
UPDATE_CORE = (DESKTOP / "update-core.js").read_text(encoding="utf-8")


def _function(text: str, name: str) -> str:
    """`function <name>(` 또는 `async function <name>(` 의 몸 — 중괄호 짝으로 자른다."""
    start = re.search(rf"\bfunction {name}\(", text)
    assert start, f"function {name} 이 없다"
    open_at = text.index("{", text.index(")", start.end()))
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_at:i + 1]
    raise AssertionError(f"function {name} 의 끝을 못 찾았다")


def _frontend_files() -> dict[str, str]:
    return {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(SRC.rglob("*")) if p.suffix in (".js", ".jsx")}


# ── 화면 ─────────────────────────────────────────────────────────────────────────────────────────

def test_beforeunload_is_hung_in_one_place_only():
    """막음을 거는 곳이 하나여야 한다 — 편집기마다 달면 데스크톱 셸의 `will-prevent-unload` 중재가 갈리고, 깨끗한데도 묻는 막음이 남는다.
    전에는 `StructureEditor` 가 웹에서만 달았다(셸에서는 일부러 걸지 않았다). 지금은 등록부(`lib/dirtyState.js`)가 잃을 것을 알고
    `lib/unloadGuard.js` 가 있는 동안에만 건다."""
    hits = sorted(name for name, text in _frontend_files().items()
                  if re.search(r"""addEventListener\(\s*['"]beforeunload['"]""", text) or re.search(r"\bonbeforeunload\s*=", text))
    assert hits == ["lib/unloadGuard.js"], hits
    guard = (SRC / "lib" / "unloadGuard.js").read_text(encoding="utf-8")
    assert "if (want && !armed)" in guard and "else if (!want && armed)" in guard, "깨끗하면 달지 않고, 깨끗해지면 건다"
    studio = (SRC / "components" / "StructureEditor.jsx").read_text(encoding="utf-8")
    assert "desktopInfo" not in studio, "셸이라고 막음을 건너뛰던 옛 분기가 남았다"


def test_the_guard_is_installed_before_the_app_renders():
    """셸이 첫 화면 직후에 물어도 응답기가 있어야 한다 — 등록부가 비어 있으면 "잃을 것 없음" 이라고 답한다."""
    main = (SRC / "main.jsx").read_text(encoding="utf-8")
    assert main.index("installUnloadGuard()") < main.index("createRoot("), "React 보다 먼저 건다"
    assert "import { installUnloadGuard } from './lib/unloadGuard.js'" in main


def test_the_registered_forms_are_the_ones_we_decided_on():
    """어느 화면이 "잃을 것이 있다" 고 적는가 - 목록이 바뀌면(편집기를 더하거나 빼면) 이 시험이 빨개져 검토에 보인다. 새 편집기를 더하면 여기에 줄을 더하고
    Save 를 낼 수 있는지(`save`)를 정한다: 저장이 사람의 확인을 필요로 하거나(위험 검토 · 줄어드는 승인) 반쯤 채운 선언을 대신 등록하게 되면 내지 않는다."""
    expected = {
        "components/ExternalAgentForm.jsx": 1,       # Studio › Create an agent (Command · HTTP) - Save 없음
        "components/settings/SettingsParts.jsx": 1,  # Settings › Memory › Search by meaning - Save 있음(D670 - 옛 설정 모달의 부품)
        "features/agent-hub/connect/UsageAccounts.jsx": 1,  # Agent Hub › Providers › Usage accounts - Save 있음(D670 - 옛 설정 모달의 절)
        "features/people/TeamMemory.jsx": 1,         # Team memory 입력칸 - Save 있음(설정 · 공유 로비 어디서든 쓰던 글이 남는다)
        "components/SpendSettings.jsx": 1,           # 한도 - Save 없음(낮추는 저장은 확인 창이 사람의 답을 받는다)
        "components/automations/RoutineEditor.jsx": 1,  # Routines 편집기 - Save 있음(폼 검증을 통과해야 저장하고, 새 루틴은 꺼진 채 저장)
        "components/StructureEditor.jsx": 1,         # Studio › Team - Save 있음(노드가 있을 때)
        "components/team/TeamDetail.jsx": 1,       # Agent Teams › Edit role - Save 있음(기준 판이 어긋나면 409)
        "features/agent-hub/TeamForm.jsx": 1,       # Agent Teams › New/Edit team - 유효할 때 Save 있음
        # Agent Hub › 에이전트의 System prompt - Save 있음(열 때의 판, 어긋나면 409). 같은 칸인 스킬 원문 · Del 의 지시문 · Del 스킬 - Save 없음(저장소 파일 확인 창)
        "features/agent-hub/TextFileEditor.jsx": 1,
        "features/agent-hub/connect/LocalToolDialog.jsx": 1,  # Local models › Make tool · Edit(D768) - Save 없음(반쯤 채운 도구를 대신 만들지 않는다)
        "features/agent-hub/NewAgentDialog.jsx": 1,  # Agent Hub › New agent(D648 → D699) - Save 없음(반쯤 채운 에이전트를 대신 만들지 않는다)
        "features/labs/EditModel.jsx": 1,            # Labs › 모델 › Edit(D810) - Save 없음(이 모델로 만든 에이전트와 도구에 그대로 닿는 값이라 사람이 눌러 저장한다)
        "features/labs/NewTraining.jsx": 1,          # Labs › Train › New training(D810) - Save 없음(반쯤 채운 학습을 대신 시작하지 않는다)
        "features/endpoints/EndpointPanel.jsx": 1,   # Studio › Create an agent (Provider endpoint) - Save 없음(반쯤 채운 끝점을 대신 등록하지 않는다)
        "features/repository/BundleEditor.jsx": 1,   # Repository › Bundle - Save 없음(위험 검토 창)
        "features/repository/EvalEditor.jsx": 1,     # Repository › Eval - Save 있음(묶음 멤버 편집은 없음)
        "features/repository/SkillEditor.jsx": 1,    # Repository › Skill - Save 있음(묶음 멤버 편집은 없음)
        "features/studio/ToolEditor.jsx": 1,         # Studio › Tools(D769) - Save 없음(반쯤 채운 도구를 대신 만들지 않는다)
        "features/studio/ServerEditor.jsx": 1,       # Studio › Apps › Custom MCP(D769) - Save 없음(명령을 도는 서버의 등록이고 비밀 칸이 있다)
        "features/studio/AgentEditor.jsx": 1,        # Studio › Agents 의 하네스 폼(D769) - Save 없음(권한과 도구를 바꾸는 저장이고 dsh 는 키 칸이 있다)
        "features/studio/HarnessPicker.jsx": 1,      # 하네스를 바꾸러 온 폼의 글(D769) - Save 없음(아직 하네스가 없다)
        # Studio › Agents 안의 Agent Hub 상세(D769) - 그 안의 편집기(위의 TextFileEditor 따위)가 알리는 표시를 보기의 범위에 옮겨 적을 뿐이라 Save 는 그 편집기가 낸다
        "components/studio/StudioAgentsView.jsx": 1,
        "features/agent-hub/connect/ApiKeyConnect.jsx": 1,  # Providers · Settings › API keys 의 키 칸 - Save 없음(키는 사람이 누를 때만 키링에 넣는다)
        # Providers 의 Add another … account 폼 초안 - Save 없음(계정 등록은 사람이 Register account 를 누를 때만, 반쯤 채운 계정을 대신 들이지 않는다)
        "features/agent-hub/connect/ConnectSettings.jsx": 1,
        # Providers › Advanced(설치된 도구 목록)의 Add account · Change folder 폼 초안(D746) - Save 없음(위와 같이 등록 · 폴더 바꾸기는 사람이 누를 때만)
        "features/accounts/Accounts.jsx": 2,
        "features/bot-chats/BotChatComposer.jsx": 1,  # 봇 대화 창의 사람의 지시(D595 · D654) - Save 없음(보내기는 사람이 Send 를 누르는 일이다), Discard = 글 지우기
        "components/settings/ConnectSection.jsx": 1,  # Settings › Computers - Device name · Relay URL 은 Save 있음, 보내지 않은 비밀 · 페어링 코드가 있으면 없음
    }
    # 팀 확장(`features/people`)은 Pro 라 공개판에 없다 - 그 판의 목록에서는 그 줄을 뺀다(D663)
    expected = {name: count for name, count in expected.items() if not withheld(f"frontend/src/{name}")}
    calls = {name: len(re.findall(r"\buseDirtyGuard\(\{", text)) for name, text in _frontend_files().items()
             if name != "lib/useDirtyGuard.js"}
    assert {k: v for k, v in calls.items() if v} == expected


def test_the_registry_does_not_depend_on_react_or_the_shell():
    """node 시험이 그대로 불러 잴 수 있고(`desktop/test/*.test.mjs` 는 `frontend/node_modules` 없이 돈다), 브리지는 `unloadGuard.js` 한 곳이 만진다."""
    registry = (SRC / "lib" / "dirtyState.js").read_text(encoding="utf-8")
    assert not re.search(r"^import ", registry, re.M), "등록부는 아무것도 import 하지 않는다"
    guard = (SRC / "lib" / "unloadGuard.js").read_text(encoding="utf-8")
    assert re.findall(r"^import .* from '([^']+)'", guard, re.M) == ["./dirtyState.js"]
    hook = (SRC / "lib" / "useDirtyGuard.js").read_text(encoding="utf-8")
    assert re.findall(r"^import .* from '([^']+)'", hook, re.M) == ["react", "./dirtyState.js"]


# ── 데스크톱 셸 ───────────────────────────────────────────────────────────────────────────────────

def test_quit_asks_about_unsaved_work_before_it_asks_about_running_work_and_discards_last():
    """되돌릴 수 있는 쪽부터 묻는다 — 저장하지 않은 작업의 물음이 도는 일의 확인(run 정지)보다 앞이고, Discard 의 정리(`finish`)는 두 물음이 다 끝난 뒤다.
    뒤에서 취소하면 아무것도 버려지지 않아야 한다. 정리는 도는 일의 물음(`askQuit`) · run 정지 · 마지막 셈 뒤, 끝내기 바로 앞에서 돈다. 정리 뒤에는 다시 세지
    않는다 - 다시 묻는 물음에서 취소하면 버린 작업을 되돌릴 수 없다(D492 5 · D659 7 의 다시 세기, `desktop/test/main-unsaved-flow.test.mjs` 가 그 차례를 동작으로 잰다)."""
    body = _function(MAIN, "confirmQuit")
    assert body.index("unsaved.check(reason)") < body.index("confirmRunning(verdict)")
    assert "verdict.finish()" not in body, "정리는 confirmRunning 이 물음 뒤에 부른다"
    assert "if (!verdict.proceed) return false" in body
    running = _function(MAIN, "confirmRunning")
    assert "await verdict.finish()" in running
    last = running.rindex("await finish()")
    # 셈 · 물음 · run 정지는 한 고리 안이고, 정리는 고리를 나온(마지막 셈이 목록을 덮은) 뒤 한 번이다 - 정리 뒤에 다시 세는 길이 없다
    assert running.index("askQuit(work, ") < running.index("running.stopRuns(") < running.rindex("break") < last
    assert "countForQuit(" not in running[last:] and "continue" not in running[last:]
    request = _function(MAIN, "requestQuit")
    assert "confirmQuit(reason)" in request
    assert "requestQuit('close')" in MAIN and "requestQuit('quit')" in MAIN, "창 닫기와 창 밖의 끝내기는 이유가 다르다"


def test_the_shell_always_handles_a_blocked_unload():
    """화면은 잃을 것이 있는 동안 beforeunload 로 떠남을 막는다. 처리기가 없으면 Electron 은 닫기 · 이동을 말없이 취소해 끝내기와 업데이트 설치가
    영영 멈춘다 - 그래서 창을 만들 때 늘 건다. 이미 떠나기로 했으면(끝내기 · 업데이트) 막음을 무시하고 보낸다."""
    window = _function(MAIN, "createWindow")
    assert "win.webContents.on('will-prevent-unload', (event) => unsaved.onPreventUnload(event))" in window
    assert "isLeaving: () => quitConfirmed || updating," in MAIN
    handler = _function(GLUE, "onPreventUnload")
    assert handler.index("isLeaving") < handler.index("guard.check('reload')")
    assert "event.preventDefault()" in handler.split("guard.check('reload')", 1)[0], "떠나는 중이면 막음을 무시하고 보낸다"
    assert "webContents.reload()" in handler


def test_the_update_install_asks_after_the_held_check_and_before_anything_stops():
    """보류(`held`)는 아무것도 본 적 없는 사람의 첫 시도에서 나오므로 그 뒤여야 한다(그렇지 않으면 사람이 목록을 보고 확인한 뒤에 또 묻는다). run 정지 ·
    저장 · 백엔드 종료보다는 앞이다. 취소하면 아무것도 멈추지 않는다. Discard 의 정리는 마지막 셈 뒤라, 그 셈이 보류 · 취소하면 아무것도 버려지지 않는다(D492 5)."""
    body = _function(UPDATE_CORE, "installUpdate")
    held = body.index("return { held: true, work }")
    ask = body.index("await deps.confirmUnsaved()")
    stop = body.index("await deps.stopRuns(")
    again = body.index("again = await deps.busyWork()")
    finish = body.index("unsaved.finish()")
    begin = body.index("deps.beginQuit()")
    assert held < ask < stop < again < finish < begin
    assert "confirmUnsaved: () => unsaved.check('update')," in MAIN
    assert UPDATE_CORE.count("work, deferred: true }") == 2, "묻지 못했거나 사람이 남기면 설치를 미룬다"


def test_the_window_answers_over_one_guarded_pair_of_channels_and_only_to_the_question_it_was_asked():
    """창이 셸에 하는 말은 `unsaved:answer` 하나이고 보낸 쪽이 앱 문서일 때만 받는다. 답은 셸이 낸 물음의 id · 종류가 맞을 때 한 번만 받는다."""
    assert "ipcMain.handle(CHANNELS.answer, guarded((payload) => {" in GLUE
    guarded = re.search(r"const guarded = \(fn\) => \(event, payload\) => \{\n(.*?)\n  \}\n", GLUE, re.S)
    assert guarded and guarded.group(1).lstrip().startswith("if (!isAppSender(event)) throw new Error('not allowed')")
    assert "if (!entry || !KINDS.includes(payload.kind) || entry.kind !== payload.kind) return false" in GLUE
    assert "crypto.randomUUID()" in GLUE
    assert "unsaved = createUnsaved({" in MAIN and "isAppSender," in MAIN.split("unsaved = createUnsaved({", 1)[1].split("})", 1)[0]
    # 물을 곳은 최상위 앱 문서뿐이다 - 상태 창에는 지킬 작업이 없다
    assert "isAppDocument(win.webContents.getURL())" in GLUE


def test_the_preload_adds_one_small_door_and_stays_sandbox_safe():
    """샌드박스 아래의 preload 는 다른 파일을 require 하지 못한다 - electron 하나뿐이다. 내놓는 것은 응답기를 거는 `respond` 하나이고, 모르는 물음은 듣지 않으며,
    화면의 답은 평범한 자료만 간다."""
    assert re.findall(r"require\('([^']+)'\)", PRELOAD) == ["electron"]
    door = re.search(r"unsaved: \{(.*?)\n    \},", PRELOAD, re.S)
    assert door, "preload 에 unsaved 문이 없다"
    assert re.findall(r"^      (\w+):", door.group(1), re.M) == ["respond"]
    assert "const UNSAVED_KINDS = ['query', 'save', 'discard']" in PRELOAD
    assert "answer: plain(answer)" in PRELOAD
    kinds = re.search(r"const KINDS = Object\.freeze\((\[[^\]]*\])\)", GLUE)
    assert kinds and re.findall(r"'(\w+)'", kinds.group(1)) == ["query", "save", "discard"], "셸의 종류와 preload 의 종류가 같다"


def test_the_pure_core_imports_nothing_from_the_shell_and_never_logs_what_the_window_wrote():
    """코어는 electron 을 import 하지 않아 node 시험이 가짜 의존성으로 잰다. 화면이 보낸 글(팀 이름 등)은 로그에 싣지 않는다 - 개수와 고른 동작만."""
    assert not re.search(r"require\('(?!node:)[^']+'\)", CORE), "코어가 모듈을 부른다"
    logs = re.findall(r"\blog\.(?:info|warn|error)\(([^\n]*)", CORE)
    assert logs
    for call in logs:
        assert "label" not in call and not re.search(r"report\.items(?!\.length)", call), call
    assert "items: report.items.length + report.extra, action }" in CORE
