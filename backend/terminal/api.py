"""터미널 세션 라우트(D107)와 주기 회수 — 일하는 중이거나 누가 보는 세션을 시간으로 닫지 않는다(D559). 회수는 끝난 세션 · 주인을 잃은 세션 ·
보는 사람 없이 일이 끝난 에이전트 터미널(D568)만 거둔다.

`backend/main.py` 에서 갈라져 나왔다(감사 리팩터링 1). 세션 본체는 `session.py`(스폰·버퍼·구독)와 그 `registry` 다.
"""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import anyio
from fastapi import APIRouter, HTTPException, Request, WebSocket

from backend import api_errors, safepath
from backend.http_guard import ALLOWED_ORIGINS
from backend.terminal.session import is_login


_log = logging.getLogger("nabla.terminal")


TERMINAL_REAP_INTERVAL = 60.0


def hook_base() -> Optional[str]:
    """턴 훅이 부를 서버 주소 — 러너의 PTY 와 같은 값(`local_exec_host`)이다. 훅 스크립트는 리터럴 루프백만 부른다. 자기 주소를 모르면
    None 이라 훅을 심지 않는다(`hooks.turn_args` 가 빈 목록 — 유휴 감지로 간다). 다른 서버로 짐작하지 않는다(`self_address`)."""
    from backend import self_address

    return self_address.own_base()


def agent_argv(doc: dict[str, Any], row: dict[str, Any], prompt: Optional[str], *, yolo: bool, sid: str, handoff: bool = False) -> list[str]:
    """에이전트 터미널을 띄우는 인자. 띄우는 문(`launch_terminal`)과 그 길이를 미리 재는 handoff(`agent_handoffs.prompt_problem`)가 함께 쓴다 - 따로 만들면
    한쪽에만 더한 인자만큼 판정이 어긋난다(#386). 띄울 수 없으면 `ValueError` 다. 프로그램을 부를 수 있어(WSL 의 경로, OpenCode 의 판) 이벤트 루프 밖에서 부른다.

    턴 훅(D568)은 러너의 PTY 처럼 **띄우기 전에** 정한 id(`sid`)로 심는다(claude 의 Stop · codex 의 notify, `hooks.turn_args`). 에이전트의 턴이 끝났다는 신호가
    와야 보는 사람 없는 터미널을 일이 끝난 뒤에 닫는다(`close_if_finished`, 감사 S-13). WSL 의 CLI 에는 Windows 훅 경로를 넘기지 않는다."""
    from backend import opencode_cli
    from backend.agent_catalog import wsl_argv
    from backend.terminal import hooks, inject

    wsl = bool((doc.get("engine") or {}).get("wsl_distro"))
    turn = [] if wsl else hooks.turn_args(row, sid, api_base=hook_base())
    argv = wsl_argv(doc, inject.launch_argv(row, prompt, yolo=yolo, extra=turn))
    # 부탁받은 창은 팀처럼 폴더의 답을 적용한 뒤에 인자와 환경을 함께 옮긴다.
    return argv if wsl or handoff else opencode_cli.launch(argv)[0]


def agent_env(row: dict[str, Any], base_doc: Optional[dict[str, Any]]) -> Optional[dict[str, str]]:
    """에이전트 터미널의 환경. 카탈로그 행으로만 열고 그 행이 더하는 것도 없으면 None(그 터미널의 기본)이다."""
    from backend.accounts import store as accounts
    from backend.executor.adapters.cli_common import clean_env

    added = {str(k): str(v) for k, v in (row.get("env") or {}).items()}
    if base_doc is None:
        return {**clean_env(), **added} if added else None
    return {**clean_env(), **added, **accounts.launch_env(base_doc)}


def asked_by_agent(doc: dict[str, Any], row: dict[str, Any], argv: list[str], env: dict[str, str], folder: Optional[Path]) -> tuple[list[str], dict[str, str]]:
    """에이전트가 청해 여는 창(handoff)의 (명령, 환경). 사람은 그 카드에서 일만 보았고 OpenCode 는 제 창에서 묻지도 않으므로, 프로젝트가 스스로 시작하는 것은 그 프로젝트에
    대한 사람의 답을 따른다(D890). 믿는다고 답하지 않았고 뺄 길도 없으면 `FolderTrustError` 다. 사람이 스스로 여는 창은 그 프로그램이 묻는 대로다. 블로킹이다."""
    from backend import folder_trust, opencode_cli
    from backend.executor.adapters import external_cli

    wsl = bool((doc.get("engine") or {}).get("wsl_distro"))
    if folder is not None:
        agent = "other" if wsl else external_cli.project_agent(row["launch"][0])
        state = folder_trust.state(folder, agent)
        argv, env = external_cli.in_project(state, agent, argv, env, folder, screen=True)
    return (argv, env) if wsl else opencode_cli.launch(argv, env)


def finished_grace() -> float:
    """끝난 세션의 유예(`session_cleanup.finished_grace_s`) — 끝난 노드의 터미널 · 주인 잃은 run 의 터미널 · 보는 사람 없이 끝난 사람의 터미널이 같은 값을 쓴다."""
    from backend import storage

    return storage.app_settings()["session_cleanup"]["finished_grace_s"]


