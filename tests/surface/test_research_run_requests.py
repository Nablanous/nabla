"""조사 모드(`research`, D400 · D405)와 personal 연결의 실행 요청(D472)이 만나는 자리.

두 변경은 따로 만들어졌고 git 이 충돌 없이 합쳤지만 뜻은 서로의 코드를 지나간다. D472 의 길(`TaskService.request_run` → `check_scope` → `team_drafts.check_delegable` →
승인 카드 `run_request_view` → 승인 → `runs_api.start_run(max_permission=…)`)은 노드 권한을 `tasks.check_team_nodes` · `cap_team_nodes` 와 `team_drafts` 의 규칙으로 재고,
이 PR 은 그 비교를 `permissions.breadth` 로 바꿨다(D405). 그래서 새 길에서도 ① plan 상한 연결은 research 노드를 맡기지 못하고 ② edits 상한 연결의 채움은 research 를
쓰기로 넓히지 않으며(승인 카드의 `declared` 와 시작된 run 의 노드 모두, 카드의 `permission` 은 run 이 실제로 허락하는 값이라 plan 으로 맡기면 plan 이다) ③ personal 연결의
초안도 노드 `network` · `policy.permission` · `policy.network` 를 못 쓴다.

진짜 서버 앱(`create_app()`) 위에서 잰다. 틀은 `test_personal_team_runs.py` 와 같고(도우미를 복사했다 - 그 파일은 다른 단계가 같이 고친다) run 시작은 가로채 모델 · CLI 는
뜨지 않는다.
"""
from __future__ import annotations

import os
import shutil
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.testclient import TestClient

from backend import connection_keys, tasks, team_drafts
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _optional import needs_seed_roster

pytestmark = pytest.mark.no_api_auth

A = "conn-a"


