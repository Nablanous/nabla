"""에이전트 handoff 요청의 라우트 — 읽기 · 사람의 Approve(브라우저 세션만) · 사람의 Cancel.

문은 셋이다(앱 연결 요청의 `backend/app_access_api.py` 와 같은 꼴). 대화 옆 칸(`surface: chat`, D604)을 여는 문과 그 중계의 문 둘은 Nabla 의 채팅 턴과 함께 걷었다
(D651 3단계) - 그 칸을 청한 옛 기록의 Approve 는 409 이고(`agent_handoffs.SIDE_CHAT_GONE`) Cancel 만 된다.

- **넓히는 동작은 브라우저 세션만**(`api_auth.require_session`) — Approve 가 이 PC 에 에이전트를 띄운다. 승인 정책이 Off 여도 그렇다. API 토큰 ·
  tailnet · 연결 열쇠는 누를 수 없다(D472 의 실행 요청과 같은 문). 요청을 만든 에이전트(Del 의 도구)는 이 라우트에 닿지 못한다.
- **좁히는 동작은 `require_human`** — Cancel.
- **읽기**는 일반 인증이다. 능력 표(`route_capabilities`)의 네 줄은 모두 `host` 다 — 기록이 이 PC 의 폴더를 싣고 승인이 이 PC 에서 명령을
  시작한다(계정 세션에는 닫힌다).

Approve 가 띄우는 길은 **사람이 여는 에이전트 터미널과 같은 문**이다 — `terminal.api.open_terminal` 의 몸(`launch_terminal`)의 에이전트 갈래를 그대로 부른다
(argv 배열 · 셸 없음 · `clean_env()` · 계정 env · 못 펴는 cmd shim 의 fail-closed, D107 · D117). handoff 에만 있는 실행 경로가 없으므로 그 문이
바뀌면 handoff 도 함께 바뀐다. 다른 것은 하나다: 작업 폴더의 설정이 스스로 시작하는 프로그램은 그 폴더에 대한 사람의 답을 따른다(`terminal.api.asked_by_agent`, D890).
그 문은 정의를 스스로 다시 읽으므로, 러너의 판정(실행 거절 · 권한 상한)은 그 문의 판정 갈고리(`launch_terminal` 의
`admit`)로 그 문이 실행에 쓸 바로 그 정의에 띄우기 전에 건다. 이 파일이 그 앞에 더하는 것은 셋이다: 대상 · 폴더 · 명령줄 길이의 재검사(거절이면 기록은 그대로 대기다 — 사람이 폴더를
고르고 다시 누를 수 있다), 기록의 상태 문(`agent_handoffs.begin_start` — 두 창 · 두 번 누름이 한 번만 띄우고, 승인마다 시작 시도 id 를 적어 결과를
그 시도에만 적는다), 첫 프롬프트(`kickoff_prompt`).
오류 문장은 영어 한 줄이다. 본문은 어떤 JSON 이든 받아(`Body(None)` 의 `Any`) 손으로 검증한다 — pydantic 의 422 가 값을 되비추지 않게.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from backend import agent_handoffs
from backend.api_auth import require_human, require_session

router = APIRouter()

_APPROVE_FIELDS = frozenset({"cwd", "cols", "rows"})
_TERMINAL_FIELDS = ("id", "label", "agent_id", "cwd", "alive", "cols", "rows")


async def _thread(fn, *args, **kwargs):
    """동기 몸을 스레드에서 — 기록 모듈의 거절(문장 한 줄 · 상태 코드)을 HTTP 로 옮긴다."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except agent_handoffs.HandoffError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except TimeoutError:
        raise HTTPException(409, agent_handoffs.BUSY) from None


