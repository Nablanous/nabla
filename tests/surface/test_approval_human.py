"""정책별 사람 확인: Off는 토큰·세션, 켜면 브라우저 세션만. 옛 PIN은 무시한다."""
import ast
import functools
import inspect
import json
import textwrap
import pytest
from fastapi import Depends
from starlette.testclient import TestClient
from backend import api_auth, approval_policy, atomic_io, optional_modules, settings_api
from backend.main import create_app
from _paths import REPO_ROOT

pytestmark = pytest.mark.no_api_auth
#: 이것이 다 있어야 아래 대장의 모든 라우트가 선다 - MCP 처리 코드 · Del · 팀 모듈. 빠진 설치(공개판, D663)는 그 라우트를 싣지 않는다
FULL_BUILD = ("backend.mcp", "backend.platform_api", "backend.people_api", "backend.tenancy_api")


def _route_present_in_this_build(client, method, path, headers=None) -> bool:
    """그 라우트가 이 설치에 있는가(공개판에서 빠진 선택 꾸러미 라우트면 False). 모든 꾸러미가 있는 설치에서는 묻지도 않고 True 다."""
    if all(optional_modules.present(name) for name in FULL_BUILD):
        return True
    response = send(client, method, path, headers)
    if (response.status_code == 404
            and response.headers.get("content-type", "").startswith("application/json")
            and response.json()["detail"] in ("Not Found", settings_api.MCP_NOT_IN_BUILD)):      # MCP 의 네 라우트는 있되 없는 까닭을 말한다
        return False
    return True