# ── 도우미 ───────────────────────────────────────────────────────────────
def human() -> dict:
    """토큰 자격 - conftest 가 환경에 두는 시험용 가짜 전역 토큰."""
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 실행 요청의 승인은 세션만 받는다."""
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def connect(max_permission: str) -> dict:
    """팀 초안을 켠 personal 연결 `conn-a` - 사람이 상한을 바꾸면 같은 id 로 다시 쓴다. 사람에게 물을 대화가 없어(D763) Inbox 의 승인 카드로 기다리는 연결이다."""
    return tasks.put_connection(A, {"kind": "personal", "service": "grok-bot", "can": {"team_drafts": True}, "personal_assistant": False,
                                    "allow": {"agents": ["codex"], "teams": [], "workspace_roots": [], "max_permission": max_permission}})


def issue(client) -> str:
    response = client.post(f"/api/connections/{A}/key", headers=human())
    assert response.status_code == 200, response.text
    return response.json()["key"]


def team_doc(*, permission: str | None = None, node: dict | None = None, policy: dict | None = None) -> dict:
    body = {"id": "reviewer", "agent_ref": "codex", "role": {"title": "Reviewer"}, "role_prompt": "Review the work and report.", **(node or {})}
    if permission is not None:
        body["permission"] = permission
    return {"meta": {"name": "Reviewer"}, "graph": {"nodes": [body], "edges": [], "final_output": "reviewer"}, "policy": policy or {}}


def save_draft(**doc) -> str:
    """이 연결의 초안을 서버 함수 그대로 저장한다(`team_drafts.save` - MCP `save_team` 가 닿는 같은 함수)."""
    return team_drafts.save(tasks.get_connection(A), {"request_id": "save-1", "team": team_doc(**doc)})["team_id"]


def ask(client, key: str, team_id: str, **more):
    """열쇠로 실행을 청한다 - 서버 응답 그대로."""
    return client.post(f"/api/connections/{A}/teams/{team_id}/run-requests", headers={connection_keys.HEADER: key},
                       json={"request_id": "run-1", "task": "Check the leads", **more})


def task_files(root) -> list[str]:
    return sorted(path.name for path in (root / "inbox" / "tasks").glob("task_*.json"))


def codes(errors: list[dict[str, Any]]) -> list[str]:
    return [error["code"] for error in errors]


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """tmp 데이터 뿌리 · registry 사본 · mock · run 시작 가로채기(가로챈 시작은 예약을 돌려준다). 열쇠 파일은 쓰지 않는다 - 요청은 HTTP 로 직접 보낸다."""
    root = tmp_path / "data"
    root.mkdir()
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setenv("NABLA_MOCK", "1")
    started: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        started.append({"struct": struct, "query": query, "mode": mode, **kwargs})
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    return SimpleNamespace(root=root, started=started)


@pytest.fixture
def client(hub):
    with TestClient(create_app()) as c:
        yield c


# ── ① plan 상한 연결은 research 노드를 맡기지 못한다 ──────────────────────────────────────────────
@needs_seed_roster
def test_a_plan_cap_connection_cannot_save_a_research_node_and_a_lowered_cap_closes_the_request(hub, client):
    connect("plan")
    with pytest.raises(team_drafts.DraftRejected) as refused:
        save_draft(permission="research")
    assert codes(refused.value.payload["errors"]) == ["permission_above_limit"]            # research 는 plan 보다 넓다(D400 · D405)

    connect("edits")
    key = issue(client)
    team_id = save_draft(permission="research")                                           # edits 상한에는 읽기 전용 단이 맞는다
    connect("plan")                                                                       # 사람이 저장 뒤 상한을 낮췄다
    closed = ask(client, key, team_id)
    assert closed.status_code == 403 and "permission_above_limit" in closed.json()["detail"]
    assert task_files(hub.root) == [] and hub.started == []                                # Task 도 run 도 생기지 않는다


# ── ② edits 상한의 채움은 research 를 쓰기로 넓히지 않는다 ────────────────────────────────────────
@needs_seed_roster
def test_a_research_node_is_never_widened_on_the_approval_card_or_in_the_launched_run(hub, client):
    """승인 카드는 노드마다 run 이 실제로 허락하는 권한(`permission`)과 노드가 적은 값(`declared`)을 따로 보인다(L3b - `tasks.effective_node_permission`, 러너와 같은 한 벌
    `permissions.granted`). research 노드는 plan 으로 맡기면 plan 이 천장이라 plan 이고 edits 로 맡기면 research 그대로다 - 어느 쪽에서도 연결의 상한(edits)으로 채워져
    쓰기로 넓어지지 않는다(넓어지면 `declared` 와 시작된 run 의 노드가 edits 로 바뀐다)."""
    connect("edits")
    key = issue(client)
    team_id = save_draft(permission="research")
    planned = ask(client, key, team_id, request_id="run-plan")                              # permission 을 안 적으면 plan 이다
    edited = ask(client, key, team_id, request_id="run-edits", permission="edits")
    assert planned.status_code == 200 and edited.status_code == 200, (planned.text, edited.text)
    for receipt, really in ((planned.json(), "plan"), (edited.json(), "research")):
        [card_node] = client.get(f"/api/tasks/{receipt['id']}", headers=human()).json()["run_request_view"]["nodes"]
        assert card_node["declared"] == "research" and card_node["permission"] == really, (receipt["id"], card_node)

    for receipt in (planned.json(), edited.json()):
        approved = client.post(f"/api/tasks/{receipt['id']}/approve", headers=person(client), json=None)
        assert approved.status_code == 200, approved.text
    started_plan, started_edits = hub.started
    assert (started_plan["permission"], started_edits["permission"]) == ("plan", "edits")   # Task 의 권한 어휘는 plan | edits 그대로다
    for started in (started_plan, started_edits):
        [launched] = started["struct"]["graph"]["nodes"]
        assert launched["permission"] == "research"                                        # 시작 쪽의 채움(`cap_team_nodes`)이 명시값을 건드리지 않는다


# ── ③ personal 연결의 초안도 웹과 정책 기본을 못 연다 ────────────────────────────────────────────
@pytest.mark.parametrize("kwargs, where", [
    ({"node": {"network": True}}, "network"),
    ({"policy": {"permission": "research"}}, "policy.permission"),
    ({"policy": {"network": True}}, "policy.network"),
])
@needs_seed_roster
def test_a_personal_draft_cannot_open_the_web_or_set_a_research_default(hub, client, kwargs, where):
    conn = connect("edits")
    result = team_drafts.evaluate(conn, team_doc(**kwargs))
    assert result["valid"] is False and codes(result["errors"]) == ["field_not_allowed"]
    assert where in result["errors"][0]["message"]
    with pytest.raises(team_drafts.DraftRejected) as refused:                              # 저장도 같은 판정이다
        save_draft(**kwargs)
    assert codes(refused.value.payload["errors"]) == ["field_not_allowed"]
