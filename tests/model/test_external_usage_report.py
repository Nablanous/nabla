"""외부 에이전트의 사용량 보고서(`cli.usage_file_args`) — 답을 글로만 내는 에이전트의 토큰·비용·세션 id (D130).

hermes 의 `-z` 는 stdout 에 답만 낸다. 그래서 hermes 노드의 토큰은 통째로 미상이었다. `--usage-file` 이 쓰는 보고서의
모양은 2026-09-28 에 이 기계에서 받은 것이다(0.20.2). 실 서브프로세스는 안 띄운다 — 가짜 `run_cli` 가 보고서를 쓴다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.executor.adapters import external_cli
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.external_cli import ExternalCLIAdapter, preview_command, usage_report

from _models import load_models

HERMES = {"id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes", "cli_model": "m",
          "cli": {"args": ["--profile", "personal", "-z", "{prompt}"], "model_args": ["-m", "{model}"],
                  "output": "text", "usage_file_args": ["--usage-file", "{usage_file}"]}}
# 캐시를 처음 쓴 호출 — 비용을 모른다고 말한 보고서
COLD = {"estimated_cost_usd": 0.0, "cost_status": "unknown", "cost_source": "none", "input_tokens": 4,
        "output_tokens": 5, "cache_read_tokens": 0, "cache_write_tokens": 53529, "reasoning_tokens": 0,
        "total_tokens": 53538, "api_calls": 1, "model": "claude-opus-5-5", "provider": "anthropic",
        "session_id": "20260928_142011_460d2a", "completed": True, "failed": False, "service_tier": None}
PRICED = {**COLD, "estimated_cost_usd": 0.16679025, "cost_status": "estimated", "input_tokens": 3,
          "output_tokens": 6, "cache_write_tokens": 44451, "total_tokens": 44460,
          "session_id": "20260928_142220_f5b057"}


def _call(monkeypatch, tmp_path, entry, *, report=None, stdout="PONG", rc=0, **kw):
    cap: dict = {}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"] = list(args)
        if "--usage-file" in args:
            cap["usage_path"] = Path(args[args.index("--usage-file") + 1])
            if report is not None:
                cap["usage_path"].write_text(json.dumps(report) if isinstance(report, dict) else report,
                                             encoding="utf-8")
        return ProcResult(rc, stdout, "boom" if rc else "", 0.1, False)

    monkeypatch.setattr(external_cli, "run_cli", _run)
    cap["result"] = asyncio.run(ExternalCLIAdapter(entry).call("p", {"id": "n"}, tmp_path, **kw))
    return cap


def test_the_report_gives_tokens_cost_and_session(monkeypatch, tmp_path):
    cap = _call(monkeypatch, tmp_path, HERMES, report=PRICED)
    res = cap["result"]
    assert res.ok and res.text == "PONG"
    # 입력은 캐시를 더한 총 입력이다 — `input_tokens` 3 만 보면 44,451 을 안 센다
    assert res.tokens == {"input": 3 + 44451, "output": 6, "cached": 44451, "total": 44460, "requests": 1}
    assert res.tokens_estimated is False and res.cost_usd == pytest.approx(0.16679025)
    assert res.session_token == "20260928_142220_f5b057"


def test_an_unknown_cost_is_not_zero(monkeypatch, tmp_path):
    res = _call(monkeypatch, tmp_path, HERMES, report=COLD)["result"]
    assert res.cost_usd is None and res.tokens["input"] == 4 + 53529


def test_the_report_file_lives_outside_the_workspace_and_is_removed(monkeypatch, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    cap = _call(monkeypatch, ws, HERMES, report=PRICED)
    assert ws not in cap["usage_path"].parents and not cap["usage_path"].exists()
    assert list(ws.iterdir()) == []


def test_a_failed_run_still_counts_what_it_spent(monkeypatch, tmp_path):
    res = _call(monkeypatch, tmp_path, HERMES, report={**PRICED, "completed": False, "failed": True},
                stdout="", rc=1)["result"]
    assert not res.ok and res.tokens["total"] == 44460 and res.cost_usd == pytest.approx(0.16679025)


@pytest.mark.parametrize("report", [None, "not json", "[]", "{}"])
def test_a_missing_or_broken_report_changes_nothing(monkeypatch, tmp_path, report):
    res = _call(monkeypatch, tmp_path, HERMES, report=report)["result"]
    assert res.ok and res.text == "PONG" and res.tokens_estimated is True and res.cost_usd is None


def test_an_agent_without_the_declaration_gets_no_flag(monkeypatch, tmp_path):
    plain = {**HERMES, "cli": {k: v for k, v in HERMES["cli"].items() if k != "usage_file_args"}}
    cap = _call(monkeypatch, tmp_path, plain)
    assert "--usage-file" not in cap["args"] and cap["result"].tokens_estimated is True


def test_the_json_output_path_keeps_its_own_usage(monkeypatch, tmp_path):
    """stdout 의 JSON 이 토큰을 말하면 그것이 이긴다 — 보고서는 빈 자리만 채운다."""
    entry = {**HERMES, "cli": {**HERMES["cli"], "output": "json", "text_path": "text", "usage_path": "usage"}}
    stdout = json.dumps({"text": "hi", "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}})
    res = _call(monkeypatch, tmp_path, entry, report=PRICED, stdout=stdout)["result"]
    assert res.tokens == {"input": 10, "output": 2, "total": 12}
    assert res.cost_usd == pytest.approx(0.16679025) and res.session_token == "20260928_142220_f5b057"


def test_usage_report_reads_a_path_or_nothing(tmp_path):
    assert usage_report(None) is None and usage_report(tmp_path / "missing.json") is None
    p = tmp_path / "u.json"
    p.write_text(json.dumps({"output_tokens": 3}), encoding="utf-8")
    assert usage_report(p) == {"tokens": {"input": 0, "output": 3, "cached": 0, "total": 3},
                               "cost_usd": None, "session": None}


def test_the_preview_shows_the_flag():
    assert preview_command(HERMES).endswith("--usage-file '<usage file>'")


def test_the_catalog_declares_it_for_hermes():
    rows = load_models()
    hermes = next(m for m in rows if m["id"] == "hermes")
    assert hermes["cli"]["usage_file_args"] == ["--usage-file", "{usage_file}"]
