"""OpenAI 호환 API 어댑터 — DeepSeek / Ollama(Qwen) / Gemini API / OpenAI 를 하나로 커버.

셋 다 `POST {base_url}/chat/completions` 를 말한다(models.json 의 api 블록이 차이를 기술).
CLI 어댑터와 동일한 AdapterResult 계약을 지키므로 graph_runner 는 무수정.

한계(v1): 파일 조작 불가(agentic=false), 이미지 첨부 미전달. 사고 역할(verifier/judge/orchestrator)에 적합.
세션(S13): 벤더 세션은 없지만 `history`(세션 층이 기억 파일에서 꺼낸 최근 쌍)를 받아 `messages` 앞에 둔다 — `accepts_history`.
스트리밍(S13): `on_progress` 가 있고 **툴벨트가 닫혀 있을 때만** `stream: true` 로 SSE 를 읽어 `delta.content` 를 흘린다. 툴 라운드가
있으면 JSON 한 번(스트림 안의 tool_calls 조립은 안 한다 — carry). 단일 라운드의 tokens 모양 `{input, output}` 은 그대로다.

MCP(D63): 노드가 `mcp` 로 서버를 고르면 **여기가 MCP 호스트가 된다** — tools 를 요청에 싣고
tool_calls 를 실행해 되먹이는 루프를 call() 안에서 돈다. 루프를 어댑터 밖(graph_runner)으로
올리지 않는 이유는 `_call_with_policy` 의 while 이 '재시도·모델 폴백' 예산 루프라, 거기에
툴 라운드를 얹으면 툴 한 번에 호출 예산이 깎이고 툴 실패가 모델 폴백을 유발하기 때문이다.
call() 안에 두면 중지(request_stop)·타임아웃도 그대로 상속된다. 러너가 노드 사본에 기억 다리(`_memory_mcp`)를 얹으면(Del 의 설계 턴, D581)
그 다리도 같은 묶음에 붙는다(`_attached_servers`).

생각 모드의 `reasoning_content`(DeepSeek 등): 도구(`tools`)가 든 요청은 이전 어시스턴트 메시지의 `reasoning_content` 를 이후 모든 요청에
**그대로** 되돌려야 하고, 빠지면 서버가 400 을 낸다(공식 생각 모드 문서 — 도구 호출이 없던 턴도 포함). 되돌릴 것은 서버가 응답에 준 값뿐이다:
생각을 끈 요청(`reasoning_effort: "none"`)은 서버가 안 주므로 어댑터가 빈 칸을 지어내지 않는다 — 판정은 요청의 강도 값이 아니라 응답에 실제로
있는가로 한다(`_echo_message`). 이 어댑터가 닿는 범위는 한 번의 `call()` 안의 라운드들과 `history` 로 받은 메시지들이다 — 도구 호출이 없는
마지막 라운드는 이 호출 안에서 더 이어지지 않아 되돌릴 자리가 없고, 다음 턴이 `history` 에 실어 오는 `reasoning_content` 는 그대로 통과시킨다
(세션 기억 파일이 그 칸을 저장하는 일은 이 어댑터 밖이다).
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from backend import api_stream
from backend.adapter_trace import InvocationTrace, error_kind, openai_tokens
from backend.env import api_key, load_env
from backend.executor.adapters import progress
from backend.executor.adapters.base import DEFAULT_PERMISSION, NETWORK_NA, Adapter, AdapterResult, is_quota_error
from backend.spend_guard import guard_of

# 정상 종료가 아닌 finish_reason — 잘렸거나(length), 막혔거나(content_filter), 상류가 응답 도중 실패했다
# (error — OpenRouter 는 200 스트림 도중 이것과 `error` 조각을 보낸다). 전부 성공이 아니다(D116): 반쪽 답이
# `ok` 로 하류 노드의 인계물이 되면 "검증을 통과한 것만 다음으로" 가 깨진다(2026-09-25 감사, MockTransport 재현).
_BAD_FINISH = {
    "length": "output truncated at the token limit",
    "content_filter": "output blocked by the provider's content filter",
    "error": "the provider failed mid-response",
}
#: 도구 라운드마다의 사용량을 모으는 비공개 칸 - `_metered` 가 결과에서 걷어 내고 `per_request` 로 바꾼다
_ROUNDS = "_rounds"
#: 기억만 찾는 호출(D799)이 도구를 실어 보내는 요청의 상한 — 찾기, 열기, 한 번 더 찾고 열기, 답
_LOOKUP_ROUNDS = 5


def _stream_error(obj: Any) -> Optional[str]:
    """SSE 조각·응답 본문 속 상류 오류 → `api error: …`(anthropic 어댑터와 같은 어휘). 없으면 None."""
    err = obj.get("error") if isinstance(obj, dict) else None
    if not err:
        return None
    if isinstance(err, dict):
        msg = str(err.get("message") or err.get("type") or "stream error")
        code = err.get("code")
        return f"api error: {msg}" + (f" ({code})" if code is not None and str(code) not in msg else "")
    return f"api error: {err}"


def _finish_problem(reason: Any) -> Optional[str]:
    """정상 종료가 아닌 finish_reason 의 오류 문구. 정상(stop·tool_calls·없음)이면 None."""
    what = _BAD_FINISH.get(str(reason)) if reason else None
    return f"api: {what} (finish_reason={reason})" if what else None


# ── 종량 비용 문의 요청 층(Nebula N1 design §6.4) ─────────────────────────────
# 노드 명세의 비공개 칸 `_spend_guard`(`spend_guard.Guard`)가 있을 때만 모든 유료 전송 자리(`_post` · `_stream_round` · `_stream_once`)가 보내기 전에 최악 비용을
# 예약하고 응답 뒤 정산한다. 훅이 없으면 요청은 지금과 바이트로 같다(출력 상한도 싣지 않는다). 예약 줄이 내구로 적히는 순간이 "보냄" 이다 - 그 뒤에는 다시 재지 않고 보낸다.
async def _reserve(guard, body):
    """(예약, 오류) - 못 보내면 예약은 None 이고 오류가 호출을 끝내는 문장이다. 장부 쓰기는 파일 입출력이라 스레드에서 한다."""
    from backend.spend_guard import Denied

    got = await asyncio.to_thread(guard.reserve, body)
    return (None, got.error) if isinstance(got, Denied) else (got, None)


async def _settle(res, usage, finish):
    """응답이 왔다 - 어댑터가 응답을 D116 의 실패로 바꾸기 **전에** 원시 사용량 · 끝 사유로 정산한다. 사용량을 모르면(None) 예약액을 쓴 것으로 센다."""
    if res is not None:
        await asyncio.to_thread(res.settle, usage if usage else None, finish)


def _settle_now(res, usage, finish):
    """취소 · 예외로 코루틴이 풀리는 자리에서의 정산 - 보낸 뒤 응답을 못 받았으므로 예약액을 쓴 것으로 센다(동기 한 번)."""
    if res is not None:
        res.settle(usage if usage else None, finish)


def _attached_servers(node_spec: dict[str, Any]) -> list[dict[str, Any]]:
    """러너가 이 호출에 얹은 기억 다리(`_memory_mcp` — `memory.keys.bridge_server` 의 꼴, D581)와 로컬 모델 도구의 다리(`_model_mcp` — `mcp/model_bridge.py`) →
    도구 묶음이 그대로 띄울 stdio 서버 정의. 이 어댑터가 도구 루프의
    호스트라(D63) 다리도 여기서 뜨고, 모델에는 `nabla-memory__memory_write` 꼴의 함수로 보인다. 자식 환경은 최소 시스템 변수와 다리의 env 뿐이다(`client._stdio_env`).
    열쇠는 묶음이 툴 결과 · 오류 · 기록에서 가리는 값으로 적는다(`_secret_sources`). 다리가 없거나 꼴이 틀리면 빈 목록이다."""
    from backend.memory.keys import ENV, SERVER_NAME

    servers = []
    if isinstance(node_spec.get("_memory_lookup"), dict):
        from backend.mcp import memory_lookup

        servers.append(memory_lookup.declaration(node_spec["_memory_lookup"]["server"], node_spec["_memory_lookup"]["key"]))
    for spec in (node_spec.get("_memory_mcp"), node_spec.get("_model_mcp")):
        if not isinstance(spec, dict) or not isinstance(spec.get("command"), str) or not spec["command"]:
            continue
        env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()}
        servers.append({"id": str(spec.get("name") or SERVER_NAME), "transport": "stdio", "command": spec["command"],
                        "args": [str(a) for a in spec.get("args") or ()], "env": env, "enabled": True,
                        **({"tool_timeout_sec": spec["tool_timeout_sec"]} if spec.get("tool_timeout_sec") else {}),
                        "_secret_sources": {ENV: "memory key"} if env.get(ENV) else {}})
    return servers


def _stream_complete(finish: Any, stream_err: Optional[str]) -> bool:
    """SSE 가 끝까지 읽혔는가 - 끝 사유를 받았고 상류의 오류 조각이 없다. 아니면 스트림이 도중에 끊긴 것(정상 EOF 로 끝났어도)이라 그 안의 `usage` 는 도중의 값일 수 있어 정산에 쓰지 않는다
    (예약액을 쓴 것으로 센다 - 이미 생성돼 과금된 출력을 모르기 때문이다)."""
    return bool(finish) and finish != "error" and not stream_err


class OpenAICompatAdapter(Adapter):
    accepts_history = True          # 세션 층(HeadlessSession)이 기억 파일의 최근 쌍을 `history=` 로 준다(S13)
    # 능력 선언(A-13) — HTTP, 노드 `mcp` 는 이 어댑터가 호스트가 되어 툴 루프로 쓴다(D63), 파일·명령은 못 만진다
    prompt_channel = "http"
    consumes_mcp = True
    bundle_mcp_transports = ("stdio", "http")
    enforces_permission = "n/a"
    # 자기 네트워크 도구는 없다 — 모델이 부를 수 있는 네트워크는 노드가 고른 MCP 서버뿐이다(D403). 노드에 MCP 가 있으면 차단 요청은 프롬프트의 부탁뿐이라고 낮춰 적는다
    # (`permissions._narrowed`, D406 — 서버는 이 어댑터가 호스트하지만 서버가 하는 일을 막는 스위치는 없다)
    network_levels = NETWORK_NA
    # 세션은 Nabla 의 기억 파일이고 쌍은 모델과 무관한 글이라 다른 모델이 그대로 받는다(D535, `api_memory`)
    resume_switches_model = True
    # Chat 첨부의 그림을 사용자 메시지의 `image_url` 칸(data URL)으로 싣는다(D585) — OpenAI · Gemini · xAI · DeepSeek 의 chat completions 가 같은 칸을 받는다
    inline_images = True

    def __init__(self, model_entry: dict[str, Any], transport: Optional[httpx.AsyncBaseTransport] = None):
        super().__init__(model_entry)
        api = model_entry.get("api") or {}
        self.base_url = (api.get("base_url") or "").rstrip("/")
        self.api_model = api.get("model") or model_entry.get("id")
        self.api_key_env = api.get("api_key_env")
        self.weights_digest = api.get("weights_digest")  # Nabla Labs 모델만 적는다(`_current`)
        self.json_mode = api.get("json_mode", True)  # response_format 미지원 프로바이더는 false
        self._transport = transport  # 테스트 주입용

    def _pooled_client(self, timeout: Optional[float]):
        """반복 API 호출에서 TCP+TLS 연결을 재사용하는 컨텍스트 매니저(테스트 transport 가 있으면 `_client` 로 내려간다)."""
        from backend import local_models, loopback_peer

        return loopback_peer.pooled_async_client(
            self.base_url,
            timeout=timeout,
            trust_env=not local_models.is_loopback_url(self.base_url),
            transport=self._transport,
        )

    def _client(self, timeout: Optional[float]) -> httpx.AsyncClient:
        """이 끝점의 HTTP 클라이언트. 루프백 서버(Ollama · LM Studio …)로 가는 호출은 환경의 프록시(`HTTP(S)_PROXY`)를 쓰지 않는다 - `NO_PROXY` 에
        루프백이 없으면 로컬 프롬프트가 프록시로 나간다(탐지 `local_models` 와 같은 정책)."""
        from backend import local_models, loopback_peer

        trust_env = not local_models.is_loopback_url(self.base_url)
        return httpx.AsyncClient(timeout=httpx.Timeout(timeout), transport=self._transport,
                                 trust_env=trust_env,
                                 verify=loopback_peer.verify_for_url(self.base_url, trust_env=trust_env))

    async def _current(self, model: str) -> tuple["OpenAICompatAdapter", str, Optional[str]]:
        """이번 호출이 부를 주소를 쥔 어댑터 · 모델 이름 · 부를 수 없는 까닭. Labs 는 엔진이나 문맥 크기만 바꿔도 판을 올리고 주소와 이름에 그 판을 적는다 -
        endpoint 와 가중치가 같으면 같은 모델이므로 지금의 판을 부르고, 아니면 다른 모델로 넘어가지 않고 멈춘다. 노드가 저장한 이름은 그 모델의 옛 판일 때만
        바꾼다. 어댑터 하나를 여러 노드가 함께 쓰므로 주소는 자기 칸이 아니라 사본에 적는다."""
        from backend import local_models

        endpoint = local_models.labs_endpoint_of(self.base_url) if self.weights_digest else None
        if endpoint is None:
            return self, model, None
        try:
            row = await asyncio.to_thread(local_models.find_model, f"labs:{endpoint}", weights_digest=self.weights_digest, labs_url=self.base_url)
        except local_models.LocalModelError as exc:
            return self, model, str(exc)
        here = copy.copy(self)
        here.base_url = row["serve_base_url"]
        return here, row["id"] if model.partition("@")[0] == self.api_model.partition("@")[0] else model, None

    def _headers(self) -> dict[str, str]:
        load_env()
        headers = {"Content-Type": "application/json"}
        if self.api_key_env:
            key = api_key(self.api_key_env)
            headers["Authorization"] = f"Bearer {key}"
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
        # API 모델은 파일 조작 불가(agentic=false) — artifacts/context_md 는 해당 없음
        # 노드별 submodel 이 registry 기본(api.model)보다 우선 — CLI 어댑터와 동일 규칙
        model = (node_spec.get("model") or {}).get("submodel") or self.api_model
        started = time.time()
        named = (self.base_url, model)       # 고른 그대로의 이름 — 도구를 거절한 모델을 이것으로 기억한다(D799)
        here, model, missing = await self._current(model)
        if missing is not None:
            return AdapterResult(text="", duration=time.time() - started, ok=False, error=missing)
        # Nabla 정체성 등은 system 메시지로(사용자 프롬프트는 user 메시지 그대로 = verbatim). 기억(history)은 그 사이(S13).
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else []) \
            + [dict(m) for m in (history or []) if isinstance(m, dict)] \
            + [{"role": "user", "content": _user_content(prompt, images)}]

        trace = InvocationTrace(node_spec, transport="api", model=model)
        guard = guard_of(node_spec)          # 종량 짝의 훅 - 구독 · 로컬 짝에는 없다(그때는 요청이 지금과 같다)
        belt = None
        from backend import optional_modules

        if optional_modules.present("backend.mcp.registry"):
            from backend.repository_runtime import selection_for

            selection, bundle_servers = await asyncio.to_thread(selection_for, node_spec, permission=permission)
            attached = _attached_servers(node_spec)
        else:
            # MCP 처리 코드(backend/mcp)가 없는 설치(공개판, D663)는 도구 없이 답한다 - claude_cli · acp_cli 와 같은 길이다(MCP 0개). full 판에서 MCP 서버를 고른 채
            # 저장한 에이전트가 넘어와도 그 고름 때문에 `ModuleNotFoundError` 로 넘어지지 않는다(R4 재검)
            selection, bundle_servers, attached = [], [], []
        if selection or attached:
            # 툴을 못 여는 건 답변을 못 하는 것과 다르다 — 실패해도 툴 없이 진행한다.
            # (어느 서버가 왜 안 붙었는지는 도구 탭의 connectable/reason 이 미리 보여 준다)
            # 예외는 MCP 토큰을 넘길 수 없다는 거절이다(키링을 읽을 수 없음 · 정규형이 아닌 이름 · 가릴 수 없게 짧은 값) — 툴 없이 조용히 답하지 않고
            # 모델에 요청을 보내기 전에 이 실행을 멈춘다. Claude Code 노드의 `mcp: …` 와 같은 실패다(문장에 값이 없다, #219 리뷰 e P2)
            from backend.mcp.registry import InvalidSecretName, SecretUnavailable, ShortSecret

            try:
                from backend.mcp.toolbelt import open_toolbelt
                belt = await open_toolbelt(selection, **({"extra_servers": bundle_servers} if bundle_servers else {}),
                                           **({"attached": attached} if attached else {}))
            except (SecretUnavailable, InvalidSecretName, ShortSecret) as exc:
                return AdapterResult(text="", duration=time.time() - started, ok=False, error=f"mcp: {exc}")
            except Exception:                                   # noqa: BLE001
                belt = None
        try:
            if node_spec.get("_memory_lookup") and not selection and len(attached) == 1:
                return await here._look_up(model, messages, _user_content(node_spec["_memory_lookup"]["plain"], images), node_spec, timeout, started, belt,
                                           named, on_progress=on_progress, guard=guard, trace=trace)
            if on_progress is not None and belt is None:
                # 툴벨트가 닫혀 있으면 단발 스트림(S13). 툴이 있으면 라운드마다 스트림하며 tool_calls 를 조립한다(D115).
                return await here._stream_once(model, messages, node_spec, timeout, started, on_progress, guard, trace)
            return await here._converse(model, messages, node_spec, timeout, started, belt, on_progress=on_progress, guard=guard, trace=trace)
        except BaseException as exc:
            trace.finish("cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                         "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed")
            raise
        finally:
            trace.finish()
            if belt is not None:
                await belt.aclose()

    async def _stream_once(self, model: str, messages: list[dict[str, Any]], node_spec: dict[str, Any],
                           timeout: Optional[float], started: float,
                           on_progress: Callable[[dict], None], guard: Any = None, trace=None) -> AdapterResult:
        """단일 라운드 SSE(S13). `data:` 줄의 `choices[0].delta.content` 를 조각으로 흘리고, `stream_options.include_usage` 가 주는
        마지막 `usage` 로 tokens 를 채운다. usage 를 안 주는 서버면 tokens 가 비어 `tokens_estimated` 로 간다(base.py). 실패 어휘는 `_post` 와 같다."""
        trace = trace or InvocationTrace(node_spec, transport="api", model=model)
        want_json = node_spec.get("output_contract") == "structured_json" and self.json_mode
        body = self._body(model, messages, node_spec, tools=[], json_mode=want_json)
        body["stream"] = True
        body["stream_options"] = {"include_usage": True}
        tokens: dict[str, Any] = {}
        raw_usage: dict[str, Any] = {}
        parts: list[str] = []
        nid = node_spec.get("id")
        patient = bool(node_spec.get("_patient"))
        spoken = api_stream.Spoken(on_progress, nid, patient=patient)
        thoughts = _Thoughts(on_progress, nid, before=spoken.pour)
        finish: Any = None
        stream_err: Optional[str] = None
        headers = self._headers()
        res = None
        if guard is not None:
            res, denied = await _reserve(guard, body)
            if denied is not None:
                return AdapterResult(text="", duration=time.time() - started, tokens={}, ok=False, error=denied)
        span = trace.start("llm")
        try:
            async with self._pooled_client(timeout) as client:
                async with client.stream("POST", f"{self.base_url}/chat/completions", json=body,
                                         headers=headers, timeout=httpx.Timeout(timeout)) as resp:
                    if resp.status_code != 200:
                        trace.end("llm", span, status="failed", error_kind="http")
                        text = (await resp.aread()).decode("utf-8", errors="replace")
                        await _settle(res, None, None)
                        return AdapterResult(text="", duration=time.time() - started, tokens={}, raw=text[:2000],
                                             ok=False, error=f"api {resp.status_code}: {text[:200]}")
                    async with api_stream.Frames(resp, patient=patient) as frames:
                        async for rows in frames:
                            for obj in rows:
                                stream_err = _stream_error(obj) or stream_err
                                usage = obj.get("usage") or {}
                                if usage:
                                    raw_usage = usage
                                    tokens = {"input": usage.get("prompt_tokens") or 0, "output": usage.get("completion_tokens") or 0}
                                    if _cached_tokens(usage):
                                        tokens["cached"] = _cached_tokens(usage)
                                for ch in obj.get("choices") or []:
                                    if (ch or {}).get("finish_reason"):
                                        finish = ch["finish_reason"]
                                    delta = (ch or {}).get("delta") or {}
                                    thoughts.add(delta)
                                    piece = delta.get("content") or ""
                                    if piece:
                                        thoughts.flush()
                                        parts.append(piece)
                                        spoken.add(piece)
                            spoken.pour()
                    thoughts.flush()
        except httpx.TimeoutException:
            thoughts.flush()        # 끊기기 전까지 흘러 온 생각은 화면 사건으로 남긴다 — 오래 걸린 턴이 "생각 없음" 으로 읽히지 않게(D588)
            trace.end("llm", span, status="timeout", error_kind="timeout")
            await _settle(res, None, None)
            return AdapterResult(text="", duration=time.time() - started, tokens={}, ok=False, error="timeout")
        except httpx.HTTPError as exc:
            thoughts.flush()
            trace.end("llm", span, status="failed", error_kind="connection")
            await _settle(res, None, None)
            return AdapterResult(text="", duration=time.time() - started, tokens={}, ok=False,
                                 error=f"api connection failed: {exc}")
        except BaseException as exc:
            thoughts.flush()
            trace.end("llm", span, status="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                      error_kind="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed")
            _settle_now(res, None, None)
            raise
        text, raw = "".join(parts), frames.raw
        await _settle(res, raw_usage if _stream_complete(finish, stream_err) else None, finish)          # 상한에서 끊긴 응답도 실제 사용량으로 정산한다 - 아래에서 D116 의 실패로 바뀌기 전의 원시 값이다. 도중에 끊긴 스트림은 모름이다
        problem = stream_err or _finish_problem(finish)
        observed = openai_tokens(raw_usage) or {}
        if not finish:
            observed.pop("output", None)
            observed.pop("total", None)
        trace.end("llm", span, tokens=observed,
                  status="failed" if problem or not text else "completed" if finish else "unknown",
                  error_kind=error_kind(problem) if problem else "failed" if not text else None)
        if problem:
            # 이미 흘린 조각은 화면에 남지만 결과는 실패다 — 쓴 토큰(usage)은 비용이라 그대로 싣는다
            return AdapterResult(text="", duration=time.time() - started, tokens=tokens, raw=raw,
                                 ok=False, error=problem)
        return AdapterResult(text=text, duration=time.time() - started, tokens=tokens, raw=raw,
                             ok=bool(text), error=None if text else "api: empty response")

    def takes_lookup(self, node_spec: dict[str, Any]) -> bool:
        """이 호출의 모델에 기억을 찾는 도구를 실어 보낼 만한가(D799) — 파일을 읽으므로 이벤트 루프 밖에서 부른다."""
        from backend import optional_modules, tool_support

        model = (node_spec.get("model") or {}).get("submodel") or self.api_model
        return (optional_modules.present("backend.mcp.memory_lookup")
                and tool_support.worth_trying(self.model_entry.get("provider"), self.base_url, model))

    async def _look_up(self, model: str, messages: list[dict[str, Any]], plain: Any, node_spec: dict[str, Any], timeout: Optional[float],
                       started: float, belt, named: tuple[str, str], **rest: Any) -> AdapterResult:
        """기억 찾기만 붙은 호출(D799). 모델이 도구를 못 쓰거나 찾다가 막히면 찾기 없이 한 번 더 묻는다 — 기억이 없던 때의 요청(`plain`)에 그때까지 찾은 글만 붙은
        것이라 기억 때문에 단계가 멈추지 않는다."""
        from backend import tool_support

        so_far, first = _SoFar(), None
        if belt is not None and belt.tools:
            first = await self._converse(model, list(messages), node_spec, timeout, started, belt, so_far=so_far, **rest)
            if not _lookup_failed(first, json_due=node_spec.get("output_contract") == "structured_json" and self.json_mode):
                return first
        status = _STATUS.match(first.error or "") if first is not None and not so_far.rounds else None
        again = await self._converse(model, [*messages[:-1], {"role": "user", "content": _with_found(plain, so_far.found)}], node_spec, timeout, started,
                                     None, so_far=so_far, **rest)
        if first is None:
            return again
        if status is not None and status[1].startswith("4") and again.ok:      # 5xx 는 상류가 잠깐 넘어진 것일 수 있다
            tool_support.refused(*named)
        return again if again.ok or not first.ok else first

    async def _converse(self, model: str, messages: list[dict[str, Any]],
                        node_spec: dict[str, Any], timeout: Optional[float],
                        started: float, belt, on_progress: Optional[Callable[[dict], None]] = None,
                        guard: Any = None, trace=None, so_far: Optional["_SoFar"] = None) -> AdapterResult:
        """요청 → (tool_calls 면 실행하고 되먹임) → … → 최종 텍스트.

        툴이 없으면 라운드가 정확히 1회라 기존 단발 호출과 동일하게 동작한다. `on_progress` 가 있으면
        라운드마다 SSE 로 받아 본문 조각은 즉시 흘리고 tool_calls 조각은 조립한다(D115) — 옛 "툴이 있으면
        스트림 없음" 은 플랫폼 채팅이 도구를 갖는 순간 답이 끝날 때까지 화면이 비는 회귀였다.

        `so_far` 는 기억만 찾는 호출(`_look_up`)이 준다 — 라운드가 적고, JSON 보정 대신 부른 쪽이 찾기 없이 다시 묻는다.
        """
        from backend import optional_modules

        if belt is not None or optional_modules.present("backend.mcp.toolbelt"):
            from backend.mcp.client import scrub_json
            from backend.mcp.registry import redact as _redact
            from backend.mcp.toolbelt import fence_tool_result, parse_arguments, tool_rounds
        else:
            # 도구 다리(MCP 처리 코드)가 없는 설치(공개판, D663) - 툴벨트가 없으니 도구도 비밀도 없고 라운드는 한 번이다. 아래의 셋(되먹임 · 인자 · 결과 울타리)은
            # 도구 호출을 처리할 때만 쓰인다 - 툴벨트 없이 온 tool_calls 는 MCP 가 있는 설치에서도 처리할 길이 없다(`belt` 가 None 이다, 예전과 같다)
            scrub_json = parse_arguments = fence_tool_result = _redact = None

            def tool_rounds(_selection: Any) -> int:
                return 1

        trace = trace or InvocationTrace(node_spec, transport="api", model=model)
        # 이 호출에서 MCP 서버에 넘긴 비밀값 — 툴 결과는 툴벨트가 출처에서 가리고(되먹임에 실리기 전), 여기서는 진행 이벤트 · 답 · 원본 · 오류를 한 번 더
        # 가린다(결과가 `output.txt` · run 기록 · `events.ndjson` 으로 남는다). 넘긴 값이 없으면 아무것도 바꾸지 않는다(#219 리뷰 e P1)
        secrets = list(getattr(belt, "secret_values", lambda: [])()) if belt is not None else []   # 플랫폼 도구처럼 비밀이 없는 묶음은 메서드가 없어도 된다

        def scrub(value: Any) -> Any:
            return _redact(value, secrets) if secrets else value

        if secrets and on_progress is not None:
            on_progress = _RedactingProgress(on_progress, belt)
        want_json = node_spec.get("output_contract") == "structured_json" and self.json_mode
        tools = belt.openai_specs(self.model_entry.get("provider")) if belt else []
        trace.register_tools((spec.get("function") or {}).get("name") for spec in tools if isinstance(spec, dict))
        nid = node_spec.get("id")

        def release() -> None:
            # 쥔 본문 꼬리는 호출이 끝날 때 한 번 내보낸다 — 화면은 라운드의 본문을 이어 그리므로(`AssistantMessage` 의 `liveAnswer`) 도구 라운드마다 내보내면
            # 1라운드 끝의 값 앞부분이 다음 라운드에서 표지로 바뀐 값과 이어져 다른 값을 이뤘다(교차 리뷰 13차 P2)
            if isinstance(on_progress, _RedactingProgress):
                on_progress.flush(nid)

        # ⚠️ tools 와 response_format:json_object 를 같이 걸면 모델이 툴을 부르는 대신 JSON 을
        # 지어내는 쪽으로 기운다. 툴 라운드 동안은 끄고, 끝나고 JSON 이 아니면 그때 한 번 조인다.
        # requests 는 라운드가 2회 이상일 때만 실어 보낸다 — 단발 호출의 기존 토큰 계약
        # ({input, output})을 그대로 유지하려는 것이다(tests/test_phase1_adapters.py 가 고정).
        seen = so_far or _SoFar()
        raw_tail: list[str] = []
        text = ""
        err: Optional[str] = None
        exhausted = False
        # 설계 대화의 턴은 상한이 높다(D125 — 초안을 조각 단위로 짓는다). 그 밖은 옛 상한 그대로다. 기억도 찾는 노드는 찾는 데 쓰는 라운드를 더한다
        round_cap = _LOOKUP_ROUNDS if so_far else tool_rounds(node_spec.get("mcp")) + (_LOOKUP_ROUNDS - 1 if node_spec.get("_memory_lookup") else 0)

        async with self._pooled_client(timeout) as client:
            for _ in range(round_cap if tools else 1):
                body = self._body(model, messages, node_spec,
                                  tools=tools, json_mode=want_json and not tools)
                if on_progress is not None:
                    obj, err, raw = await self._stream_round(client, body, timeout, on_progress, nid, guard,
                                                             scrub=scrub if secrets else None, trace=trace, patient=bool(node_spec.get("_patient")))
                else:
                    obj, err, raw = await self._post(client, body, timeout, guard, scrub=scrub if secrets else None, trace=trace)
                raw_tail.append(raw)
                if err:
                    release()
                    # 가리고 나서 자른다 — 자르는 자리가 값의 가운데면 반쪽이 남는다
                    return AdapterResult(text="", duration=time.time() - started,
                                         tokens=_metered(seen.tokens, seen.rounds),
                                         raw=scrub("\n".join(raw_tail))[-2000:], ok=False, error=scrub(err))
                self._add_usage(seen.tokens, obj)
                seen.rounds += 1
                msg = ((obj.get("choices") or [{}])[0] or {}).get("message") or {}
                text = _content_of(msg)
                calls = (msg.get("tool_calls") or []) if tools else []      # 도구를 싣지 않은 요청에도 호출을 지어내는 모델이 있다 — 부를 것이 없다
                if not calls:
                    break
                # 어시스턴트의 tool_calls 메시지는 **그대로** 되돌려 줘야 tool 결과가 짝지어진다 — 생각 모드의 `reasoning_content` 도 같다.
                echo = _echo_message(msg)
                try:
                    echo = scrub_json(echo)      # 제공자가 짝 없는 서로게이트를 실어 보내면 다음 요청의 UTF-8 인코딩이 죽는다 — 그 글자만 바뀌고 구조는 그대로다
                except (ValueError, TypeError, RecursionError):
                    pass
                messages.append(echo)
                for c in echo.get("tool_calls") or calls:
                    fn = (c.get("function") or {})
                    name = fn.get("name") or ""
                    arguments = parse_arguments(fn.get("arguments"))
                    # 호출 id — 결과 조각을 이 호출에 잇는다(D533 의 `call_id`, D588: 예전엔 없어 API 에이전트의 도구 길이를 잴 수 없었다).
                    # 라운드 번호를 앞에 붙인다: 라운드마다 같은 id 를 다시 쓰는 끝점(로컬 서버 · 시험의 가짜)에서 두 호출이 한 단계로 합쳐졌다(검토 OC1).
                    # 화면 사건의 id 일 뿐이다 — 벤더에 되돌려 보내는 `tool_call_id` 는 아래에서 원래 id 그대로다
                    call_id = f"r{seen.rounds}:{c['id']}" if isinstance(c.get("id"), str) and c.get("id") else None
                    if on_progress is not None:
                        # 툴 활동은 답 본문이 아니라 별도 kind 로 — Chat 의 본문(text·say)에 섞이지 않고 실행 pane 에 남는다. 인자 글은 가리고 나서 자른다
                        # (자르는 자리가 넘긴 값의 가운데면 반쪽이 남는다)
                        try:
                            on_progress({"kind": "tool", "tool": name, "node": nid,
                                         **({"call_id": call_id} if call_id else {}),
                                         **({"_trace_observed": True} if trace.enabled else {}),
                                         "text": f"{name} {scrub(str(fn.get('arguments') or ''))[:160]}",
                                         "detail": arguments, "action": belt.action(name, arguments)})
                        except Exception:  # noqa: BLE001
                            pass
                    approve = node_spec.get("_approval_request")
                    # 사람에게 보이고 승인 기록 · 감사로 남는 사본은 넘긴 값을 가린다 — 툴은 원래 인자로 부른다. 툴벨트의 사본은 승인 정책이 읽을 원래 이름을 가리기 뒤에
                    # 따로 싣는다(`Toolbelt.approval_action`, #219 리뷰 h) — 이 사본을 다시 가리지 않는다. 그 메서드가 없는 묶음(시험의 가짜)은 예전 사본이다
                    if hasattr(belt, "approval_action"):
                        asked = belt.approval_action(name, arguments)
                    else:
                        asked = belt.redact(belt.action(name, arguments)) if secrets else belt.action(name, arguments)
                    decision = await approve(asked) if approve else {"state": "allowed"}
                    if decision.get("state") == "allowed":
                        tool_span = trace.start("tool", tool=name, categories=["mcp"])
                        try:
                            result = await belt.call(name, arguments)
                        except BaseException as exc:
                            trace.end("tool", tool_span,
                                      status="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                                      error_kind="cancelled" if isinstance(exc, asyncio.CancelledError) else "tool")
                            raise
                        trace.end("tool", tool_span, status="failed" if result.is_error else "completed",
                                  error_kind="tool" if result.is_error else None)
                    else:
                        from backend.mcp.client import MCPCallResult

                        text = "The person declined this action."
                        if decision.get("state") == "expired":
                            text += " (timed out)"
                        result = MCPCallResult(text=text, is_error=True)
                    if on_progress is not None:
                        # 호출 하나의 끝 — 성공 여부와 결과의 앞부분(가린 뒤). 진행 사건으로만 남고 모델에 가는 글은 아래 그대로다
                        try:
                            on_progress({**progress.result(call_id, ok=not result.is_error, output=scrub(result.text or "")),
                                         "node": nid})
                        except Exception:  # noqa: BLE001 — 표시 콜백이 호출을 죽이면 안 된다
                            pass
                    fenced = fence_tool_result(result.text or "(빈 결과)", name)
                    messages.append({"role": "tool", "tool_call_id": c.get("id") or name, "content": fenced})
                    if not result.is_error:
                        seen.found.append(fenced)
            else:
                # 라운드를 다 쓰고도 툴을 계속 부른다 — 무한 루프를 여기서 끊는다. **답이 아니다**(D116):
                # 예전엔 "Stopped after …" 문구나 도구 호출과 같이 온 중간 본문을 ok 로 냈고, 하류 노드가 그것을
                # 인계물로 받았다(2026-09-25 감사). 아래 JSON 보정이 계약대로 된 JSON 을 받아 오지 않으면 실패다.
                exhausted = True

            # 구조화 JSON 계약인데 툴 때문에 response_format 을 못 걸었던 경우의 보정
            corrected = False
            if want_json and tools and so_far is None and not _is_json(text):
                body = self._body(model, messages + [{"role": "user", "content":
                                  "지금까지의 결과를 계약대로 JSON 하나로만 출력해라."}],
                                  node_spec, tools=[], json_mode=True)
                obj2, err2, raw2 = await self._post(client, body, timeout, guard, scrub=scrub if secrets else None, trace=trace)
                raw_tail.append(raw2)
                if not err2:
                    self._add_usage(seen.tokens, obj2)
                    seen.rounds += 1
                    fixed = _content_of(((obj2.get("choices") or [{}])[0] or {})
                                        .get("message") or {})
                    if fixed:
                        text = fixed
                        corrected = _is_json(fixed)

        release()
        tokens = _metered(seen.tokens, seen.rounds)
        if belt is not None and belt.rounds:
            raw_tail.append("[mcp] " + json.dumps(
                [{"tool": r.name, "ok": r.ok, "s": round(r.duration, 2)} for r in belt.rounds],
                ensure_ascii=False))
        if belt is not None and belt.errors:
            raw_tail.append("[mcp connect failed] " + "; ".join(belt.errors))
        if exhausted and not corrected:
            return AdapterResult(
                text="", duration=time.time() - started, tokens=tokens,
                raw=scrub("\n".join(raw_tail))[-2000:], ok=False,
                error=f"api: tool-call rounds exhausted ({round_cap}) without a final answer",
            )
        # 답 · 원본에서도 넘긴 값을 가린다 — 답은 `output.txt` 와 run 기록(`output_raw`)으로 남는다
        text = scrub(text)
        return AdapterResult(
            text=text, duration=time.time() - started, tokens=tokens,
            raw=scrub("\n".join(raw_tail))[-2000:],
            ok=bool(text), error=None if text else "api: empty response",
        )

    async def _stream_round(self, client: httpx.AsyncClient, body: dict[str, Any], timeout: Optional[float],
                            on_progress: Callable[[dict], None], nid: Any,
                            guard: Any = None, scrub: Optional[Callable[[str], str]] = None,
                            trace=None, patient: bool = False) -> tuple[dict[str, Any], Optional[str], str]:
        """SSE 한 라운드(D115) → `_post` 와 같은 (응답 dict, 에러, 원본) 계약.

        `delta.content` 는 즉시 `on_progress` 로 흘리고, `delta.tool_calls[i]` 조각은 `index` 별로 id·name·arguments 를
        이어 붙여 JSON 응답의 `message.tool_calls` 와 같은 모양으로 돌려준다. `usage` 는 `stream_options.include_usage`
        가 주는 마지막 조각에서 온다. `delta.reasoning_content` 는 본문이 있든 없든 이어 붙여 `message.reasoning_content` 로 남긴다 —
        JSON 응답이 둘을 함께 주는 것과 같은 모양이고, 도구 라운드가 이어지면 `_echo_message` 가 이것을 되돌려 보낸다(본문이 비었을 때만
        남기던 때에는 본문과 도구 호출을 함께 낸 라운드의 생각이 사라져 다음 요청이 400 을 맞을 수 있었다). 본문 폴백 규칙(`_content_of`)은 그대로다.
        """
        trace = trace or InvocationTrace({}, transport="api", model=body.get("model"))
        body = {**body, "stream": True, "stream_options": {"include_usage": True}}
        clean = scrub or (lambda s: s)        # 이 호출이 MCP 서버에 비밀을 넘겼으면 응답 글을 자르기 전에 가린다(`_post` 와 같다)
        spoken = api_stream.Spoken(on_progress, nid, patient=patient)
        thoughts = _Thoughts(on_progress, nid, clean, before=spoken.pour)
        parts: list[str] = []
        reasoning: list[str] = []
        details: list[dict[str, Any]] = []
        calls: dict[int, dict[str, Any]] = {}
        usage: dict[str, Any] = {}
        finish: Any = None
        stream_err: Optional[str] = None
        headers = self._headers()
        res = None
        if guard is not None:
            res, denied = await _reserve(guard, body)
            if denied is not None:
                return {}, denied, ""
        span = trace.start("llm")
        try:
            async with client.stream("POST", f"{self.base_url}/chat/completions", json=body,
                                     headers=headers, timeout=httpx.Timeout(timeout)) as resp:
                if resp.status_code != 200:
                    trace.end("llm", span, status="failed", error_kind="http")
                    text = clean((await resp.aread()).decode("utf-8", errors="replace"))
                    await _settle(res, None, None)
                    return {}, f"api {resp.status_code}: {text[:200]}", text[:2000]
                async with api_stream.Frames(resp, patient=patient) as frames:
                    async for rows in frames:
                        for obj in rows:
                            stream_err = _stream_error(obj) or stream_err
                            if obj.get("usage"):
                                usage = obj["usage"]
                            for ch in obj.get("choices") or []:
                                if (ch or {}).get("finish_reason"):
                                    finish = ch["finish_reason"]
                                delta = (ch or {}).get("delta") or {}
                                thoughts.add(delta)
                                piece = delta.get("content") or ""
                                if piece:
                                    thoughts.flush()
                                    parts.append(piece)
                                    spoken.add(piece)
                                thought = delta.get("reasoning_content") or ""
                                if thought:
                                    reasoning.append(thought)
                                for block in delta.get("reasoning_details") or []:
                                    _join_detail(details, block)
                                if delta.get("tool_calls"):
                                    thoughts.flush()
                                for tc in delta.get("tool_calls") or []:
                                    if not isinstance(tc, dict):
                                        continue
                                    idx = tc.get("index") if isinstance(tc.get("index"), int) else len(calls)
                                    slot = calls.setdefault(idx, {"id": None, "type": "function",
                                                                  "function": {"name": "", "arguments": ""}})
                                    slot.update({k: v for k, v in tc.items() if k not in ("index", "id", "type", "function") and v is not None})
                                    if tc.get("id"):
                                        slot["id"] = tc["id"]
                                    fn = tc.get("function") or {}
                                    if fn.get("name") and not slot["function"]["name"]:
                                        slot["function"]["name"] = fn["name"]
                                    if fn.get("arguments"):
                                        slot["function"]["arguments"] += fn["arguments"]
                        spoken.pour()
                thoughts.flush()
        except httpx.TimeoutException:
            thoughts.flush()        # 끊기기 전까지 흘러 온 생각은 화면 사건으로 남긴다(D588)
            trace.end("llm", span, status="timeout", error_kind="timeout")
            await _settle(res, None, None)
            return {}, "timeout", ""
        except httpx.HTTPError as exc:
            thoughts.flush()
            trace.end("llm", span, status="failed", error_kind="connection")
            await _settle(res, None, None)
            return {}, clean(f"api connection failed: {exc}"), ""
        except BaseException as exc:
            thoughts.flush()
            trace.end("llm", span, status="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                      error_kind="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed")
            _settle_now(res, None, None)
            raise
        await _settle(res, usage if _stream_complete(finish, stream_err) else None, finish)       # 상한에서 끊긴 응답의 사용량도 여기서 정산한다 - 아래 판정은 그 응답을 D116 의 실패로 바꾸며 사용량을 버린다. 도중에 끊긴 스트림은 모름이다
        raw = frames.raw
        if scrub is not None:
            # 이 호출이 MCP 서버에 비밀을 넘겼다 — 프레임마다 따로 가리면 값이 조각 둘에 걸쳐 올 때 둘 다 남아 파싱해 이어 붙이면 값이 되살아난다(리뷰 f P3).
            # 본문 · 생각 · 도구 인자를 이어 붙인 기록을 한 덩어리로 가린다(JSON 글 안의 값은 `redact` 의 이스케이프 꼴이 잡는다)
            record = {"content": "".join(parts), "reasoning_content": "".join(reasoning),
                      "tool_calls": [calls[i] for i in sorted(calls)], "finish_reason": finish, "usage": usage, "error": stream_err}
            raw = clean(json.dumps({k: v for k, v in record.items() if v not in ("", [], {}, None)}, ensure_ascii=False))[-2000:]
        problem = stream_err or _finish_problem(finish)
        observed = openai_tokens(usage) or {}
        if not finish:
            observed.pop("output", None)
            observed.pop("total", None)
        trace.end("llm", span, tokens=observed, status="failed" if problem else "completed" if finish else "unknown",
                  error_kind=error_kind(problem) if problem else None)
        if problem:
            return {}, clean(problem), raw
        message: dict[str, Any] = {"role": "assistant", "content": "".join(parts)}
        if reasoning:
            message["reasoning_content"] = "".join(reasoning)
        if details:
            message["reasoning_details"] = details
        if calls:
            message["tool_calls"] = [calls[i] for i in sorted(calls)]
        return {"choices": [{"message": message}], "usage": usage}, None, raw

    def _supports_reasoning_effort(self, model: str) -> bool:
        """`reasoning_effort` 파라미터 전달 대상 — 확인된 클라우드 프로바이더 또는 추론 능력(`thinking` / `efforts`)이 선언된 로컬 루프백 모델."""
        if self.model_entry.get("provider") in ("openai", "google", "xai", "deepseek", "openrouter"):
            return True
        from backend import local_models

        if not local_models.is_loopback_url(self.base_url):
            return False
        sub_map = self.model_entry.get("submodel_efforts")
        if isinstance(sub_map, dict) and isinstance(sub_map.get(model), list) and sub_map[model]:
            return True
        if isinstance(self.model_entry.get("efforts"), list) and self.model_entry["efforts"]:
            return True
        caps = self.model_entry.get("capabilities")
        return isinstance(caps, list) and "thinking" in caps

    def _body(self, model: str, messages: list[dict[str, Any]], node_spec: dict[str, Any],
              *, tools: list[dict[str, Any]], json_mode: bool) -> dict[str, Any]:
        body: dict[str, Any] = {"model": model, "messages": messages}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if tools:
            body["tools"] = tools
        # 노드별 추론 강도 — reasoning_effort 를 아는 프로바이더에만 전달.
        # (모르는 서버가 unknown param 으로 400 을 내는 사고 방지 — ollama 등은 무시)
        # deepseek 추가(2026-08-03 실측): 200 만으로는 판별이 안 된다 — OpenAI 호환 서버는
        # 모르는 필드를 조용히 버리고 200 을 주기 때문이다. **엉터리 값을 넣어** 서버가
        # 파싱하는지 확인했다: 400 + `expected one of none, minimal, low, medium, high,
        # xhigh, max` 로 enum 을 직접 알려줬고, none↔high 에서 reasoning 토큰이 0↔615 로
        # 갈리는 것까지 확인(껍데기 파라미터가 아님). 새 프로바이더를 여기 넣을 때도
        # 같은 절차를 밟을 것 — 200 은 근거가 아니다.
        # openrouter 는 그 절차를 아직 못 밟았다(키 없음). 근거는 무과금 GET /api/v1/models(2026-11-04)가
        # openai/gpt-6-luna 의 supported_parameters 에 reasoning_effort 를 싣는다는 것 하나다 — 키를 넣고 처음 돌릴 때 엉터리 값으로 잰다.
        if node_spec.get("effort") and self._supports_reasoning_effort(model):
            body["reasoning_effort"] = node_spec["effort"]
        if guard_of(node_spec) is not None:
            # 종량 짝의 요청은 출력 토큰 상한을 싣는다 - 최악 비용이 있어야 예약할 수 있다. 훅이 없는 요청에는 싣지 않는다(지금과 바이트로 같다)
            from backend import spend_gate

            body[spend_gate.cap_field_of(self.model_entry)] = (guard_of(node_spec).output_cap or spend_gate.output_cap_of(self.model_entry))
        return body

    async def _post(self, client: httpx.AsyncClient, body: dict[str, Any],
                    timeout: Optional[float], guard: Any = None,
                    scrub: Optional[Callable[[str], str]] = None, trace=None) -> tuple[dict[str, Any], Optional[str], str]:
        """(응답 dict, 에러 문자열, 원본) — 어댑터는 예외를 밖으로 흘리지 않는다. `scrub` 이 있으면(이 호출이 MCP 서버에 비밀을 넘겼다) 응답 글을
        자르기 **전에** 가린다 — 오류 문장은 run 기록으로 남는다."""
        clean = scrub or (lambda s: s)
        trace = trace or InvocationTrace({}, transport="api", model=body.get("model"))
        headers = self._headers()
        res = None
        if guard is not None:
            res, denied = await _reserve(guard, body)
            if denied is not None:
                return {}, denied, ""
        span = trace.start("llm")
        try:
            resp = await client.post(
                f"{self.base_url}/chat/completions", json=body, headers=headers,
                timeout=httpx.Timeout(timeout),
            )
        except httpx.TimeoutException:
            trace.end("llm", span, status="timeout", error_kind="timeout")
            await _settle(res, None, None)
            return {}, "timeout", ""
        except BaseException as exc:
            trace.end("llm", span, status="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                      error_kind="cancelled" if isinstance(exc, asyncio.CancelledError) else "connection")
            if not isinstance(exc, httpx.HTTPError):
                _settle_now(res, None, None)
                raise
            await _settle(res, None, None)
            # ⚠️ 이 접두사(`api connection failed:`)는 사용자에게 그대로 보이는 문구다 — 화면·QA 가 grep 하고
            # `is_quota_error`(base.py)·러너 `_status_of` 가 문자열로 읽는다. anthropic_api 가 같은 어휘를 쓰니
            # 바꾸려면 그쪽과 tests/model 의 접두 단언을 **같은 커밋에서** 함께 바꾼다. (옛 소비자
            # `backend/vault_curator.py` 의 `_NO_CALL_ERROR` 는 M0(60a173e, D108)에서 지웠다 — 파일이 없다.)
            return {}, clean(f"api connection failed: {exc}"), ""
        if resp.status_code != 200:
            trace.end("llm", span, status="failed", error_kind="http")
            await _settle(res, None, None)
            body_text = clean(resp.text)
            return {}, f"api {resp.status_code}: {body_text[:200]}", body_text[:2000]
        try:
            obj = resp.json()
        except ValueError as exc:
            trace.end("llm", span, status="failed", error_kind="parse")
            await _settle(res, None, None)
            return {}, clean(f"api response parse failed: {exc}"), clean(resp.text)[:2000]
        if not isinstance(obj, dict):
            trace.end("llm", span, status="failed", error_kind="parse")
            await _settle(res, None, None)
            return {}, "api response parse failed: the body is not a JSON object", clean(resp.text)[:2000]
        # 200 인데 본문이 오류이거나(일부 게이트웨이) 답이 잘렸다·막혔다 — 성공이 아니다(D116)
        choice = ((obj.get("choices") or [{}])[0] or {}) if isinstance(obj, dict) else {}
        # 정산은 실패로 바꾸기 **전**의 원시 사용량 · 끝 사유로 한다 - 상한에서 끊긴 응답(`length`)도 실제로 과금된 사용량으로 센다(측정 모드가 이 값을 읽는다)
        await _settle(res, obj.get("usage"), choice.get("finish_reason"))
        problem = _stream_error(obj) or _finish_problem(choice.get("finish_reason"))
        trace.end("llm", span, tokens=openai_tokens(obj.get("usage")), status="failed" if problem else "completed",
                  error_kind=error_kind(problem) if problem else None)
        if problem:
            return {}, clean(problem), clean(resp.text)[:2000]
        return obj, None, clean(resp.text)[:2000]

    @staticmethod
    def _add_usage(tokens: dict[str, Any], obj: dict[str, Any]) -> None:
        """라운드별 usage 누적. 라운드마다의 사용량도 따로 모은다(`_metered` 가 `per_request` 로 싣는다) — 긴 프롬프트 요금은 요청 하나의 길이로
        정해져 합계만으로는 비용을 셀 수 없다(`pricing.requests_of`).

        ⚠️ 합산을 빼먹으면 AdapterResult.__post_init__ 이 빈 tokens 를 tokens_estimated 로
        뒤집어 비용 집계가 왜곡된다(base.py 주석 참조). 툴을 쓰면 라운드가 여러 번이라 더 크게 샌다.
        """
        usage = obj.get("usage") or {}
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        tokens["input"] = (tokens.get("input") or 0) + (prompt or 0)
        tokens["output"] = (tokens.get("output") or 0) + (completion or 0)
        cached = _cached_tokens(usage)
        if cached:
            tokens["cached"] = (tokens.get("cached") or 0) + cached
        if all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (prompt, completion)):
            tokens.setdefault(_ROUNDS, []).append({"input": prompt, "output": completion, **({"cached": cached} if cached else {})})


def _cached_tokens(usage: dict[str, Any]) -> int:
    """usage 가 말하는 캐시 적중 입력 토큰 — 없으면 0.

    `prompt_tokens` 는 캐시분을 **포함한** 총 입력이고(`tokens.input` 의 규약과 같다) 캐시분은 그 부분집합이다.
    벤더마다 자리가 다르다: OpenAI·xAI·Gemini 호환 계층은 `prompt_tokens_details.cached_tokens`, DeepSeek 은
    `prompt_cache_hit_tokens`(2026-09-28 공식 문서). 캐시 단가가 따로인 모델의 비용 계산(`backend/pricing.py`)이 이 값을 쓴다 —
    안 넘기면 캐시분을 전부 비싼 입력 단가로 센다.
    """
    details = usage.get("prompt_tokens_details")
    for value in ((details or {}).get("cached_tokens") if isinstance(details, dict) else None,
                  usage.get("prompt_cache_hit_tokens")):
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return 0


class _Thoughts:
    """스트림의 생각 델타를 모았다가 본문 · 도구 호출이 시작될 때(또는 라운드 끝에) 생각 조각 하나로 낸다(D588).

    읽는 칸은 `reasoning_content`(DeepSeek · Moonshot 등)와 OpenRouter 의 `reasoning` 이다. **화면 사건만이다** — 다음 요청에 되돌려
    보내는 `reasoning_content`(`_echo_message`)는 부르는 쪽이 따로 모으고 이 버퍼는 그것을 바꾸지 않는다. 글은 `clean`(이 호출이 MCP 에
    넘긴 비밀을 가리는 함수)을 지난 뒤 블록 하나로 낸다 — 조각마다 가리면 값이 두 조각에 걸칠 때 반쪽이 남는다."""

    def __init__(self, on_progress: Optional[Callable[[dict], None]], nid: Any,
                 clean: Optional[Callable[[str], str]] = None, *, before: Callable[[], None] = lambda: None):
        self._emit, self._nid, self._before = on_progress, nid, before
        self._clean = clean or (lambda s: s)
        self._parts: list[str] = []

    def add(self, delta: Any) -> None:
        if not isinstance(delta, dict):
            return
        piece = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(piece, str) and piece:
            self._parts.append(piece)

    def flush(self) -> None:
        if not self._parts or self._emit is None:
            self._parts = []
            return
        self._before()                               # 이 생각보다 먼저 온 본문이 아직 안 나갔으면 그것부터다
        text, self._parts = "".join(self._parts), []
        event = progress.think(self._clean(text))
        if event is None:
            return
        try:
            self._emit({**event, "node": self._nid})
        except Exception:  # noqa: BLE001 — 표시 콜백이 호출을 죽이면 안 된다
            pass


class _RedactingProgress:
    """진행 콜백을 감싸 이 호출에서 MCP 서버에 넘긴 비밀값을 가린다(#219 리뷰 e P1) — 진행 이벤트는 `node_output` 으로 `events.ndjson` 에 남는다.
    본문 조각은 `StreamRedactor` 로 이어 본다(값이 여러 조각에 걸쳐 와도 가린다 — 값의 앞부분일 수 있는 꼬리만 쥐고 나머지는 받은 조각에서 바로 내보내며,
    쥔 꼬리는 도구 라운드를 넘어 들고 가다가 호출이 끝날 때 `flush` 가 내보낸다). 그 밖의 이벤트(도구 활동)는 통째로 가린다. 콜백이 내는 예외는 부르는
    쪽의 try 가 원래처럼 삼킨다."""

    def __init__(self, inner: Callable[[dict], None], belt: Any):
        from backend.mcp.registry import StreamRedactor

        self._inner = inner
        self._belt = belt
        self._text = StreamRedactor(belt.secret_values())

    def __call__(self, ev: dict) -> None:
        if isinstance(ev, dict) and ev.get("kind") == "text" and isinstance(ev.get("text"), str):
            safe = self._text.feed(ev["text"])
            if safe:
                self._inner({**ev, "text": safe})
            return
        self._inner(self._belt.redact(ev))

    def flush(self, nid: Any) -> None:
        rest = self._text.flush()
        if rest:
            try:
                self._inner({"kind": "text", "text": rest, "node": nid})
            except Exception:  # noqa: BLE001 — 표시 콜백이 호출을 죽이면 안 된다
                pass


def _metered(tokens: dict[str, Any], rounds: int) -> dict[str, Any]:
    """누적 토큰 → 결과의 tokens.

    서버가 usage 를 한 번도 안 줬으면(입력·출력 모두 0) "실측 0" 이 아니라 "실측 없음"이다 — 예전엔 스트림 단발
    라운드만 그렇게 보고 비스트림은 `{input: 0, output: 0}` 을 실측으로 기록했다(A-17). 이제 둘 다 같은 규칙이다.
    requests 는 라운드가 2회 이상일 때만 싣는다 — 단발 호출의 토큰 계약({input, output})을 유지한다. 그때 라운드마다 사용량을 받았으면(줄 수가
    라운드 수와 같으면) 요청별 내역 `per_request`(`[{input, output, cached?}]`)도 싣는다 — 긴 프롬프트 요금을 요청마다 고르는 비용 계산이 읽는다
    (`pricing.requests_of`). 한 라운드라도 사용량이 없으면 싣지 않는다 — 모자란 내역으로 비용을 짓지 않는다.
    """
    rows = tokens.get(_ROUNDS)
    counts = {k: v for k, v in tokens.items() if k != _ROUNDS}
    out = dict(counts) if (counts.get("input") or counts.get("output")) else {}
    if rounds > 1:
        out["requests"] = rounds
        if out and isinstance(rows, list) and len(rows) == rounds:
            out["per_request"] = [dict(r) for r in rows]
    return out


@dataclasses.dataclass
class _SoFar:
    """요청을 두 번에 나눠 보내는 호출(`_look_up`)이 이어 세는 것 — 쓴 토큰과 요청 수, 그리고 찾아 읽은 글(울타리에 싼 그대로)."""
    tokens: dict[str, Any] = dataclasses.field(default_factory=lambda: {"input": 0, "output": 0})
    rounds: int = 0
    found: list[str] = dataclasses.field(default_factory=list)


_STATUS = re.compile(r"api (\d{3}): ")


def _lookup_failed(result: AdapterResult, *, json_due: bool) -> bool:
    """도구를 뺀 요청이면 될 만한 실패인가. 열쇠 · 잔액 · 몰림 · 시간 초과 · 연결 실패 · 비용 문의 거절 · 잘리거나 막힌 답은 도구와 무관해서 다시 묻지 않는다."""
    if result.ok:
        from backend.executor.output_parser import extract_last_json

        return json_due and extract_last_json(result.text) is None
    error = result.error or ""
    if is_quota_error(error):
        return False
    status = _STATUS.match(error)
    if status is not None:
        return status[1] not in ("401", "402", "403", "408", "429")
    return error.startswith(("api error: ", "api: tool-call rounds exhausted", "api: empty response")) or "(finish_reason=error)" in error


def _with_found(content: Any, found: list[str]) -> Any:
    """사용자 메시지에 찾아 읽은 기억을 붙인다."""
    if not found:
        return content
    tail = "\n\n## Memory\nYou already looked these up for this task.\n" + "\n\n".join(found)
    return content + tail if isinstance(content, str) else [{"type": "text", "text": content[0]["text"] + tail}, *content[1:]]


def _user_content(prompt: str, images: Optional[list[Any]]) -> Any:
    """사용자 메시지의 내용 — 그림이 없으면 글 그대로(요청이 지금과 바이트로 같다), 있으면 글 다음에 그림 칸(`image_url` 의 data URL)들이다(D585).
    순서는 벤더 문서의 예(OpenAI · Gemini 의 chat completions)를 따른다."""
    if not images:
        return prompt
    return [{"type": "text", "text": prompt},
            *({"type": "image_url", "image_url": {"url": f"data:{i.media_type};base64,{i.data}"}} for i in images)]


def _content_of(msg: dict[str, Any]) -> str:
    """응답 메시지에서 본문을 꺼낸다 — `content` 가 비면 `reasoning_content` 로 폴백.

    추론 모델은 **답이 짧을 때 그걸 통째로 `reasoning_content` 에만 넣고 `content` 를 빈
    문자열로 보내는 일이 있다.** 실측(2026-08-03, deepseek-v4-flash, 볼트 큐레이터 프롬프트
    16,687 토큰):

        "message": {"content": "", "reasoning_content": "{\\n  \\"ops\\": []\\n}"}
        "completion_tokens_details": {"reasoning_tokens": 7}

    모델은 계약대로 답했는데 `content` 만 읽던 어댑터가 `ok=False, "api: 빈 응답"` 으로
    처리했다. 같은 프롬프트가 어떤 때는 `content` 로 오므로 **간헐적**이고, 그래서 원인
    규명이 어려웠다(큐레이터가 오래 0건이던 이유 중 하나).

    ⚠️ 폴백은 **content 가 빈 경우에만**이다. 추론 본문은 답이 아니라 사고 과정이므로,
    본문이 있을 때 그걸 섞으면 출력 계약이 오염된다.
    """
    text = (msg.get("content") or "").strip()
    if text:
        return text
    return (msg.get("reasoning_content") or "").strip()


def _echo_message(msg: dict[str, Any]) -> dict[str, Any]:
    """도구를 부른 어시스턴트 응답 → 다음 요청의 `messages` 에 그대로 되돌릴 사본.

    `role` · `content` · `tool_calls` 에 더해, 서버가 준 `reasoning_content` 가 비지 않은 문자열이면 **글자 하나 바꾸지 않고** 싣는다.
    생각 모드(DeepSeek)는 도구가 든 요청마다 이전 어시스턴트 메시지의 `reasoning_content` 를 요구하고 빠지면 400 이다. 서버가 안 준 것(생각을
    끈 요청 · 생각 모드가 없는 모델)은 칸을 만들지 않는다 — 빈 문자열이나 null 도 보내지 않는다. 다듬거나 자르지 않는 것이 요점이다:
    모델은 자기가 낸 생각이 그대로 돌아오는 것을 전제로 이어 간다.
    """
    echo = {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")} | {"role": "assistant"}
    thought = msg.get("reasoning_content")
    if isinstance(thought, str) and thought:
        echo["reasoning_content"] = thought
    if isinstance(msg.get("reasoning_details"), list) and msg["reasoning_details"]:
        echo["reasoning_details"] = msg["reasoning_details"]
    return echo


def _join_detail(kept: list[dict[str, Any]], piece: Any) -> None:
    """스트림의 `reasoning_details` 조각 하나를 앞 조각에 잇는다 — OpenRouter 는 도구 라운드 뒤의 요청에 이 묶음을 온 차례 그대로 돌려받기를 요구한다(공식 문서).
    잇는 규칙은 OpenRouter 의 공개 라이브러리와 같다: 글은 서명이 붙을 때까지, 요약은 잇달아 오는 동안 한 덩이이고 그 밖(암호문)은 조각마다 하나다."""
    if not isinstance(piece, dict):
        return
    last = kept[-1] if kept else {}
    words = {"reasoning.text": "text", "reasoning.summary": "summary"}.get(str(piece.get("type")))
    if words is None or last.get("type") != piece["type"] or last.get("signature"):
        kept.append(dict(piece))
        return
    last[words] = (last.get(words) or "") + (piece.get(words) or "")
    last.update({k: v for k, v in piece.items() if v is not None and last.get(k) is None})


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, TypeError):
        return False
    return True
