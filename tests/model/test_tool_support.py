"""모델이 도구를 쓸 줄 아는가(D799, `backend/tool_support.py`) — OpenRouter 의 목록이 적어 준 것과, 도구를 실은 요청을 거절한 모델의 기억."""
from __future__ import annotations

import json

import pytest

from backend import profile_sources, storage, tool_support

BASE = "https://openrouter.ai/api/v1"
ROW = {"context_length": 128000, "pricing": {"prompt": "0.000001", "completion": "0.000002"}}


@pytest.fixture(autouse=True)
def _fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(tool_support, "_refused", {})
    profile_sources.clear_runtime_state()


def _daily_list(*rows):
    """하루 한 번 받는 목록을 실제 길(받기 → 다듬기 → 파일)로 넣는다."""
    given = [{**ROW, "id": name, "name": name, **({"supported_parameters": params} if params is not None else {})} for name, params in rows]
    assert profile_sources.refresh_source("openrouter", force=True, fetcher=lambda _source: json.dumps({"data": given}))["refreshed"]


def test_the_daily_openrouter_list_says_which_models_take_tools():
    _daily_list(("maker/coder", ["max_tokens", "tools"]), ("maker/writer", ["max_tokens"]), ("maker/unsaid", None))
    asked = {name: tool_support.worth_trying("openrouter", BASE, name)
             for name in ("maker/coder", "maker/coder:nitro", "maker/writer", "maker/writer:free", "maker/unsaid", "maker/unlisted", "openrouter/auto")}
    assert asked == {"maker/coder": True, "maker/coder:nitro": True, "maker/writer": False, "maker/writer:free": False,
                     "maker/unsaid": True, "maker/unlisted": True, "openrouter/auto": True}


def test_without_a_list_or_with_another_company_a_model_is_tried():
    assert tool_support.worth_trying("openrouter", BASE, "maker/writer")
    _daily_list(("maker/writer", ["max_tokens"]), ("maker/other", []), ("maker/third", ["tools"]))
    assert tool_support.worth_trying("deepseek", "https://api.deepseek.com", "maker/writer")


def test_a_model_that_refused_tools_is_left_alone_for_a_while(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(tool_support.time, "monotonic", lambda: now[0])
    tool_support.refused(BASE, "maker/unlisted")
    assert not tool_support.worth_trying("openrouter", BASE, "maker/unlisted")
    assert tool_support.worth_trying("openrouter", BASE, "maker/another") and tool_support.worth_trying("ollama", "http://127.0.0.1:11434/v1", "maker/unlisted")
    now[0] += tool_support.REFUSED_FOR + 1
    assert tool_support.worth_trying("openrouter", BASE, "maker/unlisted")
