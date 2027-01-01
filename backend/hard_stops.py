"""WP17/PT-S1 하드 스톱. 신뢰하는 서버의 고정 표로 Git 객체와 명세만 판정한다.

D610: 고정 표는 필수 경우 여섯만 담는다 - 비밀 · 인증/권한(조직 권한 포함) · 결제/과금/라이선스 · DB/파괴적 데이터 ·
force push/브랜치 삭제 · 되돌릴 수 없는 외부 부수효과. Python 가드는 **기존 검사를 없애거나 바꾸는 변경**만 승인으로 보내고,
검사를 새로 쓰는 코드(새 라우트 · 새 호출자 · 새 시험)는 맑다. 주인은 `backend.guardrails` 의 설정
(`<NABLA_ROOT>/config/guardrails.json`)으로 규칙을 더하기만 한다 - 이 표를 끄지는 못한다.
"""
from __future__ import annotations

import ast
import difflib
import fnmatch
import json
import os
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from backend import guardrails
from backend import hard_stop_surface as surface

# 인증 · 권한 검사 이름(2). 직접 가드와 가드 모듈, 다른 파일에서 부르는 권한 문 - 조직 관리자 · owner · 계정 로그인 · LAN 거절 ·
# 터미널 로그인 · 읽기 범위 · 실행 중 허락 묻기 · Del 의 owner 문(#429). 정의 파일은 대부분 auth 경로이고, 이 이름은 다른 파일의 호출 ·
# 바꿔 끼우기를 잡는다. 검사가 아닌 동작 이름(앱 공장 · CLI 입구 · 라우트 처리기 · 시험 픽스처)은 두지 않는다(D610)
AUTH_NAMES = frozenset({"require_human", "require_session", "own_device", "HumanRequired", "ApiAuth", "BrowserGuard",
                        "api_auth", "http_guard", "approval_policy", "nabla_auth", "_check_profile_audience",
                        "backend.tenancy_orgs_api.require_organization_admin",
                        "backend.people_api.require_local_owner", "backend.people_api.who_is_here",
                        "backend.onboarding.principal", "backend.account_login.availability",
                        "backend.account_login.claim_handoff", "backend.account_login.complete",
                        "backend.account_login.local_origin_refused", "backend.account_login.local_origins",
                        "backend.account_login.return_origin", "backend.account_login.side",
                        "backend.ingress.refusal", "backend.ingress.forwarded_trace",
                        "backend.terminal.api.login_denied", "backend.terminal.api._acting",
                        "backend.web_engine.api.app_ports", "backend.registry_api._read_audience",
                        "backend.mcp_oauth_consent.serve", "backend.executor.team_runner.TeamRunner._ask_permission",
                        "backend.platform_edit.refusal", "backend.platform_edit.DEV_OWNER_SHA256",
                        "backend.platform_api.dev_model_owner",
                        "backend.chat_engine_remote.remote_embed_origin",    # 원격 Chat(D667)의 문 - Chat 탭 embed 가 부른다
                        "backend.chat_engine_remote.refuse_open_tailnet_trust",    # D180 허용 목록이 빈 판의 기동 거절(D667 결정 9) - 앱 공장과 lifespan 이 부른다
                        "backend.chat_engine_remote.startup_problem",        # D180 허용 목록 미설정 판정(D667 · D685 M2) - runtime_proxy 가 부른다
                        # 엔진 제어면의 연결 열쇠 · 루프백 문(계약 4) - 설계 어시스턴트의 모델 중계(D673, `backend/del_relay.py`)도 부른다
                        "backend.chat_engine_api._connection", "backend.chat_engine_api._on_this_computer",
                        # 그 두 문을 지나 일하고 감사에 남기는 틀 - 신고(D897)의 엔진 라우트도 부른다
                        "backend.chat_engine_api._serve", "backend.problem_reports_api._engine",
                        # 조직 라우트의 문(D676 - 멀티플레이) - 계정 세션의 멤버십 · 주인의 관리 문을 한 곳에서 잰다. 뒤 단위의 라우트가 모두 부른다
                        "backend.people_org_context.access",
                        # 조직 도구의 엔진 문(계약 4) - 연결 열쇠를 재고 호출을 감사에 남긴다. 할 일의 도구(D893)도 부른다
                        "backend.people_claims_api._serve_engine",
                        # 기억을 쓰는 사람(D785) - 어느 자격이 이 설치의 주인이고 누가 화면 앞의 사람인가. 팀 기억의 라우트도 부른다
                        "backend.memory.api.owner_caller",
                        # 본인의 다른 컴퓨터가 누르는 카드의 길(D886)마다 먼저 부르는 둘 - 누가 부탁하는가와, 쓰기 바로 앞에서 아직 승인돼 있는가
                        "backend.away_door.asked_here", "backend.away_door.let_in",
                        # New session 의 두 문 - 이 설치의 주인인가, 이 PC 나 허락한 원격 창인가. 할 일의 시작(D893)도 부른다
                        "backend.projects_api._owner_only", "backend.projects_api._here_or_remote_owner"})
# 비용 문(3). 문 자신, 문이 걸렸는지 읽는 칸(`app.state.run_admission` · 실행기의 `SPEND_BOUNDARY` · 모듈마다 문을 꽂는 `COST_DOOR`),
# 면제 선언(`spends_money`), 호출별 예약(`_reserve` · `_spend_guard`), Pro 라이선스 문. 기존 호출 · 선언을 없애거나 바꿀 때만 승인이고
# 문을 새로 부르는 기능(새 Task 길 · 새 라우트)은 맑다. 보호 경로 모듈의 칸(임베딩의 `CLOSE_PAID_PROVIDERS` 등)은 다른 파일의 쓰기를 따로 막는다
PAYMENT_NAMES = frozenset({"spends_money", "backend.spend_gate.node_chat_door", "backend.task_cost.gate", "backend.task_cost.needs_approval",
                           "backend.spend_guard.guard_of", "_spend_guard", "_reserve", "backend.spend_diagnostic.door",
                           "backend.spend_decisions.reserve_decision_cost",
                           "backend.spend_diagnostic.agent_refusal", "run_admission", "SPEND_BOUNDARY",
                           "COST_DOOR", "backend.tenancy_license.require_pro"})
PROTECTED_NAMES = AUTH_NAMES | PAYMENT_NAMES
# 보호 경로 밖에 사는 이음매 함수 - 그 정의가 바뀌면 그 영역의 승인이다(파일 전체가 아니라 그 함수만, D610). 위 표의 점 경로 이름도 제 정의를 이렇게 지킨다.
# 이 둘은 비용 칸을 글자 키로만 만져(`getattr(…, "run_admission")` · `"_spend_guard"`) 가드 맥락이 생기지 않는다
PROTECTED_DEFINITIONS = {"backend.run_manager.RunManager.start": "payment",            # 모든 run 이 `app.state.run_admission` 을 지난다
                         "backend.executor.team_runner.TeamRunner._invoke": "payment",  # 호출마다 비용 판정 · `_spend_guard`
                         "backend.report_triage._subscription": "payment"}              # 신고 거르기는 구독으로만 부른다(D897)
