"""실제 앱의 HTTP/WS 라우트와 능력 표가 누락·낡은 행 없이 정확히 일치한다."""
from __future__ import annotations

import pytest
from fastapi.routing import iter_route_contexts

from backend import optional_modules
from backend import route_capabilities as capabilities
from backend.main import create_app


#: 이것이 다 있어야 능력 표의 모든 행이 실제 라우트다 - MCP 처리 코드와 팀 모듈(사람 관리 · 테넌시)
FULL_BUILD = ("backend.mcp", "backend.people_api", "backend.tenancy_api")


def api_routes(app) -> set[tuple[str, str]]:
    found = set()
    for context in iter_route_contexts(app.router.routes):
        template = getattr(context, "path_format", None)
        if not template:
            inner = getattr(context, "starlette_route", None)
            template = getattr(inner, "path_format", None) or getattr(inner, "path", "") or ""
        if not template.startswith("/api/"):
            continue
        methods = getattr(context, "methods", None)
        for method in methods or ("WS",):
            found.add(("GET" if method == "HEAD" else method, template))
    return found


def test_every_registered_route_is_classified_and_no_table_entry_is_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    # OAuth 중계는 선택형 라우터다. 두 실제 앱의 합집합과 대조해야 꺼진 앱에서도 정본에 행을 남길 수 있다.
    plain = api_routes(create_app())
    oauth = api_routes(create_app(remote_oauth=True))
    registered = plain | oauth
    table = set(capabilities.ROUTE_CAPABILITIES)
    assert len(plain) > 100 and sum(method == "WS" for method, _ in plain) >= 2
    assert registered - table == set(), f"Unclassified API routes: {sorted(registered - table)}"
    # 표는 모든 꾸러미가 있는 설치(dev · 공식 앱)의 정본이다 - MCP · 팀 모듈이 없는 설치(공개판, D663)는 그 라우트를 싣지 않으므로 낡은 행 검사와 OAuth 중계의
    # 대조는 다 있는 설치에서만 한다. 분류 안 된 라우트(위)는 어느 설치에서나 0 이다
    if all(optional_modules.present(name) for name in FULL_BUILD):
        assert plain < oauth
        assert table - registered == set(), f"Stale capability entries: {sorted(table - registered)}"
    else:
        assert plain == oauth                   # 원격 MCP 의 OAuth 는 MCP 처리 코드가 있어야 선다
    assert {row.capability for row in capabilities.ROUTE_CAPABILITIES.values()} == {"read", "run", "edit", "admin", "host", "self"}


def test_host_actions_are_never_classified_as_reads_or_member_execution():
    # GET 이라도 호스트를 읽는 경로와, 저장하지 않은 명령을 시작할 수 있는 Probe 는 따로 고정한다.
    host_routes = {
        ("GET", "/api/folders"), ("GET", "/api/folders/recent"), ("GET", "/api/folders/projects"),
        ("POST", "/api/folders"), ("POST", "/api/folders/git-init"),
        ("GET", "/api/registry/roster/scan"), ("POST", "/api/registry/roster/adopt-all"),
        ("POST", "/api/registry/models/probe"),
        ("POST", "/api/registry/roster/{agent_id}/probe"), ("POST", "/api/registry/harness/verify"),
        ("POST", "/api/mcp/servers/probe"), ("POST", "/api/terminals"),
        ("GET", "/api/settings/api-keys"), ("PUT", "/api/settings/api-keys"),
        ("GET", "/api/settings/usage-accounts"), ("PUT", "/api/settings/usage-accounts"),
        ("GET", "/api/connections/{conn_id}/key"), ("POST", "/api/approvals/keys"),
        ("POST", "/api/route"), ("POST", "/api/connections/{conn_id}/squads/{squad_id}/run-requests"),
        ("POST", "/api/connections/{conn_id}/teams/{team_id}/run-requests"),
        ("GET", "/api/registry/profiles"), ("GET", "/api/registry/roster/{agent_id}/profile"),
        ("GET", "/api/platform-agents/{platform}/profile"),
        ("GET", "/api/platform-agents/{platform}/skills"), ("GET", "/api/platform-agents/{platform}/skills/{name}"),
        ("GET", "/api/registry/harness-capabilities"),
        ("GET", "/api/registry/roster/{agent_id}/instructions"),       # 주인의 지시 파일 글(D692)
    }
    for key in host_routes:
        assert capabilities.ROUTE_CAPABILITIES[key].capability == "host", key


