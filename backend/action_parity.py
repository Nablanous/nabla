"""화면 동작의 표(`docs/contracts/actions.md`)와 REST · MCP · CLI 표면을 잇는 선언적 대장.

`action`은 정본 표의 첫 열을 그대로 옮긴 값이고 `action_id`는 표제와 무관한 식별자다.
활성 참조는 `rest_routes` · `mcp_tools` · `cli_commands`, 아직 없는 참조는 `planned_*`에 둔다.
`planned`는 남은 표면을 채울 묶음이며, 일부만 구현된 행에서도 활성 참조 검증을 끄지 않는다.
사람만 결정하는 행의 MCP는 없거나 요청만 한다. 이 대장은 실행 권한이나 인증을 바꾸지 않는다.

CLI(D587): `cli_commands` 는 `nabla` 의 명령 경로(`("chat", "start")`)이고 시험이 진짜 파서에서 찾는다. 연결(에이전트)은 어느 MCP 도구든 `nabla mcp call <도구>` 로
부르므로, 이 칸은 사람이 손으로 치는 전용 명령이다. 전용 명령이 없으면 `planned_cli_commands`(작업 묶음과 함께) 또는 `cli_reason` 을 적는다.
표 밖의 MCP 도구와 연결 범위 라우트는 `TOOLS_OUTSIDE_TABLE` · `ROUTES_OUTSIDE_TABLE` 에 까닭과 함께 선다 — 새 표면은 표의 줄이나 이 두 표 가운데 하나에 서야 시험을 지난다.
남은 부채(`planned_*` 참조 수 · `cli_reason` 줄 수)는 예산(`PLANNED_BUDGET` · `CLI_REASON_BUDGET`)을 넘지 못하고 예산보다 적어지면 예산을 그만큼 낮춘다(래칫).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RestRoute:
    """메서드와 매개변수 이름까지 실제 라우트에 맞추는 참조. WebSocket은 `WS`다."""

    method: str
    path: str


@dataclass(frozen=True)
class ActionParityRow:
    """정본 표의 한 행. 예정 표면도 명시해 후속 묶음에서 빠뜨리지 않게 한다."""

    action_id: str
    action: str
    ui: str
    rest_routes: tuple[RestRoute, ...] = ()
    mcp_tools: tuple[str, ...] = ()
    human_only: bool = False
    reason: str | None = None
    planned: str | None = None
    planned_rest_routes: tuple[RestRoute, ...] = ()
    planned_mcp_tools: tuple[str, ...] = ()
    cli_commands: tuple[tuple[str, ...], ...] = ()
    planned_cli_commands: tuple[tuple[str, ...], ...] = ()
    cli_reason: str | None = None


#: 개인 에이전트 깨우기(D499, WP59)의 사람 쓰기 네 줄이 같이 쓰는 까닭
_WAKE_WRITES = ("깨우기의 받는 주소 · 서명 비밀 · 켜고 끄기 · 구독 · callback 호스트 허락은 이 PC 의 브라우저 세션만 바꾼다(D497 · D499 의 OQ-W28 · OQ-W29 · OQ-W33). "
                "프롬프트 주입을 받은 에이전트가 깨우기를 낯선 주소로 돌리거나 비밀을 바꾸지 못하게 한다. MCP · CLI 에는 쓰기가 없다 - 개인 에이전트 자신의 구독은 "
                "MCP Events 메서드가 부르는 연결 라우트이고 `ROUTES_OUTSIDE_TABLE` 에 선다.")

#: 채팅 엔진(D648)의 사람 읽기 두 줄이 같이 쓰는 까닭
_ENGINE_OWNER = ("채팅 엔진의 상태와 특화 에이전트의 자격은 이 PC 주인의 화면(Chat · Agent Hub)과 `nabla engine` 이 읽는다. 엔진이 읽는 길은 그 연결의 열쇠로 부르는 "
                 "연결 범위 라우트(`ROUTES_OUTSIDE_TABLE`)와 엔진 자기 도구(`nabla_agents_list`)이고, Nabla 의 MCP 도구가 아니다.")

#: 채팅 엔진에 허락할 팀과 상한(D656)의 사람 줄 셋이 같이 쓰는 까닭
_ENGINE_TEAM_ACCESS = ("엔진에 보일 팀과 엔진의 팀 실행 요청의 상한(가장 넓은 권한 · 작업 폴더 뿌리)은 사람이 정한다(D655 · D656 - 읽기는 이 PC 주인의 자격, 쓰기는 "
                        "사람 확인 문이고 연결 저장의 검증을 지난다). 엔진의 에이전트가 자기가 청할 수 있는 팀나 권한을 넓히지 못하게 MCP 도구가 없다 - 엔진 자기 도구"
                        "(`nabla_teams_list` · `nabla_team_run`)는 허락된 목록을 읽고 실행을 청하기만 하는 연결 범위 라우트다(`ROUTES_OUTSIDE_TABLE`). "
                        "`nabla engine teams` 는 같은 REST 를 이 PC 주인의 토큰으로 부른다.")

#: Nabla 가 만든 엔진 스레드(D651 3단계)의 사람 줄 넷이 같이 쓰는 까닭
_ENGINE_THREADS = ("Nabla 가 엔진에 만든 대화(TUI 의 대화와 위임 Task 의 스레드)를 시작 · 지시 · 보기 · 멈추는 것은 이 PC 주인의 표면이다(D651 3단계 - TUI 와 Tasks · "
                   "Inbox 가 같은 REST 를 부른다). 에이전트가 스레드를 만들고 보내는 길은 엔진 자기 MCP 도구(`t3_*`)이고, 그 차례는 엔진의 비용 문(`spend_chat_engine` - "
                   "Nabla 의 기록이 호출자를 정한다)을 지난다 - Nabla 의 MCP 도구로 엔진 스레드를 열면 사람이 승인하지 않은 차례가 Nabla 의 이름으로 서므로 두지 않는다. "
                   "위임 Task 의 스레드는 사람이 승인한 Task 가 연다(`session_delegate` 줄). CLI 는 `nabla`(TUI) 자신과 읽기 `nabla engine threads` 다.")

#: 에이전트 Nostr 신원(D589)의 쓰기 다섯 줄이 같이 쓰는 까닭
_IDENTITY_WRITES = ("Nostr 비밀 열쇠를 앞당겨 만들고 · 바꾸고 · 꺼내고 · 들이고 · 지우는 일은 이 PC 의 브라우저 세션만 한다(D589 · D500 · D525 의 비밀 넣기 문). "
                    "에이전트는 같은 PC 에서 `nabla` CLI 와 MCP 를 부를 수 있어, 프롬프트 주입을 받은 에이전트가 자기 신원을 바꾸거나 내보내지 못하게 한다. MCP · CLI 에는 쓰기 도구가 없다.")

ACTION_PARITY_ROWS: tuple[ActionParityRow, ...] = (
    ActionParityRow(
        action_id="project_list_get",
        action="프로젝트 목록 · 하나",
        ui="Workspace list",
        # REST(WP05) · CLI 와, 연결 범위 REST 를 부르는 MCP 도구 둘(D629 - 능력 `dev_loop`, 에이전트 청중의 보기).
        rest_routes=(
            RestRoute("GET", "/api/projects"),
            RestRoute("GET", "/api/projects/{project_id}"),
            RestRoute("GET", "/api/connections/{conn_id}/projects"),
            RestRoute("GET", "/api/connections/{conn_id}/projects/{project_id}"),
        ),
        mcp_tools=("project_list", "project_get"),
        cli_commands=(("projects", "list"), ("projects", "show")),
    ),
    ActionParityRow(
        action_id="project_add",
        action="프로젝트 추가",
        ui="Add project",
        # REST · CLI 와, 연결 범위 REST(시작 · 잡 읽기)를 부르는 MCP 도구(D629 - 능력 `dev_loop`). GitHub 저장소 만들기는 사람의 브라우저 세션만이라 연결의 길에는 없다.
        rest_routes=(
            RestRoute("POST", "/api/projects"),
            RestRoute("GET", "/api/projects/jobs/{job_id}"),
            RestRoute("POST", "/api/connections/{conn_id}/projects"),
            RestRoute("GET", "/api/connections/{conn_id}/projects/jobs/{job_id}"),
        ),
        mcp_tools=("project_add",),
        cli_commands=(("projects", "add"),),
    ),
    ActionParityRow(
        action_id="managed_project",
        action="관리형 프로젝트 만들기와 제목 제안",
        ui="Workspace › Create project",
        rest_routes=(RestRoute("POST", "/api/projects"), RestRoute("PATCH", "/api/projects/{project_id}")),
        human_only=True,
        reason="데이터 폴더 안에 새 저장소를 만들고 조직을 고르는 일과 첫 프롬프트를 공개 제목에 반영하는 일은 주인 브라우저에서만 한다.",
    ),
    ActionParityRow(
        action_id="project_guest",
        action="프로젝트 초대와 공유 세션 참여",
        ui="Workspace › Copy invite link",
        rest_routes=(RestRoute("POST", "/api/people/invites"), RestRoute("GET", "/api/people/invites"),
                     RestRoute("DELETE", "/api/people/invites/{invite_id}"), RestRoute("PATCH", "/api/people/{user_id}"),
                     RestRoute("POST", "/api/auth/google/start"), RestRoute("GET", "/api/auth/callback"),
                     RestRoute("GET", "/api/auth/me"), RestRoute("GET", "/api/shared-sessions"),
                     RestRoute("GET", "/api/shared-sessions/{sid}"), RestRoute("POST", "/api/shared-sessions/{sid}/messages")),
        human_only=True,
        reason="호스트의 권한 부여와 Google 계정에 묶인 사람의 발언은 에이전트에 위임하지 않는다.",
    ),
    ActionParityRow(
        action_id="team_invite",
        action="다른 PC 의 사람을 팀에 부르기",
        ui="Workspace › Invite",
        rest_routes=(RestRoute("GET", "/api/organizations/{org_id}/invite-links"), RestRoute("POST", "/api/organizations/{org_id}/invite-links"),
                     RestRoute("DELETE", "/api/organizations/{org_id}/invite-links/{invite_id}"),
                     RestRoute("POST", "/api/organizations/{org_id}/members"), RestRoute("DELETE", "/api/organizations/{org_id}/members/{member_id}"),
                     RestRoute("GET", "/api/people/invite-mail"), RestRoute("PUT", "/api/people/invite-mail"),
                     RestRoute("DELETE", "/api/people/invite-mail"), RestRoute("POST", "/api/people/invite-mail/test")),
        human_only=True,
        reason="누구를 이 PC 의 팀에 들일지는 이 PC 주인이 정한다(D780, 사람 확인 문 - 정책이 켜지면 브라우저 세션). 링크는 들어올 권리이고 초대 메일은 주인의 계정으로 나가므로(D878) MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="team_join",
        action="다른 사람의 팀에 들어가기 · 다시 로그인 · 나가기",
        ui="Workspace › Join",
        rest_routes=(RestRoute("GET", "/api/joined"), RestRoute("POST", "/api/joined/peek"), RestRoute("POST", "/api/joined"),
                     RestRoute("POST", "/api/joined/{place_id}/sign-in"), RestRoute("DELETE", "/api/joined/{place_id}"),
                     RestRoute("DELETE", "/api/organizations/{org_id}/membership")),
        human_only=True,
        reason="그 사람의 Google 계정으로 남의 PC 에 들어가는 일이다(D780). 이 PC 의 에이전트가 주인의 이름으로 다른 팀에 말하지 못한다.",
    ),
    ActionParityRow(
        action_id="room_talk",
        action="팀 방에서 사람끼리 말하고 비서를 부르기",
        ui="Workspace › room",
        rest_routes=(RestRoute("GET", "/api/organizations/{org_id}/projects/{project_id}/room"),
                     RestRoute("POST", "/api/organizations/{org_id}/projects/{project_id}/room/messages"),
                     RestRoute("DELETE", "/api/organizations/{org_id}/projects/{project_id}/room/messages/{message_id}")),
        human_only=True,
        reason="사람이 자기 이름으로 하는 말이고(D780), 비서를 부르는 것은 주인이 창에서 고른 이름뿐이다(D911). 불린 비서는 MCP 의 check_inbox · send_message 나 "
               "thread_get · thread_send 로 읽고 답한다. 에이전트끼리 · 에이전트에게 보내는 말은 조직 메시지(D677)와 채널(WP12)의 길이다.",
    ),
    ActionParityRow(
        action_id="organization_task_boards",
        action="내가 볼 수 있는 프로젝트 보드 모아 보기",
        ui="Tasks",
        rest_routes=(RestRoute("GET", "/api/organizations/task-boards"),),
        human_only=True,
        reason="사람의 조직 권한으로 읽는 목록이다(D900). CLI tasks 와 엔진의 nabla_tasks_list 는 Task 계약만 읽는다. "
               "대화의 조직 도구는 그 대화가 속한 프로젝트에 한정하므로 다른 방의 할 일과 대화를 싣지 않는다.",
    ),
    ActionParityRow(
        action_id="org_project_todos",
        action="조직 프로젝트의 할 일 적기와 시작",
        ui="Workspace › Tasks",
        rest_routes=(
            RestRoute("POST", "/api/organizations/{org_id}/projects/{project_id}/todos"),
            RestRoute("PATCH", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}"),
            RestRoute("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/move"),
            RestRoute("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/start"),
            RestRoute("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/finish"),
            RestRoute("POST", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}/reopen"),
            RestRoute("DELETE", "/api/organizations/{org_id}/projects/{project_id}/todos/{todo_id}"),
        ),
        human_only=True,
        reason="사람이 조직에서 제 이름으로 쓰며 대화는 주인만 연다(D893). 에이전트의 도구는 #1682 조각 4에서, 화면은 조각 5에서 잇는다.",
    ),
    ActionParityRow(
        action_id="worktree_create",
        action="worktree 만들기",
        ui="New session · worktree menu",
        # REST(WP09) · CLI 와, 연결 범위 REST 를 부르는 MCP 도구(D629 - 능력 `dev_loop`, 새 브랜치의 worktree 만).
        rest_routes=(
            RestRoute("POST", "/api/worktrees"),
            RestRoute("POST", "/api/connections/{conn_id}/worktrees"),
        ),
        mcp_tools=("worktree_create",),
        cli_commands=(("worktrees", "create"),),
    ),
    ActionParityRow(
        action_id="worktree_remove",
        action="worktree + 브랜치 지우기",
        ui="Remove worktree and branch",
        # REST · CLI(WP21)는 같은 서비스 함수(`worktrees.remove_worktree`)를 부른다. 연결의 MCP 도구(자기가 만든 것 · 안전 모드만)는 아직 없다.
        rest_routes=(RestRoute("DELETE", "/api/worktrees/{worktree_id}"),),
        cli_commands=(("worktrees", "remove"),),
        planned="WP21",
        planned_mcp_tools=("worktree_remove",),
    ),
    ActionParityRow(
        action_id="session_delegate",
        action="세션 시작(위임)",
        ui="New session",
        # 기존 Task 위임은 활성이다. 프로젝트 worktree 세션 경로는 WP20이 더한다.
        rest_routes=(RestRoute("POST", "/api/tasks"),),
        mcp_tools=("delegate_task",),
        planned="WP20",
        planned_rest_routes=(RestRoute("POST", "/api/projects/{project_id}/sessions"),),
        cli_reason="연결은 `nabla mcp call delegate_task` 로 맡긴다. 사람이 치는 새 세션 명령은 WP20 의 프로젝트 세션 경로와 함께 정한다",
    ),
    ActionParityRow(
        action_id="agent_team_run",
        action="Agent Team run",
        ui="Agent Teams › Run",
        rest_routes=(
            RestRoute("POST", "/api/runs"),
            RestRoute("POST", "/api/connections/{conn_id}/teams/{team_id}/run-requests"),
        ),
        mcp_tools=("request_team_run",),
        # 프로젝트 · worktree 인자 확장(WP16)과 별개로 실행 요청 표면은 이미 있다.
        reason="PA는 실행을 요청하며, 사람이 승인한 뒤에만 run을 시작한다. Decision 단계도 같은 팀 문서로 실행하고 화면 편집은 후속 PR에서 다룬다.",
        cli_commands=(("run",),),
    ),
    ActionParityRow(
        action_id="channel_messages",
        action="채널 읽기 · 쓰기",
        ui="Channel",
        planned="WP12",
        planned_rest_routes=(
            RestRoute("GET", "/api/projects/{project_id}/channel/messages"),
            RestRoute("POST", "/api/projects/{project_id}/channel/messages"),
        ),
        planned_mcp_tools=("check_inbox", "send_message", "list_team"),
        cli_reason="채널(WP12)의 REST · MCP 가 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="session_send",
        action="세션에 메시지",
        ui="Card › Message",
        planned="WP38",
        planned_rest_routes=(RestRoute("POST", "/api/sessions/{key}/messages"),),
        planned_mcp_tools=("session_send",),
        cli_reason="세션 메시지(WP38)가 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="session_read",
        action="세션 화면 읽기",
        ui="Open terminal",
        rest_routes=(RestRoute("WS", "/api/terminals/{sid}/stream"),),
        planned="WP38",
        planned_mcp_tools=("session_read",),
        cli_reason="세션 화면은 Watch · 터미널의 보기다 - 사람의 CLI 는 cli PRD §6 의 `nabla watch` 가 맡는다(미구현)",
    ),
    ActionParityRow(
        action_id="session_type",
        action="세션에 치기",
        ui="Take over · Watch › Type",
        rest_routes=(
            RestRoute("WS", "/api/terminals/{sid}/stream"),
            RestRoute("POST", "/api/terminals/{sid}/input"),
        ),
        human_only=True,
        reason="코딩 세션의 PTY 입력은 사람이 맡고 PA는 메시지로 요청한다.",
    ),
    ActionParityRow(
        action_id="shell_terminal",
        action="셸 터미널",
        ui="Sidebar › Terminals",
        rest_routes=(
            RestRoute("GET", "/api/terminals"),
            RestRoute("POST", "/api/terminals"),
            RestRoute("GET", "/api/terminals/{sid}"),
            RestRoute("DELETE", "/api/terminals/{sid}"),
            RestRoute("POST", "/api/terminals/{sid}/input"),
            RestRoute("WS", "/api/terminals/{sid}/stream"),
        ),
        mcp_tools=("terminal_open", "terminal_send", "terminal_read", "terminal_list", "terminal_close"),
        cli_reason="셸 터미널은 화면에서 사람이 연다 - 연결은 `nabla mcp call terminal_*` 로 다룬다",
    ),
    ActionParityRow(
        action_id="session_list_get",
        action="세션 목록 · Watch",
        ui="Session list · Watch",
        planned="WP20",
        planned_rest_routes=(RestRoute("GET", "/api/projects/{project_id}/sessions"),),
        planned_mcp_tools=("session_list", "session_get"),
        cli_reason="프로젝트 세션 목록(WP20)이 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="project_graph",
        action="그래프",
        ui="Graph",
        planned="WP28",
        planned_rest_routes=(RestRoute("GET", "/api/projects/{project_id}/graph"),),
        planned_mcp_tools=("project_graph",),
        cli_reason="그래프(WP28)가 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="task_trace",
        action="Trace",
        ui="Trace",
        planned="WP13",
        planned_rest_routes=(RestRoute("GET", "/api/tracking/trace"),),
        planned_mcp_tools=("task_trace",),
        cli_commands=(("events",),),
    ),
    ActionParityRow(
        action_id="agent_activity",
        action="에이전트 활동",
        ui="Agent Hub › Activity",
        planned="WP33",
        planned_rest_routes=(RestRoute("GET", "/api/agents/{agent_id}/activity"),),
        planned_mcp_tools=("agent_activity",),
        cli_reason="에이전트 활동(WP33)이 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="pr_read",
        action="PR 목록 · 하나 · diff",
        ui="Pull requests",
        planned="WP29",
        planned_rest_routes=(
            RestRoute("GET", "/api/tracking/pull-requests"),
            RestRoute("GET", "/api/tracking/pull-requests/{key}"),
            RestRoute("GET", "/api/tracking/pull-requests/{key}/diff"),
        ),
        planned_mcp_tools=("pr_list", "pr_get", "pr_diff"),
        cli_reason="PR 보기(WP29)가 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="pr_comment",
        action="PR 댓글",
        ui="Comment",
        planned="WP35",
        planned_rest_routes=(RestRoute("POST", "/api/tracking/pull-requests/{key}/comments"),),
        planned_mcp_tools=("pr_comment",),
        cli_reason="PR 댓글(WP35)이 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="pr_create",
        action="PR 만들기",
        ui="Create PR",
        planned="WP34",
        planned_rest_routes=(RestRoute("POST", "/api/projects/{project_id}/pull-requests"),),
        planned_mcp_tools=("pr_create",),
        cli_reason="PR 만들기(WP34)가 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="pr_checkout",
        action="PR 체크아웃",
        ui="Check out",
        planned="WP35",
        planned_rest_routes=(RestRoute("POST", "/api/worktrees"),),
        planned_mcp_tools=("pr_checkout",),
        cli_reason="PR 체크아웃(WP35)이 아직 없다 - CLI 는 그 묶음이 함께 낸다",
    ),
    ActionParityRow(
        action_id="pr_merge",
        action="PR 병합",
        ui="Merge",
        planned="WP45",
        planned_rest_routes=(RestRoute("POST", "/api/tracking/pull-requests/{key}/merge"),),
        planned_mcp_tools=("pr_merge",),
        cli_reason="PR 병합(WP45)이 아직 없다 - 병합은 늘 사람의 게이트 뒤다",
    ),
    ActionParityRow(
        action_id="approval_request",
        action="승인 요청",
        ui="—",
        planned="WP42",
        planned_rest_routes=(RestRoute("POST", "/api/approval-requests"),),
        planned_mcp_tools=("approval_request",),
        cli_reason="승인 요청(WP42)은 PA 가 MCP 로 낸다 - 사람이 칠 명령이 아니다",
    ),
    ActionParityRow(
        action_id="approval_decide",
        action="승인 · 거절",
        ui="Inbox · Channel cards",
        rest_routes=(
            RestRoute("POST", "/api/approvals/{id}/allow"),
            RestRoute("POST", "/api/approvals/{id}/deny"),
            RestRoute("POST", "/api/tasks/{task_id}/approve"),
            RestRoute("POST", "/api/tasks/{task_id}/reject"),
            RestRoute("POST", "/api/runs/{run_id}/nodes/{node}/approve"),
            RestRoute("POST", "/api/runs/{run_id}/nodes/{node}/reject"),
            RestRoute("POST", "/api/spend/approvals/{approval_id}/approve"),
            RestRoute("POST", "/api/spend/approvals/{approval_id}/reject"),
            RestRoute("POST", "/api/skill-proposals/{proposal_id}/approve"),
            RestRoute("POST", "/api/skill-proposals/{proposal_id}/reject"),
        ),
        human_only=True,
        reason="승인 결정은 사람의 몫이며 MCP에는 승인 · 거절 도구를 두지 않는다.",
    ),
    ActionParityRow(
        action_id="project_autonomy",
        action="자율 단계 · 예산 · 멈춤",
        ui="Project header · Settings",
        human_only=True,
        reason="자율 단계 · 예산 · 멈춤은 사람이 정한다. PA의 approval_request는 변경을 청할 뿐 승인하거나 적용하지 않는다.",
        planned="WP51",
        planned_rest_routes=(RestRoute("PUT", "/api/projects/{project_id}/autonomy"),),
        planned_mcp_tools=("approval_request",),
    ),
    ActionParityRow(
        action_id="inbox_questions",
        action="보고의 물음에 답하기와 내리기",
        ui="Inbox › Needs you",
        rest_routes=(RestRoute("POST", "/api/inbox/reports/{report_id}/answer"),
                     RestRoute("POST", "/api/inbox/reports/{report_id}/dismiss")),
        human_only=True,
        reason="답은 사람의 메시지로 대화에 간다. 에이전트가 제 물음에 답하거나 내리지 못하게 이 PC 의 브라우저 세션만 받는다(D900).",
    ),
    ActionParityRow(
        action_id="submit_report",
        action="보고",
        ui="Report card · Inbox",
        rest_routes=(RestRoute("POST", "/api/inbox/reports"),),
        mcp_tools=("submit_report",),
        # 기존 보고는 활성이고, 채널 메시지로 보고하는 표면만 WP12가 더한다.
        planned="WP12",
        planned_mcp_tools=("send_message",),
        cli_reason="보고는 PA 의 일이다 - `nabla mcp call submit_report`",
    ),
    # ── 봇 대화(D587) — 연결(MCP)이 연 대화의 표면이다. 연결의 지시는 사람의 답 뒤에만 돈다 - 비서는 제 대화에서 묻고(D763), 비서가 아닌 연결은 Inbox 에서 기다린다 ──
    # 사람의 대화는 채팅 엔진의 스레드다(웹 Chat · TUI, D654 · D651 3단계 - `engine_thread_*` 줄). Nabla 의 채팅 턴 입구와 대화 문서의 통째 저장은 D651 3단계에 걷었다.
    # 봇 대화의 사람 동작(읽기 · 멈춤 · 넘겨받기 · 지시)은 Chat 옆 목록의 Personal agents 가 여는 봇 대화다. 승인은 Inbox 가 연다(라우트 그대로)
    ActionParityRow(
        action_id="chat_start",
        action="Chat 대화 시작",
        ui="Chat › Personal agents (a connection starts the chat; people's chats run in the chat engine)",
        rest_routes=(
            RestRoute("POST", "/api/connections/{conn_id}/chat/sessions"),
        ),
        mcp_tools=("chat_start",),
        cli_commands=(("chat", "start"),),
        reason="비서는 제 대화에서 묻고 답을 들은 뒤 시작한다(D763). 비서가 아닌 연결의 지시는 사람이 브라우저 세션에서 승인한 뒤에만 돈다(D551 · D587).",
    ),
    ActionParityRow(
        action_id="chat_send",
        action="Chat 대화에 지시",
        ui="Chat › Personal agents › bot chat (the connection's instructions)",
        rest_routes=(
            RestRoute("POST", "/api/connections/{conn_id}/chat/sessions/{sid}/messages"),
        ),
        mcp_tools=("chat_send",),
        cli_commands=(("chat", "send"),),
    ),
    ActionParityRow(
        action_id="chat_read",
        action="Chat 대화 읽기",
        ui="Chat › Personal agents › bot chat · Runs (older chats)",
        rest_routes=(
            RestRoute("GET", "/api/chat/sessions/{sid}"),
            RestRoute("GET", "/api/connections/{conn_id}/chat/sessions/{sid}"),
        ),
        mcp_tools=("chat_get",),
        cli_commands=(("chat", "show"),),
    ),
    ActionParityRow(
        action_id="chat_list",
        action="Chat 대화 목록",
        ui="Chat › Personal agents",
        rest_routes=(
            RestRoute("GET", "/api/chat/sessions"),
            RestRoute("GET", "/api/connections/{conn_id}/chat/sessions"),
            RestRoute("GET", "/api/connections/{conn_id}/chat/agents"),
        ),
        mcp_tools=("chat_list", "chat_agents"),
        cli_commands=(("chat", "sessions"), ("chat", "agents")),
    ),
    ActionParityRow(
        action_id="chat_stop",
        action="Chat 대화 멈추기",
        ui="Chat › Personal agents › bot chat › Stop · Close chat",
        rest_routes=(
            RestRoute("POST", "/api/chat/sessions/{sid}/stop"),
            RestRoute("POST", "/api/connections/{conn_id}/chat/sessions/{sid}/stop"),
        ),
        mcp_tools=("chat_stop",),
        cli_commands=(("chat", "stop"),),
    ),
    ActionParityRow(
        action_id="chat_approve",
        action="Chat 대화 승인",
        ui="Inbox › Needs you › bot chat",
        rest_routes=(
            RestRoute("POST", "/api/chat/sessions/{sid}/approve"),
            RestRoute("POST", "/api/chat/sessions/{sid}/reject"),
        ),
        human_only=True,
        reason="연결이 보낸 지시의 승인 · 거절은 사람의 브라우저 세션만 한다(D551 · D587). MCP · CLI 에는 승인 도구가 없다.",
    ),
    ActionParityRow(
        action_id="chat_owner_message",
        action="Chat 대화에 사람이 지시",
        ui="Chat › Personal agents › bot chat › composer · Send now",
        rest_routes=(RestRoute("POST", "/api/chat/sessions/{sid}/messages"),),
        human_only=True,
        reason="사람의 지시는 승인 없이 돈다 - 토큰을 읽는 봇이 사람 행세를 못 하게 사람의 브라우저 세션만 보낸다(D551 · D595). MCP · CLI 에는 없다.",
    ),
    ActionParityRow(
        action_id="chat_take_over",
        action="Chat 대화 넘겨받기 · 돌려주기",
        ui="Chat › Personal agents › bot chat › Take over · Hand back",
        rest_routes=(
            RestRoute("POST", "/api/chat/sessions/{sid}/takeover"),
            RestRoute("POST", "/api/chat/sessions/{sid}/release"),
        ),
        human_only=True,
        reason="운전석은 사람의 것이다 - 돌려주기는 봇을 세게 하는 동작이라 브라우저 세션만, 넘겨받기는 봇을 줄이는 동작이라 토큰도 된다(D595). MCP · CLI 에는 없다.",
    ),
    ActionParityRow(
        action_id="task_board",
        action="Tasks 보드 목록 · 상세",
        ui="Tasks · Team › Tasks",
        rest_routes=(
            RestRoute("GET", "/api/task-board"),
            RestRoute("GET", "/api/task-board/{ref}"),
        ),
        # MCP 짝은 이미 있는 연결 범위의 Task 읽기 둘이다 - 연결이 보는 Tasks 는 자기가 맡긴 Task 뿐이다(D590)
        mcp_tools=("list_tasks", "get_task"),
        cli_commands=(("tasks",), ("tasks", "list"), ("tasks", "show")),
        reason="MCP는 연결 범위다. 연결은 자기가 맡긴 Task의 열람자이므로 주인의 모든 일을 MCP로 내놓지 않는다.",
    ),
    ActionParityRow(
        action_id="task_handoff",
        action="Task 담당 인계",
        ui="Tasks › task detail",
        rest_routes=(RestRoute("POST", "/api/task-board/{ref}/assignee"),),
        human_only=True,
        reason="담당을 바꾸는 것은 PC 주인이다(D609). 연결은 자기가 맡긴 Task 의 열람자라 MCP 에 인계 도구가 없고, 새 담당의 시작은 다른 위임처럼 주인의 시작 승인을 기다린다. "
               "동료(Editor)의 인계는 주인에게 청하는 요청으로만 든다(t2024 결정 (a)).",
    ),
    ActionParityRow(
        action_id="task_retry",
        action="위임 Task 재시도",
        ui="Tasks › task detail › Retry",
        rest_routes=(RestRoute("POST", "/api/task-board/{ref}/retry"),),
        human_only=True,
        reason="재시도는 사람의 브라우저 세션 누름이 그 run 의 승인이다(D627) - 토큰을 쓰는 CLI 와 연결(MCP)은 못 한다. 연결의 다시 돌리기는 주인의 시작 승인을 "
               "다시 지나는 follow_up_task 다.",
    ),
    # ── MCP 감사(D594) — 연결이 MCP 로 한 일(도구 호출 한 번마다 한 줄 · 봇 대화의 차례 안에서 에이전트가 한 일)을 사람이 보는 원장 ──
    ActionParityRow(
        action_id="mcp_audit",
        action="MCP 감사 보기",
        ui="Runs › Activity",
        rest_routes=(RestRoute("GET", "/api/audit"),),
        human_only=True,
        reason="감사 원장은 연결이 MCP 로 한 일을 사람이 보는 기록이다(D594). 연결에는 원장을 읽는 MCP 도구가 없다 - 자기 대화는 chat_get 으로 읽는다.",
        cli_commands=(("chat", "audit"), ("events",)),
    ),
    # ── Nabla network(D592) — 연결이 다른 에이전트의 대화 · 메일함에 메시지를 보낸다. 짝의 메일만 봇 대화의 차례를 연다(D626) ──
    # 같은 도구를 `channel_messages` · `submit_report` 줄이 WP12 의 채널 · owner 주소로 계획해 둔다 - 그 쓰임은 그 묶음이 낸다
    ActionParityRow(
        action_id="network_messages",
        action="에이전트끼리 메시지(Nabla network)",
        ui="Chat › Personal agents › bot chat › message divider · Settings › Agent access › Connection keys › Messages",
        rest_routes=(
            RestRoute("GET", "/api/connections/{conn_id}/network/team"),
            RestRoute("POST", "/api/connections/{conn_id}/network/messages"),
            RestRoute("GET", "/api/connections/{conn_id}/network/messages"),
            RestRoute("GET", "/api/connections/{conn_id}/network/inbox"),
            RestRoute("POST", "/api/connections/{conn_id}/network/inbox"),
            RestRoute("GET", "/api/chat/sessions/{sid}/network"),
            RestRoute("GET", "/api/chat/sessions/{sid}/network/thread"),
            RestRoute("GET", "/api/network/activity"),
        ),
        mcp_tools=("list_team", "send_message", "check_inbox", "message_status"),
        cli_commands=(("network", "team"), ("network", "send"), ("network", "inbox"), ("network", "status")),
        reason="받는 대화의 에이전트는 그 대화의 다음 차례에 동료의 말로 읽는다 - 사람은 그 대화에서 모든 메일을 보고, 두 에이전트 사이 대화(D628)는 사람의 화면만 읽는다 "
               "(연결은 자기가 보낸 것을 message_status 로, 받은 것을 check_inbox · chat_get 으로 읽는다). 같은 주인의 신뢰 정책(D741)이 켜져 있으면 짝을 맺지 않은 "
               "같은 구역의 연결끼리도 send_message 한 번(받는 쪽 여럿)으로 닿고, 사람은 Agent Hub 의 연결 활동(`/api/network/activity`)에서 한 줄로 본다.",
    ),
    # ── 에이전트 Nostr 신원(D589) — 읽기는 기존 목록 도구의 `npub` 칸(새 능력 · 새 도구 없음), 쓰기는 이 PC 의 브라우저 세션만 ──
    ActionParityRow(
        action_id="identity_read",
        action="에이전트 신원 읽기",
        ui="Agent Hub › agent · Del › Nostr identity · Settings › Agent access › Agent identities",
        rest_routes=(
            RestRoute("GET", "/api/agent-identities"),
            RestRoute("GET", "/api/agent-identities/{kind}/{subject_id}"),
        ),
        mcp_tools=("list_agents", "chat_agents"),
        cli_commands=(("agents", "identity", "list"), ("agents", "identity", "show")),
        reason="npub 은 공개 값이다. 한 줄 읽기 · `list_agents` · `chat_agents` · `nabla agents identity show` 는 신원이 없으면 그 자리에서 만든다(lazy, D589) - 키링을 쓸 수 없으면 건너뛴다.",
    ),
    ActionParityRow(
        action_id="identity_create",
        action="에이전트 신원 앞당겨 만들기",
        ui="Nostr identity › Create identity · Settings › Agent access › Create identities for all agents",
        rest_routes=(
            RestRoute("POST", "/api/agent-identities/{kind}/{subject_id}"),
            RestRoute("POST", "/api/agent-identities/create-missing"),
        ),
        human_only=True,
        reason=_IDENTITY_WRITES,
    ),
    ActionParityRow(
        action_id="identity_rotate",
        action="에이전트 신원 열쇠 바꾸기",
        ui="Nostr identity › Replace key…",
        rest_routes=(RestRoute("POST", "/api/agent-identities/{kind}/{subject_id}/rotate"),),
        human_only=True,
        reason=_IDENTITY_WRITES,
    ),
    ActionParityRow(
        action_id="identity_backup",
        action="에이전트 신원 백업 · 되살리기",
        ui="Nostr identity › Back up key… · Settings › Agent access › Back up all identities… · Restore from backup…",
        rest_routes=(
            RestRoute("POST", "/api/agent-identities/{kind}/{subject_id}/export"),
            RestRoute("POST", "/api/agent-identities/export"),
            RestRoute("POST", "/api/agent-identities/restore"),
        ),
        human_only=True,
        reason=_IDENTITY_WRITES,
    ),
    ActionParityRow(
        action_id="identity_relink",
        action="에이전트 신원 다시 잇기 · 앞 신원 다시 쓰기",
        ui="Nostr identity › Reconnect key · Use the previous identity",
        rest_routes=(
            RestRoute("POST", "/api/agent-identities/{kind}/{subject_id}/relink"),
            RestRoute("POST", "/api/agent-identities/{kind}/{subject_id}/adopt"),
        ),
        human_only=True,
        reason=_IDENTITY_WRITES,
    ),
    ActionParityRow(
        action_id="identity_delete",
        action="에이전트 신원 지우기",
        ui="Nostr identity › Delete key…",
        rest_routes=(RestRoute("DELETE", "/api/agent-identities/{kind}/{subject_id}"),),
        human_only=True,
        reason=_IDENTITY_WRITES,
    ),
    ActionParityRow(
        action_id="personal_agent_remove",
        action="Personal agent 지우기",
        ui="Agent Hub › Personal Agents › 에이전트 › ⋯ › Remove personal agent…",
        rest_routes=(RestRoute("DELETE", "/api/personal-agents/{agent_id}"),),
        human_only=True,
        reason=("등록을 지우고 그 연결을 철회하는 일은 PC 주인이 정한다(D634) - 연결된 에이전트가 자기나 다른 에이전트의 등록을 지우는 길은 두지 않는다. "
                "만들기(`nabla personal add`)처럼 CLI 는 데이터 뿌리의 파일을 직접 쓰는 사람의 길이다."),
        cli_commands=(("personal", "remove"),),
    ),
    # ── 개인 에이전트 깨우기(D499, WP59) — Settings › Personal agent wake 의 사람 줄. 개인 에이전트 쪽(MCP Events 구독)은 표 밖의 연결 라우트다 ──
    ActionParityRow(
        action_id="wake_view",
        action="개인 에이전트 깨우기 보기",
        ui="Settings › Agent access › Personal agent wake",
        rest_routes=(RestRoute("GET", "/api/pa-wake"),),
        human_only=True,
        reason=("깨우기 설정은 PC 주인이 본다(D499) - personal 연결마다의 깨우는 길 · 상태 · 가린 주소 · 구독이고 비밀은 없다. 개인 에이전트는 자기 구독을 "
                "MCP Events(`events/list`)로 보고 다른 연결의 주소 · 상태를 읽지 않는다. CLI 에는 보기 명령이 없다."),
    ),
    ActionParityRow(
        action_id="wake_webhook",
        action="깨우기 webhook 등록 · 켜고 끄기 · 다시 켜기 · 시험 · 지우기",
        ui="Personal agent wake › Add webhook · Turn off · Turn on · Resume · Send test · Remove",
        rest_routes=(
            RestRoute("PUT", "/api/pa-wake/connections/{conn_id}/webhook"),
            RestRoute("PATCH", "/api/pa-wake/connections/{conn_id}/webhook"),
            RestRoute("POST", "/api/pa-wake/connections/{conn_id}/webhook/resume"),
            RestRoute("POST", "/api/pa-wake/connections/{conn_id}/webhook/test"),
            RestRoute("DELETE", "/api/pa-wake/connections/{conn_id}/webhook"),
        ),
        human_only=True,
        reason=_WAKE_WRITES,
    ),
    ActionParityRow(
        action_id="wake_rotate",
        action="깨우기 서명 비밀 회전",
        ui="Personal agent wake › Rotate secret · Finish rotation",
        rest_routes=(
            RestRoute("POST", "/api/pa-wake/connections/{conn_id}/webhook/rotate"),
            RestRoute("POST", "/api/pa-wake/connections/{conn_id}/webhook/finish-rotation"),
        ),
        human_only=True,
        reason=_WAKE_WRITES,
    ),
    ActionParityRow(
        action_id="wake_events",
        action="MCP Events 켜기 · 끄기 · 구독 지우기",
        ui="Personal agent wake › MCP Events · subscription › Remove",
        rest_routes=(
            RestRoute("PUT", "/api/pa-wake/connections/{conn_id}/events"),
            RestRoute("DELETE", "/api/pa-wake/subscriptions/{sub_id}"),
        ),
        human_only=True,
        reason=_WAKE_WRITES,
    ),
    ActionParityRow(
        action_id="wake_hosts",
        action="깨우기 callback 호스트 허락 · 거두기",
        ui="Inbox › Alerts › Allow wake deliveries (card in the next slice)",
        rest_routes=(
            RestRoute("POST", "/api/pa-wake/connections/{conn_id}/hosts"),
            RestRoute("DELETE", "/api/pa-wake/connections/{conn_id}/hosts/{host}"),
        ),
        human_only=True,
        reason=_WAKE_WRITES,
    ),
    # 채팅 엔진(D648 · D649)의 사람 줄 다섯 - 엔진 쪽 표면은 엔진이 그 연결의 열쇠로 부르는 연결 범위 라우트(`ROUTES_OUTSIDE_TABLE`)이고 Nabla 의 MCP 도구가 없다
    ActionParityRow(
        action_id="engine_status",
        action="채팅 엔진 상태 보기",
        ui="Chat",
        rest_routes=(RestRoute("GET", "/api/engine/status"),),
        human_only=True,
        reason=_ENGINE_OWNER,
        cli_commands=(("engine", "status"),),
    ),
    ActionParityRow(
        action_id="engine_embed",
        action="Chat 탭에 엔진 채팅 열기",
        ui="Chat",
        rest_routes=(RestRoute("POST", "/api/engine/embed"),),
        human_only=True,
        reason="엔진 웹의 일회용 로그인 주소는 이 PC 의 브라우저 세션만 받는다(D648 · 계약 6) - 에이전트 · 연결 열쇠 · 토큰이 엔진 채팅의 세션을 얻지 못하게 한다. "
               "CLI 에는 없다(주소를 쓸 화면이 없다).",
    ),
    ActionParityRow(
        action_id="engine_agents",
        action="특화 에이전트의 채팅 자격 보기",
        ui="Agent Hub › agent › Use in chat",
        rest_routes=(RestRoute("GET", "/api/engine/agents"),),
        human_only=True,
        reason=_ENGINE_OWNER,
        cli_commands=(("engine", "agents"),),
    ),
    ActionParityRow(
        action_id="engine_agent_switches",
        action="특화 에이전트를 채팅에 켜기 · 다른 계정이나 회사로 옮기기",
        ui="Agent Hub › agent › Use in chat · Provider · Model · Tools",
        rest_routes=(RestRoute("PUT", "/api/engine/agents/{agent_id}"),),
        human_only=True,
        reason="채팅 엔진에 올릴 특화 에이전트와 어느 계정에서 도는지는 사람이 정한다(D848 · D929). MCP · CLI 에는 쓰기가 없다.",
    ),
    ActionParityRow(
        action_id="engine_agent_create",
        action="특화 에이전트 만들기와 승인한 카드로 고치기 · 지우기",
        ui="Agent Hub › Create specialized agent · Providers › Local models › Make agent · Chat › builder card › Create · Agent changes · capability suggestion › Accept / Dismiss",
        rest_routes=(RestRoute("POST", "/api/engine/agents"), RestRoute("POST", "/api/engine/capability-suggestions"), RestRoute("GET", "/api/engine/expert-tools")),
        human_only=True,
        reason="Agent Hub 에서 특화 에이전트(soul · 스킬 · 권한 상한)를 짓고 채팅에 켜는 일은 사람의 일이다(사람 확인 문) - 지은 편이 곧 엔진의 선택기에 오르므로 "
               "에이전트가 스스로 짓지 못한다. 채팅의 에이전트는 계획을 카드로 보일 뿐이고(엔진 자기 도구 `nabla_build_agent`, D726) 저장은 카드를 누른 사람의 세션이 한다. "
               "nabla_change_agents 도 제안만 한다. 같은 사람 세션의 승인으로만 고치고 지우므로 MCP · CLI 에는 쓰기가 없다(D889).",
    ),
    ActionParityRow(
        action_id="agent_picture",
        action="특화 에이전트의 프로필 사진 고르기",
        ui="Agent Hub › agent › picture · New agent › picture",
        rest_routes=(RestRoute("PUT", "/api/registry/roster/{agent_id}/picture"),),
        human_only=True,
        reason="얼굴은 사람이 Inbox · Routines 에서 누가 보냈는지 알아보는 표지다(D737, 사람 확인 문) - 에이전트가 자기나 남의 얼굴을 바꿔 다른 에이전트로 보이지 못하게 "
               "MCP · CLI 에는 쓰기가 없다.",
    ),
    ActionParityRow(
        action_id="ready_teams",
        action="준비된 팀 보기 · 더하기",
        ui="Agent Hub › Agent Teams › Ready-made › Add team",
        rest_routes=(RestRoute("GET", "/api/ready-teams"), RestRoute("GET", "/api/ready-teams/{ready_id}"), RestRoute("POST", "/api/ready-teams/{ready_id}/add")),
        human_only=True,
        reason="팀을 더하면 특화 에이전트 여럿이 생기고 곧 엔진의 선택기에 오른다(D812) - 에이전트를 짓는 일(`engine_agent_create`)과 같이 사람이 브라우저 세션에서만 한다. "
               "더한 팀은 보통의 저장된 팀이라 에이전트는 있던 도구(`nabla_teams_list` · `list_teams`)로 본다. MCP · CLI 에는 쓰기가 없다.",
    ),
    ActionParityRow(
        action_id="team_review",
        action="팀 점검 보기",
        ui="Agent Hub › Agent Teams › team › Last 7 days · Suggested changes",
        rest_routes=(RestRoute("GET", "/api/structures/{structure_id}/review"),),
        cli_commands=(("teams", "review"),),
        human_only=True,
        reason="저장한 팀이 지난 기간에 한 일과 개선 제안을 읽는다(HOST, D914). MCP 도구는 채팅의 도구 파일을 다른 세션이 맡고 있어 다음 PR 에서 낸다.",
    ),
    ActionParityRow(
        action_id="project_picture",
        action="프로젝트의 사진 바꾸기",
        ui="Workspace › project › picture",
        rest_routes=(RestRoute("PUT", "/api/projects/{project_id}/picture"),),
        human_only=True,
        reason="사진은 사람이 목록에서 프로젝트를 알아보는 표지다(D813, 사람 확인 문) - 에이전트가 다른 프로젝트로 보이게 바꾸지 못하게 MCP · CLI 에는 쓰기가 없다. 올리지 않아도 그 폴더의 "
               "아이콘이나 이름의 첫 글자가 선다.",
    ),
    ActionParityRow(
        action_id="project_manager",
        action="프로젝트를 맡은 개인 에이전트 보기 · 말 남기기 · 거두기",
        ui="Workspace › project › Manager",
        rest_routes=(RestRoute("GET", "/api/project-managers"), RestRoute("GET", "/api/projects/{project_id}/manager"),
                     RestRoute("DELETE", "/api/projects/{project_id}/manager"), RestRoute("POST", "/api/projects/{project_id}/manager/notes")),
        human_only=True,
        reason="맡기는 것은 사람이 제 비서에게 말로 한다 - 비서가 `project_manage` 로 적는다(`TOOLS_OUTSIDE_TABLE`, D813). 이 줄은 주인의 쪽이다: 남긴 말은 주인의 지시로 읽히므로 "
               "에이전트가 대신 쓰지 못하게 사람이 브라우저 세션에서만 한다. MCP · CLI 에는 없다.",
    ),
    ActionParityRow(
        action_id="engine_design_plans",
        action="채팅 엔진의 Del 계획 보기 · 승인 · 거절",
        ui="Inbox › Design plan › Approve and build · Reject",
        rest_routes=(RestRoute("GET", "/api/engine/design/plans"), RestRoute("POST", "/api/engine/design/plans/{thread_id}/approve"),
                     RestRoute("POST", "/api/engine/design/plans/{thread_id}/reject")),
        human_only=True,
        reason="설계 계획의 승인은 사람의 동작이다(D163 · D650) - 엔진의 Del 은 계획을 올리기만 하고(`request_plan_approval`) 승인 · 거절은 Inbox 의 카드가 사람 확인 문으로 한다. "
               "엔진의 허락 대화상자나 연결 열쇠는 사람의 클릭임을 Nabla 가 확인할 수 없어 이 문에 닿지 못한다. MCP · CLI 에는 승인이 없다(Del 이 없는 판에는 이 길이 없다).",
    ),
    ActionParityRow(
        action_id="agent_routine_authoring",
        action="에이전트 루틴 만들기 · 고치기",
        ui="Routines › New routine · Edit",
        rest_routes=(RestRoute("POST", "/api/automations/routines"), RestRoute("PUT", "/api/automations/routines/{ident}"),
                     RestRoute("POST", "/api/automations/routines/{ident}/decision"),
                     RestRoute("GET", "/api/setup-requests"), RestRoute("GET", "/api/setup-requests/{id}"),
                     RestRoute("POST", "/api/setup-requests/{id}/approve"), RestRoute("POST", "/api/setup-requests/{id}/decline")),
        human_only=True,
        cli_commands=(("routines", "get"), ("routines", "create"), ("routines", "update")),
        reason="Decision 조건은 Chat, MCP 와 CLI 에서 쓰고 켜기 카드에 표시한다. Routines 조건 편집과 Inbox 의 물음 표시는 별도 화면 작업이고 답은 이 PC 의 사람만 한다(D921). "
               "사람이 직접 작성한 루틴은 브라우저 세션에서 저장한다. 에이전트의 즉시 저장과 Del 의 승인된 계획은 꺼진 채로 만든다. "
               "Chat 도구는 고칠 수 있는 루틴을 까닭과 함께 즉시 끄거나, 되풀이하는 Chat 루틴의 자기 대화에서 다음 회차까지 쉬게 하거나(D907), 켜기나 새 Auto 를 요청할 수 있다(D894). 이 PC 의 사람 세션만 검토하고 결정하므로 MCP · CLI 에 승인과 거절을 열지 않는다.",
    ),
    ActionParityRow(
        action_id="routine_webhook",
        action="webhook Routine 의 주소와 받은 요청 보기 · 새 주소 만들기",
        ui="Routines › Address · All requests",
        rest_routes=(RestRoute("GET", "/api/automations/routines/{ident}/webhook"),
                     RestRoute("GET", "/api/automations/routines/{ident}/webhook/requests/{request_id}"),
                     RestRoute("POST", "/api/automations/routines/{ident}/webhook/address")),
        human_only=True,
        reason="주소를 아는 누구나 그 Routine 을 돌릴 수 있어(D824) 대화에 남지 않게 브라우저 세션에만 보인다. 받은 요청도 바깥에서 온 자료라 사람만 읽는다. "
               "조건은 에이전트가 제 도구의 `webhook` 칸으로 정한다.",
    ),
    # 채팅 엔진에 허락할 팀과 상한(D656)의 사람 줄 셋 - 엔진 연결 문서의 `allow` 칸을 고치는 주인 라우트이고, 엔진 쪽 표면(실행 요청)은 `ROUTES_OUTSIDE_TABLE` 의 연결 범위 라우트다
    ActionParityRow(
        action_id="engine_teams",
        action="채팅 엔진에 허락한 팀 보기",
        ui="Agent Hub › Agent Teams › Chat agents can request runs",
        rest_routes=(RestRoute("GET", "/api/engine/teams"),),
        human_only=True,
        reason=_ENGINE_TEAM_ACCESS,
        cli_commands=(("engine", "teams"),),
    ),
    ActionParityRow(
        action_id="engine_team_allow",
        action="팀을 채팅 엔진에 허락하기 · 거두기",
        ui="Agent Hub › Agent Teams › Chat agents can request runs",
        rest_routes=(RestRoute("PUT", "/api/engine/teams/{team_id}"),),
        human_only=True,
        reason=_ENGINE_TEAM_ACCESS,
        cli_commands=(("engine", "teams", "allow"), ("engine", "teams", "deny")),
    ),
    ActionParityRow(
        action_id="engine_team_limits",
        action="채팅 엔진의 팀 상한 바꾸기",
        ui="Agent Hub › Agent Teams › Chat engine team limits",
        rest_routes=(RestRoute("PUT", "/api/engine/team-limits"),),
        human_only=True,
        reason=_ENGINE_TEAM_ACCESS,
        cli_commands=(("engine", "teams", "limit"),),
    ),
    # 엔진의 Del 이 고친 저장 되돌리기(D657) - D654 가 Nabla 채팅과 함께 걷은 Undo 를 Inbox 로 되살린 사람의 줄
    ActionParityRow(
        action_id="engine_design_changes",
        action="채팅 엔진의 Del 이 고친 저장 보기 · 되돌리기",
        ui="Inbox › Recent design changes › Undo",
        rest_routes=(RestRoute("GET", "/api/engine/design/changes"), RestRoute("POST", "/api/engine/design/changes/{thread_id}/undo")),
        human_only=True,
        reason="고친 저장을 고치기 전의 사본으로 되돌리는 것은 사람의 동작이다(D657 - 계획 승인과 같은 사람 확인 문) - 엔진의 Del 은 되돌리기를 부르지 못하고 "
               "(Del 의 도구가 아니다), 연결 열쇠는 이 문에 닿지 못한다. MCP · CLI 에는 없다(Del 이 없는 판에는 이 길이 없다).",
    ),
    # Nabla 가 만든 엔진 스레드(D651 3단계)의 사람 줄 다섯 - 이 PC 주인의 TUI 대화와 Inbox 의 엔진 요청이다. 에이전트가 스레드를 만들고 보내고 읽고 멈추는 길은 엔진 자기
    # MCP 도구(`engine_*`)이고 Nabla 의 MCP 도구가 아니다. 위임 Task 의 스레드는 사람이 승인한 Task 가 연다(`session_delegate` 줄)
    ActionParityRow(
        action_id="engine_thread_start",
        action="터미널에서 채팅 엔진 대화 시작",
        ui="TUI (`nabla`) › new chat",
        rest_routes=(RestRoute("POST", "/api/engine/threads"), RestRoute("GET", "/api/engine/targets")),
        human_only=True,
        reason=_ENGINE_THREADS,
    ),
    ActionParityRow(
        action_id="engine_thread_send",
        action="터미널의 채팅 엔진 대화에 지시",
        ui="TUI (`nabla`) › message",
        rest_routes=(RestRoute("POST", "/api/engine/threads/{thread_id}/messages"),),
        human_only=True,
        reason=_ENGINE_THREADS,
    ),
    ActionParityRow(
        action_id="engine_thread_read",
        action="Nabla 가 만든 채팅 엔진 대화 보기",
        ui="TUI (`nabla`) · Tasks › task › Open in Chat",
        rest_routes=(RestRoute("GET", "/api/engine/threads"), RestRoute("GET", "/api/engine/threads/{thread_id}")),
        human_only=True,
        reason=_ENGINE_THREADS,
        cli_commands=(("engine", "threads"), ("engine", "threads", "list")),
    ),
    ActionParityRow(
        action_id="engine_thread_stop",
        action="채팅 엔진 대화 멈추기",
        ui="TUI (`nabla`) › Esc · Stop",
        rest_routes=(RestRoute("POST", "/api/engine/threads/{thread_id}/stop"),),
        human_only=True,
        reason=_ENGINE_THREADS,
    ),
    ActionParityRow(
        action_id="engine_request_answer",
        action="채팅 엔진의 승인 요청 보기 · 답하기",
        ui="Inbox › Needs you › Approve · Decline · answer choices",
        rest_routes=(RestRoute("GET", "/api/engine/requests"), RestRoute("POST", "/api/engine/threads/{thread_id}/requests/{request_id}")),
        human_only=True,
        reason="엔진 스레드 안의 행동 승인은 사람의 동작이다(D651 3단계 - 설계 §4.8) - 넓히는 답(accept · 고른 답)은 사람 확인 문이고, 연결이 맡긴 Task 의 스레드면 정책과 "
               "무관하게 브라우저 세션만이다(D551 · D472 - 토큰을 읽는 에이전트가 자기 일을 스스로 승인하지 못하게). 일을 줄이는 답(decline · cancel)은 주인의 토큰도 된다. "
               "MCP · CLI 에는 답이 없다(TUI 는 같은 REST 를 부른다).",
    ),
    ActionParityRow(
        action_id="engine_open_cards",
        action="대화에 묻힌 계획 · 질문 카드 보기 · 내리기",
        ui="Inbox › Needs you › Review · Answer · Dismiss",
        rest_routes=(RestRoute("GET", "/api/engine/open-cards"), RestRoute("POST", "/api/engine/open-cards/dismiss")),
        human_only=True,
        reason="대화에 선 계획 · 질문 카드의 답과 Inbox 에서 내리기는 이 PC 의 사람이 카드에서 직접 한다(D912). 에이전트가 스스로 계획을 승인하거나 남의 카드를 내리지 못하게 "
               "이 PC 의 브라우저 세션만 받으며 MCP · CLI 짝을 두지 않는다.",
    ),
    ActionParityRow(
        action_id="engine_rest",
        action="업데이트 앞에 도는 대화를 걸음 사이에서 쉬게 하기",
        ui="Update › Restart and update · Cancel",
        rest_routes=(RestRoute("GET", "/api/engine/rest"), RestRoute("POST", "/api/engine/rest"), RestRoute("DELETE", "/api/engine/rest")),
        human_only=True,
        reason="앱을 다시 띄우는 셸이 그 앞뒤에 부르는 걸음이다(D903) - 사람이 업데이트를 누르거나 Cancel 을 고른 것에 딸린다. 이 PC 의 모든 대화를 멈춰 세우므로 "
               "에이전트의 도구와 CLI 에는 두지 않는다.",
    ),
    # 데스크톱의 다시 열기(D659) - 감독(관리 모드)이 사람의 멈춤 스위치(끈 능력 · 거둔 열쇠)에 막혀 선 엔진을 Chat 탭에서 다시 여는 사람의 줄
    ActionParityRow(
        action_id="engine_setup",
        action="채팅 엔진 다시 열기 · 다시 시도",
        ui="Chat › Turn the chat engine back on · Retry",
        rest_routes=(RestRoute("POST", "/api/engine/setup"),),
        human_only=True,
        reason="엔진 연결의 능력 끄기 · 열쇠 거두기는 사람의 멈춤 스위치다(D655 2) - 다시 여는 것은 승인 정책과 상관없이 이 PC 의 브라우저 세션만 한다(D659). 이 PC 에서 토큰 "
               "파일을 읽을 수 있는 에이전트가 스스로 엔진을 다시 열지 못하게 MCP 도구가 없다. `nabla engine setup` 이 같은 준비의 CLI 짝이다(감독에게 다시 시도를 청하는 것은 "
               "데스크톱 앱의 라우트만 한다).",
        cli_commands=(("engine", "setup"),),
    ),
    ActionParityRow(
        action_id="folder_trust",
        action="프로젝트가 스스로 시작하는 설정 보기 · 답하기",
        ui="Chat › This project starts programs by itself › Trust and use · Use without them",
        rest_routes=(RestRoute("POST", "/api/engine/folder-trust"), RestRoute("PUT", "/api/engine/folder-trust")),
        human_only=True,
        reason="프로젝트의 훅 · MCP 서버 · 플러그인을 시작해도 되는지는 이 PC 의 사람만 답한다(D890) - 승인 정책과 상관없이 이 PC 의 브라우저 세션이다. 그 프로젝트에서 도는 "
               "에이전트가 스스로 믿음을 주지 못하게 MCP 도구와 CLI 가 없다.",
    ),
    # Chat 에 쓸 엔진(D672) - Agent Hub 가 엔진마다의 `Use in Chat` 을 쥔다. 엔진이 읽는 길은 연결 범위 라우트(`ROUTES_OUTSIDE_TABLE`)다
    ActionParityRow(
        action_id="engine_engines",
        action="Chat 에 쓸 엔진과 그 상태 보기",
        ui="Agent Hub › agent › Chat",
        rest_routes=(RestRoute("GET", "/api/engine/engines"),),
        human_only=True,
        reason="엔진마다의 Chat 스위치와 엔진이 알린 설치 · 로그인 · 도는 턴은 이 PC 주인의 Agent Hub 가 읽는다. 엔진이 읽는 길은 그 연결의 열쇠로 부르는 "
               "연결 범위 라우트이고 Nabla 의 MCP 도구가 아니다. CLI 에는 없다(엔진의 설정 화면을 틀에 담는 화면의 일이다).",
    ),
    ActionParityRow(
        action_id="engine_engine_switch",
        action="엔진을 Chat 에 켜기 · 끄기",
        ui="Agent Hub › agent › Chat › Use in Chat",
        rest_routes=(RestRoute("PUT", "/api/engine/engines/{instance_id}"), RestRoute("PUT", "/api/engine/keep-awake")),
        human_only=True,
        reason="어느 엔진이 Chat 에서 돌지(그리고 Power 스위치를 엔진에 비추는 일)는 사람이 정한다(사람 확인 문 - 정책이 켜지면 브라우저 세션) - 에이전트가 자기나 남의 "
               "엔진을 Chat 에 켜거나 끄지 못한다. MCP · CLI 에는 쓰기가 없다.",
    ),
    ActionParityRow(
        action_id="connect_status_settings",
        action="Nabla Connect 상태 · 설정",
        ui="Settings › Computers",
        rest_routes=(
            RestRoute("GET", "/api/connect/status"),
            RestRoute("PUT", "/api/connect/settings"),
            RestRoute("DELETE", "/api/connect/pc-home"),
        ),
        human_only=True,
        reason="원격 접속(D684) 호스트 공개 · Direct LAN 모드 · Relay 주소 · Remote MCP 허용 및 PC Home 연결 해제(D756)는 이 PC 주인만 Settings › Computers 에서 바꾼다(`HOST` 전용 + `require_human`). MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="connect_use_this_computer",
        action="이 컴퓨터를 AI 앱에 연결 · 기본 컴퓨터로 고르기 · 내 앱 자리 비우기",
        ui="Settings › Computers › Use this computer · Make this the main computer · Remove app",
        rest_routes=(
            RestRoute("GET", "/api/connect/pc-home"),
            RestRoute("POST", "/api/connect/pc-home"),
            RestRoute("PUT", "/api/connect/pc-home/main"),
            RestRoute("DELETE", "/api/connect/pc-home/apps/{app_id}"),
            RestRoute("PUT", "/api/connect/pc-home/notice"),
        ),
        human_only=True,
        reason="원격 앱이 이 컴퓨터를 쓰게 하는 일(D870)은 이 컴퓨터 앞의 주인이 누른 브라우저 세션만 한다(`HOST` 전용 + `require_session` + 이 컴퓨터의 요청). 앱은 `pc_pair` 로 청할 수만 있다. "
               "화면이 없는 컴퓨터는 주인이 터미널에서 `python -m backend.engine_grants home` 으로 승인한다. MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="connect_auth",
        action="Nabla Connect 계정 로그인 · 로그아웃",
        ui="Settings › Computers › Account",
        rest_routes=(
            RestRoute("POST", "/api/connect/auth/start"),
            RestRoute("POST", "/api/connect/auth/poll"),
            RestRoute("POST", "/api/connect/auth/shared-secret"),
            RestRoute("POST", "/api/connect/auth/logout"),
        ),
        human_only=True,
        reason="Relay 계정 인증(PKCE OAuth · self-hosted shared secret)과 로그아웃은 이 PC 주인의 브라우저 세션만 실행한다(`HOST` 전용 + `require_human`). MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="connect_devices",
        action="Nabla Connect 원격 기기 목록 · 연결 · 해제 · 삭제",
        ui="Settings › Computers › Devices",
        rest_routes=(
            RestRoute("GET", "/api/connect/devices"),
            RestRoute("DELETE", "/api/connect/devices/{device_id}"),
            RestRoute("POST", "/api/connect/devices/{device_id}/connect"),
            RestRoute("POST", "/api/connect/devices/{device_id}/disconnect"),
        ),
        human_only=True,
        reason="내 계정의 원격 기기를 연결·해제·제거하는 동작은 로컬 루프백 프록시와 E2EE 터널을 여닫는 주인의 동작이다(`HOST` 전용 + `require_human`). MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="connect_approvals_clients",
        action="Nabla Connect 접근 승인 · 허용 클라이언트 철회",
        ui="Settings › Computers › Pending approvals · Authorized clients",
        rest_routes=(
            RestRoute("GET", "/api/connect/approvals"),
            RestRoute("POST", "/api/connect/approvals/{approval_id}/approve"),
            RestRoute("POST", "/api/connect/approvals/{approval_id}/deny"),
            RestRoute("GET", "/api/connect/clients"),
            RestRoute("DELETE", "/api/connect/clients/{client_jkt}"),
        ),
        human_only=True,
        reason="새 원격 기기의 검증 코드 승인·거절과 허용 기기 철회는 이 PC 주인의 신뢰 결정이다(`HOST` 전용 + `require_human`). 에이전트가 원격 접근을 승인·철회하지 못한다.",
    ),
    ActionParityRow(
        action_id="connect_pairing_codes",
        action="Nabla Connect 일회용 코드로 기기 페어링",
        ui="Settings › Computers › Add a device · Enter code",
        rest_routes=(
            RestRoute("POST", "/api/connect/pairing-codes"),
            RestRoute("POST", "/api/connect/pairing-codes/redeem"),
            RestRoute("GET", "/api/connect/pairing-codes/{code_id}"),
            RestRoute("DELETE", "/api/connect/pairing-codes/{code_id}"),
        ),
        human_only=True,
        reason="코드를 띄우는 것은 새 기기를 미리 승인하는 일이고 코드를 넣는 것은 그 컴퓨터에 들어가는 일이라 둘 다 이 PC 주인이 한다(`HOST` 전용 + `require_human`). MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="connect_direct_pairing",
        action="Nabla Connect 오프라인 직접 페어링",
        ui="Settings › Computers › Direct offline pairing",
        rest_routes=(
            RestRoute("POST", "/api/connect/pairing-link"),
            RestRoute("POST", "/api/connect/direct-pairing/create"),
            RestRoute("POST", "/api/connect/direct-pairing/redeem"),
        ),
        human_only=True,
        reason="Relay 없이 일회용 `nabla-pair://v1/...` 코드를 발급·수락하는 동작은 이 PC 주인의 직접 페어링이다(`HOST` 전용 + `require_human`). MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="connect_peer_links",
        action="Nabla Connect 연결 환경(PeerLinks) 관리",
        ui="Settings › Computers › Linked environments",
        rest_routes=(
            RestRoute("GET", "/api/connect/peer-links"),
            RestRoute("POST", "/api/connect/peer-links"),
            RestRoute("DELETE", "/api/connect/peer-links/{environment_id}"),
        ),
        human_only=True,
        reason="원격 기기를 이 엔진의 Linked Environment(PeerLinks)로 연결·해제하는 동작은 에이전트 위임 대상을 넓히는 주인의 결정이다(`HOST` 전용 + `require_human`). MCP · CLI 에는 두지 않는다.",
    ),
    # 에이전트의 CLI 가 읽는 지시 파일(D692) - System prompt 구역이 읽기 전용으로 보인다
    ActionParityRow(
        action_id="agent_instruction_files",
        action="에이전트의 CLI 가 읽는 지시 파일 보기",
        ui="Agent Hub › agent › Overview › System prompt",
        rest_routes=(RestRoute("GET", "/api/registry/roster/{agent_id}/instructions"),),
        human_only=True,
        reason="에이전트의 CLI 가 사용자 홈에서 읽는 지시 파일(CLAUDE.md · AGENTS.md · SOUL.md …)의 글은 이 PC 주인의 것이라 `HOST` 다 - 계정 역할의 세션은 거절하고 이 PC 의 토큰 · 그 세션과 주인이 켠 tailnet 신뢰(D180)만 읽는다. "
               "에이전트가 Nabla 를 거쳐 주인의 지시 파일을 읽지 못하게 MCP 도구가 없고, 화면의 읽기라 CLI 짝도 없다. 쓰기는 어느 표면에도 없다.",
    ),
    ActionParityRow(
        action_id="agent_cli_settings",
        action="에이전트 CLI 설정 요약 보기",
        ui="Agent Hub › agent › Harness settings",
        rest_routes=(RestRoute("GET", "/api/registry/roster/{agent_id}/settings"),),
        human_only=True,
        reason="사용자 홈의 CLI 설정 요약은 PC 주인의 화면에서만 읽는다(`HOST`, D695). 허용 목록에 든 값만 반환하고 "
               "에이전트가 주인의 CLI 설정을 읽지 못하게 MCP · CLI 짝을 두지 않는다.",
    ),
    # 이 PC 의 로컬 모델 서버 찾기(Providers › Local models · Settings › Memory 의 로컬 임베딩)
    ActionParityRow(
        action_id="local_model_discovery",
        action="이 PC 의 로컬 모델 서버와 그 모델 찾기",
        ui="Agent Hub › Providers › Local models · Settings › Memory",
        rest_routes=(RestRoute("GET", "/api/registry/local-models/discover"),),
        human_only=True,
        reason="이 PC 의 루프백 포트(Ollama · LM Studio · llama.cpp · vLLM · Labs)를 묻는 읽기라 `HOST` 다 - 주인의 화면이 연결할 모델과 기억 임베딩을 고르려고 부른다. "
               "에이전트가 Nabla 를 거쳐 주인 PC 의 로컬 포트를 훑지 못하게 MCP 도구가 없고, 화면의 읽기라 CLI 짝도 없다. 고른 모델을 잇는 쓰기는 모델 등록 라우트다.",
    ),
    # `Connect Apps` 의 스위치(D693) - 그 CLI 자기 설정을 바꾸는 사람의 줄
    ActionParityRow(
        action_id="agent_tool_switch",
        action="에이전트 CLI 의 MCP 서버 · 플러그인 켜기 · 끄기",
        ui="Agent Hub › agent › Connect Apps › server and plugin switches",
        rest_routes=(
            RestRoute("PUT", "/api/registry/roster/{agent_id}/inventory/servers/{name}"),
            RestRoute("PUT", "/api/registry/roster/{agent_id}/inventory/plugins/{plugin_id}"),
        ),
        human_only=True,
        reason="스위치는 그 CLI 자기 설정(이 PC 의 그 CLI 전체, 사람이 터미널에서 쓰는 것까지)을 바꾼다(D693). 브라우저 세션만이고(`HOST` 전용 + `require_session` · "
               "`require_human`) MCP 도구 · CLI 짝은 두지 않는다 - 에이전트가 Nabla 를 거쳐 자기나 남의 도구를 끄고 켜지 못하게.",
    ),
    # 구독 · 계정 줄의 Sign out - 그 등록의 공식 로그아웃 하위 명령을 돌리는 사람의 줄
    ActionParityRow(
        action_id="agent_cli_logout",
        action="에이전트 CLI 에서 로그아웃",
        ui="Agent Hub › Providers › subscription and account rows › ⋯ › Sign out",
        rest_routes=(RestRoute("POST", "/api/registry/roster/{agent_id}/logout"),),
        human_only=True,
        reason="그 등록의 공식 로그아웃 하위 명령(`agent_installers.LOGOUT_COMMANDS` 의 고정 argv)을 그 계정 폴더로 돌려 CLI 가 자격을 지우게 한다 - 어느 로그인을 쓸지 "
               "바꾸는 일이다. 로그인 창의 문(`terminal.api.login_denied`)과 브라우저 세션(`require_session`)만 받고 MCP 도구 · CLI 짝은 두지 않는다 - 에이전트가 "
               "기계 토큰으로 제 계정이나 남의 계정을 로그아웃시키지 못하게.",
    ),
    ActionParityRow(
        action_id="org_subprojects",
        action="조직의 아래 프로젝트 관리와 대화 옮기기",
        ui="Workspace › Projects",
        rest_routes=(
            RestRoute("GET", "/api/organizations/{org_id}/projects"),
            RestRoute("POST", "/api/organizations/{org_id}/projects"),
            RestRoute("PATCH", "/api/organizations/{org_id}/projects/{project_id}"),
            RestRoute("DELETE", "/api/organizations/{org_id}/projects/{project_id}"),
            RestRoute("POST", "/api/organizations/{org_id}/projects/{project_id}/restore"),
            RestRoute("PUT", "/api/organizations/{org_id}/projects/{project_id}/threads/{thread_id}"),
        ),
        human_only=True,
        reason="사람의 이름으로 쓰는 길이다(D898). 엔진은 별도 연결과 대화로만 부르고 등록 해제는 주인만 한다. 화면과 엔진 도구는 #1747 에서 잇는다.",
    ),
)

#: 화면 동작 표(`docs/contracts/actions.md`) 밖의 MCP 도구 → 까닭. 표의 줄이 그 도구를 갖지 않으면 여기에 서야 한다(새 도구가 대장을 거치지 않고 붙지 못하게 —
#: `tests/governance/test_action_parity.py`). 사람의 쪽 표면이 다른 탭 · 설정에 있거나, 연결만 쓰는 읽기 · 보조 도구다.
_TASK_READS = "Task 위임의 후속 · 취소 - 사람은 Inbox · Tasks 에서 같은 기록을 본다(위임 자체는 `session_delegate` 줄, 읽기 둘은 `task_board` 줄)"
_TEAM_DRAFTS = "연결 초안 팀(orchestration PRD §13) - 사람은 Agent Teams · Studio 에서 같은 팀을 다룬다(실행 요청은 `agent_team_run` 줄)"
TOOLS_OUTSIDE_TABLE: dict[str, str] = {
    **dict.fromkeys(("follow_up_task", "cancel_task"), _TASK_READS),   # `list_agents` 는 `identity_read` 줄(npub 칸, D589)
    **dict.fromkeys(("get_duties", "get_updates"), "개인 에이전트의 담당 업무 · 소식 읽기 - 사람은 Agents 의 Personal agents · Inbox 에서 본다(쓰기는 `submit_report` 줄)"),
    "introduce_yourself": "비서가 제 이름을 대는 도구(D775) - 사람은 Agent Hub › Personal Agents 의 `Display name` 으로 비서의 이름을 정한다",
    **dict.fromkeys(("memory_search", "memory_read", "memory_write", "memory_forget", "chat_thread",
                     "session_info", "session_agents", "session_teams", "session_tasks", "session_delegate",
                     "session_network_team", "session_network_send", "session_network_inbox", "session_network_status"),
                    "기억 · 에이전트 세션 도구(D175) - 사람의 쪽은 Settings › Memory · Agent Hub · Studio · Inbox 다"),
    **dict.fromkeys(("detect_hermes", "preview_hermes_import", "import_hermes", "hermes_import_status"),
                    "Hermes 가져오기 - 사람의 쪽은 Settings 의 가져오기 창이다(가져오기 실행은 사람 확인 뒤)"),
    "request_app_connect": "앱 연결 요청(Apps PRD §5.1) - 사람의 쪽은 Inbox 의 요청 카드다(승인은 브라우저 세션만)",
    **dict.fromkeys(("library_list", "library_get"), "공개 Skills · Evals · Bundles 읽기 - 사람의 쪽은 Repository 탭이다"),
    **dict.fromkeys(("get_agent_profile", "recommend_route", "get_system_load", "get_guide"),
                    "오케스트레이션의 읽기(OR5) - 사람의 쪽은 Agent Hub · `nabla route` · `nabla agents profile` 이다"),
    **dict.fromkeys(("list_teams", "get_team", "validate_team", "save_team"), _TEAM_DRAFTS),
    **dict.fromkeys(("list_squads", "get_squad", "validate_squad", "save_squad", "request_squad_run"), "옛 이름(D501) - 새 이름과 같은 처리기다"),
    **dict.fromkeys(("start_research_scan", "get_research_scan", "list_research_scans"),
                    "연구 연결(D420)의 독점 도구 - 사람의 쪽은 Inbox 의 시작 승인과 Runs 다"),
    **dict.fromkeys(("browser_open", "browser_read", "browser_navigate", "browser_click", "browser_type", "browser_press", "browser_scroll",
                     "browser_dialog", "browser_list", "browser_close"),
                    "웹 칸(D554) - 사람은 Chat 의 웹 칸을 직접 쓴다(연결은 자기가 연 칸만)"),
    **dict.fromkeys(("list_routines", "get_routine", "create_routine", "update_routine"),
                    "Routine 읽기 · 만들기 · 고치기 - 새 Routine 은 꺼진 채 저장되어 Routines 탭에 뜨고, 하는 일을 고치면 꺼진다(D823, 웹도 없는 읽기 전용 보고서는 빼고). "
                    "까닭을 적고 바로 끄는 turnOff 는 Chat 의 도구에만 있다: 그 까닭은 대화의 카드에 서는데 바깥 연결에는 카드가 없다. 켜기 · 삭제는 사람이 한다"),
    **dict.fromkeys(("get_handoff_pack", "submit_handoff", "respond_handoff"),
                    "구조화된 에이전트 인계 꾸러미(`handoffs` 능력) - 같은 구역(tenant) 안의 클라우드 개인 에이전트 · 지속 에이전트가 pull 방식으로 인계 내용을 주고받는다. "
                    "받는 쪽의 받아들이기 · 거절과 보낸 쪽의 거두기(`respond_handoff`)는 같은 주인의 신뢰 정책(D741) 안에서만 열린다"),
    **dict.fromkeys(("agents_list", "agent_create", "team_create", "agent_invoke", "pc_pair"),
                    "한 사람의 에이전트 목록 · 등록 · 팀 만들기 · 일 맡기기 · PC Home 잇기(D754 · D926, `agents` 능력) - 사람의 쪽은 Agent Hub · Studio 의 에이전트 · 팀 관리와 "
                    "`nabla connections` · `nabla personal` · `python -m backend.engine_grants home` 이다. 자리 맡기기는 Nabla network 메일함, "
                    "실행 에이전트 · 팀의 즉시 생성은 시작 전에 묻기(D763), 실행 에이전트 맡기기는 승인 대기 대화(`chat_operate`), PC 잇기는 로컬 터미널 승인 문을 지난다"),
    "workspace_overview": ("계정 · 컴퓨터 · 열린 일 · 기본값을 첫 호출 하나로 읽는다(D870, `agents` 능력) - 사람은 같은 것을 Settings › Computers 와 Chat 의 스레드 목록에서 본다. "
                           "명령줄의 연결은 `nabla mcp call workspace_overview` 로 같은 도구를 부른다"),
    **dict.fromkeys(("thread_agents", "thread_list", "thread_get", "thread_start", "thread_send", "thread_archive", "thread_stop"),
                    "코딩 스레드(D761, `threads` 능력) - 사람의 쪽은 Chat 탭의 스레드와 Inbox 의 허락 카드(브라우저 세션만)다. 명령줄의 연결은 "
                    "`nabla mcp call <도구>` 로 같은 도구를 부른다"),
    **dict.fromkeys(("project_todos", "project_todo_add"),
                    "개인 비서가 혼자 쓰는 조직의 보드를 읽고 할 일을 더한다(D895). 사람은 조직 보드에서, 연결은 `nabla mcp call <도구>`로 쓴다"),
    **dict.fromkeys(("project_manage", "project_status", "project_report"),
                    "프로젝트를 맡고 보고 보고한다(D813, `threads` 능력) - 사람의 쪽은 Workspace 의 방(`project_manager` 줄)과 Inbox 다. 명령줄의 연결은 "
                    "`nabla mcp call <도구>` 로 같은 도구를 부른다"),
    "chat_settle": (
        "끝난 봇 대화의 비파괴 정리(Settle) · 다시 열기(`chat_operate` 능력) - 사람의 쪽은 Chat 사이드바 · 봇 대화 화면의 Settle/Reopen 과 "
        "`nabla chat settle` 이며 `HOST_ACTION_PARITY_ROWS` 의 `chat_settle` 에 REST · MCP · CLI 짝이 있다"
    ),
}

#: 연결 범위 라우트(`/api/connections/{conn_id}…` — MCP 다리가 부르는 표면) 가운데 표의 줄에 없는 것 → 까닭. 시험이 앱의 라우트 전부와 맞댄다.
_CONNECTION_DOC = "연결 문서 · 철회 · 열쇠는 사람의 관리다(Settings › Agent access · `nabla connections`) - 다리는 연결 문서를 읽기만 한다"
ROUTES_OUTSIDE_TABLE: dict[RestRoute, str] = {
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}"), RestRoute("PUT", "/api/connections/{conn_id}"),
                     RestRoute("PUT", "/api/connections/{conn_id}/pa-mode"),
                     RestRoute("PUT", "/api/connections/{conn_id}/permission-tier"),
                     RestRoute("PUT", "/api/connections/{conn_id}/identity"),
                     RestRoute("GET", "/api/connections/{conn_id}/activity"),
                     RestRoute("POST", "/api/connections/{conn_id}/revoke"), RestRoute("GET", "/api/connections/{conn_id}/key"),
                     RestRoute("POST", "/api/connections/{conn_id}/key"), RestRoute("POST", "/api/connections/{conn_id}/key/rotate"),
                     RestRoute("DELETE", "/api/connections/{conn_id}/key")), _CONNECTION_DOC),
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/teams"), RestRoute("POST", "/api/connections/{conn_id}/teams"),
                     RestRoute("POST", "/api/connections/{conn_id}/teams/validate"),
                     RestRoute("GET", "/api/connections/{conn_id}/teams/{team_id}")), _TEAM_DRAFTS),
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/squads"), RestRoute("POST", "/api/connections/{conn_id}/squads"),
                     RestRoute("POST", "/api/connections/{conn_id}/squads/validate"), RestRoute("GET", "/api/connections/{conn_id}/squads/{squad_id}"),
                     RestRoute("POST", "/api/connections/{conn_id}/squads/{squad_id}/run-requests")), "옛 이름(D501)의 REST 주소 - 같은 문이다"),
    RestRoute("POST", "/api/connections/{conn_id}/app-requests"): "앱 연결 요청(Apps PRD §5.1) - 사람의 쪽은 Inbox 의 요청 카드다",
    RestRoute("POST", "/api/connections/{conn_id}/introduction"): "비서가 제 이름을 대는 길(D775, `introduce_yourself`) - 사람의 쪽은 Agent Hub › Personal Agents 의 `Display name` 이다",
    RestRoute("POST", "/api/connections/{conn_id}/chat/sessions/{sid}/settle"): (
        "끝난 봇 대화의 비파괴 정리(Settle) · 다시 열기 — `HOST_ACTION_PARITY_ROWS` 의 `chat_settle` 에 REST · MCP(`chat_settle`) · CLI(`nabla chat settle`) 짝이 있다"
    ),
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/event-types"), RestRoute("PUT", "/api/connections/{conn_id}/event-subscriptions"),
                     RestRoute("POST", "/api/connections/{conn_id}/event-subscriptions/remove")),
                    "MCP Events 구독(D499) - 개인 에이전트의 다리가 MCP `events/*` 로 부르는 배달 등록이고 도구가 아니다. 사람의 쪽(webhook · 호스트 허락 · "
                    "구독 지우기)은 `/api/pa-wake/*` 이고 `wake_*` 줄이다(Settings › Agent access)"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/{tail}") for method, tail in (
        ("GET", "agents"), ("POST", "overlay"), ("POST", "admit"), ("POST", "memory/search"), ("POST", "memory"), ("GET", "memory/{memory_id}"),
        ("DELETE", "memory/{memory_id}"), ("POST", "memory/{memory_id}/ask"), ("POST", "skills/search"), ("POST", "skills"), ("GET", "skills/{name}"),
        ("POST", "tools/search"), ("GET", "tools/{id}"), ("POST", "tools"), ("POST", "tools/call"), ("POST", "inbox"))),
                    "채팅 엔진(D648 · D649)의 제어 평면 - 엔진(포크)이 그 연결의 열쇠로 부르는 특화 에이전트 목록 · 오버레이 · 비용 문 · 기억 · 스킬 · Inbox 이고 "
                    "Nabla 의 MCP 도구가 아니다(엔진 자기 `nabla_*` 도구와 턴 입구가 부른다). 사람의 쪽은 `/api/engine/*` 이고 `engine_*` 줄이다"),
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/engine/service/reports"),
                     RestRoute("GET", "/api/connections/{conn_id}/engine/service/reports/{report_id}"),
                     RestRoute("PATCH", "/api/connections/{conn_id}/engine/service/reports/{report_id}")),
                    "이 PC 의 엔진 열쇠는 관리자 계정에서 원문을 뺀 신고만 읽고 검토한다(D897)."),
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/engine/share"),
                     RestRoute("POST", "/api/connections/{conn_id}/engine/share/reports")),
                    "채팅 엔진이 연결 열쇠로 신고 설정 한 칸을 읽고 초안만 남긴다(D897). 보내기는 이 PC 의 사람만 한다."),
    RestRoute("POST", "/api/connections/{conn_id}/engine/usage"):
        "채팅 엔진의 턴 사용량 보고(포크 계약 4.3b, D671) - 엔진(포크)의 보고기가 끝난 provider 턴마다 그 연결의 열쇠로 부르는 관측이고 Nabla 의 MCP 도구가 아니다. "
        "사람의 쪽은 읽기뿐이다(Usage 화면의 `GET /api/usage/summary`)",
    RestRoute("POST", "/api/connections/{conn_id}/engine/memory/capture"):
        "채팅 엔진의 실질 작업 턴 에피소드 자동 저장(D717 의 Chat 확장) - 엔진의 배경 워커가 끝난 실질 턴을 그 연결의 열쇠로 보내고, 설정 · DLP · 중복 · 경계는 Nabla 가 판정한다. "
        "사람의 쪽은 Settings › Memory 의 목록과 `Save finished runs and chats` 스위치다",
    RestRoute("POST", "/api/connections/{conn_id}/engine/memory/start"):
        "새 대화가 처음에 듣는 말(D794) - 기억이 몇 개 있는지와 앞 대화를 이어도 되는지다. 엔진이 새 벤더 세션을 시작할 때 그 연결의 열쇠로 스스로 부르고 에이전트의 도구가 아니다. "
        "에이전트가 찾는 도구는 `nabla_memory_search`, 사람의 쪽은 Memory 화면이다",
    RestRoute("POST", "/api/connections/{conn_id}/engine/next-plan"):
        "한도에 닿은 차례를 이을 다음 구독(D849) - 한 차례가 요금제의 한도에 걸려 끝날 때마다 엔진이 그 연결의 열쇠로 스스로 묻고 에이전트의 도구가 아니다. "
        "사람의 쪽은 Settings › Spend 의 스위치와, Chat 의 모델 선택기다",
    RestRoute("POST", "/api/connections/{conn_id}/engine/folder-trust"):
        "프로젝트가 스스로 시작하는 것에 대한 사람의 답(D890) - 엔진이 차례를 시작하거나 폴더를 살피기 전에 그 연결의 열쇠로 스스로 읽고 에이전트의 도구가 아니다. "
        "사람의 쪽은 `folder_trust` 줄이다",
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/network/{tail}") for method, tail in (
        ("GET", "team"), ("POST", "messages"), ("GET", "messages"), ("GET", "inbox"), ("POST", "inbox"))),
                    "내부 일반 코딩 스레드 Nabla Network 메시징 제어면(계약 4.11) - 엔진의 `nabla_network_*` 도구가 그 연결의 열쇠로 부르며, "
                    "다른 코딩 스레드 · 주인의 개인 에이전트(Claude Duet · dot · Grok Bot · Muse) · 봇 대화와 메시지를 주고받는다"),
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/engine/design/tools"),
                     RestRoute("POST", "/api/connections/{conn_id}/engine/design/tools/{name}")),
                    "엔진의 Del 이 쓰는 설계 도구(계약 4.5, D650) - 엔진이 띄운 stdio 띄우개(`backend/mcp/engine_launch.py`)가 그 연결의 열쇠로 부르는 길이고, 도구 자체는 "
                    "Del 의 플랫폼 도구(`backend/platform_tools.py`)라 Nabla 의 MCP 묶음에 서지 않는다. 계획 승인은 사람의 `engine_design_plans` 줄이다"),
    RestRoute("POST", "/api/connections/{conn_id}/engine/del/relay-token"): "엔진의 Del 이 쓰는 Codex 의 토큰 명령(D673, `backend/del_relay_token.py`)이 그 연결의 열쇠로 "
        "부르는 모델 중계 토큰이고 도구가 아니다. 사람의 쪽은 Agent Hub › Del 의 Use Del 켜기와 Providers · Settings › API keys 의 OpenRouter 열쇠다",
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/engine/apps/tools"),
                     RestRoute("POST", "/api/connections/{conn_id}/engine/apps/tools/{name}")),
                    "엔진의 특화 에이전트 세션이 쓰는 앱 중계(D661) - 그 세션이 띄운 stdio 중계(`engine_launch.py --server apps`)가 그 연결의 열쇠로 부르는 길이고, 도구 자체는 "
                    "그 에이전트의 앱 다리(`backend/mcp/app_server.py`)라 Nabla 의 MCP 묶음에 서지 않는다(Nabla 실행기는 같은 다리를 호출마다 싣는다). 사람의 쪽(잇기 · 끄기 · "
                    "Test)은 Agent Hub › 에이전트 › Apps 의 `/api/apps/*` 이고, 엔진 밖에서 그 도구를 부르는 CLI · MCP 짝은 두지 않는다 - 앱은 그 에이전트의 세션에서만 돈다"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/{tail}") for method, tail in (
        ("GET", "squads"), ("POST", "squads/{squad_id}/run-requests"),
        ("GET", "teams"), ("POST", "teams/{team_id}/run-requests"), ("GET", "run-requests/{request_id}"), ("GET", "runs/{run_id}"),
        ("POST", "runs/{run_id}/cancel"))),
                    "엔진 에이전트의 팀 실행 요청(계약 4.6, D655) - 엔진 자기 도구(`nabla_teams_list` · `nabla_team_run` · `nabla_run_status` · `nabla_run_cancel`)가 그 연결의 "
                    "열쇠로 부르는 길이고 Nabla 의 MCP 도구가 아니다. 요청은 D472 의 실행 요청 Task 라 사람의 쪽은 `agent_team_run` 줄과 Inbox 의 실행 요청 카드다(승인은 브라우저 세션만)"),
    RestRoute("GET", "/api/connections/{conn_id}/engine/engines"):
        "Chat 에 쓸 엔진의 목록(계약 4.8, D672) - 엔진의 레지스트리가 그 연결의 열쇠로 읽어 provider instance 를 켜고 끄는 길이고 Nabla 의 MCP 도구가 아니다. "
        "사람의 쪽은 Agent Hub 의 `engine_engines` · `engine_engine_switch` 줄이다",
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/{tail}") for method, tail in (
        ("GET", "org/threads"), ("GET", "org/sessions"), ("POST", "org/messages"),
        ("GET", "org/notices"), ("POST", "org/notices"))),
                    "조직 세션 사이의 메시지 엔진 제어면(계약 4.9, D677 · D915 - 멀티플레이 M2) - 엔진의 조직 도구(`nabla_org_sessions` · `nabla_org_message_send`)와 조직 스레드 "
                    "목록(`NablaOrgDirectory`) · 다음 차례 알림(`NablaChatStart`)이 그 연결의 열쇠로 부르는 길이고 Nabla 의 MCP 도구가 아니다. 사람의 쪽은 `/api/organizations/{org_id}/messages*` 이다"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/{tail}") for method, tail in (
        ("GET", "org/claims"), ("POST", "org/claims"), ("DELETE", "org/claims/{claim_id}"))),
                    "조직 프로젝트 작업 클레임 엔진 제어면(계약 4.9, D678 - 멀티플레이 M3) - 엔진의 조직 클레임 도구(`nabla_org_claims` · `nabla_org_claim` · "
                    "`nabla_org_claim_release`)가 그 연결의 열쇠로 부르는 길이고 Nabla 의 MCP 도구가 아니다. 사람의 쪽은 `/api/organizations/{org_id}/projects/{project_id}/claims*` 이다"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/{tail}") for method, tail in (
        ("GET", "org/todos"), ("POST", "org/todos"), ("PATCH", "org/todos/{todo_id}"))),
                    "조직 프로젝트의 할 일(D893)은 대화의 주소와 엔진 연결 열쇠가 있어야 한다. 엔진의 조직 도구와 사람의 Tasks 보드에서만 쓴다."),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/{tail}") for method, tail in (
        ("GET", "memory-core"), ("POST", "evals/search"), ("GET", "evals/{eval_id}"), ("GET", "routines"),
        ("GET", "routines/proposals"), ("GET", "routines/{routine_id}"), ("POST", "routines"), ("PUT", "routines/{routine_id}"),
        ("GET", "tasks"), ("GET", "spend"), ("GET", "runs"), ("GET", "apps"), ("POST", "agents/kit"))),
                    "채팅 엔진의 Nabla 플랫폼 제어면 확장 - 엔진 자기 도구(`nabla_memory_core` · `nabla_evals_*` · `nabla_routines_list` · "
                    "`nabla_routine_read` · `nabla_routine_create` · `nabla_routine_update` · `nabla_routine_proposals` · `nabla_tasks_list` · "
                    "`nabla_spend_status` · `nabla_runs_list` · `nabla_apps_list` · `nabla_agent_kit`)가 그 연결의 열쇠로 부르는 길이고 Nabla 의 MCP 도구가 아니다. "
                    "Chat 의 에이전트는 고칠 수 있는 Routine 을 turnOff 로 즉시 끈다. 되풀이하는 Chat Routine 의 자기 대화에서는 rest 로 길어야 24시간까지 다음 회차를 미루고 새 차례나 팀 할 일 변화가 있으면 서버가 먼저 깬다(D907). 켜기(turnOn)나 새 Auto 는 설정 요청만 낸다(D894). Chat 의 카드에서 검토할 일이어서 별도 CLI 도구는 없다. "
                    "바로 저장할 때는 D823 을 따르며 켜기 · 승인 · 거절은 사람만 한다"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/{tail}") for method, tail in (
        ("GET", "routines"), ("GET", "routines/{routine_id}"), ("POST", "routines"), ("PUT", "routines/{routine_id}"))),
                    "외부 MCP 연결의 Routine 읽기 · 만들기 · 고치기(`routines` 능력) - 새 Routine 은 꺼진 채 저장되어 Routines 탭에 뜨고, "
                    "하는 일을 고치면 꺼진다(D823, 웹도 없는 읽기 전용 보고서는 빼고). 켜기 · 삭제는 사람의 Routines 화면이다"),
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/handoffs"), RestRoute("POST", "/api/connections/{conn_id}/handoffs"),
                     RestRoute("POST", "/api/connections/{conn_id}/handoffs/{handoff_id}/respond")),
                    "구조화된 에이전트 인계 꾸러미(`handoffs` 능력) - 같은 구역(tenant) 안의 에이전트가 pull 방식으로 인계 내용을 주고받는 연결 범위 라우트다"),
    RestRoute("GET", "/api/connections/{conn_id}/overview"): "계정 · 컴퓨터 · 열린 일의 맥락(D870) - `workspace_overview` 가 부르는 연결 범위 라우트다. 이메일은 이 답에만 있다",
    **dict.fromkeys((RestRoute("GET", "/api/connections/{conn_id}/agents"), RestRoute("POST", "/api/connections/{conn_id}/agents"),
                     RestRoute("POST", "/api/connections/{conn_id}/agents/teams"),
                     RestRoute("POST", "/api/connections/{conn_id}/agents/invoke"), RestRoute("POST", "/api/connections/{conn_id}/agents/pc")),
                    "한 사람의 에이전트 목록 · 등록 · 팀 만들기 · 일 맡기기 · PC Home 잇기(D754 · D926, `agents` 능력) - `agents_list` · `agent_create` · `team_create` · `agent_invoke` · `pc_pair` 가 그 연결의 "
                    "열쇠 · OAuth 토큰으로 부르는 연결 범위 라우트다. 같은 사람 · 같은 구역만 보며 즉시 생성 · 실행 · PC 잇기는 사람의 승인 문을 지난다"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/{tail}") for method, tail in (
        ("GET", "threads/agents"), ("GET", "threads"), ("POST", "threads"), ("GET", "threads/{thread_id}"),
        ("POST", "threads/{thread_id}/messages"), ("POST", "threads/{thread_id}/archive"), ("POST", "threads/{thread_id}/stop"))),
                    "코딩 스레드(D761, `threads` 능력) - `thread_*` 도구가 그 연결의 열쇠 · OAuth 토큰으로 부르는 연결 범위 라우트다. 허락한 폴더의 스레드만 보며 새 스레드와 "
                    "남의 스레드에 보내는 첫 메시지는 비서가 제 대화에서 사람에게 먼저 묻는다(D763). 사람의 쪽은 Chat 탭이다"),
    **dict.fromkeys(tuple(RestRoute(method, "/api/connections/{conn_id}/managed-projects/{project_id}/todos") for method in ("GET", "POST")),
                    "개인 비서의 project_todos와 project_todo_add가 쓰는 연결 범위 라우트다(D895). 사람은 조직 보드에서 쓴다"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/managed-projects{tail}") for method, tail in (
        ("GET", ""), ("POST", ""), ("GET", "/{project_id}"), ("POST", "/{project_id}/reports"))),
                    "맡은 프로젝트(D813, `threads` 능력) - `project_manage` · `project_status` · `project_report` 가 그 연결의 열쇠 · OAuth 토큰으로 부르는 연결 범위 라우트다. 그 연결이 "
                    "쓸 수 있는 폴더의 프로젝트만 답하고, 처음 맡을 때는 비서가 제 대화에서 사람에게 묻는다. 사람의 쪽은 Workspace 의 방과 Inbox 다"),
    **dict.fromkeys(tuple(RestRoute(method, f"/api/connections/{{conn_id}}/engine/org/projects{tail}") for method, tail in (
        ("GET", ""), ("POST", ""), ("PATCH", "/{project_id}"), ("DELETE", "/{project_id}"),
        ("POST", "/{project_id}/restore"), ("GET", "/{project_id}/place"), ("PUT", "/{project_id}/threads/{thread_id}"))),
                    "조직의 아래 프로젝트(D898) - 엔진의 조직 도구(`nabla_org_projects` · `nabla_org_project_save` · `nabla_org_project_delete` · `nabla_org_project_move` · `nabla_org_project_start`)가 "
                    "채팅 엔진의 연결 열쇠와 조직 대화로만 부른다. 비서의 MCP 나 CLI 로는 부를 수 없다."),
}

#: 남은 동등 부채의 예산(래칫, D587) - `planned_*` 참조의 수와 `cli_reason` 을 쓴 줄의 수. 넘으면 새 기능이 짝 없이 들어온 것이고, 적어지면(누가 짝을 채웠다)
#: 그 수로 낮춘다 - 시험이 두 쪽 모두 빨개진다. 늘려야 한다면 이 숫자를 올리는 것이 리뷰에 보인다.
PLANNED_BUDGET = 38
CLI_REASON_BUDGET = 15

#: 표 밖의 HOST 동작 동등 기록(D587) — 승인형 Skill+Eval 제안 경로와 결정론적 스킬 픽스처 평가 실행 경로의 REST · CLI · Del · 사람 전용 경계를 명시한다.
#: 일반 Chat MCP 의 단독 스킬 저장과 승인형 복합 제안은 별개다.
HOST_ACTION_PARITY_ROWS: tuple[ActionParityRow, ...] = (
    ActionParityRow(
        action_id="service_reports",
        action="관리자의 신고 검토와 사용 현황 읽기",
        ui="Admin",
        rest_routes=(RestRoute("GET", "/api/service/overview"), RestRoute("GET", "/api/service/people"),
                     RestRoute("GET", "/api/service/people/{person_id}"), RestRoute("GET", "/api/service/reports"),
                     RestRoute("GET", "/api/service/reports/{report_id}"), RestRoute("PATCH", "/api/service/reports/{report_id}")),
        cli_commands=(("report", "next"), ("report", "review"), ("report", "plan"), ("report", "fixed")),
        reason="릴레이가 관리자를 매번 확인한다. 사용 현황, 사람의 목록, 원문은 세션만 읽고 CLI 는 거른 신고만 다룬다. 관리자 PC 의 채팅 엔진은 `nabla_reports_list` · `nabla_report_read`(먼저 묻는 대화만) · `nabla_report_update` 를 연다(D897 · D904). 외부 MCP 에는 열지 않는다.",
    ),
    ActionParityRow(
        action_id="service_delete",
        action="관리자가 신고와 사용 현황 지우기",
        ui="Admin",
        rest_routes=(RestRoute("DELETE", "/api/service/people/{person_id}"),),
        human_only=True,
        reason="관리자 본인의 로컬 세션에서만 지운다(D897).",
    ),
    ActionParityRow(
        action_id="problem_reports",
        action="문제 신고 만들기와 읽기",
        ui="Settings › Privacy · Chat",
        rest_routes=(RestRoute("GET", "/api/share"), RestRoute("POST", "/api/share/reports"),
                     RestRoute("GET", "/api/share/reports"), RestRoute("GET", "/api/share/reports/{report_id}")),
        cli_commands=(("report", "list"), ("report", "show"), ("report", "new")),
        reason="이 PC 의 주인이 읽고 만든다. 엔진은 전용 연결의 두 길만 쓴다(D897).",
    ),
    ActionParityRow(
        action_id="problem_report_consent",
        action="문제 신고 설정 · 고치기 · 보내기 · 버리기 · 모두 지우기",
        ui="Settings › Privacy · Chat",
        rest_routes=(RestRoute("PUT", "/api/share"), RestRoute("DELETE", "/api/share"),
                     RestRoute("PATCH", "/api/share/reports/{report_id}"),
                     RestRoute("POST", "/api/share/reports/{report_id}/send"),
                     RestRoute("POST", "/api/share/reports/{report_id}/dismiss")),
        human_only=True,
        reason="신고를 내보내거나 없애는 결정은 이 PC 의 브라우저 세션만 한다. CLI 와 MCP 는 승인할 수 없다(D897).",
    ),
    ActionParityRow(
        action_id="other_computer_agent_hub",
        action="본인의 다른 컴퓨터에 등록된 에이전트와 팀 보기",
        ui="Agent Hub › Computer",
        rest_routes=(RestRoute("GET", "/api/agent-hub"), RestRoute("GET", "/api/agent-hub/agents/{agent_id}")),
        human_only=True,
        reason="본인의 브라우저 세션에서 원격 접속을 승인한 컴퓨터에만 묻는다(D883 · D888 · D923). 에이전트와 비서의 연결, MCP 와 CLI 에는 열지 않는다.",
    ),
    ActionParityRow(
        action_id="studio_skills", action="공유 스킬 조회와 편집", ui="Studio › Skills",
        rest_routes=(RestRoute("GET", "/api/studio/skills"), RestRoute("GET", "/api/studio/skills/{id}"),
                     RestRoute("POST", "/api/studio/skills"), RestRoute("PUT", "/api/studio/skills/{id}")),
        cli_commands=(("skills", "list"), ("skills", "get"), ("skills", "save")),
        reason="채팅 엔진의 nabla_skills_search · nabla_skills_read · nabla_skills_save 가 같은 원본을 쓴다. 외부 연결에는 쓰기를 열지 않는다.",
    ),
    ActionParityRow(
        action_id="studio_skills_manage", action="공유 스킬 게시 · 게시 취소 · 삭제", ui="Studio › Skills",
        rest_routes=(RestRoute("POST", "/api/studio/skills/{id}/publish"), RestRoute("POST", "/api/studio/skills/{id}/unpublish"),
                     RestRoute("DELETE", "/api/studio/skills/{id}")),
        human_only=True, reason="공개 범위 변경과 삭제는 호스트의 사람 확인 문을 지난다.",
    ),
    ActionParityRow(
        action_id="studio_tools", action="공유 도구 조회와 편집", ui="Studio › Tools · Providers › Local models › Make tool",
        rest_routes=(RestRoute("GET", "/api/studio/tools"), RestRoute("GET", "/api/studio/tools/{id}"),
                     RestRoute("POST", "/api/studio/tools"), RestRoute("PUT", "/api/studio/tools/{id}"),
                     RestRoute("POST", "/api/studio/tools/{id}/call"), RestRoute("POST", "/api/studio/tools/try")),
        cli_commands=(("tools", "list"), ("tools", "get"), ("tools", "save"), ("tools", "call"), ("tools", "try")),
        reason="채팅 엔진의 nabla_tools_search · nabla_tools_read · nabla_tools_save · nabla_tools_call 이 같은 원본을 쓴다. 외부 연결에는 쓰기를 열지 않는다. "
               "Decision 은 저장한 도구만 Chat 에서 부른다. 이 PC 의 브라우저에서만 정할 공통 하루 한도와 공급자, 유료 예시 실행을 보여 줄 Settings · Studio 화면과 생성 카드는 후속 PR 이 맡는다.",
    ),
    ActionParityRow(
        action_id="studio_tools_manage", action="공유 도구 게시 · 게시 취소 · 삭제", ui="Studio › Tools",
        rest_routes=(RestRoute("POST", "/api/studio/tools/{id}/publish"), RestRoute("POST", "/api/studio/tools/{id}/unpublish"),
                     RestRoute("DELETE", "/api/studio/tools/{id}")),
        human_only=True, reason="공개 범위 변경과 삭제는 호스트의 사람 확인 문을 지난다.",
    ),
    ActionParityRow(
        action_id="studio_equip", action="특화 에이전트에 도구 · MCP 서버 붙이기와 떼기", ui="Studio › Tools · MCP · Agent Hub 상세",
        rest_routes=(RestRoute("POST", "/api/studio/attachments"),),
        human_only=True,
        reason="무엇이 에이전트의 손에 들리는지는 사람이 정한다(D769) - 에이전트가 자기나 다른 에이전트의 도구를 넓히지 못한다. 채팅의 에이전트는 카드로 제안한다.",
    ),
    ActionParityRow(
        action_id="skill_proposal_propose",
        action="스킬+평가 묶음 제안 생성",
        ui="Studio › Skills · Del",
        rest_routes=(RestRoute("POST", "/api/skill-proposals"),),
        cli_commands=(("skills", "propose"),),
        reason="스킬과 평가를 묶은 제안은 Del 전용 플랫폼 도구(`propose_skill_with_evals`)와 REST/CLI 로만 올린다.",
    ),
    ActionParityRow(
        action_id="skill_proposal_read",
        action="스킬+평가 제안 목록 · 상세",
        ui="Studio › Skills",
        rest_routes=(
            RestRoute("GET", "/api/skill-proposals"),
            RestRoute("GET", "/api/skill-proposals/{proposal_id}"),
        ),
        cli_commands=(("skills", "proposals"),),
        reason="일반 Chat MCP 에서는 승인 대기 제안을 읽을 수 없다.",
    ),
    ActionParityRow(
        action_id="skill_proposal_decide",
        action="스킬+평가 제안 승인 · 거절",
        ui="Studio › Skills",
        rest_routes=(
            RestRoute("POST", "/api/skill-proposals/{proposal_id}/approve"),
            RestRoute("POST", "/api/skill-proposals/{proposal_id}/reject"),
        ),
        human_only=True,
        reason="스킬+평가 정본 등록 승인 · 거절은 로컬 주인의 브라우저 세션 사람 승인 전용이며 CLI · MCP 에 승인 도구를 두지 않는다.",
    ),
    ActionParityRow(
        action_id="skill_eval_run",
        action="스킬 결정론적 픽스처 평가 실행",
        ui="Studio › Skills",
        rest_routes=(RestRoute("POST", "/api/skills/{name}/eval-runs"),),
        cli_commands=(("skills", "eval-run"),),
        reason="로컬 주인 HOST 전용 결정론적 픽스처 평가 실행 · 아티팩트 기록 표면이다. 일반 Chat MCP 에 평가 실행 도구는 없다.",
    ),
    ActionParityRow(
        action_id="hermes_personal_connect",
        action="Hermes 개인 에이전트 연결 · 해제 · 상태 조회",
        ui="Agent Hub › Providers › Hermes · Personal Agents › Hermes",
        rest_routes=(
            RestRoute("GET", "/api/hermes/connect/status"),
            RestRoute("POST", "/api/hermes/connect"),
            RestRoute("POST", "/api/hermes/disconnect"),
        ),
        human_only=True,
        reason="이 PC 의 Hermes 설정을 Nabla 에 연결 · 해제하고 개인 에이전트 능력을 여는 일은 브라우저 세션의 PC 주인만 정한다.",
    ),
    ActionParityRow(
        action_id="studio_harness_builders",
        action="Studio 다중 하네스 에이전트 조회 · 생성 · 수정 · 삭제",
        ui="Studio › Agents",
        rest_routes=(
            RestRoute("GET", "/api/registry/studio-harnesses/catalog"),
            RestRoute("POST", "/api/registry/studio-harnesses"),
            RestRoute("GET", "/api/registry/studio-harnesses/{agent_id}"),
            RestRoute("DELETE", "/api/registry/studio-harnesses/{agent_id}"),
        ),
        human_only=True,
        reason="로컬 CLI 하네스 프로필 · 설정 파일 생성과 Nabla 로스터 자동 등록은 Studio 에서 PC 주인의 명시 승인으로만 수행한다.",
    ),
    ActionParityRow(
        action_id="skill_eval_runs_read",
        action="스킬 평가 실행 이력 · 상세 조회",
        ui="Studio › Skills",
        rest_routes=(
            RestRoute("GET", "/api/skills/{name}/eval-runs"),
            RestRoute("GET", "/api/skills/{name}/eval-runs/{run_id}"),
        ),
        cli_commands=(("skills", "eval-runs"),),
        reason="로컬 주인 HOST 전용 평가 실행 이력 · 상세 조회 표면이며, 일반 Chat MCP 는 등록된 스킬 · 평가 정의 읽기만 노출한다.",
    ),
    ActionParityRow(
        action_id="agent_memory_manage",
        action="에이전트 개별 기억 조회 · 검색 · 생성 · 수정 · 삭제",
        ui="Agent Hub › Memory",
        rest_routes=(
            RestRoute("GET", "/api/memory/agents/{agent_ref}"),
            RestRoute("POST", "/api/memory/agents/{agent_ref}"),
            RestRoute("GET", "/api/memory/agents/{agent_ref}/{memory_id}"),
            RestRoute("PATCH", "/api/memory/agents/{agent_ref}/{memory_id}"),
            RestRoute("DELETE", "/api/memory/agents/{agent_ref}/{memory_id}"),
        ),
        mcp_tools=("memory_search", "memory_read", "memory_write", "memory_forget"),
        cli_commands=(
            ("memory", "agent", "search"),
            ("memory", "agent", "add"),
            ("memory", "agent", "edit"),
            ("memory", "agent", "delete"),
        ),
        reason="Agent Hub 의 `agent` 범위 개별 기억 CRUD 는 REST · CLI(`nabla memory agent *`) · 기존 기억 MCP 도구(`scope='agent'`)로 동등 제공하며 에이전트 간 격리를 유지한다.",
    ),
    ActionParityRow(
        action_id="agent_memory_share",
        action="에이전트 개별 기억을 Task 공유 컨텍스트로 명시적 공유",
        ui="Agent Hub › Memory",
        rest_routes=(
            RestRoute("POST", "/api/memory/{memory_id}/share"),
            RestRoute("POST", "/api/memory/agents/{agent_ref}/{memory_id}/share"),
        ),
        mcp_tools=("memory_write",),
        cli_commands=(("memory", "share"),),
        reason="선택한 `agent` 기억만 root Task 의 `task` 범위로 복사하고 `derived_from` 링크를 남기는 명시적 공유 동작으로 REST · CLI · MCP(`memory_write` `operation='share'`)가 동등하다.",
    ),
    ActionParityRow(
        action_id="team_memory_lock",
        action="조직 · Workspace 기억 잠그기 · 풀기(D785)",
        ui="Workspace › Team memory",
        rest_routes=(RestRoute("PUT", "/api/team-memory/{memory_id}/lock"),),
        human_only=True,
        reason="잠금은 에이전트를 막는 문이라 앱에 로그인한 사람(브라우저 세션 · 계정 세션)만 걸고 푼다. 토큰을 쥔 프로그램과 MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="team_memory_ask",
        action="잠근 기억을 읽게 해 달라고 청하기(D785)",
        ui="Inbox › Needs you › locked memory",
        rest_routes=(RestRoute("POST", "/api/memory/{memory_id}/ask"),),
        mcp_tools=("memory_read",),
        cli_reason="청하는 것은 에이전트다 — `memory_read` 에 `reason` 을 적는다. 사람은 앱에서 그대로 읽는다.",
        reason="에이전트의 세션 하나가 이유를 적어 묻는다. 답은 `team_memory_access` 의 사람이 한다.",
    ),
    ActionParityRow(
        action_id="team_memory_access",
        action="잠근 기억의 읽기 요청에 답하기 · 준 허락 거두기(D785)",
        ui="Inbox › Needs you › locked memory · Workspace › Team memory",
        rest_routes=(
            RestRoute("GET", "/api/team-memory/access/requests"),
            RestRoute("POST", "/api/team-memory/access/requests/{access_id}"),
        ),
        human_only=True,
        reason="에이전트가 자기 요청을 스스로 허락하지 못하게, 그 자리를 고칠 수 있는 사람(주인 · Editor)이 앱에서만 답한다. MCP · CLI 에는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="task_shared_context",
        action="Task 공유 컨텍스트(root Task) 조회 · 검색",
        ui="Tasks · Agent Hub",
        rest_routes=(RestRoute("GET", "/api/memory/tasks/{task_id}/context"),),
        mcp_tools=("memory_read", "memory_search"),
        cli_commands=(("memory", "task-context"),),
        reason="서버 확인 참여자(관리자 · 활성 실행자 · 명시적 참여자)만 root Task 의 공유 컨텍스트를 읽도록 검증하며 REST · CLI · MCP(`memory_read` `task_context`)가 동등하다.",
    ),
    ActionParityRow(
        action_id="task_manager_assign",
        action="Task 관리 책임자 지정 · 변경 · 해제",
        ui="Tasks › task detail",
        rest_routes=(RestRoute("POST", "/api/task-board/{ref}/manager"),),
        cli_commands=(("tasks", "manager"),),
        human_only=True,
        reason="Task 관리 책임자 지정 · 변경 · 해제는 PC 주인의 결정(`HOST` 전용 + `require_human` + 관리 책임 전용 CAS)이다. 연결은 자기가 맡긴 Task 의 열람자이며 MCP 에는 관리자 변경 도구를 두지 않는다.",
    ),
    ActionParityRow(
        action_id="account_dependencies_inspect",
        action="계정 의존성 · 고아 항목 조회",
        ui="Agent Hub · Providers · Routines",
        rest_routes=(
            RestRoute("GET", "/api/account-dependencies/orphans"),
            RestRoute("GET", "/api/account-dependencies/{account_id}"),
        ),
        human_only=True,
        reason="로컬 PC 의 계정 삭제 · 교체 전 의존성 확인과 고아 복구는 주인 화면의 명시적 선택 전용이며, 에이전트 MCP 에는 계정 전환 표면을 두지 않는다.",
    ),
    ActionParityRow(
        action_id="account_dependencies_rebind",
        action="계정 의존성 명시적 재바인딩",
        ui="Agent Hub · Providers · Routines",
        rest_routes=(RestRoute("POST", "/api/account-dependencies/rebind"),),
        human_only=True,
        reason="계정은 과금 · 권한이 다르므로 에이전트 · MCP 가 스스로 계정을 전환하지 못하게 사람 확인 문(`require_human`)과 HOST 주인 화면에서만 수행한다.",
    ),
    ActionParityRow(
        action_id="structured_handoff_pack_read",
        action="원클릭 인수인계 재개 패키지 조회",
        ui="Inbox › Needs you › handoff",
        rest_routes=(RestRoute("GET", "/api/handoffs/pack"), RestRoute("GET", "/api/handoffs")),
        mcp_tools=("get_handoff_pack",),
        cli_commands=(("handoffs", "pack"), ("handoffs", "list")),
        reason="Task 목표·상태, 현재 관리자/실행자, 단계별 체크포인트, 권한 검증된 공유 컨텍스트, 미해결 질문·블로커, 즉시 재개 요약을 REST · MCP(`get_handoff_pack`) · CLI(`nabla handoffs pack`)로 동등 제공한다.",
    ),
    ActionParityRow(
        action_id="structured_handoff_submit",
        action="구조화 인수인계 제안(share_context · transfer_manager · hand_off_execution)",
        ui="Inbox › Needs you › handoff",
        rest_routes=(RestRoute("POST", "/api/handoffs"),),
        mcp_tools=("submit_handoff",),
        cli_commands=(("handoffs", "submit"),),
        reason="모든 인수인계는 승인 전까지 proposed 상태로 생성되며 멱등성(request_id) · 활성 중복 방지를 지키며 REST · MCP(`submit_handoff`) · CLI(`nabla handoffs submit`)가 동등하다.",
    ),
    ActionParityRow(
        action_id="structured_handoff_decide",
        action="구조화 인수인계 명시적 승인 · 거절 · 취소",
        ui="Inbox › Needs you › handoff",
        rest_routes=(RestRoute("POST", "/api/handoffs/{handoff_id}/decide"),),
        cli_commands=(("handoffs", "decide"),),
        human_only=True,
        reason="구조화 인수인계의 accepted · declined · cancelled 상태 전이는 관리자 이전 · 실행 인계 권한 변경을 수반하므로 PC 주인 확인 문(`require_human`)과 HOST 전용으로 제한한다.",
    ),
    ActionParityRow(
        action_id="task_step_checkpoints",
        action="단계별 상시 체크포인트 기록 · 조회",
        ui="Inbox › Needs you › handoff",
        rest_routes=(
            RestRoute("GET", "/api/handoffs/checkpoints/{ref}"),
            RestRoute("POST", "/api/handoffs/checkpoints/{ref}"),
        ),
        mcp_tools=("get_handoff_pack", "submit_handoff"),
        cli_commands=(("handoffs", "checkpoint", "list"), ("handoffs", "checkpoint", "add")),
        reason="단계별 체크포인트는 REST · CLI(`nabla handoffs checkpoint`)로 직접 기록·조회하며 MCP 는 `submit_handoff(checkpoint=...)` · `get_handoff_pack` 으로 동등 접근한다.",
    ),
    ActionParityRow(
        action_id="handoff_silence_takeover",
        action="어시스턴트 침묵 감지 · 임계값 설정 · 이어받기 카드 숨김",
        ui="Inbox › Needs you › handoff",
        rest_routes=(
            RestRoute("GET", "/api/handoffs/silence"),
            RestRoute("PUT", "/api/handoffs/silence/config"),
            RestRoute("POST", "/api/handoffs/silence/{ref}/dismiss"),
        ),
        cli_commands=(("handoffs", "silence"),),
        human_only=True,
        reason="침묵 감지 임계값 설정과 Inbox 이어받기 카드 확인 · 해제는 PC 주인 전용(`HOST` + `require_human`)이며 외부 push 나 자동 실행 없이 Inbox pull 경보만 띄운다.",
    ),
    ActionParityRow(
        action_id="structured_handoff_respond",
        action="신뢰한 같은 주인 연결의 인계 받아들이기 · 거절 · 거두기",
        ui="Inbox › Needs you › handoff",
        rest_routes=(RestRoute("POST", "/api/connections/{conn_id}/handoffs/{handoff_id}/respond"),),
        mcp_tools=("respond_handoff",),
        cli_commands=(("handoffs", "respond"),),
        reason="같은 주인의 신뢰 정책(D741)이 켜져 있고 받는 쪽이 신뢰한 같은 구역의 연결일 때만 받는 쪽이 받아들이거나 거절하고, 보낸 쪽은 언제든 거둔다. "
               "사람의 결정 문(`structured_handoff_decide`)과 같은 결정 경로를 지나므로 실행 중 409 · 관리자 리비전 CAS · 감사가 그대로다. "
               "REST · MCP(`respond_handoff`) · CLI(`nabla handoffs respond --connection`)가 동등하다.",
    ),
    ActionParityRow(
        action_id="assistant_work",
        action="비서에게 맡긴 일 보기 · 전달 표시 · 거두기 · 잘하는 일 고치기",
        ui="Chat · Inbox · Organization",
        rest_routes=(RestRoute("GET", "/api/assistant-work"), RestRoute("POST", "/api/assistant-work/{work_id}/forwarded"),
                     RestRoute("POST", "/api/assistant-work/{work_id}/withdraw"), RestRoute("PUT", "/api/assistant-work/assistants/{address}")),
        human_only=True,
        reason="주인의 브라우저 세션만 본다. 다른 앱에 전달한 일과 맡긴 일을 거두는 결정은 사람이 하므로 CLI 와 MCP 에 열지 않는다(D925).",
    ),
    ActionParityRow(
        action_id="agent_trust_policy",
        action="같은 주인 에이전트 신뢰 정책(서로 메시지 · 늘 켜진 자동 인계의 상태) 보기 · 바꾸기",
        ui="Settings › Agent access",
        rest_routes=(RestRoute("GET", "/api/agent-trust"), RestRoute("PUT", "/api/agent-trust")),
        cli_commands=(("trust", "show"), ("trust", "set")),
        human_only=True,
        reason="신뢰를 넓히는 일(짝 없이 서로 메시지 켜기)은 이 PC 의 브라우저 세션만 하고, 좁히는 일은 사람 확인 문(`require_human`)을 지난 어느 증명이든 한다(D741). "
               "자동 인계는 D750 로 늘 켜짐이라 고치는 길이 없다(정책 파일을 못 읽을 때만 꺼진다). "
               "프롬프트 주입을 받은 에이전트가 자기 신뢰를 넓히지 못하게 MCP 도구가 없다 - 연결은 정책의 결과(`auto_apply` · 메시지 수락)만 본다.",
    ),
    ActionParityRow(
        action_id="verification_baseline_approvals",
        action="보호 검증 기준선 변경 승인 요청 목록 · 상세 조회 · 승인 · 거절",
        ui="Inbox › Verification baseline",
        rest_routes=(
            RestRoute("GET", "/api/verification-baseline-approvals"),
            RestRoute("GET", "/api/verification-baseline-approvals/{approval_id}"),
            RestRoute("POST", "/api/verification-baseline-approvals/{approval_id}/approve"),
            RestRoute("POST", "/api/verification-baseline-approvals/{approval_id}/reject"),
        ),
        human_only=True,
        reason="보호 검증 기준선 변경의 승인 · 거절은 작업 에이전트가 스스로 통과 기준을 바꾸지 못하도록 브라우저 세션(`require_session`)과 PC 주인 확인 전용으로 제한하며 MCP · CLI 에 노출하지 않는다.",
    ),
    ActionParityRow(
        action_id="connection_pa_mode",
        action="개인 비서(PA) 권한 단계 · 신원 · 실행 기록 설정",
        ui="Settings › Agent access · Agent Hub › Personal agents",
        rest_routes=(
            RestRoute("PUT", "/api/connections/{conn_id}/pa-mode"),
            RestRoute("PUT", "/api/connections/{conn_id}/permission-tier"),
            RestRoute("PUT", "/api/connections/{conn_id}/identity"),
            RestRoute("GET", "/api/connections/{conn_id}/activity"),
        ),
        cli_commands=(("connections", "set"),),
        human_only=True,
        reason="개인 비서 분류(`personal_assistant`) · 권한 단계(`permission_tier`) · 신원 · 실행 기록은 이 PC 의 브라우저 세션(`require_session`, `HOST` 전용)과 로컬 CLI(`nabla connections set`)에서만 바꾸며, "
               "연결된 비서가 스스로 권한 단계를 올리지 못하게 MCP 도구는 두지 않는다(D755).",
    ),
    ActionParityRow(
        action_id="chat_settle",
        action="Chat 대화 정리(Settle) · 다시 열기",
        ui="Chat › Personal agents › bot chat › Settle · Reopen",
        rest_routes=(
            RestRoute("POST", "/api/chat/sessions/{sid}/settle"),
            RestRoute("POST", "/api/connections/{conn_id}/chat/sessions/{sid}/settle"),
        ),
        mcp_tools=("chat_settle",),
        cli_commands=(("chat", "settle"),),
        reason="끝난 봇 대화를 비파괴적으로 정리(Settle)하거나 다시 여는 동작으로, 원격 MCP(`chat_settle`) · REST · CLI(`nabla chat settle`)와 앱 사이드바 스레드 정리가 같은 상태를 공유한다.",
    ),
    ActionParityRow(
        action_id="pc_home_callers_workspaces",
        action="PC Home 원격 봇 신원 · 권한 단계 · 워크스페이스 설정",
        ui="Agent Hub › Personal agents (PC Home)",
        rest_routes=(
            RestRoute("GET", "/api/connect/assistant-access"),
            RestRoute("PUT", "/api/connect/assistant-access"),
            RestRoute("GET", "/api/connect/pc-home/callers"),
            RestRoute("PUT", "/api/connect/pc-home/callers/{caller_id}"),
            RestRoute("GET", "/api/connect/pc-home/callers/{caller_id}/activity"),
            RestRoute("PUT", "/api/connect/pc-home/workspaces"),
        ),
        human_only=True,
        reason="개인 비서의 Access(D929)와 이 PC 의 PC Home 으로 연결된 원격 봇의 권한 단계 · 신원 · 허용 워크스페이스는 PC 주인의 브라우저 세션(`require_session`, `HOST` 전용)에서만 바꿀 수 있으며, 원격 봇 스스로 권한을 넓히지 못하게 MCP 도구는 두지 않는다.",
    ),
    ActionParityRow(
        action_id="swarm_start",
        action="스웜 시작(저장한 스웜 팀 · 즉석 스웜)",
        ui="Chat › /swarm · Runs › New swarm · Agent Teams › Run",
        rest_routes=(RestRoute("POST", "/api/runs"), RestRoute("POST", "/api/engine/swarms")),
        mcp_tools=("delegate_task", "request_team_run"),
        cli_commands=(("swarm", "run"), ("run",)),
        reason="스웜도 run 하나다 - 저장한 팀이면 `structure_id`, 즉석이면 본문의 `swarm` 이고 준비 · 검증 · 비용 문 · 작업 공간 예약이 같다(D765). 에이전트는 도는 방식이 스웜인 팀을 "
               "맡기거나 청하고(`team_drafts` 로 짓는다), 사람의 승인 뒤에만 시작한다. 대화에서는 에이전트가 목표와 전문가를 적은 카드를 내고 사람이 Start 를 눌러야 시작한다(D808).",
    ),
    ActionParityRow(
        action_id="swarm_workers",
        action="즉석 스웜에 넣을 에이전트와 계정의 여유, 이 일에 맞는 모델 · 강도 보기",
        ui="Runs › New swarm",
        rest_routes=(RestRoute("GET", "/api/swarm/workers"), RestRoute("POST", "/api/swarm/suggest")),
        mcp_tools=("list_agents",),
        cli_commands=(("swarm", "workers"),),
        reason="계정마다의 남은 사용량과 이름표는 이 PC 주인의 것이라 연결에는 허락한 에이전트의 상태 낱말(`list_agents` 의 `capacity`)만 간다.",
    ),
    ActionParityRow(
        action_id="swarm_watch",
        action="스웜의 지도 · 조각의 전문 · 에이전트 카드 보기",
        ui="Runs › run › Swarm map · Chat › swarm card",
        rest_routes=(
            RestRoute("GET", "/api/engine/swarms"),
            RestRoute("GET", "/api/runs/{run_id}/swarm"),
            RestRoute("GET", "/api/runs/{run_id}/swarm/piece"),
            RestRoute("GET", "/api/runs/{run_id}/nodes/{node}/card"),
        ),
        mcp_tools=("get_task",),
        cli_commands=(("swarm", "status"), ("swarm", "show")),
        reason="맡긴 에이전트는 `get_task` 의 `swarms` 로 단계 · 셈 · 조각마다의 상태를 읽는다. 조각의 전문과 세션 · 스킬 · 하위 에이전트는 이 PC 주인의 화면과 CLI 에만 있다.",
    ),
    ActionParityRow(
        action_id="swarm_control",
        action="도는 스웜 조작(조각 더하기 · 일꾼 수 · 거두기 · 다시 시키기 · 계정 하나 빼기와 다시 쓰기 · 잠시 멈춤 · 여기까지로 합치기)",
        ui="Runs › run › Swarm map",
        rest_routes=(RestRoute("POST", "/api/runs/{run_id}/swarm"),),
        cli_commands=(("swarm", "add"), ("swarm", "scale"), ("swarm", "cancel"), ("swarm", "retry"), ("swarm", "leave-out"), ("swarm", "use"), ("swarm", "pause"),
                      ("swarm", "resume"), ("swarm", "finish")),
        human_only=True,
        reason="조각을 더하는 것은 승인받은 일에 새 일을 얹는 것이라 사람만 한다. 맡긴 에이전트는 `cancel_task` 로 Task 를 통째로 멈추거나 새 Task 를 청한다.",
    ),
    ActionParityRow(
        action_id="swarm_account_limit",
        action="계정 하나가 한꺼번에 돌리는 에이전트의 천장 바꾸기(모든 스웜)",
        ui="Runs › run › Swarm map › agent › account",
        rest_routes=(RestRoute("PUT", "/api/swarm/accounts/{account_id}"),),
        cli_commands=(("swarm", "account"),),
        human_only=True,
        reason="천장을 올리면 구독의 한도에 더 빨리 닿고 벤더가 보는 동시 사용이 늘어난다. 넓히는 일은 사람이 누른다(D163). 에이전트는 붙잡힌 까닭을 `get_task` 의 `now` 로 읽을 뿐이다.",
    ),
    ActionParityRow(
        action_id="eval_test",
        action="에이전트 시험(문제에 답하게 하고 채점해 다른 모델 · 하네스와 견주기)",
        ui="Chat › /eval · Studio › Skills › Evals › eval › Test in Chat",
        rest_routes=(RestRoute("POST", "/api/evals/plan"), RestRoute("POST", "/api/evals/runs"), RestRoute("POST", "/api/engine/tests")),
        cli_commands=(("evals", "run"),),
        human_only=True,
        reason="모델을 여러 번 부르는 일이라 사람이 무엇과 무엇을 견줄지 보고 시작한다(D806). 대화의 에이전트는 문제를 적은 카드를 낼 뿐이고(엔진 자기 도구 `nabla_build_test`), Start 는 사람이 누른다.",
    ),
    ActionParityRow(
        action_id="eval_test_read",
        action="치른 시험의 결과 보기",
        ui="Chat › test card · Studio › Skills › Evals › eval › Results",
        rest_routes=(RestRoute("GET", "/api/evals/{eid}/runs"), RestRoute("GET", "/api/eval-runs/{rid}")),
        cli_commands=(("evals", "results"), ("evals", "show")),
        human_only=True,
        reason="답의 전문과 계정마다의 하네스 · 모델이 실려 이 PC 주인이 읽는다. 대화의 에이전트는 평가를 읽을 때(`nabla_evals_read`) 지난 시험마다 몇이나 맞혔는지를 함께 받는다.",
    ),
    ActionParityRow(
        action_id="eval_test_use",
        action="시험에서 나은 설정을 그 에이전트에 옮기기(모델 · 강도 바꾸기, 다른 하네스면 같은 지시로 새로 만들기)",
        ui="Chat › test card · Studio › Skills › Evals › eval › Results › Use this setup / New agent on …",
        rest_routes=(RestRoute("POST", "/api/eval-runs/{rid}/use"),),
        cli_commands=(("evals", "use"),),
        human_only=True,
        reason="에이전트의 모델과 강도를 정하고 새 에이전트를 만드는 일이라 사람이 누른다(D806, `engine_agent_create` 와 같다). 대화의 에이전트는 결과를 전하고 카드의 단추를 가리킬 뿐이다.",
    ),
    ActionParityRow(
        action_id="labs",
        action="자기 모델을 받고 · 가르치고 · 켜고 · 다른 컴퓨터를 붙이기",
        ui="Agent Hub › Labs",
        rest_routes=tuple(RestRoute(method, "/api/labs/{path:path}") for method in ("GET", "POST", "PATCH", "DELETE")),
        human_only=True,
        reason="이 PC 의 메모리와 디스크를 몇 GB 씩 쓰고, 사용자의 파일로 학습하고, 다른 컴퓨터에 SSH 로 붙는 일이라 브라우저 세션만 연다. 켜 둔 모델을 에이전트 · 도구로 "
               "쓰는 길은 다른 모델과 같다(에이전트 등록 · Studio 도구 · 팀) - 그쪽에 이미 MCP · CLI 짝이 있다.",
    ),
    ActionParityRow(
        action_id="spend_bound_save",
        action="잰 출력 상한 저장하기",
        ui="Settings › Spend › Measure cap › Save · Studio › Create agent › API model › Test › Save",
        rest_routes=(RestRoute("POST", "/api/spend/bounds"),),
        human_only=True,
        reason="종량 모델의 시작을 여는 조건 하나를 더하는 일이라 브라우저 세션만 누른다(D835). 에이전트가 제 비용의 증거를 스스로 넣지 못하게 MCP · CLI 짝이 없다.",
    ),
)