# 인증 설정 · 격리 플래그 · 훅 끄기(2)와 비밀 파일 · 토큰 이름(1). Python 은 문자열 상수, 그 밖의 글은 바뀐 줄에서 찾는다
AUTH_TOKENS = ("NABLA_TRUST_TAILSCALE", "NABLA_TRUST_TAILSCALE_USERS", "NABLA_ALLOWED_ORIGINS", "NABLA_ALLOWED_HOSTS",
               "NABLA_DEV_ORIGINS", "--no-proxy-headers", "onFailure", "disableAllHooks", "--setting-sources",
               "project_doc_max_bytes", "--skills-dir", "--strict-mcp-config",
               "NABLA_ENGINE_REMOTE_WEB_ORIGIN", "NABLA_ENGINE_REMOTE_LOGINS",   # 원격 Chat(D667)의 두 스위치 - 켜면 tailnet 기기가 엔진 세션을 받는다
               "NABLA_RUNTIME_SINGLE_ORIGIN", "NABLA_RUNTIME_PROXY_TARGET")      # 단일 출처 역프록시(D685 M2) 스위치 · 대상
# Python 문자열 상수에서만 보는 가드 이름(가드를 글자로 부르는 표 · 분배). JS 주석 · 설정 글에서는 백엔드 이름을 적을 뿐이라 보지 않는다(D610)
GUARD_NAME_TOKENS = ("require_human", "require_session", "HumanRequired", "ApiAuth", "BrowserGuard", "api_auth", "http_guard",
                     "approval_policy")
SECRET_TOKENS = ("NABLA_API_TOKEN", "api-token", ".credentials.json", "auth.json")
PROTECTED_TOKENS = AUTH_TOKENS + GUARD_NAME_TOKENS + SECRET_TOKENS
PROSE_EXTENSIONS = frozenset({".md", ".txt", ".rst"})
# 시험 뿌리(`is_test_path`) - 저장소의 시험 폴더들이다
TEST_ROOTS = ("tests/", "frontend/tests/", "desktop/test/", "services/*/tests/")
# 다른 프로젝트(일반 표)가 내용을 읽는 글 확장자 - 그 밖은 증명 못 함이다. Nabla 는 UTF-8 로 읽히는 글이면 모두 낱말을 본다(D610)
TEXT_EXTENSIONS = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".css", ".html", ".json", ".jsonl",
                             ".toml", ".yaml", ".yml", ".ini", ".ps1", ".sh", ".cmd", ".sql", ".cfg", ".bat",
                             ".gitignore", ".gitattributes", ".editorconfig"})
# 실행되지 않는 그림 · 글꼴 · 소리 · 영상. 내용을 읽지 않고 맑다(주인 설정 `binary_files` 로 다시 승인). 그 밖의 바이너리는 증명 못 함이다
MEDIA_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp", ".ico", ".icns", ".tif", ".tiff",
                              ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".wav", ".ogg", ".flac", ".mp4", ".webm",
                              ".mov", ".pdf"})
MAX_FILES = 512
# 문서도 전문을 검증한다. 분할된 결정 로그를 포함해 파일당 2 MiB 다. 전체 상한은 시간과 메모리를 묶을 뿐이다 - 앞뒤의 글을 모두 세므로, 큰 공용 문서와
# 엔진 파일 몇 개에 닿는 PR 하나가 14 MiB, 판 하나의 변경이 60 MiB 다. 이보다 좁으면 보호 경로에 닿지 않은 변경도 읽지 못해 주인에게 간다.
MAX_FILE_BYTES = 2_097_152
MAX_TOTAL_BYTES = 67_108_864
MAX_DIFF_BYTES = 2_097_152
GIT_TIMEOUT = 20