def skip_if_not_in_this_build(client, method, path, headers=None):
    """그 라우트가 이 설치에 없으면(라우터의 404 - 처리기의 404 는 까닭을 적는다) 빠진다. 모든 꾸러미가 있는 설치에서는 묻지도 않는다(요청을 보내지 않는다) -
    거기서 없는 라우트는 아래 단언이 빨갛게 한다. 묻는 요청은 아래 단언과 같은 꼴이라 빠진 설치에서만 한 번 더 간다."""
    if not _route_present_in_this_build(client, method, path, headers):
        pytest.skip("this route is not in this build (open-source build without MCP, Del or the team modules, D663)")
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": "Bearer " + TOKEN}
ROUTES = {
    ("POST", "/api/studio/skills/{id}/publish"),
    ("POST", "/api/studio/skills/{id}/unpublish"),
    ("DELETE", "/api/studio/skills/{id}"),
    ("POST", "/api/studio/tools/{id}/publish"),
    ("POST", "/api/studio/tools/{id}/unpublish"),
    ("DELETE", "/api/studio/tools/{id}"),
    ("POST", "/api/studio/attachments"),
    ("POST", "/api/worktrees"),
    ("POST", "/api/worktrees/{worktree_id}/setup"),
    ("POST", "/api/projects"),
    ("PATCH", "/api/projects/{project_id}"),
    ("POST", "/api/automations/scan-stopped-distributions"),
    ("POST", "/api/tasks/{task_id}/approve"), ("POST", "/api/inbox/reports/{report_id}/delegate"),
    ("POST", "/api/runs/{run_id}/nodes/{node}/approve"),
    ("PUT", "/api/connections/{conn_id}"), ("PUT", "/api/personal-agents/{agent_id}"),
    # Personal agent 지우기(D634) - 등록을 지우고 그 연결을 철회한다. 만들기(PUT)와 같은 문이다
    ("DELETE", "/api/personal-agents/{agent_id}"),
    ("POST", "/api/structures/import"), ("POST", "/api/registry/roster/import"),
    ("POST", "/api/registry/roster/adopt-all"), ("POST", "/api/skills/import"),
    ("PUT", "/api/approvals/policy"),
    ("POST", "/api/approvals/{id}/allow"),
    ("PUT", "/api/agent-catalog/{harness_id}/enabled"),
    ("POST", "/api/agent-catalog/{harness_id}/accounts"),
    ("PUT", "/api/agent-catalog/accounts/{agent_id}/enabled"),
    # 계정 폴더 다시 잇기(`.../config_dir`)는 이 표에 없다 - 정책이 Off 여도 토큰이 통과하는 문이 아니라 늘 브라우저 세션만이다(D483, `test_account_relink_auth.py`)
    ("PUT", "/api/automations/routines/{ident}/enabled"),
    ("POST", "/api/hermes-import/import"),
    ("POST", "/api/automations/routines/{ident}/run"),
    ("POST", "/api/automations/routines/{ident}/original"),
    ("POST", "/api/automations/events"),
    ("POST", "/api/repository-bundles"),
    ("PUT", "/api/repository-bundles/{name}"),
    ("POST", "/api/repository-bundles/import"),
    ("POST", "/api/repository-bundles/{name}/install"),
    ("PUT", "/api/repository-bundles/{name}/enabled"),
    ("DELETE", "/api/automations/routines/{ident}"),
    # 알림 채널(D182) — 바깥으로 보내는 목적지와 그 구독은 사람만 바꾼다
    ("POST", "/api/notifications/channels"),
    ("PUT", "/api/notifications/channels/{channel_id}"),
    ("DELETE", "/api/notifications/channels/{channel_id}"),
    ("POST", "/api/notifications/channels/{channel_id}/test"),
    ("PUT", "/api/notifications/subscriptions/{target}/{target_id}"),
    # Builder Studio 에이전트의 쓰기 문(D195) — 만들기 · 고치기 · Undo · 지우기 모두 같은 문을 먼저 지난다
    ("POST", "/api/registry/agent-specs"),
    ("PUT", "/api/registry/agent-specs/{agent_id}"),
    ("POST", "/api/registry/agent-specs/{agent_id}/undo"),
    ("DELETE", "/api/registry/agent-specs/{agent_id}"),
    # Studio 다중 하네스 에이전트 빌더 — 로컬 CLI 프로필 · 아티팩트 생성 및 삭제
    ("POST", "/api/registry/studio-harnesses"),
    ("DELETE", "/api/registry/studio-harnesses/{agent_id}"),
    # 로스터 에이전트의 시스템 프롬프트(soul) 쓰기 - 팀 노드의 신뢰 구역에 실리는 글이라 Studio 의 쓰기 문과 같은 문을 먼저 지난다
    ("PUT", "/api/registry/roster/{agent_id}/system-prompt"),
    # 특화 에이전트의 프로필 사진(D737)
    ("PUT", "/api/registry/roster/{agent_id}/picture"),
    # 연결 열쇠의 발급 · 회전(D201) - 열쇠 거두기(DELETE)는 연결 철회처럼 거절이라 사람 확인이 없다
    ("POST", "/api/connections/{conn_id}/key"),
    ("POST", "/api/connections/{conn_id}/key/rotate"),
    # 기억의 고급 계층(D544) - 모델 호출을 켜는 설정은 사람만 쓴다
    ("PUT", "/api/settings/memory"),
    # 같은 주인의 믿는 에이전트 정책(D741) - 끄기는 이 문, 켜기(넓히기)는 처리기가 브라우저 세션만 받는다
    ("PUT", "/api/agent-trust"),
    # 사람 관리(LP2, D482) - 초대 · 역할 · 빼기 · 공유 끝내기도 사람이 허락하는 일이다. 사람 여럿 모드가 아니면 404 이지만 정책 문(403)이 그보다 먼저다
    ("POST", "/api/people"),
    ("PATCH", "/api/people/{user_id}"),
    ("DELETE", "/api/people/{user_id}"),
    ("POST", "/api/auth/team-mode/leave"),
    # 초대 메일 SMTP 설정 · 삭제 · 시험(D680 - M5) - 사람 관리와 같은 `require_local_owner(write=True)`(사람 확인 포함) 문이다
    ("PUT", "/api/people/invite-mail"),
    ("DELETE", "/api/people/invite-mail"),
    ("POST", "/api/people/invite-mail/test"),
    # 조직(C3 · 설계 organizations.design.md) - 만들기 · 이름 · 지우기 · 멤버 · Workspace 멤버 · 프로젝트 배정도 같은 관리 문(사람 확인 뒤 한 사람 모드의 404)이다
    ("POST", "/api/organizations"),
    ("PATCH", "/api/organizations/{org_id}"),
    ("DELETE", "/api/organizations/{org_id}"),
    ("POST", "/api/organizations/{org_id}/members"),
    ("DELETE", "/api/organizations/{org_id}/members/{member_id}"),
    ("PUT", "/api/organizations/{org_id}/workspace-members/{member_id}"),
    ("DELETE", "/api/organizations/{org_id}/workspace-members/{member_id}"),
    ("PUT", "/api/organizations/{org_id}/projects/{project_id}"),
    ("DELETE", "/api/organizations/{org_id}/projects/{project_id}"),
    # 멀티플레이 조직 설정 · 허락 규칙(M1A, D676) · 조직 메시지(M2, D677) · 작업 클레임(M3, D678) - 주인 경로는 `people_org_context.access(write=True)` 로 같은 사람 확인 문을 지난다
    ("PATCH", "/api/organizations/{org_id}/settings"),
    ("DELETE", "/api/organizations/{org_id}/allows/{allow_id}"),
    ("POST", "/api/organizations/{org_id}/messages"),
    ("POST", "/api/organizations/{org_id}/messages/{message_id}/decision"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/claims"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/claims/{claim_id}/keep"),
    ("DELETE", "/api/organizations/{org_id}/projects/{project_id}/claims/{claim_id}"),
    # 모델 카탈로그 끝점 등록(D487) — 주소와 키 변수 이름이 바뀌는 곳이라 사람만 쓴다(키 값은 어디서도 받지 않는다)
    ("POST", "/api/registry/model-catalog/endpoints"),
    ("DELETE", "/api/registry/model-catalog/endpoints/{endpoint_id}"),
    # 앱 연결(Apps — agent-apps-gallery PRD §6.1-4) — 좁히는 동작(거절 · 끊기)은 `require_human` 이다
    ("POST", "/api/apps/requests/{request_id}/deny"),
    ("POST", "/api/apps/agents/{agent}/connections/{app}/disconnect"),
    # 에이전트 handoff 의 Cancel — 좁히는 동작이라 `require_human` 이다(Approve 는 아래 세션 표)
    ("POST", "/api/agent-handoffs/{handoff_id}/cancel"),
    # 채팅 엔진(D648)의 "Use in chat" · 위임 허용 스위치와 Agent Hub 의 특화 에이전트 만들기 - 엔진의 선택기에 오를 편과 위임 문은 사람이 정한다
    ("PUT", "/api/engine/agents/{agent_id}"),
    ("POST", "/api/engine/agents"),
    # 엔진 위 Del 의 계획 승인 · 거절(D650 · D652) - 사람 확인 문이다(대화마다의 옛 승인 라우트는 D651 3단계에 걷었다). 연결 열쇠는 닿지 못한다
    ("POST", "/api/engine/design/plans/{thread_id}/approve"),
    ("POST", "/api/engine/design/plans/{thread_id}/reject"),
    # 엔진의 Del 이 고친 저장 되돌리기(D657) - 계획 승인과 같은 사람 확인 문이다
    ("POST", "/api/engine/design/changes/{thread_id}/undo"),
    # 엔진에 허락할 팀과 상한(D656) - 엔진의 에이전트가 청할 수 있는 팀 · 권한 · 폴더를 넓히는 문이라 연결 저장(`PUT /api/connections/{conn_id}`)과 같은 사람 확인 문이다
    ("PUT", "/api/engine/teams/{team_id}"),
    ("PUT", "/api/engine/squads/{squad_id}"),
    ("PUT", "/api/engine/team-limits"),
    ("PUT", "/api/engine/squad-limits"),
    # Nabla Connect (D684) - 거절은 좁히는 일이라 승인 정책을 따른다.
    ("POST", "/api/connect/approvals/{approval_id}/deny"),
    # Task 관리 책임 변경 — PC 주인의 관리 책임 지정 · 변경 · 해제는 사람 확인 문이다
    ("POST", "/api/task-board/{ref}/manager"),
    # 개인 비서 봇 신원(이름 · 아이콘 · 계정 라벨) 변경 — 사람 확인 문이다
    ("PUT", "/api/connections/{conn_id}/identity"),
    ("POST", "/api/organizations/{org_id}/projects"),
    ("PATCH", "/api/organizations/{org_id}/projects/{project_id}"),
    ("POST", "/api/organizations/{org_id}/projects/{project_id}/restore"),
    ("PUT", "/api/organizations/{org_id}/projects/{project_id}/threads/{thread_id}"),
}
# 종량 비용 문의 쓰기(Nebula N1 design §6.4) - 승인 정책이 Off 여도 **브라우저 세션만**이다(`require_session`). 전역 토큰 · tailnet 신원 · 연결 열쇠는 어느 정책에서도 못 지난다 -
# 개인 에이전트가 자기 요청의 비용을 스스로 승인하거나 하루 상한을 올리는 길이 없어야 한다. `ROUTES` 는 정책이 Off 일 때 토큰도 지나는 문이라 따로 둔다
SESSION_ROUTES = {
    ("PUT", "/api/share"),
    ("DELETE", "/api/share"),
    ("DELETE", "/api/service/people/{person_id}"),
    ("PATCH", "/api/share/reports/{report_id}"),
    ("POST", "/api/share/reports/{report_id}/send"),
    ("POST", "/api/share/reports/{report_id}/dismiss"),
    # 접속 승인과 페어링 코드·링크 발급은 로컬·원격 주인의 세션만 받는다.
    ("POST", "/api/connect/approvals/{approval_id}/approve"),
    ("POST", "/api/connect/pairing-codes"),
    ("POST", "/api/connect/pairing-link"),
    ("POST", "/api/connect/direct-pairing/create"),
    # 다른 컴퓨터에 잇거나 일을 맡기는 것은 이 컴퓨터 앞의 화면에서만 시작한다.
    ("POST", "/api/connect/devices/{device_id}/connect"),
    ("POST", "/api/connect/peer-links"),
    ("PUT", "/api/share"),
    ("DELETE", "/api/share"),
    ("PATCH", "/api/share/reports/{report_id}"),
    ("POST", "/api/share/reports/{report_id}/send"),
    ("POST", "/api/share/reports/{report_id}/dismiss"),
    ("POST", "/api/engine/folder-trust"),
    ("PUT", "/api/engine/folder-trust"),
    ("POST", "/api/setup-requests/{id}/approve"),
    ("POST", "/api/setup-requests/{id}/decline"),
    ("POST", "/api/automations/routines"),
    ("PUT", "/api/automations/routines/{ident}"),
    ("POST", "/api/automations/routines/{ident}/decision"),
    ("POST", "/api/automations/routines/{ident}/proposals/{proposal_id}/decide"),
    ("PUT", "/api/agent-catalog/accounts/{agent_id}/config_dir"),
    ("POST", "/api/hard-stop-approvals/{approval_id}/approve"),
    ("POST", "/api/hard-stop-approvals/{approval_id}/reject"),
    ("POST", "/api/verification-baseline-approvals/{approval_id}/approve"),
    ("POST", "/api/verification-baseline-approvals/{approval_id}/reject"),
    ("POST", "/api/mcp-oauth/revoke-all"),
    ("POST", "/api/mcp-oauth/disable"),
    ("POST", "/api/apps/connections"),
    ("PATCH", "/api/apps/agents/{agent}/connections/{app}"),
    ("POST", "/api/apps/agents/{agent}/restore"),
    # 앱 연결 요청의 승인(`Connect`) · 로그인 열기 · 키 넣기(Apps PRD §6.1-3) - 에이전트가 가질 수 있는 어떤 자격(토큰 · tailnet · 연결 열쇠 · 다리)도 못 누른다
    ("POST", "/api/apps/requests/{request_id}/approve"),
    ("POST", "/api/apps/agents/{agent}/connections/{app}/sign-in"),
    ("POST", "/api/apps/agents/{agent}/connections/{app}/key"),
    # 에이전트 handoff 의 Approve — 이 PC 에 에이전트를 띄우므로 요청을 낸 에이전트가 가질 수 있는 어떤 자격도 못 누른다
    ("POST", "/api/agent-handoffs/{handoff_id}/approve"),
    # `Start chats with Full access` — 새 대화의 기본을 넓히는 스위치다
    ("PUT", "/api/registry/roster/{agent_id}/yolo"),
    # 봇 대화(D587)의 지시 승인 — 연결이 보낸 지시를 이 PC 에서 돌린다. 이 PC 에서 도는 봇은 토큰 파일을 읽을 수 있어 토큰으로는 못 누른다(D551)
    ("POST", "/api/chat/sessions/{sid}/approve"),
    # 사람의 메시지 · 돌려주기(D595) - 사람의 지시는 승인 없이 돌고 돌려주면 봇이 다시 지시를 보낼 수 있다. 같은 이유로 토큰으로는 못 누른다
    ("POST", "/api/chat/sessions/{sid}/messages"),
    ("POST", "/api/chat/sessions/{sid}/release"),
    ("POST", "/api/spend/approvals/{approval_id}/approve"),
    ("POST", "/api/spend/approvals/{approval_id}/reject"),
    # 스킬+평가 제안 승인 · 거절(Free 포함) — 정책 Off 여도 브라우저 세션만 허용해 에이전트 자가 승인을 막는다
    ("POST", "/api/skill-proposals/{proposal_id}/approve"),
    ("POST", "/api/skill-proposals/{proposal_id}/reject"),
    ("PUT", "/api/spend/policy"),
    ("PUT", "/api/spend/billing/{agent_id}"),
    # 잰 출력 상한의 저장(D835) - 유료 모델의 시작을 여는 조건 하나를 더한다. 에이전트가 가질 수 있는 어떤 자격으로도 못 누른다
    ("POST", "/api/spend/bounds"),
    # 개인 에이전트 깨우기의 사람 쓰기(D499) - 받는 쪽 주소 · 서명 비밀 · 호스트 허락을 에이전트가 바꾸지 못하게 정책이 Off 여도 브라우저 세션만이다(D497 · OQ-W28 · OQ-W29)
    ("PUT", "/api/pa-wake/connections/{conn_id}/webhook"),
    ("PATCH", "/api/pa-wake/connections/{conn_id}/webhook"),
    ("DELETE", "/api/pa-wake/connections/{conn_id}/webhook"),
    ("POST", "/api/pa-wake/connections/{conn_id}/webhook/rotate"),
    ("POST", "/api/pa-wake/connections/{conn_id}/webhook/finish-rotation"),
    ("POST", "/api/pa-wake/connections/{conn_id}/webhook/resume"),
    ("POST", "/api/pa-wake/connections/{conn_id}/webhook/test"),
    ("PUT", "/api/pa-wake/connections/{conn_id}/events"),
    ("POST", "/api/pa-wake/connections/{conn_id}/hosts"),
    ("DELETE", "/api/pa-wake/connections/{conn_id}/hosts/{host}"),
    ("DELETE", "/api/pa-wake/subscriptions/{sub_id}"),
    # 개인 비서(PA) 확인 · 권한 단계 설정(D755) - 에이전트가 자기 연결의 확인 문을 스스로 끄거나 Full access 로 올리지 못하게 정책이 Off 여도 브라우저 세션만이다
    ("PUT", "/api/connections/{conn_id}/pa-mode"),
    ("PUT", "/api/connections/{conn_id}/permission-tier"),
    ("PUT", "/api/connect/assistant-access"),
    ("PUT", "/api/connect/pc-home/callers/{caller_id}"),
    ("PUT", "/api/connect/pc-home/workspaces"),
    ("PUT", "/api/assistant-work/assistants/{address}"),
    ("POST", "/api/assistant-work/{work_id}/forwarded"),
    ("POST", "/api/assistant-work/{work_id}/withdraw"),
    # 도구 서버의 등록과 연결 시험(D865) - 본문의 명령이 이 PC 에서 그대로 돌고 적힌 이름의 비밀이 함께 간다
    ("POST", "/api/mcp/servers"),
    ("POST", "/api/mcp/servers/probe"),
}
# 연결 열쇠만 받는 쓰기 - 개인 에이전트 자신의 MCP Events 구독(D499). 구독은 그 PA 의 것이라 정책과 상관없이 토큰도 브라우저 세션도 403 이다. 쓰기 그물(`PUT /api/connections/…`)이
# 찾는 라우트라 이 표에 선다. 열쇠 쪽은 `test_pa_wake_api.py` 가 잰다
KEY_ONLY_ROUTES = {
    ("PUT", "/api/connections/{conn_id}/event-subscriptions"),
    ("POST", "/api/connections/{conn_id}/event-subscriptions/remove"),
    # 채팅 엔진(D648 · D649)의 쓰기 - 엔진이 그 연결의 열쇠로만 부른다(처리기가 루프백 · 열쇠를 다시 잰다). 사람의 쪽은 `/api/engine/*` 다. 열쇠 쪽은 `test_chat_engine_api.py` 가 잰다
    ("POST", "/api/connections/{conn_id}/engine/overlay"),
    ("POST", "/api/connections/{conn_id}/engine/admit"),
    ("POST", "/api/connections/{conn_id}/engine/usage"),       # 턴 사용량 보고(계약 4.3b, D671) - 열쇠 쪽은 `test_engine_usage_api.py` 가 잰다
    ("POST", "/api/connections/{conn_id}/engine/next-plan"),   # 구독의 한도에 닿은 차례가 이어서 돌 자리(계약 4.14, D849) - 열쇠 쪽은 `test_chat_engine_api.py` 가 잰다
    ("POST", "/api/connections/{conn_id}/engine/folder-trust"),    # 프로젝트가 스스로 시작하는 것에 대한 사람의 답 읽기(계약 4.15, D890) - 답하는 길은 `/api/engine/folder-trust` 다
    ("POST", "/api/connections/{conn_id}/engine/memory/search"),
    ("POST", "/api/connections/{conn_id}/engine/memory"),
    ("DELETE", "/api/connections/{conn_id}/engine/memory/{memory_id}"),
    ("POST", "/api/connections/{conn_id}/engine/memory/{memory_id}/ask"),      # 잠근 기억을 읽게 해 달라는 청(D785) - 답은 사람의 `/api/team-memory/access/requests/{access_id}` 다
    ("POST", "/api/connections/{conn_id}/engine/skills/search"),
    ("POST", "/api/connections/{conn_id}/engine/skills"),
    ("POST", "/api/connections/{conn_id}/engine/tools/search"),
    ("POST", "/api/connections/{conn_id}/engine/tools"),
    ("POST", "/api/connections/{conn_id}/engine/tools/call"),
    ("POST", "/api/connections/{conn_id}/engine/evals/search"),
    ("POST", "/api/connections/{conn_id}/engine/inbox"),
    ("POST", "/api/connections/{conn_id}/engine/design/tools/{name}"),
    # 엔진의 팀 실행 요청(D655) - 요청은 승인 대기 Task 를 쓸 뿐이고 승인은 사람의 `/api/tasks/{task_id}/approve`(브라우저 세션만)다. 열쇠 쪽은 `test_chat_engine_teams.py` 가 잰다
    ("POST", "/api/connections/{conn_id}/engine/teams/{team_id}/run-requests"),
    ("POST", "/api/connections/{conn_id}/engine/squads/{squad_id}/run-requests"),
    ("POST", "/api/connections/{conn_id}/engine/runs/{run_id}/cancel"),
    # 멀티플레이 M2 조직 메시지 · M3 작업 클레임 제어 평면(D677 · D678 · 계약 4.9) - 엔진 연결 열쇠만 받는다. 열쇠 쪽은 `test_org_engine_messages.py` · `test_org_claims.py` 가 잰다
    ("POST", "/api/connections/{conn_id}/engine/org/messages"),
    ("POST", "/api/connections/{conn_id}/engine/org/notices"),
    ("POST", "/api/connections/{conn_id}/engine/org/claims"),
    ("DELETE", "/api/connections/{conn_id}/engine/org/claims/{claim_id}"),
    ("POST", "/api/connections/{conn_id}/engine/org/todos"),
    ("PATCH", "/api/connections/{conn_id}/engine/org/todos/{todo_id}"),
    # 채팅 엔진의 Routine 만들기 · 고치기(계약 4.10 확장) - 엔진 연결 열쇠만 받는다(새 Routine 은 꺼진 채 저장되고 켜기는 사람의 Routines 화면이다)
    ("POST", "/api/connections/{conn_id}/engine/routines"),
    ("PUT", "/api/connections/{conn_id}/engine/routines/{routine_id}"),
    # 외부 MCP 연결의 Routine 만들기 · 고치기(`routines` 능력) - 연결 열쇠가 쓰되 새 Routine 은 꺼진 채 저장되고 켜기는 사람의 Routines 화면이다
    ("POST", "/api/connections/{conn_id}/routines"),
    ("PUT", "/api/connections/{conn_id}/routines/{routine_id}"),
    ("POST", "/api/connections/{conn_id}/engine/org/projects"),
    ("PATCH", "/api/connections/{conn_id}/engine/org/projects/{project_id}"),
    ("DELETE", "/api/connections/{conn_id}/engine/org/projects/{project_id}"),
    ("POST", "/api/connections/{conn_id}/engine/org/projects/{project_id}/restore"),
    ("PUT", "/api/connections/{conn_id}/engine/org/projects/{project_id}/threads/{thread_id}"),
    # 본인의 승인된 다른 컴퓨터가 카드에서 부르는 Routine 설정 요청 승인(D918) - 이 PC 의 토큰과 브라우저 세션은 어느 정책에서도 403 이다. 기기 쪽은 `test_away_cards.py` · `test_connect_own.py` 가 잰다
    ("POST", "/api/chat-cards/setup-requests/{ident}/approve"),
}

