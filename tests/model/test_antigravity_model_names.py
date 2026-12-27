"""Antigravity 의 모델 이름이 바뀌어도 단계가 돈다(D814).

agy 1.6.3 이 `Gemini 4 Hydrogen (High)` 를 `Gemini Hydrogen (High)` 로 바꿔 부르자, 옛 이름을 적어 둔 팀과 모델을 고르지 않은 격리 실행이 모두
`invalid model selection` 으로 멈췄다. ID(`gemini-4-hydrogen-high`)는 두 판에서 같다. 그래서 저장된 이름은 그대로 두고 CLI 에는 ID 를 보내며, 화면은
지금 이름을 보인다. 여기의 agy 는 실측한 목록만 다른 두 가짜다 - 진짜처럼 제가 아는 ID 와 이름만 받고 나머지는 실패로 끝낸다.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import model_catalog, single, storage
from backend.executor.adapters import antigravity_cli, cli_common
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter

from _models import load_models
from _paths import REPO_ROOT

FIX = REPO_ROOT / "tests" / "surface" / "fixtures" / "model_refresh"


def _listing(name: str) -> dict[str, str]:
    return dict(line.split("\t") for line in (FIX / name).read_text(encoding="utf-8").splitlines() if line.strip())


OLD_AGY, NEW_AGY = _listing("agy-models.txt"), _listing("agy-models-renamed.txt")      # {ID: 이름} - 1.5.21(2026-12-13), 1.6.3(2026-12-24)
RENAMED = [ident for ident, name in OLD_AGY.items() if NEW_AGY.get(ident, name) != name]
BOTH = [ident for ident in OLD_AGY if ident in NEW_AGY]


@pytest.fixture
def row():
    return next(m for m in storage.list_models() if m["id"] == "antigravity")


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """그 agy 에 단계 하나를 보내 (성공했는가, 그 agy 가 고른 모델의 ID, 실린 인자)를 받는다."""
    monkeypatch.setattr(antigravity_cli, "isolated_antigravity_home", lambda **_kw: tmp_path / "home")

    def send(row, agy: dict[str, str], submodel=None, effort=None, *, resume=None, mode="isolated"):
        said: dict = {"model": None}

        async def run_cli(args, **kw):
            said["args"] = args
            if "--model" in args:
                asked = args[args.index("--model") + 1]
                said["model"] = asked if asked in agy else {name: ident for ident, name in agy.items()}.get(asked)
                if said["model"] is None:
                    return cli_common.ProcResult(1, "", f'invalid model selection "{asked}"', 0.1)
            done = {"conversation_id": "c-1", "status": "SUCCESS", "response": "ok"}
            line = json.dumps({"event": "result", "result": done} if "stream-json" in args else done)
            if kw.get("on_line"):
                kw["on_line"](line)
            return cli_common.ProcResult(0, line, "", 0.1)

        monkeypatch.setattr(antigravity_cli, "run_cli", run_cli)
        node = {"id": "n", "memory": "session", "harness_mode": mode, "effort": effort, "model": {"id": "antigravity", "submodel": submodel},
                "_engine": {"resume": {"args": ["--conversation", "{session}"]}}}
        result = asyncio.run(AntigravityCLIAdapter(row).call("hi", node, tmp_path, resume_token=resume))
        return result.ok, said["model"], said["args"]

    return send


def test_google_changed_the_names_and_kept_the_ids():
    assert len(RENAMED) == 11 and {OLD_AGY[i] for i in RENAMED}.isdisjoint(NEW_AGY.values())
    assert (OLD_AGY["gemini-4-hydrogen-high"], NEW_AGY["gemini-4-hydrogen-high"]) == ("Gemini 4 Hydrogen (High)", "Gemini Hydrogen (High)")
    ids = next(m for m in load_models() if m["id"] == "antigravity")["submodel_ids"]
    assert {name: ids[name] for name in OLD_AGY.values()} == {name: ident for ident, name in OLD_AGY.items()}


@pytest.mark.parametrize("agy", [OLD_AGY, NEW_AGY], ids=["before the rename", "after the rename"])
def test_a_saved_name_runs_its_own_model_on_both_versions(row, ask, agy):
    """저장된 두 꼴 - 강도까지 든 이름 하나(옛 팀)와 모델 · 강도 두 칸(지금의 화면) - 이 모두 제 모델로 돈다."""
    for ident in BOTH:
        name = OLD_AGY[ident]
        assert ask(row, agy, name)[:2] == (True, ident), name
        assert ask(row, agy, *single.split_effort_suffix(name))[:2] == (True, ident), name


@pytest.mark.parametrize("agy", [OLD_AGY, NEW_AGY], ids=["before the rename", "after the rename"])
def test_a_name_read_off_todays_screen_runs_too(row, ask, agy):
    for ident in RENAMED:
        name = NEW_AGY[ident]
        assert ask(row, agy, name)[:2] == (True, ident), name
        assert ask(row, agy, *single.split_effort_suffix(name))[:2] == (True, ident), name


@pytest.mark.parametrize("agy", [OLD_AGY, NEW_AGY], ids=["before the rename", "after the rename"])
def test_a_step_that_chose_no_model_runs_the_default(row, ask, agy):
    assert ask(row, agy)[:2] == (True, "gemini-4-hydrogen-high")
    ok, _model, args = ask(row, agy, mode="inherit")
    assert ok and "--model" not in args                                  # 상속 모드는 고르지 않으면 사람의 설정이다


def test_an_unknown_name_is_sent_as_written_and_fails(row, ask):
    ok, model, args = ask(row, NEW_AGY, "Gemini 9 Unobtainium (High)")
    assert not ok and model is None and args[args.index("--model") + 1] == "Gemini 9 Unobtainium (High)"


def test_a_model_the_account_lost_stops_instead_of_becoming_another(ask):
    """새로 고침이 목록을 이 계정의 것으로 줄여도, 빠진 이름을 적어 둔 팀은 제 ID 로 나간다. 그 계정에 없는 모델이면 멈춘다."""
    raw = next(m for m in json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8")) if m["id"] == "antigravity")
    ids = next(m for m in load_models() if m["id"] == "antigravity")["submodel_ids"]
    listed = [name for name, ident in ids.items() if ident in NEW_AGY]
    row = single.split_submodel_efforts(model_catalog.project_row({**raw, "submodels": listed}))
    assert "Orchestrator (Argon)" not in row["submodels"]
    assert ask(row, OLD_AGY, "Orchestrator (Argon)")[:2] == (True, "gemini-pro-orchestrator-argon")
    assert ask(row, NEW_AGY, "Orchestrator (Argon)")[:2] == (False, None)


def test_a_continued_conversation_keeps_its_model(row, ask):
    talk = "0b6f5c1e-6d0b-4d53-9a52-0f7f7e0f0a11"
    ok, model, args = ask(row, NEW_AGY, "Gemini 4 Carbon (Low)", resume=talk)
    assert ok and model == "gemini-4-carbon-low" and args[args.index("--conversation") + 1] == talk


def test_the_strength_goes_out_once(row, ask):
    """이름에서 온 ID 는 강도를 품는다. 강도 없는 ID 를 손으로 적은 노드만 강도를 따로 보낸다."""
    assert "--effort" not in ask(row, NEW_AGY, "Gemini 4 Hydrogen", "low")[2]
    args = ask(row, {"gemini-4-hydrogen": "Gemini Hydrogen"}, "gemini-4-hydrogen", "low")[2]
    assert args[args.index("--model") + 1] == "gemini-4-hydrogen" and args[args.index("--effort") + 1] == "low"


def test_a_saved_name_wins_over_another_models_new_name(ask):
    """한 모델의 새 이름이 다른 모델의 저장된 이름과 같아져도, 저장된 이름은 제 모델이다."""
    entry = {"id": "antigravity", "command": "agy", "submodels": ["Pro (High)", "Pro 5 (High)"],
             "submodel_ids": {"Pro (High)": "pro-4-high", "Pro 5 (High)": "pro-5-high"}, "submodel_labels": {"Pro 5 (High)": "Pro (High)"}}
    agy = {"pro-4-high": "Pro 4 (High)", "pro-5-high": "Pro (High)"}
    assert ask(entry, agy, "Pro (High)")[:2] == (True, "pro-4-high") and ask(entry, agy, "Pro 5 (High)")[:2] == (True, "pro-5-high")


def test_a_newer_model_under_the_same_name_does_not_take_over_what_was_typed(ask):
    """새 모델이 있던 모델과 같은 이름으로 나와도, 그 이름을 손으로 적은 단계는 하던 모델로 돈다."""
    entry = {"id": "antigravity", "command": "agy", "submodels": ["Pro 4 (High)", "pro-5-high"],
             "submodel_ids": {"Pro 4 (High)": "pro-4-high", "pro-5-high": "pro-5-high"},
             "submodel_labels": {"Pro 4 (High)": "Pro (High)", "pro-5-high": "Pro (High)"}}
    agy = {"pro-4-high": "Pro (High)", "pro-5-high": "Pro (High)"}
    assert ask(entry, agy, "Pro (High)")[:2] == (True, "pro-4-high") and ask(entry, agy, "pro-5-high")[:2] == (True, "pro-5-high")


def test_the_screen_shows_todays_names_and_offers_helium(row):
    names = [row["submodel_labels"].get(name, name) for name in row["submodels"]]
    assert names[:4] == ["Gemini Neon", "Gemini Carbon", "Gemini Helium", "Gemini Hydrogen"] and len(set(names)) == len(names)
    assert row["submodel_efforts"]["Gemini Helium"] == ["low", "medium", "high", "xhigh"]
    ids, labels = row["submodel_ids"], row["submodel_labels"]
    assert {ident: labels.get(name, name) for name, ident in ids.items() if ident in NEW_AGY} == NEW_AGY


def test_strengths_that_disagree_on_a_new_name_leave_the_old_one():
    entry = {"id": "x", "submodels": ["A 1 (High)", "A 1 (Low)", "B 1 (High)"], "submodel_labels": {"A 1 (High)": "A (High)", "B 1 (High)": "B (High)"}}
    labels = single.split_submodel_efforts(entry)["submodel_labels"]
    assert "A 1" not in labels and labels["B 1"] == "B"
