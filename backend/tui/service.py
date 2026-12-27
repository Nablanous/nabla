"""채팅 TUI 가 서버와 말하는 층 — 웹 화면이 부르는 것과 **같은 API** 만, 같은 순서로 부른다.

에이전트 대화는 채팅 엔진 스레드다(D651 3단계): Nabla 의 주인 라우트(`/api/engine/threads*` · `/api/engine/targets` · `/api/engine/requests`)가 엔진을 부르고 비용 문 ·
기록 · 감사를 지킨다. TUI 는 이 PC 주인의 토큰으로 부르는 사람의 대화다(설계 §8 결정 4 - 엔진 도장 `(user, server)`). Del 의 계획 승인은 엔진의 계획 길
(`/api/engine/design/plans*`, D652)이고, 팀 run(`/workflows`) · 게이트(D109 · D121)는 엔진 없이 Nabla 의 run API 다. 판정은 전부 서버에 있다. 여기는 요청을
보내고 받는 일만 한다 — 동기 함수라 화면은 textual 의 스레드 워커에서 부른다. HTTP 는 `backend/cli_api.py` 의 클라이언트(Origin 없음 — 브라우저발 차단
D117 은 CLI 를 통과시킨다)를 쓰고, 테스트는 같은 메서드의 가짜를 넣는다.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import quote

from backend import cli_api
from backend.tui import model as M

TERMINAL = cli_api.TERMINAL_STATUSES
Stop = Callable[[], bool]
#: 승인 정책이 켜져 사람 확인 문이 브라우저 세션을 요구할 때(403)의 안내 - 웹 앱의 그 자리에서 답한다
WEB_APPROVAL = "Approve this in the web app: "
#: 멈춤을 보낸 뒤 그 차례가 끝나기를 기다리는 상한 - 넘으면 화면이 놓는다(엔진은 그 차례를 스스로 끝낸다)
STOP_WAIT_SEC = 30.0


def _q(value: str) -> str:
    return quote(value, safe="")


def _web(exc: cli_api.ApiError, where: str = "") -> cli_api.ApiError:
    """403(사람 확인 문이 브라우저 세션을 요구한다) → 웹 앱을 가리키는 같은 상태의 오류."""
    return cli_api.ApiError(exc.status, WEB_APPROVAL + cli_api.web_url() + (f" ({where})" if where else ""))


class Service:
    def __init__(self, client: Any = None):
        self._client = client
        self._models_cache: Optional[list[dict[str, Any]]] = None
        self._client_lock = threading.Lock()

    @property
    def client(self) -> Any:
        """HTTP 클라이언트 — 처음 쓸 때 만든다. httpx 클라이언트는 만들면서 SSL 문맥(CA 묶음)을 짓느라 0.2초쯤 걸리는데, 그건 첫
        화면 전에 치를 값이 아니다 — 첫 요청은 첫 화면 뒤의 워커(`load_targets`)에서 난다."""
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    self._client = cli_api.Client()
        return self._client

    # ── 서버 ──────────────────────────────────────────────────────────
    @property
    def base(self) -> str:
        if self._client is None:
            return cli_api.api_url()                         # 아직 안 만든 클라이언트를 주소 하나 때문에 만들지 않는다
        return str(getattr(self._client, "base", cli_api.api_url()))

    def online(self) -> bool:
        return cli_api.reachable(self.client)

    def settings(self) -> dict[str, Any]:
        try:
            doc = self.client.get("/api/settings")
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            return {}
        return doc if isinstance(doc, dict) else {}

    # ── 채팅 엔진 ─────────────────────────────────────────────────────
    def engine_status(self) -> dict[str, Any]:
        """`GET /api/engine/status` - `{configured, reachable, problems, …}`. 못 읽으면 빈 dict(모른다)."""
        try:
            doc = self.client.get("/api/engine/status")
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            return {}
        return doc if isinstance(doc, dict) else {}

    def engine_targets(self) -> list[dict[str, Any]]:
        """TUI 의 상대 목록(`GET /api/engine/targets`) - 엔진이 돌릴 수 있는가가 줄마다 붙는다. 엔진이 없으면 서버의 거절(409 · 503)이 그대로 올라간다."""
        doc = self.client.get("/api/engine/targets")
        rows = doc.get("targets") if isinstance(doc, dict) else None
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def roster(self) -> list[dict[str, Any]]:
        """로스터(`GET /api/registry/roster`) - 기본 에이전트의 카탈로그 열쇠 · 서브모델 목록 · 하네스. 못 읽으면 빈 목록."""
        try:
            doc = self.client.get("/api/registry/roster")
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            return []
        return doc if isinstance(doc, list) else []

    def start_thread(self, body: dict[str, Any]) -> dict[str, Any]:
        """새 대화(`POST /api/engine/threads`) → `{threadId, messageId, runId, status, …, thread}`."""
        res = self.client.post("/api/engine/threads", body)
        if not isinstance(res, dict) or not isinstance(res.get("threadId"), str):
            raise cli_api.ApiError(502, f"unexpected response: {res!r}"[:200])
        return res

    def send(self, thread_id: str, text: str) -> dict[str, Any]:
        """그 대화의 다음 말(`POST …/messages`) → `{messageId, runId, status, delivery}`. 도는 차례가 있으면 그 뒤에 줄을 선다(서버의 기본 `queue`)."""
        res = self.client.post(f"/api/engine/threads/{_q(thread_id)}/messages", {"text": text})
        if not isinstance(res, dict):
            raise cli_api.ApiError(502, f"unexpected response: {res!r}"[:200])
        return res

    def read_thread(self, thread_id: str, after: int = -1, *, limit: int = M.READ_LIMIT, chars: int = M.READ_CHARS) -> dict[str, Any]:
        """엔진의 `ThreadView`(+ Nabla 의 기록 한 줄 `nabla`) - `after` 자리 뒤의 항목부터."""
        doc = self.client.get(f"/api/engine/threads/{_q(thread_id)}?afterPosition={int(after)}&limit={int(limit)}&maxCharsPerItem={int(chars)}")
        if not isinstance(doc, dict) or not isinstance(doc.get("thread"), dict):
            raise cli_api.ApiError(502, f"unexpected response: {doc!r}"[:200])
        return doc

    def stop_thread(self, thread_id: str, run_id: Optional[str] = None) -> dict[str, Any]:
        """멈춤(`POST …/stop`) - `run_id` 면 그 차례만(Esc), 없으면 Stop(도는 차례 · 대기열 · 위임한 일)."""
        res = self.client.post(f"/api/engine/threads/{_q(thread_id)}/stop", {"runId": run_id} if run_id else {})
        return res if isinstance(res, dict) else {}

    def threads(self) -> list[dict[str, Any]]:
        """이 PC 주인의 터미널 대화(`GET /api/engine/threads?caller=tui`) - 마지막 걸음이 새로운 것부터."""
        doc = self.client.get("/api/engine/threads?caller=tui")
        rows = doc.get("threads") if isinstance(doc, dict) else None
        return [row for row in rows if isinstance(row, dict) and isinstance(row.get("threadId"), str)] if isinstance(rows, list) else []

    def answer_request(self, thread_id: str, request_id: str, decision: str, feedback: str = "") -> bool:
        """엔진 요청 하나에 답한다(`POST …/requests/{rid}`) → 거절의 한마디가 실렸는가. 넓히는 답(accept)이 승인 정책에 걸리면(403) 웹 앱을 가리킨다.
        한마디는 거절에만 싣고, 그 요청이 한마디를 받지 않으면(400) 한마디 없이 다시 보낸다 - 엔진의 꼴(`supportsFeedback`)은 읽기에 없다."""
        path = f"/api/engine/threads/{_q(thread_id)}/requests/{_q(request_id)}"
        note = feedback.strip() if decision == "decline" else ""
        try:
            self.client.post(path, {"decision": decision, **({"feedback": note} if note else {})})
            return bool(note)
        except cli_api.ApiError as exc:
            if exc.status == 403 and decision == "accept":
                raise _web(exc, "Inbox › Agents waiting for you") from None
            if exc.status != 400 or not note:
                raise
        self.client.post(path, {"decision": decision})
        return False

    def follow_thread(self, thread_id: str, run_id: Optional[str], reader: M.ThreadReader,
                      on_view: Callable[[dict[str, Any]], None], *, should_stop: Stop, poll: float = 0.5,
                      sleep: Callable[[float], None] = time.sleep, abandon: Stop = lambda: False) -> dict[str, Any]:
        """그 차례(`run_id`)가 끝날 때까지 대화를 읽어 `on_view` 로 흘리고 마지막 읽기를 돌려준다(설계 §4.11 - 묻기). `reader` 가 읽은 자리를 들고 다음
        읽기는 그 뒤부터다. `should_stop` 이 참이면 그 차례의 멈춤(Esc)을 한 번 보내고 끝을 기다린다(`STOP_WAIT_SEC` 까지).

        `abandon` 이 참이면(화면이 닫혀 워커가 취소됨) 멈춤 없이 바로 놓는다 — 차례는 엔진에서 계속 돌고 대화는 Chat 탭에 남는다(웹 탭을 닫을 때와
        같다). 사람의 답을 기다리는 동안은 더 느리게 묻는다."""
        stop_at: Optional[float] = None
        while True:
            if abandon():
                return {"abandoned": True}
            if should_stop() and stop_at is None:
                stop_at = time.monotonic()
                try:
                    self.stop_thread(thread_id, run_id)
                except (cli_api.ServerUnavailable, cli_api.ApiError):
                    pass                                     # 멈춤이 닿지 않아도 끝을 기다린다 - 상한에서 놓는다
            view = self.read_thread(thread_id, reader.cursor)
            reader.apply(view.get("items"))
            on_view(view)
            run = M.run_of(view, run_id)
            if run_id is None or (run is not None and run.get("status") in M.RUN_DONE):
                return view
            thread = view["thread"]
            if run is None and not thread.get("activeRunId") and (thread.get("status") in M.RUN_DONE or thread.get("status") == "idle"):
                return view                                  # 그 차례가 읽기의 run 목록 밖이고 대화도 쉰다 - 끝난 것으로 본다
            if stop_at is not None and time.monotonic() - stop_at > STOP_WAIT_SEC:
                return {**view, "gaveUp": True}
            sleep(poll * 4 if M.pending_requests(view) else poll)

    # ── Del 의 계획(D652) ─────────────────────────────────────────────
    def design_plans(self) -> list[dict[str, Any]]:
        """사람의 승인을 기다리는 엔진 Del 의 계획(`GET /api/engine/design/plans`). Del 이 없는 판(404) · 못 읽으면 빈 목록."""
        try:
            doc = self.client.get("/api/engine/design/plans")
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            return []
        rows = doc.get("plans") if isinstance(doc, dict) else None
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def approve_plan(self, thread_id: str, revision: int, plan_hash: str) -> dict[str, Any]:
        """계획 승인(사람 확인 문 - 사람이 본 판 · 지문에 묶인다). 승인 정책이 켜졌으면(403) Inbox 의 Design plans 에서 승인한다."""
        try:
            res = self.client.post(f"/api/engine/design/plans/{_q(thread_id)}/approve", {"revision": revision, "planHash": plan_hash})
        except cli_api.ApiError as exc:
            if exc.status == 403:
                raise _web(exc, "Inbox › Design plans") from None
            raise
        return res if isinstance(res, dict) else {}

    def reject_plan(self, thread_id: str, revision: int, plan_hash: str) -> dict[str, Any]:
        """계획 거절 - 계획을 discovery 로 돌린다. 승인과 같은 문이다."""
        try:
            res = self.client.post(f"/api/engine/design/plans/{_q(thread_id)}/reject", {"revision": revision, "planHash": plan_hash})
        except cli_api.ApiError as exc:
            if exc.status == 403:
                raise _web(exc, "Inbox › Design plans") from None
            raise
        return res if isinstance(res, dict) else {}

    # ── 옛 대화(읽기만) ───────────────────────────────────────────────
    def old_chats(self) -> list[dict[str, Any]]:
        """주인의 옛 대화(`GET /api/chat/sessions` 의 봇 대화가 아닌 줄) - 읽기만 한다."""
        doc = self.client.get("/api/chat/sessions")
        rows = doc.get("sessions") if isinstance(doc, dict) else doc
        return M.old_chat_rows(rows)

    def old_chat(self, sid: str) -> dict[str, Any]:
        doc = self.client.get(f"/api/chat/sessions/{_q(sid)}")
        return doc if isinstance(doc, dict) else {}

    # ── 모델(기본 에이전트) ───────────────────────────────────────────
    def models_for(self, target: M.Target) -> Optional[M.ModelInfo]:
        """기본 에이전트의 카탈로그 행(`/api/registry/models` — 가용성·강도를 얹은 목록) → /model·/effort 가 읽는 모양. 행이 없으면 None.

        목록을 못 읽으면 예외가 그대로 올라가고 기억하지 않는다 — 서버가 잠깐 없었다고 빈 목록을 붙들면 이 창을 닫을 때까지
        /model 이 "목록이 없다" 고 답한다. 잘 읽은 목록만 기억한다.
        """
        key = target.model_key if target.kind == M.AGENT and not target.locked else None
        if not key:
            return None
        rows = self._models_cache
        if rows is None:
            got = self.client.get("/api/registry/models")
            if not isinstance(got, list):
                return None
            rows = self._models_cache = got
        return _entry(rows, key)

    def cached_models_for(self, target: M.Target) -> Optional[M.ModelInfo]:
        """`models_for` 와 같되 기억한 목록에서만 찾는다 — 네트워크 없이(화면 스레드가 상태줄에 "새 대화가 무엇으로 도나" 를 말할 때)."""
        key = target.model_key if target.kind == M.AGENT and not target.locked else None
        rows = self._models_cache
        return _entry(rows, key) if key and rows is not None else None

    def forget_models(self) -> None:
        """기억한 카탈로그를 버린다 — 그 목록으로 고른 모델 · 강도를 엔진이 거절했다면 목록이 바뀐 것이다(다음 조회가 새로 읽는다)."""
        self._models_cache = None

    # ── 워크플로(팀 run - 엔진 없이) ──────────────────────────────
    def workflows(self) -> list[M.Target]:
        """Team 홈과 같은 팀 목록. 서버가 없으면 이 레포의 저장소에서 읽는다(실행은 제자리 실행기로)."""
        try:
            rows = self.client.get("/api/structures")
        except (cli_api.ServerUnavailable, cli_api.ApiError):
            rows = _local_structures()
        return M.workflows_from(rows or [])

    def run_workflow(self, structure_id: str, query: str, workspace: Optional[str]) -> dict[str, Any]:
        body: dict[str, Any] = {"structure_id": structure_id, "query": query}
        if workspace:
            body["workspace"] = workspace
        res = self.client.post("/api/runs", body)
        if not isinstance(res, dict) or not res.get("run_id"):
            raise cli_api.ApiError(500, f"unexpected response: {res!r}"[:200])
        return res

    def follow(self, run_id: str, on_event: Callable[[dict[str, Any]], None], *, should_stop: Stop,
               poll: float = 0.4, sleep: Callable[[float], None] = time.sleep,
               abandon: Stop = lambda: False) -> dict[str, Any]:
        """끝날 때까지 팀 run 의 이벤트를 흘리고 끝난 run.json 을 돌려준다. `should_stop` 이 참이면 정지를 보내고 끝을 기다린다.

        `abandon` 이 참이면(화면이 닫혀 워커가 취소됨) 정지 없이 바로 놓는다 — run 은 서버에서 계속 돈다(웹 탭을 닫을 때와
        같다). 이게 없으면 끝나지 않는 폴링 스레드가 인터프리터 종료를 붙잡는다(기본 실행기 스레드는 종료 때 join 된다).
        """
        since = 0
        stop_sent = False
        stop_at = 0.0
        while True:
            if abandon():
                return {"run_id": run_id, "status": "abandoned"}
            if should_stop() and not stop_sent:
                self.stop(run_id)
                stop_sent = True
                stop_at = time.monotonic()
            try:
                doc = self.client.get(f"/api/runs/{_q(run_id)}?since={since}")
            except cli_api.ApiError as exc:
                if exc.status == 404 and stop_sent:
                    return {"run_id": run_id, "status": "stopped"}
                raise
            if isinstance(doc, dict) and doc.get("status") == "running" and "next" in doc:
                for ev in doc.get("events") or []:
                    if isinstance(ev, dict):
                        on_event(ev)
                since = int(doc.get("next") or since)
            elif isinstance(doc, dict) and (doc.get("status") in TERMINAL or "final_output" in doc):
                return doc
            if stop_sent and time.monotonic() - stop_at > STOP_WAIT_SEC:
                return {"run_id": run_id, "status": "stopped"}
            sleep(poll)

    def stop(self, run_id: str) -> None:
        cli_api.stop_run(self.client, run_id)

    def answer_gate(self, run_id: str, node: str, approve: bool, note: str = "") -> None:
        verb = "approve" if approve else "reject"
        try:
            self.client.post(f"/api/runs/{_q(run_id)}/nodes/{_q(node)}/{verb}", {"text": note})
        except cli_api.ApiError as exc:
            if approve and exc.status == 403:
                raise _web(exc) from None
            raise

    # ── 기록 ──────────────────────────────────────────────────────────
    def run(self, run_id: str) -> dict[str, Any]:
        doc = self.client.get(f"/api/runs/{_q(run_id)}")
        return doc if isinstance(doc, dict) else {}

    def recent_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        doc = self.client.get(f"/api/runs?limit={int(limit)}")
        rows = doc.get("runs") if isinstance(doc, dict) else doc
        return [r for r in rows or [] if isinstance(r, dict) and r.get("run_id")]

    # ── 작업 폴더 ────────────────────────────────────────────────────
    def check_folder(self, path: str) -> tuple[bool, str, str]:
        """(쓸 수 있나, 정규 경로, 사유). 웹 폴더 피커와 같은 판정 — 있고, 고를 수 있고, git 레포여야 한다(D16 - 팀 run 이 같은 폴더를 쓴다)."""
        try:
            doc = self.client.get(f"/api/folders?path={_q(path)}")
        except cli_api.ApiError as exc:
            return False, path, exc.detail
        except cli_api.ServerUnavailable as exc:
            return False, path, str(exc)
        real = str(doc.get("path") or path) if isinstance(doc, dict) else path
        if not isinstance(doc, dict) or doc.get("selectable") is False:
            return False, real, "this folder can't be used as a workspace"
        if not doc.get("is_git"):
            return False, real, "not a git repository — teams work on a branch, so the folder must be a git repo"
        return True, real, ""

    def folder_choices(self) -> list[str]:
        # 최근 폴더 + 등록한 프로젝트를 합쳐 중복 없이 돌려준다.
        out: list[str] = []
        for path in ("/api/folders/recent", "/api/folders/projects"):
            try:
                doc = self.client.get(path)
            except (cli_api.ServerUnavailable, cli_api.ApiError):
                continue
            rows = (doc.get("recent") or doc.get("projects") or []) if isinstance(doc, dict) else []
            for r in rows:
                if isinstance(r, dict) and (r.get("exists") is False or r.get("wsl") or r.get("is_git") is False):
                    continue
                p = r.get("path") if isinstance(r, dict) else r
                if isinstance(p, str) and p and p not in out:
                    out.append(p)
        return out


def _entry(rows: list[Any], key: str) -> Optional[M.ModelInfo]:
    return next((M.model_info(m) for m in rows if isinstance(m, dict) and m.get("id") == key), None)


def _local_structures() -> list[dict[str, Any]]:
    from backend import storage

    try:
        return storage.list_structures()
    except Exception:  # noqa: BLE001 — 오프라인 목록은 최선
        return []
