"""Grok 의 실행과 그 자식이 플랜 밖의 모델로 청구되지 않게 하는 것(D320 · D862).

Grok Build 의 플랜은 자기 회사의 모델만 낸다. 다른 회사의 모델은 첫 요청부터 따로 청구된다. 그래서 문이 둘이다 - 시작하기 전에 돈의 문이 이 호출의 모델을 보고, 도는 동안에는 그 실행의
설정(`GROK_CONFIG`)이 자식과 곁일이 부를 수 있는 이름을 좁힌다. 값은 2026-12-25 에 실제 실행 파일 셋(1.0.13 · 1.0.116 · 2.0.25)과 가짜 모델로 쟀다.
"""
from __future__ import annotations

import asyncio
import json
from fnmatch import fnmatchcase

import pytest

from backend import model_catalog, spend_api, spend_gate
from backend.executor.adapters import acp_cli, external_cli, grok_settings
from backend.executor.adapters.cli_common import ProcResult
from _grok_cli import ACP, MODES, home, run, ws  # noqa: F401 - `home` 과 `ws` 는 픽스처다
from _models import load_models

ROW = next(m for m in load_models() if m["id"] == "grok-cli")
CLAUDE = "claude-opus-5-6"
PLAN = ["grok-4.7", "grok-4.7-build-fast", "composer-2.5", "auto", "default"]
OTHERS = [CLAUDE, "gpt-6-2-sol", "gemini-4-argon", "anthropic/claude-5", "auto-smart", "aut", "a", "g", "grok", "groq-1", "compose", "composer", "defaults", "Grok-4.7", "[x]", "한글"]


def person(home, text: str) -> None:
    (home / ".grok" / "config.toml").write_text(text, encoding="utf-8")


def models(env: dict) -> dict:
    return json.loads(env["GROK_CONFIG"])["models"]


def allowed(env: dict, *names: str) -> list[str]:
    """이 실행에서 부를 수 있는 이름들 - CLI 의 glob(`*` 는 `/` 도 넘고 `[!…]` 를 받는다)과 같은 뜻으로 맞대 본다."""
    return [name for name in names if not any(fnmatchcase(name, glob) for glob in models(env)["disabled_models"])]


# ── 도는 동안: 자식과 곁일 ─────────────────────────────────────────────
@pytest.mark.parametrize("mode", MODES)
def test_a_run_and_its_children_can_only_ask_for_plan_models(home, ws, monkeypatch, mode):
    """세 판 모두 자식(`spawn_subagent` · `Task` · 워크플로)이 다른 회사의 모델로 요청을 보냈다."""
    seen: dict = {}

    async def open_(argv, *, cwd, env, **_kw):
        seen.update(env)
        raise acp_cli.acp.AcpStartError("stop here")

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", open_)
    asyncio.run(acp_cli.AcpCLIAdapter(ACP).call("p", {"id": "n", "harness_mode": mode}, ws, permission="full"))
    for env in (run(monkeypatch, ws, {"harness_mode": mode})["env"], seen):
        assert allowed(env, *PLAN, *OTHERS) == PLAN
    # 돈의 문이 연 모델은 그 실행에서도 돈다 - 그 하나만이다
    env = run(monkeypatch, ws, {"harness_mode": mode, "model": {"submodel": CLAUDE}})["env"]
    assert allowed(env, *PLAN, *OTHERS) == [*PLAN, CLAUDE]


def test_a_name_with_glob_letters_is_read_as_a_name():
    globs = grok_settings.models_except(["a*"], ["b[c]", "b"])
    names = ["a*1", "a*", "b", "b[c]", "ab", "a", "bc", "b[", "b[c]d", ""]
    assert [name for name in names if not any(fnmatchcase(name, glob) for glob in globs)] == ["a*1", "a*", "b", "b[c]", ""]


def test_the_person_s_own_default_and_its_real_name_stay_open(home, ws, monkeypatch):
    """사람이 지은 이름은 서버에 보내는 이름과 다를 수 있고 CLI 는 둘 다 맞대 본다 - 하나만 열면 상속 노드가 시작하지 못했다(실측)."""
    person(home, f'[models]\ndefault = "mine"\n[model.mine]\nmodel = "{CLAUDE}"\n')
    env = run(monkeypatch, ws, {"harness_mode": "inherit"})["env"]
    assert allowed(env, "mine", CLAUDE, "gpt-6-2-sol", "grok-4.7") == ["mine", CLAUDE, "grok-4.7"]
    env = run(monkeypatch, ws, {"harness_mode": "inherit", "model": {"submodel": "grok-4.7"}})["env"]
    assert allowed(env, "mine", CLAUDE, "grok-4.7") == ["grok-4.7"]


