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
"""
from __future__ import annotations

import asyncio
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

    def __init__(self, model_entry: dict[str, Any], transport: Optional[httpx.AsyncBaseTransport] = None):
        super().__init__(model_entry)
        api = model_entry.get("api") or {}
        self.base_url = (api.get("base_url") or "https://api.anthropic.com/v1").rstrip("/")
        self.api_model = api.get("model") or model_entry.get("id")
        self.api_key_env = api.get("api_key_env") or default_key_env("ANTHROPIC_API_KEY", self.base_url)
        self.max_tokens = int(api.get("max_tokens") or DEFAULT_MAX_TOKENS)
        self._transport = transport  # 테스트 주입용

    def _headers(self) -> dict[str, str]:
        load_env()
        headers = {"content-type": "application/json", "anthropic-version": ANTHROPIC_VERSION}
        if self.api_key_env:
            headers["x-api-key"] = api_key(self.api_key_env)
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
        usage: dict[str, Any] = {}
        nid = node_spec.get("id")
        patient = bool(node_spec.get("_patient"))
        spoken = api_stream.Spoken(on_progress, nid, patient=patient)
        stop: Any = None
        final_output = False          # 마지막 `message_delta` 가 과금하는 출력 토큰(누적)을 유효한 정수로 실었는가 - `message_start` 의 출력값은 도중의 값(보통 1)이라 최종값이 아니다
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
                                if kind == "message_start":
                                    usage.update((ev.get("message") or {}).get("usage") or {})
                                elif kind == "content_block_delta":
                                    delta = ev.get("delta") or {}
                                    piece = str(delta.get("text") or "") if delta.get("type") == "text_delta" else ""
                                    if piece:
                                        parts.append(piece)
                                        spoken.add(piece)
                                elif kind == "message_delta":
                                    tail = ev.get("usage")
                                    usage.update(tail if isinstance(tail, dict) else {})
                                    final_output = isinstance(tail, dict) and _is_count(tail.get("output_tokens"))      # 마지막 델타가 정한다 - 앞 델타의 값은 누적 도중이다
                                    stop = (ev.get("delta") or {}).get("stop_reason") or stop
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
        # `max_tokens` 에서 끊긴 응답도 실제 사용량으로 정산한다(`_result` 가 실패로 바꾸기 전). 끝 사유가 든 `message_delta` 를 못 받은 스트림은 도중에 끊긴 것(정상 EOF 라도)이라 `message_start` 의
        # 입력 · 작은 출력만 있을 수 있다 - 모름이다(예약액을 쓴 것으로 센다). 끝 사유가 있어도 마지막 `message_delta` 가 최종 출력 사용량을 못 실었으면 `usage` 에 남은 출력값은 `message_start` 의
        # 중간값이다 - 그것을 실제 사용량으로 정산하면 출력 예약이 승인으로 돌아가 같은 응답이 되풀이될수록 하드 상한을 넘겨 보내게 된다. 이것도 모름이다(2회차 리뷰 P0)
        await _settle(res, usage if stop and final_output else None, stop)
        result = self._result("".join(parts), started, usage, frames.raw, stop)
        observed = anthropic_tokens(usage) or {}
        if not final_output:
            observed.pop("output", None)  # message_start의 출력은 도중의 값이다.
        trace.end("llm", span, tokens=observed, status=("completed" if stop else "unknown") if result.ok else "failed",
                  error_kind=error_kind(result.error) if not result.ok else None)
        return result

    @staticmethod
    def _fail(started: float, error: str, *, raw: str = "") -> AdapterResult:
        return AdapterResult(text="", duration=time.time() - started, tokens={}, raw=raw, ok=False, error=error)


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
