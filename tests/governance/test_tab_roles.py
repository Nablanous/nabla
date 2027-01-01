"""Agent Teams(옛 Team 탭)는 저장본 관리만 맡고 Studio만 편집기를 소유한다 — WP02(D224)부터 그 화면은 Agent Hub 의 구역이다."""
import re

from _paths import REPO_ROOT

ROOT = REPO_ROOT
APP = ROOT / 'frontend/src/App.jsx'
TEAM = ROOT / 'frontend/src/tabs/Team.jsx'
TEAM_DETAIL = ROOT / 'frontend/src/components/team/TeamDetail.jsx'
AGENT_HUB = ROOT / 'frontend/src/features/agent-hub/AgentHub.jsx'


def _tab_blocks(app: str) -> str:
    """TABS_NABLA · TABS_CHAT_VIEWS · TABS_STUDIO_VIEWS · TABS_AUX 배열의 본문(D660 - Inbox · Tasks 가 레일을 떠나 Chat 의 엔진 보기
    배열에 든다, D698 - Skills 가 레일을 떠나 Studio 의 보기 배열에 든다)."""
    out = []
    for name in ('TABS_NABLA', 'TABS_CHAT_VIEWS', 'TABS_STUDIO_VIEWS', 'TABS_AUX'):
        i = app.index(f'const {name} = [')
        out.append(app[i:app.index('\n]', i)])
    return '\n'.join(out)


def _tab_ids(app: str, name: str) -> list[str]:
    i = app.index(f'const {name} = [')
    return re.findall(r"\{\s*id:\s*'([^']+)'", app[i:app.index('\n]', i)])


def test_inbox_tasks_and_skills_leave_the_rail_but_stay_tabs():
    """레일의 주 탭은 넷이다(D698). Inbox · Tasks 는 레일 밖의 `TABS_CHAT_VIEWS` 에 들고(D660 6 - 엔진 사이드바의 줄이 연다), Skills 는 `TABS_STUDIO_VIEWS` 에 든다(D698 -
    주인의 앱에서는 Studio 의 Skills 보기를 연다). 두 배열은 `TABS` 에 들어 goSidebar · 팔레트 · 깊은 연결이 그대로 찾는다 - `TABS` 에서 빠지면 `goSidebar` 의 거름이
    Open Inbox · 팔레트 · Open in Tasks · ⌘K 의 Skills 를 조용히 버린다. 멤버의 레일은 Tasks 와 Skills 를 그대로 갖는다(D698 D6)."""
    app = APP.read_text(encoding='utf-8')
    assert _tab_ids(app, 'TABS_NABLA') == ['chat', 'project', 'agents', 'automations']
    assert _tab_ids(app, 'TABS_CHAT_VIEWS') == ['inbox', 'tasks']
    assert _tab_ids(app, 'TABS_STUDIO_VIEWS') == ['skills']
    tabs = re.search(r'^const TABS = (.+)$', app, re.M)
    assert tabs and all(name in tabs.group(1) for name in ('TABS_NABLA', 'TABS_CHAT_VIEWS', 'TABS_STUDIO_VIEWS', 'TABS_AUX')), tabs and tabs.group(1)
    assert "MEMBER_TABS.map((id) => (id === 'tasks' ? MEMBER_TASKS_TAB : id === 'skills' ? MEMBER_SKILLS_TAB" in app
    assert "if (!member && id === 'skills') { openStudio('skills'); return }" in app
    assert '<Rail tabs={member ? MEMBER_RAIL : TABS_NABLA}' in app