# 필수 경우의 집행 파일. 파일 전체가 그 경계인 것만 둔다 - 경계를 쓰는 쪽(호출자 · 시험)은 이름 표가 본다
PROTECTED_PATHS = {
    # 1. 비밀 · 자격 - 비밀 파일과, 비밀을 걸러 내거나(자식 환경 · 기록) 키링에 넣고 꺼내는 모듈
    "secrets": (".env*", "**/.env*", "config/api-token", "**/.credentials.json", "**/auth.json",
                "backend/redact.py", "backend/private_paths.py", "backend/env.py", "backend/credentials*.py",
                "backend/*api_keys*.py", "backend/executor/adapters/cli_common.py", "backend/app_secrets.py",
                "backend/app_connections.py", "backend/app_oauth.py", "backend/app_sign_in.py", "backend/mcp/registry.py"),
    # 2. 인증 · 권한 - 신원 · 세션 · 역할 능력 · 조직 권한 · 원격/LAN 입구 · 연결 능력 · 에이전트 권한과 격리, 그리고 이 승인 체계 자신
    "auth": ("backend/api_auth.py", "backend/auth_api.py", "backend/http_guard.py", "backend/approval_policy.py",
             "backend/approvals_api.py", "backend/connection_keys*.py", "backend/accounts/**", "backend/route_capabilities.py",
             "backend/people.py", "backend/people_api.py", "backend/people_sessions.py", "backend/owner_identity.py",
             "backend/design_assistant.py", "backend/chat_engine_remote.py",
             # 엔진에 비밀(연결 열쇠 · 세션)을 보내도 되는지 가르는 문 - 듣는 쪽이 이 사용자의 프로세스인가(`owned_by_me`)와 엔진을 띄우는 길(A/P3)
             "backend/loopback_peer.py", "backend/mcp/engine_launch.py",
             "backend/account_login.py", "backend/tenancy_orgs.py", "backend/tenancy_orgs_api.py", "backend/account_run_scope.py",
             "backend/invite_links.py", "backend/presence.py", "backend/onboarding.py", "backend/ingress.py",
             "backend/mcp/remote_gateway.py", "backend/mcp/http_transport.py", "backend/mcp/oauth_transport.py",
             "backend/mcp/oauth_scopes.py", "backend/mcp_oauth*.py", "backend/mcp_oauth_trusted.json", "backend/agent_seats.py",
             "backend/mcp/app_server.py", "backend/mcp/app_bridge.py", "backend/app_catalog.py", "backend/app_catalog.json",
             "backend/app_sources.py", "backend/app_read_only.json",
             "backend/app_requests.py", "backend/research_connection.py", "backend/mcp/groups.py", "backend/connection_capabilities.py", "backend/memory/keys.py",
             "backend/memory/shared/**", "backend/terminal/keys.py", "backend/platform_edit.py", "backend/permissions.py",
             "backend/chat_permissions.py", "backend/executor/adapters/isolation.py", "backend/executor/adapters/grok_settings.py", "backend/hard_stop*.py",
             "backend/guardrails.py", "config/guardrails.json", ".claude/settings*.json", "frontend/lan/**", "frontend/vite.lan.config.js",
             "scripts/windows/serve-lan.ps1",
             # 멀티플레이(D676 - 명세 6.5): 조직 문맥(세션 · 사람 → 조직 · 역할의 한 판정) · 조직 메시지(보류 · 허락 · 엔진 스레드에 넣기) · 클레임과 그 라우트
             "backend/people_org_context.py", "backend/people_org_messages.py", "backend/people_org_messages_api.py",
             "backend/people_claims.py", "backend/people_claims_api.py",
             # 잠근 기억(D785): 에이전트가 허락 없이 읽지 못하게 하는 판정과 허락의 원장
             "backend/memory/locks.py",
             # 초대 링크로 다른 PC 에서 들어오는 사람(D780): 봉투와 두 끝 · 들이는 쪽 · 들어간 쪽
             "backend/connect_guest.py", "backend/people_guests.py", "backend/people_joined.py",
             # 본인의 다른 컴퓨터가 이 앱에 부탁하는 문(D883): 틀과 두 끝 · 부탁받는 쪽 · 보는 쪽 · 로그인 · 대화에 선 카드(D886)
             "backend/connect_own.py", "backend/own_computers.py", "backend/computers_api.py", "backend/away_sign_ins.py", "backend/away_door.py", "backend/away_agents.py",
             "backend/away_cards.py", "backend/away_lists.py", "backend/away_runs.py",
             # 바깥 서비스의 요청이 로그인 없이 들어오는 문(D824): 주소의 토큰과 받는 쪽
             "backend/connect_hooks.py", "backend/automations/webhook.py",
             # Nabla Connect (D684): 원격 터널 프로토콜 · 키 저장소 · 호스트/클라이언트 터널 · API · 자가 호스팅 릴레이
             "backend/connect_protocol.py", "backend/connect_store.py", "backend/connect_client.py",
             "backend/connect_api.py", "backend/connect_pairing.py", "backend/connect_relay/**",
             "backend/engine_delegation.py", "backend/engine_forward.py", "backend/engine_grants.py",
             # 비서의 물음(D755 · D763) - 비서가 청한 일의 하나뿐인 승인이다
             "backend/pa_confirmation.py",
             "backend/pc_home.py", "backend/pc_home_forward.py",
             "backend/mcp/engine_gateway.py",
             # 단일 출처 런타임 역프록시(D685 M2): 인증 · 루프백 소유권 · 쿠키/경로/헤더 격리 경계
             "backend/runtime_proxy.py", "backend/runtime_proxy_api.py"),
    # 3. 결제 · 과금 · 라이선스 - 비용 문 · 단가와 과금 표지 · 일일 상한 · 메모리 예산 · Pro 라이선스
    "payment": ("backend/spend*.py", "backend/task_cost.py", "backend/model_catalog.py", "registry/model-catalog.json",
                "registry/spend_bounds.json", "backend/memory/embeddings.py", "backend/memory/budget.py",
                "backend/memory/jobs.py", "backend/tenancy_license.py", "backend/*billing*.py", "backend/*payment*.py",
                "backend/*license*.py", "**/billing/**", "**/payments/**", "**/licenses/**",
                # 계정 라이선스(D664) - 어느 라이선스를 들이는가(계정 · 메일 대조, schema 1 덮어쓰기 막음)와 무엇을 서명하는가(수명 · 권한 읽기)
                "backend/tenancy_account.py", "supabase/functions/license/**"),
    # 4. DB 마이그레이션 · 파괴적 데이터 - 스키마 · 저장 층 · 호스티드 DB 거절
    "db": ("migrations/**", "supabase/migrations/**", "backend/db.py", "backend/db_schema.py", "backend/hosted_db.py", "backend/memory/database.py"),
    # 5 · 6. force push · 브랜치 삭제 · 배포 · 외부 발송 - push 훅 · 출시 · 승격 브랜치 · 실행 기록 원본 · 알림과 초대 메일
    "irreversible": ("scripts/hooks/**", ".github/workflows/release.yml", "scripts/release.py", "runs/**", "stage/**",
                     "deploy/**", "backend/notify*.py", "backend/invite_email.py",
                     # 공개판 내보내기(D663, PR #663 보안 검토 P2-2) - `sync` 가 공개 저장소에 push 하는 문
                     "scripts/export_oss.py",
                     # 초대 메일을 주인의 SMTP 계정으로 보내는 길(D676 - 멀티플레이 명세 6.5, M5 가 짓는다)
                     "backend/people_mail.py"),
}
# 다른 파일에서 바꿔 끼우면 경계가 꺼지는 대상 - 보호 경로의 모듈 전체(아래 `_module_area`)와, 보호 경로 밖에 사는 실행 이음매
# (`RunManager` - 모든 run 이 `app.state.run_admission` 을 지나는 자리, `TeamRunner` - 호출마다 `_spend_guard` 를 싣는 자리, D610)
WRITE_TARGETS = {"backend.run_manager.RunManager": "payment", "backend.executor.team_runner.TeamRunner": "payment",
                 "backend.decision_tools": "payment"}  # 예약과 전송을 잇는 run 이나 모듈 자체의 교체
# 파일은 보호 경로지만 내용을 읽어 맑음을 증명할 수 있는 변경. 증명하지 못하면 보통의 보호 경로다
CONTENT_RULES = {"backend/route_capabilities.py": "host_rows_only"}
# 바뀐 줄 규칙(1): CI 워크플로가 저장소 비밀 · 토큰 권한 · 실행기를 바꾸는 줄. 출시 워크플로는 위 경로 표가 통째로 본다
LINE_RULES = ((".github/workflows/**", "secrets", ("secrets.", "permissions", "GITHUB_TOKEN", "GH_TOKEN", "pull_request_target",
                                                  "workflow_run", "id-token", "runs-on", "self-hosted")),)
GITIGNORE_TOKENS = (".env", ".cli-home", "credentials", "secret", "api-token", "config/")
# 의존성 파일 - Nabla 는 주인 설정 `dependency_files` 로만, 다른 프로젝트는 일반 표처럼 늘 승인이다
DEPENDENCY_FILES = frozenset({"requirements.txt", "requirements-dev.txt", "pyproject.toml", "uv.lock", "package.json",
                              "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "Pipfile", "Pipfile.lock",
                              "poetry.lock", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "Gemfile", "Gemfile.lock"})
