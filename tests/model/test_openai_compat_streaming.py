"""openai_compat 스트리밍·history(S13) — SSE 조각이 on_progress 로 흐르고 usage 가 tokens 로, MCP 가 있으면 스트림 없이. 실 API 0."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from _optional import needs

ENTRY = {"id": "deepseek-api", "interface": "api", "provider": "deepseek", "agentic": False,
         "api": {"format": "openai_compat", "base_url": "https://api.deepseek.test/v1", "api_key_env": "TEST_DS_KEY", "model": "deepseek-chat"},
         "submodels": ["deepseek-chat"]}


def _sse(chunks, usage=None):
    out = []
    for c in chunks:
        out.append("data: " + json.dumps({"choices": [{"delta": {"content": c}}]}) + "\n\n")
    if usage is not None:
        out.append("data: " + json.dumps({"choices": [], "usage": usage}) + "\n\n")
    out.append("data: [DONE]\n\n")
    return "".join(out)


def _call(ad, **kw):
    spec = kw.pop("node", {"id": "n", "model": {"id": "deepseek-api"}})
    return asyncio.run(ad.call("q", spec, Path("."), **kw))


def test_streaming_chunks_reach_on_progress_and_usage_lands_in_tokens(monkeypatch):
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, content=_sse(["Hel", "lo"], {"prompt_tokens": 9, "completion_tokens": 2}).encode(),
                              headers={"content-type": "text/event-stream"})

    chunks = []
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)), on_progress=lambda ev: chunks.append(ev))
    assert res.ok and res.text == "Hello" and res.tokens == {"input": 9, "output": 2}
    assert [c["text"] for c in chunks] == ["Hel", "lo"] and chunks[0]["kind"] == "text" and chunks[0]["node"] == "n"
    assert seen["body"]["stream"] is True and seen["body"]["stream_options"] == {"include_usage": True}


def test_a_stream_without_usage_is_estimated_not_zero(monkeypatch):
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    handler = lambda req: httpx.Response(200, content=_sse(["x"]).encode(), headers={"content-type": "text/event-stream"})  # noqa: E731
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)), on_progress=lambda ev: None)
    assert res.ok and res.text == "x" and res.tokens == {} and res.tokens_estimated is True


@needs("backend.mcp")
def test_with_mcp_tools_every_round_is_streamed_and_tool_calls_are_assembled(monkeypatch):
    """툴벨트가 열려 있어도 스트림(D115) — 옛 계약은 "툴이 있으면 JSON 한 번" 이었고, 플랫폼 채팅이 도구를 갖는 순간
    답이 끝날 때까지 화면이 비었다. 이제 라운드마다 SSE 를 읽고 `delta.tool_calls[i]` 조각을 index 별로 이어 붙인다."""
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    from backend.mcp import toolbelt
    from backend.mcp.client import MCPCallResult

    class _Belt:
        rounds: list = []
        errors: list = []
        calls: list = []

        def openai_specs(self, provider):
            return [{"type": "function", "function": {"name": "platform__validate_team", "parameters": {"type": "object"}}}]

        def action(self, name, args):
            from backend.approval_actions import arguments_action

            return {"source": "mcp", "tool": name, **arguments_action(args)}

        async def call(self, name, args):
            self.calls.append((name, args))
            return MCPCallResult(text='{"valid": true}')

        async def aclose(self):
            return None

    belt = _Belt()

    async def fake_open(ids):
        return belt

    monkeypatch.setattr(toolbelt, "open_toolbelt", fake_open)
    bodies = []

    def chunk(delta):
        return "data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n"

    def handler(req):
        bodies.append(json.loads(req.content))
        if len(bodies) == 1:
            # 1라운드: 이름은 첫 조각에만, 인자는 두 조각으로 쪼개져 온다(OpenAI·DeepSeek 의 실제 모양)
            sse = (chunk({"role": "assistant", "content": ""})
                   + chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                            "function": {"name": "platform__validate_team", "arguments": "{\"document\": {\"me"}}]})
                   + chunk({"tool_calls": [{"index": 0, "function": {"arguments": "ta\": 1}}"}}]})
                   + "data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}) + "\n\n"
                   + "data: [DONE]\n\n")
        else:
            sse = _sse(["검증 ", "통과"], {"prompt_tokens": 7, "completion_tokens": 2})
        return httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"})

    seen = []
    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)),
                node={"id": "n", "model": {"id": "deepseek-api"}, "mcp": ["platform:del:c"]}, on_progress=seen.append)
    assert res.ok and res.text == "검증 통과"
    assert all(b["stream"] is True and b["tools"] for b in bodies) and len(bodies) == 2
    assert belt.calls == [("platform__validate_team", {"document": {"meta": 1}})]
    # 2라운드 요청은 조립된 tool_calls 메시지와 tool 결과를 그대로 되돌려 보낸다
    assistant = next(m for m in bodies[1]["messages"] if m["role"] == "assistant")
    assert assistant["tool_calls"][0]["id"] == "call_1" and assistant["tool_calls"][0]["function"]["arguments"] == '{"document": {"meta": 1}}'
    assert bodies[1]["messages"][-1]["role"] == "tool" and bodies[1]["messages"][-1]["tool_call_id"] == "call_1"
    assert res.tokens == {"input": 12, "output": 5, "requests": 2,
                          "per_request": [{"input": 5, "output": 3}, {"input": 7, "output": 2}]}    # 스트림 라운드도 요청별 사용량을 남긴다
    kinds = [(ev["kind"], ev.get("tool")) for ev in seen]
    assert ("tool", "platform__validate_team") in kinds and [ev["text"] for ev in seen if ev["kind"] == "text"] == ["검증 ", "통과"]
    tool = next(ev for ev in seen if ev["kind"] == "tool")
    assert tool["detail"] == {"document": {"meta": 1}} and tool["action"]["tool"] == "platform__validate_team"


def test_history_is_prepended_to_the_user_message(monkeypatch):
    monkeypatch.setenv("TEST_DS_KEY", "sk-not-real")
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    res = _call(OpenAICompatAdapter(ENTRY, transport=httpx.MockTransport(handler)),
                history=[{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}], system_prompt="sys")
    assert res.ok
    assert seen["body"]["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "a"},
                                        {"role": "assistant", "content": "b"}, {"role": "user", "content": "q"}]
