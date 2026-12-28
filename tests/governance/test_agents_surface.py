"""에이전트를 짓는 폼의 자리 - 명령줄 · API · 제공 끝점은 components/studio/CreateAgent.jsx 에 살고 Agent Hub 가 연다(D699 - Advanced agent setup). 하네스마다의 폼(dsh 포함)은 Studio › Agents 다(D769).
Agent Hub 의 줄 · 상세는 로컬 등록과 로스터 관리만 맡는다."""
import re

from _paths import REPO_ROOT

ROOT = REPO_ROOT


def test_agent_creation_forms_live_in_components_studio_and_open_from_agent_hub():
    forbidden = ('ExternalAgentForm', 'HarnessAgentForm', 'DshAgentForm')
    for rel in ('frontend/src/features/agent-hub/connect/ConnectSettings.jsx', 'frontend/src/tabs/Agents.jsx'):
        path = ROOT / rel
        imports = re.findall(r'^import .*$', path.read_text(encoding='utf-8'), re.M)
        assert not any(name in line for line in imports for name in forbidden), path

    create_agent = (ROOT / 'frontend/src/components/studio/CreateAgent.jsx').read_text(encoding='utf-8')
    create_imports = re.findall(r'^import .*$', create_agent, re.M)
    for required in ('ExternalAgentForm', 'EndpointPanel'):
        assert any(required in line for line in create_imports), required
    # DeepSeek 카드는 폼을 들지 않는다 - Studio › Agents 의 새 에이전트로 보내고, 거기서는 다른 공급자처럼 New agent 창이 짓는다(D880)
    assert not any('Harness' in line for line in create_imports), create_imports
    hub = (ROOT / 'frontend/src/features/agent-hub/AgentHub.jsx').read_text(encoding='utf-8')
    assert re.search(r"onOpenHarness=\{[^}]*onOpenStudio\('agents', \{ kind: 'new', harness: 'dsh' \}\)", hub)
    maker = (ROOT / 'frontend/src/features/studio/HarnessPicker.jsx').read_text(encoding='utf-8')
    assert re.search(r"^import NewAgentDialog from '\.\./agent-hub/NewAgentDialog\.jsx'$", maker, re.M) and 'DshAgentForm.jsx' not in maker


def test_agent_cards_do_not_render_status_dots():
    """카드에는 옛 점 셋(installed · login · key)이 없고, 카드의 툴팁은 어느 것이든 주소를 걷는 공용 판정(`agentCard.cardTip`)을 지난다(D703 · D769)."""
    agents_tab = (ROOT / 'frontend/src/tabs/Agents.jsx').read_text(encoding='utf-8')
    assert 'StatusDots' not in agents_tab
    tips = re.findall(r'titleAttr=\{(\w+)', agents_tab)
    assert len(tips) >= 4, f'카드의 툴팁을 못 찾았다: {tips}'                      # 특화 · Del · 개인 · 로컬 Hermes
    assert set(tips) == {'cardTip'}, tips


def test_agent_hub_opens_the_creation_forms_from_its_canvas():
    """Agent Hub 캔버스는 CreateAgent(Advanced agent setup)를 열고, Studio 의 둘째 보기(`agents`)는 특화 에이전트의 도서관(`StudioAgentsView`)을 떠남 보호(`pane`) 안에 연다."""
    hub = (ROOT / 'frontend/src/features/agent-hub/AgentHub.jsx').read_text(encoding='utf-8')
    assert re.search(r"^import CreateAgent from '\.\./\.\./components/studio/CreateAgent\.jsx'$", hub, re.M)
    studio = (ROOT / 'frontend/src/components/studio/BuilderStudio.jsx').read_text(encoding='utf-8')
    assert 'CreateAgent' not in studio
    assert re.search(r"pane\('agents', \(confirmLeave\) => \(?\s*<StudioAgentsView\b", studio)
    assert re.search(r"const VIEWS = \['Workflows', 'Agents', 'Tools', 'Skills', 'Apps'\]", studio)
