"""어댑터가 직접 관측한 호출만 원장에 남긴다. 본문·인자·벤더 오류는 받지 않는다."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
import uuid
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from backend.executor.failure import trace_error_kind as error_kind


def _quiet(method):
    @wraps(method)
    def wrapped(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except (Exception, asyncio.CancelledError):
            # 원장·시계·파서의 실패가 결과나 호출 취소를 대신 결정하지 않는다.
            return None
    return wrapped


def _number(value):
    try:
        return value if (isinstance(value, (int, float)) and not isinstance(value, bool)
                         and math.isfinite(value) and value >= 0) else None
    except (ValueError, OverflowError):
        return None


def _name(value):
    if not isinstance(value, str) or "://" in value or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,79}", value):
        return None
    from backend.redact import audit_text

    return value if audit_text(value, data_root=Path(".")) == value else None


def _tool_name(value):
    return _name(value) if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,79}", value) else None


def _tokens(usage, mapping):
    usage = usage if isinstance(usage, dict) else {}
    return {target: usage[source] for source, target in mapping.items() if _number(usage.get(source)) is not None}


@_quiet
def openai_tokens(usage):
    result = _tokens(usage, {"prompt_tokens": "input", "completion_tokens": "output", "total_tokens": "total"})
    if isinstance(usage, dict):
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        if _number(cached) is None:
            cached = usage.get("prompt_cache_hit_tokens")
        if _number(cached) is not None:
            result["cached"] = cached
    return result


@_quiet
def anthropic_tokens(usage, *, cache_hits_only=False):
    result = _tokens(usage, {"input_tokens": "input", "output_tokens": "output"})
    if isinstance(usage, dict):
        cache = [usage.get(key) for key in ("cache_read_input_tokens", "cache_creation_input_tokens")]
        known = [value for value in cache if _number(value) is not None]
        if known:
            if not cache_hits_only:
                result["cached"] = sum(known)
            elif _number(cache[0]) is not None:
                result["cached"] = cache[0]
            if "input" in result:
                result["input"] += sum(known)
    return result


_TOOL_CATEGORIES = {
    "read": "file", "edit": "file", "delete": "file", "move": "file", "search": "file",
    "execute": "shell", "fetch": "web", "think": "other", "switch_mode": "other", "other": "other",
    "command_execution": "shell", "file_change": "file", "mcp_tool_call": "mcp", "web_search": "web",
    "Read": "file", "Write": "file", "Edit": "file", "MultiEdit": "file", "Glob": "file", "Grep": "file",
    "NotebookEdit": "file", "Bash": "shell", "WebFetch": "web", "WebSearch": "web",
    "Task": "agent", "Agent": "agent", "TodoWrite": "other", "mcp": "mcp",
}
_STATUSES = {"running", "completed", "failed", "cancelled", "timeout", "unknown"}
_ERRORS = {"failed", "timeout", "cancelled", "connection", "http", "parse", "provider", "truncated", "refused", "tool"}


class InvocationTrace:
    """호출 사본의 상관 키만 읽는다. 같은 어댑터 인스턴스를 병렬로 써도 상태를 공유하지 않는다."""

    def __init__(self, node_spec, *, transport, model=None, cache_hits_only=False):
        self.context = {}
        self.parent = None
        self.model = model
        self.transport = transport
        self.cache_hits_only = cache_hits_only
        self.spans = {}
        self.tool_names = set()
        self.sequence = 0
        self.lines = 0
        self._codex_turn = 0
        self._acp_message = None
        self._acp_sequence = 0
        try:
            raw = node_spec.get("_trace_context") or {}
            self.context = {key: raw[key] for key in (
                "data_root", "task_id", "session_id", "turn", "agent_id", "run_id", "node", "source", "project_key"
            ) if key in raw}
            self.parent = raw.get("parent_span_id")
            # runner는 재개 실행의 시작 표지와 순번을 묶는다. 직접 호출은 별개의 namespace를 얻는다.
            invocation = raw.get("invocation_id") or uuid.uuid4().hex
            self.namespace = hashlib.sha256(str(invocation).encode()).hexdigest()[:24]
        except (Exception, asyncio.CancelledError):
            self.context = {}
            self.namespace = "disabled"
        self.enabled = all(self.context.get(key) for key in ("task_id", "session_id", "agent_id"))

    def _payload(self, *, model=None, tool=None, categories=None):
        payload = {"transport": self.transport}
        model = _name(model or self.model)
        if model:
            payload["model"] = model
        # 도구 이름은 자유 제목이 아니다. 실제 정의에 등록된 안전한 식별자만 추가로 받는다.
        if tool is not None:
            safe_tool = tool if tool in _TOOL_CATEGORIES or tool in self.tool_names else "mcp" if str(tool).startswith("mcp__") else "tool"
            payload["tool"] = safe_tool
            selected = [item for item in categories or [] if isinstance(item, str) and item in {
                "file", "shell", "web", "mcp", "agent", "other"}]
            payload["categories"] = selected or [_TOOL_CATEGORIES.get(safe_tool, "other")]
        return payload

    @_quiet
    def register_tools(self, names):
        if not self.enabled:
            return
        self.tool_names.update(name for name in names if _tool_name(name))

    def _slot(self, kind, key, metadata, confidence):
        if kind not in {"llm", "tool"}:
            return None
        if key is None:
            self.sequence += 1
            key = f"auto:{self.sequence}"
        ident = (kind, str(key))
        slot = self.spans.get(ident)
        if slot is None:
            digest = hashlib.sha256(f"{self.namespace}:{kind}:{key}".encode()).hexdigest()[:32]
            slot = self.spans[ident] = {"key": str(key), "span_id": f"{kind}_{digest}", "metadata": metadata,
                                       "confidence": confidence or ("claimed" if self.transport == "acp" else "exact"),
                                       "start": None, "done": False}
        else:
            slot["metadata"].update(metadata)
        return slot

    @_quiet
    def _emit(self, kind, slot, payload):
        if not self.context.get("task_id") or not self.context.get("session_id") or not self.context.get("agent_id"):
            return
        from backend import audit

        audit.emit(kind, "Model request" if kind.startswith("llm.") else "Tool execution",
                   **self.context, confidence=slot["confidence"],
                   payload={**slot["metadata"], "span_id": slot["span_id"],
                            **({"parent_span_id": self.parent} if self.parent else {}), **payload})

    @_quiet
    def start(self, kind, key=None, *, model=None, tool=None, categories=None, confidence=None):
        if not self.enabled:
            return None
        slot = self._slot(kind, key, self._payload(model=model, tool=tool, categories=categories), confidence)
        if slot is None or slot["start"] is not None or slot["done"]:
            return slot["key"] if slot else None
        slot["start"] = (datetime.now(timezone.utc), time.monotonic())
        self._emit(kind + ".started", slot, {"started_at": slot["start"][0].isoformat(), "status": "running"})
        return slot["key"]

    @_quiet
    def end(self, kind, key=None, *, tokens=None, status="completed", error_kind=None, seconds=None,
            model=None, tool=None, categories=None, confidence=None):
        if not self.enabled:
            return
        slot = self._slot(kind, key, self._payload(model=model, tool=tool, categories=categories), confidence)
        if slot is None or slot["done"]:
            return
        slot["done"] = True
        payload = {"status": status if status in _STATUSES else "unknown"}
        if error_kind in _ERRORS:
            payload["error_kind"] = error_kind
        if slot["start"] is not None:
            payload.update(started_at=slot["start"][0].isoformat(), seconds=max(0, time.monotonic() - slot["start"][1]))
        elif _number(seconds) is not None:
            # 원장의 ts는 작성기가 정한다. 접는 쪽이 그 ts에서 빼야 정확히 같은 경계가 된다.
            payload["seconds"] = seconds
        if kind == "llm":
            tokens = tokens if isinstance(tokens, dict) else {}
            for old, new in (("input", "tokens_in"), ("output", "tokens_out"), ("cached", "tokens_cached"), ("total", "tokens_total")):
                if _number(tokens.get(old)) is not None:
                    payload[new] = tokens[old]
            if "tokens_total" not in payload and "tokens_in" in payload and "tokens_out" in payload:
                payload["tokens_total"] = payload["tokens_in"] + payload["tokens_out"]
            payload["token_source"] = "measured" if any(key.startswith("tokens_") for key in payload) else "unknown"
        self._emit(kind + ".completed", slot, payload)

    @_quiet
    def finish(self, status="unknown", error_kind=None):
        for (kind, key), slot in list(self.spans.items()):
            if not slot["done"]:
                self.end(kind, key, status=status, error_kind=error_kind)

    @_quiet
    def claude(self, line):
        if not self.enabled:
            return
        self.lines += 1
        obj = json.loads(line) if isinstance(line, str) else line
        if not isinstance(obj, dict):
            return
        kind = obj.get("type")
        message = obj.get("message") if isinstance(obj.get("message"), dict) else {}
        if kind == "system" and obj.get("subtype") == "init" and isinstance(obj.get("tools"), list):
            self.register_tools(obj["tools"])
        if kind == "assistant":
            # assistant의 완성 메시지만 받으면 시작을 모른다. result의 누계를 또 더하지 않는다.
            key = message.get("id") or obj.get("uuid") or f"message:{self.lines}"
            self.end("llm", key, model=message.get("model"),
                     tokens=anthropic_tokens(message.get("usage"), cache_hits_only=self.cache_hits_only),
                     status="failed" if obj.get("is_error") else "completed",
                     error_kind="provider" if obj.get("is_error") else None)
        if kind in {"assistant", "user"}:
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("id"):
                    self.start("tool", block["id"], tool=block.get("name"))
                elif block.get("type") == "tool_result" and block.get("tool_use_id"):
                    self.end("tool", block["tool_use_id"], status="failed" if block.get("is_error") else "completed",
                             error_kind="tool" if block.get("is_error") else None)

    @_quiet
    def codex(self, line):
        """이 줄이 원장이 따라가는 도구 항목이면 참이다. 진행 이벤트의 `_trace_observed` 표지는 그때만 단다 — Codex 의 진행 이벤트는
        따라가지 않는 항목(자식 에이전트 · 다른 이름의 파일 변경)도 도구로 내고, 표지가 달린 Activity 행은 러너가 span 에서 뺀다."""
        if not self.enabled:
            return False
        self.lines += 1
        obj = json.loads(line) if isinstance(line, str) else line
        if not isinstance(obj, dict):
            return False
        kind = obj.get("type")
        if kind == "turn.started":
            self._codex_turn += 1
            self.start("llm", f"turn:{self._codex_turn}")
        elif kind in {"turn.completed", "turn.failed"}:
            self.end("llm", f"turn:{self._codex_turn}",
                     tokens=_tokens(obj.get("usage"), {"input_tokens": "input", "output_tokens": "output", "cached_input_tokens": "cached"}),
                     status="failed" if kind == "turn.failed" else "completed",
                     error_kind="provider" if kind == "turn.failed" else None,
                     seconds=_observed_seconds(obj))
        elif kind in {"item.started", "item.updated", "item.completed"}:
            item = obj.get("item") or {}
            name = item.get("type")
            if name not in {"command_execution", "file_change", "mcp_tool_call", "web_search"} or not item.get("id"):
                return False
            key = f"turn:{self._codex_turn}:tool:{item['id']}"
            if kind == "item.started":
                self.start("tool", key, tool=name)
            elif kind == "item.completed":
                failed = item.get("status") in {"failed", "error", "declined"} or item.get("exit_code") not in (None, 0)
                self.end("tool", key, tool=name, status="failed" if failed else "completed",
                         error_kind="tool" if failed else None, seconds=_observed_seconds(item))
            return True
        return False

    @_quiet
    def acp(self, update):
        if not self.enabled:
            return
        if not isinstance(update, dict):
            return
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            if content.get("type") != "text" or not isinstance(content.get("text"), str) or not content["text"]:
                return
            ident = update.get("messageId")
            if self._acp_message is None or ident is not None and ident != self._acp_message[0]:
                if self._acp_message is not None:
                    self.end("llm", self._acp_message[1])
                self._acp_sequence += 1
                key = f"message:{self._acp_sequence}"
                self._acp_message = (ident, key)
                self.start("llm", key)
        elif kind in {"tool_call", "tool_call_update"} and update.get("toolCallId"):
            if self._acp_message is not None:
                self.end("llm", self._acp_message[1])
                self._acp_message = None
            key = update["toolCallId"]
            known = self.spans.get(("tool", str(key)))
            name = update.get("kind") if update.get("kind") in _TOOL_CATEGORIES else (
                known["metadata"].get("tool", "other") if known else "other")
            status = update.get("status")
            if status in {"completed", "failed"}:
                self.end("tool", key, tool=name, status=status, error_kind="tool" if status == "failed" else None,
                         seconds=_observed_seconds(update))
            elif status == "in_progress":
                self.start("tool", key, tool=name)


def _observed_seconds(obj):
    if _number(obj.get("seconds")) is not None:
        return obj["seconds"]
    if _number(obj.get("duration_ms")) is not None:
        return obj["duration_ms"] / 1000
    return None
