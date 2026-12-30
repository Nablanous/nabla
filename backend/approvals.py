"""프로세스 안의 승인 대기열. 대기는 협조적이며 취소와 만료를 구분한다."""
from __future__ import annotations

import asyncio
import copy
import secrets
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend import approval_hook, approval_policy, atomic_io, audit
from backend.approval_actions import node_needs_approval
from backend.approval_text import asked_rows, asked_text
from backend.redact import audit_text

COMMAND_CHARS = 16000       # `POST /api/approvals` 가 받는 명령의 상한과 같다. 받은 명령은 끝까지 보인다
_CHARS = {"command": COMMAND_CHARS, "preview": 400}
_ROWS = 100


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def safe_action(action: dict, *, secret: str | None = None) -> dict:
    """카드와 그 run 의 승인 기록에 싣는 행동. 열쇠만 가리고 주소 · 경로 · 뒤에 붙은 명령은 그대로 보인다(`approval_text`). 다 싣지 못했으면 `cut` 이 참이다."""
    from backend import api_auth

    workspace, root, cut = action.get("workspace"), api_auth.root(), False

    def text(value, limit: int, folder=workspace) -> str:
        nonlocal cut
        value = str(value).encode("utf-8", "replace").decode("utf-8")      # 짝 없는 서로게이트는 기록에 적히지 않는다
        # 잘림 경계에 걸린 호출 자격도 먼저 가린 뒤 자른다.
        value = asked_text(value.replace(secret, "<approval-key>") if secret else value, data_root=root, workspace=folder)
        cut = cut or len(value) > limit
        return value[:limit]
    out = {}
    for key in ("source", "tool", "kind", "command", "server", "preview", "permission"):
        if action.get(key) is not None:
            out[key] = text(action[key], _CHARS.get(key, 4000))
    if workspace is not None:
        out["workspace"] = text(workspace, 4000, folder=None)       # 카드가 폴더의 이름을 말한다. 명령 안의 같은 경로는 `<workspace>` 다
    for key in ("paths", "urls"):
        rows = action.get(key) or []
        cut = cut or len(rows) > _ROWS
        out[key] = [text(v, 1024) for v in rows[:_ROWS]]
    sent = approval_hook.fit(action.get("arguments") or {})     # 넘치면 줄인 자리마다 얼마를 뺐는지 적힌다
    shown = {key: value for key, value in (sent or {}).items() if (key, value) != approval_hook.CUT}
    cut = cut or sent is None or len(shown) < len(sent)
    try:
        rows = asked_rows(shown, lambda value: text(value, COMMAND_CHARS))
    except RecursionError:
        # 상세 인자를 글로 펼 수 없는 깊이여도 판정한 경로와 명령은 카드에 남긴다.
        rows, cut = [], True
    if rows:
        out["arguments"] = rows         # 앱의 도구에 보내는 것 · 시작하면 맡길 일
    hints = action.get("annotations") or {}
    out["annotations"] = {key: hints[key] for key in ("readOnlyHint", "destructiveHint", "openWorldHint")
                          if type(hints.get(key)) is bool}
    if cut:
        out["cut"] = True
    return out


def _for_audit(action: dict) -> dict:
    """감사 원장에 남기는 행동. 원장에는 경로를 지운 글만 간다. 도구의 인자는 도구 호출의 줄에 이미 남으므로 되풀이하지 않는다."""
    from backend import api_auth

    def clean(value):
        if isinstance(value, list):
            return [clean(v) for v in value]
        return audit_text(value, data_root=api_auth.root()) if isinstance(value, str) else value
    return {key: "<workspace>" if key == "workspace" and value else clean(value) for key, value in action.items() if key != "arguments"}


