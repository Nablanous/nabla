"""Settings 칸(D670)의 순수 판정 - `frontend/src/components/settings/sections.js` 와 런타임이 청하는 자리의 받는 쪽(`engineChat.js` 의 `readOpenMessage` -
네이티브 호스트의 `openPlace` 가 이것으로 다시 거른다, D685 M3)을 node 로 불러 잰다.

- 절 id 는 닫힌 목록이고 포크 계약 6절의 목록과 같은 값 · 같은 차례다(엔진의 `readNablaOpenMessage` 가 같은 목록으로 거른다).
- 엔진 페이지 목록은 백엔드 `chat_engine.SETTINGS_PAGES`(= 엔진의 `NABLA_SETTINGS_PAGES`)와 같다.
- 여는 길(⌘K · 해시 · 셸의 문 · `nabla:open`)은 모르는 절을 열지 않고, 별칭 `members` 는 Account 절이다(D674 - 옛 조직 창은 걷었다).
- `nabla:open` 은 닫힌 자리 목록과 그 자리의 칸 하나만 받고, 다른 열쇠 · 다른 자리의 칸 · 목록 밖의 값은 글을 통째로 버린다.

화면 연결은 Playwright(`frontend/tests/settings-pane.spec.js`)가 잰다.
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
from backend import chat_engine

SECTIONS = REPO_ROOT / "frontend" / "src" / "components" / "settings" / "sections.js"
CHAT = REPO_ROOT / "frontend" / "src" / "features" / "engine-chat" / "engineChat.js"

CONTRACT_SECTIONS = ["account", "appearance", "notifications", "privacy", "chat", "voice", "new-threads", "diffs", "projects-git", "scheduled-prompts", "shortcuts",
                     "connect-apps", "approvals", "spend", "api-keys", "agent-access", "memory", "power", "browser", "computer-use", "connect", "maintenance", "about"]

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const s = await import(pathToFileURL(process.argv[2]).href)
const c = await import(pathToFileURL(process.argv[3]).href)
const ids = s.SECTION_IDS
const read = (data) => c.readOpenMessage(data, ids)
const nullProto = Object.assign(Object.create(null), { type: 'nabla:open', place: 'usage' })
const out = {
  ids,
  pages: s.ENGINE_PAGES,
  sectionPages: Object.fromEntries(s.SETTINGS_SECTIONS.filter((x) => x.engine).map((x) => [x.id, x.engine])),
  engineOnly: s.SETTINGS_SECTIONS.filter((x) => x.engineOnly).map((x) => x.id),
  groups: s.groupedSections(s.visibleSections({ engine: true })).map((g) => [g.label, g.sections.map((x) => x.id)]),
  noEngine: s.visibleSections({ engine: false }).map((x) => x.id),
  groupsNoEngine: s.groupedSections(s.visibleSections({ engine: false })).map((g) => [g.label, g.sections.map((x) => x.id)]),
  groupsNoEngineNoMcp: s.groupedSections(s.visibleSections({ engine: false, mcp: false })).map((g) => [g.label, g.sections.map((x) => x.id)]),
  groupsMember: s.groupedSections(s.visibleSections({ member: true, engine: false })).map((g) => [g.label, g.sections.map((x) => x.id)]),
  member: s.visibleSections({ member: true, engine: true }).map((x) => x.id),
  noMcp: s.visibleSections({ engine: true, mcp: false }).map((x) => x.id),
  paletteNoMcp: s.paletteSectionItems({ engine: true, mcp: false }).map((x) => x.section),
  engineShown: [
    s.engineShown({ phase: 'idle' }), s.engineShown({ phase: 'loading' }), s.engineShown({ phase: 'ready', configured: true }),
    s.engineShown({ phase: 'ready', configured: false }), s.engineShown({ phase: 'failed' }), s.engineShown({ phase: 'failed', configured: true }),
    s.engineShown({ account: true, phase: 'loading' }), s.engineShown({ account: true, phase: 'ready', configured: true }),
    s.engineShown({ member: true, phase: 'ready', configured: true }), s.engineShown({ phase: 'ready', configured: 'yes' }),
  ],
  targets: [undefined, null, '', 'memory', 'spend', 'members', 'about', 'Memory', 'settings', 'providers', 42].map((v) => s.settingsTarget(v)),
  pick: [s.pickSection('diffs', 'about', s.visibleSections({ engine: true })), s.pickSection('diffs', 'about', s.visibleSections({ engine: false })),
         s.pickSection(null, 'memory', s.visibleSections({ engine: false })), s.pickSection(null, null, s.visibleSections({ member: true }))],
  hash: ['#settings', '#settings/', '#settings/memory', '#settings/new-threads', '#settings/members', '#settings/Memory', '#workspace/x', '', null,
         '#settings/memory/x'].map((h) => s.settingsHashSection(h)),
  palette: s.paletteSectionItems({ engine: false }).map((x) => [x.id, x.label]),
  paletteMember: s.paletteSectionItems({ member: true }).map((x) => x.section),
  accepted: [
    read({ type: 'nabla:open', place: 'settings' }),
    read({ type: 'nabla:open', place: 'settings', section: 'new-threads' }),
    read({ type: 'nabla:open', place: 'agents' }),
    read({ type: 'nabla:open', place: 'agents', agentId: 'code_reviewer' }),
    read({ type: 'nabla:open', place: 'usage' }),
    read({ type: 'nabla:open', place: 'routines' }),
    read({ type: 'nabla:open', place: 'runs' }),
    read({ type: 'nabla:open', place: 'runs', runId: 'run_20261223-a1' }),
    read({ type: 'nabla:open', place: 'studio' }),
    read({ type: 'nabla:open', place: 'studio', teamId: 'bracket_flow' }),
    read({ type: 'nabla:open', place: 'teams', teamId: '브래킷-팀' }),
    read({ type: 'nabla:open', place: 'workspace' }),
    read({ type: 'nabla:open', place: 'workspace', action: 'create-project' }),
    read(nullProto),
    ...['new', 'local', 'url', 'github'].map((source) => read({ type: 'nabla:open', place: 'workspace', action: 'create-project', source })),
  ],
  refused: [
    null, 'nabla:open', [], { type: 'nabla:open' }, { type: 'nabla:view', place: 'settings' }, { type: 'nabla:open', place: 'billing' },
    { type: 'nabla:open', place: 'settings', section: 'members' }, { type: 'nabla:open', place: 'settings', section: 'providers' },
    { type: 'nabla:open', place: 'settings', section: 'Memory' }, { type: 'nabla:open', place: 'settings', section: 3 },
    { type: 'nabla:open', place: 'settings', agentId: 'x' }, { type: 'nabla:open', place: 'usage', section: 'about' },
    { type: 'nabla:open', place: 'routines', section: 'about' }, { type: 'nabla:open', place: 'studio', section: 'about' },
    { type: 'nabla:open', place: 'agents', agentId: 'Code' }, { type: 'nabla:open', place: 'agents', agentId: 'a'.repeat(33) },
    { type: 'nabla:open', place: 'agents', agentId: '../x' }, { type: 'nabla:open', place: 'teams', teamId: '../x' },
    { type: 'nabla:open', place: 'runs', runId: '../run' }, { type: 'nabla:open', place: 'runs', teamId: 'x' },
    { type: 'nabla:open', place: 'studio', teamId: '' }, { type: 'nabla:open', place: 'agents', teamId: 'x' }, { type: 'nabla:open', place: 'workspace', action: 'delete-project' },
    { type: 'nabla:open', place: 'workspace', action: 'create-project', url: 'http://x' }, { type: 'nabla:open', place: 'settings', extra: 1 },
    { type: 'nabla:open', place: 'workspace', section: 'about' }, { type: 'nabla:open', place: 'toString' },
    { type: 'nabla:open', place: '__proto__' }, new Date(),
    { type: 'nabla:open', place: 'workspace', source: 'local' }, { type: 'nabla:open', place: 'workspace', action: 'create-project', source: 'gitlab' },
    { type: 'nabla:open', place: 'workspace', action: 'create-project', source: 'GitHub' }, { type: 'nabla:open', place: 'workspace', action: 'create-project', source: 7 },
    { type: 'nabla:open', place: 'workspace', action: 'create-project', source: null }, { type: 'nabla:open', place: 'settings', source: 'local' },
    { type: 'nabla:open', place: 'workspace', action: 'delete-project', source: 'local' },
    { type: 'nabla:open', place: 'workspace', action: 'create-project', source: 'local', extra: 1 },
  ].map(read),
}
console.log(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    runner = tmp_path_factory.mktemp("settings-pane") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(SECTIONS), str(CHAT)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_section_ids_are_the_contracts_in_order(result):
    assert result["ids"] == CONTRACT_SECTIONS


def test_the_engine_pages_match_the_backend_list_and_each_section_frames_its_page(result):
    assert result["pages"] == list(chat_engine.SETTINGS_PAGES)
    assert result["sectionPages"] == {"notifications": "notifications", "chat": "chat", "voice": "voice", "new-threads": "threads", "diffs": "diffs",
                                      "projects-git": "projects-git", "scheduled-prompts": "scheduled", "shortcuts": "keybindings",
                                      "browser": "browser", "computer-use": "computer-use", "connect": "connections", "maintenance": "maintenance", "about": "licenses"}
    assert set(result["sectionPages"].values()) <= set(result["pages"])


def test_the_groups_and_the_chat_group_only_with_an_engine(result):
    assert result["groups"] == [
        [None, ["account", "appearance", "notifications", "privacy"]],
        ["Chat", ["chat", "voice", "new-threads", "diffs", "projects-git", "scheduled-prompts", "shortcuts"]],
        ["Agents and safety", ["connect-apps", "approvals", "spend", "api-keys", "agent-access", "memory"]],
        ["This computer", ["power", "browser", "computer-use", "connect", "maintenance", "about"]],
    ]
    assert result["engineOnly"] == ["chat", "voice", "new-threads", "diffs", "projects-git", "scheduled-prompts", "computer-use"]
    assert result["noEngine"] == [s for s in CONTRACT_SECTIONS if s not in result["engineOnly"]]   # Shortcuts 는 Nabla 의 목록으로 남는다
    assert result["member"] == ["account", "appearance", "memory", "about"]


def test_without_an_engine_shortcuts_joins_the_first_group_and_no_chat_label_shows(result):
    """플랫폼 N7 - 엔진이 없는 판(공개판 · 엔진을 갖추지 않은 설치)에는 Chat 묶음에 Shortcuts 하나만 남는다. 그때 `Chat` 이름표가 서지 않고 Shortcuts 는
    이름표 없는 첫 묶음의 Privacy 바로 뒤다. 엔진이 있으면 Shortcuts 는 Chat 묶음의 끝 그대로다(위 시험)."""
    assert result["groupsNoEngine"] == [
        [None, ["account", "appearance", "notifications", "privacy", "shortcuts"]],
        ["Agents and safety", ["connect-apps", "approvals", "spend", "api-keys", "agent-access", "memory"]],
        ["This computer", ["power", "browser", "connect", "maintenance", "about"]],
    ]
    assert result["groupsNoEngineNoMcp"][0] == [None, ["account", "appearance", "notifications", "privacy", "shortcuts"]]
    assert all(label != "Chat" for label, _ in result["groupsNoEngine"] + result["groupsNoEngineNoMcp"])
    assert result["groupsMember"] == [[None, ["account", "appearance"]], ["Agents and safety", ["memory"]], ["This computer", ["about"]]]


def test_ways_in_open_only_known_sections_and_members_is_the_account_section(result):
    """D674 - 별칭 `members` 는 옛 조직 창이 아니라 Account 절(그 절의 People on this computer)이다."""
    assert result["targets"] == [{"section": None}, {"section": None}, {"section": None}, {"section": "memory"}, {"section": "spend"},
                                 {"section": "account"}, {"section": "about"}, None, None, None, None]
    assert result["pick"] == ["diffs", "about", "memory", "account"]
    assert result["hash"] == ["", None, "memory", "new-threads", "members", None, None, None, None, None]   # 별칭 members 도 해시로 연다(Account 절)
    assert ["settings:api-keys", "Settings: API keys"] in result["palette"]
    assert not any(item[0] == "settings:chat" for item in result["palette"])
    assert result["paletteMember"] == ["account", "appearance", "memory", "about"]


def test_nabla_open_reads_exactly_the_closed_shape(result):
    assert result["accepted"] == [
        {"place": "settings"}, {"place": "settings", "section": "new-threads"}, {"place": "agents"}, {"place": "agents", "agentId": "code_reviewer"},
        {"place": "usage"}, {"place": "routines"}, {"place": "runs"}, {"place": "runs", "runId": "run_20261223-a1"}, {"place": "studio"}, {"place": "studio", "teamId": "bracket_flow"},
        {"place": "teams", "teamId": "브래킷-팀"}, {"place": "workspace"}, {"place": "workspace", "action": "create-project"}, {"place": "usage"},
        # D697 - 엔진 작성창의 Sources 줄은 그 길(`source`)을 `create-project` 와만 싣는다
        *({"place": "workspace", "action": "create-project", "source": source} for source in ("new", "local", "url", "github")),
    ]
    assert result["refused"] == [None] * len(result["refused"])


def test_the_open_build_without_mcp_loses_only_the_connect_apps_section(result):
    """D670(세 번째 독립 검토 3) - MCP 꾸러미가 없는 판(공개판)에도 Agent access 절이 칸과 ⌘K 에 선다. 그 절의 연결 열쇠 · 에이전트 신원은 Chat 엔진을 둔
    공개판 주인이 연결을 보고 거둘 유일한 자리다. MCP 몫(개인 에이전트 깨우기 · 원격 MCP)만 절 안에서 숨는다(`test_the_agent_access_section_hides_only_the_mcp_parts`)."""
    assert "agent-access" in result["noMcp"] and "agent-access" in result["paletteNoMcp"]
    assert result["noMcp"] == result["paletteNoMcp"] == [s for s in CONTRACT_SECTIONS if s != "connect-apps"]


PANE = REPO_ROOT / "frontend" / "src" / "components" / "settings" / "SettingsPane.jsx"


def _agent_access_body() -> str:
    text = PANE.read_text(encoding="utf-8")
    start = text.index("function AgentAccessSection(")
    return text[start:text.index("\nfunction ", start)]


def test_the_agent_access_section_hides_only_the_mcp_parts():
    """연결 열쇠는 늘 서고 에이전트 신원은 계정 세션만 빼며, MCP 몫 둘(깨우기 · 원격 MCP)만 `mcp` 빗장 뒤에 있다."""
    body = _agent_access_body()
    lines = [line.strip() for line in body.splitlines() if "<" in line and "/>" in line]
    for opening in ("<ConnectionKeys askConfirm={askConfirm} ", "{!account && <AgentIdentities ",
                    "{!account && mcp && <WakeSettings askConfirm={askConfirm} ", "{mcp && <ConnectSettings parts={['remote']} "):
        assert any(line.startswith(opening) for line in lines), opening


_IMPORT = re.compile(
    r"""(?:(?:^|;)\s*(?:import|export)\s+(?:[^'"`;]*?\s+from\s+)?|import\s*\((?:\s|/\*[\s\S]*?\*/|//[^\n]*\n)*)(['"`])(\.{1,2}/[^'"`${}]+)\1""",
    re.M,
)


def _iter_relative_imports(source: str) -> list[str]:
    return [m.group(2) for m in _IMPORT.finditer(source)]


def test_relative_import_scanner_handles_dynamic_templates_and_comments():
    sample = "\n".join([
        "import A from './a.jsx'",
        "export { B } from \"../b.js\"",
        "const C = () => import('./c.jsx')",
        "const D = () => import(/* chunk */ './d.jsx')",
        "const E = () => import(\n  // comment\n  `./e.jsx`\n)",
        "const F = (x) => import(`./${x}.jsx`)",
    ])
    assert _iter_relative_imports(sample) == ["./a.jsx", "../b.js", "./c.jsx", "./d.jsx", "./e.jsx"]


def _resolve(base, spec):
    target = (base.parent / spec).resolve()
    for found in (target, Path(str(target) + ".js"), Path(str(target) + ".jsx"), target / "index.js", target / "index.jsx"):
        if found.is_file():
            return found
    return None


def test_nothing_the_open_build_withholds_is_imported_by_the_settings_pane():
    """Agent access 가 공개판에 서므로 Settings 칸이 정적으로 부르는 모든 파일(그 아래까지)이 공개판에 실려야 한다 - 매니페스트(`scripts/oss_manifest.json`)가
    `open` 으로 분류한다. 빠지는 파일(pro · private · dev_only)을 부르면 공개판의 빌드가 깨진다. 매니페스트와 그 읽개는 dev 트리에만 있다 - 공개판에서는 건너뛴다."""
    if not (REPO_ROOT / "scripts" / "export_oss.py").is_file():
        pytest.skip("the export manifest lives only in the dev tree")
    from scripts.export_oss import Manifest

    manifest = Manifest.load(REPO_ROOT / "scripts" / "oss_manifest.json")
    seen, todo = set(), [PANE.resolve()]
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        seen.add(path)
        if path.suffix in (".js", ".jsx"):
            todo += [found for spec in _iter_relative_imports(path.read_text(encoding="utf-8")) if (found := _resolve(path, spec)) is not None]
    names = {"ConnectionKeys.jsx", "AgentIdentities.jsx", "WakeSettings.jsx", "ConnectSettings.jsx"}
    assert names <= {path.name for path in seen}                          # 절의 네 부분이 닫힌 셈 안에 든다
    withheld = {}
    for path in seen:
        rel = path.relative_to(REPO_ROOT.resolve()).as_posix()
        rule = manifest.rule_for(rel)
        if rule is None or rule.cls != "open":
            withheld[rel] = rule.cls if rule else None
    assert len(seen) > 50 and withheld == {}


def test_engine_parts_show_while_unknown_and_never_for_account_sessions_or_a_failed_read(result):
    """계정 세션(공유 모드의 동료)과 멤버 앱에는 엔진 상태 길이 닫혀 있다(HOST) - Chat 묶음 · 엔진 틀이 없다. 모르는 동안만 있다고 본다."""
    assert result["engineShown"] == [True, True, True, False, False, False, False, False, False, False]


def test_app_marks_hidden_tab_panes_and_studio_inert_while_settings_is_open():
    """Settings 칸이 본문을 덮은 동안 숨겨진 탭 본문과 Studio 래퍼에 `inert` 를 걸어 키보드 포커스가 가려진 컨트롤로 새지 않게 한다(레일 · Settings 는 그대로)."""
    app_src = (REPO_ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    pane_start = app_src.index("const pane = (id, el) => {")
    pane_end = app_src.index("return (", pane_start)
    pane_src = app_src[pane_start:pane_end]
    assert "inert={!!settings}" in pane_src
    studio_line = next(line for line in app_src.splitlines() if "{studio && <div " in line)
    assert "inert={!!settings}" in studio_line
    rail_start = app_src.index("<Rail ")
    rail_end = app_src.index("</Rail>", rail_start)
    assert "inert" not in app_src[rail_start:rail_end]
