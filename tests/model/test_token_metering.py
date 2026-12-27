"""토큰 계량 — "실측 없음"을 "실측 0"으로, 남의 레코드를 내 것으로 세지 않는다 (A-17).

2026-09-25 감사: 값이 전부 None 인 토큰 dict(usage 없는 grok·external json)와 usage 없는 claude 결과가
`tokens_estimated=False` 로 실측 계상됐고, openai_compat 비스트림은 usage 를 안 주는 서버의 `{0, 0}` 을
실측으로 기록했다. 상속 모드 kimi 는 실홈의 wire.jsonl 을 mtime 창으로 골라 재개한 세션의 옛 턴과 동시에 도는
다른 세션까지 합산했다. 실 CLI·네트워크 0.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend.executor.adapters import kimi_cli
from backend.executor.adapters.base import AdapterResult, has_token_counts
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.openai_compat import OpenAICompatAdapter


@pytest.mark.parametrize("tokens,estimated", [
    ({}, True),
    ({"input": None, "output": None, "total": None}, True),    # usage 없는 grok·external json
    ({"cached": 0, "requests": 3}, True),                       # 계량 수가 아니다
    ({"input": True}, True),                                    # bool 은 수가 아니다
    ({"input": 0, "output": 0}, False),                         # 벤더가 0 이라고 말했다
    ({"total": 7}, False),
    ({"input": 10, "output": None}, False),
])
def test_only_real_counts_make_a_measurement(tokens, estimated):
    assert has_token_counts(tokens) is (not estimated)
    assert AdapterResult(text="x", duration=0.0, tokens=tokens).tokens_estimated is estimated


def test_grok_without_usage_is_estimated():
    res = GrokCLIAdapter({"id": "grok-cli", "command": "grok"})._parse(
        ProcResult(0, json.dumps({"text": "hi", "sessionId": "s"}), "", 0.1))
    assert res.ok and res.tokens_estimated is True


def test_claude_without_usage_is_estimated_and_with_usage_is_measured():
    ad = ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})
    bare = ad._parse(ProcResult(0, json.dumps({"result": "ok"}), "", 0.1), None)
    assert bare.ok and bare.tokens["input"] is None and bare.tokens["cached"] == 0
    assert bare.tokens_estimated is True
    full = ad._parse(ProcResult(0, json.dumps({"result": "ok", "usage": {"input_tokens": 3, "output_tokens": 2}}),
                                "", 0.1), None)
    assert full.tokens["input"] == 3 and full.tokens_estimated is False


OAI = {"id": "or", "provider": "openrouter", "interface": "api",
       "api": {"format": "openai_compat", "base_url": "https://example.invalid/v1", "model": "m"}}


def _oai(body: dict) -> AdapterResult:
    ad = OpenAICompatAdapter(OAI, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    return asyncio.run(ad.call("q", {"id": "n"}, Path("."), timeout=10))


def test_openai_compat_non_stream_without_usage_is_estimated_not_zero():
    res = _oai({"choices": [{"message": {"role": "assistant", "content": "done"}, "finish_reason": "stop"}]})
    assert res.ok and res.tokens == {} and res.tokens_estimated is True


def test_openai_compat_non_stream_with_usage_keeps_the_single_call_contract():
    res = _oai({"choices": [{"message": {"role": "assistant", "content": "done"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1}})
    assert res.tokens == {"input": 5, "output": 1} and res.tokens_estimated is False


# ── kimi 상속 모드: 실홈 wire 에서 이번 호출 몫만 ─────────────────────────────
def _record(inp: int, out: int) -> str:
    return json.dumps({"type": "usage.record", "usage": {"inputOther": inp, "output": out}}) + "\n"


def _wire(home: Path, sid: str, agent: str = "main") -> Path:
    p = home / "sessions" / "wd_x" / f"session_{sid}" / "agents" / agent / "wire.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _inherit_call(tmp_path, monkeypatch, *, stdout_session: str | None):
    home = tmp_path / "real-kimi"
    monkeypatch.setenv("KIMI_CODE_HOME", str(home))
    mine = _wire(home, "mine")
    mine.write_text(_record(900, 90) + _record(800, 80), encoding="utf-8")     # 재개할 세션의 옛 턴 둘
    _wire(home, "idle").write_text(_record(700, 70), encoding="utf-8")        # 1초 창 안이지만 이번 호출과 무관

    async def run(args, *, cwd, env, input_text=None, timeout=None, **_kw):
        with mine.open("a", encoding="utf-8") as f:
            f.write(_record(10, 1))                                             # 이번 턴
        with _wire(home, "mine", "agent-0").open("a", encoding="utf-8") as f:
            f.write(_record(5, 1))                                              # 이번 턴의 서브에이전트
        _wire(home, "other").write_text(_record(300, 30), encoding="utf-8")     # 동시에 도는 다른 세션
        lines = [json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})]
        if stdout_session:
            lines.insert(0, json.dumps({"session_id": stdout_session}))
        return ProcResult(0, "\n".join(lines), "", 0.1, False)

    monkeypatch.setattr(kimi_cli, "run_cli", run)
    return asyncio.run(kimi_cli.KimiCLIAdapter({"id": "kimi", "command": "kimi"}).call(
        "Q", {"id": "n", "harness_mode": "inherit"}, tmp_path))


def test_kimi_inherit_counts_only_this_sessions_new_records(tmp_path, monkeypatch):
    res = _inherit_call(tmp_path, monkeypatch, stdout_session="mine")
    assert res.ok
    assert res.tokens == {"input": 15, "output": 2, "total": 17, "cached": 0, "requests": 2}


def test_kimi_inherit_without_a_session_id_still_drops_the_old_turns(tmp_path, monkeypatch):
    """세션 id 를 못 읽으면 창 전체로 돌아가되, 호출 전부터 있던 바이트는 여전히 뺀다 — 동시 세션은 남는 한계다."""
    res = _inherit_call(tmp_path, monkeypatch, stdout_session=None)
    assert res.tokens == {"input": 315, "output": 32, "total": 347, "cached": 0, "requests": 3}
