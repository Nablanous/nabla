"""범위 정책(D175, #37 §8.2) — DB 없이. 에이전트는 주인의 개인 범위와 묶인 과제만, 사람은 막히지 않는다. 지우기는 자기 후보만."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from backend.memory import policy
from backend.memory.models import Caller, MemoryDenied, ScopeNotEnabled, WriteRequest

from _optional import needs

HUMAN = Caller()
CLAUDE = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:a1"}), session_id="run:a1/n1", run_id="a1")
CODEX = Caller(kind="agent", agent_id="codex", task_ids=frozenset({"run:a1"}), session_id="run:a1/n2", run_id="a1")
STRANGER = Caller(kind="agent", agent_id="kimi", task_ids=frozenset({"run:b2"}), session_id="run:b2/n1", run_id="b2")
GROK = Caller(kind="agent", agent_id="grok-home", connection="grok-home", task_ids=frozenset({"task_" + "c" * 32}))


def _row(**kw):
    base = {"workspace_id": None, "scope": "personal", "owner_id": None, "task_id": None, "status": "inferred", "by_agent": "claude",
            "connection": None}
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture(autouse=True)
def _team_flag_off(monkeypatch):
    monkeypatch.setenv(policy.SHARED_FLAG, "0")


def test_people_write_confirmed_and_agents_write_candidates():
    assert policy.write_status(HUMAN) == "confirmed"
    assert policy.write_status(CLAUDE) == "inferred"
    assert policy.write_status(GROK) == "inferred"


def test_personal_memory_belongs_to_the_owner():
    p = policy.policy("personal")
    assert p.write_columns(CLAUDE, WriteRequest(scope="personal", body="x")) == {"owner_id": None}
    assert p.can_read(CLAUDE, _row()) and p.can_read(GROK, _row())
    # 다른 사람의 개인 기억(MP2 의 두 번째 사람을 흉내 낸다) — 에이전트는 자기 주인의 것만 본다
    assert not p.can_read(CLAUDE, _row(owner_id="usr_" + "f" * 32))
    other_owner = Caller(kind="agent", agent_id="claude", owner_id="usr_" + "f" * 32)
    assert p.can_read(other_owner, _row(owner_id="usr_" + "f" * 32)) and not p.can_read(other_owner, _row())
    with pytest.raises(MemoryDenied, match="task memory"):
        p.write_columns(CLAUDE, WriteRequest(scope="personal", body="x", task_id="run:a1"))


def test_task_memory_is_for_the_agents_bound_to_that_task(tmp_path, monkeypatch):
    import json
    from backend import tasks

    folder = tmp_path / "tasks"
    folder.mkdir()
    monkeypatch.setattr(tasks, "tasks_dir", lambda: folder)
    delegated_id = "task_" + "e" * 32
    (folder / f"{delegated_id}.json").write_text(json.dumps({
        "id": delegated_id, "status": "running", "target": {"agent_id": "codex"},
    }), encoding="utf-8")

    p = policy.policy("task")
    assert p.can_read(CODEX, _row(scope="task", task_id="run:a1"))
    assert not p.can_read(STRANGER, _row(scope="task", task_id="run:a1"))
    assert p.can_read(HUMAN, _row(scope="task", task_id="run:a1"))            # 한 사람 설치의 사람은 막히지 않는다
    assert p.write_columns(CLAUDE, WriteRequest(scope="task", body="x")) == {"task_id": "run:a1"}   # 하나에 묶였으면 그것
    with pytest.raises(MemoryDenied, match="not bound"):
        p.write_columns(STRANGER, WriteRequest(scope="task", body="x", task_id="run:a1"))
    with pytest.raises(MemoryDenied, match="task_id is required"):
        p.write_columns(HUMAN, WriteRequest(scope="task", body="x"))
    # Chat · 위임 Task 의 세션은 과제 둘 이상에 묶인다 — Inbox Task > Chat 대화 > run 순서로 하나를 주로 삼는다
    chat = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:a1", "chat:s1"}))
    assert p.write_columns(chat, WriteRequest(scope="task", body="x")) == {"task_id": "chat:s1"}
    delegated = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex",
                       task_ids=frozenset({"run:a1", "chat:s1", delegated_id}))
    assert p.write_columns(delegated, WriteRequest(scope="task", body="x")) == {"task_id": delegated_id}
    # 문서가 없는 위임 Task 는 Caller.task_ids 만으로 허용되지 않는다(fail-closed)
    missing = Caller(kind="agent", agent_id="codex", owner_agent_id="roster:codex",
                     task_ids=frozenset({"task_" + "9" * 32}))
    with pytest.raises(MemoryDenied, match="not bound"):
        p.write_columns(missing, WriteRequest(scope="task", body="x"))
    assert p.write_columns(chat, WriteRequest(scope="task", body="x", task_id="run:a1")) == {"task_id": "run:a1"}
    # 연결처럼 같은 꼴의 과제가 여럿이면 고르지 않는다
    several = Caller(kind="agent", agent_id="dot", connection="dot", task_ids=frozenset({"task_" + "1" * 32, "task_" + "2" * 32}))
    with pytest.raises(MemoryDenied, match="several tasks"):
        p.write_columns(several, WriteRequest(scope="task", body="x"))


def test_an_agent_forgets_only_its_own_candidates():
    p = policy.policy("personal")
    assert p.can_forget(CLAUDE, _row())
    assert not p.can_forget(CODEX, _row())                                     # 남이 쓴 후보
    assert not p.can_forget(CLAUDE, _row(status="confirmed"))                  # 사람이 확정한 것
    assert not p.can_forget(CLAUDE, _row(connection="grok-home"))              # 같은 이름이라도 연결이 쓴 것
    assert p.can_forget(GROK, _row(by_agent="grok-home", connection="grok-home"))
    assert p.can_forget(HUMAN, _row(status="confirmed"))
    t = policy.policy("task")
    assert not t.can_forget(STRANGER, _row(scope="task", task_id="run:a1", by_agent="kimi"))   # 읽을 수도 없다


def test_workspace_and_org_are_team_plan_and_off_in_the_oss_core():
    for scope in ("workspace", "org"):
        with pytest.raises(ScopeNotEnabled, match="Pro"):
            policy.policy(scope)
    assert policy.enabled_scopes() == ["personal", "task", "agent"]
    states = policy.scope_states()
    assert states["personal"] == states["task"] == states["agent"] == "enabled" and "Pro" in states["workspace"]


@needs("backend.memory.shared")
def test_the_team_module_says_not_yet_until_organizations_exist(monkeypatch):
    """플래그가 켜지면 Pro 모듈이 붙지만 워크스페이스 · 조직의 열쇠는 조직 저장소(`backend.tenancy_orgs`, 조직 백엔드 C3)가 만든다 — 그것이 없는 설치에서는 "아직" 이다."""
    monkeypatch.setenv(policy.SHARED_FLAG, "1")
    monkeypatch.setattr(policy, "_shared_loaded", False)
    monkeypatch.setattr(policy, "_POLICIES", dict(policy._POLICIES))
    monkeypatch.setitem(sys.modules, "backend.tenancy_orgs", None)         # 조직 저장소가 없는 설치 — import 가 ImportError 로 끝난다
    with pytest.raises(ScopeNotEnabled, match="Workspace memory is not enabled yet"):
        policy.policy("workspace")
    with pytest.raises(ScopeNotEnabled, match="Organization memory is not enabled yet"):
        policy.policy("org")
    assert policy.enabled_scopes() == ["personal", "task", "agent"]


def test_unknown_scopes_are_invalid_not_disabled():
    from backend.memory.models import MemoryInvalid

    for bad in ("project", "user", "", None):
        with pytest.raises(MemoryInvalid):
            policy.policy(bad)


def test_an_agent_with_no_bound_task_reads_no_task_rows():
    import sqlalchemy as sa

    from backend.db import memory_entries as E

    loner = Caller(kind="agent", agent_id="claude")
    assert policy.policy("task").read_clause(loner, E) is None
    clause = policy.access_clause(loner, ["task"], E)
    assert str(clause.compile(compile_kwargs={"literal_binds": True})) in {"false", "0 = 1", "1 != 1"} or clause is sa.false()
