"""Grok Bot 연구 연결 — `research-scan` 팀 하나를 읽기 전용으로 시작하고 자기가 시작한 Task 를 읽는 `local` 연결(D420 ~ D423).

연결의 범위는 보통 연결 문서의 `allow` 가 정한다(`tasks.check_scope`). 문서는 사람이 손으로 고칠 수 있고 서버의 저장 검증
(`tasks.normalize_connection`)은 저장을 지날 때만 걸리므로, 연구 연결의 범위나 "연구 연결이다" 라는 사실을 문서에 맡기면 파일의 한두 줄
(`allow.agents` · `can.delegate` · 표지 · `kind` …)로 넓어진다. 그래서 이 연결은 **문서가 아니라 연결 id 로 식별하고, 범위는 이 모듈에 박은 봉투**다 —
`research-scan-` 으로 시작하는 id(`is_research_id`)는 문서가 무엇을 적었든(표지를 지웠든, `kind` 를 바꿨든, `can` · `allow` 를 넓혔든)
연구 연결이고, 서버는 문서의 `kind` · `can` · `allow` · `auto_accept` 를 읽지 않고 봉투(`effective`)로 바꿔 쓴다. id 는 파일 이름이라 문서를 고쳐서는 바꿀 수 없다.
`tasks.get_connection` · `list_connections` 가 그 한 자리에서 바꾸므로 서버의 모든 검사(위임 · 기억 · 초안 팀 · 도서관 · 보고)와 다리의 도구 목록이 같은 값을 본다.
문서 안에 적힌 `id` 가 파일 이름과 다르면 그 문서는 **연결이 아니다**(`effective` 가 None - `tasks.list_connections` · `connection_keys` 가 이미 지키는 규칙, D201).
그렇지 않으면 보통 연결의 문서에 연구 id 를 적어 그 연결을 연구 연결로 읽히게 할 수 있다(교차 검토 라운드 1 P1). 그래서 `is_research(conn)` 이 읽는 `id` 는 언제나 파일 이름이다.
`groups.capability_on` 도 같은 규칙(독점 능력)을 따로 가진다 — 문서를 받지 않고 `can` 과 종류만 아는 호출(다리)이 같은 답을 내게.

반대로 연구 id 가 아닌 연결의 문서에 연구 표지가 적혀 있으면(손으로 쓴 문서) 모든 능력이 꺼진 연결로 읽는다 — 연구 능력을 켤 수 있는 것은 연구 id 뿐이다.

이 모듈은 중립이다 — 연결 능력 표(`backend/connection_capabilities.py`) 말고는 아무것도 import 하지 않는다(서버 `tasks` · 다리 `task_delegation` 둘 다 이것을 읽는다).
서버가 연결을 읽을 때마다 지나므로 코어다(D663 - MCP 처리 코드가 없는 공개판에서도 연결이 선다). 판정은 거절 문장
(`violation`)이나 값으로 돌려주고 예외를 던지지 않는다. 오류의 상태 코드는 부르는 쪽(`tasks`)이 정한다.

한계: 막는 것은 **이 id 의 연결 문서를 고쳐서 넓히는 일**이다. 같은 OS 계정의 프로세스가 다른 이름의 보통 연결을 새로 짓는 일(`nabla connections add`, 승인이 Off 일 때
토큰으로 `PUT /api/connections/<id>`)은 이 모듈이 막는 대상이 아니다 — 그 경계는 연결별 열쇠와 사람만 하는 연결 관리가 맡는다(D423).
"""
from __future__ import annotations

from typing import Any, Optional

from backend import connection_capabilities as groups        # 연결 능력 표는 코어다(D663)

