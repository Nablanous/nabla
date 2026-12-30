"""에이전트 세션 — 노드가 소유하는 실행 수명 (D108 · M2).

두 전송로가 있다.

- `HeadlessSession` — 기존 벤더 어댑터(`Adapter.call`) 위에 **재개 토큰**을 얹은 것이다.
  첫 `send()` 는 새 대화, 이후 `send()` 는 어댑터가 돌려준 `session_token` 으로 재개한다.
  라이브 출력은 어댑터의 `on_progress` 조각을 그대로 `on_output` 으로 넘긴다. 정확한
  최종 텍스트·토큰·세션 id 가 여기서 나온다 — 노드 사이 데이터 흐름의 기본 전송로다.
- `PtySession` — `backend/terminal` 위에 얹은 **살아 있는 터미널**이다(D107). 하네스
  카탈로그 행으로 TUI 를 띄우고, 프롬프트를 넣고(`inject`), 턴이 끝날 때까지 기다린 뒤
  (`idle` — 훅 신호 또는 정적), 답을 **에이전트 자기 세션 저장소**에서 읽는다(`answer_source`,
  `confidence: exact`, S9). 못 읽으면 화면 스크랩(`scrape`)이 `high|low|none` 으로 폴백한다.
  상속 데스크탑 노드의 기본 전송로다(D111·S9) — 관전·개입이 되고 답은 근사가 아니다.

⚠️ 회수. PTY 는 살아 있는 프로세스라 run 이 끝나거나 멈추면 반드시 `close()` 되어야 한다.
러너의 `run()` finally 와 `request_stop()` 이 전 세션을 닫는다. Headless 는 닫을 것이 없다.
"""
from __future__ import annotations

import asyncio
import functools
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from backend import api_errors
from backend.executor import file_work
from backend.executor.failure import human_cli_error, screen_vendor_error as _screen_vendor_error
from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, DIALOG_ERROR, FEEDBACK_ERROR, UNREACHED_ERROR, Adapter, AdapterResult, AgentSession, tell_status,
)
from backend.executor.adapters.isolation import AMBIGUOUS_RESUME_ERROR
from backend.executor.turn_steps import TurnSteps

log = logging.getLogger(__name__)

def _bind_node(session: Any, nid: Optional[str]) -> None:
    """턴을 보내는 노드를 터미널에 붙인다(`TerminalSession.bind_node`). 시험의 덕 타이핑 터미널에는 이 메서드가 없을 수 있다."""
    bind = getattr(session, "bind_node", None)
    if callable(bind):
        bind(nid)


def _dialog_on_screen(session: Any) -> Optional[str]:
    """지금 화면이 승인·신뢰 대화상자면 사유, 아니면 None — 타이핑 직전 검사(V2-E-13).

    링버퍼 끝만 그린다: 대화상자는 지금 화면에 있는 것이고, 버퍼 전부를 격자로 다시 그리면 턴마다 수십만 글자를 먹인다.
    """
    from backend.terminal import scrape

    try:
        tail = session.buffer()[-65536:]
        rows = scrape.render(tail, cols=session.cols, rows=session.rows)
        screen = scrape.clean(rows)
    except Exception:  # noqa: BLE001 — 무엇이 떠 있는지 모르는 화면에 Enter 를 치지 않는다(D890)
        log.warning("pty session %s: its screen could not be drawn", getattr(session, "id", None), exc_info=True)
        return f"{DIALOG_ERROR} — Nabla could not read the screen; the prompt was not typed"
    if scrape.looks_like_dialog(screen) or scrape.picking(rows) or scrape.kimi_trust_prompt(rows) is not None:
        return f"{DIALOG_ERROR} — answer it in the terminal pane; the prompt was not typed"
    return None


#: Windows 의 명령줄은 32,767자까지다 - 대신 싣는 지시 파일과 프롬프트를 더해 이만큼을 넘으면 지시 파일은 자리만 적는다(D890)
NOTES_ROOM = 16_000
# kimi 신뢰 대화상자에 답하는 횟수·한 번의 대기 — 네 번 × 4초면 부팅 직후 흘린 Enter 를 넉넉히 다시 넣는다(최악 16초).
TRUST_ANSWER_TRIES = 4
TRUST_ANSWER_WAIT_S = 4.0


def _scratch_workspace(cwd: Any) -> bool:
    """Nabla 가 만든 노드 작업 폴더(스크래치 뿌리 아래)인가 — 사용자가 고른 폴더(D16 공유 작업 폴더)가 아니다."""
    from backend import hostpath

    try:
        Path(cwd).resolve().relative_to(Path(hostpath.scratch_root()).resolve())
        return True
    except (ValueError, OSError, TypeError):
        return False


