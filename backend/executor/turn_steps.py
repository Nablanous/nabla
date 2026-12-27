"""터미널 단계가 한 일(D790) — CLI 자기 세션 기록에서 이 턴의 생각 · 글 · 도구 호출을 읽어 headless 와 같은 진행 조각으로 낸다.

PTY 로 도는 단계는 화면 글자(`kind: pty`)만 흘려서 실행 화면이 그 단계를 대화로 그릴 재료가 없었다. 답 리더(`answer_source`)가 이미 찾은 그
세션 기록에는 같은 턴의 글 · 생각 · 도구 호출이 구조로 남아 있다. 어느 세션이 이 턴인가는 리더가 정하고(턴 표지), 여기서는 리더가 알려 준
자리의 새 줄을 어댑터와 같은 조각(`adapters/progress`)으로 옮기기만 한다. 조각은 표시와 감사의 것이다 — 답과 판정은 여전히 리더가 낸다.

  파일 kind(claude · codex · kimi) — 뒤에 붙기만 하는 JSONL 이라 지난번에 읽은 자리부터 끝난 줄만 읽는다.
  명령 kind(hermes · opencode)     — 리더가 방금 받은 export 글(`Answer.raw`)을 다시 쓴다. 명령을 또 부르지 않는다.

계약은 리더와 같다: **예외 0, 모르는 줄은 조각이 없다.** 기록의 꼴은 벤더 것이라 판올림이 바꿀 수 있다 — 그때는 조각이 줄 뿐 실행은 그대로다.
"""
from __future__ import annotations

import json
import re
import threading
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional

from backend import answer_source as store
from backend.executor.adapters import claude_cli, progress

#: 뒤에 붙기만 하는 파일 kind — 리더를 기다리지 않고 이 파일의 꼬리만 자주 읽을 수 있다
TAILED = ("claude-jsonl", "codex-rollout", "kimi-wire")
_TARGET_KEYS = ("file_path", "path", "filePath", "notebook_path", "pattern", "command", "cmd", "url", "query", "prompt")
_WRITE_TOOLS = frozenset({"edit", "write", "multiedit", "notebookedit", "apply_patch", "patch", "str_replace", "write_file", "edit_file"})
#: 도는 명령에 글을 더 넣거나 기다리기만 하는 codex 도구 — 새 일이 아니라 앞 명령의 이어짐이라 줄을 세우지 않는다
_CODEX_QUIET = frozenset({"write_stdin"})


