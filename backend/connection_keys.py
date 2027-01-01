"""연결 열쇠(connection key) — 연결 하나에 묶인 API 자격의 발급 · 회전 · 철회와 검증(D201, PRD #114 의 PR L1).

지금까지 `nabla mcp` 다리는 전역 API 토큰 하나를 쥐고 어느 연결 ID 로도 서버를 불렀다. 연결 ID 는 인증이 아니라 범위와 기록의 이름이라
(`backend/tasks.py` 머리글) 토큰을 쥔 다리는 자기 연결 밖의 문서에도, `POST /api/structures` · `/api/runs*` · 승인 같은 넓은 문에도 닿을 수
있었다. 열쇠는 그 경계를 연결마다 나눈다 — 열쇠를 든 쪽은 **자기 연결의 문**(`ROUTES`)만 열 수 있다. 전역 토큰은 로컬 화면과 기존 stdio 경로의
호환으로 그대로 남는다(없앨 시점은 열린 질문이다 — PRD Q4, 여기서 정하지 않는다).

- **형식.** `nck_` + `secrets.token_urlsafe(32)`(43자 · 256비트) = 47자. 헤더 `X-Nabla-Connection-Key` 로 보낸다. `Authorization: Bearer` 는 전역
  토큰의 자리로 그대로 둔다.
- **저장.** 데이터 뿌리의 `config/connection-keys.json` 한 파일(gitignore · 비공개 폴더 · 0600) — 연결 ID → 해시와 시각. Nabla 가 쓰는 어느 파일에도
  (저장소 · 감사 · 연결 문서) 원문이 없고 그 일부(접두 · 끝)도 없다. 원문은 발급 · 회전의 결과에 **한 번** 나온다. 연결 문서
  (`inbox/connections/<id>.json`)는 고치지 않는다 — CLI `--json` 이 찍고 API 가 돌려주고 다리가 읽는 문서라 거기에 칸을 더하면 새는 길만 는다.
- **검증.** 요청마다 저장소와 연결 문서를 다시 읽는다(캐시 없음 — 회전 · 철회가 바로 다음 요청부터 물어야 하고, mtime 캐시는 같은 틱 · 같은 크기의
  재작성을 놓칠 수 있다). 낸 열쇠의 해시를 모든 레코드와 `hmac.compare_digest` 로 견주고(일찍 끝내지 않는다), 맞은 연결의 문서가 있고 · 철회되지
  않았고 · `created_at` 이 레코드가 묶은 값과 같을 때만 그 문서를 돌려준다. 마지막 조건이 지웠다가 같은 ID 로 다시 만든 연결이 옛 열쇠를 물려받는
  것을 막는다. 하나라도 틀리면 None 이고 호출자는 그것을 "자격 없음" 으로 다룬다(기존 401).
- **열린 문.** 열쇠는 `ROUTES` 의 행만 연다 — MCP 다리(`task_delegation` · `memory/mcp_tools` · `hermes_import/mcp`)가 부르는 호출이다. 행은 URL 의
  모양이 아니라 **앱이 그 요청을 보낼 라우트**다: 메서드와, FastAPI 가 그 라우트의 경로로 알리는 템플릿(`include_router` 의 접두까지 합친
  `/api/tasks/{task_id}`). `dispatched_route` 가 라우터와 같은 규칙(등록 순서대로 첫 FULL 일치)으로 그 라우트를 찾고 `authorize` 가 표를 본다.
  경로를 정규식으로 다시 맞추면 `{param}` 라우트와 겹친 고정 라우트가 그 자리의 값으로 읽혀 표를 넘는다(`GET /api/registry/roster/scan` 이
  `{agent_id}` 의 "scan" 이 된다) — 라우터가 고정 라우트로 보내면 표에도 그 이름으로 나타나 표 밖이 된다. Mount · Host · 정적 화면처럼 다른 앱이 받는
  요청과 HEAD · 메서드 불일치(405)도 표 밖이다. 행마다 그 연결의 것인지(경로 조각 · `connection` 쿼리 · 본문의 `connection`)를 먼저 재고, 그다음에
  **그 행을 부르는 도구 묶음의 능력**(`capabilities`)과 허용 목록을 잰다. 열쇠 발급 · 연결 수정 · 승인 · 게이트 · `/api/runs*` · `POST /api/structures` ·
  설정은 표에 없으니 403 이다. `require_human` 은 모르는 자격 종류를 사람으로 치지 않으므로 열쇠는 그 문도 못 지난다.
- **모든 행이 능력을 선언한다.** 행은 그 라우트를 부르는 MCP 도구 묶음(`backend/mcp/groups.py`)의 능력을 적는다 — 여러 묶음이 부르면 합집합이다(프로필 읽기는
  `delegate` 의 `list_agents` 와 `orchestrate` 의 `get_agent_profile` 이 부르니 둘 다). 연결이 그 가운데 하나라도 쓸 수 있을 때만 행이 열린다 — `can` 이 참이고
  그 연결 종류가 켤 수 있는 능력일 때(`capability_on`)다. 다리의 `ToolSession` 이 도구마다 하는 검사를 서버가 같은 기준으로 한 번 더 하는 것이다. 선언이 빠진 행은
  다리의 도구 목록에 없는 문을 열쇠에게 연다: 개인 연결의 열쇠가 Task 문을 열면 사람이 보고에서 위임한 Task 의 후속이 Inbox 승인 없이 시작되고(`tasks._can_run`),
  원시 Task 문서가 담당 업무별 `share_results` 를 건너뛰고, 꺼진 `report` · `orchestrate` 가 API 거절로 이어지지 않는다(D201). 그래서 선언은 필수이고(`Route` 에
  기본값이 없다) `_check_declared` 가 import 때 빈 선언 · 모르는 모양 · 중복을 거절한다. 어떤 능력도 요구하지 않는 행은 연결 문서(`ALWAYS`) 하나뿐이다 — 다리가
  도구마다 · `tools/list` 마다 읽는 문서라 능력이 하나도 켜지지 않은 연결에도 열려야 하고, 연결 ID 로 묶여 자기 문서만 돌려준다.
- **실패는 닫힌다.** 저장소가 없거나 깨졌거나 모양이 틀리면 모든 열쇠가 거절되고(발급 · 회전은 새로 쓴다), 모양이 틀린 해시는 비교하지 않는다.
- **한계.** 같은 OS 계정에서 도는 프로세스는 `config/api-token` 도 열쇠 파일도 읽을 수 있다(D163 이 적은 한계 그대로) — 열쇠는 정직한 다리가 넓은
  문을 실수로 · 프롬프트 주입으로 쓰지 못하게 하는 장치이지 같은 계정의 악성 프로세스를 막는 장치가 아니다.
- **가벼운 모듈.** `nabla mcp call` 클라이언트가 `HEADER` · `read_key_file` 만 쓰려고 이 모듈을 읽는다 — 최상위 import 는 표준 라이브러리뿐이고
  서버 쪽 모듈(storage · tasks · audit …)과 starlette · fastapi 는 함수 안에서 늦게 읽는다(`backend/cli.py` 의 G11).

오류는 `tasks.TaskError` 의 하위(상태 코드를 든다)이고 문장은 영어이며 열쇠 · 해시 · 파일 경로를 싣지 않는다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, NamedTuple, Optional

SCHEMA = 1
HEADER = "X-Nabla-Connection-Key"
PREFIX = "nck_"
KEY_RE = re.compile(r"^nck_[A-Za-z0-9_-]{43}$")
BODY_LIMIT = 1_048_576          # 본문을 묶는 경로에서 미들웨어가 버퍼에 담아 주는 바이트 상한(넘으면 413)

# 거절 문장 셋 — 값(열쇠 · 연결 ID · 경로)을 되비추지 않는다
WRONG_CONNECTION = "A connection key can act only for its own connection"
NOT_AN_ENDPOINT = "A connection key cannot use this endpoint"
NOT_ENABLED = "This connection is not allowed to use this endpoint"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_LOCK_NAME = "connection-keys.lock"
_FILE_MAX = 4096                # 열쇠 파일은 한 줄이다(UTF-16 + BOM + CRLF 도 100바이트 안쪽) — 큰 파일을 통째로 읽지 않는다
_UNREADABLE = "Could not read the connection key file"
_BAD_CONTENT = "The connection key file must hold one Nabla connection key"
_BAD_ID = "Connection IDs are 1-64 lowercase letters, digits or hyphens, starting with a letter or digit"


class KeyFileError(ValueError):
    """열쇠 파일을 읽지 못했거나 열쇠 한 개가 아니다 — 메시지는 고정 문장이고 경로도 파일 내용도 싣지 않는다."""


def looks_like_key(value: Any) -> bool:
    """열쇠 값처럼 생겼는가 — 명령줄 인자에 파일 경로 대신 열쇠 자체가 온 것을 알아보는 데 쓴다(앞뒤 공백은 무시)."""
    return isinstance(value, str) and KEY_RE.fullmatch(value.strip()) is not None


def read_key_file(path: Any) -> str:
    """열쇠 파일 → 열쇠. 파일은 열쇠 한 개뿐이다. Windows PowerShell 5.1 의 `>` 는 BOM 이 붙은 UTF-16 으로 쓰므로 BOM 으로 인코딩을 고른다
    (UTF-16 BOM → utf-16, 그 밖에는 BOM 이 있어도 없어도 되는 UTF-8). 개행 · 공백은 걷는다. 오류 문장은 고정이다 — 경로도 내용도 싣지 않고
    원래 예외도 잇지 않는다(`from None` — 트레이스백에 경로 · 바이트가 실리지 않게)."""
    try:
        with open(Path(path), "rb") as handle:
            raw = handle.read(_FILE_MAX + 1)
    except (OSError, ValueError, TypeError):
        raise KeyFileError(_UNREADABLE) from None
    if len(raw) > _FILE_MAX:
        raise KeyFileError(_BAD_CONTENT)
    try:
        text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig").strip()
    except UnicodeError:
        raise KeyFileError(_UNREADABLE) from None
    if KEY_RE.fullmatch(text) is None:
        raise KeyFileError(_BAD_CONTENT)
    return text


# ── 열린 문(허용 목록) ────────────────────────────────────────────────
#: 어떤 능력도 요구하지 않는 행의 선언 값 — 연결 문서 읽기(`GET /api/connections/{conn_id}`) 한 행만 쓴다. 다른 이름과 섞을 수 없다(`_check_declared`).
ALWAYS = "always"
_CAPABILITY_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")        # `mcp/groups.py` 의 능력 이름 규칙 — 그 이름이 실제로 있는지는 거기서(시험이) 잰다


class Route(NamedTuple):
    """허용 목록의 한 행 — 앱이 요청을 **보낼 라우트** 하나. `template` 은 FastAPI 가 그 라우트의 경로로 알리는 문자열 그대로다(`include_router` 의
    접두까지 합친 `/api/tasks/{task_id}`). `bind` 는 이 행이 요청을 그 연결에 묶는 방법이다 — `path`(경로 조각 `param` 이 연결 ID) ·
    `query`(`connection` 쿼리가 정확히 하나) · `body`(JSON 본문의 `connection`) · `agent` / `team`(경로 조각 `param` 이 연결의 허용 목록 안) ·
    None(연결을 가리키는 칸이 없다 — 능력만 본다). `param` 은 path · agent · team 행에서 그 경로 조각의 이름이고 그 밖에는 None 이다.

    `capabilities` 는 **필수**다(기본값이 없어 행이 빼먹을 수 없다) — 이 라우트를 부르는 MCP 도구 묶음의 능력 이름(`backend/mcp/groups.py` 의 `CAPABILITIES`)이고
    여러 묶음이 부르면 합집합이다. 연결이 그 가운데 하나라도 쓸 수 있어야 행이 열린다(`capability_on` — `can` 이 참이고 연결 종류가 켤 수 있는 능력, D201).
    능력을 요구하지 않는 행은 `(ALWAYS,)` 하나뿐이다."""
    method: str
    template: str
    bind: Optional[str]
    capabilities: tuple[str, ...]
    param: Optional[str] = None


#: 열쇠가 여는 라우트의 전부. 템플릿은 앱의 라우트와 글자까지 같아야 한다 — 서버 시험이 `create_app()` 의 라우트와 대조한다. 능력(`capabilities`)은 그 라우트를
#: 실제로 부르는 도구 묶음의 것과 같아야 한다 — 다리 시험(`tests/surface/test_connection_keys_bridge.py`)이 진짜 다리의 호출로 대조해서 빠진 선언 · 남는 선언이
#: 빨개진다. 새 다리 호출이 생기면 여기에 한 줄(과 그 호출을 하는 묶음의 능력)을 더하고 시험의 표(`tests/model/test_connection_keys.py`)도 같이 늘린다 — 표 밖은
#: 403 이다. 일부러 뺀 것: 연결 목록 · 연결 수정 · 철회 · `/api/connections/{conn_id}/key*`(열쇠 발급은 사람만), 승인 · 반려 · 게이트, `/api/runs*`,
#: `POST /api/structures`, 설정, `POST /api/hermes-import/import`(`require_human` 이라 열쇠가 어차피 못 지난다), WebSocket(터미널 스트림 포함 - 화면은 `GET /api/terminals/{sid}` 로 읽는다),
#: `POST /api/terminals/close-all`(열쇠는 자기 터미널을 하나씩만 닫는다).
ROUTES = (
    # 연결 문서 — 다리가 도구마다 · `tools/list` 마다 읽는다. 능력이 하나도 켜지지 않은 연결에도 열려야 해서 이 행만 `ALWAYS` 다
    Route("GET", "/api/connections/{conn_id}", "path", (ALWAYS,), "conn_id"),
    # 연결 초안 팀 — `team_drafts` 묶음(list_teams · get_team · validate_team · save_team)
    Route("GET", "/api/connections/{conn_id}/teams", "path", ("team_drafts",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/teams", "path", ("team_drafts",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/teams/validate", "path", ("team_drafts",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/teams/{team_id}", "path", ("team_drafts",), "conn_id"),
    # 실행 요청(D472) — `team_drafts` 묶음의 `request_team_run`(personal 연결만 부른다). Task 하나를 사람의 승인 대기로 쓸 뿐 run 을 만들지 않는다 - 승인은 표 밖(`require_human`)
    Route("POST", "/api/connections/{conn_id}/teams/{team_id}/run-requests", "path", ("team_drafts",), "conn_id"),
    # 옛 이름 `…/squads*`(D501) - 같은 능력으로 연다. 옛 MCP 도구(`list_squads` …)가 부르는 주소다.
    Route("GET", "/api/connections/{conn_id}/squads", "path", ("team_drafts",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/squads", "path", ("team_drafts",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/squads/validate", "path", ("team_drafts",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/squads/{squad_id}", "path", ("team_drafts",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/squads/{squad_id}/run-requests", "path", ("team_drafts",), "conn_id"),
    # 앱 연결 요청(Apps — agent-apps-gallery PRD §5.1) — `apps_request` 묶음의 `request_app_connect`(personal 연결만). 대기 기록 하나를 쓸 뿐이고 승인 · 로그인은 표 밖(브라우저 세션만)
    Route("POST", "/api/connections/{conn_id}/app-requests", "path", ("apps_request",), "conn_id"),
    # 봇 대화(D587) — `chat_operate` 묶음(chat_agents · chat_list · chat_start · chat_get · chat_send · chat_stop). 경로의 연결 id 로 묶고, 남의 대화는 처리기가 없는 것과 같은
    # 404 로 답한다(`chat_operate._owned`). 지시는 사람의 승인 뒤에만 돈다 - 사람의 승인 · 거절 · 멈춤(`/api/chat/sessions/{sid}/…`)은 표 밖이다(열쇠는 그 문에 닿지 못한다)
    Route("GET", "/api/connections/{conn_id}/chat/agents", "path", ("chat_operate",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/chat/sessions", "path", ("chat_operate",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/chat/sessions", "path", ("chat_operate",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/chat/sessions/{sid}", "path", ("chat_operate",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/chat/sessions/{sid}/messages", "path", ("chat_operate",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/chat/sessions/{sid}/stop", "path", ("chat_operate",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/chat/sessions/{sid}/settle", "path", ("chat_operate",), "conn_id"),
    # Nabla network(D592) — `messages` 묶음(list_team · send_message · check_inbox · message_status)과 다리의 안 읽음 줄(`GET …/network/inbox`). 경로의 연결 id 로 묶고, 받는 이의
    # 범위는 처리기가 다시 잰다(`network_mail.resolve` — 범위 밖은 있는지도 말하지 않는다). 주인의 대화 열기(`/api/chat/sessions/{sid}/network`)는 표 밖이다(열쇠는 그 문에 닿지 못한다)
    Route("GET", "/api/connections/{conn_id}/network/team", "path", ("messages",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/network/messages", "path", ("messages",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/network/messages", "path", ("messages",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/network/inbox", "path", ("messages",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/network/inbox", "path", ("messages",), "conn_id"),
    # 구조화된 에이전트 인계 꾸러미 — `handoffs` 묶음(get_handoff_pack · submit_handoff · respond_handoff). 경로의 연결 id 로 묶고 같은 구역(tenant) 안에서만 읽고 쓴다
    Route("GET", "/api/connections/{conn_id}/handoffs", "path", ("handoffs",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/handoffs", "path", ("handoffs",), "conn_id"),
    # 받는 쪽의 받아들이기 · 거절, 보낸 쪽의 거두기(D741 `respond_handoff`) - 같은 연결 묶음 · 같은 구역
    Route("POST", "/api/connections/{conn_id}/handoffs/{handoff_id}/respond", "path", ("handoffs",), "conn_id"),
    # 에이전트 목록 · 등록 · 팀 만들기 · 일 맡기기 · PC Home 잇기(D754 · D926)와 계정 · 컴퓨터의 맥락(D870) — `agents` 묶음(workspace_overview · agents_list · agent_create · team_create · agent_invoke · pc_pair)
    Route("GET", "/api/connections/{conn_id}/overview", "path", ("agents",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/agents", "path", ("agents",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/agents", "path", ("agents",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/agents/teams", "path", ("agents",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/agents/invoke", "path", ("agents",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/agents/pc", "path", ("agents",), "conn_id"),
    # 코딩 스레드(D761) — `threads` 묶음(thread_agents · thread_list · thread_start · thread_get · thread_send · thread_archive · thread_stop). 경로의 연결 id 로 묶고, 허락한
    # 폴더 밖의 스레드는 처리기가 없는 것과 같은 404 로 답한다(`assistant_threads`)
    Route("GET", "/api/connections/{conn_id}/threads/agents", "path", ("threads",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/threads", "path", ("threads",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/threads", "path", ("threads",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/threads/{thread_id}", "path", ("threads",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/threads/{thread_id}/messages", "path", ("threads",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/threads/{thread_id}/archive", "path", ("threads",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/threads/{thread_id}/stop", "path", ("threads",), "conn_id"),
    # 맡은 프로젝트(D813)와 조직의 할 일(D895). 할 일은 담당이 아니어도 쓸 수 있다.
    # 허락받지 않은 폴더와 혼자 쓰지 않는 조직의 할 일은 없는 것과 같은 404다.
    Route("GET", "/api/connections/{conn_id}/managed-projects", "path", ("threads",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/managed-projects", "path", ("threads",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/managed-projects/{project_id}", "path", ("threads",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/managed-projects/{project_id}/reports", "path", ("threads",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/managed-projects/{project_id}/todos", "path", ("threads",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/managed-projects/{project_id}/todos", "path", ("threads",), "conn_id"),
    # dev loop(D629) — `dev_loop` 묶음(project_list · project_get · project_add · worktree_create). 경로의 연결 id 로 묶고, 다른 연결이 시작한 잡 · 다른 연결의 request_id 는
    # 처리기가 없는 것과 같은 404 로 답한다(`dev_loop`). GitHub 저장소 만들기 · 준비 명령 · worktree 뿌리 설정 · worktree 지우기는 표 밖이다(사람의 브라우저 세션만 - `projects_api`)
    Route("GET", "/api/connections/{conn_id}/projects", "path", ("dev_loop",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/projects", "path", ("dev_loop",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/projects/jobs/{job_id}", "path", ("dev_loop",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/projects/{project_id}", "path", ("dev_loop",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/worktrees", "path", ("dev_loop",), "conn_id"),
    # MCP Events 의 구독(D497 · D499) — 능력 `events`(personal 만, 기본 꺼짐, 켜기는 브라우저 세션). 도구 묶음이 없는 능력이라 다리의 MCP `events/*` 가 부른다
    # (`task_delegation.event_types` · `event_subscribe` · `event_unsubscribe`). 경로의 연결 id 로 묶고, 처리기가 그 연결의 열쇠인지 다시 잰다(`pa_wake_api._own_connection`).
    # 사람의 webhook 등록 · 호스트 허락 · 구독 지우기(`/api/pa-wake/*`)는 표 밖이다
    Route("GET", "/api/connections/{conn_id}/event-types", "path", ("events",), "conn_id"),
    Route("PUT", "/api/connections/{conn_id}/event-subscriptions", "path", ("events",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/event-subscriptions/remove", "path", ("events",), "conn_id"),
    # 채팅 엔진(D648 · D649) — 능력 `chat_engine`(local 만, 기본 꺼짐). 도구 묶음이 없는 능력이라 Nabla 의 다리가 아니라 엔진(포크)이 부른다 - 특화 에이전트 목록 ·
    # 오버레이 · 비용 문 · 기억 · 스킬 · Inbox. 경로의 연결 id 로 묶고, 처리기(`chat_engine_api._connection`)가 루프백 · 그 연결의 열쇠 · 능력을 다시 잰다.
    # 사람의 쪽(`/api/engine/*` - 켜기 · 위임 스위치 · 만들기 · embed)은 표 밖이다(열쇠는 그 문에 닿지 못한다)
    Route("GET", "/api/connections/{conn_id}/engine/agents", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/share", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/share/reports", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/service/reports", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/service/reports/{report_id}", "path", ("chat_engine",), "conn_id"),
    Route("PATCH", "/api/connections/{conn_id}/engine/service/reports/{report_id}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/overlay", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/admit", "path", ("chat_engine",), "conn_id"),
    # 턴 사용량 보고(계약 4.3b, D671) - 끝난 provider 턴의 토큰 수. 관측이지 입구가 아니다(비용 문을 지나지 않는다). 처리기가 같은 문(`_connection`)을 다시 잰다
    Route("POST", "/api/connections/{conn_id}/engine/usage", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/memory/search", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/memory", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/memory/{memory_id}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/memory/{memory_id}/ask", "path", ("chat_engine",), "conn_id"),
    Route("DELETE", "/api/connections/{conn_id}/engine/memory/{memory_id}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/skills/search", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/skills", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/skills/{name}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/tools/search", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/tools", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/tools/{id}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/tools/call", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/inbox", "path", ("chat_engine",), "conn_id"),
    # 설계 어시스턴트의 설계 도구(계약 4.5, D650 · D652) - 엔진이 띄운 stdio 띄우개(`backend/mcp/engine_launch.py`)가 같은 열쇠로 부른다. 처리기가 그 어시스턴트의
    # 스레드인지 · 어시스턴트가 켜져 있는지를 더 잰다. 계획 승인(`/api/engine/design/plans*`)은 표 밖이다(사람 확인 문)
    Route("GET", "/api/connections/{conn_id}/engine/design/tools", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/design/tools/{name}", "path", ("chat_engine",), "conn_id"),
    # 앱 중계(D661 2) - 켜지고 연결된 앱이 있는 특화 에이전트의 세션이 띄운 stdio 중계(`backend/mcp/engine_launch.py --server apps`)가 같은 열쇠로 부른다. 처리기가
    # 그 에이전트가 엔진에서 돌 수 있는지 · 그 오버레이가 중계를 실어 준 스레드인지를 더 잰다(`chat_engine_apps`). 앱 토큰은 Nabla 쪽의 다리만 읽는다
    Route("GET", "/api/connections/{conn_id}/engine/apps/tools", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/apps/tools/{name}", "path", ("chat_engine",), "conn_id"),
    # 팀 실행 요청(계약 4.6, D655) - 엔진의 에이전트가 사람이 엔진 연결에 허락한 팀의 실행을 청하고(D472 의 Task 를 승인 대기로 쓸 뿐 run 을 만들지 않는다) 그 요청 · run 을
    # 읽고 멈춘다. 처리기가 부른 에이전트가 낸 엔진 요청인지 다시 잰다(아니면 404). 승인 · 거절(`/api/tasks/{task_id}/approve|reject`)은 표 밖이다(브라우저 세션만)
    Route("GET", "/api/connections/{conn_id}/engine/teams", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/squads", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/teams/{team_id}/run-requests", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/squads/{squad_id}/run-requests", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/run-requests/{request_id}", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/runs/{run_id}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/runs/{run_id}/cancel", "path", ("chat_engine",), "conn_id"),
    # Chat 에 쓸 엔진(계약 4.8, D672) - 엔진의 `NablaEngineRegistry` 가 같은 열쇠로 읽어 provider instance 를 켜고 끈다. 사람의 스위치(`/api/engine/engines*`)는 표 밖이다
    Route("GET", "/api/connections/{conn_id}/engine/engines", "path", ("chat_engine",), "conn_id"),
    # 설계 어시스턴트의 모델 중계 토큰(D673) - 엔진의 Del 이 쓰는 Codex 의 토큰 명령(`backend/del_relay_token.py`)이 같은 열쇠로 부른다. 짧은 토큰 하나를 낸다 -
    # 그 토큰은 중계(`/api/del-relay/v1/*`, 미들웨어 밖의 처리기 문)만 연다. 처리기가 루프백 · 그 연결의 열쇠 · 능력을 다시 잰다(`chat_engine_api._connection`)
    Route("POST", "/api/connections/{conn_id}/engine/del/relay-token", "path", ("chat_engine",), "conn_id"),
    # 조직 메시지 엔진 제어면(계약 4.9, D677 - 멀티플레이 M2) - 엔진의 조직 도구(`nabla_org_sessions` · `nabla_org_messages`)가 같은 열쇠로 부른다.
    # 처리기가 루프백 · 그 연결의 열쇠 · 능력과 조직 스레드 소속을 다시 잰다(`people_org_messages_api`)
    Route("GET", "/api/connections/{conn_id}/engine/org/threads", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/org/sessions", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/org/messages", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/org/notices", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/org/notices", "path", ("chat_engine",), "conn_id"),
    # 멀티플레이 M3(D678, 포크 계약 4.9) - 조직 스레드의 작업 클레임 도구(`nabla_org_claims` · `nabla_org_claim` · `nabla_org_claim_release`).
    # 처리기가 루프백 · 그 연결의 열쇠 · 능력(`chat_engine_api._connection`)과 조직 스레드(`people_org_context.thread_context`)를 다시 잰다
    Route("GET", "/api/connections/{conn_id}/engine/org/claims", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/org/claims", "path", ("chat_engine",), "conn_id"),
    Route("DELETE", "/api/connections/{conn_id}/engine/org/claims/{claim_id}", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/org/todos", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/org/todos", "path", ("chat_engine",), "conn_id"),
    Route("PATCH", "/api/connections/{conn_id}/engine/org/todos/{todo_id}", "path", ("chat_engine",), "conn_id"),
    # 채팅 엔진 플랫폼 읽기 전용 확장 - Core Memory · Evals · Routines · Tasks · Spend · Runs · Apps.
    # 처리기(`chat_engine_api._connection`)가 루프백 · 그 연결의 열쇠 · 능력을 다시 잰다. 쓰기 · 승인은 표 밖이다
    Route("GET", "/api/connections/{conn_id}/engine/memory-core", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/evals/search", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/evals/{eval_id}", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/routines", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/routines/proposals", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/routines/{routine_id}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/routines", "path", ("chat_engine",), "conn_id"),
    Route("PUT", "/api/connections/{conn_id}/engine/routines/{routine_id}", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/tasks", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/spend", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/runs", "path", ("chat_engine",), "conn_id"),
    # 내부 일반 코딩 스레드 Nabla Network 메시징(계약 4.11) - 루프백 · 연결 열쇠 · chat_engine 능력
    Route("GET", "/api/connections/{conn_id}/engine/network/team", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/network/messages", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/network/messages", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/network/inbox", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/network/inbox", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/apps", "path", ("chat_engine",), "conn_id"),
    # 특화 에이전트의 구성 고르기(계약 4.12, D769) - 읽기만 한다
    Route("POST", "/api/connections/{conn_id}/engine/agents/kit", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/memory/capture", "path", ("chat_engine",), "conn_id"),
    # 새 대화가 처음에 듣는 말(계약 4.13, D794) - 읽기만 한다
    Route("POST", "/api/connections/{conn_id}/engine/memory/start", "path", ("chat_engine",), "conn_id"),
    # 한도에 닿은 차례를 다음 구독으로 잇기(계약 4.14, D849)
    Route("POST", "/api/connections/{conn_id}/engine/next-plan", "path", ("chat_engine",), "conn_id"),
    # 프로젝트가 스스로 시작하는 것에 대한 사람의 답 읽기(계약 4.15, D890)
    Route("POST", "/api/connections/{conn_id}/engine/folder-trust", "path", ("chat_engine",), "conn_id"),
    # 외부 MCP Routine 읽기 · 만들기 · 고치기 — `routines` 묶음(list_routines · get_routine · create_routine · update_routine).
    # 새 Routine 은 언제나 꺼진 채(`enabled: false`) 저장되고 켜기 · 삭제(`/api/automations/routines/*`)는 표 밖이다(사람 확인 문)
    Route("GET", "/api/connections/{conn_id}/routines", "path", ("routines",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/routines/{routine_id}", "path", ("routines",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/routines", "path", ("routines",), "conn_id"),
    Route("PUT", "/api/connections/{conn_id}/routines/{routine_id}", "path", ("routines",), "conn_id"),
    # Task —`delegate` 묶음(delegate_task · get_task · list_tasks · follow_up_task · cancel_task). personal 연결은 이 능력을 켤 수 없어 열쇠로도 못 연다.
    # 만들기 · 상세 · 목록은 연구 연결의 `research_scan` 묶음(start_research_scan · get_research_scan · list_research_scans)도 부른다(D420) - 후속 · 정지는 부르지 않으니
    # 연구 연결의 열쇠에게 닫혀 있다(독점 능력이라 그 연결에서 `delegate` 는 꺼져 있다)
    Route("GET", "/api/tasks", "query", ("delegate", "research_scan")),
    Route("POST", "/api/tasks", "body", ("delegate", "research_scan")),
    Route("GET", "/api/tasks/{task_id}", "query", ("delegate", "research_scan")),
    Route("POST", "/api/tasks/{task_id}/follow-up", "body", ("delegate",)),
    Route("POST", "/api/tasks/{task_id}/stop", "query", ("delegate",)),
    # Personal agent 의 보고 — `report` 묶음(get_duties · submit_report · get_updates). 보고에서 나온 Task 의 결과는 `get_updates` 가 업무별 `share_results` 로 거른다
    Route("GET", "/api/personal-agents", "query", ("report",)),
    Route("POST", "/api/inbox/reports", "body", ("report",)),
    Route("GET", "/api/inbox/updates", "query", ("report",)),
    # 비서의 자기소개(D775) — 같은 묶음의 introduce_yourself. 제 이름 하나를 적는다
    Route("POST", "/api/connections/{conn_id}/introduction", "path", ("report",), "conn_id"),
    # 기억 — 읽기는 `memory_read`(memory_search · memory_read 와 세션 시작 꾸러미), 쓰기 · 잊기는 `memory_write`
    Route("GET", "/api/memory/search", "query", ("memory_read",)),
    Route("GET", "/api/memory/pack", "query", ("memory_read",)),
    Route("POST", "/api/memory", "body", ("memory_write",)),
    Route("GET", "/api/memory/core", "query", ("memory_read",)),
    Route("GET", "/api/memory/core/{block_id}", "query", ("memory_read",)),
    Route("DELETE", "/api/memory/core/{block_id}", "query", ("memory_write",)),
    # 기억 그래프(D716) — 이웃 조회는 `memory_read`(memory_read 의 neighbors), 링크 만들기 · 지우기는 `memory_write`(memory_write 의 links · memory_forget 의 link_id).
    # 라우터의 등록 순서처럼 `/{memory_id}` 보다 앞에 둔다(`memory/api.py`)
    Route("GET", "/api/memory/graph", "query", ("memory_read",)),
    Route("POST", "/api/memory/graph/links", "body", ("memory_write",)),
    Route("DELETE", "/api/memory/graph/links/{link_id}", "query", ("memory_write",)),
    Route("GET", "/api/memory/tasks/{task_id}/context", "query", ("memory_read",)),
    Route("GET", "/api/memory/{memory_id}", "query", ("memory_read",)),
    Route("DELETE", "/api/memory/{memory_id}", "query", ("memory_write",)),
    Route("GET", "/api/memory/{memory_id}/history", "query", ("memory_read",)),
    Route("POST", "/api/memory/{memory_id}/share", "body", ("memory_write",)),
    # 도서관(공개 Skills · Evals 의 읽기) — `library` 묶음(library_list · library_get)
    Route("GET", "/api/library", "query", ("library",)),
    Route("GET", "/api/library/{item_type}/{id}", "query", ("library",)),
    # 라우트 추천 — `orchestrate` 묶음(recommend_route)
    Route("POST", "/api/route", "body", ("orchestrate",)),
    # 이 PC 의 부하(D559) — `orchestrate` 묶음(get_system_load). 가리키는 연결 칸이 없다
    Route("GET", "/api/system/load", None, ("orchestrate",)),
    # 연결이 맡길 수 있는 에이전트와 허용한 저장된 팀의 읽기 — `delegate` 의 list_agents 가 부른다. 프로필은 `orchestrate` 의 get_agent_profile 도 부른다
    Route("GET", "/api/registry/roster/{agent_id}", "agent", ("delegate",), "agent_id"),
    Route("GET", "/api/registry/roster/{agent_id}/profile", "agent", ("delegate", "orchestrate"), "agent_id"),
    # 에이전트의 Nostr 신원 읽기(D589) — `delegate` 의 list_agents 가 허락한 에이전트마다 npub 칸을 채우려고 부른다(처음이면 서버가 그
    # 자리에서 만든다 - lazy). 경로 조각 `subject_id` 가 연결의 허용 목록 안이어야 하고, 처리기는 연결 자격에 로스터 에이전트만 연다
    Route("GET", "/api/agent-identities/{kind}/{subject_id}", "agent", ("delegate",), "subject_id"),
    Route("GET", "/api/structures/{structure_id}", "team", ("delegate",), "structure_id"),
    # Hermes 가져오기의 읽기 — `hermes_import` 묶음(detect_hermes · preview_hermes_import · hermes_import_status). 가리키는 연결 칸이 없다
    Route("GET", "/api/hermes-import/detect", None, ("hermes_import",)),
    Route("POST", "/api/hermes-import/preview", None, ("hermes_import",)),
    Route("GET", "/api/hermes-import/status", None, ("hermes_import",)),
    # 터미널(D491) — `terminal` 묶음(terminal_open · terminal_send · terminal_read · terminal_list · terminal_close). 이 PC 에서 코드를 돌리는 문이라 기본 꺼짐이고 local 연결에서
    # 사람이 켠다. 이 표는 **열리는 문**만 정한다 - 어느 터미널에 닿는지는 서버 라우트(`terminal/api.py`)가 잰다: 열쇠는 자기 연결이 연 터미널만 보고 만지며 사람이 연 터미널 · 러너의
    # PTY · 로그인 세션은 없는 세션과 같은 404 다. 터미널 여는 일은 본문의 `connection`, 나머지는 `connection` 쿼리로 묶는다(Task 와 같다). `turn` 은 `terminal_send` 의 선택 인자가 부른다
    Route("GET", "/api/terminals", "query", ("terminal",)),
    Route("POST", "/api/terminals", "body", ("terminal",)),
    Route("GET", "/api/terminals/{sid}", "query", ("terminal",)),
    Route("DELETE", "/api/terminals/{sid}", "query", ("terminal",)),
    Route("POST", "/api/terminals/{sid}/input", "query", ("terminal",)),
    Route("POST", "/api/terminals/{sid}/turn", "query", ("terminal",)),
    # 웹 칸(D554) — `browser` 묶음. 터미널처럼 사람이 켜고 자기가 연 칸만 닿는다(`web_engine/api.py`). 칸을 여는 일만 본문으로, 나머지는 쿼리로 묶는다
    Route("GET", "/api/web-tabs", "query", ("browser",)),
    Route("POST", "/api/web-tabs", "body", ("browser",)),
    Route("GET", "/api/web-tabs/{tab_id}", "query", ("browser",)),
    Route("POST", "/api/web-tabs/{tab_id}/act", "query", ("browser",)),
    Route("DELETE", "/api/web-tabs/{tab_id}", "query", ("browser",)),
    # 조직의 아래 프로젝트(D898) - 엔진 연결 본인의 열쇠와 chat_engine 능력만 받는다.
    Route("GET", "/api/connections/{conn_id}/engine/org/projects", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/org/projects", "path", ("chat_engine",), "conn_id"),
    Route("PATCH", "/api/connections/{conn_id}/engine/org/projects/{project_id}", "path", ("chat_engine",), "conn_id"),
    Route("DELETE", "/api/connections/{conn_id}/engine/org/projects/{project_id}", "path", ("chat_engine",), "conn_id"),
    Route("POST", "/api/connections/{conn_id}/engine/org/projects/{project_id}/restore", "path", ("chat_engine",), "conn_id"),
    Route("GET", "/api/connections/{conn_id}/engine/org/projects/{project_id}/place", "path", ("chat_engine",), "conn_id"),
    Route("PUT", "/api/connections/{conn_id}/engine/org/projects/{project_id}/threads/{thread_id}", "path", ("chat_engine",), "conn_id"),
)


def _check_declared(rows: Any = None) -> None:
    """표를 잘못 적으면 조용히 허용 범위가 바뀐다 — import 때 멈춘다(`mcp/groups.py` 와 같은 방어). `rows` 를 안 주면 부를 때의 `ROUTES` 를 본다(시험이 나쁜 표를 먹여 본다).

    거절하는 것: 같은 (메서드, 템플릿)이 둘 · 모르는 `bind` · 소문자 메서드 · 경로 조각을 가리키는 행(`path` · `agent` · `team`)에 `param` 이 없거나 템플릿에 없는 이름인 것과 그 밖의
    행에 `param` 이 달린 것, 그리고 **능력 선언**이 없거나 · 비었거나 · 튜플이 아닌 것, 이름이 문자열이 아니거나 소문자 이름이 아닌 것, 같은 이름이 둘인 것, `ALWAYS` 를 다른
    이름과 섞은 것(D201). 이름이 `groups.CAPABILITIES` 에 있는지는 여기서 재지 않는다 — 이 모듈은 import 때 서버 모듈을 읽지 않는다(그 대조는 시험이 한다)."""
    rows = ROUTES if rows is None else rows
    seen = set()
    for route in rows:
        method, template = getattr(route, "method", None), getattr(route, "template", None)
        key = (method, template)
        if not isinstance(method, str) or not isinstance(template, str):
            raise ValueError(f"connection key route {key} must have a method and a template that are strings")
        if key in seen:
            raise ValueError(f"connection key route {key} is declared twice")
        seen.add(key)
        bind, param = getattr(route, "bind", None), getattr(route, "param", None)
        if bind not in (None, "path", "query", "body", "agent", "team") or method != method.upper():
            raise ValueError(f"connection key route {key} has an unknown bind or a method that is not upper case")
        named = bind in ("path", "agent", "team")
        if named != (param is not None) or (named and "{" + str(param) + "}" not in template):
            raise ValueError(f"connection key route {key} must name a parameter of its template exactly when it binds by path, agent or team")
        capabilities = getattr(route, "capabilities", None)
        if not isinstance(capabilities, tuple) or not capabilities:
            raise ValueError(f"connection key route {key} must declare the capabilities of the tools that call it, as a tuple that is not empty")
        if not all(isinstance(name, str) and _CAPABILITY_NAME.fullmatch(name) for name in capabilities) or len(set(capabilities)) != len(capabilities):
            raise ValueError(f"connection key route {key} must name each capability once, as a lower-case name")
        if ALWAYS in capabilities and capabilities != (ALWAYS,):
            raise ValueError(f"connection key route {key} cannot mix {ALWAYS!r} with other capabilities")


_check_declared()
_INDEX = {(route.method, route.template): route for route in ROUTES}


def _flat(routes: Any) -> Any:
    """라우터의 라우트 목록 → 실제로 서빙되는 경로를 가진 평탄한 목록(등록 순서 그대로). 이 FastAPI 는 `include_router` 한 라우터를 객체 하나(`_IncludedRouter`)로
    넣고 그 안 라우트의 `.path` 에는 include 접두가 없다(`/tasks`) — 공개 도우미 `iter_route_contexts` 가 접두를 합친 경로(`/api/tasks`)와 그 경로로 맞추는
    `matches` 를 준다. 라우트가 이미 평탄한 앱(Starlette 의 `Route` · 앱에 직접 단 라우트)에도 같은 것을 돌려준다. 그 도우미가 없는 옛 FastAPI 는 라우트가 이미
    평탄하니 목록 그대로다."""
    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:
        return routes
    return iter_route_contexts(routes)


def dispatched_route(scope: Any) -> Optional[tuple[str, str, dict[str, Any]]]:
    """이 요청을 앱이 **보낼** 라우트의 `(메서드, 경로 템플릿, 경로 조각)`. 라우터와 같은 규칙이다: 등록 순서대로 훑어 **첫 FULL 일치**(Starlette 의
    `Match.FULL`)를 고른다 — 메서드만 틀린 PARTIAL 은 일치가 아니다(라우터는 그때 405 를 낸다). 일치한 것이 일반 라우트(`starlette.routing.Route` 의 하위 — FastAPI 의
    `APIRoute` 포함)가 아니면 None 이다: Mount · Host 는 요청을 다른 앱에 넘기니 표가 볼 수 없고, 마운트 경로가 표의 템플릿과 같아도 그 라우트로 읽지 않는다. 앱 ·
    라우터가 없거나 일치가 없어도 None 이다(`authorize(None, …)` 는 표 밖). 요청의 `scope` 는 고치지 않는다(사본으로 맞춘다).

    미들웨어가 **라우팅 전의** scope 로 부른다(`scope["app"]` 은 Starlette 가 미들웨어보다 먼저 넣는다). starlette · fastapi 는 여기서 늦게 읽는다."""
    if not isinstance(scope, dict) or scope.get("type") != "http" or not isinstance(scope.get("path"), str):
        return None
    method = scope.get("method")
    routes = getattr(getattr(scope.get("app"), "router", None), "routes", None)
    if not isinstance(method, str) or routes is None:
        return None
    from starlette.routing import Match
    from starlette.routing import Route as PlainRoute

    probe = dict(scope)
    probe.pop("fastapi", None)                  # FastAPI 가 라우팅 중에 scope 에 두는 상태 - 지난 판정이 이번 일치를 바꾸지 않게
    probe.pop("path_params", None)
    for candidate in _flat(routes):
        match, child_scope = candidate.matches(probe)
        if match != Match.FULL:
            continue
        template = getattr(candidate, "path", None)
        if not isinstance(getattr(candidate, "original_route", candidate), PlainRoute) or not isinstance(template, str):
            return None
        params = child_scope.get("path_params")
        return method, template, dict(params) if isinstance(params, dict) else {}
    return None


def _lookup(found: Any) -> Optional[Route]:
    """`dispatched_route` 의 결과 → 허용표의 행. 표에 없거나(HEAD · 고정 라우트 · Mount 포함) 모양이 틀리면 None."""
    if not isinstance(found, (tuple, list)) or len(found) != 3:
        return None
    method, template, _ = found
    if not isinstance(method, str) or not isinstance(template, str):
        return None
    return _INDEX.get((method, template))


def needs_body(found: Any) -> bool:
    """이 요청은 본문의 `connection` 을 봐야 허용 여부가 정해지는가 — 미들웨어가 본문을 버퍼에 담고 `authorize` 에 넘길지 정한다. `found` 는
    `dispatched_route` 의 결과(None 이면 False)."""
    route = _lookup(found)
    return route is not None and route.bind == "body"


def _query_values(query_string: Any, name: str) -> list[str]:
    """쿼리 문자열의 `name` 값을 모두 — 서버(Starlette)와 같은 풀이다(latin-1 → `parse_qsl(keep_blank_values=True)`)."""
    if isinstance(query_string, (bytes, bytearray)):
        query_string = bytes(query_string).decode("latin-1")
    if not isinstance(query_string, str):
        return []
    return [value for key, value in urllib.parse.parse_qsl(query_string, keep_blank_values=True) if key == name]


def _body_connection(body: Any) -> Optional[str]:
    """JSON 본문의 `connection` — 문자열일 때만. 본문이 없거나 JSON 객체가 아니거나 칸이 문자열이 아니면 None."""
    if not isinstance(body, (bytes, bytearray, str)):
        return None
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError):
        return None
    value = doc.get("connection") if isinstance(doc, dict) else None
    return value if isinstance(value, str) else None


def _listed(conn: dict[str, Any], field: str, name: Any) -> bool:
    allow = conn.get("allow")
    values = allow.get(field) if isinstance(allow, dict) else None
    return isinstance(name, str) and isinstance(values, list) and name in values


def authorize(found: Any, query_string: Any, conn: Any, body: Any = None) -> Optional[str]:
    """열쇠가 검증된 연결(`conn` — `verify` 가 돌려준 문서)의 이 요청을 열어도 되는가. None 이면 허용, 아니면 거절 문장 하나(위 상수 셋).

    `found` 는 `dispatched_route` 의 결과다. 허용표에 `(메서드, 템플릿)` 이 없으면(`found` 가 None 이거나 HEAD · 고정 라우트 · Mount 이거나) `NOT_AN_ENDPOINT`.
    행이 있으면 먼저 그 연결의 것인지 잰다 — 경로 조각 · 쿼리의 `connection` · 본문의 `connection` 이 자기 ID 와 같아야 하고, 아니면 `WRONG_CONNECTION`.
    쿼리는 **정확히 하나**여야 한다: 서버는 같은 이름이 여럿이면 마지막 값을 쓰므로 첫 값만 보면 앞의 값으로 통과하고 뒤의 값으로 실행된다(없거나 둘 이상이면
    거절). 다음이 능력이다 — 행이 선언한 능력(`Route.capabilities`, 그 라우트를 부르는 도구 묶음의 것) 가운데 연결이 쓸 수 있는 것이 **하나도 없으면** `NOT_ENABLED`
    (`capability_on` 이라 `can` 이 참이어도 그 연결 종류가 켤 수 없는 능력은 쓸 수 없다 — 손으로 고친 파일에도 걸린다). `(ALWAYS,)` 인 행(연결 문서)은 이 검사를
    건너뛴다. 마지막이 허용 목록의 에이전트 · 팀(`NOT_ENABLED`)이다. `query_string` 은 ASGI 의 원본 바이트(문자열도 받는다), `body` 는 미들웨어가 버퍼에 담은
    바이트다(`needs_body` 인 행에서만 본다)."""
    route = _lookup(found)
    if route is None:
        return NOT_AN_ENDPOINT
    own = conn.get("id") if isinstance(conn, dict) else None
    if not isinstance(own, str):
        return WRONG_CONNECTION                      # 연결을 모르면 어느 행도 열지 않는다
    params = found[2] if isinstance(found[2], dict) else {}
    if route.bind == "path":
        if params.get(route.param) != own:
            return WRONG_CONNECTION
    elif route.bind == "query":
        if _query_values(query_string, "connection") != [own]:
            return WRONG_CONNECTION
    elif route.bind == "body":
        if _body_connection(body) != own:
            return WRONG_CONNECTION
    if route.capabilities != (ALWAYS,):
        from backend.connection_capabilities import capability_on

        if not any(capability_on(conn.get("can"), conn.get("kind"), name) for name in route.capabilities):
            return NOT_ENABLED
    if route.bind == "agent" and not _listed(conn, "agents", params.get(route.param)):
        return NOT_ENABLED
    if route.bind == "team" and not _listed(conn, "teams", params.get(route.param)):
        return NOT_ENABLED
    return None


# ── 저장소 ────────────────────────────────────────────────────────────
def store_path() -> Path:
    """`<데이터 뿌리>/config/connection-keys.json` — 부를 때마다 뿌리를 읽는다. 시험이 이 한 곳을 막으면 폴더 · 락 · 파일이 함께 막힌다."""
    from backend import storage

    return storage.root() / "config" / "connection-keys.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _digest(raw: str) -> str:
    """열쇠 → sha256 16진 소문자. 열쇠는 256비트 난수라 빠른 해시로 충분하다(사전 대입이 닿지 않는다). 형식을 통과한 값에만 부른다(ASCII)."""
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _load(path: Path) -> dict[str, dict[str, Any]]:
    """저장소 → {연결 ID: 레코드}. 없거나 읽을 수 없거나 JSON 이 아니거나 모양이 틀리면 빈 dict — 닫힌 채 실패한다(모든 열쇠가 거절된다)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    keys = doc.get("keys") if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None
    if not isinstance(keys, dict):
        return {}
    return {conn_id: record for conn_id, record in keys.items() if isinstance(conn_id, str) and isinstance(record, dict)}


