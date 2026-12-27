"""Agent Teams 상세 · 팀 가져오기 토스트의 글을 정하는 순수 판정 — `frontend/src/lib/teamCopy.js` 를 node 로 불러 표로 잰다(UI8 S54 · S73).

최근 run 단추(`Today 14:02 · Done · Rated 4/5` - run id 는 싣지 않는다), 붙은 Bundle 한 줄(이름 · 수 · 접힌 Technical details 에 둘 id), 가져온 뒤 토스트
(`Imported {이름} · 2 items need review`). 서버가 주는 id · 날 열거 값은 화면 글에 오지 않는다 - 원문은 호출 쪽이 접힌 곳에 둔다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "teamCopy.js"
EN_DASH = chr(0x2013)          # 이 저장소는 en dash 를 금지한다 - 부정 단언에서도 글자를 소스에 적지 않는다

# 함수면 부르고 상수면 값을 돌려준다. 인자 안의 {"$local": [년, 월(1~12), 일, 시, 분]} 은 그 로컬 순간의 ISO 문자열로,
# {"$ms": [...]} 는 epoch ms 로 바꾼다 - 기계의 시간대가 무엇이든 같은 답이 나온다.
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
const at = (v) => new Date(v[0], v[1] - 1, v[2], v[3] ?? 0, v[4] ?? 0, v[5] ?? 0)
const revive = (v) => {
  if (Array.isArray(v)) return v.map(revive)
  if (v && typeof v === 'object') {
    if ('$local' in v) return at(v.$local).toISOString()
    if ('$ms' in v) return at(v.$ms).getTime()
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, revive(x)]))
  }
  return v
}
process.stdout.write(JSON.stringify(calls.map(([name, args]) => {
  const value = mod[name]
  return (typeof value === 'function' ? value(...revive(args)) : value) ?? null
})))
"""

NOW = {"$ms": [2026, 10, 23, 15, 30]}


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    runner = tmp_path / "team-copy.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _run(**over):
    row = {"run_id": "run_2026-10-23_abcdef", "status": "completed", "rating": None, "timestamp": {"$local": [2026, 10, 23, 14, 2]}}
    row.update(over)
    return row


# ── 최근 run ────────────────────────────────────────────────────────────────

def test_run_status_words_are_plain_and_never_korean_or_raw(tmp_path):
    out = _js(
        tmp_path,
        ("runStatusWord", ["completed"]),
        ("runStatusWord", ["done"]),
        ("runStatusWord", ["failed"]),
        ("runStatusWord", ["stopped"]),
        ("runStatusWord", ["running"]),
        ("runStatusWord", ["timeout"]),
        ("runStatusWord", ["aborted_budget"]),
        ("runStatusWord", ["verification_failed"]),
        ("runStatusWord", ["usage_limited"]),
        ("runStatusWord", ["weird_status"]),
        ("runStatusWord", [""]),
        ("runStatusWord", [None]),
    )
    assert out[:2] == ["Done", "Done"]                                                         # C5 - 끝난 run 은 Done
    assert out[2:8] == ["Failed", "Stopped", "Running", "Timed out", "Call cap reached", "Verification failed"]
    assert "limit" in out[8].lower() and "usage_limited" not in out[8]                          # 사용량 한도 - 날 열거 값이 아니라 말
    assert out[9] == "Weird Status"                                                             # 표에 없는 날 열거 값은 읽기 좋게
    assert out[10] == "" and out[11] == ""
    assert not any(any("가" <= ch <= "힣" for ch in word) for word in out)             # 한국어 상수를 영어 화면에 그리지 않는다(C13)