async def _terminal_reaper(manager: Any = None) -> None:
    """끝난 세션 · 주인을 잃은 run 의 세션 · 보는 사람 없이 일이 끝난 에이전트 터미널을 거둔다. 일하는 중이거나 누가 보는 세션은 얼마나 오래돼도 닫지 않는다(D559) —
    러너는 노드가 끝나면(`_schedule_finished_session`) · run 이 끝나면, 오케스트레이터는 `release` 로, 연결은 `terminal_close` 로, 사람은 화면에서 닫고, 사람 · handoff 의
    에이전트 터미널은 그 에이전트의 일이 끝났고 보는 사람이 없을 때 여기서 닫힌다(`reap_unwatched`, D568)."""
    from backend.terminal import registry as term_registry

    while True:
        await asyncio.sleep(TERMINAL_REAP_INTERVAL)
        try:
            term_registry.reap_dead()
            # 로그인 세션(D474) — 끝난 것의 화면 조각과 뷰어 없는 로그인 프로세스를 거둔다.
            if term_registry.reap_login():
                _log.info("closed sign-in terminal(s) that ended or lost their viewer")
            active = {rid for rid, handle in list(getattr(manager, "handles", {}).items()) if not handle.done.is_set()}
            grace = await asyncio.to_thread(finished_grace)
            if term_registry.reap_orphans(active, grace):
                _log.info("closed orphan terminal(s)")
            if term_registry.reap_unwatched(grace):
                _log.info("closed finished agent terminal(s) with no viewer")
        except Exception as exc:  # noqa: BLE001 — 회수 루프는 죽지 않는다
            _log.warning("terminal reaper failed: %s", exc)


router = APIRouter()


def login_denied(scope: dict, headers) -> str | None:
    """로그인 세션(D474)을 볼 수 없는 까닭 — None 이면 통과(직접 연결한 로컬 UI 의 브라우저 세션 또는 루프백의 기계 토큰).

    `local_ui_verdict` 가 비루프백 상대 · 프록시/터널 흔적(`X-Forwarded-*` · `Tailscale-*`) · 서버 포트와 다른 Host · 허용 밖 Origin
    (WS 는 Origin 이 필수) · 다른 출처의 Fetch Metadata 를 거른다. 인증 종류는 따로 본다 — 그 판정이 느슨해져도 tailnet 신원이나
    연결/승인/기억 열쇠가 이 문을 열지 못하게. 로그인을 **여는** 라우트(`roster_api.roster_agent_login`)도 같은 문이다.

    LAN 으로 분류되는 요청(`ingress.is_lan` - 표식 머리 또는 리스너의 출발 주소, D473)은 자격이 무엇이든 여기서 거절한다 - 다른 기기의 공유 주소에서 Google 로 들어온 owner 의 세션(D510 - `api_auth.remote_owner_session`) 하나만 이 PC 의 owner 와 같게 지난다. 지금은 이 줄이 없어도 닫혀 있다 - LAN 요청은 `ApiAuth` 가 자격을 하나도 주지 않아 이 문에
    닿지 못하고, 설령 자격이 있어도 `ingress.refusal` 이 LAN 요청에 XFF 하나를 요구하며 `local_ui_verdict` 가 그 머리를 전달 흔적으로 거절한다. 그래도 이 문이 LAN 을 알아보는 일을 그 두 겹(리스너가 덧대는 XFF · LAN Origin)에만
    맡기면 안 된다 - 하나가 바뀌면(예: LP2 가 LAN 에 계정 세션을 주며 거절 순서를 손볼 때) Origin 없는 GET 은 루프백 Host 와 루프백 출발 주소만으로 로컬 UI 처럼 보인다. 방어 심화다."""
    from backend import api_auth, http_guard, ingress

    auth = (scope.get("state") or {}).get("nabla_auth") or {}
    if ingress.is_lan(scope):
        # 하나의 예외 - 다른 기기의 공유 주소에서 Google 로 들어온 owner 의 세션(D510)은 이 PC 의 owner 와 같은 앱이라 PC 로그인 터미널도 연다. 루프백 판정은 원격 요청에 뜻이 없다.
        return None if api_auth.remote_owner_session(auth) else "Local browser required"
    if auth.get("kind") not in {"session", "token"}:
        return "Local browser required"
    return http_guard.local_ui_verdict(scope, headers)


# ── 연결(열쇠 · MCP)이 터미널을 만지는 길 (D491) ────────────────────────────────────
# `terminal` 능력이 켜진 local 연결은 이 PC 에 셸을 열고 키를 치고 화면을 읽고 닫을 수 있다. 문 자체는 `connection_keys.ROUTES` 의 터미널 행이 열고(열쇠일 때), 여기서는 **어느
# 터미널에 닿는가** 를 잰다: 연결은 **자기가 연 터미널만** 본다(`TerminalSession.opened_by`). 사람이 연 터미널 · 러너의 PTY · 다른 연결의 터미널 · 로그인 세션은 없는 세션과
# 같은 404 라서 존재도 새지 않는다. 사람(브라우저 세션 · 토큰 · tailnet)이 `connection` 을 안 대면 지금까지처럼 전부 본다 - 화면의 Terminals 가 그것이다.
LABEL_MAX = 80
NOT_ALLOWED = "This connection is not allowed to use terminals"
NOT_FOUND = "Terminal not found"
_CONNECTION_OPEN_FIELDS = {"connection", "shell", "label", "workspace", "cols", "rows"}


