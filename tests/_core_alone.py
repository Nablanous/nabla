"""공개(OSS)판 흉내 - 팀 모듈 · MCP · Del 이 없는 설치에서 코어 시험을 돌리는 pytest 플러그인(tests.yml 의 `core-alone` 잡, 리팩터 A1).

    python -m pytest -q -p tests._core_alone <코어 시험 …>

플러그인이 읽히는 순간(conftest · 시험 모듈 · `backend` 의 어느 것보다 먼저다 - `-p` 는 설정을 읽을 때 부른다) 공개판에서 빠지는 팀 모듈(목록은 아래 `BLOCKED` 가 정본이다)을
`sys.modules` 에 None 으로 박아 import 를 막는다. 그 뒤로 그 모듈을 부르는 import 는 파일을 지운 공개판과 같이 그 이름을 단 `ModuleNotFoundError` 로 끝난다 -
`owner_identity` 는 한 사람 기본값으로, 테넌시를 부르는 코어(`db` · `main` · `cli`)는 테넌시가 없는 설치로 돈다. 이미 읽힌 모듈이 있으면 흉내가 성립하지 않으니 멈춘다.

비공개 모듈 전체는 `scripts/check_import_boundaries.py` 의 `PY_PRIVATE` 가 정본이고, 그 가운데 `BLOCKED` 에 들지 않은 것은 이 잡의 범위가 아니다 -
코어가 아직 정적으로 부르는 간선은 `scripts/import_boundary_allowlist.txt` 가 적는다.
"""
from __future__ import annotations

import sys

#: 공개판에서 빠지는 팀 모듈 - 사람 파일 · 사람 관리 라우트 · 접속 표시(LP2) · 라이선스 판정(D548) · Nabla 계정 로그인(D664)과 조직 · 워크스페이스 · 로컬 owner(MP1) ·
#: 공유 기억(Pro), 그리고 공개판에 싣지 않는 선택 꾸러미(D663) - MCP 처리 코드(`backend.mcp` 를 막으면 그 아래 모듈도 다 막힌다)와 Del 모듈(F5), 우리만의 기술(D801). 선택 꾸러미의
#: 목록은 `scripts/check_import_boundaries.py` 의 `PY_OPTIONAL` 과 같다(tests/governance/test_core_alone_job.py 가 잰다)
BLOCKED = ("backend.people", "backend.people_api", "backend.presence", "backend.tenancy_license", "backend.tenancy_account", "backend.tenancy",
           "backend.tenancy_api",
           "backend.memory.shared", "backend.google_oidc",
           "backend.mcp", "backend.mcp_oauth", "backend.mcp_oauth_api", "backend.mcp_oauth_consent", "backend.pc_home_door",
           "backend.task_delegation", "backend.memory.mcp_tools", "backend.hermes_import.mcp",
           "backend.platform_agents", "backend.platform_api", "backend.platform_candidates", "backend.platform_drafts", "backend.platform_edit",
           "backend.platform_roles", "backend.platform_skills", "backend.platform_tools",
           "backend.del_assistant", "backend.del_mock", "backend.del_quota", "backend.del_relay", "backend.del_relay_token",
           "backend.selection", "backend.selection_build", "backend.expertise", "backend.toolsmith", "backend.evaluation",
           "backend.swarm_ledger", "backend.swarm_plan", "backend.swarm_launch", "backend.swarm_git", "backend.swarm_room", "backend.executor.swarm_codex",
           "backend.executor.swarm_engine", "backend.executor.swarm_folders", "backend.executor.swarm_record", "backend.executor.swarm_resume", "backend.executor.swarm_seats", "backend.agent_kit",
           "backend.agent_practices", "backend.installed_skills",
           "backend.insights_api", "backend.report_triage", "backend.connect_relay.insights_admin",
           "backend.labs", "backend.labs_api", "backend.labs_service")

_loaded = sorted(name for name in BLOCKED if sys.modules.get(name) is not None)
if _loaded:
    raise RuntimeError(f"tests._core_alone must load before these modules: {', '.join(_loaded)}")
for _name in BLOCKED:
    sys.modules[_name] = None


def pytest_report_header(config):
    return "core alone: the team, MCP and Del modules are blocked (" + ", ".join(BLOCKED) + ")"
