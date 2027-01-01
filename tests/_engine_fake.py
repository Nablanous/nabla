"""엔진 스레드 API(포크 계약 6a · 설계 §4.2)의 가짜 — httpx `MockTransport` 위의 메모리 엔진(D651 3단계 시험의 공용 세계).

다른 줄기(Task 의 실행 자리 · Inbox 의 엔진 줄 · TUI)가 같은 가짜를 쓴다. 진짜 엔진(포크 `apps/server/src/nabla/NablaThreadApi.ts`, 계약
`docs/nabla/interface.md` 6a)이 내는 꼴 · 낱말 · 상태 코드 그대로 답한다:

- 루프백 · 비밀: 전달 머리(`Forwarded` · `X-Forwarded-*` · `X-Real-IP` · `CF-Connecting-IP`)가 있으면 403 `loopback_only`, 비밀이 없으면 503 `embed_not_configured`,
  머리가 없거나 틀리면 401 `embed_secret_invalid`. 오류 몸은 계약 4절의 `{error: {code, message, hint?}, detail}` 이고 `Cache-Control: no-store` 다.
- 몸은 계약의 스키마대로 strict 하게 읽는다(진짜의 `decodeJsonBody`): 이름 없는 칸 · 꼴이 틀린 값(`nabla:` + 40 hex 의 commandId, 소문자 UUID v4 의 스레드 ·
  메시지 id, 낱말, 길이)은 400 `invalid_request` 다. 글 길이는 엔진처럼 UTF-16 단위로 잰다(제목만 코드 포인트).
- 멱등: `commandId` 의 영수증 - 같은 명령 · 같은 스레드면 지금 상태로 다시 답하고(만들기 · 보내기는 `replayed: true`, 만들기는 다시 201), 종류나 스레드가 다르면
  409 `command_reused` 다. 받기 전에 거절한 명령은 영수증이 없다(같은 id 로 다시 잴 수 있다).
- 대상 해석(§4.4): `{agentId}` 는 `agents` 표 - 없으면 hint `unknown_agent`, 거절이 있으면 그 코드, 꺼졌으면 `disabled`, instance 가 아직 없으면 `not_registered`
  (모두 404 `agent_unavailable`). `{driver, homePath}` 는 `instances` 에서 같은 드라이버 · 같은 홈의 켜진 기본(id 가 드라이버와 같은 것)을 먼저, 없으면 id 순서의
  첫 것(없으면 409 `no_matching_instance`). 에이전트의 상한 위 모드는 400 `runtime_mode_above_ceiling`, 묶인 · 광고한 모델 밖은 400 `model_not_allowed`,
  에이전트에 묶이지 않은 강도 · 모델에 없는 강도는 400 `effort_not_allowed`, 상대 경로 · 없는 폴더 · Git 저장소가 아닌 폴더의 worktree 는 422 `workspace_unusable`.
- 도장(§4.3): `sender` person 은 `(user, server)`, nabla 는 `(system, server)`, run(그 대화에서 시작한 run 의 결과, D808)은 `(agent, server)`, agent(다른 에이전트의 말, D759 · 비서가 여는 스레드의 첫 말, D761)는 `(agent, mcp)` 다. run 이 서기 전에 `admit` 을 부른다(계약 4.3 의 요청에 `messageId` 를 더한 꼴) -
  Nabla 의 `spend_chat_engine.admit` 을 끼우면 비용 문까지 끝에서 끝이다. 거절된 시작은 그 run 을 `failed`(신호 `nabla-cost-door`)로 닫는다. 진짜 엔진처럼
  만들기 · 보내기의 답은 보낸 순간의 낱말이다(시작하는 run 은 `preparing`, 줄 선 run 은 `queued`) - 문의 판정은 그 뒤의 읽기 · 묶음 상태에 보인다.
- 기다리기는 run 이 끝났을 때만 `timedOut: false` 다(사람의 답을 기다리는 run 은 시간이 다 된다 - 가짜는 기다리지 않고 바로 답한다). run 이 없으면 곧바로 `idle`.

- 다른 에이전트의 말(`sender: agent`, D759)은 진짜의 `agentSender` 와 같은 까닭으로 거절한다: 하위 에이전트 · Task 스레드 409 `thread_reserved`, 자기 자신 400, 없는
  · Task 인 보낸 스레드 409 `sender_unavailable`, 받는 쪽의 모드가 더 넓으면 409 `thread_above_sender`(받는 쪽이 물은 것의 첫 답은 지난다). 받은 글의 틀(누가 · 어떤
  말)은 짓지 않고 보낸 말 그대로 남긴다 - 틀은 포크의 계약 시험(`nablaThreads.test.ts`)이 잰다. 그 메시지의 나머지 칸은 `agent_words` 에 남는다.

시험이 엔진 쪽 일을 꾸미는 손잡이: `finish` · `ask` · `continuation` · `inject` · `switch_model` · `archive` · `forget` · `down`(닿지 않음) · `slow`(시간 초과) ·
`instance`(건강 답의 instance - 데스크톱 관리 모드, D659). 요청마다 닿은 출처는 `origins` 에 남는다.
설치: `FakeEngine(secret).install(monkeypatch)` - `chat_engine.ENGINE_TRANSPORT` 를 이 가짜로 바꾼다(엔진 서버의 출처는 무엇이든 이 가짜가 받는다).
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote, unquote

import httpx

from backend import chat_engine, engine_threads

RUNNING = ("preparing", "queued", "starting", "running")
ACTIVE = ("preparing", "starting", "running", "waiting")              # 진짜의 `ACTIVE_RUN_STATUSES` - 줄 선(queued) run 은 도는 것이 아니다
DONE = ("completed", "failed", "rolled_back", "interrupted", "cancelled")
FORWARDED = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "cf-connecting-ip")
STAMPS = {"person": ("user", "server"), "nabla": ("system", "server"), "agent": ("agent", "mcp"), "run": ("agent", "server")}
NOTICES = ("completed", "failed", "cancelled")                       # 그 대화에서 시작한 run 의 결과(D808)가 말하는 끝
NOTICE_MAX = 300
ENVIRONMENT = "env-test"
FINAL_LIMIT = 12_000                                                  # run 의 `finalText`(코드 포인트)
DETAIL_LIMIT = 2_000                                                  # 기다리는 요청의 `detail`(코드 포인트)
TEXT_MAX = 120_000                                                    # 메시지 글(UTF-16 단위)
TITLE_MAX = 200                                                       # 제목(코드 포인트)
REASON_MAX = 2_000                                                    # 멈춤의 까닭 · 거절의 한마디(UTF-16 단위)
REF_MAX = 512                                                         # 경로 · 목록의 엔진 id
#: 읽기 · 기다리기 질의의 (바닥, 천장, 기본) - 계약 6a
READ_LIMIT, ITEM_CHARS, RUN_LIMIT, WAIT_MS = (1, 100, 50), (1, 20_000, 4_000), (1, 50, 10), (1, 20_000, 20_000)
STATUS_RUNS = 20
SEND_MODES = ("auto", "queue", "steer", "restart")
DECISIONS = ("accept", "decline", "cancel")
IMAGE_TYPES = ("image/gif", "image/jpeg", "image/png", "image/webp")  # 엔진의 `PROVIDER_SEND_TURN_SUPPORTED_IMAGE_MIME_TYPES`
IMAGE_MAX, FILE_MAX = 10 * 1024 * 1024, 50 * 1024 * 1024
#: 드라이버마다 instance 가 광고하는 모델 · 그 모델의 강도(가짜의 기본 - Nabla 카탈로그의 낱말과 같다)
MODELS = {"claudeAgent": ["claude-sonnet-5-5", "claude-opus-5-5"], "codex": ["gpt-5.5-codex"]}
EFFORTS = {"claudeAgent": ["low", "medium", "high", "xhigh", "max"], "codex": ["none", "low", "medium", "high", "xhigh"]}
#: 클로드 코드는 질문의 글을 그대로 id 로 쓴다
QUESTION = {"id": "Which database should I use?", "header": "Database", "question": "Which database should I use?", "multiSelect": False,
            "options": [{"value": "SQLite", "label": "SQLite", "description": "One file, nothing to run."},
                        {"value": "Postgres (Recommended)", "label": "Postgres (Recommended)", "description": "Already running here."}]}
_COMMAND_RE = re.compile(r"^nabla:[0-9a-f]{40}$")
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
_NETWORK_ID_RE = re.compile(r"^nm_[0-9A-HJKMNP-TV-Z]{26}$")
_AGENT_ADDRESS_RE = re.compile(r"^(?:pa|chat):[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$")
_ROUTINE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str, hint: Optional[str] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.hint = status, code, message, hint


def _now() -> str:
    return "2026-11-18T01:02:03Z"


def _units(text: str) -> int:
    """엔진이 글을 재는 단위 - JS 문자열의 `length`(UTF-16 코드 단위)."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _bad(message: str) -> Refused:
    return Refused(400, "invalid_request", message)


def _nonblank(value: Any, *, most: Optional[int] = None) -> bool:
    """계약의 `TrimmedNonEmptyString`(앞뒤 빈칸을 걷고 비지 않은 글) - `most` 는 걷은 글의 길이 상한이다."""
    return isinstance(value, str) and bool(value.strip()) and (most is None or len(value.strip()) <= most)


def _home(value: Optional[str]) -> Optional[str]:
    """진짜의 `homeKey` - 앞뒤 빈칸 · 끝의 구분자를 걷고 `\\` 와 `/` 를 같게 본다(Windows 는 대소문자도)."""
    if value is None or not value.strip():
        return None
    normal = value.strip().replace("\\", "/").rstrip("/")
    return normal.lower() if os.name == "nt" else normal


def _in_git(folder: str) -> bool:
    """worktree 를 지을 수 있는 폴더인가 - 그 폴더나 위 폴더에 `.git` 이 있다(진짜는 그 폴더의 브랜치를 읽는다)."""
    path = Path(folder)
    return any((candidate / ".git").exists() for candidate in (path, *path.parents))