async def _answer_scratch_trust(session: Any, cwd: Any) -> bool:
    """kimi 의 폴더 신뢰 대화상자가 떠 있고 그 폴더가 Nabla 의 스크래치 작업 폴더면 기본 선택('신뢰')을 Enter 로 고른다.

    codex 는 같은 판단을 argv 로(`hooks.trust_args`), kimi 는 2.3 부터 환경으로 받는다(`kimi_cli.in_window`, D890). 그보다 오래된 kimi 는 매 run 이 새 폴더라
    첫 화면마다 대화상자가 떠, 타이핑한 프롬프트가 거기 먹혔다(2026-09-27). 답하는 것은 **넷이 다 맞을 때뿐이다** — 대화상자가
    맨 아래 활성 요소이고 커서가 '신뢰'에 있으며, 신뢰가 띄울 프로젝트 MCP 목록이 없고, 폴더가 스크래치 뿌리 아래이고, 믿으면 듣게 될 것이
    그 폴더에 하나도 없다(`folder_trust.holds`, 화면은 허락 목록을 말하지 않는다). 사용자 폴더나 MCP 목록이 있는 폴더는 사람의 결정이라
    건드리지 않는다 — 뒤의 타이핑 가드(`_dialog_on_screen`)가 그 turn 을 대화상자 실패로 멈춘다(V2-E-13). 신뢰 기록은 kimi 가 자기
    홈(`workspace-trust/`)에 남긴다.

    ⚠️ 부팅 직후의 Enter 를 kimi 가 **가끔 흘린다**(2026-09-27 실측 — 같은 순서로 여섯 번 중 두 번 대화상자가 그대로 남았다).
    그래서 보내고 다시 그려질 때까지 기다린 뒤 대화상자가 아직 활성이고 커서가 여전히 '신뢰'에 있을 때만 다시 보낸다(최대 네 번).
    돌려주는 값은 대화상자가 사라졌는가다.
    """
    from backend import folder_trust
    from backend.terminal import idle, scrape

    def current() -> Optional[dict[str, bool]]:
        try:
            return scrape.kimi_trust_prompt(
                scrape.render(session.buffer()[-65536:], cols=session.cols, rows=session.rows))
        except Exception:  # noqa: BLE001 — 못 그리면 답하지 않는다(가드가 판정한다)
            return None

    prompt = current()
    if prompt is None or prompt["mcp_targets"] or not _scratch_workspace(cwd) or await asyncio.to_thread(folder_trust.holds, cwd, "kimi"):
        return False
    for _ in range(TRUST_ANSWER_TRIES):
        if prompt is None:
            return True
        if not prompt["default_on_trust"] or prompt["mcp_targets"]:
            return False                         # Enter 가 '불신 = 종료'를 고를 수 있는 화면 — 손대지 않는다
        started = time.time()
        session.write("\r")
        await idle.wait_idle(session, quiet_ms=idle.BOOT_QUIET_MS, timeout=TRUST_ANSWER_WAIT_S, since=started)
        prompt = current()
    return prompt is None


#: Codex 의 창이 뜨는 동안 그 화면을 찾는 시간. 찾는 일은 답을 기다리는 일 곁에서 돌아 아무것도 늦추지 않는다
RESTRICTED_WAIT_S = 90.0


async def _open_restricted(session: Any) -> None:
    """Codex 가 믿지 않는다고 말하며 띄운 폴더 앞에서 멈춰 있으면 `Open restricted` 를 Enter 로 고른다(D890).

    0.160 부터의 창은 그런 폴더마다 이 화면을 먼저 보인다(0.150 에는 없다, 공개 소스). 그대로 열면 프로젝트의 설정은 꺼진 채이고 사람의 Codex 에 적힌 믿음도 바뀌지 않는다 - 이
    실행이 이미 고른 것이다. 커서가 그 줄에 있을 때만 누르고, Enter 를 흘릴 수 있어 화면이 남아 있으면 다시 누른다(`_answer_scratch_trust` 와 같은 까닭)."""
    from backend.terminal import scrape

    def shown() -> bool:
        try:
            return scrape.codex_restricted_prompt(scrape.render(session.buffer()[-65536:], cols=session.cols, rows=session.rows))
        except Exception:  # noqa: BLE001 — 못 그린 화면에는 누르지 않는다
            return False

    until, tries = time.monotonic() + RESTRICTED_WAIT_S, 0
    while tries < TRUST_ANSWER_TRIES and time.monotonic() < until and session.alive:
        if shown():
            session.write("\r")
            tries += 1
            await asyncio.sleep(1.0)
        elif tries:
            return
        await asyncio.sleep(0.2)


# 옛 token_path:last 기록을 읽기 위한 표식. 특정 대화를 식별하지 못하므로 새로 발급하거나
# 벤더에 재개 인자로 보내지 않는다(external_cli.LAST_SESSION 과 같은 값).
LAST_SESSION = "__last__"


def _adapter_reports_session(adapter: Any) -> bool:
    """어댑터가 출력에서 세션 id 를 스스로 꺼내 주는가 — 외부 CLI 의 선언(`cli.session_path`·`session_args`)."""
    cli = getattr(adapter, "cli", None)
    return isinstance(cli, dict) and bool(cli.get("session_path") or cli.get("session_args"))