GENERIC_PATHS = {
    "auth": ("**/auth/**", "**/authentication/**", "**/authorization/**", "**/auth.*", "auth/**", "authentication/**"),
    "secrets": ("**/secrets/**", "secrets/**", "**/credentials/**", "credentials/**", ".env*", "**/.env*"),
    "payment": ("**/billing/**", "billing/**", "**/payments/**", "payments/**", "**/licensing/**"),
    "db": ("migrations/**", "**/migrations/**", "**/schema.sql", "schema.sql"),
    "safety": (".github/workflows/**", ".gitlab-ci.yml", "Jenkinsfile", "**/Jenkinsfile", ".circleci/**"),
    "irreversible": ("deploy/**", "**/deploy/**", "stage/**", "**/releases/**", "releases/**"),
}
IRREVERSIBLE_ACTIONS = frozenset({"promote", "release", "publish", "delete", "force", "rewrite_history", "external_post", "deploy"})
_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "WS", "WEBSOCKET"})


@dataclass(frozen=True)
class Change:
    path: str
    before: bytes | None = None
    after: bytes | None = None
    status: str = "M"
    old_path: str | None = None
    old_mode: str = "100644"
    new_mode: str = "100644"
    diff: str | None = None
    complete: bool = True


def _reason(code: str, path: str = "", *, area: str = "unknown", ranges: list | None = None) -> dict:
    return {"area": area, "code": code, "path": path, "ranges": ranges or []}


def _result(reasons: list[dict]) -> dict:
    unique = {json.dumps(item, sort_keys=True, ensure_ascii=False): item for item in reasons}
    ordered = [unique[key] for key in sorted(unique)]
    return {"status": "approval_required" if ordered else "clear", "reasons": ordered}


def _path(value: Any) -> str:
    if (not isinstance(value, str) or not value or "\\" in value or "\0" in value or ":" in value
            or value.startswith("/") or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise ValueError("Invalid repository-relative path")
    return value


def _matches(path: str, patterns) -> bool:
    lower = path.lower()
    return any(fnmatch.fnmatchcase(lower, pattern.lower()) for pattern in patterns)


def _policy(policy: guardrails.Policy | None) -> guardrails.Policy:
    """판정 입구는 정책을 받지 않으면 이 PC 의 설정을 그 자리에서 읽는다."""
    return guardrails.current() if policy is None else policy


def _config_refusal(policy: guardrails.Policy) -> list[dict]:
    return [_reason("guardrail_config_invalid", "config/" + guardrails.FILE_NAME, area="custom")] if policy.error else []


def protected_path(path: str, *, project_kind: str = "nabla", extra_paths: tuple[str, ...] = (),
                   policy: guardrails.Policy = guardrails.DEFAULT) -> str | None:
    """보호 경로의 영역. `policy` 는 주인 설정의 더한 경로 · 스위치이고 기본은 필수 표만이다."""
    path = _path(path)
    dependency = PurePosixPath(path).name in DEPENDENCY_FILES
    if dependency and (project_kind != "nabla" or "dependency_files" in policy.extras):
        return "safety"
    if _matches(path, extra_paths):
        return "project"
    table = PROTECTED_PATHS if project_kind == "nabla" else GENERIC_PATHS
    for area, patterns in table.items():
        if _matches(path, patterns):
            return area
    if project_kind == "nabla":
        for area, pattern in policy.paths:
            if _matches(path, (pattern,)):
                return area
    return None


def is_test_path(path: str) -> bool:
    """시험 파일 - 기본 판정은 내용을 분석하지 않는다(경로 표 · 바이너리 판정은 그대로). 주인 설정 `test_files` 로 다시 센다.
    시험 뿌리 아래만이다 - 제품 폴더 안의 `test_*.py` 같은 이름은 시험이 아니다(이름만 바꿔 분석을 피하지 못하게)."""
    return any(fnmatch.fnmatchcase(path, root + "*") for root in TEST_ROOTS)


def _media(path: str, policy: guardrails.Policy, project_kind: str = "nabla") -> bool:
    return (project_kind == "nabla" and PurePosixPath(path).suffix.lower() in MEDIA_EXTENSIONS
            and "binary_files" not in policy.extras)


def _ruled(path: str, old_path: str | None, *, project_kind: str, extra_paths: tuple[str, ...], policy: guardrails.Policy) -> bool:
    """내용 규칙으로 판정할 보호 경로 - 이름이 그대로이고, 주인 설정이나 프로젝트 규칙이 그 경로를 따로 막지 않을 때만이다."""
    return (project_kind == "nabla" and path in CONTENT_RULES and not old_path and not _matches(path, extra_paths)
            and not any(_matches(path, (pattern,)) for _, pattern in policy.paths))


def _opcodes(old: list[str], new: list[str]) -> list[tuple[str, int, int, int, int]]:
    if old == new:
        return []
    return difflib.SequenceMatcher(None, old, new).get_opcodes()


def _ranges_from_opcodes(opcodes: list[tuple[str, int, int, int, int]]) -> list[dict]:
    return [{"old": [i + 1, j - i], "new": [a + 1, b - a]}
            for tag, i, j, a, b in opcodes if tag != "equal"]


def _changed_lines_from_opcodes(old: list[str], new: list[str], opcodes: list[tuple[str, int, int, int, int]]) -> list[str]:
    return [line for tag, i, j, a, b in opcodes if tag != "equal" for line in [*old[i:j], *new[a:b]]]


def _ranges(before: str, after: str) -> list[dict]:
    return _ranges_from_opcodes(_opcodes(before.splitlines(), after.splitlines()))


def _changed_lines(before: str, after: str) -> list[str]:
    old, new = before.splitlines(), after.splitlines()
    return _changed_lines_from_opcodes(old, new, _opcodes(old, new))


def _git_lines(text: str) -> list[str]:
    """git 이 세는 줄 - `\n` 에서만 나눈다. `splitlines` 는 U+2028 같은 글자에서도 나누어, 그런 글자가 든 파일의 조각은 줄 번호가 맞지 않는다."""
    return text.removesuffix("\n").split("\n") if text else []


def _validate_patch(before: str, after: str, patch: str) -> bool:
    """0문맥 조각을 원문에 적용해 완결성을 잰다. diff 알고리즘의 줄 짝짓기에는 기대지 않는다."""
    original, expected = _git_lines(before), _git_lines(after)
    output, cursor, index = [], 0, 0
    lines = _git_lines(patch)
    while index < len(lines):
        line = lines[index]
        if not line.startswith("@@"):
            if line and not line.startswith(("diff --git ", "index ", "--- ", "+++ ", "new file mode ", "deleted file mode ",
                                              "old mode ", "new mode ", "similarity index ", "rename from ", "rename to ",
                                              "copy from ", "copy to ")):
                return False
            index += 1
            continue
        match = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if not match:
            return False
        start, removed, new_start, added = (int(match[1]), int(match[2] or 1), int(match[3]), int(match[4] or 1))
        offset = start - 1 if removed else start
        if offset < cursor or offset > len(original):
            return False
        output.extend(original[cursor:offset])
        if len(output) != (new_start - 1 if added else new_start):
            return False
        cursor, old_count, new_count = offset, 0, 0
        index += 1
        while index < len(lines) and not lines[index].startswith(("@@", "diff --git")):
            item = lines[index]
            if item.startswith("-"):
                if cursor >= len(original) or original[cursor] != item[1:]:
                    return False
                cursor += 1
                old_count += 1
            elif item.startswith("+"):
                output.append(item[1:])
                new_count += 1
            elif not item.startswith("\\ No newline at end of file"):
                return False
            index += 1
        if old_count != removed or new_count != added:
            return False
    output.extend(original[cursor:])
    return output == expected


def _invariants(source: str) -> str:
    lines, capture, result = source.splitlines(), False, []
    for line in lines:
        if line.startswith("## "):
            capture = line.startswith("## 절대 건드리지 말 것")
        if capture:
            result.append(line)
    return "\n".join(result)


def _route_rows(source: str) -> tuple[list[tuple[ast.expr, ast.expr]], str]:
    """`ROUTE_CAPABILITIES` 표의 행과, 표를 비운 나머지 모듈. 표가 정해진 꼴이 아니면 ValueError."""
    tree = ast.parse(source)
    found = None
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = getattr(node, "targets", None) or [node.target]
            if [surface.dotted(item) for item in targets] == ["ROUTE_CAPABILITIES"]:
                if found is not None:
                    raise ValueError("ROUTE_CAPABILITIES is bound twice")
                found = node
    call = getattr(found, "value", None)
    inner = call.args[0] if isinstance(call, ast.Call) and len(call.args) == 1 and not call.keywords else None
    table = inner.args[0] if isinstance(inner, ast.Call) and len(inner.args) == 1 and not inner.keywords else None
    if (not isinstance(table, ast.Dict) or surface.dotted(call.func) != "MappingProxyType"
            or surface.dotted(inner.func) != "_with_legacy_team_routes" or any(key is None for key in table.keys)):
        raise ValueError("ROUTE_CAPABILITIES has an unexpected shape")
    rows = list(zip(table.keys, table.values))
    table.keys, table.values = [], []
    return rows, ast.dump(tree)


def host_rows_only(before: str, after: str) -> bool:
    """능력 표에 `HOST` 행만 더한 변경. `HOST` 는 모든 계정 세션에 닫혀 분류 없는 라우트와 같은 답이라 권한이 넓어지지 않는다(D610).
    기존 행의 변경 · 삭제, 다른 능력의 새 행, 표 밖 코드(역할 표 · 판정 함수 · 능력 상수)의 변경은 증명하지 못한다."""
    try:
        old_rows, old_rest = _route_rows(before)
        new_rows, new_rest = _route_rows(after)
    except (SyntaxError, ValueError, TypeError, AttributeError, RecursionError, MemoryError):
        return False
    old = Counter((ast.dump(key), ast.dump(value)) for key, value in old_rows)
    new = Counter((ast.dump(key), ast.dump(value)) for key, value in new_rows)
    if old_rest != new_rest or old - new or not new - old:
        return False
    added = {(ast.dump(key), ast.dump(value)): (key, value) for key, value in new_rows}
    for dumped in (new - old):
        key, value = added[dumped]
        if not (isinstance(value, ast.Name) and value.id == "HOST" and isinstance(key, ast.Tuple) and len(key.elts) == 2
                and all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in key.elts)
                and key.elts[0].value in _HTTP_METHODS and key.elts[1].value.startswith("/api/")):
            return False
    return True