def test_apps_routes_stay_host_only():
    # Apps 의 카탈로그 · 연결 · 요청 · 승인 · 로그인은 이 PC 의 키링 · 에이전트 · MCP 명령에 묶여 있다 - 계정 역할에 여는 것은 따로 정한다.
    apps = {key: row for key, row in capabilities.ROUTE_CAPABILITIES.items()
            if key[1].startswith("/api/apps/") or key[1] == "/api/connections/{conn_id}/app-requests"}
    assert {("GET", "/api/apps/catalog"), ("POST", "/api/apps/agents/{agent}/connections/{app}/test"),
            ("POST", "/api/apps/requests/{request_id}/approve"), ("GET", "/api/apps/oauth/callback"),
            ("POST", "/api/connections/{conn_id}/app-requests")} <= set(apps)
    assert {key for key, row in apps.items() if row.capability != "host" or row.owner_account or row.local_runner} == set()

def test_project_routes_stay_host_only_for_every_account_role(tmp_path, monkeypatch):
    # 프로젝트(WP08·WP09)는 이 PC 의 클론 경로를 싣고 이 PC 에서 git · gh 를 띄운다. 계정 문 전수 시험은 기대값을 표에서 계산하므로
    # 행을 read 로 바꿔도 통과한다 - 의도한 능력은 여기서 고정하고, 고정 없이 새 프로젝트 라우트가 들어오면 집합 비교가 빨개진다.
    project_routes = {
        ("GET", "/api/projects"), ("POST", "/api/projects"),
        ("GET", "/api/projects/sources"), ("GET", "/api/projects/github/repositories"),
        ("GET", "/api/projects/jobs/{job_id}"), ("DELETE", "/api/projects/jobs/{job_id}"),
        ("GET", "/api/projects/{project_id}"), ("PATCH", "/api/projects/{project_id}"),
        ("GET", "/api/projects/{project_id}/worktrees"),
        # Workspace 프로젝트 화면의 엔진 세션 · Overview · Activity(D669) - 이 PC 의 폴더와 주인의 Chat 세션을 다룬다
        ("GET", "/api/projects/session-counts"),
        ("GET", "/api/projects/{project_id}/sessions"), ("POST", "/api/projects/{project_id}/sessions"),
        ("GET", "/api/projects/{project_id}/sessions/{thread_id}"),
        ("POST", "/api/projects/{project_id}/sessions/{thread_id}/stop"),
        ("POST", "/api/projects/{project_id}/sessions/{thread_id}/archive"),
        ("POST", "/api/projects/{project_id}/sessions/{thread_id}/messages"),
        ("GET", "/api/projects/{project_id}/overview"), ("GET", "/api/projects/{project_id}/activity"),
        ("POST", "/api/projects/{project_id}/open-folder"),
        # Workspace 의 방 하나를 한 번에 읽는다(D766) - 이 PC 주인의 세션 줄과 마지막 답이다
        ("GET", "/api/projects/{project_id}/room"),
        # 프로젝트의 사진(D813) - 이 PC 의 폴더에서 아이콘을 읽는다
        ("GET", "/api/projects/pictures"), ("PUT", "/api/projects/{project_id}/picture"),
        # 프로젝트를 맡은 개인 에이전트(D813) - 남긴 말은 이 PC 주인의 지시로 읽힌다
        ("GET", "/api/projects/{project_id}/manager"), ("DELETE", "/api/projects/{project_id}/manager"), ("POST", "/api/projects/{project_id}/manager/notes"),
    }
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    registered = {key for key in api_routes(create_app()) if key[1] == "/api/projects" or key[1].startswith("/api/projects/")}
    assert registered == project_routes
    for key in project_routes:
        assert capabilities.ROUTE_CAPABILITIES[key] == capabilities.HOST, key
        for role in ("owner", "editor", "viewer"):
            assert not capabilities.account_route_allowed((*key, {}), role), (key, role)


@pytest.mark.parametrize("method,suffix,capability", [
    ("GET", "", "host"), ("GET", "/{team_id}", "host"),
    ("POST", "", "edit"), ("POST", "/validate", "edit"),
    ("POST", "/{team_id}/run-requests", "host"),
])
def test_team_routes_and_legacy_aliases_keep_the_same_account_boundary(method, suffix, capability):
    canonical = f"/api/connections/{{conn_id}}/teams{suffix}"
    legacy = canonical.replace("/teams", "/squads").replace("{team_id}", "{squad_id}")
    for path in (canonical, legacy):
        row = capabilities.ROUTE_CAPABILITIES[(method, path)]
        assert row.capability == capability
        for role in ("owner", "editor", "viewer"):
            assert not capabilities.account_route_allowed((method, path, {}), role)


def test_read_capabilities_are_only_gets():
    assert {method for (method, _), row in capabilities.ROUTE_CAPABILITIES.items()
            if row.capability == "read"} == {"GET"}