class TurnSteps:
    """한 턴의 조각 판독기. `follow(answer)` 로 자리를 받고, `read()` 가 새 조각을 모으고, `drain()` 이 꺼낸다.

    `read` 는 파일을 읽으므로 루프 밖 스레드에서 부른다 — 꼬리 읽기와 리더 뒤의 읽기가 겹칠 수 있어 잠금 하나로 차례를 지킨다."""

    def __init__(self, nonce: str):
        self._nonce = nonce
        self._lock = threading.Lock()
        self._ready: deque[dict[str, Any]] = deque()
        self._source: Optional[tuple[str, str]] = None      # (kind, 파일 경로 또는 export 글)
        self._path: Optional[str] = None
        self._pos = 0
        self._open = False                                  # 이 턴의 프롬프트를 지났는가
        self._seen: dict[str, str] = {}                     # 명령 kind — 이미 낸 부분의 열쇠 → 그때의 꼴
        self._quiet: set[str] = set()                       # 줄을 세우지 않은 호출의 id — 그 결과도 내지 않는다

    @property
    def tailed(self) -> bool:
        return self._source is not None and self._source[0] in TAILED

    def follow(self, answer: Optional[store.Answer]) -> None:
        if answer is None or not answer.path:
            return
        if answer.kind in TAILED:
            self._source = (answer.kind, answer.path)
        elif answer.raw:
            self._source = (answer.kind, answer.raw)

    def read(self) -> None:
        source = self._source
        if source is None:
            return
        kind, what = source
        with self._lock:
            try:
                events = self._lines(kind, what) if kind in TAILED else self._export(kind, what)
                self._ready.extend(_unmarked(event) for event in events)
            except Exception:  # noqa: BLE001 — 표시용 읽기의 실패가 실행을 흔들지 않는다(리더의 계약과 같다)
                return

    def drain(self) -> list[dict[str, Any]]:
        out = []
        while self._ready:
            out.append(self._ready.popleft())
        return out

    # ── 파일 kind ──
    def _lines(self, kind: str, path: str) -> list[dict[str, Any]]:
        if path != self._path:
            self._path, self._pos, self._open = path, 0, False
        with Path(path).open("rb") as fh:
            fh.seek(self._pos)
            block = fh.read()
        end = block.rfind(b"\n") + 1                        # 아직 쓰이는 중인 마지막 줄은 다음에 읽는다
        self._pos += end
        events: list[dict[str, Any]] = []
        for raw in block[:end].splitlines():
            try:
                line = raw.decode("utf-8", errors="replace")
                row = json.loads(line)
                if not isinstance(row, dict):
                    continue
                if not self._open:
                    self._open = store.opens_turn(kind, row, self._nonce)
                    continue
                events.extend(self._row(kind, row, line))
            except Exception:  # noqa: BLE001 — 줄 하나가 모르는 꼴이어도 다음 줄은 읽는다
                continue
        return events

    def _row(self, kind: str, row: dict[str, Any], line: str) -> list[dict[str, Any]]:
        if kind == "claude-jsonl":
            # 하위 에이전트의 대화 · 벤더가 끼운 안내 · 합성 오류는 이 단계가 한 말이 아니다(오류는 리더가 사유로 낸다)
            if row.get("isSidechain") or row.get("isMeta") or row.get("isApiErrorMessage"):
                return []
            return claude_cli.stream_events(line, audit=True)
        if kind == "codex-rollout":
            payload = row.get("payload")
            return self._codex(payload) if row.get("type") == "response_item" and isinstance(payload, dict) else []
        event = row.get("event")
        return _kimi(event) if row.get("type") == "context.append_loop_event" and isinstance(event, dict) else []

    def _codex(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        kind = item.get("type")
        call_id = item.get("call_id") or item.get("id")
        if kind == "message":
            event = progress.say(_join(item.get("content"), "output_text")) if item.get("role") == "assistant" else None
            return [event] if event else []
        if kind == "reasoning":
            event = progress.think(_join(item.get("summary"), "summary_text"))
            return [event] if event else []
        if kind in ("function_call_output", "custom_tool_call_output"):
            return [] if call_id in self._quiet else [_codex_result(call_id, item.get("output"))]
        if kind == "web_search_call":
            query = (item.get("action") or {}).get("query") or item.get("query")
            return [_call("web_search", {"query": query}, call_id, "codex")]
        if kind not in ("function_call", "custom_tool_call", "local_shell_call"):
            return []
        name = str(item.get("name") or ("shell" if kind == "local_shell_call" else "?"))
        if name in _CODEX_QUIET:
            self._quiet.add(call_id)
            return []
        given = item.get("input") if kind == "custom_tool_call" else item.get("action") if kind == "local_shell_call" else item.get("arguments")
        if name == "apply_patch":
            return [_patch(given if isinstance(given, str) else str((given or {}).get("input") or ""), call_id)]
        args = _args(given)
        if name == "update_plan":
            # 계획은 체크 목록이 결과다(headless 와 같은 꼴) — "Plan updated" 뿐인 도구 출력은 내지 않는다
            self._quiet.add(call_id)
            steps = [s for s in args.get("plan") or [] if isinstance(s, dict)]
            listed = "\n".join(("✔ " if s.get("status") == "completed" else "□ ") + str(s.get("step") or "") for s in steps)
            return [_call(name, {}, call_id, "codex"), progress.result(call_id, output=listed)]
        space = str(item.get("namespace") or "").strip("_")
        return [_call(f"{space}__{name}" if space else name, args, call_id, "codex")]

    # ── 명령 kind ──
    def _export(self, kind: str, raw: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for at, message in enumerate(store.turn_messages(kind, raw, self._nonce)):
            if kind == "opencode-export":
                for part in message.get("parts") or []:
                    if isinstance(part, dict) and (message.get("info") or {}).get("role") == "assistant":
                        events.extend(self._opencode(part))
            elif self._fresh(f"message:{message.get('id', at)}", message):
                events.extend(_openai(message, "hermes"))
        return events

    def _opencode(self, part: dict[str, Any]) -> list[dict[str, Any]]:
        ident, kind = str(part.get("id") or part.get("callID") or ""), part.get("type")
        if kind in ("text", "reasoning"):
            body = str(part.get("text") or "")
            event = progress.think(body) if kind == "reasoning" else progress.say(body)
            if event is None or not self._fresh(ident, body):
                return []
            # 흐르는 중인 부분은 같은 칸을 바꿔 쓴다
            return [{**event, "block_id": ident, "text_mode": "replace"}]
        if kind != "tool":
            return []
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        call_id = part.get("callID") or ident
        events = []
        if state.get("input") and self._fresh(f"{ident}:call", True):
            events.append(_call(str(part.get("tool") or "?"), _args(state.get("input")), call_id, "opencode"))
        if state.get("status") in ("completed", "error") and self._fresh(f"{ident}:end", True):
            output = state.get("output") if state.get("status") == "completed" else state.get("error")
            events.append(progress.result(call_id, ok=state.get("status") == "completed", output=progress.content_text(output)))
        return events

    def _fresh(self, key: str, value: Any) -> bool:
        """이 열쇠의 값이 처음이거나 바뀌었나 — export 는 매번 전부가 오므로 새것만 낸다."""
        now = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        if self._seen.get(key) == now:
            return False
        self._seen[key] = now
        return True


def _unmarked(event: dict[str, Any]) -> dict[str, Any]:
    """글에 되비친 턴 표지를 벗긴다 — 표지는 사람이 읽을 글이 아니다."""
    text = event.get("text")
    return {**event, "text": store.TURN_MARK_RE.sub("", text)} if isinstance(text, str) else event


def _join(parts: Any, kind: str) -> str:
    if isinstance(parts, str):
        return parts
    return "\n\n".join(str(p.get("text") or "") for p in (parts if isinstance(parts, list) else [])
                       if isinstance(p, dict) and p.get("type") in (kind, "text"))


def _args(given: Any) -> dict[str, Any]:
    """도구의 인자 — 객체거나 JSON 글이거나 그냥 글이다. 명령이 목록이면(`["bash", "-lc", "ls"]`) 감싸개 안의 명령만 남긴다."""
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except json.JSONDecodeError:
            return {"command": given} if given.strip() else {}
    args = dict(given) if isinstance(given, dict) else {}
    command = args.get("command")
    if isinstance(command, list):
        words = [str(w) for w in command]
        args["command"] = words[-1] if len(words) > 2 and words[1].startswith(("-", "/")) else " ".join(words)
    return args


def _call(name: str, args: dict[str, Any], call_id: Any, source: str) -> dict[str, Any]:
    return progress.tool_call(name, args, call_id=call_id, source=source, target_keys=_TARGET_KEYS, write_tools=_WRITE_TOOLS, counters={})


_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)


def _patch(body: str, call_id: Any) -> dict[str, Any]:
    files = _PATCH_FILE.findall(body)
    lines = body.splitlines()
    event = _call("apply_patch", {"path": ", ".join(files[:3])}, call_id, "codex")
    return {**event, "added": sum(line.startswith("+") for line in lines), "removed": sum(line.startswith("-") for line in lines)}


_CODEX_EXIT = re.compile(r"^(?:Exit code:|Process exited with code) (-?\d+)$", re.M)


def _codex_result(call_id: Any, output: Any) -> dict[str, Any]:
    """codex 도구 출력 → `result`. 글 앞의 머리(종료 코드 · 걸린 시간 · `Output:`)는 칸으로 옮기고 글에서는 뺀다."""
    ok = output.get("success") if isinstance(output, dict) and isinstance(output.get("success"), bool) else None
    text = output.get("content") if isinstance(output, dict) else output
    text = _join(text, "input_text")
    code: Optional[int] = None
    if text.startswith("{"):
        try:
            inner = json.loads(text)
            if isinstance(inner.get("output"), str):
                text, code = inner["output"], (inner.get("metadata") or {}).get("exit_code")
        except (json.JSONDecodeError, AttributeError):
            pass
    head, mark, rest = text.partition("Output:\n")
    exit_line = _CODEX_EXIT.search(head) if mark else None
    if exit_line:
        text, code = rest, int(exit_line.group(1))
    known = isinstance(code, int) and not isinstance(code, bool)
    return progress.result(call_id, ok=code == 0 if known else ok, output=text, **({"exit_code": code} if known else {}))


def _kimi(event: dict[str, Any]) -> list[dict[str, Any]]:
    kind = event.get("type")
    if kind == "content.part":
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        thinks = part.get("type") == "think"
        text = str(part.get("think" if thinks else "text") or "")
        if not text or part.get("type") not in ("think", "text"):
            return []
        # 한 step 의 글은 조각으로 온다 — 같은 칸에 잇는다
        block = f"{event.get('stepUuid') or event.get('step')}:{part['type']}"
        return [{"kind": "think" if thinks else "say", "text": text, "block_id": block, "text_mode": "append"}]
    call_id = event.get("toolCallId") or event.get("callId") or event.get("id")
    if kind == "tool.call":
        return [_call(str(event.get("name") or "?"), _args(event.get("args", event.get("arguments"))), call_id, "kimi")]
    if kind == "tool.result":
        result = event.get("result")
        failed = isinstance(result, dict) and bool(result.get("isError"))
        output = result.get("output") if isinstance(result, dict) else result
        return [progress.result(call_id, ok=not failed, output=progress.content_text(output))]
    return []


def _openai(message: dict[str, Any], source: str) -> list[dict[str, Any]]:
    """OpenAI 꼴 메시지 하나(hermes) — assistant 는 생각 · 글 · 도구 호출 차례, `tool` 은 그 호출의 결과다."""
    if message.get("role") == "tool":
        return [progress.result(message.get("tool_call_id"), output=progress.content_text(message.get("content")))]
    if message.get("role") != "assistant":
        return []
    build: list[tuple[Callable[[Any], Optional[dict[str, Any]]], Any]] = [
        (progress.think, message.get("reasoning_content") or message.get("reasoning")), (progress.say, _join(message.get("content"), "text"))]
    events = [event for event in (make(value) for make, value in build) if event is not None]
    calls = message.get("tool_calls")
    if isinstance(calls, str):
        calls = json.loads(calls)
    for call in calls or []:
        fn = call.get("function") if isinstance(call.get("function"), dict) else call
        events.append(_call(str(fn.get("name") or "?"), _args(fn.get("arguments")), call.get("id") or call.get("call_id"), source))
    return events


__all__ = ["TAILED", "TurnSteps"]