# 로컬 등록·수정은 기존 정책을 따르되 바깥 생성과 실행 설정의 쓰기는 빈 값도 항상 세션을 요구한다.
SESSION_PAYLOAD_ROUTES = [
    ("POST", "/api/projects", {"source": "new", "create_github": True}),
    ("POST", "/api/projects", {"source": "local", "settings": {"setup": []}}),
    ("POST", "/api/projects", {"source": "local", "settings": {"worktree_root": None}}),
    ("PATCH", "/api/projects/{project_id}", {"setup": []}),
    ("PATCH", "/api/projects/{project_id}", {"worktree_root": None}),
]


@pytest.fixture(scope="module")
def inventory_app(tmp_path_factory):
    """HTTP 요청이나 상태 쓰기 없이 라우트 대장만 정적으로 검사하는 시험들이 공유하는 앱(임시 NABLA_ROOT 로 격리)."""
    root = tmp_path_factory.mktemp("approval-human-inventory")
    mp = pytest.MonkeyPatch()
    mp.setenv("NABLA_ROOT", str(root))
    try:
        app = create_app(remote_oauth=True)
        yield app
    finally:
        mp.undo()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    # D894 설정 요청은 인증된 세션이어도 상대가 이 PC 일 때만 결정한다.
    with TestClient(create_app(remote_oauth=True), client=("127.0.0.1", 50000)) as c:
        yield c