def _acting(request: Request, body: Optional[dict] = None, *, capability: str = "terminal", refused: str = NOT_ALLOWED) -> Optional[str]:
    """이 요청이 **어느 연결의 이름으로** 터미널을 만지는가 - None 이면 사람이다(브라우저 세션 · 토큰 · tailnet, `connection` 을 안 댔다).

    연결 열쇠(`auth.kind == "connection"`)는 미들웨어가 열쇠 · 능력 · `connection` 칸을 이미 쟀으므로 그 연결이다. 열쇠 없이 토큰으로 붙은 다리(`nabla mcp --connection ID`)는 `connection`
    쿼리 · 본문 칸으로 누구 일인지 말한다 - 이름은 인증이 아니라 범위다(Task 와 같다). 그래도 이름을 댄 요청은 열쇠와 같은 기준(철회되지 않았고 터미널 능력이 켜져 있다)으로 재서, 켜지
    않은 연결의 이름으로 셸이 열리거나 읽히지 않게 한다. 이름이 둘 이상이거나 서로 다르면 400 이다. 웹 칸(D554)도 같은 문이라 능력 이름만 바꿔 부른다."""
    auth = getattr(request.state, "nabla_auth", None) or {}
    if auth.get("kind") == "connection":
        name = auth.get("connection")
        if not isinstance(name, str) or not name:
            raise HTTPException(403, refused)                 # 열쇠인데 연결을 모르면 사람으로 치지 않는다 - 닫는다
        return name
    named: list[Any] = list(request.query_params.getlist("connection"))
    if isinstance(body, dict) and body.get("connection") is not None:        # JSON null 은 '안 댔다' - 사람의 본문이 그대로 통하게
        named.append(body["connection"])
    if not named:
        return None
    if len(set(map(repr, named))) != 1 or not isinstance(named[0], str):
        raise HTTPException(400, "Name one connection")
    from backend import tasks
    from backend.connection_capabilities import capability_on

    conn = tasks.get_connection(named[0]) if tasks.valid_connection_id(named[0]) else None
    if conn is None or conn.get("revoked_at") or not capability_on(conn.get("can"), conn.get("kind"), capability):
        raise HTTPException(403, refused)
    return named[0]


def _hidden(s: Any, request: Request, acting: Optional[str]) -> bool:
    """이 호출자에게 없는 세션인가 - 없거나, 로그인 세션을 볼 수 없거나(D474), 연결인데 자기가 연 세션이 아니다."""
    if s is None:
        return True
    if is_login(s) and (acting is not None or login_denied(request.scope, request.headers)):
        return True
    return acting is not None and getattr(s, "opened_by", None) != acting


def _audit(kind: str, summary: str, conn: str, **detail: Any) -> None:
    """연결이 한 터미널 일의 감사 기록 - 열기 · 닫기만 남긴다. 친 글은 **남기지 않는다**(비밀번호가 들어갈 수 있다) - 사람이 사이드바에서 실시간으로 본다."""
    from backend import audit

    audit.record(kind, summary, connection=conn, detail=detail or None)


