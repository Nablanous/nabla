"""에이전트 상세를 열 수 있는 Playwright 스펙은 공용 `test`(`frontend/tests/nablaTest.js`)를 쓴다.

그 `test` 는 브라우저 맥락마다 에이전트의 지시 파일 읽기(`GET /api/registry/roster/{id}/instructions`, D692)를 빈 답으로 막는다 - 에이전트 상세의
System prompt 구역이 서버 인스턴스의 실제 홈에 든 CLAUDE.md · AGENTS.md 글을 화면 · 추적 · 실패 사진에 싣지 않게. 대상은 Agent Hub 로 가거나 에이전트
카드를 다루는 스펙이다 - 상세는 Studio 가 만든 에이전트 · Chat 의 고치기 단추 · 빌더의 Edit agent 에서도 열리므로(`Agents.jsx` 의 `showAgent`) 그 길을
쓰는 새 스펙은 이 낱말 검사에 걸리지 않아도 공용 `test` 를 써야 한다. 모든 스펙을 바꾸지 않는 까닭은 크기다 - 237 편을 한 번에 고치면 하드 스톱 검사
(`scripts/hard_stop_check.py`)가 읽는 증거가 상한(8 MB)을 넘어 판정을 못 한다.
"""
import re

from _paths import REPO_ROOT

SPECS = REPO_ROOT / "frontend" / "tests"
REACHES_AN_AGENT = re.compile(r"Agent Hub|agentHubTab\(|openAgents\(|openAgentHub\(|openAgentTeams\(|agent-card|data-agent-id")
DIRECT = re.compile(r"import\s*\{[^}]*\btest\b[^}]*\}\s*from\s*'@playwright/test'")


def test_a_spec_that_can_open_an_agent_detail_takes_the_shared_test():
    direct = sorted(p.name for p in SPECS.glob("*.spec.js")
                    if REACHES_AN_AGENT.search(text := p.read_text(encoding="utf-8")) and DIRECT.search(text))
    assert direct == []