class ApprovalQueue:
    def __init__(self, policy_loader=None):
        self.policy_loader = policy_loader or approval_policy.load
        self._items: dict[str, dict] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._timers: dict[str, asyncio.TimerHandle] = {}
        self._dirs: dict[str, Path] = {}
        self._keys: dict[str, dict] = {}
        self._request_keys: dict[str, str] = {}
        self._key_callbacks: dict[str, object] = {}
        self._key_tasks: dict[str, asyncio.Task] = {}
        self._resolved_at: dict[str, float] = {}
        # run id → `{mode, conversation}` — `RunManager` 가 run 을 시작할 때 묶고 끝나면 푼다(`bind_run` · `release_run`)
        self._runs: dict[str, dict] = {}

    def bind_run(self, run_id: str, *, mode: str | None = None, conversation: str | None = None) -> None:
        """한 run 에 Chat 의 사실을 묶는다(D520). `mode="all"` 은 Chat 입력창의 **Approve everything** 이다 — 그 run 의 행동은 전역 정책이 무엇이든 모두 승인을
        기다린다(정책을 좁히기만 한다 — 넓히는 값은 받지 않는다). `conversation` 은 그 run 을 낸 Chat 대화 id 로 승인 기록과 감사에 실린다."""
        if mode not in (None, "all"):
            raise ValueError("A run can only be bound to approval mode 'all'")
        entry = {key: value for key, value in (("mode", mode), ("conversation", conversation)) if value}
        if entry:
            # 다시 묶어도 앞의 제한은 풀리지 않는다 — 칸을 합치기만 한다(PR #285 6차 리뷰: 대화 id 만 실은 두 번째 묶음이 `all` 을 덮어써 지웠다)
            self._runs[str(run_id)] = {**self._runs.get(str(run_id), {}), **entry}

    def release_run(self, run_id: str) -> None:
        self._runs.pop(str(run_id), None)

    def _policy_for(self, run_id) -> tuple[dict, dict]:
        """이 요청에 쓸 정책과 그 run 에 묶인 사실 — 묶인 run 이 `all` 이면 전역 정책을 그 run 에서만 `all` 로 좁힌다."""
        policy = self.policy_loader()
        bound = self._runs.get(str(run_id), {}) if run_id else {}
        if bound.get("mode") == "all":
            policy = {**policy, "mode": "all"}
        return policy, bound

    def _prune(self) -> None:
        """감사는 파일에 남기고 해결 뒤 한 시간 지난 조회 상태만 걷는다."""
        cutoff = time.time() - 3600
        for ident, resolved_at in list(self._resolved_at.items()):
            if resolved_at < cutoff:
                self._items.pop(ident, None)
                self._events.pop(ident, None)
                self._dirs.pop(ident, None)
                self._resolved_at.pop(ident, None)
                self._request_keys.pop(ident, None)

    def issue_key(self, run_id: str | None, node: str, *, on_change=None, **context) -> str:
        key = secrets.token_urlsafe(32)
        self._keys[key] = {**context, "run_id": run_id, "node": node}
        if on_change:
            self._key_callbacks[key] = on_change
        return key

    def key_context(self, key: str) -> dict | None:
        return copy.copy(self._keys.get(key)) if key in self._keys else None

    def owns_request(self, key: str, ident: str) -> bool:
        return key in self._keys and self._request_keys.get(ident) == key

    def revoke_key(self, key: str) -> list[dict]:
        self._keys.pop(key, None)
        records = []
        for ident, owner in list(self._request_keys.items()):
            if owner == key:
                if self._items[ident]["state"] == "pending":
                    self.resolve(ident, "cancelled", {"by": "run", "at": now()})
                records.append(self.get(ident))
                self._request_keys.pop(ident, None)
        self._key_callbacks.pop(key, None)
        return records

    def _notify_key(self, key: str | None, event: str, record: dict) -> None:
        callback = self._key_callbacks.get(key)
        if not callback:
            return
        previous = self._key_tasks.get(key)

        async def changed():
            # 같은 호출의 pending·resolved 순서를 보존한다.
            if previous:
                await previous
            await callback(event, copy.deepcopy(record))

        self._key_tasks[key] = asyncio.create_task(changed())

    async def flush_key(self, key: str) -> None:
        task = self._key_tasks.pop(key, None)
        if task:
            await task

    def request(self, action: dict, *, run_id=None, node=None, iteration=1, agent=None,
                run_dir=None, source=None, cli_run_id=None, approval_key=None) -> dict:
        self._prune()
        policy, bound = self._policy_for(run_id)
        action = {**action, "source": source or action.get("source", "mcp")}
        need, categories = (node_needs_approval(action, policy) if action["source"] == "node"
                            else approval_policy.needs_approval(action, policy))
        if not need:
            return {"state": "allowed"}
        ident = uuid.uuid4().hex
        summary = safe_action(action, secret=approval_key)
        record = {"id": ident, "state": "pending", "run_id": run_id, "cli_run_id": cli_run_id,
                  "node": node, "iteration": iteration, "agent": agent, "source": action["source"],
                  "action": summary, "categories": categories, "at": now(),
                  "policy_mode": policy["mode"],
                  "expires_at": time.time() + policy["timeout_sec"], "timeout_sec": policy["timeout_sec"]}
        if bound.get("conversation"):
            record["conversation"] = bound["conversation"]
        # 기록이 실패하면 요청도 생기지 않는다. 감사 없이 허락하는 경로를 만들지 않는다.
        if run_dir is not None:
            atomic_io.append_jsonl(Path(run_dir) / "approvals.jsonl", record)
            self._dirs[ident] = Path(run_dir)
        self._items[ident] = record
        self._events[ident] = asyncio.Event()
        self._timers[ident] = asyncio.get_running_loop().call_later(policy["timeout_sec"], self._expire, ident)
        if approval_key is not None:
            self._request_keys[ident] = approval_key
            self._notify_key(approval_key, "permission_required", record)
        return copy.deepcopy(record)

    def _expire(self, ident: str) -> None:
        if self._items[ident]["state"] == "pending":
            self.resolve(ident, "expired", {"by": "policy", "at": now()})

    def get(self, ident: str) -> dict:
        record = self._items[ident]
        if record["state"] == "pending" and time.time() >= record["expires_at"]:
            self._expire(ident)
        return copy.deepcopy(self._items[ident])

    def pending(self) -> list[dict]:
        self._prune()
        return [doc for ident in list(self._items) if (doc := self.get(ident))["state"] == "pending"]

    def pending_view(self) -> list[dict]:
        """`pending` 과 같은 목록을 **쓰기 없이** - 기한이 지난 요청은 만료로 닫지(`_expire` - 감사 · 파일) 않고 목록에서만 뺀다(`pending` 이 닫은 뒤의 목록과 같다).
        Task 쓰기의 CAS(D609)가 409 앞에서 아무것도 바꾸지 않으려고 쓴다."""
        cutoff = time.time()
        return [copy.deepcopy(record) for record in list(self._items.values())
                if record.get("state") == "pending" and cutoff < record.get("expires_at", 0)]

    def resolve(self, ident: str, decision: str, proof: dict) -> dict:
        if decision not in {"allow", "deny", "expired", "cancelled"}:
            raise ValueError("Invalid approval decision")
        record = self._items[ident]
        if decision in {"allow", "deny"} and record["state"] == "pending" and time.time() >= record["expires_at"]:
            self._expire(ident)
        if record["state"] != "pending":
            raise ValueError("This approval is already resolved")
        record = {**record, "state": {"allow": "allowed", "deny": "denied"}.get(decision, decision),
                  "decision": {"by": proof.get("by", "human"), "proof": proof.get("proof"),
                               "session": proof.get("session"), "at": proof.get("at", now())}}
        if proof.get("by") == "member":
            record["decision"].update(id=proof["id"], via=proof.get("via", "google"))
        # 누가 어디서 정했는가(D520 · owner 결정 2026-10-29) — 승인 · 거부 문이 `proof` 에 싣는 주체의 종류(browser session · bearer token · tailnet identity ·
        # member)와 비밀이 아닌 식별자(세션 앞 8자 · `api-token` · tailnet 로그인 · 사람 id), 출발 IP. 토큰 값 · 세션 열쇠 원문은 오지 않는다(`approvals_api._decider`)
        for field in ("actor_kind", "actor_id", "ip"):
            if proof.get(field):
                record["decision"][field] = str(proof[field])[:200]
        if ident in self._dirs:
            atomic_io.append_jsonl(self._dirs[ident] / "approvals.jsonl", record)
        audit.record("approval_decided", f"{record['action'].get('tool', 'Action')}: {record['state']}",
                     actor=audit.actor(proof), detail=_for_audit(record["action"]), categories=record["categories"],
                     decision=record["state"], policy={"mode": record["policy_mode"]},
                     run_id=record.get("run_id") or record.get("cli_run_id"), node=record.get("node"),
                     iteration=record.get("iteration"), agent=record.get("agent"),
                     approval_id=ident, conversation=record.get("conversation"),
                     actor_kind=record["decision"].get("actor_kind"), actor_id=record["decision"].get("actor_id"),
                     ip=record["decision"].get("ip"))
        self._items[ident] = record
        self._resolved_at[ident] = time.time()
        timer = self._timers.pop(ident, None)
        if timer:
            timer.cancel()
        self._events[ident].set()
        self._notify_key(self._request_keys.get(ident), "permission_resolved", record)
        return copy.deepcopy(record)

    async def wait(self, ident: str, timeout=None) -> dict:
        record = self.get(ident)
        try:
            if record["state"] == "pending":
                remaining = max(0, record["expires_at"] - time.time())
                await asyncio.wait_for(self._events[ident].wait(), min(remaining, timeout) if timeout is not None else remaining)
        except asyncio.TimeoutError:
            self._expire(ident)
        except asyncio.CancelledError:
            if self._items[ident]["state"] == "pending":
                self.resolve(ident, "cancelled", {"by": "run", "at": now()})
            raise
        return self.get(ident)

    async def authorize(self, action: dict, *, on_change=None, **context) -> dict:
        record = self.request(action, **context)
        if record["state"] != "pending":
            return record
        try:
            if on_change:
                await on_change("permission_required", record)
            return await self.wait(record["id"])
        except asyncio.CancelledError:
            if self._items[record["id"]]["state"] == "pending":
                self.resolve(record["id"], "cancelled", {"by": "run", "at": now()})
            raise
        finally:
            if on_change:
                await on_change("permission_resolved", self.get(record["id"]))

    def close(self) -> None:
        for ident in list(self._items):
            if self._items[ident]["state"] == "pending":
                self.resolve(ident, "cancelled", {"by": "server", "at": now()})
        self._keys.clear()