async def _open_for_connection(conn_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """연결이 여는 터미널 - **사용자의 셸 하나**뿐이다(하네스 · 설치 명령 · 미리 치는 글은 없다. 셸을 열고 `input` 으로 친다). 환경은 `person_env()` 이고 폴더는 연결이 허락한
    작업 폴더(`workspace`) 아니면 스크래치다(불변식 7)."""
    from backend import hostpath, tasks
    from backend.executor.adapters.cli_common import person_env
    from backend.terminal import registry as term_registry
    from backend.terminal import session as term

    if set(body) - _CONNECTION_OPEN_FIELDS or body.get("shell") is not True:
        raise HTTPException(400, "A connection opens a plain shell terminal: send shell true, with label, workspace, cols and rows as the only options")
    label = "".join(ch for ch in str(body.get("label") or "shell") if ch.isprintable()).strip()[:LABEL_MAX] or "shell"
    try:
        cols = int(body.get("cols") or term.DEFAULT_COLS)
        rows = int(body.get("rows") or term.DEFAULT_ROWS)
    except (TypeError, ValueError, OverflowError):                        # JSON 의 `1e400` 은 inf 로 읽혀 `int()` 가 OverflowError 를 던진다
        raise HTTPException(400, "cols and rows must be whole numbers")
    cwd: Optional[Path] = None
    try:
        ref = tasks.parse_workspace_ref(body.get("workspace"))
        found = await asyncio.to_thread(lambda: tasks.resolve_workspace(tasks.get_connection(conn_id) or {}, ref))
    except tasks.TaskError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    if found:
        cwd = Path(found)
        if not await asyncio.to_thread(cwd.is_dir):
            raise HTTPException(400, "The workspace folder does not exist")
    await asyncio.to_thread(hostpath.refresh_path)            # Install 이 방금 깐 node 의 PATH 를 셸이 보게(셸 모드와 같다)
    # 연결당 고정 상한은 없다(D568 - 옛 8개). 이 PC 가 바쁘면 `open_session` 이 거절한다
    try:
        s = term.open_session(term.shell_argv(), cwd=cwd, env=person_env(), label=label, cols=cols, rows=rows, opened_by=conn_id,
                              keep_background=True)
    except term.SystemBusy as exc:
        raise HTTPException(429, str(exc)) from None
    except term.SessionError as exc:
        # 못 띄운 까닭(명령 경로 · 벤더 예외의 글)은 서버 로그에만 남긴다 - 이 문장은 MCP 로 모델에게 그대로 가므로 고정이다
        _log.warning("a connection could not open a shell: %s", exc)
        raise HTTPException(400, "Could not start a shell on this computer") from None
    _audit("terminal_opened", "Terminal opened by a connection", conn_id, id=s.id, label=label)
    return {**s.info(), "shell": True}


# ── 터미널 세션 (D107) ────────────────────────────────────────────
# 에이전트를 **살아 있는 유사 터미널**에 띄운다. 1회성 실행으로는 안 되는 둘을 연다:
# 도는 중에 보는 것과, 사람이 그 자리에 끼어드는 것.
#
# ⚠️ 여기서 뜨는 프로세스는 대개 승인 우회 플래그로 돈다(Orca 표의 `yolo`).
#    그래서 (1) 셸을 안 거치고 (2) 환경은 `clean_env()` 이고 (3) cwd 기본값이
#    스크래치 워크스페이스다(불변식 7) — 홈 트리 안이면 조상 md 가 딸려 온다.
@router.get("/terminals")
def list_terminals(request: Request):
    from backend.terminal import registry as term_registry

    acting = _acting(request)
    term_registry.reap_dead()      # 사람이 연 죽은 세션만 거둔다. run 세션의 마지막 화면은 러너가 읽는다.
    if acting is not None:
        # 연결(D491)은 자기가 연 터미널만 본다 - 로그인 세션 · 사람이 연 것 · 러너의 PTY · 다른 연결의 것은 목록에 없다
        return {"terminals": [t for t in term_registry.list(include_login=False) if t.get("opened_by") == acting]}
    # 로그인 세션(D474)은 로컬 UI 에게만 보인다 — 업데이트 · 재시작 · 창 닫기가 "열린 터미널" 로 세어 로그인 도중에 끊지 않게.
    include_login = login_denied(request.scope, request.headers) is None
    return {"terminals": term_registry.list(include_login=include_login),
            "stats": term_registry.stats(include_login=include_login)}


@router.post("/terminals")
async def open_terminal(request: Request, body: dict[str, Any]):
    """하네스 하나를 터미널에 띄운다 — 몸은 `launch_terminal` 이고, HTTP 라우트는 판정 갈고리(`admit`) 없이 부른다."""
    return await launch_terminal(request, body)


async def launch_terminal(request: Request, body: dict[str, Any], *,
                          admit: Optional[Callable[[dict[str, Any], dict[str, Any]], Optional[str]]] = None):
    """하네스 하나를 터미널에 띄운다.

    `prompt` 를 주면 그 모드에 맞게 넣는다 — argv 갈래면 띄울 때 붙고, 타이핑 갈래면
    TUI 가 다 그려진 뒤에 넣는다(`inject.type_prompt`).

    연결(열쇠 · MCP, D491)이 부르면 **셸 하나**만 연다(`_open_for_connection`) - 아래 사람의 갈래는 한 글자도 바뀌지 않았다.

    `admit` 은 파이썬 호출자만 주는 판정 갈고리다(HTTP 본문으로는 함수를 줄 수 없다). 에이전트 갈래가 **실행에 쓸 바로 그 정의**(`doc`)와
    카탈로그 행(`row`)을 읽은 뒤 띄우기 전에 `admit(doc, row)` 를 부르고, 까닭(글)을 돌려받으면 띄우지 않는다(409). 에이전트 handoff 의 승인이
    러너의 판정(실행 거절 · 권한 상한)을 실행과 같은 정의에 거는 자리다 — 판정과 실행 사이에 정의를 다시 읽는 틈이 없다.
    """
    from backend import harness_catalog
    from backend.terminal import inject, session as term

    acting = await asyncio.to_thread(_acting, request, body)          # 이름을 댄 요청은 연결 문서를 읽는다 - 이벤트 루프에서 파일을 읽지 않는다
    if acting is not None:
        return await _open_for_connection(acting, body)

    cwd = (body or {}).get("cwd")
    if cwd:
        from backend.accounts import store as account_store

        if (not isinstance(cwd, str) or "\0" in cwd or safepath.network_path(cwd)
                or await asyncio.to_thread(account_store.leads_to_network, cwd)):
            raise HTTPException(400, "Choose a folder on this computer")

    # 셸 모드(S12) — **명시 플래그**. 카탈로그 행을 찾지 않고 사용자의 셸(`shell_argv`, 절대 빈 argv 아님)을 띄워 `type` 을
    # **타이핑만** 한다(Enter 는 사용자, `submit=False`). env 는 `person_env()` — `os.environ` 그대로면 `create_app()` 의 `load_env()` 가
    # 심은 `.env` 의 API 키가 셸 pane(그리고 `GET /terminals/{sid}?screen=true`)에 샌다(설계 회차 1 critical). npm·PATH·HOME 은 남는다.
    if (body or {}).get("shell"):
        from backend import hostpath
        from backend.executor.adapters.cli_common import person_env

        shell_argv = term.shell_argv()
        text = str((body or {}).get("type") or "")
        if body.get("installer_id"):
            from backend import agent_catalog
            try:
                shell_argv, text = await asyncio.to_thread(agent_catalog.installer, body["installer_id"], body.get("wsl_distro"))
            except ValueError as exc:
                raise HTTPException(
                    400,
                    api_errors.safe_api_detail(
                        exc, fallback="Could not prepare the installer command",
                        logger=_log, context="open installer shell",
                    ),
                )
        if "\n" in text or "\r" in text:
            # 프롬프트에 놓는 것은 한 줄이다 — PowerShell 5.1 은 bracketed paste 를 안 켜 여러 줄은 이스케이프가 글자로 보인다(iterate 회차 1)
            raise HTTPException(400, "shell mode types one line — Enter is yours")
        # 저장된 PATH 를 env 를 만들기 **전에** 다시 읽는다(S19, 셸 스위치가 있을 때만) — Setup 띠의 `Install` 이 방금 깐 node 의 npm 을
        # 찾게. 이미 열린 터미널 · PTY 노드는 열 때의 사본이라 그대로다. 레지스트리를 읽으므로 스레드에서.
        await asyncio.to_thread(hostpath.refresh_path)
        try:
            s = term.open_session(
                shell_argv, cwd=Path(cwd) if cwd else None, env=person_env(),
                label=str((body or {}).get("label") or "shell"),
                cols=int((body or {}).get("cols") or term.DEFAULT_COLS),
                rows=int((body or {}).get("rows") or term.DEFAULT_ROWS), keep_background=True,
                load_exempt=bool(body.get("installer_id")))     # 위에서 카탈로그로 검증한 설치 창 — 바쁜 PC 에서도 고치는 길은 연다
        except term.SystemBusy as e:
            raise HTTPException(
                429,
                api_errors.safe_api_detail(
                    e, fallback="Too busy to open a terminal. Try again.",
                    logger=_log, context="open shell terminal",
                ),
            )
        except term.SessionError as e:
            raise HTTPException(
                400,
                api_errors.safe_api_detail(
                    e, fallback="Could not start a shell terminal",
                    logger=_log, context="open shell terminal",
                ),
            )
        try:
            typed = await inject.type_prompt(s, text, submit=False) if text else None
        except (term.SessionError, OSError) as e:
            term.registry.close(s.id)          # 부팅 대기 중 셸이 죽었다 — 고아 세션을 남기지 않는다(iterate 회차 1)
            _log.warning("shell %s exited before command could be typed (%s): %s", s.id, type(e).__name__, api_errors.redact_log_text(str(e)))
            raise HTTPException(400, "Terminal closed. Try again.")
        return {**s.info(), "typed": typed, "shell": True}

    # 로스터 id 로도 연다(검토 루프 2 #2) — 카드의 `Terminal` 은 에이전트 단위인데 카탈로그 id 와
    # 로스터 id 가 다르다(`agy` ↔ `antigravity`). `harness_row_for` 가 id → 명령 → detect 순으로
    # 카탈로그 행을 찾는다. 행이 없는 런타임(dsh 의 `delp`)은 대화형 터미널이 없다 — 409 로 말한다.
    agent_id = str((body or {}).get("agent_id") or "").strip()
    hid = str((body or {}).get("harness_id") or "").strip()
    row = None
    if agent_id:
        from backend import agent_specs, roster
        from backend.executor.sessions import harness_row_for

        doc = roster.get_agent(agent_id)
        if doc is None:
            raise HTTPException(404, f"Agent '{agent_id}' is not in the roster")
        if doc.get("enabled") is False:
            raise HTTPException(400, "Agent is disabled; enable it in Agent Hub")
        base_doc, binding_problem = agent_specs.execution_base(doc)
        if binding_problem:
            raise HTTPException(409, binding_problem)
        entry = roster.model_entry(doc) or {}
        if roster.on_custom_endpoint(entry):
            raise HTTPException(
                409, f"'{agent_id}' runs through a custom endpoint — a terminal would start the vendor's own sign-in instead of that endpoint. "
                     "Use Chat or a team node instead")
        cmd = roster.command_of(base_doc)
        row = harness_row_for(base_doc["id"], {**entry, **({"command": cmd} if cmd else {})})
        # ⚠️ 판정은 `row and row.get("launch")` 다 — `roster.has_terminal`(`roster_api._has_terminal`) 이 화면의
        # `Terminal` 버튼을 숨길 때 쓰는 그 판정과 **같아야** 한다. 행만 보면 `launch` 가
        # 빈 행(카탈로그의 dsh 로컬 행, D110)에서 버튼은 숨는데 API 는 400 을 내 두 층이
        # 다른 말을 한다.
        if row is None or not row.get("launch"):
            raise HTTPException(
                409, f"'{agent_id}' has no interactive terminal for runtime "
                     f"{doc.get('runtime') or '?'} — no harness catalog row launches it")
        hid = str(row.get("id") or hid or agent_id)
        if admit is not None:
            refused = admit(doc, row)
            if refused:
                raise HTTPException(409, str(refused))
    else:
        row = harness_catalog.get(hid) if hid else None
    if row is None:
        raise HTTPException(404, f"'{hid}' is not in the harness catalog")

    prompt = (body or {}).get("prompt") or None
    if prompt is not None and (not isinstance(prompt, str) or "\0" in prompt):
        raise HTTPException(400, "Terminal prompt must be text without NUL characters")
    sid = uuid.uuid4().hex[:12]
    from backend.folder_trust import FolderTrustError

    try:
        argv = await asyncio.to_thread(agent_argv, doc if agent_id else {}, row, prompt, yolo=bool((body or {}).get("yolo", True)),
                                       sid=sid, handoff=admit is not None)
        env = agent_env(row, base_doc if agent_id else None)
        if admit is not None:
            argv, env = await asyncio.to_thread(asked_by_agent, doc, row, argv, env, Path(cwd) if cwd else None)
    except FolderTrustError as exc:
        raise HTTPException(409, exc.detail) from None
    except ValueError as e:
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                e, fallback="Could not prepare the agent terminal command",
                logger=_log, context="prepare agent terminal",
            ),
        )

    try:
        s = term.open_session(
            argv, cwd=Path(cwd) if cwd else None, env=env,
            label=row.get("name") or hid, agent_id=(body or {}).get("agent_id"),
            cols=int((body or {}).get("cols") or term.DEFAULT_COLS),
            rows=int((body or {}).get("rows") or term.DEFAULT_ROWS), session_id=sid)
    except term.SystemBusy as e:
        raise HTTPException(
            429,
            api_errors.safe_api_detail(
                e, fallback="Too busy to open a terminal. Try again.",
                logger=_log, context="open agent terminal",
            ),
        )
    except term.SessionError as e:
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                e, fallback="Could not start the agent terminal",
                logger=_log, context="open agent terminal",
            ),
        )

    typed = None
    if prompt and inject.needs_typing(row.get("inject")):
        typed = await inject.type_prompt(s, prompt)
    return {**s.info(), "typed": typed, "inject": row.get("inject")}


