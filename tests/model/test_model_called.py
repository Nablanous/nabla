"""사람이 부르는 모델 · 강도의 이름 → 목록의 값(`single.submodel_called` · `effort_called`). 가릴 수 없으면 정하지 않는다."""
from __future__ import annotations

import pytest

from backend.single import effort_called, submodel_called

CLAUDE = {"claude-opus-9-1": "Claude Opus 9.1", "claude-haiku-9": "Claude Haiku 9", "claude-opus-9": "Claude Opus 9"}      # 새것이 앞이다
CODEX = {"gpt-9.3-astra": "GPT-9.3 Astra", "gpt-9.3-codex": "GPT-9.3 Codex", "gpt-9.1-terra": "GPT-9.1 Terra"}
AGY = {name: name for name in ("Gemini 9 Carbon", "Gemini 9 Neon", "Gemini Helium", "Claude Opus 9.1", "Orchestrator (Carbon)")}


@pytest.mark.parametrize("known, said, found", [
    (CLAUDE, "claude-haiku-9", "claude-haiku-9"), (CLAUDE, "Haiku", "claude-haiku-9"), (CLAUDE, "Claude Haiku 9 (claude-haiku-9)", "claude-haiku-9"), (CLAUDE, "claude_haiku_9", "claude-haiku-9"),
    (CLAUDE, "opus", "claude-opus-9-1"), (CLAUDE, "Opus 9", "claude-opus-9"), (CLAUDE, "opus 9.1", "claude-opus-9-1"),
    (CODEX, "GPT-9.3 Astra", "gpt-9.3-astra"), (CODEX, "astra", "gpt-9.3-astra"), (CODEX, "9.1", "gpt-9.1-terra"),
    (AGY, "Carbon", "Gemini 9 Carbon"), (AGY, "gemini helium", "Gemini Helium"), (AGY, "opus", "Claude Opus 9.1")])
def test_a_model_is_found_by_what_people_call_it(known, said, found):
    assert submodel_called(said, list(known), known) == found


@pytest.mark.parametrize("known, said", [(CLAUDE, "Haiku 9.1"), (CLAUDE, "Opus 8"), (CLAUDE, "Sonnet"), (CLAUDE, "9.1 9"), (CODEX, "9.3"), (CODEX, "gpt"), (AGY, "Gemini"), (CLAUDE, ""), (CLAUDE, "·")])
def test_a_name_that_fits_none_or_several_is_left_open(known, said):
    assert submodel_called(said, list(known), known) is None


def test_an_effort_is_found_by_what_people_call_it():
    levels = ["low", "medium", "high", "xhigh", "max"]
    assert [effort_called(said, levels) for said in ("Low", "extra high", "Extra-High", "xhigh", "MAX", "ultra")] == ["low", "xhigh", "xhigh", "xhigh", "max", None]
    assert effort_called("max", levels[:3]) is None
