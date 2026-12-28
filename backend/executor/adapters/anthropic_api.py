"""Anthropic Messages API 어댑터(S13 api-agents) — `POST {base_url}/messages`.

`openai_compat` 과 같은 `AdapterResult` 계약이다: 던지지 않는다, 실패는 `text=""` · `ok=False` · `error`(같은 어휘 — `timeout` ·
`api connection failed: …` · `api {status}: …` · `api response parse failed: …` · `api: empty response` · SSE 가 HTTP 200 뒤
`error` 이벤트를 보내면 `api error: …`(openai_compat 도 스트림 속 `error` 조각에 같은 어휘) · 잘림·거절은 `api: output truncated at
max_tokens (N)`·`api: the model refused to answer (…)` — D116). 어휘는 화면·QA 가 grep 하고 `is_quota_error`(base.py)·러너 `_status_of` 가
문자열로 읽으니 바꾸면 `openai_compat` 과 tests/model 의 접두 단언을 같은 커밋에서 바꾼다). 헤더는 `x-api-key`(키는 `load_env()` 뒤 `env.api_key(api.api_key_env)` — 알림 채널의 `NOTIFY_*` 는 키가 아니다, D182) · `anthropic-version`. `system` 은 최상위 문자열,
`messages` 는 세션 층이 준 `history` + 사용자 프롬프트. `temperature`·`top_p` 는 보내지 않는다(`registry/models.json` `claude-api` notes 의 400).
`on_progress` 가 있으면 `stream: true` — SSE 의 `content_block_delta(text_delta)` 를 조각으로 흘리고 `message_start`·`message_delta` 의 usage 로
tokens(`{input, output}` — 캐시 토큰은 input 에 합산, 가격 분리는 carry). 없으면 JSON 한 번. 파일 조작 불가(agentic=false), MCP 툴 라운드는
이번엔 없다(openai_compat 만 — carry).

`MessagesRelay` 는 Nabla 가 띄운 프로그램(DeepSeek Harness, D880)의 같은 요청을 이 프로세스가 대신 보내는 자리다. 훅과 정산 규칙(`StreamBill`)을 어댑터와 나눠 쓴다.
"""
from __future__ import annotations

import asyncio
import hmac
import http.client
import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from backend import api_stream
from backend.adapter_trace import InvocationTrace, anthropic_tokens, error_kind
from backend.env import api_key, load_env
from backend.executor.adapters.base import DEFAULT_PERMISSION, NETWORK_NA, Adapter, AdapterResult
from backend.model_catalog import default_key_env
from backend.spend_guard import guard_of

_log = logging.getLogger("nabla.spend")

ANTHROPIC_VERSION = "2023-06-01"
# 출력 상한 기본값 — 엔트리의 `api.max_tokens` 가 이긴다. 4096 이던 때는 긴 산출물이 매번 잘렸는데 `stop_reason`
# 을 안 봐서 잘린 답이 ok 로 하류에 넘어갔다(2026-09-25 감사). 카탈로그의 claude-api 서브모델(fable·opus·sonnet 5,
# haiku 4.5)은 전부 이보다 큰 출력을 받는다. 잘림 자체는 아래 `_stop_problem` 이 실패로 잡는다(D116).
DEFAULT_MAX_TOKENS = 16384

# 정상 종료가 아닌 stop_reason — 잘렸거나(max_tokens) 모델이 거절했다(refusal).
_BAD_STOP = {"max_tokens": "output truncated at max_tokens", "refusal": "the model refused to answer"}


def _stop_problem(reason: Any, max_tokens: int) -> Optional[str]:
    what = _BAD_STOP.get(str(reason)) if reason else None
    if not what:
        return None
    return f"api: {what} ({max_tokens})" if reason == "max_tokens" else f"api: {what} (stop_reason={reason})"