async def _record_failure(handoff_id: str, attempt: str, code: str, text: str) -> None:
    """띄우기 실패를 그 시작 시도의 기록에 적는다. 그 사이 기록이 닫혔거나 새 승인이 시작했으면(이 시도는 옛것이다) 적지 않는다 — 새 시도의
    상태를 덮지 않는다. 잠금 · 디스크 때문에 못 적은 기록은 `starting` 의 기한(`STARTING_STALE_SEC`)이 지나면 `interrupted` 로 닫히므로, 어떤 쓰기
    실패도 사람에게 가는 답(409 "could not start")을 바꾸지 않는다."""
    try:
        await _thread(agent_handoffs.finish_start, handoff_id, attempt=attempt, failure=code, failure_text=text)
    except Exception:  # noqa: BLE001
        pass


def _size(value: Any, default: int, name: str) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise HTTPException(400, f"{name} must be a whole number")
    return value


@router.get("/agent-handoffs")
async def list_agent_handoffs(chat: Optional[str] = None, state: Optional[str] = None, origin: Optional[str] = None,
                              limit: int = agent_handoffs.LIST_MAX):
    """기록 목록(새것부터) — `chat` 은 출처 대화, `origin` 은 출처의 종류(`chat` · `run` — Inbox 가 run 이 청한 것을 읽는다, D568), `state` 는 쉼표로 여럿.
    기한이 지난 대기 기록은 읽으면서 `expired` 로 닫힌다."""
    states = [s.strip() for s in state.split(",") if s.strip()] if isinstance(state, str) else None
    rows = await _thread(agent_handoffs.list_handoffs, chat_id=chat, states=states, origin_kind=origin, limit=limit)
    return {"handoffs": [agent_handoffs.view(row) for row in rows]}


@router.get("/agent-handoffs/{handoff_id}")
async def get_agent_handoff(handoff_id: str):
    doc = await _thread(agent_handoffs.get, handoff_id)
    if doc is None:
        raise HTTPException(404, agent_handoffs.NOT_FOUND)
    return agent_handoffs.view(doc)


