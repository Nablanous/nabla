"""작업형 API 어댑터(D134) — 맡기고, 묻고, 읽고, 그만둔다.

응답은 2026-09-28 에 읽은 두 벤더 공식 문서의 모양을 흉내 낸 것이다(실 호출로 잰 것이 아니다 — 이 기계에 키가 없다).
여기서 잠그는 것은 어댑터가 **그 모양을 받았을 때** 하는 일이다:
  - 끝날 때까지 묻고, `completed` 만 성공으로 읽는다. 잘린 보고서(`incomplete`)·실패·취소는 답이 아니다.
  - 시간이 다 되거나 run 이 멈추면 벤더에 그만두라고 말한다 — 안 그러면 작업이 혼자 돌며 과금된다.
  - 한두 번 못 물었다고 몇십 분짜리 작업을 버리지 않는다. 4xx 는 기다려도 안 바뀌므로 바로 끝낸다.
  - 인용의 출처를 글 끝에 붙인다. 토큰은 어댑터 공통 규약으로 옮긴다.
네트워크 0(가짜 전송), 기다림 0(`_sleep` 을 갈아 끼운다).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend.executor.adapters import adapter_capabilities, adapter_target, build_adapter, fanout_controls
from backend.executor.adapters import research_job
from backend.executor.adapters.base import is_auth_error, is_quota_error
from backend.executor.adapters.research_job import ResearchJobAdapter
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT
from _models import load_models

WS = Path(".")
GEMINI = {"id": "gemini-deep-research", "provider": "google", "interface": "api",
          "api": {"format": "gemini_interactions", "base_url": "https://example.invalid/v1beta",
                  "api_key_env": "GEMINI_API_KEY", "model": "deep-research-preview-04-2026", "target": "agent",
                  "poll_seconds": 15, "min_timeout_seconds": 1800}}
OPENAI = {"id": "openai-deep-research", "provider": "openai", "interface": "api",
          "api": {"format": "openai_responses", "base_url": "https://example.invalid/v1",
                  "api_key_env": "OPENAI_API_KEY", "model": "o4-mini-deep-research", "poll_seconds": 15}}

GEMINI_DONE = {
    "id": "v1_abc", "object": "interaction", "status": "completed", "agent": "deep-research-preview-04-2026",
    "steps": [
        {"type": "google_search_call", "queries": ["tpu history"]},
        {"type": "model_output", "content": [{"type": "text", "text": "draft thoughts"}]},
        {"type": "google_search_call", "queries": ["tpu v5"]},
        {"type": "model_output", "content": [
            {"type": "text", "text": "TPUs were announced in 2016 [1].",
             "annotations": [{"type": "url_citation", "url": "https://cloud.google.com/tpu", "title": "Cloud TPU",
                              "start_index": 0, "end_index": 30}]},
            {"type": "text", "text": "See https://example.org/paper for details.",
             "annotations": [{"type": "url_citation", "url": "https://example.org/paper", "title": "Paper"},
                             {"type": "url_citation", "url": "https://cloud.google.com/tpu", "title": "Cloud TPU"}]},
        ]},
    ],
    "usage": {"total_input_tokens": 1000, "total_output_tokens": 200, "total_thought_tokens": 300,
              "total_tool_use_tokens": 50, "total_cached_tokens": 400, "total_tokens": 1550},
}
OPENAI_DONE = {
    "id": "resp_123", "object": "response", "status": "completed", "model": "o4-mini-deep-research",
    "output": [
        {"type": "reasoning", "summary": []},
        {"type": "web_search_call", "action": {"type": "search", "query": "semaglutide"}},
        {"type": "web_search_call", "action": {"type": "open_page", "url": "https://who.int/x"}},
        {"type": "code_interpreter_call", "code": "1+1"},
        {"type": "message", "content": [
            {"type": "output_text", "text": "Spending rose 12% (WHO).",
             "annotations": [{"url": "https://who.int/x", "title": "WHO report", "start_index": 0, "end_index": 10}]}]},
    ],
    "usage": {"input_tokens": 5000, "output_tokens": 900, "total_tokens": 5900,
              "input_tokens_details": {"cached_tokens": 1200}, "output_tokens_details": {"reasoning_tokens": 700}},
}


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    waits: list[float] = []

    async def _sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(research_job, "_sleep", _sleep)
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    return waits


class Vendor:
    """가짜 벤더 — 맡기기에 `first`, 묻기에 `then` 을 차례로 답한다(마지막 것을 되풀이). 받은 요청을 적는다."""

    def __init__(self, first, then=()):
        self.first, self.then, self.seen = first, list(then), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.seen.append((request.method, str(request.url), body, dict(request.headers)))
        if request.url.path.endswith("/cancel"):
            return httpx.Response(200, json={"id": "x", "status": "cancelled"})
        if request.method == "POST":
            reply = self.first
        else:
            polls = sum(1 for m, _, _, _ in self.seen if m == "GET")
            reply = self.then[min(polls - 1, len(self.then) - 1)]
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)

    def calls(self) -> list[str]:
        return [f"{m} {u.split('example.invalid')[1]}" for m, u, _, _ in self.seen]


def _call(entry, vendor, *, timeout=3600.0, node=None, progress=None, system=None):
    adapter = ResearchJobAdapter(entry, transport=httpx.MockTransport(vendor))
    return asyncio.run(adapter.call("QUESTION", node or {"id": "n"}, WS, timeout=timeout,
                                    on_progress=progress, system_prompt=system))


# ── 맡기기 ─────────────────────────────────────────────────────────────
def test_the_gemini_job_is_created_the_way_the_reference_shows(_no_waiting):
    vendor = Vendor({"id": "v1_abc", "status": "in_progress"}, [{"id": "v1_abc", "status": "in_progress"}, GEMINI_DONE])
    res = _call(GEMINI, vendor, system="You are Nabla.")
    method, url, body, headers = vendor.seen[0]
    assert (method, url) == ("POST", "https://example.invalid/v1beta/interactions")
    assert body == {"input": "You are Nabla.\n\nQUESTION", "background": True,
                    "agent": "deep-research-preview-04-2026"}
    assert headers["x-goog-api-key"] == "g-key" and "authorization" not in headers
    assert vendor.calls() == ["POST /v1beta/interactions", "GET /v1beta/interactions/v1_abc",
                              "GET /v1beta/interactions/v1_abc"]
    assert _no_waiting == [15.0, 15.0]
    assert res.ok and res.error is None


def test_the_openai_job_carries_a_data_source(_no_waiting):
    vendor = Vendor({"id": "resp_123", "status": "queued"}, [OPENAI_DONE])
    res = _call(OPENAI, vendor)
    method, url, body, headers = vendor.seen[0]
    assert (method, url) == ("POST", "https://example.invalid/v1/responses")
    assert body == {"input": "QUESTION", "background": True, "model": "o4-mini-deep-research",
                    "tools": [{"type": "web_search_preview"}]}, "조사 모델은 데이터 출처가 하나 이상 있어야 한다"
    assert headers["authorization"] == "Bearer o-key"
    assert vendor.calls()[1] == "GET /v1/responses/resp_123"
    assert res.ok


def test_the_node_picks_the_variant_and_the_entry_picks_the_tools():
    entry = {**OPENAI, "api": {**OPENAI["api"], "max_tool_calls": 40,
                               "tools": [{"type": "web_search_preview"}, {"type": "code_interpreter",
                                                                         "container": {"type": "auto"}}]}}
    vendor = Vendor(OPENAI_DONE)
    _call(entry, vendor, node={"id": "n", "model": {"id": "openai-deep-research", "submodel": "o3-deep-research"}})
    body = vendor.seen[0][2]
    assert body["model"] == "o3-deep-research" and body["max_tool_calls"] == 40 and len(body["tools"]) == 2
    model_entry = {**GEMINI, "api": {**GEMINI["api"], "target": "model", "model": "gemini-3.8-flash",
                                     "agent_config": {"type": "deep-research", "thinking_summaries": "auto"},
                                     "headers": {"Api-Revision": "2026-05-20"}}}
    vendor = Vendor(GEMINI_DONE)
    _call(model_entry, vendor)
    _, _, body, headers = vendor.seen[0]
    assert body["model"] == "gemini-3.8-flash" and "agent" not in body
    assert body["agent_config"] == {"type": "deep-research", "thinking_summaries": "auto"}
    assert headers["api-revision"] == "2026-05-20"


def test_a_job_that_is_done_at_once_is_not_polled(_no_waiting):
    vendor = Vendor(OPENAI_DONE)
    assert _call(OPENAI, vendor).ok
    assert vendor.calls() == ["POST /v1/responses"] and _no_waiting == []


# ── 읽기 ───────────────────────────────────────────────────────────────
def test_the_last_answer_is_the_report_and_its_sources_follow_it():
    res = _call(GEMINI, Vendor(GEMINI_DONE))
    assert res.text == ("TPUs were announced in 2016 [1].\n\nSee https://example.org/paper for details."
                        "\n\nSources\n1. Cloud TPU — https://cloud.google.com/tpu")
    assert "draft thoughts" not in res.text, "중간 단계의 글은 답이 아니다"
    res = _call(OPENAI, Vendor(OPENAI_DONE))
    assert res.text == "Spending rose 12% (WHO).\n\nSources\n1. WHO report — https://who.int/x"


def test_tokens_follow_the_shared_convention():
    gem = _call(GEMINI, Vendor(GEMINI_DONE))
    # 생각 토큰은 출력 단가로 과금된다 — output 에. 도구가 쓴 토큰은 input 에(더 세는 쪽으로)
    assert gem.tokens == {"input": 1050, "output": 500, "total": 1550, "cached": 400}
    assert gem.tokens_estimated is False
    oai = _call(OPENAI, Vendor(OPENAI_DONE))
    assert oai.tokens == {"input": 5000, "output": 900, "total": 5900, "cached": 1200}


def test_the_record_says_what_the_vendor_did():
    gem = _call(GEMINI, Vendor({"id": "v1_abc", "status": "queued"}, [GEMINI_DONE]))
    assert gem.native == {"job": {"polls": 1, "id": "v1_abc", "status": "completed"}, "web_searches": 2,
                          "tool_calls": {"google_search_call": 2}}
    oai = _call(OPENAI, Vendor(OPENAI_DONE))
    assert oai.native["web_searches"] == 2, "웹 검색은 토큰 밖에서 따로 과금된다 — 횟수를 남긴다"
    assert oai.native["tool_calls"] == {"web_search_call": 2, "code_interpreter_call": 1}
    assert oai.native["job"] == {"polls": 0, "id": "resp_123", "status": "completed"}, "맡기자마자 끝났다 — 묻지 않았다"


def test_the_older_gemini_shape_is_still_read():
    """2026-09-27 에 읽은 문서는 출력 칸을 `outputs` 로 적었다 — 실 호출로 재기 전이라 둘 다 읽는다."""
    old = {"id": "v1_abc", "status": "completed", "outputs": [{"type": "thought", "summary": "…"},
                                                              {"type": "text", "text": "REPORT"}]}
    assert _call(GEMINI, Vendor(old)).text == "REPORT"
    assert _call(GEMINI, Vendor({"id": "v1_abc", "status": "completed", "output_text": " REPORT "})).text == "REPORT"


def test_a_finished_job_without_a_report_is_a_failure():
    res = _call(OPENAI, Vendor({"id": "resp_1", "status": "completed",
                                "output": [{"type": "web_search_call"}], "usage": {"input_tokens": 9, "output_tokens": 1}}))
    assert not res.ok and res.error == "api: empty response" and res.text == ""
    assert res.tokens == {"input": 9, "output": 1, "total": 10}, "쓴 토큰은 답이 없어도 센다"


# ── 끝났지만 성공이 아닌 것 ────────────────────────────────────────────
@pytest.mark.parametrize("status,word", [
    ("failed", "the job failed"), ("cancelled", "the job was cancelled"),
    ("incomplete", "stopped before the report was finished"), ("budget_exceeded", "ran out of its budget"),
    ("requires_action", "waiting for an answer"), ("paused", "the job ended as 'paused'"), ("", "'unknown'"),
])
def test_only_completed_is_an_answer(status, word):
    done = {**OPENAI_DONE, "status": status}
    res = _call(OPENAI, Vendor({"id": "resp_123", "status": "in_progress"}, [done]))
    assert not res.ok and res.text == "", "끝났어도 성공이 아니면 글을 답으로 내지 않는다(잘린 보고서 포함)"
    assert word in res.error and res.error.startswith("api: ")
    assert res.tokens["total"] == 5900, "쓴 토큰은 답이 없어도 센다"
    assert res.native["job"]["status"] == status


def test_the_vendors_reason_is_kept():
    failed = {"id": "resp_1", "status": "failed", "error": {"code": "rate_limit_exceeded", "message": "Rate limit reached"}}
    res = _call(OPENAI, Vendor(failed))
    assert res.error == "api: the job failed — Rate limit reached (status=failed)" and is_quota_error(res.error)
    cut = {"id": "resp_1", "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}
    assert "max_output_tokens" in _call(OPENAI, Vendor(cut)).error
    gem = {"id": "v1", "status": "failed", "errors": [{"code": "x", "message": "agent crashed"}]}
    assert "agent crashed" in _call(GEMINI, Vendor(gem)).error


# ── 맡기지 못했을 때 ───────────────────────────────────────────────────
def test_a_refused_request_keeps_the_words_the_runner_reads():
    res = _call(OPENAI, Vendor(httpx.Response(401, text='{"error": {"message": "Incorrect API key"}}')))
    assert not res.ok and res.error.startswith("api 401: ") and is_auth_error(res.error)
    res = _call(GEMINI, Vendor(httpx.Response(429, text="Resource has been exhausted (quota)")))
    assert res.error.startswith("api 429: ") and is_quota_error(res.error)
    res = _call(OPENAI, Vendor(httpx.ConnectError("no route")))
    assert res.error.startswith("api connection failed: ")
    res = _call(OPENAI, Vendor(httpx.Response(200, text="<html>")))
    assert res.error.startswith("api response parse failed: ")
    res = _call(OPENAI, Vendor({"status": "queued"}))
    assert res.error == "api response parse failed: the job has no id"


# ── 묻는 동안 ──────────────────────────────────────────────────────────
def test_a_blip_while_polling_does_not_throw_the_job_away(_no_waiting):
    vendor = Vendor({"id": "resp_123", "status": "in_progress"},
                    [httpx.Response(502, text="bad gateway"), httpx.ConnectError("reset"), OPENAI_DONE])
    res = _call(OPENAI, vendor)
    assert res.ok and res.native["job"]["polls"] == 3
    assert not any(c.endswith("/cancel") for c in vendor.calls())


def test_losing_the_vendor_ends_the_job_and_says_stop(_no_waiting):
    vendor = Vendor({"id": "resp_123", "status": "in_progress"}, [httpx.Response(503, text="down")])
    res = _call(OPENAI, vendor)
    assert not res.ok and res.error.startswith("api 503: ")
    assert vendor.calls().count("GET /v1/responses/resp_123") == research_job.MAX_POLL_FAILURES
    assert vendor.calls()[-1] == "POST /v1/responses/resp_123/cancel"
    assert res.native["job"]["cancel_sent"] is True


def test_a_4xx_while_polling_does_not_wait_for_more(_no_waiting):
    vendor = Vendor({"id": "resp_123", "status": "in_progress"}, [httpx.Response(404, text="no such response")])
    res = _call(OPENAI, vendor)
    assert res.error.startswith("api 404: ") and vendor.calls().count("GET /v1/responses/resp_123") == 1
    slow = Vendor({"id": "resp_123", "status": "in_progress"}, [httpx.Response(429, text="slow down"), OPENAI_DONE])
    assert _call(OPENAI, slow).ok, "429 는 기다리면 풀린다 — 한 번 더 묻는다"


def test_progress_says_the_state_not_the_report(_no_waiting):
    seen: list = []
    vendor = Vendor({"id": "resp_123", "status": "queued"},
                    [{"id": "resp_123", "status": "in_progress"}, {"id": "resp_123", "status": "in_progress"}, OPENAI_DONE])
    assert _call(OPENAI, vendor, node={"id": "scout"}, progress=seen.append).ok
    assert [e["text"].split(" · ")[0] for e in seen] == ["queued", "in_progress"], "상태가 바뀔 때만 말한다"
    assert all(e["kind"] == "tool" and e["tool"] == "research" and e["node"] == "scout" for e in seen)


# ── 그만두기 ───────────────────────────────────────────────────────────
def test_running_out_of_time_tells_the_vendor_to_stop(_no_waiting):
    vendor = Vendor({"id": "v1_abc", "status": "in_progress"}, [{"id": "v1_abc", "status": "in_progress"}])
    res = _call(GEMINI, vendor, timeout=10.0)           # 다음에 물을 때(15초 뒤)는 이미 상한을 넘는다
    assert not res.ok and res.error == "timeout" and res.text == ""
    assert vendor.calls() == ["POST /v1beta/interactions", "POST /v1beta/interactions/v1_abc/cancel"]
    assert res.native == {"job": {"polls": 0, "id": "v1_abc", "cancel_sent": True}}
    assert _no_waiting == []


def test_no_limit_means_no_limit(_no_waiting):
    """`timeout_seconds: null` 은 끝날 때까지다 — 어댑터가 기본값을 되살리지 않는다."""
    vendor = Vendor({"id": "resp_123", "status": "in_progress"},
                    [{"id": "resp_123", "status": "in_progress"}] * 200 + [OPENAI_DONE])
    res = _call(OPENAI, vendor, timeout=None)
    assert res.ok and len(_no_waiting) == 201


def test_a_stopped_run_tells_the_vendor_to_stop(monkeypatch):
    vendor = Vendor({"id": "resp_123", "status": "in_progress"}, [{"id": "resp_123", "status": "in_progress"}])
    gate = asyncio.Event()

    async def _sleep(_seconds):
        gate.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(research_job, "_sleep", _sleep)

    async def go():
        adapter = ResearchJobAdapter(OPENAI, transport=httpx.MockTransport(vendor))
        task = asyncio.create_task(adapter.call("QUESTION", {"id": "n"}, WS, timeout=None))
        await asyncio.wait_for(gate.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert vendor.calls() == ["POST /v1/responses", "POST /v1/responses/resp_123/cancel"]


# ── 팀 안에서 ──────────────────────────────────────────────────────────
def test_a_team_node_runs_the_job_and_the_record_keeps_the_facts(tmp_path, monkeypatch):
    """러너를 지난다 — 조사 노드의 보고서가 다음 노드의 입력이 되고, 기록에 비용과 벤더가 보고한 사실이 남는다."""
    from backend.composite import resolve_agents
    from backend.executor.adapters.mock import MockAdapter

    import _m2_helpers
    from _m2_helpers import edge, make_runner, node, team

    # 출하 행의 두 모델은 2026-07-23 에 끝나 단가가 없다 - 이 시험이 재는 것은 단가가 있는 행의 비용 계산이라 그때의 단가를 준다
    priced = {"currency": "USD", "input_per_mtok": 2.0, "cached_input_per_mtok": 0.5, "output_per_mtok": 8.0}
    monkeypatch.setattr(_m2_helpers, "MODELS", [{**m, "pricing": priced} if m["id"] == "openai-deep-research" else m for m in _m2_helpers.MODELS])
    vendor = Vendor({"id": "resp_123", "status": "queued"}, [OPENAI_DONE])
    seen: list = []

    class Writer(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            seen.append(prompt)
            return await super().call(prompt, node_spec, ws, **kw)

    def factory(entry):
        if entry["id"] == "openai-deep-research":
            return ResearchJobAdapter({**entry, "api": {**entry["api"], "base_url": "https://example.invalid/v1"}},
                                      transport=httpx.MockTransport(vendor))
        return Writer(entry)

    struct = team([node("scout", model={"id": "openai-deep-research"}, timeout_seconds=1800), node("writer")],
                  [edge("scout", "writer", transfer={"mode": "relay", "payload": "full", "cap": 40000})], "writer")
    assert validate_structure(struct, registry_dir=REPO_ROOT / "registry").warnings == []
    out = asyncio.run(make_runner(resolve_agents(struct), tmp_path, factory=factory).run())
    assert out["status"] == "completed"
    rec = next(e for e in out["node_executions"] if e["node"] == "scout")
    assert rec["status"] == "ok" and rec["interface"] == "api"
    assert rec["output_raw"].endswith("Sources\n1. WHO report — https://who.int/x")
    assert rec["tokens"] == {"input": 5000, "output": 900, "total": 5900, "cached": 1200}
    # 단가표(o4-mini: 입력 $2 · 캐시 $0.5 · 출력 $8 / 1M) — 웹 검색 호출료는 여기 없다(횟수는 native 에 남는다)
    assert rec["cost_usd"] == pytest.approx((3800 * 2.0 + 1200 * 0.5 + 900 * 8.0) / 1e6)
    assert rec["native"]["web_searches"] == 2 and rec["native"]["job"]["id"] == "resp_123"
    assert "https://who.int/x" in seen[0], "다음 노드는 출처까지 받는다"


# ── 카탈로그와 검증기 ──────────────────────────────────────────────────
def _catalog() -> dict:
    rows = load_models()
    return {m["id"]: m for m in rows}


@pytest.mark.parametrize("model_id,fmt", [("gemini-deep-research", "gemini_interactions"),
                                          ("openai-deep-research", "openai_responses")])
def test_the_catalog_entries_build_this_adapter(model_id, fmt):
    entry = _catalog()[model_id]
    assert entry["api"]["format"] == fmt and entry["agentic"] is False and entry["supports_session"] is False
    assert adapter_target(entry).endswith("research_job:ResearchJobAdapter")
    assert isinstance(build_adapter(entry), ResearchJobAdapter)
    assert adapter_capabilities(entry) == {"prompt_channel": "http", "consumes_mcp": False, "enforces_permission": "n/a"}
    assert fanout_controls(entry) == ()
    if model_id == "openai-deep-research":        # 두 모델이 모두 끝난 행 - 목록이 비었고 기본 모델은 은퇴 표에 있다
        assert entry["submodels"] == [] and entry["retire_after"][entry["api"]["model"]] == "2026-07-23"
    else:
        assert entry["api"]["model"] in entry["submodels"]
    assert entry["api"]["min_timeout_seconds"] >= 600
    assert "실 호출로 재지 못했다" in entry["notes"], "재지 않은 것을 잰 것처럼 적지 않는다"


def test_the_chat_entries_are_not_touched():
    cat = _catalog()
    assert cat["gemini-api"]["api"]["format"] == cat["openai-api"]["api"]["format"] == "openai_compat"


def _team(node: dict) -> dict:
    return {"meta": {"id": "t", "name": "t", "status": "draft"},
            "graph": {"nodes": [{"id": "scout", "role_prompt": "조사하라", **node}], "final_output": "scout"},
            "policy": {}}


@pytest.mark.parametrize("node,warns", [
    ({"model": {"id": "gemini-deep-research"}}, False),                                  # 기본 상한 30분
    ({"model": {"id": "openai-deep-research"}, "timeout_seconds": 600}, True),
    ({"model": {"id": "openai-deep-research"}, "timeout_seconds": 1800}, False),
    ({"model": {"id": "gemini-deep-research"}, "timeout_seconds": None}, False),          # 상한 없음
    ({"model": {"id": "gemini-api"}}, False),                                             # 작업형이 아니다
])
def test_a_short_timeout_on_a_long_job_is_a_warning(node, warns):
    res = validate_structure(_team(node), registry_dir=REPO_ROOT / "registry")
    assert res.valid, res.errors
    said = [w for w in res.warnings if "long-running job" in w]
    assert bool(said) is warns, res.warnings
    if warns:
        assert "set 1800 or more (or null for no limit)" in said[0]
