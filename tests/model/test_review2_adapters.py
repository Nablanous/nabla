"""검토 루프 2 — 어댑터·세션 층 결함의 회귀 테스트(수정 루프 2 에서 xfail 을 벗겼다)."""
from __future__ import annotations

import asyncio

import pytest

from backend.executor.adapters import antigravity_cli
from backend.executor.adapters.base import AdapterResult
from backend.executor.sessions import LAST_SESSION, HeadlessSession


class _Res:
    def __init__(self):
        self.stdout, self.stderr, self.returncode, self.timed_out, self.duration = "OK", "", 0, False, 0.1


def _entry():
    return {"id": "antigravity", "interface": "cli", "command": "agy", "supports_session": False}


def test_r2_antigravity_rejects_ambiguous_legacy_resume(monkeypatch, tmp_path):
    seen = {}

    async def fake_run_cli(args, **kw):
        seen["args"] = list(args)
        return _Res()

    monkeypatch.setattr(antigravity_cli, "run_cli", fake_run_cli)
    for name in ("isolated_agy_home", "isolated_antigravity_home"):
        if hasattr(antigravity_cli, name):
            monkeypatch.setattr(antigravity_cli, name, lambda *a, **k: tmp_path)
    ad = antigravity_cli.AntigravityCLIAdapter(_entry())
    spec = {"id": "n", "model": {"id": "antigravity"}, "memory": "session",
            "_engine": {"resume": {"args": ["-c", "-p", "{prompt}"], "token_path": "last"}}}
    result = asyncio.run(ad.call("hi", spec, tmp_path, resume_token=LAST_SESSION, permission="full"))
    assert not result.ok and "legacy token" in result.error
    assert not seen


def test_r2_session_claims_resume_only_if_adapter_honors_it(tmp_path):
    calls = []

    class Ad:
        supports_session = False

        async def call(self, prompt, spec, ws, **kw):
            calls.append(kw.get("resume_token"))
            return AdapterResult(text="ok", duration=0.1, ok=True)

    manifest = {"engine": {"resume": {"args": ["-c", "-p", "{prompt}"], "token_path": "last"}}}
    s = HeadlessSession(Ad(), manifest=manifest)
    asyncio.run(s.send("a", {"id": "n"}, tmp_path, use_session=True))
    asyncio.run(s.send("b", {"id": "n"}, tmp_path, use_session=True))
    assert calls[1] is None and s.token is None
    # 어댑터가 재개를 실제로 적용하는지 세션 층이 알 방법이 없다 — 능력 선언(예: supports_manifest_resume)
    # 없이는 resume=True 를 내걸면 안 된다.
    assert getattr(Ad, "supports_manifest_resume", False) or not s.capabilities["resume"], (
        "adapter ignores resume tokens but the session advertises resume=True")
