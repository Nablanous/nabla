"""기억 열쇠(D175) — DB 없이. 열쇠가 run 보다 오래 살지 않는지(교차 검토 P0-3)와, 같은 run id 로 도는 재개가 열쇠를 잃지 않는지."""
from __future__ import annotations

import json

import httpx
import pytest

from backend.memory.keys import CLOSED_FOR, MAX_AGE, MemoryKeyClient, MemoryKeys
from backend.memory.models import MemoryInvalid


def _issue(keys, run_id="r1", epoch="e1", **kw):
    return keys.issue(run_id=run_id, agent_id=kw.pop("agent_id", "claude"), task_ids=[f"run:{run_id}"],
                      session_id=f"run:{run_id}/n", node="n", epoch=epoch, **kw)


def test_a_revoked_runner_gets_no_late_keys_but_a_resume_of_the_same_run_does():
    keys = MemoryKeys()
    first = _issue(keys)
    assert keys.context(first)["agent_id"] == "claude"
    assert keys.revoke_run("r1", epoch="e1") == 1 and keys.context(first) is None
    # 걷은 뒤에 도착한 발급(발급 중 취소된 CLI run)은 열쇠를 남기지 않는다
    assert _issue(keys) is None
    # `nabla resume` 은 같은 run id 를 새 러너(새 epoch)로 돌린다 — 그 노드는 다시 열쇠를 받는다
    resumed = _issue(keys, epoch="e2")
    assert resumed and keys.context(resumed)["epoch"] == "e2"
    # 서버의 마무리는 epoch 없이 그 run 의 열쇠를 모두 걷는다
    other = _issue(keys, run_id="r2")
    assert keys.revoke_run("r1") == 1
    assert keys.context(resumed) is None and keys.context(other) is not None


def test_keys_expire_after_their_max_age_even_if_the_revoke_never_arrives():
    now = [1000.0]
    keys = MemoryKeys(clock=lambda: now[0])
    key = _issue(keys)
    now[0] += MAX_AGE - 1
    assert keys.context(key) is not None
    now[0] += 2
    assert keys.context(key) is None
    keys.revoke_run("r1", epoch="e1")
    now[0] += CLOSED_FOR - 1
    assert _issue(keys) is None
    now[0] += 2                                    # 닫힘의 기억도 하루 뒤 잊힌다 — 기억 표가 끝없이 자라지 않는다
    assert _issue(keys) is not None


def test_the_cli_key_client_sends_the_epoch_and_says_none_when_the_server_is_away(monkeypatch):
    monkeypatch.setenv("NABLA_API_TOKEN", "t" * 32)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content), request.headers.get("authorization")))
        if request.url.path.endswith("/revoke"):
            return httpx.Response(200, json={"revoked": 2})
        return httpx.Response(200, json={"key": "k" * 20})

    client = MemoryKeyClient("http://127.0.0.1:9", transport=httpx.MockTransport(handler))
    assert client.issue(run_id="r1", agent_id="codex", task_ids=["run:r1"], session_id="s", node="n", epoch="e1") == "k" * 20
    assert client.revoke_run("r1", epoch="e1") == 2
    assert seen[1] == ("/api/memory/keys/revoke", {"run_id": "r1", "epoch": "e1"}, "Bearer " + "t" * 32)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    away = MemoryKeyClient("http://127.0.0.1:9", transport=httpx.MockTransport(down))
    assert away.issue(run_id="r1", agent_id="codex", task_ids=[], session_id=None) is None
    assert away.revoke_run("r1", epoch="e1") is None           # None 이면 러너가 다시 시도한다(0 과 다르다)


def test_the_tools_address_is_given_only_by_a_server_that_said_it_has_one():
    """서버가 도구를 HTTP 로 내놓으면 CLI 는 다리 프로세스 없이 붙는다(D853). `nabla run` 이 부른 옛 서버는 그 칸이 없어 다리로 남는다."""
    from backend.memory.keys import TOOLS_PATH, tools_url

    def client(answer):
        return MemoryKeyClient("http://127.0.0.1:9", transport=httpx.MockTransport(lambda _r: answer))

    said = {"run_id": "r1", "agent_id": "codex", "task_ids": [], "session_id": None}
    new, old, down = (client(a) for a in (httpx.Response(200, json={"key": "k" * 20, "tools": TOOLS_PATH}), httpx.Response(200, json={"key": "k" * 20}),
                                          httpx.Response(503)))
    assert tools_url(new, new.base_url) is None                                          # 아직 묻지 않았다
    assert new.issue(**said) and tools_url(new, new.base_url) == "http://127.0.0.1:9" + TOOLS_PATH
    assert old.issue(**said) and tools_url(old, old.base_url) is None and down.issue(**said) is None and tools_url(down, down.base_url) is None
    odd = client(httpx.Response(200, json={"key": "k" * 20, "tools": "https://elsewhere.example/mcp"}))
    assert odd.issue(**said) and tools_url(odd, odd.base_url) is None                    # 서버가 다른 주소를 말해도 따라가지 않는다
    # 이 서버 안의 러너는 묻지 않는다. 주소는 이 PC 의 평문 HTTP 일 때만이다 — 열쇠가 머리에 실린다
    here = MemoryKeys()
    assert tools_url(here, "http://localhost:8000/") == "http://localhost:8000" + TOOLS_PATH
    assert [tools_url(here, base) for base in ("https://127.0.0.1:8000", "http://192.168.0.7:8000", "http://nabla.example", "")] == [None] * 4


