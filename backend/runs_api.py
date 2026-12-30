"""실행 라우트 — run 생성·조회·제어·재개·스트림, 대화 보관함 읽기 · 지우기, 앱 설정, 사용량.

`backend/main.py` 에서 갈라져 나왔다(감사 리팩터링 1). 라우트가 `RunManager` 를 닫아 쥐므로 `make_router(manager)`
팩토리다(`node_chat.make_router` 와 같은 꼴). 계열이 섞여 있는 것(`/usage`·채팅 세션·`/settings` 가 run 라우트
사이에 있다)은 **등록 순서를 보존**하려는 것이다 — 순서는 `tests/surface/route_order.golden.json` 이 잠그고, 옮기려면
골든을 의도적으로 갱신한다. 실행 준비는 `_prepare_structure` → `_launch` 한 줄기다(감사 S-7).

Nabla 의 채팅 턴 입구와 대화 문서의 통째 저장은 D651 3단계에 걷었다 — 사람의 대화는 채팅 엔진의 스레드이고,
봇 대화 · 공유 세션 · 위임 Task 의 Nabla 몫은 노드 하나 run(`RunRequest.agent`)이다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Optional, TYPE_CHECKING, Union

import anyio
from fastapi import Depends, APIRouter, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool

from backend.api_auth import own_device, require_human

from backend import gates as gate_files
from backend import audit, design_assistant, http_guard, roster, safepath, sessions, storage, usage, usage_api_cost
from backend import chat_swarms  # 대화에서 시작한 스웜(D808)을 이어 하면 그 대화가 새 run 을 따라간다
from backend import swarm
from backend import run_asks, run_record, task_board
from backend import usage_summary  # Usage 화면의 한 벌(D671)
from backend.swarm_api import SwarmChoice, SwarmExpert, engines_of
from backend.executor.adapters import build_adapter
from backend.http_guard import ALLOWED_ORIGINS
from backend.run_manager import (ResumeBusy, RunManager, TooManyRuns, WorkspaceBusy, _disk_live_runs, _run_is_done,
                                 read_event_log_page, run_dir_of)

if TYPE_CHECKING:
    from backend.executor.team_runner import TeamRunner

_log = logging.getLogger("nabla.runs_api")

# 게이트 전문 응답의 상한(바이트) — 넘치면 앞부분만 싣고 `truncated` 를 세운다(V2-F-1)
GATE_TEXT_CAP = 2 * 1024 * 1024
# 봇 대화(D587)의 지우기 거절 - 사람에게 보이는 영어 문장이다
OPERATED_BUSY = "This chat still has an instruction running or waiting. Stop the chat first, then delete it."


# ⚠️ 요청 모델은 반드시 **모듈 레벨**에 둘 것. 이 파일은 `from __future__ import annotations`
# 라 애노테이션이 문자열이고, FastAPI 는 그것을 모듈 globals 로 해석한다 — 라우트 등록 함수
# 안에 정의하면 이름을 못 찾아 본문 모델이 아니라 **쿼리 파라미터**로 오인하고 422 를 던진다.
class AgentRunSpec(BaseModel):
    """노드 하나 run(D651 3단계)의 에이전트 — 로스터 에이전트 하나를 즉석 solo 구조(`_agent_solo_structure`)로 돌린다(`RunRequest.agent`).

    칸은 모두 **노드**의 것이고 준 것만 노드에 적는다(비우면 에이전트의 자기 설정, S8). run 의 칸 — 권한(`permission` · `plan`) · 작업 폴더 · run 의 네트워크
    선택 · `source` · `mode` — 은 `RunRequest` 에 있다. 모르는 칸은 버리지 않고 422 다: 권한을 여기에 실은 요청이 조용히 run 의 기본(full)으로 돌거나, 채팅 턴만의
    칸(Approve everything · `/` 명령 · 재개 자리)이 아무 일도 하지 않은 채 받아들여지면 안 된다. 프로세스 안 호출자만 주는 값(`origin` · 대화 id …)은 여기에도 없다.
    """
    model_config = ConfigDict(extra="forbid")

    id: str                                          # registry/roster/<id>.json — 없으면 404
    role_prompt: Optional[str] = None                # Build 노드의 역할(S11) — 없으면 영어 최소 지시
    role_file: Optional[str] = None                  # registry 안의 역할 파일 — 밖을 가리키면 준비(검증)가 400
    harness_mode: Optional[str] = None               # isolated | inherit(D111) — 봇 대화 · 공유 세션은 isolated 다(불변식 7)
    transport: Optional[str] = None                  # headless | pty — 그 밖은 headless
    model: Optional[dict[str, Any]] = None           # `{id, submodel}` — 비우면 에이전트의 자기 설정(S8)
    effort: Optional[str] = None                     # 그 노드가 실제로 도는 모델이 받는 값이어야 한다(400). 공백뿐이면 고르지 않은 것이다
    network: Optional[StrictBool] = None             # 노드의 네트워크 요청(D402) — 참=허용 · 거짓=차단, 엄격한 불린(D406)
    mcp: list[str] = []                              # 노드에 켤 MCP 서버 id(D63) — 등록 안 된 id 는 400, 빈 배열=아무것도 켜지 않는다
    # 참이면 run 의 권한(없으면 에이전트의 자기 설정 칸)을 그 에이전트가 벤더 장치로 걸 수 있어야 시작한다(D520, `chat_permissions.enforce` · `enforce_own`).
    # 고른 칸은 run 기록의 `chat_permission` 이 되어 재개가 다시 잰다. 엄격한 불린
    strict_permission: StrictBool = False
    dynamic_workflow: Optional[Any] = None           # 동적 워크플로 on/off('off' 포함) — 노드에 적는다
    fanout_limits: Optional[dict[str, int]] = None   # `{max_concurrent, max_depth}` — 1 이상의 정수만 노드에 적는다
    resume_token: Optional[str] = None               # 앞 run 의 재개 열쇠(S11) — 노드가 에이전트 자기 세션으로 잇는다


class SwarmRunSpec(BaseModel):
    """즉석 스웜(D765) — 저장한 팀 없이 이 PC 의 에이전트들에게 큰 일 하나를 나눠 맡긴다(`RunRequest.swarm`).

    빈 칸은 엔진의 기본이다(`backend.swarm.DEFAULTS`). 범위 · 열거는 팀 문서의 `swarm` 칸과 같은 스키마가 잰다(400). run 의 칸 — 권한 · 작업 폴더 · 네트워크 · 첨부 —
    은 `RunRequest` 에 있다. 모르는 칸은 버리지 않고 422 다: 뜻을 오해한 요청이 수십 개를 띄우고 나서야 드러나면 안 된다.
    """
    model_config = ConfigDict(extra="forbid")

    agents: list[str] = []                           # 로스터 에이전트 id — 비우면 지금 일할 수 있는 모두(`GET /api/swarm/workers` 의 default)
    coordinator: Optional[str] = None                # 나누고 합칠 에이전트 — 비우면 고른 것 가운데서 정한다
    items: Optional[list[Union[str, dict[str, Any]]]] = None      # 조각을 직접 준다(지도 모드) — 계획 호출이 없다
    max_workers: Optional[StrictInt] = None          # 한꺼번에 도는 수의 상한 — 비우면 이 컴퓨터와 계정의 여유가 정한다(D850)
    max_items: Optional[StrictInt] = None            # 조각의 상한 — 비우면 함께 도는 수를 보고 정한다. 쓴 만큼 내는 계정이 섞였으면 넓히지 않는다(D852)
    rounds: Optional[StrictInt] = None
    attempts: Optional[StrictInt] = None
    depth: Optional[StrictInt] = None                # 일꾼이 제 조각을 몇 번까지 다시 나눌 수 있는가(D852) — 0 이면 나누지 않는다
    check: Optional[str] = None                      # none | peer
    merge: Optional[str] = None                      # synthesize | collect
    hedge: Optional[StrictBool] = None
    models: Optional[Literal["fit", "own"]] = None   # 자리마다의 모델 · 강도 — 비우면 일에 맞춘다(D803). own 은 에이전트마다 제 모델
    chosen: list[SwarmChoice] = []                   # 사람이 이 스웜에만 정한 모델 · 강도 — 그 에이전트는 이것으로 돈다
    done: Optional[list[str]] = None                 # 끝났다고 볼 조건들(D808) — 적으면 합친 답을 다른 모델이 이 조건으로 확인하고 모자란 것을 다시 나눈다
    experts: list[SwarmExpert] = []                  # 이번 실행에만 서는 전문 일꾼들(D808) — 저장하지 않는다
    tools: Optional[list[str]] = None                # 모두가 쓸, Studio 에 저장한 코드 도구의 id(D805)
    title: Optional[str] = None                      # Runs 에 보일 이름 — 비우면 스웜이다


class RunRequest(BaseModel):
    query: str
    structure_id: Optional[str] = None
    structure: Optional[dict[str, Any]] = None
    mode: str = "manual"
    attachments: list[str] = []
    workspace: Optional[str] = None       # 공유 작업 폴더 경로(D16) — git repo 필수
    workspace_branch: bool = True         # 자동 브랜치 nabla/run_<id> 생성
    # 단일 모델 모드(D27) — structure 없이 모델 하나로 즉석 solo 실행 (웹 챗 '모델' 모드)
    model_id: Optional[str] = None
    submodel: Optional[str] = None        # model_id 와 함께만 의미
    effort: Optional[str] = None          # 모델별 지원 값(registry efforts) — 미지원이면 400
    source: Optional[str] = None          # 'chat' = 채팅 턴에서 시작(재개가 승계)
    plan: bool = False                    # 계획 모드(D28) — 파일 수정·실행 없이 계획만
    # 실행 권한(D80) — 'full'|'edits'|'plan'|'research'(조사 모드, D400). 주면 이게 이기고, 없으면 위 plan 에서, 그것도 없으면 팀의 policy.permission(D401)에서 유도한다.
    permission: Optional[str] = None
    # run 을 시작하는 쪽의 네트워크 선택(D402) — 참=허용 · 거짓=차단, 없으면 팀의 policy.network. 노드가 `network` 를 적은 노드는 그 값이 이긴다
    network: Optional[StrictBool] = None      # 엄격한 불린 — "yes"·1 같은 값을 허용으로 읽지 않는다(D406)
    mcp: list[str] = []                   # 이 턴에 켤 MCP 서버 id(D63) — registry/mcp.json. 빈 배열=툴 없음
    dynamic_workflow: Any = False         # 동적 워크플로 on/off('off' 포함) — 강도와 독립인 모델만(kimi swarm·grok best-of-n)
    # 노드 하나 run(D651 3단계) — structure · structure_id · model_id 대신 로스터 에이전트 하나를 돌린다(`AgentRunSpec`). 모드를 고르지 않으면 `chat` 이다
    agent: Optional[AgentRunSpec] = None
    # 즉석 스웜(D765) — structure · structure_id · model_id · agent 대신 이 PC 의 에이전트들로 스웜을 지어 돌린다(`SwarmRunSpec`)
    swarm: Optional[SwarmRunSpec] = None


def _agent_request_problem(req: RunRequest) -> Optional[str]:
    """노드 하나 run(`agent`)과 함께 오면 안 되는 칸 — 맞으면 None, 아니면 400 문구. 구조를 고르는 칸은 다른 종류의 run 이고, 모델 · 강도 · 동적 워크플로 ·
    MCP 는 노드의 칸이라 `agent` 안에 싣는다(두 자리에 두면 어느 것이 이기는지 모르는 채 돈다). 첨부는 받지 않는다 — 그 상대가 읽을 수 있는가(D585)를
    재는 문은 채팅 턴의 것이었다."""
    if req.structure is not None or req.structure_id or req.model_id or req.swarm is not None:
        return "Send agent on its own, without structure, structure_id, model_id or swarm."
    if (req.submodel or "").strip() or (req.effort or "").strip() or req.dynamic_workflow not in (False, None) or req.mcp:
        return "Put model, effort, dynamic_workflow and mcp inside agent."
    if req.attachments:
        return "An agent run can't carry attachments."
    return None


def _swarm_request_problem(req: RunRequest) -> Optional[str]:
    """즉석 스웜과 함께 오면 안 되는 칸 — 맞으면 None, 아니면 400 문구. 모델 · 강도는 자리마다 다르므로 run 의 칸이 아니다."""
    if req.structure is not None or req.structure_id or req.model_id:
        return "Send swarm on its own, without structure, structure_id or model_id."
    if (req.submodel or "").strip() or (req.effort or "").strip() or req.dynamic_workflow not in (False, None):
        return "Each agent in a swarm has its own model and effort — leave submodel, effort and dynamic_workflow out."
    return None


class RatingRequest(BaseModel):
    rating: Optional[int] = None
    comment: Optional[str] = None


class HumanAnswer(BaseModel):
    """human 노드·엣지 게이트·에스컬레이션 게이트 승인·반려 본문(D108) — `text` 가 답·방향 지시·사유가 된다."""
    text: Optional[str] = None
    # 답하는 질문의 id(`approval_required` 의 `ask_id`, D575). 없으면 그 노드에 지금 걸린 질문의 답이다(옛 클라이언트와 CLI).
    ask_id: Optional[str] = None
    # 에스컬레이션 게이트 선택지(선택): approve 에서는 "resume" | "redirect", reject 에서는 "stop".
    action: Optional[str] = None


_RESUME_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


class ResumeRequest(BaseModel):
    """체크포인트 재개 요청(UI-2) — 같은 재개 의도의 재전송을 한 실행으로 모으고 서로 다른 재개 의도를 추적한다."""
    model_config = ConfigDict(extra="forbid")

    request_id: Optional[str] = None


def _validate_resume_request_id(value: Any) -> str:
    if not isinstance(value, str) or not _RESUME_REQUEST_ID_RE.fullmatch(value):
        raise HTTPException(400, "request_id must be 1-128 safe identifier characters")
    return value


def _resolve_resume_request_id(body: Optional[ResumeRequest], header: Optional[str]) -> Optional[str]:
    body_id: Optional[str] = None
    if body is not None and body.request_id is not None:
        body_id = _validate_resume_request_id(body.request_id)
    header_id: Optional[str] = None
    if header is not None:
        header_id = _validate_resume_request_id(header.strip())
    if body_id is not None and header_id is not None and body_id != header_id:
        raise HTTPException(400, "Idempotency-Key header does not match request_id")
    return body_id if body_id is not None else header_id


@dataclass(frozen=True)
class Launchers:
    """run 을 시작·정지하는 서버 배관 — 라우트(`/runs` · `/runs/{id}/stop` · `/runs/{id}/resume`)의 몸 그대로다.

    위임 Task(`backend/tasks_api.py`)가 이것을 `RunManager.launchers` 로 받아 부른다. 실행 경로를 두 벌로 두지 않으려는 문이다 —
    `origin`(Task 의 출처)과 `max_permission`(그 Task 를 허락한 연결의 권한 상한)은 요청 모델에 없는 키워드라 일반 요청 본문으로는 들어오지
    못한다. 노드 하나 run(D651 3단계)의 `session_id` · `question` · `run_branch` 도 같다(봇 대화 · 공유 세션이 준다). 실패는 라우트와 같은 HTTPException 이다.
    Nabla 의 채팅 턴 문은 D651 3단계에 걷었다 — 에이전트 하나를 맡기는 길은 `team_run` 의 `RunRequest.agent` 다.
    """
    # start_run(req: RunRequest, *, origin=None, max_permission=None, session_id=None, question=None, run_branch=True, about=None, recheck=None) — `req.agent` 면 노드 하나 run(D651 3단계)
    team_run: Callable[..., Awaitable[dict[str, Any]]]
    stop: Callable[[str], dict[str, Any]]                    # stop_run_by_id(run_id) — 루프 스레드에서 부른다
    # resume_existing(run_id, *, origin=None, recheck=None) — 위임 Task 의 재시도(TB5, D627). 기본값이 있는 것은 이것을 모르는 시험의 가짜 배관이 깨지지 않게
    resume: Optional[Callable[..., Awaitable[dict[str, Any]]]] = None


STATES_SHOWN = 200         # `/runs/active` 가 run 하나에서 전부 싣는 노드의 수
STREAM_ROWS = 500          # 스트림이 한 번에 보내는 사건의 상한 — 한 프레임을 짓고 압축하는 동안 루프가 멈춘다
STREAM_GAP_S = 0.05        # 모아 받는 화면에 프레임을 보내는 가장 잦은 간격. 화면도 이만큼 모아서 싣는다(`lib/useRun.js`)


def _run_detail(doc: dict[str, Any]) -> dict[str, Any]:
    """호스트 내부 경로는 HTTP 응답에서만 뺀다. CLI 소비자와 디스크 기록은 그대로 둔다. 실패한 run 에는 까닭 한 줄(`failure`)이 붙는다."""
    out = {key: value for key, value in doc.items() if key not in ("run_dir", "events_file")}
    if doc.get("status") in task_board.FAILED_RUN:
        out["failure"] = task_board.why_failed(doc)
    return out


def _answer(doc: dict[str, Any]) -> Any:
    """run 하나의 기록이나 작업 기록의 응답. 긴 목록이 든 것은 여기서 글로 옮긴다 — 부르는 쪽이 스레드에서 부른다. 이벤트 루프에 맡기면 십몇 MB 를 다 옮길 때까지 다른 요청이 멈춘다(D851)."""
    return Response(run_record.dumps(doc).encode("utf-8"), media_type="application/json") if run_record.large(doc) else doc


def _req_permission(req: Any, struct: Optional[dict[str, Any]] = None) -> str:
    """요청 → 실행 권한(D80). `permission` 이 정본이고 없으면 `plan` 불린에서 유도한다.

    두 채널을 두는 이유: 웹 프런트는 아직 `plan: bool` 만 보낸다. 그쪽을 먼저 깨지 않고
    3단 축을 열어 두려면 유도 경로가 필요하다. 모르는 값은 **조용히 넘기지 않고 400** —
    권한은 조용히 완화되면 안 되고, 오타가 `full`(전부 허용)로 떨어지면 그게 정확히 그 사고다.
    둘 다 없을 때의 기본은 팀의 `policy.permission`(D401 — `struct` 를 주면), 그것도 없으면 full 이다. 조사 모드(`research`, D400)도 같은 길이다.
    """
    from backend import permissions

    try:
        return permissions.from_request(getattr(req, "permission", None), bool(getattr(req, "plan", False)),
                                        default=permissions.of_policy(struct))
    except permissions.UnknownPermission as e:
        raise HTTPException(400, str(e))


def _resolve_attachments(paths: list[str]) -> list[Path]:
    """업로드 상대경로 → 실경로. uploads 디렉토리 밖(경로 탈출)은 거부."""
    updir = storage.uploads_dir().resolve()
    out: list[Path] = []
    for rel in paths or []:
        if safepath.network_path(rel):          # 풀기 전에 - 풀기만 해도 Windows 가 그 서버에 로그인을 보낸다(D438)
            raise HTTPException(400, "An attachment must be a file uploaded to this computer")
        # 업로드 API 가 내준 uploads/<파일명> 만 연다. 링크나 다른 폴더는 따라가지 않는다.
        parts = Path(rel).parts
        p = safepath.child_entry(updir, parts[1]) if len(parts) == 2 and parts[0] == "uploads" else None
        if p is None or p.is_symlink() or not safepath.inside(updir, p):
            raise HTTPException(400, f"Invalid attachment path: {rel}")
        if not p.is_file():
            raise HTTPException(400, f"Attachment not found: {rel}")
        out.append(p)
    return out


def _agent_solo_structure(agent_id: str, doc: dict[str, Any], *,
                          mcp: Optional[list[str]] = None,
                          permission: Optional[str] = None,
                          role_prompt: Optional[str] = None,
                          role_file: Optional[str] = None,
                          harness_mode: Optional[str] = None,
                          resume: bool = False,
                          model: Optional[dict[str, Any]] = None,
                          effort: Optional[str] = None,
                          transport: Optional[str] = None,
                          dynamic_workflow: Optional[Any] = None,
                          fanout_limits: Optional[dict[str, int]] = None,
                          network: Optional[bool] = None) -> dict[str, Any]:
    """로스터 에이전트 하나와 직접 대화하는 즉석 solo 구조(D108).

    노드는 `agent_ref` 한 줄이고 모델·성향·하네스는 평탄화(`composite.flatten_structure`)가
    로스터 manifest 에서 얹는다 — 실행기가 보는 것은 언제나 해소된 agent 원시형이다(D95).
    저장되지 않는다(휘발성). meta.id 는 `_SID_RE` 를 지켜야 검증을 통과한다.
    """
    from backend.single import AGENT_ROLE_PROMPT

    name = str(doc.get("name") or agent_id)
    safe = re.sub(r"[^A-Za-z0-9가-힣_\-.]", "-", agent_id)[:60] or "agent"
    node: dict[str, Any] = {
        "id": "agent",
        "agent_ref": agent_id,
        # 기본 지시는 영어 최소 문구다 — run 기록의 Current task 로 화면에 보인다. 답의 형식은 실행기의 출력 계약이 붙인다
        "role_prompt": AGENT_ROLE_PROMPT,
        "skills": [],
        "rubric": None,
        "output_contract": "prose",
        # memory 는 적지 않는다(S13) — 러너의 기본(`_session_enabled`: 명시적 stateless 만 끈다)이 첫 턴부터 세션을 켜야 API 에이전트가
        # 기억 파일 토큰을 레코드에 남기고 Chat 의 둘째 턴이 그것을 `resume_token` 으로 심는다. 옛 값 "stateless" 는 첫 턴을 토큰 없이 끝냈다
        # (S13 관측 (b) 첫 회차가 잡았다). 재개(`resume`)면 아래에서 명시적 session.
        "timeout_seconds": None,
        # Chat 은 텍스트 대화이지 pane 이 아니다(S9 design §10) — 상속 데스크탑 에이전트의 기본이 pty 가 된 뒤에도
        # 즉석 solo 노드는 headless 를 명시한다. S11 이 에이전트 자기 세션으로 잇는 것도 headless resume 이다.
        "transport": transport if transport in ("headless", "pty") else "headless",
    }
    if mcp:
        node["mcp"] = list(mcp)
    if permission:
        # 요청이 **명시**한 권한만 노드에 적는다(D111). 안 적으면 상속 에이전트는 `_node_permission` 의 기본
        # `edits` 로 돈다 — 화면이 아무것도 안 골랐는데 개인 MCP·훅이 승인 없이 도는 조합이 되면 안 된다.
        node["permission"] = permission
    if isinstance(network, bool):
        # 노드가 **명시**한 네트워크 요청만 적는다(D402) - 거짓(차단)도 요청이다. 안 적으면 조사 모드가 아닌 권한은 벤더의 종전 동작이다
        node["network"] = network
    # 노드의 역할·모델·하네스 모드(S11) — Build 의 노드가 가진 것을 그대로 싣는다. 준 것만 적는다(비우면 자기 설정, S8).
    if role_prompt:
        node["role_prompt"] = role_prompt
    if role_file:
        node["role_file"] = role_file
    if harness_mode:
        node["harness_mode"] = harness_mode
    if isinstance(model, dict) and model.get("id"):
        node["model"] = {k: v for k, v in model.items() if k in ("id", "submodel") and v}
    if effort:
        node["effort"] = effort
    if dynamic_workflow in (True, False, "on", "default", "off"):
        node["dynamic_workflow"] = dynamic_workflow
    if isinstance(fanout_limits, dict):
        clean_limits = {
            k: int(v)
            for k, v in fanout_limits.items()
            if k in ("max_concurrent", "max_depth") and isinstance(v, int) and not isinstance(v, bool) and v >= 1
        }
        if clean_limits:
            node["fanout_limits"] = clean_limits
    if resume:
        # 앞 턴의 토큰을 심는다(S11) — `memory: session` 이라야 러너가 use_session 으로 보내고 어댑터가 `--resume` 계열을 붙인다.
        # 재개를 못 하는 어댑터면 `session_downgrade` 경고와 함께 새 대화다(프런트는 그 run 의 레코드에 토큰이 없어 withHistory 로 돌아간다).
        node["memory"] = "session"
        node["session_scope"] = "node"
    return {
        "meta": {
            "id": f"agent_{safe}",
            "name": f"Agent · {name}",
            "version": 1,
            "status": "verified",
            "task_tags": ["general"],
            "description": f"Direct chat with {name} (ephemeral, not saved)",
        },
        "graph": {"nodes": [node], "edges": [], "parallel_groups": [], "final_output": "agent"},
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 1,
                   "workspace": "optional"},
    }


def _solo_effort_problem(struct: dict[str, Any], effort: str, models: list[dict[str, Any]]) -> Optional[str]:
    """평탄화가 끝난 즉석 solo 노드가 `effort` 를 못 받으면 400 문구, 받으면 None.

    판정은 노드가 **실제로 도는 것** — 해소된 모델 id·submodel·하네스 모드(요청이 준 것, 없으면 로스터 기본)와 목록
    조회의 카탈로그 행(발견·동적 워크플로가 얹힌 것)으로 한다. 규칙은 `single.allowed_efforts` 한 벌이다. 카탈로그에 없는
    모델은 판정 근거가 없어 통과시킨다(그런 노드는 실행 준비·프리플라이트가 따로 다룬다). submodel 자체는 보지 않는다.
    """
    from backend.executor.adapters.isolation import harness_mode_of
    from backend.single import effort_problem

    graph = struct.get("graph") or {}
    nodes = [n for n in graph.get("nodes") or [] if isinstance(n, dict)]
    node = next((n for n in nodes if n.get("id") == graph.get("final_output")), nodes[0] if nodes else {})
    ref = node.get("model") if isinstance(node.get("model"), dict) else {}
    mid = ref.get("id")
    entry = next((m for m in models if isinstance(m, dict) and m.get("id") == mid), None) if mid else None
    if entry is None:
        return None
    tail = effort_problem(entry, effort, ref.get("submodel"), harness_mode=harness_mode_of(node))
    if not tail:
        return None
    return _retired_refusal(entry, mid, ref.get("submodel"), effort) or f"Model '{mid}' does not support effort '{effort}' ({tail})"


def _retired_refusal(entry: dict[str, Any], model_id: Any, submodel: Any, effort: Any) -> Optional[str]:
    """강도 문이 거절하려는 (서브모델, 강도)가 두 축으로 적힌 은퇴 모델이면 그 사유와 날짜로 답한다 — 아니면 None(강도 문구 그대로).

    이름에 강도가 든 벤더(Antigravity)의 은퇴한 모델을 두 축(`GPT-OSS 120B` + medium)으로 적으면 그 base 의 강도 목록이 비어 강도 문구가 먼저 나가고
    은퇴 사유가 사라졌다. 전체 표시명으로 적은 요청이 실행 전 검사에서 받는 것과 같은 사유(`availability.retired_reason`)를 낸다.
    은퇴 표에 그대로 있는 이름(`gpt-5.5`)은 여기서 다루지 않는다 — 그 이름은 제 강도 목록으로 판정하고 은퇴는 실행 전 검사가 막는다.
    모델이 모두 은퇴한 행은 다르다 - 어느 강도를 골라도 돌지 않으므로 이름을 적었든 비웠든 끝난 날로 답한다."""
    from backend.availability import ended_reason, retire_map, retired_reason, row_ended

    if row_ended(entry):
        return f"Model '{model_id}' is unavailable — blocked before run: {ended_reason(entry, submodel, effort)}"
    if not isinstance(submodel, str) or submodel in retire_map(entry):
        return None
    gone = retired_reason(entry, submodel, effort)
    return f"Model '{model_id}' is unavailable — blocked before run: {gone}" if gone else None


def _human_refusal(runner: TeamRunner, node: str, ask_id: Optional[str]) -> str:
    """러너가 받지 않은 승인 · 반려의 409 문구(D575). 화면의 승인 상자가 그대로 보인다.

    `resolve_human` 과 같은 동기 구간에서 불러야 거절한 그 상태를 설명한다.
    """
    question = runner.human_question(node)
    if question is None:
        return f"Node '{node}' is not waiting for input"
    stale = ask_id is not None and ask_id != question["ask_id"]
    if stale and node in runner.waiting_nodes():
        return f"That question to '{node}' was already answered"
    if not stale and question["decided"] is not None:
        return f"Node '{node}' was already answered ({question['decided']})"
    return f"Node '{node}' is not waiting for input"


async def active_runs(manager: RunManager, *, recover_orphans: bool = True) -> list[dict[str, Any]]:
    """이 PC 의 /runs/active 와 다른 컴퓨터의 Agent Hub 가 같은 실행과 하트비트를 읽는다."""
    runs = []
    pending = manager.approvals.pending()
    for rid, h in list(manager.handles.items()):
        if h.done.is_set():
            continue
        r = h.runner
        struct = (r.structure if r is not None else None) or {}
        meta = struct.get("meta") or {}
        by_node = {n["id"]: n["agent_ref"]
                   for n in ((struct.get("graph") or {}).get("nodes") or [])
                   if isinstance(n, dict) and n.get("agent_ref") and n.get("id")}
        # node_start ↔ node_end 짝 맞추기는 핸들의 증분 접기가 한다(새 이벤트만, 감사 S-16)
        active, done_count, says = h.activity.advance(h.events)
        # 스폰 · 스웜의 인스턴스(`<템플릿>#…`)는 그래프에 없다 — 그 템플릿의 에이전트가 일하는 것이다
        agent_of = {n: by_node.get(n) or by_node.get(str(n).split("#", 1)[0])
                    for n in [*by_node, *(a["node"] for a in active), *(s["node"] for s in says)]}
        graph_nodes = {n["id"]: n for n in ((struct.get("graph") or {}).get("nodes") or [])
                       if isinstance(n, dict) and isinstance(n.get("id"), str)}
        # 노드 상태(D108) — 러너의 `node_states` 가 정본. `node_state` 이벤트를 접은 것과 같다. 스웜은 조각마다 상태가 하나라 수천이 되고 이 답은 열린 화면마다
        # 3초에 한 번 읽는다 — 그때는 그래프의 노드와 사람을 기다리는 것만 싣는다. 조각마다의 상태는 지도(`/runs/{id}/swarm`)가 말한다(D851)
        states = getattr(r, "node_states", None) or {}
        waiting = [n for n, st in states.items() if st.get("state") == "waiting"]
        if len(states) > STATES_SHOWN:
            states = {n: states[n] for n in dict.fromkeys([*graph_nodes, *waiting]) if n in states}
        node_states = json.loads(json.dumps(states))
        # 사람을 기다리는 질문(TB4, D617) — Inbox 의 `Agents waiting for you` 가 이 칸으로 질문 · 인계를 보이고 기존 승인 라우트로 답한다
        asks = run_asks.open_asks(node_states, h.events, question=getattr(r, "human_question", None), nodes=graph_nodes)
        origin = getattr(r, "origin", None)
        chat_sid = getattr(r, "chat_session_id", None)
        runs.append({
            "run_id": rid,
            "structure_id": meta.get("id"),
            "structure_name": meta.get("name"),
            "mode": getattr(r, "mode", None),
            "query": (getattr(r, "query", "") or "")[:120],
            "calls": getattr(r, "call_count", 0),
            "elapsed": round(time.monotonic() - h.started_at, 1),
            "active_nodes": [{**a, "agent_id": agent_of.get(a["node"])} for a in active[:STATES_SHOWN]],
            "active_count": len(active),
            "busy_agents": sorted({a for a in (agent_of.get(x["node"]) for x in active) if a}),
            "agents": sorted(set(by_node.values())),
            "done_nodes": done_count,
            "total_nodes": len(((struct.get("graph") or {}).get("nodes")) or []),
            "says": [{"node": s["node"], "model": s["model"], "agent_id": agent_of.get(s["node"]),
                      "text": s["text"], "status": s["status"]} for s in says],
            "nodes": node_states,
            "waiting": waiting,
            # permission_required·permission_resolved와 같은 대기열 정본을 읽는다.
            "permissions": [a["id"] for a in pending if a.get("run_id") == rid],
            "asks": asks,
            # 지금 도는 스웜(D765)의 진척 — 조각이 몇 개 가운데 몇 개 끝났는가
            "swarms": [e.summary() for e in engines_of(h).values()],
            # 그 run 을 맡긴 기록 — 위임 Task(`origin.task_id`) · Chat 대화. Inbox 카드의 `Open in Tasks` 가 그 일의 상세로 간다
            "task_id": origin.get("task_id") if isinstance(origin, dict) and isinstance(origin.get("task_id"), str) else None,
            "chat_session_id": chat_sid if isinstance(chat_sid, str) else None,
        })
    scan = _disk_live_runs if recover_orphans else partial(_disk_live_runs, recover_orphans=False)
    runs.extend(await run_in_threadpool(scan, {r["run_id"] for r in runs}))
    return runs

def make_router(manager: RunManager) -> APIRouter:
    """run 라우트 · 대화 보관함 읽기. `manager` 는 앱 하나의 실행 관리자다(`app.state.manager`)."""
    router = APIRouter()

    # 실행 -----------------------------------------------------------
    def _known_mcp(ids: list[str]) -> list[str]:
        """요청이 고른 MCP 서버 id 검증(D63).

        등록 안 된 id 는 400 으로 막는다 — effort 를 supported_efforts 로 거르는 것과 같은
        계약이다. UI 노출 목록과 실행 게이트가 **같은 출처**(registry/mcp.json)를 봐야
        '픽커엔 뜨는데 실행하면 400' 류의 어긋남이 안 생긴다.
        """
        if not ids:
            return []
        from backend import optional_modules

        if not optional_modules.present("backend.mcp.registry"):
            # MCP 처리 코드가 없는 설치(공개판, D663)에는 고를 서버가 없다 - harness · agent_specs 와 같은 글
            raise HTTPException(400, "MCP servers are not available in this build of Nabla, so mcp must be empty")
        from backend.mcp import registry as mcp_registry

        known = {r["id"] for r in mcp_registry.list_servers(include_state=False) if r.get("id")}
        unknown = [i for i in ids if i not in known]
        if unknown:
            raise HTTPException(400, f"Unregistered MCP server: {', '.join(unknown)}")
        return list(dict.fromkeys(ids))          # 순서 유지 + 중복 제거

    def _apply_mcp(struct: dict[str, Any], ids: list[str]) -> None:
        """구조의 모든 노드에 MCP 선택을 얹는다(에이전트·팀 실행용).

        채팅 토글은 '이번 턴'의 축이라 노드 전체에 균일하게 적용한다. 노드별로 다르게 주고
        싶으면 구조 JSON 의 node.mcp 를 직접 쓰면 된다(그쪽이 더 세밀한 단일 출처).
        평탄화·검증이 **끝난 뒤** 얹는 이유: 평탄화가 하위 구조에서 새 노드를 만들어 내므로
        앞에서 얹으면 그 노드들이 빠진다. 값은 _known_mcp 로 이미 검증된 id 뿐이라 안전하다.
        """
        if not ids:
            return
        for node in (struct.get("graph") or {}).get("nodes") or []:
            if isinstance(node, dict) and not node.get("mcp"):
                node["mcp"] = list(ids)

    def _resolve_structure(req: RunRequest) -> dict[str, Any]:
        if req.structure is not None:
            return req.structure
        if req.structure_id:
            s = storage.get_structure(req.structure_id)
            if s is None:
                raise HTTPException(404, "Structure not found")
            return s
        if req.model_id:  # 단일 모델 모드(D27) — 즉석 solo 구조
            from backend.single import (dynamic_workflow_is_toggle, solo_structure,
                                        supported_efforts)

            entry = next((m for m in storage.list_models() if m["id"] == req.model_id), None)
            if entry is None:
                raise HTTPException(404, f"Model not found: {req.model_id}")
            effort = (req.effort or "").strip() or None
            submodel = (req.submodel or "").strip() or None
            if effort and effort not in supported_efforts(entry, submodel):
                # 은퇴한 모델을 두 축(base + 강도)으로 적은 요청은 강도 문구가 아니라 은퇴 사유 · 날짜로 답한다(`_retired_refusal`)
                raise HTTPException(
                    400, _retired_refusal(entry, req.model_id, submodel, effort)
                    or f"Model '{req.model_id}' does not support effort '{effort}'")
            # 토글형 동적 워크플로가 없는 모델에 켜 달라고 하면 조용히 무시하지 않고 400 —
            # effort 게이트와 같은 계약이다(안 되는 걸 된 것처럼 보이게 두지 않는다).
            if req.dynamic_workflow and not dynamic_workflow_is_toggle(entry):
                raise HTTPException(
                    400, f"Model '{req.model_id}' has no toggleable dynamic workflow")
            # agentic(CLI) 모델은 workspace 실업무 허용 — API 모델은 파일 조작 불가라 none
            return solo_structure(req.model_id, submodel, effort,
                                  allow_workspace=bool(entry.get("agentic")),
                                  mcp=_known_mcp(req.mcp),
                                  dynamic_workflow=req.dynamic_workflow)
        raise HTTPException(400, "structure, structure_id, model_id, agent or swarm required")

    def _preflight_models(struct: dict[str, Any], models: Optional[list[dict[str, Any]]] = None) -> list[str]:
        """실행 전 모델 가용성 검사(감사 수정 D21) — mock/커스텀 팩토리는 건너뜀. `models` 는 같은 요청이 이미 읽은 목록.
        돌려주는 것은 막지 않고 알릴 것이다: 스웜(D765)의 일꾼 가운데 지금 못 도는 이."""
        if manager._factory() is not build_adapter:
            return []
        from backend.availability import retirement_warnings_in, run_preflight

        models = storage.list_models() if models is None else models
        bad, notes = run_preflight(struct, models)
        if bad:
            raise HTTPException(400, "Unavailable models in structure — blocked before run: " + "; ".join(bad))
        # 곧 은퇴하는 모델은 막지 않고 journal 에만 남긴다(카탈로그 손볼 시간을 주려는 것)
        for w in retirement_warnings_in(struct, models):
            _log.warning("[availability] %s", w)
        return notes

    def _refuse_ended(struct: dict[str, Any], models: list[dict[str, Any]]) -> None:
        """은퇴한 모델을 부르게 될 노드만 프리플라이트와 같은 문장으로 먼저 거절한다 — mock/커스텀 팩토리는 건너뜀."""
        if manager._factory() is not build_adapter:
            return
        from backend.availability import ended_nodes

        if bad := ended_nodes(struct, models):
            raise HTTPException(400, "Unavailable models in structure — blocked before run: " + "; ".join(bad))

    def _swarm_structure(req: RunRequest, about: Optional[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        """즉석 스웜(D765)의 팀 문서와 고른 것(`swarm_launch.build`). 로스터 · 사용량 캐시를 읽으므로 스레드에서 부른다. `about` 은 무슨 일인지 읽을 글이고 없으면 `query` 다."""
        if not swarm.available():
            raise HTTPException(400, swarm.ABSENT)
        from backend import swarm_launch

        problem = _swarm_request_problem(req)
        if problem:
            raise HTTPException(400, problem)
        spec = req.swarm
        settings = spec.model_dump(exclude={"agents", "coordinator", "models", "chosen", "experts", "title"}, exclude_none=True)
        try:
            return swarm_launch.build(spec.agents, coordinator=spec.coordinator, settings=settings, check=manager._factory() is build_adapter, task=about or req.query,
                                      models=spec.models or swarm_launch.FIT, chosen=[c.model_dump() for c in spec.chosen], experts=[e.model_dump() for e in spec.experts],
                                      title=spec.title, permission=req.permission)
        except swarm_launch.Refused as exc:
            raise HTTPException(400, str(exc)) from None

    # ── 실행 준비 한 곳(감사 리팩터링 2) ─────────────────────────────
    # 새 run·노드 하나 run·재개가 같은 순서를 지난다: 검증(조직 조회 포함) → 평탄화 → 평탄 결과 재검증 → (MCP) → 프리플라이트 →
    # 첨부 → 작업 공간 확인 → **슬롯·작업 공간 예약** → git 브랜치 → 시작. 예전엔 셋이 각자 이 순서를 복제했고
    # (재개는 조직 조회 없이 검증, 채팅은 평탄화 먼저), 셋 다 브랜치를 먼저 만들고 나서 409·429 를 냈다(S-7).
    def _prepare_structure(struct: dict[str, Any], *, context: str = "", snapshot: bool = False) -> dict[str, Any]:
        """검증 → 평탄화 → 평탄 결과 재검증(`run_prep.prepare_structure`, CLI 와 같은 함수). `snapshot=True`(재개)는
        run.json 의 **이미 평탄한** 구조라 검증만 한다. 실패는 400(사유 문구는 분할 전 그대로)."""
        from backend import run_prep

        prep = run_prep.prepare_structure(struct, snapshot=snapshot)
        if not prep.ok:
            raise HTTPException(400, context + prep.detail())
        return prep.structure

    async def _launch(struct: dict[str, Any], query: str, mode: str, *, workspace_arg: Optional[str],
                      branch: bool = True, resume: bool = False, run_id: Optional[str] = None,
                      ws_error: str = "", models: Optional[list[dict[str, Any]]] = None,
                      resume_claim: Optional[Any] = None, recheck: Optional[Callable[[], None]] = None, **start_kw: Any) -> tuple[str, Optional[dict[str, Any]]]:
        """작업 공간 확인 → 슬롯·작업 공간 **예약** → git 브랜치 → 시작(S-7). 예약 뒤 실패하면 자리를 돌려준다.
        `models` 는 같은 요청이 이미 읽은 모델 목록(없으면 여기서 읽는다). Del 의 월간 한도(D581)를 쓰던 턴은 Nabla 의 채팅 턴과 함께 걷었다(D651 3단계).
        `recheck` 는 정말 시작하기 바로 앞에 부르고, 예외를 내면 시작하지 않는다 - 준비하는 몇 초 사이에 시작을 부탁한 컴퓨터의 승인이 거두어졌을 수 있다(D886)."""
        from backend.workspace import WorkspaceError, check_run_workspace, open_run_workspace, reservation_key

        run_id = run_id or uuid.uuid4().hex[:12]    # 브랜치 이름(nabla/run_<id>)에 필요해 여기서 확정
        # 시작 문(`app.state.run_admission` - 종량 비용 문, Nebula N1 design §6.8)의 확인 - 작업 공간 예약 · 브랜치 만들기 **앞**이다. 거절이면 슬롯도 브랜치도 남지 않는다.
        # 확인 결과는 `manager.start` 가 받아 예약과 문맥 만들기를 마친다(파일을 읽고 공식 상태를 물을 수 있어 스레드에서)
        admitted = None
        gate = getattr(manager.app.state, "run_admission", None)
        if gate is not None:
            if models is None:
                models = await asyncio.to_thread(storage.list_models)
            admitted = await asyncio.to_thread(
                gate, structure=struct, query=query, mode=mode, run_id=run_id, models=models, phase="check",
                adapter_factory=manager._factory(),
                **{k: start_kw.get(k) for k in ("source", "permission", "origin", "resume_from", "platform_agent", "chat_session_id")})
        try:
            ws_path = await asyncio.to_thread(check_run_workspace, struct, workspace_arg)
        except WorkspaceError as e:
            raise HTTPException(400, f"{ws_error}{e}")
        # 예약 키는 레포의 뿌리다 — 같은 레포의 하위 폴더도 같은 자리를 다툰다(2차 감사 V2-S-4). git 을 부르므로 스레드에서.
        ws_key = await asyncio.to_thread(reservation_key, ws_path) if ws_path is not None else None
        try:
            reservation = manager.reserve(ws_path, key=ws_key, resume_claim=resume_claim, paced=swarm.paces_itself(struct))
        except (WorkspaceBusy, ResumeBusy) as e:
            raise HTTPException(409, str(e))
        except TooManyRuns as e:
            raise HTTPException(429, str(e))
        try:
            ws_meta = await asyncio.to_thread(open_run_workspace, struct, ws_path, run_id, branch=branch, resume=resume)
            if models is None:
                models = await asyncio.to_thread(storage.list_models)
            if recheck is not None:
                recheck()
            manager.start(struct, query, mode, workspace=ws_path, workspace_meta=ws_meta, run_id=run_id,
                          reservation=reservation, models=models, admitted=admitted, **start_kw)
        except WorkspaceError as e:
            reservation.release()
            raise HTTPException(400, f"{ws_error}{e}")
        except BaseException:
            reservation.release()
            raise
        return run_id, ws_meta

    async def _start_agent_run(req: RunRequest, *, origin: Optional[dict[str, Any]], max_permission: Optional[str],
                               session_id: Optional[str], question: Optional[str], run_branch: bool) -> dict[str, Any]:
        """노드 하나 run(D651 3단계, `RunRequest.agent`) — Nabla 채팅 턴의 로스터 갈래가 하던 검사를 같은 순서로 지난다: 없는 에이전트 404,
        그 노드가 실제로 도는 모델이 못 받는 강도 400(`_solo_effort_problem` - 평탄화 뒤의 노드로 잰다), 엄격한 권한(`chat_permissions.enforce` · `enforce_own`),
        프리플라이트. 시작은 팀 run 과 같은 `_launch` 다 — 비용 문(`app.state.run_admission`)을 작업 공간 예약 앞에서 지나므로 새 모델 호출 입구가 아니다
        (입구 대장의 `run.create`). 첨부 · `/` 명령 · Del · 앞 대화 다시 싣기 · 재개 자리 · 메일은 싣지 않는다 — 채팅 턴만의 것이고, 앞 대화가 필요한 호출자
        (봇 대화 · 공유 세션)는 질문을 스스로 지어 `question` 과 함께 준다. 모델 목록은 한 번만 읽어 게이트 · 프리플라이트 · 시작이 같이 쓴다."""
        from backend import chat_permissions, chat_replay, repository_runtime

        spec = req.agent
        problem = _agent_request_problem(req)
        if problem:
            raise HTTPException(400, problem)
        if session_id is not None and not sessions.valid_sid(session_id):
            raise HTTPException(400, "Invalid session id")
        token = (spec.resume_token or "").strip() or None
        if token and spec.dynamic_workflow == "off":
            # 측정된 형태(dynamic_workflow off)로 이어 가려면 그 세션도 그 형태로 열렸어야 한다 — 증명하지 못하는 열쇠는 버리고 새 세션이다(채팅 턴과 같은 규칙)
            if not await asyncio.to_thread(sessions.can_resume_session, token, dynamic_workflow="off", agent_id=spec.id):
                token = None
        mcp_ids = _known_mcp(spec.mcp)
        permission = _req_permission(req)          # 모르는 값은 레포를 건드리기 전에 400
        try:
            doc = await asyncio.to_thread(roster.get_agent, spec.id)
        except (KeyError, ValueError, OSError):
            doc = None
        if doc is None:
            raise HTTPException(404, f"Agent not found: {spec.id}")
        effort = (spec.effort or "").strip() or None
        # 요청이 **명시**한 권한만 노드에 적는다(D111) — 안 적으면 상속 에이전트는 러너의 기본 edits 로 돈다
        struct = _agent_solo_structure(spec.id, doc, mcp=mcp_ids, permission=permission if req.permission else None,
                                       role_prompt=spec.role_prompt, role_file=spec.role_file, harness_mode=spec.harness_mode,
                                       resume=bool(token), model=spec.model, effort=effort, transport=spec.transport,
                                       dynamic_workflow=spec.dynamic_workflow, fanout_limits=spec.fanout_limits, network=spec.network)
        struct = await asyncio.to_thread(_prepare_structure, struct)
        # 게이트 · 프리플라이트 · 비용 문 · 시작이 같은 목록을 본다 — 여기서 한 번 읽는다
        models = await asyncio.to_thread(storage.list_models)
        _refuse_ended(struct, models)              # 권한 · 강도의 거절이 끝난 날을 가리지 않게 먼저 본다
        if max_permission is not None:
            # 위임 Task 의 상한 — 팀 run 과 같은 문이다(상한을 넘는 명시 · full 은 403, 안 적은 노드에 상한을 채운다)
            from backend import tasks

            nodes = [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
            try:
                tasks.check_team_nodes(nodes, max_permission)
            except tasks.TaskError as exc:
                raise HTTPException(exc.status, str(exc)) from None
            tasks.cap_team_nodes(nodes, max_permission)
        if effort and not (origin and spec.dynamic_workflow is not None):
            # 고른 강도는 노드가 실제로 도는 모델이 받는 값이어야 한다(요청의 model · 로스터 engine · 하네스 모드가 다 풀린 뒤). 위임 Task 가 동적 워크플로를
            # 고른 실행 설정을 실은 부름은 채팅 턴과 같이 재지 않는다
            problem = _solo_effort_problem(struct, effort, models)
            if problem:
                raise HTTPException(400, problem)
        ceiling = roster.permission_ceiling(doc)
        if spec.strict_permission and req.permission:
            # 고른 단을 실행할 노드로 다시 잰다(D520) — 못 걸면 400, 못 거는 폴백 후보는 뺀다. 재개 열쇠는 위의 검사를 지나 실제로 러너에 넘어갈 것만 남았다
            try:
                chat_permissions.enforce(struct, permission, ceiling=ceiling, models=models, resumed=bool(token))
            except chat_permissions.Refused as exc:
                raise HTTPException(400, f"Permission '{permission}' can't run on this agent: {exc}") from None
        own = bool(spec.strict_permission and not req.permission)
        if own:
            # 단을 싣지 않은 엄격한 run 은 에이전트의 자기 설정 칸이다 — 어떤 칸도 못 걸고 제한할 행동은 있으면 400 이고 run 이 없다
            try:
                chat_permissions.enforce_own(struct, ceiling=ceiling, models=models)
            except chat_permissions.Refused as exc:
                raise HTTPException(400, f"Agent's own settings can't run on this agent: {exc}") from None
        # 고른 칸을 run 기록에 남긴다(`chat_permission`) — 재개가 시작 때와 같은 판정을 다시 한다(`chat_permissions.recheck`)
        chat_mode = permission if spec.strict_permission and req.permission else "agent" if own else None
        await asyncio.to_thread(_preflight_models, struct, models)
        # 질문 앞머리의 앞 대화 글자 수(D535) — 재개 열쇠로 잇는 run 은 앞 대화를 싣지 않는다
        replay_chars = 0 if token else chat_replay.history_chars(req.query, question)
        # 모드를 고르지 않은 노드 하나 run 은 로스터 에이전트와의 직접 대화다(러너의 `chat` - 산출물 계약이 없다, 채팅 턴의 run 과 같은 모양)
        mode = req.mode if "mode" in req.model_fields_set else "chat"
        run_id, ws_meta = await _launch(struct, req.query, mode, workspace_arg=req.workspace,
                                        branch=req.workspace_branch and run_branch, models=models,
                                        source=req.source, permission=permission, network=req.network,
                                        **({"session_tokens": {"agent": token}} if token else {}),
                                        **({"chat_session_id": session_id} if session_id else {}),
                                        **({"replay_chars": replay_chars} if replay_chars else {}),
                                        **({"chat_permission": chat_mode} if chat_mode else {}),
                                        **({"origin": origin} if origin else {}))
        return {"run_id": run_id, "workspace": ws_meta, "warnings": repository_runtime.warnings_for(struct), "agent_id": spec.id}

    async def start_run(req: RunRequest, *, origin: Optional[dict[str, Any]] = None,
                        max_permission: Optional[str] = None, expected_version: Optional[str] = None,
                        sealed: Optional[Callable[[dict[str, Any]], bool]] = None,
                        session_id: Optional[str] = None, question: Optional[str] = None,
                        run_branch: bool = True, about: Optional[str] = None, recheck: Optional[Callable[[], None]] = None) -> dict[str, Any]:
        """`POST /api/runs` 의 몸 — 위임 Task 가 팀을 맡길 때도 이것을 부른다(`Launchers.team_run`).
        `origin` 은 요청 본문이 아니라 Task 경로만 준다(주면 run.json 의 `origin`). `max_permission`(그 Task 를 허락한 연결의 권한 상한)도
        같다 — 사람이 `POST /api/runs` 로 돌리는 팀은 상한이 없다. `expected_version`(사람이 승인한 팀의 판, 실행 요청만 - D472)도 키워드 전용이라 요청 본문으로는
        못 들어온다 - run 이 쓸 팀 문서를 **읽은 바로 그 객체**의 판을 재서 다르면 409 로 run 을 만들지 않는다. 준비(평탄화 · 재검증)가 그 객체를 쓰므로
        이 비교와 run 의 스냅숏 사이에 팀 파일을 다시 읽는 자리가 없다 - 승인과 시작 사이에 저장이 끼어들어도 도는 것은 승인한 판뿐이다. 평탄화는 중첩 팀의 파일을 읽으므로
        시작 승인(D551)은 `sealed` 를 더 준다 - 준비를 마친 평탄한 그래프가 사람이 승인한 그대로인지 재는 함수다. 이 뒤로 팀 파일을 읽는 자리가 없다. `about` 은 대화의 스웜(D808)이
        준다 - 폴더 안내를 붙이기 전의 목표라, 모델과 전문 도구가 카드에 보인 대로 정해진다. `recheck` 는 본인의 다른 컴퓨터가 누른 시작(D886)이 준다(`_launch`).

        `req.agent` 면 노드 하나 run(D651 3단계)이다(`_start_agent_run`). 그 run 만 받는 키워드가 셋 더 있고 역시 요청 본문으로는 못 들어온다 — `session_id`(대화 id:
        run 의 `chat_session_id` - 기억의 암묵 과제 · 대화 예산 · 승인 감사의 열쇠), `question`(앞 대화를 실은 질문에서 사람이 친 글 - `replay_chars`), `run_branch`
        (거짓이면 사용자 저장소에 run 브랜치를 만들지 않는다). 팀 문서를 지키는 `expected_version` · `sealed` 는 노드 하나 run 에 없고, 그 셋은 팀 run 에
        없다 - 조용히 버리지 않고 시작 전에 ValueError 다(프로세스 안 부르는 쪽의 잘못이다)."""
        if req.agent is not None:
            if expected_version is not None or sealed is not None or recheck is not None:
                raise ValueError("expected_version, sealed and recheck guard a team run; an agent run has none")
            return await _start_agent_run(req, origin=origin, max_permission=max_permission, session_id=session_id,
                                          question=question, run_branch=run_branch)
        if session_id is not None or question is not None or not run_branch:
            raise ValueError("session_id, question and run_branch belong to an agent run")
        picked: Optional[dict[str, Any]] = None
        if req.swarm is not None:
            struct, picked = await asyncio.to_thread(_swarm_structure, req, about)
        else:
            struct = await asyncio.to_thread(_resolve_structure, req)
        if expected_version is not None:
            from backend import repository_edit, tasks

            # 준비 **전** 문서로 잰다 - 소유 기록 · 요청이 판을 적을 때와 같은 입력(저장된 문서 그대로)이다. 준비한 문서는 늘 달라진다
            if repository_edit.version_of(struct) != expected_version:
                raise HTTPException(409, tasks.RUN_REQUEST_TEAM_CHANGED)
        struct = await asyncio.to_thread(_prepare_structure, struct)
        if sealed is not None:
            from backend import tasks

            # 권한 상한을 채우기 전의 그래프로 잰다 - 지문을 적을 때와 같은 입력이다(`task_cost.graph_for`)
            if not await asyncio.to_thread(sealed, struct.get("graph") or {}):
                raise HTTPException(409, tasks.RUN_REQUEST_TEAM_CHANGED)
        if max_permission is not None:
            # Task 의 팀은 연결이 허락한 권한 안에서만 돈다 — 준비된(평탄화한) 노드 가운데 권한을 안 적은 것에 상한을 적는다. 러너와 run.json 의
            # 스냅숏이 이 구조를 받고 팀 파일은 쓰지 않는다. 위임의 마지막 재확인(`recheck_connection`)과 이 시점 사이에 팀이 바뀐 틈도 여기서
            # 닫는다(`full` · 상한을 넘는 명시는 403)
            from backend import tasks

            nodes = [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
            try:
                tasks.check_team_nodes(nodes, max_permission)
            except tasks.TaskError as exc:
                raise HTTPException(exc.status, str(exc)) from None
            tasks.cap_team_nodes(nodes, max_permission)
        # MCP 는 검증·평탄화가 끝난 뒤에 얹는다(단일 모델 경로는 solo_structure 가 이미 넣었다)
        if req.mcp and not req.model_id:
            _apply_mcp(struct, _known_mcp(req.mcp))
        notes = await asyncio.to_thread(_preflight_models, struct)
        atts = _resolve_attachments(req.attachments)
        # 공유 워크스페이스(D16): policy 확인 → 검증 → 예약 → git 스냅샷/자동 브랜치
        run_id, ws_meta = await _launch(struct, req.query, req.mode, workspace_arg=req.workspace,
                                        branch=req.workspace_branch, attachments=atts, source=req.source,
                                        permission=_req_permission(req, struct), network=req.network, recheck=recheck,
                                        **({"origin": origin} if origin else {}))
        from backend import repository_runtime

        out = {"run_id": run_id, "workspace": ws_meta, "warnings": [*repository_runtime.warnings_for(struct), *notes]}
        if picked is not None:
            said = picked.pop("warnings")        # 누가 못 도는지는 로스터가 먼저 말했다 — 같은 까닭의 모델 문구를 겹쳐 싣지 않는다
            out.update(swarm=picked, warnings=[*repository_runtime.warnings_for(struct), *(said or notes)])
        return out

    @router.post("/runs")
    async def create_run(req: RunRequest):
        return await start_run(req)

    @router.get("/runs")
    def list_runs(limit: int = 100, offset: int = 0, structure_id: Optional[str] = None) -> Any:
        offset = max(0, offset)  # 음수 offset = 파이썬 음수 슬라이스로 엉뚱한 페이지
        total, rows = storage.list_runs_page(max(1, min(limit, 500)), offset, structure_id)
        return {"total": total, "runs": rows}

    @router.get("/runs/summary")
    def runs_summary():
        return storage.runs_summary()

    @router.get("/system/load")
    async def system_load_view():
        """이 PC 의 메모리 · CPU · GPU 와 지금 더 띄워도 되는 에이전트 수(D559) — 조정자가 동시 실행 수를 정할 근거다. 쓰는 것이 없고 프로세스를 띄우는 일은 `nvidia-smi` 하나뿐이다.
        run 수는 루프 위에서 읽고 재는 일만 스레드로 보낸다."""
        from backend import system_load
        from backend.terminal import registry as term_registry

        active, terminals = manager.active_count(), term_registry.stats()["alive"]
        doc = await asyncio.to_thread(system_load.current)
        # 거절 여부는 시작 문과 같은 판정이다 — 비상 스위치(`NABLA_LOAD_GATE=off`)나 낡은 표본이면 이 값이 critical 이어도 문은 열려 있다
        return {**doc, "nabla": {"runs": active, "terminals": terminals, "refuses_new_work": system_load.refusal() is not None}}

    @router.get("/runs/active")
    async def runs_active():
        """지금 도는 run 과 그 안에서 지금 도는 노드(D108, 옛 /agents/activity 의 후신).

        진행 중 run 은 run.json 이 **종료 시 1회** 쓰이므로 /api/runs(디스크 요약)에 안 잡힌다.
        메모리 핸들이 유일한 출처다. `{run_id}` 라우트보다 먼저 등록(고정 경로 우선).
        `busy_agents` 가 캔버스 working 표시의 정본이다 — 노드의 `agent_ref` 로 셈한다.
        """
        return {"runs": await active_runs(manager)}

    def _run_dir_of(run_id: str) -> Optional[Path]:
        return run_dir_of(manager.handles, run_id)

    @router.get("/runs/{run_id}/events")
    def run_events(run_id: str, since: int = 0, limit: int = 2000):
        """append-only 이벤트 로그(`events.ndjson`, D108)를 커서로 읽는다.

        `since` 는 줄 번호(0부터)이고 응답의 `next` 를 다음 호출의 `since` 로 넘기면 이어진다.
        `done` 은 실행 종료 여부이고 `has_more` 는 이 페이지 뒤에 완결 줄이 더 남았는지다(UI-1) — 끝난 run 도
        `has_more` 가 거짓이 될 때까지 이어 읽는다. `done` 을 파일 읽기 **앞**에서 재어 읽기 직후 종료되는 경합에서도
        끝 이벤트를 놓치지 않는다. WS 스트림과 달리 **끝난 run 도 읽힌다.**
        """
        d = _run_dir_of(run_id)
        if d is None:
            raise HTTPException(404, "Run not found")
        since = max(0, int(since))
        done = _run_is_done(run_id, d, manager.handles)
        try:
            events, nxt, has_more = read_event_log_page(d / "events.ndjson", since, max(1, min(int(limit), 20000)))
        except OSError:
            raise HTTPException(503, "Run events are temporarily unavailable.", headers={"Retry-After": "2"}) from None
        return {"run_id": run_id, "events": events, "next": nxt, "has_more": has_more, "done": done}

    @router.get("/runs/{run_id}/trace")
    def run_trace(run_id: str, node: Optional[str] = None):
        """run 하나의 작업 기록(D588) — 같은 `events.ndjson` 를 단계로 접은 것(`backend/turn_trace.py`). 도는 run 도 읽힌다(`live`).
        CLI `nabla trace <run_id> --json` 과 같은 함수 · 같은 JSON 이다."""
        from backend import turn_trace

        d = _run_dir_of(run_id)
        if d is None:
            raise HTTPException(404, "Run not found")
        trace = turn_trace.run_trace(run_id, folder=d, live=not _run_is_done(run_id, d, manager.handles), node=node,
                                     heard=run_record.heard(getattr(manager.handles.get(run_id), "runner", None), node=node))
        if trace is None:
            raise HTTPException(404, "Run not found")
        return _answer(trace)

    @router.get("/runs/{run_id}/texts/{folder}")
    def run_texts(run_id: str, folder: str, since: Optional[int] = None):
        """호출 하나가 받은 글과 낸 답의 전문 `{prompt, output}`(D851). 호출이 많은 run 의 기록은 답의 앞부분만 들고, 덜어 낸 것(`texts.cut`)과 전문이 있는 폴더(`texts.folder`)를 적는다.
        `since` 를 주면 그 호출이 흘린 말이다 — `{stream, done}`. 도는 호출은 그 줄부터이고(마지막에 받은 줄은 아직 자랄 수 있어 다시 청한다), 끝난 호출(`done`)은 늘 처음부터 전부다."""
        d = _run_dir_of(run_id)
        if since is not None and d is not None:
            live = run_record.heard(getattr(manager.handles.get(run_id), "runner", None), folder=folder).get(folder)
            return _answer({"stream": run_record.stream(d, folder) if live is None else live[max(0, since):], "done": live is None})
        got = run_record.texts(d, folder) if d is not None else None
        if got is None:
            raise HTTPException(404, "The full text of this call is not available")
        return got

    @router.get("/chat/sessions/{sid}/trace")
    def chat_session_trace(sid: str, limit: int = 20, before: Optional[int] = None):
        """Chat 대화 하나의 턴 목록과 턴마다의 요약(D588) — 대화 문서의 답 줄 `run_id` 를 따라간다(문서는 읽기만 한다). 펼칠 턴은 run 라우트로 읽는다."""
        from backend import turn_trace

        if not sessions.valid_sid(sid):
            raise HTTPException(400, "Invalid session id")
        if not 1 <= limit <= turn_trace.SESSION_LIMIT_MAX:
            raise HTTPException(400, f"limit must be between 1 and {turn_trace.SESSION_LIMIT_MAX}")
        if before is not None and before < 1:
            raise HTTPException(400, "before must be a turn number (1 or more)")
        live = {rid for rid, h in list(manager.handles.items()) if h is not None and not h.done.is_set()}   # 복사해서 센다 — 이 핸들러는 스레드풀에서 돌고 핸들은 이벤트 루프가 더하고 쳐낸다
        result = turn_trace.session_trace(sid, limit=limit, before=before, live_runs=live)
        if result is None:
            raise HTTPException(404, "Session not found")
        return result

    @router.get("/runs/{run_id}/gates/{node}/{iteration}")
    def gate_context(run_id: str, node: str, iteration: int, ask: Optional[int] = None):
        """사람이 결정할 인계의 **전문**(E-21 의 `gates/<node>-<회차>.md`) — `approval_required` 는 앞 2,000자만 싣는다.

        대기 중에는 run.json 이 아직 없으므로 run 폴더는 `_run_dir_of` 가 메모리 핸들(살아 있는 러너의 `run_dir`)에서
        먼저 찾고, 끝난 run 은 `/events` 와 같은 검증된 조회로 찾는다. 파일 이름은 러너와 한 벌인 `backend.gates` 규칙
        (`safepath.node_segment` + `-<회차>.md`, 재질문은 `.ask<번호>.md`)이고 경로는 `safepath.child` 로만 만든다 — 노드
        이름에 구분자·드라이브·`..` 가 있어도 gates 폴더 밖으로 나가지 못한다(없는 파일이라 404). `ask` 를 안 주면 그 회차의
        가장 최근 질문을 주고, 응답의 `ask` 가 그 번호다. 응답에 절대 경로는 싣지 않는다(V2-F-1).

        `chars` 는 돌려준 `text` 의 글자 수, `bytes` 는 파일 전체 크기다. 앞 `GATE_TEXT_CAP` 바이트만 싣고 넘치면
        `truncated` 를 세운다 — 수십 MB 짜리 인계가 응답 하나로 브라우저를 멈추지 않게.
        """
        if iteration < 1:
            raise HTTPException(422, "iteration must be 1 or more")
        if ask is not None and ask < 1:
            raise HTTPException(422, "ask must be 1 or more")
        d = _run_dir_of(run_id)
        gdir = safepath.child(d, "gates") if d is not None else None
        # 이름 규칙은 러너와 한 벌(`backend.gates`). `ask` 를 안 주면 그 회차의 **가장 최근** 질문이다 — 거절 되돌리기 뒤
        # 다시 묻는 게이트에서 승인자가 첫 질문의 낡은 인계를 보지 않게(V2-E-19 와 맞춤).
        if gdir is None:
            p, n = None, 0
        elif ask is None:
            p, n = gate_files.latest(gdir, node, iteration)
        else:
            p, n = gate_files.path(gdir, node, iteration, ask), ask
        if p is None or not p.is_file():
            raise HTTPException(404, "Gate context not found")
        try:
            size = p.stat().st_size
            with p.open("rb") as fh:
                raw = fh.read(GATE_TEXT_CAP + 1)
        except OSError:
            raise HTTPException(404, "Gate context not found")
        truncated = len(raw) > GATE_TEXT_CAP
        # 잘랐으면 끝의 반쪽 UTF-8 글자를 버린다(ignore). 온전한 파일은 깨진 바이트를 대체 문자로 드러낸다(replace).
        text = raw[:GATE_TEXT_CAP].decode("utf-8", errors="ignore" if truncated else "replace")
        return {"node": node, "iteration": iteration, "chars": len(text), "bytes": size,
                "truncated": truncated, "text": text, "ask": n}

    @router.get("/runs/{run_id}/nodes/{node}/terminals")
    def node_terminals(run_id: str, node: str):
        """그 노드가 쓴 PTY 터미널의 기록(`terminals/*.ansi`, WL1) — 세션이 닫힌 뒤 노드 패널이 화면을 다시 그린다.

        세션은 노드가 끝나고 잠시 뒤나 run 이 끝날 때 닫히고, 그때 기록이 생긴다 — 그 전에는 빈 목록이다. 고르는 규칙과 상한은
        `backend.terminal_logs` 다. run 폴더는 `/events` · 게이트 전문과 같은 검증된 조회로 찾고, 응답에 절대 경로는 싣지 않는다.
        """
        from backend import terminal_logs

        d = _run_dir_of(run_id)
        if d is None:
            raise HTTPException(404, "Run not found")
        return {"run_id": run_id, "node": node, "terminals": terminal_logs.for_node(d, node)}

    # 승인·반려·정지는 `async def` 다(감사 S-15) — 러너의 asyncio.Event·Task 를 건드리므로 **이벤트 루프 스레드**에서
    # 불러야 한다. sync `def` 면 스레드풀에서 돌아 `Event.set()`·`Task.cancel()` 이 스레드 안전하지 않은 호출이 됐다.
    @router.post("/runs/{run_id}/nodes/{node}/approve")
    async def approve_node(run_id: str, node: str, body: Optional[HumanAnswer] = None, proof: dict = Depends(require_human)):
        """human 노드(D108)를 승인한다 — 본문 `text` 가 그 노드의 출력이 된다. 질문마다 첫 답만 받는다(D575)."""
        h = manager.handles.get(run_id)
        if h is not None and h.done.is_set() and (h.runner is not None or h.run_dir is not None):
            raise HTTPException(409, "Run already finished — nothing is waiting for input")
        if h is None or h.runner is None:
            raise HTTPException(404, "Run not found (already finished, or the server restarted)")
        ask_id = body.ask_id if body else None
        action = body.action if body else None
        text = body.text if body else None
        if action is not None and action not in ("resume", "redirect"):
            raise HTTPException(400, "Invalid approve action (expected 'resume' or 'redirect')")
        if action == "redirect" and not (text or "").strip():
            raise HTTPException(400, "Direction note is required to change direction")
        if not h.runner.resolve_human(node, True, text, proof=proof, ask_id=ask_id, action=action):
            raise HTTPException(409, _human_refusal(h.runner, node, ask_id))
        return {"ok": True, "node": node, "approved": True, **({"action": action} if action else {})}

    @router.post("/runs/{run_id}/nodes/{node}/reject")
    async def reject_node(run_id: str, node: str, body: Optional[HumanAnswer] = None):
        """기다리는 노드를 반려한다. 결과는 무엇이 기다리고 있었느냐로 갈린다(D108·D109).

        `kind: human` 노드면 거절은 **결정**이다(D121) — 노드는 `ok` 로 끝나고 출력이 `rejected: …`·
        `{"decision": "rejected"}` 다. 나가는 엣지의 조건이 거절을 받아 가면(`output.decision == 'rejected'` 로 가는 재작업
        경로 따위) run 이 계속되고, 받아 가는 조건이 없으면 run 이 `stopped` 로 닫히며 그 노드에 `reason: rejected` 가 남는다.
        `policy.on_node_failure` 와 무관하다(실패가 아니다).
        **엣지 승인 게이트**면 `on_node_failure` 와 무관하다 — 게이트 source 에서 나가는 뒤 루프가
        있으면 코멘트를 피드백으로 한 회차 되돌린 뒤 다시 묻고, 없으면 run 이 `stopped` 로 닫히며
        그 노드에 `reason: rejected` 가 남는다(그 노드는 시작한 적이 없어 실행 기록이 없다).
        승인과 같이 질문마다 첫 답만 받는다(D575).
        """
        h = manager.handles.get(run_id)
        if h is not None and h.done.is_set() and (h.runner is not None or h.run_dir is not None):
            raise HTTPException(409, "Run already finished — nothing is waiting for input")
        if h is None or h.runner is None:
            raise HTTPException(404, "Run not found (already finished, or the server restarted)")
        ask_id = body.ask_id if body else None
        action = body.action if body else None
        if action is not None and action != "stop":
            raise HTTPException(400, "Invalid reject action (expected 'stop')")
        if not h.runner.resolve_human(node, False, (body.text if body else None), ask_id=ask_id, action=action):
            raise HTTPException(409, _human_refusal(h.runner, node, ask_id))
        return {"ok": True, "node": node, "approved": False, **({"action": action} if action else {})}

    @router.get("/usage")
    def usage_snapshot(refresh: bool = False, cached: bool = False):
        # 프로바이더(Claude/Codex/Kimi/Grok/Antigravity) 사용량 + 로컬 모델별 집계 — refresh=1 이면 TTL 캐시 우회.
        # cached=1 은 서버 캐시만 읽는다(사이드바의 자동 읽기) — refresh 가 같이 와도 무시해 프로바이더에 나가는 길이 없다.
        return usage.snapshot(refresh=False if cached else refresh, cached_only=cached)

    @router.get("/usage/api-cost")
    def usage_api_cost_snapshot(period: str = "7d", start: Optional[str] = None, end: Optional[str] = None):
        # 에이전트별 종량(API) 사용량과 비용 - 호출마다 토큰 × 카탈로그 단가로 다시 센다(저장된 비용은 읽지 않는다). 읽기 전용이고
        # 프로바이더에 나가지 않는다. 기간 검증만 422 로 바꾼다 - 레지스트리 손상 같은 다른 ValueError 가 잘못된 요청으로 읽히면 안 된다.
        try:
            usage_api_cost.resolve_period(period, start, end)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return usage_api_cost.snapshot(period, start, end)

    @router.get("/usage/summary")
    def usage_summary_snapshot(period: str = "7d"):
        # Usage 화면의 한 벌(D671) - 기간 하나의 토큰 · 턴 · API 비용, 갈래(에이전트 · 모델 · 팀 · 프로젝트), 날짜별 막대. run 원장과 엔진의 턴 보고(계약 4.3b)를
        # 읽기만 하고 프로바이더에 나가지 않는다. 엔진 자기 스캐너의 숫자는 들지 않는다. 기간 검증만 422 다(위 api-cost 와 같은 까닭)
        try:
            usage_summary.window(period)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return usage_summary.summary(period)

    @router.delete("/runs/{run_id}")
    def delete_run(run_id: str):
        h = manager.handles.get(run_id)
        if h and not h.done.is_set():
            raise HTTPException(409, "Cannot delete a running run — stop it first")
        try:
            res = storage.delete_run(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found")
        manager.handles.pop(run_id, None)  # 메모리 사본이 삭제된 run 을 계속 서빙하지 않게
        return res

    @router.get("/runs/{run_id}")
    async def get_run(run_id: str, since: int = 0):
        # 진행 중이면 메모리 핸들 우선. `since`(이벤트 번호)를 주면 그 뒤만 준다 — 끊긴 스트림의 폴링 폴백이 2초마다
        # 출력 조각 전량을 다시 받지 않게(감사 S-16). 안 주면 예전처럼 전량이다. `next` 를 다음 `since` 로 넘긴다.
        # 이벤트 루프에서 `node_states` 와 `events`/`next` 를 await 없이 같은 틱에 함께 캡처해 상태와 커서 사이의 경합을 없앤다.
        h = manager.handles.get(run_id)
        if h and not h.done.is_set():
            states = getattr(h.runner, "node_states", None)
            snapshot = ({k: v.copy() if isinstance(v, dict) else v for k, v in states.copy().items()}
                        if isinstance(states, dict) else None)
            total = len(h.events)
            start = max(0, since)
            evs = h.events[start:total]
            out: dict[str, Any] = {
                "run_id": run_id,
                "status": "running",
                "events": evs,
                "next": total if start <= total else start,
            }
            if snapshot is not None:
                out["node_states"] = snapshot
            if start == 0:                                       # 처음 여는 화면에 맡긴 글을 다 준다 — 목록의 줄에는 앞부분만 있다
                for key, kind in (("query", str), ("origin", dict)):
                    value = getattr(h.runner, key, None)
                    if isinstance(value, kind):
                        out[key] = value
            resumed_from = getattr(h.runner, "resumed_from", None)
            if isinstance(resumed_from, str) and resumed_from:
                out["resumed_from"] = resumed_from
            if isinstance(getattr(h, "resume_request_id", None), str) and h.resume_request_id:
                out["resume_request_id"] = h.resume_request_id
            return await asyncio.to_thread(_answer, out)
        def read() -> Any:
            r = storage.get_run(run_id) or (h.result if h is not None else None)
            return _answer(_run_detail(r)) if r else None
        answer = await asyncio.to_thread(read)
        if answer is None and h is None:
            raise HTTPException(404, "Run not found")
        return answer if answer is not None else {"run_id": run_id, "status": "running"}

    def stop_run_by_id(run_id: str) -> dict[str, Any]:
        """`POST /api/runs/{id}/stop` 의 몸 — 위임 Task 의 정지도 이것이다(`Launchers.stop`). 루프 스레드에서만 부른다."""
        h = manager.handles.get(run_id)
        if h is None:
            raise HTTPException(404, "Run not found (already finished, or the server restarted)")
        if h.done.is_set():
            return {"ok": True, "already_done": True}
        if h.runner is not None:
            h.runner.request_stop()
        return {"ok": True}

    @router.post("/runs/{run_id}/stop")
    async def stop_run(run_id: str, request: Request):
        """실행 중지 — 진행 중인 어댑터 호출까지 취소하고 즉시 멈춘다.

        무제한 루프(해결될 때까지 반복)의 안전장치. 결과는 status='stopped' 로 저장됨. 루프 스레드에서 부른다 —
        터미널 회수는 기다림 없이 끝나므로(TerminalSession.close 가 백그라운드에서 기다린다) 루프를 막지 않는다.
        """
        auth = request.state.nabla_auth or {}
        if auth.get("kind") == "account":
            from backend.account_run_scope import require_shared_run

            await asyncio.to_thread(require_shared_run, manager, run_id, auth, request.app.state.api_auth)
        away = own_device(request) is not None
        if away:
            from backend.account_run_scope import require_shared_turn

            await asyncio.to_thread(require_shared_turn, manager, run_id)
        result = stop_run_by_id(run_id)
        if (auth.get("kind") == "account" or away) and not result.get("already_done"):
            audit.record("run_stop_requested", "Run stop requested", run_id=run_id,
                         actor=None if away else audit.member_actor(auth["user_id"]))
        return result

    @router.post("/runs/{run_id}/rating")
    def rate_run(run_id: str, body: RatingRequest):
        if body.rating is not None and not 1 <= body.rating <= 5:
            raise HTTPException(400, "Rating must be between 1 and 5")
        try:
            return storage.set_rating(run_id, body.rating, body.comment)
        except KeyError:
            raise HTTPException(404, "Run not found")

    # 대화 보관함(runs/chat/sessions) - 봇 대화 · 공유 세션 · 옛 Chat 대화를 읽고 지운다. 새 대화를 열고 통째로 저장하던 두 라우트(`POST` · `PUT`)는
    # Nabla 의 채팅 턴과 함께 걷었다(D651 3단계) - 봇 대화 · 공유 세션은 서버가 대화록을 쥐고(`update_doc`), 사람의 대화는 채팅 엔진의 스레드다 ----
    @router.get("/chat/sessions")
    def list_chat_sessions(q: str = ""):
        # `q` 는 대화 검색(ux12-traycer-extras) — 다듬은 뒤 비면 쿼리가 없는 것과 같아 지금의 목록 그대로(바이트 동일)다
        needle = sessions.normalize_query(q)
        if len(needle) > sessions.SEARCH_MAX_QUERY:
            raise HTTPException(400, f"Search text is too long ({sessions.SEARCH_MAX_QUERY} characters max)")
        if not needle:
            return {"sessions": sessions.list_summaries()}
        rows, beyond = sessions.search_ex(needle)
        out = {"sessions": rows}
        if beyond:
            out["body_limit"] = sessions.SESSIONS_KEEP   # 본문은 최근 이만큼만 찾았다 — 더 오래된 대화는 제목으로만 찾힌다(DB 모드)
        return out

    @router.get("/chat/sessions/{sid}")
    async def get_chat_session(sid: str, request: Request):
        doc = await asyncio.to_thread(sessions.load_doc, sid)
        if doc is None:
            raise HTTPException(404, "Session not found")
        # Nabla network(D592) — 열렸거나 메일이 온 대화에만 `network` 칸(열림 · 메일 · 기다리는 수)을 단다. 옛 대화의 답은 그대로다
        from backend import network_mail

        if sessions.is_operated(doc):
            # 봇 대화(D587) — 만료된 승인 대기를 걷어 읽고, 상태 · 에이전트 이름의 덧칸을 단다. 재시작으로 끊긴 차례가 남았으면 구동기를 깨운다
            from backend import chat_operate

            doc = await asyncio.to_thread(chat_operate.fresh, sid) or doc
            chat_operate.wake_if_waiting(request.app, doc)
            return {**chat_operate.owner_doc(doc), **await asyncio.to_thread(network_mail.doc_fields, sid, doc)}
        return {**doc, **await asyncio.to_thread(network_mail.doc_fields, sid, doc)}

    @router.delete("/chat/sessions/{sid}")
    def delete_chat_session(sid: str):
        try:
            deleted = sessions.delete_doc(sid)
        except sessions.SessionBusy:
            # 봇 대화에 도는 차례 · 기다리는 지시가 있으면 지우지 않는다(D587) — 지운 뒤에도 그 run 은 돌고 봇은 없는 대화를 묻는다. 먼저 멈춘다.
            # 판정과 지우기는 `delete_doc` 의 한 잠금 구간이다 — 여기서 미리 읽고 따로 지우면 그 사이에 받은 지시가 대화와 함께 사라진다
            raise HTTPException(409, OPERATED_BUSY) from None
        if not deleted:
            raise HTTPException(404, "Session not found")
        return {"ok": True}

    @router.post("/runs/{run_id}/resume")
    async def resume_run(run_id: str, request: Request, body: Optional[ResumeRequest] = None):
        """중단/실패 실행을 체크포인트에서 재개(D19) — 완료 노드는 스킵, 루프는 이어서."""
        req_id = _resolve_resume_request_id(body, request.headers.get("idempotency-key"))
        return await resume_existing(run_id, request_id=req_id)

    async def _execute_resume(run_id: str, *, claim: Any, effective_request_id: str,
                              origin: Optional[dict[str, Any]] = None, recheck: Optional[Callable[[], None]] = None) -> dict[str, Any]:
        prev = await asyncio.to_thread(storage.get_run, run_id)
        if prev is None:
            # 강제로 끝난 프로세스가 run.json 없이 남긴 run(2차 감사 V2-S-3) — 소유자가 죽은 게 확인되면 `stopped` 로
            # 닫고 그 기록으로 재개한다. 예전엔 여기서 404 였다.
            from backend import run_recovery

            prev = await asyncio.to_thread(run_recovery.recover_by_id, run_id)
        if prev is None:
            raise HTTPException(404, "Run not found")
        if prev.get("status") == "completed":
            raise HTTPException(400, "Run already completed — no resume needed")
        struct = prev.get("structure")
        if not struct:
            raise HTTPException(400, "Run has no structure")
        # 스냅샷은 이미 평탄하다 — 검증만 한다(`_prepare_structure(snapshot=True)`)
        struct = await asyncio.to_thread(_prepare_structure, struct, context="Structure is no longer valid: ",
                                         snapshot=True)
        await asyncio.to_thread(_preflight_models, struct)
        models = None
        from backend import chat_permissions

        if chat_permissions.recorded_mode(prev) is not None or prev.get("approval_mode") == "all":
            # 입력창이 고른 칸으로 시작한 run(D520 · PR #285 5차 리뷰)과 Routine 의 회차(D538 — 표지가 없던 회차도) — 시작 때와 같은 판정을 지금의 어댑터 · 카탈로그
            # · 상한으로 다시 한다. 그 사이 강제 수준이 바뀌었으면 시작에서라면 거절됐을 조합이 재개에서 돈다. 못 걸면 400 이고 run 이 없다. 못 거는 폴백 후보는
            # 이번 재개의 노드에서 뺀다
            models = await asyncio.to_thread(storage.list_models)
            try:
                await asyncio.to_thread(chat_permissions.recheck, prev, struct, models)
            except chat_permissions.Refused as exc:
                raise HTTPException(400, f"This run can't resume with its permission mode: {exc}") from None
        # 실행 권한 승계(D80). 안 실으면 manager.start 의 기본값 `full` 로 떨어져
        # **계획만 세우라고 시킨 run 을 웹에서 재개하는 순간 파일을 실제로 고친다** —
        # 되돌릴 수 없는 쪽으로 틀리는 기본값이다. 규칙은 CLI `_cmd_resume` 와 같은 함수 하나다(backend/permissions.py).
        from backend import chat_permissions, permissions

        # 워크스페이스 재사용(새 브랜치 없이 — 이미 run 브랜치 위). 예약이 먼저다(S-7).
        ws_prev = prev.get("workspace")
        ws_str = ws_prev.get("path") if isinstance(ws_prev, dict) else ws_prev
        # 설계 어시스턴트의 턴을 잇는 재개는 이음매가 비용 문(`_launch`) 앞에서 판정한다(`check_resume(run, "api")`). Del 의 옛 채팅 run 은 Nabla 의 채팅 턴과 함께
        # 걷혀 409 이고(D651 3단계), 어시스턴트가 없는 설치도 409 다. 판정이 다시 잰 구조를 주면 그것으로 잇는다
        if prev.get("platform_agent"):
            try:
                decision = await asyncio.to_thread(design_assistant.current().check_resume, {**prev, "structure": struct}, "api")
            except design_assistant.AssistantRefused as exc:
                raise HTTPException(exc.status, exc.detail) from None
            if decision.structure is not None:
                struct = decision.structure
        # 대화에서 시작한 스웜(D808)은 이어 해도 그 대화의 것이다 - 결과가 거기로 돌아간다
        chat = None if origin else chat_swarms.origin_of(prev)
        origin = origin or chat
        new_id, _ = await _launch(struct, prev.get("query", ""), prev.get("mode", "manual"),
                                  workspace_arg=ws_str, resume=True, ws_error="Cannot reuse workspace: ", models=models,
                                  resume_claim=claim, recheck=recheck, resume_from=prev, permission=permissions.of_run(prev),
                                  network=permissions.run_network_of(prev),      # 안 이으면 --network 로 시작한 run 의 선택이 재개에서 사라진다
                                  source=prev.get("source"),          # 채팅 계약 승계(적대리뷰 [9])
                                  platform_agent=prev.get("platform_agent"),   # 하네스 사용량 귀속 승계
                                  # 위임 Task 의 재시도(TB5, D627)만 그 Task 의 출처를 잇는다 - 라우트의 재개는 `origin` 이 없다(대화의 스웜만 빼고)
                                  **({"origin": origin} if origin else {}),
                                  # Approve everything · 고른 칸 · 대화 승계(D520 · PR #285 5 · 6차 리뷰) — 안 이으면 모든 행동에 승인을 걸고 시작한 Chat 턴이 재개에서
                                  # 전역 정책으로 풀리고, 다음 재개가 다시 재지 않으며, 승인 감사의 대화 칸이 빈다. 대화를 이으면 기억의 암묵 과제(`chat:<id>`)도 시작한
                                  # 턴과 같다. 옛 run 은 키가 없다. CLI 재개 · 강제 종료 복구도 같은 함수로 잇는다
                                  **chat_permissions.carried(prev))
        if chat is not None:
            await asyncio.to_thread(chat_swarms.moved, chat, run_id, new_id)
        return {"run_id": new_id, "resumed_from": run_id, "request_id": effective_request_id}

    async def resume_existing(run_id: str, *, origin: Optional[dict[str, Any]] = None,
                              request_id: Optional[str] = None, recheck: Optional[Callable[[], None]] = None) -> dict[str, Any]:
        """`POST /api/runs/{run_id}/resume` 의 몸 — 위임 Task 의 재시도(TB5, D627)도 이것을 부른다(`Launchers.resume`).
        `origin` 은 요청 본문이 아니라 Task 경로만 준다 — 주면 새 run 의 `origin` 이 되어 그 run 이 같은 Task 의 기록에 남고 비용 문이 그 Task 의 범위로 잰다.
        라우트의 재개는 예전처럼 `origin` 을 잇지 않는다(`chat_permissions.carried`). `recheck` 는 본인의 다른 컴퓨터가 누른 이어 하기(D886)가 준다(`_launch`).

        `request_id`(또는 `Idempotency-Key`, UI-2)가 같으면 응답 대기 중인 요청과 이미 시작한 재전송을 모두 한 실행으로
        합쳐 같은 `run_id` 를 돌려준다. 서로 다른 재개 의도는 각자 고유한 `request_id` 로 구분·추적되고, 같은 체크포인트의
        동시 재개는 409 로 막는다."""
        client_request_id = _validate_resume_request_id(request_id) if request_id is not None else None
        key = (run_id, client_request_id) if client_request_id is not None else None
        if key is not None:
            cached = manager.get_resume_result(run_id, client_request_id)
            if cached is not None:
                return cached
            inflight = manager._resume_inflight.get(key)
            if inflight is not None:
                return dict(await asyncio.shield(inflight))
        effective_request_id = client_request_id or f"res_{uuid.uuid4().hex}"
        try:
            claim = manager.claim_resume(run_id, request_id=effective_request_id)
        except ResumeBusy as exc:
            raise HTTPException(409, str(exc)) from None

        async def _run_resume() -> dict[str, Any]:
            handed_off = False
            try:
                result = await _execute_resume(run_id, claim=claim, effective_request_id=effective_request_id, origin=origin, recheck=recheck)
                handed_off = True
                manager.remember_resume_result(run_id, effective_request_id, result)
                return result
            finally:
                if not handed_off:
                    claim.release()
                if key is not None and manager._resume_inflight.get(key) is task:
                    manager._resume_inflight.pop(key, None)

        task = asyncio.create_task(_run_resume())
        if key is not None:
            manager._resume_inflight[key] = task

        def _drain_exc(done_task: asyncio.Task[dict[str, Any]]) -> None:
            if not done_task.cancelled():
                done_task.exception()

        task.add_done_callback(_drain_exc)
        return dict(await asyncio.shield(task))

    @router.get("/settings")
    def get_settings(request: Request):
        # 사용량 폴링(S19) · 일일 출처 갱신(OR2)을 env 가 정했는가 — null · true · false. 설치본 Settings 의 두 토글이 그 값으로 잠긴다. PUT 은
        # 모르는 키를 버리므로 이 몸을 그대로 돌려보내도 해가 없다. 판(theme)은 추적 설정 파일이 아니라 config/ui.json 에서 온다(storage.ui_prefs).
        # `features` - 이 설치에 있는 선택 꾸러미(D663). 공개판(MCP 처리 코드가 없는 설치)이면 `mcp` 가 거짓이고 화면이 MCP · Apps · Personal agents 를 숨긴다.
        # 읽기 전용 칸이다 - PUT 이 모르는 키로 버린다
        from backend import optional_modules

        auth = getattr(request.state, "nabla_auth", None)
        account_session = isinstance(auth, dict) and auth.get("kind") == "account"
        del_ok = False
        if not account_session and optional_modules.present("backend.platform_agents"):
            from backend import platform_agents

            del_ok = platform_agents.account_allowed()
        settings_doc = storage.app_settings()
        if not del_ok:
            settings_doc = {k: v for k, v in settings_doc.items() if k not in ("design_assistant", "platform_agents")}
        features = {"features": {"mcp": optional_modules.present("backend.mcp")}}
        features["features"]["del"] = del_ok
        return {**settings_doc, **storage.ui_prefs(), "usage_poll_forced": storage.usage_poll_override(),
                "usage_poll_interval_forced": storage.usage_poll_interval_override(),
                "refresh_sources_daily_forced": storage.sources_refresh_override()} | features

    @router.put("/settings")
    def put_settings(body: dict[str, Any], request: Request):
        if "usage_poll" in body and not isinstance(body["usage_poll"], bool):
            # 저장 전에 거절한다(아무것도 쓰지 않는다) — 문자열 "false" 가 파일에 남으면 읽기가 켬으로 읽는다
            raise HTTPException(400, "usage_poll must be true or false")
        if "usage_poll_interval_s" in body and not storage._valid_poll_interval(body["usage_poll_interval_s"]):
            raise HTTPException(400, storage._POLL_INTERVAL_ERROR)
        if "refresh_sources_daily" in body and not isinstance(body["refresh_sources_daily"], bool):
            raise HTTPException(400, "refresh_sources_daily must be true or false")
        # Del 을 꺼짐에서 켬으로 바꾸면 비어 있는 고정값을 OpenRouter 길로 채운다(D581) — 빈 고정(Auto)은 종량을 고르지 않아 새 설치의 Del 이 구독으로 돌았다.
        # 이미 켜져 있던 Del(옛 설치 · 사람이 Auto 를 고른 설치)은 그대로 둔다
        turning_on = (isinstance(body.get("design_assistant"), dict) and body["design_assistant"].get("enabled") is True
                      and (storage.app_settings().get("design_assistant") or {}).get("enabled") is not True)   # Del 이 없는 판에는 그 절이 없다(D663)
        if "platform_agents" in body or "design_assistant" in body:
            from backend import optional_modules

            if not optional_modules.present("backend.platform_agents") or not optional_modules.present("backend.platform_api"):
                if "platform_agents" in body or turning_on:
                    # Del 은 공개판에 없다(F5, D663) - 그 고정값 · 켜기를 받을 곳이 없으니 아무것도 쓰기 전에 거절한다. 아래에서 부르는 두 모듈을 다 묻는다(R4 재검)
                    raise HTTPException(400, "Del is not available in this build of Nabla")
            else:
                from backend import platform_agents, platform_api

                if not platform_agents.account_allowed():
                    raise HTTPException(403, platform_agents.DEL_UNAVAILABLE)
                # 개발 예외(D608)가 켜진 기계에서는 Del 의 고정값이 웹 Chat 의 Del 잠금이 된다 - 고르기 칸을 받는 사람(이 PC 의 주인)만 바꾼다. Del 켜기도
                # 빈 고정값을 채우므로(`adopt_plan_route`) 같은 문을 지난다. 아무것도 쓰기 전에 거절한다
                if ("platform_agents" in body or turning_on) and platform_agents.dev_model_choice() and not platform_api.dev_model_owner(request):
                    raise HTTPException(403, "Only this computer's owner can change Del's model while the developer setting is on")
        if "platform_agents" in body:
            # Del 의 고정값은 저장 전에 맞춘다 — 네 키로 채우고, 그 모델이 못 받는 강도·형태가 틀린 값은 400.
            # `platform_agents` 는 위 블록이 묻고 import 한 이름이다(이 조건이면 그 블록이 돌았다) - 여기서 다시 import 하면 입구 규칙이 물음 없는 import 로 센다
            try:
                body = {**body, "platform_agents": platform_agents.check_pins(body["platform_agents"])}
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
        try:
            saved = storage.save_app_settings(body)
        except storage.SettingsUnreadable as e:
            # 깨진 파일을 기본값으로 덮어쓰지 않는다(감사 S-18) — 고치거나 지운 뒤 다시 저장한다
            raise HTTPException(409, f"{e} — fix or remove it, then save again")
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        if "usage_poll" in body or "usage_poll_interval_s" in body:
            from backend import usage

            usage.notify_poll_config_changed()
        if turning_on:
            try:                                                # `platform_agents` 는 위에서 묻고 import 했다(turning_on 이면 그 블록이 돌았다)
                platform_agents.adopt_plan_route()
            except (OSError, ValueError, storage.SettingsUnreadable) as e:
                # 길을 못 붙이면 켜기를 되돌린다 — 켜진 채 두면 빈 고정이 Auto 로 구독을 고르고, 화면의 스위치도 꺼짐으로 되돌아가 서버와 어긋난다
                storage.save_app_settings({"design_assistant": {"enabled": False}})
                raise HTTPException(409, f"{e}.") from None
            saved = {**saved, "platform_agents": storage.app_settings()["platform_agents"]}
        from backend import optional_modules

        del_ok = False
        if optional_modules.present("backend.platform_agents"):
            from backend import platform_agents as _pa

            del_ok = _pa.account_allowed()
        if not del_ok:
            saved = {k: v for k, v in saved.items() if k not in ("design_assistant", "platform_agents")}
        return saved

    @router.websocket("/runs/{run_id}/stream")
    async def stream(ws: WebSocket, run_id: str):
        # Origin 체크는 반드시 accept() **앞**에서. CORS 는 브라우저가 XHR/fetch 에만
        # 적용하는 규약이라 WebSocket 은 막지 않는다 — 이게 없으면 아무 웹페이지나
        # ws://127.0.0.1:8000/api/runs/<id>/stream 을 열어 노드 프롬프트와 출력을 읽어간다
        # (run_id 만 맞히면 된다).
        # Origin 이 없는 클라이언트(CLI·테스트·curl)는 통과시킨다 — 브라우저는 WS 에
        # 항상 Origin 을 붙이므로 차단 대상인 "내가 방문한 페이지"는 전부 걸린다.
        origin = ws.headers.get("origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            await ws.close(code=1008)  # policy violation
            return
        await ws.accept()
        h = manager.handles.get(run_id)
        # `?batch=1` 인 화면에는 밀린 사건을 한 프레임(`{"event": "batch", "events": […]}`)에 모아 보낸다. 사건 하나에 프레임 하나면 일꾼이 수백인 스웜에서
        # 프레임마다의 압축과 쓰기가 이벤트 루프의 오분의 일을 썼다(D851). 묻지 않은 클라이언트에는 전처럼 하나씩 보낸다
        together = ws.query_params.get("batch") == "1"

        async def send_events():
            i, sent_at = 0, 0.0
            while True:
                while i < len(h.events):
                    rows = h.events[i:i + STREAM_ROWS]
                    i += len(rows)
                    if together and len(rows) > 1:
                        await ws.send_json({"event": "batch", "events": rows})
                    else:
                        for event in rows:
                            await ws.send_json(event)
                    sent_at = time.monotonic()
                    await asyncio.sleep(0)               # 다 보낸 소켓은 기다리지 않고 돌아온다 — 밀린 것이 수만이어도 다른 일에 자리를 내준다
                if h.done.is_set():
                    if h.result and together and run_record.large(h.result):
                        await ws.send_json({"event": "result", "run_id": run_id})      # 십몇 MB 를 이 소켓에 싣지 않는다 — 화면이 `GET /runs/{id}` 로 받아 간다
                    elif h.result:
                        await ws.send_json({"event": "result", "run": _run_detail(h.result)})
                    return
                # 같은 루프에서 위치를 확인한 뒤 양보 없이 기다린다. 각 뷰어는 자기 위치부터 읽는다.
                h.changed.clear()
                await h.changed.wait()
                if together:                             # 뜸하게 오는 사건은 바로 보내고, 잦으면 이 간격으로 모은다
                    await asyncio.sleep(max(0.0, sent_at + STREAM_GAP_S - time.monotonic()))

        async def disconnected():
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass

        viewers = []
        if h is not None:
            h.active_streams += 1
        try:
            if h is None:
                await ws.send_json({"event": "error", "message": "Run not found"})
                return
            viewers = [asyncio.create_task(send_events()), asyncio.create_task(disconnected())]
            finished, _ = await asyncio.wait(viewers, return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                task.result()
        except http_guard.ws_disconnect_errors():
            return                                   # 클라이언트가 먼저 떠났다 — 정상 종료(http_guard 의 WebSocket 끝맺음)
        except RuntimeError:
            if not http_guard.ws_gone(ws):
                raise
            return
        finally:
            # 결과를 받은 화면이 곧바로 닫으면 여기의 close 가 떠난 연결에 간다 — 예전엔 RuntimeError 만 삼켜 ClientDisconnected 가
            # 서버 로그에 예외로 찍혔다(프런트 e2e).
            try:
                for task in viewers:
                    task.cancel()
                with anyio.CancelScope(shield=True):
                    await asyncio.gather(*viewers, return_exceptions=True)
                await http_guard.ws_close_quietly(ws)
            finally:
                if h is not None:
                    h.active_streams -= 1
                    h.release_runner_if_idle()

    # 위임 Task(`tasks_api`)가 같은 몸을 부르는 문 — 라우트와 한 벌이다
    manager.launchers = Launchers(team_run=start_run, stop=stop_run_by_id, resume=resume_existing)
    return router
