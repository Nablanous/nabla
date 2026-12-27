"""Cursor 와 Grok 이 Grok Build 하나가 된 뒤의 판정(D862) - 이 PC 의 `grok` 과 `cursor-agent` 가 옛것인지 새것인지, 사람이 무엇을 누르면 갈아타는지.

2026-11-30 에 두 CLI 가 `grok` 2.x 하나로 합쳐졌다(https://docs.grok.com/build/whats-new). 저장된 id(`grok` · `cursor`)는 그대로 두고 사람이 읽는 이름만 하나다.
여기는 읽고 답하기만 한다 - 갈아타기는 사람이 창에서 누르고(`agent_setup` 의 `switch`), 에이전트를 옮기는 것도 사람이 누른다(`account_dependencies`).

- 다른 CLI 로 이어진 하네스는 `registry/harnesses.json` 의 `successor` 가 말한다(`cursor` → `grok`). 이미 깔린 것은 계속 돌리고, 새로 깔라고 권하지 않는다.
- `cursor-agent` 라는 이름이 늘 Cursor 의 CLI 인 것은 아니다. 새 설치 스크립트(macOS · Linux)는 그 이름이 비어 있으면 자기 실행 파일(`agent-host-<판>-<기종>`)로
  잇는다(2026-12-25 에 읽은 `unified/install.sh`). Cursor 를 쓴 적 없는 사람에게 Cursor 에이전트를 만들지 않게 가른다. 이미 등록된 Cursor 에이전트는 그 프로그램으로도 돈다
  (같은 날 실측: 우리가 보내는 인자를 그대로 받고 `status` 는 모델을 부르지 않는다).
"""
from __future__ import annotations

import ntpath
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

GROK = "grok"
#: 새 Grok Build 의 첫 판. `grok --version` 이 `2.` 로 시작하면 새것이다(공식 whats-new)
FIRST_MAJOR = 2
_PROGRAM = "agent-host"
_VERSION_KEEP_S, _FAILED_KEEP_S = 600.0, 60.0
_versions: dict[tuple[str, int, int], tuple[float, Optional[str]]] = {}


def is_new_program(path: Optional[str], real: Optional[str] = None) -> bool:
    """이 경로가 새 Grok Build 의 실행 파일로 이어지는가. `real` 은 이미 푼 경로다(WSL - Windows 에서는 그 링크를 풀 수 없다)."""
    if not path:
        return False
    return ntpath.basename(real or os.path.realpath(path)).startswith(_PROGRAM)


def successor(harness_id: Any) -> Optional[dict[str, Any]]:
    """이 하네스를 이어받은 하네스의 행(없으면 None)."""
    from backend import harness_catalog

    row = harness_catalog.get(harness_id) if isinstance(harness_id, str) else None
    after = row.get("successor") if row else None
    return harness_catalog.get(after) if isinstance(after, str) else None


def forget_versions() -> None:
    """설치 · 갱신 · 갈아타기 창이 끝난 뒤 - 다음 읽기가 새로 잰다."""
    _versions.clear()


def installed_version(path: str) -> Optional[str]:
    """이 PC 의 `grok` 의 판(모르면 None). 설치 표는 창이 앞으로 올 때마다 다시 읽히므로 실행 파일이 그대로면 앞의 답을 쓴다. 모델을 부르지 않는다."""
    from backend import harness_probe
    from backend.executor.adapters import isolation
    from backend.executor.adapters.cli_common import clean_env

    binary = isolation.grok_binary(path)
    try:
        stat = os.stat(binary)
    except OSError:
        return None
    key = (binary, stat.st_mtime_ns, stat.st_size)
    seen = _versions.get(key)
    if seen and time.monotonic() - seen[0] < (_VERSION_KEEP_S if seen[1] else _FAILED_KEEP_S):
        return seen[1]
    version = harness_probe.read_version(binary, clean_env(), Path.home())
    _versions.clear()
    _versions[key] = (time.monotonic(), version)
    return version


def _major(version: Optional[str]) -> Optional[int]:
    found = re.match(r"(\d+)\.", version or "")
    return int(found.group(1)) if found else None


def annotate(data: dict[str, Any]) -> None:
    """설치 표(`agent_catalog.snapshot`)에 얹는다. 판을 모르면 갈아타라고 말하지 않는다.

    줄의 `version` - 이 PC 의 `grok` 의 판
    줄의 `switch`  - 갈아타는 공식 명령 `{command, docs, note}`. 이 PC 의 옛 판에만 있다(WSL 은 창이 닿지 않는다)
    `successors`   - 이어진 하네스의 id → 이어받은 하네스 `{id, name, docs, ready, agent_id}`. `ready` 는 그 새 판이 이 PC 에 있는가, `agent_id` 는 그 새 판을
                     대표하는 등록이다. 옛 CLI 가 깔려 있지 않아도 싣는다 - CLI 를 지운 뒤에 남은 에이전트도 갈 곳을 안다"""
    from backend import agent_setup, harness_catalog

    installed, current = data["installed"], None
    for found in installed:
        if found["id"] != GROK or found["distro"] is not None:
            continue
        major = _major(version := installed_version(found["path"]))
        found["version"] = version
        if major is not None and major >= FIRST_MAJOR:
            current = found
        elif major is not None:
            found["switch"] = agent_setup.switch_offer(GROK)
    data["successors"] = {row["id"]: {"id": after["id"], "name": harness_catalog.display_name(after), "docs": agent_setup.switch_offer(row["id"])["docs"],
                                      "ready": current is not None, "agent_id": current.get("agent_id") if current else None}
                          for row in harness_catalog.rows() if (after := successor(row["id"]))}
    for found in installed:
        if current is None and found["distro"] is None and found["id"] in data["successors"]:
            found["switch"] = agent_setup.switch_offer(found["id"])


# ── 이름 ────────────────────────────────────────────────────────────────
#: 자동 등록이 옛 표의 이름으로 적은 에이전트 → 지금 이름. 에이전트 파일은 업데이트가 고쳐 쓰지 않으므로 읽을 때 맞춘다
_OLD_NAME, _NAME = "Grok", "Grok Build"


def named(doc: dict[str, Any]) -> dict[str, Any]:
    """자동 등록이 붙인 옛 기본 이름(`Grok`)만 지금 이름으로 읽는다. 사람이 지은 이름은 그대로 두고 파일도 고치지 않는다."""
    if not isinstance(doc, dict) or doc.get("name") != _OLD_NAME:
        return doc
    engine, made = doc.get("engine"), doc.get("provenance")
    if not isinstance(engine, dict) or not isinstance(made, dict) or made.get("source") != "harness-catalog":
        return doc
    if engine.get("model_id") != "grok-cli" and engine.get("command") != GROK:
        return doc
    about = doc.get("description")
    said = f"{_OLD_NAME} on this machine"
    return {**doc, "name": _NAME,
            **({"description": _NAME + about[len(_OLD_NAME):]} if isinstance(about, str) and about.startswith(said) else {})}