def test_local_agent_execution_keeps_the_default_pc_owner_policy():
    for key in {
        ("POST", "/api/runs"),
        ("POST", "/api/runs/{run_id}/resume"), ("POST", "/api/runs/{run_id}/nodes/{node}/chat"),
        ("POST", "/api/runs/{run_id}/nodes/{node}/approve"), ("POST", "/api/runs/{run_id}/nodes/{node}/reject"),
        ("POST", "/api/tasks"), ("POST", "/api/tasks/{task_id}/approve"),
        ("POST", "/api/tasks/{task_id}/follow-up"), ("POST", "/api/inbox/reports/{report_id}/delegate"),
        ("POST", "/api/automations/routines/{ident}/run"),
    }:
        row = capabilities.ROUTE_CAPABILITIES[key]
        assert row.capability == "run" and row.local_runner, key


def test_engine_thread_routes_keep_reads_and_answers_on_the_host_and_starts_for_the_pc_owner():
    """Nabla 가 만든 엔진 스레드(D651 3단계) - 읽기 · 상대 목록 · 엔진 요청의 답은 이 PC 주인의 `host` 이고(답의 사람 확인 · Task 스레드의 브라우저 세션은 처리기가
    다시 잰다), 만들기 · 보내기 · 멈춤은 이 PC 에서 에이전트의 차례를 시작 · 멈추므로 PC 주인만의 실행이다. 행을 읽기나 멤버 실행으로 넓히면 빨갛다."""
    host = {("GET", "/api/engine/threads"), ("GET", "/api/engine/threads/{thread_id}"), ("GET", "/api/engine/requests"),
            ("POST", "/api/engine/threads/{thread_id}/requests/{request_id}"), ("GET", "/api/engine/targets")}
    local = {("POST", "/api/engine/threads"), ("POST", "/api/engine/threads/{thread_id}/messages"),
             ("POST", "/api/engine/threads/{thread_id}/stop")}
    rows = {key for key in capabilities.ROUTE_CAPABILITIES if key[1].startswith(("/api/engine/threads", "/api/engine/requests", "/api/engine/targets"))}
    assert rows == host | local
    for key in host:
        assert capabilities.ROUTE_CAPABILITIES[key] == capabilities.HOST, key
    for key in local:
        row = capabilities.ROUTE_CAPABILITIES[key]
        assert row.capability == "run" and row.local_runner and not row.owner_account, key


def test_unscoped_private_data_and_feedback_stay_host_only():
    for key in {
        ("GET", "/api/usage"), ("GET", "/api/usage/api-cost"),
        ("GET", "/api/runs"), ("GET", "/api/runs/summary"), ("GET", "/api/runs/active"),
        ("GET", "/api/runs/{run_id}"), ("GET", "/api/runs/{run_id}/events"),
        ("GET", "/api/runs/{run_id}/gates/{node}/{iteration}"),
        ("GET", "/api/tasks"), ("GET", "/api/tasks/{task_id}"),
        ("POST", "/api/tasks/{task_id}/reject"), ("POST", "/api/tasks/{task_id}/stop"),
        ("GET", "/api/inbox/reports"), ("GET", "/api/inbox/reports/{report_id}"),
        ("GET", "/api/inbox/reports/{report_id}/delegation-preview"),
        ("GET", "/api/inbox/updates"), ("GET", "/api/inbox/overdue"),
        ("GET", "/api/approvals"), ("GET", "/api/approvals/{id}"), ("GET", "/api/audit"),
        ("GET", "/api/hard-stop-approvals"), ("GET", "/api/hard-stop-approvals/{approval_id}"),
        ("POST", "/api/hard-stop-approvals/{approval_id}/approve"),
        ("POST", "/api/hard-stop-approvals/{approval_id}/reject"),
        ("GET", "/api/verification-baseline-approvals"), ("GET", "/api/verification-baseline-approvals/{approval_id}"),
        ("POST", "/api/verification-baseline-approvals/{approval_id}/approve"),
        ("POST", "/api/verification-baseline-approvals/{approval_id}/reject"),
        ("GET", "/api/automations/routines/{ident}/events"),
        ("DELETE", "/api/runs/{run_id}"), ("POST", "/api/runs/{run_id}/rating"),
        ("DELETE", "/api/chat/sessions/{sid}"), ("POST", "/api/connections/{conn_id}/revoke"),
        ("POST", "/api/inbox/reports"), ("POST", "/api/inbox/reports/{report_id}/state"),
        ("POST", "/api/inbox/reports/{report_id}/notes"),
    }:
        assert capabilities.ROUTE_CAPABILITIES[key].capability == "host", key