@pytest.mark.parametrize("shell", [None, {"GROK_CONFIG": '{"models": {"temperature": 1}, "ui": {"theme": "dark"}}'}])
def test_a_model_the_person_turned_off_stays_off(home, ws, monkeypatch, shell):
    """이 설정의 목록은 덮어쓰면 갈아 끼워진다 - 사람의 목록을 우리 목록에 함께 적어야 남는다."""
    person(home, '[models]\ndisabled_models = ["composer-*"]\n')
    for name, value in (shell or {}).items():
        monkeypatch.setenv(name, value)
    env = run(monkeypatch, ws, {"harness_mode": "inherit"})["env"]
    assert allowed(env, *PLAN) == [name for name in PLAN if name != "composer-2.5"]
    if shell:                                                                       # 나머지 덮어쓰기는 상속 모드의 것 그대로다
        got = json.loads(env["GROK_CONFIG"])
        assert got["ui"] == {"theme": "dark"} and got["models"]["temperature"] == 1


def test_an_overlay_file_is_read_when_ours_takes_its_place(home, ws, monkeypatch, tmp_path):
    """`GROK_CONFIG` 가 있으면 CLI 는 `GROK_CONFIG_PATH` 를 읽지 않는다 - 우리가 앞의 것을 쓰므로 뒤의 것을 옮겨 적는다."""
    overlay = tmp_path / "overlay.toml"
    overlay.write_text('[ui]\ntheme = "light"\n', encoding="utf-8")
    monkeypatch.setenv("GROK_CONFIG_PATH", str(overlay))
    assert json.loads(run(monkeypatch, ws, {"harness_mode": "inherit"})["env"]["GROK_CONFIG"])["ui"] == {"theme": "light"}
    overlay.write_text("[ui", encoding="utf-8")                                     # CLI 도 못 읽는 것은 버린다
    assert set(json.loads(run(monkeypatch, ws, {"harness_mode": "inherit"})["env"]["GROK_CONFIG"])) == {"models"}


@pytest.mark.parametrize("mode", MODES)
def test_a_title_or_search_model_outside_the_plan_is_unset(home, ws, monkeypatch, mode):
    """제목 · 검색 · 그림 설명에 정해 둔 모델은 목록에서 빼도 그 이름 그대로 불렸다(1.0.13 · 1.0.116). 빈 글은 "정하지 않음" 이라 CLI 의 기본으로 돌아간다."""
    person(home, '[models]\nsession_summary = "gpt-6-2-sol"\nweb_search = "grok-4.6"\n')
    monkeypatch.setenv("GROK_IMAGE_DESCRIPTION_MODEL", CLAUDE)
    env = run(monkeypatch, ws, {"harness_mode": mode})["env"]
    assert models(env)["session_summary"] == "" and "web_search" not in models(env)
    assert "GROK_IMAGE_DESCRIPTION_MODEL" not in env


def test_a_row_the_person_built_runs_inside_the_same_fence(home, ws, monkeypatch):
    seen: dict = {}

    async def run_cli(args, *, cwd, env, **_kw):
        seen.clear()
        seen.update(env)
        return ProcResult(0, "x", "", 0.1, False)

    monkeypatch.setattr(external_cli, "run_cli", run_cli)

    def call(row):
        assert asyncio.run(external_cli.ExternalCLIAdapter(row).call("p", {"id": "n"}, ws)).ok
        return dict(seen)

    assert allowed(call(studio()), *PLAN, *OTHERS) == PLAN
    assert allowed(call(studio("-m", CLAUDE)), CLAUDE, "gpt-6-2-sol") == [CLAUDE]
    assert "GROK_CONFIG" in call({**studio(), "command": "C:/tools/grok.exe"})
    assert "GROK_CONFIG" not in call({**studio(), "command": "hermes"})


# ── 시작하기 전: 돈의 문 ────────────────────────────────────────────────
def studio(*args: str, model="agent-default", **cli) -> dict:
    """Studio 가 적는 줄의 모양(`studio_harness_builders._build_cli_bundle`)."""
    return {"id": "mine", "interface": "cli", "adapter": "external", "command": "grok", "cli_model": model, "submodels": [model], "pricing": None,
            "cli": {"args": ["-p", "{prompt}", *args], "output": "text", **cli}, "source": "user"}


