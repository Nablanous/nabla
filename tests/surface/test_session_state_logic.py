"""세션 상태 순수 모델의 단위 시험(WP22) — pytest 가 `node --test frontend/src/features/session-state/model.test.js` 를 돌려 결과를 단언한다.

모델(`frontend/src/features/session-state/model.js` — M2 우선순위 · 롤업 · 점 · 행의 앞 칸 판정)은 React · DOM 없이 node 하나로 돈다.
단위 시험은 모델 옆에 두고, 이 감싸개가 그것을 전체 pytest 에 묶는다(`tests/governance/test_desktop_unit.py` 와 같은 꼴) - node 만 쓰므로 CI 에서는
`Run tests` 가 돌린다. node 가 없으면 skip 이고 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 이면 실패다.
파일은 이름으로 넘긴다 — CI 의 node 20 은 `--test` 인자의 글롭을 모른다.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODEL_TESTS = REPO_ROOT / "frontend" / "src" / "features" / "session-state" / "model.test.js"


def _node_or_skip() -> str:
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    node = shutil.which("node")
    if not node:
        stop("node 가 PATH 에 없다 — 세션 상태 모델 단위 시험은 node 로 돈다")
    return node


def test_session_state_model_unit_tests_pass():
    node = _node_or_skip()
    assert MODEL_TESTS.is_file(), MODEL_TESTS
    proc = subprocess.run([node, "--test", str(MODEL_TESTS)], cwd=str(REPO_ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-4000:]
    passed = re.search(r"^[#ℹ] pass (\d+)", out, re.M)
    failed = re.search(r"^[#ℹ] fail (\d+)", out, re.M)
    assert passed and int(passed.group(1)) >= 6, out[-2000:]          # 0건 통과로 초록이 되지 않게
    assert failed and int(failed.group(1)) == 0, out[-2000:]