class HeadlessSession(AgentSession):
    """어댑터 1회 호출을 세션으로 감싼다 — 재개 토큰이 상태의 전부다.

    재개 능력은 **manifest 가 실측한 것**(`engine.resume`, M1 프로브)이 models.json 의
    `supports_session` 을 이긴다. 토큰은 보통 어댑터가 stdout 에서 뽑아 주지만, 벤더에 따라
    토큰이 없는 재개 방식이 있다(`token_path`): `cwd`는 같은 작업 폴더를 열쇠로 기록한다.
    구형 `last`는 다른 프로세스의 대화와 구분할 수 없어 발급하지 않고, 과거 표식으로 직접
    재개하면 명확한 오류를 낸다. 노드 후속 대화는 이 경우 기록 문맥으로 새로 시작한다.
    """

    def __init__(self, adapter: Adapter, *, manifest: Optional[dict[str, Any]] = None):
        self.adapter = adapter
        self.turn_lock = asyncio.Lock()
        self.manifest = manifest or {}
        self.token: Optional[str] = None
        # 이 run 밖에서 심은 재개 열쇠(채팅의 앞 턴, S11)를 **채택했을 때** 러너(`_session_for`)가 그 값을 적는다 - 이 세션이 낯선 계보에서 시작했다는 표지다(D406).
        # 열쇠를 심었다는 사실만으로는 부족하다: 재개할 수 없는 세션은 `send` 가 그 열쇠를 버리고 새 대화를 연다.
        self.planted_token: Optional[str] = None
        self.calls = 0
        engine = (self.manifest.get("engine") or {})
        self.resume_spec = engine.get("resume") if isinstance(engine.get("resume"), dict) else None
        self.token_path = str((self.resume_spec or {}).get("token_path") or "") or None
        # manifest 의 재개 템플릿은 어댑터가 **실제로 argv 에 적용할 때만** 능력이다. 토큰을 받기만 하고
        # 버리는 어댑터(능력 선언 `supports_manifest_resume` 없음)에 대고 resume=True 를 내걸면 러너는
        # 강등 신호 없이 새 대화를 이어 붙인다(검토 루프 2 #1). 토큰 자체는 아래 `send` 가 여전히
        # 넘긴다 — 무시되는 것은 무해하고, "가능하다" 는 주장만 능력 선언에 묶는다.
        honors = bool(getattr(adapter, "supports_manifest_resume", False))
        self._manifest_resume = bool(self.resume_spec)
        # API 어댑터(S13)는 벤더 세션이 없지만 `history` 를 받는다 — 세션 층이 기억 파일(api_memory)을 세션으로 삼고
        # 그 id 를 토큰으로 낸다. 그래서 "재개할 수 있다" 가 참이다(러너의 강등 신호가 안 나고 레코드에 토큰이 실린다).
        self._history_ok = bool(getattr(adapter, "accepts_history", False))
        resume = bool(getattr(adapter, "supports_session", False)
                      or (self.resume_spec and honors) or self._history_ok)
        # 토큰을 얻을 원천이 없으면 재개할 수 없다(A-15). `token_path: last`(opencode)는 "가장 최근 대화" 라 세션 층이
        # 토큰을 발급하지 않고(아래 `send`), 어댑터가 출력에서 세션 id 를 꺼내는 경로(`cli.session_path`)도 없으면
        # 매 호출이 새 대화다 — 그런데 재개 가능으로 광고해 `session_downgrade` 경고가 나지 않았다.
        if self.token_path == "last" and not self._history_ok and not _adapter_reports_session(adapter):
            resume = False
        self.capabilities = {
            "stream": True,
            "resume": resume,
            "pty": False,
        }

    async def send(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_output: Optional[Callable[[dict], None]] = None,
        use_session: bool = False,
        images: Optional[list[Any]] = None,
    ) -> AdapterResult:
        if use_session and self.token == LAST_SESSION:
            return AdapterResult(text="", duration=0.0, ok=False, error=AMBIGUOUS_RESUME_ERROR)
        may_resume = self.capabilities["resume"] or self._manifest_resume
        resume = self.token if (use_session and may_resume) else None
        # 어댑터는 `node_spec.memory == "session"` 일 때만 재개 인자를 붙인다. session_scope
        # 로 세션을 켠 노드도 같은 길을 타게 여기서 맞춘다(스키마 기본 memory 는 stateless).
        spec = {**node_spec, "memory": "session"} if use_session else dict(node_spec)
        # 프로브가 실측한 argv·스트림·재개 방식(manifest engine.*)을 어댑터에 넘긴다 — 있으면
        # 어댑터의 추정보다 이긴다. 검증을 지난 노드가 아니라 어댑터 호출용 사본이라 스키마와 무관.
        eng = self.manifest.get("engine") if isinstance(self.manifest.get("engine"), dict) else None
        from backend.accounts import store as accounts
        if self.manifest and accounts.launch_env(self.manifest):
            account = accounts.effective(self.manifest)
            if account:
                spec["_account"] = account
        if eng and any(k in eng for k in ("headless", "stream", "resume")):
            spec["_engine"] = {k: eng[k] for k in ("headless", "stream", "resume") if k in eng}
        self.calls += 1
        # 기억 파일 갈래(S13) — 토큰(없으면 새로 발급)의 마지막 `memory_window` 쌍을 history 로 넘긴다. `accepts_history` 어댑터에만
        # kwargs 로 준다(CLI 어댑터의 시그니처는 그대로). stateless 면 history 도 토큰도 없다.
        extra: dict[str, Any] = {}
        if self._history_ok:
            history: list[dict[str, str]] = []
            if use_session:
                from backend.executor import api_memory

                if api_memory.is_token(self.token):
                    history = await file_work.away(functools.partial(api_memory.load, self.token, window=spec.get("memory_window") or api_memory.DEFAULT_WINDOW))
                else:
                    self.token = api_memory.new_token()     # 새 대화 — 읽을 것이 없다
            extra["history"] = history
        if images and getattr(self.adapter, "inline_images", False):
            # 실린 그림(D585) — 그림 칸을 짓는 어댑터에만 넘긴다(CLI 어댑터의 시그니처는 그대로). 기억 파일에는 글만 남는다(`api_memory.append`)
            extra["images"] = images
        res = await self.adapter.call(
            prompt, spec, workspace_dir,
            resume_token=resume, timeout=timeout, artifacts_dir=artifacts_dir,
            shared_workspace=shared_workspace, context_md=context_md,
            permission=permission, system_prompt=system_prompt,
            on_progress=on_output, **extra,
        )
        if self._history_ok and use_session and res.ok and self.token:
            from backend.executor import api_memory

            try:
                # 기억 찾기가 붙은 차례(D799)의 안내는 그 차례의 것이다 — 다음 차례의 안내가 그때의 것을 다시 말한다
                said = (node_spec.get("_memory_lookup") or {}).get("plain") or prompt
                _, cancelled = await file_work.through(api_memory.append, self.token, said, res.text)
                if cancelled is not None:
                    raise cancelled
            except (OSError, ValueError):
                pass                                # 기억이 안 남는 것이 답을 죽이면 안 된다
        if res.session_token:
            self.token = res.session_token
        elif use_session and may_resume and self.token is None and res.ok:
            # 토큰 없는 재개 방식 — 첫 호출이 끝난 뒤 세션 층이 토큰을 정한다
            if self.token_path == "cwd":
                self.token = str(Path(workspace_dir).resolve())
            # ID 없는 '최근 대화' 표식은 새로 발급하지 않는다. 다른 프로세스가 만든
            # 대화와 구별할 수 없으므로 다음 턴은 실제 ID 또는 명시적 context가 필요하다.
        return res

    def close(self) -> None:
        return None


