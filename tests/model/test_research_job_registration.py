"""작업형 조사 API(D134)를 **에이전트로 들이는 길** — 로스터 어휘·자격증명·프로브·설계 대화의 배정.

어댑터가 도는 것(`test_research_job_adapter.py`)과 별개로, 그 모델이 Nabla 의 다른 자리에서 보통 API 모델처럼 다뤄지면
두 가지가 깨진다. ① Del 이 그 모델로 에이전트를 만들 수 없다(런타임 낱말이 어휘에 없다). ② "한 번 불러 보는" 자리가
짧은 질문 하나로 몇 분짜리 과금 작업을 띄운다. 여기서 둘을 잠근다. 네트워크 0.
"""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from backend import credentials, harness_probe as hp, registry_api, roster, storage
from backend.executor.adapters import is_long_running
from backend.executor.adapters.research_job import FORMATS, ResearchJobAdapter

from _paths import REPO_ROOT
from _models import load_models
from backend.optional_modules import lazy
from _optional import has, needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
pa = lazy("backend.platform_agents")

# 이 형식의 출하 모델 둘은 2026-07-23 에 끝났다(`test_ended_model_row.py`) - 형식이 계속 도는지는 사람이 등록한 살아 있는 행으로 잰다
RESEARCH = {"id": "openai-research-next", "source": "user", "provider": "openai", "interface": "api", "available": True,
            "agentic": False, "supports_session": False,
            "api": {"format": "openai_responses", "base_url": "https://example.invalid/v1",
                    "api_key_env": "OPENAI_API_KEY", "model": "next-mini-research", "min_timeout_seconds": 1800},
            "submodels": ["next-mini-research", "next-research"], "strengths": ["recall"]}
GEMINI = {"id": "gemini-deep-research", "provider": "google", "interface": "api", "available": True,
          "agentic": False, "supports_session": False,
          "api": {"format": "gemini_interactions", "base_url": "https://example.invalid/v1beta",
                  "api_key_env": "GEMINI_API_KEY", "model": "deep-research-preview-04-2026", "target": "agent"},
          "submodels": ["deep-research-preview-04-2026"]}
CODEX = {"id": "codex", "provider": "openai", "interface": "cli", "command": "codex", "available": True,
         "cli_model": "gpt-5.6-terra", "submodels": ["gpt-5.6-terra"], "efforts": ["low", "high"]}


