"""실행 관리자 — 서버가 띄운 run 의 핸들·자리 예약·수명, 그리고 도는 run 을 읽는 창(하트비트·이벤트 로그).

`backend/main.py` 에서 갈라져 나왔다(감사 리팩터링 1 — 동작은 그대로다). 라우트는 없다: 실행 라우트는
`backend/runs_api.py`, 노드 대화는 `backend/node_chat.py` 가 이것을 쓴다. `backend.main` 은 여기의
`RunManager`·`RunRefused`·`_run_is_done`·`_shutdown_runs_and_terminals` 를 직접 쓰고, 테스트가 main 이름으로 읽는
`RunHandle`·`TooManyRuns`·`_DONE_RUN_STATUSES` 만 다시 내보낸다. 다른 이름은 이 모듈에서 바로 import 한다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, TYPE_CHECKING

from fastapi import FastAPI

from backend import run_record, storage, swarm
from backend.exec_host import ExecHost, RunBundle
from backend.executor.adapters import build_adapter
from backend.local_exec_host import LocalExecHost, LocalRunBindings

_log = logging.getLogger("nabla.run_manager")


if TYPE_CHECKING:
    from backend.executor.team_runner import TeamRunner as _TeamRunner


def _new_team_runner(*args: Any, **kwargs: Any) -> _TeamRunner:
    from backend.executor.team_runner import TeamRunner as runner_class

    return runner_class(*args, **kwargs)


TeamRunner = _new_team_runner  # 실행 호스트가 읽는 팩토리 주입 자리


class ActivityFold:
    """`/runs/active` 의 이벤트 접기 — 본 데까지 기억하고 새 이벤트만 접는다(감사 S-16).

    예전엔 폴링마다 run 의 이벤트 전량(출력 조각 `node_output` 포함 — 긴 run 은 수만 개)을 처음부터 다시 돌았다.
    `RunHandle.events` 는 덧붙이기만 하는 리스트라 앞부분을 접은 결과는 바뀌지 않는다. 에이전트 id 는 구조에서 읽는
    값이라 여기 담지 않고 응답을 만들 때 붙인다. `/runs/active` 는 스레드풀에서 돌아 두 폴링이 겹칠 수 있다 — 락.
    """

    SAYS_KEEP = 4

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen = 0
        self._active: dict[str, dict[str, Any]] = {}   # node_start ↔ node_end 짝. 루프로 다시 시작하면 최신 것이 이긴다
        self._done_nodes: set[str] = set()
        self._says: list[dict[str, Any]] = []

    def advance(self, events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
        """새 이벤트를 접고 (도는 노드, 끝난 노드 수, 최근 발언) 사본을 돌려준다."""
        with self._lock:
            new = events[self._seen:]
            self._seen += len(new)
            for ev in new:
                e, nid = ev.get("event"), ev.get("node")
                if e == "node_start" and nid:
                    self._active[nid] = {"node": nid, "model": ev.get("model"), "iteration": ev.get("iteration")}
                elif e in ("permission_required", "permission_resolved") and nid:
                    if nid in self._active:
                        self._active[nid]["reason"] = "awaiting_permission" if e == "permission_required" else None
                elif e in ("node_end", "node_skipped") and nid:
                    self._active.pop(nid, None)
                    self._done_nodes.add(nid)
                    if e == "node_end":
                        txt = " ".join((ev.get("output_preview") or "").split())[:90]
                        self._says.append({"node": nid, "model": ev.get("model_label") or ev.get("model"),
                                           "text": txt, "status": ev.get("status")})
            del self._says[:-self.SAYS_KEEP]
            return ([dict(a) for a in self._active.values()], len(self._done_nodes), [dict(s) for s in self._says])


class RunHandle:
    def __init__(self, run_id: str):
        self.run_id = run_id
        # 시작 시각(단조 시계) — 라이브 경과 표시(`/api/runs/active` 의 elapsed)용. run.json 의
        # totals.seconds 는 종료 후에만 존재해서 '지금 몇 초째'를 여기 말고는 알 수 없다.
        self.started_at = time.monotonic()
        self.last_event_at: Optional[datetime] = None
        self.events: list[dict[str, Any]] = []   # 덧붙이기만 한다(러너 콜백) — ActivityFold 가 이것에 기댄다
        self.done = asyncio.Event()
        self.changed = asyncio.Event()
        self.result: Optional[dict[str, Any]] = None
        self.runner: Optional[_TeamRunner] = None  # 중지 요청용
        self.finished_scope: Optional[dict[str, Any]] = None
        self.run_dir: Optional[Path] = None
        self.resume_request_id: Optional[str] = None
        self.active_streams = 0
        self.activity = ActivityFold()           # `/runs/active` 의 증분 접기(감사 S-16)


    def append_event(self, event: dict[str, Any]) -> None:
        self.events.append(event)
        self.changed.set()

    def release_runner_if_idle(self) -> None:
        runner = self.runner
        if self.done.is_set() and self.active_streams == 0 and runner is not None:
            # 종료 직후의 계정 요청에도 현재 멤버십과 재개 계보를 검사할 수 있게 진입 범위만 남긴다.
            self.finished_scope = {
                "source": getattr(runner, "source", True),
                "mode": getattr(runner, "mode", None),
                "workspace": getattr(runner, "workspace", None),
                "resumed_from": getattr(runner, "resumed_from", None),
                "platform_agent": bool(getattr(runner, "platform_agent", None)),
                "chat_session_id": bool(getattr(runner, "chat_session_id", None)),
                "origin": bool(getattr(runner, "origin", None)),
            }
            self.runner = None


class RunManager:
    # 완료 핸들 보존 개수 — run.json 확정 후 메모리 사본은 스트림 종료 후 용도가 없음(감사 수정)
    KEEP_DONE = 20
    # 그 핸들들이 함께 쥐고 있을 사건 — 조각이 만 개인 스웜 하나가 6만이다(D851). 넘으면 오래된 것부터 놓되 마지막 하나는 언제나 남긴다
    KEEP_EVENTS = 50_000
    # 완료된 재개 의도(`(source_run_id, request_id)`) 기억 상한 — 재전송이 같은 run_id 를 돌려주고 중복 실행을 만들지 않게
    RESUME_HISTORY_MAX = 512
    # 동시 실행 수는 고정 상한이 아니라 이 PC 의 부하로 묶는다(D568 — 옛 `NABLA_MAX_CONCURRENT_RUNS` 8). 실수 한 번(스크립트 루프)이 기계를 소진하기 전에
    # 시작 문(`reserve`)이 `system_load.refusal` 로 429 를 낸다.

    def __init__(self, app: FastAPI, *, exec_host: Optional[ExecHost] = None):
        from backend.approvals import ApprovalQueue
        from backend.memory.keys import MemoryKeys

        self.approvals = ApprovalQueue()
        # 노드 세션의 기억 열쇠(D175) — 러너가 노드의 `nabla mcp` 다리에 싣고, run 이 끝나면 여기서 걷는다
        self.memory_keys = MemoryKeys()
        self.app = app
        # 기존 TeamRunner 주입 경로도 실행 시점에 찾는다.
        self.exec_host = exec_host if exec_host is not None else LocalExecHost(
            runner_factory=lambda *args, **kwargs: TeamRunner(*args, **kwargs))
        self.handles: dict[str, RunHandle] = {}
        self._active_ws: set[str] = set()  # 같은 워크스페이스 동시 실행 차단(감사 수정)
        self._active_resumes: dict[str, "ResumeClaim"] = {}  # 같은 체크포인트 동시 재개 차단(UI-2)
        self._resume_inflight: dict[tuple[str, str], asyncio.Task[dict[str, Any]]] = {}  # 같은 재개 의도 합치기(UI-2)
        self._resume_history: "OrderedDict[tuple[str, str], dict[str, Any]]" = OrderedDict()
        self._reserved = 0                 # 예약만 하고 아직 핸들이 없는 자리(git 브랜치를 만드는 중)
        # run 을 시작·정지하는 서버 배관(`runs_api.Launchers`) — `runs_api.make_router` 가 채운다. 위임 Task(`tasks_api`) · 봇 대화 · 공유 세션이
        # `/api/runs`(노드 하나 run 포함) · 재개 · 멈춤과 **같은 함수**를 부르는 문이다(실행 경로를 복제하지 않는다).
        self.launchers: Any = None

    def active_count(self) -> int:
        return sum(1 for h in self.handles.values() if not h.done.is_set())

    def claim_resume(self, source_run_id: str, *, request_id: Optional[str] = None) -> "ResumeClaim":
        """체크포인트 하나(`source_run_id`)의 재개 자리를 선점한다 — 이미 재개 중이면 `ResumeBusy`(409)."""
        if source_run_id in self._active_resumes:
            raise ResumeBusy(f"Run {source_run_id} is already being resumed")
        claim = ResumeClaim(self, source_run_id, request_id=request_id)
        self._active_resumes[source_run_id] = claim
        return claim

    def get_resume_result(self, source_run_id: str, request_id: str) -> Optional[dict[str, Any]]:
        """이미 시작한 같은 재개 의도의 응답 사본(없으면 None)."""
        key = (source_run_id, request_id)
        hit = self._resume_history.get(key)
        if hit is None:
            return None
        self._resume_history.move_to_end(key)
        return dict(hit)

    def remember_resume_result(self, source_run_id: str, request_id: str, result: dict[str, Any]) -> None:
        """시작에 성공한 재개 의도의 응답을 LRU 로 기억한다."""
        key = (source_run_id, request_id)
        self._resume_history[key] = dict(result)
        self._resume_history.move_to_end(key)
        while len(self._resume_history) > self.RESUME_HISTORY_MAX:
            self._resume_history.popitem(last=False)

    def reserve(self, workspace: Optional[Path], *, key: Optional[str] = None,
                resume_from_id: Optional[str] = None,
                resume_claim: Optional["ResumeClaim"] = None, paced: bool = False) -> "Reservation":
        """실행 한 자리 — 동시 실행 슬롯과 작업 공간, 재개 체크포인트 자리를 **git 브랜치를 만들기 전에** 잡는다(감사 S-7 · UI-2).

        예전엔 `prepare_workspace` 의 `git checkout -b` 가 먼저 돌고 그 뒤 `start` 가 409·429 를 냈다 — 이미 도는 run 의
        레포 브랜치가 바뀐 뒤였다. 루프 스레드에서 await 없이 검사+등록하므로 두 요청이 같이 통과하지 못한다.

        `key` 는 작업 공간이 속한 **git 작업 트리의 뿌리**다(`workspace.reservation_key`, 2차 감사 V2-S-4) — 경로 문자열로
        잡으면 같은 레포의 하위 폴더가 통과해 두 번째 run 의 `git checkout -b` 가 첫 run 의 브랜치를 바꿨다(D16 사고).
        git 을 불러야 하므로 호출부가 스레드에서 구해 넘긴다. 안 넘기면 경로 그대로(대소문자 정규화만).
        `paced` 는 이 PC 의 사정을 스스로 재며 도는 실행이다(`swarm.paces_itself`) - 바빠도 거절하지 않는다.
        """
        if key is not None:
            ws_key: Optional[str] = key
        elif workspace is not None:
            ws_key = os.path.normcase(str(workspace))
        else:
            ws_key = None
        if ws_key is not None and ws_key in self._active_ws:
            raise WorkspaceBusy(f"Already running in this repository: {ws_key}")
        own_claim = False
        claim = resume_claim
        if claim is None and resume_from_id is not None:
            claim = self.claim_resume(resume_from_id)
            own_claim = True
        try:
            from backend import system_load

            busy = None if paced else system_load.refusal()
            if busy is not None:
                raise TooManyRuns(system_load.busy_message(busy))
        except BaseException:
            if own_claim and claim is not None:
                claim.release()
            raise
        self._reserved += 1
        if ws_key is not None:
            self._active_ws.add(ws_key)
        return Reservation(self, ws_key, resume_claim=claim)

    def _factory(self):
        return getattr(self.app.state, "adapter_factory", build_adapter)

    def adapter_factory(self):
        """이 서버의 어댑터 공장(S11) — mock 인스턴스(NABLA_MOCK)면 mock. 노드 대화가 러너와 같은 어댑터로 돌게 밖에 내준다."""
        return self._factory()

    def _prune_handles(self) -> None:
        held = 0
        for n, (rid, h) in enumerate(reversed([(rid, h) for rid, h in self.handles.items() if h.done.is_set()])):
            held += len(h.events)
            if n and (n >= self.KEEP_DONE or held > self.KEEP_EVENTS):
                self.handles.pop(rid, None)

    def start(
        self,
        structure: dict[str, Any],
        query: str,
        mode: str,
        attachments: Optional[list[Path]] = None,
        workspace: Optional[Path] = None,
        workspace_meta: Optional[dict[str, Any]] = None,
        run_id: Optional[str] = None,
        resume_from: Optional[dict[str, Any]] = None,
        source: Optional[str] = None,  # 'chat' = 채팅 턴에서 시작한 run(재개가 계약을 승계)
        permission: str = "full",  # 실행 권한(D80) — full|edits|plan 에 조사 모드 research(D400)를 더한 단일 축
        network: Optional[bool] = None,  # run 을 시작한 쪽의 네트워크 선택(D402) — 노드가 안 정한 노드에 팀의 정책보다 먼저 적용된다
        session_tokens: Optional[dict[str, str]] = None,  # 노드 id → 심을 재개 열쇠(S11, Chat 의 다음 턴)
        platform_agent: Optional[str] = None,
        design_kind: Optional[str] = None,  # 설계 턴이 짓는 것(team | agent) — 서버가 아는 때만(D136)
        reservation: Optional["Reservation"] = None,  # `reserve()` 로 먼저 잡은 자리 — 없으면 여기서 잡는다
        models: Optional[list[dict[str, Any]]] = None,  # 호출부가 스레드에서 읽어 넘기면 루프가 파일 IO 를 안 한다
        # run 이 끝난 뒤(run.json 확정 뒤, 스트림의 `result` 전) 한 번 부르는 훅 — 결과 dict 를 받아 run.json 에 더할
        # 필드를 돌려준다(없으면 None). 설계 대화의 제작 턴이 답의 제안 블록을 저장하는 자리다(`platform_api.build_turn_hook`).
        after_run: Optional[Callable[[dict[str, Any]], Awaitable[Optional[dict[str, Any]]]]] = None,
        # 위임 Task 가 시작한 run 의 출처 `{task_id, connection, service}` — run.json · launch.json 의 `origin` 이 된다. 요청 본문이
        # 아니라 Task 경로(`tasks_api`)만 준다. 없으면 그 키 자체가 없다(옛 run 과 같은 모양).
        origin: Optional[dict[str, Any]] = None,
        # Chat 대화의 id — 기억의 암묵 과제(`chat:<id>`)가 같은 대화의 턴들을 잇는다(D175). 없으면 run 마다의 `run:<id>` 뿐이다.
        chat_session_id: Optional[str] = None,
        adapter_factory=None,  # 예약 실행이 호출별 전용 어댑터를 주입할 수 있다. 기본 서버 팩터리는 그대로다.
        admitted=None,         # `_launch` 가 작업 공간 예약 앞에서 마친 시작 문의 확인 결과 - 있으면 여기서는 예약과 문맥 만들기만 한다
        # Chat 입력창의 Approve everything(D520) — `"all"` 이면 이 run 의 모든 행동이 사람 승인을 기다린다(전역 승인 정책을 이 run 에서만 좁힌다). 없으면 종전 그대로
        approval_mode: Optional[str] = None,
        # Chat 입력창이 고른 칸(D520) — run.json 의 `chat_permission` 이 되어 재개가 같은 판정을 다시 한다(`chat_permissions.recheck`). 기록만 한다
        chat_permission: Optional[str] = None,
        # `/` 명령 턴(D533) — raw 노드의 프롬프트를 질문 글 그대로 짓는다(패스스루의 환경 꼬리도 없다). 서버가 조건을 잰 턴만 준다
        cli_command: bool = False,
        # Chat 이 다시 실은 앞 대화의 글자 수(D535) — `query` 의 앞머리다(`chat_replay.history_chars`). 러너가 argv 어댑터에 그 범위를 넘긴다
        replay_chars: Optional[int] = None,
        # 노드 id → MCP 를 잇지 못하는 폴백 후보에게 보낼 역할 프롬프트(D581) — 플랫폼 도구를 쥔 Del 턴에 Codex 폴백이 붙을 때 서버가 지어 준다(`TeamRunner._fallback_prompt`)
        fallback_prompts: Optional[dict[str, str]] = None,
        # 기억 주인(D580) — 이 run 이 읽고 쓰는 개인 기억의 열쇠(`memory_entries.owner_id`). None 은 이 설치의 로컬 주인이다. 재개는 기록의 값을 잇는다
        memory_owner: Optional[str] = None,
    ) -> str:
        # 앱 기본 시작 문(공개 이음매 — 없으면 지금과 같다): 모든 시작이 지나는 마지막 방어선이다(HTTP 가 아닌 시작자 — 분 틱 `Scheduler` — 와 앞으로 생길
        # 시작자까지). 거절은 `RunRefused` 이고, 슬롯 예약 · 작업 공간 · 파일 쓰기보다 먼저라 아무것도 남기지 않는다.
        run_id = run_id or uuid.uuid4().hex[:12]
        admission = getattr(self.app.state, "run_admission", None)
        spend = None                                  # 비용 문이 러너에 건네는 문맥 - 러너가 보내는 호출마다 실효 짝을 판정한다(없으면 종전과 같다)
        if admission is not None:
            spend = admission(structure=structure, query=query, mode=mode, source=source, permission=permission, origin=origin,
                              resume_from=resume_from, platform_agent=platform_agent, models=models, run_id=run_id,
                              adapter_factory=adapter_factory or self._factory(), chat_session_id=chat_session_id,
                              phase="start" if admitted is not None else "full", admitted=admitted)
        try:
            return self._start(structure, query, mode, attachments=attachments, workspace=workspace, workspace_meta=workspace_meta,
                               run_id=run_id, resume_from=resume_from, source=source, permission=permission, network=network,
                               session_tokens=session_tokens, platform_agent=platform_agent, design_kind=design_kind,
                               reservation=reservation, models=models, after_run=after_run, origin=origin,
                               chat_session_id=chat_session_id, adapter_factory=adapter_factory, spend=spend,
                               approval_mode=approval_mode, chat_permission=chat_permission, cli_command=cli_command,
                               replay_chars=replay_chars, fallback_prompts=fallback_prompts, memory_owner=memory_owner)
        except BaseException:
            if spend is not None:
                spend.rollback()                      # 예약을 얻은 뒤 시작이 거절됐다 - 풀린 승인은 닫는다
            raise

    def _start(self, structure, query, mode, *, attachments, workspace, workspace_meta, run_id, resume_from, source, permission, network,
               session_tokens, platform_agent, design_kind, reservation, models, after_run, origin, chat_session_id, adapter_factory,
               spend, approval_mode=None, chat_permission=None, cli_command=False, replay_chars=None, fallback_prompts=None,
               memory_owner=None) -> str:
        from backend.chat_permissions import MODE_VALUES
        from backend.memory.models import MemoryInvalid, check_owner_id

        if approval_mode not in (None, "all"):
            raise ValueError("approval_mode must be 'all' or absent")
        if chat_permission is not None and chat_permission not in MODE_VALUES:
            raise ValueError("chat_permission must be one of " + "|".join(MODE_VALUES))
        try:
            memory_owner = check_owner_id(memory_owner)
        except MemoryInvalid as exc:
            raise ValueError(str(exc)) from None
        # 워크스페이스 경합 가드: 두 run 이 같은 repo 에서 돌면 prepare_workspace 의
        # `git checkout -b` 가 첫 run 발밑에서 브랜치를 바꿔 D16 안전장치가 깨진다 — 그래서 서버 경로는
        # 브랜치를 만들기 **전에** reserve() 로 자리를 잡고 여기로 넘긴다(감사 S-7).
        if reservation is not None:
            res = reservation
        else:
            prev_id = resume_from.get("run_id") if isinstance(resume_from, dict) else None
            res = self.reserve(workspace, resume_from_id=prev_id if isinstance(prev_id, str) and prev_id else None, paced=swarm.paces_itself(structure))
        ws_key = res.ws_key
        resume_claim = res.resume_claim
        resume_request_id = res.resume_request_id
        # 알림 채널(D182) — 문맥은 관리자에 두고 호스트의 사건·완료 콜백으로 전달한다.
        notifier = getattr(getattr(self.app, "state", None), "notifier", None)
        alert_ctx = None
        watched: frozenset[str] = frozenset()
        if notifier is not None:
            from backend import notify_delivery

            watched = notify_delivery.APPROVAL_EVENTS
            try:
                alert_ctx = notify_delivery.run_context(structure, run_id=run_id, source=source, origin=origin,
                                                        platform_agent=platform_agent, resume_from=resume_from)
            except Exception as exc:  # noqa: BLE001
                _log.warning("run %s starts without alerts (%s)", run_id, type(exc).__name__)

        def on_event(event_type: str, data: dict[str, Any]) -> None:
            if alert_ctx is not None and event_type in watched:
                notifier.approval(alert_ctx, event_type, data)

        bundle = RunBundle(
            structure=structure, query=query, mode=mode, run_id=run_id, permission=permission, network=network,
            source=source, platform_agent=platform_agent, design_kind=design_kind,
            origin=origin, chat_session_id=chat_session_id, approval_mode=approval_mode, chat_permission=chat_permission,
            cli_command=bool(cli_command),
            replay_chars=replay_chars if isinstance(replay_chars, int) and not isinstance(replay_chars, bool) and replay_chars > 0 else None,
            fallback_prompts=dict(fallback_prompts) if fallback_prompts else None,
            memory_owner=memory_owner,
            resume_request_id=resume_request_id,
        )
        # 승인 대기열에 이 run 을 묶는다(D520) — Approve everything 이면 그 run 의 행동을 모두 `all` 로 재고, Chat 의 run 이면 승인 기록 · 감사에 대화 id 를 싣는다
        binder = getattr(self.approvals, "bind_run", None)
        releaser = getattr(self.approvals, "release_run", None)
        if callable(binder) and (approval_mode or chat_session_id):
            binder(run_id, mode=approval_mode, conversation=chat_session_id)

        def on_started(handle: RunHandle) -> None:
            if resume_request_id:
                handle.resume_request_id = resume_request_id
            self.handles[run_id] = handle
            self._prune_handles()
            res.hand_over()  # 슬롯은 핸들이 세고 작업 공간은 완료 때 푼다

        def on_finished() -> None:
            if ws_key is not None:
                self._active_ws.discard(ws_key)
            if resume_claim is not None:
                resume_claim.release()
            self.memory_keys.revoke_run(run_id)
            if callable(releaser):
                releaser(run_id)
            if spend is not None and spend.scope == "run":          # `run` 범위 승인은 이 run 하나의 것 - 끝나면 정산하고 남은 몫을 돌려준다(스레드에서)
                finish = asyncio.ensure_future(asyncio.to_thread(spend.finish))
                bg = getattr(self.app.state, "bg_tasks", None)
                if bg is not None:
                    bg.add(finish)
                    finish.add_done_callback(bg.discard)
            handle = self.handles[run_id]
            if handle.run_dir is not None:
                from backend import session_state

                session_state.run_finished(Path(handle.run_dir))
            if alert_ctx is not None and isinstance(handle.result, dict):
                notifier.run_ended(alert_ctx, handle.result)

        try:
            bindings = LocalRunBindings(
                adapter_factory=adapter_factory or self._factory(), approvals=self.approvals,
                memory_keys=self.memory_keys, on_started=on_started, on_finished=on_finished,
                attachments=attachments, workspace=workspace, workspace_meta=workspace_meta,
                resume_from=resume_from, session_tokens=session_tokens, models=models, after_run=after_run,
                bg_tasks=getattr(self.app.state, "bg_tasks", None),
                event_cb=on_event, spend=spend,
            )
            self.exec_host.start(bundle, bindings)
        except BaseException:
            res.release()  # 러너를 못 만들면 슬롯·작업 공간을 돌려준다
            if callable(releaser):
                releaser(run_id)
            raise
        return run_id


class ResumeClaim:
    """체크포인트 하나(`source_run_id`)의 재개 자리 — 같은 체크포인트의 중복 재개 실행을 막는다(UI-2).

    실행이 시작되면 완료(`on_finished`) 때 풀고, 시작 전에 거절·실패하면 `release()` 로 즉시 돌려준다.
    두 번 불러도 한 번만 돌려준다.
    """

    def __init__(self, manager: "RunManager", source_run_id: str, *, request_id: Optional[str] = None):
        self.manager = manager
        self.source_run_id = source_run_id
        self.request_id = request_id
        self._live = True

    def release(self) -> None:
        if self._live:
            self._live = False
            if self.manager._active_resumes.get(self.source_run_id) is self:
                self.manager._active_resumes.pop(self.source_run_id, None)


class Reservation:
    """`RunManager.reserve()` 가 잡은 실행 한 자리(동시 실행 슬롯 + 작업 공간 키 + 재개 체크포인트 자리).

    run 을 시작하면 `hand_over()` — 슬롯은 핸들이 세고 작업 공간 키와 재개 자리는 run 이 끝날 때 풀린다. 시작 전에 실패하면
    `release()` 로 모두 돌려준다. 두 번 불러도 한 번만 돌려준다.
    """

    def __init__(self, manager: "RunManager", ws_key: Optional[str], *, resume_claim: Optional[ResumeClaim] = None):
        self.manager = manager
        self.ws_key = ws_key
        self.resume_claim = resume_claim
        self._live = True

    @property
    def resume_request_id(self) -> Optional[str]:
        return self.resume_claim.request_id if self.resume_claim is not None else None

    def hand_over(self) -> None:
        if self._live:
            self._live = False
            self.manager._reserved -= 1

    def release(self) -> None:
        if self._live:
            self._live = False
            self.manager._reserved -= 1
            if self.ws_key is not None:
                self.manager._active_ws.discard(self.ws_key)
            if self.resume_claim is not None:
                self.resume_claim.release()


class TooManyRuns(RuntimeError):
    """이 PC 가 바빠 새 run 을 받지 않는다(D568, 옛 동시 실행 상한 D114) — 429 로 변환된다. 분 틱(`Scheduler`)은 다음 틱에 다시 해 본다."""


class WorkspaceBusy(RuntimeError):
    """같은 워크스페이스에서 이미 실행 중 — 409 로 변환된다."""


class ResumeBusy(RuntimeError):
    """같은 체크포인트에서 이미 재개 실행 중 — 409 로 변환된다."""


class RunRefused(RuntimeError):
    """앱 기본 시작 문(`app.state.run_admission`)이 거절한 시작 — 어댑터 호출 0 · 스크래치 0 · run 파일 0. 문을 심은 쪽이 던진다.

    비용 문(`spend_gate.admit`)은 사유가 먼저인 닫힌 `code`(`needs_cost_approval` · `cost_bound_unavailable` · `daily_cap_reached` · `estimate_grew`)와 HTTP `status`,
    승인 카드가 보이는 `payload` 를 싣는다 — 서버의 예외 처리기(`main.py`)가 그대로 응답으로 옮긴다. 메시지만 준 거절(내부판의 모두 거절하는 문)은 403 이다.
    """

    def __init__(self, message: str = "", *, code: str = "refused", status: int = 403, payload: Optional[dict[str, Any]] = None):
        super().__init__(message)
        self.code, self.status, self.payload = code, status, dict(payload or {})

    def body(self) -> dict[str, Any]:
        """HTTP 응답 본문 - `detail`(표시 문장)이 먼저고 닫힌 `code` 와 승인 카드의 칸이 이어진다. `needs_cost_approval` 은 `status` 칸도 같은 낱말이다(CLI PRD §4.9)."""
        body: dict[str, Any] = {"detail": str(self), "code": self.code, **self.payload}
        if self.code == "needs_cost_approval":
            body["status"] = "needs_cost_approval"
        return body


# 하트비트가 이 시간 넘게 안 갱신되면 죽은 프로세스로 본다. 노드 하나가 오래 걸려도
# `_write_heartbeat` 가 진행 이벤트마다(1초 스로틀) 파일을 만지므로 살아 있으면 갱신된다.
# 다만 진행을 아예 안 흘리는 어댑터(claude·codex)는 노드 경계에서만 갱신되므로 넉넉히 잡는다.
LIVE_RUN_STALE_SECONDS = 900.0

# 끝난 run 폴더의 기억(D642) — `run.json` 이 생긴 폴더는 다시 도는 run 이 되지 않는다(재개는 새 run 폴더를 만들고, 지우기는 폴더째 지운다). 3초 폴링이 두 번씩
# (`/runs/active` · `/session-state`) 모든 run 폴더를 다시 보던 것을, 끝난 폴더는 이름만 보고 지나가게 한다. 기억은 이 프로세스의 것이고 뿌리(`runs` 폴더)마다
# 따로다. `FULL_RESCAN_SECONDS` 마다 통째로 버려 다음 훑기가 모든 폴더를 다시 본다 - 기억이 틀릴 수 있는 길(같은 경로의 폴더를 지우고 다시 만든다)도 그 안에 바로잡힌다.
FULL_RESCAN_SECONDS = 30.0
_finished_dirs: dict[str, tuple[float, set[str], dict[str, int], set[str]]] = {}
_finished_lock = threading.Lock()


def _live_heartbeats(runs: Path) -> list[Path]:
    """`runs/<날짜>/run_<id>/live.json` 중 그 폴더에 `run.json` 이 아직 없는 것 — 옛 `Path.glob("*/run_*/live.json")` 과 같은 뜻이고
    `storage.iter_run_json` 처럼 `os.scandir` 로 훑는다(glob 의 세 배 남짓, 5,000 폴더 204 → 66ms 실측). 이름 비교는 glob 처럼 Windows 에서만 대소문자를 가리지 않는다."""
    key = os.path.normcase(os.path.abspath(runs))
    now = time.monotonic()
    with _finished_lock:
        hit = _finished_dirs.get(key)
        if hit is None or now - hit[0] >= FULL_RESCAN_SECONDS:
            hit = (now, set(), {}, set())
            _finished_dirs[key] = hit
        _, finished, days, candidates = hit
        # 새 CLI 실행은 날짜 폴더가 바뀔 때 발견하고 아직 안 끝난 폴더만 매번 확인한다.
        for day in storage._subdirs(runs):
            try:
                stamp = day.stat().st_mtime_ns
            except OSError:
                continue
            if days.get(day.path) == stamp:
                continue
            days[day.path] = stamp
            for row in storage._subdirs(day.path):
                if os.path.normcase(row.name).startswith("run_") and row.path not in finished:
                    candidates.add(row.path)
        found = []
        for folder in tuple(candidates):
            if os.path.exists(os.path.join(folder, "run.json")):
                candidates.remove(folder)
                finished.add(folder)
                continue
            beat = os.path.join(folder, "live.json")
            if os.path.exists(beat):
                found.append(Path(beat))
    return found


def _disk_live_runs(seen: set[str], *, recover_orphans: bool = True) -> list[dict[str, Any]]:
    """디스크 하트비트(`runs/*/run_*/live.json`)로 도는 런 — **CLI 런의 유일한 창**.

    서버가 띄운 런은 메모리 핸들로 보이지만 `nabla` CLI 는 별개 프로세스라 거기 없다.
    run.json 은 종료 시 1회만 쓰이므로, 그 사이를 이 파일이 메운다. 서버가 꺼져 있어도
    CLI 는 그대로 돌고(설계상 독립), 서버가 켜지면 도는 런이 바로 보인다.

    살았는지는 하트비트가 적은 **소유 프로세스의 신원**(pid·기동 시각, 2차 감사 V2-S-3)으로 먼저 판정한다 — 죽었으면
    도는 run 이 아니고(예전엔 강제 종료된 서버의 run 이 15분 동안 `source=cli` 로 보였다), 시작 조건이 남아 있으면
    재개할 수 있게 닫는다(`run_recovery.recover`). 살아 있으면 조용한 노드가 길어도 보인다. 신원이 없는 옛 하트비트만
    mtime 신선도로 본다 — 프로세스가 죽으면 live.json 을 지울 기회가 없다.

    하트비트를 **못 읽어도**(잘린 빈 파일·NUL·JSON 이 아닌 것) 소유자가 죽었는지는 `launch.json` 이 안다 — 그 run 은 닫는다.
    예전엔 이 갈래가 그냥 건너뛰어, 하트비트를 쓰는 순간 강제로 끝난 run 이 복구되지 않은 채 남았다(비원자 쓰기 시절의 잘린
    파일). 소유자가 살아 있거나 모르면 이번 조회에서만 빼고 닫지 않는다.
    """
    from backend import procinfo, run_recovery

    def close_if_orphaned(run_dir: Path) -> None:
        if not recover_orphans:                 # 다른 컴퓨터의 Agent Hub 는 진행 중인 것만 읽는다
            return
        try:
            run_recovery.recover(run_dir)          # 죽은 게 확인된 소유자만 닫는다(그 판정은 recover 안에 있다)
        except Exception as exc:  # noqa: BLE001 — 복구 실패가 목록을 죽이면 안 된다
            _log.warning("could not recover %s (%s: %s)", run_dir.name, type(exc).__name__, exc)

    out: list[dict[str, Any]] = []
    now = time.time()

    def beat_mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0                             # 훑은 뒤 지워졌다 - 아래 읽기가 건너뛴다

    # 끝난 폴더는 훑기에서 이미 빠졌다(D642) - 정렬 · 50 상한은 아직 안 끝난 하트비트에만 건다
    paths = sorted(_live_heartbeats(storage.runs_dir()), key=beat_mtime, reverse=True)[:50]
    for p in paths:
        if p.parent.name.removeprefix("run_") in seen:
            continue              # 이 서버가 돌린다 — 노드가 만 개인 하트비트를 3초마다 풀지 않는다
        try:
            mtime = p.stat().st_mtime
            if (p.parent / "run.json").exists():
                continue  # 끝난 런(정리 못 하고 죽은 경우) — 진행 중으로 보이면 안 된다
        except OSError:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = None      # 쓰다 만 하트비트 — 아래에서 내용 없이 소유자만 가린다
        if not isinstance(d, dict):
            close_if_orphaned(p.parent)
            continue
        if d.get("run_id") in seen:
            continue
        owner = procinfo.alive(d.get("pid"), d.get("pid_started_at"), d.get("pid_platform"))
        if owner is False:
            close_if_orphaned(p.parent)
            continue
        if owner is None and now - mtime > LIVE_RUN_STALE_SECONDS:
            continue
        started = d.get("started_at")
        d["elapsed"] = round(now - started, 1) if isinstance(started, (int, float)) else None
        d["source"] = "cli"      # 화면이 서버 런과 구분할 수 있게(배지 등)
        # 서버 런과 같은 모양 — 옛 하트비트에는 노드 상태가 없으니 빈 값으로 채운다(소비자가 키 부재를
        # 견딜 필요가 없게, 검토 루프 1 #8)
        d.setdefault("nodes", {})
        d.setdefault("waiting", [])
        out.append(d)
    return out


# CLI 런의 `live.json` 하트비트가 이보다 오래 안 움직였으면 끝난(또는 죽은) 것으로 본다 — 진행 조각을
# 흘리는 어댑터는 초 단위로 갱신하고, 노드 경계에서만 갱신하는 어댑터도 러너가 이벤트마다 만진다.
EVENTS_DONE_HEARTBEAT_SECONDS = 30.0
_DONE_RUN_STATUSES = storage.DONE_RUN_STATUSES   # 공용 집합(S11) — node_chat.run_is_terminal 과 같은 어휘


def run_dir_of(handles: dict[str, Any], run_id: str) -> Optional[Path]:
    """run 폴더 — 진행 중이면 run.json 이 아직 없으므로 핸들이 먼저이고, 없으면 폴더 글롭으로 찾는다."""
    h = handles.get(run_id)
    if h is not None:
        if run_dir := getattr(h, "run_dir", None) or getattr(h.runner, "run_dir", None):
            return Path(run_dir)
    if not storage.valid_run_id(run_id):
        return None      # `*`·`?`·`[`·구분자가 든 id 가 글롭으로 다른 run 의 폴더를 집지 않게(감사 S-17)
    hits = sorted(storage.runs_dir().glob(f"*/run_{run_id}"))
    return hits[-1] if hits else None


def _run_is_done(run_id: str, run_dir: Optional[Path], handles: dict[str, Any]) -> bool:
    """`/runs/{id}/events` 의 `done` — 메모리 핸들 → run.json 상태 → 하트비트 순으로 판정한다.

    서버가 띄운 런은 핸들이 정본이다. `nabla` CLI 런은 핸들이 없으므로(별개 프로세스) 예전엔 언제나
    `done: true` 라 Runs 탭이 진행 중인 CLI 런의 타임라인 폴링을 첫 페이지에서 멈췄다(검토 루프 2 #8).
    run.json 이 종결 상태면 끝, 없으면 `live.json` 이 최근에 움직였는지로 본다.
    """
    h = handles.get(run_id) if handles else None
    if h is not None:
        return bool(h.done.is_set())
    if run_dir is None:
        return True
    rj = run_dir / "run.json"
    if rj.is_file():
        try:
            status = run_record.status(rj)
        except (OSError, ValueError):
            return True
        return status in _DONE_RUN_STATUSES or status is None
    hb = run_dir / "live.json"
    try:
        beat = json.loads(hb.read_text(encoding="utf-8")) if hb.is_file() else None
    except (OSError, json.JSONDecodeError, ValueError):
        beat = None
    if isinstance(beat, dict):
        from backend import procinfo

        owner = procinfo.alive(beat.get("pid"), beat.get("pid_started_at"), beat.get("pid_platform"))   # 소유 프로세스 신원이 먼저(V2-S-3)
        if owner is not None:
            return not owner
    try:
        if hb.is_file() and (time.time() - hb.stat().st_mtime) <= EVENTS_DONE_HEARTBEAT_SECONDS:
            return False
    except OSError:
        pass
    return True


# 이벤트 로그 커서(감사 S-16) — 로그 파일마다 "줄 번호 → 그 줄이 시작하는 바이트 위치" 몇 개. Runs 탭은 1.5초마다 `next`
# 를 넘겨 이어 읽는데, 예전엔 매 폴링이 0번째 줄부터 다시 세어 로그가 길수록 폴링 한 번이 O(전체)였다.
# 로그는 append-only 다(D108, 불변식 5) — 그래도 파일이 캐시한 위치보다 짧아졌으면 캐시를 버린다.
_EVENT_CURSORS: "OrderedDict[str, dict[int, int]]" = OrderedDict()
_EVENT_CURSOR_FILES = 64       # 기억하는 로그 파일 수(LRU)
_EVENT_CURSORS_PER_FILE = 8    # 파일당 커서 수 — 같은 run 을 두 화면이 다른 위치에서 읽어도 서로 밀어내지 않게
_EVENT_CURSORS_LOCK = threading.Lock()


def _cursor_near(key: str, since: int) -> tuple[int, int]:
    with _EVENT_CURSORS_LOCK:
        known = _EVENT_CURSORS.get(key) or {}
        best = max((ln for ln in known if ln <= since), default=None)
        return (best, known[best]) if best is not None else (0, 0)


def _remember_cursor(key: str, line_no: int, offset: int) -> None:
    with _EVENT_CURSORS_LOCK:
        known = _EVENT_CURSORS.setdefault(key, {})
        known[line_no] = offset
        while len(known) > _EVENT_CURSORS_PER_FILE:
            known.pop(min(known))
        _EVENT_CURSORS.move_to_end(key)
        while len(_EVENT_CURSORS) > _EVENT_CURSOR_FILES:
            _EVENT_CURSORS.popitem(last=False)


def read_event_log_page(path: Path, since: int, limit: int) -> tuple[list[dict[str, Any]], int, bool]:
    """`events.ndjson` 의 `since` 번째 줄부터 이벤트를 최대 `limit` 개, 다음 커서(줄 번호), 그리고 뒤에 더 읽을
    완결 줄이 남았는지(`has_more`)를 돌려준다.

    - 커서는 **줄 번호**다. 완결됐는데 JSON 이 아닌 줄은 건너뛰되 커서는 넘긴다 — 예전 `since + len(events)` 는 건너뛴
      줄만큼 커서가 뒤처져 다음 폴링이 같은 이벤트를 다시 냈다(감사 S-17).
    - 줄바꿈으로 끝나지 않은 마지막 줄은 러너가 아직 쓰는 중이다 — 소비하지 않고 멈춘다(다음 폴링이 완성본을 읽는다).
    - 없는 파일·빈 파일은 `([], since, False)` 다(예전엔 빈 파일에서 UnboundLocalError 로 500).
    - `has_more` 는 실행 종료(`done`)와 분리된 페이지 소진 신호다(UI-1) — 페이지를 채워 멈춘 경우에만 한 줄을 엿보아
      완결된 다음 줄이 있을 때만 참이다(딱 `limit` 줄로 끝난 파일이나 쓰는 중인 마지막 줄은 거짓).
    """
    events: list[dict[str, Any]] = []
    if limit <= 0:
        return events, since, False
    try:
        fh = path.open("rb")
    except FileNotFoundError:
        return events, since, False
    key = str(path)
    has_more = False
    with fh:
        line_no, offset = _cursor_near(key, since)
        try:
            if os.fstat(fh.fileno()).st_size < offset:
                line_no, offset = 0, 0
        except OSError:
            line_no, offset = 0, 0
        fh.seek(offset)
        hit_eof = False
        while len(events) < limit:
            raw = fh.readline()
            if not raw.endswith(b"\n"):
                hit_eof = True
                break                                  # 끝(빈 bytes) 또는 쓰는 중인 줄
            if line_no >= since:
                try:
                    ev = json.loads(raw)
                except ValueError:                     # JSONDecodeError·UnicodeDecodeError — 깨진 줄은 건너뛴다
                    ev = None
                if isinstance(ev, dict):
                    events.append(ev)
            line_no += 1
            offset += len(raw)
        if not hit_eof:
            has_more = fh.readline().endswith(b"\n")
    if line_no < since:
        return events, since, False                    # 파일이 아직 `since` 까지 자라지 않았다
    _remember_cursor(key, line_no, offset)
    return events, line_no, has_more


def read_event_log(path: Path, since: int, limit: int) -> tuple[list[dict[str, Any]], int]:
    """`read_event_log_page` 의 호환 2-튜플 래퍼(`(events, next)`)."""
    events, line_no, _ = read_event_log_page(path, since, limit)
    return events, line_no


# 정상 종료 때 도는 run 이 `stopped` 로 닫히기를 기다리는 시간(감사 S-13)
SHUTDOWN_STOP_TIMEOUT = 10.0


async def _shutdown_runs_and_terminals(manager: "RunManager", timeout: float = SHUTDOWN_STOP_TIMEOUT) -> None:
    """정상 종료 때 도는 run 에 정지를 걸고(run.json 이 `stopped` 로 남는다) 잠깐 기다린 뒤 터미널을 전량 회수한다."""
    from backend.terminal import registry as term_registry

    live = [h for h in list(manager.handles.values()) if not h.done.is_set()]
    for h in live:
        if h.runner is not None:
            try:
                h.runner.request_stop()
            except Exception as exc:  # noqa: BLE001
                _log.warning("could not stop run %s on shutdown: %s", h.run_id, exc)
    if live:
        try:
            await asyncio.wait_for(asyncio.gather(*(h.done.wait() for h in live)), timeout=timeout)
        except asyncio.TimeoutError:
            _log.warning("%d run(s) did not stop within %.0fs of shutdown", sum(not h.done.is_set() for h in live),
                         timeout)
    term_registry.close_all()
    approvals = getattr(manager, "approvals", None)
    if approvals:
        approvals.close()
