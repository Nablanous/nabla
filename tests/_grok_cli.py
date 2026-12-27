"""Grok 의 시험이 함께 쓰는 것(D862) - 사람의 집과 Nabla 의 격리 집, 그리고 실행 파일 없이 어댑터가 내보내는 argv · 환경을 받아 보는 `run`."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Optional

import pytest

from _models import load_models
from backend.executor.adapters import grok_cli
from backend.executor.adapters.cli_common import ProcResult

ENTRY = {"id": "grok-cli", "interface": "cli", "command": "grok", "cli_model": "grok-4.7", "supports_session": True,
         "dynamic_workflow": {"effort": "workflow", "axis": "toggle"}}
ACP = next(m for m in load_models() if m["id"] == "grok-acp")
MODES = ["isolated", "inherit"]
NEW, OLD, OLDEST = "2.0.25", "1.0.116", "1.0.13"          # 2026-12-25 에 실물로 잰 판 셋


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """사람의 집과 Nabla 의 격리 집 - 둘 다 이 시험의 폴더다. 이 PC 의 셸에 든 Grok 변수는 보지 않는다."""
    real = tmp_path / "person"
    (real / ".grok").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: real))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    for name in [key for key in os.environ if key.upper().startswith(("GROK_", "CURSOR_"))]:
        monkeypatch.delenv(name)
    return real


@pytest.fixture()
def ws(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    return folder


def run(monkeypatch, ws, node=None, *, version: Optional[str] = NEW, stderr="", stdout='{"text":"x","usage":{}}', rc=0, **kw) -> dict[str, Any]:
    """어댑터를 한 번 부른다 - `args` · `env` 는 띄우려던 것이고(시작하지 않았으면 없다) `result` 는 답이다. `version` 은 이 PC 에 깔린 판이다."""
    cap: dict[str, Any] = {}

    async def run_cli(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap.update(args=list(args), env=dict(env))
        return ProcResult(rc, stdout, stderr, 0.1, False)

    monkeypatch.setattr(grok_cli, "run_cli", run_cli)
    monkeypatch.setattr(grok_cli, "current_version", lambda command: version)
    cap["result"] = asyncio.run(grok_cli.GrokCLIAdapter(ENTRY).call("p", {"id": "n", **(node or {})}, ws, **kw))
    return cap


def values(args: list[str], flag: str) -> list[str]:
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


def link(at: Path, target: Path) -> None:
    """폴더를 가리키는 링크 - Windows 에서는 권한이 필요 없는 junction 이다."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(at))
    else:
        at.symlink_to(target, target_is_directory=True)
