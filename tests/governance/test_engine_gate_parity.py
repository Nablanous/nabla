"""엔진 빗장의 두 판정(R5 P2) - `scripts/release.py` 의 `engine_ships` 는 `desktop/scripts/builder-config.cjs` 의 `engineGateFor('release')` 를 옮긴 것이다.
publish 가 토큰을 든 단계에서 node 를 돌리지 않으려고 옮겼으므로, 두 판정이 같은 트리에 같은 답을 내는지 engine 잡이 부르는 그 명령
(`node desktop/scripts/engine-gate.mjs --flavor release`)과 맞댄다. node 가 없으면 skip 이고, CI 의 프런트 단계(`NABLA_REQUIRE_FRONTEND_TOOLS=1`)에서는 실패다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from _paths import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import release  # noqa: E402

from _engine_gate_tree import DECIDED, LIBERATION, OPEN_PIN, PENDING_PIN, WAITING, _tree  # noqa: E402 - 공개 도우미(dev 전용 시험 모듈이 아니다)

# (engine.json, 고지 목록, 기대하는 답) - 두 빗장이 서로 같은지만 재면 둘이 함께 틀려도 초록이다. 그래서 경우마다 답을 적고 둘 다 그 답과 맞댄다(R6-C 3)
GATE_CASES = [
    (OPEN_PIN, {"entries": [DECIDED, LIBERATION]}, True), (PENDING_PIN, {"entries": [DECIDED]}, False),
    (OPEN_PIN, {"entries": [DECIDED, WAITING]}, False),
    ({"repository": None}, {"entries": []}, False), ({"repository": "example/engine", "repository_status": None}, {"entries": []}, False),
    ([], {"entries": []}, False), ("{not json", {"entries": []}, False), (OPEN_PIN, "{not json", False), (OPEN_PIN, {"entries": {}}, False),
    (OPEN_PIN, [], False), (OPEN_PIN, {"entries": ["text", None, 3]}, True), (OPEN_PIN, {"entries": [{**WAITING, "open": None}]}, False),
    (OPEN_PIN, {"entries": [{**WAITING, "part": "app"}]}, True), (OPEN_PIN, {"entries": []}, True), ({"repository": 5}, {"entries": []}, False),
    # 결정 번호가 없는 엔진 꾸러미(R4, fix/stack-g 가 진짜 빗장에 더한 닫힘) - `open` 도 결정 번호(D 와 숫자)도 없거나 번호의 꼴이 아니면 닫힌다.
    # 엔진의 꾸러미가 아닌 항목(포크 소스 · Node 런타임)만 결정 칸 없이도 열린 채다
    (OPEN_PIN, {"entries": [DECIDED, {k: v for k, v in DECIDED.items() if k != "decision"}]}, False),
    (OPEN_PIN, {"entries": [{**DECIDED, "decision": "synthetic-decision"}]}, False), (OPEN_PIN, {"entries": [{**DECIDED, "decision": 666}]}, False),
    (OPEN_PIN, {"entries": [{**DECIDED, "decision": "D9999x"}]}, False), (OPEN_PIN, {"entries": [{**DECIDED, "decision": "D٩"}]}, False),
    (OPEN_PIN, {"entries": [{**DECIDED, "decision": None}]}, False),
    (OPEN_PIN, {"entries": [{"part": "engine", "component": "fork", "name": "T3 Code", "version": "0.1.9"},
                            {"part": "engine", "component": "node", "name": "Node.js", "version": "26.13.1"}]}, True),
    # 갈래가 닫힌 목록(fork · node · package) 밖이면 결정 번호가 있어도 닫힌다(R6-C 3) - 고지 묶음의 --strict 는 엔진을 구운 뒤에야 거절했다
    (OPEN_PIN, {"entries": [{"part": "engine", "component": "source", "name": "engine fork", "version": "0.1.9"}]}, False),
    (OPEN_PIN, {"entries": [{"part": "engine", "name": "@vendor/agent-sdk", "version": "0.3.0"}]}, False),
    (OPEN_PIN, {"entries": [{"part": "engine", "component": "packge", "name": "@vendor/agent-sdk", "version": "0.3.0"}]}, False),
    (OPEN_PIN, {"entries": [{"part": "engine", "component": ["fork"], "name": "@vendor/agent-sdk", "version": "0.3.0"}]}, False),
    *[(OPEN_PIN, {"entries": [DECIDED, {**{k: v for k, v in DECIDED.items() if k != "component"}, **component}]}, False)
      for component in ({}, {"component": None}, {"component": "packge"}, {"component": "source"}, {"component": "Package"},
                        {"component": ["package"]}, {"component": 1})],
    # 글자 그대로의 파일 - JSON 이 아닌 상수(NaN · Infinity · -Infinity)는 쓰지 않는 칸에 있어도 `JSON.parse` 가 파일을 거절하니 파이썬도 닫는다(R6-C 4)
    ('{"repository": "example/engine", "unused": NaN}', {"entries": [DECIDED]}, False),
    ('{"repository": "example/engine", "unused": Infinity}', {"entries": [DECIDED]}, False),
    (OPEN_PIN, '{"entries": [%s], "count": -Infinity}' % json.dumps(DECIDED), False),
    ('{"repository": "example/engine", "unused": 1}', '{"entries": [%s], "count": 2}' % json.dumps(DECIDED), True),
    # 꼴이 틀린 항목의 글자 그대로 - 이름 · 판이 `toString` 을 부를 수 없는 객체여도 진단이 던지지 않고 닫힌 답이다(R7-C W3, 전에는 node 가 넘어졌다)
    (OPEN_PIN, '{"entries": [{"part": "engine", "component": "packge", "name": {"toString": 1}, "version": {"toString": 1}, "decision": "D1"}]}', False),
    (OPEN_PIN, '{"entries": [{"part": "engine", "component": "package", "name": {"toString": 1}, "version": "1", "open": "waits"}]}', False),
]


def test_the_python_engine_gate_matches_the_desktop_gate(tmp_path):
    node = shutil.which("node")
    if node is None:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node is not installed")
    for index, (pin, notices, expected) in enumerate(GATE_CASES):
        root = _tree(tmp_path, pin, notices, name=f"tree-{index}")
        output = tmp_path / f"gate-{index}"
        env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "GITHUB_OUTPUT": str(output)}
        done = subprocess.run([node, "desktop/scripts/engine-gate.mjs", "--flavor", "release"], cwd=root, capture_output=True, text=True,
                              env=env, timeout=120, check=False)
        assert done.returncode == 0, done.stderr
        assert release.engine_ships(root) is expected, ("python", index, pin, notices)
        assert output.read_text(encoding="utf-8") == f"ships={'true' if expected else 'false'}\n", ("node", index, pin, notices)