class PtySession(AgentSession):
    """살아 있는 터미널 하나. 첫 `send()` 가 TUI 를 띄우고, 이후 `send()` 는 같은 터미널에
    타이핑한다. 답은 **저장소 리더가 먼저**(`confidence: exact`), 못 읽으면 화면 스크랩이다 —
    `AdapterResult` 에 `confidence`·`answer_source`·`screen`·`typed` 속성을 얹는다(S9).
    """

    #: 답이 끝났다고 볼 정적(ms). `terminal.idle.QUIET_MS` 와 같은 뜻이다.
    QUIET_MS = 1_200
    #: 리더 유예(S9) — 첫 정적 뒤 저장소에 아직 이 턴의 답이 없으면(훅 없는 벤더가 생각하는 중) 이만큼은 다시 읽어 본다.
    #: 정적은 추정이지만 저장소의 assistant 메시지는 사실이다 — 그것이 생길 때까지 스크랩으로 떨어지지 않는다.
    READER_GRACE_S = 45.0
    READER_RETRY_S = 2.0
    #: 저장소 폴링(실팀 2회차, 2026-09-07) — 상태줄 시계·스피너가 매초 그리는 TUI 는 한 번도 조용해지지 않는다(hermes 는
    #: 4분 동안 0회). 리더 spec 이 있으면 정적을 기다리지 않고 이 간격마다 저장소를 본다. 명령 kind(hermes·opencode 의
    #: `sessions list`·`export` 서브프로세스)는 무거우니 더 드물게.
    READER_POLL_S = 3.0
    READER_POLL_COMMAND_S = 10.0
    #: 이 턴의 기록 파일을 찾은 뒤 그 꼬리를 읽는 간격(D790) — 화면의 대화가 도는 일을 따라간다. 새로 붙은 줄만 읽는다.
    STEPS_POLL_S = 1.0

    def __init__(self, row: dict[str, Any], *, agent_id: Optional[str] = None,
                 env: Optional[dict[str, str]] = None, yolo: bool = True,
                 label: str = "", run_id: Optional[str] = None,
                 node_id: Optional[str] = None,
                 manifest: Optional[dict[str, Any]] = None,
                 api_base: Optional[str] = None, transcript: Optional[Path] = None):
        if not row or not row.get("launch"):
            raise ValueError("pty transport needs a harness catalog row with a launch argv")
        self.row = row
        self.turn_lock = asyncio.Lock()
        self.agent_id = agent_id
        self.env = env
        self.yolo = yolo
        self.label = label or str(row.get("name") or row.get("id") or "agent")
        # 세션 꼬리표(S3) — 터미널 대장에 실려 화면이 "이 run 의 이 노드" 로 세션을 고른다
        self.run_id = run_id
        self.node_id = node_id
        self.transcript = Path(transcript) if transcript is not None else None
        self.close_reason = "closed"
        # S9 — manifest(`engine.answer_source`·hermes `--profile` 실측)와 훅이 닿을 서버. `api_base` 가 None 이면
        # (`nabla run` CLI) 훅 없이 유휴 감지로 끝을 잰다 — 리더는 그대로 돈다.
        self.manifest = manifest or {}
        self.api_base = api_base
        self._sid: Optional[str] = None            # 미리 정한 터미널 id — 훅 argv·NABLA_TERMINAL_ID 와 같은 값
        self.store_session: Optional[str] = None   # 리더가 쓸 벤더 세션 id(claude `--session-id`)
        self.resume_token: Optional[str] = None    # 레코드에 남길 재개 열쇠(S11) — 리더가 답을 찾은 뒤 벤더별로 정한다
        self._launch_env: Optional[dict[str, str]] = None
        self._model_entry: dict[str, Any] = {}
        self._requested_model: Optional[str] = None
        self.session = None            # backend.terminal.session.TerminalSession
        self.token: Optional[str] = None
        self.calls = 0
        self._consumed = 0             # 직전 send 가 읽고 간 버퍼 길이 — 답은 그 뒤부터다
        self.capabilities = {"stream": True, "resume": True, "pty": True}

    def _command(self) -> Optional[str]:
        launch = self.row.get("launch") or []
        return str(self.row.get("detect") or (launch[0] if launch else "") or "") or None

    @property
    def terminal_id(self) -> Optional[str]:
        return getattr(self.session, "id", None)

    async def send(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_output: Optional[Callable[[dict], None]] = None,
        use_session: bool = False,
        images: Optional[list[Any]] = None,
    ) -> AdapterResult:
        from backend import answer_source as store
        from backend import folder_trust
        from backend.executor.adapters import codex_cli, external_cli
        from backend.executor.adapters.cli_common import clean_env
        from backend.terminal import hooks, idle, inject, scrape
        from backend.terminal import session as term

        started = time.time()
        # 턴 표지(V2-E-5) — 저장소 리더는 이 표지가 든 프롬프트의 턴만 이 턴으로 읽는다. 같은 작업 폴더의 사용자 대화(Orca 의
        # kimi·codex)가 이 노드의 exact 답이 되지 않게. 스크랩의 메아리 대조도 표지까지 포함한 **타이핑한 본문**으로 한다.
        nonce = store.new_turn_nonce()

        def spoken(*more: str) -> str:
            # TUI 에는 system 채널이 없다 — 정체성·역할은 프롬프트 앞 프리앰블로(kimi·grok 규약).
            return store.with_turn_mark("\n\n".join([*(p for p in (system_prompt, context_md, *more) if p), prompt]), nonce)

        body = spoken()
        nid = node_spec.get("id")

        first = self.session is None or not self.session.alive
        typed = None
        restricted = False
        try:
            if first:
                if self.session is not None:
                    # 앞 send가 마지막 화면을 읽은 죽은 TUI는 교체 전에 닫아 기록과 자원을 정리한다.
                    self.close(reason="exited")
                mode = self.row.get("inject") or "argv"
                # id 는 **띄우기 전에** 정한다(S9) — 훅 argv 와 env 가 같은 id 를 든다.
                self._sid = uuid.uuid4().hex[:12]
                vendor_uuid = str(uuid.uuid4())
                # 노드의 모델 · 강도는 그 가족이 실측으로 오른 다이얼만 싣는다(`hooks.PTY_DIALS`) — 표에 없으면 지금처럼 CLI 자기 설정
                dials = hooks.pty_dials(self.row)
                pty_model = (node_spec.get("model") or {}).get("submodel") if "model" in dials else None
                pty_effort = node_spec.get("effort") if "effort" in dials else None
                # 그 모델의 엔트리 명령 — launch 는 이 행 자신의 엔트리일 때만 모델을 싣는다(`hooks.launch_dials`)
                self._model_entry = _model_entry((node_spec.get("model") or {}).get("id")) if pty_model else {}
                wsl = (self.manifest.get("engine") or {}).get("wsl_distro")
                from backend.accounts import store as accounts
                env = {**(self.env if self.env is not None else clean_env()), "NABLA_TERMINAL_ID": self._sid,
                       **hooks.launch_env(self.row, effort=pty_effort), **accounts.launch_env(self.manifest)}
                # 작업 폴더의 설정이 스스로 시작하는 것에 대한 사람의 답(D890). WSL 안의 CLI 는 여기서 판도 홈도 읽지 못해 재지 않은 에이전트로 본다
                folder, agent = Path(workspace_dir), "other" if wsl else external_cli.project_agent(self.row["launch"][0])
                state = await asyncio.to_thread(folder_trust.state, folder, agent)
                left_out = folder_trust.LEFT_OUT.get(state)
                if (agent, state) == ("codex", "none") and await asyncio.to_thread(folder_trust.holds, folder, agent):
                    state = "ask"                # 시작하는 것은 없어도, 믿는다고 말하며 띄우면 `.codex/rules` 의 허락이 듣는다
                restricted = agent == "codex" and state in folder_trust.LEFT_OUT
                if restricted:
                    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
                    body = spoken(await asyncio.to_thread(codex_cli.project_notes, folder, home, max(0, NOTES_ROOM - len(body))))
                if wsl:
                    # Windows용 훅 경로를 Linux CLI에 넘기지 않는다. 완료·답은 PTY 화면에서 읽는다.
                    head, extra = [], []
                else:
                    head, extra = hooks.launch_extra(
                        self.row, self.manifest, self._sid, api_base=self.api_base,
                        cwd=None if state in folder_trust.LEFT_OUT else folder, session_uuid=vendor_uuid, model=pty_model, effort=pty_effort,
                        model_command=self._model_entry.get("command"))
                # 같은 창을 이어 쓸 때도 실제로 띄울 때 넘긴 이름만 안다.
                self._requested_model = pty_model if "--model" in extra else None
                self.store_session = vendor_uuid if "--session-id" in extra else None
                argv = inject.launch_argv(self.row, None if inject.needs_typing(mode) else body,
                                          yolo=self.yolo, extra=extra, extra_head=head)
                if wsl:
                    from backend.agent_catalog import wsl_argv
                    argv = await asyncio.to_thread(wsl_argv, self.manifest, argv)
                env.pop("NABLA_API_TOKEN", None)
                # 부모 Claude Code 세션이 심는 표지 — 있으면 claude 가 transcript 를 안 남겨 리더가 읽을 것이 없다
                # (2026-09-07 실측: "Transcript saving is off — inherited CLAUDE_CODE_CHILD_SESSION marker").
                env.pop("CLAUDE_CODE_CHILD_SESSION", None)
                from backend.scratch_trust import claude_trust_env, without_trust_env

                # 신뢰 표지는 이 호출이 정한다(D450). 부모(서버 · 이 노드가 띄운 nabla CLI · 사람의 셸)가 물려준 값은 어느 경로로 왔든
                # (기본 env · 호출자가 준 env · Windows 의 다른 대소문자 표기) 먼저 지운다 — 남기면 사용자 폴더 · 프로젝트 설정이 든 폴더 ·
                # 다른 벤더 · WSL 로 가는 자식에게도 표지가 가서 아래의 거절이 전달되지 않는다.
                env = without_trust_env(env)
                argv, env = await asyncio.to_thread(external_cli.in_project, state, agent, argv, env, folder, screen=True)
                if not wsl:
                    from backend import opencode_cli
                    argv, env = await opencode_cli.launch_async(argv, env)
                if not wsl and not shared_workspace and hooks._family(self.row) == "claude":
                    # 스크래치는 처음 보는 폴더라 claude 가 신뢰 창을 띄우고 argv 로 준 프롬프트까지 가로막는다 — Nabla 가 만든 폴더에서만
                    # 그 창을 건너뛰게 한다. 사람이 고른 작업 폴더(`shared_workspace`, 스크래치 아래에 있어도) · 프로젝트 쪽 설정이 든 폴더는 사람의
                    # 몫이고, WSL 의 claude 는 이 env 가 건너가지 않아(WSLENV) 종전 그대로다.
                    env.update(claude_trust_env(workspace_dir))
                self._launch_env = env
                tell_status(on_output, node_spec, left_out)
                transcript = None
                if self.transcript is not None:
                    from backend.safepath import child

                    transcript = child(self.transcript.parent, f"{self.transcript.stem}.{self._sid}", ".ansi")
                # 꼬리표는 이 터미널을 여는 턴의 노드다 — `session_scope: run` 에서 죽은 터미널을 다음 노드가 다시 열면 그 노드만 새 터미널을 쓴다
                self.session = term.open_session(
                    argv, cwd=Path(workspace_dir), env=env,
                    label=self.label, agent_id=self.agent_id,
                    run_id=self.run_id, node_id=nid or self.node_id, session_id=self._sid, transcript=transcript)
                self._consumed = 0
                if inject.needs_typing(mode):
                    # 부팅 → (스크래치 폴더면) kimi 의 폴더 신뢰 대화상자에 답 → 가드 → 타이핑. `typed` 는 전처럼 부팅 대기의 결과다.
                    typed = await idle.wait_boot(self.session)
                    await _answer_scratch_trust(self.session, workspace_dir)
                    await inject.type_prompt(self.session, body, wait_boot=False,
                                             refuse=lambda: _dialog_on_screen(self.session))
            else:
                # 재개 = 같은 터미널에 다음 메시지를 타이핑한다. 그 사이 화면은 이미 읽었다. 화면이 대화상자면 치지 않는다
                # (V2-E-13) — 재시도가 프롬프트와 Enter 를 대화상자에 쳐서 사람에게 남긴 결정을 넘기던 길이다.
                self._consumed = len(self.session.buffer())
                # `session_scope: run` 의 다음 노드가 이 세션을 이어 쓴다 — 화면이 그 노드의 pane 에 이 세션을 붙이게 한다
                _bind_node(self.session, nid)
                typed = await inject.type_prompt(self.session, body, wait_boot=False,
                                                 refuse=lambda: _dialog_on_screen(self.session))
        except inject.TypingRefused as e:
            res = AdapterResult(text="", duration=time.time() - started, ok=False, error=str(e),
                                session_token=getattr(self.session, "id", None))
            res.confidence = "none"                        # type: ignore[attr-defined]
            return res
        except folder_trust.FolderTrustError as e:
            return AdapterResult(text="", duration=time.time() - started, ok=False, error=e.detail)
        except (term.SessionError, ValueError) as e:
            return AdapterResult(text="", duration=time.time() - started, ok=False,
                                 error=f"pty: {e}")
        self.calls += 1
        self.token = self.session.id
        # 이 턴의 터미널을 붙잡아 둔다(E-25) — 러너의 `request_stop` 은 태스크를 취소한 **뒤** `close()` 로
        # `self.session` 을 비운다. 아래 finally 가 `self.session` 을 다시 읽으면 None 에서 AttributeError 가 나
        # CancelledError 를 덮었고, 호출 원장에는 정지가 아니라 'failed' 로 남았다.
        term_sess = self.session

        # 도는 동안의 화면 조각을 그대로 흘린다 — 관전용. 답은 아래 스크랩이 낸다.
        q = term_sess.subscribe() if on_output else None

        # 화면 글자와 함께 이 턴이 한 일(생각 · 글 · 도구 호출)을 그 CLI 의 세션 기록에서 읽어 headless 와 같은 조각으로 흘린다(D790)
        steps = TurnSteps(nonce) if on_output else None

        def _show_steps() -> None:
            for event in steps.drain() if steps is not None else ():
                try:
                    on_output({**event, "node": nid})
                except Exception:  # noqa: BLE001 — 표시 콜백이 실행을 죽이면 안 된다
                    pass

        async def _tail_steps() -> None:
            while True:
                await asyncio.sleep(self.STEPS_POLL_S)
                await asyncio.to_thread(steps.read)
                _show_steps()

        async def _pump() -> None:
            assert q is not None
            while True:
                chunk = await q.get()
                if chunk is None or chunk is term.EXIT_OVERFLOW:
                    return
                if chunk is term.OVERFLOW:
                    # 큐가 넘쳐 밀린 조각을 버렸다(D451) — 화면 뷰어(WS)는 스냅샷으로 복구한다. 기록 스트림에는 되풀이 화면 대신
                    # 생략됐다는 사실만 남긴다(표지 객체를 화면 글자로 흘리지 않는다).
                    event = {"kind": "status", "text": "Terminal output coalesced while catching up", "node": nid}
                else:
                    event = {"kind": "pty", "text": chunk, "node": nid}
                try:
                    on_output(event)
                except Exception:  # noqa: BLE001 — 표시 콜백이 실행을 죽이면 안 된다
                    pass

        opener = asyncio.ensure_future(_open_restricted(term_sess)) if restricted else None
        pump = asyncio.ensure_future(_pump()) if q is not None else None
        tail_steps: Optional[asyncio.Task] = None
        spec = store.spec_for(self.manifest or None, command=self._command())
        if (self.manifest.get("engine") or {}).get("wsl_distro"):
            spec = None
        answer = None
        grace_until: Optional[float] = None
        feedback_grace_until: Optional[float] = None
        feedback_error = None
        deadline = None if timeout is None else started + timeout
        poll = None if spec is None else (self.READER_POLL_COMMAND_S if spec.get("command") else self.READER_POLL_S)

        def _read():
            return store.read(spec, env=self._launch_env or {}, home=Path.home(),
                              cwd=Path(workspace_dir), since=started, session=self.store_session, nonce=nonce)

        try:
            while True:
                # 조각 대기 — 리더가 있으면 `poll` 마다 돌아와 저장소를 본다(정적·훅은 그 조각 안에서 먼저 돌아온다).
                remaining = None if deadline is None else max(0.0, deadline - time.time())
                slice_t = remaining if poll is None else (poll if remaining is None else min(poll, remaining))
                # `since=started` — 훅이 이 턴의 끝(`turn`)을 말하면 정적과 무관하게 돌아온다(S9). 훅이 없는 벤더는 정적.
                why = await idle.wait_idle(term_sess, quiet_ms=self.QUIET_MS, timeout=slice_t, since=started)
                if why == "timeout" and not (deadline is not None and time.time() >= deadline):
                    why = "tick"                # 조각이 끝났을 뿐 턴은 도는 중 — 저장소만 보고 계속
                # 리더 먼저(S9) — 진짜 timeout 만 뺀다(턴이 안 끝난 것). 답을 내고 죽은 TUI 의 저장소는 정확하다(설계 §5).
                if why != "timeout" and spec is not None:
                    # 리더는 파일을 읽고 명령 kind(hermes·opencode export)는 서브프로세스를 기다린다 — 루프 밖 스레드에서(V2-A-3).
                    # 예전엔 동기로 불러 export 한 번(수 초)마다 서버 전체(다른 run 의 스트림·정지 API)가 멈췄다.
                    answer = await asyncio.to_thread(_read)
                    if answer is not None:
                        self.resume_token = resume_token_for(self._command(), answer, self.store_session) or self.resume_token
                    if answer is not None and steps is not None:
                        steps.follow(answer)
                        await asyncio.to_thread(steps.read)
                        _show_steps()
                        if tail_steps is None and steps.tailed:
                            tail_steps = asyncio.ensure_future(_tail_steps())
                if answer is not None and not answer.complete and answer.state != store.ERROR:
                    feedback_grace_until = None
                    # 저장소가 "이 턴은 아직 도는 중" 이라고 말한다 — 정적·훅보다 사실이 먼저다(실팀 4회차: codex 의 notify 가
                    # 첫 메시지 뒤에 stop 을 보냈고 러너가 유예 뒤 스크랩으로 떨어져 codex 를 도는 중에 잘랐다). 타임아웃까지 기다린다.
                    answer = None
                    if why in ("timeout", "exited"):
                        break
                    await asyncio.sleep(self.READER_RETRY_S)
                    continue
                inbox = getattr(term_sess, "feedback", None)
                if (inbox is not None and inbox.awaiting_completion and why not in ("timeout", "exited")
                        and not (answer is not None and answer.state == store.ERROR)):
                    # 완료된 저장소/유휴 화면에서 마지막 Stop을 기다리는 시간도 유한하다.
                    # 실제 이음이 IN_PROGRESS면 위 갈래가 이 유예를 초기화한다.
                    if feedback_grace_until is None and (answer is not None or why in ("idle", "turn")):
                        feedback_grace_until = time.monotonic() + max(0.0, min(self.READER_GRACE_S, idle.STALL_MS / 1000))
                    if feedback_grace_until is not None and time.monotonic() >= feedback_grace_until:
                        pending = inbox.suspend()
                        feedback_error = f"pty: feedback delivery unconfirmed; no final Stop or delivery acknowledgement; {pending} message(s) remain queued"
                        answer = None
                        break
                    answer = None
                    await asyncio.sleep(self.READER_RETRY_S)
                    continue
                if answer is not None or why in ("timeout", "exited"):
                    break
                if why == "tick":
                    continue
                # idle·turn — 정적은 왔는데 저장소에 아직 이 턴의 답이 없다(생각 중·도구 호출 중). 유예 안에서 다시.
                if spec is None:
                    break
                if grace_until is None:
                    grace_until = time.time() + self.READER_GRACE_S
                if time.time() > grace_until or not term_sess.alive:
                    break
                await asyncio.sleep(self.READER_RETRY_S)
        finally:
            if opener is not None:
                opener.cancel()
            if pump is not None:
                pump.cancel()
            if tail_steps is not None:
                tail_steps.cancel()
            if q is not None:
                term_sess.unsubscribe(q)

        buf = term_sess.buffer()
        tail = buf[self._consumed:] if self._consumed and len(buf) >= self._consumed else buf
        # 메아리 대조는 **실제로 타이핑한 본문**(프리앰블 + 프롬프트)으로 한다 — 화면에 되비친 것이 그것이다(D116).
        picked = scrape.answer(tail, prompt=body, cols=term_sess.cols, rows=term_sess.rows)
        # 메아리를 못 찾은 스크랩(`low`)은 화면 전체라 표지 줄이 섞일 수 있다 — 답에서 벗긴다
        scraped = store.strip_turn_marks(str(picked.get("text") or ""))
        duration = time.time() - started
        if feedback_error is not None:
            log.warning("pty session %s %s", term_sess.id, feedback_error)
            res = AdapterResult(
                text="", duration=duration, ok=False,
                error=FEEDBACK_ERROR,
                raw=tail, session_token=self.token,
                raw_error=feedback_error,
            )
            res.confidence = "none"                       # type: ignore[attr-defined]
        elif why == "timeout":
            res = AdapterResult(text="", duration=duration, ok=False, error="timeout",
                                raw=tail, session_token=self.token)
            res.confidence = picked.get("confidence")      # type: ignore[attr-defined]
        elif answer is not None and answer.state == store.ERROR:
            # 벤더가 턴을 오류로 닫았다(claude 의 "Login expired · Please run /login") — 그 문면은 답이 아니라 실패다.
            raw_answer_err = f"{answer.kind}: {answer.error}"
            log.warning("pty session %s reported turn error: %s", term_sess.id, api_errors.redact_log_text(raw_answer_err))
            res = AdapterResult(
                text="", duration=duration, ok=False,
                error=human_cli_error("The agent", answer.error),
                raw=tail, session_token=self.token, raw_error=raw_answer_err[:500],
            )
            res.confidence = "none"                        # type: ignore[attr-defined]
        elif answer is not None:
            res = AdapterResult(text=answer.text, duration=duration, tokens={}, raw=tail,
                                session_token=self.token)
            res.confidence = answer.confidence             # type: ignore[attr-defined]  # exact
            if answer.kind == "claude-jsonl" and answer.model and self._requested_model:
                from backend.executor.adapters.claude_cli import ClaudeCLIAdapter

                ClaudeCLIAdapter(self._model_entry).report_terminal_answer(
                    on_output, node_spec, res.native, self._requested_model, answer.model)
        elif why == "exited" and not scraped:
            exit_code = getattr(term_sess, "exitstatus", None)
            raw_exit = term_sess.exit_note or "process exited"
            log.warning(
                "pty session %s exited before returning a response (exit_code=%s, exit_note=%s)",
                term_sess.id, exit_code, raw_exit,
            )
            res = AdapterResult(
                text="", duration=duration, ok=False,
                error="Terminal closed. Try again.",
                raw=tail, session_token=self.token,
                exit_code=exit_code, raw_error=raw_exit,
            )
            res.confidence = picked.get("confidence")      # type: ignore[attr-defined]
        elif scrape.looks_like_dialog(picked.get("screen") or ""):
            # 저장소에 답이 없고 화면에 승인·신뢰 대화상자가 있다 — 그 글자는 답이 아니라 멈춤이다(S9 design §9).
            # 거짓 답이 다음 노드로 흐르는 것보다 실패가 낫다. 사람이 pane 에서 답하면 S11 의 재개 갈래가 이어받는다.
            # 이 오류는 재시도하지 않는다(`is_no_retry_error`, V2-E-13) — 같은 TUI 에 다시 치면 대화상자가 Enter 를 받는다.
            res = AdapterResult(text="", duration=duration, ok=False, error=DIALOG_ERROR,
                                raw=tail, session_token=self.token)
            res.confidence = "none"                        # type: ignore[attr-defined]
        elif (vendor_error := _screen_vendor_error(scraped)) is not None:
            # 저장소에 답이 없고 화면에 벤더의 인증·쿼터 오류 줄이 있다 — 그 글자는 답이 아니라 실패다(D116).
            # 2026-09-25 실모델 run 4ad8626a2503: kimi 가 403 으로 턴을 닫았는데 첫 호출에서 리더가 세션을 못 찾아, 오류 화면이
            # `ok` 답으로 기록됐다(구조화 계약이라 재요청에서야 드러났다 — 산문 노드였으면 하류로 흘렀다).
            log.warning("pty session %s screen vendor error: %s", term_sess.id, api_errors.redact_log_text(vendor_error))
            res = AdapterResult(
                text="", duration=duration, ok=False,
                error=human_cli_error("The agent", vendor_error),
                raw=tail, session_token=self.token, raw_error=vendor_error[:500],
            )
            res.confidence = "none"                        # type: ignore[attr-defined]
        elif spec is not None and picked.get("confidence") == "low":
            # 저장소 리더가 있는 벤더인데 그 저장소에 이 턴의 표지가 든 턴이 없고, 화면 어디에도 친 프롬프트의 메아리가 없다 —
            # 프롬프트가 에이전트에 닿은 흔적이 하나도 없다. 그때의 `low` 는 화면 전체(시작 배너·빈 입력칸)라 답이 아니다(D116 보강,
            # 2026-09-27 실모델 run bf156f86df16: kimi 0.34.0 의 입력칸이 빈 채 남았는데 시작 배너가 `ok` 답으로 기록됐다).
            # 리더가 없는 벤더(grok)의 `low` 는 전처럼 근사 답이다 — 그쪽은 화면 말고 읽을 곳이 없다.
            res = AdapterResult(text="", duration=duration, ok=False,
                                error=(f"{UNREACHED_ERROR} — no turn with this run's marker in its session store "
                                       "and no echo of it on screen"),
                                raw=tail, session_token=self.token)
            res.confidence = "none"                        # type: ignore[attr-defined]
        else:
            text = scraped
            res = AdapterResult(text=text, duration=duration, tokens={}, raw=tail,
                                ok=bool(text), error=None if text else "No response returned. Try again.",
                                session_token=self.token, raw_error=None if text else "pty: empty screen")
            # 근사임을 숨기지 않는다 — 러너가 node_end·기록에 그대로 싣는다.
            res.confidence = picked.get("confidence")      # type: ignore[attr-defined]
        res.answer_source = answer.kind if answer is not None else None   # type: ignore[attr-defined]
        res.screen = picked.get("screen")                  # type: ignore[attr-defined]
        res.typed = typed                                  # type: ignore[attr-defined]
        return res

    def close(self, *, reason: Optional[str] = None) -> None:
        s = self.session
        if s is None:
            return
        from backend.terminal import registry

        reason = reason or self.close_reason
        if not registry.close(s.id, reason=reason):
            try:
                s.close(reason=reason)
            except Exception:  # noqa: BLE001 - 대장 밖 터미널도 최선의 회수이며 실패한 참조만 재시도용으로 남긴다
                log.warning("could not close terminal %s; retaining for retry", s.id)
                return
        # 닫기가 실패하면 참조를 남겨 다음 회수(run 끝 포함)가 같은 터미널을 다시 닫을 수 있게 한다.
        if self.session is s:
            self.session = None