@router.get("/terminals/{sid}")
def get_terminal(sid: str, request: Request, screen: bool = False):
    """세션 상태. `screen=true` 면 화면을 벗겨 읽을 수 있는 텍스트로도 낸다.

    ⚠️ 그 텍스트는 **근사다**(`terminal/scrape.py`). `confidence` 를 같이 낸다.

    로그인 세션(D474)은 로컬 UI 에게만 있고(다른 호출자에게는 없는 세션과 같은 404), 화면(`buffer` · `screen`)은 이 응답에 싣지 않는다 —
    WS 의 `backlog` 로만 나간다. 연결(D491)에게는 자기가 연 세션만 있다(다른 세션은 같은 404).

    `screen=true` 의 `lines` 는 화면 행을 **장식을 지우지 않고** 그대로 낸 것이다(D491) - `screen` 은 답을 뽑으려고 선택 표시(`❯`) 같은 줄을 걷어 내므로, 키로 대화상자를 조작하는
    쪽(MCP 의 `terminal_read`)은 `lines` 를 읽는다. 같은 버퍼를 한 번만 그린다(큰 버퍼에서 한 번에 0.1 ~ 0.4초).
    """
    from backend.terminal import registry as term_registry
    from backend.terminal import scrape

    s = term_registry.get(sid)
    if _hidden(s, request, _acting(request)):
        raise HTTPException(404, NOT_FOUND)
    if is_login(s):
        return s.info()
    buf = s.buffer()
    out = {**s.info(), "buffer": buf}
    if screen:
        # ⚠️ **세션의 실제 크기로 재구성한다.** 기본값으로 재면 격자가 어긋나 화면이
        #    통째로 깨진다 — 뷰어가 붙으면서 리사이즈하므로 기본값과 거의 항상 다르다
        #    (2026-08-26 실측: 120×32 로 재니 답이 상태줄 조각과 뒤섞여 나왔다).
        grid = scrape.render(buf, cols=s.cols, rows=s.rows)
        out["screen"] = scrape.answer(buf, cols=s.cols, rows=s.rows, grid=grid)
        out["lines"] = scrape.trim_rows(grid)
    return out