def _save(path: Path, keys: dict[str, dict[str, Any]]) -> None:
    from backend import atomic_io

    atomic_io.write_json(path, {"schema": SCHEMA, "keys": {conn_id: keys[conn_id] for conn_id in sorted(keys)}}, mode=0o600)


@contextmanager
def _exclusive() -> Iterator[Path]:
    """저장소 한 벌의 읽고-고치고-쓰기 구역 — 비공개 폴더를 먼저 준비하고(못 하면 발급을 시작하지 않는다) 같은 폴더의 락을 잡는다."""
    from backend import filelock
    from backend.private_paths import private_directory

    path = store_path()
    private_directory(path.parent)
    with filelock.exclusive(path.parent / _LOCK_NAME):
        yield path


def _created(conn: Any) -> Optional[str]:
    """연결 문서의 `created_at` — 열쇠가 묶는 '이 연결의 이번 생애' 표지. 문자열이 아니거나 비었으면 None(그 연결에는 열쇠를 묶을 수 없다)."""
    created = conn.get("created_at") if isinstance(conn, dict) else None
    return created if isinstance(created, str) and created else None


def _current(record: Any, conn: Any) -> bool:
    """레코드가 이 연결 문서의 **지금 생애**에 발급된 것인가 — 지우고 같은 ID 로 다시 만든 연결은 `created_at` 이 달라 옛 레코드가 맞지 않는다."""
    created = _created(conn)
    return isinstance(record, dict) and created is not None and record.get("connection_created_at") == created