def _rollout_thread_id(path: Any) -> Optional[str]:
    """codex rollout 첫 줄 `session_meta.payload.id`(= `exec resume` 의 thread id — 2026-09-08 실측, `session_id` 와 같은 uuid)."""
    try:
        p = Path(str(path))
        if not p.is_file():
            return None
        with p.open(encoding="utf-8") as fh:
            first = fh.readline()
        obj = json.loads(first)
        payload = obj.get("payload") if isinstance(obj, dict) else None
        if obj.get("type") == "session_meta" and isinstance(payload, dict):
            tok = payload.get("id") or payload.get("session_id")
            return str(tok) if tok else None
    except (OSError, ValueError):
        return None
    return None


def resume_token_for(command: Optional[str], answer: Any, store_session: Optional[str]) -> Optional[str]:
    """pty 노드의 재개 열쇠(S11) — 어댑터의 `--resume` 계열이 받는 값을 벤더별로 정한다. 못 정하면 None(노드 대화는 `context` 폴백).

    claude = `--session-id` 로 준 uuid(없으면 리더가 고른 세션 uuid) · codex = rollout 파일 첫 줄의 thread id · kimi = `session_…` id ·
    hermes(`--in {cwd} --resume latest`)·opencode(`run -c`)·agy·grok 은 토큰이 아니라 폴더·최근 세션이 열쇠라 None.
    """
    from backend import answer_source as store   # send 와 같은 지연 임포트(모듈 순환 회피)

    fam = store.family_of_command(command) if command else None
    sess = getattr(answer, "session", None) if answer is not None else None
    path = getattr(answer, "path", None) if answer is not None else None
    if fam == "claude":
        if store_session:
            return str(store_session)
        return str(sess) if isinstance(sess, str) and len(sess) == 36 and sess.count("-") == 4 else None
    if fam == "codex":
        return _rollout_thread_id(path or sess)
    if fam == "kimi":
        return str(sess) if isinstance(sess, str) and sess.startswith("session_") else None
    return None


def harness_row_for(agent_ref: Optional[str], model_entry: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """pty 전송로가 띄울 하네스 카탈로그 행 — 로스터 id → 카탈로그 id → 명령 이름 순으로 찾는다.

    `registry/harnesses.json` 이 정본이다(D106). 노드가 `agent_ref` 로 가리키는 에이전트의
    실행 선언(`models.json` 의 `command`)과 카탈로그 행의 `detect` 를 맞춘다.
    """
    try:
        from backend import harness_catalog
    except Exception:  # noqa: BLE001 — 카탈로그 모듈이 없어도 pty 만 못 쓸 뿐이다
        return None
    return harness_catalog.row_for(agent_ref, (model_entry or {}).get("command"))


def _model_entry(model_id: Optional[str]) -> dict[str, Any]:
    """노드 모델 id → 카탈로그 행. 명령을 모르면 launch 가 모델을 싣지 않는다."""
    if not model_id:
        return {}
    try:
        from backend import default_model
    except Exception:  # noqa: BLE001
        return {}
    return default_model.raw_catalog().get(str(model_id)) or {}