@router.delete("/terminals/{sid}")
def close_terminal(sid: str, request: Request):
    from backend.terminal import registry as term_registry

    acting = _acting(request)
    s = term_registry.get(sid)
    if s is not None and _hidden(s, request, acting):
        raise HTTPException(404, NOT_FOUND)      # 로그인 세션은 로컬 UI 에게만 있고(D474) 연결은 자기가 연 세션만 닫는다(D491)
    if not term_registry.close(sid):
        raise HTTPException(404, NOT_FOUND)
    if acting is not None:
        _audit("terminal_closed", "Terminal closed by a connection", acting, id=sid)
    return {"closed": True, "id": sid}


@router.post("/terminals/close-all")
def close_all_terminals(request: Request, body: Optional[dict[str, Any]] = None):
    """전량 회수. 고아 터미널은 이 층에서 가장 비싼 사고다 — 모델을 계속 부를 수 있다.

    로그인 세션(D474)은 다른 라우트와 **같은 문**(`login_denied`)을 지난다. 로컬 UI(Origin 이 있는 직접 연결의 브라우저 세션 · 토큰)만 닫고, 그 밖의
    호출자(LAN · tailnet 의 토큰, Origin 없는 스크립트)에게는 개별 GET · DELETE 와 같이 **없는 세션**이라 닫지도 수에 넣지도 않는다 — 응답의 수가
    로그인이 열려 있다는 사실을 흘리지 않게.

    ⚠️ 재시작 스크립트(`restart-services.ps1 -Force`)는 루프백 토큰을 Origin 없이 POST 하므로 이 문을 못 지나 로그인 세션을 닫지 못한다. 정상 기동(Job 이 설치됨)에서는
    결과가 같다: 그 직후 서버를 죽이면 kill-on-close Job(D117)이 PTY 자식도 함께 거두고, 로그인이 열려 있다는 사실은 GET 목록(Origin 없는 읽기는 통과)이 보여 주므로
    `-Force` 없이는 재시작이 먼저 멈춘다. **Job 이 없는 서버**(`NABLA_NO_JOB`, 설치 실패 - 기동 로그에 경고가 남는다)에서는 서버를 죽여도 PTY 자식이 남을 수 있고 이 스크립트는
    그 로그인을 닫지 못한다 - 알려진 한계다(스크립트가 UI Origin 을 내세워 닫게 하는 것은 이 문의 뜻을 흐려 하지 않았다). 서버 종료 정리(`run_manager`)는 이 라우트가 아니라
    `registry.close_all()` 을 직접 불러 전량을 닫는다.
    """
    from backend.terminal import registry as term_registry

    n = term_registry.close_all(agent_id=(body or {}).get("agent_id"),
                                include_login=login_denied(request.scope, request.headers) is None)
    return {"closed": n}


