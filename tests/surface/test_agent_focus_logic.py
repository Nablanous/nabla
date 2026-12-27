"""에이전트 상세 열기 신호 저장소 - `frontend/src/lib/agentFocus.js` 를 node 로 불러 잰다(UI3).

방금 만든 에이전트가 로스터에 서면 그 상세를 열어 달라고 청하는 신호다. App.jsx 를 거치지 않는 모듈 저장소라
로스터가 그 편을 읽기 전에 올려도 되고, 낡은 신호는 버려야 하며, 소비자는 자기가 읽은 신호만 거둘 수 있어야 한다(더 새 신호를 지우면 안 된다).
읽는 것만으로는 거두어지지 않는다 - 개발 서버의 StrictMode 가 효과를 두 번 돌려도 신호가 사라지지 않게.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "agentFocus.js"

# 시나리오를 JS 안에서 돌려 JSON 으로 받는다 - 리스너 호출 여부까지 한 프로세스에서 잰다.
SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const out = {}
let calls = 0
const unsubscribe = m.subscribeAgentFocus(() => { calls += 1 })

out.noId = [m.requestAgentFocus(undefined, 1000), m.requestAgentFocus('', 1000), m.requestAgentFocus(42, 1000)]
out.afterNoId = [m.getAgentFocus(), calls]

out.first = m.requestAgentFocus('claude', 1000)
out.reRead = [m.getAgentFocus() === out.first, m.getAgentFocus().id]      // 읽기만으로는 거두어지지 않는다
out.second = m.requestAgentFocus('codex', 2000)
out.callsAfterRequest = calls

m.clearAgentFocus(out.first.seq)          // 낡은 seq - 더 새 신호를 지우면 안 된다
out.keptByStaleClear = m.getAgentFocus()
out.callsAfterStaleClear = calls
m.clearAgentFocus(out.second.seq)
out.clearedByOwnClear = m.getAgentFocus()
out.callsAfterOwnClear = calls

out.sameAgentAgain = [m.requestAgentFocus('codex', 3000).seq > out.second.seq]       // 같은 에이전트를 다시 청해도 seq 가 늘어 효과가 다시 돈다
unsubscribe()
m.requestAgentFocus('late', 4000)
out.callsAfterUnsubscribe = calls

const entry = { id: 'a', seq: 1, at: 1000 }
out.fresh = [m.isFreshFocus(entry, 1000), m.isFreshFocus(entry, 1000 + m.EXPIRES_MS - 1), m.isFreshFocus(entry, 1000 + m.EXPIRES_MS),
             m.isFreshFocus(entry, 999), m.isFreshFocus(null, 1000)]
out.constants = [m.EXPIRES_MS]
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    runner = tmp_path_factory.mktemp("agent-focus") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_request_needs_a_string_id(result):
    assert result["noId"] == [None, None, None]
    assert result["afterNoId"] == [None, 0]            # 거절된 신호는 저장도 알림도 없다
    assert result["first"] == {"id": "claude", "seq": 1, "at": 1000}
    assert result["second"] == {"id": "codex", "seq": 2, "at": 2000}


def test_reading_does_not_consume_the_signal(result):
    assert result["reRead"] == [True, "claude"]


def test_a_consumer_only_clears_the_signal_it_read(result):
    assert result["keptByStaleClear"]["id"] == "codex"        # 낡은 seq 로는 더 새 신호를 못 지운다
    assert result["callsAfterStaleClear"] == result["callsAfterRequest"]   # 안 지웠으면 알림도 없다
    assert result["clearedByOwnClear"] is None
    assert result["callsAfterOwnClear"] == result["callsAfterRequest"] + 1


def test_asking_for_the_same_agent_again_is_a_new_signal(result):
    assert result["sameAgentAgain"] == [True]


def test_subscribers_are_told_on_request_and_stop_after_unsubscribe(result):
    assert result["callsAfterRequest"] == 2                   # 신호 둘
    assert result["callsAfterUnsubscribe"] == result["callsAfterOwnClear"] + 1   # 구독 해제 전 마지막 알림(같은 에이전트 다시) 하나뿐


def test_old_signals_are_not_fresh(result):
    assert result["fresh"] == [True, True, False, False, False]
    assert result["constants"] == [15000]
