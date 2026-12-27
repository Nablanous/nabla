"""같은 프로세스의 실행을 run 단위 로컬 호스트로 감싼다.

서버의 기존 생성·후처리 순서를 옮겼다. CLI와 그래프 엔진은 그대로다.
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from backend import db, design_assistant, run_record, self_address, storage, task_checkpoints
from backend.exec_host import RunBundle

if TYPE_CHECKING:
    from backend.run_manager import RunHandle

_log = logging.getLogger("nabla.run_manager")
AfterRun = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]


@dataclass
class LocalRunBindings:
    """호스트 안에만 남는 경로·벤더 열쇠·서비스·콜백. 직렬화하지 않는다."""

    adapter_factory: Callable
    approvals: Any
    memory_keys: Any
    on_started: Callable[[RunHandle], None]
    on_finished: Callable[[], None]
    attachments: list[Path] | None = None
    workspace: Path | None = None
    workspace_meta: dict[str, Any] | None = None
    resume_from: dict[str, Any] | None = None
    session_tokens: dict[str, str] | None = None
    models: list[dict[str, Any]] | None = None
    after_run: AfterRun | None = None
    bg_tasks: set[asyncio.Task] | None = None
    event_cb: Callable[[str, dict[str, Any]], None] | None = None
    spend: Any = None      # 비용 문이 건넨 문맥(`spend_gate.RunSpend`) - 없으면 러너는 호출을 판정하지 않는다(CLI · 시험)


async def _drain_step_checkpoints(cp_tasks: set[asyncio.Task]) -> None:
    """`node_end` 마다 띄운 단계 체크포인트 쓰기(`cp_tasks`)를 다 기다린다 - 종료 신호(`_finish_once`)가 체크포인트보다 앞서지 않게.
    기다리는 사이 새로 붙은 쓰기(취소 중에 끝난 노드)도 기다린다. 도중에 취소가 들어오면 쓰기를 끊지 않고 마저 기다린 뒤
    취소를 다시 올린다(`_record` 와 같은 규칙). 쓰기의 실패는 `_write_cp` 가 삼키고, 여기의 `return_exceptions` 는 취소된 쓰기만 걸러 낸다."""
    cancelled: asyncio.CancelledError | None = None
    while cp_tasks:
        batch = tuple(cp_tasks)
        pending = asyncio.gather(*batch, return_exceptions=True)
        while not pending.done():
            try:
                await asyncio.shield(pending)
            except asyncio.CancelledError as exc:
                cancelled = cancelled or exc
        # 쓰기가 이미 다 끝났으면 gather가 즉시 끝나 discard 콜백이 실행될 틈이 없다. 이번 묶음만 직접 비운다.
        cp_tasks.difference_update(batch)
    if cancelled is not None:
        raise cancelled


class LocalExecHost:
    def __init__(self, *, runner_factory: Callable | None = None):
        self._runner_factory = runner_factory

    def capabilities(self) -> dict[str, bool]:
        # 전송로의 지원 여부다. 개별 하네스의 능력·권한 정책을 대신하지 않는다.
        return {"headless": True, "pty": True, "input": True, "resize": True}

    def start(self, bundle: RunBundle, bindings: LocalRunBindings) -> RunHandle:
        from backend.run_manager import RunHandle

        structure, query, mode, run_id = bundle.structure, bundle.query, bundle.mode, bundle.run_id
        permission, source = bundle.permission, bundle.source
        platform_agent, design_kind = bundle.platform_agent, bundle.design_kind
        origin, chat_session_id = bundle.origin, bundle.chat_session_id
        attachments, workspace = bindings.attachments, bindings.workspace
        workspace_meta, resume_from = bindings.workspace_meta, bindings.resume_from
        session_tokens, models, after_run = bindings.session_tokens, bindings.models, bindings.after_run
        handle = RunHandle(run_id)
        origin_task_id = origin.get("task_id") if isinstance(origin, dict) else None
        cp_tasks: set[asyncio.Task] = set()

        def _schedule_step_checkpoint(ev_data: dict[str, Any]) -> None:
            if not isinstance(origin_task_id, str) or not origin_task_id:
                return
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return

            async def _write_cp() -> None:
                try:
                    await asyncio.to_thread(
                        task_checkpoints.record_run_step_checkpoint,
                        origin_task_id,
                        run_id=run_id,
                        event=ev_data,
                        structure=structure,
                    )
                except Exception as exc:  # noqa: BLE001 — 체크포인트 기록 실패가 실행을 깨뜨리지 않는다
                    _log.debug("step checkpoint skipped for run %s (%s: %s)", run_id, type(exc).__name__, exc)

            t = loop.create_task(_write_cp())
            cp_tasks.add(t)
            t.add_done_callback(cp_tasks.discard)

        def cb(event_type: str, data: dict[str, Any]) -> None:
            # 출력 조각은 러너의 `node_output` **하나**로만 흐른다. 예전엔 여기서 `node_progress` 로
            # 복제하고 progress_cb 로 한 번 더 실어 화면에 같은 줄이 세 번 찍혔다(검토 루프 3 #1).
            # 어댑터 스트리밍은 러너의 `_output_sink` 가 켠다 — progress_cb 와 무관하다.
            handle.last_event_at = datetime.now(timezone.utc)
            handle.append_event({"event": event_type, **data})
            if event_type == "node_end":
                _schedule_step_checkpoint(dict(data))
            if bindings.event_cb is not None:
                bindings.event_cb(event_type, data)

        runner_factory = self._runner_factory
        if runner_factory is None:
            from backend.executor.team_runner import TeamRunner

            runner_factory = TeamRunner
        runner = runner_factory(
            structure, query,
            registry_dir=storage.registry_dir(), runs_root=storage.runs_dir(),
            adapter_factory=bindings.adapter_factory, models=models if models is not None else storage.list_models(),
            mode=mode, run_id=run_id, event_cb=cb, progress_cb=None,
            attachments=attachments,
            workspace=workspace,
            resume_from=resume_from,
            permission=permission,
            network=bundle.network,
            human_policy="wait",   # 서버는 승인 API(/runs/{id}/nodes/{node}/approve)를 기다린다(D108)
            # PTY 노드의 턴 훅 · claude 승인 훅 · 기억 다리가 이 서버로 온다(S9) — 훅은 러너가 argv 로 주입하고 `POST /api/terminals/{sid}/turn` 에 닿는다.
            # 자기 주소를 모르면 None 이다 — 다른 포트의 서버(상주 :8000)로 짐작하지 않고 러너가 그 기능들을 닫는다(`self_address`).
            api_base=self_address.own_base(),
            # mock 인스턴스(NABLA_MOCK=1)는 pty 기본 노드에도 터미널을 안 띄운다(S10) — Playwright 가 Run 을 누르는 자리다.
            mock_headless=bool(os.environ.get("NABLA_MOCK")),
            session_tokens=session_tokens,
            approval_request=bindings.approvals.authorize,
            approval_keys=bindings.approvals,
            memory_keys=bindings.memory_keys,
        )
        # 설계 턴의 종류와 중지 범위 판정에 쓸 출처를 기존 엔진에 알린다.
        # (`TeamRunner._query_tails`). 도구 없는 실행체는 노드에 플랫폼 가상 MCP 가 없어 이것이 유일한 신호다.
        runner.platform_agent = platform_agent
        runner.source = source
        runner.design_kind = design_kind
        # 설계 어시스턴트의 러너 칸(`design_assistant.TurnProfile`) - 묶음의 불투명 꼬리표로 이음매에 묻는다. 프로세스 안 공급자일 때만 값이 있고, 꼬리표가 없거나
        # 바깥 · 원격 공급자면 None(특권 없음)이다. 묶음(`RunBundle`)에는 싣지 않는다 - 원격 실행 호스트는 프로세스 안 공급자가 없어 같은 None 이다
        runner.assistant_profile = design_assistant.turn_profile_for(platform_agent, design_kind)
        runner.chat_session_id = chat_session_id
        runner.memory_owner = bundle.memory_owner
        runner.resume_request_id = bundle.resume_request_id
        if bundle.approval_mode == "all":
            runner.tighten_approvals()   # Chat 의 Approve everything(D520) — 승인 대기열은 `RunManager._start` 가 같은 run 을 묶는다
        runner.chat_permission = bundle.chat_permission
        runner.cli_command = bundle.cli_command
        runner.replay_chars = bundle.replay_chars
        runner.fallback_prompts = dict(bundle.fallback_prompts or {})
        runner.spend = bindings.spend
        if origin:
            runner.audit_actor = {"type": "connection", "id": origin.get("connection", "task")}
            runner.origin = dict(origin)   # `_build_run_json` 이 run.json 에 싣는다
        handle.runner = runner
        handle.run_dir = getattr(runner, 'run_dir', None)
        bindings.on_started(handle)

        from backend import run_recovery

        # 서버 이벤트 루프를 막지 않으려고 시작 시점의 워크스페이스 전체 스캔은 `_go()` 안의
        # 스레드(`runner._prepare_verification_baseline()`)로 넘기고 launch.json 만 먼저 기록한다.
        run_recovery.write_launch(runner, kind="server", workspace_meta=workspace_meta, source=source,
                                  platform_agent=platform_agent, origin=origin, pin_baseline=False)

        async def _record(fields: dict[str, Any]) -> None:
            """run.json 사후 기록 — 스레드에서(루프를 막지 않게, 감사 S-16). 실패해도 run 의 결과는 바뀌지 않는다(S-10):
            완주한 run 이 WS 결과로 `failed` 가 되던 자리다. 못 적은 필드는 메모리 결과에만 얹고 경고를 남긴다.
            이미 시작한 디스크 쓰기 도중 취소가 들어오면 그 쓰기 결과를 회수해 handle.result 와 디스크를 맞춘 뒤 취소를 전파한다."""
            fut = asyncio.ensure_future(asyncio.to_thread(storage.update_run, run_id, fields))
            cancelled: asyncio.CancelledError | None = None
            while not fut.done():
                try:
                    handle.result = await asyncio.shield(fut)
                    break
                except asyncio.CancelledError as exc:
                    cancelled = cancelled or exc
                except Exception as exc:  # noqa: BLE001
                    _log.warning("run %s finished but run.json could not be updated (%s: %s)",
                                 run_id, type(exc).__name__, exc)
                    if isinstance(handle.result, dict):
                        handle.result = {**handle.result, **fields}
                    break
            else:
                try:
                    handle.result = fut.result()
                except Exception as exc:  # noqa: BLE001
                    _log.warning("run %s finished but run.json could not be updated (%s: %s)",
                                 run_id, type(exc).__name__, exc)
                    if isinstance(handle.result, dict):
                        handle.result = {**handle.result, **fields}
            if cancelled is not None:
                raise cancelled

        def _finalize_cancelled_result() -> None:
            """취소된 실행의 결과·run.json·live.json 을 확정한다(시작 전 취소 포함)."""
            final = getattr(runner, "final_result", None)
            if isinstance(final, dict):
                handle.result = final
            else:
                run_dir = getattr(runner, "run_dir", None)
                if run_dir is not None:
                    try:
                        loaded = run_record.read(Path(run_dir) / "run.json")
                        if isinstance(loaded, dict):
                            handle.result = loaded
                    except (OSError, ValueError):
                        pass
                if handle.result is None:
                    doc: dict[str, Any]
                    if hasattr(runner, "_build_run_json"):
                        try:
                            runner.status = "stopped"
                            runner._interrupted = True
                            if getattr(runner, "resolved_final", None) is None:
                                runner.resolved_final = getattr(runner, "final_output", None)
                            if hasattr(runner, "_preserve_unreached_resume_checkpoints"):
                                runner._preserve_unreached_resume_checkpoints()
                            doc = runner._build_run_json("", 0.0)
                        except Exception:  # noqa: BLE001
                            doc = {
                                "run_id": run_id,
                                "status": "stopped",
                                "outcome": {"interrupted": True},
                                "structure": structure,
                                "query": query,
                                "mode": mode,
                                "node_executions": [],
                                **({"source": source} if source else {}),
                                **({"platform_agent": platform_agent} if source and platform_agent else {}),
                                **({"origin": dict(origin)} if origin else {}),
                            }
                    else:
                        doc = {
                            "run_id": run_id,
                            "status": "stopped",
                            "outcome": {"interrupted": True},
                            "structure": structure,
                            "query": query,
                            "mode": mode,
                            "node_executions": [],
                            **({"source": source} if source else {}),
                            **({"platform_agent": platform_agent} if source and platform_agent else {}),
                            **({"origin": dict(origin)} if origin else {}),
                        }
                    if run_dir is not None:
                        try:
                            from backend import atomic_io

                            Path(run_dir).mkdir(parents=True, exist_ok=True)
                            atomic_io.write_text(Path(run_dir) / "run.json", run_record.dumps(doc))
                        except OSError:
                            pass
                    handle.result = doc
            # 러너가 취소 도중 하트비트를 못 지웠더라도(대역 러너·시작 전 취소 등) 태스크 종료 시 라이브 표지를 남기지 않는다.
            run_dir = getattr(runner, "run_dir", None)
            if run_dir is not None:
                try:
                    (Path(run_dir) / "live.json").unlink(missing_ok=True)
                except OSError:
                    pass

        finished = False

        def _finish_once() -> None:
            nonlocal finished
            if finished:
                return
            finished = True
            try:
                bindings.on_finished()
            finally:
                handle.done.set()
                handle.changed.set()
                handle.release_runner_if_idle()

        async def _go():
            try:
                try:
                    handle.result = await runner.run()
                except asyncio.CancelledError:
                    _finalize_cancelled_result()
                    raise
                except Exception as exc:  # noqa: BLE001
                    handle.append_event({"event": "run_error", "error": str(exc)})
                    handle.result = {"run_id": run_id, "status": "failed", "error": str(exc)}
                    return
                if source:  # 채팅 run 재개가 계약을 승계하게 영속화(적대리뷰 [9])
                    await _record({"source": source, **({"platform_agent": platform_agent} if platform_agent else {})})
                if after_run is not None and isinstance(handle.result, dict):
                    # 사후 훅 — 실패해도 run 의 결과는 바뀌지 않는다(`_record` 와 같은 규칙). 스트림의 `result` 가 나가기 전에
                    # 끝나므로 화면은 훅의 결과(예: 제작 턴의 저장)까지 담긴 run 을 받는다.
                    try:
                        extra = await after_run(dict(handle.result))
                    except Exception as exc:  # noqa: BLE001
                        _log.warning("run %s finished but its after-run hook failed (%s: %s)",
                                     run_id, type(exc).__name__, exc)
                        extra = None
                    if extra:
                        await _record(extra)
                if workspace is not None:  # 실행 후 변경 diff 를 run.json 에 기록(D16)
                    from backend.workspace import workspace_diff

                    try:
                        diff = await asyncio.to_thread(workspace_diff, workspace)
                    except Exception as exc:  # noqa: BLE001 — git 이 실패해도 run 은 끝났다
                        diff = {"diff_error": f"{type(exc).__name__}: {exc}"[:300]}
                    ws_info = {**(workspace_meta or {}), **diff}
                    if runner._worktrees:      # 노드별 worktree 경로(D108) — 병합은 사람 몫
                        ws_info["worktrees"] = dict(runner._worktrees)
                    if getattr(runner, "_worktree_errors", None):
                        ws_info["worktree_errors"] = dict(runner._worktree_errors)
                    await _record({"workspace": ws_info})
                # 인덱스(D114) — run.json 이 확정된 뒤 한 번. best-effort 라 실패해도 run 은 성공이다.
                await asyncio.to_thread(db.index_run, run_id)
            finally:
                # 체크포인트를 다 적은 뒤에 끝낸다. 기다림이 취소로 끝나도 종료는 여기서 한 번 한다 - `_on_task_done` 이 끝까지 간 run 을
                # 취소된 run 으로 보고 결과를 다시 확정하지 않게(`finished` 가 이미 참이다).
                try:
                    await _drain_step_checkpoints(cp_tasks)
                finally:
                    _finish_once()

        task = asyncio.create_task(_go())
        # 강한 참조 유지 — 참조 없는 태스크는 GC 가 실행 중에도 수거할 수 있다(감사 R10).
        # `_go()` 진입 전에 취소되는 경우까지 포함해 종료 기록·핸들 정리를 정확히 한 번 보장한다.
        bg = bindings.bg_tasks
        if bg is not None:
            bg.add(task)

        def _on_task_done(done_task: asyncio.Task) -> None:
            if bg is not None:
                bg.discard(done_task)
            if finished:
                return
            if done_task.cancelled():
                _finalize_cancelled_result()
            _finish_once()

        task.add_done_callback(_on_task_done)
        return handle

    def stop(self, handle: RunHandle) -> None:
        if handle.runner is not None:
            handle.runner.request_stop()

    @staticmethod
    def _terminal(handle: RunHandle, node: str):
        if handle.done.is_set() or handle.runner is None:
            return None
        session = handle.runner.pty_session_for(node)
        return getattr(session, "session", None)

    def input(self, handle: RunHandle, node: str, data: str) -> bool:
        terminal = self._terminal(handle, node)
        if terminal is None:
            return False
        terminal.write(data)
        return True

    def resize(self, handle: RunHandle, node: str, cols: int, rows: int) -> bool:
        terminal = self._terminal(handle, node)
        if terminal is None:
            return False
        terminal.resize(cols, rows)
        return True
