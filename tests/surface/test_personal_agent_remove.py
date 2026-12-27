"""Personal agent 지우기(D634) - `DELETE /api/personal-agents/{id}` · `nabla personal remove` · `reports.remove_agent`.

잠그는 것:

1. 등록(에이전트 문서)이 지워지고 그 personal 연결이 철회된다. 받은 보고 · 메모는 그대로이고 Inbox 의 목록 · 보고 읽기가 깨지지 않으며(이름은 화면이 id 로
   폴백한다), 위임은 시작하지 않는다. 개요에서 사라지고 같은 연결은 다시 쓰지 못한다. 감사에 한 줄이 남는다.
2. 지운 에이전트의 id 를 다른 연결의 새 에이전트가 다시 써도 옛 보고의 메모가 `get_updates` 로 넘어가지 않고 옛 보고에 답할 수 없다(보고는 연결로도 묶인다).
3. 손으로 고친 파일이 다른 종류의 연결이나 다른 에이전트도 묶은 연결을 가리키면 철회하지 않고 문서만 지운다.
4. 없는 id 는 404, 틀린 id 는 값을 되비추지 않는 400, 읽을 수 없는 파일은 409 다. 고정 클라우드 서비스(Grok Bot · dot · Muse)의 연결에 묶인 에이전트는
   REST 와 CLI 모두 409 로 거절하고 문서 · 연결을 그대로 둔다(PR #531 검토 P1 - 화면만이 아니라 서버의 사실이다).
5. 사람의 문이다 - 연결 열쇠로는 못 부른다. CLI 짝이 같은 함수를 부르고 한 줄로 말한다.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, audit, cli, connection_keys, reports, tasks
from backend.main import RunManager, create_app
from _paths import REPO_ROOT

T0 = datetime(2026, 11, 13, 9, 0, 0, tzinfo=timezone.utc)
CONN, AGENT = "hermes-jason", "jason"
DUTY = {"id": "daily", "title": "Daily summary", "instructions": "Summarize the day.", "cadence": "P1D"}


def human() -> dict:
    """사람이 하는 일의 자격 - 전역 토큰(conftest 가 환경에 두는 시험용 가짜)."""
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """registry 사본 · tmp 뿌리 · mock - run 은 하나도 뜨지 않는다(시작을 가로챈다)."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setattr(RunManager, "start", lambda self, *a, **k: pytest.fail("removing a personal agent must never start a run"))
    monkeypatch.setattr(reports, "utc_now", lambda: T0)
    return SimpleNamespace(root=tmp_path)


@pytest.fixture
def client(hub):
    with TestClient(create_app()) as c:
        yield c


def _setup(conn_id=CONN, agent_id=AGENT):
    tasks.put_connection(conn_id, {"kind": "personal", "service": "hermes",
                                   "allow": {"agents": ["codex"], "max_permission": "plan"}})
    return reports.put_agent(agent_id, {"name": "Jason", "service": "hermes", "connection": conn_id, "duties": [DUTY]}, now=T0)


def _report(conn_id=CONN, key="2026-11-13:daily", **extra):
    body = {"connection": conn_id, "report_key": key, "duty": "daily", "title": "Done for today", "body": "Three things happened.",
            "suggested_tasks": [{"task": "Fix the first thing"}], **extra}
    return reports.submit_report(body, now=T0)[0]


def _overview(client):
    response = client.get("/api/personal-agents", params={"view": "overview"})
    assert response.status_code == 200, response.text
    return response.json()["personal_agents"]