@router.post("/terminals/{sid}/turn")
def turn_terminal(sid: str, request: Request, body: Optional[dict[str, Any]] = None):
    """턴 신호 `state` 또는 피드백 훅의 `hook_event`·`feedback_ack`·`feedback_release` 입구.

    Claude·Codex 의 프롬프트 제출/응답 종료 훅이 이 자리로 부른다(Traycer 방식, D108 차용 목록).
    받은 값은 `info().turn` 으로 화면에 나가고, 신호가 없는 벤더는 화면이 D107 의 침묵 논리곱으로
    추정한다. 보내는 쪽은 러너가 **띄울 때 argv 로** 주입한다(`backend/terminal/hooks.py`, S9) — 사용자
    settings 파일에는 쓰지 않는다. 네이티브 훅은 이 응답을 stdout JSON으로 반환한 뒤 ACK한다.
    """
    from backend.terminal import registry as term_registry
    from backend.terminal import session as term

    from backend.api_auth import matches

    auth = getattr(request.state, "nabla_auth", None)
    # 연결 이름은 자격이 있는 호출만 읽는다 - 이 라우트는 훅 열쇠로 자격 없이도 오므로(`ApiAuth` 의 면제), 자격 없는 호출이 `connection` 으로 연결 id 의 있고 없음 · 능력의 켜짐을 캐거나
    # 연결 파일을 읽게 하지 않는다. 훅의 길은 지금까지와 같다
    acting = _acting(request, body) if auth else None
    s = term_registry.get(sid)
    if s is not None and _hidden(s, request, acting):
        s = None                                            # 로그인 세션은 로컬 UI 에게만 있고(D474) 연결은 자기가 연 세션만 만진다(D491)
    key = request.headers.get("x-nabla-hook-key", "")
    expected = getattr(s, "hook_key", "")
    if (not auth or auth.get("kind") == "account") and not (key and expected and matches(key, expected)):      # 계정 세션(LP2, D482)은 이 입구의 자격이 아니다 - 훅 열쇠만
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": 'Bearer realm="nabla"'})
    if s is None:
        raise HTTPException(404, NOT_FOUND)
    body = body or {}
    event = body.get("hook_event")
    ack, release = body.get("feedback_ack"), body.get("feedback_release")
    if event is not None or ack is not None or release is not None:
        # API 토큰·브라우저 세션은 대기열을 꺼내거나 전달을 확정할 수 없다. 해당 터미널의 훅만 받는다.
        if not (key and expected and matches(key, expected)):
            raise HTTPException(401, "Terminal hook authentication required")
        inbox = getattr(s, "feedback", None)
        if inbox is None or not s.alive:
            raise HTTPException(409, "Feedback hooks are unavailable")
        if ack is not None:
            return {"acknowledged": inbox.acknowledge(str(ack))}
        if release is not None:
            inbox.release(str(release))
            return {"released": True}
        from backend.terminal.feedback import EVENTS

        if event not in EVENTS:
            raise HTTPException(400, "Unsupported feedback hook event")
        delivery = inbox.claim(event)
        s.set_turn("stop" if event == "Stop" and not delivery["hook_response"] else "start")
        if getattr(s, "turn", None) == "waiting":
            # 일이 끝났고 보는 사람이 없다(D568, 감사 S-13) - 브라우저가 죽은 뒤에도 승인 우회로 돌던 에이전트가 남지 않게
            term_registry.close_if_finished(s.id, grace=finished_grace(), turn_ended=True)
        return delivery
    try:
        state = str(body.get("state") or "")
        # 검증된 Stop 이음이 남아 있을 때만 notify를 보류한다. Codex는 notify를 계속 쓴다.
        inbox = getattr(s, "feedback", None)
        if not (state == "stop" and inbox is not None and inbox.stop_continuations and inbox.awaiting_completion):
            s.set_turn(state)
    except term.SessionError as e:
        raise HTTPException(400, str(e))
    info = s.info()
    if getattr(s, "turn", None) == "waiting":
        term_registry.close_if_finished(s.id, grace=finished_grace(), turn_ended=True)
    return info


@router.post("/terminals/{sid}/input")
def input_terminal(sid: str, request: Request, body: Optional[dict[str, Any]] = None):
    """글과 키를 터미널에 친다 (D491) - `{"text": "...", "keys": ["enter", "ctrl-c", "up", ...], "paste": false}`. 글을 먼저 치고 키를 순서대로 누른다.

    WS 의 `data` 프레임(사람이 브라우저에서 치는 길)과 **같은 `TerminalSession.write`** 로 간다 - 그래서 여기서 친 글자도 열려 있는 모든 뷰어(사이드바 Terminals 의 창 포함)에 실시간으로 보이고,
    사람이 같은 터미널에 이어서 칠 수 있다. 키 이름과 글자 규칙은 `backend/terminal/keys.py` 에 있다(제어 문자는 글에 못 넣는다 - 키로 이름을 댄다). 글은 **한 줄**이고 여러 줄은 `paste: true` 로
    명시해야 bracketed paste 에 감싸 보낸다 - 그래야 "글만 치고 Enter 는 안 눌렀다" 가 셸에서도 참이다.

    열쇠(연결)는 자기가 연 터미널에만 친다(`_hidden` - 아니면 404). 로그인 세션(D474)은 어느 호출자에게도 HTTP 입력을 받지 않는다 - 자격을 치는 창은 그 창의 WS 로만 받는다.
    끝난 터미널은 409 다. 친 글은 감사 기록에 남기지 않는다(비밀번호가 들어갈 수 있다).
    """
    from backend.terminal import keys, registry as term_registry
    from backend.terminal.replies import is_automatic_reply
    from backend.terminal import session as term

    acting = _acting(request, body)
    s = term_registry.get(sid)
    if _hidden(s, request, acting):
        raise HTTPException(404, NOT_FOUND)
    if is_login(s):
        raise HTTPException(409, "A sign-in terminal takes input only from its own window")
    fields = body or {}
    if fields.get("paste") is not None and not isinstance(fields["paste"], bool):
        raise HTTPException(400, "paste must be true or false")
    try:
        data, names = keys.encode(fields.get("text"), fields.get("keys"), paste=fields.get("paste") is True)
    except keys.InputError as exc:
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                exc, fallback="Invalid terminal input.",
                logger=_log, context="terminal input",
            ),
        ) from None
    if not s.alive:
        raise HTTPException(409, "Terminal has ended")
    try:
        if acting is None and data and not is_automatic_reply(data):
            s.mark_held()
        written = s.write(data)
        if written is not None:
            written.result()
    except (term.SessionError, OSError, EOFError):
        raise HTTPException(409, "Terminal has ended") from None
    return {"id": s.id, "chars": len(fields.get("text") or ""), "keys": names, "alive": s.alive}


async def _send_auth_prompt(ws: WebSocket, s: Any) -> None:
    """로그인 카드(D640)의 재료 — 지금까지 찾은 승인 페이지 · 장치 코드 · 붙여넣기 물음을 `auth_prompt` 사건 하나로 보낸다. 세션의 메모리에서 그 순간에 읽는다
    (큐에는 표지만 있다). 이 사건으로만 나가고 기록하지 않는다. 로그인 세션이 아니거나 아직 못 찾았으면 보내지 않는다. 스트림의 문은 앞에서 이미 지났다."""
    prompt = getattr(s, "auth_prompt", None) if is_login(s) else None
    if prompt:
        await ws.send_json({"event": "auth_prompt", "url": prompt.get("url"), "code": prompt.get("code"),
                            "paste": bool(prompt.get("paste")), "rejected": bool(prompt.get("rejected"))})