CAPABILITY = "research_scan"
#: 연구 연결의 id 꼴 — 이 접두로 시작하는 id 는 모두 연구 연결이다(예: `research-scan-grok-bot`). 접두만 보므로 보통의 연결 id 규칙이 허용하는 어떤 꼴(끝 하이픈 ·
#: 연속 하이픈 포함)도 빠지지 않는다. id 는 파일 이름이라 문서를 고쳐서는 바꿀 수 없다. 다른 id 의 보통 연결은 이 꼴을 쓸 수 없고(`tasks.normalize_connection`)
#: 연구 능력도 켤 수 없다.
ID_PREFIX = "research-scan-"
ID_EXAMPLE = "research-scan-grok-bot"
#: 이 연결이 시작할 수 있는 팀의 id 하나. 코드에 박는다 — 문서에 두면 문서를 고쳐 다른 팀을 시작할 수 있다. 다른 팀으로 연구하려면 사람이 보통의
#: 연결을 새로 만든다.
TEAM_ID = "research-scan"
#: 다리가 이 연결에 내는 도구 — 이름이 곧 `TaskDelegation` 의 메서드 이름이다.
TOOLS = ("start_research_scan", "get_research_scan", "list_research_scans")

# ── 권한 (D421 · D424) ───────────────────────────────────────────────
#: 서버가 이 연결의 Task 에 **강제하는** run 권한 — 요청이 무엇을 적었든(`plan` 이나 생략) 이 값으로 시작한다. `edits` 이상을 적으면 403 이다.
#: 조사 모드(`research`, D400)다 — 읽기 전용이면서 계획이 아니라 조사 **결과**를 내라고 시킨다(`plan` 은 노드가 계획서를 낸다). 어댑터에는 `plan` 으로 내려가므로
#: (`permissions.adapter_level`) 벤더 장치는 `plan` 과 같다. 어댑터의 `normalize_permission` 은 모르는 값을 `full` 로 읽으니 이 값을 어댑터에 그대로 넘기는 길을 만들지
#: 마라 — 러너가 `permissions.native` 로 내리고 시험이 어댑터가 받은 값을 잰다. 이 값과 `LIMIT` 이 어긋나거나 읽기 전용이 아닌 단으로 움직이면
#: `tests/surface/test_research_connection.py::test_the_forced_permission_follows_research_mode` 가 빨개진다.
RUN_PERMISSION = "research"
#: 문서의 `allow.max_permission` 으로 쓰는 상한. 연결의 권한 어휘(`tasks.PERMISSIONS` — plan · edits)에 없는 값이라 **연구 연결의 봉투만** 쓴다: 보통의 연결은 이 값을
#: 저장하지 못하고(400), 손으로 적어도 상한으로 읽지 않는다(`tasks.connection_limit`). 상한을 읽는 판정(위임 범위 · 팀 노드 · 어댑터 단)은 `permissions.breadth` 한 곳으로 잰다.
LIMIT = "research"
#: 요청이 적을 수 있는 권한 — `plan`(생략하면 기본값이 `plan` 이다)뿐이다. 서버는 어느 쪽이든 `RUN_PERMISSION` 으로 바꾼다. 연결의 권한 어휘를 넓히지 않으려고(D400 · D405)
#: `research` 를 요청이 직접 적는 길은 두지 않았다.
REQUEST_PERMISSION = "plan"

# ── 거절 문장 — 영어이고 요청의 값을 되비추지 않는다 ───────────────────────
NOT_THE_TEAM = "A research connection can start only the research-scan team"
NO_WORKSPACE = "A research connection works without a workspace"
READ_ONLY = "A research connection is read-only: it cannot ask for edits or full permission"
NO_FOLLOW_UP = "A research connection cannot continue a task. Start a new research scan instead"
NO_STOP = "A research connection cannot stop a task. A person can stop it in Nabla"
NO_ROUTE = "A research connection cannot ask for routes"
SHAPE_HINT = ("A research connection starts only the research-scan team: allow.agents, allow.workspace_roots and auto_accept stay empty, "
              f"allow.teams is [research-scan] and allow.max_permission is {LIMIT}")
BAD_ID = f"A research connection's ID starts with research-scan- (for example {ID_EXAMPLE})"
RESERVED_ID = "IDs that start with research-scan- are research connections: create one with `nabla connections add <id> --research-scan`"


def is_research_id(conn_id: Any) -> bool:
    """이 id 가 연구 연결의 id 꼴인가(`ID_PREFIX` 로 시작) — 연구 연결인지의 유일한 근거다(문서의 어떤 칸도 근거가 아니다)."""
    return isinstance(conn_id, str) and conn_id.startswith(ID_PREFIX)