@router.post("/agent-handoffs/{handoff_id}/approve")
async def approve_agent_handoff(handoff_id: str, request: Request, body: Any = Body(None),
                                session: str = Depends(require_session)):
    """사람의 Approve — 브라우저 세션만(승인 정책과 상관없이). 본문의 `cwd`(선택)는 사람이 카드에서 고른 작업 폴더이고 `null` 이면 스크래치다.
    성공하면 `{handoff, terminal}` — 화면은 `terminal.id` 에 붙는 터미널 칸을 Chat 옆에 연다. 띄우기가 실패하면 기록은 `failed`(다시 누를 수 있다)이고 409 다."""
    fields = {} if body is None else body
    if not isinstance(fields, dict) or set(fields) - _APPROVE_FIELDS:
        raise HTTPException(400, "Approve takes only cwd, cols and rows")
    if request.query_params.getlist("connection"):
        raise HTTPException(400, "A handoff opens a person's terminal, not a connection's")
    from backend.terminal import session as term

    cols = _size(fields.get("cols"), term.DEFAULT_COLS, "cols")
    rows = _size(fields.get("rows"), term.DEFAULT_ROWS, "rows")
    doc = await _thread(agent_handoffs.get, handoff_id)
    if doc is None:
        raise HTTPException(404, agent_handoffs.NOT_FOUND)
    if doc["state"] not in agent_handoffs.APPROVABLE:
        raise HTTPException(409, agent_handoffs.EXPIRED_TEXT if doc["state"] == agent_handoffs.EXPIRED else agent_handoffs.DECIDED)
    if agent_handoffs.surface_of(doc) == agent_handoffs.CHAT:
        # 옛 대화 옆 칸(D604)의 요청 - 그 칸은 Nabla 에 없다. 아무것도 띄우지 않고 기록은 대기로 남아 사람이 Cancel 한다
        raise HTTPException(409, agent_handoffs.SIDE_CHAT_GONE)
    bypass = doc.get("permission_mode") == agent_handoffs.BYPASS_MODE
    mode = doc.get("permission_mode") or agent_handoffs.DEFAULT_MODE
    # 상태 문 앞의 재검사 — 거절이면 아무것도 바뀌지 않는다
    problem = await _thread(agent_handoffs.launch_problem, doc["target"], mode)
    if problem:
        raise HTTPException(409, problem)
    cwd = await _thread(agent_handoffs.resolve_cwd, fields["cwd"] if "cwd" in fields else doc.get("cwd"))
    prompt = await _thread(agent_handoffs.kickoff_prompt, doc["target"], doc["task"], doc.get("origin"))
    problem = await _thread(agent_handoffs.prompt_problem, doc["target"], prompt, bypass=bypass, cwd=cwd)
    if problem:
        raise HTTPException(409, problem)
    started = await _thread(agent_handoffs.begin_start, handoff_id, session=session, cwd=cwd)
    attempt = started["attempt"]          # 이 승인의 시작 시도 — 결과는 이 id 로만 적힌다(늦게 끝난 옛 시도가 새 시도를 덮지 않게)
    from backend.terminal import api as terminal_api
    from backend.terminal import registry as term_registry

    # 띄우는 문은 정의를 스스로 다시 읽는다 — 그래서 러너의 판정(실행 거절 · 권한 상한)을 그 문이 **실행에 쓸 바로 그 정의**와 행에, 띄우기 전에
    # 건다(`admission` 갈고리). 상태 문의 잠금을 기다리는 사이 정의가 바뀌었으면 거기서 막히고 그 시도는 `failed`(`target_changed`)다
    refused: dict[str, str] = {}
    gate = agent_handoffs.admission(mode)

    def admit(definition: dict[str, Any], row: dict[str, Any]) -> Optional[str]:
        problem = gate(definition, row)
        if problem:
            refused["why"] = problem
        return problem

    try:
        info = await terminal_api.launch_terminal(request, {"agent_id": started["target"], "prompt": prompt, "cwd": cwd,
                                                            "yolo": bypass, "cols": cols, "rows": rows}, admit=admit)
    except HTTPException as exc:
        if refused:
            await _record_failure(handoff_id, attempt, "target_changed", refused["why"])
            raise HTTPException(409, refused["why"]) from None
        await _record_failure(handoff_id, attempt, f"http_{exc.status_code}", str(exc.detail))
        raise HTTPException(409, f"The agent could not start: {exc.detail}") from None
    except Exception as exc:  # noqa: BLE001 — 띄우는 문의 어떤 실패도 기록을 `starting` 에 남기지 않는다
        await _record_failure(handoff_id, attempt, type(exc).__name__, "The agent could not start")
        raise HTTPException(409, "The agent could not start") from None
    try:
        done = await _thread(agent_handoffs.finish_start, handoff_id, attempt=attempt, terminal_id=info["id"])
    except BaseException:
        # 기록에 남기지 못한 에이전트는 띄운 채 두지 않는다 — 주인 없는 터미널이 된다. 거절(409)뿐 아니라 디스크 오류 · 취소도 같다
        term_registry.close(info["id"])
        raise
    return {"handoff": agent_handoffs.view(done), "terminal": {key: info.get(key) for key in _TERMINAL_FIELDS}}


@router.post("/agent-handoffs/{handoff_id}/cancel")
async def cancel_agent_handoff(handoff_id: str, body: Any = Body(None), proof: dict = Depends(require_human)):
    """사람의 Cancel — 좁히는 동작이라 `require_human`. 본문의 `note`(선택)는 사람이 쓴 글이고 글로만 그린다."""
    if body is not None and (not isinstance(body, dict) or set(body) - {"note"}):
        raise HTTPException(400, "Cancel takes only a note")
    note = body.get("note", "") if isinstance(body, dict) else ""
    doc = await _thread(agent_handoffs.cancel, handoff_id, by=proof, note=note)
    return agent_handoffs.view(doc)
