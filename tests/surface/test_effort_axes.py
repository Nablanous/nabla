"""effort 를 '모델과 별개 축'으로 다루는 계약.

- **agy(antigravity)**: 표시명에 강도가 박혀 있다(`Gemini 3.6 Flash (High)`). 그대로 두면
  강도를 바꾸려고 '다른 모델'을 골라야 해서 조작법이 다른 모델과 갈린다. 카탈로그는
  (모델 × effort) 두 축으로 노출하고, 어댑터가 다시 합쳐 `--model` 로 넘겨야 한다.
- **주변 환경**: 그 셸의 강도 · 모델 환경변수가 노드가 고른 값을 뒤집지 못한다.

(옛 기법 빌더의 참가자별 effort 시험은 빌더와 함께 지웠다 — 노드의 effort 는 노드 칸 그대로 간다.)
"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend import single, storage
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter

from _paths import REPO_ROOT


ROOT = REPO_ROOT


# ── 표시명 ↔ (모델, 강도) ────────────────────────────────────────────
@pytest.mark.parametrize("name, base, eff", [
    ("Gemini 3.6 Flash (High)", "Gemini 3.6 Flash", "high"),
    ("Gemini 3.1 Pro (Low)", "Gemini 3.1 Pro", "low"),
    ("GPT-OSS 120B (Medium)", "GPT-OSS 120B", "medium"),
    # 강도가 아닌 접미는 모델 이름의 일부다 — 쪼개면 없는 강도가 생긴다
    ("Claude Sonnet 4.6 (Thinking)", "Claude Sonnet 4.6 (Thinking)", None),
    ("gpt-5.6-sol", "gpt-5.6-sol", None),
])
def test_split_effort_suffix(name, base, eff):
    assert single.split_effort_suffix(name) == (base, eff)


def test_split_leaves_normal_entries_untouched():
    entry = {"id": "codex", "submodels": ["gpt-5.5", "gpt-5.4"], "cli_model": "gpt-5.5"}
    assert single.split_submodel_efforts(entry) is entry


def test_catalog_exposes_agy_as_two_axes():
    m = next(x for x in storage.list_models() if x["id"] == "antigravity")
    # 모델 축: 강도 접미가 사라진 base 만
    assert "Gemini 3.6 Flash" in m["submodels"]
    assert not any("(High)" in s for s in m["submodels"])
    # 강도 축: base 마다 실제 제공되는 값만
    assert m["submodel_efforts"]["Gemini 3.6 Flash"] == ["low", "medium", "high"]
    assert m["submodel_efforts"]["Gemini 3.1 Pro"] == ["low", "high"]   # medium 없음
    # 2026-12-13 에 은퇴로 옮긴 세 이름은 두 축 어디에도 없고, 은퇴 표에만 표시명 그대로 남는다
    assert not {"Claude Sonnet 4.6 (Thinking)", "Claude Opus 4.6 (Thinking)", "GPT-OSS 120B"} & (set(m["submodels"]) | set(m["submodel_efforts"]))
    assert {"Claude Sonnet 4.6 (Thinking)", "Claude Opus 4.6 (Thinking)", "GPT-OSS 120B (Medium)"} <= set(m["retire_after"])
    # 2026-10-19 에 더한 계열(`agy models` 가 High · Medium · Low 로 낸다)도 같은 두 축
    for base in ("Gemini 4 Argon", "Gemini 3.8 Flash", "Claude Opus 5.5", "Claude Sonnet 5.5"):
        assert base in m["submodels"] and m["submodel_efforts"][base] == ["low", "medium", "high"], base
    # 기본 모델도 base 로 — Gemini 4 Hydrogen (High/XHigh/Medium/Low)
    assert m["cli_model"] == "Gemini 4 Hydrogen"
    assert single.supported_efforts(m, "Gemini 4 Hydrogen") == ["low", "medium", "high", "xhigh"]
    assert single.supported_efforts(m, "Gemini 3.8 Flash") == ["low", "medium", "high"]


# ── 어댑터가 다시 합쳐 넘기는가 ──────────────────────────────────────
@pytest.mark.parametrize("submodel, effort, expect", [
    ("Gemini 4 Hydrogen", None, "Gemini 4 Hydrogen (High)"),
    ("Gemini 4 Hydrogen", "xhigh", "Gemini 4 Hydrogen (XHigh)"),
    ("Gemini 3.6 Flash", "low", "Gemini 3.6 Flash (Low)"),
    ("Gemini 3.6 Flash", "medium", "Gemini 3.6 Flash (Medium)"),
    ("Gemini 3.6 Flash", None, "Gemini 3.6 Flash (High)"),        # 강도 미지정 = 첫 변종
    ("Gemini 3.8 Flash", None, "Gemini 3.8 Flash (High)"),        # 새 기본 — --model 로 나가는 표시명
    ("Gemini 4 Argon", "low", "Gemini 4 Argon (Low)"),
    ("Claude Opus 5.5", None, "Claude Opus 5.5 (High)"),
    ("Claude Sonnet 5.5", "medium", "Claude Sonnet 5.5 (Medium)"),
    ("Gemini 3.1 Pro", "low", "Gemini 3.1 Pro (Low)"),
    ("Gemini 3.1 Pro", "medium", "Gemini 3.1 Pro (High)"),        # 미지원 강도 → 폴백(미실행 방지)
    ("Claude Opus 4.6 (Thinking)", None, "Claude Opus 4.6 (Thinking)"),
    ("Gemini 3.5 Flash (Medium)", None, "Gemini 3.5 Flash (Medium)"),  # 예전 구조 JSON 하위호환
])
def test_adapter_rebuilds_display_name(submodel, effort, expect):
    m = next(x for x in storage.list_models() if x["id"] == "antigravity")
    assert AntigravityCLIAdapter(m)._display_name(submodel, effort) == expect


@pytest.mark.parametrize("variants, expect", [
    ([], None),
    (["X (Medium)", "X (High)", "X (Low)"], "X (High)"),                  # 차례는 목록이 아니라 High → Medium → Low → XHigh 다
    (["X (Low)", "X (Medium)", "X (XHigh)"], "X (Medium)"),
    (["X (XHigh)", "X (Low)"], "X (Low)"),
    (["X (XHigh)"], "X (XHigh)"),
    (["X (Low)", "X"], "X"),                                              # 강도 접미가 없는 이름이 있으면 그 이름 그대로
    (["X (Thinking)", "X (Preview)"], "X (Thinking)"),                    # 아는 강도가 하나도 없으면 목록의 첫 이름
])
def test_the_default_variant_follows_a_fixed_order_not_the_list(variants, expect):
    assert single.default_variant("X", variants) == expect


def test_a_run_without_an_effort_keeps_its_model_when_the_list_is_refreshed():
    """강도를 적지 않은 실행의 기본 변종이 목록 순서에 좌우되지 않는다(2026-12-13 감사 P2). '모델 새로 고침'은 `agy models` 가 낸 차례대로 목록을
    고정하는데 그 차례는 계열마다 다르다(Carbon 은 Medium, Claude 둘은 Low 가 먼저) — 새로 고친 뒤에도 강도 없는 노드는 전과 같은 표시명으로 나간다.
    강도를 고른 노드는 어느 차례에서나 그 강도의 변종이다."""
    from _models import load_models
    from backend import model_refresh

    raw = next(row for row in load_models() if row["id"] == "antigravity")
    listed = model_refresh.parse_lines(
        (ROOT / "tests" / "surface" / "fixtures" / "model_refresh" / "agy-models.txt").read_text(encoding="utf-8"), "tsv:2")
    shipped, refreshed = single.split_submodel_efforts(raw), single.split_submodel_efforts({**raw, "submodels": listed})
    before, after = AntigravityCLIAdapter(shipped), AntigravityCLIAdapter(refreshed)
    # 벤더가 낸 차례에서는 첫 변종이 달라진다 — 옛 규칙(첫 변종)이면 이 셋이 다른 강도로 돌았다
    firsts = {base: names[0] for base, names in refreshed["submodel_variants"].items()}
    assert firsts["Gemini 4 Carbon"] == "Gemini 4 Carbon (Medium)" and shipped["submodel_variants"]["Gemini 4 Carbon"][0] == "Gemini 4 Carbon (High)"
    assert firsts["Claude Opus 5.5"] == "Claude Opus 5.5 (Low)" and firsts["Claude Sonnet 5.5"] == "Claude Sonnet 5.5 (Low)"
    shared = [base for base in refreshed["submodel_variants"] if base in shipped["submodel_variants"]]
    assert {"Gemini 4 Neon", "Gemini 4 Carbon", "Gemini 4 Hydrogen", "Claude Opus 5.5", "Claude Sonnet 5.5"} <= set(shared)
    for base in shared:
        efforts = refreshed["submodel_efforts"].get(base) or []
        usual = f"{base} (High)" if "high" in efforts else base              # 강도가 없는 이름(Orchestrator 셋)은 그 이름 그대로
        assert after._display_name(base, None) == before._display_name(base, None) == usual, base
        for effort in efforts:
            assert after._display_name(base, effort) == before._display_name(base, effort), (base, effort)
            assert single.split_effort_suffix(after._display_name(base, effort)) == (base, effort), (base, effort)
        # 그 base 에 없는 강도도 같은 변종으로 떨어진다
        assert after._display_name(base, "nope") == before._display_name(base, "nope") == usual, base


def test_adapter_passes_model_flag(monkeypatch, tmp_path):
    """실제로 `--model <ID>` 인자로 나가는지 — 인자 캡처(실호출 없음). 이름은 벤더가 바꾸고 ID 는 그대로다(D814)."""
    import asyncio

    from backend.executor.adapters import antigravity_cli, cli_common

    cap = {}

    async def fake_run_cli(args, **kw):
        cap["args"] = args
        return cli_common.ProcResult(0, "답", "", 0.01)

    monkeypatch.setattr(antigravity_cli, "run_cli", fake_run_cli)
    m = next(x for x in storage.list_models() if x["id"] == "antigravity")
    a = AntigravityCLIAdapter(m)
    # 3.6 = 카탈로그 기본(`cli_model`)의 계열 — `Refresh models`(S10)가 목록을 갈아 끼워도 기본이 빠진 목록은 안 쓰므로
    # 이 이름은 남는다. 3.5 는 2026-09-08 의 실측 `agy models` 에서 사라져 CI 를 깼다(실기계 목록에 기대는 이름은 기본뿐).
    node = {"id": "n", "model": {"id": "antigravity", "submodel": "Gemini 3.6 Flash"},
            "effort": "low"}
    asyncio.run(a.call("hi", node, tmp_path))
    args = cap["args"]
    assert args[args.index("--model") + 1] == "gemini-3.6-flash-low" and "--effort" not in args


# ── 주변 환경이 선택을 뒤집지 못한다 ────────────────────────────────
def test_ambient_env_cannot_override_model_or_effort(monkeypatch, tmp_path):
    """Claude Code 세션 안에서 nabla 를 돌려도 노드 설정이 이긴다 — 그 셸의 `CLAUDE_CODE_EFFORT_LEVEL` 은 `--effort` 보다
    세다(2026-09-29 실측, claude 2.1.284 · claude-sonnet-5). `CLAUDE_EFFORT` 는 재지 않은 예방이다.

    실행 모델·강도는 구조가 정한다. 주변 환경이 조용히 뒤집으면 사용자가 고른 값과
    실제 과금이 갈린다.
    """
    import asyncio

    from backend.executor.adapters import claude_cli, cli_common, kimi_cli

    ambient = ("CLAUDE_EFFORT", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_MODEL", "KIMI_MODEL", "KIMI_MODEL_THINKING_EFFORT")
    for k in ambient:
        monkeypatch.setenv(k, "오염값")
    names = set(cli_common.clean_env())
    assert not names & set(ambient)

    cap = {}

    async def fake(args, **kw):
        cap["args"], cap["env"] = list(args), kw.get("env") or {}
        return cli_common.ProcResult(0, "{}", "", 0.01)

    # effort 미지정 노드 → 어떤 경로로도 강도가 새면 안 된다
    monkeypatch.setattr(claude_cli, "run_cli", fake)
    m = next(x for x in storage.list_models() if x["id"] == "claude-code")
    asyncio.run(claude_cli.ClaudeCLIAdapter(m).call(
        "t", {"id": "n", "model": {"id": "claude-code"}}, tmp_path, timeout=5))
    assert "--effort" not in cap["args"]
    assert not set(cap["env"]) & {"CLAUDE_EFFORT", "CLAUDE_CODE_EFFORT_LEVEL"}

    # 어댑터가 스스로 넣는 값은 살아남아야 한다(clean_env 뒤에 설정하므로)
    monkeypatch.setattr(kimi_cli, "run_cli", fake)
    mk = next(x for x in storage.list_models() if x["id"] == "kimi")
    asyncio.run(kimi_cli.KimiCLIAdapter(mk).call(
        "t", {"id": "n", "model": {"id": "kimi", "submodel": "kimi-code/k3"}, "effort": "max"},
        tmp_path, timeout=5))
    assert cap["env"].get("KIMI_MODEL_THINKING_EFFORT") == "max"