def login(client):
    assert client.post("/api/auth/login", json={"token": TOKEN}).status_code == 200


def policy(mode):
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def ensure_policy(mode):
    """현재 정책이 이미 `mode` 이면 불필요한 atomic write + fsync 를 생략하고, 달라졌을 때만 다시 쓴다."""
    if approval_policy.load().get("mode") != mode:
        policy(mode)


def send(client, method, path, headers=None):
    path = path.replace("{agent}", "test-agent").replace("{app}", "linear")
    for key, value in {"task_id": "task_test", "report_id": "report_test", "run_id": "abc123abc123", "node": "gate", "platform": "del", "chat_id": "test-chat", "conn_id": "test-conn", "agent_id": "test-agent", "id": "missing", "approval_id": "spa_missing",
                       "user_id": "usr_" + "0" * 32, "request_id": "apr_" + "0" * 32}.items():
        path = path.replace("{" + key + "}", value)
    kwargs = {"headers": headers or {}}
    path = path.replace("{harness_id}", "claude")
    path = path.replace("{name}", "quality-kit")
    path = path.replace("{project_id}", "0000000000000000")
    path = path.replace("{proposal_id}", "prop_0000000000000000")
    if path.startswith(("/api/studio/skills/", "/api/studio/tools/")):
        if method == "DELETE":
            kwargs["params"] = {"baseVersion": "a" * 64}
        else:
            kwargs["json"] = {"baseVersion": "a" * 64}
    elif path == "/api/studio/attachments":
        kwargs["json"] = {"kind": "tool", "id": "missing", "agentId": "test-agent", "attached": True}
    elif path == "/api/repository-bundles/import":
        kwargs["files"] = {"file": ("test.nabla-bundle.zip", b"test", "application/zip")}
        kwargs["data"] = {"confirmed_mcp_hash": "a" * 64}
    elif path.startswith("/api/repository-bundles"):
        kwargs["json"] = {"confirmed_mcp_hash": "a" * 64}
        if method == "PUT" and not path.endswith("/enabled"):
            kwargs["json"]["manifest"] = {"name": "quality-kit"}
    elif path.endswith("/structures/import"):
        kwargs["files"] = {"file": ("test.nabla.zip", b"test", "application/zip")}
        path += "?confirm=true"
    elif path.endswith("/enabled"):
        kwargs["json"] = {"enabled": True}
    elif path == '/api/hermes-import/import':
        kwargs['json'] = {'preview_id': '0' * 32, 'job_ids': ['hermes-test']}
    elif path == '/api/automations/events':
        kwargs['json'] = {'type': 'custom'}
    elif path.startswith('/api/automations/routines'):
        kwargs['json'] = ({'action': 'pause'} if path.endswith('/original')
                          else {'id': 'a' * 32, 'run': True} if path.endswith('/decision')
                          else {'decision': 'approve'} if path.endswith('/decide') else {})
    else:
        kwargs["json"] = {"confirm": True, "files": []} if path.endswith("/skills/import") else {"confirm": True}
    return client.request(method, path, **kwargs)


