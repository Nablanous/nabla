"""검토 루프 1 — 벤더 어댑터의 manifest 재개(engine.resume) 배선 결함 재현. 실 CLI 는 안 부른다."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.executor.adapters import codex_cli, kimi_cli
from backend.executor.adapters.cli_common import ProcResult


def _capture(monkeypatch, module, calls: list):
    async def fake_run_cli(args, **kw):
        calls.append(list(args))
        return ProcResult(0, "", "", 0.01, False)
    monkeypatch.setattr(module, "run_cli", fake_run_cli)


def test_r1_codex_manifest_resume_keeps_isolation_and_output_flags(tmp_path, monkeypatch):
    calls: list = []
    _capture(monkeypatch, codex_cli, calls)
    monkeypatch.setattr(codex_cli, "isolated_codex_home", lambda **kw: tmp_path / "home")
    (tmp_path / "home").mkdir()
    ad = codex_cli.CodexCLIAdapter({"id": "codex", "command": "codex", "supports_session": False})
    spec = {"id": "n", "memory": "session",
            "_engine": {"resume": {"args": ["exec", "resume", "{session}", "{prompt}"],
                                   "token_path": "thread_id"}}}
    asyncio.run(ad.call("hello", spec, tmp_path, resume_token="thr_1", artifacts_dir=tmp_path))
    argv = calls[0]
    assert "resume" in argv and "thr_1" in argv
    # 격리·권한·스트림 플래그는 재개에서도 항상 붙는다 — 빠지면 개인 AGENTS.md 가 다시 주입(D20)되고
    # 승인 정책이 대화형으로 떨어진다. ⚠️ `exec resume` 는 `-o`·`--sandbox`·`-m` 을 **안 받는다**
    # (2026-09-03 실측: `error: unexpected argument '--sandbox' found`) — 같은 뜻은 `-c` 오버라이드로,
    # 답은 JSONL 의 마지막 agent_message 로 간다.
    for must in ("--skip-git-repo-check", "--ignore-user-config", "project_doc_max_bytes=0", "--json",
                 "sandbox_mode=", "approval_policy=never"):
        assert any(must in a for a in argv), (must, argv)
    assert "-o" not in argv and "--sandbox" not in argv, argv
    assert argv[-1] == "-"          # 프롬프트는 stdin — 실측에서 재개도 `-` 를 받았다


def test_r1_kimi_manifest_resume_is_applied(tmp_path, monkeypatch):
    calls: list = []
    _capture(monkeypatch, kimi_cli, calls)
    monkeypatch.setattr(kimi_cli, "isolated_kimi_code_home", lambda **kw: tmp_path / "kimi-home")
    (tmp_path / "kimi-home").mkdir()
    ad = kimi_cli.KimiCLIAdapter({"id": "kimi", "command": "kimi", "supports_session": False})
    spec = {"id": "n", "memory": "session",
            "_engine": {"resume": {"args": ["-S", "{session}", "-p", "{prompt}"],
                                   "token_path": "session_id"}}}
    asyncio.run(ad.call("hello", spec, tmp_path, resume_token="sess_1"))
    argv = calls[0]
    assert "-S" in argv and "sess_1" in argv, argv
    # 적용되더라도 템플릿의 '-p' 가 어댑터 자체 '-p <prompt>' 와 겹치면 안 된다
    assert argv.count("-p") == 1, argv


def test_r1_fill_args_treats_empty_prompt_as_missing():
    """원인 확인용 — 어댑터가 `{prompt}` 자리에 "" 를 넘기면 템플릿 전체가 버려진다."""
    from backend.executor.adapters.base import fill_args
    assert fill_args(["exec", "resume", "{session}", "{prompt}"], {"session": "x", "prompt": ""}) is None
