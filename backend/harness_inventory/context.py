"""수집기가 받는 것 — 그 에이전트의 실행 파일 · 환경 · 중립 작업 폴더와, 명령 · 파일을 읽는 두 이음매.

명령은 `run_command` 한 자리에서만 띄운다. `Refresh models`(`model_refresh._run_list_command`)와 같은 규칙이다:
`command_admission.admit` 를 지나고, `cli_common.run_sync` 로 UTF-8 · shim 펴기 · 시간 초과면 트리째 종료.
`tests/conftest.py` 가 이 이름을 autouse 로 봉인한다 — 시험이 이 기계의 하네스를 띄우지 않게.

argv 는 수집기 모듈의 상수로만 만든다. grok · hermes 는 모르는 하위 명령을 첫 프롬프트로 받아 대화를 시작한다.
"""
from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from backend import api_errors, opencode_cli
from backend.harness_inventory import safe

_log = logging.getLogger("nabla.harness_inventory")


def _safe_diagnostic_reason(text: object) -> Optional[str]:
    raw = str(text or "")
    if not raw.strip():
        return None
    redacted = api_errors.redact_log_text(raw, limit=max(len(raw) + 64, 4000))
    return safe.reason(redacted)

#: 설정 파일 하나를 읽는 상한. `~/.claude.json` 은 프로젝트 기록이 쌓여 수 MB 가 된다.
MAX_FILE_BYTES = 32 * 1024 * 1024


class InventoryError(Exception):
    """화면에 그대로 나가는 이유 한 줄. 기술 진단과 종료 코드는 속성과 서버 로그에 보존한다."""

    def __init__(self, message: str, *, returncode: Optional[int] = None, diagnostic: str = ""):
        super().__init__(message)
        self.detail = message
        self.returncode = returncode
        self.diagnostic = diagnostic


def run_command(argv: list[str], *, env: dict[str, str], cwd: Path, timeout: float,
                source: str = "harness_inventory") -> subprocess.CompletedProcess:
    """`source` 는 문(`command_admission`)이 읽는 출처다 — 에이전트 설정을 바꾸는 `native_apps` 가 자기 이름을 싣는다."""
    from backend import command_admission
    from backend.executor.adapters.cli_common import run_sync

    command_admission.admit(argv, source)
    return run_sync(argv, timeout=timeout, env=env, cwd=cwd)


@dataclass
class Ctx:
    agent_id: str
    family: str
    doc: dict
    command: str
    env: dict[str, str]
    cwd: Path
    home: Path
    isolated: bool
    _memo: dict = field(default_factory=dict, repr=False)

    def memo(self, key: str, make: Callable[[], Any]) -> Any:
        """한 번의 조회 안에서 같은 명령을 두 번 띄우지 않게(MCP 구역과 플러그인 구역이 같은 출력을 쓰는 하네스)."""
        if key not in self._memo:
            self._memo[key] = make()
        return self._memo[key]

    def run(self, *args: str, timeout: float = 20.0, ok_codes: tuple[int, ...] = (0,),
            extra_env: Optional[dict[str, Optional[str]]] = None) -> str:
        """`<실행 파일> *args` 의 stdout. 실패는 가린 이유를 단 `InventoryError` 다. `extra_env` 의 None 은 그 이름을 뺀다."""
        shown = " ".join([safe.exe_name(self.command) or "harness", *args[:2]])
        env = dict(self.env)
        for name, value in (extra_env or {}).items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        try:
            argv, env = opencode_cli.launch([self.command, *args], env)
            proc = run_command(argv, env=env, cwd=self.cwd, timeout=timeout)
        except subprocess.TimeoutExpired:
            diag = f"`{shown}` timed out after {int(timeout)} s"
            _log.warning("harness inventory command timed out (%s): %s", self.agent_id, diag)
            raise InventoryError("Tool check timed out. Try again.", diagnostic=diag) from None
        except (OSError, RuntimeError) as e:
            diag = f"`{shown}` could not start: {_safe_diagnostic_reason(e) or type(e).__name__}"
            _log.warning("harness inventory command could not start (%s): %s", self.agent_id, diag)
            raise InventoryError("Could not run tool check.", diagnostic=diag) from None
        if proc.returncode not in ok_codes:
            why = _safe_diagnostic_reason(proc.stderr) or _safe_diagnostic_reason(proc.stdout) or "no output"
            diag = f"`{shown}` exited with code {proc.returncode}: {why}"
            _log.warning("harness inventory command failed (%s): %s", self.agent_id, diag)
            raise InventoryError(
                "Could not check tools. Try again.",
                returncode=proc.returncode,
                diagnostic=diag,
            )
        return proc.stdout or ""

    def run_json(self, *args: str, timeout: float = 20.0, ok_codes: tuple[int, ...] = (0,),
                 extra_env: Optional[dict[str, Optional[str]]] = None) -> Any:
        text = self.run(*args, timeout=timeout, ok_codes=ok_codes, extra_env=extra_env).strip()
        try:
            return json.loads(text) if text else None
        except json.JSONDecodeError:
            shown = " ".join([safe.exe_name(self.command) or "harness", *args])
            diag = f"`{shown}` did not print JSON"
            _log.warning("harness inventory JSON parse failed (%s): %s", self.agent_id, diag)
            raise InventoryError("Could not read tool list.", diagnostic=diag) from None

    def env_path(self, name: str) -> Optional[Path]:
        value = (self.env.get(name) or "").strip()
        return Path(value) if value else None

    def label(self, path: Path) -> str:
        return safe.home_label(path, self.home)

    def read_text(self, path: Path) -> Optional[str]:
        """없으면 None. 너무 크거나 못 읽으면 `InventoryError`."""
        try:
            if not path.is_file():
                return None
            if path.stat().st_size > MAX_FILE_BYTES:
                raise InventoryError(f"{self.label(path)} is too large to read")
            return path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as e:
            diag = f"Could not read {self.label(path)}: {type(e).__name__}"
            _log.warning("harness inventory read failed (%s)", type(e).__name__)
            raise InventoryError("Could not read config file.", diagnostic=diag) from None

    def read_json(self, path: Path) -> Any:
        text = self.read_text(path)
        if text is None:
            return None
        try:
            return json.loads(text) if text.strip() else None
        except json.JSONDecodeError:
            raise InventoryError(f"{self.label(path)} is not valid JSON") from None
