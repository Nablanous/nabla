"""채팅 TUI 시험의 가짜 — 순서가 정해진 HTTP 응답(`backend/tui/service.py` 가 부르는 클라이언트와 같은 메서드)과, Nabla 의 엔진 주인 라우트
(`/api/engine/threads*` · `/api/engine/targets` · `/api/engine/design/plans*`)를 흉내 내는 메모리 대화(`FakeThreads`).

`FakeThreads` 는 주인 라우트의 꼴(`backend/engine_threads_api.py` 가 내는 것 - 엔진의 `ThreadView` 에 Nabla 의 기록 한 줄 `nabla`)로 답한다. 엔진 쪽 일(답이 흘러
들어오기 · 차례가 끝나기 · 사람을 기다리는 요청 · Del 의 계획)은 시험이 손잡이(`stream` · `finish` · `ask` · `resolve` · `plan`)로 꾸민다 - TUI 의 워커가 묻는
사이에 바꾸므로 잠금 하나 아래에서 읽고 쓴다. 진짜 앱과 진짜 엔진 가짜(`tests/_engine_fake.py`)를 잇는 끝에서 끝까지 시험은 `test_cli_chat.py` 에 따로 있다.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional, Union
from urllib.parse import parse_qs, unquote, urlsplit

from backend import cli_api

Answer = Union[Any, Callable[[Any], Any], BaseException]
#: 처리기가 그 요청을 모른다 - 다음 처리기에 넘긴다
UNHANDLED = object()


class FakeClient:
    """(메서드, 경로) → 응답 목록. 같은 요청이 여러 번 오면 목록을 앞에서부터 쓴다(마지막 것은 계속 쓴다). 목록에 없는 요청은 처리기(`handlers`)에 차례로
    묻는다 - 처리기는 `(메서드, 경로, 몸)` 을 받아 답하거나 `UNHANDLED` 를 돌려준다."""

    base = "http://fake:8000"

    def __init__(self, routes: dict[tuple[str, str], list[Answer]] | None = None, *, offline: bool = False,
                 handlers: tuple[Callable[[str, str, Any], Any], ...] = ()):
        self.routes = {k: list(v) for k, v in (routes or {}).items()}
        self.calls: list[tuple[str, str, Any]] = []
        self.offline = offline
        self.handlers = list(handlers)
        self._lock = threading.Lock()

    def _answer(self, method: str, path: str, body: Any) -> Any:
        with self._lock:
            self.calls.append((method, path, body))
        if self.offline:
            raise cli_api.ServerUnavailable(f"Nabla server is not reachable at {self.base}")
        key = (method, path)
        if key not in self.routes:
            if key == ("GET", "/health"):
                return {"ok": True}
            for handler in self.handlers:
                got = handler(method, path, body)
                if got is not UNHANDLED:
                    return got
            raise AssertionError(f"unexpected request {method} {path}")
        seq = self.routes[key]
        ans = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(ans, BaseException):
            raise ans
        return ans(body) if callable(ans) else ans

    def get(self, path: str) -> Any:
        return self._answer("GET", path, None)

    def post(self, path: str, body: Any = None) -> Any:
        return self._answer("POST", path, body)

    def put(self, path: str, body: Any) -> Any:
        return self._answer("PUT", path, body)

    def delete(self, path: str) -> Any:
        return self._answer("DELETE", path, None)

    def bodies(self, method: str, path: str) -> list[Any]:
        return [b for m, p, b in self.calls if m == method and p == path]

    def paths(self, method: str, prefix: str) -> list[str]:
        return [p for m, p, _ in self.calls if m == method and p.startswith(prefix)]


# ── 엔진 주인 라우트의 가짜 ────────────────────────────────────────────────────
DONE = ("completed", "failed", "rolled_back", "interrupted", "cancelled")
THREAD_PREFIX = "/api/engine/threads/"
#: 기본 상대 목록 - Del · 특화 에이전트 하나 · 기본 Claude Code · 엔진에서 돌 수 없는 기본 에이전트 하나(`GET /api/engine/targets` 의 꼴)
TARGETS = [
    {"id": "del", "kind": "assistant", "name": "Del", "agentId": "del", "rosterAgent": None, "driver": "claudeAgent", "model": "claude-sonnet-5-5",
     "effort": None, "runtimeModeCeiling": "approval-required", "refusal": None, "instanceId": "nabla-del", "available": True},
    {"id": "reviewer", "kind": "specialized", "name": "Reviewer", "agentId": "reviewer", "rosterAgent": "reviewer", "driver": "claudeAgent",
     "model": "claude-opus-5-5", "effort": "high", "runtimeModeCeiling": "auto-accept-edits", "refusal": None, "instanceId": "nabla-reviewer",
     "available": True},
    {"id": "claude", "kind": "basic", "name": "Claude Code", "agentId": None, "rosterAgent": "claude", "driver": "claudeAgent",
     "model": "claude-sonnet-5-5", "effort": None, "runtimeModeCeiling": None, "refusal": None, "instanceId": "claudeAgent", "available": True},
    {"id": "kimi", "kind": "basic", "name": "Kimi", "agentId": None, "rosterAgent": "kimi", "driver": None, "model": None, "effort": None,
     "runtimeModeCeiling": None, "refusal": {"code": "unsupported_base", "message": "The chat engine runs Claude Code and Codex, and this agent runs on another CLI."},
     "instanceId": None, "available": False},
]


class FakeThreads:
    """Nabla 의 엔진 주인 라우트 - 메모리 대화들. `client()` 가 이것을 처리기로 끼운 `FakeClient` 를 준다."""

    def __init__(self, targets: Optional[list[dict[str, Any]]] = None, *, status: Optional[dict[str, Any]] = None):
        self.targets = [dict(t) for t in (targets if targets is not None else TARGETS)]
        self.status = status if status is not None else {"configured": True, "reachable": True, "problems": []}
        self.targets_error: Optional[BaseException] = None
        self.threads: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.plans: list[dict[str, Any]] = []
        self.created: list[dict[str, Any]] = []
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.stops: list[tuple[str, dict[str, Any]]] = []
        self.answers: list[tuple[str, str, dict[str, Any]]] = []
        self.decisions: list[tuple[str, str, dict[str, Any]]] = []
        self.refuse: dict[str, BaseException] = {}          # "create" · "send" · "answer" · "approve" · "reject" → 그 쓰기를 거절한다
        self.reply: Optional[Callable[[str], str]] = None    # 있으면 보낸 말에 곧바로 답하고 차례를 끝낸다(첫 읽기에 끝나 있다)
        self._lock = threading.RLock()

    def client(self, routes: dict[tuple[str, str], list[Answer]] | None = None, **kw: Any) -> FakeClient:
        return FakeClient(routes, handlers=(self.handle,), **kw)

    # ── 시험의 손잡이 ───────────────────────────────────────────────────
    def thread(self, index: int = -1) -> dict[str, Any]:
        with self._lock:
            return self.threads[self.order[index]]

    def last_id(self) -> Optional[str]:
        with self._lock:
            return self.order[-1] if self.order else None

    def active(self, thread_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            return next((r for r in reversed(self.threads[thread_id]["runs"]) if r["status"] not in DONE), None)

    def stream(self, thread_id: str, text: str, *, kind: str = "assistant_message") -> None:
        """도는 차례에 아직 끝나지 않은 항목(흘러 들어오는 답 · 생각)을 세우거나 그 글을 바꾼다."""
        with self._lock:
            thread, run = self.threads[thread_id], self.active(thread_id)
            assert run is not None, "no running run"
            run["status"] = "running"
            live = next((i for i in thread["items"] if i["runId"] == run["runId"] and i["type"] == kind and i["status"] == "running"), None)
            if live is None:
                self._item(thread, run["runId"], kind, text, "running")
            else:
                live["text"] = text

    def finish(self, thread_id: str, text: str = "Done.", *, status: str = "completed") -> dict[str, Any]:
        """도는 차례를 끝낸다 - 흐르던 답은 그 글로 끝나고, 없으면 새 답 항목이 선다. 그 차례의 기다리는 요청은 걷힌다."""
        with self._lock:
            thread, run = self.threads[thread_id], self.active(thread_id)
            assert run is not None, "no running run to finish"
            for item in thread["items"]:
                if item["runId"] == run["runId"] and item["status"] == "running":
                    item["status"] = "completed"
                    if item["type"] == "assistant_message" and text:
                        item["text"] = text
            if text and not any(i["runId"] == run["runId"] and i["type"] == "assistant_message" for i in thread["items"]):
                self._item(thread, run["runId"], "assistant_message", text, "completed")
            run.update(status=status, finalText=text or None)
            for req in thread["requests"]:
                if req["runId"] == run["runId"] and req["status"] == "pending":
                    req["status"] = "cancelled"
            nxt = next((r for r in thread["runs"] if r["status"] == "queued"), None)
            if nxt is not None:
                nxt["status"] = "running"
            return run

    def ask(self, thread_id: str, *, title: str = "Run a command", detail: str = "npm test", kind: str = "command",
            answer: str = "approve") -> str:
        with self._lock:
            run = self.active(thread_id)
            assert run is not None, "no running run to ask from"
            rid = f"req-{len(self.threads[thread_id]['requests']) + 1}"
            self.threads[thread_id]["requests"].append({"requestId": rid, "runId": run["runId"], "kind": kind, "status": "pending", "title": title,
                                                        "detail": detail, "createdAt": "2026-11-18T01:02:03Z", "answer": answer})
            run["status"] = "waiting"
            return rid

    def resolve(self, thread_id: str, request_id: str) -> None:
        """그 요청에 엔진 화면에서 먼저 답했다."""
        with self._lock:
            req = next(r for r in self.threads[thread_id]["requests"] if r["requestId"] == request_id)
            req["status"] = "resolved"
            run = self.active(thread_id)
            if run is not None and run["status"] == "waiting":
                run["status"] = "running"

    def plan(self, thread_id: str, plan: dict[str, Any], *, revision: int = 1, plan_hash: str = "h" * 64) -> dict[str, Any]:
        """Del 이 그 대화에서 `request_plan_approval` 로 계획을 올렸다(엔진의 계획 길의 한 줄)."""
        with self._lock:
            row = {"threadId": thread_id, "chatId": "engine:" + thread_id, "stage": "plan_review", "revision": revision, "planHash": plan_hash,
                   "plan": plan, "plannedAt": "2026-11-18T01:02:03Z", "updatedAt": "2026-11-18T01:02:03Z", "approved": False}
            self.plans = [p for p in self.plans if p["threadId"] != thread_id] + [row]
            return row

    # ── 라우트 ──────────────────────────────────────────────────────────
    def handle(self, method: str, path: str, body: Any) -> Any:
        with self._lock:
            return self._route(method, path, body)

    def _route(self, method: str, path: str, body: Any) -> Any:
        url = urlsplit(path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        route = url.path
        if (method, route) == ("GET", "/api/engine/status"):
            return dict(self.status)
        if (method, route) == ("GET", "/api/engine/targets"):
            if self.targets_error is not None:
                raise self.targets_error
            return {"targets": [dict(t) for t in self.targets]}
        if (method, route) == ("GET", "/api/engine/threads"):
            rows = [self._summary(self.threads[tid]) for tid in reversed(self.order)]
            return {"threads": [r for r in rows if query.get("caller") in (None, r["caller"]["kind"])]}
        if (method, route) == ("POST", "/api/engine/threads"):
            return self._create(body)
        if (method, route) == ("GET", "/api/engine/design/plans"):
            return {"plans": [dict(p) for p in self.plans]}
        if method == "POST" and route.startswith("/api/engine/design/plans/"):
            thread_id, _, verb = route[len("/api/engine/design/plans/"):].partition("/")
            return self._decide(unquote(thread_id), verb, body)
        if route.startswith(THREAD_PREFIX):
            thread_id, _, tail = route[len(THREAD_PREFIX):].partition("/")
            thread_id = unquote(thread_id)
            if thread_id not in self.threads:
                raise cli_api.ApiError(404, "Nabla did not start this conversation.")
            if method == "GET" and not tail:
                return self._view(thread_id, query)
            if method == "POST" and tail == "messages":
                return self._send(thread_id, body)
            if method == "POST" and tail == "stop":
                return self._stop(thread_id, body)
            if method == "POST" and tail.startswith("requests/"):
                return self._answer(thread_id, unquote(tail[len("requests/"):]), body)
        return UNHANDLED

    def _item(self, thread: dict[str, Any], run_id: Optional[str], kind: str, text: str, status: str = "completed",
              message_id: Optional[str] = None) -> dict[str, Any]:
        item = {"position": len(thread["items"]), "runId": run_id, "messageId": message_id or f"m-{len(thread['items'])}", "type": kind,
                "createdBy": "user" if kind == "user_message" else "agent", "creationSource": "server" if kind == "user_message" else "provider",
                "status": status, "text": text, "textTruncated": False}
        thread["items"].append(item)
        return item

    def _start_run(self, thread: dict[str, Any], text: str) -> dict[str, Any]:
        busy = any(r["status"] not in DONE for r in thread["runs"])
        ordinal = len(thread["runs"]) + 1
        run = {"runId": f"run:thread:{thread['threadId']}:ordinal:{ordinal}", "ordinal": ordinal, "status": "queued" if busy else "preparing",
               "userMessageId": f"msg-{ordinal}", "startedAt": "2026-11-18T01:02:03Z", "completedAt": None, "finalText": None,
               "finalTextTruncated": False}
        thread["runs"].append(run)
        self._item(thread, run["runId"], "user_message", text, message_id=run["userMessageId"])
        if self.reply is not None and not busy:
            answer = self.reply(text)
            self._item(thread, run["runId"], "assistant_message", answer)
            run.update(status="completed", finalText=answer)
        return run

    def _target(self, agent: Any) -> dict[str, Any]:
        found = next((t for t in self.targets if t["id"] == agent), None)
        if found is None:
            raise cli_api.ApiError(404, "Nabla has no agent with this id.")
        if found.get("refusal"):
            raise cli_api.ApiError(409, found["refusal"]["message"])
        return found

    def _create(self, body: Any) -> dict[str, Any]:
        assert isinstance(body, dict) and set(body) <= {"agent", "workspace", "title", "permission", "model", "effort", "text", "requestKey"}, body
        self.created.append(body)
        if "create" in self.refuse:
            raise self.refuse["create"]
        target = self._target(body.get("agent"))
        thread_id = f"{len(self.order) + 1:08x}-0000-4000-8000-000000000000"
        text = body.get("text") or ""
        title = (body.get("title") or text.strip().split("\n", 1)[0][:80] or "Terminal chat")
        permission = body.get("permission") or "research"
        mode = {"plan": "approval-required", "research": "approval-required", "edits": "auto-accept-edits", "full": "full-access"}[permission]
        workspace = body.get("workspace") or {}
        thread = {"threadId": thread_id, "title": title, "agent": target, "model": body.get("model") or target.get("model"), "runtimeMode": mode,
                  "interactionMode": "plan" if permission == "plan" else "default", "workspace": workspace, "runs": [], "items": [], "requests": []}
        self.threads[thread_id] = thread
        self.order.append(thread_id)
        run = self._start_run(thread, text)
        return {"threadId": thread_id, "projectId": "project-1", "instanceId": target.get("instanceId"), "model": thread["model"],
                "runtimeMode": mode, "interactionMode": thread["interactionMode"], "runId": run["runId"], "status": "preparing",
                "replayed": False, "messageId": run["userMessageId"], "thread": self._summary(thread)}

    def _send(self, thread_id: str, body: Any) -> dict[str, Any]:
        assert isinstance(body, dict) and set(body) <= {"text", "mode", "requestKey"}, body
        self.sent.append((thread_id, body))
        if "send" in self.refuse:
            raise self.refuse["send"]
        run = self._start_run(self.threads[thread_id], body["text"])
        return {"messageId": run["userMessageId"], "runId": run["runId"], "status": run["status"],
                "delivery": "queued" if run["status"] == "queued" else "started", "replayed": False}

    def _stop(self, thread_id: str, body: Any) -> dict[str, Any]:
        self.stops.append((thread_id, body or {}))
        run = self.active(thread_id)
        if run is None:
            return {"runId": None, "status": "no_active_run"}
        run["status"] = "interrupted"
        for item in self.threads[thread_id]["items"]:
            if item["runId"] == run["runId"] and item["status"] == "running":
                item["status"] = "interrupted"
        return {"runId": run["runId"], "status": "interrupt_requested"}

    def _answer(self, thread_id: str, request_id: str, body: Any) -> dict[str, Any]:
        self.answers.append((thread_id, request_id, body))
        if "answer" in self.refuse:
            raise self.refuse["answer"]
        req = next((r for r in self.threads[thread_id]["requests"] if r["requestId"] == request_id), None)
        if req is None:
            raise cli_api.ApiError(404, "There is no such request.")
        if req["status"] != "pending":
            raise cli_api.ApiError(409, "This request is no longer waiting.")
        req["status"] = "resolved"
        run = self.active(thread_id)
        if run is not None and run["status"] == "waiting":
            run["status"] = "running"
        return {"requestId": request_id, "status": "resolved"}

    def _decide(self, thread_id: str, verb: str, body: Any) -> dict[str, Any]:
        self.decisions.append((thread_id, verb, body))
        if verb in self.refuse:
            raise self.refuse[verb]
        row = next((p for p in self.plans if p["threadId"] == thread_id), None)
        if row is None or body != {"revision": row["revision"], "planHash": row["planHash"]}:
            raise cli_api.ApiError(409, "Review the current plan before deciding.")
        self.plans.remove(row)
        return {**row, "stage": "approved" if verb == "approve" else "discovery", "approved": verb == "approve"}

    def _summary(self, thread: dict[str, Any]) -> dict[str, Any]:
        target = thread["agent"]
        runs = thread["runs"]
        active = next((r for r in reversed(runs) if r["status"] not in DONE), None)
        workspace = thread["workspace"]
        return {"threadId": thread["threadId"], "caller": {"kind": "tui", "key": thread["threadId"], "label": thread["title"]}, "sender": "person",
                "target": {"instanceId": target.get("instanceId"), "agentId": target.get("agentId"), "rosterAgent": target.get("rosterAgent"),
                           "driver": target.get("driver"), "name": target.get("name")},
                "workspace": {"path": workspace.get("path"), "alias": None, "strategy": "root", "scratch": workspace.get("scratch") is True},
                "title": thread["title"], "runtimeMode": thread["runtimeMode"], "interactionMode": thread["interactionMode"],
                "createdAt": "2026-11-18T01:02:03Z", "lastActivityAt": "2026-11-18T01:02:03Z", "closedAt": None, "closedReason": None,
                "steps": len(runs), "latestRunId": runs[-1]["runId"] if runs else None,
                "engine": {"status": self._word(thread), "latestRunId": runs[-1]["runId"] if runs else None,
                           "activeRunId": active["runId"] if active else None,
                           "pendingRequestCount": sum(1 for r in thread["requests"] if r["status"] == "pending")}}

    def _word(self, thread: dict[str, Any]) -> str:
        if any(r["status"] == "pending" for r in thread["requests"]):
            return "waiting"
        active = next((r for r in reversed(thread["runs"]) if r["status"] not in DONE), None)
        if active is not None:
            return active["status"]
        return thread["runs"][-1]["status"] if thread["runs"] else "idle"

    def _view(self, thread_id: str, query: dict[str, str]) -> dict[str, Any]:
        thread = self.threads[thread_id]
        after = int(query.get("afterPosition", "-1"))
        limit = int(query.get("limit", "50"))
        later = [dict(i) for i in thread["items"] if i["position"] > after]
        items = later[:limit]
        runs = thread["runs"]
        active = next((r for r in reversed(runs) if r["status"] not in DONE), None)
        head = {"threadId": thread_id, "projectId": "project-1", "title": thread["title"], "workspacePath": thread["workspace"].get("path") or "",
                "instanceId": thread["agent"].get("instanceId"), "model": thread["model"], "runtimeMode": thread["runtimeMode"],
                "interactionMode": thread["interactionMode"], "status": self._word(thread), "latestRunId": runs[-1]["runId"] if runs else None,
                "activeRunId": active["runId"] if active else None,
                "pendingRequestCount": sum(1 for r in thread["requests"] if r["status"] == "pending"), "archived": False,
                "updatedAt": "2026-11-18T01:02:03Z"}
        return {"thread": head, "runs": [dict(r) for r in reversed(runs[-10:])], "items": items,
                "nextPosition": items[-1]["position"] if items else (after if after >= 0 else None), "hasMore": len(later) > len(items),
                "pendingRequests": [dict(r) for r in thread["requests"] if r["status"] == "pending"], "nabla": self._summary(thread)}
