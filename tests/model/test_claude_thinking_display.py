"""Claude 턴의 생각 요약(D646) — 숨은 플래그 `--thinking-display summarized` 를 그 실행 파일이 받을 때만 스트림 호출에 싣는다.

프로브 출력은 2026-11-14 에 이 PC 에서 잰 것이다(Claude Code 2.1.325). 실제 CLI 는 띄우지 않는다 — `run_sync` · `run_cli` 를 갈아 끼운다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

import pytest

from backend import storage
from backend.executor.adapters import claude_cli, cli_common
from backend.executor.adapters.cli_common import ProcResult

from _models import load_models

ENTRY = {"id": "claude-code", "command": "claude", "cli_model": "claude-opus-5-5"}
SESSION = "5f0c1e3a-2b7d-4c8e-9a10-1b2c3d4e5f60"
LISTED = ("error: option '--thinking-display <display>' argument 'nabla-probe' is invalid. "
          "Allowed choices are summarized, omitted, highlights.")
probe = claude_cli.accepts_thinking_display          # 모듈을 읽는 때는 conftest 의 봉인 전이다 — 진짜 프로브


@pytest.mark.parametrize("output,expected", [
    (LISTED, True),
    ("2.1.325 (Claude Code)", False),                                                          # 플래그가 없는 판 — `--version` 이 먼저 돈다
    (LISTED.replace("summarized, ", ""), False),                                               # 플래그는 있는데 요약 값이 빠진 판
    ("error: option '--effort <level>' argument 'x' is invalid. Allowed choices are summarized.", False),
    ("", False),
])
def test_the_probe_reads_the_choice_list_of_this_flag_only(output, expected):
    assert claude_cli.thinking_display_listed(output) is expected


@pytest.fixture
def binary(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "claude.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"v1")
    calls: list[dict] = []
    reply = {"stderr": LISTED, "error": None}

    def run_sync(args, *, timeout, env=None, cwd=None):
        calls.append({"args": list(args), "env": dict(env or {}), "cwd": cwd})
        if reply["error"]:
            raise reply["error"]
        return subprocess.CompletedProcess(args, 1, "", reply["stderr"])

    monkeypatch.setattr(shutil, "which", lambda name: str(exe) if name == "claude" else None)
    monkeypatch.setattr(cli_common, "run_sync", run_sync)
    monkeypatch.setattr(claude_cli, "_thinking_probe", {})
    return type("Bin", (), {"exe": exe, "calls": calls, "reply": reply})


def test_the_probe_runs_once_per_binary_without_a_model_or_the_real_config(binary):
    assert probe("claude") is True and probe("claude") is True
    (call,) = binary.calls
    assert call["args"] == [str(binary.exe), "--thinking-display", "nabla-probe", "--version"]
    # 설정 폴더 · 홈은 일회용 작업 폴더다 — 사용자의 `~/.claude` 와 홈을 읽거나 쓰지 않는다
    assert call["env"]["CLAUDE_CONFIG_DIR"] == call["env"]["HOME"] == call["env"]["USERPROFILE"] == str(call["cwd"])


def test_a_shim_whose_target_is_updated_is_probed_again(binary, monkeypatch, tmp_path):
    # npm 의 `.cmd` shim 은 그대로 두고 대상 스크립트만 갈린다 — 열쇠는 `run_sync` 가 실제로 띄우는 파일들이다
    from backend import _winexec

    script = tmp_path / "cli.js"
    script.write_text("v1", encoding="utf-8")
    monkeypatch.setattr(_winexec, "resolve", lambda argv: [str(binary.exe), str(script)])
    assert probe("claude") is True
    script.write_text("v2 with the flag removed", encoding="utf-8")
    binary.reply["stderr"] = "2.1.400 (Claude Code)"
    assert probe("claude") is False and len(binary.calls) == 2


def test_a_wrapper_whose_target_cannot_be_seen_is_trusted_for_a_while_only(binary, monkeypatch):
    # 펴지 못하는 `.cmd` shim(`run_sync` 가 cmd.exe 로 띄운다)은 대상이 갈려도 열쇠가 그대로다 — 결과를 TTL 동안만 쓴다
    from backend import _winexec

    shim = binary.exe.with_name("claude.cmd")
    shim.write_text("@echo off\r\nset X=1\r\nreal-claude.exe %*\r\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: str(shim))
    monkeypatch.setattr(_winexec, "resolve", lambda argv: list(argv))
    now = [1000.0]
    monkeypatch.setattr(claude_cli.time, "monotonic", lambda: now[0])
    assert probe("claude") is True and probe("claude") is True and len(binary.calls) == 1
    binary.reply["stderr"] = "2.1.400 (Claude Code)"
    now[0] += claude_cli._THINKING_PROBE_UNSEEN_TTL + 1
    assert probe("claude") is False and len(binary.calls) == 2


@pytest.mark.parametrize("head,seen", [(b"#!/bin/sh\nexec /opt/claude/bin/claude \"$@\"\n", False),
                                       (b"#!/usr/bin/env node\nimport('./cli.js')\n", True),
                                       (b"\x7fELF\x02\x01\x01", True)])
def test_a_shell_wrapper_is_told_apart_from_the_program_itself(tmp_path, monkeypatch, head, seen):
    from backend import _winexec

    program = tmp_path / "claude"
    program.write_bytes(head)
    monkeypatch.setattr(_winexec, "resolve", lambda argv: list(argv))
    key, saw = claude_cli._probe_key(str(program))
    assert saw is seen and key[0][0] == str(program)


def test_probing_one_binary_does_not_hold_up_another_that_is_known(binary, monkeypatch, tmp_path):
    import threading

    other = tmp_path / "other" / "claude.exe"
    other.parent.mkdir()
    other.write_bytes(b"other")
    monkeypatch.setattr(shutil, "which", lambda name: {"claude": str(binary.exe), "other": str(other)}.get(name))
    assert probe("other") is True
    started, release = threading.Event(), threading.Event()
    fake = cli_common.run_sync

    def stuck(args, **kw):
        started.set()
        release.wait(10)
        return fake(args, **kw)

    monkeypatch.setattr(cli_common, "run_sync", stuck)
    worker = threading.Thread(target=probe, args=("claude",))
    worker.start()
    try:
        assert started.wait(5)
        began = time.monotonic()
        assert probe("other") is True                     # 잠금은 열쇠마다다 — 재는 중인 바이너리가 이미 잰 바이너리를 막지 않는다
        assert time.monotonic() - began < 2
    finally:
        release.set()
        worker.join(10)


def test_parallel_first_calls_share_one_probe(binary, monkeypatch):
    import threading
    import time

    fake = cli_common.run_sync

    def slow(args, **kw):
        time.sleep(0.2)
        return fake(args, **kw)

    monkeypatch.setattr(cli_common, "run_sync", slow)
    seen: list[bool] = []
    workers = [threading.Thread(target=lambda: seen.append(probe("claude"))) for _ in range(6)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert seen == [True] * 6 and len(binary.calls) == 1


def test_a_replaced_binary_is_probed_again(binary):
    assert probe("claude") is True
    binary.exe.write_bytes(b"v2 is longer")
    os.utime(binary.exe, ns=(1, 1))
    binary.reply["stderr"] = "2.1.400 (Claude Code)"
    assert probe("claude") is False and len(binary.calls) == 2


@pytest.mark.parametrize("error", [OSError("gone"), subprocess.TimeoutExpired("claude", 20), RuntimeError("shim")])
def test_a_probe_that_cannot_run_means_no_flag(binary, error):
    binary.reply["error"] = error
    assert probe("claude") is False


def test_a_missing_binary_is_not_probed(binary):
    assert probe("not-installed") is False and binary.calls == []


def _assistant(*blocks):
    return {"type": "assistant", "message": {"model": "claude-opus-5-5", "role": "assistant", "content": list(blocks)},
            "parent_tool_use_id": None, "session_id": SESSION}


SUMMARIZED = [
    _assistant({"type": "thinking", "thinking": "The user wants the probe word.\n\nI'll answer with it.", "signature": "EqQB"}),
    _assistant({"type": "text", "text": "SP-OK"}),
    {"type": "result", "subtype": "success", "is_error": False, "result": "SP-OK", "num_turns": 1,
     "usage": {"input_tokens": 3, "output_tokens": 5}, "session_id": SESSION},
]


@pytest.fixture
def turn(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(storage, "root", lambda: tmp_path / "root")
    asked: list[str] = []
    seen: dict = {}

    def accepts(command):
        asked.append(command)
        return True

    async def run_cli(args, **kw):
        seen["args"] = list(args)
        stdout = "\n".join(json.dumps(row) for row in SUMMARIZED) + "\n"
        for line in stdout.splitlines() if kw.get("on_line") else ():
            kw["on_line"](line)
        return ProcResult(0, stdout if kw.get("on_line") else json.dumps(SUMMARIZED[-1]), "", 0.2)

    monkeypatch.setattr(claude_cli, "accepts_thinking_display", accepts)
    monkeypatch.setattr(claude_cli, "run_cli", run_cli)

    async def call(entry=ENTRY, *, streaming=True, **node):
        events: list[dict] = []
        res = await claude_cli.ClaudeCLIAdapter(entry).call(
            "Say the probe word.", {"id": "agent", **node}, tmp_path, artifacts_dir=tmp_path / "artifacts",
            on_progress=events.append if streaming else None)
        return res, seen["args"], [e for e in events if e.get("kind") == "think"]

    return type("Turn", (), {"call": staticmethod(call), "asked": asked})


@pytest.mark.parametrize("mode", ["isolated", "inherit"])
async def test_a_streamed_turn_asks_for_the_summary_and_keeps_its_text(turn, mode):
    res, args, thoughts = await turn.call(harness_mode=mode)
    assert res.ok and res.text == "SP-OK"
    assert args[args.index("--thinking-display") + 1] == "summarized" and turn.asked == ["claude"]
    assert thoughts == [{"kind": "think", "text": "The user wants the probe word.\n\nI'll answer with it.", "node": "agent"}]


async def test_a_call_that_is_not_streamed_does_not_ask(turn):
    res, args, _ = await turn.call(streaming=False)
    assert res.ok and "--thinking-display" not in args and turn.asked == []


async def test_a_binary_without_the_flag_runs_the_old_way(turn, monkeypatch):
    monkeypatch.setattr(claude_cli, "accepts_thinking_display", lambda command: False)
    res, args, _ = await turn.call()
    assert res.ok and "--thinking-display" not in args


async def test_another_vendors_endpoint_is_not_asked(turn, monkeypatch):
    entry = next(row for row in load_models() if row["id"] == "claude-code-deepseek-anthropic")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-a-real-key")
    res, args, _ = await turn.call(entry, model={"id": entry["id"], "submodel": "deepseek-flash"})
    assert res.ok and "--thinking-display" not in args and turn.asked == []
