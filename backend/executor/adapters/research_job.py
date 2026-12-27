"""작업형 API 어댑터(D134) — 일을 맡기고(create) 끝날 때까지 묻고(poll) 결과를 읽는다.

벤더의 조사 에이전트(Deep Research)는 요청 하나에 응답 하나가 오는 API 가 아니다. 몇 분에서 몇십 분 동안 검색하고
읽고 쓰는 **작업**이라, 연결을 붙든 채 기다리지 않고 작업 id 를 받아 상태를 묻는다. Chat Completions 계층
(`openai_compat`)으로는 닿지 않는다 — 두 벤더 모두 다른 엔드포인트다.

| `api.format` | 맡기기 | 묻기 | 그만두기 |
|---|---|---|---|
| `gemini_interactions` | `POST {base}/interactions` | `GET {base}/interactions/{id}` | `POST {base}/interactions/{id}/cancel` |
| `openai_responses` | `POST {base}/responses` | `GET {base}/responses/{id}` | `POST {base}/responses/{id}/cancel` |

⚠️ **실 호출로 재지 못했다.** 2026-09-28 에 두 벤더의 공식 문서(REST 예시와 API 레퍼런스)로 모양을 맞췄고 이 기계에는
두 벤더의 API 키가 없다. 테스트는 문서의 응답 모양을 흉내 낸 가짜 전송(`httpx.MockTransport`)이다. 키를 넣고 처음 돌릴 때
응답의 칸 이름부터 확인하라 — 읽는 자리는 `_text_of`·`_tokens_of` 둘이다.

`AdapterResult` 계약은 다른 API 어댑터와 같다: 던지지 않는다, 실패는 `text=""`·`ok=False`·`error`, 어휘도 같다
(`timeout` · `api connection failed: …` · `api {status}: …` · `api response parse failed: …` · `api: empty response`).
작업이 성공이 아닌 상태로 끝나면 `api: the job ended as <status>` 다 — 잘린 보고서(`incomplete`)도 답이 아니다(D116).

**그만두기를 잊지 않는다.** 시간이 다 됐거나 run 이 멈추면(취소) 벤더의 작업은 혼자 계속 돌며 과금된다. 그래서
타임아웃·취소·연락 두절에서 그만두기 요청을 한 번 보낸다(실패해도 결과는 같다 — 보냈다는 사실만 `native` 에 남는다).

시스템 지시(Nabla 정체성)는 입력 글 앞에 붙인다 — 조사 에이전트에 시스템 지시 칸을 같이 쓸 수 있는지 문서가 말하지
않는다. 파일 조작 불가(agentic=false), 노드 `mcp` 는 쓰지 않는다(벤더의 원격 MCP 도구는 엔트리의 `api.tools` 로만).
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from backend.env import api_key, load_env
from backend.executor.adapters.base import DEFAULT_PERMISSION, Adapter, AdapterResult
from backend.executor.adapters.cli_common import positive_int as _whole
from backend.model_catalog import default_key_env

GEMINI = "gemini_interactions"
OPENAI = "openai_responses"
FORMATS = (GEMINI, OPENAI)

_PATHS = {GEMINI: "interactions", OPENAI: "responses"}
_KEY_ENV = {GEMINI: "GEMINI_API_KEY", OPENAI: "OPENAI_API_KEY"}
# 도는 중 — 그 밖의 상태는 전부 끝난 것이고, `completed` 만 성공이다
_RUNNING = frozenset({"queued", "in_progress"})
_DONE = "completed"
# 성공이 아닌 끝의 까닭(사람이 본다) — 표에 없는 상태는 이름 그대로 낸다
_ENDED = {
    "failed": "the job failed",
    "cancelled": "the job was cancelled",
    "incomplete": "the job stopped before the report was finished",
    "budget_exceeded": "the job ran out of its budget",
    "requires_action": "the job is waiting for an answer this adapter cannot give",
}

DEFAULT_POLL_SECONDS = 10.0
#: 요청 하나의 상한 — 노드의 `timeout_seconds`(작업 전체의 상한)와 다르다
REQUEST_TIMEOUT = 60.0
#: 상태를 연달아 이만큼 못 물으면 연락이 끊긴 것으로 본다(한두 번의 5xx·끊김으로 몇십 분짜리 작업을 버리지 않는다)
MAX_POLL_FAILURES = 3
#: 진행 조각을 내는 간격(초) — 상태가 바뀌면 바로 낸다
PROGRESS_EVERY = 60.0

_sleep = asyncio.sleep          # 테스트가 갈아 끼운다(기다리지 않게)


class ResearchJobAdapter(Adapter):
    prompt_channel = "http"
    consumes_mcp = False
    enforces_permission = "n/a"
    # 조사 작업은 벤더가 호스팅하는 웹 검색이 본체다(D403) — 허용은 켤 것이 없고(n/a), **차단은 걸 스위치가 없다**: 웹 검색을 빼면 이 모델은 조사를 하지 못한다.
    # 그래서 차단 요청은 프롬프트의 부탁뿐(prompt-only)이라고 적고 러너가 알린다(D406 — 예전에는 차단도 n/a 라서 조사 모드의 기본 차단이 아무 안내 없이 웹을 썼다)
    network_levels = {"read": {"allow": "n/a", "deny": "prompt-only"},
                      "write": {"allow": "n/a", "deny": "prompt-only"}}
    long_running = True

    def __init__(self, model_entry: dict[str, Any], transport: Optional[httpx.AsyncBaseTransport] = None):
        super().__init__(model_entry)
        api = model_entry.get("api") or {}
        self.api = api
        self.format = api.get("format") if api.get("format") in FORMATS else OPENAI
        self.base_url = str(api.get("base_url") or "").rstrip("/")
        self.api_model = api.get("model") or model_entry.get("id")
        self.api_key_env = api.get("api_key_env") or default_key_env(_KEY_ENV[self.format], self.base_url)
        poll = api.get("poll_seconds")
        self.poll_seconds = float(poll) if isinstance(poll, (int, float)) and not isinstance(poll, bool) and poll > 0 \
            else DEFAULT_POLL_SECONDS
        self._transport = transport  # 테스트 주입용

    # ── 요청 ──────────────────────────────────────────────────────────
    def _headers(self) -> dict[str, str]:
        load_env()
        headers = {"Content-Type": "application/json"}
        if self.api_key_env:
            key = api_key(self.api_key_env)
            if self.format == GEMINI:
                headers["x-goog-api-key"] = key
            else:
                headers["Authorization"] = f"Bearer {key}"
        extra = self.api.get("headers")
        for name, value in (extra.items() if isinstance(extra, dict) else ()):
            headers[str(name)] = str(value)
        return headers

    def _body(self, model: str, text: str) -> dict[str, Any]:
        body: dict[str, Any] = {"input": text, "background": True}
        if self.format == GEMINI:
            # 조사 에이전트는 `agent`, 보통 모델은 `model` 이다 — 엔트리가 말한다(`api.target`)
            body["agent" if self.api.get("target") == "agent" else "model"] = model
            if isinstance(self.api.get("agent_config"), dict):
                body["agent_config"] = dict(self.api["agent_config"])
            if isinstance(self.api.get("tools"), list) and self.api["tools"]:
                body["tools"] = list(self.api["tools"])
            return body
        body["model"] = model
        # 조사 모델은 데이터 출처가 하나 이상 있어야 한다(공식 가이드) — 엔트리가 안 적었으면 웹 검색 하나
        tools = self.api.get("tools")
        body["tools"] = list(tools) if isinstance(tools, list) and tools else [{"type": "web_search_preview"}]
        if _whole(self.api.get("max_tool_calls")):
            body["max_tool_calls"] = self.api["max_tool_calls"]
        return body

    def _url(self, job_id: Optional[str] = None, *, cancel: bool = False) -> str:
        url = f"{self.base_url}/{_PATHS[self.format]}"
        if job_id:
            url += f"/{job_id}"
        return url + ("/cancel" if cancel else "")

    async def _send(self, client: httpx.AsyncClient, method: str, url: str,
                    body: Optional[dict[str, Any]] = None) -> tuple[dict[str, Any], Optional[str], str]:
        """(응답 dict, 오류 문구, 원본) — 예외를 밖으로 흘리지 않는다(취소는 예외가 아니라 신호라 그대로 올린다)."""
        try:
            resp = await client.request(method, url, json=body, headers=self._headers())
        except httpx.TimeoutException:
            return {}, "api connection failed: the request timed out", ""
        except httpx.HTTPError as exc:
            return {}, f"api connection failed: {exc}", ""
        raw = resp.text[:2000]
        if resp.status_code != 200:
            return {}, f"api {resp.status_code}: {resp.text[:200]}", raw
        try:
            obj = resp.json()
        except ValueError as exc:
            return {}, f"api response parse failed: {exc}", raw
        if not isinstance(obj, dict):
            return {}, "api response parse failed: the body is not a JSON object", raw
        return obj, None, raw

    async def _cancel(self, client: httpx.AsyncClient, job_id: str) -> bool:
        """그만두기 요청 한 번 — 성패는 돌려주기만 한다. 취소 중에 또 취소돼도 조용히 끝낸다."""
        try:
            _, err, _ = await asyncio.wait_for(asyncio.shield(self._send(client, "POST", self._url(job_id, cancel=True))),
                                               timeout=15.0)
            return err is None
        except BaseException:  # noqa: BLE001 — 그만두기가 실패해도 부른 쪽의 결과는 같다
            return False

    # ── 호출 ──────────────────────────────────────────────────────────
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
    ) -> AdapterResult:
        started = time.time()
        model = (node_spec.get("model") or {}).get("submodel") or self.api_model
        text = f"{system_prompt.strip()}\n\n{prompt}" if system_prompt and system_prompt.strip() else prompt
        nid = node_spec.get("id")
        deadline = None if timeout is None else started + float(timeout)
        facts: dict[str, Any] = {"job": {"polls": 0}}

        def fail(error: str, raw: str = "", tokens: Optional[dict[str, Any]] = None) -> AdapterResult:
            return AdapterResult(text="", duration=time.time() - started, tokens=tokens or {}, raw=raw,
                                 ok=False, error=error, native=_trim(facts))

        def say(status: str) -> None:
            if on_progress is None:
                return
            try:
                on_progress({"kind": "tool", "tool": "research", "node": nid,
                             "text": f"{status} · {int(time.time() - started)}s"})
            except Exception:  # noqa: BLE001 — 표시 콜백이 호출을 죽이면 안 된다
                pass

        async with httpx.AsyncClient(timeout=httpx.Timeout(REQUEST_TIMEOUT), transport=self._transport) as client:
            obj, err, raw = await self._send(client, "POST", self._url(), self._body(str(model), text))
            if err:
                return fail(err, raw)
            job_id = str(obj.get("id") or "")
            if not job_id:
                return fail("api response parse failed: the job has no id", raw)
            facts["job"]["id"] = job_id
            status = str(obj.get("status") or "")
            said, said_at, misses = "", 0.0, 0
            try:
                while status in _RUNNING:
                    if status != said or time.time() - said_at >= PROGRESS_EVERY:
                        say(status)
                        said, said_at = status, time.time()
                    if deadline is not None and time.time() + self.poll_seconds > deadline:
                        facts["job"]["cancel_sent"] = await self._cancel(client, job_id)
                        return fail("timeout", raw)
                    await _sleep(self.poll_seconds)
                    got, err, raw = await self._send(client, "GET", self._url(job_id))
                    facts["job"]["polls"] += 1
                    if err:
                        misses += 1
                        # 4xx 는 기다려도 안 바뀐다(키가 죽었다·작업이 없다). 그 밖에는 몇 번 더 묻는다
                        gone = err.startswith("api 4") and not err.startswith("api 429")
                        if gone or misses >= MAX_POLL_FAILURES:
                            facts["job"]["cancel_sent"] = await self._cancel(client, job_id)
                            return fail(err, raw)
                        continue
                    misses = 0
                    obj = got
                    status = str(obj.get("status") or "")
            except asyncio.CancelledError:
                # run 이 멈췄다 — 벤더의 작업은 혼자 계속 돌며 과금된다. 그만두라고 말하고 취소를 그대로 올린다
                await self._cancel(client, job_id)
                raise

        facts["job"]["status"] = status
        facts.update(_facts_of(self.format, obj))
        tokens = _tokens_of(self.format, obj)
        if status != _DONE:
            why = _ENDED.get(status, f"the job ended as '{status or 'unknown'}'")
            detail = _error_of(obj)
            return fail(f"api: {why}" + (f" — {detail}" if detail else "") + f" (status={status or 'unknown'})",
                        raw, tokens)
        report, sources = _text_of(self.format, obj)
        if not report:
            return fail("api: empty response", raw, tokens)
        return AdapterResult(text=_with_sources(report, sources), duration=time.time() - started, tokens=tokens,
                             raw=raw, ok=True, native=_trim(facts))


# ── 응답 읽기 ────────────────────────────────────────────────────────────
def _trim(facts: dict[str, Any]) -> dict[str, Any]:
    """빈 칸을 걷는다 — 벤더가 말하지 않은 것을 0 으로 채우지 않는다."""
    return {k: v for k, v in facts.items() if v not in (None, {}, [], 0)}


def _error_of(obj: dict[str, Any]) -> str:
    err = obj.get("error")
    if not err and isinstance(obj.get("errors"), list) and obj["errors"]:
        err = obj["errors"][0]
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or "")[:300]
    if isinstance(err, str):
        return err[:300]
    details = obj.get("incomplete_details")
    if isinstance(details, dict) and details.get("reason"):
        return str(details["reason"])[:300]
    return ""


def _parts(items: Any, kinds: tuple[str, ...]) -> list[dict[str, Any]]:
    """글 조각(`type` 이 `kinds` 중 하나이고 `text` 가 글인 것)."""
    return [c for c in (items if isinstance(items, list) else [])
            if isinstance(c, dict) and c.get("type") in kinds and isinstance(c.get("text"), str)]


def _text_of(fmt: str, obj: dict[str, Any]) -> tuple[str, list[tuple[str, str]]]:
    """(보고서, [(제목, URL)]) — 마지막 답 하나를 읽는다. 중간 단계(검색·생각)의 글은 답이 아니다."""
    holders: list[list[dict[str, Any]]] = []
    if fmt == GEMINI:
        # 지금 문서의 모양은 `steps[].content[]`(type model_output), 2026-09-27 에 읽은 문서는 `outputs[]` 였다 — 둘 다 읽는다
        for step in (obj.get("steps") if isinstance(obj.get("steps"), list) else []):
            if isinstance(step, dict) and step.get("type", "model_output") == "model_output":
                found = _parts(step.get("content"), ("text",))
                if found:
                    holders.append(found)
        if not holders:
            found = _parts(obj.get("outputs"), ("text",))
            if found:
                holders.append(found[-1:])
    else:
        for item in (obj.get("output") if isinstance(obj.get("output"), list) else []):
            if isinstance(item, dict) and item.get("type") == "message":
                found = _parts(item.get("content"), ("output_text", "text"))
                if found:
                    holders.append(found)
    if not holders:
        whole = obj.get("output_text")
        return (whole.strip(), []) if isinstance(whole, str) else ("", [])
    last = holders[-1]
    report = "\n\n".join(c["text"].strip() for c in last if c["text"].strip())
    sources: list[tuple[str, str]] = []
    for c in last:
        for note in (c.get("annotations") if isinstance(c.get("annotations"), list) else []):
            url = note.get("url") if isinstance(note, dict) else None
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                pair = (str(note.get("title") or "").strip(), url)
                if url not in [u for _, u in sources]:
                    sources.append(pair)
    return report, sources


def _with_sources(report: str, sources: list[tuple[str, str]]) -> str:
    """인용의 출처를 글 끝에 붙인다 — 주석(annotations)은 글 밖에 있어서, 안 붙이면 하류 노드는 출처를 못 본다.
    이미 글에 든 URL 은 다시 적지 않는다."""
    missing = [(title, url) for title, url in sources if url not in report]
    if not missing:
        return report
    lines = [f"{i}. {title} — {url}" if title else f"{i}. {url}" for i, (title, url) in enumerate(missing, 1)]
    return report + "\n\nSources\n" + "\n".join(lines)


def _tokens_of(fmt: str, obj: dict[str, Any]) -> dict[str, Any]:
    """usage → `{input, output, total, cached}`. 어댑터 공통 규약: input 은 캐시 포함 총 입력이고 cached 가 그 부분집합."""
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    if not usage:
        return {}
    if fmt == GEMINI:
        # 생각 토큰은 출력 단가로 과금된다 — output 에 더한다. 도구가 쓴 토큰은 입력에 더한다(모를 때는 더 세는 쪽으로)
        inp = _whole(usage.get("total_input_tokens")) + _whole(usage.get("total_tool_use_tokens"))
        out = _whole(usage.get("total_output_tokens")) + _whole(usage.get("total_thought_tokens"))
        total, cached = _whole(usage.get("total_tokens")), _whole(usage.get("total_cached_tokens"))
    else:
        inp, out = _whole(usage.get("input_tokens")), _whole(usage.get("output_tokens"))
        total = _whole(usage.get("total_tokens"))
        details = usage.get("input_tokens_details")
        cached = _whole(details.get("cached_tokens")) if isinstance(details, dict) else 0
    if not (inp or out or total):
        return {}
    tokens: dict[str, Any] = {"input": inp, "output": out, "total": max(total, inp + out)}
    if cached:
        tokens["cached"] = cached
    return tokens


def _facts_of(fmt: str, obj: dict[str, Any]) -> dict[str, Any]:
    """벤더가 보고한 실행 사실 — 웹 검색 횟수(토큰 밖에서 따로 과금된다)와 도구 호출 수."""
    items = obj.get("output") if fmt == OPENAI else obj.get("steps")
    kinds: dict[str, int] = {}
    for item in (items if isinstance(items, list) else []):
        kind = item.get("type") if isinstance(item, dict) else None
        if isinstance(kind, str) and kind.endswith("_call"):
            kinds[kind] = kinds.get(kind, 0) + 1
    searches = sum(n for kind, n in kinds.items() if "search" in kind and "file" not in kind)
    return {"web_searches": searches, "tool_calls": kinds}