def test_the_key_store_refuses_context_that_would_not_fit_the_memory_table():
    import pytest

    from backend.memory.models import MemoryInvalid

    keys = MemoryKeys()
    for bad in ({"run_id": "r" * 65}, {"agent_id": "a b"}, {"session_id": "s" * 161}, {"task_ids": ["../x"]},
                {"owner_id": "o" * 65}):
        args = {"run_id": "r1", "agent_id": "claude", "task_ids": [], "session_id": "s", **bad}
        with pytest.raises(MemoryInvalid):
            keys.issue(**args)
    assert keys.issue(run_id="r" * 64, agent_id="claude", task_ids=[], session_id="s" * 160) is not None
    # node 는 표의 열이 아니라 메타데이터다 — 긴 중첩 노드 id 도 받는다(Codex 8차 R8-P2-1)
    assert keys.issue(run_id="r1", agent_id="claude", task_ids=[], session_id="s", node="n" * 400) is not None


def test_a_key_carries_the_project_of_its_run_and_refuses_a_malformed_one():
    """공유 범위의 묶임(D543)은 열쇠의 `project_key` 에서 나온다 — 조직의 배정은 쓸 때마다 다시 잰다. 프로젝트가 없는 열쇠는 없는 대로다."""
    store = MemoryKeys()
    key = store.issue(run_id="r1", agent_id="claude", task_ids=["run:r1"], session_id="run:r1/n", project_key="git:example/repo")
    assert store.context(key)["project_key"] == "git:example/repo"
    plain = store.issue(run_id="r2", agent_id="claude", task_ids=[], session_id=None)
    assert store.context(plain)["project_key"] is None
    with pytest.raises(MemoryInvalid):
        store.issue(run_id="r3", agent_id="claude", task_ids=[], session_id=None, project_key="line\nbreak")
    with pytest.raises(MemoryInvalid):
        store.issue(run_id="r3", agent_id="claude", task_ids=[], session_id=None, project_key=["not", "text"])


def test_a_key_carries_its_access_level_and_plan_nodes_only_read():
    """plan(읽기 전용) 노드는 기억도 읽기만 한다(2026-10-13 결정) — 매핑은 한 곳이고, 열쇠는 그 수준을 문맥에 싣는다."""
    import pytest

    from backend.memory.keys import READ_TOOLS, TOOL_NAMES, access_for_permission, tools_for
    from backend.memory.models import MemoryInvalid

    assert [access_for_permission(p) for p in ("plan", "edits", "full", None)] == ["read", "write", "write", "write"]
    assert tools_for("read") == READ_TOOLS == (
        "memory_search", "memory_read", "chat_thread", "session_info",
        "session_agents", "session_teams", "session_tasks", "session_delegate",
        "session_network_team", "session_network_send", "session_network_inbox", "session_network_status",
    ) and tools_for("write") == TOOL_NAMES
    keys = MemoryKeys()
    assert keys.context(_issue(keys))["access"] == "write"                     # 기본은 쓰기
    assert keys.context(_issue(keys, run_id="r2", access="read"))["access"] == "read"
    ws_key = _issue(keys, run_id="r4", workspace="/tmp/project-repo")
    assert keys.context(ws_key)["workspace"] == "/tmp/project-repo"
    with pytest.raises(MemoryInvalid):
        _issue(keys, run_id="r5", workspace="bad\npath")
    for bad in ("admin", "", None, 1):
        with pytest.raises(MemoryInvalid):
            _issue(keys, run_id="r3", access=bad)


def test_the_bridge_tells_its_process_when_the_key_only_reads(tmp_path, monkeypatch):
    from backend import storage
    from backend.memory.keys import ACCESS_ENV, ENV, bridge_access, bridge_server

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    write = bridge_server("k1", "http://127.0.0.1:8000")
    read = bridge_server("k2", "http://127.0.0.1:8000", access="read")
    assert ACCESS_ENV not in write["env"] and bridge_access(write) == "write" and write["env"][ENV] == "k1"
    assert read["env"][ACCESS_ENV] == "read" and bridge_access(read) == "read"
    assert bridge_access(None) == "write"