# ── 지우기의 뜻 ───────────────────────────────────────────────────────────
def test_remove_deletes_the_registration_revokes_the_connection_and_keeps_the_reports(hub, client):
    _setup()
    sent = _report()
    reports.add_note(sent["id"], "Thanks, keep going", now=T0)
    assert [row["connection"] for row in _overview(client)] == [CONN]

    response = client.delete(f"/api/personal-agents/{AGENT}")
    assert response.status_code == 200, response.text
    assert response.json() == {"personal_agent": AGENT, "connection": CONN, "connection_revoked": True}
    assert reports.get_agent(AGENT) is None and not reports.agent_path(AGENT).exists()
    assert tasks.get_connection(CONN)["revoked_at"]                     # 연결은 지우지 않고 철회한다(Settings · CLI 가 그대로 보인다)
    assert _overview(client) == []                                     # 묶인 에이전트가 없는 철회된 연결은 구역에 서지 않는다
    assert client.get("/api/personal-agents").json() == {"personal_agents": []}

    # 받은 보고 · 메모는 그대로다 - Inbox 의 목록과 보고 읽기가 깨지지 않는다
    listed = client.get("/api/inbox/reports")
    assert listed.status_code == 200 and [(r["id"], r["personal_agent"]) for r in listed.json()["reports"]] == [(sent["id"], AGENT)]
    opened = client.get(f"/api/inbox/reports/{sent['id']}")
    assert opened.status_code == 200 and opened.json()["notes"][0]["text"] == "Thanks, keep going"
    # 위임은 시작하지 않는다 - 등록도 연결도 없는 보고에서는 Task 를 만들지 않는다
    assert client.get(f"/api/inbox/reports/{sent['id']}/delegation-preview", params={"suggestion": "1"}).status_code == 404
    assert client.post(f"/api/inbox/reports/{sent['id']}/delegate", json={"suggestion": 1}).status_code == 404
    assert tasks.list_tasks(connection=CONN) == []
    # 같은 연결은 다시 쓰지 못한다 - 같은 id 로 다시 등록하려면 새 연결이 있어야 한다
    with pytest.raises(tasks.Conflict):
        reports.put_agent(AGENT, {"name": "Jason", "service": "hermes", "connection": CONN}, now=T0)
    with pytest.raises(tasks.Forbidden):
        _report(key="2026-11-14:daily")

    audit.flush()
    [row] = audit.read(data_root=hub.root, kind="personal_agent_removed")
    assert (row.get("agent"), row.get("connection")) == (AGENT, CONN)


def test_removing_an_agent_on_a_revoked_connection_still_removes_it(hub, client):
    _setup()
    tasks.revoke_connection(CONN)
    assert [(r["connection"], r["status"]) for r in _overview(client)] == [(CONN, "revoked")]      # 등록이 남은 철회는 그대로 선다
    assert client.delete(f"/api/personal-agents/{AGENT}").json() == {"personal_agent": AGENT, "connection": CONN, "connection_revoked": False}
    assert reports.get_agent(AGENT) is None and _overview(client) == []


def test_a_new_agent_that_reuses_the_id_on_another_connection_gets_nothing_of_the_old_reports(hub, client):
    _setup()
    old = _report()
    reports.add_note(old["id"], "For the old Jason", now=T0)
    assert client.delete(f"/api/personal-agents/{AGENT}").status_code == 200
    again = _setup(conn_id="hermes-jason-2")                           # 지운 id 를 새 연결로 다시 쓴다
    assert reports.collect_updates(again) == []                         # 옛 보고의 메모가 새 연결로 넘어가지 않는다
    with pytest.raises(tasks.NotFound):
        _report(conn_id="hermes-jason-2", key="reply", in_reply_to={"report_id": old["id"]})
    # 반대편 대조 - 새 연결의 자기 보고에 단 메모는 보인다
    mine = _report(conn_id="hermes-jason-2", key="2026-11-14:daily")
    reports.add_note(mine["id"], "For the new Jason", now=T0)
    assert [item["row"]["note"]["text"] for item in reports.collect_updates(again)] == ["For the new Jason"]


def test_a_connection_that_is_not_this_agents_alone_is_left_alone(hub, client):
    # 손으로 고친 파일: 다른 종류의 연결을 가리키는 에이전트 - 그 연결은 철회하지 않는다
    tasks.put_connection("desk", {"kind": "local", "service": "claude", "allow": {"agents": ["codex"]}})
    reports.personal_dir().mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(reports.agent_path("odd"), {"schema": 1, "id": "odd", "name": "Odd", "service": "other", "connection": "desk", "duties": []})
    assert client.delete("/api/personal-agents/odd").json()["connection_revoked"] is False
    assert not tasks.get_connection("desk").get("revoked_at") and reports.get_agent("odd") is None
    # 손으로 만든 둘째 에이전트가 같은 연결을 묶었다 - 남은 에이전트의 연결을 끊지 않는다
    _setup()
    atomic_io.write_json(reports.agent_path("twin"), {"schema": 1, "id": "twin", "name": "Twin", "service": "hermes", "connection": CONN, "duties": []})
    assert client.delete("/api/personal-agents/twin").json()["connection_revoked"] is False
    assert not tasks.get_connection(CONN).get("revoked_at") and reports.get_agent(AGENT) is not None