async def _send_piece(ws: WebSocket, s: Any, chunk: Any) -> None:
    """스트림의 조각 하나 - 화면 조각은 `data` 사건이고, 로그인 카드의 표지(`session.PROMPT`)는 그 순간의 `auth_prompt` 다(D640)."""
    from backend.terminal.session import PROMPT

    if chunk is PROMPT:
        await _send_auth_prompt(ws, s)
    else:
        await ws.send_json({"event": "data", "data": chunk})


@router.websocket("/terminals/{sid}/stream")
async def terminal_stream(ws: WebSocket, sid: str):
    """양방향 — 나가는 것은 화면 조각, 들어오는 것은 키 입력과 리사이즈.

    ⚠️ Origin 검사는 `accept()` **앞**이다. run 스트림과 같은 이유이고 여기는 더
    심하다 — 이쪽은 읽기만이 아니라 **쓰기**다. 아무 웹페이지나 붙어서 사용자의
    에이전트 터미널에 타이핑할 수 있으면 안 된다.
    """
    origin = ws.headers.get("origin")
    if origin is not None and origin not in ALLOWED_ORIGINS:
        await ws.close(code=1008)
        return
    await ws.accept()

    from backend import http_guard
    from backend.terminal import registry as term_registry

    s = term_registry.get(sid)
    if s is not None and is_login(s) and login_denied(ws.scope, ws.headers):
        s = None      # 로그인 세션은 로컬 UI 에게만 있다(D474) — 다른 호출자에게는 없는 세션과 같은 답이라 존재도 알려 주지 않는다
    if s is None:
        try:
            await ws.send_json({"event": "error", "message": "Terminal not found"})
        except (*http_guard.ws_disconnect_errors(), RuntimeError):
            pass
        await http_guard.ws_close_quietly(ws)
        return

    from backend.terminal import session as term_session

    async def pump_out() -> None:
        # 붙자마자 한 번 - 뒤늦게 붙은 뷰어(다시 연결 · 카드를 닫았다 다시 연 창)도 이미 찍힌 주소를 받는다
        await _send_auth_prompt(ws, s)
        while True:
            chunk = await q.get()
            if chunk is None or chunk is term_session.EXIT_OVERFLOW:
                if chunk is term_session.EXIT_OVERFLOW:
                    # 끝 표지가 들어갈 자리마저 꽉 차 밀린 조각을 버렸다 — 이 뷰어만 마지막 화면이 필요하다(D451).
                    # 끝까지 따라잡은 뷰어에게 보내면 이미 맞는 화면을 비우고 스크롤백을 자른다.
                    await ws.send_json({"event": "snapshot", "data": s.buffer(), "info": s.info()})
                await ws.send_json({"event": "exit", "info": s.info()})
                return
            if chunk is term_session.OVERFLOW:
                # 이 뷰어가 출력을 못 따라가 큐가 넘쳤다(감사 S-13) — 연결은 유지하고 밀린 조각을 최신 링버퍼로 대체한다(D451).
                # 연결을 닫고 다시 붙게 하면(예전의 1013) 같은 출력 부하에 backlog 를 다시 받다 또 탈락해 재접속이 끝나지 않았다.
                # 큐를 비우고 링버퍼를 읽는 사이에는 양보하지 않는다 — 그 안에 새 조각이 끼면 스냅샷에서 빠지거나 두 번 그려진다.
                ended = False
                while not q.empty():
                    queued = q.get_nowait()
                    ended |= queued is None or queued is term_session.EXIT_OVERFLOW
                await ws.send_json({"event": "snapshot", "data": s.buffer(), "info": s.info()})
                if ended:
                    await ws.send_json({"event": "exit", "info": s.info()})
                    return
                await _send_auth_prompt(ws, s)              # 비운 큐에 카드의 표지가 있었을 수 있다
                continue
            await _send_piece(ws, s, chunk)

    async def pump_in() -> None:
        while True:
            try:
                msg = await ws.receive_json()
            except (ValueError, KeyError):
                continue                  # 깨진 프레임 하나가 연결을 죽이지 않는다
            if not isinstance(msg, dict):
                continue
            kind = msg.get("event")
            try:
                if kind == "data":
                    from backend.terminal.replies import is_automatic_reply

                    data = str(msg.get("data") or "")
                    if data and not is_automatic_reply(data):
                        s.mark_held()
                    written = s.write(data)
                    if written is not None:
                        await asyncio.wrap_future(written)
                elif kind == "hold":
                    s.mark_held()
                elif kind == "resize":
                    s.resize(int(msg.get("cols") or s.cols), int(msg.get("rows") or s.rows))
            except (TypeError, ValueError):
                continue

    pumps = []
    # 구독 직전까지 끝 표지가 지나갔으면 여기서 보낸다. 그 뒤의 표지는 pump_out 이 받는다.
    ended = getattr(s, "exit_note", None) is not None
    q = s.subscribe()
    try:
        await ws.send_json({"event": "backlog", "data": s.buffer(), "info": s.info()})
        if ended:
            await ws.send_json({"event": "exit", "info": s.info()})
            return
        pumps.append(asyncio.create_task(pump_out()))
        pumps.append(asyncio.create_task(pump_in()))
        await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
    except (*http_guard.ws_disconnect_errors(), RuntimeError):
        pass
    finally:
        s.unsubscribe(q)
        for task in pumps:
            task.cancel()
        # ASGI 연결 종료가 정리 중에 다시 취소를 보내도 자식 태스크의 끝까지 거둔다.
        with anyio.CancelScope(shield=True):
            await asyncio.gather(*pumps, return_exceptions=True)
        # 뷰어가 먼저 닫았으면 close 는 떠난 연결에 간다 — ClientDisconnected·WebSocketDisconnect 도 정상 종료다(http_guard)
        await http_guard.ws_close_quietly(ws)