def outside(row: dict, node: dict) -> bool:
    item = spend_gate.plan_items([{"id": "n", "kind": "agent", "role_prompt": "x", **node}], [row], cached_only=True)[0]
    return item["basis"] == "billing_note"


DEFAULT = f'[models]\ndefault = "{CLAUDE}"\n'


@pytest.mark.parametrize("config,submodel,mode,refused", [
    (DEFAULT, None, "inherit", True),                                              # 모델을 보내지 않으므로 사람의 기본으로 돈다
    (DEFAULT, None, "isolated", False),                                            # 격리한 노드는 행의 기본을 보낸다
    (DEFAULT, "grok-4.7", "inherit", False),
    (f'[models]\ndefault = "grok-mine"\n[model.grok-mine]\nmodel = "{CLAUDE}"\n', None, "inherit", True),
    (f'[model.grok-mine]\nmodel = "{CLAUDE}"\n', "grok-mine", "inherit", True),       # 플랜의 이름처럼 지었어도 청구되는 것은 뒤의 이름이다
    (f'[model.grok-mine]\nmodel = "{CLAUDE}"\n', "grok-mine", "isolated", True),
    ('[models]\ndefault = "mine"\n[model.mine]\nmodel = "llama"\nbase_url = "http://127.0.0.1:9/v1"\n', None, "inherit", False),      # 자기 서버의 청구는 Grok 의 것이 아니다
    ('[models]\ndefault = "llama"\n[endpoints]\nmodels_base_url = "https://gateway.example/v1"\n', None, "inherit", False),
    ("", None, "inherit", False), ("[broken", None, "inherit", False),
])
def test_the_gate_judges_the_model_the_run_will_really_use(home, config, submodel, mode, refused):
    person(home, config)
    assert outside(ROW, {"harness_mode": mode, "model": {"id": ROW["id"], **({"submodel": submodel} if submodel else {})}}) is refused


def test_the_person_s_shell_can_name_the_default_too(home, monkeypatch):
    monkeypatch.setenv("GROK_DEFAULT_MODEL", CLAUDE)
    assert outside(ROW, {"harness_mode": "inherit", "model": {"id": ROW["id"]}})
    doc = {"id": "grok", "harness_mode": "inherit", "engine": {"model_id": ROW["id"]}}
    assert spend_api._default_model(doc, {**ROW, "default_submodel": None}) == CLAUDE   # Agents 의 과금 카드도 같은 이름을 본다


@pytest.mark.parametrize("row,submodel,name", [
    (studio(), None, CLAUDE), (studio(), "grok-4.7", CLAUDE),                       # 노드가 고른 이름은 이 줄이 보내지 않는다 - 그것으로 문을 비껴가지 못한다
    (studio("-m", CLAUDE, model=CLAUDE), "grok-4.7", CLAUDE), (studio("-m", "grok-4.7", model="grok-4.7"), None, "grok-4.7"),
    (studio(model_args=["-m", "{model}"]), "gpt-6-2-sol", "gpt-6-2-sol"), (studio(model_args=["-m", "{model}"]), None, CLAUDE),
])
def test_a_row_the_person_built_is_judged_by_what_it_sends(home, row, submodel, name):
    person(home, DEFAULT)
    assert spend_gate.effective_model(row, submodel) == name


def test_an_agent_that_leaves_the_model_to_the_cli_is_not_refused(home):
    """`agent-default` 는 이름이 아니라 "CLI 가 고른다" 는 표지다. 모르는 모델로 읽으면 모델을 고르지 않은 Studio 의 Grok 에이전트가 모두 멈춘다."""
    assert model_catalog.outside_plan(studio(), spend_gate.effective_model(studio())) is None
    assert not outside(studio(), {"model": {"id": "mine"}})


@pytest.mark.parametrize("command,ours", [("grok", True), ("grok.exe", True), ("C:/Users/me/.grok/bin/grok.EXE", True), ("/usr/local/bin/grok", True), ("grok.cmd", True),
                                          ("grok-bot", False), ("mygrok", False), ("claude", False), ("", False)])
def test_a_command_written_as_a_path_is_still_grok(command, ours):
    assert model_catalog.runs_grok({**studio(), "command": command}) is ours
    assert (model_catalog.outside_plan({**studio(), "command": command}, CLAUDE) is not None) is ours
