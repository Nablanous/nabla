"""Nabla FastAPI 앱.

로컬 단일 사용자. API 토큰·브라우저 세션 인증. 모든 API 는 /api prefix, WebSocket 으로 실행 이벤트 스트리밍.

D108(2026-09-03): 기억·두뇌·볼트·프로젝트·수면·큐레이터·자동 설계·named MoA·Knowledge 편집·
model-advice 라우트를 걷어냈다. 남는 표면은 structures · runs(+stream) · roster/harness/
models/credentials/api-keys · terminals · benchmarks/usage · settings · mcp/servers · chat/sessions ·
uploads · orchestrate(로스터 에이전트 직접 실행) 다.

라우트는 계열별 모듈에 산다(감사 리팩터링 1): `structures_api` · `registry_api` · `roster_api` · `providers_api` ·
`platform_api` · `node_chat` · `settings_api` · `files_api` · `runs_api` · `terminal/api` · `tasks_api`(위임 Task · 연결) · `inbox_api`(Personal agent · 보고) · `team_drafts_api`(연결 초안 팀) · `connection_keys_api`(연결 열쇠). 실행 관리자는
`run_manager` 다. 이 파일은 앱·수명(lifespan)·미들웨어·**등록 순서**·`/health` 만 가진다. FastAPI 는 등록 순서대로
매칭하므로 순서가 곧 계약이다 — `tests/surface/route_order.golden.json` 이 잠근다. 테스트가 이 모듈 이름으로 읽는
`RunHandle` · `TooManyRuns` · `_DONE_RUN_STATUSES` · `_agent_solo_structure` · `_req_permission` 은 아래에서 다시 내보낸다.
`RunManager` · `RunRefused` · `_run_is_done` · `_shutdown_runs_and_terminals` 는 이 파일이 직접 쓰는 import 다 — 수명 종료를
가로채는 테스트는 main 의 `_shutdown_runs_and_terminals` 를 바꿔 끼운다.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import os
import sys
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend import lazy_routes                    # 라우터를 만드는 모듈보다 먼저 - 그 뒤에 만드는 라우트가 처음 쓰일 때 조립된다(D782)
from backend import (aa_bench, auth_api, db, files_api, inbox_api, node_chat, providers_api, registry_api, roster_api,
                     runs_api, runtime_proxy_api, settings_api, skills_api, evals_api, repository_bundles_api, repository_library, projects_api, static_ui, storage, structures_api, tasks_api, usage)
from backend.gzip_middleware import SelectiveGZipMiddleware
from backend.executor.adapters import build_adapter
from backend.http_guard import ALLOWED_ORIGINS, BrowserGuard
from backend.api_auth import ApiAuth, AuthStore, HumanRequired
from backend import ground
from backend import optional_modules
from backend import design_assistant
from backend.version import app_version, git_commit
from backend.run_manager import (  # noqa: F401 — RunHandle · TooManyRuns · _DONE_RUN_STATUSES 는 재노출(테스트가 main 이름으로 읽는다)
    RunHandle, RunManager, RunRefused, TooManyRuns, _DONE_RUN_STATUSES, _run_is_done, _shutdown_runs_and_terminals,
)
from backend.runs_api import _agent_solo_structure, _req_permission  # noqa: F401 — 재노출(테스트가 main 이름으로 읽는다)
from backend.terminal import api as terminal_api
from backend import web_engine
from backend.web_engine import api as web_engine_api
from backend import swarm_api
from backend import chat_swarms_api
from backend import eval_runs_api
from backend import ready_teams_api
from backend import project_managers_api
from backend import preview_fonts

_log = logging.getLogger("nabla.main")

# 모델 목록 예열 · 벤더 사용량 폴링의 기본 주기(초) — 시험이 줄인다
USAGE_POLL_PERIOD = 60
_DEFAULT_USAGE_POLL_PERIOD = USAGE_POLL_PERIOD
# 긴 폴링 주기 도중 디스크의 settings.json 이 직접 수정돼도 빠르게 감지하는 감시 간격(초)
_POLL_SETTINGS_WATCH_STEP_S = 5.0
# 기동 직후 뒤 작업(모델 · 사용량 예열 · 기억 예열 · AA · 출처 갱신)의 첫 차례를 미루는 초 - 창이 뜨는 동안 CPU · 디스크를 첫 화면에 양보한다.
# 모의(`NABLA_MOCK`) · 주기를 줄인 시험(`USAGE_POLL_PERIOD < 5`)에서는 0 이다(`_startup_warm_delay`)
STARTUP_WARM_DELAY = 2.0
# lifespan 종료가 뒤에서 도는 기동 예열(CLI 홈 · 감사 프룬)을 기다리는 상한(초) - 넘으면 기다리지 않는다(그 스레드는 저 혼자 끝난다)
BACKGROUND_WARM_GRACE = 0.5


def _startup_warm_delay() -> float:
    if os.environ.get("NABLA_MOCK") or USAGE_POLL_PERIOD < 5:
        return 0.0
    return STARTUP_WARM_DELAY


async def _after_warm_delay(delay: float, start) -> None:
    """`delay` 초 뒤에 `start()` 가 돌려준 코루틴을 기다린다 - 이름은 부를 때 찾는다(시험이 바꿔 끼운 루프가 먹게)."""
    if delay > 0:
        await asyncio.sleep(delay)
    await start()


async def _settle(tasks, timeout: float) -> None:
    """뒤 작업을 `timeout` 초까지 기다린 뒤 남은 것은 취소한다 - 결과 · 예외는 버린다(각 작업이 스스로 기록한다)."""
    if not tasks:
        return
    _done, left = await asyncio.wait(tasks, timeout=timeout)
    for t in left:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _tenancy_router():
    """`GET /api/tenancy` 의 라우터 - 테넌시가 없는 설치(공개판)에는 없다(None)."""
    try:
        tenancy_api = importlib.import_module("backend.tenancy_api")
    except ModuleNotFoundError as exc:
        if exc.name not in {"backend.tenancy", "backend.tenancy_api"}:
            raise
        return None
    return tenancy_api.router


def create_app(*, remote_oauth: bool = False) -> FastAPI:
    from backend.env import load_dotenv

    load_dotenv()  # .env 의 API 키(DEEPSEEK_API_KEY 등)를 가용성 감지·어댑터가 쓰게 로드
    from backend import account_login, chat_engine_remote

    # 원격 Chat(D667)을 켜려는데 D180 의 허용 목록이 비면 앱을 짓지 않는다 - lifespan 을 돌리지 않는 실행기도 앱은 지어야 서빙한다(R5 P1).
    # lifespan 첫머리도 한 번 더 잰다. 그래도 지나친 판은 `api_auth.tailnet_login` 이 아무 tailnet 로그인도 믿지 않는다
    chat_engine_remote.refuse_open_tailnet_trust()

    account_login.install_access_log_filter()   # 접근 기록이 로그인 콜백(계정 D482 · Apps 의 앱 로그인)의 한 번 쓰는 코드 · state 를 찍지 않게
    auth_store = AuthStore()
    if os.environ.get("NABLA_API_TOKEN"):
        # 환경 자격 검증에는 디스크가 필요 없다. 파일 자격은 실제 서버 기동 때 준비한다.
        auth_store.initialize()

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        # 원격 Chat(D667)을 켜려는데 D180 의 허용 목록이 비면(아무 tailnet 로그인이나 세션을 받는 판) 아무것도 열기 전에 멈춘다 - 2026-11-19 핫픽스 P0.
        # 공장이 이미 쟀지만 앱을 지은 뒤 기동 전에 환경이 바뀐 판을 위해 다시 잰다
        chat_engine_remote.refuse_open_tailnet_trust()
        await asyncio.to_thread(auth_store.initialize)
        from backend.executor.adapters.isolation import cli_home_root

        # 자식 프로세스 트리 회수(D117, 감사 S-13) — 이 프로세스가 어떻게 끝나든(PID kill 포함) 벤더 CLI·MCP 서버·
        # 터미널 자식이 같이 죽는다(Windows Job Object). 재시작 절차가 PID 를 죽이므로 이게 없으면 고아가 남는다.
        from backend import _winaccept, _winjob, audit, run_recovery

        _winjob.install()
        _winaccept.install()                     # 접속 하나가 끊겨도 계속 듣는다(D791) - uvicorn 은 이 기동 뒤에 듣기 시작한다

        # CLI 홈 예열(`.cli-home/` 의 파일 수천 개 권한 확인)과 감사 프룬은 기동을 기다리게 하지 않고 뒤에서 돈다 - `/health` 가 그 둘을 기다리지 않는다.
        # 예열은 잠금 아래에서 몇 번 불려도 같은 끝이고(실제 격리 준비가 같은 `cli_home_root` 를 같은 잠금으로 부른다) 프룬은 90일 지난 날짜 파일만 지운다.
        # 종료가 짧게 기다린 뒤 거둔다(`BACKGROUND_WARM_GRACE`).
        async def _warm_cli_home() -> None:
            try:
                await asyncio.to_thread(cli_home_root)
            except OSError as exc:
                # 예열 실패는 서버를 막지 않는다. 실제 격리 준비는 같은 보안 검사로 계속 거절한다.
                _log.warning("CLI home warmup failed (%s: %s); startup will continue", type(exc).__name__, exc)

        async def _prune_audit() -> None:
            try:
                await asyncio.to_thread(audit.prune, auth_store.root)
            except Exception as exc:  # noqa: BLE001 - 보관 정리 실패가 서버를 막지 않는다(다음 기동이 다시 한다)
                _log.warning("Audit retention failed (%s: %s)", type(exc).__name__, exc)

        async def _sweep_steps() -> None:
            try:
                from backend import harness_launch

                await asyncio.to_thread(harness_launch.sweep_left)
            except Exception as exc:  # noqa: BLE001 - 남은 폴더를 지우지 못해도 서버는 뜬다(다음 기동이 다시 한다)
                _log.warning("Folders of earlier steps were not removed (%s: %s)", type(exc).__name__, exc)

        background_warm = [asyncio.create_task(job()) for job in (_warm_cli_home, _prune_audit, _sweep_steps)]
        from backend import chat_engine_supervisor

        engine_start_task: Optional[asyncio.Task] = None

        async def stop_chat_engine() -> None:
            if engine_start_task is not None:
                await asyncio.gather(engine_start_task, return_exceptions=True)
            try:
                await asyncio.to_thread(chat_engine_supervisor.stop)
            except Exception as exc:  # noqa: BLE001 - 실패가 나머지 정리를 막지 않는다
                _log.warning("Chat engine shutdown failed (%s)", type(exc).__name__)

        # Labs(`backend/labs_service.py`) - 켜 둔 로컬 모델을 다시 켜 둘 프로세스. 켜 둔 것이 없으면 아무것도 뜨지 않는다. 공개판에는 없다
        labs_service = optional_modules.lazy("backend.labs_service") if optional_modules.present("backend.labs_service") else None

        async def stop_labs() -> None:
            try:
                await asyncio.to_thread(labs_service.stop)
            except Exception as exc:  # noqa: BLE001 - 실패가 나머지 정리를 막지 않는다
                _log.warning("Labs shutdown failed (%s)", type(exc).__name__)

        # 부분 기동 실패와 정상 종료가 같은 정리 경로를 지나도록 각 자원의 시작 상태를 기록한다.
        task = sources_task = reaper = usage_task = db_task = memory_warm = labs_task = triage_task = None
        sampler_started = notifier_bound = scheduler_started = pa_wake_started = engine_watch_started = thread_delivery_started = False
        tenancy = None
        system_load_mod = None
        try:
            # 비밀 키 · 승인 정책 · PATH · 씨앗 · 테넌시(`backend/ground.py`) - 복구 · 인덱스 sync · 엔진 띄우기보다 먼저 모두 선다(S19). 데스크톱의 `serve` 는 엔진을
            # 앱보다 먼저 띄우느라 이미 했다 - 그 결과를 이어받는다(D782)
            ready = ground.claim(storage.root()) or await asyncio.to_thread(ground.prepare)
            if ready.bootstrap is not None:
                app.state.bootstrap = ready.bootstrap
            tenancy = ground.tenancy()
            if hasattr(tenancy, "start_activity_recovery"):
                tenancy.start_activity_recovery()
            if hasattr(tenancy, "start_org_asks_watch"):
                tenancy.start_org_asks_watch()
            # 채팅 엔진의 감독(D659 · D685 M2.5) — 데스크톱 셸이 `--nabla-names` 로 켠 백엔드는 엔진 층의 엔진을, 그 밖의 판(개발 · 상주 · 미리보기)은 이 체크아웃의
            # 내장 런타임(스테이징 층 또는 모노레포 `runtime/` 빌드)을 이 프로세스의 Job 안에 띄운다. 바깥 엔진을 가리킨 판(`NABLA_ENGINE_SERVER_ORIGIN`) · 모의 ·
            # 시험 · 끔(`NABLA_ENGINE_AUTOSTART=0`)은 아무것도 하지 않는다. 감독은 자기 스레드에서 돌아 /health 와 창 열기는 엔진을 기다리지 않는다.
            # 뿌리 · 씨앗 · 테넌시가 선 바로 뒤에 띄운다 - 층 대조 · node · 엔진의 기동(DB 마이그레이션)이 아래의 복구 · 훑기 · 예약기 기동과 겹친다. 엔진이 백엔드를
            # 부르는 길(HTTP)은 lifespan 이 끝나야 열리므로 그 전에 준비돼도 받을 요청이 없다. 데스크톱의 `serve` 가 이미 띄웠으면 그 감독을 그대로 둔다(D782)
            engine_start_task = asyncio.create_task(
                asyncio.to_thread(chat_engine_supervisor.start, ui_origins=tuple(ALLOWED_ORIGINS))
            )
            try:
                await asyncio.shield(engine_start_task)
            except Exception as exc:  # noqa: BLE001 - 엔진이 없어도 백엔드는 선다(Chat 탭이 닿지 않음을 보인다)
                _log.warning("Chat engine supervisor did not start (%s: %s)", type(exc).__name__, exc)
            from backend import repository_bundle_store, tasks as _tasks, worktrees

            # 서로 다른 저장소(번들 · worktree · run · task)를 다루는 복구 넷을 병렬로 마친 뒤 비용 훑기 · db_keeper 로 넘어간다.
            async def _recover_repositories() -> None:
                try:
                    await asyncio.to_thread(repository_bundle_store.recover)
                except Exception as exc:  # noqa: BLE001
                    _log.warning("Repository recovery failed (%s: %s)", type(exc).__name__, exc)

            async def _recover_worktrees() -> None:
                # 죽은 소유자의 작업 공간만 닫는다. 살아 있거나 신원을 모르는 임대는 보존한다.
                try:
                    await asyncio.to_thread(worktrees.recover)
                except Exception as exc:  # noqa: BLE001
                    _log.warning("Worktree recovery failed (%s)", type(exc).__name__)

            async def _recover_orphan_runs() -> None:
                # 강제로 끝난 앞 프로세스가 run.json 없이 남긴 run 을 `stopped` 로 닫는다(2차 감사 V2-S-3) — 인덱스 sync(db_keeper)
                # 보다 먼저라 복구한 run 도 이번 기동의 sync 에 실린다. 실패는 기동을 막지 않는다.
                try:
                    recovered = await asyncio.to_thread(run_recovery.recover_orphans)
                    if recovered:
                        _log.warning("recovered %d run(s) left by a killed process: %s", len(recovered), ", ".join(recovered))
                except Exception as exc:  # noqa: BLE001
                    _log.warning("orphan run recovery failed (%s: %s)", type(exc).__name__, exc)

            async def _reconcile_engine_starts() -> None:
                # 앞 프로세스가 엔진을 부르는 중에 죽어 걷지 못한 Task 의 시작 중 표지(D651 3단계)를 결과를 모르는 시작 거절로 고친다 - 표지는 이미 아무 차례도 허락하지 않는다
                try:
                    restarted = await asyncio.to_thread(_tasks.reconcile_engine_starts)
                    if restarted:
                        _log.warning("closed %d engine start(s) left by a killed process", len(restarted))
                except Exception as exc:  # noqa: BLE001
                    _log.warning("engine start reconcile failed (%s: %s)", type(exc).__name__, exc)

            await asyncio.gather(
                _recover_repositories(),
                _recover_worktrees(),
                _recover_orphan_runs(),
                _reconcile_engine_starts(),
            )
            # 종량 비용 문의 훑기(Nebula N1 design §6.4) - 복구가 닫은 run 을 본 뒤에 한다: 그 사이 Task 가 다른 길로 닫혔거나 끊긴 되돌림 · 기한 지난 승인이 쥔 예약을 풀고 끝난 run 을 정산한다.
            # 끊긴 커밋은 마저 하지 않는다(사람의 다시 누름이 마저 한다). 둘은 범위가 겹치지 않아(Task 범위 · 그 밖의 범위) 겹쳐 돌고, 한쪽이 실패해도 다른 쪽이 끝날 때까지
            # 기다린 뒤 HTTP 를 연다(`return_exceptions=True`). 실패는 기동을 막지 않는다.
            try:
                from backend import spend_gate, task_cost

                sweep_results = await asyncio.gather(
                    asyncio.to_thread(task_cost.sweep),
                    asyncio.to_thread(spend_gate.sweep),
                    return_exceptions=True,
                )
                swept = []
                for result in sweep_results:
                    if isinstance(result, BaseException):
                        if not isinstance(result, Exception):
                            raise result
                        _log.warning("spend sweep failed (%s: %s)", type(result).__name__, result)
                    elif isinstance(result, dict):
                        swept.append(result)
                if any(any(part.values()) for part in swept):
                    _log.info("spend sweep: %s", swept)
            except Exception as exc:  # noqa: BLE001
                _log.warning("spend sweep failed (%s: %s)", type(exc).__name__, exc)
            from backend import loopback_peer

            loopback_peer.enable_shared_async_pool()
            # 기동 직후의 뒤 작업은 첫 차례를 조금 미룬다(`STARTUP_WARM_DELAY`) - 창이 뜨는 동안 첫 화면이 CPU · 디스크를 먼저 쓴다
            warm_delay = _startup_warm_delay()
            # D42 / OR2: AA 벤치 및 외부 모델·벤치마크 출처 일일 자동 갱신
            from backend import profile_sources

            task = asyncio.create_task(_after_warm_delay(warm_delay, lambda: aa_bench.auto_refresh_loop()))
            sources_task = None if os.environ.get("NABLA_MOCK") else asyncio.create_task(
                _after_warm_delay(warm_delay, lambda: profile_sources.auto_refresh_loop()))
            reaper = asyncio.create_task(terminal_api._terminal_reaper(manager))
            # 이 PC 의 부하 표본기(D568) — 시작 문(`system_load.refusal`)이 루프를 막지 않고 읽을 최신 값
            from backend import system_load as system_load_mod

            sampler_started = True
            system_load_mod.sampler.start()
            try:
                await manager.task_service.resume_room_waits()      # 앞 프로세스에서 바쁜 PC 를 기다리던, 이미 허락받은 일(D763)
            except Exception as exc:  # noqa: BLE001
                _log.warning("tasks that waited for room were not resumed (%s: %s)", type(exc).__name__, exc)
            # 벤더 사용량 폴링(S19) — 주기마다 실홈 자격증명으로 벤더 사용량 API 를 부른다. 켬 · 끔은 설정 키 `usage_poll`(기본 켬,
            # Settings › Usage polling)이고 env `NABLA_USAGE_POLL` 이 있으면 그것이 이긴다(`0` · `false` · `off` · `no`(대소문자 무시)는 끔,
            # 그 밖의 비지 않은 값은 강제 켬 — 셸이 시험판 · 개발 실행을 끈다. 같은 기계에서 상주와 설치본이 같은 자격증명으로 겹쳐 부르지
            # 않게). 주기마다 다시 읽으므로 토글은 재시작 없이 먹는다. 설정을 못 읽은 주기는 앞 값을 쓴다(공유 위반 한 번에 "끔" 이 한
            # 주기 켜지지 않게). 모델 목록 예열은 늘 돈다 — 끄면 첫 대화와 Build 가 인증 프로브를 기다린다.
            def _warm_models():
                from backend import availability

                with availability.background_reads():
                    return storage.list_models()

            async def warm_usage():
                if warm_delay > 0:
                    await asyncio.sleep(warm_delay)
                loop = asyncio.get_running_loop()
                wake = asyncio.Event()
                usage.register_poll_wake(loop, wake)
                chosen = True                         # 설정의 앞 값 — 처음은 설정 기본(켬)과 같다
                chosen_interval = storage.USAGE_POLL_INTERVAL_DEFAULT_S

                async def _read_poll_config() -> tuple[bool, float, frozenset[str]]:
                    nonlocal chosen, chosen_interval
                    poll = storage.usage_poll_override()
                    if poll is None:
                        try:
                            read = await asyncio.to_thread(storage.usage_poll_choice)
                        except Exception:  # noqa: BLE001 — 읽기의 뜻밖의 실패가 예열 루프를 죽이지 않게(못 읽은 주기와 같다)
                            read = None
                        if read is not None:
                            chosen = read
                        poll = chosen
                    if USAGE_POLL_PERIOD != _DEFAULT_USAGE_POLL_PERIOD:
                        period: float = float(USAGE_POLL_PERIOD)
                    else:
                        override_interval = storage.usage_poll_interval_override()
                        if override_interval is not None:
                            period = float(override_interval)
                        else:
                            try:
                                read_interval = await asyncio.to_thread(storage.usage_poll_interval_choice)
                            except Exception:  # noqa: BLE001 — 못 읽은 주기는 앞 값을 유지한다
                                read_interval = None
                            if read_interval is not None:
                                chosen_interval = read_interval
                            period = float(chosen_interval)
                    try:
                        disabled = frozenset(await asyncio.to_thread(usage.disabled_providers))
                    except Exception:  # noqa: BLE001
                        disabled = frozenset()
                    return poll, period, disabled

                try:
                    while True:
                        poll, period, disabled = await _read_poll_config()
                        # 인증 프로브도 미리 갱신한다. 첫 대화가 무관한 CLI의 로그인 검사까지 기다리지 않게 한다. 뒤 작업의 읽기라(`background_reads`, D642)
                        # 앞당긴 재측정의 "최근에 쓰인 명령" 으로 세지 않는다 - 아무도 판정하지 않는 동안 예열이 벤더를 dev 보다 자주 두드리지 않게
                        jobs = [asyncio.to_thread(_warm_models)]
                        if poll:
                            jobs.append(asyncio.to_thread(usage.snapshot))
                        await asyncio.gather(*jobs, return_exceptions=True)

                        slept_from = time.monotonic()
                        while True:
                            remaining = period - (time.monotonic() - slept_from)
                            if remaining <= 0:
                                break
                            step = min(remaining, _POLL_SETTINGS_WATCH_STEP_S)
                            try:
                                await asyncio.wait_for(wake.wait(), timeout=step)
                                wake.clear()
                                woken = True
                            except asyncio.TimeoutError:
                                woken = False
                            if not woken and time.monotonic() - slept_from >= period:
                                break
                            new_poll, new_period, new_disabled = await _read_poll_config()
                            newly_disabled = new_disabled - disabled
                            if newly_disabled:
                                usage.evict_disabled_providers(newly_disabled)
                            newly_enabled = disabled - new_disabled
                            turned_on = new_poll and not poll
                            poll, period, disabled = new_poll, new_period, new_disabled
                            if turned_on or (new_poll and newly_enabled):
                                break
                finally:
                    usage.unregister_poll_wake(loop, wake)
            usage_task = None if os.environ.get("NABLA_MOCK") else asyncio.create_task(warm_usage())

            async def db_keeper():
                # D114: 기동 시 마이그레이션 + 전량 sync, 이후 10분마다 최근 날짜 폴더만 자가치유
                # (서버가 꺼진 동안 CLI 가 남긴 run, 인덱스 쓰기가 실패한 run). DB 가 없거나 죽어도
                # 여기서 끝난다 — 서버는 파일 모드로 그대로 뜬다.
                await asyncio.to_thread(db.startup)
                while True:
                    await asyncio.sleep(600)
                    if await asyncio.to_thread(db.available):
                        try:
                            await asyncio.to_thread(db.sync_runs, recent_only=True)
                        except Exception as exc:  # noqa: BLE001
                            db._mark_down(exc)
            db_task = asyncio.create_task(db_keeper()) if db.configured() else None
            # 기억의 벡터 채우기(D175) — 임베딩 제공자를 고른 설치에서만 돈다(의미 검색은 opt-in, 기본 `none` 이면 뜨지 않는다). 저장소는
            # SQLite(기본) · PostgreSQL(Pro, Team DB) 어느 쪽이든 같다
            from backend.memory import backfill as memory_backfill
            from backend.memory import embeddings as memory_embeddings

            app.state.memory_backfill = asyncio.create_task(memory_backfill.run_forever()) if memory_embeddings.opted_in() else None
            # 에피소드 정제(D718) — 사람이 Curator 에이전트를 고르고 켠 설치에서만 돈다(기본 꺼짐 · 에이전트 없음이면 뜨지 않는다). 설정을 켜는 저장이 재시작 없이 띄운다.
            # 그 모듈은 SQLAlchemy 를 끌고 온다 - 첫 화면을 내준 뒤에 루프 밖에서 부른다
            async def _start_curator() -> None:
                curator = await asyncio.to_thread(importlib.import_module, "backend.memory.curator")
                curator.ensure_running(app, first=curator.FIRST_DELAY)

            app.state.memory_curator_start = asyncio.create_task(_after_warm_delay(warm_delay, _start_curator))
            # 기억 저장소 예열(D470) — 로컬 SQLite 파일의 첫 생성 · 마이그레이션을 기동 때 한 번 앞당긴다. 안 하면 첫 노드의 기억 단계가 그 일을 10초 상한
            # 안에서 하다 건너뛴다. 배경 작업이라 /health 와 기동을 기다리게 하지 않고, 실패는 경고로 접힌다(`prewarm_memory` 가 올리지 않는다).
            # Team 데이터베이스(PostgreSQL)는 위의 `db_keeper` 가 이미 올리므로 할 일이 없다. 새 마이그레이션이 아니라 같은 것을 일찍 돌린다
            from backend.memory import notes as memory_notes
            from backend.memory.warmup import prewarm_memory

            async def _warm_memory() -> None:
                await prewarm_memory()
                try:
                    await asyncio.to_thread(memory_notes.prewarm)      # 노트 폴더(D773)의 색인
                except Exception as exc:  # noqa: BLE001
                    _log.warning("Notes folder warm-up failed (%s)", type(exc).__name__)

            memory_warm = asyncio.create_task(_after_warm_delay(warm_delay, _warm_memory))
            if labs_service is not None:
                labs_task = asyncio.create_task(_after_warm_delay(warm_delay, lambda: asyncio.to_thread(labs_service.start)))
            # 알림 채널(D182) — 스레드에서 들어온 사건(Routine 복구 등)을 이 루프로 넘기게 루프를 기억한다
            notifier_bound = True
            app.state.notifier.bind()
            scheduler_started = True
            await app.state.routine_scheduler.start()
            # 개인 에이전트 깨우기(D499) — 원장의 Task 행을 신호로 받고 1분 쓸기를 띄운다(첫 쓸기는 바로). 깨울 길(사람이 등록한 webhook · 구독)이 없으면 보내는 것이 없다
            pa_wake_started = True
            await app.state.pa_wake.start()
            # Nabla 가 만든 엔진 스레드의 감시자(D651 3단계) — 기록에서 열린 스레드를 이어 묶음 상태를 읽고 기다리는 요청을 Inbox 의 표에 세운다. 기록이 없으면 엔진에 묻지 않는다
            engine_watch_started = True
            await app.state.engine_watch.start()
            # 코딩 스레드끼리의 메일(D759) — 앞 실행이 배달하지 못한 메일을 한 번 찾고, 엔진이 답하지 않아 남은 것을 다시 보낸다. 남은 것이 없으면 엔진에 묻지 않는다
            thread_delivery_started = True
            await app.state.thread_delivery.start()
            # Nabla Connect (D684) — 호스트 역터널 · 로컬 루프백 프록시 관리자. 오프라인 · 미로그인 시 비차단으로 조용히 대기한다
            from backend.connect_api import app_manager

            app.state.connect_manager_error = None
            try:
                connect_mgr = await app_manager(app)
                await connect_mgr.start()
            except Exception as exc:  # noqa: BLE001 - Connect 실패가 로컬 백엔드 기동을 막지 않는다
                app.state.connect_manager_error = f"{type(exc).__name__}: {exc}"
                _log.warning("Nabla Connect manager did not start (%s: %s)", type(exc).__name__, exc)
            # 문제 신고는 로그인 갱신을 Connect 의 루프에 맡긴다. 닫을 때도 그 루프를 비워 둔다.
            app.state.problem_reports = None
            try:
                reports = await asyncio.to_thread(problem_reports_api.build, app, asyncio.get_running_loop())
                reports.start()
                app.state.problem_reports = reports
                if optional_modules.present("backend.insights_api") and not os.environ.get("NABLA_MOCK"):
                    from backend import insights_api

                    # 관리자의 PC 가 아니면 모델도 서버도 부르지 않는다
                    triage_task = asyncio.create_task(_after_warm_delay(warm_delay, lambda: insights_api.keep(reports)))
            except Exception as exc:  # noqa: BLE001 - 신고를 보관할 수 없어도 앱은 뜬다
                _log.warning("Problem reports unavailable (%s)", type(exc).__name__)
            yield
        finally:
            if triage_task is not None:
                triage_task.cancel()
            reports = getattr(app.state, "problem_reports", None)
            if reports is not None:
                app.state.problem_reports = None
                await asyncio.to_thread(reports.close)
            # 취소로 기동이 중단되어도 이미 시작된 SQLite 초기화까지 회수한다.
            initializing = getattr(app.state, "connect_manager_init", None)
            if initializing is not None:
                await asyncio.gather(initializing, return_exceptions=True)
                app.state.connect_manager_init = None
            connect_mgr = getattr(app.state, "connect_manager", None)
            if connect_mgr is not None:
                try:
                    await connect_mgr.stop()
                except Exception as exc:  # noqa: BLE001
                    _log.warning("Nabla Connect shutdown failed (%s)", type(exc).__name__)
                finally:
                    if getattr(app.state, "owns_connect_manager", False):
                        try:
                            await asyncio.to_thread(connect_mgr.close)
                        except Exception as exc:  # noqa: BLE001
                            _log.warning("Nabla Connect storage shutdown failed (%s)", type(exc).__name__)
                        finally:
                            app.state.connect_manager = None
                            app.state.owns_connect_manager = False
            try:
                proxy = sys.modules.get("backend.runtime_proxy")
                if proxy is not None:
                    await proxy.close_http_client(app)
            except Exception as exc:  # noqa: BLE001
                _log.warning("Runtime proxy HTTP pool shutdown failed (%s)", type(exc).__name__)
            try:
                lp = sys.modules.get("backend.loopback_peer")
                if lp is not None:
                    await lp.aclose_shared_async_clients()
            except Exception as exc:  # noqa: BLE001
                _log.warning("Shared API HTTP pool shutdown failed (%s)", type(exc).__name__)
            # 감시자가 먼저 멈춘다 — 도는 읽기는 기다리지 않는다(다음 기동이 기록에서 다시 잇는다). 정리 실패가 나머지 종료를 막지 않는다
            if engine_watch_started:
                try:
                    await app.state.engine_watch.close()
                except Exception as exc:  # noqa: BLE001
                    _log.warning("Engine watch shutdown failed (%s)", type(exc).__name__)
            if thread_delivery_started:
                try:
                    await app.state.thread_delivery.close()
                except Exception as exc:  # noqa: BLE001
                    _log.warning("Thread message delivery shutdown failed (%s)", type(exc).__name__)
            if hasattr(tenancy, "stop_org_asks_watch"):
                try:
                    await asyncio.to_thread(tenancy.stop_org_asks_watch)
                except Exception as exc:  # noqa: BLE001
                    _log.warning("Organization ask watch shutdown failed (%s)", type(exc).__name__)
            # 엔진의 트리째 멈춤(8초 상한)은 run · 터미널 정리(10초 상한)와 겹쳐 돈다 - 잇달아 돌면 uvicorn 의 정상 종료(5초) · 감사 비우기(2초)까지 더해 셸의
            # 정상 종료 상한(20초)을 넘을 수 있다. 이때는 HTTP 리스너가 이미 닫혀 엔진이 백엔드를 부를 수 없으므로 둘의 차례는 뜻이 없다. 알림 · 감사를 닫기 전에 기다린다
            engine_stopping = asyncio.create_task(stop_chat_engine())
            if labs_task is not None:
                labs_task.cancel()
            labs_stopping = asyncio.create_task(stop_labs()) if labs_service is not None else None
            try:
                try:
                    await app.state.project_add_manager.close()
                except Exception as exc:  # noqa: BLE001 - 프로젝트 정리 실패가 기존 실행의 종료를 막지 않게 한다.
                    _log.warning("Project job shutdown failed (%s)", type(exc).__name__)
                for bg in (task, sources_task, reaper, usage_task, db_task, getattr(app.state, "memory_backfill", None),
                           getattr(app.state, "memory_curator_start", None), getattr(app.state, "memory_curator", None), memory_warm):
                    if bg is not None:
                        bg.cancel()
                if sampler_started and system_load_mod is not None:
                    await asyncio.to_thread(system_load_mod.sampler.stop)
                # 정상 종료 · 부분 기동 실패 어느 쪽이든 도는 run(예약기 첫 tick 이 시작한 것 포함)을 멈춰 run.json 을 `stopped` 로 남기고 터미널을 회수한다(감사 S-13).
                if scheduler_started:
                    await app.state.routine_scheduler.stop_ticking()
                await _shutdown_runs_and_terminals(manager)
                await web_engine.shutdown_engine()      # 웹 칸의 브라우저(D554) — 떠 있지 않으면 아무 일도 없다
            finally:
                await engine_stopping
                if labs_stopping is not None:
                    await labs_stopping
                if scheduler_started:
                    try:
                        await app.state.routine_scheduler.close()
                    except Exception as exc:  # noqa: BLE001
                        _log.warning("Routine scheduler shutdown failed (%s)", type(exc).__name__)
                # 깨우기의 도는 보내기를 잠깐 기다린 뒤 끊는다(D499) — 알림처럼 감사 비우기보다 먼저다. 정리 실패가 알림 · 감사 비우기를 막지 않는다
                if pa_wake_started:
                    try:
                        await app.state.pa_wake.close()
                    except Exception as exc:  # noqa: BLE001
                        _log.warning("Personal agent wake shutdown failed (%s)", type(exc).__name__)
                # 마지막 run · Routine 의 알림을 잠깐 기다린 뒤 끊는다 — 감사 비우기보다 먼저라 그 결과도 기록에 실린다
                if notifier_bound:
                    try:
                        await app.state.notifier.close()
                    except Exception as exc:  # noqa: BLE001
                        _log.warning("Notifier shutdown failed (%s)", type(exc).__name__)
                await asyncio.to_thread(audit.flush, 2.0)
                await _settle(background_warm, BACKGROUND_WARM_GRACE)

    app = lazy_routes.LazyAPI(title="Nabla", version=app_version(), lifespan=_lifespan)
    # /health 요청 때 HEAD를 다시 읽으면 기동 뒤 체크아웃 변경을 실행 코드로 오인한다.
    code_commit = git_commit()
    # 설치본만 — 빌드된 화면을 같은 출처로 내준다(D145). 낮은 우선순위 라우트라 등록 순서와 라우트 골든은 그대로다. 나중에 더한 미들웨어가
    # 바깥이다: 캐시 머리 층은 압축 안쪽, 미리 압축한 `.br` 층은 압축 바깥(푼 바이트를 다시 싸지 않는다)이고 둘 다 CORS · 인증 · BrowserGuard 안쪽이다.
    ui_dist = os.environ.get(static_ui.DIST_ENV)
    ui_anchor = static_ui.attach(app, ui_dist) if ui_dist else None
    # 정적 자산과 큰 JSON 응답만 압축(SSE · /api/runtime · 바이너리는 우회). CORS · 인증 · BrowserGuard 안쪽이다.
    app.add_middleware(SelectiveGZipMiddleware, minimum_size=1024, compresslevel=5)
    if ui_anchor is not None:
        static_ui.attach_precompressed(app, ui_anchor)
    # CORS 는 dev 프런트 오리진만 응답을 **읽게** 한다. 요청 자체는 막지 못한다 — multipart·본문 없는 POST 는
    # preflight 없이 서버에 닿는다. 그 차단은 아래 BrowserGuard 가 한다(D117).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["*"], allow_headers=["*"],
    )
    app.state.api_auth = auth_store

    @app.exception_handler(HumanRequired)
    async def human_required(request, exc):
        from starlette.responses import JSONResponse

        detail = exc.detail or "Approvals are enabled — allow this action in the Nabla web app using a browser session"
        return JSONResponse({"detail": detail, "needs": exc.needs}, status_code=exc.status)
    from backend.repository_edit import DocumentConflict

    @app.exception_handler(DocumentConflict)
    async def repository_conflict(request, exc):
        from starlette.responses import JSONResponse

        return JSONResponse({"detail": str(exc)}, status_code=409)
    app.add_middleware(ApiAuth, store=auth_store)
    # 브라우저발 요청 차단(D117) — Host 허용목록(DNS rebinding) + 허용목록 밖 Origin 거절(CSRF).
    # 나중에 더한 미들웨어가 바깥이다 — CORS 보다 먼저 판정한다. Origin 목록은 CORS·WS 와 같은 리스트 객체다.
    app.add_middleware(BrowserGuard, allowed_origins=ALLOWED_ORIGINS)
    # NABLA_MOCK=1 이면 CLI 대신 mock 어댑터(로컬 UI 개발·토큰 절약용)
    if os.environ.get("NABLA_MOCK"):
        from backend.executor.adapters.mock import MockAdapter

        def mock_factory(entry):
            return MockAdapter(entry)

        mock_factory.spends_money = False         # 비용 문이 읽는 선언 - 이 공장이 만드는 어댑터로는 돈이 나가지 않는다(spend_gate.non_spending_factory)
        app.state.adapter_factory = mock_factory
    else:
        app.state.adapter_factory = build_adapter
    manager = RunManager(app)
    app.state.manager = manager
    from backend.project_add import ProjectAddManager

    app.state.project_add_manager = ProjectAddManager()
    # 종량 API 비용 문(Nebula N1 design §6.8) - 서버의 종량 시작 길이 모두 지나는 공개 이음매의 기본 문. 내부판 앱은 만든 뒤에 자기 문으로 바꿔 끼운다
    from backend import spend_gate

    app.state.run_admission = spend_gate.admit
    spend_gate.bind_app(app)

    @app.exception_handler(RunRefused)
    async def run_refused(request, exc: RunRefused):
        from starlette.responses import JSONResponse

        return JSONResponse(exc.body(), status_code=exc.status)

    from backend import tasks as _tasks

    @app.exception_handler(_tasks.CostError)
    async def cost_refused(request, exc: _tasks.CostError):
        # Task 의 비용 문이 올린 거절 - 사유(`code`)가 먼저이고 승인 카드의 칸이 이어진다(CLI PRD §4.9)
        from starlette.responses import JSONResponse

        return JSONResponse(exc.body(), status_code=exc.status)
    from backend import api_refusals

    api_refusals.install(app)
    from backend.automations.scheduler import Scheduler
    app.state.routine_scheduler = Scheduler(manager)
    from backend.automation_sources import Inventory
    app.state.automation_inventory = Inventory()
    # 알림 채널의 전달(D182) — run 끝 · 승인 대기 · Routine 결과를 사람이 켠 채널로 보낸다. 시험은 전송로를 바꿔 끼운다
    from backend.notify_delivery import Notifier
    app.state.notifier = Notifier()
    # 개인 에이전트 깨우기의 보내기(D499) — 알림 채널과 같은 꼴로 서버 하나에 하나다. `view` 는 도는 Task 를 run 에 맞춰 다시 적는 서버의 run 읽기(`/api/inbox/updates` 와 같다).
    # 시험은 받는 쪽(`poster`)을 바꿔 끼운 서비스로 갈아 끼운다
    from backend.pa_wake_delivery import WakeService
    app.state.pa_wake = WakeService(view=tasks_api.ServerRuns(manager).view)
    # Nabla 가 만든 엔진 스레드의 감시자(D651 3단계) — 앱마다 하나다. 기다리는 엔진 요청의 표(`GET /api/engine/requests`)를 쥐고 수명이 띄우고 멈춘다
    from backend.engine_watch import EngineWatch
    app.state.engine_watch = EngineWatch()
    from backend.thread_delivery import DeliveryService
    app.state.thread_delivery = DeliveryService()
    # fire-and-forget 태스크 강한 참조 — GC 가 실행 중 태스크를 수거하는 엣지케이스 차단(감사 R10)
    app.state.bg_tasks = set()

    # 다른 프로세스가 파일을 쥐고 있어 재시도 뒤에도 못 지우거나 못 쓴 것(Windows 공유 위반) — 서버 오류(500)가 아니라 잠깐의
    # 충돌(409)이다. 라우트마다 잡지 않고 한 곳에서 옮긴다(프런트 e2e 의 `DELETE /api/structures/…` 500).
    from fastapi.responses import JSONResponse

    from backend import atomic_io

    @app.exception_handler(atomic_io.FileBusy)
    async def _file_busy(request, exc: atomic_io.FileBusy):
        name = os.path.basename(str(exc.filename or "")) or "a file"
        return JSONResponse(status_code=409, content={
            "detail": f"{name} is in use by another process — close it or try again in a moment"})

    # 등록 순서가 곧 매칭 순서다 — 고정 경로가 자기를 삼킬 수 있는 `{param}` 경로보다 먼저 와야 한다. 이 순서는
    # 분할 전 main.py 의 순서 그대로이고 `route_order.golden.json` 이 잠근다. 계열을 옮기면 골든을 의도적으로 갱신한다.
    for router in (
        structures_api.router,                          # 구조(저장한 팀)·번들
        roster_api.router,                              # 로스터 상태·프로브(M1, D108 · 묶음 상태 D927) — `/registry/roster/statuses` 가 `{agent_id}` 앞
        registry_api.router,                            # 모델(D62)·로스터(D94)·하네스(D96)
        providers_api.router,                           # 프로바이더 프리셋·모델 목록 프록시(S13) — 키는 응답에 없다
        # 설계 어시스턴트의 라우터(D115) - 이음매(D647)가 공급자의 것을 낸다. 공급자가 없는 설치(공개판)는 빈 목록 경로 하나다
        *design_assistant.current().routers(),
        node_chat.make_router(manager, _run_is_done),   # 노드 대화(S11) — 이벤트 `node_chat` 의 발신자
        settings_api.router,                            # 벤치마크·AA 미러·자격증명·API 키·MCP 서버
        files_api.router,                               # 업로드(채팅 첨부)·작업 폴더
        runs_api.make_router(manager),                  # run·채팅 턴·세션 보관함·앱 설정·사용량·스트림
        terminal_api.router,                            # 터미널 세션(D107)
        web_engine_api.router,                          # 웹 칸 엔진 · 에이전트의 칸(D554)
        # 위임 Task·연결(hub02-task-core) — runs_api 가 채운 `manager.launchers` 로 같은 실행 배관을 부른다. 맨 끝이라 기존 순서는 그대로다
        tasks_api.make_router(manager),
        # Personal agent · 보고(hub08-personal-agents) — tasks_api 가 만든 `manager.task_service` 를 같이 쓴다(그 뒤에 와야 한다). 이것도 맨 끝이다
        inbox_api.make_router(manager),
        skills_api.router,                              # 스킬 저장소(D157) — Skills 탭. 맨 끝이라 기존 순서는 그대로다
        evals_api.router,                               # Repository Eval 정의. 실행 판정은 다음 단계다.
        repository_bundles_api.router,
        repository_library.router,                     # 연결이 켠 공개 도서관 읽기. 쓰기 도구는 없다.
        projects_api.router,                            # 프로젝트 등록 · 클론/초기화 작업(WP08)
    ):
        app.include_router(router, prefix="/api")

    @app.get("/health")
    def health(request: Request):
        # db 블록(D114): configured=false 면 파일 모드, ok=false 면 설정됐는데 못 닿는 상태(파일 모드로 동작 중).
        # 신원(D145): 200 만으로는 누가 답했는지 모른다 — 나흘 전 프로세스가 새 커밋을 모른 채 200 을 냈다(AGENTS.md 「실행」).
        # 데스크톱 셸은 자기가 준 `NABLA_INSTANCE_ID` 가 되돌아올 때만 자기 백엔드로 본다(같은 포트의 남의 서버를 오인하지 않게).
        from backend import atomic_io, engine_delegation, pc_home, procinfo

        tenancy = ground.tenancy()
        boot = getattr(app.state, "bootstrap", None) or {}
        # 인증 없이 읽는 상태에는 드라이버의 오류 원문을 싣지 않는다. 상세 진단은 로컬 `nabla db status` 에 남는다.
        configured = db.configured()
        db_ok = db.available() if configured else None
        db_status = {"configured": configured, "ok": db_ok, "url": db.masked_url() if configured else None,
                     "error": "The database is unavailable. Check nabla db status." if db_ok is False else None}
        payload = {"ok": True, "db": db_status, "version": app_version(), "commit": code_commit,
                   "instance": os.environ.get("NABLA_INSTANCE_ID") or None,
                   "pid": os.getpid(), "started": procinfo.self_started_at(), "root": str(storage.root()),
                   # 데이터 뿌리(D147) — 씨앗을 깔았나(seeded) · 병합했나(merged) · 그대로인가(current). 셸이 씨앗을 주지 않으면 null
                   "root_state": boot.get("state"), "seed_version": boot.get("seed_version"),
                   "tenancy": tenancy.health() if tenancy is not None else None}
        if request.query_params.get("store") == "1":            # 앞의 게이트웨이가 묻는다 - 적지 못하는 서버는 로그인을 갱신해 주지 못한다
            payload["storing"] = atomic_io.can_store(storage.root())
        link_id = request.headers.get(engine_delegation.LINK_HEADER)
        encoded_offer = pc_home.lookup_header(link_id) if link_id else None
        if encoded_offer:
            return JSONResponse(payload, headers={engine_delegation.LINK_HEADER: encoded_offer})
        return payload

    # 로컬 API 세션은 /health 를 포함한 기존 라우트 전부 뒤에 등록한다 — 골든은 뒤에 추가만 한다.
    app.include_router(auth_api.router, prefix="/api")
    from backend import approvals_api

    app.include_router(approvals_api.router, prefix="/api")
    from backend import audit_api

    app.include_router(audit_api.router, prefix="/api")
    from backend.hermes_import.api import router as hermes_import_router
    app.include_router(hermes_import_router, prefix="/api")
    # 기억(D175) — 맨 끝이라 기존 순서는 그대로다. 고정 경로(`/memory/search` · `/memory/pack` · `/memory/keys`)가 `{memory_id}` 앞이다
    from backend.memory import api as memory_api

    app.include_router(memory_api.router, prefix="/api")

    # 알림 채널(D182) — 기존 API 뒤에 추가해 앞의 등록 순서를 유지한다
    from backend import notifications_api

    app.include_router(notifications_api.router, prefix="/api")
    from backend import automations_api, setup_requests_api

    app.include_router(automations_api.router, prefix="/api")
    app.include_router(setup_requests_api.router, prefix="/api")

    tenancy_router = _tenancy_router()
    if tenancy_router is not None:
        app.include_router(tenancy_router, prefix="/api")

    from backend import assignment

    app.include_router(assignment.router, prefix="/api")

    # 연결 초안 팀(orchestration PRD §13, AM1) - 기존 라우트 전부 뒤에 더한다. 라우트 골든은 뒤에 더하기만 한다
    from backend import team_drafts_api

    app.include_router(team_drafts_api.router, prefix="/api")

    # Builder Studio 에이전트의 쓰기 문 · 켜짐 판정 조회(D195) — 맨 끝이라 기존 순서는 그대로다
    from backend import agent_specs_api

    app.include_router(agent_specs_api.router, prefix="/api")

    # 연결 열쇠(D201, PRD #114 L1) - 연결 문서 읽기와 열쇠 발급 · 회전 · 철회. 맨 끝이라 기존 순서는 그대로다
    from backend import connection_keys_api

    app.include_router(connection_keys_api.router, prefix="/api")

    # 종량 API 비용 문의 정책 · 승인 · 오늘의 합계(Nebula N1 design §6) - 맨 끝이라 기존 순서는 그대로다. 쓰기는 모두 브라우저 세션만이다
    from backend import spend_api

    app.include_router(spend_api.router, prefix="/api")

    # 사람 관리(초대 · 역할 · 빼기)와 접속 표시(LP2, D482) - 맨 끝이라 기존 순서는 그대로다. 사람 여럿 모드가 아니면 전부 404 이고, 관리 라우트는 이 PC 앞의 토큰 세션만 닿는다.
    # 라우터는 팀 구현의 것이다(`owner_identity` - `people_api` 가 붙인다). 팀 모듈이 없는 설치(공개판)는 붙일 것이 없다
    from backend import owner_identity

    for team_router in owner_identity.current().routers():
        app.include_router(team_router, prefix="/api")

    # 원격 MCP 의 OAuth(D553)는 MCP 처리 코드(backend/mcp)가 있는 설치에서만 선다 — 공개판에는 그 꾸러미가 없다(2026-11-14 결정)
    remote_oauth = remote_oauth and optional_modules.present("backend.mcp")
    app.state.remote_oauth = remote_oauth
    if remote_oauth:
        from backend import mcp_oauth_api

        app.include_router(mcp_oauth_api.router, prefix="/api")

    # 옛 에이전트 팀 주소는 같은 처리기를 부른다(D501).
    app.include_router(team_drafts_api.legacy_router, prefix="/api")

    # 공식 Apps 카탈로그와 에이전트별 연결(D500) - 맨 끝이라 기존 순서는 그대로다. 권한을 넓히는 쓰기는 브라우저 세션만이다.
    # Apps 는 MCP 다리(backend/mcp/app_server · app_bridge)로 돈다 - MCP 처리 코드가 없는 설치(공개판)에는 Apps 라우트가 없다(D663, 화면도 숨는다)
    mcp_present = optional_modules.present("backend.mcp")
    if mcp_present:
        from backend import apps_api

        app.include_router(apps_api.router, prefix="/api")

    # 프로젝트 작업 공간의 준비 표면은 맨 끝에 붙여 기존 라우트 순서를 지킨다.
    from backend import worktrees_api

    app.include_router(worktrees_api.router, prefix="/api")

    # 세션 상태 · 미읽음 표지와 worktree/project 롤업(WP22, D169) — 맨 끝이라 기존 순서는 그대로다
    from backend import session_state_api

    app.include_router(session_state_api.router, prefix="/api")

    # 앱 연결 요청 · 승인 · 로그인(Apps — agent-apps-gallery PRD §7 의 MK3 줄) - Apps 의 읽기 · 관리 라우트 뒤에 더한다. 골든은 뒤에 더하기만 한다
    if mcp_present:
        from backend import app_access_api

        app.include_router(app_access_api.router, prefix="/api")

    # 하드 스톱의 승인 계약(WP17) - 기존 순서 뒤에만 추가하고 정책과 무관하게 세션만 받는다.
    from backend import hard_stops_api

    app.include_router(hard_stops_api.router, prefix="/api")

    # 첫 실행 온보딩의 사람별 기록(D512) - 자기 기록만 다루고 기존 순서 뒤에만 더한다
    from backend import onboarding_api

    app.include_router(onboarding_api.router, prefix="/api")

    # 에이전트 handoff 요청 · 사람의 승인(agent-handoff 설계) - 승인은 브라우저 세션만이고 사람이 여는 터미널과 같은 문으로 띄운다. 기존 순서 뒤에만 더한다
    from backend import agent_handoffs_api

    app.include_router(agent_handoffs_api.router, prefix="/api")

    # 에이전트 자기 설정의 앱(native apps) - Apps 카탈로그 앱을 그 에이전트의 공식 경로로 넣고 뺀다. 기존 순서 뒤에만 더한다
    from backend import native_apps_api

    app.include_router(native_apps_api.router, prefix="/api")
    # 봇 대화(D587) - 연결 범위의 대화 라우트와 사람의 승인 · 거절 · 멈춤. 승인은 브라우저 세션만이다. 기존 순서 뒤에만 더한다
    from backend import chat_operate_api

    app.include_router(chat_operate_api.router, prefix="/api")

    # Nabla network(D592) - 연결 범위의 메시지 라우트와 사람의 대화 열기 · 메일 읽기. 여는 것은 브라우저 세션만이다. 기존 순서 뒤에만 더한다
    from backend import network_api

    app.include_router(network_api.router, prefix="/api")

    # 구조화된 에이전트 인계 꾸러미(get_handoff_pack · submit_handoff · respond_handoff) - 연결 범위의 인계 라우트. 능력 `handoffs` 가 켜진 연결만 지난다
    from backend import handoff_packs_api

    app.include_router(handoff_packs_api.router, prefix="/api")

    # 코딩 스레드(D761) - 연결한 비서가 Chat 의 스레드를 보고 열고 메시지를 보내는 연결 범위의 라우트. 능력 `threads` 가 켜진 연결만 지난다. 기존 순서 뒤에만 더한다
    from backend import assistant_threads_api

    app.include_router(assistant_threads_api.router, prefix="/api")

    # 한 사람의 에이전트 목록 · 등록 · 일 맡기기(D754) - 연결 범위의 라우트. 능력 `agents` 가 켜진 personal 연결만 지난다. 기존 순서 뒤에만 더한다
    from backend import agent_directory_api

    app.include_router(agent_directory_api.router, prefix="/api")

    # 에이전트의 Nostr 신원(D589) - 읽기는 처음 필요할 때 만들고(lazy), 쓰기는 브라우저 세션만이다. 기존 순서 뒤에만 더한다
    from backend import nostr_identity_api

    app.include_router(nostr_identity_api.router, prefix="/api")

    # dev loop(D629) - 연결 범위의 프로젝트 · worktree 라우트(MCP 도구 넷). 능력 `dev_loop` 가 켜진 연결만 지나고, 켜는 것은 브라우저 세션만이다. 기존 순서 뒤에만 더한다
    from backend import dev_loop_api

    app.include_router(dev_loop_api.router, prefix="/api")

    # 개인 에이전트 깨우기(D499) - Settings 의 사람 라우트(쓰기는 브라우저 세션만)와 연결 범위의 MCP Events 구독 라우트 셋(그 연결의 열쇠만, `connection_keys.ROUTES` 의
    # `events` 줄). 기존 순서 뒤에만 더한다. 깨우기는 MCP Events 와 원격 MCP 의 개인 에이전트 몫이라 MCP 처리 코드가 없는 설치(공개판)에는 없다(D663)
    if mcp_present:
        from backend import pa_wake_api

        app.include_router(pa_wake_api.router, prefix="/api")

    # 채팅 엔진(D648 · D649) - 엔진이 그 연결의 열쇠로 부르는 제어 평면(`/api/connections/{conn_id}/engine/*`, 능력 `chat_engine`)과 화면의 주인 라우트
    # (`/api/engine/*`). 기존 순서 뒤에만 더한다
    from backend import chat_engine_api, problem_reports_api

    app.include_router(chat_engine_api.router, prefix="/api")

    # Nabla 가 만든 엔진 스레드(D651 3단계) - TUI 의 대화 · Inbox 의 엔진 요청 · 상대 목록의 주인 라우트(`/api/engine/threads*` · `/api/engine/requests` ·
    # `/api/engine/targets`). 기존 순서 뒤에만 더한다
    from backend import engine_threads_api

    app.include_router(engine_threads_api.router, prefix="/api")

    # Nabla Connect (D684) - 기기 간 원격 연결 · 호스트 터널 · 승인 · PeerLinks 제어(`/api/connect/*`). 맨 끝이라 기존 순서는 그대로다
    from backend import connect_api

    app.include_router(connect_api.router, prefix="/api")

    # 본인의 다른 컴퓨터 - 이 앱의 화면이 그 컴퓨터에 부탁하는 길(`/api/computers/*`, D883)과, 그 컴퓨터가 이 앱에 부탁하는 길(`/api/provider-accounts` · `/api/provider-sign-ins*`,
    # 대화에 선 카드 `/api/new-agents*` · `/api/chat-cards/*` D886)
    from backend import away_agents, away_cards, away_lists, away_runs, away_sign_ins, computers_api

    app.include_router(computers_api.router, prefix="/api")
    app.include_router(away_sign_ins.router, prefix="/api")
    app.include_router(away_agents.router, prefix="/api")
    app.include_router(away_cards.router, prefix="/api")
    app.include_router(away_lists.router, prefix="/api")
    app.include_router(away_runs.make_router(manager), prefix="/api")

    # 단일 출처 런타임 역프록시(D685 M2) - `/api/runtime` · `/api/runtime/{path}` HTTP+WS. 맨 끝이라 기존 순서는 그대로다
    app.include_router(runtime_proxy_api.router, prefix="/api")

    # 연결 범위의 Routine 읽기 · 만들기 · 고치기(`/api/connections/{conn_id}/routines*`, 능력 `routines`). 맨 끝이라 기존 순서는 그대로다
    from backend import connection_routines_api

    app.include_router(connection_routines_api.router, prefix="/api")

    # 계정 의존성 검사 · 명시적 재바인딩(`/api/account-dependencies/*`, prop-2026-12-08-3). 맨 끝이라 기존 순서는 그대로다
    from backend import account_dependencies_api

    app.include_router(account_dependencies_api.router, prefix="/api")

    # 같은 주인의 믿는 에이전트 정책(D741) - 짝 없는 메시지 · 승인 없는 인수인계를 켜고 끈다. 켜기는 브라우저 세션만이다. 맨 끝이라 기존 순서는 그대로다
    from backend import agent_trust_api

    app.include_router(agent_trust_api.router, prefix="/api")

    # 팀 검증 기준선 승인 조회 · 사람의 결정(브라우저 세션 전용). 맨 끝이라 기존 순서는 그대로다
    from backend import verification_baseline_api

    app.include_router(verification_baseline_api.router, prefix="/api")

    # 스웜의 읽기 · 조작과 노드 카드(D765). 시작은 `POST /api/runs` 그대로다. 맨 끝이라 기존 순서는 그대로다
    app.include_router(swarm_api.make_router(manager), prefix="/api")

    # Labs 화면(`/api/labs/{path}`) - 모델을 받고 가르치고 켜는 프로세스로 넘긴다. 브라우저 세션만이다. 맨 끝이라 기존 순서는 그대로다. 공개판에는 없다
    if optional_modules.present("backend.labs_api"):
        from backend import labs_api

        app.include_router(labs_api.router, prefix="/api")

    # 대화에서 스웜 시작하기(D808) — 카드의 Start 와 그 스웜이 어디까지 왔는가. 끝난 결과를 그 대화로 보내는 일도 이 라우터의 수명이다. 맨 끝이라 기존 순서는 그대로다
    app.include_router(chat_swarms_api.make_router(manager), prefix="/api")

    # 평가의 문제로 에이전트를 시험하기(D806) — 무엇을 견줄지 · 시작 · 결과 · 나은 설정 옮기기. 맨 끝이라 기존 순서는 그대로다
    app.include_router(eval_runs_api.make_router(manager), prefix="/api")

    # 준비된 팀(D812)의 목록과 더하기. 맨 끝이라 기존 순서는 그대로다
    app.include_router(ready_teams_api.router, prefix="/api")

    # 프로젝트를 맡은 비서(D813) — 맡기기와, 그 비서의 상태 · 보고 도구. 맨 끝이라 기존 순서는 그대로다
    app.include_router(project_managers_api.router, prefix="/api")

    # 문서 미리보기의 한중일 글꼴(D875). 맨 끝이라 기존 순서는 그대로다
    app.include_router(preview_fonts.router, prefix="/api")

    # 이 PC 의 문제 신고와 채팅 엔진의 두 길(D897).
    app.add_middleware(problem_reports_api.NoStore)
    app.add_exception_handler(problem_reports_api.ReportRefusal, problem_reports_api.refusal)
    app.include_router(problem_reports_api.router, prefix="/api")
    if optional_modules.present("backend.insights_api"):
        from backend import insights_api

        app.include_router(insights_api.router, prefix="/api")

    return app


app = create_app(remote_oauth=True)
