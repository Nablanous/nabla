"""에이전트 카드 상태 한 줄과 활동 칩 순수 판정 — `frontend/src/lib/agentCard.js` 를 node 로 불러 잰다(D187)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone

import pytest

from backend import roster

from _paths import REPO_ROOT

AGENT_CARD = REPO_ROOT / "frontend" / "src" / "lib" / "agentCard.js"

# 함수면 부르고 상수(`WORD_DOT_TONE` 같은 표)면 값을 돌려준다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => {
  const value = mod[fn]
  return (typeof value === 'function' ? value(...args) : value) ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _run(node: str, args: list[str]) -> list:
    proc = subprocess.run([node, *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _js(tmp_path, *calls):
    node = _node()
    runner = tmp_path / "agent-card.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    return _run(node, [str(runner), str(AGENT_CARD), str(data)])


def test_the_status_word_and_the_activity_of_a_card(tmp_path):
    """카드에는 상태의 글이 없다(D769) - 막힌 편의 점 하나가 이 낱말을 제 이름과 툴팁으로 갖는다. 메일을 아는 편도 낱말은 같다(D703)."""
    out = _js(
        tmp_path,
        ("statusWord", [{"installed": False}]),
        ("statusWord", [{"installed": False, "email": "stale@example.com"}]),
        ("statusWord", [{"installed": True, "logged_in": True, "key": "not_needed", "email": "work@example.com"}]),
        ("statusWord", [{"installed": True, "logged_in": None, "key": "missing"}]),
        ("statusWord", [{"installed": True, "logged_in": False, "key": "not_needed"}]),
        ("statusWord", [{"installed": True, "logged_in": None, "key": "not_needed"}]),
        ("statusWord", [None]),
        ("statusWord", [{"installed": True, "logged_in": True, "key": "not_needed"}]),
        ("cardActivity", ["busy"]),
        ("cardActivity", ["waiting"]),
        ("cardActivity", [None]),
    )
    assert out[0] == {"word": "Not installed", "tone": "warn"}
    assert out[1] == {"word": "Not installed", "tone": "warn"}
    assert out[2] == {"word": "Not checked yet", "tone": "dim"}                 # 메일을 알아도 낱말은 메일이 아니다
    assert out[3] == {"word": "Key missing", "tone": "warn"}
    assert out[4] == {"word": "Signed out", "tone": "dim"}
    assert out[5] == {"word": "Not checked yet", "tone": "dim"}
    assert out[6] == {"word": "Checking…", "tone": "unknown"}
    assert out[7] == {"word": "Not checked yet", "tone": "dim"}
    assert out[8] == {"text": "Working", "tone": "live", "title": "Working in a run now"}
    assert out[9] == {"text": "Needs approval", "tone": "waiting", "title": "Waiting for your approval in a run"}
    assert out[10] is None


def test_no_word_of_a_card_ever_carries_an_account_email(tmp_path):
    """D703 - 카드와 그 툴팁은 바깥 표면이다. 서버 상태가 메일을 들고 와도(`email` · 서버 문장 `readiness.reason`) 상태 낱말 · 점의 이름 · 툴팁에는 `@` 가 없다.
    서버 원문(`readinessDot().reason`)은 상세가 가린 글로 보이는 값이라 여기 들지 않는다."""
    email = "owner@example.com"
    statuses = [
        {"installed": True, "logged_in": True, "key": "not_needed", "email": email,
         "readiness": {"state": state, "reason": f"Signed in as {email}"}}
        for state in ("ready", "failing", "offline", "bogus")
    ] + [{"installed": True, "logged_in": True, "email": email}, {"email": email, "logged_in": False}, {"email": email, "key": "missing"}]
    words = _js(tmp_path, *[("statusWord", [s]) for s in statuses])
    labels = [dot["label"] for dot in _js(tmp_path, *[("readinessDot", [s]) for s in statuses])]
    tips = _js(tmp_path, *[("cardTip", [f"Claude · {email}", "Claude Code", f"Team model {email}", label]) for label in labels])
    assert len(words) == len(labels) == len(tips) == len(statuses)
    assert [w["word"] for w in words] == labels                                 # 점의 이름은 상태 낱말이다
    assert not any("@" in json.dumps(v) for v in words + labels + tips), (words, labels, tips)
    assert all(tip.startswith("Claude · Claude Code · Team model · ") for tip in tips), tips


def test_status_word_follows_the_blocking_order(tmp_path):
    """C5 상태 낱말 — 막힌 것이 앞선다: 상태 없음 → 안 깔림 → 대화 실패 → 키 없음 → 로그아웃 → 준비됨 → 그 밖(아직 안 쟀다)."""
    ready = {"state": "ready", "reason": "Signed in"}
    failing = {"state": "failing", "reason": "Last chat turn failed: timed out"}
    offline = {"state": "offline", "reason": "Sign-in state unknown"}
    base = {"installed": True, "logged_in": True, "key": "not_needed"}
    cases = [
        (None, ("Checking…", "unknown")),
        ({"error": "HTTP 503"}, ("Unknown", "unknown")),                              # 상태 조회 자체가 실패함
        ({}, ("Not checked yet", "dim")),                                              # 답은 왔는데 말할 근거가 없다
        ({"installed": False, "readiness": failing, "key": "missing", "logged_in": False}, ("Not installed", "warn")),
        ({**base, "readiness": failing, "key": "missing", "logged_in": False}, ("Can't connect", "warn")),
        ({**base, "key": "missing", "logged_in": False, "readiness": ready}, ("Key missing", "warn")),
        ({**base, "logged_in": False, "readiness": ready}, ("Signed out", "dim")),
        # 끝점의 에이전트는 키 변수로 돈다 - 로그인하라는 낱말을 쓰지 않는다
        ({**base, "logged_in": False, "snapshot": {"auth": {"source": "endpoint_key"}}}, ("Key missing", "warn")),
        ({**base, "readiness": ready}, ("Ready", "ok")),
        ({**base, "readiness": offline}, ("Not checked yet", "dim")),
        ({**base, "logged_in": None}, ("Not checked yet", "dim")),                    # readiness 가 없으면 준비됐다고 말하지 않는다
        ({**base, "readiness": {**offline, "reason_code": "model_unavailable"}}, ("Model unavailable", "warn")),        # 이 PC 의 모델을 지금 찾지 못한다(D768)
        ({**base, "readiness": {**offline, "reason_code": "model_disabled"}}, ("Model disabled", "warn")),
        ({**base, "installed": False, "key": "missing", "readiness": {**offline, "reason_code": "model_ended"}}, ("Model ended", "warn")),       # 설치도 키도 풀지 못한다
        ({**base, "readiness": {"state": "bogus"}}, ("Not checked yet", "dim")),
        ({"installed": True, "readiness": None}, ("Not checked yet", "dim")),
        ({**base, "installed": False, "readiness": {"state": "failing", "reason_code": "model_disabled"}}, ("Model disabled", "warn")),   # 모델이 꺼진 것이 맨 앞이다
        ({**base, "duplicate_of": "claude", "logged_in": False, "readiness": ready}, ("Already connected", "dim")),
        ({**base, "uniqueness_verified": False, "duplicate_of": "claude", "readiness": ready}, ("Checking sign-in", "dim")),
        ({**base, "uniqueness_verified": False, "key": "missing", "readiness": ready}, ("Key missing", "warn")),
    ]
    out = _js(tmp_path, *[("statusWord", [status]) for status, _ in cases])
    for (status, (word, tone)), got in zip(cases, out):
        assert got == {"word": word, "tone": tone}, status
    [tones] = _js(tmp_path, ("WORD_DOT_TONE", []))
    assert tones == {"ok": "ok", "warn": "warn", "dim": "unknown", "unknown": "unknown"}


def test_readiness_dot_maps_three_states_and_unknown(tmp_path):
    """D198 — 서버 readiness 하나가 점 하나다: 초록 원(ok) · 빨강 마름모(err) · 회색 빈 원(unknown). 답이 없으면 회색 Checking…

    UI5 — 점은 이름(`label`)으로 상태 낱말을 갖는다. `reason` 은 서버의 원문 그대로 남는다(상세의 Technical details 가 보인다)."""
    out = _js(
        tmp_path,
        ("readinessDot", [{"readiness": {"state": "ready", "reason": "Signed in as a@example.com"}}]),
        ("readinessDot", [{"readiness": {"state": "failing", "reason": "Last chat turn failed: timed out"}}]),
        ("readinessDot", [{"readiness": {"state": "offline", "reason": "Not installed on this computer"}}]),
        ("readinessDot", [{"installed": True}]),
        ("readinessDot", [None]),
        ("readinessDot", [{"readiness": {"state": "bogus", "reason": "x"}}]),
        ("readinessDot", [{"installed": False, "readiness": {"state": "offline", "reason": "Not installed on this computer"}}]),
        ("readinessDot", [{"installed": True, "logged_in": False, "readiness": {"state": "offline", "reason": "Not signed in — use Login"}}]),
        ("readinessDot", [{"readiness": None}]),
        ("readinessDot", [{"error": "HTTP 503"}]),
    )
    assert out[0] == {"state": "ready", "tone": "ok", "reason": "Signed in as a@example.com", "label": "Ready"}
    assert out[1] == {"state": "failing", "tone": "err", "reason": "Last chat turn failed: timed out", "label": "Can't connect"}
    assert out[2] == {"state": "offline", "tone": "unknown", "reason": "Not installed on this computer", "label": "Not checked yet"}
    assert out[3] == {"state": "unknown", "tone": "unknown", "reason": "Status unknown", "label": "Not checked yet"}
    assert out[4] == {"state": "unknown", "tone": "unknown", "reason": "Checking…", "label": "Checking…"}
    assert out[5]["tone"] == "unknown" and out[5]["label"] == "Not checked yet"
    assert out[6]["label"] == "Not installed" and out[6]["reason"] == "Not installed on this computer"
    assert out[7]["label"] == "Signed out" and out[7]["reason"] == "Not signed in — use Login"
    assert out[8] == {"state": "unknown", "tone": "unknown", "reason": "Status unknown", "label": "Not checked yet"}   # Del 의 readiness 가 null
    assert out[9] == {"state": "unknown", "tone": "unknown", "reason": "Status unknown", "label": "Unknown"}


def test_a_failing_agent_says_so_in_a_word_and_never_in_the_server_text(tmp_path):
    failing = {"installed": True, "logged_in": True, "key": "not_needed", "email": "work@example.com",
               "readiness": {"state": "failing", "reason": "Usage limit reached — resets 3pm"}}
    no_reason = {**failing, "readiness": {"state": "failing"}}
    out = _js(tmp_path, ("readinessDot", [failing]),
              ("readinessDot", [{**failing, "installed": False}]),
              ("readinessDot", [{**failing, "readiness": {"state": "ready", "reason": "ok"}}]),
              ("readinessDot", [no_reason]))
    assert (out[0]["label"], out[0]["tone"]) == ("Can't connect", "err")          # 점의 이름은 서버 문장 대신 낱말이다
    assert (out[1]["label"], out[1]["tone"]) == ("Not installed", "err")          # 안 깔림이 먼저다
    assert (out[2]["state"], out[2]["label"]) == ("ready", "Ready")               # 준비된 편은 카드에 점이 없다(tabs/Agents.jsx 의 `cardDot`) - 메일을 대신 내지 않는다
    assert (out[3]["label"], out[3]["tone"]) == ("Can't connect", "err")          # 이유가 없어도 대화 실패는 말한다


def test_an_agent_nobody_has_measured_is_unknown_not_ready(tmp_path):
    base = {"installed": True, "logged_in": None, "key": "not_needed"}
    out = _js(
        tmp_path,
        ("readinessDot", [{**base, "readiness": {"state": "offline", "reason": "Sign-in state unknown"}}]),
        ("readinessDot", [{**base, "email": "kimi@example.com", "readiness": {"state": "offline", "reason": "Sign-in state unknown"}}]),
        ("readinessDot", [{**base, "readiness": {"state": "ready", "reason": "ok"}}]),
        ("readinessDot", [base]),                                                                         # readiness 가 없다 = 준비됐다고 말할 근거가 없다
        ("readinessDot", [{**base, "logged_in": False, "readiness": {"state": "offline", "reason": "x"}}]),
        ("readinessDot", [{**base, "key": "missing", "readiness": {"state": "offline", "reason": "x"}}]),
    )
    assert (out[0]["label"], out[0]["tone"]) == ("Not checked yet", "unknown")
    assert (out[1]["label"], out[1]["tone"]) == ("Not checked yet", "unknown")    # 메일을 알아도 낱말이다
    assert out[2]["state"] == "ready"
    assert (out[3]["state"], out[3]["label"]) == ("unknown", "Not checked yet")
    assert out[4]["label"] == "Signed out"                                                               # 로그아웃이 아직 안 쟀다보다 먼저다
    assert out[5]["label"] == "Key missing"


def test_card_usage_shows_the_bucket_usable_now(tmp_path):
    """카드의 사용량 줄 — 쿼터를 모르면 null, 다 찬 창이 없으면 가장 빡빡한 창, 걸리는 창이 하나라도 차면 막힌 100% 한 줄.

    에이전트 행의 창은 서버가 그 모델에 걸리는 것만 보낸다(`usage._quota` 의 `window_applies(w, submodel)`). 그래서 다 찬 창은 범위
    창이어도 그 에이전트를 막는다 — 사이드바처럼 접으면 공통 창의 남은 몫을 쓸 수 있는 것처럼 보인다(PR #111 Codex 리뷰의 P2)."""
    now = 1_790_000_000_000                                       # 고정 기준 시각(벽시계를 읽지 않는다)
    hour = 3_600_000
    at = lambda hours: datetime.fromtimestamp((now + hours * hour) / 1000, tz=timezone.utc).isoformat()
    opus_open = {"quota": {"known": True, "windows": [
        {"id": "session", "label": "Session (5h)", "percent": 12, "resets_at": at(2)},
        {"id": "weekly_all", "label": "Weekly (all)", "percent": 40, "resets_at": at(70)},
        {"id": "weekly_opus", "label": "Weekly (Opus)", "percent": 30, "resets_at": at(70), "scope_families": ["claude-opus"]}]}}
    opus_blocked = {"quota": {"known": True, "windows": [         # 모델별 주간만 다 찼다 — 공통 창은 남았어도 이 모델은 못 돈다
        {"id": "session", "label": "Session (5h)", "percent": 30, "resets_at": at(2)},
        {"id": "weekly_opus", "label": "Weekly (Opus)", "percent": 100, "resets_at": at(30), "scope_families": ["claude-opus"]}]}}
    cursor_api = {"quota": {"known": True, "windows": [           # API 풀 모델에 고정된 Cursor 에이전트
        {"id": "included", "label": "Included", "percent": 40, "resets_at": at(50)},
        {"id": "api", "label": "API", "percent": 100, "resets_at": at(50), "scope_families": ["cursor-api"]}]}}
    claude_blocked = {"quota": {"known": True, "windows": [
        {"id": "session", "label": "Session (5h)", "percent": 100, "resets_at": at(3)},
        {"id": "weekly_all", "label": "Weekly (all)", "percent": 30, "resets_at": at(70)}]}}
    out = _js(tmp_path, ("cardUsage", [opus_open, now]), ("cardUsage", [opus_blocked, now]),
              ("cardUsage", [cursor_api, now]), ("cardUsage", [claude_blocked, now]),
              ("cardUsage", [{"quota": {"known": False, "windows": cursor_api["quota"]["windows"]}}, now]),
              ("cardUsage", [None, now]))
    assert out[0] == {"percent": 40, "severity": "normal", "text": "40%", "suffix": "2d 22h",
                      "title": "Weekly (all) · 40% used · resets in 2d 22h", "blocked": False}
    assert out[1]["text"] == "100%" and out[1]["blocked"] is True and out[1]["severity"] == "critical"
    assert out[1]["title"] == "Weekly (Opus) used up — usable again in 1d 6h"
    assert out[2]["blocked"] is True and out[2]["title"] == "API used up — usable again in 2d 2h"
    assert out[3]["blocked"] is True and out[3]["title"] == "Session (5h) used up — usable again in 3h"
    assert out[4] is None and out[5] is None


def test_the_detail_blurb_is_what_a_person_wrote_and_never_the_generated_sentence(tmp_path):
    CATALOG = {"source": "harness-catalog"}
    agents = [{"description": "Claude Code on this machine.", "provenance": CATALOG},
              {"description": "Cursor Agent on this machine (C:/Tools/agent.exe).", "provenance": CATALOG},
              {"description": "Runs nightly on this machine."},
              {"description": "  Reviews pull requests on this machine and reports back  ", "provenance": CATALOG},
              {}]
    out = _js(tmp_path, *(("agentBlurb", [agent]) for agent in [*agents, None]))
    assert out == ["", "", "Runs nightly on this machine.", "Reviews pull requests on this machine and reports back", "", ""]
    assert [roster.about(agent) for agent in agents] == out[:-1]        # 스웜의 지도 · 프롬프트에 들어가는 설명(백엔드)도 같다


# ── Del 의 카드 사용량 줄(D581) — 월간 한도는 다른 구독처럼 읽히고 툴팁이 쓴 금액 대 남은 금액을 더한다 ─────────────
def _del_row(used, limit=20.0):
    percent = round(min(100.0, used / limit * 100), 1)
    window = {"id": "monthly", "label": "Monthly", "percent": percent, "resets_at": "2026-12-01T00:00:00Z",
              "severity": "critical" if percent >= 90 else "normal", "used": used, "limit": limit,
              "remaining": round(max(0.0, limit - used), 2), "unit": "usd"}
    return {"id": "del", "provider_id": "del", "quota": {"known": True, "windows": [window]}}


def test_the_del_card_reads_its_monthly_quota_like_a_subscription(tmp_path):
    now = int(datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    half, spent = _js(tmp_path, ("cardUsage", [_del_row(8.0), now]), ("cardUsage", [_del_row(20.0), now]))
    assert (half["text"], half["suffix"], half["severity"], half["blocked"]) == ("40%", "26d 12h", "normal", False)
    assert half["spend"] == "$8.00 of $20.00 spent · $12.00 left"
    assert half["title"] == "Monthly · 40% used · resets in 26d 12h · $8.00 of $20.00 spent · $12.00 left"
    assert (spent["text"], spent["severity"], spent["blocked"]) == ("100%", "critical", True)
    assert spent["title"].startswith("Monthly used up — usable again in 26d 12h")


def test_a_specialized_agent_card_says_it_is_specialized_and_on_which_base(tmp_path):
    """D662 4 - 엔진 목록(`GET /api/engine/agents`)에 실린 줄이 특화 에이전트다. 줄의 메타 · 상세 머리는 `On <기반 에이전트의 이름>` 이고(D699 - 명세 3.2) 드라이버 id 를
    말하지 않는다(C11). 줄이 없으면(기본 에이전트 · 목록을 못 읽음) null, 모르는 드라이버는 `Custom agent` 뿐이다. 모델을 알면 툴팁에 붙는다."""
    row = {"agentId": "code_reviewer", "baseDriver": "claudeAgent", "model": "claude-opus-4-5"}
    out = _js(
        tmp_path,
        ("specializedLine", [row]),
        ("specializedLine", [{"agentId": "release_bot", "baseDriver": "codex", "model": None}]),
        ("specializedLine", [{"agentId": "x", "baseDriver": "somethingNew"}]),
        ("specializedLine", [None]),
        ("specializedLine", [{"baseDriver": "codex"}]),
        ("BASE_DRIVER_NAME", []),
        ("specializedLine", [{"agentId": "sorter", "baseDriver": "localModel", "model": "ep_0123456789abcdef", "modelLabel": "Ticket sorter"}]),
        ("specializedLine", [{"agentId": "sorter", "baseDriver": "localModel", "model": "ep_0123456789abcdef", "modelLabel": "Ticket sorter"}, "RunPod 4090"]),
        ("specializedLine", [{"agentId": "writer", "baseDriver": "localModel", "model": "writer:4b"}]),
        ("specializedLine", [{"agentId": "finder", "baseDriver": "acpRegistry", "harness": "dsh", "model": "deepseek-official/deepseek-v4-pro", "modelLabel": "DeepSeek V4 Pro"}]),
        ("specializedLine", [{"agentId": "finder", "baseDriver": "acpRegistry", "harness": "somethingNew"}]),
    )
    assert out[0] == {"text": "On Claude Code", "title": "On Claude Code · claude-opus-4-5"}
    assert out[1] == {"text": "On Codex", "title": "On Codex"}
    assert out[2] == {"text": "Custom agent", "title": "Custom agent"}
    assert out[3] is None and out[4] is None
    assert out[5] == {"claudeAgent": "Claude Code", "codex": "Codex", "antigravity": "Antigravity", "localModel": "this computer"}
    # Labs 의 모델은 다른 컴퓨터에서도 돈다(D811) - 어디인지 물어보지 않았으면 Labs 까지만 말한다. 끝점 id 는 사람이 읽을 이름이 아니다
    assert out[6] == {"text": "On Labs", "title": "On Labs · Ticket sorter"}
    assert out[7] == {"text": "On RunPod 4090", "title": "On RunPod 4090 · Ticket sorter"}
    assert out[8] == {"text": "On this computer", "title": "On this computer · writer:4b"}
    # Nabla 가 스스로 띄우는 하네스는 드라이버 하나를 함께 쓴다(D880) - 이름은 하네스의 것이다
    assert out[9] == {"text": "On DeepSeek", "title": "On DeepSeek · DeepSeek V4 Pro"}
    assert out[10] == {"text": "Custom agent", "title": "Custom agent"}


def test_the_outer_name_drops_an_email_name_including_internationalized_domains(tmp_path):
    """바깥 줄의 이름(D703) - 메일뿐인 이름은 id 로, 계정 이름표로 붙은 메일은 그 조각만 빼고 선다. 국제화 도메인(`owner@例子.公司`)도 메일이다."""
    out = _js(
        tmp_path,
        ("agentOuterName", ["owner@例子.公司", "codex_seat"]),
        ("agentOuterName", ["Codex · owner@例子.公司", "codex_seat"]),
        ("agentOuterName", ["ada@example.com", "claude-2"]),
        ("agentOuterName", ['"o connor"@example.com', "codex_seat"]),
        ("agentOuterName", ["codex@0.120.0", "codex_seat"]),
        ("agentOuterName", ["codex@0.120.0-beta.1", "codex_seat"]),
        ("agentOuterName", ["owner@[192.0.2.1]", "codex_seat"]),
        ("agentOuterName", ["Codex [codex@0.120.0]", "codex_seat"]),
        ("agentOuterName", ["(codex@0.120.0-beta.1)", "codex_seat"]),
        ("agentOuterName", ["owner@1.2.3-mail.example.com", "codex_seat"]),
        ("agentOuterName", ["owner@[ipv6:2001:db8::1]", "codex_seat"]),
        ("agentOuterName", ["codex@0.120.0-beta.preview+build.4", "codex_seat"]),
        ("agentOuterName", ["o'connor@example.com", "codex_seat"]),
        ("agentOuterName", ["=@example.test", "codex_seat"]),
        ("agentOuterName", ["support=eu@example.test", "codex_seat"]),
        ("agentOuterName", ["Claude Code", "claude"]),
        ("agentOuterName", ["", "claude"]),
    )
    assert out == ["codex_seat", "Codex", "claude-2", "codex_seat", "codex@0.120.0", "codex@0.120.0-beta.1", "codex_seat",
                   "Codex [codex@0.120.0]", "(codex@0.120.0-beta.1)", "codex_seat", "codex_seat",
                   "codex@0.120.0-beta.preview+build.4", "codex_seat", "codex_seat", "codex_seat", "Claude Code", "claude"]


def test_the_card_tooltip_drops_an_address_from_every_part(tmp_path):
    """홈 카드의 툴팁(D703 · D708, PR #771 교차 검토 P1) - 이름 뒤의 조각(하네스 · 사람이 지은 모델 이름 · 막힌 상태의 낱말 · 엔진 꼬리표)마다 주소를 걷는다.
    주소를 걷고 남는 글이 없는 조각은 빠지고, 겹치는 조각 · 빈 조각 · 글이 아닌 값은 서지 않는다. 카드에 보이는 한 줄(하네스 로고와 모델, 제 기본 모델로 도는 편은
    하네스 이름 - D769)은 화면에서 잰다(frontend/tests/hub-cards.spec.js)."""
    out = _js(
        tmp_path,
        ("cardTip", ["Team Claude", "Claude Code", "Sonnet 5.5", "Can't connect", "Off in Chat"]),
        ("cardTip", ["Team Claude", "Team model · model.owner@example.com", None, ""]),
        ("cardTip", ["Spec", "On Claude Code · seat.owner@example.com", "Working", "Off in Chat"]),
        ("cardTip", ["codex_seat", "engine.seat@example.com", "Signed out"]),
        ("cardTip", ["Hermes", "Bot", "Connected"]),
        ("cardTip", ["Claude Code", "Claude Code", "Ready"]),
        ("cardTip", []),
    )
    assert out == ["Team Claude · Claude Code · Sonnet 5.5 · Can't connect · Off in Chat",
                   "Team Claude · Team model", "Spec · On Claude Code · Working · Off in Chat", "codex_seat · Signed out",
                   "Hermes · Bot · Connected", "Claude Code · Ready", ""]


def test_personal_card_and_team_member_names_drop_an_address(tmp_path):
    """개인 에이전트 카드의 이름(서버가 준 사람의 이름)과 팀 카드 얼굴 묶음의 역할 이름은 바깥 이름이다(D703) - 주소만 걷고, 주소뿐이면 대체 이름이 선다."""
    out = _js(
        tmp_path,
        ("agentOuterName", ["Hermes · personal.owner@example.com", "Personal agent"]),
        ("agentOuterName", ["personal.owner@example.com", "Grok Bot"]),
        ("agentOuterName", ["Reviewer · role.owner@example.com", "reviewer"]),
        ("agentOuterName", ["Lead for team.owner@example.com", "lead"]),
    )
    assert out == ["Hermes", "Grok Bot", "Reviewer", "Lead for"]


def test_pending_account_never_has_a_ready_card_even_with_provider_login_evidence(tmp_path):
    pending = {"installed": True, "logged_in": True, "uniqueness_verified": False,
               "readiness": {"state": "ready", "reason": "Signed in"}}
    second = {**pending, "uniqueness_verified": True, "duplicate_of": "claude"}           # 이미 이은 계정을 또 이은 편도 준비된 카드가 아니다
    assert _js(tmp_path,
               ("statusWord", [pending]),
               ("readinessDot", [pending]),
               ("statusWord", [second]),
               ("readinessDot", [second])) == [
        {"word": "Checking sign-in", "tone": "dim"},
        {"state": "offline", "tone": "unknown", "reason": "Checking sign-in", "label": "Checking sign-in"},
        {"word": "Already connected", "tone": "dim"},
        {"state": "offline", "tone": "unknown", "reason": "Already connected", "label": "Already connected"},
    ]
