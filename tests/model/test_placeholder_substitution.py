"""argv 템플릿 자리표시 치환은 한 번에 — 넣은 값 안의 `{…}` 를 다시 훑지 않는다 (A-9, 2026-09-25 재현).

예전 `fill_args`·external `_fill` 은 키마다 `str.replace` 를 차례로 돌려, 먼저 넣은 프롬프트 안의
`{model}`·`{effort}`·`{session}`·`{cwd}` 까지 자리표시로 읽었다. 코드 리뷰·f-string·Jinja 가 든 핸드오프를
받은 hermes·opencode·dsh 노드가 `cli.args substitution failed` 로 죽거나(값이 없을 때) 프롬프트가 조용히
바뀌었다(값이 있을 때). 실 CLI 는 안 띄운다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.executor.adapters import external_cli
from backend.executor.adapters.base import fill_args, substitute_placeholders
from backend.executor.adapters.cli_common import ProcResult

TRICKY = "print(f'{session}') and use {model} with {effort} in {cwd}"


def test_substitution_does_not_rescan_inserted_values():
    assert substitute_placeholders("{prompt}", {"prompt": TRICKY, "model": "m", "session": "s"}) == TRICKY
    assert substitute_placeholders("--x={a}-{b}", {"a": "{b}", "b": "B"}) == "--x={b}-B"
    # 모르는 이름은 그대로 둔다
    assert substitute_placeholders("{unknown} {a}", {"a": "1"}) == "{unknown} 1"


def test_fill_args_keeps_its_drop_rules():
    assert fill_args(["exec", "resume", "{session}", "{prompt}"], {"session": "x", "prompt": ""}) is None
    assert fill_args(["-S", "{session}", "-p", "{prompt}"], {"session": "s", "prompt": ""},
                     drop_empty=("prompt",)) == ["-S", "s"]
    assert fill_args(["--msg={prompt}", "x"], {"prompt": ""}, drop_empty=("prompt",)) == ["--msg=", "x"]
    assert fill_args(["-z", "{prompt}"], {"prompt": TRICKY, "model": None, "session": None}) == ["-z", TRICKY]


def _run(monkeypatch, entry, node, prompt):
    seen: dict = {}

    async def fake(args, **_kw):
        seen["args"] = list(args)
        return ProcResult(0, "ANSWER", "", 0.1)

    monkeypatch.setattr(external_cli, "run_cli", fake)
    res = asyncio.run(external_cli.ExternalCLIAdapter(entry).call(prompt, node, Path(".")))
    return res, seen.get("args")


HERMES = {"id": "hermes", "command": "hermes", "adapter": "external", "cli_model": "claude-sonnet-5",
          "cli": {"args": ["--profile", "personal", "-z", "{prompt}"], "model_args": ["-m", "{model}"],
                  "output": "text"}}


@pytest.mark.parametrize("mode", ["inherit", "isolated"])
def test_external_prompt_with_placeholder_text_is_passed_verbatim(monkeypatch, mode):
    res, args = _run(monkeypatch, HERMES, {"id": "n", "harness_mode": mode}, TRICKY)
    assert res.ok, res.error
    assert args[args.index("-z") + 1] == TRICKY


def test_external_resume_template_keeps_the_prompt_verbatim(monkeypatch):
    """재개 템플릿은 `{cwd}`·`{session}` 을 품는다 — 프롬프트 속 같은 글자가 경로·토큰으로 바뀌면 안 된다."""
    entry = {**HERMES, "supports_session": True}
    node = {"id": "n", "harness_mode": "inherit", "memory": "session",
            "_engine": {"resume": {"args": ["--in", "{cwd}", "--resume", "latest", "-z", "{prompt}"],
                                   "token_path": "cwd"}}}
    seen: dict = {}

    async def fake(args, **_kw):
        seen["args"] = list(args)
        return ProcResult(0, "ANSWER", "", 0.1)

    monkeypatch.setattr(external_cli, "run_cli", fake)
    res = asyncio.run(external_cli.ExternalCLIAdapter(entry).call(TRICKY, node, Path("."), resume_token="tok"))
    assert res.ok
    args = seen["args"]
    assert args[args.index("-z") + 1] == TRICKY
    assert args[args.index("--in") + 1] == str(Path(".").resolve())


def test_a_real_missing_value_still_omits_its_group(monkeypatch):
    """값이 정말 없는 묶음(`-m {model}`, 상속 모드에서 노드가 모델을 안 골랐다)은 여전히 통째로 빠진다."""
    res, args = _run(monkeypatch, HERMES, {"id": "n", "harness_mode": "inherit"}, "hi")
    assert res.ok and "-m" not in args