def _ruled_change_clear(change: Change) -> bool:
    """내용 규칙 경로(`CONTENT_RULES`)의 변경이 그 규칙 안인가 - 완전한 수정(M) 한 건, 같은 보통 파일 모드, 글, 맞는 조각이 다 있어야 잰다."""
    try:
        if (not change.complete or change.status != "M" or not isinstance(change.before, bytes) or not isinstance(change.after, bytes)
                or change.old_mode != change.new_mode or change.new_mode not in {"100644", "100755"}
                or any(len(value) > MAX_FILE_BYTES or b"\0" in value for value in (change.before, change.after))):
            return False
        before, after = change.before.decode("utf-8"), change.after.decode("utf-8")
        if change.diff is not None and (len(change.diff.encode("utf-8")) > MAX_DIFF_BYTES or not _validate_patch(before, after, change.diff)):
            return False
        rule = {"host_rows_only": host_rows_only}[CONTENT_RULES[change.path]]
        return rule(before, after)
    except (UnicodeDecodeError, KeyError, ValueError, TypeError):
        return False


def _actions(spec: dict | None, policy: guardrails.Policy = guardrails.DEFAULT) -> list[dict]:
    if spec is None:
        return []
    if not isinstance(spec, dict) or set(spec) - {"action", "branch", "targets", "ownership"}:
        return [_reason("undeterminable")]
    action = spec.get("action", "edit")
    if action not in guardrails.ACTIONS:
        return [_reason("unknown_action")]
    reasons = []
    if action in IRREVERSIBLE_ACTIONS:
        reasons.append(_reason("irreversible_action", area="irreversible"))
    elif action in policy.actions:
        reasons.append(_reason("configured_action", area="custom"))
    if action == "push":
        branch = spec.get("branch")
        if (not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", branch)
                or ".." in branch or "//" in branch or branch.endswith(("/", ".", ".lock")) or branch in {"HEAD", "@"}):
            reasons.append(_reason("unknown_action"))
        elif _protected_branch(branch, policy):
            reasons.append(_reason("protected_push", area="irreversible"))
    return reasons


def _protected_branch(branch: str, policy: guardrails.Policy) -> bool:
    name = branch.removeprefix("refs/heads/")
    if name == "main" or name.startswith(("stage/", "deploy/")):
        return True
    return any(name.startswith(rule[:-1]) if rule.endswith("/*") else name == rule for rule in policy.branches)


def assess_task(spec: dict, *, project_kind: str = "nabla", extra_paths: tuple[str, ...] = (),
                policy: guardrails.Policy | None = None) -> dict:
    try:
        policy = _policy(policy)
        if project_kind not in {"nabla", "other"} or not isinstance(extra_paths, tuple) or not isinstance(policy, guardrails.Policy):
            return _result([_reason("undeterminable")])
        if (not PROTECTED_PATHS or not GENERIC_PATHS or not DEPENDENCY_FILES
                or not all(isinstance(item, str) and item and not item.startswith("!") for item in extra_paths)):
            return _result([_reason("table_unavailable")])
        reasons = _config_refusal(policy) + _actions(spec, policy)
        if not isinstance(spec, dict):
            return _result(reasons or [_reason("undeterminable")])
        paths = []
        for key in ("targets", "ownership"):
            value = spec.get(key)
            if not isinstance(value, list) or not value or not all(isinstance(path, str) for path in value):
                reasons.append(_reason("unknown_ownership"))
            else:
                paths.extend(value)
        table = PROTECTED_PATHS if project_kind == "nabla" else GENERIC_PATHS
        configured = policy.paths if project_kind == "nabla" else ()
        for value in paths:
            # 소유 범위의 와일드카드는 고정 경로가 아니어서 비보호를 증명하지 못한다.
            if any(char in value for char in "*?[]"):
                reasons.append(_reason("unknown_ownership", value))
                continue
            path = _path(value.rstrip("/"))
            candidates = (path, path + "/__scope__")
            areas = {protected_path(item, project_kind=project_kind, extra_paths=extra_paths, policy=policy) for item in candidates}
            for area in areas - {None}:
                reasons.append(_reason("protected_target", path, area=area))
            if any(pattern.lower().startswith(path.lower() + "/") for patterns in table.values() for pattern in patterns):
                reasons.append(_reason("protected_target", path, area="safety"))
            if any(pattern.lower().startswith(path.lower() + "/") for pattern in extra_paths):
                reasons.append(_reason("protected_target", path, area="project"))
            for area, pattern in configured:
                if pattern.lower().startswith(path.lower() + "/"):
                    reasons.append(_reason("protected_target", path, area=area))
        return _result(reasons)
    except Exception:
        return _result([_reason("undeterminable")])