def walk_routes(routes, prefix=""):
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from walk_routes(inner.routes, prefix + route.include_context.prefix)
        elif hasattr(route, "methods"):
            yield route, prefix + route.path


@functools.lru_cache(maxsize=None)
def _endpoint_source_names(endpoint) -> frozenset[str]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(endpoint)))
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names.update(node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute))
    return frozenset(names)


def write_inventory(app):
    result = []
    for route, path in walk_routes(app.routes):
        methods = route.methods & {"POST", "PUT", "PATCH", "DELETE"}
        if not methods:
            continue
        names = set(_endpoint_source_names(route.endpoint))
        pending = list(getattr(route.dependant, "dependencies", []))
        while pending:
            dependency = pending.pop()
            names.add(getattr(dependency.call, "__name__", ""))
            pending.extend(dependency.dependencies)
        guards = sorted({label for name, label in (("require_human", "human"), ("require_session", "session"),
                                                   ("_check_profile_audience", "indirect")) if name in names})
        for method in methods:
            result.append({"method": method, "path": path, "guards": guards})
    return sorted(result, key=lambda item: (item["path"], item["method"]))


def assert_write_routes_match(current, expected, app):
    assert current == expected
    writes = {(item["method"], item["path"]) for item in current}
    discovered = {(method, path) for method, path in writes
                  if any(word in path.lower() for word in ("approve", "allow", "delegate", "confirm", "/enabled"))}
    discovered.update((method, path) for method, path in writes
                      if (method == "PUT" and path.startswith("/api/connections/")) or
                      (method in {"POST", "PUT", "DELETE"} and path.startswith("/api/personal-agents")))
    for route, path in walk_routes(app.routes):
        if any(word in route.name.lower() for word in ("approve", "allow", "delegate", "confirm")):
            discovered.update((method, path) for method in route.methods & {"POST", "PUT", "PATCH", "DELETE"})
    assert discovered <= ROUTES | SESSION_ROUTES | KEY_ONLY_ROUTES, discovered - ROUTES - SESSION_ROUTES - KEY_ONLY_ROUTES
    assert ROUTES | SESSION_ROUTES | KEY_ONLY_ROUTES <= writes
    assert {(method, path) for method, path, _ in SESSION_PAYLOAD_ROUTES} <= writes