def _live(conn_id: Any) -> dict[str, Any]:
    """열쇠를 발급 · 회전할 수 있는 연결 — 없으면 404, 철회됐거나 만든 시각이 없으면 409(앞의 두 문장은 `tasks` 의 것과 같다)."""
    from backend import tasks

    conn = tasks.get_connection(conn_id)
    if conn is None or conn.get("id") != conn_id:                  # 문서 안의 id 가 파일 이름과 다르면 연결로 치지 않는다(`tasks.list_connections` 와 같다)
        raise tasks.NotFound("Connection not found")
    if conn.get("revoked_at"):
        raise tasks.Conflict("This connection was revoked. Create a new connection with a different ID")
    if _created(conn) is None:
        raise tasks.Conflict("The saved connection file has no creation time — save the connection again first")
    return conn


def _str_or_none(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def status(conn_id: Any) -> Optional[dict[str, Any]]:
    """연결의 **지금 생애**에 발급된 열쇠가 있으면 `{"issued_at", "rotated_at"}`, 없으면 None. 해시도 열쇠도 돌려주지 않는다."""
    from backend import tasks

    conn = tasks.get_connection(conn_id)
    record = _load(store_path()).get(conn_id) if conn is not None else None
    if not _current(record, conn):
        return None
    return {"issued_at": _str_or_none(record.get("issued_at")), "rotated_at": _str_or_none(record.get("rotated_at"))}


def none_issued() -> bool:
    """이 데이터 폴더에서 아직 어느 연결의 열쇠도 낸 적이 없는가. 처음 내는 열쇠가 저장소를 만들고 거두기(`revoke`)는 레코드만 지우므로, 저장소가 없으면 거둔 열쇠도
    없다. 볼 수 없으면 거짓이다(낸 적이 있을 수 있다)."""
    try:
        store_path().lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _key_stamp(conn_id: str, created_at: str, sha256_hex: str) -> str:
    """연결 생애 · 저장 해시에서 파생한 고유 세대 표지 — 원문도 저장 `sha256` 도 노출하지 않으면서 매 발급 · 회전마다 바뀐다."""
    return hashlib.sha256(f"nabla-key-stamp:{conn_id}:{created_at}:{sha256_hex}".encode("utf-8")).hexdigest()


def stamp_for_verified(conn: Any, raw: Any) -> Optional[str]:
    """방금 `verify(raw)` 를 통과한 연결 문서와 열쇠 원문의 고유 세대 표지 — 디스크를 다시 읽지 않아 인증과 토큰 발급 사이의 회전 경합이 없다."""
    conn_id = conn.get("id") if isinstance(conn, dict) else None
    created = _created(conn)
    if not isinstance(conn_id, str) or created is None or not isinstance(raw, str) or KEY_RE.fullmatch(raw) is None:
        return None
    return _key_stamp(conn_id, created, _digest(raw))


def current_stamp(conn_id: Any) -> Optional[str]:
    """그 연결의 **지금 생애**에 살아 있는 열쇠의 고유 세대 표지 — 없거나 철회됐거나 저장 해시가 깨졌으면 None."""
    from backend import tasks

    conn = tasks.get_connection(conn_id)
    if conn is None or conn.get("id") != conn_id or conn.get("revoked_at"):
        return None
    record = _load(store_path()).get(conn_id)
    if not _current(record, conn):
        return None
    stored = record.get("sha256")
    if not isinstance(stored, str) or _HEX64.fullmatch(stored) is None:
        return None
    return _key_stamp(conn_id, _created(conn), stored)


def engine_bound(conn_id: Any, conn: Any) -> bool:
    """이 연결의 열쇠가 채팅 엔진의 열쇠이거나 그렇게 될 수 있는가(D655 2, PR #663 보안 검토 P2-1) - 엔진 연결의 id(`chat_engine.CONNECTION_ID`)이거나 문서가
    능력 `chat_engine` 을 켜 두었다(종류와 상관없이 - 손으로 고친 파일도 엄한 쪽으로 본다). 사람이 끄고 거둔 엔진 연결도 id 로 걸리므로, 토큰이 그새 열쇠를 내 두었다가
    사람이 다시 켤 때 그 열쇠를 쓰는 길이 없다 - **이 약속은 엔진 연결의 id 에만 있다.** 엔진 연결이 아닌 연결은 지금 `chat_engine` 이 꺼져 있으면 묶이지 않으므로
    (전에 켜졌었든 아니든), 꺼진 사이 토큰이 내거나 돌린 열쇠는 사람이 나중에 그 연결에 엔진을 다시 켜면 엔진의 열쇠가 된다(D655 의 2026-11-20 절의 남는 한계)."""
    from backend import chat_engine

    can = conn.get("can") if isinstance(conn, dict) else None
    return conn_id == chat_engine.CONNECTION_ID or (isinstance(can, dict) and can.get(chat_engine.CAPABILITY) is True)


def _session_check(conn_id: Any, conn: Any, session: bool) -> None:
    """세션이 아닌 발급 · 회전(라우트의 토큰 · tailnet)은 엔진에 묶인 연결에서 `tasks.SessionOnly` 다 - 아무것도 쓰지 않는다. 판정은 쓰기와 같은 잠금(`_exclusive`) 안에서
    방금 다시 읽은 문서(`_live`)로 한다 - 잠금 밖에서 먼저 읽은 문서로 재면 그 사이 바뀐 것을 놓친다. 거절 문장은 사람의 길을 가리킨다 - 엔진 연결이면
    `nabla engine setup`, 그 밖의 연결이면 연결 열쇠 CLI 다(`nabla engine setup` 은 엔진 연결 하나만 다룬다)."""
    from backend import chat_engine, tasks

    if not session and engine_bound(conn_id, conn):
        raise tasks.SessionOnly(tasks.CHAT_ENGINE_KEY_SESSION_ONLY if conn_id == chat_engine.CONNECTION_ID
                                else tasks.CHAT_ENGINE_BOUND_KEY_SESSION_ONLY)


def issue(conn_id: Any, *, session: bool = True) -> dict[str, Any]:
    """연결에 열쇠를 처음 발급한다 — 결과의 `key` 가 원문이 나오는 **유일한 자리**다(저장소에는 해시만). 연결이 없으면 404, 철회됐거나 이미
    열쇠가 있으면 409(갈아 끼우려면 `rotate`). 옛 생애(다시 만든 연결)의 레코드는 그냥 바꿔 쓴다.

    `session` 은 이 발급이 브라우저 세션에서 왔는가다. 거짓이면(라우트의 토큰 · tailnet) 엔진에 묶인 연결(`engine_bound`)을 `tasks.SessionOnly` 로 거절한다.
    CLI(`nabla connections key issue`) · `nabla engine setup`(`chat_engine.setup`) · 감독은 데이터 뿌리의 사람이거나 사람이 이미 준 접근이라 기본값(참)이다."""
    from backend import audit, storage, tasks

    with _exclusive() as path:
        conn = _live(conn_id)
        _session_check(conn_id, conn, session)
        keys = _load(path)
        if _current(keys.get(conn_id), conn):
            raise tasks.Conflict("This connection already has a key — rotate it to replace the key")
        raw, now = PREFIX + secrets.token_urlsafe(32), _now()
        keys[conn_id] = {"sha256": _digest(raw), "connection_created_at": _created(conn), "issued_at": now, "rotated_at": None}
        _save(path, keys)
    audit.record("connection_key_issued", "Connection key issued", connection=conn_id, data_root=storage.root())
    return {"connection": conn_id, "key": raw, "issued_at": now, "rotated_at": None}


def rotate(conn_id: Any, *, session: bool = True) -> dict[str, Any]:
    """열쇠를 새로 짓고 옛 것을 죽인다 — 옛 열쇠는 다음 요청부터 거절된다. `issued_at` 은 처음 발급한 때 그대로고 `rotated_at` 이 새로 찍힌다.
    열쇠가 없으면 404(`issue` 먼저), 연결이 없거나 철회됐으면 `issue` 와 같다. `session` 도 `issue` 와 같다 - 회전의 답은 새 원문이라 토큰이 엔진의 열쇠를 갖게 된다."""
    from backend import audit, storage, tasks

    with _exclusive() as path:
        conn = _live(conn_id)
        _session_check(conn_id, conn, session)
        keys = _load(path)
        old = keys.get(conn_id)
        if not _current(old, conn):
            raise tasks.NotFound("This connection has no key — issue one first")
        raw, now = PREFIX + secrets.token_urlsafe(32), _now()
        issued_at = _str_or_none(old.get("issued_at")) or now
        keys[conn_id] = {"sha256": _digest(raw), "connection_created_at": _created(conn), "issued_at": issued_at, "rotated_at": now}
        _save(path, keys)
    audit.record("connection_key_rotated", "Connection key rotated", connection=conn_id, data_root=storage.root())
    return {"connection": conn_id, "key": raw, "issued_at": issued_at, "rotated_at": now}


def revoke(conn_id: Any) -> dict[str, Any]:
    """열쇠를 거둔다 — 다음 요청부터 그 열쇠는 거절된다. 두 번 불러도 같다(`revoked` 가 False 일 뿐). 연결 파일이 이미 없어도 레코드는 지운다.
    연결 자체의 철회(`tasks.revoke_connection`)와 다르다 — 그쪽은 연결을 죽이고 이쪽은 열쇠만 죽인다."""
    from backend import audit, storage, tasks

    if not tasks.valid_connection_id(conn_id):
        raise tasks.Invalid(_BAD_ID)
    removed = False
    if store_path().exists():                        # 저장소가 아예 없으면 거둘 것도 없다 — 폴더 · 락을 만들지 않는다
        with _exclusive() as path:
            keys = _load(path)
            removed = keys.pop(conn_id, None) is not None
            if removed:
                _save(path, keys)
    if removed:
        audit.record("connection_key_revoked", "Connection key revoked", connection=conn_id, data_root=storage.root())
    return {"connection": conn_id, "revoked": removed}


def verify(raw: Any) -> Optional[dict[str, Any]]:
    """헤더로 온 열쇠 → 그 연결의 문서(저장된 그대로), 아니면 None. 캐시가 없다 — 부를 때마다 저장소와 연결 문서를 다시 읽는다.

    형식을 먼저 본다(그래서 `encode("ascii")` 가 던질 수 없다). 모든 레코드와 상수 시간으로 견주고 일찍 끝내지 않는다 — 어느 레코드에서 맞았는지가
    시간으로 새지 않게. 모양이 틀린 저장 해시는 건너뛴다(`compare_digest` 는 비ASCII 문자열을 TypeError 로 거절한다). 같은 해시가 둘 이상이면
    (손으로 고친 파일뿐이다) 어느 연결의 열쇠인지 모르니 닫는다."""
    if not isinstance(raw, str) or KEY_RE.fullmatch(raw) is None:
        return None
    from backend import tasks

    presented = _digest(raw)
    matched = []
    for conn_id, record in _load(store_path()).items():
        stored = record.get("sha256")
        if not isinstance(stored, str) or _HEX64.fullmatch(stored) is None:
            continue
        if hmac.compare_digest(presented, stored):
            matched.append((conn_id, record))
    if len(matched) != 1:
        return None
    conn_id, record = matched[0]
    conn = tasks.get_connection(conn_id)
    if conn is None or conn.get("id") != conn_id or conn.get("revoked_at") or not _current(record, conn):
        return None
    return conn