def _areas(policy: guardrails.Policy, *, text: bool = False) -> dict[str, tuple[frozenset[str], tuple[str, ...]]]:
    """영역별 Python 가드 이름과 낱말. 주인이 더한 이름 · 낱말은 그 영역에 붙는다. `text` 는 Python 밖의 글에서 찾을 낱말이다 -
    Python 이름 · 가드 이름 글자는 빠지고 설정 · 플래그 · 비밀 파일의 낱말만 남는다."""
    names: dict[str, set[str]] = {"auth": set(AUTH_NAMES), "secrets": set(), "payment": set(PAYMENT_NAMES)}
    tokens: dict[str, list[str]] = {"auth": list(AUTH_TOKENS if text else AUTH_TOKENS + GUARD_NAME_TOKENS),
                                    "secrets": list(SECRET_TOKENS), "payment": []}
    if text:
        names = {area: set() for area in names}
    for area, name in policy.names:
        names.setdefault(area, set())
        if not text:
            names[area].add(name)
        tokens.setdefault(area, [])
    for area, token in policy.tokens:
        tokens.setdefault(area, []).append(token)
        names.setdefault(area, set())
    return {area: (frozenset(names[area]), tuple(dict.fromkeys(tokens[area]))) for area in names}


def _needle(word: str) -> re.Pattern:
    """낱말 경계 - 글자로 시작하거나 끝나는 낱말은 더 긴 식별자 안에서 찾지 않는다(`_reserve` 는 `_reserved` 가 아니다)."""
    head = r"(?<![\w])" if re.match(r"\w", word) else ""
    tail = r"(?![\w])" if re.search(r"\w$", word) else ""
    return re.compile(head + re.escape(word) + tail)


def _mentions(lines: list[str], words) -> bool:
    patterns = [_needle(word) for word in words]
    return any(pattern.search(line) for line in lines for pattern in patterns)


def _module_area(spelled: str, policy: guardrails.Policy) -> str | None:
    """이 철자가 보호 모듈(보호 경로의 `.py` · 패키지)이나 그 안의 것, 또는 `WRITE_TARGETS` 면 그 영역."""
    parts = spelled.split(".")
    if len(parts) < 2 or parts[0] != "backend" or not all(part.isidentifier() for part in parts):
        return None
    for cut in range(len(parts), 1, -1):
        prefix = ".".join(parts[:cut])
        if prefix in WRITE_TARGETS:
            return WRITE_TARGETS[prefix]
        base = "/".join(parts[:cut])
        for candidate in (base + ".py", base + "/__init__.py"):
            area = protected_path(candidate, policy=policy)
            if area:
                return area
    return None


def _definitions(source: str, module: str, wanted: dict[str, str]) -> dict[str, str]:
    """이 모듈에 사는 보호 정의(`모듈.클래스.함수`)의 정규화한 꼴. 독스트링 · 주석은 꼴에 들지 않는다."""
    if not source or not any(name.startswith(module + ".") for name in wanted):
        return {}
    tree = ast.parse(source)
    found: dict[str, str] = {}
    for scope in surface._scopes(tree)[1:]:
        qualified = module + "." + scope.name
        if qualified in wanted:
            # 같은 이름의 정의가 여럿이면(조건부 정의) 모두 묶는다
            found[qualified] = found.get(qualified, "") + surface.normalized(scope.node)
    return found


def _definition_reasons(path: str, before: str, after: str, policy: guardrails.Policy, ranges: list) -> list[dict]:
    module = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    wanted = dict(PROTECTED_DEFINITIONS)
    for area, (names, _) in _areas(policy).items():
        wanted.update({name: area for name in names if "." in name and name not in wanted})
    old, new = _definitions(before, module, wanted), _definitions(after, module, wanted)
    areas = {wanted[name] for name in set(old) | set(new) if old.get(name) != new.get(name)}
    return [_reason("protected_definition", path, area=area, ranges=ranges) for area in sorted(areas)]


def _python_reasons(path: str, before: str, after: str, policy: guardrails.Policy, ranges: list) -> list[dict]:
    reasons = _definition_reasons(path, before, after, policy, ranges)
    with surface.reuse_parsed():
        try:
            old = Counter(surface.module_writes(before, lambda spelled: _module_area(spelled, policy)))
            new = Counter(surface.module_writes(after, lambda spelled: _module_area(spelled, policy)))
            for area in sorted({area for area, _ in (old - new) + (new - old)}):
                reasons.append(_reason("protected_module_write", path, area=area, ranges=ranges))
        except surface.Unproven:
            reasons.append(_reason("guard_context_unproven", path, area="auth", ranges=ranges))
        for area, (names, tokens) in _areas(policy).items():
            if not names and not tokens:
                continue
            strict = area == "payment" and "strict_cost_door" in policy.extras
            registrations = area == "auth" and bool({"route_changes", "dynamic_calls"} & policy.extras)
            # 이름의 끝 낱말 · 낱말이 두 판 어디에도 없으면 그 영역의 사실은 생길 수 없다(별칭도 같은 파일의 import 글자에서 온다) - 분석을 건너뛴다
            words = {name.rsplit(".", 1)[-1] for name in names} | set(tokens)
            # 인증 영역은 이름과 무관한 사실(인증 상태 읽기 · 미들웨어 · 의존성 칸)도 센다
            words |= {"nabla_auth", "middleware", "dependencies", "dependency_overrides", "Depends", "Security"} if area == "auth" else set()
            if not (strict or registrations or any(word in text for text in (before, after) for word in words)):
                continue
            options = {"cost_facts": strict, "auth_state": area == "auth", "whole": strict or "new_guard_uses" in policy.extras,
                       "route_contexts": "route_changes" in policy.extras}
            try:
                old = surface.analyze(before, set(names), tokens, **options)
                new = surface.analyze(after, set(names), tokens, **options)
            except surface.Unproven:
                reasons.append(_reason("guard_context_unproven", path, area=area, ranges=ranges))
                continue
            codes = surface.difference(old, new, additions=strict or "new_guard_uses" in policy.extras,
                                       middleware=area == "auth", routes=area == "auth" and "route_changes" in policy.extras,
                                       dynamic=area == "auth" and "dynamic_calls" in policy.extras)
            reasons.extend(_reason(code, path, area=area, ranges=ranges) for code in codes)
    return reasons