def test_allow_route_inventory_has_no_unlisted_write_route(inventory_app, pytestconfig):
    current = write_inventory(inventory_app)
    assert len(current) > 100
    path = REPO_ROOT / "tests" / "surface" / "write_route_guards.json"
    if pytestconfig.getoption("--golden-update", default=False):
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        pytest.skip("Write-route guard table updated")
    expected = json.loads(path.read_text(encoding="utf-8"))
    if not all(optional_modules.present(name) for name in FULL_BUILD):
        # 대장은 모든 꾸러미가 있는 설치의 것이다. 빠진 설치(공개판, D663)에서는 선 라우트의 문이 대장과 같고(순서 그대로) 대장에 없는 쓰기 라우트가 없는지만 잰다
        served = {(item["method"], item["path"]) for item in current}
        assert current == [item for item in expected if (item["method"], item["path"]) in served]
        return
    assert_write_routes_match(current, expected, inventory_app)


@pytest.mark.parametrize("guarded", [False, True])
def test_a_silently_named_write_route_is_rejected_by_the_closed_table(inventory_app, guarded):
    expected = write_inventory(inventory_app)
    before = len(inventory_app.routes)
    try:
        if guarded:
            @inventory_app.post("/api/quiet-action")
            def guarded_action(proof=Depends(api_auth.require_session)):
                return {"okay": True}
        else:
            @inventory_app.post("/api/quiet-action")
            def ordinary_action():
                return {"okay": True}

        actual = write_inventory(inventory_app)
        with pytest.raises(AssertionError):
            assert_write_routes_match(actual, expected, inventory_app)
        assert {"method": "POST", "path": "/api/quiet-action", "guards": ["session"] if guarded else []} in actual
    finally:
        del inventory_app.routes[before:]