class FakeEngine:
    """메모리 엔진 하나. `admit` 은 계약 4.3 의 요청 dict 를 받아 `{decision, ticket, billingClass, reason}` 을 돌려주는 함수다(없으면 늘 허용)."""

    def __init__(self, secret: Optional[str], *, admit: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
                 agents: Optional[dict[str, dict[str, Any]]] = None, instances: Optional[list[dict[str, Any]]] = None):
        self.secret = secret
        self.admit = admit
        # agentId → {instanceId, driver, model, allowedModels, effort, runtimeModeCeiling, refusal, enabled, registered, models, efforts}
        self.agents = dict(agents or {})
        # 기본(드라이버) instance - {instanceId, driver, homePath, enabled, models, efforts?, modes?}
        self.instances = list(instances if instances is not None else [
            {"instanceId": "claudeAgent", "driver": "claudeAgent", "homePath": None, "enabled": True, "models": list(MODELS["claudeAgent"])},
            {"instanceId": "codex", "driver": "codex", "homePath": None, "enabled": True, "models": list(MODELS["codex"])},
        ])
        self.threads: dict[str, dict[str, Any]] = {}
        self.receipts: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.admissions: list[dict[str, Any]] = []
        self.secrets_seen: list[bool] = []
        self.down = False
        self.slow = False
        # 건강 답이 말하는 instance(관리 모드에서 감독이 그 엔진에 준 표지, D659 S6) - None 이면 그 칸이 없다(관리 모드 밖의 엔진)
        self.instance: Optional[str] = None
        # 요청마다 닿은 출처(`http://<호스트>:<포트>`) - 관리 모드의 호출이 감독의 엔진에만 갔는지 시험이 본다
        self.origins: list[str] = []
        # 엔진이 요청을 받는 순간에 부르는 손잡이 `(메서드, 경로, 몸)` - 시험이 그때의 디스크(기록이 먼저 적혔나)를 본다
        self.before: Optional[Callable[[str, str, Any], None]] = None
        # E4 의 폴더 읽기가 받은 폴더 글자(D669) · 도는 채로 보관된 스레드 - Workspace 시험이 본다. `windows_paths` 면 줄의 경로를 역슬래시로 싣는다(진짜 엔진의 Windows 꼴)
        self.folder_reads: list[str] = []
        self.archived_while_running: list[str] = []
        self.settle_fail: Optional[Refused] = None
        self.windows_paths = False
        # 포크 3파의 `GET /api/nabla/threads/active` 라우트 지원 여부 - False 로 두면 옛 엔진처럼 `/:threadId` 가 받아 404 `thread_not_found` 로 답한다
        self.active_route = True
        # 업데이트 앞의 쉼(D903) 라우트의 답 - None 이면 그 라우트가 없는 옛 엔진이다(404)
        self.restart_pause: Optional[dict[str, Any]] = {"state": "off", "waiting": 0, "paused": 0, "until": None}
        # 다른 에이전트의 말(D759)마다 받은 몸 - 시험이 보낸 이 · 메일 id · 답 표지를 본다
        self.agent_words: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []                      # 그 대화에서 시작한 run 의 결과로 들어온 몸(D808) - 사람은 `notice.summary` 한 줄만 본다
        self.routine_words: list[dict[str, Any]] = []                # Routine 이 보낸 말(D823) - `{threadId, id, freshSession, text}`
        # 다른 에이전트의 말을 지금은 받지 못하는 까닭(`Refused`) - None 이면 받는다
        self.failing: Optional[Refused] = None
        # 시험 메인 스레드(finish · ask · 상태 읽기)와 백그라운드 HTTP 워커(_handle · _begin)가 스레드 상태를 엇갈려 덮어쓰지 않게 직렬화한다.
        self._lock = threading.RLock()
        self.transport = httpx.MockTransport(self._handle)

    # ── 설치 ────────────────────────────────────────────────────────────
    def install(self, monkeypatch) -> "FakeEngine":
        monkeypatch.setattr(chat_engine, "ENGINE_TRANSPORT", self.transport)
        return self

    def agent(self, agent_id: str, *, instance_id: Optional[str] = None, driver: str = "claudeAgent", model: Optional[str] = None,
              ceiling: Optional[str] = None, refusal: Optional[dict[str, str]] = None, effort: Optional[str] = None,
              allowed: Optional[list[str]] = None, enabled: bool = True, registered: bool = True,
              models: Optional[list[str]] = None) -> None:
        """Nabla 가 목록(계약 4.1)에 올린 특화 에이전트 하나 - `allowed` 를 주지 않으면 묶인 모델 하나(없으면 아무 모델)다. `registered=False` 는 엔진이 그
        instance 를 아직 더하지 않은 때(`not_registered`)다."""
        with self._lock:
            self.agents[agent_id] = {"instanceId": instance_id or chat_engine.instance_id(agent_id), "driver": driver, "model": model,
                                     "allowedModels": list(allowed) if allowed is not None else ([model] if model else []), "effort": effort,
                                     "runtimeModeCeiling": ceiling, "refusal": refusal, "enabled": enabled, "registered": registered,
                                     "models": list(models if models is not None else MODELS.get(driver, [])),
                                     "efforts": list(EFFORTS.get(driver, []))}

    # ── 응답 ────────────────────────────────────────────────────────────
    @staticmethod
    def _answer(status: int, doc: Any) -> httpx.Response:
        return httpx.Response(status, json=doc, headers={"Cache-Control": "no-store"})

    @staticmethod
    def _error(exc: Refused) -> httpx.Response:
        error = {"code": exc.code, "message": exc.message, **({"hint": exc.hint} if exc.hint else {})}
        return FakeEngine._answer(exc.status, {"error": error, "detail": exc.message})

    def _handle(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            if self.down:
                raise httpx.ConnectError("The fake engine is down", request=request)
            if self.slow:
                raise httpx.ReadTimeout("The fake engine is slow", request=request)
            path = request.url.path
            body: Any = None
            if request.content and request.headers.get("content-type", "").startswith("application/json"):
                body = json.loads(request.content.decode("utf-8"))
            self.calls.append((request.method, path, body))
            self.origins.append(f"{request.url.scheme}://{request.url.host}:{request.url.port}")
            try:
                if any(name in request.headers for name in FORWARDED):
                    raise Refused(403, "loopback_only", "This route only answers requests made directly from this machine.")
                if path == chat_engine.HEALTH_PATH and request.method == "GET":
                    return self._answer(200, {"ok": True, "product": "Nabla", "version": "0.1.10-test",
                                              **({"instance": self.instance} if self.instance is not None else {})})
                if self.secret is None:
                    raise Refused(503, "embed_not_configured", "The embed secret is not configured.")
                matched = request.headers.get(chat_engine.EMBED_HEADER) == self.secret
                self.secrets_seen.append(matched)
                if not matched:
                    raise Refused(401, "embed_secret_invalid", "The embed secret is missing or wrong.")
                return self._route(request, path, body)
            except Refused as exc:
                return self._error(exc)

    def _route(self, request: httpx.Request, path: str, body: Any) -> httpx.Response:
        method = request.method
        if self.before is not None:
            self.before(method, path, body)
        if path == chat_engine.EMBED_TICKET_PATH and method == "POST":
            thread = self._decode(body, "embed").get("threadId")
            where = f"/{quote(ENVIRONMENT, safe='')}/{quote(thread.strip(), safe='')}" if thread is not None else "/"
            return self._answer(200, {"path": f"{where}#token=fake-one-time-token", "expiresAt": "2026-11-18T01:04:03Z"})
        if path == "/api/nabla/targets" and method == "POST":
            return self._answer(200, self._targets(self._decode(body, "targets")))
        if path == "/api/nabla/threads" and method == "GET":
            return self._answer(200, self._folder(request.url.params))                  # E4 - 한 폴더의 스레드 껍데기(D669 Workspace)
        if path == "/api/nabla/threads" and method == "POST":
            return self._answer(201, self._create(self._decode(body, "create")))       # 다시 보내기도 201(설계 §4.2 - 처음과 같은 답)
        if path == "/api/nabla/threads/active" and method == "GET" and self.active_route:
            return self._answer(200, self._active_threads())
        if path == "/api/nabla/restart-pause" and method in ("GET", "POST", "DELETE") and self.restart_pause is not None:
            if method == "POST":
                self._decode(body, "restart_pause")
            return self._answer(200, self.restart_pause)
        if path == "/api/nabla/threads/open" and method == "GET":
            return self._answer(200, self._open(request.url.params))
        if path == "/api/nabla/threads/counts" and method == "POST":
            counts = []
            for roots in body["groups"]:
                rows = [self._shell(t) for t in self.threads.values() if not t["archived"] and self._belongs(t, roots)]
                counts.append({"total": len(rows), "lastActivityAt": max((r["lastActivityAt"] for r in rows), default=None),
                               "working": sum(r["status"] in engine_threads.RUNNING | engine_threads.WAITING and not r["pendingRequest"] for r in rows),
                               "waiting": sum(r["pendingRequest"] for r in rows)})
            return self._answer(200, {"counts": counts})
        if path == "/api/nabla/threads/status" and method == "POST":
            return self._answer(200, self._status(self._decode(body, "status")))
        if path == "/api/nabla/attachments" and method == "POST":
            return self._answer(201, self._upload(request))
        # 경로 조각은 부호화된 그대로 나눠 한 번만 푼다(진짜 라우터와 같다) - `url.path` 는 이미 풀린 글이라 `%3A` 같은 조각을 두 번 풀게 된다
        parts = request.url.raw_path.decode("ascii").split("?", 1)[0].split("/")
        if len(parts) >= 5 and parts[:4] == ["", "api", "nabla", "threads"] and parts[4] != "status":
            thread_id = self._segment(parts[4], "threadId")
            tail = parts[5:]
            if not tail and method == "GET":
                return self._answer(200, self._view(thread_id, request.url.params))
            if tail == ["messages"] and method == "POST":
                return self._answer(200, self._message(thread_id, self._decode(body, "send")))
            if tail == ["lookup"] and method == "GET":
                thread = self.threads.get(thread_id)
                roots = request.url.params.get_list("workspaceRoot")
                return self._answer(200, {"thread": self._shell(thread) if thread and self._belongs(thread, roots) else None})
            if tail == ["wait"] and method == "GET":
                return self._answer(200, self._wait(thread_id, request.url.params))
            if tail == ["archive"] and method == "POST":
                return self._answer(200, self._archive(thread_id, self._decode(body, "archive")))
            if tail == ["settle"] and method == "POST":
                return self._answer(200, self._settle_thread(thread_id, self._decode(body, "settle")))
            if tail == ["interrupt"] and method == "POST":
                return self._answer(200, self._interrupt(thread_id, self._decode(body, "interrupt")))
            if len(tail) == 2 and tail[0] == "requests" and method == "POST":
                request_id = self._segment(tail[1], "requestId")
                return self._answer(200, self._respond(thread_id, request_id, self._decode(body, "answer")))
        raise Refused(404, "not_found", "No such route.")

    @staticmethod
    def _segment(raw: str, name: str) -> str:
        """경로의 엔진 id 한 조각 - 진짜의 `pathParam`(풀고 앞뒤 빈칸을 걷어 1 ~ 512자, 아니면 400)."""
        value = unquote(raw).strip()
        if not value or len(value) > REF_MAX:
            raise _bad(f"The path needs a {name}.")
        return value

    # ── 몸의 꼴(진짜 엔진은 계약의 스키마로 strict 하게 읽는다 - `decodeJsonBody` 의 onExcessProperty: error) ──
    STRICT = {
        "create": ({"commandId", "threadId", "sender", "target", "workspace", "workspaceStrategy", "title", "generateTitle", "runtimeMode",
                    "interactionMode", "model", "effort", "message", "projectTitle"},
                   {"commandId", "threadId", "sender", "target", "workspace", "workspaceStrategy", "title", "runtimeMode", "interactionMode",
                    "model", "effort", "message"}),
        "send": ({"commandId", "messageId", "sender", "text", "attachments", "mode", "routine"}, {"commandId", "messageId", "sender", "text", "mode"}),
        "agent_send": ({"commandId", "messageId", "sender", "from", "networkMessageId", "inReplyTo", "answer", "text", "mode"},
                       {"commandId", "messageId", "sender", "from", "networkMessageId", "text", "mode"}),
        "run_send": ({"commandId", "messageId", "sender", "text", "notice"}, {"commandId", "messageId", "sender", "text", "notice"}),
        "interrupt": ({"commandId", "runId", "stop", "reason"}, {"commandId"}),
        "answer": ({"commandId", "decision", "feedback", "answers"}, {"commandId"}),
        "status": ({"threadIds"}, {"threadIds"}),
        "targets": ({"targets"}, {"targets"}),
        "embed": ({"threadId"}, set()),
        "archive": ({"commandId", "archived"}, {"commandId", "archived"}),
        "settle": ({"commandId"}, {"commandId"}),
        "restart_pause": ({"seconds"}, set()),
    }

    @classmethod
    def _decode(cls, body: Any, what: str) -> dict[str, Any]:
        """계약의 스키마 한 꼴 - 칸의 이름 · 값의 꼴을 다 잰다(빈 몸은 `{}`). 틀리면 400 `invalid_request` 다."""
        if what == "send" and isinstance(body, dict) and body.get("sender") in ("agent", "run"):
            what = f"{body['sender']}_send"
        allowed, required = cls.STRICT[what]
        body = {} if body is None else body
        if not isinstance(body, dict) or set(body) - allowed or required - set(body):
            raise _bad(f"The {what} body holds exactly the contract's fields.")
        if "commandId" in body and not (isinstance(body["commandId"], str) and _COMMAND_RE.fullmatch(body["commandId"])):
            raise _bad("commandId must be nabla: and 40 lowercase hex characters.")
        check = getattr(cls, f"_check_{what}")
        check(body)
        return body

    @staticmethod
    def _check_target(target: Any) -> None:
        if isinstance(target, dict) and set(target) == {"agentId"} and _nonblank(target["agentId"]):
            return
        if (isinstance(target, dict) and set(target) == {"driver", "homePath"} and _nonblank(target["driver"])
                and (target["homePath"] is None or _nonblank(target["homePath"]))):
            return
        raise _bad("A target is {agentId} or {driver, homePath}.")

    @staticmethod
    def _check_attachments(value: Any) -> None:
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise _bad("attachments must list the uploads.")

    @classmethod
    def _check_create(cls, body: dict[str, Any]) -> None:
        if not (isinstance(body["threadId"], str) and _UUID_RE.fullmatch(body["threadId"])):
            raise _bad("threadId must be a lowercase UUID v4.")
        if body["sender"] not in ("person", "nabla"):
            raise _bad("sender must be person or nabla.")
        target = body["target"]
        if isinstance(target, dict) and "destination" in target:
            if set(target) != {"destination", "rosterId", "accountVersion"} or not _nonblank(target["accountVersion"]):
                raise _bad("Expected a bound account.")
            target = target["destination"]
        cls._check_target(target)
        workspace = body["workspace"]
        if not (isinstance(workspace, dict) and ((set(workspace) == {"path"} and _nonblank(workspace["path"]))
                                                 or (set(workspace) == {"scratch"} and workspace["scratch"] is True))):
            raise _bad("workspace is {path} or {scratch: true}.")
        if body["workspaceStrategy"] not in ("root", "worktree"):
            raise _bad("workspaceStrategy must be root or worktree.")
        if not _nonblank(body["title"], most=TITLE_MAX):
            raise _bad(f"title must be 1 to {TITLE_MAX} characters.")
        if "generateTitle" in body and not isinstance(body["generateTitle"], bool):
            raise _bad("generateTitle must be true or false.")
        if "projectTitle" in body and body["projectTitle"] is not None and not isinstance(body["projectTitle"], str):
            raise _bad("projectTitle must be a string or null.")
        if body["runtimeMode"] not in chat_engine.RUNTIME_MODES or body["interactionMode"] not in ("default", "plan"):
            raise _bad("runtimeMode or interactionMode is not one the engine knows.")
        for key in ("model", "effort"):
            if body[key] is not None and not _nonblank(body[key]):
                raise _bad(f"{key} must be null or a name.")
        message = body["message"]
        if message is None:
            return
        opening = isinstance(message, dict) and set(message) == {"messageId", "from", "networkMessageId", "words"}
        if not opening and (not isinstance(message, dict) or set(message) - {"messageId", "text", "attachments", "routine"} or {"messageId", "text"} - set(message)):
            raise _bad("message holds messageId, text and attachments, or an agent's messageId, from, networkMessageId and words.")
        if not (isinstance(message["messageId"], str) and _UUID_RE.fullmatch(message["messageId"])):
            raise _bad("messageId must be a lowercase UUID v4.")
        if opening and not (cls._outside_agent(message["from"]) and isinstance(message["networkMessageId"], str)
                            and _NETWORK_ID_RE.fullmatch(message["networkMessageId"])):
            raise _bad("An agent's opening names its writer and its Nabla network message id.")
        words = message["words"] if opening else message["text"]
        if not isinstance(words, str) or _units(words) > TEXT_MAX:
            raise _bad(f"text must be at most {TEXT_MAX:,} characters.")
        if "attachments" in message:
            cls._check_attachments(message["attachments"])
        if "routine" in message:
            cls._check_routine(message["routine"], body["sender"], {"id"})

    @staticmethod
    def _check_routine(value: Any, sender: str, allowed: set[str]) -> None:
        """Routine 이 보낸 말(D823) - 주인의 말에만 붙는다."""
        if (not isinstance(value, dict) or set(value) - allowed or not isinstance(value.get("id"), str) or not _ROUTINE_RE.fullmatch(value["id"])
                or not isinstance(value.get("freshSession", False), bool)):
            raise _bad("routine holds the Routine's id.")
        if sender != "person":
            raise _bad("Only a person's message can come from a Routine.")

    @staticmethod
    def _outside_agent(source: Any) -> bool:
        """계약의 `NablaThreadOutsideAgent` - 엔진에 스레드가 없는 에이전트."""
        return (isinstance(source, dict) and set(source) == {"address", "name", "runtimeMode", "interactionMode"}
                and isinstance(source["address"], str) and bool(_AGENT_ADDRESS_RE.fullmatch(source["address"]))
                and _nonblank(source["name"], most=80) and source["runtimeMode"] in chat_engine.RUNTIME_MODES
                and source["interactionMode"] in ("default", "plan"))

    @classmethod
    def _check_send(cls, body: dict[str, Any]) -> None:
        if not (isinstance(body["messageId"], str) and _UUID_RE.fullmatch(body["messageId"])):
            raise _bad("messageId must be a lowercase UUID v4.")
        if body["sender"] not in ("person", "nabla") or body["mode"] not in SEND_MODES:
            raise _bad("A message holds sender (person or nabla) and mode (auto, queue, steer or restart).")
        if not isinstance(body["text"], str) or _units(body["text"]) > TEXT_MAX:
            raise _bad(f"text must be at most {TEXT_MAX:,} characters.")
        if "attachments" in body:
            cls._check_attachments(body["attachments"])
        if "routine" in body:
            cls._check_routine(body["routine"], body["sender"], {"id", "freshSession"})

    @staticmethod
    def _check_agent_send(body: dict[str, Any]) -> None:
        if not (isinstance(body["messageId"], str) and _UUID_RE.fullmatch(body["messageId"])) or body["mode"] not in SEND_MODES:
            raise _bad("messageId must be a lowercase UUID v4 and mode one of auto, queue, steer or restart.")
        source = body["from"]
        thread = isinstance(source, dict) and set(source) == {"threadId"} and _nonblank(source["threadId"], most=REF_MAX)
        if not thread and not FakeEngine._outside_agent(source):
            raise _bad("from is {threadId} or {address, name, runtimeMode, interactionMode}.")
        for key in ("networkMessageId", "inReplyTo"):
            if key in body and not (isinstance(body[key], str) and _NETWORK_ID_RE.fullmatch(body[key])):
                raise _bad(f"{key} must be a Nabla network message id.")
        if "answer" in body and not isinstance(body["answer"], bool):
            raise _bad("answer must be true or false.")
        if not isinstance(body["text"], str) or _units(body["text"]) > TEXT_MAX:
            raise _bad(f"text must be at most {TEXT_MAX:,} characters.")

    @staticmethod
    def _check_run_send(body: dict[str, Any]) -> None:
        notice = body["notice"]
        if not (isinstance(body["messageId"], str) and _UUID_RE.fullmatch(body["messageId"])):
            raise _bad("messageId must be a lowercase UUID v4.")
        if not (isinstance(notice, dict) and set(notice) == {"outcome", "summary"} and notice["outcome"] in NOTICES and _nonblank(notice["summary"], most=NOTICE_MAX)):
            raise _bad("notice holds outcome (completed, failed or cancelled) and a one-line summary.")
        if not isinstance(body["text"], str) or _units(body["text"]) > TEXT_MAX:
            raise _bad(f"text must be at most {TEXT_MAX:,} characters.")

    @staticmethod
    def _check_restart_pause(body: dict[str, Any]) -> None:
        if "seconds" in body and body["seconds"] not in range(5, 301):
            raise _bad("seconds must be from 5 to 300.")

    @staticmethod
    def _check_archive(body: dict[str, Any]) -> None:
        if not isinstance(body["archived"], bool):
            raise _bad("archived must be a boolean.")

    @staticmethod
    def _check_settle(body: dict[str, Any]) -> None:
        return None

    @staticmethod
    def _check_interrupt(body: dict[str, Any]) -> None:
        if "runId" in body and not _nonblank(body["runId"]):
            raise _bad("runId must be the engine run id.")
        if "stop" in body and not isinstance(body["stop"], bool):
            raise _bad("stop must be true or false.")
        if "reason" in body and not (isinstance(body["reason"], str) and _units(body["reason"]) <= REASON_MAX):
            raise _bad(f"reason must be at most {REASON_MAX:,} characters.")

    @staticmethod
    def _check_answer(body: dict[str, Any]) -> None:
        if "decision" in body and body["decision"] not in DECISIONS:
            raise _bad("decision must be accept, decline or cancel.")
        if "feedback" in body and not (isinstance(body["feedback"], str) and _units(body["feedback"]) <= REASON_MAX):
            raise _bad(f"feedback must be at most {REASON_MAX:,} characters.")
        if "answers" in body and not isinstance(body["answers"], dict):
            raise _bad("answers must be an object of answers.")

    @staticmethod
    def _check_status(body: dict[str, Any]) -> None:
        ids = body["threadIds"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 50 or not all(_nonblank(tid, most=REF_MAX) for tid in ids):
            raise _bad("threadIds must list 1 to 50 thread ids.")

    @classmethod
    def _check_targets(cls, body: dict[str, Any]) -> None:
        targets = body["targets"]
        if not isinstance(targets, list) or not 1 <= len(targets) <= 50:
            raise _bad("targets must list 1 to 50 targets.")
        for target in targets:
            cls._check_target(target)

    @staticmethod
    def _check_embed(body: dict[str, Any]) -> None:
        if "threadId" in body and not _nonblank(body["threadId"], most=REF_MAX):
            raise _bad("threadId must be the engine thread id.")

    # ── 멱등 ────────────────────────────────────────────────────────────
    def _receipt(self, body: dict[str, Any], kind: str, thread_id: str) -> Optional[dict[str, Any]]:
        """이 명령을 전에 받았나 - 받았으면 그 영수증(진짜의 `acceptedBefore`). 종류나 스레드가 다르면 409 `command_reused` 다."""
        seen = self.receipts.get(body["commandId"])
        if seen is None:
            return None
        if seen["kind"] != kind or seen["threadId"] != thread_id:
            raise Refused(409, "command_reused", f"Command {body['commandId']} was already used for another command or thread.",
                          "Derive a new commandId for each step.")
        return seen

    def _remember(self, body: dict[str, Any], kind: str, thread_id: str, answer: dict[str, Any]) -> dict[str, Any]:
        self.receipts[body["commandId"]] = {"kind": kind, "threadId": thread_id, "answer": dict(answer)}
        return answer

    # ── 대상 ────────────────────────────────────────────────────────────
    def _resolve(self, target: dict[str, Any]) -> dict[str, Any]:
        """진짜의 `resolveTarget` - 에이전트의 instance, 또는 그 계정의 기본 instance(다른 계정으로는 돌지 않는다)."""
        if "agentId" in target:
            agent_id = target["agentId"].strip()
            row = self.agents.get(agent_id)
            if row is None:
                raise Refused(404, "agent_unavailable", f'Nabla lists no agent "{agent_id}" for chat.', "unknown_agent")
            if row.get("refusal"):
                raise Refused(404, "agent_unavailable", row["refusal"].get("message") or "This agent is not available in chat.",
                              row["refusal"].get("code"))
            if row.get("enabled") is False:
                raise Refused(404, "agent_unavailable", f"Turn on Use in chat for {agent_id} in Agent Hub to use it in chat.", "disabled")
            if row.get("registered") is False:
                raise Refused(404, "agent_unavailable", f"{agent_id} is not registered in chat yet. Try again in a few seconds.",
                              "not_registered")
            models = row.get("models") or []
            return {"instanceId": row["instanceId"], "driver": row["driver"], "agentId": agent_id, "agent": row,
                    "model": row.get("model") or (models[0] if models else None), "models": models,
                    "efforts": row.get("efforts") or [], "runtimeModeCeiling": row.get("runtimeModeCeiling"), "modes": None}
        driver, wanted = target["driver"].strip(), _home(target["homePath"])
        fits = [row for row in self.instances if row["driver"] == driver and row.get("enabled", True)
                and not row["instanceId"].startswith("nabla-") and _home(row.get("homePath")) == wanted]
        fits.sort(key=lambda row: (row["instanceId"] != driver, row["instanceId"]))
        if not fits:
            where = "the default account" if wanted is None else f"the account at {target['homePath']}"
            raise Refused(409, "no_matching_instance", f"No enabled {driver} instance runs on {where} here.")
        row = fits[0]
        models = row.get("models") or []
        return {"instanceId": row["instanceId"], "driver": row["driver"], "agentId": None, "agent": None,
                "model": models[0] if models else None, "models": models,
                "efforts": row.get("efforts") if row.get("efforts") is not None else EFFORTS.get(driver, []),
                "runtimeModeCeiling": None, "modes": row.get("modes")}

    def _targets(self, body: dict[str, Any]) -> dict[str, Any]:
        rows = []
        for target in body["targets"]:
            try:
                found = self._resolve(target)
                rows.append({"target": target, "instanceId": found["instanceId"], "model": found["model"],
                             "runtimeModeCeiling": found["runtimeModeCeiling"], "refusal": None})
            except Refused as exc:
                rows.append({"target": target, "instanceId": None, "model": None, "runtimeModeCeiling": None,
                             "refusal": {"code": exc.code, "message": exc.message, "hint": exc.hint}})
        return {"targets": rows}

    @staticmethod
    def _selection(found: dict[str, Any], model: Optional[str], effort: Optional[str]) -> str:
        """진짜의 `resolveSelection` - 스레드가 받는 모델. 에이전트는 묶인 강도만, 기본 instance 는 그 모델이 내는 강도만 받는다."""
        agent = found["agent"]
        if agent is not None:
            bound = model or found["model"]
            if bound is None:
                raise Refused(400, "model_not_allowed", f"{found['agentId']} has no model in chat. Name one.")
            allowed = agent.get("allowedModels") or []
            if allowed and bound not in allowed:
                raise Refused(400, "model_not_allowed", f"{found['agentId']} runs only on {', '.join(allowed)}.")
            if effort is not None and effort != agent.get("effort"):
                raise Refused(400, "effort_not_allowed", f"{found['agentId']} runs at its model's default effort." if agent.get("effort") is None
                              else f"{found['agentId']} runs at effort {agent['effort']}.")
            return bound
        named = model or found["model"]
        if named is None:
            raise Refused(400, "model_not_allowed", f"{found['instanceId']} advertises no model. Name one.")
        if named not in found["models"]:
            raise Refused(400, "model_not_allowed", f"Model {named} is not advertised by {found['instanceId']}.")
        if effort is not None and effort not in found["efforts"]:
            raise Refused(400, "effort_not_allowed", f'Model {named} on {found["instanceId"]} offers no effort "{effort}".')
        return named

    # ── 스레드 ──────────────────────────────────────────────────────────
    def _thread(self, thread_id: str) -> dict[str, Any]:
        thread = self.threads.get(thread_id)
        if thread is None:
            raise Refused(404, "thread_not_found", f"The engine has no thread {thread_id}.")
        return thread

    @staticmethod
    def _active(thread: dict[str, Any]) -> Optional[dict[str, Any]]:
        """진짜의 `latestActiveRun` - 도는(preparing · starting · running · waiting) run 가운데 가장 새것."""
        return next((run for run in reversed(thread["runs"]) if run["status"] in ACTIVE), None)

    @staticmethod
    def _held(run: dict[str, Any]) -> bool:
        return run["status"] == "queued" and bool(run.get("held"))

    def _latest(self, thread: dict[str, Any]) -> Optional[dict[str, Any]]:
        """진짜의 `latestUnheldRun` - 붙잡힌 것을 뺀 가장 새 run."""
        return next((run for run in reversed(thread["runs"]) if not self._held(run)), None)

    def _status_word(self, thread: dict[str, Any]) -> str:
        """스레드의 낱말 - 도는 run 의 낱말, 없으면 붙잡히지 않은 가장 새 run 의 낱말, 그것도 없으면 `idle`. 사람의 답을 기다리는 요청은 낱말을 바꾸지 않는다."""
        run = self._active(thread) or self._latest(thread)
        return run["status"] if run is not None else "idle"

    def _admit(self, thread: dict[str, Any], phase: str, run: Optional[dict[str, Any]], message: Optional[dict[str, Any]]) -> dict[str, Any]:
        """계약 4.3 의 요청(+ `messageId` · 포크 3파 계보/모드/강도) - 엔진의 입구가 싣는 칸 그대로다."""
        run_id = run["runId"] if run else None
        lineage = thread.get("lineage")
        if lineage is None:
            lineage = {"rootThreadId": thread["threadId"], "ancestors": [], "truncated": False, "launchedByThreadId": None}
        request = {"phase": phase, "threadId": thread["threadId"], "runId": run_id,
                   "attemptId": f"run-attempt:{quote(run_id, safe='')}:attempt:1" if run_id else None,
                   "instanceId": thread["instanceId"], "driver": thread["driver"], "agentId": thread["agentId"], "model": thread["model"],
                   "homePath": None, "envNames": [], "transport": "cli", "runtimeMode": thread["runtimeMode"],
                   "interactionMode": thread.get("interactionMode"), "effort": thread.get("effort"),
                   "threadCreatedBy": thread["createdBy"], "threadCreationSource": thread["creationSource"],
                   "messageCreatedBy": message["createdBy"] if message else None, "messageCreationSource": message["creationSource"] if message else None,
                   "messageId": message["messageId"] if message else None, "subagent": bool(thread.get("subagent", False)),
                   "parentThreadId": thread.get("parentThreadId"), "lineage": lineage,
                   "delegatedFromThreadId": thread.get("delegatedFromThreadId")}
        self.admissions.append(request)
        if self.admit is None:
            return {"decision": "allow", "ticket": "adm_fake", "billingClass": "subscription", "reason": None}
        return self.admit(request)

    def _item(self, thread: dict[str, Any], *, run_id: Optional[str], kind: str, text: str, by: tuple[str, str],
              message_id: Optional[str] = None) -> dict[str, Any]:
        item = {"position": len(thread["items"]), "runId": run_id, "messageId": message_id or str(uuid.uuid4()), "type": kind,
                "createdBy": by[0], "creationSource": by[1], "status": "completed", "text": text, "textTruncated": False}
        thread["items"].append(item)
        return item

    def _start_run(self, thread: dict[str, Any], message: dict[str, Any], *, queued: bool = False) -> tuple[dict[str, Any], str]:
        """메시지 하나가 시작하는 run - (run, 보낸 순간의 낱말). 대기열이면 `queued` 로 서고(문은 시작할 때 지난다), 아니면 `preparing` 으로 서서 곧 문을
        지난다(허용이면 running, 거절이면 failed). 답에 싣는 낱말은 문을 지나기 전의 것이다 - 진짜 엔진의 문은 run 이 차례를 시작할 때 따로 온다."""
        ordinal = len(thread["runs"]) + 1
        run = {"runId": f"run:thread:{thread['threadId']}:ordinal:{ordinal}", "ordinal": ordinal,
               "status": "queued" if queued else "preparing", "userMessageId": message["messageId"], "startedAt": None if queued else _now(),
               "completedAt": None, "finalText": None, "finalTextTruncated": False, "signal": None, "held": False}
        thread["runs"].append(run)
        self._item(thread, run_id=run["runId"], kind="user_message", text=message["text"], by=(message["createdBy"], message["creationSource"]),
                   message_id=message["messageId"])
        run["message"] = message
        said = run["status"]
        if not queued:
            self._begin(thread, run)
        return run, said

    def _begin(self, thread: dict[str, Any], run: dict[str, Any]) -> None:
        with self._lock:
            decision = self._admit(thread, "turn.start", run, run["message"])
            run["startedAt"] = run["startedAt"] or _now()
            if decision.get("decision") == "allow":
                run["status"] = "running"
            else:
                run.update(status="failed", completedAt=_now(), signal="nabla-cost-door", refusal=decision.get("reason"))

    def _create(self, body: dict[str, Any]) -> dict[str, Any]:
        thread_id = body["threadId"]
        message = body["message"]
        seen = self._receipt(body, "thread.create", thread_id)
        if seen is not None:
            # 다시 보내기 - 새 일은 없고 그 스레드의 지금 상태로 답한다(그 첫 메시지의 run 의 지금 낱말)
            thread = self._thread(thread_id)
            run = next((r for r in thread["runs"] if message is not None and r["userMessageId"] == message["messageId"]), None)
            return {**seen["answer"], "runId": run["runId"] if run else seen["answer"]["runId"],
                    "status": run["status"] if run else self._status_word(thread), "replayed": True}
        if thread_id in self.threads:
            raise Refused(409, "thread_exists", "A thread with this id already exists.")
        found = self._resolve(body["target"].get("destination", body["target"]))
        mode = body["runtimeMode"]
        ceiling = found["runtimeModeCeiling"]
        if ceiling and chat_engine.RUNTIME_MODES.index(mode) > chat_engine.RUNTIME_MODES.index(ceiling):
            raise Refused(400, "runtime_mode_above_ceiling", f"{found['agentId'] or found['instanceId']} runs at most in {ceiling}.", ceiling)
        if found["modes"] is not None and mode not in found["modes"]:
            raise Refused(400, "runtime_mode_unsupported", f"{found['instanceId']} does not run in {mode}.")
        opening = message if message is not None and "from" in message else None
        if opening is not None and self._above(body, opening["from"]):
            raise Refused(409, "thread_above_sender", "This thread runs above its sender.")
        if opening is not None and self.failing is not None:
            raise self.failing
        model = self._selection(found, body["model"], body["effort"])
        workspace, strategy = body["workspace"], body["workspaceStrategy"]
        if workspace.get("scratch") is True:
            folder, project, where = None, "project-scratch", f"scratch/{thread_id}"
        else:
            folder = workspace["path"].strip()
            if not os.path.isabs(folder):
                raise Refused(422, "workspace_unusable", f"The workspace {folder} is not an absolute path.")
            if not os.path.isdir(folder):
                raise Refused(422, "workspace_unusable", f"The folder {folder} does not exist.")
            if strategy == "worktree" and not _in_git(folder):
                raise Refused(422, "workspace_unusable", f"{folder} is not a Git repository. No thread was created.")
            project = "project-" + uuid.uuid5(uuid.NAMESPACE_URL, folder).hex[:12]
            where = f"{folder}/worktrees/{thread_id[:8]}" if strategy == "worktree" else folder
        created_by, source = STAMPS[body["sender"]]
        thread = {"threadId": thread_id, "projectId": project, "title": body["title"].strip(), "workspacePath": where, "projectPath": folder or "scratch",
                  "instanceId": found["instanceId"], "driver": found["driver"], "agentId": found["agentId"], "model": model,
                  "effort": body["effort"], "projectTitle": body.get("projectTitle"),
                  "runtimeMode": mode, "interactionMode": body["interactionMode"], "createdBy": created_by, "creationSource": source,
                  "sender": body["sender"], "archived": False, "settled": False, "pinned": False, "snoozed": False,
                  "updatedAt": _now(), "createdAt": _now(), "runs": [], "items": [], "requests": {},
                  "workspaceStrategy": strategy}
        self.threads[thread_id] = thread
        run_id, said = None, "idle"
        if message is not None:
            if opening is not None:
                self.agent_words.append(opening)
                created_by, source = STAMPS["agent"]
            elif "routine" in message:
                self.routine_words.append({"threadId": thread_id, "id": message["routine"]["id"], "freshSession": False, "text": message["text"]})
            run, said = self._start_run(thread, {"messageId": message["messageId"], "text": message["words" if opening else "text"],
                                                 "createdBy": created_by, "creationSource": source})
            run_id = run["runId"]
        answer = {"threadId": thread_id, "projectId": project, "instanceId": found["instanceId"], "model": model, "runtimeMode": mode,
                  "interactionMode": body["interactionMode"], "runId": run_id, "status": said, "replayed": False}
        return self._remember(body, "thread.create", thread_id, answer)

    def _message(self, thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
        if not body["text"].strip() and not body.get("attachments"):
            raise _bad("A message needs text or an attachment.")
        seen = self._receipt(body, "message.dispatch", thread_id)
        thread = self._thread(thread_id)
        if seen is not None:
            run = next((r for r in thread["runs"] if r["runId"] == seen["answer"]["runId"]), None)
            return {**seen["answer"], "status": run["status"] if run else seen["answer"]["status"], "replayed": True}
        if thread["archived"]:
            raise Refused(409, "thread_archived", f"Thread {thread_id} is archived.")
        if body["sender"] == "agent":
            self._agent_sender(thread, body)
            if self.failing is not None:
                raise self.failing
            self.agent_words.append(body)
        if body["sender"] == "run":
            if self.failing is not None:
                raise self.failing
            self.results.append({"threadId": thread_id, **body})
        if "routine" in body:
            self.routine_words.append({"threadId": thread_id, "id": body["routine"]["id"], "text": body["text"],
                                       "freshSession": body["routine"].get("freshSession", False)})
        mode = body.get("mode", "queue")                              # run 의 결과는 도는 차례에 끼어들지 않는다
        by = STAMPS[body["sender"]]
        message = {"messageId": body["messageId"], "text": body["text"], "createdBy": by[0], "creationSource": by[1]}
        active = self._active(thread)
        if mode in ("steer", "restart") and active is None:
            raise Refused(409, "thread_not_steerable", f"Thread {thread_id} has no running turn to {mode}.")
        if active is not None and mode in ("auto", "steer"):
            decision = self._admit(thread, "turn.steer", active, message)
            if decision.get("decision") == "allow":
                self._item(thread, run_id=active["runId"], kind="user_message", text=message["text"], by=by, message_id=message["messageId"])
                answer = {"messageId": message["messageId"], "runId": active["runId"], "status": active["status"], "delivery": "steered",
                          "replayed": False}
                return self._remember(body, "message.dispatch", thread_id, answer)
        restarted = False
        if active is not None and mode == "restart":
            active.update(status="interrupted", completedAt=_now())
            active, restarted = None, True
        run, said = self._start_run(thread, message, queued=active is not None)
        delivery = "queued" if active is not None else "restarted" if restarted else "started"
        answer = {"messageId": message["messageId"], "runId": run["runId"], "status": said, "delivery": delivery, "replayed": False}
        return self._remember(body, "message.dispatch", thread_id, answer)

    def _agent_sender(self, thread: dict[str, Any], body: dict[str, Any]) -> None:
        """진짜의 `agentSender` - 다른 에이전트의 말이 이 스레드에서 일을 시작해도 되는가."""
        if thread.get("subagent") or thread["sender"] == "nabla":
            raise Refused(409, "thread_reserved", "This thread takes no messages from other agents.")
        limits = body["from"]
        if "threadId" in limits:
            if limits["threadId"] == thread["threadId"]:
                raise _bad("A thread cannot send itself a message.")
            limits = self.threads.get(limits["threadId"])
            if limits is None or limits["sender"] == "nabla":
                raise Refused(409, "sender_unavailable", "The sending thread cannot start work in another one.")
        if body.get("answer") is not True and self._above(thread, limits):
            raise Refused(409, "thread_above_sender", "This thread runs above its sender.")

    @staticmethod
    def _above(thread: dict[str, Any], limits: dict[str, Any]) -> bool:
        modes, talks = chat_engine.RUNTIME_MODES, ("plan", "default")
        return (modes.index(thread["runtimeMode"]) > modes.index(limits["runtimeMode"])
                or talks.index(thread["interactionMode"]) > talks.index(limits["interactionMode"]))

    def _open(self, params: Any) -> dict[str, Any]:
        """`GET /api/nabla/threads/open` - 다른 에이전트가 메시지를 보낼 수 있는 스레드(보관 · 하위 에이전트 · Task 스레드는 없다), 최근 것부터."""
        limit = self._int_param(params, "limit", (1, 200, 100))
        rows = [{**self._shell(t), "runtimeMode": t["runtimeMode"], "interactionMode": t["interactionMode"]}
                for t in self.threads.values() if not t["archived"] and not t.get("subagent") and t["sender"] != "nabla"]
        rows.sort(key=lambda r: (r["lastActivityAt"], r["threadId"]), reverse=True)
        return {"threads": rows[:limit], "truncated": len(rows) > limit}

    @staticmethod
    def _run_row(run: dict[str, Any]) -> dict[str, Any]:
        text = run["finalText"]
        cut = text is not None and len(text) > FINAL_LIMIT
        return {"runId": run["runId"], "ordinal": run["ordinal"], "status": run["status"], "userMessageId": run["userMessageId"],
                "createdBy": run.get("message", {}).get("createdBy", "user"), "startedAt": run["startedAt"], "completedAt": run["completedAt"], "finalText": text[:FINAL_LIMIT] if cut else text,
                "finalTextTruncated": bool(cut or run["finalTextTruncated"]), "problem": run.get("problem")}

    def _active_threads(self) -> dict[str, Any]:
        """`GET /api/nabla/threads/active`(계약 6a · 포크 3파) - `starting` · `running` run 이나 기다리는 요청이 있는 모든 스레드(보관 포함), threadId 순, 최대 500.
        `resumes`(D903)는 스레드에 적어 둔 값이고, 없으면 진짜처럼 사람의 답을 기다리지 않는 차례만 스스로 이어진다."""
        qualifying = []
        for thread_id in sorted(self.threads):
            thread = self.threads[thread_id]
            active = self._active(thread)
            pending = sum(1 for req in thread["requests"].values() if req["status"] == "pending")
            turn_runs = active is not None and active["status"] in ("starting", "running")
            if not turn_runs and pending == 0:
                continue
            qualifying.append({"threadId": thread_id, "activeRunId": active["runId"] if active else None,
                               "status": self._status_word(thread), "pendingRequestCount": pending,
                               "resumes": thread.get("resumes", pending == 0)})
        return {"instanceId": self.instance, "threads": qualifying[:500], "truncated": len(qualifying) > 500}

    def _undelivered(self, thread: dict[str, Any]) -> list[dict[str, Any]]:
        """답했지만 에이전트에게 닿지 못한 요청 - 그 run 이 도는 동안만 선다(계약 6a)."""
        active = self._active(thread)
        return [req for req in thread["requests"].values() if req["status"] == "undelivered" and active and req["runId"] == active["runId"]]

    def _thread_row(self, thread: dict[str, Any]) -> dict[str, Any]:
        """묶음 상태의 한 줄 - run 은 새로운 것부터 20 개다(계약 6a)."""
        active, latest = self._active(thread), self._latest(thread)
        return {"threadId": thread["threadId"], "status": self._status_word(thread),
                "latestRunId": latest["runId"] if latest else None, "activeRunId": active["runId"] if active else None,
                "pendingRequestCount": sum(1 for req in thread["requests"].values() if req["status"] == "pending"),
                "undeliveredAnswerCount": len(self._undelivered(thread)),
                "pendingRequests": [req for req in thread["requests"].values() if req["status"] == "pending"],
                "undeliveredAnswers": self._undelivered(thread),
                "runs": [{"runId": run["runId"], "status": run["status"], "held": self._held(run), "completedAt": run["completedAt"],
                          "userMessageId": run.get("userMessageId")}
                         for run in reversed(thread["runs"][-STATUS_RUNS:])]}

    @staticmethod
    def _int_param(params: Any, name: str, bounds: tuple[int, int, Optional[int]]) -> Optional[int]:
        """진짜의 `intParam` - 없거나 비면 기본, 아니면 [바닥, 천장] 안의 정수(아니면 400)."""
        least, most, fallback = bounds
        raw = params.get(name)
        if raw in (None, ""):
            return fallback
        try:
            value = float(raw)
        except ValueError:
            value = float("nan")
        if not value.is_integer() or not least <= value <= most:
            raise _bad(f"{name} must be a whole number from {least} to {most}.")
        return int(value)

    def _view(self, thread_id: str, params: Any) -> dict[str, Any]:
        after = self._int_param(params, "afterPosition", (-1, 2 ** 53 - 1, None))
        limit = self._int_param(params, "limit", READ_LIMIT)
        cap = self._int_param(params, "maxCharsPerItem", ITEM_CHARS)
        runs_wanted = self._int_param(params, "runLimit", RUN_LIMIT)
        if params.get("view") not in (None, "messages", "activity"):
            raise _bad("view must be messages or activity.")
        thread = self._thread(thread_id)
        start = -1 if after is None else after
        later = [item for item in thread["items"] if item["position"] > start]
        items = later[:limit]
        shown = []
        for item in items:
            text = item["text"]
            cut = text is not None and len(text) > cap
            shown.append({**item, "text": text[:cap] if cut else text, "textTruncated": cut})
        row = self._thread_row(thread)
        head = {"threadId": thread_id, "projectId": thread["projectId"], "title": thread["title"], "workspacePath": thread["workspacePath"],
                "instanceId": thread["instanceId"], "model": thread["model"], "effort": thread.get("effort"),
                "runtimeMode": thread["runtimeMode"], "interactionMode": thread["interactionMode"], "status": row["status"],
                "latestRunId": row["latestRunId"],
                "activeRunId": row["activeRunId"], "pendingRequestCount": row["pendingRequestCount"], "archived": thread["archived"],
                "updatedAt": thread["updatedAt"]}
        keys = ("requestId", "runId", "kind", "status", "title", "detail", "createdAt", "answer", "questions")
        pending = [{key: req[key] for key in keys} for req in thread["requests"].values() if req["status"] == "pending"]
        undelivered = [{key: req[key] for key in keys} for req in self._undelivered(thread)]
        # run 은 새로운 것부터 `runLimit` 개(계약 6a). 다음 읽기의 자리는 마지막 항목의 자리이고, 항목이 없으면 요청의 값 그대로다
        return {"thread": head, "runs": [self._run_row(run) for run in list(reversed(thread["runs"]))[:runs_wanted]], "items": shown,
                "nextPosition": shown[-1]["position"] if shown else (after if after is not None and after >= 0 else None),
                "hasMore": len(later) > len(items), "pendingRequests": pending, "undeliveredAnswers": undelivered}

    def _status(self, body: dict[str, Any]) -> dict[str, Any]:
        ids = list(dict.fromkeys(tid.strip() for tid in body["threadIds"]))           # 같은 id 는 한 번만(진짜는 Set 으로 거른다)
        return {"threads": [self._thread_row(self.threads[tid]) for tid in ids if tid in self.threads],
                "missing": [tid for tid in ids if tid not in self.threads]}

    def _wait(self, thread_id: str, params: Any) -> dict[str, Any]:
        """진짜의 `waitForThread` - 고른 run(없으면 가장 새것)이 끝났으면 바로, 아니면 시간이 다 된 뒤 `timedOut: true` 다(가짜는 기다리지 않는다).
        그 스레드의 run 이 아니면 404 `run_not_found`, run 이 없는 스레드는 곧바로 `idle` 이다."""
        self._int_param(params, "timeoutMs", WAIT_MS)
        thread = self._thread(thread_id)
        row = self._thread_row(thread)
        wanted = (params.get("runId") or "").strip() or None
        if wanted is not None:
            run = next((r for r in thread["runs"] if r["runId"] == wanted), None)
            if run is None:
                raise Refused(404, "run_not_found", f"Thread {thread_id} has no run {wanted}.")
        else:
            run = thread["runs"][-1] if thread["runs"] else None
        if run is None:
            return {"threadId": thread_id, "runId": None, "status": "idle", "timedOut": False, "pendingRequestCount": row["pendingRequestCount"]}
        return {"threadId": thread_id, "runId": run["runId"], "status": run["status"], "timedOut": run["status"] not in DONE,
                "pendingRequestCount": row["pendingRequestCount"]}

    def _settle(self, thread: dict[str, Any], run: dict[str, Any]) -> None:
        """도는 run 에 멈춤을 걸면 그 run 은 interrupted 로 끝나고 그 run 의 기다리는 요청은 취소된다(가짜는 바로 끝낸다)."""
        run.update(status="interrupted", completedAt=_now())
        for req in thread["requests"].values():
            if req["status"] == "pending" and req["runId"] == run["runId"]:
                req["status"] = "cancelled"

    def _interrupt(self, thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """`stop: true` 는 Stop 단추 - 도는 차례를 멈추고 대기열을 붙잡는다(줄 선 run 은 queued 로 남아 저절로 시작하지 않는다). 답은 멈춘 run 과
        `interrupt_requested`, 도는 것이 없으면 `no_active_run`. `stop` 에 `runId` 를 함께 주면 그 run 이 도는 차례일 때만 멈추고 아니면 409
        `thread_not_interruptible` 다. `stop` 없는 `runId` 는 그 run 만 - 끝난 run 은 그 끝 낱말, 그 스레드의 run 이 아니면 404 `run_not_found`,
        도는 run 이 아닌(줄 선) run 은 409 `thread_not_interruptible`. 둘 다 없으면 도는 차례다(계약 6a). 답에 `replayed` 칸은 없다."""
        stop = body.get("stop") is True
        kind = "thread.stop" if stop else "run.interrupt"
        seen = self._receipt(body, kind, thread_id)
        thread = self._thread(thread_id)
        if seen is not None:
            return dict(seen["answer"])
        if stop:
            active = self._active(thread)
            if body.get("runId") and (active is None or active["runId"] != body["runId"].strip()):
                raise Refused(409, "thread_not_interruptible", f"Run {body['runId']} is not the one running.")
            for run in thread["runs"]:
                if run["status"] == "queued":
                    run["held"] = True
            if active is None:
                answer = {"runId": None, "status": "no_active_run"}
            else:
                self._settle(thread, active)
                answer = {"runId": active["runId"], "status": "interrupt_requested"}
            return self._remember(body, kind, thread_id, answer)
        active = self._active(thread)
        if body.get("runId"):
            run = next((r for r in thread["runs"] if r["runId"] == body["runId"].strip()), None)
            if run is None:
                raise Refused(404, "run_not_found", f"Thread {thread_id} has no run {body['runId']}.")
            if run["status"] not in DONE and run is not active:
                raise Refused(409, "thread_not_interruptible", f"Run {run['runId']} is not the one running.")
        else:
            run = active
        if run is None:
            answer = {"runId": None, "status": "no_active_run"}
        elif run["status"] in DONE:
            answer = {"runId": run["runId"], "status": run["status"]}
        else:
            self._settle(thread, run)
            answer = {"runId": run["runId"], "status": "interrupt_requested"}
        return self._remember(body, kind, thread_id, answer)

    def _respond(self, thread_id: str, request_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """`runtime-request.respond` - 먼저 답한 쪽이 이긴다(409 `request_not_pending`). 승인은 결정만, 질문은 답만 받고, 한마디는 그것을 받는 승인의 거절에만
        붙는다(계약 6a). 다시 보내기는 그 요청의 지금 낱말이다."""
        seen = self._receipt(body, "runtime-request.respond", thread_id)
        thread = self._thread(thread_id)
        req = thread["requests"].get(request_id)
        if req is None:
            raise Refused(404, "request_not_found", f"Thread {thread_id} has no request {request_id}.")
        if seen is not None:
            return {"requestId": request_id, "status": req["status"]}
        if req["status"] != "pending":
            raise Refused(409, "request_not_pending", "This request is no longer waiting.")
        decision, answers, feedback = body.get("decision"), body.get("answers"), body.get("feedback")
        if req["answer"] == "none":
            raise Refused(409, "request_not_answerable", "This request can only be answered in the chat.")
        if req["answer"] == "approve" and (decision is None or answers is not None):
            raise _bad("An approval takes a decision and no answers.")
        if req["answer"] == "questions" and (answers is None or decision is not None):
            raise _bad("A question takes answers and no decision.")
        if feedback is not None and (decision != "decline" or not req.get("feedback") or not feedback.strip()):
            raise _bad("Feedback goes only with a decline, on an approval that takes it.")
        req.update(status="resolved", decision=decision, answers=answers, feedback=feedback)
        return self._remember(body, "runtime-request.respond", thread_id, {"requestId": request_id, "status": "resolved"})

    def _upload(self, request: httpx.Request) -> dict[str, Any]:
        """`POST /api/nabla/attachments` - multipart 의 파일 하나(필드 이름은 무엇이든). 엔진의 그림 꼴이면 10 MB 까지의 image, 아니면 1 바이트 ~ 50 MB 의
        file 이다. 파일이 없거나 여럿이면 400 `invalid_request`, 비었거나 너무 크면 400 `attachment_unusable` 이다."""
        kind = request.headers.get("content-type", "")
        found = re.search(r"boundary=\"?([^\";]+)\"?", kind)
        if not kind.startswith("multipart/form-data") or found is None:
            raise _bad("Send one file as multipart/form-data.")
        files = []
        for part in request.content.split(b"--" + found.group(1).encode("latin-1"))[1:]:
            if part.startswith(b"--"):
                break
            head, _, data = part.lstrip(b"\r\n").partition(b"\r\n\r\n")
            headers = head.decode("utf-8", "replace")
            name = re.search(r'filename="([^"]*)"', headers)
            if name is not None:
                mime = re.search(r"(?im)^content-type:\s*([^\r\n;]+)", headers)
                files.append((name.group(1), (mime.group(1).strip() if mime else "application/octet-stream"),
                              data[:-2] if data.endswith(b"\r\n") else data))
        if len(files) != 1:
            raise _bad("Send exactly one file.")
        name, mime, data = files[0]
        image = mime in IMAGE_TYPES
        if not name.strip() or len(name.strip()) > 255 or not data or len(data) > (IMAGE_MAX if image else FILE_MAX):
            raise Refused(400, "attachment_unusable", "The file is empty, too large or has no name.")
        return {"attachment": {"type": "image" if image else "file", "id": "att-" + uuid.uuid4().hex[:12], "name": name.strip(),
                               "mimeType": mime, "sizeBytes": len(data)}}

    # ── 시험의 손잡이 ───────────────────────────────────────────────────
    def finish(self, thread_id: str, text: str = "Done.", *, status: str = "completed", problem: Optional[str] = None) -> dict[str, Any]:
        """도는 run 을 끝낸다(마지막 어시스턴트 글 = `finalText`, 실패한 까닭 = `problem`). 붙잡히지 않은 대기열의 다음 run 이 있으면 문을 지나 시작한다. 실패는 대기열을 붙잡는다."""
        with self._lock:
            thread = self._thread(thread_id)
            run = self._active(thread)
            assert run is not None, "no running run to finish"
            self._item(thread, run_id=run["runId"], kind="assistant_message", text=text, by=("agent", "provider"))
            run.update(status=status, completedAt=_now(), finalText=text, problem=problem)
            if status == "failed":
                for waiting in thread["runs"]:
                    if waiting["status"] == "queued":
                        waiting["held"] = True
            nxt = next((r for r in thread["runs"] if r["status"] == "queued" and not r.get("held")), None)
            if nxt is not None:
                self._begin(thread, nxt)
            return run

    def ask(self, thread_id: str, *, kind: str = "command", detail: str = "npm test", title: str = "Run a command",
            answer: str = "approve", feedback: bool = True, questions: Optional[list[dict[str, Any]]] = None,
            member: Optional[dict[str, Any]] = None, app_name: Optional[str] = None) -> str:
        """도는 run 에 사람의 답을 기다리는 요청 하나를 세운다 - 그 요청 id. `feedback` 은 그 승인이 거절의 한마디를 받는가(엔진의 `supportsFeedback`)다.
        `detail` 은 엔진처럼 2,000자에서 자른다. `member` 는 그 대화가 일을 맡긴 에이전트가 물을 때만, `app_name` 은 앱이나 도구를 쓰려 할 때만 있다."""
        with self._lock:
            thread = self._thread(thread_id)
            run = self._active(thread)
            assert run is not None, "no running run to ask from"
            request_id = "req-" + uuid.uuid4().hex[:12]
            thread["requests"][request_id] = {"requestId": request_id, "runId": run["runId"], "kind": kind, "status": "pending", "title": title,
                                              "detail": detail[:DETAIL_LIMIT], "createdAt": _now(), "answer": answer, "feedback": feedback,
                                              "questions": questions or [], **({"member": member} if member else {}),
                                              **({"appName": app_name} if app_name else {})}
            return request_id

    def lose_answer(self, thread_id: str, request_id: str) -> None:
        """엔진은 답을 받았지만 에이전트에게 전하지 못했다 - 다시 묻지 않고 그 요청을 `undelivered` 로 보인다(계약 6a)."""
        with self._lock:
            self._thread(thread_id)["requests"][request_id].update(status="undelivered", answer="none", questions=[])

    def continuation(self, thread_id: str, *, created_by: str = "agent", source: str = "server") -> dict[str, Any]:
        """엔진의 이어가기(재시작 · 이어 깨우기) - Nabla 의 메시지가 아닌 새 메시지로 run 하나가 문을 지난다."""
        with self._lock:
            thread = self._thread(thread_id)
            return self._start_run(thread, {"messageId": str(uuid.uuid4()), "text": "Continue.", "createdBy": created_by, "creationSource": source})[0]

    def answered_first(self, thread_id: str) -> dict[str, Any]:
        """맡긴 일이 승인을 기다린다는 알림이 도는 차례 뒤에 줄을 섰는데 사람이 먼저 답했다 - 엔진은 그 run 을 시작하지 않고 걷는다."""
        with self._lock:
            run = self._start_run(self._thread(thread_id), {"messageId": str(uuid.uuid4()), "text": "Your agent asks.", "createdBy": "agent",
                                                            "creationSource": "server"}, queued=True)[0]
            run.update(status="cancelled", completedAt=_now())
            return run

    def inject(self, thread_id: str, text: str = "Do this too.", *, created_by: str = "agent", source: str = "mcp", queued: bool = False,
               message_id: Optional[str] = None) -> dict[str, Any]:
        """다른 에이전트가 MCP 도구(`engine_thread_send`)로 넣은 말 - 그 run 이 문을 지난다. `queued` 면 도는 차례 뒤에 줄을 선다."""
        with self._lock:
            thread = self._thread(thread_id)
            return self._start_run(thread, {"messageId": message_id or str(uuid.uuid4()), "text": text, "createdBy": created_by, "creationSource": source}, queued=queued)[0]

    def switch_model(self, thread_id: str, model: str) -> dict[str, Any]:
        with self._lock:
            thread = self._thread(thread_id)
            thread["model"] = model
            return self._admit(thread, "model.switch", self._active(thread), None)

    @staticmethod
    def _norm(path: Optional[str]) -> str:
        return (path or "").replace("\\", "/").rstrip("/")

    def _shell(self, thread: dict[str, Any]) -> dict[str, Any]:
        """E4 의 `ThreadShellRow` - 글 없는 한 줄(계약 6a 「A project folder's threads」)."""
        row = self._thread_row(thread)
        project = thread.get("projectPath") or thread["workspacePath"] or ""
        last = max([t for t in [thread.get("createdAt"), *(r.get("startedAt") for r in thread["runs"]), *(r.get("completedAt") for r in thread["runs"])] if t]
                   or [thread.get("createdAt") or thread["updatedAt"]])
        return {**{key: thread[key] for key in ("profile_icon", "profile_color", "profile_head") if key in thread},
                "threadId": thread["threadId"], "projectId": thread["projectId"], "title": thread["title"],
                "workspacePath": (thread["workspacePath"] or "").replace("/", "\\") if self.windows_paths else thread["workspacePath"],
                "projectPath": project.replace("/", "\\") if self.windows_paths else project,
                "instanceId": thread["instanceId"], "driver": thread["driver"], "agentId": thread["agentId"], "model": thread["model"],
                "status": row["status"], "latestRunId": row["latestRunId"], "activeRunId": row["activeRunId"],
                "pendingRequest": row["pendingRequestCount"] > 0, "archived": thread["archived"], "createdBy": thread["createdBy"],
                "creationSource": thread["creationSource"], "createdAt": thread.get("createdAt") or thread["updatedAt"], "lastActivityAt": last}

    def _belongs(self, thread, roots):
        path = self._norm(thread["workspacePath"] or "")
        return not thread.get("subagent") and any(path == self._norm(r) or path.startswith(self._norm(r) + "/") for r in roots)

    def _folder(self, params: Any) -> dict[str, Any]:
        """`GET /api/nabla/threads?workspaceRoot=` - 그 폴더(와 그 아래 worktree)의 스레드. UNC · 상대 경로는 400, 모르는 폴더는 빈 두 목록이다."""
        root = (params.get("workspaceRoot") or "").strip()
        limit = self._int_param(params, "limit", (1, 200, 100))
        if not root or root.startswith(("\\\\", "//")) or not (os.path.isabs(root) or re.match(r"^[A-Za-z]:[\/]", root)):
            raise _bad("workspaceRoot must be an absolute POSIX or drive path.")
        self.folder_reads.append(root)
        mine = [t for t in self.threads.values() if self._belongs(t, [root])]
        order = lambda rows: sorted(rows, key=lambda r: (r["lastActivityAt"], r["threadId"]), reverse=True)  # noqa: E731
        active = order([self._shell(t) for t in mine if not t["archived"]])
        archived = order([self._shell(t) for t in mine if t["archived"]])
        return {"workspaceRoot": root, "projectId": mine[0]["projectId"] if mine else None, "threads": active[:limit],
                "archivedThreads": archived[:limit], "truncated": len(active) > limit or len(archived) > limit}

    def _archive(self, thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """`POST …/archive` - 같은 명령은 되풀이(`replayed`), 이미 그 상태면 `replayed: false` 로 바로 답한다."""
        if not isinstance(body["archived"], bool):
            raise _bad("archived must be a boolean.")
        kind = "thread.archive" if body["archived"] else "thread.unarchive"
        seen = self._receipt(body, kind, thread_id)
        thread = self._thread(thread_id)
        if seen is not None:
            return {**seen["answer"], "replayed": True}
        if thread["archived"] == body["archived"]:
            return {"threadId": thread_id, "archived": thread["archived"], "replayed": False}
        if body["archived"] and self._active(thread) is not None:
            self.archived_while_running.append(thread_id)
        thread["archived"] = body["archived"]
        return self._remember(body, kind, thread_id, {"threadId": thread_id, "archived": thread["archived"], "replayed": False})

    def _settle_thread(self, thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """`POST …/settle` - 쉬는 대화만 치운다. 사람이 쓰는 대화 · 이미 치운 대화 · 보관된 대화는 그대로 두고 `settled: false` 다."""
        seen = self._receipt(body, "thread.settle", thread_id)
        thread = self._thread(thread_id)
        if seen is not None:
            return {**seen["answer"], "replayed": True}
        if self.settle_fail is not None:
            raise self.settle_fail
        busy = any(run["status"] in (*ACTIVE, "queued") for run in thread["runs"])
        waiting = any(req["status"] == "pending" for req in thread["requests"].values())
        if thread["archived"] or thread.get("settled") or thread.get("pinned") or thread.get("snoozed") or busy or waiting:
            return {"threadId": thread_id, "settled": False, "replayed": False}
        thread["settled"] = True
        return self._remember(body, "thread.settle", thread_id, {"threadId": thread_id, "settled": True, "replayed": False})

    def web_thread(self, folder: str, title: str = "Fix the login redirect", *, driver: str = "claudeAgent", running: bool = False,
                   waiting: bool = False, archived: bool = False, created_at: Optional[str] = None, runtime_mode: str = "approval-required",
                   agent_id: Optional[str] = None) -> str:
        """사람이 엔진 화면(composer)에서 연 스레드 - Nabla 의 기록이 없다. `running` 이면 도는 run 하나, `waiting` 이면 기다리는 요청 하나를 단다."""
        with self._lock:
            thread_id = str(uuid.uuid4())
            thread = {"threadId": thread_id, "projectId": "project-" + uuid.uuid5(uuid.NAMESPACE_URL, folder).hex[:12], "title": title,
                      "workspacePath": folder, "projectPath": folder,
                      "instanceId": chat_engine.instance_id(agent_id) if agent_id else driver, "driver": driver,
                      "agentId": agent_id, "model": MODELS[driver][0], "runtimeMode": runtime_mode, "interactionMode": "default",
                      "createdBy": "user", "creationSource": "web", "sender": None, "archived": archived, "updatedAt": created_at or _now(), "createdAt": created_at or _now(), "runs": [], "items": [],
                      "requests": {}, "workspaceStrategy": "root"}
            self.threads[thread_id] = thread
            if running or waiting:
                run = {"runId": f"run:thread:{thread_id}:ordinal:1", "ordinal": 1, "status": "running", "userMessageId": str(uuid.uuid4()),
                       "startedAt": _now(), "completedAt": None, "finalText": None, "finalTextTruncated": False, "signal": None, "held": False}
                thread["runs"].append(run)
                if waiting:
                    self.ask(thread_id)
            return thread_id

    def archive(self, thread_id: str) -> None:
        """사람이 엔진 화면에서 그 스레드를 보관했다 - 보내기는 409 `thread_archived` 다."""
        with self._lock:
            self._thread(thread_id)["archived"] = True

    def forget(self, thread_id: str) -> None:
        with self._lock:
            self.threads.pop(thread_id, None)

    def words(self, thread_id: str) -> list[str]:
        """그 스레드의 대화에 들어간 사람 · 에이전트의 말(엔진이 받은 순서)."""
        with self._lock:
            return [item["text"] for item in self._thread(thread_id)["items"] if item["type"] == "user_message"]

    def last_admission(self) -> dict[str, Any]:
        with self._lock:
            return self.admissions[-1]


def nabla_door(conn_id: str = chat_engine.CONNECTION_ID) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """가짜 엔진의 `admit` 자리에 끼우는 Nabla 의 비용 문(`spend_chat_engine.admit`) - 엔진이 Nabla 를 부르는 것과 같은 판정 · 같은 감사 줄이다."""
    from backend import spend_chat_engine

    def door(request: dict[str, Any]) -> dict[str, Any]:
        return spend_chat_engine.admit({"id": conn_id, "kind": "local"}, request)

    return door


# ── 데스크톱 관리 모드(D659) ───────────────────────────────────────────────────
MANAGED_ORIGIN = "http://127.0.0.1:47222"                           # 시험판의 기준 엔진 포트 - 가짜가 받으므로 아무것도 묶지 않는다
MANAGED_INSTANCE = "0f4b6d2e-7a1c-4e5b-9c3d-2a8f6e1b7d40"


def managed_engine(monkeypatch, fake: FakeEngine, *, state: str = "running", alive: bool = True) -> None:
    """데스크톱 앱의 백엔드가 감독하는 엔진(관리 모드, D659)을 흉내 낸다 - 감독의 상태(`chat_engine_supervisor.view` · `engine_alive`)만 갈음하고 그 엔진의
    자리에는 이 가짜가 답한다(건강이 감독이 준 instance 를 말한다). 진짜 감독과 그 엔진 프로세스는 `tests/surface/test_chat_engine_supervisor.py` 가 잰다."""
    from backend import chat_engine_supervisor

    running = state == "running"
    view = {"state": state, "code": None, "message": None, "hint": None, "origin": MANAGED_ORIGIN if running else None,
            "port": 47222 if running else None, "instance": MANAGED_INSTANCE if running else None, "version": "0.1.10-test", "log": None}
    monkeypatch.setattr(chat_engine_supervisor, "view", lambda: dict(view))
    monkeypatch.setattr(chat_engine_supervisor, "engine_alive", lambda: running and alive)
    # 프로세스는 준비 여부와 무관하다(끝내기 앞의 물음 · 비용 문이 허락한 차례의 묶음, D659 7) - 시험의 엔진은 늘 같은 instance 의 한 프로세스다
    monkeypatch.setattr(chat_engine_supervisor, "engine_process_alive", lambda: alive)
    monkeypatch.setattr(chat_engine_supervisor, "engine_process_instance", lambda: MANAGED_INSTANCE if alive else None)
    fake.instance = MANAGED_INSTANCE


# ── 세계 ────────────────────────────────────────────────────────────────────
TASK_CONN = "task-conn"


def engine_world(tmp_path, monkeypatch, **fake: Any):
    """채팅 엔진 시험의 세계(`_chat_engine_world.world`) 위에 `nabla engine setup` 을 마치고 그 embed 비밀을 아는 가짜 엔진을 끼운다 - (데이터 뿌리, 가짜)."""
    from _chat_engine_world import world

    root = world(tmp_path, monkeypatch)
    chat_engine.setup()
    return root, FakeEngine(chat_engine.read_embed_secret(), **fake).install(monkeypatch)


def task_connection(root, *, agents: tuple = ("claude",), max_permission: str = "edits", conn_id: str = TASK_CONN) -> dict[str, Any]:
    """Task 를 맡기는 local 연결 하나 - 작업 폴더 뿌리 `work`(데이터 뿌리 옆의 임시 폴더, 안에 `repo`)를 허락한다."""
    from backend import tasks

    folder = root.parent / "work"
    (folder / "repo").mkdir(parents=True, exist_ok=True)
    return tasks.put_connection(conn_id, {"kind": "local", "service": "claude",
                                          "allow": {"agents": list(agents), "max_permission": max_permission, "workspace_roots": [str(folder)]}})


def engine_runner(agent: str = "claude", *, permission: str = "edits", model: Optional[str] = "claude-sonnet-5-5",
                  instance_id: Optional[str] = None) -> dict[str, Any]:
    """엔진 자리 Task 의 `runner` - 요청 때 `task_threads.placement` 가 적는 꼴 그대로다(승인 카드가 보이는 담당 · instance · 모델 · 모드). 기본 에이전트는 기본 instance,
    특화 에이전트는 `nabla-<id>` 다."""
    from backend import chat_engine, engine_threads

    mode, interaction = engine_threads.modes_for(permission)
    basic = chat_engine.find(agent) is None
    return {"kind": "engine", "reason": None,
            "target": {"kind": "basic" if basic else "specialized", "agent_id": None if basic else agent, "roster_agent": agent,
                       "driver": "claudeAgent", "name": agent},
            "instance_id": instance_id or ("claudeAgent" if basic else chat_engine.instance_id(agent)), "model": model, "effort": None,
            "permission": permission, "runtime_mode": mode, "interaction_mode": interaction, "workspace_strategy": "root"}


def delegated_task(root, *, agent: str = "claude", permission: str = "edits", status: str = "running", conn_id: str = TASK_CONN,
                   request_id: Optional[str] = None, runner: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """그 연결이 맡긴 에이전트 Task 하나(`work/repo` 에서) - 상태는 `status` 로 바로 적는다(시작 승인 길은 Task 시험의 몫이다). `runner` 를 주면 그 실행 자리를 적는다
    (엔진 스레드의 호출자가 되는 Task 는 엔진 자리다 - `engine_runner`)."""
    from backend import tasks

    conn = tasks.get_connection(conn_id) or task_connection(root, agents=(agent,), conn_id=conn_id)
    draft = tasks.parse_create({"connection": conn_id, "request_id": request_id or ("r-" + uuid.uuid4().hex[:12]), "agent_id": agent,
                                "task": "Fix the login redirect", "permission": permission, "workspace": "work/repo"})
    task = tasks._new_task(conn, draft)
    task["workspace"] = tasks.resolve_workspace(conn, task.get("workspace_ref"))
    if runner is not None:
        task["runner"] = runner
    stored, _ = tasks._insert(task)
    if status != stored["status"]:
        tasks._patch(stored["id"], lambda cur: cur.update(status=status))
    return tasks.read_task(stored["id"])


def write_record(*, caller_kind: str = "task", caller_key: Optional[str] = None, sender: str = "nabla", messages: int = 1,
                 target: Optional[dict[str, Any]] = None, thread_id: Optional[str] = None, at: Optional[str] = None,
                 run_ids: bool = False) -> dict[str, Any]:
    """Nabla 의 스레드 기록 하나를 바로 적는다(엔진을 부르지 않는다) - 걸음마다 메시지 id 가 있다. 비용 문의 판정표 · 감시자 시험이 쓴다. `at` 은 걸음 · 만든
    시각(기본은 지금), `run_ids` 는 걸음마다 run id 를 채운 판(엔진이 이미 답한 기록)이다."""
    from backend import engine_threads

    thread_id = thread_id or engine_threads.new_id()
    key = caller_key or thread_id
    stamp = at or engine_threads._now()
    rows = [{"step": number, "command_id": engine_threads.command_id(caller_kind, key, number, thread_id), "message_id": engine_threads.new_id(),
             "kind": "create" if number == 1 else "message", "at": stamp, "caller": key, "sender": sender,
             "run_id": f"run:thread:{thread_id}:ordinal:{number}" if run_ids else None}
            for number in range(1, messages + 1)]
    record = {"schema": engine_threads.SCHEMA, "thread_id": thread_id, "caller": {"kind": caller_kind, "key": key, "label": "test"},
              "sender": sender, "target": target or {"instance_id": "claudeAgent", "agent_id": None, "roster_agent": "claude", "driver": "claudeAgent"},
              "workspace": {"path": None, "alias": None, "strategy": "root", "scratch": True}, "title": "test",
              "runtime_mode": "approval-required", "interaction_mode": "default", "created_at": stamp, "dispatches": rows, "closed_at": None}
    with engine_threads._lock():
        engine_threads._write(record)
    return record