def test_recent_run_label_is_time_status_and_rating_without_the_run_id(tmp_path):
    out = _js(
        tmp_path,
        ("recentRunLabel", [_run(rating=4), NOW]),
        ("recentRunLabel", [_run(rating=None), NOW]),
        ("recentRunLabel", [_run(status="failed", timestamp={"$local": [2026, 10, 22, 9, 15]}), NOW]),
        ("recentRunLabel", [_run(status="stopped", timestamp={"$local": [2026, 10, 21, 9, 15]}), NOW]),
        ("recentRunLabel", [_run(status="running", timestamp={"$local": [2025, 12, 31, 23, 59]}, rating=5), NOW]),
        ("recentRunLabel", [_run(timestamp=None), NOW]),                                        # 시각을 모르면 그 조각만 빠진다
        ("recentRunLabel", [_run(timestamp="not a date", rating=3), NOW]),
        ("recentRunLabel", [_run(rating=0), NOW]),                                              # 0 은 별점이 아니다
        ("recentRunLabel", [_run(status="", timestamp=None), NOW]),                             # 아무것도 모르면 Run
        ("recentRunLabel", [{}, NOW]),
        ("recentRunLabel", [None, NOW]),
        ("recentRunLabel", [_run(status="usage_limited"), NOW]),
    )
    assert out[0] == "Today 14:02 · Done · Rated 4/5"
    assert out[1] == "Today 14:02 · Done"
    assert out[2] == "Yesterday 09:15 · Failed"
    assert out[3] == "Oct 21 · Stopped"
    assert out[4] == "Dec 31, 2025 · Running · Rated 5/5"
    assert out[5] == "Done"
    assert out[6] == "Done · Rated 3/5"
    assert out[7] == "Today 14:02 · Done"
    assert out[8] == "Run" and out[9] == "Run" and out[10] == "Run"
    assert out[11].startswith("Today 14:02 · ") and "limit" in out[11].lower()
    for label in out:
        assert "run_" not in label and "abcdef" not in label                                   # run id 는 목록에 오지 않는다(C12)
        assert EN_DASH not in label and "rating " not in label


# ── 붙은 Bundle ─────────────────────────────────────────────────────────────

def _rows(*pairs):
    return [{"id": i, "display_name": n} for i, n in pairs]


def test_bundle_summary_names_them_when_it_can_and_counts_them_when_it_cannot(tmp_path):
    ready = {"rows": _rows(("rel-checks", "Release checks"), ("docs", "Docs helpers")), "error": ""}
    out = _js(
        tmp_path,
        ("bundleSummary", [[], ready]),
        ("bundleSummary", [None, None]),
        ("bundleSummary", [["rel-checks", "docs"], ready]),
        ("bundleSummary", [["docs"], ready]),
        ("bundleSummary", [["rel-checks", "docs"], {"rows": None, "error": ""}]),               # 읽는 중 - 곧 이름으로 바뀐다
        ("bundleSummary", [["rel-checks", "docs"], {"rows": None, "error": "down"}]),           # 못 읽었다
        ("bundleSummary", [["rel-checks", "gone"], ready]),                                     # 하나가 목록에 없다
        ("bundleSummary", [["rel-checks"], {"rows": [], "error": ""}]),
        ("bundleSummary", [["rel-checks"], {"rows": [{"id": "rel-checks", "display_name": "  "}], "error": ""}]),
        ("bundleSummary", [["rel-checks", None, 7, ""], ready]),                                # 문자열 id 만 센다
        ("bundleSummary", [["rel-checks"], None]),
    )
    assert out[0] == {"text": "Bundles: None", "ids": []}
    assert out[1] == {"text": "Bundles: None", "ids": []}
    assert out[2] == {"text": "Bundles: Release checks, Docs helpers", "ids": []}              # 이름이 보이고 id 는 보이지 않는다
    assert out[3] == {"text": "Bundles: Docs helpers", "ids": []}
    assert out[4] == {"text": "2 bundles", "ids": []}                                           # 읽는 동안 접힌 Technical details 가 깜빡이지 않는다
    assert out[5] == {"text": "2 bundles", "ids": ["rel-checks", "docs"]}                       # id 는 접힌 Technical details 로
    assert out[6] == {"text": "2 bundles", "ids": ["rel-checks", "gone"]}
    assert out[7] == {"text": "1 bundle", "ids": ["rel-checks"]}
    assert out[8] == {"text": "1 bundle", "ids": ["rel-checks"]}
    assert out[9] == {"text": "Bundles: Release checks", "ids": []}
    assert out[10] == {"text": "1 bundle", "ids": []}