@pytest.mark.parametrize("method,path,name", [
    ("POST", "/api/new/" + word, "ordinary_action") for word in ("approve", "allow", "delegate", "confirm")
] + [
    ("PUT", "/api/new/enabled", "ordinary_action"),
    ("PUT", "/api/connections/new", "ordinary_action"),
    ("POST", "/api/personal-agents/new", "ordinary_action"),
    ("PUT", "/api/personal-agents/new", "ordinary_action"),
] + [("POST", "/api/quiet-action", word + "_action") for word in ("approve", "allow", "delegate", "confirm")])
def test_approval_route_discovery_survives_a_regenerated_closed_table(inventory_app, method, path, name):
    before = len(inventory_app.routes)
    try:
        @inventory_app.api_route(path, methods=[method], name=name)
        def ordinary_action():
            return {"okay": True}

        current = write_inventory(inventory_app)
        # 대장을 새 라우트까지 포함해 갱신해도 실제 거절 시험에 없는 승인류 동작은 실패해야 한다.
        with pytest.raises(AssertionError):
            assert_write_routes_match(current, current, inventory_app)
    finally:
        del inventory_app.routes[before:]



@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_all_allow_routes_use_one_policy_boundary(client, mode, monkeypatch):
    from backend import agent_catalog

    monkeypatch.setattr(agent_catalog, "set_enabled", lambda *args: {"ok": True})
    login(client)
    policy(mode)
    checked = 0
    failures = []
    for method, path in sorted(ROUTES):
        if not _route_present_in_this_build(client, method, path):
            continue
        checked += 1
        ensure_policy(mode)
        token = send(client, method, path, BEARER)
        if mode == "none":
            if token.status_code == 403:
                failures.append((mode, method, path, "token", token.status_code, token.text))
        else:
            if token.status_code != 403 or token.json().get("needs") != "session":
                failures.append((mode, method, path, "token", token.status_code, token.text))
        ensure_policy(mode)
        session = send(client, method, path)
        if session.status_code == 403 or session.json().get("needs") is not None:
            failures.append((mode, method, path, "session", session.status_code, session.text))
    assert checked > 0
    assert not failures, failures


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_spend_write_routes_are_session_only_in_every_mode(client, mode):
    """비용 문의 쓰기는 정책이 Off 여도 토큰으로 못 한다 - `require_human` 이 아니라 `require_session` 이다(Nebula N1 design §6.4)."""
    login(client)
    policy(mode)
    checked = 0
    failures = []
    for method, path in sorted(SESSION_ROUTES):
        if not _route_present_in_this_build(client, method, path):
            continue
        checked += 1
        ensure_policy(mode)
        token = send(client, method, path, BEARER)
        if token.status_code != 403 or token.json().get("needs") != "session":
            failures.append((mode, method, path, "token", token.status_code, token.text))
        ensure_policy(mode)
        session = send(client, method, path)
        if session.status_code == 403 or session.json().get("needs") is not None:
            failures.append((mode, method, path, "session", session.status_code, session.text))
    assert checked > 0
    assert not failures, failures


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_key_only_writes_refuse_a_token_and_a_session_in_every_mode(client, mode):
    """개인 에이전트의 구독(D499)은 그 연결의 열쇠만 쓴다 - 정책과 상관없이 전역 토큰도 브라우저 세션도 403 이다(사람의 쪽은 `/api/pa-wake/*` 다)."""
    login(client)
    policy(mode)
    checked = 0
    failures = []
    for method, path in sorted(KEY_ONLY_ROUTES):
        if not _route_present_in_this_build(client, method, path, BEARER):
            continue
        checked += 1
        ensure_policy(mode)
        t = send(client, method, path, BEARER)
        s = send(client, method, path)
        if t.status_code != 403 or s.status_code != 403:
            failures.append((mode, method, path, t.status_code, s.status_code))
    if all(optional_modules.present(name) for name in FULL_BUILD):
        assert checked == len(KEY_ONLY_ROUTES)
    assert not failures, failures


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_project_sensitive_writes_use_the_existing_session_boundary(client, monkeypatch, mode):
    from backend import projects

    calls = []

    class ApprovedManager:
        async def start(self, payload, *, allow_external=False):
            calls.append(("start", payload, allow_external))
            return {"job_id": "synthetic-job", "status": "queued"}

        async def close(self):
            pass

    def observed_update(project_id, changes):
        calls.append(("update", changes))
        return {"project_id": project_id}

    client.app.state.project_add_manager = ApprovedManager()
    monkeypatch.setattr(projects, "update_project", observed_update)
    policy(mode)
    login(client)
    for method, raw_path, payload in SESSION_PAYLOAD_ROUTES:
        calls.clear()
        path = raw_path.replace("{project_id}", "0000000000000000")
        denied = client.request(method, path, headers=BEARER, json=payload)
        assert denied.status_code == 403 and denied.json()["needs"] == "session", (mode, method, path, denied.text)
        assert calls == []
        accepted = client.request(method, path, json=payload)
        assert accepted.status_code == (202 if method == "POST" else 200), (mode, method, path, accepted.text)
        assert calls == ([("start", payload, payload.get("create_github") is True)] if method == "POST"
                         else [("update", payload)])


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_policy_save_status_and_actor_proof(client, mode):
    policy(mode)
    res = client.put("/api/approvals/policy", headers=BEARER, json={**approval_policy.DEFAULT, "mode": mode})
    assert res.status_code == (200 if mode == "none" else 403)
    login(client)
    assert client.put("/api/approvals/policy", json={**approval_policy.DEFAULT, "mode": mode}).status_code == 200
    assert client.get("/api/auth/status").json() == {"authenticated": True, "via": "session"}