def _text_reasons(path: str, before: str, after: str, policy: guardrails.Policy, ranges: list, project_kind: str,
                  *, changed_lines: list[str] | None = None) -> list[dict]:
    lines = _changed_lines(before, after) if changed_lines is None else changed_lines
    reasons = []
    if project_kind != "nabla":
        if _mentions(lines, (*PROTECTED_TOKENS, *PROTECTED_NAMES)):
            reasons.append(_reason("protected_token", path, area="auth", ranges=ranges))
        if any(re.search(r"(?i)\b(auth(?:entication|orization)?|password|secret|api[_-]?key|access[_-]?token|deploy|publish|release|migration|billing|payment)\b", line)
               for line in lines):
            reasons.append(_reason("protected_operation", path, area="project", ranges=ranges))
        return reasons
    for area, (_, tokens) in _areas(policy, text=True).items():
        if tokens and _mentions(lines, tokens):
            reasons.append(_reason("protected_token", path, area=area, ranges=ranges))
    for pattern, area, words in LINE_RULES:
        if _matches(path, (pattern,)) and _mentions(lines, words):
            reasons.append(_reason("protected_token", path, area=area, ranges=ranges))
    return reasons


def assess_changes(changes: list[Change], *, spec: dict | None = None, project_kind: str = "nabla",
                   extra_paths: tuple[str, ...] = (), policy: guardrails.Policy | None = None) -> dict:
    """Git에서 얻은 완전한 변경 묶음의 순수 판정. 실패는 기본적으로 승인 필요다."""
    try:
        policy = _policy(policy)
        if project_kind not in {"nabla", "other"} or not isinstance(changes, list) or len(changes) > MAX_FILES:
            return _result([_reason("undeterminable")])
        if not isinstance(extra_paths, tuple) or not all(isinstance(item, str) and item and not item.startswith("!") for item in extra_paths):
            return _result([_reason("table_unavailable")])
        if (not AUTH_NAMES or not PAYMENT_NAMES or not PROTECTED_TOKENS or not PROTECTED_PATHS
                or not isinstance(policy, guardrails.Policy)):
            return _result([_reason("table_unavailable")])
        reasons = _config_refusal(policy)
        if spec is not None:
            reasons += assess_task(spec, project_kind=project_kind, extra_paths=extra_paths, policy=policy)["reasons"]
        total = 0
        for change in changes:
            if not isinstance(change, Change):
                return _result([_reason("undeterminable")])
            path = _path(change.path)
            paths = [path] + ([_path(change.old_path)] if change.old_path else [])
            ruled = _ruled(path, change.old_path, project_kind=project_kind, extra_paths=extra_paths, policy=policy)
            areas = {name: protected_path(name, project_kind=project_kind, extra_paths=extra_paths, policy=policy) for name in paths}
            if any(areas.values()) and not ruled:
                for name, area in areas.items():
                    if area:
                        reasons.append(_reason("protected_path", name, area=area))
                # 비밀 경로는 내용을 읽을 필요가 없다. Git 리더도 같은 규칙으로 blob을 건너뛴다.
                continue
            if ruled:
                # 내용 규칙은 증명할 때만 맑다 - 증거가 하나라도 모자라면 보통의 보호 경로다
                if not _ruled_change_clear(change):
                    reasons.append(_reason("protected_path", path, area=areas[path] or "auth"))
                continue
            if (not change.complete or not re.fullmatch(r"(?:[AMD]|[RC](?:100|\d{1,2}))", change.status)
                    or change.status[:1] in {"R", "C"} and not change.old_path):
                reasons.append(_reason("undeterminable", path))
                continue
            modes = {change.old_mode, change.new_mode} - {"000000"}
            if not modes <= {"100644", "100755"} or len(modes) > 1:
                reasons.append(_reason("undeterminable", path))
                continue
            if all(_media(name, policy, project_kind) for name in paths):
                # 그림 · 글꼴은 실행되지 않는다 - 내용은 Git 리더도 읽지 않는다
                continue
            data = [value for value in (change.before, change.after) if value is not None]
            total += sum(len(value) for value in data)
            if (not data or total > MAX_TOTAL_BYTES or any(not isinstance(value, bytes) or len(value) > MAX_FILE_BYTES for value in data)
                    or any(b"\0" in value for value in data)):
                reasons.append(_reason("undeterminable", path))
                continue
            if change.status == "M" and (change.before is None or change.after is None):
                reasons.append(_reason("undeterminable", path))
                continue
            try:
                before, after = (change.before or b"").decode("utf-8"), (change.after or b"").decode("utf-8")
            except UnicodeDecodeError:
                reasons.append(_reason("undeterminable", path))
                continue
            diff_cache: dict[str, Any] = {}

            def _ensure_diff() -> tuple[list[str], list[str], list[tuple[str, int, int, int, int]]]:
                if "opcodes" not in diff_cache:
                    old_lines, new_lines = before.splitlines(), after.splitlines()
                    diff_cache["old"] = old_lines
                    diff_cache["new"] = new_lines
                    diff_cache["opcodes"] = _opcodes(old_lines, new_lines)
                return diff_cache["old"], diff_cache["new"], diff_cache["opcodes"]

            def _get_ranges() -> list[dict]:
                if "ranges" not in diff_cache:
                    _, _, ops = _ensure_diff()
                    diff_cache["ranges"] = _ranges_from_opcodes(ops)
                return diff_cache["ranges"]

            def _get_changed_lines() -> list[str]:
                if "changed" not in diff_cache:
                    old_lines, new_lines, ops = _ensure_diff()
                    diff_cache["changed"] = _changed_lines_from_opcodes(old_lines, new_lines, ops)
                return diff_cache["changed"]

            if change.diff is not None:
                if len(change.diff.encode("utf-8")) > MAX_DIFF_BYTES or not _validate_patch(before, after, change.diff):
                    reasons.append(_reason("undeterminable", path))
                    continue
            if PurePosixPath(path).name == ".gitignore" and any(
                    any(token in line for token in GITIGNORE_TOKENS) for line in _get_changed_lines()):
                reasons.append(_reason("protected_token", path, area="secrets", ranges=_get_ranges()))
            if (path == "AGENTS.md" and project_kind == "nabla" and "agents_invariants" in policy.extras
                    and _invariants(before) != _invariants(after)):
                reasons.append(_reason("protected_invariants", path, area="safety", ranges=_get_ranges()))
            extension = PurePosixPath(path).suffix.lower()
            if extension in PROSE_EXTENSIONS:
                continue
            if project_kind == "nabla" and is_test_path(path) and "test_files" not in policy.extras:
                continue
            if PurePosixPath(path).name in {".gitignore", ".gitattributes", ".editorconfig"}:
                extension = PurePosixPath(path).name
            if extension == ".py" and project_kind == "nabla":
                try:
                    py_reasons = _python_reasons(path, before, after, policy, [])
                except (SyntaxError, ValueError, RecursionError, MemoryError):
                    reasons.append(_reason("undeterminable", path, ranges=_get_ranges()))
                else:
                    if py_reasons:
                        file_ranges = _get_ranges()
                        for item in py_reasons:
                            item["ranges"] = file_ranges
                        reasons.extend(py_reasons)
            elif project_kind == "nabla" or extension in TEXT_EXTENSIONS or extension == ".py":
                text_reasons = _text_reasons(path, before, after, policy, [], project_kind, changed_lines=_get_changed_lines())
                if text_reasons:
                    file_ranges = _get_ranges()
                    for item in text_reasons:
                        item["ranges"] = file_ranges
                    reasons.extend(text_reasons)
            else:
                reasons.append(_reason("undeterminable", path, ranges=_get_ranges()))
        return _result(reasons)
    except Exception:
        return _result([_reason("undeterminable")])