# ── 가져온 뒤 토스트 ────────────────────────────────────────────────────────

def test_imported_line_names_the_team_and_counts_only_what_needs_review(tmp_path):
    out = _js(
        tmp_path,
        ("importedLine", [{}, "Review team"]),
        ("importedLine", [None, "Review team"]),
        ("importedLine", [{}, None]),
        ("importedLine", [{}, "   "]),
        ("importedLine", [{"id_remapped": True}, "Review team"]),
        ("importedLine", [{"added_assets": ["a", "b"], "added_models": ["m"]}, "Review team"]),   # 들인 수는 결과 창이 가진다
        ("importedLine", [{"disabled_models": ["m1"]}, "Review team"]),
        ("importedLine", [{"disabled_models": ["m1"], "neutralized_nodes": [{"node": "a"}, {"node": "b"}], "warnings": ["w"]}, "Review team"]),
        ("importedLine", [{"warnings": ["w1", "w2"], "id_remapped": True}, "Review team"]),
        ("importedLine", [{"disabled_models": "oops", "neutralized_nodes": None}, "Review team"]),
        ("importedLine", [{"confirmed": True}, "Review team"]),                                  # 믿고 들인 것은 읽을 목록이 아니다
    )
    assert out[0] == {"text": "Imported Review team", "review": 0}
    assert out[1] == {"text": "Imported Review team", "review": 0}
    assert out[2] == {"text": "Imported the agent team", "review": 0}
    assert out[3] == {"text": "Imported the agent team", "review": 0}
    assert out[4] == {"text": "Imported Review team as a copy", "review": 0}                    # 복사 id 는 말하지 않는다
    assert out[5] == {"text": "Imported Review team", "review": 0}
    assert out[6] == {"text": "Imported Review team · 1 item needs review", "review": 1}
    assert out[7] == {"text": "Imported Review team · 4 items need review", "review": 4}
    assert out[8] == {"text": "Imported Review team as a copy · 2 items need review", "review": 2}
    assert out[9] == {"text": "Imported Review team", "review": 0}
    assert out[10] == {"text": "Imported Review team", "review": 0}
    for line in out:
        text = line["text"]
        assert EN_DASH not in text and "!" not in text
        for old in ("assets added", "models registered", "turned off", "node settings removed", "copy id"):
            assert old not in text                                                               # 옛 토스트의 집계 꼬리는 없다


def test_missing_agents_are_named_in_one_sentence(tmp_path):
    out = _js(
        tmp_path,
        ("missingAgentsNote", [["bug-triage"]]),
        ("missingAgentsNote", [["bug-triage", "kimi"]]),
        ("missingAgentsNote", [["bug-triage", "bug_triage"]]),                                   # 같은 이름이 되는 id 둘은 id 그대로다
        ("missingAgentsNote", [[f"scout-{at}" for at in range(10)]]),
        ("missingAgentsNote", [["grok", "scout"], {"grok": {"name": "Grok Build"}}]),
        ("missingAgentsNote", [["scout", "cursor"], {"cursor": {"name": "Cursor", "now": "Grok Build"}}]),
    )
    assert out[0] == {"title": "This team needs an agent you don't have", "hint": "Add Bug Triage in Agent Hub, then import the team again."}
    assert out[1] == {"title": "This team needs agents you don't have", "hint": "Add Bug Triage, Kimi in Agent Hub, then import the team again."}
    assert out[2]["hint"].startswith("Add bug-triage, bug_triage in Agent Hub")
    assert out[3]["hint"].startswith("Add Scout 0, ") and "Scout 7 and 2 more in Agent Hub" in out[3]["hint"]
    assert out[4]["hint"] == "Add Grok Build, Scout in Agent Hub, then import the team again."
    # 이제 새로 들일 수 없는 것을 들이라고 하지 않는다(D862)
    assert out[5] == {"title": "This team needs agents you don't have", "hint": "Cursor is now Grok Build. Ask who made the team to move it."}