def test_workspace_is_the_one_end_tab_drawn_below_routines_in_nav():
    """Workspace 는 배열의 자리(둘째)와 id 를 그대로 둔 채 `end: true` 하나로 레일 위 주 탭 nav 의 맨 끝(Routines 바로 아래)에 그려진다 -
    팔레트의 Go to 차례는 배열 순서라 바뀌지 않는다. 레일은 `end` 로만 가르고 탭 id 를 적지 않으며, 아래 묶음(RailFooter)에는 끝 탭을 넘기지 않는다.
    Settings 칸이 열린 동안은 본문 아래 탭(Chat 등)이 레일에서 활성으로 켜지지 않는다."""
    app = APP.read_text(encoding='utf-8')
    i = app.index('const TABS_NABLA = [')
    block = app[i:app.index('\n]', i)]
    ends = re.findall(r"\{\s*id:\s*'([^']+)'[^\n]*\bend: true\b", block)
    assert ends == ['project'], ends
    assert "{ id: 'project', label: 'Workspace', icon: IconBuilding, end: true," in block
    non_ends = [tid for tid in _tab_ids(app, 'TABS_NABLA') if tid not in ends]
    assert non_ends[-1] == 'automations', non_ends
    rail = (ROOT / 'frontend/src/components/app/Rail.jsx').read_text(encoding='utf-8')
    nav_start = rail.index('<nav ')
    nav_end = rail.index('</nav>', nav_start)
    nav_body = rail[nav_start:nav_end]
    first = nav_body.index('list.filter((t) => !t.end).map(tabItem)')
    second = nav_body.index('list.filter((t) => t.end).map(tabItem)')
    assert first < second, (first, second)
    assert 'list.filter((t) => t.end)' not in rail[nav_end:], '끝 탭이 아래 묶음으로 새지 않는다'
    assert not re.search(r"'(chat|project|agents|skills|automations)'", rail), '레일이 탭 id 를 적었다'
    footer = (ROOT / 'frontend/src/components/app/RailFooter.jsx').read_text(encoding='utf-8')
    usage, account = footer.index('<SidebarUsage '), footer.index('<AccountSlot ')
    assert usage < account and 'endItems' not in footer, (usage, account)
    assert 'current={settings ? null : tab}' in app
    assert 'tab={settings ? null : tab}' in app and 'settingsOpen={!!settings}' in app


def test_team_tab_imports_no_canvas_editor():
    """Agent Teams 구역과 그것을 담는 Agent Hub 는 캔버스 편집기를 import 하지 않는다 — 그래프의 모양(노드 더하기 · 옮기기 · 잇기)과
    노드의 설정 칸(NodeEditor)은 Builder Studio 의 몫이다. 상세의 그림에는 모양을 바꾸는 콜백이 없다."""
    files = [TEAM, *sorted((ROOT / 'frontend/src/components/team').glob('*.jsx')),
             *sorted((ROOT / 'frontend/src/features/agent-hub').glob('*.jsx'))]
    assert TEAM_DETAIL in files and AGENT_HUB in files, files
    forbidden = ('StructureEditor', "/Inspector.jsx'", 'NodeEditor', 'EdgeEditor', 'StructurePanel', 'AddBlockMenu', 'MultiSelectPanel', 'BuilderStudio')
    for path in files:
        imports = re.findall(r'^import .*$', path.read_text(encoding='utf-8'), re.M)
        assert not any(name in line for line in imports for name in forbidden), path
    detail = TEAM_DETAIL.read_text(encoding='utf-8')
    assert 'const document = await api.structure(id)' in detail
    assert 'structure: document' in detail
    # 저장된 팀은 캔버스가 아니라 그림 둘(동적 팀 · 워크플로, D769)로 선다 - 그림에는 모양을 바꾸는 콜백이 없다
    pictures = re.findall(r'<(?:LeadShape|FlowShape)\b.*?/>', detail, re.S)
    assert len(pictures) == 2 and '<ExecutionView' not in detail, pictures
    shaping = ('onConnect', 'onMove', 'onDeleteNodes', 'onDuplicateNodes', 'onCopyNodes', 'onBoxSelect', 'onToggleNode', 'onAddFrom', 'onAddNode')
    assert not [name for name in shaping for picture in pictures if f'{name}=' in picture], pictures


def test_builder_studio_is_a_surface_and_team_lives_in_agent_hub():
    """Studio 는 탭이 아닌 표면이고, 옛 Team 탭은 Agent Hub(id `agents` 그대로)의 Agent Teams 구역이다 — `org` · `memory` 는 탭 배열에 없다."""
    app = APP.read_text(encoding='utf-8')
    tabs = _tab_blocks(app)
    assert "id: 'agents', label: 'Agent Hub'" in tabs
    assert "id: 'org'" not in tabs and "id: 'memory'" not in tabs, tabs
    assert "id: 'studio'" not in app
    assert 'const [studio, setStudio] = useState(null)' in app
    hub = AGENT_HUB.read_text(encoding='utf-8')
    assert re.search(r"^import Team(?:,\s*\{[^}]+\})? from '\.\./\.\./tabs/Team\.jsx'$", hub, re.M), 'AgentHub 가 Team 를 import 하지 않는다'
    assert re.search(r'<Team\b', hub), 'AgentHub 가 Team 를 그리지 않는다'