class AnthropicAdapter(Adapter):
    accepts_history = True          # 세션 층(HeadlessSession)이 기억 파일의 최근 쌍을 `history=` 로 준다(S13)
    # 능력 선언(A-13) — HTTP, 툴 루프가 아직 없어 노드 `mcp` 는 안 씀(openai_compat 만 — carry)
    prompt_channel = "http"
    consumes_mcp = False
    enforces_permission = "n/a"
    network_levels = NETWORK_NA        # 네트워크 도구가 없다(D403)
    # 세션은 Nabla 의 기억 파일이고 쌍은 모델과 무관한 글이라 다른 모델이 그대로 받는다(D535, `api_memory`)
    resume_switches_model = True
    # Chat 첨부의 그림을 사용자 메시지의 `image` 블록(base64 source)으로 싣는다(D585)
    inline_images = True

    def __init__(self, model_entry: dict[str, Any], transport: Optional[httpx.AsyncBaseTransport] = None, *, key: Optional[str] = None):
        super().__init__(model_entry)
        api = model_entry.get("api") or {}
        self.base_url = (api.get("base_url") or "https://api.anthropic.com/v1").rstrip("/")
        self._key = key              # 부르는 쪽이 읽어 둔 키. 없으면 요청마다 환경에서 읽는다
        self.api_model = api.get("model") or model_entry.get("id")
        self.api_key_env = api.get("api_key_env") or default_key_env("ANTHROPIC_API_KEY", self.base_url)
        self.max_tokens = int(api.get("max_tokens") or DEFAULT_MAX_TOKENS)
        self._transport = transport  # 테스트 주입용

    def _headers(self) -> dict[str, str]:
        load_env()
        headers = {"content-type": "application/json", "anthropic-version": ANTHROPIC_VERSION}
        if self._key or self.api_key_env:
            headers["x-api-key"] = self._key or api_key(self.api_key_env)
        return headers

    async def call(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        resume_token: Optional[str] = None,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
        history: Optional[list[dict[str, Any]]] = None,
        images: Optional[list[Any]] = None,
    ) -> AdapterResult:
        model = (node_spec.get("model") or {}).get("submodel") or self.api_model
        # 그림(D585)은 글 앞의 `image` 블록이다 — Claude 의 비전 문서가 그림 다음 글의 순서를 권한다. 그림이 없으면 글 그대로(요청이 지금과 같다)
        content: Any = ([*({"type": "image", "source": {"type": "base64", "media_type": i.media_type, "data": i.data}} for i in images),
                         {"type": "text", "text": prompt}] if images else prompt)
        messages = [dict(m) for m in (history or []) if isinstance(m, dict)] + [{"role": "user", "content": content}]
        body: dict[str, Any] = {"model": model, "max_tokens": self.max_tokens, "messages": messages}
        if system_prompt:
            body["system"] = system_prompt
        started = time.time()
        trace = InvocationTrace(node_spec, transport="api", model=model)
        guard = guard_of(node_spec)          # 종량 짝의 훅(Nebula N1 design §6.4) - 없으면 요청은 지금과 같다. 이 어댑터는 `max_tokens` 를 이미 싣는다
        if guard is not None and getattr(guard, "output_cap", None):
            body["max_tokens"] = guard.output_cap      # 측정 모드만 작은 상한을 싣는다
        if on_progress is not None:
            return await self._stream(body, node_spec, timeout, started, on_progress, guard, trace)
        return await self._once(body, timeout, started, guard, trace)

    def _result(self, text: str, started: float, usage: dict[str, Any], raw: str, stop: Any) -> AdapterResult:
        """정상 응답의 공통 마무리 — 잘림·거절은 실패다(D116). 쓴 토큰은 비용이라 실패여도 싣는다."""
        tokens = _tokens_of(usage)
        problem = _stop_problem(stop, self.max_tokens)
        if problem:
            return AdapterResult(text="", duration=time.time() - started, tokens=tokens, raw=raw,
                                 ok=False, error=problem)
        return AdapterResult(text=text, duration=time.time() - started, tokens=tokens, raw=raw,
                             ok=bool(text), error=None if text else "api: empty response")

    # ── JSON 한 번 ────────────────────────────────────────────────────
    async def _once(self, body: dict[str, Any], timeout: Optional[float], started: float, guard: Any = None,
                    trace=None) -> AdapterResult:
        trace = trace or InvocationTrace({}, transport="api", model=body.get("model"))
        headers = self._headers()
        res = None
        if guard is not None:
            res, denied = await _reserve(guard, body)
            if denied is not None:
                return self._fail(started, denied)
        span = trace.start("llm")
        try:
            from backend import loopback_peer

            async with loopback_peer.pooled_async_client(
                self.base_url, timeout=timeout, transport=self._transport,
            ) as client:
                resp = await client.post(
                    f"{self.base_url}/messages", json=body, headers=headers,
                    timeout=httpx.Timeout(timeout),
                )
        except httpx.TimeoutException:
            trace.end("llm", span, status="timeout", error_kind="timeout")
            await _settle(res, None, None)
            return self._fail(started, "timeout")
        except httpx.HTTPError as exc:
            trace.end("llm", span, status="failed", error_kind="connection")
            await _settle(res, None, None)
            return self._fail(started, f"api connection failed: {exc}")
        except BaseException as exc:
            trace.end("llm", span, status="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                      error_kind="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed")
            _settle_now(res, None, None)
            raise
        if resp.status_code != 200:
            trace.end("llm", span, status="failed", error_kind="http")
            await _settle(res, None, None)
            return self._fail(started, f"api {resp.status_code}: {resp.text[:200]}", raw=resp.text[:2000])
        try:
            obj = resp.json()
        except ValueError as exc:
            trace.end("llm", span, status="failed", error_kind="parse")
            await _settle(res, None, None)
            return self._fail(started, f"api response parse failed: {exc}", raw=resp.text[:2000])
        if not isinstance(obj, dict):
            trace.end("llm", span, status="failed", error_kind="parse")
            await _settle(res, None, None)
            return self._fail(started, "api response parse failed: the body is not a JSON object",
                              raw=resp.text[:2000])
        # 정산은 `_result` 가 `max_tokens` 에서 끊긴 응답을 D116 의 실패로 바꾸기 **전**의 원시 사용량 · 끝 사유로 한다
        await _settle(res, obj.get("usage"), obj.get("stop_reason"))
        text = "".join(str(c.get("text") or "") for c in (obj.get("content") or []) if isinstance(c, dict) and c.get("type") == "text")
        result = self._result(text, started, obj.get("usage") or {}, resp.text[:2000], obj.get("stop_reason"))
        trace.end("llm", span, tokens=anthropic_tokens(obj.get("usage")),
                  status="completed" if result.ok else "failed", error_kind=error_kind(result.error) if not result.ok else None)
        return result

    # ── SSE 스트림 ────────────────────────────────────────────────────
    async def _stream(self, body: dict[str, Any], node_spec: dict[str, Any], timeout: Optional[float],
                      started: float, on_progress: Callable[[dict], None], guard: Any = None, trace=None) -> AdapterResult:
        trace = trace or InvocationTrace(node_spec, transport="api", model=body.get("model"))
        body = {**body, "stream": True}
        parts: list[str] = []
        bill = StreamBill()
        nid = node_spec.get("id")
        patient = bool(node_spec.get("_patient"))
        spoken = api_stream.Spoken(on_progress, nid, patient=patient)
        headers = self._headers()
        res = None
        if guard is not None:
            res, denied = await _reserve(guard, body)
            if denied is not None:
                return self._fail(started, denied)
        span = trace.start("llm")
        try:
            from backend import loopback_peer

            async with loopback_peer.pooled_async_client(
                self.base_url, timeout=timeout, transport=self._transport,
            ) as client:
                async with client.stream(
                    "POST", f"{self.base_url}/messages", json=body, headers=headers,
                    timeout=httpx.Timeout(timeout),
                ) as resp:
                    if resp.status_code != 200:
                        trace.end("llm", span, status="failed", error_kind="http")
                        text = (await resp.aread()).decode("utf-8", errors="replace")
                        await _settle(res, None, None)
                        return self._fail(started, f"api {resp.status_code}: {text[:200]}", raw=text[:2000])
                    async with api_stream.Frames(resp, patient=patient) as frames:
                        async for rows in frames:
                            for ev in rows:
                                kind = ev.get("type")
                                bill.read(ev)
                                if kind == "content_block_delta":
                                    delta = ev.get("delta") or {}
                                    piece = str(delta.get("text") or "") if delta.get("type") == "text_delta" else ""
                                    if piece:
                                        parts.append(piece)
                                        spoken.add(piece)
                                elif kind == "message_stop":
                                    frames.hurry()
                                elif kind == "error":
                                    spoken.pour()
                                    trace.end("llm", span, status="failed", error_kind="provider")
                                    err = (ev.get("error") or {}).get("message") or "stream error"
                                    await _settle(res, None, None)
                                    return self._fail(started, f"api error: {err}", raw=frames.raw)
                            spoken.pour()
        except httpx.TimeoutException:
            trace.end("llm", span, status="timeout", error_kind="timeout")
            await _settle(res, None, None)
            return self._fail(started, "timeout")
        except httpx.HTTPError as exc:
            trace.end("llm", span, status="failed", error_kind="connection")
            await _settle(res, None, None)
            return self._fail(started, f"api connection failed: {exc}")
        except BaseException as exc:
            trace.end("llm", span, status="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                      error_kind="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed")
            _settle_now(res, None, None)
            raise
        # `max_tokens` 에서 끊긴 응답도 실제 사용량으로 정산한다(`_result` 가 실패로 바꾸기 전)
        await _settle(res, bill.measured, bill.stop)
        result = self._result("".join(parts), started, bill.usage, frames.raw, bill.stop)
        observed = anthropic_tokens(bill.usage) or {}
        if not bill.final_output:
            observed.pop("output", None)  # message_start의 출력은 도중의 값이다.
        trace.end("llm", span, tokens=observed, status=("completed" if bill.stop else "unknown") if result.ok else "failed",
                  error_kind=error_kind(result.error) if not result.ok else None)
        return result

    def _fail(self, started: float, error: str, *, raw: str = "") -> AdapterResult:
        """실패한 답. 벤더가 오류에 받은 키를 되뇌어도 오류와 원문에는 남기지 않는다."""
        key = self._headers().get("x-api-key")
        error, raw = (text.replace(key, "[key]") if key else text for text in (error, raw))
        return AdapterResult(text="", duration=time.time() - started, tokens={}, raw=raw, ok=False, error=error)


class StreamBill:
    """흐르는 답 하나의 사용량과 끝 사유. 정산에 쓰는 값은 `measured` 다 - 모르면 None 이고, 그러면 예약액을 쓴 것으로 센다.

    끝 사유가 든 `message_delta` 를 못 받은 스트림은 도중에 끊긴 것(정상 EOF 라도)이라 `message_start` 의 입력 · 작은 출력만 있을 수 있다 - 모름이다. 끝 사유가 있어도 마지막
    `message_delta` 가 최종 출력 사용량을 못 실었으면 남은 출력값은 `message_start` 의 중간값(보통 1)이다. 그것을 실제 사용량으로 정산하면 출력 예약이 승인으로 돌아가 같은 응답이
    되풀이될수록 하드 상한을 넘겨 보내게 된다. 이것도 모름이다(2회차 리뷰 P0)."""

    def __init__(self) -> None:
        self.usage: dict[str, Any] = {}
        self.stop: Any = None
        self.final_output = False       # 마지막 `message_delta` 가 과금하는 출력 토큰(누적)을 유효한 정수로 실었는가 - 앞 델타의 값은 누적 도중이다
        self.error: Optional[str] = None                      # 답 도중에 벤더가 말한 오류
        self.ended = self.broken = self.counted = False
        self._rest = b""

    def read(self, ev: dict[str, Any]) -> None:
        kind = ev.get("type")
        if kind == "message_start":
            self._add((ev.get("message") or {}).get("usage"))
        elif kind == "message_delta":
            tail = ev.get("usage")
            self._add(tail)
            self.final_output = isinstance(tail, dict) and _is_count(tail.get("output_tokens"))
            self.stop = (ev.get("delta") or {}).get("stop_reason") or self.stop
        elif kind == "message_stop":
            self.ended = True
        elif kind == "error":
            said = ev.get("error")
            self.error = str((said.get("message") if isinstance(said, dict) else said) or "stream error")
            self.broken = True

    def _add(self, usage: Any) -> None:
        """보낸 입력은 답이 흐르는 동안 줄지 않는다. 뒤에 온 빈 값(`null`)이나 더 작은 수가 앞의 수를 지우면 이미 쓴 입력이 공짜가 된다. 출력만은 앞의 것이 도중의 값이라 뒤의 것이 맞다."""
        for name, value in (usage if isinstance(usage, dict) else {}).items():
            before = self.usage.get(name)
            less = name != "output_tokens" and _is_count(value) and _is_count(before) and value < before
            if value is not None and not less:
                self.usage[name] = value

    def feed(self, data: bytes) -> None:
        """온 대로 흘려보낼 바이트에서 사용량만 읽는다 - 낱말마다의 사건은 풀지 않는다."""
        *lines, self._rest = (self._rest + data).split(b"\n")
        for line in lines:
            if line.startswith(b"data:") and (b'"message_' in line or b'"error"' in line):
                try:
                    ev = json.loads(line[5:])
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    self.read(ev)

    @property
    def measured(self) -> Optional[dict[str, Any]]:
        return self.usage if self.stop and self.final_output and not self.broken else None


# ── 띄운 프로그램의 요청을 대신 보낸다 ──────────────────────────────────────────
#: 중계가 아는 본문의 칸과 블록. 모르는 것이 있으면 보내지 않는다 - 새 칸이 돈을 더 쓰는 것인지 알 수 없다
_RELAYED = frozenset({"model", "stream", "messages", "max_tokens", "thinking", "output_config", "system", "temperature", "stop_sequences", "tools"})
_BLOCKS = frozenset({"text", "thinking", "redacted_thinking", "tool_use", "tool_result", "image", "tool_addition", "tool_removal"})
_RESULT_BLOCKS = frozenset({"text", "image"})
#: 장당 상한(`inline_images.tokens_per_image`)으로 세는 그림. 다른 자료를 그림이라고 부르면 그 바이트를 세지 못한다
_PICTURES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
#: 대화 도중에 도구를 더하고 빼는 블록을 벤더가 읽게 하는 표지 - 부른 쪽이 실었을 때만 그대로 싣는다
_TOOL_CHANGES = "mid-conversation-tool-changes-2026-07-01"
_FLOWS = b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ncache-control: no-store\r\ntransfer-encoding: chunked\r\nconnection: close\r\n\r\n"


class MessagesRelay:
    """Nabla 가 띄운 프로그램의 Messages 요청을 이 프로세스가 대신 보낸다(D880) - `async with` 안에서만 열려 있다.

    그래서 그 프로그램에도 비용 문이 선다. 프로그램이 받는 것은 이 PC 안의 주소(`address`)와 이 중계에서만 통하는 한 번짜리 열쇠(`token`)뿐이고, 진짜 키를 실은 요청은 모두 여기서 훅
    (`_reserve` · `_settle`)을 지나 나간다. 그 프로그램이 부른 하위 에이전트의 요청도 이 길뿐이다.

    요청은 받은 대로 넘기지 않는다. 아는 칸만 든 본문을 다시 적어 보내고, 모델은 승인한 하나이며, 출력 상한은 `output_cap` 을 넘지 못한다. 본문의 바이트로 입력 토큰의 상한을 잴 수
    없는 것(벤더가 돌리는 도구 · 벤더에 올려 둔 파일 · 주소로 적은 그림)이 들었으면 보내지 않는다. 답은 온 대로 줄마다 흘려보내되, 사용량이 다 왔으면 정산부터 하고 그 줄을 넘긴다 - 다음
    요청이 앞 요청의 예약과 부딪히지 않는다. 부른 쪽이 떠나면 벤더와의 연결도 끊는다(더 만들어지지 않게)."""

    BODY = 32 * 2**20               # 요청 하나의 가장 큰 본문
    ARRIVE, CONNECT, LINGER = 60.0, 30.0, 2.0

    def __init__(self, guard: Any, *, model: str, url: str, key: str, output_cap: int, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.guard, self.model, self.url, self.output_cap = guard, model, url.rstrip("/"), output_cap
        self.token, self.address = secrets.token_urlsafe(32), ""
        self.denied: Optional[str] = None       # 비용 문이 보내지 않은 까닭 - 어댑터의 오류가 이 문장이다
        self.failure: Optional[str] = None      # 마지막으로 답을 받지 못한 까닭(`api 402: …` 같은 어댑터의 어휘). 다음 답이 오면 지운다
        self._key, self._transport = key, transport
        self._spent, self._unknown = {"input": 0, "output": 0, "cached": 0, "requests": 0}, 0
        self._server: Optional[asyncio.Server] = None
        self._open: set[asyncio.Task] = set()
        self._closed = False

    async def __aenter__(self) -> "MessagesRelay":
        from backend import _winaccept

        _winaccept.install()
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.address = f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self._closed = True
        self._server.close()
        open_now = list(self._open)
        for task in open_now:
            task.cancel()
        await asyncio.gather(*open_now, return_exceptions=True)

    def tokens(self) -> dict[str, Any]:
        """지금까지 나간 요청 모두의 토큰(하위 에이전트 포함). 사용량을 모르는 요청이 있었으면 하한이라고 말한다(`incomplete`)."""
        if not self._spent["requests"]:
            return {}
        known = {name: count for name, count in self._spent.items() if count or name != "cached"}
        return {**known, "total": known["input"] + known["output"], **({"incomplete": True} if self._unknown else {})}

    def unsaid(self, text: str) -> str:
        """키를 지운 글. 벤더가 오류에 받은 키를 되뇌면 그 글이 하네스와 실행 기록에 남는다."""
        return text.replace(self._key, "[key]")

    # ── 이 PC 안의 접속 ────────────────────────────────────────────────
    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._closed:                                      # 닫는 사이에 들어온 접속은 닫은 뒤에 여기로 온다
            return writer.close()
        task = asyncio.ensure_future(self._serve(reader, writer))
        self._open.add(task)
        task.add_done_callback(self._open.discard)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await self._request(reader, writer)
            if request is None:
                return
            work = asyncio.ensure_future(self._forward(*request, writer))
            gone = asyncio.ensure_future(reader.read(1))      # 요청 하나에 접속 하나다 - 더 오는 것은 끊긴 것뿐이다
            try:
                await asyncio.wait({work, gone}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                work.cancel()
                gone.cancel()
                await asyncio.gather(work, gone, return_exceptions=True)
            if not work.cancelled() and (exc := work.exception()) is not None and not isinstance(exc, OSError):
                _log.warning("a relayed model request failed (%s)", type(exc).__name__)
        except (OSError, EOFError, TimeoutError, asyncio.LimitOverrunError):
            pass                                              # 다 보내기 전에 끊었거나 HTTP 가 아니다
        finally:
            writer.close()

    async def _request(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> Optional[tuple[bytes, bool]]:
        """요청 하나 → (본문, 도구를 바꾸는 표지). 받지 않을 요청이면 답하고 None 이다."""
        async with asyncio.timeout(self.ARRIVE):
            line, headers = _head_of(await reader.readuntil(b"\r\n\r\n"))
            length = headers.get("content-length", "")
            if not hmac.compare_digest(headers.get("x-api-key", "").encode(), self.token.encode()):
                refusal = (401, "authentication_error", "This address answers only the program that Nabla started")
            elif line != "POST /v1/messages":
                refusal = (404, "not_found_error", "Nabla sends only model requests from here")
            elif not (length.isascii() and length.isdecimal()) or "transfer-encoding" in headers:
                refusal = (411, "invalid_request_error", "The request must say its length")
            elif int(length) > self.BODY:
                refusal = (413, "request_too_large", "The request is too large")
            else:
                return await reader.readexactly(int(length)), _TOOL_CHANGES in headers.get("anthropic-beta", "")
        await self._say(writer, *refusal)
        writer.write_eof()                                    # 남은 본문을 읽어 버리고 닫는다 - 곧바로 닫으면 Windows 에서 방금 보낸 답까지 사라진다
        async with asyncio.timeout(self.LINGER):
            while await reader.read(65536):
                pass
        return None

    @staticmethod
    async def _say(writer: asyncio.StreamWriter, status: int, kind: str, message: str) -> None:
        await MessagesRelay._answer(writer, status, json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode(), {})

    @staticmethod
    async def _answer(writer: asyncio.StreamWriter, status: int, body: bytes, headers: dict[str, str]) -> None:
        said = {"content-type": "application/json", **headers, "content-length": str(len(body)), "connection": "close"}
        head = [f"HTTP/1.1 {status} {http.client.responses.get(status, 'Error')}", *(f"{name}: {value}" for name, value in said.items())]
        writer.write("\r\n".join(head).encode("latin-1", "replace") + b"\r\n\r\n" + body)
        await writer.drain()

    # ── 벤더로 나가는 요청 ──────────────────────────────────────────────
    async def _forward(self, raw: bytes, changes_tools: bool, writer: asyncio.StreamWriter) -> None:
        checked = await asyncio.to_thread(self._checked, raw)
        if isinstance(checked, str):
            self.failure = f"api: {checked}"
            return await self._say(writer, 400, "invalid_request_error", checked)
        body, payload = checked
        asking = asyncio.ensure_future(_reserve(self.guard, body))
        try:
            res, denied = await asyncio.shield(asking)
        except asyncio.CancelledError:                        # 예약을 적는 사이에 떠났다 - 보내지 않았으니 돌려준다
            res, _denied = await asking
            if res is not None:
                res.release()
            raise
        if denied is not None:
            self.denied = denied
            return await self._say(writer, 402, "billing_error", denied)
        bill, begun = StreamBill(), False
        try:
            from backend import loopback_peer

            async with loopback_peer.pooled_async_client(self.url, transport=self._transport) as client:
                async with client.stream(
                    "POST", f"{self.url}/messages", content=payload, headers=self._headers(changes_tools),
                    timeout=httpx.Timeout(None, connect=self.CONNECT),
                ) as resp:
                    if resp.status_code != 200:
                        answer = self.unsaid((await resp.aread()).decode("utf-8", "replace"))
                        await self._finish(res, bill)
                        self.failure = f"api {resp.status_code}: {answer[:200]}"
                        return await self._answer(writer, resp.status_code, answer.encode(),
                                                  {name: resp.headers[name] for name in ("content-type", "retry-after") if name in resp.headers})
                    writer.write(_FLOWS)
                    begun, rest = True, b""
                    async for data in resp.aiter_bytes():
                        bill.feed(data)
                        if bill.ended:
                            await self._finish(res, bill)
                        whole, end, rest = (rest + data).rpartition(b"\n")
                        await self._pass_on(writer, whole + end)
            await self._finish(res, bill)
            await self._pass_on(writer, rest)
            writer.write(b"0\r\n\r\n")
            await writer.drain()
        except httpx.HTTPError as exc:
            bill.broken = True
            await self._finish(res, bill)
            if bill.error is None:
                self.failure = f"api connection failed: {self.unsaid(str(exc))}"
            if not begun:                                     # 도중에 끊긴 답은 끝맺지 않고 닫는다 - 받는 쪽도 끊긴 것으로 읽는다
                await self._say(writer, 502, "api_error", "Nabla could not reach the model")
        except BaseException:
            bill.broken = True
            if self._count(bill):
                _settle_now(res, None, None)
            raise

    async def _pass_on(self, writer: asyncio.StreamWriter, data: bytes) -> None:
        """답의 끝난 줄들을 넘긴다. 답 도중의 오류도 받은 키를 되뇔 수 있어 가린다 - 키가 두 조각에 걸치므로 줄이 끝나기 전에는 넘기지 않는다."""
        if data := data.replace(self._key.encode(), b"[key]"):
            writer.write(b"%x\r\n%b\r\n" % (len(data), data))
            await writer.drain()

    def _headers(self, changes_tools: bool) -> dict[str, str]:
        return {"content-type": "application/json", "accept": "text/event-stream", "accept-encoding": "identity",
                "anthropic-version": ANTHROPIC_VERSION, "x-api-key": self._key, **({"anthropic-beta": _TOOL_CHANGES} if changes_tools else {})}

    def _checked(self, raw: bytes) -> tuple[dict[str, Any], bytes] | str:
        """보낼 본문과 그 바이트. 보내지 않을 요청이면 까닭 한 줄이다."""
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return "the request is not JSON"
        if why := _uncapped(body, self.model):
            return why
        asked = body.get("max_tokens")
        body["max_tokens"] = min(asked, self.output_cap) if _is_count(asked) and asked else self.output_cap
        def written(doc: dict[str, Any]) -> str:
            return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))

        try:
            return body, written(body).encode("utf-8")
        except UnicodeEncodeError:                            # 도구의 출력이 글자 가운데에서 잘렸다(짝 없는 서로게이트) - 벤더도 받지 않는 글이다
            # 고친 글에서는 다르던 두 칸의 이름이 같아질 수 있다 - 읽어 낸 본문을 다시 적어, 예약한 것과 보내는 것을 같게 한다
            body = json.loads(written(body).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace"))
            return body, written(body).encode("utf-8")

    def _count(self, bill: StreamBill) -> bool:
        """이 요청을 합계에 한 번 더한다. 이미 더했으면(= 이미 정산했으면) False."""
        if bill.counted:
            return False
        from backend import spend_guard

        bill.counted = True
        self._spent["requests"] += 1
        tokens = spend_guard.tokens_of("anthropic", spend_guard.flatten_usage(bill.measured))
        if tokens is None:
            self._unknown += 1
            if bill.error is not None:
                self.failure = f"api error: {self.unsaid(bill.error)[:200]}"
        else:
            self.failure = None
            for name, count in tokens.items():
                self._spent[name] += count
        return True

    async def _finish(self, res: Any, bill: StreamBill) -> None:
        if self._count(bill):
            await _settle(res, bill.measured, bill.stop)


def _head_of(head: bytes) -> tuple[str, dict[str, str]]:
    """요청의 머리 → (`방법 경로`, 이름이 소문자인 칸들). 한 이름이 거듭 오면 이어 적는다 - 길이나 열쇠가 둘이면 어느 쪽으로도 읽히지 않는다."""
    first, *rest = head.decode("latin-1").split("\r\n")
    headers: dict[str, str] = {}
    for line in rest:
        name, colon, value = line.partition(":")
        if colon:
            key = name.lower()
            headers[key] = f"{headers[key]}, {value.strip()}" if key in headers else value.strip()
    return first.rpartition(" ")[0], headers


def _uncapped(body: Any, model: str) -> Optional[str]:
    """이 본문을 보내면 비용의 상한을 지킬 수 없는 까닭. 보내도 되면 None."""
    if not isinstance(body, dict):
        return "the request is not a JSON object"
    if unknown := sorted(set(body) - _RELAYED):
        return f"Nabla can't cap the cost of a request with '{unknown[0][:40]}'"
    if body.get("model") != model:
        return f"only {model} is approved here"
    if body.get("stream") is not True:
        return "Nabla relays only streamed answers"
    messages, tools = body.get("messages"), body.get("tools") or []
    if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages) or not isinstance(tools, list):
        return "the request has no messages"
    ran_there = next((f"tool {tool.get('type') if isinstance(tool, dict) else tool}" for tool in tools
                      if not isinstance(tool, dict) or tool.get("type") not in (None, "custom")), None)
    listed = frozenset(str(tool.get("name")) for tool in tools if isinstance(tool, dict))
    hidden = ran_there or _hidden(body.get("system"), frozenset({"text"})) or next(filter(None, (_hidden(m.get("content"), _BLOCKS, listed) for m in messages)), None)
    return f"Nabla can't cap the cost of a request with '{hidden[:40]}'" if hidden else None


def _hidden(content: Any, known: frozenset[str], tools: frozenset[str] = frozenset()) -> Optional[str]:
    """본문의 바이트로 토큰의 상한을 잴 수 없는 블록의 이름. 없으면 None. `tools` 는 이 요청이 선언한 도구의 이름이다."""
    if content is None or isinstance(content, str):
        return None
    if not isinstance(content, list):
        return "content"
    for block in content:
        kind = block.get("type") if isinstance(block, dict) else None
        if not isinstance(kind, str) or kind not in known:
            return f"block {kind}"
        source = block.get("source") if kind == "image" else None
        if kind == "image" and (not isinstance(source, dict) or source.get("type") != "base64"):
            return "image by reference"
        if kind == "image" and (source.get("media_type") not in _PICTURES or not isinstance(source.get("data"), str)):
            return "image of another kind"
        tool = block.get("tool") if kind in ("tool_addition", "tool_removal") else None
        if kind in ("tool_addition", "tool_removal") and (not isinstance(tool, dict) or tool.get("type") != "tool_reference" or tool.get("name") not in tools):
            return f"{kind} of an unlisted tool"            # 요청의 `tools` 에 있는 것을 이름으로만 켜고 끈다 - 벤더의 도구가 이 길로 들어오지 못한다
        if kind == "tool_result" and (inner := _hidden(block.get("content"), _RESULT_BLOCKS)):
            return inner
    return None


# 종량 비용 문의 요청 층(Nebula N1 design §6.4) - OpenAI 호환 어댑터와 같은 훅 · 같은 정산이다. 훅이 없으면 아래는 아무것도 하지 않는다.
async def _reserve(guard, body):
    from backend.spend_guard import Denied

    got = await asyncio.to_thread(guard.reserve, body)
    return (None, got.error) if isinstance(got, Denied) else (got, None)


async def _settle(res, usage, finish):
    if res is not None:
        await asyncio.to_thread(res.settle, usage if usage else None, finish)


def _settle_now(res, usage, finish):
    if res is not None:
        res.settle(usage if usage else None, finish)


def _is_count(value: Any) -> bool:
    """토큰 수로 쓸 수 있는 값인가 - 0 이상의 정수(불리언 제외). 0 도 유효한 최종값이다."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _tokens_of(usage: dict[str, Any]) -> dict[str, Any]:
    """Anthropic usage → `{input, output}`. 캐시 토큰(`cache_creation_input_tokens`·`cache_read_input_tokens`)은 input 에 합산한다 — 가격 분리는 carry."""
    if not usage:
        return {}
    inp = int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0) \
        + int(usage.get("cache_read_input_tokens") or 0)
    return {"input": inp, "output": int(usage.get("output_tokens") or 0)}