@pytest.mark.parametrize("fixed", reports.FIXED_CLOUD_CONNECTIONS)
def test_an_agent_on_a_fixed_cloud_connection_cannot_be_removed(hub, client, capsys, fixed):
    tasks.put_connection(fixed, {"kind": "personal", "service": "other", "tenant": fixed, "allow": {"agents": ["codex"], "max_permission": "plan"}})
    reports.put_agent(f"{fixed}-agent", {"name": "Fixed", "service": "other", "connection": fixed, "duties": [DUTY]}, now=T0)
    before = reports.agent_path(f"{fixed}-agent").read_bytes()
    refused = client.delete(f"/api/personal-agents/{fixed}-agent")
    assert refused.status_code == 409 and "can't be removed" in refused.json()["detail"]
    assert cli.main(["personal", "remove", f"{fixed}-agent"]) == 2
    assert "can't be removed" in capsys.readouterr().err
    assert reports.agent_path(f"{fixed}-agent").read_bytes() == before            # 문서도
    assert not tasks.get_connection(fixed).get("revoked_at")                        # 연결도 그대로다
    # 반대편 대조 - 고정 id 를 품기만 한 다른 연결(`muse-2` 따위)의 에이전트는 지운다
    tasks.put_connection(f"{fixed}-2", {"kind": "personal", "service": "other", "allow": {"agents": ["codex"], "max_permission": "plan"}})
    reports.put_agent(f"{fixed}-2", {"name": "Other", "service": "other", "connection": f"{fixed}-2"}, now=T0)
    assert client.delete(f"/api/personal-agents/{fixed}-2").status_code == 200


def test_leftover_cue_personal_agent_can_be_removed_like_a_normal_connection(hub, client):
    """Cue 는 더 이상 고정 클라우드 서비스가 아니므로 예전에 저장된 `cue` 연결 · 에이전트는 일반 연결처럼 안전하게 지울 수 있다."""
    tasks.put_connection("cue", {"kind": "personal", "service": "cue", "tenant": "cue", "allow": {"agents": ["codex"], "max_permission": "plan"}})
    reports.put_agent("cue", {"name": "Cue", "service": "other", "connection": "cue", "duties": [DUTY]}, now=T0)
    removed = client.delete("/api/personal-agents/cue")
    assert removed.status_code == 200
    assert removed.json() == {"personal_agent": "cue", "connection": "cue", "connection_revoked": True}
    assert reports.get_agent("cue") is None
    assert tasks.get_connection("cue").get("revoked_at") is not None


def test_unknown_malformed_and_unreadable_ids(hub, client):
    assert client.delete("/api/personal-agents/nobody").status_code == 404
    for bad in ("Bad_ID", "nul"):
        response = client.delete(f"/api/personal-agents/{bad}")
        assert response.status_code == 400 and bad not in response.text, bad
    reports.personal_dir().mkdir(parents=True, exist_ok=True)
    reports.agent_path("broken").write_text("{not json", encoding="utf-8")
    assert client.delete("/api/personal-agents/broken").status_code == 409
    assert reports.agent_path("broken").exists()                        # 읽을 수 없는 파일은 지우지 않는다 - 사람이 먼저 본다


# ── 누가 지우는가 ─────────────────────────────────────────────────────────
@pytest.mark.no_api_auth
def test_a_connection_key_cannot_remove_anything(hub):
    _setup()
    with TestClient(create_app()) as c:
        key = c.post(f"/api/connections/{CONN}/key", headers=human()).json()["key"]
        refused = c.delete(f"/api/personal-agents/{AGENT}", headers={connection_keys.HEADER: key})
        assert refused.status_code in (401, 403) and key not in refused.text      # 열쇠의 허용표에 없는 라우트다
        assert reports.get_agent(AGENT) is not None and not tasks.get_connection(CONN).get("revoked_at")
        assert c.delete(f"/api/personal-agents/{AGENT}").status_code == 401        # 자격이 없으면 401
        assert c.delete(f"/api/personal-agents/{AGENT}", headers=human()).status_code == 200


def test_the_cli_removes_the_same_way_and_says_what_it_did(hub, capsys):
    _setup()
    assert cli.main(["personal", "remove", AGENT]) == 0
    assert capsys.readouterr().out.strip() == f"removed personal agent {AGENT} and revoked connection {CONN} — its reports stay in the Inbox"
    assert reports.get_agent(AGENT) is None and tasks.get_connection(CONN)["revoked_at"]
    assert cli.main(["personal", "remove", AGENT]) == 2
    err = capsys.readouterr().err
    assert "Personal agent not found" in err and "nabla personal list" in err
    assert cli.main(["personal", "remove", "Bad_ID"]) == 2
    assert "Bad_ID" not in capsys.readouterr().err
