"""방금 만든 에이전트 신호 저장소 — `frontend/src/lib/justAdded.js` 를 node 로 불러 잰다(UI5).

Create agent 가 끝나면 Studio 를 닫고 Agent Hub 로 돌아가 그 카드를 잠깐 강조하는 신호다. App.jsx 를 거치지 않는 모듈 저장소라
허브가 마운트되기 전에 올려도 되고, 낡은 신호는 버려야 하며, 소비자는 자기가 읽은 신호만 거둘 수 있어야 한다(더 새 신호를 지우지 않는다).
읽는 것만으로는 거두어지지 않는다 - 개발 서버의 StrictMode 가 효과를 두 번 돌려도 신호가 사라지지 않게.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "justAdded.js"

# 시나리오를 JS 안에서 돌려 JSON 으로 받는다 - 리스너 호출 여부까지 한 프로세스에서 잰다.
SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const out = {}
let calls = 0
const unsubscribe = m.subscribeJustAdded(() => { calls += 1 })

out.noId = [m.announceAdded(undefined, 1000), m.announceAdded('', 1000), m.announceAdded(42, 1000)]
out.afterNoId = [m.getJustAdded(), calls]

out.first = m.announceAdded('rev', 1000)
out.reRead = [m.getJustAdded() === out.first, m.getJustAdded().id]      // 읽기만으로는 거두어지지 않는다
out.second = m.announceAdded('plain', 2000)
out.callsAfterAnnounce = calls

m.clearJustAdded(out.first.seq)          // 낡은 seq - 더 새 신호를 지우면 안 된다
out.keptByStaleClear = m.getJustAdded()
out.callsAfterStaleClear = calls
m.clearJustAdded(out.second.seq)
out.clearedByOwnClear = m.getJustAdded()
out.callsAfterOwnClear = calls

out.sameAgentAgain = [m.announceAdded('plain', 3000).seq > out.second.seq]       // 같은 에이전트를 다시 알려도 seq 가 늘어 효과가 다시 돈다
unsubscribe()
m.announceAdded('late', 4000)
out.callsAfterUnsubscribe = calls

const entry = { id: 'a', seq: 1, at: 1000 }
out.fresh = [m.isFresh(entry, 1000), m.isFresh(entry, 1000 + m.EXPIRES_MS - 1), m.isFresh(entry, 1000 + m.EXPIRES_MS),
             m.isFresh(entry, 999), m.isFresh(null, 1000)]
out.message = [m.addedMessage('Reviewer'), m.addedMessage('  Reviewer  '), m.addedMessage(''), m.addedMessage(null),
               m.addedMessage('x'.repeat(80)).length, m.addedMessage('x'.repeat(80)).endsWith('…')]
out.constants = [m.HIGHLIGHT_MS, m.EXPIRES_MS]
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    runner = tmp_path_factory.mktemp("just-added") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_announce_needs_a_string_id(result):
    assert result["noId"] == [None, None, None]
    assert result["afterNoId"] == [None, 0]            # 거절된 신호는 저장도 알림도 없다
    assert result["first"] == {"id": "rev", "seq": 1, "at": 1000}
    assert result["second"] == {"id": "plain", "seq": 2, "at": 2000}


def test_reading_does_not_consume_the_signal(result):
    assert result["reRead"] == [True, "rev"]


def test_a_consumer_only_clears_the_signal_it_read(result):
    assert result["keptByStaleClear"]["id"] == "plain"        # 낡은 seq 로는 더 새 신호를 못 지운다
    assert result["callsAfterStaleClear"] == result["callsAfterAnnounce"]   # 안 지웠으면 알림도 없다
    assert result["clearedByOwnClear"] is None
    assert result["callsAfterOwnClear"] == result["callsAfterAnnounce"] + 1


def test_announcing_the_same_agent_again_is_a_new_signal(result):
    assert result["sameAgentAgain"] == [True]


def test_subscribers_are_told_on_announce_and_stop_after_unsubscribe(result):
    assert result["callsAfterAnnounce"] == 2                  # 신호 둘
    assert result["callsAfterUnsubscribe"] == result["callsAfterOwnClear"] + 1   # 구독 해제 전 마지막 알림(같은 에이전트 다시) 하나뿐


def test_old_signals_are_not_fresh(result):
    assert result["fresh"] == [True, True, False, False, False]
    assert result["constants"] == [2000, 15000]


def test_toast_line_is_one_short_line_and_empty_without_a_name(result):
    assert result["message"][:4] == ["Added Reviewer", "Added Reviewer", "", ""]
    assert result["message"][4] == len("Added ") + 60          # 이름은 60자로 자른다(… 포함)
    assert result["message"][5] is True
