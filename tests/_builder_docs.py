"""Chat 의 카드가 서버에 보내고 서버에서 읽는 꼴(`frontend/src/features/chat/builderDocs.js`)을 node 로 부른다 - 진짜 앱에 대어 보는 시험들이 함께 쓴다. Agent Hub 의 New agent 창이 보내는 꼴은 `WINDOW` 다."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from _paths import REPO_ROOT

_FEATURES = REPO_ROOT / "frontend" / "src" / "features"
_DOCS = _FEATURES / "chat" / "builderDocs.js"
WINDOW = _FEATURES / "agent-hub" / "engineAgent.js"
_RUNNER = """
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const [name, ...args] = JSON.parse(readFileSync(0, 'utf8'))
const docs = await import(pathToFileURL(process.argv[2]).href)
process.stdout.write(JSON.stringify(docs[name](...args)))
"""


def builder_docs(tmp_path: Path, module: Path = _DOCS) -> Callable[..., Any]:
    """`call(이름, *인자)` - 그 이름의 함수를 불러 답을 JSON 으로 돌려준다."""
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    runner = tmp_path / "run.mjs"
    runner.write_text(_RUNNER, encoding="utf-8")

    def call(name: str, *args: Any) -> Any:
        done = subprocess.run([node, str(runner), str(module)], input=json.dumps([name, *args]), capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert done.returncode == 0, done.stderr[-2000:]
        return json.loads(done.stdout)
    return call