def _git(repo: Path, *args: str) -> bytes:
    """외부 diff와 textconv 및 훅을 끄고 Git 데이터만 읽는다. 오류에 값을 싣지 않는다."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    command = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
               "-C", str(repo), *args]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                            timeout=GIT_TIMEOUT, check=False)
    if result.returncode or len(result.stdout) > MAX_TOTAL_BYTES:
        raise ValueError("Git evidence is unavailable")
    return result.stdout


def _oid(raw: bytes) -> str:
    value = raw.decode("ascii").strip()
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value):
        raise ValueError("Invalid Git object")
    return value


def _skip_blob(path: str, old_path: str | None, *, project_kind: str, extra_paths: tuple[str, ...], policy: guardrails.Policy) -> bool:
    """읽지 않는 blob - 보호 경로(내용 규칙이 있는 경로는 이름이 그대로일 때 읽는다)와 미디어."""
    names = [name for name in (path, old_path) if name]
    if any(protected_path(name, project_kind=project_kind, extra_paths=extra_paths, policy=policy) for name in names):
        return not _ruled(path, old_path, project_kind=project_kind, extra_paths=extra_paths, policy=policy)
    return all(_media(name, policy, project_kind) for name in names)


def git_changes(repo: Path, head: str, *, fetch: bool = True, expected_main: str | None = None,
                project_kind: str = "nabla", extra_paths: tuple[str, ...] = (),
                policy: guardrails.Policy = guardrails.DEFAULT) -> list[Change]:
    """작업 트리는 읽지 않는다. fetch를 생략하면 호출자가 확인한 최신 main SHA가 필요하다."""
    if not isinstance(head, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", head):
        raise ValueError("A full Git head is required")
    if fetch:
        _git(repo, "fetch", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main")
    elif expected_main is None:
        raise ValueError("Fresh main evidence is required")
    main = _oid(_git(repo, "rev-parse", "--verify", "refs/remotes/origin/main^{commit}"))
    if expected_main is not None and main != expected_main:
        raise ValueError("The main evidence is stale")
    if _oid(_git(repo, "rev-parse", "--verify", head + "^{commit}")) != head:
        raise ValueError("Invalid head evidence")
    base = _oid(_git(repo, "merge-base", main, head))
    names = _git(repo, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "-M", base, head).split(b"\0")
    raw = _git(repo, "diff", "--no-ext-diff", "--no-textconv", "--raw", "--no-abbrev", "-z", "-M", base, head).split(b"\0")
    if names[-1] != b"" or raw[-1] != b"":
        raise ValueError("Incomplete Git evidence")
    entries, index = [], 0
    while index < len(raw) - 1:
        metadata = raw[index].decode("ascii").split()
        if len(metadata) != 5 or not metadata[0].startswith(":"):
            raise ValueError("Invalid Git change")
        old_mode, new_mode, old_blob, new_blob, status = metadata
        index += 1
        path = _path(raw[index].decode("utf-8"))
        index += 1
        old_path = None
        if status[:1] in {"R", "C"}:
            old_path, path = path, _path(raw[index].decode("utf-8"))
            index += 1
        entries.append((path, old_path, status, old_mode[1:], new_mode, old_blob, new_blob))
    if len(entries) > MAX_FILES:
        raise ValueError("Too many Git changes")
    expected = []
    changes, total = [], 0
    for path, old_path, status, old_mode, new_mode, old_blob, new_blob in entries:
        expected.extend([status.encode(), *([old_path.encode("utf-8")] if old_path else []), path.encode("utf-8")])
        protected = _skip_blob(path, old_path, project_kind=project_kind, extra_paths=extra_paths, policy=policy)
        data = []
        for blob, mode in ((old_blob, old_mode), (new_blob, new_mode)):
            if protected or mode == "000000" or set(blob) == {"0"}:
                data.append(None)
                continue
            if mode not in {"100644", "100755"}:
                data.append(b"")
                continue
            size = int(_git(repo, "cat-file", "-s", blob).strip())
            total += size
            if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                raise ValueError("Git evidence is too large")
            data.append(_git(repo, "cat-file", "blob", blob))
        if not protected and old_path:
            # 옛 이름과 새 이름을 독립된 파일로 판정한다. 두 이름 중 보호 경로가 있으면 blob 자체를 읽지 않는다.
            pieces = [(old_path, data[0], None, "D", old_mode, "000000"),
                      (path, None, data[1], "A", "000000", new_mode)]
        else:
            pieces = [(path, *data, status, old_mode, new_mode)]
        for name, old, new, kind, previous_mode, next_mode in pieces:
            diff = None
            if not protected:
                patch = _git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--unified=0", base, head, "--", name)
                if len(patch) > MAX_DIFF_BYTES:
                    raise ValueError("Git diff is too large")
                diff = patch.decode("utf-8")
            changes.append(Change(name, old, new, status=kind, old_path=old_path if protected else None,
                                  old_mode=previous_mode, new_mode=next_mode, diff=diff))
    if names[:-1] != expected:
        raise ValueError("Git evidence does not agree")
    return changes


def judge(repo: Path, head: str, *, spec: dict | None = None, fetch: bool = True, expected_main: str | None = None,
          project_kind: str = "nabla", extra_paths: tuple[str, ...] = (), policy: guardrails.Policy | None = None) -> dict:
    try:
        policy = _policy(policy)
        changes = git_changes(repo, head, fetch=fetch, expected_main=expected_main,
                              project_kind=project_kind, extra_paths=extra_paths, policy=policy)
        return assess_changes(changes, spec=spec, project_kind=project_kind, extra_paths=extra_paths, policy=policy)
    except Exception:
        return _result([_reason("undeterminable")])