def test_removed_pin_routes_and_legacy_fields_are_ignored_without_rewrite(client, tmp_path):
    login(client)
    store = client.app.state.api_auth
    pin = tmp_path / "config" / "approval-pin.json"
    atomic_io.write_text(pin, "broken legacy PIN record")
    doc = json.loads(store.sessions_path.read_text(encoding="utf-8"))
    for record in doc.values():
        record.update(elevated_until="invalid", elevated_by="old")
    atomic_io.write_json(store.sessions_path, doc)
    before = store.sessions_path.read_bytes()
    policy("all")
    assert client.put("/api/approvals/policy", json=approval_policy.DEFAULT).status_code == 200
    assert store.sessions_path.read_bytes() == before
    assert pin.read_text(encoding="utf-8") == "broken legacy PIN record"
    assert client.put("/api/auth/pin", json={"pin": "123456"}).status_code == 404
    assert client.post("/api/auth/elevate", json={"pin": "123456"}).status_code == 404
    assert client.get("/api/auth/status").json() == {"authenticated": True, "via": "session"}


def test_corrupt_policy_is_off_with_warning_and_legacy_modes_load(client):
    assert client.get("/api/approvals/policy", headers=BEARER).json()["mode"] == "none"
    atomic_io.write_text(approval_policy.path(), "broken")
    doc = client.get("/api/approvals/policy", headers=BEARER).json()
    assert doc["mode"] == "none" and doc["warning"]
    for mode in ("auto", "all"):
        policy(mode)
        assert approval_policy.load()["mode"] == mode


@pytest.mark.parametrize("mode", ["auto", "all"])
def test_catalog_disable_is_available_to_authenticated_token(client, monkeypatch, mode):
    from backend import agent_catalog
    policy(mode)
    calls = []
    monkeypatch.setattr(agent_catalog, "set_enabled", lambda *args: calls.append(args) or {"ok": True})
    result = client.put("/api/agent-catalog/claude/enabled", headers=BEARER, json={"enabled": False})
    assert result.status_code == 200 and calls == [("claude", None, False)]
    result = client.put("/api/agent-catalog/claude/enabled", headers=BEARER, json={"enabled": True})
    assert result.status_code == 403 and len(calls) == 1
