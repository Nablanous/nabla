"""공개판에 싣지 않는 선택 꾸러미(MCP 처리 코드 · Del)가 있어야 뜻이 있는 시험의 표지(D663).

    from _optional import needs

    @needs("backend.mcp")
    def test_the_apps_relay_...(...):
        from backend.mcp import app_server     # 모듈 맨 위가 아니라 시험 안에서 부른다 - 공개판에서도 그 파일이 수집된다

꾸러미가 없는 설치(공개판, `-p tests._core_alone`)에서는 이유를 단 skip 이다. 있는지는 import 하지 않고 찾기만 한다(`backend.optional_modules.present`).
이 표지는 그 기능 자체를 재는 시험에만 단다 - 코어의 길이 꾸러미 없이 넘어지는 것을 가리려고 달지 않는다(그것은 고칠 결함이다).
"""
from __future__ import annotations

import pytest

from _paths import REPO_ROOT
from backend.optional_modules import present

#: 꾸러미 → skip 이유에 쓰는 이름
_NAMES = {"backend.mcp": "MCP", "backend.task_delegation": "MCP", "backend.memory.mcp_tools": "MCP", "backend.hermes_import.mcp": "MCP",
          "backend.platform_agents": "Del", "backend.platform_api": "Del", "backend.platform_skills": "Del",
          "backend.platform_roles": "Del", "backend.platform_tools": "Del", "backend.del_quota": "Del", "backend.del_assistant": "Del",
          "backend.executor.swarm_engine": "the swarm engine", "backend.agent_kit": "the agent kit"}


def needs(*modules: str):
    missing = [name for name in modules if not present(name)]
    what = " and ".join(sorted({_NAMES.get(name, name) for name in missing}))
    return pytest.mark.skipif(bool(missing), reason=f"{what} is not in this build (open-source build, D663)")


def has(*modules: str) -> bool:
    """그 꾸러미가 모두 이 설치에 있는가 - 코어를 재는 시험 안에서 꾸러미의 몫만 갈래로 잴 때 쓴다(C2-42 의 '기대를 갈래로'). 코어의 단언은 갈래 밖에 둔다."""
    return all(present(name) for name in modules)


def open_tree() -> bool:
    """공개판의 트리인가 - 분류 매니페스트(`scripts/oss_manifest.json`, dev 전용)가 없다."""
    return not (REPO_ROOT / "scripts" / "oss_manifest.json").is_file()


def withheld(rel: str) -> bool:
    """그 저장소 경로를 공개판이 일부러 싣지 않았는가 - 공개판의 트리이고 그 파일이 없다. dev 트리에서 빠진 파일은 결함이라 이것으로 가리지 않는다
    (dev 에서는 언제나 거짓이다)."""
    return open_tree() and not (REPO_ROOT / rel).exists()


# ── 주인의 답을 기다리는 동안 고른 기본값(D663 OSS-C) ──────────────────────
# 둘 다 공개판에서만 skip 이다 - dev 트리(씨앗과 팀 모듈이 있다)에서는 그대로 돈다. 주인이 다른 길을 고르면 이 표지를 지우는 것으로 되돌린다.

def seed_roster_present() -> bool:
    """저장소에 기본 로스터 씨앗(`registry/roster/*.json`)이 있는가. Q-54 (A) 가 씨앗 로스터와 그 영혼(`registry/souls/*.md`)을 공개판에서 뺀다 -
    공개판의 `registry/roster/` 에는 자리표시(`.gitkeep`)뿐이다."""
    return any((REPO_ROOT / "registry" / "roster").glob("*.json"))


#: 씨앗 에이전트(`claude` · `codex` · `cursor` …)와 그 영혼을 읽거나 저장소의 `registry/` 를 복사해 그것으로 도는 시험. 씨앗의 글을 시험 픽스처로
#: 공개판에 옮기지 않는다(Q-54 를 좁히는 일이라 주인의 답이 먼저다).
needs_seed_roster = pytest.mark.skipif(not seed_roster_present(),
                                       reason="the seed roster is withheld from the open-source build (Q-54 (A), D663)")

#: 로컬 DB 인덱스가 서야 뜻이 있는 시험. `backend/db.py` 는 테넌시가 없으면 인덱스를 묶을 워크스페이스가 없어 `WorkspaceBindingError` 로 닫히게 짜여
#: 있다(db 하드 스톱 경로라 이 결정이 바꾸지 않는다) - 공개판에서 인덱스는 닫힌 기능이다. 파일 모드로 내려가는 몫을 재는 시험에는 달지 않는다.
needs_index_workspace = pytest.mark.skipif(not present("backend.tenancy"),
                                           reason="the local DB index is closed in the open-source build: there is no workspace to bind it to (D663)")
