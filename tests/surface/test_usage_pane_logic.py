"""Usage 화면(D671)의 순수 판정 - `frontend/src/features/usage/usageModel.js` 를 node 로 불러 잰다.

- 값이 없는 API 비용 칸의 까닭: 단가 없음 · 구독 · Chat 의 Del(중계로 값을 치르는 턴 - 그 돈은 `No project` 줄, D671 결정 11).
- 값에 Del 의 OpenRouter 몫이 들면 툴팁이 그 몫을 따로 말한다.
- Tokens 타일의 부연: 채팅 엔진이 아예 없는 판(`engine.configured` 가 false)에는 "Chat turns are not counted yet." 을 말하지 않고 센 것만 말한다.

화면 연결은 Playwright(`frontend/tests/usage-pane.spec.js`)가 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODEL = REPO_ROOT / "frontend" / "src" / "features" / "usage" / "usageModel.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const row = (over) => ({ turns: 1, tokens: 10, cost_usd: null, cost_reason: 'subscription', unpriced_reasons: {}, relay_cost_usd: null, ...over })
const out = {
  tips: m.TIPS,
  relayMissing: m.costCell(row({ cost_reason: 'relay', relay_turns: 1 })),
  subscription: m.costCell(row({})),
  unpriced: m.costCell(row({ cost_reason: 'unpriced', unpriced_reasons: { no_price: 2 } })),
  relayPriced: m.costCell(row({ cost_usd: 0.013, cost_reason: null, relay_cost_usd: 0.013 })),
  plainPriced: m.costCell(row({ cost_usd: 1.5, cost_reason: null })),
  share: {
    noEngine: m.shareText({}, false, false),
    notYet: m.shareText({}, false, true),
    oldServer: m.shareText({}, false),
    reportedWithoutEngine: m.shareText({ chat_tokens: 25, run_tokens: 75 }, true, false),
  },
  turns: m.turnsText({}, false),
  empty: {
    none: m.isEmptyPeriod(null),
    zero: m.isEmptyPeriod({ totals: { turns: 0, relay_requests: 0, cost_usd: null } }),
    zeroCost: m.isEmptyPeriod({ totals: { turns: 0, relay_requests: 0, cost_usd: 0 } }),
    hasTurns: m.isEmptyPeriod({ totals: { turns: 1, relay_requests: 0, cost_usd: null } }),
    relayOnly: m.isEmptyPeriod({ totals: { turns: 0, relay_requests: 2, cost_usd: 0.042 } }),
    relayZeroCost: m.isEmptyPeriod({ totals: { turns: 0, relay_requests: 1, cost_usd: 0 } }),
    costOnly: m.isEmptyPeriod({ totals: { turns: 0, cost_usd: 0.01 } }),
  },
}
console.log(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    runner = tmp_path_factory.mktemp("usage-pane") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODEL)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_a_del_row_without_its_spend_names_where_the_spend_is_not_subscription(result):
    assert result["relayMissing"] == {"text": "—", "tip": result["tips"]["relay"]}
    assert "No project" in result["tips"]["relay"] and "Subscription" not in result["tips"]["relay"]
    assert result["subscription"]["tip"] == result["tips"]["subscription"]
    assert result["unpriced"]["tip"] == result["tips"]["unpriced"]


def test_a_cost_that_holds_del_s_openrouter_requests_says_so_in_its_tooltip(result):
    assert result["relayPriced"]["text"] == "$0.0130" and result["relayPriced"]["tip"].endswith("Del's OpenRouter requests: $0.0130.")
    assert result["plainPriced"] == {"text": "$1.50", "tip": "$1.500000"}


def test_without_any_chat_engine_the_tokens_tile_says_only_what_it_counts(result):
    share = result["share"]
    assert share["noEngine"] == "From runs, Tasks and Routines" == result["turns"]
    assert "Chat" not in share["noEngine"]
    assert share["notYet"] == share["oldServer"] == "Chat turns are not counted yet."      # 엔진이 있는데 아직 보고가 없다
    assert share["reportedWithoutEngine"] == "Chat 25% · runs 75%"                         # 엔진을 걷었어도 지난 보고는 센다


def test_a_period_with_del_relay_spend_and_zero_turns_is_not_empty(result):
    """Del 중계 지출만 먼저 집계되고 턴 보고가 아직 없는 기간도 빈 기간으로 접지 않고 Breakdown · By day 를 보인다."""
    empty = result["empty"]
    assert empty["none"] is False
    assert empty["zero"] is True and empty["zeroCost"] is True
    assert empty["hasTurns"] is False
    assert empty["relayOnly"] is False and empty["relayZeroCost"] is False and empty["costOnly"] is False
