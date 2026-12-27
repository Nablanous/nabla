"""엔진 빗장의 시험 트리 - `desktop/scripts/engine-gate.mjs`(와 그것이 읽는 것)를 옮기고 `engine.json` · 고지 목록만 지어낸 폴더와 그 값들.

`scripts/release.py` 의 `engine_ships` 를 재는 시험(`tests/governance/test_release_script.py`, dev 전용)과 그것을 node 의 진짜 빗장과 맞대는 시험
(`tests/governance/test_engine_gate_parity.py`, 공개판에도 간다)이 함께 쓴다. 두 시험의 대상(`scripts/release.py` · `desktop/scripts/*`)이 모두
공개 코드라 맞대기 시험도 공개판에 가고, 그래서 이 도우미는 dev 전용 시험 모듈 안이 아니라 공개되는 이 파일에 산다(merge1 gate 8b - 공개판에는
`test_release_script` 가 없어 맞대기 시험의 수집이 `ModuleNotFoundError` 였다).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from _paths import REPO_ROOT

LIBERATION = {"part": "engine", "component": "package", "name": "Liberation Sans (pdf.js standard fonts)", "version": "1.07.4",
              "license": "GPL-2.0-only WITH LicenseRef-Liberation-font-exception", "decision": "D666"}
DECIDED = {"part": "engine", "component": "package", "name": "@vendor/agent-sdk", "version": "0.3.0", "decision": "D9999"}
WAITING = {"part": "engine", "component": "package", "name": "@vendor/cursorish", "version": "1.3.1", "open": "waits"}
OPEN_PIN = {"repository": "example/engine"}
PENDING_PIN = {"repository": "example/engine", "repository_status": "pending the owner's choice"}


def _tree(tmp_path, pin, notices, name="tree") -> Path:
    """엔진 빗장(`desktop/scripts/engine-gate.mjs` 와 그것이 읽는 것)을 그대로 옮기고 두 파일(`engine.json` · 고지 목록)만 지어낸 트리.
    값이 글이면 그 글을 그대로 쓴다(읽지 못하는 JSON). `test_engine_gate_parity.py` 가 같은 트리에서 node 의 진짜 빗장과 맞댄다."""
    root = tmp_path / name
    (root / "desktop" / "scripts").mkdir(parents=True)
    for script in ("engine-gate.mjs", "lib.mjs", "builder-config.cjs"):
        shutil.copy(REPO_ROOT / "desktop" / "scripts" / script, root / "desktop" / "scripts" / script)
    shutil.copy(REPO_ROOT / "desktop" / "flavors.json", root / "desktop" / "flavors.json")
    (root / "desktop" / "notice-texts").mkdir()
    for path, value in ((root / "desktop" / "engine.json", pin), (root / "desktop" / "notice-texts" / "manifest.json", notices)):
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
    return root