def is_research(conn: Any) -> bool:
    """연결이 연구 연결인가. `tasks.get_connection` · `list_connections` 가 돌려준 값은 **모든 연결에서** `id` 가 파일 이름이라 믿을 수 있다(`effective` 는 `id` 가 파일 이름과
    다른 문서를 돌려주지 않는다) - 문서를 직접 읽은 값에는 쓰지 않는다. 철회 여부는 보지 않는다."""
    return isinstance(conn, dict) and is_research_id(conn.get("id"))


def envelope_allow() -> dict[str, Any]:
    """봉투의 허락 목록 — 에이전트 · 작업 폴더 뿌리 없음, 팀은 `TEAM_ID` 하나, 권한 상한은 `LIMIT`. 부를 때마다 새 사본이다."""
    return {"agents": [], "teams": [TEAM_ID], "workspace_roots": [], "max_permission": LIMIT}


def effective(conn_id: Any, doc: Any) -> Any:
    """서버가 이 연결 문서로 **집행하는** 값. `conn_id` 는 파일 이름(검증된 id)이고 `doc` 은 그 파일에서 읽은 문서다.

    - **어느 연결이든** 문서 안의 `id` 가 파일 이름과 다르면(손으로 고쳤다 · `id` 가 없다) 연결이 아니다 - None. 보통 연결의 문서에 연구 id 를 적어 그 연결을 연구 연결로 읽히게 하거나
      (교차 검토 라운드 1 P1) 남의 연결 id 를 가장하는 길을 막는다. 연결 열쇠(`connection_keys`)와 `tasks.list_connections` 가 이미 지키는 규칙이다(D201).
    - 연구 id 이면 문서가 무엇을 적었든 사본에서 `kind` 는 `local`, `can` 은 `research_scan` 하나만 참, `allow` 는 봉투, 자동 수락 규칙은
      없다. 그 밖의 칸(`service` · `transport` · 시각 · `revoked_at` …)은 문서 그대로다.
    - 연구 id 가 아닌데 문서에 연구 표지가 있으면 모든 능력이 꺼진 사본이다(연구 능력은 연구 id 만 켠다).
    - 그 밖의 연결은 받은 문서 그대로(같은 객체)다. 문서가 아닌 값(None)도 그대로 돌려준다."""
    if not isinstance(doc, dict):
        return doc
    if doc.get("id") != conn_id:
        return None
    raw = doc.get("can") if isinstance(doc.get("can"), dict) else {}
    if is_research_id(conn_id):
        can = {name: False for name in (*groups.CAPABILITIES, *raw)}
        can[CAPABILITY] = True
        return {**doc, "kind": "local", "can": can, "allow": envelope_allow(), "auto_accept": []}
    if raw.get(CAPABILITY) is True:
        return {**doc, "can": {name: False for name in (*groups.CAPABILITIES, *raw)}}
    return doc


def violation(draft: dict[str, Any]) -> Optional[str]:
    """맡기려는 요청(`tasks.parse_create` 의 초안)이 봉투 밖이면 거절 문장 하나, 안이면 None. 맡을 쪽은 `research-scan` 팀뿐이고(에이전트 · 다른 팀 ·
    계획 `plan_id` · 후속 모두 아니다), 작업 폴더가 없고, 요청한 권한이 `REQUEST_PERMISSION`(`plan`)을 넘지 않아야 한다. 요청의 권한은 값이 아니라 넘지 않았다는 증거일 뿐이다 -
    통과하면 `forced` 가 서버의 값으로 바꾼다."""
    if draft.get("parent_task") is not None:
        return NO_FOLLOW_UP
    if draft.get("assignee") != {"team_id": TEAM_ID} or draft.get("plan_id") is not None or draft.get("member") is not None:
        return NOT_THE_TEAM
    if draft.get("workspace_ref") is not None:
        return NO_WORKSPACE
    if draft.get("permission") != REQUEST_PERMISSION:
        return READ_ONLY
    return None


def forced(draft: dict[str, Any]) -> dict[str, Any]:
    """봉투 안의 요청에 서버가 강제하는 값을 얹은 사본 — 권한이 `RUN_PERMISSION` 이다(요청이 `plan` 을 적었든 생략했든 같다)."""
    return {**draft, "permission": RUN_PERMISSION}