@pytest.fixture
def reg(tmp_path, monkeypatch):
    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    (rd / "models.json").write_text(json.dumps([CODEX, RESEARCH, GEMINI]), encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    return rd


# ── 로스터 어휘 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("entry", [RESEARCH, GEMINI], ids=lambda e: e["api"]["format"])
def test_a_research_model_becomes_an_agent_with_its_own_runtime(reg, entry):
    doc = roster.from_model_entry(entry)
    assert doc["runtime"] == entry["api"]["format"], "api.format 이 런타임을 고른다(S13 과 같은 규칙)"
    assert doc["engine"]["model_id"] == entry["id"] and doc["engine"]["model"] == entry["api"]["model"]
    assert doc["auth"] == {"api_key_env": entry["api"]["api_key_env"]}, "이름만 — 값은 manifest 에 없다"
    assert roster.validate_agent(doc) == []
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(doc, json.loads(roster.schema_path().read_text(encoding="utf-8")))
    assert credentials.store_for(doc["runtime"]) == credentials.STORE_NABLA
    roster.save_agent(doc)
    with pytest.raises(hp.ProbeError):
        hp.probe_agent(entry["id"])


def test_a_research_agent_without_a_model_needs_an_endpoint(reg):
    bad = {"id": "scout", "name": "Scout", "runtime": "openai_responses", "engine": {"model": "m"}, "source": "user"}
    assert any("runtime=openai_responses needs" in e for e in roster.validate_agent(bad))


def test_a_format_nobody_knows_is_still_an_openai_compat_agent():
    entry = dict(RESEARCH, api=dict(RESEARCH["api"], format="cohere"))
    assert roster.from_model_entry(entry)["runtime"] == "openai_compat"


def test_the_runtime_words_are_the_same_everywhere():
    """어휘가 사는 자리 다섯 — 로스터 · 스키마(와 Del 사본) · 자격증명 라우팅 · 어댑터의 형식 · 화면의 API 집합."""
    words = set(roster.HTTP_RUNTIMES)
    assert set(FORMATS) <= words
    del_copy = ("agents/del/schemas/document.schema.json",) if has("backend.del_assistant") else ()     # Del 의 사본 - 공개판에는 없다(D663)
    for path in ("backend/schema/agent.schema.json", *del_copy):
        enum = json.loads((REPO_ROOT / path).read_text(encoding="utf-8"))["properties"]["runtime"]["enum"]
        assert set(enum) == words | {"cli", "dsh"}, path
    assert {name for name in words if credentials.store_for(name) == credentials.STORE_NABLA} == words
    assert credentials.store_for("cli") is None
    js = (REPO_ROOT / "frontend" / "src" / "lib" / "nodeFamily.js").read_text(encoding="utf-8")
    found = re.search(r"API_RUNTIMES = new Set\(\[([^\]]*)\]\)", js)
    assert found and set(re.findall(r"'([a-z_]+)'", found.group(1))) == words


# ── Del 의 제안 ────────────────────────────────────────────────────────
def _proposal(runtime: str) -> dict:
    return {"kind": "agent", "instructions": "주제를 받아 1차 출처를 조사하고 출처와 미확인 사항을 구분해 보고하라.",
            "document": {"id": "deep-scout", "name": "Deep Scout", "runtime": runtime,
                         "engine": {"model_id": "openai-research-next", "submodel": "next-research"},
                         "harness": {}}}


@needs("backend.platform_agents")
def test_del_can_propose_an_agent_on_a_research_model(reg):
    result = pa.validate_proposal("del", _proposal("openai_responses"))
    assert result["valid"], result["errors"]
    assert result["document"]["runtime"] == "openai_responses"


@needs("backend.platform_agents")
def test_del_is_told_the_runtime_word_when_it_guesses(reg):
    result = pa.validate_proposal("del", _proposal("openai_compat"))
    assert not result["valid"]
    assert "Agent runtime must match the registered model: openai_responses" in result["errors"]


@needs("backend.platform_agents")
def test_a_research_agent_cannot_take_mcp_tools(reg):
    (reg / "mcp.json").write_text(json.dumps({"servers": [{"id": "fusion", "command": "x", "args": []}]}),
                                  encoding="utf-8")
    payload = _proposal("openai_responses")
    payload["document"]["harness"]["mcp"] = ["fusion"]
    assert "This agent runtime does not support registered MCP tools" in pa.validate_proposal("del", payload)["errors"]


# ── 한 번 불러 보는 자리 ────────────────────────────────────────────────
def test_the_adapter_says_it_is_a_long_job():
    catalog = load_models()
    long = {m["id"] for m in catalog if is_long_running(m)}
    assert long == {"gemini-deep-research", "openai-deep-research"}
    assert is_long_running({"interface": "api", "api": {"format": "cohere"}}) is False


def test_the_connection_test_does_not_start_a_job(monkeypatch):
    started = []

    async def call(self, *args, **kwargs):
        started.append(args)
        raise AssertionError("a connection test must not create a research job")

    monkeypatch.setattr(ResearchJobAdapter, "call", call)
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    out = asyncio.run(registry_api.probe_model({k: v for k, v in RESEARCH.items() if k != "available"}))
    assert out["ok"] is False and out["stage"] == "adapter"
    assert "billed job" in out["error"]
    assert started == []


# ── 설계 대화의 배정 ───────────────────────────────────────────────────
def _agents(*pairs):
    return [{"id": aid, "name": aid.title(), "runtime": runtime, "engine": {"model_id": mid},
             "surface": "headless", "last_probe": {"seconds": seconds, "ok": True}}
            for aid, runtime, mid, seconds in pairs]


def _context(models, agents):
    return pa.build_context("del", models=models, agents=agents, benchmarks=[], servers=[], usage_snapshot={})


@needs("backend.platform_agents")
def test_adaptive_routing_skips_a_research_job_even_when_it_scores_higher(reg):
    # 조사 에이전트는 방금 잰 1초, CLI 는 600초 — 점수만 보면 조사 에이전트가 이긴다
    ctx = _context([CODEX, RESEARCH], _agents(("scout", "openai_responses", "openai-research-next", 1),
                                              ("codex", "cli", "codex", 600)))
    rows = {row["agent_id"]: row for row in ctx["candidates"]}
    assert rows["scout"]["long_running"] is True and rows["codex"]["long_running"] is False
    assert rows["scout"]["score"] > rows["codex"]["score"]
    assert rows["scout"]["runtime"] == "openai_responses" and rows["scout"]["supports_mcp"] is False
    answer = pa.resolve_chat("del", context=ctx, pin={})
    assert answer["agent_id"] == "codex" and answer["routing"]["mode"] == "adaptive"


@needs("backend.platform_agents")
def test_adaptive_routing_refuses_rather_than_start_a_job(reg):
    ctx = _context([RESEARCH], _agents(("scout", "openai_responses", "openai-research-next", 1)))
    with pytest.raises(ValueError, match="No connected headless agent"):
        pa.resolve_chat("del", context=ctx, pin={})


@needs("backend.platform_agents")
def test_a_person_can_still_choose_the_research_agent(reg):
    ctx = _context([CODEX, RESEARCH], _agents(("scout", "openai_responses", "openai-research-next", 1),
                                              ("codex", "cli", "codex", 10)))
    explicit = pa.resolve_chat("del", context=ctx, pin={}, model={"id": "openai-research-next"})
    assert explicit["agent_id"] == "scout" and explicit["routing"]["mode"] == "explicit"
    pinned = pa.resolve_chat("del", context=ctx,
                             pin={"agent_id": "scout", "model_id": None, "submodel": None, "effort": None})
    assert pinned["agent_id"] == "scout" and pinned["routing"]["mode"] == "pinned"
